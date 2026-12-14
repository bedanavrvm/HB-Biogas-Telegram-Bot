"""Missing canonical invoice balances are repaired by explicit audited saves."""

from decimal import Decimal

from django.test import TestCase

from core import tests_invoice_identity as identity_fixtures
from core.services.invoice_parser import clean_amount, edit_draft_invoice, verify_balance_due
from payments.models import PaymentBatch, PaymentBatchCase, PaymentCaseReview
from payments.services import case_payment_digest, PaymentBatchError


class InvoiceBalanceProjectionTests(TestCase):
    def setUp(self):
        identity_fixtures.InvoiceIdentityWorkflowTests.setUp(self)
        from core.models import GroupSheetConfiguration

        self.group = GroupSheetConfiguration.objects.create(group_id="synthetic-balance-repair")

    invoice = identity_fixtures.InvoiceIdentityWorkflowTests.invoice

    def test_decimal_zero_is_a_present_amount_and_verifies(self):
        self.assertEqual(clean_amount(Decimal("0")), Decimal("0"))
        self.assertEqual(verify_balance_due("100", "0", "100", "100", Decimal("0"))["balance_due_check"], "OK")
        self.assertIsNone(clean_amount(""))
        self.assertIsNone(clean_amount(None))

    def test_zero_invoice_edit_does_not_turn_present_balance_into_missing(self):
        invoice = self.invoice(invoice_amount=100, total_after_discount=100, payment=100, balance_due=0)
        edit_draft_invoice(invoice, {"customer_phone": "0700000000", "correction_reason": "Synthetic correction"})
        invoice.refresh_from_db()
        self.assertEqual(invoice.balance_due, Decimal("0"))
        self.assertEqual(invoice.balance_due_check, "OK")

    def test_explicit_save_repairs_only_missing_balance_and_reopens_review(self):
        self.farmer.invoice_number = "INV-1"
        self.farmer.balance_due = None
        self.farmer.deposit_paid_hbg = Decimal("7000")
        self.farmer.save()
        invoice = self.invoice(balance_due=Decimal("40499"), payment=Decimal("5000"))
        batch = PaymentBatch.objects.create(group_configuration=self.group, status="review_complete")
        membership = PaymentBatchCase.objects.create(
            batch=batch, farmer=self.farmer, payment_mode="CASH", case_digest=case_payment_digest(self.farmer, "CASH")
        )
        PaymentCaseReview.objects.create(
            membership=membership, decision="approved", comment="Prior approval", reviewed_digest=membership.case_digest
        )
        edit_draft_invoice(
            invoice, {"correction_reason": "Restore current invoice balance"}, actor="Synthetic Operations"
        )
        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.balance_due, Decimal("40499"))
        self.assertEqual(self.farmer.deposit_paid_hbg, Decimal("7000"))
        self.assertTrue(self.farmer.pipeline_events.filter(action="invoice_extraction_corrected").exists())
        batch.refresh_from_db()
        self.assertEqual(batch.status, "draft")
        membership.review.refresh_from_db()
        self.assertEqual(membership.review.decision, "pending")
        invoice.refresh_from_db()
        revision = invoice.revision
        edit_draft_invoice(
            invoice, {"correction_reason": "Restore current invoice balance"}, actor="Synthetic Operations"
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.revision, revision)

    def test_signed_payment_blocks_reconciliation_and_an_old_invoice_cannot_supply_it(self):
        self.farmer.invoice_number = "INV-1"
        self.farmer.save()
        invoice = self.invoice()
        batch = PaymentBatch.objects.create(group_configuration=self.group, status="completed")
        PaymentBatchCase.objects.create(batch=batch, farmer=self.farmer, payment_mode="CASH", case_digest="synthetic")
        with self.assertRaises(PaymentBatchError):
            edit_draft_invoice(invoice, {"correction_reason": "Synthetic repair"})
        batch.status = "cancelled"
        batch.save()
        self.farmer.invoice_number = "NEW-INVOICE"
        self.farmer.save()
        edit_draft_invoice(invoice, {"correction_reason": "Synthetic repair"})
        self.farmer.refresh_from_db()
        self.assertIsNone(self.farmer.balance_due)
