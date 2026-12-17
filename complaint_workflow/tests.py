from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings

from core import tests_complaint_cases, tests_complaint_routing as fixtures
from core.services import complaint_cases as cases
from . import services, reminders
from .models import CaseWorkflow, Reminder


class VerificationTests(TestCase):
    signed_init_data = tests_complaint_cases.ComplaintCaseServiceTests.signed_init_data
    actor = fixtures.ComplaintRoutingTests.actor
    create_case = fixtures.ComplaintRoutingTests.create_case
    fields = fixtures.ComplaintRoutingTests.fields

    def setUp(self):
        fixtures.ComplaintRoutingTests.setUp(self)
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        self.item = self.create('100', 'native-first')

    def create(self, user, key, **extra):
        return cases.create_complaint_case(self.config, self.actor(user), {**self.fields(key), **extra}, [])['case']

    def transition(self, item, user, status, note=''):
        return cases.update_case(self.config, self.actor(user), item['case_id'], {
            'expected_revision': item['revision'], 'client_request_id': f"step-{item['revision']}-{status}",
            'resolution_text': note, 'status': status}, [],
            required_capability='complaint.case.close' if status == 'Actioned' else services.VERIFY)

    def test_only_receiving_team_comment_acknowledges(self):
        item = self.item
        for kind, user in [('jbl', '100'), ('hb', '300')]:
            item = cases.comment_case(self.config, self.actor(user), item['case_id'], {
                'client_request_id': 'note-' + kind, 'expected_revision': item['revision'],
                'comment_text': 'Checking'}, kind=kind)
            self.assertEqual(item['status'], 'OPEN' if kind == 'jbl' else 'ACKNOWLEDGED')
        page = cases.list_cases_page(self.config, self.actor('100'), query=item['reference_number'], page=1)
        self.assertEqual(page['counts'], {'pending': 1, 'resolved': 0, 'total': 1})
        self.assertEqual(page['items'][0]['comment_count'], 2)

    def test_verified_fix_and_repeat(self):
        item = self.item
        self.assertEqual(item['assigned_to_id'], str(self.officer.pk))
        fields = {'expected_revision': item['revision'], 'acknowledge': '1', 'client_request_id': 'comment-first', 'comment_text': 'Checking'}
        ack = cases.comment_case(self.config, self.actor('300'), item['case_id'], fields)
        self.assertEqual(ack['status'], 'ACKNOWLEDGED')
        fix = cases.resolve_case(self.config, self.actor('300'), item['case_id'], {
            'client_request_id': 'fix-first', 'expected_revision': ack['revision'], 'resolution_text': 'Repair'}, [])
        self.assertEqual(fix['status'], 'ACTIONED')
        self.assertFalse(fix['actions']['verify'])
        self.assertFalse(any(row['id'].startswith('legacy-resolution:') for row in fix['updates']))
        for user in ['300', '400']:
            with self.assertRaises(cases.ComplaintCaseError):
                self.transition(fix, user, 'Closed')
        with self.assertRaises(cases.ComplaintCaseError):
            self.transition(fix, '100', 'Open')
        returned = self.transition(fix, '100', 'Open', 'Still broken')
        self.assertEqual(returned['return_note'], 'Still broken')
        fixed = self.transition(returned, '300', 'Actioned', 'Replaced')
        closed = self.transition(fixed, '200', 'Closed')
        self.assertEqual(closed['status'], 'CLOSED')
        self.assertEqual(self.transition(fixed, '200', 'Closed')['revision'], closed['revision'])
        self.assertFalse(closed['actions']['reopen'])
        repeat = self.create('100', 'repeat-case', repeat_of=item['case_id'])
        self.assertNotEqual(repeat['case_id'], item['case_id'])
        self.assertEqual(repeat['related_cases'][0]['relation'], 'Repeat of')
        with self.assertRaises(cases.ComplaintCaseError):
            self.create('100', 'wrong-case', repeat_of=item['case_id'], customer_id='88888888')

    def test_all_roles_can_verify_only_after_action(self):
        from core.models import AccessGrant
        for role in ('OFFICER', 'HB_STAFF', 'IT'):
            AccessGrant.objects.create(user=self.manager, workflow='complaint_cases',
                                       group_configuration=self.group, role=role)
        with self.assertRaises(cases.ComplaintCaseError):
            self.transition(self.item, '200', 'Closed')
        fixed = self.transition(self.item, '300', 'Actioned', 'Fixed')
        for superuser in (False, True):
            self.manager.is_superuser = superuser
            self.manager.save(update_fields=['is_superuser'])
            item = cases.case_detail(self.config, fixed['case_id'], self.actor('200'))
            self.assertTrue(item['actions']['verify'])
        self.assertEqual(self.transition(fixed, '200', 'Closed')['status'], 'CLOSED')

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', TELEGRAM_BOT_USERNAME='test',
                       COMPLAINT_CASES_MINI_APP_SHORT_NAME='complaints', MINIAPP_ALLOW_INSECURE_DEV_AUTH=False)
    @patch('complaint_workflow.reminders.send', return_value='123')
    def test_manual_group_reminders(self, send):
        from django.urls import reverse
        from django.utils import timezone
        control = CaseWorkflow.objects.get().control
        control.sla_started_at = timezone.now() - timedelta(days=6)
        control.sla_due_at = control.sla_started_at + timedelta(days=5)
        control.save()
        services.save_team(self.config, self.actor('400'), {'branch': 'Nakuru',
            'officers': [self.officer.pk], 'manager': self.manager.pk, 'revision': 0})
        def post(actor, send_now):
            return self.client.post(reverse('complaint_workflow_reminders'),
                {'group_id': self.group.group_id, 'client_request_id': f'manual-{actor}-{send_now}', 'send': send_now},
                content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data(actor))
        self.assertGreaterEqual(post('100', True).status_code, 400)
        self.assertEqual(reminders.dispatch(manual_group='another-group'), {})
        self.assertEqual(post('400', False).json()['counts'], {'ready': 1})
        send.assert_not_called()
        self.assertEqual(post('400', True).json()['counts']['sent'], 1)
        post('400', True)
        reminders.dispatch()
        send.assert_called_once()

    def test_target_is_prospective_and_hb_never_escalates(self):
        from django.utils import timezone
        from core.services.complaint_timing import hydrate_timing
        data = {'resolution_days': 2, 'previous_days': 5, 'client_request_id': 'target-test'}
        with self.assertRaises(cases.ComplaintCaseError):
            services.set_target(self.config, self.actor('200'), data)
        services.set_target(self.config, self.actor('400'), data)
        services.set_target(self.config, self.actor('400'), data)
        hb = self.create('300', 'target-hb')
        self.assertFalse(hb['assigned_to_id'])
        new = self.create('100', 'target-jbl')
        for item, hours in [(self.item, 120), (new, 48), (hb, 48)]:
            case = cases.ParsedMessage.objects.get(message_id=item['case_id'])
            self.assertEqual(hydrate_timing([case])[0].complaint_timing['target_hours'], hours)
        for manual in (True, False):
            due = reminders.due(timezone.now()+timedelta(days=3), manual=manual)
            self.assertEqual(list(due.values_list('control__parsed_message__message_id', flat=True)), [new['case_id']])
        page = cases.list_cases_page(self.config, self.actor('100'), reporting_team='HB', page=1)
        self.assertEqual([row['case_id'] for row in page['items']], [hb['case_id']])

    def test_hb_verifies_jbl_fix(self):
        item = self.create('300', 'hb-native-case')
        fixed = self.transition(item, '100', 'Actioned', 'Repaired')
        self.assertEqual(fixed['sync_status'], 'not_required')
        with self.assertRaises(cases.ComplaintCaseError):
            self.transition(fixed, '200', 'Closed')
        self.assertEqual(self.transition(fixed, '300', 'Closed')['status'], 'CLOSED')

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='complaints')
    @patch('complaint_workflow.reminders.send', return_value='123')
    def test_deadline_and_delivery(self, send):
        control = CaseWorkflow.objects.get().control
        self.assertEqual(control.sla_due_at - control.sla_started_at, timedelta(hours=120))
        due = control.sla_due_at
        self.assertFalse(reminders.due(due - timedelta(seconds=1)).exists())
        self.assertEqual(reminders.dispatch(now=due, preview=True), {'missing_routing': 1})
        team = {'branch': 'Nakuru', 'officers': [self.officer.pk], 'manager': self.manager.pk, 'revision': 0}
        with self.assertRaises(cases.ComplaintCaseError):
            services.save_team(self.config, self.actor('200'), team)
        services.save_team(self.config, self.actor('400'), team)
        self.assertTrue(services.directory(self.config, self.actor('400'))['edit'])
        self.assertEqual(reminders.dispatch(now=due)['sent'], 1)
        reminders.dispatch(now=due)
        send.assert_called_once()
        self.assertIn('tg://user?id=200', send.call_args.args[1])
        self.assertEqual(Reminder.objects.count(), 1)
        later = due.astimezone(reminders.ZoneInfo('Africa/Nairobi')) + timedelta(days=1)
        self.assertFalse(reminders.due(later.replace(hour=8)).exists())
        self.assertTrue(reminders.due(later.replace(hour=9)).exists())

    @override_settings(TELEGRAM_BOT_TOKEN='test-bot-token', MINIAPP_ALLOW_INSECURE_DEV_AUTH=False)
    def test_api_assignment_verify_and_replay(self):
        from django.urls import reverse

        def post(action, actor, revision):
            return self.client.post(reverse('complaint_workflow_' + action, args=[self.item['case_id']]),
                {'client_request_id': 'workflow-' + action + actor, 'group_id': self.group.group_id,
                 'expected_revision': revision, 'assigned_to_id': str(self.officer.pk)},
                content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data(actor))

        self.assertGreaterEqual(post('assign', '100', self.item['revision']).status_code, 400)
        response = post('assign', '200', self.item['revision'])
        self.assertEqual(response.status_code, 200, response.content)
        fixed = self.transition(response.json()['case'], '300', 'Actioned', 'Fixed')
        self.assertGreaterEqual(post('verify', '300', fixed['revision']).status_code, 400)
        for _ in range(2):
            response = post('verify', '100', fixed['revision'])
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()['case']['status'], 'CLOSED')

    @patch('complaint_publications.worker.publish')
    def test_pump_scoped_and_throttled(self, publish):
        from django.core.cache import cache
        from complaint_publications.worker import pump
        from complaint_publications.services import queue_sheet
        cache.delete(f'complaints:pump:{self.group.group_id}')
        self.group.complaint_sheet_projection_enabled = True
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        job = queue_sheet(self.config, CaseWorkflow.objects.get().control.parsed_message)
        self.assertEqual(pump(self.config), 1)
        self.assertEqual(pump(self.config), 0)
        publish.assert_called_once_with(job, seconds=10, batch=[])

    def test_migration_preserves_feedback_and_queues_current_snapshot_once(self):
        from django.apps import apps
        from importlib import import_module
        from core.models import IntegrationOperation
        flow = CaseWorkflow.objects.get()
        control = flow.control
        flow.delete()
        control.parsed_message.case_updates.create(group_id=self.group.group_id,
            source='mini_app_comment', resolution_text='Investigating', old_status='Open', new_status='Open')
        self.group.complaint_sheet_projection_enabled = True
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        migration = import_module('complaint_workflow.migrations.0002_verified_closure')
        migration.adopt(apps, None)
        migration.adopt(apps, None)
        control.refresh_from_db()
        self.assertEqual(control.parsed_message.complaint_status, 'Acknowledged')
        self.assertEqual(IntegrationOperation.objects.filter(source_id=str(control.pk)).count(), 1)
