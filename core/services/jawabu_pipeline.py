"""
JBL Pipeline queue service.

Provides pure-Django queryset helpers for each pipeline stage, plus the
write functions that advance a farmer record through the workflow. The
credit decision gate is enforced here (server-side) so it is impossible
to bypass via direct API calls.

Stage overview:
  Stage 1 — HB imports farmer via CSV upload          → sign_date populated
  Stage 2 — JBL officer logs site visit               → jbl_visit_date populated
  Stage 3 — Credit analyst records decision            → credit_decision set
  Stage 4 — Admin assigns requisition / order number  → order_number set (GATED)
"""
from __future__ import annotations

from core.services.presentation import display_name

from core.services.portal_search import case_search

import logging
import uuid
from datetime import date, datetime, timedelta
from itertools import zip_longest
from typing import Any

from core.services.workflow_links import include_record_reference

from django.conf import settings
from django.utils import timezone
from django.db import transaction
from django.db.models import Case, CharField, F, OuterRef, Q, Subquery, Value, When

from core.models import JawabuFarmerMaster, JawabuPipelineEvent
from core.services.miniapp_deletion_sheets import guarded_publication
from core.services.jawabu_comments import master_comment_history, record_case_comment
from core.services.requisition_partners import fulfillment_partner_for_farmer
from core.services.workflow_transitions import next_workflow_revision, validate_workflow_revision

JBL_MEDIA_CATEGORIES = {
    'CLIENT_ID': 'Client ID',
    'LAF': 'LAF document',
    'JBL_VISIT_PHOTO': 'JBL visit photo',
}
JBL_FORWARD_EVIDENCE_CATEGORIES = ('CLIENT_ID', 'LAF', 'JBL_VISIT_PHOTO')
JBL_SCHEDULING_STATUS = 'JBL to Schedule Visit'

logger = logging.getLogger(__name__)

# ── Approved statuses that signal a client may move to credit review ──────────
JBL_FORWARD_STATUS = 'Visited, Awaiting Credit Analysis'
JBL_FORWARD_STATUSES = frozenset({JBL_FORWARD_STATUS})
JBL_VISIT_OUTCOMES = frozenset({
    JBL_FORWARD_STATUS, 'Rescheduled', 'Deferred / On Hold',
    'Rejected by JBL', 'Opted for Cash', 'Opted for Other Partner',
})

CREDIT_APPROVED = 'Approved'
CREDIT_TERMINAL = frozenset({'Approved', 'Rejected', 'Deferred / On Hold'})
CREDIT_RECORDED_DECISIONS = CREDIT_TERMINAL
FINAL_DECISION_APPROVED = 'Approved'
FINAL_DECISION_TERMINAL = frozenset({'Approved', 'Rejected', 'Deferred / On Hold'})


class JawabuWorkflowState:
    """Canonical owner of the next operational step for an application."""

    JBL_VISIT = 'jbl_visit'
    CREDIT = 'credit'
    FINAL_REVIEW = 'final_review'
    ORDER = 'order'
    ORDERED = 'ordered'
    DEFERRED = 'deferred'
    REJECTED = 'rejected'
    WITHDRAWN = 'withdrawn'


JAWABU_TERMINAL_STATES = frozenset({
    JawabuWorkflowState.REJECTED,
    JawabuWorkflowState.WITHDRAWN,
    JawabuWorkflowState.ORDERED,
})


def infer_workflow_state(farmer: JawabuFarmerMaster) -> str:
    """Derive a safe initial state for pre-integrity historical records."""
    if farmer.order_number:
        return JawabuWorkflowState.ORDERED
    if farmer.final_decision == 'Approved':
        return JawabuWorkflowState.ORDER
    if farmer.jbl_visit_status in {'Opted for Cash', 'Opted for Other Partner', 'Client Withdrew', 'Cancelled'}:
        return JawabuWorkflowState.WITHDRAWN
    if farmer.final_decision == 'Rejected':
        return JawabuWorkflowState.REJECTED
    if farmer.final_decision == 'Deferred / On Hold':
        return JawabuWorkflowState.DEFERRED
    if farmer.credit_decision == 'Rejected':
        return JawabuWorkflowState.REJECTED
    if farmer.credit_decision == 'Deferred / On Hold':
        return JawabuWorkflowState.DEFERRED
    if farmer.credit_decision == 'Approved':
        return JawabuWorkflowState.FINAL_REVIEW
    if farmer.jbl_visit_status == 'Deferred / On Hold':
        return JawabuWorkflowState.DEFERRED
    if farmer.jbl_visit_status in {'Rejected by JBL'}:
        return JawabuWorkflowState.REJECTED
    if farmer.deferred_until:
        return JawabuWorkflowState.DEFERRED
    if farmer.jbl_visit_date:
        return JawabuWorkflowState.CREDIT
    return JawabuWorkflowState.JBL_VISIT


def current_workflow_state(farmer: JawabuFarmerMaster) -> str:
    return str(farmer.workflow_state or infer_workflow_state(farmer))


def credit_decision_label(farmer: JawabuFarmerMaster) -> str:
    """Distinguish imported credit history from an actual Portal review."""
    if (farmer.source == 'portal_legacy'
            and not farmer.credit_decided_at and not farmer.credit_decided_by
            and farmer.legacy_records.filter(committed_at__isnull=False).exists()
            and not farmer.pipeline_events.filter(action__in=['credit_decision_recorded', 'jbl_visit_completed']).exists()):
        return 'Legacy'
    visit_deferred = (
        current_workflow_state(farmer) == JawabuWorkflowState.DEFERRED
        and (farmer.deferred_stage == 'jbl_visit' or farmer.jbl_visit_status == 'Deferred / On Hold')
    )
    if visit_deferred and farmer.credit_decision in {'', 'Pending'}:
        return 'Not done'
    return farmer.credit_decision or 'Pending'


class PaymentNumberProjectionConflict(ValueError):
    """A case cannot expose more than one accepted payment number."""


def completed_payment_number_for_farmer(farmer: JawabuFarmerMaster) -> str:
    """Return the one payment number safe to publish to Master Data.

    A number is operationally meaningful only after the exact signed payment
    scan has been accepted. Draft, review and awaiting-scan batches must never
    leak a number into the shared register. More than one completed batch is a
    data-reconciliation problem, not something a projection may guess about.
    """
    from payments.models import PaymentBatch

    numbers = list(
        PaymentBatch.objects.filter(
            status=PaymentBatch.STATUS_COMPLETED,
            current_document__status='completed',
            case_memberships__farmer=farmer,
            case_memberships__is_active=True,
            payment_number__isnull=False,
        ).order_by('payment_number').values_list('payment_number', flat=True).distinct()
    )
    if len(numbers) > 1:
        raise PaymentNumberProjectionConflict(
            'This case has more than one accepted payment number. Reconcile the completed payment batches before publishing Master Data.'
        )
    return str(numbers[0]) if numbers else ''


def completed_payment_mode_for_farmer(farmer: JawabuFarmerMaster) -> str:
    """Return the accepted, per-case payment route safe for Master Data.

    Payment mode is a decision made per case, not a batch-wide label.  As
    with the official payment number, it becomes visible in the shared
    register only after the exact signed payment document has been accepted.
    This prevents a draft selection from being mistaken for a completed
    payment instruction.
    """
    from payments.models import PaymentBatch, PaymentBatchCase

    modes = list(
        PaymentBatchCase.objects.filter(
            farmer=farmer,
            is_active=True,
            batch__status=PaymentBatch.STATUS_COMPLETED,
            batch__current_document__status='completed',
        ).order_by('batch__payment_number').values_list('payment_mode', flat=True).distinct()
    )
    if len(modes) > 1:
        raise PaymentNumberProjectionConflict(
            'This case has more than one accepted payment mode. Reconcile the completed payment batches before publishing Master Data.'
        )
    labels = {
        'LOAN-JAWABU': 'Loan - Jawabu',
        'CASH': 'Cash',
    }
    return labels.get(str(modes[0]), '') if modes else ''


def _homebiogas_action_for_pipeline(farmer: JawabuFarmerMaster):
    """Read the hard-cutover fulfilment state without changing pre-cutover rows."""
    from hb_operations.models import HomeBiogasAction

    if 'homebiogas_action' in farmer._state.fields_cache:
        return farmer._state.fields_cache['homebiogas_action']
    return HomeBiogasAction.objects.filter(farmer=farmer).only(
        'installation_status', 'commissioning_status',
    ).first()


def current_pipeline_state_label(farmer: JawabuFarmerMaster) -> str:
    """Return the concise, staff-facing owner/status for Master Data.

    This is deliberately derived from canonical Django state and immutable
    pipeline events.  Visit/credit/final-decision columns retain the detailed
    historical decision; this label answers only what happens next.
    """
    if is_reappraisal_required(farmer):
        return 'Reappraisal Required'

    state = current_workflow_state(farmer)
    if state == 'legacy_review':
        return 'Legacy review - stage not confirmed'
    deferred_labels = {
        'jbl_visit': 'Deferred — JBL Visit',
        'credit': 'Deferred — Credit',
        'final': 'Deferred — Head of Rural Review',
        'order': 'Deferred — Order',
        'payment': 'Deferred — Payment',
    }
    if state == JawabuWorkflowState.DEFERRED:
        return deferred_labels.get(str(farmer.deferred_stage or ''), 'Deferred')

    visit_status = str(farmer.jbl_visit_status or '').strip()
    if farmer.source == 'portal_legacy' and state == JawabuWorkflowState.REJECTED:
        if farmer.final_decision == 'Rejected':
            return 'Rejected — Head of Rural Review'
        if farmer.credit_decision == 'Rejected':
            return 'Rejected — Credit'
        return 'Rejected by JBL' if visit_status == 'Rejected by JBL' else 'Rejected'
    if farmer.source == 'portal_legacy' and state == JawabuWorkflowState.WITHDRAWN:
        from core.services.portal_withdrawals import STAGES
        label = STAGES.get(farmer.withdrawn_stage, ('', ''))[0]
        return f'Withdrawn — {label}' if label else 'Withdrawn'
    legacy_active_state = farmer.source == 'portal_legacy' and farmer.workflow_state in {
        JawabuWorkflowState.JBL_VISIT, JawabuWorkflowState.CREDIT,
        JawabuWorkflowState.FINAL_REVIEW, JawabuWorkflowState.ORDER,
    }
    if legacy_active_state and visit_status != 'Rescheduled':
        visit_status = ''
    if visit_status == 'Rejected by JBL':
        return 'Rejected by JBL'
    if visit_status == 'Opted for Cash':
        return 'Closed — Opted for Cash'
    if visit_status == 'Opted for Other Partner':
        return 'Closed — Other Partner'
    if state == JawabuWorkflowState.REJECTED:
        if farmer.final_decision == 'Rejected':
            return 'Rejected — Head of Rural Review'
        if farmer.credit_decision == 'Rejected':
            return 'Rejected — Credit'
        return 'Rejected'
    if state == JawabuWorkflowState.WITHDRAWN:
        from core.services.portal_withdrawals import STAGES
        label = STAGES.get(farmer.withdrawn_stage, ('', ''))[0]
        return f'Withdrawn — {label}' if label else 'Withdrawn'

    # Payment is deliberately a separate governed workspace. A completed
    # payment changes the payment register, never the delivery stage.
    hb_action = _homebiogas_action_for_pipeline(farmer)
    if hb_action:
        if hb_action.commissioning_status == 'commissioned':
            return 'Commissioned'
        if hb_action.installation_status == 'installed':
            return 'Installed — Awaiting Commissioning'
        if hb_action.installation_status == 'closed':
            return 'Installation Closed'
        return 'Installation in Progress'

    if farmer.requisition_batch_id:
        return 'Awaiting signed order'

    if legacy_active_state:
        return {
            JawabuWorkflowState.JBL_VISIT: 'JBL Visit Rescheduled' if visit_status == 'Rescheduled' else 'Awaiting JBL Visit',
            JawabuWorkflowState.CREDIT: 'Awaiting Credit Analysis',
            JawabuWorkflowState.FINAL_REVIEW: 'Awaiting Head of Rural Review',
            JawabuWorkflowState.ORDER: 'Ready for Order',
        }[state]

    if farmer.order_number:
        if farmer.legacy_fulfillment_partner:
            return 'Legacy order - confirm HB handover'
        return 'Awaiting signed order'

    if state == JawabuWorkflowState.ORDER:
        return 'Ready for Order'
    if state == JawabuWorkflowState.FINAL_REVIEW:
        return 'Awaiting Head of Rural Review'
    if state == JawabuWorkflowState.CREDIT:
        return 'Awaiting Credit Analysis'

    if visit_status == 'Rescheduled':
        return 'JBL Visit Rescheduled'
    if visit_status == 'Deferred / On Hold':
        return 'Deferred — JBL Visit'
    if not farmer.hbg_visit_date and not farmer.sign_date:
        return 'Awaiting HBG Visit'
    return 'Awaiting JBL Visit'


def _advance_state(
    farmer: JawabuFarmerMaster,
    state: str,
    *,
    before_state: str | None = None,
) -> tuple[str, int, int]:
    """Set state entry time only when responsibility actually changes.

    Callers snapshot ``before_state`` before changing decision fields. Those
    fields can themselves influence historical-state inference, so inferring
    after mutation would corrupt the transition audit trail.
    """
    before_state = before_state or current_workflow_state(farmer)
    revision_before, revision_after = next_workflow_revision(farmer)
    farmer.workflow_state = state
    if state != before_state or farmer.workflow_state_entered_at is None:
        farmer.workflow_state_entered_at = timezone.now()
    return before_state, revision_before, revision_after


def _is_actionable_at_stage(
    farmer: JawabuFarmerMaster,
    state: str,
    *,
    deferred_stage: str,
) -> bool:
    """Allow a stage owner to resume only its own non-expired deferral.

    The comparison deliberately uses the canonical persisted state rather than
    the fields being submitted. This prevents a direct API request from
    skipping a team merely by supplying a plausible downstream decision.
    """
    from portal_legacy.continuation import requires_confirmation
    if requires_confirmation(farmer):
        return False
    current_state = current_workflow_state(farmer)
    return current_state == state or (
        current_state == JawabuWorkflowState.DEFERRED
        and farmer.deferred_stage == deferred_stage
    )


def _wrong_stage_message(farmer: JawabuFarmerMaster, expected_state: str) -> str:
    from portal_legacy.continuation import CONFIRMATION_REQUIRED, requires_confirmation
    if requires_confirmation(farmer):
        return CONFIRMATION_REQUIRED
    return (
        f"This case is currently with {current_workflow_state(farmer).replace('_', ' ')}. "
        f"It must be at {expected_state.replace('_', ' ')} before this action can be recorded."
    )


DEFERRAL_MAX_DAYS = 60


def effective_reappraisal_date(farmer: JawabuFarmerMaster):
    stored = farmer.deferred_until
    if not farmer.deferred_at:
        return stored
    policy_date = timezone.localdate(farmer.deferred_at) + timedelta(days=DEFERRAL_MAX_DAYS)
    return min(stored, policy_date) if stored else policy_date


def is_reappraisal_required(farmer: JawabuFarmerMaster, *, today=None) -> bool:
    if current_workflow_state(farmer) != JawabuWorkflowState.DEFERRED:
        return False
    today = today or timezone.localdate()
    due = effective_reappraisal_date(farmer)
    return bool(due and today >= due)


def _set_deferral(farmer: JawabuFarmerMaster, stage: str, actor: str, request_id: str = '') -> None:
    now = timezone.now()
    farmer.deferred_at = now
    farmer.deferred_stage = stage
    farmer.deferred_until = timezone.localdate(now) + timedelta(days=DEFERRAL_MAX_DAYS)
    from core.services.jawabu_case360 import record_pipeline_event
    record_pipeline_event(
        farmer, action='deferral_started', stage_key=stage, actor=actor,
        request_id=f'{request_id}:deferred' if request_id else '',
        new_values={'deferred_until': farmer.deferred_until.isoformat()},
    )


def _clear_deferral(farmer: JawabuFarmerMaster, actor: str = '', request_id: str = '') -> None:
    prior_stage = farmer.deferred_stage
    prior_until = farmer.deferred_until
    farmer.deferred_at = None
    farmer.deferred_stage = ''
    farmer.deferred_until = None
    if prior_stage:
        from core.services.jawabu_case360 import record_pipeline_event
        record_pipeline_event(
            farmer, action='deferral_ended', stage_key=prior_stage, actor=actor,
            request_id=f'{request_id}:deferral-ended' if request_id else '',
            old_values={'deferred_until': prior_until.isoformat() if prior_until else None},
        )


def reappraisal_required_queue():
    today = timezone.localdate()
    return deferred_queue(status=JawabuWorkflowState.DEFERRED).filter(
        Q(deferred_until__lte=today)
        | Q(deferred_at__date__lte=today - timedelta(days=DEFERRAL_MAX_DAYS)),
    ).order_by('deferred_until', 'customer_name')


# ── Queue filters ─────────────────────────────────────────────────────────────

def jbl_visit_queue(search: str = '', *, status=None):
    """
    Stage 2 queue — farmers HB has visited but JBL has not yet called on.

    Filter: HBG Visit Date present AND JBL Visit Date absent.
    """
    qs = JawabuFarmerMaster.objects.filter(
        status='active',
    ).filter(
        Q(workflow_state=JawabuWorkflowState.JBL_VISIT)
        | Q(workflow_state='', jbl_visit_date__isnull=True)
    ).filter(Q(hbg_visit_date__isnull=False) | ~Q(sign_date='') | Q(source='jawabu_office_lead'))
    search = str(search or '').strip()
    if search:
        qs = qs.filter(
            case_search(search)
            | Q(national_id__icontains=search)
            | Q(primary_phone__icontains=search)
            | Q(customer_no__icontains=search)
            | Q(county__icontains=search)
            | Q(branch__icontains=search)
        )
    selected = set(status if isinstance(status, (list, tuple, set)) else [status]) - {None, ''}
    if selected and not selected <= {'deposit_pending', 'awaiting_visit'}:
        return qs.none()
    from hb_operations.deposits import deposit_queryset, REQUIRED_DEPOSIT
    qs = deposit_queryset(qs)
    unforwarded = Q(jbl_visit_date__isnull=True) | Q(jbl_visit_status__in=['Rescheduled', 'Deferred / On Hold'])
    sufficient = Q(_deposit_total__gte=REQUIRED_DEPOSIT) | ~unforwarded
    held = unforwarded & (Q(_deposit_total__lt=REQUIRED_DEPOSIT) | Q(_deposit_total__isnull=True))
    qs = qs.annotate(_deposit_held=Case(When(held, then=Value(1)), default=Value(0)))
    if len(selected) == 1:
        qs = qs.filter(sufficient if 'awaiting_visit' in selected else held)
    # The operational hand-off starts with the oldest HBG visit. County is
    # not a workflow ordering key and caused records to appear out of sequence.
    return qs.order_by('_deposit_held', F('hbg_visit_date').asc(nulls_last=True), 'sign_date', 'customer_name', 'pk')



def _queue_approval_status(gate):
    """Find expired approvals before a detail read persists their expiry."""
    from core.models import JawabuApprovalRecord

    latest = JawabuApprovalRecord.objects.filter(
        farmer_id=OuterRef('pk'), gate=gate, payment_document__isnull=True,
    ).annotate(queue_status=Case(
        When(status__in=[JawabuApprovalRecord.STATUS_ACTIVE, JawabuApprovalRecord.STATUS_CONDITIONS_PENDING],
             expires_at__lte=timezone.now(), then=Value(JawabuApprovalRecord.STATUS_EXPIRED)),
        default=F('status'), output_field=CharField(),
    )).order_by('-decided_at', '-created_at').values('queue_status')[:1]
    return Subquery(latest)


