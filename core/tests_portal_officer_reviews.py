"""Officer reviews use Portal grants and preserve independent finance gates."""

import os
import importlib
import json
from decimal import Decimal
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.apps import apps
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import JawabuFarmerMaster, JawabuPipelineEvent, WorkflowRoleCapability, AccessControlPolicyState
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from payments.models import PaymentBatch, PaymentBatchCase
from payments.services import case_payment_digest


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class OfficerReviewTests(LegacyHTTPMixin, TestCase):
    def setUp(self):
        super().setUp()
        from core.services.workflow_capabilities import default_enabled_capability_keys

        for key in default_enabled_capability_keys("jawabu_portal", "BUSINESS_ADMIN"):
            WorkflowRoleCapability.objects.get_or_create(
                workflow="jawabu_portal", role="BUSINESS_ADMIN", capability_key=key, defaults={"effect": "allow"}
            )
        self.seed = importlib.import_module("core.migrations.0218_portal_officer_review_permissions").seed
        self.seed(apps, None)
        self.officer = self.staff("JBL_OFFICER", branch="Embu")

    def farmer(self, name, branch="Embu", **values):
        return JawabuFarmerMaster.objects.create(
            group_configuration=self.group,
            customer_name=name,
            branch=branch,
            workflow_state="credit",
            status="active",
            jbl_visit_date=timezone.localdate(),
            **values,
        )

    def post(self, route, body, **kwargs):
        return self.client.post(
            reverse(route, kwargs=kwargs), json.dumps(body), content_type="application/json", **self.headers
        )

    def test_grant_seed_is_idempotent_preserves_denials_and_separates_generation(self):
        before = AccessControlPolicyState.objects.get(singleton=1).version
        self.seed(apps, None)
        self.assertEqual(AccessControlPolicyState.objects.get(singleton=1).version, before)
        self.assertFalse(
            WorkflowRoleCapability.objects.filter(
                role="JBL_OFFICER", capability_key="portal.payment.generate", effect="allow"
            ).exists()
        )
        row = WorkflowRoleCapability.objects.get(
            workflow="jawabu_portal", role="JBL_OFFICER", capability_key="portal.credit.write"
        )
        row.effect = "deny"
        row.save()
        self.seed(apps, None)
        row.refresh_from_db()
        self.assertEqual(row.effect, "deny")

    def test_credit_mine_default_and_branch_coverage_match_json_and_fragments(self):
        mine = self.farmer("SYNTHETIC OWN")
        colleague = self.farmer("SYNTHETIC COLLEAGUE")
        self.farmer("SYNTHETIC FOREIGN", branch="Nakuru")
        for farmer, actor in [(mine, self.officer), (colleague, self.actor)]:
            JawabuPipelineEvent.objects.create(farmer=farmer, action="jbl_visit_completed", actor_user=actor)
        url = reverse("portal_credit_queue")
        response = self.client.get(url, **self.headers)
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual([row["id"] for row in response.json()["farmers"]], [str(mine.pk)])
        for ownership, count in [("mine", 1), ("all", 2)]:
            data = self.client.get(url, {"ownership": ownership}, **self.headers).json()
            self.assertEqual(data["pagination"]["total"], count)
            fragment = self.client.get(
                reverse("portal_queue_fragment", kwargs={"queue_key": "credit"}),
                {"ownership": ownership},
                **self.headers,
            )
            self.assertEqual(fragment.status_code, 200)
            self.assertContains(fragment, "SYNTHETIC OWN")
            self.assertNotContains(fragment, "SYNTHETIC FOREIGN")
            self.assertEqual("SYNTHETIC COLLEAGUE" in fragment.content.decode(), ownership == "all")

    def test_revoked_officer_grant_removes_credit_and_payment_access(self):
        from core.models import AccessGrant
        from core.services.access_grant_governance import governed_access_grant_mutation

        batch, allowed, _hidden = self.batch()
        self.assertEqual(self.client.get(reverse("portal_credit_queue"), **self.headers).status_code, 200)
        with governed_access_grant_mutation("Synthetic officer revocation"):
            AccessGrant.objects.filter(user=self.officer, workflow="jawabu_portal").update(active=False)
        self.assertEqual(self.client.get(reverse("portal_credit_queue"), **self.headers).status_code, 403)
        response = self.post(
            "portal_payment_batch_case_review",
            {"decision": "approved", "comment": "Revoked approval", "revision": 1},
            batch_id=batch.pk,
            farmer_id=allowed.pk,
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(batch.events.filter(action="case_reviewed").exists())

    def test_generation_seed_preserves_existing_roles_and_explicit_denials(self):
        WorkflowRoleCapability.objects.create(
            workflow="jawabu_portal", role="OPERATIONS_ADMIN", capability_key="portal.payment.review",
            effect="allow",
        )
        denied = WorkflowRoleCapability.objects.create(
            workflow="jawabu_portal", role="OPERATIONS_ADMIN", capability_key="portal.payment.generate",
            effect="deny",
        )
        self.seed(apps, None)
        denied.refresh_from_db()
        self.assertEqual(denied.effect, "deny")
        self.assertTrue(WorkflowRoleCapability.objects.filter(
            workflow="jawabu_portal", role="BUSINESS_ADMIN", capability_key="portal.payment.generate",
            effect="allow",
        ).exists())

    def batch(self):
        batch = PaymentBatch.objects.create(group_configuration=self.group, status="in_review")
        allowed = self.farmer("SYNTHETIC VISIBLE", balance_due=Decimal("100"))
        hidden = self.farmer("SYNTHETIC HIDDEN", branch="Nakuru", balance_due=Decimal("900"))
        for farmer in (allowed, hidden):
            PaymentBatchCase.objects.create(
                batch=batch, farmer=farmer, payment_mode="CASH", case_digest=case_payment_digest(farmer, "CASH")
            )
        return batch, allowed, hidden

    def test_review_only_batch_redacts_cases_totals_documents_and_activity(self):
        batch, allowed, hidden = self.batch()
        batch.events.create(
            action="case_reviewed",
            revision=1,
            actor=self.actor,
            metadata={"farmer_id": str(hidden.pk), "comment": "SYNTHETIC PRIVATE NOTE"},
        )
        response = self.client.get(
            reverse("portal_payment_batch_detail", kwargs={"batch_id": batch.pk}), **self.headers
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        data = response.json()["batch"]
        self.assertEqual([row["farmer_id"] for row in data["cases"]], [str(allowed.pk)])
        self.assertEqual(Decimal(data["total_amount"]), 100)
        self.assertEqual(data["counts"]["total"], 1)
        self.assertFalse(data["can_generate"])
        self.assertFalse(data["can_preview"])
        self.assertEqual(data["workbook_download_url"], "")
        self.assertNotIn(str(hidden.pk), response.content.decode())
        self.assertNotIn("SYNTHETIC PRIVATE NOTE", response.content.decode())
        from django.core.signing import TimestampSigner

        token = TimestampSigner(salt="portal-payment-workbook-download").sign(
            json.dumps({"user_id": str(self.officer.pk), "batch_id": str(batch.pk)})
        )
        response = self.client.get(reverse("portal_payment_workbook_download", kwargs={"token": token}))
        self.assertEqual(response.status_code, 403)
        listing = self.client.get(reverse("portal_payment_batches"), {"view": "approval"}, **self.headers)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["batches"][0]["counts"]["total"], 1)
        for route in ("portal_payment_batch_generate", "portal_payment_batch_preview"):
            method = self.client.get if route.endswith("preview") else self.client.post
            denied = method(reverse(route, kwargs={"batch_id": batch.pk}), **self.headers)
            self.assertEqual(denied.status_code, 403)

    def test_officer_and_head_can_review_but_only_head_can_generate(self):
        batch, allowed, hidden = self.batch()
        denied = self.post(
            "portal_payment_batch_case_review",
            {"decision": "approved", "comment": "Reviewed", "revision": 1},
            batch_id=batch.pk,
            farmer_id=hidden.pk,
        )
        self.assertEqual(denied.status_code, 403)
        result = self.post(
            "portal_payment_batch_case_review",
            {"decision": "approved", "comment": "Officer approval", "revision": 1},
            batch_id=batch.pk,
            farmer_id=allowed.pk,
        )
        self.assertEqual(result.status_code, 200, result.content[:300])
        member = batch.case_memberships.get(farmer=allowed)
        self.assertEqual(member.review.reviewed_by, self.officer)
        head = self.staff("BUSINESS_ADMIN")
        batch.refresh_from_db()
        result = self.post(
            "portal_payment_batch_case_review",
            {"decision": "approved", "comment": "Head approval", "revision": batch.revision},
            batch_id=batch.pk,
            farmer_id=hidden.pk,
        )
        self.assertEqual(result.status_code, 200, result.content[:300])
        batch.refresh_from_db()
        self.assertEqual(batch.status, "review_complete")
        self.assertEqual(batch.case_memberships.get(farmer=allowed).review.reviewed_by, self.officer)
        self.assertEqual(batch.case_memberships.get(farmer=hidden).review.reviewed_by, head)
        self.assertTrue(result.json()["batch"]["can_generate"])

    def test_officer_credit_keeps_imab_and_head_of_rural_gates(self):
        farmer = self.farmer("SYNTHETIC CREDIT")
        from core.services.jawabu_pipeline import set_credit_decision, requisition_queue, final_review_queue
        from core.services.telegram_identity import user_access

        access = user_access(self.officer, "jawabu_portal")
        with patch("portal_lafs.services.require_stage"):
            ok, error = set_credit_decision(farmer, decision="Approved", actor_user=self.officer, access=access)
            self.assertFalse(ok)
            self.assertIn("IMAB", error)
            ok, error = set_credit_decision(
                farmer,
                decision="Approved",
                imab_created="Yes",
                customer_no="987654",
                actor_user=self.officer,
                access=access,
            )
        self.assertTrue(ok, error)
        self.assertIn(farmer, final_review_queue())
        self.assertNotIn(farmer, requisition_queue())
        response = self.client.get(reverse("portal_final_review_queue"), **self.headers)
        self.assertEqual(response.status_code, 403)

    def test_mixed_grants_do_not_expand_credit_or_review_response_scope(self):
        from core.models import AccessGrant
        from core.services.access_grant_governance import governed_access_grant_mutation

        WorkflowRoleCapability.objects.get_or_create(
            workflow="jawabu_portal",
            role="HB_STAFF",
            capability_key="portal.payment.prepare",
            defaults={"effect": "allow"},
        )
        WorkflowRoleCapability.objects.get_or_create(
            workflow="jawabu_portal",
            role="HB_STAFF",
            capability_key="portal.payment.view",
            defaults={"effect": "allow"},
        )
        with governed_access_grant_mutation("Synthetic mixed-grant regression"):
            AccessGrant.objects.create(
                user=self.officer,
                workflow="jawabu_portal",
                role="HB_STAFF",
                branch="Kisumu",
                group_configuration=self.group,
            )
        batch, allowed, hidden = self.batch()
        data = self.client.get(reverse("portal_credit_queue"), {"ownership": "all"}, **self.headers).json()
        self.assertEqual([row["id"] for row in data["farmers"]], [str(allowed.pk)])
        response = self.post(
            "portal_payment_batch_case_review",
            {"decision": "approved", "comment": "Scoped approval", "revision": 1},
            batch_id=batch.pk,
            farmer_id=allowed.pk,
        )
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertNotIn(str(hidden.pk), response.content.decode())
        self.assertEqual(response.json()["batch"]["counts"]["total"], 1)


@skipUnless(os.environ.get("RUN_PORTAL_OFFICER_BROWSER") == "1", "Opt-in signed Portal review browser journey")
@override_settings(
    TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False, DEBUG=True
)
class OfficerReviewNativeTests(LegacyHTTPMixin, StaticLiveServerTestCase):
    host = "127.0.0.1"
    port = 8002

    def test_signed_shell_credit_filters_and_payment_reviews(self):
        import socket
        import subprocess
        from pathlib import Path
        from django.conf import settings
        from core.services.workflow_capabilities import default_enabled_capability_keys

        seed = importlib.import_module("core.migrations.0218_portal_officer_review_permissions").seed
        for key in default_enabled_capability_keys("jawabu_portal", "BUSINESS_ADMIN"):
            WorkflowRoleCapability.objects.get_or_create(
                workflow="jawabu_portal", role="BUSINESS_ADMIN", capability_key=key, defaults={"effect": "allow"}
            )
        seed(apps, None)
        officer = self.staff("JBL_OFFICER", branch="Embu")
        officer_proof = self.headers["HTTP_X_TELEGRAM_INIT_DATA"]
        own = OfficerReviewTests.farmer(self, "SYNTHETIC OWN", balance_due=Decimal("100"))
        colleague = OfficerReviewTests.farmer(self, "SYNTHETIC COLLEAGUE")
        hidden = OfficerReviewTests.farmer(self, "SYNTHETIC HIDDEN", branch="Nakuru", balance_due=Decimal("900"))
        for farmer, actor in [(own, officer), (colleague, self.actor)]:
            JawabuPipelineEvent.objects.create(farmer=farmer, action="jbl_visit_completed", actor_user=actor)
        batch = PaymentBatch.objects.create(group_configuration=self.group, status="in_review")
        for farmer in (own, hidden):
            PaymentBatchCase.objects.create(
                batch=batch, farmer=farmer, payment_mode="CASH", case_digest=case_payment_digest(farmer, "CASH")
            )
        self.staff("BUSINESS_ADMIN")
        connect = socket.socket.connect

        def local_only(sock, address):
            if not isinstance(address, tuple) or address[0] not in {"127.0.0.1", "localhost", "::1"}:
                raise AssertionError("External provider connection blocked")
            return connect(sock, address)

        with patch("socket.socket.connect", local_only):
            result = subprocess.run(
                ["node", str(Path(settings.BASE_DIR) / "core/tests_browser/portal_officer_reviews_native.cjs")],
                input=json.dumps(
                    {
                        "origin": self.live_server_url,
                        "officer": officer_proof,
                        "head": self.headers["HTTP_X_TELEGRAM_INIT_DATA"],
                        "batch": str(batch.pk),
                        "allowed": str(own.pk),
                        "hidden": str(hidden.pk),
                    }
                ),
                cwd=settings.BASE_DIR,
                text=True,
                capture_output=True,
                timeout=100,
            )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-3500:])
