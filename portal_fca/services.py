"""FCA facts and authorization. Nothing here advances a Portal case."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
import hashlib
import json
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from core.models import ComplianceAuditEvent, GroupSheetConfiguration, JawabuFarmerMaster, JawabuPipelineEvent
from core.services.compliance_audit import record_event
from core.services.portal_permissions import portal_access_decision, scope_portal_case_queryset
from core.services.telegram_identity import user_access
from .models import Fca, FcaNumber, FcaParticipant
from .formatting import display_date


class FcaError(ValueError):
    pass


def allowed(user, access, capability, resource=None):
    return portal_access_decision(user, capability, access=access, resource=resource).allowed


def scope_resource(row):
    return SimpleNamespace(group_configuration_id=row['group_id'], branch=row['branch'], product=row['product'])


def scope_for(farmer):
    return dict(group_id=str(farmer.group_configuration_id or ''), branch=farmer.branch or '',
                product=farmer.product.code if farmer.product_id else '')


def collection_scopes(user, access):
    scopes = []
    assignments = (access or {}).get('grants', []) + (access or {}).get('emergency_grants', [])
    candidates = {(g.branch or '', g.product or '') for g in assignments} or {('', '')}
    for group in GroupSheetConfiguration.objects.filter(enabled=True):
        for branch, product in sorted(candidates):
            value = dict(group_id=str(group.pk), branch=branch, product=product)
            if allowed(user, access, 'portal.fca.write', scope_resource(value)):
                scopes.append({**value, 'label': group.display_name or 'Portal group'})
    return scopes


def require_rows(user, access, rows, capability, *, case_lookup=None):
    if not allowed(user, access, capability):
        raise PermissionDenied
    ids = [row['case_id'] for row in rows if row.get('case_id')]
    cases = ({str(f.pk): f for f in JawabuFarmerMaster.objects.filter(pk__in=ids).select_related('product')}
             if case_lookup is None else {key: case_lookup[key] for key in set(ids) if key in case_lookup})
    if len(cases) != len(set(ids)):
        raise PermissionDenied
    for row in rows:
        if not allowed(user, access, capability, scope_resource(row)):
            raise PermissionDenied
        if row.get('case_id') and not allowed(user, access, capability, cases[row['case_id']]):
            raise PermissionDenied
    return cases


def can_open(fca, user, access, *, write=False, case_lookup=None):
    capability = 'portal.fca.write' if write else 'portal.fca.view'
    decision = portal_access_decision(user, capability, access=access)
    if not decision.allowed:
        return False
    team = fca.creator_id == user.pk or any(person.pk == user.pk for person in fca.participants.all())
    try:
        rows = fca.rows + (fca.report['rows'] if fca.report else [])
        cases = require_rows(user, access, rows, capability, case_lookup=case_lookup)
        if not team:
            for row in rows:
                resources = [scope_resource(row)]
                if row.get('case_id'):
                    resources.append(cases[row['case_id']])
                for resource in resources:
                    scoped = portal_access_decision(user, capability, access=access, resource=resource)
                    if not scoped.technical_override and (write or not {'OPERATIONS_ADMIN', 'BUSINESS_ADMIN'}.intersection(scoped.roles)):
                        return False
    except PermissionDenied:
        return False
    return True


def can_approve(fca, user, access):
    if not access or not fca or fca.completed_at or fca.report.get('approval'):
        return False
    # The same manager must cover every original and current row.
    from core.services.workflow_access import matching_capability_grants
    manager = {'grants': [g for g in access.get('grants', []) if g.role == 'BUSINESS_ADMIN']}
    if not manager['grants']:
        return False
    try:
        rows = fca.rows + fca.report.get('rows', [])
        cases = require_rows(user, manager, rows, 'portal.fca.approve')
        # Technical overrides alone cannot supply a manager's sign-off.
        for resource in [scope_resource(row) for row in rows] + list(cases.values()):
            if not matching_capability_grants('jawabu_portal', 'portal.fca.approve', access=manager, resource=resource):
                return False
    except PermissionDenied:
        return False
    return True


def retain_approval(fca, report, officers):
    if not fca or not fca.report.get('approval'):
        return
    def customers(rows):
        return sorted(tuple(str(r.get(k) or '') for k in
            ('kind', 'case_id', 'name', 'national_id', 'phone', 'group_id', 'branch', 'product')) for r in rows)
    if (report['visit_date'] == fca.visit_date.isoformat()
            and {o.pk for o in officers} == set(fca.participants.values_list('pk', flat=True))
            and customers(report['rows']) == customers(fca.rows)):
        report['approval'] = fca.report['approval']


def visit_result(farmer, day):
    # Audit dates, not today's case status, bind a late-entered visit to its day.
    events = getattr(farmer, 'fca_visit_events', None)
    if events is None:
        events = farmer.pipeline_events.filter(action__in=['jbl_visit_completed', 'jbl_outcome_recorded']).order_by('-occurred_at', '-created_at')
    outcome = None
    for event in events:
        facts = event.new_values or {}
        physical = event.action == 'jbl_visit_completed' and facts.get('visit_occurred', True)
        effective_day = facts.get('visit_date') if physical else timezone.localtime(event.occurred_at).date().isoformat()
        if effective_day == day.isoformat():
            comment = facts.get('comment') or ''
            if facts.get('status') == 'Rescheduled' and facts.get('next_visit_date'):
                try:
                    next_day = date.fromisoformat(facts['next_visit_date'])
                except (ValueError, TypeError):
                    pass  # Historical invalid dates must not prevent the report from opening.
                else:
                    comment = '\n'.join(filter(None, [comment, f'Rescheduled: {display_date(next_day)}']))
            result = dict(status=facts.get('status', ''), comments=comment,
                        actual_date=facts.get('visit_date', '') if physical else '',
                        actual_officer=facts.get('officer') or event.actor or '', event_id=str(event.pk),
                        recorded_at=event.occurred_at.isoformat())
            if physical:
                return result
            if outcome is None:
                outcome = result
    if farmer.jbl_visit_date == day:
        return dict(status=farmer.jbl_visit_status, comments=farmer.jbl_visit_comment,
                    actual_date=day.isoformat(), actual_officer=farmer.jbl_officer, event_id='')
    if outcome:
        return outcome
    return dict(status='No visit logged' if day < timezone.localdate() else '', comments='', actual_date='', actual_officer='', event_id='')


def identity(farmer):
    from hb_operations.deposits import recorded_deposit
    amount = recorded_deposit(farmer)
    return dict(name=farmer.customer_name, national_id=farmer.national_id, phone=farmer.primary_phone,
                location=', '.join(filter(None, [farmer.county, farmer.sub_county, farmer.village])), county=farmer.county or '',
                hb_staff=farmer.hb_sales_person, deposit=str(amount) if amount is not None else '')


def money(value):
    if value in (None, ''):
        return ''
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number > Decimal('999999999.99') or number != number.quantize(Decimal('.01')):
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise FcaError('Enter a non-negative amount with at most two decimal places.')
    return format(number, '.2f')


def text(value, limit=255):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 and c not in '\n\t\r' for c in value):
        raise FcaError('Text is invalid or too long.')
    return value.strip()


def clean_plan(user, access, body, previous=None):
    from core.services.jawabu_pipeline import jbl_visit_queue
    from hb_operations.deposits import deposit_state
    try:
        day = date.fromisoformat(body['visit_date'])
        if not isinstance(body['participant_ids'], list):
            raise ValueError
        people = list(dict.fromkeys(int(v) for v in body['participant_ids']))
    except (KeyError, TypeError, ValueError):
        raise FcaError('Choose a visit date and participating officers.')
    if not people or len(people) > 10:
        raise FcaError('Choose one to ten participating officers.')
    raw = body.get('rows')
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
        raise FcaError('Include between one and 100 FCA rows.')
    rows, seen = [], set()
    old = {(r.get('kind'), r.get('case_id')) for r in (previous.rows if previous and previous.visit_date == day else [])}
    for item in raw:
        if not isinstance(item, dict) or item.get('kind') not in {'appraisal', 'collection'}:
            raise FcaError('Choose an appraisal or collection row.')
        kind = item['kind']
        case_id = str(item.get('case_id') or '')
        row = dict(kind=kind, case_id=case_id)
        if case_id:
            try:
                farmer = JawabuFarmerMaster.objects.select_related('product').get(pk=uuid.UUID(case_id))
            except (ValueError, JawabuFarmerMaster.DoesNotExist):
                raise FcaError('A selected case is unavailable.')
            case_id = str(farmer.pk)
            row['case_id'] = case_id
            row.update(scope_for(farmer))
            row.update(identity(farmer))
            if (kind, case_id) in seen:
                raise FcaError('A case can occur only once per FCA section.')
            seen.add((kind, case_id))
            if kind == 'appraisal' and (kind, case_id) not in old:
                result = visit_result(farmer, day)
                logged = bool(result['event_id'] or result['actual_date'])
                if not logged and (not jbl_visit_queue().filter(pk=farmer.pk).exists() or deposit_state(farmer)['deposit_hold']):
                    raise FcaError('Select an eligible visit-queue case or a case with an outcome on this FCA date.')
        elif kind == 'collection':
            if item.get('group_id'):
                try:
                    group = GroupSheetConfiguration.objects.get(pk=item['group_id'])
                except (ValueError, TypeError, GroupSheetConfiguration.DoesNotExist):
                    raise FcaError('The collection customer’s Portal scope is unavailable.')
                row.update(group_id=str(group.pk), branch=text(item.get('branch', '')), product=text(item.get('product', '')))
            row.update({key: text(item.get(key, '')) for key in ('name', 'national_id', 'phone', 'location', 'county')})
            if not row['name']:
                raise FcaError('Enter the collection customer name.')
            if row['national_id'] and (not row['national_id'].isascii() or not row['national_id'].isdigit()):
                raise FcaError('ID Number must contain digits only.')
            if row['phone']:
                from core.services.fca import first_normalized_phone
                row['phone'] = first_normalized_phone(row['phone'])
                if not row['phone']:
                    raise FcaError('Enter a valid collection phone number.')
        else:
            raise FcaError('Appraisal rows must link to an existing case.')
        if kind == 'collection':
            row.update({key: money(item.get(key)) for key in ('balance', 'target', 'collected')})
            row['comments'] = text(item.get('comments', ''), 4000)
        rows.append(row)
    officers = list(get_user_model().objects.filter(pk__in=people, is_active=True))
    if len(officers) != len(people):
        raise FcaError('A participating officer is unavailable.')
    team = [(user, access)] + [(officer, user_access(officer, 'jawabu_portal')) for officer in officers]
    scoped = [row for row in rows if 'group_id' in row]
    for person, grants in team:
        require_rows(person, grants, scoped, 'portal.fca.write')
    if len(scoped) != len(rows):
        context = scoped or (previous.rows if previous else []) or collection_scopes(user, access)
        candidates = {(row['group_id'], row['branch'], row['product']) for row in context}
        shared = []
        for group_id, branch, product in sorted(candidates):
            scope = dict(group_id=group_id, branch=branch, product=product)
            if all(allowed(person, grants, 'portal.fca.write', scope_resource(scope)) for person, grants in team):
                shared.append(scope)
        if len(shared) != 1:
            raise FcaError('Add an existing case for this visiting team before adding a new collection customer so its Portal scope is clear.')
        for row in rows:
            if 'group_id' not in row:
                row.update(shared[0])
    for person, grants in team:
        require_rows(person, grants, rows, 'portal.fca.write')
    return day, officers, rows


def project(day, officers, rows, *, include_outcomes=True, prepared_by=''):
    result = []
    cases = {}
    if include_outcomes:
        events = JawabuPipelineEvent.objects.filter(action__in=['jbl_visit_completed', 'jbl_outcome_recorded']).order_by('-occurred_at', '-created_at')
        cases = {str(f.pk): f for f in JawabuFarmerMaster.objects.filter(pk__in=[row['case_id'] for row in rows if row['kind'] == 'appraisal'])
                 .prefetch_related(Prefetch('pipeline_events', queryset=events, to_attr='fca_visit_events'))}
    for source in rows:
        row = dict(source)
        if row['kind'] == 'appraisal':
            if include_outcomes and row['case_id'] not in cases:
                raise PermissionDenied
            row.update(visit_result(cases[row['case_id']], day) if include_outcomes else dict(status='', comments='', actual_date='', actual_officer='', event_id=''))
            if include_outcomes:
                from core.services.jawabu_pipeline import current_pipeline_state_label
                farmer = cases[row['case_id']]
                row['pipeline'] = current_pipeline_state_label(farmer)
                if not row['event_id'] and not row['actual_date'] and day <= timezone.localdate():
                    row['status'] = 'No visit logged'
                    if farmer.jbl_visit_date:
                        row['other_visit'] = display_date(farmer.jbl_visit_date)
        elif not include_outcomes:
            row.update(collected='', comments='')
        result.append(row)
    now = timezone.localtime()
    return dict(visit_date=day.isoformat(), officers=[o.get_full_name() or o.username for o in officers],
                prepared_by=prepared_by, layout_version=3,
                generated_at=f'{display_date(now.date())} {now:%H:%M}', include_outcomes=include_outcomes, rows=result)


def report_hash(report):
    return hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()


def current_report(fca):
    if fca.completed_at:
        return fca.report
    report = project(fca.visit_date, fca.participants.all(), fca.rows,
                     include_outcomes=fca.visit_date <= timezone.localdate(),
                     prepared_by=fca.report.get('prepared_by') or fca.creator.get_full_name() or fca.creator.username)
    if fca.report.get('approval'):
        report['approval'] = fca.report['approval']
    report['officers'] = fca.report.get('officers', report['officers'])
    report['lifecycle_status'] = fca.status
    updated = max([fca.updated_at] + [datetime.fromisoformat(row['recorded_at']) for row in report['rows'] if row.get('recorded_at')])
    updated = timezone.localtime(updated)
    report['generated_at'] = f'{display_date(updated.date())} {updated:%H:%M}'
    return report


def duplicate_warnings(day, rows, user, access, exclude=None):
    ids = {r['case_id'] for r in rows if r['case_id']}
    warnings = []
    for other in Fca.objects.filter(visit_date=day).exclude(pk=exclude):
        matches = ids.intersection(r.get('case_id') for r in other.rows)
        if matches:
            # Do not disclose another officer's private plan or hidden roster.
            reference = other.reference if can_open(other, user, access) else 'another FCA'
            warnings.append(f'{len(matches)} selected case(s) also appear in {reference} on this date. You may continue.')
    return warnings


def serialize(fca, user, access, report=None):
    writable = can_open(fca, user, access, write=True) and not fca.completed_at
    return dict(id=str(fca.pk), reference=fca.reference, visit_date=fca.visit_date.isoformat(), revision=fca.revision,
                participant_ids=list(fca.officer_memberships.values_list('officer_id', flat=True)),
                rows=fca.rows, report=report if report is not None else current_report(fca), can_edit=bool(writable), can_approve=can_approve(fca, user, access),
                status=fca.status, can_complete=bool(writable and fca.visit_date <= timezone.localdate()),
                completed_at=fca.completed_at.isoformat() if fca.completed_at else '',
                completed_by=(fca.completed_by.get_full_name() or fca.completed_by.username) if fca.completed_by_id else '')


@transaction.atomic
def save_plan(user, access, body, key, fca_id=None):
    if not key:
        raise FcaError('A request retry key is required.')
    # Serialize actor retries without blocking participants' foreign-key references.
    get_user_model().objects.select_for_update(no_key=True).get(pk=user.pk)
    operation_id = uuid.uuid5(uuid.NAMESPACE_URL, f'portal-fca:{user.pk}:{key}')
    receipt_key = f'portal-fca:{operation_id}'
    digest = hashlib.sha256(json.dumps({'body': body, 'fca_id': str(fca_id or '')}, sort_keys=True).encode()).hexdigest()
    receipt = ComplianceAuditEvent.objects.filter(deduplication_key=receipt_key).first()
    approve = body.get("action") == "approve"
    if receipt:
        if receipt.metadata.get('payload_hash') != digest:
            raise FcaError('This retry key was used for different FCA data.')
        fca = Fca.objects.get(pk=receipt.subject_id)
        if not can_open(fca, user, access, write=not approve):
            raise PermissionDenied
        return fca
    fca = Fca.objects.select_for_update().get(pk=fca_id) if fca_id else None
    if fca and not can_open(fca, user, access, write=not approve):
        raise PermissionDenied
    if approve:
        if not can_approve(fca, user, access):
            raise PermissionDenied
        if body.get('revision') != fca.revision:
            raise FcaError('The plan changed. Reopen the FCA before approving.')
        from core.services.presentation import display_name
        approval = dict(name=display_name(user.get_full_name() or user.username), actor_id=user.pk,
                        at=timezone.now().isoformat(), plan_revision=fca.revision)
        fca.report = {**fca.report, 'approval': approval}
        fca.revision += 1
        fca.save()
        record_event(workflow='jawabu_portal', action='fca_approved', subject_type='portal_fca',
                     subject_id=str(fca.pk), actor=user, deduplication_key=receipt_key,
                     request_id=key, sensitive=True, after_values=approval,
                     metadata={'payload_hash': digest, 'revision': fca.revision})
        return fca
    if fca and body.get('revision') != fca.revision:
        raise FcaError('This FCA changed. Reopen it before saving again.')
    if fca and fca.completed_at:
        raise FcaError('This FCA is complete and cannot be changed.')
    if body.get('action') == 'complete':
        if not fca or fca.visit_date > timezone.localdate():
            raise FcaError('An FCA can be completed on or after its visit date.')
        ids = sorted({row['case_id'] for row in fca.rows if row.get('case_id')})
        list(JawabuFarmerMaster.objects.select_for_update(no_key=True).filter(pk__in=ids).order_by('pk'))
        if not can_open(fca, user, access, write=True):
            raise PermissionDenied
        report = current_report(fca)
        if body.get('report_hash') != report_hash(report):
            raise FcaError('Visit results changed. Reopen this FCA and review them before completing it.')
        fca.completed_at, fca.completed_by = timezone.now(), user
        now = timezone.localtime(fca.completed_at)
        report['generated_at'] = f'{display_date(now.date())} {now:%H:%M}'
        report['lifecycle_status'] = 'closed'
        fca.report = report
        fca.revision += 1
        fca.save()
        record_event(workflow='jawabu_portal', action='fca_completed', subject_type='portal_fca', subject_id=str(fca.pk),
                     actor=user, deduplication_key=receipt_key, request_id=key, sensitive=True,
                     after_values={'completed_at': fca.completed_at.isoformat(), 'completed_by': user.pk},
                     metadata={'payload_hash': digest, 'revision': fca.revision, 'reference': fca.reference, 'report_hash': report_hash(report)})
        return fca
    day, officers, rows = clean_plan(user, access, body, fca)
    report = project(day, officers, rows, include_outcomes=day <= timezone.localdate(),
                     prepared_by=user.get_full_name() or user.username)
    retain_approval(fca, report, officers)
    before = dict(rows=fca.rows, visit_date=fca.visit_date.isoformat()) if fca else {}
    if fca:
        fca.visit_date, fca.rows, fca.report = day, rows, report
        fca.revision += 1
        fca.save()
        fca.officer_memberships.exclude(officer__in=officers).delete()
    else:
        fca = Fca.objects.create(id=operation_id, creator=user, visit_date=day, rows=rows, report=report)
        FcaNumber.objects.create(fca=fca)
    for officer in officers:
        FcaParticipant.objects.get_or_create(fca=fca, officer=officer)
    record_event(workflow='jawabu_portal', action='fca_generated' if report else 'fca_saved',
                 subject_type='portal_fca', subject_id=str(fca.pk), actor=user,
                 deduplication_key=receipt_key, request_id=key, sensitive=True,
                 before_values=before, after_values=dict(rows=rows, visit_date=day.isoformat(), participant_ids=[o.pk for o in officers]),
                 metadata={'payload_hash': digest, 'revision': fca.revision, 'reference': fca.reference})
    return fca


def scoped_cases(user, access):
    return scope_portal_case_queryset(JawabuFarmerMaster.objects.select_related('product'), user,
                                      'portal.fca.write', access=access)
