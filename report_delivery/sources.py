"""Workflow-owned read adapters; delivery never joins customer identities."""
from django.core.exceptions import ValidationError
from django.utils import timezone

PRESETS = {'jawabu_portal': ['pipeline', 'outcomes', 'finance'], 'tat_tracker': ['tat'],
           'complaint_cases': ['complaints', 'cmp_tat', 'cmp_open']}
PRESET_DETAILS = {
    'pipeline': ('Pipeline', 'Current positions across the selected scope.'),
    'outcomes': ('Outcomes', 'Activity by milestone date, including earlier intakes.'),
    'finance': ('Finance', 'Orders and invoices in the period, using current recorded amounts.'),
    'tat': ('TAT outcomes', 'Completed-period turnaround and outcomes.'),
    'complaints': ('Summary', 'Reported complaints, current positions, action targets and trends.'),
    'cmp_tat': ('Turnaround performance', 'First response, action, verification and returns for complaints reported in the period.'),
    'cmp_open': ('Open-case follow-up', 'All currently unresolved complaints, including older cases.'),
}


PERIOD_FIELDS = ('reporting_period', 'coverage', 'comparison')
PERIOD_PRESETS = ('complaints', 'cmp_tat', 'outcomes', 'finance')


def validate_source(schedule):
    options = [getattr(schedule, key, '') for key in PERIOD_FIELDS]
    if any(options) and (schedule.preset not in PERIOD_PRESETS or not all(options)):
        raise ValidationError('Choose period, coverage and comparison together for a period-based report.')
    if schedule.preset not in PRESETS.get(schedule.workflow, []):
        raise ValidationError('Choose a report belonging to this app.')
    if schedule.workflow != 'jawabu_portal' and schedule.county:
        raise ValidationError('County filtering is currently available for Portal email reports only.')
    team = getattr(schedule, 'reporting_team', '')
    if team and (schedule.workflow != 'complaint_cases' or team not in ('JBL', 'HB')):
        raise ValidationError('Choose a valid Complaints reporting team.')
    if team == 'HB' and schedule.branch:
        raise ValidationError('HB reports require group-wide access.')
    if schedule.workflow == 'complaint_cases' and schedule.product:
        raise ValidationError('Complaints are not grouped by loan product.')


def capture_workflow_report(schedule, configuration):
    validate_source(schedule)
    period = configuration.get('period')
    window = configuration.get('window')
    if window and any(window.get(k) != getattr(schedule, k) for k in PERIOD_FIELDS):
        raise ValidationError('Report period settings changed.')
    if not period:
        raise ValidationError('A completed reporting period is required.')
    filters = {'date_from': period['from'], 'date_to': period['to'], 'branch': schedule.branch}
    if schedule.workflow == 'tat_tracker':
        from core.services.tat_reporting import report_summary, report_cases
        filters.update(group=str(schedule.group_configuration.group_id), product=schedule.product,
                       view='performance', granularity='month' if schedule.frequency in {'quarterly', 'yearly'} else 'day',
                       insight='trend', include_options=False)
        overview = report_summary(schedule.authorized_by, filters)
        metrics = overview.get('metrics', {})
        labels = {'created': 'Cases received', 'finished': 'Completed cases', 'disbursed': 'Disbursed',
                  'declined': 'Declined', 'sla_met_percent': 'Within or near target (%)',
                  'median_tat_minutes': 'Median TAT (minutes)', 'p90_tat_minutes': '90th percentile TAT (minutes)',
                  'target_unavailable': 'No target available'}
        summary = {label: metrics.get(key) for key, label in labels.items()}
        chart = overview.get('charts', {}).get('trend', {})
        charts = [{'title': chart.get('title', 'TAT outcomes'), 'labels': chart.get('labels', []),
                   'datasets': [{'label': s.get('label', ''), 'values': s.get('values', s.get('data', []))} for s in chart.get('series', [])],
                   'type': 'line', 'unit': chart.get('unit', 'cases'), 'context': chart.get('subtitle', '')}]
        rows, total = [], 0
        for page in range(1, 21):
            result = report_cases(schedule.authorized_by, {**filters, 'page': page, 'page_size': 100})
            rows.extend(result['results']); total = result['count']
            if len(rows) >= total:
                break
        columns = [('case_id', 'Reference'), ('client_name', 'Customer'), ('branch', 'Branch'),
                   ('product_label', 'Product'), ('status', 'Status'), ('current_stage', 'Current stage'),
                   ('created_at', 'Case created'), ('finished_at', 'Case finished'), ('elapsed_minutes', 'TAT (minutes)'), ('sla_state', 'Target result')]
    else:
        from base64 import b64encode
        from core.services.complaint_register import _report_queryset, register_workbook
        from .complaint_reports import complaint_email_projection
        filters['group_id'] = str(schedule.group_configuration.group_id)
        filters['reporting_team'] = schedule.reporting_team or 'JBL'
        filters['date_mode'] = {'daily': 'day', 'weekly': 'week', 'monthly': 'month', 'quarterly': 'quarter', 'yearly': 'year'}[schedule.reporting_period or schedule.frequency]
        base = _report_queryset().filter(group_id=filters['group_id']).order_by('-timestamp', '-pk')
        now = timezone.now()
        projection = complaint_email_projection(base, filters, preset=schedule.preset, now=now, include_rows=True, window=window)
        cases = projection.pop('_cases')
        workbook, exported, _ = register_workbook(cases[:2000], filters, overview=True)
        return {**projection, 'preset': schedule.preset, 'period': period, 'rows': [],
                'total_rows': len(cases), 'export_limit': 2000, 'exported_rows': exported,
                'xlsx_content': b64encode(workbook).decode(), 'applied_filters': filters, 'run_at': now.isoformat()}
    result = {'preset': schedule.preset, 'period': period, 'summary': summary, 'charts': charts,
            'rows': rows, 'total_rows': total, 'export_limit': 2000,
            'columns': [{'key': key, 'label': label, 'type': 'number' if key == 'elapsed_minutes' else 'text',
                         **({'number_format': '0.00'} if key == 'elapsed_minutes' else {})} for key, label in columns],
            'applied_filters': filters, 'run_at': timezone.now().isoformat()}
    return result
