from decimal import Decimal
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.http import JsonResponse
from django.test import RequestFactory, TestCase

from core.models import GroupSheetConfiguration, InvoiceUploadBatch, JawabuFarmerMaster, ParsedInvoice
from payments.models import PaymentBatch, PaymentBatchCase, PaymentReceiptBatch, PaymentReceiptItem
from payments.receipt_batches import PaymentReceiptError, serialize_receipt_batch, create_payment_batch_from_receipt
from payments.services import add_cases, remove_case


class DeliveryAllocationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='synthetic-allocation')
        self.group = GroupSheetConfiguration.objects.create(group_id='synthetic-allocation', sheet_id='synthetic-only',
            workflow={'type': 'jawabu_homebiogas'})
        self.receipt = PaymentReceiptBatch.objects.create(group_configuration=self.group)
        self.upload = InvoiceUploadBatch.objects.create(group_configuration=self.group)
        self.farmers = []
        for number in (1, 2):
            farmer = JawabuFarmerMaster.objects.create(customer_name=f'SYNTHETIC {number}', national_id=f'7000000{number}',
                group_configuration=self.group, balance_due=Decimal('1000'))
            invoice = ParsedInvoice.objects.create(batch=self.upload, customer_name=farmer.customer_name,
                customer_id=farmer.national_id, matched_farmer=farmer, status='matched', invoice_no=f'SYN-{number}')
            PaymentReceiptItem.objects.create(receipt_batch=self.receipt, source_upload=self.upload,
                invoice=invoice, farmer=farmer, status='matched')
            self.farmers.append(farmer)
        self.gate = patch('payments.receipt_batches.identity_gate', return_value={'blocker': False})
        self.gate.start()
        self.addCleanup(self.gate.stop)
        self.ready = patch('payments.services.payment_readiness', return_value={'blocked_count': 0, 'blocked': [], 'ready': []})
        self.ready.start()
        self.addCleanup(self.ready.stop)

    def manual(self, farmer):
        batch = PaymentBatch.objects.create(group_configuration=self.group)
        return add_cases(batch.pk, farmer_ids=[farmer.pk], payment_modes={str(farmer.pk): 'CASH'}, expected_revision=batch.revision)

    def test_manual_membership_is_visible_and_remaining_only_is_created(self):
        manual = self.manual(self.farmers[0])
        payload = serialize_receipt_batch(self.receipt, include_items=True)
        self.assertEqual(payload['allocated_count'], 1)
        self.assertEqual(payload['payable_count'], 1)
        self.assertTrue(next(item for item in payload['items'] if item['farmer_id'] == str(self.farmers[0].pk))['allocated'])
        batch, _ = create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
            expected_revision=self.receipt.revision, request_id='remaining')
        self.assertEqual(set(batch.case_memberships.values_list('farmer_id', flat=True)), {self.farmers[1].pk})
        self.assertEqual(PaymentBatchCase.objects.filter(batch=manual, is_active=True).count(), 1)

    def test_full_split_allocation_hides_delivery_and_removal_reopens_it(self):
        first = self.manual(self.farmers[0])
        self.manual(self.farmers[1])
        payload = serialize_receipt_batch(self.receipt, include_items=True)
        self.assertEqual(payload['remaining_count'], 0)
        self.assertEqual(payload['status'], 'payment_created')
        self.assertEqual(len(payload['payment_batches']), 2)
        remove_case(first.pk, self.farmers[0].pk, reason='', expected_revision=first.revision)
        payload = serialize_receipt_batch(self.receipt, include_items=True)
        self.assertEqual(payload['payable_count'], 1)
        self.assertNotEqual(payload['status'], 'payment_created')

    def test_cancelled_and_out_of_group_membership_do_not_allocate(self):
        batch = self.manual(self.farmers[0])
        PaymentBatch.objects.filter(pk=batch.pk).update(status='cancelled')
        self.assertEqual(serialize_receipt_batch(self.receipt)['allocated_count'], 0)
        other_group = GroupSheetConfiguration.objects.create(group_id='synthetic-other-group')
        other_batch = PaymentBatch.objects.create(group_configuration=other_group)
        PaymentBatchCase.objects.create(batch=other_batch, farmer=self.farmers[1], payment_mode='CASH')
        self.assertEqual(serialize_receipt_batch(self.receipt)['allocated_count'], 0)

    def test_current_invoice_match_resolves_a_stale_receipt(self):
        item = self.receipt.items.get(farmer=self.farmers[0])
        item.farmer = None
        item.status = 'review'
        item.save()
        self.manual(self.farmers[0])
        payload = serialize_receipt_batch(self.receipt, include_items=True)
        shown = next(row for row in payload['items'] if row['id'] == str(item.pk))
        self.assertEqual(shown['farmer_id'], str(self.farmers[0].pk))
        self.assertTrue(shown['allocated'])

    def test_completed_membership_allocates_and_hidden_batch_links_are_omitted(self):
        batch = self.manual(self.farmers[0])
        PaymentBatch.objects.filter(pk=batch.pk).update(status='completed')
        payload = serialize_receipt_batch(self.receipt, include_items=True, can_view_batch=lambda batch: False)
        self.assertEqual(payload['allocated_count'], 1)
        self.assertEqual(payload['payment_batches'], [])
        shown = next(item for item in payload['items'] if item['allocated'])
        self.assertEqual(shown['payment_batch_id'], '')
        self.assertFalse(shown['available_for_payment'])

    def test_full_split_allocation_does_not_create_an_empty_batch(self):
        self.manual(self.farmers[0])
        self.manual(self.farmers[1])
        before = PaymentBatch.objects.count()
        with self.assertRaises(PaymentReceiptError):
            create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
                expected_revision=self.receipt.revision, request_id='split')
        self.assertEqual(PaymentBatch.objects.count(), before)

    def test_same_batch_is_returned_only_when_accessible(self):
        batch = self.manual(self.farmers[0])
        batch = add_cases(batch.pk, farmer_ids=[self.farmers[1].pk],
            payment_modes={str(self.farmers[1].pk): 'CASH'}, expected_revision=batch.revision)
        result, replayed = create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
            expected_revision=self.receipt.revision, can_use_batch=lambda candidate: True)
        self.assertEqual(result.pk, batch.pk)
        self.assertTrue(replayed)
        with self.assertRaises(PaymentReceiptError):
            create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
                expected_revision=self.receipt.revision, can_use_batch=lambda candidate: False)

    def test_remaining_case_uses_new_batch_after_origin_is_completed(self):
        origin, _ = create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
            expected_revision=self.receipt.revision, request_id='origin')
        remove_case(origin.pk, self.farmers[0].pk, reason='', expected_revision=origin.revision)
        PaymentBatch.objects.filter(pk=origin.pk).update(status='completed')
        self.receipt.refresh_from_db()
        new, _ = create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
            expected_revision=self.receipt.revision, request_id='additional')
        self.assertNotEqual(origin.pk, new.pk)
        self.assertEqual(new.case_memberships.get(is_active=True).farmer_id, self.farmers[0].pk)
        self.assertEqual(PaymentBatch.objects.get(receipt_batch=self.receipt).pk, origin.pk)
        self.assertTrue(new.events.filter(action='receipt_cases_added', metadata__receipt_batch_id=str(self.receipt.pk)).exists())

    def listed(self):
        from core.api.portal_views import portal_invoice_receipt_batches
        request = RequestFactory().get('/api/portal/invoice-receipts/')
        request.portal_user = self.user
        with patch('core.api.portal_views._portal_capability_error', return_value=None), \
             patch('core.api.portal_views._portal_import_group_ids', return_value={self.group.group_id}):
            return json.loads(portal_invoice_receipt_batches(request).content)['batches']

    def test_http_waiting_list_tracks_manual_allocation_and_removal(self):
        first = self.manual(self.farmers[0])
        self.assertEqual(self.listed()[0]['remaining_count'], 1)
        self.manual(self.farmers[1])
        self.assertEqual(self.listed(), [])
        remove_case(first.pk, self.farmers[0].pk, reason='', expected_revision=first.revision)
        self.assertEqual(self.listed()[0]['remaining_count'], 1)

    def test_http_links_hide_a_batch_with_an_inaccessible_extra_case(self):
        from core.api.portal_views import portal_invoice_receipt_batch_detail
        batch = self.manual(self.farmers[0])
        extra = JawabuFarmerMaster.objects.create(customer_name='SYNTHETIC OUT OF SCOPE')
        PaymentBatchCase.objects.create(batch=batch, farmer=extra, payment_mode='CASH')
        request = RequestFactory().get('/api/portal/invoice-receipts/')
        request.portal_user = self.user
        def access(request, capability, farmer=None):
            return JsonResponse({'ok': False}, status=403) if farmer and farmer.pk == extra.pk else None
        with patch('core.api.portal_views._portal_capability_error', side_effect=access), \
             patch('core.api.portal_views._portal_import_group_ids', return_value={self.group.group_id}):
            response = portal_invoice_receipt_batch_detail(request, self.receipt.pk)
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)['receipt_batch']
        self.assertEqual(payload['allocated_count'], 1)
        self.assertEqual(payload['payment_batches'], [])
        self.assertEqual(payload['payment_batch_id'], '')

    def test_http_rechecks_scope_after_a_late_invoice_match(self):
        from core.api.portal_views import portal_invoice_receipt_batch_detail
        item = self.receipt.items.get(farmer=self.farmers[0])
        item.farmer = None
        item.save(update_fields=['farmer'])
        request = RequestFactory().get('/api/portal/invoice-receipts/')
        request.portal_user = self.user
        def access(request, capability, farmer=None):
            return JsonResponse({'ok': False}, status=403) if farmer and farmer.pk == self.farmers[0].pk else None
        with patch('core.api.portal_views._portal_capability_error', side_effect=access), \
             patch('core.api.portal_views._portal_import_group_ids', return_value={self.group.group_id}):
            response = portal_invoice_receipt_batch_detail(request, self.receipt.pk)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('receipt_batch', json.loads(response.content))
