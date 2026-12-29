from datetime import timedelta
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import AccessGrant, GroupSheetConfiguration, JawabuFarmerMaster, ComplianceAuditChainState
from .delivery import run
from .models import Delivery
from .policy import DEFAULT, manages, save, save_preferences
from .worklist import NAIROBI


@override_settings(TELEGRAM_BOT_USERNAME='demo', TELEGRAM_BOT_TOKEN='fake', PORTAL_MINI_APP_SHORT_NAME='portal',
                   RESEND_API_KEY='fake', PORTAL_REMINDER_EMAIL_FROM='test@example.invalid')
class ReminderTests(TestCase):
    def setUp(self):
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        self.now = timezone.now().astimezone(NAIROBI).replace(hour=12)
        self.actor = get_user_model().objects.create_user('tester', email='demo@example.org')
        self.group = GroupSheetConfiguration.objects.create(group_id='-123', enabled=True, workflow={'type':'jawabu'})
        self.grant = AccessGrant.objects.create(user=self.actor, workflow='jawabu_portal', role='IT', group_configuration=self.group)
        self.config = dict(DEFAULT, scheduled=True, channels=['group','email'], routes=[
            dict(stage='revisit', branch='', primary=str(self.actor.pk), manager=str(self.actor.pk))])
        save(self.group, self.actor, self.config)
        self.group.refresh_from_db()

    def case(self, offset=0, amount=5000, branch='East'):
        return JawabuFarmerMaster.objects.create(customer_name='Test <Farmer>', branch=branch, status='active',
            group_configuration=self.group, deposit_paid_hbg=amount, workflow_state='jbl_visit',
            jbl_visit_status='Rescheduled', jbl_next_visit_date=self.now.date()+timedelta(days=offset))

    @patch('portal_reminders.delivery.submit_email', return_value='mail')
    @patch('portal_reminders.delivery.send', return_value='message')
    def test_preview_scheduled_manual_and_consent(self, telegram, email):
        self.case()
        self.case(-1,branch='West')
        self.case(1)
        self.case(-1,0)
        rows = run(self.group, now=self.now)['items']
        self.assertEqual(sum(r['ready'] for r in rows), 2)
        self.assertEqual(sum(r['escalate'] for r in rows), 1)
        self.assertFalse(Delivery.objects.exists())
        self.assertFalse(run(self.group, apply=True, now=self.now.replace(hour=8))['scheduled'])
        for command in ['', '', 'first', 'first', 'second']:
            run(self.group, apply=True, now=self.now, command=command)
        self.assertEqual(telegram.call_count, 3)
        self.assertEqual(email.call_count, 3)
        self.assertIn('startapp=case_', telegram.call_args.args[1])
        self.assertIn('&lt;FARMER&gt;', telegram.call_args.args[1])
        self.assertEqual(Delivery.objects.filter(state='accepted').count(), 12)
        save_preferences(self.actor, [])
        run(self.group, apply=True, now=self.now, command='third')
        self.assertEqual(email.call_count, 3)

    @patch('portal_reminders.delivery.deliver')
    def test_scope_and_stale_policy(self, deliver):
        with self.assertRaises(ValueError):
            save(self.group, self.actor, self.config)
        self.case()
        self.grant.branch = 'Other'
        self.grant.save()
        self.assertFalse(manages(self.actor, self.group))
        result = run(self.group, apply=True, now=self.now)
        self.assertIn('Check primary access', result['items'][0]['issues'])
        deliver.assert_not_called()

    def test_clock_without_start_does_not_invent_deadline(self):
        case = self.case()
        case.workflow_state = 'credit'
        case.save()
        self.assertFalse(run(self.group, now=self.now)['items'][0]['ready'])

    def test_tat_threshold_and_return(self):
        from core.services.jawabu_case360 import save_portal_tat_target_settings
        case = self.case()
        case.workflow_state = 'credit'
        case.save()
        case.pipeline_events.create(action='returned_for_rework', occurred_at=self.now-timedelta(minutes=55),
            from_state='final_review', to_state='credit', new_values={'returned_to':'credit'})
        save_portal_tat_target_settings(self.group, {'stages':{'jbl_visit_completed_to_credit_decision_recorded':60}},
                                        actor=self.actor)
        self.group.refresh_from_db()
        self.group.workflow['portal_reminders'].update(warning_minutes=10, manager_minutes=10)
        row = run(self.group, now=self.now)['items'][0]
        self.assertEqual(row['position'], 'Returned for correction')
        self.assertEqual(row['timing'], 'Approaching deadline')
        self.assertFalse(row['escalate'])
        later = run(self.group, now=self.now+timedelta(minutes=16))['items'][0]
        self.assertTrue(later['escalate'])
        self.assertIn('Assign a team', later['issues'])

    def test_endpoint_restricts_management_and_history(self):
        import json
        from django.test import RequestFactory
        from .views import settings_response
        req = RequestFactory().get('/')
        req.portal_user = self.actor
        response = json.loads(settings_response(req).content)['data']
        self.assertEqual(response['group'], str(self.group.pk))
        self.assertIn(str(self.actor.pk), response['staff'])
        self.grant.branch = 'East'
        self.grant.save()
        self.assertNotIn('history', json.loads(settings_response(req).content)['data'])
        req = RequestFactory().post('/', {'action':'send','group':str(self.group.pk)},content_type='application/json')
        req.portal_user = self.actor
        self.assertEqual(settings_response(req).status_code, 403)

    @patch('portal_reminders.delivery.deliver', side_effect=TimeoutError)
    def test_ambiguous_failure_is_not_resent(self, send):
        self.case()
        self.assertEqual(run(self.group, apply=True, now=self.now)['uncertain'], 2)
        self.assertEqual(run(self.group, apply=True, now=self.now)['duplicate'], 2)
        self.assertEqual(send.call_count, 2)

    @patch('portal_reminders.delivery.deliver', return_value='receipt')
    def test_bounded_send_resumes_same_command(self, deliver):
        self.case()
        with patch('portal_reminders.delivery.monotonic', side_effect=[0, 1, 8]):
            result = run(self.group, apply=True, command='manual', now=self.now, budget=6)
        self.assertTrue(result['more'])
        self.assertEqual(result['accepted'], 1)
        rest = run(self.group, apply=True, command='manual', now=self.now, budget=6)
        self.assertEqual(rest['accepted'], 1)
        self.assertEqual(deliver.call_count, 2)

    def test_hb_and_payment_followup(self):
        from hb_operations.models import HomeBiogasAction
        from payments.models import PaymentBatch, PaymentBatchCase
        case = self.case()
        case.workflow_state = 'ordered'
        case.save()
        from core.models import RequisitionBatch, DocumentPhysicalSignoff
        order = RequisitionBatch.objects.create(order_number='TEST', group_configuration=self.group,
                                                farmer_ids=[str(case.pk)], status='generated')
        self.assertEqual(run(self.group, now=self.now)['items'][0]['stage'], 'signed_order')
        scan = DocumentPhysicalSignoff.objects.create(document_type='requisition', requisition_batch=order,
                                                      status='signed_approved', uploaded_by=self.actor)
        hb = HomeBiogasAction.objects.create(farmer=case, installation_status='open',
            source_requisition_batch=order, source_signoff=scan, source_requisition_version=1)
        batch = PaymentBatch.objects.create(group_configuration=self.group, status='in_review')
        PaymentBatchCase.objects.create(farmer=case, batch=batch, payment_mode='CASH')
        def stages():
            return [r['stage'] for r in run(self.group, now=self.now)['items']]
        self.assertEqual(stages(), ['installation','payment_review'])
        hb.installation_status = 'installed'
        hb.commissioning_status = 'not_commissioned'
        hb.save()
        batch.status = 'awaiting_scan'
        batch.save()
        self.assertEqual(stages(), ['commissioning','signed_payment'])
        hb.commissioning_status = 'commissioned'
        hb.save()
        batch.status = 'completed'
        batch.save()
        self.assertEqual(stages(), [])

    @patch('portal_reminders.delivery.send', return_value='telegram')
    def test_private_dm_and_cross_group_exclusion(self, telegram):
        from datetime import datetime
        from core.models import UserProfile
        now = datetime(2026, 12, 1, 10, 0, tzinfo=NAIROBI)
        self.now = now
        UserProfile.objects.update_or_create(user=self.actor, defaults={'telegram_id':'123456'})
        self.group.workflow['portal_reminders']['channels'] = ['dm']
        self.case(-8)
        self.case()
        other = self.case()
        other.group_configuration = None
        other.save()
        rows = run(self.group, now=now, apply=True)['items']
        self.assertEqual(sorted(r['due'] for r in rows), ['01/12/2026','23/11/2026'])
        self.assertEqual(telegram.call_count, 1)
        self.assertEqual(telegram.call_args.args[0], '123456')

    def test_whatsapp_consent_bound_to_phone(self):
        from core.models import UserProfile
        from .policy import preferences
        profile, _ = UserProfile.objects.update_or_create(user=self.actor, defaults={'phone_number':'0712345678'})
        save_preferences(self.actor,['whatsapp'])
        self.assertEqual(preferences(self.actor), ['whatsapp'])
        profile.phone_number = '0723456789'
        profile.save()
        self.actor.refresh_from_db()
        self.assertEqual(preferences(self.actor), [])