def credit_queue():
    """
    Stage 3 queue - JBL/BRO analysis after a JBL visit.

    Include invalidated, un-ordered decisions so the analyst can re-review
    before Head of Rural makes a new decision.
    """
    from core.models import JawabuApprovalRecord

    return JawabuFarmerMaster.objects.filter(status='active').annotate(
        _credit_approval_status=_queue_approval_status(JawabuApprovalRecord.GATE_CREDIT),
    ).filter(
        (Q(workflow_state=JawabuWorkflowState.CREDIT)
         & (~Q(credit_decision__in=CREDIT_TERMINAL)
            | (Q(credit_decision=CREDIT_APPROVED) & (Q(imab_created='') | Q(customer_no='')))))
        | Q(workflow_state='', jbl_visit_date__isnull=False, credit_decision='')
        | (Q(workflow_state__in=[JawabuWorkflowState.FINAL_REVIEW, JawabuWorkflowState.ORDER])
           & Q(order_number='', credit_decision=CREDIT_APPROVED)
           & Q(_credit_approval_status__in=[JawabuApprovalRecord.STATUS_INVALIDATED, JawabuApprovalRecord.STATUS_EXPIRED]))
    ).order_by('jbl_visit_date', 'customer_name')


def final_review_queue():
    """
    Stage 4 queue - Head of Rural final review.

    Include invalidated, un-ordered final decisions only after credit is valid.
    """
    from core.models import JawabuApprovalRecord

    return JawabuFarmerMaster.objects.filter(status='active').annotate(
        _final_approval_status=_queue_approval_status(JawabuApprovalRecord.GATE_FINAL_REVIEW),
        _credit_approval_status=_queue_approval_status(JawabuApprovalRecord.GATE_CREDIT),
    ).filter(
        (Q(workflow_state=JawabuWorkflowState.FINAL_REVIEW)
         | Q(workflow_state='', credit_decision='Approved'))
        & ~Q(final_decision__in=FINAL_DECISION_TERMINAL)
        | Q(workflow_state__in=[JawabuWorkflowState.FINAL_REVIEW, JawabuWorkflowState.ORDER], order_number='',
            _final_approval_status__in=[JawabuApprovalRecord.STATUS_INVALIDATED, JawabuApprovalRecord.STATUS_EXPIRED])
    ).filter(
        Q(_credit_approval_status__isnull=True)
        | ~Q(_credit_approval_status__in=[JawabuApprovalRecord.STATUS_INVALIDATED, JawabuApprovalRecord.STATUS_EXPIRED]),
    ).filter(credit_decision=CREDIT_APPROVED, imab_created='Yes').exclude(customer_no='').order_by(
        'credit_decided_at', 'jbl_visit_date', 'customer_name',
    )


def requisition_queue():
    """
    Stage 5 queue - Head of Rural approved, order number not yet assigned.

    Filter: final_decision = Approved AND order_number empty.
    """
    return JawabuFarmerMaster.objects.filter(
        final_decision=FINAL_DECISION_APPROVED,
        order_number='',
        status='active',
    ).filter(
        Q(workflow_state=JawabuWorkflowState.ORDER) | Q(workflow_state='')
    ).order_by('final_decided_at', 'customer_name')


def deferred_queue(status=''):
    """Current deferred/rejected work, never a previous decision on a closed case.

    Canonical states win. Legacy rows use the furthest recorded decision;
    expired holds remain visible here and in the reappraisal action queue.
    """
    legacy_state = Case(
        When(~Q(order_number=''), then=Value(JawabuWorkflowState.ORDERED)),
        When(final_decision='Approved', then=Value(JawabuWorkflowState.ORDER)),
        When(jbl_visit_status__in=['Opted for Cash', 'Opted for Other Partner', 'Client Withdrew', 'Cancelled'],
             then=Value(JawabuWorkflowState.WITHDRAWN)),
        When(final_decision='Rejected', then=Value(JawabuWorkflowState.REJECTED)),
        When(final_decision='Deferred / On Hold', then=Value(JawabuWorkflowState.DEFERRED)),
        When(credit_decision='Rejected', then=Value(JawabuWorkflowState.REJECTED)),
        When(credit_decision='Deferred / On Hold', then=Value(JawabuWorkflowState.DEFERRED)),
        When(credit_decision='Approved', then=Value(JawabuWorkflowState.FINAL_REVIEW)),
        When(jbl_visit_status='Rejected by JBL', then=Value(JawabuWorkflowState.REJECTED)),
        When(Q(jbl_visit_status='Deferred / On Hold') | Q(deferred_until__isnull=False),
             then=Value(JawabuWorkflowState.DEFERRED)),
        default=Value(''), output_field=CharField(),
    )
    qs = JawabuFarmerMaster.objects.filter(status='active').alias(
        _revisit_state=Case(When(workflow_state='', then=legacy_state),
                            default=F('workflow_state'), output_field=CharField()),
    ).filter(_revisit_state__in=[JawabuWorkflowState.DEFERRED, JawabuWorkflowState.REJECTED, JawabuWorkflowState.WITHDRAWN, 'legacy_review'])
    selected = status if isinstance(status, (list, tuple)) else [status]
    selected = [value for value in selected if value]
    if selected:
        qs = qs.filter(_revisit_state__in=selected)
    return qs.order_by('-updated_at')

def all_cases(search: str = '', county: str = '', branch: str = '', status: str = ''):
    """
    Full farmer list with optional search, county, and branch filters.
    Aggregates across all groups.
    """
    qs = JawabuFarmerMaster.objects.all()
    for field, values in [('county', county), ('branch', branch)]:
        values = values if isinstance(values, (list, tuple)) else [values]
        selected = [str(value).strip() for value in values if str(value).strip()]
        if selected:
            condition = Q(pk__in=[])
            for value in selected:
                condition |= Q(**{f'{field}__iexact': value})
            qs = qs.filter(condition)
    if status:
        status_filters = {'legacy_review': Q(workflow_state='legacy_review'),
            JawabuWorkflowState.JBL_VISIT: Q(workflow_state=JawabuWorkflowState.JBL_VISIT) | Q(workflow_state='', jbl_visit_date__isnull=True, deferred_until__isnull=True, final_decision='', credit_decision__in=['', 'Pending']),
            JawabuWorkflowState.CREDIT: Q(workflow_state=JawabuWorkflowState.CREDIT) | Q(workflow_state='', jbl_visit_status=JBL_FORWARD_STATUS, credit_decision__in=['', 'Pending']),
            JawabuWorkflowState.FINAL_REVIEW: Q(workflow_state=JawabuWorkflowState.FINAL_REVIEW) | Q(workflow_state='', credit_decision='Approved', final_decision=''),
            JawabuWorkflowState.ORDER: Q(workflow_state=JawabuWorkflowState.ORDER) | Q(workflow_state='', final_decision='Approved', order_number=''),
            JawabuWorkflowState.ORDERED: Q(workflow_state=JawabuWorkflowState.ORDERED) | Q(workflow_state='', order_number__gt=''),
            JawabuWorkflowState.DEFERRED: Q(workflow_state=JawabuWorkflowState.DEFERRED) | Q(workflow_state='', jbl_visit_status='Deferred / On Hold') | Q(workflow_state='', credit_decision='Deferred / On Hold') | Q(workflow_state='', final_decision='Deferred / On Hold'),
            JawabuWorkflowState.REJECTED: Q(workflow_state=JawabuWorkflowState.REJECTED) | Q(workflow_state='', jbl_visit_status='Rejected by JBL') | Q(workflow_state='', credit_decision='Rejected') | Q(workflow_state='', final_decision='Rejected'),
            JawabuWorkflowState.WITHDRAWN: Q(workflow_state=JawabuWorkflowState.WITHDRAWN) | Q(workflow_state='', jbl_visit_status__in=['Opted for Cash', 'Opted for Other Partner', 'Client Withdrew']),
        }
        selected_statuses = status if isinstance(status, (list, tuple)) else [status]
        condition = Q(pk__in=[])
        for selected_status in selected_statuses:
            condition |= status_filters.get(selected_status, Q(pk__in=[]))
        qs = qs.filter(condition)
    if search:
        qs = qs.filter(
            case_search(search) |
            Q(primary_phone__icontains=search) |
            Q(national_id__icontains=search)
        )
    return qs.order_by('county', 'customer_name')


# ── Queue counts (dashboard) ──────────────────────────────────────────────────


def pipeline_counts() -> dict[str, int]:
    """Return queue counts for all stages - drives the portal dashboard."""
    return {
        'jbl_queue': jbl_visit_queue().count(),
        'credit_queue': credit_queue().count(),
        'final_review_queue': final_review_queue().count(),
        'requisition_queue': requisition_queue().count(),
        'deferred': deferred_queue().count() + reappraisal_required_queue().count(),
        'reappraisal_required': reappraisal_required_queue().count(),
        'total': all_cases().count(),
    }

def _jbl_visit_village_error(farmer, village):
    value = str((farmer.village if village is None else village) or '').strip()
    if not value:
        return 'Enter the village.'
    if len(value) > 255:
        return 'Village must be 255 characters or fewer.'
    return ''


def jbl_visit_requirements(visit_status, visit_occurred=True):
    forward = visit_status in JBL_FORWARD_STATUSES
    return {'physical_visit': forward or visit_occurred, 'forward': forward,
            'location': forward, 'documents': forward, 'deposit': forward}


def jbl_repayment_terms(farmer, *, repayment_date=None, repayment_tenor=None):
    """Validate entered whole numbers while retaining readable historical terms."""
    from core.services.jawabu_validation import format_repayment_day, parse_repayment_day, parse_tenor_months
    if repayment_date is None:
        day = farmer.repayment_day or parse_repayment_day(farmer.repayment_date)
    else:
        raw_day = str(repayment_date or '').strip()
        day = int(raw_day) if len(raw_day) <= 2 and raw_day.isascii() and raw_day.isdecimal() else None
    if repayment_tenor is None:
        months = farmer.repayment_tenor_months or parse_tenor_months(farmer.repayment_tenor)
    else:
        raw_months = str(repayment_tenor or '').strip()
        months = int(raw_months) if len(raw_months) <= 3 and raw_months.isascii() and raw_months.isdecimal() else None
    if day is None or not 1 <= day <= 31:
        return {}, 'Enter the LAF repayment day as a whole number from 1 to 31 before forwarding.'
    if months is None or not 1 <= months <= 24:
        return {}, 'Enter the LAF repayment period as whole months from 1 to 24 before forwarding.'
    return {'repayment_date': format_repayment_day(day).lower(), 'repayment_day': day,
            'repayment_tenor': str(months), 'repayment_tenor_months': months}, ''


def _validate_jbl_visit_facts(farmer, *, visit_date, visit_status, visit_occurred,
                              county, sub_county, village, actor_user, request_id,
                              location_override_reason='', record_policy_event=False, repayment_date=None, repayment_tenor=None, next_visit_date=None):
    from core.services.jawabu_validation import parse_business_date
    if visit_status == JBL_SCHEDULING_STATUS:
        return None, None, 'Choose the outcome of the JBL visit before logging it.'
    if visit_status not in JBL_VISIT_OUTCOMES:
        return None, None, 'Choose a valid JBL outcome.'
    if visit_status == 'Rescheduled':
        try:
            planned_date = date.fromisoformat(str(next_visit_date or ''))
        except ValueError:
            return None, None, 'Enter a valid next visit date in dd/mm/yyyy format for a rescheduled visit.'
        if planned_date < timezone.localdate():
            return None, None, 'Next visit date cannot be earlier than today.'
    requirements = jbl_visit_requirements(visit_status, visit_occurred)
    if requirements['forward'] and not visit_occurred:
        return None, None, 'A physical visit is required before forwarding to credit.'
    normalized_date = None
    if requirements['physical_visit']:
        normalized_date = visit_date if isinstance(visit_date, date) else parse_business_date(visit_date)
        hbg_date = farmer.hbg_visit_date or parse_business_date(farmer.sign_date)
        if normalized_date is None:
            return None, None, 'A valid JBL visit date is required.'
        if hbg_date and normalized_date < hbg_date:
            return None, None, 'JBL visit date cannot be earlier than the HBG visit date.'
        if normalized_date > timezone.localdate():
            return None, None, 'JBL visit date cannot be later than today.'
    location = None
    if requirements['forward']:
        from hb_operations.deposits import visit_deposit_error
        if error := visit_deposit_error(farmer):
            return None, None, error
        if error := _jbl_visit_village_error(farmer, village):
            return None, None, error
        from core.services.location_catalog import LocationCatalogError, validate_location_selection
        try:
            location = validate_location_selection(
                branch_value=farmer.branch_ref or farmer.branch,
                county_value=farmer.county if county is None else county,
                sub_county_value=farmer.sub_county if sub_county is None else sub_county,
                source_workflow='jawabu_portal', source_model='JawabuFarmerMaster',
                source_record_id=farmer.pk, actor=actor_user, request_id=request_id,
                override_reason=location_override_reason, record_policy_event=record_policy_event,
            )
        except LocationCatalogError as exc:
            return None, None, str(exc)
    if requirements['forward']:
        _, error = jbl_repayment_terms(farmer, repayment_date=repayment_date, repayment_tenor=repayment_tenor)
        if error:
            return None, None, error
    return normalized_date, location, ''


def last_physical_jbl_visit(farmer, events=None):
    """Keep telephone outcomes from relabelling an earlier physical visit in reports."""
    if events is None:
        events = farmer.pipeline_events.filter(action__in=['jbl_visit_completed', 'jbl_outcome_recorded']).order_by('occurred_at', 'created_at')
    relevant = [event for event in events if event.action in {'jbl_visit_completed', 'jbl_outcome_recorded'}]
    if relevant:
        latest = relevant[-1]
        if latest.action == 'jbl_outcome_recorded':
            return (latest.metadata or {}).get('last_physical_visit') or {}
        return latest.new_values or {}
    return {'visit_date': farmer.jbl_visit_date.isoformat() if farmer.jbl_visit_date else None,
            'status': farmer.jbl_visit_status, 'officer': farmer.jbl_officer}


@transaction.atomic
def log_jbl_visit(
    farmer: JawabuFarmerMaster,
    *,
    visit_date: date,
    officer: str,
    visit_status: str,
    visit_occurred: bool = True,
    next_visit_date: date | str | None = None,
    repayment_date: str | None = None,
    repayment_tenor: str | None = None,
    payment_input=None,
    reason_code: str = '',
    comment: str = '',
    sender: str = '',
    latitude: float | None = None,
    longitude: float | None = None,
    location_unavailable_reason: str = '',
    require_visit_evidence: bool = False,
    county: str | None = None,
    sub_county: str | None = None,
    village: str | None = None,
    request_id: str = '',
    expected_revision: int | None = None,
    actor_user=None,
    location_override_reason: str = '',
) -> tuple[bool, str]:
    """
    Record that a JBL officer has visited the farmer (Stage 2 advance).

    Returns (success, error_message).
    """
    # A retry is safe even when a newer action has subsequently changed the
    # record; it must return the prior success rather than masquerade as a
    # stale update conflict.
    source_farmer = farmer
    locked = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
    replay = locked.pipeline_events.filter(request_id=request_id).first() if request_id else None
    if replay and replay.action not in {'jbl_visit_completed', 'jbl_outcome_recorded'}:
        return False, 'This submission key was already used for a different case action.'
    if replay:
        source_farmer.refresh_from_db()
        return True, ''
    validate_workflow_revision(locked, expected_revision)
    farmer = locked
    if not _is_actionable_at_stage(farmer, JawabuWorkflowState.JBL_VISIT, deferred_stage='jbl_visit'):
        return False, _wrong_stage_message(farmer, JawabuWorkflowState.JBL_VISIT)
    visit_date, location, error = _validate_jbl_visit_facts(
        farmer, visit_date=visit_date, visit_status=visit_status, visit_occurred=visit_occurred, next_visit_date=next_visit_date,
        county=county, sub_county=sub_county, village=village, actor_user=actor_user,
        request_id=request_id, location_override_reason=location_override_reason, record_policy_event=True,
        repayment_date=repayment_date, repayment_tenor=repayment_tenor,
    )
    if error:
        return False, error
    if location:
        branch_record, county_record, sub_county_record = location
    else:
        # Negative outcomes do not edit the customer's governed location.
        county = sub_county = village = None
        branch_record, county_record, sub_county_record = farmer.branch_ref, farmer.county_ref, farmer.sub_county_ref
    if not visit_occurred:
        latitude = longitude = None

    # A forward visit is only meaningful when the required evidence exists.
    # The upload endpoint is idempotent, so callers can safely upload first
    # and retry this transition without creating duplicate files.
    if require_visit_evidence and visit_status in JBL_FORWARD_STATUSES:
        from core.services.jawabu_approvals import JawabuApprovalError, require_visit_evidence
        try:
            require_visit_evidence(farmer)
        except JawabuApprovalError as exc:
            return False, str(exc)
        has_location = latitude is not None and longitude is not None
        if not has_location and not str(location_unavailable_reason or '').strip():
            return False, 'Capture the visit location or explain why location was unavailable before forwarding the case.'

    repayment_terms = {}
    repayment_before = {}
    if visit_status in JBL_FORWARD_STATUSES:
        repayment_terms, _ = jbl_repayment_terms(farmer, repayment_date=repayment_date, repayment_tenor=repayment_tenor)
        if payment_input is not None:
            from payments.pricing import visit_terms
            try:
                repayment_terms['payment_terms'] = visit_terms(payment_input, repayment_terms['repayment_tenor_months'], farmer.payment_terms)
            except ValueError as exc:
                return False, str(exc)
        repayment_before = {field: getattr(farmer, field) for field in repayment_terms}
        for field, value in repayment_terms.items():
            setattr(farmer, field, value)
    prior_state = current_workflow_state(farmer)
    visit_before = {'visit_date': farmer.jbl_visit_date.isoformat() if farmer.jbl_visit_date else None,
                    'status': farmer.jbl_visit_status, 'comment': farmer.jbl_visit_comment,
                    'next_visit_date': farmer.jbl_next_visit_date.isoformat() if farmer.jbl_next_visit_date else None, **repayment_before}
    physical_before = last_physical_jbl_visit(farmer)
    if visit_occurred:
        farmer.jbl_visit_date = visit_date
        from core.services.identifiers import normalize_person_name_case
        farmer.jbl_officer = normalize_person_name_case(officer or sender)
    farmer.jbl_next_visit_date = date.fromisoformat(str(next_visit_date)) if visit_status == 'Rescheduled' else None
    farmer.jbl_visit_status = visit_status
    farmer.jbl_visit_comment = str(comment or '').strip()

    if visit_status == 'Deferred / On Hold':
        _set_deferral(farmer, 'jbl_visit', sender or officer, request_id)
        next_state = JawabuWorkflowState.DEFERRED
    elif visit_status == 'Rejected by JBL':
        next_state = JawabuWorkflowState.REJECTED
    elif visit_status in {'Opted for Cash', 'Opted for Other Partner'}:
        next_state = JawabuWorkflowState.WITHDRAWN
    elif visit_status in JBL_FORWARD_STATUSES:
        next_state = JawabuWorkflowState.CREDIT
    else:
        next_state = JawabuWorkflowState.JBL_VISIT

    if visit_status != 'Deferred / On Hold' and farmer.deferred_stage == 'jbl_visit':
        _clear_deferral(farmer, sender or officer, request_id)
    from_state, revision_before, revision_after = _advance_state(
        farmer,
        next_state,
        before_state=prior_state,
    )

    update_fields = [
        'jbl_visit_date', 'jbl_officer', 'jbl_visit_status',
        'jbl_visit_comment', 'jbl_next_visit_date', 'updated_at',
        'deferred_at', 'deferred_stage', 'deferred_until',
        'workflow_state', 'workflow_state_entered_at', 'workflow_revision',
    ]

    update_fields.extend(repayment_terms)

    if county is not None:
        county_text = str(county or '').strip()
        farmer.county = (
            county_record.name
            if county_record and county_text.casefold() == county_record.code.casefold()
            else county_text
        )
        update_fields.append('county')
    if sub_county is not None:
        sub_county_text = str(sub_county or '').strip()
        farmer.sub_county = (
            sub_county_record.name
            if sub_county_record and sub_county_text.casefold() == sub_county_record.code.casefold()
            else sub_county_text
        )
        update_fields.append('sub_county')
        if county is None and county_record:
            farmer.county = county_record.name
            update_fields.append('county')
    farmer.branch_ref = branch_record
    farmer.county_ref = county_record
    farmer.sub_county_ref = sub_county_record
    update_fields.extend(['branch_ref', 'county_ref', 'sub_county_ref'])
    if village is not None:
        farmer.village = str(village or '').strip()
        update_fields.append('village')

    if latitude is not None and longitude is not None:
        from core.services.jawabu_validation import parse_coordinate
        latitude_value = parse_coordinate(latitude, latitude=True)
        longitude_value = parse_coordinate(longitude, latitude=False)
        if latitude_value is None or longitude_value is None:
            return False, 'Coordinates are outside valid latitude/longitude ranges.'
        farmer.latitude = latitude
        farmer.longitude = longitude
        farmer.latitude_value = latitude_value
        farmer.longitude_value = longitude_value
        farmer.gps_link = f"https://maps.google.com/?q={latitude},{longitude}"
        update_fields.extend(['latitude', 'longitude', 'latitude_value', 'longitude_value', 'gps_link'])

    farmer.save(update_fields=update_fields)
    if visit_status in JBL_FORWARD_STATUSES:
        from core.services.jawabu_approvals import invalidate_material_approvals
        invalidate_material_approvals(
            farmer=farmer,
            changed_fields={'jbl_visit_date', 'jbl_visit_status'},
            actor=actor_user,
            reason='JBL visit evidence or visit details were updated after approval.',
        )
    from core.services.jawabu_case360 import record_pipeline_event
    event = record_pipeline_event(
        farmer, action='jbl_visit_completed' if visit_occurred else 'jbl_outcome_recorded', stage_key='jbl_visit', actor=sender or officer,
        request_id=request_id,
        old_values=visit_before,
        new_values={
            'visit_date': visit_date.isoformat() if visit_occurred else None,
            'visit_occurred': visit_occurred,
            'next_visit_date': farmer.jbl_next_visit_date.isoformat() if farmer.jbl_next_visit_date else None,
            'officer': farmer.jbl_officer if visit_occurred else '',
            'status': visit_status,
            'reason_code': reason_code,
            **repayment_terms,
            'comment': str(comment or '').strip(),
        },
        metadata={'last_physical_visit': physical_before} if not visit_occurred else {},
        actor_user=actor_user,
        transition_code='jawabu.jbl_visit.record',
        from_state=from_state,
        to_state=next_state,
        revision_before=revision_before,
        revision_after=revision_after,
    )
    record_case_comment(
        farmer=farmer,
        stage_key='jbl_visit',
        comment=comment,
        actor=sender or officer,
        actor_user=actor_user,
        request_id=request_id,
        pipeline_event=event,
        occurred_at=event.occurred_at,
    )
    logger.info(
        'JBL visit logged for farmer %s by %s: %s (coordinates: %s, %s)',
        farmer.id, sender or officer, visit_status, latitude, longitude,
    )
    # External register publication is reserved with this committed workflow
    # change and attempted separately by the Mini App.
    from core.services.portal_publication import reserve_farmer_publication
    reserve_farmer_publication(
        farmer, request_id=request_id, requested_by=actor_user,
        requested_by_label=sender or officer,
    )
    source_farmer.refresh_from_db()
    return True, ''


