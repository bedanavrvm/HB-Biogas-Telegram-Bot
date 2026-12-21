"""Read-only email projections over the existing complaint timing facts.

No customer facts are added to the email body. The caller supplies the authorized
queryset and captures this projection and its workbook in one database snapshot.
"""
from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.utils import timezone

from core.services.complaint_timing import NAIROBI, timed_cases
from .management_email import complaint_date


def month_start_shift(day, months):
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def comparison_window(filters, *, now):
    """Half-open Nairobi windows; partial periods compare equal elapsed time."""
    local = now.astimezone(NAIROBI)
    if not filters.get('date_from') or not filters.get('date_to'):
        start = datetime.combine(local.date(), time.min, NAIROBI)
        return start, local, start - timedelta(days=1), local - timedelta(days=1), 'Today vs yesterday'
    first, last = date.fromisoformat(filters['date_from']), date.fromisoformat(filters['date_to'])
    start = datetime.combine(first, time.min, NAIROBI)
    end = datetime.combine(last + timedelta(days=1), time.min, NAIROBI)
    custom = filters.get('date_mode') == 'custom'
    if not custom and first.day == 1 and end.day == 1 and end.month == 1 and first.month == 1 and end.year == first.year + 1:
        previous = start.replace(year=start.year - 1)
    elif not custom and first.day == 1 and end.day == 1 and (end.year * 12 + end.month - first.year * 12 - first.month) in {1, 3}:
        months = end.year * 12 + end.month - first.year * 12 - first.month
        previous = datetime.combine(month_start_shift(first, -months), time.min, NAIROBI)
    else:
        previous = start - (end - start)
    if local <= start:
        return start, start, previous, previous, 'Selected period has not started; comparison unavailable.'
    cutoff = min(end, local)
    # A future selection has no observed elapsed time, not negative activity.
    elapsed = max(timedelta(0), cutoff - start)
    if local < end:
        elapsed = min(elapsed, start - previous)
        cutoff, previous_end = start + elapsed, previous + elapsed
    else:
        previous_end = start
    label = f'{start:%d-%m-%y} to {cutoff - timedelta(microseconds=1):%d-%m-%y} vs {previous:%d-%m-%y} to {previous_end - timedelta(microseconds=1):%d-%m-%y}'
    if local < end:
        label += f' · equal elapsed time, through {cutoff:%d-%m-%y %H:%M} EAT'
    return start, cutoff, previous, previous_end, label


def _section(title, labels, datasets, *, kind='rows', context='', unit='complaints'):
    return {'title': title, 'labels': list(labels), 'datasets': datasets, 'type': 'line',
            'presentation': kind, 'context': context, 'unit': unit}


def _history_windows(start, end):
    days = (end - start).total_seconds() / 86400
    unit = 'day' if days <= 31 else 'month' if days <= 366 else 'year'
    # Cover the entire selection. Thin axis labels in the renderer, never facts.
    # Months show days; quarters/years show calendar months, not clipped weeks.
    cursor = start
    windows = []
    while cursor < end:
        if unit == 'month':
            next_day = month_start_shift(cursor.date(), 1)
            following = datetime.combine(next_day, time.min, NAIROBI)
        elif unit == 'year':
            following = datetime(cursor.year + 1, 1, 1, tzinfo=NAIROBI)
        else:
            following = datetime.combine(cursor.date() + timedelta(days=1), time.min, NAIROBI)
        stop = min(following, end)
        label = cursor.strftime('%d-%m-%y')
        windows.append((cursor, stop, label))
        cursor = following
    return windows, unit


def _delta(label, current, previous):
    if current is None or previous is None:
        return {'text': 'Comparison unavailable', 'tone': 'muted'}
    # A measured 0% or immediate response is a valid baseline, not no activity.
    if previous == 0 and not label.endswith(('(hours)', '(%)')):
        return {'text': 'No previous activity', 'tone': 'muted'}
    change = Decimal(str(current)) - Decimal(str(previous))
    sign = '+' if change > 0 else '−' if change < 0 else ''
    if label.endswith('(hours)'):
        minutes = int(abs(change) * 60)
        days, rest = divmod(minutes, 1440)
        hours, mins = divmod(rest, 60)
        value = ' '.join(part for part in [f'{days}d' if days else '', f'{hours}h' if hours else '', f'{mins}m' if mins else ''] if part) or '0m'
        tone = 'good' if change < 0 else 'bad' if change > 0 else 'muted'
    else:
        value = f'{abs(change):,.1f}'.rstrip('0').rstrip('.') if label.endswith('(%)') else f'{abs(change):,.0f}'
        value += ' pp' if label.endswith('(%)') else ''
        tone = ('good' if change > 0 else 'bad' if change < 0 else 'muted') if label.endswith('(%)') else 'muted'
    return {'text': f'{sign}{value} vs previous', 'tone': tone}


