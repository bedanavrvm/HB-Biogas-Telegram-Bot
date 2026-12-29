"""CSV import and cleaning for Jawabu farmer master data."""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
import io
import logging
from typing import Iterable, TextIO
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.utils import timezone

from core.models import JawabuFarmerMaster, JawabuFarmerUploadBatch
from core.services.jawabu_validation import normalize_date_text, parse_business_date
from core.services.identifiers import validate_kenyan_national_id
from core.services.sheet_columns import REGISTER_DATE_PATTERN, REGISTER_DATETIME_PATTERN
from core.services.jawabu import (
    is_valid_phone,
    jawabu_duplicate_key,
    normalise_county,
    normalise_phone,
)

logger = logging.getLogger(__name__)


HEADER_ALIASES = {
    'external_id': {
        'external id', 'external_id', 'farmer id', 'farmer code', 'customer id',
        'customer code', 'record id', 'id code', 'code',
    },
    'customer_name': {
        'customer name', 'name', 'farmer name', 'client name', 'full name',
        'customer', 'farmer',
    },
    'national_id': {
        'national id', 'national id number', 'id number', 'id no', 'id no.',
        'id', 'customer id number', 'passport id', 'national id/passport',
    },
    'primary_phone': {
        'primary phone', 'phone', 'phone number', 'mobile', 'mobile number',
        'tel', 'telephone', 'contact', 'contacts', 'contact number',
    },
    'secondary_phone': {
        'secondary phone', 'alternative phone', 'alternate phone', 'alt phone',
        'phone 2', 'phone two', 'secondary contact', 'other phone',
    },
    'county': {'county', 'state', 'region', 'hbg hub'},
    'sub_county': {'sub county', 'sub-county', 'subcounty', 'district', 'constituency'},
    'ward': {'ward'},
    'village': {'village', 'estate', 'area'},
    'landmark': {'landmark', 'nearest landmark', 'location', 'address'},
    # HBG Hub is the county/source location, not JBL's operational branch.
    # Only an explicit Branch/Office column may populate this field.
    'branch': {'branch', 'office'},
    'gps_link': {'gps link', 'map link', 'maps link', 'google map', 'google maps'},
    'latitude': {'latitude', 'lat'},
    'longitude': {'longitude', 'long', 'lng', 'lon'},
    'status': {'status', 'active'},
    'hbg_contract_name': {'hbg contract name', 'contract name'},
    'lead_source': {'financial partners', 'financial partner', 'lead source'},
    'contract_type': {'contract type'},
    'installation_status': {'installation status'},
    'actual_receipts_currency': {'actual receipts currency', 'currency'},
    'actual_receipts': {'actual receipts', 'receipts', 'deposit', 'amount paid'},
    'hb_sales_person': {'sales person', 'hb sales person', 'sales rep'},
    'sign_date': {'sign date', 'hbg visit date'},
    'created_date': {'created date'},
    'comments': {'comments', 'comment'},
}

CANONICAL_FIELDS = [
    'external_id', 'customer_name', 'national_id', 'primary_phone',
    'secondary_phone', 'county', 'sub_county', 'ward', 'village', 'landmark',
    'branch', 'gps_link', 'latitude', 'longitude', 'status',
    'hbg_contract_name', 'lead_source', 'contract_type', 'installation_status',
    'actual_receipts_currency', 'actual_receipts', 'hb_sales_person', 'sign_date',
    'created_date', 'comments',
]

FARMERS_TO_MASTER_MAPPING = [
    {
        'source_column': 'Full Name',
        'master_column': 'Customer Name',
        'field': 'customer_name',
        'confidence': 'high',
        'notes': 'Cleaned to uppercase. Bracketed National ID is removed from the name.',
    },
    {
        'source_column': 'ID NUMBER or bracketed ID in Full Name',
        'master_column': 'National ID',
        'field': 'national_id',
        'confidence': 'high',
        'notes': 'Uses ID NUMBER first. If blank, extracts digits from names like Jane Doe [12345678].',
    },
    {
        'source_column': 'Mobile',
        'master_column': 'Primary Phone',
        'field': 'primary_phone',
        'confidence': 'high',
        'notes': 'Normalized to consistent 254 format.',
    },
    {
        'source_column': 'Phone',
        'master_column': 'Secondary Phone',
        'field': 'secondary_phone',
        'confidence': 'high',
        'notes': 'Normalized to consistent 254 format.',
    },
    {
        'source_column': 'HBG Hub',
        'master_column': 'County',
        'field': 'county',
        'confidence': 'high',
        'notes': 'Confirmed mapping. Cleaned to uppercase county name.',
    },
    {
        'source_column': 'Sales Person',
        'master_column': 'HB Sales Person',
        'field': 'hb_sales_person',
        'confidence': 'high',
        'notes': 'Cleaned to uppercase and removes bracketed staff IDs.',
    },
    {
        'source_column': 'Financial Partners',
        'master_column': 'Lead Source',
        'field': 'lead_source',
        'confidence': 'medium',
        'notes': 'Jawabu values become JAWABU. Kept for review until all source types are known.',
    },
    {
        'source_column': 'Actual Receipts',
        'master_column': 'Deposit Paid to HB',
        'field': 'actual_receipts',
        'confidence': 'high',
        'notes': 'Confirmed mapping. Cleaned as a numeric KES amount.',
    },
    {
        'source_column': 'Installation Status',
        'master_column': 'Installation Status',
        'field': 'installation_status',
        'confidence': 'medium',
        'notes': 'Normalized lightly to the master dropdown wording.',
    },
    {
        'source_column': 'HBG Contract Name',
        'master_column': '<ignored>',
        'field': 'hbg_contract_name',
        'confidence': 'high',
        'notes': 'Ignored for master-data writes. Original value remains in raw_data only.',
    },
    {
        'source_column': 'HBG Visit Date',
        'master_column': 'HBG Visit Date',
        'field': 'sign_date',
        'confidence': 'high',
        'notes': 'Use one uniquely named visit-date column. Sign Date remains a supported legacy name.',
    },
    {
        'source_column': 'Created Date',
        'master_column': '<ignored>',
        'field': 'created_date',
        'confidence': 'high',
        'notes': 'Ignored for master-data writes. Original value remains in raw_data only.',
    },
    {
        'source_column': 'COMMENTS',
        'master_column': 'HBG Visit Comment',
        'field': 'comments',
        'confidence': 'medium',
        'notes': 'Cleaned as free text.',
    },
]

MASTER_PREVIEW_HEADERS = [
    'Customer Name', 'National ID', 'Primary Phone', 'Secondary Phone', 'County',
    'Constituency', 'Village', 'Lead Source', 'HB Sales Person', 'HBG Visit Date',
    'HBG Visit Comment', 'Additional Comments', 'Deposit Paid to HB',
    'Installation Status', 'Order No.', 'Import Status', 'Cleaning Notes',
    'Source File', 'Source Row', 'Ignored HBG Contract Name', 'Raw Sign Date',
    'Raw Contract Type', 'Raw Financial Partners',
]

MASTER_SYSTEM_HEADERS = [
    'Master Record ID',
    'Import Batch ID',
    'Source Filename',
    'Source Row',
    'Duplicate Key',
    'Import Status',
    'Review Notes',
    'Reviewed By',
    'Reviewed At',
    'Last Updated At',
]

MASTER_CASE_ID_HEADER = 'Case ID'
MASTER_CASE_ID_DESCRIPTION = 'BACKEND-OWNED: short staff-facing case reference. Exact UUID is retained in hidden Master Record ID.'

MASTER_FIELD_HEADERS = {
    'unit_number': ['Unit Number'],
    'customer_name': ['Customer Name'],
    'national_id': ['National ID'],
    'primary_phone': ['Primary Phone'],
    'secondary_phone': ['Secondary Phone'],
    'branch': ['Branch', 'Branch / Region'],
    'county': ['County'],
    'sub_county': ['Constituency', 'Sub County', 'Sub-County'],
    'ward': ['Ward'],
    'village': ['Village'],
    'landmark': ['Landmark', 'Location & Nearest Landmark'],
    'hbg_contract_name': ['HBG Contract Name', 'Contract Name'],
    'lead_source': ['Lead Source'],
    'hb_sales_person': ['HB Sales Person'],
    'sign_date': ['HBG Visit Date'],
    'comments': ['HBG Visit Comment', 'HBG Comment'],
    # FarmUp actual receipts are the HomeBiogas deposit.  The JBL deposit is
    # owned by the later system export and must never be inferred from this
    # import field.
    'actual_receipts': ['Deposit Paid to HB', 'Deposit Paid to HBG'],
    'actual_receipts_currency': ['Deposit Currency', 'Actual Receipts Currency'],
    'installation_status': ['Installation Status'],
}

MASTER_NORMAL_WRITE_FIELDS = [
    'unit_number', 'customer_name', 'national_id', 'primary_phone', 'secondary_phone', 'branch',
    'county', 'sub_county', 'ward', 'village', 'landmark', 'hbg_contract_name', 'lead_source',
    'hb_sales_person', 'sign_date', 'comments', 'actual_receipts',
    'actual_receipts_currency', 'installation_status',
]


FARMUP_TOKEN_SALT = 'jawabu-farmer-upload'


def create_farmup_review_token(batch_id: str) -> str:
    return signing.dumps({'batch_id': str(batch_id)}, salt=FARMUP_TOKEN_SALT)


def validate_farmup_review_token(batch_id: str, token: str) -> tuple[bool, str]:
    try:
        payload = signing.loads(token or '', salt=FARMUP_TOKEN_SALT, max_age=7 * 24 * 3600)
    except signing.BadSignature:
        return False, 'This farm upload review link is invalid or expired.'
    if str(payload.get('batch_id', '')) != str(batch_id):
        return False, 'This farm upload review link does not match the batch.'
    return True, ''


def build_farmup_review_url(batch_id: str) -> str:
    base_url = getattr(settings, 'APP_BASE_URL', '').rstrip('/')
    if not base_url:
        return ''
    return (
        f"{base_url}/jawabu-farmers/review/?"
        + urlencode({'batch_id': str(batch_id), 'token': create_farmup_review_token(batch_id)})
    )

def build_farmup_mini_app_url(batch_id: str) -> str:
    bot_username = str(getattr(settings, 'TELEGRAM_BOT_USERNAME', '') or '').strip().lstrip('@')
    short_name = str(getattr(settings, 'FARMUP_MINI_APP_SHORT_NAME', '') or '').strip().strip('/')
    if not bot_username or not short_name:
        return ''
    return f"https://t.me/{bot_username}/{short_name}?startapp={create_farmup_start_param(batch_id)}"


def create_farmup_start_param(batch_id: str) -> str:
    payload = {
        'batch_id': str(batch_id),
        'token': create_farmup_review_token(batch_id),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(',', ':')).encode('utf-8')
    ).decode('ascii')
    return encoded.rstrip('=')


