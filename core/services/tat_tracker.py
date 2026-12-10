
"""TAT Tracker Mini App workflow."""
from __future__ import annotations

from core.services.presentation import display_name

import base64
import binascii
import csv
import io
import json
import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from typing import Any

from core.services.workflow_links import include_record_reference

from django.conf import settings
from django.core import signing
from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from core.services.miniapp_deletion_sheets import guarded_publication
import openpyxl

from core.models import TatCaseSequence, TatTrackerApprovalCertificate, TatTrackerCase, TatTrackerEvent
from core.services.access_policies import BUSINESS_ADMIN_ROLE
from core.services.branches import DEFAULT_WORKFLOW_BRANCHES, global_branch_choices, workflow_branches as configured_workflow_branches
from core.services.business_calendar import business_minutes_between
from core.services.identifiers import (
    normalize_kenyan_phone,
    normalize_national_id,
    validate_kenyan_national_id,
)
from core.services.sheets import get_sheets_service
from core.services.workflow_escalations import latest_escalation
from core.services.workflow_timeline import tat_case_timeline
from core.services.workflow_data_mode import (
    WORKFLOW_TAT,
    assert_record_writable,
    is_record_operational,
    mode_snapshot,
    operational_tat_cases,
    serialize_mode,
)

logger = logging.getLogger(__name__)

_TAT_HEADER_CACHE_TTL_SECONDS = 300
_TAT_HEADER_CACHE: dict[tuple[str, str, str], tuple[float, list[Any]]] = {}

TAT_TRACKER_WORKFLOW_TYPE = 'tat_tracker'
TAT_TRACKER_HEADER_ROW = 1
TAT_TRACKER_DATA_START_ROW = 2
TAT_GLOBAL_SHEET_NAME = 'TAT Register'
TAT_FORM_TOKEN_SALT = 'tat-tracker-mini-app'

BRANCHES = DEFAULT_WORKFLOW_BRANCHES
DECISION_OPTIONS = ['Approved', 'Rejected', 'Deferred']
BM_RESPONSE_OPTIONS = ['Approved', 'Declined']
SANCTIONS_OPTIONS = ['Met', 'Not Met']
REGISTER_OPTIONS = ['10:00am', '1:00pm', '3:30pm']
REGISTER_APPROVED_OPTIONS = ['Approved', 'Declined']
MINUTES_SHARED_OPTIONS = ['Yes', 'No']
BRO_APPLIED_OPTIONS = ['Met', 'Not Met']
STATUS_VALUES = ['Active', 'Stalled', 'Declined', 'Disbursed']
TAT_SHEET_STATUS_FORMATS = {
    'ACTIVE': {'backgroundColor': {'red': 0.855, 'green': 0.929, 'blue': 0.996}, 'textFormat': {'foregroundColor': {'red': 0.075, 'green': 0.337, 'blue': 0.651}, 'bold': True}},
    'STALLED': {'backgroundColor': {'red': 1.0, 'green': 0.933, 'blue': 0.773}, 'textFormat': {'foregroundColor': {'red': 0.573, 'green': 0.251, 'blue': 0.055}, 'bold': True}},
    'DECLINED': {'backgroundColor': {'red': 0.996, 'green': 0.878, 'blue': 0.878}, 'textFormat': {'foregroundColor': {'red': 0.694, 'green': 0.114, 'blue': 0.114}, 'bold': True}},
    'DISBURSED': {'backgroundColor': {'red': 0.863, 'green': 0.988, 'blue': 0.906}, 'textFormat': {'foregroundColor': {'red': 0.086, 'green': 0.396, 'blue': 0.204}, 'bold': True}},
}
TAT_SHEET_STAGE_FORMATS = {
    'within_target': {'backgroundColor': {'red': 0.863, 'green': 0.988, 'blue': 0.906}, 'textFormat': {'foregroundColor': {'red': 0.086, 'green': 0.396, 'blue': 0.204}, 'bold': True}},
    'near_target': {'backgroundColor': {'red': 1.0, 'green': 0.933, 'blue': 0.773}, 'textFormat': {'foregroundColor': {'red': 0.573, 'green': 0.251, 'blue': 0.055}, 'bold': True}},
    'overdue': {'backgroundColor': {'red': 0.996, 'green': 0.878, 'blue': 0.878}, 'textFormat': {'foregroundColor': {'red': 0.694, 'green': 0.114, 'blue': 0.114}, 'bold': True}},
    'target_unavailable': {'backgroundColor': {'red': 0.941, 'green': 0.949, 'blue': 0.965}, 'textFormat': {'foregroundColor': {'red': 0.334, 'green': 0.388, 'blue': 0.467}, 'bold': True}},
}
TAT_SHEET_NEUTRAL_STAGE_FORMAT = {'backgroundColor': {'red': 1.0, 'green': 1.0, 'blue': 1.0}, 'textFormat': {'foregroundColor': {'red': 0.102, 'green': 0.122, 'blue': 0.161}, 'bold': False}}
TAT_NEGATIVE_OUTCOME_STATUSES = frozenset({'Rejected', 'Declined', 'Deferred'})
TAT_STAGE_OUTCOME_OPTIONS = {
    'bm_analysis_approval': tuple(BM_RESPONSE_OPTIONS),
    'bm_response': tuple(BM_RESPONSE_OPTIONS),
    'decision': tuple(DECISION_OPTIONS),
    'minutes_shared': tuple(MINUTES_SHARED_OPTIONS),
    'sanctions': tuple(SANCTIONS_OPTIONS),
    'bro_applied': tuple(BRO_APPLIED_OPTIONS),
    'register_approved': tuple(REGISTER_APPROVED_OPTIONS),
}
TAT_TERMINAL_OUTCOMES = {
    'bm_analysis_approval': frozenset({'Declined'}),
    'bm_response': frozenset({'Declined'}),
    'decision': frozenset({'Rejected', 'Deferred'}),
    'minutes_shared': frozenset({'No'}),
    'sanctions': frozenset({'Not Met'}),
    'bro_applied': frozenset({'Not Met'}),
    'register_approved': frozenset({'Declined'}),
}
TAT_BATCH_FORMAT_TEXT = (
    "TAT batch upload format\n\n"
    "Attach an Excel .xlsx or CSV file and send @bot /batch.\n\n"
    "Required headers:\n"
    "Product, Client Name, National ID, Phone, Branch, Amount\n\n"
    "Example row:\n"
    "business, Mary Wanjiku, 12345678, 254712345678, Nakuru, 25000\n\n"
    "Accepted products: business, logbook, mjengo, micro_asset.\n"
    "The uploader must be configured as a BRO for the selected branch/product."
)
DEFAULT_TAT_TARGETS_MINUTES = {
    'business': {'total': 20160, 'stages': {}},
    'logbook': {'total': 20160, 'stages': {}},
    'mjengo': {'total': 20160, 'stages': {}},
    'kilimo': {'total': 20160, 'stages': {}},
    'micro_asset': {'total': 20160, 'stages': {}},
}
NEAR_SLA_RATIO = Decimal('0.8')
TAT_TARGET_MANAGER_ROLES = frozenset({'IT'})
TAT_CASE_CORRECTION_ROLES = frozenset({'BRO', 'IT', BUSINESS_ADMIN_ROLE})
TAT_HOME_PAGE_SIZE = 10
TAT_HOME_QUEUES = frozenset({'role', 'all'})
TAT_COMPLETED_STATUSES = frozenset({'Disbursed', *TAT_NEGATIVE_OUTCOME_STATUSES})
TAT_CREATE_INTENT_NEW_LOAN = 'new_loan'


class TatCreateValidationError(ValueError):
    """A categorized create failure safe for Mini App responses and logs."""

    def __init__(self, code: str, message: str, *, status: int = 400):
        self.code = str(code)
        self.status = int(status)
        field = {
            'tat_create_client_name_required': 'client_name',
            'tat_create_invalid_product': 'product_key',
            'tat_create_invalid_branch': 'branch',
            'tat_create_invalid_bro': 'bro_user_id',
            'tat_create_invalid_national_id': 'national_id',
            'tat_create_invalid_phone': 'primary_phone',
            'tat_create_invalid_amount': 'amount',
        }.get(self.code)
        self.field_errors = {field: message} if field else {}
        super().__init__(message)


class TatUpdateValidationError(ValueError):
    """A categorized update failure safe for Mini App responses and logs."""

    def __init__(self, code: str, message: str, *, status: int = 400):
        self.code = str(code)
        self.status = int(status)
        super().__init__(message)


@dataclass(frozen=True)
class StageConfig:
    key: str
    label: str
    column: int
    role: str
    kind: str = 'timestamp'
    options: tuple[str, ...] = ()
    auto_timestamp_key: str = ''
    requires_signature_certificate: bool = False
    sheet_header: str = ''


@dataclass(frozen=True)
class ProductConfig:
    key: str
    label: str
    sheet_name: str
    case_prefix: str
    min_amount: Decimal
    max_amount: Decimal | None
    remarks_col: int
    status_col: int
    tat_start_col: int
    stage_columns: dict[str, int]
    stages: tuple[StageConfig, ...]
    product_id: int | None = None
    version_id: str = ''
    stage_tat_columns: tuple['StageTatColumn', ...] = ()
    workflow_path: str = 'Standard'


@dataclass(frozen=True)
class StageTatColumn:
    stage_key: str
    fallback_col: int
    aliases: tuple[str, ...]


BASE_STAGES_OTHER = (
    StageConfig('mpesa_to_admin', 'MPESA sent to Admin', 9, 'BRO'),
    StageConfig('mpesa_verified', 'MPESA verified by Business Admin and sent to CA', 10, BUSINESS_ADMIN_ROLE),
    StageConfig('ca_analysis_sent', 'Credit analysis sent', 11, 'CA'),
    StageConfig('bro_response', 'BRO response to CA', 12, 'BRO'),
    StageConfig('bm_tat_request', 'BM TAT request sent', 13, 'BM'),
    StageConfig('tat_scheduled', 'HOCC scheduled', 14, 'SECRETARY'),
    StageConfig('tat_held', 'HOCC held', 15, 'SECRETARY'),
    StageConfig('decision', 'Decision', 16, 'CHAIR', 'dropdown', tuple(DECISION_OPTIONS), 'decision_ts'),
    StageConfig('minutes_shared', 'Minutes shared', 18, 'SECRETARY', 'dropdown', tuple(MINUTES_SHARED_OPTIONS), 'minutes_shared_ts'),
    StageConfig('sanctions', 'Sanctions', 19, 'LOAN_APPROVER', 'dropdown', tuple(SANCTIONS_OPTIONS), 'sanctions_ts'),
    StageConfig('bro_applied', 'BRO applied on system', 21, 'BRO', 'dropdown', tuple(BRO_APPLIED_OPTIONS), 'bro_applied_ts'),
    StageConfig('disbursement_register', 'Business Admin disbursement register', 22, BUSINESS_ADMIN_ROLE, 'dropdown', tuple(REGISTER_OPTIONS), 'register_ts'),
    StageConfig('register_approved', 'Register approved', 24, 'LOAN_APPROVER', 'dropdown', tuple(REGISTER_APPROVED_OPTIONS), 'register_approved_ts'),
    StageConfig('disbursement', 'Finance disbursement', 25, 'FINANCE'),
)

BASE_STAGES_LOGBOOK = (
    StageConfig('mpesa_to_admin', 'MPESA sent to Admin', 9, 'BRO'),
    StageConfig('mpesa_verified', 'MPESA verified by Business Admin and sent to CA', 10, BUSINESS_ADMIN_ROLE),
    StageConfig('ca_analysis_sent', 'Credit analysis sent', 11, 'CA'),
    StageConfig('bro_response', 'BRO response to CA', 12, 'BRO'),
    StageConfig('valuation_ready', 'Valuation ready', 13, 'BM'),
    StageConfig('bm_tat_request', 'BM TAT request sent', 14, 'BM'),
    StageConfig('tat_scheduled', 'HOCC scheduled', 15, 'SECRETARY'),
    StageConfig('tat_held', 'HOCC held', 16, 'SECRETARY'),
    StageConfig('decision', 'Decision', 17, 'CHAIR', 'dropdown', tuple(DECISION_OPTIONS), 'decision_ts'),
    StageConfig('minutes_shared', 'Minutes shared', 19, 'SECRETARY', 'dropdown', tuple(MINUTES_SHARED_OPTIONS), 'minutes_shared_ts'),
    StageConfig('sanctions', 'Sanctions', 20, 'LOAN_APPROVER', 'dropdown', tuple(SANCTIONS_OPTIONS), 'sanctions_ts'),
    StageConfig('bro_applied', 'BRO applied on system', 22, 'BRO', 'dropdown', tuple(BRO_APPLIED_OPTIONS), 'bro_applied_ts'),
    StageConfig('disbursement_register', 'Business Admin disbursement register', 23, BUSINESS_ADMIN_ROLE, 'dropdown', tuple(REGISTER_OPTIONS), 'register_ts'),
    StageConfig('register_approved', 'Register approved', 25, 'LOAN_APPROVER', 'dropdown', tuple(REGISTER_APPROVED_OPTIONS), 'register_approved_ts'),
    StageConfig('disbursement', 'Finance disbursement', 26, 'FINANCE'),
)

BASE_STAGES_BUSINESS = (
    StageConfig('mpesa_to_admin', 'MPESA sent to Admin', 9, 'BRO'),
    StageConfig('mpesa_verified', 'MPESA verified by Business Admin and sent to CA', 10, BUSINESS_ADMIN_ROLE),
    StageConfig('ca_analysis_sent', 'Credit analysis sent', 11, 'CA'),
    StageConfig('bro_response', 'BRO response to CA', 12, 'BRO'),
    StageConfig(
        'bm_response', 'BM response to CA', 13, 'BM',
        kind='dropdown', options=tuple(BM_RESPONSE_OPTIONS),
        auto_timestamp_key='bm_response_ts', requires_signature_certificate=True,
    ),
    StageConfig('bro_applied', 'BRO applied loan on system', 14, 'BRO', 'dropdown', tuple(BRO_APPLIED_OPTIONS), 'bro_applied_ts'),
    StageConfig('disbursement_register', 'Business Admin disbursement register', 15, BUSINESS_ADMIN_ROLE, 'dropdown', tuple(REGISTER_OPTIONS), 'register_ts'),
    StageConfig('register_approved', 'Register approved', 17, 'LOAN_APPROVER', 'dropdown', tuple(REGISTER_APPROVED_OPTIONS), 'register_approved_ts'),
    StageConfig('disbursement', 'Finance disbursement', 18, 'FINANCE'),
)

PRODUCTS: dict[str, ProductConfig] = {
    'logbook': ProductConfig('logbook', 'Logbook', 'TRACKER-LOGBOOK', 'JBL-LB', Decimal('50000'), Decimal('700000'), 28, 27, 29, {'created': 8, 'decision_ts': 18, 'sanctions_ts': 21, 'register_ts': 24}, BASE_STAGES_LOGBOOK),
    'mjengo': ProductConfig('mjengo', 'Mjengo', 'TRACKER-MJENGO', 'JBL-MJ', Decimal('10000'), Decimal('500000'), 27, 26, 28, {'created': 8, 'decision_ts': 17, 'sanctions_ts': 20, 'register_ts': 23}, BASE_STAGES_OTHER),
    'kilimo': ProductConfig('kilimo', 'Kilimo', 'TRACKER-KILIMO', 'JBL-KI', Decimal('50000'), Decimal('300000'), 27, 26, 28, {'created': 8, 'decision_ts': 17, 'sanctions_ts': 20, 'register_ts': 23}, BASE_STAGES_OTHER),
    'micro_asset': ProductConfig('micro_asset', 'Micro Asset', 'TRACKER-MICRO-ASSET', 'JBL-MA', Decimal('10000'), Decimal('300000'), 27, 26, 28, {'created': 8, 'decision_ts': 17, 'sanctions_ts': 20, 'register_ts': 23}, BASE_STAGES_OTHER),
    'business': ProductConfig('business', 'Business', 'TRACKER-Business', 'JBL-BS', Decimal('5000'), None, 20, 19, 21, {'created': 8, 'register_ts': 16}, BASE_STAGES_BUSINESS),
}


def _stage_tat_aliases(stage: StageConfig) -> tuple[str, ...]:
    label = stage.label
    return (
        f'{label} TAT Minutes',
        f'{label} TAT',
        f'{label} Lag',
        f'{label} Lag Minutes',
        f'{stage.key} TAT Minutes',
    )


STAGE_TAT_COLUMNS: dict[str, tuple[StageTatColumn, ...]] = {
    'logbook': tuple(
        StageTatColumn(stage.key, 31 + index, _stage_tat_aliases(stage))
        for index, stage in enumerate(BASE_STAGES_LOGBOOK)
    ),
    'mjengo': tuple(
        StageTatColumn(stage.key, 30 + index, _stage_tat_aliases(stage))
        for index, stage in enumerate(BASE_STAGES_OTHER)
    ),
    'kilimo': tuple(
        StageTatColumn(stage.key, 30 + index, _stage_tat_aliases(stage))
        for index, stage in enumerate(BASE_STAGES_OTHER)
    ),
    'micro_asset': tuple(
        StageTatColumn(stage.key, 30 + index, _stage_tat_aliases(stage))
        for index, stage in enumerate(BASE_STAGES_OTHER)
    ),
    'business': tuple(
        StageTatColumn(stage.key, 23 + index, _stage_tat_aliases(stage))
        for index, stage in enumerate(BASE_STAGES_BUSINESS)
    ),
}


def is_tat_tracker_workflow(group_config) -> bool:
    workflow = getattr(group_config, 'workflow', None) or {}
    return str(workflow.get('type') or '') == TAT_TRACKER_WORKFLOW_TYPE


def configured_products(workflow: dict | None = None) -> list[ProductConfig]:
    workflow = workflow or {}
    try:
        from core.services.workflow_catalog import workflow_product_codes
        # Catalogue discovery is also used while historical migrations seed
        # the capability matrix.  At that point a table can exist without all
        # columns from the current model.  Keep a failed compatibility probe
        # inside its own savepoint so PostgreSQL does not poison the caller's
        # surrounding migration/workflow transaction.
        with transaction.atomic():
            keys = workflow_product_codes('tat_tracker', workflow)
    except Exception:
        # Retain the pre-catalogue bootstrap fallback for deployments that are
        # still applying the product migrations.
        keys = workflow.get('products') or list(PRODUCTS.keys())
    resolved = []
    for key in keys:
        try:
            with transaction.atomic():
                database_product = _database_product_by_key(key)
            resolved.append(database_product)
        except Exception:
            if key in PRODUCTS:
                resolved.append(PRODUCTS[key])
    return resolved


def _database_product_by_key(key: str) -> ProductConfig:
    """Adapt governed database configuration to the established TAT interface."""
    from core.models import ProductTatConfiguration
    from core.services.product_catalog import active_product_version, resolve_product

    product = resolve_product(key)
    version = active_product_version(product) if product else None
    if version is None:
        raise ValueError('Invalid product.')
    try:
        configuration = ProductTatConfiguration.objects.get(product_version=version)
    except ProductTatConfiguration.DoesNotExist as exc:
        raise ValueError('This product is not configured for TAT Tracker.') from exc
    stages = tuple(StageConfig(
        key=str(item.get('key') or ''), label=str(item.get('label') or item.get('key') or ''),
        column=int(item.get('column') or 0), role=str(item.get('role') or ''),
        kind=str(item.get('kind') or 'timestamp'), options=tuple(item.get('options') or ()),
        auto_timestamp_key=str(item.get('auto_timestamp_key') or ''),
        requires_signature_certificate=bool(item.get('requires_signature_certificate', False)),
        sheet_header=str(item.get('sheet_header') or ''),
    ) for item in (configuration.stages or []) if item.get('key'))
    stages_by_key = {stage.key: stage for stage in stages}
    tat_columns = tuple(StageTatColumn(
        stage_key=str(item.get('stage_key') or ''), fallback_col=int(item.get('fallback_col') or 0),
        aliases=tuple(item.get('aliases') or _stage_tat_aliases(
            stages_by_key[str(item.get('stage_key') or '')]
        )),
    ) for item in (configuration.stage_tat_columns or []) if item.get('stage_key') in stages_by_key)
    return ProductConfig(
        key=product.code, label=product.name, sheet_name=configuration.sheet_name,
        case_prefix=configuration.case_prefix, min_amount=version.min_amount,
        max_amount=version.max_amount, remarks_col=configuration.remarks_col,
        status_col=configuration.status_col, tat_start_col=configuration.tat_start_col,
        stage_columns=configuration.stage_columns or {}, stages=stages,
        product_id=product.pk, version_id=str(version.pk), stage_tat_columns=tat_columns,
    )


def tat_projection_sheet_name(group_config) -> str:
    """Return the one product-neutral worksheet owned by this TAT configuration."""
    return str(getattr(group_config, 'sheet_name', '') or TAT_GLOBAL_SHEET_NAME).strip()


