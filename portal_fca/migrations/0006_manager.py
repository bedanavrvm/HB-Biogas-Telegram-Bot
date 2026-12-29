from django.db import migrations


def seed(apps, schema_editor):
    policy = apps.get_model("core", "WorkflowRoleCapability")
    audit = apps.get_model("core", "WorkflowRoleCapabilityAuditEvent")
    state = apps.get_model("core", "AccessControlPolicyState")
    changed = []
    for key in ("portal.fca.view", "portal.fca.approve"):
        _, created = policy.objects.get_or_create(workflow="jawabu_portal", role="BUSINESS_ADMIN",
            capability_key=key, defaults={"enabled": True, "effect": "allow"})
        if created:
            changed.append(key)
    if changed:
        audit.objects.create(workflow="jawabu_portal", role="BUSINESS_ADMIN", source="portal_fca_0006",
            changes={"capabilities": changed, "reason": "Optional Head of Rural FCA approval"})
        row, _ = state.objects.get_or_create(singleton=1)
        row.version += 1
        row.save(update_fields=["version", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("portal_fca", "0005_completion")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
