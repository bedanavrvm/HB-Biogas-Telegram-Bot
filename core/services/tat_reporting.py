"""Scoped, read-only TAT reporting and audited exports.

Timing semantics depend on the current workflow contract: an authoritative
stage stamp completes that stage and starts the next one. There is therefore
no separate pickup/handoff-lag measure. If the workflow later introduces a
distinct claimed or in-progress state, duration and handoff reporting must be
revisited against that new persisted timestamp rather than inferred here.
Admin corrections currently replace an authoritative completed stamp
immediately; there is no separate unresolved-correction lifecycle. Correction
rate therefore uses distinct completed case-stage actions as its denominator
and counts one or many correction events for that action once in its numerator.
"""

from __future__ import annotations

from core.services.presentation import display_name

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_CEILING
from io import BytesIO
import logging
from math import ceil, sqrt

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import (
    AccessGrant, GroupSheetConfiguration, TatTrackerCase, WorkflowTatDailyMetric,
    WorkflowTatMetricRebuildRequest, TatResponsibilityAssignment,
)
from core.services.tat_presentation import presentation_settings
from core.services.tat_configuration import GLOBAL_TAT_STAGES
from core.services.tat_tracker import (
    PRODUCTS,
    TAT_COMPLETED_STATUSES, TAT_NEGATIVE_OUTCOME_STATUSES,
    calculated_tat_seconds, canonical_tat_status, minutes_between,
    overall_tat_end, parse_iso_datetime, product_for_case,
    stage_target_minutes_for_case, tat_reporting_status,
    total_target_minutes_for_case,
)
from core.services.workflow_data_mode import operational_tat_cases


SORT_FIELDS = {
    'case_id', 'client_name', 'group', 'branch', 'product_label', 'status', 'current_stage',
    'responsible_role', 'created_at', 'finished_at', 'elapsed_minutes',
    'target_minutes', 'variance_minutes', 'sla_state',
}
TERMINAL = set(TAT_COMPLETED_STATUSES)
CHART_DIMENSIONS = frozenset({'stage', 'role', 'branch', 'product'})
CHART_METRICS = frozenset({
    'workload', 'sla_state', 'duration', 'target_usage', 'sla_met',
    'correction_rate', 'load_per_assignee',
})
HEATMAP_PAIRS = {
    'stage_branch': ('stage', 'branch'),
    'product_stage': ('product', 'stage'),
    'role_branch': ('role', 'branch'),
}
HEATMAP_METRICS = frozenset({'workload', 'sla_met', 'duration', 'target_usage'})
TARGET_REVIEW_SIGNAL_POLICY = {
    'confidence_level': 0.95,
    'wilson_z': 1.959963984540054,
    'systemic_min_samples': 20,
    'systemic_min_over_percent': 70,
    'systemic_wilson_lower_bound': 50,
    'cohort_min_samples': 10,
    'cohort_min_over_percent': 60,
    'cohort_coverage_percent': 60,
    'localized_min_samples': 10,
    'localized_min_over_percent': 70,
    'localized_wilson_lower_bound': 50,
}
FOCUSED_INSIGHTS = frozenset({
    'trend', 'backlog_age', 'sla_compliance', 'tat_percentiles',
    'stage_target', 'explorer', 'case_progression', 'heatmap', 'target_review_signals',
    'oldest_cases',
})
logger = logging.getLogger(__name__)
# A localized signal deliberately accepts fewer samples than the systemic
# signal: it prompts review of one directly inspectable scope and never makes
# an organization-wide claim or changes configuration.


def _scope_query(actor):
    if actor.is_active and actor.is_superuser:
        return Q()
    grants = AccessGrant.objects.filter(user=actor, workflow='tat_tracker', active=True).select_related('group_configuration')
    query = Q(pk__in=[])
    for grant in grants:
        part = Q()
        scoped = False
        if grant.group_configuration_id:
            part &= Q(group_id=str(grant.group_configuration.group_id))
            scoped = True
        if grant.branch:
            part &= Q(branch__iexact=grant.branch)
            scoped = True
        if grant.product:
            part &= Q(product_key__iexact=grant.product)
            scoped = True
        if not scoped:
            return Q()
        query |= part
    return query


def scoped_cases(actor):
    return operational_tat_cases(
        TatTrackerCase.objects.filter(is_deleted=False).filter(_scope_query(actor))
    ).select_related('product', 'product_version').prefetch_related('events')


def _parse_date(value, *, default):
    try:
        return date.fromisoformat(str(value or ''))
    except ValueError:
        return default


def _casefold_distinct_labels(values):
    """Return clean, deterministically sorted labels without casing duplicates."""
    labels = {}
    for value in values:
        candidate = ' '.join(str(value or '').split())
        if not candidate:
            continue
        key = candidate.casefold()
        existing = labels.get(key)
        # Prefer normal display casing over legacy all-upper/all-lower values.
        if existing is None or (
            (existing.isupper() or existing.islower())
            and not (candidate.isupper() or candidate.islower())
        ):
            labels[key] = candidate
    return sorted(labels.values(), key=str.casefold)


def _iso_local_date(value):
    parsed = datetime.fromisoformat(value)
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return timezone.localdate(parsed)


def _filters(payload):
    today = timezone.localdate()
    date_to = _parse_date(payload.get('date_to'), default=today)
    date_from = _parse_date(payload.get('date_from'), default=date_to - timedelta(days=29))
    mode = str(payload.get('date_mode') or 'custom')
    if mode in {'month', 'quarter', 'year'}:
        from core.services.report_periods import calendar_period
        date_from, date_to = calendar_period(mode, payload, today)
    elif mode == 'all':
        # Imported stage outcomes can predate the Django creation timestamp.
        # Any time must include them too, not start at the oldest local row.
        date_from = date.min
        date_to = today
    elif mode != 'custom':
        raise ValueError('Choose a valid report period.')
    if date_from > date_to:
        raise ValueError('Start date must be on or before end date.')
    if mode != 'all' and (date_to - date_from).days > 3652:
        raise ValueError('Choose a reporting period of 10 years or less.')
    granularity = str(payload.get('granularity') or 'month').lower()
    if granularity not in {'day', 'week', 'month', 'year'}:
        raise ValueError('Choose Day, Week, Month, or Year grouping.')
    bucket_estimate = {
        'day': (date_to - date_from).days + 1,
        'week': ceil(((date_to - date_from).days + 1) / 7),
        'month': (date_to.year - date_from.year) * 12 + date_to.month - date_from.month + 1,
        'year': date_to.year - date_from.year + 1,
    }[granularity]
    if bucket_estimate > 366 and mode != 'all':
        raise ValueError('This grouping would create more than 366 chart points. Choose a coarser time grouping.')
    chart_dimension = str(payload.get('chart_dimension') or 'stage').strip().lower()
    chart_metric = str(payload.get('chart_metric') or 'workload').strip().lower()
    heatmap_pair = str(payload.get('heatmap_pair') or 'stage_branch').strip().lower()
    heatmap_metric = str(payload.get('heatmap_metric') or 'sla_met').strip().lower()
    if chart_dimension not in CHART_DIMENSIONS:
        raise ValueError('Choose Stage, Role, Branch, or Product for the chart dimension.')
    if chart_metric not in CHART_METRICS:
        raise ValueError('The selected comparison metric is not supported.')
    if heatmap_pair not in HEATMAP_PAIRS:
        raise ValueError('The selected heatmap comparison is not supported.')
    if heatmap_metric not in HEATMAP_METRICS:
        raise ValueError('The selected heatmap metric is not supported.')
    status = canonical_tat_status(payload.get('status'))
    if status and status not in {'Active', 'Stalled', 'Declined', 'Disbursed'}:
        raise ValueError('Choose Active, Stalled, Declined, or Disbursed status.')
    drill = {key: str(payload.get(key) or '').strip() for key in ('drill_chart', 'drill_series', 'drill_bucket')}
    if any(drill.values()):
        if not all(drill.values()) or any(len(value) > 250 for value in drill.values()):
            raise ValueError('Choose a complete chart point.')
        if drill['drill_chart'] not in {'trend', 'backlog_age', 'sla_compliance', 'tat_percentiles', 'stage_target', 'explorer', 'case_progression'}:
            raise ValueError('Choose a supported chart.')
        if payload.get('heat_row') or payload.get('heat_column'):
            raise ValueError('Choose either a chart point or a heatmap cell.')
    return {
        **drill,
        'view': 'performance' if payload.get('view') == 'performance' else 'current',
        'group': str(payload.get('group') or '').strip(),
        'branch': str(payload.get('branch') or '').strip(),
        'product': str(payload.get('product') or '').strip(),
        'stage': str(payload.get('stage') or '').strip(),
        'role': str(payload.get('role') or '').strip().upper(),
        'status': status,
        'sla_state': str(payload.get('sla_state') or '').strip(),
        'search': str(payload.get('search') or '').strip(),
        'date_from': date_from, 'date_to': date_to, 'granularity': granularity, 'date_mode': mode,
        'chart_dimension': chart_dimension, 'chart_metric': chart_metric,
        'heatmap_pair': heatmap_pair, 'heatmap_metric': heatmap_metric,
        'heat_row': str(payload.get('heat_row') or '').strip(),
        'heat_column': str(payload.get('heat_column') or '').strip(),
    }


def _filtered_case_queryset(actor, filters):
    qs = scoped_cases(actor)
    if filters['group']:
        qs = qs.filter(group_id=filters['group'])
    if filters['branch']:
        qs = qs.filter(branch__iexact=filters['branch'])
    if filters['product']:
        qs = qs.filter(product_key__iexact=filters['product'])
    if filters['status'] == 'Declined':
        qs = qs.filter(status__in=TAT_NEGATIVE_OUTCOME_STATUSES)
    elif filters['status'] == 'Disbursed':
        qs = qs.filter(status='Disbursed')
    elif filters['status'] in {'Active', 'Stalled'}:
        qs = qs.exclude(status__in=TAT_COMPLETED_STATUSES)
    if filters['search']:
        term = filters['search']
        qs = qs.filter(Q(case_id__icontains=term) | Q(client_name__icontains=term) | Q(branch__icontains=term) | Q(product_label__icontains=term))
    return qs


def _filtered_cases(actor, filters):
    return list(_filtered_case_queryset(actor, filters))


class _ReportContext:
    """Request-local caches for exact, authorization-scoped report projections."""

    def __init__(self, actor, cases=(), *, include_people=False):
        self.actor = actor
        self.include_people = include_people
        settings = presentation_settings()
        self.near_target_ratio = Decimal(settings['near_target_percent']) / Decimal('100')
        self.presentation = settings
        self._configs = {}
        self._products = {}
        self._events = {}
        self._assignments = None
        self._group_ids = set()
        self.prime(cases)

    def prime(self, cases):
        cases = list(cases)
        group_ids = {str(case.group_id) for case in cases}
        missing = group_ids - set(self._configs)
        if missing:
            self._configs.update({
                str(config.group_id): config
                for config in GroupSheetConfiguration.objects.filter(group_id__in=missing)
            })
        self._group_ids.update(group_ids)
        for case in cases:
            # scoped_cases() prefetches events; list() consumes that cache without
            # issuing another query and gives deterministic first-event lookup.
            events = sorted(case.events.all(), key=lambda item: item.created_at)
            self._events[str(case.pk)] = events
        if self._assignments is not None and missing:
            self._assignments = None
        return cases

    def config(self, case):
        return self._configs.get(str(case.group_id))

    def product(self, case):
        snapshot = case.tat_configuration_snapshot or {}
        if snapshot.get('stages'):
            key = ('snapshot', str(case.product_version_id or ''), repr(snapshot))
        else:
            key = ('legacy', str(case.product_key or '').casefold())
        if key not in self._products:
            self._products[key] = product_for_case(case)
        return self._products[key]

    def events(self, case):
        return self._events.get(str(case.pk), [])

    def event(self, case, stage_key):
        return next((item for item in self.events(case) if item.stage_key == stage_key), None)

    def completed_at(self, case, stage):
        values = case.stage_values or {}
        timestamp = parse_iso_datetime(values.get(stage.auto_timestamp_key)) or parse_iso_datetime(values.get(stage.key))
        if timestamp:
            return timestamp
        if not stage.auto_timestamp_key or not values.get(stage.key) or not case.pk:
            return None
        event = self.event(case, stage.key)
        return event.created_at if event else None

    def next_action(self, case, product=None):
        if case.configuration_binding_status == TatTrackerCase.CONFIG_UNRESOLVED:
            return None
        if case.status in TERMINAL:
            return None
        product = product or self.product(case)
        for stage in product.stages:
            if not (case.stage_values or {}).get(stage.key):
                return stage
        return None

    def assignments(self):
        if self._assignments is None:
            self._assignments = list(
                TatResponsibilityAssignment.objects.filter(
                    group_configuration__group_id__in=self._group_ids,
                    active=True,
                ).select_related('group_configuration', 'primary_user')
            ) if self.include_people and self._group_ids else []
        return self._assignments

    def responsible_person(self, case, stage):
        matches = []
        for assignment in self.assignments():
            if str(assignment.group_configuration.group_id) != str(case.group_id):
                continue
            if assignment.branch.casefold() != str(case.branch or '').casefold():
                continue
            if assignment.role.casefold() != str(stage.role or '').casefold():
                continue
            if assignment.product_key and assignment.product_key.casefold() != str(case.product_key or '').casefold():
                continue
            if assignment.stage_key and assignment.stage_key != stage.key:
                continue
            matches.append(assignment)
        matches.sort(key=lambda item: (item.stage_key, item.product_key), reverse=True)
        assignment = matches[0] if matches else None
        if assignment and assignment.primary_user:
            return assignment.primary_user.get_full_name() or assignment.primary_user.get_username()
        return ''


