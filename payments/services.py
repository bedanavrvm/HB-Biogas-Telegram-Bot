from __future__ import annotations

import hashlib
import json
import logging
from decimal import Decimal

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone

from core.models import GroupSheetConfiguration, JawabuFarmerMaster, JawabuPipelineEvent, PaymentDocument
from core.services.payment_documents import (
    PaymentTemplateError,
    create_payment_document,
    payment_readiness,
)
from core.services.jawabu_validation import format_repayment_day
from core.services.jawabu_case_reference import display_case_reference
from core.services.presentation import display_name
from payments.models import (
    PaymentBatch,
    PaymentBatchCase,
    PaymentBatchEvent,
    PaymentCaseReview,
    PaymentReceiptItem,
    PaymentSequenceEvent,
    PaymentSequenceState,
    PaymentNumberClaim,
)


logger = logging.getLogger(__name__)


class PaymentBatchError(ValueError):
    def __init__(self, message, *, code='payment_batch_invalid', status=400):
        super().__init__(message)
        self.code = code
        self.status = status


EDITABLE_STATUSES = {
    PaymentBatch.STATUS_DRAFT,
    PaymentBatch.STATUS_IN_REVIEW,
    PaymentBatch.STATUS_REVIEW_COMPLETE,
    PaymentBatch.STATUS_AWAITING_SCAN,
}


def lock_invoice_payment_batches(farmer_id, invoice_ids):
    """Lock affected finance workspaces before changing their invoice evidence."""
    from django.db.models import Q
    from core.models import DocumentPhysicalSignoff
    receipts = PaymentReceiptItem.objects.filter(
        Q(invoice_id__in=invoice_ids) | Q(replacement_invoice_id__in=invoice_ids),
    ).values('receipt_batch_id')
    members = PaymentBatchCase.objects.filter(farmer_id=farmer_id, is_active=True).values('batch_id')
    batches = list(PaymentBatch.objects.select_for_update().filter(
        Q(pk__in=members) | Q(receipt_batch_id__in=receipts),
    ).exclude(status=PaymentBatch.STATUS_CANCELLED).order_by('pk'))
    for batch in batches:
        if batch.status == PaymentBatch.STATUS_COMPLETED or (batch.current_document_id and
                DocumentPhysicalSignoff.objects.filter(payment_document_id=batch.current_document_id,
                    status='signed_approved').exists()):
            raise PaymentBatchError('This invoice supports a signed payment. Its match cannot be changed.',
                code='invoice_payment_signed', status=409)
    return batches


def invalidate_invoice_payment_batches(batches, *, invoice_id, actor_label):
    for batch in batches:
        # Receipt replacement may already have invalidated this exact workspace.
        if PaymentBatch.objects.get(pk=batch.pk).revision != batch.revision:
            continue
        _supersede_document(batch)
        invalidated = _invalidate_current_reviews(batch)
        batch.status = _status_after_edit(batch)
        batch.revision += 1
        _refresh_batch_digest(batch)
        batch.save()
        _record(batch, 'invoice_evidence_changed', metadata={'invoice_id': str(invoice_id),
            'actor_label': actor_label, 'invalidated_reviews': invalidated})


