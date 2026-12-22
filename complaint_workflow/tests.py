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

    def test_manager_can_assign_at_creation_without_case_management(self):
        from core.models import AccessGrant, WorkflowRoleCapability
        AccessGrant.objects.create(user=self.manager, workflow='complaint_cases', role='OFFICER',
                                   group_configuration=self.group)
        WorkflowRoleCapability.objects.filter(workflow='complaint_cases', role='MANAGER',
            capability_key='complaint.case.manage').update(enabled=False, effect='deny')
        routing = services.directory(self.config, self.actor('200'))
        self.assertFalse(routing['manage'])
        self.assertFalse(routing['managers'])
        self.assertIn(str(self.officer.pk), [row['id'] for row in routing['officers']])
        self.assertFalse(services.directory(self.config, self.actor('100'))['officers'])
        item = self.create('200', 'manager-intake', assigned_to_id=str(self.officer.pk))
        self.assertEqual(item['assigned_to_id'], str(self.officer.pk))
        with self.assertRaisesMessage(cases.ComplaintCaseError, 'Select a responsible JBL officer'):
            self.create('200', 'invalid-owner', assigned_to_id=str(self.hb_staff.pk))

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
        self.assertTrue(fixed['actioned_at'])
        self.assertEqual(cases.list_cases(self.config, self.actor('200'), status='closed')[0]['actioned_at'],
                         fixed['actioned_at'])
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
        def post(actor, send_now, click=0):
            return self.client.post(reverse('complaint_workflow_reminders'),
                {'group_id': self.group.group_id, 'client_request_id': f'manual-{actor}-{send_now}-{click}', 'send': send_now},
                content_type='application/json', HTTP_X_TELEGRAM_INIT_DATA=self.signed_init_data(actor))
        self.assertGreaterEqual(post('100', True).status_code, 400)
        self.assertEqual(reminders.dispatch(manual_group='another-group'), {})
        preview = post('400', False).json()
        self.assertEqual(preview['counts'], {'missing_routing': 1})
        self.assertEqual(preview['missing_routes'], [{
            'reference': control.reference_number, 'branch': 'Nakuru',
            'case_id': self.item['case_id'], 'reason': 'Set up the branch team'}])
        self.assertFalse(Reminder.objects.exists())
        services.save_team(self.config, self.actor('400'), {'branch': 'Nakuru',
            'officers': [self.officer.pk], 'manager': self.manager.pk, 'revision': 0})
        ready = post('400', False).json()
        self.assertEqual(ready['counts'], {'ready': 1})
        self.assertEqual(ready['missing_routes'], [])
        send.assert_not_called()
        self.assertEqual(post('400', True).json()['counts']['sent'], 1)
        post('400', True)
        reminders.dispatch()
        send.assert_called_once()
        for click in (1, 2):
            self.assertEqual(post('400', False).json()['counts'], {'ready': 1, 'resends': 1})
            self.assertEqual(post('400', True, click).json()['counts']['sent'], 1)
            post('400', True, click)
            post('400', True)
            reminders.dispatch()
            self.assertEqual(send.call_count, 1 + click)
        self.assertEqual(Reminder.objects.filter(state='sent').count(), 3)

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

    def test_missing_routes_list_each_case_in_cron_preview(self):
        from django.core.management import call_command
        from django.utils import timezone
        from io import StringIO
        self.create('100', 'second-missing')
        self.create('300', 'exclude-hb')
        cases.ComplaintCaseControl.objects.update(assigned_to=None, sla_due_at=timezone.now()-timedelta(days=1))
        out = StringIO()
        call_command('drain_complaint_publications', '--reminders', stdout=out)
        lines = [line for line in out.getvalue().splitlines() if line.startswith('Reminder skipped:')]
        self.assertEqual(len(lines), 2)
        for control in cases.ComplaintCaseControl.objects.filter(addressed_to='HB', workflow__isnull=False):
            self.assertIn(f'Reminder skipped: {control.reference_number} | Nakuru | Assign a JBL officer. Set up the branch team', lines)
        self.assertFalse(Reminder.objects.exists())

    def test_hb_verifies_jbl_fix(self):
        self.config.complaint_sheet_projection_enabled = False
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
        body = send.call_args.args[1]
        self.assertIn('<table bordered striped compact>', body)
        self.assertIn('1 case<br>', body)
        self.assertIn('>5d</td>', body)
        self.assertIn('<b><i><a href="tg://user?id=200">', body)
        self.assertIn('</a></i></b>', body)
        self.assertIn('<th align="center" valign="middle">Age</th>', body)
        self.assertIn('<td align="center" valign="middle">5d</td>', body)
        self.assertNotIn('Opened', body)
        day = due.astimezone(reminders.ZoneInfo('Africa/Nairobi'))
        self.assertIn(f'{day.day}-{day:%b-%Y}', body)
        self.assertEqual(Reminder.objects.count(), 1)
        later = due.astimezone(reminders.ZoneInfo('Africa/Nairobi')) + timedelta(days=1)
        self.assertFalse(reminders.due(later.replace(hour=8)).exists())
        self.assertTrue(reminders.due(later.replace(hour=9)).exists())

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='complaints')
    @patch('complaint_workflow.reminders.requests.post')
    def test_group_table_batches_and_fallback(self, post):
        services.save_team(self.config, self.actor('400'), {'branch': 'Nakuru', 'officers': [self.officer.pk],
                                                            'manager': self.manager.pk, 'revision': 0})
        for index in range(10):
            self.create('100', f'reminder-batch-{index}', customer_id=str(90000000 + index),
                        customer_phone=f'071234560{index}')
        flows = list(CaseWorkflow.objects.order_by('control__sla_due_at', 'pk'))
        name = 'SYNTHETIC & TEST <A> / SECOND CUSTOMER'
        for flow, status in zip(flows, ('Actioned', 'Acknowledged')):
            cases.ParsedMessage.objects.filter(pk=flow.control.parsed_message_id).update(
                complaint_status=status, customer_name=name)
        def response(code, body):
            result = reminders.requests.Response()
            result.status_code = code
            result._content = body
            return result
        post.side_effect = [
            response(200, b'{"result":{"message_id":123}}'),
            response(404, b'{"ok":false,"description":"Not Found"}'),
            response(200, b'{"result":{"message_id":124}}'),
        ]
        due = flows[-1].control.sla_due_at
        self.assertEqual(reminders.dispatch_jbl(now=due)['sent'], 11)
        self.assertEqual(reminders.dispatch_jbl(now=due), {})
        self.assertEqual([c.args[0].split('/')[-1] for c in post.call_args_list],
                         ['sendRichMessage', 'sendRichMessage', 'sendMessage'])
        table = post.call_args_list[0].kwargs['json']['rich_message']['html']
        self.assertIn('10 cases', table)
        self.assertEqual(table.count('<tr>'), 11)
        self.assertIn('SYNTHETIC &amp; TEST &lt;A&gt; / SECOND CUSTOMER</a>', table)
        self.assertEqual(table.count('</td>'), 20)
        self.assertNotRegex(table, 'Status|Verify|Acknowledged|Open|[🟢🔴🟠🔵]')
        quote = post.call_args.kwargs['json']['text']
        self.assertIn('<blockquote expandable><a href="https://', quote)
        self.assertNotIn('<table', quote)
        self.assertEqual(Reminder.objects.filter(message_id='123').count(), 10)
        self.assertEqual(Reminder.objects.filter(message_id='124').count(), 1)

    @override_settings(TELEGRAM_BOT_TOKEN='test')
    @patch('complaint_workflow.reminders.requests.post')
    def test_group_delivery_does_not_fallback_on_other_errors(self, post):
        for code, expected in [(403, 'failed'), (429, 'retry'), (502, 'retry'), (400, 'failed'), (None, 'uncertain')]:
            with self.subTest(code=code):
                post.reset_mock()
                post.side_effect = None if code else reminders.requests.ReadTimeout()
                post.return_value.status_code = code
                post.return_value.json.return_value = {'ok': False, 'description': 'Bad Request: chat not found'}
                post.return_value.raise_for_status.side_effect = reminders.requests.HTTPError(response=post.return_value)
                self.assertEqual(reminders.submission(lambda: reminders.send('test', 'table', fallback='quote')),
                                 (expected, ''))
                post.assert_called_once()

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
    def test_pump_skips_backoff_and_processes_new_work_immediately(self, publish):
        from django.utils import timezone
        from complaint_publications.worker import pump
        from complaint_publications.services import queue_sheet
        self.group.complaint_sheet_projection_enabled = True
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        job = queue_sheet(self.config, CaseWorkflow.objects.get().control.parsed_message)
        def defer(job, **kwargs):
            job.next_retry_at = timezone.now() + timedelta(minutes=1)
            job.save(update_fields=['next_retry_at'])
        publish.side_effect = defer
        self.assertEqual(pump(self.config), {'processed': 1, 'more': False})
        self.assertEqual(pump(self.config), {'processed': 0, 'more': False})
        publish.assert_called_once_with(job, seconds=10, batch=[])
        fresh = queue_sheet(self.config, CaseWorkflow.objects.get().control.parsed_message, refresh_key='new')
        self.assertEqual(pump(self.config), {'processed': 1, 'more': False})
        publish.assert_called_with(fresh, seconds=10, batch=[])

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

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='cases',
                       RESEND_API_KEY='test', COMPLAINT_REMINDER_EMAIL_FROM='alerts@example.com',
                       COMPLAINT_WA_TOKEN='test', COMPLAINT_WA_VERSION='v23.0', COMPLAINT_WA_PHONE_ID='123',
                       COMPLAINT_WA_TEMPLATE='test')
    @patch('complaint_workflow.reminders.requests.post')
    @patch('complaint_workflow.reminders.submit_email')
    @patch('complaint_workflow.reminders.send', return_value='123')
    def test_channel_delivery_and_consent(self, telegram, email, whatsapp):
        from . import channels
        from report_delivery.models import ApprovedRecipient
        operator = self.actor('400')
        services.save_team(self.config, operator, {'branch': 'Nakuru', 'officers': [self.officer.pk],
                                                  'manager': self.manager.pk, 'revision': 0})
        data = {'client_request_id': 'options', 'channels': ['group', 'dm', 'email', 'whatsapp'],
                'previous_channels': ['group']}
        with self.assertRaises(cases.ComplaintCaseError):
            channels.configure(self.config, self.actor('100'), data)
        channels.configure(self.config, operator, data)
        channels.configure(self.config, operator, data)
        self.officer.email = 'training@example.com'
        self.officer.save(update_fields=['email'])
        self.assertFalse(ApprovedRecipient.objects.filter(email__iexact=self.officer.email).exists())
        profile = self.officer.staff_profile
        profile.phone_number = '0712345678'
        profile.save()
        channels.configure(self.config, self.actor('100'), {'client_request_id': 'consent',
            'whatsapp_consent': True, 'ending': '5678'})
        whatsapp.return_value.json.return_value = {'messages': [{'id': 'test'}]}
        email.side_effect = [reminders.SubmissionError('busy', retryable=True), 'email-accepted', 'email-resent']
        due = CaseWorkflow.objects.get().control.sla_due_at
        details = []
        from io import StringIO
        log = StringIO()
        report = reminders.write_missing_route(log.write)
        result = reminders.dispatch_jbl(now=due, preview=True, details=details, on_missing=report)
        self.assertIn('Partial reminder routing:', log.getvalue())
        self.assertNotIn('Reminder skipped:', log.getvalue())
        self.assertIn('Add a staff account email for manager', log.getvalue())
        self.assertEqual(result, {'missing_routing': 1, 'ready': 5})
        self.assertEqual(len(details), 5)
        self.assertFalse(Reminder.objects.exists())
        result = reminders.dispatch_jbl(now=due)
        self.assertEqual(result['sent'], 4)
        self.assertEqual(result['retry'], 1)
        self.assertEqual(telegram.call_count, 3)
        for call in telegram.call_args_list:
            self.assertIn(reminders.TABLE_START, call.args[1])
            self.assertNotRegex(call.args[1] + call.kwargs['fallback'], 'Status|[🟢🔴🟠🔵]')
        self.assertIn('>SYNTHETIC CLIENT</a>', telegram.call_args.args[1])
        payload = email.call_args.args[0]
        self.assertIn('>SYNTHETIC CLIENT</a>', payload['html'])
        self.assertIn('1 Overdue Complaint', payload['subject'])
        self.assertIn(cases.build_complaint_cases_launcher_url(self.group.group_id, self.item['case_id']), payload['text'])
        self.assertNotIn('SYNTHETIC CLIENT', str(whatsapp.call_args))
        self.assertEqual(whatsapp.call_args.kwargs['json']['to'], '254712345678')
        reminders.dispatch_jbl(now=due + timedelta(minutes=6), manual_group=self.group.group_id)
        self.assertEqual(email.call_count, 2)
        self.assertEqual(email.call_args.args[0]['to'], [self.officer.email])
        reminders.dispatch_jbl(now=due + timedelta(minutes=7), manual_group=self.group.group_id,
                           preview=True, on_missing=report)
        self.assertIn('Sent today: dm, email, group, whatsapp', log.getvalue())
        self.assertNotIn(self.officer.email, log.getvalue())
        self.assertEqual(telegram.call_count, 3)
        whatsapp.assert_called_once()
        original_key = email.call_args.kwargs['key']
        resend = reminders.dispatch_jbl(now=due + timedelta(minutes=8), manual_group=self.group.group_id, command='fresh')
        self.assertEqual(resend['sent'], 5)
        self.assertNotEqual(original_key, email.call_args.kwargs['key'])
        self.assertEqual(reminders.dispatch_jbl(now=due + timedelta(minutes=9)), {'missing_routing': 1})
        profile.phone_number = '0712345679'
        profile.save()
        self.assertFalse(channels.opted_in(self.group.group_id, self.officer, channels.phone(self.officer)))
        channels.configure(self.config, operator, {'channels': [], 'previous_channels': data['channels'],
                                                  'client_request_id': 'disable'})
        self.assertEqual(reminders.dispatch_jbl(now=due + timedelta(days=2), preview=True), {})

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='cases')
    @patch('complaint_workflow.reminders.send')
    def test_manual_send_after_dm_permission_was_denied(self, send):
        from . import channels
        operator = self.actor('400')
        services.save_team(self.config, operator, {'branch': 'Nakuru', 'officers': [self.officer.pk],
                                                    'manager': self.manager.pk, 'revision': 0})
        channels.configure(self.config, operator, {'channels': ['dm'], 'previous_channels': ['group'],
                                                   'client_request_id': 'private'})
        due = CaseWorkflow.objects.get().control.sla_due_at
        response = reminders.requests.Response()
        response.status_code = 403
        send.side_effect = [reminders.requests.HTTPError(response=response), reminders.requests.ReadTimeout(), 'accepted']
        group = self.group.group_id
        result = reminders.dispatch_jbl(now=due, manual_group=group, command='first')
        self.assertEqual(result['failed'], 1)
        self.assertEqual(reminders.dispatch_jbl(now=due), {})
        self.assertEqual(reminders.dispatch_jbl(now=due, manual_group=group, command='first'), {})
        self.assertEqual(reminders.dispatch_jbl(now=due, manual_group=group, command='second')['sent'], 1)
        self.assertEqual(send.call_args_list[0].args[0], send.call_args_list[2].args[0])
        issues = []
        reminders.dispatch_jbl(now=due, preview=True, on_missing=issues.append)
        self.assertEqual(len(issues), 1)
        self.assertIn('dm uncertain', issues[0]['reason'])

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='cases')
    @patch('complaint_workflow.reminders.send')
    def test_dm_failure_reassignment_and_closure(self, send):
        from . import channels
        from .models import BranchTeam
        from core.models import AccessGrant
        services.save_team(self.config, self.actor('400'), {'branch': 'Nakuru', 'officers': [self.officer.pk],
                                                            'manager': self.manager.pk, 'revision': 0})
        team = BranchTeam.objects.get(group=self.group)
        channels.configure(self.config, self.actor('400'), {'channels':['dm'], 'previous_channels':['group'],
                                                           'client_request_id':'private'})
        due = CaseWorkflow.objects.get().control.sla_due_at
        send.side_effect = [reminders.requests.ReadTimeout(), 'accepted']
        self.assertEqual(reminders.dispatch_jbl(now=due)['uncertain'], 1)
        issues = []
        self.assertEqual(reminders.dispatch_jbl(now=due, preview=True, on_missing=issues.append), {})
        self.assertIn('dm uncertain', issues[0]['reason'])
        AccessGrant.objects.create(user=self.manager, workflow='complaint_cases', role='OFFICER',
                                   group_configuration=self.group)
        team.officers.add(self.manager)
        cases.ComplaintCaseControl.objects.update(assigned_to=self.manager)
        self.assertEqual(reminders.dispatch_jbl(now=due, preview=True), {})
        self.assertEqual(reminders.dispatch_jbl(now=due+timedelta(days=2), manual_group=self.group.group_id,
                                           preview=True), {'ready':1})
        cases.ParsedMessage.objects.update(complaint_status='Closed')
        self.assertEqual(reminders.dispatch_jbl(now=due+timedelta(days=3), preview=True), {})
        self.assertEqual(send.call_count, 2)

    @override_settings(RESEND_API_KEY='test', COMPLAINT_REMINDER_EMAIL_FROM='alerts@example.com',
                       TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='cases')
    @patch('complaint_workflow.reminders.submit_email', return_value='accepted')
    def test_account_email_respects_suppression_and_branch_grants(self, send):
        from core.models import AccessGrant
        from report_delivery.models import ApprovedRecipient
        from . import channels
        operator = self.actor('400')
        services.save_team(self.config, operator, {'branch': 'Nakuru', 'officers': [self.officer.pk],
                                                  'manager': self.manager.pk, 'revision': 0})
        channels.configure(self.config, operator, {'client_request_id': 'email-only',
                           'channels': ['email'], 'previous_channels': ['group']})
        self.officer.email = 'officer@example.com'
        self.officer.save(update_fields=['email'])
        self.manager.email = ' manager@example.com '
        self.manager.save(update_fields=['email'])
        suppression = ApprovedRecipient.objects.create(group_configuration=self.group,
            workflow='complaint_cases', suppressed=True, email='OFFICER@example.com')
        due = CaseWorkflow.objects.get().control.sla_due_at
        issues = []
        self.assertEqual(reminders.dispatch_jbl(now=due, on_missing=issues.append)['sent'], 1)
        self.assertIn('Review email suppression for officer', issues[0]['reason'])
        self.assertEqual(send.call_args.args[0]['to'], ['manager@example.com'])
        suppression.delete()
        AccessGrant.objects.filter(user=self.officer, workflow='complaint_cases').update(branch='Embu')
        self.assertEqual(reminders.dispatch_jbl(now=due), {'missing_routing': 1})
        send.assert_called_once()
        self.officer.email = 'invalid'
        self.assertEqual(channels.reminder_email(self.officer)[0], '')

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='cases',
                       RESEND_API_KEY='test', COMPLAINT_REMINDER_EMAIL_FROM='alerts@example.org')
    @patch('complaint_workflow.hb_digest.submit_email', return_value='email-id')
    @patch('complaint_workflow.reminders.send', return_value='telegram-id')
    def test_hb_summary(self, send, email):
        from django.utils import timezone
        from .models import HBDigest, ReminderPolicy
        from .hb_digest import HEADINGS
        self.hb_staff.email = 'hb@example.org'
        self.hb_staff.save()
        ReminderPolicy.objects.create(group=self.group, channels=['dm', 'email'])
        hb = self.create('300', 'hb-issue', client_name='Awaiting Client', branch_region='')
        check = self.create('300', 'hb-check', client_name='Verification Client')
        self.transition(check, '100', 'Actioned', 'Fixed')
        fixed = self.create('100', 'already-fixed', client_name='Excluded Client')
        self.transition(fixed, '300', 'Actioned', 'Fixed')
        now = timezone.localtime().replace(hour=9, minute=0, second=0) + timedelta(days=1)
        cases.ComplaintCaseControl.objects.filter(parsed_message_id=hb['id']).update(sla_due_at=now)
        self.assertEqual(reminders.dispatch(now=now-timedelta(minutes=1)), {})
        details = []
        self.assertEqual(reminders.dispatch(now=now, preview=True, details=details), {'ready': 6})
        self.assertEqual(len(details), 2)
        self.assertFalse(HBDigest.objects.exists())
        self.assertEqual(reminders.dispatch(now=now)['sent'], 6)
        send.assert_called_once()
        email.assert_called_once()
        self.assertEqual(send.call_args.args[0], '300')
        payload = email.call_args.args[0]
        self.assertEqual(payload['to'], ['hb@example.org'])
        table = send.call_args.args[1]
        self.assertEqual(table.count(reminders.TABLE_START), 1)
        self.assertEqual(table.count('</table>'), 1)
        self.assertEqual(table.count('colspan="2"'), 3)
        self.assertIn('</a> <b>Overdue</b></td>', table)
        self.assertNotRegex(table + send.call_args.kwargs['fallback'], 'Status|Verify|[🟢🔴🟠🔵]')
        self.assertEqual(send.call_args.kwargs['fallback'].count('<blockquote expandable>'), 3)
        for body in [table, send.call_args.kwargs['fallback'], payload['html'], payload['text']]:
            for phrase in (*HEADINGS, 'AWAITING CLIENT', 'VERIFICATION CLIENT', 'Overdue'):
                self.assertIn(phrase, body)
            self.assertNotIn('EXCLUDED CLIENT', body)
        self.assertEqual(reminders.dispatch(now=now), {})
        from threading import Barrier
        from unittest.mock import DEFAULT
        overlap = Barrier(2, timeout=3)

        def simultaneous(*args, **kwargs):
            overlap.wait()
            return DEFAULT

        send.side_effect = email.side_effect = simultaneous
        manual = dict(now=now, manual_group=self.group.group_id, command='it-command')
        result = reminders.dispatch(**manual)
        self.assertEqual(result['resends'], 6)
        self.assertEqual(dict(HBDigest.objects.filter(command='it-command').values_list('channel', 'message_ids')),
                         {'dm': ['telegram-id'], 'email': ['email-id']})
        self.assertEqual(result['sent'], 6)
        send.side_effect = email.side_effect = None
        self.assertEqual(reminders.dispatch(**manual), {})
        self.assertEqual(email.call_count, 2)
        self.assertEqual(send.call_count, 2)
        cases.ParsedMessage.objects.filter(message_id=check['case_id']).update(complaint_status='Closed')
        next_day = now + timedelta(days=1)
        self.assertEqual(reminders.dispatch(now=next_day, preview=True)['ready'], 4)
        self.assertEqual(reminders.dispatch(now=next_day, manual_group='other', preview=True), {})
        self.hb_staff.is_active = False
        self.hb_staff.save()
        self.assertEqual(reminders.dispatch(now=next_day), {})

    def test_long_hb_summary_continues_without_losing_cases(self):
        from .hb_digest import messages
        from datetime import date
        rows = [dict(name='A & B', url=f'https://example.org/{i}', age=3, overdue=False,
                     stage='Open', section='Awaiting HB action') for i in range(120)]
        parts = list(messages(rows, date(2026, 11, 7)))
        self.assertGreater(len(parts), 1)
        for tables_or_quotes in zip(*parts):
            self.assertTrue(all(len(text) < 4096 and 'Awaiting HB action' in text for text in tables_or_quotes))
            self.assertEqual(''.join(tables_or_quotes).count('A &amp; B'), len(rows))
            for row in rows:
                self.assertEqual(''.join(tables_or_quotes).count(f'href="{row["url"]}"'), 1)
        self.assertTrue(all(table.endswith('</table>') and quote.endswith('</blockquote>') for table, quote in parts))

    @override_settings(TELEGRAM_BOT_TOKEN='test', TELEGRAM_BOT_USERNAME='test', COMPLAINT_CASES_MINI_APP_SHORT_NAME='cases',
                       RESEND_API_KEY='test', COMPLAINT_REMINDER_EMAIL_FROM='alerts@example.org')
    @patch('complaint_workflow.hb_digest.submit_email', return_value='email-id')
    @patch('complaint_workflow.reminders.send', return_value='telegram-id')
    def test_hb_private_channels_and_suppression(self, send, email):
        from django.utils import timezone
        from core.models import AccessGrant
        from report_delivery.models import ApprovedRecipient
        from .models import ReminderPolicy
        AccessGrant.objects.create(user=self.manager, workflow='complaint_cases', role='HB_STAFF',
                                   group_configuration=self.group)
        self.hb_staff.email = 'hb@example.org'
        self.hb_staff.save()
        self.manager.email = 'second@example.org'
        self.manager.save()
        ApprovedRecipient.objects.create(group_configuration=self.group, workflow='complaint_cases',
                                         suppressed=True, email='hb@example.org')
        policy = ReminderPolicy.objects.create(group=self.group, channels=['group'])
        now = timezone.localtime().replace(hour=8)
        options = dict(now=now, manual_group=self.group.group_id, command='before-nine')
        self.assertEqual(reminders.dispatch(**options), {})
        policy.channels = ['dm', 'email']
        policy.save()
        counts = reminders.dispatch(**options)
        self.assertEqual(counts, {'missing_routing': 1, 'ready': 3, 'sent': 3})
        self.assertEqual({call.args[0] for call in send.call_args_list}, {'200', '300'})
        email.assert_called_once()
        self.assertEqual(email.call_args.args[0]['to'], ['second@example.org'])
        self.assertEqual(reminders.dispatch(now=now + timedelta(hours=1)), {'missing_routing': 1})
        self.assertEqual(send.call_count, 2)