def _metrics(data, preset):
    c = Counter(data['counts'])
    def hours(key):
        return data['times'].get(key, [None])[0]

    if preset == 'cmp_open':
        return {'Active': c['active'], 'Overdue': c['overdue'], 'Due in 24h': c['band_soon'],
                'Awaiting verification': c['verification']}
    rate = round(100 * c['met'] / c['eligible'], 1) if c['eligible'] else None
    if preset == 'cmp_tat':
        return {'First response (hours)': hours('response_time'), 'Action (hours)': hours('action'),
                'Verification (hours)': hours('verification_time'), 'Total (hours)': hours('total_time'),
                'On Time (%)': rate, 'Returns': c['return_events']}
    return {'Reported' if data['basis'] == 'reported' else 'Selected': c['all'],
            'Active': c['active'], 'Closed': c['closed'], 'Overdue': c['overdue'],
            'Action (hours)': hours('action'), 'On Time (%)': rate}


def complaint_email_projection(base, filters, *, preset='complaints', now=None, include_rows=False, window=None):
    from core.services.complaint_register import _apply_report_filters, _parse_filter_date
    from core.services.complaint_overview import summarize

    now = now or timezone.now()
    follow = preset == 'cmp_open'
    hb = filters.get('reporting_team') == 'HB'
    receiver, verifier = ('JBL', 'HB') if hb else ('HB', 'JBL')
    drill = bool(filters.get('metric'))
    # Activity and backlog selections can include reports from before the selected window.
    exact = drill or filters.get('date_basis', 'reported') not in ('reported', 'resolved')
    scoped = _apply_report_filters(base, filters, timing=exact)
    cases = list(timed_cases(scoped, now=now, overview=True))
    start = end = None
    if follow:
        cases = [case for case in cases if case.complaint_timing['overview']['position']]
    else:
        start = _parse_filter_date(filters.get('date_from'), 'Start date')
        end = _parse_filter_date(filters.get('date_to'), 'End date', end=True)
    tick = timedelta(microseconds=1)
    if window:
        start = datetime.fromisoformat(window['start'])
        end = datetime.fromisoformat(window['stop']) - tick
    span = ((end or now) - start).days if start else 367
    grouping = 'day' if span < 31 else 'month' if span < 366 else 'year'

    def aggregate(first, last):
        return summarize(cases, filters, first, last, grouping, now, 10000, collect_points=False, preselected=exact)

    data = aggregate(start, end)
    c, times = Counter(data['counts']), data['times']
    summary = _metrics(data, preset)
    facts = {}
    comparison = {'metrics': {}}
    if window:
        facts['window'] = window
    if (not follow and not exact and start and end and (start <= end or (window and window['comparison'] == 'full')) and data['basis'] == 'reported'
            and start <= now and (not window or window['comparison'] != 'none')):
        if window:
            first = start
            stop, prior, prior_stop = (datetime.fromisoformat(window[k]) for k in ('paired_stop', 'prior', 'prior_stop'))
            label = 'Same elapsed period' if window['comparison'] == 'matched' else 'Full previous period'
        else:
            first, stop, prior, prior_stop, label = comparison_window(filters, now=now)
        current = summary if stop - tick == end else _metrics(aggregate(first, stop - tick), preset)
        previous = _metrics(aggregate(prior, prior_stop - tick), preset)
        facts.update(previous_from=prior.date().isoformat(), previous_to=(prior_stop-tick).date().isoformat())
        if not window and end > now:
            facts['comparison_cutoff'] = stop.isoformat()
        comparison = {'label': label, 'metrics': {k: {'paired_values': {'current': v, 'previous': previous[k]}}
                                                  for k, v in current.items()}}

    def included(f):
        stamp = f['reported_at'] if data['basis'] == 'reported' else f['resolved_at'] if not f['overview']['position'] else None
        return bool(stamp and stamp <= now and (not start or start <= stamp) and (not end or stamp <= end))

    selected = cases if exact else [case for case in cases if included(case.complaint_timing)]
    positions = ['Opened', 'Acknowledged', 'Returned', 'Actioned', 'Closed']
    keys = ['waiting', 'acknowledged', 'returned', 'verification', 'closed']
    if follow:
        positions.pop()
        keys.pop()
    def bars(title, labels, values, colors, context):
        return dict(_section(title, labels, [{'label': 'Cases', 'values': values}], kind='chart',
                             context=context), type='bar', colors=colors)

    blue, green, amber, red, purple = '#2481cc', '#168354', '#c2820a', '#d14343', '#9461c3'
    position = bars('Current position', positions, [c[k] for k in keys], [blue, amber, red, purple, green],
                    f'{receiver} handles opened, acknowledged and returned complaints. {verifier} verifies actioned cases.')
    periods = data['periods']
    labels = [complaint_date(date.fromisoformat(p['label'])) if grouping == 'day'
              else datetime.strptime(p['label'], '%Y-%m').strftime('%b-%Y') if grouping == 'month'
              else p['label'] for p in periods]
    tables, notices, attention = [], [], []
    if window:
        notices.append('Outcomes reflect the latest known status of complaints reported in each period.')
        if window['coverage'] == 'current':
            cutoff = datetime.fromisoformat(window['stop'])
            notices.append(f'Reports through {complaint_date(cutoff)} {cutoff:%H:%M} EAT.')
        if window['paired_stop'] != window['stop']:
            capped = datetime.fromisoformat(window['paired_stop']) - tick
            notices.append(f'The previous period was shorter. Changes compare through {complaint_date(capped)}. Headline totals include the full selection.')
    if drill:
        notices.append('Excel uses the exact selected filters.')
    if follow:
        comparison['label'] = 'Current snapshot'
        if c['unanswered']:
            attention.append(f"{c['unanswered']} without a recorded {receiver} response.")
    def table(title, header, rows, context=''):
        tables.append(dict(_section(title, list(rows), [{'label': 'Cases', 'values': list(rows.values())}],
                                    context=context), label_header=header))
    def trend(title, datasets, context):
        return dict(_section(title, labels, datasets, kind='chart', context=context),
                    temporal=True, colors=[blue, green], type='line' if len(labels)>1 else 'bar')

    eligibility = ''
    if follow:
        sentence = f"{c['active'] - c['verification']} awaiting {receiver} action · {c['verification']} awaiting {verifier} verification."
        graphs = [position, bars('Deadline', ['Within target', 'Due in 24h', 'Late up to 3d', 'Late >3-7d', 'Late >7d', 'Unknown'],
                  [c['band_'+k] for k in ('within','soon','late3','late7','critical','unknown')],
                  [green, amber, red, '#a32438', purple, '#8190a1'], 'Original deadlines continue through verification.')]
        table('Overdue by responsibility', 'Team', {receiver+' action': c['overdue']-c['verification_overdue'],
                                                    verifier+' verification': c['verification_overdue']})

    else:
        sentence = ('Current positions for complaints ' + ('reported' if data['basis']=='reported' else 'closed') +
                    ' in the selected period.')
        if exact and preset == 'complaints':
            sentence = 'Current positions for the selected complaints.'
            summary.pop('Reported', None)
            summary = {'Selected': c['all'], **summary}
        eligibility = (f"Action SLA met by {c['met']} of {c['eligible']} timed cases." if c['eligible']
                       else 'Action SLA unavailable for this selection.')
        rated = c['closed'] + c['verification']
        eligible = [case.complaint_timing['overview'] for case in selected
                    if case.complaint_timing['overview']['met'] is not None]
        facts['targets_hours'] = sorted({r['target'] for r in eligible if r['target']})
        if rated:
            eligibility += f" Scored {c['eligible']} of {rated} Actioned or Closed cases."
            missing = sum(case.complaint_timing['overview']['action'] is not None
                          and case.complaint_timing['overview']['met'] is None for case in selected)
            if missing:
                eligibility += f' {missing} without a target.'
            if rated - c['eligible'] - missing:
                eligibility += f" {rated - c['eligible'] - missing} without reliable app action timing."
        if times.get('response_time'):
            value, sample = times['response_time']
            facts.update(response_count=sample, response_hours=value)
        if c['missed']:
            attention.append(f"{c['missed']} of {c['eligible']} missed the action target ({100*c['missed']/c['eligible']:.0f}%).")
        if start and not exact and data['basis']=='reported':
            older = [case.complaint_timing for case in cases if case.complaint_timing['reported_at']
                     and case.complaint_timing['reported_at'] < start]
            def during(stamp):
                return stamp and start <= stamp <= min(now, end or now)
            actions = sum(any(during(t) for t in f['actions']) for f in older)
            closed = [case.complaint_timing for case in cases if any(during(t) for t in case.complaint_timing['closures'])]
            closures = sum(bool(f['reported_at'] and f['reported_at'] < start) for f in closed)
            same = sum(bool(during(f['reported_at'])) for f in closed)
            other = len(closed) - same - closures
            facts.update(reported_resolved=same, older_resolved=closures, other_resolved=other, resolved=len(closed))
            if actions or closures:
                notices.append(f'Older complaints during this period · {actions} actioned · {closures} closed.')
            if other:
                notices.append(f'{other} closed with unknown or inconsistent report dates.')
        if preset == 'cmp_tat':
            graphs = []
            for title, pair in [('Response and action', [('First response','response_time'),('Action','action')]),
                                ('Verification and total', [('Verification','verification_time'),('Total','total_time')])]:
                series = [{'label': name, 'values': [p['values'].get(k, [None])[0] for p in periods]} for name,k in pair]
                peak = max((v for d in series for v in d['values'] if v is not None), default=0)
                unit, scale = ('minutes',60) if peak < 1 else ('days',1/24) if peak >= 24 else ('hours',1)
                for d in series:
                    d['values'] = [round(v*scale, 2) if v is not None else None for v in d['values']]
                graphs.append(dict(trend(title, series, f'Median {unit} by reported date.'), unit=unit))
            table('Timing coverage', 'Stage', {name: times.get(k,[None,0])[1] for name,k in
                  [('First response','response_time'),('Action','action'),('Verification','verification_time'),('Total','total_time')]})
            table('Verification outcomes', 'Outcome', {'Accepted first time':c['accepted'], 'Returned for action':c['rejected'],
                  'Returned multiple times':c['multiple']}, 'Each complaint counts once per row.')
        else:
            graphs = [position, trend('Reported vs closed', [{'label':name,'values':[p[k] for p in periods]}
                      for name,k in [('Reported','received'),('Closed','resolved')]], f'Cases per {grouping} by event date. Closures can include older cases.')]

    if c['overdue']:
        attention.append(f"{c['overdue']} past the overall deadline.")
    if preset != 'cmp_tat':
        for name, title in [('categories','Complaint types'),('branches','Branches')]:
            if name == 'branches' and hb:
                continue
            rows = data[name]
            if len(rows) > 5:
                rest = {key: sum(r.get(key, 0) for r in rows[5:]) for key in ('all', 'overdue', 'closed')}
                rows = rows[:5] + [dict(rest, label='Other' if all(r['label'] != 'Other' for r in rows[:5]) else 'Remaining')]
            if rows:
                tables.append(_section(title, [r['label'] for r in rows],
                    [{'label': label, 'values':[r.get(key,0) for r in rows]} for key,label in
                     [('all','Cases'),('overdue','Overdue'),('closed','Closed')] if not (follow and key=='closed')],
                    context='Top five by volume.'))
    if preset == 'complaints':
        sentence += f" {c['repeat']} linked repeats."
    if filters.get('historical_scope') == 'include':
        notices.append('Historical timing is estimated and excluded from app performance.')
        for key, label in [('historical_response_time','First response'),('historical_total_time','Total')]:
            if key in times:
                value, n = times[key]
                notices.append(f'Historical {label.lower()} · median {value:g} hours ({n} cases).')
    result = dict(summary=summary, charts=graphs, email_sections=graphs+tables, comparison=comparison,
                  notices=notices, management=facts, overview_email=True, sentence=sentence,
                  eligibility=eligibility, attention=attention)
    if include_rows:
        result['_cases'] = selected
    return result
