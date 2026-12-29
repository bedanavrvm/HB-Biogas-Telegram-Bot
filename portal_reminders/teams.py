"""Group-owned Portal routing. Membership only narrows existing officer grants."""

import json
from copy import copy

from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils.crypto import salted_hmac

from core.models import AccessGrant, GroupSheetConfiguration, OperationalLocation
from core.services.access_policies import BUSINESS_ADMIN_ROLE, OPERATIONS_ADMIN_ROLE
from core.services.compliance_audit import record_event
from core.services.location_catalog import resolve_location
from core.services.presentation import display_name
from core.services.workflow_access import allowed_roles_for_capability

OFFICER = "JBL_OFFICER"


def configuration(group):
    return ((group.workflow or {}).get("portal_teams") if group else None) or dict(version=0, enabled=False, teams=[])


def officer_scopes(grants, group=None):
    if not any(g.role == OFFICER for g in grants):
        return grants
    configs = GroupSheetConfiguration.objects.filter(enabled=True)
    if group:
        configs = configs.filter(pk=group.pk)
    if not configs.filter(workflow__portal_teams__enabled=True).exists():
        return grants
    configs = list(configs)
    scoped = []
    for grant in grants:
        if grant.role != OFFICER:
            scoped.append(grant)
            continue
        for owner in configs:
            if grant.group_configuration_id and owner.pk != grant.group_configuration_id:
                continue
            policy = configuration(owner)
            branches = [grant.branch]
            if policy["enabled"]:
                branches = [
                    t["branch"]
                    for t in policy["teams"]
                    if str(grant.user_id) in t["officers"]
                    and (not grant.branch or grant.branch.casefold() == t["branch"].casefold())
                ]
            for branch in branches:
                projected = copy(grant)
                projected.group_configuration = owner
                projected.branch = branch
                scoped.append(projected)
    return scoped


def destination(teams, county, constituency):
    county = resolve_location(county, location_type="county")
    if not county:
        return None
    sub = resolve_location(constituency, location_type="sub_county", parent=county)
    if sub and sub.parent_id != county.pk:
        return None
    for key, location in [("exceptions", sub), ("counties", county)]:
        for team in teams:
            if location and location.code in team[key]:
                return resolve_location(team["branch"], location_type="branch")
    return None


def eco_county(group, salesperson):
    import re
    from core.services.requisition_partners import is_eco_conserve_sales_person

    name = re.sub(r'^HB[\s._/-]*', '', str(salesperson or '').strip(), flags=re.I)
    if not is_eco_conserve_sales_person(name):
        return ''
    return configuration(group).get('eco_county', 'Nakuru')


def route_intake(group, values):
    if not values.get("county_ref") and not str(values.get("county") or "").strip():
        county = eco_county(group, values.get('hb_sales_person'))
        if county:
            values.update(county=county, county_ref=resolve_location(county, location_type='county'))
    policy = configuration(group)
    if not policy["enabled"]:
        return
    branch = destination(
        policy["teams"],
        values.get("county_ref") or values.get("county"),
        values.get("sub_county_ref") or values.get("sub_county"),
    )
    supplied = values.get("branch_ref") or values.get("branch")
    if supplied and resolve_location(supplied, location_type="branch") != branch:
        branch = None
    values.update(
        branch=branch.name if branch else "",
        branch_ref=branch,
        raw_data={
            **(values.get("raw_data") or {}),
            "portal_route": {
                "version": policy["version"],
                "source_branch": str(values.get("branch") or ""),
                "assigned": branch.name if branch else "",
            },
        },
    )


def catalogue(group):
    from .policy import name

    result = dict(branches={}, counties={}, exceptions={}, managers={}, officers={})
    for loc in OperationalLocation.objects.filter(active=True).select_related("parent").order_by("name"):
        if loc.location_type == "branch":
            result["branches"][loc.name] = loc.name
        elif loc.location_type == "county":
            result["counties"][loc.code] = loc.name
        elif loc.parent and loc.parent.active:
            result["exceptions"][loc.code] = f"{loc.parent.name} / {loc.name}"
    grants = (
        AccessGrant.objects.filter(
            workflow="jawabu_portal", active=True, user__is_active=True, role__in=[OFFICER, BUSINESS_ADMIN_ROLE]
        )
        .filter(Q(group_configuration=group) | Q(group_configuration__isnull=True))
        .select_related("user")
    )
    for grant in grants:
        role = "officers" if grant.role == OFFICER else "managers"
        entry = result[role].setdefault(str(grant.user_id), dict(name=name(grant.user), branches=[]))
        entry["branches"].append((grant.branch or "").casefold())
    return result


