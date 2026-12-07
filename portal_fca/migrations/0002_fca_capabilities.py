"""Approved independent Portal FCA grants; refresh already-open sessions."""
from django.db import migrations

GRANTS = [('JBL_OFFICER', 'portal.fca.view'), ('JBL_OFFICER', 'portal.fca.write'),
          ('OPERATIONS_ADMIN', 'portal.fca.view')]


def update(apps, reverse=False):
    Policy = apps.get_model('core', 'WorkflowRoleCapability')
    Audit = apps.get_model('core', 'WorkflowRoleCapabilityAuditEvent')
    State = apps.get_model('core', 'AccessControlPolicyState')
    changed = False
    for role, key in GRANTS:
        query = dict(workflow='jawabu_portal', role=role, capability_key=key)
        if reverse:
            modified = bool(Policy.objects.filter(**query, enabled=True, effect='allow').delete()[0])
        else:
            _, modified = Policy.objects.get_or_create(**query, defaults={'enabled': True, 'effect': 'allow'})
        if modified:
            changed = True
            Audit.objects.create(workflow='jawabu_portal', role=role, actor=None, source='portal_fca_0002',
                changes={'capabilities': [key], 'reversed': reverse, 'reason': 'Approved daily FCA: officer team edits; Operations reads.'})
    if changed:
        state, _ = State.objects.get_or_create(singleton=1)
        state.version += 1
        state.save(update_fields=['version', 'updated_at'])


def seed(apps, schema_editor):
    update(apps)


def unseed(apps, schema_editor):
    update(apps, reverse=True)


class Migration(migrations.Migration):
    dependencies = [('portal_fca', '0001_initial'), ('core', '0217_hb_complaints_without_sheet_projection')]
    operations = [migrations.RunPython(seed, unseed)]
