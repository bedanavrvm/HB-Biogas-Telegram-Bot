"""Bounded, durable retry and circuit-breaker primitives for integrations.

The platform intentionally has no Celery/Redis worker.  These helpers are
therefore synchronous and bounded: they record an operation before each
attempt, make at most the integration-specific number of tries, and leave a
safe retry/dead-letter record for the owning workflow. They never queue work
silently in a process-local thread.
"""

from __future__ import annotations

from datetime import timedelta
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import random
import time
import uuid
from typing import Any, Callable, TypeVar

from django.db import IntegrityError, transaction
from django.conf import settings
from django.utils import timezone

from core.models import IntegrationCircuitState, IntegrationOperation


T = TypeVar('T')
INTEGRATION_MAX_ATTEMPTS = {
    IntegrationOperation.INTEGRATION_DARAJA: 1,
    IntegrationOperation.INTEGRATION_GOOGLE_SHEETS: 4,
    IntegrationOperation.INTEGRATION_GOOGLE_DRIVE: 3,
    IntegrationOperation.INTEGRATION_TELEGRAM: 3,
    IntegrationOperation.INTEGRATION_AFRICAS_TALKING: 1,
    IntegrationOperation.INTEGRATION_ADVANTA: 1,
}
FAILURE_WINDOW = timedelta(minutes=5)
CIRCUIT_OPEN_FOR = timedelta(minutes=10)
CIRCUIT_FAILURE_THRESHOLD = 5
_external_deadline = ContextVar('external_deadline', default=None)


@contextmanager
def external_call_budget(seconds):
    deadline = time.monotonic() + seconds
    outer = _external_deadline.get()
    token = _external_deadline.set(min(outer, deadline) if outer is not None else deadline)
    try:
        yield
    finally:
        _external_deadline.reset(token)


