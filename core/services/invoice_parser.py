import re
import logging
import hashlib
import uuid
import json
import subprocess
import sys
from datetime import timedelta
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from pypdf import PdfReader
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.db.models import Count, Q

from core.models import (
    InvoiceUploadBatch,
    JawabuFarmerMaster,
    ParsedInvoice,
    ParsedInvoiceEvent,
    RequisitionBatch,
)
from core.services.portal_publication import reserve_farmer_publication
from core.services.workflow_transitions import next_workflow_revision
from core.services.identifiers import normalize_kenyan_phone, normalize_national_id

logger = logging.getLogger(__name__)


class InvoiceUploadStorageError(RuntimeError):
    pass


class InvoiceDuplicateUploadError(ValueError):
    """The same PDF is already retained in this group's invoice history."""

    def __init__(self, batch: InvoiceUploadBatch):
        self.batch = batch
        super().__init__(f'This PDF was already uploaded as {batch.original_filename or "an invoice file"}.')


class InvoiceUploadRequestConflictError(ValueError):
    """An idempotency key was reused for different upload contents."""


class InvoiceMatchEligibilityError(ValueError):
    """A safe, stable business error raised before invoice data is applied."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.status = 409


def official_requisition_eligibility(
    farmer: JawabuFarmerMaster,
    *,
    lock: bool = False,
) -> dict:
    """Prove that *farmer* belongs to one finalized immutable requisition.

    A manually populated order number is not sufficient.  Invoice matching is
    allowed only when the order workbook was finalized and the farmer UUID is
    part of that exact immutable membership snapshot.
    """
    order_number = str(farmer.order_number or '').strip()
    if not order_number or not farmer.requisition_date:
        return {
            'eligible': False,
            'code': 'invoice_client_not_requisitioned',
            'message': 'This client has no finalized requisition/order and cannot receive an invoice yet.',
            'order_number': order_number,
        }
    from requisitions.services import order_for_farmer
    requisition = order_for_farmer(farmer, lock=lock)
    if (
        requisition is None
        or requisition.status == 'cancelled'
        or requisition.version < 1
        or requisition.finalized_at is None
        or not requisition.file_content
        or not str(requisition.content_checksum or '').strip()
    ):
        return {
            'eligible': False,
            'code': 'invoice_client_not_requisitioned',
            'message': 'This client has no finalized requisition/order and cannot receive an invoice yet.',
            'order_number': order_number,
        }
    member_ids = {str(value) for value in (requisition.farmer_ids or []) if value}
    if (
        str(farmer.pk) not in member_ids
        or requisition.order_number != order_number
        or requisition.requisition_date != farmer.requisition_date
    ):
        return {
            'eligible': False,
            'code': 'invoice_requisition_mismatch',
            'message': 'This client does not match the finalized requisition membership. Repair the order before matching an invoice.',
            'order_number': order_number,
        }
    from requisitions.services import signed_order
    if not signed_order(requisition):
        return {
            'eligible': False, 'code': 'invoice_order_unsigned',
            'message': 'Order needs signed copy before an invoice can be linked or payment prepared.',
            'order_number': order_number, 'requisition_batch_id': str(requisition.pk),
        }
    return {
        'eligible': True,
        'code': '',
        'message': '',
        'order_number': order_number,
        'requisition_batch_id': str(requisition.pk),
    }


def require_official_requisition(
    farmer: JawabuFarmerMaster,
    *,
    lock: bool = False,
) -> dict:
    result = official_requisition_eligibility(farmer, lock=lock)
    if not result['eligible']:
        raise InvoiceMatchEligibilityError(result['code'], result['message'])
    return result


def record_invoice_match_result(batch: InvoiceUploadBatch, result: dict) -> InvoiceUploadBatch:
    """Apply order-specific matching output to the stored invoice upload batch."""
    results = result.get('results') or []
    by_invoice_no = {
        str(item.get('invoice_no') or '').strip(): item
        for item in results
        if str(item.get('invoice_no') or '').strip()
    }
    farmer_ids = {
        str(item.get('matched_farmer_id') or '').strip()
        for item in results
        if item.get('matched_farmer_id')
    }
    farmers_by_id = {
        str(farmer.id): farmer
        for farmer in JawabuFarmerMaster.objects.filter(id__in=farmer_ids)
    }

    matched_count = 0
    review_count = 0
    for parsed in batch.invoices.all():
        item = by_invoice_no.get(parsed.invoice_no)
        if not item:
            continue
        status = str(item.get('status') or '').lower()
        event_action = 'note'
        if status == 'matched':
            proposed_farmer = farmers_by_id.get(str(item.get('matched_farmer_id') or '').strip())
            eligibility = official_requisition_eligibility(proposed_farmer) if proposed_farmer else {
                'eligible': False,
                'message': 'The matched client record was not found.',
            }
            if eligibility['eligible']:
                matched_count += 1
                parsed.status = 'matched'
                parsed.matched_farmer = proposed_farmer
                parsed.matched_order_number = eligibility['order_number']
                parsed.review_notes = ''
                event_action = 'matched'
            else:
                review_count += 1
                parsed.status = 'unmatched'
                parsed.matched_farmer = None
                parsed.matched_order_number = ''
                parsed.review_notes = eligibility['message']
        elif status == 'ambiguous':
            review_count += 1
            parsed.status = 'ambiguous'
            parsed.review_notes = str(item.get('reason') or '').strip()
        else:
            parsed.status = 'unmatched'
            parsed.review_notes = str(item.get('reason') or '').strip()
        parsed.save(update_fields=[
            'status', 'matched_farmer', 'matched_order_number', 'review_notes', 'updated_at',
        ])
        if parsed.status == 'matched' and parsed.matched_farmer_id:
            with transaction.atomic():
                farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=parsed.matched_farmer_id)
                if farmer.invoice_number == parsed.invoice_no:
                    from hb_operations.services import apply_invoice_serial
                    apply_invoice_serial(farmer, parsed)
            from core.services.invoice_identity import ensure_identity_review
            ensure_identity_review(parsed, parsed.matched_farmer)
        record_invoice_event(
            parsed,
            event_action,
            actor=str(batch.uploaded_by or 'system'),
            note=parsed.review_notes,
            metadata={
                'source': 'order_invoice_upload',
                'order_number': result.get('order_number') or parsed.matched_order_number,
                'matched_farmer_id': str(parsed.matched_farmer_id or ''),
            },
        )

    total = batch.invoices.count()
    unmatched_count = max(0, total - matched_count)
    batch.matched_count = matched_count
    batch.unmatched_count = unmatched_count
    if total and matched_count == total:
        batch.status = 'matched'
    elif matched_count:
        batch.status = 'partially_matched'
    elif review_count:
        batch.status = 'needs_review'
    else:
        batch.status = 'parsed' if total else 'needs_review'
    batch.metadata = {
        **(batch.metadata or {}),
        'last_match_result': {
            'order_number': result.get('order_number', ''),
            'ok': bool(result.get('ok')),
            'matched_count': matched_count,
            'review_count': review_count,
            'unmatched_count': unmatched_count,
        },
    }
    batch.save(update_fields=['matched_count', 'unmatched_count', 'status', 'metadata', 'updated_at'])
    return batch


def record_invoice_event(
    invoice: ParsedInvoice,
    action: str,
    *,
    actor: str = '',
    note: str = '',
    metadata: dict | None = None,
) -> ParsedInvoiceEvent:
    """Append a reconciliation event without changing invoice state."""
    return ParsedInvoiceEvent.objects.create(
        invoice=invoice,
        action=action,
        actor=str(actor or '').strip(),
        note=str(note or '').strip(),
        metadata=metadata or {},
    )


AMOUNT_RE = re.compile(r"^(?:KES\s*)?-?\d[\d,]*(?:\.\d{2})$")
PHONE_RE = re.compile(r"(?<![\d+])(?:\+?254(?:[\s()-]*0)?|00254(?:[\s()-]*0)?|005|0)[\s()-]*[17](?:[\s()-]*\d){8}(?!\d)")

def clean_amount(val: str) -> Decimal | None:
    if val is None or val == '':
        return None
    try:
        cleaned = re.sub(r'[^\d.-]', '', str(val).replace("KES", ""))
        if not cleaned:
            return None
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def clean_discount_amount(val: str) -> Decimal | None:
    parsed = clean_amount(val)
    return abs(parsed) if parsed is not None else None


def _decimal_or_none(value) -> Decimal | None:
    if value is None or value == '':
        return None
    if isinstance(value, Decimal):
        return value
    return clean_amount(str(value))


def _positive_amount_text(val: str) -> str:
    parsed = clean_discount_amount(val)
    return str(parsed) if parsed is not None else ''

def parse_invoice_date(date_str: str) -> date | None:
    if not date_str:
        return None
    cleaned = date_str.strip().replace('/', '-').replace(' ', '-')
    for fmt in ('%d-%b-%Y', '%d-%B-%Y', '%d-%m-%Y', '%Y-%m-%d', '%m-%d-%Y'):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            pass
    return None


# Some HomeBiogas invoice layouts append an order reference to the Bill To
# identity or the invoice number, for example ``INVOICE 10031 · Order 076``.
# Keep that reference separate: an eight-digit order number must never be
# mistaken for the customer's national ID.
ORDER_REFERENCE_RE = re.compile(
    r'\bORDER\b(?:\s+(?:NO\.?|NUMBER)(?=\s|[:#-]|$))?\s*(?:[:#-]\s*)?'
    r'([A-Z0-9][A-Z0-9/_-]{0,127})',
    flags=re.IGNORECASE,
)


def _strip_order_reference(value: str) -> str:
    """Remove a labelled order reference without touching ordinary text."""
    return ORDER_REFERENCE_RE.sub(' ', value or '')


def _extract_order_reference(lines) -> str:
    """Return the first labelled order reference near invoice identity fields."""
    for line in lines:
        match = ORDER_REFERENCE_RE.search(line or '')
        if match:
            reference = match.group(1).strip('.,;:')
            if reference.upper() not in {'NO', 'NUMBER'}:
                return reference
    return ''


def order_reference_mismatch(order_reference: str, expected_order_number: str) -> dict | None:
    """Describe a printed-order discrepancy without changing match eligibility.

    Printed order numbers are useful review evidence, but the exact finalized
    requisition membership and customer identity rules remain authoritative.
    Leading zeroes and an omitted HB/ECO prefix are presentation differences.
    Two explicitly different partner prefixes remain a discrepancy.
    """
    printed = str(order_reference or '').strip()
    expected = str(expected_order_number or '').strip()
    if not printed or not expected:
        return None

    def comparable(value: str) -> tuple[str | None, str]:
        compact = re.sub(r'\s+', '', value).upper()
        match = re.fullmatch(r'(?:(HB|ECO)-)?([0-9]+)', compact)
        return (match[1], match[2].lstrip('0') or '0') if match else (None, compact)

    printed_partner, printed_number = comparable(printed)
    expected_partner, expected_number = comparable(expected)
    if printed_number == expected_number and (
        not printed_partner or not expected_partner or printed_partner == expected_partner
    ):
        return None
    return {
        'printed_order_reference': printed,
        'expected_order_number': expected,
        'message': (
            f'Invoice shows Order {printed}, but this case is in Order {expected}. '
            'Check the printed order number; matching is not blocked.'
        ),
    }


def _normalize_invoice_text(text: str) -> str:
    """Normalize PDF text where pypdf glues invoice labels to nearby values."""
    normalized = text or ''
    normalized = re.sub(r'(Page\s+\d+\s+of\s+\d+)(?=\S)', r'\1\n', normalized, flags=re.IGNORECASE)
    markers = [
        r'BILL TO',
        r'INVOICE\s+[A-Z0-9-]+',
        r'DATE\s+\d{1,2}[/-]\d{1,2}[/-]\d{2,4}',
        r'TERMS\b',
        r'DUE DATE\b',
        r'DESCRIPTION\b',
        r'SERIAL NUMBER\b',
        r'SUBTOTAL\b',
        r'DISCOUNT\b',
        r'\bTOTAL\s+(?:KES\s*)?-?\d',
        r'PAYMENT\b',
        r'BALANCE DUE\b',
    ]
    for marker in markers:
        normalized = re.sub(rf'(?<!^)(?<!\n)({marker})', r'\n\1', normalized, flags=re.IGNORECASE)
    normalized = re.sub(r'\bBILL TO\b\s*', 'BILL TO\n', normalized, flags=re.IGNORECASE)
    return normalized

def _non_empty_lines(text):
    return [line.strip() for line in text.splitlines() if line.strip()]

def _index(lines, label):
    try:
        return lines.index(label)
    except ValueError:
        return -1

def _index_after(lines, label, start_index):
    if start_index < 0:
        return _index(lines, label)
    try:
        return lines.index(label, start_index + 1)
    except ValueError:
        return -1

def _line_after(lines, index, offset):
    target = index + offset
    if index < 0 or target >= len(lines):
        return ""
    return lines[target]

def _first_match(lines, pattern):
    for line in lines:
        match = pattern.search(line)
        if match:
            return match.group(0)
    return ""

def _customer_id(bill_to_lines):
    for line in bill_to_lines[1:]:
        identity_line = _strip_order_reference(line).strip()
        if re.fullmatch(r"\d{7,9}", identity_line):
            return identity_line
    for line in bill_to_lines:
        for match in re.finditer(r"\b\d{7,9}\b", _strip_order_reference(line)):
            return match.group(0)
    return ""


def _clean_customer_name(value: str, customer_phone: str = '', customer_id: str = '') -> str:
    name = _strip_order_reference(value)
    if customer_phone:
        name = name.replace(customer_phone, ' ')
    if customer_id:
        name = re.sub(rf'\[\s*{re.escape(customer_id)}\s*\]', ' ', name)
        name = re.sub(rf'\b{re.escape(customer_id)}\b', ' ', name)
    name = re.sub(r'\bKenya\b', ' ', name, flags=re.IGNORECASE)
    name = re.sub(r'\s+', ' ', name).strip(' -,:')
    return name


def _clean_invoice_number(value: str) -> str:
    """Keep the invoice token when an adjacent labelled order is present."""
    cleaned = _strip_order_reference(value).strip(' -,:')
    return cleaned.split()[0] if cleaned else ''

def _amount_lines(lines, start, end=None):
    if start < 0:
        return []
    end = len(lines) if end is None or end < 0 else end
    return [line for line in lines[start:end] if AMOUNT_RE.match(line)]

def _line_amounts(lines, amount_index, subtotal_index, payment_index, balance_index):
    end_candidates = [index for index in [subtotal_index, payment_index, balance_index] if index > amount_index]
    end = min(end_candidates) if end_candidates else None
    values = _amount_lines(lines, amount_index + 1, end)
    rate = values[0] if len(values) >= 1 else ""
    line_amount = values[1] if len(values) >= 2 else rate
    return rate, line_amount

def _value_after_label(lines, label):
    """Return the first amount on the line immediately following *label*."""
    idx = _index(lines, label)
    if idx < 0:
        return ""
    # Look up to 3 lines ahead for the first amount value
    for offset in range(1, 4):
        target = idx + offset
        if target >= len(lines):
            break
        if AMOUNT_RE.match(lines[target]):
            return lines[target]
        # Stop early if we hit another known label
        if lines[target].isupper() and len(lines[target]) > 2:
            break
    return ""

def _summary_amounts(lines, payment_index, balance_index):
    """
    Extract subtotal, discount, total, and payment from invoice lines.
    Supports two layout styles:
      1. All 4 amounts packed consecutively between PAYMENT and BALANCE DUE.
      2. Each amount on the line after its own label keyword.
    """
    if payment_index < 0 or balance_index < 0 or payment_index >= balance_index:
        return "", "", "", ""
    values = _amount_lines(lines, payment_index + 1, balance_index)
    if len(values) >= 4:
        # Packed layout: subtotal, discount, total, payment
        return values[0], values[1], values[2], values[3]
    if len(values) == 1:
        # Only payment is between the two headings — read total/discount by label
        total = _value_after_label(lines, "TOTAL")
        discount = _value_after_label(lines, "DISCOUNT")
        subtotal = _value_after_label(lines, "SUBTOTAL")
        payment = values[0]
        return subtotal, discount, total, payment
    return "", "", "", ""


def _payment_near_balance(lines, payment_index, balance_index):
    if payment_index >= 0 and payment_index < balance_index:
        values = _amount_lines(lines, balance_index + 1, balance_index + 4)
        if len(values) >= 2 and not values[0].upper().startswith("KES"):
            return values[0]
    values = _amount_lines(lines, max(0, balance_index - 2), balance_index)
    return values[-1] if values else ""

def _balance_due(lines, balance_index):
    values = _amount_lines(lines, balance_index + 1, balance_index + 4)
    return values[-1] if values else ""

def _bill_to_end_index(lines, bill_to_index, description_index, serial_index, due_date_index):
    candidates = [
        _index_after(lines, "INVOICE", bill_to_index),
        description_index,
        serial_index,
        _index_after(lines, "DATE", bill_to_index),
        due_date_index,
    ]
    candidates = [index for index in candidates if index > bill_to_index]
    return min(candidates) if candidates else description_index

def _index_startswith(lines, prefix):
    """Find the index of the first line that starts with *prefix* (case-insensitive)."""
    up = prefix.upper()
    for i, l in enumerate(lines):
        if l.upper().startswith(up):
            return i
    return -1


def _extract_inline(lines, prefix):
    """
    Find the first line starting with *prefix* and return the value
    portion after the prefix.  E.g. 'INVOICE 9505' → '9505'.
    Handles both 'LABEL value' (same line) and 'LABEL' followed by
    value-on-next-line formats.
    """
    idx = _index_startswith(lines, prefix)
    if idx < 0:
        return ''
    line = lines[idx]
    remainder = line[len(prefix):].strip().lstrip(':').strip()
    if remainder:
        return remainder
    # Value is on the next line
    if idx + 1 < len(lines):
        return lines[idx + 1]
    return ''


def _extract_amount_inline(lines, prefix):
    """
    Extract a numeric amount from a line that has the label and value
    on the same line, e.g. 'SUBTOTAL 54,000.00' -> '54,000.00'.
    Handles labels at the start or embedded in the line, plus optional KES.
    """
    val = _extract_inline(lines, prefix)
    val = re.sub(r'^KES\s*', '', val.strip(), flags=re.IGNORECASE).strip()
    if re.match(r'^-?\d[\d,]*(\.\d{2})?$', val):
        return val

    label = re.escape(prefix.strip())
    pattern = re.compile(
        rf'\b{label}\b\s*(?:KES\s*)?(-?\d[\d,]*(?:\.\d{{2}})?)',
        flags=re.IGNORECASE,
    )
    for line in lines:
        match = pattern.search(line)
        if match:
            return match.group(1)
    return ''


def _invoice_segments_from_text(text: str):
    """
    Split the full PDF text into per-invoice segments.
    Each invoice starts with 'Page 1 of 1' in the real format.
    """
    parts = re.split(r'Page\s+1\s+of\s+1', text, flags=re.IGNORECASE)
    return [p for p in parts if 'BILL TO' in p.upper() and 'BALANCE DUE' in p.upper()]


def extract_serial_number(text: str) -> str:
    """Read labelled serials; ambiguity and image-only invoices remain unresolved."""
    lines = _non_empty_lines(_normalize_invoice_text(text))
    candidates = set()
    for index, line in enumerate(lines):
        match = re.fullmatch(r'(?:SERIAL\s*(?:NUMBER|NO\.?)|S/N)\s*[:#-]?\s*(.*)', line, re.I)
        if match:
            value = match.group(1).strip() or (lines[index + 1].strip() if index + 1 < len(lines) else '')
            if re.match(r'^QTY\s+RATE\s+AMOUNT\b', value, re.I):
                table = '\n'.join([match.group(1), *lines[index + 1:]])
                table = re.split(r'\b(?:SUBTOTAL|DISCOUNT|BALANCE DUE|PAYMENT)\b', table, maxsplit=1, flags=re.I)[0]
                money = r'(?:KES\s*)?[0-9,]+\.\d{2}'
                for row in re.finditer(rf'\b([A-Za-z0-9][A-Za-z0-9./_-]{{0,127}})\s+\d+\s+{money}\s+{money}(?=\s|$)', table):
                    if re.search(r'\d', row.group(1)):
                        candidates.add(row.group(1))
                continue
            if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9./_-]{0,127}', value) and value.upper() not in {'DESCRIPTION', 'AMOUNT', 'SUBTOTAL', 'TOTAL', 'DATE', 'PAYMENT', 'QTY', 'QUANTITY'}:
                candidates.add(value)
    return next(iter(candidates)) if len(candidates) == 1 else ''


def parse_invoice_text(text: str, page_number: int) -> dict | None:
    """
    Parse a single invoice page text.

    Supports two layout styles:
      1. **Inline** (real PDF): label and value on the same line
         e.g. 'INVOICE 9505', 'DATE 16/03/2026', 'SUBTOTAL 54,000.00'
      2. **Stacked** (mock/test format): label on one line, value on the next
         e.g. 'DUE DATE\\nINV-2026-999\\n15-Jun-2026'
    """
    text = _normalize_invoice_text(text)
    upper_text = text.upper()
    if 'HOMEBIOGAS VENTURES LIMITED' not in upper_text or 'BILL TO' not in upper_text:
        return None

    lines = _non_empty_lines(text)

    # ── Customer block ────────────────────────────────────────────────────────
    bill_to_index = _index(lines, 'BILL TO')
    if bill_to_index < 0:
        return None

    # End of customer block: first line that starts with INVOICE, DATE, TERMS,
    # DUE DATE, DESCRIPTION, or SERIAL NUMBER (whichever comes first after BILL TO)
    STOP_PREFIXES = ('INVOICE ', 'DATE ', 'TERMS', 'DUE DATE', 'DESCRIPTION', 'SERIAL NUMBER')
    bill_to_end = len(lines)
    for i in range(bill_to_index + 1, len(lines)):
        if any(lines[i].upper().startswith(p) for p in STOP_PREFIXES):
            bill_to_end = i
            break
    bill_to_lines = lines[bill_to_index + 1: bill_to_end]

    customer_name = bill_to_lines[0].strip() if bill_to_lines else ''
    customer_phone = _first_match(bill_to_lines, PHONE_RE)
    customer_id = _customer_id(bill_to_lines)
    customer_name = _clean_customer_name(customer_name, customer_phone, customer_id)

    # ── Invoice metadata ──────────────────────────────────────────────────────
    # Real format:  'INVOICE 9505'  and  'DATE 16/03/2026'
    # Stacked fmt:  standalone 'DUE DATE', then 'INV-2026-999', then '15-Jun-2026'
    invoice_no = _extract_inline(lines, 'INVOICE ')   # 'INVOICE 9505' → '9505'
    invoice_date_raw = _extract_inline(lines, 'DATE ') # 'DATE 16/03/2026' → '16/03/2026'

    invoice_no = _clean_invoice_number(invoice_no)
    if not invoice_no or not invoice_date_raw:
        # Stacked layout fallback
        due_date_index = _index(lines, 'DUE DATE')
        if due_date_index >= 0:
            invoice_no = invoice_no or _line_after(lines, due_date_index, 1)
            invoice_date_raw = invoice_date_raw or _line_after(lines, due_date_index, 2)

    invoice_no = _clean_invoice_number(invoice_no)
    # Retain the printed order reference for review. It does not override the
    # governed batch/order selected by the user for invoice matching.
    invoice_lines = [line for line in lines if line.upper().startswith('INVOICE ')]
    order_reference = _extract_order_reference([*bill_to_lines, *invoice_lines])

    # ── Monetary fields ───────────────────────────────────────────────────────
    # Real format:  'SUBTOTAL 54,000.00'  /  'DISCOUNT -3,000.00'  etc. (inline)
    # Stacked fmt:  standalone 'SUBTOTAL', value on next line

    subtotal  = _extract_amount_inline(lines, 'SUBTOTAL')
    discount  = _positive_amount_text(_extract_amount_inline(lines, 'DISCOUNT'))
    total     = _extract_amount_inline(lines, 'TOTAL')
    payment   = _extract_amount_inline(lines, 'PAYMENT')
    balance_due = _extract_amount_inline(lines, 'BALANCE DUE')

    amount_index = _index(lines, 'AMOUNT')
    subtotal_index = _index_startswith(lines, 'SUBTOTAL')
    payment_index = _index_startswith(lines, 'PAYMENT')
    balance_index = _index_startswith(lines, 'BALANCE DUE')
    _, line_amount = _line_amounts(lines, amount_index, subtotal_index, payment_index, balance_index)

    if not balance_due:
        # Stacked fallback
        balance_due_raw = _balance_due(lines, balance_index)
        balance_due = balance_due_raw

    invoice_amount = subtotal or line_amount or total

    # Validate: we need at least a customer name and an invoice number
    if not customer_name or not invoice_no:
        return None

    balance_verification = verify_balance_due(
        invoice_amount=invoice_amount,
        discount=discount,
        total_after_discount=total,
        payment=payment,
        balance_due=balance_due,
    )

    return {
        'page': page_number,
        'serial_number': extract_serial_number(text),
        'invoice_no': invoice_no,
        'order_reference': order_reference,
        'invoice_date': invoice_date_raw,
        'customer_name': customer_name,
        'customer_phone': customer_phone,
        'customer_id': customer_id,
        'invoice_amount': invoice_amount,
        'total_after_discount': total,
        'discount': discount,
        'payment': payment,
        'balance_due': balance_due,
        **balance_verification,
    }


def parse_invoice_pdf_bytes(pdf_bytes: bytes) -> tuple[list[dict], int]:
    """Isolate native PDF extraction from request workers with a hard deadline."""
    from core.services.invoice_processing_limits import MAX_PARSE_SECONDS
    try:
        result = subprocess.run(
            [sys.executable, '-m', 'scripts.invoice_pdf_worker'], input=pdf_bytes,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=MAX_PARSE_SECONDS,
            cwd=Path(__file__).resolve().parents[2], check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InvoiceFilePolicyError('This PDF took too long to read. Split it into smaller invoice files and retry.') from exc
    if result.returncode:
        raise InvoiceFilePolicyError('This invoice PDF could not be read. Check that it is unlocked, valid and no more than 200 pages.')
    payload = json.loads(result.stdout)
    policy_messages = {'one_invoice_per_file': INVOICE_FILE_POLICY_MESSAGE, 'no_invoice_found': NO_INVOICE_FOUND_MESSAGE}
    if payload.get('error') in policy_messages:
        raise InvoiceFilePolicyError(policy_messages[payload['error']], code=payload['error'])
    return payload['invoices'], payload['pages']


INVOICE_FILE_POLICY_MESSAGE = 'Upload one invoice per file. Separate merged invoices or repeated copies, then select the separate files together.'
NO_INVOICE_FOUND_MESSAGE = 'No HomeBiogas invoice was recognized. Upload a readable invoice PDF.'


class InvoiceFilePolicyError(ValueError):
    """Safe, structured worker error; never includes extracted customer text."""

    def __init__(self, message, *, code='one_invoice_per_file'):
        super().__init__(message)
        self.code = code


def _parse_invoice_pdf_bytes(pdf_bytes: bytes) -> tuple[list[dict], int]:
    """Accept one invoice, with only positively identified continuation pages."""
    reader = PdfReader(BytesIO(pdf_bytes))
    from core.services.invoice_processing_limits import MAX_PDF_PAGES
    if len(reader.pages) > MAX_PDF_PAGES:
        raise ValueError('Split this PDF into files of at most 200 pages.')
    invoices = []
    first_number = None
    total = len(reader.pages)
    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        starts = re.findall(r'\bBILL\s+TO\b', text, flags=re.IGNORECASE)
        markers = re.findall(r'\bPage\s+(\d+)\s+of\s+(\d+)\b', text, flags=re.IGNORECASE)
        if len(starts) > 1 or len(markers) > 1:
            raise InvoiceFilePolicyError(INVOICE_FILE_POLICY_MESSAGE)
        parsed = parse_invoice_text(text, page_number)
        layout_number = ''
        if parsed is None and len(starts) == 1:
            from core.services.invoice_pdf_layout import invoice_page_layout_text
            layout_text = invoice_page_layout_text(pdf_bytes, page_number - 1)
            if layout_text:
                parsed = parse_invoice_text(layout_text, page_number)
                if parsed:
                    layout_number = str(parsed['invoice_no']).upper()
        if total > 1:
            numbers = re.findall(r'\bINVOICE\s+([A-Z0-9-]+)', text, flags=re.IGNORECASE)
            number = layout_number or (numbers[0].upper() if len(numbers) == 1 else None)
            if markers != [(str(page_number), str(total))] or not number:
                raise InvoiceFilePolicyError(INVOICE_FILE_POLICY_MESSAGE)
            if first_number is None:
                first_number = number
            elif first_number != number:
                raise InvoiceFilePolicyError(INVOICE_FILE_POLICY_MESSAGE)
        if parsed:
            if invoices:
                # Repeated headers are allowed only on numbered continuations;
                # conflicting identities/financial summaries are not one invoice.
                for key in ('invoice_no', 'customer_id', 'customer_name', 'invoice_amount', 'total_after_discount', 'balance_due'):
                    if parsed.get(key) and invoices[0].get(key) and parsed[key] != invoices[0][key]:
                        raise InvoiceFilePolicyError(INVOICE_FILE_POLICY_MESSAGE)
            else:
                invoices.append(parsed)
        elif page_number == 1:
            raise InvoiceFilePolicyError(NO_INVOICE_FOUND_MESSAGE, code='no_invoice_found')
    if invoices:
        invoices[0]['page_numbers'] = list(range(1, total + 1))
    return invoices, total


def ingest_invoice_upload_batch(
    *,
    pdf_bytes: bytes,
    filename: str,
    content_type: str = 'application/pdf',
    uploaded_by: str = '',
    order_number: str = '',
    group_config=None,
    group_configuration=None,
    client_request_id: str = '',
) -> InvoiceUploadBatch:
    """
    Store an invoice PDF in Drive and create parsed invoice-pool records.

    This is intentionally not order-bound. Reconciliation to farmers/orders is a
    later workflow because invoice identity can differ from the borrower.
    """
    if not pdf_bytes:
        raise ValueError('Invoice PDF is empty.')
    from core.services.invoice_processing_limits import MAX_SOURCE_BYTES
    if len(pdf_bytes) > MAX_SOURCE_BYTES:
        raise ValueError('Invoice PDF exceeds 8 MB. Split it into smaller files.')
    safe_name = Path(filename or 'hb_invoices.pdf').name or 'hb_invoices.pdf'
    if not safe_name.lower().endswith('.pdf'):
        raise ValueError('Only PDF files are supported.')
    content_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    client_request_id = str(client_request_id or '').strip()[:128]
    resume_key = hashlib.sha256(client_request_id.encode()).hexdigest() if client_request_id else ''
    existing = None
    if client_request_id:
        existing = InvoiceUploadBatch.objects.filter(
            Q(client_request_id=client_request_id) | Q(**{f'metadata__resume_requests__{resume_key}': True}),
        ).first()
        if existing:
            if existing.group_configuration_id != getattr(group_configuration, 'pk', None):
                raise InvoiceUploadRequestConflictError('This upload request was already used in another invoice group.')
            if str(existing.order_number or '').strip() != str(order_number or '').strip():
                raise ValueError('This upload request ID was already used for another order.')
            if (existing.metadata or {}).get('invoice_rows_deleted'):
                raise InvoiceUploadRequestConflictError('This invoice upload was deleted. Start a new upload instead of retrying the old request.')
            if existing.content_sha256 and existing.content_sha256 != content_sha256:
                raise InvoiceUploadRequestConflictError('This upload request was already used for a different PDF. Select the intended file and retry.')
            if existing.status not in {'uploaded', 'parse_failed'}:
                return existing

    duplicate = InvoiceUploadBatch.objects.filter(
        group_configuration=group_configuration, content_sha256=content_sha256,
    ).first()
    if duplicate and (duplicate.metadata or {}).get('invoice_rows_deleted'):
        with transaction.atomic():
            duplicate = InvoiceUploadBatch.objects.select_for_update().get(pk=duplicate.pk)
            if not duplicate.invoices.exists() and not duplicate.payment_receipt_items.exists():
                duplicate.content_sha256 = ''
                duplicate.save(update_fields=['content_sha256', 'updated_at'])
                duplicate = None
    if duplicate and not (client_request_id and duplicate.client_request_id == client_request_id):
        if duplicate.status in {'uploaded', 'parse_failed'} and str(duplicate.order_number or '').strip() == str(order_number or '').strip():
            existing = duplicate
        else:
            raise InvoiceDuplicateUploadError(duplicate)

    received_at = timezone.now()
    try:
        with transaction.atomic():
            batch = existing if existing else InvoiceUploadBatch.objects.create(
                group_configuration=group_configuration,
                original_filename=safe_name,
                content_type=content_type or 'application/pdf',
                size=len(pdf_bytes),
                content_sha256=content_sha256,
                uploaded_by=uploaded_by,
                client_request_id=client_request_id,
                order_number=str(order_number or '').strip(),
                status='uploaded',
                metadata={'drive_upload_key': f'invoice-upload:{uuid.uuid4().hex}'},
            )
    except IntegrityError as exc:
        duplicate = InvoiceUploadBatch.objects.filter(
            group_configuration=group_configuration, content_sha256=content_sha256,
        ).first()
        if duplicate:
            raise InvoiceDuplicateUploadError(duplicate) from exc
        raise
    with transaction.atomic():
        batch = InvoiceUploadBatch.objects.select_for_update().get(pk=batch.pk)
        metadata = dict(batch.metadata or {})
        if existing and not batch.drive_file_id and not metadata.get('processing_token'):
            raise InvoiceUploadRequestConflictError('This older upload has no recovery checkpoint. Ask IT to reconcile its Drive file before retrying.')
        if metadata.get('processing_until') and metadata['processing_until'] > timezone.now().isoformat():
            raise InvoiceUploadRequestConflictError('This invoice file is still processing. Wait a moment, then retry the same file.')
        token = uuid.uuid4().hex
        resume_requests = dict(metadata.get('resume_requests') or {})
        if resume_key and batch.client_request_id != client_request_id:
            if resume_key not in resume_requests and len(resume_requests) >= 32:
                raise InvoiceUploadRequestConflictError('This upload has too many retry keys. Ask IT to reconcile it.')
            resume_requests[resume_key] = True
        metadata['resume_requests'] = resume_requests
        metadata.update(processing_token=token, processing_until=(timezone.now() + timedelta(minutes=3)).isoformat(),
                        processing_stage='parsing')
        batch.metadata = metadata
        batch.save(update_fields=['metadata', 'updated_at'])
    received_at = batch.created_at
    # Older unfinished uploads keep their original transport identity.
    upload_key = batch.metadata.get('drive_upload_key', '')
    if upload_key:
        safe_name = batch.original_filename
    # Validate before external storage or matching. The durable hash/attempt
    # lease remains the same on a retry; completed historical batches are untouched.
    try:
        invoices, total_pages = parse_invoice_pdf_bytes(pdf_bytes)
        if len(invoices) != 1:
            raise InvoiceFilePolicyError(INVOICE_FILE_POLICY_MESSAGE)
    except Exception as exc:
        batch.status = 'parse_failed'
        batch.error = str(exc)
        _finish_invoice_attempt(batch, token, failed=True)
        raise
    try:
        from core.services.order_approval import GoogleDriveMediaStorage
        from core.services.external_resilience import external_call_budget
        with external_call_budget(15):
            drive_file_id, drive_url = (batch.drive_file_id, batch.drive_url) if batch.drive_file_id else GoogleDriveMediaStorage().upload(
                pdf_bytes,
                filename=safe_name,
                mime_type=content_type or 'application/pdf',
                id_number='invoice_pool',
                received_at=received_at,
                group_config=group_config,
                workflow_key='Jawabu/Invoices',
                record_type='Order' if order_number else 'Unassigned',
                record_key=order_number or safe_name,
                attempt_budget=1, recover_uncertain=True,
                upload_key=upload_key,
            )
    except Exception as exc:
        batch.status = 'parse_failed'
        batch.error = 'Google Drive upload failed.'
        # Acceptance may be uncertain. Retain the hash and use the stable Drive
        # operation marker on retry instead of blindly creating another file.
        _finish_invoice_attempt(batch, token, failed=True)
        logger.error("Invoice PDF Drive upload failed: %s", exc, exc_info=True)
        raise InvoiceUploadStorageError(str(exc)) from exc

    batch.drive_file_id = drive_file_id
    batch.drive_url = drive_url
    with transaction.atomic():
        current = InvoiceUploadBatch.objects.select_for_update().get(pk=batch.pk)
        if current.metadata.get('processing_token') != token:
            raise InvoiceUploadRequestConflictError('A newer upload attempt is processing this invoice. Refresh its result.')
        batch.metadata = {**current.metadata, 'processing_stage': 'parsing'}
        batch.save(update_fields=['drive_file_id', 'drive_url', 'metadata', 'updated_at'])

    parsed_rows = []
    for inv in invoices:
        parsed_rows.append(ParsedInvoice(
            batch=batch,
            page=int(inv.get('page') or 0),
            invoice_no=str(inv.get('invoice_no') or '').strip(),
            invoice_date_raw=str(inv.get('invoice_date') or '').strip(),
            invoice_date=parse_invoice_date(str(inv.get('invoice_date') or '')),
            customer_name=str(inv.get('customer_name') or '').strip(),
            customer_id=str(inv.get('customer_id') or '').strip(),
            customer_phone=str(inv.get('customer_phone') or '').strip(),
            invoice_amount=_decimal_or_none(inv.get('invoice_amount')),
            total_after_discount=_decimal_or_none(inv.get('total_after_discount')),
            discount=clean_discount_amount(str(inv.get('discount') or '')),
            payment=_decimal_or_none(inv.get('payment')),
            balance_due=_decimal_or_none(inv.get('balance_due')),
            balance_due_check=str(inv.get('balance_due_check') or '').strip(),
            calculated_balance_due=_decimal_or_none(inv.get('calculated_balance_due')),
            balance_due_difference=_decimal_or_none(inv.get('balance_due_difference')),
            balance_due_check_basis=str(inv.get('balance_due_check_basis') or '').strip(),
            status='draft',
            raw_payload=inv,
        ))
    return _commit_invoice_parse(batch, parsed_rows, total_pages, uploaded_by, safe_name, drive_file_id, token)


def _finish_invoice_attempt(batch, token, *, failed=False):
    with transaction.atomic():
        current = InvoiceUploadBatch.objects.select_for_update().get(pk=batch.pk)
        if current.metadata.get('processing_token') != token:
            return
        current.metadata = {**current.metadata, 'processing_until': '', 'processing_stage': 'retry_needed' if failed else 'completed'}
        current.status = batch.status
        current.error = batch.error
        current.save(update_fields=['metadata', 'status', 'error', 'updated_at'])


@transaction.atomic
def _commit_invoice_parse(batch, parsed_rows, total_pages, uploaded_by, safe_name, drive_file_id, token):
    current = InvoiceUploadBatch.objects.select_for_update().get(pk=batch.pk)
    if current.metadata.get('processing_token') != token:
        raise InvoiceUploadRequestConflictError('A newer upload attempt is processing this invoice. Refresh its result.')
    batch = current
    if batch.invoices.exists():
        raise InvoiceUploadRequestConflictError('This invoice has existing partial results. Ask IT to reconcile them before retrying.')
    if parsed_rows:
        ParsedInvoice.objects.bulk_create(parsed_rows)
        ParsedInvoiceEvent.objects.bulk_create([
            ParsedInvoiceEvent(
                invoice=parsed,
                action='parsed',
                actor=str(uploaded_by or 'system'),
                note='Invoice parsed from uploaded PDF.',
                metadata={
                    'batch_id': str(batch.id),
                    'filename': safe_name,
                    'page': parsed.page,
                    'drive_file_id': drive_file_id,
                },
            )
            for parsed in parsed_rows
        ])

    batch.total_pages = total_pages
    batch.total_parsed = len(parsed_rows)
    batch.unmatched_count = len(parsed_rows)
    batch.status = 'awaiting_confirmation' if parsed_rows else 'needs_review'
    batch.error = ''
    if not parsed_rows:
        batch.error = 'No valid HomeBiogas invoices found in the PDF.'
    batch.save(update_fields=[
        'total_pages', 'total_parsed', 'unmatched_count', 'status', 'error', 'updated_at',
    ])
    _finish_invoice_attempt(batch, token)
    batch.refresh_from_db()
    return batch



def verify_balance_due(invoice_amount: str, discount: str, total_after_discount: str, payment: str, balance_due: str) -> dict:
    """Compare printed BALANCE DUE with calculated balance without replacing it."""
    printed = clean_amount(balance_due)
    total = clean_amount(total_after_discount)
    paid = clean_amount(payment)
    gross = clean_amount(invoice_amount)
    disc = clean_discount_amount(discount)

    calculated = None
    basis = ''
    if total is not None and paid is not None:
        calculated = total - paid
        basis = 'total_after_discount_minus_payment'
    elif gross is not None and disc is not None and paid is not None:
        adjusted_total = gross - disc
        calculated = adjusted_total - paid
        basis = 'gross_minus_discount_minus_payment'

    if printed is None:
        return {
            'balance_due_check': 'Missing printed balance due',
            'calculated_balance_due': str(calculated) if calculated is not None else '',
            'balance_due_difference': '',
            'balance_due_check_basis': basis,
        }
    if calculated is None:
        return {
            'balance_due_check': 'Cannot verify',
            'calculated_balance_due': '',
            'balance_due_difference': '',
            'balance_due_check_basis': '',
        }

    difference = printed - calculated
    return {
        'balance_due_check': 'OK' if difference == 0 else 'Mismatch',
        'calculated_balance_due': str(calculated),
        'balance_due_difference': str(difference),
        'balance_due_check_basis': basis,
    }

def clean_phone(phone: str) -> str:
    canonical = normalize_kenyan_phone(phone)
    if canonical:
        return canonical[3:]
    cleaned = re.sub(r'\D', '', str(phone or ''))
    if cleaned.startswith('254'):
        return cleaned[3:]
    if cleaned.startswith('0'):
        return cleaned[1:]
    return cleaned


def _resolve_unique_match(matches, label: str):
    if len(matches) == 1:
        return matches[0], ''
    if len(matches) > 1:
        return None, f"Multiple farmers matched by {label}. Review manually."
    return None, ''


def _invoice_debug_identity(inv: dict) -> dict:
    return {
        'parsed_invoice_no': str(inv.get('invoice_no') or '').strip(),
        'parsed_customer_name': str(inv.get('customer_name') or '').strip(),
        'parsed_national_id': str(inv.get('customer_id') or '').strip(),
        'parsed_phone': str(inv.get('customer_phone') or '').strip(),
        'normalized_parsed_phone': clean_phone(inv.get('customer_phone') or ''),
    }


def _farmer_debug_snapshot(farmer: JawabuFarmerMaster) -> dict:
    return {
        'farmer_id': str(farmer.id),
        'customer_name': farmer.customer_name,
        'national_id': farmer.national_id,
        'primary_phone': farmer.primary_phone,
        'lead_name': farmer.lead_name,
        'lead_national_id': farmer.lead_national_id,
        'lead_primary_phone': farmer.lead_primary_phone,
        'normalized_primary_phone': clean_phone(farmer.primary_phone),
        'order_number': farmer.order_number,
        'status': farmer.status,
    }


def _invoice_match_diagnostics(inv: dict, farmers: list[JawabuFarmerMaster], order_number: str) -> dict:
    identity = _invoice_debug_identity(inv)
    inv_id = normalize_national_id(identity['parsed_national_id'])
    inv_phone = identity['normalized_parsed_phone']
    inv_name = identity['parsed_customer_name'].upper()

    batch_id_matches = [f for f in farmers if inv_id and inv_id in {
        normalize_national_id(f.national_id), normalize_national_id(f.lead_national_id),
    }]
    batch_phone_matches = [f for f in farmers if inv_phone and inv_phone in {
        clean_phone(f.primary_phone), clean_phone(f.lead_primary_phone),
    }]
    batch_name_matches = [f for f in farmers if inv_name and inv_name in {
        str(f.customer_name or '').strip().upper(), str(f.lead_name or '').strip().upper(),
    }]

    query = Q()
    if inv_id:
        query |= Q(national_id=inv_id) | Q(lead_national_id=inv_id)
    if inv_name:
        query |= Q(customer_name__iexact=identity['parsed_customer_name']) | Q(lead_name__iexact=identity['parsed_customer_name'])
    outside_candidates = []
    if query:
        batch_ids = {f.id for f in farmers}
        outside_candidates = [
            f for f in JawabuFarmerMaster.objects.filter(query).exclude(id__in=batch_ids).order_by('order_number', 'customer_name')[:10]
        ]
    if inv_phone:
        batch_ids = {f.id for f in farmers}
        existing_ids = {f.id for f in outside_candidates}
        phone_candidates = JawabuFarmerMaster.objects.exclude(id__in=batch_ids | existing_ids).order_by('order_number', 'customer_name')
        outside_candidates.extend([f for f in phone_candidates if inv_phone in {
            clean_phone(f.primary_phone), clean_phone(f.lead_primary_phone),
        }][:10 - len(outside_candidates)])

    if not farmers:
        reason = f"No active farmer records found in selected batch/order '{order_number}'."
    elif not any([batch_id_matches, batch_phone_matches, batch_name_matches]):
        reason = "No farmer in the selected batch matched the parsed National ID, phone, or customer name."
    else:
        reason = "Parsed identifiers matched candidates in the selected batch, but not uniquely. Review duplicates."

    if outside_candidates:
        reason += " Matching record(s) exist outside the selected batch/order. Check whether you uploaded under the wrong order number."

    return {
        **identity,
        'selected_order_number': order_number,
        'batch_candidate_count': len(farmers),
        'batch_id_match_count': len(batch_id_matches),
        'batch_phone_match_count': len(batch_phone_matches),
        'batch_name_match_count': len(batch_name_matches),
        'outside_batch_matches': [_farmer_debug_snapshot(f) for f in outside_candidates[:5]],
        'reason': reason,
    }

def _match_invoice_to_farmer(inv: dict, farmers: list[JawabuFarmerMaster]):
    inv_id = normalize_national_id(inv.get("customer_id") or '')
    inv_name = str(inv.get("customer_name") or '').strip().upper()
    inv_phone = clean_phone(inv.get("customer_phone") or '')

    if inv_id:
        id_matches = [f for f in farmers if inv_id in {
            normalize_national_id(f.national_id), normalize_national_id(f.lead_national_id),
        }]
        if len(id_matches) > 1 and inv_phone:
            phone_filtered = [f for f in id_matches if inv_phone in {
                clean_phone(f.primary_phone), clean_phone(f.lead_primary_phone),
            }]
            if len(phone_filtered) == 1:
                return phone_filtered[0], ''
        matched, reason = _resolve_unique_match(id_matches, 'National ID')
        if matched or reason:
            return matched, reason

    if inv_phone:
        phone_matches = [f for f in farmers if inv_phone in {
            clean_phone(f.primary_phone), clean_phone(f.lead_primary_phone),
        }]
        matched, reason = _resolve_unique_match(phone_matches, 'Primary Phone')
        if matched or reason:
            return matched, reason

    if inv_name:
        name_matches = [f for f in farmers if inv_name in {
            str(f.customer_name or '').strip().upper(), str(f.lead_name or '').strip().upper(),
        }]
        matched, reason = _resolve_unique_match(name_matches, 'Customer Name')
        if matched or reason:
            return matched, reason

    return None, ''


def _invoice_dict_from_parsed(invoice: ParsedInvoice) -> dict:
    return {
        'invoice_no': invoice.invoice_no,
        'invoice_date': invoice.invoice_date_raw or (invoice.invoice_date.isoformat() if invoice.invoice_date else ''),
        'invoice_amount': str(invoice.invoice_amount) if invoice.invoice_amount is not None else '',
        'discount': str(invoice.discount) if invoice.discount is not None else '',
        'payment': str(invoice.payment) if invoice.payment is not None else '',
        'balance_due': str(invoice.balance_due) if invoice.balance_due is not None else '',
    }


def propose_invoice_batch_matches(batch: InvoiceUploadBatch) -> InvoiceUploadBatch:
    """Populate suggestions only; never mutate farmer workflow data."""
    farmers = list(JawabuFarmerMaster.objects.filter(order_number=batch.order_number, status='active')) if batch.order_number else []
    farmers = [farmer for farmer in farmers if official_requisition_eligibility(farmer)['eligible']]
    for invoice in batch.invoices.filter(status='draft'):
        payload = {
            'customer_id': invoice.customer_id,
            'customer_phone': invoice.customer_phone,
            'customer_name': invoice.customer_name,
        }
        farmer, reason = _match_invoice_to_farmer(payload, farmers)
        invoice.proposed_farmer = farmer
        invoice.proposed_order_number = farmer.order_number if farmer else ''
        invoice.review_notes = reason
        invoice.revision += 1
        invoice.save(update_fields=['proposed_farmer', 'proposed_order_number', 'review_notes', 'revision', 'updated_at'])
    return batch


def _normalized_exact_name(value: str) -> str:
    return re.sub(r'[^A-Z0-9]+', ' ', str(value or '').upper()).strip()


def _exact_invoice_identity_match(invoice: ParsedInvoice, farmer: JawabuFarmerMaster) -> bool:
    """Require one complete, exact identity tuple before automatic matching."""
    invoice_id = normalize_national_id(invoice.customer_id)
    invoice_name = _normalized_exact_name(invoice.customer_name)
    invoice_phone = clean_phone(invoice.customer_phone)
    if not invoice_id or not invoice_name:
        return False
    identities = (
        (farmer.national_id, farmer.customer_name, farmer.primary_phone),
        (farmer.lead_national_id, farmer.lead_name, farmer.lead_primary_phone),
    )
    for national_id, name, phone in identities:
        if invoice_id != normalize_national_id(national_id):
            continue
        if invoice_name != _normalized_exact_name(name):
            continue
        if invoice_phone and invoice_phone != clean_phone(phone):
            continue
        return True
    return False


def auto_match_invoice_batch(
    batch: InvoiceUploadBatch,
    *,
    farmers,
    actor: str = '',
) -> dict:
    """Commit only unique exact matches; return explicit manual-review rows."""
    farmers = list(farmers)
    claimed_farmer_ids = set()
    matched = []
    manual_review = []
    for invoice in batch.invoices.select_related('batch').order_by('page', 'created_at'):
        if invoice.status not in {'draft', 'unmatched', 'ambiguous'}:
            continue
        # Identity comparison needs no database reads. Prove order finality
        # only for exact candidates; checking every Portal order for every PDF
        # made unrelated leads dominate a multi-file delivery's time budget.
        candidates = [farmer for farmer in farmers if _exact_invoice_identity_match(invoice, farmer)
                      and official_requisition_eligibility(farmer)['eligible']]
        reason = ''
        from core.services.invoice_identity import pending_corrections_for_invoice
        if pending_corrections_for_invoice(invoice, farmer_ids=[farmer.pk for farmer in farmers]):
            reason = 'A corrected invoice is ready to confirm. Complete the correction before matching.'
        elif not invoice.invoice_no or not invoice.invoice_date:
            reason = 'Invoice number or valid invoice date is missing.'
        elif len(candidates) > 1:
            reason = 'More than one finalized-order case has the same invoice identity.'
        elif not candidates:
            reason = 'No unique exact ID, name and phone match was found in finalized orders.'
        elif candidates[0].pk in claimed_farmer_ids:
            reason = 'More than one uploaded invoice matched the same case.'
        elif candidates[0].invoice_number and str(candidates[0].invoice_number).strip() != str(invoice.invoice_no).strip():
            reason = 'This case already has a different invoice number.'
        elif ParsedInvoice.objects.filter(
            invoice_no__iexact=str(invoice.invoice_no).strip(), status='matched',
        ).exclude(pk=invoice.pk).exists():
            reason = 'This invoice number is already matched to another case.'

        if reason:
            invoice.status = 'ambiguous' if len(candidates) > 1 else 'unmatched'
            invoice.proposed_farmer = candidates[0] if len(candidates) == 1 else None
            invoice.proposed_order_number = candidates[0].order_number if len(candidates) == 1 else ''
            invoice.review_notes = reason
            invoice.revision += 1
            invoice.save(update_fields=[
                'status', 'proposed_farmer', 'proposed_order_number', 'review_notes',
                'revision', 'updated_at',
            ])
            record_invoice_event(invoice, 'note', actor=actor, note=reason, metadata={'source': 'automatic_match'})
            manual_review.append({
                'invoice_id': str(invoice.pk), 'invoice_no': invoice.invoice_no,
                'customer_name': invoice.customer_name, 'reason': reason,
            })
            continue

        farmer = candidates[0]
        manually_match_invoice(
            invoice, farmer, actor=actor,
            note='Automatically matched from exact finalized-order identity details.',
        )
        claimed_farmer_ids.add(farmer.pk)
        matched.append({
            'invoice_id': str(invoice.pk), 'invoice_no': invoice.invoice_no,
            'customer_name': invoice.customer_name, 'farmer_id': str(farmer.pk),
        })

    batch.refresh_from_db()
    refresh_invoice_batch_counts(batch)
    return {'matched': matched, 'manual_review': manual_review, 'batch': batch}


@transaction.atomic
def edit_draft_invoice(invoice: ParsedInvoice, values: dict, *, actor: str = '') -> ParsedInvoice:
    from payments.services import lock_invoice_payment_batches, invalidate_invoice_payment_batches
    probe = ParsedInvoice.objects.get(pk=invoice.pk)
    affected_batches = lock_invoice_payment_batches(probe.matched_farmer_id, [probe.pk])
    matched_case = JawabuFarmerMaster.objects.select_for_update().get(pk=probe.matched_farmer_id) if probe.matched_farmer_id else None
    invoice = ParsedInvoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.matched_farmer_id != probe.matched_farmer_id:
        raise ValueError('The invoice match changed. Refresh before correcting it.')
    if invoice.status == 'superseded':
        raise ValueError('A superseded invoice cannot be edited.')
    expected_revision = values.get('revision')
    if expected_revision not in (None, '') and int(expected_revision) != invoice.revision:
        raise ValueError('This invoice changed while you were editing it. Refresh and try again.')
    correction_reason = str(values.get('correction_reason') or '').strip()
    if invoice.status == 'matched' and not correction_reason:
        raise ValueError('Enter a reason for correcting this matched invoice.')
    before = {
        field: str(getattr(invoice, field)) if getattr(invoice, field) is not None else '' for field in (
            'invoice_no', 'invoice_date_raw', 'customer_name', 'customer_id',
            'customer_phone', 'invoice_amount', 'total_after_discount', 'discount',
            'payment', 'balance_due',
        )
    }
    text_fields = ('invoice_no', 'customer_name', 'customer_id', 'customer_phone', 'invoice_date_raw')
    amount_fields = ('invoice_amount', 'total_after_discount', 'discount', 'payment', 'balance_due')
    for field in text_fields:
        if field in values:
            setattr(invoice, field, str(values.get(field) or '').strip())
    for field in amount_fields:
        if field in values:
            value = _decimal_or_none(values.get(field))
            setattr(invoice, field, abs(value) if field == 'discount' and value is not None else value)
    if 'invoice_date' in values or 'invoice_date_raw' in values:
        invoice.invoice_date_raw = str(values.get('invoice_date') or values.get('invoice_date_raw') or '').strip()
        invoice.invoice_date = parse_invoice_date(invoice.invoice_date_raw)
    if 'farmer_id' in values:
        farmer_id = str(values.get('farmer_id') or '').strip()
        farmer = JawabuFarmerMaster.objects.select_for_update().filter(pk=farmer_id, status='active').first() if farmer_id else None
        if farmer_id and not farmer:
            raise ValueError('Selected farmer was not found.')
        if farmer:
            require_official_requisition(farmer, lock=True)
        invoice.proposed_farmer = farmer
        invoice.proposed_order_number = farmer.order_number if farmer else ''
    if 'ignored' in values:
        invoice.status = 'ignored' if values.get('ignored') else 'draft'
    check = verify_balance_due(
        str(invoice.invoice_amount) if invoice.invoice_amount is not None else '', str(invoice.discount) if invoice.discount is not None else '',
        str(invoice.total_after_discount) if invoice.total_after_discount is not None else '', str(invoice.payment) if invoice.payment is not None else '', str(invoice.balance_due) if invoice.balance_due is not None else '',
    )
    invoice.balance_due_check = check['balance_due_check']
    invoice.calculated_balance_due = _decimal_or_none(check['calculated_balance_due'])
    invoice.balance_due_difference = _decimal_or_none(check['balance_due_difference'])
    invoice.balance_due_check_basis = check['balance_due_check_basis']
    if invoice.invoice_no and ParsedInvoice.objects.filter(
        invoice_no__iexact=invoice.invoice_no, status='matched',
    ).exclude(pk=invoice.pk).exists():
        raise ValueError('That invoice number is already matched to another case.')
    after = {field: str(getattr(invoice, field)) if getattr(invoice, field) is not None else '' for field in before}
    changed = {field: {'before': before[field], 'after': after[field]} for field in before if before[field] != after[field]}
    reconcile_balance = bool(matched_case and invoice.status == 'matched' and invoice.invoice_no and invoice.balance_due is not None
        and matched_case.balance_due is None and matched_case.invoice_number == invoice.invoice_no)
    if reconcile_balance:
        from core.services.payment_documents import _invoice_for_farmer
        reconcile_balance = _invoice_for_farmer(matched_case).pk == invoice.pk
    if not changed and not reconcile_balance:
        if invoice.status == 'matched':
            return invoice
        raise ValueError('No parsed fields changed.')
    projection_only = not changed and reconcile_balance
    if reconcile_balance:
        changed['case_balance_due'] = {'before': '', 'after': str(invoice.balance_due)}
    invoice.revision += 1
    invoice.save()
    if invoice.matched_farmer_id and changed:
        farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=invoice.matched_farmer_id)
        revision_before = farmer.workflow_revision
        if projection_only:
            farmer.balance_due = invoice.balance_due
            farmer.workflow_revision = next_workflow_revision(farmer)[1]
            farmer.save(update_fields=['balance_due', 'workflow_revision', 'updated_at'])
        else:
            _apply_invoice_to_farmer(farmer, invoice)
        from core.services.invoice_identity import ensure_identity_review
        review = ensure_identity_review(invoice, farmer)
        if review is None:
            invoice.identity_reviews.filter(status='pending').update(
                status='cancelled',
                decision_note='Parsed invoice data was corrected and no identity discrepancy remains.',
                decided_by=str(actor or 'system'), decided_at=timezone.now(), updated_at=timezone.now(),
            )
        from core.services.jawabu_case360 import record_pipeline_event
        record_pipeline_event(
            farmer, action='invoice_extraction_corrected', stage_key='invoice', actor=actor,
            request_id=f'invoice-edit:{invoice.id}:{invoice.revision}', source='invoice_manual_correction',
            old_values={key: value['before'] for key, value in changed.items()},
            new_values={key: value['after'] for key, value in changed.items()},
            metadata={'invoice_id': str(invoice.id), 'reason': correction_reason},
            reason=correction_reason,
            revision_before=revision_before,
            revision_after=farmer.workflow_revision,
        )
    invalidate_invoice_payment_batches(affected_batches, invoice_id=invoice.pk, actor_label=actor)
    record_invoice_event(
        invoice, 'note', actor=actor,
        note=correction_reason or 'Invoice extraction draft edited.',
        metadata={'source': 'manual_extraction_correction', 'changes': changed},
    )
    return invoice


def _refresh_requisition_batch(order_number: str, upload_batch: InvoiceUploadBatch) -> None:
    from core.models import RequisitionBatch

    from requisitions.services import resolve_order
    try:
        req = resolve_order(order_number)
    except ValueError:
        # Legacy number-only delivery history cannot identify a reused slot.
        return
    if not req:
        return
    farmers = list(JawabuFarmerMaster.objects.filter(pk__in=req.farmer_ids))
    invoiced = sum(1 for farmer in farmers if farmer.invoice_number)
    pending = max(len(farmers) - invoiced, 0)
    req.status = 'completed' if farmers and not pending else ('partially_invoiced' if invoiced else 'needs_review')
    req.invoice_summary = {
        'total_clients': len(farmers), 'invoiced_count': invoiced,
        'pending_invoice_count': pending, 'status': req.status,
        'last_invoice_upload_status': upload_batch.sync_status or upload_batch.status,
        'last_invoice_upload_error': upload_batch.sync_error or upload_batch.error,
        'invoice_batch_id': str(upload_batch.id),
    }
    req.last_invoice_result = {
        'invoice_batch_id': str(upload_batch.id), 'status': upload_batch.status,
        'matched_count': upload_batch.matched_count, 'unmatched_count': upload_batch.unmatched_count,
        'sync_status': upload_batch.sync_status, 'sync_error': upload_batch.sync_error,
    }
    req.save(update_fields=['status', 'invoice_summary', 'last_invoice_result', 'updated_at'])


def confirm_invoice_batch(batch: InvoiceUploadBatch, *, actor: str = '') -> InvoiceUploadBatch:
    """Commit every resolved row atomically locally, then track external sync separately."""
    affected = []
    with transaction.atomic():
        batch = InvoiceUploadBatch.objects.select_for_update().get(pk=batch.pk)
        if batch.status == 'matched':
            return batch
        if batch.status != 'awaiting_confirmation':
            raise ValueError('This invoice batch is not awaiting confirmation.')
        # proposed_farmer is nullable; joining it into a FOR UPDATE query
        # produces a PostgreSQL outer-join lock failure.
        invoices = list(batch.invoices.select_for_update())
        skipped_statuses = {'ignored', 'deleted'}
        unresolved = [item for item in invoices if item.status not in skipped_statuses and (not item.proposed_farmer_id or not item.invoice_no or not item.invoice_date)]
        if unresolved:
            raise ValueError('Every invoice must have an invoice number, valid date, and farmer match, or be marked ignored.')
        farmer_ids = [item.proposed_farmer_id for item in invoices if item.status not in skipped_statuses]
        if len(farmer_ids) != len(set(farmer_ids)):
            raise ValueError('Two invoices in this batch propose the same farmer. Resolve the duplicate before confirming.')
        farmers = {f.id: f for f in JawabuFarmerMaster.objects.select_for_update().filter(id__in=farmer_ids)}
        for farmer in farmers.values():
            require_official_requisition(farmer, lock=True)
        for invoice in invoices:
            if invoice.status in skipped_statuses:
                continue
            farmer = farmers[invoice.proposed_farmer_id]
            _apply_invoice_to_farmer(farmer, invoice)
            from core.services.jawabu_case360 import record_pipeline_event
            record_pipeline_event(
                farmer, action='invoice_confirmed', stage_key='invoice', actor=actor,
                request_id=f'invoice-batch:{batch.id}:{invoice.id}', source='invoice_confirmation',
                new_values={'invoice_number': invoice.invoice_no, 'invoice_date': invoice.invoice_date.isoformat()},
                metadata={'invoice_id': str(invoice.id), 'batch_id': str(batch.id)},
            )
            invoice.status = 'matched'
            invoice.matched_farmer = farmer
            invoice.matched_order_number = farmer.order_number or batch.order_number
            invoice.revision += 1
            invoice.save(update_fields=['status', 'matched_farmer', 'matched_order_number', 'revision', 'updated_at'])
            record_invoice_event(invoice, 'matched', actor=actor, note='Confirmed from editable extraction review.')
            from core.services.invoice_identity import ensure_identity_review
            ensure_identity_review(invoice, farmer)
            affected.append(farmer)
            reserve_farmer_publication(
                farmer,
                request_id=f'invoice-batch:{batch.id}:{farmer.id}',
                requested_by_label=actor,
            )
        batch.matched_count = len(affected)
        batch.unmatched_count = 0
        batch.status = 'matched'
        batch.sync_status = 'pending'
        batch.sync_error = ''
        batch.save(update_fields=['matched_count', 'unmatched_count', 'status', 'sync_status', 'sync_error', 'updated_at'])

    # The invoice confirmation and its publication reservation are canonical
    # together. Google execution is intentionally deferred to the Mini App.
    batch.sync_status = 'pending'
    batch.sync_error = ''
    batch.save(update_fields=['sync_status', 'sync_error', 'updated_at'])
    _refresh_requisition_batch(batch.order_number, batch)
    return batch


def _apply_invoice_to_farmer(farmer: JawabuFarmerMaster, invoice: ParsedInvoice) -> None:
    from hb_operations.deposits import recorded_deposit, stamp_deposit_date
    previous_deposit = recorded_deposit(farmer)
    previous_date = farmer.hb_deposit_date
    farmer.invoice_number = invoice.invoice_no
    farmer.invoice_date = invoice.invoice_date
    farmer.invoice_amount = invoice.invoice_amount
    farmer.discount = invoice.discount
    farmer.payment = invoice.payment
    farmer.deposit_paid_hbg = invoice.payment
    stamp_deposit_date(farmer, previous_deposit)
    farmer.balance_due = invoice.balance_due
    _revision_before, revision_after = next_workflow_revision(farmer)
    farmer.workflow_revision = revision_after
    farmer.save(update_fields=[
        'invoice_number', 'invoice_date', 'invoice_amount',
        'discount', 'payment', 'deposit_paid_hbg', 'hb_deposit_date', 'balance_due', 'workflow_revision', 'updated_at',
    ])
    from hb_operations.services import apply_invoice_serial
    apply_invoice_serial(farmer, invoice)
    if previous_deposit != recorded_deposit(farmer):
        from core.services.jawabu_case360 import record_pipeline_event
        record_pipeline_event(farmer, action='hb_deposit_invoice_updated', stage_key='invoice', source='invoice',
            actor=str(invoice.batch.uploaded_by or ''), request_id=f'invoice-deposit:{invoice.pk}:{invoice.revision}',
            old_values={'deposit_paid_hbg': str(previous_deposit) if previous_deposit is not None else None, 'hb_deposit_date': previous_date.isoformat() if previous_date else None},
            new_values={'deposit_paid_hbg': str(farmer.deposit_paid_hbg) if farmer.deposit_paid_hbg is not None else None, 'hb_deposit_date': farmer.hb_deposit_date.isoformat() if farmer.hb_deposit_date else None})
    reserve_farmer_publication(
        farmer,
        request_id=f'invoice-match:{invoice.id}:{farmer.id}',
    )


def refresh_invoice_batch_counts(batch: InvoiceUploadBatch) -> InvoiceUploadBatch:
    status_counts = {}
    for row in batch.invoices.values('status').annotate(count=Count('id')):
        status_counts[row['status']] = row['count']
    batch.total_parsed = batch.invoices.count()
    batch.matched_count = status_counts.get('matched', 0)
    batch.unmatched_count = status_counts.get('unmatched', 0) + status_counts.get('ambiguous', 0)
    if batch.total_parsed == 0:
        batch.status = 'needs_review'
    elif batch.matched_count == batch.total_parsed:
        batch.status = 'matched'
    elif batch.matched_count:
        batch.status = 'partially_matched'
    elif status_counts.get('ambiguous', 0):
        batch.status = 'needs_review'
    elif status_counts.get('ignored', 0) == batch.total_parsed:
        batch.status = 'needs_review'
    else:
        batch.status = 'parsed'
    batch.save(update_fields=['total_parsed', 'matched_count', 'unmatched_count', 'status', 'updated_at'])
    return batch


def manually_match_invoice(invoice: ParsedInvoice, farmer: JawabuFarmerMaster, *, actor: str = '', note: str = '') -> ParsedInvoice:
    with transaction.atomic():
        from payments.services import lock_invoice_payment_batches, invalidate_invoice_payment_batches
        affected_batches = lock_invoice_payment_batches(farmer.pk, [invoice.pk])
        farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=farmer.pk)
        invoice = ParsedInvoice.objects.select_for_update().select_related('batch').get(pk=invoice.pk)
        if invoice.status not in {'draft', 'unmatched', 'ambiguous', 'ignored'}:
            raise InvoiceMatchEligibilityError('invoice_not_matchable', 'This invoice is no longer available for matching.')
        eligibility = require_official_requisition(farmer, lock=True)
        _apply_invoice_to_farmer(farmer, invoice)
        note_text = str(note or '').strip()
        actor_text = str(actor or 'portal').strip()
        invoice.status = 'matched'
        invoice.matched_farmer = farmer
        invoice.matched_order_number = eligibility['order_number']
        invoice.review_notes = f"Manually matched by {actor_text}." + (f" {note_text}" if note_text else '')
        invoice.revision += 1
        invoice.save(update_fields=[
            'status', 'matched_farmer', 'matched_order_number', 'review_notes', 'revision', 'updated_at',
        ])
        record_invoice_event(
            invoice,
            'matched',
            actor=actor_text,
            note=note_text,
            metadata={
                'farmer_id': str(farmer.id),
                'order_number': farmer.order_number or '',
                'customer_name': farmer.customer_name or '',
            },
        )
        from core.services.invoice_identity import ensure_identity_review
        ensure_identity_review(invoice, farmer)
        refresh_invoice_batch_counts(invoice.batch)
        invalidate_invoice_payment_batches(affected_batches, invoice_id=invoice.pk, actor_label=actor_text)
    return invoice


def unmatch_invoice(invoice: ParsedInvoice, *, actor: str = '', note: str = '', expected_revision=None) -> ParsedInvoice:
    with transaction.atomic():
        from payments.services import lock_invoice_payment_batches, invalidate_invoice_payment_batches
        probe = ParsedInvoice.objects.get(pk=invoice.pk)
        affected_batches = lock_invoice_payment_batches(probe.matched_farmer_id, [invoice.pk])
        old_farmer = JawabuFarmerMaster.objects.select_for_update().filter(pk=probe.matched_farmer_id).first()
        from core.services.invoice_identity import cancel_correction_on_unmatch
        # Serialize correction cancellation against its confirmation before the invoice lock.
        list(probe.name_change_requests.select_for_update().filter(status__in=['draft', 'awaiting_replacement']).order_by('pk'))
        invoice = ParsedInvoice.objects.select_for_update().select_related('batch').get(pk=invoice.pk)
        if invoice.status == 'unmatched' and not invoice.matched_farmer_id:
            return invoice
        if invoice.matched_farmer_id != probe.matched_farmer_id:
            raise InvoiceMatchEligibilityError('invoice_changed', 'This invoice match changed. Refresh before unmatching it.')
        if expected_revision is not None and int(expected_revision) != invoice.revision:
            raise InvoiceMatchEligibilityError('invoice_changed', 'This invoice changed. Refresh before unmatching it.')
        if invoice.status != 'matched':
            raise InvoiceMatchEligibilityError('invoice_not_matchable', 'Only a matched invoice can be unmatched.')
        cancel_correction_on_unmatch(invoice, actor=str(actor or 'portal'))
        if old_farmer and str(old_farmer.invoice_number or '').strip() == str(invoice.invoice_no or '').strip():
            from hb_operations.services import apply_invoice_serial
            from hb_operations.deposits import recorded_deposit, stamp_deposit_date
            previous_deposit = recorded_deposit(old_farmer)
            previous_date = old_farmer.hb_deposit_date
            apply_invoice_serial(old_farmer, invoice, clear=True)
            old_farmer.invoice_number = ''
            old_farmer.invoice_date = None
            old_farmer.invoice_amount = None
            old_farmer.discount = None
            old_farmer.payment = None
            if old_farmer.deposit_paid_hbg == invoice.payment:
                old_farmer.deposit_paid_hbg = None
            stamp_deposit_date(old_farmer, previous_deposit)
            old_farmer.balance_due = None
            _revision_before, revision_after = next_workflow_revision(old_farmer)
            old_farmer.workflow_revision = revision_after
            old_farmer.save(update_fields=[
                'invoice_number', 'invoice_date', 'invoice_amount',
                'discount', 'payment', 'deposit_paid_hbg', 'hb_deposit_date', 'balance_due', 'workflow_revision', 'updated_at',
            ])
            if previous_deposit != recorded_deposit(old_farmer):
                from core.services.jawabu_case360 import record_pipeline_event
                amount = recorded_deposit(old_farmer)
                record_pipeline_event(old_farmer, action='hb_deposit_invoice_updated', stage_key='invoice', source='invoice',
                    actor=str(actor or ''), request_id=f'invoice-unmatch-deposit:{invoice.pk}:{invoice.revision}',
                    old_values={'deposit_paid_hbg': str(previous_deposit) if previous_deposit is not None else None, 'hb_deposit_date': previous_date.isoformat() if previous_date else None},
                    new_values={'deposit_paid_hbg': str(amount) if amount is not None else None, 'hb_deposit_date': old_farmer.hb_deposit_date.isoformat() if old_farmer.hb_deposit_date else None})
            reserve_farmer_publication(
                old_farmer,
                request_id=f'invoice-unmatch:{invoice.id}:{old_farmer.id}:{invoice.revision}',
                requested_by_label=actor,
            )
        note_text = str(note or '').strip()
        actor_text = str(actor or 'portal').strip()
        invoice.status = 'unmatched'
        invoice.matched_farmer = None
        invoice.matched_order_number = ''
        invoice.review_notes = f"Unmatched by {actor_text}." + (f" {note_text}" if note_text else '')
        invoice.revision += 1
        invoice.save(update_fields=[
            'status', 'matched_farmer', 'matched_order_number', 'review_notes', 'revision', 'updated_at',
        ])
        record_invoice_event(
            invoice,
            'unmatched',
            actor=actor_text,
            note=note_text,
            metadata={
                'old_farmer_id': str(old_farmer.id) if old_farmer else '',
                'old_order_number': old_farmer.order_number if old_farmer else '',
            },
        )
        refresh_invoice_batch_counts(invoice.batch)
        from django.db.models import Q
        from payments.models import PaymentReceiptItem, PaymentReceiptBatch
        receipt_items = PaymentReceiptItem.objects.filter(Q(invoice=invoice) | Q(replacement_invoice=invoice))
        receipt_ids = list(receipt_items.values_list('receipt_batch_id', flat=True))
        receipt_items.update(status=PaymentReceiptItem.STATUS_REVIEW,
            reason='Invoice unmatched. Select a replacement before payment.', updated_at=timezone.now())
        from payments.receipt_batches import _refresh_status
        for receipt in PaymentReceiptBatch.objects.select_for_update().filter(pk__in=receipt_ids).order_by('pk'):
            receipt.revision += 1
            receipt.save(update_fields=['revision', 'updated_at'])
            _refresh_status(receipt)
        invalidate_invoice_payment_batches(affected_batches, invoice_id=invoice.pk, actor_label=actor_text)
    return invoice


def ignore_invoice(invoice: ParsedInvoice, *, actor: str = '', note: str = '') -> ParsedInvoice:
    with transaction.atomic():
        from core.models import GroupSheetConfiguration, JawabuFarmerMaster
        if invoice.batch.group_configuration_id:
            GroupSheetConfiguration.objects.select_for_update().get(pk=invoice.batch.group_configuration_id)
        invoice = ParsedInvoice.objects.select_for_update().select_related('batch').get(pk=invoice.pk)
        if invoice.matched_farmer_id:
            JawabuFarmerMaster.objects.select_for_update().get(pk=invoice.matched_farmer_id)
        if invoice.status not in {'draft', 'unmatched', 'ambiguous', 'ignored', 'matched'}:
            raise ValueError('This invoice can no longer be ignored from the review queue.')
        if invoice.status != 'ignored':
            from core.services.invoice_cleanup import protection_error
            error = protection_error(invoice)
            if error:
                raise ValueError(error)
            if invoice.matched_farmer_id:
                invoice = unmatch_invoice(invoice, actor=actor, note='Moved to Ignored.')
            note_text = str(note or '').strip()
            actor_text = str(actor or 'portal').strip()
            invoice.status = 'ignored'
            invoice.review_notes = f"Ignored by {actor_text}." + (f" {note_text}" if note_text else '')
            invoice.revision += 1
            invoice.save(update_fields=['status', 'review_notes', 'revision', 'updated_at'])
            record_invoice_event(invoice, 'ignored', actor=actor_text, note=note_text)
            from payments.models import PaymentReceiptItem, PaymentReceiptBatch
            from payments.receipt_batches import _refresh_status
            receipt_ids = list(PaymentReceiptItem.objects.filter(invoice=invoice).values_list('receipt_batch_id', flat=True))
            PaymentReceiptItem.objects.filter(invoice=invoice).update(status='ignored', reason='Ignored by staff.')
            for receipt in PaymentReceiptBatch.objects.select_for_update().filter(pk__in=receipt_ids):
                receipt.revision += 1
                receipt.save(update_fields=['revision', 'updated_at'])
                _refresh_status(receipt)
            refresh_invoice_batch_counts(invoice.batch)
    sync_ignored_invoice_pdf_location(invoice.batch_id)
    return invoice


def restore_invoice(invoice: ParsedInvoice, *, actor: str = '', note: str = '') -> ParsedInvoice:
    with transaction.atomic():
        from core.models import GroupSheetConfiguration
        if invoice.batch.group_configuration_id:
            GroupSheetConfiguration.objects.select_for_update().get(pk=invoice.batch.group_configuration_id)
        invoice = ParsedInvoice.objects.select_for_update().select_related('batch').get(pk=invoice.pk)
        if invoice.status != 'ignored':
            return invoice
        note_text = str(note or '').strip()
        actor_text = str(actor or 'portal').strip()
        invoice.status = 'unmatched'
        invoice.review_notes = f"Restored by {actor_text}." + (f" {note_text}" if note_text else '')
        invoice.revision += 1
        invoice.save(update_fields=['status', 'review_notes', 'revision', 'updated_at'])
        record_invoice_event(invoice, 'restored', actor=actor_text, note=note_text)
        from payments.models import PaymentReceiptItem, PaymentReceiptBatch
        from payments.receipt_batches import _refresh_status
        receipt_ids = list(PaymentReceiptItem.objects.filter(invoice=invoice).values_list('receipt_batch_id', flat=True))
        PaymentReceiptItem.objects.filter(invoice=invoice).update(status='review', farmer=None, reason='Restored invoice: confirm the applicant match.')
        for receipt in PaymentReceiptBatch.objects.select_for_update().filter(pk__in=receipt_ids):
            receipt.revision += 1
            receipt.save(update_fields=['revision', 'updated_at'])
            _refresh_status(receipt)
        refresh_invoice_batch_counts(invoice.batch)
    sync_ignored_invoice_pdf_location(invoice.batch_id)
    return invoice


def duplicate_deletion_error(invoice: ParsedInvoice, *, preserve_oldest: bool = False) -> str:
    """Shared preview/write eligibility; no financial evidence is discarded."""
    if invoice.status == 'deleted':
        return 'This invoice has already been removed.'
    from core.services.invoice_cleanup import protection_error
    error = protection_error(invoice)
    if error:
        return error
    from core.services.invoice_duplicates import exact_peers
    peers = exact_peers(invoice, ParsedInvoice.objects.filter(
        batch__group_configuration_id=invoice.batch.group_configuration_id,
    ))
    if not peers:
        return 'Keep one original invoice. No surviving duplicate was found.'
    if preserve_oldest and not any((peer.created_at, str(peer.pk)) < (invoice.created_at, str(invoice.pk)) for peer in peers):
        return 'The original invoice is retained.'
    return ''


def delete_duplicate_invoice(invoice: ParsedInvoice, *, actor: str = '') -> dict:
    """Physically delete a disposable copy while preserving independent audit."""
    from core.services.invoice_cleanup import delete_invoice
    return delete_invoice(invoice, actor=actor, duplicate_only=True)


def sync_ignored_invoice_pdf_location(batch_id) -> dict:
    """Move a PDF into or out of Ignored based on all of its invoice pages.

    A PDF can contain multiple invoices. Never move its shared source while any
    parsed page is still active. Django invoice decisions remain canonical if
    Drive is unavailable; a later ignore, restore, or match retries the move.
    """
    with transaction.atomic():
        batch = InvoiceUploadBatch.objects.select_for_update().get(pk=batch_id)
        metadata = dict(batch.metadata or {})
        archived_parent = str(metadata.get('ignored_drive_parent') or '')
        original_parent = str(metadata.get('original_drive_parent') or '')
    all_ignored = batch.invoices.exists() and not batch.invoices.exclude(status__in=['ignored', 'deleted']).exists()
    if not batch.drive_file_id or (all_ignored and archived_parent) or (not all_ignored and not archived_parent):
        return {'archived': bool(archived_parent), 'shared_pdf': not all_ignored}
    try:
        from core.services.order_approval import GoogleDriveMediaStorage
        storage = GoogleDriveMediaStorage()
        drive = storage.service.files()
        current = drive.get(fileId=batch.drive_file_id, fields='parents', supportsAllDrives=True).execute()
        current_parent = next(iter(current.get('parents') or []), '')
        if not current_parent:
            raise ValueError('The invoice PDF has no accessible Drive parent.')
        next_metadata = dict(metadata)
        if all_ignored:
            destination = storage.ensure_child_folder(current_parent, 'Ignored')
            next_metadata['original_drive_parent'] = current_parent
            next_metadata['ignored_drive_parent'] = destination
        else:
            if not original_parent:
                raise ValueError('The invoice PDF original Drive folder is unavailable.')
            destination = original_parent
            next_metadata.pop('ignored_drive_parent', None)
            next_metadata.pop('original_drive_parent', None)
        drive.update(
            fileId=batch.drive_file_id, addParents=destination,
            removeParents=current_parent, fields='id,parents', supportsAllDrives=True,
        ).execute()
        next_metadata.pop('drive_archive_error', None)
        batch.metadata = next_metadata
        batch.save(update_fields=['metadata', 'updated_at'])
        return {'archived': all_ignored, 'shared_pdf': False}
    except Exception:
        logger.exception('Invoice PDF folder update failed for batch_id=%s', batch_id)
        metadata['drive_archive_error'] = 'The PDF is still in its previous Drive folder. Retry the invoice action or ask IT to repair its location.'
        batch.metadata = metadata
        batch.save(update_fields=['metadata', 'updated_at'])
        return {'archived': bool(archived_parent), 'error': metadata['drive_archive_error']}


def match_and_update_invoices(order_number: str, pdf_bytes: bytes) -> dict:
    invoices, _total_pages = parse_invoice_pdf_bytes(pdf_bytes)
    for parsed in invoices:
        logger.info(
            "Extracted invoice page=%s invoice_no=%s date=%s balance_check=%s",
            parsed.get("page"),
            parsed.get("invoice_no"),
            parsed.get("invoice_date"),
            parsed.get("balance_due_check"),
        )

    if not invoices:
        logger.warning("Invoice upload for order %s found no parseable invoices", order_number)
        return {"ok": False, "error": "No valid HomeBiogas invoices found in the PDF.", "total_parsed": 0, "matched_count": 0, "results": []}

    # Fetch active farmers in the batch
    farmers = list(JawabuFarmerMaster.objects.filter(
        order_number=order_number,
        status='active'
    ))
    farmers = [farmer for farmer in farmers if official_requisition_eligibility(farmer)['eligible']]

    logger.info("Invoice upload parsed %s invoice(s) for order %s", len(invoices), order_number)
    logger.info("Invoice upload candidate farmer count for order %s: %s", order_number, len(farmers))

    results = []
    matched_count = 0

    for inv in invoices:
        matched_farmer, match_error = _match_invoice_to_farmer(inv, farmers)

        if matched_farmer:
            try:
                with transaction.atomic():
                    matched_farmer = JawabuFarmerMaster.objects.select_for_update().get(pk=matched_farmer.pk)
                    require_official_requisition(matched_farmer, lock=True)
                    from hb_operations.deposits import recorded_deposit, stamp_deposit_date
                    previous_deposit = recorded_deposit(matched_farmer)
                    matched_farmer.invoice_number = inv["invoice_no"]
                    matched_farmer.invoice_date = parse_invoice_date(inv["invoice_date"])
                    matched_farmer.invoice_amount = clean_amount(inv["invoice_amount"])
                    matched_farmer.discount = clean_discount_amount(inv["discount"])
                    matched_farmer.payment = clean_amount(inv["payment"])
                    matched_farmer.deposit_paid_hbg = matched_farmer.payment
                    stamp_deposit_date(matched_farmer, previous_deposit)
                    matched_farmer.balance_due = clean_amount(inv["balance_due"])
                    _revision_before, revision_after = next_workflow_revision(matched_farmer)
                    matched_farmer.workflow_revision = revision_after
                    matched_farmer.save(update_fields=[
                        'invoice_number', 'invoice_date', 'invoice_amount',
                        'discount', 'payment', 'deposit_paid_hbg', 'hb_deposit_date', 'balance_due',
                        'workflow_revision', 'updated_at',
                    ])

                    reserve_farmer_publication(
                        matched_farmer,
                        request_id=f'invoice-import:{order_number}:{matched_farmer.id}:{inv["invoice_no"]}',
                    )

            except Exception as exc:
                logger.exception('Invoice import could not commit locally: order=%s invoice=%s', order_number, inv.get('invoice_no'))
                results.append({
                    'customer_name': matched_farmer.customer_name,
                    'status': 'Could not save',
                    'invoice_no': inv['invoice_no'],
                    'reason': 'The invoice was not saved. Please retry the upload.',
                })
                return {
                    'ok': False,
                    'error': 'The invoice could not be saved. Please retry the upload.',
                    'total_parsed': len(invoices),
                    'matched_count': matched_count,
                    'results': results,
                }

            # Do not put customer identifiers or names in production logs.
            # The invoice and farmer UUIDs are sufficient correlation keys;
            # the parsed payload remains available in the audit record.
            logger.info(
                "Invoice matched farmer by parsed identifiers: invoice_id=%s farmer_id=%s",
                inv.get("invoice_no"), matched_farmer.id,
            )
            results.append({
                "customer_name": matched_farmer.customer_name,
                "status": "Matched",
                "invoice_no": inv["invoice_no"],
                "order_reference": inv.get('order_reference') or '',
                "order_reference_alert": order_reference_mismatch(
                    inv.get('order_reference') or '',
                    matched_farmer.order_number or order_number,
                ),
                "matched_farmer_id": str(matched_farmer.id),
                "matched_national_id": matched_farmer.national_id,
                "matched_phone": matched_farmer.primary_phone,
                "matched_order_number": matched_farmer.order_number,
            })
            matched_count += 1
        else:
            diagnostics = _invoice_match_diagnostics(inv, farmers, order_number)
            reason = match_error or diagnostics["reason"]
            logger.warning(
                "Invoice %s unmatched for order %s: batch_candidates=%s reason=%s",
                inv.get("invoice_no"),
                order_number,
                diagnostics.get("batch_candidate_count"),
                reason,
            )
            results.append({
                **diagnostics,
                "customer_name": inv["customer_name"],
                "status": "Ambiguous" if match_error else "Unmatched",
                "invoice_no": inv["invoice_no"],
                "order_reference": inv.get('order_reference') or '',
                "order_reference_alert": order_reference_mismatch(
                    inv.get('order_reference') or '', order_number,
                ),
                "reason": reason,
            })

    unmatched_count = len(results) - matched_count
    response = {
        "ok": matched_count > 0,
        "error": "No parsed invoices matched records in the selected batch/order." if matched_count == 0 else "",
        "order_number": order_number,
        "candidate_count": len(farmers),
        "total_parsed": len(invoices),
        "matched_count": matched_count,
        "unmatched_count": unmatched_count,
        "results": results,
    }
    logger.info(
        "Invoice upload summary for order %s: parsed=%s matched=%s unmatched=%s candidates=%s",
        order_number,
        len(invoices),
        matched_count,
        unmatched_count,
        len(farmers),
    )
    return response
