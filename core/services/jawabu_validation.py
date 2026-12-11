"""Canonical validation and typed normalization for the Jawabu portal pipeline."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils import timezone

from core.models import JawabuDataQualityIssue, JawabuFarmerMaster
from core.services.branches import global_branch_choices
from core.services.identifiers import normalize_kenyan_phone, normalize_national_id
from core.services.jawabu_customer_quality import national_id_quality_message, product_quality_message


# These are explicit historical review findings, not format-check results.
# Only an audited review may resolve them; normal validation must retain them.
LEGACY_REVIEW_CODES = frozenset({'potential_additional_unit', 'legacy_source_conflict'})


class JawabuValidationError(ValueError):
    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__('; '.join(f'{field}: {message}' for field, message in errors.items()))


def _quality_code(field_name: str) -> str:
    return {
        'national_id': 'review_required',
        'branch': 'unknown_branch',
        'county': 'unknown_county',
        'payment_product': 'unknown_product',
    }.get(field_name, 'invalid_format')


def parse_business_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    # Spreadsheet users sometimes prefix a date with an apostrophe/backtick to
    # force text formatting.  That marker is metadata, not part of the date,
    # and must not leak into the canonical DB/API representation.
    text = str(value or '').strip().lstrip("'`").strip()
    # Spreadsheet exports can serialize a date-only cell as midnight text.
    midnight = re.fullmatch(r'(\d{4}-\d{2}-\d{2})[T ]00:00:00(?:\.0+)?', text)
    if midnight:
        text = midnight[1]
    for fmt in (
        '%Y-%m-%d',
        '%d-%B-%Y', '%d-%b-%Y',
        '%B %d, %Y', '%b %d, %Y',
        '%d/%m/%Y', '%d/%m/%y',
        '%d-%m-%Y', '%d-%m-%y',
        '%m/%d/%Y', '%m/%d/%y',
        '%m-%d-%Y', '%m-%d-%y',
    ):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def normalize_date_text(value: Any) -> str:
    """Return a stable, marker-free date string for legacy text fields.

    ``sign_date`` predates the typed ``hbg_visit_date`` column and is still
    synchronized to the operational Master Data sheet.  Keep that compatibility
    field human-readable while ensuring spreadsheet formatting markers such as
    ``'15-May-2026`` never become part of the value.
    """
    if value in (None, ''):
        return ''
    if isinstance(value, datetime):
        parsed = value.date()
    elif isinstance(value, date):
        parsed = value
    else:
        text = str(value).strip().lstrip("'`").strip()
        if not text:
            return ''
        parsed = parse_business_date(text)
        if parsed is None:
            return text
    return parsed.strftime('%d-%m-%Y')


def parse_money(value: Any) -> Decimal | None:
    if value in (None, ''):
        return None
    try:
        amount = Decimal(re.sub(r'[^0-9.\-]', '', str(value)))
    except (InvalidOperation, ValueError):
        return None
    return amount.quantize(Decimal('0.01')) if amount >= 0 else None


def parse_repayment_day(value: Any) -> int | None:
    parsed_date = parse_business_date(value)
    if parsed_date is not None:
        return parsed_date.day
    text = str(value or '').strip().upper()
    match = re.fullmatch(r'(?:DAY\s*)?(\d{1,2})(?:ST|ND|RD|TH)?', text)
    day = int(match.group(1)) if match else None
    return day if day and 1 <= day <= 31 else None


def format_repayment_day(value: Any) -> str:
    """Return the governed repayment day as a compact ordinal, never a date."""
    day = parse_repayment_day(value)
    if day is None:
        return ''
    suffix = 'TH' if 10 < day % 100 < 14 else {1: 'ST', 2: 'ND', 3: 'RD'}.get(day % 10, 'TH')
    return f'{day}{suffix}'


def parse_tenor_months(value: Any) -> int | None:
    match = re.search(r'\d{1,3}', str(value or ''))
    months = int(match.group()) if match else None
    return months if months and 1 <= months <= 120 else None


def parse_coordinate(value: Any, *, latitude: bool) -> Decimal | None:
    if value in (None, ''):
        return None
    try:
        coordinate = Decimal(str(value)).quantize(Decimal('0.000001'))
    except (InvalidOperation, ValueError):
        return None
    limit = Decimal('90') if latitude else Decimal('180')
    return coordinate if -limit <= coordinate <= limit else None


def canonicalize_farmer(
    farmer: JawabuFarmerMaster, *, strict: bool = False, product_catalog: list[str] | None = None,
    branch_catalog: list[str] | None = None, county_catalog: list[str] | None = None,
) -> dict[str, str]:
    """Populate canonical fields and return field-level errors/warnings."""
    errors: dict[str, str] = {}
    blocking_errors: dict[str, str] = {}
    national_id = normalize_national_id(farmer.national_id)
    if national_id:
        farmer.national_id = national_id
        message = national_id_quality_message(national_id)
        if message:
            # Historical/exceptional IDs must be reviewable rather than forcing
            # staff to enter a made-up value just to pass a hard form rule.
            errors['national_id'] = message
    elif farmer.source == 'portal_legacy':
        errors['national_id'] = (
            'Historical National ID is missing; ask Portal IT to verify and correct the ID '
            'before identity-dependent processing.'
        )

    for field_name in ('primary_phone', 'secondary_phone'):
        raw = getattr(farmer, field_name)
        normalized = normalize_kenyan_phone(raw)
        if raw and not normalized:
            errors[field_name] = 'Enter a valid Kenyan mobile number.'
            blocking_errors[field_name] = errors[field_name]
        elif normalized:
            setattr(farmer, field_name, normalized)

    if farmer.sign_date:
        farmer.sign_date = normalize_date_text(farmer.sign_date)
        farmer.hbg_visit_date = parse_business_date(farmer.sign_date)
        if farmer.hbg_visit_date is None:
            errors['sign_date'] = 'HBG visit date is not a recognized date.'
            blocking_errors['sign_date'] = errors['sign_date']
    if farmer.actual_receipts not in (None, ''):
        farmer.deposit_paid_hbg = parse_money(farmer.actual_receipts)
        if farmer.deposit_paid_hbg is None:
            errors['actual_receipts'] = 'HB deposit must be a non-negative amount.'
            blocking_errors['actual_receipts'] = errors['actual_receipts']
    if farmer.latitude not in (None, ''):
        farmer.latitude_value = parse_coordinate(farmer.latitude, latitude=True)
        if farmer.latitude_value is None:
            errors['latitude'] = 'Latitude must be between -90 and 90.'
            blocking_errors['latitude'] = errors['latitude']
    if farmer.longitude not in (None, ''):
        farmer.longitude_value = parse_coordinate(farmer.longitude, latitude=False)
        if farmer.longitude_value is None:
            errors['longitude'] = 'Longitude must be between -180 and 180.'
            blocking_errors['longitude'] = errors['longitude']
    if farmer.repayment_date:
        farmer.repayment_day = parse_repayment_day(farmer.repayment_date)
        if farmer.repayment_day is None:
            errors['repayment_date'] = 'Repayment day must be between 1 and 31.'
            blocking_errors['repayment_date'] = errors['repayment_date']
    if farmer.repayment_tenor:
        farmer.repayment_tenor_months = parse_tenor_months(farmer.repayment_tenor)
        if farmer.repayment_tenor_months is None:
            errors['repayment_tenor'] = 'Repayment tenor must be 1 to 120 months.'
            blocking_errors['repayment_tenor'] = errors['repayment_tenor']
    branches = set(branch_catalog if branch_catalog is not None else global_branch_choices())
    from core.services.locations import county_label_map
    county = county_label_map([farmer.county], catalogue=county_catalog).get(farmer.county)
    if farmer.branch and farmer.branch not in branches:
        errors['branch'] = 'Branch is not in the controlled branch list; confirm before it is used operationally.'
    if county:
        farmer.county = county
    elif farmer.county:
        errors['county'] = 'County is not in the controlled county list; confirm before it is used operationally.'
    product_message = product_quality_message(farmer.payment_product, configured_products=product_catalog)
    if product_message:
        errors['payment_product'] = product_message

    if strict and blocking_errors:
        raise JawabuValidationError(blocking_errors)
    return errors


def refresh_data_quality_issues(farmer: JawabuFarmerMaster) -> list[dict[str, str]]:
    errors = canonicalize_farmer(farmer, strict=False)
    now = timezone.now()
    active_keys = {
        (field, _quality_code(field))
        for field in errors
    }
    for issue in farmer.data_quality_issues.filter(active=True):
        if farmer.source == 'portal_legacy' and issue.code in LEGACY_REVIEW_CODES:
            continue
        if (issue.field_name, issue.code) not in active_keys:
            issue.active = False
            issue.resolved_at = now
            issue.save(update_fields=['active', 'resolved_at'])
    for field, message in errors.items():
        code = _quality_code(field)
        JawabuDataQualityIssue.objects.update_or_create(
            farmer=farmer,
            field_name=field,
            code=code,
            defaults={'severity': 'warning', 'message': message, 'active': True, 'resolved_at': None},
        )
    return [
        {
            'field': field,
            'code': _quality_code(field),
            'severity': 'warning',
            'message': message,
        }
        for field, message in errors.items()
    ]


def validation_warnings(
    farmer: JawabuFarmerMaster, *, product_catalog: list[str] | None = None,
    branch_catalog: list[str] | None = None, county_catalog: list[str] | None = None,
) -> list[dict[str, str]]:
    """Read-only validation projection for GET/detail endpoints."""
    errors = canonicalize_farmer(
        farmer, strict=False, product_catalog=product_catalog,
        branch_catalog=branch_catalog, county_catalog=county_catalog,
    )
    warnings = [
        {
            'field': field,
            'code': _quality_code(field),
            'severity': 'warning',
            'message': message,
        }
        for field, message in errors.items()
    ]
    if farmer.pk and farmer.source == 'portal_legacy':
        warnings.extend(
            {'field': issue.field_name, 'code': issue.code, 'severity': issue.severity, 'message': issue.message}
            for issue in farmer.data_quality_issues.all()
            if issue.active and issue.code in LEGACY_REVIEW_CODES
        )
    return warnings