@transaction.atomic
def preflight_jbl_visit_completion(
    farmer: JawabuFarmerMaster,
    *,
    visit_date: date,
    visit_status: str,
    visit_occurred: bool = True,
    next_visit_date: date | str | None = None,
    repayment_date: str | None = None,
    repayment_tenor: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    location_unavailable_reason: str = '',
    expected_revision: int | None = None,
    request_id: str = '',
    county: str | None = None,
    sub_county: str | None = None,
    village: str | None = None,
    actor_user=None,
    location_override_reason: str = '',
) -> tuple[bool, str, bool]:
    """Validate a visit-completion payload before Drive receives any evidence.

    Drive objects cannot participate in a database transaction.  This narrow
    preflight therefore rejects invalid/stale submissions before external work,
    while ``log_jbl_visit`` repeats the checks after upload to close races.
    """
    from core.services.jawabu_validation import parse_business_date, parse_coordinate

    locked = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
    replay = locked.pipeline_events.filter(request_id=request_id).first() if request_id else None
    if replay and replay.action not in {'jbl_visit_completed', 'jbl_outcome_recorded'}:
        return False, 'This submission key was already used for a different case action.', False
    if replay:
        return True, '', True
    validate_workflow_revision(locked, expected_revision)
    if not _is_actionable_at_stage(locked, JawabuWorkflowState.JBL_VISIT, deferred_stage='jbl_visit'):
        return False, _wrong_stage_message(locked, JawabuWorkflowState.JBL_VISIT), False
    _, _, error = _validate_jbl_visit_facts(
        locked, visit_date=visit_date, visit_status=visit_status, visit_occurred=visit_occurred, next_visit_date=next_visit_date,
        county=county, sub_county=sub_county, village=village, actor_user=actor_user,
        request_id=request_id, location_override_reason=location_override_reason,
        repayment_date=repayment_date, repayment_tenor=repayment_tenor,
    )
    if error:
        return False, error, False
    if visit_status in JBL_FORWARD_STATUSES:
        has_location = latitude is not None and longitude is not None
        if not has_location and not str(location_unavailable_reason or '').strip():
            return False, 'Capture the visit location or explain why location was unavailable before forwarding the case.', False
        if has_location and (
            parse_coordinate(latitude, latitude=True) is None
            or parse_coordinate(longitude, latitude=False) is None
        ):
            return False, 'Coordinates are outside valid latitude/longitude ranges.', False
    return True, '', False


def complete_jbl_visit(
    farmer: JawabuFarmerMaster,
    *,
    categorized_files: dict[str, list],
    visit_date: date,
    officer: str,
    visit_status: str,
    visit_occurred: bool = True,
    next_visit_date: date | str | None = None,
    repayment_date: str | None = None,
    repayment_tenor: str | None = None,
    payment_input=None,
    reason_code: str = '',
    comment: str = '',
    sender: str = '',
    latitude: float | None = None,
    longitude: float | None = None,
    location_unavailable_reason: str = '',
    county: str | None = None,
    sub_county: str | None = None,
    village: str | None = None,
    request_id: str = '',
    expected_revision: int | None = None,
    actor_user=None,
    location_override_reason: str = '',
) -> tuple[bool, str, dict[str, Any]]:
    """Safely complete a JBL visit from one validated multipart submission.

    The request is retry-safe by the normal pipeline event request key.  If a
    Drive upload succeeds but the final transition cannot be written, the
    response explicitly says that evidence is retained and the visit was not
    logged; a retry reuses stored content hashes instead of duplicating files.
    """
    categories = {
        str(category or '').strip().upper(): list(files or [])
        for category, files in (categorized_files or {}).items()
        if files
    }
    farmer.refresh_from_db()
    replay = farmer.pipeline_events.filter(request_id=request_id).first() if request_id else None
    if replay and replay.action not in {'jbl_visit_completed', 'jbl_outcome_recorded'}:
        return False, 'This submission key belongs to another case action.', {'code': 'idempotency_conflict'}
    if replay and (replay.new_values or {}).get('status') not in JBL_FORWARD_STATUSES:
        visit_status = replay.new_values.get('status', '')
        visit_occurred = replay.action == 'jbl_visit_completed'
        if categories:
            validate_workflow_revision(farmer, expected_revision)
    if visit_status not in JBL_FORWARD_STATUSES:
        if reason_code and not replay:
            from core.services.jawabu_approvals import validate_pipeline_reason, JawabuApprovalError
            try:
                reason_code = validate_pipeline_reason(decision=visit_status, reason_code=reason_code, comment=comment)
            except JawabuApprovalError as exc:
                return False, ' '.join(exc.messages), {'evidence_saved': False}
        ok, error = log_jbl_visit(
            farmer, visit_date=visit_date, visit_status=visit_status, visit_occurred=visit_occurred, next_visit_date=next_visit_date,
            officer=officer, sender=sender, reason_code=reason_code, comment=comment,
            request_id=request_id, expected_revision=expected_revision, actor_user=actor_user,
        )
        if not ok:
            return False, error, {'visit_logged': False}
        # Replaying this same outcome may finish evidence, never a second transition.
        result = {'stored_count': 0, 'errors': [], 'successful_categories': []}
        from core.services.jbl_visit_documents import prepare_visit_documents, VisitDocumentError
        valid, error, _ = validate_jbl_visit_upload_batch(categories)
        if not valid:
            result['errors'].append({'error': error})
        else:
            from core.services.jbl_visit_documents import DOCUMENT_SLOTS
            for category in JBL_MEDIA_CATEGORIES:
                keys = [category, *[slot.upper() for slot in DOCUMENT_SLOTS.get(category, ())]]
                selected = {key: categories[key] for key in keys if categories.get(key)}
                if not selected:
                    continue
                try:
                    prepared = prepare_visit_documents(selected)
                    upload_ok, upload_error, uploaded = append_jbl_media_uploads(
                        farmer, categorized_files=prepared, sender=sender, actor_user=actor_user,
                        expected_revision=farmer.workflow_revision, request_id=request_id,
                    )
                    result['stored_count'] += int((uploaded or {}).get('stored_count', 0))
                    if not upload_ok or (uploaded or {}).get('errors'):
                        result['errors'].append({'category': category, 'error': upload_error or 'Evidence upload incomplete.'})
                    else:
                        result['successful_categories'].append(category)
                except VisitDocumentError as exc:
                    result['errors'].append({'category': category, 'error': str(exc)})
                except Exception:
                    logger.exception('Optional JBL evidence failed after outcome saved farmer=%s category=%s', farmer.pk, category)
                    result['errors'].append({'category': category, 'error': 'Evidence could not be saved. Retry the evidence upload.'})
        return True, '', {**result, 'outcome_saved': True, 'visit_logged': visit_occurred,
                          'evidence_pending': bool(result['errors']), 'evidence_saved': not result['errors']}
    valid_batch, batch_error, batch_code = validate_jbl_visit_upload_batch(categories)
    if not valid_batch:
        return False, batch_error, {'evidence_saved': False, 'code': batch_code}
    # A forward replay never needs another upload or workflow transition.
    from hb_operations.deposits import visit_deposit_error
    if replay:
        return True, '', {'already_completed': True, 'evidence_saved': True, 'visit_logged': True, 'stored_count': 0}
    if deposit_error := visit_deposit_error(farmer):
        return False, deposit_error, {'evidence_saved': False, 'code': 'deposit_required'}
    from core.services.jbl_visit_documents import prepare_visit_documents, VisitDocumentError, DOCUMENT_SLOTS
    capture_categories = {slot.upper() for slots in DOCUMENT_SLOTS.values() for slot in slots}
    if set(categories) - set(JBL_MEDIA_CATEGORIES) - capture_categories:
        return False, 'Choose a valid visit media category.', {'evidence_saved': False}
    try:
        categories = prepare_visit_documents(categories)
    except VisitDocumentError as exc:
        return False, str(exc), {'evidence_saved': False, 'code': 'invalid_visit_document',
                                 'field_errors': {exc.field: str(exc)}}
    valid_batch, batch_error, batch_code = validate_jbl_visit_upload_batch(categories)
    if not valid_batch:
        return False, batch_error, {'evidence_saved': False, 'code': batch_code}
    ok, error, already_completed = preflight_jbl_visit_completion(
        farmer, visit_date=visit_date, visit_status=visit_status, visit_occurred=visit_occurred, next_visit_date=next_visit_date,
        repayment_date=repayment_date, repayment_tenor=repayment_tenor,
        latitude=latitude, longitude=longitude,
        location_unavailable_reason=location_unavailable_reason,
        expected_revision=expected_revision, request_id=request_id,
        county=county, sub_county=sub_county, village=village, actor_user=actor_user,
        location_override_reason=location_override_reason,
    )
    if not ok:
        return False, error, {'evidence_saved': False}
    if already_completed:
        farmer.refresh_from_db()
        return True, '', {'already_completed': True, 'evidence_saved': True, 'stored_count': 0}
    if payment_input is not None and visit_status in JBL_FORWARD_STATUSES:
        from payments.pricing import visit_terms
        try:
            visit_terms(payment_input, repayment_tenor, farmer.payment_terms)
        except ValueError as exc:
            return False, str(exc), {'evidence_saved': False, 'field_errors': {'monthly_instalment': str(exc)}}
    if reason_code:
        from core.services.jawabu_approvals import validate_pipeline_reason, JawabuApprovalError
        try:
            reason_code = validate_pipeline_reason(decision=visit_status, reason_code=reason_code, comment=comment)
        except JawabuApprovalError as exc:
            return False, ' '.join(exc.messages), {'evidence_saved': False}
    for category, files in categories.items():
        if category not in JBL_MEDIA_CATEGORIES:
            return False, 'Choose a valid visit media category.', {'evidence_saved': False}
        validation_error = _validate_jbl_media_files(files, category)
        if validation_error:
            return False, validation_error, {'evidence_saved': False}

    # A forward visit needs both pieces of evidence.  Check the request and
    # the case's already-linked evidence before touching Drive: an Android
    # file picker can retain a visual filename while omitting that file from
    # the multipart request after an activity switch.
    if visit_status in JBL_FORWARD_STATUSES:
        from core.services.jawabu_approvals import visit_evidence_status

        existing_evidence = visit_evidence_status(farmer)
        missing_categories = [
            category for category in JBL_FORWARD_EVIDENCE_CATEGORIES
            if not categories.get(category) and not existing_evidence.get(category)
        ]
        if missing_categories:
            missing_labels = ', '.join(JBL_MEDIA_CATEGORIES[category] for category in missing_categories)
            return False, (
                'Select the required visit evidence in this submission before forwarding: '
                f'{missing_labels}. Nothing has been uploaded.'
            ), {
                'evidence_saved': False,
                'visit_logged': False,
                'missing_evidence': missing_categories,
            }

    if categories:
        uploaded_ok, upload_error, upload_result = append_jbl_media_uploads(
            farmer,
            categorized_files=categories,
            sender=sender,
            actor_user=actor_user,
            captured_at=timezone.now(),
            capture_latitude=latitude,
            capture_longitude=longitude,
            location_unavailable_reason=location_unavailable_reason,
            expected_revision=expected_revision,
            request_id=request_id,
        )
        upload_result = upload_result or {}
        if not uploaded_ok or upload_result.get('errors'):
            return False, upload_error or 'Visit evidence upload is incomplete. The visit was not logged.', {
                **upload_result,
                'evidence_saved': bool(upload_result.get('stored_count')),
                'visit_logged': False,
            }
    else:
        upload_result = {'stored_count': 0, 'skipped_count': 0, 'warnings': [], 'errors': []}

    try:
        transition_ok, transition_error = log_jbl_visit(
            farmer, payment_input=payment_input,
            visit_date=visit_date,
            officer=officer,
            visit_status=visit_status,
            visit_occurred=visit_occurred, next_visit_date=next_visit_date,
            repayment_date=repayment_date, repayment_tenor=repayment_tenor,
            reason_code=reason_code,
            comment=comment,
            sender=sender,
            latitude=latitude,
            longitude=longitude,
            location_unavailable_reason=location_unavailable_reason,
            require_visit_evidence=True,
            county=county,
            sub_county=sub_county,
            village=village,
            request_id=request_id,
            # Each evidence category is a deliberate case mutation.  Continue
            # from the revision produced by this same compound request, while
            # still rejecting a different user's intervening write.
            expected_revision=upload_result.get('workflow_revision', expected_revision),
            actor_user=actor_user,
            location_override_reason=location_override_reason,
        )
    except ValueError as exc:
        transition_ok, transition_error = False, str(exc)
    if not transition_ok:
        return False, transition_error or 'Visit could not be logged.', {
            **upload_result,
            'evidence_saved': bool(upload_result.get('stored_count')),
            'visit_logged': False,
        }
    farmer.refresh_from_db()
    return True, '', {
        **upload_result,
        'evidence_saved': True,
        'visit_logged': True,
        'already_completed': False,
    }


def _validate_farmer_product_configuration(
    farmer: JawabuFarmerMaster,
    *,
    stage: str,
    requirement_evidence=None,
    custom_values=None,
) -> str:
    """Merge product-specific inputs and return a staff-safe transition error."""
    if requirement_evidence is not None:
        if not isinstance(requirement_evidence, dict):
            return 'Product requirement evidence must be an object.'
        farmer.product_requirement_evidence = {
            **(farmer.product_requirement_evidence or {}), **requirement_evidence,
        }
    if custom_values is not None:
        if not isinstance(custom_values, dict):
            return 'Product custom values must be an object.'
        farmer.product_custom_values = {
            **(farmer.product_custom_values or {}), **custom_values,
        }
    # SysUp supplies the system's payment-product label independently of the
    # optional Portal product catalogue. An unmapped label must not prevent a
    # previously reviewed case from recording its credit/final decision.
    from core.services.product_catalog import (
        missing_product_requirements, product_is_available, validate_custom_values,
    )
    if farmer.product_id:
        from core.models import OperationalLocation
        from core.services.workflow_catalog import workflow_product_codes
        if farmer.product.code not in set(workflow_product_codes('jawabu_portal')):
            return 'This product is not enabled for Jawabu Portal.'
        branch_record = OperationalLocation.objects.filter(
            location_type='branch', name__iexact=farmer.branch, active=True,
        ).first()
        if not product_is_available(
            farmer.product, branch=branch_record,
            workflow='jawabu_portal', channel='portal',
        ):
            return 'This product is not available for the case branch in Jawabu Portal.'
    custom_errors = validate_custom_values(
        farmer.product_version, farmer.product_custom_values, workflow='jawabu_portal',
    )
    if custom_errors:
        return next(iter(custom_errors.values()))
    missing = missing_product_requirements(
        farmer.product_version, workflow='jawabu_portal', stage=stage,
        evidence=farmer.product_requirement_evidence,
    )
    if missing:
        return 'Complete required product evidence: ' + ', '.join(item['label'] for item in missing)
    return ''