def workflow_branches(workflow: dict | None = None) -> list[str]:
    try:
        from core.services.workflow_catalog import workflow_branch_names
        return workflow_branch_names('tat_tracker', workflow)
    except Exception:
        env_branches = str(getattr(settings, 'TAT_TRACKER_BRANCH_CHOICES', '') or '').strip()
        if env_branches:
            return configured_workflow_branches({'branches': env_branches}, default=global_branch_choices(), replace_stale_defaults=True)
        return configured_workflow_branches(workflow, default=global_branch_choices(), replace_stale_defaults=True)


def create_tat_form_token(group_id: str) -> str:
    return signing.dumps({'group_id': str(group_id)}, salt=TAT_FORM_TOKEN_SALT)


def validate_tat_form_token(token: str, group_id: str) -> tuple[bool, str]:
    if not token:
        return False, 'Form token is missing. Open the tracker again from Telegram.'
    max_age = int(getattr(settings, 'TAT_TRACKER_WEBAPP_AUTH_MAX_AGE_SECONDS', 86400))
    try:
        payload = signing.loads(token, salt=TAT_FORM_TOKEN_SALT, max_age=max_age if max_age > 0 else None)
    except signing.SignatureExpired:
        return False, 'Form token has expired. Open the tracker again from Telegram.'
    except signing.BadSignature:
        return False, 'Form token is invalid. Open the tracker again from Telegram.'
    if str(payload.get('group_id', '')) != str(group_id):
        return False, 'Form token does not match this group.'
    return True, ''


def build_tat_tracker_url(group_id: str) -> str:
    base_url = getattr(settings, 'APP_BASE_URL', '').rstrip('/')
    if not base_url:
        return ''
    return f"{base_url}/tat-tracker/?" + urlencode({'group_id': str(group_id), 'token': create_tat_form_token(group_id)})


def build_tat_tracker_mini_app_url(group_id: str) -> str:
    bot_username = str(getattr(settings, 'TELEGRAM_BOT_USERNAME', '') or '').strip().lstrip('@')
    short_name = str(getattr(settings, 'TAT_TRACKER_MINI_APP_SHORT_NAME', '') or '').strip().strip('/')
    if not bot_username or not short_name:
        return ''
    return f"https://t.me/{bot_username}/{short_name}?startapp={create_tat_start_param(group_id)}"


def build_tat_tracker_launcher_url(group_id: str) -> str:
    """Return a durable group launcher URL for a pinned Telegram message."""
    bot_username = str(getattr(settings, 'TELEGRAM_BOT_USERNAME', '') or '').strip().lstrip('@')
    short_name = str(getattr(settings, 'TAT_TRACKER_MINI_APP_SHORT_NAME', '') or '').strip().strip('/')
    if not bot_username or not short_name:
        return ''
    return f"https://t.me/{bot_username}/{short_name}?startapp={create_tat_launcher_start_param(group_id)}"


def create_tat_start_param(group_id: str) -> str:
    payload = {'group_id': str(group_id), 'token': create_tat_form_token(group_id)}
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(',', ':')).encode('utf-8')).decode('ascii')
    return encoded.rstrip('=')


def create_tat_launcher_start_param(group_id: str) -> str:
    """Create the non-expiring locator used only by the pinned JBL Apps message."""
    payload = {'group_id': str(group_id), 'launcher': 'jbl_apps'}
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(',', ':')).encode('utf-8')).decode('ascii')
    return encoded.rstrip('=')


