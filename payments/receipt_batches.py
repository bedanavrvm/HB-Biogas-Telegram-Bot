"""Invoice-delivery reconciliation used to build governed payment batches.

The invoice parser retains evidence per PDF.  This module adds the operational
unit staff actually receive from HomeBiogas: one delivery which may contain
many PDFs and many invoices.  It deliberately never changes a completed
payment batch.
"""
from __future__ import annotations

from collections import Counter

from django.db import transaction

from core.models import JawabuFarmerMaster, ParsedInvoice
from core.services.identifiers import normalize_national_id
from core.services.invoice_identity import identity_gate, normalize_person_name
from core.services.invoice_parser import clean_phone, official_requisition_eligibility
from payments.models import PaymentBatch, PaymentBatchCase, PaymentReceiptBatch, PaymentReceiptItem


class PaymentReceiptError(ValueError):
    pass


def allocation_context(receipts):
    """Current case allocation, independent of the delivery's provenance link."""
    receipts = list(receipts)
    items = list(PaymentReceiptItem.objects.filter(receipt_batch__in=receipts).select_related(
        'invoice__matched_farmer', 'invoice__proposed_farmer', 'farmer', 'source_upload',
        'replacement_invoice__matched_farmer', 'replacement_invoice__proposed_farmer').order_by('created_at', 'pk'))
    grouped = {receipt.pk: [] for receipt in receipts}
    dispositions = {}
    for item in items:
        invoice = item.replacement_invoice or item.invoice
        farmer = (invoice.matched_farmer if invoice and invoice.matched_farmer_id else None) or item.farmer
        dispositions[item.pk] = _item_disposition(invoice, farmer)
        grouped[item.receipt_batch_id].append(item)
    farmer_ids = {farmer.pk for _, farmer, _ in dispositions.values() if farmer}
    allocations = {(m.batch.group_configuration_id, m.farmer_id): m for m in
        PaymentBatchCase.objects.filter(farmer_id__in=farmer_ids, is_active=True,
            batch__group_configuration_id__in=[r.group_configuration_id for r in receipts])
        .exclude(batch__status=PaymentBatch.STATUS_CANCELLED).select_related('batch')}
    return grouped, dispositions, allocations


def _linked_batch(receipt: PaymentReceiptBatch):
    try:
        return receipt.payment_batch
    except PaymentBatch.DoesNotExist:
        return None


def _candidate_for(invoice: ParsedInvoice, farmers: list[JawabuFarmerMaster]):
    """Return one likely case for a held invoice without treating it as paid.

    An invoice can legitimately name the FarmUp lead while SysUp establishes a
    different borrower.  Lead identifiers are therefore useful only to find
    the case and open a correction hold; the payment gate still compares the
    invoice against the contractual borrower.
    """
    invoice_id = normalize_national_id(invoice.customer_id)
    invoice_name = normalize_person_name(invoice.customer_name)
    invoice_phone = clean_phone(invoice.customer_phone)
    matches = []
    for farmer in farmers:
        identities = (
            (farmer.national_id, farmer.imab_customer_name or farmer.customer_name, farmer.primary_phone),
            (farmer.lead_national_id, farmer.lead_name, farmer.lead_primary_phone),
        )
        for national_id, name, phone in identities:
            if invoice_id and invoice_id == normalize_national_id(national_id):
                matches.append(farmer)
                break
            if invoice_name and invoice_name == normalize_person_name(name):
                matches.append(farmer)
                break
            if invoice_phone and invoice_phone == clean_phone(phone):
                matches.append(farmer)
                break
    unique = {farmer.pk: farmer for farmer in matches}
    return next(iter(unique.values())) if len(unique) == 1 else None


