"""Printed order labels do not change canonical order identity or matching authority."""
import json
import os
from pathlib import Path
import subprocess
from unittest import skipUnless

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import SimpleTestCase, override_settings

from core.services.invoice_parser import order_reference_mismatch
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from requisitions.tests_archive import SerialPortalServer


class InvoiceOrderReferenceTests(SimpleTestCase):
    def test_numeric_reference_accepts_the_same_official_partner_number(self):
        for printed, expected in [
            ('229', 'HB-229'), ('00229', 'HB-229'), ('229', ' hb - 00229 '),
            ('HB-00229', 'HB-229'), ('HB-229', '229'),
            ('229', 'ECO-229'), ('ECO-00229', 'ECO-229'), ('00229', '229'),
        ]:
            with self.subTest(printed=printed, expected=expected):
                self.assertIsNone(order_reference_mismatch(printed, expected))

    def test_different_numbers_and_explicit_partners_keep_the_warning(self):
        for printed, expected in [
            ('229', 'HB-230'), ('HB-229', 'ECO-229'), ('ECO-229', 'HB-229'),
            ('XYZ-229', 'HB-229'), ('HB-229A', 'HB-229'),
        ]:
            with self.subTest(printed=printed, expected=expected):
                alert = order_reference_mismatch(printed, expected)
                self.assertEqual(alert['printed_order_reference'], printed)
                self.assertEqual(alert['expected_order_number'], expected)

    def test_unrecognized_references_only_match_the_same_literal(self):
        self.assertIsNone(order_reference_mismatch('custom-229a', 'CUSTOM-229A'))
        self.assertIsNotNone(order_reference_mismatch('custom-0229', 'CUSTOM-229'))

    def test_missing_reference_does_not_create_a_warning(self):
        for printed, expected in [('', 'HB-229'), ('229', ''), (None, 'HB-229')]:
            with self.subTest(printed=printed, expected=expected):
                self.assertIsNone(order_reference_mismatch(printed, expected))


@skipUnless(os.environ.get('RUN_PAYMENT_DETAIL_CLEANUP') == '1', 'Opt-in native payment detail check')
@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   SECURE_SSL_REDIRECT=False)
class PaymentDetailCleanupBrowserTests(LegacyHTTPMixin, StaticLiveServerTestCase):
    server_thread_class = SerialPortalServer
    host = '127.0.0.1'
    port = 8002

    def test_payment_detail_omits_delivery_rows_and_keeps_case_actions(self):
        result = subprocess.run(
            ['node', str(Path(settings.BASE_DIR) / 'scripts/test_portal_payment_detail_cleanup.js')],
            input=json.dumps(dict(origin=self.live_server_url,
                initData=self.headers['HTTP_X_TELEGRAM_INIT_DATA'],
                artifacts=str(Path(settings.BASE_DIR) / 'test-results/payment-detail-cleanup-native'))),
            capture_output=True, text=True, timeout=90, cwd=settings.BASE_DIR)
        self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
