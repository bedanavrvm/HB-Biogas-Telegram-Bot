"""Synthetic positioned text reproduces reordered Canva PDF content streams."""
import base64
from datetime import date
from decimal import Decimal
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import SimpleTestCase, override_settings
from reportlab.pdfgen.canvas import Canvas

from core.models import InvoiceUploadBatch, ParsedInvoice
from core.services.invoice_parser import InvoiceFilePolicyError, _parse_invoice_pdf_bytes, parse_invoice_pdf_bytes
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from requisitions.tests_archive import SerialPortalServer


def positioned_invoice_pdf(*, issuer='HOMEBIOGAS VENTURES LIMITED', conflict=False, pages=1,
                           inline_identity=False, invoice_number='SYN-001'):
    output = BytesIO()
    canvas = Canvas(output, pagesize=(612, 792), pageCompression=0)
    for number in range(1, pages+1):
        canvas.setFont('Helvetica', 10)
        canvas.drawString(20, 755, issuer)
        canvas.drawString(20, 665, 'INVOICE')
        canvas.drawString(20, 645, 'BILL TO')
        canvas.drawString(20, 630, 'SYNTHETIC APPLICANT [70000001]' if inline_identity else 'SYNTHETIC APPLICANT')
        canvas.drawString(20, 615, '+254700000001' if inline_identity else '[70000001] +254700000001')
        canvas.drawString(20, 600, 'Order No 229')
        canvas.drawString(20, 585, 'Kenya')
        # Draw headings before values, as separate objects and in a different reading order.
        for label, y in [('INVOICE', 640), ('DATE', 625), ('TERMS', 610), ('DUE', 595), ('DATE', 583)]:
            canvas.drawString(400, y, label)
        for label, x in [('DESCRIPTION',20), ('SERIAL NUMBER',260), ('QTY',400), ('RATE',470), ('AMOUNT',550)]:
            canvas.drawString(x, 550, label)
        for label, y in [('SUBTOTAL',490), ('DISCOUNT',470), ('TOTAL',450), ('PAYMENT',430), ('BALANCE DUE',400)]:
            canvas.drawString(300, y, label)
        for value, y in [(invoice_number,640), ('23/11/2026',625), ('Net 30',610), ('05/12/2026',595)]:
            canvas.drawString(490, y, value)
        canvas.drawString(20, 525, 'Synthetic system')
        canvas.drawString(260, 525, '000123456789')
        canvas.drawString(400, 525, '1')
        canvas.drawRightString(510, 525, '54,000.00')
        canvas.drawRightString(595, 525, '54,000.00')
        for value, y in [('54,000.00',490), ('-8,500.00',470), ('45,500.00',450), ('5,000.00',430)]:
            canvas.drawRightString(595, y, value)
        canvas.setFont('Helvetica-Bold', 13)
        canvas.drawRightString(595, 400, 'KES 40,500.00')
        if conflict:
            canvas.setFont('Helvetica', 10)
            canvas.drawString(490, 640, 'SYN-999')
        canvas.setFont('Helvetica', 9)
        canvas.drawString(20, 320, 'Bank Account No 999999999999')
        canvas.drawString(20, 308, 'Business No 999999')
        canvas.drawString(280, 20, f'Page {number} of {pages}')
        canvas.showPage()
    canvas.save()
    return output.getvalue()