def _item_disposition(invoice: ParsedInvoice | None, farmer: JawabuFarmerMaster | None):
    if invoice is None:
        return PaymentReceiptItem.STATUS_PARSE_FAILED, None, 'No usable invoice was parsed from this source file.'
    if invoice.status == 'ignored':
        return PaymentReceiptItem.STATUS_IGNORED, farmer, 'This invoice was intentionally ignored.'
    farmer = farmer or invoice.matched_farmer or invoice.proposed_farmer
    if not farmer:
        return PaymentReceiptItem.STATUS_REVIEW, None, invoice.review_notes or 'No unique case was found for this invoice.'
    gate = identity_gate(invoice, farmer)
    if gate.get('agreement_accepted') and not gate.get('blocker'):
        return PaymentReceiptItem.STATUS_MATCHED, farmer, 'Signed agreement accepted; corrected invoice outstanding.'
    discrepancy = set(gate.get('discrepancy_codes') or [])
    # Name order and spelling can differ across FarmUp, SysUp and the invoice.
    # The governed identity gate treats an exact National ID match as decisive;
    # only a different ID requires a corrected invoice.
    if 'national_id_mismatch' in discrepancy:
        return PaymentReceiptItem.STATUS_NAME_CHANGE, farmer, 'Invoice holder National ID differs from the loan applicant. Request a corrected invoice.'
    if 'national_id_missing' in discrepancy:
        return PaymentReceiptItem.STATUS_REVIEW, farmer, 'The invoice holder or loan applicant national ID is missing.'
    if gate.get('blocker'):
        return PaymentReceiptItem.STATUS_REVIEW, farmer, str(gate.get('message') or invoice.review_notes or 'This invoice is not ready for payment.')
    if invoice.status == 'matched' and invoice.matched_farmer_id == farmer.id:
        return PaymentReceiptItem.STATUS_MATCHED, farmer, ''
    return PaymentReceiptItem.STATUS_REVIEW, farmer, invoice.review_notes or 'Confirm this invoice against the contractual borrower.'


def _refresh_status(receipt: PaymentReceiptBatch):
    statuses = set(receipt.items.values_list('status', flat=True))
    if _linked_batch(receipt):
        wanted = PaymentReceiptBatch.STATUS_PAYMENT_CREATED
    elif statuses and statuses <= {PaymentReceiptItem.STATUS_MATCHED, PaymentReceiptItem.STATUS_IGNORED}:
        wanted = PaymentReceiptBatch.STATUS_RECONCILED
    else:
        wanted = PaymentReceiptBatch.STATUS_OPEN
    if receipt.status != wanted:
        receipt.status = wanted
        receipt.revision += 1
        receipt.save(update_fields=['status', 'revision', 'updated_at'])


@transaction.atomic
def create_receipt_batch(*, group_configuration, uploads, actor=None, request_id: str = ''):
    """Create or replay a source bundle from already parsed invoice PDFs."""
    request_id = str(request_id or '').strip()
    if request_id:
        existing = PaymentReceiptBatch.objects.select_for_update().filter(request_id=request_id).first()
        if existing:
            return existing, True
    uploads = list(uploads)
    if not uploads:
        raise PaymentReceiptError('At least one invoice PDF is required.')
    receipt = PaymentReceiptBatch.objects.create(
        group_configuration=group_configuration, request_id=request_id, created_by=actor,
    )
    farmers = list(JawabuFarmerMaster.objects.filter(status='active').order_by('customer_name'))
    for upload in uploads:
        invoices = list(upload.invoices.select_related('matched_farmer', 'proposed_farmer').order_by('page', 'created_at'))
        if not invoices:
            PaymentReceiptItem.objects.create(
                receipt_batch=receipt, source_upload=upload,
                status=PaymentReceiptItem.STATUS_PARSE_FAILED,
                reason=upload.error or 'No usable invoice was parsed from this source file.',
            )
            continue
        for invoice in invoices:
            farmer = invoice.matched_farmer or invoice.proposed_farmer or _candidate_for(invoice, farmers)
            status, farmer, reason = _item_disposition(invoice, farmer)
            PaymentReceiptItem.objects.create(
                receipt_batch=receipt, source_upload=upload, invoice=invoice,
                farmer=farmer, status=status, reason=reason,
            )
    _refresh_status(receipt)
    return receipt, False