def _case_target(case, product, stage=None, *, config=None):
    if stage is not None:
        config = config or GroupSheetConfiguration.objects.filter(group_id=case.group_id).first()
        return stage_target_minutes_for_case(case, (config.workflow if config else {}), product, stage)
    config = config or GroupSheetConfiguration.objects.filter(group_id=case.group_id).first()
    return total_target_minutes_for_case(case, (config.workflow if config else {}), product)


def _sla_state_for_minutes(elapsed, target, *, near_target_ratio=None):
    """Classify wall-clock minutes against the case's frozen stage target."""
    if target is None or target <= 0 or elapsed is None:
        return 'target_unavailable'
    if elapsed > target:
        return 'overdue'
    ratio = near_target_ratio
    if ratio is None:
        ratio = Decimal(presentation_settings()['near_target_percent']) / Decimal('100')
    return 'near_target' if elapsed >= target * ratio else 'within_target'


def _case_stage_tat(case, product, workflow, *, now, context):
    """Project every configured stage without exposing its source timestamps."""
    current_stage = context.next_action(case, product)
    previous = parse_iso_datetime((case.stage_values or {}).get('created'))
    values = {}
    columns = []
    for order, stage in enumerate(product.stages):
        completed_at = context.completed_at(case, stage)
        stage_end = completed_at
        if not stage_end and current_stage and current_stage.key == stage.key:
            stage_end = overall_tat_end(case, now=now)
        elapsed = minutes_between(previous, stage_end)
        target = stage_target_minutes_for_case(case, workflow, product, stage)
        values[stage.key] = {
            'minutes': float(elapsed) if elapsed is not None else None,
            'target_minutes': float(target) if target is not None else None,
            'sla_state': _sla_state_for_minutes(
                elapsed, target, near_target_ratio=context.near_target_ratio,
            ),
            'completed': bool(completed_at),
            'active': bool(current_stage and current_stage.key == stage.key),
        }
        columns.append({'key': stage.key, 'label': stage.label, 'order': order})
        if completed_at:
            previous = completed_at
    return values, columns


_LOAN_CYCLE_STAGE_POSITIONS = {
    stage['key']: index for index, stage in enumerate(GLOBAL_TAT_STAGES)
}
# Pre-governed cases used a different key for the same HOCC request step.
_LOAN_CYCLE_STAGE_POSITIONS['bm_tat_request'] = _LOAN_CYCLE_STAGE_POSITIONS['bm_hocc_request']


def _ordered_stage_columns(stage_lists):
    columns = {}
    for stages in stage_lists:
        for order, item in enumerate(stages):
            key = str(item.get('key') or '')
            if not key:
                continue
            candidate = {
                'key': key,
                'label': str(item.get('label') or key),
                'order': int(item.get('order', order)),
            }
            existing = columns.get(key)
            if existing is None or (candidate['label'].casefold(), candidate['order']) < (
                existing['label'].casefold(), existing['order']
            ):
                columns[key] = candidate
    return [
        {'key': item['key'], 'label': item['label']}
        for item in sorted(columns.values(), key=lambda item: (
            _LOAN_CYCLE_STAGE_POSITIONS.get(item['key'], len(_LOAN_CYCLE_STAGE_POSITIONS) + item['order']),
            item['key'] == 'bm_tat_request', item['label'].casefold(), item['key'],
        ))
    ]


def _stage_columns_for_rows(rows):
    return _ordered_stage_columns(row.get('_stage_columns', []) for row in rows)


def _stage_columns_for_case_scope(queryset):
    """Read stage metadata across the filtered scope without loading case events."""
    stage_lists = []
    configurations = queryset.order_by().values_list(
        'tat_configuration_snapshot', 'product_key',
    ).distinct()
    for snapshot, product_key in configurations.iterator(chunk_size=100):
        configured = snapshot.get('stages') if isinstance(snapshot, dict) else None
        if configured:
            stage_lists.append(configured)
        elif product_key in PRODUCTS:
            stage_lists.append([
                {'key': stage.key, 'label': stage.label, 'order': order}
                for order, stage in enumerate(PRODUCTS[product_key].stages)
            ])
    return _ordered_stage_columns(stage_lists)


def _current_stage_sort_position(row):
    key = str(row.get('current_stage_key') or '')
    if key in _LOAN_CYCLE_STAGE_POSITIONS:
        return _LOAN_CYCLE_STAGE_POSITIONS[key]
    return len(_LOAN_CYCLE_STAGE_POSITIONS) + next((
        item['order'] for item in row.get('_stage_columns', []) if item['key'] == key
    ), 1_000_000)


def _case_row(case, *, include_people=False, now=None, context=None):
    now = now or timezone.now()
    context = context or _ReportContext(None, [case], include_people=include_people)
    product = context.product(case)
    config = context.config(case)
    stage = context.next_action(case, product)
    display_stage = stage
    if display_stage is None:
        completed_stages = [item for item in product.stages if context.completed_at(case, item)]
        display_stage = completed_stages[-1] if completed_stages else None
    finished_at = overall_tat_end(case, now=case.updated_at) if case.status in TERMINAL else None
    stage_tat, stage_columns = _case_stage_tat(
        case, product, config.workflow if config else {}, now=now, context=context,
    )
    if stage:
        stage_detail = stage_tat.get(stage.key) or {}
        elapsed_value = stage_detail.get('minutes')
        elapsed = Decimal(str(elapsed_value)) if elapsed_value is not None else None
        target = _case_target(case, product, stage, config=config)
        role = stage.role
        stage_label = stage.label
    else:
        seconds = calculated_tat_seconds(case, now=finished_at or now)
        elapsed = Decimal(seconds) / Decimal('60') if seconds is not None else None
        target = _case_target(case, product, config=config)
        role = display_stage.role if display_stage else ''
        stage_label = display_stage.label if display_stage else (case.current_stage or ('Finished' if case.status in TERMINAL else ''))
    variance = elapsed - target if elapsed is not None and target is not None else None
    sla_state = (
        (stage_tat.get(stage.key) or {}).get('sla_state') if stage
        else _sla_state_for_minutes(
            elapsed, target, near_target_ratio=context.near_target_ratio,
        )
    )
    report_status = canonical_tat_status(case.status)
    if report_status not in {'Active', 'Stalled', 'Declined', 'Disbursed'}:
        report_status = 'Active'
    if report_status == 'Active' and sla_state == 'overdue':
        report_status = 'Stalled'
    row = {
        'case_id': case.case_id, 'client_name': display_name(case.client_name),
        'group': (config.display_name if config else '') or 'TAT Tracker',
        'branch': case.branch or '', 'product_label': case.product_label or case.product_key,
        'status': report_status, 'current_stage': stage_label, 'responsible_role': role,
        'current_stage_key': display_stage.key if display_stage else str(case.current_stage or ''),
        'created_at': case.created_at.isoformat(),
        'finished_at': finished_at.isoformat() if finished_at else '',
        'elapsed_minutes': float(elapsed) if elapsed is not None else None,
        'target_minutes': float(target) if target is not None else None,
        'variance_minutes': float(variance) if variance is not None else None,
        'sla_state': sla_state,
        'stage_tat': stage_tat,
        '_case_pk': str(case.pk),
        '_group_id': str(case.group_id), '_product_key': str(case.product_key or ''),
        '_stage_columns': stage_columns,
    }
    if include_people:
        if stage:
            row['responsible_person'] = context.responsible_person(case, stage)
        else:
            stage_key = display_stage.key if display_stage else case.current_stage
            event = context.event(case, stage_key)
            row['responsible_person'] = event.actor_name if event else ''
    return row


def _created_in_reporting_period(case, filters):
    created_date = timezone.localdate(case.created_at)
    return filters['date_from'] <= created_date <= filters['date_to']


def _finished_in_reporting_period(row, filters):
    if not row.get('finished_at'):
        return False
    finished_date = _iso_local_date(row['finished_at'])
    return filters['date_from'] <= finished_date <= filters['date_to']


def _eligible_rows(actor, filters, *, include_people=False, cases=None, context=None):
    if filters.get('drill_chart'):
        return _chart_selected_rows(actor, filters, include_people=include_people, cases=cases, context=context)
    if filters.get('heat_row') or filters.get('heat_column'):
        return _heatmap_selected_rows(actor, filters, include_people=include_people,
                                      cases=cases, context=context)
    rows = []
    action_filtered = bool(
        filters['view'] == 'performance'
        and (filters['stage'] or filters['role'] or filters['sla_state'])
    )
    case_list = list(cases) if cases is not None else _filtered_cases(actor, filters)
    context = context or _ReportContext(actor, case_list, include_people=include_people)
    context.prime(case_list)
    for case in case_list:
        row = _case_row(case, include_people=include_people, context=context)
        if filters['view'] == 'current' and case.status in TERMINAL:
            continue
        if filters['view'] == 'performance':
            if not action_filtered:
                if not (
                    _created_in_reporting_period(case, filters)
                    or _finished_in_reporting_period(row, filters)
                ):
                    continue
        if filters['view'] == 'performance' and (filters['stage'] or filters['role']):
            samples = _stage_samples([case], filters, include_people=include_people, context=context)
            if not samples:
                continue
            sample = samples[0]
            row.update(current_stage_key=sample['stage_key'], current_stage=sample['stage'], responsible_role=sample['role'], elapsed_minutes=sample['elapsed_minutes'], target_minutes=sample['target_minutes'], variance_minutes=sample['variance_minutes'], sla_state=sample['sla_state'])
            if include_people:
                row['responsible_person'] = sample['person']
        elif action_filtered:
            samples = _stage_samples([case], filters, include_people=include_people, context=context)
            if not samples:
                continue
            sample = samples[0]
            row.update(current_stage_key=sample['stage_key'], current_stage=sample['stage'], responsible_role=sample['role'], elapsed_minutes=sample['elapsed_minutes'], target_minutes=sample['target_minutes'], variance_minutes=sample['variance_minutes'], sla_state=sample['sla_state'])
            if include_people:
                row['responsible_person'] = sample['person']
        else:
            if filters['stage'] and filters['stage'].casefold() != str(row['current_stage_key']).casefold():
                continue
            if filters['role'] and row['responsible_role'].upper() != filters['role']:
                continue
        if filters['sla_state'] and row['sla_state'] != filters['sla_state']:
            continue
        if filters['status'] and row['status'] != filters['status']:
            continue
        rows.append(row)
    return rows


def _stage_samples(cases, filters, *, include_people=False, context=None):
    samples = []
    cases = list(cases)
    context = context or _ReportContext(None, cases, include_people=include_people)
    context.prime(cases)
    for case in cases:
        try:
            product = context.product(case)
        except ValueError:
            continue
        config = context.config(case)
        workflow = config.workflow if config else {}
        previous = parse_iso_datetime((case.stage_values or {}).get('created'))
        for stage_order, stage in enumerate(product.stages):
            completed = context.completed_at(case, stage)
            elapsed = minutes_between(previous, completed)
            if completed:
                previous = completed
            if filters['stage'] and stage.key.casefold() != filters['stage'].casefold():
                continue
            if filters['role'] and stage.role.upper() != filters['role']:
                continue
            if not completed:
                continue
            completed_date = timezone.localdate(completed)
            if not filters['date_from'] <= completed_date <= filters['date_to']:
                continue
            target = stage_target_minutes_for_case(case, workflow, product, stage)
            variance = elapsed - target if elapsed is not None and target is not None else None
            sla_state = _sla_state_for_minutes(
                elapsed, target, near_target_ratio=context.near_target_ratio,
            )
            if filters['sla_state'] and sla_state != filters['sla_state']:
                continue
            event = context.event(case, stage.key)
            samples.append({
                'case_id': case.case_id, 'stage_key': stage.key, 'stage': stage.label,
                '_case_pk': str(case.pk),
                '_stage_order': stage_order,
                'role': stage.role, 'person': event.actor_name if include_people and event else '',
                'person_user_id': str(event.actor_user_id or '') if include_people and event else '',
                'person_roles': str(event.actor_role or '') if include_people and event else '',
                'group_id': str(case.group_id), 'branch': str(case.branch or ''),
                'product_key': str(case.product_key or ''),
                'product': str(case.product_label or case.product_key or ''),
                'corrected': any(
                    item.stage_key == stage.key and item.source == 'admin_correction'
                    for item in context.events(case)
                ),
                'completed_at': completed.isoformat(),
                'elapsed_minutes': float(elapsed) if elapsed is not None else None,
                'target_minutes': float(target) if target is not None else None,
                'variance_minutes': float(variance) if variance is not None else None,
                'sla_state': sla_state,
            })
    return samples


def _percentile(values, percentile):
    values = sorted(Decimal(str(value)) for value in values if value is not None)
    if not values:
        return None
    index = max(0, ceil(len(values) * percentile) - 1)
    return float(values[index].quantize(Decimal('0.01')))


def _bucket_label(value, granularity):
    if granularity == 'day':
        return value.isoformat()
    if granularity == 'week':
        return (value - timedelta(days=value.weekday())).isoformat()
    if granularity == 'year':
        return date(value.year, 1, 1).isoformat()
    return date(value.year, value.month, 1).isoformat()


