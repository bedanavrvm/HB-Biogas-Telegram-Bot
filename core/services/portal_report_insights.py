"""Server-owned Portal insights; bucket selections never accept ORM expressions."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db.models import Prefetch, Q
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime

from core.models import JawabuPipelineEvent
from core.services.jawabu_pipeline import current_workflow_state, JAWABU_TERMINAL_STATES
from core.services.jawabu_case360 import _tat_targets
from core.services.report_periods import calendar_period


def county_labels(values):
    """Project approved aliases without rewriting historical case data."""
    from core.services.locations import county_label_map
    return {value: label or str(value).strip() for value, label in county_label_map(values).items()}

NAIROBI = ZoneInfo('Africa/Nairobi')
STAGES = {'jbl_visit': 'Awaiting visit', 'credit': 'Credit analysis', 'final_review': 'Final review',
          'order': 'Ready for order', 'ordered': 'Ordered', 'deferred': 'On hold',
          'rejected': 'Rejected', 'withdrawn': 'Withdrawn'}


def prepare(preset, supplied, queryset):
    from core.services.portal_reporting import PortalReportingError
    if preset not in {'pipeline', 'outcomes', 'finance'}:
        raise PortalReportingError('Choose Pipeline, Outcomes, or Orders & finance.')
    if not isinstance(supplied, dict):
        raise PortalReportingError('Choose valid report filters.')
    allowed = {'branch', 'county', 'product', 'search', 'stage', 'date_mode', 'month', 'quarter', 'year', 'from', 'to',
               'granularity', 'chart_key', 'bucket_key', 'series_key', 'historical_scope'}
    if set(supplied) - allowed or any(
        isinstance(v, bool) or not isinstance(v, (str, int, list))
        or isinstance(v, list) and key not in {'branch', 'county', 'product', 'stage'}
        for key, v in supplied.items()
    ):
        raise PortalReportingError('Choose valid report filters.')
    from core.services.report_provenance import report_scope
    try:
        queryset = report_scope(queryset, 'portal', supplied.get('historical_scope'))
    except ValueError as exc:
        raise PortalReportingError(str(exc))
    filters = {key: str(value).strip() for key, value in supplied.items()
               if value != '' and key not in {'branch', 'county', 'product', 'stage'}}
    for key in ('branch', 'county', 'product', 'stage'):
        values = supplied.get(key, [])
        values = values if isinstance(values, list) else [values]
        if len(values) > 100 or any(not isinstance(value, str) for value in values):
            raise PortalReportingError(f'Choose up to 100 valid {key} values.')
        filters[key] = list(dict.fromkeys(value.strip() for value in values if value.strip()))
    mode = filters.get('date_mode') or ('custom' if filters.get('from') or filters.get('to') else 'all' if preset == 'pipeline' else 'month')
    if mode not in {'all', 'month', 'quarter', 'year', 'custom'}:
        raise PortalReportingError('Choose Any time, Month, Quarter, Year, or Date range.')
    today = timezone.localtime(timezone.now(), NAIROBI).date()
    period = None
    if mode in {'month', 'quarter', 'year'}:
        try:
            start, end = calendar_period(mode, filters, today)
        except (ValueError, TypeError):
            raise PortalReportingError('Choose a valid period.')
        if mode == 'month':
            filters['month'] = start.strftime('%Y-%m')
        else:
            filters['year'] = str(start.year)
            if mode == 'quarter':
                filters['quarter'] = str((start.month - 1) // 3 + 1)
    elif mode == 'custom':
        try:
            start = parse_date(filters.get('from') or '')
            end = parse_date(filters.get('to') or '')
        except ValueError:
            start = end = None
        if not start or not end or start > end:
            raise PortalReportingError('Choose a valid start and end date.')
    if mode != 'all':
        period = {'from': start.isoformat(), 'to': end.isoformat()}
        filters.update(period)
    else:
        for key in ('from', 'to', 'month', 'quarter', 'year'):
            filters.pop(key, None)
    filters['date_mode'] = mode
    filters['historical_scope'] = supplied.get('historical_scope') or 'exclude'
    grouping = filters.get('granularity', 'month')
    if grouping not in {'day', 'week', 'month', 'year'}:
        raise PortalReportingError('Choose Day, Week, Month or Year.')
    filters['granularity'] = grouping
    choices = {key: list(queryset.exclude(**{field: ''}).order_by(field).values_list(field, flat=True).distinct()[:100])
               for key, field in [('branches', 'branch'), ('counties', 'county'), ('products', 'product__code')]}
    # Null products are not filter choices.
    choices['products'] = [value for value in choices['products'] if value]
    county_map = county_labels(queryset.exclude(county='').values_list('county', flat=True).distinct())
    choices['counties'] = sorted(set(county_map.values()), key=str.casefold)
    if filters.get('county'):
        labels = list(dict.fromkeys(county_labels(filters['county']).values()))
        selected = {label.casefold() for label in labels}
        variants = [value for value, canonical in county_map.items() if canonical.casefold() in selected]
        queryset = queryset.filter(county__in=variants)
        filters['county'] = labels
    for key, field in (('branch', 'branch'), ('product', 'product__code')):
        if filters.get(key):
            selection = Q(pk__in=[])
            for value in filters[key]:
                selection |= Q(**{field + '__iexact': value})
            queryset = queryset.filter(selection)
    if filters.get('search'):
        term = filters['search'][:120]
        from core.services.portal_search import case_search
        match = case_search(term)
        reference = term.upper().removeprefix('JBL-')
        if reference.isdigit() and len(reference) <= 19 and int(reference) <= 9223372036854775807:
            match |= Q(case_reference_number=int(reference))
        queryset = queryset.filter(match)
    if any(stage not in STAGES for stage in filters['stage']):
        raise PortalReportingError('Choose a valid pipeline stage.')
    return queryset, filters, period, choices


def _day(value):
    if isinstance(value, str):
        value = parse_datetime(value) or parse_date(value)
    if hasattr(value, 'hour'):
        return timezone.localtime(value, NAIROBI).date()
    return value


def _bucket(value, grouping):
    value = _day(value)
    if grouping == 'week':
        value -= timedelta(days=value.weekday())
    return value.isoformat() if grouping in {'day', 'week'} else value.strftime('%Y-%m' if grouping == 'month' else '%Y')


def _percentile(values, percent):
    values = sorted(values)
    position = Decimal(len(values) - 1) * Decimal(str(percent))
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def _bucket_label(key, grouping):
    if grouping == 'year':
        return key
    day = date.fromisoformat(key + '-01' if grouping == 'month' else key)
    return day.strftime('%b %Y') if grouping == 'month' else ('Week of ' if grouping == 'week' else '') + day.strftime('%d/%m/%Y')


EXTRA_CHARTS = {
    'pipeline': [('funnel', 'Recorded milestones by intake cohort'), ('backlog', 'Stage ageing'),
                 ('bottlenecks', 'Current stage against target')],
    'outcomes': [('decisions', 'Credit decision trend'), ('returns', 'Returns for rework'),
                 ('reasons', 'Rejection and deferral reasons'), ('revisits', 'Rescheduled visits by due date'),
                 ('lag', 'Installation to commissioning'), ('dots', 'Longest completed stage per case')],
    'finance': [('products', 'Payment products'), ('variance', 'Supplier invoice reconciliation'),
                ('exposure', 'Expected vs invoiced payable by branch')],
}


def _followups(events, within, today):
    from core.services.jawabu_validation import parse_business_date
    due = None
    for event in events:
        if event.action not in ('jbl_visit_completed', 'jbl_outcome_recorded'):
            continue
        data = event.new_values or {}
        actual = parse_business_date(data.get('visit_date')) if event.action == 'jbl_visit_completed' else None
        if due and within(due):
            yield ('On time' if actual <= due else 'Late') if actual else 'Superseded'
        due = parse_business_date(data.get('next_visit_date')) if data.get('status') == 'Rescheduled' else None
    if due and within(due):
        yield 'Overdue' if due < today else 'Due today'


def insights(preset, queryset, filters, period, *, bounds=None):
    """Return full-scope aggregates and private bucket membership for drill-down."""
    from hb_operations.models import HomeBiogasActionEvent
    from core.services.portal_reporting import PortalReportingError
    now = timezone.now()
    targets = _tat_targets() if preset != 'finance' else {}
    from core.services.business_calendar import active_holiday_dates
    holidays = active_holiday_dates() if preset != 'finance' else set()
    group = filters['granularity']
    county_map = county_labels(queryset.values_list('county', flat=True).distinct())
    charts, membership, measures, cohort = {}, defaultdict(set), defaultdict(dict), set()
    states, totals, counts = defaultdict(int), defaultdict(lambda: Decimal('0')), defaultdict(int)

    def within(value):
        if bounds and value is not None:
            if isinstance(value, str):
                value = parse_datetime(value)
            if hasattr(value, 'hour'):
                return bounds[0] <= value < bounds[1]
            if bounds[0] == bounds[1]:
                return False
        day = _day(value)
        return day is not None and day <= _day(now) and (not period or date.fromisoformat(period['from']) <= day <= date.fromisoformat(period['to']))

    def add(key, title, bucket, label, record, *, value=1, series='Cases', kind='bar', context='', unit='cases'):
        chart = charts.setdefault(key, {'id': key, 'title': title, 'type': kind, 'unit': unit,
                                      'context': context, 'buckets': {}, 'series': {}})
        chart['buckets'][bucket] = label
        values = chart['series'].setdefault(series, defaultdict(lambda: Decimal('0')))
        values[bucket] += Decimal(str(value))
        membership[(key, bucket, series)].add(record.pk)

    events = JawabuPipelineEvent.objects.order_by('occurred_at', 'created_at')
    query = queryset.select_related('product', 'homebiogas_action').order_by('pk')
    if preset != 'finance':
        query = query.prefetch_related(Prefetch('pipeline_events', queryset=events, to_attr='_report_events'))
    # Django fetches the prefetched pipeline events per chunk. HB events are
    # fetched once per chunk too, and the immutable target context once per run.
    iterator = iter(query.iterator(chunk_size=200))
    while True:
        batch = []
        for _ in range(200):
            record = next(iterator, None)
            if record is None:
                break
            batch.append(record)
        if not batch:
            break
        hb = defaultdict(list)
        approvals = defaultdict(list)
        if preset != 'finance':
            from core.models import JawabuApprovalRecord
            for approval in JawabuApprovalRecord.objects.filter(farmer_id__in=[r.pk for r in batch],
                    payment_document__isnull=True, gate__in=['credit', 'final_review']).order_by('-decided_at', '-created_at'):
                approvals[approval.farmer_id].append(approval)
            for event in HomeBiogasActionEvent.objects.filter(
                action__farmer_id__in=[r.pk for r in batch],
                event_type__in=['order.released_to_hb', 'installation.progressed', 'commissioning.completed'],
            ).select_related('action').order_by('created_at', 'pk'):
                hb[event.action.farmer_id].append(event)
        for record in batch:
            state = current_workflow_state(record)
            received_at = record.hbg_visit_date if record.report_historical else record.created_at
            if preset == 'pipeline' and (period and received_at is None or received_at is not None and not within(received_at) or filters.get('stage') and state not in filters['stage']):
                continue
            from core.services.portal_report_timing import report_timing
            timing = report_timing(record, now=now, events=record._report_events, hb_events=hb[record.pk], targets=targets, holidays=holidays, approvals=approvals[record.pk]) if preset != 'finance' else {}
            completed = [s for s in timing.get('stages', []) if s.get('completed_at') and within(s['completed_at'])]
            from core.services.jawabu_pipeline import last_physical_jbl_visit
            from core.services.jawabu_validation import parse_business_date
            visit = last_physical_jbl_visit(record, record._report_events) if preset != 'finance' else {}
            facts = [('Visits', parse_business_date(visit.get('visit_date')), visit.get('status'), 'visits'),
                     ('Credit decisions', record.credit_decided_at, record.credit_decision, 'credit'),
                     ('Final decisions', record.final_decided_at, record.final_decision, 'final')]
            relevant = [fact for fact in facts if within(fact[1])]
            action = getattr(record, 'homebiogas_action', None)
            if preset == 'outcomes':
                installed = action.installation_date if action and action.installation_status == 'installed' else None
                commissioned = action.commissioning_date if action and action.commissioning_status == 'commissioned' else None
                rework = [e for e in record._report_events if e.action == 'returned_for_rework' and within(e.occurred_at)]
                followups = list(_followups(record._report_events, within, _day(now)))
                for title, at in [('Intakes', received_at), ('Installations', installed),
                                  ('Commissionings', commissioned)]:
                    if within(at):
                        relevant.append((title, at, '', None))
            if preset == 'outcomes' and not (relevant or completed or rework or followups):
                continue
            if preset == 'finance' and not (within(record.requisition_date) or within(record.invoice_date)):
                continue
            cohort.add(record.pk)
            states[state] += 1
            for location in ('branch', 'county'):
                label = (county_map.get(record.county) if location == 'county' else record.branch) or 'Not recorded'
                add(location, f'Cases by {location}', label, label, record)
            if preset == 'pipeline':
                add('stages', 'Cases by pipeline stage', state, STAGES.get(state, state), record)
                if received_at:
                    add('received', 'Cases received over time', _bucket(received_at, group), _bucket(received_at, group), record, kind='line', context='Recorded intake/HBG visit date; unknown historical dates excluded')
                origin = 'Historical' if record.report_historical else 'App workflow'
                for index, stage in enumerate(timing['stages']):
                    if stage.get('completed_at') or index == 0:
                        add('funnel', 'Recorded milestones by intake cohort', str(index), stage['label'], record,
                            series=origin, context='Share of all cases in the intake cohort reaching each recorded milestone. Gaps can reflect missing evidence.')
                active = next((s for s in timing['stages'] if s['stage_state'] in ('in_progress', 'timing_unavailable', 'paused')), None)
                if active or state not in JAWABU_TERMINAL_STATES | {'deferred'}:
                    running = [s for s in timing.get('stages', []) if s.get('running') and s.get('minutes') is not None]
                    minutes = Decimal(running[-1]['minutes']) if running else None
                    age = 'unavailable' if minutes is None else 'under_1' if minutes < 1440 else '1_7' if minutes < 10080 else '7_30' if minutes < 43200 else '30_plus'
                    label = {'unavailable': 'Timing unavailable', 'under_1': 'Under 1 day', '1_7': '1–7 days', '7_30': '7–30 days', '30_plus': '30+ days'}[age]
                    add('age', 'Current-stage backlog age', age, label, record, context='Elapsed days • approved holds excluded')
                    stage = active['label'] if active else STAGES.get(state, state)
                    target = active and active.get('target_minutes')
                    status = 'Paused' if active and active['stage_state'] == 'paused' else 'Unrated'
                    if minutes is not None and target and Decimal(target) > 0:
                        status = 'Over target' if minutes > Decimal(target) else 'Within target'
                    add('backlog', 'Stage ageing', stage, stage, record, series=label)
                    add('bottlenecks', 'Current stage against target', stage, stage, record, series=status)
            elif preset == 'outcomes':
                for event in rework:
                    target = STAGES.get(event.to_state, event.to_state or 'Unknown')
                    add('returns', 'Returns for rework', target, target, record, context='Destination stage per return event', unit='events')
                for outcome in followups:
                    add('revisits', 'Rescheduled visits by due date', outcome, outcome, record,
                        context='Next physical visit against each elapsed due date. Replacement outcomes supersede the prior plan.', unit='events')
                if installed and within(commissioned):
                    days = (commissioned - installed).days
                    if days >= 0:
                        add('lag', 'Installation to commissioning', f'{days:06}', f'{days} d', record,
                            series='Historical' if record.report_historical else 'App workflow', context='Calendar days by commissioning date')
                for series, at, decision, key in relevant:
                    counts[series] += 1
                    bucket = _bucket(at, group)
                    add('activity', 'Activity by milestone date', bucket, bucket, record, series=series, kind='line', context='Each milestone uses its own recorded date')
                    if not key:
                        continue
                    if key == 'credit':
                        add('decisions', 'Credit decision trend', bucket, bucket, record, kind='line',
                            series=decision or 'Not recorded', context='Latest credit decision by decision date')
                    if decision in ('Rejected', 'Rejected by JBL', 'Deferred'):
                        event = next((e for e in reversed(record._report_events)
                            if e.action in {'visits': ('jbl_visit_completed', 'jbl_outcome_recorded'),
                                            'credit': ('credit_decision_recorded',), 'final': ('final_decision_recorded',)}[key]
                            and (e.new_values.get('decision') or e.new_values.get('status')) == decision), None)
                        reason = (event and event.new_values.get('reason_code')) or 'Not recorded'
                        add('reasons', 'Rejection and deferral reasons', reason, reason.replace('_', ' '), record,
                            series=decision, unit='events', context='Coded reasons for the latest decision at each stage')
                    add(key, {'visits': 'Visit outcomes', 'credit': 'Credit decisions', 'final': 'Final decisions'}[key], decision or 'Not recorded', decision or 'Not recorded', record)
                longest = None
                for stage in completed:
                    origin = 'External spreadsheet estimate' if stage.get('externally_reported') else 'Historical estimate' if record.report_historical else 'App estimate' if stage['target_basis'] == 'current_target_estimate' else 'App workflow'
                    key, label = stage['key'] + ('|external' if stage.get('externally_reported') else '|historical' if record.report_historical else '|estimate' if origin == 'App estimate' else ''), stage['label'] + ' · ' + origin
                    if stage['precision'] == 'date': label += ' · date precision'
                    if stage.get('minutes') is None or not stage.get('started_at') or parse_datetime(stage['started_at']) > parse_datetime(stage['completed_at']):
                        continue
                    minutes = Decimal(stage['minutes'])
                    if longest is None or minutes > longest[0]:
                        longest = (minutes, label)
                    hours = minutes / 60
                    measures[key].setdefault('values', []).append(hours)
                    measures[key]['label'] = label
                    membership[('duration', key, 'Mean')].add(record.pk)
                    membership[('duration', key, 'Median')].add(record.pk)
                    membership[('duration', key, 'P90')].add(record.pk)
                    if stage.get('target_minutes') and Decimal(stage['target_minutes']) > 0:
                        outcome = 'Late' if hours * 60 > Decimal(stage['target_minutes']) else 'On time'
                        if origin != 'App workflow':
                            outcome += ' · ' + origin + (' · current target' if stage['target_basis'] == 'current_target_estimate' else '')
                        add('sla', 'Completed stages against target', key, label, record, series=outcome, context='App workflow uses captured targets; estimates use current targets. Historical dates may be inaccurate.')
                    else:
                        counts['Target unavailable'] += 1
                if longest:
                    from core.services.jawabu_case_reference import display_case_reference
                    add('dots', 'Longest completed stage per case', str(record.pk),
                        f'{display_case_reference(record)} · {longest[1]}', record,
                        value=longest[0] / 60, unit='hours', kind='dots', series='Longest stage')
                else:
                    counts['Timing unavailable'] += 1
            else:
                from core.services.requisition import requisition_deposit_values
                from payments.pricing import calculate
                price = calculate(record, '', *requisition_deposit_values(record))
                product = price['product'] or 'Unconfirmed'
                add('products', 'Payment products', product, product, record,
                    series='Historical' if record.report_historical else 'App workflow')
                if within(record.invoice_date):
                    diff = price['variance']
                    result = 'Unrated' if diff is None else 'Above expected' if diff > 0 else 'Below expected' if diff < 0 else 'Matched'
                    add('variance', 'Supplier invoice reconciliation', result, result, record,
                        context='Supplier balance due against payment workbook pricing by invoice date')
                    if diff is not None:
                        branch = record.branch or 'Not recorded'
                        for name, amount in [('Expected', price['expected_invoice_amount']), ('Invoiced', record.balance_due)]:
                            add('exposure', 'Expected vs invoiced payable by branch', branch, branch, record,
                                value=amount, series=name, unit='KES', context='Comparable invoices only. Amounts due before settlement.')
                        counts['Comparable invoices'] += 1
                        counts['Invoice variances'] += int(diff != 0)
                        totals['expected'] += price['expected_invoice_amount']
                        totals['payable'] += record.balance_due
                for field in ('invoice_amount', 'payment', 'balance_due', 'deposit_paid_hbg', 'system_deposit_paid_jbl'):
                    totals[field] += getattr(record, field) or Decimal('0')
                counts['Invoices'] += bool(record.invoice_number)
                if record.order_number:
                    measures['orders'][record.order_number] = True
                for series, at in [('Orders', record.requisition_date), ('Invoices', record.invoice_date)]:
                    if within(at):
                        bucket = _bucket(at, group)
                        add('activity', 'Order and invoice activity', bucket, bucket, record, series=series, kind='line', context='Case milestones • not unique workbook counts')
                if within(record.invoice_date):
                    bucket = _bucket(record.invoice_date, group)
                    add('invoice_trend', 'Invoice value over time', bucket, bucket, record, value=record.invoice_amount or 0, series='Invoice value', kind='line', unit='KES')
                for location in ('branch', 'county'):
                    label = (county_map.get(record.county) if location == 'county' else record.branch) or 'Not recorded'
                    for series, field in [('Invoice value', 'invoice_amount'), ('Recorded payments', 'payment'), ('Outstanding balance', 'balance_due')]:
                        add('finance_' + location, f'Financial comparison by {location}', label, label, record, value=getattr(record, field) or 0, series=series, unit='KES', context='Current recorded values for cases with order/invoice activity in this period')
    if preset == 'outcomes' and measures:
        for key, item in measures.items():
            for series, fraction in [('Median', '.5'), ('P90', '.9'), ('Mean', None)]:
                chart = charts.setdefault('duration', {'id': 'duration', 'title': 'Completed-stage turnaround', 'type': 'bar', 'unit': 'hours', 'context': 'Recorded activity dates; app approved holds excluded. Historical estimates may lack hold history and use date precision.', 'buckets': {}, 'series': {}})
                chart['buckets'][key] = item['label']
                chart['series'].setdefault(series, {})[key] = (_percentile(item['values'], fraction) if fraction else sum(item['values']) / len(item['values']))
                chart.setdefault('sample_counts', {})[key] = len(item['values'])
    output = []
    expected = {'pipeline': [('stages', 'Cases by pipeline stage'), ('received', 'Cases received over time'), ('age', 'Current-stage backlog age'), ('branch', 'Cases by branch'), ('county', 'Cases by county')],
                'outcomes': [('activity', 'Activity by milestone date'), ('visits', 'Visit outcomes'), ('credit', 'Credit decisions'), ('final', 'Final decisions'), ('duration', 'Completed-stage turnaround'), ('sla', 'Completed stages against target'), ('branch', 'Cases by branch'), ('county', 'Cases by county')],
                'finance': [('activity', 'Order and invoice activity'), ('invoice_trend', 'Invoice value over time'), ('finance_branch', 'Financial comparison by branch'), ('finance_county', 'Financial comparison by county')]}
    for key, title in expected[preset] + EXTRA_CHARTS[preset]:
        chart = charts.get(key) or {'id': key, 'title': title, 'type': 'bar', 'unit': 'hours' if key == 'duration' else 'KES' if key.startswith('finance_') or key == 'invoice_trend' else 'cases', 'context': '', 'buckets': {}, 'series': {}}
        if chart['unit'] == 'hours' and chart['series']:
            peak = max(max(series.values()) for series in chart['series'].values())
            unit, factor = ('minutes', Decimal(60)) if peak < 1 else ('days', Decimal(1) / 24) if peak >= 48 else ('hours', Decimal(1))
            chart['unit'] = unit
            for series in chart['series'].values():
                for bucket, value in series.items():
                    series[bucket] = (value * factor).quantize(Decimal('0.01'))
        bucket_labels = chart.pop('buckets')
        buckets = sorted(bucket_labels)
        # Full labels remain in the payload; chart tick shortening is presentation only.
        labels = [bucket_labels[b] for b in buckets]
        if key == 'funnel' and cohort:
            labels = [f'{label} ({sum(values.get(bucket, 0) for values in chart["series"].values()) * 100 / len(cohort):.1f}%)'
                      for bucket, label in zip(buckets, labels)]
        if chart['type'] == 'line':
            labels = [_bucket_label(b, group) for b in buckets]
        if key == 'age':
            names = {'under_1': 'Under 1 day', '1_7': '1–7 days', '7_30': '7–30 days', '30_plus': '30+ days', 'unavailable': 'Timing unavailable'}
            buckets.sort(key=lambda b: list(names).index(b))
            labels = [names[b] for b in buckets]
        series = chart.pop('series')
        chart.update(bucket_keys=buckets, labels=labels, datasets=[{'key': name, 'label': name, 'values': [str(values.get(b, 0)) for b in buckets]} for name, values in series.items()])
        chart['values'] = chart['datasets'][0]['values'] if chart['datasets'] else []
        if key == 'dots':
            chart.update(default_type='line', allowed_types=['line'])
        elif key in {'activity', 'received', 'invoice_trend', 'decisions'}:
            chart.update(default_type='line', allowed_types=['line', 'bar'])
        elif key == 'sla':
            chart.update(default_type='stacked_bar', allowed_types=['stacked_bar', 'bar'])
        elif key in {'visits', 'credit', 'final'} and 0 < len(labels) <= 8:
            chart.update(default_type='doughnut', allowed_types=['doughnut', 'bar'])
        else:
            chart.update(default_type='bar', allowed_types=['bar'])
        descriptions = {
            'stages': 'Counts cases at their current stage. Longer bars mean more cases at that stage.',
            'received': 'Counts cases first added to Portal in each time period. It does not count later edits as new cases.',
            'age': 'Groups waiting cases by how long they have spent in their current stage. Older groups show work that may need follow-up.',
            'branch': 'Counts cases for each branch within your selected filters.',
            'county': 'Counts cases for each county within your selected filters. Approved spellings of the same county are combined.',
            'activity': 'Each milestone uses its own date, including installations and commissioning for earlier intakes. Visits and decisions use the latest recorded outcome.' if preset == 'outcomes' else 'Counts cases ordered or invoiced in each period. Two cases in one order count twice; this does not count unique order workbooks.',
            'visits': 'Groups recorded JBL visits by their outcome. Each segment or bar shows the number of cases with that outcome.',
            'credit': 'Groups credit decisions by their outcome. Compare how many cases were approved, declined or put on hold.',
            'final': 'Groups final decisions by their outcome. These are final-stage decisions, not credit-analysis results.',
            'duration': 'Shows time taken by completed stages, excluding approved holds. Median means half finished within that time; P90 means nine out of ten did. Lower values mean faster completion. Sample counts show how many completed stages were measured.',
            'sla': 'Compares completed stages with their saved time targets. The bars separate those completed within target from those that took longer. Stages without usable timing or targets are not treated as on time.',
            'invoice_trend': 'Adds invoice amounts in KES by invoice date. Higher points mean a larger invoiced amount, not more customers or cash received.',
            'finance_branch': 'Compares current invoice amounts, recorded payments and outstanding balances in KES for each branch. These are current values for cases with activity in the selected period.',
            'finance_county': 'Compares current invoice amounts, recorded payments and outstanding balances in KES for each county. These are current values for cases with activity in the selected period.',
        }
        chart['help'] = descriptions.get(key, chart['context'] or title)
        output.append(chart)
    full_count = len(cohort)
    selection = filters.get('chart_key')
    if selection:
        token = (selection, filters.get('bucket_key', ''), filters.get('series_key', ''))
        valid = any(c['id'] == token[0] for c in output)
        single_series = {'stages', 'age', 'county', 'branch', 'visits', 'credit', 'final', 'returns', 'revisits', 'variance'}
        if not valid or (selection in single_series and token[2] != 'Cases'):
            raise PortalReportingError('That chart selection is unavailable. Clear the selection and try again.')
        # A remembered bucket may disappear under narrower filters; keep its empty intersection.
        cohort &= membership.get(token, set())
    elif filters.get('bucket_key') or filters.get('series_key'):
        raise PortalReportingError('Choose a valid chart selection.')
    if preset == 'pipeline':
        summary = {'Cases in scope': full_count, 'Awaiting visit': states['jbl_visit'], 'Credit analysis': states['credit'], 'Ready for order': states['order']}
    elif preset == 'outcomes':
        summary = {'Cases with activity': full_count, **{key: counts[key] for key in ('Intakes', 'Visits', 'Credit decisions', 'Final decisions', 'Installations', 'Commissionings')},
                   'Cases without timing': counts['Timing unavailable'], 'Stages without target': counts['Target unavailable']}
    else:
        summary = {'Official orders': len(measures['orders']), 'Invoices': counts['Invoices'], 'Invoice amount': str(totals['invoice_amount']), 'Recorded payments': str(totals['payment']), 'Outstanding balance': str(totals['balance_due']), 'HBG deposit': str(totals['deposit_paid_hbg']), 'LGF balance': str(totals['system_deposit_paid_jbl'])}
        summary.update({'Comparable invoices': counts['Comparable invoices'], 'Invoice variances': counts['Invoice variances'],
                        'Expected payable (KES)': str(totals['expected']), 'Invoiced payable (KES)': str(totals['payable'])})
    return queryset.filter(pk__in=cohort), output, summary
