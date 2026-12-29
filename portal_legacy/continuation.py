"""One explicit stage review before a legacy case's first native action."""
from django.db.models import Exists, OuterRef, Q

from core.models import JawabuFarmerMaster, JawabuPipelineEvent
from hb_operations.models import HomeBiogasAction
from .models import LegacyEvent, LegacyRow


CONFIRMATION_REQUIRED = 'Operations/IT must confirm this legacy case\'s current stage in Case History.'
NATIVE_PROGRESS_ACTIONS = (
    'jbl_visit_completed', 'jbl_outcome_recorded', 'credit_decision_recorded',
    'final_decision_recorded', 'order_assigned', 'reappraisal_restarted',
    'case_withdrawn', 'withdrawal_resumed',
)
HB_PROGRESS_ACTIONS = ('installation.progressed', 'commissioning.completed')


def unconfirmed_cases(queryset):
    origin = LegacyRow.objects.filter(farmer_id=OuterRef('pk'), committed_at__isnull=False)
    confirmed = LegacyEvent.objects.filter(row__farmer_id=OuterRef('pk'), action='stage_confirmed')
    native = JawabuPipelineEvent.objects.filter(farmer_id=OuterRef('pk'), action__in=NATIVE_PROGRESS_ACTIONS)
    hb_progress = HomeBiogasAction.objects.filter(farmer_id=OuterRef('pk')).filter(
        Q(source_signoff__isnull=False) | Q(events__event_type__in=HB_PROGRESS_ACTIONS))
    return queryset.filter(source='portal_legacy', requisition_batch__isnull=True).alias(
        _legacy_origin=Exists(origin), _legacy_stage_confirmed=Exists(confirmed),
        _legacy_native_progress=Exists(native), _legacy_hb_progress=Exists(hb_progress),
    ).filter(_legacy_origin=True, _legacy_stage_confirmed=False,
             _legacy_native_progress=False, _legacy_hb_progress=False)


def requires_confirmation(farmer):
    if farmer.source != 'portal_legacy' or farmer.requisition_batch_id:
        return False
    return unconfirmed_cases(JawabuFarmerMaster.objects.filter(pk=farmer.pk)).exists()


def direct_visit_allowed(farmer):
    """Only the visit action can adopt a clear imported pre-visit position."""
    from django.utils import timezone
    from core.models import ParsedInvoice
    from core.services.jawabu_validation import parse_business_date
    from payments.models import PaymentBatchCase
    from .updates import effective_values

    if farmer.source != 'portal_legacy' or farmer.status != 'active' or farmer.workflow_state != 'jbl_visit':
        return False
    intake = farmer.hbg_visit_date or parse_business_date(farmer.sign_date)
    if (not intake or intake > timezone.localdate()
            or farmer.requisition_batch_id or farmer.requisition_date or farmer.order_number
            or farmer.invoice_date or farmer.invoice_number or farmer.invoice_amount is not None
            or farmer.payment is not None or farmer.installation_status.strip() not in {'', '-'}
            or farmer.credit_decided_at or farmer.credit_decided_by or farmer.final_decided_at or farmer.final_decided_by):
        return False
    pending = {'', '-', 'pending', 'legacy'}
    if any(value.strip().lower() not in pending for value in (farmer.credit_decision, farmer.final_decision)):
        return False
    status = farmer.jbl_visit_status.strip().lower()
    awaiting = pending | {'awaiting jbl visit', 'awaiting visit', 'jbl to schedule visit', 'jawabu to schedule visit'}
    if status != 'rescheduled' and (farmer.jbl_visit_date or status not in awaiting):
        return False
    rows = farmer.legacy_records.filter(committed_at__isnull=False).prefetch_related('events')
    if not rows:
        return False
    for row in rows:
        values = effective_values(row)
        if any(values.get(key) not in ('', '-', None) for key in (
                'order_number', 'payment_number', 'invoice_number', 'invoice_date', 'requisition_date',
                'installation_date', 'installation_status', 'commissioning_date', 'commissioning_status')):
            return False
    return not (hasattr(farmer, 'homebiogas_action') or ParsedInvoice.objects.filter(matched_farmer=farmer).exists()
                or PaymentBatchCase.objects.filter(farmer=farmer).exists())


def has_native_progress(farmer):
    return (
        bool(farmer.requisition_batch_id)
        or farmer.pipeline_events.filter(action__in=NATIVE_PROGRESS_ACTIONS).exists()
        or HomeBiogasAction.objects.filter(farmer=farmer).filter(
            Q(source_signoff__isnull=False) | Q(events__event_type__in=HB_PROGRESS_ACTIONS)
        ).exists()
    )