@transaction.atomic
def set_credit_decision(
    farmer: JawabuFarmerMaster,
    *,
    decision: str,
    imab_created: str = '',
    customer_no: str = '',
    reason_code: str = '',
    decision_comment: str = '',
    sender: str = '',
    request_id: str = '',
    expected_revision: int | None = None,
    actor_user=None,
    access: dict | None = None,
    product_requirement_evidence=None,
    product_custom_values=None,
) -> tuple[bool, str]:
    """
    Record the credit analyst's decision (Stage 3 advance).

    Returns (success, error_message).
    """
    from core.services.jawabu_case360 import event_request_already_processed
    source_farmer = farmer
    farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
    if event_request_already_processed(farmer, request_id):
        source_farmer.refresh_from_db()
        return True, ''
    validate_workflow_revision(farmer, expected_revision)
    from core.services.jawabu_approvals import approval_state
    credit_recheck = (
        current_workflow_state(farmer) in {JawabuWorkflowState.FINAL_REVIEW, JawabuWorkflowState.ORDER}
        and not farmer.order_number
        and approval_state(farmer, 'credit') in {'invalidated', 'expired'}
    )
    credit_before = {'decision': farmer.credit_decision, 'imab_created': farmer.imab_created,
                     'customer_no': farmer.customer_no}
    if not credit_recheck and not _is_actionable_at_stage(farmer, JawabuWorkflowState.CREDIT, deferred_stage='credit'):
        return False, _wrong_stage_message(farmer, JawabuWorkflowState.CREDIT)
    if farmer.jbl_visit_date and farmer.jbl_visit_date > timezone.localdate():
        return False, 'Credit decision cannot precede the recorded JBL visit date. Correct that date first.'
    if is_reappraisal_required(farmer):
        return False, 'This deferral has expired. Fresh preappraisal and visit records are required.'
    prior_state = current_workflow_state(farmer)
    valid_decisions = {choice[0] for choice in JawabuFarmerMaster.CREDIT_DECISION_CHOICES}
    if decision not in valid_decisions:
        return False, f"Invalid credit decision: '{decision}'. Must be one of: {', '.join(sorted(valid_decisions))}"
    if decision == 'Pending':
        return False, 'Pending is the initial credit state and cannot be selected as an analyst decision.'
    if decision == CREDIT_APPROVED:
        from portal_lafs.services import require_stage, LafError
        try:
            require_stage(farmer, 'credit')
        except LafError as exc:
            return False, str(exc)
        product_error = _validate_farmer_product_configuration(
            farmer, stage='credit_decision',
            requirement_evidence=product_requirement_evidence,
            custom_values=product_custom_values,
        )
        if product_error:
            return False, product_error

    imab_created = str(imab_created or '').strip()
    customer_no = str(customer_no or '').strip()
    if customer_no and not customer_no.isdigit():
        return False, 'CUSTOMER NO must contain digits only.'
    if decision == CREDIT_APPROVED:
        if imab_created != 'Yes':
            return False, 'Customer must be created in IMAB before the case can reach Head of Rural review.'
        if not customer_no:
            return False, 'CUSTOMER NO is required once the customer is created in IMAB.'
    else:
        # A negative decision does not create/edit the system identity. Hidden
        # approval-only controls must never erase an existing IMAB link.
        imab_created, customer_no = farmer.imab_created, farmer.customer_no

    if decision == CREDIT_APPROVED:
        from core.services.jawabu_identity import JawabuIdentityConflict, set_customer_number
        try:
            set_customer_number(farmer, customer_no)
        except JawabuIdentityConflict as exc:
            return False, str(exc)

    farmer.credit_decision = decision
    farmer.imab_created = imab_created
    farmer.customer_no = customer_no
    farmer.credit_decided_by = str(sender or '').strip()
    farmer.credit_decided_at = timezone.now()
    if decision == 'Deferred / On Hold':
        _set_deferral(farmer, 'credit', sender, request_id)
        next_state = JawabuWorkflowState.DEFERRED
    elif farmer.deferred_stage == 'credit':
        _clear_deferral(farmer, sender, request_id)
        if decision in {'Approved', 'Exemption Approved'}:
            next_state = JawabuWorkflowState.FINAL_REVIEW
        else:
            next_state = JawabuWorkflowState.REJECTED
    elif decision in {'Approved', 'Exemption Approved'}:
        next_state = JawabuWorkflowState.FINAL_REVIEW
    else:
        next_state = JawabuWorkflowState.REJECTED
    from_state, revision_before, revision_after = _advance_state(
        farmer,
        next_state,
        before_state=prior_state,
    )
    farmer.save(update_fields=[
        'credit_decision', 'imab_created', 'customer_no',
        'credit_decided_by', 'credit_decided_at', 'updated_at',
        'deferred_at', 'deferred_stage', 'deferred_until',
        'workflow_state', 'workflow_state_entered_at', 'workflow_revision',
        'product_requirement_evidence', 'product_custom_values',
    ])
    from core.services.jawabu_approvals import JawabuApprovalError, record_approval
    if credit_recheck:
        from core.models import JawabuApprovalRecord

        # An earlier Head of Rural decision cannot authorize a newly reviewed
        # credit decision, even when its own approval had not yet expired.
        JawabuApprovalRecord.objects.filter(
            farmer=farmer, gate=JawabuApprovalRecord.GATE_FINAL_REVIEW,
            payment_document__isnull=True,
            status__in=[JawabuApprovalRecord.STATUS_ACTIVE, JawabuApprovalRecord.STATUS_CONDITIONS_PENDING],
        ).update(
            status=JawabuApprovalRecord.STATUS_INVALIDATED,
            invalidated_at=timezone.now(), invalidated_by=actor_user,
            invalidation_reason='Credit analysis was reviewed again; Head of Rural must review this case again.',
        )
    try:
        record_approval(
            farmer=farmer,
            gate='credit',
            decision=decision,
            reason_code=reason_code,
            comment=decision_comment,
            actor=actor_user,
            actor_label=sender,
            access=access,
        )
    except JawabuApprovalError as exc:
        transaction.set_rollback(True)
        return False, str(exc)
    from core.services.jawabu_case360 import record_pipeline_event
    record_pipeline_event(
        farmer, action='credit_decision_recorded', stage_key='credit', actor=sender,
        request_id=request_id,
        old_values=credit_before,
        new_values={
            'decision': decision,
            'imab_created': imab_created,
            'customer_no': customer_no,
            'reason_code': reason_code,
            'comment': str(decision_comment or '').strip(),
        },
        actor_user=actor_user,
        transition_code='jawabu.credit.record_decision',
        from_state=from_state,
        to_state=next_state,
        revision_before=revision_before,
        revision_after=revision_after,
    )
    logger.info(
        'Credit decision %s set for farmer %s by %s',
        decision, farmer.id, sender,
    )
    from core.services.portal_publication import reserve_farmer_publication
    reserve_farmer_publication(
        farmer, request_id=request_id, requested_by=actor_user,
        requested_by_label=sender,
    )

    source_farmer.refresh_from_db()
    return True, ''



@transaction.atomic
def set_final_decision(
    farmer: JawabuFarmerMaster,
    *,
    final_decision: str,
    decision_comment: str = '',
    reason_code: str = '',
    repayment_date: str | None = None,
    repayment_tenor: str | None = None,
    sender: str = '',
    request_id: str = '',
    expected_revision: int | None = None,
    actor_user=None,
    access: dict | None = None,
    product_requirement_evidence=None,
    product_custom_values=None,
) -> tuple[bool, str]:
    """
    Record Head of Rural final decision. Approved records enter the order queue.

    Returns (success, error_message).
    """
    from core.services.jawabu_case360 import event_request_already_processed
    source_farmer = farmer
    farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
    if event_request_already_processed(farmer, request_id):
        source_farmer.refresh_from_db()
        return True, ''
    validate_workflow_revision(farmer, expected_revision)
    from core.services.jawabu_approvals import approval_state
    final_recheck = (
        current_workflow_state(farmer) == JawabuWorkflowState.ORDER
        and not farmer.order_number
        and approval_state(farmer, 'final_review') in {'invalidated', 'expired'}
    )
    if not final_recheck and not _is_actionable_at_stage(farmer, JawabuWorkflowState.FINAL_REVIEW, deferred_stage='final'):
        return False, _wrong_stage_message(farmer, JawabuWorkflowState.FINAL_REVIEW)
    if farmer.credit_decided_at and farmer.credit_decided_at > timezone.now():
        return False, 'Final decision cannot precede the recorded credit decision. Correct that date first.'
    if is_reappraisal_required(farmer):
        return False, 'This deferral has expired. Fresh preappraisal and visit records are required.'
    prior_state = current_workflow_state(farmer)
    valid_decisions = {choice[0] for choice in JawabuFarmerMaster.FINAL_DECISION_CHOICES}
    if final_decision not in valid_decisions:
        return False, f"Invalid final decision: '{final_decision}'. Must be one of: {', '.join(sorted(valid_decisions))}"
    if final_decision == 'Under Review':
        return False, 'Under Review is the initial state and cannot be selected as a final decision.'
    if final_decision == FINAL_DECISION_APPROVED:
        from portal_lafs.services import require_stage, LafError
        try:
            require_stage(farmer, 'final')
        except LafError as exc:
            return False, str(exc)
    product_error = _validate_farmer_product_configuration(
        farmer, stage='final_decision',
        requirement_evidence=product_requirement_evidence,
        custom_values=product_custom_values,
    )
    if product_error:
        return False, product_error

    if not farmer.jbl_visit_date:
        return False, 'Cannot set final decision before the JBL/BRO visit is logged.'
    if not farmer.credit_decision:
        return False, 'Cannot set final decision before Credit Analysis is completed.'
    if not farmer.imab_created or not farmer.customer_no:
        return False, 'Cannot set final decision before IS CUSTOMER CREATED ON IMAB and CUSTOMER NO are completed in the credit stage.'
    from core.services.jawabu_approvals import JawabuApprovalError, require_effective_approval
    try:
        require_effective_approval(farmer, 'credit')
    except JawabuApprovalError as exc:
        return False, str(exc)

    from core.services.jawabu_validation import format_repayment_day, parse_repayment_day, parse_tenor_months
    repayment_day = parse_repayment_day(repayment_date) if repayment_date is not None else farmer.repayment_day
    tenor_months = parse_tenor_months(repayment_tenor) if repayment_tenor is not None else farmer.repayment_tenor_months
    if repayment_date and repayment_day is None:
        return False, 'Repayment day must be between 1 and 31.'
    if repayment_tenor and tenor_months is None:
        return False, 'Repayment tenor must be 1 to 120 months.'

    repayment_before = {}
    if repayment_date is not None:
        repayment_before.update(repayment_date=farmer.repayment_date, repayment_day=farmer.repayment_day)
    if repayment_tenor is not None:
        repayment_before.update(repayment_tenor=farmer.repayment_tenor, repayment_tenor_months=farmer.repayment_tenor_months)
    old_decision = farmer.final_decision
    old_comment = farmer.final_decision_comment
    farmer.final_decision = final_decision
    farmer.final_decision_comment = str(decision_comment or '').strip()
    farmer.final_decided_by = str(sender or '').strip()
    farmer.final_decided_at = timezone.now()
    if final_decision == 'Deferred / On Hold':
        _set_deferral(farmer, 'final', sender, request_id)
        next_state = JawabuWorkflowState.DEFERRED
    elif farmer.deferred_stage == 'final':
        _clear_deferral(farmer, sender, request_id)
        next_state = JawabuWorkflowState.ORDER if final_decision == FINAL_DECISION_APPROVED else (JawabuWorkflowState.REJECTED if final_decision == 'Rejected' else JawabuWorkflowState.FINAL_REVIEW)
    elif final_decision == FINAL_DECISION_APPROVED:
        next_state = JawabuWorkflowState.ORDER
    elif final_decision == 'Rejected':
        next_state = JawabuWorkflowState.REJECTED
    else:
        next_state = JawabuWorkflowState.FINAL_REVIEW
    from_state, revision_before, revision_after = _advance_state(
        farmer,
        next_state,
        before_state=prior_state,
    )

    update_fields = [
        'final_decision', 'final_decision_comment', 'final_decided_by',
        'final_decided_at', 'updated_at',
        'deferred_at', 'deferred_stage', 'deferred_until',
        'workflow_state', 'workflow_state_entered_at', 'workflow_revision',
        'product_requirement_evidence', 'product_custom_values',
    ]
    if repayment_date is not None:
        farmer.repayment_date = format_repayment_day(repayment_day).lower()
        farmer.repayment_day = repayment_day
        update_fields.extend(['repayment_date', 'repayment_day'])
    if repayment_tenor is not None:
        farmer.repayment_tenor = str(repayment_tenor or '').strip()
        farmer.repayment_tenor_months = tenor_months
        update_fields.extend(['repayment_tenor', 'repayment_tenor_months'])

    farmer.save(update_fields=update_fields)
    from core.services.jawabu_approvals import record_approval
    try:
        record_approval(
            farmer=farmer,
            gate='final_review',
            decision=final_decision,
            reason_code=reason_code,
            comment=decision_comment,
            actor=actor_user,
            actor_label=sender,
            access=access,
        )
    except JawabuApprovalError as exc:
        transaction.set_rollback(True)
        return False, str(exc)
    from core.services.jawabu_case360 import record_pipeline_event
    event = record_pipeline_event(
        farmer, action='final_decision_recorded', stage_key='final_review', actor=sender,
        request_id=request_id,
        old_values={'decision': old_decision, 'comment': old_comment, **repayment_before},
        new_values={
            'decision': final_decision,
            **{field: getattr(farmer, field) for field in repayment_before},
            'reason_code': reason_code,
            'comment': str(decision_comment or '').strip(),
        },
        actor_user=actor_user,
        transition_code='jawabu.final_review.record_decision',
        from_state=from_state,
        to_state=next_state,
        revision_before=revision_before,
        revision_after=revision_after,
    )
    record_case_comment(
        farmer=farmer,
        stage_key='final_review',
        comment=decision_comment,
        actor=sender,
        actor_user=actor_user,
        request_id=request_id,
        pipeline_event=event,
        occurred_at=event.occurred_at,
    )
    logger.info(
        'Final decision %s set for farmer %s by %s',
        final_decision, farmer.id, sender,
    )
    from core.services.portal_publication import reserve_farmer_publication
    reserve_farmer_publication(
        farmer, request_id=request_id, requested_by=actor_user,
        requested_by_label=sender,
    )

    if final_decision == FINAL_DECISION_APPROVED and old_decision != FINAL_DECISION_APPROVED:
        _notify_final_approved(farmer)

    source_farmer.refresh_from_db()
    return True, ''



@transaction.atomic
def return_for_rework(
    farmer: JawabuFarmerMaster,
    *,
    target_state: str,
    reason: str,
    sender: str = '',
    request_id: str = '',
    expected_revision: int | None = None,
    actor_user=None,
) -> tuple[bool, str]:
    """Return a live case to an earlier accountable team with an audit reason.

    Rework is intentionally narrow. It cannot silently reopen an ordered case
    or bypass the decision records that establish the downstream workflow.
    """
    from core.services.jawabu_case360 import event_request_already_processed, record_pipeline_event

    source_farmer = farmer
    farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
    if event_request_already_processed(farmer, request_id):
        source_farmer.refresh_from_db()
        return True, ''
    validate_workflow_revision(farmer, expected_revision)
    reason = str(reason or '').strip()
    if not reason:
        return False, 'Explain why this case is being returned for rework.'
    if farmer.order_number:
        return False, 'An ordered case cannot be returned for rework. Use the controlled correction process instead.'

    from_state = current_workflow_state(farmer)
    target_state = str(target_state or '').strip()
    update_fields = ['workflow_state', 'workflow_state_entered_at', 'workflow_revision', 'updated_at']
    old_values: dict[str, str] = {}
    new_values: dict[str, str] = {}
    if from_state == JawabuWorkflowState.CREDIT and target_state == JawabuWorkflowState.JBL_VISIT:
        old_values = {'credit_decision': farmer.credit_decision}
        farmer.credit_decision = 'Pending'
        farmer.credit_decided_by = ''
        farmer.credit_decided_at = None
        farmer.final_decision = ''
        farmer.final_decision_comment = ''
        farmer.final_decided_by = ''
        farmer.final_decided_at = None
        update_fields.extend([
            'credit_decision', 'credit_decided_by', 'credit_decided_at',
            'final_decision', 'final_decision_comment', 'final_decided_by', 'final_decided_at',
        ])
        transition_code = 'jawabu.credit.return_to_jbl_visit'
        stage_key = 'credit'
    elif from_state == JawabuWorkflowState.FINAL_REVIEW and target_state == JawabuWorkflowState.CREDIT:
        old_values = {'final_decision': farmer.final_decision}
        farmer.final_decision = ''
        farmer.final_decision_comment = ''
        farmer.final_decided_by = ''
        farmer.final_decided_at = None
        update_fields.extend(['final_decision', 'final_decision_comment', 'final_decided_by', 'final_decided_at'])
        transition_code = 'jawabu.final_review.return_to_credit'
        stage_key = 'final_review'
    else:
        return False, 'This return route is not permitted from the case’s current workflow state.'

    # An explicit rework request takes ownership away from a paused decision;
    # any future deferral must be recorded by the receiving stage again.
    if farmer.deferred_stage:
        _clear_deferral(farmer, sender, request_id)
        update_fields.extend(['deferred_at', 'deferred_stage', 'deferred_until'])
    prior_state, revision_before, revision_after = _advance_state(
        farmer,
        target_state,
        before_state=from_state,
    )
    new_values = {'returned_to': target_state}
    farmer.save(update_fields=list(dict.fromkeys(update_fields)))
    event = record_pipeline_event(
        farmer,
        action='returned_for_rework',
        stage_key=stage_key,
        actor=sender,
        request_id=request_id,
        old_values=old_values,
        new_values=new_values,
        actor_user=actor_user,
        transition_code=transition_code,
        from_state=prior_state,
        to_state=target_state,
        reason=reason,
        revision_before=revision_before,
        revision_after=revision_after,
    )
    record_case_comment(
        farmer=farmer,
        stage_key=stage_key,
        comment=reason,
        actor=sender,
        actor_user=actor_user,
        request_id=request_id,
        pipeline_event=event,
        occurred_at=event.occurred_at,
    )
    from core.services.portal_publication import reserve_farmer_publication
    reserve_farmer_publication(
        farmer, request_id=request_id, requested_by=actor_user,
        requested_by_label=sender,
    )
    source_farmer.refresh_from_db()
    return True, ''



def _validate_jbl_media_files(uploaded_files: list, media_category: str) -> str:
    """Apply the narrow Portal evidence taxonomy before Drive is called."""
    allowed_photo = {'.jpg', '.jpeg', '.png', '.webp'}
    if media_category in {'CLIENT_ID', 'LAF'} and len(uploaded_files) != 1:
        return f'{JBL_MEDIA_CATEGORIES[media_category]} must be one complete PDF.'
    allowed = {'.pdf'} if media_category in {'CLIENT_ID', 'LAF'} else allowed_photo
    minimum_bytes = 4 * 1024
    maximum_bytes = max(1, int(getattr(settings, 'MEDIA_MAX_FILE_SIZE_MB', 20) or 20)) * 1024 * 1024
    for file_obj in uploaded_files or []:
        filename = str(getattr(file_obj, 'name', '') or '').strip()
        chunks = filename.lower().rsplit('.', 1)
        extension = f'.{chunks[-1]}' if len(chunks) == 2 else ''
        if extension not in allowed:
            label = 'a PDF' if media_category in {'CLIENT_ID', 'LAF'} else 'an image'
            return f'{JBL_MEDIA_CATEGORIES[media_category]} must be {label}.'
        size = getattr(file_obj, 'size', None)
        if size is not None and int(size) < minimum_bytes:
            return f'{filename or JBL_MEDIA_CATEGORIES[media_category]} is too small to be reliable visit evidence.'
        if size is not None and int(size) > maximum_bytes:
            maximum_mb = maximum_bytes // (1024 * 1024)
            return f'{filename or JBL_MEDIA_CATEGORIES[media_category]} is larger than the {maximum_mb} MB evidence limit.'
        if media_category in {'CLIENT_ID', 'LAF'}:
            from pypdf import PdfReader
            try:
                file_obj.seek(0)
                reader = PdfReader(file_obj)
                if reader.is_encrypted or not 1 <= len(reader.pages) <= 2:
                    return f'{JBL_MEDIA_CATEGORIES[media_category]} must be an unencrypted one- or two-page PDF.'
            except Exception:
                return f'{JBL_MEDIA_CATEGORIES[media_category]} could not be read. Choose a valid PDF.'
            finally:
                file_obj.seek(0)
        else:
            from core.services.jbl_visit_documents import validated_image, VisitDocumentError
            try:
                validated_image(file_obj, field='jbl_visit_photo_files')
            except VisitDocumentError as exc:
                return str(exc)
    return ''


