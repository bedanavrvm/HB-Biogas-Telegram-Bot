"""Review corrections to the retained payment schedule without editing invoices."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile

import openpyxl
from django.db import transaction
from django.utils import timezone
from openpyxl.utils import get_column_letter

from core.models import PaymentDocument
from core.services.payment_documents import payment_template_layout, _upload_payment_workbook
from core.services.document_sync import mark_drive_attempt, mark_drive_failure, mark_drive_success
from . import services as svc
from .models import PaymentBatch
from .pricing import money

EDITABLE = {'discount', 'deposit_paid_jbl', 'deposit_paid_hbg', 'expected_invoice_amount',
            'hb_invoice_amount', 'loan_amount', 'product', 'call_up_comments'}


def compare(document, data):
    """Only import literal corrections. Rebuild from the trusted source to discard active content."""
    if not data or len(data) > 10 * 1024**2:
        raise svc.PaymentBatchError('Choose an Excel workbook up to 10 MB.')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 50 * 1024**2:
                raise svc.PaymentBatchError('Workbook too large.')
        source = openpyxl.load_workbook(BytesIO(bytes(document.file_content)))
        revised = openpyxl.load_workbook(BytesIO(data), keep_links=False)
        layout = payment_template_layout(source)
    except svc.PaymentBatchError:
        raise
    except Exception as exc:
        raise svc.PaymentBatchError('Choose a readable .xlsx copy of the current payment.') from exc
    rows = deepcopy(document.validation_summary.get('preview_rows', []))
    if (not rows or [r.get('farmer_id') for r in rows] != document.farmer_ids
            or len(set(document.farmer_ids)) != len(rows)
            or source.sheetnames != revised.sheetnames):
        raise svc.PaymentBatchError('Workbook sheets or membership do not match.')
    first = layout.data_start_row
    columns = {col: field for field, col in layout.columns.items() if field in EDITABLE}
    changes = {}
    for sheet in source:
        other = revised[sheet.title]
        # Sparse traversal avoids expanding an uploaded sheet to its declared dimensions.
        for coord in sorted(sheet._cells.keys() | other._cells.keys()):
            n, col = coord
            before = sheet._cells.get(coord)
            after = other._cells.get(coord)
            old, new = getattr(before, 'value', None), getattr(after, 'value', None)
            if old == new or (old in (None, '') and new in (None, '')):
                continue
            field = columns.get(col)
            if (sheet.title != layout.sheet_name or not first <= n < first + len(rows)
                    or not field or new in (None, '') or after.data_type in ('f','e','b')):
                raise svc.PaymentBatchError(f'Check {sheet.title} {get_column_letter(col)}{n}. Keep original rows and formulas. Paste corrections as values.')
            if field in ('product','call_up_comments'):
                if not isinstance(new, str) or not new.strip() or new.lstrip()[0] in '=+-@':
                    raise svc.PaymentBatchError('Use plain text for product and comments.')
            else:
                try:
                    new = money(new)
                except ValueError as exc:
                    raise svc.PaymentBatchError(str(exc)) from exc
            row = rows[n-first]
            changes.setdefault(row['farmer_id'], []).append(
                dict(field=field, before=str(old if old is not None else ''), after=str(new)))
            row[field] = str(new)
            sheet.cell(n, col).value = new
    if not changes:
        raise svc.PaymentBatchError('No payment values changed.')
    for row in rows:
        if row['farmer_id'] in changes:
            row['pricing_warnings'] = ['Excel correction']
            if row.get('expected_invoice_amount') not in (None, '') and row.get('hb_invoice_amount') not in (None, ''):
                diff = Decimal(str(row['hb_invoice_amount'])) - Decimal(str(row['expected_invoice_amount']))
                row['variance'] = str(diff)
                if diff:
                    row['pricing_warnings'].append('Invoice variance')
    sheet = source[layout.sheet_name]
    for col in layout.sum_columns:
        letter = get_column_letter(col)
        if col in columns:
            complete = all(r.get(columns[col]) not in (None, '') for r in rows)
            sheet.cell(first+len(rows), col).value = f'=SUM({letter}{first}:{letter}{first+len(rows)-1})' if complete else None
    output = BytesIO()
    source.save(output)
    return output.getvalue(), rows, changes


def upload(batch_id, document_id, data, revision, actor, request_id):
    metadata = {'source': str(document_id), 'upload_hash': sha256(data).hexdigest()}
    replay = svc._replayed_batch(request_id, action='excel_revised', batch_id=batch_id, metadata=metadata)
    if replay:
        return replay
    batch = PaymentBatch.objects.select_related('current_document').get(pk=batch_id)
    if str(batch.current_document_id) != document_id or not batch.current_document_id:
        raise svc.PaymentBatchError('Reopen the current workbook.')
    content, rows, changes = compare(batch.current_document, data)
    with transaction.atomic():
        batch = PaymentBatch.objects.select_for_update().get(pk=batch_id)
        svc._require_revision(batch, revision)
        if batch.status != 'awaiting_scan' or str(batch.current_document_id) != document_id:
            raise svc.PaymentBatchError('Only the current unsigned payment can be revised.')
        parent = PaymentDocument.objects.select_for_update().get(pk=document_id)
        members = list(svc._active_memberships(batch))
        if (parent.status != 'awaiting_scan' or parent.physical_signoffs.exists()
                or not svc.payment_reviews_current(batch)
                or set(parent.farmer_ids) != {str(m.farmer_id) for m in members}):
            raise svc.PaymentBatchError('Check existing signatures and current case approvals before revising.')
        svc._supersede_document(batch)
        invalidated = []
        for member in members:
            if str(member.farmer_id) in changes:
                invalidated.extend(svc._invalidate_membership_review(member))
        latest = PaymentDocument.objects.filter(order_number=parent.order_number,
            payment_number=parent.payment_number).order_by('-version').first()
        version = latest.version + 1
        batch.current_document = PaymentDocument.objects.create(
            order_number=parent.order_number, payment_number=parent.payment_number, version=version,
            status='preview', filename=f'HB_Payment_{parent.payment_number}_revised_v{version}.xlsx',
            file_content=content, farmer_ids=parent.farmer_ids, invoice_batch_ids=parent.invoice_batch_ids,
            row_count=len(rows), generated_by=actor.get_username(),
            case_call_up_comments={r['farmer_id']: r.get('call_up_comments','') for r in rows},
            validation_summary={**parent.validation_summary, **metadata, 'preview_rows': rows,
                'revision_changes': changes, 'source_digest': batch.batch_digest, 'artifact_status':'preview'})
        batch.status = PaymentBatch.STATUS_IN_REVIEW
        batch.revision += 1
        batch.save()
        svc._record(batch, 'excel_revised', actor=actor, request_id=request_id,
                    metadata={**metadata, 'invalidated_reviews': invalidated, 'document_id':str(batch.current_document_id)})
        return batch


def publish(document, actor_label):
    mark_drive_attempt(document)
    try:
        file_id, url = _upload_payment_workbook(bytes(document.file_content), document.filename,
                                                actor_label, document.order_number)
    except Exception:
        mark_drive_failure(document, 'Revised workbook upload failed.', error_field='error')
    else:
        mark_drive_success(document, file_id=file_id, url=url, error_field='error')


def accept_revision(batch, actor, actor_label, request_id):
    document = batch.current_document
    svc._refresh_batch_digest(batch)
    if document.status != 'preview' or document.validation_summary['source_digest'] != batch.batch_digest:
        raise svc.PaymentBatchError('Payment facts changed. Regenerate from the current cases.')
    document.status = 'awaiting_scan'
    document.validation_summary['artifact_status'] = 'awaiting_scan'
    document.save(update_fields=['status','validation_summary','updated_at'])
    batch.status = PaymentBatch.STATUS_AWAITING_SCAN
    batch.confirmed_by = actor
    batch.confirmed_at = timezone.now()
    batch.revision += 1
    batch.save()
    svc._record(batch, 'workbook_generated', actor=actor, request_id=request_id,
                metadata={'document_id': str(document.pk)})
    transaction.on_commit(lambda: publish(document, actor_label))
    return batch

