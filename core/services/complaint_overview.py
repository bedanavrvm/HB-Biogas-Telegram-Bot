"""Telegram overview, selection and export share the same event clock."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from .complaint_timing import NAIROBI, median_hours, period_bucket

BANDS = ('within', 'soon', 'late3', 'late7', 'critical', 'unknown')
POSITIONS = ('waiting', 'acknowledged', 'returned', 'verification')
METRICS = {'all', 'active', 'closed', 'overdue', 'action', 'eligible', 'met', 'missed',
           'verification_time', 'total_time', 'response_time', 'unanswered', 'repeat',
           'accepted', 'rejected', 'multiple', 'backlog', 'response_eligible'}
METRICS.update('band_' + key for key in BANDS)
METRICS.update(key + suffix for key in POSITIONS for suffix in ('', '_overdue', '_other'))


def enrich(case, facts, events, start, now):
    control = case.complaint_control
    flow = getattr(control, 'workflow', None)
    native = not facts['historical']
    staged = native and flow and flow.version == 2
    status = case.complaint_status
    closed = status == 'Closed'
    valid = bool(staged and start and start <= now)
    action = review = timedelta()
    cursor = start
    fixing = True
    last = first = None
    returns = 0
    for old, new, stamp in events:
        if not valid or old == new:
            continue
        if stamp < cursor or stamp > now or (closed and case.date_resolved and stamp > case.date_resolved and new != 'Closed'):
            valid = False
            break
        if new == 'Actioned':
            if not fixing:
                valid = False
                break
            action += stamp - cursor
            cursor = last = stamp
            fixing = False
        elif old == 'Actioned' and new in ('Open', 'Closed'):
            if fixing:
                valid = False
                break
            first = first or ('accepted' if new == 'Closed' else 'rejected')
            if new == 'Open':
                returns += 1
                review += stamp - cursor
                cursor = stamp
                fixing = True
        elif new in ('Closed', 'Reopened'):
            valid = False
    done = status in ('Actioned', 'Closed')
    valid = valid and fixing != done and (not closed or (
        case.date_resolved and cursor <= case.date_resolved <= now and events and events[-1][1] == 'Closed'))
    if valid and done:
        review += (case.date_resolved if closed else now) - cursor
    target = facts['target_hours'] if native and facts['target_basis'] == 'captured' else None
    action_hours = action.total_seconds() / 3600 if valid and done else None
    due = control.sla_due_at if native and not closed and start and start <= now else None
    left = (due - now).total_seconds() / 3600 if due else None
    band = ('unknown' if left is None else 'within' if left > 24 else 'soon' if left >= 0
            else 'late3' if left >= -72 else 'late7' if left >= -168 else 'critical')
    position = ('verification' if status == 'Actioned' else 'acknowledged' if status == 'Acknowledged'
                else 'returned' if facts['returned'] else 'waiting')
    prior = flow.repeat_of if flow and flow.repeat_of_id else None
    if prior and (prior.addressed_to != control.addressed_to or prior.parsed_message.group_id != case.group_id):
        prior = None
    previous = prior.parsed_message.date_resolved if prior else None
    facts['overview'] = {
        'action': action_hours, 'actioned_at': last if valid else None,
        'verification_time': review.total_seconds() / 3600 if valid and closed else None,
        'total_time': facts['resolution_hours'], 'response_time': facts['first_response_hours'],
        'position': None if closed else position, 'band': None if closed else band,
        'overdue': max(0, -left) if left is not None else None,
        'target': target, 'met': action_hours <= target if target and action_hours is not None else None,
        'first': first if valid else None, 'returns': returns if valid else None,
        'repeat': prior.reference_number if prior else '',
        'interval': (start - previous).total_seconds() / 3600 if previous and start and start >= previous else None,
    }


def selected(facts, key):
    row = facts['overview']
    if key == 'all':
        return True
    if key in ('action', 'total_time', 'verification_time', 'response_time'):
        return row[key] is not None
    if key.startswith('band_'):
        return row['band'] == key[5:]
    if key.split('_')[0] in POSITIONS:
        return row['position'] == key.split('_')[0] and (
            '_' not in key or bool(row['overdue']) == key.endswith('_overdue'))
    return flags(row, facts['historical'])[key]


def flags(row, historical):
    return {
        'all': True, 'active': bool(row['position']), 'closed': not row['position'], 'overdue': bool(row['overdue']),
        'eligible': row['met'] is not None, 'met': row['met'] is True, 'missed': row['met'] is False,
        'unanswered': not historical and row['response_time'] is None,
        'response_eligible': not historical, 'repeat': bool(row['repeat']),
        'accepted': row['first'] == 'accepted', 'rejected': row['first'] == 'rejected',
        'multiple': (row['returns'] or 0) > 1,
    }


def outstanding(facts, at):
    return bool(facts['reported_at'] and facts['reported_at'] <= at and
                sum(t <= at for t in facts['closures']) <= sum(t <= at for t in facts['reopened']))


def summarize(cases, filters, start, end, grouping, now, limit, *, collect_points=True, preselected=False):
    from .complaint_cases import ComplaintCaseError
    basis = filters.get('date_basis') or 'reported'
    counts, branches, types = Counter(), defaultdict(Counter), defaultdict(Counter)
    times, category_times = defaultdict(list), defaultdict(list)
    series, activity = defaultdict(lambda: defaultdict(list)), defaultdict(Counter)
    changes, points = Counter(), []
    reliable = True
    opening = 0

    def inside(t):
        return t and t <= now and (not start or t >= start) and (not end or t <= end)

    def bucket(t):
        return period_bucket(t, grouping)

    for case in cases:
        f = case.complaint_timing
        r = f['overview']
        reported = f['reported_at']
        if (not reported or reported > now or len(f['closures']) - len(f['reopened']) != int(not r['position'])
                or any(t < reported for t in f['closures'] + f['reopened'])):
            reliable = False
        for stamp, delta in [(reported, 1), *((t, 1) for t in f['reopened']), *((t, -1) for t in f['closures'])]:
            if inside(stamp):
                changes[bucket(stamp)] += delta
                activity[bucket(stamp)]
            elif stamp and start and stamp < start:
                opening += delta
        if inside(reported):
            activity[bucket(reported)]['received'] += 1
        for label in {bucket(t) for t in f['closures'] if inside(t)}:
            activity[label]['resolved'] += 1
        stamp = reported if basis == 'reported' else f['resolved_at'] if not r['position'] else None
        if not preselected and not inside(stamp):
            continue
        label = bucket(stamp) if inside(stamp) else None
        if label:
            activity.setdefault(label, Counter())
        control = case.complaint_control
        category = (control.category.label if control.category_id else case.complaint_category) or 'Not provided'
        branch = (control.branch_ref.name if control.branch_ref_id else case.branch_region) or 'Not provided'
        historical = f['historical']
        for key, matches in flags(r, historical).items():
            if matches:
                counts[key] += 1
                branches[branch][key] += 1
                types[category][key] += 1
        if r['position']:
            counts[r['position']] += 1
            counts[r['position'] + '_overdue'] += int(bool(r['overdue']))
            counts['band_' + r['band']] += 1
            branches[branch][r['position']] += 1
        counts['return_events'] += r['returns'] or 0
        if r['interval'] is not None:
            times['interval'].append(r['interval'])
        if r['action'] is not None:
            category_times[category].append(r['action'])
        for key in ('action', 'verification_time', 'total_time', 'response_time'):
            if r[key] is None:
                continue
            name = ('historical_' if historical else '') + key
            times[name].append(r[key])
            series[label][name].append(r[key])
            if collect_points and key != 'response_time':
                points.append(dict(id=str(case.pk), reference=control.reference_number,
                    date=bucket_day(stamp), hours=r[key], metric=name, met=r['met'], target=r['target']))
    periods = []
    if activity or (start and start <= now and opening):
        first = bucket(start) if start else min(activity)
        last = bucket(min(end or now, now)) if end or opening or start else max(activity)
        cursor = datetime.fromisoformat(first + ('-01-01' if len(first) == 4 else '-01' if len(first) == 7 else '')).replace(tzinfo=NAIROBI)
        while bucket(cursor) <= last:
            if len(periods) >= limit:
                raise ComplaintCaseError('Narrow the date range or choose a broader time grouping.')
            label = bucket(cursor)
            opening += changes[label]
            periods.append(dict(label=label, received=activity[label]['received'], resolved=activity[label]['resolved'],
                backlog=opening if reliable else None,
                values={key: [median_hours(v), len(v)] for key, v in series[label].items()}))
            if grouping == 'year':
                cursor = cursor.replace(year=cursor.year + 1)
            elif grouping == 'month':
                cursor = cursor.replace(year=cursor.year + (cursor.month == 12), month=cursor.month % 12 + 1)
            else:
                cursor += timedelta(days=7 if grouping == 'week' else 1)
    return dict(counts=counts, periods=periods, points=points, basis=basis,
        times={key: [median_hours(v), len(v)] for key, v in times.items()},
        categories=[dict(label=k, **v, hours=median_hours(category_times[k]), samples=len(category_times[k]))
                    for k, v in sorted(types.items(), key=lambda item: -item[1]['all'])],
        branches=[] if filters.get('reporting_team') == 'HB' else [dict(label=k, **v) for k, v in branches.items()])


def bucket_day(stamp):
    return stamp.astimezone(NAIROBI).date().isoformat()
