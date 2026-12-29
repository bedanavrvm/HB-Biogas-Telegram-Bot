"""
Unit tests for the JBL Pipeline Portal and its services.
"""
from __future__ import annotations

import json
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, StringIO
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from pypdf import PdfWriter
from PIL import Image


def synthetic_laf(pages=2, filename='laf.pdf'):
    content = BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    writer.add_metadata({'/Subject': 'Synthetic visit evidence ' * 220})
    writer.write(content)
    return SimpleUploadedFile(filename, content.getvalue(), content_type='application/pdf')


def synthetic_visit_photo():
    content = BytesIO()
    Image.new('RGB', (800, 600), 'blue').save(content, format='JPEG')
    return SimpleUploadedFile('visit.jpg', content.getvalue(), content_type='image/jpeg')

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AccessGrant,
    DocumentPhysicalSignoff,
    ComplianceAuditEvent,
    GroupSheetConfiguration,
    InvoiceUploadBatch,
    JawabuCaseComment,
    JawabuCustomer,
    JawabuCustomerPhoneHistory,
    JawabuFarmerMaster,
    JawabuMediaAccessEvent,
    JawabuPipelineEvent,
    LiveSheetRecordChange,
    MediaAttachment,
    ParsedInvoice,
    PaymentDocument,
    PortalCaseWorkspace,
    RequisitionBatch,
    UserProfile,
    WorkflowRoleCapability,
)
from core.services.jawabu_comments import master_comment_history
from core.services.jawabu_pipeline import (
    append_jbl_media_links,
    assign_order,
    all_cases,
    complete_jbl_visit,
    credit_queue,
    deferred_queue,
    farmer_to_card,
    final_review_queue,
    jbl_visit_queue,
    log_jbl_visit,
    pipeline_counts,
    requisition_queue,
    return_for_rework,
    set_credit_decision,
    set_final_decision,
    sync_farmer_to_internal_order_sheet,
    sync_farmer_to_master_sheet,
    current_pipeline_state_label,
    _master_hbg_deposit_for_sheet,
)
from core.services.workflow_transitions import WorkflowRevisionConflict


def retained_test_order(*farmers, signed=True):
    """Retain exact order membership; a display number alone is not invoice authority."""
    order_date = farmers[0].requisition_date or date(2026, 7, 24)
    content = b'synthetic-retained-order-workbook'
    batch = RequisitionBatch.objects.create(
        order_number=farmers[0].order_number, requisition_date=order_date,
        farmer_ids=[str(farmer.pk) for farmer in farmers], farmer_count=len(farmers),
        filename='synthetic-order.xlsx', file_content=content, version=1,
        finalized_at=timezone.now(), content_checksum=sha256(content).hexdigest(),
    )
    for farmer in farmers:
        farmer.requisition_date = order_date
        farmer.requisition_batch = batch
        farmer.save(update_fields=['requisition_date', 'requisition_batch'])
    if signed:
        actor, _ = get_user_model().objects.get_or_create(username='synthetic-order-attestor')
        DocumentPhysicalSignoff.objects.create(
            document_type='requisition', requisition_batch=batch, source_version=1,
            source_checksum=batch.content_checksum, source_filename=batch.filename,
            source_content_type=batch.content_type, status='signed_approved',
            uploaded_by=actor, approved_by=actor, approved_at=timezone.now(),
            scan_filename='synthetic-scan.pdf', scan_content_type='application/pdf', scan_checksum='a' * 64,
        )
    return batch


