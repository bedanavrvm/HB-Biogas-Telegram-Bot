import hashlib
import hmac
import json
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
from unittest import skipUnless

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.db import connection, close_old_connections
from django.urls import reverse
from django.utils import timezone

from core.models import (
    AccessGrant,
    CaseUpdate,
    ComplaintCaseEvidence,
    ComplaintCaseControl,
    ComplaintCaseEvent,
    ComplaintCaseImportBatch,
    ComplaintCaseImportItem,
    ComplaintCategory,
    ComplaintCategoryAlias,
    BranchServiceArea,
    ComplaintCaseSequence,
    GroupSheetConfiguration,
    ParsedMessage,
    OperationalLocation,
    ProcessedMessage,
    PortalVoiceTranscriptionAttempt,
    RawMessage,
    UserProfile,
    ComplianceAuditEvent,
    ComplianceAuditChainState,
    WorkflowRoleCapability,
)
from core.services.complaint_cases import (
    complaint_actor_affiliation,
    ComplaintCaseConflict,
    ComplaintCaseError,
    complete_review_details,
    create_complaint_case,
    bootstrap_data,
    evidence_filename,
    finish_created_case,
    list_cases,
    list_cases_page,
    next_complaint_case_id,
    next_complaint_reference,
    reopen_case,
    resolve_case,
    comment_case,
    resolution_comments_text,
    complaint_history,
    resolution_history_text,
    staff_actor_for_payload,
    update_case,
    ensure_case_control,
    staff_actor_for_user,
    suggest_category,
)
from core.services.complaint_category_inference import _signed_evidence
from core.services.complaint_register import register_overview
from core.services.complaint_imports import (
    ComplaintImportAuthorizationError,
    ComplaintImportConflict,
    associate_complaint_import_item,
    finalize_complaint_import_batch,
    reserve_complaint_import_batch,
)
from core.services.group_config import GroupConfig, GroupRegistry
from core.services.telegram_auth import validate_telegram_init_data


def complaint_location_fixture():
    branch = OperationalLocation.objects.filter(
        location_type='branch', name__iexact='Nakuru', active=True,
    ).first()
    if not branch:
        branch = OperationalLocation.objects.create(
            location_type='branch', name='Nakuru', code='TEST-NAKURU-BRANCH',
        )
    county, _ = OperationalLocation.objects.get_or_create(
        location_type='county', name='Nakuru County',
        defaults={'code': 'TEST-NAKURU-COUNTY'},
    )
    constituency, _ = OperationalLocation.objects.get_or_create(
        location_type='sub_county', name='Nakuru East', parent=county,
        defaults={'code': 'TEST-NAKURU-EAST'},
    )
    BranchServiceArea.objects.get_or_create(branch=branch, area=county)
    return {
        'county': county.code,
        'sub_county': constituency.code,
        'village': 'Test Village',
    }