def _chart_payload(
    chart_id, title, basis, subtitle, labels, series, *, applied_filters,
    unavailable_filters=None, sample_count=0, excluded_count=0, exclusion_reason='',
    extras=None,
):
    payload = {
        'id': chart_id,
        'title': title,
        'basis': basis,
        'subtitle': subtitle,
        'applied_filters': sorted(set(applied_filters)),
        'unavailable_filters': sorted(set(unavailable_filters or [])),
        'sample_count': sample_count,
        'excluded_count': excluded_count,
        'exclusion_reason': exclusion_reason,
        'labels': list(labels),
        'series': list(series),
    }
    if extras:
        payload.update(extras)
    if chart_id in {'trend', 'sla_compliance', 'tat_percentiles'} and len(payload['labels']) > 366:
        raise ValueError('This grouping would create more than 366 chart points. Choose a coarser time grouping.')
    metric = payload.get('metric')
    if chart_id in {'tat_percentiles', 'case_progression'} or metric == 'duration':
        unit = 'minutes'
    elif chart_id in {'sla_compliance', 'stage_target'} or metric in {'target_usage', 'sla_met', 'correction_rate'}:
        unit = 'percent'
    elif metric == 'load_per_assignee':
        unit = 'cases_per_assignee'
    else:
        unit = 'actions' if 'completed' in basis and 'action' in basis else 'cases'
    payload['unit'] = unit
    if chart_id in {'trend', 'sla_compliance', 'tat_percentiles'}:
        default, allowed = 'line', ['line', 'bar']
    elif chart_id == 'explorer' and payload.get('metric') == 'sla_state':
        default, allowed = 'stacked_bar', ['stacked_bar', 'bar']
    else:
        default, allowed = 'bar', ['bar']
        if chart_id in {'case_progression', 'stage_target', 'explorer'}:
            allowed.append('line')
        if chart_id == 'backlog_age':
            allowed.extend(['doughnut', 'pie'])
    payload.update(default_type=default, allowed_types=allowed)
    historical = basis == 'daily_point_in_time_snapshots'
    payload['drilldown'] = {'available': not historical,
        'reason': 'Individual cases aren’t available for this historical total.' if historical else ''}
    payload['point_keys'] = list(payload['labels'])
    return payload


def _case_progression_chart(cases, filters, *, context):
    """Build an ordered per-stage duration chart when one case is isolated."""
    applied = [
        key for key in ('group', 'search', 'branch', 'product', 'status')
        if filters.get(key)
    ]
    matches = list(cases)
    if len(matches) != 1:
        message = (
            'No case matches these filters.'
            if not matches
            else f'{len(matches)} cases match. Search with the exact case reference to isolate one case.'
        )
        return _chart_payload(
            'case_progression', 'Case Stage Progression', 'single_case_stage_duration',
            message, [], [], applied_filters=applied, sample_count=0,
            extras={
                'selection_state': 'none' if not matches else 'multiple',
                'selection_message': message,
                'matched_case_count': len(matches),
                'axis_title': 'Time in stage',
            },
        )

    case = matches[0]
    row = _case_row(case, context=context)
    stages = row.get('_stage_columns') or []
    details = row.get('stage_tat') or {}
    labels = [stage['label'] for stage in stages]
    ordered_details = [details.get(stage['key']) or {} for stage in stages]
    actual = [item.get('minutes') for item in ordered_details]
    targets = [item.get('target_minutes') for item in ordered_details]
    sample_count = sum(value is not None for value in actual)
    subtitle = (
        f"{case.client_name or 'Unnamed client'} · {case.branch or 'No branch'} · "
        f"{case.product_label or case.product_key}. Completed stages and the live current stage are shown."
    )
    return _chart_payload(
        'case_progression', f'Case Stage Progression — {case.case_id}',
        'single_case_stage_duration', subtitle, labels,
        [
            _series('actual_minutes', 'Actual', actual),
            _series('target_minutes', 'Target', targets),
        ],
        applied_filters=applied, sample_count=sample_count,
        extras={
            'selection_state': 'single',
            'selection_message': '',
            'matched_case_count': 1,
            'case_id': case.case_id,
            'client_name': display_name(case.client_name),
            'axis_title': 'Time in stage',
            'stage_states': [item.get('sla_state') or 'target_unavailable' for item in ordered_details],
            'stage_statuses': [
                'current' if item.get('active') else ('completed' if item.get('completed') else 'not_started')
                for item in ordered_details
            ],
        },
    )


def _active_filter_names(filters, *, include_dates=True):
    names = [
        key for key in ('group', 'branch', 'product', 'stage', 'role', 'status', 'sla_state', 'search')
        if filters.get(key)
    ]
    if include_dates:
        names.extend(['date_range', 'granularity'])
    return names


_REPORT_SCOPE_FILTERS = (
    'search', 'branch', 'product', 'stage', 'role', 'status', 'sla_state',
)
_REPORT_DATE_FILTERS = ('date_from', 'date_to')
_REPORT_ALL_CONTROLS = _REPORT_SCOPE_FILTERS + _REPORT_DATE_FILTERS + (
    'granularity', 'chart_dimension', 'chart_metric', 'heatmap_pair', 'heatmap_metric',
)
_REPORT_CONTROL_ONLY_REASONS = {
    'chart_dimension': 'This control only configures Operational Comparison.',
    'chart_metric': 'This control only configures Operational Comparison.',
    'heatmap_pair': 'This control only configures the Operational Heatmap.',
    'heatmap_metric': 'This control only configures the Operational Heatmap.',
}


def _filter_guidance(
    *, applicable_filters, chart_controls=(), basis_changing_filters=(),
    unavailable_reasons=None, filter_notes=None,
):
    """Describe report-control behaviour using stable frontend field names."""
    applicable_filters = list(dict.fromkeys(applicable_filters))
    chart_controls = list(dict.fromkeys(chart_controls))
    basis_changing_filters = list(dict.fromkeys(basis_changing_filters))
    unavailable_reasons = dict(unavailable_reasons or {})
    used = set(applicable_filters) | set(chart_controls) | set(basis_changing_filters)
    for key in _REPORT_ALL_CONTROLS:
        if key not in used:
            unavailable_reasons.setdefault(
                key,
                _REPORT_CONTROL_ONLY_REASONS.get(key, 'This filter does not affect this insight.'),
            )
    return {
        'applicable_filters': applicable_filters,
        'chart_controls': chart_controls,
        'basis_changing_filters': basis_changing_filters,
        'unavailable_filters': [
            {'key': key, 'reason': reason}
            for key, reason in unavailable_reasons.items()
        ],
        'filter_notes': dict(filter_notes or {}),
    }


def _plain_filter_value(key, value):
    text = str(value or '').strip()
    if key == 'search':
        return f' search "{text}"'
    labels = {
        'branch': 'branch', 'product': 'product', 'stage': 'stage',
        'role': 'role', 'status': 'status', 'sla_state': 'SLA state',
    }
    shown = text.replace('_', ' ').title() if key in {'product', 'stage', 'sla_state'} else text
    return f' {labels[key]} {shown}'


def _chart_scope_note(payload, filters):
    """Explain the live filter scope without exposing calculation internals."""
    guidance = payload.get('filter_guidance') or {}
    applicable = set(guidance.get('applicable_filters') or [])
    narrowed = []
    if filters.get('group') and 'group' in applicable:
        narrowed.append(' selected TAT group')
    for key in ('search', 'branch', 'product', 'stage', 'role', 'status', 'sla_state'):
        if filters.get(key) and key in applicable:
            narrowed.append(_plain_filter_value(key, filters[key]))

    uses_period = bool({'date_from', 'date_to'} & applicable)
    if uses_period:
        start = filters['date_from'].strftime('%d %b %Y')
        end = filters['date_to'].strftime('%d %b %Y')
        base = f'records you are allowed to view from {start} to {end}'
    else:
        base = 'current cases you are allowed to view'
    if narrowed:
        base += ', filtered to' + ','.join(narrowed)
    else:
        base = 'all ' + base
    if 'granularity' in set(guidance.get('chart_controls') or []):
        base += f"; time points are grouped by {filters['granularity']}"
    return f'Scope: {base}.'


def _plain_language_chart_copy(payload, filters):
    """Return the operational question and a non-technical reading guide."""
    chart_id = payload.get('id') or ''
    basis = payload.get('basis') or ''
    metric = payload.get('metric') or ''
    dimension = str(payload.get('dimension') or '').replace('_', ' ')
    dimension_plural = {
        'stage': 'stages', 'role': 'roles', 'branch': 'branches',
        'product': 'products', 'person': 'people',
    }.get(dimension, dimension or 'groups')

    if chart_id == 'trend':
        if basis == 'daily_point_in_time_snapshots':
            return (
                'Is the workload becoming healthier or are more cases becoming stalled over time?',
                'Each point shows the last recorded queue size for that period. Active is work not yet overdue; Overdue is work past its target. Rising Overdue values mean delayed work is building up, not that more cases were reported.',
            )
        if basis == 'completed_stage_actions':
            return (
                'How many matching stage actions were completed in each period?',
                'Counts stages completed during each period, not new cases. One case can contribute several actions if more than one stage was completed.',
            )
        return (
            'How many cases entered and finished the workflow, and what outcomes did they reach?',
            'If Created is above Finished, unfinished work may be accumulating. Disbursed shows positive outcomes and Declined shows negative outcomes.',
        )
    if chart_id == 'case_progression':
        if payload.get('selection_state') != 'single':
            return (
                'Which single case should be analysed stage by stage?',
                'Search for one case reference to compare its stages. This graph needs a single case; broader comparisons are available in the other graphs.',
            )
        return (
            'Where did this case spend its time, and which stages took longer than their targets?',
            'Compare time spent at each stage with its target. Actual above Target means that stage ran late. An unfinished stage shows time spent so far, not its final duration.',
        )
    if chart_id == 'backlog_age':
        return (
            'How long have active cases been waiting in their current stage?',
            'Groups unfinished cases by time spent in their current stage, not time since the case was created. Larger older groups show where follow-up may be needed. Date filters do not apply.',
        )
    if chart_id == 'sla_compliance':
        subject = 'stage actions' if basis == 'completed_stage_actions' else 'finished cases'
        return (
            f'What percentage of matching {subject} met their target in each period?',
            f'The percentage of {subject} completed within their recorded time target. Higher is better. Completion dates decide the period; work without a target is excluded.',
        )
    if chart_id == 'tat_percentiles':
        subject = 'stage actions' if basis == 'completed_stage_duration' else 'finished cases'
        return (
            f'How long did a typical {subject[:-1]} take, and how slow were the longest-running 10%?',
            'Median is the middle completion time. P90 is the time within which 90% finished. A large gap shows that some work takes much longer. Uses completion dates and the units shown on the axis.',
        )
    if chart_id == 'stage_target':
        return (
            'Which stages used or exceeded the largest share of their allowed time?',
            '100% means all the allowed time was used. Below 100% is within target; above 100% is late. Each completed action uses its own recorded target. Median is typical; P90 covers 90% of completions.',
        )
    if chart_id in {'stage', 'role', 'person'}:
        label = {'stage': 'stage', 'role': 'responsible role', 'person': 'person'}[chart_id]
        if basis in {'completed_stage_actions', 'completed_action_performer'}:
            return (
                f'Which {label}s completed the most actions in the selected period?',
                'A larger value means more recorded actions were completed there. It shows where completed work was concentrated, not whether it was on time.',
            )
        if basis == 'created_cases_current_stage':
            return (
                f'Where are cases created in the selected period sitting now, grouped by {label}?',
                'A larger value means more of those cases currently sit with that stage, role, or person and may indicate a workload concentration.',
            )
        return (
            f'Where is the current workload concentrated by {label}?',
            'A larger value means more active cases currently sit there. Use the largest groups to identify where support or follow-up may be needed.',
        )
    if chart_id == 'explorer':
        if metric == 'workload':
            subject = 'completed actions' if basis == 'completed_stage_actions' else 'current cases'
            return (
                f'Which {dimension_plural} have the most {subject}?',
                f'Compare the number of {subject} across {dimension_plural}. Larger groups have more work, not necessarily slower work. Use a time-target measure to compare delays.',
            )
        if metric == 'sla_state':
            return (
                f'Which {dimension_plural} have work within target, near target, overdue, or missing a target?',
                'Splits current cases into within target, near target, overdue and no recorded target. Use the labels as well as the colours. This shows work waiting now, not completed work.',
            )
        if metric == 'duration':
            return (
                f'Which {dimension_plural} take longest to complete a stage?',
                'Compare the typical time with the slower-case time. High values or a wide gap identify groups where some cases are taking unusually long.',
            )
        if metric == 'target_usage':
            return (
                f'Which {dimension_plural} use the largest share of their stage targets?',
                'The 100% line is the allowed target. Values above it are late; values below it are within target. Higher values indicate greater delay pressure.',
            )
        if metric == 'sla_met':
            return (
                f'Which {dimension_plural} meet their targets most consistently?',
                'Higher percentages are better. Low values identify groups where completed work is frequently late.',
            )
        if metric == 'correction_rate':
            return (
                f'Which {dimension_plural} have the most recorded corrections?',
                'A high percentage can point to recurring data-entry or process-quality issues. It does not by itself mean staff performance is poor.',
            )
        return (
            f'Where are current cases heaviest for each configured assignee across {dimension_plural}?',
            'Divides current cases by the number of staff assigned to handle that work. A high value may mean more support is needed. It does not measure attendance or individual productivity.',
        )
    if chart_id == 'heatmap':
        rows = str(payload.get('row_dimension') or 'group').replace('_', ' ')
        columns = str(payload.get('column_dimension') or 'group').replace('_', ' ')
        stage_order_note = (
            ' Stages run from the earliest to the latest step in the configured loan cycle.'
            if payload.get('stage_order_basis') == 'configured_loan_cycle' else ''
        )
        if metric == 'workload':
            subject = 'completed actions' if basis == 'completed_stage_actions' else 'current cases'
            return (
                f'Where are the most {subject} concentrated across {rows} and {columns}?',
                f'Each cell counts {subject} for one {rows} and {columns} combination. Larger counts show more work, not worse performance. Select a cell to see the contributing cases.{stage_order_note}',
            )
        if metric == 'duration':
            return (
                f'Which {rows} and {columns} combinations take longest?',
                f'Each cell shows the median time for completed stages in that combination. Longer times can identify delays. Select a cell to see the contributing cases.{stage_order_note}',
            )
        if metric == 'target_usage':
            return (
                f'Which {rows} and {columns} combinations use or exceed the most target time?',
                f'100% means the full time target was used; above 100% is late and below 100% is within target. Each action is compared with its own recorded target.{stage_order_note}',
            )
        return (
            f'Which {rows} and {columns} combinations meet their targets most often?',
            f'Each cell shows the percentage of completed stages within target. Higher is better; stages without a recorded target are excluded. Select a cell to see its cases.{stage_order_note}',
        )
    if chart_id == 'target_review_signals':
        return (
            'Which stage targets or processes show a strong enough delay pattern to review?',
            'Highlights stages with repeated delays worth investigating. Check the supporting numbers before deciding whether the process or target needs attention. These suggestions never change targets automatically.',
        )
    if chart_id == 'oldest_cases':
        return (
            'Which active cases have waited the longest and may need attention first?',
            'Lists the ten cases that have waited longest in their current stage, not the oldest creation dates. Read the time-target status beside each case. Date filters do not apply.',
        )
    return (
        'What does this graph show for the selected records?',
        'Compare the values to find the largest differences, then use the filters to narrow the area that needs attention.',
    )