def validate_jbl_visit_upload_batch(categorized_files: dict[str, list]) -> tuple[bool, str, str]:
    """Bound one atomic visit upload before any evidence storage is attempted."""
    uploaded_files = [
        file_obj
        for category_files in (categorized_files or {}).values()
        for file_obj in (category_files or [])
    ]
    maximum_files = max(1, int(getattr(settings, 'PORTAL_JBL_VISIT_MAX_FILES', 6) or 6))
    if len((categorized_files or {}).get('JBL_VISIT_PHOTO', [])) > maximum_files:
        return (
            False,
            f'A JBL visit can include at most {maximum_files} supporting photos.',
            'jbl_visit_file_count_exceeded',
        )
    maximum_total_bytes = max(
        1,
        int(getattr(settings, 'PORTAL_JBL_VISIT_MAX_TOTAL_UPLOAD_MB', 40) or 40),
    ) * 1024 * 1024
    total_upload_bytes = sum(
        max(0, int(getattr(file_obj, 'size', 0) or 0))
        for file_obj in uploaded_files
    )
    if total_upload_bytes > maximum_total_bytes:
        maximum_total_mb = maximum_total_bytes // (1024 * 1024)
        return (
            False,
            f'JBL visit evidence cannot exceed {maximum_total_mb} MB in one submission.',
            'jbl_visit_total_upload_exceeded',
        )
    return True, '', ''


def append_jbl_media_links(
    farmer: JawabuFarmerMaster,
    *,
    uploaded_files: list,
    sender: str = '',
    media_category: str = 'LAF',
    actor_user=None,
    captured_at=None,
    capture_latitude=None,
    capture_longitude=None,
    location_unavailable_reason: str = '',
    expected_revision: int | None = None,
    request_id: str = '',
) -> tuple[bool, str, dict[str, Any]]:
    """Upload JBL visit media to Drive, append links to farmer/order sheet, and audit uploads."""
    if not uploaded_files:
        return False, 'No files were uploaded.', {}
    media_category = str(media_category or 'LAF').strip().upper()
    if media_category not in JBL_MEDIA_CATEGORIES:
        return False, 'Choose a valid visit media category.', {
            'categories': [{'value': key, 'label': label} for key, label in JBL_MEDIA_CATEGORIES.items()],
        }
    validation_error = _validate_jbl_media_files(uploaded_files, media_category)
    if validation_error:
        return False, validation_error, {}
    # The case reference remains the immutable attachment/audit key. Drive is
    # access-controlled for this workflow, so staff can locate both evidence
    # types in the one customer National-ID folder they expect operationally.
    client_national_id = str(farmer.national_id or '').strip()
    if not client_national_id:
        return False, 'A client National ID is required before visit evidence can be stored.', {}
    storage_key = f'case-{farmer.pk}'

    group_config = _jawabu_group_config()
    if not group_config:
        return False, 'Jawabu workflow group configuration was not found.', {}

    from core.services.order_approval import hash_uploaded_file, store_uploaded_files_for_order

    # Hashes are calculated before storage for a category-local duplicate
    # check.  The generic uploader then reuses an existing Drive object where
    # possible, while these Portal rows preserve the case linkage/audit trail.
    file_hashes = [(file_obj, hash_uploaded_file(file_obj)[0]) for file_obj in uploaded_files]
    content_hashes = {content_hash for _file_obj, content_hash in file_hashes}
    existing_hashes = set(
        farmer.media_attachments.filter(
            file_type=media_category,
            upload_status='success',
            content_hash__in=content_hashes,
        ).values_list('content_hash', flat=True)
    )
    pending_files = [
        file_obj for file_obj, content_hash in file_hashes
        if content_hash not in existing_hashes
    ]
    if not pending_files:
        category_count = farmer.media_attachments.filter(
            file_type=media_category,
            upload_status='success',
        ).count()
        return True, '', {
            'stored_count': 0,
            'skipped_count': len(uploaded_files),
            'warnings': [],
            'links': [],
            'media_count': len([line for line in str(farmer.jbl_media_urls or '').splitlines() if line.strip()]),
            'media_category': media_category,
            'media_categories': {media_category: category_count},
            'duplicate_hashes_reused': len(existing_hashes),
            'workflow_revision': int(farmer.workflow_revision or 1),
        }

    uploaded = store_uploaded_files_for_order(
        group_config=group_config,
        uploaded_files=pending_files,
        sender=sender,
        received_at=timezone.now(),
        business_key_value=storage_key,
        order_update=None,
        media_category=media_category,
        workflow_key='Jawabu/JBL Visits',
        # Both controlled evidence categories belong in the same client ID
        # folder. The case UUID remains the immutable attachment key above.
        record_type='ID',
        record_key=client_national_id,
        business_key_type='case_reference',
        storage_reference_value=client_national_id,
        storage_reference_prefix='ID',
        jawabu_farmer=farmer,
        captured_at=captured_at,
        capture_latitude=capture_latitude,
        capture_longitude=capture_longitude,
        capture_location_unavailable_reason=location_unavailable_reason,
        portal_operation_id=request_id,
    )
    revision_after = int(farmer.workflow_revision or 1)
    if uploaded.links:
        # Drive storage cannot share Django's transaction.  Re-check the
        # revision immediately before linking the stored evidence so this
        # request can advance its own revision while a real competing edit is
        # still rejected.  A retry reuses the content hash rather than making
        # a duplicate file when the external upload already succeeded.
        try:
            with transaction.atomic():
                locked_farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
                validate_workflow_revision(locked_farmer, expected_revision)

                from core.models import MediaAttachment
                linked_rows = MediaAttachment.objects.filter(
                    jawabu_farmer=locked_farmer,
                    business_key_type='case_reference',
                    business_key_value=storage_key,
                    file_type=media_category,
                    upload_status='success',
                    content_hash__in=content_hashes,
                )
                linked_rows.update(
                    jawabu_farmer=locked_farmer,
                    captured_at=captured_at,
                    capture_latitude=capture_latitude,
                    capture_longitude=capture_longitude,
                    capture_location_unavailable_reason=str(location_unavailable_reason or '').strip(),
                    portal_operation_id=str(request_id or ''),
                )
                existing = [line.strip() for line in str(locked_farmer.jbl_media_urls or '').splitlines() if line.strip()]
                for link in uploaded.links:
                    if link and link not in existing:
                        existing.append(link)
                # Evidence links are part of the published case representation.
                revision_before, revision_after = next_workflow_revision(locked_farmer)
                locked_farmer.jbl_media_urls = '\n'.join(existing)
                locked_farmer.save(update_fields=['jbl_media_urls', 'workflow_revision', 'updated_at'])
                from core.services.jawabu_approvals import invalidate_material_approvals
                invalidate_material_approvals(
                    farmer=locked_farmer,
                    changed_fields={'jbl_media'},
                    reason=f'{JBL_MEDIA_CATEGORIES[media_category]} was uploaded or linked after approval.',
                )
                from core.services.jawabu_case360 import record_pipeline_event
                record_pipeline_event(
                    locked_farmer,
                    action='jbl_media_uploaded',
                    stage_key='jbl_visit',
                    actor=sender,
                    new_values={
                        'category': media_category,
                        'stored_count': uploaded.stored_count,
                        'duplicate_hashes_reused': len(existing_hashes),
                    },
                    actor_user=actor_user,
                    transition_code='jawabu.jbl_visit.media_uploaded',
                    from_state=current_workflow_state(locked_farmer),
                    to_state=current_workflow_state(locked_farmer),
                    revision_before=revision_before,
                    revision_after=revision_after,
                )
                from core.services.portal_publication import reserve_farmer_publication
                reserve_farmer_publication(
                    locked_farmer, requested_by=actor_user, requested_by_label=sender,
                )
        except ValueError as exc:
            return False, str(exc), {
                'stored_count': uploaded.stored_count,
                'skipped_count': uploaded.skipped_count,
                'warnings': uploaded.warnings,
                'links': uploaded.links,
                'media_category': media_category,
                'evidence_saved': bool(uploaded.stored_count),
                'workflow_revision': int(farmer.workflow_revision or 1),
            }
        farmer.refresh_from_db()

    from core.models import MediaAttachment
    category_rows = (
        MediaAttachment.objects.filter(
            jawabu_farmer=farmer,
            upload_status='success',
        )
        .values_list('file_type', flat=True)
    )
    category_counts: dict[str, int] = {}
    for category in category_rows:
        category_counts[str(category)] = category_counts.get(str(category), 0) + 1

    if not uploaded.links and uploaded.warnings:
        return False, 'No media files were stored. ' + ' '.join(uploaded.warnings), {
            'stored_count': uploaded.stored_count,
            'skipped_count': uploaded.skipped_count,
            'warnings': uploaded.warnings,
            'links': uploaded.links,
        }

    return True, '', {
        'stored_count': uploaded.stored_count,
        'skipped_count': uploaded.skipped_count,
        'warnings': uploaded.warnings,
        'links': uploaded.links,
        'media_count': len([line for line in str(farmer.jbl_media_urls or '').splitlines() if line.strip()]),
        'media_category': media_category,
        'media_categories': category_counts,
        'duplicate_hashes_reused': len(existing_hashes),
        'workflow_revision': int(revision_after),
    }


def append_jbl_media_uploads(
    farmer: JawabuFarmerMaster,
    *,
    categorized_files: dict[str, list],
    sender: str = '',
    actor_user=None,
    captured_at=None,
    capture_latitude=None,
    capture_longitude=None,
    location_unavailable_reason: str = '',
    expected_revision: int | None = None,
    request_id: str = '',
) -> tuple[bool, str, dict[str, Any]]:
    """Store LAF and JBL-visit media categories in one visit-form update.

    The Drive/storage primitive remains category-specific so folder routing
    and audit records stay correct. This orchestration layer simply runs the
    selected categories independently and reports partial success explicitly.
    """
    categories = {
        str(category or '').strip().upper(): list(files or [])
        for category, files in (categorized_files or {}).items()
        if files
    }
    if not categories:
        return False, 'No files were uploaded.', {}

    stored_count = 0
    skipped_count = 0
    links: list[str] = []
    warnings: list[str] = []
    errors: list[dict[str, Any]] = []
    media_categories: dict[str, int] = {}
    category_results: dict[str, dict[str, Any]] = {}
    successful_categories = 0
    current_revision = expected_revision

    for category, files in categories.items():
        ok, error, result = append_jbl_media_links(
            farmer,
            uploaded_files=files,
            sender=sender,
            media_category=category,
            actor_user=actor_user,
            captured_at=captured_at,
            capture_latitude=capture_latitude,
            capture_longitude=capture_longitude,
            location_unavailable_reason=location_unavailable_reason,
            expected_revision=current_revision,
            request_id=request_id,
        )
        result = result or {}
        category_results[category] = {
            'ok': ok,
            'stored_count': result.get('stored_count', 0),
            'skipped_count': result.get('skipped_count', 0),
            'warnings': result.get('warnings', []),
            'links': result.get('links', []),
            'workflow_revision': result.get('workflow_revision'),
        }
        if ok:
            successful_categories += 1
            stored_count += int(result.get('stored_count') or 0)
            skipped_count += int(result.get('skipped_count') or 0)
            links.extend(result.get('links') or [])
            warnings.extend(result.get('warnings') or [])
            media_categories.update(result.get('media_categories') or {})
            if result.get('workflow_revision') is not None:
                current_revision = int(result['workflow_revision'])
            if result.get('warnings'):
                errors.append({'category': category, 'error': 'Some evidence files could not be stored. Retry this submission.'})
        else:
            errors.append({'category': category, 'error': error or 'Media upload failed.'})

    payload = {
        'stored_count': stored_count,
        'skipped_count': skipped_count,
        'warnings': warnings,
        'links': links,
        'media_count': len([line for line in str(farmer.jbl_media_urls or '').splitlines() if line.strip()]),
        'media_category': 'multiple' if len(categories) > 1 else next(iter(categories)),
        'media_categories': media_categories,
        'category_results': category_results,
        'errors': errors,
        'partial': bool(errors and successful_categories),
        'workflow_revision': current_revision,
    }
    if not successful_categories:
        messages = '; '.join(f"{item['category']}: {item['error']}" for item in errors)
        return False, messages or 'No media files were stored.', payload
    return True, '', payload


@transaction.atomic
def assign_order(
    farmer: JawabuFarmerMaster,
    *,
    order_number: str,
    requisition_date: date | None = None,
    repayment_date: str | None = None,
    repayment_tenor: str | None = None,
    sender: str = '',
    request_id: str = '',
    expected_revision: int | None = None,
    actor_user=None,
) -> tuple[bool, str]:
    """
    Assign an order number and requisition date.

    GATE: Final Decision must be Approved. Returns (success, error_message).
    """
    from core.services.jawabu_case360 import event_request_already_processed
    source_farmer = farmer
    farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
    if event_request_already_processed(farmer, request_id):
        source_farmer.refresh_from_db()
        return True, ''
    validate_workflow_revision(farmer, expected_revision)
    if farmer.final_decision != FINAL_DECISION_APPROVED:
        return (
            False,
            f"Cannot assign order - Final Decision is '{farmer.final_decision or 'not set'}', "
            f"not Approved. Complete Head of Rural final review first."
        )
    from core.services.jawabu_approvals import JawabuApprovalError, require_effective_approval
    try:
        require_effective_approval(farmer, 'final_review')
    except JawabuApprovalError as exc:
        return False, str(exc)
    if not _is_actionable_at_stage(farmer, JawabuWorkflowState.ORDER, deferred_stage='order'):
        return False, _wrong_stage_message(farmer, JawabuWorkflowState.ORDER)
    product_error = _validate_farmer_product_configuration(farmer, stage='order')
    if product_error:
        return False, product_error
    prior_state = current_workflow_state(farmer)

    order_number = str(order_number or '').strip()
    if not order_number:
        return False, 'Order number is required.'

    from core.services.jawabu_validation import format_repayment_day, parse_business_date, parse_repayment_day, parse_tenor_months
    requested_requisition_date = requisition_date
    if requested_requisition_date is None:
        requested_requisition_date = timezone.localdate()
    elif not isinstance(requested_requisition_date, date):
        requested_requisition_date = parse_business_date(requested_requisition_date)
    if requested_requisition_date is None:
        return False, 'A valid requisition date is required.'

    # An order number identifies one operational batch. Enforce this at the
    # service boundary as well as in the portal preview so imports, scripts, and
    # retries cannot silently split one order across different dates.
    existing_dates = set(
        JawabuFarmerMaster.objects.select_for_update().filter(order_number=order_number)
        .exclude(pk=farmer.pk)
        .exclude(requisition_date__isnull=True)
        .values_list('requisition_date', flat=True)
    )
    if existing_dates and requested_requisition_date not in existing_dates:
        labels = ', '.join(sorted(value.strftime('%d-%m-%Y') for value in existing_dates))
        return False, (
            f'Order number {order_number} already has requisition date {labels}. '
            'Use the same date for this order or choose a new order number.'
        )

    repayment_day = parse_repayment_day(repayment_date) if repayment_date is not None else farmer.repayment_day
    tenor_months = parse_tenor_months(repayment_tenor) if repayment_tenor is not None else farmer.repayment_tenor_months
    if repayment_date and repayment_day is None:
        return False, 'Repayment day must be between 1 and 31.'
    if repayment_tenor and tenor_months is None:
        return False, 'Repayment tenor must be 1 to 120 months.'

    order_before = {'order_number': farmer.order_number,
                    'requisition_date': farmer.requisition_date.isoformat() if farmer.requisition_date else None}
    farmer.order_number = order_number
    farmer.requisition_date = requested_requisition_date
    from_state, revision_before, revision_after = _advance_state(
        farmer,
        JawabuWorkflowState.ORDERED,
        before_state=prior_state,
    )
    update_fields = [
        'order_number', 'requisition_date', 'updated_at',
        'workflow_state', 'workflow_state_entered_at', 'workflow_revision',
    ]
    if repayment_date is not None:
        farmer.repayment_date = format_repayment_day(repayment_day).lower()
        farmer.repayment_day = repayment_day
        update_fields.extend(['repayment_date', 'repayment_day'])
    if repayment_tenor is not None:
        farmer.repayment_tenor = str(repayment_tenor or '').strip()
        farmer.repayment_tenor_months = tenor_months
        update_fields.extend(['repayment_tenor', 'repayment_tenor_months'])
    farmer.save(update_fields=update_fields)
    from core.services.jawabu_case360 import record_pipeline_event
    record_pipeline_event(
        farmer, action='order_assigned', stage_key='order', actor=sender,
        request_id=request_id,
        old_values=order_before,
        new_values={'order_number': order_number, 'requisition_date': farmer.requisition_date.isoformat()},
        actor_user=actor_user,
        transition_code='jawabu.order.assign',
        from_state=from_state,
        to_state=JawabuWorkflowState.ORDERED,
        revision_before=revision_before,
        revision_after=revision_after,
    )
    logger.info(
        'Order %s assigned to farmer %s by %s',
        order_number, farmer.id, sender,
    )
    from core.services.portal_publication import reserve_farmer_publication
    reserve_farmer_publication(
        farmer, request_id=request_id, requested_by=actor_user,
        requested_by_label=sender,
    )
    source_farmer.refresh_from_db()
    return True, ''