def _digest(payload) -> str:
    encoded = json.dumps(payload, cls=DjangoJSONEncoder, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


def _normalize_payment_mode(value) -> str:
    mode = str(value or '').strip().upper()
    if mode not in dict(PaymentBatchCase.MODE_CHOICES):
        raise PaymentBatchError('Choose Loan - Jawabu or Cash for every selected case.')
    return mode


def payment_review_facts(farmer: JawabuFarmerMaster, payment_mode: str = '') -> dict:
    """Bind new reviews to payment facts, not unrelated pipeline revisions.

    Hard cutover: old hashes are not converted or automatically trusted.
    Optimistic locking still uses workflow/batch revisions at write boundaries.
    """
    return {
        'farmer_id': str(farmer.pk),
        'payment_mode': str(payment_mode or '').strip().upper(),
        'binding_policy': 'payment_facts_v2',
        **({'payment_terms': farmer.payment_terms} if farmer.payment_terms else {}),
        'customer_no': farmer.customer_no,
        'customer_name': farmer.customer_name,
        'national_id': farmer.national_id,
        'imab_customer_name': farmer.imab_customer_name,
        'primary_phone': farmer.primary_phone,
        'secondary_phone': farmer.secondary_phone,
        'branch': farmer.branch,
        'system_branch': farmer.system_branch,
        'loan_officer': farmer.system_loan_officer or farmer.jbl_officer,
        'order_number': farmer.order_number,
        'invoice_number': farmer.invoice_number,
        'balance_due': farmer.balance_due,
        'discount': farmer.discount,
        'deposit_paid_hbg': farmer.deposit_paid_hbg,
        'deposit_paid_jbl': farmer.system_deposit_paid_jbl,
        'preferred_repayment_day': format_repayment_day(farmer.repayment_day or farmer.repayment_date),
        # Retain the legacy source text in the review digest so an out-of-band
        # correction cannot be hidden merely because the typed day is stale.
        'preferred_repayment_source': farmer.repayment_date,
        'repayment_tenor_months': farmer.repayment_tenor_months,
        'repayment_tenor': farmer.repayment_tenor,
        'payment_product': farmer.payment_product,
        'product_version_id': str(farmer.product_version_id or ''),
        'final_decision': farmer.final_decision,
        'final_decided_at': farmer.final_decided_at,
    }


def case_payment_digest(farmer: JawabuFarmerMaster, payment_mode: str = '') -> str:
    return _digest(payment_review_facts(farmer, payment_mode))


def _activity_facts(batch):
    return {'status': batch.status, 'case_count': batch.case_memberships.filter(is_active=True).count(),
            'document': batch.current_document.filename if batch.current_document_id else ''}


def _payment_activity_changes(event):
    from core.services.activity_changes import FIELD_LABELS, recorded_changes
    metadata = event.metadata or {}
    if isinstance(metadata.get('changes'), list):
        return [{**change, 'label': FIELD_LABELS[change['field']]} for change in metadata['changes']
                if isinstance(change, dict) and change.get('field') in FIELD_LABELS
                and not isinstance(change.get('old_value'), (dict, list))
                and not isinstance(change.get('new_value'), (dict, list))]
    facts = {key: metadata[key] for key in ('payment_mode', 'decision', 'comment') if key in metadata}
    return recorded_changes({}, facts)


def _record(batch, action: str, *, actor=None, request_id: str = '', metadata=None):
    if request_id:
        existing = PaymentBatchEvent.objects.filter(request_id=request_id).first()
        if existing:
            return existing
    from core.services.activity_changes import recorded_changes
    metadata = dict(metadata or {})
    if hasattr(batch, '_activity_before'):
        metadata['changes'] = [*recorded_changes(batch._activity_before, _activity_facts(batch)),
                               *metadata.get('changes', [])]
    return PaymentBatchEvent.objects.create(
        batch=batch, action=action, actor=actor, request_id=request_id,
        revision=batch.revision, metadata=metadata or {},
    )


def _replayed_batch(request_id: str, *, action: str, batch_id=None, metadata=None):
    if not request_id:
        return None
    event = PaymentBatchEvent.objects.filter(request_id=request_id).select_related('batch').first()
    if not event:
        return None
    expected_metadata = metadata or {}
    if (
        event.action != action
        or (batch_id is not None and str(event.batch_id) != str(batch_id))
        or any(event.metadata.get(key) != value for key, value in expected_metadata.items())
    ):
        raise PaymentBatchError('This request key was already used for a different payment change.')
    return event.batch


def _active_memberships(batch):
    cached = getattr(batch, '_prefetched_objects_cache', {}).get('case_memberships')
    if cached is not None:
        return sorted((item for item in cached if item.is_active), key=lambda item: item.added_at)
    return batch.case_memberships.filter(is_active=True).select_related('farmer', 'review__reviewed_by').order_by('added_at')


def payment_reviews_current(batch) -> bool:
    """A generated payment is signable only for its still-approved case values."""
    memberships = list(_active_memberships(batch))
    return bool(memberships) and all(
        hasattr(item, 'review')
        and item.review.decision == PaymentCaseReview.DECISION_APPROVED
        and item.review.reviewed_digest == case_payment_digest(item.farmer, item.payment_mode)
        for item in memberships
    )


def _refresh_batch_digest(batch):
    values = [
        {
            'farmer_id': str(item.farmer_id),
            'payment_mode': item.payment_mode,
            'digest': case_payment_digest(item.farmer, item.payment_mode),
        }
        for item in _active_memberships(batch)
    ]
    batch.batch_digest = _digest({
        'payment_number': batch.payment_number,
        'cases': values,
    })


def _status_after_edit(batch: PaymentBatch) -> str:
    """Keep a previously submitted batch in review after an editable change."""
    return PaymentBatch.STATUS_IN_REVIEW if batch.submitted_at else PaymentBatch.STATUS_DRAFT


def _allocate_payment_number_for_generation(batch: PaymentBatch, *, actor=None, request_id='') -> int:
    """Allocate once, immediately before a fully reviewed workbook is made."""
    from portal_legacy.services import require_finance_reconciled
    try: require_finance_reconciled(batch.group_configuration_id)
    except ValueError as exc: raise PaymentBatchError(str(exc)) from exc
    if batch.payment_number is not None:
        return int(batch.payment_number)
    sequence, _ = PaymentSequenceState.objects.select_for_update().get_or_create(
        group_configuration=batch.group_configuration,
        defaults={'next_number': 1, 'updated_by': actor},
    )
    released = sequence.number_claims.filter(batch__isnull=True, retired=False).order_by('number').first()
    number = released.number if released else sequence.next_number
    while not released and (sequence.number_claims.filter(number=number).exists() or
                           PaymentBatch.objects.filter(group_configuration=batch.group_configuration, payment_number=number).exists()):
        number += 1
    claim, _ = PaymentNumberClaim.objects.get_or_create(sequence=sequence, number=number)
    if claim.batch_id or claim.retired:
        raise PaymentBatchError('This payment number is already in use. Refresh and retry.')
    claim.batch = batch
    claim.save(update_fields=['batch'])
    sequence.next_number = max(sequence.next_number, number + 1)
    sequence.revision += 1
    sequence.updated_by = actor
    sequence.save()
    PaymentSequenceEvent.objects.create(
        sequence=sequence,
        batch=batch,
        action='allocated',
        number_before=number,
        number_after=sequence.next_number,
        revision_after=sequence.revision,
        actor=actor,
        reason='Allocated when a fully reviewed payment workbook was generated.',
        request_id=f'{request_id}:sequence' if request_id else '',
    )
    batch.payment_number = number
    return number


def _supersede_document(batch):
    if not batch.current_document_id:
        return
    document = PaymentDocument.objects.select_for_update().get(pk=batch.current_document_id)
    if document.status in {'awaiting_scan', 'final', 'preview'}:
        document.status = 'superseded'
        document.validation_summary = {
            **(document.validation_summary or {}),
            'superseded_at': timezone.now().isoformat(),
            'superseded_by_batch_revision': batch.revision + 1,
        }
        document.save(update_fields=['status', 'validation_summary', 'updated_at'])
    batch.current_document = None
    batch.confirmed_by = None
    batch.confirmed_at = None


def _invalidate_current_reviews(batch):
    """Invalidate approvals when the reviewed batch context itself changes."""
    invalidated = []
    for membership in _active_memberships(batch):
        review = getattr(membership, 'review', None)
        if not review or review.decision == PaymentCaseReview.DECISION_PENDING:
            continue
        invalidated.append({
            'farmer_id': str(membership.farmer_id),
            'decision': review.decision,
            'comment': review.comment,
            'reviewed_digest': review.reviewed_digest,
        })
        review.decision = PaymentCaseReview.DECISION_PENDING
        review.comment = ''
        review.reviewed_digest = ''
        review.reviewed_by = None
        review.reviewed_at = None
        review.revision += 1
        review.save()
    return invalidated


def _invalidate_membership_review(membership):
    review = getattr(membership, 'review', None)
    if not review or review.decision == PaymentCaseReview.DECISION_PENDING:
        return []
    evidence = [{
        'farmer_id': str(membership.farmer_id),
        'decision': review.decision,
        'comment': review.comment,
        'reviewed_digest': review.reviewed_digest,
    }]
    review.decision = PaymentCaseReview.DECISION_PENDING
    review.comment = ''
    review.reviewed_digest = ''
    review.reviewed_by = None
    review.reviewed_at = None
    review.revision += 1
    review.save()
    return evidence


def _require_revision(batch, expected_revision):
    if expected_revision is None:
        raise PaymentBatchError('Refresh the payment batch before making this change.')
    try:
        expected = int(expected_revision)
    except (TypeError, ValueError) as exc:
        raise PaymentBatchError('The payment batch revision is invalid. Refresh and retry.') from exc
    if expected != batch.revision:
        raise PaymentBatchError('This payment batch changed while you were working. Refresh to see the latest cases.')
    batch._activity_before = _activity_facts(batch)


@transaction.atomic
def create_batch(*, group_configuration, actor=None, request_id: str = '') -> PaymentBatch:
    replayed = _replayed_batch(
        request_id, action='created',
        metadata={'group_configuration_id': group_configuration.pk},
    )
    if replayed:
        return replayed
    batch = PaymentBatch.objects.create(group_configuration=group_configuration, created_by=actor)
    _refresh_batch_digest(batch)
    batch.save(update_fields=['batch_digest', 'updated_at'])
    _record(
        batch, 'created', actor=actor, request_id=request_id,
        metadata={'group_configuration_id': group_configuration.pk},
    )
    return batch


@transaction.atomic
def update_case_mode(batch_id, farmer_id, *, payment_mode: str, expected_revision, actor=None, request_id=''):
    mode = _normalize_payment_mode(payment_mode)
    replayed = _replayed_batch(
        request_id, action='case_mode_changed', batch_id=batch_id,
        metadata={'farmer_id': str(farmer_id), 'payment_mode': mode},
    )
    if replayed:
        return replayed
    batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
    _require_revision(batch, expected_revision)
    if batch.status not in EDITABLE_STATUSES:
        raise PaymentBatchError('This completed or cancelled payment batch cannot be changed.')
    membership = PaymentBatchCase.objects.select_for_update().select_related('farmer').filter(
        batch=batch, farmer_id=farmer_id, is_active=True,
    ).first()
    if not membership:
        raise PaymentBatchError('This case is not currently in the payment batch.')
    if membership.payment_mode == mode:
        return batch
    from core.services.activity_changes import recorded_changes
    mode_changes = recorded_changes({'payment_mode': membership.payment_mode}, {'payment_mode': mode})
    _supersede_document(batch)
    invalidated = _invalidate_membership_review(membership)
    membership.payment_mode = mode
    membership.case_digest = case_payment_digest(membership.farmer, mode)
    membership.save(update_fields=['payment_mode', 'case_digest', 'updated_at'])
    batch.status = _status_after_edit(batch)
    batch.revision += 1
    _refresh_batch_digest(batch)
    batch.save()
    _record(
        batch, 'case_mode_changed', actor=actor, request_id=request_id,
        metadata={
            'farmer_id': str(farmer_id), 'payment_mode': mode,
            'changes': mode_changes,
            'invalidated_reviews': invalidated,
        },
    )
    return batch


@transaction.atomic
def add_cases(batch_id, *, farmer_ids, payment_modes, expected_revision, actor=None, request_id=''):
    from core.models import GroupSheetConfiguration
    group_id = PaymentBatch.objects.values_list('group_configuration_id', flat=True).get(pk=batch_id)
    GroupSheetConfiguration.objects.select_for_update().get(pk=group_id)
    ids = list(dict.fromkeys(str(value) for value in farmer_ids if str(value).strip()))
    if not ids:
        raise PaymentBatchError('Select one or more cases to add.')
    raw_modes = {str(key): value for key, value in payment_modes.items()} if isinstance(payment_modes, dict) else {}
    modes = {}
    for farmer_id in ids:
        modes[farmer_id] = _normalize_payment_mode(raw_modes.get(farmer_id))
    replayed = _replayed_batch(
        request_id, action='cases_added', batch_id=batch_id,
        metadata={'farmer_ids': sorted(ids), 'payment_modes': {key: modes[key] for key in sorted(modes)}},
    )
    if replayed:
        return replayed
    batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
    _require_revision(batch, expected_revision)
    if batch.status not in EDITABLE_STATUSES:
        raise PaymentBatchError('Cases cannot be added to a completed or cancelled payment batch.')
    # The delivery remains provenance, not a restriction on later eligible members.
    farmers = list(JawabuFarmerMaster.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    if len(farmers) != len(ids):
        raise PaymentBatchError('One or more selected cases could not be found.')
    if any(farmer.status != 'active' for farmer in farmers):
        raise PaymentBatchError('Only active, payment-ready cases can be added. Refresh the case search.')
    if JawabuPipelineEvent.objects.filter(farmer_id__in=ids, action='payment_finalized').exists():
        raise PaymentBatchError('One selected case has already been paid.')
    if any(farmer.group_configuration_id and farmer.group_configuration_id != batch.group_configuration_id for farmer in farmers):
        raise PaymentBatchError('Add cases from the same Portal group as this payment batch.')
    other = PaymentBatchCase.objects.filter(
        farmer_id__in=ids, is_active=True,
        batch__status__in=[*EDITABLE_STATUSES, PaymentBatch.STATUS_COMPLETED],
    ).exclude(batch=batch).select_related('batch').first()
    if other:
        label = other.batch.payment_number or 'draft'
        raise PaymentBatchError(f'One selected case is already in Payment {label}.')
    readiness = payment_readiness('PAYMENT-DRAFT', farmer_ids=ids)
    if readiness['blocked_count']:
        reasons = ', '.join(dict.fromkeys(
            reason for item in readiness['blocked'] for reason in (item.get('missing') or [])
        ))
        raise PaymentBatchError(f'Resolve these payment details first: {reasons}.')
    _supersede_document(batch)
    invalidated = _invalidate_current_reviews(batch)
    for farmer in farmers:
        mode = modes[str(farmer.pk)]
        digest = case_payment_digest(farmer, mode)
        membership, created = PaymentBatchCase.objects.get_or_create(
            batch=batch, farmer=farmer,
            defaults={'case_digest': digest, 'payment_mode': mode, 'added_by': actor},
        )
        if not created:
            membership.is_active = True
            membership.case_digest = digest
            membership.payment_mode = mode
            membership.added_by = actor
            membership.added_at = timezone.now()
            membership.removed_by = None
            membership.removed_at = None
            membership.removed_reason = ''
            membership.save()
        review, _ = PaymentCaseReview.objects.get_or_create(membership=membership)
        if review.reviewed_digest != digest:
            review.decision = PaymentCaseReview.DECISION_PENDING
            review.comment = ''
            review.reviewed_digest = ''
            review.reviewed_by = None
            review.reviewed_at = None
            review.revision += 1
            review.save()
        # A payment selection is also a useful repair trigger for the
        # canonical Master Data projection. Publication remains asynchronous
        # and reads the latest farmer revision when it runs.
        from core.services.portal_publication import reserve_farmer_publication
        reserve_farmer_publication(
            farmer,
            request_id=f'payment-batch:{batch.id}:{farmer.id}:{batch.revision + 1}',
            requested_by=actor,
            requested_by_label=getattr(actor, 'get_full_name', lambda: '')() or getattr(actor, 'username', ''),
            required_capability='portal.payment.prepare',
            deduplication_namespace='payment-batch',
        )
    batch.status = _status_after_edit(batch)
    batch.revision += 1
    _refresh_batch_digest(batch)
    batch.save()
    _record(
        batch, 'cases_added', actor=actor, request_id=request_id,
        metadata={
            'count': len(ids), 'farmer_ids': sorted(ids),
            'payment_modes': {key: modes[key] for key in sorted(modes)},
            'invalidated_reviews': invalidated,
        },
    )
    return batch


@transaction.atomic
def remove_case(batch_id, farmer_id, *, reason: str, expected_revision, actor=None, request_id=''):
    from core.models import GroupSheetConfiguration
    group_id = PaymentBatch.objects.values_list('group_configuration_id', flat=True).get(pk=batch_id)
    GroupSheetConfiguration.objects.select_for_update().get(pk=group_id)
    reason = str(reason or '').strip() or 'Case removed by staff confirmation.'
    replayed = _replayed_batch(
        request_id, action='case_removed', batch_id=batch_id,
        metadata={'farmer_id': str(farmer_id), 'reason': reason},
    )
    if replayed:
        return replayed
    batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
    _require_revision(batch, expected_revision)
    if batch.status not in EDITABLE_STATUSES:
        raise PaymentBatchError('Cases cannot be removed from a completed or cancelled payment batch.')
    membership = PaymentBatchCase.objects.select_for_update().filter(batch=batch, farmer_id=farmer_id, is_active=True).first()
    if not membership:
        raise PaymentBatchError('This case is not currently in the payment batch.')
    _supersede_document(batch)
    membership.is_active = False
    membership.removed_by = actor
    membership.removed_at = timezone.now()
    membership.removed_reason = reason
    membership.save()
    invalidated = _invalidate_current_reviews(batch)
    batch.status = _status_after_edit(batch)
    batch.revision += 1
    _refresh_batch_digest(batch)
    batch.save()
    _record(
        batch, 'case_removed', actor=actor, request_id=request_id,
        metadata={
            'farmer_id': str(farmer_id), 'reason': reason,
            'invalidated_reviews': invalidated,
        },
    )
    return batch


@transaction.atomic
def submit_for_review(batch_id, *, expected_revision, actor=None, request_id=''):
    replayed = _replayed_batch(request_id, action='submitted_for_review', batch_id=batch_id)
    if replayed:
        return replayed
    group_id = PaymentBatch.objects.values_list('group_configuration_id', flat=True).get(pk=batch_id)
    GroupSheetConfiguration.objects.select_for_update().get(pk=group_id)
    batch = PaymentBatch.objects.select_for_update(of=('self',)).select_related('group_configuration').get(pk=batch_id)
    _require_revision(batch, expected_revision)
    if batch.status not in EDITABLE_STATUSES:
        raise PaymentBatchError('This payment batch cannot be submitted for review.')
    if not batch.case_memberships.filter(is_active=True).exists():
        raise PaymentBatchError('Add at least one ready case before submitting this payment batch.')
    batch.status = PaymentBatch.STATUS_IN_REVIEW
    batch.submitted_by = actor
    batch.submitted_at = batch.submitted_at or timezone.now()
    batch.revision += 1
    _refresh_batch_digest(batch)
    batch.save()
    _record(batch, 'submitted_for_review', actor=actor, request_id=request_id)
    return batch


@transaction.atomic
def review_case(batch_id, farmer_id, *, pricing=None, decision: str, comment: str, expected_revision, actor=None, request_id=''):
    decision = str(decision or '').strip().lower()
    if decision not in {PaymentCaseReview.DECISION_APPROVED, PaymentCaseReview.DECISION_RETURNED}:
        raise PaymentBatchError('Choose Approve or Return for correction.')
    comment = str(comment or '').strip()
    if not comment:
        raise PaymentBatchError('Enter an approval comment for this case.')
    replayed = _replayed_batch(
        request_id, action='case_reviewed', batch_id=batch_id,
        metadata={'farmer_id': str(farmer_id), 'decision': decision, 'comment': comment,
                  **({'pricing_digest': _digest(pricing)} if pricing is not None else {})},
    )
    if replayed:
        return replayed
    batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
    _require_revision(batch, expected_revision)
    reopening_generated_workbook = batch.status == PaymentBatch.STATUS_AWAITING_SCAN
    if batch.status not in {
        PaymentBatch.STATUS_IN_REVIEW, PaymentBatch.STATUS_REVIEW_COMPLETE,
        PaymentBatch.STATUS_AWAITING_SCAN,
    }:
        raise PaymentBatchError('This payment batch is not awaiting payment review.')
    membership = PaymentBatchCase.objects.select_for_update().select_related('farmer').filter(
        batch=batch, farmer_id=farmer_id, is_active=True,
    ).first()
    if not membership:
        raise PaymentBatchError('This case is not currently in the payment batch.')
    if reopening_generated_workbook and payment_reviews_current(batch):
        raise PaymentBatchError('The generated payment workbook is awaiting its signed copy, not another review.')
    revision = (batch.current_document.validation_summary or {}).get('revision_changes') if batch.current_document_id else None
    if revision and not reopening_generated_workbook:
        _refresh_batch_digest(batch)
        if decision == 'returned' or batch.current_document.validation_summary['source_digest'] != batch.batch_digest:
            _supersede_document(batch)
            _invalidate_current_reviews(batch)
        elif str(farmer_id) not in revision or pricing is not None:
            raise PaymentBatchError('Review only the corrected rows of this workbook.')
    elif pricing is not None and decision == 'approved':
        from .pricing import review_terms
        farmer = membership.farmer
        try:
            terms = review_terms(farmer, pricing)
        except ValueError as exc:
            raise PaymentBatchError(str(exc)) from exc
        if terms != farmer.payment_terms:
            farmer.payment_terms = terms
            farmer.workflow_revision += 1
            farmer.save(update_fields=['payment_terms', 'workflow_revision', 'updated_at'])
    digest = case_payment_digest(membership.farmer, membership.payment_mode)
    if reopening_generated_workbook:
        _supersede_document(batch)
    review, _ = PaymentCaseReview.objects.select_for_update().get_or_create(membership=membership)
    from core.services.activity_changes import recorded_changes
    review_changes = recorded_changes({'decision': review.decision, 'comment': review.comment},
                                     {'decision': decision, 'comment': comment})
    review.decision = decision
    review.comment = comment
    review.reviewed_digest = digest
    review.reviewed_by = actor
    review.reviewed_at = timezone.now()
    review.revision += 1
    review.save()
    membership.case_digest = digest
    membership.save(update_fields=['case_digest', 'updated_at'])
    active = list(_active_memberships(batch))
    all_approved = all(
        hasattr(item, 'review')
        and item.review.decision == PaymentCaseReview.DECISION_APPROVED
        and item.review.reviewed_digest == case_payment_digest(item.farmer, item.payment_mode)
        for item in active
    )
    batch.status = PaymentBatch.STATUS_REVIEW_COMPLETE if active and all_approved else PaymentBatch.STATUS_IN_REVIEW
    batch.confirmed_by = None
    batch.confirmed_at = None
    batch.revision += 1
    _refresh_batch_digest(batch)
    batch.save()
    _record(
        batch, 'case_reviewed', actor=actor, request_id=request_id,
        metadata={
            'farmer_id': str(farmer_id), 'decision': decision, 'comment': comment,
            **({'pricing_digest': _digest(pricing)} if pricing is not None else {}),
            'changes': review_changes,
            'generated_workbook_superseded': reopening_generated_workbook,
            'review_binding_policy': 'payment_facts_v2',
            'payment_review_facts': json.loads(json.dumps(payment_review_facts(membership.farmer, membership.payment_mode), cls=DjangoJSONEncoder)),
        },
    )
    return batch


def generate_reviewed_workbook(batch_id, *, expected_revision, actor=None, actor_label='', request_id=''):
    replayed = _replayed_batch(request_id, action='workbook_generated', batch_id=batch_id)
    if replayed:
        return replayed
    # Validate and snapshot under a short lock. Workbook generation includes a
    # Drive publication and must never hold database locks during that network
    # operation.
    stale_case_ids = []
    with transaction.atomic():
        group_id = PaymentBatch.objects.values_list('group_configuration_id', flat=True).get(pk=batch_id)
        GroupSheetConfiguration.objects.select_for_update().get(pk=group_id)
        batch = PaymentBatch.objects.select_for_update(of=('self',)).select_related('group_configuration').get(pk=batch_id)
        _require_revision(batch, expected_revision)
        if batch.status != PaymentBatch.STATUS_REVIEW_COMPLETE:
            raise PaymentBatchError('Every current case must be approved before generating the payment workbook.')
        memberships = list(_active_memberships(batch))
        stale_case_ids = [
            str(item.farmer_id)
            for item in memberships
            if not hasattr(item, 'review')
            or item.review.decision != PaymentCaseReview.DECISION_APPROVED
            or item.review.reviewed_digest != case_payment_digest(item.farmer, item.payment_mode)
        ]
        if stale_case_ids:
            invalidated = _invalidate_current_reviews(batch)
            _supersede_document(batch)
            batch.status = PaymentBatch.STATUS_IN_REVIEW
            batch.confirmed_by = None
            batch.confirmed_at = None
            batch.revision += 1
            _refresh_batch_digest(batch)
            batch.save()
            _record(
                batch, 'reviews_invalidated', actor=actor,
                metadata={'farmer_ids': stale_case_ids, 'invalidated_reviews': invalidated},
            )
        else:
            if batch.current_document_id and batch.current_document.validation_summary.get('revision_changes'):
                from .revisions import accept_revision
                return accept_revision(batch, actor, actor_label, request_id)
            comments = {str(item.farmer_id): item.review.comment for item in memberships}
            case_payment_modes = {str(item.farmer_id): item.payment_mode for item in memberships}
            farmer_ids = list(comments)
            _allocate_payment_number_for_generation(batch, actor=actor, request_id=request_id)
            # Reserving the number changes the immutable workbook context and
            # must therefore advance the optimistic revision before the
            # external Drive operation begins.
            batch.revision += 1
            _refresh_batch_digest(batch)
            batch.save()
            generation_revision = batch.revision
            generation_digest = batch.batch_digest
            payment_number = batch.payment_number
    if stale_case_ids:
        raise PaymentBatchError('Payment details changed after review. The changed cases need payment review again.')
    # The legacy document model remains the immutable binary artifact store;
    # workflow ownership now lives exclusively on PaymentBatch.
    held_invoice_rows = []
    if batch.receipt_batch_id:
        for item in batch.receipt_batch.items.exclude(
            status__in=(
                PaymentReceiptItem.STATUS_MATCHED,
                PaymentReceiptItem.STATUS_NAME_CHANGE,
            ),
        ).select_related('invoice', 'farmer'):
            held_invoice_rows.append({
                'invoice_no': item.invoice.invoice_no if item.invoice_id else '',
                'invoice_holder_name': item.invoice.customer_name if item.invoice_id else '',
                'applicant_name': (item.farmer.imab_customer_name or item.farmer.customer_name) if item.farmer_id else '',
                'status': item.status, 'status_label': item.get_status_display(), 'reason': item.reason,
            })
    try:
        document = create_payment_document(
            f'PAYMENT-{payment_number}', str(payment_number),
            actor=actor_label, status='awaiting_scan', farmer_ids=farmer_ids,
            case_call_up_comments=comments, case_payment_modes=case_payment_modes,
            held_invoice_rows=held_invoice_rows,
        )
    except PaymentTemplateError as exc:
        logger.warning(
            'Payment workbook template rejected: batch=%s payment=%s reason=%s',
            batch_id, payment_number, str(exc),
        )
        raise PaymentBatchError(
            str(exc), code='payment_workbook_template_invalid', status=400,
        ) from exc
    except Exception as exc:
        logger.exception(
            'Payment workbook publication failed: batch=%s payment=%s',
            batch_id, payment_number,
        )
        raise PaymentBatchError(
            'The payment workbook could not be published. Retry shortly; the reserved official payment number remains with this batch. '
            'If it continues, share the error reference with IT.',
            code='payment_workbook_publication_failed', status=503,
        ) from exc
    conflict = False
    with transaction.atomic():
        replayed = _replayed_batch(request_id, action='workbook_generated', batch_id=batch_id)
        if replayed:
            document.status = 'superseded'
            document.save(update_fields=['status', 'updated_at'])
            return replayed
        batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
        if (
            batch.revision != generation_revision
            or batch.batch_digest != generation_digest
            or not payment_reviews_current(batch)
            or batch.status != PaymentBatch.STATUS_REVIEW_COMPLETE
        ):
            conflict = True
        else:
            batch._activity_before = _activity_facts(batch)
            batch.current_document = document
            batch.status = PaymentBatch.STATUS_AWAITING_SCAN
            batch.confirmed_by = actor
            batch.confirmed_at = timezone.now()
            batch.revision += 1
            _refresh_batch_digest(batch)
            batch.save()
            _record(batch, 'workbook_generated', actor=actor, request_id=request_id, metadata={'document_id': str(document.id)})
            return batch
    if conflict:
        document.status = 'superseded'
        document.validation_summary = {
            **(document.validation_summary or {}),
            'superseded_at': timezone.now().isoformat(),
            'reason': 'Payment batch changed while the workbook was being generated.',
        }
        document.save(update_fields=['status', 'validation_summary', 'updated_at'])
        raise PaymentBatchError('The payment batch changed while the workbook was being generated. Refresh and generate it again.')


@transaction.atomic
def cancel_batch(batch_id, *, reason: str, expected_revision, actor=None, request_id=''):
    reason = str(reason or '').strip() or 'Unsigned payment cancelled by staff confirmation.'
    # Serialize receipt-backed cancellation with preparation and replacement:
    # group, receipt, batch, then allocator. Never acquire a receipt after
    # holding its payment batch (preparation takes those locks in reverse).
    from core.models import GroupSheetConfiguration
    from payments.models import PaymentReceiptBatch
    source = PaymentBatch.objects.only('group_configuration_id', 'receipt_batch_id').get(pk=batch_id)
    GroupSheetConfiguration.objects.select_for_update().get(pk=source.group_configuration_id)
    receipt = (PaymentReceiptBatch.objects.select_for_update().get(pk=source.receipt_batch_id)
               if source.receipt_batch_id else None)
    if request_id:
        event = PaymentBatchEvent.objects.filter(request_id=request_id).first()
        if event and event.actor_id != getattr(actor, 'pk', None):
            raise PaymentBatchError('This cancellation belongs to another staff member.')
    replayed = _replayed_batch(
        request_id, action='cancelled', batch_id=batch_id, metadata={'reason': reason},
    )
    if replayed:
        return replayed
    batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
    _require_revision(batch, expected_revision)
    if batch.status == PaymentBatch.STATUS_COMPLETED:
        raise PaymentBatchError('A completed payment batch cannot be cancelled.')
    if batch.current_document_id:
        from core.models import DocumentPhysicalSignoff
        document = PaymentDocument.objects.select_for_update().get(pk=batch.current_document_id)
        if DocumentPhysicalSignoff.objects.filter(payment_document=document,
                source_version=document.version,
                source_checksum=hashlib.sha256(bytes(document.file_content or b'')).hexdigest(),
                status=DocumentPhysicalSignoff.STATUS_SIGNED_APPROVED).exists():
            raise PaymentBatchError('A signed payment batch cannot be cancelled.')
    if batch.status == PaymentBatch.STATUS_CANCELLED:
        return batch
    _supersede_document(batch)
    batch.status = PaymentBatch.STATUS_CANCELLED
    batch.cancellation_reason = reason
    batch.revision += 1
    batch.save()
    sequence = PaymentSequenceState.objects.select_for_update().filter(group_configuration_id=batch.group_configuration_id).first()
    if sequence:
        PaymentNumberClaim.objects.filter(sequence=sequence, batch=batch).update(batch=None)
        sequence.revision += 1
        sequence.save(update_fields=['revision', 'updated_at'])
    batch.case_memberships.filter(is_active=True).update(is_active=False)
    receipt_id = batch.receipt_batch_id
    if receipt_id:
        # Retain the source in the event but release the one-to-one live
        # workspace link so this delivery can be prepared again.
        batch.receipt_batch = None
        batch.save(update_fields=['receipt_batch', 'updated_at'])
        from payments.receipt_batches import _refresh_status
        _refresh_status(receipt)
    _record(batch, 'cancelled', actor=actor, request_id=request_id, metadata={'reason': reason, 'receipt_batch_id': str(receipt_id or '')})
    return batch


@transaction.atomic
def adjust_sequence(
    *, group_configuration, next_number, reason: str, actor=None,
    request_id='', expected_revision=None,
):
    """Explicit IT/Operations repair; only cancelled unsigned claims may be reused."""
    reason = str(reason or '').strip()
    if not reason:
        raise PaymentBatchError('Give a reason for changing the next payment number.')
    try:
        requested = int(next_number)
    except (TypeError, ValueError) as exc:
        raise PaymentBatchError('Enter a valid next payment number.') from exc
    if requested < 1:
        raise PaymentBatchError('The next payment number must be 1 or higher.')
    sequence, _ = PaymentSequenceState.objects.select_for_update().get_or_create(
        group_configuration=group_configuration, defaults={'next_number': 1, 'updated_by': actor},
    )
    if request_id:
        replay = PaymentSequenceEvent.objects.filter(request_id=request_id).first()
        if replay:
            if replay.number_after != requested or replay.reason != reason:
                raise PaymentBatchError('This request key was already used for a different payment-number change.')
            return sequence
    if expected_revision is not None:
        try:
            expected = int(expected_revision)
        except (TypeError, ValueError) as exc:
            raise PaymentBatchError('The payment-number revision is invalid. Refresh and retry.') from exc
        if expected != sequence.revision:
            raise PaymentBatchError('The payment number changed while you were working. Refresh and retry.')
    highest = PaymentBatch.objects.filter(
        group_configuration=group_configuration, payment_number__isnull=False,
    ).order_by('-payment_number').values_list('payment_number', flat=True).first() or 0
    if requested <= highest:
        raise PaymentBatchError(f'The next payment number must be higher than the allocated number {highest}.')
    before = sequence.next_number
    sequence.next_number = requested
    sequence.revision += 1
    sequence.updated_by = actor
    sequence.adjustment_reason = reason
    sequence.save()
    PaymentSequenceEvent.objects.create(
        sequence=sequence, action='adjusted', number_before=before, number_after=requested,
        revision_after=sequence.revision, actor=actor, reason=reason, request_id=request_id,
    )
    return sequence


def serialize_batch(batch: PaymentBatch, *, include_cases=True, visible_farmer_ids=None):
    memberships = [item for item in _active_memberships(batch) if visible_farmer_ids is None or item.farmer_id in visible_farmer_ids]
    cases = []
    counts = {'total': len(memberships), 'approved': 0, 'returned': 0, 'pending': 0, 'changed': 0}
    total = Decimal('0')
    mode_counts = {value: 0 for value, _label in PaymentBatchCase.MODE_CHOICES}
    previous_facts = {}
    if include_cases:
        for metadata in batch.events.filter(action='case_reviewed').order_by('-created_at', '-pk').values_list('metadata', flat=True):
            previous_facts.setdefault(metadata.get('farmer_id'), metadata.get('payment_review_facts') or {})
    field_groups = {
        'customer_no': 'Customer details', 'customer_name': 'Customer details', 'national_id': 'Customer details',
        'imab_customer_name': 'Customer details', 'primary_phone': 'Contact details', 'secondary_phone': 'Contact details',
        'branch': 'Branch / officer', 'system_branch': 'Branch / officer', 'loan_officer': 'Branch / officer',
        'order_number': 'Order', 'invoice_number': 'Invoice', 'balance_due': 'Amount', 'discount': 'Amount',
        'deposit_paid_hbg': 'Deposit', 'deposit_paid_jbl': 'Deposit', 'payment_mode': 'Payment mode',
        'preferred_repayment_day': 'Repayment terms', 'preferred_repayment_source': 'Repayment terms',
        'repayment_tenor_months': 'Repayment terms', 'repayment_tenor': 'Repayment terms',
        'payment_terms': 'Payment terms', 'payment_product': 'Product', 'product_version_id': 'Product',
        'final_decision': 'Final approval', 'final_decided_at': 'Final approval',
    }
    for item in memberships:
        review = getattr(item, 'review', None)
        digest = case_payment_digest(item.farmer, item.payment_mode)
        mode_counts[item.payment_mode] = mode_counts.get(item.payment_mode, 0) + 1
        changed = bool(review and review.reviewed_digest and review.reviewed_digest != digest)
        decision = PaymentCaseReview.DECISION_PENDING if changed or not review else review.decision
        counts[decision if decision in {'approved', 'returned', 'pending'} else 'pending'] += 1
        counts['changed'] += int(changed)
        if item.farmer.balance_due is not None:
            total += item.farmer.balance_due
        if include_cases:
            current_facts = json.loads(json.dumps(payment_review_facts(item.farmer, item.payment_mode), cls=DjangoJSONEncoder))
            prior = previous_facts.get(str(item.farmer_id), {})
            changed_fields = sorted({label for key, label in field_groups.items() if prior and prior.get(key) != current_facts.get(key)}) if changed else []
            from .pricing import calculate
            from core.services.requisition import requisition_deposit_values
            preview = calculate(item.farmer, item.payment_mode, *requisition_deposit_values(item.farmer))
            corrections = (batch.current_document.validation_summary or {}).get('revision_changes', {}) if batch.current_document_id else {}
            cases.append({
                'pricing': preview, 'terms': item.farmer.payment_terms,
                'months': item.farmer.repayment_tenor_months,
                'corrections': corrections.get(str(item.farmer_id), []),
                'farmer_id': str(item.farmer_id),
                'case_reference': display_case_reference(item.farmer),
                'customer_name': item.farmer.customer_name,
                'national_id': item.farmer.national_id,
                'primary_phone': item.farmer.primary_phone,
                'branch': item.farmer.system_branch or item.farmer.branch,
                'loan_officer': item.farmer.system_loan_officer or item.farmer.jbl_officer,
                'invoice_number': item.farmer.invoice_number,
                'order_number': item.farmer.order_number,
                'amount': str(item.farmer.balance_due) if item.farmer.balance_due is not None else '',
                'reviewed_by': display_name(review.reviewed_by.get_full_name() or review.reviewed_by.get_username()) if review and review.reviewed_by_id else '',
                'reviewed_at': review.reviewed_at.isoformat() if review and review.reviewed_at else None,
                'preferred_repayment_date': format_repayment_day(
                    item.farmer.repayment_day or item.farmer.repayment_date
                ).lower(),
                'payment_mode': item.payment_mode,
                'payment_mode_label': item.get_payment_mode_display(),
                'decision': decision,
                'comment': review.comment if review else '',
                'changed_since_review': changed,
                'changed_fields': changed_fields,
            })
    activity = []
    signed_scan_url = ''
    if include_cases:
        active_activity_ids = {str(item.farmer_id) for item in batch.case_memberships.all() if item.is_active}
        for event in batch.events.select_related('actor').order_by('-created_at', '-pk')[:20]:
            actor = event.actor
            event_farmer_id = str((event.metadata or {}).get('farmer_id') or '')
            if visible_farmer_ids is not None and event_farmer_id not in {str(value) for value in visible_farmer_ids}:
                continue
            activity.append({
                'action': event.action,
                'actor': (actor.get_full_name() or actor.get_username()) if actor else (event.metadata or {}).get('actor_label') or 'System',
                'created_at': event.created_at.isoformat(),
                'revision': event.revision,
                # The API authorizes current members. Do not reveal a removed
                # case's historical comments through an otherwise scoped batch.
                'changes': _payment_activity_changes(event) if not event_farmer_id or event_farmer_id in active_activity_ids else [],
            })
        if batch.current_document_id and visible_farmer_ids is None:
            from core.models import DocumentPhysicalSignoff

            signed_scan_url = (
                DocumentPhysicalSignoff.objects.filter(
                    payment_document_id=batch.current_document_id,
                    status=DocumentPhysicalSignoff.STATUS_SIGNED_APPROVED,
                )
                .order_by('-approved_at', '-created_at')
                .values_list('drive_url', flat=True)
                .first()
                or ''
            )
    mode_labels = dict(PaymentBatchCase.MODE_CHOICES)
    payment_mode_summary = ' · '.join(
        f'{count} {mode_labels[mode]}' for mode, count in mode_counts.items() if count
    ) or 'No cases'
    held_items = []
    receipt_id = str(batch.receipt_batch_id or '')
    if receipt_id and include_cases and visible_farmer_ids is None:
        included_farmer_ids = {str(membership.farmer_id) for membership in memberships}
        for item in batch.receipt_batch.items.select_related('invoice', 'farmer').order_by('created_at'):
            payable_not_added = (
                item.status in {
                    PaymentReceiptItem.STATUS_MATCHED,
                    PaymentReceiptItem.STATUS_NAME_CHANGE,
                }
                and item.farmer_id
                and str(item.farmer_id) not in included_farmer_ids
            )
            if item.status in {
                PaymentReceiptItem.STATUS_MATCHED,
                PaymentReceiptItem.STATUS_NAME_CHANGE,
            } and not payable_not_added:
                continue
            held_items.append({
                'id': str(item.id), 'status': item.status, 'status_label': item.get_status_display(),
                'reason': item.reason,
                'invoice_no': item.invoice.invoice_no if item.invoice_id else '',
                'invoice_holder_name': item.invoice.customer_name if item.invoice_id else '',
                'applicant_name': (item.farmer.imab_customer_name or item.farmer.customer_name) if item.farmer_id else '',
                'farmer_id': str(item.farmer_id or ''),
                'can_add_to_payment': bool(payable_not_added),
            })
    requires_re_review = counts['pending'] > 0 and batch.status in {
        PaymentBatch.STATUS_REVIEW_COMPLETE, PaymentBatch.STATUS_AWAITING_SCAN,
    }
    return {
        'id': str(batch.pk), 'payment_number': batch.payment_number,
        'receipt_batch_id': receipt_id, 'held_items': held_items,
        'payment_mode_summary': payment_mode_summary, 'payment_mode_counts': mode_counts,
        'status': batch.status, 'status_label': batch.get_status_display(),
        'reviewing_revision': bool(batch.current_document_id and batch.current_document.status == 'preview'
                                   and batch.current_document.validation_summary.get('revision_changes')),
        'requires_re_review': requires_re_review,
        'approval_queue_status': PaymentBatch.STATUS_IN_REVIEW if requires_re_review else batch.status,
        'revision': batch.revision, 'counts': counts, 'total_amount': str(total),
        'cases': cases, 'activity': activity, 'current_document_id': str(batch.current_document_id or ''),
        'current_document_url': batch.current_document.drive_url if batch.current_document_id else '',
        'current_document_download_url': f'/api/portal/payments/batches/{batch.pk}/workbook/' if batch.current_document_id else '',
        'signed_scan_url': signed_scan_url,
        'cancellation_reason': batch.cancellation_reason,
        'created_at': batch.created_at.isoformat(), 'submitted_at': batch.submitted_at.isoformat() if batch.submitted_at else None,
        'completed_at': batch.completed_at.isoformat() if batch.completed_at else None,
    }


def payment_queue_queryset(queryset, *, approved_farmer_ids=None, partial_scope=False):
    """Whole-batch authorization and exact review queue before pagination.

    Only potentially stale settled reviews need digest reconciliation. Stream
    these rather than loading all historical memberships and document blobs.
    No state is mutated by a read.
    """
    from django.db.models import Exists, OuterRef, Q, Case, When, Value, CharField, F
    active = PaymentBatchCase.objects.filter(batch_id=OuterRef('pk'), is_active=True)
    if approved_farmer_ids is not None:
        if partial_scope:
            queryset = queryset.annotate(has_scoped_case=Exists(active.filter(farmer_id__in=approved_farmer_ids))).filter(has_scoped_case=True)
        else:
            queryset = queryset.annotate(has_unscoped_case=Exists(active.exclude(farmer_id__in=approved_farmer_ids))).filter(has_unscoped_case=False)
    unsettled = active.filter(Q(review__isnull=True) | ~Q(review__decision=PaymentCaseReview.DECISION_APPROVED)
                              | Q(review__reviewed_digest=''))
    suspect = PaymentBatchCase.objects.filter(
        batch_id__in=queryset.filter(status__in=[PaymentBatch.STATUS_REVIEW_COMPLETE, PaymentBatch.STATUS_AWAITING_SCAN]).values('pk'),
        is_active=True, review__reviewed_digest__gt='',
    ).select_related('farmer', 'review')
    changed_batches = set()
    for member in suspect.iterator(chunk_size=100):
        if member.review.reviewed_digest != case_payment_digest(member.farmer, member.payment_mode):
            changed_batches.add(member.batch_id)
    return queryset.annotate(has_pending_review=Exists(unsettled)).annotate(approval_queue_state=Case(
        When(Q(status__in=[PaymentBatch.STATUS_REVIEW_COMPLETE, PaymentBatch.STATUS_AWAITING_SCAN])
             & (Q(has_pending_review=True) | Q(pk__in=changed_batches)), then=Value(PaymentBatch.STATUS_IN_REVIEW)),
        default=F('status'), output_field=CharField(),
    ))


def payment_queue_counts(queryset, *, approval=False):
    from django.db.models import Count, Q
    keys = ('all', 'open', 'completed', 'cancelled', 'in_review', 'review_complete')
    review_field = 'approval_queue_state' if approval else 'status'
    counts = queryset.aggregate(
        all=Count('pk'), open=Count('pk', filter=~Q(status__in=['completed', 'cancelled'])),
        completed=Count('pk', filter=Q(status='completed')), cancelled=Count('pk', filter=Q(status='cancelled')),
        in_review=Count('pk', filter=Q(**{review_field: 'in_review'})),
        review_complete=Count('pk', filter=Q(**{review_field: 'review_complete'})),
    )
    return {key: counts[key] for key in keys}


@transaction.atomic
def complete_batch_for_document(document, *, actor=None, request_id=''):
    batch = PaymentBatch.objects.select_for_update().filter(current_document=document).first()
    if not batch:
        return None
    if batch.status == PaymentBatch.STATUS_COMPLETED:
        return batch
    if batch.status != PaymentBatch.STATUS_AWAITING_SCAN:
        raise PaymentBatchError('This workbook is no longer the current payment batch version.')
    batch._activity_before = _activity_facts(batch)
    if not payment_reviews_current(batch):
        raise PaymentBatchError('Payment details changed after review. The changed cases need payment review again.')
    document.status = 'completed'
    document.finalized_by = getattr(actor, 'get_full_name', lambda: '')() or getattr(actor, 'username', '')
    document.finalized_at = timezone.now()
    document.save(update_fields=['status', 'finalized_by', 'finalized_at', 'updated_at'])
    batch.status = PaymentBatch.STATUS_COMPLETED
    batch.completed_by = actor
    batch.completed_at = timezone.now()
    batch.revision += 1
    batch.save()
    from core.services.jawabu_case360 import record_pipeline_event
    from core.services.portal_publication import reserve_farmer_publication
    from core.services.workflow_transitions import next_workflow_revision
    for item in _active_memberships(batch):
        farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=item.farmer_id)
        revision_before, revision_after = next_workflow_revision(farmer)
        farmer.save(update_fields=['workflow_revision', 'updated_at'])
        record_pipeline_event(
            farmer, action='payment_finalized', stage_key='payment',
            actor=document.finalized_by, request_id=f'payment-batch:{batch.id}:{item.farmer_id}',
            source='payment_batch',
            new_values={'payment_number': str(batch.payment_number), 'payment_mode': item.payment_mode},
            metadata={'payment_batch_id': str(batch.id), 'payment_document_id': str(document.id)},
            actor_user=actor,
            revision_before=revision_before,
            revision_after=revision_after,
        )
        reserve_farmer_publication(
            farmer,
            request_id=f'payment-batch:{batch.id}:{farmer.id}:completed',
            requested_by=actor,
            requested_by_label=document.finalized_by,
            required_capability='portal.payment.prepare',
            deduplication_namespace='payment-batch-complete',
        )
    _record(batch, 'signed_scan_accepted', actor=actor, request_id=request_id, metadata={'document_id': str(document.id)})
    return batch