def _attach_plain_language_chart_explanations(common, charts, filters):
    payloads = list(charts.values())
    payloads.extend(
        common[key] for key in ('heatmap', 'target_review_signals', 'oldest_cases')
        if common.get(key)
    )
    for payload in payloads:
        question, interpretation = _plain_language_chart_copy(payload, filters)
        payload['question'] = question
        payload['interpretation'] = interpretation
        payload['scope_note'] = _chart_scope_note(payload, filters)
        # Preserve one readable field for older clients while current clients
        # render the structured question, interpretation, and scope separately.
        payload['subtitle'] = (
            f"Question: {question} How to read it: {interpretation} "
            f"{payload['scope_note']}"
        )


def _attach_report_filter_guidance(common, charts, filters):
    """Attach the authoritative filter-to-insight contract to every slide."""
    scope = list(_REPORT_SCOPE_FILTERS)
    dated_scope = scope + list(_REPORT_DATE_FILTERS)
    current_only_reasons = {
        'date_from': 'This insight shows the current workload, not a historical period.',
        'date_to': 'This insight shows the current workload, not a historical period.',
        'granularity': 'Time grouping only affects insights plotted over time.',
    }
    trend = charts.get('trend')
    if trend:
        trend['filter_guidance'] = _filter_guidance(
            applicable_filters=dated_scope,
            chart_controls=('granularity',),
            basis_changing_filters=(
                ('search', 'stage', 'role', 'status', 'sla_state')
                if filters['view'] == 'current' else ()
            ),
            filter_notes={
                key: 'Workload history is unavailable with this case-level filter. Clear it to view the trend.'
                for key in ('search', 'stage', 'role', 'status', 'sla_state')
            } if filters['view'] == 'current' else None,
        )
    backlog = charts.get('backlog_age')
    if backlog:
        backlog['filter_guidance'] = _filter_guidance(
            applicable_filters=scope,
            unavailable_reasons=current_only_reasons,
        )
    for key in ('sla_compliance', 'tat_percentiles', 'stage_target'):
        if charts.get(key):
            charts[key]['filter_guidance'] = _filter_guidance(
                applicable_filters=dated_scope,
                chart_controls=('granularity',) if key != 'stage_target' else (),
                unavailable_reasons=(
                    {'granularity': 'This comparison is grouped by stage rather than time.'}
                    if key == 'stage_target' else None
                ),
            )

    explorer = charts.get('explorer')
    if explorer:
        sample_based = filters['view'] == 'performance' or filters['chart_metric'] in {
            'duration', 'target_usage', 'sla_met', 'correction_rate',
        }
        explorer['filter_guidance'] = _filter_guidance(
            applicable_filters=dated_scope if sample_based else scope,
            chart_controls=('chart_dimension', 'chart_metric'),
            unavailable_reasons=None if sample_based else current_only_reasons,
        )

    progression = charts.get('case_progression')
    if progression:
        progression['filter_guidance'] = _filter_guidance(
            applicable_filters=('search', 'group', 'branch', 'product', 'status'),
            unavailable_reasons={
                'stage': 'Stage remains an axis value so the full case progression can be shown.',
                'role': 'Role does not change the selected case progression.',
                'sla_state': 'SLA state does not hide stages from a case progression.',
                'date_from': 'A case progression always shows the case from creation to its current or terminal stage.',
                'date_to': 'A case progression always shows the case from creation to its current or terminal stage.',
                'granularity': 'A case progression is ordered by workflow stage rather than calendar buckets.',
            },
        )

    heatmap = common.get('heatmap')
    if heatmap:
        sample_based = filters['view'] == 'performance' or filters['heatmap_metric'] != 'workload'
        heatmap['filter_guidance'] = _filter_guidance(
            applicable_filters=dated_scope if sample_based else scope,
            chart_controls=('heatmap_pair', 'heatmap_metric'),
            unavailable_reasons=None if sample_based else current_only_reasons,
        )

    signals = common.get('target_review_signals')
    if signals:
        signals['filter_guidance'] = _filter_guidance(
            applicable_filters=dated_scope,
            unavailable_reasons={
                'granularity': 'Review signals use the selected period but are not grouped over time.',
            },
            filter_notes={
                'branch': 'Changes the selected-scope result; the systemic baseline remains organization-wide.',
                'product': 'Changes the selected-scope result; the systemic baseline remains organization-wide.',
            },
        )
    oldest = common.get('oldest_cases')
    if oldest:
        oldest['filter_guidance'] = _filter_guidance(
            applicable_filters=scope,
            unavailable_reasons=current_only_reasons,
        )
    _attach_plain_language_chart_explanations(common, charts, filters)


def _series(key, label, values):
    return {'key': key, 'label': label, 'values': list(values)}


def _breakdown_chart(chart_id, title, basis, subtitle, rows, *, applied_filters, unavailable_filters=None):
    return _chart_payload(
        chart_id, title, basis, subtitle,
        [row['label'] for row in rows],
        [_series('count', 'Actions' if 'action' in basis else 'Cases', [row['count'] for row in rows])],
        applied_filters=applied_filters,
        unavailable_filters=unavailable_filters,
        sample_count=sum(row['count'] for row in rows),
    )


def _dimension_value(item, dimension, *, sample=False):
    keys = {
        'stage': 'stage' if sample else 'current_stage',
        'role': 'role' if sample else 'responsible_role',
        'branch': 'branch',
        'product': 'product' if sample else 'product_label',
    }
    return str(item.get(keys[dimension]) or 'Unassigned')


def _heatmap_dimension_labels(source, dimension, *, sample):
    """Order stage labels by their configured loan-cycle sequence.

    Order comes from each case's resolved (and, where applicable, frozen)
    product configuration. Alphabetical order is only a stable fallback for
    historical labels whose configuration has no usable position.
    """
    labels = {_dimension_value(item, dimension, sample=sample) for item in source}
    if dimension != 'stage':
        return sorted(labels)

    order_by_label = {}
    for item in source:
        label = _dimension_value(item, dimension, sample=sample)
        order = item.get('_stage_order') if sample else None
        stage_key = str(item.get('stage_key') if sample else item.get('current_stage_key') or '')
        if stage_key in _LOAN_CYCLE_STAGE_POSITIONS:
            order_by_label[label] = _LOAN_CYCLE_STAGE_POSITIONS[stage_key]
            continue
        if not sample:
            stage_key = str(item.get('current_stage_key') or '')
            for column in item.get('_stage_columns') or []:
                if str(column.get('key') or '') == stage_key:
                    order = column.get('order')
                    break
        try:
            order = int(order)
        except (TypeError, ValueError):
            continue
        current = order_by_label.get(label)
        if current is None or order < current:
            order_by_label[label] = order
    return sorted(
        labels,
        key=lambda label: (order_by_label.get(label, 1_000_000), label.casefold()),
    )


def _active_assignment_counts(rows, dimension):
    now = timezone.now()
    assignments = list(TatResponsibilityAssignment.objects.filter(
        active=True, effective_from__lte=now,
        group_configuration__group_id__in={row['_group_id'] for row in rows},
    ).filter(Q(effective_until__isnull=True) | Q(effective_until__gt=now)).select_related('group_configuration'))
    grouped_rows = defaultdict(list)
    for row in rows:
        grouped_rows[_dimension_value(row, dimension)].append(row)
    result = {}
    for label, cohort in grouped_rows.items():
        users = set()
        for assignment in assignments:
            for row in cohort:
                if str(assignment.group_configuration.group_id) != row['_group_id']:
                    continue
                if assignment.branch.casefold() != str(row.get('branch') or '').casefold():
                    continue
                if assignment.role.casefold() != str(row.get('responsible_role') or '').casefold():
                    continue
                if assignment.product_key and assignment.product_key.casefold() != row['_product_key'].casefold():
                    continue
                if assignment.stage_key and assignment.stage_key.casefold() != str(row.get('current_stage_key') or '').casefold():
                    continue
                users.add(assignment.primary_user_id)
                break
        result[label] = len(users)
    return result


def _comparison_explorer(rows, samples, filters):
    dimension = filters['chart_dimension']
    metric = filters['chart_metric']
    applied = _active_filter_names(filters)
    if metric == 'load_per_assignee' and filters['view'] == 'performance':
        return _chart_payload(
            'explorer', f'Cases per Configured Assignee by {dimension.title()}',
            'current_cases_per_distinct_configured_primary_assignee',
            'This is a current responsibility-coverage measure and is not available for historical performance.',
            [], [], applied_filters=applied, unavailable_filters=['performance_view'],
            extras={'dimension': dimension, 'metric': metric},
        )
    source_is_samples = filters['view'] == 'performance' or metric in {
        'duration', 'target_usage', 'sla_met', 'correction_rate',
    }
    if not source_is_samples:
        applied = _active_filter_names(filters, include_dates=False)
    source = samples if source_is_samples else rows
    grouped = defaultdict(list)
    for item in source:
        grouped[_dimension_value(item, dimension, sample=source_is_samples)].append(item)
    labels = (_heatmap_dimension_labels(source, 'stage', sample=source_is_samples)
              if dimension == 'stage' else sorted(grouped))
    excluded = 0
    extras = {'dimension': dimension, 'metric': metric}
    if metric == 'workload':
        values = [len(grouped[label]) for label in labels]
        basis = 'completed_stage_actions' if source_is_samples else 'current_workload'
        series = [_series('count', 'Actions' if source_is_samples else 'Cases', values)]
        subtitle = f"Showing {'completed actions' if source_is_samples else 'current cases'} by {dimension}."
    elif metric == 'sla_state':
        states = ('within_target', 'near_target', 'overdue', 'target_unavailable')
        state_labels = ('Within Target', 'Near Target', 'Overdue', 'Target Unavailable')
        series = [
            _series(state, label, [sum(item.get('sla_state') == state for item in grouped[key]) for key in labels])
            for state, label in zip(states, state_labels)
        ]
        basis = 'completed_stage_sla_state' if source_is_samples else 'current_sla_state'
        subtitle = f'Showing SLA-state composition by {dimension}.'
    elif metric == 'duration':
        series = [
            _series('median_minutes', 'Median', [_percentile([item.get('elapsed_minutes') for item in grouped[label]], .5) for label in labels]),
            _series('p90_minutes', 'P90', [_percentile([item.get('elapsed_minutes') for item in grouped[label]], .9) for label in labels]),
        ]
        extras['iqr_minutes'] = {
            label: {
                'q1': _percentile([item.get('elapsed_minutes') for item in grouped[label]], .25),
                'q3': _percentile([item.get('elapsed_minutes') for item in grouped[label]], .75),
            } for label in labels
        }
        basis = 'completed_stage_wall_clock_duration'
        subtitle = f'Showing exact completed-stage duration by {dimension}; IQR is available in details.'
    elif metric == 'target_usage':
        ratios = {}
        for label in labels:
            ratios[label] = []
            for item in grouped[label]:
                elapsed = item.get('elapsed_minutes'); target = item.get('target_minutes')
                if elapsed is None or target is None or target <= 0:
                    excluded += 1
                    continue
                ratios[label].append(float(elapsed) * 100 / float(target))
        labels = [label for label in labels if ratios[label]]
        series = [
            _series('median_percent', 'Median % of Target', [_percentile(ratios[label], .5) for label in labels]),
            _series('p90_percent', 'P90 % of Target', [_percentile(ratios[label], .9) for label in labels]),
        ]
        basis = 'completed_actions_percent_of_frozen_target'
        subtitle = f'Each action is normalized against its own frozen target before comparison by {dimension}.'
        extras.update(axis_title='% of target', reference_line=100)
    elif metric == 'sla_met':
        values = []
        for label in labels:
            valid = [item for item in grouped[label] if item.get('sla_state') != 'target_unavailable']
            excluded += len(grouped[label]) - len(valid)
            values.append(round(sum(item.get('sla_state') != 'overdue' for item in valid) * 100 / len(valid), 1) if valid else None)
        series = [_series('sla_met_percent', 'SLA Met %', values)]
        basis = 'completed_stage_sla_compliance'
        subtitle = f'Showing completed actions within target by {dimension}.'
        extras['axis_title'] = 'SLA met %'
    elif metric == 'correction_rate':
        series = [_series('correction_percent', 'Recorded Correction %', [
            round(sum(bool(item.get('corrected')) for item in grouped[label]) * 100 / len(grouped[label]), 1)
            if grouped[label] else None for label in labels
        ])]
        basis = 'distinct_completed_actions_with_recorded_admin_correction'
        subtitle = 'Each completed case-stage action counts once; repeated corrections do not increase the numerator.'
        extras['axis_title'] = 'Recorded correction %'
    else:
        assignment_counts = _active_assignment_counts(rows, dimension)
        values = [round(len(grouped[label]) / assignment_counts.get(label, 0), 2) if assignment_counts.get(label, 0) else None for label in labels]
        unassigned = sum(len(grouped[label]) for label in labels if not assignment_counts.get(label, 0))
        series = [_series('cases_per_assignee', 'Cases per Configured Assignee', values)]
        basis = 'current_cases_per_distinct_configured_primary_assignee'
        subtitle = 'Configured responsibility coverage only; this does not measure attendance or individual productivity.'
        extras.update(assignee_counts=assignment_counts, unassigned_case_count=unassigned)
    return _chart_payload(
        'explorer', f"{metric.replace('_', ' ').title()} by {dimension.title()}", basis, subtitle,
        labels, series, applied_filters=applied,
        unavailable_filters=(['date_range', 'granularity'] if not source_is_samples else []),
        sample_count=len(source), excluded_count=excluded,
        exclusion_reason='Target unavailable', extras=extras,
    )