def validate(teams, choices):
    if not isinstance(teams, list) or not teams:
        raise ValueError("Add a branch first.")
    seen = {key: set() for key in ("branches", "counties", "exceptions")}
    for team in teams:
        if not isinstance(team, dict) or set(team) != {"branch", "manager", "officers", "counties", "exceptions"}:
            raise ValueError("Invalid branch settings.")
        branch = team["branch"]
        for key, ids in [("branches", [branch]), ("counties", team["counties"]), ("exceptions", team["exceptions"])]:
            if not isinstance(ids, list):
                raise ValueError("Invalid location list.")
            for pk in ids:
                if pk not in choices[key] or pk in seen[key]:
                    raise ValueError("Choose each active branch, county or constituency only once.")
                seen[key].add(pk)
        for role, ids in [("managers", [team["manager"]]), ("officers", team["officers"])]:
            if not isinstance(ids, list) or not ids or len(ids) != len(set(ids)):
                raise ValueError("Select at least one officer per branch.")
            for pk in ids:
                scopes = choices[role].get(pk, {}).get("branches", [])
                if "" not in scopes and branch.casefold() not in scopes:
                    raise ValueError("Choose an eligible Head of Rural and officers for each branch.")


def assign(group, actor, data, policy):
    from portal_legacy.fence import case_blocked
    from core.services.jawabu_case360 import record_pipeline_event
    from core.services.portal_publication import reserve_farmer_publication
    from core.services.workflow_transitions import next_workflow_revision
    from .policy import name

    reason = str(data.get("reason") or "").strip()
    target = data.get("branch")
    if not reason or target not in [t["branch"] for t in policy["teams"]]:
        raise ValueError("Choose a configured branch and enter a reason.")
    branch = resolve_location(target, location_type="branch")
    reference = data.get("reference")
    if type(reference) is not int or not 0 < reference < 2**63 or len(reason) > 500:
        raise ValueError("Check the case reference and reason.")
    case = group.portal_cases.select_for_update().filter(case_reference_number=reference).first()
    if not case:
        raise ValueError("Case unavailable. Reload before continuing.")
    if case_blocked(case):
        raise ValueError("Finish the legacy import before assigning this case.")
    if not branch or data.get("revision") != case.workflow_revision or case.branch == target:
        raise ValueError("Check the current branch and reload the case.")
    before, after = next_workflow_revision(case)
    old = case.branch
    case.branch, case.branch_ref, case.workflow_revision = target, branch, after
    case.save(update_fields=["branch", "branch_ref", "workflow_revision", "updated_at"])
    key = f"portal-route:{case.pk}:{after}"
    record_pipeline_event(
        case,
        action="branch_assigned",
        stage_key="case_history",
        source="admin_correction",
        actor=name(actor),
        actor_user=actor,
        request_id=key,
        old_values={"branch": old},
        new_values={"branch": target},
        reason=reason,
        revision_before=before,
        revision_after=after,
    )
    reserve_farmer_publication(case, request_id=key, requested_by=actor, requested_by_label=name(actor))