class ComplaintCaseServiceTests(TestCase):
    def setUp(self):
        from core.services.access_grant_governance import governed_access_grant_mutation
        self.enterContext(governed_access_grant_mutation('Synthetic complaint regression fixtures'))
        # TransactionTestCase flushes migration-seeded policies. Keep these
        # synthetic fixtures independent of test order and --keepdb history.
        from core.services.workflow_capabilities import default_enabled_capability_keys
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        for role in ('OFFICER', 'MANAGER', 'HB_STAFF', 'IT'):
            for key in default_enabled_capability_keys('complaint_cases', role):
                WorkflowRoleCapability.objects.get_or_create(
                    workflow='complaint_cases', role=role, capability_key=key,
                    defaults={'enabled': True, 'effect': 'allow'},
                )
        self.location_fields = complaint_location_fixture()
        self.group = GroupSheetConfiguration.objects.create(
            group_id='-100100', sheet_id='test-sheet', sheet_name='Complaints', workflow={'type': 'case'}
        )
        self.config = GroupConfig(group_id=self.group.group_id, sheet_id='test-sheet', sheet_name='Complaints', workflow={'type': 'case'})
        self.category = ComplaintCategory.objects.create(
            key='product-issue', label='Product issue', default_priority='normal', default_sla_hours=72,
        )
        self.case = self.create_case('-100100', 'CASE-1')
        self.other_case = self.create_case('-100200', 'CASE-2')
        User = get_user_model()
        self.officer = User.objects.create_user(username='officer-one', first_name='Officer', last_name='One', is_active=True)
        self.officer.set_unusable_password()
        self.officer.save(update_fields=['password'])
        UserProfile.objects.create(user=self.officer, telegram_id='100', telegram_username='officer_one')
        AccessGrant.objects.create(
            user=self.officer, workflow='complaint_cases', role='OFFICER',
            group_configuration=self.group,
        )
        self.manager = User.objects.create_user(username='manager-one', first_name='Manager', last_name='One', is_active=True)
        self.manager.set_unusable_password()
        self.manager.save(update_fields=['password'])
        UserProfile.objects.create(user=self.manager, telegram_id='200', telegram_username='manager_one')
        AccessGrant.objects.create(
            user=self.manager, workflow='complaint_cases', role='MANAGER',
            group_configuration=self.group,
        )
        self.hb_staff = User.objects.create_user(username='hb-resolver', first_name='HB', last_name='Resolver', is_active=True)
        UserProfile.objects.create(user=self.hb_staff, telegram_id='300', telegram_username='hb_resolver')
        AccessGrant.objects.create(
            user=self.hb_staff, workflow='complaint_cases', role='HB_STAFF',
            group_configuration=self.group,
        )
        self.it_user = User.objects.create_user(
            username='complaint-it', first_name='Complaint', last_name='IT', is_active=True,
        )
        UserProfile.objects.create(user=self.it_user, telegram_id='400', telegram_username='complaint_it')
        AccessGrant.objects.create(
            user=self.it_user, workflow='complaint_cases', role='IT',
            group_configuration=self.group,
        )

    def create_case(self, group_id, message_id):
        raw = RawMessage.objects.create(telegram_message_id=message_id, content='raw complaint')
        processed = ProcessedMessage.objects.create(message_hash=f'hash-{message_id}', raw_message=raw)
        return ParsedMessage.objects.create(
            processed_message=processed, message_id=message_id, group_id=group_id,
            timestamp=timezone.now(), raw_message='raw complaint', customer_name='Client',
            customer_phone='0712345678', complaint_description='System is not working', complaint_status='Open',
        )

    def actor(self, telegram_id):
        return staff_actor_for_payload(self.config, {'user': json.dumps({'id': telegram_id})})

    def test_county_and_nairobi_date_filters_apply_before_queue_pagination(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from core.services.complaint_register import _apply_report_filters
        self.case.county = 'Nakuru County'
        self.case.timestamp = datetime(2026, 11, 30, 23, 30, tzinfo=ZoneInfo('UTC'))
        self.case.save(update_fields=['county', 'timestamp'])
        second = self.create_case(self.group.group_id, 'QUEUE-COUNTY-MISSING')
        second.timestamp = self.case.timestamp
        second.save(update_fields=['timestamp'])
        actor = self.actor('300')
        result = list_cases_page(self.config, actor, status='all', county='nakuru county',
                                 date_from='2026-12-01', date_to='2026-12-01', page=1)
        self.assertEqual(result['pagination']['total'], 1)
        self.assertEqual(result['items'][0]['case_id'], self.case.message_id)
        self.assertEqual(list_cases_page(self.config, actor, status='all',county='Nakuru County',
            date_from='2026-11-30',date_to='2026-11-30',page=1)['pagination']['total'],0)
        missing = list_cases_page(self.config, actor, status='all',county='__missing__',page=1)
        self.assertIn(second.message_id,[row['case_id'] for row in missing['items']])
        with self.assertRaises(ComplaintCaseError):
            list_cases_page(self.config,actor,date_from='2026-12-03',date_to='2026-12-01',page=1)
        # The report and export filter share the exact county predicate.
        rows = ParsedMessage.objects.filter(pk=self.case.pk)
        self.assertEqual(_apply_report_filters(rows,{'county':'Nakuru County','historical_scope':'include'}).count(),1)
        self.assertEqual(_apply_report_filters(rows,{'county':'__missing__','historical_scope':'include'}).count(),0)

    def test_queue_facets_filter_before_pagination_and_exclude_other_groups(self):
        self.case.branch_region = 'Training'; self.case.complaint_category = 'Burner'
        self.case.save(update_fields=['branch_region', 'complaint_category'])
        second = self.create_case(self.group.group_id, 'QUEUE-SECOND')
        second.branch_region = 'Other'; second.complaint_category = 'Leak'
        second.save(update_fields=['branch_region', 'complaint_category'])
        self.other_case.branch_region = 'Secret'; self.other_case.complaint_category = 'Secret'
        self.other_case.save(update_fields=['branch_region', 'complaint_category'])
        result = list_cases_page(self.config, self.actor('300'), branch='training', category='burner', page=20)
        self.assertEqual(result['pagination']['total'], 1)
        self.assertEqual(result['items'][0]['case_id'], self.case.message_id)
        self.assertNotIn('Secret', str(result['filter_options']))
        self.assertEqual(result['filter_options']['branches'], [{'label':'Training','count':1}])
        self.assertEqual(list_cases_page(self.config, self.actor('300'), branch='Secret', page=1)['pagination']['total'], 0)

    def signed_init_data(self, telegram_id='100'):
        pairs = {'auth_date': str(int(time.time())), 'user': json.dumps({'id': int(telegram_id)})}
        check = '\n'.join(f'{key}={value}' for key, value in sorted(pairs.items()))
        secret = hmac.new(b'WebAppData', b'test-bot-token', hashlib.sha256).digest()
        pairs['hash'] = hmac.new(secret, check.encode('utf-8'), hashlib.sha256).hexdigest()
        return urlencode(pairs)

    def test_list_is_group_scoped(self):
        cases = list_cases(self.config)
        self.assertEqual([case['case_id'] for case in cases], ['CASE-1'])
        self.assertEqual(cases[0]['reference_number'], 'CMP-1')
        self.assertTrue(cases[0]['recorded_at'])

        by_reference = list_cases(self.config, query=cases[0]['reference_number'])
        self.assertEqual([case['case_id'] for case in by_reference], ['CASE-1'])

        sequence = ComplaintCaseSequence.objects.get(group_id='__complaint_global__', year=0)
        next_number = sequence.next_number
        self.assertEqual(list_cases(self.config)[0]['reference_number'], cases[0]['reference_number'])
        sequence.refresh_from_db()
        self.assertEqual(sequence.next_number, next_number)

    def test_cleared_corrections_publish_full_snapshot_and_keep_removed_values(self):
        from core.services.complaint_corrections import correct
        self.case.county, self.case.sub_county, self.case.village = 'Nakuru County', 'Nakuru East', 'Synthetic old landmark'
        self.case.save(update_fields=['county', 'sub_county', 'village'])
        control = ensure_case_control(self.case, self.config)
        actor = self.actor('400')
        fields = {'sub_county':'', 'village':'', 'expected_revision':control.revision, 'client_request_id':'synthetic-clear'}
        first = correct(self.config, actor, self.case.message_id, fields)
        replay = correct(self.config, actor, self.case.message_id, fields)
        self.assertEqual(first['revision'], replay['revision'])
        self.case.refresh_from_db()
        self.assertEqual((self.case.sub_county, self.case.village), ('', ''))
        self.assertEqual(self.case.county, 'Nakuru County')
        changes = next(row['changes'] for row in first['updates'] if row.get('action') == 'fields_corrected')
        self.assertIn(('Synthetic old landmark', ''), [(c['old_value'], c['new_value']) for c in changes])
        from unittest.mock import Mock
        with patch('core.services.complaint_cases.get_sheets_service', return_value=Mock(spec=['update_case_row'])) as gateway:
            gateway.return_value.update_case_row.return_value = True
            from core.services.complaint_cases import update_sheet_case
            self.assertTrue(update_sheet_case(self.config, self.case, {}))
            snapshot = gateway.return_value.update_case_row.call_args.args[1]
        self.assertEqual(snapshot['village'], '')
        self.assertEqual(snapshot['sub_county'], '')
        self.assertEqual(snapshot['county'], 'Nakuru County')
        self.assertIn('customer_name', snapshot)

    def test_refresh_synced_complaint_is_scoped_idempotent_and_does_not_edit_case(self):
        from complaint_publications.services import queue_sheet, request_retry, SHEET_OPERATION
        from core.models import IntegrationOperation
        control = ensure_case_control(self.case, self.config)
        original = queue_sheet(self.config, self.case)
        original.status = 'succeeded'; original.save(update_fields=['status'])
        before = control.revision
        request_retry(self.config, self.actor('400'), self.case, refresh_snapshot=True, request_id='synthetic-refresh')
        request_retry(self.config, self.actor('400'), self.case, refresh_snapshot=True, request_id='synthetic-refresh')
        self.assertEqual(IntegrationOperation.objects.filter(operation_type=SHEET_OPERATION, source_id=str(control.pk)).count(), 2)
        control.refresh_from_db()
        self.assertEqual(control.revision, before)
        self.assertEqual(control.sync_status, 'pending')
        from django.core.exceptions import PermissionDenied
        with self.assertRaises(PermissionDenied):
            request_retry(self.config, self.actor('100'), self.case, refresh_snapshot=True, request_id='denied')

    def test_deleted_complaint_does_not_recreate_a_sheet_row(self):
        from core.services.complaint_publication import publish_case_snapshot
        from unittest.mock import Mock
        google = Mock(spec=['update_case_row'])
        ParsedMessage.objects.filter(pk=self.case.pk).delete()
        self.assertFalse(publish_case_snapshot(self.config, self.case, google))
        google.update_case_row.assert_not_called()

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', MINIAPP_ALLOW_INSECURE_DEV_AUTH=False)
    def test_location_options_allow_case_editor_without_creation_permission_and_deny_non_editor(self):
        WorkflowRoleCapability.objects.update_or_create(workflow='complaint_cases',role='IT',
            capability_key='complaint.case.create',defaults={'enabled':False,'effect':'deny'})
        query = {'group_id':self.group.group_id,'case_id':self.case.message_id,'county':'Nakuru County'}
        response = self.client.get(reverse('complaint_cases_location_options'), query,
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('400'))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['data']['sub_counties'])
        denied = self.client.get(reverse('complaint_cases_location_options'), query,
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'))
        self.assertEqual(denied.status_code, 403)

    @patch('core.services.complaint_cases.update_sheet_case', return_value=True)
    def test_hb_comments_are_append_only_and_preserve_case_timing(self, publish):
        control = ensure_case_control(self.case, self.config)
        before = (self.case.complaint_status, self.case.resolution_details, self.case.date_resolved, control.sla_due_at)
        fields = {'comment_text': 'Technician will call tomorrow.', 'expected_revision': control.revision, 'client_request_id': 'comment-one'}
        first = comment_case(self.config, self.actor('300'), self.case.message_id, fields)
        replay = comment_case(self.config, self.actor('300'), self.case.message_id, fields)
        self.assertEqual(first['revision'], replay['revision'])
        self.assertEqual(CaseUpdate.objects.filter(source='mini_app_comment').count(), 1)
        second = comment_case(self.config, self.actor('300'), self.case.message_id, {**fields, 'comment_text': 'Parts ordered.', 'expected_revision': first['revision'], 'client_request_id': 'comment-two'})
        self.case.refresh_from_db(); control.refresh_from_db()
        self.assertEqual(before, (self.case.complaint_status, self.case.resolution_details, self.case.date_resolved, control.sla_due_at))
        self.assertEqual(second['hb_comment_count'], 2)
        self.assertEqual(second['resolution_comments'][0]['note'], 'Parts ordered.')
        self.assertIn('HB Resolver', resolution_comments_text(self.case))
        self.assertTrue(resolution_comments_text(self.case).startswith('Technician will call tomorrow.\n'))
        self.assertTrue(resolution_comments_text(self.case).endswith(' — HB Resolver'))
        self.assertEqual(resolution_comments_text(self.case).count('\n────────────────────\n'), 1)
        self.assertEqual([row['actor_affiliation'] for row in second['updates'] if row['action'] == 'commented'], ['HB', 'HB'])
        self.assertLess(resolution_comments_text(self.case).index('Technician'), resolution_comments_text(self.case).index('Parts'))
        self.assertIn('Parts ordered.', resolution_history_text(self.case))
        self.assertEqual(list_cases(self.config)[0]['hb_comment_count'], 2)
        self.assertEqual(publish.call_count, 2)
        with self.assertRaises(ComplaintCaseError):
            comment_case(self.config, self.actor('300'), self.case.message_id, {**fields, 'comment_text': 'Different retry text'})

    @patch('core.services.complaint_cases.update_sheet_case', side_effect=RuntimeError('synthetic unavailable Sheet'))
    def test_comment_failure_preserves_local_save_and_rejects_stale_and_unauthorized(self, publish):
        control = ensure_case_control(self.case, self.config)
        fields = {'comment_text': 'Awaiting parts.', 'expected_revision': control.revision, 'client_request_id': 'comment-failure'}
        for identity in ('100', '200'):
            with self.assertRaises(ComplaintCaseError):
                comment_case(self.config, self.actor(identity), self.case.message_id, fields)
        with self.assertRaises(ComplaintCaseError):
            comment_case(self.config, self.actor('300'), self.other_case.message_id, fields)
        saved = comment_case(self.config, self.actor('300'), self.case.message_id, fields)
        self.assertEqual(saved['sync_status'], 'failed')
        self.assertEqual(saved['hb_comment_count'], 1)
        with self.assertRaises(ComplaintCaseConflict):
            comment_case(self.config, self.actor('300'), self.case.message_id, {**fields, 'client_request_id': 'stale-comment'})
        self.case.complaint_status = 'Closed'; self.case.save(update_fields=['complaint_status'])
        with self.assertRaises(ComplaintCaseError):
            comment_case(self.config, self.actor('300'), self.case.message_id, {**fields, 'expected_revision': saved['revision'], 'client_request_id': 'closed-comment'})

    @patch('core.services.complaint_cases.get_sheets_service')
    def test_comment_publishes_full_canonical_snapshot(self, gateway):
        from unittest.mock import Mock
        gateway.return_value = Mock(spec=['update_case_row'])
        gateway.return_value.update_case_row.return_value = True
        control = ensure_case_control(self.case, self.config)
        result = comment_case(self.config, self.actor('300'), self.case.message_id, {'comment_text': 'HB has seen this.', 'expected_revision': control.revision, 'client_request_id': 'snapshot-comment'})
        self.assertEqual(result['sync_status'], 'success')
        values = gateway.return_value.update_case_row.call_args.args[1]
        self.assertEqual(values['status'], 'OPENED')
        self.assertIn('HB has seen this.', values['resolution_comments'])
        self.assertEqual(values['date_resolved'], '')

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', MINIAPP_ALLOW_INSECURE_DEV_AUTH=False)
    @patch('core.services.complaint_cases.update_sheet_case', return_value=True)
    def test_comment_api_authenticates_authorizes_and_replays(self, publish):
        control = ensure_case_control(self.case, self.config)
        url = reverse('complaint_cases_comment', args=[self.case.message_id])
        fields = {'group_id': self.group.group_id, 'init_data': self.signed_init_data('300'), 'comment_text': 'Feedback only.', 'expected_revision': control.revision, 'client_request_id': 'api-comment'}
        response = self.client.post(url, fields)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['case']['status'], 'OPEN')
        self.assertEqual(self.client.post(url, fields).status_code, 200)
        denied = self.client.post(url, {**fields, 'init_data': self.signed_init_data('100'), 'client_request_id': 'officer-comment'})
        self.assertEqual(denied.status_code, 403)
        stale = self.client.post(url, {**fields, 'client_request_id': 'stale-api-comment'})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()['current_case']['hb_comment_count'], 1)

    @patch('core.services.portal_voice._trash_drive_file')
    @patch('core.services.complaint_cases.update_sheet_case', return_value=True)
    def test_comment_accepts_only_its_case_bound_voice_field(self, publish, trash_file):
        actor = self.actor('300')
        control = ensure_case_control(self.case, self.config)
        attempt = PortalVoiceTranscriptionAttempt.objects.create(
            user=actor.user, complaint_group=self.group, complaint_case=self.case,
            field_name=PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_COMMENT,
            request_id='comment-voice', audio_hash='a' * 64, audio_size=12, status='transcribed',
            transcript='Parts ordered.', drive_file_id='synthetic-comment-audio',
            deletion_status='pending', expires_at=timezone.now() + timedelta(hours=1),
        )
        fields = {'comment_text': 'Parts ordered.', 'expected_revision': control.revision, 'client_request_id': 'voice-comment', 'voice_transcription_id': str(attempt.pk)}
        attempt.field_name = PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE
        attempt.save(update_fields=['field_name'])
        with self.assertRaises(ComplaintCaseError):
            comment_case(self.config, actor, self.case.message_id, fields)
        attempt.field_name = PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_COMMENT
        attempt.save(update_fields=['field_name'])
        result = comment_case(self.config, actor, self.case.message_id, fields)
        attempt.refresh_from_db()
        self.assertEqual(result['status'], 'OPEN')
        self.assertEqual(attempt.status, 'accepted')
        trash_file.assert_called_once_with('synthetic-comment-audio')

    @patch('core.services.complaint_cases.get_sheets_service')
    def test_new_comment_during_publication_is_in_followup_snapshot(self, gateway):
        from unittest.mock import Mock
        gateway.return_value = Mock(spec=['update_case_row'])
        control = ensure_case_control(self.case, self.config)
        actor = self.actor('300')
        sent = []
        def remote_write(reference, values):
            sent.append(values)
            if len(sent) == 1:
                control.refresh_from_db()
                comment_case(self.config, actor, self.case.message_id, {'comment_text': 'Newer feedback.', 'expected_revision': control.revision, 'client_request_id': 'newer-feedback'})
            return True
        gateway.return_value.update_case_row.side_effect = remote_write
        result = comment_case(self.config, actor, self.case.message_id, {'comment_text': 'First feedback.', 'expected_revision': control.revision, 'client_request_id': 'first-feedback'})
        self.assertEqual(len(sent), 2)
        self.assertIn('Newer feedback.', sent[-1]['resolution_comments'])
        self.assertEqual(result['hb_comment_count'], 2)
        self.assertEqual(result['sync_status'], 'success')

    @patch('core.services.complaint_cases.update_sheet_case', return_value=True)
    def test_comments_survive_resolution_and_do_not_impersonate_reopen_history(self, publish):
        control = ensure_case_control(self.case, self.config)
        first = comment_case(self.config, self.actor('300'), self.case.message_id, {'comment_text': 'Repair booked.', 'expected_revision': control.revision, 'client_request_id': 'before-resolution'})
        closed = resolve_case(self.config, self.actor('300'), self.case.message_id, {'resolution_text': 'Burner replaced.', 'expected_revision': first['revision'], 'client_request_id': 'resolve-commented'}, [])
        self.assertEqual(closed['hb_comment_count'], 1)
        resolution = next(item for item in closed['updates'] if item['status'] == 'Closed')
        status_change = next(item for item in resolution['changes'] if item['field'] == 'status')
        self.assertEqual((status_change['old_value'], status_change['new_value']), ('Open', 'Closed'))
        reopened = reopen_case(self.config, self.actor('200'), self.case.message_id, {'reason': 'Problem returned.', 'expected_revision': closed['revision'], 'client_request_id': 'reopen-commented'})
        latest = comment_case(self.config, self.actor('300'), self.case.message_id, {'comment_text': 'Return visit booked.', 'expected_revision': reopened['revision'], 'client_request_id': 'after-reopen'})
        self.assertEqual(latest['hb_comment_count'], 2)
        self.assertEqual(latest['latest_reopen']['note'], 'Problem returned.')
        self.assertEqual(latest['latest_resolution']['note'], 'Burner replaced.')
        self.assertEqual([row['actor_affiliation'] for row in latest['updates']], ['HB', 'JBL', 'HB', 'HB'])
        from core.services.complaint_register import register_case
        self.assertEqual(register_case(str(self.case.pk))['updates'], latest['updates'])
        self.assertIn('Return visit booked.', resolution_history_text(self.case))

    @patch('core.services.complaint_cases.update_sheet_case', return_value=True)
    def test_history_affiliation_survives_live_role_changes(self, publish):
        control = ensure_case_control(self.case, self.config)
        comment_case(self.config, self.actor('300'), self.case.message_id, {'comment_text':'Feedback.', 'expected_revision':control.revision, 'client_request_id':'affiliation-comment'})
        AccessGrant.objects.filter(user=self.hb_staff, workflow='complaint_cases').update(role='OFFICER')
        self.assertEqual(complaint_history(self.case)[0]['actor_affiliation'], 'HB')

    def test_history_distinguishes_national_id_from_internal_customer_reference(self):
        control = ensure_case_control(self.case, self.config)
        CaseUpdate.objects.create(parsed_message=self.case, group_id=self.case.group_id,
                                  old_status='Open', new_status='Open', raw_update_text='Synthetic change',
                                  client_request_id='activity-identity')
        ComplaintCaseEvent.objects.create(case=control, revision=control.revision, action='updated',
            request_id='activity-identity', before_values={'customer_id': 'internal-old', 'national_id': '123456'},
            after_values={'customer_id': 'internal-new', 'national_id': '654321'})
        changes = complaint_history(self.case)[0]['changes']
        self.assertEqual([item['field'] for item in changes], ['national_id'])
        self.assertEqual(changes[0]['old_value'], '123456')

    def test_legacy_history_keeps_unknown_actor_and_resolution_note(self):
        CaseUpdate.objects.create(parsed_message=self.case, group_id=self.case.group_id, updated_by='Legacy staff', old_status='', new_status='Open', resolution_text='Legacy report.', raw_update_text='legacy', source='telegram')
        self.case.resolution_details = 'Original resolution without update record.'
        self.case.date_resolved = timezone.now()
        rows = complaint_history(self.case)
        self.assertEqual(rows[0]['actor_affiliation'], '')
        self.assertEqual(rows[-1]['note'], self.case.resolution_details)
        self.assertEqual(rows[-1]['actor_affiliation'], '')

    def test_mixed_role_history_identifies_the_action_not_the_primary_role(self):
        actor = replace(self.actor('300'), role='OFFICER', roles=('OFFICER', 'HB_STAFF'))
        update = CaseUpdate(parsed_message=self.case, source='mini_app_comment', new_status='Open')
        self.assertEqual(complaint_actor_affiliation(actor, update), 'HB')
        update.source = 'mini_app'
        update.new_status = 'Closed'
        self.assertEqual(complaint_actor_affiliation(actor, update), 'HB')
        update.new_status = 'Reopened'
        self.assertEqual(complaint_actor_affiliation(actor, update), 'JBL')
        update.source = 'mini_app_create'
        update.new_status = 'Open'
        self.assertEqual(complaint_actor_affiliation(actor, update), 'JBL')

    def test_new_reference_preserves_the_unpadded_sequence_number(self):
        sequence, _ = ComplaintCaseSequence.objects.update_or_create(
            group_id='__complaint_global__', year=0, defaults={'next_number': 897},
        )
        self.assertEqual(next_complaint_reference(), 'CMP-897')
        sequence.refresh_from_db()
        sequence.next_number = 1004
        sequence.save(update_fields=['next_number', 'updated_at'])
        self.assertEqual(next_complaint_reference(), 'CMP-1004')

    def test_new_reference_has_hyphen_without_zero_padding_and_skips_collisions(self):
        sequence, _ = ComplaintCaseSequence.objects.update_or_create(
            group_id='__complaint_global__', year=0, defaults={'next_number': 897},
        )
        existing_case = self.create_case('-100100', 'CASE-COLLISION')
        ComplaintCaseControl.objects.create(
            parsed_message=existing_case,
            reference_number='CMP-897',
            sla_started_at=timezone.now(),
        )

        self.assertEqual(next_complaint_reference(), 'CMP-898')
        sequence.refresh_from_db()
        self.assertEqual(sequence.next_number, 899)

    def test_existing_legacy_reference_is_not_reformatted(self):
        control = ComplaintCaseControl.objects.create(
            parsed_message=self.case,
            reference_number='CMP000001',
            sla_started_at=timezone.now(),
        )
        original_control_id = control.pk
        original_case_id = self.case.pk

        item = list_cases(self.config, query='CMP000001')[0]

        control.refresh_from_db()
        self.case.refresh_from_db()
        self.assertEqual(item['reference_number'], 'CMP000001')
        self.assertEqual(control.reference_number, 'CMP000001')
        self.assertEqual(control.pk, original_control_id)
        self.assertEqual(self.case.pk, original_case_id)

    def test_legacy_status_filter_remains_compatible_and_branch_filter_is_applied(self):
        self.case.branch_region = 'Nakuru'
        self.case.save(update_fields=['branch_region'])
        embu_case = self.create_case('-100100', 'CASE-3')
        embu_case.branch_region = 'Embu'
        embu_case.complaint_status = 'In Progress'
        embu_case.save(update_fields=['branch_region', 'complaint_status'])
        nakuru_case = self.create_case('-100100', 'CASE-4')
        nakuru_case.branch_region = 'Nakuru'
        nakuru_case.complaint_status = 'In Progress'
        nakuru_case.save(update_fields=['branch_region', 'complaint_status'])

        cases = list_cases(self.config, status='In Progress', branch='Embu')

        self.assertEqual({case['case_id'] for case in cases}, {'CASE-3'})

    def test_numbered_pages_are_limited_to_ten_and_report_totals(self):
        for index in range(11):
            self.create_case('-100100', f'CASE-PAGE-{index:02d}')

        first = list_cases_page(self.config, self.actor('100'), page=1, page_size=50)
        second = list_cases_page(self.config, self.actor('100'), page=2, page_size=50)

        self.assertEqual(len(first['items']), 10)
        self.assertEqual(len(second['items']), 2)
        self.assertEqual(first['pagination'], {'page': 1, 'pages': 2, 'total': 12, 'page_size': 10})
        self.assertEqual(first['start_index'], 1)
        self.assertEqual(second['start_index'], 11)
        self.assertFalse({item['case_id'] for item in first['items']} & {item['case_id'] for item in second['items']})

    def test_two_state_counts_are_group_scoped(self):
        self.case.complaint_status = 'In Progress'
        self.case.save(update_fields=['complaint_status'])
        control = ensure_case_control(self.case)
        control.sla_due_at = timezone.now() - timedelta(hours=1)
        control.save(update_fields=['sla_due_at'])

        counts = bootstrap_data(self.config, self.actor('100'))['counts']

        self.assertEqual(counts['pending'], 1)
        self.assertEqual(counts['resolved'], 0)
        self.assertEqual(counts['total'], 1)

    def test_resolved_case_age_uses_resolution_time_and_friendly_label(self):
        reported_at = timezone.now() - timedelta(days=8)
        resolved_at = reported_at + timedelta(days=3, hours=2)
        self.case.timestamp = reported_at
        self.case.complaint_status = 'Closed'
        self.case.date_resolved = resolved_at
        self.case.save(update_fields=['timestamp', 'complaint_status', 'date_resolved'])

        item = list_cases(self.config, status='Closed')[0]

        self.assertEqual(item['days_open'], 3)
        self.assertEqual(item['age_label'], 'Closed after 3 days')

    @override_settings(
        COMPLAINT_CASE_MAX_FILES_PER_UPDATE=4,
        COMPLAINT_CASE_MAX_FILE_SIZE_MB=7,
        COMPLAINT_CASE_MAX_TOTAL_UPLOAD_MB=18,
    )
    def test_bootstrap_exposes_evidence_limits_and_needs_details_count(self):
        self.case.complaint_status = 'Review Needed'
        self.case.save(update_fields=['complaint_status'])

        data = bootstrap_data(self.config, self.actor('100'))

        self.assertEqual(data['counts']['needs_details'], 1)
        self.assertEqual(data['evidence_limits'], {
            'max_files': 4, 'max_file_size_mb': 7, 'max_total_upload_mb': 18,
        })

    @override_settings(
        PORTAL_VOICE_INPUT_ENABLED=True, PORTAL_VOICE_PROVIDER='groq', GROQ_API_KEY='test-key',
        PORTAL_VOICE_MAX_SECONDS=30,
    )
    def test_bootstrap_exposes_only_voice_fields_allowed_for_the_actor(self):
        officer_voice = bootstrap_data(self.config, self.actor('100'))['voice_input']
        hb_voice = bootstrap_data(self.config, self.actor('300'))['voice_input']

        self.assertTrue(officer_voice['enabled'])
        self.assertEqual(officer_voice['max_seconds'], 30)
        self.assertIn('complaint_description', officer_voice['fields'])
        self.assertIn('complaint_resolution_note', officer_voice['fields'])
        self.assertIn('complaint_resolution_note', hb_voice['fields'])

    def test_bootstrap_lists_every_current_group_role_in_policy_order(self):
        AccessGrant.objects.create(
            user=self.officer, workflow='complaint_cases', role='MANAGER',
            group_configuration=self.group,
        )

        data = bootstrap_data(self.config, self.actor('100'))

        self.assertEqual(data['actor']['roles'], ['OFFICER', 'MANAGER'])
        self.assertEqual(data['actor']['role'], 'MANAGER')

    def test_branch_scoped_grant_still_sees_the_shared_group_queue(self):
        AccessGrant.objects.filter(user=self.officer, workflow='complaint_cases').update(branch='Nakuru')
        self.case.branch_region = 'Nakuru'
        self.case.save(update_fields=['branch_region'])
        embu_case = self.create_case('-100100', 'CASE-3')
        embu_case.branch_region = 'Embu'
        embu_case.save(update_fields=['branch_region'])

        cases = list_cases(self.config, self.actor('100'))

        self.assertCountEqual([case['case_id'] for case in cases], ['CASE-1', 'CASE-3'])

    def test_it_combines_all_live_complaint_role_capabilities(self):
        actor = self.actor('400')
        self.assertTrue({
            'complaint.case.create', 'complaint.case.details.complete',
            'complaint.case.update', 'complaint.case.close', 'complaint.case.reopen',
            'complaint.case.source.view', 'complaint.case.evidence.view',
            'complaint.case.evidence.manage', 'complaint.case.sync.retry',
            'complaint.case.export', 'complaint.reports.view',
        }.issubset(actor.capabilities))

    def test_branch_scoped_manager_can_reopen_any_resolved_case_in_the_group(self):
        AccessGrant.objects.filter(user=self.manager, workflow='complaint_cases').update(branch='Nakuru')
        self.case.branch_region = 'Embu'
        self.case.complaint_status = 'Closed'
        self.case.save(update_fields=['branch_region', 'complaint_status'])

        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = True
            reopened = reopen_case(
                self.config, self.actor('200'), 'CASE-1',
                {'client_request_id': 'cross-branch-reopen-1', 'expected_revision': 1, 'reason': 'Resolution was insufficient.'},
            )

        self.assertEqual(reopened['status'], 'REOPENED')

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_list_fragment_renders_authorized_cases(self):
        self.case.branch_region = 'Nakuru'
        self.case.save(update_fields=['branch_region'])
        embu_case = self.create_case('-100100', 'CASE-3')
        embu_case.branch_region = 'Embu'
        embu_case.save(update_fields=['branch_region'])

        response = self.client.post(
            reverse('complaint_cases_list_fragment'),
            {'group_id': self.group.group_id, 'branch': 'Nakuru', 'status': 'active'},
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
            HTTP_X_REQUEST_ID='complaint-list-fragment-1',
            HTTP_IDEMPOTENCY_KEY='complaint-list-fragment-1',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'complaint_cases/partials/case_list.html')
        self.assertContains(response, 'CASE-1')
        self.assertNotContains(response, 'CASE-3')

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_list_endpoint_returns_numbered_pagination_contract(self):
        response = self.client.post(
            reverse('complaint_cases_list'),
            data=json.dumps({'group_id': self.group.group_id, 'status': 'all', 'page': 1}),
            content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
            HTTP_X_REQUEST_ID='complaint-list-page-1',
            HTTP_IDEMPOTENCY_KEY='complaint-list-page-1',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['pagination']['page_size'], 10)
        self.assertEqual(payload['pagination']['total'], 1)
        self.assertEqual(payload['start_index'], 1)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_list_validation_uses_stable_message_contract(self):
        response = self.client.post(
            reverse('complaint_cases_list'),
            data=json.dumps({'group_id': self.group.group_id, 'status': 'all', 'page': 'invalid'}),
            content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
            HTTP_X_REQUEST_ID='complaint-invalid-page-1',
            HTTP_IDEMPOTENCY_KEY='complaint-invalid-page-1',
            HTTP_X_MINIAPP_MESSAGE_CONTRACT='2',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'validation_failed')
        self.assertEqual(response.json()['request_id'], 'complaint-invalid-page-1')
        self.assertNotIn('error', response.json())

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_hb_resolves_and_manager_reopens_through_dedicated_endpoints(self):
        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = True
            resolved = self.client.post(
                reverse('complaint_cases_resolve', args=['CASE-1']),
                data=json.dumps({
                    'group_id': self.group.group_id, 'client_request_id': 'api-resolve-1',
                    'expected_revision': 1, 'resolution_text': 'Customer remedy completed.',
                }), content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('300'),
            )
            reopened = self.client.post(
                reverse('complaint_cases_reopen', args=['CASE-1']),
                data=json.dumps({
                    'group_id': self.group.group_id, 'client_request_id': 'api-reopen-1',
                    'expected_revision': 2, 'reason': 'The remedy was incomplete.',
                }), content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('200'),
            )

        self.assertEqual(resolved.status_code, 200)
        self.assertEqual(resolved.json()['case']['status'], 'CLOSED')
        self.assertEqual(reopened.status_code, 200)
        self.assertEqual(reopened.json()['case']['status'], 'REOPENED')

    @override_settings(
        TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False,
        COMPLAINT_CATEGORY_AI_MODE='suggest',
        COMPLAINT_CATEGORY_AI_API_URL='https://ai.example.test/v1/chat/completions',
        COMPLAINT_CATEGORY_AI_API_KEY='test-key', COMPLAINT_CATEGORY_AI_MODEL='test-model',
    )
    def test_category_suggestion_endpoint_is_authenticated_and_read_only(self):
        ComplaintCategory.objects.update_or_create(
            key='system-performance', defaults={'label': 'System Performance', 'active': True},
        )
        ComplaintCategory.objects.update_or_create(
            key='other-complaint', defaults={'label': 'Other Complaint', 'active': True},
        )

        with patch(
            'core.services.complaint_category_inference.execute_guarded_read',
            return_value={
                'state': 'matched', 'category_key': 'system-performance',
                'alternative_keys': [], 'confidence': 'high',
                'reason': 'The complaint reports a lack of gas production.',
            },
        ):
            response = self.client.post(
                reverse('complaint_cases_category_suggestion'),
                data=json.dumps({'group_id': self.group.group_id, 'description': 'There is no gas production.'}),
                content_type='application/json',
                HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
                HTTP_X_REQUEST_ID='complaint-category-suggestion-1',
                HTTP_IDEMPOTENCY_KEY='complaint-category-suggestion-1',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['suggestion']['key'], 'system-performance')
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_category, '')

    @override_settings(
        TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False,
        PORTAL_VOICE_INPUT_ENABLED=True, PORTAL_VOICE_PROVIDER='groq',
        GROQ_API_KEY='test-key', PORTAL_VOICE_MODEL='whisper-large-v3',
        PORTAL_VOICE_MAX_SECONDS=30, PORTAL_VOICE_DAILY_REQUEST_LIMIT=1000,
        PORTAL_VOICE_DAILY_AUDIO_SECONDS=14400,
        PORTAL_VOICE_USER_DAILY_REQUEST_LIMIT=60,
        PORTAL_VOICE_RETRY_RETENTION_MINUTES=60,
    )
    @patch('core.services.portal_voice._call_groq', return_value=('The system has no gas.', 1100, 'groq-complaint-api', 'en', -0.1))
    @patch('core.services.portal_voice._drive_upload', return_value='drive-complaint-api')
    def test_voice_endpoint_creates_and_cancels_a_group_bound_attempt(self, _upload, _groq):
        response = self.client.post(
            reverse('complaint_cases_voice_transcription'),
            {
                'group_id': self.group.group_id,
                'client_request_id': 'complaint-voice-api-1',
                'field_name': 'complaint_description',
                'duration_ms': '1200', 'language_mode': 'auto',
                'audio': SimpleUploadedFile('recording.webm', b'synthetic-audio', content_type='audio/webm'),
            },
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
            HTTP_X_REQUEST_ID='complaint-voice-api-1',
            HTTP_IDEMPOTENCY_KEY='complaint-voice-api-1',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        attempt = PortalVoiceTranscriptionAttempt.objects.get(pk=payload['transcription_id'])
        self.assertEqual(attempt.complaint_group, self.group)
        self.assertIsNone(attempt.farmer_id)
        with patch('core.services.portal_voice._trash_drive_file') as trash:
            cancelled = self.client.post(
                reverse('complaint_cases_voice_transcription_cancel', args=[attempt.pk]),
                {
                    'group_id': self.group.group_id,
                    'client_request_id': 'complaint-voice-cancel-1',
                },
                HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
                HTTP_X_REQUEST_ID='complaint-voice-cancel-1',
                HTTP_IDEMPOTENCY_KEY='complaint-voice-cancel-1',
            )
        self.assertEqual(cancelled.status_code, 200)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'cancelled')
        self.assertEqual(attempt.transcript, '')
        trash.assert_called_once_with('drive-complaint-api')

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_location_options_endpoint_is_an_authenticated_read(self):
        response = self.client.get(
            reverse('complaint_cases_location_options'),
            {
                'group_id': self.group.group_id,
                'branch': 'Nakuru',
                'county': self.location_fields['county'],
            },
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()['data']
        self.assertIn('Nakuru', {item['name'] for item in payload['branches']})
        self.assertIn('Nakuru County', {item['name'] for item in payload['counties']})
        self.assertIn('Nakuru East', {item['name'] for item in payload['sub_counties']})

        post_response = self.client.post(
            reverse('complaint_cases_location_options'),
            data=json.dumps({'group_id': self.group.group_id}),
            content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
        )
        self.assertEqual(post_response.status_code, 405)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_stale_resolution_response_includes_the_winning_resolution(self):
        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = True
            self.client.post(
                reverse('complaint_cases_resolve', args=['CASE-1']),
                data=json.dumps({
                    'group_id': self.group.group_id, 'client_request_id': 'api-winner-1',
                    'expected_revision': 1, 'resolution_text': 'Winning resolution.',
                }), content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('300'),
            )
            conflict = self.client.post(
                reverse('complaint_cases_resolve', args=['CASE-1']),
                data=json.dumps({
                    'group_id': self.group.group_id, 'client_request_id': 'api-loser-1',
                    'expected_revision': 1, 'resolution_text': 'Losing draft.',
                }), content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('300'),
            )

        self.assertEqual(conflict.status_code, 409)
        payload = conflict.json()
        self.assertEqual(payload['code'], 'revision_conflict')
        self.assertEqual(payload['current_case']['latest_resolution']['note'], 'Winning resolution.')

    def test_registry_resolves_a_group_added_after_the_initial_cache(self):
        GroupRegistry._instance = None
        GroupRegistry.get_instance()
        added = GroupSheetConfiguration.objects.create(
            group_id='-100101', sheet_id='later-sheet', sheet_name='Later', workflow={'type': 'case'},
        )

        resolved = GroupRegistry.get_instance().get_group(added.group_id)

        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.group_id, added.group_id)
        self.assertEqual(resolved.sheet_id, 'later-sheet')

    def test_officer_cannot_mutate_a_pending_case(self):
        with self.assertRaisesMessage(ComplaintCaseError, 'does not permit this complaint transition'):
            update_case(self.config, self.actor('100'), 'CASE-1', {
                'client_request_id': 'request-1', 'status': 'Open',
                'resolution_text': 'Called the client.', 'expected_revision': 1,
            }, [])

    def test_officer_cannot_close_case(self):
        with self.assertRaisesMessage(ComplaintCaseError, 'does not permit this complaint transition'):
            resolve_case(
                self.config, self.actor('100'), 'CASE-1',
                {'client_request_id': 'request-2', 'expected_revision': 1, 'resolution_text': 'Done'}, [],
            )

    def test_jbl_cannot_resolve_hb_case_and_can_reopen(self):
        with self.assertRaisesMessage(ComplaintCaseError, 'does not permit this complaint transition'):
            resolve_case(
                self.config, self.actor('200'), 'CASE-1',
                {'client_request_id': 'manager-resolve-denied', 'expected_revision': 1, 'resolution_text': 'Done'}, [],
            )
        self.case.complaint_status = 'Closed'
        self.case.save(update_fields=['complaint_status'])
        with patch('core.services.complaint_cases.update_sheet_case', return_value=True):
            result = reopen_case(
                self.config, self.actor('100'), 'CASE-1',
                {'client_request_id': 'officer-reopen-allowed', 'expected_revision': 1, 'reason': 'Insufficient'},
            )
        self.assertEqual(result['stored_status'], 'Reopened')

    def test_hb_resolver_can_create_complaints_addressed_to_jbl(self):
        with patch('core.services.complaint_cases.append_parsed_message_to_sheet', return_value=True):
            result = create_complaint_case(self.config, self.actor('300'), {
                'client_request_id': 'hb-create-allowed', 'client_name': 'Synthetic Client',
                'customer_id': '123456', 'customer_phone': '0712345678', 'branch_region': 'Nakuru',
                'complaint_category': 'Product issue', 'complaint_description': 'A complaint for JBL.',
                **self.location_fields,
            }, [])
        self.assertEqual(result['case']['addressed_to'], 'JBL')

    @patch('core.services.complaint_cases.append_parsed_message_to_sheet', return_value=True)
    def test_officer_completes_review_details_idempotently(self, append_to_sheet):
        self.case.complaint_status = 'Review Needed'
        self.case.customer_id = ''
        self.case.complaint_category = self.category.label
        self.case.save(update_fields=['complaint_status', 'customer_id', 'complaint_category'])
        ensure_case_control(self.case, self.config)
        fields = {
            'client_request_id': 'complete-details-1',
            'expected_revision': 1,
            'customer_id': '100100',
            'complaint_category': self.category.label,
        }

        first = complete_review_details(self.config, self.actor('100'), 'CASE-1', fields)
        replay = complete_review_details(self.config, self.actor('100'), 'CASE-1', fields)

        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Open')
        self.assertEqual(self.case.customer_id, '100100')
        self.assertFalse(first['needs_details'])
        self.assertFalse(replay['needs_details'])
        self.assertEqual(self.case.case_updates.filter(source='mini_app_review_completion').count(), 1)
        self.assertEqual(self.case.complaint_control.events.filter(action='details_completed').count(), 1)
        append_to_sheet.assert_called_once()

    def test_hb_staff_cannot_complete_review_details(self):
        self.case.complaint_status = 'Review Needed'
        self.case.customer_id = ''
        self.case.complaint_category = self.category.label
        self.case.save(update_fields=['complaint_status', 'customer_id', 'complaint_category'])

        with self.assertRaisesMessage(ComplaintCaseError, 'does not permit completing complaint details'):
            complete_review_details(self.config, self.actor('300'), 'CASE-1', {
                'client_request_id': 'complete-details-2', 'expected_revision': 1,
                'customer_id': '100101', 'complaint_category': self.category.label,
            })

    @override_settings(COMPLAINT_CATEGORY_AI_MODE='off')
    def test_disabled_category_inference_never_assigns(self):
        result = suggest_category(self.config, 'The broken pipe is leaking gas at the connection.')

        self.assertEqual(result['state'], 'unavailable')
        self.assertIsNone(result['suggestion'])
        self.assertEqual(self.case.complaint_category, '')

    def test_failed_drive_upload_is_recorded_without_losing_case_update(self):
        evidence = SimpleUploadedFile('photo.jpg', b'\xff\xd8\xff\xe0synthetic-image', content_type='image/jpeg')
        with patch('core.services.complaint_cases.get_sheets_service') as get_service, patch(
            'core.services.complaint_cases.GoogleDriveMediaStorage.upload', side_effect=RuntimeError('offline')
        ):
            get_service.return_value.update_case_row.return_value = True
            resolve_case(
                self.config, self.actor('300'), 'CASE-1',
                {'client_request_id': 'request-3', 'resolution_text': 'Resolved with photo.', 'expected_revision': 1}, [evidence],
            )
        self.assertEqual(ComplaintCaseEvidence.objects.get().upload_status, 'failed')
        self.assertTrue(ComplaintCaseEvidence.objects.get().storage_filename.startswith('HB-EV-CMP-'))
        self.assertEqual(self.case.case_updates.count(), 1)

    def test_sheet_failure_does_not_roll_back_local_case_update(self):
        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = False
            result = resolve_case(
                self.config, self.actor('300'), 'CASE-1',
                {'client_request_id': 'local-first-1', 'expected_revision': 1, 'resolution_text': 'Resolved locally.'}, [],
            )
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Closed')
        self.assertEqual(result['sync_status'], 'failed')
        self.assertEqual(self.case.case_updates.get().sync_status, 'failed')

    def test_spoofed_image_extension_is_rejected(self):
        evidence = SimpleUploadedFile('photo.jpg', b'not-an-image', content_type='image/jpeg')
        with self.assertRaisesMessage(ComplaintCaseError, 'genuine JPEG'):
            resolve_case(
                self.config, self.actor('300'), 'CASE-1',
                {'client_request_id': 'spoofed-file-1', 'expected_revision': 1, 'resolution_text': 'Evidence.'}, [evidence],
            )

    def test_new_docx_evidence_is_rejected(self):
        evidence = SimpleUploadedFile(
            'legacy.docx', b'PK\x03\x04legacy-docx',
            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        )
        with self.assertRaisesMessage(ComplaintCaseError, 'JPEG, PNG, WebP, or PDF'):
            resolve_case(
                self.config, self.actor('300'), 'CASE-1',
                {'client_request_id': 'docx-denied-1', 'expected_revision': 1, 'resolution_text': 'Evidence.'}, [evidence],
            )

    def test_evidence_filename_does_not_expose_customer_id(self):
        self.case.customer_id = 'ID 123/456'
        self.case.save(update_fields=['customer_id'])

        officer_filename = evidence_filename(
            self.config, self.case, self.actor('100'), 'site photo.jpg', 1,
        )
        hb_filename = evidence_filename(
            self.config, self.case, self.actor('300'), 'completion.pdf', 2,
        )
        self.assertNotIn('123456', officer_filename)
        self.assertRegex(officer_filename, r'^JBL-EV-CMP-\d+-1\.jpg$')
        self.assertRegex(hb_filename, r'^HB-EV-CMP-\d+-2\.pdf$')

    def test_stale_revision_is_rejected_without_overwriting_the_first_update(self):
        actor = self.actor('300')
        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = True
            resolve_case(self.config, actor, 'CASE-1', {
                'client_request_id': 'revision-first', 'expected_revision': 1,
                'resolution_text': 'First resolution.',
            }, [])
            with self.assertRaises(ComplaintCaseConflict):
                resolve_case(self.config, actor, 'CASE-1', {
                    'client_request_id': 'revision-stale', 'expected_revision': 1,
                    'resolution_text': 'Stale resolution.',
                }, [])
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Closed')
        self.assertEqual(ComplaintCaseEvent.objects.filter(case__parsed_message=self.case).count(), 1)

    def test_manager_can_reopen_a_resolved_case(self):
        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = True
            resolve_case(self.config, self.actor('300'), 'CASE-1', {
                'client_request_id': 'resolve-before-reopen', 'expected_revision': 1,
                'resolution_text': 'Initial remedy.',
            }, [])
            result = reopen_case(self.config, self.actor('200'), 'CASE-1', {
                'client_request_id': 'manager-reopen', 'expected_revision': 2,
                'reason': 'The remedy did not address the reported fault.',
            })
        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Reopened')
        self.assertEqual(result['latest_resolution']['note'], 'Initial remedy.')
        self.assertEqual(result['latest_reopen']['note'], 'The remedy did not address the reported fault.')

    def test_resolution_retry_returns_the_first_result_without_a_second_event(self):
        fields = {
            'client_request_id': 'resolve-retry-1', 'expected_revision': 1,
            'resolution_text': 'Resolved once.',
        }
        with patch('core.services.complaint_cases.get_sheets_service') as get_service:
            get_service.return_value.update_case_row.return_value = True
            first = resolve_case(self.config, self.actor('300'), 'CASE-1', fields, [])
            replay = resolve_case(self.config, self.actor('300'), 'CASE-1', fields, [])

        self.assertEqual(first['revision'], replay['revision'])
        self.assertEqual(self.case.case_updates.filter(client_request_id='resolve-retry-1').count(), 1)
        self.assertEqual(ComplaintCaseEvent.objects.filter(case__parsed_message=self.case).count(), 1)

    @patch('core.services.portal_voice._trash_drive_file')
    def test_resolution_accepts_only_the_case_bound_voice_note(self, trash_file):
        actor = self.actor('300')
        attempt = PortalVoiceTranscriptionAttempt.objects.create(
            user=actor.user, complaint_group=self.group, complaint_case=self.case,
            field_name=PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE,
            request_id='resolution-voice-attempt', audio_hash='e' * 64, audio_size=12,
            audio_mime_type='audio/webm', duration_ms=1200, status='transcribed',
            transcript='The burner was replaced.', drive_file_id='drive-resolution',
            deletion_status='pending', expires_at=timezone.now() + timedelta(hours=1),
        )

        result = resolve_case(self.config, actor, 'CASE-1', {
            'client_request_id': 'resolution-with-voice', 'expected_revision': 1,
            'resolution_text': 'The burner was replaced and tested.',
            'voice_transcription_id': str(attempt.pk),
        }, [])

        attempt.refresh_from_db()
        self.assertEqual(result['status'], 'CLOSED')
        self.assertEqual(attempt.status, 'accepted')
        self.assertEqual(attempt.transcript, '')
        trash_file.assert_called_once_with('drive-resolution')

    def test_resolution_rejects_a_description_voice_attempt(self):
        actor = self.actor('300')
        attempt = PortalVoiceTranscriptionAttempt.objects.create(
            user=actor.user, complaint_group=self.group,
            field_name=PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION,
            request_id='wrong-resolution-voice', audio_hash='f' * 64, audio_size=12,
            audio_mime_type='audio/webm', duration_ms=1200, status='transcribed',
            transcript='Original complaint.', expires_at=timezone.now() + timedelta(hours=1),
        )

        with self.assertRaises(ComplaintCaseError):
            resolve_case(self.config, actor, 'CASE-1', {
                'client_request_id': 'resolution-wrong-voice', 'expected_revision': 1,
                'resolution_text': 'Resolved.', 'voice_transcription_id': str(attempt.pk),
            }, [])

        self.case.refresh_from_db()
        self.assertEqual(self.case.complaint_status, 'Open')

    def test_imported_case_exposes_audited_batch_attribution(self):
        batch = ComplaintCaseImportBatch.objects.create(
            group_id=self.config.group_id, source_telegram_message_id='telegram-batch-1',
            initiated_by=self.manager, actor_label='Manager One', telegram_user_id_snapshot='200',
            source_hash='a' * 64, status=ComplaintCaseImportBatch.STATUS_COMPLETED,
            source_count=1, created_count=1,
        )
        ComplaintCaseImportItem.objects.create(batch=batch, parsed_message=self.case, source_index=0)

        item = list_cases(self.config, self.actor('100'))[0]

        self.assertEqual(item['source_attribution']['type'], 'batch')
        self.assertEqual(item['source_attribution']['actor'], 'MANAGER ONE')

    def test_import_batch_reservation_is_retired_for_every_actor(self):
        with self.assertRaises(ComplaintImportAuthorizationError):
            reserve_complaint_import_batch(
                actor=self.manager,
                group_id=self.config.group_id,
                source_telegram_message_id='telegram-batch-service-1',
                telegram_user_id='200',
                source_hash='a' * 64,
                source_count=2,
            )
        admin_user = get_user_model().objects.create_superuser(
            username='complaint-import-superuser', password='unused-test-password',
        )
        with self.assertRaisesMessage(ComplaintImportAuthorizationError, 'retired'):
            reserve_complaint_import_batch(
                actor=admin_user,
                group_id=self.config.group_id,
                source_telegram_message_id='telegram-batch-service-1',
                telegram_user_id='900',
                source_hash='a' * 64,
                source_count=2,
            )
        self.assertFalse(ComplaintCaseImportBatch.objects.filter(
            group_id=self.config.group_id,
            source_telegram_message_id='telegram-batch-service-1',
        ).exists())

    def test_import_item_association_and_finalization_are_idempotent(self):
        admin_user = get_user_model().objects.create_superuser(
            username='complaint-attribution-superuser', password='unused-test-password',
        )
        batch = ComplaintCaseImportBatch.objects.create(
            group_id=self.config.group_id,
            source_telegram_message_id='telegram-batch-service-2',
            initiated_by=admin_user, telegram_user_id_snapshot='901',
            source_hash='c' * 64,
            source_count=1, status=ComplaintCaseImportBatch.STATUS_QUEUED,
        )
        first_item, first_created = associate_complaint_import_item(
            batch=batch,
            parsed_message=self.case,
            source_index=0,
        )
        replay_item, replay_created = associate_complaint_import_item(
            batch=batch,
            parsed_message=self.case,
            source_index=0,
        )

        self.assertTrue(first_created)
        self.assertFalse(replay_created)
        self.assertEqual(first_item.pk, replay_item.pk)
        with self.assertRaises(ComplaintImportConflict):
            associate_complaint_import_item(
                batch=batch,
                parsed_message=self.other_case,
                source_index=0,
            )

        completed = finalize_complaint_import_batch(
            batch=batch,
            created_count=1,
            matched_count=0,
            rejected_count=0,
            error_count=0,
        )
        replayed_completion = finalize_complaint_import_batch(
            batch=batch,
            created_count=99,
            matched_count=99,
            rejected_count=1,
            error_count=1,
        )
        self.assertEqual(completed.status, ComplaintCaseImportBatch.STATUS_COMPLETE)
        self.assertEqual(replayed_completion.created_count, 1)
        self.assertEqual(replayed_completion.error_count, 0)

    def test_legacy_import_never_guesses_an_uploader(self):
        self.case.source = 'whatsapp_export'
        self.case.save(update_fields=['source'])

        item = list_cases(self.config, self.actor('100'))[0]

        self.assertEqual(item['source_attribution']['type'], 'legacy_batch')
        self.assertEqual(item['source_attribution']['label'], 'Imported from another system')

    @patch('core.services.complaint_cases.append_parsed_message_to_sheet', return_value=True)
    def test_officer_can_create_an_auditable_case_once_with_a_retry_identifier(self, append_to_sheet):
        def mark_case_synced(case, **_kwargs):
            case.synced_to_sheets = True
            case.last_sync_error = ''
            case.save(update_fields=['synced_to_sheets', 'last_sync_error'])
            return True

        append_to_sheet.side_effect = mark_case_synced
        fields = {
            'client_request_id': 'create-complaint-001',
            'client_name': "new o'NEIL client",
            'customer_phone': '0712345678',
            'secondary_phone': '0112345678',
            'customer_id': '00123456',
            'branch_region': 'Nakuru',
            'complaint_category': 'Product issue',
            'complaint_description': 'The unit requires a field visit.',
            'latitude': '-1.286389',
            'longitude': '36.817223',
            **self.location_fields,
        }

        first = create_complaint_case(self.config, self.actor('100'), fields, [])
        second = create_complaint_case(self.config, self.actor('100'), fields, [])

        case = ParsedMessage.objects.get(message_id=first['case']['case_id'])
        self.assertEqual(first['case']['case_id'], second['case']['case_id'])
        self.assertRegex(first['case']['reference_number'], r'^CMP-[1-9]\d*$')
        self.assertEqual(case.customer_name, "NEW O'NEIL CLIENT")
        self.assertRegex(first['case']['case_id'], r'^CMP-\d{4}-001$')
        sequence = ComplaintCaseSequence.objects.get(group_id=self.config.group_id)
        self.assertEqual(sequence.next_number, 2)
        self.assertEqual(case.customer_phone, '254712345678')
        self.assertEqual(case.secondary_phone, '254112345678')
        self.assertEqual(case.county, 'Nakuru County')
        self.assertEqual(case.sub_county, 'Nakuru East')
        self.assertEqual(case.village, 'Test Village')
        self.assertEqual(case.sender, 'Officer One')
        self.assertIsNotNone(case.complaint_control.county_ref_id)
        self.assertIsNotNone(case.complaint_control.sub_county_ref_id)
        self.assertEqual(case.complaint_status, 'Open')
        self.assertEqual(case.source, 'complaint_mini_app')
        self.assertTrue(case.raw_message)
        self.assertEqual(CaseUpdate.objects.filter(parsed_message=case).count(), 1)
        append_to_sheet.assert_not_called()
        self.assertEqual(case.complaint_control.sync_status, 'pending')

    @override_settings(
        COMPLAINT_CATEGORY_AI_MODE='shadow', COMPLAINT_CATEGORY_AI_MODEL='test-model',
        COMPLAINT_CATEGORY_AI_PROMPT_VERSION='test-v1',
    )
    def test_create_audits_ai_suggestion_against_final_choice_without_prose(self):
        description = 'The unit requires a field visit because the burner does not ignite.'
        token = _signed_evidence(
            {
                'state': 'matched', 'category_key': 'product-issue',
                'alternative_keys': [], 'confidence': 'high',
            },
            description=description,
            catalogue_digest='test-catalogue-digest',
        )
        fields = {
            'client_request_id': 'create-complaint-ai-audit-001',
            'client_name': 'Inference Audit Client',
            'customer_phone': '0712345678',
            'customer_id': '00123456',
            'branch_region': 'Nakuru',
            'complaint_category': 'Product issue',
            'complaint_description': description,
            'category_inference_token': token,
            **self.location_fields,
        }

        result = create_complaint_case(self.config, self.actor('100'), fields, [])

        event = ComplianceAuditEvent.objects.get(
            subject_id=str(result['case']['id']),
            action='complaint.category_suggestion_reviewed',
        )
        self.assertEqual(event.after_values['suggested_category_key'], 'product-issue')
        self.assertEqual(event.after_values['final_category_key'], 'product-issue')
        self.assertTrue(event.after_values['accepted'])
        serialized_event = json.dumps({'after': event.after_values, 'metadata': event.metadata})
        self.assertNotIn(description, serialized_event)

    @override_settings(
        COMPLAINT_CATEGORY_AI_MODE='shadow', COMPLAINT_CATEGORY_AI_MODEL='test-model',
        COMPLAINT_CATEGORY_AI_PROMPT_VERSION='test-v1',
    )
    @patch(
        'core.services.complaint_cases.record_category_inference_review',
        side_effect=RuntimeError('audit unavailable'),
    )
    def test_ai_audit_failure_does_not_block_complaint_creation(self, _record_review):
        description = 'The unit requires a field visit because the burner does not ignite.'
        token = _signed_evidence(
            {
                'state': 'matched', 'category_key': 'product-issue',
                'alternative_keys': [], 'confidence': 'high',
            },
            description=description,
            catalogue_digest='test-catalogue-digest',
        )

        result = create_complaint_case(self.config, self.actor('100'), {
            'client_request_id': 'create-complaint-ai-audit-failure-001',
            'client_name': 'Inference Audit Failure Client',
            'customer_phone': '0712345678', 'customer_id': '00123457',
            'branch_region': 'Nakuru', 'complaint_category': 'Product issue',
            'complaint_description': description, 'category_inference_token': token,
            **self.location_fields,
        }, [])

        self.assertTrue(result['created'])
        self.assertTrue(ParsedMessage.objects.filter(pk=result['case']['id']).exists())

    def test_case_reference_sequence_resets_for_each_calendar_year(self):
        first_2026 = next_complaint_case_id(
            self.config,
            reference_at=timezone.make_aware(datetime(2026, 12, 31, 23, 0)),
        )
        first_2027 = next_complaint_case_id(
            self.config,
            reference_at=timezone.make_aware(datetime(2027, 1, 1, 9, 0)),
        )

        self.assertEqual(first_2026, 'CMP-2026-001')
        self.assertEqual(first_2027, 'CMP-2027-001')

    def test_new_case_requires_customer_id_even_when_phone_is_present(self):
        with self.assertRaisesMessage(ComplaintCaseError, 'Customer National ID'):
            create_complaint_case(
                self.config,
                self.actor('100'),
                {
                    'client_request_id': 'create-complaint-002',
                    'client_name': 'New Client',
                    'customer_phone': '0712345678',
                    'branch_region': 'Nakuru',
                    'complaint_category': 'Product issue',
                    'complaint_description': 'The unit requires a field visit.',
                },
                [],
            )

    def test_new_case_requires_primary_phone_even_when_customer_id_is_present(self):
        with self.assertRaisesMessage(ComplaintCaseError, 'primary phone number'):
            create_complaint_case(
                self.config,
                self.actor('100'),
                {
                    'client_request_id': 'create-complaint-002-phone',
                    'client_name': 'New Client',
                    'customer_id': '00123456',
                    'branch_region': 'Nakuru',
                    'complaint_category': 'Product issue',
                    'complaint_description': 'The unit requires a field visit.',
                },
                [],
            )

    def test_branch_scoped_officer_cannot_forge_an_out_of_scope_create(self):
        AccessGrant.objects.filter(user=self.officer, workflow='complaint_cases').update(branch='Nakuru')
        embu = OperationalLocation.objects.filter(
            location_type='branch', name__iexact='Embu', active=True,
        ).first()
        if not embu:
            embu = OperationalLocation.objects.create(
                location_type='branch', name='Embu', code='TEST-EMBU-BRANCH',
            )
        county = OperationalLocation.objects.get(code=self.location_fields['county'])
        BranchServiceArea.objects.get_or_create(branch=embu, area=county)

        with self.assertRaisesMessage(ComplaintCaseError, 'authorized complaint scope'):
            create_complaint_case(
                self.config, self.actor('100'), {
                    'client_request_id': 'out-of-scope-create-1',
                    'client_name': 'Out Of Scope', 'customer_id': '00400',
                    'customer_phone': '0712345678',
                    'branch_region': 'Embu', 'complaint_category': 'Product issue',
                    'complaint_description': 'This must not be created.',
                    **self.location_fields,
                }, [],
            )

    def test_customer_id_is_digits_only_and_preserves_leading_zeroes(self):
        with self.assertRaisesMessage(ComplaintCaseError, 'digits only'):
            create_complaint_case(
                self.config, self.actor('100'), {
                    'client_request_id': 'create-invalid-id', 'client_name': 'Invalid ID',
                    'customer_phone': '0712345678', 'customer_id': 'ID-300',
                    'branch_region': 'Nakuru', 'complaint_category': 'Product issue',
                    'complaint_description': 'Invalid identifier should not be saved.',
                }, [],
            )

        with patch('core.services.complaint_cases.append_parsed_message_to_sheet', return_value=False):
            result = create_complaint_case(
                self.config, self.actor('100'), {
                    'client_request_id': 'create-leading-zero-id', 'client_name': 'Leading Zero',
                    'customer_phone': '0712345678', 'customer_id': '00123456', 'branch_region': 'Nakuru',
                    'complaint_category': 'Product issue',
                    'complaint_description': 'Identifier should preserve leading zeroes.',
                    **self.location_fields,
                }, [],
            )
        self.assertEqual(ParsedMessage.objects.get(pk=result['case']['id']).customer_id, '00123456')

    @override_settings(
        TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False,
        GOOGLE_DRIVE_MEDIA_FOLDER_ID='test-complaint-evidence-folder',
    )
    def test_evidence_is_streamed_in_app_without_exposing_drive_url(self):
        update = CaseUpdate.objects.create(
            parsed_message=self.case, group_id=self.group.group_id,
            updated_by='Officer One', raw_update_text='Evidence uploaded.',
        )
        evidence = ComplaintCaseEvidence.objects.create(
            parsed_message=self.case, case_update=update, group_id=self.group.group_id,
            original_filename='site-photo.jpg', mime_type='image/jpeg', size=8,
            content_hash='e' * 64, drive_file_id='drive-file-id',
            drive_url='https://drive.example/private', upload_status='success',
        )

        with patch('core.api.complaint_case_views.GoogleDriveMediaStorage.download', return_value=b'jpeg-data'):
            response = self.client.post(
                reverse('complaint_cases_evidence_access', args=[evidence.pk]),
                data=json.dumps({'group_id': self.group.group_id, 'client_request_id': 'evidence-open-1'}),
                content_type='application/json',
                HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data('100'),
                HTTP_X_REQUEST_ID='evidence-open-1',
                HTTP_IDEMPOTENCY_KEY='evidence-open-1',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'jpeg-data')
        self.assertEqual(response['Content-Type'], 'image/jpeg')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertNotIn('drive.example', response.content.decode('latin1'))
        self.assertTrue(ComplaintCaseEvent.objects.filter(
            case__parsed_message=self.case, action='evidence_opened',
        ).exists())

    @patch('core.services.complaint_cases.append_parsed_message_to_sheet', return_value=True)
    def test_new_case_returns_before_deferred_sheet_publication(self, append_to_sheet):
        result = create_complaint_case(
            self.config,
            self.actor('100'),
            {
                'client_request_id': 'create-complaint-003',
                'client_name': 'Deferred Sync Client',
                'customer_phone': '0712345678',
                'customer_id': '00300',
                'branch_region': 'Nakuru',
                'complaint_category': 'Product issue',
                'complaint_description': 'Create locally and retry the Sheet sync later.',
                **self.location_fields,
            },
            [],
        )

        case = ParsedMessage.objects.get(message_id=result['case']['case_id'])
        self.assertTrue(result['created'])
        self.assertFalse(result['synced_to_sheet'])
        self.assertTrue(result['publication_deferred'])
        self.assertEqual(case.complaint_control.sync_status, 'pending')
        self.assertEqual(case.case_updates.count(), 1)
        append_to_sheet.assert_not_called()

        detail = finish_created_case(
            self.config, self.actor('100'), case.message_id,
            creation_request_id='create-complaint-003', uploaded_files=[],
        )
        append_to_sheet.assert_called_once()
        self.assertEqual(detail['sync_status'], 'success')


