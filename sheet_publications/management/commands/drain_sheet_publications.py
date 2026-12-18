"""One bounded cron tick for both registers. Inspection is read-only."""
import logging
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from complaint_legacy.publication import drain, pending_rows
from complaint_publications.services import RUNNER, cleanup, queued_operations
from complaint_publications.worker import publish
from complaint_workflow.reminders import dispatch, write_missing_route
from core.models import IntegrationOperation, JawabuFarmerMaster
from core.services.durable_jobs import begin_runner, finish_runner
from core.services.portal_publication import PORTAL_PUBLICATION_RUNNER, attempt_publication, queued_publication_operations
from sheet_publications.models import PublicationState
from sheet_publications.quota import BUDGET, background, batch_size, usage

logger = logging.getLogger(__name__)


@transaction.atomic
def claim(key, seconds):
    row, _ = PublicationState.objects.select_for_update().get_or_create(pk=key)
    now = timezone.now().timestamp()
    if row.data.get('until', 0) > now:
        return False
    row.data = {'until': now + seconds}
    row.save()
    return True


def live(deadline, counts, *, capacity=BUDGET):
    seen = set()
    slow = False
    portal_due = 0
    for _ in range(100):
        progress = False
        for runner, queue in ((RUNNER, queued_operations), (PORTAL_PUBLICATION_RUNNER, queued_publication_operations)):
            if deadline - time.monotonic() < 1 or max(usage().values()) >= capacity:
                return
            if runner == PORTAL_PUBLICATION_RUNNER and time.monotonic() < portal_due:
                continue
            jobs = list(queue().exclude(pk__in=seen)[:5 if slow else 101])
            if not jobs:
                continue
            job = jobs[0]
            start = time.monotonic()
            remaining = deadline - start
            if remaining < 1:
                return
            if runner == RUNNER:
                publish(job, seconds=min(20, remaining), batch=jobs[1:])
            else:
                if not JawabuFarmerMaster.objects.filter(pk=job.source_id).exists():
                    IntegrationOperation.objects.filter(pk=job.pk, status=job.status, updated_at=job.updated_at).update(
                        status=IntegrationOperation.STATUS_DEAD_LETTER, last_error_code='source_missing',
                        last_error='Canonical Portal case is no longer available.', next_retry_at=None, updated_at=timezone.now())
                    seen.add(job.pk)
                    progress = True
                    continue
                portal_due = start + getattr(settings, "PORTAL_PUBLICATION_MIN_SPACING_SECONDS", 5) if len(jobs) > 1 else 0
                outcome = attempt_publication(job, max_seconds=min(20, remaining), batch_limit=batch_size(len(jobs)))
                if outcome.get('deferred') or outcome.get('result') is None and not outcome.get('error'):
                    continue
            counts[runner] += 1
            seen.add(job.pk)
            progress = True
            slow = time.monotonic() - start > 5
        if not progress:
            wait = portal_due - time.monotonic()
            if wait <= 0 or portal_due >= deadline - 1:
                return
            time.sleep(wait)


class Command(BaseCommand):
    help = 'Inspect both Sheet queues or run one bounded publication tick.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--reconcile', action='store_true', help='Read a sample of recent published rows.')
        parser.add_argument('--repair-links', action='store_true', help='Refresh exact-match historical comment links during reconciliation.')
        parser.add_argument('--reminders', action='store_true')
        parser.add_argument('--max-seconds', type=int, default=50)

    @background()
    def handle(self, *args, **options):
        seconds = options['max_seconds']
        if not 1 <= seconds <= 50:
            raise CommandError('Use 1 to 50 seconds.')
        from sheet_publications.reconcile import sample
        from core.services.external_resilience import external_call_budget
        if options['repair_links'] and not (options['apply'] and options['reconcile']):
            raise CommandError('Link refresh requires --apply and --reconcile.')
        if not options['apply']:
            if options['reconcile']:
                with external_call_budget(seconds):
                    self.stdout.write(f'Reconciliation preview {sample()}')
            self.stdout.write(f'DRY RUN due complaints={queued_operations().count()} portal={queued_publication_operations().count()} '
                              f'legacy_rows={pending_rows().count()} quota={usage()}')
            return
        if not claim('tick', seconds):
            self.stdout.write('Runner already active.')
            return
        deadline = time.monotonic() + seconds
        counts = {RUNNER: 0, PORTAL_PUBLICATION_RUNNER: 0}
        for key in counts:
            begin_runner(key)
        failed = True
        try:
            if claim('cleanup', 300):
                cleanup()
            if options['reminders'] and claim('reminders', 300):
                try:
                    self.stdout.write(f'Reminders: {dispatch(on_missing=write_missing_route(self.stdout.write), seconds=seconds/4)}')
                except Exception as exc:
                    logger.warning('Reminder dispatch failed (%s)', type(exc).__name__)
            legacy = pending_rows().exists()
            # The legacy drainer declines to start with less than 18 seconds.
            reserve_legacy = legacy and seconds >= 20
            live(deadline - (19 if reserve_legacy else 0), counts,
                 capacity=BUDGET - 8 if reserve_legacy else BUDGET)
            remaining = deadline - time.monotonic()
            if legacy and remaining >= 1 and max(usage().values()) < BUDGET:
                counts[RUNNER] += drain(seconds=remaining, limit=10)
            remaining = deadline - time.monotonic()
            if (options['reconcile'] and remaining >= 10 and max(usage().values()) < BUDGET - 8
                    and not pending_rows().exists() and not queued_operations().exists()
                    and not queued_publication_operations().exists() and claim('reconcile', 900)):
                with external_call_budget(remaining):
                    result = sample(advance=True, repair=options['repair_links'])
                    self.stdout.write(f'Reconciliation {result}')
            failed = False
        finally:
            for key, count in counts.items():
                finish_runner(key, processed_count=count, error_code='runner_failed' if failed else '')
            from sheet_publications.health import observe
            observe(failed)
        self.stdout.write(f'APPLY inspected={counts} quota={usage()}')