@include_record_reference('farmer')
def farmer_to_card(
    farmer: JawabuFarmerMaster,
    *,
    include_detail_metadata: bool = True,
) -> dict[str, Any]:
    """Return a Portal card, keeping expensive detail data opt-in.

    Queue cards only show the current stage and basic customer details.  They
    must not query visit evidence and approval history for every visible row:
    that is an N+1 pattern which is especially costly on the free web worker.
    The case-detail endpoint keeps the default enriched payload and loads this
    metadata only after an officer opens a specific case.
    """
    from core.services.jawabu_case_reference import display_case_reference
    from core.services.jawabu_validation import format_repayment_day, normalize_date_text, parse_repayment_day, parse_tenor_months
    from hb_operations.deposits import deposit_state

    hbg_visit_date = farmer.hbg_visit_date
    if hbg_visit_date is None and farmer.sign_date:
        from core.services.jawabu_validation import parse_business_date
        hbg_visit_date = parse_business_date(farmer.sign_date)
    from core.services.jawabu_approvals import approval_payload, visit_evidence_status

    location_parts = []
    seen_location_parts = set()
    for raw_value in (farmer.county, farmer.sub_county, farmer.village):
        value = str(raw_value or '').strip()
        normalized = value.casefold()
        if value and normalized not in seen_location_parts:
            location_parts.append(value)
            seen_location_parts.add(normalized)

    from core.services.portal_decisions import decision_context
    from portal_legacy.services import case_payload
    approvals = approval_payload(farmer) if include_detail_metadata else {}
    return {
        'id': str(farmer.id),
        'deposit': deposit_state(farmer),
        'case_reference': display_case_reference(farmer),
        'workflow_state': current_workflow_state(farmer),
        'current_pipeline_state': current_pipeline_state_label(farmer),
        'workflow_revision': int(farmer.workflow_revision or 1),
        'customer_id': str(farmer.customer_id or ''),
        'unit_number': farmer.unit_number,
        'customer_name': display_name(farmer.customer_name),
        'national_id': farmer.national_id,
        'primary_phone': farmer.primary_phone,
        'county': farmer.county,
        'sub_county': farmer.sub_county,
        'village': farmer.village,
        'branch': farmer.branch,
        'branch_ref_code': farmer.branch_ref.code if include_detail_metadata and farmer.branch_ref_id else '',
        'county_ref_code': farmer.county_ref.code if include_detail_metadata and farmer.county_ref_id else '',
        'sub_county_ref_code': farmer.sub_county_ref.code if include_detail_metadata and farmer.sub_county_ref_id else '',
        'location_label': ' | '.join(location_parts) or '-',
        'hb_sales_person': display_name(farmer.hb_sales_person),
        'fulfillment_partner': fulfillment_partner_for_farmer(farmer),
        # Keep the legacy text field for compatibility, but never expose a
        # spreadsheet text marker such as ``'15-May-2026`` to the Mini App.
        'sign_date': normalize_date_text(farmer.sign_date),
        'hbg_visit_date': hbg_visit_date.isoformat() if hbg_visit_date else None,
        'hbg_visit_date_label': hbg_visit_date.strftime('%d/%m/%Y') if hbg_visit_date else None,
        # Stage 2
        'jbl_visit_date': farmer.jbl_visit_date.isoformat() if farmer.jbl_visit_date else None,
        'next_visit_date': farmer.jbl_next_visit_date.isoformat() if farmer.jbl_next_visit_date else None,
        'jbl_visit_date_label': farmer.jbl_visit_date.strftime('%d/%m/%Y') if farmer.jbl_visit_date else None,
        'jbl_officer': display_name(farmer.jbl_officer),
        'jbl_visit_status': farmer.jbl_visit_status,
        'jbl_visit_comment': farmer.jbl_visit_comment,
        # Stage 3
        'credit_decision': farmer.credit_decision or 'Pending',
        'credit_decision_label': credit_decision_label(farmer),
        'imab_created': farmer.imab_created,
        'customer_no': farmer.customer_no,
        'imab_customer_name': display_name(farmer.imab_customer_name),
        'system_branch': farmer.system_branch,
        'system_loan_officer': display_name(farmer.system_loan_officer),
        'system_deposit_paid_jbl': str(farmer.system_deposit_paid_jbl) if farmer.system_deposit_paid_jbl is not None else None,
        'repayment_date': farmer.repayment_date,
        'repayment_day': farmer.repayment_day or parse_repayment_day(farmer.repayment_date),
        'repayment_day_label': format_repayment_day(farmer.repayment_day or farmer.repayment_date).lower(),
        'repayment_tenor': farmer.repayment_tenor,
        'payment_terms': farmer.payment_terms,
        'repayment_tenor_months': farmer.repayment_tenor_months or parse_tenor_months(farmer.repayment_tenor),
        'payment_product': farmer.payment_product,
        'product_id': farmer.product_id,
        'product_version_id': str(farmer.product_version_id or ''),
        'product_terms': farmer.product_terms_snapshot,
        'product_quote': farmer.product_quote_snapshot,
        'product_requirements': farmer.product_requirement_evidence,
        'product_custom_values': farmer.product_custom_values,
        'credit_decided_by': farmer.credit_decided_by,
        'credit_decided_at': (
            farmer.credit_decided_at.isoformat() if farmer.credit_decided_at else None
        ),
        # Stage 4 - Head of Rural final review
        'final_decision': farmer.final_decision,
        'final_decision_comment': farmer.final_decision_comment,
        'final_decided_by': farmer.final_decided_by,
        'final_decided_at': (
            farmer.final_decided_at.isoformat() if farmer.final_decided_at else None
        ),
        'deferred_at': farmer.deferred_at.isoformat() if farmer.deferred_at else None,
        'deferred_stage': farmer.deferred_stage,
        'withdrawn_stage': farmer.withdrawn_stage,
        'deferred_until': farmer.deferred_until.isoformat() if farmer.deferred_until else None,
        'reappraisal_required': is_reappraisal_required(farmer),
        # Stage 5
        'requisition_date': farmer.requisition_date.isoformat() if farmer.requisition_date else None,
        'order_number': farmer.order_number,
        # Stage 7 — Invoice
        'invoice_number': farmer.invoice_number,
        'invoice_date': farmer.invoice_date.isoformat() if farmer.invoice_date else None,
        'invoice_amount': str(farmer.invoice_amount) if farmer.invoice_amount is not None else None,
        'discount': str(farmer.discount) if farmer.discount is not None else None,
        'payment': str(farmer.payment) if farmer.payment is not None else None,
        'balance_due': str(farmer.balance_due) if farmer.balance_due is not None else None,
        # Meta
        'pipeline_stage': _pipeline_stage(farmer),
        'updated_at': farmer.updated_at.isoformat(),
        'latitude': farmer.latitude,
        'longitude': farmer.longitude,
        'jbl_media_urls': farmer.jbl_media_urls,
        'jbl_media_count': len([line for line in str(farmer.jbl_media_urls or '').splitlines() if line.strip()]) + (_digital_laf_media_count(farmer) if include_detail_metadata else 0),
        'visit_evidence': visit_evidence_status(farmer) if include_detail_metadata else {},
        'approvals': approvals,
        'decision_context': decision_context(farmer, approvals) if include_detail_metadata else None,
        'legacy': case_payload(farmer) if include_detail_metadata else None,
    }


def _digital_laf_media_count(farmer):
    from portal_lafs.services import active_version
    version = active_version(farmer)
    return int(bool(version and version.pdf))


def _pipeline_stage(farmer: JawabuFarmerMaster) -> int:
    """
    Returns the current delivery-aware pipeline stage number (1-8).

    Financial payment and invoice work are parallel governed controls, not
    delivery stages. Stages 6-8 begin only after an accepted signed order has
    released the case to the HomeBiogas fulfilment workspace.
    """
    if farmer.workflow_state == 'legacy_review':
        return 0
    if is_reappraisal_required(farmer):
        return 1
    hb_action = _homebiogas_action_for_pipeline(farmer)
    if hb_action:
        if hb_action.commissioning_status == 'commissioned':
            return 8
        if hb_action.installation_status == 'installed':
            return 7
        return 6
    if farmer.source == 'portal_legacy' and farmer.workflow_state in {'jbl_visit', 'credit', 'final_review', 'order', 'ordered'}:
        return {'jbl_visit':2, 'credit':3, 'final_review':4, 'order':5, 'ordered':5}[farmer.workflow_state]
    if farmer.source == 'portal_legacy' and farmer.workflow_state == JawabuWorkflowState.DEFERRED:
        return {'jbl_visit':2, 'credit':3, 'final':4}.get(farmer.deferred_stage, 1)
    if farmer.source == 'portal_legacy' and farmer.workflow_state == JawabuWorkflowState.REJECTED:
        if farmer.final_decision == 'Rejected':
            return 4
        if farmer.credit_decision == 'Rejected':
            return 3
        return 2 if farmer.jbl_visit_status == 'Rejected by JBL' else 1
    if farmer.order_number:
        return 5
    if farmer.final_decision == FINAL_DECISION_APPROVED:
        return 5  # Head of Rural approved, awaiting order/requisition batching.
    if farmer.final_decision:
        return 4
    if farmer.credit_decision and farmer.imab_created and farmer.customer_no:
        return 4  # BRO analysis complete, awaiting Head of Rural review.
    if farmer.credit_decision:
        return 3  # BRO analysis started but IMAB/customer number is still incomplete.
    if farmer.jbl_visit_date:
        return 3
    if farmer.sign_date:
        return 2
    return 1


# ── Google Sheets Sync & Notifications ────────────────────────────────────────