@transaction.atomic
def settings(actor, data):
    from .policy import groups, manages, name, user_access

    if not actor.is_active:
        raise PermissionError
    operations = all(
        OPERATIONS_ADMIN_ROLE in allowed_roles_for_capability("jawabu_portal", cap, [OPERATIONS_ADMIN_ROLE])
        for cap in ("portal.case.read", "portal.case.correct")
    )
    allowed = {
        str(g.pk): g
        for g in groups()
        if manages(actor, g)
        or (
            operations
            and configuration(g)["enabled"]
            and any(
                grant.role == OPERATIONS_ADMIN_ROLE and not grant.branch and not grant.product
                for grant in user_access(actor, "jawabu_portal", group_configuration=g)["grants"]
            )
        )
    }
    action = data["action"]
    if not allowed and action == "teams_load":
        return {}
    key = str(data.get("group") or next(iter(allowed), ""))
    if key not in allowed:
        raise PermissionError
    group = allowed[key]
    if action not in ("teams_load", "teams_preview"):
        group = GroupSheetConfiguration.objects.select_for_update().get(pk=group.pk, enabled=True)
    edit = manages(actor, group)
    policy = configuration(group)
    result = dict(groups={k: g.display_name or g.group_id for k, g in allowed.items()}, group=key, edit=edit)
    if action != "teams_load" and data.get("version") != policy["version"]:
        raise ValueError("Branch settings changed. Reload before continuing.")
    if action == "teams_county":
        if not edit:
            raise PermissionError
        county = data.get("county")
        if county != "" and county not in catalogue(group)["counties"].values():
            raise ValueError("Choose an active county or switch the default off.")
        updated = dict(policy, version=policy["version"] + 1, eco_county=county)
    elif action in ("teams_preview", "teams_activate", "teams_draft"):
        if not edit:
            raise PermissionError
        teams, choices = data.get("teams"), catalogue(group)
        validate(teams, choices)
        branches = [t["branch"].lower() for t in teams]
        mapped = {code for team in teams for code in team["counties"]}
        impact = dict(
            unassigned=group.portal_cases.filter(branch="").count(),
            uncovered=group.portal_cases.exclude(branch="")
            .alias(key=Lower("branch"))
            .exclude(key__in=branches)
            .count(),
            excluded=sorted(
                v["name"] for pk, v in choices["officers"].items() if not any(pk in t["officers"] for t in teams)
            ),
            unmapped=[name for code, name in choices["counties"].items() if code not in mapped],
        )
        token = salted_hmac(
            "portal-teams", json.dumps([actor.pk, key, policy["version"], teams, impact], sort_keys=True)
        ).hexdigest()
        if action == "teams_preview":
            return dict(token=token, **impact)
        if action == "teams_draft":
            if policy["enabled"]:
                raise ValueError("Preview changes before updating active routing.")
        elif token != data.get("token"):
            raise ValueError("Preview the current settings before activation.")
        updated = dict(policy, version=policy["version"] + 1, enabled=action == "teams_activate", teams=teams)
    if action in ("teams_county", "teams_activate", "teams_draft"):
        group.workflow = {**group.workflow, "portal_teams": updated}
        group.save(update_fields=["workflow", "updated_at"])
        record_event(
            deduplication_key=f"portal.teams:{key}:{updated['version']}",
            workflow="portal",
            action="portal.teams.updated",
            category="configuration",
            origin="human",
            subject_type="group_sheet_configuration",
            subject_id=key,
            actor=actor,
            actor_label=name(actor),
            before_values=policy,
            after_values=updated,
            sensitive=True,
        )
        policy = updated
    elif action == "teams_assign" and policy["enabled"]:
        assign(group, actor, data, policy)
    elif action != "teams_load":
        raise ValueError("Invalid team action.")
    result.update(policy=policy if edit else {**policy, "teams": [dict(branch=t["branch"]) for t in policy["teams"]]})
    if edit:
        result.update(catalogue(group))
    if policy["enabled"]:
        ref = str(data.get("search") or "").strip().upper().removeprefix("JBL-")
        cases = group.portal_cases.order_by("-case_reference_number")
        if ref:
            if not ref.isdigit() or len(ref) > 18:
                raise ValueError("Enter a JBL case number.")
            cases = cases.filter(case_reference_number=int(ref))
        else:
            cases = cases.filter(branch="")
        offset = max(0, int(data.get("offset", 0)))
        result.update(total=cases.count(), offset=offset, cases=[])
        for case in cases.select_related("county_ref", "sub_county_ref")[offset : offset + 10]:
            suggestion = destination(
                policy["teams"], case.county_ref or case.county, case.sub_county_ref or case.sub_county
            )
            source = (case.raw_data or {}).get("portal_route", {}).get("source_branch", "")
            result["cases"].append(
                dict(
                    reference=case.case_reference_number,
                    name=display_name(case.customer_name),
                    county=case.county,
                    constituency=case.sub_county,
                    branch=case.branch,
                    source=source,
                    revision=case.workflow_revision,
                    suggestion=suggestion.name if suggestion else "",
                )
            )
    return result
