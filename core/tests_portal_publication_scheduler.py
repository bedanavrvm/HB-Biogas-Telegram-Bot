"""Portal publication pacing and scheduled-drainer contracts; no Google calls."""

from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import MagicMock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import DurableJobRunnerHeartbeat, IntegrationOperation, JawabuFarmerMaster
from core.services.external_resilience import execute_operation, reserve_operation, retry_after_seconds
from core.services.portal_publication import (
    INTERNAL_ORDER_OPERATION, MASTER_OPERATION, PORTAL_PUBLICATION_RUNNER, SOURCE_MODEL,
    attempt_publication, publication_scheduler_health,
)
from core.management.commands.drain_portal_publications import due_portal_operations
from core.services.jawabu_master import ensure_master_system_headers, update_master_sheet_row


class QuotaRetryTests(TestCase):
    def test_register_review_does_not_trip_provider_circuit(self):
        from core.services.external_resilience import is_transient_external_error, redacted_error_code
        from core.services.portal_publication import PortalRegisterReviewError
        for phase in ('configuration', 'schema', 'verify', 'row_missing'):
            error = PortalRegisterReviewError(phase)
            self.assertFalse(is_transient_external_error(error))
            self.assertTrue(redacted_error_code(error).startswith('sheet_'))

    def test_initialization_preserves_permission_and_quota_failures(self):
        from core.services.sheets import GoogleSheetsService
        for status, phase in ((403, 'configuration'), (429, 'connection')):
            error = type('ProviderError', (RuntimeError,), {'status_code': status})('synthetic')
            with patch('core.services.sheets.Credentials.from_service_account_file', side_effect=error):
                service = GoogleSheetsService(sheet_id='synthetic', sheet_name='Master Data')
                self.assertFalse(service.is_available())
                self.assertEqual(service.availability_failure, {'phase': phase, 'provider_status': status})

    def test_429_waits_at_least_one_minute(self):
        error = type('QuotaError', (RuntimeError,), {'status_code': 429})('quota')
        self.assertGreaterEqual(retry_after_seconds(error, attempt=1, random_value=lambda: 0), 60)

    @override_settings(PORTAL_PUBLICATION_MIN_SPACING_SECONDS=10)
    def test_publication_operations_are_paced_without_consuming_attempts(self):
        def operation(key):
            return reserve_operation(
                integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
                operation_type=MASTER_OPERATION,
                deduplication_key=key,
                max_attempts=4,
            )[0]

        first, second = operation('pace-one'), operation('pace-two')
        kwargs = {'attempt_budget': 1, 'min_spacing_seconds': 10,
                  'paced_operation_types': (MASTER_OPERATION,)}
        self.assertEqual(execute_operation(first, lambda: {'action': 'first'}, **kwargs), {'action': 'first'})
        action = []
        self.assertIsNone(execute_operation(second, lambda: action.append(True), **kwargs))
        second.refresh_from_db()
        self.assertEqual(action, [])
        self.assertEqual(second.attempts, 0)
        self.assertGreater(second.next_retry_at, timezone.now())


