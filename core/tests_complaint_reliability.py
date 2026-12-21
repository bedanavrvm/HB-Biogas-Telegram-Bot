"""Native Complaints permission, durable evidence, recovery and queue regressions."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from complaint_publications.models import UploadFile
from complaint_publications.services import DRIVE_OPERATION, SHEET_OPERATION
from core import tests_complaint_cases as fixtures
from core.models import AccessGrant, CaseUpdate, ComplaintCaseEvidence, IntegrationOperation, WorkflowRoleCapability
from core.services import complaint_cases as cases
from core.tests_telegram_authentication import BOT_TOKEN, signed_init_data


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, COMPLAINT_CASES_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   ROOT_URLCONF='config.urls', SECURE_SSL_REDIRECT=False)
class ComplaintReliabilityTests(TestCase):
    setUp = fixtures.ComplaintCaseServiceTests.setUp
    create_case = fixtures.ComplaintCaseServiceTests.create_case
    actor = fixtures.ComplaintCaseServiceTests.actor

    def post(self, route, fields, *, actor=300, case=None, file=False):
        body = {'group_id': self.group.group_id, 'client_request_id': 'synthetic-' + route,
                'expected_revision': 1, **fields}
        args = [] if route == 'complaint_cases_create' else [(case or self.case).message_id]
        if file:
            body['evidence'] = SimpleUploadedFile('synthetic.jpg', b'\xff\xd8\xff\xe0synthetic-image', 'image/jpeg')
            return self.client.post(reverse(route, args=args), body,
                HTTP_X_TELEGRAM_INIT_DATA=signed_init_data(user={'id': actor}))
        return self.client.post(reverse(route, args=args), json.dumps(body), content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=signed_init_data(user={'id': actor}))

    def creation(self):
        return {'client_name': 'Synthetic Client', 'customer_id': '90123456', 'customer_phone': '0712345678',
                'branch_region': 'Nakuru', 'complaint_category': self.category.label,
                'complaint_description': 'Synthetic reported problem.', **self.location_fields}

    def test_verified_register_batches_edits_and_replays_uncertain_creation(self):
        from unittest.mock import Mock
        from requests.exceptions import ReadTimeout
        from complaint_publications.services import queue_sheet
        from complaint_publications.worker import publish
        from core.services.sheets import GoogleSheetsService
        from core.tests_correction_publication import Worksheet

        service = GoogleSheetsService(sheet_schema={'schema_version': 2})
        sheet = Worksheet(service.sheet_columns, [''] * len(service.sheet_columns))
        service._sheet = sheet
        service._initialized = True
        sheet.rows.pop()
        sheet.row_count = 1
        sheet.get_all_values = Mock(side_effect=lambda: sheet.rows)
        def read(ranges, **kwargs):
            if ranges == ['1:1','B:B']:
                return [[sheet.rows[0]], [[v] for v in sheet.col_values(2)]]
            return [[sheet.rows[int(area[1:].split(':')[0])-1]] for area in ranges]
        sheet.batch_get = Mock(side_effect=read)
        def lost(body):
            if len(sheet.rows) == 1:
                self.assertEqual(body['requests'].pop(0)['appendDimension']['length'], 1)
                sheet.rows.append([''] * len(service.sheet_columns))
            Worksheet.batch_update(sheet, body)
            raise ReadTimeout()
        sheet.batch_update = Mock(side_effect=lost)
        response = self.post('complaint_cases_create', self.creation(), actor=300)
        self.assertEqual(response.status_code, 201, response.content)
        created = cases.ParsedMessage.objects.get(pk=response.json()['case']['id'])
        job = IntegrationOperation.objects.get(operation_type=SHEET_OPERATION, source_id=str(created.complaint_control.pk))
        with patch.object(cases, 'get_sheets_service', return_value=service):
            publish(job)
            job.refresh_from_db()
            self.assertEqual(job.status, IntegrationOperation.STATUS_RETRYABLE)
            job.next_retry_at = None
            job.save()
            sheet.batch_update.side_effect = lambda body: Worksheet.batch_update(sheet, body)
            publish(job)
            job.refresh_from_db()
            self.assertEqual(job.status, 'succeeded')
            self.assertEqual(len(sheet.rows), 2)
            self.assertEqual(sheet.rows[1][sheet.rows[0].index('Addressed To')], 'JBL')
            created.refresh_from_db()
            self.assertTrue(created.synced_to_sheets)
            jobs = [queue_sheet(self.config, created, refresh_key='one')]
            other = queue_sheet(self.config, created, refresh_key='two')
            for i in range(9):
                case = self.create_case(self.group.group_id, f'BATCH-{i}')
                case.synced_to_sheets = True
                case.save()
                jobs.append(queue_sheet(self.config, case))
                row = [''] * len(service.sheet_columns)
                row[1] = cases.ensure_case_control(case).reference_number
                sheet.rows.append(row)
            sheet.batch_update.reset_mock()
            sheet.batch_get.reset_mock()
            sheet.get_all_values.reset_mock()
            publish(jobs[0], batch=jobs[1:])
            sheet.batch_update.assert_called_once()
            self.assertEqual(sheet.batch_get.call_count, 2)
            sheet.get_all_values.assert_not_called()
            for item in [*jobs, other]:
                item.refresh_from_db()
                self.assertEqual(item.status, 'succeeded')

            # Google applied both edits but the response was lost. Neither job is verified.
            leader = queue_sheet(self.config, created, refresh_key='lost')
            follower = queue_sheet(self.config, case, refresh_key='lost')
            sheet.batch_update.side_effect = lost
            publish(leader, batch=[follower])
            leader.refresh_from_db()
            follower.refresh_from_db()
            self.assertEqual(leader.status, IntegrationOperation.STATUS_RETRYABLE)
            self.assertEqual((follower.status, follower.attempts), ('pending', 0))
            self.assertEqual(len(sheet.rows), 11)

    def test_native_resolution_retains_evidence_and_jobs_without_contacting_google(self):
        with patch('core.services.complaint_cases.GoogleDriveMediaStorage') as drive, patch(
                'core.services.complaint_cases.get_sheets_service') as sheets:
            response = self.post('complaint_cases_resolve', {'resolution_text': 'Synthetic repair.'}, file=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Closed')
        retained = UploadFile.objects.get()
        self.assertEqual(bytes(retained.content), b'\xff\xd8\xff\xe0synthetic-image')
        self.assertEqual(retained.evidence.upload_status, 'pending')
        self.assertIsNotNone(retained.attempt.committed_at)
        self.assertTrue(IntegrationOperation.objects.filter(operation_type=DRIVE_OPERATION).exists())
        self.assertTrue(IntegrationOperation.objects.filter(operation_type=SHEET_OPERATION).exists())
        drive.assert_not_called()
        sheets.assert_not_called()
        replay = self.post('complaint_cases_resolve', {'resolution_text': 'Synthetic repair.'}, file=True)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(CaseUpdate.objects.filter(parsed_message=self.case).count(), 1)
        self.assertEqual(UploadFile.objects.count(), 1)

    def test_denied_upload_does_not_resolve_or_retain_bytes(self):
        WorkflowRoleCapability.objects.filter(workflow='complaint_cases', role='HB_STAFF',
            capability_key='complaint.case.evidence.manage').update(enabled=True, effect='deny')
        response = self.post('complaint_cases_resolve', {'resolution_text': 'Synthetic repair.'}, file=True)
        self.assertEqual(response.status_code, 403, response.content)
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Open')
        self.assertFalse(UploadFile.objects.exists())
        self.assertFalse(CaseUpdate.objects.filter(parsed_message=self.case).exists())

    def test_service_upload_denial_is_checked_before_the_transition(self):
        WorkflowRoleCapability.objects.filter(workflow='complaint_cases', role='HB_STAFF',
            capability_key='complaint.case.evidence.manage').update(enabled=True, effect='deny')
        with self.assertRaises(cases.ComplaintCaseError):
            cases.resolve_case(self.config, self.actor('300'), self.case.message_id,
                {'client_request_id': 'synthetic-denied-service', 'expected_revision': 1, 'resolution_text': 'Repair.'},
                [SimpleUploadedFile('synthetic.jpg', b'\xff\xd8\xff\xe0synthetic-image', 'image/jpeg')])
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Open')

    def test_hb_intake_queues_sheet_only_when_projection_enabled(self):
        response = self.post('complaint_cases_create', self.creation(), actor=300)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(response.json()['case']['sheet_projection_enabled'])
        jobs = IntegrationOperation.objects.filter(operation_type=SHEET_OPERATION)
        self.assertEqual(jobs.count(), 1)
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        for actor in (100, 300):
            fields = {**self.creation(), 'client_request_id': f'synthetic-disabled-sheet-{actor}'}
            response = self.post('complaint_cases_create', fields, actor=actor)
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json()['case']['sync_status'], 'not_required')
        self.assertEqual(jobs.count(), 1)

    def test_telegram_create_queues_one_sheet_job_without_followup(self):
        from complaint_publications.services import queued_operations
        fields = self.creation()
        response = self.post('complaint_cases_create', fields, actor=100)
        self.assertEqual(response.status_code, 201, response.content)
        case = cases.ParsedMessage.objects.get(pk=response.json()['case']['id'])
        jobs = queued_operations().filter(operation_type=SHEET_OPERATION,
            source_id=str(case.complaint_control.pk), metadata__group_id=str(self.group.group_id))
        self.assertEqual(jobs.count(), 1)
        self.assertEqual(self.post('complaint_cases_create', fields, actor=100).status_code, 200)
        self.assertEqual(jobs.count(), 1)

    def test_acknowledgement_queues_current_revision_after_creation_synced(self):
        from complaint_publications.services import queued_operations
        created = self.post('complaint_cases_create', self.creation(), actor=100)
        case = cases.ParsedMessage.objects.get(pk=created.json()['case']['id'])
        control = case.complaint_control
        IntegrationOperation.objects.filter(source_id=str(control.pk)).update(status='succeeded')
        cases.ParsedMessage.objects.filter(pk=case.pk).update(synced_to_sheets=True)
        cases.ComplaintCaseControl.objects.filter(pk=control.pk).update(sync_status='success')
        response = self.post('complaint_cases_comment', {'comment_text': 'Checking'}, case=case)
        self.assertEqual(response.status_code, 200, response.content)
        job = queued_operations().get(source_id=str(control.pk))
        self.assertEqual(job.metadata['revision'], 2)

    def test_small_evidence_then_sheet_without_cooldown(self):
        from complaint_publications.worker import pump
        response = self.post('complaint_cases_create', self.creation(), actor=100, file=True)
        self.assertEqual(response.status_code, 201, response.content)
        def complete(job, **kwargs):
            job.status = 'succeeded'
            job.save(update_fields=['status'])
        with patch('complaint_publications.worker.publish', side_effect=complete) as publish:
            self.assertEqual(pump(self.config), {'processed': 1, 'more': True})
            self.assertEqual(pump(self.config), {'processed': 1, 'more': False})
            self.assertEqual([call.args[0].operation_type for call in publish.call_args_list],
                             [DRIVE_OPERATION, SHEET_OPERATION])

    def test_create_commits_originals_before_success_and_changed_retry_is_rejected(self):
        fields = self.creation()
        with patch('core.services.complaint_cases.GoogleDriveMediaStorage') as drive:
            response = self.post('complaint_cases_create', fields, actor=100, file=True)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(UploadFile.objects.count(), 1)
        self.assertIsNotNone(UploadFile.objects.get().content)
        drive.assert_not_called()
        self.assertEqual(IntegrationOperation.objects.filter(operation_type=SHEET_OPERATION).count(), 1)
        replay = self.post('complaint_cases_create', fields, actor=100, file=True)
        self.assertEqual(replay.status_code, 200, replay.content)
        rejected = self.post('complaint_cases_create', {**fields, 'client_name': 'Different synthetic client'}, actor=100, file=True)
        self.assertEqual(rejected.status_code, 400, rejected.content)
        self.assertEqual(UploadFile.objects.count(), 1)

    def test_drive_retry_works_with_sheet_off_and_does_not_queue_a_sheet_job(self):
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        response = self.post('complaint_cases_comment', {'comment_text': 'Synthetic feedback.'}, file=True)
        self.assertEqual(response.status_code, 200, response.content)
        retained = UploadFile.objects.get()
        old = retained.operation
        old.status = 'dead_letter'
        old.save(update_fields=['status'])
        retry = self.post('complaint_cases_sync_retry', {}, actor=400)
        self.assertEqual(retry.status_code, 200, retry.content)
        retained.refresh_from_db()
        self.assertNotEqual(retained.operation_id, old.pk)
        self.assertIsNotNone(retained.content)
        self.assertFalse(IntegrationOperation.objects.filter(operation_type=SHEET_OPERATION).exists())
        repeated = self.post('complaint_cases_sync_retry', {}, actor=400)
        self.assertEqual(repeated.status_code, 200, repeated.content)
        self.assertEqual(IntegrationOperation.objects.filter(operation_type=DRIVE_OPERATION).count(), 2)

    def test_cached_creation_followup_retains_original_and_rechecks_upload_permission(self):
        fields = {**self.creation(), 'client_request_id': 'synthetic-old-create'}
        created = self.post('complaint_cases_create', fields, actor=100)
        self.assertEqual(created.status_code, 201, created.content)
        case = cases.ParsedMessage.objects.get(pk=created.json()['case']['id'])
        followup = {'creation_request_id': fields['client_request_id']}
        WorkflowRoleCapability.objects.filter(workflow='complaint_cases', role='OFFICER',
            capability_key='complaint.case.evidence.manage').update(enabled=True, effect='deny')
        denied = self.post('complaint_cases_finish_created', followup, actor=100, case=case, file=True)
        self.assertEqual(denied.status_code, 403, denied.content)
        self.assertFalse(UploadFile.objects.exists())
        WorkflowRoleCapability.objects.filter(workflow='complaint_cases', role='OFFICER',
            capability_key='complaint.case.evidence.manage').update(effect='allow')
        accepted = self.post('complaint_cases_finish_created', followup, actor=100, case=case, file=True)
        self.assertEqual(accepted.status_code, 200, accepted.content)
        self.assertIsNotNone(UploadFile.objects.get().content)
        self.assertEqual(CaseUpdate.objects.filter(parsed_message=case).count(), 1)

    def test_preview_and_permission_retry_do_not_depend_on_sheet_or_reupload(self):
        from complaint_publications.worker import publish
        response = self.post('complaint_cases_create', self.creation(), actor=100, file=True)
        self.assertEqual(response.status_code, 201, response.content)
        receipt = UploadFile.objects.get()
        url = response.json()['case']['evidence'][0]['preview_url']
        self.assertTrue(url)
        with patch('core.api.complaint_case_views.GoogleDriveMediaStorage.download') as download:
            opened = self.client.post(url, json.dumps({'group_id':self.group.group_id, 'client_request_id':'synthetic-evidence-preview-1'}),
                content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=signed_init_data(user={'id':100}),
                HTTP_X_REQUEST_ID='synthetic-evidence-preview-1', HTTP_IDEMPOTENCY_KEY='synthetic-evidence-preview-1')
            self.assertEqual(opened.status_code, 200, opened.content)
            self.assertEqual(opened.content, bytes(receipt.content))
            download.assert_not_called()
        with patch('core.services.order_approval.GoogleDriveMediaStorage') as storage:
            storage.return_value.upload.return_value = ('fixture', 'https://drive.google.com/file/d/fixture/view')
            permissions = storage.return_value.service.permissions.return_value
            permissions.list.return_value.execute.return_value = {}
            permissions.create.return_value.execute.side_effect = [TimeoutError(), {'id':'shared'}]
            job = receipt.operation
            publish(job)
            job.refresh_from_db()
            self.assertEqual(job.status, 'retryable_failure')
            job.next_retry_at = timezone.now() - timedelta(seconds=1)
            job.save(update_fields=['next_retry_at'])
            publish(job)
            storage.return_value.upload.assert_called_once()
            self.assertEqual(permissions.create.call_args.kwargs['body'],
                {'type':'anyone', 'role':'reader', 'allowFileDiscovery':False})
            receipt.refresh_from_db()
            self.assertIsNotNone(receipt.published_at)

    def test_publisher_failure_retains_original_and_later_success_reuses_the_receipt(self):
        from complaint_publications.worker import publish
        response = self.post('complaint_cases_resolve', {'resolution_text': 'Synthetic repair.'}, file=True)
        self.assertEqual(response.status_code, 200, response.content)
        receipt = UploadFile.objects.get()
        job = receipt.operation
        with patch('core.services.order_approval.GoogleDriveMediaStorage') as storage:
            storage.return_value.upload.side_effect = TimeoutError('Synthetic provider timeout')
            publish(job, seconds=5)
            receipt.refresh_from_db()
            self.assertIsNotNone(receipt.content)
            self.assertIsNone(receipt.published_at)
            job.refresh_from_db()
            self.assertEqual(job.status, 'retryable_failure')
            job.next_retry_at = timezone.now() - timedelta(seconds=1)
            job.save(update_fields=['next_retry_at'])
            storage.return_value.upload.side_effect = None
            storage.return_value.upload.return_value = ('synthetic-file', 'https://example.invalid/synthetic-file')
            publish(job, seconds=5)
        receipt.refresh_from_db()
        self.assertIsNotNone(receipt.content)
        self.assertIsNotNone(receipt.published_at)
        self.assertEqual(receipt.evidence.upload_status, 'success')
        self.assertEqual(ComplaintCaseEvidence.objects.count(), 1)

    def test_shared_group_comment_is_allowed_but_other_group_is_denied(self):
        AccessGrant.objects.filter(user=self.hb_staff, workflow='complaint_cases').update(branch='Nakuru')
        self.case.branch_region = 'Embu'
        self.case.save(update_fields=['branch_region'])
        response = self.post('complaint_cases_comment', {'comment_text': 'Synthetic receiving-team feedback.'})
        self.assertEqual(response.status_code, 200, response.content)
        denied = self.post('complaint_cases_comment', {'comment_text': 'Other group.'}, case=self.other_case)
        self.assertIn(denied.status_code, (400, 403, 404))
        self.assertFalse(CaseUpdate.objects.filter(parsed_message=self.other_case).exists())

    def test_cursor_visits_each_case_once_including_null_and_tied_dates(self):
        base = timezone.now() - timedelta(days=3)
        self.case.timestamp = None
        self.case.save(update_fields=['timestamp'])
        for index in range(5):
            item = self.create_case(self.group.group_id, 'SYNTHETIC-CURSOR-' + str(index))
            item.timestamp = base + timedelta(hours=index // 2)
            item.date_resolved = base + timedelta(hours=6 - index)
            item.save(update_fields=['timestamp', 'date_resolved'])
        for status in ('pending', 'all', 'resolved'):
            if status == 'resolved':
                cases.ParsedMessage.objects.filter(group_id=self.group.group_id).update(complaint_status='Closed')
            keys, cursor = [], ''
            for _ in range(5):
                result = cases.list_cases_page(self.config, self.actor('300'), status=status, limit=2, cursor=cursor)
                keys.extend(row['case_id'] for row in result['items'])
                cursor = result['next_cursor']
                if not cursor:
                    break
            self.assertFalse(cursor)
            self.assertEqual(len(keys), 6, status)
            self.assertEqual(len(set(keys)), 6, status)

    def test_queue_queries_are_bounded_and_facets_count_cases_not_comments(self):
        for index in range(30):
            item = self.create_case(self.group.group_id, 'SYNTHETIC-QUEUE-' + str(index))
            item.branch_region = 'Nakuru'
            item.save(update_fields=['branch_region'])
            cases.ensure_case_control(item, self.config)
        cases.ensure_case_control(self.case, self.config)
        actor = self.actor('300')
        with CaptureQueriesContext(connection) as captured:
            result = cases.list_cases_page(self.config, actor, page=1)
        self.assertEqual(result['pagination']['total'], 31)
        self.assertLessEqual(len(captured), 10, [query['sql'] for query in captured])
        self.assertEqual(next(row['count'] for row in result['filter_options']['branches'] if row['label'] == 'Nakuru'), 30)