class JblPipelineServiceTestCase(TestCase):
    """Test suite for the jawabu_pipeline service queue and write functions."""

    def setUp(self):
        from core.services.group_config import GroupRegistry
        from core.models import ComplianceAuditChainState
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        # Registry process state is not rolled back with Django's test database.
        # Prevent another workflow's cached configuration leaking into this suite.
        original_registry = GroupRegistry._instance
        GroupRegistry._instance = None
        self.addCleanup(setattr, GroupRegistry, '_instance', original_registry)
        # Create standard test config
        self.config = GroupSheetConfiguration.objects.create(
            group_id='-1003701615384',
            sheet_id='1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
            sheet_name='Master Data',
            enabled=True,
            workflow={
                'type': 'jawabu',
                'master_sync_enabled': True,
                'master_sheet_id': '1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
                'master_sheet_name': 'Master Data',
                'master_header_row': 3,
                'master_data_start_row': 5,
            },
        )

        # Stage 1: HB Visited
        self.farmer_stage1 = JawabuFarmerMaster.objects.create(
            customer_name='Farmer One',
            deposit_paid_hbg=Decimal('5000'), actual_receipts='5000.00',
            national_id='11111111',
            primary_phone='254711111111',
            sign_date='24-June-2026',
            county='Kiambu',
            branch='Ruiru',
            village='Test village',
            status='active',
        )

        # Stage 2: JBL Visited
        self.farmer_stage2 = JawabuFarmerMaster.objects.create(
            customer_name='Farmer Two',
            national_id='22222222',
            primary_phone='254722222222',
            sign_date='24-June-2026',
            county='Kiambu',
            branch='Thika',
            jbl_visit_date=date(2026, 6, 25),
            jbl_officer='Officer Bob',
            jbl_visit_status='Visited, Awaiting Credit Analysis',
            status='active',
        )

        # Stage 3: Credit Approved, awaiting Head of Rural final review
        self.farmer_stage_review = JawabuFarmerMaster.objects.create(
            customer_name='Farmer Review',
            national_id='33333332',
            primary_phone='254733333332',
            sign_date='24-June-2026',
            county='Nakuru',
            branch='Naivasha',
            jbl_visit_date=date(2026, 6, 25),
            jbl_officer='Officer Bob',
            jbl_visit_status='Approved',
            credit_decision='Approved',
            imab_created='Yes',
            customer_no='15118',
            workflow_state='final_review',
            status='active',
        )

        # Stage 4: Final approved, awaiting order
        self.farmer_stage3 = JawabuFarmerMaster.objects.create(
            customer_name='Farmer Three',
            national_id='33333333',
            primary_phone='254733333333',
            sign_date='24-June-2026',
            county='Nakuru',
            branch='Naivasha',
            jbl_visit_date=date(2026, 6, 25),
            jbl_officer='Officer Bob',
            jbl_visit_status='Approved',
            credit_decision='Approved',
            imab_created='Yes',
            customer_no='15119',
            final_decision='Approved',
            status='active',
        )

        # Stage 5: Ordered
        self.farmer_stage4 = JawabuFarmerMaster.objects.create(
            customer_name='Farmer Four',
            national_id='44444444',
            primary_phone='254744444444',
            sign_date='24-June-2026',
            county='Meru',
            branch='Maua',
            jbl_visit_date=date(2026, 6, 25),
            jbl_officer='Officer Bob',
            jbl_visit_status='Approved',
            credit_decision='Approved',
            imab_created='Yes',
            customer_no='15120',
            final_decision='Approved',
            order_number='JBL-2026-004',
            requisition_date=date(2026, 6, 26),
            status='active',
        )

        self.farmer_stage1.repayment_date, self.farmer_stage1.repayment_day = '15', 15
        self.farmer_stage1.repayment_tenor, self.farmer_stage1.repayment_tenor_months = '12', 12
        self.farmer_stage1.save(update_fields=['repayment_date', 'repayment_day', 'repayment_tenor', 'repayment_tenor_months'])

    def test_jbl_visit_queue(self):
        """Verify that jbl_visit_queue only returns Stage 1 (HB visited but JBL not)."""
        queue = list(jbl_visit_queue())
        self.assertIn(self.farmer_stage1, queue)
        self.assertNotIn(self.farmer_stage2, queue)
        self.assertNotIn(self.farmer_stage3, queue)
        self.assertNotIn(self.farmer_stage4, queue)

    @override_settings(TELEGRAM_BOT_TOKEN='test-token', TELEGRAM_DEFAULT_CHAT_ID='-1003701615384')
    @patch('requests.post')
    def test_final_approval_notification_is_staff_friendly(self, post):
        from core.services.group_config import GroupRegistry
        from core.services.jawabu_pipeline import _notify_final_approved

        GroupRegistry._instance = None
        self.addCleanup(setattr, GroupRegistry, '_instance', None)
        _notify_final_approved(self.farmer_stage1)

        payload = post.call_args.kwargs['data']
        self.assertEqual(payload['chat_id'], self.config.group_id)
        self.assertNotIn('parse_mode', payload)
        self.assertIn('✅ Final decision approved', payload['text'])
        self.assertNotIn('ID:', payload['text'])
        self.assertNotIn('Phone:', payload['text'])
        self.assertIn('Farmer: Farmer One', payload['text'])
        self.assertIn('ready for order batching in the Pipeline Portal.', payload['text'])

    def test_jbl_visit_queue_orders_by_hbg_visit_and_supports_search(self):
        later = JawabuFarmerMaster.objects.create(
            customer_name='Later HBG Visit', national_id='99999999',
            primary_phone='254799999999', sign_date='30-June-2026',
            county='Kiambu', branch='Ruiru', status='active',
        )
        queue = list(jbl_visit_queue())
        self.assertLess(queue.index(self.farmer_stage1), queue.index(later))
        self.assertEqual(list(jbl_visit_queue('Later HBG')), [later])

    def test_credit_queue(self):
        """Verify that credit_queue only returns Stage 2 (JBL visited but credit decision not set)."""
        queue = list(credit_queue())
        self.assertNotIn(self.farmer_stage1, queue)
        self.assertIn(self.farmer_stage2, queue)
        self.assertNotIn(self.farmer_stage_review, queue)
        self.assertNotIn(self.farmer_stage3, queue)
        self.assertNotIn(self.farmer_stage4, queue)

    def test_final_review_queue(self):
        """Verify final review queue only returns BRO analysis-complete records."""
        queue = list(final_review_queue())
        self.assertNotIn(self.farmer_stage1, queue)
        self.assertNotIn(self.farmer_stage2, queue)
        self.assertIn(self.farmer_stage_review, queue)
        self.assertNotIn(self.farmer_stage3, queue)
        self.assertNotIn(self.farmer_stage4, queue)

    def test_requisition_queue(self):
        """Verify that requisition_queue only returns Stage 3 (Credit Approved but no Order No)."""
        queue = list(requisition_queue())
        self.assertNotIn(self.farmer_stage1, queue)
        self.assertNotIn(self.farmer_stage2, queue)
        self.assertIn(self.farmer_stage3, queue)
        self.assertNotIn(self.farmer_stage4, queue)

    def test_pipeline_counts(self):
        """Verify counts computed for the dashboard."""
        counts = pipeline_counts()
        self.assertEqual(counts['jbl_queue'], 1)
        self.assertEqual(counts['credit_queue'], 1)
        self.assertEqual(counts['final_review_queue'], 1)
        self.assertEqual(counts['requisition_queue'], 1)
        self.assertEqual(counts['total'], 5)

    def test_all_cases_filters_by_county_and_branch(self):
        """Verify all-cases browsing supports combined county and branch filters."""
        results = list(all_cases(county='Nakuru', branch='Naivasha'))
        self.assertEqual(results, [self.farmer_stage_review, self.farmer_stage3])

        branch_only = list(all_cases(branch='Thika'))
        self.assertEqual(branch_only, [self.farmer_stage2])

    @patch('core.services.jawabu_pipeline.append_jbl_media_uploads')
    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_visit_requires_village_before_state_changes_or_uploads(self, publication, uploads):
        from core.services.jawabu_pipeline import preflight_jbl_visit_completion
        for village in ['', '   ', 'x' * 256]:
            with self.subTest(village=village):
                ok, error, result = complete_jbl_visit(
                    self.farmer_stage1, categorized_files={}, visit_date=date(2026, 6, 28),
                    officer='Test officer', visit_status='Visited, Awaiting Credit Analysis', village=village,
                )
                self.assertFalse(ok)
                self.assertIn('village', error.casefold())
                self.assertFalse(result['evidence_saved'])
                ok, error = log_jbl_visit(
                    self.farmer_stage1, visit_date=date(2026, 6, 28), officer='Test officer',
                    visit_status='Visited, Awaiting Credit Analysis', village=village,
                )
                self.assertFalse(ok)
        self.farmer_stage1.village = ''
        self.farmer_stage1.save(update_fields=['village'])
        ok, error, _ = preflight_jbl_visit_completion(
            self.farmer_stage1, visit_date=date(2026, 6, 28), visit_status='Visited, Awaiting Credit Analysis',
        )
        self.assertFalse(ok)
        self.assertEqual(error, 'Enter the village.')
        uploads.assert_not_called()
        publication.assert_not_called()
        self.assertFalse(JawabuPipelineEvent.objects.filter(farmer=self.farmer_stage1).exists())

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_visit_saves_trimmed_village_and_replay_does_not_revalidate_it(self, _publication):
        args = dict(visit_date=date(2026, 6, 28), officer='Test officer',
                    visit_status='Visited, Awaiting Credit Analysis', request_id='required-village-visit')
        ok, error = log_jbl_visit(self.farmer_stage1, village='  Test area  ', **args)
        self.assertTrue(ok, error)
        self.farmer_stage1.refresh_from_db()
        self.assertEqual(self.farmer_stage1.village, 'Test area')
        ok, error = log_jbl_visit(self.farmer_stage1, village='', **args)
        self.assertTrue(ok, error)
        self.farmer_stage1.refresh_from_db()
        self.assertEqual(self.farmer_stage1.village, 'Test area')

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_deferred_jbl_visit_enters_deferred_queue_without_pending_credit(self, _reserve):
        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=date(2026, 6, 28),
            officer='Officer Joe',
            visit_status='Deferred / On Hold',
            comment='Customer asked to pause the visit.',
            sender='Officer Joe',
            request_id='deferred-jbl-visit-test',
        )
        self.assertTrue(ok, error)
        self.farmer_stage1.refresh_from_db()
        self.assertIn(self.farmer_stage1, deferred_queue())
        self.assertNotIn(self.farmer_stage1, credit_queue())
        self.assertEqual(farmer_to_card(self.farmer_stage1)['credit_decision_label'], 'Not done')
        from core.services.jawabu_case360 import serialize_case360
        self.assertEqual(serialize_case360(self.farmer_stage1)['sections']['credit']['decision_label'], 'Not done')
        self.assertEqual(list(all_cases(status='deferred')), [self.farmer_stage1])
        self.assertNotIn(self.farmer_stage1, all_cases(status='credit'))

        # An actual earlier credit decision is history, not an empty stage.
        self.farmer_stage1.credit_decision = 'Approved'
        self.assertEqual(farmer_to_card(self.farmer_stage1)['credit_decision_label'], 'Approved')

    def test_all_cases_status_filter_respects_stage_and_rejects_unknown_value(self):
        self.assertIn(self.farmer_stage1, all_cases(status='jbl_visit'))
        self.assertIn(self.farmer_stage2, all_cases(status='credit'))
        self.assertIn(self.farmer_stage_review, all_cases(status='final_review'))
        self.assertIn(self.farmer_stage3, all_cases(status='order'))
        self.assertIn(self.farmer_stage4, all_cases(status='ordered'))
        self.assertFalse(all_cases(status='unexpected').exists())

    def test_all_cases_combines_selections_within_fields_and_narrows_across_fields(self):
        self.assertEqual(set(all_cases(status=['credit', 'final_review'])),
                         {self.farmer_stage2, self.farmer_stage_review})
        self.assertEqual(list(all_cases(status=['credit', 'final_review'],
                                       county=['Nakuru'], branch=['Naivasha', 'Thika'])),
                         [self.farmer_stage_review])

    def test_farmer_card_exposes_hb_visit_date_source(self):
        card = farmer_to_card(self.farmer_stage1)
        self.assertEqual(card['sign_date'], '24-06-2026')
        self.assertEqual(card['hbg_visit_date_label'], '24/06/2026')

    def test_farmer_card_strips_legacy_hb_date_marker(self):
        self.farmer_stage1.sign_date = "'15-May-2026"
        self.farmer_stage1.save(update_fields=['sign_date', 'updated_at'])

        card = farmer_to_card(self.farmer_stage1)

        self.assertEqual(card['sign_date'], '15-05-2026')
        self.assertEqual(card['hbg_visit_date'], '2026-05-15')
        self.assertEqual(card['hbg_visit_date_label'], '15/05/2026')

    def test_farmer_card_location_excludes_branch_and_collapses_repeated_places(self):
        self.farmer_stage1.county = 'Kiambu'
        self.farmer_stage1.sub_county = 'kiambu'
        self.farmer_stage1.village = 'Kahawa West'
        self.farmer_stage1.branch = 'Ruiru'

        card = farmer_to_card(self.farmer_stage1)

        self.assertEqual(card['location_label'], 'Kiambu | Kahawa West')
        self.assertNotIn('Ruiru', card['location_label'])

    @patch('core.services.jawabu_approvals.visit_evidence_status')
    @patch('core.services.jawabu_approvals.approval_payload')
    def test_queue_card_skips_case_detail_lookup_fanout(self, mock_approvals, mock_evidence):
        """Queue rendering must not issue per-row evidence/approval queries."""
        card = farmer_to_card(self.farmer_stage1, include_detail_metadata=False)

        self.assertEqual(card['visit_evidence'], {})
        self.assertEqual(card['approvals'], {})
        mock_approvals.assert_not_called()
        mock_evidence.assert_not_called()

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_log_jbl_visit(self, mock_reserve_publication):
        """Verify Advance from Stage 1 to Stage 2."""
        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=date(2026, 6, 28),
            officer='Officer Joe',
            visit_status='Visited, Awaiting Credit Analysis',
            comment='Ready for credit review',
            county='Muranga',
            sub_county='Kandara',
            village='Gakira',
        )
        self.assertTrue(ok)
        self.assertEqual(error, '')
        self.assertEqual(self.farmer_stage1.jbl_visit_status, 'Visited, Awaiting Credit Analysis')
        self.assertEqual(self.farmer_stage1.jbl_officer, 'Officer Joe')
        self.assertEqual(self.farmer_stage1.jbl_visit_date, date(2026, 6, 28))
        self.assertEqual(self.farmer_stage1.jbl_visit_comment, 'Ready for credit review')
        visit_event = self.farmer_stage1.pipeline_events.get(action='jbl_visit_completed')
        self.assertIn('visit_date', visit_event.old_values)
        self.assertEqual(visit_event.new_values['visit_date'], '2026-06-28')
        self.assertEqual(self.farmer_stage1.county, 'Muranga')
        self.assertEqual(self.farmer_stage1.sub_county, 'Kandara')
        self.assertEqual(self.farmer_stage1.village, 'Gakira')
        mock_reserve_publication.assert_called_once()

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_jbl_visit_comment_is_append_only_and_retry_safe(self, mock_reserve_publication):
        request_id = 'jbl-comment-1'
        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=date(2026, 6, 28),
            officer='Officer Joe',
            visit_status='Visited, Awaiting Credit Analysis',
            comment='Client requested a morning follow-up.',
            sender='Officer Joe',
            request_id=request_id,
        )

        self.assertTrue(ok, error)
        comment = self.farmer_stage1.case_comments.get(request_id=request_id)
        self.assertEqual(comment.stage_key, 'jbl_visit')
        self.assertEqual(comment.role_code, 'JBL_OFFICER')
        self.assertEqual(comment.role_label, 'JBL Officer')
        self.assertEqual(comment.comment, 'Client requested a morning follow-up.')

        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=date(2026, 6, 28),
            officer='Officer Joe',
            visit_status='Visited, Awaiting Credit Analysis',
            comment='Client requested a morning follow-up.',
            sender='Officer Joe',
            request_id=request_id,
        )
        self.assertTrue(ok, error)
        self.assertEqual(self.farmer_stage1.case_comments.count(), 1)

    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    @patch('core.services.jawabu_pipeline.sync_farmer_to_internal_order_sheet')
    def test_log_jbl_visit_rejects_date_before_hbg_visit(self, mock_order_sync, mock_sync):
        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=date(2026, 6, 23),
            officer='Officer Joe',
            visit_status='Visited, Awaiting Credit Analysis',
        )
        self.assertFalse(ok)
        self.assertIn('cannot be earlier than the HBG visit date', error)
        mock_sync.assert_not_called()
        mock_order_sync.assert_not_called()

    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    @patch('core.services.jawabu_pipeline.sync_farmer_to_internal_order_sheet')
    def test_log_jbl_visit_rejects_future_date(self, mock_order_sync, mock_sync):
        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=timezone.localdate() + timedelta(days=1),
            officer='Officer Joe',
            visit_status='Visited, Awaiting Credit Analysis',
        )

        self.assertFalse(ok)
        self.assertIn('cannot be later than today', error)
        mock_sync.assert_not_called()
        mock_order_sync.assert_not_called()

    @patch('core.services.jawabu_pipeline.sync_farmer_to_internal_order_sheet')
    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    def test_scheduling_handoff_is_not_a_loggable_jbl_visit_outcome(self, mock_sync, mock_order_sync):
        """FarmUp may queue a visit, but only an officer may record its outcome."""
        ok, error = log_jbl_visit(
            self.farmer_stage1,
            visit_date=date(2026, 6, 28),
            officer='Officer Joe',
            visit_status='JBL to Schedule Visit',
        )

        self.assertFalse(ok)
        self.assertIn('outcome of the JBL visit', error)
        self.farmer_stage1.refresh_from_db()
        self.assertIsNone(self.farmer_stage1.jbl_visit_date)
        mock_sync.assert_not_called()
        mock_order_sync.assert_not_called()

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_existing_portal_cases_share_a_verified_batch(self, gateway):
        from core.tests import FakeMasterDataSheet, FakeJawabuService
        from core.services.jawabu_master import MASTER_SYSTEM_HEADERS
        from core.services.portal_publication import MASTER_OPERATION, reserve_farmer_publication, attempt_publication
        from core.models import IntegrationOperation, LiveSheetRecordChange
        headers = ['No.', 'Case ID', 'Customer Name', 'Unit Number', 'Serial No', 'HB Deposit Date',
                   'Village', *MASTER_SYSTEM_HEADERS]
        sheet = FakeMasterDataSheet(headers)
        sheet.values = [[], [], headers, []]
        gateway.return_value = FakeJawabuService(sheet)
        jobs = []
        for index in range(2):
            farmer = JawabuFarmerMaster.objects.create(customer_name=f'TEST {index}', county='Kiambu', village='Village')
            row = [''] * len(headers)
            row[headers.index('Master Record ID')] = str(farmer.pk)
            sheet.values.append(row)
            LiveSheetRecordChange.objects.create(group_configuration=self.config, group_id=self.config.group_id,
                sheet_id=self.config.sheet_id, sheet_tab='Master Data', row_number=index+5,
                record_key=str(farmer.pk), action='create', status='success')
            old = reserve_farmer_publication(farmer, deduplication_namespace='previous', operation_types=[MASTER_OPERATION])[0]
            old.status = IntegrationOperation.STATUS_SUCCEEDED
            old.metadata['result'] = {'action': MASTER_OPERATION}
            old.save()
            jobs.append(reserve_farmer_publication(farmer, operation_types=[MASTER_OPERATION])[0])
        result = attempt_publication(jobs[0], batch_limit=10)
        self.assertEqual(result.get('batch_size'), 2)
        self.assertEqual(len(sheet.spreadsheet.requests), 1)
        for job, row in zip(jobs, sheet.values[4:], strict=True):
            job.refresh_from_db()
            self.assertEqual(job.status, 'succeeded')
            self.assertEqual(row[headers.index('Village')], 'VILLAGE')
        self.assertEqual(LiveSheetRecordChange.objects.filter(action='update').count(), 2)

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_sync_writes_jbl_location_fields(self, mock_get_sheets):
        """Verify editable JBL visit location fields are pushed to Master Data."""
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        self.farmer_stage1.county = 'Muranga'
        self.farmer_stage1.sub_county = 'Kandara'
        self.farmer_stage1.village = 'Gakira'
        self.farmer_stage1.save(update_fields=['county', 'sub_county', 'village', 'updated_at'])

        headers = [
            'No.',
            'Customer Name',
            'National ID',
            'Primary Phone',
            'County',
            'Constituency',
            'Village',
            'Last Updated At',
        ]
        fake_sheet = FakeMasterDataSheet(headers, [
            '1',
            self.farmer_stage1.customer_name,
            self.farmer_stage1.national_id,
            self.farmer_stage1.primary_phone,
            'Kiambu',
            '',
            '',
            '',
        ])
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        row = fake_sheet.values[4]
        self.assertEqual(row[4], 'MURANGA')
        self.assertEqual(row[5], 'KANDARA')
        self.assertEqual(row[6], 'GAKIRA')

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_nakuru_case_publishes_to_eco_conserve_tab(self, mock_get_sheets):
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        self.farmer_stage1.county = 'Nakuru'
        self.farmer_stage1.save(update_fields=['county', 'updated_at'])
        sheet = FakeMasterDataSheet(['No.', 'Customer Name', 'National ID', 'Primary Phone'])
        mock_get_sheets.return_value = FakeJawabuService(sheet)

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(mock_get_sheets.call_args.kwargs['sheet_name'], 'Eco-conserve')
        self.assertEqual(sheet.values[4][1], 'FARMER ONE')

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_native_correction_clears_optional_values_on_both_registers(self, gateway):
        from django.contrib.auth import get_user_model
        from core.tests import FakeMasterDataSheet, FakeJawabuService
        from core.services.portal_case_corrections import correct_case_fields
        actor = get_user_model().objects.create_user(username='synthetic-location-corrector')
        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'County', 'Constituency', 'Village', 'Secondary Phone']
        for county, tab in [('Kiambu','Master Data'), ('Nakuru','Eco-conserve')]:
            farmer = JawabuFarmerMaster.objects.create(customer_name='Synthetic clear '+county,
                national_id='99998888' if county=='Kiambu' else '99998889', primary_phone='254700000088',
                county=county, sub_county='Synthetic unchanged constituency', village='Wrong landmark', secondary_phone='254700000089')
            sheet = FakeMasterDataSheet(headers)
            gateway.return_value = FakeJawabuService(sheet)
            self.assertTrue(sync_farmer_to_master_sheet(farmer))
            with patch('core.services.portal_publication.reserve_farmer_publication', return_value=[]):
                farmer = correct_case_fields(farmer, values={'village':'', 'secondary_phone':''},
                    expected_revision=farmer.workflow_revision, reason='Synthetic removal', request_id='clear-'+county, actor=actor)
            self.assertTrue(sync_farmer_to_master_sheet(farmer))
            self.assertEqual(gateway.call_args.kwargs['sheet_name'], tab)
            self.assertEqual(sheet.values[4][6:8], ['', ''])
            self.assertEqual(farmer.sub_county, 'Synthetic unchanged constituency')

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_and_eco_first_case_starts_on_row_two(self, mock_get_sheets):
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        self.config.workflow = {**(self.config.workflow or {}),
                                'master_header_row': 1, 'master_data_start_row': 2}
        self.config.save(update_fields=['workflow'])
        eco_farmer = JawabuFarmerMaster.objects.create(customer_name='FARMER TWO', county='Nakuru')
        for farmer, tab in ((self.farmer_stage1, 'Master Data'), (eco_farmer, 'Eco-conserve')):
            with self.subTest(tab=tab):
                sheet = FakeMasterDataSheet(['No.', 'Customer Name', 'National ID', 'Primary Phone'])
                sheet.values = [list(sheet.values[2])]
                mock_get_sheets.return_value = FakeJawabuService(sheet)
                self.assertTrue(sync_farmer_to_master_sheet(farmer))
                self.assertEqual(mock_get_sheets.call_args.kwargs['sheet_name'], tab)
                self.assertEqual(sheet.values[1][1], farmer.customer_name.upper())
                self.assertFalse(any('BACKEND-OWNED:' in str(value) for value in sheet.values[1]))

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_second_case_appends_after_existing_row_two_on_both_tabs(self, mock_get_sheets):
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        self.config.workflow = {**(self.config.workflow or {}),
                                'master_header_row': 1, 'master_data_start_row': 2}
        self.config.save(update_fields=['workflow'])
        headers = ['No.', 'Case ID', 'Customer Name', 'National ID', 'Primary Phone']
        for offset, (tab, county) in enumerate((('Master Data', 'Kiambu'), ('Eco-conserve', 'Nakuru'))):
            with self.subTest(tab=tab):
                first = JawabuFarmerMaster.objects.create(
                    customer_name=f'First {tab}', national_id=f'1234567{offset * 2}',
                    primary_phone=f'25471111111{offset * 2}', county=county,
                )
                second = JawabuFarmerMaster.objects.create(
                    customer_name=f'Second {tab}', national_id=f'1234567{offset * 2 + 1}',
                    primary_phone=f'25471111111{offset * 2 + 1}', county=county,
                )
                sheet = FakeMasterDataSheet(headers)
                sheet.values = [list(headers)]
                mock_get_sheets.return_value = FakeJawabuService(sheet)

                self.assertTrue(sync_farmer_to_master_sheet(first))
                row_two = list(sheet.values[1])
                self.assertTrue(sync_farmer_to_master_sheet(second))
                self.assertEqual(mock_get_sheets.call_args.kwargs['sheet_name'], tab)
                self.assertEqual(sheet.values[1], row_two)
                self.assertEqual(sheet.values[2][headers.index('Customer Name')], second.customer_name.upper())
                self.assertEqual(sheet.values[2][headers.index('No.')], 2)

    def test_master_and_eco_numbering_skips_empty_rows_without_moving_cases(self):
        from core.tests import FakeMasterDataSheet
        from core.services.jawabu_master import (
            header_lookup_from_headers, next_master_case_number, repair_master_sheet_numbers,
        )

        headers = ['No.', 'Customer Name']
        for tab_name in ('Master Data', 'Eco-conserve'):
            with self.subTest(tab=tab_name):
                sheet = FakeMasterDataSheet(headers)
                sheet.values[4] = ['1', 'First']
                sheet.values.extend([[], ['3', 'Second']])
                self.assertEqual(next_master_case_number(sheet.values, header_lookup_from_headers(headers), 5), 3)
                changed = repair_master_sheet_numbers(sheet, header_lookup_from_headers(headers), 5)
                self.assertEqual(changed, 1)
                self.assertEqual(sheet.values[4][0], '1')
                self.assertEqual(sheet.values[5], [])
                self.assertEqual(sheet.values[6][0], 2)
                self.assertEqual(repair_master_sheet_numbers(sheet, header_lookup_from_headers(headers), 5), 0)

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_new_publication_uses_first_empty_row_and_preserves_formula_only_rows(self,mock_get_sheets):
        from core.tests import FakeMasterDataSheet,FakeJawabuService
        headers=['No.','Case ID','Customer Name','National ID','Primary Phone']
        self.config.workflow={**self.config.workflow,'master_header_row':1,'master_data_start_row':2}
        self.config.save(update_fields=['workflow'])
        for county in ('Kiambu','Nakuru'):
            with self.subTest(county=county):
                self.farmer_stage1.county=county;self.farmer_stage1.save(update_fields=['county'])
                sheet=FakeMasterDataSheet(headers)
                sheet.values=[headers,['1','','EXISTING','22222222'],['','','=IF(1=1,"","")'],[],['2','','KEEP LAST','33333333']]
                mock_get_sheets.return_value=FakeJawabuService(sheet)
                self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
                self.assertEqual(sheet.values[3][headers.index('Customer Name')],'FARMER ONE')
                self.assertEqual(sheet.values[2],['','','=IF(1=1,"","")'])
                self.assertEqual(sheet.values[4],['2','','KEEP LAST','33333333'])

    def test_single_case_and_upload_log_keep_short_date_format(self):
        from unittest.mock import Mock
        from core.services.jawabu_master import append_master_import_log, write_master_typed_cells

        sheet = Mock(id=4)
        sheet.row_values.return_value = ['Date Visited', 'Last Updated At', 'Preferred Repayment Date']
        write_master_typed_cells(sheet, [(2, ['09/03/2026', '01-12-2026 14:30', '5th'])],
                                 [0], [1], [], headers=sheet.row_values.return_value, header_row=1)
        requests = sheet.spreadsheet.batch_update.call_args.args[0]['requests']
        self.assertEqual([r['repeatCell']['cell']['userEnteredFormat']['numberFormat'] for r in requests],
                         [{'type': 'DATE', 'pattern': 'd-mmm-yyyy'},
                          {'type': 'DATE_TIME', 'pattern': 'd-mmm-yyyy HH:mm'}])
        service = Mock()
        service._client.open_by_key.return_value.worksheet.return_value = sheet
        sheet.row_values.return_value = ['Committed At', 'Batch ID', 'Source Filename', 'Group ID', 'Uploaded By',
                                         'Total Rows', 'Created', 'Updated', 'Conflicts', 'Errors']
        sheet.append_rows.return_value = {'updates': {'updatedRange': "'Upload Log'!A9:J9"}}
        sheet.spreadsheet.batch_update.reset_mock()
        append_master_import_log(service=service, log_sheet_name='Upload Log', batch=Mock(), result={})
        request = sheet.spreadsheet.batch_update.call_args.args[0]['requests'][0]['repeatCell']
        self.assertEqual(request['range']['startColumnIndex'], 0)
        self.assertEqual(request['range']['startRowIndex'], 8)
        self.assertEqual(request['cell']['userEnteredFormat']['numberFormat']['pattern'], 'd-mmm-yyyy HH:mm')

    def test_master_and_eco_date_columns_use_short_month_and_keep_time(self):
        from core.tests import FakeMasterDataSheet
        from core.services.jawabu_master import (
            master_date_column_indexes, master_datetime_column_indexes, write_master_date_cells,
        )

        headers = ['No.', 'Customer Name', 'Sign Date', 'Installation Date / Scheduled / Estimated Date',
                   'Commissioning Date', 'Invoice Date', 'Deferred Until', 'Last Updated At']
        for tab_name in ('Master Data', 'Eco-conserve', 'Orders'):
            with self.subTest(tab=tab_name):
                sheet = FakeMasterDataSheet(headers)
                formats = []
                sheet.format = lambda cell_range, style: formats.append((cell_range, style))
                sheet.values[4] = ['1', 'First', '', '', '', '', '', '']
                row = ['1', 'First', '12/05/2026', '12-May-2026', '12-May-2026',
                       '12-May-2026', '12-May-2026', '12-05-2026 14:30']
                write_master_date_cells(sheet, [(5, row)], master_date_column_indexes(headers),
                                        master_datetime_column_indexes(headers))
                self.assertEqual(sheet.values[4][2:7], ['12-May-2026'] * 5)
                self.assertEqual(sheet.values[4][7], '12-May-2026 14:30')
                requests = [request['repeatCell'] for payload in sheet.spreadsheet.requests
                            for request in payload.get('requests', []) if 'repeatCell' in request]
                patterns = [item['cell']['userEnteredFormat']['numberFormat']['pattern'] for item in requests]
                self.assertIn('d-mmm-yyyy', patterns)
                self.assertIn('d-mmm-yyyy HH:mm', patterns)
                self.assertEqual(len(sheet.spreadsheet.requests), 1)

    def test_eco_salesperson_variants_route_at_intake(self):
        from types import SimpleNamespace
        from core.services.requisition_partners import PARTNER_ECO, PARTNER_HB, fulfillment_partner_for_farmer

        for value in ('EcoConserve Jawabu', 'Eco-conserve Jawabu', 'ECO CONSERVE/JAWABU', 'eco.conserve'):
            with self.subTest(value=value):
                self.assertEqual(
                    fulfillment_partner_for_farmer(SimpleNamespace(county='Kiambu', hb_sales_person=value)),
                    PARTNER_ECO,
                )
        self.assertEqual(
            fulfillment_partner_for_farmer(SimpleNamespace(county='Kiambu', hb_sales_person='Eco technician')),
            PARTNER_HB,
        )

    @patch('core.services.jawabu_master.write_rows_to_master_sheet')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_direct_farmup_sheet_sync_splits_partner_tabs(self, mock_get_sheets, mock_write):
        from types import SimpleNamespace
        from core.services.jawabu_master import sync_committed_farmup_rows_to_master_sheet
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        mock_get_sheets.side_effect = lambda *, sheet_name, **kwargs: FakeJawabuService(
            FakeMasterDataSheet(['No.', 'Customer Name'])
        )
        mock_write.side_effect = lambda **kwargs: {
            'created': len(kwargs['cleaned_rows']), 'updated': 0, 'conflicts': 0, 'errors': [],
        }
        rows = [
            {'county': 'Kiambu', 'hb_sales_person': 'Eco-Conserve Jawabu'},
            {'county': 'Kiambu', 'hb_sales_person': 'Mary'},
        ]
        result = sync_committed_farmup_rows_to_master_sheet(
            batch=SimpleNamespace(), cleaned_rows=rows, group_config=self.config,
        )
        self.assertTrue(result['success'])
        self.assertEqual(result['created'], 2)
        self.assertEqual(
            {call.kwargs['sheet_name'] for call in mock_get_sheets.call_args_list},
            {'Eco-conserve', 'Master Data'},
        )

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_corrected_partner_moves_only_its_verified_sheet_row(self, mock_get_sheets):
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Other Field']
        master = FakeMasterDataSheet(headers)
        eco = FakeMasterDataSheet(headers)
        mock_get_sheets.side_effect = lambda *, sheet_name, **kwargs: FakeJawabuService(
            eco if sheet_name == 'Eco-conserve' else master
        )
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        master.update_cell(5, 5, 'Staff note to retain')

        self.farmer_stage1.hb_sales_person = 'Eco-conserve Jawabu'
        self.farmer_stage1.save(update_fields=['hb_sales_person', 'updated_at'])
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(eco.values[4][4], 'Staff note to retain')
        self.assertFalse(any(str(value).strip() for value in master.values[4]))
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(len(eco.values), 5)

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_partner_move_retains_old_row_when_destination_unavailable(self, mock_get_sheets):
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone']
        master = FakeMasterDataSheet(headers)
        eco = FakeMasterDataSheet(headers)
        mock_get_sheets.side_effect = lambda *, sheet_name, **kwargs: (
            FakeJawabuService(master) if sheet_name == 'Master Data' else None
        )
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.farmer_stage1.county = 'Nakuru'
        self.farmer_stage1.save(update_fields=['county', 'updated_at'])
        unavailable = FakeJawabuService(eco)
        unavailable.is_available = lambda: False
        mock_get_sheets.side_effect = lambda *, sheet_name, **kwargs: (
            unavailable if sheet_name == 'Eco-conserve' else FakeJawabuService(master)
        )
        self.assertFalse(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(master.values[4][1], 'FARMER ONE')

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_eco_conserve_unavailable_names_target_in_failure_context(self, mock_get_sheets):
        self.farmer_stage1.hb_sales_person = 'ECOCONSERVE JAWABU'
        self.farmer_stage1.save(update_fields=['hb_sales_person', 'updated_at'])
        mock_get_sheets.return_value.is_available.return_value = False
        mock_get_sheets.return_value.availability_failure = {}
        failure_context = {}

        self.assertFalse(sync_farmer_to_master_sheet(self.farmer_stage1, failure_context=failure_context))
        self.assertEqual(failure_context['sheet_tab'], 'Eco-conserve')
        self.assertEqual(failure_context['phase'], 'connection')
        self.assertIn('Eco-conserve', failure_context['detail'])

    @patch('core.services.jawabu_pipeline._jawabu_group_config')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_keeps_hb_deposit_separate_from_lgf_and_plain(self, mock_get_sheets, mock_group_config):
        """LGF remains in Django for payments, not the JBL Sheet deposit."""
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        self.farmer_stage1.deposit_paid_hbg = Decimal('5000.00')
        self.farmer_stage1.system_deposit_paid_jbl = Decimal('13500.50')
        self.farmer_stage1.save(update_fields=['deposit_paid_hbg', 'system_deposit_paid_jbl', 'updated_at'])
        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Deposit Paid to HB', 'Deposit Paid to JBL']
        fake_sheet = FakeMasterDataSheet(headers)
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)
        mock_group_config.return_value = self.config

        self.assertEqual(_master_hbg_deposit_for_sheet(self.farmer_stage1), '5000')
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))

        row = fake_sheet.values[-1]
        self.assertEqual(row[headers.index('Deposit Paid to HB')], 5000)
        self.assertEqual(row[headers.index('Deposit Paid to JBL')], '')
        self.farmer_stage1.refresh_from_db()
        self.assertEqual(self.farmer_stage1.system_deposit_paid_jbl, Decimal('13500.50'))

        # A later SysUp update must not clear an independently maintained
        # JBL deposit in an already-published Sheet row either.
        fake_sheet.values[-1][headers.index('Deposit Paid to JBL')] = 7000
        self.farmer_stage1.system_deposit_paid_jbl = Decimal('14500.50')
        self.farmer_stage1.save(update_fields=['system_deposit_paid_jbl', 'updated_at'])
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(Decimal(str(fake_sheet.values[-1][headers.index('Deposit Paid to JBL')])), Decimal('7000.00'))

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_projection_uppercases_short_text_but_preserves_visit_note(self, mock_get_sheets):
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        self.farmer_stage1.workflow_state = 'deferred'
        self.farmer_stage1.deferred_stage = 'jbl_visit'
        self.farmer_stage1.jbl_visit_status = 'Deferred / On Hold'
        self.farmer_stage1.jbl_visit_comment = 'Customer asked to wait until Friday.'
        self.farmer_stage1.save(update_fields=[
            'workflow_state', 'deferred_stage', 'jbl_visit_status', 'jbl_visit_comment', 'updated_at',
        ])
        headers = [
            'No.', 'Customer Name', 'National ID', 'Primary Phone',
            'JBL Visit Status', 'Current Pipeline State', 'Credit Decision', 'JBL Visit Comment',
        ]
        fake_sheet = FakeMasterDataSheet(headers)
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        published_headers = fake_sheet.values[2]
        row = fake_sheet.values[4]
        self.assertEqual(row[published_headers.index('Customer Name')], 'FARMER ONE')
        self.assertEqual(row[published_headers.index('JBL Visit Status')], 'DEFERRED / ON HOLD')
        self.assertEqual(row[published_headers.index('Credit Decision')], 'NOT DONE')
        self.assertIn('Customer asked to wait until Friday.', row[published_headers.index('JBL Visit Comment')])

    @patch('core.services.jawabu_pipeline._jawabu_group_config')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_sync_appends_once_then_updates_by_immutable_uuid(self, mock_get_sheets, mock_group_config):
        """A newly committed FarmUp case must not depend on a pre-existing Sheet row."""
        from core.tests import FakeJawabuService, FakeMasterDataSheet

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'County']
        fake_sheet = FakeMasterDataSheet(headers)
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)
        mock_group_config.return_value = SimpleNamespace(
            group_id=self.config.group_id,
            workflow=self.config.workflow,
        )

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        first_row = list(fake_sheet.values[4])
        published_headers = fake_sheet.values[2]
        record_id_index = published_headers.index('Master Record ID')
        self.assertEqual(first_row[record_id_index], str(self.farmer_stage1.pk))
        self.assertEqual(first_row[published_headers.index('Customer Name')], 'FARMER ONE')
        self.assertEqual(len(fake_sheet.values), 5)

        # Mutable matching fields may change, but the same UUID must still
        # update this row rather than append a duplicate. Remove the local
        # row-pointer cache to prove the Sheet's UUID is independently usable.
        LiveSheetRecordChange.objects.all().delete()
        self.farmer_stage1.national_id = '22222222'
        self.farmer_stage1.county = 'Muranga'
        self.farmer_stage1.save(update_fields=['national_id', 'county', 'updated_at'])
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))

        self.assertEqual(len(fake_sheet.values), 5)
        updated_row = fake_sheet.values[4]
        self.assertEqual(updated_row[record_id_index], str(self.farmer_stage1.pk))
        self.assertEqual(updated_row[published_headers.index('National ID')], '22222222')
        self.assertEqual(updated_row[published_headers.index('County')], 'MURANGA')

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_shared_phone_with_distinct_ids_keeps_two_rows(self, mock_get_sheets):
        from core.tests import FakeJawabuService, FakeMasterDataSheet
        from core.services.jawabu_master import ensure_master_system_headers, header_lookup_from_headers

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone']
        sheet = FakeMasterDataSheet(headers, [
            '1', 'OTHER CUSTOMER', '99999999', self.farmer_stage1.primary_phone,
        ])
        lookup = header_lookup_from_headers(ensure_master_system_headers(sheet, 3))
        owner_col = lookup['master record id']
        sheet.update_cell(5, owner_col, str(self.farmer_stage2.pk))
        mock_get_sheets.return_value = FakeJawabuService(sheet)

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(len(sheet.values), 6)
        self.assertEqual(sheet.values[4][2], '99999999')
        self.assertEqual(sheet.values[4][owner_col - 1], str(self.farmer_stage2.pk))
        self.assertEqual(sheet.values[5][2], self.farmer_stage1.national_id)
        self.assertEqual(sheet.values[5][owner_col - 1], str(self.farmer_stage1.pk))
        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(len(sheet.values), 6)

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_rebinds_stale_owner_with_same_id_and_audits_it(self, mock_get_sheets):
        from core.tests import FakeJawabuService, FakeMasterDataSheet
        from core.services.jawabu_master import ensure_master_system_headers, header_lookup_from_headers

        old_case_id = '00d4b9ab-8e50-4bea-986b-7fb0df296e02'
        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone']
        sheet = FakeMasterDataSheet(headers, [
            '1', 'FARMER ONE', self.farmer_stage1.national_id,
            self.farmer_stage1.primary_phone,
        ])
        lookup = header_lookup_from_headers(ensure_master_system_headers(sheet, 3))
        owner_col = lookup['master record id']
        sheet.update_cell(5, owner_col, old_case_id)
        mock_get_sheets.return_value = FakeJawabuService(sheet)

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(len(sheet.values), 5)
        self.assertEqual(sheet.values[4][owner_col - 1], str(self.farmer_stage1.pk))
        self.assertTrue(LiveSheetRecordChange.objects.filter(
            record_key=str(self.farmer_stage1.pk), changed_by='portal:identity_rebind',
        ).exists())

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_does_not_overwrite_active_owner_with_same_id(self, mock_get_sheets):
        from core.tests import FakeJawabuService, FakeMasterDataSheet
        from core.services.jawabu_master import ensure_master_system_headers, header_lookup_from_headers

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone']
        sheet = FakeMasterDataSheet(headers, [
            '1', 'OTHER CUSTOMER', self.farmer_stage1.national_id,
            self.farmer_stage1.primary_phone,
        ])
        lookup = header_lookup_from_headers(ensure_master_system_headers(sheet, 3))
        owner_col = lookup['master record id']
        sheet.update_cell(5, owner_col, str(self.farmer_stage2.pk))
        mock_get_sheets.return_value = FakeJawabuService(sheet)
        failure = {}

        self.assertFalse(sync_farmer_to_master_sheet(self.farmer_stage1, failure_context=failure))
        self.assertEqual(failure['phase'], 'identity')
        self.assertEqual(sheet.values[4][owner_col - 1], str(self.farmer_stage2.pk))
        self.assertEqual(len(sheet.values), 5)

    @patch('core.services.jawabu_pipeline._jawabu_group_config')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_internal_order_sheet_sync_serializes_decimal_fields(self, mock_get_sheets, mock_group_config):
        """Financial fields must cross the Google JSON boundary as primitives."""
        from core.tests import FakeJawabuService, FakeMasterDataSheet

        workflow = {
            'type': 'jawabu',
            'internal_order_sync_enabled': True,
            'internal_order_sheet_id': 'internal-orders-sheet',
            'internal_order_sheet_name': 'Orders',
            'internal_order_header_row': 3,
            'internal_order_data_start_row': 5,
        }
        mock_group_config.return_value = SimpleNamespace(
            group_id=self.config.group_id,
            workflow=workflow,
        )
        self.farmer_stage1.deposit_paid_hbg = Decimal('60000.00')
        self.farmer_stage1.system_deposit_paid_jbl = Decimal('13500.50')
        self.farmer_stage1.village = 'Synthetic old landmark'
        self.farmer_stage1.save(update_fields=['deposit_paid_hbg', 'system_deposit_paid_jbl', 'village', 'updated_at'])

        headers = [
            'ORDER RECORD ID',
            'CUSTOMER NAME',
            'DEPOSIT / HB',
            'DEPOSIT / JBL',
            'LAST UPDATED AT',
            'VILLAGE',
            'National ID',
        ]
        fake_sheet = FakeMasterDataSheet(headers)
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        self.assertTrue(sync_farmer_to_internal_order_sheet(self.farmer_stage1))

        synced_row = fake_sheet.values[-1]
        self.assertEqual(synced_row[2], 60000)
        self.assertEqual(synced_row[3], '')
        self.assertFalse(any(isinstance(value, Decimal) for value in synced_row))
        change = LiveSheetRecordChange.objects.get(sheet_id='internal-orders-sheet')
        self.assertEqual(change.changes['DEPOSIT / HB']['after'], 60000)
        self.assertNotIn('DEPOSIT / JBL', change.changes)
        self.assertEqual(synced_row[5], 'SYNTHETIC OLD LANDMARK')
        row_count = len(fake_sheet.values)
        self.farmer_stage1.village = ''
        self.farmer_stage1.save(update_fields=['village'])
        self.assertTrue(sync_farmer_to_internal_order_sheet(self.farmer_stage1))
        self.assertEqual(len(fake_sheet.values), row_count)
        self.assertEqual(fake_sheet.values[-1][5], '')

    def test_forward_visit_requires_missing_evidence_before_drive_upload(self):
        """A missing multipart category must never leave an orphaned upload."""
        laf = synthetic_laf()

        with patch('core.services.jawabu_pipeline.append_jbl_media_uploads') as mock_upload:
            ok, error, result = complete_jbl_visit(
                self.farmer_stage1,
                categorized_files={'LAF': [laf]},
                visit_date=date(2026, 6, 28),
                officer='Officer Joe',
                visit_status='Visited, Awaiting Credit Analysis',
                latitude=-1.2921,
                longitude=36.8219,
                request_id='visit-missing-photo-001',
                expected_revision=self.farmer_stage1.workflow_revision,
            )

        self.assertFalse(ok)
        self.assertIn('JBL visit photo', error)
        self.assertFalse(result['evidence_saved'])
        self.assertEqual(result['missing_evidence'], ['CLIENT_ID', 'JBL_VISIT_PHOTO'])
        mock_upload.assert_not_called()

    @patch('core.services.jawabu_pipeline.log_jbl_visit')
    @patch('core.services.jawabu_pipeline.append_jbl_media_uploads')
    @patch('core.services.jawabu_pipeline.preflight_jbl_visit_completion')
    def test_atomic_visit_uses_the_revision_created_by_its_evidence_uploads(
        self, mock_preflight, mock_uploads, mock_log_visit,
    ):
        """A compound visit must not reject its own media-link revisions."""
        mock_preflight.return_value = (True, '', False)
        initial_revision = self.farmer_stage1.workflow_revision
        mock_uploads.return_value = (
            True,
            '',
            {
                'stored_count': 2,
                'skipped_count': 0,
                'warnings': [],
                'errors': [],
                'workflow_revision': initial_revision + 2,
            },
        )
        mock_log_visit.return_value = (True, '')
        laf = synthetic_laf()
        photo = synthetic_visit_photo()

        ok, error, result = complete_jbl_visit(
            self.farmer_stage1,
            categorized_files={'CLIENT_ID': [synthetic_laf(1, 'client-id.pdf')], 'LAF': [laf], 'JBL_VISIT_PHOTO': [photo]},
            visit_date=date(2026, 6, 28),
            officer='Officer Joe',
            visit_status='Visited, Awaiting Credit Analysis',
            latitude=-1.2921,
            longitude=36.8219,
            request_id='visit-revision-chain-001',
            expected_revision=initial_revision,
        )

        self.assertTrue(ok, error)
        self.assertTrue(result['visit_logged'])
        self.assertEqual(
            mock_log_visit.call_args.kwargs['expected_revision'],
            initial_revision + 2,
        )

    def test_jbl_media_link_keeps_a_genuine_concurrent_revision_conflict(self):
        """Stored Drive evidence must not overwrite another user's newer case edit."""
        from core.services.order_approval import hash_uploaded_file

        initial_revision = self.farmer_stage1.workflow_revision
        self.farmer_stage1.workflow_revision = initial_revision + 1
        self.farmer_stage1.save(update_fields=['workflow_revision', 'updated_at'])
        laf = synthetic_laf()
        content_hash, _size = hash_uploaded_file(laf)
        attachment = MediaAttachment.objects.create(
            group_id=self.config.group_id,
            business_key_type='case_reference',
            business_key_value=f'case-{self.farmer_stage1.pk}',
            file_type='LAF',
            original_filename='laf.pdf',
            content_hash=content_hash,
            drive_url='https://drive.example/laf',
            upload_status='success',
        )
        uploaded = SimpleNamespace(
            links=['https://drive.example/laf'], stored_count=1, skipped_count=0, warnings=[],
        )

        with (
            patch('core.services.jawabu_pipeline._jawabu_group_config', return_value=SimpleNamespace(group_id=self.config.group_id)),
            patch('core.services.order_approval.store_uploaded_files_for_order', return_value=uploaded),
        ):
            ok, error, result = append_jbl_media_links(
                self.farmer_stage1,
                uploaded_files=[laf],
                sender='Officer Joe',
                media_category='LAF',
                expected_revision=initial_revision,
            )

        self.assertFalse(ok)
        self.assertIn('This case changed while you were working', error)
        # The locked revision check now precedes local retention.
        self.assertFalse(result['evidence_saved'])
        attachment.refresh_from_db()
        self.assertIsNone(attachment.jawabu_farmer_id)

    def test_new_jbl_evidence_is_linked_to_the_case_before_visit_guard(self):
        """A stored case-reference upload must satisfy the case evidence guard."""
        from core.models import MediaAttachment
        from core.services.order_approval import hash_uploaded_file

        laf = synthetic_laf()
        content_hash, _size = hash_uploaded_file(laf)
        attachment = MediaAttachment.objects.create(
            group_id=self.config.group_id,
            business_key_type='case_reference',
            business_key_value=f'case-{self.farmer_stage1.pk}',
            file_type='LAF',
            original_filename='laf.pdf',
            content_hash=content_hash,
            drive_url='https://drive.example/laf',
            upload_status='success',
        )
        uploaded = SimpleNamespace(
            links=['https://drive.example/laf'],
            stored_count=1,
            skipped_count=0,
            warnings=[],
        )
        group_config = SimpleNamespace(group_id=self.config.group_id)

        def stored_with_case_link(**kwargs):
            # The uploader now creates a case-linked row before returning.
            attachment.jawabu_farmer = kwargs['jawabu_farmer']
            attachment.save(update_fields=['jawabu_farmer'])
            return uploaded

        with (
            patch('core.services.jawabu_pipeline._jawabu_group_config', return_value=group_config),
            patch(
                'core.services.order_approval.store_uploaded_files_for_order',
                side_effect=stored_with_case_link,
            ) as mock_store,
            patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet', return_value=True),
            patch('core.services.jawabu_pipeline.sync_farmer_to_internal_order_sheet', return_value=True),
        ):
            ok, error, result = append_jbl_media_links(
                self.farmer_stage1,
                uploaded_files=[laf],
                sender='Officer Joe',
                media_category='LAF',
            )

        self.assertTrue(ok, error)
        self.assertEqual(result['stored_count'], 1)
        self.assertEqual(mock_store.call_args.kwargs['record_type'], 'ID')
        self.assertEqual(mock_store.call_args.kwargs['record_key'], self.farmer_stage1.national_id)
        self.assertEqual(mock_store.call_args.kwargs['storage_reference_value'], self.farmer_stage1.national_id)
        self.assertEqual(mock_store.call_args.kwargs['business_key_type'], 'case_reference')
        attachment.refresh_from_db()
        self.assertEqual(attachment.jawabu_farmer_id, self.farmer_stage1.id)

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_set_credit_decision(self, mock_reserve_publication):
        """Verify credit decision update and notification trigger."""
        ok, error = set_credit_decision(
            self.farmer_stage2,
            decision='Approved',
            imab_created='Yes',
            customer_no='15121',
            sender='analyst_1',
        )
        self.assertTrue(ok)
        self.assertEqual(self.farmer_stage2.credit_decision, 'Approved')
        self.assertEqual(self.farmer_stage2.imab_created, 'Yes')
        self.assertEqual(self.farmer_stage2.customer_no, '15121')
        self.assertEqual(self.farmer_stage2.credit_decided_by, 'analyst_1')
        mock_reserve_publication.assert_called_once()

    @patch('core.services.jawabu_pipeline.sync_farmer_to_internal_order_sheet')
    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    def test_set_credit_decision_requires_imab_yes_for_terminal_decision(self, mock_sync, mock_order_sync):
        """Verify terminal credit decisions cannot proceed when IMAB creation is not complete."""
        ok, error = set_credit_decision(
            self.farmer_stage2,
            decision='Approved',
            imab_created='No',
            customer_no='15121',
            sender='analyst_1',
        )
        self.assertFalse(ok)
        self.assertIn('created in IMAB', error)
        self.farmer_stage2.refresh_from_db()
        self.assertEqual(self.farmer_stage2.credit_decision, '')
        mock_sync.assert_not_called()
        mock_order_sync.assert_not_called()

    @patch('core.services.jawabu_pipeline.sync_farmer_to_internal_order_sheet')
    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    def test_pending_credit_decision_is_display_only(self, mock_sync, mock_order_sync):
        """Pending is the initial state, not an analyst-submittable decision."""
        ok, error = set_credit_decision(
            self.farmer_stage2,
            decision='Pending',
            imab_created='Yes',
            customer_no='15121',
            sender='analyst_1',
        )
        self.assertFalse(ok)
        self.assertIn("Invalid credit decision: 'Pending'", error)
        self.farmer_stage2.refresh_from_db()
        self.assertEqual(self.farmer_stage2.credit_decision, '')
        mock_sync.assert_not_called()
        mock_order_sync.assert_not_called()

    @patch('core.services.jawabu_pipeline._notify_final_approved')
    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_set_final_decision(self, mock_reserve_publication, mock_notify):
        """Verify Head of Rural final decision update and notification trigger."""
        ok, error = set_final_decision(
            self.farmer_stage_review,
            final_decision='Approved',
            decision_comment='Called and approved',
            repayment_date='10TH',
            repayment_tenor='6 months',
            sender='head_rural',
        )
        self.assertTrue(ok)
        self.assertEqual(error, '')
        self.assertEqual(self.farmer_stage_review.final_decision, 'Approved')
        self.assertEqual(self.farmer_stage_review.final_decision_comment, 'Called and approved')
        final_event = self.farmer_stage_review.pipeline_events.get(action='final_decision_recorded')
        self.assertIn('comment', final_event.old_values)
        self.assertEqual(final_event.new_values['comment'], 'Called and approved')
        self.assertEqual(self.farmer_stage_review.repayment_date, '10TH')
        self.assertEqual(self.farmer_stage_review.repayment_tenor, '6 months')
        self.assertEqual(self.farmer_stage_review.final_decided_by, 'head_rural')
        comment = self.farmer_stage_review.case_comments.get()
        self.assertEqual(comment.role_label, 'Head of Rural')
        self.assertEqual(comment.comment, 'Called and approved')
        mock_reserve_publication.assert_called_once()
        mock_notify.assert_called_once_with(self.farmer_stage_review)

    def test_assign_order_gate_enforcement(self):
        """Verify credit approval gate block (cannot assign order to Stage 2)."""
        ok, error = assign_order(self.farmer_stage2, order_number='JBL-9999')
        self.assertFalse(ok)
        self.assertIn('not Approved', error)
        self.assertEqual(self.farmer_stage2.order_number, '')

    def test_assign_order_rejects_mixed_requisition_dates_at_service_boundary(self):
        self.farmer_stage3.requisition_date = date(2026, 7, 13)
        self.farmer_stage3.order_number = 'ORDER-SAME-DATE'
        self.farmer_stage3.save(update_fields=['requisition_date', 'order_number', 'updated_at'])
        candidate = JawabuFarmerMaster.objects.create(
            customer_name='Farmer Same Batch', national_id='55555555',
            primary_phone='254755555555', sign_date='24-June-2026',
            jbl_visit_date=date(2026, 6, 25), jbl_visit_status='Approved',
            credit_decision='Approved', imab_created='Yes', customer_no='15120',
            final_decision='Approved', status='active',
        )

        ok, error = assign_order(
            candidate, order_number='ORDER-SAME-DATE',
            requisition_date=date(2026, 7, 14),
        )

        self.assertFalse(ok)
        self.assertIn('already has requisition date', error)
        candidate.refresh_from_db()
        self.assertEqual(candidate.order_number, '')

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_credit_transition_rejects_stale_revision_after_a_successful_write(self, mock_reserve_publication):
        expected_revision = self.farmer_stage2.workflow_revision

        ok, error = set_credit_decision(
            self.farmer_stage2,
            decision='Approved',
            imab_created='Yes',
            customer_no='15121',
            sender='analyst_1',
            request_id='credit-revision-1',
            expected_revision=expected_revision,
        )

        self.assertTrue(ok, error)
        self.assertEqual(self.farmer_stage2.workflow_revision, expected_revision + 1)
        event = self.farmer_stage2.pipeline_events.get(request_id='credit-revision-1')
        self.assertEqual(event.from_state, 'credit')
        self.assertEqual(event.to_state, 'final_review')
        self.assertEqual(event.revision_before, expected_revision)
        self.assertEqual(event.revision_after, expected_revision + 1)

        with self.assertRaises(WorkflowRevisionConflict):
            set_credit_decision(
                self.farmer_stage2,
                decision='Approved',
                imab_created='Yes',
                customer_no='15121',
                sender='analyst_1',
                request_id='credit-revision-stale',
                expected_revision=expected_revision,
            )
        self.assertEqual(mock_reserve_publication.call_count, 1)

    @patch('core.services.portal_publication.reserve_farmer_publication')
    def test_final_review_can_return_a_case_to_credit_with_a_reason(self, mock_reserve_publication):
        ok, error = return_for_rework(
            self.farmer_stage_review,
            target_state='credit',
            reason='Recheck affordability against the corrected income evidence.',
            sender='head_rural',
            request_id='return-credit-1',
            expected_revision=self.farmer_stage_review.workflow_revision,
        )

        self.assertTrue(ok, error)
        self.assertEqual(self.farmer_stage_review.workflow_state, 'credit')
        self.assertEqual(self.farmer_stage_review.final_decision, '')
        event = self.farmer_stage_review.pipeline_events.get(request_id='return-credit-1')
        self.assertEqual(event.transition_code, 'jawabu.final_review.return_to_credit')
        from core.services.portal_decisions import current_return_reason
        self.assertEqual(current_return_reason(self.farmer_stage_review), event.reason)
        self.farmer_stage_review.pipeline_events.create(action='credit_decision_recorded',
            from_state='credit', to_state='final_review')
        self.assertEqual(current_return_reason(self.farmer_stage_review), '')
        self.assertEqual(event.reason, 'Recheck affordability against the corrected income evidence.')
        comment = self.farmer_stage_review.case_comments.get(request_id='return-credit-1')
        self.assertEqual(comment.stage_key, 'final_review')
        self.assertEqual(comment.comment, 'Recheck affordability against the corrected income evidence.')
        self.assertEqual(mock_reserve_publication.call_count, 1)

    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_master_sheet_projects_post_jbl_comments_in_chronological_order(self, mock_get_sheets):
        from core.tests import FakeJawabuService, FakeMasterDataSheet

        earlier = timezone.now() - timedelta(minutes=5)
        later = timezone.now()
        JawabuCaseComment.objects.create(
            farmer=self.farmer_stage1,
            stage_key='jbl_visit',
            comment='First comment.',
            actor='Officer Joe',
            role_code='JBL_OFFICER',
            role_label='JBL Officer',
            occurred_at=earlier,
        )
        JawabuCaseComment.objects.create(
            farmer=self.farmer_stage1,
            stage_key='final_review',
            comment='Second comment.',
            actor='Head Rural',
            role_code='BUSINESS_ADMIN',
            role_label='Head of Rural',
            occurred_at=later,
        )
        expected = master_comment_history(self.farmer_stage1)
        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Additional Comments']
        fake_sheet = FakeMasterDataSheet(headers, [
            '1', self.farmer_stage1.customer_name, self.farmer_stage1.national_id,
            self.farmer_stage1.primary_phone, 'Legacy Sheet-only comment',
        ])
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        self.assertTrue(sync_farmer_to_master_sheet(self.farmer_stage1))
        self.assertEqual(fake_sheet.values[4][4], expected)
        self.assertLess(expected.index('First comment.'), expected.index('Second comment.'))

    def test_rework_route_cannot_skip_credit_back_to_jbl_visit(self):
        ok, error = return_for_rework(
            self.farmer_stage_review,
            target_state='jbl_visit',
            reason='This route must not be allowed.',
            expected_revision=self.farmer_stage_review.workflow_revision,
        )

        self.assertFalse(ok)
        self.assertIn('return route is not permitted', error)


