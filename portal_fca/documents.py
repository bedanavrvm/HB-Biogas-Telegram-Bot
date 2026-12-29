"""The supplied blank FCA form, populated from one captured report only."""
from copy import copy
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
import base64
import math

from django.template.loader import render_to_string
from django.utils import timezone
from openpyxl import load_workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter
from core.services.presentation import display_name, display_money, money_number_format

from .formatting import display_date

TEMPLATE = Path(__file__).resolve().parent / 'assets' / 'fca_form.xlsx'
IDENTITY = [('name', 'Customer name'), ('national_id', 'ID No.'), ('phone', 'Contact No.'), ('location', 'Location')]
APPRAISAL = IDENTITY + [('hb_staff', 'HB staff'), ('deposit', 'HB deposit (KES)'), ('actual_date', 'Actual visit date'), ('actual_officer', 'Recorded officer'), ('status', 'Visit status'), ('comments', 'Visit comments')]
COLLECTION = IDENTITY + [('balance', 'Balance'), ('target', 'Targeted'), ('collected', 'Collected')]
MONEY = {'balance', 'target', 'collected', 'deposit'}


@lru_cache(maxsize=1)
def logo():
    book = load_workbook(TEMPLATE)
    return 'data:image/png;base64,' + base64.b64encode(book.worksheets[0]._images[0]._data()).decode('ascii')


def hub(rows):
    return ', '.join(sorted({row.get('county', '').strip().upper() for row in rows if row.get('county', '').strip()}))


def filename(fca, kind):
    mode = {'planned': 'Planned', 'ongoing': 'Ongoing', 'closed': 'After_Visit'}[fca.status]
    return f'JBL_FCA_Form_{fca.reference.removeprefix("FCA-")}_{display_date(fca.visit_date)}_{mode}.{kind}'


def timestamp(value):
    if '/' in value:
        parsed = datetime.strptime(value, '%d/%m/%Y %H:%M')
        return f'{display_date(parsed.date())} {parsed:%H:%M}'
    return value


def _visit_date(value, recorded_at):
    day = date.fromisoformat(value)
    text = display_date(day)
    try:
        captured = timezone.localtime(datetime.fromisoformat(recorded_at or ''), ZoneInfo('Africa/Nairobi'))
    except (ValueError, TypeError, OverflowError):
        return text
    stamp = f'{captured:%H:%M}' if captured.date() == day else f'{display_date(captured.date())} {captured:%H:%M}'
    return f'{text}\nLogged: {stamp}'


def _comment_parts(value):
    # Continuation rows keep long visit notes inside Excel/PDF printable row bounds.
    parts, start, breaks = [], 0, 0
    for index, char in enumerate(value):
        if index - start >= 200 or breaks >= 8:
            end = index
            if index - start >= 200:
                boundary = value.rfind(' ', start + 100, index)
                if boundary != -1:
                    end = boundary + 1
            parts.append(value[start:end])
            start = end
            breaks = value[start:index].count('\n') + value[start:index].count('\r')
        if char in '\r\n':
            breaks += 1
    return parts + [value[start:]]


def report_context(report, reference='Preview'):
    report = {**report, 'prepared_by': display_name(report.get('prepared_by')),
              'officers': [display_name(name) for name in report.get('officers', [])]}
    sections = []
    for kind, label, columns, widths in [
        ('appraisal', 'Appraisal visits', APPRAISAL, [7, 30, 14, 16, 19.855, 24, 15, 18, 20, 16, 38]),
        ('collection', 'Collections', COLLECTION, [7, 37.711, 14, 16, 47.855, 17, 20, 13]),
    ]:
        sources = [row for row in report['rows'] if row['kind'] == kind]
        rows = []
        totals = {key: Decimal('0') for key, _ in columns if key in MONEY}
        present = set()
        for number, source in enumerate(sources, 1):
            values = []
            for key, _ in columns:
                value = source.get(key, '')
                if key == 'status' and source.get('pipeline'):
                    if source.get('other_visit'):
                        value = 'Visited on ' + source['other_visit']
                    if source['pipeline'] != source.get('status'):
                        value += '\nCurrent: ' + source['pipeline']
                if report.get('include_outcomes') is False and key in {'actual_date', 'actual_officer', 'status', 'comments', 'collected'}:
                    value = ''
                if key == 'actual_date' and value:
                    value = _visit_date(value, source.get('recorded_at'))
                if key in MONEY and value not in ('', None):
                    totals[key] += Decimal(str(value))
                    present.add(key)
                    value = display_money(value)
                if key in {'name', 'hb_staff', 'actual_officer', 'location'}:
                    value = display_name(value)
                values.append(value or '')
            parts = _comment_parts(values[-1]) if kind == 'appraisal' else ['']
            for index, part in enumerate(parts):
                cells = list(values) if index == 0 else [''] * len(columns)
                if index:
                    cells[0] = f'{display_name(source.get("name"))} (continued)'
                if kind == 'appraisal':
                    cells[-1] = part
                rows.append(dict(number=number if index == 0 else '', values=cells, continued_note=len(parts) > 1))
        next_number = len(sources) + 1
        while len(rows) < 5:
            rows.append(dict(number=next_number, values=[''] * len(columns)))
            next_number += 1
        leading = 6 if kind == 'appraisal' else 4
        sections.append(dict(kind=kind, label=label, columns=columns, rows=rows, sources=sources,
            hub=hub(sources), leading=columns[:leading], grouped=columns[leading:],
            group_label='Visit outcome (to be completed by field officer)' if kind == 'appraisal' else 'Amounts (KES)',
            widths=[100 * width / sum(widths) for width in widths],
            totals=[display_money(totals[key]) if key in present else '' for key, _ in columns if key in MONEY]))
    return dict(report=report, reference=reference, visit_date=display_date(date.fromisoformat(report['visit_date'])),
                generated_at=timestamp(report.get('generated_at', '')), logo=logo(), sections=sections)