def remaining_external_seconds(default):
    deadline = _external_deadline.get()
    remaining = default if deadline is None else min(default, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError('The external operation reached its execution budget.')
    return max(0.1, remaining)


def budget_google_http(http, timeout):
    """Apply the current composed budget to this instance's httplib2 calls."""
    request = http.request
    def bounded_request(*args, **kwargs):
        remaining = remaining_external_seconds(timeout)
        http.timeout = remaining
        for cached in getattr(http, 'connections', {}).values():
            if hasattr(cached, 'timeout'):
                cached.timeout = remaining
        return request(*args, **kwargs)
    http.request = bounded_request
    return http


def operation_lease_seconds():
    # Cover several bounded gateway calls, not merely one HTTP timeout. The
    # same value must govern queue selection and the locked claim decision.
    return max(120, int(getattr(settings, 'API_REQUEST_TIMEOUT', 10) or 10) * 3)


class ExternalOperationError(RuntimeError):
    """Base safe integration failure; detailed causes remain server-side."""


class ExternalCircuitOpen(ExternalOperationError):
    """The dependency is cooling down after repeated transient failures."""


def redacted_error_code(error: Exception) -> str:
    if getattr(error, 'safe_error_code', None) in {'identity_conflict', 'sheet_configuration', 'sheet_schema', 'sheet_row_changed', 'sheet_row_missing'}:
        return error.safe_error_code
    response = getattr(error, 'response', None)
    status = getattr(response, 'status_code', None) or getattr(error, 'status_code', None)
    if status:
        return f'http_{int(status)}'
    from requests.exceptions import Timeout
    if isinstance(error, (TimeoutError, Timeout)):
        return 'timeout'
    text = f"{error} {getattr(error, 'description', '')}".lower()
    if 'timeout' in text:
        return 'timeout'
    if any(marker in text for marker in ('rate_limit', 'quota', '429', 'resource_exhausted')):
        return 'rate_limited'
    if any(marker in text for marker in ('connection', 'network', 'temporarily unavailable', 'service unavailable')):
        return 'network'
    return 'external_error'


def is_transient_external_error(error: Exception) -> bool:
    """Retry only network failures, 429s and server-side failures."""
    from requests.exceptions import Timeout
    if isinstance(error, (TimeoutError, Timeout)):
        return True
    response = getattr(error, 'response', None)
    status = getattr(response, 'status_code', None) or getattr(error, 'status_code', None)
    try:
        if status is not None:
            return int(status) == 429 or int(status) >= 500
    except (TypeError, ValueError):
        pass
    text = f"{error} {getattr(error, 'description', '')}".lower()
    return any(
        marker in text
        for marker in (
            'timeout', 'timed out', 'connection reset', 'connection error',
            'network is unreachable', 'temporarily unavailable', '429',
            'rate_limit', 'quota exceeded', 'resource_exhausted', '503', '502', '504',
        )
    )


def retry_after_seconds(error: Exception, *, attempt: int, random_value: Callable[[], float] = random.random) -> float:
    """Honor Retry-After where exposed; otherwise use capped exponential jitter."""
    response = getattr(error, 'response', None)
    headers = getattr(response, 'headers', {}) or getattr(error, 'headers', {}) or {}
    raw = headers.get('Retry-After') or headers.get('retry-after')
    status = getattr(response, 'status_code', None) or getattr(error, 'status_code', None)
    quota_failure = str(status) == '429' or redacted_error_code(error) == 'rate_limited'
    try:
        if raw is not None:
            wait = max(0.0, min(600.0, float(raw)))
            return max(60.0, wait) if quota_failure else wait
    except (TypeError, ValueError):
        pass
    if quota_failure:
        # Sheets quotas refill per minute. A 1-4 second retry can immediately
        # hit the same quota again when a staff member reopens the Portal.
        return min(600.0, 60.0 * (2 ** max(0, attempt - 1))) + random_value() * 5.0
    return min(60.0, (2 ** max(0, attempt - 1)) + random_value())


def payload_digest(value: Any) -> str:
    """Hash an operation identity without retaining customer or document data."""
    return hashlib.sha256(repr(value).encode('utf-8', errors='replace')).hexdigest()


def _safe_error(error: Exception) -> str:
    # Do not retain tokens, raw Google error JSON, or document content in the
    # durable operations register. The owning service has its normal secure log.
    return f'{type(error).__name__}: external integration did not complete.'


def reserve_operation(
    *,
    integration: str,
    operation_type: str,
    deduplication_key: str,
    source_model: str = '',
    source_id: str = '',
    request_id: str = '',
    requested_by=None,
    requested_by_label: str = '',
    operation_payload: Any = None,
    metadata: dict | None = None,
    max_attempts: int | None = None,
) -> tuple[IntegrationOperation, bool]:
    """Create one durable operation, returning an existing replay safely."""
    defaults = {
        'integration': integration,
        'operation_type': str(operation_type)[:80],
        'source_model': str(source_model)[:120],
        'source_id': str(source_id)[:128],
        'request_id': str(request_id)[:128],
        'requested_by': requested_by,
        'requested_by_label': str(requested_by_label)[:255],
        'payload_digest': payload_digest(operation_payload) if operation_payload is not None else '',
        'metadata': dict(metadata or {}),
        'max_attempts': max(1, int(max_attempts or INTEGRATION_MAX_ATTEMPTS.get(integration, 1))),
    }
    try:
        with transaction.atomic():
            operation, created = IntegrationOperation.objects.get_or_create(
                deduplication_key=str(deduplication_key)[:255],
                defaults=defaults,
            )
    except IntegrityError:
        operation = IntegrationOperation.objects.get(deduplication_key=str(deduplication_key)[:255])
        created = False
    return operation, created


def _claim_circuit(integration: str, *, now):
    with transaction.atomic():
        circuit, _ = IntegrationCircuitState.objects.select_for_update().get_or_create(integration=integration)
        if circuit.status == IntegrationCircuitState.STATUS_OPEN:
            if circuit.next_probe_at and circuit.next_probe_at > now:
                raise ExternalCircuitOpen('This integration is temporarily unavailable. Retry after its recovery check.')
            circuit.status = IntegrationCircuitState.STATUS_HALF_OPEN
            circuit.next_probe_at = now + timedelta(seconds=120)
            circuit.save(update_fields=['status', 'next_probe_at', 'updated_at'])
        elif circuit.status == IntegrationCircuitState.STATUS_HALF_OPEN:
            if circuit.next_probe_at and circuit.next_probe_at > now:
                raise ExternalCircuitOpen('This integration is running its recovery check. Try again shortly.')
            circuit.next_probe_at = now + timedelta(seconds=120)
            circuit.save(update_fields=['next_probe_at', 'updated_at'])
        return circuit


def _record_circuit_success(integration: str, *, now) -> None:
    with transaction.atomic():
        circuit, _ = IntegrationCircuitState.objects.select_for_update().get_or_create(integration=integration)
        circuit.status = IntegrationCircuitState.STATUS_CLOSED
        circuit.consecutive_failures = 0
        circuit.failure_window_started_at = None
        circuit.opened_at = None
        circuit.next_probe_at = None
        circuit.last_failure_code = ''
        circuit.last_success_at = now
        circuit.save()


def _record_circuit_failure(integration: str, error: Exception, *, now) -> None:
    with transaction.atomic():
        circuit, _ = IntegrationCircuitState.objects.select_for_update().get_or_create(integration=integration)
        if (integration != IntegrationOperation.INTEGRATION_GOOGLE_SHEETS or circuit.status != circuit.STATUS_HALF_OPEN) and (
                not circuit.failure_window_started_at or now - circuit.failure_window_started_at > FAILURE_WINDOW):
            circuit.failure_window_started_at = now
            circuit.consecutive_failures = 0
        circuit.consecutive_failures += 1
        circuit.last_failure_code = redacted_error_code(error)
        if circuit.status == IntegrationCircuitState.STATUS_HALF_OPEN or circuit.consecutive_failures >= CIRCUIT_FAILURE_THRESHOLD:
            circuit.status = IntegrationCircuitState.STATUS_OPEN
            circuit.opened_at = now
            cooldown = CIRCUIT_OPEN_FOR
            if integration == IntegrationOperation.INTEGRATION_GOOGLE_SHEETS:
                step = min(4, max(0, circuit.consecutive_failures - CIRCUIT_FAILURE_THRESHOLD))
                cooldown = timedelta(seconds=(30, 60, 120, 300, 600)[step])
            circuit.next_probe_at = now + cooldown
        circuit.save()


def _mark_attempt(
    operation_id, *, now, min_spacing_seconds: int = 0,
    paced_operation_types: tuple[str, ...] = (),
    claim_guard: Callable[[IntegrationOperation], bool] | None = None,
) -> IntegrationOperation | None:
    with transaction.atomic():
        if min_spacing_seconds and paced_operation_types:
            # Serialize Portal publication claims across Gunicorn workers and
            # scheduled commands.  The circuit row is a durable mutex, not a
            # process-local timer.  PostgreSQL SELECT FOR UPDATE enforces this.
            IntegrationCircuitState.objects.select_for_update().get_or_create(
                integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
            )
        operation = IntegrationOperation.objects.select_for_update().get(pk=operation_id)
        if claim_guard is not None and not claim_guard(operation):
            return None
        if operation.status in (IntegrationOperation.STATUS_SUCCEEDED, IntegrationOperation.STATUS_DEAD_LETTER):
            return None
        if operation.next_retry_at and operation.next_retry_at > now:
            return None
        # A web worker can be recycled while an outbound request is in flight.
        # Do not let a second Mini App retry run the same operation at once;
        # after the bounded lease, a later request may safely reclaim it.
        if operation.status == IntegrationOperation.STATUS_RUNNING:
            lease_seconds = operation_lease_seconds()
            if operation.last_attempt_at and (now - operation.last_attempt_at).total_seconds() < lease_seconds:
                return None
            operation.status = IntegrationOperation.STATUS_RETRYABLE
        # The final allowed attempt still owns its live lease. A polling caller
        # must not dead-letter it before its accepted remote result arrives.
        if operation.attempts >= operation.max_attempts:
            operation.status = IntegrationOperation.STATUS_DEAD_LETTER
            operation.next_retry_at = None
            operation.save(update_fields=['status', 'next_retry_at', 'updated_at'])
            return None
        if min_spacing_seconds and paced_operation_types:
            most_recent = IntegrationOperation.objects.filter(
                integration=operation.integration,
                operation_type__in=paced_operation_types,
                last_attempt_at__isnull=False,
            ).exclude(pk=operation.pk).order_by('-last_attempt_at').values_list('last_attempt_at', flat=True).first()
            due_at = most_recent + timedelta(seconds=min_spacing_seconds) if most_recent else None
            if due_at and due_at > now:
                operation.next_retry_at = due_at
                operation.save(update_fields=['status', 'next_retry_at', 'updated_at'])
                return None
        operation.status = IntegrationOperation.STATUS_RUNNING
        operation.metadata = {**(operation.metadata or {}), 'attempt_token': uuid.uuid4().hex}
        operation.attempts += 1
        operation.last_attempt_at = now
        operation.next_retry_at = None
        operation.last_error_code = ''
        operation.last_error = ''
        operation.save()
        return operation


def _mark_success(operation_id, *, now, result: Any, attempt_token: str) -> bool:
    with transaction.atomic():
        operation = IntegrationOperation.objects.select_for_update().get(pk=operation_id)
        if operation.status != IntegrationOperation.STATUS_RUNNING or not attempt_token or (
            (operation.metadata or {}).get('attempt_token') != attempt_token
        ):
            return False
        operation.status = IntegrationOperation.STATUS_SUCCEEDED
        operation.completed_at = now
        operation.next_retry_at = None
        metadata = dict(operation.metadata or {})
        # Result identity must be operationally useful but non-sensitive.
        metadata['result_digest'] = payload_digest(result)
        if isinstance(result, dict):
            safe_result = {
                key: str(result[key])[:1000]
                for key in ('id', 'webViewLink', 'url', 'message_id', 'action')
                if result.get(key)
            }
            if safe_result:
                metadata['result'] = safe_result
        operation.metadata = metadata
        operation.save()
        return True


def _mark_failure(operation_id, error: Exception, *, now, retryable: bool, attempt_token: str) -> IntegrationOperation:
    with transaction.atomic():
        operation = IntegrationOperation.objects.select_for_update().get(pk=operation_id)
        if operation.status != IntegrationOperation.STATUS_RUNNING or not attempt_token or (
            (operation.metadata or {}).get('attempt_token') != attempt_token
        ):
            operation.outcome_accepted = False
            return operation
        operation.outcome_accepted = True
        operation.last_error_code = redacted_error_code(error)
        operation.last_error = _safe_error(error)
        if retryable and operation.attempts < operation.max_attempts:
            operation.status = IntegrationOperation.STATUS_RETRYABLE
            delay = retry_after_seconds(error, attempt=operation.attempts)
            if operation.integration == IntegrationOperation.INTEGRATION_GOOGLE_SHEETS:
                from requests.exceptions import Timeout
                minimum = 10 if isinstance(error, (TimeoutError, Timeout)) or isinstance(error.__cause__, (TimeoutError, Timeout)) else 15
                delay = max(delay, min(300, minimum * 2 ** (operation.attempts-1)) + random.random()*3)
            operation.next_retry_at = now + timedelta(seconds=delay)
        else:
            operation.status = IntegrationOperation.STATUS_DEAD_LETTER
            operation.next_retry_at = None
        operation.save()
        if operation.integration == IntegrationOperation.INTEGRATION_GOOGLE_SHEETS:
            from sheet_publications.quota import pause_invalid_target
            pause_invalid_target(operation)
        return operation


def execute_operation(
    operation: IntegrationOperation,
    action: Callable[[], T],
    *,
    sleeper: Callable[[float], None] = time.sleep,
    random_value: Callable[[], float] = random.random,
    attempt_budget: int | None = None,
    min_spacing_seconds: int = 0,
    paced_operation_types: tuple[str, ...] = (),
    claim_guard: Callable[[IntegrationOperation], bool] | None = None,
) -> T | None:
    """Run a reserved operation with bounded retry and durable outcomes.

    A prior successful operation is an idempotent replay.  Simple safe SDK
    identifiers (for example a Drive file id/link) are returned when retained;
    callers otherwise use their own canonical local record.
    """
    operation.refresh_from_db()
    if operation.status == IntegrationOperation.STATUS_SUCCEEDED:
        return (operation.metadata or {}).get('result')
    if operation.status == IntegrationOperation.STATUS_DEAD_LETTER:
        raise ExternalOperationError('This integration operation has exhausted its retry budget. Use the owning workflow\'s explicit retry action after review.')
    remaining_attempts = max(0, int(operation.max_attempts) - int(operation.attempts))
    # Even when no attempts remain, the locked claim distinguishes a live final
    # attempt (safe no-op) from expired/exhausted work (explicit failure).
    attempts_this_call = max(1, remaining_attempts)
    if attempt_budget is not None:
        attempts_this_call = max(1, min(remaining_attempts, int(attempt_budget)))
    last_error: Exception | None = None
    for attempt in range(1, attempts_this_call + 1):
        now = timezone.now()
        current = _mark_attempt(
            operation.pk, now=now,
            min_spacing_seconds=min_spacing_seconds,
            paced_operation_types=paced_operation_types,
            claim_guard=claim_guard,
        )
        if current is None:
            # Another request has the short execution lease.  Treat this as a
            # safe no-op rather than duplicating an external write.
            operation.refresh_from_db()
            if operation.status == IntegrationOperation.STATUS_DEAD_LETTER:
                raise ExternalOperationError('This integration operation has exhausted its retry budget. Use the owning workflow\'s explicit retry action after review.')
            return (operation.metadata or {}).get('result') if operation.status == IntegrationOperation.STATUS_SUCCEEDED else None
        attempt_token = current.metadata['attempt_token']
        # Callbacks retaining the originally reserved object can fence their
        # own auxiliary evidence against this exact claim as well.
        operation.metadata = current.metadata
        until = None
        try:
            if operation.integration == IntegrationOperation.INTEGRATION_GOOGLE_SHEETS:
                from sheet_publications.quota import destination_wait
                until = destination_wait(operation)
                if until:
                    raise ExternalCircuitOpen('Waiting for Sheet configuration review.')
            _claim_circuit(operation.integration, now=now)
            result = action()
        except Exception as error:  # external SDK errors are intentionally normalized below
            last_error = error
            transient = is_transient_external_error(error)
            # A circuit cooldown is not an exhausted workflow failure.
            if operation.integration == IntegrationOperation.INTEGRATION_GOOGLE_SHEETS:
                from sheet_publications.quota import deferred_until
                until = until or deferred_until()
            if until or isinstance(error, ExternalCircuitOpen):
                with transaction.atomic():
                    saved = IntegrationOperation.objects.select_for_update().get(pk=operation.pk)
                    if saved.status == IntegrationOperation.STATUS_RUNNING and saved.metadata.get('attempt_token') == attempt_token:
                        if not until:
                            circuit = IntegrationCircuitState.objects.get(integration=operation.integration)
                            until = circuit.next_probe_at or timezone.now() + CIRCUIT_OPEN_FOR
                        elif not isinstance(error, ExternalCircuitOpen):
                            saved.last_error_code = 'sheet_capacity'
                        else:
                            saved.last_error_code = 'sheet_configuration'
                        saved.status = IntegrationOperation.STATUS_RETRYABLE
                        saved.attempts -= 1
                        saved.next_retry_at = until
                        saved.save()
                if not isinstance(error, ExternalCircuitOpen):
                    raise ExternalCircuitOpen('Waiting for available Sheet capacity.') from None
                raise
            saved = _mark_failure(operation.pk, error, now=timezone.now(), retryable=transient, attempt_token=attempt_token)
            if not getattr(saved, 'outcome_accepted', False):
                return None
            _record_circuit_failure(operation.integration, error, now=timezone.now()) if transient else None
            if not transient or saved.status == IntegrationOperation.STATUS_DEAD_LETTER:
                raise ExternalOperationError('The external integration could not complete. Retry from the workflow when it is available.') from error
            if attempt < attempts_this_call:
                sleeper(max(0.0, (saved.next_retry_at - timezone.now()).total_seconds()))
                continue
            break
        if not _mark_success(operation.pk, now=timezone.now(), result=result, attempt_token=attempt_token):
            return None
        _record_circuit_success(operation.integration, now=timezone.now())
        return result
    raise ExternalOperationError('The external integration could not complete. Retry from the workflow when it is available.') from last_error


def execute_guarded_read(
    integration: str,
    action: Callable[[], T],
    *,
    attempt_budget: int = 1,
    sleeper: Callable[[float], None] = time.sleep,
    random_value: Callable[[], float] = random.random,
) -> T:
    """Run a non-durable, read-only external call behind the shared circuit.

    Suggestions and similar advisory reads must not create a durable operation
    row for every keystroke. They still need the same persisted circuit state,
    bounded retry policy, and transient-failure classification as write-side
    integrations. The caller owns its staff-safe fallback.
    """
    attempts = max(1, min(2, int(attempt_budget or 1)))
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        _claim_circuit(str(integration), now=timezone.now())
        try:
            result = action()
        except Exception as error:
            last_error = error
            transient = is_transient_external_error(error)
            if transient:
                _record_circuit_failure(str(integration), error, now=timezone.now())
            if transient and attempt < attempts:
                sleeper(retry_after_seconds(error, attempt=attempt, random_value=random_value))
                continue
            raise
        _record_circuit_success(str(integration), now=timezone.now())
        return result
    raise ExternalOperationError('The external read could not complete.') from last_error


def integration_readiness() -> dict[str, Any]:
    """Return stored state only. This must never make an outbound request."""
    circuits = {
        row.integration: {
            'status': row.status,
            'consecutive_failures': row.consecutive_failures,
            'next_probe_at': row.next_probe_at.isoformat() if row.next_probe_at else None,
            'last_success_at': row.last_success_at.isoformat() if row.last_success_at else None,
        }
        for row in IntegrationCircuitState.objects.all()
    }
    pending = IntegrationOperation.objects.filter(
        status__in=[IntegrationOperation.STATUS_RETRYABLE, IntegrationOperation.STATUS_DEAD_LETTER]
    ).count()
    last_probe = IntegrationOperation.objects.filter(operation_type='readiness_probe').order_by('-updated_at').first()
    return {
        'circuits': circuits,
        'operations_requiring_attention': pending,
        'last_probe_at': last_probe.updated_at.isoformat() if last_probe else None,
    }