def decode_tat_start_param(start_param: str) -> dict[str, str]:
    value = str(start_param or '').strip()
    if not value:
        return {}
    padding = '=' * (-len(value) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode((value + padding).encode('ascii')).decode('utf-8'))
    except (binascii.Error, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    group_id = str(payload.get('group_id', '')).strip()
    token = str(payload.get('token', '')).strip()
    if str(payload.get('launcher', '')).strip() == 'jbl_apps' and group_id:
        return {'group_id': group_id, 'token': ''}
    if not group_id or not token:
        return {}
    return {'group_id': group_id, 'token': token}


def validate_tat_telegram_webapp_init_data(init_data: str) -> tuple[bool, str, dict]:
    from core.services.telegram_auth import validate_telegram_init_data

    valid, error, pairs = validate_telegram_init_data(
        init_data,
        require_auth=getattr(settings, 'TAT_TRACKER_WEBAPP_REQUIRE_TELEGRAM_AUTH', True),
        max_age_seconds=int(getattr(settings, 'TAT_TRACKER_WEBAPP_AUTH_MAX_AGE_SECONDS', 86400)),
    )
    if not valid or not pairs:
        return valid, error, {}
    return True, '', json.loads(pairs['user'])


def staff_user_for_payload(group_config, user_payload: dict, fallback_name: str = '') -> dict:
    workflow = getattr(group_config, 'workflow', None) or {}
    telegram_id = str(user_payload.get('id') or '').strip()
    username = str(user_payload.get('username') or '').strip().lower().lstrip('@')
    full_name = _telegram_name(user_payload) or fallback_name or username or telegram_id or 'Unknown user'
    from core.services.telegram_identity import identity_from_user_payload, resolve_or_bind_telegram_user, user_access
    canonical_user = resolve_or_bind_telegram_user(identity_from_user_payload(user_payload)) if telegram_id else None
    access = user_access(canonical_user, 'tat_tracker', group_configuration=group_config)
    if access['authorized']:
        from core.services.workflow_capabilities import capabilities_payload
        from core.services.tat_notifications import mark_private_alert_seen
        mark_private_alert_seen(
            canonical_user,
            allows_write=bool(user_payload.get('allows_write_to_pm')),
        )
        profile = getattr(canonical_user, 'staff_profile', None)
        return {
            'authorized': True,
            'telegram_id': telegram_id,
            'username': username,
            'user_id': canonical_user.pk,
            'name': canonical_user.get_full_name() or canonical_user.get_username(),
            'roles': access['roles'] or ['BRO'],
            'branches': access['branches'],
            'products': access['products'],
            'capabilities': capabilities_payload(canonical_user, 'tat_tracker', access=access),
            '_canonical_user': canonical_user,
            '_access': access,
            '_group_configuration': group_config,
            'signing_national_id': str(getattr(profile, 'signing_national_id', '') or ''),
            'signing_phone_number': str(getattr(profile, 'signing_phone_number', '') or ''),
            'signing_email': str(getattr(profile, 'signing_email', '') or ''),
        }
    return {
        'authorized': False,
        'telegram_id': telegram_id,
        'username': username,
        'name': full_name,
        'roles': [],
        'branches': [],
        'products': [],
        'capabilities': [],
        'reason': 'Your Telegram account is not configured for the TAT Tracker. Ask an administrator to grant TAT access.',
        '_canonical_user': canonical_user,
        '_access': access,
        '_group_configuration': group_config,
    }


def configured_bro_users(
    workflow: dict | None,
    group_config=None,
    *,
    include_all_scopes: bool = False,
) -> list[dict]:
    """Return active users tagged with the TAT ``BRO`` role.

    The role tag is the active ``AccessGrant`` for the TAT Tracker workflow,
    rather than a legacy staff table or a free-text user field.  Returning the
    canonical user id and username keeps the dropdown stable when two staff
    members share a display name while retaining the existing name value sent
    by the form for backwards compatibility. ``include_all_scopes`` is used
    by case creation, where the assignment list is organization-wide even
    though access to the created case remains governed separately.
    """
    from core.models import AccessGrant
    from core.services.telegram_identity import database_group_configuration
    database_group = database_group_configuration(group_config) if group_config is not None else None
    grants = AccessGrant.objects.filter(
        workflow='tat_tracker', role__iexact='BRO', active=True,
        user__is_active=True,
    )
    if group_config is not None and not include_all_scopes:
        if database_group is not None:
            grants = grants.filter(group_configuration__in=[None, database_group])
        elif str(getattr(group_config, 'group_id', '') or '').strip() not in {'', '*'}:
            # An explicitly identified runtime group that has no matching
            # database row can only use global grants.  In legacy single-group
            # mode the registry uses ``*``; there is no group scope to apply,
            # so keep all active BRO role tags visible in that one workflow.
            grants = grants.filter(group_configuration__isnull=True)
    users = {}
    for grant in grants.select_related('user', 'user__staff_profile'):
        user = grant.user
        name = user.get_full_name() or user.get_username()
        users[user.pk] = {
            'id': user.pk,
            'name': name,
            'username': user.get_username(),
            'telegram_username': getattr(getattr(user, 'staff_profile', None), 'telegram_username', '') or '',
        }
    return sorted(users.values(), key=lambda item: str(item['name']).casefold())


def configured_bro_names(workflow: dict | None, group_config=None) -> list[str]:
    """Return active BRO display names for existing API consumers."""
    return [user['name'] for user in configured_bro_users(workflow, group_config)]


def bootstrap(group_config, user_payload: dict) -> dict:
    user = staff_user_for_payload(group_config, user_payload)
    workflow = getattr(group_config, 'workflow', None) or {}
    if not user['authorized']:
        return {'authorized': False, 'user': user, 'reason': user.get('reason', 'Unauthorized')}
    products = [serialize_product(product) for product in _allowed_products(workflow, user)]
    home = home_data(group_config, user)
    bro_users = configured_bro_users(workflow, group_config, include_all_scopes=True)
    creator_user_id = str(user.get('user_id') or '')
    default_bro_user_id = next((
        item['id'] for item in bro_users
        if str(item['id']) == creator_user_id
    ), None)
    return {
        'authorized': True,
        'server_now': timezone.now().isoformat(),
        'workflow_mode': serialize_mode(WORKFLOW_TAT),
        'user': public_user(user),
        'products': products,
        'branches': _allowed_branches(workflow, user),
        # ``bro_names`` remains for older clients; new clients should use the
        # role-tagged ``bro_users`` records so duplicate names are unambiguous.
        'bro_names': [display_name(item['name']) for item in bro_users],
        'bro_users': [{**item, 'name': display_name(item['name'])} for item in bro_users],
        'default_bro_user_id': default_bro_user_id,
        'statuses': STATUS_VALUES,
        # Bootstrap is the Mini App's first queue response. Keep its contract
        # identical to /home/ so the first render cannot invent zero counts
        # while accessible cases are already present.
        'queue': home['queue'],
        'items': home['items'],
        'metrics': home['metrics'],
        'visibility': home['visibility'],
        'recent': home['recent'],
        'action_required': home['action_required'],
        'pagination': home['pagination'],
    }


def home_data(
    group_config,
    user: dict,
    *,
    action_offset: int = 0,
    recent_offset: int = 0,
    page_size: int = TAT_HOME_PAGE_SIZE,
    product_key: str = '',
    branch: str = '',
    product_keys=None,
    branches=None,
    statuses=None,
    queue: str = 'role',
    page: int = 1,
    query: str = '',
) -> dict:
    """Return one compact queue plus filtered dashboard metrics.

    The legacy ``action_required`` and ``recent`` collections remain in the
    response for cached Mini App clients during the responsive-home rollout.
    """
    workflow = getattr(group_config, 'workflow', None) or {}
    from core.services.tat_presentation import presentation_settings
    presentation = presentation_settings()
    include_business_time = presentation['business_time_enabled']
    stored_queryset = TatTrackerCase.objects.filter(
        group_id=str(group_config.group_id), is_deleted=False,
    )
    stored_group_total = stored_queryset.count()
    operational_queryset = operational_tat_cases(stored_queryset)
    operational_group_total = operational_queryset.count()
    scoped_queryset = _scope_tat_queryset(
        operational_queryset, user, 'tat.home.view',
    )
    scoped_total = scoped_queryset.count()
    queryset = scoped_queryset
    search_term = str(query or '').strip()[:120]
    if search_term:
        # Intersect both capabilities; never expand Home access using search.
        queryset = _scope_tat_queryset(queryset, user, 'tat.case.search')
        queryset = queryset.filter(_case_search_match(search_term))
    allowed_keys = [p.key for p in _allowed_products(workflow, user)]
    def selected_values(values, legacy=''):
        source = values if values not in (None, '') else legacy
        if isinstance(source, str):
            source = source.split(',')
        if not isinstance(source, (list, tuple, set)):
            source = [source]
        return list(dict.fromkeys(str(value or '').strip() for value in source if str(value or '').strip()))

    invalid_filter_scope = False
    selected_products = selected_values(product_keys, product_key)
    if selected_products:
        if set(selected_products).issubset(allowed_keys):
            queryset = queryset.filter(product_key__in=selected_products)
        else:
            invalid_filter_scope = True
            queryset = queryset.none()
    requested_branches = selected_values(branches, branch)
    selected_branches = []
    for value in requested_branches:
        canonical_branch = _canonical_allowed_branch(workflow, user, value)
        if canonical_branch and canonical_branch not in selected_branches:
            selected_branches.append(canonical_branch)
    if requested_branches:
        if len(selected_branches) == len({value.casefold() for value in requested_branches}):
            branch_query = Q()
            for selected_branch in selected_branches:
                branch_query |= Q(branch__iexact=selected_branch)
            queryset = queryset.filter(branch_query)
        else:
            invalid_filter_scope = True
            queryset = queryset.none()
    selected_statuses = selected_values(statuses)
    if selected_statuses:
        selected_statuses = list(dict.fromkeys(
            canonical_tat_status(value) for value in selected_statuses
        ))
        if not set(selected_statuses).issubset(STATUS_VALUES):
            invalid_filter_scope = True
            queryset = queryset.none()
    action_offset = max(0, int(action_offset or 0))
    recent_offset = max(0, int(recent_offset or 0))
    page_size = max(1, min(int(page_size or TAT_HOME_PAGE_SIZE), TAT_HOME_PAGE_SIZE))
    queue_key = str(queue or 'role').strip().lower()
    if queue_key not in TAT_HOME_QUEUES:
        queue_key = 'role'
    current_page = max(1, int(page or 1))
    page_offset = (current_page - 1) * page_size

    cases = list(queryset.prefetch_related('approval_certificates'))
    if selected_statuses:
        cases = [
            case for case in cases
            if tat_reporting_status(case, workflow=workflow) in selected_statuses
        ]
    recent_total = len(cases)
    filters_active = bool(selected_products or selected_branches or selected_statuses or search_term)
    if recent_total:
        visibility_code = 'cases_visible'
        visibility_message = ''
    elif stored_group_total == 0:
        visibility_code = 'launcher_group_has_no_cases'
        visibility_message = 'No TAT cases have been created for this launcher group yet.'
    elif operational_group_total == 0:
        visibility_code = 'outside_operational_data_mode'
        visibility_message = (
            'Cases exist for this launcher, but none belong to the current '
            'operational data mode or active pilot cycle.'
        )
    elif scoped_total == 0:
        visibility_code = 'access_scope_excludes_cases'
        visibility_message = (
            'Cases exist for this launcher, but they are outside your current '
            'branch, product, or group access scope.'
        )
    elif filters_active:
        visibility_code = 'invalid_filter_scope' if invalid_filter_scope else 'filters_exclude_cases'
        visibility_message = (
            'One or more selected filters are outside your access scope.'
            if invalid_filter_scope else
            'No accessible cases match the selected filters.'
        )
    else:
        visibility_code = 'no_visible_cases'
        visibility_message = 'No accessible TAT cases are available.'
    recent_cases = sorted(cases, key=lambda item: item.updated_at, reverse=True)
    recent = [
        serialize_case_summary(case, user, workflow=workflow, include_business_time=include_business_time)
        for case in recent_cases[recent_offset:recent_offset + page_size]
    ]

    actionable_cases = []
    for case in sorted(cases, key=lambda item: item.updated_at):
        if case.status in TAT_COMPLETED_STATUSES:
            continue
        next_stage = next_action(case)
        if next_stage and (
            can_user_edit_stage(user, case, next_stage)
            or can_user_act_on_credit_assessment(user, case)
        ):
            actionable_cases.append((case, next_stage))
    action_total = len(actionable_cases)
    action_required = [
        serialize_case_summary(case, user, next_stage=next_stage, workflow=workflow, include_business_time=include_business_time)
        for case, next_stage in actionable_cases[action_offset:action_offset + page_size]
    ]
    completed_total = sum(case.status in TAT_COMPLETED_STATUSES for case in cases)
    stalled_case_ids = {
        case.pk for case in cases
        if tat_reporting_status(case, workflow=workflow) == 'Stalled'
    }

    if queue_key == 'all':
        items = [
            serialize_case_summary(case, user, workflow=workflow, include_business_time=include_business_time)
            for case in recent_cases[page_offset:page_offset + page_size]
        ]
        selected_total = recent_total
    else:
        items = [
            serialize_case_summary(case, user, next_stage=next_stage, workflow=workflow, include_business_time=include_business_time)
            for case, next_stage in actionable_cases[page_offset:page_offset + page_size]
        ]
        selected_total = action_total

    selected_pages = max(1, (selected_total + page_size - 1) // page_size)
    if current_page > selected_pages:
        current_page = selected_pages
        page_offset = (current_page - 1) * page_size
        if queue_key == 'all':
            items = [
                serialize_case_summary(case, user, workflow=workflow, include_business_time=include_business_time)
                for case in recent_cases[page_offset:page_offset + page_size]
            ]
        else:
            items = [
                serialize_case_summary(case, user, next_stage=next_stage, workflow=workflow, include_business_time=include_business_time)
                for case, next_stage in actionable_cases[page_offset:page_offset + page_size]
            ]

    selected_pagination = pagination_payload(page_offset, page_size, selected_total, len(items))
    selected_pagination.update({
        'page': current_page,
        'pages': selected_pages,
    })
    return {
        'presentation': presentation,
        'queue': queue_key,
        'items': items,
        'metrics': {
            'role': action_total,
            'total': recent_total,
            'completed': completed_total,
            'stalled': len(stalled_case_ids),
        },
        'visibility': {
            'code': visibility_code,
            'message': visibility_message,
            'stored_group_total': stored_group_total,
            'operational_group_total': operational_group_total,
            'scoped_total': scoped_total,
            'filtered_total': recent_total,
            'filters_active': filters_active,
        },
        'recent': recent,
        'action_required': action_required,
        'pagination': {
            **selected_pagination,
            'recent': pagination_payload(recent_offset, page_size, recent_total, len(recent)),
            'action_required': pagination_payload(action_offset, page_size, action_total, len(action_required)),
        },
    }


def pagination_payload(offset: int, page_size: int, total: int, returned: int) -> dict:
    return {
        'offset': offset,
        'page_size': page_size,
        'total': total,
        'has_more': offset + returned < total,
    }


def _case_search_match(term: str) -> Q:
    """One matching contract; callers still apply their own visibility scopes."""
    term = str(term or '').strip()[:120]
    match = (
        Q(case_id__icontains=term) | Q(client_name__icontains=term)
        | Q(branch__icontains=term) | Q(bro_name__icontains=term)
    )
    normalized_id = normalize_national_id(term)
    normalized_phone = normalize_kenyan_phone(term)
    if normalized_id:
        match |= Q(national_id=normalized_id)
    if normalized_phone:
        match |= Q(primary_phone=normalized_phone)
    return match


def search_cases(group_config, user: dict, query: str) -> list[dict]:
    q = str(query or '').strip()
    if len(q) < 2:
        return []
    workflow = getattr(group_config, 'workflow', None) or {}
    queryset = operational_tat_cases(
        TatTrackerCase.objects.filter(group_id=str(group_config.group_id), is_deleted=False)
    ).filter(_case_search_match(q))
    queryset = _scope_tat_queryset(queryset, user, 'tat.case.search')
    from core.services.tat_presentation import business_time_enabled
    include_business_time = business_time_enabled()
    return [
        serialize_case_summary(
            case, user, workflow=workflow, include_business_time=include_business_time,
        )
        for case in queryset.order_by('-updated_at')[:25]
    ]


def get_case_detail(group_config, user: dict, case_id: str) -> dict:
    case = TatTrackerCase.objects.get(group_id=str(group_config.group_id), case_id=str(case_id), is_deleted=False)
    if not _tat_scope_allowed(user, 'tat.home.view', case):
        raise ValueError('This TAT case is outside your assigned access scope.')
    from core.services.tat_presentation import business_time_enabled
    detail = serialize_case_detail(
        case, user, workflow=getattr(group_config, 'workflow', None) or {},
        include_business_time=business_time_enabled(),
    )
    credit_assessment_enabled = bool(
        getattr(settings, 'CREDIT_ASSESSMENT_GMAIL_ENABLED', False)
    )
    detail['credit_assessment_enabled'] = credit_assessment_enabled
    if not credit_assessment_enabled:
        detail['credit_assessment'] = None
        detail['can_start_credit_assessment'] = False
        return detail
    # Credit assessment is a bounded domain. TAT exposes only its compact
    # projection so timing and operational routing stay in one workspace.
    try:
        assessment = case.credit_assessment
    except ObjectDoesNotExist:
        assessment = None
    if assessment is not None:
        from credit_assessments.services import serialize_assessment
        detail['credit_assessment'] = serialize_assessment(assessment, user)
    else:
        detail['credit_assessment'] = None
        roles = {str(value or '').upper() for value in (user.get('roles') or [])}
        current = next_action(case)
        detail['can_start_credit_assessment'] = bool(
            {'BRO', 'IT'} & roles
            and current
            and current.key == 'mpesa_to_admin'
        )
    return detail


def record_tat_event(*, selected_bro_user_id=None, **values) -> TatTrackerEvent:
    """Create one native TAT event and its idempotent compliance projection."""
    event = TatTrackerEvent.objects.create(**values)
    from core.services.compliance_audit import record_event

    source = str(event.source or '')
    record_event(
        workflow='tat_tracker',
        action=f'tat.{event.transition_code or event.stage_key or "case.update"}',
        category='workflow_transition' if event.transition_code else 'workflow',
        origin='external_sync' if source == 'sheet_sync' else ('system' if source == 'workflow_transition' and not event.actor_user_id else 'human'),
        subject_type='tat_case',
        subject_id=str(event.case_id),
        customer_reference=str(event.case.case_id),
        actor=event.actor_user,
        authority_user=event.authority_user,
        actor_label=event.actor_name,
        authority_label=_user_label(event.authority_user),
        request_id=event.request_id,
        source_model='TatTrackerEvent',
        source_event_id=str(event.pk),
        deduplication_key=f'tat:TatTrackerEvent:{event.pk}',
        before_values={'value': event.old_value} if event.old_value else {},
        after_values={'value': event.new_value} if event.new_value else {},
        metadata={
            **({'selected_bro_user_id': str(selected_bro_user_id)} if selected_bro_user_id is not None else {}),
            'stage_key': event.stage_key,
            'stage_label': event.stage_label,
            'source': source,
            'transition_code': event.transition_code,
            'from_state': event.from_state,
            'to_state': event.to_state,
            'reason': event.reason,
            'revision_before': event.revision_before,
            'revision_after': event.revision_after,
            'data_mode': event.case.data_mode,
            'pilot_cycle_id': str(event.case.pilot_cycle_id or ''),
            'data_scope_key': event.case.data_scope_key,
        },
        sensitive=bool(event.old_value or event.new_value),
        occurred_at=event.created_at,
    )
    return event


def _user_label(user) -> str:
    return str(user.get_full_name() or user.get_username() or '').strip() if user else ''


def soft_delete_tat_case(
    case: TatTrackerCase,
    *,
    actor_name: str = '',
    actor_telegram_id: str = '',
    actor_role: str = '',
    reason: str = '',
) -> bool:
    """Mark a TAT case as deleted while preserving the case and its events."""
    if case.is_deleted:
        return False
    deleted_at = timezone.now()
    reason = str(reason or 'Deleted from Django admin.').strip()
    case.is_deleted = True
    case.deleted_at = deleted_at
    case.deleted_by = str(actor_name or '').strip()
    case.deletion_reason = reason
    case.last_updated_by = str(actor_name or '').strip()
    case.sync_error = ''
    case.save(update_fields=[
        'is_deleted',
        'deleted_at',
        'deleted_by',
        'deletion_reason',
        'last_updated_by',
        'sync_error',
        'updated_at',
    ])
    record_tat_event(
        case=case,
        group_id=case.group_id,
        actor_name=case.deleted_by,
        actor_telegram_id=str(actor_telegram_id or ''),
        actor_role=str(actor_role or 'DJANGO_ADMIN'),
        stage_key='deleted',
        stage_label='Case Deleted',
        old_value='Active backend record',
        new_value=reason,
        source='admin_correction',
        sheet_name=case.sheet_name,
        row_number=case.row_number,
    )
    return True


def _resolve_create_bro_name(group_config, workflow: dict, user: dict, payload: dict) -> str:
    """Resolve a canonical BRO selection while retaining cached-client input."""
    bro_users = configured_bro_users(
        workflow,
        group_config,
        include_all_scopes=True,
    )
    requested_user_id = str(payload.get('bro_user_id') or '').strip()
    if requested_user_id:
        selected = next((
            item for item in bro_users
            if str(item['id']) == requested_user_id
        ), None)
        if selected is None:
            raise TatCreateValidationError(
                'tat_create_invalid_bro',
                'Select an active TAT BRO from the current list.',
            )
        return str(selected['name']).strip()

    # Cached first-party clients submit the display snapshot only. Keep that
    # contract until their normal cache lifetime has elapsed.
    legacy_name = str(payload.get('bro_name') or '').strip()
    if legacy_name:
        return legacy_name

    # A BRO creator may safely default to self even if an older client omits
    # the field. Other roles must make an explicit assignment.
    creator_user_id = str(user.get('user_id') or '')
    creator = next((
        item for item in bro_users
        if str(item['id']) == creator_user_id
    ), None)
    if creator is not None:
        return str(creator['name']).strip()
    raise TatCreateValidationError(
        'tat_create_invalid_bro',
        'Select a BRO before creating the case.',
    )


@transaction.atomic
def create_case(group_config, user: dict, payload: dict) -> dict:
    _validate_tat_create_payload(payload)
    try:
        product = product_by_key(str(payload.get('product_key') or payload.get('product') or ''))
    except ValueError as exc:
        raise TatCreateValidationError(
            'tat_create_invalid_product', 'Select an available TAT product.',
        ) from exc
    workflow = getattr(group_config, 'workflow', None) or {}
    if product not in _allowed_products(workflow, user):
        raise TatCreateValidationError(
            'tat_create_scope_denied', 'You do not have access to this product.',
        )
    client_name = str(payload.get('client_name') or '').strip().upper()
    national_id = validate_kenyan_national_id(payload.get('national_id'))
    primary_phone = normalize_kenyan_phone(payload.get('primary_phone'))
    branch = _canonical_allowed_branch(
        workflow, user, payload.get('branch'),
    )
    bro_name = _resolve_create_bro_name(group_config, workflow, user, payload)
    try:
        amount = parse_amount(payload.get('amount'))
    except ValueError as exc:
        raise TatCreateValidationError(
            'tat_create_invalid_amount', 'Enter a valid amount.',
        ) from exc
    if not client_name:
        raise TatCreateValidationError(
            'tat_create_client_name_required', 'Client name is required.',
        )
    if not national_id:
        raise TatCreateValidationError(
            'tat_create_invalid_national_id', 'National ID must contain 1 to 9 digits only.',
        )
    if not primary_phone:
        raise TatCreateValidationError(
            'tat_create_invalid_phone', 'Enter a valid Kenyan phone number.',
        )
    if not branch:
        raise TatCreateValidationError(
            'tat_create_invalid_branch', 'Select a valid branch.',
        )
    if not _tat_scope_allowed_for_values(user, 'tat.case.create', branch=branch, product=product.key):
        raise TatCreateValidationError(
            'tat_create_scope_denied',
            'This branch and product combination is outside your assigned access scope.',
        )
    try:
        validate_amount(product, amount)
    except ValueError as exc:
        raise TatCreateValidationError(
            'tat_create_invalid_amount', str(exc),
        ) from exc
    product_version = None
    terms_snapshot = {}
    tat_configuration_snapshot = {}
    configuration_binding_status = TatTrackerCase.CONFIG_LEGACY_ASSUMED
    quote_snapshot = {}
    requirement_evidence = payload.get('product_requirement_evidence') or {}
    custom_values = payload.get('product_custom_values') or {}
    selected_fee_keys = payload.get('product_selected_fee_keys') or []
    if not isinstance(requirement_evidence, dict):
        raise TatCreateValidationError(
            'tat_create_invalid_product_details',
            'Product requirement evidence must be an object.',
        )
    if not isinstance(custom_values, dict):
        raise TatCreateValidationError(
            'tat_create_invalid_product_details', 'Product custom values must be an object.',
        )
    if not isinstance(selected_fee_keys, list):
        raise TatCreateValidationError(
            'tat_create_invalid_product_details', 'Selected product fees must be a list.',
        )
    if product.version_id:
        from core.models import OperationalLocation, ProductVersion
        from core.services.product_catalog import (
            missing_product_requirements, product_is_available, serialize_product_version,
            validate_custom_values,
        )
        product_version = ProductVersion.objects.select_related('product').get(pk=product.version_id)
        from core.services.tat_configuration import (
            product_config_from_snapshot, resolve_tat_configuration,
        )
        tat_configuration_snapshot = resolve_tat_configuration(
            product_version, requested_amount=amount,
        )
        product = product_config_from_snapshot(tat_configuration_snapshot)
        configuration_binding_status = TatTrackerCase.CONFIG_VERSIONED
        branch_record = OperationalLocation.objects.filter(location_type='branch', name__iexact=branch, active=True).first()
        if not product_is_available(product_version.product, branch=branch_record, workflow='tat_tracker', channel='portal'):
            raise TatCreateValidationError(
                'tat_create_invalid_product',
                'This product is not available for the selected branch and channel.',
            )
        missing = missing_product_requirements(
            product_version, workflow='tat_tracker', stage='created', evidence=requirement_evidence,
        )
        if missing:
            raise TatCreateValidationError(
                'tat_create_invalid_product_details',
                'Complete required product evidence: ' + ', '.join(item['label'] for item in missing),
            )
        custom_errors = validate_custom_values(product_version, custom_values, workflow='tat_tracker')
        if custom_errors:
            raise TatCreateValidationError(
                'tat_create_invalid_product_details', next(iter(custom_errors.values())),
            )
        allowed_fees = set(product_version.fees.filter(mandatory=False).values_list('key', flat=True))
        if set(selected_fee_keys) - allowed_fees:
            raise TatCreateValidationError(
                'tat_create_invalid_product_details',
                'One or more selected fees are not available for this product version.',
            )
        terms_snapshot = serialize_product_version(product_version)
        if payload.get('tenor') not in (None, ''):
            from core.services.product_quotes import calculate_product_quote
            try:
                quote_snapshot = calculate_product_quote(
                    product_version, amount=amount, tenor=payload.get('tenor'),
                    optional_fee_keys=selected_fee_keys,
                )
            except ValueError as exc:
                raise TatCreateValidationError(
                    'tat_create_invalid_product_details', str(exc),
                ) from exc
    scope = mode_snapshot(WORKFLOW_TAT, for_update=True)
    expected_mode_version = payload.get('workflow_mode_version')
    if expected_mode_version not in (None, ''):
        try:
            mode_version = int(expected_mode_version)
        except (TypeError, ValueError) as exc:
            raise TatCreateValidationError(
                'outdated_client', 'Refresh the Mini App before creating the case.', status=428,
            ) from exc
        if mode_version != scope.mode_version:
            from core.services.workflow_data_mode import WorkflowModeChanged
            raise WorkflowModeChanged()
    create_request_id = normalize_create_request_id(payload.get('client_request_id') or payload.get('create_request_id') or payload.get('request_id'))
    if create_request_id:
        existing = TatTrackerCase.objects.select_for_update().filter(
            group_id=str(group_config.group_id),
            create_request_id=create_request_id,
            data_scope_key=scope.data_scope_key,
        ).first()
        if existing:
            if existing.is_deleted:
                raise TatCreateValidationError(
                    'conflict_reload',
                    'This submission was previously deleted. Refresh the Mini App before trying again.',
                    status=409,
                )
            from core.services.tat_notifications import synchronize_case_task
            synchronize_case_task(group_config, existing, dispatch_on_commit=False)
            from core.services.tat_update_dispatch import reserve_update_dispatches
            reserve_update_dispatches(group_config, existing, request_id=create_request_id)
            return serialize_case_detail(existing, user, workflow=workflow)
    case_id = next_case_id(group_config, product)
    now = timezone.now()
    stage_target_snapshots = {}
    if product.stages:
        first_stage = product.stages[0]
        target = stage_target_minutes(workflow, product, first_stage)
        if target is not None:
            stage_target_snapshots[first_stage.key] = {
                'target_minutes': str(target),
                'settings_version': int(workflow.get('settings_version') or 1),
                'started_at': now.isoformat(),
            }
    case = TatTrackerCase.objects.create(
        **scope.creation_fields(),
        group_id=str(group_config.group_id), sheet_id=str(group_config.sheet_id or ''),
        sheet_name=tat_projection_sheet_name(group_config),
        create_request_id=create_request_id,
        case_id=case_id, product_key=product.key, product_label=product.label, client_name=client_name,
        product_id=product.product_id, product_version=product_version,
        product_terms_snapshot=terms_snapshot, product_quote_snapshot=quote_snapshot,
        tat_configuration_snapshot=tat_configuration_snapshot,
        configuration_binding_status=configuration_binding_status,
        product_requirement_evidence=requirement_evidence,
        product_custom_values=custom_values,
        product_selected_fee_keys=selected_fee_keys,
        national_id=national_id, primary_phone=primary_phone,
        branch=branch, bro_name=bro_name, amount=amount, stage_values={'created': now.isoformat()},
        stage_target_snapshots=stage_target_snapshots,
        status='Active', current_stage=(product.stages[0].key if product.stages else ''),
        created_by=user.get('name', ''), created_by_telegram_id=user.get('telegram_id', ''), last_updated_by=user.get('name', ''),
    )
    record_tat_event(case=case, group_id=case.group_id, actor_name=user.get('name', ''), actor_telegram_id=user.get('telegram_id', ''), actor_role=','.join(user.get('roles') or []), actor_user_id=user.get('user_id') or None, authority_user_id=user.get('user_id') or None, stage_key='created', stage_label='Case Created', new_value=format_datetime(now), source='mini_app', sheet_name=case.sheet_name)
    from core.services.tat_notifications import synchronize_case_task
    synchronize_case_task(group_config, case, dispatch_on_commit=False)
    if payload.get('_defer_sheet_sync'):
        return serialize_case_detail(case, user, workflow=workflow)
    from core.services.tat_update_dispatch import reserve_update_dispatches
    reserve_update_dispatches(group_config, case, request_id=create_request_id)
    return serialize_case_detail(case, user, workflow=workflow)


def _validate_tat_create_payload(payload: dict) -> None:
    """Reject update-shaped submissions before a new loan case can be made.

    A client can legitimately open more than one TAT loan for the same person,
    so national ID and phone are context signals rather than create blockers.
    The one invariant we can enforce without blocking valid repeat loans is
    that a correction must never be accepted by the create endpoint.
    """
    if any(str(payload.get(key) or '').strip() for key in ('case_id', 'workflow_revision', 'revision')):
        raise TatCreateValidationError(
            'tat_create_invalid_intent',
            'Case corrections must use the existing case update action, not Create new loan case.',
        )
    if payload.get('updates'):
        raise TatCreateValidationError(
            'tat_create_invalid_intent',
            'Case corrections must use the existing case update action, not Create new loan case.',
        )
    intent = str(payload.get('creation_intent') or TAT_CREATE_INTENT_NEW_LOAN).strip().lower()
    if intent != TAT_CREATE_INTENT_NEW_LOAN:
        raise TatCreateValidationError(
            'tat_create_invalid_intent',
            'Only an explicit new-loan submission may create a TAT case.',
        )


def tat_case_identity_context(
    group_config,
    national_id: object = '',
    primary_phone: object = '',
    *,
    user: dict | None = None,
) -> dict[str, Any]:
    """Return exact same-customer TAT context without treating it as a duplicate.

    TAT tracks loans, not a single lifetime customer application. These exact
    matches help a user choose an existing case for a correction while still
    allowing a deliberate additional loan to be created.
    """
    normalized_id = normalize_national_id(national_id)
    normalized_phone = normalize_kenyan_phone(primary_phone)
    query = Q()
    matched_on: list[str] = []
    if normalized_id:
        query |= Q(national_id=normalized_id)
        matched_on.append('National ID')
    if normalized_phone:
        query |= Q(primary_phone=normalized_phone)
        matched_on.append('primary phone')
    if not query.children:
        return {'matches': [], 'matched_on': []}

    cases = operational_tat_cases(TatTrackerCase.objects.filter(
        group_id=str(group_config.group_id), is_deleted=False,
    )).filter(query)
    if user is not None:
        cases = _scope_tat_queryset(cases, user, 'tat.case.create')
    cases = cases.order_by('-updated_at')[:5]
    return {
        'matched_on': matched_on,
        'matches': [
            {
                'case_id': case.case_id,
                'client_name': display_name(case.client_name),
                'product': case.product_label or case.product_key,
                'status': tat_reporting_status(case, workflow=getattr(group_config, 'workflow', None) or {}),
                'current_stage': case.current_stage,
                'updated_at': format_datetime(case.updated_at),
            }
            for case in cases
        ],
    }


def tat_batch_format_message() -> str:
    return TAT_BATCH_FORMAT_TEXT


def process_tat_batch_upload(
    group_config,
    batch_text: str,
    *,
    user_payload: dict,
    telegram_message_id: str,
    sender: str = '',
) -> dict:
    user = staff_user_for_payload(group_config, user_payload, fallback_name=sender)
    if not user.get('authorized'):
        return {
            'status': 'command',
            'reply_text': user.get('reason') or 'Your Telegram account is not configured for the TAT Tracker.',
        }
    if not _tat_has_capability(user, 'tat.batch.upload'):
        return {
            'status': 'command',
            'reply_text': 'Only configured BRO users or roles granted TAT batch-upload access can upload case batches.',
        }

    try:
        rows = parse_tat_batch_rows(batch_text)
    except ValueError as exc:
        return {
            'status': 'command',
            'reply_text': f"{exc}\n\n{TAT_BATCH_FORMAT_TEXT}",
        }
    if not rows:
        return {'status': 'command', 'reply_text': TAT_BATCH_FORMAT_TEXT}

    return process_tat_batch_rows(
        group_config,
        rows,
        user=user,
        telegram_message_id=telegram_message_id,
        sender=sender,
    )


def process_tat_batch_file(
    group_config,
    *,
    filename: str,
    content: bytes,
    user_payload: dict,
    telegram_message_id: str,
    sender: str = '',
) -> dict:
    user = staff_user_for_payload(group_config, user_payload, fallback_name=sender)
    if not user.get('authorized'):
        return {
            'status': 'command',
            'reply_text': user.get('reason') or 'Your Telegram account is not configured for the TAT Tracker.',
        }
    if not _tat_has_capability(user, 'tat.batch.upload'):
        return {
            'status': 'command',
            'reply_text': 'Only configured BRO users or roles granted TAT batch-upload access can upload case batches.',
        }

    try:
        rows = parse_tat_batch_file(filename, content)
    except ValueError as exc:
        return {
            'status': 'command',
            'reply_text': f"{exc}\n\n{TAT_BATCH_FORMAT_TEXT}",
        }
    if not rows:
        return {'status': 'command', 'reply_text': TAT_BATCH_FORMAT_TEXT}

    return process_tat_batch_rows(
        group_config,
        rows,
        user=user,
        telegram_message_id=telegram_message_id,
        sender=sender,
    )


def process_tat_batch_rows(
    group_config,
    rows: list[dict],
    *,
    user: dict,
    telegram_message_id: str,
    sender: str = '',
) -> dict:
    imported = 0
    duplicates = 0
    failed = 0
    errors = []
    case_ids = []
    created_cases = []
    for row in rows:
        payload = dict(row['payload'])
        payload['bro_name'] = user.get('name') or sender or payload.get('bro_name') or ''
        payload['client_request_id'] = f"tat-batch:{group_config.group_id}:{telegram_message_id}:{row['line_number']}"
        payload['_defer_sheet_sync'] = True
        try:
            before_count = TatTrackerCase.objects.filter(group_id=str(group_config.group_id), is_deleted=False).count()
            result = create_case(group_config, user, payload)
            after_count = TatTrackerCase.objects.filter(group_id=str(group_config.group_id), is_deleted=False).count()
        except Exception as exc:
            failed += 1
            errors.append(f"Line {row['line_number']}: {exc}")
            continue

        summary = result.get('summary') or {}
        case_ids.append(summary.get('case_id') or '')
        if after_count == before_count:
            duplicates += 1
        else:
            imported += 1
            case_id = summary.get('case_id') or ''
            if case_id:
                created_cases.append(TatTrackerCase.objects.get(group_id=str(group_config.group_id), case_id=case_id, is_deleted=False))

    sync_result = sync_tat_batch_created_cases(group_config, created_cases)
    if sync_result['failed']:
        errors.extend(sync_result['failed'][:8])

    reply_lines = [
        'TAT batch processed.',
        f'Rows received: {len(rows)}',
        f'Created: {imported}',
        f'Already imported: {duplicates}',
        f'Synced to sheet: {sync_result["synced"]}',
        f'Failed: {failed}',
    ]
    visible_case_ids = [case_id for case_id in case_ids if case_id][:8]
    if visible_case_ids:
        reply_lines.append('Case IDs: ' + ', '.join(visible_case_ids))
    if errors:
        reply_lines.append('')
        reply_lines.append('Issues:')
        reply_lines.extend(errors[:8])

    return {
        'status': 'tat_batch_processed',
        'total': len(rows),
        'created': imported,
        'duplicates': duplicates,
        'failed': failed,
        'errors': errors,
        'case_ids': case_ids,
        'reply_text': '\n'.join(reply_lines),
    }


def parse_tat_batch_file(filename: str, content: bytes) -> list[dict]:
    lower_filename = str(filename or '').lower()
    if lower_filename.endswith('.xlsx'):
        return parse_tat_batch_xlsx(content)
    if lower_filename.endswith('.csv'):
        return parse_tat_batch_csv(decode_tat_batch_csv(content))
    raise ValueError('TAT batch upload only supports .xlsx or .csv files.')


def parse_tat_batch_csv(csv_text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(csv_text))
    return rows_from_tat_batch_dicts(reader, line_offset=1)


def parse_tat_batch_xlsx(content: bytes) -> list[dict]:
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError('Could not read the Excel workbook. Save it as .xlsx and retry.') from exc
    worksheet = workbook.worksheets[0]
    header_row = None
    headers = []
    for row_number, row in enumerate(worksheet.iter_rows(min_row=1, max_row=10, values_only=True), start=1):
        values = [str(value or '').strip() for value in row]
        if required_tat_batch_fields_present(values):
            header_row = row_number
            headers = values
            break
    if not header_row:
        raise ValueError('Excel file is missing required headers: Product, Client Name, National ID, Phone, Branch, Amount.')

    dict_rows = []
    for row_number, row in enumerate(worksheet.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
        if not any(str(value or '').strip() for value in row):
            continue
        values = {
            headers[index]: row[index] if index < len(row) else ''
            for index in range(len(headers))
        }
        values['__line_number'] = row_number
        dict_rows.append(values)
    return rows_from_tat_batch_dicts(dict_rows)


def decode_tat_batch_csv(content: bytes) -> str:
    for encoding in ('utf-8-sig', 'utf-8', 'cp1252'):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError('Could not read the CSV text encoding. Export it as UTF-8 CSV and retry.')


def rows_from_tat_batch_dicts(dict_rows, *, line_offset: int = 0) -> list[dict]:
    rows = []
    for index, row in enumerate(dict_rows, start=1):
        normalized = {normalize_tat_batch_header(key): value for key, value in dict(row or {}).items()}
        line_number = int(normalized.get('line_number') or index + line_offset)
        payload = {
            'product_key': normalize_tat_batch_product(normalized.get('product')),
            'client_name': normalized.get('client_name') or '',
            'national_id': normalized.get('national_id') or '',
            'primary_phone': normalized.get('phone') or '',
            'branch': normalized.get('branch') or '',
            'amount': normalized.get('amount') or '',
        }
        if not any(str(value or '').strip() for value in payload.values()):
            continue
        missing = [
            label
            for key, label in TAT_BATCH_REQUIRED_FIELDS.items()
            if not str(payload.get(key) or '').strip()
        ]
        if missing:
            raise ValueError(f"Line {line_number}: missing required field(s): {', '.join(missing)}.")
        rows.append({'line_number': line_number, 'payload': payload})
    return rows


TAT_BATCH_REQUIRED_FIELDS = {
    'product_key': 'Product',
    'client_name': 'Client Name',
    'national_id': 'National ID',
    'primary_phone': 'Phone',
    'branch': 'Branch',
    'amount': 'Amount',
}


def required_tat_batch_fields_present(headers: list[str]) -> bool:
    normalized = {normalize_tat_batch_header(header) for header in headers}
    return {'product', 'client_name', 'national_id', 'phone', 'branch', 'amount'}.issubset(normalized)


def normalize_tat_batch_header(value: str) -> str:
    key = re.sub(r'[^a-z0-9]+', '_', str(value or '').strip().lower()).strip('_')
    aliases = {
        'product_key': 'product',
        'product_type': 'product',
        'customer_name': 'client_name',
        'name': 'client_name',
        'client': 'client_name',
        'id': 'national_id',
        'id_number': 'national_id',
        'national_id_number': 'national_id',
        'phone_number': 'phone',
        'primary_phone': 'phone',
        'mobile': 'phone',
        'loan_amount': 'amount',
    }
    return aliases.get(key, key)


def parse_tat_batch_rows(batch_text: str) -> list[dict]:
    rows = []
    for line_number, raw_line in enumerate(str(batch_text or '').splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.lower().startswith(('product |', 'product,', 'tat batch upload format')):
            continue
        parts = split_tat_batch_line(line)
        if len(parts) != 6:
            raise ValueError(
                f"Line {line_number}: expected 6 fields: product | client name | national id | phone | branch | amount."
            )
        product, client_name, national_id, phone, branch, amount = parts
        rows.append({
            'line_number': line_number,
            'payload': {
                'product_key': normalize_tat_batch_product(product),
                'client_name': client_name,
                'national_id': national_id,
                'primary_phone': phone,
                'branch': branch,
                'amount': amount,
            },
        })
    return rows


def split_tat_batch_line(line: str) -> list[str]:
    delimiter = '|' if '|' in line else ','
    return [part.strip() for part in line.split(delimiter)]


def normalize_tat_batch_product(value: str) -> str:
    key = str(value or '').strip().lower().replace('-', '_').replace(' ', '_')
    aliases = {
        'microasset': 'micro_asset',
        'micro': 'micro_asset',
        'sme': 'business',
    }
    return aliases.get(key, key)


@guarded_publication
def sync_tat_batch_created_cases(group_config, cases: list[TatTrackerCase]) -> dict:
    result = {'synced': 0, 'failed': []}
    if not cases:
        return result
    cases_by_product: dict[str, list[TatTrackerCase]] = {}
    for case in cases:
        cases_by_product.setdefault(case.product_key, []).append(case)

    for product_key, product_cases in cases_by_product.items():
        product = product_by_key(product_key)
        projection_sheet = tat_projection_sheet_name(group_config)
        service = get_sheets_service(sheet_id=group_config.sheet_id, sheet_name=projection_sheet)
        if not service.is_available():
            error = 'Google Sheets service unavailable.'
            for case in product_cases:
                case.sync_error = error
                case.save(update_fields=['sync_error', 'updated_at'])
                mark_case_events_sync_failed(case, error)
                result['failed'].append(f'{case.case_id}: {error}')
            continue
        sheet = service._sheet
        try:
            headers = cached_tat_sheet_headers(group_config, product, sheet, sheet_name=projection_sheet)
            validate_tracker_identity_headers(headers)
            from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
            columns = NamedColumns(headers)
            existing_case_ids = sheet.col_values(columns.column('Case ID'))
            existing_cases = []
            new_cases = []
            for case in product_cases:
                if existing_case_ids is not None and any(
                    idx >= TAT_TRACKER_DATA_START_ROW
                    and str(value or '').strip() == str(case.case_id).strip()
                    for idx, value in enumerate(existing_case_ids, start=1)
                ):
                    existing_cases.append(case)
                else:
                    new_cases.append(case)

            # A retry may reach this function after Google accepted the
            # append but before Django recorded row numbers. Reconcile those
            # IDs in place instead of appending duplicate rows.
            # Cases with appended staff comments also use the locked, literal
            # notes publisher rather than the legacy USER_ENTERED bulk append.
            comment_case_ids = set(TatTrackerEvent.objects.filter(
                case_id__in=[case.pk for case in new_cases], transition_code='comment.add',
            ).values_list('case_id', flat=True))
            existing_cases.extend(case for case in new_cases if case.pk in comment_case_ids)
            new_cases = [case for case in new_cases if case.pk not in comment_case_ids]
            for case in existing_cases:
                sync_case_to_sheet(group_config, case)
                result['synced'] += 1

            rows = [
                build_tat_sheet_row_data(group_config, case, product_for_case(case), headers)
                for case in new_cases
            ]
            assert_columns_unchanged(sheet, columns, header_row=TAT_TRACKER_HEADER_ROW)
            append_result = append_tat_batch_rows(sheet, rows) if rows else None
            start_row = row_number_from_update_result(append_result)
            now = timezone.now()
            for index, case in enumerate(new_cases):
                if start_row:
                    case.row_number = start_row + index
                    format_tat_sheet_case_row(group_config, sheet, case.row_number,
                                              case, product_for_case(case), headers=headers)
                case.sheet_name = projection_sheet
                case.last_synced_at = now
                case.sync_error = ''
                case.save(update_fields=['row_number', 'sheet_name', 'last_synced_at', 'sync_error', 'updated_at'])
                mark_case_events_synced(case, synced_at=now)
                result['synced'] += 1
        except Exception as exc:
            logger.exception('TAT batch sheet sync failed for product %s', product_key)
            error = str(exc)
            for case in product_cases:
                case.sync_error = error
                case.save(update_fields=['sync_error', 'updated_at'])
                mark_case_events_sync_failed(case, error)
                result['failed'].append(f'{case.case_id}: {error}')
    return result


def append_tat_batch_rows(sheet, rows: list[list[Any]]) -> Any:
    if not rows:
        return None
    if hasattr(sheet, 'append_rows'):
        return sheet.append_rows(rows, value_input_option='USER_ENTERED')
    start_row = next_sheet_row(sheet)
    width = max(len(row) for row in rows)
    sheet.update(
        f'A{start_row}:{column_letter(width)}{start_row + len(rows) - 1}',
        rows,
        value_input_option='USER_ENTERED',
    )
    return {'updates': {'updatedRange': f'A{start_row}:{column_letter(width)}{start_row + len(rows) - 1}'}}


@transaction.atomic
def update_case(
    group_config,
    user: dict,
    case_id: str,
    updates: list[dict],
    *,
    expected_revision: int | None = None,
    expected_mode_version: int | None = None,
    request_id: str = '',
    requirement_evidence: dict | None = None,
    custom_values: dict | None = None,
    selected_fee_keys: list | None = None,
) -> dict:
    """Apply one atomic, revision-checked TAT case mutation.

    Individual field events remain useful evidence, while the receipt event
    below provides one idempotency key and explicit before/after stage state
    for the entire Mini App submission.
    """
    from core.services.workflow_transitions import next_workflow_revision, validate_workflow_revision

    workflow = getattr(group_config, 'workflow', None) or {}
    case = TatTrackerCase.objects.select_for_update().get(group_id=str(group_config.group_id), case_id=str(case_id), is_deleted=False)
    assert_record_writable(case, expected_mode_version=expected_mode_version)
    if not _tat_scope_allowed(user, 'tat.home.view', case):
        raise ValueError('This TAT case is outside your assigned access scope.')
    if request_id and case.events.filter(request_id=str(request_id), source='workflow_transition').exists():
        from core.services.tat_notifications import synchronize_case_task
        synchronize_case_task(group_config, case, dispatch_on_commit=False)
        from core.services.tat_update_dispatch import reserve_update_dispatches
        reserve_update_dispatches(group_config, case, request_id=request_id)
        return serialize_case_detail(case, user, workflow=workflow)
    validate_workflow_revision(case, expected_revision)
    if not updates:
        raise ValueError('No updates were submitted.')
    if requirement_evidence is not None:
        if not isinstance(requirement_evidence, dict):
            raise ValueError('Product requirement evidence must be an object.')
        case.product_requirement_evidence = {
            **(case.product_requirement_evidence or {}), **requirement_evidence,
        }
    if custom_values is not None:
        if not isinstance(custom_values, dict):
            raise ValueError('Product custom values must be an object.')
        case.product_custom_values = {**(case.product_custom_values or {}), **custom_values}
    if selected_fee_keys is not None:
        if not isinstance(selected_fee_keys, list):
            raise ValueError('Selected product fees must be a list.')
        allowed_fees = set(case.product_version.fees.filter(mandatory=False).values_list('key', flat=True)) if case.product_version_id else set()
        if set(selected_fee_keys) - allowed_fees:
            raise ValueError('One or more selected fees are not available for this product version.')
        case.product_selected_fee_keys = list(dict.fromkeys(selected_fee_keys))
    from core.services.product_catalog import missing_product_requirements, validate_custom_values
    custom_errors = validate_custom_values(case.product_version, case.product_custom_values, workflow='tat_tracker')
    if custom_errors:
        raise ValueError(next(iter(custom_errors.values())))
    for item in updates:
        stage_key = str(item.get('field') or '').strip()
        missing = missing_product_requirements(
            case.product_version, workflow='tat_tracker', stage=stage_key,
            evidence=case.product_requirement_evidence,
        )
        if missing:
            raise ValueError('Complete required product evidence: ' + ', '.join(row['label'] for row in missing))
    from_state = str(case.current_stage or '')
    revision_before, revision_after = next_workflow_revision(case)
    correction_dates = []
    for item in updates:
        field = str(item.get('field') or '').strip()
        if not item.get('correction') or field in {'client_name', 'national_id', 'primary_phone', 'branch', 'bro_name', 'bro_user_id', 'amount', 'remarks'}:
            continue
        for raw in ((case.stage_values or {}).get(field), item.get('value')):
            parsed = parse_iso_datetime(raw)
            if parsed:
                correction_dates.append(timezone.localdate(parsed))
    for item in updates:
        apply_update(case, user, item, workflow=workflow)
    if (
        case.configuration_binding_status == TatTrackerCase.CONFIG_VERSIONED
        and (case.stage_values or {}).get('bro_applied') == 'Met'
        and case.final_loan_amount is None
    ):
        raise TatUpdateValidationError(
            'tat_update_final_amount_required',
            'Enter the final loan amount before marking the loan as applied.',
        )
    next_stage = next_action(case)
    case.current_stage = next_stage.key if next_stage else ''
    if next_stage:
        snapshot_stage_target(case, workflow, product_for_case(case), next_stage)
    case.last_updated_by = user.get('name', '')
    case.save(update_fields=['stage_values', 'stage_target_snapshots', 'status', 'remarks', 'current_stage', 'last_updated_by', 'workflow_revision', 'updated_at', 'client_name', 'national_id', 'primary_phone', 'branch', 'bro_name', 'amount', 'final_loan_amount', 'product_requirement_evidence', 'product_custom_values', 'product_selected_fee_keys'])
    record_tat_event(
        case=case,
        group_id=case.group_id,
        actor_name=user.get('name', ''),
        actor_telegram_id=user.get('telegram_id', ''),
        actor_role=','.join(user.get('roles') or []),
        actor_user_id=user.get('user_id') or None,
        authority_user_id=user.get('user_id') or None,
        stage_key='workflow_transition',
        stage_label='Workflow transition' if from_state != case.current_stage else 'Workflow update',
        source='workflow_transition',
        request_id=str(request_id or ''),
        transition_code='tat.stage.advance' if from_state != case.current_stage else 'tat.case.update',
        from_state=from_state,
        to_state=str(case.current_stage or ''),
        revision_before=revision_before,
        revision_after=revision_after,
        sheet_name=case.sheet_name,
        row_number=case.row_number,
    )
    if correction_dates:
        from core.services.tat_reporting import enqueue_metric_rebuild
        enqueue_metric_rebuild(case, revision_after, correction_dates)
    from core.services.tat_notifications import synchronize_case_task
    synchronize_case_task(
        group_config,
        case,
        actor_user=user.get('_canonical_user'),
        dispatch_on_commit=False,
    )
    from core.services.tat_update_dispatch import reserve_update_dispatches
    reserve_update_dispatches(group_config, case, request_id=request_id)
    return serialize_case_detail(case, user, workflow=workflow)


def apply_update(case: TatTrackerCase, user: dict, item: dict, *, workflow: dict | None = None) -> None:
    field = str(item.get('field') or '').strip()
    correction = bool(item.get('correction'))
    if field == 'final_loan_amount':
        product = product_for_case(case)
        stage = stage_by_key(product, 'bro_applied')
        if not stage:
            raise ValueError('This case has no BRO application stage.')
        terminal_stage = terminal_outcome_stage(case, product)
        if terminal_stage and stage_position(product, stage) > stage_position(product, terminal_stage):
            raise TatUpdateValidationError(
                'tat_update_terminal_stage_closed',
                f'This workflow closed at {terminal_stage.label}. Correct that outcome before updating later stages.',
            )
        existing_outcome = bool((case.stage_values or {}).get('bro_applied'))
        downstream_started = later_stages_started(case, stage, product)
        has_correction_authority = can_user_correct_stage(user, case, stage)
        bro_may_adjust = can_user_edit_stage(user, case, stage) and not downstream_started
        allowed = has_correction_authority or (
            bro_may_adjust if correction or existing_outcome else can_user_edit_stage(user, case, stage)
        )
        if not allowed:
            if downstream_started:
                raise TatUpdateValidationError(
                    'tat_update_final_amount_locked',
                    'Later loan-processing work has already started. Ask IT to correct the final loan amount.',
                )
            raise ValueError('Only the responsible BRO or an authorized override may set the final loan amount.')
        new_value = parse_amount(item.get('value'))
        validate_amount(product, new_value)
        old = case.final_loan_amount
        if old == new_value:
            # Composite BRO outcome saves resend the displayed amount. Treat
            # the unchanged value as idempotent so the dropdown may still
            # make a legitimate transition in the same transaction.
            return
        case.final_loan_amount = new_value
        record_tat_event(
            case=case, group_id=case.group_id,
            actor_name=user.get('name', ''),
            actor_telegram_id=user.get('telegram_id', ''),
            actor_role=','.join(user.get('roles') or []),
            actor_user_id=user.get('user_id') or None,
            authority_user_id=user.get('user_id') or None,
            stage_key='final_loan_amount', stage_label='Final loan amount',
            old_value=str(old or ''), new_value=str(new_value),
            source='admin_correction' if correction else 'mini_app',
            sheet_name=case.sheet_name, row_number=case.row_number,
        )
        return
    if field == 'amount':
        raise ValueError('Requested amount is frozen because it determines the TAT workflow path.')
    if field in {'client_name', 'national_id', 'primary_phone', 'branch', 'bro_name', 'bro_user_id'}:
        if not correction:
            raise ValueError('Case detail changes must be submitted as corrections.')
        if not can_user_correct_case_details(user, case):
            raise ValueError(
                'Only a scoped BRO, Business Administrator, IT user, or Superuser '
                'can correct case details.'
            )
        canonical_field = 'bro_name' if field == 'bro_user_id' else field
        old = getattr(case, canonical_field)
        raw_value = str(item.get('value') or '').strip()
        if field == 'client_name':
            new_value = raw_value.upper()
            if not new_value:
                raise ValueError('Client name is required.')
        elif field == 'national_id':
            new_value = validate_kenyan_national_id(raw_value)
            if not new_value:
                raise ValueError('National ID must contain 1 to 9 digits only.')
        elif field == 'primary_phone':
            new_value = normalize_kenyan_phone(raw_value)
            if not new_value:
                raise ValueError('Enter a valid Kenyan phone number.')
        elif field == 'branch':
            new_value = _canonical_allowed_branch(
                workflow or {}, user, raw_value,
            )
            if not new_value:
                raise ValueError('Select a valid branch.')
        elif field in {'bro_name', 'bro_user_id'}:
            roster = configured_bro_users(workflow or {}, include_all_scopes=True)
            matches = [person for person in roster if
                       (str(person['id']) == raw_value if field == 'bro_user_id'
                        else person['name'].casefold() == raw_value.casefold())]
            if len(matches) != 1:
                raise ValueError('Select an active TAT BRO from the current list.')
            new_value = matches[0]['name']
        if str(old or '') == str(new_value or ''):
            raise ValueError(f'{field.replace("_", " ").title()} is already set to that value.')
        setattr(case, canonical_field, new_value)
        stage_key = 'case_details'
        event_label = 'Corrected BRO' if canonical_field == 'bro_name' else f'Corrected {field.replace("_", " ").title()}'
        record_tat_event(
            case=case,
            group_id=case.group_id,
            actor_name=user.get('name', ''),
            actor_telegram_id=user.get('telegram_id', ''),
            actor_role=','.join(user.get('roles') or []),
            actor_user_id=user.get('user_id') or None,
            authority_user_id=user.get('user_id') or None,
            stage_key=stage_key,
            stage_label=event_label,
            old_value=str(old or ''),
            new_value=str(new_value or ''),
            source='admin_correction',
            sheet_name=case.sheet_name,
            row_number=case.row_number,
            selected_bro_user_id=matches[0]['id'] if canonical_field == 'bro_name' else None,
        )
        return
    product = product_for_case(case)
    if field == 'remarks':
        raise TatUpdateValidationError(
            'tat_update_validation_failed',
            'Reopen the case and use Add a remark. Existing remarks cannot be replaced.',
        )
    else:
        stage = stage_by_key(product, field)
        if not stage:
            raise ValueError('Invalid stage submitted.')
        terminal_stage = terminal_outcome_stage(case, product)
        if terminal_stage and stage_position(product, stage) > stage_position(product, terminal_stage):
            raise TatUpdateValidationError(
                'tat_update_terminal_stage_closed',
                f'This workflow closed at {terminal_stage.label}. Correct that outcome before updating later stages.',
            )
        old = case.stage_values.get(stage.key, '')
        if correction:
            if not old:
                raise ValueError(f'{stage.label} has not been completed yet; submit it normally.')
            if not can_user_correct_stage(user, case, stage):
                raise ValueError(f'Your role cannot correct {stage.label}.')
        else:
            if not can_user_edit_stage(user, case, stage):
                raise ValueError(f'Your role cannot update {stage.label}.')
            if not previous_stages_complete(case, stage):
                raise ValueError(f'Complete the previous stage before {stage.label}.')
            if old and stage.kind != 'dropdown':
                raise ValueError(f'{stage.label} is already completed.')
            if old and stage.kind == 'dropdown' and later_stages_started(case, stage, product):
                raise TatUpdateValidationError(
                    'tat_update_stage_locked',
                    'Later loan-processing work has already started. Ask IT to correct this earlier outcome.',
                )
        if stage.kind == 'timestamp':
            if correction:
                parsed = parse_iso_datetime(item.get('value'))
                if not parsed:
                    raise ValueError(f'Enter {stage.label} correction as a valid date and time.')
                validate_stage_correction_timestamp(case, product, stage, parsed)
                value = parsed.isoformat()
                new = format_datetime(parsed)
            else:
                value = timezone.now().isoformat()
                new = format_datetime(timezone.now())
        elif stage.kind == 'dropdown':
            value = str(item.get('value') or '').strip()
            if value not in effective_stage_options(stage):
                raise ValueError(f'Select a valid value for {stage.label}.')
            if value == old:
                raise ValueError(f'{stage.label} is already set to {value}.')
            new = value
        else:
            value = str(item.get('value') or '').strip()
            new = value
        case.stage_values[stage.key] = value
        apply_side_effects(case, product, stage, value)
        stage_key = stage.key
        event_label = stage.label
    event = record_tat_event(case=case, group_id=case.group_id, actor_name=user.get('name', ''), actor_telegram_id=user.get('telegram_id', ''), actor_role=','.join(user.get('roles') or []), actor_user_id=user.get('user_id') or None, authority_user_id=user.get('user_id') or None, stage_key=stage_key, stage_label=(f'{event_label} (Correction)' if correction else event_label), old_value=str(old or ''), new_value=str(new or ''), source=('admin_correction' if correction else 'mini_app'), sheet_name=case.sheet_name, row_number=case.row_number)
    if signatures_enabled() and field != 'remarks' and stage.requires_signature_certificate:
        create_approval_certificate(case, event, user, stage)


def create_approval_certificate(case: TatTrackerCase, event: TatTrackerEvent, user: dict, stage: StageConfig) -> None:
    if not user.get('user_id') or not user.get('signing_national_id') or not user.get('signing_phone_number'):
        raise ValueError('Your Branch Manager signing identity is incomplete. Ask an administrator to add signing details to your User profile.')
    TatTrackerApprovalCertificate.objects.get_or_create(
        event=event,
        defaults={
            'case': case,
            'staff_user_id': user['user_id'],
            'signer_name': user.get('name', ''),
            'signer_telegram_id': user.get('telegram_id', ''),
            'signer_national_id': user.get('signing_national_id', ''),
            'signer_phone_number': user.get('signing_phone_number', ''),
            'signer_email': user.get('signing_email', ''),
            'stage_key': stage.key,
            'external_reference': f'TAT-{case.id}-{stage.key}-v1',
        },
    )


def apply_side_effects(case: TatTrackerCase, product: ProductConfig, stage: StageConfig, value: str) -> None:
    now = timezone.now().isoformat()
    if stage.key == 'bro_applied' and stage_by_key(product, 'sanctions') and case.stage_values.get('sanctions') != 'Met':
        raise ValueError('Sanctions must be marked Met before applying on system.')
    if stage.key == 'disbursement' and case.stage_values.get('register_approved') != 'Approved':
        raise ValueError('Register must be approved before disbursement.')
    if stage.auto_timestamp_key and value:
        case.stage_values.setdefault(stage.auto_timestamp_key, now)
    if stage.key == 'sanctions' and value == 'Not Met' and 'Sanctions Not Met' not in case.remarks:
        case.remarks = f"[{format_datetime(timezone.now())}: Sanctions Not Met - conditions unfulfilled] {case.remarks}".strip()
    if stage.key == 'disbursement':
        case.status = 'Disbursed'
    elif stage.key in TAT_TERMINAL_OUTCOMES:
        # Preserve the exact outcome in stage_values and audit events while
        # exposing one terminal status across all negative workflow exits.
        current_is_terminal = value in TAT_TERMINAL_OUTCOMES[stage.key]
        another_terminal_exists = any(
            candidate.key != stage.key
            and str((case.stage_values or {}).get(candidate.key) or '').strip()
            in TAT_TERMINAL_OUTCOMES.get(candidate.key, ())
            for candidate in product.stages
        )
        if current_is_terminal or another_terminal_exists:
            case.status = 'Declined'
        elif case.status in TAT_NEGATIVE_OUTCOME_STATUSES:
            case.status = 'Active'


def normalize_create_request_id(value: Any) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9_.:-]', '', str(value or '').strip())
    return cleaned[:128]


def next_case_id(group_config, product: ProductConfig) -> str:
    year = timezone.localdate().year
    prefix = f'{product.case_prefix}-{year}'
    sequence, created = TatCaseSequence.objects.select_for_update().get_or_create(
        group_id=str(group_config.group_id),
        product_key=product.key,
        year=year,
        defaults={'next_number': 1},
    )
    if created:
        existing = TatTrackerCase.objects.filter(
            group_id=str(group_config.group_id), case_id__startswith=prefix,
        ).values_list('case_id', flat=True)
        maximum = 0
        for case_id in existing:
            try:
                maximum = max(maximum, int(str(case_id).rsplit('-', 1)[-1]))
            except (TypeError, ValueError):
                continue
        sequence.next_number = maximum + 1
    number = sequence.next_number
    sequence.next_number = number + 1
    sequence.save(update_fields=['next_number', 'updated_at'])
    return f'{prefix}-{number:03d}'


def _tat_google_quota_error(exc: Exception) -> bool:
    text = str(exc or '').lower()
    return any(
        marker in text
        for marker in (
            'resource_exhausted',
            'rate_limit',
            'quota exceeded',
            '429',
            'read requests per minute',
            'write requests per minute',
        )
    )


def _tat_sheet_call(operation, *, description: str):
    """Run one gspread call with bounded quota backoff for repair jobs."""
    max_attempts = max(1, int(getattr(settings, 'GOOGLE_SHEETS_MAX_RETRIES', 4) or 4))
    base_delay = max(0.25, float(getattr(settings, 'TAT_REPAIR_RETRY_BASE_SECONDS', 2) or 2))
    for attempt in range(1, max_attempts + 1):
        try:
            return operation()
        except Exception as exc:
            if not _tat_google_quota_error(exc) or attempt >= max_attempts:
                raise
            delay = min(60.0, base_delay * (2 ** (attempt - 1)))
            logger.warning(
                'TAT Sheet quota/rate limit during %s; retrying in %.1fs (%s/%s): %s',
                description,
                delay,
                attempt,
                max_attempts,
                exc,
            )
            time.sleep(delay)


def _format_tat_sheet_cells(sheet, formats: list[dict[str, Any]], *, case_id: str) -> None:
    """Apply presentation-only TAT formats without affecting canonical values."""
    if not formats:
        return
    try:
        if hasattr(sheet, 'batch_format'):
            sheet.batch_format(formats)
        elif hasattr(sheet, 'format'):
            for item in formats:
                sheet.format(item['range'], item['format'])
    except Exception:
        logger.warning('Could not apply TAT sheet highlighting for %s.', case_id, exc_info=True)


def format_tat_sheet_case_row(group_config, sheet, row: int, case: TatTrackerCase, product: ProductConfig, *, headers=None) -> None:
    """Colour the displayed status and applicable stage cells for one case row.

    The Register is only a projection.  Formatting is deliberately best-effort
    so a cosmetic Google Sheets failure cannot reject a valid workflow update.
    """
    from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
    from core.services.tat_sheet_schema import stage_binding
    headers = headers if headers is not None else sheet.row_values(TAT_TRACKER_HEADER_ROW)
    columns = NamedColumns(headers)
    assert_columns_unchanged(sheet, columns, header_row=TAT_TRACKER_HEADER_ROW)
    now = timezone.now()
    workflow = getattr(group_config, 'workflow', None) or {}
    formats: list[dict[str, Any]] = []
    if headers is not None:
        for column in set(resolve_tat_sheet_columns(product, headers).values()):
            formats.append({'range': f'{column_letter(column)}{int(row)}',
                            'format': {'numberFormat': {'type': 'NUMBER', 'pattern': '0.00'}}})
    # Keep the colour aligned with the value written to the Register.  The
    # reporting projection can derive a different status (for example,
    # ``Stalled`` from elapsed time) but it must not make the Sheet visually
    # claim a status different from the stored cell value.
    status_style = TAT_SHEET_STATUS_FORMATS.get(str(case.status or '').upper())
    if status_style:
        formats.append({
            'range': f'{column_letter(columns.column("Status"))}{int(row)}',
            'format': status_style,
        })
    for stage in product.stages:
        completed = stage.key in (case.stage_values or {}) and case.stage_values.get(stage.key) not in (None, '')
        active = case.current_stage == stage.key and case.status not in TAT_COMPLETED_STATUSES
        stage_style = TAT_SHEET_NEUTRAL_STAGE_FORMAT
        if completed or active:
            minutes = stage_tat_minutes(case, stage, now=now)
            target = stage_target_minutes_for_case(case, workflow, product, stage)
            stage_style = TAT_SHEET_STAGE_FORMATS.get(
                sla_status(minutes, target),
                TAT_SHEET_NEUTRAL_STAGE_FORMAT,
            )
        formats.append({
            'range': f'{column_letter(stage_binding(columns, stage))}{int(row)}',
            'format': stage_style,
        })
    _format_tat_sheet_cells(sheet, formats, case_id=case.case_id)


@guarded_publication
def sync_case_to_sheet(group_config, case: TatTrackerCase) -> bool:
    try:
        return _sync_case_to_sheet_with_lock(group_config, case)
    except Exception as exc:
        # Failure evidence must commit after the publication transaction rolls
        # back; retaining the case lock must not erase existing retry metadata.
        case.sync_error = str(exc)
        case.save(update_fields=['sync_error', 'updated_at'])
        mark_case_events_sync_failed(case, case.sync_error)
        raise


@transaction.atomic
def _sync_case_to_sheet_with_lock(group_config, case: TatTrackerCase) -> bool:
    # Share the comment publisher's lock so a delayed stage dispatch cannot
    # replace newer remarks with the text on its stale case instance.
    latest = TatTrackerCase.objects.select_for_update().get(pk=case.pk)
    case.remarks = latest.remarks
    if not bool(getattr(group_config, 'tat_sheet_projection_enabled', True)):
        if case.sync_error:
            case.sync_error = ''
            case.save(update_fields=['sync_error', 'updated_at'])
        return False
    product = product_for_case(case)
    projection_sheet = tat_projection_sheet_name(group_config)
    service = get_sheets_service(sheet_id=group_config.sheet_id, sheet_name=projection_sheet)
    if not service.is_available():
        case.sync_error = 'Google Sheets service unavailable.'
        case.save(update_fields=['sync_error', 'updated_at'])
        mark_case_events_sync_failed(case, case.sync_error)
        raise RuntimeError(case.sync_error)
    sheet = service._sheet
    try:
        # TAT values are Django-calculated display columns. Keeping them out
        # of sheet formulas avoids delayed spreadsheet recalculation.
        headers = cached_tat_sheet_headers(group_config, product, sheet, sheet_name=projection_sheet)
        validate_tracker_identity_headers(headers)
        from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
        columns = NamedColumns(headers)
        case_id_column = columns.column('Case ID')
        # A configured register contract turns schema drift into a safe,
        # retryable sync failure before a canonical case can be written into
        # the wrong column layout. Legacy tabs remain unchanged until an
        # operator explicitly creates and enables their contract.
        from core.services.sync_governance import assert_registered_schema_before_publish

        assert_registered_schema_before_publish(group_config, projection_sheet, headers)
        # The persisted row number is only a hint: staff can sort or insert
        # rows in Sheets. Resolve the immutable case ID in its named column before
        # writing so a stale row number cannot overwrite another customer.
        case_ids = _tat_sheet_call(lambda: sheet.col_values(case_id_column),
                                   description=f'scan case IDs for {case.case_id}')
        row = resolve_case_sheet_row(sheet, case, case_ids=case_ids)
        existing_row = row <= len(case_ids) and str(case_ids[row - 1] or '').strip() == case.case_id
        values = _tat_sheet_call(
            lambda: sheet.row_values(row),
            description=f'read row {row} for {case.case_id}',
        ) if existing_row else []
        row_data = build_tat_sheet_row_data(group_config, case, product, headers, values)
        assert_columns_unchanged(sheet, columns, header_row=TAT_TRACKER_HEADER_ROW)
        if existing_row:
            updates = [
                {'range': f'{column_letter(index + 1)}{row}', 'values': [[value]]}
                for index, value in enumerate(row_data)
                if index < len(headers) and str(headers[index] or '').strip()
                and value != (values[index] if index < len(values) else '')
            ]
            if updates:
                def write_cells():
                    assert_columns_unchanged(sheet, columns, header_row=TAT_TRACKER_HEADER_ROW)
                    current = sheet.row_values(row)
                    if str(columns.value(current, 'Case ID')).strip() != case.case_id:
                        raise ValueError('The selected Sheet row moved before publication; retry.')
                    from core.services.tat_sheet_schema import REMARK_HEADERS
                    remarks_cell = f'{column_letter(columns.column(*REMARK_HEADERS))}{row}'
                    other_updates = [item for item in updates if item['range'] != remarks_cell]
                    if other_updates:
                        sheet.batch_update(other_updates, value_input_option='USER_ENTERED')
                    remark_updates = [item for item in updates if item['range'] == remarks_cell]
                    if remark_updates:
                        # Staff text is literal, never a spreadsheet formula.
                        sheet.batch_update(remark_updates, value_input_option='RAW')
                _tat_sheet_call(
                    write_cells,
                    description=f'update named cells for {case.case_id}',
                )
        else:
            from core.services.tat_sheet_schema import REMARK_HEADERS
            remarks_column = columns.column(*REMARK_HEADERS)
            append_data = list(row_data)
            # USER_ENTERED remains necessary for stage dates/numbers, but notes
            # must never be interpreted as formulas on the first publication.
            append_data[remarks_column - 1] = ''
            row = append_case_row(sheet, append_data, headers=headers)
            if case.remarks:
                assert_columns_unchanged(sheet, columns, header_row=TAT_TRACKER_HEADER_ROW)
                if str(columns.value(sheet.row_values(row), 'Case ID')).strip() != case.case_id:
                    raise ValueError('The new Sheet row moved before remarks publication; retry.')
                _tat_sheet_call(lambda: sheet.batch_update(
                    [{'range': f'{column_letter(remarks_column)}{row}', 'values': [[case.remarks]]}],
                    value_input_option='RAW',
                ), description=f'publish literal remarks for {case.case_id}')
        format_tat_sheet_case_row(group_config, sheet, row, case, product, headers=headers)
        case.row_number = row
        case.sheet_name = projection_sheet
        synced_at = timezone.now()
        case.last_synced_at = synced_at
        case.sync_error = ''
        case.save(update_fields=['row_number', 'sheet_name', 'last_synced_at', 'sync_error', 'updated_at'])
        mark_case_events_synced(case, synced_at=synced_at)
        if should_sync_secondary_sheets(group_config):
            try:
                sync_case_index(group_config, case)
            except Exception as exc:
                logger.warning('TAT tracker CASE_INDEX sync failed for %s: %s', case.case_id, exc, exc_info=True)
        return True
    except Exception:
        logger.exception('TAT tracker sheet sync failed for %s', case.case_id)
        raise


def mark_case_events_synced(case: TatTrackerCase, *, synced_at=None) -> int:
    """Mark pending events once their resulting case state reaches the primary sheet."""
    return case.events.filter(synced_to_sheet=False).update(
        synced_to_sheet=True,
        synced_at=synced_at or timezone.now(),
        sheet_name=case.sheet_name,
        row_number=case.row_number,
        sync_error='',
    )


def mark_case_events_sync_failed(case: TatTrackerCase, error: str) -> int:
    """Keep pending events retryable and expose the primary-sheet failure reason."""
    return case.events.filter(synced_to_sheet=False).update(sync_error=str(error or 'Sheet sync failed.'))


def build_tat_sheet_row_data(group_config, case: TatTrackerCase, product: ProductConfig,
                            headers: list[Any], existing_values: list[Any] | None = None) -> list[Any]:
    from core.services.tat_sheet_schema import case_row
    return case_row(case, product, headers, existing_values)


def cached_tat_sheet_headers(group_config, product: ProductConfig, sheet, *, sheet_name: str | None = None) -> list[Any]:
    from core.services.sheet_columns import NamedColumns
    headers = sheet.row_values(TAT_TRACKER_HEADER_ROW)
    NamedColumns(headers, sheet_name=sheet_name or product.sheet_name)
    return headers


def resync_tat_tracker_cases(
    group_config,
    *,
    product_key: str = '',
    case_ids: list[str] | None = None,
    dry_run: bool = False,
    limit: int | None = None,
    offset: int = 0,
    include_unlinked: bool = False,
) -> dict[str, object]:
    """Re-write TAT cases from Django, resolving the exact case ID first.

    The normal repair scope remains linked cases only. When ``include_unlinked``
    is explicitly selected, cases with no stored Sheet row are also passed to
    ``sync_case_to_sheet``; that helper searches the named Case ID column and appends only when
    the exact immutable case ID is absent.
    """
    selected_product = str(product_key or '').strip()
    if selected_product and selected_product not in PRODUCTS:
        raise ValueError(f'Unknown TAT product: {selected_product}.')

    selected_case_ids = [str(case_id).strip() for case_id in (case_ids or []) if str(case_id).strip()]
    queryset = operational_tat_cases(
        TatTrackerCase.objects.filter(group_id=str(group_config.group_id), is_deleted=False)
    )
    if selected_product:
        queryset = queryset.filter(product_key=selected_product)
    if selected_case_ids:
        queryset = queryset.filter(case_id__in=selected_case_ids)

    candidate_cases = queryset if include_unlinked else queryset.filter(row_number__gt=0)
    candidate_cases = candidate_cases.order_by('product_key', 'case_id')
    total_candidates = candidate_cases.count()
    selected_offset = max(0, int(offset or 0))
    skipped_unlinked = 0 if include_unlinked else queryset.exclude(row_number__gt=0).count()
    if limit is not None:
        candidate_cases = candidate_cases[selected_offset:selected_offset + max(0, int(limit))]
    elif selected_offset:
        candidate_cases = candidate_cases[selected_offset:]
    candidates = list(candidate_cases)
    result: dict[str, object] = {
        'total_candidates': total_candidates,
        'candidates': len(candidates),
        'synced': 0,
        'skipped_unlinked': skipped_unlinked,
        'failed': [],
        'offset': selected_offset,
        'next_offset': selected_offset + len(candidates) if selected_offset + len(candidates) < total_candidates else None,
    }
    if dry_run:
        return result

    for case in candidates:
        try:
            sync_case_to_sheet(group_config, case)
            result['synced'] = int(result['synced']) + 1
        except Exception as exc:
            logger.exception('TAT repair re-sync failed for %s', case.case_id)
            result['failed'].append({'case_id': case.case_id, 'error': str(exc)})
    return result


def resolve_tat_sheet_columns(product: ProductConfig, headers: list[Any]) -> dict[str, int]:
    from core.services.sheet_columns import NamedColumns
    from core.services.tat_sheet_schema import stage_minute_names
    columns = NamedColumns(headers, sheet_name=product.sheet_name)
    result = {stage.key: columns.column(*stage_minute_names(stage, product)) for stage in product.stages}
    total = columns.column('TAT Minutes', 'Total TAT Minutes', 'Case TAT Minutes', required=False)
    if total:
        result['total_minutes'] = total
    return result


def first_matching_header(headers: dict[str, int], candidates: tuple[str, ...]) -> int | None:
    from core.services.sheet_columns import SheetColumnError
    matches = {headers[normalize_header(name)] for name in candidates if normalize_header(name) in headers}
    if len(matches) > 1:
        raise SheetColumnError('Ambiguous TAT column: ' + ', '.join(candidates))
    return next(iter(matches), None)


def normalize_header(value: Any) -> str:
    return re.sub(r'[^a-z0-9]+', '', str(value or '').strip().lower())


def validate_tracker_identity_headers(headers: list[Any]) -> None:
    from core.services.sheet_columns import NamedColumns
    NamedColumns(headers).bindings({'case_id': ('Case ID',), 'national_id': ('ID NUMBER', 'National ID'),
                                    'phone': ('PHONE NUMBER', 'Primary Phone')})


def append_case_row(sheet, row_data: list[Any], *, headers: list[Any]) -> int:
    from core.services.sheet_columns import NamedColumns, assert_columns_unchanged
    columns = NamedColumns(headers)
    identity = str(columns.value(row_data, 'Case ID')).strip()

    def append_once():
        assert_columns_unchanged(sheet, columns, header_row=TAT_TRACKER_HEADER_ROW)
        matches = [number for number, value in enumerate(sheet.col_values(columns.column('Case ID')), 1)
                   if number >= TAT_TRACKER_DATA_START_ROW and str(value).strip() == identity]
        if len(matches) > 1:
            raise ValueError('Duplicate Case ID rows need review before publication.')
        if matches:
            return {'updatedRange': f'!A{matches[0]}'}
        if hasattr(sheet, 'append_row'):
            return sheet.append_row(row_data, value_input_option='USER_ENTERED')
        return sheet.append_rows([row_data], value_input_option='USER_ENTERED')

    result = _tat_sheet_call(append_once, description='append named TAT case row')
    row = row_number_from_update_result(result)
    if row:
        return row
    matches = [number for number, value in enumerate(sheet.col_values(columns.column('Case ID')), 1)
               if number >= TAT_TRACKER_DATA_START_ROW and str(value).strip() == identity]
    if len(matches) != 1:
        raise ValueError('The appended Case ID could not be verified; retry publication.')
    return matches[0]


def row_number_from_update_result(result: Any) -> int | None:
    if not isinstance(result, dict):
        return None
    updated_range = str((result.get('updates') or {}).get('updatedRange') or result.get('updatedRange') or '')
    match = re.search(r'![A-Z]+(\d+)(?::[A-Z]+(\d+))?$', updated_range)
    if not match:
        return None
    return int(match.group(1))


def signatures_enabled() -> bool:
    return bool(getattr(settings, 'TAT_TRACKER_SIGNATURES_ENABLED', False))


def should_sync_secondary_sheets(group_config) -> bool:
    workflow = getattr(group_config, 'workflow', None) or {}
    if 'sync_secondary_sheets' in workflow:
        return bool(workflow.get('sync_secondary_sheets'))
    return bool(getattr(settings, 'TAT_TRACKER_SYNC_SECONDARY_SHEETS', False))


@guarded_publication
def sync_case_index(group_config, case: TatTrackerCase) -> None:
    from core.services.sheet_columns import NamedColumns, named_updates, assert_columns_unchanged
    service = get_sheets_service(sheet_id=group_config.sheet_id, sheet_name='CASE_INDEX')
    if not service.is_available():
        return
    sheet = service._sheet
    rows = sheet.get_all_values()
    columns = NamedColumns(rows[0], sheet_name='CASE_INDEX')
    matches = [index for index, row in enumerate(rows[1:], start=2)
               if str(columns.value(row, 'Case ID')).strip() == case.case_id]
    if len(matches) > 1:
        raise ValueError('Duplicate Case ID rows in CASE_INDEX need review before publication.')
    target = matches[0] if matches else max(len(rows) + 1, 2)
    values = {
        'Case ID': case.case_id, 'Tracker Sheet': case.sheet_name, 'Row Number': case.row_number or '',
        'Client Name': display_name(case.client_name), 'ID NUMBER': case.national_id,
        'PHONE NUMBER': case.primary_phone, 'Branch': case.branch, 'BRO Name': display_name(case.bro_name),
        'Status': case.status, 'Created At': sheet_datetime(case.stage_values.get('created')),
        'Last Updated At': timezone.localtime(timezone.now()).strftime('%d-%b-%Y %H:%M'),
    }
    assert_columns_unchanged(sheet, columns)
    live_row = sheet.row_values(target)
    if matches and str(columns.value(live_row, 'Case ID')).strip() != case.case_id:
        raise ValueError('The selected CASE_INDEX row moved before publication; retry.')
    if not matches and any(value not in ('', None) for value in live_row):
        raise ValueError('The CASE_INDEX destination changed before publication; retry.')
    sheet.batch_update(named_updates(columns, target, values), value_input_option='USER_ENTERED')


@guarded_publication
@transaction.atomic
def sync_audit_log(group_config, case: TatTrackerCase) -> None:
    from core.services.sheet_columns import NamedColumns, SheetColumnError, append_named_rows
    # Serialize retries for this exact case; a lost provider response must not
    # produce another copy of a durable Django event.
    TatTrackerCase.objects.select_for_update().get(pk=case.pk)
    unsynced = list(case.events.filter(synced_to_sheet=False).order_by('created_at'))
    if not unsynced:
        return
    service = get_sheets_service(sheet_id=group_config.sheet_id, sheet_name='AUDIT LOG')
    if not service.is_available():
        return
    sheet = service._sheet

    def projected_ids():
        values = sheet.get_all_values()
        columns = NamedColumns(values[0] if values else [], sheet_name='AUDIT LOG')
        columns.column('Event ID')
        identities = []
        for row in values[1:]:
            columns.validate_row(row)
            identity = str(columns.value(row, 'Event ID')).strip()
            if identity:
                identities.append(identity)
        if len(identities) != len(set(identities)):
            raise SheetColumnError('Duplicate Event ID rows in AUDIT LOG need review before publication.')
        return set(identities)

    already_present = projected_ids()
    rows = [{
        'Event ID': str(event.pk),
        'Timestamp': timezone.localtime(event.created_at).strftime('%d-%b-%Y %H:%M'),
        'Actor': display_name(event.actor_name), 'Tracker Sheet': case.sheet_name, 'Case ID': case.case_id,
        'Row Number': case.row_number or '', 'Stage': event.stage_label or event.stage_key,
        'New Value': event.new_value, 'Old Value': event.old_value, 'Source': event.source.upper(),
    } for event in unsynced if str(event.pk) not in already_present]
    if rows:
        append_named_rows(sheet, rows)
    if not {str(event.pk) for event in unsynced} <= projected_ids():
        raise SheetColumnError('The appended audit events could not be verified; retry publication.')
    TatTrackerEvent.objects.filter(id__in=[event.id for event in unsynced]).update(
        synced_to_sheet=True, synced_at=timezone.now(), sync_error='')


def calculated_tat_minutes(case: TatTrackerCase, now=None) -> Decimal | None:
    created = parse_iso_datetime((case.stage_values or {}).get('created'))
    if not created:
        return None
    end = overall_tat_end(case, now=now)
    return minutes_between(created, end)


def calculated_business_tat_minutes(case: TatTrackerCase, now=None) -> Decimal | None:
    """Optional business-hours comparison; official TAT is wall-clock time."""
    created = parse_iso_datetime((case.stage_values or {}).get('created'))
    if not created:
        return None
    return business_minutes_between(created, overall_tat_end(case, now=now))


def calculated_tat_hours(case: TatTrackerCase, now=None) -> Decimal | None:
    minutes = calculated_tat_minutes(case, now=now)
    if minutes is None:
        return None
    return (minutes / Decimal('60')).quantize(Decimal('0.01'))


def calculated_tat_days(case: TatTrackerCase, now=None) -> Decimal | None:
    minutes = calculated_tat_minutes(case, now=now)
    if minutes is None:
        return None
    return (minutes / Decimal('1440')).quantize(Decimal('0.01'))


def overall_tat_end(case: TatTrackerCase, now=None):
    values = case.stage_values or {}
    if case.status in TAT_NEGATIVE_OUTCOME_STATUSES:
        terminal_stage = terminal_outcome_stage(case)
        if terminal_stage:
            return stage_completed_at(case, terminal_stage) or case.updated_at
        return parse_iso_datetime(values.get('decision_ts')) or parse_iso_datetime(values.get('decision')) or case.updated_at
    disbursed_at = parse_iso_datetime(values.get('disbursement'))
    if disbursed_at:
        return disbursed_at
    if case.status == 'Disbursed':
        return case.updated_at
    return now or timezone.now()


def minutes_between(start, end) -> Decimal | None:
    if not start or not end:
        return None
    delta = end - start
    seconds = max(Decimal(str(delta.total_seconds())), Decimal('0'))
    return (seconds / Decimal('60')).quantize(Decimal('0.01'))


def seconds_between(start, end) -> int | None:
    if not start or not end:
        return None
    return max(0, int((end - start).total_seconds()))


def calculated_tat_seconds(case: TatTrackerCase, now=None) -> int | None:
    created = parse_iso_datetime((case.stage_values or {}).get('created'))
    if not created:
        return None
    return seconds_between(created, overall_tat_end(case, now=now))


def overall_tat_running(case: TatTrackerCase) -> bool:
    values = case.stage_values or {}
    if not parse_iso_datetime(values.get('created')):
        return False
    return case.status not in TAT_COMPLETED_STATUSES and not bool(
        parse_iso_datetime(values.get('disbursement'))
    )


def stage_tat_minutes(case: TatTrackerCase, stage: StageConfig, now=None) -> Decimal | None:
    product = product_for_case(case)
    previous = previous_stage_timestamp(case, product, stage)
    if not previous:
        return None
    current = stage_completed_at(case, stage)
    if not current and next_action(case) and next_action(case).key == stage.key:
        current = overall_tat_end(case, now=now) if not overall_tat_running(case) else (now or timezone.now())
    return minutes_between(previous, current)


def stage_tat_seconds(case: TatTrackerCase, stage: StageConfig, now=None) -> int | None:
    previous = previous_stage_timestamp(case, product_for_case(case), stage)
    if not previous:
        return None
    current = stage_completed_at(case, stage)
    if not current and next_action(case) and next_action(case).key == stage.key:
        current = overall_tat_end(case, now=now) if not overall_tat_running(case) else (now or timezone.now())
    return seconds_between(previous, current)


def stage_tat_running(case: TatTrackerCase, stage: StageConfig) -> bool:
    if case.status in TAT_COMPLETED_STATUSES or parse_iso_datetime((case.stage_values or {}).get('disbursement')):
        return False
    current = next_action(case)
    return not bool(stage_completed_at(case, stage)) and bool(current and current.key == stage.key)


def stage_business_tat_minutes(case: TatTrackerCase, stage: StageConfig, now=None) -> Decimal | None:
    previous = previous_stage_timestamp(case, product_for_case(case), stage)
    if not previous:
        return None
    current = stage_completed_at(case, stage)
    if not current and next_action(case) and next_action(case).key == stage.key:
        current = overall_tat_end(case, now=now) if not overall_tat_running(case) else (now or timezone.now())
    return business_minutes_between(previous, current)


def previous_stage_timestamp(case: TatTrackerCase, product: ProductConfig, stage: StageConfig):
    previous = parse_iso_datetime((case.stage_values or {}).get('created')) or case.created_at
    for current in product.stages:
        if current.key == stage.key:
            return previous
        value = stage_completed_at(case, current)
        if value:
            previous = value
    return previous


def stage_correction_bounds(
    case: TatTrackerCase,
    product: ProductConfig,
    stage: StageConfig,
    *,
    now=None,
) -> dict:
    """Return the real chronological neighbours for a timestamp correction."""
    current_time = now or timezone.now()
    previous_at = parse_iso_datetime((case.stage_values or {}).get('created')) or case.created_at
    previous_label = 'Case created'
    next_at = None
    next_label = ''
    found_stage = False
    for candidate in product.stages:
        if candidate.key == stage.key:
            found_stage = True
            continue
        completed_at = stage_completed_at(case, candidate)
        if not found_stage:
            if completed_at:
                previous_at = completed_at
                previous_label = candidate.label
            continue
        if completed_at:
            next_at = completed_at
            next_label = candidate.label
            break
    maximum_at = next_at if next_at and next_at < current_time else current_time
    maximum_label = next_label if maximum_at == next_at else 'Current time'
    return {
        'minimum_at': previous_at,
        'minimum_label': previous_label,
        'next_at': next_at,
        'next_label': next_label,
        'maximum_at': maximum_at,
        'maximum_label': maximum_label,
    }


def validate_stage_correction_timestamp(
    case: TatTrackerCase,
    product: ProductConfig,
    stage: StageConfig,
    corrected_at,
    *,
    now=None,
) -> None:
    bounds = stage_correction_bounds(case, product, stage, now=now)
    minimum_at = bounds['minimum_at']
    if minimum_at and corrected_at < minimum_at:
        raise TatUpdateValidationError(
            'tat_correction_before_previous_stage',
            f"{stage.label} cannot be earlier than {bounds['minimum_label']} "
            f"({format_datetime(minimum_at)}).",
        )
    next_at = bounds['next_at']
    if next_at and corrected_at > next_at:
        raise TatUpdateValidationError(
            'tat_correction_after_next_stage',
            f"{stage.label} cannot be later than {bounds['next_label']} "
            f"({format_datetime(next_at)}).",
        )
    current_time = now or timezone.now()
    if corrected_at > current_time:
        raise TatUpdateValidationError(
            'tat_correction_in_future',
            f'{stage.label} cannot be later than the current time.',
        )


def stage_completed_at(case: TatTrackerCase, stage: StageConfig):
    values = case.stage_values or {}
    timestamp = parse_iso_datetime(values.get(stage.auto_timestamp_key)) or parse_iso_datetime(values.get(stage.key))
    if timestamp:
        return timestamp
    if not stage.auto_timestamp_key or not values.get(stage.key) or not case.pk:
        return None
    event = case.events.filter(stage_key=stage.key).order_by('created_at').first()
    return event.created_at if event else None


def tat_targets_for_product(workflow: dict | None, product: ProductConfig) -> dict:
    workflow = workflow or {}
    configured_value = workflow.get('tat_targets_minutes')
    configured = configured_value if isinstance(configured_value, dict) else {}
    product_targets = configured.get(product.key) or configured.get(product.sheet_name) or {}
    defaults = DEFAULT_TAT_TARGETS_MINUTES.get(product.key, {})
    # Once an administrator has saved the target configuration, an omitted
    # total is intentional: it is calculated from the applicable stage
    # targets instead of silently restoring the legacy 14-day default.
    use_defaults = not isinstance(configured_value, dict)
    return {
        'total': product_targets.get('total') if not use_defaults else defaults.get('total'),
        'stages': product_targets.get('stages') or (defaults.get('stages') if use_defaults else {}) or {},
    }



def can_manage_tat_targets(user: dict | None) -> bool:
    """Return whether the staff member may change workflow-wide SLA targets."""
    return _tat_has_capability(user, 'tat.targets.manage')


def _tat_has_capability(user: dict | None, capability: str) -> bool:
    """Use the matrix when present; retain service-level legacy test inputs.

    HTTP callers always receive the explicit ``capabilities`` field from the
    canonical access resolver.  The fallback only preserves existing pure
    service callers that construct a historical ``{'roles': ...}`` payload.
    """
    user = user or {}
    if 'capabilities' in user:
        return capability in set(user.get('capabilities') or [])
    from core.services.workflow_capabilities import capability_definition

    definition = capability_definition('tat_tracker', capability)
    roles = {str(role).strip().upper() for role in user.get('roles') or []}
    return bool(definition and roles.intersection(definition.default_roles))


def _tat_scope_allowed(user: dict | None, capability: str, case: TatTrackerCase | None = None) -> bool:
    if not user:
        return False
    canonical_user = user.get('_canonical_user')
    access = user.get('_access')
    if canonical_user is None or access is None:
        return _tat_has_capability(user, capability)
    from core.services.workflow_access import workflow_access_decision
    return workflow_access_decision(
        canonical_user, 'tat_tracker', capability, access=access, resource=case,
        group_configuration=user.get('_group_configuration'),
    ).allowed


def _tat_scope_allowed_for_values(user: dict | None, capability: str, *, branch: str, product: str) -> bool:
    if not user:
        return False
    canonical_user = user.get('_canonical_user')
    access = user.get('_access')
    if canonical_user is None or access is None:
        return _tat_has_capability(user, capability)
    from core.services.workflow_access import workflow_access_decision
    return workflow_access_decision(
        canonical_user, 'tat_tracker', capability, access=access,
        branch=branch, product=product,
        group_configuration=user.get('_group_configuration'),
    ).allowed


def _scope_tat_queryset(queryset, user: dict, capability: str):
    canonical_user = user.get('_canonical_user')
    access = user.get('_access')
    if canonical_user is None or access is None:
        return queryset
    from core.services.workflow_access import scope_workflow_queryset
    return scope_workflow_queryset(
        queryset, canonical_user, 'tat_tracker', capability, access=access,
        branch_field='branch', product_field='product_key', group_field='group_id',
    )


def tat_target_settings(workflow: dict | None) -> list[dict]:
    """Serialize the configured targets for the administrator Mini App form."""
    settings = []
    for product in configured_products(workflow):
        targets = tat_targets_for_product(workflow, product)
        settings.append({
            'key': product.key,
            'label': product.label,
            'total_minutes': targets.get('total') or '',
            'stages': [
                {
                    'key': stage.key,
                    'label': stage.label,
                    'target_minutes': (targets.get('stages') or {}).get(stage.key) or '',
                }
                for stage in product.stages
            ],
        })
    return settings


def _target_minutes_from_value(value: object, label: str) -> int | None:
    if value in (None, ''):
        return None
    try:
        minutes = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'{label} must be a number of minutes.') from exc
    if minutes < 0 or minutes > Decimal('5256000'):
        raise ValueError(f'{label} must be between 0 and 5,256,000 minutes.')
    if minutes != minutes.to_integral_value():
        raise ValueError(f'{label} must use whole minutes.')
    return int(minutes)

def normalize_tat_target_settings(workflow: dict | None, payload: object) -> dict:
    """Validate Mini App target minutes and store canonical minute values."""
    submitted = payload if isinstance(payload, dict) else {}
    targets: dict[str, dict] = {}
    for product in configured_products(workflow):
        row = submitted.get(product.key) or {}
        if not isinstance(row, dict):
            raise ValueError(f'{product.label} targets are invalid.')
        product_targets: dict[str, object] = {'stages': {}}
        total = _target_minutes_from_value(row.get('total_minutes'), f'{product.label} total target')
        if total is not None:
            product_targets['total'] = total
        submitted_stages = row.get('stages') or {}
        if not isinstance(submitted_stages, dict):
            raise ValueError(f'{product.label} stage targets are invalid.')
        for stage in product.stages:
            minutes = _target_minutes_from_value(
                submitted_stages.get(stage.key),
                f'{product.label}: {stage.label} target',
            )
            if minutes is not None:
                product_targets['stages'][stage.key] = minutes
        if product_targets.get('total') is not None or product_targets['stages']:
            targets[product.key] = {
                key: value for key, value in product_targets.items()
                if key != 'stages' or value
            }
    return targets


def sync_tat_target_settings_to_sheet(group_config, workflow: dict | None) -> dict:
    """Write configured SLA targets to the Apps Script support tab.

    The tab is created on the first IT target save, so formatting does not
    depend on an administrator remembering to run a separate Apps Script setup.
    """
    if not getattr(group_config, 'sheet_id', ''):
        return {'status': 'not_configured'}
    service = get_sheets_service(sheet_id=group_config.sheet_id, sheet_name='TAT TARGETS')
    sheet = service.get_or_create_worksheet('TAT TARGETS', rows=500, cols=4)
    if sheet is None:
        return {'status': 'unavailable'}
    rows = []
    for product in tat_target_settings(workflow):
        if product['total_minutes']:
            rows.append([product['key'], '__total__', product['total_minutes'], str(NEAR_SLA_RATIO)])
        for stage in product['stages']:
            if stage['target_minutes']:
                rows.append([product['key'], stage['key'], stage['target_minutes'], str(NEAR_SLA_RATIO)])
    try:
        from core.services.sheet_columns import NamedColumns, assert_columns_unchanged, named_updates
        names = ['Product Key', 'Stage Key', 'Target Minutes', 'Near Ratio']
        headers = sheet.row_values(1)
        if not any(str(value or '').strip() for value in headers):
            if any(any(str(value or '').strip() for value in row) for row in sheet.get_all_values()):
                raise ValueError('TAT TARGETS contains data but has no column names.')
            sheet.update('A1:D1', [names], value_input_option='RAW')
            headers = names
        columns = NamedColumns(headers, sheet_name='TAT TARGETS')
        columns.bindings({name: (name,) for name in names})
        assert_columns_unchanged(sheet, columns)
        clear_ranges = [f'{column_letter(columns.column(name))}2:{column_letter(columns.column(name))}500' for name in names]
        sheet.batch_clear(clear_ranges)
        payload = [item for number, row in enumerate(rows, start=2)
                   for item in named_updates(columns, number, dict(zip(names, row)))]
        if payload:
            assert_columns_unchanged(sheet, columns)
            sheet.batch_update(payload, value_input_option='USER_ENTERED')
        return {'status': 'synced'}
    except Exception as exc:
        logger.warning('TAT target sheet sync failed for group %s: %s', group_config.group_id, exc)
        return {'status': 'failed'}


def _tat_target_sync_key(group_config, workflow: dict | None) -> str:
    from core.services.external_resilience import payload_digest
    target_digest = payload_digest((workflow or {}).get('tat_targets_minutes') or {})
    return f'tat-target-sheet:{group_config.pk}:{target_digest}'


def tat_target_sheet_sync_health(group_config) -> dict[str, Any]:
    """Return source-of-truth-safe health for the current target mirror."""
    if not getattr(group_config, 'sheet_id', ''):
        return {'status': 'not_configured', 'can_retry': False}
    from core.models import IntegrationOperation
    operation = IntegrationOperation.objects.filter(
        deduplication_key=_tat_target_sync_key(group_config, getattr(group_config, 'workflow', None)),
    ).first()
    if not operation:
        return {'status': 'not_attempted', 'can_retry': True}
    if operation.status == IntegrationOperation.STATUS_SUCCEEDED:
        return {'status': 'synced', 'can_retry': False, 'last_synced_at': operation.completed_at.isoformat() if operation.completed_at else ''}
    now = timezone.now()
    cooldown_end = operation.last_attempt_at + timedelta(seconds=60) if operation.last_attempt_at else now
    if operation.next_retry_at:
        cooldown_end = max(cooldown_end, operation.next_retry_at)
    status = 'in_progress' if operation.status == IntegrationOperation.STATUS_RUNNING else 'pending' if operation.status == IntegrationOperation.STATUS_PENDING else 'failed'
    return {
        'status': status,
        'can_retry': status == 'failed' and cooldown_end <= now,
        'retry_after_seconds': max(0, int((cooldown_end - now).total_seconds())),
        'last_attempted_at': operation.last_attempt_at.isoformat() if operation.last_attempt_at else '',
    }


def sync_tat_target_sheet_mirror(group_config, *, actor=None, force_retry: bool = False) -> dict[str, Any]:
    """Synchronize the read-only target support tab through a durable operation."""
    if not getattr(group_config, 'sheet_id', ''):
        return {'status': 'not_configured', 'can_retry': False}
    from core.models import IntegrationOperation
    from core.services.external_resilience import ExternalOperationError, execute_operation, reserve_operation

    workflow = getattr(group_config, 'workflow', None) or {}
    operation, _ = reserve_operation(
        integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
        operation_type='tat_target_sheet_sync',
        deduplication_key=_tat_target_sync_key(group_config, workflow),
        source_model='core.GroupSheetConfiguration',
        source_id=str(group_config.pk),
        requested_by=actor if getattr(actor, 'pk', None) else None,
        requested_by_label=(actor.get_full_name() or actor.get_username()) if getattr(actor, 'pk', None) else '',
        operation_payload=(workflow.get('tat_targets_minutes') or {}),
        max_attempts=1,
    )
    if force_retry:
        with transaction.atomic():
            # Two retry clicks must not reset a newly claimed live attempt.
            operation = IntegrationOperation.objects.select_for_update().get(pk=operation.pk)
            if operation.status in {IntegrationOperation.STATUS_RETRYABLE, IntegrationOperation.STATUS_DEAD_LETTER}:
                health = tat_target_sheet_sync_health(group_config)
                if not health['can_retry']:
                    return health
                operation.status = IntegrationOperation.STATUS_PENDING
                operation.attempts = 0
                operation.last_error = ''
                operation.last_error_code = ''
                operation.next_retry_at = None
                operation.save(update_fields=['status', 'attempts', 'last_error', 'last_error_code', 'next_retry_at', 'updated_at'])
    try:
        result = execute_operation(
            operation,
            lambda: _sync_tat_target_sheet_or_raise(group_config, workflow),
            attempt_budget=1,
        )
    except ExternalOperationError:
        logger.warning('TAT target sheet mirror needs retry for group %s.', group_config.group_id)
        return tat_target_sheet_sync_health(group_config)
    health = tat_target_sheet_sync_health(group_config)
    if health['status'] == 'synced':
        health['result'] = result or {}
    return health


def _sync_tat_target_sheet_or_raise(group_config, workflow: dict) -> dict:
    result = sync_tat_target_settings_to_sheet(group_config, workflow)
    if result.get('status') != 'synced':
        raise RuntimeError('TAT target sheet is unavailable.')
    return result


def update_tat_target_settings(group_config, user: dict, payload: object) -> dict:
    """Persist administrator-managed SLA targets and refresh the group registry."""
    if not can_manage_tat_targets(user):
        raise ValueError('Only IT staff can change SLA targets.')
    from core.models import GroupSheetConfiguration
    from core.services.group_config import GroupRegistry

    with transaction.atomic():
        config = GroupSheetConfiguration.objects.select_for_update().get(group_id=str(group_config.group_id))
        workflow = dict(config.workflow or {})
        targets = normalize_tat_target_settings(workflow, payload)
        changed = workflow.get('tat_targets_minutes') != targets
        if changed:
            workflow['tat_targets_minutes'] = targets
            config.workflow = workflow
            config.save(update_fields=['workflow', 'updated_at'])
            GroupRegistry.get_instance().reload()
        active_workflow = workflow if changed else config.workflow

    # The database save above is authoritative.  The support tab is a
    # best-effort mirror and is deliberately attempted only after commit so a
    # Sheets outage never rolls back a valid IT target change.
    if changed:
        sync_tat_target_sheet_mirror(GroupSheetConfiguration.objects.get(pk=config.pk))
    config.refresh_from_db(fields=['workflow'])
    return {
        'changed': changed,
        'targets': tat_target_settings(active_workflow),
        'sheet_sync': tat_target_sheet_sync_health(config),
    }
def stage_target_minutes(workflow: dict | None, product: ProductConfig, stage: StageConfig) -> Decimal | None:
    value = (tat_targets_for_product(workflow, product).get('stages') or {}).get(stage.key)
    if value in (None, ''):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def snapshot_stage_target(case: TatTrackerCase, workflow: dict | None, product: ProductConfig, stage: StageConfig) -> None:
    """Freeze the target for a stage at entry rather than revising history."""
    snapshots = dict(case.stage_target_snapshots or {})
    if stage.key in snapshots:
        return
    target = stage_target_minutes(workflow, product, stage)
    if target is None:
        return
    snapshots[stage.key] = {
        'target_minutes': str(target),
        'settings_version': int((workflow or {}).get('settings_version') or 1),
        'started_at': timezone.now().isoformat(),
    }
    case.stage_target_snapshots = snapshots


def stage_target_minutes_for_case(case: TatTrackerCase, workflow: dict | None, product: ProductConfig, stage: StageConfig) -> Decimal | None:
    snapshot = (case.stage_target_snapshots or {}).get(stage.key) or {}
    value = snapshot.get('target_minutes')
    if value not in (None, ''):
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            pass
    return stage_target_minutes(workflow, product, stage)


def total_target_minutes(workflow: dict | None, product: ProductConfig) -> Decimal | None:
    targets = tat_targets_for_product(workflow, product)
    value = targets.get('total')
    if value not in (None, ''):
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None

    stage_total = Decimal('0')
    has_stage_target = False
    for stage in product.stages:
        target = stage_target_minutes(workflow, product, stage)
        if target is None:
            continue
        stage_total += target
        has_stage_target = True
    return stage_total if has_stage_target else None


def total_target_minutes_for_case(
    case: TatTrackerCase,
    workflow: dict | None,
    product: ProductConfig,
) -> Decimal | None:
    """Resolve the overall SLA against the case's frozen loan-cycle stages."""
    targets = tat_targets_for_product(workflow, product)
    value = targets.get('total')
    if value not in (None, ''):
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None

    stage_total = Decimal('0')
    has_stage_target = False
    for stage in product.stages:
        target = stage_target_minutes_for_case(case, workflow, product, stage)
        if target is None:
            continue
        stage_total += target
        has_stage_target = True
    return stage_total if has_stage_target else None


def sla_status(minutes: Decimal | None, target: Decimal | None) -> str:
    if minutes is None or target is None or target <= 0:
        return ''
    if minutes > target:
        return 'over'
    from core.services.tat_presentation import presentation_settings
    near_ratio = Decimal(str(presentation_settings().get('near_target_percent', 80))) / Decimal('100')
    if minutes >= (target * near_ratio):
        return 'near'
    return 'within'


def canonical_tat_status(value: object) -> str:
    """Map legacy workflow values into the four staff-facing TAT statuses."""
    cleaned = str(value or '').strip()
    aliases = {
        'active': 'Active',
        'pending docs': 'Active',
        'stalled': 'Stalled',
        'rejected': 'Declined',
        'declined': 'Declined',
        'deferred': 'Declined',
        'disbursed': 'Disbursed',
    }
    return aliases.get(cleaned.casefold(), cleaned)


def tat_reporting_status(
    case: TatTrackerCase, *, workflow: dict | None = None, now=None,
) -> str:
    """Return the mutually exclusive Active/Stalled/Declined/Disbursed state."""
    canonical = canonical_tat_status(case.status)
    if canonical in {'Declined', 'Disbursed'}:
        return canonical
    if canonical == 'Stalled':
        return 'Stalled'
    stage = next_action(case)
    if not stage:
        return 'Active'
    product = product_for_case(case)
    target = stage_target_minutes_for_case(case, workflow, product, stage)
    elapsed = stage_tat_minutes(case, stage, now=now)
    if target is not None and target > 0 and elapsed is not None and elapsed > target:
        return 'Stalled'
    return 'Active'


def resolve_case_sheet_row(sheet, case: TatTrackerCase, *, case_ids: list[Any] | None = None) -> int:
    """Return the existing case-ID row, or the append position if absent."""
    if case_ids is None:
        from core.services.sheet_columns import read_named_columns
        case_ids = sheet.col_values(read_named_columns(sheet).column('Case ID'))
    matches = [idx for idx, value in enumerate(case_ids, start=1)
               if idx >= TAT_TRACKER_DATA_START_ROW and str(value or '').strip() == case.case_id]
    if len(matches) > 1:
        raise ValueError('Duplicate Case ID rows need review before publication.')
    if matches:
        return matches[0]
    return next_sheet_row(sheet, values=case_ids)

def next_sheet_row(sheet, *, values: list[Any] | None = None) -> int:
    from core.services.sheet_columns import read_named_columns
    values = values if values is not None else sheet.col_values(read_named_columns(sheet).column('Case ID'))
    for idx in range(len(values), TAT_TRACKER_DATA_START_ROW - 1, -1):
        if str(values[idx - 1] or '').strip():
            return idx + 1
    return TAT_TRACKER_DATA_START_ROW


def inspect_tat_sheet_duplicate_case_ids(
    sheet,
    *,
    group_id: str = '',
    data_start_row: int = TAT_TRACKER_DATA_START_ROW,
) -> list[dict[str, Any]]:
    """Report duplicate case-ID rows without changing the sheet.

    The row with the most populated cells is the proposed keeper. A linked
    Django row is used only as a tie-breaker, so a sparse stale copy cannot
    displace a more complete operational record.
    """
    values = sheet.get_all_values()
    grouped: dict[str, list[dict[str, int]]] = {}
    from core.services.sheet_columns import NamedColumns
    columns = NamedColumns(values[TAT_TRACKER_HEADER_ROW - 1])
    for row_number, row in enumerate(values[data_start_row - 1:], start=data_start_row):
        case_id = str(columns.value(row, 'Case ID') or '').strip()
        if not case_id:
            continue
        populated = sum(1 for value in row if str(value or '').strip())
        grouped.setdefault(case_id, []).append({
            'row_number': row_number,
            'populated_cells': populated,
        })

    duplicates = []
    for case_id, rows in grouped.items():
        if len(rows) < 2:
            continue
        canonical = None
        if group_id:
            canonical = operational_tat_cases(TatTrackerCase.objects.filter(
                group_id=str(group_id), case_id=case_id, is_deleted=False,
            )).first()
        canonical_row = int(canonical.row_number or 0) if canonical else 0
        keeper = max(
            rows,
            key=lambda item: (
                item['populated_cells'],
                int(item['row_number'] == canonical_row),
                -item['row_number'],
            ),
        )
        duplicates.append({
            'case_id': case_id,
            'rows': rows,
            'keep_row': keeper['row_number'],
            'delete_rows': [item['row_number'] for item in rows if item['row_number'] != keeper['row_number']],
            'canonical_row': canonical_row or None,
            'linked': bool(canonical),
        })
    return sorted(duplicates, key=lambda item: item['case_id'])


def cleanup_tat_sheet_duplicate_case_ids(
    sheet,
    *,
    group_id: str = '',
    group_configuration=None,
    actor: str = '',
    apply: bool = False,
    include_unlinked: bool = False,
    data_start_row: int = TAT_TRACKER_DATA_START_ROW,
) -> list[dict[str, Any]]:
    """Optionally delete duplicate sheet rows and verify/re-publish survivors.

    ``apply=False`` is deliberately the default because deleting rows in a
    shared Google Sheet is irreversible from Django's perspective. Deletions
    are performed bottom-up, then the live Sheet is read again by immutable
    case ID.  Django row pointers are never derived from assumed row shifts:
    a successful repair must prove one surviving row and re-publish the
    canonical case through the normal safe sync path.
    """
    reports = inspect_tat_sheet_duplicate_case_ids(
        sheet, group_id=group_id, data_start_row=data_start_row,
    )
    if not apply:
        return reports
    if not hasattr(sheet, 'delete_rows'):
        raise RuntimeError('The configured Google Sheet adapter cannot delete duplicate rows.')

    # Delete every extra row globally from the bottom upward. Deleting one
    # duplicate group before another would otherwise shift the second group's
    # recorded row numbers and could remove the wrong customer row.
    actionable = [
        report for report in reports
        if report['linked'] or include_unlinked
    ]
    for report in reports:
        if report not in actionable:
            report['skipped_unlinked'] = True
    all_delete_rows = sorted(
        {row_number for report in actionable for row_number in report['delete_rows']},
        reverse=True,
    )
    for row_number in all_delete_rows:
        from core.services.sheet_columns import read_named_columns, assert_columns_unchanged
        columns = read_named_columns(sheet)
        expected_id = next(report['case_id'] for report in actionable if row_number in report['delete_rows'])
        if str(columns.value(sheet.row_values(row_number), 'Case ID')).strip() != expected_id:
            raise RuntimeError('The Sheet changed before cleanup. No guessed row was deleted.')
        assert_columns_unchanged(sheet, columns)
        sheet.delete_rows(row_number)

    if not hasattr(sheet, 'get_all_values'):
        raise RuntimeError('The configured Google Sheet adapter cannot verify rows after duplicate deletion.')

    verified_rows: dict[str, list[int]] = {}
    try:
        post_delete_values = sheet.get_all_values()
        from core.services.sheet_columns import NamedColumns
        columns = NamedColumns(post_delete_values[TAT_TRACKER_HEADER_ROW - 1])
        for row_number, row in enumerate(post_delete_values[data_start_row - 1:], start=data_start_row):
            case_id = str(columns.value(row, 'Case ID') or '').strip()
            if case_id:
                verified_rows.setdefault(case_id, []).append(row_number)
    except Exception as exc:
        logger.exception('Could not re-read TAT Sheet after duplicate-row cleanup')
        for report in actionable:
            report['verification_status'] = 'failed'
            report['cleanup_error'] = 'The Sheet could not be re-read after deleting duplicate rows.'
        raise RuntimeError('Duplicate rows were deleted but the surviving Sheet rows could not be verified.') from exc

    # Callers that operate a live configured register (Admin/management
    # command) must pass the configuration so a verified survivor is
    # immediately re-published. Keeping this explicit prevents a low-level
    # helper from accidentally selecting an unrelated group configuration.
    resolved_config = group_configuration

    linked_cases: dict[str, TatTrackerCase] = {}
    if group_id:
        linked_cases = {
            case.case_id: case
            for case in operational_tat_cases(TatTrackerCase.objects.filter(
                group_id=str(group_id), is_deleted=False, case_id__in=[item['case_id'] for item in actionable],
            ))
        }

    for report in actionable:
        surviving_rows = verified_rows.get(report['case_id'], [])
        if len(surviving_rows) != 1:
            report['verification_status'] = 'failed'
            report['cleanup_error'] = (
                'Expected exactly one surviving row after cleanup; '
                f'found {len(surviving_rows)}.'
            )
            report['resync_status'] = 'not_attempted'
            continue
        report['surviving_row'] = surviving_rows[0]
        report['verification_status'] = 'verified'
        report['resync_status'] = 'not_applicable'

        case = linked_cases.get(report['case_id'])
        if case is not None:
            with transaction.atomic():
                locked_case = TatTrackerCase.objects.select_for_update().get(pk=case.pk)
                locked_case.row_number = surviving_rows[0]
                locked_case.sync_error = ''
                locked_case.save(update_fields=['row_number', 'sync_error', 'updated_at'])
            case = TatTrackerCase.objects.get(pk=case.pk)
            linked_cases[report['case_id']] = case
            if resolved_config is None:
                report['resync_status'] = 'not_requested'
            else:
                try:
                    sync_case_to_sheet(resolved_config, case)
                    report['resync_status'] = 'synced'
                except Exception:
                    logger.exception('Could not re-publish verified TAT case %s after duplicate cleanup', case.case_id)
                    report['resync_status'] = 'failed'
                    report['cleanup_error'] = 'The surviving row was verified, but re-publication failed. Check the case sync error and server logs.'

    # Keep a local append-only record of an external destructive operation and
    # its verification outcome.  This intentionally records case IDs/rows and
    # status, never the spreadsheet row's customer values.
    try:
        from core.models import LiveSheetRecordChange

        for report in actionable:
            failure = report.get('verification_status') != 'verified' or report.get('resync_status') == 'failed'
            case = linked_cases.get(report['case_id'])
            LiveSheetRecordChange.objects.create(
                group_configuration=resolved_config,
                group_id=str(group_id),
                sheet_id=str(getattr(resolved_config, 'sheet_id', '') or ''),
                sheet_tab=str(getattr(case, 'sheet_name', '') or getattr(resolved_config, 'sheet_name', '') or ''),
                row_number=int(report.get('surviving_row') or report.get('keep_row') or data_start_row),
                record_key=report['case_id'],
                action='delete',
                changed_by=str(actor or ''),
                changes={
                    'operation': 'tat_duplicate_row_cleanup',
                    'removed_rows': report['delete_rows'],
                    'surviving_row': report.get('surviving_row'),
                    'verification_status': report.get('verification_status', ''),
                    'resync_status': report.get('resync_status', ''),
                },
                status='failed' if failure else 'success',
                error=str(report.get('cleanup_error') or ''),
            )
    except Exception:
        # A failed audit write must not incorrectly turn a verified external
        # repair into a failed repair. It remains visible in server logs.
        logger.exception('Could not write duplicate-row cleanup audit evidence')
    return reports


def next_action(case: TatTrackerCase) -> StageConfig | None:
    if case.configuration_binding_status == TatTrackerCase.CONFIG_UNRESOLVED:
        return None
    product = product_for_case(case)
    if case.status in TAT_COMPLETED_STATUSES:
        return None
    for stage in product.stages:
        if not stage_value_is_complete(stage, case.stage_values.get(stage.key)):
            required_role = credit_assessment_required_role(case)
            return replace(stage, role=required_role) if required_role else stage
    return None


def credit_assessment_required_role(case: TatTrackerCase) -> str:
    """Project the bounded assessment owner into canonical TAT routing."""
    if not bool(getattr(settings, 'CREDIT_ASSESSMENT_GMAIL_ENABLED', False)):
        return ''
    try:
        assessment = case.credit_assessment
    except ObjectDoesNotExist:
        return ''
    stage_key = str(case.current_stage or '')
    # The assessment adds the BM authorization sub-gate before the existing
    # Admin verification stage. It refines responsibility without marking a
    # different role's canonical TAT milestone complete.
    if assessment.state == assessment.STATE_DRAFT:
        return 'BRO' if stage_key == 'mpesa_to_admin' else ''
    if assessment.state == assessment.STATE_RETURNED_PRE_ANALYSIS:
        return 'BRO' if stage_key == 'mpesa_verified' else ''
    if assessment.state == assessment.STATE_PENDING_AUTHORIZATION:
        return 'BM' if stage_key == 'mpesa_verified' else ''
    if assessment.state == assessment.STATE_ANALYSIS:
        # While mpesa_verified remains current, its canonical Business Admin
        # owner must complete it. Only the following stage belongs to the CA.
        return 'CA' if stage_key == 'ca_analysis_sent' else ''
    if assessment.state == assessment.STATE_BRO_REVIEW:
        return 'BRO' if stage_key in {'bro_response', 'bm_response', 'bm_tat_request'} else ''
    if assessment.state == assessment.STATE_ANALYST_VALIDATION:
        return 'CA' if stage_key in {'bro_response', 'bm_response', 'bm_tat_request'} else ''
    if assessment.state == assessment.STATE_RETURNED_TO_BRO:
        return 'BRO' if stage_key in {'bm_response', 'bm_tat_request'} else ''
    if assessment.state == assessment.STATE_PENDING_DECISION:
        return 'BM' if stage_key in {'bm_response', 'bm_tat_request'} else ''
    return ''


def can_user_act_on_credit_assessment(user: dict, case: TatTrackerCase) -> bool:
    required_role = credit_assessment_required_role(case)
    if not required_role:
        return False
    roles = {str(value or '').strip().upper() for value in (user.get('roles') or [])}
    if 'IT' not in roles and required_role not in roles:
        return False
    return _tat_scope_allowed(user, 'tat.home.view', case)


def effective_stage_options(stage: StageConfig) -> tuple[str, ...]:
    """Return current outcome policy without rewriting frozen case snapshots."""
    return TAT_STAGE_OUTCOME_OPTIONS.get(stage.key, stage.options)


def stage_value_is_complete(stage: StageConfig, value: Any) -> bool:
    """Keep legacy Pending placeholders from advancing canonical dropdowns."""
    if not value:
        return False
    if stage.kind != 'dropdown':
        return True
    raw = str(value).strip()
    if stage.key in {'minutes_shared', 'bro_applied'} and parse_iso_datetime(raw):
        return True
    return raw in effective_stage_options(stage)


def terminal_outcome_stage(
    case: TatTrackerCase, product: ProductConfig | None = None,
) -> StageConfig | None:
    """Return the first stage whose recorded outcome closes the workflow."""
    product = product or product_for_case(case)
    values = case.stage_values or {}
    for stage in product.stages:
        outcomes = TAT_TERMINAL_OUTCOMES.get(stage.key, ())
        if str(values.get(stage.key) or '').strip() in outcomes:
            return stage
    return None


def stage_position(product: ProductConfig, stage: StageConfig) -> int:
    return next(
        (position for position, candidate in enumerate(product.stages) if candidate.key == stage.key),
        len(product.stages),
    )


def previous_stages_complete(case: TatTrackerCase, stage: StageConfig) -> bool:
    product = product_for_case(case)
    for current in product.stages:
        if current.key == stage.key:
            return True
        if not stage_value_is_complete(current, case.stage_values.get(current.key)):
            return False
        if signatures_enabled() and current.requires_signature_certificate and not case.approval_certificates.filter(stage_key=current.key, status='signed').exists():
            return False
    return True


def later_stages_started(case: TatTrackerCase, stage: StageConfig, product: ProductConfig | None = None) -> bool:
    """Return whether an authoritative stage after ``stage`` already has a value."""
    product = product or product_for_case(case)
    found = False
    for current in product.stages:
        if found and bool((case.stage_values or {}).get(current.key)):
            return True
        if current.key == stage.key:
            found = True
    return False


def can_user_edit_stage(user: dict, case: TatTrackerCase, stage: StageConfig) -> bool:
    # Once the governed assessment exists, its evidence-bound actions own the
    # corresponding TAT milestones. Do not leave a parallel raw timestamp or
    # dropdown that can bypass its approvals and revision checks.
    if (
        stage.key in {'mpesa_to_admin', 'mpesa_verified', 'ca_analysis_sent', 'bro_response', 'bm_response', 'bm_tat_request'}
        and credit_assessment_required_role(case)
    ):
        return False
    return _tat_scope_allowed(user, f'tat.stage.{stage.key}.update', case)


def can_user_correct_stage(user: dict, case: TatTrackerCase, stage: StageConfig) -> bool:
    """Reserve completed-stage correction for scoped IT or Superuser authority."""
    return _tat_scope_allowed(user, 'tat.stage.correct', case)


def can_user_correct_case_details(user: dict, case: TatTrackerCase | None = None) -> bool:
    """Base identity/amount corrections are restricted and audited."""
    return _tat_scope_allowed(user, 'tat.case.correct', case)


@include_record_reference('case')
def serialize_case_summary(
    case: TatTrackerCase, user: dict | None = None, next_stage: StageConfig | None = None,
    workflow: dict | None = None, include_business_time: bool | None = None,
) -> dict:
    if include_business_time is None:
        from core.services.tat_presentation import business_time_enabled
        include_business_time = business_time_enabled()
    next_stage = next_stage or next_action(case)
    unresolved = case.configuration_binding_status == TatTrackerCase.CONFIG_UNRESOLVED
    product = product_by_key(case.product_key) if unresolved else product_for_case(case)
    calculated_at = timezone.now()
    tat_minutes = calculated_tat_minutes(case, now=calculated_at)
    tat_seconds = calculated_tat_seconds(case, now=calculated_at)
    business_minutes = calculated_business_tat_minutes(case, now=calculated_at) if include_business_time else None
    tat_hours = calculated_tat_hours(case, now=calculated_at) if tat_minutes is not None else None
    tat_days = calculated_tat_days(case, now=calculated_at) if tat_minutes is not None else None
    total_target = total_target_minutes_for_case(case, workflow, product)
    certificates = {certificate.stage_key: certificate.status for certificate in case.approval_certificates.all()}
    read_only = unresolved or not is_record_operational(case)
    payload = {'case_id': case.case_id, 'product': case.product_label or product.label, 'product_key': case.product_key, 'client_name': display_name(case.client_name), 'national_id': case.national_id, 'primary_phone': case.primary_phone, 'branch': case.branch, 'bro_name': display_name(case.bro_name), 'amount': str(case.amount or ''), 'requested_amount': str(case.amount or ''), 'final_loan_amount': str(case.final_loan_amount or ''), 'workflow_path': product.workflow_path, 'status': tat_reporting_status(case, workflow=workflow, now=calculated_at), 'current_stage': case.current_stage, 'workflow_revision': int(case.workflow_revision or 1), 'next_stage': next_stage.label if next_stage and not read_only else '', 'next_stage_key': next_stage.key if next_stage and not read_only else '', 'next_stage_role': next_stage.role if next_stage and not read_only else '', 'tat_minutes': str(tat_minutes) if tat_minutes is not None else '', 'wall_clock_minutes': str(tat_minutes) if tat_minutes is not None else '', 'elapsed_seconds': tat_seconds, 'calculated_at': calculated_at.isoformat(), 'server_now': calculated_at.isoformat(), 'running': overall_tat_running(case), 'target_seconds': int(total_target * 60) if total_target is not None else None, 'sla_minutes': str(tat_minutes) if tat_minutes is not None else '', 'tat_hours': str(tat_hours) if tat_hours is not None else '', 'tat_days': str(tat_days) if tat_days is not None else '', 'target_minutes': str(total_target) if total_target is not None else '', 'sla_status': sla_status(tat_minutes, total_target), 'certificate_statuses': certificates, 'updated_at': format_datetime(case.updated_at), 'created_at': format_datetime(case.created_at), 'updated_at_local': format_local_datetime(case.updated_at), 'created_at_local': format_local_datetime(case.created_at), 'updated_at_iso': case.updated_at.isoformat(), 'created_at_iso': case.created_at.isoformat(), 'data_mode': case.data_mode, 'is_pilot': case.data_mode == 'pilot', 'read_only': read_only, 'configuration_binding_status': case.configuration_binding_status, 'configuration_blocker': 'Resolve the legacy product version in TAT Control Center before editing this case.' if unresolved else '', 'pilot_cycle_id': str(case.pilot_cycle_id or '')}
    if include_business_time:
        payload['business_minutes'] = str(business_minutes) if business_minutes is not None else ''
    return payload


def serialize_case_detail(
    case: TatTrackerCase, user: dict, workflow: dict | None = None,
    include_business_time: bool | None = None,
) -> dict:
    from core.services.tat_comments import can_add_remark
    if include_business_time is None:
        from core.services.tat_presentation import business_time_enabled
        include_business_time = business_time_enabled()
    calculated_at = timezone.now()
    unresolved = case.configuration_binding_status == TatTrackerCase.CONFIG_UNRESOLVED
    product = product_by_key(case.product_key) if unresolved else product_for_case(case)
    read_only = unresolved or not is_record_operational(case)
    can_correct_details = (not read_only) and can_user_correct_case_details(user, case)
    fields = []
    terminal_stage = None if unresolved else terminal_outcome_stage(case, product)
    for stage in (() if unresolved else product.stages):
        value = case.stage_values.get(stage.key, '')
        dropdown_change_open = stage.kind == 'dropdown' and not later_stages_started(case, stage, product)
        editable = (
            (not read_only)
            and previous_stages_complete(case, stage)
            and can_user_edit_stage(user, case, stage)
            and (not value or dropdown_change_open)
        )
        tat_minutes = stage_tat_minutes(case, stage, now=calculated_at)
        tat_seconds = stage_tat_seconds(case, stage, now=calculated_at)
        business_minutes = stage_business_tat_minutes(case, stage, now=calculated_at) if include_business_time else None
        target = stage_target_minutes_for_case(case, workflow, product, stage)
        certificate = case.approval_certificates.filter(stage_key=stage.key).first() if stage.requires_signature_certificate else None
        can_correct = bool(value) and can_user_correct_stage(user, case, stage)
        field_payload = {'key': stage.key, 'label': stage.label, 'kind': stage.kind, 'value': display_stage_value(stage, value), 'raw_value': str(value or ''), 'editable': editable, 'can_correct': can_correct, 'options': list(effective_stage_options(stage)), 'role': stage.role, 'locked_reason': '' if editable or can_correct else lock_reason(case, user, stage), 'tat_minutes': str(tat_minutes) if tat_minutes is not None else '', 'wall_clock_minutes': str(tat_minutes) if tat_minutes is not None else '', 'elapsed_seconds': tat_seconds, 'calculated_at': calculated_at.isoformat(), 'running': stage_tat_running(case, stage), 'target_seconds': int(target * 60) if target is not None else None, 'sla_minutes': str(tat_minutes) if tat_minutes is not None else '', 'target_minutes': str(target) if target is not None else '', 'sla_status': sla_status(tat_minutes, target), 'certificate_status': certificate.status if certificate else ''}
        if stage.kind == 'timestamp' and can_correct:
            bounds = stage_correction_bounds(case, product, stage, now=calculated_at)
            field_payload.update({
                'correction_min': bounds['minimum_at'].isoformat() if bounds['minimum_at'] else '',
                'correction_min_label': bounds['minimum_label'],
                'correction_max': bounds['maximum_at'].isoformat() if bounds['maximum_at'] else '',
                'correction_max_label': bounds['maximum_label'],
            })
        if include_business_time:
            field_payload['business_minutes'] = str(business_minutes) if business_minutes is not None else ''
        fields.append(field_payload)
        if terminal_stage and stage.key == terminal_stage.key:
            break
    timeline = tat_case_timeline(case)
    legacy_events = [
        {
            'at': format_datetime(event.created_at),
            'actor': display_name(event.actor_name),
            'stage': event.stage_label,
            'value': event.new_value,
            'source': event.source,
        }
        for event in case.events.order_by('-created_at')[:20]
    ]
    requirements = []
    if case.product_version_id:
        requirements = [
            {
                'key': item.key, 'label': item.label, 'description': item.description,
                'type': item.requirement_type, 'stage': item.enforcement_stage,
                'required': item.required,
                'value': (case.product_requirement_evidence or {}).get(item.key),
            }
            for item in case.product_version.requirements.filter(
                active=True,
            ).filter(Q(workflow='') | Q(workflow='tat_tracker'))
        ]
    return {
        'summary': serialize_case_summary(
            case, user, workflow=workflow, include_business_time=include_business_time,
        ),
        'server_now': calculated_at.isoformat(),
        'business_time_enabled': bool(include_business_time),
        'fields': fields,
        'remarks': case.remarks,
        'can_comment': can_add_remark(user.get('_group_configuration'), user, case),
        'events': legacy_events,
        'timeline': timeline['entries'],
        'escalation': latest_escalation('tat_tracker', str(case.pk)),
        'can_correct_details': can_correct_details,
        'correction_branches': _allowed_branches(workflow or {}, user) if can_correct_details else [],
        'correction_bro_users': configured_bro_users(workflow or {}, include_all_scopes=True) if can_correct_details else [],
        'product_terms': case.product_terms_snapshot,
        'product_quote': case.product_quote_snapshot,
        'product_requirements': requirements,
        'product_custom_attributes': [
            {
                'key': item.key, 'label': item.label, 'type': item.attribute_type,
                'required': item.required, 'help_text': item.help_text,
                'options': item.options, 'value': (case.product_custom_values or {}).get(item.key),
            }
            for item in case.product_version.custom_attributes.all()
            if not item.workflow_visibility or 'tat_tracker' in item.workflow_visibility
        ] if case.product_version_id else [],
        'product_custom_values': case.product_custom_values,
        'product_selected_fee_keys': case.product_selected_fee_keys,
    }


def next_role_alert(group_config, case_data: dict | None) -> dict[str, str]:
    if not case_data:
        return {}
    workflow = getattr(group_config, 'workflow', None) or {}
    if workflow.get('stage_alerts_enabled') is False:
        return {}
    summary = case_data.get('summary') or {}
    next_stage_key = summary.get('next_stage_key') or ''
    if not next_stage_key:
        return {}
    try:
        product = product_by_key(summary.get('product_key') or '')
    except ValueError:
        return {}
    stage = stage_by_key(product, next_stage_key)
    if not stage:
        return {}
    routed_role = str(summary.get('next_stage_role') or stage.role)
    role_label = role_display_name(routed_role)
    return {
        'role': routed_role,
        'role_label': role_label,
        'stage': stage.label,
        'text': (
            "⏰ Action required\n\n"
            f"A TAT task is waiting for {role_label}.\n\n"
            f"Customer: {summary.get('client_name') or 'Not provided'}\n"
            f"Reference: {summary.get('case_id') or 'Not provided'}\n"
            f"Branch: {summary.get('branch') or 'Not provided'}\n"
            f"Next step: {stage.label}\n\n"
            "Open TAT Tracker to review and take action."
        ),
    }


def role_display_name(role: str) -> str:
    labels = {
        'BRO': 'BRO',
        BUSINESS_ADMIN_ROLE: 'Business Admin',
        'CA': 'Credit Analyst',
        'BM': 'Branch Manager',
        'SECRETARY': 'Secretary',
        'CHAIR': 'Chair',
        'LOAN_APPROVER': 'Loan Approver',
        'FINANCE': 'Finance',
        'MANAGEMENT': 'Management',
        'IT': 'IT / Override',
    }
    return labels.get(str(role or '').strip().upper(), str(role or '').strip() or 'Responsible team')


def lock_reason(case: TatTrackerCase, user: dict, stage: StageConfig) -> str:
    if not previous_stages_complete(case, stage):
        return 'Previous stage is not complete.'
    if not can_user_edit_stage(user, case, stage):
        return 'Not assigned to your role.'
    if case.stage_values.get(stage.key) and stage.kind != 'dropdown':
        return 'Already completed.'
    return ''


def public_user(user: dict) -> dict:
    return {
        'name': user.get('name', ''), 'roles': user.get('roles') or [],
        'telegram_id': user.get('telegram_id', ''), 'username': user.get('username', ''),
        'capabilities': user.get('capabilities') or [],
    }


def serialize_product(product: ProductConfig) -> dict:
    payload = {
        'id': product.product_id, 'version_id': product.version_id,
        'key': product.key, 'label': product.label, 'sheet_name': product.sheet_name,
        'min_amount': str(product.min_amount),
        'max_amount': str(product.max_amount) if product.max_amount is not None else '',
    }
    if product.version_id:
        from core.models import ProductVersion
        from core.services.product_catalog import serialize_product_version
        version = ProductVersion.objects.filter(pk=product.version_id).first()
        payload['terms'] = serialize_product_version(version) if version else {}
    else:
        payload['terms'] = {}
    return payload


def _allowed_products(workflow: dict, user: dict) -> list[ProductConfig]:
    products = configured_products(workflow)
    allowed = set(user.get('products') or [])
    upper = {item.upper() for item in allowed}
    if not allowed or 'ALL' in upper or '*' in allowed:
        return products
    return [p for p in products if p.key in allowed or p.sheet_name in allowed]


def _allowed_branches(workflow: dict, user: dict) -> list[str]:
    branches = workflow_branches(workflow)
    allowed = user.get('branches') or []
    upper = {str(item or '').strip().upper() for item in allowed}
    if not allowed or 'ALL' in upper or '*' in allowed:
        return branches
    normalized_allowed = {
        str(item or '').strip().casefold() for item in allowed if str(item or '').strip()
    }
    return [
        branch for branch in branches
        if str(branch or '').strip().casefold() in normalized_allowed
    ]


def _canonical_allowed_branch(workflow: dict, user: dict, value) -> str:
    """Resolve one submitted label to its governed, access-scoped branch name."""
    raw = ' '.join(str(value or '').split())
    if not raw:
        return ''
    allowed = _allowed_branches(workflow, user)
    allowed_lookup = {
        str(branch or '').strip().casefold(): str(branch or '').strip()
        for branch in allowed if str(branch or '').strip()
    }
    from core.services.location_catalog import resolve_location

    canonical = resolve_location(raw, location_type='branch')
    if canonical and canonical.name.casefold() in allowed_lookup:
        # The governed catalogue owns presentation, including capitalization.
        return canonical.name
    return allowed_lookup.get(raw.casefold(), '')


def product_by_key(key: str) -> ProductConfig:
    normalized = str(key or '').strip().lower().replace('-', '_')
    try:
        return _database_product_by_key(normalized)
    except Exception:
        if normalized not in PRODUCTS:
            raise ValueError('Invalid product.')
        return PRODUCTS[normalized]


def product_for_case(case: TatTrackerCase) -> ProductConfig:
    """Return the exact TAT configuration frozen on the case."""
    from core.services.tat_configuration import product_config_for_case
    return product_config_for_case(case)


def stage_by_key(product: ProductConfig, key: str) -> StageConfig | None:
    return next((stage for stage in product.stages if stage.key == key), None)


def parse_amount(value) -> Decimal:
    try:
        return Decimal(str(value or '').replace(',', '').strip())
    except (InvalidOperation, ValueError):
        raise ValueError('Enter a valid amount.')


def validate_amount(product: ProductConfig, amount: Decimal) -> None:
    if amount < product.min_amount:
        raise ValueError(f'{product.label} amount must be at least KES {product.min_amount:,.0f}.')
    if product.max_amount is not None and amount > product.max_amount:
        raise ValueError(f'{product.label} amount must be at most KES {product.max_amount:,.0f}.')


def display_stage_value(stage: StageConfig, value: Any) -> str:
    if not value:
        return ''
    if stage.kind == 'timestamp':
        return format_datetime(parse_iso_datetime(value))
    if stage.kind == 'dropdown':
        return dropdown_display_value(stage, value)
    return str(value)


def sheet_value_for_stage(stage: StageConfig, value: Any) -> str:
    if not value:
        return ''
    if stage.kind == 'timestamp':
        return sheet_datetime(value)
    if stage.kind == 'dropdown':
        return dropdown_display_value(stage, value)
    return str(value)


def dropdown_display_value(stage: StageConfig, value: Any) -> str:
    raw = str(value or '').strip()
    if stage.key == 'minutes_shared' and parse_iso_datetime(raw):
        return 'Yes'
    if stage.key == 'bro_applied' and parse_iso_datetime(raw):
        return 'Met'
    return raw


def parse_iso_datetime(value: Any):
    if hasattr(value, 'isoformat'):
        return value
    try:
        parsed = timezone.datetime.fromisoformat(str(value))
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
        return parsed
    except Exception:
        return None


def sheet_datetime(value: Any) -> str:
    parsed = parse_iso_datetime(value)
    if not parsed:
        return str(value or '')
    return timezone.localtime(parsed).strftime('%d-%b-%Y %H:%M')


def format_datetime(value) -> str:
    if not value:
        return ''
    if isinstance(value, str):
        value = parse_iso_datetime(value)
    if not value:
        return ''
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime('%d-%m-%y %H:%M')


def format_local_datetime(value) -> str:
    if not value:
        return ''
    if isinstance(value, str):
        value = parse_iso_datetime(value)
    if not value:
        return ''
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime('%d-%m-%Y %H:%M')


def tat_hours_formula(product: ProductConfig, row: int, *, headers: list[str]) -> str:
    from core.services.sheet_columns import NamedColumns
    from core.services.tat_sheet_schema import stage_names
    columns = NamedColumns(headers)
    created_col = column_letter(columns.column('Case Created', 'Created'))
    disbursement_stage = stage_by_key(product, 'disbursement')
    if not disbursement_stage:
        return ''
    end_col = column_letter(columns.column(*stage_names(disbursement_stage)))
    return f'=IF(OR(${created_col}{row}="",${end_col}{row}=""),"",ROUND((${end_col}{row}-${created_col}{row})*24,2))'


def tat_days_formula(product: ProductConfig, row: int, *, headers: list[str]) -> str:
    from core.services.sheet_columns import NamedColumns
    hours_col = column_letter(NamedColumns(headers).column('TAT Hours'))
    return f'=IF({hours_col}{row}="","",ROUND({hours_col}{row}/24,2))'
def column_letter(index: int) -> str:
    letters = ''
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _telegram_name(user_payload: dict) -> str:
    parts = [str(user_payload.get('first_name') or '').strip(), str(user_payload.get('last_name') or '').strip()]
    return ' '.join(part for part in parts if part).strip()


def _normalize_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(',') if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []
