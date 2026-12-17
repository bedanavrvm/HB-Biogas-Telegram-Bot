"""A rolling quota shared by all publishers using the platform service account."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta
import hashlib
import json
import time

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from .models import PublicationState

BUDGET = 48
WINDOW = 60
_current = ContextVar('sheet_budget', default=None)
_background = ContextVar('sheet_background', default=False)


@contextmanager
def background():
    token = _background.set({'headers': {}})
    try:
        yield
    finally:
        _background.reset(token)


@contextmanager
def metered():
    if _current.get() is not None:
        yield
        return
    scope = {'db': None}
    token = _current.set(scope)
    try:
        yield
    finally:
        _current.reset(token)
        if scope['db']:
            scope['db'].close()


def headers_for_tick():
    return (_background.get() or {}).get('headers')


def record_response(response):
    scope = _current.get()
    if scope is None or getattr(response, 'status_code', None) != 429:
        return
    from core.services.external_resilience import retry_after_seconds
    error = QuotaWait()
    error.response = response
    delay = retry_after_seconds(error, attempt=1)
    scope['deferred'] = timezone.now() + timedelta(seconds=delay)
    # Persist outside the publisher transaction even if the SDK wraps this failure.
    if scope['db']:
        _postgres(scope, None, delay)
    elif settings.SHEET_QUOTA_ENABLED:
        with transaction.atomic():
            row, _ = PublicationState.objects.select_for_update().get_or_create(key='quota')
            _take(row.data, None, time.time(), delay)
            row.save()


def _take(data, mode, now, delay=0):
    if delay:
        data['until'] = max(data.get('until', 0), now + delay)
    if data.get('until', 0) > now:
        return data['until']
    for kind in ('reads', 'writes'):
        data[kind] = [stamp for stamp in data.get(kind, []) if stamp > now - WINDOW]
    # Foreground users may consume the final twelve calls in either bucket.
    limit = BUDGET if _background.get() else BUDGET + 12
    if len(data[mode]) >= limit:
        return data[mode][-limit] + WINDOW
    data[mode].append(now)
    return None


def _postgres(scope, mode, delay=0):
    # A failed publication must not roll back a request Google already counted.
    if scope['db'] is None:
        scope['db'] = connection.copy()
        scope['db'].set_autocommit(False)
    db = scope['db']
    try:
        with db.cursor() as cur:
            cur.execute("""INSERT INTO sheets_publication_state (key, data, updated_at)
                VALUES ('quota', '{}', NOW()) ON CONFLICT (key) DO NOTHING""")
            cur.execute("SELECT data::text, extract(epoch from clock_timestamp()) FROM sheets_publication_state WHERE key='quota' FOR UPDATE")
            raw, stamp = cur.fetchone()
            data = json.loads(raw)
            until = _take(data, mode, float(stamp), delay)
            cur.execute("UPDATE sheets_publication_state SET data=%s, updated_at=NOW() WHERE key='quota'", [json.dumps(data)])
        db.commit()
        return until
    except Exception:
        db.rollback()
        raise


def reserve(mode):
    scope = _current.get()
    if scope is None or not settings.SHEET_QUOTA_ENABLED:
        return
    if connection.vendor == 'postgresql':
        until = _postgres(scope, mode)
    else:
        with transaction.atomic():
            row, _ = PublicationState.objects.select_for_update().get_or_create(key='quota')
            until = _take(row.data, mode, time.time())
            row.save()
    if until:
        scope['deferred'] = timezone.now() + timedelta(seconds=max(1, until-time.time()+1))
        raise QuotaWait('Sheet capacity temporarily unavailable.')


class QuotaWait(TimeoutError):
    status_code = 429


def deferred_until():
    return (_current.get() or {}).get('deferred')


def usage():
    state = PublicationState.objects.filter(pk='quota').values_list('data', flat=True).first() or {}
    cutoff = time.time() - WINDOW
    return {mode: sum(t > cutoff for t in state.get(mode, [])) for mode in ('reads', 'writes')}


def batch_size(limit, *, new=False):
    cap = min(limit, settings.SHEET_PUBLICATION_BATCH_SIZE, 10 if new else 25)
    return min(cap, 5 if limit <= 5 else 10 if limit <= 25 else 15 if limit <= 100 else 25)


def _destination_key(job):
    target = job.metadata.get('destination_key') or job.metadata.get('group_id')
    if not target:
        return ''
    return 'destination:' + hashlib.sha256(f'{job.operation_type}/{target}'.encode()).hexdigest()


def pause_invalid_target(job):
    diagnostic = (job.metadata.get('diagnostic') or {}).get('code')
    if job.last_error_code not in {'sheet_configuration', 'sheet_schema', 'http_403', 'http_404'} and diagnostic not in {
        'sheet_columns_missing', 'sheet_columns_duplicate', 'sheet_header_empty',
    }:
        return
    key = _destination_key(job)
    if key:
        PublicationState.objects.update_or_create(pk=key, defaults={'data': {'until': time.time()+300}})


def destination_wait(job):
    key = _destination_key(job)
    if not key or job.metadata.get('retry_of') or job.metadata.get('retry_of_operation_id'):
        return None
    data = PublicationState.objects.filter(pk=key).values_list('data', flat=True).first()
    if data and data.get('until', 0) > time.time():
        return timezone.now() + timedelta(seconds=data['until']-time.time())
    return None
