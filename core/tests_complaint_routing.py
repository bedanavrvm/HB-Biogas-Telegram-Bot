"""Synthetic routing, replay and projection checks; no live providers."""
from datetime import timedelta
from importlib import import_module
from unittest.mock import Mock, patch

from django.apps import apps
from django.db import IntegrityError, transaction
from django.test import TestCase

from core import tests_complaint_cases as fixtures
from core.models import AccessGrant, CaseUpdate, ComplaintCaseControl, ComplaintCaseEvent, ComplianceAuditEvent, ParsedMessage
from core.services import complaint_cases as cases
from core.services.complaint_timing import hydrate_timing
from core.services.sheet_schema import COMPLAINT_REGISTER_FIELD_HEADERS, SheetSchema
from core.services.sheets import GoogleSheetsService


class ComplaintRoutingTests(TestCase):
    setUp = fixtures.ComplaintCaseServiceTests.setUp
    actor = fixtures.ComplaintCaseServiceTests.actor
    create_case = fixtures.ComplaintCaseServiceTests.create_case

    def fields(self, key):
        return {'client_request_id': key, 'client_name': 'Synthetic Client', 'customer_id': '90123456',
                'customer_phone': '0712345678', 'branch_region': 'Nakuru',
                'complaint_category': self.category.label, 'complaint_description': 'A synthetic complaint.',
                **self.location_fields}

    def test_hb_and_jbl_creation_route_to_opposite_team_and_replay(self):
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        for actor_id, target in [('100', 'HB'), ('200', 'HB'), ('300', 'JBL')]:
            actor = self.actor(actor_id)
            first = cases.create_complaint_case(self.config, actor, self.fields('create-' + actor_id), [])
            replay = cases.create_complaint_case(self.config, actor, self.fields('create-' + actor_id), [])
            self.assertEqual(first['case']['id'], replay['case']['id'])
            self.assertEqual(first['case']['addressed_to'], target)
            self.assertTrue(first['case']['actions']['verification_comment'])
            self.assertFalse(first['case']['actions']['close'])
            self.assertTrue(replay['case']['actions']['verification_comment'])
            control = ComplaintCaseControl.objects.get(parsed_message_id=first['case']['id'])
            self.assertEqual(control.events.get(action='created').after_values['addressed_to'], target)
            self.assertEqual(cases.bootstrap_data(self.config, actor)['creation_addressed_to'], target)
        with self.assertRaisesMessage(cases.ComplaintCaseError, 'automatically'):
            cases.create_complaint_case(self.config, self.actor('300'), {**self.fields('spoof-team'), 'addressed_to': 'HB'}, [])

    def test_hb_can_omit_branch_constituency_and_landmark(self):
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        fields = self.fields('hb-optional-locations')
        for name in ('branch_region', 'sub_county', 'village'):
            fields.pop(name)
        first = cases.create_complaint_case(self.config, self.actor('300'), fields, [])
        replay = cases.create_complaint_case(self.config, self.actor('300'), fields, [])
        self.assertEqual(first['case']['id'], replay['case']['id'])
        record = ParsedMessage.objects.get(pk=first['case']['id'])
        self.assertEqual(record.complaint_control.addressed_to, 'JBL')
        self.assertEqual((record.branch_region, record.sub_county, record.village), ('', '', ''))
        self.assertTrue(record.county)
        self.assertIsNone(record.complaint_control.branch_ref)
        self.assertIsNone(record.complaint_control.sub_county_ref)

    def test_hb_still_requires_county_and_valid_optional_locations(self):
        fields = {**self.fields('hb-location-validation'), 'branch_region': '', 'sub_county': '', 'village': ''}
        with self.assertRaises(cases.ComplaintCaseError) as error:
            cases.validate_new_case_fields(self.config, self.actor('300'), fields['client_request_id'], {**fields, 'county': ''})
        self.assertIn('county', error.exception.field_errors)
        with self.assertRaises(cases.ComplaintCaseError):
            cases.validate_new_case_fields(self.config, self.actor('300'), fields['client_request_id'], {**fields, 'sub_county': 'not-a-real-constituency'})
        with self.assertRaises(cases.ComplaintCaseError):
            cases.validate_new_case_fields(self.config, self.actor('300'), fields['client_request_id'], {**fields, 'village': 'x' * 256})
        values = cases.validate_new_case_fields(self.config, self.actor('300'), fields['client_request_id'], self.fields('retained-prefill'))
        self.assertEqual(values['branch_region'], 'Nakuru')
        self.assertEqual(values['sub_county'], 'Nakuru East')

    def test_jbl_reporters_still_require_all_location_fields(self):
        fields = {**self.fields('jbl-location-validation'), 'branch_region': '', 'sub_county': '', 'village': ''}
        for actor_id in ('100', '200'):
            with self.subTest(actor=actor_id), self.assertRaises(cases.ComplaintCaseError) as error:
                cases.validate_new_case_fields(self.config, self.actor(actor_id), fields['client_request_id'], fields)
            self.assertTrue({'branch_region', 'sub_county', 'village'}.issubset(error.exception.field_errors))

    def test_receiving_team_resolves_and_reporting_team_verifies_and_reopens(self):
        control = cases.ensure_case_control(self.case, self.config)
        for target, receiver, reporter in [('HB', '300', '100'), ('JBL', '100', '300')]:
            control.addressed_to = target
            control.save(update_fields=['addressed_to'])
            self.case.complaint_status = 'Open'
            self.case.save(update_fields=['complaint_status'])
            before = control.revision
            with patch('core.services.complaint_cases.update_sheet_case', return_value=True):
                note = {'client_request_id': 'note-' + target, 'expected_revision': before, 'comment_text': 'Receiving team response.'}
                result = cases.comment_case(self.config, self.actor(receiver), self.case.message_id, note)
                with self.assertRaises(cases.ComplaintCaseError):
                    cases.comment_case(self.config, self.actor(reporter), self.case.message_id,
                                       {**note, 'client_request_id': 'denied-note', 'expected_revision': result['revision']})
                resolve = {'client_request_id': 'resolve-' + target, 'expected_revision': result['revision'], 'resolution_text': 'Resolved.'}
                with self.assertRaises(cases.ComplaintCaseError):
                    cases.resolve_case(self.config, self.actor(reporter), self.case.message_id, resolve, [])
                resolved = cases.resolve_case(self.config, self.actor(receiver), self.case.message_id, resolve, [])
                replay = cases.resolve_case(self.config, self.actor(receiver), self.case.message_id, resolve, [])
                self.assertEqual(replay['revision'], resolved['revision'])
                verification = cases.verification_comment_case(self.config, self.actor(reporter), self.case.message_id,
                    {'client_request_id': 'verify-' + target, 'expected_revision': resolved['revision'], 'comment_text': 'Still needs attention.'})
                reopen = {'client_request_id': 'reopen-' + target, 'expected_revision': verification['revision'], 'reason': 'Remedy failed.'}
                with self.assertRaises(cases.ComplaintCaseError):
                    cases.reopen_case(self.config, self.actor(receiver), self.case.message_id, reopen)
                reopened = cases.reopen_case(self.config, self.actor(reporter), self.case.message_id, reopen)
                self.assertEqual(reopened['stored_status'], 'Reopened')
                self.assertEqual(reopened['addressed_to'], target)
                receiver_team = target
                self.assertEqual(next(row for row in reopened['updates'] if row.get('action') == 'commented')['actor_affiliation'], receiver_team)
                self.assertTrue(reopened['actions']['verification_comment'])
                self.assertFalse(reopened['actions']['close'])
            control.refresh_from_db()

    def test_creation_retry_from_before_routing_retains_its_case_and_team(self):
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        fields = self.fields('synthetic-pre-routing-retry')
        actor = self.actor('100')
        created = cases.create_complaint_case(self.config, actor, fields, [])
        event = ComplaintCaseEvent.objects.get(case__parsed_message_id=created['case']['id'], action='created')
        values = cases.validate_new_case_fields(self.config, actor, fields['client_request_id'], fields)
        ComplaintCaseEvent.objects.filter(pk=event.pk).update(
            payload_hash=cases.mutation_payload_hash(values),
            after_values={key: value for key, value in event.after_values.items() if key != 'addressed_to'})
        replay = cases.create_complaint_case(self.config, actor, fields, [])
        self.assertEqual(replay['case']['id'], created['case']['id'])
        self.assertEqual(replay['case']['addressed_to'], 'HB')
        self.assertEqual(ComplaintCaseEvent.objects.filter(pk=event.pk).count(), 1)
        with self.assertRaisesMessage(cases.ComplaintCaseError, 'different complaint details'):
            cases.create_complaint_case(self.config, actor, {**fields, 'complaint_description': 'Different complaint.'}, [])

    def test_case_actions_and_uploads_cannot_bypass_group_or_workflow(self):
        from complaint_publications.services import authorize
        from django.core.exceptions import PermissionDenied
        control = cases.ensure_case_control(self.case, self.config)
        control.addressed_to = 'JBL'; control.save(update_fields=['addressed_to'])
        for actor_id, can_resolve in [('100', True), ('200', True), ('300', False), ('400', True)]:
            detail = cases.case_detail(self.config, self.case.message_id, self.actor(actor_id))
            self.assertEqual(detail['actions']['close'], can_resolve)
            if not can_resolve:
                with self.assertRaises(PermissionDenied):
                    authorize(self.config, self.actor(actor_id), f'cases/{self.case.pk}/resolve/')
        self.assertFalse(cases.actor_can(self.config, self.actor('100'), 'complaint.case.close', self.other_case))
        AccessGrant.objects.filter(user=self.hb_staff, workflow='complaint_cases').delete()
        AccessGrant.objects.create(user=self.hb_staff, workflow='jawabu_portal', role='HB', group_configuration=self.group)
        with self.assertRaises(cases.ComplaintCaseError):
            self.actor('300')

    def test_response_timing_uses_receiving_team_and_never_verification(self):
        control = cases.ensure_case_control(self.case, self.config)
        control.addressed_to = 'JBL'; control.save(update_fields=['addressed_to'])
        start = self.case.timestamp - timedelta(days=1)
        self.case.timestamp = start; self.case.save(update_fields=['timestamp'])
        control.sla_started_at = start; control.save(update_fields=['sla_started_at'])
        with patch('core.services.complaint_cases.update_sheet_case', return_value=True):
            for actor, kind, hour in [('300', 'jbl', 1), ('100', 'hb', 3)]:
                result = cases.comment_case(self.config, self.actor(actor), self.case.message_id,
                    {'client_request_id': 'timing-' + actor, 'expected_revision': control.revision, 'comment_text': 'Synthetic feedback.'}, kind=kind)
                update = CaseUpdate.objects.get(client_request_id='timing-' + actor)
                CaseUpdate.objects.filter(pk=update.pk).update(created_at=start + timedelta(hours=hour))
                control.revision = result['revision']
        self.case.refresh_from_db()
        hydrate_timing([self.case])
        self.assertEqual(self.case.complaint_timing['first_response_hours'], 3)
        self.assertIsNone(self.case.complaint_timing['hb_response_hours'])

    def test_snapshot_and_sheet_projection_keep_jbl_register_separate(self):
        control = cases.ensure_case_control(self.case, self.config)
        control.addressed_to = 'JBL'; control.save(update_fields=['addressed_to'])
        self.case.refresh_from_db()
        schema = SheetSchema.from_config({'schema_version': 2})
        projection = schema.values_for_message(self.case)
        self.assertEqual(projection[schema.normalize('Addressed To')], 'JBL')
        service = Mock(spec=['update_case_row']); service.update_case_row.return_value = True
        with patch('core.services.complaint_cases.get_sheets_service') as factory:
            with self.assertRaises(cases.ComplaintCaseError):
                cases.update_sheet_case(self.config, self.case, {})
            factory.assert_not_called()
        control.addressed_to = 'HB'; control.save(update_fields=['addressed_to'])
        self.case.refresh_from_db()
        # Exercise the real snapshot writer; provider itself is mocked.
        with patch('core.services.complaint_cases.get_sheets_service', return_value=service):
            self.assertTrue(cases.update_sheet_case(self.config, self.case, {}))
        self.assertEqual(service.update_case_row.call_args.args[1]['addressed_to'], 'HomeBiogas')

    def test_hb_workflow_and_queued_sheet_jobs_never_contact_google_sheets(self):
        from complaint_publications import services, worker
        from core.models import IntegrationOperation
        from core.services.external_resilience import reserve_operation
        created = cases.create_complaint_case(self.config, self.actor('300'), self.fields('hb-backend-only'), [])
        case = ParsedMessage.objects.get(pk=created['case']['id'])
        self.assertFalse(created['sheet_projection_enabled'])
        self.assertEqual(created['case']['sync_status'], 'not_required')
        control = case.complaint_control
        with patch('core.services.complaint_cases.get_sheets_service') as factory, patch('core.services.complaint_cases.append_parsed_message_to_sheet') as append:
            cases.finish_created_case(self.config, self.actor('300'), case.message_id,
                creation_request_id='hb-backend-only', uploaded_files=[])
            result = cases.comment_case(self.config, self.actor('100'), case.message_id,
                {'client_request_id': 'hb-comment-local', 'expected_revision': control.revision, 'comment_text': 'JBL response.'})
            cases.resolve_case(self.config, self.actor('100'), case.message_id,
                {'client_request_id': 'hb-resolve-local', 'expected_revision': result['revision'], 'resolution_text': 'Resolved by JBL.'}, [])
            self.assertIsNone(services.queue_sheet(self.config, case))
            factory.assert_not_called(); append.assert_not_called()
        control.refresh_from_db()
        self.assertEqual(control.sync_status, 'not_required')
        self.group.enabled = False
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['enabled', 'complaint_sheet_projection_enabled'])
        job, _ = reserve_operation(integration='google_sheets', operation_type=services.SHEET_OPERATION,
            source_model='ComplaintCaseControl', source_id=str(control.pk), deduplication_key='old-hb-sheet-job',
            metadata={'group_id': self.group.group_id, 'revision': control.revision})
        with patch('core.services.complaint_cases.get_sheets_service') as factory:
            self.assertEqual(worker.publish(job), {'action': 'not_required'})
            factory.assert_not_called()
        job.refresh_from_db()
        self.assertEqual(job.status, IntegrationOperation.STATUS_SUCCEEDED)
        state = services.case_state(self.config, self.actor('100'), case)
        self.assertEqual(state['sheet']['status'], 'not_required')
        self.assertFalse(state['needs_attention'])

    def test_report_and_excel_cohorts_never_combine_hb_and_jbl(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from core.services.complaint_register import complaint_report_summary, export_register_xlsx, hb_export_queryset
        cases.ensure_case_control(self.case, self.config)
        foreign = cases.ensure_case_control(self.other_case, self.config)
        foreign.addressed_to = 'JBL'; foreign.save(update_fields=['addressed_to'])
        created = cases.create_complaint_case(self.config, self.actor('300'), self.fields('hb-report-only'), [])
        self.assertEqual(complaint_report_summary()['total'], 1)
        self.assertEqual(complaint_report_summary(filters={'reporting_team': 'HB'})['total'], 2)
        for invalid in ('all', 'both', ['JBL', 'HB']):
            with self.assertRaises(cases.ComplaintCaseError):
                complaint_report_summary(filters={'reporting_team': invalid})
        data, count = export_register_xlsx(actor=self.officer, request_id='hb-scoped-export',
            filters={'reporting_team': 'HB'}, base_queryset=hb_export_queryset(self.config, self.actor('100')))
        self.assertEqual(count, 1)
        sheet = load_workbook(BytesIO(data)).active
        self.assertEqual(sheet.title, 'HB to JBL Complaints')
        self.assertIn(created['case']['reference_number'], [row[1].value for row in list(sheet.rows)[1:]])
        self.assertEqual(sheet.freeze_panes, 'A2')
        self.assertEqual(sheet['C2'].number_format, 'dd/mm/yyyy')

    def test_hb_projection_migration_preserves_records_and_audit(self):
        control = cases.ensure_case_control(self.case, self.config)
        control.addressed_to = 'JBL'; control.sync_status = 'failed'; control.sync_error = 'Old publication failure'
        control.save()
        import_module('core.migrations.0217_hb_complaints_without_sheet_projection').apply_policy(apps, None)
        control.refresh_from_db()
        self.assertEqual(control.sync_status, 'not_required')
        self.assertEqual(control.sync_error, '')
        self.assertTrue(ParsedMessage.objects.filter(pk=self.case.pk).exists())

    def test_builtin_policy_migration_is_repeatable_without_grant_creation(self):
        migration = import_module('core.migrations.0216_complaint_receiving_team')
        before = AccessGrant.objects.count()
        legacy_schema = {'field_headers': {'resolution_comments': 'Feedback', 'reported_by': 'Assigned Staff'}}
        self.group.sheet_schema = legacy_schema
        self.group.save(update_fields=['sheet_schema'])
        migration.apply_policy(apps, None)
        migration.apply_policy(apps, None)
        self.group.refresh_from_db()
        self.assertEqual(self.group.sheet_schema, legacy_schema)
        self.assertEqual(AccessGrant.objects.count(), before)
        self.assertTrue(cases.actor_can(self.config, self.actor('300'), 'complaint.case.create'))
        control = cases.ensure_case_control(self.case, self.config)
        self.assertEqual(control.addressed_to, 'HB')
        from django.db import connection
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                columns = connection.introspection.get_table_description(cursor, control._meta.db_table)
            self.assertIn('HB', next(column.default for column in columns if column.name == 'addressed_to'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            ComplaintCaseControl.objects.filter(pk=control.pk).update(addressed_to='BAD')

    def test_projection_dates_use_fixed_day_month_year(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        schema = SheetSchema.from_config({'schema_version': 2})
        for day, month, expected in [(23, 11, '23/11/2026'), (1, 12, '01/12/2026')]:
            self.case.timestamp = datetime(2026, month, day, 12, tzinfo=ZoneInfo('Africa/Nairobi'))
            self.assertEqual(schema.values_for_message(self.case)[schema.normalize('Date Reported')], expected)

    def test_conversation_comments_keep_actual_team_on_reopened_cases(self):
        update = CaseUpdate(parsed_message=self.case, source='browser_staff_comment', new_status='Reopened')
        self.assertEqual(cases.complaint_actor_affiliation(self.actor('300'), update), 'HB')
        self.assertEqual(cases.complaint_actor_affiliation(self.actor('100'), update), 'JBL')

    def test_existing_report_column_preferences_keep_response_identity(self):
        from core.services.table_layouts import definitions, normalise_layouts
        labels = {column['id']: column['label'] for column in definitions('complaint_cases')[0]['columns']}
        self.assertEqual(labels['hb_response_hours'], 'First Response')
        self.assertEqual(labels['addressed_to_label'], 'Addressed To')
        saved = {'report': {'order': ['row_number', 'hb_response_hours', 'complaint_id'], 'freeze_through': 'hb_response_hours'}}
        self.assertEqual(normalise_layouts(saved, 'complaint_cases'), saved)


class ComplaintHeaderUpgradeTests(TestCase):
    def sheet(self):
        headers = list(COMPLAINT_REGISTER_FIELD_HEADERS.values())[:-1]
        headers[12] = 'JBL Reported By'
        headers[18] = 'JBL Verification Comments'
        sheet = Mock(col_count=26)
        sheet.row_values.side_effect = lambda _row: list(headers)
        def write(updates, **kwargs):
            from gspread.utils import a1_to_rowcol
            for item in updates:
                _row, column = a1_to_rowcol(item['range'])
                headers.extend([''] * max(0, column - len(headers)))
                headers[column - 1] = item['values'][0][0]
        sheet.batch_update.side_effect = write
        sheet.add_cols.side_effect = lambda count: setattr(sheet, 'col_count', sheet.col_count + count)
        service = GoogleSheetsService(sheet_id='synthetic', sheet_name='Complaints', sheet_schema={'schema_version': 2})
        service._sheet = sheet
        return service, sheet, headers

    def test_header_upgrade_is_in_place_idempotent_and_verified(self):
        service, sheet, headers = self.sheet()
        with patch.object(service, 'is_available', return_value=True):
            self.assertEqual(service.validate_sheet_structure(), (True, ''))
            self.assertEqual(service.validate_sheet_structure(), (True, ''))
        self.assertEqual(headers[12], 'Reported By')
        self.assertEqual(headers[18], 'Verification Comments')
        self.assertEqual(headers[-1], 'Addressed To')
        self.assertEqual(sheet.batch_update.call_count, 1)
        self.assertTrue(all(item['range'].endswith('1') for item in sheet.batch_update.call_args.args[0]))

    def test_ambiguous_headers_are_never_mutated(self):
        service, sheet, headers = self.sheet()
        headers.extend(['Reported By', 'Verification Comments', 'Addressed To'])
        with patch.object(service, 'is_available', return_value=True):
            self.assertFalse(service.validate_sheet_structure()[0])
        sheet.batch_update.assert_not_called()

    def test_old_import_headers_keep_their_original_meaning(self):
        from complaint_legacy.workbook import mapping
        result = mapping([{'column': i, 'value': label} for i, label in enumerate(
            ['Status', 'Date Reported', 'JBL Reported By', 'JBL Verification Comments'], 1)])
        self.assertEqual(result['bindings']['3'], 'reported_by')
        self.assertEqual(result['bindings']['4'], 'jbl_verification_comments')