def _chart_selected_rows(actor, filters, *, include_people=False, cases=None, context=None):
    """Resolve a chart's measurement cohort, never a numeric aggregate match.

    Reuse the authorized base scope and timestamp observations used by charts.
    Multiple contributing actions still produce only one row per case.
    """
    chart, series, bucket = (filters[key] for key in ('drill_chart', 'drill_series', 'drill_bucket'))
    base = {**filters, 'drill_chart': '', 'drill_series': '', 'drill_bucket': ''}
    case_list = list(cases) if cases is not None else _filtered_cases(actor, base)
    context = context or _ReportContext(actor, case_list, include_people=include_people)
    if base['status']:
        now = timezone.now()
        case_list = [case for case in case_list if tat_reporting_status(case,
            workflow=context.config(case).workflow if context.config(case) else {}, now=now) == base['status']]
    rows = _eligible_rows(actor, base, include_people=include_people, cases=case_list, context=context)
    samples = _stage_samples(case_list, base, include_people=include_people, context=context)
    action_filtered = bool(base['stage'] or base['role'] or base['sla_state'])
    allowed = {
        'backlog_age': {'cases'}, 'sla_compliance': {'sla_met_percent'},
        'tat_percentiles': {'median_minutes', 'p90_minutes'},
        'stage_target': {'median_percent', 'p90_percent'},
        'case_progression': {'actual_minutes', 'target_minutes'},
    }
    source = []
    if chart == 'explorer':
        spec = _comparison_explorer(rows, samples, base)
        allowed[chart] = {item['key'] for item in spec['series']}
        sample_based = base['view'] == 'performance' or base['chart_metric'] in {'duration', 'target_usage', 'sla_met', 'correction_rate'}
        source = [item for item in (samples if sample_based else rows)
                  if _dimension_value(item, base['chart_dimension'], sample=sample_based) == bucket]
        metric = base['chart_metric']
        if metric == 'sla_state':
            source = [item for item in source if item['sla_state'] == series]
        elif metric in {'duration', 'target_usage', 'sla_met'}:
            source = _heatmap_contributors(source, metric)
        elif metric == 'load_per_assignee' and not spec.get('assignee_counts', {}).get(bucket):
            source = []
    elif chart == 'trend':
        action_trend = (action_filtered if base['view'] == 'performance'
                        else bool(base['search'] or base['status'] or action_filtered))
        if base['view'] == 'current' and not action_trend:
            raise ValueError('Individual cases aren’t available for this historical total.')
        allowed[chart] = {'completed_actions'} if action_trend else {'created', 'disbursed', 'declined'}
        if action_trend:
            source = [item for item in samples if _bucket_label(_iso_local_date(item['completed_at']), base['granularity']) == bucket]
        elif series == 'created':
            selected = {str(case.pk) for case in case_list if _created_in_reporting_period(case, base)
                        and _bucket_label(timezone.localdate(case.created_at), base['granularity']) == bucket}
            source = [row for row in rows if row['_case_pk'] in selected]
        else:
            source = [row for row in rows if _finished_in_reporting_period(row, base)
                      and row['status'].lower() == series
                      and _bucket_label(_iso_local_date(row['finished_at']), base['granularity']) == bucket]
    elif chart in {'sla_compliance', 'tat_percentiles'}:
        if base['view'] != 'performance':
            raise ValueError('Choose a chart available in this report.')
        source = samples if action_filtered else [row for row in rows if _finished_in_reporting_period(row, base)]
        timestamp = 'completed_at' if action_filtered else 'finished_at'
        source = [item for item in source if item.get(timestamp)
                  and _bucket_label(_iso_local_date(item[timestamp]), base['granularity']) == bucket]
        source = _heatmap_contributors(source, 'sla_met' if chart == 'sla_compliance' else 'duration')
    elif chart == 'stage_target':
        if base['view'] != 'performance':
            raise ValueError('Choose a chart available in this report.')
        source = _heatmap_contributors([item for item in samples if item['stage'] == bucket], 'target_usage')
    elif chart == 'backlog_age':
        if base['view'] != 'current':
            raise ValueError('Choose a chart available in this report.')
        for row in rows:
            if row.get('elapsed_minutes') is None:
                continue
            days = max(0, row['elapsed_minutes'] / 1440)
            label = '0–1 day' if days < 1 else '1–3 days' if days < 3 else '3–7 days' if days < 7 else '7+ days'
            if label == bucket:
                source.append(row)
    elif chart == 'case_progression':
        spec = _case_progression_chart(case_list, base, context=context)
        if len(case_list) == 1 and bucket in spec['labels']:
            index = spec['labels'].index(bucket)
            values = next((item['values'] for item in spec['series'] if item['key'] == series), [])
            if index < len(values) and values[index] is not None:
                source = [_case_row(case_list[0], include_people=include_people, context=context)]
    if series not in allowed.get(chart, set()):
        raise ValueError('Choose a supported chart series.')
    selected = {item['_case_pk'] for item in source}
    return [_case_row(case, include_people=include_people, context=context)
            for case in case_list if str(case.pk) in selected]


def _heatmap_contributors(cohort, metric):
    """The same measurement cohort powers cell values, counts and drill-down."""
    if metric == 'workload':
        return cohort
    if metric == 'duration':
        return [item for item in cohort if item.get('elapsed_minutes') is not None]
    if metric == 'target_usage':
        return [item for item in cohort if item.get('elapsed_minutes') is not None
                and item.get('target_minutes') is not None and item['target_minutes'] > 0]
    return [item for item in cohort if item.get('sla_state') != 'target_unavailable']


def _heatmap_selected_rows(actor, filters, *, include_people=False, cases=None, context=None):
    if not filters.get('heat_row') or not filters.get('heat_column'):
        raise ValueError('Choose a complete heatmap cell.')
    cases = list(cases) if cases is not None else _filtered_cases(actor, filters)
    context = context or _ReportContext(actor, cases, include_people=include_people)
    context.prime(cases)
    base_filters = {**filters, 'heat_row': '', 'heat_column': ''}
    sample_based = filters['view'] == 'performance' or filters['heatmap_metric'] != 'workload'
    source = (_stage_samples(cases, base_filters, include_people=include_people, context=context)
              if sample_based else _eligible_rows(actor, base_filters, include_people=include_people,
                                                 cases=cases, context=context))
    row_dimension, column_dimension = HEATMAP_PAIRS[filters['heatmap_pair']]
    cohort = [item for item in source
              if _dimension_value(item, row_dimension, sample=sample_based) == filters['heat_row']
              and _dimension_value(item, column_dimension, sample=sample_based) == filters['heat_column']]
    selected = {item['_case_pk'] for item in _heatmap_contributors(cohort, filters['heatmap_metric'])}
    return [_case_row(case, include_people=include_people, context=context)
            for case in cases if str(case.pk) in selected]


def _heatmap_payload(rows, samples, filters):
    row_dimension, column_dimension = HEATMAP_PAIRS[filters['heatmap_pair']]
    metric = filters['heatmap_metric']
    sample_based = filters['view'] == 'performance' or metric != 'workload'
    source = samples if sample_based else rows
    grouped = defaultdict(list)
    for item in source:
        grouped[(
            _dimension_value(item, row_dimension, sample=sample_based),
            _dimension_value(item, column_dimension, sample=sample_based),
        )].append(item)
    row_labels = _heatmap_dimension_labels(
        source, row_dimension, sample=sample_based,
    )
    column_labels = _heatmap_dimension_labels(
        source, column_dimension, sample=sample_based,
    )
    cells = []
    total_excluded = 0
    for row_label in row_labels:
        for column_label in column_labels:
            cohort = grouped.get((row_label, column_label), [])
            excluded = 0
            if metric == 'workload':
                value = len(cohort)
            elif metric == 'duration':
                value = _percentile([item.get('elapsed_minutes') for item in cohort], .5)
                excluded = sum(item.get('elapsed_minutes') is None for item in cohort)
            elif metric == 'target_usage':
                ratios = []
                for item in cohort:
                    elapsed = item.get('elapsed_minutes'); target = item.get('target_minutes')
                    if elapsed is None or target is None or target <= 0:
                        excluded += 1
                    else:
                        ratios.append(float(elapsed) * 100 / float(target))
                value = _percentile(ratios, .5)
            else:
                valid = [item for item in cohort if item.get('sla_state') != 'target_unavailable']
                excluded = len(cohort) - len(valid)
                value = round(sum(item.get('sla_state') != 'overdue' for item in valid) * 100 / len(valid), 1) if valid else None
            total_excluded += excluded
            cells.append({
                'row': row_label, 'column': column_label, 'value': value,
                'sample_count': len(cohort) - excluded, 'excluded_count': excluded,
                'case_count': len({item.get('_case_pk', (item.get('group_id'), item.get('case_id')))
                                   for item in _heatmap_contributors(cohort, metric)}),
            })
    return {
        'id': 'heatmap', 'title': f'{row_dimension.title()} × {column_dimension.title()}',
        'basis': ('completed_stage_actions' if sample_based else 'current_workload'),
        'subtitle': f"Showing {metric.replace('_', ' ')} across two operational dimensions.",
        'applied_filters': _active_filter_names(filters, include_dates=sample_based),
        'unavailable_filters': ['date_range', 'granularity'] if not sample_based else [],
        'sample_count': len(source), 'excluded_count': total_excluded,
        'exclusion_reason': ('Duration unavailable' if metric == 'duration' else 'Target unavailable'), 'metric': metric,
        'row_dimension': row_dimension, 'column_dimension': column_dimension,
        'stage_order_basis': (
            'configured_loan_cycle'
            if 'stage' in {row_dimension, column_dimension} else ''
        ),
        'rows': row_labels, 'columns': column_labels, 'cells': cells,
    }


def _wilson_lower_percent(over_count, sample_count):
    if sample_count <= 0:
        return None
    z = TARGET_REVIEW_SIGNAL_POLICY['wilson_z']
    proportion = over_count / sample_count
    denominator = 1 + (z * z / sample_count)
    centre = proportion + (z * z / (2 * sample_count))
    margin = z * sqrt((proportion * (1 - proportion) / sample_count) + (z * z / (4 * sample_count * sample_count)))
    return round(((centre - margin) / denominator) * 100, 1)


def _target_stats(samples):
    valid = [item for item in samples if item.get('target_minutes') is not None and item.get('target_minutes') > 0]
    states = Counter(item.get('sla_state') for item in valid)
    count = len(valid); over = states['overdue']
    ratios = [float(item['elapsed_minutes']) * 100 / float(item['target_minutes']) for item in valid if item.get('elapsed_minutes') is not None]
    return {
        'valid_samples': count, 'within_count': states['within_target'],
        'near_count': states['near_target'], 'over_count': over,
        'within_percent': round(states['within_target'] * 100 / count, 1) if count else None,
        'near_percent': round(states['near_target'] * 100 / count, 1) if count else None,
        'over_percent': round(over * 100 / count, 1) if count else None,
        'target_unavailable_count': len(samples) - count,
        'wilson_lower_bound': _wilson_lower_percent(over, count),
        'median_percent_of_target': _percentile(ratios, .5),
        'p90_percent_of_target': _percentile(ratios, .9),
    }