def serialize_receipt_batch(receipt: PaymentReceiptBatch, *, include_items: bool = False,
                            context=None, can_view_batch=None) -> dict:
    grouped, dispositions, allocations = context or allocation_context([receipt])
    items = grouped[receipt.pk]
    # Read current matches and membership without rewriting delivery evidence on GET.
    assigned = {item.pk: allocations.get((receipt.group_configuration_id, dispositions[item.pk][1].pk))
                if dispositions[item.pk][1] else None for item in items}
    remaining = [item for item in items if not assigned[item.pk]
                 and dispositions[item.pk][0] != PaymentReceiptItem.STATUS_IGNORED]
    payable = {item.pk for item in remaining if dispositions[item.pk][1] and dispositions[item.pk][0] in
               {PaymentReceiptItem.STATUS_MATCHED, PaymentReceiptItem.STATUS_NAME_CHANGE}}
    batches = {m.batch_id: m.batch for m in assigned.values() if m}
    visible = {pk: batch for pk, batch in batches.items() if can_view_batch is None or can_view_batch(batch)}
    counts = Counter(dispositions[item.pk][0] for item in items)
    remaining_counts = Counter(dispositions[item.pk][0] for item in remaining)
    effective_status = (PaymentReceiptBatch.STATUS_PAYMENT_CREATED if batches and not remaining else
        PaymentReceiptBatch.STATUS_RECONCILED if set(remaining_counts) <= {
            PaymentReceiptItem.STATUS_MATCHED, PaymentReceiptItem.STATUS_IGNORED}
        else PaymentReceiptBatch.STATUS_OPEN)
    origin = _linked_batch(receipt)
    linked = origin if origin and (can_view_batch is None or can_view_batch(origin)) else None
    data = {
        'id': str(receipt.pk), 'status': effective_status,
        'status_label': dict(PaymentReceiptBatch.STATUS_CHOICES).get(effective_status, ''),
        'revision': receipt.revision,
        'archived': bool(receipt.archived_at),
        'payment_batch_id': str(linked.pk if linked else next(iter(visible), '')),
        'payment_batches': [{'id': str(batch.pk), 'payment_number': batch.payment_number,
                             'status': batch.status} for batch in visible.values()],
        'allocated_count': sum(bool(m) for m in assigned.values()),
        'remaining_count': len(remaining), 'payable_count': len(payable),
        'remaining_counts': {status: int(remaining_counts.get(status, 0)) for status, _ in PaymentReceiptItem.STATUS_CHOICES},
        'created_at': receipt.created_at.isoformat(),
        'counts': {status: int(counts.get(status, 0)) for status, _label in PaymentReceiptItem.STATUS_CHOICES},
        'total_count': sum(counts.values()),
    }
    if include_items:
        data['items'] = [
            {
                'id': str(item.pk), 'status': dispositions[item.pk][0],
                'status_label': dict(PaymentReceiptItem.STATUS_CHOICES).get(dispositions[item.pk][0], ''),
                'reason': dispositions[item.pk][2], 'source_filename': item.source_upload.original_filename,
                'invoice_id': str(item.invoice_id or ''), 'replacement_invoice_id': str(item.replacement_invoice_id or ''),
                'preview_url': f'/api/portal/invoice-receipt-items/{item.pk}/preview/' if item.source_upload.drive_file_id else '',
                'preview_page': item.invoice.page if item.invoice_id else 1,
                'invoice_no': item.invoice.invoice_no if item.invoice_id else '',
                'invoice_date': item.invoice.invoice_date.isoformat() if item.invoice_id and item.invoice.invoice_date else '',
                'invoice_holder_name': item.invoice.customer_name if item.invoice_id else '',
                'invoice_holder_id': item.invoice.customer_id if item.invoice_id else '',
                'invoice_amount': str(item.invoice.balance_due) if item.invoice_id and item.invoice.balance_due is not None else '',
                'farmer_id': str(dispositions[item.pk][1].pk if dispositions[item.pk][1] else ''),
                'allocated': bool(assigned[item.pk]),
                'available_for_payment': item.pk in payable,
                'payment_batch_id': str(assigned[item.pk].batch_id) if assigned[item.pk] and assigned[item.pk].batch_id in visible else '',
                'lead_name': farmer.lead_name if farmer else '',
                'lead_national_id': farmer.lead_national_id if farmer else '',
                'applicant_name': (farmer.imab_customer_name or farmer.customer_name) if farmer else '',
                'applicant_national_id': farmer.national_id if farmer else '',
            }
            for item in items
            for farmer in [dispositions[item.pk][1]]
        ]
    return data


