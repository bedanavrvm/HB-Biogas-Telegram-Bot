from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import (
    AccessGrant,
    ComplianceAuditChainState,
    GroupSheetConfiguration,
    JawabuFarmerMaster,
    OperationalLocation,
    WorkflowRoleCapability,
)
from core.services.portal_permissions import portal_access_decision, scope_portal_case_queryset
from core.services.telegram_identity import user_access
from .teams import route_intake, settings


class BranchTests(TestCase):
    def setUp(self):
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        self.group = GroupSheetConfiguration.objects.create(group_id="-20", enabled=True, workflow={"type": "jawabu"})
        self.other = GroupSheetConfiguration.objects.create(group_id="-21", enabled=True, workflow={"type": "jawabu"})

        def staff(role, username):
            user = get_user_model().objects.create_user(username)
            AccessGrant.objects.create(user=user, workflow="jawabu_portal", role=role)
            return user

        self.it = staff("IT", "it")
        self.east = staff("JBL_OFFICER", "east")
        self.west = staff("JBL_OFFICER", "west")
        manager = staff("BUSINESS_ADMIN", "manager")
        for cap in ["portal.case.read", "portal.jbl_visit.write", "portal.jbl_lead.create", "portal.jbl_queue.view"]:
            WorkflowRoleCapability.objects.get_or_create(
                workflow="jawabu_portal", role="JBL_OFFICER", capability_key=cap, defaults={"effect": "allow"}
            )

        def loc(kind, label, parent=None):
            return OperationalLocation.objects.create(name=label, code=label, location_type=kind, parent=parent)

        loc("branch", "East")
        loc("branch", "West")
        central = loc("county", "Central")
        loc("sub_county", "Westside", central)
        loc("sub_county", "Eastside", central)
        self.payload = dict(
            group=str(self.group.pk),
            version=0,
            teams=[
                dict(
                    branch="East",
                    manager=str(manager.pk),
                    officers=[str(self.east.pk)],
                    counties=["CENTRAL"],
                    exceptions=[],
                ),
                dict(
                    branch="West",
                    manager=str(manager.pk),
                    officers=[str(self.west.pk)],
                    counties=[],
                    exceptions=["WESTSIDE"],
                ),
            ],
        )

    def activate(self):
        preview = settings(self.it, dict(self.payload, action="teams_preview"))
        settings(self.it, dict(self.payload, action="teams_activate", token=preview["token"]))
        self.group.refresh_from_db()

    def test_eco_default(self):
        from .teams import eco_county
        self.assertEqual(eco_county(self.group, "HB-ECOCONSERVE"), "Nakuru")
        self.assertEqual(eco_county(self.group, "Other"), "")
        data = dict(self.payload, action="teams_county", county="Central")
        with self.assertRaises(PermissionError):
            settings(self.east, data)
        settings(self.it, data)
        self.group.refresh_from_db()
        self.assertEqual(eco_county(self.group, "Eco Conserve"), "Central")
        settings(self.it, dict(data, version=1, county=""))
        self.group.refresh_from_db()
        self.assertEqual(eco_county(self.group, "Eco Conserve"), "")

    def test_routing_and_review(self):
        values = dict(county="Central")
        route_intake(self.group, values)
        self.assertNotIn("branch", values)
        self.activate()
        route_intake(self.group, values)
        self.assertEqual(values["branch"], "East")
        values = dict(county="Central", sub_county="Westside")
        route_intake(self.group, values)
        self.assertEqual(values["branch"], "West")
        values = dict(county="Central", branch="West")
        route_intake(self.group, values)
        self.assertEqual(values["branch"], "")
        case = self.group.portal_cases.create(customer_name="Example", **values)
        review = settings(self.it, dict(action="teams_load", group=str(self.group.pk)))
        self.assertEqual(review["cases"][0]["source"], "West")
        change = dict(
            action="teams_assign",
            group=str(self.group.pk),
            version=1,
            reference=case.case_reference_number,
            revision=case.workflow_revision,
            branch="East",
            reason="Verified",
        )
        settings(self.it, change)
        with self.assertRaises(ValueError):
            settings(self.it, change)
        case.refresh_from_db()
        self.assertEqual(case.branch_ref.name, "East")

    def test_scope(self):
        self.activate()
        access = user_access(self.east, "jawabu_portal")
        for group, branch, allowed in [
            (self.group, "East", True),
            (self.group, "West", False),
            (self.group, "", False),
            (self.other, "West", True),
        ]:
            case = group.portal_cases.create(
                customer_name="Example",
                branch=branch,
                source="jawabu_office_lead",
                status="active",
                workflow_state="jbl_visit",
            )
            qs = scope_portal_case_queryset(
                JawabuFarmerMaster.objects.all(), self.east, "portal.case.read", access=access
            )
            self.assertEqual(qs.filter(pk=case.pk).exists(), allowed)
            self.assertEqual(
                portal_access_decision(self.east, "portal.jbl_visit.write", access=access, resource=case).allowed,
                allowed,
            )
        from core.services.portal_dashboard import dashboard_payload

        queues = dashboard_payload(self.east, access=access)["queues"]
        self.assertEqual([q["count"] for q in queues if q["key"] == "jbl"], [2])

    def test_farmup(self):
        from core.models import JawabuFarmerUploadBatch
        from core.services.jawabu_master import clean_farmer_row, upsert_farmer

        self.activate()
        batch = JawabuFarmerUploadBatch.objects.create(group_id=self.group.group_id)
        raw = dict(
            customer_name="Example",
            national_id="99999983",
            primary_phone="254700000083",
            county="Central",
            sub_county="Westside",
            sign_date="01-10-2026",
        )
        values = clean_farmer_row(raw, {k: k for k in raw})
        values["raw_data"]["upload_batch_id"] = str(batch.pk)
        _, _, farmer = upsert_farmer(values, return_instance=True)
        self.assertEqual(farmer.branch, "West")

    def test_office_lead_scope(self):
        from unittest.mock import patch
        from django.test import RequestFactory
        from core.api import portal_views

        self.activate()

        def submit(county, sub):
            request = RequestFactory().post(
                "/api/portal/jbl-queue/create-and-complete/",
                {
                    "customer_name": "Example",
                    "primary_phone": "0700000001",
                    "national_id": "99999991",
                    "county": county,
                    "sub_county": sub,
                    "client_request_id": "test-office",
                },
            )
            request.portal_user = self.east
            request.portal_access = user_access(self.east, "jawabu_portal")
            request.portal_request_id = "test-office"
            with patch.object(portal_views, "_portal_payment_group", return_value=self.group):
                return portal_views.portal_create_and_complete_jbl_lead(request)

        response = submit("Central", "Westside")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(self.group.portal_cases.exists())
        response = submit("Central", "Eastside")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.group.portal_cases.get().branch, "East")

    def test_permissions_and_preview(self):
        with self.assertRaises(PermissionError):
            settings(self.east, dict(self.payload, action="teams_activate"))
        with self.assertRaises(ValueError):
            settings(self.it, dict(self.payload, action="teams_activate"))
        self.payload["teams"][1]["counties"] = ["CENTRAL"]
        with self.assertRaises(ValueError):
            settings(self.it, dict(self.payload, action="teams_preview"))

    def test_multi_branch_and_removed_member(self):
        self.payload["teams"][1]["officers"] = [str(self.east.pk)]
        settings(self.it, dict(self.payload, action="teams_draft"))
        self.assertTrue(user_access(self.west, "jawabu_portal", group_configuration=self.group)["authorized"])
        self.payload["version"] = 1
        self.activate()
        self.assertFalse(user_access(self.west, "jawabu_portal", group_configuration=self.group)["authorized"])
        self.assertEqual(
            user_access(self.east, "jawabu_portal", group_configuration=self.group)["branches"], ["East", "West"]
        )
        self.assertTrue(user_access(self.west, "jawabu_portal", group_configuration=self.other)["authorized"])

    def test_default_visit_reminder_and_explicit_override(self):
        from unittest.mock import patch
        from django.test import override_settings
        from .delivery import run

        self.activate()
        case = self.group.portal_cases.create(customer_name="Example", branch="East")
        policy = {"channels": ["group"], "routes": []}
        self.group.workflow["portal_reminders"] = policy
        with (
            override_settings(TELEGRAM_BOT_USERNAME="training", PORTAL_MINI_APP_SHORT_NAME="demo"),
            patch("portal_reminders.delivery.worklist", return_value=[(case, "jbl_visit", None, None, None)]),
            patch("portal_reminders.delivery.describe", return_value={"ready": True, "escalate": False}),
            patch("portal_reminders.delivery.destination", return_value=("training", "")) as dest,
        ):
            run(self.group)
            self.assertEqual(dest.call_args.args[1], self.east)
            policy["routes"].append(dict(stage="jbl_visit", branch="", primary=str(self.it.pk), manager=""))
            run(self.group)
            self.assertEqual(dest.call_args.args[1], self.it)

    def test_operations_review_only(self):
        self.activate()
        ops = get_user_model().objects.create_user("operations")
        AccessGrant.objects.create(
            user=ops, workflow="jawabu_portal", role="OPERATIONS_ADMIN", group_configuration=self.group
        )
        for key in ("portal.case.read", "portal.case.correct"):
            WorkflowRoleCapability.objects.get_or_create(
                workflow="jawabu_portal", role="OPERATIONS_ADMIN", capability_key=key, defaults={"effect": "allow"}
            )
        review = settings(ops, dict(action="teams_load"))
        self.assertFalse(review["edit"])
        self.assertNotIn("officers", review)
        with self.assertRaises(PermissionError):
            settings(ops, dict(self.payload, action="teams_preview", version=1))
