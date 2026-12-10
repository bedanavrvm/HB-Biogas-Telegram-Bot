"""Canonical, product-neutral loan-origination application services."""

from __future__ import annotations

from core.services.presentation import display_name

import hashlib
import json
import re
import unicodedata
import uuid
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from core.services.workflow_links import include_record_reference

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from origination.models import (
    LoanOriginationApplication,
    OriginationApplicationEvent,
    OriginationProductDefinition,
    OriginationReviewerNotice,
    OriginationSigningPackage,
)


class OriginationError(ValueError):
    """Stable validation error safe for Portal responses."""

    def __init__(self, message: str, *, errors: dict[str, str] | None = None):
        super().__init__(message)
        self.errors = errors or {}


class OriginationConflict(OriginationError):
    """The caller attempted to change a stale application revision."""


class OriginationPreviewConfirmationRequired(OriginationError):
    """A renderable draft is incomplete, not invalid or ready for submission."""

    code = 'incomplete_preview_confirmation_required'


class OriginationRecallConfirmationRequired(OriginationConflict):
    """A recall discovered a prepared packet the officer has not confirmed."""

    def __init__(self, message: str, *, package: OriginationSigningPackage):
        super().__init__(message)
        self.package_id = str(package.pk)
        self.package_hash = package.unsigned_document_hash
        self.approval_invalidated = bool(package.reviewed_at)


SUPPORTED_FIELD_TYPES = {
    'text', 'textarea', 'number', 'money', 'date', 'phone', 'national_id',
    'choice', 'boolean', 'branch', 'county', 'sub_county',
    'repeating_group',
}

APPLICANT_NAME_KEYS = (
    'applicant_full_name', 'borrower_full_name', 'customer_name',
)
APPLICANT_ID_KEYS = ('applicant_id_number', 'applicant_national_id', 'national_id')
APPLICANT_PHONE_KEYS = ('applicant_phone', 'applicant_primary_phone', 'primary_phone')
APPLICANT_IDENTITY_CONTRACT = 'applicant_v1'

SIGNER_ROLE_CATALOG = (
    ('borrower', 'Borrower'),
    ('customer', 'Borrower'),
    ('invoice_payer_representative', 'Invoice Payer Representative'),
    ('guarantor_1', 'Guarantor 1'),
    ('guarantor_2', 'Guarantor 2'),
    ('bro_1', 'Business Relationship Officer 1'),
    ('bro_2', 'Business Relationship Officer 2'),
    ('loan_officer', 'Loan Officer'),
    ('officer', 'Officer (legacy role)'),
    ('branch_manager', 'Branch Manager'),
    ('management_approver', 'Management Approver'),
    ('credit_analyst', 'Credit Analyst'),
    ('supplier_representative', 'Supplier Representative'),
    ('commissioner_for_oaths', 'Commissioner for Oaths'),
    ('witness', 'Witness'),
)

# Historical role keys remain valid in frozen contracts, not new role choices.
AUTHORING_SIGNER_ROLE_CATALOG = tuple(
    (key, 'Officer' if key == 'officer' else label)
    for key, label in SIGNER_ROLE_CATALOG if key != 'customer'
)


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    errors: dict[str, str]


def _require_request_id(request_id: str) -> str:
    value = str(request_id or '').strip()
    if not value:
        raise OriginationError('A client request ID is required.')
    return value[:128]


def _slot_request_id(request_id: str, *parts: str) -> str:
    """Keep per-slot retries unique even when the client key is already long."""
    material = ':'.join([str(request_id or '').strip(), *(str(part or '').strip() for part in parts)])
    if len(material) <= 128:
        return material
    return f'{str(request_id or "")[:72]}:{hashlib.sha256(material.encode()).hexdigest()[:48]}'


def _schema_fields(schema: dict[str, Any]) -> list[dict[str, Any]]:
    fields = schema.get('fields', []) if isinstance(schema, dict) else []
    if not isinstance(fields, list):
        raise OriginationError('The product form schema is invalid.')
    return [field for field in fields if isinstance(field, dict)]


def validate_product_form_contract(
    form_schema: dict[str, Any], signer_rules: Any, *, require_signers: bool = True,
    require_fields: bool = True, allow_shared_identity: bool = False,
) -> None:
    """Validate a visual form contract before template calibration.

    Supporting PDFs use the same governed field schema as a primary LAF, but
    do not necessarily need a signature slot.  Primary callers retain the
    existing signer requirement by default.
    """
    fields = _schema_fields(form_schema)
    if require_fields and not fields:
        raise OriginationError('An active origination product requires at least one form field.')
    keys = [str(field.get('key') or '').strip() for field in fields]
    if any(not key for key in keys) or len(keys) != len(set(keys)):
        raise OriginationError('Every origination field requires a unique key.')
    sections = form_schema.get('sections', []) if isinstance(form_schema, dict) else []
    if sections:
        if not isinstance(sections, list) or any(not isinstance(item, dict) for item in sections):
            raise OriginationError('Origination form sections must be a list of objects.')
        section_keys = [str(item.get('key') or '').strip() for item in sections]
        if any(not key for key in section_keys) or len(section_keys) != len(set(section_keys)):
            raise OriginationError('Every origination section requires a unique key.')
        expected_keys = []
        for index, item in enumerate(sections):
            label = str(item.get('label') or '').strip()
            if not label:
                raise OriginationError('Every origination section requires a title.')
            base = re.sub(r'[^a-z0-9]+', '_', label.casefold()).strip('_') or f'section_{index + 1}'
            expected = base
            suffix = 2
            while expected in expected_keys:
                expected = f'{base}_{suffix}'
                suffix += 1
            expected_keys.append(expected)
        if section_keys != expected_keys:
            raise OriginationError('Section keys must be generated from their section titles.')
        unknown_sections = sorted({
            str(field.get('section_key') or '').strip()
            for field in fields
            if str(field.get('section_key') or '').strip() not in set(section_keys)
        })
        if unknown_sections:
            raise OriginationError(f'Unknown origination sections: {", ".join(unknown_sections)}.')
    for field in fields:
        field_type = str(field.get('type') or 'text').strip()
        from origination.services.origination_field_rules import validate_rules
        try:
            validate_rules(field)
            if field_type == 'repeating_group':
                for column in (field.get('structure') or {}).get('columns', []):
                    validate_rules(column)
        except ValueError as exc:
            raise OriginationError(f'{field.get("label") or field.get("key")}: {exc}') from exc
        if field_type not in SUPPORTED_FIELD_TYPES:
            raise OriginationError(f'Field {field.get("key")} has an unsupported control type.')
        parent_key = (field.get('validation') or {}).get('parent_field')
        if parent_key and not any(item.get('key') == parent_key and item.get('type') == 'county' for item in fields):
            raise OriginationError('Choose a county field in this form for the sub-county.')
        if field_type == 'choice':
            options = field.get('options')
            if not isinstance(options, list) or not options:
                raise OriginationError(f'Choice field {field.get("key")} requires at least one option.')
            codes = [
                str(item.get('code') if isinstance(item, dict) else item).strip()
                for item in options
            ]
            if any(not code for code in codes) or len(codes) != len(set(codes)):
                raise OriginationError(
                    f'Choice field {field.get("key")} requires unique option codes.',
                )
        if field_type == 'repeating_group':
            structure = field.get('structure') or {}
            columns = structure.get('columns') if isinstance(structure, dict) else None
            if not isinstance(columns, list) or not columns:
                raise OriginationError(f'Repeatable field {field.get("key")} requires child columns.')
            column_keys = [str(item.get('key') or '') for item in columns if isinstance(item, dict)]
            if len(column_keys) != len(columns) or any(not key for key in column_keys) or len(column_keys) != len(set(column_keys)):
                raise OriginationError(f'Repeatable field {field.get("key")} has invalid child columns.')
            minimum = int(structure.get('min_items', 0) or 0)
            maximum = int(structure.get('max_items', 0) or 0)
            if minimum < 0 or maximum < 1 or minimum > maximum or maximum > 50:
                raise OriginationError(f'Repeatable field {field.get("key")} has invalid item limits.')
            layout = field.get('repeatable_layout') or {}
            widths = layout.get('column_widths') if isinstance(layout, dict) else None
            if widths is not None:
                try:
                    normalized_widths = [Decimal(str(value)) for value in widths]
                except (InvalidOperation, TypeError, ValueError):
                    normalized_widths = []
                if (
                    not 1 <= len(normalized_widths) <= 4
                    or any(not value.is_finite() or value <= 0 for value in normalized_widths)
                    or abs(sum(normalized_widths) - Decimal('100')) > Decimal('0.1')
                ):
                    raise OriginationError(
                        f'Repeatable field {field.get("key")} requires 1 to 4 positive form column widths totaling 100%.',
                    )
        validation = field.get('validation') or {}
        if not isinstance(validation, dict):
            raise OriginationError(f'Field {field.get("key")} has invalid validation rules.')
        pattern = str(validation.get('pattern') or '')
        if len(pattern) > 200:
            raise OriginationError(f'Field {field.get("key")} has a validation pattern that is too long.')
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise OriginationError(
                    f'Field {field.get("key")} has an invalid validation pattern.',
                ) from exc
        try:
            if field_type in {'number', 'money'}:
                minimum = validation.get('min')
                maximum = validation.get('max')
                minimum_value = Decimal(str(minimum)) if minimum not in (None, '') else None
                maximum_value = Decimal(str(maximum)) if maximum not in (None, '') else None
                if minimum_value is not None and maximum_value is not None and minimum_value > maximum_value:
                    raise OriginationError(f'Field {field.get("key")} has minimum above maximum.')
            elif field_type in {'text', 'textarea', 'phone', 'national_id', 'branch', 'county', 'sub_county'}:
                minimum_length = int(validation.get('min_length', 0) or 0)
                maximum_length = int(validation.get('max_length', 0) or 0)
                if minimum_length < 0 or maximum_length < 0:
                    raise OriginationError(f'Field {field.get("key")} has a negative length limit.')
                if maximum_length and minimum_length > maximum_length:
                    raise OriginationError(f'Field {field.get("key")} has minimum length above maximum length.')
            elif field_type == 'date':
                from datetime import date
                earliest = validation.get('min_date')
                latest = validation.get('max_date')
                earliest_value = date.fromisoformat(str(earliest)) if earliest else None
                latest_value = date.fromisoformat(str(latest)) if latest else None
                if earliest_value and latest_value and earliest_value > latest_value:
                    raise OriginationError(f'Field {field.get("key")} has earliest date after latest date.')
        except OriginationError:
            raise
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise OriginationError(f'Field {field.get("key")} has invalid validation limits.') from exc
    known_roles = {key for key, _label in SIGNER_ROLE_CATALOG}
    if not isinstance(signer_rules, list) or (require_signers and not signer_rules):
        raise OriginationError(
            'An active origination product requires signer rules.'
            if require_signers else 'Signer rules must be a list.',
        )
    roles = [str(item.get('role') or '').strip() for item in signer_rules if isinstance(item, dict)]
    if len(roles) != len(signer_rules) or any(role not in known_roles for role in roles):
        raise OriginationError('Every signer requires a role from the approved catalogue.')
    participant_keys = [str(item.get('participant_key') or item.get('role')) for item in signer_rules]
    if len(participant_keys) != len(set(participant_keys)):
        raise OriginationError('Use a distinct participant key for each person sharing a role.')
    fields_by_key = {str(field.get('key') or ''): field for field in fields}
    for rule in signer_rules:
        slots = rule.get('slots', [])
        if not isinstance(slots, list):
            raise OriginationError(f'Signer {rule.get("role")} requires a valid slot list.')
        if rule.get('required', False) and 'slots' in rule and not slots:
            raise OriginationError(f'Required signer {rule.get("role")} requires at least one signature or stamp slot.')
        slot_keys = []
        for raw_slot in slots:
            slot = {'key': raw_slot} if isinstance(raw_slot, str) else raw_slot
            if not isinstance(slot, dict) or not str(slot.get('key') or '').strip():
                raise OriginationError(f'Signer {rule.get("role")} has an invalid slot.')
            slot_keys.append(str(slot.get('key')).strip())
            if str(slot.get('type') or rule.get('slot_type') or 'signature') not in {'signature', 'stamp', 'date_signed'}:
                raise OriginationError(f'Signer {rule.get("role")} has an unsupported slot type.')
        if len(slot_keys) != len(set(slot_keys)):
            raise OriginationError(f'Signer {rule.get("role")} has duplicate slot keys.')
        identity_fields = rule.get('identity_fields') if isinstance(rule.get('identity_fields'), dict) else {}
        identity_types = {
            'name': {'text', 'textarea'},
            'phone': {'phone', 'text'},
            # Numeric is accepted only as legacy compatibility. National IDs
            # are identifiers and should normally use the national_id type.
            'national_id': {'national_id', 'text', 'number'},
        }
        for identity_kind, field_key in identity_fields.items():
            field_key = str(field_key or '').strip()
            if identity_kind not in identity_types or not field_key:
                continue
            identity_field = fields_by_key.get(field_key)
            if not identity_field:
                if allow_shared_identity:
                    continue
                raise OriginationError(
                    f'Signer {rule.get("role")} {identity_kind.replace("_", " ")} mapping '
                    'must reference a field in this form.',
                )
            if str(identity_field.get('type') or 'text') not in identity_types[identity_kind]:
                raise OriginationError(
                    f'Signer {rule.get("role")} {identity_kind.replace("_", " ")} mapping '
                    f'uses an incompatible field type.',
                )
        has_signature = any(
            str(({'key': item} if isinstance(item, str) else item).get('type') or rule.get('slot_type') or 'signature') == 'signature'
            for item in slots
        )
        if (
            getattr(settings, 'ORIGINATION_ESIGN_ENABLED', False)
            and not allow_shared_identity
            and rule.get('required', False) and has_signature
            and str(rule.get('role') or '') not in {
                'bro_1', 'bro_2', 'loan_officer', 'officer', 'branch_manager',
                'management_approver', 'credit_analyst',
            }
        ):
            if not str(identity_fields.get('name') or '').strip() or not str(identity_fields.get('phone') or '').strip():
                raise OriginationError(
                    f'Signer {rule.get("role")} requires canonical name and OTP phone mappings before verified signing publication.',
                )


def validate_product_definition(definition: OriginationProductDefinition, *, document_owned: bool = False) -> None:
    """Reject activation of an incomplete product compatibility profile."""
    if not document_owned:
        validate_product_form_contract(definition.form_schema, definition.signer_rules)
    from origination.services.origination_product_configuration import validate_configuration
    from django.core.exceptions import ValidationError
    try:
        validate_configuration(definition.workflow_configuration)
    except ValidationError as exc:
        raise OriginationError('; '.join(exc.messages)) from exc
    from origination.services.origination_approval import validate_approval_roles
    validate_approval_roles(definition.approval_roles, None if document_owned else definition.signer_rules)
    if definition.signing_policy == 'all_required':
        if definition.approval_roles:
            raise OriginationError('All-signers approval does not use an ordered final approver sequence.')
        if not document_owned:
            from origination.services.origination_esign import STAFF_SIGNER_ROLES
            roles = {item['role'] for item in definition.signer_rules}
            if not roles.intersection({'borrower', 'customer'}) or not roles.intersection(STAFF_SIGNER_ROLES):
                raise OriginationError('Configure an applicant and at least one JBL signer in the document editor.')
    elif not document_owned and len({item['role'] for item in definition.signer_rules}) != len(definition.signer_rules):
        raise OriginationError('Multiple people sharing a role require the configurable signing policy.')
    if (
        definition.lifecycle_status == definition.STATUS_PUBLISHED
        and not definition.product_version_id
    ):
        raise OriginationError('An active origination product requires a governed product version.')