class ComplaintCommentConcurrencyTests(TransactionTestCase):
    setUp = ComplaintCaseServiceTests.setUp
    create_case = ComplaintCaseServiceTests.create_case
    actor = ComplaintCaseServiceTests.actor

    @skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL row locks')
    @patch('core.services.complaint_cases.update_sheet_case', return_value=True)
    def test_comment_and_resolution_race_accepts_exactly_one_revision(self, publish):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        control = ensure_case_control(self.case, self.config)
        actor = self.actor('300')
        barrier = Barrier(2)
        def save(action):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                fields = {'expected_revision': control.revision, 'client_request_id': f'race-{action}'}
                if action == 'comment':
                    return comment_case(self.config, actor, self.case.message_id, {**fields, 'comment_text': 'Still investigating.'})
                return resolve_case(self.config, actor, self.case.message_id, {**fields, 'resolution_text': 'Repair complete.'}, [])
            except ComplaintCaseConflict:
                return 'conflict'
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(save, action) for action in ('comment', 'resolve')]
            results = [future.result(timeout=30) for future in futures]
        self.assertEqual(results.count('conflict'), 1)
        control.refresh_from_db(); self.case.refresh_from_db()
        self.assertEqual(control.revision, 2)
        self.assertEqual(CaseUpdate.objects.filter(parsed_message=self.case).count(), 1)
        winner = next(result for result in results if result != 'conflict')
        self.assertEqual(self.case.complaint_status, 'Closed' if winner['status'] == 'CLOSED' else 'Open')


