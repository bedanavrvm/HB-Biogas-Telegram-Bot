from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

from django.test import SimpleTestCase
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

from core.services.presentation import display_money, display_name, money_number_format
from core.services.partnership_laf_preview import _formatted_value
from portal_fca.documents import excel, html, pdf, report_context


class PresentationTests(SimpleTestCase):
    def test_payment_workbook_keeps_decimal_values_and_formats_whole_and_fractional_totals(self):
        from core.services.payment_documents import _write_payment_rows
        sheet = Workbook().active
        layout = SimpleNamespace(data_start_row=2, totals_row=4,
                                 columns={'no': 1, 'hb_invoice_amount': 2}, sum_columns=(2,))
        _write_payment_rows(sheet, layout, [dict(hb_invoice_amount=Decimal('1000.50')),
                                           dict(hb_invoice_amount=Decimal('999.50'))])
        self.assertEqual(sheet['B2'].value, Decimal('1000.50'))
        self.assertEqual(sheet['B2'].number_format, '#,##0.##')
        self.assertEqual(sheet['B4'].value, '=SUM(B2:B3)')
        self.assertEqual(sheet['B4'].number_format, '#,##0')

    def test_curated_export_uses_numeric_cells_with_optional_decimals(self):
        from core.services.portal_reporting import curated_snapshot_xlsx
        snapshot = dict(preset='finance', applied_filters={}, period=None, run_at='09/12/2026 18:00',
                        total_rows=1, columns=[dict(key='balance_due', label='Balance due', type='number')],
                        rows=[dict(balance_due='1000.50')])
        sheet = load_workbook(BytesIO(curated_snapshot_xlsx(snapshot)))['Data']
        self.assertEqual(sheet['A2'].value, 1000.5)
        self.assertEqual(sheet['A2'].data_type, 'n')
        self.assertEqual(sheet['A2'].number_format, '#,##0.##')

    def test_names_keep_apostrophes_and_do_not_title_case_fragments(self):
        for value, expected in [("  jane   ndun'gu ", "JANE NDUN'GU"),
                                ("mARY O'NEILL-Smith", "MARY O'NEILL-SMITH"),
                                ('\u00e9lodie mwangi', '\u00c9LODIE MWANGI'), (None, '')]:
            self.assertEqual(display_name(value), expected)
            self.assertEqual(display_name(expected), expected)

    def test_money_is_exact_and_distinguishes_blank_from_zero(self):
        for value, expected in [('1000.00', '1,000'), ('1000.50', '1,000.5'),
                                (Decimal('12.01'), '12.01'), ('-1000.20', '-1,000.2'),
                                ('9007199254740993.01', '9,007,199,254,740,993.01'),
                                ('1000', '1,000'), ('-0.00', '0'), (None, ''), ('', ''),
                                ('NaN', ''), ('not recorded', 'not recorded')]:
            self.assertEqual(display_money(value), expected)
        self.assertEqual(display_money(Decimal('1200.50'), grouping=False), '1200.5')
        self.assertEqual(money_number_format(Decimal('1000.00')), '#,##0')
        self.assertEqual(money_number_format(Decimal('1000.50')), '#,##0.##')

    def test_new_document_overlay_formats_names_and_money_only(self):
        self.assertEqual(_formatted_value("Jane Ndun'gu", {'key': 'applicant_full_name'}), "JANE NDUN'GU")
        self.assertEqual(_formatted_value('1000.50', {'value_format': 'money'}), '1,000.5')
        self.assertEqual(_formatted_value('approved after review', {'key': 'comment'}), 'approved after review')
        self.assertEqual(_formatted_value('0012345', {'key': 'national_id'}), '0012345')

    def test_fca_preview_excel_and_pdf_agree_without_mutating_saved_report(self):
        report = dict(visit_date='2026-12-01', generated_at='01/12/2026 17:00',
                      prepared_by='Jane Officer', officers=['Jane Officer'], include_outcomes=True,
                      rows=[dict(kind='appraisal', name="Jane Ndun'gu", national_id='0012345',
                                 deposit='5000.00', actual_date='2026-12-01', actual_officer='Jane Officer',
                                 status='Visited', comments='approved is only a comment'),
                            dict(kind='collection', name='Mary Smith', balance='1000.50',
                                 target='1000.00', collected='0.00')])
        original = deepcopy(report)
        context = report_context(report, 'FCA-TEST')
        values = context['sections'][1]['rows'][0]['values']
        self.assertEqual(values, ['MARY SMITH', '', '', '', '1,000.5', '1,000', '0'])
        rendered = html(report, 'FCA-TEST')
        self.assertIn('1,000.5', rendered)
        self.assertNotIn('1,000.50', rendered)
        book = load_workbook(BytesIO(excel(report, 'FCA-TEST')))
        self.assertEqual(book['Appraisal visits']['D14'].value, "JANE NDUN'GU")
        sheet = book['Collections']
        self.assertEqual(sheet['H14'].value, 1000.5)
        self.assertEqual(sheet['H14'].number_format, '#,##0.##')
        self.assertEqual(sheet['I14'].value, 1000)
        self.assertEqual(sheet['I14'].number_format, '#,##0')
        self.assertEqual(sheet['J14'].value, 0)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf(report, 'FCA-TEST'))).pages)
        self.assertIn('MARY SMITH', text)
        self.assertIn('1,000.5', text)
        self.assertNotIn('1,000.50', text)
        self.assertEqual(report, original)
