"""Bounded independent publisher, with fenced progress and retained receipts."""
import hashlib
import json
import logging
import random
from copy import copy
from datetime import timedelta
from email.utils import parsedate_to_datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from requests.exceptions import ConnectionError as RequestConnectionError, Timeout

from core.services.miniapp_deletion_sheets import guarded_publication
from core.services.sheets import measure_sheet_calls
from core.models import CaseUpdate, ComplaintCaseControl, GroupSheetConfiguration, IntegrationOperation, ParsedMessage
from core.services import complaint_cases as cases
from core.services.external_resilience import execute_operation, external_call_budget, ExternalCircuitOpen, operation_lease_seconds
from core.services.group_config import GroupConfig
from .models import UploadFile
from .services import DRIVE_OPERATION, SHEET_OPERATION, queue_sheet


class PublicationUnavailable(RuntimeError):
    status_code = 503


def _claim(operation):
    if operation.operation_type == DRIVE_OPERATION:
        return UploadFile.objects.filter(pk=operation.source_id, evidence__isnull=False).exists()
    control = ComplaintCaseControl.objects.select_for_update().filter(pk=operation.source_id).first()
    if not control:
        return False
    return not IntegrationOperation.objects.filter(operation_type=SHEET_OPERATION, source_id=operation.source_id,
        status='running', last_attempt_at__gt=timezone.now() - timedelta(seconds=operation_lease_seconds())
        ).exclude(pk=operation.pk).exists()


@guarded_publication
def _publish_register(group, service, leader, records, candidates):
    """The deletion guard holds the register mutex. Failed batches roll back follower claims."""
    from core.services.complaint_publication import snapshot_values, validate_publication_target
    from core.services.external_resilience import _mark_attempt, _mark_success
    from .services import queued_operations

    now = timezone.now()
    controls = {str(c.pk): c for c in ComplaintCaseControl.objects.select_related('parsed_message').filter(
        parsed_message__in=records, parsed_message__group_id=group.group_id, addressed_to='HB')}
    if leader.source_id not in controls:
        raise PublicationUnavailable('Complaint ownership changed.')
    existing = controls[leader.source_id].parsed_message.synced_to_sheets
    jobs = [leader]
    selected = {leader.source_id}
    for job in candidates:
        control = controls.get(job.source_id)
        if not control or job.source_id in selected or control.parsed_message.synced_to_sheets != existing:
            continue
        claimed = _mark_attempt(job.pk, now=now, claim_guard=_claim)
        if claimed:
            jobs.append(claimed)
            selected.add(job.source_id)
    # Only jobs present before reading evidence can be covered by this snapshot.
    covered = list(queued_operations().filter(operation_type=SHEET_OPERATION, metadata__group_id=group.group_id,
        source_id__in=selected, status__in=['pending', 'retryable_failure'], created_at__lte=now)
        .values_list('pk', 'source_id', 'metadata'))
    snapshots = {}
    for job in jobs:
        control = controls[job.source_id]
        case = control.parsed_message
        if not cases.complaint_sheet_projection_enabled(group, case) or control.reference_number in snapshots:
            raise PublicationUnavailable('Invalid Complaint destination or duplicate reference.')
        updates, runs = snapshot_values(case)
        initial = None if case.synced_to_sheets else service.schema.values_for_message(case)
        snapshots[control.reference_number] = (updates, runs, initial)
    from sheet_publications.quota import headers_for_tick
    cache = headers_for_tick()
    key = (group.group_id, group.sheet_id, group.sheet_name)
    # Both create and edit recheck the fingerprint immediately before mutation.
    if cache is not None and key in cache:
        service._operation_headers = cache[key]
    else:
        validate_publication_target(service)
        if cache is not None:
            cache[key] = service._operation_headers
    if not IntegrationOperation.objects.filter(pk=leader.pk, status='running',
            metadata__attempt_token=leader.metadata['attempt_token']).exists():
        raise PublicationUnavailable('The publication lease changed.')
    try:
        service.write_complaint_snapshots(snapshots)
    except ValueError as exc:
        raise PublicationUnavailable('Could not verify the Complaint register.') from exc

    finished = timezone.now()
    for job in jobs:
        control = controls[job.source_id]
        case = control.parsed_message
        if not case.synced_to_sheets:
            ParsedMessage.objects.filter(pk=case.pk).update(synced_to_sheets=True, synced_at=finished,
                sync_attempts=case.sync_attempts+1, last_sync_error='', sheet_id=group.sheet_id, sheet_name=group.sheet_name or '')
        ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
            sync_status='success', sync_error='', last_sync_at=finished)
        CaseUpdate.objects.filter(parsed_message=case, created_at__lte=now,
            sync_status__in=['pending','failed']).update(sync_status='success', sync_error='')
        if job.pk != leader.pk and not _mark_success(job.pk, now=finished, result={'action':'published'},
                                                     attempt_token=job.metadata['attempt_token']):
            raise PublicationUnavailable('The publication lease changed.')
    ids = [pk for pk, source, meta in covered if meta.get('revision', -1) <= controls[source].revision]
    coalesced = IntegrationOperation.objects.filter(pk__in=ids, status__in=['pending','retryable_failure']).update(
        status='succeeded', completed_at=finished, next_retry_at=None, last_error='', last_error_code='')
    logging.getLogger(__name__).info('Complaints Sheet verified rows=%s coalesced=%s queue_age_s=%.1f',
        len(jobs), coalesced, (finished-leader.created_at).total_seconds())
    return True


