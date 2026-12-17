"""Publication diagnostics. Only the caller knows the viewer's authorized cases."""
import logging
from datetime import timedelta

from django.db.models import Max, Min, Q
from django.utils import timezone

from core.models import IntegrationOperation as Job
from .models import PublicationState
from .quota import usage

logger = logging.getLogger(__name__)
WAITING = (Job.STATUS_PENDING, Job.STATUS_RETRYABLE, Job.STATUS_RUNNING)


def minutes(start):
    return max(0, int((timezone.now() - start).total_seconds() // 60)) if start else 0


def summary(jobs):
    waiting = jobs.filter(status__in=WAITING)
    dates = waiting.aggregate(oldest=Min('created_at'), retry=Min('next_retry_at'))
    last = jobs.filter(status=Job.STATUS_SUCCEEDED).aggregate(last=Max('completed_at'))['last']
    def display(value):
        return timezone.localtime(value).strftime('%d/%m/%Y %H:%M') if value else ''
    return {'waiting': waiting.count(), 'oldest_minutes': minutes(dates['oldest']),
            'last_sync': display(last), 'next_retry': display(dates['retry']), **usage()}


def observe(failed):
    from complaint_publications.services import SHEET_OPERATION
    from core.services.portal_publication import MASTER_OPERATION, INTERNAL_ORDER_OPERATION
    row, _ = PublicationState.objects.get_or_create(pk='runner')
    failures = row.data.get('failures', 0) + 1 if failed else 0
    jobs = Job.objects.filter(operation_type__in=(SHEET_OPERATION, MASTER_OPERATION, INTERNAL_ORDER_OPERATION))
    waiting = jobs.filter(status__in=WAITING)
    age = minutes(waiting.aggregate(oldest=Min('created_at'))['oldest'])
    alerts = set()
    if age >= 5:
        alerts.add('queue_over_15m' if age >= 15 else 'queue_over_5m')
    if failures >= 3:
        alerts.add('runner_failed')
    if max(usage().values()) >= 48:
        alerts.add('quota_pressure')
    if waiting.filter(attempts__gte=3).exists():
        alerts.add('repeated_failures')
    if jobs.filter(~Q(status=Job.STATUS_SUCCEEDED),
                   Q(last_error_code__in=['sheet_schema', 'sheet_configuration']) |
                   Q(metadata__diagnostic__code__in=['sheet_columns_missing', 'sheet_columns_duplicate', 'sheet_header_empty']),
                   updated_at__gte=timezone.now() - timedelta(minutes=15)).exists():
        alerts.add('check_sheet_layout')
    previous = set(row.data.get('alerts', []))
    for code in alerts - previous:
        logger.warning('Sheet alert %s', code)
    for code in previous - alerts:
        logger.info('Sheet recovered %s', code)
    row.data = {'alerts': sorted(alerts), 'failures': failures}
    row.save()
