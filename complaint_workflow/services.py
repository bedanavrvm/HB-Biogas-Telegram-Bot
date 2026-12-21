"""Complaint ownership and verification. The roster never supplies a permission."""
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import AccessGrant, CaseUpdate, ComplaintCaseControl, ComplaintCaseEvent, GroupSheetConfiguration, ParsedMessage
from core.services import complaint_cases as cases
from core.services.workflow_access import workflow_access_decision
from .models import BranchTeam, CaseWorkflow

VERIFY = 'complaint.case.verify'


def grants(group, role):
    return AccessGrant.objects.filter(workflow='complaint_cases', role=role, active=True, product='',
        user__is_active=True).filter(Q(group_configuration__group_id=group.group_id) |
        Q(group_configuration__isnull=True)).select_related('user__staff_profile')


def eligible(group, role, branch):
    return grants(group, role).filter(Q(branch='') | Q(branch__iexact=branch))


def permitted(group, actor, role, branch=''):
    key = 'complaint.case.manage' if role == 'MANAGER' else 'complaint.queue.view'
    result = workflow_access_decision(actor.user, 'complaint_cases', key, access=actor.access,
        group_configuration=group, branch=branch)
    return result.allowed and role in (result.roles or actor.roles or (actor.role,))


def resolution_days(group_id):
    return GroupSheetConfiguration.objects.filter(group_id=group_id).values_list(
        'complaint_resolution_days', flat=True).first() or 5


@transaction.atomic
def set_target(group, actor, data):
    from core.services.compliance_audit import record_event
    if not permitted(group, actor, 'IT'):
        raise cases.ComplaintCaseError('Only Complaints IT can change the resolution target.')
    from core.models import ComplianceAuditEvent
    request_id = str(data.get('client_request_id') or '').strip()
    if not request_id or len(request_id) > 128:
        raise cases.ComplaintCaseError('A valid request ID is required.')
    days = data.get('resolution_days')
    if type(days) is not int or not 1 <= days <= 365:
        raise cases.ComplaintCaseError('Enter 1 to 365 whole days.')
    row = GroupSheetConfiguration.objects.select_for_update().get(group_id=group.group_id)
    key = f'complaint-target:{row.pk}:{actor.user.pk}:{request_id}'
    if ComplianceAuditEvent.objects.filter(deduplication_key=key).exists():
        return
    old = row.complaint_resolution_days
    if old == days:
        return
    if old != data.get('previous_days'):
        raise cases.ComplaintCaseError('Target changed. Refresh settings.')
    row.complaint_resolution_days = days
    row.save(update_fields=['complaint_resolution_days'])
    record_event(workflow='complaint_cases', action='complaint.target.updated', actor=actor.user,
        subject_type='group', subject_id=str(row.pk), source_model='GroupSheetConfiguration',
        source_event_id=request_id, deduplication_key=key,
        before_values={'days': old}, after_values={'days': days})


def directory(group, actor):
    admin = permitted(group, actor, 'IT')
    manager = permitted(group, actor, 'MANAGER')
    from .channels import options
    result = {'alerts': options(group, actor, admin), 'edit': admin, 'manage': manager, 'officers': [], 'managers': [], 'teams': []}
    if admin:
        result['resolution_days'] = resolution_days(group.group_id)
    if not (admin or manager or (actor.role == 'MANAGER' and cases.actor_can(group, actor, 'complaint.case.create'))):
        return result
    for role, key in [('OFFICER', 'officers'), ('MANAGER', 'managers')]:
        if role == 'MANAGER' and not (admin or manager):
            continue
        people = {}
        for grant in grants(group, role):
            user = grant.user
            person = people.setdefault(user.pk, {'id': str(user.pk), 'name': cases.display_name(
                user.get_full_name() or user.get_username()), 'scopes': []})
            person['scopes'].append(grant.branch or '*')
            if admin or manager:
                person['linked'] = bool(getattr(getattr(user, 'staff_profile', None), 'telegram_id', ''))
        result[key] = sorted(people.values(), key=lambda p: p['name'])
    for team in BranchTeam.objects.filter(group__group_id=group.group_id).select_related('branch').prefetch_related('officers'):
        result['teams'].append({'branch': team.branch.name, 'manager': str(team.manager_id or '') if admin or manager else '',
            'officers': [str(u.pk) for u in team.officers.all()], 'revision': team.revision})
    return result