def _applicant_identity_field_keys(
    schema: dict[str, Any], signer_rules: Any = None,
) -> dict[str, list[str]]:
    """Resolve Applicant identity from explicit Borrower mappings, then legacy keys."""

    fields = {str(item.get('key') or ''): item for item in _schema_fields(schema)}
    borrower_rule = next((
        item for preferred_role in ('borrower', 'customer')
        for item in (signer_rules or [])
        if isinstance(item, dict) and str(item.get('role') or '') == preferred_role
    ), None)
    mappings = (
        borrower_rule.get('identity_fields')
        if borrower_rule and isinstance(borrower_rule.get('identity_fields'), dict)
        else {}
    )

    def explicit_or_fallback(kind: str, fallbacks: tuple[str, ...]) -> list[str]:
        explicit = str(mappings.get(kind) or '').strip()
        if explicit:
            return [explicit] if explicit in fields else []
        fallback = next((key for key in fallbacks if key in fields), '')
        return [fallback] if fallback else []

    name_keys = explicit_or_fallback('name', APPLICANT_NAME_KEYS)
    if not name_keys and not str(mappings.get('name') or '').strip():
        if fields.get('applicant_first_name') and fields.get('applicant_surname'):
            name_keys = ['applicant_first_name', 'applicant_surname']
    return {
        'name': name_keys,
        'national_id': explicit_or_fallback('national_id', APPLICANT_ID_KEYS),
        'phone': explicit_or_fallback('phone', APPLICANT_PHONE_KEYS),
    }


def require_applicant_identity_fields(
    schema: dict[str, Any], signer_rules: Any = None,
) -> dict[str, Any]:
    """Return the form contract with resolved Applicant identity fields required."""

    normalized = {
        **(schema or {}),
        'fields': [dict(item) for item in _schema_fields(schema)],
    }
    resolved = _applicant_identity_field_keys(normalized, signer_rules)
    required_keys = {key for keys in resolved.values() for key in keys}
    for field in normalized['fields']:
        if str(field.get('key') or '') in required_keys:
            field['required'] = True
    return normalized


def validate_applicant_identity_contract(
    schema: dict[str, Any], signer_rules: Any = None,
) -> None:
    """Require the stable Applicant identity used by queues and review."""
    fields = {str(item.get('key') or ''): item for item in _schema_fields(schema)}
    resolved = _applicant_identity_field_keys(schema, signer_rules)
    missing = []
    if not resolved['name']:
        missing.append('Applicant name')
    if not resolved['national_id']:
        missing.append('Applicant National ID')
    if not resolved['phone']:
        missing.append('Applicant telephone')
    if missing:
        raise OriginationError(
            'Add the required canonical identity fields before publishing: '
            + ', '.join(missing) + '.',
        )
    required_fields = [
        fields[key] for keys in resolved.values() for key in keys
    ]
    optional = [
        str(item.get('label') or item.get('key') or '')
        for item in required_fields if not item.get('required')
    ]
    if optional:
        raise OriginationError(
            'Mark the Applicant identity fields as required before publishing: '
            + ', '.join(optional) + '.',
        )


def applicant_identity_snapshot(
    payload: dict[str, Any] | None, *, schema: dict[str, Any] | None = None,
    signer_rules: Any = None,
) -> dict[str, str]:
    values = payload if isinstance(payload, dict) else {}
    if schema:
        resolved = _applicant_identity_field_keys(schema, signer_rules)
        full_name = ' '.join(
            str(values.get(key) or '').strip()
            for key in resolved['name'] if str(values.get(key) or '').strip()
        )
        national_id = next((
            str(values.get(key) or '').strip()
            for key in resolved['national_id'] if str(values.get(key) or '').strip()
        ), '')
        phone = next((
            str(values.get(key) or '').strip()
            for key in resolved['phone'] if str(values.get(key) or '').strip()
        ), '')
    else:
        full_name = next((
            str(values.get(key) or '').strip()
            for key in APPLICANT_NAME_KEYS if str(values.get(key) or '').strip()
        ), '')
        if not full_name:
            full_name = ' '.join(
                str(values.get(key) or '').strip()
                for key in ('applicant_first_name', 'applicant_middle_name', 'applicant_surname')
                if str(values.get(key) or '').strip()
            )
        national_id = next((
            str(values.get(key) or '').strip()
            for key in APPLICANT_ID_KEYS if str(values.get(key) or '').strip()
        ), '')
        phone = next((
            str(values.get(key) or '').strip()
            for key in APPLICANT_PHONE_KEYS if str(values.get(key) or '').strip()
        ), '')
    return {'name': full_name, 'national_id': national_id, 'phone': phone}


