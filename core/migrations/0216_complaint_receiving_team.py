from django.db import migrations, models


def apply_policy(apps, schema_editor):
    Policy = apps.get_model('core', 'WorkflowRoleCapability')
    Audit = apps.get_model('core', 'WorkflowRoleCapabilityAuditEvent')
    State = apps.get_model('core', 'AccessControlPolicyState')
    additions = {
        'HB_STAFF': ['complaint.case.create', 'complaint.case.verification.comment', 'complaint.case.reopen'],
        'OFFICER': ['complaint.case.close', 'complaint.case.comment'],
        'MANAGER': ['complaint.case.close', 'complaint.case.comment'],
    }
    for role, keys in additions.items():
        for key in keys:
            Policy.objects.update_or_create(workflow='complaint_cases', role=role, capability_key=key,
                                           defaults={'enabled': True, 'effect': 'allow'})
        Audit.objects.create(workflow='complaint_cases', role=role, source='complaint_routing_0216',
            changes={'reason': 'Two-way complaints; case receiving team restricts resolution and reporting team verifies or reopens.', 'capabilities': keys})
    state, _ = State.objects.get_or_create(singleton=1)
    state.version += 1
    state.save(update_fields=['version', 'updated_at'])
    Config = apps.get_model('core', 'GroupSheetConfiguration')
    for config in Config.objects.all().iterator():
        if (config.workflow or {}).get('type', 'case') != 'case':
            continue
        if not isinstance(config.sheet_schema, dict) or str(config.sheet_schema.get('schema_version')) != '2':
            continue  # Custom legacy schemas retain their explicit mappings.
        schema = dict(config.sheet_schema or {})
        if 'resolution_comments' not in (schema.get('field_headers') or {}):
            continue
        schema['field_headers'] = {**schema['field_headers'], 'reported_by': 'Reported By',
                                  'jbl_verification_comments': 'Verification Comments', 'addressed_to': 'Addressed To'}
        for key in ('field_order', 'case_update_fields', 'bot_writable_fields'):
            if isinstance(schema.get(key), list) and 'addressed_to' not in schema[key]:
                schema[key].append('addressed_to')
        if isinstance(schema.get('columns'), list):
            schema['columns'] = [{'JBL Reported By': 'Reported By', 'JBL Verification Comments': 'Verification Comments'}.get(value, value) for value in schema['columns']]
            if 'Addressed To' not in schema['columns']:
                schema['columns'].append('Addressed To')
        config.sheet_schema = schema
        config.save(update_fields=['sheet_schema'])


class Migration(migrations.Migration):
    dependencies = [('core', '0215_jawabufarmermaster_jbl_next_visit_date')]
    operations = [
        migrations.AddField(model_name='complaintcasecontrol', name='addressed_to', field=models.CharField(
            max_length=3, choices=[('HB', 'HomeBiogas'), ('JBL', 'JBL')], default='HB', db_default='HB', editable=False,
            db_comment='Receiving team fixed at complaint creation; historical complaints default to HomeBiogas.')),
        migrations.AddConstraint(model_name='complaintcasecontrol', constraint=models.CheckConstraint(
            condition=models.Q(addressed_to__in=['HB', 'JBL']), name='complaint_case_addressed_team')),
        migrations.RunPython(apply_policy),
    ]