class PortalMiniAppAuthTestCase(TestCase):
    def test_portal_shell_uses_pinned_local_runtime_assets(self):
        template = Path(__file__).resolve().parent / 'templates' / 'base_shell.html'
        source = template.read_text(encoding='utf-8')
        self.assertIn('vendor-htmx-2.0.4.min.js', source)
        self.assertIn('vendor-lucide-1.44.0.min.js', source)
        self.assertIn('vendor-leaflet-1.9.4.js', source)
        self.assertIn("miniapp/runtime.js", source)
        self.assertIn("miniapp/portal_dialogs.js", source)
        self.assertNotIn('alpinejs', source)
        self.assertNotIn('unpkg.com', source)

    def test_jbl_visit_multipart_save_waits_for_an_authoritative_response(self):
        root = Path(__file__).resolve().parent / 'static' / 'miniapp'
        api_source = (root / 'portal_api.js').read_text(encoding='utf-8')
        sheet_source = (root / 'portal_farmer_sheet.js').read_text(encoding='utf-8')

        self.assertIn('if (timeoutMs <= 0', api_source)
        self.assertIn('{ timeoutMs: 0 }', sheet_source)
        self.assertIn('pendingJblVisitSubmission?.signature === submissionSignature', sheet_source)

    def test_portal_workspace_controls_are_not_rendered_while_feature_is_on_hold(self):
        template = Path(__file__).resolve().parent / 'templates' / 'portal' / 'portal.html'
        source = template.read_text(encoding='utf-8')
        script = (Path(__file__).resolve().parent / 'static' / 'miniapp' / 'portal.js').read_text(encoding='utf-8')

        self.assertNotIn('portal-workspace-dashboard', source)
        self.assertNotIn('portal-workspace-save-view-form', source)
        self.assertNotIn('Saved views', source)
        self.assertIn('const PORTAL_WORKSPACE_UI_ENABLED = false;', script)

    def test_nested_portal_workspaces_use_compact_shared_patterns(self):
        root = Path(__file__).resolve().parent
        template = (root / 'templates' / 'portal' / 'portal.html').read_text(encoding='utf-8')
        batch_template = (root / 'templates' / 'portal' / 'partials' / 'batch_card.html').read_text(encoding='utf-8')
        invoices = (root / 'static' / 'miniapp' / 'portal_invoices.js').read_text(encoding='utf-8')

        self.assertNotIn('Review only', template)
        self.assertNotIn('Customer records stay unchanged', template)
        self.assertNotIn('invoice-workspace-filters', template)
        self.assertNotIn('More filters', template)
        self.assertIn('id="invoice-filter-overlay"', template)
        self.assertIn('class="portal-queue-tools invoice-list-toolbar"', template)
        self.assertNotIn('payment-sequence-panel', template)
        self.assertIn('id="portal-payment-sequence-settings"', template)
        self.assertIn('class="payment-detail-section payment-add-section"', template)
        for label in ('HB deposit:', 'JBL deposit:', 'Invoice:', 'Discount:', 'Balance:'):
            self.assertNotIn(label, batch_template)
        self.assertNotIn('class="fc-badges invoice-card-money"', invoices)

    def test_portal_dashboard_cards_have_one_navigation_owner_and_icon_controls(self):
        template = Path(__file__).resolve().parent / 'templates' / 'portal' / 'portal.html'
        source = template.read_text(encoding='utf-8')
        card_start = source.index('id="card-jbl"')
        card_markup = source[card_start:source.index('</a>', card_start)]

        self.assertNotIn('hx-get=', card_markup)
        self.assertIn('id="dashboard-refresh" aria-label="Refresh dashboard"', source)
        self.assertIn('include "portal/partials/queue_tools.html" with queue_key="jbl"', source)
        queue_tools = (Path(__file__).resolve().parent / 'templates' / 'portal' / 'partials' / 'queue_tools.html').read_text(encoding='utf-8')
        self.assertIn('data-portal-queue-search="{{ queue_key }}"', queue_tools)
        self.assertNotIn('id="dash-scope"', source)

    def test_jbl_visit_form_uses_hybrid_numeric_date_and_native_picker(self):
        script = (Path(__file__).resolve().parent / 'static' / 'miniapp' / 'portal_farmer_sheet.js').read_text(encoding='utf-8')
        stylesheet = (Path(__file__).resolve().parent / 'static' / 'miniapp' / 'portal.css').read_text(encoding='utf-8')
        template = (Path(__file__).resolve().parent / 'templates' / 'portal' / 'portal.html').read_text(encoding='utf-8')

        self.assertIn('id="jbl-date-display"', script)
        self.assertIn('placeholder="dd-mm-yy"', script)
        self.assertIn('id="jbl-date-picker"', script)
        self.assertIn('max="${deps.escapeHtml(today)}"', script)
        self.assertIn("formData.set('visit_date', physical ? el('jbl-date')?.value || '' : '');", script)
        self.assertIn('Visit Date <span class="required-marker" aria-hidden="true">*</span>', script)
        self.assertIn('Outcome <span class="required-marker" aria-hidden="true">*</span>', script)
        self.assertNotIn('optional-marker', script)
        self.assertNotIn('Before you log this visit', script)
        self.assertIn("display.addEventListener('blur', () => commitJblDisplayDate({ showError: false }))", script)
        self.assertIn('.miniapp-field-error[hidden]', (Path(__file__).resolve().parent / 'static' / 'miniapp' / 'base.css').read_text(encoding='utf-8'))
        self.assertIn('.jbl-workflow-conflict[hidden] { display: none !important; }', stylesheet)
        self.assertIn("const isJblVisit = mode === 'jbl_visit';", script)
        self.assertIn("sheetOverlay?.classList.toggle('jbl-visit-sheet', isJblVisit)", script)
        self.assertIn("['HBG Visit Date', deps.fmtDate(farmer.hbg_visit_date || farmer.sign_date)]", script)
        self.assertIn('class="visit-status-pill"', script)
        self.assertIn('class="voice-record-visible-label"', script)
        self.assertIn('class="jbl-comment-control"', script)
        self.assertIn('class="gps-capture-summary"', script)
        self.assertIn('id="btn-gps" class="secondary"><span>Capture</span>', script)
        self.assertIn('class="jbl-section-label">Visit details', script)
        self.assertIn('class="form-section form-grid jbl-details-grid"', script)
        self.assertIn('class="jbl-comment-section"', script)
        self.assertIn('class="jbl-support-card"', script)
        self.assertIn('class="jbl-media-grid"', script)
        self.assertIn('<div class="media-upload-control">${mediaFields}</div>', script)
        self.assertIn('<span class="sr-only">Open camera</span>', script)
        self.assertIn('<span class="sr-only">Choose files</span>', script)
        self.assertIn('class="voice-language-button active"', script)
        self.assertNotIn('VOICE_LANGUAGE_ORDER.map(mode =>', script)
        self.assertIn("VOICE_LANGUAGE_ORDER[(VOICE_LANGUAGE_ORDER.indexOf(current) + 1) % VOICE_LANGUAGE_ORDER.length]", script)
        self.assertIn('No preview', script)
        self.assertIn("feltShutter = window.MiniAppUtils.impactWithFallback('medium', 35)", script)
        self.assertIn('if (!feltShutter) playJblShutterClick()', script)
        self.assertIn('object-fit:cover; object-position:center;', stylesheet)
        self.assertNotIn("window.MiniAppUtils?.haptic?.('success')", script)
        self.assertIn('id="media-viewer-close" class="sheet-close-button" aria-label="Close client media"><i data-lucide="x"', template)
        self.assertIn("headerStatus.textContent = message || 'Autosave on'", script)
        self.assertIn('id="sheet-navigation" class="sheet-navigation" hidden', template)
        self.assertIn('id="sheet-back" class="sheet-back-button"', template)
        self.assertIn('id="sheet-header-state" class="sheet-header-state"', template)
        self.assertIn('id="sheet-avatar" class="sheet-avatar"', template)
        self.assertIn('<div class="sheet-quick-actions">', template)
        self.assertIn('id="case360-toggle" class="btn btn-secondary case360-toggle"><i data-lucide="history"', template)
        self.assertIn('.jbl-visit-sheet .form-section.form-grid', stylesheet)
        self.assertIn('.jbl-visit-sheet .sheet-footer', stylesheet)
        self.assertIn('.sheet-overlay.jbl-visit-sheet { align-items:center; justify-content:center;', stylesheet)
        self.assertIn('.jbl-visit-sheet .form-section.form-grid.jbl-details-grid', stylesheet)
        self.assertIn('.jbl-visit-sheet .jbl-document-slots { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr));', stylesheet)
        self.assertIn('.jbl-visit-sheet .gps-capture-summary .gps-captured', stylesheet)
        self.assertIn('.jbl-visit-sheet [data-jbl-field].invalid { outline:0;', stylesheet)

    def test_portal_operational_screens_share_compact_chrome_without_changing_workflow_modes(self):
        root = Path(__file__).resolve().parent
        template = (root / 'templates' / 'portal' / 'portal.html').read_text(encoding='utf-8')
        script = (root / 'static' / 'miniapp' / 'portal_farmer_sheet.js').read_text(encoding='utf-8')
        utils = (root / 'static' / 'miniapp' / 'utils.js').read_text(encoding='utf-8')
        stylesheet = (root / 'static' / 'miniapp' / 'portal.css').read_text(encoding='utf-8')

        for queue in ('jbl', 'my_visits', 'credit', 'final', 'requisition', 'deferred', 'all', 'batches'):
            self.assertIn(f'data-queue-refresh="{queue}"', template)
        self.assertIn('class="search-bar portal-search-control"', template)
        self.assertIn("['jbl_visit', 'credit', 'final_review', 'deferred'].includes(mode)", script)
        self.assertIn("sheetOverlay?.classList.toggle('final-review-sheet', mode === 'final_review')", script)
        self.assertIn("const backLabels = { jbl_visit: 'Visits', credit: 'Credit', final_review: 'Reviews', deferred: 'Deferred' }", script)
        self.assertIn('.operational-detail-sheet:not(.jbl-visit-sheet) .sheet-navigation', stylesheet)
        self.assertIn('.final-review-sheet .final-comment-row textarea', stylesheet)
        self.assertIn('.credit-analysis-sheet .credit-jbl-comment p { font-style:normal; }', stylesheet)
        self.assertIn('.credit-analysis-sheet .credit-analysis-form {', stylesheet)
        self.assertIn('.credit-analysis-sheet .credit-gps-summary #sheet-map {', stylesheet)
        self.assertIn('.operational-gps-summary #sheet-map {', stylesheet)
        self.assertNotIn('if (isCreditSummary) return;', script)
        self.assertIn('<span class="sr-only">Call customer</span>', script)
        self.assertNotIn('<span>Call</span>', script)
        self.assertIn('function impactWithFallback(kind, durationMs)', utils)
        self.assertIn("window.navigator?.vibrate === 'function'", utils)

    def grant_portal_access(self, role='JBL_OFFICER', branches=None, telegram_id='12345'):
        user = get_user_model().objects.create_user(
            username=f'portal-{role.lower()}-{telegram_id}', first_name='Portal', last_name='User', is_active=True,
        )
        user.set_unusable_password()
        user.save(update_fields=['password'])
        UserProfile.objects.create(user=user, telegram_id=telegram_id)
        AccessGrant.objects.create(
            user=user, workflow='jawabu_portal', role=role,
            branch=(branches or [''])[0],
        )
        return user

    def grant_portal_it_access(self, user, branches=None):
        """Add the paused-workspace support role without replacing live work roles."""
        return AccessGrant.objects.create(
            user=user,
            workflow='jawabu_portal',
            role='IT',
            branch=(branches or [''])[0],
        )

    def _signed_init_data(self, token='test-token', telegram_id='12345'):
        import hashlib
        import hmac
        import time
        from urllib.parse import urlencode

        payload = {
            'auth_date': str(int(time.time())),
            'query_id': 'portal-test-query',
            'user': json.dumps({'id': int(telegram_id), 'first_name': 'Portal', 'last_name': 'User'}, separators=(',', ':')),
        }
        data_check_string = "\n".join(
            f"{key}={value}" for key, value in sorted(payload.items())
        )
        secret_key = hmac.new(b'WebAppData', token.encode('utf-8'), hashlib.sha256).digest()
        payload['hash'] = hmac.new(
            secret_key,
            data_check_string.encode('utf-8'),
            hashlib.sha256,
        ).hexdigest()
        return urlencode(payload)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_api_rejects_missing_telegram_init_data(self):
        response = self.client.get(reverse('portal_dashboard'))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()['ok'])
        self.assertEqual(response.json()['code'], 'authentication_required')

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_api_accepts_valid_telegram_init_data(self):
        self.grant_portal_access(role='BUSINESS_ADMIN')
        response = self.client.get(
            reverse('portal_dashboard'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
            HTTP_X_REQUEST_ID='portal-test-request-001',
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertEqual(response['X-Request-ID'], 'portal-test-request-001')
        self.assertEqual(response.json()['request_id'], 'portal-test-request-001')

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_core_reads_include_actor_and_freshness_contracts(self):
        self.grant_portal_access(role='IT')
        headers = {'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data()}

        meta = self.client.get(reverse('portal_meta'), **headers)
        self.assertEqual(meta.status_code, 200)
        self.assertEqual(meta.json()['actor']['name'], 'Portal User')
        self.assertIn('IT', meta.json()['actor']['roles'])

        for route_name in ('portal_dashboard', 'portal_jbl_queue'):
            response = self.client.get(reverse(route_name), **headers)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()['calculated_at'])

        fragment = self.client.get(
            reverse('portal_queue_fragment', kwargs={'queue_key': 'jbl'}),
            **headers,
        )
        self.assertEqual(fragment.status_code, 200)
        self.assertContains(fragment, 'data-calculated-at=')

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_jbl_visit_recovery_draft_is_staff_scoped_and_field_only(self):
        from core.models import WorkflowRoleCapability
        from core.services.workflow_capabilities import default_enabled_capability_keys
        for key in default_enabled_capability_keys('jawabu_portal', 'JBL_OFFICER'):
            WorkflowRoleCapability.objects.get_or_create(
                workflow='jawabu_portal', role='JBL_OFFICER', capability_key=key, defaults={'effect': 'allow'})

        user = self.grant_portal_access(role='JBL_OFFICER', branches=['Ruiru'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Draft recovery farmer', national_id='49999111',
            primary_phone='254799991111', branch='Ruiru', status='active',
        )
        url = reverse('portal_jbl_visit_draft', kwargs={'farmer_id': farmer.id})
        headers = {
            'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data(),
            'HTTP_X_REQUEST_ID': 'jbl-visit-draft-save-001',
        }
        payload = {
            'payload': {
                'saved_at': 1_754_000_000_000,
                'workflow_revision': 7,
                'values': {
                    'jbl-date': '2026-08-03',
                    'jbl-visit-occurred': 'true', 'jbl-next-visit-date': '',
                    'jbl-repayment-day': '12', 'jbl-repayment-tenor': '18',
                    'jbl-no-instalment': 'false', 'jbl-instalment': '3600', 'jbl-package': 'silver', 'jbl-package-version': '7',
                    'jbl-status': 'JBL Visit Completed',
                    'jbl-reason-code': '',
                    'jbl-officer': 'Portal User',
                    'jbl-county': 'Kiambu',
                    'jbl-sub-county': 'Ruiru',
                    'jbl-village': 'Kahawa',
                    'jbl-comment': 'Draft note',
                    'jbl-lat': '-1.2',
                    'jbl-lng': '36.8',
                    'jbl-location-unavailable': '',
                },
            },
        }

        saved = self.client.post(url, data=json.dumps(payload), content_type='application/json', **headers)

        self.assertEqual(saved.status_code, 200)
        restored = self.client.get(url, HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data())
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()['draft']['payload']['values'], payload['payload']['values'])
        self.assertEqual(restored.json()['draft']['payload']['saved_at'], 1_754_000_000_000)
        self.assertEqual(restored.json()['draft']['payload']['workflow_revision'], 7)
        self.assertEqual(restored.json()['draft']['revision'], 1)
        self.assertEqual(user.miniapp_drafts.filter(workflow='portal_jbl_visit').count(), 1)

        meta = self.client.get(
            reverse('portal_meta'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        ).json()
        self.assertEqual(
            set(meta['jbl_visit_draft_fields']),
            set(payload['payload']['values']),
        )

        rejected_attachment = self.client.post(
            url,
            data=json.dumps({'payload': {'values': {'files': 'data:application/pdf;base64,not-a-file'}}}),
            content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
            HTTP_X_REQUEST_ID='jbl-visit-draft-attachment-001',
        )
        self.assertEqual(rejected_attachment.status_code, 400)
        self.assertEqual(
            self.client.get(url, HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data()).json()['draft']['payload']['values']['jbl-comment'],
            'Draft note',
        )

        cleared = self.client.delete(
            url,
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
            HTTP_X_REQUEST_ID='jbl-visit-draft-delete-001',
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(self.client.get(url, HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data()).json()['draft'])

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_jbl_visit_recovery_draft_requires_the_visit_write_capability(self):
        self.grant_portal_access(role='CREDIT_ANALYST', branches=['Ruiru'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Draft access farmer', national_id='49999112',
            primary_phone='254799991112', branch='Ruiru', status='active',
        )

        response = self.client.get(
            reverse('portal_jbl_visit_draft', kwargs={'farmer_id': farmer.id}),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['ok'], False)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_credit_recovery_draft_is_field_only_and_staff_owned(self):
        user = self.grant_portal_access(role='CREDIT_ANALYST', branches=['Ruiru'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Credit draft farmer', national_id='49999113',
            primary_phone='254799991113', branch='Ruiru', status='active',
            sign_date='01-August-2026', jbl_visit_date=date(2026, 8, 2),
            jbl_visit_status='Approved',
        )
        url = reverse('portal_credit_decision_draft', kwargs={'farmer_id': farmer.id})
        headers = {'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data(), 'HTTP_X_REQUEST_ID': 'credit-draft-1'}

        saved = self.client.post(url, data=json.dumps({'payload': {
            'saved_at': 1_754_000_000_001,
            'values': {
                'credit-decision': 'Rejected', 'credit-reason-code': 'affordability',
                'credit-decision-comment': '', 'credit-imab': 'Pending', 'credit-customer-no': '',
            },
        }}), content_type='application/json', **headers)

        self.assertEqual(saved.status_code, 200)
        restored = self.client.get(url, HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data())
        self.assertEqual(restored.json()['draft']['payload']['values']['credit-imab'], 'Pending')
        self.assertEqual(restored.json()['draft']['payload']['values']['credit-reason-code'], 'affordability')
        self.assertEqual(user.miniapp_drafts.filter(workflow='portal_credit_decision').count(), 1)
        rejected = self.client.post(url, data=json.dumps({'payload': {
            'values': {'credit-decision': 'Approved', 'files': 'data:application/pdf;base64,no'},
        }}), content_type='application/json', **headers)
        self.assertEqual(rejected.status_code, 400)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_final_review_recovery_draft_uses_final_approval_authority(self):
        user = self.grant_portal_access(role='BUSINESS_ADMIN', branches=['Ruiru'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Final draft farmer', national_id='49999114',
            primary_phone='254799991114', branch='Ruiru', status='active',
            sign_date='01-August-2026', jbl_visit_date=date(2026, 8, 2),
            jbl_visit_status='Approved', credit_decision='Approved',
            imab_created='Yes', customer_no='15124',
        )
        url = reverse('portal_final_review_draft', kwargs={'farmer_id': farmer.id})

        saved = self.client.post(url, data=json.dumps({'payload': {
            'saved_at': 1_754_000_000_002,
            'values': {
                'final-decision': 'Deferred / On Hold', 'final-reason-code': 'affordability',
                'final-repayment-date': '10TH',
                'final-repayment-tenor': '6 months', 'final-comment': 'Customer confirmed terms.',
            },
        }}), content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(), HTTP_X_REQUEST_ID='final-draft-1')

        self.assertEqual(saved.status_code, 200)
        self.assertEqual(user.miniapp_drafts.filter(workflow='portal_final_review').count(), 1)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_api_generates_request_id_when_client_does_not_supply_one(self):
        self.grant_portal_access(role='BUSINESS_ADMIN')
        response = self.client.get(
            reverse('portal_dashboard'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response['X-Request-ID'])
        self.assertEqual(response['X-Request-ID'], response.json()['request_id'])

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=False, SECURE_SSL_REDIRECT=False)
    def test_portal_health_reports_template_and_storage_state(self):
        response = self.client.get(reverse('portal_health'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertIn(data['status'], {'live', 'maintenance', 'degraded', 'down'})
        self.assertIn('requisition_template', data['checks'])
        self.assertIn('payment_template', data['checks'])
        self.assertIn('due_order_retries', data)
        self.assertIn('due_payment_retries', data)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=False, SECURE_SSL_REDIRECT=False)
    def test_portal_health_counts_due_failed_artifacts(self):
        from django.utils import timezone
        RequisitionBatch.objects.create(
            order_number='HEALTH-RETRY-1',
            drive_upload_error='Drive upload failed; retry required.',
            drive_next_retry_at=timezone.now(),
        )
        PaymentDocument.objects.create(
            order_number='HEALTH-ORDER-1', payment_number='1', status='failed',
            error='Drive upload failed; retry required.',
            drive_next_retry_at=timezone.now(),
        )

        response = self.client.get(reverse('portal_health'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreaterEqual(data['failed_order_syncs'], 1)
        self.assertGreaterEqual(data['failed_payment_syncs'], 1)
        self.assertGreaterEqual(data['due_order_retries'], 1)
        self.assertGreaterEqual(data['due_payment_retries'], 1)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=False, SECURE_SSL_REDIRECT=False)
    def test_maintenance_mode_blocks_new_portal_writes_but_keeps_reads_available(self):
        from core.services.portal_maintenance import maintenance_write_blocked, set_maintenance_state

        state = set_maintenance_state(
            actor=None,
            mode='maintenance',
            reason='Template maintenance',
            request_id='maintenance-test-001',
        )
        self.assertEqual(state.mode, 'maintenance')
        self.assertTrue(maintenance_write_blocked()[0])
        self.assertEqual(self.client.get(reverse('portal_dashboard')).status_code, 200)
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Maintenance Test Farmer', national_id='77773333',
            primary_phone='254777733333', sign_date='01-July-2026', status='active',
        )
        response = self.client.post(
            reverse('portal_log_jbl_visit', args=[farmer.id]),
            json.dumps({}),
            content_type='application/json',
            HTTP_X_REQUEST_ID='maintenance-write-001',
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['code'], 'portal_read_only_maintenance')
        set_maintenance_state(actor=None, mode='live', reason='', request_id='maintenance-test-002')
        self.assertFalse(maintenance_write_blocked()[0])

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_api_rejects_valid_but_unregistered_telegram_user(self):
        response = self.client.get(
            reverse('portal_dashboard'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'permission_denied')

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_navigation_omits_links_disallowed_for_role(self):
        self.grant_portal_access()
        response = self.client.get(
            reverse('portal_navigation'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Visit Queue')
        self.assertNotContains(response, 'Credit')
        self.assertNotContains(response, 'Invoices')

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_settings_persist_only_permitted_workspace_defaults(self):
        self.grant_portal_access(role='BUSINESS_ADMIN', branches=['EMBU'])
        headers = {'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data()}

        settings_response = self.client.get(reverse('portal_settings'), **headers)

        self.assertEqual(settings_response.status_code, 200)
        settings_data = settings_response.json()['data']
        self.assertFalse(settings_data['operations_settings'])
        self.assertFalse(settings_data['operations']['health'])
        self.assertNotIn('delegation', settings_data['operations'])
        self.assertFalse(settings_data['operations']['payment_sequence'])
        self.assertEqual(settings_data['branches'], ['Embu'])
        # Head of Rural sees the final-review queue, not the JBL officer's
        # visit queue.  Settings must only offer queues the current role can
        # actually open.
        self.assertIn('final', {item['key'] for item in settings_data['queues']})
        self.assertNotIn('jbl', {item['key'] for item in settings_data['queues']})
        self.assertEqual(settings_data['account']['workflow'], 'jawabu_portal')
        self.assertEqual(settings_data['account']['roles'][0]['key'], 'BUSINESS_ADMIN')
        self.assertEqual(settings_data['account']['branches'], ['EMBU'])

        response = self.client.post(
            reverse('portal_settings'),
            data=json.dumps({'preferences': {
                'default_screen': 'dashboard',
                'default_filters': {'queue': 'final', 'branch': 'EMBU', 'status': 'decision'},
                'compact_cards': True,
                'alert_mode': 'quiet',
            }}),
            content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
            HTTP_X_REQUEST_ID='portal-settings-test-001',
        )

        self.assertEqual(response.status_code, 200)
        personal = response.json()['data']
        self.assertEqual(personal['default_filters']['queue'], 'final')
        self.assertEqual(personal['default_filters']['branch'], 'Embu')
        self.assertNotIn('status', personal['default_filters'])
        self.assertTrue(personal['compact_cards'])

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_payment_number_settings_are_available_only_to_it_and_operations(self):
        GroupSheetConfiguration.objects.create(
            group_id='payment-settings-group', sheet_id='payment-settings-sheet',
            sheet_name='Master Data', enabled=True, workflow={'type': 'jawabu'},
        )
        for telegram_id, role, allowed in (
            ('123451', 'OPERATIONS_ADMIN', True),
            ('123452', 'IT', True),
            ('123453', 'HB_STAFF', False),
            ('123454', 'BUSINESS_ADMIN', False),
        ):
            with self.subTest(role=role):
                self.grant_portal_access(role=role, telegram_id=telegram_id)
                headers = {'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data(telegram_id=telegram_id)}
                settings_response = self.client.get(reverse('portal_settings'), **headers)
                self.assertEqual(settings_response.status_code, 200)
                settings_data = settings_response.json()['data']
                self.assertEqual(settings_data['operations_settings'], allowed)
                self.assertEqual(settings_data['operations']['payment_sequence'], allowed)
                health_response = self.client.get(reverse('portal_health'), **headers)
                self.assertEqual(health_response.status_code, 200 if allowed else 403)
                sequence_response = self.client.get(reverse('portal_payment_sequence'), **headers)
                self.assertEqual(sequence_response.status_code, 200 if allowed else 403)
                edit_response = self.client.patch(
                    reverse('portal_payment_sequence'),
                    data=json.dumps({
                        'next_number': 20 if role == 'OPERATIONS_ADMIN' else 21,
                        'reason': 'Align the test payment register.',
                        'revision': sequence_response.json().get('revision', 0),
                    }),
                    content_type='application/json',
                    HTTP_X_REQUEST_ID=f'payment-sequence-{telegram_id}',
                    **headers,
                )
                self.assertEqual(edit_response.status_code, 200 if allowed else 403)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_workspace_saved_views_are_private_validated_and_safe_after_access_drift(self):
        user = self.grant_portal_access(role='BUSINESS_ADMIN', branches=['EMBU'])
        self.grant_portal_it_access(user, branches=['EMBU'])
        headers = {'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data()}
        payload = {
            'name': 'Embu final review queue',
            'screen': 'final',
            'queue': 'final',
            'filters': {'branch': 'EMBU'},
            'ordering': 'newest',
        }
        create = self.client.post(
            reverse('portal_workspace_views'), data=json.dumps(payload),
            content_type='application/json', **headers,
        )
        self.assertEqual(create.status_code, 201)
        saved_view = create.json()['data']
        self.assertTrue(saved_view['available'])
        self.assertEqual(saved_view['filters']['branch'], 'Embu')

        invalid = self.client.post(
            reverse('portal_workspace_views'),
            data=json.dumps({**payload, 'name': 'Outside scope', 'filters': {'branch': 'Nakuru'}}),
            content_type='application/json', **headers,
        )
        self.assertEqual(invalid.status_code, 400)

        startup = self.client.post(
            reverse('portal_workspace_view_startup', args=[saved_view['id']]),
            data='{}', content_type='application/json', **headers,
        )
        self.assertEqual(startup.status_code, 200)
        workspace = self.client.get(reverse('portal_workspace'), {'summary': '1'}, **headers)
        self.assertEqual(workspace.status_code, 200)
        self.assertEqual(workspace.json()['data']['startup_view']['id'], saved_view['id'])
        self.assertEqual(workspace.json()['data']['summary']['default_view_label'], 'Embu final review queue')
        self.assertTrue(ComplianceAuditEvent.objects.filter(
            workflow='portal', action='portal.workspace.view.created', actor_id=user.pk,
        ).exists())

        AccessGrant.objects.filter(
            user=user, workflow='jawabu_portal', role='BUSINESS_ADMIN',
        ).update(role='CREDIT_ANALYST')
        # IT still authorizes final review; changing the adjacent business grant
        # alone must not revoke the view. Remove final from the current options
        # to exercise actual saved-view availability drift independently.
        from core.api.portal_views import _portal_workspace_options
        options_without_final = _portal_workspace_options
        def drifted_options(request, actor):
            options = options_without_final(request, actor)
            options['screens'] = [value for value in options['screens'] if value != 'final']
            options['queues'] = [value for value in options['queues'] if value != 'final']
            return options
        with patch('core.api.portal_views._portal_workspace_options', side_effect=drifted_options):
            drifted = self.client.get(reverse('portal_workspace'), **headers)
        self.assertEqual(drifted.status_code, 200)
        data = drifted.json()['data']
        self.assertIsNone(data['startup_view'])
        self.assertFalse(data['views'][0]['available'])
        self.assertIn('available to your current access', data['views'][0]['unavailable_reason'])

        repair = self.client.patch(
            reverse('portal_workspace_view_detail', args=[saved_view['id']]),
            data=json.dumps({
                'name': 'Embu credit queue',
                'screen': 'credit',
                'queue': 'credit',
                'filters': {'branch': 'Embu'},
                'ordering': 'queue_default',
            }),
            content_type='application/json', **headers,
        )
        self.assertEqual(repair.status_code, 200)
        self.assertTrue(repair.json()['data']['available'])
        repaired_workspace = self.client.get(reverse('portal_workspace'), **headers).json()['data']
        self.assertEqual(repaired_workspace['startup_view']['name'], 'Embu credit queue')
        self.assertTrue(ComplianceAuditEvent.objects.filter(
            workflow='portal', action='portal.workspace.view.updated', actor_id=user.pk,
        ).exists())

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_workspace_case_open_is_idempotent_and_pins_hide_when_scope_changes(self):
        user = self.grant_portal_access(branches=['EMBU'])
        self.grant_portal_it_access(user, branches=['EMBU'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Workspace farmer', national_id='10000234',
            primary_phone='254700000234', branch='Embu', status='active',
        )
        headers = {
            'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data(),
            'HTTP_X_PORTAL_WORKSPACE_OPEN_KEY': 'open-workspace-farmer-001',
        }
        detail_url = reverse('portal_farmer_detail', args=[farmer.pk])
        first = self.client.get(detail_url, **headers)
        second = self.client.get(detail_url, **headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(PortalCaseWorkspace.objects.filter(user=user, farmer=farmer).count(), 1)

        pin = self.client.post(
            reverse('portal_workspace_case_pin', args=[farmer.pk]), data='{}',
            content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )
        self.assertEqual(pin.status_code, 200)
        pin_repeat = self.client.post(
            reverse('portal_workspace_case_pin', args=[farmer.pk]), data='{}',
            content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )
        self.assertEqual(pin_repeat.status_code, 200)
        self.assertEqual(PortalCaseWorkspace.objects.filter(user=user, farmer=farmer, pinned=True).count(), 1)

        farmer.branch = 'Nakuru'
        farmer.save(update_fields=['branch', 'updated_at'])
        workspace = self.client.get(reverse('portal_workspace'), HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data())
        self.assertEqual(workspace.status_code, 200)
        self.assertEqual(workspace.json()['data']['pinned'], [])
        item = PortalCaseWorkspace.objects.get(user=user, farmer=farmer)
        self.assertIsNotNone(item.unavailable_since)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_workspace_is_denied_and_does_not_track_case_opens_without_it_role(self):
        user = self.grant_portal_access(branches=['EMBU'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Non IT workspace farmer', national_id='10000236',
            primary_phone='254700000236', branch='Embu', status='active',
        )
        headers = {
            'HTTP_X_TELEGRAM_INIT_DATA': self._signed_init_data(),
            'HTTP_X_PORTAL_WORKSPACE_OPEN_KEY': 'non-it-open-key-001',
        }

        workspace = self.client.get(reverse('portal_workspace'), **headers)
        self.assertEqual(workspace.status_code, 403)
        self.assertEqual(workspace.json()['code'], 'permission_denied')

        detail = self.client.get(reverse('portal_farmer_detail', args=[farmer.pk]), **headers)
        self.assertEqual(detail.status_code, 200)
        self.assertFalse(PortalCaseWorkspace.objects.filter(user=user, farmer=farmer).exists())

        pin = self.client.post(
            reverse('portal_workspace_case_pin', args=[farmer.pk]), data='{}',
            content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )
        self.assertEqual(pin.status_code, 403)

    def test_portal_workspace_retention_releases_only_private_metadata(self):
        from core.services.portal_workspace import purge_expired_workspace_metadata

        user = self.grant_portal_access(branches=['EMBU'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Retention farmer', national_id='10000235',
            primary_phone='254700000235', branch='Embu', status='active',
        )
        now = timezone.now()
        item = PortalCaseWorkspace.objects.create(
            user=user, farmer=farmer, pinned=True, pinned_at=now - timedelta(days=40),
            unavailable_since=now - timedelta(days=31), last_opened_at=now - timedelta(days=1),
        )
        preview = purge_expired_workspace_metadata(now=now, apply=False)
        self.assertEqual(preview['stale_pins_released'], 1)
        self.assertEqual(preview['expired_workspace_rows_deleted'], 0)

        applied = purge_expired_workspace_metadata(now=now, apply=True)
        self.assertEqual(applied['stale_pins_released'], 1)
        item.refresh_from_db()
        self.assertFalse(item.pinned)
        self.assertIsNone(item.unavailable_since)
        farmer.refresh_from_db()
        self.assertEqual(farmer.customer_name, 'Retention farmer')

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_delegation_api_is_business_admin_only_and_audited(self):
        self.grant_portal_access(role='BUSINESS_ADMIN', branches=['EMBU'])
        delegate = get_user_model().objects.create_user(username='portal-cover', is_active=True)
        AccessGrant.objects.create(
            user=delegate, workflow='jawabu_portal', role='JBL_OFFICER', branch='EMBU',
        )
        payload = {
            'delegate_id': str(delegate.pk),
            'gate': 'credit',
            'branch': 'EMBU',
            'expires_at': (timezone.now() + timedelta(days=1)).isoformat(),
            'reason': 'Annual leave cover.',
        }
        response = self.client.post(
            reverse('portal_approval_delegations'), data=json.dumps(payload), content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(), HTTP_X_REQUEST_ID='portal-delegation-test-001',
        )

        self.assertEqual(response.status_code, 201)
        delegation = response.json()['data']
        self.assertTrue(delegation['active'])
        self.assertEqual(delegation['branch'], 'Embu')
        self.assertEqual(delegation['delegate'], 'portal-cover')

        revoke = self.client.post(
            reverse('portal_approval_delegation_revoke', args=[delegation['id']]),
            data=json.dumps({'reason': 'Primary approver returned.'}), content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(), HTTP_X_REQUEST_ID='portal-delegation-test-002',
        )
        self.assertEqual(revoke.status_code, 200)
        self.assertFalse(revoke.json()['data']['active'])

        AccessGrant.objects.filter(user__staff_profile__telegram_id='12345').update(role='JBL_OFFICER')
        denied = self.client.get(
            reverse('portal_approval_delegations'), HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )
        self.assertEqual(denied.status_code, 403)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_matrix_change_hides_a_portal_module_and_blocks_its_endpoint(self):
        self.grant_portal_access()
        WorkflowRoleCapability.objects.filter(
            workflow='jawabu_portal', role='JBL_OFFICER', capability_key='portal.jbl_queue.view',
        ).update(enabled=False, effect='deny')

        navigation = self.client.get(
            reverse('portal_navigation'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )
        queue = self.client.get(
            reverse('portal_jbl_queue'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )

        self.assertEqual(navigation.status_code, 200)
        self.assertNotContains(navigation, 'Visit Queue')
        self.assertEqual(queue.status_code, 403)

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_portal_reads_are_limited_to_staff_branch_scope(self):
        self.grant_portal_access(branches=['Ruiru'])
        allowed = JawabuFarmerMaster.objects.create(
            customer_name='Ruiru client', national_id='12345678',
            primary_phone='254700000001', branch='Ruiru', status='active',
        )
        JawabuFarmerMaster.objects.create(
            customer_name='Kiambu client', national_id='12345679',
            primary_phone='254700000002', branch='Kiambu', status='active',
        )

        response = self.client.get(
            reverse('portal_all_cases'),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )

        self.assertEqual(response.status_code, 200)
        returned_ids = {item['id'] for item in response.json()['farmers']}
        self.assertEqual(returned_ids, {str(allowed.id)})

    @override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, TELEGRAM_BOT_TOKEN='test-token', SECURE_SSL_REDIRECT=False)
    def test_requisition_download_requires_branch_scope(self):
        self.grant_portal_access(branches=['Ruiru'])
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Kiambu client', national_id='12345680',
            primary_phone='254700000003', branch='Kiambu', order_number='OUTSIDE-1',
            status='active',
        )
        RequisitionBatch.objects.create(
            order_number='OUTSIDE-1', file_content=b'xlsx-bytes',
            farmer_ids=[str(farmer.id)], farmer_count=1,
        )

        response = self.client.get(
            reverse('portal_requisition_batch_download', args=['OUTSIDE-1']),
            HTTP_X_TELEGRAM_INIT_DATA=self._signed_init_data(),
        )

        self.assertEqual(response.status_code, 403)

    def test_current_pipeline_state_labels_cover_halts_and_finance_lifecycle(self):
        # This auth-suite test owns its fixtures instead of relying on the
        # unrelated service-suite ``setUp`` method.
        self.farmer_stage1 = JawabuFarmerMaster.objects.create(
            customer_name='State One', national_id='55555111', primary_phone='254755555111',
            sign_date='24-June-2026', status='active',
        )
        self.farmer_stage2 = JawabuFarmerMaster.objects.create(
            customer_name='State Two', national_id='55555222', primary_phone='254755555222',
            sign_date='24-June-2026', jbl_visit_date=date(2026, 6, 25),
            jbl_visit_status='Visited, Awaiting Credit Analysis', status='active',
        )
        self.farmer_stage_review = JawabuFarmerMaster.objects.create(
            customer_name='State Review', national_id='55555333', primary_phone='254755555333',
            sign_date='24-June-2026', jbl_visit_date=date(2026, 6, 25),
            jbl_visit_status='Approved', credit_decision='Approved', imab_created='Yes',
            customer_no='15118', status='active',
        )
        self.farmer_stage3 = JawabuFarmerMaster.objects.create(
            customer_name='State Three', national_id='55555444', primary_phone='254755555444',
            sign_date='24-June-2026', jbl_visit_date=date(2026, 6, 25),
            jbl_visit_status='Approved', credit_decision='Approved', imab_created='Yes',
            customer_no='15119', final_decision='Approved', status='active',
        )
        self.farmer_stage4 = JawabuFarmerMaster.objects.create(
            customer_name='State Four', national_id='55555555', primary_phone='254755555555',
            sign_date='24-June-2026', jbl_visit_date=date(2026, 6, 25),
            jbl_visit_status='Approved', credit_decision='Approved', imab_created='Yes',
            customer_no='15120', final_decision='Approved', order_number='JBL-2026-004',
            requisition_date=date(2026, 6, 26), status='active',
        )

        self.assertEqual(current_pipeline_state_label(self.farmer_stage1), 'Awaiting JBL Visit')
        self.assertEqual(current_pipeline_state_label(self.farmer_stage2), 'Awaiting Credit Analysis')
        self.assertEqual(current_pipeline_state_label(self.farmer_stage_review), 'Awaiting Head of Rural Review')
        self.assertEqual(current_pipeline_state_label(self.farmer_stage3), 'Ready for Order')
        self.assertEqual(current_pipeline_state_label(self.farmer_stage4), 'Awaiting signed order')

        self.farmer_stage1.jbl_visit_status = 'Rescheduled'
        self.farmer_stage1.save(update_fields=['jbl_visit_status'])
        self.assertEqual(current_pipeline_state_label(self.farmer_stage1), 'JBL Visit Rescheduled')

        paused = JawabuFarmerMaster.objects.create(
            customer_name='Paused case', national_id='55555555', primary_phone='254755555555',
            workflow_state='deferred', deferred_stage='credit',
            deferred_until=timezone.localdate() + timedelta(days=1), status='active',
        )
        self.assertEqual(current_pipeline_state_label(paused), 'Deferred — Credit')
        paused.deferred_until = timezone.localdate()
        paused.save(update_fields=['deferred_until'])
        self.assertEqual(current_pipeline_state_label(paused), 'Reappraisal Required')

        batch = InvoiceUploadBatch.objects.create(order_number=self.farmer_stage4.order_number, status='matched')
        ParsedInvoice.objects.create(
            batch=batch, status='matched', matched_farmer=self.farmer_stage4,
            invoice_no='STATE-INV-1', balance_due=Decimal('5000.00'),
        )
        self.assertEqual(current_pipeline_state_label(self.farmer_stage4), 'Awaiting signed order')
        JawabuPipelineEvent.objects.create(farmer=self.farmer_stage4, action='payment_finalized', stage_key='payment')
        self.assertEqual(current_pipeline_state_label(self.farmer_stage4), 'Awaiting signed order')

@override_settings(PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=False, SECURE_SSL_REDIRECT=False)
class JblPipelineApiTestCase(TestCase):
    """Test suite for the portal Mini App API endpoints."""

    def setUp(self):
        # These unit tests mock PdfReader pages. Exercise the parsing body in
        # process; worker timeout/isolation is tested separately with real PDFs.
        from core.services.invoice_parser import _parse_invoice_pdf_bytes
        parser_boundary = patch('core.services.invoice_parser.parse_invoice_pdf_bytes', side_effect=_parse_invoice_pdf_bytes)
        parser_boundary.start()
        self.addCleanup(parser_boundary.stop)
        self.farmer = JawabuFarmerMaster.objects.create(
            customer_name='Pipeline test farmer',
            deposit_paid_hbg=Decimal('5000'), actual_receipts='5000.00',
            national_id='99999999',
            primary_phone='254799999999',
            sign_date='24-June-2026',
            county='Kiambu',
            branch='Ruiru',
            status='active',
        )

    def mark_requisition_location_ready(self, farmer=None):
        farmer = farmer or self.farmer
        farmer.sub_county = 'Kieni'
        farmer.village = 'Mweiga'
        farmer.save(update_fields=['sub_county', 'village', 'updated_at'])

    def test_portal_home_render(self):
        """Verify that the home page view resolves and renders the template."""
        response = self.client.get(reverse('portal_home'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'base_shell.html')
        self.assertTemplateUsed(response, 'portal/portal_screen_full.html')
        self.assertTemplateUsed(response, 'portal/portal.html')
        self.assertContains(response, 'miniapp/vendor-htmx-2.0.4.min.js')
        self.assertContains(response, 'miniapp/utils.js')

    def test_portal_screen_fragment_omits_shell(self):
        response = self.client.get(
            reverse('portal_screen', kwargs={'screen': 'credit'}),
            HTTP_HX_REQUEST='true',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/portal.html')
        self.assertNotContains(response, '<html')
        self.assertNotContains(response, 'id="bottom-tabs"')
        self.assertContains(response, 'data-screen="credit"')
        self.assertContains(response, 'id="page-credit"')
        self.assertNotContains(response, 'id="page-dashboard"')
        self.assertNotContains(response, 'id="page-invoices"')
        self.assertNotContains(response, 'id="sheet-overlay"')

    def test_temporary_approval_cover_is_on_settings_not_order_approval(self):
        final = self.client.get(reverse('portal_screen', kwargs={'screen': 'final'}))
        settings = self.client.get(reverse('portal_screen', kwargs={'screen': 'settings'}))
        self.assertEqual(final.status_code, 200)
        self.assertEqual(settings.status_code, 200)
        self.assertNotContains(final, 'id="portal-approval-delegation"')
        self.assertContains(settings, 'id="portal-approval-delegation"')
        self.assertContains(settings, 'data-required-capability="portal.approval.delegation.authorize"')

    def test_portal_cold_screen_retains_shared_shell_and_only_active_page(self):
        response = self.client.get(reverse('portal_screen', kwargs={'screen': 'credit'}))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="portal-shell"')
        self.assertContains(response, 'id="portal-screen"')
        self.assertContains(response, 'id="page-credit"')
        self.assertContains(response, 'id="sheet-overlay"')
        self.assertNotContains(response, 'id="page-dashboard"')
        self.assertNotContains(response, 'id="page-invoices"')

    def test_each_portal_screen_cold_load_includes_shell(self):
        for screen in ('dashboard', 'jbl', 'my_visits', 'credit', 'final', 'requisition', 'deferred', 'all', 'case_history', 'batches', 'invoices', 'payments', 'history', 'imports', 'reports', 'settings'):
            with self.subTest(screen=screen):
                response = self.client.get(reverse('portal_screen', kwargs={'screen': screen}))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<html')
                self.assertContains(response, 'id="content"')
                self.assertContains(response, f'data-screen="{screen}"')
                self.assertContains(response, f'id="page-{screen}"')

    def test_report_drill_down_routes_keep_the_shell_and_route_context(self):
        report_id = 'report-test-123'
        cases = (
            ('portal_reports_screen', {}, 'catalogue', '', ''),
            ('portal_reports_new', {}, 'edit', '', 'fields'),
            ('portal_reports_new_step', {'report_step': 'filters'}, 'edit', '', 'filters'),
            ('portal_report_screen_detail', {'report_id': report_id}, 'detail', report_id, ''),
            ('portal_report_screen_edit', {'report_id': report_id}, 'edit', report_id, 'fields'),
            ('portal_report_screen_edit_step', {'report_id': report_id, 'report_step': 'review'}, 'edit', report_id, 'review'),
            ('portal_report_screen_run', {'report_id': report_id}, 'run', report_id, ''),
        )
        for route_name, kwargs, _view, _report_id, _step in cases:
            report_view, expected_report_id, expected_step = 'catalogue', '', ''
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name, kwargs=kwargs))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<html')
                self.assertContains(response, 'data-screen="reports"')
                self.assertContains(response, f'data-report-view="{report_view}"')
                self.assertContains(response, f'data-report-id="{expected_report_id}"')
                self.assertContains(response, f'data-report-step="{expected_step}"')
                self.assertContains(response, 'data-top-level="true"' if report_view == 'catalogue' else 'data-top-level="false"')

    def test_report_editor_rejects_unknown_step(self):
        response = self.client.get('/portal/s/reports/new/not-a-report-step/')

        self.assertEqual(response.status_code, 404)

    def test_report_drill_down_fragment_omits_shell(self):
        response = self.client.get(
            reverse('portal_report_screen_detail', kwargs={'report_id': 'report-test-123'}),
            HTTP_HX_REQUEST='true',
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<html')
        self.assertContains(response, 'data-screen="reports"')
        self.assertContains(response, 'data-report-view="catalogue"')
        self.assertNotContains(response, 'id="sheet-overlay"')

    def test_invoice_workspace_routes_keep_the_shell_and_route_context(self):
        invoice_id = 'invoice-test-123'
        cases = (
            ('portal_invoices_screen', {}, 'inbox', ''),
            ('portal_invoices_matched', {}, 'matched', ''),
            ('portal_invoices_ignored', {}, 'ignored', ''),
            ('portal_invoices_upload', {}, 'upload', ''),
            ('portal_invoice_screen_detail', {'invoice_id': invoice_id}, 'detail', invoice_id),
        )
        for route_name, kwargs, invoice_view, expected_invoice_id in cases:
            with self.subTest(route=route_name):
                response = self.client.get(reverse(route_name, kwargs=kwargs))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, '<html')
                self.assertContains(response, 'data-screen="invoices"')
                self.assertContains(response, f'data-invoice-view="{invoice_view}"')
                self.assertContains(response, f'data-invoice-id="{expected_invoice_id}"')
                self.assertContains(response, 'data-top-level="true"' if invoice_view == 'inbox' else 'data-top-level="false"')

    def test_nested_finance_screens_render_the_compact_controls(self):
        invoices = self.client.get(reverse('portal_invoices_screen'))
        self.assertEqual(invoices.status_code, 200)
        self.assertContains(invoices, 'id="invoice-filter-overlay"')
        self.assertNotContains(invoices, 'More filters')

        payments = self.client.get(reverse('portal_payment_batch_screen_detail', args=[self.farmer.pk]))
        self.assertEqual(payments.status_code, 200)
        self.assertContains(payments, 'class="payment-detail-section payment-add-section"')
        self.assertNotContains(payments, 'payment-sequence-panel')

        settings = self.client.get(reverse('portal_screen', kwargs={'screen': 'settings'}))
        self.assertEqual(settings.status_code, 200)
        self.assertContains(settings, 'id="portal-payment-sequence-settings"')

        imports = self.client.get(reverse('portal_screen', kwargs={'screen': 'imports'}))
        self.assertEqual(imports.status_code, 200)
        self.assertNotContains(imports, 'Customer records stay unchanged')

    def test_farmup_review_route_separates_the_editor_from_intake_chrome(self):
        response = self.client.get(reverse('portal_farmup_review_screen', kwargs={'batch_id': 'batch-test-123'}))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-screen="farmup"')
        self.assertContains(response, 'data-farmup-batch-id="batch-test-123"')
        self.assertContains(response, 'class="page active farmup-review-page"')
        self.assertContains(response, 'id="portal-farmup-review"')
        self.assertNotContains(response, 'id="portal-farmup-upload"')
        self.assertNotContains(response, 'Recent batches')

    def test_invoice_workspace_detail_fragment_omits_shell(self):
        response = self.client.get(
            reverse('portal_invoice_screen_detail', kwargs={'invoice_id': 'invoice-test-123'}),
            HTTP_HX_REQUEST='true',
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<html')
        self.assertContains(response, 'data-screen="invoices"')
        self.assertContains(response, 'data-invoice-view="detail"')
        self.assertContains(response, 'id="invoice-detail-page"')
        self.assertNotContains(response, 'id="sheet-overlay"')

    def test_invoice_workspace_filters_route_backed_reconciliation_lists(self):
        batch = InvoiceUploadBatch.objects.create(status='parsed', original_filename='invoice-pool.pdf')
        review_invoice = ParsedInvoice.objects.create(batch=batch, status='unmatched', invoice_no='INBOX-1')
        matched_invoice = ParsedInvoice.objects.create(batch=batch, status='matched', invoice_no='MATCHED-1')
        ignored_invoice = ParsedInvoice.objects.create(batch=batch, status='ignored', invoice_no='IGNORED-1')

        for workspace, expected_ids in (
            ('inbox', {str(review_invoice.id)}),
            ('matched', {str(matched_invoice.id)}),
            ('ignored', {str(ignored_invoice.id)}),
        ):
            with self.subTest(workspace=workspace):
                response = self.client.get(reverse('portal_invoice_pool'), {'workspace': workspace})
                self.assertEqual(response.status_code, 200)
                payload = response.json()
                self.assertTrue(payload['ok'])
                self.assertEqual(payload['filters']['workspace'], workspace)
                self.assertEqual({item['id'] for item in payload['invoices']}, expected_ids)

    def test_case_history_is_a_dedicated_screen(self):
        response = self.client.get(reverse('portal_screen', kwargs={'screen': 'case_history'}))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="page-case_history"')
        self.assertContains(response, 'id="case-history-search-form"')
        self.assertContains(response, 'id="case-history-content"')
        self.assertNotContains(response, 'id="case360"')

    def test_case_history_customer_has_its_own_page(self):
        response = self.client.get(reverse('portal_case_history_detail', kwargs={'farmer_id': self.farmer.id}))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<html')
        self.assertContains(response, f'data-case-farmer-id="{self.farmer.id}"')
        self.assertContains(response, 'data-top-level="false"')
        self.assertContains(response, 'Complete Case History')
        self.assertNotContains(response, 'id="case-history-search-form"')

    def test_case_history_has_one_back_control_for_each_supported_source(self):
        url = reverse('portal_case_history_detail', kwargs={'farmer_id': self.farmer.id})
        for source, label in (
            ('dashboard', 'Back to Home'),
            ('jbl', 'Back to JBL Visit'),
            ('my_visits', 'Back to My Visits'),
            ('credit', 'Back to Credit Analysis'),
            ('final', 'Back to Order Approval'),
            ('requisition', 'Back to Prepare Orders'),
            ('deferred', 'Back to Revisit Cases'),
            ('all', 'Back to All Cases'),
            ('payments', 'Back to Payment Preparation'),
        ):
            with self.subTest(source=source):
                response = self.client.get(url, {'from': source})
                self.assertContains(response, f'data-return-screen="{source}"')
                self.assertContains(response, f'aria-label="{label}"')
                self.assertContains(response, 'class="case-history-back"', count=1)
                self.assertNotContains(response, 'case-history-action')
        response = self.client.get(url, {'from': 'https://example.com'})
        self.assertContains(response, 'data-return-screen="all"')
        self.assertContains(response, 'aria-label="Back to All Cases"')

    def test_case_history_customer_fragment_omits_shell(self):
        response = self.client.get(
            reverse('portal_case_history_detail', kwargs={'farmer_id': self.farmer.id}),
            HTTP_HX_REQUEST='true',
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<html')
        self.assertContains(response, f'data-case-farmer-id="{self.farmer.id}"')

    def test_payment_candidates_include_only_cases_with_matched_invoices(self):
        delayed = JawabuFarmerMaster.objects.create(
            customer_name='Invoice Delayed Customer', national_id='10000001',
            primary_phone='254700000001', order_number='ORDER-DELAYED', status='active',
        )
        invoiced = JawabuFarmerMaster.objects.create(
            customer_name='Invoice Received Customer', national_id='10000002',
            primary_phone='254700000002', order_number='ORDER-RECEIVED', status='active',
        )
        batch = InvoiceUploadBatch.objects.create(order_number='ORDER-RECEIVED', status='matched')
        ParsedInvoice.objects.create(
            batch=batch, status='matched', matched_farmer=invoiced,
            invoice_no='INV-RECEIVED', balance_due='49000.00',
        )

        response = self.client.get(reverse('portal_payment_candidates'))
        payload = response.json()
        returned_ids = {
            item['farmer_id']
            for item in [*(payload.get('ready') or []), *(payload.get('blocked') or [])]
        }

        self.assertEqual(response.status_code, 200)
        self.assertIn(str(invoiced.id), returned_ids)
        self.assertNotIn(str(delayed.id), returned_ids)

    def test_legacy_review_stage_parameters_resolve_to_the_final_decision_queue(self):
        self.farmer.final_decision = 'Pending'
        self.farmer.jbl_visit_date = date(2026, 7, 24)
        self.farmer.credit_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = 'C-1'
        self.farmer.save()

        requisition = self.client.get(reverse('portal_final_review_queue'), {'stage': 'requisition'})
        self.assertEqual(requisition.status_code, 200)
        self.assertIn(str(self.farmer.id), {item['id'] for item in requisition.json()['farmers']})

        PaymentDocument.objects.create(
            order_number='ORDER-PAYMENT', payment_number='12', status='pending_review',
            farmer_ids=[str(self.farmer.id)], row_count=1,
        )
        payment_queue = self.client.get(reverse('portal_final_review_queue'), {'stage': 'payment'})
        self.assertEqual(payment_queue.status_code, 200)
        item = next(item for item in payment_queue.json()['farmers'] if item['id'] == str(self.farmer.id))
        self.assertNotIn('payment_review_document_id', item)
        self.assertNotIn('payment_review_payment_number', item)

        payment_fragment = self.client.get(
            reverse('portal_queue_fragment', kwargs={'queue_key': 'final'}),
            {'stage': 'payment'},
        )
        self.assertEqual(payment_fragment.status_code, 200)
        self.assertContains(payment_fragment, f'data-farmer-id="{self.farmer.id}"')
        self.assertNotContains(payment_fragment, 'Payment Review')
        self.assertNotContains(payment_fragment, 'Payment #12')

    def test_portal_jbl_queue_fragment_renders_cards(self):
        """Verify the htmx JBL queue fragment renders useful farmer cards."""
        self.farmer.sub_county = 'Kieni'
        self.farmer.village = 'Mweiga'
        self.farmer.save(update_fields=['sub_county', 'village', 'updated_at'])
        response = self.client.get(reverse('portal_jbl_queue_fragment'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/partials/farmer_list.html')
        self.assertContains(response, 'Pipeline test farmer')
        self.assertContains(response, 'Kiambu | Kieni | Mweiga')
        self.assertNotContains(response, 'Kiambu | Kieni | Mweiga | Ruiru')
        self.assertContains(response, 'htmx-farmer-card')
        self.assertContains(response, 'HB visit: 24/06/2026')
        self.assertContains(response, 'Pending Visit')
        self.assertContains(response, 'data-lucide="calendar-days"')
        self.assertContains(response, 'aria-label="Queue position 1"')

    def test_portal_jbl_queue_exposes_ephemeral_page_relative_card_numbers(self):
        for index in range(31):
            JawabuFarmerMaster.objects.create(
                customer_name=f'Queue position {index}', national_id=f'7111{index:04d}',
                primary_phone=f'254700{index:06d}', sign_date='24-June-2026', status='active',
            )

        first_page = self.client.get(reverse('portal_jbl_queue'), {'page': 1}).json()
        second_page = self.client.get(reverse('portal_jbl_queue'), {'page': 2}).json()

        self.assertEqual(first_page['pagination']['page_size'], 10)
        self.assertEqual(len(first_page['farmers']), 10)
        self.assertEqual(first_page['farmers'][0]['display_number'], 1)
        self.assertEqual(second_page['farmers'][0]['display_number'], 11)

        fragment = self.client.get(reverse('portal_jbl_queue_fragment'), {'page': 2})
        self.assertEqual(fragment.content.decode().count('htmx-farmer-card'), 10)
        self.assertContains(fragment, 'data-queue-page="3" data-queue-key="jbl" aria-label="Next page"')
        self.assertContains(fragment, 'aria-current="page" disabled>2</button>')

        clamped = self.client.get(reverse('portal_jbl_queue'), {'page': 999}).json()
        self.assertEqual(clamped['pagination']['page'], clamped['pagination']['pages'])
        self.assertEqual(clamped['farmers'][0]['display_number'], 31)

    def test_portal_meta_exposes_nairobi_business_date(self):
        response = self.client.get(reverse('portal_meta'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['business_date'], timezone.localdate().isoformat())

    def test_portal_farmer_detail_reads_latest_location_values(self):
        """A detail request must reflect location edits made after a queue load."""
        first = self.client.get(reverse('portal_farmer_detail', args=[self.farmer.id]))
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['farmer']['county'], 'Kiambu')

        self.farmer.county = 'Embu'
        self.farmer.sub_county = 'Manyatta'
        self.farmer.village = 'Kithimu'
        self.farmer.save(update_fields=['county', 'sub_county', 'village', 'updated_at'])

        latest = self.client.get(reverse('portal_farmer_detail', args=[self.farmer.id]))
        self.assertEqual(latest.status_code, 200)
        latest_location = latest.json()['farmer']
        self.assertEqual(
            (latest_location['county'], latest_location['sub_county'], latest_location['village']),
            ('Embu', 'Manyatta', 'Kithimu'),
        )

    def test_portal_jbl_queue_fragment_filters_by_county_and_branch(self):
        """Verify server-rendered JBL queue fragments honor selected filters."""
        JawabuFarmerMaster.objects.create(
            customer_name='Other branch farmer',
            national_id='88888888',
            primary_phone='254788888888',
            sign_date='24-June-2026',
            county='Nakuru',
            branch='Naivasha',
            status='active',
        )

        response = self.client.get(reverse('portal_jbl_queue_fragment'), {
            'county': 'Kiambu',
            'branch': 'Ruiru',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Pipeline test farmer')
        self.assertNotContains(response, 'Other branch farmer')
        self.assertEqual(response.context['filter_options']['county'], ['Kiambu', 'Nakuru'])
        self.assertEqual(response.context['filter_options']['branch'], ['Naivasha', 'Ruiru'])

    def test_portal_jbl_filter_choices_include_cases_beyond_first_page(self):
        for index in range(11):
            JawabuFarmerMaster.objects.create(
                customer_name=f'Kiambu queue farmer {index}',
                national_id=f'58888{index:03d}',
                primary_phone=f'2547333{index:05d}',
                sign_date='24-June-2026', county='Kiambu', branch='Ruiru', status='active',
            )
        JawabuFarmerMaster.objects.create(
            customer_name='Nakuru queue farmer', national_id='58888999',
            primary_phone='254733399999', sign_date='24-June-2026',
            county='Nakuru', branch='Naivasha', status='active',
        )
        response = self.client.get(reverse('portal_jbl_queue_fragment'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['filter_options']['county'], ['Kiambu', 'Nakuru'])
        self.assertEqual(response.context['filter_options']['branch'], ['Naivasha', 'Ruiru'])

    def test_portal_credit_filter_choices_only_include_populated_queue_locations(self):
        JawabuFarmerMaster.objects.create(
            customer_name='Credit queue farmer', national_id='61112222',
            primary_phone='254711122222', sign_date='24-June-2026',
            county='Nakuru', branch='Naivasha', status='active',
            jbl_visit_date=date(2026, 7, 1),
            jbl_visit_status='Visited, Awaiting Credit Analysis',
        )
        JawabuFarmerMaster.objects.create(
            customer_name='Not in credit queue', national_id='63334444',
            primary_phone='254733344444', sign_date='24-June-2026',
            county='Embu', branch='Embu', status='active',
        )

        response = self.client.get(reverse('portal_credit_queue'), {'county': 'Kiambu'})

        self.assertEqual(response.status_code, 200)
        options = response.json()['filter_options']
        # County/branch selections are omitted when constructing the available
        # choices, but locations without any credit-stage cases stay hidden.
        self.assertEqual(options['county'], ['Nakuru'])
        self.assertEqual(options['branch'], ['Naivasha'])

    def test_portal_date_filter_controls_are_compact_and_non_scrollable(self):
        template = Path(__file__).resolve().parent / 'templates' / 'portal' / 'partials' / 'queue_tools.html'
        stylesheet = Path(__file__).resolve().parent / 'static' / 'miniapp' / 'portal.css'
        template_source = template.read_text(encoding='utf-8')
        css_source = stylesheet.read_text(encoding='utf-8')

        self.assertIn('data-portal-filter-group="hbg_visit_date"', template_source)
        self.assertIn('data-portal-filter-group="jbl_visit_date"', template_source)
        self.assertIn('grid-template-columns:repeat(2,minmax(0,1fr))', css_source)
        self.assertIn('max-width:100%; min-width:0', css_source)

    def test_portal_home_work_rows_do_not_repeat_the_portal_label(self):
        script = Path(__file__).resolve().parent / 'static' / 'miniapp' / 'portal.js'
        source = script.read_text(encoding='utf-8')

        self.assertIn("item.workflow !== 'Portal'", source)
        self.assertNotIn("item.workflow || 'Portal'", source)

    def test_portal_card_queues_search_before_ten_item_pagination(self):
        for index in range(12):
            JawabuFarmerMaster.objects.create(
                customer_name=f'Credit Search Match {index}',
                national_id=f'97777{index:03d}',
                primary_phone=f'2547111{index:05d}',
                county='Kiambu',
                branch='Ruiru',
                status='active',
                jbl_visit_date=date(2026, 7, 1),
                jbl_visit_status='Visited, Awaiting Credit Analysis',
            )
        JawabuFarmerMaster.objects.create(
            customer_name='Unrelated Credit Farmer',
            national_id='96666000',
            primary_phone='254722200000',
            county='Nakuru',
            branch='Naivasha',
            status='active',
            jbl_visit_date=date(2026, 7, 1),
            jbl_visit_status='Visited, Awaiting Credit Analysis',
        )

        first = self.client.get(reverse('portal_credit_queue'), {'search': 'Credit Search Match', 'page': 1}).json()
        second = self.client.get(reverse('portal_credit_queue'), {'search': 'Credit Search Match', 'page': 2}).json()

        self.assertEqual(first['pagination']['page_size'], 10)
        self.assertEqual(first['pagination']['total'], 12)
        self.assertEqual(len(first['farmers']), 10)
        self.assertEqual(len(second['farmers']), 2)
        self.assertTrue(all('Credit Search Match' in item['customer_name'] for item in first['farmers'] + second['farmers']))

    def test_portal_queue_fragment_renders_credit_final_requisition_and_all(self):
        """Verify the shared htmx fragment supports the main farmer queues."""
        credit_farmer = JawabuFarmerMaster.objects.create(
            customer_name='Credit queue farmer',
            national_id='77777777',
            primary_phone='254777777777',
            sign_date='24-June-2026',
            jbl_visit_date=date(2026, 7, 1),
            jbl_visit_status='Visited, Awaiting Credit Analysis',
            county='Kiambu',
            branch='Ruiru',
            status='active',
        )
        final_farmer = JawabuFarmerMaster.objects.create(
            customer_name='Final queue farmer',
            national_id='66666666',
            primary_phone='254766666666',
            sign_date='24-June-2026',
            jbl_visit_date=date(2026, 7, 1),
            credit_decision='Approved',
            imab_created='Yes',
            customer_no='15130',
            county='Nakuru',
            branch='Naivasha',
            status='active',
        )
        req_farmer = JawabuFarmerMaster.objects.create(
            customer_name='Requisition queue farmer',
            national_id='55555555',
            primary_phone='254755555555',
            sign_date='24-June-2026',
            jbl_visit_date=date(2026, 7, 1),
            credit_decision='Approved',
            imab_created='Yes',
            customer_no='15131',
            final_decision='Approved',
            county='Meru',
            branch='Maua',
            status='active',
        )

        credit_response = self.client.get(reverse('portal_queue_fragment', args=['credit']))
        self.assertContains(credit_response, credit_farmer.customer_name)
        self.assertContains(credit_response, 'data-mode="credit"')

        final_response = self.client.get(reverse('portal_queue_fragment', args=['final']))
        self.assertContains(final_response, final_farmer.customer_name)
        self.assertContains(final_response, 'data-mode="final_review"')

        requisition_response = self.client.get(reverse('portal_queue_fragment', args=['requisition']))
        self.assertContains(requisition_response, req_farmer.customer_name)
        self.assertContains(requisition_response, 'farmer-card-checkbox')
        self.assertContains(requisition_response, f'data-revision="{req_farmer.workflow_revision}"')

        all_response = self.client.get(reverse('portal_queue_fragment', args=['all']), {'search': 'Pipeline test'})
        self.assertContains(all_response, 'Pipeline test farmer')
        self.assertNotContains(all_response, credit_farmer.customer_name)

    def test_portal_requisition_batches_fragment_renders_actions(self):
        """Verify the htmx batch fragment preserves batch action controls."""
        self.farmer.order_number = 'JBL-ORD-001'
        self.farmer.requisition_date = date(2026, 7, 2)
        self.farmer.save()
        RequisitionBatch.objects.create(
            order_number='JBL-ORD-001',
            requisition_date=date(2026, 7, 2),
            generated_by='tester',
            farmer_ids=[str(self.farmer.id)],
            farmer_count=1,
            status='generated',
            invoice_summary={'invoiced_count': 0, 'pending_invoice_count': 1},
        )

        from django.contrib.auth import get_user_model
        from core.models import UserProfile
        from core.tests_telegram_authentication import BOT_TOKEN, signed_init_data
        actor = get_user_model().objects.create_user(username='synthetic-order-reader', is_superuser=True)
        UserProfile.objects.update_or_create(user=actor, defaults={'telegram_id': '9955101'})
        with override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True):
            response = self.client.get(reverse('portal_requisition_batches_fragment'),
                HTTP_X_TELEGRAM_INIT_DATA=signed_init_data(user={'id': 9955101}))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'portal/partials/batch_list.html')
        self.assertContains(response, 'Order JBL-ORD-001')
        self.assertContains(response, '/portal/orders/')
        self.assertNotContains(response, 'btn-upload-invoices')
        self.assertContains(response, 'Historical order')

    def test_dashboard_api(self):
        """Verify GET /api/portal/dashboard/ counts."""
        response = self.client.get(reverse('portal_dashboard'))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['counts']['jbl_queue'], 1)
        self.assertIn('queues', data)
        self.assertIn('attention', data)
        self.assertIn('activity_7d', data)
        self.assertIn('recent_cases', data)

    def test_legacy_jbl_visit_write_route_requires_the_atomic_client(self):
        """Cached two-step clients cannot create an evidence/visit split."""
        url = reverse('portal_log_jbl_visit', args=[self.farmer.id])
        response = self.client.post(url, json.dumps({}), content_type='application/json')
        self.assertEqual(response.status_code, 426)
        self.assertEqual(response.json()['code'], 'jbl_visit_completion_upgrade_required')

    @patch('core.services.jawabu_pipeline.complete_jbl_visit')
    def test_atomic_jbl_visit_completion_accepts_guided_document_slots(self, mock_complete):
        mock_complete.return_value = (True, '', {'stored_count': 2, 'evidence_saved': True})
        laf = SimpleUploadedFile('laf.pdf', b'x' * 5000, content_type='application/pdf')
        photo = SimpleUploadedFile('visit.jpg', b'x' * 5000, content_type='image/jpeg')
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.id]),
            {
                'client_request_id': 'atomic-visit-001',
                'workflow_revision': self.farmer.workflow_revision,
                'visit_date': '2026-07-01',
                'visit_status': 'Visited, Awaiting Credit Analysis',
                'officer': 'JBL Officer Alpha',
                'county': 'Meru',
                'sub_county': 'Imenti',
                'capture_latitude': '-1.2921',
                'capture_longitude': '36.8219',
                'location_override_reason': 'must not be accepted from Portal',
                'client_id_front': SimpleUploadedFile('front.jpg', b'x' * 5000, content_type='image/jpeg'),
                'client_id_back': SimpleUploadedFile('back.jpg', b'x' * 5000, content_type='image/jpeg'),
                'laf_page_1': SimpleUploadedFile('page-1.jpg', b'x' * 5000, content_type='image/jpeg'),
                'laf_page_2': SimpleUploadedFile('page-2.jpg', b'x' * 5000, content_type='image/jpeg'),
                'jbl_visit_photo_files': photo,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        categorized = mock_complete.call_args.kwargs['categorized_files']
        self.assertEqual(set(categorized), {'CLIENT_ID', 'LAF', 'CLIENT_ID_FRONT', 'CLIENT_ID_BACK', 'LAF_PAGE_1', 'LAF_PAGE_2', 'JBL_VISIT_PHOTO'})
        self.assertEqual(len(categorized['LAF_PAGE_1']), 1)
        self.assertEqual(len(categorized['JBL_VISIT_PHOTO']), 1)
        self.assertEqual(mock_complete.call_args.kwargs['location_override_reason'], '')

    @patch('core.services.jawabu_pipeline.append_jbl_media_uploads')
    def test_visit_api_reports_missing_village_as_an_inline_error(self, uploads):
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.pk]),
            {'workflow_revision': self.farmer.workflow_revision, 'visit_date': '2026-07-01',
             'visit_status': 'Visited, Awaiting Credit Analysis', 'county': 'Meru', 'sub_county': 'Imenti', 'village': '   '},
            HTTP_X_MINIAPP_MESSAGE_CONTRACT='2', HTTP_X_REQUEST_ID='missing-village-api',
            HTTP_IDEMPOTENCY_KEY='missing-village-api',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['field_errors']['village'], 'Enter the village.')
        uploads.assert_not_called()
        self.assertFalse(JawabuPipelineEvent.objects.filter(farmer=self.farmer).exists())

    def test_visit_api_requires_both_county_and_constituency(self):
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.pk]),
            {'client_request_id': 'missing-location-api', 'workflow_revision': self.farmer.workflow_revision,
             'visit_date': '2026-07-01', 'visit_status': 'Visited, Awaiting Credit Analysis', 'village': 'Market'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()['field_errors']), {'county', 'sub_county'})
        self.assertFalse(JawabuPipelineEvent.objects.filter(farmer=self.farmer).exists())

    @patch('core.services.portal_voice.validate_transcription_reference')
    @patch('core.services.jawabu_pipeline.complete_jbl_visit')
    def test_atomic_jbl_visit_retry_reconciles_before_revalidating_consumed_voice(
        self, mock_complete, mock_voice_validation,
    ):
        JawabuPipelineEvent.objects.create(farmer=self.farmer, action='jbl_visit_completed', request_id='atomic-visit-lost-response')
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.id]),
            {
                'client_request_id': 'atomic-visit-lost-response',
                'workflow_revision': self.farmer.workflow_revision,
                'voice_transcription_id': 'already-resolved-transcription',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertTrue(response.json()['already_completed'])
        self.assertTrue(response.json()['visit_logged'])
        mock_voice_validation.assert_not_called()
        mock_complete.assert_not_called()

    def test_jbl_visit_completion_status_confirms_an_interrupted_response(self):
        JawabuPipelineEvent.objects.create(farmer=self.farmer, action='jbl_visit_completed', request_id='atomic-visit-lost-response')
        response = self.client.get(
            reverse('portal_jbl_visit_completion_status', args=[self.farmer.id]),
            {'request_id': 'atomic-visit-lost-response'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['completed'])
        self.assertEqual(response.json()['farmer']['id'], str(self.farmer.id))

    def test_jbl_visit_completion_status_requires_the_original_request_key(self):
        response = self.client.get(
            reverse('portal_jbl_visit_completion_status', args=[self.farmer.id]),
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])

    @patch('core.services.jawabu_pipeline.complete_jbl_visit')
    def test_atomic_jbl_visit_completion_returns_field_specific_coordinate_error(self, mock_complete):
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.id]),
            {
                'client_request_id': 'atomic-visit-invalid-gps',
                'workflow_revision': self.farmer.workflow_revision,
                'visit_date': '2026-07-01',
                'visit_status': 'Visited, Awaiting Credit Analysis',
                'capture_latitude': 'not-a-coordinate',
                'capture_longitude': '36.8219',
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'invalid_coordinates')
        self.assertIn('capture_location', response.json()['field_errors'])
        mock_complete.assert_not_called()

    @override_settings(GOOGLE_DRIVE_MEDIA_FOLDER_ID='synthetic-media-root')
    @patch('core.services.order_approval.GoogleDriveMediaStorage.download', return_value=b'%PDF-test')
    @patch('core.api.portal_views._portal_pdf_preview_html', return_value=b'<html>invoice preview</html>')
    def test_case_invoice_uses_protected_preview_and_expiring_external_open(self, mock_preview, mock_download):
        batch = InvoiceUploadBatch.objects.create(
            original_filename='invoice.pdf',
            content_type='application/pdf',
            drive_file_id='invoice-drive-id',
            drive_url='https://drive.test/invoice',
            status='matched',
        )
        ParsedInvoice.objects.create(
            batch=batch,
            page=1,
            invoice_no='INV-001',
            customer_name=self.farmer.customer_name,
            status='matched',
            matched_farmer=self.farmer,
        )

        from core.services.jawabu_case360 import serialize_case360

        descriptor = next(
            item for item in serialize_case360(self.farmer)['documents']['items']
            if item['kind'] == 'invoice'
        )
        self.assertTrue(descriptor['preview_url'].endswith('/preview/'))
        self.assertTrue(descriptor['prepare_external'])

        preview = self.client.get(descriptor['preview_url'])
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview['Cache-Control'], 'private, no-store, max-age=0')
        self.assertEqual(preview.content, b'<html>invoice preview</html>')

        prepared = self.client.get(descriptor['open_url'])
        self.assertEqual(prepared.status_code, 200)
        self.assertEqual(prepared['Cache-Control'], 'no-store')
        opened = self.client.get(urlsplit(prepared.json()['open_url']).path)
        self.assertEqual(opened.status_code, 302)
        self.assertEqual(opened.url, 'https://drive.test/invoice')
        mock_download.assert_called_once_with('invoice-drive-id')
        mock_preview.assert_called_once()

    @override_settings(PORTAL_JBL_VISIT_MAX_FILES=6)
    @patch('core.services.jawabu_pipeline.complete_jbl_visit')
    def test_atomic_jbl_visit_completion_rejects_too_many_files_before_service(self, mock_complete):
        files = [
            SimpleUploadedFile(f'visit-{index}.jpg', b'x' * 5000, content_type='image/jpeg')
            for index in range(7)
        ]
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.id]),
            {
                'client_request_id': 'atomic-visit-file-limit',
                'workflow_revision': self.farmer.workflow_revision,
                'visit_status': 'Visited, Awaiting Credit Analysis',
                'jbl_visit_photo_files': files,
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'jbl_visit_file_count_exceeded')
        mock_complete.assert_not_called()

    @override_settings(PORTAL_JBL_VISIT_MAX_TOTAL_UPLOAD_MB=1)
    @patch('core.services.jawabu_pipeline.complete_jbl_visit')
    def test_atomic_jbl_visit_completion_rejects_large_combined_upload_before_service(self, mock_complete):
        laf = SimpleUploadedFile('laf.pdf', b'x' * 600000, content_type='application/pdf')
        photo = SimpleUploadedFile('visit.jpg', b'x' * 600000, content_type='image/jpeg')
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.id]),
            {
                'client_request_id': 'atomic-visit-total-limit',
                'workflow_revision': self.farmer.workflow_revision,
                'visit_status': 'Visited, Awaiting Credit Analysis',
                'laf_page_1': laf,
                'jbl_visit_photo_files': photo,
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'jbl_visit_total_upload_exceeded')
        mock_complete.assert_not_called()

    def test_portal_workflow_write_requires_the_case_revision(self):
        response = self.client.post(
            reverse('portal_complete_jbl_visit', args=[self.farmer.id]),
            {
                'visit_date': '2026-07-01',
                'visit_status': 'Visited, Awaiting Credit Analysis',
                'officer': 'JBL Officer Alpha',
            },
        )

        self.assertEqual(response.status_code, 428)
        self.assertEqual(response.json()['code'], 'workflow_revision_required')

    def test_legacy_jbl_media_route_requires_the_atomic_client(self):
        url = reverse('portal_upload_jbl_media', args=[self.farmer.id])
        response = self.client.post(url, {'files': SimpleUploadedFile('visit.pdf', b'x' * 5000, content_type='application/pdf')})
        self.assertEqual(response.status_code, 426)

    @patch('core.services.order_approval.GoogleDriveMediaStorage.download')
    def test_private_local_visit_preview_never_uses_drive_or_discloses_session(self, download):
        from core.models import ComplianceAuditChainState
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        item = MediaAttachment.objects.create(group_id='portal-test', jawabu_farmer=self.farmer,
            file_type='JBL_VISIT_PHOTO', original_filename='visit.jpg', mime_type='image/jpeg',
            storage_provider='django', upload_status='success', visit_session='private-token',
            visit_content=b'synthetic-photo', visit_progress=3, size=15)
        from core.services.portal_visit_storage import Job, VISIT_UPLOAD
        from datetime import datetime, timezone as utc_zone
        Job.objects.create(operation_type=VISIT_UPLOAD, integration=Job.INTEGRATION_GOOGLE_DRIVE,
            source_model='core.MediaAttachment', source_id=str(item.pk), deduplication_key='private-preview',
            status=Job.STATUS_RETRYABLE, last_error_code='timeout',
            next_retry_at=datetime(2026, 11, 23, 10, 5, tzinfo=utc_zone.utc))
        listing = self.client.get(reverse('portal_jbl_media', args=[self.farmer.id]))
        self.assertIn('Drive timed out', listing.json()['media'][0]['upload_detail'])
        self.assertIn('23/11/2026 13:05', listing.json()['media'][0]['upload_detail'])
        self.assertNotIn(b'private-token', listing.content)
        media = listing.json()['media'][0]
        self.assertFalse(media['open_url'])
        self.assertEqual(media['published_bytes'], 3)
        self.assertEqual(self.client.get(media['preview_url']).content, b'synthetic-photo')
        other = JawabuFarmerMaster.objects.create(customer_name='OTHER CASE')
        self.assertEqual(self.client.get(reverse('portal_preview_jbl_media',
            args=[other.pk, item.pk])).status_code, 404)
        download.assert_not_called()

    def test_blank_id_does_not_match_unassigned_visit_files(self):
        case = JawabuFarmerMaster.objects.create(customer_name='Unknown ID')
        orphan = MediaAttachment.objects.create(group_id='portal-test', business_key_type='id_number',
            business_key_value='', file_type='LAF', original_filename='unassigned.pdf',
            drive_file_id='private', drive_url='https://drive.example/private', upload_status='success')
        listing = self.client.get(reverse('portal_jbl_media', args=[case.pk]))
        self.assertEqual(listing.json()['media'], [])
        self.assertEqual(self.client.get(reverse('portal_preview_jbl_media', args=[case.pk, orphan.pk])).status_code, 404)

    def test_jbl_media_list_api_returns_all_three_successful_evidence_types(self):
        MediaAttachment.objects.create(
            group_id='portal-test', business_key_type='id_number',
            business_key_value=self.farmer.national_id, file_type='CLIENT_ID',
            original_filename='client-id.pdf', mime_type='application/pdf',
            drive_file_id='drive-id-1', drive_url='https://drive.example/id',
            upload_status='success',
        )
        MediaAttachment.objects.create(
            group_id='portal-test',
            business_key_type='id_number',
            business_key_value=self.farmer.national_id,
            file_type='LAF',
            original_filename='laf.pdf',
            mime_type='application/pdf',
            drive_file_id='drive-laf-1',
            drive_url='https://drive.example/laf',
            upload_status='success',
        )
        MediaAttachment.objects.create(
            group_id='portal-test',
            business_key_type='id_number',
            business_key_value=self.farmer.national_id,
            file_type='JBL_VISIT_PHOTO',
            original_filename='visit.jpg',
            drive_file_id='drive-photo-1',
            drive_url='https://drive.example/visit',
            upload_status='success',
        )
        MediaAttachment.objects.create(
            group_id='portal-test',
            business_key_type='id_number',
            business_key_value=self.farmer.national_id,
            file_type='LAF',
            original_filename='failed.pdf',
            drive_url='https://drive.example/failed',
            upload_status='failed',
        )

        response = self.client.get(
            reverse('portal_jbl_media', args=[self.farmer.id]),
            HTTP_X_REQUEST_ID='portal-jbl-three-media-test-001',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        media = payload['laf_media']
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertEqual(len(media), 1)
        self.assertIn(str(self.farmer.id), media[0]['view_url'])
        self.assertIn(str(media[0]['id']), media[0]['view_url'])
        self.assertIn('/media/', media[0]['preview_url'])
        self.assertTrue(media[0]['preview_url'].endswith('/preview/'))
        self.assertIn('/api/portal/jbl-media-open/', media[0]['open_url'])
        self.assertNotIn('drive.example', media[0]['open_url'])
        self.assertEqual(media[0]['name'], 'laf.pdf')
        self.assertEqual([item['name'] for item in payload['jbl_visit_photo_media']], ['visit.jpg'])
        self.assertEqual([item['name'] for item in payload['client_id_media']], ['client-id.pdf'])
        self.assertEqual({item['category'] for item in payload['media']}, {'CLIENT_ID', 'LAF', 'JBL_VISIT_PHOTO'})

    @override_settings(GOOGLE_DRIVE_MEDIA_FOLDER_ID='test-media-folder')
    @patch('core.services.order_approval.GoogleDriveMediaStorage.download', return_value=b'\xff\xd8\xff\xe0test-photo')
    def test_preview_jbl_media_streams_authorized_drive_content_inside_portal(self, download):
        attachment = MediaAttachment.objects.create(
            group_id='portal-test', jawabu_farmer=self.farmer,
            business_key_type='case_reference', business_key_value=f'case-{self.farmer.pk}',
            file_type='JBL_VISIT_PHOTO', original_filename='visit.jpg', mime_type='image/jpeg',
            drive_file_id='drive-photo-preview', drive_url='https://drive.example/photo', upload_status='success',
        )

        response = self.client.get(reverse(
            'portal_preview_jbl_media', args=[self.farmer.id, attachment.id],
        ))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'\xff\xd8\xff\xe0test-photo')
        self.assertEqual(response['Content-Type'], 'image/jpeg')
        self.assertIn('inline', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'private, no-store, max-age=0')
        download.assert_called_once_with('drive-photo-preview')
        self.assertTrue(JawabuMediaAccessEvent.objects.filter(
            farmer=self.farmer, attachment=attachment, action='view',
        ).exists())

    @override_settings(GOOGLE_DRIVE_MEDIA_FOLDER_ID='test-media-folder')
    @patch('core.services.order_approval.GoogleDriveMediaStorage.download')
    def test_preview_jbl_pdf_is_rendered_as_internal_page_images(self, download):
        from pypdf import PdfWriter

        source_pdf = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=595, height=842)
        writer.add_blank_page(width=595, height=842)
        writer.write(source_pdf)
        download.return_value = source_pdf.getvalue()
        attachment = MediaAttachment.objects.create(
            group_id='portal-test', jawabu_farmer=self.farmer,
            business_key_type='case_reference', business_key_value=f'case-{self.farmer.pk}',
            file_type='LAF', original_filename='laf.pdf', mime_type='application/pdf',
            drive_file_id='drive-laf-preview', drive_url='https://drive.example/laf', upload_status='success',
        )

        response = self.client.get(reverse(
            'portal_preview_jbl_media', args=[self.farmer.id, attachment.id],
        ))

        self.assertEqual(response.status_code, 200)
        preview = response.content.decode('utf-8')
        self.assertTrue(response['Content-Type'].startswith('text/html'))
        self.assertIn('inline', response['Content-Disposition'])
        self.assertEqual(response['Cache-Control'], 'private, no-store, max-age=0')
        self.assertEqual(preview.count('<figure>'), 2)
        self.assertIn('data:image/jpeg;base64,', preview)
        self.assertNotIn('drive.example', preview)
        download.assert_called_once_with('drive-laf-preview')
        self.assertTrue(JawabuMediaAccessEvent.objects.filter(
            farmer=self.farmer, attachment=attachment, action='view',
        ).exists())

    def test_open_jbl_media_redirects_and_records_an_access_event(self):
        attachment = MediaAttachment.objects.create(
            group_id='portal-test', jawabu_farmer=self.farmer,
            business_key_type='case_reference', business_key_value=f'case-{self.farmer.pk}',
            file_type='LAF', original_filename='laf.pdf',
            drive_url='https://drive.example/laf', upload_status='success',
        )

        response = self.client.get(reverse(
            'portal_open_jbl_media', args=[self.farmer.id, attachment.id],
        ))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], attachment.drive_url)
        self.assertTrue(JawabuMediaAccessEvent.objects.filter(
            farmer=self.farmer, attachment=attachment, action='view',
        ).exists())
        self.assertTrue(ComplianceAuditEvent.objects.filter(
            workflow='portal', action='portal.jbl_media.view',
            subject_type='media_attachment', subject_id=str(attachment.pk),
            sensitive=True,
        ).exists())

    @patch(
        'core.services.jawabu_media_access.record_sensitive_access',
        side_effect=RuntimeError('audit unavailable'),
    )
    def test_open_jbl_media_fails_closed_and_rolls_back_when_audit_is_unavailable(
        self, record_sensitive_access,
    ):
        attachment = MediaAttachment.objects.create(
            group_id='portal-test', jawabu_farmer=self.farmer,
            business_key_type='case_reference', business_key_value=f'case-{self.farmer.pk}',
            file_type='LAF', original_filename='laf.pdf',
            drive_url='https://drive.example/laf', upload_status='success',
        )

        response = self.client.get(reverse(
            'portal_open_jbl_media', args=[self.farmer.id, attachment.id],
        ))

        self.assertEqual(response.status_code, 503)
        self.assertNotIn('Location', response)
        self.assertEqual(response.json()['code'], 'service_unavailable')
        self.assertFalse(JawabuMediaAccessEvent.objects.filter(
            farmer=self.farmer, attachment=attachment,
        ).exists())
        record_sensitive_access.assert_called_once()

    def test_open_jbl_media_for_a_different_case_creates_no_access_event(self):
        other_farmer = JawabuFarmerMaster.objects.create(
            customer_name='Other evidence owner', national_id='89898989',
            primary_phone='254788888888', sign_date='24-June-2026',
            county='Kiambu', branch='Ruiru', status='active',
        )
        attachment = MediaAttachment.objects.create(
            group_id='portal-test', jawabu_farmer=self.farmer,
            business_key_type='case_reference', business_key_value=f'case-{self.farmer.pk}',
            file_type='LAF', original_filename='laf.pdf',
            drive_url='https://drive.example/laf', upload_status='success',
        )

        response = self.client.get(reverse(
            'portal_open_jbl_media', args=[other_farmer.id, attachment.id],
        ))

        self.assertEqual(response.status_code, 404)
        self.assertFalse(JawabuMediaAccessEvent.objects.filter(attachment=attachment).exists())

    def test_signed_jbl_media_link_opens_in_external_browser_and_is_audited(self):
        attachment = MediaAttachment.objects.create(
            group_id='portal-test', jawabu_farmer=self.farmer,
            business_key_type='case_reference', business_key_value=f'case-{self.farmer.pk}',
            file_type='JBL_VISIT_PHOTO', original_filename='visit.jpg',
            drive_url='https://drive.example/visit', upload_status='success',
        )

        listing = self.client.get(reverse('portal_jbl_media', args=[self.farmer.id])).json()
        open_url = listing['media'][0]['open_url']
        response = self.client.get(urlsplit(open_url).path)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], attachment.drive_url)
        self.assertTrue(JawabuMediaAccessEvent.objects.filter(
            farmer=self.farmer, attachment=attachment, action='view',
        ).exists())

    def test_signed_jbl_media_link_rejects_tampering(self):
        response = self.client.get(reverse('portal_open_jbl_media_signed', args=['not-a-valid-token']))

        self.assertEqual(response.status_code, 404)
        self.assertIn('invalid or has expired', response.json()['error'])

    def test_legacy_jbl_media_list_includes_a_short_lived_external_open_link(self):
        self.farmer.jbl_media_urls = 'https://drive.example/legacy-laf'
        self.farmer.save(update_fields=['jbl_media_urls'])

        listing = self.client.get(reverse('portal_jbl_media', args=[self.farmer.id])).json()
        response = self.client.get(urlsplit(listing['laf_media'][0]['open_url']).path)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://drive.example/legacy-laf')

    def test_legacy_jbl_media_is_opened_through_an_audited_internal_redirect(self):
        self.farmer.jbl_media_urls = 'https://drive.example/legacy-laf'
        self.farmer.save(update_fields=['jbl_media_urls'])

        listing = self.client.get(reverse('portal_jbl_media', args=[self.farmer.id])).json()
        self.assertTrue(listing['laf_media'][0]['view_url'].endswith('/media/legacy/0/open/'))
        self.assertNotIn('drive.example', listing['laf_media'][0]['view_url'])
        response = self.client.get(reverse('portal_open_legacy_jbl_media', args=[self.farmer.id, 0]))

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], 'https://drive.example/legacy-laf')
        self.assertTrue(JawabuPipelineEvent.objects.filter(
            farmer=self.farmer, action='legacy_jbl_media_viewed',
        ).exists())

    def test_set_credit_decision_api(self):
        """Verify Stage 3 credit decision posting."""
        self.farmer.jbl_visit_date = date(2026, 7, 1)
        self.farmer.jbl_visit_status = 'Approved'
        self.farmer.save()

        payload = {'workflow_revision': self.farmer.workflow_revision, 'decision': 'Approved', 'imab_created': 'Yes', 'customer_no': '15122'}
        url = reverse('portal_set_credit_decision', args=[self.farmer.id])
        response = self.client.post(url, json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 200)

        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.credit_decision, 'Approved')
        self.assertEqual(self.farmer.imab_created, 'Yes')
        self.assertEqual(self.farmer.customer_no, '15122')

    def test_set_credit_decision_api_blocks_imab_no(self):
        """Verify the API blocks Head of Rural progression until IMAB is complete."""
        self.farmer.jbl_visit_date = date(2026, 7, 1)
        self.farmer.jbl_visit_status = 'Approved'
        self.farmer.save()

        before = self.farmer.credit_decision
        payload = {'workflow_revision': self.farmer.workflow_revision, 'decision': 'Approved', 'imab_created': 'No', 'customer_no': '15122'}
        url = reverse('portal_set_credit_decision', args=[self.farmer.id])
        response = self.client.post(url, json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])
        self.assertEqual(response.json()['code'], 'portal_credit_decision_blocked')

        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.credit_decision, before)

    def test_portal_all_cases_filters_by_branch(self):
        """Verify all cases endpoint honors the branch filter from the Mini App."""
        self.farmer.customer_name = 'Branch Filter Farmer'
        self.farmer.county = 'Kiambu'
        self.farmer.branch = 'Ruiru'
        self.farmer.save()
        other = JawabuFarmerMaster.objects.create(
            customer_name='Other Branch Farmer',
            national_id='88888888',
            primary_phone='254788888888',
            county='Kiambu',
            branch='Thika',
            status='active',
        )

        response = self.client.get(reverse('portal_all_cases'), {'county': 'Kiambu', 'branch': 'Ruiru'})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        ids = {item['id'] for item in data['farmers']}
        self.assertIn(str(self.farmer.id), ids)
        self.assertNotIn(str(other.id), ids)

    def test_all_cases_api_and_fragment_filter_by_status_before_pagination(self):
        self.farmer.workflow_state = 'deferred'
        self.farmer.deferred_stage = 'jbl_visit'
        self.farmer.jbl_visit_status = 'Deferred / On Hold'
        self.farmer.save(update_fields=['workflow_state', 'deferred_stage', 'jbl_visit_status', 'updated_at'])
        other = JawabuFarmerMaster.objects.create(
            customer_name='Awaiting Credit Test', national_id='88888887',
            primary_phone='254788888887', workflow_state='credit',
            county='Kiambu', branch='Ruiru', status='active',
        )
        response = self.client.get(reverse('portal_all_cases'), {'status': 'deferred'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.json()['farmers']], [str(self.farmer.pk)])
        self.assertEqual(response.json()['farmers'][0]['credit_decision_label'], 'Not done')
        fragment = self.client.get('/api/portal/queues/all/fragment/', {'status': 'deferred'})
        self.assertEqual(fragment.status_code, 200)
        self.assertContains(fragment, str(self.farmer.pk))
        self.assertNotContains(fragment, str(other.pk))
        params = {'status': ['deferred', 'credit'], 'county': ['Kiambu', 'Nakuru'], 'branch': ['Ruiru', 'Thika']}
        response = self.client.get(reverse('portal_all_cases'), params)
        self.assertEqual(response.json()['pagination']['total'], 2)
        self.assertEqual({item['id'] for item in response.json()['farmers']}, {str(self.farmer.pk), str(other.pk)})
        fragment = self.client.get('/api/portal/queues/all/fragment/', params)
        self.assertContains(fragment, '2 matching cases')

    def test_set_final_decision_api(self):
        """Verify Head of Rural final review stores decision and after-call comments."""
        self.farmer.jbl_visit_date = date(2026, 7, 1)
        self.farmer.jbl_visit_status = 'Approved'
        self.farmer.credit_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15123'
        self.farmer.save()

        payload = {
            'workflow_revision': self.farmer.workflow_revision,
            'final_decision': 'Approved',
            'decision_comment': 'Called client; ready for order.',
            'repayment_date': '15TH',
            'repayment_tenor': '9 months',
        }
        url = reverse('portal_set_final_decision', args=[self.farmer.id])
        response = self.client.post(url, json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 200)

        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.final_decision, 'Approved')
        self.assertEqual(self.farmer.final_decision_comment, 'Called client; ready for order.')
        self.assertEqual(self.farmer.repayment_date, '15TH')
        self.assertEqual(self.farmer.repayment_tenor, '9 months')

    def test_individual_order_assignment_is_retired(self):
        """Orders can only be assigned by the selected-cases batch flow."""
        payload = {'workflow_revision': self.farmer.workflow_revision, 'order_number': 'JBL-2026-X1', 'requisition_date': '2026-07-02'}
        url = reverse('portal_assign_order', args=[self.farmer.id])
        response = self.client.post(url, json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json()['ok'], False)
        self.assertEqual(response.json()['code'], 'batch_assignment_required')
        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.order_number, '')

    def test_portal_requisition_preview_reports_ready_clients(self):
        self.farmer.final_decision = 'Approved'
        self.farmer.final_decision_comment = 'Customer confirmed during callup.'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.save()
        self.mark_requisition_location_ready()
        payload = {
            'farmer_ids': [str(self.farmer.id)],
            'order_number': 'REQ-PREVIEW-1',
            'requisition_date': '2026-07-06',
        }
        response = self.client.post(
            reverse('portal_requisition_preview'),
            json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['ready_count'], 1)
        self.assertEqual(data['blocked_count'], 0)
        self.assertEqual(
            data['workflow_revisions'],
            {str(self.farmer.id): self.farmer.workflow_revision},
        )
        self.assertEqual(data['ready'][0]['final_decision_comment'], 'Customer confirmed during callup.')

    def test_portal_document_preview_returns_printable_rows_without_workbook_canvas(self):
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.deposit_paid_hbg = 5000
        self.farmer.save()
        self.mark_requisition_location_ready()
        payload = {
            'farmer_ids': [str(self.farmer.id)], 'order_number': 'REQ-DOCUMENT-1',
            'requisition_date': '2026-07-06', 'preview_format': 'document',
        }

        response = self.client.post(
            reverse('portal_requisition_preview'), json.dumps(payload),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['preview_format'], 'document')
        self.assertIsNone(data['workbook_preview'])
        self.assertEqual(data['ready'][0]['requisition_preview']['hbg_deposit'], '5000.00')

    def test_portal_requisition_preview_sets_jbl_deposit_to_zero(self):
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.lead_source = 'JAWABU'
        self.farmer.actual_receipts = '7500'
        self.farmer.deposit_paid_hbg = None
        self.farmer.save()
        self.mark_requisition_location_ready()
        payload = {
            'farmer_ids': [str(self.farmer.id)],
            'order_number': 'REQ-JBL-DEPOSIT-1',
            'requisition_date': '2026-07-06',
        }

        response = self.client.post(
            reverse('portal_requisition_preview'), json.dumps(payload),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        preview = response.json()['ready'][0]['requisition_preview']
        self.assertEqual(preview['hbg_deposit'], '')
        self.assertEqual(preview['jbl_deposit'], '0')

    def test_portal_requisition_preview_blocks_missing_customer_no(self):
        self.client.defaults.update(HTTP_X_MINIAPP_MESSAGE_CONTRACT='2', HTTP_X_REQUEST_ID='order-missing-account', HTTP_IDEMPOTENCY_KEY='order-missing-account')
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = ''
        self.farmer.save()
        payload = {
            'farmer_ids': [str(self.farmer.id)],
            'order_number': 'REQ-PREVIEW-2',
            'requisition_date': '2026-07-06',
        }
        response = self.client.post(
            reverse('portal_requisition_preview'),
            json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['ready_count'], 0)
        self.assertEqual(data['blocked_count'], 1)
        self.assertIn('Enter the customer account number.', data['blocked'][0]['missing'])

    def test_order_preview_validation_preserves_actionable_messages(self):
        for index, (overrides, field, code) in enumerate([
            ({'farmer_ids': []}, 'farmer_ids', 'order_selection_required'),
            ({'requisition_date': ''}, 'requisition_date', 'order_date_required'),
            ({'requisition_date': 'not-a-date'}, 'requisition_date', 'order_date_invalid'),
        ]):
            key = f'order-validation-{index}'
            response = self.client.post(reverse('portal_requisition_preview'), json.dumps({
                'farmer_ids': [str(self.farmer.id)], 'order_number': '001',
                'requisition_date': '2026-07-06', **overrides,
            }), content_type='application/json', HTTP_X_MINIAPP_MESSAGE_CONTRACT='2',
                HTTP_X_REQUEST_ID=key, HTTP_IDEMPOTENCY_KEY=key)
            self.assertEqual(response.status_code, 400)
            data = response.json()
            self.assertEqual(data['code'], code)
            self.assertIn(field, data['field_errors'])
            self.assertIn('Select' if field == 'farmer_ids' else 'Choose', data['message'])
            self.assertNotIn('not-a-date', data['message'])

    def test_order_finalization_explains_missing_details_and_template_failures(self):
        from django.core.signing import TimestampSigner
        from django.test import RequestFactory
        from core.api.portal_views import portal_requisition_finalize
        from core.services.requisition import RequisitionTemplateError
        from requisitions.models import OrderSequenceState
        from core.models import RequisitionBatch
        group = GroupSheetConfiguration.objects.create(group_id='test-order-validation', sheet_id='test-sheet', sheet_name='Master Data', workflow={'type': 'jawabu'})
        sequence = OrderSequenceState.objects.create(group_configuration=group, next_number=1)
        self.farmer.final_decision = 'Approved'
        self.farmer.customer_no = '15124'
        self.farmer.imab_created = 'Yes'
        self.farmer.sub_county = 'Kieni'
        self.farmer.village = ''
        self.farmer.save()
        signed = {'user_id': '', 'sequence_id': sequence.pk, 'sequence_revision': sequence.revision,
                  'order_number': 1, 'requisition_date': '2026-07-06', 'farmer_ids': [str(self.farmer.id)],
                  'workflow_revisions': {str(self.farmer.id): self.farmer.workflow_revision}}
        token = TimestampSigner(salt='portal-requisition-finalize').sign(json.dumps(signed))
        request = RequestFactory().post('/api/portal/requisition-queue/finalize/', json.dumps({'preview_token': token}), content_type='application/json')
        with patch('core.api.portal_views._portal_capability_error', return_value=None), patch('core.api.portal_views._portal_farmers_scope_error', return_value=None), patch('core.api.portal_views._portal_request_id', return_value='validation-finalize'), patch('core.services.requisition.generate_requisition_excel') as generate:
            response = portal_requisition_finalize(request)
            data = json.loads(response.content)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(data['code'], 'order_cases_not_ready')
            self.assertIn(self.farmer.customer_name, data['error'])
            self.assertIn('Enter the village.', data['error'])
            generate.assert_not_called()
            self.farmer.village = 'Test village'
            self.farmer.save(update_fields=['village'])
            generate.side_effect = RequisitionTemplateError('Internal template parser detail')
            response = portal_requisition_finalize(request)
            data = json.loads(response.content)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(data['code'], 'order_template_unavailable')
            self.assertIn('Ask IT', data['error'])
            self.assertNotIn('Internal template parser detail', data['error'])
        sequence.refresh_from_db()
        self.assertEqual(sequence.next_number, 1)
        self.assertFalse(RequisitionBatch.objects.exists())

    def test_portal_requisition_preview_blocks_missing_constituency_and_village(self):
        self.client.defaults.update(HTTP_X_MINIAPP_MESSAGE_CONTRACT='2', HTTP_X_REQUEST_ID='order-missing-location', HTTP_IDEMPOTENCY_KEY='order-missing-location')
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.sub_county = ''
        self.farmer.village = ''
        self.farmer.save()
        payload = {
            'farmer_ids': [str(self.farmer.id)],
            'order_number': 'REQ-PREVIEW-LOCATION',
            'requisition_date': '2026-07-06',
        }
        response = self.client.post(
            reverse('portal_requisition_preview'),
            json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['ready_count'], 0)
        self.assertEqual(data['blocked_count'], 1)
        self.assertIn('Enter the constituency.', data['blocked'][0]['missing'])
        self.assertIn('Enter the village.', data['blocked'][0]['missing'])

    def test_new_order_preview_does_not_implicitly_merge_a_shared_display_number(self):
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.save()
        self.mark_requisition_location_ready()
        original = JawabuFarmerMaster.objects.create(customer_name='Existing order member',
            order_number='001', requisition_date=date(2026, 7, 24))
        retained_test_order(original, signed=False)
        response = self.client.post(reverse('portal_requisition_preview'), json.dumps({
            'farmer_ids': [str(self.farmer.pk)], 'order_number': '001', 'requisition_date': '2026-07-24',
        }), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual({row['id'] for row in response.json()['ready']}, {str(self.farmer.pk)})
        self.assertEqual(response.json()['append_batch_id'], '')

    def test_batch_detail_keeps_exact_membership_despite_shared_display_number(self):
        original = self.farmer
        original.order_number = '001'
        original.requisition_date = date(2026, 7, 24)
        original.save()
        extra = JawabuFarmerMaster.objects.create(
            customer_name='Later batch client',
            national_id='99999990',
            primary_phone='254799999990',
            order_number='001',
            requisition_date=date(2026, 7, 24),
            status='active',
        )
        # Simulate a batch row written by the old implementation with only the
        # latest client IDs.
        RequisitionBatch.objects.create(
            order_number='001',
            requisition_date=date(2026, 7, 24),
            farmer_ids=[str(extra.id)],
            farmer_count=1,
        )

        response = self.client.get(reverse('portal_requisition_batch_detail', args=['001']))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {row['id'] for row in response.json()['batch']['farmers']},
            {str(extra.id)},
        )
        self.assertEqual(response.json()['batch']['farmer_count'], 1)

    def test_append_rejects_a_different_order_date_without_assignment(self):
        from requisitions.models import OrderSequenceState
        group = GroupSheetConfiguration.objects.create(group_id='synthetic-order-dates', enabled=True,
            workflow={'type': 'jawabu_homebiogas'})
        OrderSequenceState.objects.create(group_configuration=group, partner='HB', next_number=2)
        original = JawabuFarmerMaster.objects.create(customer_name='Existing member',
            order_number='HB-1', requisition_date=date(2026, 7, 24))
        batch = retained_test_order(original, signed=False)
        batch.group_configuration = group
        batch.save(update_fields=['group_configuration'])
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.save()
        self.mark_requisition_location_ready()
        response = self.client.post(reverse('portal_requisition_preview'), json.dumps({
            'farmer_ids': [str(self.farmer.pk)], 'append_batch_id': str(batch.pk),
            'requisition_date': '2026-07-25',
        }), content_type='application/json')
        self.assertEqual(response.status_code, 409)
        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.order_number, '')
        self.assertIsNone(self.farmer.requisition_date)

    def test_same_date_is_allowed_when_batch_snapshot_has_a_stale_date(self):
        original = self.farmer
        original.final_decision = 'Approved'
        original.imab_created = 'Yes'
        original.customer_no = '15124'
        original.order_number = '001'
        original.requisition_date = date(2026, 7, 24)
        original.save()
        self.mark_requisition_location_ready(original)
        RequisitionBatch.objects.create(
            order_number='001',
            requisition_date=date(2026, 7, 25),
            farmer_ids=[str(original.id)],
            farmer_count=1,
        )

        new_farmer = JawabuFarmerMaster.objects.create(
            customer_name='Same date client',
            national_id='99999990',
            primary_phone='254799999990',
            county='Kiambu',
            branch='Ruiru',
            final_decision='Approved',
            imab_created='Yes',
            customer_no='15125',
            status='active',
        )
        self.mark_requisition_location_ready(new_farmer)
        response = self.client.post(
            reverse('portal_requisition_preview'),
            json.dumps({
                'farmer_ids': [str(new_farmer.id)],
                'order_number': '001',
                'requisition_date': '2026-07-24',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])

    def test_preview_does_not_silently_repair_existing_order_dates(self):
        original = self.farmer
        original.final_decision = 'Approved'
        original.imab_created = 'Yes'
        original.customer_no = '15124'
        original.order_number = '001'
        original.requisition_date = date(2026, 7, 13)
        original.save()
        self.mark_requisition_location_ready(original)

        other = JawabuFarmerMaster.objects.create(
            customer_name='Older inconsistent client',
            national_id='99999990',
            primary_phone='254799999990',
            county='Kiambu',
            branch='Ruiru',
            final_decision='Approved',
            imab_created='Yes',
            customer_no='15125',
            order_number='001',
            requisition_date=date(2026, 7, 27),
            status='active',
        )
        self.mark_requisition_location_ready(other)

        response = self.client.post(
            reverse('portal_requisition_preview'),
            json.dumps({
                'farmer_ids': [str(original.id)],
                'order_number': '001',
                'requisition_date': '2026-07-13',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 409)
        original.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(original.requisition_date, date(2026, 7, 13))
        self.assertEqual(other.requisition_date, date(2026, 7, 27))

    def test_new_order_date_is_independent_of_an_existing_display_number(self):
        self.farmer.final_decision = 'Approved'
        self.farmer.imab_created = 'Yes'
        self.farmer.customer_no = '15124'
        self.farmer.save()
        self.mark_requisition_location_ready()
        original = JawabuFarmerMaster.objects.create(customer_name='Other workspace',
            order_number='001', requisition_date=date(2026, 7, 24))
        response = self.client.post(reverse('portal_requisition_preview'), json.dumps({
            'farmer_ids': [str(self.farmer.pk)], 'order_number': '001', 'requisition_date': '2026-07-25',
        }), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        original.refresh_from_db()
        self.assertEqual(original.requisition_date, date(2026, 7, 24))
        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.order_number, '')

    def test_batch_preview_allows_same_date_for_existing_order(self):
        original = self.farmer
        original.final_decision = 'Approved'
        original.order_number = '001'
        original.requisition_date = date(2026, 7, 24)
        original.save()
        new_farmer = JawabuFarmerMaster.objects.create(
            customer_name='Same assignment date client',
            national_id='99999991',
            primary_phone='254799999991',
            final_decision='Approved',
            status='active',
        )

        response = self.client.post(
            reverse('portal_requisition_preview'),
            json.dumps({'farmer_ids': [str(new_farmer.id)], 'order_number': '001', 'requisition_date': '2026-07-24'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        new_farmer.refresh_from_db()
        self.assertEqual(new_farmer.order_number, '')
        self.assertIsNone(new_farmer.requisition_date)

    def test_retired_workbook_routes_require_preview_and_finalize_without_writing(self):
        before = self.farmer.workflow_revision
        with patch('core.services.requisition.generate_requisition_excel') as generate:
            for route in ('portal_requisition_generate', 'portal_requisition_workbook_preview'):
                with self.subTest(route=route):
                    response = self.client.post(reverse(route), json.dumps({
                        'farmer_ids': [str(self.farmer.pk)], 'order_number': 'synthetic-order',
                        'requisition_date': '2026-07-24',
                    }), content_type='application/json')
                    self.assertEqual(response.status_code, 426)
                    self.assertFalse(response.json()['ok'])
            generate.assert_not_called()
        self.assertFalse(RequisitionBatch.objects.exists())
        self.farmer.refresh_from_db()
        self.assertEqual(self.farmer.workflow_revision, before)
        self.assertEqual(self.farmer.order_number, '')



    @patch('core.services.order_approval.GoogleDriveMediaStorage')
    def test_requisition_batch_retry_uploads_stored_workbook(self, mock_storage):
        batch = RequisitionBatch.objects.create(
            order_number='REQ-RETRY-SUCCESS',
            filename='JBL_Requisition_Form_REQ-RETRY-SUCCESS_v1.xlsx',
            file_content=b'previous-xlsx',
            drive_upload_error='Drive upload failed; retry required.',
            drive_sync_attempts=1,
            farmer_ids=[str(self.farmer.id)],
            farmer_count=1,
        )
        mock_storage.return_value.upload.return_value = (
            'retry-drive-id', 'https://drive.test/retried-order',
        )

        response = self.client.post(
            reverse('portal_requisition_batch_retry_sync', args=[batch.order_number]),
        )

        self.assertEqual(response.status_code, 200)
        batch.refresh_from_db()
        self.assertEqual(batch.drive_file_id, 'retry-drive-id')
        self.assertEqual(batch.drive_url, 'https://drive.test/retried-order')
        self.assertEqual(batch.drive_upload_error, '')
        self.assertEqual(batch.drive_sync_attempts, 2)
        self.assertIn('_retry2.xlsx', batch.filename)

    @override_settings(REQUIRE_MINIAPP_IDEMPOTENCY_KEY=True)
    def test_portal_requisition_batch_detail_and_download(self):
        self.farmer.order_number = 'REQ-DETAIL-1'
        self.farmer.requisition_date = date(2026, 7, 6)
        self.farmer.final_decision = 'Approved'
        self.farmer.save()
        RequisitionBatch.objects.create(
            order_number='REQ-DETAIL-1',
            requisition_date=date(2026, 7, 6),
            filename='JBL_Requisition_Form_REQ-DETAIL-1.xlsx',
            file_content=b'xlsx-bytes',
            farmer_ids=[str(self.farmer.id)],
            farmer_count=1,
        )

        detail = self.client.get(reverse('portal_requisition_batch_detail', args=['REQ-DETAIL-1']))
        self.assertEqual(detail.status_code, 200)
        detail_data = detail.json()
        self.assertTrue(detail_data['ok'])
        self.assertEqual(detail_data['batch']['order_number'], 'REQ-DETAIL-1')
        self.assertEqual(len(detail_data['batch']['farmers']), 1)

        self.assertEqual(detail_data['batch']['drive_sync_status'], 'not_requested')

        download = self.client.get(reverse('portal_requisition_batch_download', args=['REQ-DETAIL-1']))
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, b'xlsx-bytes')




    def test_order_selection_rejects_revision_changed_during_case_inspection(self):
        farmer = self.farmer
        selected_revision = farmer.workflow_revision
        JawabuFarmerMaster.objects.filter(pk=farmer.pk).update(workflow_revision=selected_revision + 1)
        with self.assertRaises(WorkflowRevisionConflict):
            assign_order(farmer, order_number='SYNTHETIC-ORDER', requisition_date=date(2026, 9, 14),
                         sender='Synthetic Operations', expected_revision=selected_revision)
        farmer.refresh_from_db()
        self.assertEqual(farmer.order_number, '')
        self.assertFalse(farmer.pipeline_events.filter(action='order_assigned').exists())

    def test_portal_requisition_batches(self):
        """Verify that the requisition batches view correctly lists unique batches."""
        self.farmer.credit_decision = 'Approved'
        self.farmer.order_number = 'BATCH-ORDER-123'
        self.farmer.requisition_date = date(2026, 7, 7)
        self.farmer.save()

        url = reverse('portal_requisition_batches')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['ok'])
        self.assertEqual(len(data['batches']), 1)
        self.assertEqual(data['batches'][0]['order_number'], 'BATCH-ORDER-123')
        self.assertEqual(data['batches'][0]['farmer_count'], 1)
        self.assertEqual(data['batches'][0]['farmers'][0]['id'], str(self.farmer.id))

    def test_fca_officer_extraction_and_db_upsert(self):
        """Verify extract_officer parses headers and sync_fcaup_records_to_master_data upserts DB."""
        from core.services.fca import extract_officer, sync_fcaup_records_to_master_data
        from core.models import FcaImportRecord, JawabuFarmerMaster
        from unittest.mock import patch

        # 1. Test extract_officer
        mock_rows = [
            (1, ['', 'Field Officer / BRO:', 'Officer John', '']),
            (2, ['', 'HUB:', 'Nyeri', '']),
        ]
        officer = extract_officer(mock_rows)
        self.assertEqual(officer, 'Officer John')

        # 2. Test DB Upsert
        # Create a database record for farmer to match by phone
        db_farmer = JawabuFarmerMaster.objects.create(
            customer_name='JOHN SMITH',
            primary_phone='+254712345678',
            status='active',
        )

        # Create standard test config for GroupSheetConfiguration
        config = GroupSheetConfiguration.objects.create(
            group_id='-1003701615384',
            sheet_id='1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
            sheet_name='Master Data',
            enabled=True,
            workflow={
                'type': 'jawabu',
                'master_sync_enabled': True,
                'master_sheet_id': '1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
                'master_sheet_name': 'Master Data',
                'fca_master_header_row': 3,
                'fca_master_data_start_row': 5,
            },
        )

        # Create FcaImportRecord simulating a review batch commit
        record = FcaImportRecord.objects.create(
            group_id=config.group_id,
            customer_name='JOHN SMITH',
            primary_phone='+254712345678',
            fca_visit_date=date(2026, 7, 5),
            fca_decision='Approved',
            fca_comment='A comment',
            import_status='pending',
            parsed_fields={
                'jbl_officer': 'Officer John',
                'id_number': '',
                'primary_phone': '254712345678',
            }
        )

        with patch('core.services.sheets.GoogleSheetsService.get_instance') as mock_sheets:
            from core.tests import FakeMasterDataSheet, FakeJawabuService
            headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Jawabu Visit Date', 'Jawabu Comment After visit', 'Additional Comments', 'JBL BRO']
            fake_sheet = FakeMasterDataSheet(headers, [
                '1', 'JOHN SMITH', '', '254712345678', '', '', '', ''
            ])
            mock_sheets.return_value = FakeJawabuService(fake_sheet)

            res = sync_fcaup_records_to_master_data(config, [record])
            self.assertEqual(res['updated'], 1)

        # Check that the database record got updated (DB consistency check)
        db_farmer.refresh_from_db()
        self.assertEqual(db_farmer.jbl_officer, 'Officer John')
        self.assertEqual(db_farmer.jbl_visit_status, 'Approved')
        self.assertEqual(db_farmer.jbl_visit_comment, 'A comment')
        self.assertEqual(db_farmer.jbl_visit_date, date(2026, 7, 5))
        self.assertEqual(db_farmer.case_comments.count(), 1)
        comment = db_farmer.case_comments.get()
        self.assertEqual(comment.comment, 'A comment')
        self.assertEqual(comment.role_label, 'JBL Officer')

    @override_settings(INVOICE_UPLOAD_MAX_FILE_SIZE_MB=1)
    def test_invoice_upload_rejects_file_over_configured_limit(self):
        from core.api.portal_views import portal_upload_batch_invoices

        self.farmer.order_number = 'B-1234'
        self.farmer.save(update_fields=['order_number'])
        retained_test_order(self.farmer)
        request = RequestFactory().post(
            '/api/portal/requisition-batches/upload-invoices/',
            {
                'order_number': 'B-1234',
                'file': SimpleUploadedFile('invoices.pdf', b'x' * (1024 * 1024 + 1), content_type='application/pdf'),
            },
        )

        response = portal_upload_batch_invoices(request)
        payload = json.loads(response.content.decode('utf-8'))

        self.assertEqual(response.status_code, 413)
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['max_file_size_mb'], 1)
        self.assertIn('too large', payload['error'])

    @patch('core.services.invoice_parser.match_and_update_invoices')
    @patch('core.services.invoice_parser.parse_invoice_pdf_bytes')
    @patch('core.services.order_approval.GoogleDriveMediaStorage')
    def test_invoice_upload_updates_requisition_batch_status(self, mock_storage, mock_parse_pdf, mock_match):
        from core.api.portal_views import portal_upload_batch_invoices

        mock_storage.return_value.upload.return_value = ('drive-id', 'https://drive.test/invoices')
        mock_parse_pdf.return_value = ([{
            'page': 1,
            'invoice_no': 'INV-1',
            'customer_name': self.farmer.customer_name,
            'customer_id': self.farmer.national_id,
            'customer_phone': self.farmer.primary_phone,
            'invoice_amount': '54000',
        }], 1)
        self.farmer.order_number = 'B-1234'
        self.farmer.save(update_fields=['order_number'])
        RequisitionBatch.objects.create(
            order_number='B-1234',
            farmer_ids=[str(self.farmer.id)],
            farmer_count=1,
            filename='JBL_Requisition_Form_B-1234.xlsx',
            file_content=b'xlsx-bytes',
        )

        def mark_invoice(order_number, pdf_bytes):
            self.farmer.invoice_number = 'INV-1'
            self.farmer.save(update_fields=['invoice_number'])
            return {
                'ok': True,
                'order_number': order_number,
                'total_parsed': 1,
                'matched_count': 1,
                'candidate_count': 1,
                'results': [{
                    'status': 'Matched',
                    'invoice_no': 'INV-1',
                    'matched_farmer_id': str(self.farmer.id),
                    'matched_order_number': order_number,
                    'customer_name': self.farmer.customer_name,
                }],
            }

        mock_match.side_effect = mark_invoice
        request = RequestFactory().post(
            '/api/portal/requisition-batches/upload-invoices/',
            {
                'order_number': 'B-1234',
                'file': SimpleUploadedFile('invoices.pdf', b'%PDF-1.4', content_type='application/pdf'),
            },
        )

        response = portal_upload_batch_invoices(request)
        payload = json.loads(response.content.decode('utf-8'))
        batch = RequisitionBatch.objects.get(order_number='B-1234')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload['ok'])
        self.assertEqual(batch.status, 'needs_review')
        self.assertTrue(payload['requires_confirmation'])
        self.assertEqual(batch.invoice_summary['last_invoice_upload_status'], 'parsed')
        self.assertEqual(batch.invoice_summary['pending_invoice_count'], 1)
        self.assertEqual(batch.last_invoice_result['invoice_batch_status'], 'parsed')

    @patch('core.services.invoice_parser.PdfReader')
    @patch('core.services.invoice_parser.reserve_farmer_publication')
    def test_invoice_matching_updates_farmer_and_reserves_register_publication(self, mock_reserve_publication, mock_pdf_reader):
        from decimal import Decimal
        from core.services.invoice_parser import match_and_update_invoices
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        # Setup mock sheet service
        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Invoice Number', 'Invoice Date', 'Invoice Amount', 'Discount', 'Payment', 'Balance Due']
        fake_sheet = FakeMasterDataSheet(headers, [
            '1', 'DAVID MUGAMBI', '23215888', '254712345678', '', '', '', '', '', ''
        ])

        # Create standard test config for GroupSheetConfiguration
        config = GroupSheetConfiguration.objects.create(
            group_id='-1003701615384',
            sheet_id='1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
            sheet_name='Master Data',
            enabled=True,
            workflow={
                'type': 'jawabu',
                'master_sync_enabled': True,
                'master_sheet_id': '1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
                'master_sheet_name': 'Master Data',
                'master_header_row': 3,
                'master_data_start_row': 5,
            },
        )

        # Setup a farmer record with order_number = 'B-1234'
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='DAVID MUGAMBI',
            national_id='23215888',
            primary_phone='+254712345678',
            order_number='B-1234',
            status='active'
        )

        # Setup mock PDF pages â€” stacked format (label then value on next line)
        retained_test_order(farmer)
        mock_page = MagicMock()
        mock_page.extract_text.return_value = (
            "HOMEBIOGAS VENTURES LIMITED\n"
            "BILL TO\n"
            "DAVID MUGAMBI\n"
            "23215888\n"
            "0712345678\n"
            "DUE DATE\n"
            "INV-2026-999\n"
            "15-Jun-2026\n"
            "Terms\n"
            "15-Jun-2026\n"
            "DESCRIPTION\n"
            "HomeBiogas 2.0 System\n"
            "SERIAL NUMBER\n"
            "HB20-100223\n"
            "QTY\n"
            "1\n"
            "RATE\n"
            "KES 89,900.00\n"
            "AMOUNT\n"
            "KES 89,900.00\n"
            "SUBTOTAL\n"
            "KES 89,900.00\n"
            "DISCOUNT\n"
            "KES 5,000.00\n"
            "TOTAL\n"
            "KES 84,900.00\n"
            "PAYMENT\n"
            "KES 10,000.00\n"
            "BALANCE DUE\n"
            "KES 74,900.00\n"
        )
        mock_pdf_reader.return_value.pages = [mock_page]

        # Process the invoices
        res = match_and_update_invoices('B-1234', b'dummy_pdf_bytes')
        
        self.assertTrue(res['ok'])
        self.assertEqual(res['matched_count'], 1)
        self.assertEqual(res['total_parsed'], 1)
        self.assertEqual(res['results'][0]['status'], 'Matched')

        # Check DB updates
        farmer.refresh_from_db()
        self.assertEqual(farmer.invoice_number, 'INV-2026-999')
        self.assertEqual(farmer.invoice_date, date(2026, 6, 15))
        self.assertEqual(farmer.invoice_amount, Decimal('89900.00'))
        self.assertEqual(farmer.discount, Decimal('5000.00'))
        self.assertEqual(farmer.payment, Decimal('10000.00'))
        self.assertEqual(farmer.deposit_paid_hbg, Decimal('10000.00'))
        self.assertEqual(farmer.balance_due, Decimal('74900.00'))

        # The invoice transaction is canonical locally.  Google Sheets is a
        # separately retried operational register publication.
        mock_reserve_publication.assert_called_once()

    @patch('core.services.invoice_parser.PdfReader')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_invoice_inline_format_real_pdf_layout(self, mock_get_sheets, mock_pdf_reader):
        """Regression test: parse the real #076.pdf inline-label format."""
        from decimal import Decimal
        from core.services.invoice_parser import match_and_update_invoices
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Invoice Number', 'Invoice Date', 'Invoice Amount', 'Discount', 'Payment', 'Balance Due']
        fake_sheet = FakeMasterDataSheet(headers, [
            '1', 'ALICEBETTY KIMOTHO', '2476584', '254721929868', '', '', '', '', '', ''
        ])
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        GroupSheetConfiguration.objects.create(
            group_id='-1003701615384',
            sheet_id='1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
            sheet_name='Master Data',
            enabled=True,
            workflow={
                'type': 'jawabu',
                'master_sync_enabled': True,
                'master_sheet_id': '1VFRZgbux8crsjAvH7Cn-F5NZdG-dz3E2aB2vhJV_0hg',
                'master_sheet_name': 'Master Data',
                'master_header_row': 3,
                'master_data_start_row': 5,
            },
        )

        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Alicebetty Kimotho',
            national_id='2476584',
            primary_phone='+254721929868',
            order_number='076',
            status='active'
        )

        # Inline format â€” matches actual #076.pdf output
        retained_test_order(farmer)
        mock_page = MagicMock()
        mock_page.extract_text.return_value = (
            "Page 1 of 1\n"
            "HOMEBIOGAS VENTURES LIMITED\n"
            "P.O Box 11500\n"
            "Kiambu, Kenya  900 KE\n"
            "+254797878853\n"
            "hbg.kenya@homebiogas.com\n"
            "Govt. UID P052063409Q\n"
            "INVOICE\n"
            "BILL TO\n"
            "Alicebetty Kimotho\n"
            "+254721929868\n"
            "2476584\n"
            "Kenya\n"
            "INVOICE 9505\n"
            "DATE 16/03/2026\n"
            "TERMS Net 30\n"
            "DUE DATE 15/04/2026\n"
            "DESCRIPTION SERIAL NUMBER QTY RATE AMOUNT\n"
            "HBG Complete Farmer's System 1106112511402 1 54,000.00 54,000.00\n"
            "We appreciate your business. SUBTOTAL 54,000.00\n"
            "DISCOUNT -3,000.00\n"
            "TOTAL 51,000.00\n"
            "PAYMENT 5,000.00\n"
            "BALANCE DUE KES 46,000.00\n"
        )
        mock_pdf_reader.return_value.pages = [mock_page]
        from core.services.invoice_parser import parse_invoice_text
        parsed = parse_invoice_text(mock_page.extract_text.return_value, 1)
        self.assertEqual(parsed['balance_due'], '46,000.00')
        self.assertEqual(parsed['calculated_balance_due'], '46000.00')
        self.assertEqual(parsed['discount'], '3000.00')
        self.assertEqual(parsed['balance_due_check'], 'OK')
        res = match_and_update_invoices('076', b'dummy')
        self.assertTrue(res['ok'], msg=str(res))
        self.assertEqual(res['matched_count'], 1)
        self.assertEqual(res['results'][0]['status'], 'Matched')

        farmer.refresh_from_db()
        self.assertEqual(farmer.invoice_number, '9505')
        self.assertEqual(farmer.invoice_amount, Decimal('54000.00'))
        self.assertEqual(farmer.discount, Decimal('3000.00'))
        self.assertEqual(farmer.payment, Decimal('5000.00'))
        self.assertEqual(farmer.deposit_paid_hbg, Decimal('5000.00'))
        self.assertEqual(farmer.balance_due, Decimal('46000.00'))

    @patch('core.services.invoice_parser.PdfReader')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_invoice_duplicate_identifier_is_not_auto_matched(self, mock_get_sheets, mock_pdf_reader):
        from core.services.invoice_parser import match_and_update_invoices
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Invoice Number']
        fake_sheet = FakeMasterDataSheet(headers, [])
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        GroupSheetConfiguration.objects.create(
            group_id='-1003701615384',
            sheet_id='sheet',
            sheet_name='Master Data',
            enabled=True,
            workflow={
                'type': 'jawabu',
                'master_sync_enabled': True,
                'master_sheet_id': 'sheet',
                'master_sheet_name': 'Master Data',
            },
        )
        first = JawabuFarmerMaster.objects.create(
            customer_name='ALICEBETTY KIMOTHO',
            national_id='2476584',
            primary_phone='254700000001',
            order_number='076',
            status='active',
        )
        second = JawabuFarmerMaster.objects.create(
            customer_name='ALICEBETTY KIMOTHO',
            national_id='2476584',
            primary_phone='254700000002',
            order_number='076',
            status='active',
        )

        retained_test_order(first, second)
        mock_page = MagicMock()
        mock_page.extract_text.return_value = (
            "Page 1 of 1\n"
            "HOMEBIOGAS VENTURES LIMITED\n"
            "BILL TO\n"
            "Alicebetty Kimotho\n"
            "2476584\n"
            "Kenya\n"
            "INVOICE 9505\n"
            "DATE 16/03/2026\n"
            "TOTAL 51,000.00\n"
            "PAYMENT 5,000.00\n"
            "BALANCE DUE KES 46,000.00\n"
        )
        mock_pdf_reader.return_value.pages = [mock_page]
        from core.services.invoice_parser import parse_invoice_text
        parsed = parse_invoice_text(mock_page.extract_text.return_value, 1)
        self.assertEqual(parsed['balance_due'], '46,000.00')
        self.assertEqual(parsed['calculated_balance_due'], '46000.00')
        self.assertEqual(parsed['balance_due_check'], 'OK')

        res = match_and_update_invoices('076', b'dummy')

        self.assertFalse(res['ok'], msg=str(res))
        self.assertEqual(res['matched_count'], 0)
        self.assertEqual(res['results'][0]['status'], 'Ambiguous')
        self.assertIn('Multiple farmers matched by National ID', res['results'][0]['reason'])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.invoice_number, '')
        self.assertEqual(second.invoice_number, '')


    @patch('core.services.invoice_parser.PdfReader')
    @patch('core.services.sheets.GoogleSheetsService.get_instance')
    def test_invoice_register_failure_does_not_roll_back_canonical_invoice(self, mock_get_sheets, mock_pdf_reader):
        from decimal import Decimal
        from core.services.invoice_parser import match_and_update_invoices
        from core.tests import FakeMasterDataSheet, FakeJawabuService

        headers = ['No.', 'Customer Name', 'National ID', 'Primary Phone', 'Invoice Number']
        fake_sheet = FakeMasterDataSheet(headers, [])
        mock_get_sheets.return_value = FakeJawabuService(fake_sheet)

        GroupSheetConfiguration.objects.create(
            group_id='-1003701615384',
            sheet_id='sheet',
            sheet_name='Master Data',
            enabled=True,
            workflow={
                'type': 'jawabu',
                'master_sync_enabled': True,
                'master_sheet_id': 'sheet',
                'master_sheet_name': 'Master Data',
                'master_header_row': 3,
                'master_data_start_row': 5,
            },
        )
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='ALICEBETTY KIMOTHO',
            national_id='2476584',
            primary_phone='254721929868',
            order_number='076',
            status='active',
        )

        retained_test_order(farmer)
        mock_page = MagicMock()
        mock_page.extract_text.return_value = (
            "Page 1 of 1\n"
            "HOMEBIOGAS VENTURES LIMITED\n"
            "BILL TO\n"
            "Alicebetty Kimotho\n"
            "+254721929868\n"
            "2476584\n"
            "Kenya\n"
            "INVOICE 9505\n"
            "DATE 16/03/2026\n"
            "TOTAL 51,000.00\n"
            "PAYMENT 5,000.00\n"
            "BALANCE DUE KES 46,000.00\n"
        )
        mock_pdf_reader.return_value.pages = [mock_page]
        from core.services.invoice_parser import parse_invoice_text
        parsed = parse_invoice_text(mock_page.extract_text.return_value, 1)
        self.assertEqual(parsed['balance_due'], '46,000.00')
        self.assertEqual(parsed['calculated_balance_due'], '46000.00')
        self.assertEqual(parsed['balance_due_check'], 'OK')

        res = match_and_update_invoices('076', b'dummy')

        self.assertTrue(res['ok'], msg=str(res))
        self.assertEqual(res['matched_count'], 1)
        self.assertEqual(res['results'][0]['status'], 'Matched')
        farmer.refresh_from_db()
        self.assertEqual(farmer.invoice_number, '9505')
        self.assertEqual(farmer.invoice_date, date(2026, 3, 16))
        self.assertEqual(farmer.invoice_amount, Decimal('51000.00'))

    @patch('core.services.invoice_parser.PdfReader')
    def test_invoice_unmatched_reports_possible_match_outside_selected_order(self, mock_pdf_reader):
        from core.services.invoice_parser import match_and_update_invoices

        farmer = JawabuFarmerMaster.objects.create(
            customer_name='ALICEBETTY KIMOTHO',
            national_id='2476584',
            primary_phone='254721929868',
            order_number='OTHER-ORDER',
            status='active',
        )

        mock_page = MagicMock()
        mock_page.extract_text.return_value = (
            "Page 1 of 1\n"
            "HOMEBIOGAS VENTURES LIMITED\n"
            "BILL TO\n"
            "Alicebetty Kimotho\n"
            "+254721929868\n"
            "2476584\n"
            "Kenya\n"
            "INVOICE 9505\n"
            "DATE 16/03/2026\n"
            "TOTAL 51,000.00\n"
            "PAYMENT 5,000.00\n"
            "BALANCE DUE KES 46,000.00\n"
        )
        mock_pdf_reader.return_value.pages = [mock_page]

        res = match_and_update_invoices('SELECTED-ORDER', b'dummy')

        self.assertFalse(res['ok'], msg=str(res))
        self.assertEqual(res['matched_count'], 0)
        self.assertEqual(res['candidate_count'], 0)
        self.assertEqual(res['results'][0]['status'], 'Unmatched')
        self.assertIn('outside the selected batch/order', res['results'][0]['reason'])
        self.assertEqual(res['results'][0]['parsed_national_id'], '2476584')
        self.assertEqual(res['results'][0]['outside_batch_matches'][0]['farmer_id'], str(farmer.id))
        self.assertEqual(res['results'][0]['outside_batch_matches'][0]['order_number'], 'OTHER-ORDER')

    def test_invoice_parser_handles_glued_pdf_labels_from_render_log(self):
        from core.services.invoice_parser import parse_invoice_text

        text = (
            "Page 1 of 1HOMEBIOGAS VENTURES LIMITED "
            "P.O Box 11500 Kiambu, Kenya 900 KE +254797878853 "
            "hbg.kenya@homebiogas.com Govt. UID P052063409Q INVOICE "
            "BILL TO Peter Gitahi Karuba +254726682896 22181007 KenyaINVOICE 10029 "
            "DATE 20/05/2026 TERMS Net 30 DUE DATE 19/06/2026 "
            "DESCRIPTION SERIAL NUMBER QTY RATE AMOUNT "
            "HBG Complete Farmer's System 1106112511402 1 54,000.00 54,000.00 "
            "We appreciate your business and look forward to serving you again. SUBTOTAL 54,000.00 "
            "DISCOUNT -3,000.00 TOTAL 51,000.00 PAYMENT 5,000.00 BALANCE DUE KES 46,000.00"
        )

        parsed = parse_invoice_text(text, 1)

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed['invoice_no'], '10029')
        self.assertEqual(parsed['customer_name'], 'Peter Gitahi Karuba')
        self.assertEqual(parsed['customer_phone'], '+254726682896')
        self.assertEqual(parsed['customer_id'], '22181007')
        self.assertEqual(parsed['invoice_amount'], '54,000.00')
        self.assertEqual(parsed['total_after_discount'], '51,000.00')
        self.assertEqual(parsed['discount'], '3000.00')
        self.assertEqual(parsed['balance_due'], '46,000.00')
        self.assertEqual(parsed['balance_due_check'], 'OK')

    def test_invoice_parser_keeps_labelled_order_reference_out_of_customer_identity(self):
        from core.services.invoice_parser import order_reference_mismatch, parse_invoice_text

        text = (
            "Page 1 of 1\n"
            "HOMEBIOGAS VENTURES LIMITED\n"
            "BILL TO\n"
            "CAROLINE NKATHA GITARI Order No. 076\n"
            "+254721929868\n"
            "2476584 Order 076\n"
            "Kenya\n"
            "INVOICE 10031 Order 076\n"
            "DATE 16/03/2026\n"
            "TOTAL 51,000.00\n"
            "PAYMENT 5,000.00\n"
            "BALANCE DUE KES 46,000.00\n"
        )

        parsed = parse_invoice_text(text, 1)

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed['invoice_no'], '10031')
        self.assertEqual(parsed['order_reference'], '076')
        self.assertEqual(parsed['customer_name'], 'CAROLINE NKATHA GITARI')
        self.assertEqual(parsed['customer_phone'], '+254721929868')
        self.assertEqual(parsed['customer_id'], '2476584')
        self.assertEqual(
            order_reference_mismatch(parsed['order_reference'], '077')['expected_order_number'],
            '077',
        )
        self.assertIsNone(order_reference_mismatch(parsed['order_reference'], '76'))


