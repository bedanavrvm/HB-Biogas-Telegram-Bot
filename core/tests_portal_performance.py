"""Synthetic HTTP query budgets and real PostgreSQL lock-order regressions."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.db import connection, connections, close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import JawabuFarmerMaster
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from payments.models import PaymentBatch, PaymentBatchCase
from payments.services import add_cases, submit_for_review, generate_reviewed_workbook


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class PortalReadPerformanceTests(LegacyHTTPMixin, TestCase):
    def test_dashboard_urgent_limit_and_failure_cost(self):
        from core.models import WorkflowSlaEscalation, IntegrationOperation

        farmers = JawabuFarmerMaster.objects.bulk_create(
            [
                JawabuFarmerMaster(
                    group_configuration=self.group,
                    customer_name=f"SYNTHETIC OVERDUE {i}",
                    national_id=f"OVERDUE-{i}",
                    branch="Embu",
                    status="active",
                    workflow_state="jbl_visit",
                    hbg_visit_date=timezone.localdate(),
                    deposit_paid_hbg=5000,
                    case_reference_number=i + 1,
                )
                for i in range(25)
            ]
        )
        WorkflowSlaEscalation.objects.bulk_create(
            [
                WorkflowSlaEscalation(
                    workflow="jawabu_pipeline",
                    subject_id=str(farmer.pk),
                    stage_key="jbl_visit",
                    branch="Embu",
                    target_minutes=60,
                    overdue_minutes=100 + i,
                    escalation_date=timezone.localdate(),
                )
                for i, farmer in enumerate(farmers)
            ]
        )
        response = self.client.get(reverse("portal_dashboard"), **self.headers)
        self.assertEqual(response.status_code, 200, response.content[:200])
        data = response.json()
        self.assertEqual(next(item["urgent_count"] for item in data["queues"] if item["key"] == "jbl"), 25)
        self.assertEqual(data["notification_count"], 25)
        baseline = None
        for size in (0, 20):
            if size:
                IntegrationOperation.objects.bulk_create(
                    [
                        IntegrationOperation(
                            integration="google_sheets",
                            operation_type="jawabu_master_publish",
                            source_model="JawabuFarmerMaster",
                            source_id=str(farmer.pk),
                            deduplication_key=f"audit-failure-{i}",
                            status="dead_letter",
                            metadata={"workflow_revision": farmer.workflow_revision},
                            last_error_code="network",
                            last_error="Synthetic transport failure",
                        )
                        for i, farmer in enumerate(farmers[:size])
                    ]
                )
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse("portal_dashboard"), **self.headers)
            self.assertEqual(response.status_code, 200, response.content[:200])
            if baseline is None:
                baseline = len(queries)
            self.assertLessEqual(len(queries), baseline + 8)
            self.assertEqual(response.json()["notification_count"], 25 + size)

    def test_fca_archive_growth(self):
        from portal_fca.models import Fca, FcaNumber
        from portal_fca.services import scope_for

        farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group, customer_name="SYNTHETIC FCA CASE")
        rows = [dict(kind="appraisal", case_id=str(farmer.pk), county="Kiambu", **scope_for(farmer))]
        total = 0
        for size in (1, 25, 100):
            created = Fca.objects.bulk_create(
                [
                    Fca(
                        creator=self.actor,
                        visit_date=timezone.localdate(),
                        rows=rows,
                        report={"rows": rows, "officers": ["SYNTHETIC OFFICER"]},
                    )
                    for _ in range(size - total)
                ]
            )
            FcaNumber.objects.bulk_create([FcaNumber(fca=row) for row in created])
            total = size
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse("portal_fca_list"), {"page": 1}, **self.headers)
            self.assertEqual(response.status_code, 200, response.content[:200])
            self.assertEqual(response.json()["total"], size)
            self.assertLessEqual(len(queries), 20)

    def test_payment_candidate_query_cost(self):
        from core.models import InvoiceUploadBatch, ParsedInvoice

        batch = PaymentBatch.objects.create(group_configuration=self.group)
        upload = InvoiceUploadBatch.objects.create(group_configuration=self.group)
        for index in range(20):
            farmer = JawabuFarmerMaster.objects.create(
                group_configuration=self.group,
                customer_name=f"SYNTHETIC PAYMENT {index}",
                national_id=f"PAYMENT-{index}",
                status="active",
                order_number="HB-TEST",
                invoice_number=f"SYN-{index}",
                balance_due=1000,
                repayment_day=5,
                repayment_tenor_months=6,
                customer_no=f"SYN-C-{index}",
                final_decision="Approved",
            )
            ParsedInvoice.objects.create(
                batch=upload, matched_farmer=farmer, status="matched", invoice_no=farmer.invoice_number
            )
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(
                reverse("portal_payment_candidates"), {"include_all": "1", "batch_id": str(batch.pk)}, **self.headers
            )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(len(response.json()["results"]), 20)
        self.assertLessEqual(len(queries), 35)

    def test_visit_cards_use_one_fulfilment_read_for_the_page(self):
        JawabuFarmerMaster.objects.bulk_create(
            [
                JawabuFarmerMaster(
                    group_configuration=self.group,
                    customer_name=f"SYNTHETIC CARD {index}",
                    case_reference_number=index + 1,
                    national_id=f"CARD-{index}",
                    branch="Embu",
                    status="active",
                    workflow_state="jbl_visit",
                    hbg_visit_date=timezone.localdate(),
                    deposit_paid_hbg=5000,
                )
                for index in range(30)
            ]
        )
        for page in (1, 2, 3):
            with CaptureQueriesContext(connection) as queries:
                response = self.client.get(reverse("portal_jbl_queue"), {"page": page}, **self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()["farmers"]), 10)
            self.assertLessEqual(len(queries), 25)
            fulfilment_reads = [row for row in queries if 'FROM "hb_operations_' in row["sql"]]
            self.assertEqual(len(fulfilment_reads), 1)

    def test_optional_screen_assets_load_only_in_the_owning_workspace(self):
        from html.parser import HTMLParser

        class Scripts(HTMLParser):
            def __init__(self):
                super().__init__()
                self.paths = set()

            def handle_starttag(self, tag, attributes):
                if tag == "script":
                    self.paths.add(dict(attributes).get("src", "").split("?")[0].split("/")[-1])

        optional = {
            "portal_invoices.js": "invoices",
            "portal_payments.js": "payments",
            "portal_hb_actions.js": "hb_actions",
            "portal_imports.js": "imports",
            "portal_farmup.js": "farmup",
            "portal_curated_reports.js": "reports",
            "portal_recognition.js": "performance",
            "portal_legacy_import.js": "legacy",
        }
        for screen in ("jbl", *optional.values(), "payment_approvals"):
            response = self.client.get(reverse("portal_screen", kwargs={"screen": screen}), **self.headers)
            self.assertEqual(response.status_code, 200, (screen, response.content[:100]))
            scripts = Scripts()
            scripts.feed(response.content.decode())
            for script, owner in optional.items():
                expected = screen == owner or (script == "portal_payments.js" and screen == "payment_approvals")
                self.assertEqual(script in scripts.paths, expected, (screen, script))
            self.assertIn("portal_farmer_sheet.js", scripts.paths)
            self.assertIn("portal_fca.js", scripts.paths)
            self.assertIn("portal_requisitions.js", scripts.paths)


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class PortalLockPerformanceTests(LegacyHTTPMixin, TransactionTestCase):
    def test_order_template_download_releases_finance_locks_and_rechecks_revisions(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL lock probe")
        from django.core.signing import TimestampSigner
        from core.models import RequisitionTemplate
        from core.services.template_storage import TemplateStorageError
        from requisitions.models import OrderSequenceState

        sequence = OrderSequenceState.objects.create(group_configuration=self.group, partner="HB", next_number=10)
        farmer = JawabuFarmerMaster.objects.create(
            group_configuration=self.group,
            customer_name="SYNTHETIC ORDER",
            national_id="AUDIT-ORDER",
            county="Kiambu",
            workflow_state="order",
            final_decision="Approved",
        )
        RequisitionTemplate.objects.create(
            fulfillment_partner="HB", drive_file_id="synthetic-template-only", is_active=True
        )
        signed = {
            "user_id": str(self.actor.pk),
            "sequence_id": sequence.pk,
            "sequence_revision": sequence.revision,
            "sequence_number": 10,
            "order_number": "HB-10",
            "append_batch_id": "",
            "append_version": None,
            "partner": "HB",
            "requisition_date": timezone.localdate().isoformat(),
            "farmer_ids": [str(farmer.pk)],
            "workflow_revisions": {str(farmer.pk): farmer.workflow_revision},
        }
        token = TimestampSigner(salt="portal-requisition-finalize").sign(json.dumps(signed, sort_keys=True))
        observed = {}

        def download(_file_id):
            observed["in_atomic"] = connection.in_atomic_block
            for name, obj in [("sequence", sequence), ("case", farmer)]:
                probe = connections["default"].copy(alias="audit-order-probe")
                try:
                    with probe.cursor() as cursor:
                        cursor.execute(
                            f"SELECT id FROM {probe.ops.quote_name(obj._meta.db_table)} WHERE id=%s FOR UPDATE NOWAIT",
                            [obj.pk],
                        )
                    observed[name + "_locked"] = False
                except Exception as error:
                    if getattr(error.__cause__, "sqlstate", "") != "55P03":
                        raise
                    observed[name + "_locked"] = True
                finally:
                    probe.close()
            raise TemplateStorageError("Synthetic download stop; no provider call")

        with (
            patch("core.api.portal_views._validate_requisition_farmers", return_value=([farmer], [], [])),
            patch("core.services.template_storage.GoogleDriveTemplateStorage") as storage,
        ):
            storage.return_value.download_template.side_effect = download
            response = self.client.post(
                reverse("portal_requisition_finalize"),
                json.dumps({"preview_token": token, "client_request_id": "audit-order-template-lock"}),
                content_type="application/json",
                **self.headers,
            )
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertEqual(observed, {"in_atomic": False, "sequence_locked": False, "case_locked": False})

        def render_and_change_case(*args, **kwargs):
            JawabuFarmerMaster.objects.filter(pk=farmer.pk).update(workflow_revision=farmer.workflow_revision + 1)
            return b"synthetic unused workbook"

        with patch("core.services.requisition.generate_requisition_excel", side_effect=render_and_change_case):
            response = self.client.post(
                reverse("portal_requisition_finalize"),
                json.dumps(
                    {
                        "preview_token": token,
                        "client_request_id": "synthetic-changed-during-render",
                    }
                ),
                content_type="application/json",
                **self.headers,
            )
        self.assertEqual(response.status_code, 409, response.content[:300])
        from core.models import RequisitionBatch

        self.assertFalse(RequisitionBatch.objects.exists())
        sequence.refresh_from_db()
        self.assertEqual(sequence.next_number, 10)

    def test_payment_membership_and_submit_lock_order(self):
        self._membership_race(submit_for_review)

    def test_payment_membership_and_generation_lock_order(self):
        self._membership_race(generate_reviewed_workbook)

    def _membership_race(self, submit_action):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL required")
        batch = PaymentBatch.objects.create(group_configuration=self.group)
        existing = JawabuFarmerMaster.objects.create(group_configuration=self.group, customer_name="SYNTHETIC EXISTING")
        adding = JawabuFarmerMaster.objects.create(group_configuration=self.group, customer_name="SYNTHETIC ADDING")
        PaymentBatchCase.objects.create(batch=batch, farmer=existing, payment_mode="CASH", case_digest="synthetic")
        group_held, allow_add = Event(), Event()
        submit_pid = []

        def worker(action):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout='8s'")
                    cursor.execute("SELECT pg_backend_pid()")
                    if action == "submit":
                        submit_pid.append(cursor.fetchone()[0])

                def gate(execute, sql, params, many, context):
                    result = execute(sql, params, many, context)
                    if action == "add" and 'FROM "core_groupsheetconfiguration"' in sql and "FOR UPDATE" in sql:
                        group_held.set()
                        if not allow_add.wait(4):
                            raise RuntimeError("Audit coordination timed out")
                    return result

                with connection.execute_wrapper(gate):
                    if action == "add":
                        with patch("payments.services.payment_readiness", return_value={"blocked_count": 0}):
                            add_cases(
                                batch.pk,
                                farmer_ids=[adding.pk],
                                payment_modes={str(adding.pk): "CASH"},
                                expected_revision=1,
                            )
                    else:
                        submit_action(batch.pk, expected_revision=1)
                return {"action": action, "result": "success"}
            except Exception as error:
                return {
                    "action": action,
                    "error": type(error).__name__,
                    "sqlstate": getattr(error.__cause__, "sqlstate", ""),
                    "message": str(error)[:500],
                }
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            add = pool.submit(worker, "add")
            self.assertTrue(group_held.wait(4))
            submit = pool.submit(worker, "submit")
            waiting_on_lock = False
            for _ in range(80):
                if submit_pid:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT wait_event_type,wait_event FROM pg_stat_activity WHERE pid=%s", submit_pid
                        )
                        state = cursor.fetchone()
                    if state and state[0] == "Lock":
                        waiting_on_lock = True
                        break
                time.sleep(0.025)
            allow_add.set()
            outcomes = [add.result(timeout=10), submit.result(timeout=10)]
        self.assertTrue(waiting_on_lock, outcomes)
        self.assertEqual(outcomes[0], {"action": "add", "result": "success"})
        self.assertEqual(outcomes[1].get("error"), "PaymentBatchError", outcomes)
        self.assertFalse(any(row.get("sqlstate") for row in outcomes), outcomes)