def _payload_has_value(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    return any(value not in (None, '', [], {}) for value in payload.values())


def _normalized_numeric_text(value: Any) -> str:
    """Normalize mobile-keyboard grouping without changing numeric meaning."""
    text = unicodedata.normalize('NFKC', str(value)).strip()
    text = re.sub(r'^KES\s*', '', text, flags=re.IGNORECASE)
    return re.sub(r'[,\s\u00a0\u202f]', '', text)


def correction_targets(application: LoanOriginationApplication) -> dict[str, set[str]]:
    correction = application.correction_requests.filter(status='open').prefetch_related('items').first()
    targets = {'field': set(), 'requirement': set(), 'document_field': set()}
    if correction:
        for item in correction.items.all():
            if item.target_type in targets:
                targets[item.target_type].add(item.target_key)
    return targets


def _changed_keys(before: dict[str, Any] | None, after: dict[str, Any] | None) -> set[str]:
    left = before if isinstance(before, dict) else {}
    right = after if isinstance(after, dict) else {}
    return {key for key in set(left) | set(right) if left.get(key) != right.get(key)}


def validate_form_payload(schema: dict[str, Any], payload: Any, *, require_complete: bool) -> ValidationResult:
    from origination.services.origination_field_rules import value_error
    if not isinstance(payload, dict):
        return ValidationResult(False, {'form': 'Application data must be an object.'})
    errors: dict[str, str] = {}
    fields = _schema_fields(schema)
    known = {str(field.get('key') or '').strip(): field for field in fields}
    unknown = sorted(set(payload) - set(known))
    if unknown:
        errors['form'] = f'Unknown application fields: {", ".join(unknown)}.'
    for key, field in known.items():
        value = payload.get(key)
        if require_complete and field.get('required') and (value in (None, '', []) or isinstance(value, str) and not value.strip()):
            errors[key] = 'This field is required.'
            continue
        if value in (None, ''):
            continue
        field_type = str(field.get('type') or 'text')
        validation = field.get('validation') if isinstance(field.get('validation'), dict) else {}
        typed_value = _normalized_numeric_text(value) if field_type in {'money', 'number'} and not isinstance(value, bool) else value
        typed_error = value_error(field, typed_value)
        if typed_error:
            errors[key] = typed_error
            continue
        if field_type == 'repeating_group':
            if not isinstance(value, list):
                errors[key] = 'Enter a valid list of items.'
                continue
            structure = field.get('structure') if isinstance(field.get('structure'), dict) else {}
            columns = [item for item in (structure.get('columns') or []) if isinstance(item, dict)]
            minimum = int(structure.get('min_items', 0) or 0)
            maximum = int(structure.get('max_items', 0) or 0)
            if require_complete and len(value) < minimum:
                errors[key] = f'Add at least {minimum} item.'
                continue
            if maximum and len(value) > maximum:
                errors[key] = f'Add no more than {maximum} items.'
                continue
            allowed_keys = {'row_id'} | {str(column.get('key') or '') for column in columns}
            row_ids = set()
            for index, row in enumerate(value):
                if not isinstance(row, dict) or set(row) - allowed_keys:
                    errors[key] = f'Row {index + 1} is invalid.'
                    break
                try:
                    row_id = str(uuid.UUID(str(row.get('row_id') or '')))
                except (TypeError, ValueError, AttributeError):
                    errors[key] = f'Row {index + 1} requires a stable identity.'
                    break
                if row_id in row_ids:
                    errors[key] = f'Row {index + 1} has a duplicate identity.'
                    break
                row_ids.add(row_id)
                for column in columns:
                    column_key = str(column.get('key') or '')
                    cell = row.get(column_key)
                    blank_cell = cell in (None, '', [], {})
                    if require_complete and column.get('required') and (blank_cell or isinstance(cell, str) and not cell.strip()):
                        errors[key] = f'Complete {column.get("label") or column_key} in row {index + 1}.'
                        break
                    if blank_cell:
                        continue
                    # Child cells use exactly the same scalar validation as the
                    # main form, including choices, dates, lengths and formats.
                    scalar = {**column, 'key': column_key}
                    if key == 'loan_fees' and scalar.get('type') == 'money':
                        scalar['source_type'] = 'system'
                    child = validate_form_payload({'fields': [scalar]}, {column_key: cell}, require_complete=False)
                    if not child.valid:
                        errors[key] = f'{child.errors.get(column_key) or "Enter a valid value."} Row {index + 1}.'
                        break
                    column_type = str(column.get('type') or '')
                    if column_type == 'national_id':
                        from core.services.identifiers import validate_kenyan_national_id
                        if not validate_kenyan_national_id(cell):
                            errors[key] = (
                                f'Enter a National ID using 1 to 9 digits only '
                                f'for {column.get("label") or column_key} in row {index + 1}.'
                            )
                            break
                    elif column_type == 'phone':
                        from core.services.identifiers import normalize_kenyan_phone
                        if not normalize_kenyan_phone(cell):
                            errors[key] = (
                                f'Enter a valid Kenyan mobile number for '
                                f'{column.get("label") or column_key} in row {index + 1}.'
                            )
                            break
                    elif column_type in {'money', 'number'}:
                        try:
                            decimal_value = Decimal(_normalized_numeric_text(cell))
                            if not decimal_value.is_finite():
                                raise InvalidOperation
                            minimum_value = (column.get('validation') or {}).get('min')
                            maximum_value = (column.get('validation') or {}).get('max')
                            if minimum_value not in (None, '') and decimal_value < Decimal(str(minimum_value)):
                                raise InvalidOperation
                            if maximum_value not in (None, '') and decimal_value > Decimal(str(maximum_value)):
                                raise InvalidOperation
                            if (
                                str(column.get('type') or '') == 'money'
                                and key != 'loan_fees'
                                and decimal_value != decimal_value.to_integral_value()
                            ):
                                errors[key] = f'Enter a whole KES amount in row {index + 1}.'
                                break
                        except (InvalidOperation, TypeError, ValueError):
                            errors[key] = (
                                f'Enter a valid {column.get("label") or column_key} '
                                f'in row {index + 1}.'
                            )
                            break
                    elif str(column.get('type') or '') == 'date':
                        from datetime import date
                        try:
                            date.fromisoformat(str(cell))
                        except ValueError:
                            errors[key] = f'Enter a valid date in row {index + 1}.'
                            break
                    elif isinstance(cell, str):
                        maximum_length = (column.get('validation') or {}).get('max_length')
                        if maximum_length not in (None, '') and len(cell) > int(maximum_length):
                            errors[key] = f'Enter no more than {maximum_length} characters in row {index + 1}.'
                            break
                if key in errors:
                    break
            continue
        if field_type in {'text', 'textarea', 'phone', 'national_id', 'date', 'choice', 'branch', 'county', 'sub_county'} and not isinstance(value, str):
            errors[key] = 'Enter a valid text value.'
        elif field_type == 'boolean' and not isinstance(value, bool):
            errors[key] = 'Choose yes or no.'
        elif field_type in {'money', 'number'}:
            try:
                decimal_value = Decimal(_normalized_numeric_text(value))
            except (InvalidOperation, TypeError, ValueError):
                errors[key] = 'Enter a valid amount.'
            else:
                if not decimal_value.is_finite():
                    errors[key] = 'Enter a valid amount.'
                elif (
                    field_type == 'money'
                    and str(field.get('source_type') or 'user_input') != 'system'
                    and decimal_value != decimal_value.to_integral_value()
                ):
                    errors[key] = 'Enter a whole KES amount without decimal places.'
                elif str(field.get('reporting_use') or 'unavailable') != 'unavailable':
                    digits = len(decimal_value.as_tuple().digits)
                    exponent = decimal_value.as_tuple().exponent
                    integer_digits = digits + exponent if exponent >= 0 else max(digits + exponent, 0)
                    decimal_places = max(-exponent, 0)
                    if integer_digits > 20 or decimal_places > 4:
                        errors[key] = 'Enter at most 20 whole-number digits and 4 decimal places.'
                if key not in errors:
                    minimum = validation.get('min')
                    maximum = validation.get('max')
                    try:
                        if minimum not in (None, '') and decimal_value < Decimal(str(minimum)):
                            errors[key] = f'Enter a value of at least {minimum}.'
                        elif maximum not in (None, '') and decimal_value > Decimal(str(maximum)):
                            errors[key] = f'Enter a value no greater than {maximum}.'
                    except (InvalidOperation, TypeError, ValueError):
                        errors[key] = 'This field has invalid configured limits.'
        if field_type == 'national_id':
            from core.services.identifiers import validate_kenyan_national_id
            if not validate_kenyan_national_id(value):
                errors[key] = 'Enter a National ID using 1 to 9 digits only.'
        elif field_type == 'phone':
            from core.services.identifiers import normalize_kenyan_phone
            if not normalize_kenyan_phone(value):
                errors[key] = 'Enter a valid Kenyan mobile number.'
        if key in errors:
            continue
        if (
            field_type in {'text', 'textarea', 'phone', 'national_id', 'branch', 'county', 'sub_county'}
            and str(field.get('reporting_use') or 'unavailable') != 'unavailable'
            and len(value) > 500
        ):
            errors[key] = 'Enter no more than 500 characters for this reportable field.'
            continue
        if field_type in {'text', 'textarea', 'phone', 'national_id', 'branch', 'county', 'sub_county'}:
            minimum_length = validation.get('min_length') if field_type != 'national_id' else None
            maximum_length = validation.get('max_length') if field_type != 'national_id' else None
            if minimum_length not in (None, '') and len(value) < int(minimum_length):
                errors[key] = f'Enter at least {minimum_length} characters.'
                continue
            if maximum_length not in (None, '') and len(value) > int(maximum_length):
                errors[key] = f'Enter no more than {maximum_length} characters.'
                continue
            pattern = str(validation.get('pattern') or '') if field_type != 'national_id' else ''
            if pattern and re.fullmatch(pattern[:200], value[:2000]) is None:
                errors[key] = 'Enter the value in the required format.'
                continue
        if field_type == 'choice':
            allowed = {
                str(item.get('code') if isinstance(item, dict) else item).strip()
                for item in (field.get('options') or [])
            }
            if value not in allowed:
                errors[key] = 'Choose an available option.'
        elif field_type == 'date':
            from datetime import date, timedelta
            try:
                parsed_date = date.fromisoformat(value)
            except ValueError:
                errors[key] = 'Enter a valid date.'
            else:
                earliest = validation.get('min_date')
                latest = validation.get('max_date')
                try:
                    if earliest and parsed_date < date.fromisoformat(str(earliest)):
                        errors[key] = f'Choose a date on or after {earliest}.'
                    elif latest and parsed_date > date.fromisoformat(str(latest)):
                        errors[key] = f'Choose a date on or before {latest}.'
                except ValueError:
                    errors[key] = 'This field has invalid configured date limits.'
                if key == 'applicant_dob' and key not in errors:
                    today = timezone.localdate()
                    if parsed_date > today:
                        errors[key] = 'Applicant date of birth cannot be in the future.'
                    elif parsed_date < today - timedelta(days=366 * 120):
                        errors[key] = 'Applicant date of birth is outside the supported range.'
    if require_complete:
        guarantor_two_keys = [key for key in known if key.startswith('guarantor_2_')]
        if guarantor_two_keys and any(payload.get(key) not in (None, '', []) for key in guarantor_two_keys):
            required_identity_suffixes = {
                'name', 'full_name', 'national_id', 'id_number', 'phone',
                'phone_number', 'relationship', 'residence_location',
            }
            for key in guarantor_two_keys:
                suffix = key.removeprefix('guarantor_2_')
                if suffix in required_identity_suffixes and payload.get(key) in (None, '', []):
                    errors.setdefault(key, 'Complete Guarantor 2 identity details or clear the optional guarantor.')
    # New explicitly bound geography uses the same catalogue on UI and server.
    # No new interpretation is imposed on legacy unbound location snapshots.
    for field in fields:
        parent_key = (field.get('validation') or {}).get('parent_field')
        if not parent_key:
            continue
        key = field['key']
        if payload.get(key) and not payload.get(parent_key):
            errors[key] = 'Choose the county first.'
            continue
        from core.services.location_catalog import resolve_location
        county = resolve_location(payload.get(parent_key), location_type='county')
        sub_county = resolve_location(payload.get(key), location_type='sub_county', parent=county)
        if payload.get(parent_key) and not county:
            errors[parent_key] = 'Choose an available county.'
        elif payload.get(key) and (not sub_county or sub_county.parent_id != county.pk):
            errors[key] = 'Choose a sub-county within the selected county.'
    return ValidationResult(not errors, errors)


def normalize_form_payload(schema: dict[str, Any], payload: Any) -> dict[str, Any]:
    """Canonicalize collection identities and Decimal cells before validation/storage."""
    if not isinstance(payload, dict):
        return payload
    normalized = dict(payload)
    from core.services.identifiers import normalize_kenyan_phone, validate_kenyan_national_id

    for field in _schema_fields(schema):
        key = str(field.get('key') or '')
        field_type = str(field.get('type') or '')
        if key in normalized and field_type == 'national_id':
            value = validate_kenyan_national_id(normalized.get(key))
            if value:
                normalized[key] = value
        elif key in normalized and field_type == 'phone':
            value = normalize_kenyan_phone(normalized.get(key))
            if value:
                normalized[key] = value
        if field_type != 'repeating_group' or key not in normalized:
            continue
        rows = normalized.get(key)
        if not isinstance(rows, list):
            continue
        columns = {
            str(item.get('key') or ''): str(item.get('type') or '')
            for item in ((field.get('structure') or {}).get('columns') or [])
            if isinstance(item, dict)
        }
        cleaned = []
        for raw in rows:
            if not isinstance(raw, dict):
                cleaned.append(raw)
                continue
            row = dict(raw)
            try:
                row['row_id'] = str(uuid.UUID(str(row.get('row_id') or '')))
            except (TypeError, ValueError, AttributeError):
                row['row_id'] = str(uuid.uuid4())
            for column_key, column_type in columns.items():
                cell = row.get(column_key)
                if cell in (None, '', [], {}):
                    row[column_key] = ''
                    continue
                if isinstance(cell, str):
                    row[column_key] = cell.strip()
                if column_type == 'national_id':
                    validated = validate_kenyan_national_id(row[column_key])
                    if validated:
                        row[column_key] = validated
                elif column_type == 'phone':
                    normalized_phone = normalize_kenyan_phone(row[column_key])
                    if normalized_phone:
                        row[column_key] = normalized_phone
                elif column_type in {'money', 'number'}:
                    try:
                        numeric_cell = _normalized_numeric_text(row[column_key])
                        row[column_key] = format(Decimal(numeric_cell), 'f')
                    except (InvalidOperation, TypeError, ValueError):
                        pass
            cleaned.append(row)
        normalized[key] = cleaned
    return normalized


def synchronize_legacy_security_values(values: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Keep the legacy first-security scalars aligned with the canonical collection."""
    merged = {**(existing or {}), **values}
    assets = merged.get('secured_assets')
    if isinstance(assets, list) and assets:
        first = assets[0] if isinstance(assets[0], dict) else {}
        merged['security_1_description'] = first.get('description', '')
        merged['security_1_current_value'] = first.get('estimated_value', '')
    elif 'security_1_description' in values or 'security_1_current_value' in values:
        prior = assets[0] if isinstance(assets, list) and assets and isinstance(assets[0], dict) else {}
        row = {
            'row_id': str(prior.get('row_id') or uuid.uuid4()),
            'description': merged.get('security_1_description', ''),
            'estimated_value': merged.get('security_1_current_value', ''),
        }
        if row['description'] not in (None, '') or row['estimated_value'] not in (None, ''):
            merged['secured_assets'] = [row, *(assets[1:] if isinstance(assets, list) else [])]
    return merged


def _missing_application_requirements(
    application: LoanOriginationApplication, *, stage: str,
) -> list[dict[str, str]]:
    from origination.services.origination_evidence import requirement_has_evidence
    from origination.services.identity_copies import collection_enabled, ID_KEYS
    result = []
    evidence = application.product_requirement_evidence or {}
    for item in (application.product_terms_snapshot or {}).get('requirements', []):
        if not isinstance(item, dict):
            continue
        if item.get('key') in ID_KEYS and collection_enabled(application):
            continue
        validation = item.get('validation') if isinstance(item.get('validation'), dict) else {}
        required = bool(item.get('required'))
        required_when = validation.get('required_when')
        if required_when:
            if (
                isinstance(required_when, dict)
                and required_when.get('operator') == 'first_origination_application'
            ):
                from core.services.identifiers import normalize_national_id
                applicant_id = normalize_national_id(
                    application.form_payload.get('applicant_id_number')
                    or application.form_payload.get('applicant_national_id') or ''
                )
                prior = LoanOriginationApplication.objects.exclude(
                    pk=application.pk,
                ).exclude(status=LoanOriginationApplication.STATUS_CANCELLED)
                if application.customer_id:
                    already_known = prior.filter(customer_id=application.customer_id).exists()
                else:
                    already_known = any(
                        normalize_national_id(
                            payload.get('applicant_id_number')
                            or payload.get('applicant_national_id') or ''
                        ) == applicant_id
                        for payload in prior.values_list('form_payload', flat=True)
                        if isinstance(payload, dict)
                    )
                required = bool(applicant_id) and not already_known
            else:
                from origination.services.origination_documents import rule_matches
                required = rule_matches(required_when, application.form_payload)
        if not (
            required and str(item.get('enforcement_stage') or '') == str(stage or '')
            and str(item.get('workflow') or '') in {'', 'loan_origination'}
        ):
            continue
        key = str(item.get('key') or '')
        requirement_type = str(item.get('type') or 'text')
        value = evidence.get(key)
        valid = value not in (None, '', [], {})
        if requirement_type == 'document':
            valid = requirement_has_evidence(application, key)
        elif requirement_type in {'checkbox', 'eligibility'}:
            valid = value is True
        elif requirement_type in {'amount', 'money', 'number'} and valid:
            try:
                amount = Decimal(str(value))
                minimum = validation.get('min')
                maximum = validation.get('max')
                valid = (minimum in (None, '') or amount >= Decimal(str(minimum))) and (
                    maximum in (None, '') or amount <= Decimal(str(maximum))
                )
            except (InvalidOperation, TypeError, ValueError):
                valid = False
        if not valid:
            result.append({
                'key': key,
                'label': str(item.get('label') or key),
                'type': requirement_type,
            })
    return result


def _record_event(
    application, action: str, *, actor, request_id: str = '', before=None,
    after=None, metadata=None, adopt_form_projection: bool = True,
) -> None:
    metadata = dict(metadata or {})
    if (adopt_form_projection and (application.status in {'draft', 'correction_required'}
                 or (before or {}).get('status') in {'draft', 'correction_required'})):
        # Retain adoption after an existing draft is submitted, without changing
        # its immutable schema/layout snapshots or older submitted applications.
        metadata['form_projection_version'] = 2
        application._form_projection_version = 2
    event = OriginationApplicationEvent.objects.create(
        application=application,
        action=action,
        revision=application.revision,
        actor=actor,
        request_id=request_id,
        before_values=before or {},
        after_values=after or {},
        metadata=metadata,
    )
    from core.services.compliance_audit import record_event
    record_event(
        workflow='loan_origination', action=f'origination.{action}', category='workflow',
        origin='human' if actor else 'system', subject_type='loan_origination_application',
        subject_id=str(application.pk), actor=actor, authority_user=actor,
        request_id=request_id, source_model='OriginationApplicationEvent',
        source_event_id=str(event.pk),
        deduplication_key=f'portal:OriginationApplicationEvent:{event.pk}',
        after_values={'status': application.status, 'revision': application.revision},
        metadata={'product_key': application.product_definition.product_key}, sensitive=True,
        occurred_at=event.occurred_at,
    )


def _location_field_keys(schema: dict[str, Any]) -> dict[str, str]:
    """Keep explicit person locations separate; preserve unbound legacy selection."""
    fields = _schema_fields(schema)
    keys = {field['type']: field['key'] for field in fields
            if field.get('type') in {'branch', 'county', 'sub_county'}}
    bound = [field for field in fields if field.get('type') == 'sub_county'
             and (field.get('validation') or {}).get('parent_field')]
    if bound:
        applicant = next((field for field in bound
                          if (field.get('value_contract') or {}).get('subject') == 'applicant'
                          or field.get('key', '').startswith('applicant_')), bound[0])
        keys.update(county=applicant['validation']['parent_field'], sub_county=applicant['key'])
    return keys


def apply_choice_display_values(
    context: dict[str, Any], schema: dict[str, Any] | None, *, include_repeating: bool = True,
) -> dict[str, Any]:
    """Keep canonical choice values for conditions while exposing labels to text overlays."""
    canonical_values = dict(context.get('_canonical_values') or {})
    for field in _schema_fields(schema or {}):
        if field.get('type') == 'repeating_group':
            if not include_repeating:
                continue
            key = str(field.get('key') or '')
            rows = context.get(key)
            if isinstance(rows, list):
                # Keep repeated preview calls idempotent, including child choices.
                canonical_values.setdefault(key, json.loads(json.dumps(rows)))
                child_schema = {'fields': (field.get('structure') or {}).get('columns', [])}
                context[key] = [apply_choice_display_values(dict(row), child_schema)
                                if isinstance(row, dict) else row for row in rows]
            continue
        if str(field.get('type') or '') != 'choice':
            continue
        key = str(field.get('key') or '')
        stored = context.get(key)
        for option in field.get('options') or []:
            if not isinstance(option, dict):
                continue
            code = str(option.get('code') or '')
            label = str(option.get('label') or code)
            if str(stored) not in {code, label}:
                continue
            canonical_values[key] = code
            context[key] = label
            break
    if canonical_values:
        context['_canonical_values'] = canonical_values
    return context


def preview_context(application: LoanOriginationApplication) -> dict[str, Any]:
    from origination.services.origination_value_contracts import form_projection_enabled, application_input_schema, entered_payload, enabled
    if form_projection_enabled(application) and not enabled(application.schema_snapshot):
        from copy import copy
        application = copy(application)
        application.form_payload = entered_payload(application.form_payload, schema=application_input_schema(application))
    terms = application.product_terms_snapshot or {}
    applicant_name = ' '.join(
        str(application.form_payload.get(key) or '').strip()
        for key in ('applicant_first_name', 'applicant_middle_name', 'applicant_surname')
        if str(application.form_payload.get(key) or '').strip()
    )
    applicant_name = (
        applicant_name
        or str(application.form_payload.get('applicant_full_name') or '').strip()
        or str(application.form_payload.get('borrower_full_name') or '').strip()
    )
    from origination.services.origination_commercial_terms import commercial_contract_enabled
    governed_commercial = commercial_contract_enabled(application.schema_snapshot)
    quote = application.product_quote_snapshot or {}
    quote_inputs = quote.get('inputs') or {}
    quote_terms = quote.get('terms') or terms
    quote_fees = quote.get('fees') or []
    context = {
        **application.form_payload,
        'reference_number': application.reference_number,
        'branch_code': application.branch,
        'loan_officer_name': application.officer.get_full_name() or application.officer.get_username(),
        'application_date': timezone.localdate(application.created_at).isoformat(),
        'product_code': str(terms.get('product_code') or application.product_definition.product_key),
        'product_name': str(terms.get('product_name') or application.product_definition.name),
        'loan_product': str(terms.get('product_name') or application.product_definition.name),
        'loan_product_other': str(terms.get('product_name') or application.product_definition.name),
        'borrower_full_name': applicant_name,
        'deponent_full_name': applicant_name,
        'acknowledgement_recipient_name': applicant_name,
        'repayment_frequency': str(
            application.form_payload.get('contract_repayment_frequency')
            or application.form_payload.get('repayment_frequency')
            or quote_terms.get('repayment_frequency')
            or terms.get('repayment_frequency') or ''
        ).replace('_', ' ').title(),
        'interest_rate': str(
            application.form_payload.get('contract_interest_rate_percent')
            or application.form_payload.get('interest_rate')
            or quote_terms.get('interest_rate') or terms.get('interest_rate') or ''
        ),
        'installment_amount': str(
            application.form_payload.get('installment_amount')
            or application.form_payload.get('daily_weekly_repayment_amount')
            or quote.get('installment_amount')
            or ''
        ),
        'bro_1_name': application.officer.get_full_name() or application.officer.get_username(),
        'bro_2_name': '',
        # Reviewers and Branch Manager signers are separate workflow roles.
        # The real Branch Manager identity is bound by the staff-signing action,
        # never inferred from the checker who approved the packet.
        'branch_manager_name': '',
    }
    approved_amount = (
        application.form_payload.get('approval_amount')
        or application.form_payload.get('loan_amount')
        or ''
    )
    context.setdefault('approval_amount', approved_amount)
    context.setdefault('amount_advanced', approved_amount)
    context.setdefault('acknowledgement_amount', approved_amount)
    def _sum_payload(*keys: str) -> Decimal:
        total = Decimal('0')
        for key in keys:
            try:
                total += Decimal(str(application.form_payload.get(key) or '0'))
            except (InvalidOperation, TypeError, ValueError):
                continue
        return total

    other_business_income = Decimal('0')
    for row in application.form_payload.get('business_other_income_lines') or []:
        try:
            other_business_income += Decimal(str(row.get('amount') or '0'))
        except (AttributeError, InvalidOperation, TypeError, ValueError):
            continue
    business_total_income = _sum_payload('business_sales_amount') + other_business_income
    business_total_expenses = _sum_payload(
        'business_purchases_amount', 'business_rent_expense', 'business_payroll_expense',
        'business_utilities_expense', 'business_other_expense',
    )
    household_total_income = _sum_payload(
        'net_monthly_salary', 'household_spouse_net_salary', 'monthly_income',
        'household_pension_income', 'household_other_income',
    )
    household_total_expenses = _sum_payload(
        'household_rent_expense', 'household_school_fees_expense',
        'household_transport_expense', 'household_utilities_expense',
        'household_food_expense', 'household_other_loan_repayment',
        'household_medical_expense', 'household_entertainment_expense',
    )
    context.update({
        'business_total_income': format(business_total_income, 'f'),
        'business_total_expenses': format(business_total_expenses, 'f'),
        'business_net_surplus': format(business_total_income - business_total_expenses, 'f'),
        'household_total_income': format(household_total_income, 'f'),
        'household_total_expenses': format(household_total_expenses, 'f'),
        'household_net_surplus': format(household_total_income - household_total_expenses, 'f'),
    })
    assets = context.get('secured_assets')
    if isinstance(assets, list):
        total = Decimal('0')
        for row in assets:
            try:
                total += Decimal(str(row.get('estimated_value') or '0')) if isinstance(row, dict) else Decimal('0')
            except (InvalidOperation, TypeError, ValueError):
                continue
        context['secured_assets_total'] = format(total, 'f')
    if governed_commercial:
        tenor = application.form_payload.get('repayment_tenor') or quote_inputs.get('tenor') or ''
        tenor_unit = (
            application.form_payload.get('repayment_tenor_unit')
            or quote_inputs.get('tenor_unit') or quote_terms.get('tenor_unit') or ''
        )
        derived = {
            'repayment_tenor_unit': tenor_unit,
            'contract_currency': quote.get('currency') or quote_terms.get('currency') or '',
            'contract_interest_rate_percent': quote_terms.get('interest_rate') or '',
            'contract_interest_method': quote_terms.get('interest_method') or '',
            'contract_interest_rate_period': quote_terms.get('interest_rate_period') or '',
            'contract_repayment_frequency': quote_terms.get('repayment_frequency') or '',
            'installment_count': quote.get('installment_count') or '',
            'installment_amount': quote.get('installment_amount') or '',
            'final_installment_amount': quote.get('final_installment_amount') or '',
            'financed_principal_amount': quote.get('financed_principal') or '',
            'total_interest_amount': quote.get('interest') or '',
            'total_repayment_amount': quote.get('total_repayment') or '',
            'financed_fee_total': quote.get('financed_fees') or '',
            'upfront_fee_total': quote.get('upfront_fees') or '',
            'loan_fees': quote_fees,
            'repayment_period': ' '.join(filter(None, [str(tenor), str(tenor_unit)])).strip(),
            'daily_weekly_repayment_amount': quote.get('installment_amount') or '',
        }
        # Frozen v1 applications retain entered values. Policy-derived v2
        # values fill keys that the application payload no longer owns.
        for key, value in derived.items():
            if value not in (None, '', []):
                context.setdefault(key, value)
    context['_date_fields'] = [
        str(field.get('key') or '') for field in _schema_fields(application.schema_snapshot)
        if str(field.get('type') or '') == 'date'
    ] + ['application_date']
    from origination.services.origination_value_contracts import enabled, resolve_packet_values, ValueContractError
    if enabled(application.schema_snapshot):
        try:
            resolved = resolve_packet_values(application, system=context)
        except ValueContractError as exc:
            raise OriginationError(str(exc), errors=exc.errors) from exc
        # Generated values are never rescued by request-based legacy defaults.
        for key in ('approval_amount', 'amount_advanced', 'acknowledgement_amount', 'home_visit_completed_date'):
            context[key] = ''
        # Only declared fields and reviewed system projections are available.
        # Do not carry legacy receipt/approval/owner aliases into v2 rendering.
        from origination.services.origination_value_contracts import SYSTEM_KEYS
        context = {key: value for key, value in context.items()
                   if key in SYSTEM_KEYS or key.startswith('_')}
        context.update(resolved['values'])
        context['_value_availability'] = resolved['availability']
        context['_document_values'] = resolved['documents']
        context['_value_contract_version'] = 2
    return apply_choice_display_values(context, application.schema_snapshot)


def render_application_preview(application: LoanOriginationApplication) -> bytes:
    """Render the approved PDF locally; no signing package or file is persisted."""
    definition = application.product_definition
    primary_document = application.packet_documents.select_related('template').filter(
        document_role='primary', selected=True,
    ).first()
    if primary_document and primary_document.template_id:
        try:
            from origination.services.origination_templates import load_template_source
            from core.services.partnership_laf_preview import render_template
            configuration = (primary_document.template_snapshot or {}).get('configuration') or {}
            return render_template(
                load_template_source(primary_document.template),
                configuration,
                preview_context(application),
            )
        except Exception as exc:
            from core.services.partnership_laf_preview import PartnershipLafPreviewError
            if isinstance(exc, PartnershipLafPreviewError):
                raise OriginationError(str(exc)) from exc
            raise
    # Until a signing package is prepared this endpoint is a live preview, so
    # it must reflect the latest published Admin calibration.  The signing
    # package remains immutable and continues to use its captured snapshot.
    from origination.services.origination_value_contracts import form_projection_enabled
    if not form_projection_enabled(application) and application.status in {
        LoanOriginationApplication.STATUS_DRAFT,
        LoanOriginationApplication.STATUS_CORRECTION_REQUIRED,
    }:
        latest_configuration = _published_template_configuration(definition)
        if latest_configuration and latest_configuration != application.template_configuration_snapshot:
            application.template_configuration_snapshot = latest_configuration
            application.save(update_fields=['template_configuration_snapshot', 'updated_at'])
    try:
        from core.services.partnership_laf_preview import (
            PartnershipLafPreviewError, render_origination_document, render_partnership_laf,
        )
        renderer = render_partnership_laf if definition.document_type == 'partnership_loan_application' else render_origination_document
        kwargs = {
            'version': definition.document_template_version,
            'expected_sha256': definition.document_template_sha256,
            'configuration': application.template_configuration_snapshot or None,
        }
        if renderer is render_origination_document:
            kwargs['document_type'] = definition.document_type
        return renderer(preview_context(application), **kwargs)
    except PartnershipLafPreviewError as exc:
        raise OriginationError(str(exc)) from exc


@transaction.atomic
def create_application(
    *, product_key: str, officer, branch: str, client_request_id: str,
    primary_template_id=None, supporting_template_ids=None,
    expected_catalogue_revision: str = '', supersedes_application=None,
    group_configuration=None,
) -> tuple[LoanOriginationApplication, bool]:
    client_request_id = _require_request_id(client_request_id)
    if group_configuration and (group_configuration.workflow or {}).get('type') != 'loan_origination':
        raise OriginationError('This group is not configured for Loan Origination.')
    from core.services.location_catalog import resolve_location
    branch = str(branch or '').strip()
    branch_record = resolve_location(branch, location_type='branch')
    definition = OriginationProductDefinition.objects.filter(
        product_key=product_key, is_active=True,
    ).first()
    if not definition:
        raise OriginationError('This origination product is not active.')
    catalogue_selection = bool(primary_template_id)
    validate_product_definition(definition, document_owned=catalogue_selection)
    supporting_template_ids = list(supporting_template_ids or [])
    request_digest = ''
    if catalogue_selection:
        from origination.services.origination_document_catalogue import selection_digest
        request_digest = selection_digest(
            branch=branch_record.name if branch_record else branch,
            product_version_id=definition.product_version_id,
            catalogue_revision_value=expected_catalogue_revision,
            primary_template_id=primary_template_id,
            supporting_template_ids=supporting_template_ids,
            supersedes_application_id=getattr(supersedes_application, 'pk', ''),
        )
    existing = LoanOriginationApplication.objects.filter(
        officer=officer, client_request_id=client_request_id,
    ).first()
    if existing:
        if existing.group_configuration_id != getattr(group_configuration, 'pk', None):
            raise OriginationConflict('This request ID was already used in a different group.')
        if request_digest and existing.creation_request_digest != request_digest:
            raise OriginationConflict(
                'This request ID was already used with different application or document choices.',
            )
        return existing, True
    from core.services.product_catalog import (
        active_product_version, product_is_available, serialize_product_version,
    )
    if definition.product_version_id:
        current = active_product_version(definition.product_version.product)
        if current is None or current.pk != definition.product_version_id:
            raise OriginationError('This product version is not currently effective.')
        if not product_is_available(
            definition.product_version.product, branch=branch_record,
            workflow='loan_origination', channel='portal',
        ):
            raise OriginationError('This product is not available for the selected branch in Loan Origination.')
    primary_template = None
    selected_supporting_templates = []
    catalogue = None
    selected_schema = None
    if catalogue_selection:
        from origination.services.origination_document_catalogue import resolve_catalogue_selection
        (
            primary_template, selected_supporting_templates, selected_schema, catalogue,
        ) = resolve_catalogue_selection(
            definition,
            primary_template_id=primary_template_id,
            supporting_template_ids=supporting_template_ids,
            expected_catalogue_revision=expected_catalogue_revision,
        )
    terms_snapshot = (
        serialize_product_version(definition.product_version)
        if definition.product_version_id else {}
    )
    from origination.services.origination_product_configuration import apply_configuration
    terms_snapshot = apply_configuration(terms_snapshot, definition)
    from origination.services.origination_documents import resolved_document_requirements
    if catalogue_selection:
        document_requirements = []
        seen_requirement_keys = set()
        for selected_template in [primary_template, *selected_supporting_templates]:
            for requirement in (selected_template.form_schema or {}).get('evidence_requirements', []) or []:
                key = str(requirement.get('key') or '') if isinstance(requirement, dict) else ''
                if key and key not in seen_requirement_keys:
                    document_requirements.append(json.loads(json.dumps(requirement)))
                    seen_requirement_keys.add(key)
    else:
        # Compatibility for historical direct service callers. The public API
        # requires an explicit catalogue selection and never enters this path.
        document_requirements = resolved_document_requirements(definition)
    if document_requirements:
        terms_snapshot = json.loads(json.dumps(terms_snapshot or {}))
        terms_snapshot['_document_requirements_base'] = deepcopy(terms_snapshot.get('requirements', []))
        requirements = [
            item for item in terms_snapshot.get('requirements', []) if isinstance(item, dict)
        ]
        by_key = {str(item.get('key') or ''): item for item in requirements}
        for item in document_requirements:
            key = str(item.get('key') or '')
            if key not in by_key:
                requirements.append(item)
                by_key[key] = item
        terms_snapshot['requirements'] = requirements
    application_id = uuid.uuid4()
    from core.services.location_catalog import location_snapshot, validate_location_selection
    branch_record, _county, _sub_county = validate_location_selection(
        branch_value=branch,
        source_workflow='loan_origination',
        source_model='LoanOriginationApplication',
        source_record_id=application_id,
        actor=officer,
        request_id=client_request_id,
    )
    if branch_record:
        branch = branch_record.name
    try:
        with transaction.atomic():
            from origination.services.origination_fields import snapshot_form_schema
            from origination.services.origination_commercial_terms import (
                commercial_contract_enabled, commercial_contract_version,
                initial_fee_rows,
            )
            schema_snapshot = snapshot_form_schema(
                selected_schema if catalogue_selection else definition.form_schema,
            )
            from origination.services.origination_consent import ACKNOWLEDGEMENT_VERSION
            schema_snapshot['acknowledgement_version'] = ACKNOWLEDGEMENT_VERSION
            schema_snapshot['identity_copy_policy'] = 1
            if catalogue_selection:
                schema_snapshot['document_completion_version'] = 1
                schema_snapshot['signer_binding_version'] = 1
                from origination.services.origination_commercial_terms import application_loan_inputs
                schema_snapshot['application_input_fields'] = application_loan_inputs()
                schema_snapshot['commercial_contract_version'] = 2
            initial_payload = {}
            if (
                commercial_contract_enabled(schema_snapshot)
                and commercial_contract_version(schema_snapshot) < 2
            ):
                initial_payload['loan_fees'] = initial_fee_rows(definition.product_version)
            if catalogue_selection:
                from origination.services.origination_documents import _primary_signer_rules
                from origination.services.origination_fields import template_form_contract
                _document_schema, document_signers = template_form_contract(primary_template)
                signer_rules_snapshot = _primary_signer_rules(
                    document_signers, definition.signer_rules, document_owned=True,
                )
                template_configuration_snapshot = (
                    (primary_template.published_configuration_revision.configuration
                     if primary_template.published_configuration_revision_id
                     else primary_template.placement_config) or {}
                )
            else:
                signer_rules_snapshot = definition.signer_rules
                template_configuration_snapshot = _published_template_configuration(definition)
            schema_snapshot['form_projection_version'] = 2
            from origination.services.application_references import next_application_reference
            reference = next_application_reference()
            application = LoanOriginationApplication.objects.create(
                id=application_id,
                reference_number=reference,
                display_reference=reference,
                product_definition=definition,
                product_version=definition.product_version,
                officer=officer,
                group_configuration=group_configuration,
                branch=branch,
                branch_ref=branch_record,
                location_snapshot=location_snapshot(branch=branch_record),
                schema_snapshot=schema_snapshot,
                form_payload=initial_payload,
                signer_rules_snapshot=signer_rules_snapshot,
                signing_policy_snapshot=definition.signing_policy,
                approval_roles_snapshot=json.loads(json.dumps(definition.approval_roles)),
                template_configuration_snapshot=template_configuration_snapshot,
                product_terms_snapshot=terms_snapshot,
                client_request_id=client_request_id,
                creation_request_digest=request_digest,
                supersedes_application=supersedes_application,
            )
    except IntegrityError:
        existing = LoanOriginationApplication.objects.filter(
            officer=officer, client_request_id=client_request_id,
        ).first()
        if existing:
            if existing.group_configuration_id != getattr(group_configuration, 'pk', None):
                raise OriginationConflict('This request ID was already used in a different group.')
            if request_digest and existing.creation_request_digest != request_digest:
                raise OriginationConflict(
                    'This request ID was already used with different application or document choices.',
                )
            return existing, True
        raise
    _record_event(
        application, 'created', actor=officer, request_id=client_request_id,
        after={
            'primary_template_id': str(primary_template_id or ''),
            'supporting_template_ids': sorted(str(item) for item in supporting_template_ids),
            'catalogue_revision': str(expected_catalogue_revision or ''),
            'supersedes_application_id': str(getattr(supersedes_application, 'pk', '') or ''),
        },
    )
    from origination.services.origination_documents import initialize_document_packet
    initialize_document_packet(
        application,
        primary_template=primary_template,
        selected_supporting_template_ids=supporting_template_ids,
        catalogue_revision=(catalogue or {}).get('catalogue_revision', ''),
    )
    primary_document = application.packet_documents.filter(
        document_role='primary', selected=True,
    ).first()
    if primary_document:
        resolved_configuration = (primary_document.template_snapshot or {}).get('configuration') or {}
        if resolved_configuration != application.template_configuration_snapshot:
            application.template_configuration_snapshot = resolved_configuration
            application.save(update_fields=['template_configuration_snapshot', 'updated_at'])
    from origination.services.origination_signing_plans import initialize_plan
    initialize_plan(application)
    return application, False


def _published_template_configuration(definition: OriginationProductDefinition) -> dict[str, Any]:
    from origination.models import OriginationDocumentTemplate
    template = OriginationDocumentTemplate.objects.filter(
        document_type=definition.document_type,
        version=definition.document_template_version,
        source_sha256=definition.document_template_sha256,
        status=OriginationDocumentTemplate.STATUS_ACTIVE,
    ).first()
    if not template:
        return {}
    revision = template.published_configuration_revision
    return (revision.configuration if revision else template.placement_config) or {}


@transaction.atomic
def restart_application_with_main_laf(
    *, application_id, officer, primary_template_id, supporting_template_ids,
    expected_revision: int, expected_catalogue_revision: str, client_request_id: str,
) -> tuple[LoanOriginationApplication, bool]:
    """Cancel a draft and start blank; historical completed requests still replay."""
    client_request_id = _require_request_id(client_request_id)
    # product_version and branch_ref are nullable and must not be included in
    # the row-locking query on PostgreSQL.
    source = LoanOriginationApplication.objects.select_for_update().select_related(
        'product_definition',
    ).get(pk=application_id)
    if source.officer_id != officer.pk:
        raise OriginationError('Only the assigned officer may restart this application.')
    current_primary_id = source.packet_documents.filter(
        document_role='primary', selected=True,
    ).values_list('template_id', flat=True).first()
    if current_primary_id and str(current_primary_id) == str(primary_template_id):
        raise OriginationError('Choose a different Main LAF before restarting this draft.')
    if source.status == source.STATUS_CANCELLED:
        existing = LoanOriginationApplication.objects.filter(
            officer=officer, client_request_id=client_request_id,
            supersedes_application=source,
            group_configuration=source.group_configuration,
        ).first()
        if not existing:
            raise OriginationError('This draft was already cancelled and cannot be restarted again.')
        # Do not re-resolve today's catalogue/product on an accepted historical
        # retry, or erase answers entered on the replacement since its creation.
        from origination.services.origination_document_catalogue import selection_digest
        digest = selection_digest(
            branch=existing.branch, product_version_id=existing.product_version_id,
            catalogue_revision_value=expected_catalogue_revision,
            primary_template_id=primary_template_id,
            supporting_template_ids=supporting_template_ids,
            supersedes_application_id=source.pk,
        )
        if digest != existing.creation_request_digest:
            raise OriginationConflict('This retry contains different document choices.')
        return existing, True
    if source.status != source.STATUS_DRAFT:
        raise OriginationError('Only a draft application can be restarted with another Main LAF.')
    if int(expected_revision) != source.revision:
        raise OriginationConflict('This application changed. Refresh before restarting it.')

    replacement, replayed = create_application(
        product_key=source.product_definition.product_key,
        officer=officer,
        branch=source.branch_ref.name if source.branch_ref_id else source.branch,
        client_request_id=client_request_id,
        primary_template_id=primary_template_id,
        supporting_template_ids=supporting_template_ids,
        expected_catalogue_revision=expected_catalogue_revision,
        supersedes_application=source,
        group_configuration=source.group_configuration,
    )
    if replayed:
        return replacement, True

    _record_event(
        replacement, 'restarted_with_main_laf', actor=officer,
        after={'source_application_id': str(source.pk), 'copied_field_keys': [], 'blank_restart': True},
    )
    source.status = source.STATUS_CANCELLED
    source.save(update_fields=['status', 'updated_at'])
    _record_event(
        source, 'cancelled_for_main_laf_restart', actor=officer,
        after={'replacement_application_id': str(replacement.pk)},
    )
    return replacement, False


@transaction.atomic
def save_application_fields(
    *, application_id, actor, payload: Any, expected_revision: int, request_id: str,
    requirement_evidence: Any = None, custom_values: Any = None,
    selected_fee_keys: Any = None,
) -> LoanOriginationApplication:
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().select_related('product_definition').get(pk=application_id)
    from origination.services.origination_value_contracts import enabled, request_fingerprint
    value_fingerprint = request_fingerprint([payload, requirement_evidence, custom_values, selected_fee_keys]) if enabled(application.schema_snapshot) else ''
    if request_id and application.events.filter(request_id=request_id).exists():
        if value_fingerprint:
            replay = application.events.get(request_id=request_id)
            if application.officer_id != actor.pk or replay.metadata.get('value_request_sha256') != value_fingerprint:
                raise OriginationConflict('This retry contains different field changes.')
        return application
    if application.officer_id != actor.pk:
        raise OriginationError('Only the assigned officer may edit this application.')
    if application.status not in {
        LoanOriginationApplication.STATUS_DRAFT,
        LoanOriginationApplication.STATUS_CORRECTION_REQUIRED,
    }:
        raise OriginationError('This application is no longer editable.')
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed on another device. Refresh before saving again.')
    from origination.services.origination_value_contracts import enabled, packet_contract, normalize_changes, application_input_schema, ValueContractError
    from origination.services.origination_value_contracts import form_projection_enabled, entered_payload, PERSON_LINKS_KEY
    projected = form_projection_enabled(application)
    input_schema = application.schema_snapshot
    if enabled(application.schema_snapshot):
        try:
            contract = packet_contract(application)
            input_schema = application_input_schema(application)
            payload, _ = normalize_changes(contract, payload, application.form_payload or {}, preserve_inactive_links=projected)
        except ValueContractError as exc:
            raise OriginationError(str(exc), errors=exc.errors) from exc
    elif projected and isinstance(payload, dict):
        try:
            input_schema = application_input_schema(application)
        except ValueContractError as exc:
            raise OriginationError(str(exc), errors=exc.errors) from exc
        active_keys = {field['key'] for field in _schema_fields(input_schema)}
        invalid = set(payload) - active_keys
        if invalid:
            raise OriginationError('These fields are not part of the current form.',
                                   errors={key: 'This field is not active.' for key in invalid})
        payload = {**entered_payload(application.form_payload or {}, schema=input_schema), **payload}
    if projected and isinstance(payload, dict):
        links = {PERSON_LINKS_KEY: payload[PERSON_LINKS_KEY]} if PERSON_LINKS_KEY in payload else {}
        payload = {**entered_payload(payload, schema=input_schema), **links}
    correcting = application.status == LoanOriginationApplication.STATUS_CORRECTION_REQUIRED
    targets = correction_targets(application) if correcting else None
    if correcting and not any(targets.values()):
        raise OriginationError('This correction request has no editable targets. Ask the checker to replace it.')
    payload = normalize_form_payload(input_schema, payload)
    schema_keys = {str(item.get('key') or '') for item in _schema_fields(input_schema)}
    if isinstance(payload, dict) and (not enabled(application.schema_snapshot) or 'secured_assets' in schema_keys) and (
        'secured_assets' in payload
        or ({'security_1_description', 'security_1_current_value'} & set(payload) and 'secured_assets' in schema_keys)
    ):
        synchronized = synchronize_legacy_security_values(payload, application.form_payload)
        if enabled(application.schema_snapshot):
            payload = {**payload, **{key: value for key, value in synchronized.items() if key in schema_keys}}
        else:
            payload = {key: value for key, value in synchronized.items() if key in schema_keys}
    from origination.services.origination_value_contracts import entered_payload
    result = validate_form_payload(input_schema, entered_payload(payload, schema=input_schema) if enabled(application.schema_snapshot) else payload, require_complete=False)
    if not result.valid:
        raise OriginationError(next(iter(result.errors.values())), errors=result.errors)
    if correcting:
        comparison_payload = {**application.form_payload, **payload} if projected else payload
        disallowed_fields = _changed_keys(application.form_payload, comparison_payload) - targets['field']
        if disallowed_fields:
            raise OriginationError(
                'Only fields requested by the checker may be changed.',
                errors={key: 'This field is locked for this correction.' for key in disallowed_fields},
            )
        incoming_requirements = (
            requirement_evidence if requirement_evidence is not None
            else application.product_requirement_evidence
        )
        disallowed_requirements = (
            _changed_keys(application.product_requirement_evidence, incoming_requirements)
            - targets['requirement']
        )
        if disallowed_requirements:
            raise OriginationError(
                'Only requirements requested by the checker may be changed.',
                errors={f'requirement:{key}': 'This requirement is locked.' for key in disallowed_requirements},
            )
        if custom_values is not None and custom_values != application.product_custom_values:
            raise OriginationError('Product-specific values are locked during this correction.')
        if selected_fee_keys is not None and selected_fee_keys != application.product_selected_fee_keys:
            raise OriginationError('Fee selections are locked during this correction.')
    if requirement_evidence is not None and not isinstance(requirement_evidence, dict):
        raise OriginationError('Product requirement evidence must be an object.')
    if custom_values is not None and not isinstance(custom_values, dict):
        raise OriginationError('Product custom values must be an object.')
    if selected_fee_keys is not None and not isinstance(selected_fee_keys, list):
        raise OriginationError('Selected product fees must be a list.')
    selected_fee_keys = (
        list(dict.fromkeys(str(value).strip() for value in selected_fee_keys if str(value).strip()))
        if selected_fee_keys is not None else application.product_selected_fee_keys
    )
    from origination.services.origination_commercial_terms import commercial_contract_version
    if commercial_contract_version(application.schema_snapshot) >= 2:
        # Contract v2 applies mandatory policy fees automatically and does not
        # permit per-application optional fee selection.
        selected_fee_keys = []
    if application.product_version_id:
        allowed_fee_keys = set(application.product_version.fees.filter(mandatory=False).values_list('key', flat=True))
        if set(selected_fee_keys) - allowed_fee_keys:
            raise OriginationError('One or more selected fees are not available for this product version.')
    if custom_values is not None:
        from core.services.product_catalog import validate_custom_values
        if (application.product_terms_snapshot or {}).get('_origination_configuration_version'):
            from origination.services.origination_product_configuration import validate_snapshot_custom_values
            errors = validate_snapshot_custom_values(application.product_terms_snapshot, custom_values)
        else:
            errors = validate_custom_values(application.product_version, custom_values, workflow='loan_origination')
        if errors:
            raise OriginationError(
                next(iter(errors.values())),
                errors={f'custom:{key}': value for key, value in errors.items()},
            )
    quote_snapshot = application.product_quote_snapshot
    from origination.services.origination_commercial_terms import (
        commercial_contract_enabled, quote_snapshot as commercial_quote_snapshot,
        validate_commercial_terms,
    )
    commercial_validation = None
    if commercial_contract_enabled(application.schema_snapshot):
        commercial_validation = validate_commercial_terms(
            application, payload=payload, selected_fee_keys=selected_fee_keys,
        )
        # A successful save creates a new application revision. Commercial
        # exceptions are deliberately bound to the exact pre-save revision, so
        # the saved readiness snapshot must not imply that the old approval
        # carries forward. Internal/input findings remain non-waivable in all
        # cases; policy findings require a fresh exception for the new revision.
        if commercial_validation.get('exception'):
            commercial_validation['exception'] = None
            commercial_validation['blocking_findings'] = list(commercial_validation['findings'])
            commercial_validation['ready'] = not commercial_validation['blocking_findings']
        quote_snapshot = commercial_quote_snapshot(commercial_validation)
    elif application.product_version_id:
        amount_key = application.product_version.quote_amount_field_key
        tenor_key = application.product_version.quote_tenor_field_key
        amount_value = payload.get(amount_key)
        tenor_value = payload.get(tenor_key)
        if amount_value not in (None, '') and tenor_value not in (None, ''):
            match = re.search(r'\d+', str(tenor_value))
            if not match:
                raise OriginationError(f'{tenor_key.replace("_", " ").title()} must contain a whole number.')
            from core.services.product_catalog import ProductCatalogError
            from core.services.product_quotes import calculate_product_quote
            try:
                quote_snapshot = calculate_product_quote(
                    application.product_version, amount=amount_value, tenor=match.group(0),
                    optional_fee_keys=selected_fee_keys,
                )
            except ProductCatalogError as exc:
                raise OriginationError(str(exc)) from exc
    before = {'status': application.status, 'revision': application.revision}
    from core.services.location_catalog import location_snapshot, validate_location_selection
    location_keys = _location_field_keys(input_schema)
    county_key = location_keys.get('county') or next((
        key for key in ('county', 'applicant_county', 'business_county')
        if str(payload.get(key) or '').strip()
    ), '')
    sub_county_key = location_keys.get('sub_county') or next((
        key for key in ('sub_county', 'subcounty', 'applicant_sub_county', 'business_sub_county')
        if str(payload.get(key) or '').strip()
    ), '')
    branch_record, county_record, sub_county_record = validate_location_selection(
        branch_value=application.branch_ref or application.branch,
        county_value=payload.get(county_key, '') if county_key else '',
        sub_county_value=payload.get(sub_county_key, '') if sub_county_key else '',
        source_workflow='loan_origination',
        source_model='LoanOriginationApplication',
        source_record_id=application.pk,
        actor=actor,
        request_id=request_id,
    )
    if projected and not county_key:
        county_record = application.county_ref
    if projected and not sub_county_key and (not county_key or county_record == application.county_ref):
        sub_county_record = application.sub_county_ref
    branch_key = location_keys.get('branch', '')
    if branch_key and str(payload.get(branch_key) or '').strip():
        from core.services.location_catalog import resolve_location
        payload_branch = resolve_location(payload[branch_key], location_type='branch')
        if not payload_branch or not branch_record or payload_branch.pk != branch_record.pk:
            raise OriginationError('The form branch must match the application branch.')
        payload[branch_key] = branch_record.name
    if county_key and county_record:
        payload[county_key] = county_record.name
    if sub_county_key and sub_county_record:
        payload[sub_county_key] = sub_county_record.name
    application.form_payload = {**(application.form_payload or {}), **payload} if projected else payload
    application.identity_snapshot = applicant_identity_snapshot(
        payload, schema=application.schema_snapshot,
        signer_rules=application.signer_rules_snapshot,
    )
    application.branch_ref = branch_record
    application.county_ref = county_record
    application.sub_county_ref = sub_county_record
    application.location_snapshot = location_snapshot(
        branch=branch_record, county=county_record, sub_county=sub_county_record,
    )
    application.product_quote_snapshot = quote_snapshot
    if requirement_evidence is not None:
        application.product_requirement_evidence = requirement_evidence
    if custom_values is not None:
        application.product_custom_values = custom_values
    application.product_selected_fee_keys = selected_fee_keys
    # Adopt only on a successful draft write, never for an existing signing package.
    from origination.services.origination_consent import ACKNOWLEDGEMENT_VERSION
    acknowledgement_adopted = not application.signing_packages.exclude(status='cancelled').exists()
    application.revision += 1
    application.status = (
        LoanOriginationApplication.STATUS_CORRECTION_REQUIRED
        if correcting else LoanOriginationApplication.STATUS_DRAFT
    )
    application.save(update_fields=[
        'form_payload', 'identity_snapshot', 'product_quote_snapshot', 'product_requirement_evidence', 'product_custom_values',
        'product_selected_fee_keys',
        'branch_ref', 'county_ref', 'sub_county_ref', 'location_snapshot',
        'revision', 'status', 'updated_at',
    ])
    from origination.services.origination_documents import refresh_document_applicability
    refresh_document_applicability(application)
    _record_event(
        application, 'fields_saved', actor=actor, request_id=request_id, before=before,
        metadata={**(
            {
                'commercial_terms': commercial_validation['entered_terms'],
                'commercial_terms_sha256': commercial_validation['entered_terms_sha256'],
                'expected_quote': commercial_validation['expected_quote'],
                'expected_quote_sha256': commercial_validation['expected_quote_sha256'],
                'commercial_findings': commercial_validation['findings'],
            }
            if commercial_validation else {}
        ), **({'value_request_sha256': value_fingerprint} if value_fingerprint else {}),
            **({'acknowledgement_version': ACKNOWLEDGEMENT_VERSION,
                'identity_copy_policy': 1} if acknowledgement_adopted else {})},
    )
    return application


@transaction.atomic
def save_signing_requirements(
    *, application_id, actor, requirement_evidence: Any,
    expected_revision: int, request_id: str,
) -> LoanOriginationApplication:
    """Save only signing-stage product requirements after application review."""
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().get(pk=application_id)
    if application.events.filter(action='signing_requirements_saved', request_id=request_id).exists():
        return application
    if application.status not in {
        LoanOriginationApplication.STATUS_READY_FOR_REVIEW,
        LoanOriginationApplication.STATUS_REVIEWED,
    }:
        raise OriginationError('Signing requirements can only be changed before signing dispatch.')
    if application.signing_packages.filter(status=OriginationSigningPackage.STATUS_PENDING).exists():
        raise OriginationError('Recall the prepared packet before changing signing requirements.')
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed. Refresh before saving signing requirements.')
    if not isinstance(requirement_evidence, dict):
        raise OriginationError('Signing requirements must be an object.')
    snapshot_requirements = {
        str(item.get('key') or ''): item
        for item in (application.product_terms_snapshot or {}).get('requirements', [])
        if isinstance(item, dict)
        and str(item.get('workflow') or '') in {'', 'loan_origination'}
    }
    unknown = set(requirement_evidence) - set(snapshot_requirements)
    if unknown:
        raise OriginationError('One or more signing requirements are not part of this application.')
    signing_keys = {
        key for key, item in snapshot_requirements.items()
        if str(item.get('enforcement_stage') or '') == 'signing'
        and str(item.get('type') or '') != 'document'
    }
    original = dict(application.product_requirement_evidence or {})
    merged = dict(original)
    for key in signing_keys:
        if key in requirement_evidence:
            merged[key] = requirement_evidence[key]
    application.product_requirement_evidence = merged
    missing = [
        item for item in _missing_application_requirements(application, stage='signing')
        if item.get('type') != 'document'
    ]
    if missing:
        raise OriginationError(
            'Complete signing requirements: ' + ', '.join(item['label'] for item in missing),
            errors={f"requirement:{item['key']}": 'Required before signing' for item in missing},
        )
    if merged == original:
        return application
    application.revision += 1
    application.save(update_fields=['product_requirement_evidence', 'revision', 'updated_at'])
    _record_event(
        application, 'signing_requirements_saved', actor=actor, request_id=request_id,
        after={'requirement_keys': sorted(signing_keys)},
    )
    return application


@transaction.atomic
def submit_for_review(*, application_id, actor, expected_revision: int, request_id: str) -> LoanOriginationApplication:
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().select_related('product_definition').get(pk=application_id)
    if request_id and application.events.filter(request_id=request_id).exists():
        return application
    if application.officer_id != actor.pk:
        raise OriginationError('Only the assigned officer may submit this application.')
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed on another device. Refresh before submitting.')
    if application.status not in {LoanOriginationApplication.STATUS_DRAFT, LoanOriginationApplication.STATUS_CORRECTION_REQUIRED}:
        raise OriginationError('This application cannot be submitted from its current state.')
    from origination.services.application_completion import without_signing
    complete_without_signing = without_signing(application)
    if not _payload_has_value(application.form_payload):
        raise OriginationError('Enter the Applicant details before submitting this application.')
    from origination.services.origination_value_contracts import application_input_schema, ValueContractError
    try:
        input_schema = application_input_schema(application)
    except ValueContractError as exc:
        raise OriginationError(str(exc), errors=exc.errors) from exc
    from origination.services.origination_value_contracts import enabled, entered_payload, form_projection_enabled
    result = validate_form_payload(input_schema, entered_payload(application.form_payload, schema=input_schema) if enabled(application.schema_snapshot) or form_projection_enabled(application) else application.form_payload, require_complete=True)
    if not result.valid:
        raise OriginationError(
            'Complete all required application fields before review.', errors=result.errors,
        )
    from origination.services.origination_commercial_terms import (
        commercial_contract_enabled, quote_snapshot as commercial_quote_snapshot,
        validate_commercial_terms,
    )
    commercial_validation = None
    if commercial_contract_enabled(application.schema_snapshot):
        commercial_validation = validate_commercial_terms(application)
        if commercial_validation['blocking_findings']:
            errors = {}
            for finding in commercial_validation['blocking_findings']:
                for key in finding.get('field_keys') or ['commercial_terms']:
                    errors.setdefault(key, finding['message'])
            raise OriginationError(
                'Correct the Commercial Terms readiness items before review.',
                errors=errors,
            )
    from origination.services.origination_value_contracts import form_projection_version
    if (application.schema_snapshot.get('identity_contract') == APPLICANT_IDENTITY_CONTRACT
            and form_projection_version(application) < 2):
        identity = applicant_identity_snapshot(
            application.form_payload, schema=application.schema_snapshot,
            signer_rules=application.signer_rules_snapshot,
        )
        identity_errors = {
            key: 'This Applicant identity value is required.'
            for key, value in identity.items() if not value
        }
        if identity_errors:
            raise OriginationError(
                'Complete the Applicant name, National ID, and telephone before review.',
                errors=identity_errors,
            )
    if application.primary_previewed_revision != application.revision and not application.events.filter(
        action__in=['document_previewed', 'document_packet_previewed'], revision=application.revision,
    ).exists():
        raise OriginationError('Preview the complete document packet for this saved revision before submitting.')
    if application.packet_documents.exists():
        from origination.services.origination_documents import serialize_packet
        packet = serialize_packet(application)
        if not packet['ready']:
            raise OriginationError(
                'Complete the selected documents and preview the latest full packet before submitting.',
            )
    missing = _missing_application_requirements(application, stage='review')
    if complete_without_signing:
        missing += _missing_application_requirements(application, stage='signing')
    if missing:
        raise OriginationError(
            'Complete required product evidence before review: ' + ', '.join(item['label'] for item in missing),
            errors={f"requirement:{item['key']}": 'Required before review' for item in missing},
        )
    if commercial_validation:
        application.product_quote_snapshot = commercial_quote_snapshot(commercial_validation)
    before_status = application.status
    application.status = (LoanOriginationApplication.STATUS_COMPLETED if complete_without_signing
                          else LoanOriginationApplication.STATUS_READY_FOR_REVIEW)
    application.revision += 1
    application.submitted_at = timezone.now()
    update_fields = ['status', 'revision', 'submitted_at', 'updated_at']
    if commercial_validation:
        update_fields.append('product_quote_snapshot')
    application.save(update_fields=update_fields)
    if complete_without_signing:
        application.packet_documents.filter(selected=True, completed_at__isnull=True).update(completed_at=application.submitted_at)
    application.correction_requests.filter(status='open').update(
        status='addressed', addressed_by=actor, addressed_at=timezone.now(),
    )
    _record_event(
        application, 'application_completed' if complete_without_signing else 'submitted_for_review', actor=actor, request_id=request_id,
        before={'status': before_status},
        metadata=(
            {
                'commercial_terms_sha256': commercial_validation['entered_terms_sha256'],
                'expected_quote_sha256': commercial_validation['expected_quote_sha256'],
                'commercial_exception': commercial_validation['exception'],
            }
            if commercial_validation else {}
        ),
    )
    return application


@transaction.atomic
def review_application(
    *, application_id, actor, expected_revision: int, request_id: str,
    decision: str, reason: str = '', correction_items: Any = None,
    package_id=None, expected_unsigned_hash: str = '', expected_review_scope_hash: str = '',
) -> LoanOriginationApplication:
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().select_related('product_definition').get(pk=application_id)
    if application.approval_roles_snapshot:
        raise OriginationError('This application is reviewed through its approval signatures, not a separate review.')
    if request_id and application.events.filter(request_id=request_id).exists():
        return application
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed on another device. Refresh before reviewing.')
    if application.status != LoanOriginationApplication.STATUS_READY_FOR_REVIEW:
        raise OriginationError('This application is not ready for review.')
    package = application.signing_packages.select_for_update().filter(
        status=OriginationSigningPackage.STATUS_PENDING,
    ).order_by('-created_at').first()
    if not package:
        raise OriginationError('Operations must prepare the frozen review packet before a decision can be recorded.')
    if not package_id or str(package.pk) != str(package_id):
        raise OriginationConflict('The review packet changed. Refresh before reviewing it.')
    if (
        not expected_unsigned_hash
        or not expected_review_scope_hash
        or expected_unsigned_hash != package.unsigned_document_hash
        or expected_review_scope_hash != package.review_scope_sha256
    ):
        raise OriginationConflict('The review packet hash changed. Refresh before reviewing it.')
    if not application.events.filter(
        action='review_packet_previewed', actor=actor,
        after_values__package_id=str(package.pk),
        after_values__review_scope_sha256=package.review_scope_sha256,
    ).exists():
        raise OriginationError('Open the frozen review packet before recording a decision.')
    if application.recheck_assigned_to_id and application.recheck_assigned_to_id != actor.pk:
        raise OriginationError(
            'This corrected application is assigned to its original checker. Take it over explicitly before reviewing.',
        )
    normalized = str(decision or '').strip().casefold()
    if normalized not in {'approve', 'request_correction', 'decline'}:
        raise OriginationError('Choose approve, request_correction, or decline.')
    if application.officer_id == actor.pk and not getattr(actor, 'is_superuser', False):
        raise OriginationError('The submitting officer cannot review their own application.')
    reason = str(reason or '').strip()
    if normalized == 'decline' and not reason:
        raise OriginationError('A reason is required to decline this application.')
    normalized_items: list[dict[str, str]] = []
    if normalized == 'request_correction':
        if not isinstance(correction_items, list) or not correction_items:
            raise OriginationError('Select at least one field or requirement to correct.')
        from origination.services.origination_value_contracts import application_input_schema
        field_labels = {
            str(item.get('key') or ''): str(item.get('label') or item.get('key') or '')
            for item in _schema_fields(application_input_schema(application))
        }
        requirement_labels = {
            str(item.get('key') or ''): str(item.get('label') or item.get('key') or '')
            for item in (application.product_terms_snapshot or {}).get('requirements', [])
            if isinstance(item, dict)
            and (not item.get('workflow') or item.get('workflow') == 'loan_origination')
        }
        document_field_labels = {}
        from origination.services.origination_value_contracts import application_document_schema
        for document in application.packet_documents.filter(selected=True).exclude(document_role='primary'):
            for item in application_document_schema(application, document).get('fields', []):
                if not isinstance(item, dict) or not item.get('key'):
                    continue
                field_key = str(item['key'])
                base_key = f'{document.document_key}.{field_key}'
                label = f'{document.name}: {item.get("label") or field_key}'
                document_field_labels[base_key] = label
        seen = set()
        for raw in correction_items:
            if not isinstance(raw, dict):
                raise OriginationError('Every correction target must be an object.')
            target_type = str(raw.get('target_type') or '').strip()
            target_key = str(raw.get('target_key') or '').strip()
            labels = (
                field_labels if target_type == 'field' else
                requirement_labels if target_type == 'requirement' else
                document_field_labels if target_type == 'document_field' else {}
            )
            if not target_key or target_key not in labels:
                raise OriginationError('One or more correction targets are not part of this application.')
            identity = (target_type, target_key)
            if identity in seen:
                raise OriginationError('Correction targets cannot be duplicated.')
            seen.add(identity)
            instruction = str(raw.get('instruction') or '').strip()[:1000]
            if not instruction:
                raise OriginationError('Give an inline instruction for every flagged correction item.')
            normalized_items.append({
                'target_type': target_type,
                'target_key': target_key[:240],
                'target_label': labels[target_key][:160],
                'instruction': instruction,
            })
        reason = reason or f'Correct {len(normalized_items)} flagged item(s).'
    status_by_decision = {
        'approve': LoanOriginationApplication.STATUS_REVIEWED,
        'request_correction': LoanOriginationApplication.STATUS_CORRECTION_REQUIRED,
        'decline': LoanOriginationApplication.STATUS_DECLINED,
    }
    before = {'status': application.status, 'revision': application.revision}
    if normalized == 'request_correction':
        from origination.models import OriginationCorrectionItem, OriginationCorrectionRequest
        correction = OriginationCorrectionRequest.objects.create(
            application=application,
            application_revision=application.revision,
            reviewer=actor,
            summary=reason[:2000],
        )
        OriginationCorrectionItem.objects.bulk_create([
            OriginationCorrectionItem(correction_request=correction, **item)
            for item in normalized_items
        ])
        application.recheck_assigned_to = actor
        package.status = package.STATUS_CANCELLED
        package.save(update_fields=['status', 'updated_at'])
    elif normalized == 'approve':
        package.reviewed_by = actor
        package.reviewed_at = timezone.now()
        package.approved_unsigned_document_hash = package.unsigned_document_hash
        package.approved_review_scope_sha256 = package.review_scope_sha256
        package.save(update_fields=[
            'reviewed_by', 'reviewed_at', 'approved_unsigned_document_hash',
            'approved_review_scope_sha256', 'updated_at',
        ])
        application.recheck_assigned_to = None
    elif normalized == 'decline':
        package.status = package.STATUS_DECLINED
        package.save(update_fields=['status', 'updated_at'])
        application.recheck_assigned_to = None
    application.status = status_by_decision[normalized]
    application.revision += 1
    application.reviewed_by = actor
    application.reviewed_at = timezone.now()
    application.save(update_fields=[
        'status', 'revision', 'reviewed_by', 'reviewed_at',
        'recheck_assigned_to', 'updated_at',
    ])
    _record_event(
        application, f'review_{normalized}', actor=actor, request_id=request_id,
        before=before, after={
            'reason': reason, 'package_id': str(package.pk),
            'unsigned_document_hash': package.unsigned_document_hash,
            'review_scope_sha256': package.review_scope_sha256,
        },
    )
    return application


@transaction.atomic
def take_over_correction_review(
    *, application_id, actor, expected_revision: int, request_id: str, reason: str,
) -> LoanOriginationApplication:
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().get(pk=application_id)
    if application.events.filter(request_id=request_id).exists():
        return application
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed. Refresh before taking over its review.')
    if application.status not in {
        LoanOriginationApplication.STATUS_READY_FOR_REVIEW,
        LoanOriginationApplication.STATUS_SIGNED_PENDING_APPROVAL,
    } or not application.recheck_assigned_to_id:
        raise OriginationError('This application is not waiting for an assigned correction re-check.')
    if application.officer_id == actor.pk and not getattr(actor, 'is_superuser', False):
        raise OriginationError('The submitting officer cannot take over their own application review.')
    reason = str(reason or '').strip()
    if not reason:
        raise OriginationError('Give a reason for taking over this correction review.')
    previous_id = application.recheck_assigned_to_id
    if previous_id == actor.pk:
        return application
    application.recheck_assigned_to = actor
    application.revision += 1
    application.save(update_fields=['recheck_assigned_to', 'revision', 'updated_at'])
    _record_event(
        application, 'correction_review_taken_over', actor=actor, request_id=request_id,
        before={'reviewer_id': previous_id},
        after={
            'reviewer_id': actor.pk, 'reason': reason[:1000],
            'review_stage': (
                'post_sign_final_review'
                if application.status == LoanOriginationApplication.STATUS_SIGNED_PENDING_APPROVAL
                else 'pre_sign_review'
            ),
        },
    )
    return application


def _package_review_scope_payload(package: OriginationSigningPackage) -> dict[str, Any]:
    return {
        'unsigned_document_hash': package.unsigned_document_hash,
        'context_snapshot': package.context_snapshot,
        'participants_snapshot': package.participants_snapshot,
        'requirement_evidence_snapshot': package.requirement_evidence_snapshot,
        'document_manifest_snapshot': package.document_manifest_snapshot,
        'template_configuration_snapshot': package.template_configuration_snapshot,
        'conditional_approval': package.conditional_approval,
        'consent_policy_snapshot': package.consent_policy_snapshot,
    }


def _package_review_scope_hash(package: OriginationSigningPackage) -> str:
    encoded = json.dumps(
        _package_review_scope_payload(package), sort_keys=True,
        separators=(',', ':'), ensure_ascii=False, default=str,
    ).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


@transaction.atomic
def prepare_review_package(
    *, application_id, actor, expected_revision: int, request_id: str,
    conditional_approval: bool = False,
) -> tuple[OriginationSigningPackage, bool]:
    """Freeze the complete packet scope for the final pre-signing review."""
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().select_related(
        'product_definition', 'officer',
    ).get(pk=application_id)
    replay = application.events.filter(action='review_packet_prepared', request_id=request_id).first()
    if replay:
        package_id = (replay.after_values or {}).get('package_id')
        package = application.signing_packages.filter(pk=package_id).first()
        if package:
            return package, True
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed. Refresh before preparing its review packet.')
    if application.status != LoanOriginationApplication.STATUS_READY_FOR_REVIEW:
        raise OriginationError('Only a submitted application can be prepared for final review.')
    if (application.approval_roles_snapshot or application.signing_policy_snapshot == 'all_required') and (not conditional_approval or actor.pk != application.officer_id):
        raise OriginationError('The assigned officer must submit this packet directly for signing.')
    existing = application.signing_packages.filter(
        application_revision=application.revision,
        status=OriginationSigningPackage.STATUS_PENDING,
    ).first()
    if existing and existing.conditional_approval == bool(conditional_approval):
        return existing, True
    if existing:
        if existing.actions.exists():
            raise OriginationError('A signed packet cannot be converted to the conditional-approval flow.')
        existing.status = OriginationSigningPackage.STATUS_CANCELLED
        existing.save(update_fields=['status', 'updated_at'])
    missing = _missing_application_requirements(application, stage='signing')
    if missing:
        raise OriginationError(
            'Complete required product evidence before packet preparation: '
            + ', '.join(item['label'] for item in missing),
            errors={f"requirement:{item['key']}": 'Required before packet preparation' for item in missing},
        )
    package_id = uuid.uuid4()
    from origination.services.origination_evidence import evidence_manifest
    from origination.services.origination_documents import packet_signers, render_packet, validate_signing_placements
    from origination.services.origination_signing_plans import enabled as plan_enabled, freeze_plan
    participants = freeze_plan(application) if plan_enabled(application) else packet_signers(application)
    validate_signing_placements(application, participants)
    packet_pdf, document_manifest = (
        render_packet(application) if application.packet_documents.exists() else (b'', [])
    )
    if not packet_pdf:
        raise OriginationError('The final review packet could not be rendered.')
    consent_policy = None
    consent_snapshot = {}
    consent_delivery = ''
    from origination.services.origination_consent import short_acknowledgement, acknowledgement_snapshot
    if short_acknowledgement(application):
        consent_snapshot = acknowledgement_snapshot(application)
        consent_delivery = 'signer_screen'
    elif conditional_approval:
        from origination.services.origination_consent import (
            OriginationConsentError, active_consent_policy, apply_consent_notice,
            policy_snapshot,
        )
        try:
            consent_policy = active_consent_policy(approval_roles=application.approval_roles_snapshot,
                signing_policy=application.signing_policy_snapshot)
            if consent_policy.approval_roles != application.approval_roles_snapshot:
                raise OriginationError('The approved consent wording does not cover this application approval sequence.')
            packet_pdf, document_manifest, consent_delivery = apply_consent_notice(
                application=application, packet_pdf=packet_pdf,
                document_manifest=document_manifest, policy=consent_policy,
            )
        except OriginationConsentError as exc:
            raise OriginationError(str(exc)) from exc
        consent_snapshot = {**policy_snapshot(consent_policy), 'delivery': consent_delivery}
    packet_hash = hashlib.sha256(packet_pdf).hexdigest()
    from origination.services.origination_signing import test_signing_enabled
    from origination.services.origination_esign import esign_enabled
    frozen_context = preview_context(application)
    if frozen_context.get('_value_contract_version') == 2:
        from origination.services.origination_documents import document_context
        frozen_context['_document_contexts'] = {
            str(document.pk): {key: value for key, value in document_context(application, document).items()
                               if key not in {'_document_contexts', '_document_values'}}
            for document in application.packet_documents.filter(selected=True)
        }
    frozen_context['_review_contract'] = {
        'schema_snapshot': application.schema_snapshot,
        'product_terms_snapshot': application.product_terms_snapshot,
        'product_quote_snapshot': application.product_quote_snapshot,
        'product_requirement_evidence': application.product_requirement_evidence,
        'product_custom_values': application.product_custom_values,
        'product_selected_fee_keys': application.product_selected_fee_keys,
    }
    if plan_enabled(application):
        frozen_context['_signing_plan'] = {**application.signing_plan, 'policy': 'all_required'}
    primary_document = application.packet_documents.filter(
        document_role='primary', selected=True,
    ).first()
    primary_snapshot = primary_document.template_snapshot if primary_document else {}
    package = OriginationSigningPackage(
        id=package_id,
        application=application,
        application_revision=application.revision,
        external_reference=f'ESIGN-{str(package_id)[:12].upper()}',
        document_type=str(primary_snapshot.get('document_type') or application.product_definition.document_type),
        template_version=int(primary_snapshot.get('version') or application.product_definition.document_template_version),
        template_sha256=str(primary_snapshot.get('sha256') or application.product_definition.document_template_sha256),
        template_configuration_snapshot=(
            primary_snapshot.get('configuration') or application.template_configuration_snapshot
        ),
        context_snapshot=frozen_context,
        participants_snapshot=participants,
        requirement_evidence_snapshot=evidence_manifest(application),
        document_manifest_snapshot=document_manifest,
        combined_document_hash=packet_hash,
        frozen_unsigned_document=packet_pdf,
        unsigned_document_hash=packet_hash,
        conditional_approval=bool(conditional_approval),
        consent_policy=consent_policy,
        consent_policy_snapshot=consent_snapshot,
        prepared_by=actor,
        prepared_at=timezone.now(),
        test_mode=bool(test_signing_enabled() and not esign_enabled()),
    )
    package.review_scope_sha256 = _package_review_scope_hash(package)
    package.save()
    _record_event(
        application, 'review_packet_prepared', actor=actor, request_id=request_id,
        after={
            'package_id': str(package.pk),
            'unsigned_document_hash': package.unsigned_document_hash,
            'review_scope_sha256': package.review_scope_sha256,
            'conditional_approval': package.conditional_approval,
            'consent_policy_version': consent_snapshot.get('version', ''),
            'consent_delivery': consent_delivery,
        },
    )
    return package, False


def render_review_package(package: OriginationSigningPackage) -> bytes:
    """Return the exact unsigned bytes awaiting checker review."""
    content = frozen_unsigned_package_content(package)
    if _package_review_scope_hash(package) != package.review_scope_sha256:
        raise OriginationConflict('The frozen review scope failed its integrity check.')
    return content


@transaction.atomic
def confirm_and_start_conditional_signing(
    *, application_id, actor, expected_revision: int, request_id: str,
) -> tuple[OriginationSigningPackage, bool]:
    """Officer-confirm, freeze and open a governed conditional packet for signing."""
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().get(pk=application_id)
    from origination.services.application_completion import without_signing
    if without_signing(application):
        raise OriginationError('No signatures are required. Complete this application instead.')
    replay = application.events.filter(
        action='conditional_signing_started', request_id=request_id,
    ).first()
    if replay:
        package = application.signing_packages.filter(
            pk=(replay.after_values or {}).get('package_id'),
        ).first()
        if package:
            return package, True
    if application.officer_id != actor.pk and not getattr(actor, 'is_superuser', False):
        raise OriginationError('Only the assigned officer may confirm and start this application.')
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed. Refresh before confirming it.')

    # Pre-approved, unsigned legacy packets retain their original consent model.
    if application.status == LoanOriginationApplication.STATUS_REVIEWED:
        package, replayed = start_signing_package(
            application_id=application.pk, actor=actor,
            expected_revision=application.revision,
            request_id=_slot_request_id(request_id, 'legacy-start'),
        )
        return package, replayed

    if application.status in {
        LoanOriginationApplication.STATUS_DRAFT,
        LoanOriginationApplication.STATUS_CORRECTION_REQUIRED,
    }:
        application = submit_for_review(
            application_id=application.pk, actor=actor,
            expected_revision=application.revision,
            request_id=_slot_request_id(request_id, 'validate'),
        )
    if application.status != LoanOriginationApplication.STATUS_READY_FOR_REVIEW:
        raise OriginationError('This application cannot enter signing from its current state.')
    package, _ = prepare_review_package(
        application_id=application.pk, actor=actor,
        expected_revision=application.revision,
        request_id=_slot_request_id(request_id, 'freeze'),
        conditional_approval=True,
    )
    frozen_unsigned_package_content(package)
    if application.approval_roles_snapshot:
        from origination.services.origination_approval import validate_approval_roles
        validate_approval_roles(application.approval_roles_snapshot, package.participants_snapshot)
    application.status = LoanOriginationApplication.STATUS_SIGNING_PENDING
    application.revision += 1
    application.save(update_fields=['status', 'revision', 'updated_at'])
    package.application = application
    _record_event(
        application, 'conditional_signing_started', actor=actor, request_id=request_id,
        after={
            'package_id': str(package.pk),
            'unsigned_document_hash': package.unsigned_document_hash,
            'review_scope_sha256': package.review_scope_sha256,
            'consent_policy_version': package.consent_policy_snapshot.get('version', ''),
        },
    )
    if application.signing_policy_snapshot == 'all_required':
        from origination.services.origination_dispatch import update_signing_notices
        update_signing_notices(package)
    return package, False


def frozen_unsigned_package_content(package: OriginationSigningPackage) -> bytes:
    """Return locally frozen unsigned bytes after verifying their immutable hash."""
    content = bytes(package.frozen_unsigned_document or b'')
    if not content:
        raise OriginationConflict(
            'This legacy review packet has no frozen PDF. Run the verified packet recovery before continuing.'
        )
    digest = hashlib.sha256(content).hexdigest()
    if digest != package.unsigned_document_hash or (
        package.combined_document_hash and digest != package.combined_document_hash
    ):
        raise OriginationConflict('The frozen unsigned packet failed its integrity check.')
    return content


@transaction.atomic
def recover_legacy_frozen_package(
    *, package_id, actor=None, request_id: str, apply: bool = False,
) -> dict[str, Any]:
    """Reconstruct legacy bytes only when every original frozen hash still matches."""
    request_id = _require_request_id(request_id)
    package = OriginationSigningPackage.objects.select_for_update().select_related(
        'application', 'application__product_definition', 'application__officer',
    ).get(pk=package_id)
    existing = bytes(package.frozen_unsigned_document or b'')
    if existing:
        digest = hashlib.sha256(existing).hexdigest()
        valid = digest == package.unsigned_document_hash and (
            not package.combined_document_hash or digest == package.combined_document_hash
        )
        return {
            'package_id': str(package.pk), 'status': 'already_frozen',
            'recoverable': valid, 'applied': False, 'sha256': digest,
        }

    from origination.services.origination_documents import render_packet
    content, manifest = render_packet(
        package.application, context_snapshot=package.context_snapshot or {},
    )
    digest = hashlib.sha256(content).hexdigest()
    hash_matches = digest == package.unsigned_document_hash and (
        not package.combined_document_hash or digest == package.combined_document_hash
    )
    manifest_matches = manifest == (package.document_manifest_snapshot or [])
    recoverable = hash_matches and manifest_matches
    report = {
        'package_id': str(package.pk), 'status': 'recoverable' if recoverable else 'mismatch',
        'recoverable': recoverable, 'applied': False, 'sha256': digest,
        'hash_matches': hash_matches, 'manifest_matches': manifest_matches,
    }
    if not apply or not recoverable:
        return report

    package.frozen_unsigned_document = content
    package.save(update_fields=['frozen_unsigned_document', 'updated_at'])
    _record_event(
        package.application, 'frozen_packet_recovered', actor=actor, request_id=request_id,
        after={
            'package_id': str(package.pk), 'unsigned_document_hash': package.unsigned_document_hash,
            'recovery': 'verified_legacy_reconstruction',
        },
    )
    report['status'] = 'recovered'
    report['applied'] = True
    return report


@transaction.atomic
def reset_unrecoverable_package_for_review(
    *, package_id, actor=None, request_id: str,
) -> LoanOriginationApplication:
    """Cancel an unusable legacy package and require a new checker review."""
    request_id = _require_request_id(request_id)
    package = OriginationSigningPackage.objects.select_for_update().select_related(
        'application',
    ).get(pk=package_id)
    application = LoanOriginationApplication.objects.select_for_update().get(pk=package.application_id)
    if package.frozen_unsigned_document:
        raise OriginationError('This package already has frozen PDF bytes and cannot use legacy reset.')
    if package.status != OriginationSigningPackage.STATUS_PENDING:
        raise OriginationError('Only a pending legacy package can be reset for review.')
    if package.actions.exists() or package.signer_sessions.exists():
        raise OriginationError('A package with signing activity cannot be reset automatically.')
    if application.status not in {
        LoanOriginationApplication.STATUS_REVIEWED,
        LoanOriginationApplication.STATUS_SIGNING_PENDING,
    }:
        raise OriginationError('This application is not in an approved pre-signing state.')

    # Recheck under the same row locks so a recoverable package cannot be reset
    # because of stale command output or a concurrent repair.
    recoverable = False
    try:
        from origination.services.origination_documents import render_packet
        reconstructed, manifest = render_packet(
            application, context_snapshot=package.context_snapshot or {},
        )
        digest = hashlib.sha256(reconstructed).hexdigest()
        recoverable = (
            digest == package.unsigned_document_hash
            and (not package.combined_document_hash or digest == package.combined_document_hash)
            and manifest == (package.document_manifest_snapshot or [])
        )
    except Exception:
        # An explicitly requested reset is the safe fallback when immutable
        # source assets can no longer reconstruct the originally approved PDF.
        recoverable = False
    if recoverable:
        raise OriginationError(
            'This package is exactly recoverable. Recover its frozen bytes instead of resetting approval.'
        )

    before = {'status': application.status, 'revision': application.revision}
    package.status = OriginationSigningPackage.STATUS_CANCELLED
    package.save(update_fields=['status', 'updated_at'])
    application.status = LoanOriginationApplication.STATUS_READY_FOR_REVIEW
    application.revision += 1
    application.reviewed_by = None
    application.reviewed_at = None
    application.save(update_fields=[
        'status', 'revision', 'reviewed_by', 'reviewed_at', 'updated_at',
    ])
    _record_event(
        application, 'legacy_packet_reset_for_review', actor=actor, request_id=request_id,
        before=before, after={
            'status': application.status, 'revision': application.revision,
            'cancelled_package_id': str(package.pk),
        },
    )
    return application


@transaction.atomic
def start_signing_package(
    *, application_id, actor, expected_revision: int, request_id: str,
) -> tuple[OriginationSigningPackage, bool]:
    """Unlock dispatch for an already frozen and checker-approved package."""
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().get(pk=application_id)
    if application.approval_roles_snapshot:
        raise OriginationError('The officer submits this application directly for signing.')
    replay = application.events.filter(action='signing_started', request_id=request_id).first()
    if replay:
        package = application.signing_packages.filter(
            pk=(replay.after_values or {}).get('package_id'),
        ).first()
        if package:
            return package, True
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed. Refresh before starting signing.')
    if application.status != LoanOriginationApplication.STATUS_REVIEWED:
        raise OriginationError('Only a final-reviewed application can start signing.')
    package = application.signing_packages.select_for_update().filter(
        status=OriginationSigningPackage.STATUS_PENDING,
        reviewed_at__isnull=False,
    ).order_by('-created_at').first()
    if not package:
        raise OriginationError('Prepare and approve the frozen review packet before starting signing.')
    if (
        package.approved_unsigned_document_hash != package.unsigned_document_hash
        or package.approved_review_scope_sha256 != package.review_scope_sha256
        or _package_review_scope_hash(package) != package.review_scope_sha256
    ):
        raise OriginationConflict('The approved packet hash no longer matches. Prepare it for final review again.')
    frozen_unsigned_package_content(package)
    from origination.services.origination_fields import project_reporting_values
    project_reporting_values(application)
    application.status = LoanOriginationApplication.STATUS_SIGNING_PENDING
    application.revision += 1
    application.save(update_fields=['status', 'revision', 'updated_at'])
    _record_event(
        application, 'signing_started', actor=actor, request_id=request_id,
        after={
            'package_id': str(package.pk),
            'unsigned_document_hash': package.unsigned_document_hash,
            'review_scope_sha256': package.review_scope_sha256,
        },
    )
    return package, False


def prepare_signing_package(
    *, application_id, actor, expected_revision: int, request_id: str,
) -> tuple[OriginationSigningPackage, bool]:
    """Compatibility entry point: start an already approved frozen package."""
    return start_signing_package(
        application_id=application_id, actor=actor,
        expected_revision=expected_revision, request_id=request_id,
    )


@transaction.atomic
def recall_application(
    *, application_id, actor, expected_revision: int, request_id: str,
    confirmed_package_id: str = '', confirmed_package_hash: str = '',
) -> LoanOriginationApplication:
    """Return an officer-owned pre-dispatch application to Draft safely."""
    request_id = _require_request_id(request_id)
    application = LoanOriginationApplication.objects.select_for_update().get(pk=application_id)
    if application.events.filter(action='application_recalled', request_id=request_id).exists():
        return application
    if application.officer_id != actor.pk:
        raise OriginationError('Only the assigned officer may recall this application.')
    if int(expected_revision) != application.revision:
        raise OriginationConflict('This application changed. Refresh before editing it.')
    if application.approval_roles_snapshot:
        if application.signing_packages.filter(actions__mode='verified', actions__invalidation__isnull=True,
                actions__action_type='signature',
                actions__signer_role__in=application.approval_roles_snapshot).exists():
            raise OriginationError('An approver has signed. This application can no longer be recalled for editing.')
    if application.status == LoanOriginationApplication.STATUS_CORRECTION_REQUIRED:
        raise OriginationError('Use the checker-flagged correction fields; broad editing is disabled.')
    if application.status not in {
        LoanOriginationApplication.STATUS_READY_FOR_REVIEW,
        LoanOriginationApplication.STATUS_REVIEWED,
    } | ({application.STATUS_SIGNING_PENDING, application.STATUS_PARTIALLY_SIGNED}
         if application.approval_roles_snapshot or application.signing_policy_snapshot == 'all_required' else set()):
        raise OriginationError('This application can no longer be recalled for editing.')
    package = application.signing_packages.select_for_update().filter(
        status__in=[OriginationSigningPackage.STATUS_PENDING, OriginationSigningPackage.STATUS_IN_PROGRESS],
    ).order_by('-created_at').first()
    if package and (
        str(confirmed_package_id or '') != str(package.pk)
        or str(confirmed_package_hash or '') != package.unsigned_document_hash
    ):
        raise OriginationRecallConfirmationRequired(
            ('Editing cancels this packet and its signatures. Everyone must sign again after you resubmit.'
             if application.approval_roles_snapshot or application.signing_policy_snapshot == 'all_required' else 'Editing will cancel the prepared packet and require a full final review.'),
            package=package,
        )
    previous_reviewer = (
        package.reviewed_by if package and package.reviewed_by_id
        else application.reviewed_by or application.recheck_assigned_to
    )
    before = {
        'status': application.status,
        'revision': application.revision,
        'package_id': str(package.pk) if package else '',
    }
    if package:
        if application.approval_roles_snapshot or application.signing_policy_snapshot == 'all_required':
            from origination.services.origination_dispatch import queue_withdrawal_notices
            queue_withdrawal_notices(package, actor)
            from origination.models import OriginationSigningActionInvalidation
            for action in package.actions.filter(invalidation__isnull=True):
                OriginationSigningActionInvalidation.objects.create(
                    action=action, invalidated_by=actor, reason='Officer withdrew the packet for editing; re-signing required.',
                    request_id=f'recall:{package.pk}:{action.pk}',
                )
        package.status = package.STATUS_CANCELLED
        package.signer_sessions.filter(is_active=True).update(
            is_active=False, status='cancelled', invalidated_at=timezone.now(), updated_at=timezone.now(),
        )
        package.save(update_fields=['status', 'updated_at'])
    if previous_reviewer:
        application.recheck_assigned_to = previous_reviewer
    application.status = LoanOriginationApplication.STATUS_DRAFT
    application.reviewed_by = None
    application.reviewed_at = None
    application.primary_previewed_revision = None
    application.revision += 1
    application.save(update_fields=[
        'status', 'reviewed_by', 'reviewed_at', 'recheck_assigned_to',
        'primary_previewed_revision', 'revision', 'updated_at',
    ])
    application.packet_documents.filter(selected=True).update(
        previewed_application_revision=None, updated_at=timezone.now(),
    )
    if application.signing_policy_snapshot == 'all_required':
        from origination.services.origination_signing_plans import successor_plan
        successor_plan(application, actor)
    _record_event(
        application, 'application_recalled', actor=actor, request_id=request_id,
        before=before, after={
            'status': application.status,
            'cancelled_package_id': str(package.pk) if package else '',
            'approval_invalidated': bool(previous_reviewer and package and package.reviewed_at),
        },
    )
    if previous_reviewer and package and package.reviewed_at:
        OriginationReviewerNotice.objects.create(
            application=application, package=package, recipient=previous_reviewer,
            created_by=actor,
            notice_type=OriginationReviewerNotice.TYPE_APPROVAL_INVALIDATED,
            message='Previously approved; recalled by the officer for editing.',
            request_id=request_id,
        )
    return application


def _masked_form_payload(application: LoanOriginationApplication) -> dict[str, Any]:
    fields = {
        str(item.get('key') or ''): item
        for item in _schema_fields(application.schema_snapshot)
    }
    masked = {}
    for key, value in (application.form_payload or {}).items():
        policy = str(fields.get(key, {}).get('masking_policy') or 'full')
        if value in (None, '') or policy == 'none':
            masked[key] = value
        elif policy == 'partial':
            text = str(value)
            masked[key] = f'••••{text[-4:]}' if len(text) > 4 else '••••'
        else:
            masked[key] = '••••'
    return masked


def _serialize_correction(application: LoanOriginationApplication) -> dict[str, Any] | None:
    correction = application.correction_requests.filter(status='open').prefetch_related('items').first()
    if not correction:
        return None
    return {
        'id': str(correction.pk),
        'summary': correction.summary,
        'created_at': correction.created_at.isoformat(),
        'items': [
            {
                'target_type': item.target_type,
                'target_key': item.target_key,
                'target_label': item.target_label,
                'instruction': item.instruction,
            }
            for item in correction.items.all()
        ],
    }


def _mask_queue_identifier(value: Any, *, visible_end: int = 4) -> str:
    text = str(value or '').strip()
    if not text:
        return ''
    if len(text) <= visible_end:
        return '•' * len(text)
    return f'{"•" * (len(text) - visible_end)}{text[-visible_end:]}'


@include_record_reference('application')
def serialize_application(
    application: LoanOriginationApplication, *, include_payload: bool = True,
    presentation: str = 'full', actor=None,
) -> dict[str, Any]:
    latest_package = application.signing_packages.order_by('-created_at').first()
    active_review_package = (
        latest_package
        if latest_package and latest_package.status == OriginationSigningPackage.STATUS_PENDING
        else None
    )
    review_packet_ready = bool(active_review_package and active_review_package.review_scope_sha256)
    status_text = {
        LoanOriginationApplication.STATUS_DRAFT: 'Draft — continue application capture',
        LoanOriginationApplication.STATUS_CORRECTION_REQUIRED: (
            f'Returned by {application.recheck_assigned_to.get_full_name() or application.recheck_assigned_to.get_username()} for correction'
            if application.recheck_assigned_to_id else 'Returned for targeted correction'
        ),
        LoanOriginationApplication.STATUS_REVIEWED: 'Approved — awaiting signing dispatch',
        LoanOriginationApplication.STATUS_SIGNING_PENDING: 'Signing invitations can be dispatched',
        LoanOriginationApplication.STATUS_PARTIALLY_SIGNED: 'Some required signing actions remain',
        LoanOriginationApplication.STATUS_FULLY_SIGNED: 'Signatures complete',
        LoanOriginationApplication.STATUS_SIGNED_PENDING_APPROVAL: 'Signed — pending independent JBL approval',
        LoanOriginationApplication.STATUS_APPROVED: 'Approved and locked',
        LoanOriginationApplication.STATUS_COMPLETED: 'Completed without e-signing',
    }.get(application.status, application.get_status_display())
    if application.status == LoanOriginationApplication.STATUS_READY_FOR_REVIEW:
        status_text = (
            f'Awaiting final review by {application.recheck_assigned_to.get_full_name() or application.recheck_assigned_to.get_username()}'
            if review_packet_ready and application.recheck_assigned_to_id
            else 'Awaiting final checker review'
            if review_packet_ready else 'Documents awaiting preparation'
        )
    payload = {
        'id': str(application.pk), 'reference_number': application.reference_number,
        'display_reference': application.display_reference or application.reference_number,
        'product_key': application.product_definition.product_key,
        'product_name': application.product_definition.name,
        'product_version': application.product_definition.version,
        'global_product_id': application.product_version.product_id if application.product_version_id else None,
        'global_product_version_id': str(application.product_version_id or ''),
        'branch': application.branch, 'status': application.status,
        'revision': application.revision, 'updated_at': application.updated_at.isoformat(),
        'supersedes_application_id': str(application.supersedes_application_id or ''),
        'officer_id': application.officer_id,
        'officer_name': display_name(application.officer.get_full_name() or application.officer.get_username()),
        'recheck_assigned_to_id': application.recheck_assigned_to_id,
        'recheck_assigned_to_name': display_name(
            application.recheck_assigned_to.get_full_name()
            or application.recheck_assigned_to.get_username()
            if application.recheck_assigned_to_id else ''
        ),
        'status_text': status_text,
        'workflow_owner': (
            'officer' if application.status in {
                application.STATUS_DRAFT, application.STATUS_CORRECTION_REQUIRED,
            } else 'checker' if application.status in {
                application.STATUS_SIGNED_PENDING_APPROVAL,
            } or application.status == application.STATUS_READY_FOR_REVIEW and review_packet_ready
            else 'operations'
        ),
        'can_recall': application.status in {
            application.STATUS_READY_FOR_REVIEW, application.STATUS_REVIEWED,
        },
        'recall_requires_confirmation': bool(active_review_package),
        'review_packet_ready': review_packet_ready,
    }
    from origination.services.origination_consent import short_acknowledgement
    from origination.services.application_completion import without_signing
    payload['completion_without_signing'] = without_signing(application)
    from origination.services.origination_document_refresh import refresh_block_reason
    payload['auto_update_documents'] = bool(include_payload and actor and actor.pk == application.officer_id
        and not refresh_block_reason(application))
    payload['document_update_notice'] = getattr(application, '_document_update_notice', None)
    payload['short_acknowledgement'] = short_acknowledgement(application)
    from origination.services.origination_signing_plans import workspace
    signing_workspace = workspace(application, latest_package if application.status != 'draft' else None, actor) if presentation == 'full' else None
    if signing_workspace:
        payload['signing_workspace'] = signing_workspace
        payload['status_text'] = signing_workspace['status_label']
        payload['workflow_owner'] = 'officer' if application.status == 'draft' else 'signers'
        payload['can_recall'] = application.status in {'signing_pending', 'partially_signed'}
        payload['recall_requires_confirmation'] = bool(latest_package)
        if include_payload:
            labels = {'created': 'Application created', 'draft_saved': 'Details saved',
                'signing_plan_configured': 'Signers configured', 'conditional_signing_started': 'Submitted for signing',
                'staff_signer_verified': 'Staff signature completed', 'signer_session_created': 'Signing link created',
                'signer_otp_verified': 'Signer verified', 'signatures_completed': 'Application approved',
                'application_recalled': 'Withdrawn for changes',
                'review_packet_prepared': 'Documents prepared',
                'application_copy_prepared': 'Application copy requested',
                'signed_packet_accessed': 'Signed application opened',
                'signed_packet_archived': 'Signed documents saved',
                'fields_saved': 'Details saved'}
            activity_events = application.events.exclude(action='signing_plan_confirmed')
            from origination.services.phone_identity import allowed as phone_check_allowed
            if not phone_check_allowed(application, actor):
                activity_events = activity_events.exclude(action__startswith='phone_id_check_')
            payload['activity'] = [{'label': labels.get(event.action, event.action.replace('_', ' ').capitalize()),
                'actor': event.actor.get_full_name() or event.actor.get_username() if event.actor_id else 'Signer',
                'at': event.occurred_at.isoformat()} for event in activity_events.select_related('actor').order_by('-occurred_at')[:20]]
    if application.approval_roles_snapshot and not payload['completion_without_signing']:
        from origination.services.origination_approval import signing_progress
        progress = signing_progress(latest_package) if latest_package else {}
        payload['approval_sequence'] = progress
        payload['approval_roles'] = application.approval_roles_snapshot
        payload['status_text'] = ('Approved' if application.status == application.STATUS_APPROVED
                                  else 'Draft' if application.status == application.STATUS_DRAFT
                                  else progress.get('status_label', 'Awaiting signatures'))
        payload['workflow_owner'] = 'approver' if progress.get('approval_ready') else 'officer'
        payload['can_recall'] = application.status in {
            application.STATUS_SIGNING_PENDING, application.STATUS_PARTIALLY_SIGNED,
            application.STATUS_READY_FOR_REVIEW,
        } and not (latest_package and latest_package.actions.filter(mode='verified', action_type='signature',
            invalidation__isnull=True, signer_role__in=application.approval_roles_snapshot).exists())
        payload['recall_requires_confirmation'] = bool(latest_package and latest_package.status in {'pending', 'in_progress'})
    identity = application.identity_snapshot or applicant_identity_snapshot(
        application.form_payload, schema=application.schema_snapshot,
        signer_rules=application.signer_rules_snapshot,
    )
    payload['applicant_summary'] = {
        'name': display_name(identity.get('name')),
        'national_id': (_mask_queue_identifier(identity.get('national_id')) if presentation == 'masked'
                        else str(identity.get('national_id') or '').strip()),
        'phone': (_mask_queue_identifier(identity.get('phone')) if presentation == 'masked'
                  else str(identity.get('phone') or '').strip()),
    }
    if include_payload:
        from origination.services.origination_evidence import serialize_evidence
        evidence = [] if presentation == 'masked' else [
            serialize_evidence(item)
            for item in application.requirement_evidence_files.exclude(status='removed')
        ]
        payload.update({
            'form_payload': (
                _masked_form_payload(application)
                if presentation == 'masked' else application.form_payload
            ),
            'form_schema': application.schema_snapshot,
            'product_terms': application.product_terms_snapshot,
            'product_quote': application.product_quote_snapshot,
            'commercial_readiness': (
                (application.product_quote_snapshot or {}).get('commercial_validation') or {}
            ),
            'product_requirements': (
                {} if presentation == 'masked' else application.product_requirement_evidence
            ),
            'product_custom_values': (
                {} if presentation == 'masked' else application.product_custom_values
            ),
            'product_selected_fee_keys': application.product_selected_fee_keys,
            'requirement_evidence': evidence,
            'active_correction': _serialize_correction(application),
            'presentation': presentation,
        })
        from origination.services.origination_documents import serialize_packet
        payload['document_packet'] = serialize_packet(application)
        from origination.services.origination_value_contracts import form_projection_enabled, entered_payload, application_input_schema, PERSON_LINKS_KEY
        if form_projection_enabled(application):
            # Keep the wire format compatible with already-open Mini App clients.
            payload['form_projection_version'] = 1
            payload['form_schema'] = application_input_schema(application)
            payload['form_payload'] = entered_payload(payload['form_payload'], schema=payload['form_schema'])
            if presentation != 'masked' and PERSON_LINKS_KEY in application.form_payload:
                payload['form_payload'][PERSON_LINKS_KEY] = application.form_payload[PERSON_LINKS_KEY]
        from origination.services.origination_value_contracts import enabled, application_input_schema, packet_contract, person_fields
        if enabled(application.schema_snapshot):
            payload['value_contract_version'] = 2
            if presentation != 'masked':
                context = preview_context(application)
                if not payload.get('form_projection_version'):
                    payload['form_schema'] = application_input_schema(application)
                payload['resolved_values'] = {key: value for key, value in context.items() if not key.startswith('_')}
                payload['value_availability'] = context.get('_value_availability', {})
                payload['person_role_fields'] = person_fields(packet_contract(application))
            else:
                for document in payload['document_packet']['documents']:
                    document['resolved_values'] = {}
                    document['field_payload'] = {}
        if presentation == 'full':
            from origination.services.identity_copies import copy_options, ID_KEYS, collection_enabled
            if collection_enabled(application):
                payload['identity_copy_policy'] = 1
                payload['identity_copies'] = copy_options(application)
                payload['product_terms'] = {**payload['product_terms'], 'requirements': [
                    item for item in payload['product_terms'].get('requirements', []) if item.get('key') not in ID_KEYS]}
            from origination.services.application_copies import copy_readiness, download_choices
            payload['download_ready'] = application.status not in {'declined','expired','cancelled'}
            payload['download_choices'] = download_choices(application)
            payload['download_requires_confirmation'] = (
                payload['download_ready'] and application.status not in {'approved','invalidated'} and bool(copy_readiness(application)))
        package = latest_package if not (application.signing_policy_snapshot == 'all_required' and application.status == 'draft') else None
        if package:
            from origination.services.origination_signing import active_test_stamps, serialize_test_signing
            from origination.services.origination_esign import serialize_verified_signing
            payload['signing_package'] = {
                'id': str(package.pk), 'reference': package.external_reference,
                'status': package.status,
                'application_revision': package.application_revision,
                'unsigned_document_hash': package.unsigned_document_hash,
                'review_scope_sha256': package.review_scope_sha256,
                'signed_document_hash': package.signed_document_hash,
                'conditional_approval': package.conditional_approval,
                'consent_policy_version': str(
                    (package.consent_policy_snapshot or {}).get('version') or ''
                ),
                'consent_delivery': str(
                    (package.consent_policy_snapshot or {}).get('delivery') or ''
                ),
                'final_decision': package.final_decision,
                'final_reviewed_at': (
                    package.final_reviewed_at.isoformat() if package.final_reviewed_at else None
                ),
                'reviewed': bool(package.reviewed_at),
                'reviewed_at': package.reviewed_at.isoformat() if package.reviewed_at else None,
                'reviewed_by_name': (
                    package.reviewed_by.get_full_name() or package.reviewed_by.get_username()
                    if package.reviewed_by_id else ''
                ),
                'test_signing': serialize_test_signing(package),
                'test_stamps': active_test_stamps(application) if package.test_mode else [],
                'verified_signing': serialize_verified_signing(package) if not package.test_mode else {},
            }
        else:
            payload['signing_package'] = None
    if include_payload and presentation == 'full':
        from origination.services.application_lifecycle import lifecycle_metadata
        payload['lifecycle'] = lifecycle_metadata(application, actor)
        from origination.services.phone_identity import projection as phone_check_projection
        phone_checks = phone_check_projection(application, actor)
        if phone_checks is not None:
            payload['phone_id_checks'] = phone_checks
    return payload