def _target_review_signals(actor, filters, selected_samples, *, context=None):
    baseline_filters = dict(filters)
    for key in ('branch', 'product', 'search', 'status', 'role', 'sla_state'):
        baseline_filters[key] = ''
    baseline_cases = _filtered_cases(actor, baseline_filters)
    context = context or _ReportContext(actor, baseline_cases, include_people=False)
    context.prime(baseline_cases)
    baseline_samples = _stage_samples(
        baseline_cases, baseline_filters, include_people=False, context=context,
    )
    selected_by_key = defaultdict(list)
    for sample in selected_samples:
        selected_by_key[(sample['group_id'], sample['stage_key'])].append(sample)
    grouped = defaultdict(list)
    for sample in baseline_samples:
        grouped[(sample['group_id'], sample['stage_key'], sample['stage'])].append(sample)
    group_labels = dict(GroupSheetConfiguration.objects.filter(
        group_id__in={sample['group_id'] for sample in baseline_samples},
    ).values_list('group_id', 'display_name'))
    policy = TARGET_REVIEW_SIGNAL_POLICY
    results = []
    for (group_id, stage_key, stage_label), samples in sorted(grouped.items()):
        baseline = _target_stats(samples)
        cohorts = {}
        breadth_ok = False
        qualifying_details = []
        for dimension, field in (('branch', 'branch'), ('product', 'product')):
            dimension_groups = defaultdict(list)
            for sample in samples:
                dimension_groups[str(sample.get(field) or 'Unassigned')].append(sample)
            details = []
            for label, cohort_samples in sorted(dimension_groups.items()):
                stats = _target_stats(cohort_samples)
                qualifies = bool(
                    stats['valid_samples'] >= policy['cohort_min_samples']
                    and (stats['over_percent'] or 0) >= policy['cohort_min_over_percent']
                )
                details.append({'label': label, **stats, 'qualifies': qualifies})
            qualifying = [item for item in details if item['qualifies']]
            coverage = round(sum(item['valid_samples'] for item in qualifying) * 100 / baseline['valid_samples'], 1) if baseline['valid_samples'] else 0
            cohorts[dimension] = {'items': details, 'qualifying_count': len(qualifying), 'coverage_percent': coverage}
            if len(qualifying) >= 2 and coverage >= policy['cohort_coverage_percent']:
                breadth_ok = True
                qualifying_details.append(dimension)
        systemic = bool(
            baseline['valid_samples'] >= policy['systemic_min_samples']
            and (baseline['over_percent'] or 0) >= policy['systemic_min_over_percent']
            and (baseline['wilson_lower_bound'] or 0) > policy['systemic_wilson_lower_bound']
            and breadth_ok
        )
        localized = []
        if not systemic:
            for dimension, detail in cohorts.items():
                for cohort in detail['items']:
                    if (
                        cohort['valid_samples'] >= policy['localized_min_samples']
                        and (cohort['over_percent'] or 0) >= policy['localized_min_over_percent']
                        and (cohort['wilson_lower_bound'] or 0) > policy['localized_wilson_lower_bound']
                    ):
                        localized.append({'dimension': dimension, **cohort})
        selected = _target_stats(selected_by_key.get((group_id, stage_key), []))
        narrowed = bool(filters['branch'] or filters['product'])
        if narrowed and selected['valid_samples'] >= policy['localized_min_samples'] and (selected['over_percent'] or 0) >= policy['localized_min_over_percent'] and (selected['wilson_lower_bound'] or 0) > policy['localized_wilson_lower_bound']:
            classification = 'selected_scope_high'
            message = 'Many actions matching your filters finished late at this stage. Investigate this area before deciding whether the issue exists everywhere.'
        elif systemic:
            classification = 'review_recommended'
            message = 'Review recommended: most cases exceed target on this stage across multiple areas. Check whether the target is realistic or whether a shared process issue is causing delays.'
        elif localized:
            classification = 'localized_delay'
            first = localized[0]
            message = f"Delays are concentrated in {first['label']} at this stage; other areas do not show the same pattern."
        else:
            classification = 'none'; message = ''
        results.append({
            'group_id': group_id, 'group': group_labels.get(group_id) or 'TAT Tracker',
            'stage_key': stage_key, 'stage': stage_label,
            'signal_scope': 'authorized_group_date_baseline',
            'signal_policy': {key: value for key, value in policy.items() if key != 'wilson_z'},
            'baseline': baseline, 'selected_scope': selected,
            'baseline_systemic': systemic,
            'qualifying_cohorts': qualifying_details, 'cohorts': cohorts,
            'classification': classification, 'message': message,
        })
    return results


