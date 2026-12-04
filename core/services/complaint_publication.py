"""Serialize current complaint snapshots without holding locks over Google calls."""
from datetime import timedelta
import uuid

from django.db import transaction
from django.utils import timezone

from core.models import ComplaintCaseControl, IntegrationOperation, ParsedMessage
from core.services.miniapp_deletion_sheets import guarded_publication
from core.services.complaint_timing import elapsed_days
from core.services.external_resilience import (
    execute_operation, external_call_budget, operation_lease_seconds, reserve_operation,
)

OPERATION_TYPE = 'complaint_case.publish'


class SheetPublicationFailure(RuntimeError):
    def __init__(self, code, *, headers=(), status=422):
        super().__init__('Complaint Sheet publication requires attention.')
        self.status_code = status
        self.publication_diagnostic = {'code': code, 'missing_headers': list(headers)}


def validate_publication_target(service):
    """Retain only known schema labels, never raw provider errors or cell data."""
    from core.services.sheet_schema import COMPLAINT_REGISTER_FIELD_HEADERS
    valid, message = service.validate_sheet_structure()
    if valid:
        return
    if message.startswith('Missing required sheet column(s):'):
        labels = message.split(';', 1)[0].removeprefix('Missing required sheet column(s): ').split(', ')
        missing = [name for name in labels if name in COMPLAINT_REGISTER_FIELD_HEADERS.values()]
        raise SheetPublicationFailure('sheet_columns_missing', headers=missing)
    if 'duplicate' in message.lower() and any(word in message.lower() for word in ('header', 'column')):
        raise SheetPublicationFailure('sheet_columns_duplicate')
    if message.startswith('Sheet header row'):
        raise SheetPublicationFailure('sheet_header_empty')
    raise SheetPublicationFailure('sheet_unavailable', status=503)


def _claim_current(operation: IntegrationOperation) -> bool:
    control = ComplaintCaseControl.objects.select_for_update().get(pk=operation.source_id)
    if control.revision != operation.metadata['revision']:
        return False
    return not IntegrationOperation.objects.filter(
        operation_type=OPERATION_TYPE, source_model='ComplaintCaseControl', source_id=operation.source_id,
        status=IntegrationOperation.STATUS_RUNNING,
        last_attempt_at__gt=timezone.now() - timedelta(seconds=operation_lease_seconds()),
    ).exclude(pk=operation.pk).exists()


@guarded_publication
def publish_case_snapshot(group_config, case: ParsedMessage, service) -> bool:
    from core.services.complaint_cases import complaint_sheet_projection_enabled
    if not complaint_sheet_projection_enabled(group_config, case):
        return False
    from core.services.complaint_cases import latest_resolution_text, resolution_comments_text, resolution_history_text, verification_comments_text
    for _ in range(2):
        with transaction.atomic():
            control = ComplaintCaseControl.objects.select_for_update().get(parsed_message_id=case.pk)
            revision = control.revision
            operation, _created = reserve_operation(
                integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS, operation_type=OPERATION_TYPE,
                deduplication_key=f'complaint-publish:{control.pk}:{revision}:{uuid.uuid4().hex}',
                source_model='ComplaintCaseControl', source_id=str(control.pk),
                metadata={'revision': revision, 'group_id': str(group_config.group_id)}, max_attempts=1,
            )

        def publish():
            current = ParsedMessage.objects.get(pk=case.pk)
            days_open = elapsed_days(current)
            comments = resolution_comments_text(current)
            if len(comments) > 50000:
                raise ValueError('Resolution Comments exceeds the Sheet cell limit; all comments remain saved in Django.')
            updates = {
                'addressed_to': current.complaint_control.get_addressed_to_display(),
                **{field: getattr(current, field) or '' for field in (
                    'customer_name', 'customer_phone', 'secondary_phone', 'customer_id',
                    'county', 'sub_county', 'village', 'branch_region',
                    'complaint_category', 'complaint_description',
                )},
                'date_reported': timezone.localtime(current.timestamp).strftime('%d/%m/%Y') if current.timestamp else '',
                'status': 'CLOSED' if current.complaint_status == 'Closed' else (
                    'REOPENED' if current.complaint_status == 'Reopened' else 'OPEN'),
                'resolution_details': latest_resolution_text(current), 'resolution_comments': comments,
                'jbl_verification_comments': verification_comments_text(current),
                'resolution_history': resolution_history_text(current), 'gps_link': current.gps_link or '',
                'date_resolved': timezone.localtime(current.date_resolved).strftime('%d/%m/%Y') if current.date_resolved else '',
                'days_open': days_open if days_open is not None else '',
            }
            for field in ('jbl_verification_comments', 'resolution_history'):
                if len(updates[field]) > 50000:
                    raise ValueError(f'{field} exceeds the Sheet cell limit; all history remains saved in Django.')
            with external_call_budget(20):
                if not service.update_case_row(control.reference_number, updates):
                    raise RuntimeError('Complaint Sheet publication is pending.')
            return {'action': 'published'}

        result = execute_operation(operation, publish, attempt_budget=1, claim_guard=_claim_current)
        if result is None:
            # This attempt never owned the remote write. Its work is coalesced
            # into the live publisher's bounded follow-up, not a phantom queue.
            IntegrationOperation.objects.filter(pk=operation.pk, status=IntegrationOperation.STATUS_PENDING).update(
                status=IntegrationOperation.STATUS_SUCCEEDED,
                metadata={**operation.metadata, 'result': {'action': 'coalesced'}},
            )
            return False
        if ComplaintCaseControl.objects.filter(pk=control.pk, revision=revision).update(
            sync_status='success', sync_error='', last_sync_at=timezone.now(),
        ):
            return True
        # A comment or resolution committed during the remote write. Publish
        # its newer snapshot next; another live publisher safely wins instead.
    return False