class JawabuIntegrityRulesTests(TestCase):
    def test_identity_lock_uses_exists_for_historical_phone_without_distinct(self):
        from core.services.jawabu_identity import _locked_identity_matches

        customer = JawabuCustomer.objects.create(
            national_id='12345678', primary_phone='254712345678', identity_enforced=True,
        )
        JawabuCustomerPhoneHistory.objects.create(
            customer=customer, phone='254700000999', source='test', is_current=False,
        )
        with CaptureQueriesContext(connection) as queries:
            matches = _locked_identity_matches('', '254700000999')

        self.assertEqual(matches, [customer])
        matching_queries = [
            item['sql'].upper() for item in queries.captured_queries
            if 'SELECT' in item['sql'].upper()
            and 'CORE_JAWABUCUSTOMER' in item['sql'].upper()
            and 'EXISTS' in item['sql'].upper()
        ]
        self.assertTrue(matching_queries)
        self.assertTrue(all('DISTINCT' not in sql for sql in matching_queries))

    def test_additional_unit_reuses_customer_and_allocates_next_number(self):
        from core.services.jawabu_identity import resolve_application_identity

        cleaned = {'national_id': '12345678', 'primary_phone': '254712345678'}
        customer, unit, _existing = resolve_application_identity(cleaned)
        self.assertEqual(unit, 1)
        first = JawabuFarmerMaster.objects.create(
            customer=customer,
            unit_number=unit,
            national_id='12345678',
            primary_phone='254712345678',
        )
        same_customer, second_unit, second_existing = resolve_application_identity(
            cleaned,
            action='create_additional_unit',
        )
        self.assertEqual(same_customer, customer)
        self.assertEqual(second_unit, 2)
        self.assertIsNone(second_existing)
        self.assertEqual(first.unit_number, 1)

    def test_additional_unit_requires_reason_and_does_not_overwrite_first_unit(self):
        from core.services.jawabu_master import upsert_farmer

        base = {
            'source': 'test',
            'source_name': 'test.csv',
            'source_row_number': 1,
            'source_fingerprint': 'repeat-unit-source',
            'customer_name': 'Repeat Client',
            'national_id': '12345678',
            'primary_phone': '254712345678',
            'sign_date': '24-June-2026',
            'duplicate_key': 'repeat-client-key',
            'status': 'active',
        }
        first_created, _ = upsert_farmer({**base, 'application_action': 'update_existing'})
        self.assertTrue(first_created)
        first = JawabuFarmerMaster.objects.get(duplicate_key='repeat-client-key')
        self.assertEqual(first.jbl_visit_status, 'JBL to Schedule Visit')
        self.assertTrue(first.pipeline_events.filter(action='jbl_visit_scheduled').exists())

        with self.assertRaisesMessage(ValueError, 'Additional Unit Reason is required'):
            upsert_farmer({
                **base,
                'source_row_number': 2,
                'source_fingerprint': 'repeat-unit-source-2',
                'application_action': 'create_additional_unit',
            })

        second_created, _ = upsert_farmer({
            **base,
            'source_row_number': 2,
            'source_fingerprint': 'repeat-unit-source-2',
            'application_action': 'create_additional_unit',
            'additional_unit_reason': 'Customer requested a second installation.',
        })
        units = list(JawabuFarmerMaster.objects.order_by('unit_number').values_list('unit_number', flat=True))
        self.assertTrue(second_created)
        self.assertEqual(units, [1, 2])

    def test_jbl_schedule_backfill_is_previewed_then_reverted_safely(self):
        candidate = JawabuFarmerMaster.objects.create(
            customer_name='Historical HBG Visit', national_id='12345679',
            primary_phone='254712345679', sign_date='24-June-2026', status='active',
        )
        already_visited = JawabuFarmerMaster.objects.create(
            customer_name='Already Visited', national_id='12345670',
            primary_phone='254712345670', sign_date='24-June-2026',
            jbl_visit_date=date(2026, 6, 25), jbl_visit_status='Approved', status='active',
        )
        preview = StringIO()
        call_command('backfill_jbl_schedule_status', stdout=preview)
        candidate.refresh_from_db()
        self.assertEqual(candidate.jbl_visit_status, '')
        self.assertIn('Dry run only', preview.getvalue())

        call_command('backfill_jbl_schedule_status', '--apply', '--run-id', 'test-schedule-run')
        candidate.refresh_from_db()
        already_visited.refresh_from_db()
        self.assertEqual(candidate.jbl_visit_status, 'JBL to Schedule Visit')
        self.assertEqual(already_visited.jbl_visit_status, 'Approved')
        self.assertTrue(candidate.pipeline_events.filter(
            action='jbl_visit_schedule_backfilled', metadata__backfill_run='test-schedule-run',
        ).exists())

        call_command('backfill_jbl_schedule_status', '--apply', '--revert-run', 'test-schedule-run')
        candidate.refresh_from_db()
        self.assertEqual(candidate.jbl_visit_status, '')

    def test_reappraisal_starts_on_the_configured_due_date(self):
        from core.services.jawabu_pipeline import is_reappraisal_required

        farmer = JawabuFarmerMaster(deferred_until=timezone.localdate() + timedelta(days=1))
        self.assertFalse(is_reappraisal_required(farmer, today=timezone.localdate()))
        self.assertTrue(is_reappraisal_required(farmer, today=farmer.deferred_until))

    @patch('core.services.invoice_parser.reserve_farmer_publication', return_value=[])
    def test_invoice_batch_does_not_update_farmer_until_whole_batch_confirmed(self, _publication):
        from core.services.invoice_parser import confirm_invoice_batch

        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Draft Customer',
            order_number='ORDER-1',
        )
        retained_test_order(farmer)
        batch = InvoiceUploadBatch.objects.create(
            order_number='ORDER-1',
            status='awaiting_confirmation',
            total_parsed=1,
        )
        ParsedInvoice.objects.create(
            batch=batch,
            status='draft',
            invoice_no='INV-1',
            invoice_date=date(2026, 7, 24),
            proposed_farmer=farmer,
            proposed_order_number='ORDER-1',
            invoice_amount='54000.00',
        )
        farmer.refresh_from_db()
        self.assertEqual(farmer.invoice_number, '')
        confirm_invoice_batch(batch, actor='tester')
        farmer.refresh_from_db()
        batch.refresh_from_db()
        self.assertEqual(farmer.invoice_number, 'INV-1')
        self.assertEqual(batch.status, 'matched')
        self.assertEqual(batch.sync_status, 'pending')


