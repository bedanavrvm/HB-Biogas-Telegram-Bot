import time

from django.core.management.base import BaseCommand, CommandError

from core.services.durable_jobs import begin_runner, finish_runner
from complaint_publications.services import RUNNER, cleanup, queued_operations
from complaint_publications.worker import publish


class Command(BaseCommand):
    help = 'Inspect or drain Complaints publications, including legacy imports. Schedule --apply every five minutes.'

    def add_arguments(self, parser):
        parser.add_argument('--reminders', action='store_true', help='Include verified-workflow reminders after roster review.')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--limit', type=int, default=10)
        parser.add_argument('--max-seconds', type=int, default=50)

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 25 or not 1 <= options['max_seconds'] <= 240:
            raise CommandError('Use --limit 1-25 and --max-seconds 1-240.')
        from complaint_workflow.reminders import dispatch, write_missing_route
        if not options['apply']:
            if options['reminders']:
                self.stdout.write(f'Reminder routing: {dispatch(preview=True, on_missing=write_missing_route(self.stdout.write))}')
            from complaint_legacy.publication import pending_rows
            self.stdout.write(f'DRY RUN: {queued_operations().count()} due publication(s); {pending_rows().values("case_id").distinct().count()} imported case(s) awaiting verified Sheet sync. No outbound calls or cleanup.')
            return
        begin_runner(RUNNER)
        deadline = time.monotonic() + options['max_seconds']
        processed = 0
        try:
            if options['reminders']:
                try:
                    self.stdout.write(f'Reminders: {dispatch(on_missing=write_missing_route(self.stdout.write), seconds=options["max_seconds"] / 4)}')
                except Exception as exc:
                    self.stderr.write(f'Reminders failed ({type(exc).__name__}). Continuing Sheet publication.')
            cleanup()
            from complaint_legacy.publication import drain, pending_rows
            live_until = deadline
            if pending_rows().exists():
                live_until -= max(0, deadline - time.monotonic()) / 3
            # Snapshot IDs so paused, leased or cooling-down work cannot starve this run.
            jobs = list(queued_operations()[:options['limit']])
            for index, job in enumerate(jobs):
                remaining = live_until - time.monotonic()
                if remaining < 1:
                    break
                publish(job, seconds=remaining, batch=jobs[index+1:])
                processed += 1
            remaining = deadline - time.monotonic()
            if remaining >= 1:
                processed += drain(seconds=remaining, limit=options['limit'])
            finish_runner(RUNNER, processed_count=processed)
        except Exception:
            finish_runner(RUNNER, processed_count=processed, error_code='runner_failed')
            raise
        self.stdout.write(f'APPLY: {processed} publication(s) inspected; {queued_operations().count()} remain due; {pending_rows().values("case_id").distinct().count()} imported case(s) awaiting verified Sheet sync.')
