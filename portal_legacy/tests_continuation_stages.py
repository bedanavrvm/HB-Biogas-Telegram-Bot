"""Each confirmed legacy stage continues through its owning native action."""
from datetime import timedelta
from decimal import Decimal
import json
import uuid
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import JawabuFarmerMaster
from core.services.jawabu_pipeline import (
    _pipeline_stage, assign_order, log_jbl_visit, set_credit_decision, set_final_decision,
)
from core.services.telegram_identity import user_access
from core.tests_telegram_authentication import BOT_TOKEN
from hb_operations.models import HomeBiogasAction
from .models import LegacyBatch, LegacyRow
from .continuation import CONFIRMATION_REQUIRED, requires_confirmation
from .services import case_payload
from .tests import LegacyHTTPMixin


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   SECURE_SSL_REDIRECT=False, REQUIRE_MINIAPP_IDEMPOTENCY_KEY=True)
class LegacyContinuationStageTests(LegacyHTTPMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.source = LegacyBatch.objects.create(group=self.group, namespace='synthetic-stages',
            source_hash='a'*64, created_by=self.actor)
        notify = patch('core.services.jawabu_pipeline._notify_final_approved')
        notify.start()
        self.addCleanup(notify.stop)

    def case(self, stage, *, outcome='APPROVED'):
        number = self.source.rows.count() + 1
        today = timezone.localdate()
        farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group,
            customer_name='SYNTHETIC CONTINUATION CLIENT', source='portal_legacy',
            legacy_fulfillment_partner='HB', workflow_state='legacy_review',
            national_id=str(70001000+number), primary_phone='254700000001',
            branch='Ruiru', county='Muranga', sub_county='Kandara', village='Synthetic village',
            hbg_visit_date=today-timedelta(days=3), deposit_paid_hbg=Decimal('5000'),
            repayment_day=15, repayment_date='15th', repayment_tenor='12', repayment_tenor_months=12,
            jbl_visit_date=None if stage=='jbl_visit' else today-timedelta(days=2),
            credit_decision='Approved' if stage in {'final_review','final','order'} else '',
            imab_created='Yes' if stage in {'final_review','final','order'} else '',
            customer_no=str(71000+number) if stage in {'final_review','final','order'} else '')
        row = LegacyRow.objects.create(batch=self.source, source_sheet='Master Data', source_row=number+1,
            source_hash=self.source.source_hash, farmer=farmer, committed_at=timezone.now(),
            publication_ready=True, values={'synthetic_source':'retained'},
            proposal={'fields':{}, 'state':'legacy_review', 'outcome':outcome})
        return farmer, row

    def confirm(self, row, state, *, body=None, status=200):
        body = body or {'state':state, 'revision':row.revision, 'request_id':str(uuid.uuid4())}
        response = self.client.post(reverse('portal_legacy_confirm', kwargs={'row_id':row.pk}),
            json.dumps(body), content_type='application/json', HTTP_X_REQUEST_ID=body['request_id'], **self.headers)
        self.assertEqual(response.status_code, status, response.content)
        return body

    def native_action(self, farmer, stage):
        common = dict(actor_user=self.actor, sender='SYNTHETIC OPERATOR',
            request_id=str(uuid.uuid4()), expected_revision=farmer.workflow_revision)
        if stage=='jbl_visit':
            return log_jbl_visit(farmer, visit_date=timezone.localdate(), officer='SYNTHETIC OFFICER',
                visit_status='Visited, Awaiting Credit Analysis', **common)
        if stage=='credit':
            return set_credit_decision(farmer, decision='Approved', imab_created='Yes',
                customer_no='71001', access=user_access(self.actor, 'jawabu_portal'), **common)
        if stage in {'final_review','final'}:
            return set_final_decision(farmer, final_decision='Approved',
                access=user_access(self.actor, 'jawabu_portal'), **common)
        return assign_order(farmer, order_number='SYNTHETIC-ORDER', **common)

    def assert_progression(self, stage, next_state, next_stage):
        farmer, row = self.case(stage)
        body = self.confirm(row, stage)
        farmer.refresh_from_db()
        ok, error = self.native_action(farmer, stage)
        self.assertTrue(ok, error)
        farmer.refresh_from_db()
        self.assertEqual(farmer.workflow_state, next_state)
        self.assertEqual(_pipeline_stage(farmer), next_stage)
        revision = farmer.workflow_revision
        self.confirm(row, stage, body=body)  # A late replay must not rewind native progress.
        row.refresh_from_db()
        self.confirm(row, stage, status=400)
        farmer.refresh_from_db()
        self.assertEqual(farmer.workflow_state, next_state)
        self.assertEqual(farmer.workflow_revision, revision)
        self.assertEqual(row.events.filter(action='stage_confirmed').count(), 1)
        self.assertEqual(row.values, {'synthetic_source':'retained'})
        self.assertFalse(HomeBiogasAction.objects.exists())

    def test_confirmed_visit_advances_to_credit(self):
        self.assert_progression('jbl_visit', 'credit', 3)

    def test_confirmed_credit_advances_to_final_review(self):
        self.assert_progression('credit', 'final_review', 4)

    def test_confirmed_final_review_advances_to_order(self):
        self.assert_progression('final_review', 'order', 5)

    def test_confirmed_order_advances_to_assigned_order(self):
        self.assert_progression('order', 'ordered', 5)

    def test_private_visit_draft_does_not_advance_or_confirm_inferred_case(self):
        farmer, _ = self.case('jbl_visit')
        farmer.workflow_state = 'jbl_visit'
        farmer.save(update_fields=['workflow_state'])
        url = reverse('portal_jbl_visit_draft', args=[farmer.pk])
        revision = None
        for note in ('First', 'Second'):
            response = self.client.post(url, json.dumps({'revision': revision,
                'payload': {'values': {'jbl-comment': note}}}), content_type='application/json',
                HTTP_X_REQUEST_ID=str(uuid.uuid4()), **self.headers)
            self.assertEqual(response.status_code, 200, response.content)
            revision = response.json()['draft']['revision']
        stale = self.client.post(url, json.dumps({'revision': revision - 1,
            'payload': {'values': {'jbl-comment': 'Stale'}}}), content_type='application/json',
            HTTP_X_REQUEST_ID=str(uuid.uuid4()), HTTP_X_MINIAPP_MESSAGE_CONTRACT='2', **self.headers)
        self.assertEqual(stale.status_code, 409)
        self.assertTrue(stale.json().get('conflict') or stale.json().get('details', {}).get('conflict'))
        self.assertTrue(requires_confirmation(farmer))
        self.assertFalse(farmer.pipeline_events.exists())
        self.assertTrue(case_payload(farmer)['direct_visit_allowed'])

    def test_ambiguous_or_progressed_visit_is_still_protected(self):
        farmer, row = self.case('jbl_visit')
        self.assertFalse(case_payload(farmer)['direct_visit_allowed'])
        farmer.workflow_state = 'jbl_visit'
        farmer.credit_decision = 'Approved'
        farmer.save(update_fields=['workflow_state', 'credit_decision'])
        self.assertFalse(case_payload(farmer)['direct_visit_allowed'])
        farmer.credit_decision = ''
        farmer.save(update_fields=['credit_decision'])
        row.values = {'payment_number': 'SYNTHETIC'}
        row.save(update_fields=['values'])
        self.assertFalse(case_payload(farmer)['direct_visit_allowed'])
        self.assertEqual(self.native_action(farmer, 'jbl_visit'), (False, CONFIRMATION_REQUIRED))

    def test_officer_can_record_first_visit_without_confirming_or_rewriting_import(self):
        for previous in ('JBL to Schedule Visit', 'Rescheduled'):
            farmer, row = self.case('jbl_visit', outcome=previous)
            farmer.workflow_state = 'jbl_visit'
            farmer.jbl_visit_status = previous
            farmer.save(update_fields=['workflow_state', 'jbl_visit_status'])
            self.assertTrue(case_payload(farmer)['direct_visit_allowed'])
            ok, error = self.native_action(farmer, 'jbl_visit')
            self.assertTrue(ok, error)
            farmer.refresh_from_db()
            self.assertEqual(farmer.workflow_state, 'credit')
            self.assertFalse(requires_confirmation(farmer))
            self.assertEqual(farmer.pipeline_events.filter(action='jbl_visit_completed').count(), 1)
            self.assertFalse(row.events.filter(action='stage_confirmed').exists())

    @patch('core.services.portal_publication.reserve_farmer_publication', return_value=[])
    def test_direct_visit_endpoint_accepts_scoped_officer_and_replay(self, publication):
        from core.models import WorkflowRoleCapability
        from core.services.workflow_capabilities import default_enabled_capability_keys
        for capability in default_enabled_capability_keys('jawabu_portal', 'JBL_OFFICER'):
            WorkflowRoleCapability.objects.get_or_create(workflow='jawabu_portal', role='JBL_OFFICER',
                capability_key=capability, defaults={'effect': 'allow'})
        farmer, _ = self.case('jbl_visit', outcome='Awaiting JBL Visit')
        farmer.workflow_state = 'jbl_visit'
        farmer.save(update_fields=['workflow_state'])
        self.staff(role='JBL_OFFICER', branch='Nakuru')
        denied = self.client.post(reverse('portal_complete_jbl_visit', args=[farmer.pk]),
            {}, HTTP_X_REQUEST_ID=str(uuid.uuid4()), **self.headers)
        self.assertIn(denied.status_code, (403, 404))
        self.staff(role='JBL_OFFICER', branch='Ruiru')
        key = str(uuid.uuid4())
        for _ in range(2):
            response = self.client.post(reverse('portal_complete_jbl_visit', args=[farmer.pk]),
                {'workflow_revision': 1, 'visit_status': 'Rescheduled', 'visit_occurred': 'false',
                 'next_visit_date': (timezone.localdate()+timedelta(days=1)).isoformat()},
                HTTP_X_REQUEST_ID=key, HTTP_IDEMPOTENCY_KEY=key, **self.headers)
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(farmer.pipeline_events.filter(action='jbl_outcome_recorded').count(), 1)
        self.assertFalse(requires_confirmation(farmer))

    def test_inferred_stages_require_confirmation_before_service_and_http_actions(self):
        routes = {'jbl_visit':'portal_complete_jbl_visit', 'credit':'portal_set_credit_decision',
                  'final_review':'portal_set_final_decision', 'order':'portal_assign_order'}
        for stage in routes:
            with self.subTest(stage=stage):
                farmer, row = self.case(stage)
                farmer.workflow_state = stage
                if stage == 'jbl_visit':
                    farmer.invoice_number = 'LATER-INVOICE'
                    farmer.save(update_fields=['invoice_number'])
                if stage=='order':
                    farmer.final_decision = 'Approved'
                farmer.save(update_fields=['workflow_state', 'final_decision'])
                row.continuation_confirmed = True  # Older imports automatically accepted inferred stages.
                row.save(update_fields=['continuation_confirmed'])
                self.assertTrue(requires_confirmation(farmer))
                self.assertFalse(case_payload(farmer)['continuation_confirmed'])
                ok, error = self.native_action(farmer, stage)
                self.assertFalse(ok)
                self.assertEqual(error, CONFIRMATION_REQUIRED)
                key = str(uuid.uuid4())
                response = self.client.post(reverse(routes[stage], args=[farmer.pk]), json.dumps({}),
                    content_type='application/json', HTTP_X_REQUEST_ID=key, **self.headers)
                self.assertEqual(response.status_code, 409, response.content)
                self.assertEqual(response.json()['code'], 'legacy_confirmation_required')
                farmer.refresh_from_db()
                self.assertEqual(farmer.workflow_revision, 1)
                self.assertFalse(farmer.pipeline_events.exists())
                self.confirm(row, stage)
                farmer.refresh_from_db()
                self.assertFalse(requires_confirmation(farmer))
                ok, error = self.native_action(farmer, stage)
                self.assertTrue(ok, error)

    def test_existing_native_progress_is_not_frozen_by_an_unconfirmed_import_flag(self):
        from core.services.jawabu_case360 import record_pipeline_event
        farmer, row = self.case('credit')
        farmer.workflow_state = 'credit'
        farmer.save(update_fields=['workflow_state'])
        record_pipeline_event(farmer, action='jbl_visit_completed', stage_key='jbl_visit',
            new_values={'status':'Visited, Awaiting Credit Analysis'}, actor_user=self.actor)
        self.assertFalse(row.continuation_confirmed)
        self.assertFalse(requires_confirmation(farmer))
        self.assertTrue(case_payload(farmer)['continuation_confirmed'])
        farmer.workflow_state = 'legacy_review'  # Stale metadata must not authorize rerouting native work.
        farmer.save(update_fields=['workflow_state'])
        self.confirm(row, 'jbl_visit', status=400)
        farmer.workflow_state = 'credit'
        farmer.save(update_fields=['workflow_state'])
        ok, error = self.native_action(farmer, 'credit')
        self.assertTrue(ok, error)
        farmer.refresh_from_db()
        self.assertEqual(farmer.workflow_state, 'final_review')

    def test_confirmation_gate_does_not_disclose_an_out_of_scope_case(self):
        farmer, _ = self.case('credit')
        self.staff(role='IT', branch='Nakuru')
        response = self.client.post(reverse('portal_set_credit_decision', args=[farmer.pk]),
            json.dumps({}), content_type='application/json', HTTP_X_REQUEST_ID=str(uuid.uuid4()), **self.headers)
        self.assertIn(response.status_code, (403,404), response.content)
        self.assertNotEqual(response.json().get('code'), 'legacy_confirmation_required')

    def test_historical_installation_requires_review_before_its_first_hb_action(self):
        from hb_operations.services import HomeBiogasActionError, transition_action
        farmer, row = self.case('order')
        farmer.workflow_state = 'ordered'
        farmer.save(update_fields=['workflow_state'])
        action = HomeBiogasAction.objects.create(farmer=farmer, legacy_origin=row,
            source_order_number='SYNTHETIC-HISTORY', source_requisition_version=0,
            installation_status='open', commissioning_status='unknown')
        payload = {'workstream':'installation', 'installation_status':'installed',
            'installation_date':(timezone.localdate()-timedelta(days=22)).isoformat()}
        with self.assertRaisesMessage(HomeBiogasActionError, CONFIRMATION_REQUIRED):
            transition_action(action.pk, actor=self.actor, request_id='before-confirm', expected_revision=1, payload=payload)
        self.confirm(row, 'ordered')
        action, _, _ = transition_action(action.pk, actor=self.actor, request_id='after-confirm', expected_revision=1, payload=payload)
        self.assertEqual(action.installation_status, 'installed')
        action, _, _ = transition_action(action.pk, actor=self.actor, request_id='commissioned', expected_revision=2,
            payload={'workstream':'commissioning', 'commissioning_status':'commissioned',
                     'commissioning_date':timezone.localdate().isoformat()})
        self.assertEqual(action.commissioning_status, 'commissioned')

    def test_confirmed_deferrals_resume_only_through_their_native_stage(self):
        for stage, next_state in [('jbl_visit','credit'), ('credit','final_review'), ('final','order')]:
            with self.subTest(stage=stage):
                farmer, row = self.case(stage, outcome='DEFERRED / ON HOLD')
                self.confirm(row, 'deferred:'+stage)
                farmer.refresh_from_db()
                self.assertEqual((farmer.workflow_state, farmer.deferred_stage), ('deferred',stage))
                ok, error = self.native_action(farmer, stage)
                self.assertTrue(ok, error)
                farmer.refresh_from_db()
                self.assertEqual(farmer.workflow_state, next_state)
                self.assertEqual(farmer.deferred_stage, '')

    def test_confirmed_rejections_do_not_reopen_through_stage_actions(self):
        for stage in ('jbl_visit','credit','final'):
            with self.subTest(stage=stage):
                farmer, row = self.case(stage, outcome='REJECTED')
                self.confirm(row, 'rejected:'+stage)
                farmer.refresh_from_db()
                ok, error = self.native_action(farmer, stage)
                self.assertFalse(ok)
                self.assertIn('currently with rejected', error)
                farmer.refresh_from_db()
                self.assertEqual(farmer.workflow_state, 'rejected')
