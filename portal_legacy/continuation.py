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


def has_native_progress(farmer):
    return (
        bool(farmer.requisition_batch_id)
        or farmer.pipeline_events.filter(action__in=NATIVE_PROGRESS_ACTIONS).exists()
        or HomeBiogasAction.objects.filter(farmer=farmer).filter(
            Q(source_signoff__isnull=False) | Q(events__event_type__in=HB_PROGRESS_ACTIONS)
        ).exists()
    )
