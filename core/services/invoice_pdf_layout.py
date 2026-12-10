"""Recover the printed HB field layout when PDF text objects are reordered."""
from contextlib import closing
import re


def _positioned_rows(textpage):
    if textpage.count_chars() > 20_000:
        return []
    chars = []
    for index in range(textpage.count_chars()):
        value = textpage.get_text_range(index, 1)
        if value.strip():
            chars.append((*textpage.get_charbox(index, loose=True), value))
    rows = []
    for char in sorted(chars, key=lambda item: (-(item[1] + item[3]) / 2, item[0])):
        middle = (char[1] + char[3]) / 2
        row = next((row for row in reversed(rows[-2:]) if abs(row[0] - middle) < 3), None)
        if row is None:
            row = [middle, []]
            rows.append(row)
        row[1].append(char)
    result = []
    for middle, chars in rows:
        fragments = []
        previous_right = None
        for left, bottom, right, top, value in sorted(chars):
            gap = left - previous_right if previous_right is not None else None
            if gap is None or gap > max(8, top - bottom):
                fragments.append({'left': left, 'right': right, 'text': '', 'ambiguous': False})
            elif gap > (top - bottom) * .15:
                fragments[-1]['text'] += ' '
            elif gap < -max(.5, (top - bottom) * .1):
                fragments[-1]['ambiguous'] = True
            fragments[-1]['text'] += value
            fragments[-1]['right'] = right
            previous_right = right
        result.append((middle, fragments))
    return result


def _single(values):
    distinct = set(values)
    return next(iter(distinct)) if len(distinct) == 1 else ''


def invoice_page_layout_text(pdf_bytes, page_index):
    """Return label-bound text, or no result when the printed fields are ambiguous."""
    import pypdfium2 as pdfium

    try:
        with pdfium.PdfDocument(pdf_bytes) as document:
            with closing(document[page_index]) as page, closing(page.get_textpage()) as textpage:
                source = re.sub(r'\s+', ' ', textpage.get_text_bounded()).upper()
                if 'HOMEBIOGAS VENTURES LIMITED' not in source:
                    return ''
                rows = _positioned_rows(textpage)
    except (pdfium.PdfiumError, ValueError):
        return ''

    anchors = [(middle, fragment) for middle, fragments in rows for fragment in fragments]
    bills = [(middle, fragment) for middle, fragment in anchors
             if fragment['text'].upper() == 'BILL TO']
    descriptions = [middle for middle, fragment in anchors if fragment['text'].upper() == 'DESCRIPTION']
    if len(bills) != 1 or len(descriptions) != 1:
        return ''
    bill_y, bill = bills[0]
    description_y = descriptions[0]
    if bill['ambiguous'] or bill_y <= description_y:
        return ''

    labels = ('INVOICE', 'DATE', 'SUBTOTAL', 'DISCOUNT', 'TOTAL', 'PAYMENT', 'BALANCE DUE')
    pairs = {label: [] for label in labels}
    invoice_columns = []
    for middle, fragments in rows:
        for index, fragment in enumerate(fragments):
            label = fragment['text'].upper()
            if label not in pairs or index + 1 == len(fragments):
                continue
            following = fragments[index + 1:]
            if fragment['ambiguous'] or any(item['ambiguous'] for item in following):
                return ''
            value = ' '.join(item['text'] for item in following)
            if label == 'INVOICE':
                if not re.fullmatch(r'[A-Z0-9][A-Z0-9/_-]*', value, re.I) or not re.search(r'\d', value):
                    continue
                invoice_columns.append(fragment['left'])
            elif label == 'DATE':
                if not re.fullmatch(r'\d{1,2}[/-]\d{1,2}[/-]\d{4}', value):
                    continue
            elif not re.fullmatch(r'(?:KES\s*)?-?\d[\d,]*(?:\.\d{1,2})?', value, re.I):
                continue
            pairs[label].append(value)
    if any(len(set(values)) > 1 for values in pairs.values()):
        return ''
    values = {label: _single(candidates) for label, candidates in pairs.items()}
    if not all(values[label] for label in ('INVOICE', 'DATE', 'SUBTOTAL', 'TOTAL', 'PAYMENT', 'BALANCE DUE')):
        return ''

    right_edge = min(invoice_columns)
    customer = []
    for middle, fragments in rows:
        if description_y + 3 < middle < bill_y - 3:
            left = [item for item in fragments
                    if bill['left'] - 2 <= item['left'] and item['right'] < right_edge - 2]
            if any(item['ambiguous'] for item in left):
                return ''
            if left:
                customer.append(' '.join(item['text'] for item in left))
    if not customer:
        return ''

    serials = []
    for middle, fragments in rows:
        for index, fragment in enumerate(fragments):
            if fragment['text'].upper() != 'SERIAL NUMBER' or index + 1 == len(fragments):
                continue
            column_end = fragments[index + 1]['left']
            summary_top = max(y for y, item in anchors if item['text'].upper() == 'SUBTOTAL')
            for y, item in anchors:
                if (summary_top + 3 < y < middle - 3
                        and fragment['left'] - 2 <= item['left'] and item['right'] < column_end - 2):
                    if not item['ambiguous']:
                        serials.append(item['text'])
    serial = _single(serials)
    return '\n'.join([
        'HOMEBIOGAS VENTURES LIMITED', 'BILL TO', *customer, 'DESCRIPTION',
        *(f'{label} {value}' for label, value in values.items() if value),
        *([f'SERIAL NUMBER {serial}'] if serial else []),
    ])
