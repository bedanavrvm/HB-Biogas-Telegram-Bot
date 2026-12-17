from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.db import transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from core.models import IntegrationOperation as Job
from core.services.external_resilience import ExternalCircuitOpen, execute_operation, reserve_operation
from .models import PublicationState
from .quota import background, batch_size, metered, record_response, reserve, usage


@override_settings(SHEET_QUOTA_ENABLED=True, SHEET_PUBLICATION_BATCH_SIZE=25)
class PublicationTests(TransactionTestCase):
    def test_rolling_budget_survives_failed_write(self):
        job, _ = reserve_operation(integration='google_sheets', operation_type='test', deduplication_key='quota')
        with background(), metered():
            with transaction.atomic():
                for _ in range(48):
                    reserve('reads')
                transaction.set_rollback(True)
            with self.assertRaises(ExternalCircuitOpen):
                execute_operation(job, lambda: reserve('reads'), attempt_budget=1)
        job.refresh_from_db()
        self.assertEqual(job.attempts, 0)
        self.assertLess(job.next_retry_at, timezone.now() + timedelta(seconds=65))
        with metered():
            reserve('reads')
            reserve('writes')
        self.assertEqual(usage(), {'reads': 49, 'writes': 1})

    def test_provider_backoff_across_workers(self):
        from .quota import QuotaWait, deferred_until
        with metered():
            reserve('writes')
            record_response(SimpleNamespace(status_code=429, headers={'Retry-After': '130'}))
        with metered(), self.assertRaises(QuotaWait):
            try:
                reserve('reads')
            finally:
                self.assertGreater(deferred_until(), timezone.now() + timedelta(seconds=125))

    def test_cron_is_opt_in_and_maintenance_is_paced(self):
        out = StringIO()
        with patch('sheet_publications.management.commands.drain_sheet_publications.dispatch') as send:
            call_command('drain_sheet_publications', '--reminders', stdout=out)
            self.assertIn('DRY RUN', out.getvalue())
            self.assertFalse(PublicationState.objects.exists())
            send.assert_not_called()
            for _ in range(2):
                call_command('drain_sheet_publications', '--apply', '--reminders', stdout=out)
                PublicationState.objects.filter(pk='tick').delete()
            send.assert_called_once()

    def test_alerts_are_deduplicated(self):
        from .health import observe
        with self.assertLogs('sheet_publications.health', level='INFO') as messages:
            for failed in (True, True, True, True, False):
                observe(failed)
        self.assertEqual(len(messages.output), 2)

    def test_busy_live_queues_leave_time_for_legacy(self):
        from sheet_publications.management.commands import drain_sheet_publications as runner
        clock = SimpleNamespace(now=0)
        def consume(deadline, counts, **kwargs):
            clock.now = deadline
        with patch.object(runner, 'time', monotonic=lambda: clock.now), \
                patch.object(runner, 'pending_rows') as pending, \
                patch.object(runner, 'live', side_effect=consume), \
                patch.object(runner, 'drain', return_value=1) as drain:
            pending.return_value.exists.return_value = True
            call_command('drain_sheet_publications', '--apply', stdout=StringIO())
            self.assertGreaterEqual(drain.call_args.kwargs['seconds'], 18)

    def test_match_only_unique_nonempty_keys(self):
        from .reconcile import positions
        self.assertEqual(positions(['', 'A', 'B', 'A'], 5, {'', 'A', 'B'}), {'B': 7})

    def test_bad_layout_does_not_pause_other_destinations(self):
        from .quota import destination_wait, pause_invalid_target
        job = Job(operation_type='test', last_error_code='sheet_schema', metadata={'destination_key': 'A'})
        pause_invalid_target(job)
        self.assertIsNotNone(destination_wait(job))
        job.metadata['destination_key'] = 'B'
        self.assertIsNone(destination_wait(job))

    def test_sizes(self):
        self.assertEqual([batch_size(n) for n in (5, 25, 100, 101)], [5, 10, 15, 25])
        self.assertEqual(batch_size(200, new=True), 10)