@transaction.atomic
def save_team(group, actor, data):
    branch = cases.resolve_branch(data.get('branch'))
    if not branch or not permitted(group, actor, 'IT', branch.name):
        raise cases.ComplaintCaseError('Only Complaints IT can edit this branch team.')
    row = GroupSheetConfiguration.objects.get(group_id=group.group_id)
    manager = str(data.get('manager') or '')
    people = data.get('officers')
    if not isinstance(people, list) or len(people) > 500:
        raise cases.ComplaintCaseError('Select eligible officers.')
    officers = sorted(set(map(str, people)))
    if (manager and manager not in {str(g.user_id) for g in eligible(group, 'MANAGER', branch.name)}) or (
            set(officers) - {str(g.user_id) for g in eligible(group, 'OFFICER', branch.name)}):
        raise cases.ComplaintCaseError('Select active Complaints staff with access to this branch.')
    team, _ = BranchTeam.objects.select_for_update().get_or_create(group=row, branch=branch)
    if str(team.manager_id or '') == manager and sorted(map(str, team.officers.values_list('pk', flat=True))) == officers:
        return
    if str(team.revision) != str(data.get('revision')):
        raise cases.ComplaintCaseError('Team changed. Refresh before saving.')
    team.manager_id = manager or None
    team.revision += 1
    team.save()
    team.officers.set(officers)
    from core.services.compliance_audit import record_event
    record_event(workflow='complaint_cases', action='complaint.team.updated', origin='human', actor=actor.user,
        subject_type='branch_team', subject_id=str(team.pk), source_model='BranchTeam',
        source_event_id=f'{team.pk}:{team.revision}', deduplication_key=f'complaint-team:{team.pk}:{team.revision}',
        after_values={'branch': branch.name, 'manager': manager, 'officers': officers})


def owner(group, actor, branch, fields, *, creating=False, preferred=None):
    officer = str(fields.get('assigned_to_id') or '')
    auto = creating and actor.role == 'OFFICER' and not permitted(group, actor, 'MANAGER', branch.name if branch else '')
    if auto:
        officer = str(actor.user.pk)
    if not branch:
        branch = cases.resolve_branch(fields.get('routing_branch'))
        if not branch and officer.isdigit():
            teams = list(BranchTeam.objects.filter(group__group_id=group.group_id, officers__pk=officer,
                branch__active=True).select_related('branch')[:2])
            if len(teams) == 1:
                branch = teams[0].branch
    available = {str(g.user_id): g.user for g in eligible(group, 'OFFICER', branch.name if branch else '')}
    if creating and (auto or not officer) and str(preferred) in available:
        officer = str(preferred)
    if creating and not officer and len(available) == 1:
        officer = next(iter(available))
    if officer not in available:
        raise cases.ComplaintCaseError('Select a responsible JBL officer for this branch.')
    if not branch and BranchTeam.objects.filter(group__group_id=group.group_id, officers=available[officer]).exists():
        raise cases.ComplaintCaseError('Select the responsible branch.')
    return available[officer], branch


def related(group, actor, customer_id, customer, match):
    rows = cases._case_queryset(group.group_id, actor=actor)
    if match in ('conflict', 'ambiguous') or not cases.actor_can(group, actor, 'complaint.queue.view'):
        return rows.none()
    ids = Q(pk__in=[])
    if customer_id and customer_id.isdigit():
        ids |= Q(customer_id=customer_id)
    if customer and match == 'exact_id':
        ids |= Q(complaint_control__customer=customer, complaint_control__customer_match_status='exact_id')
    return rows.filter(ids, complaint_control__isnull=False).exclude(
        complaint_control__customer_match_status__in=['conflict', 'ambiguous'])


def initialize(group, actor, case, control, fields):
    branch = control.branch_ref
    previous = None
    if fields.get('repeat_of'):
        previous = related(group, actor, case.customer_id, control.customer, control.customer_match_status).filter(
            message_id=fields['repeat_of'], complaint_status='Closed', complaint_control__addressed_to=control.addressed_to).first()
        if not previous:
            raise cases.ComplaintCaseError('Select a closed complaint for this customer and reporting team.')
    if control.addressed_to == 'HB':
        preferred = previous.complaint_control.assigned_to_id if previous else None
        officer, branch = owner(group, actor, branch, fields, creating=True, preferred=preferred)
        control.assigned_to = officer
        control.assigned_at = timezone.now()
        control.save(update_fields=['assigned_to', 'assigned_at'])
    CaseWorkflow.objects.create(control=control, routing_branch=branch if not control.branch_ref_id else None,
        repeat_of=previous.complaint_control if previous else None)


def actions(group, actor, case):
    if case.source != 'complaint_mini_app':
        return {}
    control = case.complaint_control
    status = case.complaint_status
    return {'close': False, 'reopen': False,
        'action': status in ('Open', 'Acknowledged') and cases.actor_can(group, actor, 'complaint.case.close', case),
        'verify': status == 'Actioned' and cases.actor_can(group, actor, VERIFY, case),
        'assign': status != 'Closed' and permitted(group, actor, 'MANAGER', case.branch_region),
        'repeat': status == 'Closed' and (actor.role == 'HB_STAFF') == (control.addressed_to == 'JBL')
            and cases.actor_can(group, actor, 'complaint.case.create')}


