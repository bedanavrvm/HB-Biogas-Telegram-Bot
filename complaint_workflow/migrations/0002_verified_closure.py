from datetime import timedelta
from django.db import migrations, models


def adopt(apps, schema_editor):
    Policy = apps.get_model('core', 'WorkflowRoleCapability')
    Audit = apps.get_model('core', 'WorkflowRoleCapabilityAuditEvent')
    State = apps.get_model('core', 'AccessControlPolicyState')
    for role in ('MANAGER', 'OFFICER', 'HB_STAFF'):
        _, created = Policy.objects.get_or_create(workflow='complaint_cases', role=role,
            capability_key='complaint.case.verify', defaults={'enabled': True, 'effect': 'allow'})
        if created:
            Audit.objects.create(workflow='complaint_cases', role=role, source='complaint_verification_v2',
                changes={'reason': 'Reporting team verifies native fixes.', 'capabilities': ['complaint.case.verify']})
    state, _ = State.objects.get_or_create(singleton=1)
    state.version += 1
    state.save(update_fields=['version', 'updated_at'])
    Control = apps.get_model('core', 'ComplaintCaseControl')
    Workflow = apps.get_model('complaint_workflow', 'CaseWorkflow')
    Grant = apps.get_model('core', 'AccessGrant')
    Job = apps.get_model('core', 'IntegrationOperation')
    projecting = set(apps.get_model('core', 'GroupSheetConfiguration').objects.filter(
        complaint_sheet_projection_enabled=True).values_list('group_id', flat=True))
    for control in Control.objects.filter(parsed_message__source='complaint_mini_app',
            parsed_message__complaint_status__in=['Open', 'Reopened', 'In Progress', ''],
            workflow__isnull=True).select_related('parsed_message').iterator():
        case = control.parsed_message
        before = {'status': case.complaint_status, 'sla_target_hours': control.sla_target_hours,
                  'assigned_to_id': str(control.assigned_to_id or '')}
        start = case.timestamp or control.sla_started_at or case.created_at
        event = control.events.filter(action='created').first()
        if not control.assigned_to_id and event and event.actor_id and control.addressed_to == 'HB':
            eligible = Grant.objects.filter(workflow='complaint_cases', role='OFFICER', user_id=event.actor_id,
                user__is_active=True, active=True, product='').filter(
                models.Q(group_configuration__isnull=True) | models.Q(group_configuration__group_id=case.group_id)
            ).filter(models.Q(branch='') | models.Q(branch__iexact=case.branch_region))
            if eligible.exists():
                control.assigned_to_id = event.actor_id
                control.assigned_at = event.created_at
        control.sla_started_at = start
        control.sla_due_at = start + timedelta(hours=120)
        control.sla_target_hours = 120
        comments = case.case_updates.filter(source='mini_app_comment').exclude(resolution_text='')
        reopened = case.case_updates.filter(old_status='Closed', new_status='Reopened').order_by(
            '-created_at').values_list('created_at', flat=True).first()
        if reopened:
            comments = comments.filter(created_at__gt=reopened)
        case.complaint_status = 'Acknowledged' if comments.exists() else 'Open'
        case.save(update_fields=['complaint_status'])
        control.revision += 1
        if control.addressed_to == 'HB' and case.group_id in projecting:
            control.sync_status = 'pending'
            Job.objects.get_or_create(
                deduplication_key=f'complaint-browser-sheet:{control.pk}:{control.revision}',
                defaults={'integration': 'google_sheets', 'operation_type': 'complaint_browser.sheet',
                          'source_model': 'ComplaintCaseControl', 'source_id': str(control.pk),
                          'max_attempts': 8, 'metadata': {'group_id': case.group_id, 'revision': control.revision}})
        control.save(update_fields=['revision', 'sync_status', 'sla_started_at', 'sla_target_hours',
                                    'sla_due_at', 'assigned_to', 'assigned_at'])
        control.events.create(revision=control.revision, action='verification_enabled', actor_label='SYSTEM',
            request_id='adopt-verification-v2', before_values=before, after_values={
                'status': case.complaint_status, 'sla_target_hours': 120,
                'assigned_to_id': str(control.assigned_to_id or '')})
        Workflow.objects.create(control=control)


class Migration(migrations.Migration):
    dependencies = [('complaint_workflow', '0001_initial')]
    operations = [migrations.RunPython(adopt, migrations.RunPython.noop)]