class JawabuCase360Tests(TestCase):
    def test_household_relationship_is_visible_from_both_linked_applicants(self):
        from core.models import JawabuCustomer, JawabuHouseholdRelationship, JawabuRelatedPerson
        from core.services.jawabu_case360 import serialize_case360

        first_customer = JawabuCustomer.objects.create(national_id='11112222', customer_no='C-1')
        second_customer = JawabuCustomer.objects.create(national_id='33334444', customer_no='C-2')
        first = JawabuFarmerMaster.objects.create(
            customer=first_customer, customer_name='First Applicant', national_id='11112222',
        )
        second = JawabuFarmerMaster.objects.create(
            customer=second_customer, customer_name='Second Applicant', national_id='33334444',
        )
        person = JawabuRelatedPerson.objects.create(
            linked_customer=second_customer, full_name='Second Applicant', national_id='33334444',
        )
        relationship = JawabuHouseholdRelationship.objects.create(
            farmer=first, related_person=person, relationship_type='spouse',
            attestation_note='Confirmed spouse.', evidence_reference='invoice:test',
            confirmed_by='Operations',
        )

        outgoing = serialize_case360(first)['household_relationships']
        incoming = serialize_case360(second)['household_relationships']

        self.assertEqual(outgoing[0]['id'], str(relationship.id))
        self.assertEqual(outgoing[0]['direction'], 'from_applicant')
        self.assertEqual(incoming[0]['id'], str(relationship.id))
        self.assertEqual(incoming[0]['direction'], 'to_applicant')
        self.assertEqual(incoming[0]['linked_application_id'], str(first.id))

    def test_case360_data_migration_is_idempotent(self):
        import importlib
        from django.apps import apps

        migration = importlib.import_module('core.migrations.0053_initialize_jawabu_case360')
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Legacy Customer', sign_date='24-June-2026', actual_receipts='KES 5,000',
        )

        migration.initialize_case360(apps, None)
        migration.initialize_case360(apps, None)
        farmer.refresh_from_db()

        self.assertEqual(str(farmer.deposit_paid_hbg), '5000.00')
        self.assertEqual(farmer.hbg_visit_date.isoformat(), '2026-06-24')
        self.assertEqual(
            farmer.pipeline_events.filter(action='tracking_started', source='migration').count(),
            1,
        )

    def test_tat_excludes_formal_deferral_minutes(self):
        from core.services.jawabu_case360 import calculate_case_tat, record_pipeline_event

        farmer = JawabuFarmerMaster.objects.create(customer_name='Timeline Customer')
        start = timezone.now() - timedelta(hours=3)
        record_pipeline_event(farmer, action='application_imported', stage_key='intake', occurred_at=start)
        record_pipeline_event(farmer, action='deferral_started', stage_key='jbl_visit', occurred_at=start + timedelta(minutes=30))
        record_pipeline_event(farmer, action='deferral_ended', stage_key='jbl_visit', occurred_at=start + timedelta(minutes=90))
        record_pipeline_event(farmer, action='jbl_visit_completed', stage_key='jbl_visit', occurred_at=start + timedelta(minutes=120))

        tat = calculate_case_tat(farmer, now=start + timedelta(minutes=180))

        self.assertEqual(tat['stages'][1]['minutes'], '60.00')
        self.assertEqual(tat['stages'][1]['elapsed_seconds'], 3600)
        self.assertFalse(tat['stages'][1]['running'])
        self.assertEqual(tat['stages'][1]['excluded_deferred_minutes'], '60.00')

    def test_new_unit_application_starts_a_fresh_tat_cycle(self):
        from core.services.jawabu_case360 import calculate_case_tat, record_pipeline_event

        farmer = JawabuFarmerMaster.objects.create(customer_name='Repeat Customer')
        old_start = timezone.now() - timedelta(days=10)
        record_pipeline_event(farmer, action='application_imported', stage_key='intake', occurred_at=old_start)
        record_pipeline_event(farmer, action='jbl_visit_completed', stage_key='jbl_visit', occurred_at=old_start + timedelta(days=1))
        new_start = timezone.now() - timedelta(hours=2)
        record_pipeline_event(farmer, action='application_imported', stage_key='intake', occurred_at=new_start)

        tat = calculate_case_tat(farmer, now=new_start + timedelta(hours=2))

        self.assertEqual(tat['previous_cycle_count'], 1)
        self.assertEqual(tat['stages'][1]['completed_at'], None)
        self.assertEqual(tat['stages'][1]['minutes'], '120.00')
        self.assertEqual(tat['stages'][1]['elapsed_seconds'], 7200)
        self.assertTrue(tat['stages'][1]['running'])
        self.assertEqual(tat['elapsed_seconds'], 7200)

    def test_case360_exposes_business_sections_without_raw_payload(self):
        from core.services.jawabu_case360 import record_pipeline_event, serialize_case360

        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Case 360 Customer', national_id='12345678',
            primary_phone='254712345678', raw_data={'private_parser_value': 'hidden'},
            deposit_paid_hbg='5000.00', jbl_visit_date=date(2026, 7, 24),
        )
        record_pipeline_event(farmer, action='tracking_started', stage_key='tracking')

        payload = serialize_case360(farmer)

        self.assertEqual(payload['sections']['identity']['national_id'], '12345678')
        self.assertEqual(payload['sections']['intake']['deposit_paid_hbg'], '5000')
        self.assertNotIn('ward', payload['sections']['intake'])
        self.assertEqual(payload['sections']['jbl_visit']['visit_date'], '24-07-2026')
        self.assertEqual(payload['timeline'][0]['action'], 'tracking_started')
        self.assertNotIn('raw_data', str(payload))

    def test_order_request_id_is_idempotent(self):
        farmer = JawabuFarmerMaster.objects.create(
            customer_name='Idempotent Customer', final_decision='Approved',
        )
        first = assign_order(farmer, order_number='ORDER-IDEMP', request_id='request-1')
        second = assign_order(farmer, order_number='ORDER-CHANGED', request_id='request-1')
        farmer.refresh_from_db()

        self.assertEqual(first, (True, ''))
        self.assertEqual(second, (True, ''))
        self.assertEqual(farmer.order_number, 'ORDER-IDEMP')
        self.assertEqual(farmer.pipeline_events.filter(request_id='request-1').count(), 1)
