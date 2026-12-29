"""
Portal Mini App API views.

Endpoints for the JBL pipeline portal — imported into core/api/views.py.

Authentication: Telegram Mini App initData is passed as X-Telegram-Init-Data header.
Identity is derived from the initData user object (no STAFF sheet lookup).
Scope: records are aggregated only within the authenticated user's workflow,
branch, product, and group grants.
"""
from __future__ import annotations

from core.services.presentation import display_name

from core.services.portal_search import case_search

import json
import hashlib
import logging
import re
import time
import uuid
from functools import wraps
from urllib.parse import parse_qsl, quote

from django.conf import settings
from django.contrib.auth import login
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.signing import BadSignature, TimestampSigner
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils.dateparse import parse_datetime
from django.utils import timezone
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

logger = logging.getLogger(__name__)


# ── Identity helper ───────────────────────────────────────────────────────────

def _portal_init_data_from_request(request) -> str:
    return request.headers.get('X-Telegram-Init-Data', '') or request.POST.get('init_data', '')


def validate_portal_telegram_init_data(init_data: str) -> tuple[bool, str, dict]:
    """Validate Telegram Mini App initData before portal API access."""
    from core.services.telegram_auth import validate_telegram_init_data

    return validate_telegram_init_data(
        init_data,
        require_auth=getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True),
        max_age_seconds=int(getattr(settings, 'PORTAL_WEBAPP_AUTH_MAX_AGE_SECONDS', 86400)),
    )


def portal_auth_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        # A correlation id is assigned at the response boundary. Do not invent
        # a write id here: legacy cached clients must not receive a random key
        # that looks idempotent while their actual retry is not protected.
        request.portal_request_id = ''
        started_at = time.monotonic()
        is_valid, error, payload = validate_portal_telegram_init_data(
            _portal_init_data_from_request(request)
        )
        if not is_valid:
            response = JsonResponse({
                'ok': False,
                'error': error,
                'code': 'authentication_required',
            }, status=403)
            return _finish_portal_response(request, response, started_at)
        request.portal_auth_payload = payload
        if getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True):
            from core.services.telegram_identity import (
                TelegramIdentity, resolve_or_bind_telegram_user, user_access,
            )
            try:
                user = json.loads(payload.get('user') or '{}')
            except (TypeError, ValueError):
                user = {}
            telegram_id = str(user.get('id') or '')
            canonical_user = resolve_or_bind_telegram_user(TelegramIdentity(
                telegram_id=telegram_id,
                username=str(user.get('username') or '').strip().lstrip('@'),
                first_name=str(user.get('first_name') or '').strip(),
                last_name=str(user.get('last_name') or '').strip(),
                payload=user,
            ))
            access = user_access(canonical_user, 'jawabu_portal') if canonical_user else None
            if not (access and access['authorized']):
                account_label = f' (ID {telegram_id})' if telegram_id else ''
                response = JsonResponse({
                    'ok': False,
                    'error': f'Your Telegram account{account_label} is not authorized for the Jawabu Portal.',
                }, status=403)
                return _finish_portal_response(request, response, started_at)
            if access and access['authorized']:
                login(request, canonical_user, backend='core.auth_backends.TelegramMiniAppBackend')
                request.portal_user = canonical_user
                request.portal_access = access
        if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
            from core.services.miniapp_requests import (
                bind_miniapp_request_identity,
                idempotency_error_response,
            )
            try:
                bind_miniapp_request_identity(request, _portal_payload_for_request_identity(request))
            except ValueError as exc:
                return _finish_portal_response(request, idempotency_error_response(exc, request), started_at)
            # Maintenance is a read-only safety mode. A request already inside
            # a view remains allowed to finish; only newly admitted writes are
            # rejected, preventing an IT toggle from splitting a live upload.
            # Filtered reports use POST but only read cases and append access audit.
            report_read = view_func.__name__ in {
                'portal_report_preview', 'portal_curated_report', 'portal_curated_report_export',
                'portal_report_run', 'portal_report_export',
            }
            from portal_legacy.fence import request_blocked
            if not report_read and request_blocked(request, kwargs):
                return _finish_portal_response(request, JsonResponse({'ok': False, 'code': getattr(request, 'portal_cutover_code', 'legacy_cutover_maintenance'), 'error': 'This selection is not yet available for workflow changes.'}, status=503), started_at)
            if not report_read and view_func.__name__ != 'portal_set_maintenance':
                from core.services.portal_maintenance import maintenance_write_blocked

                blocked, message = maintenance_write_blocked()
                if blocked:
                    return _finish_portal_response(request, JsonResponse({
                        'ok': False,
                        'error': message,
                        'code': 'portal_read_only_maintenance',
                    }, status=503), started_at)
        else:
            # Read-only navigation is not an idempotent write, but preserve a
            # valid client correlation ID so browser/Telegram traces remain
            # continuous. Invalid optional read IDs never turn a safe screen
            # load into an error response.
            from core.services.miniapp_requests import validate_request_key
            try:
                request.portal_request_id = validate_request_key(request.headers.get('X-Request-ID', ''))
            except ValueError:
                request.portal_request_id = ''
        try:
            from contextlib import nullcontext
            from portal_legacy.fence import case_write_guard
            guard = case_write_guard(request, kwargs) if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'} and not report_read else nullcontext(False)
            with guard as cutover_blocked:
                if cutover_blocked:
                    code = getattr(request, 'portal_cutover_code', 'legacy_cutover_maintenance')
                    response = JsonResponse({'ok': False, 'code': code,
                        'error': getattr(request, 'portal_cutover_error', 'This selection is not yet available for workflow changes.')},
                        status=409 if code == 'legacy_confirmation_required' else 503)
                else:
                    response = view_func(request, *args, **kwargs)
        except Http404:
            response = JsonResponse({'ok': False, 'code': 'not_found',
                                     'error': 'This record is unavailable. Refresh and try again.'}, status=404)
        except PermissionDenied:
            response = JsonResponse({'ok': False, 'code': 'permission_denied',
                                     'error': 'This action is outside your access scope.'}, status=403)
        except ValidationError:
            response = JsonResponse({'ok': False, 'code': 'invalid_request',
                                     'error': 'Check the submitted values and try again.'}, status=400)
        except Exception as exc:
            logger.exception(
                'Portal request failed: request_id=%s method=%s path=%s',
                request.portal_request_id, request.method, request.path,
            )
            from core.services.miniapp_messages import unexpected_miniapp_error
            response = unexpected_miniapp_error(request, exc, workflow='portal')
            return _finish_portal_response(request, response, started_at)
        return _finish_portal_response(request, response, started_at)
    return wrapper


def _portal_payload_for_request_identity(request) -> dict:
    """Read only the small request identity surface; views still parse bodies."""
    content_type = str(request.content_type or '').lower()
    if 'application/json' in content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
            return payload if isinstance(payload, dict) else {}
        except (UnicodeDecodeError, ValueError):
            return {}
    if 'multipart/' in content_type or 'application/x-www-form-urlencoded' in content_type:
        return request.POST.dict()
    return {}


def _portal_request_data(request) -> dict:
    """Return one normalized Portal payload without mixing POST and body reads.

    Cached Mini Apps still submit form data while current follow-up requests
    submit JSON.  Reusing the identity parser keeps Django from raising
    ``RawPostDataException`` when middleware/authentication already parsed a
    form request before the view examines it.
    """
    return _portal_payload_for_request_identity(request)


def _portal_sender_from_request(request) -> str:
    """Extract a human-readable sender label from validated Telegram initData."""
    payload = getattr(request, 'portal_auth_payload', None)
    if payload is None:
        payload = dict(parse_qsl(_portal_init_data_from_request(request), keep_blank_values=True))
    user_json = payload.get('user', '')
    if not user_json:
        return ''
    try:
        user = json.loads(user_json)
        first = user.get('first_name', '')
        last = user.get('last_name', '')
        username = user.get('username', '')
        if first or last:
            return f"{first} {last}".strip()
        if username:
            return f"@{username}"
        if user.get('id'):
            return f"telegram:{user['id']}"
    except Exception:
        pass
    return ''


def _portal_request_id(request, body: dict | None = None) -> str:
    """Use a real retry key for writes and a separate random correlation id.

    Older cached Mini Apps remain accepted while the setting is false, but no
    longer gain an accidental one-off idempotency key generated by the server.
    """
    from core.services.miniapp_requests import bind_miniapp_request_identity

    body = body or {}
    identity = bind_miniapp_request_identity(request, body)
    if identity.key:
        request.portal_request_id = identity.key
        return identity.key
    if request.method in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        request.portal_request_id = getattr(request, 'portal_request_id', '') or uuid.uuid4().hex
        return ''
    value = getattr(request, 'portal_request_id', '') or uuid.uuid4().hex
    request.portal_request_id = value
    return value


def _portal_workflow_revision(body: dict) -> int:
    """Require the version displayed to the staff member before a write."""
    from core.services.workflow_transitions import parse_expected_revision

    raw = body.get('workflow_revision', body.get('revision'))
    return parse_expected_revision(raw)


def _approval_conditions_from_body(body: dict) -> list[str]:
    """Normalize a compact client payload without accepting arbitrary JSON."""
    raw = body.get('conditions') or []
    if isinstance(raw, str):
        raw = raw.splitlines()
    if not isinstance(raw, list):
        raise ValueError('conditions must be a list of short condition statements.')
    values = [str(value or '').strip() for value in raw if str(value or '').strip()]
    if any(len(value) > 500 for value in values):
        raise ValueError('Each approval condition must be 500 characters or fewer.')
    return values


def _portal_workflow_error(exc):
    """Map integrity failures to safe, actionable Mini App responses."""
    from core.services.workflow_transitions import WorkflowRevisionConflict, WorkflowRevisionRequired

    if isinstance(exc, WorkflowRevisionConflict):
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'code': exc.code,
            'expected_revision': exc.expected,
            'actual_revision': exc.actual,
        }, status=409)
    if isinstance(exc, WorkflowRevisionRequired):
        return JsonResponse({'ok': False, 'error': str(exc), 'code': exc.code}, status=428)
    return None


def _finish_portal_response(request, response, started_at: float):
    """Attach a correlation id to every authenticated portal response.

    The portal has several independently evolved clients. Adding the id at
    this boundary keeps their response shapes compatible while making a
    failed Drive/Sheets operation traceable from the browser to server logs.
    """
    # This boundary also serves denied requests. Never invoke strict write-key
    # validation while formatting a 403/500 response; authenticated writes are
    # bound before their view runs, while all other responses get correlation
    # only.
    identity = getattr(request, 'miniapp_request_identity', None)
    request_id = (
        getattr(request, 'portal_request_id', '')
        or getattr(identity, 'key', '')
        or uuid.uuid4().hex
    )
    request.portal_request_id = request_id
    response['X-Request-ID'] = request_id
    from core.services.miniapp_requests import attach_miniapp_request_metadata
    response = attach_miniapp_request_metadata(request, response)
    from core.services.miniapp_messages import normalize_miniapp_response
    response = normalize_miniapp_response(request, response, workflow="portal")
    elapsed_ms = round((time.monotonic() - started_at) * 1000, 1)
    response['Server-Timing'] = f'portal;dur={elapsed_ms}'
    if isinstance(response, JsonResponse):
        try:
            payload = json.loads(response.content.decode(response.charset or 'utf-8'))
            if isinstance(payload, dict) and 'request_id' not in payload:
                payload['request_id'] = request_id
                response.content = json.dumps(payload, ensure_ascii=False).encode(response.charset or 'utf-8')
        except (TypeError, ValueError, UnicodeDecodeError):
            logger.warning('Could not attach portal request id to JSON response: %s', request_id)
    logger.info(
        'Portal request completed: request_id=%s method=%s path=%s status=%s duration_ms=%s',
        request_id, request.method, request.path, response.status_code, elapsed_ms,
    )
    return response


def _portal_actor_telegram_id(request) -> str:
    profile = getattr(getattr(request, 'portal_user', None), 'staff_profile', None)
    if profile:
        return str(profile.telegram_id)
    payload = getattr(request, 'portal_auth_payload', {})
    try:
        return str(json.loads(payload.get('user') or '{}').get('id') or '')
    except (TypeError, ValueError):
        return ''


def _pagination_window(request, total: int, page_size: int = 30):
    try:
        page = max(1, int(request.GET.get('page', 1)))
    except (ValueError, TypeError):
        page = 1
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start = (page - 1) * page_size
    end = start + page_size
    pagination = {
        'page': page,
        'page_size': page_size,
        'total': total,
        'pages': pages,
        'page_links': _pagination_page_links(page, pages),
    }
    return start, end, pagination


def _pagination_page_links(page: int, pages: int) -> list[int | None]:
    """Return no more than five page buttons with ``None`` as an ellipsis."""
    if pages <= 5:
        return list(range(1, pages + 1))
    if page <= 3:
        return [1, 2, 3, 4, None, pages]
    if page >= pages - 2:
        return [1, None, pages - 3, pages - 2, pages - 1, pages]
    return [1, None, page - 1, page, page + 1, None, pages]


def _paginate_qs(qs, request, page_size: int = 30):
    """Return a paginated slice and pagination metadata."""
    total = qs.count()
    start, end, pagination = _pagination_window(request, total, page_size)
    return list(qs[start:end]), pagination


def _numbered_farmer_cards(
    items,
    pagination,
    *,
    include_detail_metadata: bool = False,
):
    """Serialize one current page with ephemeral, human-facing positions.

    Queue positions are calculated from the active filter/page. They are never
    persisted or used as case, customer, order, or financial identifiers.
    """
    from core.services.jawabu_pipeline import farmer_to_card

    from django.db.models import prefetch_related_objects
    prefetch_related_objects(items, 'homebiogas_action')
    first_position = (int(pagination['page']) - 1) * int(pagination['page_size'])
    cards = []
    for offset, farmer in enumerate(items, start=1):
        card = farmer_to_card(
            farmer,
            include_detail_metadata=include_detail_metadata,
        )
        card['display_number'] = first_position + offset
        cards.append(card)
    return cards


def _paginate_list(items: list, request, page_size: int = 30):
    """Return a paginated slice and pagination metadata for already-built portal payloads."""
    start, end, pagination = _pagination_window(request, len(items), page_size)
    return items[start:end], pagination


def _portal_filter_values(params, key):
    values = params.getlist(key) if hasattr(params, 'getlist') else params.get(key, [])
    if not isinstance(values, (list, tuple)):
        values = [values]
    return list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


def _apply_county_branch_filters(qs, request, *, params=None, capability: str = ''):
    from django.db.models import Q

    params = params if params is not None else request.GET
    for field in ['county', 'branch']:
        values = _portal_filter_values(params, field)
        if values:
            condition = Q(pk__in=[])
            if field == 'county':
                from core.services.portal_report_insights import county_labels
                labels = county_labels([*qs.values_list('county', flat=True).distinct(), *values])
                selected = {labels.get(value, value) for value in values}
                values = [value for value, label in labels.items() if label in selected]
            for value in values:
                condition |= Q(**{f'{field}__iexact': value})
            qs = qs.filter(condition)
    # These are operational dates, not a generic record-updated timestamp:
    # HBG work precedes the JBL visit and each can be constrained separately.
    from datetime import date as _date
    from datetime import datetime as _datetime

    def filter_date(key):
        raw = str(params.get(key) or '').strip()
        if not raw:
            return None
        for parser in (_date.fromisoformat, lambda value: _datetime.strptime(value, '%d-%m-%Y').date()):
            try:
                return parser(raw)
            except ValueError:
                continue
        return None

    hbg_from, hbg_to = filter_date('hbg_visit_date_from'), filter_date('hbg_visit_date_to')
    jbl_from, jbl_to = filter_date('jbl_visit_date_from'), filter_date('jbl_visit_date_to')
    if hbg_from: qs = qs.filter(hbg_visit_date__gte=hbg_from)
    if hbg_to: qs = qs.filter(hbg_visit_date__lte=hbg_to)
    if jbl_from: qs = qs.filter(jbl_visit_date__gte=jbl_from)
    if jbl_to: qs = qs.filter(jbl_visit_date__lte=jbl_to)
    access = getattr(request, 'portal_access', None)
    if capability:
        from core.services.portal_permissions import scope_portal_case_queryset

        qs = scope_portal_case_queryset(
            qs, getattr(request, 'portal_user', None), capability, access=access,
        )
    else:
        staff_branches = [str(value).strip() for value in (access or {}).get('branches', []) if str(value).strip()]
    if not capability and staff_branches:
        # Branch names are operational data and have historically varied in
        # casing.  Enforce the grant scope case-insensitively so a branch
        # user cannot accidentally see an empty queue (or bypass scope via a
        # differently-cased query value).
        branch_scope = Q()
        for staff_branch in staff_branches:
            branch_scope |= Q(branch__iexact=staff_branch)
        qs = qs.filter(branch_scope)
    return qs


def _apply_portal_search(qs, *, params):
    """Apply the allowlisted case search to the complete scoped queryset."""
    from django.db.models import Q

    search = str(params.get('search') or '').strip()
    if not search:
        return qs
    return qs.filter(case_search(search, fields=(
        'national_id', 'primary_phone', 'customer_no', 'county', 'branch', 'order_number', 'invoice_number',
    )))


def _apply_portal_ordering(qs, *, params):
    """Allow only the private workspace's safe alternate ordering."""
    if str(params.get('ordering') or '').strip() == 'newest':
        return qs.order_by('_deposit_held', '-created_at', 'pk') if '_deposit_held' in qs.query.annotations else qs.order_by('-created_at')
    return qs


PORTAL_VIEW_ROLES = {'viewer', 'jbl_officer', 'credit_analyst', 'head_rural', 'operations'}


def _portal_capability_error(request, capability: str, farmer=None):
    """Enforce the editable role matrix plus existing branch scope rules."""
    access = getattr(request, 'portal_access', None)
    if access is None:  # Authentication is intentionally disabled in local/test environments.
        return None
    from core.services.portal_permissions import portal_access_decision

    decision = portal_access_decision(
        request.portal_user, capability, access=access, resource=farmer,
    )
    if not decision.allowed:
        return JsonResponse({'ok': False, 'error': 'You are not authorized for this Jawabu workflow action.'}, status=403)
    from core.services.access_control import record_capability_usage
    record_capability_usage(request.portal_user, 'jawabu_portal', capability)
    return None


def _portal_any_capability_error(request):
    """Allow shared Portal metadata for any user with at least one module."""
    access = getattr(request, 'portal_access', None)
    if access is None:
        return None
    from core.services.workflow_capabilities import effective_capability_keys

    if effective_capability_keys(request.portal_user, 'jawabu_portal', access=access):
        return None
    return JsonResponse({'ok': False, 'error': 'You are not authorized for the Jawabu Portal.'}, status=403)


def _portal_capabilities(request) -> list[str]:
    """Expose the same matrix result to the shell that guards the API."""
    from core.services.workflow_capabilities import capabilities_for_workflow, capabilities_payload

    if getattr(request, 'portal_access', None) is None:
        # Authentication-disabled local/test mode intentionally keeps the
        # complete existing portal usable without manufacturing a staff user.
        return sorted(item.key for item in capabilities_for_workflow('jawabu_portal'))
    return capabilities_payload(
        getattr(request, 'portal_user', None), 'jawabu_portal',
        access=getattr(request, 'portal_access', None),
    )


def _portal_branch_scope_error(request, farmer=None):
    """Apply an AccessGrant branch scope without assuming a screen capability."""
    access = getattr(request, 'portal_access', None)
    if access is None or farmer is None:
        return None
    if getattr(getattr(request, 'portal_user', None), 'is_active', False) and getattr(request.portal_user, 'is_superuser', False):
        return None
    branches = {str(value).strip().casefold() for value in access.get('branches', []) if str(value).strip()}
    if branches and str(farmer.branch or '').strip().casefold() not in branches:
        return JsonResponse({'ok': False, 'error': 'This case is outside your authorized branch scope.'}, status=403)
    return None


def _portal_read_access_error(request, farmer=None, capability='portal.case.read'):
    """Apply matrix and branch guards to read endpoints as well as writes."""
    return _portal_capability_error(request, capability, farmer)


def _portal_role_error(request, allowed_roles: set[str] | str, farmer=None):
    """Compatibility wrapper for old action callers during the portal rollout."""
    if isinstance(allowed_roles, str):
        from core.services.portal_permissions import portal_action_capability

        capability = portal_action_capability(allowed_roles)
        return _portal_capability_error(request, capability, farmer)
    # Pre-matrix readers share the ordinary case read capability.  New routes
    # should pass their explicit ``portal.*`` capability to the helper above.
    return _portal_capability_error(request, 'portal.case.read', farmer)


def _portal_approval_authority_error(request, farmer, gate: str):
    """Apply normal scope checks, then accept a valid temporary delegation."""
    access = getattr(request, 'portal_access', None)
    if access is None:
        return None
    if getattr(getattr(request, 'portal_user', None), 'is_active', False) and getattr(request.portal_user, 'is_superuser', False):
        return None
    from core.services.jawabu_approvals import GATE_CAPABILITIES, approval_authority
    from core.services.portal_permissions import portal_access_decision

    direct = portal_access_decision(
        request.portal_user, GATE_CAPABILITIES[gate], access=access, resource=farmer,
    )
    if direct.allowed:
        return None

    allowed, _role, _delegation = approval_authority(
        user=getattr(request, 'portal_user', None),
        access=access,
        gate=gate,
        farmer=farmer,
    )
    if not allowed:
        return JsonResponse({'ok': False, 'error': 'You are not authorized for this Portal approval gate.'}, status=403)
    # active_delegation() already validates this exact case against the
    # delegation's branch/product scope; applying unrelated flattened grants
    # here would incorrectly reject a valid delegated decision.
    return None


def _portal_order_scope_error(request, order_number: str, capability: str = ''):
    """Check that every application in an order is inside the actor scope."""
    from core.models import JawabuApprovalDelegation, JawabuFarmerMaster

    from requisitions.services import resolve_order
    try:
        batch = resolve_order(order_number)
    except ValueError:
        return JsonResponse({'ok': False, 'error': 'Open the order from Order Details.'}, status=409)
    farmers = JawabuFarmerMaster.objects.filter(pk__in=batch.farmer_ids)
    for farmer in farmers:
        access_error = (
            _portal_capability_error(request, capability, farmer)
            if capability else _portal_branch_scope_error(request, farmer)
        )
        if access_error:
            return access_error
    return None


def _portal_farmers_scope_error(request, farmers, allowed_roles=None, capability: str = ''):
    """Apply branch scope after the caller has checked its capability."""
    for farmer in farmers:
        scope_error = (
            _portal_capability_error(request, capability, farmer)
            if capability else _portal_branch_scope_error(request, farmer)
        )
        if scope_error:
            return scope_error
    return None


def _related_case_scope(request):
    from core.models import JawabuFarmerMaster
    from core.services.portal_permissions import scope_portal_case_queryset
    cases = JawabuFarmerMaster.objects.all()
    access = getattr(request, 'portal_access', None)
    if access is None:
        return cases.none()
    return scope_portal_case_queryset(cases, request.portal_user, 'portal.case.read', access=access)


def _portal_scoped_farmers(farmers, request, capability='portal.batches.view'):
    """Filter loaded cases with the same complete-grant decision as the API."""
    access = getattr(request, 'portal_access', None)
    if access is None:
        return list(farmers)
    if isinstance(farmers, QuerySet):
        from core.services.portal_permissions import scope_portal_case_queryset

        return list(scope_portal_case_queryset(
            farmers, request.portal_user, capability, access=access,
        ))
    from core.services.portal_permissions import portal_access_decision

    return [farmer for farmer in farmers if portal_access_decision(
        request.portal_user, capability, access=access, resource=farmer,
    ).allowed]


def _portal_saved_document_in_scope(request, order_number: str, farmer_ids=None, capability: str = '') -> bool:
    """Return whether a saved artifact belongs entirely to the actor's scope."""
    identifiers = {str(value) for value in (farmer_ids or []) if value}
    if identifiers:
        from core.models import JawabuFarmerMaster

        farmers = JawabuFarmerMaster.objects.filter(id__in=identifiers)
        if capability:
            from core.services.portal_permissions import scope_portal_case_queryset

            # Check the entire retained membership in one scoped query. Loading
            # only branch deferred the other authorization fields and repeated
            # capability/audit queries for every case in a large workbook.
            scoped = scope_portal_case_queryset(
                farmers, getattr(request, 'portal_user', None), capability,
                access=getattr(request, 'portal_access', None),
            )
            return scoped.count() == len(identifiers)
        farmers = list(farmers)
        # Missing members cannot establish the complete document's scope.
        if len(farmers) != len(identifiers):
            return False
        return _portal_farmers_scope_error(request, farmers, capability=capability) is None
    return _portal_order_scope_error(request, order_number, capability=capability) is None


PORTAL_QUEUE_FRAGMENT_CONFIG = {
    'jbl': {'service': 'jbl_visit_queue', 'mode': 'jbl_visit', 'empty_title': 'JBL visit queue is clear', 'empty_sub': 'No farmer matches the current JBL visit filters.'},
    'my_visits': {'service': '', 'mode': '', 'empty_title': 'No submitted JBL visits', 'empty_sub': 'Cases you log after a JBL visit will appear here.'},
    'credit': {'service': 'credit_queue', 'mode': 'credit', 'empty_title': 'Credit queue is clear', 'empty_sub': 'No farmer matches the current credit filters.'},
    'final': {'service': 'final_review_queue', 'mode': 'final_review', 'empty_title': 'Final review queue is clear', 'empty_sub': 'No client matches the current final review filters.'},
    'requisition': {'service': 'requisition_queue', 'mode': 'requisition', 'empty_title': 'No orders to assign', 'empty_sub': 'Approved cases awaiting an order number will appear here.'},
    'deferred': {'service': 'deferred_queue', 'mode': '', 'empty_title': 'No deferred cases', 'empty_sub': 'No deferred or flagged farmers match the current filters.'},
    'all': {'service': 'all_cases', 'mode': '', 'empty_title': 'No farmers found', 'empty_sub': 'Try a different search term or filter.'},
}

PORTAL_QUEUE_CAPABILITIES = {
    'jbl': 'portal.jbl_queue.view',
    'my_visits': 'portal.jbl_followup.view',
    'credit': 'portal.credit_queue.view',
    'final': 'portal.final_review.view',
    'requisition': 'portal.requisition.view',
    'deferred': 'portal.deferred.view',
    'all': 'portal.case.read',
}


def _portal_review_stage(request, params=None) -> str:
    """Keep cached legacy review links on the canonical decision queue."""
    return 'decision'


def _pending_payment_review_map(request=None):
    """Return the newest pending payment document for each selected farmer.

    Payment review is a batch checkpoint, but the review page is case based.
    Keeping this indirection in one helper prevents a farmer from appearing in
    two pending payment batches and makes the review page match the exact
    snapshot that will be approved.
    """
    from core.models import PaymentDocument

    pending = {}
    documents = PaymentDocument.objects.filter(status='pending_review').order_by('-created_at')
    for document in documents:
        if request is not None and not _portal_saved_document_in_scope(
            request, document.order_number, document.farmer_ids,
            capability='portal.final_review.view',
        ):
            continue
        for farmer_id in document.farmer_ids or []:
            pending.setdefault(str(farmer_id), document)
    return pending


def _portal_queue_queryset(queue_key: str, request, *, params=None):
    from core.services import jawabu_pipeline

    config = PORTAL_QUEUE_FRAGMENT_CONFIG.get(queue_key)
    if not config:
        return None, None
    params = params if params is not None else request.GET
    queue_capability = PORTAL_QUEUE_CAPABILITIES.get(queue_key, '')

    if queue_key == 'my_visits':
        # JBL officers need a follow-up view without re-opening the visit
        # queue.  The latest completion event is the durable ownership record;
        # a mutable name/phone/branch must never decide who submitted a visit.
        from django.db.models import Case, IntegerField, OuterRef, Q, Subquery, Value, When
        from core.models import JawabuFarmerMaster, JawabuPipelineEvent

        actor = getattr(request, 'portal_user', None)
        if actor is None:
            return JawabuFarmerMaster.objects.none(), config
        latest_visit = JawabuPipelineEvent.objects.filter(
            farmer_id=OuterRef('pk'), action='jbl_visit_completed',
        ).order_by('-occurred_at', '-created_at')
        qs = JawabuFarmerMaster.objects.filter(
            status='active', jbl_visit_date__isnull=False,
        ).annotate(
            _latest_jbl_visit_actor=Subquery(latest_visit.values('actor_user_id')[:1]),
            _latest_jbl_visit_at=Subquery(latest_visit.values('occurred_at')[:1]),
            # Within equally recent visits, surface cases with the most
            # downstream work remaining before already ordered/invoiced work.
            _followup_lifecycle_order=Case(
                When(Q(credit_decision__isnull=True) | Q(credit_decision=''), then=Value(0)),
                When(Q(final_decision__isnull=True) | Q(final_decision=''), then=Value(1)),
                When(Q(order_number__isnull=True) | Q(order_number=''), then=Value(2)),
                When(Q(invoice_number__isnull=True) | Q(invoice_number=''), then=Value(3)),
                default=Value(4), output_field=IntegerField(),
            ),
        ).filter(
            _latest_jbl_visit_actor=actor.pk,
        )
        qs = _apply_county_branch_filters(qs, request, params=params, capability=queue_capability)
        qs = qs.order_by('-_latest_jbl_visit_at', '_followup_lifecycle_order', '-updated_at', '-pk')
    elif queue_key == 'all':
        qs = jawabu_pipeline.all_cases(
            search=params.get('search', '').strip(),
            status=_portal_filter_values(params, 'status'),
        )
        qs = _apply_county_branch_filters(qs, request, params=params, capability=queue_capability)
    elif queue_key == 'deferred':
        qs = jawabu_pipeline.deferred_queue(status=_portal_filter_values(params, 'status'))
        qs = _apply_county_branch_filters(qs, request, params=params, capability=queue_capability)
    else:
        if queue_key == 'final':
            qs = jawabu_pipeline.final_review_queue()
        else:
            service = getattr(jawabu_pipeline, config['service'])
            qs = service(params.get('search', '').strip(), status=_portal_filter_values(params, 'status')) if queue_key == 'jbl' else service()
        qs = _apply_county_branch_filters(qs, request, params=params, capability=queue_capability)
    if queue_key == 'jbl' and params.get('fca'):
        from .portal_fca_views import get_fca
        plan, _, _ = get_fca(request, params['fca'])
        qs = qs.filter(pk__in=[r['case_id'] for r in plan.rows if r['kind'] == 'appraisal'])
    if queue_key == 'jbl' and params.get('visit'):
        from uuid import UUID
        try:
            qs = qs.filter(pk=UUID(params['visit']))
        except ValueError:
            qs = qs.none()
    if queue_key == 'credit':
        from core.services.portal_permissions import scope_credit_ownership
        qs = scope_credit_ownership(qs, getattr(request, 'portal_user', None), getattr(request, 'portal_access', None), params)
    qs = _apply_portal_search(qs, params=params)
    if queue_key == 'my_visits':
        return qs, config
    return _apply_portal_ordering(qs, params=params), config


# ── Render View ───────────────────────────────────────────────────────────────


def _portal_download_response(request, content, *, content_type, filename):
    """Named bytes for Telegram's native downloader, after each view authorizes."""
    from django.utils.http import content_disposition_header
    response = HttpResponse(b'' if request.method == 'HEAD' else content, content_type=content_type)
    response['Content-Disposition'] = content_disposition_header(True, filename)
    response['Content-Length'] = str(len(content))
    response['Access-Control-Allow-Origin'] = 'https://web.telegram.org'
    response['Access-Control-Expose-Headers'] = 'Content-Disposition, Content-Length, Content-Type'
    response['Cache-Control'] = 'no-store, private'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _batch_download_url(request, order_number: str) -> str:
    # Excel links are opened in Telegram's system browser, which cannot send
    # the Mini App initData header.  Bind a short-lived signed URL to the
    # already-authorized batch instead of weakening the API download route.
    from requisitions.services import resolve_order
    batch = resolve_order(order_number)
    token = TimestampSigner(salt='portal-requisition-download').sign(json.dumps({
        'batch_id': str(batch.pk), 'version': batch.version, 'checksum': batch.content_checksum,
        'order_number': batch.order_number,
        'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
        'capability': 'portal.batches.view',
    }, separators=(',', ':')))
    return request.build_absolute_uri(
        f'/api/portal/requisition-download/{quote(token, safe="")}/'
    )


def _invoice_name_change_download_url(request, artifact_id: str) -> str:
    token = TimestampSigner(salt='portal-invoice-name-change-download').sign(json.dumps({
        'artifact_id': str(artifact_id),
        'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
    }, separators=(',', ':')))
    return request.build_absolute_uri(
        f'/api/portal/invoice-name-change-download/{quote(token, safe="")}/'
    )


def _payment_workbook_download_url(request, batch) -> str:
    if not getattr(batch, 'current_document_id', None):
        return ''
    token = TimestampSigner(salt='portal-payment-workbook-download').sign(json.dumps({
        'batch_id': str(batch.pk),
        'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
    }, separators=(',', ':')))
    return request.build_absolute_uri(
        f'/api/portal/payment-workbook-download/{quote(token, safe="")}/'
    )


def _payment_document_download_url(request, document) -> str:
    content = bytes(document.file_content or b'')
    if not content:
        return ''
    token = TimestampSigner(salt='portal-payment-workbook-download').sign(json.dumps({
        'document_id': str(document.pk), 'version': document.version,
        'checksum': hashlib.sha256(content).hexdigest(),
        'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
    }, separators=(',', ':')))
    return request.build_absolute_uri(
        f'/api/portal/payment-workbook-download/{quote(token, safe="")}/'
    )


def _invoice_name_change_preview_url(request, artifact_id: str) -> str:
    token = TimestampSigner(salt='portal-invoice-name-change-preview').sign(json.dumps({
        'artifact_id': str(artifact_id),
        'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
    }, separators=(',', ':')))
    return request.build_absolute_uri(
        f'/api/portal/invoice-name-change-preview/{quote(token, safe="")}/'
    )


def _add_invoice_letter_urls(request, artifact: dict | None) -> dict | None:
    if not artifact or not artifact.get('id'):
        return artifact
    artifact['download_url'] = _invoice_name_change_download_url(request, artifact['id'])
    if artifact.get('signed_agreement'):
        artifact['signed_agreement']['preview_url'] = f"/api/portal/invoice-name-changes/{artifact['id']}/agreement/"
    artifact['preview_url'] = (
        _invoice_name_change_preview_url(request, artifact['id'])
        if artifact.get('has_preview') else ''
    )
    return artifact


def _jbl_media_open_url(request, farmer_id: str, *, attachment_id: str = '', legacy_index: int | None = None) -> str:
    """Issue a short-lived external-browser link after Mini App authorization.

    Telegram's external browser cannot replay the Mini App ``initData`` header.
    The signed payload is deliberately scoped to one authorised user, one case,
    and one evidence item; it is not a replacement for the protected API route.
    """
    actor = getattr(request, 'portal_user', None)
    payload = json.dumps({
        'attachment_id': str(attachment_id or ''),
        'farmer_id': str(farmer_id),
        'legacy_index': legacy_index,
        'request_id': _portal_request_id(request),
        'user_id': str(getattr(actor, 'pk', '') or ''),
    }, sort_keys=True, separators=(',', ':'))
    token = TimestampSigner(salt='portal-jbl-media-open').sign(payload)
    return request.build_absolute_uri(
        f'/api/portal/jbl-media-open/{quote(token, safe="")}/'
    )


def _visit_attachment_scope(farmer):
    scope = Q(jawabu_farmer=farmer)
    national_id = str(farmer.national_id or '').strip()
    if national_id:
        scope |= Q(jawabu_farmer__isnull=True, business_key_type='id_number', business_key_value=national_id)
    return scope


def _jbl_media_is_pdf(attachment) -> bool:
    """Return whether an attachment needs the WebView-safe PDF renderer."""
    mime_type = str(getattr(attachment, 'mime_type', '') or '').lower().split(';', 1)[0]
    filename = str(getattr(attachment, 'original_filename', '') or '').lower()
    return mime_type == 'application/pdf' or filename.endswith('.pdf')


def _jbl_media_access_audit_error(
    *, farmer, attachment, actor, request_id: str, access_route: str,
):
    """Record the required audit pair or return a fail-closed response."""
    from core.services.jawabu_media_access import (
        JawabuMediaAccessError,
        JawabuMediaAuditUnavailable,
        record_jawabu_media_access,
    )

    try:
        record_jawabu_media_access(
            farmer=farmer,
            attachment=attachment,
            actor=actor,
            request_id=request_id,
            access_route=access_route,
        )
    except JawabuMediaAccessError:
        logger.warning(
            'Rejected mismatched Portal evidence access attachment_id=%s farmer_id=%s',
            getattr(attachment, 'pk', ''),
            getattr(farmer, 'pk', ''),
        )
        return JsonResponse({'ok': False, 'error': 'Visit evidence was not found.'}, status=404)
    except JawabuMediaAuditUnavailable:
        logger.exception(
            'Could not audit Portal evidence access attachment_id=%s farmer_id=%s',
            getattr(attachment, 'pk', ''),
            getattr(farmer, 'pk', ''),
        )
        return JsonResponse({
            'ok': False,
            'error': 'The evidence cannot be opened safely because its audit record is unavailable. Please retry shortly.',
        }, status=503)
    return None


def _portal_pdf_preview_html(content: bytes, filename: str, **options) -> bytes:
    """Compatibility wrapper around the shared Telegram-safe PDF renderer."""
    from core.services.secure_media_preview import pdf_preview_html

    return pdf_preview_html(content, filename, **options)


@csrf_exempt
@require_http_methods(['POST'])
def portal_local_document_preview(request):
    """Render selected evidence without storing or submitting the file."""
    capabilities = ('portal.jbl_media.write', 'portal.invoice.write', 'portal.documents.sign')
    if all(_portal_capability_error(request, capability) is not None for capability in capabilities):
        return JsonResponse({'ok': False, 'error': 'Your Portal role cannot preview selected documents.'}, status=403)
    document = request.FILES.get('file')
    if not document or document.size > 16 * 1024 * 1024:
        return JsonResponse({'ok': False, 'error': 'Choose a PDF up to 16 MB.'}, status=400)
    try:
        content = _portal_pdf_preview_html(document.read(), 'Selected document', show_filename=False)
    except ValueError as error:
        return JsonResponse({'ok': False, 'error': str(error)}, status=400)
    response = HttpResponse(content, content_type='text/html; charset=utf-8')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _upload_generated_workbook_to_drive(data: bytes, filename: str, order_number: str) -> tuple[str, str]:
    """Store a generated workbook in the shared Google Drive media folder."""
    from django.utils import timezone
    from core.services.order_approval import GoogleDriveMediaStorage

    return GoogleDriveMediaStorage().upload(
        data,
        filename=filename,
        mime_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        id_number='generated_workbooks',
        received_at=timezone.now(),
        group_config=None,
        workflow_key='Jawabu/Requisitions',
        record_type='Order',
        record_key=order_number,
    )


def _invoice_summary_for_farmers(farmers) -> dict:
    total = len(farmers)
    invoiced = sum(1 for farmer in farmers if getattr(farmer, 'invoice_number', ''))
    pending = max(total - invoiced, 0)
    if total and invoiced == total:
        status = 'completed'
    elif invoiced:
        status = 'partially_invoiced'
    else:
        status = 'generated'
    return {
        'total_clients': total,
        'invoiced_count': invoiced,
        'pending_invoice_count': pending,
        'status': status,
    }


def _invoice_summary_for_batch(farmers, stored_summary=None) -> dict:
    """Recalculate invoice counts without discarding upload audit metadata."""
    # Farmer invoice fields are canonical for counts. Upload status/error and
    # the invoice-batch reference are workflow metadata and must survive a
    # later order regeneration or preview update.
    return {
        **(stored_summary or {}),
        **_invoice_summary_for_farmers(farmers),
    }


def _validate_requisition_farmers(farmers) -> tuple[list[dict], list[dict], list[dict]]:
    from core.services.jawabu_pipeline import farmer_to_card
    from core.services.jawabu_approvals import JawabuApprovalError, require_effective_approval
    from core.services.requisition import ordered_document_farmers, requisition_order_deposit_values

    ready = []
    blocked = []
    warnings = []
    for farmer in ordered_document_farmers(farmers):
        card = farmer_to_card(farmer)
        hbg_deposit, jbl_deposit = requisition_order_deposit_values(farmer)
        card['requisition_preview'] = {
            'location': ' - '.join(part for part in (
                str(farmer.sub_county or '').strip(), str(farmer.village or '').strip(),
            ) if part),
            'hbg_deposit': str(hbg_deposit) if hbg_deposit is not None else '',
            'jbl_deposit': str(jbl_deposit) if jbl_deposit is not None else '',
        }
        missing = []
        if farmer.final_decision != 'Approved':
            missing.append(f"Final approval is required (currently {farmer.final_decision or 'not recorded'}).")
        else:
            for gate in ('credit', 'final_review'):
                try:
                    require_effective_approval(farmer, gate)
                except JawabuApprovalError as exc:
                    missing.append(str(exc))
        if not farmer.customer_name:
            missing.append('Enter the customer name.')
        if not farmer.customer_no:
            missing.append('Enter the customer account number.')
        if not farmer.imab_created:
            missing.append('Confirm that the customer account has been created in IMAB.')
        if not str(farmer.sub_county or '').strip():
            missing.append('Enter the constituency.')
        if not str(farmer.village or '').strip():
            missing.append('Enter the village.')
        if not farmer.national_id:
            warnings.append({'farmer_id': str(farmer.id), 'message': f'{farmer.customer_name or farmer.id}: National ID is blank.'})
        if not farmer.primary_phone:
            warnings.append({'farmer_id': str(farmer.id), 'message': f'{farmer.customer_name or farmer.id}: Primary phone is blank.'})
        if missing:
            blocked.append({'farmer': card, 'missing': missing})
        else:
            ready.append(card)
    return ready, blocked, warnings


def _farmers_for_batch(order_number: str, farmer_ids=None):
    from django.db.models import Q
    from core.models import JawabuFarmerMaster

    if farmer_ids is not None:
        # Exact retained membership is authoritative, including an empty list.
        # Reused display numbers must never pull in another workspace's cases.
        return list(
            JawabuFarmerMaster.objects
            .filter(id__in=farmer_ids)
            .distinct()
            .order_by('customer_name')
        )
    return list(JawabuFarmerMaster.objects.filter(order_number=order_number).order_by('customer_name'))


def _requisition_order_context(order_number: str, selected_ids=None):
    """Return the already-known clients and stored batch for an order number.

    An order can be assigned before its Excel is generated, so both the
    farmer master records and the persisted batch snapshot are consulted.  A
    batch snapshot is never allowed to replace the clients already attached
    to the same order; it is an additional source of IDs during reconciliation.
    """
    from core.models import JawabuFarmerMaster, RequisitionBatch

    selected = {str(value) for value in (selected_ids or [])}
    existing = list(
        JawabuFarmerMaster.objects.filter(order_number=order_number)
        .exclude(id__in=selected)
        .order_by('customer_name')
    )
    batch = RequisitionBatch.objects.filter(order_number=order_number).first()
    batch_ids = [str(value) for value in (batch.farmer_ids or [])] if batch else []
    if batch_ids:
        known_ids = {str(farmer.id) for farmer in existing}
        missing_ids = [value for value in batch_ids if value not in known_ids and value not in selected]
        if missing_ids:
            existing.extend(JawabuFarmerMaster.objects.filter(id__in=missing_ids).order_by('customer_name'))
    return existing, batch


def _merge_requisition_farmers(selected_farmers, order_number: str, selected_ids=None):
    """Merge original order clients with the newly selected clients."""
    existing, batch = _requisition_order_context(order_number, selected_ids)
    merged = {}
    for farmer in existing:
        merged[str(farmer.id)] = farmer
    for farmer in selected_farmers:
        merged[str(farmer.id)] = farmer
    return list(merged.values()), batch


def _coerce_requisition_date(value):
    """Return a date for legacy DateField/text values used in order checks."""
    if not value:
        return None
    from datetime import date as _date, datetime as _datetime

    if isinstance(value, _datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    from core.services.jawabu_validation import parse_business_date
    return parse_business_date(value)


def _requisition_order_dates(existing, batch) -> set:
    """Return canonical dates, preferring current farmer records over snapshots.

    RequisitionBatch is a historical snapshot and may retain a date from an
    older generation. The farmer master rows are canonical, so a stale batch
    date must not block reusing an order when every current farmer agrees.
    """
    farmer_dates = {
        parsed
        for farmer in existing
        if (parsed := _coerce_requisition_date(getattr(farmer, 'requisition_date', None)))
    }
    if farmer_dates:
        return farmer_dates
    batch_date = _coerce_requisition_date(getattr(batch, 'requisition_date', None)) if batch else None
    return {batch_date} if batch_date else set()


def _format_requisition_date(value):
    parsed = _coerce_requisition_date(value)
    return parsed.strftime('%d-%m-%Y') if parsed else str(value or '')


def _requisition_order_date_conflict(
    order_number: str,
    requested_date,
    selected_ids=None,
    *,
    allow_known_date_when_inconsistent: bool = False,
):
    """Return a stable error when one order is given a new requisition date.

    Older batches can contain clients with different dates. The confirmed
    requisition preview may repair that inconsistency when staff explicitly
    choose one of the dates already present; direct single-client assignment
    remains strict so it cannot silently leave a split batch behind.
    """
    existing, batch = _requisition_order_context(order_number, selected_ids)
    dates = _requisition_order_dates(existing, batch)
    if not dates:
        return '', existing, batch
    requested = _coerce_requisition_date(requested_date)
    if requested in dates and (
        len(dates) == 1 or allow_known_date_when_inconsistent
    ):
        return '', existing, batch
    labels = ', '.join(sorted(_format_requisition_date(value) for value in dates))
    return (
        f"Order number {order_number} already has requisition date {labels}. "
        f"Use the same date for this order or choose a new order number; "
        "the existing batch was not changed.",
        existing,
        batch,
    )


def _serialize_batch(batch, farmers, request, include_farmers: bool = True) -> dict:
    from requisitions.services import signed_order, has_signed_scan, order_has_finance_evidence
    legacy = batch._state.adding
    finalized = signed_order(batch) if not legacy else False
    scan_retained = has_signed_scan(batch) if not legacy else False
    from core.services.document_signoffs import document_signoff_summary, can_approve_physical_signoff
    signoff = document_signoff_summary('requisition', batch, can_upload=(
        not legacy and batch.status != 'cancelled' and can_approve_physical_signoff(
            getattr(request, 'portal_user', None), getattr(request, 'portal_access', None), 'requisition')))
    if batch.status == 'cancelled':
        status_label, status_colour = 'Cancelled', 'red'
    elif finalized:
        status_label, status_colour = 'Signed copy received', 'green'
    elif scan_retained:
        status_label, status_colour = 'Signed copy pending', 'orange'
    elif legacy or not batch.file_content:
        status_label, status_colour = 'Historical order', 'grey'
    else:
        status_label, status_colour = 'Awaiting signed copy', 'grey'
    reference = f'legacy:{farmers[0].pk}' if legacy and farmers else str(batch.pk)
    from urllib.parse import urlencode
    back_query = urlencode({key: request.GET.get(key, '') for key in ('search', 'status') if request.GET.get(key)})
    detail_url = '/portal/orders/' + reference + '/?' + back_query
    summary = _invoice_summary_for_batch(farmers, batch.invoice_summary)
    farmers_payload = []
    if include_farmers:
        for farmer in farmers:
            farmers_payload.append({
                'id': str(farmer.id),
                'customer_name': display_name(farmer.customer_name),
                'national_id': farmer.national_id,
                'primary_phone': farmer.primary_phone,
                'county': farmer.county,
                'sub_county': farmer.sub_county,
                'village': farmer.village,
                'branch': farmer.branch,
                'hb_sales_person': display_name(farmer.hb_sales_person),
                'credit_decision': farmer.credit_decision,
                'final_decision_comment': farmer.final_decision_comment,
                'customer_no': farmer.customer_no,
                'imab_customer_name': display_name(farmer.imab_customer_name),
                'lead_source': farmer.lead_source,
                'actual_receipts': str(farmer.actual_receipts) if farmer.actual_receipts is not None else '',
                'deposit_paid_hbg': str(farmer.deposit_paid_hbg) if farmer.deposit_paid_hbg is not None else '',
                'system_deposit_paid_jbl': str(farmer.system_deposit_paid_jbl) if farmer.system_deposit_paid_jbl is not None else '',
                'invoice_number': farmer.invoice_number,
                'invoice_date': farmer.invoice_date.strftime('%Y-%m-%d') if farmer.invoice_date else None,
                'invoice_amount': str(farmer.invoice_amount) if farmer.invoice_amount is not None else None,
                'balance_due': str(farmer.balance_due) if farmer.balance_due is not None else None,
                'invoiced': bool(farmer.invoice_number),
                'workflow_revision': farmer.workflow_revision,
            })
    return {
        'id': '' if legacy else str(batch.id),
        'reference': reference, 'detail_url': detail_url, 'is_legacy': legacy or not bool(batch.file_content),
        'status_label': status_label, 'status_colour': status_colour,
        'physical_signoff': signoff,
        'order_number': batch.order_number,
        'fulfillment_partner': getattr(batch, 'fulfillment_partner', 'HB') or 'HB',
        'requisition_template_name': getattr(getattr(batch, 'requisition_template', None), 'name', '') or '',
        'version': getattr(batch, 'version', 0) or 0,
        'preview_version': getattr(batch, 'preview_version', 0) or 0,
        'requisition_date': batch.requisition_date.strftime('%Y-%m-%d') if batch.requisition_date else None,
        'requisition_date_display': batch.requisition_date.strftime('%d/%m/%Y') if batch.requisition_date else '',
        'generated_by': batch.generated_by,
        'generated_at': batch.created_at.isoformat() if batch.created_at else None,
        'finalized_at': batch.finalized_at.isoformat() if getattr(batch, 'finalized_at', None) else None,
        'finalized_by': (
            batch.finalized_by.get_full_name() or batch.finalized_by.get_username()
            if getattr(batch, 'finalized_by_id', None) else ''
        ),
        'finalized': finalized,
        'can_cancel': bool(not legacy and batch.group_configuration_id and batch.status != 'cancelled'
                           and not scan_retained and not order_has_finance_evidence(batch)),
        'content_checksum': getattr(batch, 'content_checksum', '') or '',
        'membership_digest': getattr(batch, 'membership_digest', '') or '',
        'updated_at': batch.updated_at.isoformat() if batch.updated_at else None,
        'filename': batch.filename,
        'has_requisition_file': bool(batch.file_content),
        'download_url': _batch_download_url(request, str(batch.pk)) if batch.file_content and batch.status != 'cancelled' else '',
        'drive_url': getattr(batch, 'drive_url', '') or '',
        'drive_file_id': getattr(batch, 'drive_file_id', '') or '',
        'drive_upload_error': getattr(batch, 'drive_upload_error', '') or '',
        'drive_sync_status': _artifact_sync_status(
            getattr(batch, 'drive_url', '') or '',
            getattr(batch, 'drive_upload_error', '') or '',
        ),
        'drive_sync_attempts': getattr(batch, 'drive_sync_attempts', 0) or 0,
        'drive_next_retry_at': batch.drive_next_retry_at.isoformat() if getattr(batch, 'drive_next_retry_at', None) else None,
        'preview_filename': getattr(batch, 'preview_filename', '') or '',
        'preview_drive_url': getattr(batch, 'preview_drive_url', '') or '',
        'preview_drive_file_id': getattr(batch, 'preview_drive_file_id', '') or '',
        'preview_generated_by': getattr(batch, 'preview_generated_by', '') or '',
        'preview_generated_at': batch.preview_generated_at.isoformat() if getattr(batch, 'preview_generated_at', None) else None,
        'preview_error': getattr(batch, 'preview_error', '') or '',
        'preview_sync_status': _artifact_sync_status(
            getattr(batch, 'preview_drive_url', '') or '',
            getattr(batch, 'preview_error', '') or '',
        ),
        'preview_drive_sync_attempts': getattr(batch, 'preview_drive_sync_attempts', 0) or 0,
        'preview_drive_next_retry_at': batch.preview_drive_next_retry_at.isoformat() if getattr(batch, 'preview_drive_next_retry_at', None) else None,
        # The master records are canonical. Recalculate this instead of
        # trusting a stale snapshot count from an older append-only update.
        'farmer_count': len(farmers),
        'invoiced_count': summary.get('invoiced_count', 0),
        'status': batch.status,
        'invoice_summary': summary,
        'amount_summary': _batch_amount_summary(farmers),
        'last_invoice_result': batch.last_invoice_result or {},
        'farmers': farmers_payload,
    }


def _artifact_sync_status(url: str, error: str) -> str:
    """Return one stable sync state for workbook/document consumers."""
    if str(error or '').strip():
        if 'pending' in str(error).casefold():
            return 'pending'
        return 'retryable_failure'
    if str(url or '').strip():
        return 'succeeded'
    return 'not_requested'


def _batch_amount_summary(farmers) -> dict:
    from decimal import Decimal, InvalidOperation
    from core.services.requisition import requisition_order_deposit_values

    keys = ('deposit_hb', 'deposit_jbl', 'invoice_amount', 'discount', 'payment', 'balance_due')
    totals = {key: Decimal('0') for key in keys}
    present = {key: False for key in keys}
    for farmer in farmers:
        deposit_hb, deposit_jbl = requisition_order_deposit_values(farmer)
        raw = {
            'deposit_hb': deposit_hb,
            'deposit_jbl': deposit_jbl,
            'invoice_amount': farmer.invoice_amount,
            'discount': farmer.discount,
            'payment': farmer.payment,
            'balance_due': farmer.balance_due,
        }
        for key, value in raw.items():
            if value in (None, ''):
                continue
            try:
                amount = Decimal(str(value).replace(',', ''))
            except InvalidOperation:
                continue
            totals[key] += amount
            present[key] = True
    return {key: str(totals[key]) if present[key] else None for key in keys}


def _parse_requisition_workbook_payload(request, *, allow_blocked: bool = False, forced_order_number: str = '', merge_existing: bool = True):
    from datetime import date as _date
    from core.models import JawabuFarmerMaster

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return None, JsonResponse({'ok': False, 'error': 'Invalid JSON body.'}, status=400)

    farmer_ids = body.get('farmer_ids') or []
    order_number = str(forced_order_number or body.get('order_number') or '').strip()
    requisition_date_raw = str(body.get('requisition_date') or '').strip()

    if not farmer_ids:
        return None, JsonResponse({'ok': False, 'code': 'order_selection_required', 'error': 'Select at least one case in Prepare Orders.', 'field_errors': {'farmer_ids': 'Select at least one case.'}}, status=400)
    if not order_number:
        return None, JsonResponse({'ok': False, 'code': 'order_number_required', 'error': 'Preview this order again to assign its order number.'}, status=400)
    if not requisition_date_raw:
        return None, JsonResponse({'ok': False, 'code': 'order_date_required', 'error': 'Choose the order date in Prepare Orders.', 'field_errors': {'requisition_date': 'Choose the order date.'}}, status=400)

    try:
        requisition_date = _date.fromisoformat(requisition_date_raw)
    except ValueError:
        return None, JsonResponse(
            {'ok': False, 'code': 'order_date_invalid', 'error': 'Choose a valid requisition date using the date picker.', 'field_errors': {'requisition_date': 'Choose a valid date.'}},
            status=400,
        )

    farmers = list(JawabuFarmerMaster.objects.filter(id__in=farmer_ids))
    if len(farmers) != len(farmer_ids):
        return None, JsonResponse({'ok': False, 'code': 'order_case_missing', 'error': 'A selected case is no longer available. Refresh Prepare Orders and select the cases again.'}, status=404)

    farmers, batch = _merge_requisition_farmers(farmers, order_number, farmer_ids) if merge_existing else (farmers, None)
    access_error = _portal_farmers_scope_error(request, farmers, capability='portal.requisition.view')
    if access_error:
        return None, access_error

    date_error, existing_farmers, existing_batch = _requisition_order_date_conflict(
        order_number,
        requisition_date,
        None,
        allow_known_date_when_inconsistent=True,
    ) if merge_existing else ('', [], None)
    if date_error:
        return None, JsonResponse({'ok': False, 'error': date_error, 'code': 'requisition_date_conflict'}, status=409)

    ready, blocked, warnings = _validate_requisition_farmers(farmers)
    known_dates = _requisition_order_dates(existing_farmers, existing_batch)
    if len(known_dates) > 1 and requisition_date in known_dates:
        labels = ', '.join(sorted(_format_requisition_date(value) for value in known_dates))
        warnings.append({
            'message': (
                f"Order {order_number} has inconsistent existing requisition dates ({labels}). "
                f"This preview uses {_format_requisition_date(requisition_date)} and generation "
                "will normalize all clients in the batch to that date."
            ),
        })
    if blocked and not allow_blocked:
        first = blocked[0]
        name = first['farmer'].get('customer_name') or first['farmer'].get('national_id') or 'Selected client'
        return None, JsonResponse({
            'ok': False,
            'error': f"{name} is not ready for requisition: {', '.join(first['missing'])}.",
            'blocked': blocked,
            'warnings': warnings,
        }, status=403)

    selected_id_set = {str(value) for value in farmer_ids}
    return {
        'body': body,
        'farmers': farmers,
        'farmer_ids': farmer_ids,
        'order_number': order_number,
        'requisition_date': requisition_date,
        'existing_order_count': len([farmer for farmer in existing_farmers if str(farmer.id) not in selected_id_set]),
        'existing_order_farmer_ids': [
            str(farmer.id) for farmer in existing_farmers
            if str(farmer.id) not in selected_id_set
        ],
        'existing_batch': batch,
        'ready': ready,
        'blocked': blocked,
        'warnings': warnings,
    }, None


def _requisition_assignment_revisions(body: dict, farmers, order_number: str, requisition_date):
    """Return the displayed revisions for cases that this request will order.

    Regenerating an already assigned batch does not change a case, so it does
    not need a revision. Assigning an order does; accepting a batch without
    those per-case revisions would otherwise reintroduce lost updates through
    the multi-select path.
    """
    from core.services.workflow_transitions import parse_expected_revision

    supplied = body.get('workflow_revisions') or {}
    if not isinstance(supplied, dict):
        raise ValueError('workflow_revisions must identify each selected case by ID.')
    expected: dict[str, int] = {}
    for farmer in farmers:
        if farmer.order_number == order_number and farmer.requisition_date == requisition_date:
            continue
        expected[str(farmer.id)] = parse_expected_revision(supplied.get(str(farmer.id)))
    return expected


def _legacy_order_groups():
    """Group historical assignments without conflating reused native display numbers."""
    from core.models import JawabuFarmerMaster, RequisitionBatch
    from core.services.requisition_partners import fulfillment_partner_for_farmer
    represented = set()
    for batch in RequisitionBatch.objects.exclude(status='cancelled').only('order_number', 'farmer_ids'):
        represented.update((str(pk), batch.order_number) for pk in (batch.farmer_ids or []))
    groups = {}
    for farmer in JawabuFarmerMaster.objects.filter(requisition_batch__isnull=True).exclude(order_number='').order_by('customer_name', 'pk'):
        if (str(farmer.pk), farmer.order_number) in represented:
            continue
        key = (farmer.group_configuration_id, fulfillment_partner_for_farmer(farmer), farmer.order_number)
        groups.setdefault(key, []).append(farmer)
    return groups


def _legacy_order_payload(farmers, request, partner):
    from core.models import RequisitionBatch
    batch = RequisitionBatch(order_number=farmers[0].order_number, fulfillment_partner=partner,
        requisition_date=max((f.requisition_date for f in farmers if f.requisition_date), default=None),
        farmer_ids=[str(f.pk) for f in farmers])
    payload = _serialize_batch(batch, farmers, request)
    for key in ('id', 'generated_by', 'generated_at', 'updated_at', 'filename', 'drive_url'):
        payload[key] = ''
    return payload


def _portal_order_payload(request, reference):
    from requisitions.services import resolve_order
    from core.models import RequisitionBatch
    if reference.startswith('legacy:'):
        anchor = reference.removeprefix('legacy:')
        for (_, partner, _), farmers in _legacy_order_groups().items():
            if any(str(f.pk) == anchor for f in farmers):
                error = _portal_farmers_scope_error(request, farmers, capability='portal.batches.view')
                return (None, error) if error else (_legacy_order_payload(farmers, request, partner), None)
        return None, JsonResponse({'ok': False, 'error': 'Historical order not found.'}, status=404)
    try:
        batch = resolve_order(reference)
    except ValueError:
        # Compatibility for old number-only links: never choose among several groups.
        if RequisitionBatch.objects.filter(order_number=reference).exists():
            raise
        matches = [(partner, farmers) for (_, partner, number), farmers in _legacy_order_groups().items() if number == reference]
        if len(matches) != 1:
            raise ValueError('Open this order from Order Details; its reference is missing or ambiguous.')
        partner, farmers = matches[0]
        error = _portal_farmers_scope_error(request, farmers, capability='portal.batches.view')
        return (None, error) if error else (_legacy_order_payload(farmers, request, partner), None)
    farmers = _farmers_for_batch(batch.order_number, batch.farmer_ids)
    error = _portal_farmers_scope_error(request, farmers, capability='portal.batches.view')
    allowed = _portal_import_group_ids(request)
    if not error and allowed is not None and (not batch.group_configuration_id or str(batch.group_configuration.group_id) not in allowed):
        error = JsonResponse({'ok': False, 'error': 'Order not found in your scope.'}, status=404)
    return (None, error) if error else (_serialize_batch(batch, farmers, request), None)


def _portal_requisition_batches_payload(request) -> tuple[list[dict], dict]:
    from collections import defaultdict
    from types import SimpleNamespace
    from core.models import JawabuFarmerMaster, RequisitionBatch
    from core.services.portal_permissions import scope_portal_case_queryset
    from core.services.portal_search import case_search
    from core.services.requisition_partners import fulfillment_partner_for_farmer, master_order_reference
    search = str(request.GET.get('search') or '').strip()
    scoped = scope_portal_case_queryset(JawabuFarmerMaster.objects.all(), request.portal_user,
        'portal.batches.view', access=request.portal_access)
    authorized = {str(pk) for pk in scoped.values_list('pk', flat=True)}
    matching = set()
    if search:
        matching = {str(pk) for pk in scoped.filter(case_search(search, fields=(
            'national_id', 'primary_phone', 'secondary_phone', 'customer_no'))).values_list('pk', flat=True)}
    allowed = _portal_import_group_ids(request)
    batches = RequisitionBatch.objects.exclude(status='preview')
    status = request.GET.get('status', 'all')
    if status == 'active':
        batches = batches.exclude(status='cancelled').exclude(file_content=b'')
    elif status == 'cancelled':
        batches = batches.filter(status='cancelled')
    elif status == 'legacy':
        batches = batches.filter(file_content=b'')
    if allowed is not None:
        batches = batches.filter(group_configuration__group_id__in=allowed)
    candidates = []
    represented = set()
    county = str(request.GET.get('county') or '').strip().casefold()
    branch = str(request.GET.get('branch') or '').strip().casefold()
    location_ids = []
    for field, value in [('county', county), ('branch', branch)]:
        if value:
            location_ids.append({str(pk) for pk in scoped.filter(**{field+'__iexact': value}).values_list('pk', flat=True)})
    def matches(number, ids):
        if any(not ids.intersection(locations) for locations in location_ids): return False
        return (not search or search.casefold() in number.casefold()
                or search.casefold() == master_order_reference(number).casefold()
                or bool(ids.intersection(matching)))
    # Read metadata only. Workbook bytes, financial summaries and case details belong to the visible page.
    for row in RequisitionBatch.objects.exclude(status='cancelled').values('order_number','farmer_ids'):
        represented.update((str(pk), row['order_number']) for pk in (row['farmer_ids'] or []))
    native = list(batches.values('id','order_number','farmer_ids','requisition_date','updated_at'))
    member_ids = {pk for row in native for pk in (row['farmer_ids'] or [])}
    existing_ids = {str(pk) for pk in JawabuFarmerMaster.objects.filter(pk__in=member_ids).values_list('pk', flat=True)}
    for row in native:
        ids = {str(pk) for pk in (row['farmer_ids'] or [])} & existing_ids
        if not ids.issubset(authorized) or not matches(row['order_number'], ids): continue
        candidates.append({'batch_id':row['id'], 'ids':ids, 'number':row['order_number'],
            'retained_ids':{str(pk) for pk in (row['farmer_ids'] or [])},
            'date':row['requisition_date'], 'updated':row['updated_at']})
    legacy = defaultdict(list)
    fields = ('id','group_configuration_id','order_number','requisition_date','county','branch',
              'hb_sales_person','legacy_fulfillment_partner')
    historical = JawabuFarmerMaster.objects.filter(requisition_batch__isnull=True).exclude(order_number='')
    if status in {'active', 'cancelled'}:
        historical = historical.none()
    for row in historical.values(*fields):
        if (str(row['id']),row['order_number']) in represented: continue
        partner = fulfillment_partner_for_farmer(SimpleNamespace(**row))
        legacy[(row['group_configuration_id'],partner,row['order_number'])].append(row)
    for (_, partner, number), rows in legacy.items():
        ids = {str(row['id']) for row in rows}
        if not ids.issubset(authorized) or not matches(number, ids): continue
        candidates.append({'batch_id':None, 'ids':ids, 'number':number, 'partner':partner,
            'date':max((row['requisition_date'] for row in rows if row['requisition_date']),default=None), 'updated':None})
    candidates.sort(key=lambda row:(str(row['date'] or ''),row['updated'].isoformat() if row['updated'] else '',row['number']),reverse=True)
    page, pagination = _paginate_list(candidates,request)
    page_ids = set().union(*(row['ids'] for row in page)) if page else set()
    farmers = {str(f.pk):f for f in JawabuFarmerMaster.objects.filter(pk__in=page_ids).select_related('product','group_configuration')}
    stored = RequisitionBatch.objects.select_related('group_configuration','finalized_by','requisition_template').in_bulk(
        row['batch_id'] for row in page if row['batch_id'])
    result = []
    for row in page:
        batch = stored.get(row['batch_id'])
        if row['batch_id'] and (batch is None or {str(pk) for pk in batch.farmer_ids} != row['retained_ids']):
            continue
        members = sorted((farmers[pk] for pk in row['ids'] if pk in farmers),key=lambda f:(f.customer_name,str(f.pk)))
        if _portal_farmers_scope_error(request, members, capability='portal.batches.view') is not None:
            continue
        result.append(_serialize_batch(batch,members,request) if batch
                      else _legacy_order_payload(members,request,row['partner']))
    return result,pagination


@require_http_methods(['GET', 'HEAD'])
def portal_order_detail_screen(request, reference):
    context = _portal_screen_context('batches', order_reference=reference,
        order_back_search=str(request.GET.get('search') or '')[:120],
        order_back_status=str(request.GET.get('status') or '')[:20])
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_home(request):
    return portal_screen(request, 'dashboard')


def _portal_screen_context(screen: str, **extra) -> dict:
    from core.services.portal_navigation import portal_screen_presentation

    presentation = portal_screen_presentation(screen)
    return {
        'active_screen': screen,
        'active_portal_hub': presentation['hub'],
        'active_pipeline_stage': presentation.get('stage', ''),
        'invoice_upload_max_file_size_mb': int(getattr(settings, 'INVOICE_UPLOAD_MAX_FILE_SIZE_MB', 8) or 8),
        'farmup_max_file_size_mb': int(getattr(settings, 'FARMUP_MAX_FILE_SIZE_MB', 5) or 5),
        **extra,
    }


@portal_auth_required
def _portal_screen_fragment(request, screen: str, context: dict | None = None):
    from core.services.portal_navigation import portal_screen_allowed
    if not portal_screen_allowed(getattr(request, 'portal_user', None), screen, access=getattr(request, 'portal_access', None)):
        return HttpResponse(
            '<section class="shell-error" role="alert"><h2>Access denied</h2>'
            '<p>Your Portal role cannot open this screen.</p></section>',
            status=403,
        )
    fragment_context = dict(context or _portal_screen_context(screen))
    # Retain fragment responses for older HTMX clients. First-party Portal
    # screen navigation now uses normal GETs and receives the full shell.
    fragment_context['portal_fragment_only'] = True
    return render(request, 'portal/portal.html', fragment_context)


@require_http_methods(["GET", "HEAD"])
def portal_screen(request, screen: str):
    """Return the full Portal shell for browser routes; retain HTMX compatibility."""
    from core.services.portal_navigation import PORTAL_NAV_ITEMS, PORTAL_PERSONAL_NAV_ITEM
    known_screens = {item[0] for item in PORTAL_NAV_ITEMS} | {PORTAL_PERSONAL_NAV_ITEM[0], 'case_history'}
    if screen not in known_screens:
        return HttpResponse('Unknown portal screen.', status=404)
    if request.htmx:
        return _portal_screen_fragment(request, screen)
    return render(request, 'portal/portal_screen_full.html', _portal_screen_context(screen))


@require_http_methods(["GET", "HEAD"])
def portal_farmup_review_screen(request, batch_id: str):
    """Render one FarmUp worklist as a focused, route-backed review screen."""
    context = _portal_screen_context('farmup', farmup_batch_id=str(batch_id or '').strip())
    if request.htmx:
        return _portal_screen_fragment(request, 'farmup', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_reports_screen(
    request,
    report_view: str = 'catalogue',
    report_id: str = '',
    report_step: str = '',
):
    """Render one route-backed drill-down view of the controlled Reports UI.

    The report catalogue, definition detail, editor, and live result each use
    a normal Portal route. The report API remains the source of report data
    and continues to enforce the existing IT capabilities on every read/write.
    """
    if report_view not in {'catalogue', 'detail', 'edit', 'run'}:
        return HttpResponse('Unknown report screen.', status=404)
    if report_view in {'detail', 'run'} and not report_id:
        return HttpResponse('A report identifier is required.', status=404)
    if report_step and (report_view != 'edit' or report_step not in {'fields', 'filters', 'review'}):
        return HttpResponse('Unknown report editor step.', status=404)
    # The custom definition engine is retained, but its editor and saved-report
    # drill-downs are deliberately not exposed in the current Portal UI.
    report_view, report_id, report_step = 'catalogue', '', ''
    context = _portal_screen_context(
        'reports',
        report_view=report_view,
        report_id=report_id,
        report_step=report_step,
    )
    if request.htmx:
        return _portal_screen_fragment(request, 'reports', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_invoices_screen(request, invoice_view: str = 'inbox', invoice_id: str = ''):
    """Render one route-backed Invoice workspace view.

    The invoice APIs remain the source of parsed data, reconciliation state,
    and audit history.  This only separates the previously crowded workspace
    into an inbox, focused reconciliation lists, an upload page, and a
    dedicated record detail screen.
    """
    if invoice_view == 'name_changes':
        return HttpResponseRedirect('/portal/s/invoices/')
    if invoice_view not in {'inbox', 'matched', 'ignored', 'all', 'upload', 'detail'}:
        return HttpResponse('Unknown invoice screen.', status=404)
    if invoice_view == 'detail' and not invoice_id:
        return HttpResponse('An invoice identifier is required.', status=404)
    context = _portal_screen_context(
        'invoices',
        invoice_view=invoice_view,
        invoice_id=invoice_id,
    )
    if request.htmx:
        return _portal_screen_fragment(request, 'invoices', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_payments_screen(request, batch_id=None):
    """Render payment preparation as a list or one focused batch record."""
    context = _portal_screen_context(
        'payments',
        payment_view='detail' if batch_id else 'inbox',
        payment_batch_id=str(batch_id or ''),
    )
    if request.htmx:
        return _portal_screen_fragment(request, 'payments', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_payment_approvals_screen(request, batch_id=None):
    """Render the capability-driven payment approval queue and batch review."""
    context = _portal_screen_context(
        'payment_approvals',
        payment_view='detail' if batch_id else 'inbox',
        payment_batch_id=str(batch_id or ''),
    )
    if request.htmx:
        return _portal_screen_fragment(request, 'payment_approvals', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_hb_actions_screen(request, farmer_id=None):
    """Render the mobile-first HomeBiogas action queue or one case record."""
    requested_workstream = str(request.GET.get('workstream') or '').strip().lower()
    if requested_workstream not in {'installation', 'commissioning', 'deposits'}:
        requested_workstream = 'installation'
        # Deep links without a workstream must render the same form that the
        # HB Action API selects.  Otherwise an installed case receives the
        # installation markup while its API payload asks the client to fill
        # commissioning controls that are intentionally not present.
        if farmer_id:
            from hb_operations.models import HomeBiogasAction
            action = HomeBiogasAction.objects.filter(
                farmer_id=farmer_id,
                installation_status=HomeBiogasAction.INSTALLATION_INSTALLED,
            ).only('pk').first()
            if action:
                requested_workstream = 'commissioning'
    context = _portal_screen_context(
        'hb_actions',
        hb_action_view='detail' if farmer_id else 'inbox',
        hb_action_farmer_id=str(farmer_id or ''),
        hb_action_workstream=requested_workstream,
    )
    if request.htmx:
        return _portal_screen_fragment(request, 'hb_actions', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@require_http_methods(["GET", "HEAD"])
def portal_case_history_detail(request, farmer_id: str):
    """Render one customer's Case 360 as a dedicated navigable screen."""
    context = _portal_screen_context('case_history', case_history_farmer_id=farmer_id)
    source = request.GET.get('from', 'all')
    source_labels = {
        'dashboard': 'Home',
        'jbl': 'JBL Visit',
        'my_visits': 'My Visits',
        'credit': 'Credit Analysis',
        'final': 'Order Approval',
        'requisition': 'Prepare Orders',
        'batches': 'Order Details',
        'deferred': 'Revisit Cases',
        'all': 'All Cases',
        'payments': 'Payment Preparation',
        'payment_approvals': 'Payment Review',
        'hb_actions': 'Install & Commission',
    }
    if source not in source_labels:
        source = 'all'
    context['case_history_source_screen'] = source
    context['case_history_back_label'] = f"Back to {source_labels[source]}"
    context['case_history_back_url'] = (
        reverse('portal_payments_screen') if source == 'payments'
        else reverse('portal_payment_approvals_screen') if source == 'payment_approvals'
        else reverse('portal_hb_actions_screen') if source == 'hb_actions'
        else reverse('portal_screen', kwargs={'screen': source})
    )
    order_reference = str(request.GET.get('order') or '')
    if source == 'batches' and re.fullmatch(r'(?:legacy:)?[0-9a-fA-F-]{36}', order_reference):
        context['case_history_back_url'] = reverse('portal_order_detail_screen', args=[order_reference])
    if request.htmx:
        return _portal_screen_fragment(request, 'case_history', context=context)
    return render(request, 'portal/portal_screen_full.html', context)


@portal_auth_required
@require_http_methods(["GET"])
def portal_navigation(request):
    """Render only links authorized for the authenticated Telegram staff member."""
    from core.services.portal_navigation import (
        get_portal_nav_groups,
        get_portal_nav_hubs,
        get_portal_nav_items,
        get_portal_pipeline_stages,
    )
    surface = request.GET.get('surface', 'sidebar')
    if surface not in {'sidebar', 'bottom', 'stages'}:
        surface = 'sidebar'
    active_screen = request.GET.get('active', 'dashboard')
    user = getattr(request, 'portal_user', None)
    access = getattr(request, 'portal_access', None)
    return render(request, 'portal/partials/navigation.html', {
        'nav_items': get_portal_nav_items(user, access=access),
        'nav_groups': get_portal_nav_groups(user, access=access),
        'nav_hubs': get_portal_nav_hubs(user, access=access, active_screen=active_screen),
        'pipeline_stages': get_portal_pipeline_stages(user, access=access, active_screen=active_screen),
        'active_screen': active_screen,
        'surface': surface,
    })


def _portal_setting_options(request, actor) -> dict:
    """Return the authenticated user's valid personal Portal configuration."""
    from report_delivery.services import can_manage, allowed_configurations
    from report_delivery.models import ReportSchedule
    from core.services.workflow_catalog import workflow_branch_names
    from core.services.portal_navigation import get_portal_nav_items
    from core.services.workflow_capabilities import has_capability

    access = getattr(request, 'portal_access', None)
    from payments.pricing import can_manage as can_manage_packages
    operations_settings = has_capability(
        actor, 'jawabu_portal', 'portal.settings.operations.view', access=access,
    )
    screens = [
        item for item in get_portal_nav_items(actor, access=access)
        if item['key'] != 'settings'
    ]
    staff_branches = {
        str(value).strip().casefold()
        for value in (access or {}).get('branches', [])
        if str(value).strip()
    }
    branches = workflow_branch_names('jawabu_portal')
    if staff_branches:
        branches = [branch for branch in branches if branch.casefold() in staff_branches]
    return {
        'screens': screens,
        'queues': [item for item in screens if item['key'] in PORTAL_QUEUE_FRAGMENT_CONFIG],
        'branches': branches,
        'review_statuses': [],
        # Settings is personal by default. Operational controls are an
        # IT/Operations-only surface; their own endpoints remain independently
        # capability-guarded.
        'operations_settings': operations_settings,
        'report_email': {
            'allowed': can_manage(actor),
            'enabled': bool(settings.REPORT_EMAIL_DELIVERY_ENABLED and settings.RESEND_API_KEY and settings.REPORT_EMAIL_FROM),
            'active_schedules': allowed_configurations(actor, ReportSchedule, workflow='jawabu_portal').filter(active=True).count() if can_manage(actor) else 0,
        },
        'operations': {
            'health': operations_settings and has_capability(actor, 'jawabu_portal', 'portal.health.read', access=access),
            'maintenance': operations_settings and has_capability(actor, 'jawabu_portal', 'portal.health.maintenance.manage', access=access),
            'payment_sequence': operations_settings and has_capability(actor, 'jawabu_portal', 'portal.payment.sequence.manage', access=access),
            'requisition_sequence': operations_settings and has_capability(actor, 'jawabu_portal', 'portal.requisition.sequence.manage', access=access),
            'payment_packages': can_manage_packages(actor, access),
            'tat_targets': has_capability(actor, 'jawabu_portal', 'portal.tat.targets.manage', access=access),
        },
    }


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_report_settings(request):
    from report_delivery.views import report_settings_response
    try:
        payload = json.loads(request.body or '{}')
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, TypeError):
        return JsonResponse({'ok': False, 'error': 'Review the report settings.'}, status=400)
    return report_settings_response(request.portal_user, 'jawabu_portal', payload)


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_report_send_now(request):
    """IT-only background reservation; no email provider calls in requests."""
    from django.core.exceptions import PermissionDenied, ValidationError
    from report_delivery.models import ReportSchedule
    from report_delivery.services import allowed_configurations, queue_schedule, require_manage
    actor = getattr(request, 'portal_user', None)
    try:
        require_manage(actor)
        if not settings.REPORT_EMAIL_DELIVERY_ENABLED or not settings.RESEND_API_KEY or not settings.REPORT_EMAIL_FROM:
            return JsonResponse({'ok': False, 'error': 'Report email delivery is not configured yet.'}, status=409)
        payload = json.loads(request.body or '{}')
        if not isinstance(payload, dict):
            raise ValueError
        key = payload.get('client_request_id') or payload.get('request_key')
        schedules = list(allowed_configurations(actor, ReportSchedule, workflow='jawabu_portal').filter(active=True).order_by('pk')[:51])
        if len(schedules) > 50:
            return JsonResponse({'ok': False, 'error': 'Choose individual schedules in Admin; this action supports up to 50.'}, status=400)
        deliveries = []
        with transaction.atomic():
            for schedule in schedules:
                deliveries.extend(queue_schedule(schedule.pk, actor=actor, request_key=key))
            from report_delivery.dispatch import wake_deliveries
            wake_deliveries(d.pk for d in deliveries)
        count = len(deliveries)
        return JsonResponse({'ok': True, 'queued': count, 'delivery_ids': [str(d.pk) for d in deliveries], 'message': f'Sending {count} report email(s). You can keep using the app.' if count else 'No active report schedules in your scope.'}, status=202)
    except PermissionDenied:
        return JsonResponse({'ok': False, 'error': 'Portal IT access is required.'}, status=403)
    except (ValueError, TypeError, ValidationError):
        return JsonResponse({'ok': False, 'error': 'Review approved recipients and report scope in Admin, then try again.'}, status=400)


def _portal_workspace_options(request, actor) -> dict:
    """Flatten settings options into a stable service-validation contract."""
    values = _portal_setting_options(request, actor)
    return {
        'screens': [item['key'] for item in values['screens']],
        'queues': [item['key'] for item in values['queues']],
        'branches': values['branches'],
        'review_statuses': [item['value'] for item in values['review_statuses']],
    }


def _portal_workspace_access_error(request):
    """Keep paused personal-workspace data unavailable outside the IT role."""
    return _portal_capability_error(request, 'portal.workspace.manage')


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET", "POST"])
def portal_settings(request):
    """Read or save the authenticated user's Portal-only preferences."""
    actor = getattr(request, 'portal_user', None)
    if actor is None:
        return JsonResponse({'ok': False, 'error': 'Your Portal staff account could not be resolved.'}, status=403)
    from core.services.miniapp_settings import account_summary_payload, preference_payload, update_preference
    from core.services.table_layouts import catalogue

    if request.method == 'GET':
        return JsonResponse({'ok': True, 'data': {
            'personal': preference_payload(actor, 'jawabu_portal'),
            'table_catalogue': catalogue(actor, 'jawabu_portal', getattr(request, 'portal_access', None)),
            'account': account_summary_payload(
                actor,
                'jawabu_portal',
                roles=(getattr(request, 'portal_access', None) or {}).get('roles', []),
                branches=(getattr(request, 'portal_access', None) or {}).get('branches', []),
                products=(getattr(request, 'portal_access', None) or {}).get('products', []),
            ),
            **_portal_setting_options(request, actor),
        }})
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Settings request must be valid JSON.'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'Settings request must be a JSON object.'}, status=400)
    try:
        preferences = payload.get('preferences') or {}
        if not isinstance(preferences, dict):
            raise ValueError('Preferences must be a JSON object.')
        options = _portal_setting_options(request, actor)
        allowed_screens = {item['key'] for item in options['screens']}
        allowed_queues = {item['key'] for item in options['queues']}
        allowed_branches = {str(value).strip().casefold(): str(value).strip() for value in options['branches']}
        default_screen = str(preferences.get('default_screen') or '').strip()
        filters = preferences.get('default_filters') or {}
        if default_screen and default_screen not in allowed_screens:
            raise ValueError('Choose a landing screen available to your Portal access.')
        if not isinstance(filters, dict):
            raise ValueError('Saved filters must be a JSON object.')
        queue = str(filters.get('queue') or '').strip()
        branch = str(filters.get('branch') or '').strip()
        if queue and queue not in allowed_queues:
            raise ValueError('Choose a work queue available to your Portal access.')
        if branch and branch.casefold() not in allowed_branches:
            raise ValueError('Choose a branch within your Portal access scope.')
        if filters.get('status'):
            filters = {**filters, 'status': ''}
            preferences = {**preferences, 'default_filters': filters}
        if branch:
            preferences = {
                **preferences,
                'default_filters': {**filters, 'branch': allowed_branches[branch.casefold()]},
            }
        return JsonResponse({'ok': True, 'data': update_preference(actor, 'jawabu_portal', preferences,
            expected_layouts=payload.get('expected_table_layouts'))})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


def _portal_delegation_payload(delegation) -> dict:
    """Serialize a staff-only delegation record without exposing profile metadata."""
    return {
        'id': str(delegation.pk),
        'delegate': delegation.delegate.get_full_name() or delegation.delegate.get_username(),
        'gate': delegation.gate,
        'gate_label': delegation.get_gate_display(),
        'branch': delegation.branch,
        'product': delegation.product,
        'reason': delegation.reason,
        'authorized_by': delegation.authorized_by.get_full_name() or delegation.authorized_by.get_username(),
        'starts_at': delegation.starts_at.isoformat(),
        'expires_at': delegation.expires_at.isoformat(),
        'active': delegation.active,
        'revoked_at': delegation.revoked_at.isoformat() if delegation.revoked_at else '',
        'revocation_reason': delegation.revocation_reason,
    }


def _portal_delegation_candidates(access, actor) -> list[dict]:
    """Return staff candidates with only the branch scopes the issuer may grant."""
    from django.contrib.auth import get_user_model
    from core.services.workflow_catalog import workflow_branch_names
    from core.services.telegram_identity import user_access

    def scope_values(snapshot) -> set[str]:
        return {
            str(value).strip().casefold()
            for value in (snapshot or {}).get('branches', [])
            if str(value).strip()
        }

    def has_global_scope(snapshot) -> bool:
        return any(not str(getattr(grant, 'branch', '') or '').strip() for grant in (snapshot or {}).get('grants', []))

    configured = [
        str(value).strip() for value in workflow_branch_names('jawabu_portal')
        if str(value).strip()
    ]
    issuer_branches = scope_values(access)
    issuer_global = has_global_scope(access)
    candidates = []
    users = get_user_model().objects.filter(
        is_active=True,
        access_grants__workflow='jawabu_portal',
        access_grants__active=True,
    ).distinct().order_by('first_name', 'last_name', 'username')
    for user in users:
        if user.pk == actor.pk:
            continue
        delegate_access = user_access(user, 'jawabu_portal')
        delegate_branches = scope_values(delegate_access)
        delegate_global = has_global_scope(delegate_access)
        permitted_branches = [
            branch for branch in configured
            if (issuer_global or branch.casefold() in issuer_branches)
            and (delegate_global or branch.casefold() in delegate_branches)
        ]
        if not permitted_branches and not (issuer_global and delegate_global):
            continue
        candidates.append({
            'id': str(user.pk),
            'label': user.get_full_name() or user.get_username(),
            'branches': permitted_branches,
            'all_branches': issuer_global and delegate_global,
        })
    return candidates


def _portal_visible_delegations(queryset, access) -> list:
    """Prevent a branch-scoped Business Admin seeing another branch's authority."""
    from core.services.jawabu_approvals import delegation_is_within_authorization_scope

    return [item for item in queryset if delegation_is_within_authorization_scope(item, access)]


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET", "POST"])
def portal_approval_delegations(request):
    """List or create the existing time-boxed Portal approval delegations."""
    access_error = _portal_capability_error(request, 'portal.approval.delegation.authorize')
    if access_error:
        return access_error
    from core.models import JawabuApprovalDelegation
    from core.services.jawabu_approvals import create_delegation

    actor = request.portal_user
    access = request.portal_access
    if request.method == 'GET':
        active = _portal_visible_delegations(JawabuApprovalDelegation.objects.select_related('delegate', 'authorized_by').filter(
            revoked_at__isnull=True, expires_at__gt=timezone.now(),
        ).order_by('expires_at'), access)
        history = _portal_visible_delegations(
            JawabuApprovalDelegation.objects.select_related('delegate', 'authorized_by').exclude(
                pk__in=[item.pk for item in active],
            ).order_by('-starts_at')[:50],
            access,
        )[:10]
        return JsonResponse({'ok': True, 'data': {
            'delegates': _portal_delegation_candidates(access, actor),
            'gates': [
                {'value': value, 'label': label}
                for value, label in JawabuApprovalDelegation.GATE_CHOICES
            ],
            'active': [_portal_delegation_payload(item) for item in active],
            'history': [_portal_delegation_payload(item) for item in history],
        }})
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Delegation request must be valid JSON.'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'Delegation request must be a JSON object.'}, status=400)
    from django.contrib.auth import get_user_model
    try:
        delegate = get_user_model().objects.filter(pk=str(payload.get('delegate_id') or '')).first()
    except (TypeError, ValueError):
        delegate = None
    expiry = parse_datetime(str(payload.get('expires_at') or '').strip())
    if expiry is None:
        return JsonResponse({'ok': False, 'error': 'Choose a valid delegation expiry date and time.'}, status=400)
    if timezone.is_naive(expiry):
        expiry = timezone.make_aware(expiry, timezone.get_current_timezone())
    try:
        delegation = create_delegation(
            delegate=delegate,
            gate=str(payload.get('gate') or '').strip(),
            authorized_by=actor,
            authorization_access=access,
            branch=str(payload.get('branch') or '').strip(),
            expires_at=expiry,
            reason=str(payload.get('reason') or '').strip(),
        )
    except ValidationError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'data': _portal_delegation_payload(delegation)}, status=201)


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_approval_delegation_revoke(request, delegation_id: str):
    """Revoke one active temporary approval delegation with an audit reason."""
    access_error = _portal_capability_error(request, 'portal.approval.delegation.authorize')
    if access_error:
        return access_error
    from core.models import JawabuApprovalDelegation
    from core.services.jawabu_approvals import revoke_delegation

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Revocation request must be valid JSON.'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'Revocation request must be a JSON object.'}, status=400)
    if not JawabuApprovalDelegation.objects.filter(pk=delegation_id).exists():
        return JsonResponse({'ok': False, 'error': 'Delegation not found.'}, status=404)
    try:
        delegation = revoke_delegation(
            delegation_id=delegation_id,
            actor=request.portal_user,
            access=request.portal_access,
            reason=str(payload.get('reason') or '').strip(),
        )
    except ValidationError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'data': _portal_delegation_payload(delegation)})


def _portal_workspace_payload(request, actor, *, include_summary: bool = False) -> dict:
    """Project private workspace metadata through the user's live Portal scope."""
    from core.models import JawabuFarmerMaster, PortalCaseWorkspace
    from core.services.portal_workspace import workspace_payload

    accessible = _apply_county_branch_filters(
        JawabuFarmerMaster.objects.all(), request, capability='portal.workspace.manage',
    )
    # Only workspace rows need availability resolution. Do not materialize every
    # case ID just to render a staff member's private shortcuts.
    workspace_farmer_ids = PortalCaseWorkspace.objects.filter(user=actor).values('farmer_id')
    accessible_ids = accessible.filter(pk__in=workspace_farmer_ids).values_list('pk', flat=True)
    options = _portal_workspace_options(request, actor)
    payload = workspace_payload(
        user=actor, accessible_farmer_ids=accessible_ids, options=options,
    )
    if include_summary:
        from core.services.workflow_sla import jawabu_sla_candidates

        startup = payload.get('startup_view')
        queue_key = str((startup or {}).get('queue') or (startup or {}).get('screen') or '')
        default_count = None
        if queue_key in PORTAL_QUEUE_FRAGMENT_CONFIG:
            params = request.GET.copy()
            filters = (startup or {}).get('filters') or {}
            if filters.get('branch'):
                params['branch'] = str(filters['branch'])
            if filters.get('status'):
                params['stage'] = str(filters['status'])
            queryset, _config = _portal_queue_queryset(queue_key, request, params=params)
            default_count = queryset.count() if queryset is not None else None
        overdue = jawabu_sla_candidates(queryset=accessible.filter(status='active'))
        payload['summary'].update({
            'default_view_label': (startup or {}).get('name') or 'Portal default',
            'default_view_count': default_count,
            'overdue_count': len(overdue),
        })
    return payload


def _portal_workspace_json_body(request):
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, ValueError):
        return None, JsonResponse({'ok': False, 'error': 'Workspace request must be valid JSON.'}, status=400)
    if not isinstance(payload, dict):
        return None, JsonResponse({'ok': False, 'error': 'Workspace request must be a JSON object.'}, status=400)
    return payload, None


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET"])
def portal_workspace(request):
    """Return the current user's private, live-authorized Portal workspace."""
    actor = getattr(request, 'portal_user', None)
    if actor is None:
        return JsonResponse({'ok': False, 'error': 'Your Portal staff account could not be resolved.'}, status=403)
    access_error = _portal_workspace_access_error(request)
    if access_error:
        return access_error
    include_summary = str(request.GET.get('summary') or '').strip().casefold() in {'1', 'true', 'yes'}
    return JsonResponse({
        'ok': True,
        'data': _portal_workspace_payload(request, actor, include_summary=include_summary),
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_workspace_views(request):
    """Create one user-owned Portal view from the currently visible context."""
    actor = getattr(request, 'portal_user', None)
    access_error = _portal_workspace_access_error(request)
    if access_error:
        return access_error
    payload, error_response = _portal_workspace_json_body(request)
    if error_response:
        return error_response
    from core.services.portal_workspace import PortalWorkspaceError, create_saved_view, serialize_saved_view

    try:
        view = create_saved_view(
            user=actor, payload=payload, options=_portal_workspace_options(request, actor),
        )
    except PortalWorkspaceError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'data': serialize_saved_view(view, options=_portal_workspace_options(request, actor)),
    }, status=201)


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["PATCH", "DELETE"])
def portal_workspace_view_detail(request, view_id: str):
    """Edit or remove one private saved view; never alter another staff member's view."""
    actor = getattr(request, 'portal_user', None)
    access_error = _portal_workspace_access_error(request)
    if access_error:
        return access_error
    from core.services.portal_workspace import (
        PortalWorkspaceError, delete_saved_view, rename_saved_view, serialize_saved_view,
        update_saved_view,
    )

    if request.method == 'DELETE':
        try:
            delete_saved_view(user=actor, view_id=view_id)
        except PortalWorkspaceError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=404)
        return JsonResponse({'ok': True})
    payload, error_response = _portal_workspace_json_body(request)
    if error_response:
        return error_response
    try:
        view = (
            update_saved_view(
                user=actor, view_id=view_id, payload=payload,
                options=_portal_workspace_options(request, actor),
            )
            if {'screen', 'queue', 'filters', 'ordering'}.intersection(payload)
            else rename_saved_view(user=actor, view_id=view_id, name=payload.get('name'))
        )
    except PortalWorkspaceError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'data': serialize_saved_view(view, options=_portal_workspace_options(request, actor)),
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_workspace_view_activate(request, view_id: str):
    """Validate and return one saved view before client-side navigation applies it."""
    actor = getattr(request, 'portal_user', None)
    access_error = _portal_workspace_access_error(request)
    if access_error:
        return access_error
    from core.services.portal_workspace import PortalWorkspaceError, activate_saved_view, serialize_saved_view

    try:
        view = activate_saved_view(user=actor, view_id=view_id, options=_portal_workspace_options(request, actor))
    except PortalWorkspaceError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'data': serialize_saved_view(view, options=_portal_workspace_options(request, actor)),
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_workspace_view_startup(request, view_id: str):
    """Set one currently valid private view as the user's Portal startup context."""
    actor = getattr(request, 'portal_user', None)
    access_error = _portal_workspace_access_error(request)
    if access_error:
        return access_error
    from core.services.portal_workspace import PortalWorkspaceError, serialize_saved_view, set_startup_view

    try:
        view = set_startup_view(user=actor, view_id=view_id, options=_portal_workspace_options(request, actor))
    except PortalWorkspaceError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'data': serialize_saved_view(view, options=_portal_workspace_options(request, actor)),
    })


def _portal_workspace_farmer(request, farmer_id: str):
    from core.models import JawabuFarmerMaster

    workspace_error = _portal_workspace_access_error(request)
    if workspace_error:
        return None, workspace_error
    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if farmer is None:
        return None, JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    access_error = _portal_read_access_error(request, farmer)
    if access_error:
        return None, access_error
    return farmer, None


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_workspace_case_pin(request, farmer_id: str):
    """Pin one currently accessible case in the authenticated user's workspace."""
    farmer, error_response = _portal_workspace_farmer(request, farmer_id)
    if error_response:
        return error_response
    from core.services.portal_workspace import PortalWorkspaceError, pin_case

    try:
        item = pin_case(user=request.portal_user, farmer=farmer)
    except PortalWorkspaceError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'data': {'farmer_id': str(item.farmer_id), 'pinned': item.pinned}})


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_workspace_case_unpin(request, farmer_id: str):
    """Remove one private pin while retaining any in-window recent activity."""
    farmer, error_response = _portal_workspace_farmer(request, farmer_id)
    if error_response:
        return error_response
    from core.services.portal_workspace import PortalWorkspaceError, unpin_case

    try:
        item = unpin_case(user=request.portal_user, farmer=farmer)
    except PortalWorkspaceError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'data': {'farmer_id': str(item.farmer_id), 'pinned': item.pinned}})


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_workspace_recents_clear(request):
    """Hide current recents without deleting their short investigation-retention window."""
    access_error = _portal_workspace_access_error(request)
    if access_error:
        return access_error
    from core.services.portal_workspace import dismiss_recent_cases

    count = dismiss_recent_cases(user=request.portal_user)
    return JsonResponse({'ok': True, 'data': {'dismissed_count': count}})


# ── Dashboard ─────────────────────────────────────────────────────────────────

@csrf_exempt
@require_http_methods(["GET"])
def portal_dashboard(request):
    """GET /api/portal/dashboard/ — scoped operational action dashboard."""
    access_error = _portal_read_access_error(request, capability='portal.dashboard.view')
    if access_error:
        return access_error
    from core.services.portal_dashboard import dashboard_payload
    payload = dashboard_payload(
        getattr(request, 'portal_user', None),
        access=getattr(request, 'portal_access', None),
        notification_page=request.GET.get('notification_page', 1),
        notifications_only=request.GET.get('notifications_only') == '1',
    )
    return JsonResponse({'ok': True, 'calculated_at': timezone.now().isoformat(), **payload})


@csrf_exempt
@require_http_methods(["GET"])
def portal_performance(request):
    access_error = _portal_read_access_error(request, capability='portal.performance.view')
    if access_error:
        return access_error
    from core.services.workflow_capabilities import effective_capability_keys
    from core.services.portal_recognition import portal_recognition_payload
    user = getattr(request, 'portal_user', None)
    access = getattr(request, 'portal_access', None)
    capabilities = effective_capability_keys(user, 'jawabu_portal', access=access)
    try:
        data = portal_recognition_payload(
            user, access=access, period=str(request.GET.get('period') or ''),
            period_kind=str(request.GET.get('period_kind') or 'month'),
            view=str(request.GET.get('view') or 'people'),
            branch=str(request.GET.get('branch') or ''),
            product=str(request.GET.get('product') or ''),
            page=request.GET.get('page') or 1,
            include_people='portal.performance.people.view' in capabilities,
            awaiting_page=request.GET.get('awaiting_page'),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'message': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'data': data})


# ── Meta / dropdown lists ─────────────────────────────────────────────────────

PORTAL_JBL_VISIT_DRAFT_FIELDS = (
    'jbl-date',
    'jbl-status',
    'jbl-visit-occurred',
    'jbl-next-visit-date',
    'jbl-repayment-day',
    'jbl-repayment-tenor', 'jbl-instalment', 'jbl-no-instalment', 'jbl-package', 'jbl-package-version',
    'jbl-reason-code',
    'jbl-officer',
    'jbl-county',
    'jbl-sub-county',
    'jbl-village',
    'jbl-comment',
    'jbl-lat',
    'jbl-lng',
    'jbl-location-unavailable',
)


@csrf_exempt
@require_http_methods(["GET"])
def portal_meta(request):
    from payments.pricing import packages
    access_error = _portal_any_capability_error(request)
    if access_error:
        return access_error
    """GET /api/portal/meta/ — lookup lists for Mini App dropdowns."""
    from core.models import JawabuApprovalDelegation, JawabuFarmerMaster
    from core.services.location_catalog import location_options
    from core.services.access_control import policy_version
    from core.services.jawabu_pipeline import JBL_VISIT_OUTCOMES, jbl_visit_requirements
    location_catalog = location_options(
        user=getattr(request, 'portal_user', None),
        access=getattr(request, 'portal_access', None),
    )
    branches = [item['name'] for item in location_catalog['branches']]
    delegation_gates = []
    portal_user = getattr(request, 'portal_user', None)
    if portal_user:
        delegation_gates = list(JawabuApprovalDelegation.objects.filter(
            delegate=portal_user, starts_at__lte=timezone.now(),
            expires_at__gt=timezone.now(), revoked_at__isnull=True,
        ).values_list('gate', flat=True).distinct())
    capabilities = _portal_capabilities(request)
    actor_name = ''
    actor_roles = []
    if portal_user:
        actor_name = portal_user.get_full_name().strip() or portal_user.get_username()
        actor_roles = list((getattr(request, 'portal_access', None) or {}).get('roles', []))
    from core.services.portal_permissions import portal_capability_scope
    capability_scopes = {
        capability: portal_capability_scope(
            portal_user, capability, access=getattr(request, 'portal_access', None),
        )
        for capability in capabilities
    }
    carto_key = str(getattr(settings, 'CARTO_BASEMAP_API_KEY', '') or '').strip()
    carto_key_query = f'?key={quote(carto_key, safe="")}' if carto_key else ''
    from django.utils.crypto import salted_hmac
    report_session_key = salted_hmac('portal-report-preferences', json.dumps(
        [str(portal_user.pk), policy_version(), capability_scopes], sort_keys=True,
    )).hexdigest() if portal_user else ''
    from core.services.jawabu_approvals import REASON_CODES, REJECTED_REASONS, DEFERRED_REASONS

    response = JsonResponse({
        'ok': True,
        'business_date': timezone.localdate().isoformat(),
        'branches': branches,
        'counties': [item['name'] for item in location_catalog['counties']],
        'location_catalog': location_catalog,
        'payment_packages': packages(),
        'jbl_visit_current_statuses': [c[0] for c in JawabuFarmerMaster.JBL_VISIT_STATUS_CHOICES],
        'jbl_visit_statuses': [
            'Visited, Awaiting Credit Analysis', 'Rescheduled', 'Deferred / On Hold',
            'Rejected by JBL', 'Opted for Cash', 'Opted for Other Partner',
        ],
        'jbl_visit_draft_fields': list(PORTAL_JBL_VISIT_DRAFT_FIELDS),
        'jbl_visit_requirements': {status: jbl_visit_requirements(status, visit_occurred=False)
                                   for status in JBL_VISIT_OUTCOMES},
        'credit_decisions': [c[0] for c in JawabuFarmerMaster.CREDIT_DECISION_CHOICES],
        'approval_reasons': [
            {'value': value, 'label': label} for value, label in REASON_CODES
        ],
        'pipeline_reasons': {
            'rejected': [{'value': value, 'label': label} for value, label in REJECTED_REASONS],
            'deferred': [{'value': value, 'label': label} for value, label in DEFERRED_REASONS],
        },
        'imab_created_options': ['Yes', 'No', 'Pending'],
        'final_decisions': [c[0] for c in JawabuFarmerMaster.FINAL_DECISION_CHOICES],
        'approval_delegation_gates': delegation_gates,
        'capabilities': capabilities,
        'actor': {'name': actor_name, 'roles': actor_roles},
        'report_session_key': report_session_key,
        'capability_scopes': capability_scopes,
        'access_policy_version': policy_version(),
        'carto_basemaps': {
            'enabled': bool(carto_key),
            'light_url': (
                'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/'
                f'{{z}}/{{x}}/{{y}}{{r}}.png{carto_key_query}'
                if carto_key else ''
            ),
            'dark_url': (
                'https://{s}.basemaps.cartocdn.com/dark_all/'
                f'{{z}}/{{x}}/{{y}}{{r}}.png{carto_key_query}'
                if carto_key else ''
            ),
        },
        'jbl_visit_media_max_bytes': int(getattr(settings, 'MEDIA_MAX_FILE_SIZE_MB', 20) or 20) * 1024 * 1024,
        'jbl_visit_media_max_files': max(1, int(getattr(settings, 'PORTAL_JBL_VISIT_MAX_FILES', 6) or 6)),
        'jbl_visit_media_max_total_bytes': max(
            1,
            int(getattr(settings, 'PORTAL_JBL_VISIT_MAX_TOTAL_UPLOAD_MB', 40) or 40),
        ) * 1024 * 1024,
        'voice_input': {
            'enabled': bool(
                getattr(settings, 'PORTAL_VOICE_INPUT_ENABLED', False)
                and getattr(settings, 'PORTAL_VOICE_PROVIDER', '') == 'groq'
                and getattr(settings, 'GROQ_API_KEY', '')
            ),
            'max_seconds': max(1, int(getattr(settings, 'PORTAL_VOICE_MAX_SECONDS', 30) or 30)),
            'fields': ['jbl_visit_comment', 'credit_decision_comment', 'final_decision_comment'],
        },
    })
    response['Cache-Control'] = 'private, no-store, max-age=0'
    return response


@csrf_exempt
@require_http_methods(['GET'])
def portal_location_options(request):
    """Return access-scoped dependent branch/county/sub-county choices."""
    access_error = _portal_any_capability_error(request)
    if access_error:
        return access_error
    from core.services.location_catalog import LocationCatalogError, location_options
    try:
        payload = location_options(
            user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            branch_value=request.GET.get('branch', ''),
            county_value=request.GET.get('county', ''),
        )
    except LocationCatalogError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    if request.GET.get('lead'):
        from portal_reminders.teams import eco_county
        payload['eco_county'] = eco_county(_portal_payment_group(request), 'EcoConserve')
    return JsonResponse({'ok': True, **payload})


def _portal_voice_error_response(exc):
    payload = {'ok': False, 'error': str(exc), 'code': getattr(exc, 'code', 'invalid_request')}
    retry_after = getattr(exc, 'retry_after', None)
    if retry_after:
        payload['retry_after'] = retry_after
    return JsonResponse(payload, status=getattr(exc, 'status', 400))


@csrf_exempt  # The shared Portal wrapper verifies Telegram initData and resolves the staff user.
@require_http_methods(['POST'])
def portal_voice_transcription(request, farmer_id: str):
    """Create a transcription from a new recording or an owned retry recording."""
    from core.models import JawabuFarmerMaster, PortalVoiceTranscriptionAttempt
    from core.services.portal_voice import VoiceInputError, create_transcription

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if farmer is None:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    field_name = str(request.POST.get('field_name') or '').strip()
    if field_name == PortalVoiceTranscriptionAttempt.FIELD_JBL_VISIT_COMMENT:
        access_error = _portal_capability_error(request, 'portal.jbl_visit.write', farmer)
    elif field_name == PortalVoiceTranscriptionAttempt.FIELD_FINAL_DECISION_COMMENT:
        access_error = _portal_approval_authority_error(request, farmer, 'final_review')
    elif field_name == PortalVoiceTranscriptionAttempt.FIELD_CREDIT_DECISION_COMMENT:
        access_error = _portal_approval_authority_error(request, farmer, 'credit')
    else:
        return JsonResponse({'ok': False, 'error': 'Voice input is not enabled for this field.', 'code': 'unsupported_field'}, status=400)
    if access_error:
        return access_error
    user = getattr(request, 'portal_user', None)
    if user is None:
        return JsonResponse({'ok': False, 'error': 'Your Portal staff account could not be resolved.'}, status=403)
    try:
        from core.services.portal_voice import cleanup_expired_transcriptions
        if PortalVoiceTranscriptionAttempt.objects.filter(expires_at__lte=timezone.now()).exclude(deletion_status='deleted').exists():
            cleanup_expired_transcriptions(limit=5)
    except Exception:
        logger.exception('Request-assisted Portal voice cleanup failed')
    request_id = _portal_request_id(request, request.POST.dict())
    source_attempt = None
    source_id = str(request.POST.get('retry_attempt_id') or '').strip()
    if source_id:
        source_attempt = PortalVoiceTranscriptionAttempt.objects.filter(pk=source_id).first()
        if source_attempt is None:
            return JsonResponse({'ok': False, 'error': 'That retry recording is no longer available.', 'code': 'not_found'}, status=404)
    uploaded = request.FILES.get('audio')
    if source_attempt is None and uploaded is None:
        return JsonResponse({'ok': False, 'error': 'A recording is required.', 'code': 'empty_audio'}, status=400)
    if uploaded is not None and uploaded.size > 5 * 1024 * 1024:
        return JsonResponse({'ok': False, 'error': 'The recording is too large.', 'code': 'audio_too_large'}, status=413)
    try:
        duration_ms = int(request.POST.get('duration_ms') or 0)
        attempt, replayed = create_transcription(
            user=user, farmer=farmer, field_name=field_name, request_id=request_id,
            duration_ms=duration_ms,
            audio=uploaded.read() if uploaded is not None else None,
            mime_type=(getattr(uploaded, 'content_type', '') if uploaded is not None else ''),
            source_attempt=source_attempt,
            language_mode=str(request.POST.get('language_mode') or ''),
        )
    except (TypeError, ValueError) as exc:
        if isinstance(exc, VoiceInputError):
            return _portal_voice_error_response(exc)
        return JsonResponse({'ok': False, 'error': 'Recording duration is invalid.', 'code': 'invalid_duration'}, status=400)
    return JsonResponse({
        'ok': attempt.status == attempt.STATUS_TRANSCRIBED,
        'transcription_id': str(attempt.id),
        'text': attempt.transcript,
        'status': attempt.status,
        'requested_language': attempt.requested_language,
        'detected_language': attempt.detected_language,
        'retry_available': bool(attempt.drive_file_id and attempt.expires_at > timezone.now()),
        'expires_at': attempt.expires_at.isoformat(),
        'idempotent_replay': replayed,
    })


@csrf_exempt  # The shared Portal wrapper verifies Telegram initData and ownership is checked below.
@require_http_methods(['POST'])
def portal_voice_transcription_cancel(request, attempt_id: str):
    from core.models import PortalVoiceTranscriptionAttempt
    from core.services.portal_voice import VoiceInputError, resolve_transcription

    attempt = PortalVoiceTranscriptionAttempt.objects.select_related('farmer').filter(pk=attempt_id).first()
    if attempt is None:
        return JsonResponse({'ok': False, 'error': 'Voice transcription not found.'}, status=404)
    field_name = attempt.field_name
    farmer = attempt.farmer
    if field_name == attempt.FIELD_JBL_VISIT_COMMENT:
        access_error = _portal_capability_error(request, 'portal.jbl_visit.write', farmer)
    else:
        access_error = _portal_approval_authority_error(request, farmer, 'final_review')
    if access_error:
        return access_error
    try:
        resolve_transcription(
            attempt_id=attempt_id, user=getattr(request, 'portal_user', None),
            farmer=farmer, field_name=field_name, accepted=False,
        )
    except VoiceInputError as exc:
        return _portal_voice_error_response(exc)
    return JsonResponse({'ok': True, 'status': 'cancelled'})


# ── Staged FarmUp / SysUp imports ────────────────────────────────────────────

def _portal_import_group_ids(request):
    """Return scoped Jawabu groups, or ``None`` when the grant is global."""
    access = getattr(request, 'portal_access', None) or {}
    if access.get('technical_override'):
        # A Django Superuser is the explicit technical break-glass authority.
        # It has no synthetic AccessGrant rows, so an empty grant list must
        # mean global access here rather than "no permitted group".
        return None
    grants = list(access.get('grants') or [])
    if not grants:
        return set()
    if any(getattr(grant, 'group_configuration_id', None) is None for grant in grants):
        return None
    return {
        group_id for group_id in (
            str(getattr(getattr(grant, 'group_configuration', None), 'group_id', '') or '').strip()
            for grant in grants
            if getattr(grant, 'group_configuration_id', None)
        ) if group_id
    }


def _portal_imports_queryset(request, *, include_archived: bool = False, import_kind: str | None = None):
    """Return import batches inside the caller's explicit group scope.

    Import files contain source-system customer data and have no branch until
    their separate commit workflow runs.  Group scope is therefore the only
    applicable AccessGrant scope at this staging boundary.
    """
    from core.models import JawabuFarmerUploadBatch

    queryset = JawabuFarmerUploadBatch.objects.select_related(
        'created_by', 'portal_archived_by',
    ).order_by('-created_at')
    if not include_archived:
        queryset = queryset.filter(is_portal_archived=False)
    if import_kind:
        queryset = queryset.filter(import_kind=import_kind)
    allowed_groups = _portal_import_group_ids(request)
    if allowed_groups is None:
        return queryset
    return queryset.filter(group_id__in=allowed_groups) if allowed_groups else queryset.none()


def _portal_import_in_scope(request, batch_id: str, *, include_archived: bool = True):
    """Find retained import evidence without allowing a cross-group lookup."""
    return _portal_imports_queryset(request, include_archived=include_archived).filter(pk=batch_id).first()


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET"])
def portal_imports(request):
    """List IT-only SysUp source-review batches."""
    access_error = _portal_read_access_error(request, capability='portal.imports.view')
    if access_error:
        return access_error
    from core.services.portal_imports import archive_operation_ids, serialize_import_batch

    batches = list(_portal_imports_queryset(request, import_kind='system_export')[:50])
    archive_operations = archive_operation_ids(batches)
    return JsonResponse({
        'ok': True,
        'batches': [
            serialize_import_batch(batch, archive_operation_id=archive_operations.get(str(batch.pk), ''))
            for batch in batches
        ],
        'review_only': False,
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_import_stage(request, kind: str):
    """Stage one SysUp source file; FarmUp has its own governed screen."""
    access_error = _portal_read_access_error(request, capability='portal.imports.view')
    if access_error:
        return access_error
    if str(kind or '').strip().lower() != 'sysup':
        return JsonResponse({'ok': False, 'error': 'FarmUp uploads belong on the FarmUp screen.'}, status=400)
    source_file = request.FILES.get('file')
    if source_file is None:
        return JsonResponse({'ok': False, 'error': 'Choose an import file before staging it.'}, status=400)
    try:
        from core.services.portal_imports import PortalImportError, serialize_import_batch, stage_portal_import

        request_id = _portal_request_id(request, request.POST.dict())
        batch, operation, replayed = stage_portal_import(
            kind=kind,
            filename=source_file.name,
            content=source_file.read(),
            request_id=request_id,
            actor=getattr(request, 'portal_user', None),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not stage Portal import kind=%s request_id=%s', kind, getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The import could not be staged. Check the file and retry.'}, status=502)
    return JsonResponse({
        'ok': True,
        'replayed': replayed,
        'batch': serialize_import_batch(batch),
        # The client makes one short follow-up request, so free Render does
        # not parse a source file and wait for Google Drive in the same worker.
        'archive_operation_id': str(operation.pk),
        'message': 'Import staged for review. No customer records have changed.',
    }, status=200 if replayed else 201)


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET"])
def portal_import_detail(request, batch_id: str):
    from core.models import JawabuFarmerMaster
    """Return one bounded page of parsed rows for the IT review surface."""
    access_error = _portal_read_access_error(request, capability='portal.imports.view')
    if access_error:
        return access_error
    batch = _portal_import_in_scope(request, batch_id)
    if batch is None:
        return JsonResponse({'ok': False, 'error': 'This staged import is unavailable in your scope.'}, status=404)
    if batch.import_kind != 'system_export':
        return JsonResponse({'ok': False, 'error': 'FarmUp batches belong on the FarmUp screen.'}, status=400)
    from core.services.portal_imports import (
        PortalImportError,
        archive_operation_ids,
        serialize_import_batch,
        source_table_page,
    )

    try:
        page = max(1, int(request.GET.get('page', '1')))
    except (TypeError, ValueError):
        page = 1
    page_size = 50
    # The Import review is deliberately source-preserving.  Do not build the
    # displayed table from ``parsed_rows``: those rows include normalised
    # values and internal matching/review metadata which are useful to command
    # workflows, but are not part of the uploaded file.
    total_rows = int(batch.total_rows or 0)
    start = (page - 1) * page_size
    if start >= total_rows and total_rows:
        page = max(1, (total_rows + page_size - 1) // page_size)
    try:
        source_table = source_table_page(batch, page=page, page_size=page_size)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=409)
    review_pages = max(1, (total_rows + page_size - 1) // page_size)
    payload = serialize_import_batch(
        batch,
        archive_operation_id=archive_operation_ids([batch]).get(str(batch.pk), ''),
    )
    payload['source_table'] = source_table
    payload['review_pagination'] = {
        'page': page,
        'page_size': page_size,
        'pages': review_pages,
        'total_rows': total_rows,
    }
    # The raw source remains available for evidence.  The separately exposed
    # review rows are the normalized, server-matched records that Operations
    # can approve or hold in the SysUp grid.
    from core.services.system_export import _candidate_snapshot
    payload['portal_revision'] = batch.portal_revision
    payload['review_rows'] = []
    for source_row in batch.parsed_rows or []:
        row = dict(source_row)
        ids = [candidate.get('id') for candidate in row.get('Match Candidates', [])]
        if row.get('Matched Farmer ID'):
            ids.append(row['Matched Farmer ID'])
        candidates = list(JawabuFarmerMaster.objects.filter(pk__in=ids))
        row['Match Candidates'] = [_candidate_snapshot(farmer, row=row) for farmer in candidates
            if not _portal_capability_error(request, 'portal.imports.commit', farmer)]
        payload['review_rows'].append(row)

    return JsonResponse({
        'ok': True,
        'batch': payload,
        'review_only': False,
    })


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_import_commit(request, batch_id: str):
    from core.models import JawabuFarmerMaster
    """Commit only the current, explicitly approved SysUp review rows."""
    access_error = _portal_read_access_error(request, capability='portal.imports.commit')
    if access_error:
        return access_error
    batch = _portal_import_in_scope(request, batch_id)
    if batch is None or batch.import_kind != 'system_export':
        return JsonResponse({'ok': False, 'error': 'This SysUp import is unavailable in your scope.'}, status=404)
    body = _portal_request_data(request)
    submitted = body.get('rows') or []
    if not isinstance(submitted, list):
        return JsonResponse({'ok': False, 'error': 'SysUp review rows are invalid. Reload and try again.'}, status=400)
    try:
        from core.services.sysup_review import commit_review
        def authorize(farmer):
            if _portal_capability_error(request, 'portal.imports.commit', farmer):
                raise ValueError('A selected case is outside your access scope.')
        batch, result = commit_review(batch.pk, submitted, revision=body.get('portal_revision'),
            request_id=_portal_request_id(request, body), actor=request.portal_user, authorize=authorize)
    except (ValueError, TypeError, JawabuFarmerMaster.DoesNotExist) as exc:
        return JsonResponse({'ok': False, 'error': str(exc) or 'Refresh SysUp and retry.'}, status=409)
    except Exception:
        logger.exception('Could not commit SysUp import batch=%s', batch_id)
        return JsonResponse({'ok': False, 'error': 'SysUp could not be committed. No uncommitted rows were changed; reload the review and try again.'}, status=502)
    from core.services.portal_imports import serialize_import_batch
    batch.refresh_from_db()
    return JsonResponse({
        'ok': bool(result.get('success')), 'result': result,
        'batch': serialize_import_batch(batch), 'review_rows': list(batch.parsed_rows or []),
    }, status=200 if result.get('success') else 409)


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_import_archive(request, batch_id: str):
    """Archive a retained staged import from the active Portal working list."""
    access_error = _portal_read_access_error(request, capability='portal.imports.view')
    if access_error:
        return access_error
    scoped_batch = _portal_import_in_scope(request, batch_id)
    if scoped_batch is None:
        return JsonResponse({'ok': False, 'error': 'This staged import is unavailable in your scope.'}, status=404)
    if scoped_batch.import_kind != 'system_export':
        return JsonResponse({'ok': False, 'error': 'FarmUp batches belong on the FarmUp screen.'}, status=400)
    payload = _portal_request_data(request)
    try:
        from core.services.portal_imports import (
            PortalImportError,
            archive_portal_import_working_list,
            serialize_import_batch,
        )

        batch, replayed = archive_portal_import_working_list(
            batch_id=batch_id,
            actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    return JsonResponse({
        'ok': True,
        'replayed': replayed,
        'batch': serialize_import_batch(batch),
        'message': (
            'This import is already archived from the active Imports list.'
            if replayed else
            'Import archived from the active list. Its source and review evidence remain retained.'
        ),
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_import_archive_attempt(request):
    """Perform one bounded Drive archive attempt for a staged source file."""
    access_error = _portal_read_access_error(request, capability='portal.imports.view')
    if access_error:
        return access_error
    payload = _portal_request_data(request)
    operation_id = str(payload.get('operation_id') or '').strip()
    if not operation_id:
        return JsonResponse({'ok': False, 'error': 'Import archive operation is required.'}, status=400)
    try:
        from core.models import IntegrationOperation
        from core.services.portal_imports import ARCHIVE_OPERATION, PortalImportError, SOURCE_MODEL, attempt_import_archive, serialize_import_batch

        operation = IntegrationOperation.objects.filter(pk=operation_id).first()
        scoped_batch = _portal_import_in_scope(request, operation.source_id) if operation else None
        if (
            operation is None
            or operation.source_model != SOURCE_MODEL
            or operation.operation_type != ARCHIVE_OPERATION
            or scoped_batch is None
            or scoped_batch.import_kind != 'system_export'
        ):
            return JsonResponse({'ok': False, 'error': 'This staged import is unavailable in your scope.'}, status=404)

        result = attempt_import_archive(operation_id)
        batch = result['batch']
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not archive Portal import operation_id=%s', operation_id)
        return JsonResponse({'ok': False, 'error': 'The Drive archive could not be completed. Retry from Imports.'}, status=502)
    return JsonResponse({
        'ok': bool(result.get('ok')),
        'batch': serialize_import_batch(batch),
        'replayed': bool(result.get('replayed')),
        'error': result.get('error', ''),
    }, status=200 if result.get('ok') else 502)


# ── Stage 2: JBL Visit queue ──────────────────────────────────────────────────

# ── Controlled Portal reporting ────────────────────────────────────────────

# Dedicated FarmUp intake ---------------------------------------------------

def _portal_farmup_in_scope(request, batch_id: str, *, include_archived: bool = True):
    return _portal_imports_queryset(
        request, include_archived=include_archived, import_kind='farmers',
    ).filter(pk=batch_id).first()


@portal_auth_required
@csrf_exempt
@require_http_methods(["GET"])
def portal_farmup_batches(request):
    access_error = _portal_read_access_error(request, capability='portal.farmup.view')
    if access_error:
        return access_error
    from core.services.portal_imports import archive_operation_ids, serialize_import_batch

    # FarmUp owns both the active working list and its retained batch history.
    batches = list(_portal_imports_queryset(
        request, include_archived=True, import_kind='farmers',
    ).filter(is_current_version=True)[:50])
    operations = archive_operation_ids(batches)
    return JsonResponse({
        'ok': True,
        'batches': [
            serialize_import_batch(batch, archive_operation_id=operations.get(str(batch.pk), ''))
            for batch in batches
        ],
    })


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_stage(request):
    access_error = _portal_read_access_error(request, capability='portal.farmup.stage')
    if access_error:
        return access_error
    source_file = request.FILES.get('file')
    if source_file is None:
        return JsonResponse({'ok': False, 'error': 'Choose a Farmers CSV before uploading.'}, status=400)
    if not str(request.POST.get('period') or '').strip():
        return JsonResponse({'ok': False, 'error': 'Choose the month represented by this FarmUp worklist.'}, status=400)
    try:
        from core.services.portal_imports import PortalImportConflict, PortalImportError, serialize_import_batch, stage_portal_import
        request_id = _portal_request_id(request, request.POST.dict())
        batch, operation, replayed = stage_portal_import(
            kind='farmup', filename=source_file.name, content=source_file.read(),
            request_id=request_id, actor=getattr(request, 'portal_user', None),
            allowed_group_ids=_portal_import_group_ids(request),
            period=request.POST.get('period'),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_upload_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True, 'replayed': replayed, 'batch': serialize_import_batch(batch),
        'archive_operation_id': str(operation.pk),
        'message': (
            'FarmUp CSV saved. Match the unfamiliar columns before reviewing rows.'
            if serialize_import_batch(batch).get('mapping_state') == 'needs_mapping'
            else 'FarmUp CSV parsed. Review the rows before committing.'
        ),
    }, status=200 if replayed else 201)


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_version(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.farmup.stage')
    if access_error:
        return access_error
    source_file = request.FILES.get('file')
    if source_file is None:
        return JsonResponse({'ok': False, 'error': 'Choose the updated Farmers CSV.'}, status=400)
    try:
        from core.services.portal_imports import (
            PortalImportConflict, PortalImportError, serialize_import_batch,
            stage_portal_farmup_version,
        )
        batch, operation, replayed = stage_portal_farmup_version(
            batch_id=batch_id, filename=source_file.name, content=source_file.read(),
            request_id=_portal_request_id(request, request.POST.dict()),
            actor=getattr(request, 'portal_user', None),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_revision_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    return JsonResponse({
        'ok': True, 'replayed': replayed, 'batch': serialize_import_batch(batch),
        'archive_operation_id': str(operation.pk),
        'message': 'Updated monthly CSV reconciled. Review additions and changes before committing.',
    }, status=200 if replayed else 201)


@portal_auth_required
@csrf_exempt
@require_http_methods(["GET"])
def portal_farmup_detail(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.farmup.view')
    if access_error:
        return access_error
    batch = _portal_farmup_in_scope(request, batch_id)
    if batch is None:
        return JsonResponse({'ok': False, 'error': 'This FarmUp batch is unavailable in your scope.'}, status=404)
    from core.services.portal_imports import (
        FARMUP_EDITABLE_FIELDS, archive_operation_ids, farmup_revision_token,
        serialize_import_batch,
    )
    if 'source_page' in request.GET:
        from core.services.portal_imports import source_table_page, PortalImportError
        try:
            pages = max(1, (int(batch.total_rows or 0) + 49) // 50)
            page = min(pages, max(1, int(request.GET.get('source_page') or 1)))
            return JsonResponse({'ok': True, 'source_table': source_table_page(batch, page=page, page_size=50),
                                 'pagination': {'page': page, 'pages': pages}})
        except (ValueError, PortalImportError) as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    payload = serialize_import_batch(
        batch, include_rows=True,
        archive_operation_id=archive_operation_ids([batch]).get(str(batch.pk), ''),
    )
    payload['revision_token'] = farmup_revision_token(batch)
    payload['editable_fields'] = list(FARMUP_EDITABLE_FIELDS)
    if payload.get('rows'):
        from core.services.portal_imports import validate_portal_farmup
        _validated_batch, validation, counts = validate_portal_farmup(
            batch_id=batch_id, rows=payload['rows'],
            revision_token=payload['revision_token'],
            allowed_group_ids=_portal_import_group_ids(request),
        )
        payload['validation'] = validation
        payload['review_counts'] = counts
    return JsonResponse({'ok': True, 'batch': payload})


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_mapping(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.farmup.stage')
    if access_error:
        return access_error
    payload = _portal_request_data(request)
    try:
        from core.services.portal_imports import (
            FARMUP_EDITABLE_FIELDS, PortalImportConflict, PortalImportError,
            apply_portal_farmup_mapping,
            archive_operation_ids, farmup_revision_token, serialize_import_batch,
        )
        batch, replayed = apply_portal_farmup_mapping(
            batch_id=batch_id, decisions=payload.get('mapping'),
            revision_token=str(payload.get('revision_token') or ''),
            request_id=_portal_request_id(request, payload),
            actor=getattr(request, 'portal_user', None),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_revision_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    response_batch = serialize_import_batch(
        batch, include_rows=True,
        archive_operation_id=archive_operation_ids([batch]).get(str(batch.pk), ''),
    )
    response_batch['revision_token'] = farmup_revision_token(batch)
    response_batch['editable_fields'] = list(FARMUP_EDITABLE_FIELDS)
    return JsonResponse({'ok': True, 'replayed': replayed, 'batch': response_batch})


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_validate(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.farmup.commit')
    if access_error:
        return access_error
    payload = _portal_request_data(request)
    try:
        from core.services.portal_imports import (
            PortalImportConflict, PortalImportError, validate_portal_farmup,
        )
        _batch, rows, counts = validate_portal_farmup(
            batch_id=batch_id, rows=payload.get('rows'),
            revision_token=str(payload.get('revision_token') or ''),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_revision_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    return JsonResponse({'ok': True, 'rows': rows, 'counts': counts})


@portal_auth_required
@csrf_exempt
@require_http_methods(["GET"])
def portal_farmup_repair_preview(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.publication.retry')
    if access_error:
        return access_error
    try:
        from core.services.portal_imports import (
            PortalImportConflict, PortalImportError, farmup_repair_preview,
        )
        _batch, preview, _farmers = farmup_repair_preview(
            batch_id=batch_id,
            revision_token=str(request.GET.get('revision_token') or ''),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_revision_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    return JsonResponse({'ok': True, 'preview': preview})


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_repair(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.publication.retry')
    if access_error:
        return access_error
    payload = _portal_request_data(request)
    try:
        from core.services.portal_imports import (
            PortalImportConflict, PortalImportError, farmup_revision_token,
            repair_portal_farmup, serialize_import_batch,
        )
        batch, result, replayed = repair_portal_farmup(
            batch_id=batch_id,
            revision_token=str(payload.get('revision_token') or ''),
            request_id=_portal_request_id(request, payload),
            actor=getattr(request, 'portal_user', None),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_revision_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    response_batch = serialize_import_batch(batch)
    response_batch['revision_token'] = farmup_revision_token(batch)
    return JsonResponse({
        'ok': True, 'replayed': replayed, 'result': result, 'batch': response_batch,
        'publications': list(result.get('publications') or []),
    })


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_commit(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.farmup.commit')
    if access_error:
        return access_error
    payload = _portal_request_data(request)
    try:
        from core.services.portal_imports import (
            PortalImportConflict, PortalImportError, commit_portal_farmup,
            farmup_revision_token, serialize_import_batch,
        )
        batch, result, replayed = commit_portal_farmup(
            batch_id=batch_id, rows=payload.get('rows'),
            revision_token=str(payload.get('revision_token') or ''),
            request_id=_portal_request_id(request, payload),
            actor=getattr(request, 'portal_user', None),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'farmup_revision_conflict'}, status=409)
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=404 if 'unavailable' in str(exc) else 400)
    response_batch = serialize_import_batch(batch, include_rows=True)
    response_batch['revision_token'] = farmup_revision_token(batch)
    return JsonResponse({
        'ok': True, 'replayed': replayed, 'result': result, 'batch': response_batch,
        'publications': list(result.get('publications') or []),
    })


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_archive(request, batch_id: str):
    access_error = _portal_read_access_error(request, capability='portal.farmup.stage')
    if access_error:
        return access_error
    if _portal_farmup_in_scope(request, batch_id) is None:
        return JsonResponse({'ok': False, 'error': 'This FarmUp batch is unavailable in your scope.'}, status=404)
    payload = _portal_request_data(request)
    try:
        from core.services.portal_imports import PortalImportError, archive_portal_import_working_list, serialize_import_batch
        batch, replayed = archive_portal_import_working_list(
            batch_id=batch_id, actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
            allowed_group_ids=_portal_import_group_ids(request),
        )
    except PortalImportError as exc:
        return JsonResponse({'ok': False, 'code': 'portal_import_invalid', 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'replayed': replayed, 'batch': serialize_import_batch(batch)})


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_farmup_archive_attempt(request):
    access_error = _portal_read_access_error(request, capability='portal.farmup.stage')
    if access_error:
        return access_error
    payload = _portal_request_data(request)
    operation_id = str(payload.get('operation_id') or '').strip()
    from core.models import IntegrationOperation
    from core.services.portal_imports import ARCHIVE_OPERATION, SOURCE_MODEL, attempt_import_archive, serialize_import_batch
    operation = IntegrationOperation.objects.filter(pk=operation_id).first()
    if (
        operation is None or operation.source_model != SOURCE_MODEL
        or operation.operation_type != ARCHIVE_OPERATION
        or _portal_farmup_in_scope(request, operation.source_id) is None
    ):
        return JsonResponse({'ok': False, 'error': 'This FarmUp archive is unavailable in your scope.'}, status=404)
    result = attempt_import_archive(operation_id)
    return JsonResponse({
        'ok': bool(result.get('ok')), 'batch': serialize_import_batch(result['batch']),
        'replayed': bool(result.get('replayed')), 'error': result.get('error', ''),
    }, status=200 if result.get('ok') else 502)


def _portal_report_or_404(report_id: str):
    """Fetch a Portal report with its bounded chart configuration."""
    from core.models import PortalReportDefinition

    return PortalReportDefinition.objects.prefetch_related('charts').filter(pk=report_id).first()


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET"])
def portal_reports_catalogue(request):
    """Return the server-owned field catalogue for the IT reporting builder."""
    access_error = _portal_read_access_error(request, capability='portal.reports.view')
    if access_error:
        return access_error
    from core.services.portal_reporting import catalogue_payload

    return JsonResponse({'ok': True, 'catalogue': catalogue_payload()})


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_report_preview(request):
    """Return one scoped, unsaved chart aggregate for the IT report builder."""
    access_error = _portal_read_access_error(request, capability='portal.reports.manage')
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, preview_chart

    payload = _portal_request_data(request)
    try:
        preview = preview_chart(
            configuration=payload.get('configuration'),
            chart=payload.get('chart'),
            user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not preview Portal report chart request_id=%s', getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The chart preview could not be prepared. Please retry.'}, status=500)
    # Preview is an authenticated, read-only convenience. It intentionally
    # creates no report definition or audit event; saved runs remain audited.
    return JsonResponse({'ok': True, 'preview': preview})


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_curated_report(request):
    """Run one server-owned, scoped Portal report preset."""
    access_error = _portal_read_access_error(request, capability='portal.reports.view')
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, record_curated_run, run_curated_report

    payload = _portal_request_data(request)
    try:
        result = run_curated_report(
            preset=str(payload.get('preset') or 'pipeline'), filters=payload.get('filters') or {},
            user=getattr(request, 'portal_user', None), access=getattr(request, 'portal_access', None),
            page=payload.get('page', 1),
        )
        record_curated_run(
            preset=result['preset'], actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload), result_count=result['total_rows'],
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not run curated Portal report request_id=%s', getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The report could not be prepared. Please retry.'}, status=500)
    return JsonResponse({'ok': True, 'result': result})


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_curated_report_export(request):
    """Export the exact fixed preset and filters used in the workspace."""
    access_error = _portal_read_access_error(request, capability='portal.reports.view')
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, export_curated_report, record_curated_run

    payload = _portal_request_data(request)
    preset = str(payload.get('preset') or 'pipeline')
    if payload.get('prepare_download'):
        token = TimestampSigner(salt='portal-curated-report-download').sign(json.dumps({
            'preset': preset,
            'filters': payload.get('filters') or {},
            'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
        }, separators=(',', ':'), sort_keys=True))
        return JsonResponse({
            'ok': True,
            'download_url': request.build_absolute_uri(
                f'/api/portal/reports/workspace/download/{quote(token, safe="")}/'
            ),
            'filename': f'portal-{preset}-report.xlsx',
        })
    try:
        workbook = export_curated_report(
            preset=preset, filters=payload.get('filters') or {},
            user=getattr(request, 'portal_user', None), access=getattr(request, 'portal_access', None),
        )
        record_curated_run(
            preset=preset, actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload), exported=True,
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not export curated Portal report request_id=%s', getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The report export could not be prepared. Please retry.'}, status=500)
    response = HttpResponse(workbook, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="portal-{preset}-report.xlsx"'
    return response


@portal_auth_required
@csrf_exempt
@require_http_methods(["POST"])
def portal_curated_report_email(request):
    error = _portal_read_access_error(request, capability='portal.reports.view')
    if error is not None:
        return error
    from report_delivery.views import report_export_response
    return report_export_response(request.portal_user, 'jawabu_portal', _portal_request_data(request))


@csrf_exempt
@require_http_methods(['GET', 'HEAD'])
def portal_curated_report_download(request, token: str):
    """Generate one short-lived, user-bound curated export for Telegram."""
    try:
        payload = json.loads(TimestampSigner(salt='portal-curated-report-download').unsign(token, max_age=900))
        actor_id = str(payload['user_id'])
        preset = str(payload.get('preset') or 'pipeline')
        filters = payload.get('filters') or {}
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Download link expired. Reopen Reports and try again.'}, status=404)
    from django.contrib.auth import get_user_model
    from core.services.portal_reporting import PortalReportingError, export_curated_report, record_curated_run
    from core.services.telegram_identity import user_access
    from core.services.workflow_capabilities import has_capability

    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first() if actor_id else None
    access = user_access(actor, 'jawabu_portal') if actor else None
    if actor is None or not has_capability(actor, 'jawabu_portal', 'portal.reports.view', access=access):
        return JsonResponse({'ok': False, 'error': 'You no longer have access to this report.'}, status=403)
    try:
        workbook = export_curated_report(preset=preset, filters=filters, user=actor, access=access)
        record_curated_run(
            preset=preset, actor=actor,
            request_id=f'portal-report-download-{hashlib.sha256(token.encode()).hexdigest()[:24]}',
            exported=True,
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return _portal_download_response(request, workbook,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        filename=f'portal-{preset}-report.xlsx',
    )


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET"])
def portal_reporting_relationships(request):
    """Expose the non-sensitive relationship map to IT; it never returns rows."""
    access_error = _portal_read_access_error(request, capability='portal.reports.manage')
    if access_error:
        return access_error
    from core.services.reporting_relationships import portal_relationship_summary

    return JsonResponse({'ok': True, 'relationship_summary': portal_relationship_summary()})


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET", "POST"])
def portal_reports(request):
    """List IT report definitions or create one from the safe catalogue."""
    capability = 'portal.reports.manage' if request.method == 'POST' else 'portal.reports.view'
    access_error = _portal_read_access_error(request, capability=capability)
    if access_error:
        return access_error
    from core.models import PortalReportDefinition
    from core.services.portal_reporting import PortalReportingError, create_definition, definition_payload

    if request.method == 'GET':
        reports = PortalReportDefinition.objects.filter(
            source_key=PortalReportDefinition.SOURCE_PORTAL_CASES,
            is_active=True,
        ).prefetch_related('charts').order_by('title')
        return JsonResponse({'ok': True, 'reports': [definition_payload(item) for item in reports]})

    payload = _portal_request_data(request)
    try:
        definition, replayed = create_definition(
            payload=payload,
            actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not create Portal report request_id=%s', getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The report definition could not be saved. Please retry.'}, status=500)
    return JsonResponse({
        'ok': True,
        'replayed': replayed,
        'report': definition_payload(definition),
        'message': 'Report definition saved.' if not replayed else 'This report request was already saved.',
    }, status=200 if replayed else 201)


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["GET", "POST"])
def portal_report_detail(request, report_id: str):
    """Read or version-update one IT-owned Portal report definition."""
    capability = 'portal.reports.manage' if request.method == 'POST' else 'portal.reports.view'
    access_error = _portal_read_access_error(request, capability=capability)
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, definition_payload, update_definition

    if request.method == 'GET':
        definition = _portal_report_or_404(report_id)
        if definition is None or not definition.is_active:
            return JsonResponse({'ok': False, 'error': 'This report definition is unavailable.'}, status=404)
        return JsonResponse({'ok': True, 'report': definition_payload(definition)})

    payload = _portal_request_data(request)
    try:
        definition, replayed = update_definition(
            definition_id=report_id,
            payload=payload,
            actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409 if 'changed while' in str(exc) else 400)
    except Exception:
        logger.exception('Could not update Portal report=%s request_id=%s', report_id, getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The report definition could not be updated. Please retry.'}, status=500)
    return JsonResponse({
        'ok': True,
        'replayed': replayed,
        'report': definition_payload(definition),
        'message': 'Report definition saved.' if not replayed else 'This report request was already saved.',
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_report_archive(request, report_id: str):
    """Archive, rather than delete, a report definition and its audit trail."""
    access_error = _portal_read_access_error(request, capability='portal.reports.manage')
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, archive_definition, definition_payload

    payload = _portal_request_data(request)
    try:
        definition, replayed = archive_definition(
            definition_id=report_id,
            version=payload.get('version'),
            actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409 if 'changed while' in str(exc) else 400)
    return JsonResponse({
        'ok': True, 'replayed': replayed, 'report': definition_payload(definition),
        'message': 'Report archived.' if not replayed else 'This archive request was already applied.',
    })


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_report_run(request, report_id: str):
    """Run a live, scoped report. Only the access audit entry is written."""
    access_error = _portal_read_access_error(request, capability='portal.reports.view')
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, record_run, run_definition

    definition = _portal_report_or_404(report_id)
    if definition is None:
        return JsonResponse({'ok': False, 'error': 'This report definition is unavailable.'}, status=404)
    payload = _portal_request_data(request)
    try:
        result = run_definition(
            definition=definition,
            user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            page=payload.get('page', 1),
        )
        record_run(
            definition=definition,
            actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
            result_count=result['total_rows'],
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not run Portal report=%s request_id=%s', report_id, getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The report could not be run. Please retry.'}, status=500)
    return JsonResponse({'ok': True, 'result': result})


@portal_auth_required
@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(["POST"])
def portal_report_export(request, report_id: str):
    """Export the same scoped, live report to XLSX; no PDF/print path in v1."""
    access_error = _portal_read_access_error(request, capability='portal.reports.view')
    if access_error:
        return access_error
    from core.services.portal_reporting import PortalReportingError, export_xlsx, record_run

    definition = _portal_report_or_404(report_id)
    if definition is None:
        return JsonResponse({'ok': False, 'error': 'This report definition is unavailable.'}, status=404)
    payload = _portal_request_data(request)
    try:
        workbook = export_xlsx(
            definition=definition,
            user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
        )
        record_run(
            definition=definition,
            actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, payload),
            exported=True,
        )
    except PortalReportingError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not export Portal report=%s request_id=%s', report_id, getattr(request, 'portal_request_id', ''))
        return JsonResponse({'ok': False, 'error': 'The report could not be exported. Please retry.'}, status=500)
    filename = re.sub(r'[^a-z0-9]+', '-', definition.title.casefold()).strip('-') or 'portal-report'
    response = HttpResponse(workbook, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{filename}.xlsx"'
    return response


@csrf_exempt
@require_http_methods(["GET"])
def portal_jbl_queue(request):
    access_error = _portal_read_access_error(request, capability='portal.jbl_queue.view')
    if access_error:
        return access_error
    """GET /api/portal/jbl-queue/ — farmers awaiting JBL visit."""
    from core.services.jawabu_pipeline import jbl_visit_queue, farmer_to_card
    qs = _apply_portal_ordering(
        _apply_county_branch_filters(
            jbl_visit_queue(request.GET.get('search', ''), status=_portal_filter_values(request.GET, 'status')), request,
            capability='portal.jbl_queue.view',
        ),
        params=request.GET,
    )
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'queue': 'jbl_visit',
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _jbl_queue_filter_options(request),
    })


def _jbl_queue_filter_options(request):
    """Choices from the full authorized queue, never just the visible page."""
    return _portal_queue_filter_options(request, 'jbl')


def _portal_queue_filter_options(request, queue_key: str):
    """Choices from the full authorized queue, excluding the location filters."""
    from core.services.jawabu_pipeline import deferred_queue
    from core.services.portal_report_insights import county_labels
    params = request.GET.copy()
    params.pop('county', None)
    params.pop('branch', None)
    if queue_key in {'deferred', 'all', 'jbl'}:
        params.pop('status', None)
    qs, _config = _portal_queue_queryset(queue_key, request, params=params)
    if qs is None:
        return {'county': [], 'branch': [], 'status': [], 'has_hbg_visit_date': False, 'has_jbl_visit_date': False}
    if queue_key == 'requisition':
        from core.services.requisition_partners import PARTNER_ECO, PARTNER_HB, fulfillment_partner_for_farmer
        partner = str(params.get('partner') or PARTNER_HB).strip().upper()
        if partner in {PARTNER_HB, PARTNER_ECO}:
            scoped_ids = [farmer.pk for farmer in qs.only('id', 'county', 'hb_sales_person', 'legacy_fulfillment_partner')
                          if fulfillment_partner_for_farmer(farmer) == partner]
            qs = qs.filter(pk__in=scoped_ids)
    counties = {str(value).strip() for value in qs.values_list('county', flat=True).distinct() if str(value or '').strip()}
    branches = {str(value).strip() for value in qs.values_list('branch', flat=True).distinct() if str(value or '').strip()}
    has_hbg_date = qs.filter(hbg_visit_date__isnull=False).exists()
    has_jbl_date = qs.filter(jbl_visit_date__isnull=False).exists()
    return {
        'county': sorted(set(county_labels(counties).values()), key=str.casefold),
        'branch': sorted(branches, key=str.casefold),
        'status': [value for value in ('deferred', 'rejected', 'legacy_review')
                   if qs.filter(pk__in=deferred_queue(status=value).values('pk')).exists()]
                  if queue_key == 'deferred' else ['deposit_pending', 'awaiting_visit'] if queue_key == 'jbl' else [],
        'has_hbg_visit_date': has_hbg_date,
        'has_jbl_visit_date': has_jbl_date,
    }

@csrf_exempt
@require_http_methods(["GET"])
def portal_jbl_queue_fragment(request):
    """GET /api/portal/jbl-queue/fragment/ - htmx-rendered JBL visit queue."""
    return portal_queue_fragment(request, 'jbl')


@csrf_exempt
@require_http_methods(["GET"])
def portal_my_visits(request):
    """Return only cases whose latest JBL visit was logged by this officer."""
    access_error = _portal_read_access_error(request, capability='portal.jbl_followup.view')
    if access_error:
        return access_error
    from core.services.jawabu_pipeline import farmer_to_card

    qs, _config = _portal_queue_queryset('my_visits', request)
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'queue': 'my_visits',
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _portal_queue_filter_options(request, 'my_visits'),
    })


@csrf_exempt
@require_http_methods(["GET"])
def portal_queue_fragment(request, queue_key: str):
    access_error = _portal_read_access_error(
        request, capability=PORTAL_QUEUE_CAPABILITIES.get(queue_key, ''),
    )
    if access_error:
        return access_error
    """GET /api/portal/queues/<queue_key>/fragment/ - htmx-rendered farmer queue."""
    from core.services.jawabu_pipeline import farmer_to_card

    qs, config = _portal_queue_queryset(queue_key, request)
    if qs is None:
        return HttpResponse('Unknown portal queue.', status=404)

    items, pagination = _paginate_qs(qs, request, page_size=10)
    review_stage = _portal_review_stage(request) if queue_key == 'final' else ''
    fragment_mode = config['mode']
    farmer_cards = _numbered_farmer_cards(items, pagination)
    return render(request, 'portal/partials/farmer_list.html', {
        'farmers': farmer_cards,
        'pagination': pagination,
        'queue_key': queue_key,
        'queue_list_id': 'req-list' if queue_key == 'requisition' else f'{queue_key.replace("_", "-")}-list',
        'mode': fragment_mode,
        'county': request.GET.get('county', '').strip(),
        'branch': request.GET.get('branch', '').strip(),
        'search': request.GET.get('search', '').strip(),
        'review_stage': review_stage,
        'empty_title': config['empty_title'],
        'empty_sub': config['empty_sub'],
        'can_requisition_write': _portal_capability_error(request, 'portal.requisition.write') is None,
        'can_fca_write': _portal_capability_error(request, 'portal.fca.write') is None,
        'calculated_at': timezone.now().isoformat(),
        'filter_options': _portal_queue_filter_options(request, queue_key),
    })


@require_http_methods(["GET"])
def portal_health(request):
    """Return safe operational checks for portal staff and support admins.

    This intentionally reports configuration/state, never credentials or
    Google identifiers. It gives staff a useful explanation before they retry
    a workbook or invoice operation from a mobile WebView.
    """
    role_error = _portal_role_error(request, 'health.read')
    if role_error:
        return role_error
    from core.services.portal_health import portal_sync_health
    from core.services.portal_maintenance import current_maintenance_state

    health = portal_sync_health(actor=getattr(request, 'portal_user', None), access=getattr(request, 'portal_access', None))
    checks = {
        'database': 'ok',
        'requisition_template': 'ok' if health['requisition_template_ready'] else 'missing',
        'payment_template': 'ok' if health['payment_template_ready'] else 'missing',
        'order_storage': 'degraded' if health['failed_order_syncs'] else 'ok',
        'payment_storage': 'degraded' if health['failed_payment_syncs'] else 'ok',
    }
    state = current_maintenance_state()
    critical_unavailable = checks['database'] != 'ok' or (
        checks['requisition_template'] == 'missing' and checks['payment_template'] == 'missing'
    )
    degraded = any(value != 'ok' for value in checks.values())
    operational_status = 'down' if critical_unavailable else (
        'maintenance' if state and state.mode == 'maintenance' else ('degraded' if degraded else 'live')
    )
    return JsonResponse({
        'ok': True,
        'status': operational_status,
        'checks': checks,
        'maintenance': {
            'mode': state.mode if state else 'live',
            'reason': state.reason if state else '',
            'updated_at': state.updated_at.isoformat() if state and state.updated_at else None,
        },
        'failed_order_syncs': health['failed_order_syncs'],
        'failed_payment_syncs': health['failed_payment_syncs'],
        'due_order_retries': health['due_order_retries'],
        'due_payment_retries': health['due_payment_retries'],
    })


def _legacy_jbl_visit_write_response():
    """Stop cached two-step clients from creating evidence without a visit."""
    return JsonResponse({
        'ok': False,
        'error': 'This Portal version is out of date. Reopen the Mini App, then submit the JBL visit again.',
        'code': 'jbl_visit_completion_upgrade_required',
    }, status=426)


@csrf_exempt
@require_http_methods(["POST"])
def portal_set_maintenance(request):
    """IT-only Portal read-only maintenance switch with compliance evidence."""
    role_error = _portal_capability_error(request, 'portal.health.maintenance.manage')
    if role_error:
        return role_error
    try:
        body = json.loads(request.body or '{}')
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON body.'}, status=400)
    try:
        request_id = _portal_request_id(request, body)
        from core.services.portal_maintenance import set_maintenance_state

        state = set_maintenance_state(
            actor=getattr(request, 'portal_user', None),
            mode=body.get('mode', ''),
            reason=body.get('reason', ''),
            request_id=request_id,
        )
    except ValidationError as exc:
        return JsonResponse({'ok': False, 'error': '; '.join(exc.messages)}, status=400)
    return JsonResponse({
        'ok': True,
        'maintenance': {
            'mode': state.mode,
            'reason': state.reason,
            'updated_at': state.updated_at.isoformat(),
        },
    })


def _portal_publication_payload(farmer) -> dict:
    """Expose publication state without making a Google request while rendering."""
    from core.services.portal_publication import publication_payload

    return publication_payload(farmer)


def _portal_publications_payload(farmers) -> list[dict]:
    """Return current publication work for the bounded changed-case set."""
    seen = set()
    payloads = []
    for farmer in farmers:
        farmer_id = str(getattr(farmer, 'pk', '') or '')
        if not farmer_id or farmer_id in seen:
            continue
        seen.add(farmer_id)
        payloads.append(_portal_publication_payload(farmer))
    return payloads


@csrf_exempt
@require_http_methods(["POST"])
def portal_log_jbl_visit(request, farmer_id: str):
    """Retired two-step completion route retained only for a safe upgrade response."""
    return _legacy_jbl_visit_write_response()


_PORTAL_JBL_VISIT_DRAFT_FIELD_LIMITS = {
    'jbl-date': 32,
    'jbl-status': 80,
    'jbl-visit-occurred': 5,
    'jbl-next-visit-date': 10,
    'jbl-repayment-day': 16,
    'jbl-repayment-tenor': 16, 'jbl-instalment': 16, 'jbl-no-instalment': 5, 'jbl-package': 64, 'jbl-package-version': 64,
    'jbl-reason-code': 8,
    'jbl-officer': 255,
    'jbl-county': 255,
    'jbl-sub-county': 255,
    'jbl-village': 255,
    'jbl-comment': 2_000,
    'jbl-lat': 64,
    'jbl-lng': 64,
    'jbl-location-unavailable': 255,
}


def _portal_pipeline_reason_error(body, decision, comment):
    from core.services.jawabu_approvals import validate_pipeline_reason, JawabuApprovalError
    try:
        validate_pipeline_reason(decision=decision, reason_code=body.get('reason_code', ''), comment=comment)
    except JawabuApprovalError as exc:
        message = ' '.join(exc.messages)
        return JsonResponse({'ok': False, 'code': 'portal_decision_reason_invalid', 'error': message,
                             'field_errors': {'reason_code': message}}, status=400)
    return None


def _portal_jbl_visit_draft_payload(body: dict) -> dict:
    """Keep persisted Portal recovery drafts field-only and intentionally small."""
    raw = body.get('payload')
    if not isinstance(raw, dict):
        raise ValueError('Draft data must be an object.')
    values = raw.get('values')
    if not isinstance(values, dict):
        raise ValueError('Draft fields must be an object.')
    unexpected = set(values).difference(_PORTAL_JBL_VISIT_DRAFT_FIELD_LIMITS)
    if unexpected:
        raise ValueError('Draft contains unsupported fields.')
    cleaned = {}
    for field, limit in _PORTAL_JBL_VISIT_DRAFT_FIELD_LIMITS.items():
        value = values.get(field, '')
        if not isinstance(value, (str, int, float)):
            raise ValueError('Draft values must be text.')
        text = str(value)
        if len(text) > limit:
            raise ValueError(f'Draft value for {field} is too long.')
        cleaned[field] = text
    try:
        saved_at = int(raw.get('saved_at') or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError('Draft timestamp is invalid.') from exc
    try:
        workflow_revision = max(1, int(raw.get('workflow_revision') or 1))
    except (TypeError, ValueError) as exc:
        raise ValueError('Draft workflow revision is invalid.') from exc
    return {
        'values': cleaned,
        'saved_at': max(saved_at, 0),
        'workflow_revision': workflow_revision,
    }


def _portal_jbl_visit_field_errors(error: str, result: dict | None = None) -> dict[str, str]:
    """Map stable JBL validation failures to the controls staff can correct."""
    message = str(error or '').strip()
    lowered = message.casefold()
    payload = result or {}
    errors = {}
    missing = set(payload.get('missing_evidence') or [])
    if 'CLIENT_ID' in missing:
        errors['client_id_front'] = 'Capture Client ID front.'
        errors['client_id_back'] = 'Capture Client ID back.'
    if 'LAF' in missing:
        errors['laf_page_1'] = 'Capture LAF page 1.'
        errors['laf_page_2'] = 'Capture LAF page 2.'
    if 'JBL_VISIT_PHOTO' in missing:
        errors['jbl_visit_photo_files'] = 'Add at least one JBL visit photo for this outcome.'
    if 'status' in lowered or 'outcome' in lowered:
        errors.setdefault('visit_status', message)
    if 'next visit date' in lowered:
        errors.setdefault('next_visit_date', message)
    elif 'visit date' in lowered or 'yyyy-mm-dd' in lowered:
        errors.setdefault('visit_date', message)
    if 'coordinate' in lowered or 'location was unavailable' in lowered or 'capture the visit location' in lowered:
        errors.setdefault('capture_location', message)
    if 'sub-county' in lowered:
        errors.setdefault('sub_county', message)
    elif 'service area' in lowered or 'county' in lowered or 'location choice' in lowered:
        errors.setdefault('county', message)
    if 'repayment day' in lowered:
        errors.setdefault('repayment_date', message)
    if 'repayment period' in lowered:
        errors.setdefault('repayment_tenor', message)
    if 'village' in lowered:
        errors.setdefault('village', message)
    if 'laf document' in lowered and 'laf_files' not in errors:
        errors['laf_files'] = message
    if 'visit photo' in lowered and 'jbl_visit_photo_files' not in errors:
        errors['jbl_visit_photo_files'] = message
    return errors


@csrf_exempt  # Verified Telegram initData, capability, and branch scope authorize this personal draft.
@require_http_methods(["GET", "POST", "DELETE"])
def portal_jbl_visit_draft(request, farmer_id: str):
    """Persist only a staff member's unfinished JBL Visit fields for recovery."""
    from core.models import JawabuFarmerMaster
    from core.services.miniapp_drafts import (
        MiniAppDraftConflict,
        MiniAppDraftError,
        delete_draft,
        get_draft,
        save_draft,
    )

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if farmer is None:
        return JsonResponse({'ok': False, 'error': 'This case is no longer available.'}, status=404)
    access_error = _portal_capability_error(request, 'portal.jbl_visit.write', farmer)
    if access_error:
        return access_error
    user = getattr(request, 'portal_user', None)
    if user is None:
        # Production Portal writes always resolve a canonical Telegram staff
        # User. Keep the recovery API closed in auth-disabled local mode rather
        # than accidentally assigning a personal draft to an anonymous actor.
        return JsonResponse({'ok': False, 'error': 'Your Portal staff account could not be resolved.'}, status=403)

    workflow = 'portal_jbl_visit'
    context_key = f'farmer:{farmer.pk}'
    if request.method == 'GET':
        draft = get_draft(user=user, workflow=workflow, context_key=context_key)
        return JsonResponse({
            'ok': True,
            'draft': None if draft is None else {
                'payload': draft.payload,
                'revision': draft.revision,
                'updated_at': draft.updated_at.isoformat(),
                'expires_at': draft.expires_at.isoformat(),
            },
        })
    if request.method == 'DELETE':
        delete_draft(user=user, workflow=workflow, context_key=context_key)
        return JsonResponse({'ok': True})

    body = _portal_request_data(request)
    try:
        revision = body.get('revision')
        expected_revision = int(revision) if revision not in (None, '') else None
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Draft revision is invalid.'}, status=400)
    try:
        draft = save_draft(
            user=user,
            workflow=workflow,
            context_key=context_key,
            payload=_portal_jbl_visit_draft_payload(body),
            expected_revision=expected_revision,
        )
    except MiniAppDraftConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'conflict': True}, status=409)
    except (MiniAppDraftError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'draft': {
        'revision': draft.revision,
        'updated_at': draft.updated_at.isoformat(),
        'expires_at': draft.expires_at.isoformat(),
    }})


_PORTAL_CASE_DRAFT_CONFIG = {
    'credit': {
        'workflow': 'portal_credit_decision',
        'fields': {
            'credit-decision': 80,
            'credit-reason-code': 80,
            'credit-decision-comment': 2_000,
            'credit-imab': 32,
            'credit-customer-no': 80,
        },
    },
    'final_review': {
        'workflow': 'portal_final_review',
        'fields': {
            'final-decision': 80,
            'final-reason-code': 80,
            'final-repayment-date': 80,
            'final-repayment-tenor': 80,
            'final-edit-repayment': 8,
            'final-comment': 2_000,
        },
    },
}


@csrf_exempt  # Verified Portal identity plus workflow authority and branch scope authorize this personal draft.
@require_http_methods(["GET", "POST", "DELETE"])
def portal_case_workflow_draft(request, farmer_id: str, workflow: str):
    """Persist field-only Credit or Final Review recovery state."""
    from core.models import JawabuFarmerMaster
    from core.services.miniapp_drafts import (
        MiniAppDraftConflict,
        MiniAppDraftError,
        delete_draft,
        get_draft,
        save_draft,
    )

    config = _PORTAL_CASE_DRAFT_CONFIG.get(workflow)
    if config is None:
        return JsonResponse({'ok': False, 'error': 'Unsupported Portal draft workflow.'}, status=404)
    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if farmer is None:
        return JsonResponse({'ok': False, 'error': 'This case is no longer available.'}, status=404)
    authority_error = _portal_approval_authority_error(request, farmer, workflow)
    if authority_error:
        return authority_error
    user = getattr(request, 'portal_user', None)
    if user is None:
        return JsonResponse({'ok': False, 'error': 'Your Portal staff account could not be resolved.'}, status=403)

    draft_workflow = config['workflow']
    context_key = f'farmer:{farmer.pk}'
    if request.method == 'GET':
        draft = get_draft(user=user, workflow=draft_workflow, context_key=context_key)
        return JsonResponse({'ok': True, 'draft': None if draft is None else {
            'payload': draft.payload,
            'revision': draft.revision,
            'updated_at': draft.updated_at.isoformat(),
            'expires_at': draft.expires_at.isoformat(),
        }})
    if request.method == 'DELETE':
        delete_draft(user=user, workflow=draft_workflow, context_key=context_key)
        return JsonResponse({'ok': True})

    body = _portal_request_data(request)
    raw_payload = body.get('payload')
    values = raw_payload.get('values') if isinstance(raw_payload, dict) else None
    if not isinstance(values, dict) or set(values).difference(config['fields']):
        return JsonResponse({'ok': False, 'error': 'Draft contains unsupported fields.'}, status=400)
    cleaned = {}
    try:
        for field, limit in config['fields'].items():
            value = values.get(field, '')
            if not isinstance(value, (str, int, float)):
                raise ValueError('Draft values must be text.')
            cleaned[field] = str(value)
            if len(cleaned[field]) > limit:
                raise ValueError(f'Draft value for {field} is too long.')
        saved_at = max(0, int(raw_payload.get('saved_at') or 0))
        revision = body.get('revision')
        expected_revision = int(revision) if revision not in (None, '') else None
        draft = save_draft(
            user=user,
            workflow=draft_workflow,
            context_key=context_key,
            payload={'values': cleaned, 'saved_at': saved_at},
            expected_revision=expected_revision,
        )
    except MiniAppDraftConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'conflict': True}, status=409)
    except (MiniAppDraftError, TypeError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'draft': {
        'revision': draft.revision,
        'updated_at': draft.updated_at.isoformat(),
        'expires_at': draft.expires_at.isoformat(),
    }})


@csrf_exempt
@require_http_methods(["POST"])
def portal_complete_jbl_visit(request, farmer_id: str):
    """Validate, upload, and transition a visit through one multipart request."""
    from datetime import date as _date
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import (
        JBL_FORWARD_STATUSES,
        complete_jbl_visit,
        farmer_to_card,
        validate_jbl_visit_upload_batch,
    )

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    role_error = _portal_capability_error(request, 'portal.jbl_visit.write', farmer)
    if role_error:
        return role_error
    body = request.POST.dict()
    request_id = _portal_request_id(request, body)
    # A mobile client can lose the response after the transaction commits. A
    # retry with the same bound request key must reconcile to that success
    # before inspecting files or a voice token that the first request already
    # consumed.
    replay = None
    if request_id:
        replay = farmer.pipeline_events.filter(request_id=request_id).first()
        if replay and replay.action not in {'jbl_visit_completed', 'jbl_outcome_recorded'}:
            return JsonResponse({'ok': False, 'error': 'This submission key belongs to a different case action.'}, status=409)
        if replay and not request.FILES:
            farmer.refresh_from_db()
            return JsonResponse({
                'ok': True,
                'farmer': farmer_to_card(farmer),
                'publication': _portal_publication_payload(farmer),
                'voice_cleanup_pending': False,
                'already_completed': True,
                'evidence_saved': True,
                'visit_logged': replay.action == 'jbl_visit_completed',
                'outcome_saved': True,
                'stored_count': 0,
            })
    voice_attempt_id = str(body.get('voice_transcription_id') or '').strip()
    if voice_attempt_id and not replay:
        try:
            from core.services.portal_voice import validate_transcription_reference
            validate_transcription_reference(
                attempt_id=voice_attempt_id, user=getattr(request, 'portal_user', None),
                farmer=farmer, field_name='jbl_visit_comment',
            )
        except ValueError as exc:
            return _portal_voice_error_response(exc)
    try:
        expected_revision = _portal_workflow_revision(body)
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    occurrence = str(body.get('visit_occurred', 'true')).strip().lower()
    if occurrence not in {'true', 'false'}:
        return JsonResponse({'ok': False, 'error': 'Choose whether a physical visit occurred.'}, status=400)
    visit_occurred = occurrence == 'true'
    visit_status = str(body.get('visit_status') or '').strip()
    forward = visit_status in JBL_FORWARD_STATUSES
    visit_date_raw = str(body.get('visit_date') or '').strip() if visit_occurred else ''
    try:
        visit_date = _date.fromisoformat(visit_date_raw) if visit_date_raw else None
    except ValueError:
        error = 'Visit date must use YYYY-MM-DD.'
        return JsonResponse({
            'ok': False, 'error': error, 'code': 'invalid_visit_date',
            'field_errors': {'visit_date': error},
        }, status=400)
    latitude = (body.get('capture_latitude') or body.get('latitude')) if forward else None
    longitude = (body.get('capture_longitude') or body.get('longitude')) if forward else None
    try:
        latitude = float(latitude) if latitude is not None and str(latitude).strip() else None
        longitude = float(longitude) if longitude is not None and str(longitude).strip() else None
    except (ValueError, TypeError):
        error = 'The captured GPS coordinates are invalid. Capture the visit location again.'
        return JsonResponse({
            'ok': False, 'error': error, 'code': 'invalid_coordinates',
            'field_errors': {'capture_location': error},
        }, status=400)
    getlist = getattr(request.FILES, 'getlist', None)
    categorized_files = {
        'CLIENT_ID': getlist('client_id_files') if getlist else [],
        'LAF': getlist('laf_files') if getlist else [],
        'CLIENT_ID_FRONT': getlist('client_id_front') if getlist else [],
        'CLIENT_ID_BACK': getlist('client_id_back') if getlist else [],
        'LAF_PAGE_1': getlist('laf_page_1') if getlist else [],
        'LAF_PAGE_2': getlist('laf_page_2') if getlist else [],
        'JBL_VISIT_PHOTO': getlist('jbl_visit_photo_files') if getlist else [],
    }
    if (reason_error := _portal_pipeline_reason_error(body, visit_status, body.get('comment', ''))):
        return reason_error
    # A rejected or deferred visit can be recorded without evidence.  Require
    # the separate media capability only when this request writes evidence, or
    # when the selected outcome must carry evidence to move the case forward.
    optional_media_error = False
    if any(categorized_files.values()) or forward:
        media_error = _portal_capability_error(request, 'portal.jbl_media.write', farmer)
        if media_error:
            if forward:
                return media_error
            optional_media_error = True
            categorized_files = {}
    valid_batch, batch_error, batch_code = validate_jbl_visit_upload_batch(categorized_files)
    if not valid_batch and forward:
        return JsonResponse({
            'ok': False, 'error': batch_error, 'code': batch_code,
            'field_errors': {'jbl_visit_photo_files': batch_error},
        }, status=400)
    location_errors = {}
    if forward and not str(body.get('county') or '').strip():
        location_errors['county'] = 'Choose the county where this visit was done.'
    if forward and not str(body.get('sub_county') or '').strip():
        location_errors['sub_county'] = 'Choose the constituency where this visit was done.'
    if location_errors:
        return JsonResponse({'ok': False, 'error': 'Choose the visit county and constituency.',
                             'field_errors': location_errors}, status=400)
    sender = _portal_sender_from_request(request)
    try:
        ok, error, result = complete_jbl_visit(
            farmer,
            categorized_files=categorized_files,
            visit_date=visit_date,
            visit_occurred=visit_occurred, next_visit_date=body.get('next_visit_date'),
            repayment_date=body.get('repayment_date') if 'repayment_date' in body else None,
            repayment_tenor=body.get('repayment_tenor') if 'repayment_tenor' in body else None,
            payment_input=body,
            visit_status=visit_status,
            reason_code=str(body.get('reason_code') or '').strip().casefold(),
            officer=str(body.get('officer') or '').strip() or sender,
            comment=str(body.get('comment') or '').strip(),
            sender=sender,
            latitude=latitude,
            longitude=longitude,
            location_unavailable_reason=str(body.get('location_unavailable_reason') or '').strip(),
            county=str(body.get('county') or '').strip() if 'county' in body else None,
            sub_county=str(body.get('sub_county') or '').strip() if 'sub_county' in body else None,
            village=str(body.get('village') or '').strip() if 'village' in body else None,
            request_id=request_id,
            expected_revision=expected_revision,
            actor_user=getattr(request, 'portal_user', None),
            # Service-area override remains available to controlled backend
            # callers, but is deliberately not accepted from the Portal JBL
            # visit form or a hand-crafted Portal request.
            location_override_reason='',
        )
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    if not ok:
        return JsonResponse({
            'ok': False,
            'error': error,
            'code': result.get('code') or 'jbl_visit_validation_failed',
            'field_errors': _portal_jbl_visit_field_errors(error, result),
            **result,
        }, status=409 if result.get('evidence_saved') else 400)
    if optional_media_error:
        result.update(evidence_pending=True, evidence_saved=False, errors=[{'error': 'Your outcome is saved. Media upload permission is required to attach the selected files.'}])
    farmer.refresh_from_db()
    voice_cleanup_pending = False
    if voice_attempt_id and not replay:
        try:
            from core.services.portal_voice import resolve_transcription
            resolve_transcription(
                attempt_id=voice_attempt_id, user=getattr(request, 'portal_user', None),
                farmer=farmer, field_name='jbl_visit_comment',
                accepted_text=str(body.get('comment') or '').strip(),
            )
        except Exception:
            logger.exception('Voice resolution failed after JBL visit commit farmer_id=%s', farmer.pk)
            voice_cleanup_pending = True
    return JsonResponse({
        'ok': True,
        'farmer': farmer_to_card(farmer),
        'publication': _portal_publication_payload(farmer),
        'voice_cleanup_pending': voice_cleanup_pending,
        **result,
    })


# ── Durable external publication ────────────────────────────────────────────

@csrf_exempt
@require_http_methods(['GET'])
def portal_recovery_status(request):
    if error := _portal_capability_error(request, 'portal.dashboard.view'):
        return error
    from core.services.portal_recovery import status_payload
    from core.services.miniapp_recovery import status_response
    return status_response(status_payload(
        getattr(request, 'portal_user', None), getattr(request, 'portal_access', None), page=request.GET.get('page', 1),
    ))


@csrf_exempt
@require_http_methods(['POST'])
def portal_publication_attempt(request):
    """Read scoped status or perform one bounded, explicitly requested retry."""
    from core.models import IntegrationOperation, JawabuFarmerMaster
    from core.services.portal_publication import (
        SOURCE_MODEL,
        publication_payload,
        requeue_publication_after_review,
    )

    body = _portal_request_data(request)
    if (body or {}).get('retry_visit_file'):
        from core.services.portal_visit_storage import JOBS
        from core.models import MediaAttachment
        try:
            item = MediaAttachment.objects.select_related('jawabu_farmer').get(
                pk=body['retry_visit_file'], storage_provider='django', jawabu_farmer__isnull=False)
        except (ValueError, ValidationError, MediaAttachment.DoesNotExist):
            return JsonResponse({'ok': False, 'error': 'File unavailable.'}, status=404)
        for permission in ('portal.jbl_media.view', 'portal.publication.retry'):
            error = _portal_capability_error(request, permission, item.jawabu_farmer)
            if error:
                return error
        with transaction.atomic():
            job = JOBS.select_for_update().filter(source_id=str(item.pk)).first()
            if not job:
                return JsonResponse({'ok': False, 'error': 'Upload needs review.'}, status=409)
            if job.status == IntegrationOperation.STATUS_DEAD_LETTER:
                job.status = IntegrationOperation.STATUS_PENDING
                job.max_attempts = job.attempts + 3
                job.next_retry_at = None
                job.requested_by = request.portal_user
                job.save(update_fields=['status', 'max_attempts', 'next_retry_at', 'requested_by', 'updated_at'])
        return JsonResponse({'ok': True, 'publication': {'status': 'pending'}}, status=202)
    if (body or {}).get('refresh_snapshot') is True:
        from core.services.portal_publication import refresh_farmer_publication
        try:
            farmer = JawabuFarmerMaster.objects.get(pk=(body or {}).get('farmer_id'))
        except (JawabuFarmerMaster.DoesNotExist, ValueError, ValidationError):
            return JsonResponse({'ok': False, 'error': 'Case not found.'}, status=404)
        if error := _portal_capability_error(request, 'portal.publication.retry', farmer):
            return error
        operations = refresh_farmer_publication(farmer, request_id=_portal_request_id(request, body),
            actor=getattr(request, 'portal_user', None), actor_label=_portal_sender_from_request(request))
        if not operations:
            return JsonResponse({'ok': False, 'error': 'Sheet publication is unavailable for this case.'}, status=400)
        return JsonResponse({'ok': True, 'publication': publication_payload(farmer), 'message': 'Sheet refresh queued.'}, status=202)
    operation_id = str((body or {}).get('operation_id') or '').strip()
    if not operation_id:
        return JsonResponse({'ok': False, 'error': 'operation_id is required.'}, status=400)
    try:
        operation = IntegrationOperation.objects.get(pk=operation_id, source_model=SOURCE_MODEL)
    except (IntegrationOperation.DoesNotExist, ValueError):
        return JsonResponse({'ok': False, 'error': 'Publication operation was not found.'}, status=404)
    farmer = JawabuFarmerMaster.objects.filter(pk=operation.source_id).first()
    if farmer is None:
        return JsonResponse({'ok': False, 'error': 'The related case is no longer available.'}, status=404)
    automatic = (body or {}).get('automatic') is True
    manual_retry = (body or {}).get('manual_retry') is True
    required_capability = str(
        (operation.metadata or {}).get('required_capability') or 'portal.case.read'
    )
    # Publication was already reserved by an authorized canonical write. A
    # pending automatic attempt is a continuation of that write, so any actor
    # with scoped case-read access may help drain it after the original writer
    # leaves or loses a role. Manual retries remain separately privileged.
    automatic_continuation = automatic and not manual_retry and operation.status in {
        IntegrationOperation.STATUS_PENDING, IntegrationOperation.STATUS_RETRYABLE,
    }
    if manual_retry:
        access_error = _portal_capability_error(request, 'portal.publication.retry', farmer)
        if access_error:
            return access_error
    elif automatic_continuation:
        access_error = _portal_capability_error(request, 'portal.case.read', farmer)
        if access_error:
            return access_error
    else:
        access_error = _portal_capability_error(request, required_capability, farmer)
        if access_error:
            support_error = _portal_capability_error(
                request, 'portal.publication.retry', farmer,
            )
            if support_error:
                return access_error
    requeued = False
    attempt_result = None
    if manual_retry:
        from core.services.portal_publication import _targets_for_farmer
        if operation.operation_type not in _targets_for_farmer(farmer):
            return JsonResponse({'ok': False, 'error': 'Enable this register\'s Sheet sync before retrying.'}, status=400)
        if operation.last_error_code == 'identity_conflict':
            return JsonResponse({'ok': False, 'error': 'Correct the conflicting Sheet row ownership before retrying.'}, status=400)
        try:
            operation, requeued = requeue_publication_after_review(
                operation,
                request_id=_portal_request_id(request, body),
                requested_by=getattr(request, 'portal_user', None),
                requested_by_label=_portal_sender_from_request(request),
            )
        except ValueError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)

        from core.services.portal_publication import attempt_publication
        from core.services.external_resilience import ExternalCircuitOpen
        try:
            attempt_result = attempt_publication(operation, max_seconds=15)
        except ExternalCircuitOpen:
            attempt_result = {'deferred': True}

    operation.refresh_from_db()
    farmer.refresh_from_db()
    payload = publication_payload(farmer)
    from core.services.portal_publication import publication_deferral
    deferral = publication_deferral(operation, farmer=farmer)
    if manual_retry and deferral['deferred']:
        logger.info('Portal publication deferred: operation=%s reason=%s next_retry_at=%s attempts=%s',
                    operation.pk, deferral['deferred_reason'], deferral['next_retry_at'], operation.attempts)
    return JsonResponse({
        'ok': True,
        'operation_id': str(operation.pk),
        'status': operation.status,
        'publication': payload,
        'retryable': operation.status == IntegrationOperation.STATUS_RETRYABLE,
        'needs_attention': operation.status == IntegrationOperation.STATUS_DEAD_LETTER,
        'requeued': requeued,
        **deferral,
        'attempt_failed': bool(attempt_result and attempt_result.get('error')),
        'superseded': bool(attempt_result and attempt_result.get('superseded')),
        'circuit_retry_at': deferral['next_retry_at'] if deferral['deferred_reason'] == 'circuit_cooldown' else None,
    }, status=202 if operation.status in {
        IntegrationOperation.STATUS_PENDING,
        IntegrationOperation.STATUS_RUNNING,
        IntegrationOperation.STATUS_RETRYABLE,
    } else 200)


@csrf_exempt
@require_http_methods(["POST"])
def portal_publication_pump(request):
    """Advance one bounded Sheet batch on a visible Portal session.

    The caller supplies no case identifier and receives no case data. The
    operation was already reserved by an authorized canonical write; the
    database lease and pacing remain the external-write authority.
    """
    access_error = _portal_any_capability_error(request)
    if access_error:
        return access_error
    from core.models import IntegrationOperation, JawabuFarmerMaster, IntegrationCircuitState
    from core.services.external_resilience import ExternalCircuitOpen
    from core.services.portal_publication import (
        attempt_publication, publication_queue_status, queued_publication_operations, publication_batch_limit,
    )

    from core.services.portal_visit_storage import next_upload, publish
    operation = queued_publication_operations().first()
    upload = next_upload(operation)
    from portal_legacy.models import LegacyUpload
    if operation is None and LegacyUpload.objects.filter(frozen=True).exists():
        return JsonResponse({'ok': True, 'paused': True, 'reason': 'legacy_cutover_maintenance',
                             'changed': False, 'poll_after_seconds': 60})
    changed = False
    if upload:
        changed = publish(upload, seconds=15)
        operation = None
    elif operation is None:
        from core.services.invoice_cleanup import DELETE_OPERATION, attempt_pdf_delete
        from core.services.external_resilience import ExternalOperationError
        cleanup = IntegrationOperation.objects.filter(operation_type=DELETE_OPERATION,
            status__in=[IntegrationOperation.STATUS_PENDING, IntegrationOperation.STATUS_RETRYABLE]).filter(
            Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=timezone.now())).order_by('created_at').first()
        if cleanup:
            try:
                changed = bool(attempt_pdf_delete(cleanup))
            except (ExternalCircuitOpen, ExternalOperationError):
                pass
    if operation is not None:
        if not JawabuFarmerMaster.objects.filter(pk=operation.source_id).exists():
            IntegrationOperation.objects.filter(pk=operation.pk).update(
                status=IntegrationOperation.STATUS_DEAD_LETTER,
                last_error_code='source_missing',
                last_error='Canonical Portal case is no longer available.',
                next_retry_at=None, updated_at=timezone.now(),
            )
            changed = True
        else:
            try:
                before = operation.attempts
                result = attempt_publication(operation, batch_limit=publication_batch_limit(operation), max_seconds=15)
                operation.refresh_from_db()
                changed = operation.attempts > before or bool(result.get('superseded'))
            except ExternalCircuitOpen:
                pass
    status = publication_queue_status()
    circuit = IntegrationCircuitState.objects.filter(
        integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
    ).first()
    circuit_paused = bool(circuit and circuit.next_probe_at and circuit.next_probe_at > timezone.now()
                          and circuit.status == IntegrationCircuitState.STATUS_OPEN)
    from django.utils.dateparse import parse_datetime
    retry_at = circuit.next_probe_at if circuit_paused else parse_datetime(status.get('next_retry_at') or '')
    poll_after = 60 if not status['queued'] else 5 if status['due'] and not circuit_paused else (
        min(600, max(5, int((retry_at - timezone.now()).total_seconds()) + 1)) if retry_at else 20
    )
    from core.services.portal_visit_storage import JOBS
    uploads = JOBS.filter(status__in=[IntegrationOperation.STATUS_PENDING, IntegrationOperation.STATUS_RUNNING,
                                    IntegrationOperation.STATUS_RETRYABLE]).count()
    if uploads and next_upload(None):
        poll_after = 2
    elif status['due'] and not circuit_paused and changed and status['queued'] > 1:
        poll_after = 2
    elif uploads:
        poll_after = min(poll_after, 30)
    return JsonResponse({
        'ok': True, 'queued': status['queued'] + uploads, 'changed': changed,
        'poll_after_seconds': poll_after,
        'next_retry_at': retry_at.isoformat() if retry_at else None,
        'running': status.get('running', 0),
    })


# ── Stage 3: Credit Decision queue ───────────────────────────────────────────

@csrf_exempt
@require_http_methods(["POST"])
def portal_upload_jbl_media(request, farmer_id: str):
    """Retired standalone evidence route; use atomic visit completion instead."""
    return _legacy_jbl_visit_write_response()


@csrf_exempt
@require_http_methods(["GET"])
def portal_jbl_media(request, farmer_id: str):
    """GET /api/portal/jbl-queue/<farmer_id>/media/ - controlled visit evidence."""
    from django.db.models import Q
    from core.models import JawabuFarmerMaster, MediaAttachment

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)

    access_error = _portal_read_access_error(request, farmer, capability='portal.jbl_media.view')
    if access_error:
        return access_error

    attachments = MediaAttachment.objects.filter(
        upload_status='success', file_type__in=['CLIENT_ID', 'LAF', 'JBL_VISIT_PHOTO'],
    ).filter(
        _visit_attachment_scope(farmer)
    ).filter(~Q(drive_url='') | Q(storage_provider='django', visit_content__isnull=False)).order_by('-created_at')
    from core.services.portal_visit_storage import JOBS, upload_diagnostic
    staged = [str(item.pk) for item in attachments if item.storage_provider == 'django']
    jobs = {job.source_id: job for job in JOBS.filter(source_id__in=staged)}
    media = [
        {
            'id': str(item.id),
            'upload_status': (jobs[str(item.pk)].status if str(item.pk) in jobs else
                              'unavailable' if item.storage_provider == 'django' else 'synced'),
            'upload_detail': upload_diagnostic(jobs.get(str(item.pk))) if item.storage_provider == 'django' else '',
            'published_bytes': item.visit_progress,
            'size': item.size,
            'view_url': f'/api/portal/jbl-queue/{farmer.id}/media/{item.id}/open/' if item.drive_url else '',
            # This route streams the already-authorized file into the Mini App
            # viewer.  It avoids Android's Chrome/Drive activity chooser and
            # keeps staff in their current case instead of closing the app.
            'preview_url': (
                f'/api/portal/jbl-queue/{farmer.id}/media/{item.id}/preview/'
                if item.drive_file_id or item.storage_provider == 'django' else ''
            ),
            # ``view_url`` remains the protected redirect route for existing
            # API callers. ``open_url`` is retained for old clients only.
            'open_url': _jbl_media_open_url(request, str(farmer.id), attachment_id=str(item.id)) if item.drive_url else '',
            'name': item.original_filename or {'CLIENT_ID': 'Client ID', 'LAF': 'LAF document', 'JBL_VISIT_PHOTO': 'Supporting photo'}.get(item.file_type, 'Visit media'),
            'category': item.file_type,
            'mime_type': item.mime_type,
            'created_at': item.created_at.isoformat() if item.created_at else '',
            'captured_at': item.captured_at.isoformat() if item.captured_at else '',
        }
        for item in attachments
    ]
    # Older uploads may predate categorized MediaAttachment rows. Keep them
    # viewable as a clearly labelled fallback rather than hiding the evidence.
    if not media:
        legacy_links = [url.strip() for url in str(farmer.jbl_media_urls or '').splitlines() if url.strip()]
        media = [
            {
            'id': f'legacy:{index}',
            'view_url': f'/api/portal/jbl-queue/{farmer.id}/media/legacy/{index}/open/',
            # Older URL-only evidence has no controlled Drive file ID to
            # stream. It is labelled unavailable for the in-app viewer rather
            # than silently sending staff to an Android activity chooser.
            'preview_url': '',
            'open_url': _jbl_media_open_url(request, str(farmer.id), legacy_index=index),
            'name': 'Legacy LAF/media link',
            'category': 'LEGACY',
            'mime_type': '',
                'created_at': '',
                'captured_at': '',
            }
            for index, _url in enumerate(legacy_links)
        ]
    from portal_lafs.services import active_version
    digital_laf = active_version(farmer)
    if digital_laf and digital_laf.pdf:
        document_url = f'/api/portal/cases/{farmer.pk}/laf/{digital_laf.pk}/document/'
        media.append({'id': f'laf:{digital_laf.pk}', 'category': 'LAF', 'name': 'Biogas LAF',
            'mime_type': 'application/pdf', 'view_url': document_url, 'preview_url': document_url + '?preview=1',
            'created_at': digital_laf.created_at.isoformat(), 'captured_at': '', 'open_url': document_url})
    laf_media = [item for item in media if item['category'] in {'LAF', 'LEGACY'}]
    jbl_visit_photo_media = [item for item in media if item['category'] == 'JBL_VISIT_PHOTO']
    response = JsonResponse({
        'ok': True,
        'media': media,
        'laf_media': laf_media,
        'client_id_media': [item for item in media if item['category'] == 'CLIENT_ID'],
        'jbl_visit_photo_media': jbl_visit_photo_media,
    })
    # The response contains short-lived browser links to sensitive evidence.
    # Do not allow an intermediary or WebView cache to retain those links.
    response['Cache-Control'] = 'no-store'
    return response


@csrf_exempt
@require_http_methods(["GET"])
def portal_preview_jbl_media(request, farmer_id: str, attachment_id: str):
    """Stream one authorized visit document/photo into the Portal's in-app viewer.

    A normal ``Telegram.WebApp.openLink`` call is documented to use an
    external browser. Streaming the controlled Drive file through this
    protected endpoint prevents Android's Chrome/Drive chooser and preserves
    the staff member's open Mini App and case context.
    """
    from django.db.models import Q
    from django.utils.http import content_disposition_header
    from core.models import JawabuFarmerMaster, MediaAttachment

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if not farmer:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    access_error = _portal_read_access_error(request, farmer, capability='portal.jbl_media.view')
    if access_error:
        return access_error
    attachment = MediaAttachment.objects.filter(
        pk=attachment_id,
        upload_status='success',
    ).filter(
        _visit_attachment_scope(farmer)
    ).filter(~Q(drive_file_id='') | Q(storage_provider='django', visit_content__isnull=False)).only(
        'id', 'drive_file_id', 'visit_content', 'mime_type', 'original_filename', 'file_type',
        'jawabu_farmer', 'business_key_type', 'business_key_value', 'upload_status').first()
    if not attachment:
        return JsonResponse({
            'ok': False,
            'error': 'This evidence is unavailable for in-app viewing. It may be an older Drive-only upload.',
        }, status=404)

    try:
        from core.services.order_approval import GoogleDriveMediaStorage

        content = bytes(attachment.visit_content) if attachment.visit_content else GoogleDriveMediaStorage().download(attachment.drive_file_id)
    except Exception:
        logger.exception(
            'Could not stream Portal visit evidence attachment_id=%s farmer_id=%s',
            attachment.pk,
            farmer.pk,
        )
        return JsonResponse({
            'ok': False,
            'error': 'The evidence could not be loaded from secure storage. Please retry shortly.',
        }, status=503)

    mime_type = str(attachment.mime_type or '').strip() or (
        'image/jpeg' if attachment.file_type == 'JBL_VISIT_PHOTO' else 'application/pdf'
    )
    is_pdf = _jbl_media_is_pdf(attachment) or mime_type.lower().split(';', 1)[0] == 'application/pdf'
    if is_pdf:
        try:
            content = _portal_pdf_preview_html(
                content,
                attachment.original_filename or 'Signed LAF document.pdf',
            )
            mime_type = 'text/html; charset=utf-8'
        except Exception:
            logger.exception(
                'Could not render Portal PDF preview attachment_id=%s farmer_id=%s',
                attachment.pk,
                farmer.pk,
            )
            return JsonResponse({
                'ok': False,
                'error': 'This PDF could not be prepared for in-app viewing. Please retry shortly.',
            }, status=503)

    # The explicit fetch completed, so record the sensitive-data read once.
    # No content, Drive URL, or customer data is copied into either audit log.
    actor = getattr(request, 'portal_user', None)
    request_id = _portal_request_id(request)
    audit_error = _jbl_media_access_audit_error(
        farmer=farmer,
        attachment=attachment,
        actor=actor,
        request_id=request_id,
        access_route='in_app_preview',
    )
    if audit_error:
        return audit_error
    response = HttpResponse(content, content_type=mime_type)
    response['Content-Disposition'] = content_disposition_header(
        False,
        attachment.original_filename or f'{attachment.file_type or "visit-media"}',
    )
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt
@require_http_methods(["GET"])
def portal_open_jbl_media(request, farmer_id: str, attachment_id: str):
    """Audit a sensitive evidence read before redirecting to Drive."""
    from core.models import JawabuFarmerMaster, MediaAttachment

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if not farmer:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    attachment = MediaAttachment.objects.filter(
        pk=attachment_id, upload_status='success',
    ).filter(
        _visit_attachment_scope(farmer)
    ).exclude(drive_url='').first()
    if not attachment:
        return JsonResponse({'ok': False, 'error': 'Visit evidence was not found.'}, status=404)
    access_error = _portal_read_access_error(request, farmer, capability='portal.jbl_media.view')
    if access_error:
        return access_error
    audit_error = _jbl_media_access_audit_error(
        farmer=farmer,
        attachment=attachment,
        actor=getattr(request, 'portal_user', None),
        request_id=_portal_request_id(request),
        access_route='drive_redirect',
    )
    if audit_error:
        return audit_error
    return HttpResponseRedirect(attachment.drive_url)


@csrf_exempt
@require_http_methods(["GET"])
def portal_open_jbl_media_signed(request, token: str):
    """Open one recently authorised evidence item in Telegram's system browser.

    The link is issued only by ``portal_jbl_media`` after normal Telegram and
    capability checks.  It expires quickly, is bound to a single evidence item
    and still records the authorised user in the access audit trail.
    """
    try:
        payload = json.loads(
            TimestampSigner(salt='portal-jbl-media-open').unsign(token, max_age=120)
        )
        farmer_id = str(payload['farmer_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'This client-media link is invalid or has expired. Return to the Portal and open it again.'}, status=404)

    from core.models import JawabuFarmerMaster
    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if not farmer:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)

    actor = None
    actor_id = str(payload.get('user_id') or '').strip()
    if actor_id:
        from django.contrib.auth import get_user_model
        actor = get_user_model().objects.filter(pk=actor_id).first()
    from core.services.telegram_auth import authentication_bypass_allowed
    local_auth_bypass = bool(
        not getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True)
        and authentication_bypass_allowed()
        and not actor_id
    )
    if (actor is None or not actor.is_active) and not local_auth_bypass:
        return JsonResponse({'ok': False, 'error': 'This media link is no longer authorized.'}, status=403)
    if actor is not None:
        from core.services.telegram_identity import user_access

        request.portal_user = actor
        request.portal_access = user_access(actor, 'jawabu_portal')
        access_error = _portal_read_access_error(
            request, farmer, capability='portal.jbl_media.view',
        )
        if access_error:
            return access_error

    attachment_id = str(payload.get('attachment_id') or '').strip()
    if attachment_id:
        from core.models import MediaAttachment

        attachment = MediaAttachment.objects.filter(
            pk=attachment_id, upload_status='success',
        ).filter(
            _visit_attachment_scope(farmer)
        ).exclude(drive_url='').first()
        if not attachment:
            return JsonResponse({'ok': False, 'error': 'Visit evidence was not found.'}, status=404)
        request_id = str(payload.get('request_id') or '')
        audit_error = _jbl_media_access_audit_error(
            farmer=farmer,
            attachment=attachment,
            actor=actor,
            request_id=request_id,
            access_route='short_lived_link',
        )
        if audit_error:
            return audit_error
        return HttpResponseRedirect(attachment.drive_url)

    legacy_index = payload.get('legacy_index')
    if not isinstance(legacy_index, int):
        return JsonResponse({'ok': False, 'error': 'Visit evidence was not found.'}, status=404)
    links = [url.strip() for url in str(farmer.jbl_media_urls or '').splitlines() if url.strip()]
    if legacy_index < 0 or legacy_index >= len(links):
        return JsonResponse({'ok': False, 'error': 'Legacy visit evidence was not found.'}, status=404)
    from core.services.jawabu_case360 import record_pipeline_event
    from core.services.jawabu_pipeline import current_workflow_state
    record_pipeline_event(
        farmer,
        action='legacy_jbl_media_viewed',
        stage_key='jbl_visit',
        actor=actor.get_username() if actor else 'signed Portal media link',
        request_id=str(payload.get('request_id') or ''),
        source='portal_media',
        new_values={'legacy_media_index': legacy_index, 'access_route': 'short_lived_link'},
        actor_user=actor,
        transition_code='jawabu.jbl_visit.legacy_media_viewed',
        from_state=current_workflow_state(farmer),
        to_state=current_workflow_state(farmer),
        revision_before=farmer.workflow_revision,
        revision_after=farmer.workflow_revision,
    )
    return HttpResponseRedirect(links[legacy_index])


@csrf_exempt
@require_http_methods(["GET"])
def portal_open_legacy_jbl_media(request, farmer_id: str, media_index: int):
    """Audit a legacy stored link before redirecting without exposing it in JSON."""
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_case360 import record_pipeline_event
    from core.services.jawabu_pipeline import current_workflow_state

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if not farmer:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    access_error = _portal_read_access_error(request, farmer, capability='portal.jbl_media.view')
    if access_error:
        return access_error
    links = [url.strip() for url in str(farmer.jbl_media_urls or '').splitlines() if url.strip()]
    if media_index < 0 or media_index >= len(links):
        return JsonResponse({'ok': False, 'error': 'Legacy visit evidence was not found.'}, status=404)
    record_pipeline_event(
        farmer,
        action='legacy_jbl_media_viewed',
        stage_key='jbl_visit',
        actor=_portal_sender_from_request(request),
        request_id=_portal_request_id(request),
        source='portal_media',
        new_values={'legacy_media_index': media_index},
        actor_user=getattr(request, 'portal_user', None),
        transition_code='jawabu.jbl_visit.legacy_media_viewed',
        from_state=current_workflow_state(farmer),
        to_state=current_workflow_state(farmer),
        revision_before=farmer.workflow_revision,
        revision_after=farmer.workflow_revision,
    )
    return HttpResponseRedirect(links[media_index])


def _portal_case_invoice(farmer_id: str, batch_id: str):
    """Resolve an invoice PDF only when it belongs to the requested case."""
    from core.models import InvoiceUploadBatch, JawabuFarmerMaster

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if not farmer:
        return None, None
    batch = InvoiceUploadBatch.objects.filter(
        pk=batch_id,
        invoices__matched_farmer=farmer,
        invoices__status='matched',
    ).exclude(drive_url='').distinct().first()
    return farmer, batch


def _portal_case_invoice_audit_error(request, *, farmer, batch, action: str):
    try:
        from core.services.compliance_audit import record_sensitive_access

        request_id = str(
            getattr(request, 'portal_request_id', '')
            or request.headers.get('X-Request-ID')
            or uuid.uuid4().hex
        )
        request.portal_request_id = request_id
        record_sensitive_access(
            workflow='portal',
            action=action,
            subject_type='invoice_upload_batch',
            subject_id=str(batch.pk),
            actor=getattr(request, 'portal_user', None),
            actor_label=_portal_sender_from_request(request),
            request_id=request_id,
            metadata={'farmer_id': str(farmer.pk), 'route': action.rsplit('.', 1)[-1]},
        )
    except Exception:
        logger.exception(
            'Could not audit Portal case invoice access batch_id=%s farmer_id=%s',
            batch.pk,
            farmer.pk,
        )
        return JsonResponse({
            'ok': False,
            'error': 'The invoice cannot be opened safely because its audit record is unavailable. Please retry shortly.',
        }, status=503)
    return None


@require_http_methods(["GET"])
def portal_preview_case_invoice(request, farmer_id: str, batch_id: str):
    """Stream an authorized invoice PDF as bounded WebView-safe HTML pages."""
    from django.utils.http import content_disposition_header

    farmer, batch = _portal_case_invoice(farmer_id, batch_id)
    if not farmer or not batch:
        return JsonResponse({'ok': False, 'error': 'Invoice document not found for this case.'}, status=404)
    access_error = _portal_read_access_error(request, farmer, capability='portal.case.read')
    if access_error:
        return access_error
    if not batch.drive_file_id:
        return JsonResponse({
            'ok': False,
            'error': 'This older invoice is available externally but cannot be previewed in the Portal.',
        }, status=404)
    try:
        from core.services.order_approval import GoogleDriveMediaStorage

        source = GoogleDriveMediaStorage().download(batch.drive_file_id)
        content = _portal_pdf_preview_html(source, batch.original_filename or 'Invoice.pdf')
    except Exception:
        logger.exception(
            'Could not prepare Portal invoice preview batch_id=%s farmer_id=%s',
            batch.pk,
            farmer.pk,
        )
        return JsonResponse({
            'ok': False,
            'error': 'The invoice could not be prepared for in-app viewing. Open it externally or retry shortly.',
        }, status=503)
    audit_error = _portal_case_invoice_audit_error(
        request, farmer=farmer, batch=batch, action='portal.case_invoice.preview',
    )
    if audit_error:
        return audit_error
    response = HttpResponse(content, content_type='text/html; charset=utf-8')
    response['Content-Disposition'] = content_disposition_header(
        False, batch.original_filename or 'Invoice.pdf',
    )
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_http_methods(["GET"])
def portal_prepare_case_invoice_open(request, farmer_id: str, batch_id: str):
    """Issue a short-lived external-browser redirect for one case invoice."""
    farmer, batch = _portal_case_invoice(farmer_id, batch_id)
    if not farmer or not batch:
        return JsonResponse({'ok': False, 'error': 'Invoice document not found for this case.'}, status=404)
    access_error = _portal_read_access_error(request, farmer, capability='portal.case.read')
    if access_error:
        return access_error
    actor = getattr(request, 'portal_user', None)
    request_id = str(
        getattr(request, 'portal_request_id', '')
        or request.headers.get('X-Request-ID')
        or uuid.uuid4().hex
    )
    request.portal_request_id = request_id
    token = TimestampSigner(salt='portal-case-invoice-open').sign(json.dumps({
        'farmer_id': str(farmer.pk),
        'batch_id': str(batch.pk),
        'user_id': str(getattr(actor, 'pk', '') or ''),
        'request_id': request_id,
    }, separators=(',', ':')))
    response = JsonResponse({
        'ok': True,
        'open_url': request.build_absolute_uri(f'/api/portal/case-invoice-open/{quote(token, safe="")}/'),
        'expires_in_seconds': 120,
    })
    response['Cache-Control'] = 'no-store'
    return response


@require_http_methods(["GET"])
def portal_open_case_invoice_signed(request, token: str):
    """Validate the short-lived case-scoped token before redirecting to Drive."""
    try:
        payload = json.loads(
            TimestampSigner(salt='portal-case-invoice-open').unsign(token, max_age=120)
        )
        farmer_id = str(payload['farmer_id'])
        batch_id = str(payload['batch_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({
            'ok': False,
            'error': 'This invoice link is invalid or has expired. Return to the Portal and open it again.',
        }, status=404)
    farmer, batch = _portal_case_invoice(farmer_id, batch_id)
    if not farmer or not batch:
        return JsonResponse({'ok': False, 'error': 'Invoice document not found for this case.'}, status=404)
    actor = None
    actor_id = str(payload.get('user_id') or '').strip()
    if actor_id:
        from django.contrib.auth import get_user_model

        actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first()
    from core.services.telegram_auth import authentication_bypass_allowed

    local_auth_bypass = bool(
        not getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True)
        and authentication_bypass_allowed()
        and not actor_id
    )
    if actor is None and not local_auth_bypass:
        return JsonResponse({'ok': False, 'error': 'This invoice link is no longer authorized.'}, status=403)
    if actor is not None:
        from core.services.telegram_identity import user_access

        request.portal_user = actor
        request.portal_access = user_access(actor, 'jawabu_portal')
        access_error = _portal_read_access_error(request, farmer, capability='portal.case.read')
        if access_error:
            return access_error
    request.portal_request_id = str(payload.get('request_id') or '')
    audit_error = _portal_case_invoice_audit_error(
        request, farmer=farmer, batch=batch, action='portal.case_invoice.external_open',
    )
    if audit_error:
        return audit_error
    response = HttpResponseRedirect(batch.drive_url)
    response['Cache-Control'] = 'no-store'
    return response


@csrf_exempt
@require_http_methods(["POST"])
def portal_clear_approval_condition(request, condition_id: str):
    """Clear one evidenced condition; the service advances only when all are met."""
    from core.models import JawabuApprovalCondition
    from core.services.jawabu_approvals import JawabuApprovalError, clear_condition
    from core.services.jawabu_pipeline import farmer_to_card

    condition = JawabuApprovalCondition.objects.select_related('approval__farmer').filter(pk=condition_id).first()
    if not condition:
        return JsonResponse({'ok': False, 'error': 'Approval condition not found.'}, status=404)
    access_error = _portal_read_access_error(request, condition.approval.farmer, capability='portal.case.read')
    if access_error:
        return access_error
    body = _json_body(request)
    try:
        clear_condition(
            condition_id=condition_id,
            actor=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            note=str(body.get('note') or '').strip(),
        )
    except (JawabuApprovalError, ValidationError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    farmer = condition.approval.farmer
    farmer.refresh_from_db()
    return JsonResponse({
        'ok': True,
        'farmer': farmer_to_card(farmer),
        'publication': _portal_publication_payload(farmer),
    })

@csrf_exempt
@require_http_methods(["GET"])
def portal_credit_queue(request):
    access_error = _portal_read_access_error(request, capability='portal.credit_queue.view')
    if access_error:
        return access_error
    """GET /api/portal/credit-queue/ — farmers awaiting credit analysis."""
    from core.services.portal_permissions import credit_ownership_default
    qs, _config = _portal_queue_queryset('credit', request)
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'queue': 'credit',
        'ownership': request.GET.get('ownership') or credit_ownership_default(getattr(request, 'portal_user', None), getattr(request, 'portal_access', None)),
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _portal_queue_filter_options(request, 'credit'),
    })


@csrf_exempt
@require_http_methods(["GET"])
def portal_jbl_visit_completion_status(request, farmer_id: str):
    """Resolve an interrupted mobile response without repeating attachments."""
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import farmer_to_card

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if not farmer:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    access_error = _portal_capability_error(request, 'portal.jbl_visit.write', farmer)
    if access_error:
        return access_error
    request_id = str(request.GET.get('request_id') or '').strip()
    if not request_id:
        return JsonResponse({'ok': False, 'error': 'The visit request key is required.'}, status=400)
    event = farmer.pipeline_events.filter(request_id=request_id, action__in=['jbl_visit_completed', 'jbl_outcome_recorded']).first()
    completed = event is not None
    return JsonResponse({
        'ok': True,
        'completed': completed,
        'visit_logged': bool(event and event.action == 'jbl_visit_completed'),
        'farmer': farmer_to_card(farmer) if completed else None,
        'outcome': farmer.jbl_visit_status if completed else '',
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_set_credit_decision(request, farmer_id: str):
    """
    POST /api/portal/credit-queue/<farmer_id>/
    Body: { decision }
    """
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import set_credit_decision, farmer_to_card

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)

    role_error = _portal_approval_authority_error(request, farmer, 'credit')
    if role_error:
        return role_error

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON body.'}, status=400)
    try:
        expected_revision = _portal_workflow_revision(body)
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    decision = str(body.get('decision') or '').strip()
    imab_created = str(body.get('imab_created') or '').strip()
    customer_no = str(body.get('customer_no') or '').strip()
    reason_code = str(body.get('reason_code') or '').strip()
    decision_comment = str(body.get('decision_comment') or '').strip()
    voice_attempt_id = str(body.get('voice_transcription_id') or '').strip()
    credit_request_id = _portal_request_id(request, body)
    from core.services.jawabu_case360 import event_request_already_processed
    credit_replayed = event_request_already_processed(farmer, credit_request_id)
    # Accepted audio is deliberately resolved and removed after the first
    # commit. A retry must use the durable decision, not expired audio.
    if voice_attempt_id and not credit_replayed:
        try:
            from core.services.portal_voice import validate_transcription_reference
            validate_transcription_reference(
                attempt_id=voice_attempt_id, user=getattr(request, 'portal_user', None),
                farmer=farmer, field_name='credit_decision_comment',
            )
        except ValueError as exc:
            return _portal_voice_error_response(exc)
    if body.get('conditions'):
        return JsonResponse({'ok': False, 'error': 'Conditional approvals are no longer supported.'}, status=400)
    if not decision:
        return JsonResponse({'ok': False, 'error': 'decision is required.'}, status=400)
    if (reason_error := _portal_pipeline_reason_error(body, decision, decision_comment)):
        return reason_error

    sender = _portal_sender_from_request(request)
    try:
        ok, error = set_credit_decision(
            farmer,
            decision=decision,
            imab_created=imab_created,
            customer_no=customer_no,
            reason_code=reason_code,
            decision_comment=decision_comment,
            sender=sender,
            request_id=credit_request_id,
            expected_revision=expected_revision,
            actor_user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            product_requirement_evidence=body.get('product_requirement_evidence'),
            product_custom_values=body.get('product_custom_values'),
        )
    except (ValueError, ValidationError) as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    if not ok:
        return JsonResponse({'ok': False, 'code': 'portal_credit_decision_blocked', 'error': error}, status=400)
    farmer.refresh_from_db()
    voice_cleanup_pending = False
    if voice_attempt_id and not credit_replayed:
        try:
            from core.services.portal_voice import resolve_transcription
            resolve_transcription(
                attempt_id=voice_attempt_id, user=getattr(request, 'portal_user', None),
                farmer=farmer, field_name='credit_decision_comment', accepted_text=decision_comment,
            )
        except Exception:
            logger.exception('Voice resolution failed after credit commit farmer_id=%s', farmer.pk)
            voice_cleanup_pending = True
    return JsonResponse({
        'ok': True,
        'farmer': farmer_to_card(farmer),
        'publication': _portal_publication_payload(farmer),
        'voice_cleanup_pending': voice_cleanup_pending,
    })



# Stage 4: Head of Rural final review

@csrf_exempt
@require_http_methods(["GET"])
def portal_final_review_queue(request):
    access_error = _portal_read_access_error(request, capability='portal.final_review.view')
    if access_error:
        return access_error
    """GET /api/portal/final-review-queue/ - canonical final decisions."""
    from core.services.jawabu_pipeline import final_review_queue
    stage = _portal_review_stage(request)
    qs = _apply_portal_ordering(_apply_county_branch_filters(
        final_review_queue(), request, capability='portal.final_review.view',
    ), params=request.GET)
    qs = _apply_portal_ordering(qs, params=request.GET)
    qs = _apply_portal_search(qs, params=request.GET)
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'queue': 'final_review',
        'review_stage': stage,
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _portal_queue_filter_options(request, 'final'),
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_set_final_decision(request, farmer_id: str):
    """
    POST /api/portal/final-review-queue/<farmer_id>/
    Body: { final_decision, decision_comment, repayment_date, repayment_tenor }
    """
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import set_final_decision, farmer_to_card

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)

    role_error = _portal_approval_authority_error(request, farmer, 'final_review')
    if role_error:
        return role_error

    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON body.'}, status=400)
    try:
        expected_revision = _portal_workflow_revision(body)
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    voice_attempt_id = str(body.get('voice_transcription_id') or '').strip()
    if voice_attempt_id:
        try:
            from core.services.portal_voice import validate_transcription_reference
            validate_transcription_reference(
                attempt_id=voice_attempt_id, user=getattr(request, 'portal_user', None),
                farmer=farmer, field_name='final_decision_comment',
            )
        except ValueError as exc:
            return _portal_voice_error_response(exc)

    final_decision = str(body.get('final_decision') or '').strip()
    decision_comment = str(body.get('decision_comment') or '').strip()
    repayment_date = str(body.get('repayment_date') or '').strip() if 'repayment_date' in body else None
    repayment_tenor = str(body.get('repayment_tenor') or '').strip() if 'repayment_tenor' in body else None
    reason_code = str(body.get('reason_code') or '').strip()
    if body.get('conditions'):
        return JsonResponse({'ok': False, 'error': 'Conditional approvals are no longer supported.'}, status=400)
    if not final_decision:
        return JsonResponse({'ok': False, 'error': 'final_decision is required.'}, status=400)
    if (reason_error := _portal_pipeline_reason_error(body, final_decision, decision_comment)):
        return reason_error

    sender = _portal_sender_from_request(request)
    try:
        ok, error = set_final_decision(
            farmer,
            final_decision=final_decision,
            decision_comment=decision_comment,
            reason_code=reason_code,
            repayment_date=repayment_date,
            repayment_tenor=repayment_tenor,
            sender=sender,
            request_id=_portal_request_id(request, body),
            expected_revision=expected_revision,
            actor_user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            product_requirement_evidence=body.get('product_requirement_evidence'),
            product_custom_values=body.get('product_custom_values'),
        )
    except (ValueError, ValidationError) as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    if not ok:
        return JsonResponse({'ok': False, 'code': 'portal_final_decision_blocked', 'error': error}, status=400)
    farmer.refresh_from_db()
    voice_cleanup_pending = False
    if voice_attempt_id:
        try:
            from core.services.portal_voice import resolve_transcription
            resolve_transcription(
                attempt_id=voice_attempt_id, user=getattr(request, 'portal_user', None),
                farmer=farmer, field_name='final_decision_comment', accepted_text=decision_comment,
            )
        except Exception:
            logger.exception('Voice resolution failed after final review commit farmer_id=%s', farmer.pk)
            voice_cleanup_pending = True
    return JsonResponse({
        'ok': True,
        'farmer': farmer_to_card(farmer),
        'publication': _portal_publication_payload(farmer),
        'voice_cleanup_pending': voice_cleanup_pending,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_case_withdrawal(request, farmer_id: str):
    from core.models import JawabuFarmerMaster
    from core.services.portal_withdrawals import STAGES, change_withdrawal, withdrawal_stage
    from core.services.jawabu_pipeline import farmer_to_card

    farmer = JawabuFarmerMaster.objects.filter(pk=farmer_id).first()
    if farmer is None:
        return JsonResponse({'ok': False, 'error': 'Case not found.'}, status=404)
    stage = withdrawal_stage(farmer)
    if stage not in STAGES:
        return JsonResponse({'ok': False, 'error': 'This case has no confirmed pre-order resume stage.'}, status=400)
    error = _portal_capability_error(request, STAGES[stage][1], farmer)
    if error:
        return error
    try:
        body = json.loads(request.body)
        if not isinstance(body, dict):
            raise ValueError('Send a JSON object.')
        farmer = change_withdrawal(
            farmer, action=body.get('action'), reason=body.get('reason'),
            expected_revision=_portal_workflow_revision(body), request_id=_portal_request_id(request, body),
            actor=request.portal_user, stage=stage,
        )
    except (ValueError, TypeError) as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'farmer': farmer_to_card(farmer), 'publication': _portal_publication_payload(farmer)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_return_for_rework(request, farmer_id: str):
    """Return an eligible Jawabu case to the preceding accountable stage."""
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import JawabuWorkflowState, farmer_to_card, return_for_rework

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    try:
        body = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON body.'}, status=400)
    try:
        expected_revision = _portal_workflow_revision(body)
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    target_state = str(body.get('target_state') or '').strip()
    capability_action = {
        JawabuWorkflowState.JBL_VISIT: 'credit.write',
        JawabuWorkflowState.CREDIT: 'final_review.write',
    }.get(target_state)
    if not capability_action:
        return JsonResponse({'ok': False, 'error': 'Select a valid return stage.'}, status=400)
    role_error = _portal_role_error(request, capability_action, farmer)
    if role_error:
        return role_error
    try:
        ok, error = return_for_rework(
            farmer,
            target_state=target_state,
            reason=str(body.get('reason') or ''),
            sender=_portal_sender_from_request(request),
            request_id=_portal_request_id(request, body),
            expected_revision=expected_revision,
            actor_user=getattr(request, 'portal_user', None),
        )
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    if not ok:
        return JsonResponse({'ok': False, 'code': 'portal_rework_blocked', 'error': error}, status=400)
    farmer.refresh_from_db()
    return JsonResponse({
        'ok': True,
        'farmer': farmer_to_card(farmer),
        'publication': _portal_publication_payload(farmer),
    })

# ── Stage 4: Requisition / Order queue ───────────────────────────────────────

@csrf_exempt
@require_http_methods(["GET"])
def portal_requisition_queue(request):
    access_error = _portal_read_access_error(request, capability='portal.requisition.view')
    if access_error:
        return access_error
    """GET /api/portal/requisition-queue/ — credit-approved farmers awaiting order."""
    from core.services.jawabu_pipeline import requisition_queue, farmer_to_card
    from core.services.requisition_partners import PARTNER_ECO, PARTNER_HB, fulfillment_partner_for_farmer
    qs = _apply_portal_ordering(_apply_county_branch_filters(
        requisition_queue(), request, capability='portal.requisition.view',
    ), params=request.GET)
    scoped_qs = qs
    qs = _apply_portal_search(qs, params=request.GET)
    requested_partner = str(request.GET.get('partner') or PARTNER_HB).strip().upper()
    if requested_partner not in {PARTNER_HB, PARTNER_ECO}:
        return JsonResponse({'ok': False, 'error': 'Choose HB or Eco-conserve.'}, status=400)
    # Partner routing depends on two canonical fields and is intentionally
    # resolved in Python so the same rule governs Sheets and finalization.
    scoped_ids = [farmer.id for farmer in qs.only('id', 'county', 'hb_sales_person', 'legacy_fulfillment_partner')
                  if fulfillment_partner_for_farmer(farmer) == requested_partner]
    qs = qs.filter(id__in=scoped_ids)
    partner_counts = {PARTNER_HB: 0, PARTNER_ECO: 0}
    for farmer in scoped_qs.only('id', 'county', 'hb_sales_person', 'legacy_fulfillment_partner'):
        partner_counts[fulfillment_partner_for_farmer(farmer)] += 1
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'queue': 'requisition',
        'fulfillment_partner': requested_partner,
        'partner_counts': partner_counts,
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _portal_queue_filter_options(request, 'requisition'),
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_assign_order(request, farmer_id: str):
    """
    Retired single-case order assignment endpoint.

    Orders are assigned from the selected-cases requisition batch flow so one
    order number and requisition date are reviewed together. This endpoint is
    retained only to direct cached Mini App clients safely; it must not mutate
    a case or payment fields.
    """
    from core.models import JawabuFarmerMaster

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)

    role_error = _portal_role_error(request, 'requisition.write', farmer)
    if role_error:
        return role_error

    return JsonResponse({
        'ok': False,
        'code': 'batch_assignment_required',
        'error': 'Individual order assignment is no longer available. Select one or more cases using the Orders queue checkboxes, then assign the batch once.',
    }, status=410)


# ── All cases + deferred ──────────────────────────────────────────────────────

@csrf_exempt
@require_http_methods(["GET"])
def portal_all_cases(request):
    """
    GET /api/portal/farmers/
    Query params: search, county, branch, status, page
    """
    from core.services.jawabu_pipeline import all_cases, farmer_to_card
    access_error = _portal_read_access_error(request)
    if access_error:
        return access_error
    search = request.GET.get('search', '').strip()
    status = _portal_filter_values(request.GET, 'status')
    qs = all_cases(search=search, status=status)
    qs = _apply_portal_ordering(_apply_county_branch_filters(
        qs, request, capability='portal.case.read',
    ), params=request.GET)
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _portal_queue_filter_options(request, 'all'),
    })


@csrf_exempt
@require_http_methods(["GET"])
def portal_deferred(request):
    access_error = _portal_read_access_error(request, capability='portal.deferred.view')
    if access_error:
        return access_error
    """GET /api/portal/deferred/ — deferred/rejected/flagged farmers."""
    qs, _config = _portal_queue_queryset('deferred', request)
    items, pagination = _paginate_qs(qs, request, page_size=10)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'queue': 'deferred',
        'farmers': _numbered_farmer_cards(items, pagination),
        'pagination': pagination,
        'filter_options': _portal_queue_filter_options(request, 'deferred'),
    })


@csrf_exempt
@require_http_methods(["GET"])
def portal_farmer_detail(request, farmer_id: str):
    """GET /api/portal/farmers/<farmer_id>/ — full detail for one farmer."""
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import farmer_to_card
    from django.db.models import Q
    from core.models import SpinCreditRequest
    started_at = time.monotonic()
    request_id = str(request.headers.get('X-Request-ID') or '').strip()
    try:
        farmer = JawabuFarmerMaster.objects.select_related('customer').get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    access_error = _portal_read_access_error(request, farmer)
    if access_error:
        return access_error
    if request.GET.get('publication_only') == '1':
        return JsonResponse({'ok': True, 'status': _portal_publication_payload(farmer)['status']})
    actor = getattr(request, 'portal_user', None)
    open_key = str(request.headers.get('X-Portal-Workspace-Open-Key') or '').strip()
    from core.services.workflow_capabilities import has_capability
    if (
        actor is not None
        and open_key
        and has_capability(
            actor,
            'jawabu_portal',
            'portal.workspace.manage',
            access=getattr(request, 'portal_access', None),
        )
    ):
        from core.services.portal_workspace import PortalWorkspaceError, record_case_open

        try:
            record_case_open(user=actor, farmer=farmer, open_key=open_key)
        except PortalWorkspaceError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    from core.services.jawabu_case360 import serialize_case360
    card = farmer_to_card(farmer)
    identity_filters = None
    if farmer.national_id:
        identity_filters = Q(national_id=farmer.national_id)
    for phone in (farmer.primary_phone, farmer.secondary_phone):
        if phone:
            phone_filter = Q(primary_phone=phone) | Q(secondary_phone=phone)
            identity_filters = (identity_filters | phone_filter) if identity_filters is not None else phone_filter
    spin_references = []
    if identity_filters:
        from core.services.workflow_data_mode import operational_spin_requests
        for record in operational_spin_requests(
            SpinCreditRequest.objects.filter(identity_filters)
        ).order_by('-created_at')[:20]:
            parsed = record.parsed_fields or {}
            links = []
            for key, label in (
                ('spin_report_url', 'SPIN report'),
                ('crb_report_url', 'CRB report'),
                ('credit_analysis_report_url', 'Credit analysis'),
            ):
                url = str(parsed.get(key) or '').strip()
                if url:
                    links.append({'label': label, 'url': url})
            for index, url in enumerate(str(parsed.get('media_urls') or '').splitlines(), start=1):
                url = url.strip()
                if url:
                    links.append({'label': f'Uploaded SPIN/CRB file {index}', 'url': url})
            spin_references.append({
                'request_type': record.get_request_type_display(),
                'status': record.get_import_status_display(),
                'created_at': record.created_at.isoformat() if record.created_at else '',
                'links': links,
                'attachment_names': record.attachment_names or [],
            })
    card['spin_references'] = spin_references
    case360 = serialize_case360(farmer, related_scope=_related_case_scope(request))
    case360['sheet_status'] = _portal_publication_payload(farmer)['status']
    from core.services.portal_decisions import current_return_reason, decision_context
    case360['return_reason'] = card['return_reason'] = current_return_reason(farmer)
    from core.services.jawabu_approvals import approval_payload
    from portal_legacy.services import case_payload
    case360['decision_context'] = decision_context(farmer, approval_payload(farmer))
    case360['legacy'] = case_payload(farmer)
    can_correct_case = has_capability(
        actor,
        'jawabu_portal',
        'portal.case.correct',
        access=getattr(request, 'portal_access', None),
    ) if actor is not None else False
    if can_correct_case:
        from core.services.portal_case_corrections import correction_payload
        case360['correction'] = correction_payload(farmer)
    case360['can_correct'] = can_correct_case
    from core.services.portal_permissions import portal_access_decision
    case360['can_resync'] = bool(actor and portal_access_decision(actor, 'portal.publication.retry',
        access=getattr(request, 'portal_access', None), resource=farmer).allowed)
    logger.info(
        'Portal Case History serialized farmer_id=%s request_id=%s duration_ms=%s',
        farmer.id, request_id or '-', int((time.monotonic() - started_at) * 1000),
    )
    return JsonResponse({'ok': True, 'farmer': card, 'case360': case360})


@csrf_exempt
@require_http_methods(["POST"])
def portal_farmer_case_correction(request, farmer_id: str):
    """Apply one revision-checked Case History correction with timeline evidence."""
    from core.models import JawabuFarmerMaster
    from core.services.portal_case_corrections import correct_case_fields

    try:
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    access_error = _portal_capability_error(request, 'portal.case.correct', farmer)
    if access_error:
        return access_error
    try:
        payload = json.loads(request.body or b'{}')
        farmer = correct_case_fields(
            farmer,
            values=payload.get('values') or {},
            expected_revision=int(payload.get('expected_revision') or 0),
            reason=payload.get('reason') or '',
            request_id=_portal_request_id(request, payload),
            actor=request.portal_user,
        )
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        status = 409 if 'changed after you opened' in str(exc) else 400
        return JsonResponse({'ok': False, 'error': str(exc)}, status=status)
    from core.services.jawabu_case360 import serialize_case360
    from core.services.portal_case_corrections import correction_payload

    case360 = serialize_case360(farmer, related_scope=_related_case_scope(request))
    case360['sheet_status'] = _portal_publication_payload(farmer)['status']
    from core.services.portal_decisions import current_return_reason, decision_context
    case360['return_reason'] = current_return_reason(farmer)
    from core.services.jawabu_approvals import approval_payload
    from portal_legacy.services import case_payload
    case360['decision_context'] = decision_context(farmer, approval_payload(farmer))
    case360['legacy'] = case_payload(farmer)
    case360['can_correct'] = True
    from core.services.portal_permissions import portal_access_decision
    case360['can_resync'] = portal_access_decision(getattr(request, 'portal_user', None), 'portal.publication.retry',
        access=getattr(request, 'portal_access', None), resource=farmer).allowed
    case360['correction'] = correction_payload(farmer)
    return JsonResponse({'ok': True, 'case360': case360})



def _requisition_sequence_queryset(request, partner: str = ''):
    from requisitions.models import OrderSequenceState
    allowed = _portal_import_group_ids(request)
    queryset = OrderSequenceState.objects.select_related('group_configuration').filter(group_configuration__enabled=True)
    if allowed is not None:
        queryset = queryset.filter(group_configuration__group_id__in=allowed)
    if partner:
        queryset = queryset.filter(partner=partner)
    return queryset.order_by('group_configuration__group_id')


@csrf_exempt
@require_http_methods(["GET", "POST"])
def portal_requisition_numbering(request):
    access_error = _portal_capability_error(request, 'portal.requisition.sequence.manage')
    if access_error:
        return access_error
    from core.models import GroupSheetConfiguration, RequisitionBatch
    from requisitions.services import proposed_number
    from requisitions.models import OrderSequenceEvent, OrderSequenceState
    if request.method == 'GET':
        from core.services.requisition_partners import PARTNER_CHOICES, order_number_for_partner
        states = {
            (row.group_configuration_id, row.partner): row
            for row in _requisition_sequence_queryset(request)
        }
        groups = []
        allowed = _portal_import_group_ids(request)
        group_query = GroupSheetConfiguration.objects.filter(enabled=True)
        if allowed is not None:
            group_query = group_query.filter(group_id__in=allowed)
        for group in group_query.order_by('group_id'):
            if (group.workflow or {}).get('type') not in {'jawabu_homebiogas', 'jawabu'}:
                continue
            for partner, _label in PARTNER_CHOICES:
                row = states.get((group.id, partner))
                next_number = row.next_number if row else 1
                groups.append({
                    'group_id': group.group_id,
                    'group_name': group.display_name or group.group_id,
                    'partner': partner,
                    'next_number': next_number,
                    'next_order_number': order_number_for_partner(partner, proposed_number(row) if row else next_number),
                    'revision': row.revision if row else 0,
                    'initialized': bool(row),
                })
        return JsonResponse({'ok': True, 'sequences': groups})
    try:
        body = json.loads(request.body)
        next_number = int(body.get('next_number'))
        expected_revision = int(body.get('expected_revision') or 0)
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Enter a valid positive next order number and revision.'}, status=400)
    reason = str(body.get('reason') or '').strip()
    request_id = _portal_request_id(request, body)
    requested_group = str(body.get('group_id') or '').strip()
    requested_partner = str(body.get('partner') or 'HB').strip().upper()
    if requested_partner not in {'HB', 'ECOCONSERVE'}:
        return JsonResponse({'ok': False, 'error': 'Choose HB or Eco-conserve.'}, status=400)
    if not reason:
        return JsonResponse({'ok': False, 'error': 'Enter an adjustment reason.'}, status=400)
    existing_event = OrderSequenceEvent.objects.filter(request_id=request_id).first() if request_id else None
    if existing_event:
        if existing_event.number_after != next_number or existing_event.reason != reason:
            return JsonResponse({'ok': False, 'error': 'This request key was already used for a different sequence adjustment.'}, status=409)
        return JsonResponse({'ok': True, 'idempotent_replay': True,
                             'group_id': existing_event.sequence.group_configuration.group_id,
                             'next_number': existing_event.number_after,
                             'revision': existing_event.revision_after})
    allowed = _portal_import_group_ids(request)
    groups = GroupSheetConfiguration.objects.filter(enabled=True)
    if allowed is not None:
        groups = groups.filter(group_id__in=allowed)
    if requested_group:
        groups = groups.filter(group_id=requested_group)
    group = next((item for item in groups.order_by('group_id') if (item.workflow or {}).get('type') in {'jawabu_homebiogas', 'jawabu'}), None)
    if not group:
        return JsonResponse({'ok': False, 'error': 'No scoped Jawabu HomeBiogas group is available.'}, status=403)
    prefix = 'ECO-' if requested_partner == 'ECOCONSERVE' else 'HB-'
    finalized = [
        int(str(value)[len(prefix):])
        for value in RequisitionBatch.objects.filter(
            group_configuration=group, fulfillment_partner=requested_partner, finalized_at__isnull=False,
        ).values_list('order_number', flat=True)
        if str(value).startswith(prefix) and str(value)[len(prefix):].isdigit()
    ]
    last_finalized = max(finalized or [0])
    if next_number <= last_finalized:
        return JsonResponse({'ok': False, 'error': f'The next number must be at least {last_finalized + 1}.'}, status=409)
    from django.db import transaction
    with transaction.atomic():
        row = OrderSequenceState.objects.select_for_update().filter(group_configuration=group, partner=requested_partner).first()
        if row and row.revision != expected_revision:
            return JsonResponse({'ok': False, 'error': 'The order sequence changed. Reload it before saving.', 'revision': row.revision}, status=409)
        if row is None:
            if expected_revision not in (0, 1):
                return JsonResponse({'ok': False, 'error': 'The order sequence has not been initialized.'}, status=409)
            row = OrderSequenceState(group_configuration=group, partner=requested_partner, next_number=next_number)
            number_before = next_number
        else:
            number_before = row.next_number
            row.next_number = next_number
            row.revision += 1
        row.updated_by = getattr(request, 'portal_user', None)
        row.adjustment_reason = reason
        row.save()
        from requisitions.services import record_sequence_event
        record_sequence_event(
            sequence=row, action='adjusted', number_before=number_before,
            number_after=row.next_number, revision_after=row.revision,
            actor=getattr(request, 'portal_user', None), reason=reason, request_id=request_id,
        )
    return JsonResponse({'ok': True, 'group_id': group.group_id, 'partner': row.partner, 'next_number': row.next_number, 'revision': row.revision})


def _active_requisition_sequence(request, partner: str, group_id=None):
    query = _requisition_sequence_queryset(request, partner)
    if group_id is not None:
        query = query.filter(group_configuration_id=group_id)
    rows = list(query[:2])
    if not rows:
        if getattr(request, 'portal_access', None) is None:
            # Authentication-disabled local/test mode has no governed staff or
            # group scope. Preserve data-only preview fixtures without making
            # this a production fallback or allowing finalization.
            from types import SimpleNamespace
            try:
                body = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                body = {}
            legacy_number = str(body.get('order_number') or '').strip()
            if legacy_number:
                return SimpleNamespace(pk=0, revision=0, next_number=legacy_number, partner=partner, legacy=True), None
        return None, JsonResponse({'ok': False, 'error': 'IT must configure the official order number before a requisition can be previewed.', 'code': 'sequence_not_initialized'}, status=409)
    if len(rows) > 1:
        return None, JsonResponse({'ok': False, 'code': 'order_group_ambiguous', 'error': 'More than one group is available for this order. Ask IT to check your Prepare Orders access.'}, status=409)
    return rows[0], None


def _portal_payment_group(request, requested_group=''):
    """Resolve one enabled Jawabu group inside the actor's complete grant scope."""
    from core.models import GroupSheetConfiguration
    allowed = _portal_import_group_ids(request)
    groups = GroupSheetConfiguration.objects.filter(enabled=True)
    if allowed is not None:
        groups = groups.filter(group_id__in=allowed)
    if requested_group:
        groups = groups.filter(group_id=requested_group)
    return next((
        item for item in groups.order_by('group_id')
        if (item.workflow or {}).get('type') in {'jawabu_homebiogas', 'jawabu'}
    ), None)


def _portal_payment_batch_queryset(request):
    from payments.models import PaymentBatch
    queryset = PaymentBatch.objects.select_related(
        'group_configuration', 'current_document',
    ).prefetch_related(
        'case_memberships__farmer', 'case_memberships__review__reviewed_by',
    )
    allowed = _portal_import_group_ids(request)
    if allowed is not None:
        queryset = queryset.filter(group_configuration__group_id__in=allowed)
    return queryset


def _portal_payment_batch_scope_error(request, batch, *, capability):
    """Require every current case in a batch to remain inside actor scope."""
    cached = getattr(batch, '_prefetched_objects_cache', {}).get('case_memberships')
    memberships = cached if cached is not None else batch.case_memberships.select_related('farmer')
    farmers = [membership.farmer for membership in memberships if membership.is_active]
    return _portal_farmers_scope_error(request, farmers, capability=capability)


def _portal_payment_batch_error(request, exc):
    from payments.services import PaymentBatchError
    if isinstance(exc, PaymentBatchError):
        from core.services.miniapp_messages import miniapp_error_response

        status = int(getattr(exc, 'status', 0) or (409 if 'changed while' in str(exc) else 400))
        return miniapp_error_response(
            request,
            str(getattr(exc, 'code', '') or 'payment_batch_invalid'),
            workflow='portal',
            status=status,
            user_message=str(exc),
            developer_message=type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
            exception=exc.__cause__ if status >= 500 else None,
        )
    return None


def _portal_payment_review_only(request):
    from core.services.workflow_capabilities import effective_capability_keys
    keys = effective_capability_keys(getattr(request, 'portal_user', None), 'jawabu_portal', access=getattr(request, 'portal_access', None))
    return 'portal.payment.review' in keys and not keys.intersection({'portal.payment.generate', 'portal.payment.prepare'})


def _portal_payment_review_ids(request, batch, capability='portal.payment.review'):
    from core.models import JawabuFarmerMaster
    from core.services.portal_permissions import scope_portal_case_queryset
    ids = [item.farmer_id for item in batch.case_memberships.all() if item.is_active]
    return set(scope_portal_case_queryset(JawabuFarmerMaster.objects.filter(pk__in=ids), getattr(request, 'portal_user', None),
        capability, access=getattr(request, 'portal_access', None)).values_list('pk', flat=True))


def _serialize_portal_payment_batch(request, batch, *, include_cases=True):
    from payments.services import serialize_batch
    from core.services.document_signoffs import can_approve_physical_signoff
    from core.services.portal_permissions import portal_access_decision

    review_only = _portal_payment_review_only(request)
    visible_ids = _portal_payment_review_ids(request, batch, 'portal.payment.review' if review_only else 'portal.payment.view')
    restricted = review_only or len(visible_ids) != sum(item.is_active for item in batch.case_memberships.all())
    payload = serialize_batch(batch, include_cases=include_cases, visible_farmer_ids=visible_ids if restricted else None)
    user, access = getattr(request, 'portal_user', None), getattr(request, 'portal_access', None)
    payload['can_generate'] = portal_access_decision(user, 'portal.payment.generate', access=access).allowed and all(
        portal_access_decision(user, 'portal.payment.generate', access=access, resource=item.farmer).allowed
        for item in batch.case_memberships.all() if item.is_active
    )
    review_ids = _portal_payment_review_ids(request, batch)
    for row in payload['cases']:
        row['can_review'] = uuid.UUID(row['farmer_id']) in review_ids
    if restricted:
        for key in ('receipt_batch_id', 'current_document_id', 'workbook_url', 'signed_scan_url'):
            payload[key] = ''
        payload.update(workbook_download_url='', workbook_filename='', can_upload_signed_scan=False, can_preview=False)
        return payload
    payload['workbook_download_url'] = _payment_workbook_download_url(request, batch)
    payload['workbook_filename'] = batch.current_document.filename if batch.current_document_id else ''
    payload['can_upload_signed_scan'] = bool(batch.current_document_id and can_approve_physical_signoff(
        getattr(request, 'portal_user', None), getattr(request, 'portal_access', None), 'payment',
    ) and _portal_saved_document_in_scope(
        request, batch.current_document.order_number, batch.current_document.farmer_ids,
        capability='portal.documents.sign',
    ))
    if batch.current_document_id:
        payload['workbook_version'] = batch.current_document.version
        payload['workbook_checksum'] = hashlib.sha256(bytes(batch.current_document.file_content or b'')).hexdigest()
    return payload


def _invoice_domain_error_response(request, exc):
    """Expose only reviewed invoice-domain guidance with a stable code."""
    from core.services.miniapp_messages import miniapp_error_response

    code = str(getattr(exc, 'code', '') or 'invalid_request')
    status = int(getattr(exc, 'status', 400) or 400)
    return miniapp_error_response(
        request,
        code,
        workflow='portal',
        status=status,
        user_message=str(exc),
        developer_message=code,
    )


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def portal_payment_batches(request):
    """List monitored payment batches or create one compact editable draft."""
    view = str(request.GET.get('view') or 'preparation')
    capability = ('portal.payment.review' if view == 'approval' else 'portal.payment.view') if request.method == 'GET' else 'portal.payment.prepare'
    access_error = _portal_capability_error(request, capability)
    if access_error:
        return access_error
    from payments.models import PaymentBatch
    from payments.services import PaymentBatchError, create_batch, serialize_batch
    if request.method == 'GET':
        if view not in {'preparation', 'approval'}:
            return JsonResponse({'ok': False, 'error': 'Choose a valid payment view.'}, status=400)
        queryset = _portal_payment_batch_queryset(request)
        search = str(request.GET.get('search') or '').strip()
        if search:
            queryset = queryset.filter(payment_number=int(search)) if search.isdecimal() and len(search) <= 18 else queryset.none()
        from payments.services import payment_queue_queryset, payment_queue_counts
        from core.services.portal_permissions import scope_portal_case_queryset
        from core.models import JawabuFarmerMaster
        access = getattr(request, 'portal_access', None)
        allowed_cases = scope_portal_case_queryset(
            JawabuFarmerMaster.objects.all(), getattr(request, 'portal_user', None), capability, access=access,
        ).values('pk') if access is not None else None
        # Drop prefetches until after filtering/counting and database pagination.
        queryset = payment_queue_queryset(queryset.prefetch_related(None), approved_farmer_ids=allowed_cases, partial_scope=_portal_payment_review_only(request))
        counts = payment_queue_counts(queryset, approval=view == 'approval')
        status = str(request.GET.get('status') or ('in_review' if view == 'approval' else 'all')).strip()
        allowed_statuses = {'in_review', 'review_complete'} if view == 'approval' else {'open', 'all', *dict(PaymentBatch.STATUS_CHOICES)}
        if status not in allowed_statuses:
            return JsonResponse({'ok': False, 'error': 'Choose a valid payment status.'}, status=400)
        if view == 'approval':
            queryset = queryset.filter(approval_queue_state=status)
        elif status == 'open':
            queryset = queryset.exclude(status__in=['completed', 'cancelled'])
        elif status != 'all':
            queryset = queryset.filter(status=status)
        start, end, pagination = _pagination_window(request, queryset.count(), page_size=10)
        page = queryset.order_by('-created_at', '-pk')[start:end].prefetch_related(
            'case_memberships__farmer', 'case_memberships__review__reviewed_by',
        )
        batches = [_serialize_portal_payment_batch(request, item, include_cases=False) for item in page]
        return JsonResponse({'ok': True, 'batches': batches, 'count': len(batches),
                             'pagination': pagination, 'counts': counts})
    body = _portal_request_data(request)
    group = _portal_payment_group(request, str(body.get('group_id') or '').strip())
    if not group:
        return JsonResponse({'ok': False, 'error': 'No scoped Jawabu group is available for payments.'}, status=403)
    try:
        batch = create_batch(
            group_configuration=group,
            actor=getattr(request, 'portal_user', None), request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)}, status=201)
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def portal_payment_sequence(request):
    """Read or explicitly align the next official payment number (IT/Operations)."""
    access_error = _portal_capability_error(request, 'portal.payment.sequence.manage')
    if access_error:
        return access_error
    from payments.models import PaymentSequenceState
    from payments.services import PaymentBatchError, adjust_sequence

    body = _portal_request_data(request) if request.method == 'PATCH' else {}
    group_id = str(body.get('group_id') or request.GET.get('group_id') or '').strip()
    group = _portal_payment_group(request, group_id)
    if not group:
        return JsonResponse({'ok': False, 'error': 'No scoped Jawabu group is available for payments.'}, status=403)
    if request.method == 'GET':
        state = PaymentSequenceState.objects.filter(group_configuration=group).first()
        return JsonResponse({
            'ok': True, 'group_id': group.group_id,
            'next_number': state.next_number if state else 1,
            # Match PaymentSequenceState's initial revision so the first
            # settings save does not immediately fail optimistic locking.
            'revision': state.revision if state else 1,
        })
    try:
        state = adjust_sequence(
            group_configuration=group, next_number=body.get('next_number'), reason=body.get('reason'),
            actor=getattr(request, 'portal_user', None), request_id=_portal_request_id(request, body),
            expected_revision=body.get('revision'),
        )
        return JsonResponse({
            'ok': True, 'group_id': group.group_id,
            'next_number': state.next_number, 'revision': state.revision,
        })
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@require_http_methods(['GET'])
def portal_payment_batch_detail(request, batch_id):
    capability = 'portal.payment.view'
    access_error = _portal_capability_error(request, capability)
    if access_error:
        return access_error
    from payments.services import serialize_batch
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    if _portal_payment_review_only(request):
        if not _portal_payment_review_ids(request, batch):
            return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    scope_error = _portal_payment_batch_scope_error(request, batch, capability=capability)
    if scope_error:
        return scope_error
    return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_case_mode(request, batch_id, farmer_id):
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from payments.services import PaymentBatchError, serialize_batch, update_case_mode
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare')
    if scope_error:
        return scope_error
    body = _portal_request_data(request)
    try:
        batch = update_case_mode(
            batch.id, farmer_id, payment_mode=body.get('payment_mode'), expected_revision=body.get('revision'),
            actor=getattr(request, 'portal_user', None), request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_cases(request, batch_id):
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from core.models import JawabuFarmerMaster
    from payments.services import PaymentBatchError, add_cases, serialize_batch
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare')
    if scope_error:
        return scope_error
    body = _portal_request_data(request)
    ids = body.get('farmer_ids') or []
    if not isinstance(ids, list):
        return JsonResponse({'ok': False, 'error': 'Select one or more cases to add.'}, status=400)
    farmers = list(JawabuFarmerMaster.objects.filter(pk__in=ids))
    for farmer in farmers:
        scope_error = _portal_read_access_error(request, farmer, capability='portal.payment.prepare')
        if scope_error:
            return scope_error
    try:
        batch = add_cases(
            batch.id, farmer_ids=ids, payment_modes=body.get('payment_modes'), expected_revision=body.get('revision'),
            actor=getattr(request, 'portal_user', None), request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_case_remove(request, batch_id, farmer_id):
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from payments.services import PaymentBatchError, remove_case, serialize_batch
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare')
    if scope_error:
        return scope_error
    body = _portal_request_data(request)
    try:
        batch = remove_case(
            batch.id, farmer_id, reason=body.get('reason'), expected_revision=body.get('revision'),
            actor=getattr(request, 'portal_user', None), request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_submit(request, batch_id):
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from payments.services import PaymentBatchError, serialize_batch, submit_for_review
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare')
    if scope_error:
        return scope_error
    body = _portal_request_data(request)
    try:
        batch = submit_for_review(
            batch.id, expected_revision=body.get('revision'), actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_case_review(request, batch_id, farmer_id):
    body = _portal_request_data(request)
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    membership = batch.case_memberships.filter(farmer_id=farmer_id, is_active=True).select_related('farmer').first()
    if not membership:
        return JsonResponse({'ok': False, 'error': 'This case is not in the payment batch.'}, status=404)
    authority_error = _portal_approval_authority_error(request, membership.farmer, 'payment_review')
    if authority_error:
        return authority_error
    from payments.services import PaymentBatchError, review_case, serialize_batch
    try:
        batch = review_case(
            batch.id, farmer_id, decision=body.get('decision'), comment=body.get('comment'), pricing=body.get('pricing'),
            expected_revision=body.get('revision'), actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_generate(request, batch_id):
    access_error = _portal_capability_error(request, 'portal.payment.generate')
    if access_error:
        return access_error
    from payments.services import PaymentBatchError, generate_reviewed_workbook, serialize_batch
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.generate')
    if scope_error:
        return scope_error
    for membership in batch.case_memberships.filter(is_active=True).select_related('farmer'):
        authority_error = _portal_approval_authority_error(request, membership.farmer, 'payment_review')
        if authority_error:
            return authority_error
    body = _portal_request_data(request)
    try:
        if request.FILES or body.get('action') == 'revise':
            from payments.revisions import upload
            file = request.FILES.get('revised_excel')
            if not file or not file.name.lower().endswith('.xlsx') or file.size > 10 * 1024**2:
                raise PaymentBatchError('Choose a revised .xlsx file up to 10 MB.')
            batch = upload(batch.id, body.get('document_id'), file.read(), body.get('revision'),
                           request.portal_user, _portal_request_id(request, body))
        else:
            batch = generate_reviewed_workbook(
                batch.id, expected_revision=body.get('revision'), actor=getattr(request, 'portal_user', None),
                actor_label=_portal_sender_from_request(request), request_id=_portal_request_id(request, body),
            )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
def portal_payment_batch_cancel(request, batch_id):
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from payments.services import PaymentBatchError, cancel_batch, serialize_batch
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare')
    if scope_error:
        return scope_error
    body = _portal_request_data(request)
    try:
        batch = cancel_batch(
            batch.id, reason=body.get('reason'), expected_revision=body.get('revision'),
            actor=getattr(request, 'portal_user', None), request_id=_portal_request_id(request, body),
        )
        return JsonResponse({'ok': True, 'batch': _serialize_portal_payment_batch(request, batch)})
    except PaymentBatchError as exc:
        return _portal_payment_batch_error(request, exc)


@require_http_methods(['GET', 'HEAD'])
def portal_payment_batch_workbook(request, batch_id):
    """Download the retained current workbook without depending on Drive/WebView behavior."""
    if _portal_payment_review_only(request):
        return JsonResponse({'ok': False, 'error': 'Workbook access requires batch document authority.'}, status=403)
    from django.utils.http import content_disposition_header

    access_error = _portal_capability_error(request, 'portal.payment.view')
    if access_error:
        return access_error
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).first()
    if not batch or not batch.current_document_id:
        return JsonResponse({'ok': False, 'error': 'The current payment workbook was not found.'}, status=404)
    document = batch.current_document
    if not _portal_saved_document_in_scope(
        request, document.order_number, document.farmer_ids, capability='portal.payment.view',
    ):
        return JsonResponse({'ok': False, 'error': 'You do not have access to this payment workbook.'}, status=403)
    data = bytes(document.file_content or b'')
    if not data:
        return JsonResponse({'ok': False, 'error': 'The retained payment workbook is unavailable. Generate it again.'}, status=404)
    response = HttpResponse(
        b'' if request.method == 'HEAD' else data,
        content_type=document.content_type or 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = content_disposition_header(True, document.filename or f'Payment-{batch.payment_number}.xlsx')
    response['Content-Length'] = str(len(data))
    return response


@require_http_methods(['GET'])
def portal_payment_batch_preview(request, batch_id):
    """Preview this batch without allocating a number or publishing a document."""
    if _portal_payment_review_only(request):
        return JsonResponse({'ok': False, 'error': 'Workbook previews require batch document access.'}, status=403)
    from decimal import Decimal, InvalidOperation
    from core.services.payment_documents import payment_readiness

    access_error = _portal_capability_error(request, 'portal.payment.view')
    if access_error:
        return access_error
    batch = _portal_payment_batch_queryset(request).filter(pk=batch_id).select_related('current_document').first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.view')
    if scope_error:
        return scope_error
    memberships = list(batch.case_memberships.filter(is_active=True).select_related('farmer', 'review').order_by('added_at'))
    if batch.current_document_id:
        # These rows were captured when the immutable official workbook was made.
        rows = (batch.current_document.validation_summary or {}).get('preview_rows') or []
        if not rows:
            return JsonResponse({'ok': False, 'error': 'The saved payment preview is unavailable. Download the workbook instead.'}, status=404)
        blocked = []
    else:
        ids = [str(item.farmer_id) for item in memberships]
        comments = {str(item.farmer_id): item.review.comment for item in memberships if hasattr(item, 'review')}
        modes = {str(item.farmer_id): item.payment_mode for item in memberships}
        readiness = payment_readiness('PAYMENT-DRAFT', farmer_ids=ids, case_call_up_comments=comments, case_payment_modes=modes)
        rows = [item['row'] for item in readiness['ready']]
        blocked = [
            {'customer_name': item['customer_name'], 'missing': item['missing']}
            for item in readiness['blocked']
        ]
        found_ids = {item['farmer_id'] for item in readiness['ready'] + readiness['blocked']}
        blocked.extend(
            {'customer_name': item.farmer.customer_name, 'missing': ['Case is no longer active.']}
            for item in memberships if str(item.farmer_id) not in found_ids
        )
    from payments.pricing import reconciliation
    amount_keys = ('hb_invoice_amount', 'expected_invoice_amount', 'discount', 'deposit_paid_hbg', 'deposit_paid_jbl', 'loan_amount')
    totals = {}
    for key in amount_keys:
        total = Decimal('0')
        for row in rows:
            try:
                total += Decimal(str(row.get(key) or '0').replace(',', ''))
            except (InvalidOperation, ValueError):
                continue
        totals[key] = str(total)
    return JsonResponse({'ok': True, 'preview': {
        'draft': not bool(batch.current_document_id),
        'payment_number': batch.payment_number if batch.current_document_id else '',
        'order_numbers': sorted({str(row.get('order_no')) for row in rows if row.get('order_no')}),
        'ready_count': len(rows), 'rows': rows, 'totals': totals, 'blocked': blocked, 'reconciliation': reconciliation(rows),
    }})


@csrf_exempt
@require_http_methods(['GET', 'HEAD'])
def portal_payment_workbook_download(request, token: str):
    """Serve one short-lived, user-bound workbook to Telegram's downloader."""
    try:
        payload = json.loads(TimestampSigner(salt='portal-payment-workbook-download').unsign(token, max_age=900))
        batch_id = payload.get('batch_id')
        document_id = payload.get('document_id')
        if bool(batch_id) == bool(document_id):
            raise ValueError('Choose one retained workbook.')
        workbook_id = uuid.UUID(str(document_id)) if document_id else str(batch_id)
        actor_id = str(payload['user_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Download link expired. Reopen this payment and try again.'}, status=404)
    from django.contrib.auth import get_user_model
    from core.services.telegram_identity import user_access

    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first() if actor_id else None
    if actor is None:
        return JsonResponse({'ok': False, 'error': 'This download link is no longer authorized.'}, status=403)
    request.portal_user = actor
    request.portal_access = user_access(actor, 'jawabu_portal')
    if _portal_payment_review_only(request):
        return JsonResponse({'ok': False, 'error': 'Workbook downloads require batch document access.'}, status=403)
    if document_id:
        from core.models import PaymentDocument
        from core.services.compliance_audit import record_sensitive_access
        if _portal_capability_error(request, 'portal.documents.view'):
            return JsonResponse({'ok': False, 'error': 'You no longer have access to this payment workbook.'}, status=403)
        document = PaymentDocument.objects.filter(pk=workbook_id).first()
        if not document or not _portal_saved_document_in_scope(
            request, document.order_number, document.farmer_ids, capability='portal.documents.view',
        ):
            return JsonResponse({'ok': False, 'error': 'The payment workbook was not found in your scope.'}, status=404)
        data = bytes(document.file_content or b'')
        if document.version != payload.get('version') or hashlib.sha256(data).hexdigest() != payload.get('checksum'):
            return JsonResponse({'ok': False, 'error': 'This workbook has changed. Reopen Document History and download again.'}, status=409)
        record_sensitive_access(workflow='portal', action='portal.payment_document.download',
            subject_type='payment_document', subject_id=str(document.pk), actor=actor,
            actor_label=_portal_sender_from_request(request), request_id=_portal_request_id(request))
        return _portal_download_response(request, data, content_type=document.content_type,
            filename=str(document.filename or '').strip() or f'Payment-{document.payment_number}.xlsx')
    if _portal_capability_error(request, 'portal.payment.view'):
        return JsonResponse({'ok': False, 'error': 'You no longer have access to this payment workbook.'}, status=403)
    batch = _portal_payment_batch_queryset(request).filter(pk=workbook_id).select_related('current_document').first()
    if not batch or not batch.current_document_id:
        return JsonResponse({'ok': False, 'error': 'The current payment workbook was not found.'}, status=404)
    scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.view')
    if scope_error:
        return scope_error
    data = bytes(batch.current_document.file_content or b'')
    if not data:
        return JsonResponse({'ok': False, 'error': 'The retained payment workbook is unavailable.'}, status=404)
    filename = str(batch.current_document.filename or '').strip() or f'Payment-{batch.payment_number}.xlsx'
    return _portal_download_response(request, data,
        content_type=batch.current_document.content_type or 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        filename=filename,
    )


@csrf_exempt
@require_http_methods(["POST"])
def portal_requisition_preview(request):
    """POST /api/portal/requisition-queue/preview/ - validate selected clients before generating Excel."""
    # The in-app preview is intentionally data-only. Workbook rendering in a
    # Telegram WebView is unreliable and belongs to the confirmed download.
    access_error = _portal_capability_error(request, 'portal.requisition.finalize')
    if access_error:
        return access_error
    preview_format = 'document'
    try:
        preview_body = json.loads(request.body or b'{}')
        if not isinstance(preview_body, dict):
            raise ValueError('Select cases from Prepare Orders.')
        preview_ids = preview_body.get('farmer_ids') or []
        if not isinstance(preview_ids, list) or not preview_ids or len(preview_ids) != len(set(map(str, preview_ids))):
            return JsonResponse({'ok': False, 'code': 'order_selection_required',
                                 'error': 'Select at least one case, without duplicate selections.',
                                 'field_errors': {'farmer_ids': 'Select at least one case, without duplicates.'}}, status=400)
        preview_ids = [str(uuid.UUID(str(value))) for value in preview_ids]
        from core.models import JawabuFarmerMaster
        from core.services.requisition_partners import order_number_for_partner, require_single_fulfillment_partner
        preview_farmers = list(JawabuFarmerMaster.objects.filter(id__in=preview_ids))
        if len(preview_farmers) != len(preview_ids):
            raise ValueError('A selected case is no longer available. Refresh Prepare Orders and select the cases again.')
        partner = require_single_fulfillment_partner(preview_farmers)
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        return JsonResponse({'ok': False, 'code': 'order_partner_invalid', 'error': str(exc) or 'Select at least one customer.'}, status=400)
    access_error = _portal_farmers_scope_error(request, preview_farmers, capability='portal.requisition.finalize')
    if access_error:
        return access_error
    groups = {farmer.group_configuration_id for farmer in preview_farmers}
    if len(groups) > 1:
        return JsonResponse({'ok': False, 'error': 'Select cases from one group for this order.'}, status=400)
    sequence, sequence_error = _active_requisition_sequence(request, partner, next(iter(groups)))
    if sequence_error:
        return sequence_error
    from requisitions.services import proposed_number, unsigned_daily_orders
    number = proposed_number(sequence) if not getattr(sequence, 'legacy', False) else sequence.next_number
    forced_order_number = (
        str(sequence.next_number)
        if getattr(sequence, 'legacy', False)
        else order_number_for_partner(partner, number)
    )
    parsed, error_response = _parse_requisition_workbook_payload(
        request, allow_blocked=True,
        forced_order_number=forced_order_number,
        merge_existing=False,
    )
    if error_response:
        return error_response

    farmers = parsed['farmers']
    farmer_ids = parsed['farmer_ids']
    order_number = parsed['order_number']
    requisition_date = parsed['requisition_date']
    access_error = _portal_farmers_scope_error(request, farmers, capability='portal.requisition.finalize')
    if access_error:
        return access_error

    targets = [] if getattr(sequence, 'legacy', False) else unsigned_daily_orders(sequence, requisition_date)
    targets = [target for target in targets if not _portal_farmers_scope_error(request, _farmers_for_batch(target.order_number, target.farmer_ids), capability='portal.requisition.finalize')]
    target = None
    target_id = str(preview_body.get('append_batch_id') or '')
    if target_id:
        target = next((item for item in targets if str(item.pk) == target_id), None)
        if target is None:
            return JsonResponse({'ok': False, 'error': 'That order is no longer available for additions. Refresh and preview again.'}, status=409)
        order_number = target.order_number
        combined = {str(f.pk): f for f in _farmers_for_batch(order_number, target.farmer_ids)}
        combined.update({str(f.pk): f for f in farmers})
        farmers = list(combined.values())
        parsed['ready'], parsed['blocked'], parsed['warnings'] = _validate_requisition_farmers(farmers)
    if any(f.order_number and (not target or str(f.pk) not in target.farmer_ids) for f in farmers):
        return JsonResponse({'ok': False, 'error': 'A selected case already has an order. Refresh the queue.'}, status=409)
    warnings = list(parsed['warnings'])
    if parsed['existing_order_count']:
        warnings.append({
            'message': (
                f"Order number {order_number} already exists on "
                f"{parsed['existing_order_count']} other client(s). "
                "This preview includes the original clients and the newly selected clients."
            ),
        })
    revisions = {
        str(farmer.id): int(getattr(farmer, 'workflow_revision', 1) or 1)
        for farmer in farmers
    }
    signed = {
        'user_id': str(getattr(getattr(request, 'portal_user', None), 'pk', '') or ''),
        'sequence_id': sequence.pk, 'sequence_revision': sequence.revision,
        'sequence_number': number, 'order_number': order_number,
        'append_batch_id': str(target.pk) if target else '',
        'append_version': target.version if target else None,
        'partner': partner, 'requisition_date': requisition_date.isoformat(),
        'farmer_ids': sorted(str(farmer.id) for farmer in farmers),
        'workflow_revisions': revisions,
    }
    preview_token = TimestampSigner(salt='portal-requisition-finalize').sign(json.dumps(signed, sort_keys=True))
    return JsonResponse({
        'ok': True,
        'order_number': order_number,
        'append_batch_id': str(target.pk) if target else '',
        'existing_count': len(target.farmer_ids) if target else 0,
        'append_candidates': [{'id': str(item.pk), 'order_number': item.order_number, 'version': item.version,
                               'farmer_count': item.farmer_count} for item in targets],
        'fulfillment_partner': partner,
        'requisition_date': requisition_date.isoformat(),
        'ready_count': len(parsed['ready']),
        'blocked_count': len(parsed['blocked']),
        'warning_count': len(warnings),
        'ready': parsed['ready'],
        'blocked': parsed['blocked'],
        'warnings': warnings,
        # The preview is read-only, but it is the point at which a selected
        # batch becomes an intentional generation request. Return the current
        # server revisions so the subsequent write protects only changes made
        # after this preview, rather than failing because a background queue
        # refresh left the checkbox with an older display revision.
        'workflow_revisions': revisions,
        'sequence_revision': sequence.revision,
        'preview_token': preview_token,
        'workbook_preview': None,
        'preview_format': preview_format,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_requisition_workbook_preview(request):
    return JsonResponse({'ok': False, 'code': 'client_upgrade_required', 'error': 'Refresh Portal and preview the order from Prepare Orders.'}, status=426)
    """Legacy Drive-backed preview endpoint retained for old Mini App clients.

    The current UI never calls this side-effecting endpoint: it renders the
    values in-app and only generates the confirmed Excel output after review.
    """
    from django.utils import timezone
    from core.models import RequisitionBatch
    from core.services.requisition import RequisitionTemplateError, generate_requisition_excel, requisition_template_for_partner
    from core.services.requisition_partners import order_number_for_partner, require_single_fulfillment_partner

    parsed, error_response = _parse_requisition_workbook_payload(request)
    if error_response:
        return error_response

    farmers = parsed['farmers']
    order_number = parsed['order_number']
    requisition_date = parsed['requisition_date']
    access_error = _portal_capability_error(request, 'portal.requisition.write') or _portal_farmers_scope_error(request, farmers, {'operations'}, capability='portal.requisition.write')
    if access_error:
        return access_error
    try:
        xlsx_bytes = generate_requisition_excel(farmers, order_number, requisition_date)
    except RequisitionTemplateError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except FileNotFoundError:
        logger.exception('Requisition template file is missing.')
        return JsonResponse({
            'ok': False,
            'error': 'The requisition Excel template file is missing. Upload it in Django Admin > Requisition templates and mark it active.',
        }, status=400)

    sender = _portal_sender_from_request(request)
    from django.db import transaction

    # Reserve a new preview version before the external upload. This keeps
    # repeated previews as identifiable snapshots instead of overwriting one
    # batch row or creating same-name Drive files.
    with transaction.atomic():
        batch = (
            RequisitionBatch.objects.select_for_update()
            .filter(order_number=order_number)
            .first()
        )
        if batch is None:
            batch = RequisitionBatch(order_number=order_number, preview_version=1)
        else:
            batch.preview_version = (batch.preview_version or 0) + 1
        filename = f"JBL_Requisition_Form_{order_number}_preview_v{batch.preview_version}.xlsx"
        batch.requisition_date = requisition_date
        batch.preview_filename = filename
        batch.preview_generated_by = sender
        batch.preview_generated_at = timezone.now()
        batch.preview_error = 'Drive synchronization pending.'
        batch.farmer_ids = [str(farmer.id) for farmer in farmers]
        batch.farmer_count = len(farmers)
        if not batch.version:
            batch.status = 'preview'
        summary = _invoice_summary_for_batch(farmers, batch.invoice_summary)
        batch.invoice_summary = summary
        batch.save()
    from core.services.document_sync import mark_drive_attempt, mark_drive_failure, mark_drive_success
    mark_drive_attempt(batch, prefix='preview_drive')
    try:
        drive_file_id, drive_url = _upload_generated_workbook_to_drive(xlsx_bytes, filename, order_number)
    except Exception as exc:
        logger.exception('Requisition preview workbook was not stored in Google Drive.')
        mark_drive_failure(
            batch, 'Drive upload failed; retry required.',
            prefix='preview_drive', error_field='preview_error',
        )
        return JsonResponse({
            'ok': False,
            'error': 'Requisition preview could not be stored. Check synchronization status and retry.',
        }, status=502)

    mark_drive_success(
        batch, file_id=drive_file_id, url=drive_url,
        prefix='preview_drive', error_field='preview_error',
    )

    return JsonResponse({
        'ok': True,
        'filename': filename,
        'drive_url': drive_url,
        'batch': _serialize_batch(batch, farmers, request),
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_requisition_finalize(request):
    """Finalize exactly the revision-bound preview under the official sequence."""
    access_error = _portal_capability_error(request, 'portal.requisition.finalize')
    if access_error:
        return access_error
    try:
        body = json.loads(request.body)
        token = str(body.get('preview_token') or '')
        signed = json.loads(TimestampSigner(salt='portal-requisition-finalize').unsign(token, max_age=900))
    except (json.JSONDecodeError, BadSignature, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'This preview expired. Preview the selected cases again.', 'code': 'preview_expired'}, status=409)
    actor_id = str(getattr(getattr(request, 'portal_user', None), 'pk', '') or '')
    if str(signed.get('user_id') or '') != actor_id:
        return JsonResponse({'ok': False, 'code': 'order_preview_wrong_user', 'error': 'This preview belongs to another user. Open Prepare Orders and create your own preview.'}, status=403)
    request_id = _portal_request_id(request, body)
    if not request_id:
        return JsonResponse({'ok': False, 'code': 'order_request_required', 'error': 'Refresh the Portal and preview the order again before finalizing.'}, status=400)

    from datetime import date as _date
    from django.db import transaction
    from core.models import JawabuFarmerMaster, RequisitionBatch
    from core.services.jawabu_pipeline import assign_order
    from core.services.requisition import RequisitionTemplateError, generate_requisition_excel, requisition_template_for_partner
    from core.services.requisition_partners import order_number_for_partner, require_single_fulfillment_partner
    from core.services.workflow_transitions import validate_workflow_revision
    from requisitions.models import OrderSequenceEvent, OrderSequenceState, OrderWorkspaceEvent
    from requisitions.services import proposed_number, claim_number, signed_order, retain_workbook_version

    farmer_ids = sorted(str(value) for value in signed.get('farmer_ids') or [])
    membership_digest = hashlib.sha256('\n'.join(farmer_ids).encode()).hexdigest()
    payload_digest = hashlib.sha256(
        json.dumps(signed, sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()
    existing = RequisitionBatch.objects.filter(generation_request_id=request_id).first()
    prior_event = OrderWorkspaceEvent.objects.filter(request_id=request_id).select_related('batch').first()
    if prior_event:
        if prior_event.actor_id != getattr(request.portal_user, 'pk', None) or prior_event.metadata.get('payload_digest') != payload_digest:
            return JsonResponse({'ok': False, 'error': 'This attempt was already used for different order details.'}, status=409)
        existing = prior_event.batch
    if existing:
        if not prior_event and existing.finalization_payload_digest and existing.finalization_payload_digest != payload_digest:
            return JsonResponse({'ok': False, 'code': 'order_request_conflict', 'error': 'This attempt refers to a different order preview. Check Order Details, then return to Prepare Orders and preview again.'}, status=409)
        if not prior_event and not existing.finalization_payload_digest and (
            existing.membership_digest != membership_digest
            or str(existing.order_number) != str(signed.get('order_number'))
            or (existing.requisition_date.isoformat() if existing.requisition_date else '') != str(signed.get('requisition_date'))
        ):
            return JsonResponse({'ok': False, 'code': 'order_request_conflict', 'error': 'This attempt refers to different order details. Check Order Details, then return to Prepare Orders and preview again.'}, status=409)
        farmers = _farmers_for_batch(existing.order_number, existing.farmer_ids)
        scope_error = _portal_farmers_scope_error(
            request, farmers, capability='portal.requisition.finalize',
        )
        if scope_error:
            return scope_error
        return JsonResponse({'ok': True, 'idempotent_replay': True, 'filename': existing.filename,
                             'batch': _serialize_batch(existing, farmers, request),
                             'download_url': _batch_download_url(request, str(existing.pk))})
    try:
        requisition_date = _date.fromisoformat(str(signed['requisition_date']))
        # Template download and workbook rendering must not hold finance locks.
        source_sequence = OrderSequenceState.objects.get(pk=signed['sequence_id'])
        partner = str(signed.get('partner') or source_sequence.partner)
        source_farmers = list(JawabuFarmerMaster.objects.filter(pk__in=farmer_ids).order_by('pk'))
        if len(source_farmers) != len(farmer_ids):
            return JsonResponse({'ok': False, 'code': 'order_case_missing', 'error': 'A previewed case is no longer available. Refresh Prepare Orders.'}, status=409)
        scope_error = _portal_farmers_scope_error(request, source_farmers, capability='portal.requisition.finalize')
        if scope_error:
            return scope_error
        for farmer in source_farmers:
            validate_workflow_revision(farmer, (signed.get('workflow_revisions') or {}).get(str(farmer.pk)))
        template = requisition_template_for_partner(partner)
        xlsx_bytes = generate_requisition_excel(source_farmers, str(signed['order_number']), requisition_date, partner=partner, template=template)
        with transaction.atomic():
            sequence = OrderSequenceState.objects.select_for_update().get(pk=signed['sequence_id'])
            # A concurrent duplicate may have committed while this request
            # waited for the allocator. Recheck under the same lock.
            replay = OrderWorkspaceEvent.objects.filter(request_id=request_id).select_related('batch').first()
            if replay:
                if replay.actor_id != request.portal_user.pk or replay.metadata.get('payload_digest') != payload_digest:
                    raise ValueError('This attempt was used for different order details.')
                replay_farmers = _farmers_for_batch(replay.batch.order_number, replay.batch.farmer_ids)
                scope_error = _portal_farmers_scope_error(request, replay_farmers, capability='portal.requisition.finalize')
                if scope_error:
                    return scope_error
                return JsonResponse({'ok': True, 'idempotent_replay': True,
                    'batch': _serialize_batch(replay.batch, replay_farmers, request),
                    'filename': replay.batch.filename,
                    'download_url': _batch_download_url(request, str(replay.batch_id))})
            # Legacy previews predate partner routing. Their sequence is the
            # authoritative route, while all new previews bind the partner.
            partner = str(signed.get('partner') or sequence.partner)
            signed_sequence_number = signed.get('sequence_number', signed.get('order_number'))
            if sequence.partner != partner or sequence.revision != int(signed['sequence_revision']) or proposed_number(sequence) != int(signed_sequence_number):
                return JsonResponse({'ok': False, 'error': 'The official order number changed. Preview again.', 'code': 'sequence_changed'}, status=409)
            target = None
            if signed.get('append_batch_id'):
                target = RequisitionBatch.objects.select_for_update().get(pk=signed['append_batch_id'])
                from requisitions.services import order_has_finance_evidence, has_signed_scan
                if (target.version != signed.get('append_version') or target.status in {'cancelled', 'preview'}
                    or target.group_configuration_id != sequence.group_configuration_id or target.fulfillment_partner != partner
                    or target.requisition_date != requisition_date or has_signed_scan(target)
                    or not set(target.farmer_ids).issubset(farmer_ids) or order_has_finance_evidence(target)):
                    raise ValueError('This order changed or was signed. Preview again.')
            farmers = list(JawabuFarmerMaster.objects.select_for_update().filter(id__in=farmer_ids).order_by('id'))
            if len(farmers) != len(farmer_ids):
                return JsonResponse({'ok': False, 'code': 'order_case_missing', 'error': 'A previewed case is no longer available. Refresh Prepare Orders and select the cases again.'}, status=409)
            scope_error = _portal_farmers_scope_error(request, farmers, capability='portal.requisition.finalize')
            if scope_error:
                return scope_error
            if require_single_fulfillment_partner(farmers) != partner:
                return JsonResponse({'ok': False, 'code': 'order_partner_changed', 'error': 'A selected case changed fulfilment partner. Preview the order again.'}, status=409)
            revisions = signed.get('workflow_revisions') or {}
            for farmer in farmers:
                validate_workflow_revision(farmer, revisions.get(str(farmer.id)))
            ready, blocked, _warnings = _validate_requisition_farmers(farmers)
            if blocked or len(ready) != len(farmers):
                first = blocked[0] if blocked else {}
                name = first.get('farmer', {}).get('customer_name') or 'A selected customer'
                reasons = ' '.join(first.get('missing') or [])
                return JsonResponse({'ok': False, 'error': f'{name}: {reasons or "This case is no longer ready for an order."} Correct the case details, then preview again.', 'code': 'order_cases_not_ready', 'blocked': blocked}, status=409)
            order_number = target.order_number if target else order_number_for_partner(partner, int(signed_sequence_number))
            if order_number != signed['order_number']:
                raise ValueError('The order number changed. Preview the order again.')
            sender = _portal_sender_from_request(request)
            for farmer in farmers:
                if target and str(farmer.pk) in target.farmer_ids:
                    if farmer.order_number != target.order_number or farmer.requisition_batch_id not in (None, target.pk):
                        raise ValueError('An order assignment changed. Preview again.')
                    continue
                ok, assignment_error = assign_order(
                    farmer, order_number=order_number, requisition_date=requisition_date,
                    sender=sender, request_id=f'{request_id}:{farmer.id}',
                    expected_revision=revisions[str(farmer.id)],
                    actor_user=getattr(request, 'portal_user', None),
                )
                if not ok:
                    raise ValueError(assignment_error)
            checksum = hashlib.sha256(xlsx_bytes).hexdigest()
            from requisitions.services import retain_finalized_requisition, record_sequence_event, record_workspace_event
            values = dict(
                group_configuration=sequence.group_configuration,
                fulfillment_partner=partner, requisition_template=template,
                order_number=order_number, generation_request_id=request_id, version=1,
                requisition_date=requisition_date, generated_by=sender,
                filename=f'{"ECO" if partner == "ECOCONSERVE" else "HB"}_Requisition_Form_{order_number}_v{target.version + 1 if target else 1}.xlsx', file_content=xlsx_bytes,
                content_checksum=checksum, membership_digest=membership_digest,
                finalization_payload_digest=payload_digest,
                finalized_at=timezone.now(), finalized_by=getattr(request, 'portal_user', None),
                farmer_ids=farmer_ids, farmer_count=len(farmers), status='generated',
                drive_upload_error='Drive synchronization pending.',
                invoice_summary=_invoice_summary_for_batch(farmers, {}),
            )
            if target:
                # Capture legacy current bytes before the first amendment.
                if not target.workbook_versions.filter(version=target.version).exists():
                    retain_workbook_version(target)
                version = target.version + 1
                for key, value in values.items():
                    if key not in {'generation_request_id', 'version'}:
                        setattr(target, key, value)
                target.version = version
                target.drive_url = ''
                target.drive_file_id = ''
                target.drive_next_retry_at = None
                target.save()
                batch = target
                retain_workbook_version(batch)
            else:
                batch = retain_finalized_requisition(**values)
                claim_number(sequence, batch, actor=request.portal_user, request_id=request_id)
            JawabuFarmerMaster.objects.filter(pk__in=farmer_ids).update(requisition_batch=batch)
            record_workspace_event(batch=batch, action='appended' if target else 'generated',
                version=batch.version, actor=request.portal_user, request_id=request_id,
                metadata={'payload_digest': payload_digest, 'farmer_ids': farmer_ids})
    except RequisitionTemplateError:
        logger.exception('Portal order finalization rejected: requisition template requires attention')
        return JsonResponse({'ok': False, 'code': 'order_template_unavailable', 'error': 'The requisition workbook template needs attention. Ask IT to check Requisition templates in Django Admin, then retry. Your order has not been finalized.'}, status=400)
    except (OrderSequenceState.DoesNotExist, KeyError, TypeError, ValueError) as exc:
        response = _portal_workflow_error(exc)
        if response:
            return response
        logger.exception('Portal order finalization rejected: invalid finalization data')
        return JsonResponse({'ok': False, 'code': 'order_finalization_invalid', 'error': 'This order could not be finalized. Preview the selected customers again. If it still fails, ask IT for help using the request reference.'}, status=400)
    return JsonResponse({'ok': True, 'filename': batch.filename,
                         'download_url': _batch_download_url(request, str(batch.pk)),
                         'batch': _serialize_batch(batch, farmers, request), 'drive_sync_pending': True})


@csrf_exempt
@require_http_methods(["POST"])
def portal_requisition_generate(request):
    """
    POST /api/portal/requisition-queue/generate/
    Body: { farmer_ids: [...], order_number: "...", requisition_date: "..." }
    """
    return JsonResponse({
        'ok': False,
        'error': 'This Portal version can no longer generate an editable order. Preview the cases and use Finalize Order.',
        'code': 'client_upgrade_required',
    }, status=426)

    from core.models import RequisitionBatch
    from core.services.jawabu_pipeline import assign_order
    from core.services.requisition import RequisitionTemplateError, generate_requisition_excel

    parsed, error_response = _parse_requisition_workbook_payload(request)
    if error_response:
        return error_response
    body = parsed['body']
    farmers = parsed['farmers']
    order_number = parsed['order_number']
    requisition_date = parsed['requisition_date']
    access_error = _portal_capability_error(request, 'portal.requisition.write') or _portal_farmers_scope_error(request, farmers, capability='portal.requisition.write')
    if access_error:
        return access_error
    # A Mini App can lose the response while the local transaction commits.
    # Replay the already committed workbook for the same retry key instead of
    # assigning the order or creating another version a second time.
    batch_request_id = _portal_request_id(request, body)
    if batch_request_id:
        existing_batch = RequisitionBatch.objects.filter(generation_request_id=batch_request_id).first()
        if existing_batch:
            existing_farmers = _farmers_for_batch(existing_batch.order_number, existing_batch.farmer_ids or None)
            existing_scope_error = _portal_farmers_scope_error(request, existing_farmers, capability='portal.requisition.write')
            if existing_scope_error:
                return existing_scope_error
            payload = {
                'ok': True,
                'idempotent_replay': True,
                'filename': existing_batch.filename,
                'drive_url': getattr(existing_batch, 'drive_url', '') or '',
                'download_url': _batch_download_url(request, existing_batch.order_number) if existing_batch.file_content else '',
                'batch': _serialize_batch(existing_batch, existing_farmers, request),
            }
            if body.get('return_url'):
                return JsonResponse(payload)
            response = HttpResponse(existing_batch.file_content, content_type=existing_batch.content_type)
            response['Content-Disposition'] = f'attachment; filename="{existing_batch.filename}"'
            return response
    try:
        expected_revisions = _requisition_assignment_revisions(
            body,
            farmers,
            order_number,
            requisition_date,
        )
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    try:
        xlsx_bytes = generate_requisition_excel(farmers, order_number, requisition_date)
    except RequisitionTemplateError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except FileNotFoundError:
        logger.exception('Requisition template file is missing.')
        return JsonResponse({
            'ok': False,
            'error': 'The requisition Excel template file is missing. Upload it in Django Admin > Requisition templates and mark it active.',
        }, status=400)

    # Assign order details only after the Excel has been generated successfully.
    # Lock and validate the whole write set before assigning any individual
    # case; a stale case therefore cannot leave a half-assigned local batch.
    sender = _portal_sender_from_request(request)
    from django.db import transaction
    from core.models import JawabuFarmerMaster
    from core.services.workflow_transitions import validate_workflow_revision

    try:
        with transaction.atomic():
            locked_farmers = {
                str(farmer.id): farmer
                for farmer in JawabuFarmerMaster.objects.select_for_update()
                .filter(id__in=[farmer.id for farmer in farmers])
                .order_by('id')
            }
            for farmer_id, expected_revision in expected_revisions.items():
                validate_workflow_revision(locked_farmers[farmer_id], expected_revision)
            for farmer in farmers:
                locked = locked_farmers[str(farmer.id)]
                if locked.order_number != order_number or locked.requisition_date != requisition_date:
                    ok, assignment_error = assign_order(
                        locked,
                        order_number=order_number,
                        requisition_date=requisition_date,
                        sender=sender,
                        request_id=f'{batch_request_id}:{locked.id}' if batch_request_id else '',
                        expected_revision=expected_revisions[str(locked.id)],
                        actor_user=getattr(request, 'portal_user', None),
                    )
                    if not ok:
                        raise ValueError(assignment_error)
    except ValueError as exc:
        response = _portal_workflow_error(exc)
        return response or JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    # Reserve a monotonic version before contacting Drive.  The batch row is
    # the latest pointer, while each generated workbook remains identifiable
    # by its immutable versioned filename in Drive.
    with transaction.atomic():
        batch = (
            RequisitionBatch.objects.select_for_update()
            .filter(order_number=order_number)
            .first()
        )
        if batch is None:
            batch = RequisitionBatch(order_number=order_number)
        batch.version = (batch.version or 0) + 1
        filename = f"JBL_Requisition_Form_{order_number}_v{batch.version}.xlsx"
        batch.requisition_date = requisition_date
        batch.generated_by = sender
        batch.filename = filename
        batch.file_content = xlsx_bytes
        batch.generation_request_id = batch_request_id
        # These fields describe the *current* workbook version.  Leaving a
        # previous version's Drive pointer in place would let the Portal open
        # an outdated requisition while the new one is still being archived.
        # The older immutable workbook remains retained in Drive; it simply
        # is no longer presented as this batch's current output.
        batch.drive_file_id = ''
        batch.drive_url = ''
        batch.drive_upload_error = 'Drive synchronization pending.'
        batch.drive_sync_attempts = 0
        batch.drive_last_sync_at = None
        batch.drive_next_retry_at = None
        batch.farmer_ids = [str(farmer.id) for farmer in farmers]
        batch.farmer_count = len(farmers)
        batch.status = 'needs_review'
        summary = _invoice_summary_for_batch(farmers, batch.invoice_summary)
        batch.invoice_summary = summary
        batch.save()
    batch.status = summary.get('status') or 'generated'
    batch.save(update_fields=['status', 'updated_at'])

    if body.get('return_url'):
        return JsonResponse({
            'ok': True,
            'filename': filename,
            # The workbook is already committed in Django. Drive publication
            # is deliberately resumed by a short authenticated follow-up so
            # the free Render web worker never waits on Google inside this
            # financial workflow request.
            'drive_url': '',
            'download_url': _batch_download_url(request, order_number),
            'batch': _serialize_batch(batch, farmers, request),
            'drive_sync_pending': True,
        })

    response = HttpResponse(
        xlsx_bytes,
        content_type=batch.content_type,
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@csrf_exempt
@require_http_methods(["GET", "HEAD"])
def portal_requisition_download(request, token: str):
    """Short-lived mobile-friendly download for generated requisition Excel files."""
    try:
        payload = json.loads(TimestampSigner(salt='portal-requisition-download').unsign(token, max_age=900))
        order_number = str(payload['order_number'])
        actor_id = str(payload['user_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Download link expired. Reopen this order in Batches for a new download link.'}, status=404)
    from django.contrib.auth import get_user_model
    from core.services.telegram_identity import user_access

    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first() if actor_id else None
    from core.services.telegram_auth import authentication_bypass_allowed
    local_auth_bypass = bool(
        not getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True)
        and authentication_bypass_allowed()
        and not actor_id
    )
    if actor is None and not local_auth_bypass:
        return JsonResponse({'ok': False, 'error': 'This download link is no longer authorized.'}, status=403)
    from requisitions.services import resolve_order
    try:
        batch = resolve_order(payload.get('batch_id') or order_number)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)
    if batch.status == 'cancelled' or (payload.get('version') and (
        payload['version'] != batch.version or payload.get('checksum') != batch.content_checksum)):
        return JsonResponse({'ok': False, 'error': 'This workbook is no longer current. Reopen the order.'}, status=409)
    if actor is not None:
        request.portal_user = actor
        request.portal_access = user_access(actor, 'jawabu_portal')
        capability = str(payload.get('capability') or 'portal.batches.view')
        access_error = _portal_capability_error(request, capability) or _portal_farmers_scope_error(
            request, _farmers_for_batch(batch.order_number, batch.farmer_ids), capability=capability)
        if access_error:
            return access_error
    from core.models import RequisitionBatch
    if not batch or not batch.file_content:
        return JsonResponse({'ok': False, 'error': 'Generated requisition file was not found for this order.'}, status=404)
    return _portal_download_response(request, batch.file_content,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        filename=str(batch.filename or '').strip() or f'JBL_Requisition_Form_{order_number}.xlsx',
    )


@csrf_exempt
@require_http_methods(["GET"])
def portal_requisition_batches(request):
    access_error = _portal_read_access_error(request, capability='portal.batches.view')
    if access_error:
        return access_error
    """GET /api/portal/requisition-batches/ - generated batch output history."""
    paged_batches, pagination = _portal_requisition_batches_payload(request)
    return JsonResponse({
        'ok': True,
        'calculated_at': timezone.now().isoformat(),
        'batches': paged_batches,
        'pagination': pagination,
    })


@csrf_exempt
@require_http_methods(["GET"])
def portal_requisition_batches_fragment(request):
    access_error = _portal_read_access_error(request, capability='portal.batches.view')
    if access_error:
        return access_error
    """GET /api/portal/requisition-batches/fragment/ - htmx-rendered batch history."""
    paged_batches, pagination = _portal_requisition_batches_payload(request)
    return render(request, 'portal/partials/batch_list.html', {
        'batches': paged_batches,
        'pagination': pagination,
        'county': request.GET.get('county', '').strip(),
        'branch': request.GET.get('branch', '').strip(),
        'search': request.GET.get('search', '').strip(),
        'empty_title': 'No orders found',
        'status': request.GET.get('status', '').strip(),
        'empty_sub': 'No requisition batches match the current filters.',
        'calculated_at': timezone.now().isoformat(),
    })


@csrf_exempt
@require_http_methods(["GET"])
def portal_requisition_batch_detail(request, order_number: str):
    error = _portal_read_access_error(request, capability='portal.batches.view')
    if error:
        return error
    try:
        payload, error = _portal_order_payload(request, order_number)
        if error is not None:
            return error
        return JsonResponse({'ok': True, 'batch': payload})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)


@csrf_exempt
@require_http_methods(['POST'])
def portal_requisition_batch_cancel(request, order_number: str):
    from requisitions.services import resolve_order, cancel_order
    try:
        batch = resolve_order(order_number)
        error = _portal_capability_error(request, 'portal.requisition.finalize') or _portal_farmers_scope_error(
            request, _farmers_for_batch(batch.order_number, batch.farmer_ids), capability='portal.requisition.finalize')
        if error:
            return error
        allowed = _portal_import_group_ids(request)
        if allowed is not None and (not batch.group_configuration_id or str(batch.group_configuration.group_id) not in allowed):
            return JsonResponse({'ok': False, 'error': 'Order not found in your scope.'}, status=404)
        body = _portal_request_data(request)
        request_id = _portal_request_id(request, body)
        if not request_id:
            raise ValueError('Refresh before cancelling this order.')
        batch = cancel_order(batch.pk, expected_version=body.get('expected_version'), actor=request.portal_user, request_id=request_id)
        return JsonResponse({'ok': True, 'batch': _serialize_batch(batch, _farmers_for_batch(batch.order_number, batch.farmer_ids), request)})
    except (ValueError, TypeError) as exc:
        return JsonResponse({'ok': False, 'code': 'requisition_cancel_blocked', 'error': str(exc) or 'Refresh the order and retry.'}, status=409)


@csrf_exempt
@require_http_methods(["GET", "HEAD"])
def portal_requisition_batch_download(request, order_number: str):
    """Download a persisted generated requisition Excel file by order number."""
    from core.models import RequisitionBatch

    try:
        from requisitions.services import resolve_order
        batch = resolve_order(order_number)
    except (ValueError, RequisitionBatch.DoesNotExist):
        return JsonResponse({'ok': False, 'error': 'Generated requisition file was not found for this order.'}, status=404)
    if batch.status == 'cancelled':
        return JsonResponse({'ok': False, 'error': 'This order was cancelled. Its workbook is no longer current.'}, status=409)
    access_error = _portal_capability_error(request, 'portal.batches.view')
    if access_error:
        return access_error
    if not batch.file_content:
        return JsonResponse({'ok': False, 'error': 'This batch has no saved requisition file. Regenerate it from Ready for Orders.'}, status=404)
    from core.models import JawabuFarmerMaster
    farmers = JawabuFarmerMaster.objects.filter(
        id__in=batch.farmer_ids or [],
    )
    for farmer in farmers:
        access_error = _portal_read_access_error(request, farmer, capability='portal.batches.view')
        if access_error:
            return access_error
    from core.services.compliance_audit import record_sensitive_access
    record_sensitive_access(
        workflow='portal',
        action='portal.requisition.workbook.download',
        subject_type='requisition_batch',
        subject_id=str(batch.pk),
        actor=getattr(request, 'portal_user', None),
        actor_label=_portal_sender_from_request(request),
        # This is a read, not an idempotent workflow write. Strict write-key
        # enforcement must not prevent authorized downloads or their audit.
        request_id=getattr(request, 'portal_request_id', '') or uuid.uuid4().hex,
        metadata={'order_number': batch.order_number, 'version': getattr(batch, 'version', 0) or 0},
    )
    filename = batch.filename or f'JBL_Requisition_Form_{batch.order_number}.xlsx'
    response = HttpResponse(
        b'' if request.method == 'HEAD' else batch.file_content,
        content_type=batch.content_type,
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt
@require_http_methods(["POST"])
def portal_requisition_batch_retry_sync(request, order_number: str):
    """Publish the latest saved requisition workbook to Drive.

    Automatic Mini App follow-ups get one bounded attempt; a staff-initiated
    retry preserves the existing explicit-retry behaviour and message.
    """
    from core.models import RequisitionBatch
    from core.services.document_sync import retry_requisition_batch_upload

    from requisitions.services import resolve_order
    try:
        batch = resolve_order(order_number)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Requisition batch not found.'}, status=404)
    role_error = _portal_role_error(request, 'requisition.write')
    if role_error:
        return role_error
    scope_error = _portal_farmers_scope_error(request, _farmers_for_batch(batch.order_number, batch.farmer_ids), capability='portal.requisition.write')
    if scope_error:
        return scope_error
    # Cached form clients and the current JSON retry helper share this route.
    # Use the normalized payload once: reading POST before request.body would
    # otherwise raise RawPostDataException in Django.
    body = _portal_request_data(request)
    automatic = bool((body or {}).get('automatic'))
    if automatic and batch.drive_next_retry_at and batch.drive_next_retry_at > timezone.now():
        farmers = _farmers_for_batch(order_number, batch.farmer_ids or None)
        return JsonResponse({
            'ok': True,
            'sync_pending': True,
            'batch': _serialize_batch(batch, farmers, request),
        }, status=202)
    result = retry_requisition_batch_upload(
        batch,
        actor=_portal_sender_from_request(request),
        attempt_budget=1 if automatic else None,
        preserve_filename=automatic,
    )
    if not result.get('ok'):
        farmers = _farmers_for_batch(order_number, batch.farmer_ids or None)
        if automatic:
            # The current Portal UI only opens the Drive-backed workbook.
            # Persisted retry state—not a failing web request—drives the
            # next publication attempt; the legacy download route remains
            # available only for already-cached clients.
            return JsonResponse({
                'ok': True,
                'sync_pending': True,
                'batch': _serialize_batch(batch, farmers, request),
            }, status=202)
        return JsonResponse({
            'ok': False,
            'error': 'Requisition workbook synchronization failed. Retry again after checking the storage status.',
            'retry_at': result.get('retry_at').isoformat() if result.get('retry_at') else None,
        }, status=502)
    farmers = _farmers_for_batch(order_number, batch.farmer_ids or None)
    return JsonResponse({'ok': True, 'batch': _serialize_batch(batch, farmers, request), 'retried': True})


@csrf_exempt
@require_http_methods(["POST"])
def portal_upload_batch_invoices(request):
    """POST /api/portal/requisition-batches/upload-invoices/ — upload a combined PDF of invoices for a batch/order."""
    order_number = request.POST.get('order_number') or request.GET.get('order_number')
    role_error = _portal_role_error(request, 'invoice.write')
    if role_error:
        return role_error
    if order_number:
        scope_error = _portal_order_scope_error(request, order_number, capability='portal.invoice.write')
        if scope_error:
            return scope_error
    
    pdf_file = request.FILES.get('file')
    if not pdf_file:
        return JsonResponse({'ok': False, 'error': 'No file uploaded under key "file".'}, status=400)
    from core.services.invoice_processing_limits import validate_invoice_delivery
    try:
        validate_invoice_delivery([pdf_file])
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=413)
        
    if not str(pdf_file.name or '').lower().endswith('.pdf'):
        return JsonResponse({'ok': False, 'error': 'Only PDF files are supported.'}, status=400)

    max_mb = max(1, int(getattr(settings, 'INVOICE_UPLOAD_MAX_FILE_SIZE_MB', 8) or 8))
    max_bytes = max_mb * 1024 * 1024
    if getattr(pdf_file, 'size', 0) and pdf_file.size > max_bytes:
        return JsonResponse({
            'ok': False,
            'error': f'Invoice PDF is too large for this Mini App upload. Maximum size is {max_mb} MB.',
            'max_file_size_mb': max_mb,
        }, status=413)

    from core.services.invoice_parser import InvoiceUploadStorageError

    try:
        pdf_bytes = pdf_file.read()
        request_id = _portal_request_id(request, request.POST.dict())
        logger.info(
            'Invoice upload received: order=%s filename=%s size=%s bytes',
            order_number or 'invoice_pool',
            getattr(pdf_file, 'name', ''),
            getattr(pdf_file, 'size', ''),
        )
        from core.models import JawabuFarmerMaster, RequisitionBatch
        from core.services.invoice_parser import (
            auto_match_invoice_batch,
            ingest_invoice_upload_batch,
            propose_invoice_batch_matches,
        )
        upload_batch = ingest_invoice_upload_batch(
            pdf_bytes=pdf_bytes,
            filename=getattr(pdf_file, 'name', '') or 'hb_invoices.pdf',
            content_type=getattr(pdf_file, 'content_type', '') or 'application/pdf',
            uploaded_by=_portal_sender_from_request(request),
            order_number=order_number or '',
            client_request_id=request_id,
        )
        if not order_number:
            return JsonResponse({
                'ok': upload_batch.total_parsed > 0,
                'invoice_batch_id': str(upload_batch.id),
                'drive_url': upload_batch.drive_url,
                'status': upload_batch.status,
                'total_pages': upload_batch.total_pages,
                'total_parsed': upload_batch.total_parsed,
                'matched_count': upload_batch.matched_count,
                'unmatched_count': upload_batch.unmatched_count,
                'max_file_size_mb': max_mb,
            })

        upload_batch = propose_invoice_batch_matches(upload_batch)
        from core.services.invoice_parser import official_requisition_eligibility
        match_candidates = [farmer for farmer in JawabuFarmerMaster.objects.filter(
            order_number=order_number, status='active',
        ).order_by('customer_name') if official_requisition_eligibility(farmer)['eligible']]
        match_candidates = _portal_scoped_farmers(match_candidates, request, capability='portal.invoice.write')
        auto_result = auto_match_invoice_batch(
            upload_batch, farmers=match_candidates, actor=_portal_sender_from_request(request),
        )
        upload_batch = auto_result['batch']
        result = {
            'ok': upload_batch.total_parsed > 0,
            'requires_confirmation': bool(auto_result['manual_review']),
            'invoice_batch_id': str(upload_batch.id),
            'invoice_batch_status': upload_batch.status,
            'drive_url': upload_batch.drive_url,
            'total_parsed': upload_batch.total_parsed,
            'matched_count': upload_batch.matched_count,
            'candidate_count': len(match_candidates),
            'manual_review_count': len(auto_result['manual_review']),
            'auto_matched': auto_result['matched'],
            'manual_review': auto_result['manual_review'],
            'max_file_size_mb': max_mb,
            'results': [_serialize_parsed_invoice(item) for item in upload_batch.invoices.select_related('proposed_farmer')],
            'match_candidates': [{
                'id': str(farmer.id),
                'applicant_name': farmer.customer_name,
                'applicant_national_id': farmer.national_id,
                'applicant_phone': farmer.primary_phone,
                'lead_name': farmer.lead_name,
                'lead_national_id': farmer.lead_national_id,
                'lead_phone': farmer.lead_primary_phone,
                'order_number': farmer.order_number,
            } for farmer in match_candidates],
        }
        try:
            batch = RequisitionBatch.objects.get(order_number=order_number)
            farmers = _farmers_for_batch(order_number, batch.farmer_ids or None)
            summary = _invoice_summary_for_farmers(farmers)
            summary.update({'total_parsed': upload_batch.total_parsed, 'matched_count': upload_batch.matched_count,
                            'last_invoice_upload_status': upload_batch.status,
                            'last_invoice_upload_error': '', 'invoice_batch_id': str(upload_batch.id)})
            batch.status = 'needs_review'
            batch.invoice_summary = summary
            batch.last_invoice_result = result
            batch.save(update_fields=['status', 'invoice_summary', 'last_invoice_result', 'updated_at'])
        except RequisitionBatch.DoesNotExist:
            pass
        return JsonResponse(result)
    except InvoiceUploadStorageError as e:
        return JsonResponse({'ok': False, 'error': 'Invoice PDF could not be stored. Check synchronization status and retry.'}, status=502)
    except Exception as e:
        logger.exception("Error processing invoice PDF: %s", e)
        return JsonResponse({'ok': False, 'error': 'Invoice PDF could not be parsed. Check that it is a readable invoice PDF.'}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_pool_upload(request):
    """Upload one or more HB invoice PDFs into the general unmatched invoice pool."""
    role_error = _portal_role_error(request, 'invoice.write')
    if role_error:
        return role_error
    # Invoice deliveries become one governed payment source.  Resolve the
    # group before uploading so a successful file parse cannot be left outside
    # the actor's payment scope.
    receipt_group = _portal_payment_group(request)
    if receipt_group is None:
        return JsonResponse({'ok': False, 'error': 'No scoped Jawabu group is available for this invoice delivery.'}, status=403)
    getlist = getattr(request.FILES, 'getlist', None)
    pdf_files = getlist('file') if getlist else []
    if not pdf_files:
        pdf_file = request.FILES.get('file')
        pdf_files = [pdf_file] if pdf_file else []
    if not pdf_files:
        return JsonResponse({'ok': False, 'error': 'No file uploaded under key "file".'}, status=400)

    from core.services.invoice_processing_limits import validate_invoice_delivery
    try:
        validate_invoice_delivery(pdf_files)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'code': 'invoice_delivery_invalid', 'error': str(exc)}, status=400)

    max_mb = max(1, int(getattr(settings, 'INVOICE_UPLOAD_MAX_FILE_SIZE_MB', 8) or 8))
    max_bytes = max_mb * 1024 * 1024
    order_number = str(request.POST.get('order_number') or '').strip()
    if order_number:
        scope_error = _portal_order_scope_error(request, order_number, capability='portal.invoice.write')
        if scope_error:
            return scope_error
    request_id = _portal_request_id(request, request.POST.dict())
    validated_files = []
    failures = []
    for pdf_index, pdf_file in enumerate(pdf_files, start=1):
        if not str(pdf_file.name or '').lower().endswith('.pdf'):
            failures.append({'filename': pdf_file.name, 'error': 'Only PDF files are supported.'})
            continue
        if getattr(pdf_file, 'size', 0) and pdf_file.size > max_bytes:
            failures.append({'filename': pdf_file.name, 'error': f'File exceeds the {max_mb} MB upload limit.'})
            continue
        validated_files.append((pdf_index, pdf_file))

    from core.services.invoice_parser import (
        InvoiceDuplicateUploadError,
        InvoiceFilePolicyError,
        InvoiceUploadRequestConflictError,
        InvoiceUploadStorageError,
        auto_match_invoice_batch,
        ingest_invoice_upload_batch,
    )
    from core.models import JawabuFarmerMaster

    batches = []
    auto_matched = []
    manual_review = []
    duplicate_files = []
    request_conflicts = []
    uploaded_by = _portal_sender_from_request(request)
    delivery_deadline = time.monotonic() + 35
    for pdf_index, pdf_file in validated_files:
        filename = getattr(pdf_file, 'name', '') or 'hb_invoices.pdf'
        if time.monotonic() >= delivery_deadline:
            failures.append({'filename': filename, 'error': 'Not processed in this upload. Upload the remaining files as a smaller delivery.'})
            continue
        try:
            batch = ingest_invoice_upload_batch(
                pdf_bytes=pdf_file.read(),
                filename=filename,
                content_type=getattr(pdf_file, 'content_type', '') or 'application/pdf',
                uploaded_by=uploaded_by,
                order_number=order_number,
                client_request_id=(f'{request_id}:{pdf_index}' if request_id else ''),
                group_configuration=receipt_group,
            )
            candidates = JawabuFarmerMaster.objects.filter(status='active')
            if order_number:
                candidates = candidates.filter(order_number=order_number)
            candidates = _portal_scoped_farmers(
                candidates.order_by('customer_name'), request, capability='portal.invoice.write',
            )
            match_result = auto_match_invoice_batch(
                batch, farmers=candidates, actor=uploaded_by,
            )
            batch = match_result['batch']
            auto_matched.extend([
                {**item, 'filename': filename} for item in match_result['matched']
            ])
            manual_review.extend([
                {**item, 'filename': filename} for item in match_result['manual_review']
            ])
            if not batch.total_parsed:
                manual_review.append({
                    'filename': filename, 'invoice_no': '',
                    'customer_name': '',
                    'reason': 'No valid HomeBiogas invoice was parsed from this file.',
                })
            batches.append(batch)
        except InvoiceFilePolicyError as exc:
            failures.append({'filename': filename, 'code': 'invoice_file_invalid', 'error': str(exc)})
        except InvoiceDuplicateUploadError as exc:
            duplicate_files.append({
                'filename': filename,
                'existing_filename': exc.batch.original_filename,
                'invoice_batch_id': str(exc.batch.pk),
            })
        except InvoiceUploadRequestConflictError as exc:
            failures.append({'filename': filename, 'error': str(exc)})
            request_conflicts.append(filename)
        except InvoiceUploadStorageError as exc:
            logger.exception('Invoice PDF storage failed for filename=%s', filename)
            failures.append({'filename': filename, 'error': 'Invoice PDF could not be stored in Google Drive.'})
        except Exception as exc:
            logger.exception("Invoice pool upload failed for %s", filename)
            failures.append({'filename': filename, 'error': 'Invoice PDF could not be parsed.'})

    if not batches:
        if duplicate_files and not failures:
            return JsonResponse({
                'ok': True, 'status': 'duplicate', 'total_uploaded': 0,
                'total_failed': 0, 'total_duplicates': len(duplicate_files),
                'duplicate_files': duplicate_files, 'batches': [],
            })
        status = 409 if request_conflicts else 502 if any('Google Drive' in item['error'] for item in failures) else 400 if failures and all(item.get('code') == 'invoice_file_invalid' for item in failures) else 500
        return JsonResponse({
            'ok': False,
            'code': 'invoice_file_invalid' if status == 400 else 'invoice_upload_failed',
            'error': failures[0]['error'] if failures else 'Invoice upload failed.',
            'failures': failures,
            'max_file_size_mb': max_mb,
        }, status=status)

    total_pages = sum(batch.total_pages for batch in batches)
    total_parsed = sum(batch.total_parsed for batch in batches)
    unmatched_count = sum(batch.unmatched_count for batch in batches)
    first_batch = batches[0]

    from payments.receipt_batches import create_receipt_batch
    from core.models import ParsedInvoice
    receipt, receipt_replayed = create_receipt_batch(
        group_configuration=receipt_group, uploads=batches,
        actor=getattr(request, 'portal_user', None), request_id=request_id,
    )

    return JsonResponse({
        'ok': bool(batches),
        'invoice_batch_id': str(first_batch.id),
        'invoice_batch_ids': [str(batch.id) for batch in batches],
        'receipt_batch': _serialize_portal_receipt(request, receipt, include_items=True),
        'receipt_replayed': receipt_replayed,
        'correction_suggestions': _invoice_correction_suggestions(request,
            ParsedInvoice.objects.select_related('batch').filter(batch__in=batches)),
        'drive_url': first_batch.drive_url,
        'status': 'partial' if failures or duplicate_files else 'parsed',
        'order_number': order_number,
        'total_uploaded': len(batches),
        'total_failed': len(failures),
        'total_duplicates': len(duplicate_files),
        'duplicate_files': duplicate_files,
        'total_pages': total_pages,
        'total_parsed': total_parsed,
        'auto_matched_count': len(auto_matched),
        'manual_review_count': len(manual_review),
        'auto_matched': auto_matched,
        'manual_review': manual_review,
        'unmatched_count': unmatched_count,
        'batches': [_serialize_invoice_batch(batch) for batch in batches],
        'failures': failures,
        'max_file_size_mb': max_mb,
    }, status=207 if failures else 200)


def _portal_receipt_scope_error(request, receipt, *, context=None):
    from payments.receipt_batches import allocation_context
    items_by_receipt, dispositions, _ = context or allocation_context([receipt])
    items = items_by_receipt[receipt.pk]
    farmers = [dispositions[item.pk][1] for item in items]
    error = _portal_farmers_scope_error(request, [farmer for farmer in farmers if farmer], capability='portal.payment.prepare')
    if error or getattr(request, 'portal_access', None) is None:
        return error
    if any(not farmer for farmer in farmers):
        from core.services.portal_permissions import portal_capability_scope
        assignments = portal_capability_scope(request.portal_user, 'portal.payment.prepare', access=request.portal_access)['assignments']
        if not any(not grant['branch'] and not grant['product']
                   and grant['group_configuration_id'] in (None, receipt.group_configuration_id) for grant in assignments):
            return JsonResponse({'ok': False, 'error': 'Unmatched invoices need an Operations user with access across this group.'}, status=403)
    return None


def _serialize_portal_receipt(request, receipt, *, include_items=False, context=None):
    from payments.receipt_batches import serialize_receipt_batch
    cache = getattr(request, '_receipt_batch_visibility', {})
    request._receipt_batch_visibility = cache
    def visible(batch):
        if batch.pk not in cache:
            cache[batch.pk] = not (_portal_capability_error(request, 'portal.payment.prepare') or
                _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare'))
        return cache[batch.pk]
    return serialize_receipt_batch(receipt, include_items=include_items, context=context, can_view_batch=visible)


@csrf_exempt
@require_http_methods(['GET'])
def portal_invoice_receipt_batches(request):
    """List invoice deliveries—the only normal starting point for payments."""
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from payments.models import PaymentReceiptBatch
    from payments.receipt_batches import allocation_context

    queryset = PaymentReceiptBatch.objects.select_related('group_configuration', 'payment_batch')
    allowed = _portal_import_group_ids(request)
    if allowed is not None:
        queryset = queryset.filter(group_configuration__group_id__in=allowed)
    archived = request.GET.get('archived') == '1'
    queryset = queryset.filter(archived_at__isnull=not archived)
    if not archived:
        queryset = queryset.filter(items__isnull=False).distinct()
    # A delivery can span branches. Do not leak held applicant identities or
    # counts through a group-only grant when any item is outside its action scope.
    result = []
    offset = 0
    while len(result) < 100:
        page = list(queryset.order_by('-created_at', 'pk')[offset:offset + 100])
        if not page:
            break
        context = allocation_context(page)
        for receipt in page:
            if _portal_receipt_scope_error(request, receipt, context=context):
                continue
            data = _serialize_portal_receipt(request, receipt, context=context)
            if archived or data['remaining_count']:
                result.append(data)
            if len(result) == 100:
                break
        offset += 100
    return JsonResponse({'ok': True, 'batches': result})


@csrf_exempt
@require_http_methods(['GET'])
def portal_invoice_receipt_batch_detail(request, receipt_id):
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    from payments.models import PaymentReceiptBatch
    receipt = PaymentReceiptBatch.objects.select_related('group_configuration').filter(pk=receipt_id).first()
    if receipt is None:
        return JsonResponse({'ok': False, 'error': 'Invoice delivery not found.'}, status=404)
    allowed = _portal_import_group_ids(request)
    if allowed is not None and str(receipt.group_configuration.group_id) not in allowed:
        return JsonResponse({'ok': False, 'error': 'This invoice delivery is unavailable in your scope.'}, status=404)
    error = _portal_receipt_scope_error(request, receipt)
    if error:
        return error
    return JsonResponse({'ok': True, 'receipt_batch': _serialize_portal_receipt(request, receipt, include_items=True)})


@csrf_exempt
@require_http_methods(['POST'])
def portal_invoice_receipt_archive(request, receipt_id):
    error = _portal_read_access_error(request, capability='portal.payment.prepare')
    if error:
        return error
    from payments.models import PaymentReceiptBatch
    receipt = PaymentReceiptBatch.objects.select_related('group_configuration').filter(pk=receipt_id).first()
    allowed = _portal_import_group_ids(request)
    if receipt is None or (allowed is not None and str(receipt.group_configuration.group_id) not in allowed):
        return JsonResponse({'ok': False, 'error': 'This invoice delivery is unavailable in your scope.'}, status=404)
    error = _portal_receipt_scope_error(request, receipt)
    if error:
        return error
    from payments.receipt_batches import PaymentReceiptError, set_archived
    body = _portal_request_data(request)
    if not isinstance(body.get('archived'), bool):
        return JsonResponse({'ok': False, 'error': 'Choose archive or restore.'}, status=400)
    try:
        receipt = set_archived(receipt_id, archived=body['archived'], expected_revision=body.get('revision'),
                               actor=request.portal_user, request_id=_portal_request_id(request, body))
        return JsonResponse({'ok': True, 'receipt_batch': _serialize_portal_receipt(request, receipt)})
    except (ValueError, TypeError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc) or 'Refresh the delivery.'}, status=409)


@csrf_exempt
@require_http_methods(['POST'])
def portal_invoice_receipt_batch_payment(request, receipt_id):
    """Create the payable membership from all matched items in one delivery."""
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    # A receipt is group-scoped before it becomes a payment batch.  Do this
    # lookup here (rather than relying on the later payment-case scope check)
    # so a user cannot create a batch from another group's uploaded invoices.
    from payments.models import PaymentReceiptBatch
    receipt = PaymentReceiptBatch.objects.select_related('group_configuration').filter(pk=receipt_id).first()
    allowed = _portal_import_group_ids(request)
    if receipt is None or (allowed is not None and str(receipt.group_configuration.group_id) not in allowed):
        return JsonResponse({'ok': False, 'error': 'This invoice delivery is unavailable in your scope.'}, status=404)
    body = _portal_request_data(request)
    from payments.receipt_batches import PaymentReceiptError, create_payment_batch_from_receipt
    error = _portal_receipt_scope_error(request, receipt)
    if error:
        return error
    try:
        batch, replayed = create_payment_batch_from_receipt(
            receipt_id=receipt_id, payment_modes=body.get('payment_modes') or {},
            expected_revision=body.get('revision'), actor=getattr(request, 'portal_user', None),
            request_id=_portal_request_id(request, body),
            can_use_batch=lambda candidate: not _portal_payment_batch_scope_error(
                request, candidate, capability='portal.payment.prepare'),
        )
    except (PaymentReceiptError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc),
            'receipt_batch': _serialize_portal_receipt(request, receipt, include_items=True)}, status=409)
    return JsonResponse({
        'ok': True, 'replayed': replayed,
        'batch': _serialize_portal_payment_batch(request, batch),
    }, status=200 if replayed else 201)


@csrf_exempt
@require_http_methods(['POST'])
def portal_invoice_receipt_item_replacement(request, item_id):
    """Attach a later corrected invoice to its original held delivery item."""
    access_error = _portal_capability_error(request, 'portal.invoice_identity.manage')
    if access_error:
        return access_error
    from payments.models import PaymentReceiptItem
    item_in_scope = PaymentReceiptItem.objects.select_related('receipt_batch__group_configuration').filter(pk=item_id).first()
    allowed = _portal_import_group_ids(request)
    if item_in_scope is None or (
        allowed is not None and str(item_in_scope.receipt_batch.group_configuration.group_id) not in allowed
    ):
        return JsonResponse({'ok': False, 'error': 'This invoice delivery item is unavailable in your scope.'}, status=404)
    body = _portal_request_data(request)
    from payments.receipt_batches import PaymentReceiptError, attach_replacement
    try:
        item = attach_replacement(
            item_id=item_id, invoice_id=body.get('invoice_id'), expected_revision=body.get('revision'),
            actor=getattr(request, 'portal_user', None),
        )
        return JsonResponse({'ok': True, 'receipt_batch': _serialize_portal_receipt(request, item.receipt_batch, include_items=True)})
    except (PaymentReceiptError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409 if 'changed while' in str(exc) else 400)


def _serialize_invoice_batch(batch) -> dict:
    sync_error = str(getattr(batch, 'sync_error', '') or getattr(batch, 'error', '') or '').strip()
    sync_status = str(getattr(batch, 'sync_status', '') or '').strip().lower()
    if sync_status in {'success', 'succeeded'} or str(batch.drive_url or '').strip():
        sync_state = 'succeeded'
    elif sync_status in {'pending', 'processing', 'queued'}:
        sync_state = 'pending'
    elif sync_error or sync_status in {'failed', 'error'}:
        sync_state = 'retryable_failure'
    else:
        sync_state = 'not_requested'
    return {
        'id': str(batch.id),
        'original_filename': batch.original_filename,
        'content_type': batch.content_type,
        'size': batch.size,
        'uploaded_by': batch.uploaded_by,
        'drive_file_id': batch.drive_file_id,
        'drive_url': batch.drive_url,
        'sync_status': sync_state,
        'sync_error': sync_error,
        'sync_attempts': getattr(batch, 'sync_attempts', 0) or 0,
        'next_retry_at': batch.next_retry_at.isoformat() if getattr(batch, 'next_retry_at', None) else None,
        'status': batch.status,
        'total_pages': batch.total_pages,
        'total_parsed': batch.total_parsed,
        'matched_count': batch.matched_count,
        'unmatched_count': batch.unmatched_count,
        'error': batch.error,
        'created_at': batch.created_at.isoformat() if batch.created_at else None,
        'updated_at': batch.updated_at.isoformat() if batch.updated_at else None,
    }


def _invoice_payment_readiness(invoice, readiness):
    """An order sibling's payment blocker never belongs to this invoice card."""
    if invoice.status != 'matched' or not invoice.matched_farmer_id or not readiness:
        return {}
    if readiness.get('error'):
        return {'error': readiness['error'], 'ready_count': 0, 'blocked_count': 1}
    for bucket in ('ready', 'blocked'):
        for item in readiness.get(bucket, []):
            if str(item.get('farmer_id')) == str(invoice.matched_farmer_id):
                return {'ready_count': int(bucket == 'ready'), 'blocked_count': int(bucket == 'blocked'),
                        'farmer_count': 1, 'missing': list(item.get('missing') or [])}
    return {}


def _serialize_parsed_invoice(
    invoice,
    payment_readiness_by_order: dict | None = None,
    *,
    include_duplicate_summary: bool = False,
    duplicate_request=None,
) -> dict:
    farmer = invoice.matched_farmer
    order_number = invoice.matched_order_number or (farmer.order_number if farmer else '')
    comparison_order_number = order_number or invoice.proposed_order_number or (invoice.batch.order_number if invoice.batch_id else '')
    raw_payload = invoice.raw_payload if isinstance(invoice.raw_payload, dict) else {}
    from core.services.invoice_parser import order_reference_mismatch
    printed_order_reference = str(raw_payload.get('order_reference') or '').strip()
    order_reference_alert = order_reference_mismatch(printed_order_reference, comparison_order_number)
    readiness = _invoice_payment_readiness(invoice, (payment_readiness_by_order or {}).get(order_number))
    data = {
        'id': str(invoice.id),
        'batch_id': str(invoice.batch_id),
        'batch_filename': invoice.batch.original_filename if invoice.batch_id else '',
        'page': invoice.page,
        'invoice_no': invoice.invoice_no,
        'serial_number': str((invoice.raw_payload or {}).get('serial_number') or ''),
        'invoice_date': invoice.invoice_date.isoformat() if invoice.invoice_date else invoice.invoice_date_raw,
        'customer_name': invoice.customer_name,
        'customer_id': invoice.customer_id,
        'customer_phone': invoice.customer_phone,
        'invoice_amount': str(invoice.invoice_amount) if invoice.invoice_amount is not None else '',
        'total_after_discount': str(invoice.total_after_discount) if invoice.total_after_discount is not None else '',
        'discount': str(invoice.discount) if invoice.discount is not None else '',
        'payment': str(invoice.payment) if invoice.payment is not None else '',
        # Invoice PDFs call this field Payment; staff use it as the HBG
        # deposit. Expose the explicit meaning without removing the legacy key.
        'hbg_deposit': str(
            farmer.deposit_paid_hbg
            if farmer and farmer.deposit_paid_hbg is not None
            else (invoice.payment if invoice.payment is not None else (farmer.actual_receipts if farmer else None))
        ) if (
            farmer and farmer.deposit_paid_hbg is not None
        ) or invoice.payment is not None or (
            farmer and farmer.actual_receipts not in (None, '')
        ) else '',
        'balance_due': str(invoice.balance_due) if invoice.balance_due is not None else '',
        'balance_due_check': invoice.balance_due_check,
        'calculated_balance_due': str(invoice.calculated_balance_due) if invoice.calculated_balance_due is not None else '',
        'balance_due_difference': str(invoice.balance_due_difference) if invoice.balance_due_difference is not None else '',
        'balance_due_check_basis': invoice.balance_due_check_basis,
        'status': invoice.status,
        'matched_farmer_id': str(farmer.id) if farmer else '',
        'matched_farmer_name': farmer.customer_name if farmer else '',
        'matched_order_number': order_number,
        'printed_order_reference': printed_order_reference,
        'order_reference_alert': order_reference_alert,
        'proposed_farmer_id': str(invoice.proposed_farmer_id or ''),
        'proposed_farmer_name': invoice.proposed_farmer.customer_name if invoice.proposed_farmer_id else '',
        'proposed_order_number': invoice.proposed_order_number,
        'proposed_farmer': {
            'id': str(invoice.proposed_farmer_id),
            'applicant_name': invoice.proposed_farmer.customer_name,
            'applicant_national_id': invoice.proposed_farmer.national_id,
            'applicant_phone': invoice.proposed_farmer.primary_phone,
            'lead_name': invoice.proposed_farmer.lead_name,
            'lead_national_id': invoice.proposed_farmer.lead_national_id,
            'lead_phone': invoice.proposed_farmer.lead_primary_phone,
        } if invoice.proposed_farmer_id else None,
        'payment_readiness': readiness or {},
        'review_notes': invoice.review_notes,
        'revision': invoice.revision,
        'application_revision': farmer.workflow_revision if farmer else None,
        'created_at': invoice.created_at.isoformat() if invoice.created_at else None,
        'updated_at': invoice.updated_at.isoformat() if invoice.updated_at else None,
    }
    if farmer:
        from core.services.invoice_identity import identity_gate
        data['identity'] = identity_gate(invoice, farmer)
    else:
        data['identity'] = None
    if include_duplicate_summary:
        data['duplicate_count'] = _invoice_duplicate_count(invoice, duplicate_request)
    return data


@csrf_exempt
@require_http_methods(["PATCH", "POST"])
def portal_invoice_draft_edit(request, invoice_id: str):
    from core.models import ParsedInvoice
    from core.services.invoice_parser import InvoiceMatchEligibilityError, edit_draft_invoice

    try:
        payload = json.loads(request.body or b'{}')
        invoice = ParsedInvoice.objects.select_related('batch').get(pk=invoice_id)
        role_error = _portal_role_error(request, 'invoice.write', invoice.matched_farmer)
        if role_error:
            return role_error
        invoice = edit_draft_invoice(invoice, payload, actor=_portal_sender_from_request(request))
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice record not found.'}, status=404)
    except InvoiceMatchEligibilityError as exc:
        return _invoice_domain_error_response(request, exc)
    except (ValueError, json.JSONDecodeError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'invoice': _serialize_parsed_invoice(invoice)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_batch_confirm(request, batch_id: str):
    from core.models import InvoiceUploadBatch
    from core.services.invoice_parser import InvoiceMatchEligibilityError, confirm_invoice_batch

    try:
        batch = InvoiceUploadBatch.objects.get(pk=batch_id)
        role_error = _portal_role_error(request, 'invoice.write')
        if role_error:
            return role_error
        if batch.order_number:
            scope_error = _portal_order_scope_error(request, batch.order_number, capability='portal.invoice.write')
            if scope_error:
                return scope_error
        batch = confirm_invoice_batch(batch, actor=_portal_sender_from_request(request))
    except InvoiceUploadBatch.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice batch not found.'}, status=404)
    except InvoiceMatchEligibilityError as exc:
        return _invoice_domain_error_response(request, exc)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    affected_farmers = [
        invoice.matched_farmer
        for invoice in batch.invoices.select_related('matched_farmer').all()
        if invoice.matched_farmer_id
    ]
    return JsonResponse({
        'ok': True,
        'batch': _serialize_invoice_batch(batch),
        'publications': _portal_publications_payload(affected_farmers),
        'sync_pending': batch.sync_status == 'pending',
    }, status=202 if batch.sync_status == 'pending' else 200)


def _serialize_invoice_event(event) -> dict:
    from core.services.activity_changes import invoice_activity_changes
    return {
        'id': str(event.id),
        'action': event.action,
        'actor': event.actor,
        'note': event.note,
        'metadata': event.metadata or {},
        'changes': invoice_activity_changes(event.metadata),
        'created_at': event.created_at.isoformat() if event.created_at else None,
    }


def _invoice_correction_suggestions(request, invoices):
    from core.services.invoice_identity import pending_corrections_for_invoice, replacement_assessment
    rows = []
    for invoice in invoices:
        for item in pending_corrections_for_invoice(invoice):
            if _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer):
                continue
            rows.append({'item_id': str(item.pk), 'revision': item.revision,
                'invoice_id': str(invoice.pk), 'invoice_revision': invoice.revision,
                'applicant_name': item.farmer.imab_customer_name or item.farmer.customer_name,
                'invoice_no': invoice.invoice_no, **replacement_assessment(item, invoice)})
    return rows


def _invoice_duplicate_query(invoice):
    from django.db.models import Q

    query = Q()
    if invoice.invoice_no:
        query |= Q(invoice_no__iexact=invoice.invoice_no)
    if invoice.customer_id:
        query |= Q(customer_id__iexact=invoice.customer_id)
    phone_digits = re.sub(r'\D', '', invoice.customer_phone or '')
    if phone_digits:
        query |= Q(customer_phone__icontains=phone_digits[-9:])
    return query, phone_digits


def _invoice_duplicate_reasons(invoice, candidate, phone_digits: str) -> list[str]:
    from core.services.identifiers import normalize_national_id
    reasons = []
    if normalize_national_id(invoice.customer_id) and normalize_national_id(candidate.customer_id) == normalize_national_id(invoice.customer_id):
        reasons.append('Same ID')
    if invoice.invoice_no and str(candidate.invoice_no or '').strip().lower() == invoice.invoice_no.strip().lower():
        reasons.append('Same invoice no')
    candidate_phone = re.sub(r'\D', '', candidate.customer_phone or '')[-9:]
    if phone_digits and candidate_phone and candidate_phone == phone_digits[-9:]:
        reasons.append('Same phone')
    return reasons


def _scoped_invoice_duplicates(queryset, request):
    """Keep duplicate signals within complete invoice-view grants."""
    if request is None:
        return queryset
    from core.services.workflow_access import scope_workflow_queryset

    return scope_workflow_queryset(
        queryset, getattr(request, 'portal_user', None), 'jawabu_portal',
        'portal.invoice.view', access=getattr(request, 'portal_access', None),
        branch_field='matched_farmer__branch',
        product_field='matched_farmer__product__code',
        group_field='batch__group_configuration__group_id',
    )


def _invoice_duplicate_count(invoice, request=None) -> int:
    from core.models import ParsedInvoice
    from core.services.invoice_duplicates import exact_peers
    peers = _scoped_invoice_duplicates(ParsedInvoice.objects.filter(
        batch__group_configuration_id=invoice.batch.group_configuration_id,
    ).exclude(status='ignored'), request)
    return len(exact_peers(invoice, peers))


def _invoice_duplicate_candidates(invoice, request=None) -> list[dict]:
    from core.models import ParsedInvoice
    from core.services.invoice_duplicates import exact_peers, fingerprint

    query, phone_digits = _invoice_duplicate_query(invoice)
    if not query.children:
        return []

    scope = _scoped_invoice_duplicates(
        ParsedInvoice.objects.select_related('batch', 'matched_farmer').filter(
            batch__group_configuration_id=invoice.batch.group_configuration_id,
        )
        .exclude(pk=invoice.pk).exclude(status__in=['ignored', 'deleted', 'superseded']), request,
    )
    exact = exact_peers(invoice, scope.order_by('-created_at'))
    candidates = [*exact[:8], *scope.filter(query).exclude(pk__in=[peer.pk for peer in exact]).order_by('-created_at')[:8]][:8]
    rows = []
    for candidate in candidates:
        if request is not None and _portal_read_access_error(
            request, candidate.matched_farmer, capability='portal.invoice.view',
        ) is not None:
            continue
        reasons = _invoice_duplicate_reasons(invoice, candidate, phone_digits)
        serialized = _serialize_parsed_invoice(candidate)
        serialized['duplicate_reasons'] = reasons
        key = fingerprint(invoice)
        serialized['exact_duplicate'] = key is not None and key == fingerprint(candidate)
        rows.append(serialized)
    return rows


def _invoice_duplicate_ids(queryset, request=None) -> set:
    """Find duplicate invoice rows in one scoped queryset using bounded DB reads."""
    from django.db.models import Q
    from core.models import ParsedInvoice

    from core.services.invoice_duplicates import COMPARISON_FIELDS, duplicate_ids
    rows = list(queryset.exclude(status__in=['deleted', 'superseded']).values(*COMPARISON_FIELDS))
    if not rows:
        return set()
    groups = {row['batch__group_configuration_id'] for row in rows}
    group_scope = Q()
    for group_id in groups:
        group_scope |= Q(batch__group_configuration_id=group_id) if group_id else Q(batch__group_configuration__isnull=True)
    peers = _scoped_invoice_duplicates(
        ParsedInvoice.objects.filter(group_scope)
        .exclude(status__in=['deleted', 'superseded'])
        .values(*COMPARISON_FIELDS),
        request,
    )
    return duplicate_ids(rows, peers.iterator(chunk_size=1000))


@require_http_methods(["GET"])
def portal_invoice_pool(request):
    """Return invoice upload batches and parsed invoice records for the invoice workspace."""
    from django.db.models import Count, Q
    from core.models import InvoiceUploadBatch, ParsedInvoice

    access_error = _portal_read_access_error(request, capability='portal.invoice.view')
    if access_error:
        return access_error

    status = str(request.GET.get('status') or '').strip()
    search = str(request.GET.get('search') or '').strip()
    batch_id = str(request.GET.get('batch_id') or '').strip()
    review = str(request.GET.get('review') or '').strip()
    workspace = str(request.GET.get('workspace') or '').strip().lower()

    invoices = ParsedInvoice.objects.select_related('batch', 'matched_farmer').exclude(status='deleted')
    staff_branches = [
        str(value).strip() for value in getattr(request, 'portal_access', {}).get('branches', [])
        if str(value).strip()
    ]
    if staff_branches:
        branch_scope = Q()
        for staff_branch in staff_branches:
            branch_scope |= Q(matched_farmer__branch__iexact=staff_branch)
        # An unmatched invoice has no trusted branch, so it is intentionally
        # hidden from branch-limited accounts until an unrestricted reviewer
        # links it to a case.
        invoices = invoices.filter(branch_scope)
    scoped_invoices = invoices
    # Matched and Needs review are distinct workspaces. A name-change follow-up
    # remains in its own queue after an exact signed agreement clears identity.
    identity_review_ids = []
    if scoped_invoices.exists():
        from core.services.invoice_identity import identity_gate
        possible_holds = invoices.filter(status='matched').filter(
            Q(identity_reviews__status__in=['pending', 'flagged_for_review'])
            | Q(name_change_requests__status__in=['draft', 'awaiting_replacement'])
        ).distinct()
        for invoice in possible_holds.iterator(chunk_size=100):
            if invoice.matched_farmer and identity_gate(invoice, invoice.matched_farmer)['blocker']:
                identity_review_ids.append(invoice.pk)
    if workspace == 'inbox':
        # The staff inbox is deliberately limited to records that need a
        # reconciliation decision.  Batch-level parse failures remain visible
        # through the returned upload history and summary rather than being
        # fabricated as invoice records.
        invoices = invoices.filter(
            Q(status__in=['draft', 'unmatched', 'ambiguous'])
            | Q(pk__in=identity_review_ids)
        ).exclude(status__in=['ignored', 'deleted']).distinct()
    elif workspace in {'matched', 'ignored'}:
        invoices = invoices.filter(status=workspace)
        if workspace == 'matched':
            invoices = invoices.exclude(pk__in=identity_review_ids)
    elif status:
        invoices = invoices.filter(status=status)
    if batch_id:
        invoices = invoices.filter(batch_id=batch_id)
    if search:
        invoices = invoices.filter(
            Q(invoice_no__icontains=search)
            | case_search(search, name_fields=('customer_name',))
            | Q(customer_id__icontains=search)
            | Q(customer_phone__icontains=search)
            | Q(matched_order_number__icontains=search)
            | Q(batch__original_filename__icontains=search)
        )
    invoices = invoices.order_by('-created_at')

    review_filtered = None
    duplicate_ids = set()
    if review == 'duplicates':
        duplicate_ids = _invoice_duplicate_ids(invoices, request)
        review_filtered = list(invoices.filter(pk__in=duplicate_ids).order_by('-created_at'))
    elif review in {'payment_blocked', 'payment_ready'}:
        from core.services.payment_documents import payment_readiness
        matched_invoices = [
            invoice for invoice in invoices[:300]
            if invoice.status == 'matched' and (
                invoice.matched_order_number or (invoice.matched_farmer and invoice.matched_farmer.order_number)
            )
        ]
        readiness_cache = {}
        selected = []
        for invoice in matched_invoices:
            order_number = invoice.matched_order_number or invoice.matched_farmer.order_number
            if order_number not in readiness_cache:
                try:
                    readiness_cache[order_number] = payment_readiness(order_number)
                except Exception as exc:
                    logger.exception('Payment readiness calculation failed for order=%s', order_number)
                    readiness_cache[order_number] = {'error': 'Payment readiness is temporarily unavailable.', 'blocked_count': 1, 'ready_count': 0}
            readiness = _invoice_payment_readiness(invoice, readiness_cache[order_number])
            blocked_count = int(readiness.get('blocked_count') or 0)
            if review == 'payment_blocked' and blocked_count > 0:
                selected.append(invoice)
            elif review == 'payment_ready' and blocked_count == 0 and int(readiness.get('ready_count') or 0) > 0:
                selected.append(invoice)
        review_filtered = selected

    if review_filtered is not None:
        paged_invoices, invoice_pagination = _paginate_list(review_filtered, request, page_size=25)
    else:
        paged_invoices, invoice_pagination = _paginate_qs(invoices, request, page_size=25)
    readiness_by_order = {}
    order_numbers = sorted({
        invoice.matched_order_number or (invoice.matched_farmer.order_number if invoice.matched_farmer else '')
        for invoice in paged_invoices
        if invoice.status == 'matched' and (invoice.matched_order_number or (invoice.matched_farmer and invoice.matched_farmer.order_number))
    })


    if order_numbers:
        from core.services.payment_documents import payment_readiness
        for order_number in order_numbers:
            try:
                readiness = payment_readiness(order_number)
            except Exception as exc:
                logger.exception('Payment readiness calculation failed for order=%s', order_number)
                readiness_by_order[order_number] = {'ok': False, 'error': 'Payment readiness is temporarily unavailable.'}
            else:
                readiness_by_order[order_number] = readiness

    batches = InvoiceUploadBatch.objects.filter(
        invoices__in=scoped_invoices,
    ).annotate(invoice_count=Count('invoices')).distinct().order_by('-created_at')[:20]
    summary = {
        'batch_count': scoped_invoices.values('batch_id').distinct().count(),
        'invoice_count': scoped_invoices.count(),
        'draft_count': scoped_invoices.filter(status='draft').count(),
        'unmatched_count': scoped_invoices.filter(status='unmatched').count(),
        'matched_count': scoped_invoices.filter(status='matched').exclude(pk__in=identity_review_ids).count(),
        'ambiguous_count': scoped_invoices.filter(status='ambiguous').count(),
        'ignored_count': scoped_invoices.filter(status='ignored').count(),
        'identity_action_count': len(identity_review_ids),
        'needs_action_count': scoped_invoices.filter(
            Q(status__in=['draft', 'unmatched', 'ambiguous'])
            | Q(pk__in=identity_review_ids)
        ).distinct().count(),
        # Parse-failed batches have no ParsedInvoice row. Do not expose their
        # filenames or count to a branch-limited user because no trusted
        # branch can be derived from the failed source document yet.
        'parse_failed_batch_count': 0 if staff_branches else InvoiceUploadBatch.objects.filter(
            status='parse_failed',
        ).count(),
    }

    selectable_duplicate_ids = []
    if review == 'duplicates' and request.GET.get('include_duplicate_ids') == '1':
        from core.services.invoice_parser import duplicate_deletion_error
        selectable_duplicate_ids = [str(invoice.pk) for invoice in invoices.filter(pk__in=duplicate_ids).select_related('batch') if not duplicate_deletion_error(invoice, preserve_oldest=True)]
    return JsonResponse({
        'ok': True,
        'summary': summary,
        'batches': [_serialize_invoice_batch(batch) for batch in batches],
        'invoices': [
            _serialize_parsed_invoice(invoice, readiness_by_order, include_duplicate_summary=True, duplicate_request=request)
            for invoice in paged_invoices
        ],
        'pagination': invoice_pagination,
        'duplicate_ids': selectable_duplicate_ids,
        'filters': {
            'status': status,
            'search': search,
            'batch_id': batch_id,
            'review': review,
            'workspace': workspace,
        },
    })


@require_http_methods(['GET'])
def portal_requisition_options(request):
    error = _portal_capability_error(request, 'portal.requisition.finalize')
    if error:
        return error
    from core.services.requisition_partners import normalize_partner_value, order_number_for_partner, PARTNER_CHOICES
    from requisitions.services import proposed_number
    try:
        partner = normalize_partner_value(request.GET.get('partner') or 'HB')
        if partner not in dict(PARTNER_CHOICES):
            raise ValueError('Choose HB or Eco-conserve.')
        group_id = None
        ids = request.GET.getlist('farmer_ids')
        if ids:
            from core.models import JawabuFarmerMaster
            from core.services.requisition_partners import require_single_fulfillment_partner
            ids = list(dict.fromkeys(str(uuid.UUID(value)) for value in ids))
            farmers = list(JawabuFarmerMaster.objects.filter(pk__in=ids))
            if len(farmers) != len(ids):
                raise ValueError('A selected case is unavailable. Refresh and select again.')
            if error := _portal_farmers_scope_error(request, farmers, capability='portal.requisition.finalize'):
                return error
            groups = {farmer.group_configuration_id for farmer in farmers}
            if len(groups) != 1:
                raise ValueError('Select cases from one group for this order.')
            group_id = next(iter(groups))
            partner = require_single_fulfillment_partner(farmers)
        sequence, error = _active_requisition_sequence(request, partner, group_id)
        if error:
            return error
        return JsonResponse({'ok': True, 'order_number': order_number_for_partner(partner, proposed_number(sequence)),
                             'fulfillment_partner': partner, 'group_id': sequence.group_configuration.group_id,
                             'sequence_revision': sequence.revision})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
def portal_create_and_complete_jbl_lead(request):
    """Create office intake; complete the visit only after the HB deposit gate."""
    from datetime import date as _date
    from core.models import JawabuFarmerMaster
    from core.services.jawabu_pipeline import JBL_FORWARD_STATUSES, JawabuWorkflowState, complete_jbl_visit, farmer_to_card, validate_jbl_visit_upload_batch
    from core.services.identifiers import normalize_kenyan_phone, validate_kenyan_national_id
    from core.services.location_catalog import LocationCatalogError, validate_location_selection

    if (role_error := _portal_capability_error(request, 'portal.jbl_lead.create')):
        return role_error
    body, request_id = request.POST.dict(), _portal_request_id(request, request.POST.dict())
    if not request_id:
        return JsonResponse({'ok': False, 'error': 'Refresh the app and retry. A secure submission key is required.', 'code': 'request_key_required'}, status=428)
    from core.services.identifiers import normalize_person_name_case
    name = normalize_person_name_case(body.get('customer_name'))
    national_id = validate_kenyan_national_id(body.get('national_id'))
    phone = normalize_kenyan_phone(body.get('primary_phone'))
    from portal_reminders.teams import eco_county
    owner_group = _portal_payment_group(request)
    hb_sales_person = normalize_person_name_case(body.get('hb_sales_person'))
    county_value = str(body.get('county') or '').strip() or eco_county(owner_group, hb_sales_person)
    deposit_raw = str(body.get('deposit_paid_hbg') or '').strip().replace(',', '')
    deposit_paid_hbg = None
    errors = {}
    if not name: errors['customer_name'] = 'Enter the customer name.'
    elif len(name) > 255: errors['customer_name'] = 'Customer name must be 255 characters or fewer.'
    if not national_id: errors['national_id'] = 'National ID must contain 1 to 9 digits only.'
    if not phone: errors['primary_phone'] = 'Enter a valid Kenyan mobile number.'
    if not county_value: errors['county'] = 'Choose the county where this visit was done.'
    if not str(body.get('sub_county') or '').strip(): errors['sub_county'] = 'Choose the constituency where this visit was done.'
    if len(hb_sales_person) > 255: errors['hb_sales_person'] = 'HB sales person must be 255 characters or fewer.'
    if len(str(body.get('village') or '').strip()) > 255: errors['village'] = 'Village must be 255 characters or fewer.'
    from hb_operations.deposits import REQUIRED_DEPOSIT, DepositError, parse_deposit
    if deposit_raw:
        try:
            deposit_paid_hbg = parse_deposit(deposit_raw)
        except DepositError as exc:
            errors['deposit_paid_hbg'] = str(exc)
    held_intake = deposit_paid_hbg is None or deposit_paid_hbg < REQUIRED_DEPOSIT
    visit_occurred = str(body.get('visit_occurred', 'true')).lower()
    if visit_occurred not in {'true', 'false'}:
        errors['visit_occurred'] = 'Choose whether a physical visit occurred.'
    visit_occurred = visit_occurred == 'true'
    visit_date = None
    if not held_intake and visit_occurred:
        try: visit_date = _date.fromisoformat(str(body.get('visit_date') or '').strip())
        except ValueError: errors['visit_date'], visit_date = 'Visit date must use YYYY-MM-DD.', None
    if errors:
        return JsonResponse({'ok': False, 'error': 'Correct the highlighted lead details.', 'field_errors': errors}, status=400)
    try:
        _, county_record, sub_county_record = validate_location_selection(
            county_value=county_value, sub_county_value=str(body.get('sub_county') or '').strip(),
            source_workflow='jawabu_portal', source_model='JawabuFarmerMaster', source_record_id='new-office-lead',
            actor=getattr(request, 'portal_user', None), request_id=request_id,
        )
    except LocationCatalogError as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'field_errors': {'county': str(exc)}}, status=400)
    try:
        latitude_raw, longitude_raw = body.get('capture_latitude') or body.get('latitude'), body.get('capture_longitude') or body.get('longitude')
        latitude = float(latitude_raw) if not held_intake and str(latitude_raw or '').strip() else None
        longitude = float(longitude_raw) if not held_intake and str(longitude_raw or '').strip() else None
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Capture the visit location again.', 'field_errors': {'capture_location': 'The captured GPS coordinates are invalid.'}}, status=400)
    getlist = request.FILES.getlist
    categorized_files = {key: getlist(field) for key, field in {
        'CLIENT_ID': 'client_id_files', 'LAF': 'laf_files',
        'CLIENT_ID_FRONT': 'client_id_front', 'CLIENT_ID_BACK': 'client_id_back',
        'LAF_PAGE_1': 'laf_page_1', 'LAF_PAGE_2': 'laf_page_2', 'JBL_VISIT_PHOTO': 'jbl_visit_photo_files',
    }.items()}
    visit_status = str(body.get('visit_status') or '').strip()
    if not held_intake and (reason_error := _portal_pipeline_reason_error(body, visit_status, body.get('comment', ''))):
        return reason_error
    valid, error, code = validate_jbl_visit_upload_batch(categorized_files if not held_intake else {})
    if not valid:
        return JsonResponse({'ok': False, 'error': error, 'code': code, 'field_errors': {'jbl_visit_photo_files': error}}, status=400)
    if not held_intake and (any(categorized_files.values()) or visit_status in JBL_FORWARD_STATUSES):
        if (media_error := _portal_capability_error(request, 'portal.jbl_media.write')):
            return media_error
    actor = getattr(request, 'portal_user', None)
    if owner_group is None:
        return JsonResponse({'ok': False, 'error': 'No scoped Portal group is available for this case.'}, status=403)
    external_id = f'jbl-office-lead:{actor.pk if actor else "telegram"}:{request_id}'
    created_lead = False
    with transaction.atomic():
        farmer = JawabuFarmerMaster.objects.select_for_update().filter(external_id=external_id).first()
        from portal_reminders.teams import configuration, route_intake
        routing = {}
        if configuration(owner_group)['enabled']:
            if farmer is None:
                routing = dict(county=county_record or county_value, sub_county=sub_county_record or body.get('sub_county'))
                route_intake(owner_group, routing)
                routing.pop('county')
                routing.pop('sub_county')
            candidate = farmer or JawabuFarmerMaster(group_configuration=owner_group, **routing)
            if candidate.branch:
                required = ['portal.jbl_lead.create']
                if not held_intake:
                    required.append('portal.jbl_visit.write')
                    if any(categorized_files.values()) or visit_status in JBL_FORWARD_STATUSES:
                        required.append('portal.jbl_media.write')
                for capability in required:
                    if (denied := _portal_capability_error(request, capability, candidate)):
                        return denied
        if farmer is None:
            if JawabuFarmerMaster.objects.filter(national_id=national_id, status='active').exists():
                return JsonResponse({'ok': False, 'error': 'A case already exists for this National ID. Open that case to log the visit.', 'code': 'existing_national_id', 'field_errors': {'national_id': 'This customer already has a case.'}}, status=409)
            try:
                from core.services.jawabu_pipeline import create_portal_visit_lead
                farmer = create_portal_visit_lead(
                    **routing,
                    group_configuration=owner_group, source='jawabu_office_lead', source_name='JBL office visit intake', external_id=external_id,
                    customer_name=name, national_id=national_id, primary_phone=phone, lead_name=name, lead_national_id=national_id,
                    lead_primary_phone=phone, lead_source_reference='JBL office', lead_source='JAWABU',
                    deposit_paid_hbg=deposit_paid_hbg, hb_sales_person=hb_sales_person,
                    county=county_record.name if county_record else county_value,
                    village=str(body.get('village') or '').strip(),
                    sub_county=sub_county_record.name if sub_county_record else str(body.get('sub_county') or '').strip(),
                    county_ref=county_record, sub_county_ref=sub_county_record, workflow_state=JawabuWorkflowState.JBL_VISIT,
                    workflow_state_entered_at=timezone.now(),
                )
                created_lead = True
            except IntegrityError:
                return JsonResponse({'ok': False, 'error': 'A customer with this National ID or phone already exists. Search before creating a new lead.', 'code': 'existing_identity'}, status=409)
        if configuration(owner_group)['enabled'] and not farmer.branch:
            if created_lead:
                from core.services.portal_publication import reserve_farmer_publication
                reserve_farmer_publication(farmer, request_id=request_id, requested_by=actor,
                    requested_by_label=_portal_sender_from_request(request))
            return JsonResponse({'ok': False, 'intake_saved': True, 'code': 'branch_review',
                'error': 'Lead saved for branch review. Visit and attachments were not submitted. Contact Operations.'}, status=409)
        intake_payload = {
            'name': name, 'national_id': national_id, 'phone': phone,
            'deposit': format(deposit_paid_hbg, '.2f') if deposit_paid_hbg is not None else None,
            'county': county_value, 'sub_county': str(body.get('sub_county') or '').strip(),
            'hb_sales_person': hb_sales_person,
        }
        from hb_operations.deposits import record_office_deposit_hold
        try:
            saved_on_hold = record_office_deposit_hold(
                farmer, held_intake=held_intake, payload=intake_payload, request_id=request_id,
                actor=actor, actor_label=_portal_sender_from_request(request),
            )
        except DepositError as exc:
            return JsonResponse({'ok': False, 'error': str(exc), 'code': exc.code}, status=exc.status)
        if saved_on_hold:
            return JsonResponse({
                'ok': True, 'farmer': farmer_to_card(farmer), 'created_lead': created_lead,
                'intake_saved': True, 'visit_logged': False, 'deposit_hold': True,
                'message': 'Lead saved; awaiting HB deposit. No JBL visit or evidence was recorded.',
            }, status=201 if created_lead else 200)
    try:
        ok, error, result = complete_jbl_visit(
            farmer, categorized_files=categorized_files, visit_date=visit_date, visit_status=visit_status, visit_occurred=visit_occurred, next_visit_date=body.get('next_visit_date'),
            repayment_date=body.get('repayment_date') if 'repayment_date' in body else None,
            repayment_tenor=body.get('repayment_tenor') if 'repayment_tenor' in body else None,
            payment_input=body,
            reason_code=str(body.get('reason_code') or '').strip().casefold(),
            officer=str(body.get('officer') or '').strip() or _portal_sender_from_request(request), comment=str(body.get('comment') or '').strip(),
            sender=_portal_sender_from_request(request), latitude=latitude, longitude=longitude,
            location_unavailable_reason=str(body.get('location_unavailable_reason') or '').strip(),
            county=county_record.code if county_record else county_value, sub_county=sub_county_record.code if sub_county_record else str(body.get('sub_county') or '').strip(),
            village=str(body.get('village') or '').strip(), request_id=request_id, expected_revision=int(farmer.workflow_revision or 1), actor_user=actor,
        )
    except ValueError as exc:
        ok, error, result = False, str(exc), {'evidence_saved': farmer.media_attachments.exists()}

    if not ok:
        if created_lead and not result.get('evidence_saved'):
            from core.services.jawabu_pipeline import discard_uncompleted_portal_visit_lead
            discard_uncompleted_portal_visit_lead(farmer.pk, external_id=external_id)
        return JsonResponse({'ok': False, 'error': error, 'code': result.get('code') or 'jbl_visit_validation_failed', 'field_errors': _portal_jbl_visit_field_errors(error, result), **result}, status=409 if result.get('evidence_saved') else 400)
    farmer.refresh_from_db()
    return JsonResponse({'ok': True, 'farmer': farmer_to_card(farmer), 'publication': _portal_publication_payload(farmer), 'created_lead': created_lead, **result})


@portal_auth_required
@csrf_exempt
@require_http_methods(['GET', 'POST'])
def portal_reminder_settings(request):
    from portal_reminders.views import settings_response
    return settings_response(request)


def _portal_tat_configuration():
    """Return the enabled Jawabu/HomeBiogas configuration owning Portal TAT."""
    from core.models import GroupSheetConfiguration

    for config in GroupSheetConfiguration.objects.filter(enabled=True).order_by('pk'):
        workflow = config.workflow or {}
        if workflow.get('type') in {'jawabu', 'jawabu_homebiogas'} or workflow.get('master_sync_enabled'):
            return config
    return None


@portal_auth_required
@csrf_exempt  # Telegram initData, rather than a browser cookie, authenticates this request.
@require_http_methods(['GET', 'POST'])
def portal_payment_packages(request):
    from payments.pricing import can_manage, packages, save_package
    error = _portal_capability_error(request, 'portal.payment.packages.manage')
    if error:
        return error
    if not can_manage(request.portal_user, getattr(request, 'portal_access', None)):
        return JsonResponse({'ok': False, 'error': 'Global Portal access required.'}, status=403)
    try:
        if request.method == 'POST':
            result = save_package(_portal_request_data(request), request.portal_user)
        else:
            result = packages(include_inactive=True)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'packages': result})


@portal_auth_required
@csrf_exempt
@require_http_methods(['GET', 'POST'])
def portal_tat_target_settings(request):
    """Read or update IT-governed Portal pipeline TAT targets."""
    access_error = _portal_capability_error(request, 'portal.tat.targets.manage')
    if access_error:
        return access_error
    config = _portal_tat_configuration()
    if config is None:
        return JsonResponse({'ok': False, 'error': 'The Jawabu Portal workflow configuration is unavailable.'}, status=409)
    from core.services.jawabu_case360 import portal_tat_target_settings_payload, save_portal_tat_target_settings
    if request.method == 'GET':
        return JsonResponse({'ok': True, 'data': portal_tat_target_settings_payload(config)})
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
        result = save_portal_tat_target_settings(config, payload, actor=request.portal_user)
    except (UnicodeDecodeError, TypeError, ValueError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc) or 'TAT targets must be valid JSON.'}, status=400)
    return JsonResponse({'ok': True, 'data': result})


@require_http_methods(["GET"])
def portal_invoice_detail(request, invoice_id: str):
    """Return one parsed invoice with audit events, duplicate signals, and source PDF context."""
    from core.models import ParsedInvoice

    try:
        invoice = ParsedInvoice.objects.select_related('batch', 'matched_farmer').get(pk=invoice_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)
    if invoice.status == 'deleted':
        return JsonResponse({'ok': False, 'error': 'This invoice was removed from review.'}, status=404)

    access_error = _portal_read_access_error(request, invoice.matched_farmer, capability='portal.invoice.view')
    if access_error:
        return access_error

    readiness_by_order = {}
    order_number = invoice.matched_order_number or (invoice.matched_farmer.order_number if invoice.matched_farmer else '')
    if order_number:
        from core.services.payment_documents import payment_readiness
        try:
            readiness = payment_readiness(order_number)
        except Exception as exc:
            logger.exception('Payment readiness calculation failed for order=%s', order_number)
            readiness_by_order[order_number] = {
                'ok': False,
                'error': 'Payment readiness is temporarily unavailable.',
            }
        else:
            readiness_by_order[order_number] = readiness

    events = invoice.events.all().order_by('-created_at')[:25]
    invoice_data = _serialize_parsed_invoice(invoice, readiness_by_order)
    name_change = (invoice_data.get('identity') or {}).get('name_change')
    latest_letter = (name_change or {}).get('latest_letter')
    _add_invoice_letter_urls(request, latest_letter)
    review = invoice.identity_reviews.filter(status='flagged_for_review').order_by('-created_at').first()
    if review and _portal_capability_error(request, 'portal.invoice_identity.manage', invoice.matched_farmer) is None:
        if invoice_data.get('identity', {}).get('review'):
            invoice_data['identity']['review']['decision_note'] = review.decision_note
    return JsonResponse({
        'ok': True,
        'invoice': invoice_data,
        'correction_suggestions': _invoice_correction_suggestions(request, [invoice]),
        'batch': _serialize_invoice_batch(invoice.batch),
        'source_pdf_url': invoice.batch.drive_url,
        'events': [_serialize_invoice_event(event) for event in events],
        'duplicates': _invoice_duplicate_candidates(invoice, request),
        'raw_payload': invoice.raw_payload or {},
    })


@require_http_methods(["GET"])
def portal_invoice_farmer_candidates(request):
    """Search farmer records that an invoice can be manually linked to."""
    from datetime import timedelta
    from django.db.models import Q
    from core.models import JawabuFarmerMaster
    from core.services.identifiers import normalize_kenyan_phone, normalize_national_id
    from core.services.invoice_identity import normalize_person_name
    from core.services.invoice_parser import official_requisition_eligibility

    access_error = _portal_read_access_error(request, capability='portal.invoice.view')
    if access_error:
        return access_error

    search = str(request.GET.get('search') or '').strip()
    candidate_scope = str(request.GET.get('scope') or 'operational').strip().lower()
    if candidate_scope not in {'operational', 'historical'}:
        candidate_scope = 'operational'
    invoice_id = str(request.GET.get('invoice_id') or '').strip()
    parsed_invoice = None
    if invoice_id:
        from core.models import ParsedInvoice
        parsed_invoice = ParsedInvoice.objects.select_related('matched_farmer').filter(pk=invoice_id).first()
        if parsed_invoice:
            access_error = _portal_read_access_error(request, parsed_invoice.matched_farmer, capability='portal.invoice.view')
            if access_error:
                return access_error
    if len(search) < 2 and not parsed_invoice:
        return JsonResponse({'ok': True, 'farmers': []})

    query = Q()
    if search:
        query |= (
            case_search(search)
            | Q(national_id__icontains=search)
            | Q(primary_phone__icontains=search)
            | Q(order_number__icontains=search)
            | Q(customer_no__icontains=search)
        )
    if parsed_invoice:
        if parsed_invoice.customer_id:
            query |= Q(national_id__iexact=parsed_invoice.customer_id)
        if parsed_invoice.customer_name:
            query |= Q(customer_name__icontains=parsed_invoice.customer_name)
        phone_digits = re.sub(r'\D', '', parsed_invoice.customer_phone or '')
        if phone_digits:
            query |= Q(primary_phone__icontains=phone_digits[-9:])
    if not query.children:
        return JsonResponse({'ok': True, 'farmers': []})
    candidate_qs = JawabuFarmerMaster.objects.filter(query)
    if candidate_scope == 'operational':
        recent_cutoff = timezone.now() - timedelta(days=365)
        candidate_qs = candidate_qs.filter(Q(status='active') | Q(updated_at__gte=recent_cutoff))
    candidate_qs = _apply_county_branch_filters(
        candidate_qs, request, capability='portal.invoice.view',
    )
    qs = list(candidate_qs.order_by('customer_name')[:30])

    def score(farmer):
        points = 0
        reasons = []
        if parsed_invoice:
            invoice_id = normalize_national_id(parsed_invoice.customer_id)
            farmer_id = normalize_national_id(farmer.national_id)
            if invoice_id and farmer_id and farmer_id == invoice_id:
                points += 100
                reasons.append('ID match')
            inv_phone = normalize_kenyan_phone(parsed_invoice.customer_phone)
            farmer_phone = normalize_kenyan_phone(farmer.primary_phone)
            if inv_phone and farmer_phone and inv_phone == farmer_phone:
                points += 80
                reasons.append('Phone match')
            if normalize_person_name(parsed_invoice.customer_name) and normalize_person_name(farmer.customer_name) == normalize_person_name(parsed_invoice.customer_name):
                points += 60
                reasons.append('Name match')
        if search:
            needle = search.lower()
            if needle in str(farmer.order_number or '').lower():
                points += 25
                reasons.append('Order search')
            if needle in str(farmer.customer_no or '').lower():
                points += 25
                reasons.append('Customer no search')
        exact_id = 'ID match' in reasons
        exact_phone = 'Phone match' in reasons
        exact_name = 'Name match' in reasons
        if exact_id and (exact_phone or exact_name):
            tier = 'strong'
        elif exact_id or (exact_phone and exact_name):
            tier = 'likely'
        elif exact_phone or exact_name:
            tier = 'possible'
        else:
            tier = 'search_result'
        return points, reasons, tier

    scored = []
    for farmer in qs:
        points, reasons, tier = score(farmer)
        scored.append((points, farmer.customer_name or '', farmer, reasons, tier))
    scored.sort(key=lambda item: (-item[0], item[1]))
    candidate_rows = []
    for points, _name, farmer, reasons, tier in scored[:15]:
        eligibility = official_requisition_eligibility(farmer)
        candidate_rows.append({
                'id': str(farmer.id),
                'customer_name': display_name(farmer.customer_name),
                'national_id': farmer.national_id,
                'primary_phone': farmer.primary_phone,
                'order_number': farmer.order_number,
                'county': farmer.county,
                'sub_county': farmer.sub_county,
                'village': farmer.village,
                'customer_no': farmer.customer_no,
                'invoice_number': farmer.invoice_number,
                'has_invoice': bool(farmer.invoice_number),
                'invoice_conflict_label': (
                    f"Existing invoice {farmer.invoice_number}" if farmer.invoice_number else ''
                ),
                'match_score': points,
                'match_reasons': reasons,
                'match_tier': tier,
                'candidate_scope': candidate_scope,
                'match_eligibility': eligibility,
                'selectable': eligibility['eligible'],
                'status_note': eligibility['message'],
            })
    return JsonResponse({
        'ok': True,
        'farmers': candidate_rows,
        'candidate_scope': candidate_scope,
        'historical_search': candidate_scope == 'historical',
    })


def _json_body(request) -> dict:
    try:
        return json.loads(request.body or b'{}')
    except (json.JSONDecodeError, ValueError):
        return {}


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_match(request, invoice_id: str):
    """Manually link a parsed invoice to the correct farmer/order record."""
    from core.models import JawabuFarmerMaster, ParsedInvoice
    from core.services.invoice_parser import (
        InvoiceMatchEligibilityError, manually_match_invoice, sync_ignored_invoice_pdf_location,
    )

    body = _json_body(request)
    farmer_id = str(body.get('farmer_id') or '').strip()
    note = str(body.get('note') or '').strip()
    if not farmer_id:
        return JsonResponse({'ok': False, 'error': 'farmer_id is required.'}, status=400)
    try:
        invoice = ParsedInvoice.objects.get(pk=invoice_id)
        farmer = JawabuFarmerMaster.objects.get(pk=farmer_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)
    except JawabuFarmerMaster.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Farmer not found.'}, status=404)
    role_error = _portal_role_error(request, 'invoice.write', farmer)
    if role_error:
        return role_error

    try:
        invoice = manually_match_invoice(invoice, farmer, actor=_portal_sender_from_request(request), note=note)
    except InvoiceMatchEligibilityError as exc:
        return _invoice_domain_error_response(request, exc)
    except Exception as exc:
        logger.exception("Manual invoice match failed")
        return JsonResponse({'ok': False, 'error': 'Manual invoice matching failed. Retry or contact an administrator.'}, status=500)

    farmer.refresh_from_db()
    drive_archive_warning = ''
    if invoice.status == 'matched':
        try:
            sync_result = sync_ignored_invoice_pdf_location(invoice.batch_id)
            drive_archive_warning = str(sync_result.get('error') or '')
        except Exception:
            logger.exception('Could not restore matched invoice source PDF batch_id=%s', invoice.batch_id)
            drive_archive_warning = 'The invoice was matched, but its source PDF could not be moved out of Ignored.'
    return JsonResponse({
        'ok': True,
        'invoice': _serialize_parsed_invoice(invoice),
        'publication': _portal_publication_payload(farmer),
        'drive_archive_warning': drive_archive_warning,
    })


@csrf_exempt
@require_http_methods(["POST"])
@transaction.atomic
def portal_invoice_identity_review(request, invoice_id: str):
    """Record the Operations verification without treating spelling as an identity change."""
    from core.models import ParsedInvoice
    from core.services.invoice_identity import (
        InvoiceCorrectionConflict, decide_identity_review, ensure_identity_review,
        resolve_identity_flag, serialize_review,
    )

    body = _json_body(request)
    try:
        invoice = ParsedInvoice.objects.select_for_update().get(pk=invoice_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)
    if not invoice.matched_farmer_id:
        return JsonResponse({'ok': False, 'error': 'Match the invoice to an applicant before verifying identity.'}, status=400)
    role_error = _portal_role_error(request, 'invoice_identity.manage', invoice.matched_farmer)
    if role_error:
        return role_error
    if body.get('resolve_flag') is True:
        try:
            review = resolve_identity_flag(
                invoice, review_id=str(body.get('review_id') or ''),
                expected_invoice_revision=body.get('invoice_revision'),
                actor=_portal_sender_from_request(request), note=str(body.get('note') or ''),
                client_request_id=_portal_request_id(request, body),
            )
        except InvoiceCorrectionConflict as exc:
            return JsonResponse({'ok': False, 'code': 'invoice_identity_changed', 'error': str(exc)}, status=409)
        except ValueError as exc:
            return JsonResponse({'ok': False, 'code': 'invoice_identity_verification_invalid', 'error': str(exc)}, status=400)
        invoice.refresh_from_db()
        return JsonResponse({'ok': True, 'review': serialize_review(review), 'invoice': _serialize_parsed_invoice(invoice)})
    try:
        review = ensure_identity_review(
            invoice, invoice.matched_farmer,
            client_request_id=_portal_request_id(request, body),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'code': 'invoice_identity_changed', 'error': str(exc)}, status=409)
    if review is None:
        return JsonResponse({'ok': True, 'review': None, 'message': 'Invoice identity already matches the applicant.'})
    try:
        review = decide_identity_review(
            review,
            outcome=str(body.get('outcome') or '').strip(),
            actor=_portal_sender_from_request(request),
            note=str(body.get('note') or '').strip(),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'code': 'invoice_identity_verification_invalid', 'error': str(exc)}, status=400)
    invoice.refresh_from_db()
    return JsonResponse({'ok': True, 'review': serialize_review(review), 'invoice': _serialize_parsed_invoice(invoice)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_create(request, invoice_id: str):
    from core.models import ParsedInvoice
    from core.services.invoice_identity import (
        InvoiceCorrectionConflict, serialize_name_change_item, start_invoice_correction,
    )
    from core.services.invoice_parser import InvoiceMatchEligibilityError
    from core.services.invoice_name_change_letters import InvoiceNameChangeLetterError, generate_letter_artifact

    body = _json_body(request)
    try:
        invoice = ParsedInvoice.objects.select_related('matched_farmer').get(pk=invoice_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)
    if not invoice.matched_farmer_id:
        return JsonResponse({'ok': False, 'error': 'Match the invoice first.'}, status=400)
    role_error = _portal_role_error(request, 'invoice_identity.manage', invoice.matched_farmer)
    if role_error:
        return role_error
    actor = _portal_sender_from_request(request)
    request_id = _portal_request_id(request, body)
    try:
        item = start_invoice_correction(
            invoice,
            actor=actor,
            relationship_type=str(body.get('relationship_type') or 'spouse'),
            explanation=str(body.get('explanation') or ''),
            confirmed=body.get('confirmed') is True,
            expected_invoice_revision=int(body.get('invoice_revision') or 0),
            expected_application_revision=int(body.get('application_revision') or 0),
            client_request_id=request_id,
        )
    except InvoiceCorrectionConflict as exc:
        invoice.refresh_from_db()
        return JsonResponse(
            {'ok': False, 'error': str(exc), 'invoice': _serialize_parsed_invoice(invoice)},
            status=409,
        )
    except InvoiceMatchEligibilityError as exc:
        return _invoice_domain_error_response(request, exc)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    letter_warning = ''
    try:
        generate_letter_artifact(
            item.batch,
            actor=actor,
            client_request_id=f'{request_id}:letter',
            publish_to_drive=False,
        )
    except InvoiceNameChangeLetterError as exc:
        # The correction is canonical even if a template needs attention. The
        # detail screen gives staff the concrete blocker and a retry action.
        letter_warning = str(exc)
    item.refresh_from_db()
    invoice.refresh_from_db()
    payload = serialize_name_change_item(item)
    latest = item.batch.letter_artifacts.order_by('-version').first()
    if latest:
        _add_invoice_letter_urls(request, payload['latest_letter'])
    return JsonResponse({
        'ok': True,
        'name_change': payload,
        'invoice': _serialize_parsed_invoice(invoice),
        'letter_warning': letter_warning,
    }, status=201)


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_correct_sent(request, item_id: str):
    from core.models import InvoiceNameChangeItem
    from core.services.invoice_identity import (
        InvoiceCorrectionConflict, correct_sent_name_change, serialize_name_change_item,
    )
    from core.services.invoice_name_change_letters import InvoiceNameChangeLetterError, generate_letter_artifact

    body = _json_body(request)
    item = InvoiceNameChangeItem.objects.select_related('farmer', 'batch').filter(pk=item_id).first()
    if not item:
        return JsonResponse({'ok': False, 'error': 'Corrected-invoice request not found.'}, status=404)
    role_error = _portal_role_error(request, 'invoice_identity.manage', item.farmer)
    if role_error:
        return role_error
    actor = _portal_sender_from_request(request)
    try:
        item = correct_sent_name_change(
            item,
            actor=actor,
            reason=str(body.get('reason') or ''),
            relationship_type=str(body.get('relationship_type') or ''),
            explanation=str(body.get('explanation') or ''),
            expected_revision=int(body.get('revision') or 0),
            client_request_id=_portal_request_id(request, body),
        )
    except InvoiceCorrectionConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    warning = ''
    try:
        generate_letter_artifact(
            item.batch,
            actor=actor,
            client_request_id=f'{_portal_request_id(request, body)}:letter',
            publish_to_drive=False,
        )
    except InvoiceNameChangeLetterError as exc:
        warning = str(exc)
    return JsonResponse({'ok': True, 'name_change': serialize_name_change_item(item), 'letter_warning': warning})


def _serialize_name_change_batch(request, batch) -> dict:
    from core.services.invoice_name_change_letters import (
        letter_batch_readiness, serialize_artifact,
    )
    readiness = letter_batch_readiness(batch) if batch.status == 'draft' else {
        'ready': False, 'blockers': [], 'row_count': batch.items.count(),
    }
    latest = batch.letter_artifacts.order_by('-version').first()
    artifact = serialize_artifact(latest)
    _add_invoice_letter_urls(request, artifact)
    return {
        'id': str(batch.id), 'reference': batch.reference, 'status': batch.status,
        'row_count': readiness['row_count'],
        'readiness': {'ready': readiness['ready'], 'blockers': readiness['blockers']},
        'latest_letter': artifact,
        'created_by': batch.created_by,
        'created_at': batch.created_at.isoformat(),
        'revision': batch.revision,
        'items': [
            {
                'id': str(item.id),
                'applicant_name': item.requested_identity.get('name') or item.farmer.customer_name,
                'invoice_holder_name': item.original_identity.get('name') or '',
                'status': item.status,
            }
            for item in batch.items.select_related('farmer').all()
        ],
    }


@csrf_exempt
@require_http_methods(["GET", "POST"])
def portal_invoice_name_change_batches(request):
    from django.db.models import Q
    from core.models import InvoiceNameChangeBatch, InvoiceNameChangeItem
    from core.services.invoice_identity import (
        NameChangeBatchConflict, assemble_name_change_batch, serialize_name_change_item,
    )

    capability_error = _portal_capability_error(request, 'portal.invoice_identity.manage')
    if capability_error:
        return capability_error

    def can_manage_item(item) -> bool:
        access = getattr(request, 'portal_access', None)
        if access is None:
            return True
        from core.services.portal_permissions import portal_access_decision
        return portal_access_decision(
            request.portal_user, 'portal.invoice_identity.manage',
            access=access, resource=item.farmer,
        ).allowed

    if request.method == 'POST':
        body = _json_body(request)
        item_ids = [str(value).strip() for value in body.get('item_ids', []) if str(value).strip()]
        items = list(InvoiceNameChangeItem.objects.filter(pk__in=item_ids).select_related('farmer'))
        if len(items) != len(set(item_ids)):
            return JsonResponse({'ok': False, 'error': 'One or more selected requests no longer exist.'}, status=404)
        for item in items:
            scope_error = _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer)
            if scope_error:
                return scope_error
        try:
            batch, _ = assemble_name_change_batch(
                items,
                actor=_portal_sender_from_request(request),
                client_request_id=_portal_request_id(request, body),
            )
        except NameChangeBatchConflict as exc:
            return JsonResponse({
                'ok': False,
                'error': str(exc),
                'code': 'batch_selection_conflict',
                'conflicts': exc.conflicts,
                'available_item_ids': list(
                    InvoiceNameChangeItem.objects.filter(
                        pk__in=item_ids, status='draft', batch__isnull=True,
                    ).values_list('id', flat=True)
                ),
            }, status=409)
        except ValueError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
        return JsonResponse({'ok': True, 'batch': _serialize_name_change_batch(request, batch)}, status=201)

    segment = str(request.GET.get('segment') or 'ready').strip().lower()
    search = str(request.GET.get('search') or '').strip()
    status_map = {
        'ready': Q(status='draft', batch__isnull=True),
        'draft_letters': Q(status='draft', batch__status='draft'),
        'awaiting_replacement': Q(status='awaiting_replacement'),
        'completed': Q(status='completed'),
        'withdrawn': Q(status__in=['cancelled', 'withdrawn']),
        'all': Q(),
    }
    item_qs = InvoiceNameChangeItem.objects.select_related(
        'farmer', 'batch', 'review', 'original_invoice', 'replacement_invoice',
    ).filter(status_map.get(segment, status_map['ready']))
    if search:
        item_qs = item_qs.filter(
            Q(farmer__customer_name__icontains=search)
            | Q(original_invoice__customer_name__icontains=search)
            | Q(original_invoice__invoice_no__icontains=search)
            | Q(batch__reference__icontains=search)
        )
    visible_items = []
    for item in item_qs.order_by('updated_at')[:250]:
        if can_manage_item(item):
            visible_items.append(item)
    paged_items, pagination = _paginate_list(visible_items, request, page_size=10)
    visible = []
    queryset = InvoiceNameChangeBatch.objects.filter(status='draft').prefetch_related(
        'items__farmer', 'letter_artifacts',
    ).order_by('-created_at')
    for batch in queryset:
        items = list(batch.items.all())
        if items and all(can_manage_item(item) for item in items):
            visible.append(_serialize_name_change_batch(request, batch))
    visible_counts = {key: 0 for key in status_map if key != 'all'}
    for count_item in InvoiceNameChangeItem.objects.select_related('farmer', 'batch').all():
        if not can_manage_item(count_item):
            continue
        if count_item.status == 'draft' and count_item.batch_id is None:
            visible_counts['ready'] += 1
        if count_item.status == 'draft' and count_item.batch_id and count_item.batch.status == 'draft':
            visible_counts['draft_letters'] += 1
        if count_item.status == 'awaiting_replacement':
            visible_counts['awaiting_replacement'] += 1
        if count_item.status == 'completed':
            visible_counts['completed'] += 1
        if count_item.status in {'cancelled', 'withdrawn'}:
            visible_counts['withdrawn'] += 1
    return JsonResponse({
        'ok': True,
        'items': [serialize_name_change_item(item) for item in paged_items],
        'batches': visible,
        'pagination': pagination,
        'segment': segment,
        'counts': visible_counts,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_close(request, item_id: str):
    from core.models import InvoiceNameChangeItem
    from core.services.invoice_identity import close_name_change, serialize_name_change_item

    item = InvoiceNameChangeItem.objects.select_related('farmer').filter(pk=item_id).first()
    if not item:
        return JsonResponse({'ok': False, 'error': 'Invoice-name-change request not found.'}, status=404)
    scope_error = _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer)
    if scope_error:
        return scope_error
    body = _json_body(request)
    action = str(body.get('action') or '').strip().lower()
    if action not in {'cancel', 'withdraw'}:
        return JsonResponse({'ok': False, 'code': 'invoice_correction_action_invalid', 'error': 'Choose cancel or withdraw.'}, status=400)
    try:
        item = close_name_change(
            item,
            actor=_portal_sender_from_request(request),
            reason=str(body.get('reason') or ''),
            hb_communication_reference=str(body.get('hb_communication_reference') or ''),
            withdraw=action == 'withdraw',
            hb_notified=body.get('hb_notified') is True,
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'code': 'invoice_correction_close_blocked', 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'name_change': serialize_name_change_item(item)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_follow_up(request, item_id: str):
    from core.models import InvoiceNameChangeItem
    from core.services.invoice_identity import create_name_change_follow_up, serialize_name_change_item

    item = InvoiceNameChangeItem.objects.select_related('farmer').filter(pk=item_id).first()
    if not item:
        return JsonResponse({'ok': False, 'error': 'Invoice-name-change request not found.'}, status=404)
    scope_error = _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer)
    if scope_error:
        return scope_error
    body = _json_body(request)
    try:
        follow_up = create_name_change_follow_up(
            item, actor=_portal_sender_from_request(request),
            client_request_id=_portal_request_id(request, body),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'code': 'invoice_correction_followup_blocked', 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'name_change': serialize_name_change_item(follow_up)}, status=201)


@require_http_methods(["GET"])
def portal_invoice_name_change_replacement_candidates(request, item_id: str):
    from django.db.models import Q, Case, When, Value, IntegerField
    from django.db.models.functions import Replace
    from core.models import InvoiceNameChangeItem, ParsedInvoice
    from core.services.identifiers import normalize_kenyan_phone, normalize_national_id
    from core.services.invoice_identity import replacement_assessment
    from core.services.invoice_parser import official_requisition_eligibility

    item = InvoiceNameChangeItem.objects.select_related('farmer', 'original_invoice__batch').filter(pk=item_id).first()
    if not item:
        return JsonResponse({'ok': False, 'error': 'Invoice-name-change request not found.'}, status=404)
    scope_error = _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer)
    if scope_error:
        return scope_error
    search = str(request.GET.get('search') or '').strip()
    invoices = _scoped_invoice_duplicates(ParsedInvoice.objects.select_related('matched_farmer', 'batch').filter(
        batch__group_configuration_id=item.original_invoice.batch.group_configuration_id,
    ).exclude(pk=item.original_invoice_id).exclude(status__in=['deleted', 'superseded']), request)
    if search:
        invoices = invoices.filter(
            Q(invoice_no__icontains=search) | case_search(search, name_fields=('customer_name',))
            | Q(customer_id__icontains=search) | Q(customer_phone__icontains=search)
        )
    expected_id = normalize_national_id(item.farmer.national_id)
    applicant_eligibility = official_requisition_eligibility(item.farmer)
    rows = []
    invoices = invoices.annotate(_compact_id=Replace(Replace('customer_id', Value(' '), Value('')), Value('-'), Value('')))
    invoices = invoices.annotate(_id_priority=Case(When(_compact_id=expected_id, then=Value(0)), default=Value(1), output_field=IntegerField()))
    for invoice in invoices.order_by('_id_priority', '-created_at')[:100]:
        rows.append({'invoice': _serialize_parsed_invoice(invoice),
                     **replacement_assessment(item, invoice, eligibility=applicant_eligibility)})
    # Python's sort is stable, so equally ranked results retain the queryset's
    # newest-first order instead of quietly preferring an older upload.
    rows.sort(key=lambda row: (
        not row['selectable'], not row['id_match'], not row['name_match'],
        row['conflict'], row['invoice']['status'] != 'unmatched',
    ))
    return JsonResponse({
        'ok': True,
        'candidates': rows[:30],
        'revision': item.revision,
        'applicant_eligibility': applicant_eligibility,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_generate(request, batch_id: str):
    from core.models import InvoiceNameChangeBatch
    from core.services.invoice_name_change_letters import (
        InvoiceNameChangeLetterError, generate_letter_artifact,
    )

    body = _json_body(request)
    batch = InvoiceNameChangeBatch.objects.prefetch_related('items__farmer').filter(pk=batch_id).first()
    if not batch:
        return JsonResponse({'ok': False, 'error': 'Invoice-name-change batch not found.'}, status=404)
    items = list(batch.items.all())
    if not items:
        return JsonResponse({'ok': False, 'error': 'Add at least one case before generating the letter.'}, status=400)
    for item in items:
        scope_error = _portal_capability_error(
            request, 'portal.invoice_identity.manage', item.farmer,
        )
        if scope_error:
            return scope_error
    portal_user = getattr(request, 'portal_user', None)
    actor = _portal_sender_from_request(request) or (
        portal_user.get_full_name() or portal_user.get_username() if portal_user else ''
    )
    try:
        artifact, created = generate_letter_artifact(
            batch, actor=actor,
            client_request_id=_portal_request_id(request, body),
            publish_to_drive=False,
        )
    except InvoiceNameChangeLetterError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    batch.refresh_from_db()
    payload = _serialize_name_change_batch(request, batch)
    return JsonResponse({'ok': True, 'created': created, 'batch': payload}, status=201 if created else 200)


@require_http_methods(["GET"])
def portal_invoice_name_change_download_link(request, artifact_id: str):
    from datetime import timedelta
    from core.models import InvoiceNameChangeLetterArtifact
    artifact = InvoiceNameChangeLetterArtifact.objects.prefetch_related('batch__items__farmer').filter(pk=artifact_id).first()
    if not artifact or not artifact.file_content:
        return JsonResponse({'ok': False, 'error': 'Generated letter not found.'}, status=404)
    items = list(artifact.batch.items.all())
    if not items:
        return JsonResponse({'ok': False, 'error': 'This letter is no longer available.'}, status=403)
    for item in items:
        error = _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer)
        if error:
            return error
    return JsonResponse({'ok': True, 'artifact_id': str(artifact.pk), 'filename': artifact.filename,
        'download_url': _invoice_name_change_download_url(request, artifact.pk),
        'expires_at': (timezone.now() + timedelta(minutes=15)).isoformat()}, headers={'Cache-Control': 'private, no-store'})


@csrf_exempt
@require_http_methods(["GET", "HEAD"])
def portal_invoice_name_change_download(request, token: str):
    try:
        payload = json.loads(TimestampSigner(salt='portal-invoice-name-change-download').unsign(token, max_age=900))
        artifact_id = str(payload['artifact_id'])
        actor_id = str(payload['user_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'This letter download link has expired.'}, status=404)
    from django.contrib.auth import get_user_model
    from core.models import InvoiceNameChangeLetterArtifact
    from core.services.telegram_identity import user_access

    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first() if actor_id else None
    from core.services.telegram_auth import authentication_bypass_allowed
    local_auth_bypass = bool(
        not getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True)
        and authentication_bypass_allowed()
        and not actor_id
    )
    if actor is None and not local_auth_bypass:
        return JsonResponse({'ok': False, 'error': 'This download is no longer authorized.'}, status=403)
    artifact = InvoiceNameChangeLetterArtifact.objects.select_related('batch').prefetch_related(
        'batch__items__farmer',
    ).filter(pk=artifact_id).first()
    if not artifact or not artifact.file_content:
        return JsonResponse({'ok': False, 'error': 'Generated letter not found.'}, status=404)
    if actor is not None:
        request.portal_user = actor
        request.portal_access = user_access(actor, 'jawabu_portal')
        for item in artifact.batch.items.all():
            scope_error = _portal_capability_error(
                request, 'portal.invoice_identity.manage', item.farmer,
            )
            if scope_error:
                return scope_error
    return _portal_download_response(request, bytes(artifact.file_content),
        content_type=artifact.content_type,
        filename=str(artifact.filename or '').strip() or 'Invoice-name-change.docx',
    )


@csrf_exempt
@require_http_methods(["GET", "HEAD"])
def portal_invoice_name_change_preview(request, token: str):
    """Return a protected, WebView-safe rendering of one immutable letter PDF."""
    try:
        payload = json.loads(TimestampSigner(salt='portal-invoice-name-change-preview').unsign(token, max_age=900))
        artifact_id = str(payload['artifact_id'])
        actor_id = str(payload['user_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'This letter preview link has expired.'}, status=404)
    from django.contrib.auth import get_user_model
    from django.utils.http import content_disposition_header
    from core.models import InvoiceNameChangeLetterArtifact
    from core.services.telegram_identity import user_access

    actor = get_user_model().objects.filter(pk=actor_id, is_active=True).first() if actor_id else None
    from core.services.telegram_auth import authentication_bypass_allowed
    local_auth_bypass = bool(
        not getattr(settings, 'PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH', True)
        and authentication_bypass_allowed()
        and not actor_id
    )
    if actor is None and not local_auth_bypass:
        return JsonResponse({'ok': False, 'error': 'This preview is no longer authorized.'}, status=403)
    artifact = InvoiceNameChangeLetterArtifact.objects.select_related('batch').prefetch_related(
        'batch__items__farmer',
    ).filter(pk=artifact_id).first()
    if not artifact or not artifact.preview_file_content:
        return JsonResponse({
            'ok': False,
            'error': 'This older letter has no in-app preview. Prepare a new letter version or download the DOCX.',
        }, status=404)
    if actor is not None:
        request.portal_user = actor
        request.portal_access = user_access(actor, 'jawabu_portal')
        for item in artifact.batch.items.all():
            scope_error = _portal_capability_error(
                request, 'portal.invoice_identity.manage', item.farmer,
            )
            if scope_error:
                return scope_error
    try:
        content = _portal_pdf_preview_html(
            bytes(artifact.preview_file_content),
            artifact.preview_filename or artifact.filename.replace('.docx', '.pdf'),
            show_filename=False,
            show_single_page_caption=False,
        )
    except Exception:
        logger.exception('Could not render invoice-name-change preview artifact_id=%s', artifact.pk)
        return JsonResponse({
            'ok': False,
            'error': 'The letter preview could not be opened. Download the DOCX or retry shortly.',
        }, status=503)
    if actor is not None and request.method == 'GET':
        try:
            from core.services.compliance_audit import record_sensitive_access
            record_sensitive_access(
                workflow='portal', action='portal.invoice_name_change.preview',
                subject_type='invoice_name_change_letter', subject_id=str(artifact.pk),
                actor=actor, request_id=_portal_request_id(request),
                metadata={'batch_id': str(artifact.batch_id), 'version': artifact.version},
            )
        except Exception:
            logger.exception('Could not audit invoice-name-change preview artifact_id=%s', artifact.pk)
            return JsonResponse({
                'ok': False,
                'error': 'The letter cannot be opened safely because its access audit is unavailable.',
            }, status=503)
    response = HttpResponse(b'' if request.method == 'HEAD' else content, content_type='text/html; charset=utf-8')
    response['Content-Disposition'] = content_disposition_header(
        False, artifact.preview_filename or 'Invoice-name-change-letter.pdf',
    )
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_sent(request, batch_id: str):
    from core.models import InvoiceNameChangeBatch, InvoiceNameChangeLetterArtifact
    from core.services.invoice_identity import mark_name_change_sent

    body = _json_body(request)
    try:
        batch = InvoiceNameChangeBatch.objects.prefetch_related('items__farmer').get(pk=batch_id)
    except InvoiceNameChangeBatch.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice-name-change batch not found.'}, status=404)
    items = list(batch.items.all())
    farmer = items[0].farmer if items else None
    role_error = _portal_role_error(request, 'invoice_identity.manage', farmer)
    if role_error:
        return role_error
    for item in items:
        scope_error = _portal_capability_error(
            request, 'portal.invoice_identity.manage', item.farmer,
        )
        if scope_error:
            return scope_error
    try:
        artifact = None
        artifact_id = str(body.get('artifact_id') or '').strip()
        if artifact_id:
            artifact = InvoiceNameChangeLetterArtifact.objects.filter(pk=artifact_id).first()
            if not artifact:
                return JsonResponse({'ok': False, 'error': 'Generated letter not found.'}, status=404)
        batch = mark_name_change_sent(
            batch, actor=_portal_sender_from_request(request),
            artifact=artifact,
            letter_reference=str(body.get('letter_reference') or ''),
            sent_reference=str(body.get('sent_reference') or ''),
        )
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'batch': {'id': str(batch.id), 'status': batch.status, 'sent_at': batch.sent_at.isoformat()}})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def portal_invoice_name_agreement(request, artifact_id: str):
    from django.shortcuts import get_object_or_404
    from core.models import InvoiceNameChangeLetterArtifact
    from payments.invoice_agreements import accept_agreement
    from payments.models import InvoiceNameAgreement
    artifact = get_object_or_404(InvoiceNameChangeLetterArtifact, pk=artifact_id)
    items = list(artifact.batch.items.select_related('farmer'))
    if not items:
        return JsonResponse({'ok': False, 'error': 'This letter has no cases.'}, status=409)
    for item in items:
        denied = _portal_capability_error(request, 'portal.invoice_identity.manage', item.farmer)
        if denied:
            return denied
    if request.method == 'POST':
        try:
            agreement = accept_agreement(artifact.batch_id, artifact_id=artifact.pk,
                uploaded_file=request.FILES.get('signed_letter'), actor=_portal_sender_from_request(request),
                confirmed=request.POST.get('confirmed') == 'yes')
        except ValueError as exc:
            return JsonResponse({'ok': False, 'code': 'invoice_name_agreement_invalid', 'error': str(exc)}, status=400)
        return JsonResponse({'ok': True, 'agreement_id': str(agreement.pk)})
    agreement = get_object_or_404(InvoiceNameAgreement, artifact=artifact)
    from core.services.compliance_audit import record_sensitive_access
    record_sensitive_access(workflow='portal', action='portal.invoice_name_agreement.preview',
        subject_type='invoice_name_agreement', subject_id=str(agreement.pk),
        actor=getattr(request, 'portal_user', None), actor_label=_portal_sender_from_request(request),
        request_id=_portal_request_id(request))
    return _signed_scan_response(bytes(agreement.file_content), agreement.content_type, agreement.filename)


def _signed_scan_response(content, content_type, filename):
    if content_type == 'application/pdf':
        from core.services.secure_media_preview import pdf_preview_html
        try:
            content = pdf_preview_html(content, filename, show_filename=False, show_single_page_caption=False)
        except ValueError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
        content_type = 'text/html; charset=utf-8'
    elif content_type not in {'image/jpeg', 'image/png'}:
        return JsonResponse({'ok': False, 'error': 'This file is not a supported PDF or image.'}, status=400)
    response = HttpResponse(content, content_type=content_type)
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_name_change_replacement(request, item_id: str):
    from core.models import InvoiceNameChangeItem, ParsedInvoice
    from core.services.invoice_identity import confirm_replacement, serialize_name_change_item

    body = _json_body(request)
    try:
        item = InvoiceNameChangeItem.objects.select_related('farmer').get(pk=item_id)
        replacement = ParsedInvoice.objects.get(pk=str(body.get('replacement_invoice_id') or '').strip())
    except InvoiceNameChangeItem.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice-name-change item not found.'}, status=404)
    except (ParsedInvoice.DoesNotExist, ValueError):
        return JsonResponse({'ok': False, 'error': 'Replacement invoice not found.'}, status=404)
    role_error = _portal_role_error(request, 'invoice_identity.manage', item.farmer)
    if role_error:
        return role_error
    replacement_scope = _scoped_invoice_duplicates(ParsedInvoice.objects.filter(pk=replacement.pk), request)
    if not replacement_scope.exists():
        return JsonResponse({'ok': False, 'error': 'This invoice is outside your access.'}, status=403)
    try:
        item = confirm_replacement(
            item, replacement, actor=_portal_sender_from_request(request),
            verification_note=str(body.get('verification_note') or ''),
            expected_revision=body.get('revision'), expected_invoice_revision=body.get('invoice_revision'),
        )
    except ValueError as exc:
        return _invoice_domain_error_response(request, exc)
    return JsonResponse({'ok': True, 'name_change': serialize_name_change_item(item)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_unmatch(request, invoice_id: str):
    """Remove a parsed invoice match and clear farmer invoice fields when appropriate."""
    from core.models import ParsedInvoice
    from core.services.invoice_parser import unmatch_invoice

    body = _json_body(request)
    try:
        invoice = ParsedInvoice.objects.get(pk=invoice_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)

    role_error = _portal_role_error(request, 'invoice.write', invoice.matched_farmer)
    if role_error:
        return role_error

    if invoice.name_change_requests.filter(status__in=['draft', 'awaiting_replacement']).exists():
        role_error = _portal_role_error(request, 'invoice_identity.manage', invoice.matched_farmer)
        if role_error:
            return role_error
    affected_farmer = invoice.matched_farmer
    try:
        invoice = unmatch_invoice(invoice, actor=_portal_sender_from_request(request), note=str(body.get('note') or '').strip(), expected_revision=body.get('revision'))
    except ValueError as exc:
        return _invoice_domain_error_response(request, exc)
    except Exception as exc:
        logger.exception("Manual invoice unmatch failed")
        return JsonResponse({'ok': False, 'error': 'Invoice unmatch failed. Retry or contact an administrator.'}, status=500)

    return JsonResponse({
        'ok': True,
        'invoice': _serialize_parsed_invoice(invoice),
        'publication': _portal_publication_payload(affected_farmer) if affected_farmer else None,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_ignore(request, invoice_id: str):
    """Mark a parsed invoice as ignored with an audit note."""
    from core.models import ParsedInvoice
    from core.services.invoice_parser import ignore_invoice

    body = _json_body(request)
    try:
        invoice = ParsedInvoice.objects.get(pk=invoice_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)

    role_error = _portal_role_error(request, 'invoice.write', invoice.matched_farmer)
    if role_error:
        return role_error

    try:
        invoice = ignore_invoice(invoice, actor=_portal_sender_from_request(request), note=str(body.get('note') or '').strip())
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)
    invoice.batch.refresh_from_db(fields=['metadata'])
    return JsonResponse({
        'ok': True, 'invoice': _serialize_parsed_invoice(invoice),
        'drive_archive_warning': (invoice.batch.metadata or {}).get('drive_archive_error', ''),
        'drive_archived': bool((invoice.batch.metadata or {}).get('ignored_drive_parent')),
        'shared_pdf': invoice.batch.invoices.exclude(status__in=['ignored', 'deleted']).exists(),
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_restore(request, invoice_id: str):
    """Restore an ignored parsed invoice to the unmatched review queue."""
    from core.models import ParsedInvoice
    from core.services.invoice_parser import restore_invoice

    body = _json_body(request)
    try:
        invoice = ParsedInvoice.objects.get(pk=invoice_id)
    except ParsedInvoice.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Invoice not found.'}, status=404)

    role_error = _portal_role_error(request, 'invoice.write', invoice.matched_farmer)
    if role_error:
        return role_error

    if invoice.status == 'deleted':
        return JsonResponse({'ok': False, 'error': 'This duplicate was deleted from review and cannot be restored.'}, status=409)

    invoice = restore_invoice(invoice, actor=_portal_sender_from_request(request), note=str(body.get('note') or '').strip())
    invoice.batch.refresh_from_db(fields=['metadata'])
    return JsonResponse({
        'ok': True, 'invoice': _serialize_parsed_invoice(invoice),
        'drive_archive_warning': (invoice.batch.metadata or {}).get('drive_archive_error', ''),
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_invoice_bulk_action(request):
    """Apply safe review actions to selected invoice records."""
    from core.models import ParsedInvoice
    from core.services.invoice_parser import delete_duplicate_invoice, ignore_invoice, restore_invoice, sync_ignored_invoice_pdf_location

    body = _json_body(request)
    action = str(body.get('action') or '').strip().lower()
    invoice_ids = [str(item).strip() for item in (body.get('invoice_ids') or []) if str(item).strip()]
    note = str(body.get('note') or '').strip()
    if action not in {'ignore', 'restore', 'delete_duplicates', 'delete'}:
        return JsonResponse({'ok': False, 'error': 'Unsupported bulk invoice action.'}, status=400)
    if not invoice_ids:
        return JsonResponse({'ok': False, 'error': 'Select at least one invoice.'}, status=400)

    actor = _portal_sender_from_request(request)
    from core.services.workflow_access import scope_workflow_queryset
    queryset = scope_workflow_queryset(ParsedInvoice.objects.filter(pk__in=invoice_ids),
        getattr(request, 'portal_user', None), 'jawabu_portal', 'portal.invoice.write',
        access=getattr(request, 'portal_access', None), branch_field='matched_farmer__branch',
        product_field='matched_farmer__product__code', group_field='batch__group_configuration__group_id')
    invoices = list(queryset.select_related('batch', 'matched_farmer').order_by('-created_at', '-pk'))
    role_error = _portal_role_error(request, 'invoice.write')
    if role_error:
        return role_error
    for invoice in invoices:
        role_error = _portal_role_error(request, 'invoice.write', invoice.matched_farmer)
        if role_error:
            return role_error
    duplicate_ids = set()
    if action == 'delete_duplicates':
        duplicate_ids = _invoice_duplicate_ids(
            ParsedInvoice.objects.filter(
                pk__in=invoice_ids,
            ),
            request,
        )
    changed = []
    skipped = []
    affected_batch_ids = set()
    for invoice in invoices:
        if action == 'ignore':
            if invoice.status not in {'draft', 'unmatched', 'ambiguous', 'matched'}:
                skipped.append({'id': str(invoice.id), 'reason': 'only invoices in review can be ignored'})
                continue
            try:
                changed.append(ignore_invoice(invoice, actor=actor, note=note or 'Bulk ignored.'))
            except ValueError as exc:
                skipped.append({'id': str(invoice.id), 'reason': str(exc)})
        elif action == 'restore':
            if invoice.status != 'ignored':
                skipped.append({'id': str(invoice.id), 'reason': 'only ignored invoices can be restored'})
                continue
            changed.append(restore_invoice(invoice, actor=actor, note=note or 'Bulk restored.'))
        elif action in {'delete_duplicates', 'delete'}:
            if action == 'delete_duplicates' and invoice.id not in duplicate_ids:
                skipped.append({'id': str(invoice.id), 'reason': 'invoice is not a detected duplicate'})
                continue
            try:
                from core.services.invoice_cleanup import delete_invoice
                changed.append(delete_invoice(invoice, actor=actor,
                    expected_revision=(body.get('revisions') or {}).get(str(invoice.pk)),
                    duplicate_only=action == 'delete_duplicates'))
            except ValueError as exc:
                skipped.append({'id': str(invoice.id), 'reason': str(exc)})

    drive_warnings = []
    drive_archived_count = 0
    shared_pdf_count = 0
    if action in {'delete', 'delete_duplicates'}:
        from core.models import InvoiceUploadBatch
        files = InvoiceUploadBatch.objects.filter(pk__in=[result['batch_id'] for result in changed]).exclude(
            drive_file_id='').values_list('drive_file_id', flat=True)
        shared_pdf_count = InvoiceUploadBatch.objects.filter(drive_file_id__in=files).filter(
            Q(invoices__isnull=False) | Q(payment_receipt_items__isnull=False)).values('drive_file_id').distinct().count()
    for batch_id in affected_batch_ids:
        result = sync_ignored_invoice_pdf_location(batch_id)
        drive_archived_count += int(bool(result.get('archived')))
        shared_pdf_count += int(bool(result.get('shared_pdf')))
        if result.get('error'):
            drive_warnings.append(result['error'])

    found_ids = {str(invoice.id) for invoice in invoices}
    for invoice_id in invoice_ids:
        if invoice_id not in found_ids:
            skipped.append({'id': invoice_id, 'reason': 'not found'})

    return JsonResponse({
        'ok': True,
        'action': action,
        'changed_count': len(changed),
        'deleted_count': len(changed) if action in {'delete_duplicates', 'delete'} else 0,
        'skipped_count': len(skipped),
        'skipped': skipped,
        'invoices': changed[:25] if action in {'delete_duplicates', 'delete'} else [_serialize_parsed_invoice(invoice) for invoice in changed[:25]],
        'drive_warnings': drive_warnings,
        'drive_archived_count': drive_archived_count,
        'shared_pdf_count': shared_pdf_count,
    })


@require_http_methods(["GET"])
def portal_payment_readiness(request, order_number: str):
    """Return readiness status for payment document generation."""
    from core.services.payment_documents import payment_readiness

    access_error = _portal_capability_error(request, 'portal.payment.view') or _portal_order_scope_error(request, order_number, capability='portal.payment.view')
    if access_error:
        return access_error

    return JsonResponse({'ok': True, 'data': payment_readiness(order_number)})


@require_http_methods(["GET"])
def portal_payment_candidates(request):
    """Search authorized cases with readiness, preserving legacy ready-only callers."""
    from core.models import JawabuFarmerMaster
    from core.services.payment_documents import payment_readiness
    from django.db.models import Q

    if request.GET.get('include_all') == '1':
        access_error = _portal_read_access_error(request, capability='portal.payment.prepare')
        if access_error:
            return access_error
        try:
            batch = _portal_payment_batch_queryset(request).filter(pk=request.GET.get('batch_id')).first()
        except (ValueError, ValidationError):
            batch = None
        if not batch:
            return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
        access = getattr(request, 'portal_access', None)
        from core.services.portal_permissions import portal_access_decision
        if access is not None and not portal_access_decision(
            getattr(request, 'portal_user', None), 'portal.payment.prepare', access=access,
            group_configuration=batch.group_configuration, enforce_group_scope=True,
        ).allowed:
            return JsonResponse({'ok': False, 'error': 'Payment batch not found.'}, status=404)
        scope_error = _portal_payment_batch_scope_error(request, batch, capability='portal.payment.prepare')
        if scope_error:
            return scope_error
        from core.services.portal_payment_candidates import payment_candidate_rows
        # Unbound legacy cases follow the existing add_cases group contract.
        queryset = JawabuFarmerMaster.objects.filter(
            Q(group_configuration=batch.group_configuration) | Q(group_configuration__isnull=True)
        )
        from core.services.workflow_access import scope_workflow_queryset
        queryset = scope_workflow_queryset(
            queryset, getattr(request, 'portal_user', None), 'jawabu_portal', 'portal.payment.prepare',
            access=access, branch_field='branch', product_field='product__code',
            group_field='group_configuration__group_id',
        )
        queryset = _apply_portal_search(queryset, params=request.GET).distinct().order_by('customer_name', 'pk')
        start, end, pagination = _pagination_window(request, queryset.count(), page_size=20)
        rows = payment_candidate_rows(list(queryset[start:end]), batch=batch,
                                      pending_reviews=_pending_payment_review_map(request))
        return JsonResponse({'ok': True, 'results': rows, 'pagination': pagination})

    access_error = _portal_read_access_error(request, capability='portal.payment.view')
    if access_error:
        return access_error

    search = request.GET.get('search', '').strip()
    queryset = JawabuFarmerMaster.objects.filter(
        status='active', parsed_invoices__status='matched', parsed_invoices__matched_farmer__isnull=False,
    ).exclude(pipeline_events__action='payment_finalized').distinct().order_by('customer_name')
    queryset = _apply_county_branch_filters(
        queryset, request, capability='portal.payment.view',
    )
    if search:
        queryset = queryset.filter(
            case_search(search)
            | Q(national_id__icontains=search)
            | Q(primary_phone__icontains=search)
            | Q(order_number__icontains=search)
            | Q(invoice_number__icontains=search)
        )
    farmers = list(queryset[:250])
    readiness = payment_readiness(farmer_ids=[str(farmer.id) for farmer in farmers]) if farmers else {'ready': [], 'blocked': []}
    pending_map = _pending_payment_review_map(request)
    from payments.models import PaymentBatch, PaymentBatchCase
    governed_memberships = PaymentBatchCase.objects.filter(
        farmer_id__in=[farmer.id for farmer in farmers], is_active=True,
        batch__status__in=[
            PaymentBatch.STATUS_DRAFT, PaymentBatch.STATUS_IN_REVIEW,
            PaymentBatch.STATUS_REVIEW_COMPLETE, PaymentBatch.STATUS_AWAITING_SCAN,
        ],
    ).select_related('batch')
    governed_map = {str(item.farmer_id): item.batch for item in governed_memberships}
    pending_review = []
    ready = []
    blocked = []
    for item in readiness.get('ready', []):
        governed = governed_map.get(str(item.get('farmer_id')))
        if governed:
            pending_review.append({
                **item,
                'payment_review_document_id': str(governed.current_document_id or ''),
                'payment_review_payment_number': governed.payment_number or 'Draft',
                'payment_review_order_number': governed.get_status_display(),
            })
            continue
        document = pending_map.get(str(item.get('farmer_id')))
        if document:
            item = {
                **item,
                'payment_review_document_id': str(document.id),
                'payment_review_payment_number': document.payment_number,
                'payment_review_order_number': ', '.join(
                    (document.validation_summary or {}).get('order_numbers') or [document.order_number]
                ),
            }
            pending_review.append(item)
        else:
            ready.append(item)
    for item in readiness.get('blocked', []):
        governed = governed_map.get(str(item.get('farmer_id')))
        if governed:
            pending_review.append({
                **item,
                'payment_review_document_id': str(governed.current_document_id or ''),
                'payment_review_payment_number': governed.payment_number or 'Draft',
                'payment_review_order_number': governed.get_status_display(),
            })
            continue
        document = pending_map.get(str(item.get('farmer_id')))
        if document:
            item = {
                **item,
                'payment_review_document_id': str(document.id),
                'payment_review_payment_number': document.payment_number,
                'payment_review_order_number': ', '.join(
                    (document.validation_summary or {}).get('order_numbers') or [document.order_number]
                ),
            }
            pending_review.append(item)
        else:
            blocked.append(item)
    return JsonResponse({
        'ok': True,
        'ready': ready,
        'blocked': blocked,
        'pending_review': pending_review,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_payment_selection(request):
    """Preview or submit an explicitly selected payment batch for review.

    ``final=true`` is retained for client compatibility, but it now creates a
    review snapshot.  Only the Head of Rural approval endpoint can create the
    immutable final payment artifact.
    """
    from core.services.payment_documents import (
        PaymentTemplateError, create_payment_document,
        normalize_payment_number, payment_readiness, serialize_payment_document,
    )
    body = _json_body(request)
    farmer_ids = [str(value) for value in (body.get('farmer_ids') or []) if value]
    final = bool(body.get('final'))
    access_error = _portal_read_access_error(request, capability='portal.payment.prepare')
    if access_error:
        return access_error
    from core.models import JawabuFarmerMaster
    selected_farmers = list(JawabuFarmerMaster.objects.filter(id__in=farmer_ids).only('branch'))
    if len(selected_farmers) != len(set(farmer_ids)):
        return JsonResponse({'ok': False, 'error': 'One or more selected cases was not found.'}, status=404)
    for farmer in selected_farmers:
        access_error = _portal_read_access_error(request, farmer, capability='portal.payment.prepare')
        if access_error:
            return access_error
    try:
        payment_number = normalize_payment_number(body.get('payment_number'))
        if final:
            from core.models import JawabuFarmerMaster
            already_paid = JawabuFarmerMaster.objects.filter(
                id__in=farmer_ids, pipeline_events__action='payment_finalized',
            ).values_list('customer_name', flat=True)
            already_paid = list(already_paid)
            if already_paid:
                raise PaymentTemplateError(
                    'Already finalized in a payment batch: ' + ', '.join(already_paid[:5])
                )
        scope = f'PAYMENT-{payment_number}'
        readiness = payment_readiness(scope, farmer_ids=farmer_ids)
        if final:
            from core.models import PaymentDocument
            selected_set = set(farmer_ids)
            existing_review = next(
                (
                    candidate for candidate in PaymentDocument.objects.filter(
                        order_number=scope,
                        payment_number=payment_number,
                        status='pending_review',
                    ).order_by('-created_at')
                    if set(str(value) for value in (candidate.farmer_ids or [])) == selected_set
                ),
                None,
            )
            if existing_review:
                return JsonResponse({
                    'ok': True,
                    'document': serialize_payment_document(existing_review),
                    'requires_head_rural_review': True,
                    'idempotent_replay': True,
                })
            pending_map = _pending_payment_review_map(request)
            overlap = [pending_map[str(farmer_id)] for farmer_id in farmer_ids if str(farmer_id) in pending_map]
            if overlap:
                numbers = ', '.join(sorted({str(doc.payment_number or doc.order_number) for doc in overlap}))
                raise PaymentTemplateError(
                    f'One or more selected cases is already awaiting Head of Rural payment review ({numbers}). '
                    'Open the Review queue to complete that batch first.'
                )
            document = create_payment_document(
                scope, payment_number, actor=_portal_sender_from_request(request),
                final=False,
                status='pending_review',
                farmer_ids=farmer_ids,
            )
            return JsonResponse({
                'ok': True,
                'document': serialize_payment_document(document),
                'requires_head_rural_review': True,
            })
        # Previewing a payment is deliberately data-only. Generating an Excel
        # workbook here made preview depend on Drive/template availability and
        # triggered the blank-canvas failure in Telegram WebViews.
        return JsonResponse({
            'ok': True,
            'readiness': readiness,
            'workbook_preview': None,
        })
    except PaymentTemplateError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


@require_http_methods(["GET"])
def portal_payment_preview_data(request, order_number: str):
    """Return canonical payment rows for the printable in-app preview."""
    if _portal_payment_review_only(request):
        return JsonResponse({'ok': False, 'error': 'Workbook access requires batch document authority.'}, status=403)
    from core.services.payment_documents import PaymentTemplateError, normalize_payment_number, payment_readiness

    try:
        payment_number = normalize_payment_number(request.GET.get('payment_number'))
    except PaymentTemplateError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    access_error = _portal_capability_error(request, 'portal.payment.view') or _portal_order_scope_error(request, order_number, capability='portal.payment.view')
    if access_error:
        return access_error

    readiness = payment_readiness(order_number)
    rows = [item.get('row') or {} for item in readiness.get('ready', [])]
    from payments.pricing import reconciliation
    amount_keys = ('hb_invoice_amount', 'expected_invoice_amount', 'discount', 'deposit_paid_hbg', 'deposit_paid_jbl', 'loan_amount')
    totals = {}
    for key in amount_keys:
        values = [row.get(key) for row in rows if row.get(key) not in (None, '')]
        totals[key] = str(sum(values)) if values else None
    return JsonResponse({'ok': readiness.get('blocked_count', 0) == 0, 'preview': {
        'order_number': order_number, 'payment_number': payment_number, 'rows': rows, 'totals': totals, 'reconciliation': reconciliation(rows),
        'ready_count': readiness.get('ready_count', 0), 'blocked': readiness.get('blocked', []),
    }, 'workbook_preview': None})


@require_http_methods(['GET'])
def portal_invoice_receipt_item_preview(request, item_id):
    """Preview delivery evidence without borrowing general case-read access."""
    from payments.models import PaymentReceiptItem
    from core.services.compliance_audit import record_sensitive_access
    from core.services.order_approval import GoogleDriveMediaStorage
    access_error = _portal_capability_error(request, 'portal.payment.prepare')
    if access_error:
        return access_error
    item = PaymentReceiptItem.objects.select_related('source_upload', 'invoice', 'farmer', 'receipt_batch__group_configuration').filter(pk=item_id).first()
    from core.services.workflow_access import scope_workflow_queryset
    permitted = scope_workflow_queryset(PaymentReceiptItem.objects.filter(pk=item_id),
        getattr(request, 'portal_user', None), 'jawabu_portal', 'portal.payment.prepare',
        access=getattr(request, 'portal_access', None), branch_field='farmer__branch',
        product_field='farmer__product__code', group_field='receipt_batch__group_configuration__group_id')
    if item is None or not permitted.exists():
        return JsonResponse({'ok': False, 'error': 'Invoice unavailable in your access.'}, status=404)
    if item.farmer_id:
        error = _portal_capability_error(request, 'portal.payment.prepare', farmer=item.farmer)
        if error:
            return error
    batch = item.source_upload
    if not batch.drive_file_id:
        return JsonResponse({'ok': False, 'error': 'The source invoice PDF is unavailable.'}, status=404)
    try:
        record_sensitive_access(workflow='portal', action='portal.receipt_invoice.preview',
            subject_type='invoice_upload_batch', subject_id=str(batch.pk),
            actor=getattr(request, 'portal_user', None), actor_label=_portal_sender_from_request(request),
            request_id=str(getattr(request, 'portal_request_id', '') or uuid.uuid4().hex))
        page_limit = 1
        if item.invoice_id and item.invoice.batch_id == batch.pk:
            from core.services.invoice_processing_limits import MAX_PDF_PAGES
            from core.services.secure_media_preview import PDF_PREVIEW_MAX_PAGES
            raw = item.invoice.raw_payload
            # New single-invoice uploads retain positively identified continuation
            # pages. Legacy collated files must remain limited to this invoice page.
            if (item.invoice.page == 1 and batch.total_parsed == 1
                    and 1 <= batch.total_pages <= MAX_PDF_PAGES
                    and isinstance(raw, dict)
                    and raw.get('page_numbers') == list(range(1, batch.total_pages + 1))):
                page_limit = min(batch.total_pages, PDF_PREVIEW_MAX_PAGES)
        content = _portal_pdf_preview_html(GoogleDriveMediaStorage().download(batch.drive_file_id), batch.original_filename or 'Invoice.pdf',
            start_page=item.invoice.page if item.invoice_id else 1, page_limit=page_limit)
    except Exception:
        logger.exception('Delivery invoice preview failed item_id=%s', item_id)
        return JsonResponse({'ok': False, 'error': 'Could not load this invoice. Please retry.'}, status=503)
    response = HttpResponse(content, content_type='text/html; charset=utf-8')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt
@require_http_methods(['POST'])
def portal_invoice_cleanup(request):
    """Advance bounded, previously authorized file removal; explicit retry is scoped."""
    from core.models import IntegrationOperation
    from core.services.invoice_cleanup import DELETE_OPERATION, attempt_pdf_delete
    from core.services.external_resilience import ExternalOperationError, ExternalCircuitOpen
    access_error = _portal_capability_error(request, 'portal.invoice.write')
    if access_error:
        return access_error
    operations = IntegrationOperation.objects.filter(operation_type=DELETE_OPERATION).exclude(status=IntegrationOperation.STATUS_SUCCEEDED)
    from core.services.workflow_access import scope_workflow_queryset
    operations = scope_workflow_queryset(operations, getattr(request, 'portal_user', None),
        'jawabu_portal', 'portal.invoice.write', access=getattr(request, 'portal_access', None),
        branch_field='metadata__branch', product_field='metadata__product', group_field='metadata__group_id')
    body = _portal_request_data(request)
    if body.get('operation_id'):
        try:
            operations = operations.filter(pk=body['operation_id'])
            if not operations.exists():
                return JsonResponse({'ok': False, 'error': 'This cleanup is completed or outside your Portal access.'}, status=404)
        except (ValueError, ValidationError):
            return JsonResponse({'ok': False, 'error': 'This cleanup is not available.'}, status=404)
    if body.get('retry'):
        # One explicit recovery selection; the legacy aggregate button now
        # opens App status instead of resetting unrelated work in bulk.
        if not body.get('operation_id'):
            return JsonResponse({'ok': False, 'error': 'Choose the file update in Settings → App status.'}, status=400)
        with transaction.atomic():
            operation = operations.select_for_update().first()
            if operation and operation.status == IntegrationOperation.STATUS_DEAD_LETTER:
                from core.services.compliance_audit import record_event
                record_event(workflow='portal', action='portal.invoice_cleanup.retry', category='configuration', origin='human',
                    subject_type='integration_operation', subject_id=str(operation.pk), actor=getattr(request, 'portal_user', None),
                    request_id=_portal_request_id(request), deduplication_key=f'invoice-cleanup-retry:{_portal_request_id(request)}',
                    before_values={'status': operation.status}, after_values={'status': 'retryable_failure'})
                operation.status = IntegrationOperation.STATUS_RETRYABLE
                operation.attempts = 0
                operation.next_retry_at = None
                operation.save(update_fields=['status', 'attempts', 'next_retry_at', 'updated_at'])
    operation = operations.filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=timezone.now())).order_by('created_at').first()
    if operation:
        try:
            attempt_pdf_delete(operation)
        except (ExternalOperationError, ExternalCircuitOpen):
            pass
    if operation:
        operation.refresh_from_db()
    return JsonResponse({'ok': True, 'status': operation.status if operation else 'pending',
        'needs_attention': bool(operation and operation.status == IntegrationOperation.STATUS_DEAD_LETTER),
        'pending_count': operations.exclude(status=IntegrationOperation.STATUS_SUCCEEDED).count()})


@csrf_exempt
@require_http_methods(["POST"])
def portal_payment_document_preview(request, order_number: str):
    """Create a Drive-backed payment workbook preview."""
    from core.services.payment_documents import (
        PaymentTemplateError,
        approve_payment_document,
        create_payment_document,
        payment_readiness,
        serialize_payment_document,
    )

    access_error = _portal_capability_error(request, 'portal.payment.prepare') or _portal_order_scope_error(request, order_number, capability='portal.payment.prepare')
    if access_error:
        return access_error

    try:
        doc = create_payment_document(
            order_number,
            payment_number=_json_body(request).get('payment_number'),
            actor=_portal_sender_from_request(request),
            final=False,
        )
    except PaymentTemplateError as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'readiness': payment_readiness(order_number)}, status=400)
    except Exception as exc:
        logger.exception("Payment preview generation failed for order %s", order_number)
        return JsonResponse({'ok': False, 'error': 'Payment preview could not be stored. Check synchronization status and retry.'}, status=502)
    return JsonResponse({'ok': True, 'document': serialize_payment_document(doc)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_payment_document_finalize(request, order_number: str):
    """Create a Drive-backed payment review snapshot.

    The historical URL is kept so older Mini App clients continue to work,
    but it no longer bypasses Head of Rural approval.
    """
    from core.services.payment_documents import (
        PaymentTemplateError,
        create_payment_document,
        normalize_payment_number,
        payment_readiness,
        serialize_payment_document,
    )

    access_error = _portal_capability_error(request, 'portal.payment.prepare') or _portal_order_scope_error(request, order_number, capability='portal.payment.prepare')
    if access_error:
        return access_error

    body = _json_body(request)
    try:
        payment_number = normalize_payment_number(body.get('payment_number'))
        # The batch detail page can be retried by Telegram/WebView or by a
        # double tap. Reuse the current review snapshot instead of creating a
        # second visible payment card for the same order and payment number.
        from core.models import PaymentDocument
        existing_review = PaymentDocument.objects.filter(
            order_number=order_number,
            payment_number=payment_number,
            status='pending_review',
        ).order_by('-version', '-created_at').first()
        if existing_review:
            return JsonResponse({
                'ok': True,
                'document': serialize_payment_document(existing_review),
                'requires_head_rural_review': True,
                'idempotent_replay': True,
            })
        doc = create_payment_document(
            order_number,
            payment_number=payment_number,
            actor=_portal_sender_from_request(request),
            final=False,
            status='pending_review',
        )
    except PaymentTemplateError as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'readiness': payment_readiness(order_number)}, status=400)
    except Exception as exc:
        logger.exception("Payment review generation failed for order %s", order_number)
        return JsonResponse({'ok': False, 'error': 'Payment review could not be stored. Check synchronization status and retry.'}, status=502)
    return JsonResponse({
        'ok': True,
        'document': serialize_payment_document(doc),
        'requires_head_rural_review': True,
    })


@csrf_exempt
@require_http_methods(["POST"])
def portal_payment_document_approve(request, document_id: str):
    """Approve a payment review and create the true final workbook."""
    generation_error = _portal_capability_error(request, 'portal.payment.generate')
    if generation_error:
        return generation_error
    from core.models import JawabuFarmerMaster, PaymentDocument
    from core.services.payment_documents import (
        PaymentTemplateError,
        approve_payment_document,
        payment_readiness,
        serialize_payment_document,
    )

    try:
        document = PaymentDocument.objects.get(pk=document_id)
    except PaymentDocument.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Payment review not found.'}, status=404)

    farmers = list(JawabuFarmerMaster.objects.filter(id__in=document.farmer_ids or []))
    if len(farmers) != len(set(document.farmer_ids or [])):
        return JsonResponse({'ok': False, 'error': 'The payment review references a missing case.'}, status=409)
    scope_error = _portal_farmers_scope_error(request, farmers, capability='portal.payment.generate')
    if scope_error:
        return scope_error
    for farmer in farmers:
        role_error = _portal_approval_authority_error(request, farmer, 'payment_review')
        if role_error:
            return role_error

    body = _json_body(request)
    comment = str(body.get('call_up_comments') or body.get('decision_comment') or '').strip()
    case_comments = body.get('case_call_up_comments') or {}
    if not isinstance(case_comments, dict):
        return JsonResponse({'ok': False, 'error': 'case_call_up_comments must be an object keyed by case ID.'}, status=400)
    # Keep old clients working when they send one batch comment, but require
    # the current per-case contract whenever the review form submits comments.
    if not case_comments and not comment:
        return JsonResponse({'ok': False, 'error': 'Enter a Head of Rural Call Up Comment for every selected case.'}, status=400)
    try:
        final_document = approve_payment_document(
            str(document.id),
            actor=_portal_sender_from_request(request),
            actor_user=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            call_up_comments=comment,
            case_call_up_comments={str(key): str(value or '').strip() for key, value in case_comments.items()},
        )
    except PaymentTemplateError as exc:
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'readiness': payment_readiness(
                document.order_number,
                farmer_ids=list(document.farmer_ids or []),
            ),
        }, status=400)
    except Exception:
        logger.exception('Payment approval failed for review %s', document_id)
        return JsonResponse({'ok': False, 'error': 'Payment approval could not be completed. Check synchronization status and retry.'}, status=502)
    return JsonResponse({'ok': True, 'document': serialize_payment_document(final_document)})


@csrf_exempt
@require_http_methods(["POST"])
def portal_payment_document_regenerate(request, document_id: str):
    """Create a new payment review snapshot from a saved payment document.

    Regeneration deliberately re-enters the Head-of-Rural review state.  A
    saved final workbook is an audit artifact and must never be overwritten or
    silently treated as an approved replacement.
    """
    from core.models import JawabuFarmerMaster, PaymentDocument
    from core.services.payment_documents import (
        PaymentTemplateError,
        approve_payment_document,
        create_payment_document,
        payment_readiness,
        serialize_payment_document,
    )

    try:
        source = PaymentDocument.objects.get(
            pk=document_id,
            status__in=['pending_review', 'final', 'failed'],
        )
    except PaymentDocument.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Payment document was not found or cannot be regenerated.'}, status=404)

    farmer_ids = [str(value) for value in (source.farmer_ids or []) if value]
    if not farmer_ids:
        # Payment documents created before farmer_ids became part of the
        # snapshot can still be regenerated from their stored preview rows.
        farmer_ids = [
            str((row or {}).get('farmer_id')).strip()
            for row in (source.validation_summary or {}).get('preview_rows', [])
            if (row or {}).get('farmer_id')
        ]
    if not farmer_ids:
        farmer_ids = [
            str(value)
            for value in JawabuFarmerMaster.objects.filter(
                order_number=source.order_number,
                status='active',
            ).values_list('id', flat=True)
        ]
    if not farmer_ids:
        return JsonResponse({
            'ok': False,
            'error': 'The saved payment document has no linked active cases. It cannot be regenerated safely.',
        }, status=409)
    farmers = list(
        JawabuFarmerMaster.objects.filter(id__in=farmer_ids, status='active')
    ) if farmer_ids else []
    if farmer_ids and len(farmers) != len(set(farmer_ids)):
        return JsonResponse({'ok': False, 'error': 'The saved payment document references a missing case.'}, status=409)
    if farmers:
        access_error = _portal_capability_error(request, 'portal.documents.regenerate') or _portal_farmers_scope_error(request, farmers, capability='portal.documents.regenerate')
    else:
        access_error = _portal_order_scope_error(request, source.order_number, capability='portal.documents.regenerate')
    if access_error:
        return access_error

    # A pending review is already the current editable payment snapshot. A
    # repeated regenerate click must replay that document instead of creating
    # another indistinguishable review row/version.
    if source.status == 'pending_review':
        return JsonResponse({
            'ok': True,
            'document': serialize_payment_document(source),
            'regenerated_from_document_id': str(source.id),
            'requires_head_rural_review': True,
            'idempotent_replay': True,
        })

    source_summary = source.validation_summary or {}
    source_artifact_status = str(source_summary.get('artifact_status') or '').strip()
    if source.status == 'failed' and source_artifact_status == 'final':
        review_id = str(source_summary.get('review_document_id') or '').strip()
        if not review_id:
            return JsonResponse({
                'ok': False,
                'error': 'This failed final has no linked payment review. Recreate the payment review before retrying.',
            }, status=409)
        if not _portal_saved_document_in_scope(request, source.order_number, source.farmer_ids, capability='portal.payment.generate'):
            return JsonResponse({'ok': False, 'error': 'This payment workbook is outside your generation scope.'}, status=403)
        role_error = _portal_role_error(request, 'payment.generate')
        if role_error:
            return role_error
        try:
            final_document = approve_payment_document(
                review_id,
                actor=_portal_sender_from_request(request),
                call_up_comments=source.call_up_comments,
                case_call_up_comments=source.case_call_up_comments or {},
            )
        except PaymentTemplateError as exc:
            return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
        except Exception:
            logger.exception('Failed payment final retry failed for %s', document_id)
            return JsonResponse({
                'ok': False,
                'error': 'Payment final retry failed. Check synchronization status and retry.',
            }, status=502)
        return JsonResponse({
            'ok': True,
            'document': serialize_payment_document(final_document),
            'retried_from_document_id': str(source.id),
            'idempotent_replay': False,
        })

    try:
        regenerated = create_payment_document(
            source.order_number,
            payment_number=source.payment_number,
            actor=_portal_sender_from_request(request),
            final=False,
            status=source_artifact_status if source.status == 'failed' and source_artifact_status in {'preview', 'pending_review'} else 'pending_review',
            farmer_ids=farmer_ids or None,
            call_up_comments=source.call_up_comments,
            case_call_up_comments=source.case_call_up_comments or {},
        )
    except PaymentTemplateError as exc:
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'readiness': payment_readiness(
                source.order_number,
                farmer_ids=farmer_ids or None,
            ),
        }, status=400)
    except Exception:
        logger.exception('Payment document regeneration failed for %s', document_id)
        return JsonResponse({
            'ok': False,
            'error': 'Payment document could not be regenerated. Check synchronization status and retry.',
        }, status=502)

    return JsonResponse({
        'ok': True,
        'document': serialize_payment_document(regenerated),
        'regenerated_from_document_id': str(source.id),
        'requires_head_rural_review': True,
    })


@require_http_methods(["GET"])
def portal_document_order_preview(request, document_id):
    """Read-only preview of the exact archived order, independent of batch management."""
    from django.shortcuts import get_object_or_404
    from core.models import RequisitionBatch
    from core.services.compliance_audit import record_sensitive_access

    access_error = _portal_read_access_error(request, capability='portal.documents.view')
    if access_error:
        return access_error
    batch = get_object_or_404(RequisitionBatch, pk=document_id)
    if batch.status == 'preview':
        return JsonResponse({'ok': False, 'error': 'This order is not in the document archive.'}, status=404)
    if not _portal_saved_document_in_scope(
        request, batch.order_number, batch.farmer_ids, capability='portal.documents.view',
    ):
        return JsonResponse({'ok': False, 'error': 'You do not have access to this order.'}, status=403)
    farmers = _farmers_for_batch(batch.order_number, batch.farmer_ids or None)
    access_error = _portal_farmers_scope_error(request, farmers, capability='portal.documents.view')
    if access_error:
        return access_error
    record_sensitive_access(
        workflow='portal', action='portal.document_order.preview',
        subject_type='requisition_batch', subject_id=str(batch.pk),
        actor=getattr(request, 'portal_user', None),
        actor_label=_portal_sender_from_request(request),
        request_id=_portal_request_id(request),
        metadata={'order_number': batch.order_number},
    )
    return JsonResponse({'ok': True, 'batch': {
        'id': str(batch.pk),
        'order_number': batch.order_number,
        'fulfillment_partner': getattr(batch, 'fulfillment_partner', 'HB') or 'HB',
        'requisition_date': batch.requisition_date.isoformat() if batch.requisition_date else None,
        'farmer_count': len(farmers),
        'farmers': [{
            'customer_name': display_name(farmer.customer_name),
            'primary_phone': farmer.primary_phone,
            'national_id': farmer.national_id,
            'credit_decision': farmer.credit_decision,
            'final_decision_comment': farmer.final_decision_comment,
            'county': farmer.county,
            'sub_county': farmer.sub_county,
            'village': farmer.village,
            'deposit_paid_hbg': str(farmer.deposit_paid_hbg) if farmer.deposit_paid_hbg is not None else '',
            'actual_receipts': str(farmer.actual_receipts) if farmer.actual_receipts is not None else '',
            'lead_source': farmer.lead_source,
            'hb_sales_person': display_name(farmer.hb_sales_person),
        } for farmer in farmers],
    }})


@require_http_methods(["GET"])
def portal_document_history(request):
    """List generated order documents and payment review/final artifacts."""
    from core.models import PaymentDocument, RequisitionBatch
    from core.services.document_signoffs import (
        can_approve_physical_signoff,
        document_signoff_summary,
    )

    access_error = _portal_read_access_error(request, capability='portal.documents.view')
    if access_error:
        return access_error

    kind = request.GET.get('kind', 'orders')
    from core.services.compliance_audit import record_sensitive_access
    record_sensitive_access(
        workflow='portal',
        action='portal.document_history.view',
        subject_type='document_history',
        subject_id=str(kind),
        actor=getattr(request, 'portal_user', None),
        actor_label=_portal_sender_from_request(request),
        request_id=_portal_request_id(request),
        metadata={'kind': kind},
    )
    can_sign_requisition = can_approve_physical_signoff(
        getattr(request, 'portal_user', None),
        getattr(request, 'portal_access', None),
        'requisition',
    )
    can_sign_payment = can_approve_physical_signoff(
        getattr(request, 'portal_user', None),
        getattr(request, 'portal_access', None),
        'payment',
    )
    if kind == 'payments':
        # Keep pending review snapshots visible to Head of Rural.  Final
        # history and review work are one payment register, but their status
        # remains explicit so a draft can never be mistaken for a final.
        documents = PaymentDocument.objects.filter(
            status__in=['pending_review', 'final', 'awaiting_scan', 'completed', 'failed'],
        ).order_by('-created_at')[:100]
        return JsonResponse({'ok': True, 'kind': kind, 'documents': [
            {
                'id': str(doc.id),
                'order_number': ', '.join((doc.validation_summary or {}).get('order_numbers') or [doc.order_number]),
                'status': doc.status,
                'version': doc.version,
                'filename': doc.filename,
                'payment_number': doc.payment_number, 'row_count': doc.row_count,
                'download_url': _payment_document_download_url(request, doc),
                'generated_by': doc.finalized_by or doc.generated_by,
                # For a final document, finalized_at is set after the final
                # workbook upload. A review's updated_at is set after its
                # workbook upload, so it is more accurate than created_at
                # (which is reserved before the Drive call).
                'generated_at': (doc.finalized_at or doc.updated_at or doc.created_at).isoformat(),
                'workbook_generated_at': (doc.finalized_at or doc.updated_at or doc.created_at).isoformat(),
                'drive_url': doc.drive_url,
                'sync_status': (
                    'retryable_failure' if doc.error else 'succeeded' if doc.drive_url else 'pending'
                ),
                'sync_error': doc.error or '',
                'sync_attempts': getattr(doc, 'drive_sync_attempts', 0) or 0,
                'next_retry_at': doc.drive_next_retry_at.isoformat() if getattr(doc, 'drive_next_retry_at', None) else None,
                'farmer_ids': [str(value) for value in (doc.farmer_ids or [])],
                'physical_signoff': document_signoff_summary(
                    'payment', doc, can_upload=can_sign_payment,
                ),
            }
            for doc in documents
            if _portal_saved_document_in_scope(request, doc.order_number, doc.farmer_ids, capability='portal.documents.view')
        ]})
    from requisitions.services import has_signed_scan
    partner = (request.GET.get('partner') or '').strip().upper()
    if partner and partner not in {'HB', 'ECOCONSERVE'}:
        return JsonResponse({'ok': False, 'error': 'Choose HB or Eco-conserve.'}, status=400)
    documents_query = RequisitionBatch.objects.exclude(status='preview')
    if partner:
        documents_query = documents_query.filter(fulfillment_partner=partner)
    documents = documents_query.order_by('-updated_at')[:100]
    return JsonResponse({'ok': True, 'kind': 'orders', 'documents': [
        {
            'id': str(doc.id), 'order_number': doc.order_number,
            'status': doc.status, 'scan_retained': has_signed_scan(doc),
            'fulfillment_partner': getattr(doc, 'fulfillment_partner', 'HB') or 'HB',
            'version': getattr(doc, 'version', 0) or 0,
            'filename': doc.filename,
            'preview_version': getattr(doc, 'preview_version', 0) or 0,
            'preview_filename': getattr(doc, 'preview_filename', '') or '',
            'row_count': doc.farmer_count, 'generated_by': doc.generated_by,
            'generated_at': doc.updated_at.isoformat(),
            'drive_url': doc.drive_url,
            'requisition_date': doc.requisition_date.isoformat() if doc.requisition_date else None,
            'workbook_generated_at': doc.updated_at.isoformat(),
            'farmer_ids': [str(value) for value in (doc.farmer_ids or [])],
            'sync_status': _artifact_sync_status(doc.drive_url, doc.drive_upload_error),
            'sync_error': doc.drive_upload_error or '',
            'physical_signoff': document_signoff_summary(
                'requisition', doc, can_upload=can_sign_requisition,
            ),
        }
        for doc in documents
        if _portal_saved_document_in_scope(request, doc.order_number, doc.farmer_ids, capability='portal.documents.view')
    ]})


def _portal_document_signoff_document(request, document_type: str, document_id: str):
    """Resolve an artifact and apply the normal document/scope guard first."""
    from django.shortcuts import get_object_or_404
    from core.models import PaymentDocument, RequisitionBatch

    if document_type == 'requisition':
        document = get_object_or_404(RequisitionBatch, pk=document_id)
        farmer_ids = document.farmer_ids
        order_number = document.order_number
    elif document_type == 'payment':
        document = get_object_or_404(PaymentDocument, pk=document_id)
        farmer_ids = document.farmer_ids
        order_number = document.order_number
    else:
        return None, JsonResponse({'ok': False, 'error': 'Unsupported document type.'}, status=404)
    if _portal_capability_error(request, 'portal.documents.sign') or not _portal_saved_document_in_scope(request, order_number, farmer_ids, capability='portal.documents.sign'):
        return None, JsonResponse({'ok': False, 'error': 'You do not have access to sign this document.'}, status=403)
    return document, None


@require_http_methods(['GET'])
def portal_document_physical_signoff_preview(request, signoff_id: str):
    from django.http import HttpResponse
    from django.shortcuts import get_object_or_404
    from core.models import DocumentPhysicalSignoff
    from core.services.compliance_audit import record_sensitive_access
    denied = _portal_read_access_error(request, capability='portal.documents.view')
    if denied:
        return denied
    signoff = get_object_or_404(DocumentPhysicalSignoff, pk=signoff_id)
    document = signoff.requisition_batch or signoff.payment_document
    if not _portal_saved_document_in_scope(request, document.order_number, document.farmer_ids, capability='portal.documents.view'):
        return JsonResponse({'ok': False, 'error': 'This signed scan is outside your access.'}, status=403)
    content = bytes(signoff.scan_file_content or b'')
    if not content:
        return JsonResponse({'ok': False, 'error': 'The signed scan is unavailable.'}, status=404)
    record_sensitive_access(workflow='portal', action='portal.document_signoff.preview', subject_type='document_physical_signoff', subject_id=str(signoff.pk), actor=getattr(request, 'portal_user', None), actor_label=_portal_sender_from_request(request), request_id=_portal_request_id(request))
    return _signed_scan_response(content, signoff.scan_content_type, signoff.scan_filename)


@csrf_exempt
@require_http_methods(["POST"])
def portal_document_physical_signoff_upload(request, document_type: str, document_id: str):
    """Upload one externally signed/stamped scan for a retained workbook."""
    from core.services.document_signoffs import PhysicalSignoffError, submit_physical_signoff, serialize_physical_signoff

    _document, access_error = _portal_document_signoff_document(request, document_type, document_id)
    if access_error:
        return access_error
    if str(request.POST.get('attested_complete') or '').casefold() not in {'1', 'true', 'yes', 'on'}:
        return JsonResponse({
            'ok': False,
            'code': 'document_signoff_attestation_required',
            'error': 'Confirm that the scan is complete, signed, stamped, readable, and matches this exact document version.',
        }, status=400)
    try:
        signoff, replayed = submit_physical_signoff(
            document_type=document_type,
            document_id=document_id,
            uploaded_file=request.FILES.get('signed_scan'),
            actor=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
            request_id=_portal_request_id(request),
            replaces_signoff_id=str(request.POST.get('replaces_signoff_id') or ''),
            expected_version=request.POST.get('expected_version', ''),
            expected_source_checksum=str(request.POST.get('expected_source_checksum') or ''),
        )
    except PhysicalSignoffError as exc:
        changed = getattr(exc, 'code', '') == 'source_changed'
        return JsonResponse({'ok': False, 'code': 'document_signoff_source_changed' if changed else 'document_signoff_invalid', 'error': '; '.join(exc.messages)}, status=409 if changed else 400)
    except Exception:
        logger.exception('Physical sign-off submission failed: document_type=%s document_id=%s', document_type, document_id)
        return JsonResponse({'ok': False, 'error': 'The signed scan could not be stored. Retry without changing the document version.'}, status=502)
    payload = serialize_physical_signoff(
        signoff,
        document_type=document_type,
        source_available=True,
        can_upload=True,
    )
    retryable = signoff.status in {'upload_pending', 'upload_failed'}
    return JsonResponse({
        'ok': signoff.status == 'signed_approved',
        'pending_retry': retryable,
        'idempotent_replay': replayed,
        'signoff': payload,
        **({'code': 'document_signoff_upload_pending', 'message': 'Signed scan retained. Finish its Drive upload before this document can be accepted.'} if retryable else {}),
    }, status=202 if retryable else 200)


@csrf_exempt
@require_http_methods(["POST"])
def portal_document_physical_signoff_retry(request, signoff_id: str):
    """Finish a pending/failed Drive upload without accepting a second scan."""
    from core.models import DocumentPhysicalSignoff
    from core.services.document_signoffs import (
        PhysicalSignoffError,
        retry_physical_signoff,
        serialize_physical_signoff,
    )

    try:
        existing = DocumentPhysicalSignoff.objects.select_related('requisition_batch', 'payment_document').get(pk=signoff_id)
    except DocumentPhysicalSignoff.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'Signed-scan record not found.'}, status=404)
    document = existing.requisition_batch or existing.payment_document
    if _portal_capability_error(request, 'portal.documents.sign') or not _portal_saved_document_in_scope(
        request,
        getattr(document, 'order_number', ''),
        getattr(document, 'farmer_ids', []),
        capability='portal.documents.sign',
    ):
        return JsonResponse({'ok': False, 'error': 'You do not have access to retry this signed scan.'}, status=403)
    try:
        signoff = retry_physical_signoff(
            signoff_id=signoff_id,
            actor=getattr(request, 'portal_user', None),
            access=getattr(request, 'portal_access', None),
        )
    except PhysicalSignoffError as exc:
        return JsonResponse({'ok': False, 'code': 'document_signoff_invalid', 'error': '; '.join(exc.messages)}, status=400)
    except Exception:
        logger.exception('Physical sign-off retry failed: signoff=%s', signoff_id)
        return JsonResponse({'ok': False, 'error': 'The signed-scan upload could not be retried.'}, status=502)
    retryable = signoff.status in {'upload_pending', 'upload_failed'}
    return JsonResponse({
        'ok': signoff.status == 'signed_approved',
        'pending_retry': retryable,
        'signoff': serialize_physical_signoff(signoff, document_type=signoff.document_type, source_available=True, can_upload=True),
        **({'code': 'document_signoff_upload_pending', 'message': 'Signed scan retained. Drive is still unavailable; retry its upload.'} if retryable else {}),
    }, status=202 if retryable else 200)


@require_http_methods(["GET"])
def portal_payment_document_detail(request, document_id: str):
    """Return the printable snapshot for a payment review or final artifact."""
    from django.shortcuts import get_object_or_404
    from core.models import PaymentDocument
    from core.services.payment_documents import payment_readiness, serialize_payment_document

    doc = get_object_or_404(
        PaymentDocument,
        pk=document_id,
        status__in=['pending_review', 'final', 'awaiting_scan', 'completed', 'failed'],
    )
    if _portal_capability_error(request, 'portal.documents.view') or not _portal_saved_document_in_scope(request, doc.order_number, doc.farmer_ids, capability='portal.documents.view'):
        return JsonResponse({'ok': False, 'error': 'You do not have access to this payment document.'}, status=403)
    from core.services.compliance_audit import record_sensitive_access
    record_sensitive_access(
        workflow='portal',
        action='portal.payment_document.view',
        subject_type='payment_document',
        subject_id=str(doc.pk),
        actor=getattr(request, 'portal_user', None),
        actor_label=_portal_sender_from_request(request),
        request_id=_portal_request_id(request),
        metadata={'order_number': doc.order_number, 'payment_number': doc.payment_number, 'version': doc.version},
    )
    summary = doc.validation_summary or {}
    rows = summary.get('preview_rows')
    if rows is None:  # Compatibility for final documents generated before snapshots existed.
        rows = [item['row'] for item in payment_readiness(doc.order_number).get('ready', [])]
    rows = list(rows or [])
    if doc.status == 'pending_review':
        # Pending snapshots created before the payment/order comment split may
        # have copied the order comment into row-level ``call_up_comments``.
        # Never expose that value as a payment COL; only the per-case map is a
        # valid HOR payment comment.
        case_comments = {str(key): str(value or '').strip() for key, value in (doc.case_call_up_comments or {}).items()}
        farmer_ids = [str(value) for value in (doc.farmer_ids or [])]
        sanitized_rows = []
        for index, row in enumerate(rows):
            clean_row = dict(row or {})
            farmer_id = str(clean_row.get('farmer_id') or (farmer_ids[index] if index < len(farmer_ids) else '')).strip()
            if farmer_id:
                clean_row['farmer_id'] = farmer_id
            clean_row['call_up_comments'] = case_comments.get(farmer_id, '')
            sanitized_rows.append(clean_row)
        rows = sanitized_rows
    amount_keys = ('hb_invoice_amount', 'discount', 'deposit_paid_hbg', 'deposit_paid_jbl')
    totals = {}
    for key in amount_keys:
        values = [row.get(key) for row in rows if row.get(key) not in (None, '')]
        from decimal import Decimal
        totals[key] = str(sum(Decimal(str(value)) for value in values)) if values else None
    return JsonResponse({'ok': True, 'document': serialize_payment_document(doc), 'preview': {
        'order_number': ', '.join(summary.get('order_numbers') or [doc.order_number]),
        'payment_number': doc.payment_number,
        'ready_count': len(rows), 'rows': rows, 'totals': totals,
    }, 'workbook_preview': None})