def decode_farmup_start_param(start_param: str) -> dict[str, str]:
    value = str(start_param or '').strip()
    if not value:
        return {}
    padding = '=' * (-len(value) % 4)
    try:
        payload = json.loads(
            base64.urlsafe_b64decode((value + padding).encode('ascii')).decode('utf-8')
        )
    except (binascii.Error, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    batch_id = str(payload.get('batch_id', '')).strip()
    token = str(payload.get('token', '')).strip()
    if not batch_id or not token:
        return {}
    return {'batch_id': batch_id, 'token': token}




def create_farmup_review_batch(
    *,
    group_id: str,
    telegram_message_id: str,
    sender: str,
    source_filename: str,
    csv_text: str,
    group_config=None,
) -> tuple[JawabuFarmerUploadBatch, dict]:
    rows, stats = build_cleaned_master_preview(
        io.StringIO(csv_text),
        source_name=source_filename,
    )
    review_rows = []
    for index, row in enumerate(rows, start=1):
        editable = dict(row)
        editable['row_id'] = index
        editable['approved'] = row.get('Import Status') != 'review_needed'
        review_rows.append(editable)
    batch = JawabuFarmerUploadBatch.objects.create(
        group_id=str(group_id),
        telegram_message_id=str(telegram_message_id or ''),
        sender=str(sender or ''),
        source_filename=str(source_filename or 'farmers.csv'),
        total_rows=len(review_rows),
        review_needed=stats.get('review_needed', 0),
        parsed_rows=review_rows,
        mapping=mapping_review_rows(),
    )
    return batch, stats


def flag_farmup_master_sheet_conflicts(
    batch: JawabuFarmerUploadBatch,
    review_rows: list[dict],
    *,
    group_config=None,
) -> dict:
    """Read Master Data and mark upload rows that would preserve conflicting sheet values."""
    workflow = getattr(group_config, 'workflow', None) or {}
    if not workflow.get('master_sync_enabled'):
        return {'enabled': False, 'conflicts': 0, 'errors': []}

    sheet_id = str(workflow.get('master_sheet_id') or getattr(group_config, 'sheet_id', '') or '').strip()
    sheet_name = str(workflow.get('master_sheet_name') or 'Master Data').strip()
    if not sheet_id or not sheet_name:
        return {
            'enabled': True,
            'conflicts': 0,
            'errors': ['Master sheet sync is enabled but master_sheet_id/master_sheet_name is incomplete.'],
        }

    try:
        from core.services.sheets import GoogleSheetsService

        service = GoogleSheetsService.get_instance(sheet_id=sheet_id, sheet_name=sheet_name)
        if not service.is_available():
            raise RuntimeError('Google Sheets service unavailable for Master Data sheet.')
        sheet = service._sheet
        header_row, data_start_row, headers = resolve_master_sheet_layout(sheet, workflow)
        values = sheet.get_all_values()
        header_lookup = header_lookup_from_headers(headers)
        existing = build_master_existing_index(values, header_lookup, data_start_row)
        details = []
        now_text = timezone.localtime().strftime('%d-%m-%Y %H:%M')
        for index, row in enumerate(review_rows, start=1):
            if row.get('approved') is False:
                continue
            if row.get('Import Status') == 'review_needed':
                continue
            cleaned = cleaned_master_row_from_review(row, batch, index, timezone.now())
            row_number = find_master_row_number(cleaned, existing)
            if not row_number:
                continue
            row_values = row_values_for_number(values, row_number, len(headers))
            _change_count, conflict_notes = merge_master_row_values(
                row_values=list(row_values),
                headers=headers,
                header_lookup=header_lookup,
                cleaned=cleaned,
                batch=batch,
                now_text=now_text,
                created=False,
            )
            if not conflict_notes:
                continue
            note = 'Master Data conflict before commit: ' + '; '.join(conflict_notes)
            row['Import Status'] = 'review_needed'
            row['approved'] = False
            row['Cleaning Notes'] = append_note(row.get('Cleaning Notes', ''), note)
            details.append({
                'row_id': row.get('row_id') or index,
                'source_row': row.get('Source Row') or index,
                'row_number': row_number,
                'customer_name': cleaned.get('customer_name') or '',
                'national_id': cleaned.get('national_id') or '',
                'primary_phone': cleaned.get('primary_phone') or '',
                'conflicts': conflict_notes,
            })
        return {'enabled': True, 'conflicts': len(details), 'conflict_details': details[:20], 'errors': []}
    except Exception as exc:  # pragma: no cover - defensive external API handling
        logger.error('Farmup Master Data preflight failed: %s', exc, exc_info=True)
        return {
            'enabled': True,
            'conflicts': 0,
            'errors': [f'Master Data preflight failed: {exc}'],
        }


@transaction.atomic
def commit_farmup_review_batch(
    batch: JawabuFarmerUploadBatch, rows: list[dict], group_config=None, *,
    defer_sheet_sync: bool = False, request_id: str = '', actor=None,
) -> dict:
    if batch.status == 'committed':
        return {
            'success': True,
            'message': 'This batch has already been committed. No duplicate write was made.',
            'committed': 0,
            'skipped': 0,
            'errors': [],
            'review_needed': 0,
            'rows': [],
            'held': 0, 'excluded': 0, 'created': 0, 'updated': 0, 'unchanged': 0,
            'publications': [],
            'sheet_sync': {'success': True, 'enabled': False, 'created': 0, 'updated': 0, 'conflicts': 0, 'errors': []},
        }

    previous_committed = batch.committed_count or 0
    committed = 0
    held = 0
    excluded = 0
    created = 0
    updated = 0
    unchanged = 0
    errors = []
    remaining_rows = []
    committed_display_rows = []
    committed_cleaned_rows = []
    committed_farmers = []
    now = timezone.now()
    for index, row in enumerate(rows, start=1):
        row = dict(row or {})
        row['row_id'] = row.get('row_id') or index
        explicit_disposition = str(row.get('disposition') or '')
        disposition = explicit_disposition or (
            'commit_now' if row.get('approved') else (
                'hold' if row.get('Import Status') == 'review_needed' else 'exclude'
            )
        )
        if disposition in {'committed', 'already_committed', 'excluded'}:
            if disposition == 'already_committed':
                unchanged += 1
            continue
        if disposition == 'exclude':
            row['disposition'] = 'excluded'
            row['approved'] = False
            excluded += 1
            continue
        if disposition == 'hold':
            row['disposition'] = 'hold'
            row['approved'] = False
            held += 1
            remaining_rows.append(row)
            continue
        # A reviewer may explicitly approve an otherwise valid exception
        # (for example, a historical numeric ID outside the usual 7-9 digit
        # range).  Do not confuse that supervised approval with a missing
        # review decision.
        if row.get('Import Status') == 'review_needed' and not row.get('approved'):
            remaining_rows.append(row)
            continue
        if not row.get('approved'):
            held += 1
            row['disposition'] = 'hold'
            remaining_rows.append(row)
            continue
        cleaned = cleaned_master_row_from_review(row, batch, index, now)
        if not cleaned['customer_name']:
            errors.append(f"Row {index}: Customer Name is required.")
            row['Import Status'] = 'review_needed'
            row['Cleaning Notes'] = append_note(row.get('Cleaning Notes', ''), 'Customer Name is required')
            remaining_rows.append(row)
            continue
        validation_notes = farmup_review_validation_notes(row, cleaned)
        if validation_notes:
            errors.append(f"Row {index}: {'; '.join(validation_notes)}.")
            row['Import Status'] = 'review_needed'
            for note in validation_notes:
                row['Cleaning Notes'] = append_note(row.get('Cleaning Notes', ''), note)
            remaining_rows.append(row)
            continue
        if cleaned['primary_phone'] and not is_valid_phone(cleaned['primary_phone']):
            errors.append(f"Row {index}: Primary Phone must be in 254 format.")
            row['Import Status'] = 'review_needed'
            row['Cleaning Notes'] = append_note(row.get('Cleaning Notes', ''), 'Primary Phone must be in 254 format')
            remaining_rows.append(row)
            continue
        if cleaned['secondary_phone'] and not is_valid_phone(cleaned['secondary_phone']):
            errors.append(f"Row {index}: Secondary Phone must be in 254 format.")
            row['Import Status'] = 'review_needed'
            row['Cleaning Notes'] = append_note(row.get('Cleaning Notes', ''), 'Secondary Phone must be in 254 format')
            remaining_rows.append(row)
            continue
        try:
            farmer_created, farmer_status, farmer = upsert_farmer(cleaned, return_instance=True)
        except ValueError as exc:
            errors.append(f"Row {index}: {exc}")
            row['Import Status'] = 'review_needed'
            row['Cleaning Notes'] = append_note(row.get('Cleaning Notes', ''), str(exc))
            remaining_rows.append(row)
            continue
        cleaned['_farmer_created'] = farmer_created
        cleaned['_farmer_status'] = farmer_status
        # Bind every Sheet publication to the immutable canonical record. The
        # uploaded identity fields may legitimately be corrected later and are
        # therefore unsuitable as the long-term row key.
        cleaned['id'] = str(farmer.pk)
        cleaned['hb_deposit_date'] = farmer.hb_deposit_date.isoformat() if farmer.hb_deposit_date else ''
        committed_cleaned_rows.append(cleaned)
        committed_farmers.append(farmer)
        committed += 1
        if farmer_created:
            created += 1
        else:
            updated += 1
        row['Import Status'] = 'active'
        row['disposition'] = 'committed'
        row['approved'] = False
        row['_commit_kind'] = 'created' if farmer_created else 'updated'
        committed_display_rows.append(row)

    publications = []
    if defer_sheet_sync:
        from core.services.portal_publication import publication_payload, reserve_farmer_publication
        for farmer in committed_farmers:
            reserve_farmer_publication(
                farmer, request_id=request_id, requested_by=actor,
                requested_by_label=batch.sender,
                required_capability='portal.farmup.commit',
                extra_metadata={
                    'farmup_worklist_id': str(batch.worklist_id),
                    'farmup_period': batch.period_month.strftime('%Y-%m') if batch.period_month else '',
                },
            )
            publications.append(publication_payload(farmer))
        sheet_sync = {
            'success': True, 'enabled': bool(publications), 'status': 'pending' if publications else 'not_required',
            'created': 0, 'updated': 0, 'conflicts': 0, 'errors': [],
        }
    else:
        sheet_sync = sync_committed_farmup_rows_to_master_sheet(
            batch=batch,
            cleaned_rows=committed_cleaned_rows,
            group_config=group_config,
        )
    sync_errors = sheet_sync.get('errors') or []
    success = not errors and sheet_sync.get('success', True)
    saved_rows = remaining_rows
    if not success and not defer_sheet_sync:
        saved_rows = committed_display_rows + remaining_rows
        for row in committed_display_rows:
            row['Import Status'] = 'review_needed'
            row['disposition'] = 'commit_now'
            row['approved'] = True
            row['Cleaning Notes'] = append_note(
                row.get('Cleaning Notes', ''),
                'Committed locally but Master Data sheet sync needs retry'
            )
    batch.parsed_rows = saved_rows
    batch.committed_count = previous_committed + committed
    batch.skipped_count = int(batch.skipped_count or 0) + excluded
    active_rows = [
        row for row in saved_rows
        if str(row.get('disposition') or '') not in {'committed', 'already_committed', 'excluded'}
    ]
    batch.review_needed = sum(1 for row in active_rows if row.get('Import Status') == 'review_needed')
    batch.status = 'committed' if success and not active_rows else 'pending_review'
    batch.error = '\n'.join((errors + sync_errors)[:20])
    if batch.status == 'committed':
        batch.committed_at = now
    batch.save()
    return {
        'success': success,
        'message': (
            'Selected FarmUp rows committed to Portal.'
            if success
            else 'Some rows still need correction or sheet sync failed.'
        ),
        'committed': committed,
        'skipped': excluded,
        'held': held,
        'excluded': excluded,
        'created': created,
        'updated': updated,
        'unchanged': unchanged,
        'publications': publications,
        'errors': (errors + sync_errors)[:20],
        'review_needed': batch.review_needed,
        'sheet_sync': sheet_sync,
    }


def sync_committed_farmup_rows_to_master_sheet(
    *,
    batch: JawabuFarmerUploadBatch,
    cleaned_rows: list[dict],
    group_config=None,
) -> dict:
    if not cleaned_rows:
        return {'success': True, 'enabled': False, 'created': 0, 'updated': 0, 'conflicts': 0, 'errors': []}
    workflow = getattr(group_config, 'workflow', None) or {}
    if not workflow.get('master_sync_enabled'):
        return {'success': True, 'enabled': False, 'created': 0, 'updated': 0, 'conflicts': 0, 'errors': []}

    sheet_id = str(workflow.get('master_sheet_id') or getattr(group_config, 'sheet_id', '') or '').strip()
    from core.services.requisition_partners import PARTNER_ECO, fulfillment_partner_for_farmer
    from types import SimpleNamespace
    sheet_names = {
        False: str(workflow.get('master_sheet_name') or 'Master Data').strip(),
        True: str(workflow.get('eco_conserve_sheet_name') or 'Eco-conserve').strip(),
    }
    log_sheet_name = str(workflow.get('master_import_log_sheet_name') or '').strip()
    if not sheet_id or not all(sheet_names.values()):
        return {
            'success': False, 'enabled': True, 'created': 0, 'updated': 0, 'conflicts': 0,
            'errors': ['Master sheet sync is enabled but master_sheet_id/master_sheet_name is incomplete.'],
        }

    try:
        from core.services.sheets import GoogleSheetsService

        grouped = {False: [], True: []}
        for cleaned in cleaned_rows:
            eco = fulfillment_partner_for_farmer(SimpleNamespace(
                county=cleaned.get('county'), hb_sales_person=cleaned.get('hb_sales_person'),
            )) == PARTNER_ECO
            grouped[eco].append(cleaned)
        totals = {'created': 0, 'updated': 0, 'conflicts': 0, 'errors': []}
        for eco, rows in grouped.items():
            if not rows:
                continue
            sheet_name = sheet_names[eco]
            service = GoogleSheetsService.get_instance(sheet_id=sheet_id, sheet_name=sheet_name)
            if not service.is_available():
                totals['errors'].append(f'Google Sheets service unavailable for {sheet_name}.')
                continue
            sheet = service._sheet
            header_row, data_start_row, source_headers = resolve_master_sheet_layout(sheet, workflow)
            source_lookup = header_lookup_from_headers(source_headers)
            if not first_existing_header(source_lookup, ['No.']) or not first_existing_header(source_lookup, ['Customer Name']):
                totals['errors'].append(f'{sheet_name} needs No. and Customer Name headers in configured row {header_row}; no case row was written.')
                continue
            headers = ensure_master_system_headers(sheet, header_row, headers=source_headers)
            result = write_rows_to_master_sheet(
                sheet=sheet, headers=headers, header_row=header_row, data_start_row=data_start_row,
                batch=batch, cleaned_rows=rows,
            )
            for key in ('created', 'updated', 'conflicts'):
                totals[key] += result[key]
            totals['errors'].extend(result['errors'])
            if log_sheet_name:
                append_master_import_log(service=service, log_sheet_name=log_sheet_name, batch=batch, result=result)
        return {'success': not totals['errors'], 'enabled': True, **totals}
    except Exception as exc:  # pragma: no cover - defensive external API handling
        logger.error('Farmup Master Data sheet sync failed: %s', exc, exc_info=True)
        return {
            'success': False, 'enabled': True, 'created': 0, 'updated': 0, 'conflicts': 0,
            'errors': [f'Master Data sheet sync failed: {exc}'],
        }


def ensure_master_system_headers(sheet, header_row: int, *, headers: list[str] | None = None) -> list[str]:
    """Append missing named metadata; never relocate or erase existing columns."""
    from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
    headers = ensure_master_case_id_header(sheet, header_row, headers=headers)
    columns = NamedColumns(headers)
    required = ['Unit Number', *MASTER_SYSTEM_HEADERS, 'HB Deposit Date']
    if not any(columns.column(name, required=False) for name in ('Serial No', 'Serial No.', 'Serial Number')):
        required.append('Serial No')
    missing = [name for name in required if not columns.column(name, required=False)]
    if not missing:
        return headers
    assert_columns_unchanged(sheet, columns, header_row=header_row)
    start = len(headers) + 1
    end = len(headers) + len(missing)
    if end > getattr(sheet, 'col_count', end):
        sheet.add_cols(end - sheet.col_count)
    update_sheet_cells(sheet, [(header_row, start + index, name) for index, name in enumerate(missing)])
    for index, name in enumerate(missing):
        if name in MASTER_SYSTEM_HEADERS:
            hide_master_system_columns(sheet, start + index, start + index)
    return [*headers, *missing]


def ensure_master_case_id_header(sheet, header_row: int, *, headers: list[str] | None = None) -> list[str]:
    """Place the staff-facing case reference between No. and Customer Name.

    Existing production sheets are migrated with a column insertion so
    formulas and staff-entered values shift together. Lightweight test/legacy
    adapters without structural-column support retain the hidden exact UUID
    until their sheet schema is upgraded.
    """
    headers = list(headers) if headers is not None else list(sheet.row_values(header_row))
    lookup = header_lookup_from_headers(headers)
    if first_existing_header(lookup, [MASTER_CASE_ID_HEADER]):
        return headers
    number_col = lookup.get(normalize_header('No.'), 0)
    customer_col = lookup.get(normalize_header('Customer Name'), 0)
    if not number_col or not customer_col:
        logger.warning('Master Data Case ID placement needs No. and Customer Name headers')
        return headers
    target_col = number_col + 1
    if customer_col > target_col and not str(headers[target_col - 1] or '').strip():
        sheet.update_cell(header_row, target_col, MASTER_CASE_ID_HEADER)
        if header_row > 1:
            sheet.update_cell(header_row + 1, target_col, MASTER_CASE_ID_DESCRIPTION)
        return list(sheet.row_values(header_row))
    if customer_col == target_col and hasattr(sheet, 'insert_cols'):
        column_values = ['' for _ in range(max(header_row - 1, 0))]
        column_values.append(MASTER_CASE_ID_HEADER)
        if header_row > 1:
            column_values.append(MASTER_CASE_ID_DESCRIPTION)
        sheet.insert_cols([column_values], col=target_col, value_input_option='RAW')
        return list(sheet.row_values(header_row))
    logger.warning(
        'Master Data Case ID column could not be inserted; exact UUID will remain in hidden metadata'
    )
    return headers


def update_sheet_cells(sheet, cells: list[tuple[int, int, str]]) -> None:
    if not cells:
        return
    try:
        from gspread import Cell
        sheet.update_cells([Cell(row, col, value) for row, col, value in cells], value_input_option='RAW')
    except Exception:
        for row, col, value in cells:
            sheet.update_cell(row, col, value)


def hide_master_system_columns(sheet, start_col: int, end_col: int) -> None:
    try:
        sheet_id = sheet.id
        sheet.spreadsheet.batch_update({
            'requests': [{
                'updateDimensionProperties': {
                    'range': {
                        'sheetId': sheet_id,
                        'dimension': 'COLUMNS',
                        'startIndex': start_col - 1,
                        'endIndex': end_col,
                    },
                    'properties': {'hiddenByUser': True},
                    'fields': 'hiddenByUser',
                }
            }]
        })
    except Exception as exc:  # pragma: no cover - optional presentation step
        logger.warning('Could not hide Master Data system columns: %s', exc)


def write_rows_to_master_sheet(
    *,
    sheet,
    headers: list[str],
    header_row: int,
    data_start_row: int,
    batch: JawabuFarmerUploadBatch,
    cleaned_rows: list[dict],
) -> dict:
    values = sheet.get_all_values()
    allocation_values = None
    original_values = [list(row) for row in values]
    header_lookup = header_lookup_from_headers(headers)
    existing = build_master_existing_index(values, header_lookup, data_start_row)
    created = updated = conflicts = overwritten = 0
    errors = []
    conflict_details = []
    overwrite_details = []
    pending_updates = []
    deposit_repairs = []
    now_text = timezone.localtime().strftime('%d-%m-%Y %H:%M')
    for cleaned in cleaned_rows:
        try:
            row_number = find_master_row_number(cleaned, existing)
            if row_number:
                row_values = row_values_for_number(values, row_number, len(headers))
                change_count, conflict_notes = merge_master_row_values(
                    row_values=row_values,
                    headers=headers,
                    header_lookup=header_lookup,
                    cleaned=cleaned,
                    batch=batch,
                    now_text=now_text,
                    created=False,
                )
                if conflict_notes:
                    overwritten += 1
                    overwrite_details.append({
                        'row_number': row_number,
                        'customer_name': cleaned.get('customer_name') or '',
                        'national_id': cleaned.get('national_id') or '',
                        'primary_phone': cleaned.get('primary_phone') or '',
                        'duplicate_key': cleaned.get('duplicate_key') or '',
                        'overwritten_fields': conflict_notes,
                    })
                if change_count:
                    pending_updates.append((row_number, row_values))
                    values = pad_values_to_row(values, row_number, len(headers))
                    values[row_number - 1] = row_values
                    updated += 1
                else:
                    deposit_repairs.append((row_number, row_values))
                continue

            if allocation_values is None:
                allocation_values = sheet.get_all_values(value_render_option='FORMULA')
            row_number = next_master_append_row(allocation_values, header_lookup, data_start_row)
            row_values = [''] * len(headers)
            # Display numbers count cases, not physical rows (a partner move
            # may leave a blank row in either tab).
            set_header_value(row_values, header_lookup, 'No.', next_master_case_number(values, header_lookup, data_start_row))
            merge_master_row_values(
                row_values=row_values,
                headers=headers,
                header_lookup=header_lookup,
                cleaned=cleaned,
                batch=batch,
                now_text=now_text,
                created=True,
            )
            pending_updates.append((row_number, row_values))
            values = pad_values_to_row(values, row_number, len(headers))
            values[row_number - 1] = row_values
            allocation_values = pad_values_to_row(allocation_values, row_number, len(headers))
            allocation_values[row_number - 1] = row_values
            add_master_index_row(existing, row_number, row_values, header_lookup)
            created += 1
        except Exception as exc:  # pragma: no cover - defensive per-row handling
            errors.append(f"{cleaned.get('customer_name') or cleaned.get('national_id') or 'row'}: {exc}")
    if pending_updates:
        try:
            batch_update_master_sheet_rows(
                sheet,
                pending_updates,
                len(headers),
                headers=headers, header_row=header_row,
                previous_values=original_values,
                date_indexes=master_date_column_indexes(headers),
                datetime_indexes=master_datetime_column_indexes(headers),
                deposit_indexes=master_hbg_deposit_column_indexes(headers),
            )
            repair_master_sheet_numbers(sheet, header_lookup, data_start_row)
        except Exception as exc:  # pragma: no cover - defensive external API handling
            errors.append(f'Master Data batch write failed: {exc}')
    if deposit_repairs:
        try:
            write_master_hbg_deposit_cells(
                sheet, deposit_repairs, master_hbg_deposit_column_indexes(headers), headers=headers,
            )
        except Exception as exc:  # pragma: no cover - defensive external API handling
            errors.append(f'Master Data deposit format repair failed: {exc}')
    return {
        'created': created,
        'updated': updated,
        'conflicts': conflicts,
        'conflict_details': conflict_details[:20],
        'overwritten': overwritten,
        'overwrite_details': overwrite_details[:20],
        'errors': errors[:20],
    }


MASTER_DATE_HEADERS = {
    'hb deposit date',
    'hbg visit date',
    'homebiogas visit date',
    'sign date',
    'jawabu visit date',
    'jbl visit date',
    'date visited',
    'installation date',
    'installation date / scheduled / estimated date',
    'commissioning date',
    'deferred until',
    'requisition date',
    'jawabu requisition date',
    'invoice date',
    'hbg invoice date',
}

MASTER_DATETIME_HEADERS = {
    'reviewed at', 'last updated at', 'credit decided at',
    'credit decision date', 'final decided at', 'decision date',
}

MASTER_HBG_DEPOSIT_HEADERS = {
    'deposit paid to hb',
    'deposit paid to hbg',
    'deposit / hb',
}

MASTER_MONEY_HEADERS = MASTER_HBG_DEPOSIT_HEADERS | {
    'deposit paid to jbl', 'deposit / jbl', 'lgf balance', 'invoice amount',
    'total amount', 'discount', 'payment', 'balance due',
}


def master_date_column_indexes(headers: list[str]) -> list[int]:
    """Return zero-based Master Data columns that must be true spreadsheet dates."""
    return [
        index for index, header in enumerate(headers)
        if normalize_header(header) in {normalize_header(value) for value in MASTER_DATE_HEADERS}
    ]


def master_datetime_column_indexes(headers: list[str]) -> list[int]:
    return [index for index, header in enumerate(headers)
            if normalize_header(header) in {normalize_header(value) for value in MASTER_DATETIME_HEADERS}]


def master_hbg_deposit_column_indexes(headers: list[str]) -> list[int]:
    """Return monetary projection columns (legacy name retained for callers)."""
    return [
        index for index, header in enumerate(headers)
        if normalize_header(header) in {normalize_header(value) for value in MASTER_MONEY_HEADERS}
    ]


def _numeric_sheet_money(value, *, preserve_cents=False):
    """Project whole KES by default; preserve cents for actual JBL receipts."""
    from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

    if value in (None, ''):
        return ''
    try:
        text = re.sub(r'^(?:KES|KSHS?)\s*', '', str(value).strip(), flags=re.IGNORECASE)
        amount = value if isinstance(value, Decimal) else Decimal(text.replace(',', ''))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError('Sheet amount is not a valid monetary amount.') from exc
    if not amount.is_finite():
        raise ValueError('Sheet amount is not a valid monetary amount.')
    if preserve_cents:
        return format(amount.quantize(Decimal('.01')), '.2f')
    return int(amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _master_date_value(value, *, with_time=False):
    from datetime import datetime
    from core.services.jawabu_validation import parse_business_date

    if value in (None, ''):
        return ''
    if isinstance(value, datetime):
        return value.strftime('%d-%b-%Y %H:%M') if with_time else value.strftime('%d-%b-%Y')
    text = str(value).strip().lstrip("'`").strip()
    if with_time:
        for pattern in ('%d-%m-%Y %H:%M', '%d-%b-%Y %H:%M', '%d-%B-%Y %H:%M', '%Y-%m-%d %H:%M'):
            try:
                return datetime.strptime(text, pattern).strftime('%d-%b-%Y %H:%M')
            except ValueError:
                pass
    parsed = parse_business_date(text)
    return parsed.strftime('%d-%b-%Y') if parsed else text


def write_master_date_cells(
    sheet, updates: list[tuple[int, list]], date_indexes: list[int],
    datetime_indexes: list[int] | None = None,
) -> None:
    """Rewrite date cells with USER_ENTERED so Sheets/Excel can group dates.

    The surrounding Master Data row deliberately uses RAW writes because staff
    text and formula-adjacent columns must not be reinterpreted.  Date columns
    are the exception: a RAW string is stored as text (often with a hidden
    leading apostrophe), so they are written in one USER_ENTERED batch and
    formatted explicitly as ``d-mmm-yyyy``.
    """
    datetime_indexes = datetime_indexes or []
    if not updates or not (date_indexes or datetime_indexes):
        return
    payload = []
    for row_number, row_values in updates:
        for index in [*date_indexes, *datetime_indexes]:
            value = row_values[index] if index < len(row_values) else ''
            payload.append({
                'range': f'{col_letter(index + 1)}{row_number}:{col_letter(index + 1)}{row_number}',
                'values': [[_master_date_value(value, with_time=index in datetime_indexes)]],
            })
    if not payload:
        return
    try:
        sheet.batch_update(payload, value_input_option='USER_ENTERED')
    except (AttributeError, TypeError):
        # Keep lightweight fake sheets and older gspread versions compatible.
        for item in payload:
            sheet.update(item['range'], item['values'], value_input_option='USER_ENTERED')

    _format_master_columns(sheet, updates, [
        *[(index, 'DATE', REGISTER_DATE_PATTERN) for index in date_indexes],
        *[(index, 'DATE_TIME', REGISTER_DATETIME_PATTERN) for index in datetime_indexes],
    ])


def write_master_hbg_deposit_cells(
    sheet, updates: list[tuple[int, list]], deposit_indexes: list[int], *, headers=None,
) -> None:
    """Type Master/Eco amounts, retaining cents in the JBL receipt column."""
    if not updates or not deposit_indexes:
        return
    payload = []
    for row_number, row_values in updates:
        for index in deposit_indexes:
            value = row_values[index] if index < len(row_values) else ''
            payload.append({
                'range': f'{col_letter(index + 1)}{row_number}:{col_letter(index + 1)}{row_number}',
                'values': [[_numeric_sheet_money(value, preserve_cents=bool(headers) and normalize_header(headers[index]) in {'deposit paid to jbl', 'deposit / jbl'})]],
            })
    try:
        sheet.batch_update(payload, value_input_option='USER_ENTERED')
    except (AttributeError, TypeError):
        for item in payload:
            sheet.update(item['range'], item['values'], value_input_option='USER_ENTERED')

    _format_master_columns(sheet, updates, [
        (index, 'NUMBER', '0.00' if headers and normalize_header(headers[index]) in {'deposit paid to jbl', 'deposit / jbl'} else '0') for index in deposit_indexes
    ])


def _format_master_columns(sheet, updates: list[tuple[int, list]], formats: list[tuple[int, str, str]]) -> None:
    """Apply all column formats in one Sheets request, with a safe fallback."""
    if not updates or not formats:
        return
    rows = [row_number for row_number, _ in updates]
    start_row, end_row = min(rows), max(rows)
    spreadsheet = getattr(sheet, 'spreadsheet', None)
    if spreadsheet is not None and hasattr(spreadsheet, 'batch_update') and getattr(sheet, 'id', None) is not None:
        try:
            spreadsheet.batch_update({'requests': [{
                'repeatCell': {
                    'range': {
                        'sheetId': sheet.id,
                        'startRowIndex': start_row - 1,
                        'endRowIndex': end_row,
                        'startColumnIndex': index,
                        'endColumnIndex': index + 1,
                    },
                    'cell': {'userEnteredFormat': {'numberFormat': {'type': number_type, 'pattern': pattern}}},
                    'fields': 'userEnteredFormat.numberFormat',
                }
            } for index, number_type, pattern in formats]})
            return
        except Exception:  # pragma: no cover - formatting is best effort
            logger.debug('Could not batch-format Master Data columns', exc_info=True)
    if hasattr(sheet, 'format'):
        for index, number_type, pattern in formats:
            column = col_letter(index + 1)
            try:
                sheet.format(
                    f'{column}{start_row}:{column}{end_row}',
                    {'numberFormat': {'type': number_type, 'pattern': pattern}},
                )
            except Exception:  # pragma: no cover - formatting is best effort
                logger.debug('Could not format Master Data column %s', column, exc_info=True)


def batch_update_master_sheet_rows(
    sheet,
    updates: list[tuple[int, list]],
    width: int,
    *,
    headers: list[str],
    header_row: int,
    previous_values: list[list],
    date_indexes: list[int] | None = None,
    datetime_indexes: list[int] | None = None,
    deposit_indexes: list[int] | None = None,
) -> None:
    if not updates:
        return
    from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
    columns = NamedColumns(headers)
    for _, row in updates:
        columns.validate_row(row)
    if width != len(headers):
        raise ValueError('The row width must match the named worksheet schema.')
    payload = []
    for row_number, row in updates:
        previous = previous_values[row_number - 1] if row_number <= len(previous_values) else []
        for index, value in enumerate(row):
            if not columns.fingerprint[index] or value == (previous[index] if index < len(previous) else ''):
                continue
            cell = f'{col_letter(columns.column(headers[index]))}{row_number}'
            payload.append({'range': f'{cell}:{cell}', 'values': [[value]]})
    assert_columns_unchanged(sheet, columns, header_row=header_row)
    if payload:
        sheet.batch_update(payload, value_input_option='RAW')
    assert_columns_unchanged(sheet, columns, header_row=header_row)
    write_master_date_cells(sheet, updates, date_indexes or [], datetime_indexes)
    assert_columns_unchanged(sheet, columns, header_row=header_row)
    write_master_hbg_deposit_cells(sheet, updates, deposit_indexes or [], headers=headers)


def compact_master_sheet_updates(updates: list[tuple[int, list]]) -> list[tuple[int, list[list]]]:
    ordered = sorted(updates, key=lambda item: item[0])
    blocks = []
    current_start = None
    current_rows = []
    previous_row = None
    for row_number, row_values in ordered:
        if current_start is None:
            current_start = row_number
            current_rows = [row_values]
        elif previous_row is not None and row_number == previous_row + 1:
            current_rows.append(row_values)
        else:
            blocks.append((current_start, current_rows))
            current_start = row_number
            current_rows = [row_values]
        previous_row = row_number
    if current_start is not None:
        blocks.append((current_start, current_rows))
    return blocks


def merge_master_row_values(
    *,
    row_values: list,
    headers: list[str],
    header_lookup: dict[str, int],
    cleaned: dict,
    batch: JawabuFarmerUploadBatch,
    now_text: str,
    created: bool,
) -> tuple[int, list[str]]:
    before = list(row_values)
    conflict_notes = []
    for field in MASTER_NORMAL_WRITE_FIELDS:
        target_header = first_existing_header(header_lookup, MASTER_FIELD_HEADERS[field])
        if not target_header:
            continue
        new_value = cleaned.get(field, '')
        if new_value in (None, ''):
            continue
        idx = header_lookup[normalize_header(target_header)] - 1
        current = row_values[idx] if idx < len(row_values) else ''
        if not master_values_equivalent(field, current, new_value, cleaned) and str(current or '').strip():
            conflict_notes.append(f"{target_header}: sheet '{current}' replaced by Django '{new_value}'")
        row_values[idx] = new_value

    status = 'created' if created else 'updated'
    record_id = str(cleaned.get('id') or cleaned.get('duplicate_key') or '')
    from core.services.jawabu_case_reference import display_case_reference
    set_header_value(row_values, header_lookup, MASTER_CASE_ID_HEADER, display_case_reference(record_id))
    set_header_value(row_values, header_lookup, 'Master Record ID', record_id)
    if 'hb_deposit_date' in cleaned:
        set_header_value(row_values, header_lookup, 'HB Deposit Date', cleaned['hb_deposit_date'] or '')
    set_header_value(row_values, header_lookup, 'Import Batch ID', str(batch.id))
    set_header_value(row_values, header_lookup, 'Source Filename', batch.source_filename)
    set_header_value(row_values, header_lookup, 'Source Row', cleaned.get('source_row_number') or '')
    set_header_value(row_values, header_lookup, 'Duplicate Key', cleaned.get('duplicate_key') or '')
    set_header_value(row_values, header_lookup, 'Import Status', status)
    set_header_value(row_values, header_lookup, 'Review Notes', cleaned.get('cleaning_notes') or '')
    set_header_value(row_values, header_lookup, 'Reviewed By', batch.sender)
    set_header_value(row_values, header_lookup, 'Reviewed At', now_text)
    set_header_value(row_values, header_lookup, 'Last Updated At', now_text)
    return sum(1 for old, new in zip(before, row_values) if str(old or '') != str(new or '')), conflict_notes


def append_master_import_log(*, service, log_sheet_name: str, batch: JawabuFarmerUploadBatch, result: dict) -> None:
    try:
        spreadsheet = service._client.open_by_key(service._sheet_id)
        try:
            sheet = spreadsheet.worksheet(log_sheet_name)
        except Exception:
            sheet = spreadsheet.add_worksheet(title=log_sheet_name, rows=100, cols=10)
            sheet.update('A1:J1', [[
                'Batch ID', 'Source Filename', 'Group ID', 'Uploaded By', 'Committed At',
                'Total Rows', 'Created', 'Updated', 'Conflicts', 'Errors',
            ]])
        from core.services.sheet_columns import append_named_rows
        names = ['Batch ID', 'Source Filename', 'Group ID', 'Uploaded By', 'Committed At',
                 'Total Rows', 'Created', 'Updated', 'Conflicts', 'Errors']
        values = [
            str(batch.id), batch.source_filename, batch.group_id, batch.sender,
            _master_date_value(timezone.localtime(), with_time=True).lstrip('0'), batch.total_rows,
            result.get('created', 0), result.get('updated', 0), result.get('conflicts', 0),
            '; '.join(result.get('errors') or []),
        ]
        response = append_named_rows(sheet, [dict(zip(names, values))])
        # Format only the acknowledged append, even if another upload followed it.
        area = (response or {}).get('updates', {}).get('updatedRange', '')
        match = re.search(r'![A-Z]+(\d+)(?::[A-Z]+\d+)?$', area)
        if match:
            from core.services.sheet_columns import read_named_columns
            index = read_named_columns(sheet).column('Committed At') - 1
            _format_master_columns(sheet, [(int(match[1]), values)], [(index, 'DATE_TIME', REGISTER_DATETIME_PATTERN)])
    except Exception as exc:  # pragma: no cover - optional audit log
        logger.warning('Could not append Farmers Upload Log row: %s', exc, exc_info=True)


def header_lookup_from_headers(headers: list[str]) -> dict[str, int]:
    from core.services.sheet_columns import NamedColumns
    return NamedColumns(headers).lookup(normalize_header)


def first_existing_header(header_lookup: dict[str, int], candidates: list[str]) -> str:
    from core.services.sheet_columns import SheetColumnError
    matches = [candidate for candidate in candidates if normalize_header(candidate) in header_lookup]
    if len({header_lookup[normalize_header(candidate)] for candidate in matches}) > 1:
        raise SheetColumnError('More than one column matches ' + ', '.join(candidates) + '. Keep one named field.')
    return matches[0] if matches else ''


def resolve_master_sheet_layout(sheet, workflow: dict) -> tuple[int, int, list[str]]:
    """Prefer the row-1/row-2 layout when the tab itself proves it is present.

    Saved group configurations may still contain the historical 3/5 layout.
    Never infer row 1 from a blank or unrelated first row: such tabs retain
    their explicit legacy configuration until their headers are moved.
    """
    first_headers = list(sheet.row_values(1))
    first_lookup = header_lookup_from_headers(first_headers) if any(first_headers) else {}
    if first_existing_header(first_lookup, ['No.']) and first_existing_header(first_lookup, ['Customer Name']):
        return 1, 2, first_headers
    header_row = positive_int((workflow or {}).get('master_header_row'), 1)
    data_start_row = positive_int((workflow or {}).get('master_data_start_row'), header_row + 1)
    headers = first_headers if header_row == 1 else list(sheet.row_values(header_row))
    header_lookup_from_headers(headers)
    return header_row, data_start_row, headers


def row_values_for_number(values: list[list[str]], row_number: int, width: int) -> list[str]:
    if row_number - 1 < len(values):
        row_values = list(values[row_number - 1])
    else:
        row_values = []
    return row_values + [''] * (width - len(row_values))


def pad_values_to_row(values: list[list[str]], row_number: int, width: int) -> list[list[str]]:
    while len(values) < row_number:
        values.append([''] * width)
    return values


def next_master_append_row(values: list[list[str]], header_lookup: dict[str, int], data_start_row: int) -> int:
    """Use the first entirely empty data row, including gaps left by deletion."""
    for row_number, row in enumerate(values[data_start_row - 1:], start=data_start_row):
        if not any(str(cell if cell is not None else '').strip() for cell in row):
            return row_number
    return max(len(values)+1,data_start_row)


def next_master_case_number(values: list[list[str]], header_lookup: dict[str, int], data_start_row: int) -> int:
    name_col = header_lookup.get(normalize_header('Customer Name'))
    if not name_col:
        return 1
    return 1 + sum(
        1 for row in values[data_start_row - 1:]
        if name_col <= len(row) and str(row[name_col - 1] or '').strip()
    )


def master_sheet_number_changes(sheet, header_lookup: dict[str, int], data_start_row: int) -> list[dict]:
    """Plan consecutive per-tab numbering without moving or editing case rows."""
    number_col = header_lookup.get(normalize_header('No.'))
    name_col = header_lookup.get(normalize_header('Customer Name'))
    if not number_col or not name_col:
        return []
    changes = []
    ordinal = 0
    numbers, names = sheet.batch_get([f'{col_letter(i)}{data_start_row}:{col_letter(i)}'
                                      for i in (number_col, name_col)], major_dimension='COLUMNS')
    numbers = numbers[0] if numbers else []
    for offset, name in enumerate(names[0] if names else []):
        row_number = data_start_row + offset
        if not str(name or '').strip():
            continue
        ordinal += 1
        if offset < len(numbers) and str(numbers[offset] or '').strip() == str(ordinal):
            continue
        cell = f'{col_letter(number_col)}{row_number}'
        changes.append({'range': f'{cell}:{cell}', 'values': [[ordinal]]})
    return changes


def repair_master_sheet_numbers(sheet, header_lookup: dict[str, int], data_start_row: int) -> int:
    """Repair only No. cells; keep staff data and case-row pointers intact."""
    changes = master_sheet_number_changes(sheet, header_lookup, data_start_row)
    for start in range(0, len(changes), 200):
        sheet.batch_update(changes[start:start + 200], value_input_option='RAW')
    return len(changes)


def build_master_existing_index(values: list[list[str]], header_lookup: dict[str, int], data_start_row: int) -> dict[str, int]:
    existing = {}
    for row_number, row_values in enumerate(values[data_start_row - 1:], start=data_start_row):
        add_master_index_row(existing, row_number, row_values, header_lookup)
    return existing


def add_master_index_row(existing: dict[str, int], row_number: int, row_values: list, header_lookup: dict[str, int]) -> None:
    for header in ('Master Record ID', MASTER_CASE_ID_HEADER):
        record_id = header_row_value(row_values, header_lookup, header).casefold()
        if record_id:
            existing.setdefault(f'record_id:{record_id}', row_number)
    duplicate_key = header_row_value(row_values, header_lookup, 'Duplicate Key')
    if duplicate_key:
        existing[f'duplicate_key:{duplicate_key}'] = row_number
    national_id = header_row_value(row_values, header_lookup, 'National ID')
    primary_phone = header_row_value(row_values, header_lookup, 'Primary Phone')
    if national_id and primary_phone:
        existing[f'id_phone:{national_id}|{primary_phone}'] = row_number
    if national_id:
        existing.setdefault(f'id:{national_id}', row_number)
    if primary_phone:
        existing.setdefault(f'phone:{primary_phone}', row_number)


def find_master_row_number(cleaned: dict, existing: dict[str, int]) -> int:
    record_id = str(cleaned.get('id') or '').strip().casefold()
    duplicate_key = cleaned.get('duplicate_key') or ''
    national_id = cleaned.get('national_id') or ''
    primary_phone = cleaned.get('primary_phone') or ''
    for key in (
        f'record_id:{record_id}' if record_id else '',
        f'duplicate_key:{duplicate_key}' if duplicate_key else '',
        f'id_phone:{national_id}|{primary_phone}' if national_id and primary_phone else '',
        f'id:{national_id}' if national_id else '',
        f'phone:{primary_phone}' if primary_phone else '',
    ):
        if key and key in existing:
            return existing[key]
    return 0


def header_row_value(row_values: list, header_lookup: dict[str, int], header: str) -> str:
    index = header_lookup.get(normalize_header(header), 0) - 1
    if index < 0 or index >= len(row_values):
        return ''
    return str(row_values[index] or '').strip()


def set_header_value(row_values: list, header_lookup: dict[str, int], header: str, value) -> None:
    index = header_lookup.get(normalize_header(header), 0) - 1
    if index < 0:
        return
    if index >= len(row_values):
        row_values.extend([''] * (index - len(row_values) + 1))
    row_values[index] = '' if value is None else value


def evidence_links(farmers):
    from core.models import MediaAttachment

    links = {}
    files = MediaAttachment.objects.filter(
        jawabu_farmer__in=farmers, upload_status='success', drive_url__startswith='https://drive.google.com/',
    ).values_list('jawabu_farmer_id', 'original_filename', 'drive_url')
    for case_id, name, url in files:
        mapping = links.setdefault(case_id, {})
        mapping[url] = url
        if name and mapping.setdefault(name, url) != url:
            mapping[name] = None
    return links


def _evidence_runs(text, links):
    names = [name for name, url in links.items() if url and name in text]
    if not names:
        return []
    runs = []
    pattern = r'(?<![\w.-])(?:' + '|'.join(map(re.escape, sorted(names, key=len, reverse=True))) + r')(?![\w.-])'
    for match in re.finditer(pattern, text):
        # Sheets counts UTF-16 units, including text preceding a link.
        start = len(text[:match.start()].encode('utf-16-le')) // 2
        runs.append({'startIndex': start, 'format': {'link': {'uri': links[match.group()]}}})
        if match.end() < len(text):
            runs.append({'startIndex': start + len(match.group().encode('utf-16-le')) // 2, 'format': {}})
    return runs


def update_master_sheet_row(
    sheet,
    row_number: int,
    row_values: list,
    *,
    headers: list[str],
    header_row: int,
    changed_headers: Iterable[str],
    links=None,
    date_indexes: list[int] | None = None,
    datetime_indexes: list[int] | None = None,
    deposit_indexes: list[int] | None = None,
) -> None:
    from core.services.sheet_columns import NamedColumns, assert_columns_unchanged, verify_cells
    requests, expected = master_cell_requests(sheet.id, row_number, row_values, headers, changed_headers,
                                              date_indexes, datetime_indexes, deposit_indexes, links)
    assert_columns_unchanged(sheet, NamedColumns(headers), header_row=header_row)
    if requests:
        sheet.spreadsheet.batch_update({'requests': requests})
    verify_cells(sheet, row_number, expected)


def master_cell_requests(sheet_id, row_number, row_values, headers, changed_headers,
                         date_indexes, datetime_indexes, deposit_indexes, links=None):
    from core.services.sheet_columns import NamedColumns
    columns = NamedColumns(headers)
    normalized_columns = columns.lookup(normalize_header)
    columns.validate_row(row_values)
    expected, requests = {}, []
    changed = dict.fromkeys(changed_headers)
    media_headers = {'media urls', 'drive links', 'laf visit media'}
    for name in changed:
        column = normalized_columns.get(normalize_header(name)) or columns.column(name)
        index = column - 1
        value = row_values[index]
        number_format = None
        if index in (date_indexes or ()) or index in (datetime_indexes or ()):
            timed = index in (datetime_indexes or ())
            text = _master_date_value(value, with_time=timed)
            number_format = {'type': 'DATE_TIME' if timed else 'DATE',
                             'pattern': REGISTER_DATETIME_PATTERN if timed else REGISTER_DATE_PATTERN}
            try:
                stamp = datetime.strptime(text, '%d-%b-%Y %H:%M' if timed else '%d-%b-%Y')
            except ValueError:
                value = text
            else:
                value = (stamp - datetime(1899, 12, 30)).total_seconds() / 86400
        elif index in (deposit_indexes or ()):
            cents = normalize_header(headers[index]) in {'deposit paid to jbl', 'deposit / jbl'}
            value = _numeric_sheet_money(value, preserve_cents=cents)
            number_format = {'type': 'NUMBER', 'pattern': '0.00' if cents else '0'}
            if cents and value != '':
                # Convert only the quantized wire value to Sheets' numeric type.
                value = float(value)
        expected[index] = value
        entered = {'numberValue': value} if isinstance(value, (int, float)) else {'stringValue': str(value if value is not None else '')}
        cell = {'userEnteredValue': entered}
        fields = 'userEnteredValue'
        header = normalize_header(headers[index])
        if 'stringValue' in entered and ('comment' in header or header in media_headers):
            cell['textFormatRuns'] = _evidence_runs(entered['stringValue'], links or {})
            fields += ',textFormatRuns'
        if number_format:
            cell['userEnteredFormat'] = {'numberFormat': number_format}
            fields += ',userEnteredFormat.numberFormat'
        requests.append({'updateCells': {
            'start': {'sheetId': sheet_id, 'rowIndex': row_number - 1, 'columnIndex': index},
            'rows': [{'values': [cell]}], 'fields': fields,
        }})
    # Drive can finish after the comment was published. Refresh just the links.
    changed_keys = {normalize_header(name) for name in changed}
    if links and changed_keys & media_headers:
        for index, header in enumerate(headers):
            key = normalize_header(header)
            if key in changed_keys or key not in {'additional comments', 'jbl visit comment', 'jawabu visit comment', 'bro comment'}:
                continue
            runs = _evidence_runs(str(row_values[index]), links)
            if runs:
                requests.append({'updateCells': {
                    'start': {'sheetId': sheet_id, 'rowIndex': row_number - 1, 'columnIndex': index},
                    'rows': [{'values': [{'textFormatRuns': runs}]}], 'fields': 'textFormatRuns',
                }})
    return requests, expected


def write_master_typed_cells(
    sheet, updates: list[tuple[int, list]], date_indexes: list[int],
    datetime_indexes: list[int], money_indexes: list[int],
    *, headers: list[str], header_row: int,
) -> None:
    """Write dates and money in one values batch, then format in one batch.

    Portal publishes one row at a time. Combining these calls cuts a normal
    publication from five Google writes to three without changing the RAW
    text row or Sheets' USER_ENTERED date and money interpretation.
    """
    if not updates:
        return
    from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
    columns = NamedColumns(headers)
    for index in [*date_indexes, *datetime_indexes, *money_indexes]:
        if index >= len(headers) or not columns.fingerprint[index]:
            raise ValueError('Typed values require a named worksheet column.')
    payload = []
    for row_number, row_values in updates:
        for index in [*date_indexes, *datetime_indexes]:
            value = row_values[index] if index < len(row_values) else ''
            payload.append({
                'range': f'{col_letter(index + 1)}{row_number}:{col_letter(index + 1)}{row_number}',
                'values': [[_master_date_value(value, with_time=index in datetime_indexes)]],
            })
        for index in money_indexes:
            value = row_values[index] if index < len(row_values) else ''
            payload.append({
                'range': f'{col_letter(index + 1)}{row_number}:{col_letter(index + 1)}{row_number}',
                'values': [[_numeric_sheet_money(value, preserve_cents=bool(headers) and normalize_header(headers[index]) in {'deposit paid to jbl', 'deposit / jbl'})]],
            })
    if not payload:
        return
    try:
        assert_columns_unchanged(sheet, columns, header_row=header_row)
        sheet.batch_update(payload, value_input_option='USER_ENTERED')
    except (AttributeError, TypeError):
        for item in payload:
            assert_columns_unchanged(sheet, columns, header_row=header_row)
            sheet.update(item['range'], item['values'], value_input_option='USER_ENTERED')
    assert_columns_unchanged(sheet, columns, header_row=header_row)
    _format_master_columns(sheet, updates, [
        *[(index, 'DATE', REGISTER_DATE_PATTERN) for index in date_indexes],
        *[(index, 'DATE_TIME', REGISTER_DATETIME_PATTERN) for index in datetime_indexes],
        *[(index, 'NUMBER', '0.00' if normalize_header(headers[index]) in {'deposit paid to jbl', 'deposit / jbl'} else '0') for index in money_indexes],
    ])


def values_equivalent(left, right) -> bool:
    return clean_text(left).casefold() == clean_text(right).casefold()


def master_values_equivalent(field: str, current, new_value, cleaned: dict) -> bool:
    if values_equivalent(current, new_value):
        return True
    if field != 'customer_name':
        return False
    current_text = clean_text(current)
    bracketed_id = extract_bracketed_id(current_text)
    if not bracketed_id:
        return False
    upload_id = clean_national_id(cleaned.get('national_id', ''))
    if not upload_id or bracketed_id != upload_id:
        return False
    return values_equivalent(remove_bracketed_id(current_text), new_value)


def positive_int(value, default: int) -> int:
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        return default


def col_letter(col_index: int) -> str:
    letters = ''
    while col_index > 0:
        col_index, rem = divmod(col_index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def cleaned_master_row_from_review(
    row: dict,
    batch: JawabuFarmerUploadBatch,
    index: int,
    imported_at,
) -> dict:
    customer_name = clean_name(row.get('Customer Name', ''))
    national_id = clean_national_id(row.get('National ID', ''))
    primary_phone = normalise_phone(row.get('Primary Phone', ''))
    secondary_phone = normalise_phone(row.get('Secondary Phone', ''))
    county = normalise_county(row.get('County', '')).upper()
    duplicate_key = jawabu_duplicate_key(national_id, primary_phone, customer_name)
    raw_data = {
        'review_row': row,
        'upload_batch_id': str(batch.id),
        'source_filename': batch.source_filename,
    }
    return {
        'source': 'jawabu_farmup_review',
        'source_name': batch.source_filename,
        'source_row_number': int(row.get('Source Row') or index),
        'source_fingerprint': row_fingerprint(raw_data),
        'external_id': '',
        'customer_name': customer_name,
        'national_id': national_id,
        'primary_phone': primary_phone,
        'secondary_phone': secondary_phone,
        'county': county,
        'sub_county': clean_text(row.get('Constituency', '')).upper(),
        'ward': '',
        'village': clean_text(row.get('Village', '')).upper(),
        'landmark': '',
        # Branch is populated later from the authoritative system export.
        # FarmUp must never infer or overwrite operational routing data.
        'branch': '',
        'gps_link': '',
        'latitude': '',
        'longitude': '',
        'hbg_contract_name': '',
        'lead_source': clean_lead_source(row.get('Lead Source', '')),
        'contract_type': clean_text(row.get('Raw Contract Type', '')),
        'installation_status': clean_installation_status(row.get('Installation Status', '')),
        'actual_receipts_currency': 'KES' if row.get('Deposit Paid to HB') else '',
        'actual_receipts': clean_decimal(row.get('Deposit Paid to HB', '')),
        'hb_sales_person': clean_sales_person(row.get('HB Sales Person', '')),
        'sign_date': clean_date(row.get('HBG Visit Date', '')),
        'created_date': '',
        # FarmUp comments describe the HBG visit itself.  The separate
        # Additional Comments column is a backend-owned chronological JBL
        # workflow history and must not be re-imported as fresh source data.
        'comments': clean_text(row.get('HBG Visit Comment', '') or row.get('HBG Comment', '')),
        'duplicate_key': duplicate_key,
        'status': 'active',
        'cleaning_notes': clean_text(row.get('Cleaning Notes', '')),
        'raw_data': raw_data,
        'last_imported_at': imported_at,
        'application_action': str(row.get('Application Action') or 'update_existing').strip(),
        'additional_unit_reason': clean_text(row.get('Additional Unit Reason', '')),
    }


def farmup_review_validation_notes(row: dict, cleaned: dict) -> list[str]:
    notes = []
    if cleaned.get('sign_date') and parse_business_date(cleaned['sign_date']) is None:
        notes.append('HBG Visit Date must be a valid calendar date')
    for field, label in (
        ('customer_name', 'Customer Name'), ('county', 'County'),
        ('sub_county', 'Constituency'), ('village', 'Village'),
        ('lead_source', 'Lead Source'), ('hb_sales_person', 'HB Sales Person'),
        ('contract_type', 'Contract Type'), ('installation_status', 'Installation Status'),
    ):
        limit = JawabuFarmerMaster._meta.get_field(field).max_length
        if len(str(cleaned.get(field) or '')) > limit:
            notes.append(f'{label} must be {limit} characters or fewer')
    raw_deposit = str(row.get('Deposit Paid to HB', cleaned.get('actual_receipts', '')) or '').strip()
    if raw_deposit:
        from hb_operations.deposits import DepositError, parse_deposit
        try:
            parse_deposit(raw_deposit)
        except DepositError:
            notes.append('Deposit Paid to HB must be a non-negative KES amount with at most two decimal places')
    raw_national_id = clean_text(row.get('National ID', ''))
    if raw_national_id and not clean_national_id(raw_national_id):
        notes.append('National ID must contain 1-9 digits only')
    required = [
        ('National ID', 'national_id'),
        ('Primary Phone', 'primary_phone'),
        ('Secondary Phone', 'secondary_phone'),
        ('County', 'county'),
        ('HBG Visit Date', 'sign_date'),
        ('HB Sales Person', 'hb_sales_person'),
    ]
    for label, field in required:
        if not cleaned.get(field):
            notes.append(f'Missing {label}')
    from core.services.jawabu_identity import (
        APPLICATION_ACTION_CREATE_ADDITIONAL_UNIT,
        JawabuIdentityConflict,
        normalize_application_action,
    )
    try:
        action = normalize_application_action(cleaned.get('application_action'))
    except JawabuIdentityConflict as exc:
        notes.append(str(exc))
    else:
        if action == APPLICATION_ACTION_CREATE_ADDITIONAL_UNIT and not cleaned.get('additional_unit_reason'):
            notes.append('Additional Unit Reason is required when creating another unit')
    return notes


def append_note(existing: str, note: str) -> str:
    existing = clean_text(existing)
    if not existing:
        return note
    if note in existing:
        return existing
    return f"{existing}; {note}"

@dataclass
class JawabuMasterImportResult:
    total_rows: int = 0
    created: int = 0
    updated: int = 0
    review_needed: int = 0
    skipped_blank: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def imported(self) -> int:
        return self.created + self.updated

    def as_dict(self) -> dict:
        return {
            'total_rows': self.total_rows,
            'created': self.created,
            'updated': self.updated,
            'imported': self.imported,
            'review_needed': self.review_needed,
            'skipped_blank': self.skipped_blank,
            'errors': self.errors,
        }


def import_jawabu_farmers_csv(
    csv_file: TextIO,
    *,
    source_name: str = '',
    dry_run: bool = False,
) -> JawabuMasterImportResult:
    """Import a Jawabu farmers CSV into the internal master table.

    Rows are cleaned and upserted by the same duplicate key used by the
    Jawabu WhatsApp visit workflow. Rows with incomplete identifiers are kept
    as review_needed instead of being silently lost.
    """
    rows, headers = read_csv_rows(csv_file)
    result = JawabuMasterImportResult()
    if not headers:
        result.errors.append('CSV has no header row.')
        return result

    header_map = build_header_map(headers, rows=(row for _number, row in rows))
    now = timezone.now()
    for source_row_number, raw_row in rows:
        result.total_rows += 1
        try:
            if is_blank_row(raw_row):
                result.skipped_blank += 1
                continue
            cleaned = clean_farmer_row(raw_row, header_map)
            cleaned['source_name'] = source_name
            cleaned['source_row_number'] = source_row_number
            cleaned['last_imported_at'] = now
            cleaned['source_fingerprint'] = row_fingerprint(raw_row)
            if dry_run:
                if cleaned['status'] == 'review_needed':
                    result.review_needed += 1
                result.created += 1
                continue
            was_created, status = upsert_farmer(cleaned)
            if was_created:
                result.created += 1
            else:
                result.updated += 1
            if status == 'review_needed':
                result.review_needed += 1
        except Exception as exc:  # pragma: no cover - defensive per-row import safety
            result.errors.append(f'Row {source_row_number}: {exc}')
    return result


def build_cleaned_master_preview(
    csv_file: TextIO,
    *,
    source_name: str = '',
    header_mapping: dict[str, str] | None = None,
) -> tuple[list[dict], dict]:
    rows, headers = read_csv_rows(csv_file)
    header_map = build_header_map(headers, rows=(row for _number, row in rows)) if header_mapping is None else {}
    if header_mapping is not None:
        # Portal mapping decisions are canonical-field -> unique source header.
        # Replace the inferred map completely so an explicit Ignore decision
        # cannot be silently undone by the alias resolver.
        header_map = {
            str(field): str(header)
            for field, header in header_mapping.items()
            if field in CANONICAL_FIELDS and header in headers
        }
        from core.services.sheet_columns import NamedColumns
        NamedColumns(headers).bindings({field: (name,) for field, name in header_map.items()})
    preview_rows = []
    stats = {
        'total_rows': 0,
        'review_needed': 0,
        'skipped_blank': 0,
        'headers': headers,
        'header_map': header_map,
    }
    for source_row_number, raw_row in rows:
        stats['total_rows'] += 1
        if is_blank_row(raw_row):
            stats['skipped_blank'] += 1
            continue
        cleaned = clean_farmer_row(
            raw_row, header_map,
            sign_date_fallback=header_mapping is None,
        )
        if cleaned['status'] == 'review_needed':
            stats['review_needed'] += 1
        preview_rows.append(master_preview_row(cleaned, source_name, source_row_number))
    return preview_rows, stats


def mapping_review_rows() -> list[dict]:
    return [dict(row) for row in FARMERS_TO_MASTER_MAPPING]


def read_csv_rows(csv_file: TextIO) -> tuple[list[tuple[int, dict]], list[str]]:
    reader = csv.reader(csv_file)
    try:
        raw_headers = next(reader)
    except StopIteration:
        return [], []
    headers = unique_headers(raw_headers)
    from core.services.sheet_columns import NamedColumns
    columns = NamedColumns(headers)
    rows = []
    for source_row_number, values in enumerate(reader, start=2):
        columns.validate_row(values)
        if len(values) < len(headers):
            values = values + [''] * (len(headers) - len(values))
        row = {header: values[index] if index < len(values) else '' for index, header in enumerate(headers)}
        rows.append((source_row_number, row))
    return rows, headers


def unique_headers(headers: Iterable[str]) -> list[str]:
    from core.services.sheet_columns import NamedColumns, SheetColumnError
    result = [str(header or '').strip() for header in headers]
    # HomeBiogas exports two Sign Date columns. Give only that documented pair
    # distinct source keys; live registers and all other duplicate CSV fields
    # retain the strict named-column checks. Original CSV bytes stay untouched.
    dates = [index for index, header in enumerate(result) if normalize_header(header) == 'sign date']
    if len(dates) > 2:
        raise SheetColumnError('FarmUp supports at most two Sign Date columns. Rename the extra date fields.')
    if len(dates) == 2:
        if any(normalize_header(header) == 'sign date 2' for header in result):
            raise SheetColumnError('The repeated Sign Date columns conflict with an existing Sign Date__2 field.')
        result[dates[0]], result[dates[1]] = 'Sign Date', 'Sign Date__2'
    NamedColumns(result)
    return result


def build_header_map(headers: list[str], *, rows: Iterable[dict] = ()) -> dict[str, str]:
    from core.services.sheet_columns import NamedColumns, SheetColumnError
    columns = NamedColumns(headers)
    positions = columns.lookup(normalize_header)
    normalized_lookup = {name: headers[index - 1] for name, index in positions.items()}
    header_map: dict[str, str] = {}
    for field, aliases in HEADER_ALIASES.items():
        matches = {normalized_lookup[normalize_header(alias)] for alias in aliases | {field}
                   if normalize_header(alias) in normalized_lookup}
        if field == 'primary_phone' and 'Mobile' in matches:
            matches = {'Mobile'}  # Phone is the declared secondary column in this import format.
        if field == 'sign_date':
            visit = {name for name in matches if normalize_header(name) == 'hbg visit date'}
            if visit:
                matches = visit
        if len(matches) > 1:
            raise SheetColumnError(f'More than one named column matches {field}. Choose an explicit source mapping.')
        if matches:
            header_map[field] = matches.pop()
    if 'Mobile' in headers:
        header_map['primary_phone'] = 'Mobile'
        if 'Phone' in headers:
            header_map['secondary_phone'] = 'Phone'
    if 'Sign Date__2' in headers and normalize_header(header_map.get('sign_date', '')) != 'hbg visit date':
        header_map['sign_date'] = 'Sign Date__2'
    # Some exports place "KES 5,000.00" in Actual Receipts Currency without a
    # separate amount column. Currency codes alone never become an amount.
    currency = header_map.get('actual_receipts_currency')
    if currency and 'actual_receipts' not in header_map:
        values = [str(row.get(currency) or '').strip() for row in rows]
        if any(value and not re.fullmatch(r'[A-Za-z]{3}', value) for value in values):
            header_map['actual_receipts'] = header_map.pop('actual_receipts_currency')
    return header_map

def normalize_header(value: str) -> str:
    from core.services.sheet_columns import normalize_column_name
    value = normalize_column_name(value)
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', value)).strip()


def is_blank_row(row: dict) -> bool:
    return not any(str(value or '').strip() for value in row.values())


def clean_farmer_row(
    raw_row: dict,
    header_map: dict[str, str],
    *,
    sign_date_fallback: bool = True,
) -> dict:
    raw_data = {
        str(key or '').strip(): str(value or '').strip()
        for key, value in raw_row.items()
        if str(key or '').strip()
    }
    values = {field: raw_value(raw_row, header_map, field) for field in CANONICAL_FIELDS}
    if sign_date_fallback or header_map.get('sign_date') == 'Sign Date__2':
        values['sign_date'] = values.get('sign_date') or first_non_blank(raw_row, ['HBG Visit Date', 'Sign Date__2', 'Sign Date'])
    raw_name = clean_text(values['customer_name'])
    bracketed_id_value = bracketed_id_token(raw_name)
    bracketed_id = extract_bracketed_id(raw_name)
    customer_name = clean_name(remove_bracketed_id(raw_name))
    raw_national_id = clean_text(values['national_id'])
    explicit_national_id = clean_national_id(raw_national_id)
    national_id = explicit_national_id or bracketed_id
    primary_phone = normalise_phone(values['primary_phone'])
    secondary_phone = normalise_phone(values['secondary_phone'])
    county = normalise_county(values['county']).upper()
    duplicate_key = jawabu_duplicate_key(national_id, primary_phone, customer_name)
    review_notes = []
    receipts = str(values['actual_receipts'] or '').strip()
    receipt_currency = clean_text(values['actual_receipts_currency']).upper()
    if str(values['actual_receipts'] or '').strip():
        from hb_operations.deposits import DepositError, parse_deposit
        try:
            # Strip only the recognized currency prefix, then use the shared
            # financial validator. Invalid/foreign values remain visible and
            # blocked instead of losing their sign, precision or currency.
            amount = parse_deposit(re.sub(r'^KES\s*', '', receipts, flags=re.IGNORECASE))
            receipts = clean_decimal(format(amount, '.2f'))
            receipt_currency = receipt_currency or 'KES'
        except DepositError:
            review_notes.append('Deposit Paid to HB must be a non-negative KES amount with at most two decimal places')
    if not customer_name:
        review_notes.append('Missing customer name')
    if raw_national_id and not explicit_national_id:
        review_notes.append('National ID must contain digits only')
    elif national_id and not is_valid_national_id(national_id):
        review_notes.append('National ID must contain 1-9 digits only')
    if bracketed_id_value and not clean_national_id(bracketed_id_value):
        review_notes.append('Bracketed National ID in Full Name must contain digits only')
    elif bracketed_id_value and not is_valid_national_id(bracketed_id_value):
        review_notes.append('Bracketed National ID in Full Name must contain 1-9 digits only')
    if not national_id:
        review_notes.append('Missing National ID')
    if not primary_phone:
        review_notes.append('Missing primary phone')
    if not secondary_phone:
        review_notes.append('Missing secondary phone')
    if not county:
        review_notes.append('Missing County')
    if not values['sign_date']:
        review_notes.append('Missing HBG Visit Date')
    if not values['hb_sales_person']:
        review_notes.append('Missing HB Sales Person')
    if values['primary_phone'] and not primary_phone:
        review_notes.append('Primary phone could not be normalized')
    if primary_phone and not is_valid_phone(primary_phone):
        review_notes.append('Primary phone is not a valid 254 phone number')
    if secondary_phone and not is_valid_phone(secondary_phone):
        review_notes.append('Secondary phone is not a valid 254 phone number')
    status = clean_status(values['status'])
    if review_notes and status == 'active':
        status = 'review_needed'

    return {
        'source': 'jawabu_farmers_csv',
        'external_id': '',
        'customer_name': customer_name,
        'national_id': national_id,
        'primary_phone': primary_phone,
        'secondary_phone': secondary_phone,
        'county': county,
        'sub_county': clean_text(values['sub_county']).upper(),
        'ward': clean_text(values['ward']).upper(),
        'village': clean_text(values['village']).upper(),
        'landmark': clean_text(values['landmark']).upper(),
        'branch': clean_text(values['branch']).upper(),
        'gps_link': clean_text(values['gps_link']),
        'latitude': clean_coordinate(values['latitude']),
        'longitude': clean_coordinate(values['longitude']),
        'hbg_contract_name': '',
        # Farmers CSV exports come from HomeBiogas' system. Installation status
        # is filled later in the workflow after HB invoices/install evidence.
        'lead_source': 'HOMEBIOGAS',
        'contract_type': clean_text(values['contract_type']),
        'installation_status': '',
        'actual_receipts_currency': receipt_currency,
        'actual_receipts': receipts,
        'hb_sales_person': clean_sales_person(values['hb_sales_person']),
        'sign_date': clean_date(values['sign_date']),
        'created_date': '',
        'comments': clean_text(values['comments']),
        'duplicate_key': duplicate_key,
        'status': status,
        'cleaning_notes': '; '.join(review_notes),
        'raw_data': raw_data,
    }

def master_preview_row(cleaned: dict, source_name: str, source_row_number: int) -> dict:
    return {
        'Customer Name': cleaned.get('customer_name', ''),
        'National ID': cleaned.get('national_id', ''),
        'Primary Phone': cleaned.get('primary_phone', ''),
        'Secondary Phone': cleaned.get('secondary_phone', ''),
        # This is a workflow choice, not a source-file field. New uploads
        # default to updating the first/existing unit; staff only change it
        # when the same customer is explicitly applying for another unit.
        'Application Action': 'update_existing',
        'Additional Unit Reason': '',
        'County': cleaned.get('county', ''),
        'Constituency': cleaned.get('sub_county', ''),
        'Village': cleaned.get('village') or cleaned.get('landmark', ''),
        'Lead Source': cleaned.get('lead_source', ''),
        'HB Sales Person': cleaned.get('hb_sales_person', ''),
        'HBG Visit Date': cleaned.get('sign_date', ''),
        'HBG Visit Comment': cleaned.get('comments', ''),
        # Kept blank on initial intake; post-visit remarks are appended from
        # JawabuCaseComment by the Portal publication path.
        'Additional Comments': '',
        'Deposit Paid to HB': cleaned.get('actual_receipts', ''),
        'Installation Status': cleaned.get('installation_status', ''),
        'Order No.': '',
        'Import Status': cleaned.get('status', ''),
        'Cleaning Notes': cleaned.get('cleaning_notes', ''),
        'Source File': source_name,
        'Source Row': source_row_number,
        'Ignored HBG Contract Name': (cleaned.get('raw_data') or {}).get('HBG Contract Name', ''),
        'Raw Sign Date': cleaned.get('sign_date', ''),
        'Raw Contract Type': cleaned.get('contract_type', ''),
        'Raw Financial Partners': (cleaned.get('raw_data') or {}).get('Financial Partners', ''),
    }

def raw_value(row: dict, header_map: dict[str, str], field: str) -> str:
    header = header_map.get(field)
    return str(row.get(header, '') if header else '').strip()


def first_non_blank(row: dict, headers: list[str]) -> str:
    for header in headers:
        value = str(row.get(header, '')).strip()
        if value:
            return value
    return ''


def clean_text(value: str) -> str:
    return re.sub(r'\s+', ' ', str(value or '').strip())


def clean_name(value: str) -> str:
    return clean_text(value).upper()


def clean_national_id(value: str) -> str:
    text = clean_text(value)
    return validate_kenyan_national_id(text)


def is_valid_national_id(value: str) -> bool:
    return bool(validate_kenyan_national_id(value))


def bracketed_id_token(value: str) -> str:
    match = re.search(r'\[([^\]]+)\]', str(value or ''))
    return clean_text(match.group(1)) if match else ''


def extract_bracketed_id(value: str) -> str:
    token = bracketed_id_token(value)
    return clean_national_id(token)


def remove_bracketed_id(value: str) -> str:
    return clean_text(re.sub(r'\[[^\]]+\]', '', str(value or '')))


def clean_coordinate(value: str) -> str:
    text = clean_text(value)
    match = re.search(r'-?\d+(?:\.\d+)?', text)
    return match.group(0) if match else ''


def clean_status(value: str) -> str:
    text = clean_text(value).lower()
    if text in {'no', 'inactive', 'disabled', 'false'}:
        return 'inactive'
    if text in {'review', 'review needed', 'needs review', 'pending'}:
        return 'review_needed'
    return 'active'


def clean_lead_source(value: str) -> str:
    text = clean_text(value).upper()
    if 'JAWABU' in text:
        return 'JAWABU'
    if 'HOMEBIOGAS' in text or 'HOME BIOGAS' in text or text == 'HBG':
        return 'HOMEBIOGAS'
    return text


def clean_sales_person(value: str) -> str:
    text = re.sub(r'\[[^\]]+\]', '', str(value or ''))
    return clean_text(text).upper()


def clean_installation_status(value: str) -> str:
    text = clean_text(value).lower()
    if text == 'pending':
        return 'Pending Installation'
    if text == 'installed':
        return 'Installed'
    if text == 'scheduled':
        return 'Scheduled'
    if text == 'rejected':
        return 'Rejected'
    return clean_text(value)


def clean_decimal(value: str) -> str:
    text = re.sub(r'[^0-9.\-]', '', str(value or ''))
    if not text:
        return ''
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return clean_text(value)
    if amount == amount.to_integral():
        return str(amount.quantize(Decimal('1')))
    return str(amount.normalize())


def clean_date(value: str) -> str:
    return normalize_date_text(value)


def row_fingerprint(row: dict) -> str:
    normalized = {
        str(key or '').strip(): str(value or '').strip()
        for key, value in row.items()
        if str(key or '').strip()
    }
    payload = json.dumps(normalized, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _set_pending_jbl_visit_status(farmer: JawabuFarmerMaster) -> bool:
    """Set the explicit operational hand-off once an HBG visit is available.

    Only a blank status is defaulted. A JBL officer's recorded outcome always
    wins over a later FarmUp import, and a completed visit never re-enters the
    scheduling queue.
    """
    from core.services.jawabu_validation import parse_business_date

    has_hbg_visit = bool(farmer.hbg_visit_date or parse_business_date(farmer.sign_date))
    if has_hbg_visit and not farmer.jbl_visit_date and not str(farmer.jbl_visit_status or '').strip():
        farmer.jbl_visit_status = 'JBL to Schedule Visit'
        farmer.workflow_state = 'jbl_visit'
        if farmer.workflow_state_entered_at is None:
            farmer.workflow_state_entered_at = timezone.now()
        return True
    return False


@transaction.atomic
def upsert_farmer(cleaned: dict, *, return_instance: bool = False):
    from portal_reminders.teams import configuration, route_intake
    from core.services.jawabu_identity import (
        APPLICATION_ACTION_CREATE_ADDITIONAL_UNIT,
        normalize_application_action,
        record_additional_unit,
        resolve_application_identity,
        restart_expired_reappraisal,
    )

    action = normalize_application_action(cleaned.pop('application_action', ''))
    additional_unit_reason = clean_text(cleaned.pop('additional_unit_reason', ''))
    if action == APPLICATION_ACTION_CREATE_ADDITIONAL_UNIT and not additional_unit_reason:
        raise ValueError('Additional Unit Reason is required when creating another unit.')
    # A lead created at a JBL office is deliberately reconciled into the same
    # case only by an exact National ID from FarmUp.  Names and phones are
    # useful evidence but can be arranged differently or change, so neither
    # may silently merge an office-created lead into another customer.
    office_existing = None
    if cleaned.get('source') == 'jawabu_farmup_review':
        national_id = clean_text(cleaned.get('national_id', ''))
        if national_id:
            office_existing = (
                JawabuFarmerMaster.objects.select_related('customer')
                .filter(source='jawabu_office_lead', national_id=national_id)
                .order_by('-updated_at')
                .first()
            )
    if office_existing is not None:
        customer = office_existing.customer
        unit_number = office_existing.unit_number
        identity_existing = office_existing
    else:
        customer, unit_number, identity_existing = resolve_application_identity(cleaned, action=action)
    lookup = farmer_lookup(cleaned)
    # A repeat unit deliberately shares customer identifiers and therefore
    # often shares the ordinary duplicate key. Only the explicit
    # update-existing action may use that generic lookup; otherwise Unit 2/3
    # would silently overwrite Unit 1 instead of becoming a linked case.
    existing = identity_existing
    if existing is None and action != APPLICATION_ACTION_CREATE_ADDITIONAL_UNIT:
        existing = JawabuFarmerMaster.objects.filter(**lookup).order_by('-updated_at').first()
    defaults = model_fields(cleaned)
    batch_id = str((cleaned.get('raw_data') or {}).get('upload_batch_id') or '')
    if batch_id:
        from core.models import GroupSheetConfiguration, JawabuFarmerUploadBatch
        owner_group_id = JawabuFarmerUploadBatch.objects.filter(pk=batch_id).values_list('group_id', flat=True).first()
        if owner_group_id:
            defaults['group_configuration'] = GroupSheetConfiguration.objects.filter(group_id=owner_group_id).first()
    defaults['customer'] = customer
    defaults['unit_number'] = unit_number
    if existing:
        # Use the same case lock as HB edits and JBL visits. An import must not
        # race an HB correction and restore a stale source deposit.
        existing = JawabuFarmerMaster.objects.select_for_update().get(pk=existing.pk)
        from hb_operations.deposits import hb_owns_deposit, recorded_deposit
        preserve_hb_deposit = hb_owns_deposit(existing)
        incoming_deposit = defaults.get('actual_receipts', '')
        if defaults.get('group_configuration') and existing.group_configuration_id is None:
            existing.group_configuration = defaults['group_configuration']
        if not existing.lead_name:
            existing.lead_name = existing.customer_name or ''
            existing.lead_national_id = existing.national_id or ''
            existing.lead_primary_phone = existing.primary_phone or ''
            existing.lead_secondary_phone = existing.secondary_phone or ''
            existing.lead_source_reference = existing.source_name or existing.external_id or existing.source or ''
        old_values = _farmup_provenance_values(existing)
        from hb_operations.deposits import deposit_state
        old_deposit_amount = deposit_state(existing)['recorded_amount']
        old_deposit_date = existing.hb_deposit_date
        restarted = restart_expired_reappraisal(existing, fresh_sign_date=cleaned.get('sign_date', ''))
        farmup_owned = {
            'customer', 'unit_number', 'source', 'source_name', 'source_row_number',
            'source_fingerprint', 'raw_data', 'last_imported_at', 'duplicate_key',
            'customer_name', 'national_id', 'customer_no', 'primary_phone',
            'secondary_phone', 'county', 'sub_county', 'ward', 'village',
            'landmark', 'payment_product', 'sign_date', 'hbg_visit_date',
            'actual_receipts', 'actual_receipts_currency', 'deposit_paid_hbg',
            'hb_sales_person', 'lead_source', 'contract_type',
            'installation_status', 'comments',
        }
        for field, value in defaults.items():
            if field == 'raw_data' and 'portal_route' in (existing.raw_data or {}):
                value = {**(value or {}), 'portal_route': existing.raw_data['portal_route']}
            if preserve_hb_deposit and field in {'actual_receipts', 'actual_receipts_currency', 'deposit_paid_hbg'}:
                continue
            # County collected by JBL at office/visit intake is the canonical
            # operational location. FarmUp enriches the case but never
            # overwrites it (or its dependent sub-county) later.
            if existing.source == 'jawabu_office_lead' and cleaned.get('source') == 'jawabu_farmup_review' and field in {'source', 'county', 'sub_county'}:
                continue
            # FarmUp files often contain county but no operational branch.
            # Do not erase a previously assigned branch merely because this
            # upload omitted that separate field.
            if field in ('branch', 'branch_ref') and (
                not str(value or '').strip() or configuration(existing.group_configuration)['enabled']
            ):
                continue
            if cleaned.get('source') == 'jawabu_farmup_review':
                if field not in farmup_owned:
                    continue
                if value in (None, '') and field not in {'customer', 'unit_number'}:
                    continue
            setattr(existing, field, value)
        from core.services.jawabu_validation import canonicalize_farmer
        canonicalize_farmer(existing, strict=True)
        from hb_operations.deposits import stamp_deposit_date
        stamp_deposit_date(existing, Decimal(old_deposit_amount) if old_deposit_amount is not None else None)
        from core.services.location_catalog import bind_farmer_location_fields
        bind_farmer_location_fields(existing)
        scheduled_for_jbl_visit = _set_pending_jbl_visit_status(existing)
        existing.workflow_revision = int(existing.workflow_revision or 0) + 1
        existing.save()
        from core.services.jawabu_validation import refresh_data_quality_issues
        refresh_data_quality_issues(existing)
        from core.services.jawabu_customer_quality import record_customer_phone, record_field_provenance
        if existing.customer_id:
            # FarmUp's number is recorded as an observed current contact.
            # The canonical customer key stays National-ID-led here: changing
            # its unique primary phone could collide with a different customer
            # and is SysUp's governed identity-reconciliation responsibility.
            record_customer_phone(existing.customer, existing.primary_phone, source='farmup')
        record_field_provenance(
            existing,
            old_values=old_values,
            new_values=_farmup_provenance_values(existing),
            source='farmup',
            source_reference=existing.source_name or existing.external_id or existing.source_fingerprint,
            source_row_number=existing.source_row_number,
        )
        from core.services.jawabu_case360 import record_pipeline_event
        record_pipeline_event(
            existing,
            action='application_imported' if restarted else 'application_updated',
            stage_key='intake',
            source='farmup',
            old_values={'deposit_paid_hbg': old_deposit_amount, 'hb_deposit_date': old_deposit_date.isoformat() if old_deposit_date else None},
            new_values={'deposit_paid_hbg': deposit_state(existing)['recorded_amount'], 'hb_deposit_date': existing.hb_deposit_date.isoformat() if existing.hb_deposit_date else None},
            metadata={'reappraisal_cycle': bool(restarted)},
        )
        if preserve_hb_deposit:
            from hb_operations.deposits import DepositError, parse_deposit
            try:
                observed = format(parse_deposit(incoming_deposit), '.2f') if incoming_deposit not in (None, '') else None
            except DepositError:
                observed = str(incoming_deposit)
            retained = recorded_deposit(existing)
            retained = format(retained, '.2f') if retained is not None else None
            if observed != retained:
                observation_key = hashlib.sha256(
                    f'{batch_id}:{cleaned.get("source_fingerprint", "")}:{cleaned.get("source_row_number", "")}:{observed}:{retained}'.encode()
                ).hexdigest()
                record_pipeline_event(
                    existing, action='hb_deposit_import_observed', stage_key='intake', source='farmup',
                    request_id=f'hb-deposit-import:{observation_key}',
                    old_values={'deposit_paid_hbg': retained},
                    new_values={'incoming_farmup_deposit': observed},
                    reason='FarmUp differs from the HB-recorded total; HB total retained.',
                    metadata={'upload_batch_id': batch_id, 'source_row_number': cleaned.get('source_row_number')},
                )
        if scheduled_for_jbl_visit:
            record_pipeline_event(
                existing,
                action='jbl_visit_scheduled',
                stage_key='jbl_visit',
                source='farmup',
                new_values={'jbl_visit_status': existing.jbl_visit_status},
                metadata={'reason': 'HBG visit imported; awaiting JBL officer action.'},
            )
        result = (False, existing.status, existing) if return_instance else (False, existing.status)
        return result
    defaults.setdefault('lead_name', defaults.get('customer_name') or '')
    defaults.setdefault('lead_national_id', defaults.get('national_id') or '')
    defaults.setdefault('lead_primary_phone', defaults.get('primary_phone') or '')
    defaults.setdefault('lead_secondary_phone', defaults.get('secondary_phone') or '')
    defaults.setdefault(
        'lead_source_reference',
        defaults.get('source_name') or defaults.get('external_id') or defaults.get('source') or '',
    )
    route_intake(defaults.get('group_configuration'), defaults)
    farmer = JawabuFarmerMaster.objects.create(**defaults)
    from core.services.jawabu_validation import canonicalize_farmer
    canonicalize_farmer(farmer, strict=True)
    from hb_operations.deposits import stamp_deposit_date
    stamp_deposit_date(farmer, None, initial=True)
    from core.services.location_catalog import bind_farmer_location_fields
    bind_farmer_location_fields(farmer)
    scheduled_for_jbl_visit = _set_pending_jbl_visit_status(farmer)
    farmer.save(update_fields=[
        'national_id', 'primary_phone', 'secondary_phone', 'hbg_visit_date',
        'deposit_paid_hbg', 'hb_deposit_date', 'latitude_value', 'longitude_value',
        'repayment_day', 'repayment_tenor_months', 'jbl_visit_status',
        'workflow_state', 'workflow_state_entered_at', 'updated_at',
        'branch', 'county', 'sub_county', 'branch_ref', 'county_ref', 'sub_county_ref',
        'lead_name', 'lead_national_id', 'lead_primary_phone',
        'lead_secondary_phone', 'lead_source_reference',
    ])
    from core.services.jawabu_validation import refresh_data_quality_issues
    refresh_data_quality_issues(farmer)
    from core.services.jawabu_customer_quality import record_customer_phone, record_field_provenance
    if farmer.customer_id:
        record_customer_phone(farmer.customer, farmer.primary_phone, source='farmup')
    record_field_provenance(
        farmer,
        old_values={},
        new_values=_farmup_provenance_values(farmer),
        source='farmup',
        source_reference=farmer.source_name or farmer.external_id or farmer.source_fingerprint,
        source_row_number=farmer.source_row_number,
    )
    from core.services.jawabu_case360 import record_pipeline_event
    from hb_operations.deposits import deposit_state
    record_pipeline_event(farmer, action='application_imported', stage_key='intake', source='farmup',
                          new_values={'deposit_paid_hbg': deposit_state(farmer)['recorded_amount'], 'hb_deposit_date': farmer.hb_deposit_date.isoformat() if farmer.hb_deposit_date else None})
    if scheduled_for_jbl_visit:
        record_pipeline_event(
            farmer,
            action='jbl_visit_scheduled',
            stage_key='jbl_visit',
            source='farmup',
            new_values={'jbl_visit_status': farmer.jbl_visit_status},
            metadata={'reason': 'HBG visit imported; awaiting JBL officer action.'},
        )
    if action == APPLICATION_ACTION_CREATE_ADDITIONAL_UNIT:
        record_additional_unit(farmer, reason=additional_unit_reason)
    result = (True, defaults['status'], farmer) if return_instance else (True, defaults['status'])
    return result


def model_fields(cleaned: dict) -> dict:
    allowed = {field.name for field in JawabuFarmerMaster._meta.fields if field.name != 'id'}
    return {key: value for key, value in cleaned.items() if key in allowed}


def _farmup_provenance_values(farmer: JawabuFarmerMaster) -> dict[str, object]:
    """Fields which FarmUp can authoritatively create or update at intake."""
    return {
        field_name: getattr(farmer, field_name)
        for field_name in (
            'customer_name', 'national_id', 'customer_no', 'primary_phone',
            'secondary_phone', 'county', 'sub_county', 'ward', 'village',
            'landmark', 'branch', 'payment_product', 'sign_date',
            'hbg_visit_date', 'actual_receipts', 'deposit_paid_hbg', 'hb_deposit_date',
        )
    }


def farmer_lookup(cleaned: dict) -> dict[str, str]:
    if cleaned.get('duplicate_key'):
        return {'duplicate_key': cleaned['duplicate_key']}
    if cleaned.get('external_id'):
        return {'source': cleaned['source'], 'external_id': cleaned['external_id']}
    return {'source': cleaned['source'], 'source_fingerprint': cleaned['source_fingerprint']}

