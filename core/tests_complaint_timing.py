"""Synthetic, local-only complaint reporting/timing regression cases."""
from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from zoneinfo import ZoneInfo
from unittest.mock import patch

from django.test import TestCase
from django.contrib.auth import get_user_model
from openpyxl import load_workbook

from core.models import RawMessage, ProcessedMessage, ParsedMessage, ComplaintCaseControl, CaseUpdate
from core.services.complaint_timing import case_timing, hydrate_timing, timing_summary, period_bucket
from core.services.complaint_register import (
    complaint_report_page, complaint_report_summary, export_register_xlsx,
    encode_export_filters, decode_export_filters, validate_report_filters,
)
from core.services.complaint_cases import ComplaintCaseError
from core.services.compliance_audit import record_event


class ComplaintTimingTests(TestCase):
    now = datetime(2026, 10, 2, 12, tzinfo=ZoneInfo('Africa/Nairobi'))

    def setUp(self):
        # Reused PostgreSQL databases may have been flushed by transaction tests.
        # Keep real audit writes independent of migration-seeded fixture order.
        from core.models import ComplianceAuditChainState
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        # Table drill-down uses the same clock as the synthetic timing facts.
        self.enterContext(patch('django.utils.timezone.now', return_value=self.now))

    def test_age_uses_complete_days_across_month_boundary_and_stops_on_closure(self):
        from core.services.complaint_timing import elapsed_days
        case = self.make_case()
        case.timestamp = datetime(2026, 11, 30, 23, 30, tzinfo=ZoneInfo('Africa/Nairobi'))
        for hours, expected in [(1, 0), (23, 0), (24, 1), (119, 4), (120, 5)]:
            self.assertEqual(elapsed_days(case, now=case.timestamp + timedelta(hours=hours)), expected)
        case.complaint_status = 'Closed'
        case.date_resolved = case.timestamp + timedelta(hours=25)
        self.assertEqual(elapsed_days(case, now=case.timestamp + timedelta(days=5)), 1)

    def make_case(self, *, hours=48, closed=False, duration=24, target=24):
        index = ParsedMessage.objects.count() + 1
        raw = RawMessage.objects.create(telegram_message_id=f'timing-{index}', content='Synthetic training fixture')
        processed = ProcessedMessage.objects.create(message_hash=f'timing-{index}', raw_message=raw)
        start = self.now - timedelta(hours=hours)
        case = ParsedMessage.objects.create(
            processed_message=processed, message_id=f'timing-{index}', group_id='-100-timing',
            timestamp=start, sender='Training officer', raw_message='', customer_name=f'Training {index}',
            complaint_category='Training issue', complaint_status='Closed' if closed else 'Open',
            date_resolved=start + timedelta(hours=duration) if closed else None,
        )
        ComplaintCaseControl.objects.create(parsed_message=case, reference_number=f'CMP-TIMING-{index}',
            sla_target_hours=target, sla_started_at=start, sla_due_at=start + timedelta(hours=target))
        from core.models import ComplaintCaseEvent
        ComplaintCaseEvent.objects.create(case=case.complaint_control, revision=1, action='created',
            after_values={'sla_target_hours':target, 'sla_started_at':start.isoformat()})
        return case

    def update(self, case, hour, old, new, *, source='mini_app', affiliation=None):
        update = CaseUpdate.objects.create(parsed_message=case, group_id=case.group_id,
            old_status=old, new_status=new, source=source, raw_update_text='', updated_by='Training actor')
        CaseUpdate.objects.filter(pk=update.pk).update(created_at=case.timestamp + timedelta(hours=hour))
        if affiliation is not None:
            record_event(workflow='complaint_cases', action='case.updated', subject_type='complaint',
                subject_id=str(case.pk), source_model='CaseUpdate', source_event_id=str(update.pk),
                deduplication_key=f'timing-{update.pk}', metadata={'actor_affiliation': affiliation})
        return update

    def test_returned_cases_and_individual_points(self):
        from core.services.complaint_timing import matches_timing
        case = self.make_case(closed=True, duration=12)
        self.update(case, 3, 'Actioned', 'Open')
        self.update(case, 5, 'Actioned', 'Open')
        hydrate_timing([case], now=self.now)
        summary = timing_summary([case], now=self.now, granularity='year')
        self.assertEqual([row['count'] for row in summary['returns']], [1])
        self.assertEqual(summary['reopenings'], [])
        self.assertTrue(matches_timing(case, {'metric':'returned', 'date_basis':'returned'}, None, None))
        self.assertEqual(summary['resolution_points'][0]['hours'], 12)
        self.assertEqual(summary['resolution_points'][0]['target'], 24)

    def test_closed_timer_freezes_and_exact_deadline_is_on_time(self):
        case = self.make_case(closed=True)
        early = case_timing(case.complaint_control, case, now=self.now)
        later = case_timing(case.complaint_control, case, now=self.now + timedelta(days=60))
        self.assertEqual(early, later)
        self.assertEqual(early['resolution_hours'], 24)
        self.assertIs(early['on_time'], True)
        case.date_resolved += timedelta(seconds=1)
        self.assertIs(case_timing(case.complaint_control, case, now=self.now)['on_time'], False)

    def test_comments_and_reopening_keep_original_clock_and_history(self):
        case = self.make_case(hours=100)
        self.update(case, 10, 'Open', 'Open', source='mini_app_comment', affiliation='JBL')
        self.update(case, 12, 'Open', 'Open', source='mini_app_comment', affiliation='HB')
        self.update(case, 20, 'Open', 'Closed', affiliation='HB')
        self.update(case, 30, 'Closed', 'Reopened')
        self.update(case, 70, 'Reopened', 'Closed', affiliation='HB')
        self.update(case, 80, 'Closed', 'Reopened')
        case.complaint_status = 'Reopened'
        hydrate_timing([case], now=self.now)
        facts = case.complaint_timing
        self.assertEqual(facts['elapsed_seconds'], 100 * 3600)
        self.assertIsNone(facts['resolution_hours'])
        self.assertEqual(facts['first_resolution_hours'], 20)
        self.assertEqual(facts['hb_response_hours'], 12)
        summary = timing_summary([case], now=self.now, granularity='year')
        self.assertEqual(sum(row['resolved'] for row in summary['activity']), 1)
        self.assertEqual(sum(row['count'] for row in summary['reopenings']), 1)

    def test_unknown_roles_never_invent_hb_response(self):
        case = self.make_case(closed=True)
        self.update(case, 24, 'Open', 'Closed')
        hydrate_timing([case], now=self.now)
        self.assertIsNone(case.complaint_timing['hb_response_hours'])

    def test_activity_counts_unique_resolutions_per_bucket_and_matches_drilldown(self):
        case = self.make_case(hours=100)
        self.update(case, 20, 'Open', 'Closed')
        self.update(case, 30, 'Closed', 'Reopened')
        self.update(case, 90, 'Reopened', 'Closed')
        hydrate_timing([case], now=self.now)
        self.assertEqual(timing_summary([case], now=self.now, granularity='month')['activity'], [
            {'label': '2026-09', 'received': 1, 'resolved': 1},
            {'label': '2026-10', 'received': 0, 'resolved': 1},
        ])
        self.assertEqual(timing_summary([case], now=self.now, granularity='year')['activity'],
                         [{'label': '2026', 'received': 1, 'resolved': 1}])
        for month in ('09', '10'):
            self.assertEqual(complaint_report_page(filters={
                'metric': 'closures', 'date_basis': 'closures',
                'date_from': f'2026-{month}-01', 'date_to': f'2026-{month}-30',
            })['count'], 1)

    def test_reported_outcomes_are_distinct_current_states_not_repeat_closures(self):
        closed = self.make_case(hours=100, closed=True, duration=90)
        self.update(closed, 20, 'Open', 'Closed')
        self.update(closed, 30, 'Closed', 'Reopened')
        self.update(closed, 90, 'Reopened', 'Closed')
        opened = self.make_case(hours=100)
        reopened = self.make_case(hours=100)
        reopened.complaint_status = 'Reopened'; reopened.save(update_fields=['complaint_status'])
        hydrate_timing([closed, opened, reopened], now=self.now)
        result = timing_summary([closed, opened, reopened], now=self.now)
        self.assertEqual(result['reported_outcomes'], [{'label':'2026-09','closed':1,'open':2}])
        for metric, expected in [('reported_closed',1),('reported_open',2)]:
            filters={'date_basis':'reported','metric':metric,'date_from':'2026-09-01','date_to':'2026-09-30'}
            self.assertEqual(complaint_report_page(filters=filters)['count'], expected)
            validate_report_filters(filters)
        actor = get_user_model().objects.create_user(username='outcome-export')
        workbook, count = export_register_xlsx(actor=actor, request_id='outcome-export', filters=filters)
        self.assertEqual(count, 2)
        self.assertEqual(load_workbook(BytesIO(workbook)).active.max_row, 3)

    def test_quarter_range_includes_last_local_second_not_next_quarter(self):
        for stamp in [datetime(2026,9,30,23,59,59,tzinfo=ZoneInfo('Africa/Nairobi')),
                      datetime(2026,10,1,0,0,tzinfo=ZoneInfo('Africa/Nairobi'))]:
            case = self.make_case()
            case.timestamp = stamp
            case.save(update_fields=['timestamp'])
        q3={'date_basis':'reported','date_from':'2026-07-01','date_to':'2026-09-30'}
        q4={'date_basis':'reported','date_from':'2026-10-01','date_to':'2026-12-31'}
        self.assertEqual(complaint_report_page(filters=q3)['count'],1)
        self.assertEqual(complaint_report_page(filters=q4)['count'],1)

    def test_date_type_changes_cards_and_table_not_graph_populations(self):
        self.make_case(hours=48, closed=True, duration=36)
        self.make_case(hours=12)
        filters={'date_from':'2026-10-02','date_to':'2026-10-02'}
        reported=complaint_report_summary(filters={**filters,'date_basis':'reported'})
        resolved=complaint_report_summary(filters={**filters,'date_basis':'resolved'})
        self.assertEqual((reported['total'],resolved['total']),(1,1))
        self.assertIsNone(reported['card_timing']['median_resolution_hours'])
        self.assertEqual(resolved['card_timing']['median_resolution_hours'],36)
        for key in ['reported_outcomes','by_category','by_time','open_age','resolution_trend','response_trend','resolution_by_category','reopenings']:
            self.assertEqual(reported[key],resolved[key],key)

    def test_history_queries_are_batched_and_missing_closure_never_grows(self):
        cases = [self.make_case(closed=True) for _ in range(10)]
        self.update(cases[0], 24, 'Open', 'Closed')
        for case in cases:
            # Cache the already-loaded controls; timing must not cause N+1 reads.
            case.complaint_control
        # One batched query each for updates, actor evidence and creation targets.
        with self.assertNumQueries(3):
            hydrate_timing(cases, now=self.now)
        broken = cases[0]
        broken.date_resolved = None
        first = case_timing(broken.complaint_control, broken, now=self.now)
        later = case_timing(broken.complaint_control, broken, now=self.now + timedelta(days=30))
        self.assertEqual(first, later)
        self.assertIsNone(first['elapsed_seconds'])

    def test_medians_age_edges_and_invalid_timing(self):
        cases = [self.make_case(hours=240, closed=True, duration=value) for value in [2, 4, 200]]
        cases += [self.make_case(hours=days * 24) for days in [2, 3, 7, 8, 14, 15]]
        bad = self.make_case(closed=True, duration=-1)
        cases.append(bad)
        hydrate_timing(cases, now=self.now)
        summary = timing_summary(cases, now=self.now)
        self.assertEqual(summary['timing']['median_resolution_hours'], 4)
        self.assertEqual(summary['timing']['resolution_excluded'], 1)
        self.assertEqual([row['count'] for row in summary['open_age']], [1, 2, 2, 1])
        self.assertEqual(summary['timing']['on_time_percent'], 66.7)
        control = SimpleNamespace(sla_started_at=self.now, sla_target_hours=None)
        self.assertIsNone(case_timing(control, SimpleNamespace(complaint_status='Closed',
            date_resolved=self.now, timestamp=self.now, created_at=self.now), now=self.now)['on_time'])

    def test_overview_clocks_drill_and_export(self):
        from complaint_workflow.models import CaseWorkflow
        case = self.make_case(hours=220, closed=True, duration=192, target=48)
        CaseWorkflow.objects.create(control=case.complaint_control)
        self.update(case, 2, 'Open', 'Open', source='browser_staff_comment', affiliation='HB')
        self.update(case, 48, 'Open', 'Actioned', affiliation='HB')
        self.update(case, 192, 'Actioned', 'Closed', affiliation='JBL')
        data = complaint_report_summary(overview=True)['overview']
        self.assertEqual(data['times']['action'], [48, 1])
        self.assertEqual(data['times']['verification_time'], [144, 1])
        from report_delivery.complaint_reports import complaint_email_projection
        from core.services.complaint_register import _report_queryset
        email = complaint_email_projection(_report_queryset(), {}, preset='cmp_tat', now=self.now)
        self.assertEqual(email['summary']['On Time (%)'], 100)
        self.assertEqual(email['summary']['Action (hours)'], 48)
        self.assertEqual(email['summary']['Verification (hours)'], 144)
        self.assertEqual(email['summary']['Total (hours)'], 192)
        self.assertEqual(data['times']['total_time'], [192, 1])
        self.assertEqual(data['times']['response_time'], [2, 1])
        self.assertEqual(data['counts']['accepted'], 1)
        filters = dict(metric='overview', metric_value='met', date_basis='reported')
        self.assertEqual(complaint_report_page(filters=filters)['count'], 1)
        user = get_user_model().objects.create(username='overview-test')
        content, count = export_register_xlsx(actor=user, request_id='overview-test', filters=filters, overview=True)
        sheet = load_workbook(BytesIO(content)).active
        self.assertEqual(count, 1)
        self.assertEqual([cell.value for cell in sheet[2][-8:-4]], [48, 144, 48, 'On time'])

    def test_overview_backlog_repeat_and_team_scope(self):
        from complaint_workflow.models import CaseWorkflow
        prior = self.make_case(hours=240, closed=True, duration=24)
        current = self.make_case(hours=120)
        CaseWorkflow.objects.create(control=current.complaint_control, repeat_of=prior.complaint_control)
        other = self.make_case(hours=12)
        ComplaintCaseControl.objects.filter(parsed_message=other).update(addressed_to='JBL')
        with patch('core.services.complaint_register.timezone.now', return_value=self.now):
            data = complaint_report_summary(overview=True)['overview']
            self.assertEqual(data['counts']['repeat'], 1)
            self.assertEqual(data['times']['interval'], [96, 1])
            self.assertEqual(data['counts']['band_late7'], 1)
            self.assertEqual(data['counts']['all'], 2)
            hb = complaint_report_summary(overview=True, filters={'reporting_team':'HB'})['overview']
            self.assertEqual(hb['branches'], [])
            self.assertEqual(hb['counts']['all'], 1)
            dates = dict(date_from='2026-10-01', date_to='2026-10-02')
            period = complaint_report_summary(overview=True, filters=dates)['overview']
            self.assertEqual(period['periods'][0]['backlog'], 1)
            self.assertEqual(period['counts']['all'], 0)
            from report_delivery.complaint_reports import complaint_email_projection
            from core.services.complaint_register import _report_queryset
            selection = dict(dates, metric='overview', metric_value='backlog')
            email = complaint_email_projection(_report_queryset(), selection, now=self.now)
            file, count = export_register_xlsx(actor=get_user_model().objects.create(username='backlog'), request_id='backlog', filters=selection, overview=True)
            self.assertEqual(email['summary']['Selected'], count)
            self.assertEqual(load_workbook(BytesIO(file)).active['B2'].value, current.complaint_control.reference_number)
            page = complaint_report_page(filters=selection)
            self.assertEqual(page['count'], 1)

    def test_overview_historical_estimates_separate_and_query_count_bounded(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        old = self.make_case(closed=True)
        ParsedMessage.objects.filter(pk=old.pk).update(source='complaint_legacy')
        with CaptureQueriesContext(connection) as small:
            data = complaint_report_summary(overview=True, filters={'historical_scope':'include'})['overview']
        self.assertEqual(data['times']['historical_total_time'], [24, 1])
        self.assertEqual(data['counts']['eligible'], 0)
        for i in range(10):
            self.make_case(closed=True, duration=3)
        with CaptureQueriesContext(connection) as larger:
            data = complaint_report_summary(overview=True, filters={'historical_scope':'include'})['overview']
        self.assertEqual(data['times']['total_time'], [3, 10])
        self.assertEqual(len(small), len(larger))
        self.assertEqual(complaint_report_summary(overview=True)['overview']['counts']['all'], 10)

    def test_overview_returns(self):
        from complaint_workflow.models import CaseWorkflow
        case = self.make_case(hours=200, target=48)
        CaseWorkflow.objects.create(control=case.complaint_control)
        self.update(case, 24, 'Open', 'Actioned')
        self.update(case, 72, 'Actioned', 'Open')
        self.update(case, 95, 'Open', 'Actioned')
        self.update(case, 100, 'Actioned', 'Open')
        data = complaint_report_summary(overview=True)['overview']
        self.assertEqual(data['counts']['eligible'], 0)
        self.assertEqual(data['counts']['multiple'], 1)
        self.assertEqual(data['counts']['returned'], 1)
        self.update(case, 102, 'Open', 'Actioned')
        ParsedMessage.objects.filter(pk=case.pk).update(complaint_status='Actioned')
        data = complaint_report_summary(overview=True)['overview']
        self.assertEqual(data['times']['action'], [49, 1])
        self.assertEqual(data['counts']['missed'], 1)
        self.assertEqual(data['counts']['rejected'], 1)

    def test_nairobi_boundaries_and_resolution_date_cohort(self):
        self.assertEqual(period_bucket(datetime(2026, 3, 31, 22, tzinfo=ZoneInfo('UTC')), 'month'), '2026-04')
        case = self.make_case(hours=48, closed=True, duration=36)
        filters = {'date_basis': 'resolved', 'metric': 'resolution', 'date_from': '2026-10-02', 'date_to': '2026-10-02'}
        table = complaint_report_page(filters=filters)
        self.assertEqual(table['count'], 1)
        self.assertEqual(table['results'][0]['resolution_hours'], 36)
        self.assertEqual(complaint_report_page(filters={**filters, 'date_basis': 'reported', 'metric': ''})['count'], 0)
        summary = complaint_report_summary(filters={'date_from': '2026-10-02', 'date_to': '2026-10-02'})
        self.assertEqual(summary['timing']['resolution_count'], 1)
        self.assertEqual(sum(row['received'] for row in summary['activity']), 0)

    def test_filtered_export_matches_chart_selection_and_keeps_search_private(self):
        self.make_case(hours=96)
        self.make_case(hours=24)
        filters = {'metric': 'open_age', 'metric_value': '3_7', 'date_basis': 'reported'}
        self.assertEqual(complaint_report_page(filters=filters)['count'], 1)
        actor = get_user_model().objects.create_user(username='training-export')
        workbook, count = export_register_xlsx(actor=actor, request_id='training-export', filters=filters)
        self.assertEqual(count, 1)
        sheet = load_workbook(BytesIO(workbook)).active
        self.assertEqual(sheet.max_row, 2)
        from core.services.sheet_schema import COMPLAINT_REGISTER_FIELD_HEADERS
        self.assertEqual([cell.value for cell in sheet[1]][:23], list(COMPLAINT_REGISTER_FIELD_HEADERS.values()))
        self.assertEqual(sheet.cell(1, 24).value, 'Resolution Time (hours)')
        private = {'search': 'Synthetic name', **filters}
        encoded = encode_export_filters(private)
        self.assertNotIn('Synthetic name', encoded)
        self.assertEqual(decode_export_filters(encoded), private)
        for invalid in ({'metric': 'bad'}, {'metric': 'open_age', 'metric_value': 'bad'},
                        {'date_from': '2026-10-03', 'date_to': '2026-10-02'},
                        {'metric': 'resolution', 'date_basis': 'reported'}):
            with self.assertRaises(ComplaintCaseError):
                validate_report_filters(invalid)
