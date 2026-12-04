from django.db import migrations


def apply_policy(apps, schema_editor):
    Control = apps.get_model('core', 'ComplaintCaseControl')
    Update = apps.get_model('core', 'CaseUpdate')
    controls = Control.objects.filter(addressed_to='JBL')
    controls.update(sync_status='not_required', sync_error='')
    Update.objects.filter(parsed_message_id__in=controls.values('parsed_message_id')).update(sync_status='not_required', sync_error='')


class Migration(migrations.Migration):
    dependencies = [('core', '0216_complaint_receiving_team')]
    operations = [migrations.RunPython(apply_policy, migrations.RunPython.noop)]
