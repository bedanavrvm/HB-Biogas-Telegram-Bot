"""Local, provider-free exports of the one captured FCA report."""
from decimal import Decimal
from io import BytesIO

from django.template.loader import render_to_string
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

IDENTITY = [('name', 'Customer name'), ('national_id', 'ID Number'), ('phone', 'Contact'), ('location', 'Location')]
APPRAISAL = IDENTITY + [('hb_staff', 'HB staff'), ('deposit', 'HB deposit (KES)'), ('actual_date', 'Actual visit date'), ('actual_officer', 'Recorded officer'), ('status', 'Visit status'), ('comments', 'Visit comments')]
COLLECTION = IDENTITY + [('balance', 'Balance (KES)'), ('target', 'Amount targeted (KES)'), ('collected', 'Reported collected (KES)'), ('comments', 'Comments')]


def report_context(report, reference='Preview'):
    from datetime import date
    sections = []
    for kind, label, columns in [('appraisal', 'Appraisal visits', APPRAISAL), ('collection', 'Collections', COLLECTION)]:
        if kind == 'collection' and report.get('include_outcomes') is False:
            columns = [(key, label) for key, label in columns if key not in {'collected', 'comments'}]
        rows = []
        for row in report['rows']:
            if row['kind'] != kind:
                continue
            values = []
            for key, _ in columns:
                value = row.get(key, '')
                if key == 'actual_date' and value:
                    value = date.fromisoformat(value).strftime('%d/%m/%Y')
                values.append(value)
            rows.append(values)
        sections.append(dict(label=label, headings=[label for _, label in columns], rows=rows, columns=columns))
    return dict(report=report, reference=reference, visit_date=date.fromisoformat(report['visit_date']).strftime('%d/%m/%Y'), sections=sections)


def html(report, reference='Preview'):
    return render_to_string('portal_fca/report.html', report_context(report, reference))


def excel(report, reference):
    wb = Workbook()
    wb.remove(wb.active)
    context = report_context(report, reference)
    for section in context['sections']:
        ws = wb.create_sheet(section['label'])
        ws.append(['FIELD CONTROL VISIT APPROVAL FORM'])
        ws.append([reference, context['visit_date'], ', '.join(report['officers'])])
        ws.append(['Generated', report['generated_at']])
        ws.append(['No.'] + section['headings'])
        for number, row in enumerate(section['rows'], 1):
            ws.append([number] + row)
            for index, (key, _) in enumerate(section['columns'], 2):
                cell = ws.cell(ws.max_row, index)
                if key in {'balance', 'target', 'collected', 'deposit'} and cell.value != '':
                    cell.value = Decimal(str(cell.value))
                    cell.number_format = '#,##0.00'
                else:
                    # Text cells must never become formulas from customer input.
                    cell.data_type = 's'
                    cell.number_format = '@'
            ws.row_dimensions[ws.max_row].height = 52
        ws.append([])
        ws.append(['Approved by: __________________', 'Signature: __________________'])
        for row in ws:
            for cell in row:
                cell.alignment = Alignment(vertical='top', wrap_text=True)
        for cell in ws[4]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='334155')
        for i in range(1, len(section['headings']) + 2):
            ws.column_dimensions[get_column_letter(i)].width = 6 if i == 1 else 23
        ws.freeze_panes = 'B5'
        ws.print_title_rows = '1:4'
        ws.print_area = ws.dimensions
        ws.page_setup.orientation = 'landscape'
        ws.page_setup.paperSize = ws.PAPERSIZE_A3
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    output = BytesIO()
    wb.save(output)
    return output.getvalue()


def pdf(report, reference):
    from weasyprint import HTML
    style = ('@page {size:A3 landscape;margin:12mm} body {font:10pt sans-serif;color:#172b4d}'
             'table {border-collapse:collapse;width:100%;table-layout:fixed} th,td {border:1px solid #999;padding:5px;overflow-wrap:anywhere;white-space:pre-wrap}'
             'th {background:#eef2f6} thead {display:table-header-group} tr {break-inside:avoid} footer {margin-top:20px}')
    def reject_resource(url, *args, **kwargs):
        raise ValueError('FCA reports contain no external resources.')
    return HTML(string='<style>' + style + '</style>' + html(report, reference), url_fetcher=reject_resource).write_pdf()
