from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase
from openpyxl import Workbook, load_workbook

from core.services.payment_documents import PaymentTemplateLayout, _write_payment_rows, generate_payment_workbook


class PaymentTotalsFormatTests(SimpleTestCase):
    def workbook(self):
        sheet = Workbook().active
        sheet['C3'] = '=B3*0.1'
        sheet['C4'] = '=B4*0.1'
        sheet['C5'] = '=SUM(C3:C4)'
        sheet['C5'].number_format = '#,##0.##'
        layout = PaymentTemplateLayout(sheet.title, 2, 3, 5, 8,
            {'no': 1, 'hb_invoice_amount': 2}, (2, 3))
        return sheet, layout

    def test_formula_cells_do_not_break_totals_formatting(self):
        sheet, layout = self.workbook()
        row = _write_payment_rows(sheet, layout, [
            {'hb_invoice_amount': Decimal('1000.50')}, {'hb_invoice_amount': Decimal('2000')},
        ])
        self.assertEqual(row, 5)
        self.assertEqual(sheet['B5'].value, '=SUM(B3:B4)')
        self.assertEqual(sheet['B5'].number_format, '#,##0.##')
        self.assertEqual(sheet['C3'].value, '=B3*0.1')
        self.assertEqual(sheet['C5'].value, '=SUM(C3:C4)')
        self.assertEqual(sheet['C5'].number_format, '#,##0.##')

    def test_excel_owned_text_and_number_strings_retain_template_format(self):
        for value in ('5th', '1,000.50', '1000.50', True):
            with self.subTest(value=value):
                sheet, layout = self.workbook()
                sheet['C3'] = value
                sheet['C4'] = None
                _write_payment_rows(sheet, layout, [{'hb_invoice_amount': Decimal('1')}] * 2)
                self.assertEqual(sheet['C3'].value, value)
                self.assertEqual(sheet['C5'].value, '=SUM(C3:C4)')
                self.assertEqual(sheet['C5'].number_format, '#,##0.##')

    def test_generated_workbook_retains_calculated_column_and_totals(self):
        from core.tests_payment_documents import synthetic_payment_template_bytes
        workbook = load_workbook(BytesIO(synthetic_payment_template_bytes()))
        sheet = workbook.active
        for row in range(8, 12):
            sheet.cell(row, 24, f'=M{row}*0.1')
        sheet['X12'] = '=SUM(X8:X11)'
        sheet['X12'].number_format = '#,##0.##'
        workbook['_TEMPLATE_CONFIG']['B7'] = 'M,N,O,P,Q,R,X'
        source = BytesIO()
        workbook.save(source)
        ready = {'ready':[{'row':{'hb_invoice_amount':Decimal('1000.50')}}], 'blocked':[], 'blocked_count':0}
        with patch('core.services.payment_documents.payment_readiness', return_value=ready), \
             patch('core.services.payment_documents._template_source'), \
             patch('core.services.template_validation.template_source_bytes', return_value=source.getvalue()):
            content, _ = generate_payment_workbook('', '4501')
        result = load_workbook(BytesIO(content)).active
        self.assertEqual(result.title, '#4501')
        self.assertEqual(result['X8'].value, '=M8*0.1')
        self.assertEqual(result['X9'].value, '=SUM(X8:X8)')
        self.assertEqual(result['X9'].number_format, '#,##0.##')
        self.assertEqual(result['M9'].value, '=SUM(M8:M8)')