def _sheet_number(value):
    if value is None:
        return ''
    from decimal import Decimal, InvalidOperation
    if not hasattr(value, 'to_integral_value'):
        try:
            value = Decimal(str(value).replace(',', '').strip())
        except (InvalidOperation, ValueError):
            return value
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _whole_sheet_money(value):
    """Render a monetary Sheet projection as numeric whole KES only."""
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

    if value is None or value == '':
        return ''
    try:
        amount = Decimal(str(value).replace(',', '').strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError('A monetary amount could not be projected to Master Data.') from exc
    if not amount.is_finite():
        raise ValueError('A monetary amount could not be projected to Master Data.')
    return int(amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _canonical_hbg_deposit_for_sheet(farmer):
    """Resolve canonical Decimal money and reject unsafe legacy text."""
    from core.services.jawabu_validation import parse_money

    if farmer.deposit_paid_hbg is not None:
        return _sheet_number(farmer.deposit_paid_hbg)
    if farmer.actual_receipts in (None, ''):
        return ''
    parsed = parse_money(farmer.actual_receipts)
    if parsed is None:
        raise ValueError('Canonical HB deposit is invalid and was not published.')
    return _sheet_number(parsed)


def _master_hbg_deposit_for_sheet(farmer) -> str:
    """Return the HomeBiogas-paid deposit in the Master Data display format.

    The Master Data register is operationally read as a whole-KES amount, not
    as a currency-formatted payment value. Keep the canonical Decimal in
    Django; the Sheet writer subsequently stores a numeric whole-KES cell
    with a plain ``0`` display format. LGF remains a separate source value.
    """
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

    value = _canonical_hbg_deposit_for_sheet(farmer)
    if value == '':
        return ''
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        # _canonical_hbg_deposit_for_sheet already rejects malformed legacy
        # input. This is a last-resort safe presentation fallback.
        return str(value)
    return format(amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP), 'f')


def _sheet_cell_value(value: Any):
    """Return a JSON-safe Google Sheets cell value without changing local data.

    Django Decimal fields are deliberately retained as ``Decimal`` until the
    external Sheets boundary.  gspread serializes update payloads as JSON, so
    allowing one through here would make an otherwise valid workflow write
    fail after its local validation has completed.
    """
    from decimal import Decimal

    if value is None:
        return ''
    if isinstance(value, Decimal):
        return _sheet_number(value)
    if isinstance(value, datetime):
        return _datetime_text(value)
    if isinstance(value, date):
        return _date_text(value)
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _smart_sheet_label(value: Any) -> str:
    """Apply the agreed uppercase convention to short Sheet display text."""
    return str(value or '').strip().upper()


MASTER_UPPERCASE_TEXT_FIELDS = frozenset({
    'jbl_visit_status', 'current_pipeline_state', 'lead_source',
    'hbg_contract_name', 'contract_type', 'installation_status',
    'readiness_status', 'installation_report_status', 'commissioning_status',
    'actual_receipts_currency', 'credit_decision', 'imab_created',
    'payment_product', 'repayment_tenor', 'deferred_stage', 'final_decision',
})


def _attributed_sheet_comment(comment: Any, occurred_at, actor: Any, role: str) -> str:
    text = str(comment or '').strip()
    if not text:
        return ''
    details = []
    if occurred_at:
        if isinstance(occurred_at, datetime):
            local_time = timezone.localtime(occurred_at) if timezone.is_aware(occurred_at) else occurred_at
            details.append(local_time.strftime('%d-%m-%Y %H:%M'))
        else:
            details.append(occurred_at.strftime('%d-%m-%Y'))
    if str(actor or '').strip():
        details.append(str(actor).strip())
    if details:
        details.append(role)
        return f"{text}\n{' · '.join(details)}"
    return text


def master_projection_fields(farmer):
    """Shared live Master Data field meanings, without provider writes."""
    from core.services.sheet_publication import aliases_for
    from core.services.requisition_partners import master_order_reference
    from core.services.jawabu_validation import format_repayment_day, normalize_date_text, parse_business_date
    from core.services.portal_sheet_status import sheet_pipeline_status
    hbg_visit_date = farmer.hbg_visit_date or parse_business_date(farmer.sign_date)
    def candidates(field_name, *fallback):
        return list(dict.fromkeys((*aliases_for('jawabu_master', field_name), *fallback)))

    pipeline_fields = {
        'unit_number': (candidates('unit_number', 'Unit Number'), farmer.unit_number),
        'customer_name': (candidates('customer_name', 'Customer Name'), display_name(farmer.customer_name)),
        'national_id': (candidates('national_id', 'National ID'), farmer.national_id),
        'primary_phone': (candidates('primary_phone', 'Primary Phone'), farmer.primary_phone),
        'secondary_phone': (candidates('secondary_phone', 'Secondary Phone'), farmer.secondary_phone),
        'branch': (candidates('branch', 'Branch'), _smart_sheet_label(farmer.branch)),
        'hbg_visit_date': (
            candidates('hbg_visit_date', 'Sign Date', 'Sign Date__2'),
            normalize_date_text(hbg_visit_date) if hbg_visit_date else '',
        ),
        'jbl_visit_date': (candidates('jbl_visit_date'), farmer.jbl_visit_date.strftime('%d-%m-%Y') if farmer.jbl_visit_date else ''),
        'hb_deposit_date': (candidates('hb_deposit_date'), _date_text(farmer.hb_deposit_date)),
        'jbl_officer': (candidates('jbl_officer'), display_name(farmer.jbl_officer)),
        'jbl_visit_status': (candidates('jbl_visit_status'), farmer.jbl_visit_status),
        'current_pipeline_state': (candidates('current_pipeline_state'), _smart_sheet_label(sheet_pipeline_status(farmer))),
        'jbl_visit_comment': (candidates('jbl_visit_comment'), _attributed_sheet_comment(farmer.jbl_visit_comment, farmer.jbl_visit_date, farmer.jbl_officer, 'JBL Officer')),
        'case_comment_history': (candidates('case_comment_history'), master_comment_history(farmer)),
        'hbg_visit_comment': (candidates('hbg_visit_comment'), farmer.comments),
        'county': (candidates('county'), _smart_sheet_label(farmer.county)),
        'sub_county': (candidates('sub_county'), _smart_sheet_label(farmer.sub_county)),
        'ward': (candidates('ward'), _smart_sheet_label(farmer.ward)),
        'village': (candidates('village'), _smart_sheet_label(farmer.village)),
        'landmark': (candidates('landmark'), _smart_sheet_label(farmer.landmark)),
        'lead_source': (candidates('lead_source'), farmer.lead_source),
        'hbg_contract_name': (candidates('hbg_contract_name'), farmer.hbg_contract_name),
        'contract_type': (candidates('contract_type'), farmer.contract_type),
        'installation_status': (candidates('installation_status'), farmer.installation_status),
        'hb_sales_person': (candidates('hb_sales_person'), display_name(farmer.hb_sales_person)),
        'actual_receipts_currency': (candidates('actual_receipts_currency'), farmer.actual_receipts_currency),
        'credit_decision': (
            candidates('credit_decision'),
            credit_decision_label(farmer),
        ),
        'credit_decided_by': (['Credit Decided By', 'Credit Analyst'], _smart_sheet_label(farmer.credit_decided_by)),
        'credit_decided_at': (['Credit Decided At', 'Credit Decision Date'], _datetime_text(farmer.credit_decided_at)),
        'imab_created': (candidates('imab_created'), farmer.imab_created),
        'customer_no': (candidates('customer_no'), farmer.customer_no),
        'imab_customer_name': (candidates('imab_customer_name'), _smart_sheet_label(farmer.imab_customer_name)),
        'system_branch': (candidates('system_branch'), _smart_sheet_label(farmer.system_branch)),
        'system_loan_officer': (candidates('system_loan_officer'), _smart_sheet_label(farmer.system_loan_officer)),
        # SysUp's LGF balance is used by payment preparation; it is not
        # evidence of a deposit paid to JBL. Leave that Sheet column
        # untouched, including on an existing row.
        'deposit_paid_hbg': (candidates('deposit_paid_hbg'), _master_hbg_deposit_for_sheet(farmer)),
        'repayment_date': (candidates('repayment_date'), format_repayment_day(farmer.repayment_day or farmer.repayment_date).lower()),
        'repayment_day': (candidates('repayment_day'), format_repayment_day(farmer.repayment_day or farmer.repayment_date).lower()),
        'repayment_tenor': (candidates('repayment_tenor'), farmer.repayment_tenor),
        'repayment_tenor_months': (candidates('repayment_tenor_months'), farmer.repayment_tenor_months),
        'payment_product': (candidates('payment_product'), farmer.payment_product),
        'deferred_stage': (candidates('deferred_stage'), farmer.deferred_stage),
        'deferred_until': (candidates('deferred_until'), _date_text(farmer.deferred_until)),
        'jbl_media_urls': (candidates('jbl_media_urls'), farmer.jbl_media_urls),
        'payment_call_up_comment': (candidates('payment_call_up_comment'), _attributed_sheet_comment(farmer.final_decision_comment, farmer.final_decided_at, farmer.final_decided_by, 'Head of Rural')),
        'final_decision': (candidates('final_decision'), farmer.final_decision),
        'final_decided_by': (candidates('final_decided_by'), _smart_sheet_label(farmer.final_decided_by)),
        'final_decided_at': (candidates('final_decided_at'), _datetime_text(farmer.final_decided_at)),
        'requisition_date': (candidates('requisition_date'), _date_text(farmer.requisition_date)),
        'order_number': (candidates('order_number'), master_order_reference(farmer.order_number)),
        'payment_number': (candidates('payment_number'), completed_payment_number_for_farmer(farmer)),
        'payment_mode': (candidates('payment_mode'), completed_payment_mode_for_farmer(farmer)),
        'latitude': (candidates('latitude'), str(farmer.latitude) if farmer.latitude is not None else ''),
        'longitude': (candidates('longitude'), str(farmer.longitude) if farmer.longitude is not None else ''),
        'gps_link': (candidates('gps_link'), farmer.gps_link or ''),
        'invoice_number': (candidates('invoice_number'), farmer.invoice_number),
        'invoice_date': (candidates('invoice_date'), _date_text(farmer.invoice_date)),
        'invoice_amount': (candidates('invoice_amount', 'Total Amount'), _whole_sheet_money(farmer.invoice_amount)),
        'discount': (candidates('discount'), _whole_sheet_money(farmer.discount)),
        'payment': (candidates('payment'), _whole_sheet_money(farmer.payment)),
        'balance_due': (candidates('balance_due'), _whole_sheet_money(farmer.balance_due)),
    }

    # Post-order HB fields are one-way projections from the bounded
    # HomeBiogas domain. Absence means pre-cutover/historical data and must
    # not blank or reinterpret existing Sheet cells.
    from hb_operations.models import HomeBiogasAction
    hb_action = HomeBiogasAction.objects.filter(farmer=farmer).first()
    if hb_action is not None:
        pipeline_fields.update({
            # The legacy Master Data column combines planned and actual
            # installation dates. Django retains them separately; retain
            # the operationally useful date in that legacy projection.
            'installation_date': (candidates('installation_date'), _date_text(
                hb_action.installation_date or hb_action.planned_installation_date,
            )),
            'serial_number': (candidates('serial_number'), hb_action.serial_number),
            'readiness_status': (candidates('readiness_status'), hb_action.get_readiness_status_display() if hb_action.readiness_status else ''),
            'pending_installation_comment': (candidates('pending_installation_comment'), hb_action.pending_installation_comment),
            'installation_report_status': (candidates('installation_report_status'), hb_action.get_installation_report_status_display() if hb_action.installation_report_status else ''),
            'commissioning_status': (candidates('commissioning_status'), hb_action.get_commissioning_status_display() if hb_action.commissioning_status else ''),
            'commissioning_date': (candidates('commissioning_date'), _date_text(hb_action.commissioning_date)),
            'pending_commissioning_comment': (candidates('pending_commissioning_comment'), hb_action.pending_commissioning_comment),
            'cs_remarks': (candidates('cs_remarks'), hb_action.cs_remarks),
        })

    from portal_legacy.services import legacy_jbl_receipt, legacy_order_reference
    if not farmer.order_number:
        reference = legacy_order_reference(farmer)
        if reference['issue']:
            pipeline_fields.pop('order_number', None)
        elif reference['value']:
            pipeline_fields['order_number'] = (candidates('order_number'), master_order_reference(reference['value']))
    receipt = legacy_jbl_receipt(farmer)
    if receipt['amount'] is not None:
        pipeline_fields['legacy_deposit_paid_jbl'] = (['Deposit Paid to JBL', 'Deposit / JBL'], receipt['amount'])

    return pipeline_fields


def _project_master_changes(farmer, headers, header_lookup, row_values, changes, force_date_columns=False):
    from core.services.jawabu_master import (
        MASTER_CASE_ID_HEADER, normalize_header, set_header_value, first_existing_header,
        master_date_column_indexes, master_datetime_column_indexes,
    )
    from core.services.jawabu_case_reference import display_case_reference
    for header in (MASTER_CASE_ID_HEADER, 'Master Record ID'):
        if normalize_header(header) not in header_lookup:
            continue
        current_value = row_values[header_lookup[normalize_header(header)] - 1]
        case_id = display_case_reference(farmer.pk) if header == MASTER_CASE_ID_HEADER else str(farmer.pk)
        if str(current_value or '').strip().casefold() != case_id.casefold():
            set_header_value(row_values, header_lookup, header, case_id)
            changes[header] = {'before': current_value, 'after': case_id}

    pipeline_fields = master_projection_fields(farmer)

    date_indexes = master_date_column_indexes(headers)
    datetime_indexes = master_datetime_column_indexes(headers)
    for field_name, (candidates, new_val) in pipeline_fields.items():
        if field_name in MASTER_UPPERCASE_TEXT_FIELDS:
            new_val = _smart_sheet_label(new_val)
        header = first_existing_header(header_lookup, candidates)
        if header:
            idx = header_lookup[normalize_header(header)] - 1
            current_val = row_values[idx] if idx < len(row_values) else ''
            is_date_field = idx in date_indexes or idx in datetime_indexes
            if is_date_field and not force_date_columns and current_val and new_val:
                from core.services.jawabu_master import _master_date_value
                timed = idx in datetime_indexes
                if _master_date_value(current_val, with_time=timed) == _master_date_value(new_val, with_time=timed):
                    continue
            if force_date_columns and is_date_field and new_val:
                # A text-looking date may already compare equal while still
                # being stored as text in Sheets.  Force a USER_ENTERED
                # rewrite during the one-off repair command.
                set_header_value(row_values, header_lookup, header, new_val)
                changes.setdefault(header, {'before': current_val, 'after': new_val})
            elif str(current_val).strip() != str(new_val).strip():
                set_header_value(row_values, header_lookup, header, new_val)
                changes[header] = {'before': current_val, 'after': new_val}

    return date_indexes, datetime_indexes


@guarded_publication
def sync_farmer_to_master_sheet(
    farmer: JawabuFarmerMaster,
    *,
    force_date_columns: bool = False,
    failure_context: dict | None = None,
    existing_row_only: bool = False,
) -> bool:
    """
    Sync a farmer's updated pipeline fields to the master Google sheet.

    Also records a LiveSheetRecordChange audit entry for traceability.
    """
    from core.services.requisition_partners import master_order_reference
    from portal_legacy.fence import case_blocked
    if case_blocked(farmer):
        return False
    from portal_legacy.models import LegacyRow
    if LegacyRow.objects.filter(farmer=farmer, publication_ready=False).exists():
        return False
    from core.models import GroupSheetConfiguration, LiveSheetRecordChange
    from core.services.sheets import GoogleSheetsService
    from core.services.jawabu_master import (
        ensure_master_system_headers,
        first_existing_header,
        header_row_value,
        header_lookup_from_headers,
        master_hbg_deposit_column_indexes,
        repair_master_sheet_numbers,
        next_master_case_number,
        next_master_append_row,
        set_header_value,
        col_letter,
        update_master_sheet_row,
        normalize_header,
        resolve_master_sheet_layout,
    )

    failure_context = failure_context if isinstance(failure_context, dict) else None
    target_sheet_name = ''

    def note_failure(*, phase: str, field_names=None, fields_checked: bool = False, detail: str = ''):
        if failure_context is None:
            return
        failure_context.update({
            'phase': phase,
            'sheet_tab': target_sheet_name,
            'field_names': sorted({str(value) for value in (field_names or []) if str(value).strip()}),
            'fields_checked': bool(fields_checked),
            'detail': str(detail or '')[:255],
        })

    group_config = _jawabu_group_config(farmer)

    if not group_config:
        logger.warning("No group configuration found for sync of farmer %s", farmer.id)
        note_failure(phase='configuration', detail='No Jawabu Master Data configuration is available.')
        return False

    workflow = getattr(group_config, 'workflow', None) or {}
    if not workflow.get('master_sync_enabled'):
        logger.info("Master sheet sync is disabled for group %s", group_config.group_id)
        note_failure(phase='configuration', detail='Jawabu Master Data sync is disabled.')
        return False

    sheet_id = str(workflow.get('master_sheet_id') or getattr(group_config, 'sheet_id', '') or '').strip()
    from core.services.requisition_partners import PARTNER_ECO, fulfillment_partner_for_farmer
    fulfillment_partner = fulfillment_partner_for_farmer(farmer)
    sheet_name = str(
        (workflow.get('eco_conserve_sheet_name') or 'Eco-conserve')
        if fulfillment_partner == PARTNER_ECO
        else (workflow.get('master_sheet_name') or 'Master Data')
    ).strip()
    target_sheet_name = sheet_name
    header_row = int(workflow.get('master_header_row') or 1)
    data_start_row = int(workflow.get('master_data_start_row') or header_row + 1)

    if not sheet_id or not sheet_name:
        logger.warning("Master sheet config incomplete for group %s", group_config.group_id)
        note_failure(phase='configuration', detail='The Master Data sheet destination is incomplete.')
        return False

    try:
        service = GoogleSheetsService.get_instance(sheet_id=sheet_id, sheet_name=sheet_name)
        if not service.is_available():
            logger.warning("Google Sheets service unavailable for master sync")
            unavailable = getattr(service, 'availability_failure', {}) or {}
            if failure_context is not None:
                failure_context['provider_status'] = unavailable.get('provider_status')
            note_failure(
                phase=unavailable.get('phase', 'connection'),
                detail=f'The {sheet_name} tab could not be opened. Check its name, spreadsheet access, and Google connection.',
            )
            return False
        sheet = service._sheet

        header_row, data_start_row, source_headers = resolve_master_sheet_layout(sheet, workflow)
        source_lookup = header_lookup_from_headers(source_headers)
        if not first_existing_header(source_lookup, ['No.']) or not first_existing_header(source_lookup, ['Customer Name']):
            note_failure(
                phase='schema', fields_checked=True,
                detail=f'{sheet_name} needs No. and Customer Name headers in configured row {header_row}; no case row was written.',
            )
            return False

        headers = ensure_master_system_headers(sheet, header_row, headers=source_headers)
        header_lookup = header_lookup_from_headers(headers)
        if not first_existing_header(header_lookup, ['No.']) or not first_existing_header(header_lookup, ['Customer Name']):
            logger.error('Master Data publication requires No. and Customer Name headers')
            note_failure(
                phase='schema', fields_checked=True,
                detail='Required Master Data headers No. and Customer Name are missing.',
            )
            return False
        # A corrected county/salesperson may change the destination after an
        # earlier publication. Never remove a row on a mutable identity match.
        other_sheet_name = str(
            (workflow.get('master_sheet_name') or 'Master Data')
            if fulfillment_partner == PARTNER_ECO
            else (workflow.get('eco_conserve_sheet_name') or 'Eco-conserve')
        ).strip()
        previous_sheet = None
        previous_row = 0
        previous_values = []
        previous_headers = []
        if other_sheet_name and other_sheet_name != sheet_name:
            previous_pointers = list(LiveSheetRecordChange.objects.filter(
                sheet_id=sheet_id, sheet_tab=other_sheet_name,
                record_key=str(farmer.pk), status='success',
            ).order_by('-created_at').values_list('row_number', flat=True)[:10])
            if previous_pointers:
                previous_service = GoogleSheetsService.get_instance(sheet_id=sheet_id, sheet_name=other_sheet_name)
                if not previous_service.is_available():
                    note_failure(phase='connection', detail=f'The previous {other_sheet_name} tab could not be opened for safe reassignment.')
                    return False
                previous_sheet = previous_service._sheet
                previous_headers = list(previous_sheet.row_values(header_row))
                previous_lookup = header_lookup_from_headers(previous_headers)
                for pointer in dict.fromkeys(previous_pointers):
                    candidate_values = list(previous_sheet.row_values(pointer))
                    if header_row_value(candidate_values, previous_lookup, 'Master Record ID').casefold() == str(farmer.pk).casefold():
                        previous_row = pointer
                        previous_values = candidate_values
                        break
                if previous_row:
                    unmapped = [
                        previous_headers[index] if index < len(previous_headers) else f'Column {index + 1}'
                        for index, value in enumerate(previous_values)
                        if str(value or '').strip() and (
                            index >= len(previous_headers)
                            or normalize_header(previous_headers[index]) not in header_lookup
                        )
                    ]
                    if unmapped:
                        note_failure(
                            phase='schema', field_names=unmapped, fields_checked=True,
                            detail=f'The former {other_sheet_name} row has fields missing from {sheet_name}; it was retained.',
                        )
                        return False
        # A successful publication already records the canonical row. Only
        # its exact immutable ID may use the fast pointer: a phone/ID match
        # can belong to another case and must be inspected before writing.
        candidate_rows = []
        candidate_rows.extend(LiveSheetRecordChange.objects.filter(
            sheet_id=sheet_id, sheet_tab=sheet_name, record_key=str(farmer.pk),
            status='success',
        ).order_by('-created_at').values_list('row_number', flat=True)[:3])
        if getattr(farmer, 'source_row_number', None):
            candidate_rows.append(farmer.source_row_number)

        row_number = 0
        row_values = None
        created_sheet_row = False
        rebound_owner_id = ''
        for candidate in dict.fromkeys(int(value) for value in candidate_rows if value):
            if candidate < data_start_row:
                continue
            candidate_values = list(sheet.row_values(candidate))
            if header_row_value(candidate_values, header_lookup, 'Master Record ID').casefold() == str(farmer.pk).casefold():
                row_number = candidate
                row_values = candidate_values
                break

        values = None
        if not row_number:
            from core.services.identifiers import validate_kenyan_national_id, normalize_kenyan_phone

            from core.services.sheet_columns import column_letter
            identity = [header_lookup[normalize_header(field)] for field in
                        ('Master Record ID', 'National ID', 'Primary Phone', 'Duplicate Key', 'Customer Name')
                        if normalize_header(field) in header_lookup]
            ranges = [f'{column_letter(i)}{data_start_row}:{column_letter(i)}' for i in identity]
            pages = sheet.batch_get(ranges, major_dimension='COLUMNS')
            values = [[] for _ in range(data_start_row - 1)]
            for column, page in zip(identity, pages, strict=True):
                for offset, value in enumerate(page[0] if page else [], data_start_row - 1):
                    if offset == len(values):
                        values.append([''] * len(headers))
                    values[offset][column - 1] = value
            rows = list(enumerate(values[data_start_row - 1:], start=data_start_row))
            incoming_id = validate_kenyan_national_id(farmer.national_id)
            incoming_phone = normalize_kenyan_phone(farmer.primary_phone)

            def row_id(row):
                return validate_kenyan_national_id(
                    header_row_value(row, header_lookup, 'National ID').lstrip("'")
                )

            def row_owner(row):
                return header_row_value(row, header_lookup, 'Master Record ID').lstrip("'")

            owned = [(number, row) for number, row in rows
                     if row_owner(row).casefold() == str(farmer.pk).casefold()]
            same_id = [(number, row) for number, row in rows
                       if incoming_id and row_id(row) == incoming_id]
            if len(owned) > 1 or (not owned and len(same_id) > 1):
                note_failure(phase='identity', detail=f'Multiple rows claim this case or National ID in {sheet_name}; identity review is required.')
                return False
            if owned:
                row_number, row_values = owned[0]
            elif same_id:
                row_number, row_values = same_id[0]
                rebound_owner_id = row_owner(row_values)
                other_case_with_id = JawabuFarmerMaster.objects.filter(
                    national_id=incoming_id,
                ).exclude(pk=farmer.pk).exists()
                if rebound_owner_id:
                    try:
                        owner_exists = JawabuFarmerMaster.objects.filter(pk=uuid.UUID(rebound_owner_id)).exists()
                    except (ValueError, AttributeError):
                        owner_exists = True
                else:
                    owner_exists = False
                if owner_exists or other_case_with_id:
                    note_failure(phase='identity', detail=f'The matching National ID belongs to another active case in {sheet_name}; identity review is required.')
                    return False
            else:
                # A shared/recycled phone or a stale duplicate key must not
                # make two customers share a Sheet row. An unidentified
                # matching row is ambiguous and needs human review.
                ambiguous = False
                for _, row in rows:
                    duplicate_match = bool(farmer.duplicate_key and header_row_value(row, header_lookup, 'Duplicate Key') == farmer.duplicate_key)
                    row_phone = normalize_kenyan_phone(header_row_value(row, header_lookup, 'Primary Phone'))
                    if (duplicate_match or (incoming_phone and row_phone == incoming_phone)) and not (
                        incoming_id and row_id(row) and row_id(row) != incoming_id
                    ):
                        ambiguous = True
                        break
                if ambiguous:
                    note_failure(phase='identity', detail=f'A matching row in {sheet_name} has no distinct National ID; identity review is required.')
                    return False
            if row_number:
                matched = sheet.row_values(row_number)
                if any((matched[i-1] if i <= len(matched) else '') != row_values[i-1] for i in identity):
                    note_failure(phase='verify', detail='The selected identity changed. Retry after review.')
                    return False
                row_values = list(matched)
        if not row_number:
            if existing_row_only:
                note_failure(phase='row_missing', detail=f'The previously published row is missing from {sheet_name}; no new row was appended. Review the register before retrying.')
                return False
            allocation_values = sheet.get_all_values(value_render_option='FORMULA')
            row_number = next_master_append_row(allocation_values, header_lookup, data_start_row)
            row_values = [''] * len(headers)
            set_header_value(row_values, header_lookup, 'No.', next_master_case_number(values, header_lookup, data_start_row))
            created_sheet_row = True

        # Get row values and pad if needed
        if row_values is None:
            row_values = list(values[row_number - 1]) if row_number - 1 < len(values) else []
        observed_row = [] if created_sheet_row else list(row_values)
        if len(row_values) < len(headers):
            row_values.extend([''] * (len(headers) - len(row_values)))
        existing_record_id = header_row_value(row_values, header_lookup, 'Master Record ID')
        if existing_record_id and existing_record_id.casefold() != str(farmer.pk).casefold() and existing_record_id != rebound_owner_id:
            note_failure(phase='identity', detail=f'A different case already owns the matching row in {sheet_name}; identity review is required.')
            return False

        moved_fields = {}
        if previous_row:
            previous_lookup = header_lookup_from_headers(previous_headers)
            for header in headers:
                if not str(header or '').strip() or normalize_header(header) in {
                    normalize_header('No.'), normalize_header('Last Updated At'),
                }:
                    continue
                old_value = header_row_value(previous_values, previous_lookup, header)
                index = header_lookup[normalize_header(header)] - 1
                if old_value and not str(row_values[index] or '').strip():
                    row_values[index] = old_value
                    moved_fields[header] = {'before': '', 'after': old_value}

        # Update pipeline fields
        now_text = timezone.localtime().strftime('%d-%m-%Y %H:%M')
        changes = dict(moved_fields)

        date_indexes, datetime_indexes = _project_master_changes(
            farmer, headers, header_lookup, row_values, changes, force_date_columns)

        # Sheets are outside the database transaction. Refuse to overwrite a
        # row that changed after identification, including an append target
        # occupied by a concurrent staff edit.
        current_row = sheet.row_values(row_number, value_render_option='FORMULA') if created_sheet_row else sheet.row_values(row_number)
        # Whole-sheet reads pad trailing blanks; individual row reads omit them.
        # Keep comparing every populated cell so genuine concurrent edits stop.
        if any(
            current != observed
            for current, observed in zip_longest(current_row, observed_row, fillvalue='')
        ):
            note_failure(phase='verify', detail=f'The selected {sheet_name} row changed before publication; retry after review.')
            return False

        if changes:
            set_header_value(row_values, header_lookup, 'Last Updated At', now_text)
            update_master_sheet_row(
                sheet,
                row_number,
                row_values,
                headers=headers, header_row=header_row,
                changed_headers=[*changes, 'Last Updated At', *(['No.'] if created_sheet_row
                                 and normalize_header('No.') in header_lookup else [])],
                date_indexes=date_indexes,
                datetime_indexes=datetime_indexes,
                deposit_indexes=master_hbg_deposit_column_indexes(headers),
            )
            # New rows already receive the next consecutive number. A full
            # sheet-wide repair here rereads the entire tab for every case in
            # a monthly upload and can overwhelm the Sheets API.

            # Create LiveSheetRecordChange audit entry
            LiveSheetRecordChange.objects.create(
                group_configuration=GroupSheetConfiguration.objects.filter(group_id=group_config.group_id).first(),
                group_id=group_config.group_id,
                sheet_id=sheet_id,
                sheet_tab=sheet_name,
                row_number=row_number,
                record_key=str(farmer.pk),
                action='create' if created_sheet_row else 'update',
                changed_by='portal:identity_rebind' if rebound_owner_id else 'portal',
                changes=changes,
                status='success',
            )
            logger.info("Synced farmer %s to master sheet row %s; changed fields: %s",
                        farmer.id, row_number, sorted(changes))
        else:
            # A previous attempt may have written the RAW row before the
            # typed-values batch failed. Reassert dates and money on retry.
            from core.services.jawabu_master import write_master_typed_cells
            write_master_typed_cells(
                sheet, [(row_number, row_values)], date_indexes, datetime_indexes,
                master_hbg_deposit_column_indexes(headers),
                headers=headers, header_row=header_row,
            )
        if previous_row:
            # Google Sheets is not transactional: confirm the destination and
            # re-check the source's immutable ID immediately before clearing.
            target_values = list(sheet.row_values(row_number))
            if header_row_value(target_values, header_lookup, 'Master Record ID').casefold() != str(farmer.pk).casefold():
                note_failure(phase='verify', detail=f'The case was not confirmed in {sheet_name}; the old row was retained.')
                return False
            previous_lookup = header_lookup_from_headers(previous_headers)
            current_previous = list(previous_sheet.row_values(previous_row))
            if header_row_value(current_previous, previous_lookup, 'Master Record ID').casefold() != str(farmer.pk).casefold():
                note_failure(phase='verify', detail=f'The former {other_sheet_name} row changed; it was not cleared.')
                return False
            width = max(len(previous_headers), len(current_previous))
            from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
            previous_columns = NamedColumns(previous_headers)
            previous_columns.validate_row(current_previous)
            assert_columns_unchanged(previous_sheet, previous_columns, header_row=header_row)
            previous_sheet.update(
                f'A{previous_row}:{col_letter(width)}{previous_row}',
                [[''] * width], value_input_option='RAW',
            )
            LiveSheetRecordChange.objects.create(
                group_configuration=GroupSheetConfiguration.objects.filter(group_id=group_config.group_id).first(),
                group_id=group_config.group_id, sheet_id=sheet_id,
                sheet_tab=other_sheet_name, row_number=previous_row,
                record_key=str(farmer.pk), action='delete', changed_by='portal',
                changes={'moved_to_tab': sheet_name, 'moved_to_row': row_number}, status='success',
            )
            repair_master_sheet_numbers(previous_sheet, previous_lookup, data_start_row)
            if not created_sheet_row:
                repair_master_sheet_numbers(sheet, header_lookup, data_start_row)
        return True
    except Exception as exc:
        # Retain only header labels, never before/after customer values. The
        # caller persists this context on its durable retry record.
        response = getattr(exc, 'response', None)
        provider_status = getattr(response, 'status_code', None) or getattr(exc, 'status_code', None)
        if failure_context is not None:
            try:
                failure_context['provider_status'] = int(provider_status) if provider_status else None
            except (TypeError, ValueError):
                failure_context['provider_status'] = None
        note_failure(
            phase='write' if 'changes' in locals() else 'read',
            field_names=(changes or {}).keys() if 'changes' in locals() else [],
            fields_checked='changes' in locals(),
            detail=f'Google Sheets did not complete the {sheet_name} update.',
        )
        logger.error("Failed to sync farmer %s to master sheet: %s", farmer.id, exc, exc_info=True)
        return False



@transaction.atomic
def create_portal_visit_lead(*, national_id, primary_phone, **case_values):
    """Retain the paired canonical identity/intake inside the caller's save."""
    from core.models import JawabuCustomer
    from core.services.identifiers import normalize_person_name_case
    for field in ('customer_name', 'lead_name', 'hb_sales_person'):
        if field in case_values:
            case_values[field] = normalize_person_name_case(case_values[field])
    if case_values.get('deposit_paid_hbg') is not None:
        from zoneinfo import ZoneInfo
        case_values['hb_deposit_date'] = timezone.localdate(timezone=ZoneInfo('Africa/Nairobi'))
    customer = JawabuCustomer.objects.create(national_id=national_id, primary_phone=primary_phone)
    return JawabuFarmerMaster.objects.create(
        customer=customer, national_id=national_id, primary_phone=primary_phone, **case_values,
    )


@transaction.atomic
def discard_uncompleted_portal_visit_lead(farmer_id, *, external_id: str) -> bool:
    """Remove only an untouched failed intake, never retained evidence or work.

    A competing completion or evidence save must win over failure cleanup.
    The exact request identity, initial revision and locked case are required.
    """
    from core.models import JawabuCustomer

    farmer = JawabuFarmerMaster.objects.select_for_update().filter(
        pk=farmer_id, external_id=external_id, workflow_revision=1,
        workflow_state=JawabuWorkflowState.JBL_VISIT, jbl_visit_date__isnull=True,
    ).first()
    if farmer is None or farmer.media_attachments.exists() or farmer.pipeline_events.exists():
        return False
    customer_id = farmer.customer_id
    farmer.delete()
    if customer_id:
        JawabuCustomer.objects.filter(pk=customer_id, applications__isnull=True).delete()
    return True


def _jawabu_group_config(farmer=None):
    """Return the enabled Jawabu workflow group config, if one exists."""
    from core.models import GroupSheetConfiguration
    from core.services.group_config import GroupConfig, GroupRegistry
    from core.services.jawabu import is_jawabu_workflow

    if farmer is not None:
        db_config = getattr(farmer, 'group_configuration', None)
        if db_config is not None:
            return GroupConfig(
                group_id=db_config.group_id, sheet_id=db_config.sheet_id,
                sheet_name=db_config.sheet_name or '', enabled=db_config.enabled,
                workflow=db_config.workflow,
            ) if db_config.enabled else None
        candidates = list(GroupSheetConfiguration.objects.filter(enabled=True).filter(
            Q(workflow__type__in=['jawabu', 'jawabu_homebiogas']) | Q(workflow__master_sync_enabled=True)
        )[:2])
        if len(candidates) > 1:
            return None  # A legacy unbound case must not borrow another group's destination.
        if candidates:
            db_config = candidates[0]
            return GroupConfig(group_id=db_config.group_id, sheet_id=db_config.sheet_id,
                               sheet_name=db_config.sheet_name or '', enabled=True, workflow=db_config.workflow)
        registry_candidates = [config for config in GroupRegistry.get_instance().list_groups().values()
                               if config.enabled and is_jawabu_workflow(config)]
        if len(registry_candidates) > 1:
            return None
        return registry_candidates[0] if registry_candidates else None

    for config in GroupRegistry.get_instance().list_groups().values():
        if is_jawabu_workflow(config):
            return config

    for db_config in GroupSheetConfiguration.objects.filter(enabled=True).order_by('group_id'):
        workflow = db_config.workflow or {}
        if workflow.get('type') in {'jawabu', 'jawabu_homebiogas'} or workflow.get('master_sync_enabled'):
            return GroupConfig(
                group_id=db_config.group_id,
                sheet_id=db_config.sheet_id,
                sheet_name=db_config.sheet_name or '',
                enabled=db_config.enabled,
                workflow=workflow,
            )
    return None


def _date_text(value) -> str:
    return value.strftime('%d-%m-%Y') if value else ''


def _datetime_text(value) -> str:
    return value.strftime('%d-%m-%Y %H:%M') if value else ''


def internal_order_projection_fields(farmer, *, record_id='', now_text=''):
    """One field plan for internal-order publication and its recovery preview."""
    from core.services.jawabu_validation import format_repayment_day
    from core.services.sheet_publication import aliases_for
    from core.services.portal_sheet_status import sheet_pipeline_status
    fields = {}

    def candidates(field_name, *fallback):
        return list(dict.fromkeys((*aliases_for('internal_order', field_name), *fallback)))

    def put(headers, value):
        if headers:
            fields[headers[0]] = (headers, _sheet_cell_value(value))

    put(candidates('order_record_id'), record_id)
    put(candidates('order_number'), farmer.order_number)
    put(candidates('requisition_date'), _date_text(farmer.requisition_date))
    put(candidates('hbg_visit_date'), _date_text(farmer.hbg_visit_date))
    put(candidates('jbl_visit_date'), _date_text(farmer.jbl_visit_date))
    put(candidates('customer_name'), display_name(farmer.customer_name))
    put(candidates('branch'), _smart_sheet_label(farmer.branch))
    put(candidates('system_branch'), _smart_sheet_label(farmer.system_branch))
    put(candidates('national_id'), farmer.national_id)
    put(candidates('primary_phone'), farmer.primary_phone)
    put(candidates('secondary_phone'), farmer.secondary_phone)
    put(candidates('county'), _smart_sheet_label(farmer.county))
    put(candidates('sub_county'), _smart_sheet_label(farmer.sub_county))
    put(candidates('ward'), _smart_sheet_label(farmer.ward))
    put(candidates('village'), _smart_sheet_label(farmer.village))
    put(candidates('landmark'), _smart_sheet_label(farmer.landmark or farmer.village))
    put(candidates('gps_link'), farmer.gps_link)
    put(candidates('latitude'), farmer.latitude)
    put(candidates('longitude'), farmer.longitude)
    put(candidates('jbl_officer'), display_name(farmer.jbl_officer))
    put(candidates('system_loan_officer'), _smart_sheet_label(farmer.system_loan_officer))
    put(candidates('hb_sales_person'), display_name(farmer.hb_sales_person))
    put(
        candidates('deposit_paid_hbg'),
        _canonical_hbg_deposit_for_sheet(farmer),
    )
    # LGF Balance from SysUp is not a Deposit / JBL receipt. Do not
    # overwrite a value maintained independently in the order Sheet.
    put(candidates('hbg_visit_comment'), farmer.comments)
    put(candidates('jbl_visit_comment'), _attributed_sheet_comment(farmer.jbl_visit_comment, farmer.jbl_visit_date, farmer.jbl_officer, 'JBL Officer'))
    put(candidates('current_pipeline_state'), _smart_sheet_label(sheet_pipeline_status(farmer)))
    put(candidates('credit_decision'), _smart_sheet_label(credit_decision_label(farmer)))
    put(candidates('imab_created'), _smart_sheet_label(farmer.imab_created))
    put(candidates('customer_no'), farmer.customer_no)
    put(candidates('repayment_date'), format_repayment_day(farmer.repayment_day or farmer.repayment_date).lower())
    put(candidates('repayment_tenor'), _smart_sheet_label(farmer.repayment_tenor))
    put(candidates('payment_product'), _smart_sheet_label(farmer.payment_product))
    put(candidates('payment_call_up_comment'), _attributed_sheet_comment(farmer.final_decision_comment, farmer.final_decided_at, farmer.final_decided_by, 'Head of Rural'))
    put(candidates('final_decision'), _smart_sheet_label(farmer.final_decision))
    put(candidates('jbl_media_urls'), farmer.jbl_media_urls)
    put(candidates('deferred_stage'), _smart_sheet_label(farmer.deferred_stage))
    put(candidates('deferred_until'), _date_text(farmer.deferred_until))
    put(candidates('final_decided_by'), _smart_sheet_label(farmer.final_decided_by))
    put(candidates('final_decided_at'), _datetime_text(farmer.final_decided_at))
    put(['Duplicate Key'], farmer.duplicate_key)
    put(['Last Updated At'], now_text)

    return fields


def project_order_changes(farmer, row_values, header_lookup, record_id, now_text):
    from core.services.jawabu_master import first_existing_header, normalize_header, set_header_value
    changes = {}

    def put(candidates: list[str], value):
        header = first_existing_header(header_lookup, candidates)
        if not header:
            return
        value = _sheet_cell_value(value)
        idx = header_lookup[normalize_header(header)] - 1
        current = row_values[idx] if 0 <= idx < len(row_values) else ''
        if str(current or '').strip() != str(value or '').strip():
            set_header_value(row_values, header_lookup, header, value)
            changes[header] = {'before': current, 'after': value}

    for field_headers, value in internal_order_projection_fields(farmer, record_id=record_id, now_text=now_text).values():
        put(field_headers, value)

    return changes


@guarded_publication
def sync_farmer_to_internal_order_sheet(farmer: JawabuFarmerMaster) -> bool:
    """
    Optionally sync the pipeline record to the separate internal Order Sheet.

    Master Data remains the source/pipeline register. This downstream sync is
    enabled per Jawabu workflow with internal_order_sync_enabled and writes to a
    separate spreadsheet so Head of Rural/order staff can filter the order view.
    JBL-side location/GPS fields on the farmer record are treated as the latest
    source and are allowed to overwrite older Master Data location values.
    """
    from portal_legacy.models import LegacyRow
    if LegacyRow.objects.filter(farmer=farmer, publication_ready=False).exists():
        return False
    from core.models import GroupSheetConfiguration, LiveSheetRecordChange
    from core.services.sheets import GoogleSheetsService
    from core.services.jawabu_master import (
        col_letter,
        first_existing_header,
        header_lookup_from_headers,
        master_date_column_indexes,
        master_datetime_column_indexes,
        master_hbg_deposit_column_indexes,
        normalize_header,
        set_header_value,
        update_master_sheet_row,
        write_master_typed_cells,
    )

    group_config = _jawabu_group_config(farmer)
    if not group_config:
        return False
    workflow = getattr(group_config, 'workflow', None) or {}
    if not workflow.get('internal_order_sync_enabled'):
        return False

    sheet_id = str(workflow.get('internal_order_sheet_id') or '').strip()
    sheet_name = str(workflow.get('internal_order_sheet_name') or 'Orders').strip()
    try:
        header_row = max(int(workflow.get('internal_order_header_row') or 2), 1)
    except (TypeError, ValueError):
        header_row = 2
    try:
        data_start_row = max(int(workflow.get('internal_order_data_start_row') or header_row + 1), header_row + 1)
    except (TypeError, ValueError):
        data_start_row = header_row + 1
    if not sheet_id or not sheet_name:
        logger.warning('Internal order sync enabled but sheet ID/tab is incomplete.')
        return False

    try:
        service = GoogleSheetsService.get_instance(sheet_id=sheet_id, sheet_name=sheet_name)
        if not service.is_available():
            logger.warning('Google Sheets service unavailable for internal order sync')
            return False
        sheet = service._sheet
        headers = list(sheet.row_values(header_row))
        header_lookup = header_lookup_from_headers(headers)
        record_keys = [
            str(value).strip() for value in (
                farmer.duplicate_key, farmer.national_id, farmer.primary_phone,
            ) if str(value or '').strip()
        ]
        candidate_rows = []
        if record_keys:
            candidate_rows = list(
                LiveSheetRecordChange.objects.filter(
                    sheet_id=sheet_id,
                    sheet_tab=sheet_name,
                    record_key__in=record_keys,
                ).order_by('-created_at').values_list('row_number', flat=True)[:3]
            )
        row_number = 0
        row_values = None
        for candidate in dict.fromkeys(int(value) for value in candidate_rows if value):
            if candidate < data_start_row:
                continue
            candidate_values = list(sheet.row_values(candidate))
            if _internal_order_row_matches(candidate_values, header_lookup, farmer):
                row_number = candidate
                row_values = candidate_values
                break

        values = None
        if not row_number:
            values = sheet.get_all_values()
            row_number = _find_internal_order_row(values, header_lookup, data_start_row, farmer)
        created = False
        if row_number:
            if row_values is None:
                row_values = list(values[row_number - 1]) if row_number - 1 < len(values) else []
        else:
            row_number = max(len(values) + 1, data_start_row)
            row_values = []
            created = True

        if len(row_values) < len(headers):
            row_values.extend([''] * (len(headers) - len(row_values)))

        current_record_id = _first_value(row_values, header_lookup, ['ORDER RECORD ID', 'Record ID'])
        if not current_record_id and values is None:
            # Older rows without their immutable record key need one safe
            # fallback scan before a new key can be allocated.
            values = sheet.get_all_values()
        record_id = current_record_id or _next_internal_order_record_id(values or [], header_lookup, workflow)
        now_text = timezone.localtime().strftime('%d-%m-%Y %H:%M')
        changes = project_order_changes(farmer, row_values, header_lookup, record_id, now_text)
        if changes:
            update_master_sheet_row(
                sheet, row_number, row_values,
                headers=headers, header_row=header_row,
                changed_headers=changes,
                date_indexes=master_date_column_indexes(headers),
                datetime_indexes=master_datetime_column_indexes(headers),
                deposit_indexes=master_hbg_deposit_column_indexes(headers),
            )
        else:
            write_master_typed_cells(
                sheet, [(row_number, row_values)], master_date_column_indexes(headers),
                master_datetime_column_indexes(headers), master_hbg_deposit_column_indexes(headers),
                headers=headers, header_row=header_row,
            )
        if not changes:
            return True
        LiveSheetRecordChange.objects.create(
            group_configuration=GroupSheetConfiguration.objects.filter(group_id=group_config.group_id).first(),
            group_id=group_config.group_id,
            sheet_id=sheet_id,
            sheet_tab=sheet_name,
            row_number=row_number,
            record_key=farmer.duplicate_key or farmer.national_id or farmer.primary_phone,
            action='create' if created else 'update',
            changed_by='portal',
            changes=changes,
            status='success',
        )
        logger.info('Synced farmer %s to internal order sheet row %s; changed fields: %s',
                    farmer.id, row_number, sorted(changes))
        return True
    except Exception as exc:
        logger.error('Failed to sync farmer %s to internal order sheet: %s', farmer.id, exc, exc_info=True)
        return False


def _find_internal_order_row(values: list[list[str]], header_lookup: dict[str, int], data_start_row: int, farmer: JawabuFarmerMaster) -> int:
    for row_number in range(data_start_row, len(values) + 1):
        row = values[row_number - 1]
        if _internal_order_row_matches(row, header_lookup, farmer):
            return row_number
    return 0


def _internal_order_row_matches(row: list[str], header_lookup: dict[str, int], farmer: JawabuFarmerMaster) -> bool:
    """Match one controlled internal-order row without downloading the tab."""
    national_id = str(farmer.national_id or '').strip()
    primary_phone = str(farmer.primary_phone or '').strip()
    duplicate_key = str(farmer.duplicate_key or '').strip()
    row_id = _first_value(row, header_lookup, ['ID NUMBER', 'National ID'])
    row_phone = _first_value(row, header_lookup, ['CONTACTS / PRIMARY', 'Primary Phone', 'First Phone Number'])
    row_duplicate = _first_value(row, header_lookup, ['Duplicate Key'])
    return bool(
        (duplicate_key and row_duplicate == duplicate_key)
        or (national_id and primary_phone and row_id == national_id and row_phone == primary_phone)
        or (national_id and row_id == national_id)
        or (primary_phone and row_phone == primary_phone)
    )


def _first_value(row_values: list, header_lookup: dict[str, int], candidates: list[str]) -> str:
    from core.services.jawabu_master import normalize_header
    for header in candidates:
        index = header_lookup.get(normalize_header(header), 0) - 1
        if 0 <= index < len(row_values):
            value = str(row_values[index] or '').strip()
            if value:
                return value
    return ''


def _next_internal_order_record_id(values: list[list[str]], header_lookup: dict[str, int], workflow: dict) -> str:
    import re
    from core.services.jawabu_master import normalize_header
    prefix = str(workflow.get('internal_order_record_id_prefix') or 'JBL').strip() or 'JBL'
    index = header_lookup.get(normalize_header('ORDER RECORD ID'), 0) - 1
    max_number = 0
    if index >= 0:
        pattern = re.compile(rf'^{re.escape(prefix)}-(\d+)$', re.IGNORECASE)
        for row in values:
            if index >= len(row):
                continue
            match = pattern.match(str(row[index] or '').strip())
            if match:
                max_number = max(max_number, int(match.group(1)))
    return f'{prefix}-{max_number + 1}'

def _notify_final_approved(farmer: JawabuFarmerMaster) -> None:
    """Notify the Telegram group when Head of Rural approves a record for order."""
    from django.conf import settings
    import requests

    # Find the group ID configured with jawabu workflow
    from core.services.group_config import GroupRegistry
    from core.services.jawabu import is_jawabu_workflow
    chat_id = None
    for config in GroupRegistry.get_instance().list_groups().values():
        if is_jawabu_workflow(config):
            chat_id = config.group_id
            break

    chat_id = chat_id or getattr(settings, 'TELEGRAM_DEFAULT_CHAT_ID', None)
    bot_token = getattr(settings, 'TELEGRAM_BOT_TOKEN', None)
    if not chat_id or not bot_token:
        return

    text = (
        "✅ Final decision approved\n\n"
        f"Farmer: {farmer.customer_name or 'Not provided'}\n"
        f"County: {farmer.county or 'Not provided'}\n\n"
        "The application has been approved and is ready for "
        "order batching in the Pipeline Portal."
    )
    url = f'https://api.telegram.org/bot{bot_token}/sendMessage'
    try:
        requests.post(
            url,
            data={'chat_id': chat_id, 'text': text},
            timeout=5,
        )
    except Exception as exc:
        logger.warning("Failed to send final approval notification to Telegram: %s", exc)
