from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import openpyxl
from django.test import SimpleTestCase, TestCase

from core.services.payment_documents import payment_template_layout, _write_payment_rows
from core.tests_payment_documents import synthetic_payment_template_bytes
from .pricing import DEFAULTS, calculate, reconciliation, visit_terms


class PricingTests(SimpleTestCase):
    def test_payment_107(self):
        rows = []
        for i in range(46):
            key = 'silver' if i < 44 else 'premium'
            deposit = Decimal(5000 if i else 0)
            invoice = Decimal(45499 if i < 44 else 49500) - deposit
            farmer = SimpleNamespace(payment_terms={'package': dict(DEFAULTS[key], key=key)},
                discount=Decimal(8501 if i < 44 else 4500), balance_due=invoice)
            row = calculate(farmer, 'LOAN-JAWABU', deposit, Decimal(5000))
            rows.append(dict(row, hb_invoice_amount=invoice))
        self.assertIn('Possible deposit paid to JBL', rows[0]['pricing_warnings'])
        self.assertEqual(sum(r['expected_invoice_amount'] for r in rows), 1875956)
        self.assertEqual(sum(r['loan_amount'] for r in rows), 2353080)
        self.assertEqual(reconciliation(rows)['variance'], '0')
        book = openpyxl.load_workbook(BytesIO(synthetic_payment_template_bytes()))
        _write_payment_rows(book.active, payment_template_layout(book), rows)
        self.assertEqual(book.active['R54'].value, '=SUM(R8:R53)')
        self.assertEqual(book.active['N8'].value, 45499)

    def test_rodi_needs_explicit_customer_deposit_and_separate_price(self):
        terms = {'rodi': True, 'package': dict(DEFAULTS['premium'], key='rodi1')}
        farmer = SimpleNamespace(payment_terms=terms, payment_product='', discount=4500, balance_due=44500)
        self.assertIsNone(calculate(farmer, 'CASH', 34000, None)['expected_invoice_amount'])
        terms['customer_deposit'] = '5000'
        self.assertEqual(calculate(farmer, 'CASH', 34000, None)['expected_invoice_amount'], 44500)

    def test_optional_template_columns_and_incomplete_totals(self):
        from datetime import date
        book = openpyxl.load_workbook(BytesIO(synthetic_payment_template_bytes()))
        sheet = book.active
        sheet['A7'], sheet['B7'], sheet['I7'] = 'National ID', 'JBL Visit Date', 'Mobile No.'
        rows = [dict(national_id='001', visit_date=day, mobile_no='00123', loan_amount=None,
                     expected_invoice_amount=None) for day in (date(2026, 11, 23), date(2026, 12, 1))]
        _write_payment_rows(sheet, payment_template_layout(book), rows)
        self.assertEqual(sheet['A8'].value, '001')
        self.assertEqual(sheet['I8'].value, '00123')
        self.assertEqual(sheet['B8'].number_format, 'dd/mm/yyyy')
        self.assertEqual(sheet['B9'].value, date(2026, 12, 1))
        self.assertFalse(sheet['R10'].value)
        self.assertFalse(sheet['N10'].value)

    def test_incomplete_and_cash(self):
        farmer = SimpleNamespace(payment_terms={}, payment_product='', discount=None, balance_due=41000)
        row = calculate(farmer, 'CASH', None, None)
        self.assertIsNone(row['loan_amount'])
        self.assertEqual(reconciliation([row])['compared'], 0)
        farmer.payment_terms = {'package': DEFAULTS['silver']}
        row = calculate(farmer, 'CASH', 5000, None)
        self.assertEqual(row['loan_amount'], 50000)
        self.assertEqual(row['variance'], 501)


class VisitTests(TestCase):
    def test_instalment_exception_and_confirmation(self):
        for value in (None, '0', '-1', 'NaN'):
            with self.assertRaises(ValueError):
                visit_terms({'monthly_instalment': value}, 12, {})
        self.assertTrue(visit_terms({'not_on_laf': True}, 12, {})['not_on_laf'])
        self.assertNotIn('12', DEFAULTS['new49']['instalments'])
        self.assertFalse(visit_terms({'monthly_instalment': '5000'}, 12, {})['package'])
        terms = visit_terms({'monthly_instalment': '5000', 'payment_package': 'silver'}, 12, {})
        self.assertEqual(terms['package']['supplier'], 49999)