class DrainPortalPublicationsTests(TestCase):
    def setUp(self):
        self.farmer = JawabuFarmerMaster.objects.create(customer_name='Synthetic Scheduler Case')
        self.operation = reserve_operation(
            integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
            operation_type=MASTER_OPERATION,
            deduplication_key='scheduler-case',
            source_model=SOURCE_MODEL,
            source_id=str(self.farmer.pk),
            metadata={'workflow_revision': self.farmer.workflow_revision},
            max_attempts=4,
        )[0]

    @override_settings(SHEET_PUBLICATION_BATCH_SIZE=20)
    def test_batch_limit_respects_backlog_age_retry_and_run_budget(self):
        from core.services.portal_publication import publication_batch_limit
        job = SimpleNamespace(created_at=timezone.now(), attempts=0, existing_row=True)
        self.assertEqual(publication_batch_limit(job), 10)
        job.created_at -= timedelta(minutes=3)
        self.assertEqual(publication_batch_limit(job), 20)
        self.assertEqual(publication_batch_limit(job, 3), 3)
        job.attempts = 1
        self.assertEqual(publication_batch_limit(job), 1)

    def test_backlog_keeps_updates_moving_during_append_backoff(self):
        from core.services.portal_publication import queued_publication_operations
        Job = IntegrationOperation
        self.operation.status = Job.STATUS_RETRYABLE
        self.operation.next_retry_at = timezone.now() + timedelta(minutes=2)
        self.operation.save()

        def jobs(prefix, status, count):
            return [Job(integration=Job.INTEGRATION_GOOGLE_SHEETS, source_model=SOURCE_MODEL,
                        operation_type=MASTER_OPERATION, deduplication_key=f'{prefix}-{i}',
                        source_id=f'new-{i}' if prefix == 'append' else f'existing-{i}', status=status,
                        metadata={'result': {'action': MASTER_OPERATION}} if status == Job.STATUS_SUCCEEDED else {})
                    for i in range(count)]

        Job.objects.bulk_create(jobs('append', Job.STATUS_PENDING, 100) +
                                jobs('published', Job.STATUS_SUCCEEDED, 100) +
                                jobs('update', Job.STATUS_PENDING, 100) +
                                jobs('followup', Job.STATUS_PENDING, 100))
        ready = queued_publication_operations().values_list('deduplication_key', flat=True)
        self.assertCountEqual(list(ready), [f'update-{i}' for i in range(100)])
        Job.objects.filter(deduplication_key__startswith='update-').update(status=Job.STATUS_SUCCEEDED)
        Job.objects.filter(pk=self.operation.pk).update(next_retry_at=timezone.now())
        self.assertCountEqual(list(queued_publication_operations().values_list('deduplication_key', flat=True)), ['scheduler-case', *[f'followup-{i}' for i in range(100)]])

    def test_existing_row_update_passes_unrelated_append_but_keeps_case_order(self):
        from core.services.portal_publication import queued_publication_operations, _master_claim_in_order
        self.operation.status = IntegrationOperation.STATUS_SUCCEEDED
        self.operation.metadata['result'] = {'action': MASTER_OPERATION}
        self.operation.save()
        def reserve(key, source_id):
            return reserve_operation(integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
                operation_type=MASTER_OPERATION, deduplication_key=key,
                source_model=SOURCE_MODEL, source_id=source_id)[0]
        append = reserve('new-row', 'unrelated')
        append.next_retry_at = timezone.now() + timedelta(minutes=2)
        append.save()
        later_append = reserve('later-new-row', 'another')
        update = reserve('existing-row-update', str(self.farmer.pk))
        later_update = reserve('later-case-update', str(self.farmer.pk))
        self.assertEqual(list(queued_publication_operations().values_list('pk', flat=True)), [update.pk])
        self.assertTrue(_master_claim_in_order(update))
        self.assertFalse(_master_claim_in_order(later_update))
        self.assertFalse(_master_claim_in_order(later_append))
        self.operation.metadata['destination_key'] = 'different-sheet'
        self.operation.save()
        self.assertFalse(queued_publication_operations().filter(pk=update.pk).exists())

    @patch('core.management.commands.drain_portal_publications.attempt_publication')
    def test_dry_run_never_calls_google(self, attempt):
        output = StringIO()
        call_command('drain_portal_publications', stdout=output)
        self.assertIn('DRY RUN: 1 due', output.getvalue())
        attempt.assert_not_called()

    @patch('core.management.commands.drain_portal_publications.attempt_publication')
    def test_apply_only_uses_due_operations(self, attempt):
        self.operation.next_retry_at = timezone.now() + timedelta(minutes=2)
        self.operation.save(update_fields=['next_retry_at', 'updated_at'])
        call_command('drain_portal_publications', '--apply', stdout=StringIO())
        attempt.assert_not_called()

    @patch('core.management.commands.drain_portal_publications.attempt_publication')
    def test_apply_drains_and_reports_attempt(self, attempt):
        def complete(operation, **kwargs):
            operation.status = IntegrationOperation.STATUS_SUCCEEDED
            operation.attempts += 1
            operation.save(update_fields=['status', 'attempts', 'updated_at'])
            return {'operation': operation, 'error': False}

        attempt.side_effect = complete
        output = StringIO()
        call_command('drain_portal_publications', '--apply', stdout=output)
        self.assertEqual(attempt.call_count, 1)
        self.assertIn('1 Google attempt(s), 1 synchronized', output.getvalue())
        self.assertTrue(publication_scheduler_health()['healthy'])

    @patch('core.management.commands.drain_portal_publications.attempt_publication')
    def test_scheduler_outage_warning_clears_after_recovery(self, attempt):
        self.assertFalse(publication_scheduler_health()['healthy'])
        self.assertEqual(publication_scheduler_health()['queued'], 1)
        heartbeat = DurableJobRunnerHeartbeat.objects.create(runner_key=PORTAL_PUBLICATION_RUNNER)
        DurableJobRunnerHeartbeat.objects.filter(pk=heartbeat.pk).update(
            heartbeat_at=timezone.now() - timedelta(minutes=4),
        )
        self.assertFalse(publication_scheduler_health()['healthy'])

        def complete(operation, **kwargs):
            operation.status = IntegrationOperation.STATUS_SUCCEEDED
            operation.attempts += 1
            operation.save(update_fields=['status', 'attempts', 'updated_at'])
            return {'operation': operation, 'error': False}

        attempt.side_effect = complete
        call_command('drain_portal_publications', '--apply', stdout=StringIO())
        self.assertTrue(publication_scheduler_health()['healthy'])
        self.assertEqual(publication_scheduler_health()['queued'], 0)

    def test_active_farmup_attempt_counts_as_recent_sync_activity(self):
        self.assertFalse(publication_scheduler_health()['healthy'])
        self.operation.last_attempt_at = timezone.now()
        self.operation.save(update_fields=['last_attempt_at', 'updated_at'])
        self.assertTrue(publication_scheduler_health()['healthy'])

    @patch('core.services.portal_imports._farmup_repair_operation_ids')
    def test_farmup_stays_pending_until_internal_order_is_synced(self, operation_ids):
        from core.services.portal_imports import _farmup_publication_summary

        order = reserve_operation(
            integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
            operation_type=INTERNAL_ORDER_OPERATION,
            deduplication_key='scheduler-internal-order',
            source_model=SOURCE_MODEL, source_id=str(self.farmer.pk),
            metadata={'workflow_revision': self.farmer.workflow_revision},
        )[0]
        operation_ids.return_value = {str(self.operation.pk), str(order.pk)}
        self.operation.status = IntegrationOperation.STATUS_SUCCEEDED
        self.operation.save(update_fields=['status', 'updated_at'])

        result = _farmup_publication_summary(SimpleNamespace(worklist_id='test-worklist'))
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(result['synced'], 1)
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['pending_operation_ids'], [str(order.pk)])

    @patch('core.services.portal_imports._farmup_repair_operation_ids')
    def test_farmup_explains_global_fifo_and_exposes_failed_retry_id(self, operation_ids):
        from core.services.portal_imports import _farmup_publication_summary

        later_farmer = JawabuFarmerMaster.objects.create(customer_name='Later worklist case')
        later = reserve_operation(
            integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
            operation_type=MASTER_OPERATION, deduplication_key='later-worklist',
            source_model=SOURCE_MODEL, source_id=str(later_farmer.pk),
            metadata={'workflow_revision': later_farmer.workflow_revision},
        )[0]
        operation_ids.return_value = {str(later.pk)}
        pending = _farmup_publication_summary(SimpleNamespace(worklist_id='later-worklist'))
        self.assertEqual(pending['ahead_count'], 1)
        self.assertEqual(pending['pending_operation_ids'], [str(later.pk)])

        later.status = IntegrationOperation.STATUS_DEAD_LETTER
        later.last_error_code = 'http_503'
        later.save(update_fields=['status', 'last_error_code', 'updated_at'])
        failed = _farmup_publication_summary(SimpleNamespace(worklist_id='later-worklist'))
        self.assertEqual(failed['status'], 'needs_attention')
        self.assertEqual(failed['failed_operation_ids'], [str(later.pk)])

    @patch('core.management.commands.drain_portal_publications.attempt_publication')
    def test_open_circuit_does_not_spin_or_consume_attempt(self, attempt):
        attempt.return_value = {'operation': self.operation, 'error': True}
        output = StringIO()
        call_command('drain_portal_publications', '--apply', '--max-seconds', '1', stdout=output)
        self.assertEqual(attempt.call_count, 1)
        self.assertIn('0 Google attempt(s)', output.getvalue())

    def test_missing_case_is_dead_lettered_without_google_call(self):
        self.farmer.delete()
        output = StringIO()
        call_command('drain_portal_publications', '--apply', stdout=output)
        self.operation.refresh_from_db()
        self.assertEqual(self.operation.status, IntegrationOperation.STATUS_DEAD_LETTER)
        self.assertEqual(self.operation.last_error_code, 'source_missing')

    def test_stale_running_master_operation_can_be_reclaimed(self):
        self.operation.status = IntegrationOperation.STATUS_RUNNING
        self.operation.last_attempt_at = timezone.now() - timedelta(minutes=2)
        self.operation.save(update_fields=['status', 'last_attempt_at', 'updated_at'])
        self.assertIn(self.operation.pk, list(due_portal_operations().values_list('pk', flat=True)))

    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    def test_later_case_waits_for_earlier_master_publication(self, publisher):
        later_farmer = JawabuFarmerMaster.objects.create(customer_name='Synthetic Later Case')
        later = reserve_operation(
            integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
            operation_type=MASTER_OPERATION, deduplication_key='later-case',
            source_model=SOURCE_MODEL, source_id=str(later_farmer.pk),
            metadata={'workflow_revision': later_farmer.workflow_revision},
        )[0]
        self.operation.next_retry_at = timezone.now() + timedelta(minutes=2)
        self.operation.status = IntegrationOperation.STATUS_RETRYABLE
        self.operation.save(update_fields=['status', 'next_retry_at', 'updated_at'])
        self.assertNotIn(later.pk, list(due_portal_operations().values_list('pk', flat=True)))
        self.assertTrue(attempt_publication(later).get('deferred'))
        publisher.assert_not_called()


    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    def test_master_429_uses_quota_backoff(self, publisher):
        def quota_failure(_farmer, *, failure_context, existing_row_only=False):
            failure_context['provider_status'] = 429
            return False

        publisher.side_effect = quota_failure
        attempt_publication(self.operation)
        self.operation.refresh_from_db()
        self.assertEqual(self.operation.status, IntegrationOperation.STATUS_RETRYABLE)
        self.assertEqual(self.operation.last_error_code, 'http_429')
        self.assertGreaterEqual((self.operation.next_retry_at - timezone.now()).total_seconds(), 58)

    @patch('core.services.jawabu_pipeline.sync_farmer_to_master_sheet')
    def test_identity_conflict_is_terminal_and_not_a_network_retry(self, publisher):
        def identity_failure(_farmer, *, failure_context, existing_row_only=False):
            failure_context.update({'phase': 'identity', 'sheet_tab': 'Master Data',
                                    'detail': 'Identity review is required.'})
            return False

        publisher.side_effect = identity_failure
        attempt_publication(self.operation)
        self.operation.refresh_from_db()
        self.assertEqual(self.operation.status, IntegrationOperation.STATUS_DEAD_LETTER)
        self.assertEqual(self.operation.last_error_code, 'identity_conflict')
        self.assertEqual(self.operation.attempts, 1)
        self.assertIsNone(self.operation.next_retry_at)
        from core.services.portal_publication import publication_payload
        self.assertEqual(publication_payload(self.farmer)['operations'][0]['issue'], 'identity_review')