def report_summary(actor, payload, *, include_people=False):
    from core.services.tat_presentation import REPORT_PANEL_VIEWS
    filters = _filters(payload)
    # Point selection narrows the table/export, not the charts that produced it.
    filters.update(drill_chart='', drill_series='', drill_bucket='')
    focused = str(payload.get('response_mode') or '') == 'focused_v1'
    insight = str(payload.get('insight') or 'trend').strip().lower()
    if focused and insight not in FOCUSED_INSIGHTS:
        raise ValueError('The selected TAT report insight is not supported.')
    if focused and REPORT_PANEL_VIEWS.get(insight) != filters['view']:
        raise ValueError('Choose a chart available in this report tab.')
    if focused and insight == 'explorer' and filters['chart_metric'] not in {'workload', 'sla_state', 'load_per_assignee'}:
        raise ValueError('Choose a current-workload comparison metric.')
    include_overview = not focused or payload.get('include_overview') is not False
    include_options = not focused or payload.get('include_options') is not False
    # Keep legacy full responses compatible; focused screen requests have one
    # tab owner. Clients use the shared ownership metadata for all rendering.
    wants = lambda key: not focused or (REPORT_PANEL_VIEWS.get(key) == filters['view'] and insight == key)
    all_cases = _filtered_cases(actor, filters)
    scope_cases = list(scoped_cases(actor)) if include_options else []
    context_cases = list({case.pk: case for case in [*all_cases, *scope_cases]}.values())
    context = _ReportContext(actor, context_cases, include_people=include_people)
    if filters['status']:
        status_now = timezone.now()
        all_cases = [
            case for case in all_cases
            if tat_reporting_status(
                case,
                workflow=(context.config(case).workflow if context.config(case) else {}),
                now=status_now,
            ) == filters['status']
        ]
    rows = _eligible_rows(
        actor, filters, include_people=include_people, cases=all_cases, context=context,
    )
    stages = set(); roles = set(); stage_positions = {}
    for case in scope_cases:
        try:
            for index, stage in enumerate(context.product(case).stages):
                stages.add((stage.key, stage.label)); roles.add(stage.role)
                stage_positions[stage.key] = min(stage_positions.get(stage.key, index), index)
        except ValueError:
            continue
    options = {}
    if include_options:
        group_names = {
            group_id: config.display_name
            for group_id, config in context._configs.items()
        }
        options = {
            'groups': sorted({
                (case.group_id, group_names.get(str(case.group_id)) or 'TAT Tracker')
                for case in scope_cases
            }),
            'branches': _casefold_distinct_labels(case.branch for case in scope_cases),
            'products': sorted({(case.product_key, case.product_label or case.product_key) for case in scope_cases}),
            'stages': sorted(stages, key=lambda item: (
                stage_positions.get(item[0], 1_000_000), item[1].casefold(), item[0],
            )), 'roles': sorted(role for role in roles if role),
        }
    # Explorer, heatmap, target-review and correction-rate insights all use
    # the same exact timestamp-backed stage observations. Committing one stage
    # stamp starts the next stage; there is no inferred pickup timestamp.
    stage_samples = _stage_samples(
        all_cases, filters, include_people=include_people, context=context,
    )
    breakdown_rows = rows
    breakdown_basis = 'current_workload'
    if filters['view'] == 'performance':
        breakdown_basis = 'completed_stage_actions'
        breakdown_rows = []
    breakdown_samples = stage_samples if filters['view'] == 'performance' else []
    by_stage = Counter(
        (item['stage'] for item in breakdown_samples)
        if breakdown_samples else (row['current_stage'] or 'Unassigned' for row in breakdown_rows)
    )
    by_role = Counter(
        (item['role'] or 'Unassigned' for item in breakdown_samples)
        if breakdown_samples else (row['responsible_role'] or 'Unassigned' for row in breakdown_rows)
    )
    freshness = {}
    if include_overview:
        latest_metrics = WorkflowTatDailyMetric.objects.filter(
            workflow='tat_tracker', metric_grain='current_leaf',
        ).filter(_metric_scope_q(actor))
        latest_metrics = _filter_metric_queryset(latest_metrics, filters)
        latest = latest_metrics.order_by('-metric_date').first()
        earliest = latest_metrics.order_by('metric_date').first()
        scoped_case_ids = scoped_cases(actor).values_list('pk', flat=True)
        scoped_rebuilds = WorkflowTatMetricRebuildRequest.objects.filter(
            Q(case__isnull=True) | Q(case_id__in=scoped_case_ids),
        )
        pending_rebuilds = scoped_rebuilds.filter(status__in=['pending', 'processing']).count()
        failed_rebuilds = scoped_rebuilds.filter(status='failed', attempts__gte=3).count()
        freshness = {
            'latest_snapshot': latest.metric_date.isoformat() if latest else '',
            'earliest_snapshot': earliest.metric_date.isoformat() if earliest else '',
            'pending_rebuilds': pending_rebuilds,
            'failed_rebuilds': failed_rebuilds,
            'near_target_percent': context.presentation['near_target_percent'],
            'presentation_revision': context.presentation['revision'],
        }
    common = {
        'view': filters['view'],
        'by_stage': [{'label': key, 'count': by_stage[key]} for key in _heatmap_dimension_labels(
            breakdown_samples if breakdown_samples else breakdown_rows, 'stage', sample=bool(breakdown_samples)
        )],
        'by_role': [{'label': key, 'count': value} for key, value in by_role.most_common()],
        'breakdown_basis': breakdown_basis,
    }
    if include_options:
        common['filters'] = options
    if include_overview:
        common['freshness'] = freshness
    charts = {}
    active_filters = _active_filter_names(filters)
    live_filters = _active_filter_names(filters, include_dates=False)
    live_unavailable = ['date_range', 'granularity']
    if filters['view'] == 'current':
        states = Counter(row['sla_state'] for row in rows)
        statuses = Counter(row['status'] for row in rows)
        if include_overview:
            common['metrics'] = {
                'active': statuses['Active'], 'within_target': states['within_target'],
                'near_target': states['near_target'],
                'overdue': states['overdue'],
                'stalled': statuses['Stalled'],
                'target_unavailable': states['target_unavailable'],
            }
        action_trend = bool(filters['search'] or filters['status'] or filters['stage'] or filters['role'] or filters['sla_state'])
        if wants('trend') and action_trend:
            common['trend'] = []
            common['trend_notice'] = 'Clear case-level filters to view workload history.'
            charts['trend'] = _chart_payload(
                'trend', 'Workload over Time', 'daily_point_in_time_snapshots',
                'Workload history cannot apply case-level filters. Clear those filters to view it.',
                [], [], applied_filters=active_filters, sample_count=0,
                extras={'selection_message': common['trend_notice'], 'drilldown': {
                    'available': False, 'reason': 'Individual cases are unavailable for aggregate workload history.'}},
            )
        elif wants('trend'):
            daily = WorkflowTatDailyMetric.objects.filter(
                workflow='tat_tracker', metric_grain='current_leaf',
                metric_date__range=(filters['date_from'], filters['date_to']),
            ).filter(_metric_scope_q(actor))
            daily = _filter_metric_queryset(daily, filters)
            daily_totals = defaultdict(lambda: Counter())
            for item in daily:
                daily_totals[item.metric_date]['active'] += item.active_count
                daily_totals[item.metric_date]['near_target'] += item.near_target_count
                daily_totals[item.metric_date]['overdue'] += item.overdue_count
            # Workload is a point-in-time measure. For coarser grouping use
            # the latest available snapshot in each bucket, never a sum of
            # daily balances (which would inflate the apparent queue).
            trend = {}
            for metric_date, values in sorted(daily_totals.items()):
                trend[_bucket_label(metric_date, filters['granularity'])] = values
            common['trend'] = [{'label': key, **dict(value)} for key, value in sorted(trend.items())]
            charts['trend'] = _chart_payload(
                'trend', 'Workload over Time', 'daily_point_in_time_snapshots',
                'Showing the latest reliable point-in-time workload snapshot in each period.',
                [item['label'] for item in common['trend']],
                [
                    _series('active', 'Active', [max(item.get('active', 0) - item.get('overdue', 0), 0) for item in common['trend']]),
                    _series('stalled', 'Overdue', [item.get('overdue', 0) for item in common['trend']]),
                ],
                applied_filters=active_filters, sample_count=sum(item.get('active', 0) for item in common['trend']),
            )

        backlog = Counter()
        for row in rows:
            minutes = row.get('elapsed_minutes')
            if minutes is None:
                continue
            days = max(0, float(minutes) / 1440)
            bucket = '0–1 day' if days < 1 else ('1–3 days' if days < 3 else ('3–7 days' if days < 7 else '7+ days'))
            backlog[bucket] += 1
        backlog_labels = ['0–1 day', '1–3 days', '3–7 days', '7+ days']
        charts['backlog_age'] = _chart_payload(
            'backlog_age', 'Current-stage Backlog Age', 'current_stage_wall_clock_age',
            'Showing how long active cases have remained in their current stage.',
            backlog_labels, [_series('cases', 'Cases', [backlog[label] for label in backlog_labels])],
            applied_filters=live_filters, unavailable_filters=live_unavailable,
            sample_count=sum(backlog.values()),
        )
    else:
        action_filtered = bool(filters['stage'] or filters['role'] or filters['sla_state'])
        terminal_rows = rows if action_filtered else [
            row for row in rows if _finished_in_reporting_period(row, filters)
        ]
        metric_rows = stage_samples if action_filtered else terminal_rows
        elapsed = [row['elapsed_minutes'] for row in metric_rows]
        valid = [row for row in metric_rows if row['sla_state'] != 'target_unavailable']
        met = sum(row['sla_state'] != 'overdue' for row in valid)
        outcomes = Counter(row['status'] for row in terminal_rows)
        created_cases = [case for case in all_cases if _created_in_reporting_period(case, filters)]
        created = len({sample['case_id'] for sample in stage_samples}) if action_filtered else len(created_cases)
        if include_overview:
            common['metrics'] = {
                'created': created, 'finished': len(stage_samples) if action_filtered else len(terminal_rows), 'disbursed': outcomes['Disbursed'],
                'declined': outcomes['Declined'],
                'sla_met': met, 'sla_sample': len(valid),
                'sla_met_percent': round((met * 100 / len(valid)), 1) if valid else None,
                'median_tat_minutes': _percentile(elapsed, .5), 'p90_tat_minutes': _percentile(elapsed, .9),
                'target_unavailable': len(metric_rows) - len(valid),
            }
            common['metric_basis'] = 'completed_stage_actions' if action_filtered else 'finished_cases'
        trend = defaultdict(lambda: Counter())
        if action_filtered:
            for sample in stage_samples:
                completed_date = _iso_local_date(sample['completed_at'])
                trend[_bucket_label(completed_date, filters['granularity'])]['completed_actions'] += 1
        else:
            for case in created_cases:
                trend[_bucket_label(timezone.localdate(case.created_at), filters['granularity'])]['created'] += 1
            for row in terminal_rows:
                finished_date = _iso_local_date(row['finished_at'])
                bucket = trend[_bucket_label(finished_date, filters['granularity'])]
                bucket['finished'] += 1
                bucket['disbursed'] += int(row['status'] == 'Disbursed')
                bucket['declined'] += int(row['status'] == 'Declined')
                if row['sla_state'] != 'target_unavailable':
                    bucket['sla_sample'] += 1
                    bucket['sla_met'] += int(row['sla_state'] != 'overdue')
        common['trend'] = [
            {'label': key, **dict(value), 'sla_met_percent': round(value['sla_met'] * 100 / value['sla_sample'], 1) if value['sla_sample'] else None}
            for key, value in sorted(trend.items())
        ]
        if action_filtered:
            charts['trend'] = _chart_payload(
                'trend', 'Completed Actions over Time', 'completed_stage_actions',
                'Showing completed actions that match the selected Stage, Role, and SLA filters.',
                [item['label'] for item in common['trend']],
                [_series('completed_actions', 'Completed Actions', [item.get('completed_actions', 0) for item in common['trend']])],
                applied_filters=active_filters, sample_count=len(stage_samples),
            )
        else:
            charts['trend'] = _chart_payload(
                'trend', 'Cases and Outcomes over Time', 'case_creation_and_terminal_outcomes',
                'Showing case creation and final workflow outcomes for the selected period.',
                [item['label'] for item in common['trend']],
                [
                    _series('created', 'Created', [item.get('created', 0) for item in common['trend']]),
                    _series('disbursed', 'Disbursed', [item.get('disbursed', 0) for item in common['trend']]),
                    _series('declined', 'Declined', [item.get('declined', 0) for item in common['trend']]),
                ],
                applied_filters=active_filters, sample_count=len(created_cases) + len(terminal_rows),
            )

        sla_source = stage_samples if action_filtered else terminal_rows
        sla_buckets = defaultdict(lambda: Counter())
        duration_buckets = defaultdict(list)
        for item in sla_source:
            timestamp = item.get('completed_at') if action_filtered else item.get('finished_at')
            if not timestamp:
                continue
            label = _bucket_label(_iso_local_date(timestamp), filters['granularity'])
            if item.get('sla_state') != 'target_unavailable':
                sla_buckets[label]['sample'] += 1
                sla_buckets[label]['met'] += int(item.get('sla_state') != 'overdue')
            if item.get('elapsed_minutes') is not None:
                duration_buckets[label].append(item['elapsed_minutes'])
        time_labels = sorted(set(sla_buckets) | set(duration_buckets))
        charts['sla_compliance'] = _chart_payload(
            'sla_compliance', 'SLA Compliance over Time',
            'completed_stage_actions' if action_filtered else 'finished_cases',
            'Showing the percentage of valid samples completed within their frozen target.',
            time_labels,
            [_series('sla_met_percent', 'SLA Met %', [
                round(sla_buckets[label]['met'] * 100 / sla_buckets[label]['sample'], 1)
                if sla_buckets[label]['sample'] else None for label in time_labels
            ])],
            applied_filters=active_filters,
            sample_count=sum(value['sample'] for value in sla_buckets.values()),
            excluded_count=sum(item.get('sla_state') == 'target_unavailable' for item in sla_source),
            exclusion_reason='Target unavailable',
        )
        charts['tat_percentiles'] = _chart_payload(
            'tat_percentiles', 'Median and P90 TAT over Time',
            'completed_stage_duration' if action_filtered else 'finished_case_duration',
            'Showing exact wall-clock duration percentiles; daily percentile rows are not re-aggregated.',
            time_labels,
            [
                _series('median_minutes', 'Median', [_percentile(duration_buckets[label], .5) for label in time_labels]),
                _series('p90_minutes', 'P90', [_percentile(duration_buckets[label], .9) for label in time_labels]),
            ],
            applied_filters=active_filters,
            sample_count=sum(len(values) for values in duration_buckets.values()),
        )

        target_groups = defaultdict(list)
        target_versions = defaultdict(set)
        target_unavailable = 0
        for sample in stage_samples:
            elapsed_minutes = sample.get('elapsed_minutes')
            target_minutes = sample.get('target_minutes')
            if elapsed_minutes is None or target_minutes is None or target_minutes <= 0:
                target_unavailable += 1
                continue
            target_groups[sample['stage']].append(float(elapsed_minutes) * 100 / float(target_minutes))
            target_versions[sample['stage']].add(round(float(target_minutes) / 1440, 2))
        target_labels = [label for label in _heatmap_dimension_labels(stage_samples, 'stage', sample=True)
                         if label in target_groups]
        target_details = []
        if filters['product']:
            for label in target_labels:
                matching = [item for item in stage_samples if item['stage'] == label and item.get('elapsed_minutes') is not None and item.get('target_minutes')]
                targets = sorted(target_versions[label])
                target_details.append({
                    'label': label,
                    'median_days': round((_percentile([item['elapsed_minutes'] for item in matching], .5) or 0) / 1440, 2),
                    'p90_days': round((_percentile([item['elapsed_minutes'] for item in matching], .9) or 0) / 1440, 2),
                    'target_days': targets[0] if len(targets) == 1 else None,
                    'target_versions_days': targets,
                })
        charts['stage_target'] = _chart_payload(
            'stage_target', 'Stage Performance Against Target', 'completed_actions_percent_of_frozen_target',
            'Each action is compared with its own frozen target before median and P90 percentages are calculated.',
            target_labels,
            [
                _series('median_percent', 'Median % of Target', [_percentile(target_groups[label], .5) for label in target_labels]),
                _series('p90_percent', 'P90 % of Target', [_percentile(target_groups[label], .9) for label in target_labels]),
            ],
            applied_filters=active_filters, sample_count=sum(len(values) for values in target_groups.values()),
            excluded_count=target_unavailable, exclusion_reason='Target unavailable',
            extras={'axis_title': '% of target', 'reference_line': 100, 'single_product_details': target_details},
        )

    stage_basis = breakdown_basis
    stage_title = 'Completed Actions by Stage' if stage_basis == 'completed_stage_actions' else ('Created Cases by Current Stage' if stage_basis == 'created_cases_current_stage' else 'Cases by Current Stage')
    role_title = 'Completed Actions by Role' if stage_basis == 'completed_stage_actions' else ('Created Cases by Current Role' if stage_basis == 'created_cases_current_stage' else 'Cases by Responsible Role')
    basis_subtitle = {
        'completed_stage_actions': 'Showing timestamped completed stage actions in the selected period.',
        'created_cases_current_stage': 'No completed actions matched; showing created cases by their current stage and role.',
        'current_workload': 'Showing the current active workload.',
    }[stage_basis]
    breakdown_unavailable = live_unavailable if filters['view'] == 'current' else []
    if not focused:
        charts['stage'] = _breakdown_chart('stage', stage_title, stage_basis, basis_subtitle, common['by_stage'], applied_filters=live_filters if filters['view'] == 'current' else active_filters, unavailable_filters=breakdown_unavailable)
        charts['role'] = _breakdown_chart('role', role_title, stage_basis, basis_subtitle, common['by_role'], applied_filters=live_filters if filters['view'] == 'current' else active_filters, unavailable_filters=breakdown_unavailable)
    if wants('case_progression'):
        charts['case_progression'] = _case_progression_chart(
            all_cases, filters, context=context,
        )
    if include_people and not focused:
        common['by_person'] = [
            {'label': key, 'count': value}
            for key, value in Counter(
                (item.get('person') or 'Unassigned' for item in breakdown_samples)
                if breakdown_samples else (row.get('responsible_person') or 'Unassigned' for row in breakdown_rows)
            ).most_common()
        ]
        person_basis = 'completed_action_performer' if stage_samples and filters['view'] == 'performance' else 'current_responsibility_assignment'
        charts['person'] = _breakdown_chart(
            'person', 'Completed Actions by Person' if person_basis == 'completed_action_performer' else 'Cases by Responsible Person',
            person_basis,
            'Showing recorded action performers.' if person_basis == 'completed_action_performer' else 'Showing current responsibility assignments.',
            common['by_person'], applied_filters=live_filters if filters['view'] == 'current' else active_filters,
            unavailable_filters=breakdown_unavailable,
        )
    if wants('explorer'):
        charts['explorer'] = _comparison_explorer(rows, stage_samples, filters)
    if wants('heatmap'):
        common['heatmap'] = _heatmap_payload(rows, stage_samples, filters)
    if wants('target_review_signals'):
        target_signals = _target_review_signals(
            actor, filters, stage_samples, context=context,
        )
        common['target_review_signals'] = {
            'id': 'target_review_signals',
            'basis': 'completed_actions_against_each_frozen_target',
            'subtitle': 'Statistical review prompts use an authorization-scoped unfiltered branch and product baseline; they never change targets.',
            'applied_filters': active_filters,
            'unavailable_filters': [],
            'sample_count': sum(item['selected_scope']['valid_samples'] for item in target_signals),
            'excluded_count': sum(item['selected_scope']['target_unavailable_count'] for item in target_signals),
            'exclusion_reason': 'Target unavailable',
            'items': target_signals,
        }

    if wants('oldest_cases'):
        current_filters = dict(filters)
        current_filters['view'] = 'current'
        oldest_rows = sorted(
            _eligible_rows(
                actor, current_filters, include_people=include_people,
                cases=all_cases, context=context,
            ),
            key=lambda item: item.get('elapsed_minutes') if item.get('elapsed_minutes') is not None else -1,
            reverse=True,
        )[:10]
        oldest_fields = (
            'case_id', 'client_name', 'branch', 'product_label', 'current_stage',
            'responsible_role', 'elapsed_minutes', 'target_minutes', 'sla_state',
        )
        common['oldest_cases'] = {
            'id': 'oldest_cases',
            'basis': 'current_active_stage_wall_clock_age',
            'subtitle': 'Showing the ten oldest active cases. Date range and time grouping do not apply to a current-workload ranking.',
            'applied_filters': _active_filter_names(filters, include_dates=False),
            'unavailable_filters': ['date_range', 'granularity'],
            'sample_count': len(oldest_rows), 'excluded_count': 0, 'exclusion_reason': '',
            'items': [{key: row.get(key) for key in oldest_fields} for row in oldest_rows],
        }
    _attach_report_filter_guidance(common, charts, filters)
    if focused:
        charts = {key: value for key, value in charts.items() if key == insight}
        common.pop('by_stage', None)
        common.pop('by_role', None)
        common.pop('breakdown_basis', None)
        common['response_mode'] = 'focused_v1'
        common['insight'] = insight
    else:
        logger.info('TAT report legacy full response used')
    common['charts'] = charts
    common['report_panel_views'] = dict(REPORT_PANEL_VIEWS)
    return common


def _metric_scope_q(actor):
    from core.models import WORKFLOW_DATA_MODE_PILOT, WORKFLOW_DATA_MODE_PRODUCTION
    from core.services.workflow_data_mode import WORKFLOW_TAT, mode_snapshot
    snapshot = mode_snapshot(WORKFLOW_TAT)
    operational = Q(data_mode=WORKFLOW_DATA_MODE_PRODUCTION)
    if snapshot.mode == WORKFLOW_DATA_MODE_PILOT:
        operational |= Q(data_mode=WORKFLOW_DATA_MODE_PILOT, pilot_cycle_id=snapshot.pilot_cycle_id)
    if actor.is_active and actor.is_superuser:
        return operational
    query = Q(pk__in=[])
    for grant in AccessGrant.objects.filter(user=actor, workflow='tat_tracker', active=True).select_related('group_configuration'):
        part = Q()
        scoped = False
        if grant.group_configuration_id:
            part &= Q(group_id=str(grant.group_configuration.group_id))
            scoped = True
        if grant.branch:
            part &= Q(branch__iexact=grant.branch)
            scoped = True
        if grant.product:
            part &= Q(product_key__iexact=grant.product)
            scoped = True
        if not scoped:
            return operational
        query |= part
    return operational & query


def _filter_metric_queryset(qs, filters):
    if filters['group']:
        qs = qs.filter(group_id=filters['group'])
    if filters['branch']:
        qs = qs.filter(branch__iexact=filters['branch'])
    if filters['product']:
        qs = qs.filter(product_key__iexact=filters['product'])
    if filters['stage']:
        qs = qs.filter(stage_key__iexact=filters['stage'])
    if filters['role']:
        qs = qs.filter(responsible_role__iexact=filters['role'])
    return qs