@transaction.atomic
def set_archived(receipt_id, *, archived, expected_revision, actor, request_id):
    from django.utils import timezone
    from core.models import ComplianceAuditEvent
    from core.services.compliance_audit import record_event
    receipt = PaymentReceiptBatch.objects.select_for_update().get(pk=receipt_id)
    if not request_id:
        raise PaymentReceiptError('Refresh before changing this delivery.')
    key = f'portal-receipt-archive:{request_id}'
    replay = ComplianceAuditEvent.objects.filter(deduplication_key=key).first()
    if replay:
        if replay.subject_id != str(receipt.pk) or replay.actor_id != actor.pk or replay.after_values.get('archived') != archived:
            raise PaymentReceiptError('This attempt was already used for another delivery change.')
        return receipt
    if int(expected_revision) != receipt.revision:
        raise PaymentReceiptError('This delivery changed. Refresh before continuing.')
    before = bool(receipt.archived_at)
    receipt.archived_at = timezone.now() if archived else None
    receipt.archived_by = actor if archived else None
    receipt.revision += 1
    receipt.save(update_fields=['archived_at', 'archived_by', 'revision', 'updated_at'])
    record_event(workflow='portal', action='portal.invoice_delivery.archived' if archived else 'portal.invoice_delivery.restored',
                 subject_type='PaymentReceiptBatch', subject_id=str(receipt.pk), actor=actor,
                 request_id=request_id, deduplication_key=key, before_values={'archived': before}, after_values={'archived': archived})
    return receipt


@transaction.atomic
def create_payment_batch_from_receipt(*, receipt_id, payment_modes, expected_revision, actor=None, request_id='', can_use_batch=None):
    """Build the governed payable membership from one invoice delivery.

    Unmatched and ignored items remain held. A matched applicant whose
    invoice-holder name is awaiting correction remains traceable to this
    delivery and is included with a visible advisory; signed-scan acceptance
    still defines finality.
    """
    from payments.services import PaymentBatchError, add_cases, create_batch, EDITABLE_STATUSES, _record

    from core.models import GroupSheetConfiguration
    group_id = PaymentReceiptBatch.objects.values_list('group_configuration_id', flat=True).get(pk=receipt_id)
    GroupSheetConfiguration.objects.select_for_update().get(pk=group_id)
    receipt = PaymentReceiptBatch.objects.select_for_update().select_related('group_configuration').get(pk=receipt_id)
    if int(expected_revision) != receipt.revision:
        raise PaymentReceiptError('This invoice batch changed while you were working. Refresh it before creating payment.')
    existing_batch = _linked_batch(receipt)
    context = allocation_context([receipt])
    payload = serialize_receipt_batch(receipt, include_items=True, context=context)
    payable_ids = {item['id'] for item in payload['items'] if item['available_for_payment']}
    payable = [item for item in context[0][receipt.pk] if str(item.pk) in payable_ids]
    if not payable:
        allocated_batches = {m.batch_id: m.batch for m in context[2].values()}
        if not payload['remaining_count'] and len(allocated_batches) == 1 and (
            can_use_batch is None or can_use_batch(next(iter(allocated_batches.values())))
        ):
            return next(iter(allocated_batches.values())), True
        raise PaymentReceiptError('This invoice batch has no reconciled invoices ready for payment.')
    for item in payable:
        status, farmer, reason = context[1][item.pk]
        item.status, item.farmer, item.reason = status, farmer, reason
        item.save(update_fields=['status', 'farmer', 'reason', 'updated_at'])
    farmer_ids = [str(item.farmer_id) for item in payable]
    if len(set(farmer_ids)) != len(farmer_ids):
        raise PaymentReceiptError('More than one invoice in this delivery is matched to the same case. Resolve the duplicate first.')
    batch = (existing_batch if existing_batch and existing_batch.status in EDITABLE_STATUSES
             and (can_use_batch is None or can_use_batch(existing_batch)) else
             create_batch(group_configuration=receipt.group_configuration, actor=actor,
                          request_id=f'{request_id}:batch' if request_id else ''))
    if existing_batch is None:
        batch.receipt_batch = receipt
        batch.save(update_fields=['receipt_batch', 'updated_at'])
    # Loan - Jawabu is the operational default. The payment workspace exposes
    # Cash as an explicit per-case switch, so an invoice delivery must not
    # fail merely because the caller omitted the default for one row.
    supplied_modes = payment_modes if isinstance(payment_modes, dict) else {}
    effective_payment_modes = {
        str(item.farmer_id): supplied_modes.get(str(item.farmer_id), 'LOAN-JAWABU')
        for item in payable
    }
    try:
        add_cases(
            batch.pk, farmer_ids=farmer_ids, payment_modes=effective_payment_modes,
            expected_revision=batch.revision, actor=actor, request_id=f'{request_id}:cases' if request_id else '',
        )
    except PaymentBatchError as exc:
        raise PaymentReceiptError(str(exc)) from exc
    batch.refresh_from_db()
    _record(batch, 'receipt_cases_added', actor=actor, metadata={'receipt_batch_id': str(receipt.pk), 'farmer_ids': farmer_ids})
    receipt.status = PaymentReceiptBatch.STATUS_PAYMENT_CREATED
    receipt.revision += 1
    receipt.save(update_fields=['status', 'revision', 'updated_at'])
    return batch, False


