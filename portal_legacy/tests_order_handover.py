"""Legacy continuation must not strand or prematurely release an official order."""
from hashlib import sha256
import json
import uuid
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import DocumentPhysicalSignoff, DocumentSignoffPolicy, JawabuFarmerMaster, RequisitionBatch
from core.services.jawabu_case360 import calculate_case_tat
from core.services.jawabu_pipeline import _pipeline_stage, current_pipeline_state_label
from core.tests_telegram_authentication import BOT_TOKEN
from hb_operations.models import HomeBiogasAction
from .models import LegacyBatch, LegacyRow
from .services import case_payload
from .tests import LegacyHTTPMixin


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   SECURE_SSL_REDIRECT=False, REQUIRE_MINIAPP_IDEMPOTENCY_KEY=True)
class LegacyOrderHandoverTests(LegacyHTTPMixin, TestCase):
    def setUp(self):
        super().setUp()
        DocumentSignoffPolicy.objects.update_or_create(document_type='requisition',
            defaults={'approval_role':'IT', 'approval_roles':['IT'], 'is_active':True})
        self.farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group,
            customer_name='SYNTHETIC LEGACY ORDER CLIENT', source='portal_legacy',
            legacy_fulfillment_partner='HB', workflow_state='legacy_review', order_number='HB-12')
        self.order = RequisitionBatch.objects.create(group_configuration=self.group,
            order_number='HB-12', version=1, status='generated', filename='Synthetic order HB-12.xlsx',
            file_content=b'synthetic-retained-workbook', farmer_ids=[str(self.farmer.pk)], farmer_count=1)
        self.farmer.requisition_batch = self.order
        self.farmer.save(update_fields=['requisition_batch'])
        source = LegacyBatch.objects.create(group=self.group, namespace='synthetic-order',
            source_hash='a'*64, created_by=self.actor)
        self.row = LegacyRow.objects.create(batch=source, source_sheet='Master Data', source_row=2,
            source_hash=source.source_hash, farmer=self.farmer, committed_at=timezone.now(),
            publication_ready=True, values={'order_number':'HB-12'},
            proposal={'fields':{'order_number':'HB-12'}, 'state':'legacy_review', 'outcome':'APPROVED'})

    def confirm(self, continuation, *, expected_status=200):
        key = str(uuid.uuid4())
        body = {'state':continuation, 'revision':self.row.revision, 'request_id':key}
        for _ in range(2):
            response = self.client.post(reverse('portal_legacy_confirm', kwargs={'row_id':self.row.pk}),
                json.dumps(body), content_type='application/json', HTTP_X_REQUEST_ID=key, **self.headers)
            self.assertEqual(response.status_code, expected_status, response.content)
        self.farmer.refresh_from_db()

    def upload(self, *, expected_status=200):
        key = str(uuid.uuid4())
        response = self.client.post(reverse('portal_document_physical_signoff_upload', kwargs={
            'document_type':'requisition', 'document_id':self.order.pk}), {
                'signed_scan':SimpleUploadedFile('Synthetic signed order.pdf', b'%PDF-synthetic-scan', content_type='application/pdf'),
                'attested_complete':'true', 'expected_version':1,
                'expected_source_checksum':sha256(bytes(self.order.file_content)).hexdigest(),
            }, HTTP_X_REQUEST_ID=key, **self.headers)
        self.assertEqual(response.status_code, expected_status, response.content)
        self.farmer.refresh_from_db()
        return DocumentPhysicalSignoff.objects.get(requisition_batch=self.order)

    @patch('core.services.order_approval.GoogleDriveMediaStorage')
    def confirm_then_sign(self, continuation, storage):
        self.confirm(continuation)
        self.assertEqual(_pipeline_stage(self.farmer), 5, 'An unsigned official order must still await its signed copy')
        self.assertEqual(self.farmer.workflow_state, 'ordered')
        self.assertEqual(current_pipeline_state_label(self.farmer), 'Awaiting signed order')
        self.assertEqual(self.farmer.final_decision, '', 'Continuation must not invent a new final approval')
        self.assertFalse(HomeBiogasAction.objects.filter(farmer=self.farmer).exists())
        self.assertFalse(case_payload(self.farmer)['needs_hb_handover'])
        self.assertEqual(self.row.events.filter(action='stage_confirmed').count(), 1)
        storage.return_value.upload.return_value = ('synthetic-scan', 'https://drive.test/synthetic-scan')
        signoff = self.upload()
        self.assertEqual(signoff.status, 'signed_approved')
        action = HomeBiogasAction.objects.get(farmer=self.farmer)
        self.assertEqual(action.source_signoff_id, signoff.pk)
        self.assertEqual(_pipeline_stage(self.farmer), 6)
        self.assertEqual(current_pipeline_state_label(self.farmer), 'Installation in Progress')
        tat = calculate_case_tat(self.farmer)
        installation = next(row for row in tat['stages'] if row['key']=='hb_order_released_to_installation_completed')
        self.assertTrue(installation['running'], 'Case History remains at the legacy continuation instead of installation')

    def test_ready_for_order_continuation_then_signed_copy_advances_to_installation(self):
        self.confirm_then_sign('order')

    def test_existing_order_continuation_waits_for_signed_copy_then_advances(self):
        self.confirm_then_sign('ordered')

    def test_earlier_continuation_cannot_send_an_official_order_backwards(self):
        self.confirm('credit', expected_status=400)
        self.assertEqual(self.farmer.workflow_state, 'legacy_review')
        self.assertEqual(self.farmer.workflow_revision, 1)
        self.assertFalse(self.row.events.exists())
        self.assertFalse(HomeBiogasAction.objects.exists())

    def test_previously_saved_continuation_does_not_mask_an_accepted_order(self):
        self.confirm_then_sign('order')
        self.farmer.workflow_state = 'order'  # Facts retained by the old continuation handler.
        self.farmer.save(update_fields=['workflow_state'])
        before = (self.farmer.workflow_revision, self.farmer.pipeline_events.count())
        tat = calculate_case_tat(self.farmer)
        self.assertEqual(tat['active_stage_key'], 'hb_order_released_to_installation_completed')
        self.assertTrue(tat['running'])
        self.farmer.refresh_from_db()
        self.assertEqual((self.farmer.workflow_revision, self.farmer.pipeline_events.count()), before)

    def test_historical_handover_remains_available_without_a_native_order_or_fake_scan(self):
        self.farmer.requisition_batch = None
        self.farmer.save(update_fields=['requisition_batch'])
        self.order.delete()
        self.confirm('ordered')
        action = HomeBiogasAction.objects.get(farmer=self.farmer)
        self.assertEqual(action.legacy_origin_id, self.row.pk)
        self.assertIsNone(action.source_signoff_id)
        self.assertEqual(action.commissioning_status, 'unknown')
        self.assertFalse(DocumentPhysicalSignoff.objects.exists())
        tat = calculate_case_tat(self.farmer)
        self.assertEqual(tat['active_stage_key'], 'hb_order_released_to_installation_completed')
        self.assertFalse(tat['running'])
        installation = next(row for row in tat['stages'] if row['key']==tat['active_stage_key'])
        self.assertIsNone(installation['started_at'])

    @patch('core.services.order_approval.GoogleDriveMediaStorage')
    def test_old_legacy_handover_keeps_its_evidence_and_does_not_stall_case_history(self, storage):
        self.farmer.workflow_state = 'ordered'
        self.farmer.save(update_fields=['workflow_state'])
        action = HomeBiogasAction.objects.create(farmer=self.farmer, legacy_origin=self.row,
            source_order_number=self.order.order_number, source_requisition_version=0,
            installation_status='open', commissioning_status='unknown', cs_remarks='Retained historical note')
        storage.return_value.upload.return_value = ('synthetic-scan', 'https://drive.test/synthetic-scan')
        self.assertEqual(self.upload().status, 'signed_approved')
        action.refresh_from_db()
        self.assertEqual(action.cs_remarks, 'Retained historical note')
        self.assertIsNone(action.source_signoff_id, 'Do not rewrite the historical handover origin')
        self.assertFalse(action.events.filter(event_type='order.released_to_hb').exists())
        tat = calculate_case_tat(self.farmer)
        self.assertEqual(tat['active_stage_key'], 'hb_order_released_to_installation_completed')
        self.assertEqual(_pipeline_stage(self.farmer), 6)

    @patch('core.services.order_approval.GoogleDriveMediaStorage')
    def test_scan_storage_failure_waits_for_acceptance_then_retry_advances_once(self, storage):
        self.confirm('ordered')
        storage.return_value.upload.side_effect = RuntimeError('Synthetic provider unavailable')
        signoff = self.upload(expected_status=202)
        self.assertEqual(signoff.status, 'upload_failed')
        self.assertEqual(_pipeline_stage(self.farmer), 5)
        self.assertFalse(HomeBiogasAction.objects.exists())
        storage.return_value.upload.side_effect = None
        storage.return_value.upload.return_value = ('synthetic-scan', 'https://drive.test/synthetic-scan')
        key = str(uuid.uuid4())
        for _ in range(2):
            response = self.client.post(reverse('portal_document_physical_signoff_retry', kwargs={'signoff_id':signoff.pk}),
                json.dumps({}), content_type='application/json', HTTP_X_REQUEST_ID=key, **self.headers)
            self.assertEqual(response.status_code, 200, response.content)
        action = HomeBiogasAction.objects.get(farmer=self.farmer)
        self.assertEqual(action.events.filter(event_type='order.released_to_hb').count(), 1)
        self.farmer.refresh_from_db()
        self.assertEqual(_pipeline_stage(self.farmer), 6)
        self.assertTrue(calculate_case_tat(self.farmer)['running'])
