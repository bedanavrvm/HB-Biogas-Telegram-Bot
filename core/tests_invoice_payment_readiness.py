from unittest.mock import patch
import json
import os
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import RequestFactory, TestCase, override_settings

from core.api.portal_views import _serialize_parsed_invoice
from core.models import InvoiceUploadBatch, JawabuFarmerMaster, ParsedInvoice
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from requisitions import tests_archive as archive


class InvoicePaymentReadinessTests(TestCase):
    def setUp(self):
        self.upload = InvoiceUploadBatch.objects.create(original_filename='synthetic.pdf')
        self.invoices = []
        for label in ('READY', 'BLOCKED'):
            farmer = JawabuFarmerMaster.objects.create(customer_name=f'SYNTHETIC {label}', order_number='SYN-ORDER')
            self.invoices.append(ParsedInvoice.objects.create(batch=self.upload, matched_farmer=farmer,
                matched_order_number='SYN-ORDER', status='matched', invoice_no=f'SYN-{label}'))
        self.readiness = {'ready_count':1, 'blocked_count':1,
            'ready':[{'farmer_id':str(self.invoices[0].matched_farmer_id), 'missing':[]}],
            'blocked':[{'farmer_id':str(self.invoices[1].matched_farmer_id), 'missing':['Repayment Dates']}],
        }

    @patch('core.services.invoice_identity.identity_gate', return_value={})
    def test_another_cases_payment_blocker_does_not_flag_a_ready_invoice(self, gate):
        ready = _serialize_parsed_invoice(self.invoices[0], {'SYN-ORDER':self.readiness})['payment_readiness']
        blocked = _serialize_parsed_invoice(self.invoices[1], {'SYN-ORDER':self.readiness})['payment_readiness']
        self.assertEqual(ready['blocked_count'], 0)
        self.assertEqual(ready['ready_count'], 1)
        self.assertEqual(ready['missing'], [])
        self.assertEqual(blocked['blocked_count'], 1)
        self.assertEqual(blocked['missing'], ['Repayment Dates'])
        self.assertNotIn('blocked', ready)
        self.assertNotIn('blocked', blocked)

    @patch('core.services.invoice_identity.identity_gate', return_value={})
    def test_invoice_payment_filters_select_the_case_not_the_order(self, gate):
        from core.api.portal_views import portal_invoice_pool
        with patch('core.api.portal_views._portal_read_access_error', return_value=None), \
             patch('core.api.portal_views._portal_capability_error', return_value=None), \
             patch('core.api.portal_views._portal_import_group_ids', return_value=None), \
             patch('core.services.payment_documents.payment_readiness', return_value=self.readiness):
            for review, expected in [('payment_ready', self.invoices[0]), ('payment_blocked', self.invoices[1])]:
                with self.subTest(review=review):
                    request = RequestFactory().get('/api/portal/invoice-pool/', {'status':'matched', 'review':review})
                    request.portal_user = None
                    response = portal_invoice_pool(request)
                    self.assertEqual(response.status_code, 200)
                    data = json.loads(response.content)
                    self.assertEqual([row['id'] for row in data['invoices']], [str(expected.pk)])

    @patch('core.services.invoice_identity.identity_gate', return_value={})
    def test_failed_readiness_check_is_not_classed_as_ready(self, gate):
        result = _serialize_parsed_invoice(self.invoices[0], {'SYN-ORDER':{'error':'Refresh payment check.'}})['payment_readiness']
        self.assertEqual(result, {'ready_count':0, 'blocked_count':1, 'error':'Refresh payment check.'})

    @patch('core.services.invoice_identity.identity_gate', return_value={})
    def test_order_counts_without_this_case_cannot_mark_it_ready(self, gate):
        result = _serialize_parsed_invoice(self.invoices[0], {'SYN-ORDER':{
            'ready_count':1, 'blocked_count':0, 'ready':[], 'blocked':[],
        }})['payment_readiness']
        self.assertEqual(result, {})


@skipUnless(os.environ.get('RUN_INVOICE_READINESS_BROWSER') == '1', 'Opt-in native invoice/FarmUp check')
@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class InvoiceFarmupBrowserTests(LegacyHTTPMixin, StaticLiveServerTestCase):
    server_thread_class = archive.SerialPortalServer
    host = '127.0.0.1'
    port = 8002

    def test_native_matched_cards_and_old_farmup_dates(self):
        from core.services.portal_imports import stage_portal_import
        self.other.workflow = {}
        self.other.save(update_fields=['workflow'])
        upload = InvoiceUploadBatch.objects.create(original_filename='synthetic.pdf')
        facts = {'ready': [], 'blocked': [], 'ready_count': 1, 'blocked_count': 1}
        for index, label in enumerate(('READY', 'BLOCKED')):
            farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group, customer_name='SYNTHETIC '+label,
                national_id=str(70000001+index), order_number='SYN-ORDER')
            ParsedInvoice.objects.create(batch=upload, matched_farmer=farmer, matched_order_number='SYN-ORDER',
                status='matched', invoice_no='SYN-'+label, customer_name=farmer.customer_name,
                customer_id=farmer.national_id, balance_due_check='OK')
            facts['ready' if index == 0 else 'blocked'].append({'farmer_id':str(farmer.pk),
                'missing':[] if index == 0 else ['Repayment Dates']})
        content = ('Full Name,ID NUMBER,HBG Hub,Mobile,Phone,Actual Receipts,Sign Date,Sales Person\n'
            'SYNTHETIC DATE,70000003,Embu,254700000003,254700000004,5000,2026-01-11T00:00:00,SYNTHETIC OFFICER\n').encode()
        batch = stage_portal_import(kind='farmup', filename='synthetic.csv', content=content,
            request_id='native-synthetic-date', actor=self.actor, allowed_group_ids={self.group.group_id})[0]
        batch.parsed_rows[0]['HBG Visit Date'] = '2026-01-11T00:00:00'
        batch.save(update_fields=['parsed_rows'])
        config = {'origin':self.live_server_url, 'initData':self.headers['HTTP_X_TELEGRAM_INIT_DATA'],
            'farmup':str(batch.pk), 'artifacts':str(Path(settings.BASE_DIR)/'test-results/invoice-farmup-native')}
        with patch('core.services.payment_documents.payment_readiness', return_value=facts):
            result = subprocess.run(['node', 'node_modules/playwright/cli.js', 'test', '--config=playwright.config.js',
                'core/tests_browser/portal_invoice_card_warnings.spec.js', '--workers=1'],
                env={**os.environ, 'PORTAL_NATIVE_ACCEPTANCE':json.dumps(config)}, cwd=settings.BASE_DIR,
                capture_output=True, text=True, timeout=150)
        self.assertEqual(result.returncode, 0, result.stdout+'\n'+result.stderr)