def ensure_link_viewer(service, file_id):
    permissions = service.permissions()
    result = permissions.list(fileId=file_id, supportsAllDrives=True,
                              fields='permissions(type,role,allowFileDiscovery)').execute()
    for permission in result.get('permissions', []):
        if permission.get('type') == 'anyone':
            if permission.get('role') != 'reader' or permission.get('allowFileDiscovery'):
                raise PublicationUnavailable('Unexpected existing Drive permissions.')
            return
    permissions.create(fileId=file_id, supportsAllDrives=True,
                       body={'type': 'anyone', 'role': 'reader', 'allowFileDiscovery': False}).execute()


@measure_sheet_calls
def publish(operation, *, seconds=40, batch=()):
    row = GroupSheetConfiguration.objects.filter(group_id=operation.metadata.get('group_id')).first()
    if not row:
        IntegrationOperation.objects.filter(pk=operation.pk).update(status='dead_letter', last_error_code='source_group_missing', next_retry_at=None)
        return {'missing': True}
    def pause():
        stale = timezone.now() - timedelta(seconds=operation_lease_seconds())
        IntegrationOperation.objects.filter(pk=operation.pk).filter(Q(status__in=[IntegrationOperation.STATUS_PENDING, IntegrationOperation.STATUS_RETRYABLE]) |
            Q(status='running', last_attempt_at__lte=stale)).update(status=IntegrationOperation.STATUS_RETRYABLE, next_retry_at=timezone.now() + timedelta(minutes=15))
        return {'paused': True}
    group = GroupConfig(**row.as_group_config_kwargs())
    file = UploadFile.objects.filter(pk=operation.source_id).select_related('evidence__parsed_message', 'attempt') .first() if operation.operation_type == DRIVE_OPERATION else None
    control = ComplaintCaseControl.objects.filter(pk=operation.source_id).select_related('parsed_message').first() if operation.operation_type == SHEET_OPERATION else None
    if (operation.operation_type == DRIVE_OPERATION and (not file or not file.evidence_id)) or (
            operation.operation_type == SHEET_OPERATION and not control):
        IntegrationOperation.objects.filter(pk=operation.pk).update(status='dead_letter', last_error_code='source_missing', next_retry_at=None)
        return {'missing': True}
    if control and control.addressed_to == 'JBL':
        def not_required():
            ComplaintCaseControl.objects.filter(pk=control.pk).update(sync_status='not_required', sync_error='')
            return {'action': 'not_required'}
        return execute_operation(operation, not_required, attempt_budget=1, claim_guard=_claim)
    if not row.enabled or (operation.operation_type == SHEET_OPERATION and not cases.complaint_sheet_projection_enabled(group)):
        return pause()

    def progress(received, uri):
        with transaction.atomic():
            job = IntegrationOperation.objects.select_for_update().get(pk=operation.pk)
            if job.status != 'running' or job.metadata.get('attempt_token') != operation.metadata.get('attempt_token'):
                raise PublicationUnavailable('The publication lease changed.')
            # A live transfer renews the same fenced lease; it never becomes a second writer.
            job.last_attempt_at = timezone.now()
            job.save(update_fields=['last_attempt_at', 'updated_at'])
            UploadFile.objects.filter(evidence_id=file.evidence_id, operation=job).update(
                published_bytes=max(0, min(int(received), file.size)), resumable_uri=uri, updated_at=timezone.now())

    def send():
        with external_call_budget(seconds):
            if file:
                if file.evidence.upload_status == 'success':
                    now = timezone.now()
                    UploadFile.objects.filter(evidence_id=file.evidence_id, published_at__isnull=True).update(
                        published_bytes=file.size, published_at=now, purge_after=now + timedelta(hours=24), resumable_uri='')
                    queue_sheet(group, file.evidence.parsed_message, evidence=file.evidence)
                    return {'id': file.evidence.drive_file_id}
                if file.content is None:
                    raise ValueError('The retained payload is missing.')
                if len(file.content) != file.size or hashlib.sha256(bytes(file.content)).hexdigest() != file.content_hash:
                    raise ValueError('The retained payload does not match its verified receipt.')
                from core.services.order_approval import GoogleDriveMediaStorage
                storage = GoogleDriveMediaStorage()
                file_id, url = file.evidence.drive_file_id, file.evidence.drive_url
                if not file_id:
                    file_id, url = storage.upload(data=bytes(file.content),
                        filename=file.evidence.storage_filename, mime_type=file.mime_type,
                        id_number=f'CASE_{file.evidence.parsed_message.message_id}', received_at=file.evidence.created_at,
                        group_config=group, workflow_key='Complaint Cases', record_type='Case',
                        record_key=file.evidence.parsed_message.message_id, publication_key=f'complaint-evidence:{file.evidence_id}',
                        progress_callback=progress, resumable_uri=file.resumable_uri)
                    # Checkpoint the verified upload before granting access. A retry only reconciles permissions.
                    with transaction.atomic():
                        job = IntegrationOperation.objects.select_for_update().get(pk=operation.pk)
                        if job.status != 'running' or job.metadata.get('attempt_token') != operation.metadata.get('attempt_token'):
                            raise PublicationUnavailable('The publication lease changed.')
                        file.evidence.drive_file_id = file_id
                        file.evidence.drive_url = url
                        file.evidence.save(update_fields=['drive_file_id', 'drive_url'])
                if operation.metadata.get('link_viewer') is True:
                    ensure_link_viewer(storage.service, file_id)
                with transaction.atomic():
                    job = IntegrationOperation.objects.select_for_update().get(pk=operation.pk)
                    if job.status != 'running' or job.metadata.get('attempt_token') != operation.metadata.get('attempt_token'):
                        raise PublicationUnavailable('The publication lease changed.')
                    file.evidence.drive_file_id, file.evidence.drive_url = file_id, url
                    file.evidence.upload_status, file.evidence.upload_error = 'success', ''
                    file.evidence.save(update_fields=['drive_file_id', 'drive_url', 'upload_status', 'upload_error'])
                    now = timezone.now()
                    UploadFile.objects.filter(evidence_id=file.evidence_id).update(published_bytes=file.size,
                        published_at=now, purge_after=now + timedelta(hours=24), resumable_uri='', updated_at=now)
                    from core.services.compliance_audit import record_event
                    record_event(workflow='complaint_cases', action='complaint.evidence.published', origin='system',
                        subject_type='complaint_case', subject_id=str(file.evidence.parsed_message_id),
                        source_model='ComplaintCaseEvidence', source_event_id=str(file.evidence_id),
                        deduplication_key=f'complaint-publication-complete:{file.evidence_id}',
                        metadata={'operation': str(operation.pk), 'size': file.size})
                queue_sheet(group, file.evidence.parsed_message, evidence=file.evidence)
                return {'id': file_id}
            case = ParsedMessage.objects.get(pk=control.parsed_message_id)
            from core.services.complaint_publication import validate_publication_target
            service = cases.get_sheets_service(sheet_id=group.sheet_id, sheet_name=group.sheet_name,
                                               sheet_schema=group.sheet_schema_config)
            if getattr(service, '_is_strict_complaint_register', False) is True:
                # Retry failed batches individually so one bad row cannot block the others.
                from sheet_publications.quota import batch_size
                limit = batch_size(len(batch)+1, new=not case.synced_to_sheets)
                candidates = [j for j in batch if j.operation_type == SHEET_OPERATION and
                    j.metadata.get('group_id') == group.group_id and j.source_id != operation.source_id
                    and j.attempts == 0][:limit - 1] if not operation.attempts else []
                records = [case] + list(ParsedMessage.objects.filter(group_id=group.group_id,
                    complaint_control__pk__in=[j.source_id for j in candidates], synced_to_sheets=case.synced_to_sheets))
                # Initialize the shared client before copying per-attempt header state.
                if not service.is_available():
                    raise PublicationUnavailable('Complaint Sheet unavailable.')
                while True:
                    try:
                        if _publish_register(group, copy(service), operation, records, candidates) is not True:
                            raise PublicationUnavailable('Complaint publication paused.')
                        break
                    except Exception as exc:
                        # Shrink only deterministic row failures. Never replay an uncertain remote write here.
                        from core.services.sheets import InvalidBatch
                        invalid = isinstance(exc.__cause__ or exc, InvalidBatch)
                        if not candidates or not (invalid or getattr(getattr(exc, 'response', None), 'status_code', None) == 400):
                            raise
                        candidates = candidates[:len(candidates)//2]
                return {'action': 'published'}
            validate_publication_target(service)
            succeeded = case.synced_to_sheets or cases.sync_new_case_to_sheet(group, case)
            if succeeded:
                succeeded = cases.update_sheet_case(group, case, {})
            if not succeeded:
                # shortcut: legacy Sheet booleans lose provider headers; use typed failures when that adapter is upgraded.
                raise PublicationUnavailable('The saved Complaint snapshot is awaiting publication.')
            operation.metadata.pop('diagnostic', None)
            IntegrationOperation.objects.filter(pk=operation.pk).update(metadata=operation.metadata)
            ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
                sync_status='success', sync_error='', last_sync_at=timezone.now())
            CaseUpdate.objects.filter(parsed_message=case, created_at__lte=operation.created_at, sync_status__in=['pending', 'failed']).update(sync_status='success', sync_error='')
            return {'action': 'published'}

    retry_not_before = None

    def call():
        nonlocal retry_not_before
        try:
            return send()
        except Exception as error:
            failure_source = error
            while failure_source.__cause__ is not None and not (
                    getattr(failure_source, 'resp', None) or getattr(failure_source, 'status_code', None)):
                failure_source = failure_source.__cause__
            response = getattr(failure_source, 'resp', None)
            diagnostic = getattr(failure_source, 'publication_diagnostic', None)
            if diagnostic:
                operation.metadata = {**operation.metadata, 'diagnostic': diagnostic}
                IntegrationOperation.objects.filter(pk=operation.pk).update(metadata=operation.metadata)
            code = getattr(response, 'status', None) or getattr(failure_source, 'status_code', None)
            http = getattr(failure_source, 'response', None)
            if http is not None:
                code = http.status_code
                response = http.headers
            if isinstance(failure_source, (TimeoutError, Timeout, RequestConnectionError)):
                code = 503
            if code == 403:
                try:
                    details = json.loads(getattr(failure_source, 'content', getattr(http, 'content', b'{}'))).get('error', {}).get('errors', [])
                    if any(item.get('reason') in {'rateLimitExceeded', 'userRateLimitExceeded'} for item in details):
                        code = 429
                except (ValueError, TypeError, AttributeError):
                    pass
            if code:
                failure = PublicationUnavailable('The external publication did not complete.')
                failure.status_code = int(code)
                failure.headers = response or getattr(failure_source, 'headers', {})
                raw = failure.headers.get('Retry-After') or failure.headers.get('retry-after')
                if raw:
                    try:
                        retry_not_before = timezone.now() + timedelta(seconds=max(0, float(raw)))
                    except (ValueError, TypeError, OverflowError):
                        try:
                            value = parsedate_to_datetime(raw)
                            if timezone.is_aware(value):
                                retry_not_before = value
                        except (ValueError, TypeError, OverflowError):
                            pass
                raise failure from None
            raise

    try:
        return execute_operation(operation, call, attempt_budget=1, claim_guard=_claim)
    except Exception as error:
        operation.refresh_from_db()
        if operation.status == IntegrationOperation.STATUS_RETRYABLE and not isinstance(error, ExternalCircuitOpen) and (file or retry_not_before):
            delay = min(3600, 60 * 2 ** max(0, operation.attempts - 1) + random.uniform(0, 5)) if file else 0
            due = max(operation.next_retry_at or timezone.now(), timezone.now() + timedelta(seconds=delay), retry_not_before or timezone.now())
            IntegrationOperation.objects.filter(pk=operation.pk, status=IntegrationOperation.STATUS_RETRYABLE).update(next_retry_at=due)
        if operation.status == 'dead_letter':
            if file:
                file.evidence.upload_status = 'failed'
                file.evidence.upload_error = 'Publication needs Complaints IT attention. The original file is retained in Django.'
                file.evidence.save(update_fields=['upload_status', 'upload_error'])
            else:
                ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(sync_status='failed',
                    sync_error='Saved in Django. Background publication needs Complaints IT attention.')
            from core.services.compliance_audit import record_event
            record_event(workflow='complaint_cases', action='complaint.publication.needs_attention', origin='system',
                subject_type='complaint_case', subject_id=str(file.evidence.parsed_message_id if file else control.parsed_message_id),
                deduplication_key=f'complaint-publication-attention:{operation.pk}',
                metadata={'operation': str(operation.pk), 'attempts': operation.attempts, 'error_code': operation.last_error_code})
        return {'error': True}


def pump(group):
    """One bounded job per interval. Cron owns large files and disconnected sessions."""
    from django.core.cache import cache
    from .services import queued_operations
    if not cache.add(f'complaints:pump:{group.group_id}', 1, 12):
        return 0
    jobs = list(queued_operations().filter(operation_type=SHEET_OPERATION,
        metadata__group_id=str(group.group_id))[:10])
    small = queued_operations().filter(operation_type=DRIVE_OPERATION, metadata__group_id=str(group.group_id),
        complaint_upload_files__size__lte=1024 * 1024, complaint_upload_files__attempt__committed_at__isnull=False).first()
    if small and (not jobs or (small.priority, small.created_at) < (jobs[0].priority, jobs[0].created_at)):
        publish(small, seconds=10)
    elif jobs:
        publish(jobs[0], seconds=10, batch=jobs[1:])
    else:
        return 0
    return 1
