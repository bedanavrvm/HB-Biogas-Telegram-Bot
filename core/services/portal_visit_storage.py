"""Private JBL evidence. Django owns the file until Drive verifies it."""
import hashlib
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import IntegrationOperation as Job, JawabuFarmerMaster, MediaAttachment
from core.services.external_resilience import (
    ExternalOperationError, execute_operation, external_call_budget, operation_lease_seconds, reserve_operation,
)

VISIT_UPLOAD = 'portal_visit_drive'
JOBS = Job.objects.filter(operation_type=VISIT_UPLOAD, integration=Job.INTEGRATION_GOOGLE_DRIVE,
                          source_model='core.MediaAttachment')


def upload_diagnostic(job):
    if job is None:
        return 'Upload record unavailable'
    reason = {
        'timeout': 'Drive timed out', 'network': 'Connection interrupted',
        'http_403': 'Check Drive permissions', 'http_401': 'Check Drive credentials',
        'http_429': 'Drive rate limit', 'rate_limited': 'Drive rate limit',
    }.get(job.last_error_code, 'Drive did not confirm the upload' if job.last_error_code else '')
    if job.status == 'running':
        return 'Uploading to Drive'
    if job.status == 'retryable_failure' and job.next_retry_at:
        retry = timezone.localtime(job.next_retry_at).strftime('%d/%m/%Y %H:%M')
        return f'{reason or "Drive pending"} · Retry after {retry}'
    return reason or ('Upload stopped' if job.status == 'dead_letter' else 'Drive pending')


def identity(farmer):
    return hashlib.sha256(str(farmer.national_id or '').strip().encode()).hexdigest()


@transaction.atomic
def retain(item, stream, digest, size):
    data = stream.read()
    if not data or len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('Visit file changed during storage.')
    farmer = item.jawabu_farmer
    sequence = MediaAttachment.objects.filter(group_id=item.group_id, file_type=item.file_type,
        jawabu_farmer__national_id=farmer.national_id, upload_status='success').count() + 1
    item.visit_content = data
    item.content_hash = digest
    item.size = size
    item.storage_provider = 'django'
    item.upload_status = 'success'
    item.save()
    reserve_operation(integration=Job.INTEGRATION_GOOGLE_DRIVE, operation_type=VISIT_UPLOAD,
        source_model='core.MediaAttachment', source_id=str(item.pk), request_id=item.portal_operation_id,
        deduplication_key=f'visit-drive:{item.pk}', operation_payload=(str(item.pk), digest),
        metadata={'sequence': sequence, 'identity': identity(farmer), 'farmer_id': str(farmer.pk)})


def due_uploads():
    now = timezone.now()
    from core.services.portal_publication import _blocked_source_ids
    from django.db.models.fields.json import KeyTextTransform
    return JOBS.annotate(case_id=KeyTextTransform('farmer_id', 'metadata')).exclude(
        case_id__in=_blocked_source_ids()).filter(
        Q(status__in=[Job.STATUS_PENDING, Job.STATUS_RETRYABLE])
        & (Q(next_retry_at=None) | Q(next_retry_at__lte=now))
        | Q(status=Job.STATUS_RUNNING, last_attempt_at__lte=now-timedelta(seconds=operation_lease_seconds()))
    ).order_by('created_at', 'pk')


def next_upload(sheet):
    # Keep the two providers independent when either enters cooldown.
    from core.models import IntegrationCircuitState as Circuit
    upload = due_uploads().first()
    if not upload:
        return None
    paused = set(Circuit.objects.filter(status=Circuit.STATUS_OPEN,
        next_probe_at__gt=timezone.now()).values_list('integration', flat=True))
    if Job.INTEGRATION_GOOGLE_DRIVE in paused:
        return None
    # Send the small case update first, but give waiting files a turn.
    if (sheet and Job.INTEGRATION_GOOGLE_SHEETS not in paused
            and upload.created_at > timezone.now() - timedelta(seconds=10)):
        return None
    return upload


def publish(job, seconds=20):
    from core.services.order_approval import GoogleDriveMediaStorage, build_storage_filename
    from core.services.portal_publication import reserve_farmer_publication, MASTER_OPERATION

    def lock_attempt():
        return JOBS.select_for_update().get(pk=job.pk, status=Job.STATUS_RUNNING,
                                            metadata__attempt_token=job.metadata['attempt_token'])

    @transaction.atomic
    def progress(received, uri):
        active = lock_attempt()
        active.last_attempt_at = timezone.now()
        active.save(update_fields=['last_attempt_at', 'updated_at'])
        MediaAttachment.objects.filter(pk=job.source_id, storage_provider='django').update(
            visit_progress=received, visit_session=uri)

    def send():
        item = MediaAttachment.objects.select_related('jawabu_farmer').get(pk=job.source_id)
        if item.drive_file_id:
            return True
        farmer = item.jawabu_farmer
        if (not farmer or str(farmer.pk) != job.metadata['farmer_id'] or not farmer.national_id or identity(farmer) != job.metadata['identity']
                or (farmer.group_configuration_id and (not farmer.group_configuration.enabled
                    or farmer.group_configuration.group_id != item.group_id))):
            raise ValueError('Visit destination needs review.')
        data = bytes(item.visit_content)
        if hashlib.sha256(data).hexdigest() != item.content_hash:
            raise ValueError('Visit file needs review.')
        filename = build_storage_filename(item, farmer.national_id, job.metadata['sequence'],
                                          item.created_at, jawabu_farmer=farmer)
        with external_call_budget(seconds):
            file_id, url = GoogleDriveMediaStorage().upload(
                data=data, filename=filename, mime_type=item.mime_type, id_number=farmer.national_id,
                received_at=item.created_at, workflow_key='Jawabu/JBL Visits', record_type='ID',
                record_key=farmer.national_id, publication_key=f'visit-drive:{item.pk}',
                progress_callback=progress, resumable_uri=item.visit_session)
        if not file_id or not url:
            raise ValueError('Drive did not confirm the visit file.')
        with transaction.atomic():
            farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
            lock_attempt()
            if identity(farmer) != job.metadata['identity']:
                raise ValueError('Visit destination changed.')
            MediaAttachment.objects.filter(pk=item.pk).update(storage_provider='google_drive',
                drive_file_id=file_id, drive_url=url, visit_content=None, visit_session='', visit_progress=item.size)
            links = (farmer.jbl_media_urls or '').splitlines()
            if url not in links:
                farmer.jbl_media_urls = '\n'.join([*links, url])
                farmer.save(update_fields=['jbl_media_urls'])
                reserve_farmer_publication(farmer, deduplication_namespace=f'media-{item.pk}',
                                           operation_types=[MASTER_OPERATION])
        return True

    try:
        return bool(execute_operation(job, send, attempt_budget=1))
    except ExternalOperationError:
        return False