def detail(group, actor, case):
    control = case.complaint_control
    flow = getattr(control, 'workflow', None)
    rows = related(group, actor, case.customer_id, control.customer, control.customer_match_status).exclude(
        pk=case.pk).select_related('complaint_control__workflow')
    action = (case.case_updates.filter(source='mini_app', new_status='Actioned').exclude(
        old_status='Actioned').order_by('-created_at', '-pk').values('resolution_text', 'updated_by').first()
        if case.complaint_status == 'Actioned' else None)
    returned = (case.case_updates.filter(source='mini_app', old_status='Actioned', new_status='Open')
                .order_by('-created_at', '-pk').first() if case.complaint_status in ('Open', 'Acknowledged') else None)
    return {'workflow_version': flow.version if flow else 1,
        'return_note': returned.resolution_text if returned else '',
        'returned_by': cases.display_name(returned.updated_by) if returned else '',
        'returned_at': cases.format_datetime(returned.created_at) if returned else '',
        'assigned_to_id': str(control.assigned_to_id or ''),
        'assigned_to': cases.display_name(control.assigned_to.get_full_name() or control.assigned_to.get_username()) if control.assigned_to else '',
        'routing_branch': case.branch_region or (flow.routing_branch.name if flow and flow.routing_branch else ''),
        'action_note': action['resolution_text'] if action else '',
        'actioned_by': cases.display_name(action['updated_by']) if action else '',
        'actioned_at': cases.format_datetime(flow.actioned_at) if flow else '',
        'related_cases': [{'case_id': item.message_id, 'reference': item.complaint_control.reference_number,
            'date': cases.format_datetime(item.timestamp)[:10], 'status': item.complaint_status,
            'relation': 'Repeat of' if flow and flow.repeat_of_id == item.complaint_control.pk else
            'Repeated in' if getattr(getattr(item.complaint_control, 'workflow', None), 'repeat_of_id', None) == control.pk else ''}
            for item in rows]}


@transaction.atomic
def assign(group, actor, key, data):
    case = ParsedMessage.objects.select_for_update().filter(group_id=group.group_id, message_id=key,
        source='complaint_mini_app').first()
    if not case or not cases.actor_can(group, actor, 'complaint.queue.view', case):
        raise cases.ComplaintCaseError('Complaint unavailable.')
    control = ComplaintCaseControl.objects.select_for_update().get(parsed_message=case)
    if not permitted(group, actor, 'MANAGER', case.branch_region):
        raise cases.ComplaintCaseError('Only a manager can assign complaints.')
    officer, branch = owner(group, actor, control.branch_ref, data)
    if not permitted(group, actor, 'MANAGER', branch.name if branch else ''):
        raise cases.ComplaintCaseError('Only a manager for this branch can assign the complaint.')
    request_id = cases.create_request_id(data.get('client_request_id'))
    digest = cases.mutation_payload_hash({'actor':actor.user.pk,'officer':officer.pk,'branch':branch})
    event = control.events.filter(request_id=request_id).first()
    if event and event.payload_hash == digest:
        return
    if event or case.complaint_status == 'Closed' or str(control.revision) != str(data.get('expected_revision')):
        raise cases.ComplaintCaseConflict('Refresh this complaint before assigning.', current_revision=control.revision)
    before = cases.control_snapshot(control, case)
    case.complaint_control = control
    control.assigned_to = officer
    control.assigned_at = timezone.now()
    control.revision += 1
    control.save(update_fields=['assigned_to','assigned_at','revision','updated_at'])
    if not control.branch_ref_id:
        CaseWorkflow.objects.filter(control=control).update(routing_branch=branch)
    note = 'Assigned to ' + cases.display_name(officer.get_full_name() or officer.get_username())
    update = CaseUpdate.objects.create(parsed_message=case, group_id=case.group_id, updated_by=actor.name,
        old_status=case.complaint_status, new_status=case.complaint_status, resolution_text=note,
        source='assignment', client_request_id=request_id, sync_status='not_required')
    ComplaintCaseEvent.objects.create(case=control, revision=control.revision, actor=actor.user, actor_label=actor.name,
        request_id=request_id, action='assigned', payload_hash=digest, before_values=before,
        after_values=cases.control_snapshot(control, case))
    cases.record_complaint_update(update, case, actor, action='complaint.case.assigned')
    from complaint_publications.services import queue_sheet
    queue_sheet(group, case)