class PositionedInvoiceTests(SimpleTestCase):
    def assert_invoice(self, rows, pages):
        self.assertEqual((len(rows), pages), (1,1))
        invoice = rows[0]
        for field, value in {
            'invoice_no':'SYN-001', 'invoice_date':'23/11/2026',
            'customer_name':'SYNTHETIC APPLICANT', 'customer_id':'70000001',
            'customer_phone':'+254700000001', 'order_reference':'229',
            'serial_number':'000123456789', 'invoice_amount':'54,000.00',
            'discount':'8500.00', 'total_after_discount':'45,500.00',
            'payment':'5,000.00', 'balance_due':'40,500.00',
        }.items():
            self.assertEqual(invoice[field], value, field)

    def test_reordered_columns_keep_identity_and_financial_values(self):
        self.assert_invoice(*_parse_invoice_pdf_bytes(positioned_invoice_pdf()))

    def test_isolated_upload_parser_reads_the_same_positioned_invoice(self):
        self.assert_invoice(*parse_invoice_pdf_bytes(positioned_invoice_pdf()))

    def test_bracketed_identity_on_the_name_line_does_not_change_the_customer_name(self):
        self.assert_invoice(*_parse_invoice_pdf_bytes(positioned_invoice_pdf(inline_identity=True)))

    def test_unrecognized_issuer_is_still_rejected(self):
        for parser in (_parse_invoice_pdf_bytes, parse_invoice_pdf_bytes):
            with self.subTest(parser=parser.__name__):
                with self.assertRaisesRegex(InvoiceFilePolicyError, 'No HomeBiogas invoice') as rejected:
                    parser(positioned_invoice_pdf(issuer='OTHER SUPPLIER'))
                self.assertEqual(rejected.exception.code, 'no_invoice_found')

    def test_overlapping_conflicting_invoice_numbers_are_not_guessed(self):
        with self.assertRaises(ValueError):
            _parse_invoice_pdf_bytes(positioned_invoice_pdf(conflict=True))

    def test_numbered_positioned_continuations_remain_one_invoice(self):
        rows, pages = _parse_invoice_pdf_bytes(positioned_invoice_pdf(pages=2))
        self.assertEqual((len(rows), pages), (1,2))
        self.assertEqual(rows[0]['page_numbers'], [1,2])


@skipUnless(os.environ.get('RUN_INVOICE_LAYOUT') == '1', 'Opt-in native invoice upload check')
@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   SECURE_SSL_REDIRECT=False)
class PositionedInvoiceBrowserTests(LegacyHTTPMixin, StaticLiveServerTestCase):
    server_thread_class = SerialPortalServer
    host = '127.0.0.1'
    port = 8002

    def test_upload_reordered_pdfs_and_retain_exact_values_without_matching(self):
        self.staff('IT', group=self.group)
        documents = [positioned_invoice_pdf(invoice_number=f'SYN-00{number}', inline_identity=True)
                     for number in (1, 2)]
        storage = SimpleNamespace(upload=lambda *args, **kwargs:
                                  ('synthetic-invoice', 'https://drive.google.com/file/d/synthetic-invoice/view'))
        with patch('core.services.order_approval.GoogleDriveMediaStorage', return_value=storage) as provider:
            result = subprocess.run(
                ['node', str(Path(settings.BASE_DIR) / 'scripts/test_portal_invoice_layout.js')],
                input=json.dumps(dict(origin=self.live_server_url,
                    initData=self.headers['HTTP_X_TELEGRAM_INIT_DATA'],
                    documents=[base64.b64encode(value).decode() for value in documents],
                    artifacts=str(Path(settings.BASE_DIR) / 'test-results/invoice-layout-native'))),
                capture_output=True, text=True, timeout=90, cwd=settings.BASE_DIR)
        self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual(InvoiceUploadBatch.objects.filter(group_configuration=self.group).count(), 2)
        rows = ParsedInvoice.objects.filter(batch__group_configuration=self.group).order_by('invoice_no')
        self.assertEqual(list(rows.values_list('invoice_no', flat=True)), ['SYN-001', 'SYN-002'])
        for row in rows:
            self.assertEqual(row.customer_name, 'SYNTHETIC APPLICANT')
            self.assertEqual(row.customer_id, '70000001')
            self.assertEqual(row.invoice_date, date(2026, 11, 23))
            self.assertEqual(row.raw_payload['serial_number'], '000123456789')
            self.assertEqual(row.raw_payload['order_reference'], '229')
            for field, expected in {'invoice_amount': '54000', 'discount': '8500',
                                    'total_after_discount': '45500', 'payment': '5000',
                                    'balance_due': '40500'}.items():
                self.assertEqual(getattr(row, field), Decimal(expected))
            self.assertEqual(row.balance_due_check, 'OK')
            self.assertEqual(row.status, 'unmatched')
            self.assertIsNone(row.matched_farmer_id)
