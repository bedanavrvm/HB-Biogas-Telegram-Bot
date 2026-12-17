import importlib
from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from django.apps import apps

from core.models import (
    AccessControlChangeRequest,
    CaseUpdate,
    ComplaintCaseEvidence,
    ComplaintCaseImportBatch,
    ComplaintCaseImportItem,
    ComplaintCaseControl,
    ComplaintCategory,
    ComplaintCategoryAlias,
    GroupSheetConfiguration,
    ParsedMessage,
    ProcessedMessage,
    RawMessage,
    WorkflowRoleCapability,
)
from core.services.sheet_schema import COMPLAINT_REGISTER_FIELD_HEADERS, SheetSchema
from core.services.sheets import GoogleSheetsService
from core.services.group_config import GroupRegistry


EXPECTED_HEADERS = [
    '#', 'Complaint ID', 'Date Reported', 'Status', 'Customer Name',
    'Customer National ID', 'Primary Phone Number', 'Secondary Phone No',
    'County', 'Constituency', 'Village', 'Branch', 'Reported By',
    'Complaint Type', 'Complaint Description', 'GPS Link',
    'Resolution Details', 'Resolution Comments', 'JBL Comments', 'Date Resolved', 'Days Open', 'Resolution History', 'Addressed To',
]


class ComplaintRegisterCutoverTests(TestCase):
    def setUp(self):
        raw = RawMessage.objects.create(
            telegram_message_id='internal-uuid-like-id', content='private source',
        )
        processed = ProcessedMessage.objects.create(
            message_hash='complaint-register-cutover-hash', raw_message=raw,
        )
        self.case = ParsedMessage.objects.create(
            processed_message=processed,
            message_id='internal-uuid-like-id',
            timestamp=timezone.now(),
            sender='Officer Example',
            raw_message='private source',
            customer_name='Example Customer',
            customer_phone='254700000001',
            secondary_phone='254700000002',
            customer_id='00123456',
            county='Nakuru County',
            sub_county='Nakuru East',
            village='Test Village',
            branch_region='Nakuru',
            complaint_category='Product issue',
            complaint_description='The unit requires attention.',
            complaint_status='Reopened',
            resolution_details='First resolution did not hold.',
            group_id='-100-cutover',
        )
        ComplaintCaseControl.objects.create(
            parsed_message=self.case, reference_number='CMP-897',
        )
        CaseUpdate.objects.create(
            parsed_message=self.case, group_id=self.case.group_id,
            updated_by='Resolver One', old_status='Open', new_status='Closed',
            resolution_text='Initial repair completed.',
        )
        CaseUpdate.objects.create(
            parsed_message=self.case, group_id=self.case.group_id,
            updated_by='Manager One', old_status='Closed', new_status='Reopened',
            resolution_text='Customer reported the issue again.',
        )

    def test_v2_schema_is_fixed_and_uses_complaint_id_as_row_key(self):
        schema = SheetSchema.from_config({
            'schema_version': 2,
            'header_row': 1,
            'data_start_row': 2,
            'row_key_field': 'message_id',
            'columns': ['unsafe legacy override'],
            'field_headers': {'complaint_id': 'Unsafe override'},
        })

        self.assertEqual(schema.columns, EXPECTED_HEADERS)
        self.assertEqual(schema.header_row, 1)
        self.assertEqual(schema.row_key_field, 'complaint_id')
        self.assertTrue(schema.strict_headers)
        self.assertNotIn('Days Open', schema.formula_headers)
        self.assertIn('Days Open', schema.bot_writable_headers)
        self.assertIn('Days Open', schema.case_update_headers)

    def test_projection_has_current_columns_and_full_resolution_history(self):
        schema = SheetSchema.from_config({'schema_version': 2})
        row = schema.row_for_message(self.case)

        self.assertEqual(len(row), 23)
        self.assertEqual(row[1], 'CMP-897')
        self.assertEqual(row[3], 'REOPENED')
        self.assertEqual(row[6], '254700000001')
        self.assertEqual(row[7], '254700000002')
        self.assertEqual(row[8:12], ['Nakuru County', 'Nakuru East', 'Test Village', 'Nakuru'])
        self.assertEqual(row[12], 'Officer Example')
        self.assertEqual(row[20], 0)
        self.assertTrue(row[16].startswith('Initial repair completed.\n'))
        self.assertIn('· Resolver One', row[16])
        self.assertIn('Initial repair completed.\nCLOSED · ', row[21])
        self.assertIn('· Resolver One', row[21])
        self.assertIn('Customer reported the issue again.\nREOPENED · ', row[21])
        self.assertIn('· Manager One', row[21])
        self.assertNotIn('internal-uuid-like-id', row)
        self.assertNotIn('private source', row)

    def test_reporting_team_evidence_is_linked_in_jbl_comments(self):
        from core.services.complaint_publication import snapshot_values
        update = CaseUpdate.objects.create(parsed_message=self.case, group_id=self.case.group_id,
            source='mini_app_verification_comment', updated_by='Officer', old_status='Open',
            new_status='Open', resolution_text='Follow-up')
        url = 'https://drive.google.com/file/d/synthetic/view'
        ComplaintCaseEvidence.objects.create(parsed_message=self.case, case_update=update,
            group_id=self.case.group_id, original_filename='note.pdf', upload_status='success', drive_url=url)
        values, runs = snapshot_values(self.case)
        self.assertTrue(values['jbl_verification_comments'].endswith('note.pdf'))
        self.assertEqual(runs['jbl_verification_comments'][0]['format']['link']['uri'], url)

    def test_resolution_comment_files_link_individually_and_refresh_only_comments(self):
        from complaint_publications.management.commands.refresh_complaint_links import refresh
        from core.services.complaint_cases import resolution_comments_text, resolution_sheet_cells

        for index in (1, 2):
            update = CaseUpdate.objects.create(
                parsed_message=self.case, group_id=self.case.group_id, source='mini_app_comment',
                updated_by='Resolver', old_status='Open', new_status='Open', resolution_text=f'🔧 Note {index}')
            ComplaintCaseEvidence.objects.create(
                parsed_message=self.case, case_update=update, group_id=self.case.group_id,
                original_filename='photo 📷.jpg', upload_status='success',
                drive_url=f'https://drive.google.com/file/d/{index}/view')
        ComplaintCaseEvidence.objects.create(
            parsed_message=self.case, case_update=update, group_id=self.case.group_id,
            original_filename='pending.pdf', upload_status='pending')
        values, runs = resolution_sheet_cells(self.case)
        text = values['resolution_comments']
        self.assertIn('pending.pdf (Publication pending)', text)
        self.assertNotIn('https:', text)
        links = list(runs['resolution_comments'])
        if links[-1]['format']:
            links.append({'startIndex': len(text.encode('utf-16-le')) // 2, 'format': {}})
        self.assertEqual(len(links), 4)
        for index, (start, end) in enumerate(zip(links[::2], links[1::2]), 1):
            self.assertEqual(text.encode('utf-16-le')[start['startIndex']*2:end['startIndex']*2].decode('utf-16-le'), 'photo 📷.jpg')
            self.assertEqual(start['format']['link']['uri'], f'https://drive.google.com/file/d/{index}/view')
            self.assertEqual(end['format'], {})
        service = GoogleSheetsService(sheet_id='test', sheet_name='Complaints', sheet_schema={'schema_version': 2})
        sheet = Mock(id=12)
        row = [''] * len(EXPECTED_HEADERS)
        row[1], row[17], row[21] = 'CMP-897', resolution_comments_text(self.case), 'Keep history'
        sheet.row_values.side_effect = lambda number, **kw: EXPECTED_HEADERS if number == 1 else row
        sheet.col_values.return_value = ['Complaint ID', 'CMP-897']
        sheet.batch_get.side_effect = lambda *args, **kw: [[[row[i]]] for i in (1,16,21,17,18)]
        def write(body):
            self.assertEqual(len(body['requests']), 1)
            change = body['requests'][0]['updateCells']
            self.assertEqual(change['start']['columnIndex'], 17)
            cell = change['rows'][0]['values'][0]
            self.assertEqual(cell['textFormatRuns'], runs['resolution_comments'])
            row[17] = cell['userEnteredValue']['stringValue']
        sheet.spreadsheet.batch_update.side_effect = write
        with patch.object(service, 'is_available', return_value=True), patch.object(service, '_sheet', sheet):
            self.assertEqual(refresh(self.case, service, False, comments_only=True), 'ready')
            sheet.spreadsheet.batch_update.assert_not_called()
            self.assertEqual(refresh(self.case, service, True, comments_only=True), 'refreshed')
            self.assertEqual(row[17], text)
            row[17] = 'Manual edit'
            self.assertEqual(refresh(self.case, service, True, comments_only=True), 'review changed cell')
            sheet.spreadsheet.batch_update.assert_called_once()

    def test_resolution_links_preserve_notes_and_refresh_only_matching_rows(self):
        from io import StringIO
        from django.core.management import call_command, CommandError
        from core.services.group_config import GroupConfig
        from complaint_publications.management.commands.refresh_complaint_links import refresh
        from core.services.complaint_cases import latest_resolution_text, resolution_history_text, resolution_sheet_cells

        update = self.case.case_updates.get(new_status='Closed')
        update.resolution_text = '🔧 Fixed'
        update.save()
        for suffix in ('one', 'two'):
            ComplaintCaseEvidence.objects.create(
                parsed_message=self.case, case_update=update, group_id=self.case.group_id,
                original_filename='photo 📷.jpg', upload_status='success',
                drive_url=f'https://drive.google.com/file/d/{suffix}/view',
            )
        values, runs = resolution_sheet_cells(self.case)
        self.assertEqual(values['resolution_comments'], '')
        for field in ('resolution_details', 'resolution_history'):
            text = values[field]
            self.assertNotIn('https:', text)
            self.assertEqual(text.count('photo 📷.jpg'), 2)
            self.assertEqual(len(runs[field]), 3 if field == 'resolution_details' else 4)
            for i in (0, 2):
                start = runs[field][i]['startIndex']
                self.assertTrue(text.encode('utf-16-le')[start*2:].decode('utf-16-le').startswith('photo 📷.jpg'))
            self.assertNotEqual(runs[field][0]['format'], runs[field][2]['format'])
        service = GoogleSheetsService(sheet_id='test', sheet_name='Complaints',
                                      sheet_schema={'schema_version': 2, 'header_row': 1})
        sheet = Mock(id=12)
        sheet.col_values.return_value = ['Complaint ID', 'CMP-897']
        row = [''] * len(EXPECTED_HEADERS)
        row[1] = 'CMP-897'
        row[16], row[21] = latest_resolution_text(self.case), resolution_history_text(self.case)
        def read(number, **kwargs):
            return EXPECTED_HEADERS if number == 1 else row
        def write(body):
            for request in body['requests']:
                change = request['updateCells']
                self.assertEqual(change['start']['rowIndex'], 1)
                column = change['start']['columnIndex']
                self.assertIn(column, (16, 21))
                cell = change['rows'][0]['values'][0]
                self.assertTrue(cell['textFormatRuns'])
                row[column] = cell['userEnteredValue']['stringValue']
        sheet.row_values.side_effect = read
        sheet.batch_get.side_effect = lambda *args, **kwargs: [[sheet.col_values.return_value[1:]], [[row[16]]], [[row[21]]], [[row[17]]], [[row[18]]]]
        sheet.spreadsheet.batch_update.side_effect = write
        with patch.object(service, 'is_available', return_value=True), patch.object(service, '_sheet', sheet):
            command = 'complaint_publications.management.commands.refresh_complaint_links'
            group = GroupConfig(self.case.group_id, 'test', 'Complaints', sheet_schema={'schema_version': 2})
            with patch(command + '.get_sheets_service', return_value=service), patch.object(
                    GroupRegistry, 'get_group', return_value=group):
                out = StringIO()
                call_command('refresh_complaint_links', group_id=self.case.group_id, stdout=out)
                self.assertIn('CMP-897 ready', out.getvalue())
                with self.assertRaises(CommandError):
                    call_command('refresh_complaint_links', group_id=self.case.group_id, apply=True)
                with self.assertRaises(CommandError):
                    call_command('refresh_complaint_links', group_id='another-group')
            original = row[16]
            row[16] = '=MANUAL()'
            self.assertEqual(refresh(self.case, service, True), 'review changed cell')
            row[16] = original
            sheet.spreadsheet.batch_update.assert_not_called()
            self.assertEqual(refresh(self.case, service, True), 'refreshed')
            self.assertEqual(row[21], values['resolution_history'])
            self.assertEqual(refresh(self.case, service, True), 'refreshed')
            sheet.col_values.return_value.append('CMP-897')
            self.assertEqual(refresh(self.case, service, True), 'missing or duplicate row')

    def test_strict_sheet_contract_binds_unique_headers_by_name(self):
        service = GoogleSheetsService(
            sheet_id='test-sheet', sheet_name='Complaints',
            sheet_schema={'schema_version': 2, 'header_row': 1},
        )
        sheet = Mock()
        sheet.row_values.return_value = EXPECTED_HEADERS
        with patch.object(service, 'is_available', return_value=True), patch.object(service, '_sheet', sheet):
            self.assertEqual(service.validate_sheet_structure(), (True, ''))

            sheet.row_values.return_value = EXPECTED_HEADERS + ['Legacy Extra Column']
            valid, message = service.validate_sheet_structure()
            self.assertTrue(valid, message)

            sheet.row_values.return_value = [EXPECTED_HEADERS[1], EXPECTED_HEADERS[0], *EXPECTED_HEADERS[2:]]
            valid, message = service.validate_sheet_structure()
            self.assertTrue(valid, message)

    def test_fixed_header_mapping_matches_the_requested_labels(self):
        self.assertEqual(list(COMPLAINT_REGISTER_FIELD_HEADERS.values()), EXPECTED_HEADERS)

    def test_cutover_cancels_inflight_imports_and_preserves_reopen_state(self):
        prepare_cutover = importlib.import_module(
            'core.migrations.0162_complaint_register_cutover'
        ).prepare_cutover

        config = GroupSheetConfiguration.objects.create(
            group_id='-100-migration', sheet_id='sheet', sheet_name='Complaints',
            workflow={'type': 'case'}, sheet_schema={'columns': ['legacy']},
        )
        batch = ComplaintCaseImportBatch.objects.create(
            group_id=config.group_id, source_telegram_message_id='archived-source',
            source_hash='a' * 64, status=ComplaintCaseImportBatch.STATUS_RUNNING,
        )
        item = ComplaintCaseImportItem.objects.create(
            batch=batch, source_index=0, status=ComplaintCaseImportItem.STATUS_RUNNING,
        )
        self.case.complaint_status = 'Open'
        self.case.save(update_fields=['complaint_status'])
        legacy_reopen = CaseUpdate.objects.create(
            parsed_message=self.case, group_id=self.case.group_id,
            old_status='Closed', new_status='Open', resolution_text='Legacy reopen.',
        )
        CaseUpdate.objects.filter(pk=legacy_reopen.pk).update(
            created_at=timezone.now() + timedelta(seconds=1),
        )

        prepare_cutover(apps, None)

        batch.refresh_from_db()
        item.refresh_from_db()
        config.refresh_from_db()
        self.case.refresh_from_db()
        self.assertEqual(batch.status, ComplaintCaseImportBatch.STATUS_CANCELLED)
        self.assertEqual(item.status, ComplaintCaseImportItem.STATUS_CANCELLED)
        self.assertEqual(batch.last_error_code, 'complaint_import_retired')
        self.assertEqual(item.last_error_code, 'complaint_import_retired')
        self.assertIsNotNone(batch.completed_at)
        self.assertIsNotNone(item.completed_at)
        self.assertEqual(config.sheet_schema['data_start_row'], 2)
        self.assertEqual(config.sheet_schema['row_key_field'], 'complaint_id')
        self.assertEqual(config.workflow['header_row'], 1)
        self.assertEqual(self.case.complaint_status, 'Reopened')

    def test_role_and_category_migration_is_idempotent_and_cancels_conflicting_it_request(self):
        apply_policy = importlib.import_module(
            'core.migrations.0163_it_override_tat_roles_complaint_categories'
        ).apply_policy_and_catalogue
        user = get_user_model().objects.create_user(username='policy-migration-user')
        request = AccessControlChangeRequest.objects.create(
            change_type=AccessControlChangeRequest.TYPE_CAPABILITY,
            workflow='complaint_cases', role='IT', target_roles=['IT'],
            reason='Old editable IT policy.', status=AccessControlChangeRequest.STATUS_PENDING,
            requested_by=user,
        )

        apply_policy(apps, None)
        apply_policy(apps, None)

        request.refresh_from_db()
        self.assertEqual(request.status, AccessControlChangeRequest.STATUS_CANCELLED)
        self.assertEqual(
            set(WorkflowRoleCapability.objects.filter(
                workflow='tat_tracker', capability_key='tat.case.create', effect='allow',
            ).values_list('role', flat=True)),
            {'BRO', 'BUSINESS_ADMIN', 'IT'},
        )
        self.assertEqual(
            set(WorkflowRoleCapability.objects.filter(
                workflow='tat_tracker', capability_key='tat.reports.view', effect='allow',
            ).values_list('role', flat=True)),
            {'MANAGEMENT', 'IT'},
        )
        self.assertTrue(ComplaintCategory.objects.filter(label='Payments & Accounts', active=True).exists())
        self.assertEqual(
            ComplaintCategoryAlias.objects.get(normalized_alias='installation delay').category.label,
            'Installation',
        )

    @override_settings(TELEGRAM_BOT_USERNAME='biogas_bot')
    @patch('core.api.views._process_single_message')
    @patch('core.services.case_updates.handle_case_status_reply')
    def test_configured_complaint_group_accepts_intake_and_status_only_in_miniapp(
        self, status_reply, process_single,
    ):
        from core.api.views import _process_telegram_message

        GroupSheetConfiguration.objects.create(
            group_id='-100777', sheet_id='sheet', sheet_name='Complaints',
            workflow={'type': 'case'},
        )
        GroupRegistry._instance = None
        base = {
            'from': {'id': 800, 'first_name': 'Officer'},
            'chat': {'id': -100777, 'type': 'supergroup'},
            'date': 1711123456,
        }
        created = _process_telegram_message({
            **base, 'message_id': 1,
            'text': '@biogas_bot CUSTOMER COMPLAINT: Unit is not working.',
        })
        updated = _process_telegram_message({
            **base, 'message_id': 2, 'text': 'Status: closed - repaired',
            'reply_to_message': {'message_id': 1},
        })
        imported = _process_telegram_message({
            **base, 'message_id': 3, 'text': '@biogas_bot /batch export text',
        })

        self.assertIn('Complaint Cases Mini App', created['reply_text'])
        self.assertIn('Complaint Cases Mini App', updated['reply_text'])
        self.assertIn('retired', imported['reply_text'])
        process_single.assert_not_called()
        status_reply.assert_not_called()
