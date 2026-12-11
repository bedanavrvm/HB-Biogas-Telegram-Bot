from unittest.mock import Mock, patch

from django.test import TestCase
from django.utils import timezone

from core.models import IntegrationOperation, InvoiceUploadBatch
from core.services.invoice_cleanup import DELETE_OPERATION, attempt_pdf_delete, delete_invoice
from core.services.invoice_parser import (
    InvoiceDuplicateUploadError, InvoiceUploadRequestConflictError, ingest_invoice_upload_batch,
)
from core.services.order_approval import GoogleDriveMediaStorage


@patch('core.services.invoice_parser.parse_invoice_pdf_bytes', return_value=([{'page': 1, 'invoice_no': 'SYN-REUPLOAD'}], 1))
class InvoiceReuploadTests(TestCase):
    def setUp(self):
        self.storage = GoogleDriveMediaStorage(parent_folder_id='synthetic-root')
        self.storage.ensure_workflow_folder_path = Mock(return_value='synthetic-folder')
        self.storage._service = Mock()
        files = self.storage._service.files.return_value
        files.list.return_value.execute.return_value = {'files': []}
        files.create.return_value.execute.side_effect = [{'id': 'old-file'}, {'id': 'new-file'}]
        self.patch = patch('core.services.order_approval.GoogleDriveMediaStorage', return_value=self.storage)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def upload(self, key):
        return ingest_invoice_upload_batch(pdf_bytes=b'%PDF-synthetic-reupload', filename='synthetic.pdf', client_request_id=key)

    def test_deleted_source_gets_new_file_and_old_cleanup_cannot_delete_it(self, parser):
        old = self.upload('old-upload')
        delete_invoice(old.invoices.get())
        new = self.upload('new-upload')
        self.assertNotEqual(new.pk, old.pk)
        self.assertEqual(new.drive_file_id, 'new-file')
        self.assertEqual(self.upload('new-upload').pk, new.pk)
        files = self.storage._service.files.return_value
        self.assertEqual(files.create.call_count, 2)
        operation = IntegrationOperation.objects.get(operation_type=DELETE_OPERATION)
        attempt_pdf_delete(operation)
        files.delete.assert_called_once_with(fileId='old-file', supportsAllDrives=True)
        new.refresh_from_db()
        self.assertEqual(new.drive_file_id, 'new-file')

    def test_deleted_request_replay_is_rejected(self, parser):
        old = self.upload('deleted-request')
        delete_invoice(old.invoices.get())
        with self.assertRaisesMessage(InvoiceUploadRequestConflictError, 'deleted'):
            self.upload('deleted-request')

    def test_explicitly_deleted_empty_envelope_can_release_a_stale_hash(self, parser):
        old = self.upload('old-hash')
        digest = old.content_sha256
        delete_invoice(old.invoices.get())
        InvoiceUploadBatch.objects.filter(pk=old.pk).update(content_sha256=digest)
        new = self.upload('new-hash')
        self.assertNotEqual(new.pk, old.pk)
        old.refresh_from_db()
        self.assertEqual(old.content_sha256, '')

    def test_surviving_invoice_still_blocks_duplicate(self, parser):
        old = self.upload('retained-upload')
        with self.assertRaises(InvoiceDuplicateUploadError):
            self.upload('another-upload')
        self.assertTrue(old.invoices.exists())
        self.assertEqual(self.storage._service.files.return_value.create.call_count, 1)

    def test_payment_evidence_cannot_be_deleted_to_bypass_duplicates(self, parser):
        from core.models import GroupSheetConfiguration, JawabuFarmerMaster
        from payments.models import PaymentBatch, PaymentBatchCase
        old = self.upload('protected-upload')
        group = GroupSheetConfiguration.objects.create(group_id='synthetic-protected')
        farmer = JawabuFarmerMaster.objects.create(customer_name='SYNTHETIC PAYMENT')
        batch = PaymentBatch.objects.create(group_configuration=group)
        PaymentBatchCase.objects.create(batch=batch, farmer=farmer, payment_mode='CASH')
        invoice = old.invoices.get()
        invoice.matched_farmer = farmer
        invoice.save(update_fields=['matched_farmer'])
        with self.assertRaisesMessage(ValueError, 'payment history'):
            delete_invoice(invoice)
        with self.assertRaises(InvoiceDuplicateUploadError):
            self.upload('protected-duplicate')

    def test_cleanup_failure_and_retry_never_target_the_new_upload(self, parser):
        from core.services.external_resilience import ExternalOperationError
        old = self.upload('cleanup-old')
        delete_invoice(old.invoices.get())
        new = self.upload('cleanup-new')
        operation = IntegrationOperation.objects.get(operation_type=DELETE_OPERATION)
        remove = self.storage._service.files.return_value.delete
        remove.return_value.execute.side_effect = TimeoutError('synthetic cleanup failure')
        with self.assertRaises(ExternalOperationError):
            attempt_pdf_delete(operation)
        operation.refresh_from_db()
        operation.status = IntegrationOperation.STATUS_RETRYABLE
        operation.attempts = 0
        operation.next_retry_at = None
        operation.save(update_fields=['status', 'attempts', 'next_retry_at'])
        remove.return_value.execute.side_effect = None
        attempt_pdf_delete(operation)
        self.assertTrue(all(call.kwargs['fileId'] == 'old-file' for call in remove.call_args_list))
        new.refresh_from_db()
        self.assertEqual(new.drive_file_id, 'new-file')

    def test_generation_retry_uses_same_operation_even_after_rename(self, parser):
        from core.services.invoice_parser import InvoiceUploadStorageError
        files = self.storage._service.files.return_value
        files.create.return_value.execute.side_effect = TimeoutError('synthetic timeout')
        with self.assertRaises(InvoiceUploadStorageError):
            self.upload('retry-upload')
        operation = IntegrationOperation.objects.get(operation_type='file_upload')
        operation.next_retry_at = None
        operation.save(update_fields=['next_retry_at'])
        files.create.return_value.execute.side_effect = None
        files.create.return_value.execute.return_value = {'id': 'recovered-file'}
        batch = ingest_invoice_upload_batch(pdf_bytes=b'%PDF-synthetic-reupload', filename='renamed.pdf', client_request_id='retry-upload')
        self.assertEqual(batch.drive_file_id, 'recovered-file')
        self.assertEqual(IntegrationOperation.objects.filter(operation_type='file_upload').count(), 1)

    def test_default_transport_identity_remains_content_based(self, parser):
        kwargs = dict(filename='other.pdf', mime_type='application/pdf', id_number='synthetic',
                      received_at=timezone.now(), workflow_key='Synthetic')
        self.assertEqual(self.storage.upload(b'synthetic', **kwargs)[0], 'old-file')
        self.assertEqual(self.storage.upload(b'synthetic', **kwargs)[0], 'old-file')
        self.assertEqual(self.storage._service.files.return_value.create.call_count, 1)

    def test_nonprogress_publication_key_preserves_existing_laf_retry_identity(self, parser):
        kwargs = dict(filename='laf.pdf', mime_type='application/pdf', id_number='synthetic',
                      received_at=timezone.now(), workflow_key='Synthetic', publication_key='synthetic-laf')
        self.assertEqual(self.storage.upload(b'synthetic-laf', **kwargs)[0], 'old-file')
        self.assertEqual(self.storage.upload(b'synthetic-laf', **kwargs)[0], 'old-file')
        operation = IntegrationOperation.objects.get(operation_type='file_upload')
        self.assertTrue(operation.deduplication_key.startswith('google-drive:file:'))
        self.assertEqual(self.storage._service.files.return_value.create.call_count, 1)