@transaction.atomic
def attach_replacement(*, item_id, invoice_id, expected_revision, actor=None):
    # Use the same lock order as invoice-name-change confirmation: invoice,
    # receipt item, then optional payment batch.  This prevents a correction
    # submitted from the Invoice screen racing a direct receipt update.
    item_probe = PaymentReceiptItem.objects.select_related('receipt_batch').get(pk=item_id)
    from core.models import GroupSheetConfiguration
    GroupSheetConfiguration.objects.select_for_update().get(pk=item_probe.receipt_batch.group_configuration_id)
    PaymentReceiptBatch.objects.select_for_update().get(pk=item_probe.receipt_batch_id)
    invoice = ParsedInvoice.objects.select_for_update().filter(pk=invoice_id).first()
    if not invoice:
        raise PaymentReceiptError('The corrected invoice was not found.')
    item = PaymentReceiptItem.objects.select_for_update().select_related('receipt_batch').get(pk=item_probe.pk)
    receipt = item.receipt_batch
    # Lock the optional linked batch separately: selecting the nullable
    # reverse relation would otherwise recreate PostgreSQL's forbidden
    # ``FOR UPDATE`` outer-join shape.
    linked_batch = PaymentBatch.objects.select_for_update().filter(receipt_batch=receipt).first()
    if linked_batch and linked_batch.status == PaymentBatch.STATUS_COMPLETED:
        raise PaymentReceiptError('This payment batch is signed and completed. Keep the correction as evidence and use a new payment batch.')
    if int(expected_revision) != receipt.revision:
        raise PaymentReceiptError('This invoice batch changed while you were working. Refresh it before attaching the corrected invoice.')
    farmer = item.farmer or invoice.matched_farmer or invoice.proposed_farmer
    status, farmer, reason = _item_disposition(invoice, farmer)
    item.replacement_invoice = invoice
    item.farmer = farmer
    item.status = status
    item.reason = reason
    item.save(update_fields=['replacement_invoice', 'farmer', 'status', 'reason', 'updated_at'])
    if linked_batch:
        # The evidence behind an unsigned payment changed.  Keep existing
        # membership intact (an explicitly matched replacement may be added
        # through the governed payment action) but invalidate any workbook or
        # Head-of-Rural review that was made from the earlier evidence.
        from payments.services import _invalidate_current_reviews, _refresh_batch_digest, _status_after_edit, _supersede_document

        _supersede_document(linked_batch)
        invalidated = _invalidate_current_reviews(linked_batch)
        linked_batch.status = _status_after_edit(linked_batch)
        linked_batch.revision += 1
        _refresh_batch_digest(linked_batch)
        linked_batch.save()
        # Use the existing batch event ledger so this evidence correction is
        # visible beside the batch it affected.
        from payments.services import _record
        _record(
            linked_batch, 'receipt_invoice_replaced', actor=actor,
            metadata={
                'receipt_item_id': str(item.pk), 'replacement_invoice_id': str(invoice.pk),
                'invalidated_reviews': invalidated,
            },
        )
    receipt.revision += 1
    receipt.save(update_fields=['revision', 'updated_at'])
    _refresh_status(receipt)
    return item
