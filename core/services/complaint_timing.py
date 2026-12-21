"""Read-only complaint timing facts shared by reports and case presentation.

Targets use elapsed calendar time. History reads are batched, never one query
per complaint. No current staff grants are used to guess historical HB roles.
"""
from collections import defaultdict
from itertools import islice
from statistics import median
from zoneinfo import ZoneInfo
from datetime import datetime, timedelta

from django.utils import timezone

from core.models import CaseUpdate, ComplianceAuditEvent, ComplaintCaseEvent

NAIROBI = ZoneInfo('Africa/Nairobi')
AGE_BUCKETS = (
    ('under_3', 'Under 3 days', 0, 3),
    ('3_7', '3–7 days', 3, 8),
    ('8_14', '8–14 days', 8, 15),
    ('over_14', 'Over 14 days', 15, None),
)


def elapsed_days(case, *, now=None):
    start = case.timestamp or case.created_at
    end = case.date_resolved if case.complaint_status == 'Closed' else (now or timezone.now())
    return int((end-start).total_seconds()//86400) if start and end and start <= end <= (now or timezone.now()) else None


def case_timing(control, case, *, now=None):
    now = now or timezone.now()
    from core.services.report_provenance import is_historical
    start = case.timestamp if is_historical(case) else control.sla_started_at or case.timestamp or case.created_at
    closed = case.complaint_status == 'Closed'
    end = case.date_resolved if closed else now
    seconds = (end - start).total_seconds() if start and end else None
    if seconds is not None and (seconds < 0 or end > now):
        seconds = None
    historical = is_historical(case)
    captured = not historical
    target = control.sla_target_hours if captured else {'high': 24, 'normal': 72, 'low': 120}.get(control.priority)
    comparison = (seconds <= target * 3600) if closed and seconds is not None and target and target > 0 else None
    resolution = seconds / 3600 if closed and seconds is not None else None
    return {
        'historical': historical,
        'target_basis': 'captured' if captured and target else 'current_target_estimate' if target else 'unavailable',
        'estimated_on_time': comparison if not captured else None,
        'target_hours': target,
        'timing_note': 'Historical — may be inaccurate; approximate duration from recorded dates; current target estimate.' if historical else 'Recorded workflow timing' if captured else 'App estimate — target not captured at intake; current target comparison.',
        'elapsed_seconds': seconds,
        'resolution_hours': resolution,
        'on_time': comparison if captured or historical else None,
    }


def hydrate_timing(cases, *, now=None, overview=False):
    """Attach facts with three bounded queries: updates, actor audit and original targets."""
    now = now or timezone.now()
    updates = list(CaseUpdate.objects.filter(parsed_message_id__in=[case.pk for case in cases])
                   .order_by('created_at', 'pk').values('id', 'parsed_message_id', 'created_at',
                       'old_status', 'new_status', 'source', 'client_request_id'))
    evidence = dict(ComplianceAuditEvent.objects.filter(
        workflow='complaint_cases', source_model='CaseUpdate',
        source_event_id__in=[str(item['id']) for item in updates],
    ).values_list('source_event_id', 'metadata'))
    histories = defaultdict(list)
    targets = {}
    for case_id, snapshot, version, hours in ComplaintCaseEvent.objects.filter(
            case__parsed_message_id__in=[case.pk for case in cases], action='created'
    ).order_by('created_at', 'pk').values_list('case__parsed_message_id', 'after_values', 'case__workflow__version', 'case__sla_target_hours'):
        targets.setdefault(case_id, hours if version == 2 else snapshot.get('sla_target_hours'))
    for item in updates:
        histories[item['parsed_message_id']].append(item)
    for case in cases:
        from core.services.report_provenance import is_historical
        start = case.timestamp if is_historical(case) else case.complaint_control.sla_started_at or case.timestamp or case.created_at
        facts = case_timing(case.complaint_control, case, now=now)
        if not facts['historical']:
            target = targets.get(case.pk)
            captured = isinstance(target, (int, float)) and not isinstance(target, bool) and target > 0
            if not captured:
                target = {'high':24, 'normal':72, 'low':120}.get(case.complaint_control.priority)
            comparison = (facts['resolution_hours'] <= target) if facts['resolution_hours'] is not None and target else None
            facts.update(target_hours=target, target_basis='captured' if captured else 'current_target_estimate' if target else 'unavailable',
                on_time=comparison if captured else None, estimated_on_time=comparison if not captured else None,
                timing_note='Recorded workflow timing; captured target' if captured else 'App estimate — target not retained at intake; current target comparison.')
        closures, reopened, returned, responses, seen = [], [], [], [], set()
        events = []
        for item in histories[case.pk]:
            stamp = item['created_at']
            if not start or stamp < start or stamp > now:
                continue
            key = item['client_request_id'] or str(item['id'])
            if key in seen:
                continue
            seen.add(key)
            if overview and item['source'] == 'mini_app' and item['old_status'] != item['new_status']:
                events.append((item['old_status'], item['new_status'], stamp))
            closing = item['new_status'] == 'Closed' and item['old_status'] != 'Closed' and item['source'] not in ('mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment')
            if closing:
                closures.append(stamp)
            if item['old_status'] == 'Closed' and item['new_status'] == 'Reopened':
                reopened.append(stamp)
            if item['source'] == 'mini_app' and item['old_status'] == 'Actioned' and item['new_status'] == 'Open':
                returned.append(stamp)
            metadata = evidence.get(str(item['id']), {}) or {}
            hb = metadata.get('actor_affiliation') == 'HB' or (
                'actor_affiliation' not in metadata and metadata.get('actor_role') == 'HB_STAFF')
            affiliation = metadata.get('actor_affiliation', 'HB' if hb else '')
            response = (closing or item['source'] == 'mini_app_comment'
                        or (item['source'] == 'mini_app' and item['new_status'] == 'Actioned'))
            if overview:
                response = response or item['source'] == 'browser_staff_comment' or (
                    item['source'] == 'mini_app' and item['new_status'] == 'Acknowledged')
            if affiliation == case.complaint_control.addressed_to and response:
                responses.append(stamp)
        # Old imported cases may have a final date but no state history.
        if not closures and case.complaint_status == 'Closed' and facts['resolution_hours'] is not None:
            closures.append(case.date_resolved)
        facts.update({
            'reported_at': case.timestamp if facts['historical'] else case.timestamp or case.created_at, 'resolved_at': case.date_resolved,
            'closures': closures, 'reopened': reopened, 'returned': returned,
            'first_resolution_hours': (closures[0] - start).total_seconds() / 3600 if closures else None,
            'response_at': responses[0] if responses else None,
            'first_response_hours': (responses[0] - start).total_seconds() / 3600 if responses else None,
            'hb_response_hours': (responses[0] - start).total_seconds() / 3600 if responses and case.complaint_control.addressed_to == 'HB' else None,
            'age_bucket': next((key for key, _label, low, high in AGE_BUCKETS
                if facts['elapsed_seconds'] is not None and facts['elapsed_seconds'] >= low * 86400
                and (high is None or facts['elapsed_seconds'] < high * 86400)), None),
        })
        if overview:
            from .complaint_overview import enrich
            facts['actions'] = [stamp for _, new, stamp in events if new == 'Actioned']
            enrich(case, facts, events, start, now)
        case.complaint_timing = facts
    return cases


def timed_cases(queryset, *, now=None, overview=False):
    if overview:
        queryset = queryset.select_related('complaint_control__workflow__repeat_of__parsed_message')
    now = now or timezone.now()
    iterator = (queryset if queryset.ordered else queryset.order_by('pk')).iterator(chunk_size=500)
    while batch := list(islice(iterator, 500)):
        yield from hydrate_timing(batch, now=now, overview=overview)


def median_hours(values):
    values = [value for value in values if value is not None]
    return round(median(values), 2) if values else None


def period_bucket(stamp, granularity):
    stamp = stamp.astimezone(NAIROBI)
    if granularity == 'week':
        from datetime import timedelta
        stamp -= timedelta(days=stamp.weekday())
    return stamp.strftime({'day': '%Y-%m-%d', 'week': '%Y-%m-%d', 'month': '%Y-%m', 'year': '%Y'}[granularity])


def matches_timing(case, filters, date_from, date_to):
    facts = case.complaint_timing
    metric = filters.get('metric') or ''
    basis = filters.get('date_basis') or 'reported'
    if metric == 'reported_closed' and case.complaint_status != 'Closed':
        return False
    if metric == 'reported_open' and case.complaint_status == 'Closed':
        return False
    if metric == 'open_age':
        if case.complaint_status == 'Closed' or facts['age_bucket'] != filters.get('metric_value'):
            return False
    if metric in {'resolution', 'on_time', 'late'} and facts['resolution_hours'] is None:
        return False
    if metric in {'on_time', 'late'} and facts['on_time'] is not (metric == 'on_time'):
        return False
    if metric in {'hb_response', 'first_response'} and facts['first_response_hours'] is None:
        return False
    dates = {
        'reported': [facts['reported_at']], 'resolved': [facts['resolved_at']] if case.complaint_status == 'Closed' else [],
        'response': [facts['response_at']], 'closures': facts['closures'], 'reopened': facts['reopened'], 'returned': facts['returned'],
    }[basis]
    return any(stamp is not None and (date_from is None or stamp >= date_from)
               and (date_to is None or stamp <= date_to) for stamp in dates)


def timing_summary(cases, *, date_from=None, date_to=None, granularity='month', now=None):
    """Aggregate no-PII chart payloads from shared, already-filtered facts."""
    now = now or timezone.now()
    def within(stamp):
        return stamp is not None and stamp <= now and (date_from is None or stamp >= date_from) and (date_to is None or stamp <= date_to)
    activity, resolutions, responses, reopenings = defaultdict(lambda: {'received': 0, 'resolved': 0}), defaultdict(list), defaultdict(list), defaultdict(set)
    reported_outcomes = defaultdict(lambda: {'closed': 0, 'open': 0})
    categories, ages = defaultdict(list), {key: 0 for key, *_ in AGE_BUCKETS}
    on_time = late = resolution_excluded = response_excluded = age_excluded = 0
    resolution_values, response_values = [], []
    points, returns = [], defaultdict(set)
    for case in cases:
        facts = case.complaint_timing
        if within(facts['reported_at']):
            activity[period_bucket(facts['reported_at'], granularity)]['received'] += 1
            outcome = 'closed' if case.complaint_status == 'Closed' else 'open'
            reported_outcomes[period_bucket(facts['reported_at'], granularity)][outcome] += 1
            if case.complaint_status != 'Closed':
                if facts['age_bucket']:
                    ages[facts['age_bucket']] += 1
                else:
                    age_excluded += 1
            if facts['first_response_hours'] is None:
                response_excluded += 1
        # Deduplicate at the requested granularity, not by summing daily counts.
        for bucket in {period_bucket(stamp, granularity) for stamp in facts['closures'] if within(stamp)}:
            activity[bucket]['resolved'] += 1
        for stamp in facts['returned']:
            if within(stamp):
                returns[period_bucket(stamp, granularity)].add(case.pk)
        for stamp in facts['reopened']:
            if within(stamp):
                reopenings[period_bucket(stamp, granularity)].add(case.pk)
        if case.complaint_status == 'Closed' and within(facts['resolved_at']):
            value = facts['resolution_hours']
            if value is None:
                resolution_excluded += 1
            else:
                resolution_values.append(value)
                points.append({'id': str(case.pk), 'reference': case.complaint_control.reference_number,
                    'date': period_bucket(facts['resolved_at'], 'day'), 'hours': value, 'target': facts['target_hours']})
                resolutions[period_bucket(facts['resolved_at'], granularity)].append(value)
                label = case.complaint_control.category.label if case.complaint_control.category_id else case.complaint_category or 'Not provided'
                categories[label].append(value)
                if facts['on_time'] is True:
                    on_time += 1
                elif facts['on_time'] is False:
                    late += 1
        if within(facts['response_at']) and facts['first_response_hours'] is not None:
            response_values.append(facts['first_response_hours'])
            responses[period_bucket(facts['response_at'], granularity)].append(facts['first_response_hours'])
        if case.complaint_status == 'Closed' and facts['resolved_at'] is None:
            resolution_excluded += 1
    def trend(rows):
        return [{'label': label, 'hours': median_hours(values), 'count': len(values)} for label, values in sorted(rows.items())]
    if activity:
        first = period_bucket(date_from, granularity) if date_from else min(activity)
        last = period_bucket(min(date_to, now), granularity) if date_to else max(activity)
        cursor = datetime.fromisoformat(first + ('-01-01' if len(first) == 4 else '-01' if len(first) == 7 else '')).replace(tzinfo=NAIROBI)
        # The report service rejects >366 buckets. Bound filling here as well.
        while period_bucket(cursor, granularity) <= last and len(activity) <= 366:
            activity[period_bucket(cursor, granularity)]
            if granularity == 'year':
                cursor = cursor.replace(year=cursor.year + 1)
            elif granularity == 'month':
                cursor = cursor.replace(year=cursor.year + (cursor.month == 12), month=cursor.month % 12 + 1)
            else:
                cursor += timedelta(days=7 if granularity == 'week' else 1)
    return {
        'calculated_at': now.isoformat(),
        'timing': {
            'median_resolution_hours': median_hours(resolution_values), 'resolution_count': len(resolution_values),
            'resolution_excluded': resolution_excluded, 'median_response_hours': median_hours(response_values),
            'response_count': len(response_values), 'response_unavailable': response_excluded,
            'on_time': on_time, 'late': late,
            'on_time_percent': round(on_time * 100 / (on_time + late), 1) if on_time + late else None,
            'target_unavailable': len(resolution_values) - on_time - late, 'age_unavailable': age_excluded,
        },
        'activity': [{'label': label, **counts} for label, counts in sorted(activity.items())],
        'reported_outcomes': [{'label': label, **counts} for label, counts in sorted(reported_outcomes.items())],
        'open_age': [{'key': key, 'label': label, 'count': ages[key]} for key, label, *_ in AGE_BUCKETS],
        'resolution_trend': trend(resolutions), 'response_trend': trend(responses),
        'resolution_by_category': [{'label': label, 'hours': median_hours(values), 'count': len(values)}
            for label, values in sorted(categories.items(), key=lambda item: (-median(item[1]), item[0]))],
        'resolution_points': points,
        'returns': [{'label': label, 'count': len(ids)} for label, ids in sorted(returns.items())],
        'reopenings': [{'label': label, 'count': len(ids)} for label, ids in sorted(reopenings.items())],
    }