class ComplaintCaseGlobalRegisterTests(TestCase):
    def setUp(self):
        from core.services.access_grant_governance import governed_access_grant_mutation
        from core.tests_browser_complaints import seed_complaint_policy
        self.enterContext(governed_access_grant_mutation('Synthetic complaint fixtures'))
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        seed_complaint_policy()
        self.group_a = GroupSheetConfiguration.objects.create(
            group_id='-100global-a', display_name='Nakuru complaints', sheet_id='sheet-a',
            sheet_name='Complaints', workflow={'type': 'case'},
        )
        self.group_b = GroupSheetConfiguration.objects.create(
            group_id='-100global-b', display_name='Embu complaints', sheet_id='sheet-b',
            sheet_name='Complaints', workflow={'type': 'case'},
        )
        self.category = ComplaintCategory.objects.create(
            key='global-product', label='Product issue', default_priority='high', default_sla_hours=24,
        )
        User = get_user_model()
        self.officer = User.objects.create_user(username='global-officer', is_active=True)
        UserProfile.objects.create(user=self.officer, telegram_id='801', telegram_username='global_officer')
        AccessGrant.objects.create(
            user=self.officer, workflow='complaint_cases', role='OFFICER',
            group_configuration=self.group_a,
        )
        AccessGrant.objects.create(
            user=self.officer, workflow='complaint_cases', role='IT',
            group_configuration=self.group_a,
        )
        self.case_a = self.create_case(self.group_a, 'CMP-2026-001', 'Alice Client')
        self.case_b = self.create_case(self.group_b, 'CMP-2026-001', '=HYPERLINK("bad")')

    def create_case(self, group, case_id, customer_name):
        raw = RawMessage.objects.create(telegram_message_id=case_id, content='private raw source')
        processed = ProcessedMessage.objects.create(
            message_hash=f'{group.group_id}-{case_id}', raw_message=raw,
        )
        case = ParsedMessage.objects.create(
            processed_message=processed, message_id=case_id, group_id=group.group_id,
            timestamp=timezone.now(), sender='Field officer', raw_message='private raw source',
            customer_name=customer_name, customer_phone='+254712345678', customer_id='ID-123',
            branch_region='Nakuru' if group == self.group_a else 'Embu',
            complaint_category=self.category.label, complaint_description='Unit is not producing gas.',
            complaint_status='Open',
        )
        ComplaintCaseControl.objects.create(
            parsed_message=case,
            reference_number=f'CMP{900001 + ComplaintCaseControl.objects.count():06d}',
            category=self.category, priority='high',
            sla_target_hours=24, sla_started_at=case.timestamp,
            sla_due_at=case.timestamp - timedelta(hours=1), sync_status='pending',
        )
        return case

    def signed_init_data(self, telegram_id=801):
        pairs = {'auth_date': str(int(time.time())), 'user': json.dumps({'id': telegram_id})}
        check = '\n'.join(f'{key}={value}' for key, value in sorted(pairs.items()))
        secret = hmac.new(b'WebAppData', b'test-bot-token', hashlib.sha256).digest()
        pairs['hash'] = hmac.new(secret, check.encode('utf-8'), hashlib.sha256).hexdigest()
        return urlencode(pairs)

    def post(self, name, payload=None, args=None):
        values = {'group_id': self.group_a.group_id, **(payload or {})}
        request_id = values.setdefault('client_request_id', f'global-test-{name}')
        return self.client.post(
            reverse(name, args=args or []), data=json.dumps(values), content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data(), HTTP_X_REQUEST_ID=request_id,
            HTTP_IDEMPOTENCY_KEY=request_id,
        )

    def get(self, name, params=None, *, telegram_id=801):
        values = {'group_id': self.group_a.group_id, **(params or {})}
        return self.client.get(
            reverse(name), data=values,
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data(telegram_id),
        )

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_management_report_user_sees_every_group(self):
        overview = self.post('complaint_cases_global_overview')
        listing = self.post('complaint_cases_global_list', {'filters': {}, 'page': 1})

        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.json()['data']['metrics']['total'], 2)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual({row['group_label'] for row in listing.json()['items']}, {'Nakuru complaints', 'Embu complaints'})
        self.assertEqual({row['case_id'] for row in listing.json()['items']}, {'CMP-2026-001'})
        self.assertEqual(
            {row['reference_number'] for row in listing.json()['items']},
            {'CMP900001', 'CMP900002'},
        )

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_ordinary_officer_and_manager_are_denied_management_reports(self):
        ordinary = get_user_model().objects.create_user(username='ordinary-officer', is_active=True)
        UserProfile.objects.create(user=ordinary, telegram_id='802')
        AccessGrant.objects.create(
            user=ordinary, workflow='complaint_cases', role='OFFICER',
            group_configuration=self.group_a,
        )
        manager = get_user_model().objects.create_user(username='ordinary-manager', is_active=True)
        UserProfile.objects.create(user=manager, telegram_id='803')
        AccessGrant.objects.create(
            user=manager, workflow='complaint_cases', role='MANAGER',
            group_configuration=self.group_a,
        )

        bootstrap = self.client.post(
            reverse('complaint_cases_bootstrap'),
            data=json.dumps({'group_id': self.group_a.group_id}), content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data(802),
            HTTP_X_REQUEST_ID='ordinary-bootstrap-1',
            HTTP_IDEMPOTENCY_KEY='ordinary-bootstrap-1',
        )
        self.assertEqual(bootstrap.status_code, 200)
        self.assertNotIn('complaint.reports.view', bootstrap.json()['data']['actor']['capabilities'])
        for telegram_id in (802, 803):
            self.assertEqual(self.get('complaint_reports_data', telegram_id=telegram_id).status_code, 403)
            self.assertEqual(self.get('complaint_reports_summary', telegram_id=telegram_id).status_code, 403)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_report_data_is_allowlisted_capped_and_counts_only_successful_attachments(self):
        self.case_a.complaint_status = 'Review Needed'
        self.case_a.save(update_fields=['complaint_status'])
        update = CaseUpdate.objects.create(
            parsed_message=self.case_a, group_id=self.group_a.group_id,
            raw_update_text='attachment test', new_status='Open',
        )
        for status in ('success', 'failed', 'pending'):
            ComplaintCaseEvidence.objects.create(
                parsed_message=self.case_a, case_update=update, group_id=self.group_a.group_id,
                original_filename=f'private-{status}.jpg', mime_type='image/jpeg',
                drive_file_id=f'private-{status}', drive_url=f'https://drive.invalid/{status}',
                upload_status=status,
            )

        response = self.get('complaint_reports_data', {
            'page_size': 1000, 'search': 'CMP900001', 'sort': '-days_open',
            'branch': 'Nakuru', 'category': 'Product issue', 'status': 'open',
            'date_from': timezone.localdate().isoformat(),
            'date_to': timezone.localdate().isoformat(),
        })

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['page_size'], 100)
        self.assertEqual(payload['count'], 1)
        row = payload['results'][0]
        self.assertEqual(row['attachments'], 1)
        self.assertEqual(row['status'], 'OPEN')
        self.assertTrue(row['needs_details'])
        self.assertEqual(set(row), {
            'complaint_id', 'date_reported', 'status', 'needs_details',
            'customer_name', 'customer_id', 'phone_number', 'secondary_phone_number',
            'county', 'constituency', 'village', 'reported_by',
            'branch_region', 'complaint_category', 'complaint_description',
            'source', 'gps_link', 'attachments', 'resolution_details', 'resolution_comments',
            'date_resolved', 'days_open', 'resolution_history_count', 'resolution_hours', 'hb_response_hours',
            'record_id', 'historical', 'timing_note', 'target_basis', 'target_hours', 'target_outcome',
            'jbl_verification_comments', 'addressed_to', 'addressed_to_label', 'first_response_hours',
        })
        forbidden = {
            'raw_message', 'message_id', 'loan_status', 'loan_at_risk', 'risk_level',
            'drive_url', 'drive_file_id', 'original_filename', 'mime_type', 'content_hash',
        }
        self.assertFalse(forbidden.intersection(row))
        self.assertNotIn('Open', row.values())
        self.assertNotIn('private-success.jpg', json.dumps(row))

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_report_rejects_unknown_sort_and_summary_matches_database(self):
        rejected = self.get('complaint_reports_data', {'sort': 'raw_message'})
        summary = self.get('complaint_reports_summary')

        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(summary.status_code, 200)
        payload = summary.json()
        self.assertEqual(payload['total'], ParsedMessage.objects.filter(complaint_control__isnull=False).count())
        self.assertEqual(payload['pending'], 2)
        self.assertEqual(payload['resolved'], 0)
        self.assertEqual(payload['time_granularity'], 'month')
        self.assertEqual(len(payload['by_time']), 1)
        self.assertEqual(set(payload['filter_options']), {'branches', 'categories', 'counties'})

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_report_summary_and_table_share_filters_and_time_grouping(self):
        july = timezone.make_aware(datetime(2026, 7, 10, 9, 30))
        august = timezone.make_aware(datetime(2026, 8, 2, 9, 30))
        self.case_a.timestamp = july
        self.case_a.save(update_fields=['timestamp'])
        self.case_b.timestamp = august
        self.case_b.complaint_status = 'Closed'
        self.case_b.date_resolved = august + timedelta(days=2)
        self.case_b.save(update_fields=['timestamp', 'complaint_status', 'date_resolved'])
        filters = {
            'search': 'Alice', 'status': 'open', 'branch': 'Nakuru',
            'category': 'Product issue', 'date_from': '2026-07-01', 'date_to': '2026-07-31',
        }

        table = self.get('complaint_reports_data', filters).json()
        summary = self.get('complaint_reports_summary', {**filters, 'granularity': 'day'}).json()

        self.assertEqual(table['count'], 1)
        self.assertEqual(summary['total'], table['count'])
        self.assertEqual(summary['pending'], 1)
        self.assertEqual(summary['resolved'], 0)
        self.assertEqual(summary['by_time'], [{'label': '2026-07-10', 'count': 1}])
        self.assertEqual(summary['time_granularity'], 'day')
        self.assertEqual(
            {item['label'] for item in summary['filter_options']['branches']},
            {'Nakuru', 'Embu'},
        )
        self.assertNotIn('customer_name', summary)
        self.assertNotIn('phone_number', json.dumps(summary))

        expected = {
            'week': '2026-07-06', 'month': '2026-07', 'year': '2026',
        }
        for granularity, label in expected.items():
            grouped = self.get(
                'complaint_reports_summary', {**filters, 'granularity': granularity},
            ).json()
            self.assertEqual(grouped['by_time'], [{'label': label, 'count': 1}])

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_report_summary_rejects_invalid_or_excessive_time_grouping(self):
        invalid = self.get('complaint_reports_summary', {'granularity': 'quarter'})
        self.case_a.timestamp = timezone.make_aware(datetime(2026, 7, 10, 9, 30))
        self.case_b.timestamp = timezone.make_aware(datetime(2026, 7, 11, 9, 30))
        self.case_a.save(update_fields=['timestamp'])
        self.case_b.save(update_fields=['timestamp'])
        with patch('core.services.complaint_register.REPORT_MAX_TIME_BUCKETS', 1):
            excessive = self.get('complaint_reports_summary', {'granularity': 'day'})

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(invalid.json()['code'], 'invalid_report_query')
        self.assertEqual(excessive.status_code, 400)
        self.assertIn('too many time periods', excessive.json()['message'])

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_report_maps_every_legacy_status_without_exposing_raw_values(self):
        for stored, expected, needs_details in (
            ('', 'OPEN', False), ('Open', 'OPEN', False),
            ('In Progress', 'OPEN', False), ('Review Needed', 'OPEN', True),
            ('Reopened', 'REOPENED', False), ('Closed', 'CLOSED', False),
        ):
            self.case_a.complaint_status = stored
            self.case_a.date_resolved = timezone.now() if stored == 'Closed' else None
            self.case_a.save(update_fields=['complaint_status', 'date_resolved'])
            row = self.get('complaint_reports_data', {'search': 'CMP900001'}).json()['results'][0]
            self.assertEqual(row['status'], expected)
            self.assertEqual(row['needs_details'], needs_details)
            self.assertNotEqual(row['status'], stored or 'blank')

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_cross_group_detail_is_allowlisted_and_actions_are_target_scoped(self):
        response = self.post('complaint_cases_global_detail', args=[self.case_b.pk])

        self.assertEqual(response.status_code, 200)
        item = response.json()['case']
        self.assertEqual(item['description'], 'Unit is not producing gas.')
        self.assertNotIn('raw_message', item)
        self.assertNotIn('evidence', item)
        self.assertIn('updates', item)
        for update in item['updates']:
            self.assertNotIn('raw_message', update)
            self.assertNotIn('evidence', update)
            self.assertIn('actor_affiliation', update)
        self.assertEqual(item['actions'], {
            'close': False, 'reopen': False, 'complete_details': False, 'sync_retry': False,
        })

        AccessGrant.objects.create(
            user=self.officer, workflow='complaint_cases', role='OFFICER',
            group_configuration=self.group_b,
        )
        allowed = self.post('complaint_cases_global_detail', args=[self.case_b.pk]).json()['case']['actions']
        self.assertTrue(allowed['reopen'])
        self.assertFalse(allowed['close'])
        self.assertTrue(allowed['complete_details'])

        AccessGrant.objects.filter(
            user=self.officer, workflow='complaint_cases', group_configuration=self.group_b,
        ).update(role='MANAGER')
        manager_actions = self.post('complaint_cases_global_detail', args=[self.case_b.pk]).json()['case']['actions']
        self.assertTrue(manager_actions['complete_details'])
        self.assertTrue(manager_actions['reopen'])

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_hb_export_is_separate_group_scoped_and_reauthorized(self):
        from io import BytesIO
        from openpyxl import load_workbook
        for case in (self.case_a, self.case_b):
            control = case.complaint_control
            control.addressed_to = 'JBL'; control.save(update_fields=['addressed_to'])
        self.create_case(self.group_a, 'JBL-REPORT-ONLY', 'JBL Only Customer')
        AccessGrant.objects.filter(user=self.officer, role='IT').delete()
        response = self.post('complaint_cases_global_export', {'export_scope': 'hb_group',
            'reporting_team': 'JBL', 'client_request_id': 'hb-scoped-telegram-export'})
        self.assertEqual(response.status_code, 200, response.content)
        rows = list(load_workbook(BytesIO(response.content)).active.values)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][4], 'ALICE CLIENT')
        signed = self.post('complaint_cases_global_export', {'export_scope': 'hb_group', 'delivery': 'signed_url',
            'client_request_id': 'hb-signed-telegram-export'})
        self.assertEqual(signed.status_code, 200, signed.content)
        url = signed.json()['download_url']
        self.assertEqual(self.client.get(url).status_code, 200)
        AccessGrant.objects.filter(user=self.officer, workflow='complaint_cases').delete()
        self.assertEqual(self.client.get(url).status_code, 403)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_export_requires_all_case_confirmation_and_audits_safe_workbook(self):
        self.case_a.gps_link = 'https://maps.example/CMP900001'
        self.case_a.save(update_fields=['gps_link'])
        denied = self.post('complaint_cases_global_export', {'confirm_all': False})
        self.assertEqual(denied.status_code, 400)

        response = self.post('complaint_cases_global_export', {
            'confirm_all': True, 'client_request_id': 'global-export-confirmed-1',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-Export-Row-Count'], '2')
        from openpyxl import load_workbook
        sheet = load_workbook(BytesIO(response.content)).active
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], (
            '#', 'Complaint ID', 'Date Reported', 'Status', 'Customer Name',
            'Customer National ID', 'Primary Phone Number', 'Secondary Phone No',
            'County', 'Constituency', 'Village', 'Branch', 'Reported By',
            'Complaint Type', 'Complaint Description', 'GPS Link',
            'Resolution Details', 'Resolution Comments', 'JBL Comments', 'Date Resolved', 'Days Open', 'Resolution History', 'Addressed To',
            'Resolution Time (hours)', 'First Response Time (hours)', 'Data origin', 'Timing basis', 'SLA target basis',
            'First response date', 'Latest action date', 'Action hours', 'Verification hours',
            'Captured target hours', 'Action SLA', 'Active overdue hours', 'Returns',
            'Accepted first time', 'Repeat of',
        ))
        customer_column = rows[0].index('Customer Name')
        phone_column = rows[0].index('Primary Phone Number')
        self.assertIn("'=HYPERLINK(\"BAD\")", {row[customer_column] for row in rows[1:]})
        self.assertTrue(all(str(row[phone_column]).startswith("'") for row in rows[1:]))
        self.assertEqual({row[1] for row in rows[1:]}, {'CMP900001', 'CMP900002'})
        self.assertEqual({row[11] for row in rows[1:]}, {'NAKURU', 'EMBU'})
        self.assertEqual({row[12] for row in rows[1:]}, {'FIELD OFFICER'})
        self.assertEqual({row[13] for row in rows[1:]}, {'PRODUCT ISSUE'})
        self.assertEqual({row[14] for row in rows[1:]}, {'Unit is not producing gas.'})
        self.assertTrue(all(isinstance(row[2], date) for row in rows[1:]))
        self.assertEqual({sheet.cell(row=index, column=3).number_format for index in (2, 3)}, {'dd/mm/yyyy'})
        self.assertEqual({sheet.cell(row=index, column=20).number_format for index in (2, 3)}, {'dd/mm/yyyy'})
        linked_row = next(index for index in (2, 3) if sheet.cell(row=index, column=2).value == 'CMP900001')
        self.assertEqual(sheet.cell(row=linked_row, column=16).hyperlink.target, 'https://maps.example/CMP900001')
        self.assertEqual(sheet['D2'].fill.fgColor.rgb, '00FEF3C7')
        self.assertTrue(sheet['D2'].font.bold)
        audit = ComplianceAuditEvent.objects.get(
            workflow='complaint_cases', action='register.exported', request_id='global-export-confirmed-1',
        )
        self.assertEqual(audit.after_values['row_count'], 2)
        self.assertEqual(audit.after_values['fields'], list(rows[0]))
        self.assertNotIn('private raw source', json.dumps(audit.after_values))

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_filtered_download_reauthorizes_and_keeps_search_out_of_signed_payload(self):
        from django.core import signing
        from urllib.parse import urlsplit
        prepared = self.post('complaint_cases_global_export', {
            'confirm_results': True, 'search': 'Alice Client', 'delivery': 'signed_url',
            'client_request_id': 'filtered-report-export',
        })
        self.assertEqual(prepared.status_code, 200)
        path = urlsplit(prepared.json()['download_url']).path
        token = path.rstrip('/').split('/')[-1]
        signed = signing.loads(token, salt='complaint-register-download')
        self.assertNotIn('Alice Client', json.dumps(signed))
        downloaded = self.client.get(path)
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded['X-Export-Row-Count'], '1')
        self.assertIn('Complaint-Cases-Results-', downloaded['Content-Disposition'])
        self.officer.is_active = False
        self.officer.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(path).status_code, 403)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_invalid_chart_filters_fail_before_issuing_download(self):
        invalid = {'date_basis': 'reported', 'metric': 'resolution'}
        self.assertEqual(self.get('complaint_reports_data', invalid).status_code, 400)
        self.assertEqual(self.get('complaint_reports_summary', invalid).status_code, 400)
        self.assertEqual(self.post('complaint_cases_global_export', {
            **invalid, 'confirm_results': True, 'delivery': 'signed_url',
            'client_request_id': 'invalid-report-export',
        }).status_code, 400)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_mobile_export_uses_short_lived_reauthorized_download(self):
        prepared = self.post('complaint_cases_global_export', {
            'confirm_all': True, 'delivery': 'signed_url',
            'client_request_id': 'global-export-mobile-1',
        })

        self.assertEqual(prepared.status_code, 200)
        payload = prepared.json()
        self.assertTrue(payload['download_url'].startswith('http://testserver/api/complaints/global/export/download/'))
        self.assertTrue(payload['filename'].endswith('.xlsx'))
        downloaded = self.client.get(payload['download_url'])
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(
            downloaded['Content-Type'],
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        self.assertEqual(downloaded['Cache-Control'], 'private, no-store, max-age=0')
        self.assertEqual(downloaded['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(downloaded['Access-Control-Allow-Origin'], 'https://web.telegram.org')
        self.assertEqual(downloaded['X-Export-Row-Count'], '2')
        self.assertTrue(ComplianceAuditEvent.objects.filter(
            workflow='complaint_cases', action='register.exported',
            request_id='global-export-mobile-1',
        ).exists())

        tampered = payload['download_url'][:-2] + 'xx/'
        self.assertEqual(self.client.get(tampered).status_code, 404)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_report_advertises_and_applies_only_the_requested_filters(self):
        self.case_b.complaint_status = 'Closed'
        self.case_b.date_resolved = timezone.now()
        self.case_b.save(update_fields=['complaint_status', 'date_resolved'])
        today = timezone.localdate().isoformat()

        overview = self.post('complaint_cases_global_overview').json()['data']
        listing = self.post('complaint_cases_global_list', {
            'filters': {
                'query': 'Alice', 'status': 'pending',
                'category': 'Product issue',
                'reported_from': today, 'reported_to': today,
            },
            'page': 1,
        }).json()

        self.assertEqual(set(overview['filters']), {'categories', 'statuses'})
        self.assertEqual(listing['pagination']['total'], 1)
        self.assertEqual(listing['items'][0]['id'], str(self.case_a.pk))

        reference_search = self.post('complaint_cases_global_list', {
            'filters': {'query': 'CMP900001'}, 'page': 1,
        }).json()
        self.assertEqual(reference_search['pagination']['total'], 1)
        self.assertEqual(reference_search['items'][0]['id'], str(self.case_a.pk))

    def test_disabled_projection_keeps_backlog_visible_as_suspended(self):
        self.group_b.complaint_sheet_projection_enabled = False
        self.group_b.save(update_fields=['complaint_sheet_projection_enabled'])
        self.case_b.complaint_control.sync_status = 'failed'
        self.case_b.complaint_control.save(update_fields=['sync_status'])

        overview = register_overview()

        self.assertEqual(overview['metrics']['suspended'], 1)
        self.assertEqual(overview['metrics']['sync_attention'], 1)
        self.group_b.complaint_sheet_projection_enabled = True
        self.group_b.save(update_fields=['complaint_sheet_projection_enabled'])
        restored = register_overview()
        self.assertEqual(restored['metrics']['suspended'], 0)
        self.assertEqual(restored['metrics']['sync_attention'], 2)

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_review_needed_is_pending_with_an_explicit_detail_flag(self):
        self.case_a.complaint_status = 'Review Needed'
        self.case_a.save(update_fields=['complaint_status'])

        overview = register_overview()
        rows = self.post('complaint_cases_global_list', {
            'filters': {'status': 'pending'}, 'page': 1,
        }).json()['items']
        row = next(item for item in rows if item['id'] == str(self.case_a.pk))

        self.assertEqual(overview['metrics']['needs_details'], 1)
        self.assertEqual(row['status'], 'Pending')
        self.assertTrue(row['needs_details'])

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', SECURE_SSL_REDIRECT=False)
    def test_global_register_filters_and_paginates_fifty_rows(self):
        for index in range(49):
            self.create_case(self.group_a, f'CMP-GLOBAL-{index:03d}', f'Client {index:03d}')
        first = self.post('complaint_cases_global_list', {'filters': {}, 'page': 1})
        second = self.post('complaint_cases_global_list', {'filters': {}, 'page': 2})
        filtered = self.post('complaint_cases_global_list', {
            'filters': {'group': self.group_b.group_id, 'branch': 'Embu'}, 'page': 1,
        })

        self.assertEqual(first.json()['pagination'], {'page': 1, 'pages': 2, 'page_size': 50, 'total': 51})
        self.assertEqual(len(first.json()['items']), 50)
        self.assertEqual(len(second.json()['items']), 1)
        self.assertEqual(filtered.json()['pagination']['total'], 1)
        self.assertEqual(filtered.json()['items'][0]['id'], str(self.case_b.pk))


class ComplaintCaseOptionalSheetTests(TestCase):
    def setUp(self):
        from core.services.access_grant_governance import governed_access_grant_mutation
        from core.tests_browser_complaints import seed_complaint_policy
        self.enterContext(governed_access_grant_mutation('Synthetic complaint fixtures'))
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        seed_complaint_policy()
        self.location_fields = complaint_location_fixture()
        self.group = GroupSheetConfiguration.objects.create(
            group_id='-100django-only', display_name='Django only complaints',
            sheet_id='', sheet_name='Complaints', workflow={'type': 'case'},
            complaint_sheet_projection_enabled=False,
        )
        self.config = GroupConfig(
            group_id=self.group.group_id, sheet_id='', sheet_name='Complaints',
            workflow={'type': 'case'}, complaint_sheet_projection_enabled=False,
        )
        self.category = ComplaintCategory.objects.create(
            key='django-only-product', label='Product issue', default_priority='normal', default_sla_hours=72,
        )
        User = get_user_model()
        self.officer = User.objects.create_user(username='django-only-officer', is_active=True)
        self.manager = User.objects.create_user(username='django-only-manager', is_active=True)
        self.hb_staff = User.objects.create_user(username='django-only-hb', is_active=True)
        UserProfile.objects.create(user=self.officer, telegram_id='901')
        UserProfile.objects.create(user=self.manager, telegram_id='902')
        UserProfile.objects.create(user=self.hb_staff, telegram_id='903')
        AccessGrant.objects.create(user=self.officer, workflow='complaint_cases', role='OFFICER', group_configuration=self.group)
        AccessGrant.objects.create(user=self.manager, workflow='complaint_cases', role='MANAGER', group_configuration=self.group)
        AccessGrant.objects.create(user=self.hb_staff, workflow='complaint_cases', role='HB_STAFF', group_configuration=self.group)

    @patch('core.services.complaint_cases.get_sheets_service')
    @patch('core.services.complaint_cases.append_parsed_message_to_sheet')
    def test_disabled_projection_never_calls_sheets_for_create_or_resolution(self, append_to_sheet, get_service):
        officer = staff_actor_for_user(self.config, self.officer)
        result = create_complaint_case(
            self.config, officer, {
                'client_request_id': 'django-only-create-1', 'client_name': 'Local Client',
                'customer_phone': '0712345678', 'customer_id': '000001', 'branch_region': 'Nakuru',
                'complaint_category': 'Product issue', 'complaint_description': 'Saved in Django only.',
                **self.location_fields,
            }, [],
        )
        case = ParsedMessage.objects.get(pk=result['case']['id'])
        resolver = staff_actor_for_user(self.config, self.hb_staff)
        resolved = resolve_case(
            self.config, resolver, case.message_id, {
                'client_request_id': 'django-only-resolve-1', 'expected_revision': 1,
                'resolution_text': 'Resolved without a spreadsheet.',
            }, [],
        )

        self.assertFalse(result['sheet_projection_enabled'])
        self.assertEqual(resolved['sync_status'], 'not_required')
        self.assertEqual(case.case_updates.order_by('-created_at').first().sync_status, 'not_required')
        append_to_sheet.assert_not_called()
        get_service.assert_not_called()

    def test_disabled_projection_allows_an_enabled_group_without_sheet_id(self):
        self.group.full_clean()
        from core.services.group_config import GroupRegistry
        registry = GroupRegistry.get_instance()
        registry.reload()
        self.assertEqual(registry.get_group(self.group.group_id).group_id, self.group.group_id)

        invalid = GroupSheetConfiguration(
            group_id='-100missing-required-sheet', workflow={'type': 'case'},
            complaint_sheet_projection_enabled=True,
        )
        with self.assertRaises(ValidationError):
            invalid.full_clean()

    @patch('core.services.complaint_cases.append_parsed_message_to_sheet')
    def test_cached_create_retry_does_not_erase_a_suspended_failure(self, append_to_sheet):
        officer = staff_actor_for_user(self.config, self.officer)
        payload = {
            'client_request_id': 'django-only-retry-1', 'client_name': 'Retry Client',
            'customer_phone': '0712345678', 'customer_id': '000002', 'branch_region': 'Nakuru',
            'complaint_category': 'Product issue', 'complaint_description': 'Retain old sync evidence.',
            **self.location_fields,
        }
        first = create_complaint_case(self.config, officer, payload, [])
        control = ComplaintCaseControl.objects.get(parsed_message_id=first['case']['id'])
        control.sync_status = 'failed'
        control.sync_error = 'Pre-cutover publication failed.'
        control.save(update_fields=['sync_status', 'sync_error'])

        retried = create_complaint_case(self.config, officer, payload, [])

        control.refresh_from_db()
        self.assertFalse(retried['created'])
        self.assertEqual(control.sync_status, 'failed')
        self.assertEqual(control.sync_error, 'Pre-cutover publication failed.')
        append_to_sheet.assert_not_called()


class ComplaintCaseMiniAppAssetTests(SimpleTestCase):
    def test_complaint_workspace_has_supported_actions(self):
        root = Path(__file__).resolve().parent
        template = (root / 'templates' / 'complaint_cases' / 'app.html').read_text(encoding='utf-8')
        icons = (root / 'templates' / 'complaint_cases' / 'lucide_icons.html').read_text(encoding='utf-8')
        script = (root / 'static' / 'miniapp' / 'complaint_cases.js').read_text(encoding='utf-8')
        styles = (root / 'static' / 'miniapp' / 'complaint_cases.css').read_text(encoding='utf-8')
        package_lock = (root.parent / 'package-lock.json').read_text(encoding='utf-8')
        ag_grid_license = (
            root / 'static' / 'miniapp' / 'vendor-ag-grid-community-36.1.0.LICENSE.txt'
        ).read_text(encoding='utf-8')

        for expected in ('class="app-top"', 'class="status-tabs"', 'id="createCaseForm"', 'name="client_name"', 'name="customer_phone"', 'name="customer_id"', 'name="branch_region"', 'name="complaint_category"', 'name="complaint_description"', 'id="createEvidenceInput"', 'data-status="pending"', 'data-status="resolved"', 'data-status="all"', 'id="completeDetailsForm"', 'id="resolveForm"', 'id="reopenForm"', 'id="conflictPanel"', 'id="queuePagination"'):
            self.assertIn(expected, template)
        for expected in ('id="globalView"', 'id="globalFilters"', 'id="complaintReportGrid"'):
            self.assertIn(expected, template)
        self.assertIn('MiniAppReportControls.chooseExcelExport', script)
        for expected in ('name="search"', 'name="status"', 'name="branch"', 'name="category"', 'name="date_mode"', 'name="report_month"', 'name="date_from"', 'name="date_to"'):
            self.assertIn(expected, template)
        for removed in ('name="group"', 'name="priority"', 'name="sla"', 'name="sync"', 'name="sort"'):
            self.assertNotIn(removed, template)
        self.assertNotIn('<table class="register-table">', template)
        self.assertIn('vendor-ag-grid-community-36.1.0.min.js', template)
        self.assertIn('miniapp/ag_grid_zoom.js', template)
        self.assertIn("miniapp/ag_grid_zoom.js' %}?v=3", template)
        self.assertIn('data-required-capability="complaint.reports.view" hidden', template)
        self.assertIn("document.querySelectorAll('[data-required-capability]')", script)
        self.assertIn('cellPadding: 4', script)
        self.assertIn('.report-grid{--ag-cell-horizontal-padding:4px}', styles)
        self.assertIn('id="complaintGridZoom"', template)
        self.assertIn('id="complaintGridZoomOut"', template)
        self.assertIn('id="complaintGridZoomReset"', template)
        self.assertIn('id="complaintGridZoomIn"', template)
        self.assertIn("storageKey: 'complaint-report-grid-zoom'", script)
        self.assertIn('vendor-chartjs-4.5.1.umd.min.js', template)
        self.assertIn('MIT License', ag_grid_license)
        self.assertIn('"ag-grid-community"', package_lock)
        self.assertNotIn('"ag-grid-enterprise"', package_lock)
        self.assertNotIn('"@ag-grid-enterprise/', package_lock)
        self.assertIn('type="date"', template)
        self.assertIn('type="month"', template)
        self.assertIn('Reported vs closed', template)
        self.assertIn('name="report_quarter"', template)
        self.assertIn('name="report_year"', template)
        self.assertIn('data-category-chart="bar"', template)
        self.assertIn('data-category-chart="pie"', template)
        self.assertIn('id="reportGranularity"', template)
        self.assertIn('inputmode="numeric" pattern="[0-9]{1,9}"', template)
        self.assertIn('name="customer_phone" type="tel" maxlength="20" inputmode="tel" autocomplete="tel" placeholder="e.g. 0712 345 678" required', template)
        self.assertIn('name="customer_id" type="text" maxlength="9" inputmode="numeric" pattern="[0-9]{1,9}" autocomplete="off" placeholder="1 to 9 digits" required', template)
        self.assertIn('Primary Mobile Number is required.', script)
        self.assertIn("data.set('category_inference_token', state.categoryInferenceToken)", script)
        self.assertIn('if (description.length < 20)', script)
        self.assertIn('setTimeout(() => requestCategorySuggestion(description), 1500)', script)
        self.assertRegex(template, r"miniapp/complaint_cases.js' %}\?v=\d+")
        for field_name in (
            'complaint_description', 'complaint_resolution_note', 'complaint_reopen_reason',
        ):
            self.assertIn(f'data-voice-field="{field_name}"', template)
            self.assertIn(field_name, script)
        self.assertIn('window.MediaRecorder', script)
        self.assertIn("data.set('voice_transcription_id'", script)
        self.assertIn('.voice-review{display:grid', styles)
        self.assertIn('id="mediaViewerOverlay"', template)
        self.assertIn('class="filter-search-control"', template)
        self.assertIn('id="downloadResult"', template)
        self.assertIn('id="openExportBtn"', template)
        self.assertIn('id="downloadAgainBtn"', template)
        self.assertIn('secure_media_viewer.js', template)
        self.assertIn('complaint_cases/lucide_icons.html', template)
        self.assertIn('href="#lucide-refresh-cw"', template)
        self.assertIn('function iconNode(name, className)', script)
        for icon in ('refresh-cw', 'clipboard-list', 'layout-dashboard', 'camera', 'eye', 'trash-2'):
            self.assertIn(f'id="lucide-{icon}"', icons)
        self.assertNotIn('unpkg.com/lucide', template)
        self.assertIn("scope === 'filtered' ? currentTableFilters() : null", script)
        self.assertIn('id="exportResultsBtn"', template)
        self.assertIn('Check Downloads for ${state.exportFilename}', script)
        self.assertIn("delivery: 'signed_url'", script)
        self.assertIn("telegram.downloadFile({ url: state.exportDownloadUrl, file_name: state.exportFilename }", script)
        self.assertIn("telegram.openLink(state.exportDownloadUrl)", script)
        self.assertIn('function formatReportUppercase(value)', script)
        self.assertIn("link.href = params.value; link.target = '_blank'; link.rel = 'noopener noreferrer'", script)
        for field in (
            'complaint_id', 'customer_name', 'county', 'constituency', 'village',
            'branch_region', 'reported_by', 'complaint_category',
        ):
            self.assertIn(
                f"field: '{field}'", script,
            )
        self.assertNotIn("field: 'complaint_description', width: 280, sortable: false, valueFormatter", script)
        self.assertNotIn("field: 'resolution_details', width: 260, sortable: false, valueFormatter", script)
        self.assertIn('unSortIcon: true', script)
        self.assertIn('.report-status{font-size:inherit;font-weight:850;white-space:nowrap}', styles)
        self.assertIn('.report-status{display:inline-flex', styles)
        self.assertIn('utils.bindMiniAppTheme?.(telegram, refreshComplaintTheme)', script)
        self.assertIn(':root[data-miniapp-color-scheme="dark"]', styles)
        self.assertIn('grid-template-columns:minmax(0,1fr) auto minmax(0,1fr)', styles)
        for wording in (
            '<h1>Complaints</h1>', '<span>Complaints</span>', '<span>Data Overview</span>',
            'New Complaint',
            'Complaint Type', 'Use Current Location',
            'Attachments (Optional)', 'Take Photos', 'Upload Files',
            'Not saved', 'Submit Complaint',
        ):
            self.assertIn(wording, template)
        for jargon in ('Officer Intake', 'Shared queue', 'Choose the primary complaint.', 'Branch not set'):
            self.assertNotIn(jargon, template)
        self.assertIn("'Branch not provided'", script)
        service = (root / 'services' / 'complaint_cases.py').read_text(encoding='utf-8')
        self.assertIn("f'Open for {age_days} day'", service)
        self.assertIn("f'Closed after {age_days} day'", service)
        self.assertIn("case-age ${resolved ? 'resolved'", script)
        self.assertIn('.case-age.resolved{color:var(--success)}', styles)
        for wording in (
            'Complaints Overview', 'Download Excel',
            'Any Status', 'Any Category', 'Dates', 'From', 'To',
            'Show Results', 'Reset', 'Needs Details',
            'Reason for Reopening', 'Attachments', 'Complaint History',
            'Has the issue been fixed and has the customer confirmed they’re satisfied?',
        ):
            self.assertIn(wording, template)
        self.assertNotIn('What was done, when, and did the customer confirm?', template)
        self.assertIn("'Closed by'", script)
        self.assertIn("'Verified and closed by'", script)
        self.assertIn('Mark Actioned', script)
        self.assertIn("'Reopened by'", script)
        self.assertIn("'Complaint recorded by'", script)
        self.assertIn('normalizeCustomerNameInput(formNode.elements.client_name)', script)
        self.assertIn('autocapitalize="words"', template)
        self.assertIn('Sheet Sync:', script)
        self.assertNotIn('Retry Sheet Sync', template)
        self.assertNotIn('retrySyncBtn', script)
        self.assertIn('id="appHeader"', template)
        self.assertIn('function bindCollapsingHeader()', script)
        self.assertIn("header.classList.add('header-hidden')", script)
        self.assertIn('item.reference_number || item.case_id', script)
        self.assertIn('Search complaints, names, IDs or phones', template)
        self.assertIn('family=Plus+Jakarta+Sans', template)
        self.assertIn("can('complaint.reports.view')", script)
        self.assertIn("getJson('reports/data/'", script)
        self.assertIn("getJson('reports/summary/'", script)
        self.assertIn("[data.actor.name, ...actorRoles].join(' · ')", script)
        self.assertNotIn('Choose the option that best matches the main issue.', template)
        self.assertIn('function monthBoundaries(value)', script)
        self.assertIn('filter_options?.branches', script)
        self.assertIn('overflow-x:hidden', styles)
        self.assertIn('AG Grid owns horizontal scrolling', styles)
        self.assertNotIn('ag-grid-enterprise', template.casefold())
        self.assertIn("'the case is now fully resolved': 'Complaint marked as resolved'", script)
        self.assertIn("'the customer is still complaining': 'Customer reported the issue again'", script)
        self.assertIn("miniapp/utils.js", template)
        self.assertIn("data.set('expected_revision'", script)
        self.assertIn("submitTransition(event, 'resolve')", script)
        self.assertIn("submitTransition(event, 'reopen')", script)
        self.assertIn('function submitCompleteDetails(event)', script)
        self.assertIn('function validateCreateFields(formNode)', script)
        self.assertIn('function normalizedKenyanPhone(value)', script)
        self.assertIn("replace(/[^a-z0-9]+/g, '-')", script)
        self.assertIn('formNode.checkValidity()', script)
        self.assertIn('Primary and secondary phone numbers must be different.', script)
        self.assertIn("getUserMedia({ video: { facingMode: { ideal: 'environment' } }", script)
        self.assertIn("telegram?.onEvent?.('deactivated'", script)
        self.assertIn("document.addEventListener('visibilitychange'", script)
        self.assertIn('state.evidenceLimits.max_total_upload_mb', script)
        self.assertIn('openSelectedEvidence', script)
        self.assertIn('openPersistedEvidence', script)
        self.assertIn('id="mediaViewerPrevious"', template)
        self.assertIn('id="mediaViewerNext"', template)
        self.assertIn('id="mediaViewerDelete"', template)
        self.assertIn('id="mediaViewerRetake"', template)
        self.assertIn("setLocationCaptureState('success', 'Location Captured'", script)
        self.assertIn('`GPS: ${state.latitude}, ${state.longitude}`', script)
        self.assertIn('.location-coordinate', styles)
        self.assertIn('--secondary-text:', styles)
        self.assertIn('#mediaViewerClose{width:40px;min-width:40px;flex:0 0 40px', styles)
        self.assertIn('<span>Take Photo</span>', template)
        self.assertNotIn('>Use Photo</button>', template)
        self.assertIn('function navigateMediaViewer(offset)', script)
        self.assertIn('function deleteSelectedMediaFromViewer()', script)
        self.assertIn('function retakeSelectedMediaFromViewer()', script)
        self.assertIn("else openPersistedEvidence(target, null)", script)
        self.assertNotIn('telegram.openLink(response.url)', script)
        self.assertNotIn('.docx', template)
        self.assertIn("json('categories/suggest/'", script)
        self.assertIn('function showConflict(error)', script)
        self.assertIn("telegram?.BackButton?.onClick", script)
        for retired in ('priorityFilter', 'assignmentFilter', 'slaFilter', 'claimBtn', 'In Progress'):
            self.assertNotIn(retired, template)


class ComplaintCategoryCatalogueTests(TestCase):
    def test_migration_seeds_the_exact_active_category_catalogue(self):
        from importlib import import_module
        from django.apps import apps
        # Transaction tests flush data migrations; exercise the actual seeds on every run.
        import_module('core.migrations.0154_complaint_category_catalogue').seed_complaint_categories(apps, None)
        import_module('core.migrations.0163_it_override_tat_roles_complaint_categories').apply_policy_and_catalogue(apps, None)
        import_module('core.migrations.0182_contextual_complaint_category_descriptions').update_descriptions(apps, None)
        active = dict(ComplaintCategory.objects.filter(active=True).values_list('label', 'description'))

        self.assertEqual(active, {
            'Installation': 'Problems or enquiries about installing a system, including scheduling, delays, readiness, incomplete work, or installation requirements.',
            'Commissioning': 'Problems or enquiries about getting an installed system ready for use, including scheduling, delays, readiness, incomplete work, or follow-up.',
            'System Performance': 'The system is producing little or no gas, not inflating, giving short cooking time, not supplying gas properly, or stopping unexpectedly.',
            'Leakage': 'Gas is escaping or there is a gas smell from the stove, kitchen, pipes, joints, connections, digester, bag, burner, or cap.',
            'Pipe/Connection Fault': 'A pipe, joint, inlet, outlet, support, or connection is broken, cracked, loose, disconnected, blocked, burnt, sagging, or incorrectly positioned.',
            'Burner/Knob Fault': 'A burner or stove is not working, not lighting, going off, has a weak flame, or a knob is broken, stuck, or difficult to use.',
            'System Damage': 'The system or its components are physically damaged, for example by tearing, punctures, cracks, holes, fire, weather, animals, falling objects, or other damage.',
            'Blockage': 'There is a blockage or feeding problem, including blocked inlets/outlets, backflow, scum, contaminated material, or difficulty feeding the system.',
            'Accessories': 'A customer needs, has not received, or has a damaged or unsuitable accessory or spare part, such as a filter, volcano, cover, stand, grill, burner, knob, or post.',
            'Relocation Request': 'A customer wants to move or modify the system, stove, burner, or pipes, including changing the cooking point, pipe direction, or installation position.',
            'Technical Support': 'Help is needed to diagnose, troubleshoot, operate, feed, or maintain the system, including technical visits, training, reinoculation, or follow-up.',
            'Appraisal': 'Questions or problems related to system appraisal, including readiness, scheduling, delays, assessment results, or follow-up.',
            'Payments & Accounts': 'Questions about balances, repayments, payment status, confirmations, paybill, receipts, statements, or payments for repairs, replacements, accessories, or relocation.',
            'Other Complaint': 'A complaint or enquiry that does not clearly fit any of the other complaint types.',
        })
        self.assertEqual(ComplaintCategory.objects.get(key='other-complaint').default_sla_hours, 72)
        self.assertEqual(
            ComplaintCategoryAlias.objects.get(normalized_alias='installation delay').category.key,
            'installation-delay',
        )


class ComplaintCaseAdminTests(TestCase):
    def test_group_admin_has_no_legacy_staff_inlines(self):
        complaint_group = GroupSheetConfiguration.objects.create(
            group_id='-100complaints', workflow={'type': 'case'}
        )
        tat_group = GroupSheetConfiguration.objects.create(
            group_id='-100tat', workflow={'type': 'tat_tracker'}
        )
        model_admin = admin.site._registry[GroupSheetConfiguration]
        request = RequestFactory().get('/admin/core/groupsheetconfiguration/')

        self.assertEqual(model_admin.get_inlines(request, complaint_group), [])
        self.assertEqual(model_admin.get_inlines(request, tat_group), [])


class TelegramInitDataTests(TestCase):
    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token')
    def test_valid_signed_init_data_is_accepted(self):
        pairs = {'auth_date': str(int(time.time())), 'user': json.dumps({'id': 1})}
        check = '\n'.join(f'{key}={value}' for key, value in sorted(pairs.items()))
        secret = hmac.new(b'WebAppData', b'test-bot-token', hashlib.sha256).digest()
        pairs['hash'] = hmac.new(secret, check.encode('utf-8'), hashlib.sha256).hexdigest()
        valid, error, payload = validate_telegram_init_data(urlencode(pairs))
        self.assertTrue(valid, error)
        self.assertEqual(payload['user'], json.dumps({'id': 1}))

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token')
    def test_bad_or_expired_init_data_is_rejected(self):
        valid, _, _ = validate_telegram_init_data('auth_date=1&hash=bad')
        self.assertFalse(valid)
