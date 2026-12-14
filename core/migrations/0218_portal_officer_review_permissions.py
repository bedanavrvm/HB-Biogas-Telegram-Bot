from django.db import migrations


def seed(apps, schema_editor):
    Policy = apps.get_model("core", "WorkflowRoleCapability")
    Audit = apps.get_model("core", "WorkflowRoleCapabilityAuditEvent")
    State = apps.get_model("core", "AccessControlPolicyState")
    # Preserve existing configured generation authority before extending review.
    roles = set(
        Policy.objects.filter(
            workflow="jawabu_portal", capability_key="portal.payment.review", effect="allow"
        ).values_list("role", flat=True)
    )
    if any(
        "portal.payment.review" in (row.changes or {}).get("capabilities", [])
        for row in Audit.objects.filter(source="portal_officer_reviews_0218", role="JBL_OFFICER")
    ):
        roles.discard("JBL_OFFICER")
    grants = [(role, "portal.payment.generate") for role in roles | {"BUSINESS_ADMIN"}]
    grants += [
        ("JBL_OFFICER", key)
        for key in ("portal.credit_queue.view", "portal.credit.write", "portal.payment.view", "portal.payment.review")
    ]
    changed = False
    for role, key in grants:
        _, created = Policy.objects.get_or_create(
            workflow="jawabu_portal", role=role, capability_key=key, defaults={"enabled": True, "effect": "allow"}
        )
        if created:
            changed = True
            Audit.objects.create(
                workflow="jawabu_portal",
                role=role,
                source="portal_officer_reviews_0218",
                changes={
                    "capabilities": [key],
                    "reason": "Officer credit and payment case reviews; separate workbook generation.",
                },
            )
    if changed:
        state, _ = State.objects.get_or_create(singleton=1)
        state.version += 1
        state.save(update_fields=["version", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("core", "0217_hb_complaints_without_sheet_projection")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