TABLE_FAST_SORT_FIELDS = frozenset({
    'case_id', 'client_name', 'branch', 'product_label', 'status', 'created_at',
})


def _table_fast_path_allowed(filters, sort_key):
    return bool(
        filters['view'] == 'current'
        and not filters['status']
        and not filters['stage']
        and not filters['role']
        and not filters['sla_state']
        and sort_key in TABLE_FAST_SORT_FIELDS
    )


def report_cases(actor, payload, *, include_people=False):
    filters = _filters(payload)
    sort = str(payload.get('sort') or 'created_at')
    descending = sort.startswith('-')
    key = sort.lstrip('-')
    if key not in SORT_FIELDS:
        raise ValueError('This report column cannot be sorted.')
    try:
        page = max(1, int(payload.get('page') or 1))
        page_size = max(1, min(100, int(payload.get('page_size') or 25)))
    except (TypeError, ValueError):
        raise ValueError('Page and page size must be valid numbers.')
    start = (page - 1) * page_size
    if not (filters.get('heat_row') or filters.get('heat_column') or filters.get('drill_chart')) and _table_fast_path_allowed(filters, key):
        queryset = _filtered_case_queryset(actor, filters).exclude(status__in=TERMINAL)
        count = queryset.count()
        stage_columns = _stage_columns_for_case_scope(queryset) if count else []
        order = f'-{key}' if descending else key
        cases = list(queryset.order_by(order, 'case_id', 'pk')[start:start + page_size])
        context = _ReportContext(actor, cases, include_people=include_people)
        rows = _eligible_rows(
            actor, filters, include_people=include_people, cases=cases, context=context,
        )
        page_rows = rows
        calculation_path = 'database_paginated'
    else:
        rows = _eligible_rows(actor, filters, include_people=include_people)
        stage_columns = _stage_columns_for_rows(rows)
        if key == 'current_stage':
            rows.sort(key=lambda row: (
                _current_stage_sort_position(row),
                str(row.get('current_stage') or '').casefold(), str(row.get('case_id') or ''),
            ), reverse=descending)
        elif key == 'created_at':
            rows.sort(key=lambda row: (row.get('created_at') or '', row.get('case_id') or ''), reverse=descending)
        else:
            rows.sort(key=lambda row: (row.get(key) is None, row.get(key) or ''), reverse=descending)
        count = len(rows)
        page_rows = rows[start:start + page_size]
        calculation_path = 'derived_complete'
    public_rows = [
        {key: value for key, value in row.items() if not key.startswith('_')}
        for row in page_rows
    ]
    return {
        'results': public_rows,
        'count': count,
        'page': page,
        'page_size': page_size,
        'stage_columns': stage_columns,
        'calculation_path': calculation_path,
    }


def encode_report_download(payload):
    """Opaque, expiring download capability; never put searches/auth in URL logs."""
    import base64
    import hashlib
    import json
    from cryptography.fernet import Fernet
    from django.conf import settings
    from django.core.signing import TimestampSigner
    key = base64.urlsafe_b64encode(hashlib.sha256(
        ('tat-report-download:' + settings.SECRET_KEY).encode()).digest())
    encrypted = Fernet(key).encrypt(json.dumps(payload, default=str).encode()).decode()
    return TimestampSigner(salt='tat-report-download').sign(encrypted)


def decode_report_download(token):
    import base64
    import hashlib
    import json
    from cryptography.fernet import Fernet, InvalidToken
    from django.conf import settings
    from django.core.signing import TimestampSigner
    encrypted = TimestampSigner(salt='tat-report-download').unsign(token, max_age=900)
    for secret in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]:
        key = base64.urlsafe_b64encode(hashlib.sha256(
            ('tat-report-download:' + secret).encode()).digest())
        try:
            return json.loads(Fernet(key).decrypt(encrypted.encode()))
        except InvalidToken:
            continue
    raise ValueError('Download link expired. Reopen Reports and try again.')


def export_report_xlsx(actor, payload, *, include_people=False, request_id=''):
    # Exports are allowed to exceed the API page cap, while retaining a hard operational limit.
    export_scope = str(payload.get('export_scope') or 'filtered')
    if export_scope not in {'filtered', 'all'}:
        raise ValueError('Choose filtered records or all records.')
    filters = _filters(payload if export_scope == 'filtered' else
                       {'view': payload.get('view'), 'granularity': 'year'})
    if export_scope == 'all':
        # This is an export-only range, never a request for an unbounded chart.
        filters.update(date_from=date.min, date_to=date.max)
    cases = _filtered_cases(actor, filters)
    context = _ReportContext(actor, cases, include_people=include_people)
    rows = _eligible_rows(
        actor, filters, include_people=include_people, cases=cases, context=context,
    )
    if len(rows) > 10000:
        raise ValueError('More than 10,000 cases match. Narrow the filters before downloading.')
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill
    def xlsx_safe(value):
        return "'" + value if isinstance(value, str) and value[:1] in {'=', '+', '-', '@'} else value

    headers = ['Reference', 'Customer', 'TAT Group', 'Branch', 'Product', 'Status', 'Current stage', 'Responsible Role', 'Case created', 'Case finished', 'Elapsed Minutes', 'Target Minutes', 'Variance Minutes', 'Target result']
    keys = ['case_id', 'client_name', 'group', 'branch', 'product_label', 'status', 'current_stage', 'responsible_role', 'created_at', 'finished_at', 'elapsed_minutes', 'target_minutes', 'variance_minutes', 'sla_state']
    stage_columns = _stage_columns_for_rows(rows)
    stage_start_column = len(headers) + 1
    headers.extend(f"{item['label']} TAT (minutes)" for item in stage_columns)
    workbook = Workbook(); sheet = workbook.active; sheet.title = 'TAT Report'; sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='245B8A')
    for cell in sheet[1][stage_start_column - 1:]:
        cell.comment = Comment(
            'Traffic light: green = within target, amber = near target, red = over target. Blank means the stage has not started or no duration is available.',
            'JBL TAT Report',
        )
    stage_fills = {
        'within_target': (PatternFill('solid', fgColor='C6EFCE'), '006100'),
        'near_target': (PatternFill('solid', fgColor='FFEB9C'), '9C6500'),
        'overdue': (PatternFill('solid', fgColor='FFC7CE'), '9C0006'),
    }
    for row in rows:
        values = []
        for key in keys:
            value = row.get(key, '')
            value = xlsx_safe(value)
            if key in {'created_at', 'finished_at'} and value:
                value = datetime.fromisoformat(value).strftime('%d-%m-%y %H:%M')
            values.append(value)
        stage_values = row.get('stage_tat') or {}
        for item in stage_columns:
            value = (stage_values.get(item['key']) or {}).get('minutes')
            values.append(value)
        sheet.append(values)
        sheet_row = sheet.max_row
        for index, key in enumerate(keys, start=1):
            if key.endswith('_minutes') and sheet.cell(sheet_row, index).value is not None:
                sheet.cell(sheet_row, index).number_format = '0.00'
        for offset, item in enumerate(stage_columns):
            detail = stage_values.get(item['key']) or {}
            cell = sheet.cell(row=sheet_row, column=stage_start_column + offset)
            if cell.value is not None:
                cell.number_format = '0.00'
            style = stage_fills.get(detail.get('sla_state'))
            if style and cell.value is not None:
                cell.fill = style[0]
                cell.font = Font(color=style[1], bold=True)
    # The existing audited export also carries the two selected aggregate
    # comparisons. It does not introduce another export endpoint or expose
    # case-level fields beyond the established TAT Report sheet.
    stage_samples = _stage_samples(
        cases, filters, include_people=False, context=context,
    )
    explorer = _comparison_explorer(rows, stage_samples, filters)
    insight_sheet = workbook.create_sheet('Selected Insight')
    insight_sheet.append([explorer['title']])
    insight_sheet.append(['Basis', explorer['basis']])
    insight_sheet.append(['Description', explorer['subtitle']])
    insight_sheet.append([])
    insight_sheet.append(['Dimension', *[item['label'] for item in explorer.get('series', [])]])
    for index, label in enumerate(explorer.get('labels', [])):
        insight_sheet.append([
            xlsx_safe(label),
            *[item.get('values', [])[index] if index < len(item.get('values', [])) else None for item in explorer.get('series', [])],
        ])
        for column, series in enumerate(explorer.get('series', []), start=2):
            cell = insight_sheet.cell(insight_sheet.max_row, column)
            if isinstance(cell.value, (int, float)):
                unit = series.get('unit') or explorer.get('unit', '')
                if unit in {'percent', 'percentage', '%'}:
                    cell.value /= 100
                    cell.number_format = '0.0%'
                elif unit == 'minutes':
                    cell.number_format = '0.00 "min"'
    for cell in insight_sheet[5]:
        cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='245B8A')

    heatmap = _heatmap_payload(rows, stage_samples, filters)
    heatmap_sheet = workbook.create_sheet('Selected Heatmap')
    heatmap_sheet.append([heatmap['title']])
    heatmap_sheet.append(['Basis', heatmap['basis']])
    heatmap_sheet.append(['Metric', heatmap['metric']])
    heatmap_sheet.append([])
    heatmap_sheet.append([heatmap['row_dimension'], *[xlsx_safe(value) for value in heatmap['columns']]])
    lookup = {(item['row'], item['column']): item for item in heatmap['cells']}
    metric = heatmap['metric']
    numeric = [item['value'] for item in heatmap['cells'] if item.get('value') is not None]
    minimum, maximum = min(numeric, default=0), max(numeric, default=0)
    for row_label in heatmap['rows']:
        values = [lookup.get((row_label, column), {}).get('value') for column in heatmap['columns']]
        heatmap_sheet.append([xlsx_safe(row_label), *values])
        for index, column in enumerate(heatmap['columns'], start=2):
            item = lookup.get((row_label, column), {})
            cell = heatmap_sheet.cell(heatmap_sheet.max_row, index)
            value = item.get('value')
            cell.comment = Comment(
                f"Measured records: {item.get('sample_count', 0)}; excluded: {item.get('excluded_count', 0)}. "
                + heatmap.get('exclusion_reason', 'Missing target or timing') + '.', 'JBL TAT Report',
            )
            if value is None:
                continue
            if metric in {'sla_met', 'target_usage'}:
                cell.value = value / 100
                cell.number_format = '0.0%'
            else:
                cell.number_format = '0' if metric == 'workload' else '0.00 "min"'
            if metric == 'sla_met':
                style = stage_fills['within_target' if value >= 80 else 'near_target' if value >= 60 else 'overdue']
                cell.fill, cell.font = style[0], Font(color=style[1], bold=True)
            else:
                intensity = (value - minimum) / (maximum - minimum) if maximum > minimum else .55
                # Neutral navy intensity is magnitude, not a good/bad judgement.
                cell.fill = PatternFill('solid', fgColor='D5E3F0' if intensity >= .5 else 'EDF3F8')
    for cell in heatmap_sheet[5]:
        cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill('solid', fgColor='245B8A')
    output = BytesIO(); workbook.save(output)
    from core.services.compliance_audit import record_event
    record_event(
        workflow='tat_tracker', action='tat.report.exported', category='data_export', origin='human',
        subject_type='tat_report', subject_id=str(filters['view']), actor=actor, authority_user=actor,
        deduplication_key=f'tat-report-export:{actor.pk}:{request_id}', before_values={}, after_values={},
        metadata={'view': filters['view'], 'filters': {key: str(value) for key, value in filters.items()}, 'fields': headers, 'row_count': len(rows)},
        sensitive=False,
    )
    return output.getvalue(), len(rows)


def enqueue_metric_rebuild(case, correction_revision, affected_dates):
    valid = [item for item in affected_dates if item]
    start = min(valid) if valid else timezone.localdate()
    end = timezone.localdate()
    return WorkflowTatMetricRebuildRequest.objects.get_or_create(
        request_key=f'case:{case.pk}:{correction_revision}',
        defaults={'case': case, 'correction_revision': correction_revision, 'date_from': start, 'date_to': end, 'next_date': start},
    )[0]


@transaction.atomic
def replace_metric_date(metric_date):
    from core.services.workflow_sla import collect_tat_daily_metrics, record_tat_daily_metrics
    metrics = collect_tat_daily_metrics(metric_date=metric_date)
    WorkflowTatDailyMetric.objects.filter(workflow='tat_tracker', metric_date=metric_date).delete()
    return record_tat_daily_metrics(metrics, metric_date=metric_date)


def process_metric_rebuilds(*, max_days=31):
    processed = 0
    while processed < max_days:
        with transaction.atomic():
            request = WorkflowTatMetricRebuildRequest.objects.select_for_update().filter(
                Q(status__in=['pending', 'processing']) | Q(status='failed', attempts__lt=3),
                next_date__lte=models_f('date_to'),
            ).first()
            if not request:
                break
            request.status = 'processing'; request.save(update_fields=['status', 'updated_at'])
            metric_date = request.next_date
        try:
            replace_metric_date(metric_date)
        except Exception as exc:
            WorkflowTatMetricRebuildRequest.objects.filter(pk=request.pk).update(
                status='failed', attempts=models_f('attempts') + 1,
                last_error=str(exc)[:500],
            )
            continue
        processed += 1
        next_date = metric_date + timedelta(days=1)
        updates = {'next_date': next_date, 'last_error': '', 'attempts': 0}
        if next_date > request.date_to:
            updates.update(status='complete', completed_at=timezone.now())
        else:
            updates['status'] = 'pending'
        WorkflowTatMetricRebuildRequest.objects.filter(pk=request.pk).update(**updates)
    return processed


def models_f(field):
    from django.db.models import F
    return F(field)