class MasterSheetLayoutTests(TestCase):
    def test_order_clearing_zero_and_recording_zero_are_distinct(self):
        from core.services.jawabu_pipeline import project_order_changes
        row = [0, '']
        fields = {'first': (['First'], None), 'second': (['Second'], 0)}
        with patch('core.services.jawabu_pipeline.internal_order_projection_fields', return_value=fields):
            changes = project_order_changes(None, row, {'first': 1, 'second': 2}, '', '')
        self.assertEqual(row, ['', 0])
        self.assertEqual(changes['First'], {'before': 0, 'after': ''})

    def test_links_are_case_bound_and_clear_with_comments(self):
        from core.models import MediaAttachment
        from core.services.jawabu_master import master_cell_requests, evidence_links
        farmer = JawabuFarmerMaster.objects.create(customer_name='Test')
        url = 'https://drive.google.com/file/d/example/view'
        for name, target in [('visit.pdf', url), ('other.pdf', url), ('other.pdf', url + '2')]:
            MediaAttachment.objects.create(group_id='test', jawabu_farmer=farmer, file_type='LAF',
                original_filename=name, drive_url=target, upload_status='success')
        headers = ['Additional Comments', 'Media URLs', 'JBL Comments']
        values = ['📎 visit.pdf and other.pdf', url, '']
        requests, expected = master_cell_requests(1, 2, values, headers, headers, [], [], [],
                                                   evidence_links([farmer])[farmer.pk])
        runs = [req['updateCells']['rows'][0]['values'][0]['textFormatRuns'] for req in requests]
        self.assertEqual([run['startIndex'] for run in runs[0]], [3, 12])
        self.assertEqual(runs[1][0]['format']['link']['uri'], url)
        self.assertEqual(runs[2], [])
        self.assertEqual(expected[2], '')
        delayed, _ = master_cell_requests(1, 2, values, headers, ['Media URLs'], [], [], [],
                                           evidence_links([farmer])[farmer.pk])
        self.assertEqual(delayed[1]['updateCells']['fields'], 'textFormatRuns')
        self.assertEqual(delayed[1]['updateCells']['start']['columnIndex'], 0)

    def test_batch_publication_keeps_an_unrelated_formula(self):
        from core.test_named_sheet import NamedSheet
        from core.services.jawabu_master import batch_update_master_sheet_rows
        headers = ['Staff formula', 'Customer Name']
        sheet = NamedSheet(headers, [['=SUM(1,2)', 'Old']])
        batch_update_master_sheet_rows(sheet, [(2, ['3', 'New'])], 2, headers=headers, header_row=1,
                                       previous_values=[headers, ['3', 'Old']])
        self.assertEqual(sheet.value(2, 'Staff formula'), '=SUM(1,2)')
        self.assertEqual(sheet.value(2, 'Customer Name'), 'New')

    def test_portal_row_combines_typed_values_and_formats(self):
        sheet = MagicMock()
        sheet.id = 42
        headers = ['Staff formula', 'Customer Name', 'Visit Date', 'Deposit']
        from datetime import date
        serial = (date(2026, 5, 12) - date(1899, 12, 30)).days
        sheet.row_values.side_effect = lambda number, **kwargs: headers if number == 1 else ['=SUM(1,2)', 'Example', serial, 5000]
        update_master_sheet_row(
            sheet, 8, ['=SUM(1,2)', 'Example', '12-05-2026', '5000'],
            headers=headers, header_row=1,
            changed_headers=['Customer Name', 'Visit Date', 'Deposit'],
            date_indexes=[2], deposit_indexes=[3],
        )
        sheet.update.assert_not_called()
        sheet.batch_update.assert_not_called()
        sheet.spreadsheet.batch_update.assert_called_once()
        changes = [r['updateCells'] for r in sheet.spreadsheet.batch_update.call_args.args[0]['requests']]
        self.assertEqual([c['start']['columnIndex'] for c in changes], [1, 2, 3])
        cells = [c['rows'][0]['values'][0] for c in changes]
        self.assertEqual([c['userEnteredValue'] for c in cells],
                         [{'stringValue': 'Example'}, {'numberValue': serial}, {'numberValue': 5000}])
        self.assertEqual([c['userEnteredFormat']['numberFormat']['type'] for c in cells[1:]], ['DATE', 'NUMBER'])

    def test_row_one_headers_never_write_descriptions_into_first_case_row(self):
        sheet = MagicMock()
        sheet.col_count = 100
        sheet.row_values.return_value = ['No.', 'Case ID', 'Customer Name']
        with patch('core.services.jawabu_master.update_sheet_cells') as update_cells:
            ensure_master_system_headers(sheet, 1)
        all_cells = update_cells.call_args.args[1]
        self.assertTrue(all(row == 1 for row, _col, _value in all_cells))
        self.assertFalse(any(call.args and call.args[0] == 2 for call in sheet.update_cell.call_args_list))
