from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.db import close_old_connections, connection
from django.test import TransactionTestCase

from payments.models import PaymentBatch, PaymentBatchCase
from payments.receipt_batches import create_payment_batch_from_receipt
from payments.services import PaymentBatchError, add_cases
from payments import tests_delivery_allocation


@skipUnless(connection.vendor == 'postgresql', 'Requires the area-local PostgreSQL test database.')
class DeliveryAllocationConcurrencyTests(TransactionTestCase):
    setUp = tests_delivery_allocation.DeliveryAllocationTests.setUp

    def test_manual_add_and_delivery_creation_allocate_each_case_once(self):
        manual = PaymentBatch.objects.create(group_configuration=self.group)
        barrier = Barrier(2)

        def run(from_delivery):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                if from_delivery:
                    return create_payment_batch_from_receipt(receipt_id=self.receipt.pk, payment_modes={},
                        expected_revision=self.receipt.revision, request_id='concurrent-delivery')[0].pk
                try:
                    return add_cases(manual.pk, farmer_ids=[self.farmers[0].pk],
                        payment_modes={str(self.farmers[0].pk): 'CASH'},
                        expected_revision=manual.revision, request_id='concurrent-manual').pk
                except PaymentBatchError as exc:
                    self.assertIn('already in Payment', str(exc))
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(run, [False, True]))
        self.assertIsNotNone(results[1])
        for farmer in self.farmers:
            self.assertEqual(PaymentBatchCase.objects.filter(farmer=farmer, is_active=True).count(), 1)
