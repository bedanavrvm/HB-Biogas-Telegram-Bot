"""Calculate reminders from current Portal work, never stale escalation rows."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Prefetch
from core.models import JawabuFarmerMaster, JawabuApprovalRecord, RequisitionBatch
from core.services.business_calendar import active_holiday_dates
from core.services.jawabu_case360 import _tat_targets, calculate_case_tat
from core.services.jawabu_case_reference import display_case_reference
from core.services.jawabu_pipeline import current_workflow_state
from hb_operations.deposits import visit_deposit_error
from payments.models import PaymentBatchCase

NAIROBI = ZoneInfo('Africa/Nairobi')


def worklist(group, config, now):
    holidays = active_holiday_dates()
    targets = _tat_targets()
    unsigned = {str(pk) for ids in RequisitionBatch.objects.filter(group_configuration=group,
        status='generated').values_list('farmer_ids', flat=True) for pk in ids}
    approvals = JawabuApprovalRecord.objects.filter(payment_document__isnull=True,
        gate__in=['credit', 'final_review']).order_by('-decided_at', '-created_at')
    farmers = JawabuFarmerMaster.objects.filter(group_configuration=group, status='active').exclude(
        workflow_state__in=['withdrawn', 'rejected', 'deferred']).select_related('homebiogas_action', 'product', 'group_configuration').prefetch_related(
        'pipeline_events', 'homebiogas_action__events', Prefetch('approval_records', queryset=approvals))
    for farmer in farmers.order_by('pk').iterator(chunk_size=200):
        stage = current_workflow_state(farmer)
        action = getattr(farmer, 'homebiogas_action', None)
        if stage in ('withdrawn', 'rejected', 'deferred'):
            continue
        if stage == 'jbl_visit':
            if visit_deposit_error(farmer):
                yield farmer, stage, None, 'Awaiting deposit', ''
                continue
            if farmer.jbl_visit_status == 'Rescheduled':
                day = farmer.jbl_next_visit_date
                due = datetime.combine(day, time.min, NAIROBI) if day else None
                yield farmer, 'revisit', due, ('Scheduled revisit' if day else 'Missing revisit date'), ''
                continue
        if action:
            if action.installation_status == 'open':
                stage = 'installation'
            elif action.installation_status == 'installed' and action.commissioning_status == 'not_commissioned':
                stage = 'commissioning'
            else:
                continue
        elif stage == 'ordered':
            if str(farmer.pk) not in unsigned:
                continue
            stage = 'signed_order'
        if stage not in ('jbl_visit','credit','final_review','order','signed_order','installation','commissioning'):
            continue
        events = list(farmer.pipeline_events.all())
        hb = sorted(action.events.all(), key=lambda e: (e.created_at, e.pk)) if action else []
        tat = calculate_case_tat(farmer, now=now, events=events, targets=targets, holidays=holidays,
            hb_events=hb, approvals=list(farmer.approval_records.all()))
        clock = next((s for s in tat['stages'] if s['running']), None)
        due = None
        if clock and clock['target_seconds']:
            due = now + timedelta(seconds=clock['target_seconds'] - clock['elapsed_seconds'])
        transition = max((e for e in events if e.to_state and e.to_state != e.from_state),
                         key=lambda e: (e.occurred_at, e.created_at), default=None)
        returned = transition and transition.to_state == stage and transition.action == 'returned_for_rework'
        yield farmer, stage, due, ('Returned for correction' if returned else 'Awaiting action'), ''

    memberships = PaymentBatchCase.objects.filter(is_active=True, farmer__status='active',
        farmer__group_configuration=group, batch__group_configuration=group,
        batch__status__in=['in_review', 'awaiting_scan']).select_related('batch', 'farmer', 'farmer__product', 'farmer__group_configuration', 'review')
    for item in memberships.order_by('pk'):
        if item.batch.status == 'in_review' and getattr(getattr(item, 'review', None), 'decision', 'pending') != 'pending':
            continue
        stage = 'payment_review' if item.batch.status == 'in_review' else 'signed_payment'
        due = item.batch.updated_at + timedelta(minutes=config['finance_minutes'])
        yield item.farmer, stage, due, 'Awaiting action', str(item.batch_id)


def describe(item, config, now):
    farmer, stage, due, position, _ = item
    local = now.astimezone(NAIROBI)
    overdue = due and (due.date() < local.date() if stage == 'revisit' else due < now)
    ready = bool(overdue)
    timing = ''
    if overdue:
        timing = 'Overdue'
    elif stage == 'revisit' and due and due.date() == local.date():
        timing, ready = 'Due today', True
    elif stage != 'revisit' and due and config['warning_minutes'] and due <= now + timedelta(minutes=config['warning_minutes']):
        timing, ready = 'Approaching deadline', True
    elif not due and position != 'Awaiting deposit':
        timing = 'No active deadline'
    return dict(reference=display_case_reference(farmer), branch=farmer.branch, stage=stage,
                position=position, timing=timing, ready=ready,
                due=due.astimezone(NAIROBI).strftime('%d/%m/%Y' if stage == 'revisit' else '%d/%m/%Y %H:%M') if due else '',
                escalate=bool(overdue and now >= due + timedelta(minutes=config['manager_minutes'])))