def html(report, reference='Preview'):
    return render_to_string('portal_fca/report.html', report_context(report, reference))


def _text(cell, value):
    cell.value = str(value or '')
    cell.data_type = 's'
    cell.number_format = '@'


def excel(report, reference):
    book = load_workbook(TEMPLATE)
    context = report_context(report, reference)
    for section in context['sections']:
        sheet = book[section['label']]
        extra = len(section['rows']) - 5
        if extra:
            merges = [copy(area) for area in sheet.merged_cells.ranges if area.min_row >= 19]
            dimensions = {index: copy(dim) for index, dim in sheet.row_dimensions.items() if index >= 19}
            for area in merges:
                sheet.unmerge_cells(str(area))
            sheet.insert_rows(19, extra)
            for index in list(sheet.row_dimensions):
                if index >= 19:
                    del sheet.row_dimensions[index]
            for index, dim in dimensions.items():
                dim.index = index + extra
                sheet.row_dimensions[index + extra] = dim
            for area in merges:
                area.shift(row_shift=extra)
                sheet.merge_cells(str(area))
        for index, row in enumerate(section['rows'], 14):
            height = 28
            for column in range(2, sheet.max_column + 1):
                cell, sample = sheet.cell(index, column), sheet.cell(14, column)
                cell._style = copy(sample._style)
                cell.alignment = copy(sample.alignment)
            sheet.cell(index, 3, row['number'])
            for column, ((key, _), value) in enumerate(zip(section['columns'], row['values']), 4):
                cell = sheet.cell(index, column)
                if key in MONEY:
                    cell.value = Decimal(value.replace(',', '')) if value else None
                    cell.number_format = money_number_format(cell.value) if cell.value is not None else '#,##0'
                else:
                    _text(cell, value)
                width = sheet.column_dimensions[get_column_letter(column)].width - 2
                if key == 'comments' and row.get('continued_note'):
                    width /= 2
                lines = sum(max(1, math.ceil(len(line) / max(1, width))) for line in str(value).splitlines())
                height = max(height, lines * 14)
            sheet.row_dimensions[index].height = min(409, height)
        end, total = 18 + extra, 19 + extra
        for column, (key, _) in enumerate(section['columns'], 4):
            if key in MONEY:
                letter = get_column_letter(column)
                sheet.cell(total, column, f'=IF(COUNT({letter}14:{letter}{end})=0,"",SUM({letter}14:{letter}{end}))')
                shown_total = section['totals'][[k for k, _ in section['columns'] if k in MONEY].index(key)]
                sheet.cell(total, column).number_format = money_number_format(shown_total.replace(',', '') or 0)
        _text(sheet['E8'], reference)
        _text(sheet['E9'], context['report']['prepared_by'])
        _text(sheet['M8' if section['kind'] == 'appraisal' else 'I8'], context['visit_date'])
        _text(sheet['M9' if section['kind'] == 'appraisal' else 'I9'], section['hub'])
        hub_cell = sheet['M9' if section['kind'] == 'appraisal' else 'I9']
        hub_cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        sheet.row_dimensions[9].height = max(22, math.ceil(len(section['hub']) / 32) * 14)
        officer_row = 21 + extra
        sheet.unmerge_cells(f'E{officer_row}:F{officer_row}')
        last = 'M' if section['kind'] == 'appraisal' else 'J'
        sheet.merge_cells(f'E{officer_row}:{last}{officer_row}')
        names = ', '.join(context['report']['officers'])
        _text(sheet.cell(officer_row, 5), names)
        sheet.cell(officer_row, 5).alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
        sheet.row_dimensions[officer_row].height = max(26, math.ceil(len(names) / 110) * 15)
        if report.get('approval'):
            _text(sheet.cell(officer_row + 2, 5), report['approval']['name'])
        generated_row = (25 if section['kind'] == 'appraisal' else 26) + extra
        _text(sheet.cell(generated_row, 13 if section['kind'] == 'appraisal' else 10), context['generated_at'])
        sheet.print_area = f'B1:{"N" if section["kind"] == "appraisal" else "K"}{generated_row}'
        sheet.freeze_panes = 'G14'
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def pdf(report, reference):
    from weasyprint import HTML
    style = '@page {size:A4 landscape;margin:12mm 10mm} body {margin:0}'
    style += (Path(__file__).parent / 'static' / 'portal_fca' / 'report.css').read_text(encoding='utf-8')
    def resource(url, *args, **kwargs):
        if url == logo():
            return dict(string=base64.b64decode(url.split(',', 1)[1]), mime_type='image/png')
        raise ValueError('FCA reports contain no external resources.')
    return HTML(string='<style>' + style + '</style>' + html(report, reference), url_fetcher=resource).write_pdf()
