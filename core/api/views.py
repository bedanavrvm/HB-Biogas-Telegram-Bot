"""
API Views for the biogas telegram bot.

Endpoints:
- POST /api/webhook/telegram/  - Receive Telegram webhook
- POST /api/process/messages/  - Manual batch processing
- POST /api/resync/unsynced/   - Resync unsynced messages
- GET  /api/health/            - Health check

KEY FIXES (v2):
- process_messages() now passes group_id (from the request body or
  settings.DEFAULT_GROUP_ID fallback) to _process_single_message().
  Previously group_id was always None, which caused an immediate error
  return from _process_single_message().
- _send_telegram_reply() no longer leaks internal group IDs or sheet IDs
  in error messages sent back to the Telegram chat.
- _process_telegram_message() logs at DEBUG for unrecognised update types
  instead of silently discarding context.
"""
import logging
import io
from datetime import datetime, timezone as dt_timezone
from django.utils import timezone
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core.services.miniapp_requests import miniapp_idempotency_boundary
from django.conf import settings
from django.db import DatabaseError, connection
import hmac
import hashlib
import json
import re
import requests
import uuid
import zipfile
from functools import wraps

from .validators import (
    validate_request_size,
    validate_message_fields,
    validate_webhook_payload,
    validate_batch_messages,
    ValidationError,
    error_response,
    success_response,
    partial_response,
)

logger = logging.getLogger(__name__)


@require_http_methods(["GET"])
def staff_telegram_activation_page(request):
    """Minimal Telegram Web App surface for first staff identity binding."""
    return render(request, 'staff_telegram_activation.html')


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_idempotency_boundary
def staff_telegram_activation_submit(request):
    """Bind an enrolled staff identity with signed initData and one-time proof."""
    from core.services.telegram_identity import (
        TelegramAuthenticationError,
        resolve_or_bind_telegram_user,
        validate_telegram_init_data,
    )
    from core.services.request_throttling import consume_identity, consume_ip

    limit = int(getattr(settings, 'STAFF_ACTIVATION_RATE_LIMIT', 10))
    network = consume_ip(request, scope='staff_activation:network', limit=limit)
    if not network.allowed:
        response = JsonResponse({
            'ok': False,
            'message': 'Too many activation attempts. Wait a short while and try again.',
            'code': 'retry_later',
        }, status=429)
        response['Retry-After'] = str(network.retry_after)
        return response

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'message': 'Enter the activation code again.'}, status=400)
    try:
        _, identity = validate_telegram_init_data(str(payload.get('init_data') or ''))
    except TelegramAuthenticationError:
        return JsonResponse({
            'ok': False,
            'message': 'Open this activation page inside Telegram and try again.',
        }, status=403)
    actor = consume_identity(
        scope='staff_activation:telegram', kind='telegram_user',
        value=identity.telegram_id, limit=limit,
    )
    if not actor.allowed:
        response = JsonResponse({
            'ok': False,
            'message': 'Too many activation attempts. Wait a short while and try again.',
            'code': 'retry_later',
        }, status=429)
        response['Retry-After'] = str(actor.retry_after)
        return response
    user = resolve_or_bind_telegram_user(
        identity, activation_code=str(payload.get('activation_code') or ''),
    )
    if user is None:
        return JsonResponse({
            'ok': False,
            'message': 'The username or activation code did not match. Ask the administrator for a new code.',
        }, status=403)
    from core.services.staff_telegram_onboarding import complete_staff_telegram_onboarding

    onboarding_result = complete_staff_telegram_onboarding(user=user)
    return JsonResponse({'ok': True, 'message': onboarding_result['message']})


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["GET"])
def health_check(request):
    """Returns system status and version."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except DatabaseError:
        logger.exception('Health check database probe failed')
        return error_response(
            'Service is unavailable.',
            'DATABASE_UNAVAILABLE',
            status_code=503,
        )

    from core.services.durable_jobs import durable_job_health
    return success_response(
        data={
            'service': getattr(settings, 'APP_DISPLAY_NAME', 'Telegram Workflow Bot'),
            'version': getattr(settings, 'APP_RELEASE', '') or '1.0.0',
            'timestamp': timezone.now().isoformat(),
            'database': 'connected',
            'background_jobs': durable_job_health(),
        },
        message='Service is healthy',
    )


@csrf_exempt
@require_http_methods(["GET"])
def readiness_check(request):
    """Protected stored-state readiness; it never probes external services."""
    if not _authorize_manual_request(request):
        if response := _manual_auth_failure_response(request):
            return response
        return error_response('Authentication is required.', 'AUTH_REQUIRED', status_code=403)
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        from django.db.migrations.executor import MigrationExecutor
        migration_plan = MigrationExecutor(connection).migration_plan(
            MigrationExecutor(connection).loader.graph.leaf_nodes(),
        )
        from core.services.external_resilience import integration_readiness
        from core.services.durable_jobs import durable_job_health
        return success_response(
            data={
                'database': 'connected',
                'migrations': 'current' if not migration_plan else 'pending',
                'integration_operations': integration_readiness(),
                'background_jobs': durable_job_health(),
                'outbound_probes_performed': False,
            },
            message='Service readiness was evaluated from local state.',
        )
    except DatabaseError:
        logger.exception('Readiness database probe failed')
        return error_response('Service is unavailable.', 'DATABASE_UNAVAILABLE', status_code=503)



@require_http_methods(["GET"])
def tat_tracker_app(request):
    """Render the TAT Tracker Telegram Mini App."""
    from core.services.tat_tracker import decode_tat_start_param
    raw_start = request.GET.get('tgWebAppStartParam') or request.GET.get('startapp') or ''
    task_token = str(raw_start or '').strip() if str(raw_start or '').startswith('tt_') else ''
    start_payload = {} if task_token else decode_tat_start_param(raw_start)
    group_id = request.GET.get('group_id') or start_payload.get('group_id', '')
    token = request.GET.get('token') or start_payload.get('token', '')
    return render(request, 'tat_tracker/app.html', {
        'group_id': group_id, 'token': token, 'task_token': task_token,
        # This is an environment-level workflow switch, not a per-case
        # preference. Do not send its UI shell at all when mailbox-backed
        # credit assessment is disabled.
        'credit_assessment_enabled': bool(
            getattr(settings, 'CREDIT_ASSESSMENT_GMAIL_ENABLED', False)
        ),
    })


def _tat_json_body(request) -> dict:
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _tat_payload(request) -> dict:
    if request.content_type.startswith('application/x-www-form-urlencoded') or request.content_type.startswith('multipart/'):
        return request.POST.dict()
    return _tat_json_body(request)


def _bind_miniapp_write_request(request, payload: dict):
    """Apply the shared retry-key policy before a Mini App write service."""
    from core.services.miniapp_requests import (
        bind_miniapp_request_identity,
        idempotency_error_response,
    )
    try:
        bind_miniapp_request_identity(request, payload)
    except ValueError as exc:
        return idempotency_error_response(exc, request)
    return None


def _workflow_mode_version(payload: dict):
    """Parse the optimistic mode token without allowing malformed values to become 500s."""
    raw_value = payload.get('workflow_mode_version')
    if raw_value in (None, ''):
        return None
    try:
        version = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise ValueError('Workflow mode version must be a whole number.') from exc
    if version < 1:
        raise ValueError('Workflow mode version must be a positive whole number.')
    return version


def miniapp_write_response(view_func):
    """Return the shared keyed/legacy-client response marker for Mini Apps."""
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        from core.services.miniapp_requests import (
            attach_miniapp_request_metadata,
            bind_miniapp_write_request,
            idempotency_error_response,
        )
        from core.services.miniapp_messages import normalize_miniapp_response, unexpected_miniapp_error
        try:
            bind_miniapp_write_request(request)
        except ValueError as exc:
            response = idempotency_error_response(exc, request)
        else:
            try:
                response = view_func(request, *args, **kwargs)
            except Exception as exc:
                response = unexpected_miniapp_error(request, exc, workflow="miniapp")
        response = attach_miniapp_request_metadata(request, response)
        return normalize_miniapp_response(request, response, workflow="miniapp")
    return wrapped


def _miniapp_draft_payload(request) -> dict:
    """Read the small JSON-only draft contract without accepting uploads."""
    if request.method == 'GET':
        return request.GET.dict()
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _miniapp_draft_user(init_data: str):
    """Resolve a canonical active User for per-user recovery drafts."""
    from core.services.telegram_identity import (
        TelegramAuthenticationError,
        resolve_or_bind_telegram_user,
        validate_telegram_init_data,
    )

    try:
        _, identity = validate_telegram_init_data(init_data)
    except TelegramAuthenticationError as exc:
        return None, str(exc)
    user = resolve_or_bind_telegram_user(identity)
    if not user:
        return None, 'Your Telegram account is not enrolled for staff Mini Apps.'
    return user, ''


def _miniapp_draft_context(workflow: str, context_key: str, payload: dict, request=None):
    """Authorize a recovery draft against the same scoped link/action as its form.

    FCA and FarmUp review links use signed, batch-specific tokens.  Those
    tokens remain the workflow authorization boundary while verified Telegram
    identity gives the draft its per-user ownership.
    """
    init_data = str(
        payload.get('init_data')
        or payload.get('_header_init_data')
        or ''
    ).strip()
    user, error = _miniapp_draft_user(init_data)
    if not user:
        return None, error

    token = str(payload.get('token') or payload.get('form_token') or '').strip()
    if workflow == 'tat_create':
        _, group_config, _, actor, response = _tat_context({
            'group_id': context_key, 'init_data': init_data, 'token': token,
        })
        if response or actor.get('_canonical_user') != user:
            return None, 'Your TAT access does not cover this group.'
        if not _tat_has_capability(actor, 'tat.case.create', group_config):
            return None, 'Your assigned TAT role cannot create cases.'
        return user, ''
    if workflow == 'complaint_create' and request is not None:
        from core.api.complaint_case_views import _context, _capability_error
        group_config, actor, response = _context(request, {'group_id': context_key, 'init_data': init_data})
        if response or actor.user != user:
            return None, 'Your complaint access does not cover this group.'
        if _capability_error(actor, 'complaint.case.create', group_config):
            return None, 'Your assigned complaint role cannot create cases.'
        return user, ''
    if workflow == 'spin_request':
        group_id, group_config, auth_payload, response = _spin_webapp_context(
            {'group_id': context_key, 'init_data': init_data},
            allow_form_token=False,
        )
        if response:
            try:
                message = json.loads(response.content.decode('utf-8')).get('message')
            except (AttributeError, UnicodeDecodeError, json.JSONDecodeError):
                message = ''
            return None, message or 'SPIN access is unavailable.'
        if not _spin_user_has_capability(auth_payload, 'spin.request.create', group_config=group_config):
            return None, 'Your assigned SPIN role cannot create requests.'
        return user, ''
    if workflow == 'fca_review':
        from core.services.fca import validate_fcaup_review_token
        valid, error = validate_fcaup_review_token(context_key, token)
    elif workflow in {'farmup_review', 'system_export_review'}:
        from core.services.jawabu_master import validate_farmup_review_token
        valid, error = validate_farmup_review_token(context_key, token)
    else:
        return None, 'Unsupported draft workflow.'
    return (user, '') if valid else (None, error or 'This review link is not authorized.')


@csrf_exempt  # Verified Telegram initData and the scoped review token authenticate this API.
@require_http_methods(['GET', 'POST', 'DELETE'])
@miniapp_write_response
def miniapp_draft(request, workflow: str, context_key: str):
    """Load, save, or clear a short-lived field-only Mini App draft."""
    payload = _miniapp_draft_payload(request)
    payload['_header_init_data'] = request.headers.get('X-Telegram-Init-Data', '')
    if not payload.get('token'):
        payload['token'] = request.headers.get('X-MiniApp-Context-Token', '')
    user, error = _miniapp_draft_context(str(workflow), str(context_key), payload, request=request)
    if not user:
        return JsonResponse({'ok': False, 'error': error}, status=403)

    from core.services.miniapp_drafts import (
        MiniAppDraftConflict,
        MiniAppDraftError,
        delete_draft,
        get_draft,
        save_draft,
    )

    if request.method == 'GET':
        draft = get_draft(user=user, workflow=workflow, context_key=context_key)
        return JsonResponse({
            'ok': True,
            'draft': None if not draft else {
                'payload': draft.payload,
                'revision': draft.revision,
                'updated_at': draft.updated_at.isoformat(),
                'expires_at': draft.expires_at.isoformat(),
            },
        })
    if request.method == 'DELETE':
        delete_draft(user=user, workflow=workflow, context_key=context_key)
        return JsonResponse({'ok': True})

    if workflow in {'complaint_create', 'tat_create'}:
        allowed = {
            'complaint_create': {'client_name', 'customer_phone', 'secondary_phone', 'customer_id', 'branch_region', 'county', 'sub_county', 'village', 'complaint_description', 'complaint_category', 'portal_source_key', 'portal_source_label', 'master_data_biodata', 'assigned_to_id', 'routing_branch', 'repeat_of', 'repeat_reference', 'latitude', 'longitude', 'location_source'},
            'tat_create': {'client_name', 'national_id', 'primary_phone', 'product_key', 'branch', 'bro_user_id', 'amount', 'product_configuration'},
        }[workflow]
        fields = payload.get('payload')
        if not isinstance(fields, dict) or set(fields) - allowed or any(not isinstance(value, str) or len(value) > 5000 for value in fields.values()):
            return JsonResponse({'ok': False, 'error': 'Only supported form fields can be saved in this draft.'}, status=400)

    try:
        expected_revision = payload.get('revision')
        expected_revision = int(expected_revision) if expected_revision not in (None, '') else None
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'Draft revision is invalid.'}, status=400)
    try:
        draft = save_draft(
            user=user,
            workflow=workflow,
            context_key=context_key,
            payload=payload.get('payload'),
            expected_revision=expected_revision,
        )
    except MiniAppDraftConflict as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'conflict': True}, status=409)
    except MiniAppDraftError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({
        'ok': True,
        'draft': {
            'revision': draft.revision,
            'updated_at': draft.updated_at.isoformat(),
            'expires_at': draft.expires_at.isoformat(),
        },
    })


def _tat_context(payload: dict):
    from core.services.group_config import GroupRegistry
    from core.services.tat_tracker import is_tat_tracker_workflow, staff_user_for_payload, validate_tat_form_token, validate_tat_telegram_webapp_init_data
    group_id = str(payload.get('group_id') or '').strip()
    token = str(payload.get('token') or '').strip()
    init_data = str(payload.get('init_data') or '').strip()
    auth_valid, auth_error, user_payload = validate_tat_telegram_webapp_init_data(init_data)
    if not auth_valid and not token:
        return '', None, {}, {}, JsonResponse({'ok': False, 'error': auth_error}, status=403)
    if token:
        token_valid, token_error = validate_tat_form_token(token, group_id)
        if not token_valid:
            return group_id, None, {}, {}, JsonResponse({'ok': False, 'error': token_error}, status=403)
    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not group_config or not is_tat_tracker_workflow(group_config):
        return group_id, None, {}, {}, JsonResponse({'ok': False, 'error': 'TAT Tracker is not configured for this group.'}, status=403)
    user = staff_user_for_payload(group_config, user_payload)
    if not user.get('authorized'):
        canonical_user = user.get('_canonical_user')
        if canonical_user is None:
            code = 'tat_identity_not_bound'
            message = 'This Telegram account is not bound to an active JBL staff account. Complete staff activation or contact your administrator.'
        else:
            from core.services.telegram_identity import user_access
            unscoped = user_access(canonical_user, 'tat_tracker')
            if unscoped.get('authorized'):
                code = 'tat_group_scope_mismatch'
                message = 'Your TAT access does not cover this Telegram group. Ask your administrator to review the grant group scope.'
            else:
                code = 'tat_access_missing'
                message = 'Your staff account does not have an active TAT Tracker grant. Ask your administrator to review your access.'
        return group_id, group_config, user_payload, user, JsonResponse({
            'ok': False, 'code': code, 'message': message,
        }, status=403)
    return group_id, group_config, user_payload, user, None


def _tat_capability_error(user: dict, capability: str, group_config):
    """Return a consistent fail-closed response for the TAT role matrix."""
    allowed = capability in set(user.get('capabilities') or [])
    if user.get('_canonical_user') is not None and user.get('_access') is not None:
        from core.services.workflow_access import workflow_access_decision
        allowed = workflow_access_decision(
            user.get('_canonical_user'), 'tat_tracker', capability,
            access=user.get('_access'), group_configuration=group_config,
        ).allowed
    if not allowed:
        return JsonResponse({
            'ok': False,
            'code': 'permission_denied',
            'message': 'Your assigned TAT role does not permit this action. Ask your administrator to review your access.',
        }, status=403)
    user_id = user.get('user_id')
    if user_id:
        from django.contrib.auth import get_user_model
        from core.services.access_control import record_capability_usage
        record_capability_usage(get_user_model().objects.filter(pk=user_id).first(), 'tat_tracker', capability)
    return None


def _tat_has_capability(user: dict, capability: str, group_config) -> bool:
    allowed = capability in set(user.get('capabilities') or [])
    if user.get('_canonical_user') is not None and user.get('_access') is not None:
        from core.services.workflow_access import workflow_access_decision
        allowed = workflow_access_decision(
            user.get('_canonical_user'), 'tat_tracker', capability,
            access=user.get('_access'), group_configuration=group_config,
        ).allowed
    return bool(allowed)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_bootstrap(request):
    payload = _tat_json_body(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import bootstrap
    from core.services.access_control import policy_version
    from django.contrib.auth import get_user_model
    from core.services.miniapp_settings import preference_payload
    from core.services.tat_presentation import presentation_settings
    data = bootstrap(group_config, user_payload)
    data['access_policy_version'] = policy_version()
    data['presentation'] = presentation_settings()
    actor = get_user_model().objects.filter(pk=user.get('user_id')).first()
    if actor:
        data['personal'] = preference_payload(actor, 'tat_tracker')
        from core.services.tat_notifications import connection_payload, inbox_payload
        from core.services.telegram_identity import database_group_configuration
        data['private_alerts'] = connection_payload(actor)
        data['task_inbox'] = inbox_payload(
            actor,
            group=database_group_configuration(group_config),
            limit=10,
        )
    return JsonResponse({'ok': True, 'data': data})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_task_resolve(request):
    """Resolve an opaque DM locator only after Telegram and role authorization."""
    payload = _tat_json_body(request)
    from core.services.group_config import GroupRegistry
    from core.services.tat_notifications import (
        mark_task_read, resolve_locator, task_access_allowed,
    )
    from core.services.tat_tracker import staff_user_for_payload, validate_tat_telegram_webapp_init_data
    auth_valid, auth_error, user_payload = validate_tat_telegram_webapp_init_data(
        str(payload.get('init_data') or ''),
    )
    if not auth_valid:
        return JsonResponse({'ok': False, 'error': auth_error}, status=403)
    locator = resolve_locator(payload.get('task_token') or '')
    if not locator:
        return JsonResponse({'ok': False, 'error': 'This TAT task link is invalid.'}, status=404)
    task = locator.task
    group_config = GroupRegistry.get_instance().get_group(task.case.group_id)
    if not group_config:
        return JsonResponse({'ok': False, 'error': 'This TAT workflow is no longer available.'}, status=404)
    user = staff_user_for_payload(group_config, user_payload)
    actor = user.get('_canonical_user')
    if not user.get('authorized'):
        return JsonResponse({'ok': False, 'error': 'This task is outside your current TAT assignment.'}, status=403)
    expired = bool(locator.revoked_at or locator.expires_at <= timezone.now())
    if expired:
        # A normal case-revision supersession may safely hand an authorized
        # recipient to the successor task. An explicit in-place reroute keeps
        # the same task and must never revive the old recipient's locator.
        successor = None
        if task.status != task.STATUS_PENDING:
            successor = task.superseded_by or task.case.action_tasks.filter(
                status=task.STATUS_PENDING,
            ).order_by('-created_at').first()
        if successor and task_access_allowed(successor, actor):
            mark_task_read(successor, actor)
            return JsonResponse({'ok': True, 'data': {
                'group_id': task.case.group_id, 'case_id': successor.case.case_id,
                'stage_key': successor.stage_key, 'task_id': str(successor.pk),
                'link_status': 'expired',
                'message': 'This task changed. The current task has been opened.',
            }})
        return JsonResponse({'ok': True, 'data': {
            'group_id': task.case.group_id, 'case_id': task.case.case_id,
            'stage_key': '', 'task_id': '', 'link_status': 'expired',
            'message': 'This task link is no longer active. Open your current TAT inbox.',
        }})
    if not task_access_allowed(task, actor):
        return JsonResponse({'ok': False, 'error': 'This task is outside your current TAT assignment.'}, status=403)
    current = task
    if task.status != task.STATUS_PENDING:
        current = task.superseded_by or task.case.action_tasks.filter(status=task.STATUS_PENDING).order_by('-created_at').first()
    if current and not task_access_allowed(current, actor):
        current = None
    if current and current.status == current.STATUS_PENDING and task_access_allowed(current, actor):
        mark_task_read(current, actor)
    return JsonResponse({'ok': True, 'data': {
        'group_id': task.case.group_id,
        'case_id': current.case.case_id if current else task.case.case_id,
        'stage_key': current.stage_key if current else '',
        'task_id': str(current.pk) if current else '',
        'link_status': 'current' if current == task else 'superseded',
        'message': (
            'This task changed. The current task has been opened.' if current != task else ''
        ),
    }})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_tasks(request):
    payload = _tat_json_body(request)
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_notifications import connection_payload, inbox_payload
    from core.services.telegram_identity import database_group_configuration
    actor = user.get('_canonical_user')
    try:
        limit = max(1, min(100, int(payload.get('limit', 10))))
        offset = max(0, int(payload.get('offset', 0)))
    except (TypeError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Choose a valid task page.'}, status=400)
    return JsonResponse({'ok': True, 'data': {
        **inbox_payload(actor, group=database_group_configuration(group_config), limit=limit, offset=offset),
        'private_alerts': connection_payload(actor),
    }})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_recognition(request):
    payload = _tat_json_body(request)
    group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.recognition.view', group_config)
    if capability_error:
        return capability_error
    period_kind = str(payload.get('period_kind') or 'month').lower()
    if period_kind not in {'month', 'quarter', 'year'}:
        from core.services.miniapp_messages import miniapp_error_response
        return miniapp_error_response(request, 'invalid_request', workflow='tat_tracker', status=400)
    from core.services.workflow_recognition import tat_recognition_payload
    capabilities = set(user.get('capabilities') or [])
    return JsonResponse({'ok': True, 'data': tat_recognition_payload(
        user.get('_canonical_user'),
        period=str(payload.get('period') or ''),
        period_kind=period_kind,
        include_people='tat.recognition.people.view' in capabilities,
        group_id=group_id,
        role=str(payload.get('role') or ''),
        product=str(payload.get('product') or ''),
        branch=str(payload.get('branch') or ''),
        view=str(payload.get('view') or 'personal'),
        page=payload.get('page') or 1,
    )})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_recognition_revision(request):
    payload = _tat_json_body(request)
    group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.recognition.view', group_config)
    if capability_error:
        return capability_error
    from core.services.workflow_recognition import tat_recognition_revision
    return JsonResponse({'ok': True, 'data': {
        'revision': tat_recognition_revision(user['_canonical_user'], group_id=group_id),
    }})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_task_read(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.models import TatActionTask
    from core.services.tat_notifications import mark_task_read, task_access_allowed
    from core.services.telegram_identity import database_group_configuration

    task = TatActionTask.objects.select_related('group_configuration', 'case').filter(
        pk=str(payload.get('task_id') or '').strip(),
        group_configuration=database_group_configuration(group_config),
        status=TatActionTask.STATUS_PENDING,
    ).first()
    actor = user.get('_canonical_user')
    if not task or not task_access_allowed(task, actor):
        return JsonResponse({'ok': False, 'error': 'This assigned task is no longer available.'}, status=404)
    mark_task_read(task, actor)
    return JsonResponse({'ok': True, 'data': {
        'task_id': str(task.pk), 'case_id': task.case.case_id, 'stage_key': task.stage_key,
    }})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_connect_private_alerts(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_notifications import connect_private_alerts
    try:
        return JsonResponse({'ok': True, 'data': connect_private_alerts(
            user.get('_canonical_user'),
            request_id=getattr(request, 'miniapp_request_id', ''),
        )})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception:
        logger.exception('TAT private alert connection failed for user=%s.', user.get('user_id'))
        return JsonResponse({
            'ok': False,
            'error': 'Telegram could not deliver a private test message. Start the bot privately, then try again.',
        }, status=409)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_disconnect_private_alerts(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_notifications import disconnect_private_alerts
    return JsonResponse({'ok': True, 'data': disconnect_private_alerts(
        user.get('_canonical_user'),
        request_id=getattr(request, 'miniapp_request_id', ''),
    )})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_home(request):
    payload = _tat_json_body(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    if str(payload.get('query') or '').strip():
        capability_error = _tat_capability_error(user, 'tat.case.search', group_config)
        if capability_error:
            return capability_error
    from core.services.tat_tracker import home_data
    return JsonResponse({
        'ok': True,
        'data': home_data(
            group_config,
            user,
            action_offset=_tat_home_offset(payload.get('action_offset')),
            recent_offset=_tat_home_offset(payload.get('recent_offset')),
            product_key=payload.get('product_key') or '',
            branch=payload.get('branch') or '',
            product_keys=payload.get('product_keys'),
            branches=payload.get('branches'),
            statuses=payload.get('statuses'),
            queue=payload.get('queue') or 'role',
            query=payload.get('query') or '',
            page=_tat_home_page(payload.get('page')),
            page_size=_tat_home_page_size(payload.get('page_size')),
        ),
    })


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_reports_summary(request):
    payload = _tat_json_body(request)
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_reporting import report_summary, FOCUSED_INSIGHTS
    permitted_insights = {
        key for key in FOCUSED_INSIGHTS
        if _tat_has_capability(user, f'tat.reports.insight.{key}', group_config)
    }
    focused = str(payload.get('response_mode') or '') == 'focused_v1'
    insight = str(payload.get('insight') or 'trend').strip().lower()
    if focused and insight in FOCUSED_INSIGHTS and insight not in permitted_insights:
        return JsonResponse({'ok': False, 'code': 'permission_denied',
                             'message': 'This report insight is not available to your role.'}, status=403)
    try:
        data = report_summary(
            user.get('_canonical_user'), payload,
            include_people=_tat_has_capability(user, 'tat.reports.people.view', group_config),
        )
    except ValueError as exc:
        return JsonResponse({
            'ok': False,
            'code': 'tat_report_invalid_filter',
            'message': str(exc),
        }, status=400)
    if not focused:
        data['charts'] = {key: value for key, value in (data.get('charts') or {}).items()
                          if key not in FOCUSED_INSIGHTS or key in permitted_insights}
        for key in ('heatmap', 'target_review_signals', 'oldest_cases'):
            if key not in permitted_insights:
                data.pop(key, None)
    from core.services.tat_presentation import REPORT_PANEL_VIEWS, presentation_settings
    view = 'performance' if payload.get('view') == 'performance' else 'current'
    data['report_panel_views'] = dict(REPORT_PANEL_VIEWS)
    data['visible_panel_keys'] = [key for key in presentation_settings()['report_panel_order']
                                if key in permitted_insights and REPORT_PANEL_VIEWS.get(key) == view]
    return JsonResponse({'ok': True, 'data': data})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_reports_cases(request):
    payload = _tat_json_body(request)
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_reporting import report_cases
    try:
        data = report_cases(
            user.get('_canonical_user'), payload,
            include_people=_tat_has_capability(user, 'tat.reports.people.view', group_config),
        )
    except ValueError as exc:
        return JsonResponse({
            'ok': False,
            'code': 'tat_report_invalid_filter',
            'message': str(exc),
        }, status=400)
    return JsonResponse({'ok': True, 'data': data})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_reports_export(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_reporting import export_report_xlsx
    if payload.get('prepare_download') is True:
        from core.services.tat_reporting import _filters, encode_report_download
        from django.urls import reverse
        try:
            filters = _filters(payload)
            # Freeze calendar dates; do not recalculate a selected month on GET.
            if filters['date_mode'] != 'all':
                filters['date_mode'] = 'custom'
            scope = str(payload.get('export_scope') or 'filtered')
            if scope not in {'filtered', 'all'}:
                raise ValueError('Choose filtered records or all records.')
            filters['export_scope'] = scope
        except ValueError as exc:
            return JsonResponse({'ok': False, 'message': str(exc)}, status=400)
        token = encode_report_download({
            'user_id': user.get('user_id'), 'group_id': _group_id, 'filters': filters,
            'request_id': str(getattr(request, 'miniapp_request_id', '') or ''),
            'filename': f'tat-report-{timezone.localdate():%d-%m-%y}.xlsx',
        })
        return JsonResponse({'ok': True, 'data': {
            'download_url': request.build_absolute_uri(reverse('tat_tracker_reports_download', args=[token])),
            'filename': f'tat-report-{timezone.localdate():%d-%m-%y}.xlsx',
        }})
    try:
        workbook, _count = export_report_xlsx(
            user.get('_canonical_user'), payload,
            include_people=_tat_has_capability(user, 'tat.reports.people.view', group_config),
            request_id=str(getattr(request, 'miniapp_request_id', '') or ''),
        )
    except ValueError as exc:
        return JsonResponse({
            'ok': False,
            'code': 'tat_report_invalid_filter',
            'message': str(exc),
        }, status=400)
    response = HttpResponse(
        workbook,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="tat-report-{timezone.localdate():%d-%m-%y}.xlsx"'
    response['Cache-Control'] = 'no-store'
    return response


@require_http_methods(['GET', 'HEAD'])
def tat_tracker_reports_download(request, token):
    """Recheck the original actor's current scope for each native download."""
    from django.contrib.auth import get_user_model
    from django.core.signing import BadSignature
    from core.services.group_config import GroupRegistry
    from core.services.tat_reporting import decode_report_download, export_report_xlsx
    from core.services.tat_tracker import is_tat_tracker_workflow
    from core.services.telegram_identity import database_group_configuration, user_access
    try:
        payload = decode_report_download(token)
        actor = get_user_model().objects.filter(pk=payload['user_id'], is_active=True).first()
        group = GroupRegistry.get_instance().get_group(payload['group_id'])
    except (BadSignature, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'message': 'Download link expired. Reopen Reports and try again.'}, status=404)
    if actor is None or not group or not is_tat_tracker_workflow(group):
        return JsonResponse({'ok': False, 'message': 'This report is no longer available.'}, status=403)
    access = user_access(actor, 'tat_tracker', group_configuration=database_group_configuration(group))
    user = {'_canonical_user': actor, '_access': access, 'user_id': actor.pk}
    if not access.get('authorized') or not _tat_has_capability(user, 'tat.reports.view', group):
        return JsonResponse({'ok': False, 'message': 'You no longer have access to this report.'}, status=403)
    try:
        workbook, _ = export_report_xlsx(actor, payload['filters'],
            include_people=_tat_has_capability(user, 'tat.reports.people.view', group),
            request_id=payload['request_id'])
    except ValueError as exc:
        return JsonResponse({'ok': False, 'message': str(exc)}, status=400)
    response = HttpResponse(b'' if request.method == 'HEAD' else workbook,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{payload["filename"]}"'
    response['Content-Length'] = str(len(workbook))
    response['Cache-Control'] = 'no-store, private'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Access-Control-Allow-Origin'] = 'https://web.telegram.org'
    response['Access-Control-Expose-Headers'] = 'Content-Disposition, Content-Length, Content-Type'
    return response


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_home_fragment(request):
    payload = _tat_payload(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    if str(payload.get('query') or '').strip():
        capability_error = _tat_capability_error(user, 'tat.case.search', group_config)
        if capability_error:
            return capability_error
    from core.services.tat_tracker import home_data

    list_key = str(payload.get('list') or 'action_required').strip()
    if list_key not in {'action_required', 'recent'}:
        return JsonResponse({'ok': False, 'error': 'Unknown TAT list.'}, status=400)
    data = home_data(
        group_config,
        user,
        action_offset=_tat_home_offset(payload.get('action_offset')),
        recent_offset=_tat_home_offset(payload.get('recent_offset')),
        product_key=payload.get('product_key') or '',
        branch=payload.get('branch') or '',
        product_keys=payload.get('product_keys'),
        branches=payload.get('branches'),
        statuses=payload.get('statuses'),
        query=payload.get('query') or '',
        queue=payload.get('queue') or ('all' if list_key == 'recent' else 'role'),
        page=_tat_home_page(payload.get('page')),
    )
    empty = {
        'action_required': ('No action needed', 'Cases that need your role will appear here.'),
        'recent': ('No recent cases', 'Create a case or search existing records.'),
    }[list_key]
    return render(request, 'tat_tracker/partials/case_list.html', {
        'cases': (data.get('items') if payload.get('page') else data.get(list_key)) or [],
        'empty_title': empty[0],
        'empty_detail': empty[1],
    })


def _tat_home_offset(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _tat_home_page(value) -> int:
    try:
        return max(1, int(value or 1))
    except (TypeError, ValueError):
        return 1


def _tat_home_page_size(value) -> int:
    try:
        return max(1, min(int(value or 10), 10))
    except (TypeError, ValueError):
        return 10


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_search(request):
    payload = _tat_json_body(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.case.search', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import search_cases
    return JsonResponse({'ok': True, 'results': search_cases(group_config, user, payload.get('query', ''))})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_search_fragment(request):
    payload = _tat_payload(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.case.search', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import search_cases
    return render(request, 'tat_tracker/partials/case_list.html', {
        'cases': search_cases(group_config, user, payload.get('query', '')),
        'empty_title': 'No matching cases',
        'empty_detail': 'Try a client name, ID number, phone, case ID, branch, or BRO.',
    })



@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_target_settings(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    from core.services.tat_tracker import tat_target_settings
    from core.services.miniapp_settings import save_tat_configuration
    capability_error = _tat_capability_error(user, 'tat.settings.targets.propose', group_config)
    if capability_error:
        return capability_error
    if 'targets' not in payload:
        return JsonResponse({'ok': True, 'data': {'targets': tat_target_settings(group_config.workflow)}})
    try:
        proposal = save_tat_configuration(
            group_config, user, setting_key='tat_targets', proposed=payload.get('targets'),
            reason=payload.get('reason', ''), request_id=str(getattr(request, 'miniapp_request_id', '') or ''),
        )
        return JsonResponse({'ok': True, 'data': {'proposal_id': str(proposal.pk), 'status': proposal.status}})
    except (ValueError, PermissionError) as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_target_sheet_sync(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    from core.services.tat_recovery import can_retry_targets
    actor = user.get('_canonical_user')
    if not can_retry_targets(actor, group_config, access=user.get('_access')):
        return JsonResponse({'ok': False, 'error': 'This group-wide update requires TAT IT access to every branch and product in this group.'}, status=403)
    from core.services.tat_tracker import sync_tat_target_sheet_mirror
    result = sync_tat_target_sheet_mirror(group_config, actor=actor, force_retry=True)
    if result.get('status') != 'synced':
        return JsonResponse({
            'ok': False,
            'error': 'Database targets are live, but the TAT target sheet is still unavailable. Try again when Google Sheets is available.',
            'data': result,
        }, status=503)
    return JsonResponse({'ok': True, 'data': result})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_recovery_status(request):
    payload = _tat_json_body(request)
    group_id, group, telegram_user, staff, error = _tat_context(payload)
    if error:
        return error
    if error := _tat_capability_error(staff, 'tat.home.view', group):
        return error
    from core.services.tat_recovery import status_payload
    from core.services.miniapp_recovery import status_response
    return status_response(status_payload(staff.get('_canonical_user'), group,
        access=staff.get('_access'), page=payload.get('page', 1)))


def _tat_recovery_configuration(group, user, actor):
    from core.services.miniapp_settings import tat_settings_payload
    from core.services.tat_recovery import can_retry_targets
    configuration = tat_settings_payload(group, user)
    health = configuration.get('target_sheet_sync', {})
    allowed = can_retry_targets(actor, group, access=user.get('_access'))
    health['can_retry'] = bool(health.get('can_retry') and allowed)
    health['can_view'] = allowed
    return configuration


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def tat_tracker_recovery_retry(request):
    payload = _tat_json_body(request)
    if error := _bind_miniapp_write_request(request, payload):
        return error
    group_id, group, telegram_user, staff, error = _tat_context(payload)
    if error:
        return error
    from django.core.exceptions import PermissionDenied, ObjectDoesNotExist, ValidationError
    from core.models import TatUpdateSideEffectDispatch, IntegrationOperation, TatTrackerEvent
    from core.services.tat_recovery import retry_sheet_dispatch
    from core.services.tat_comments import retry_remark_publication, OPERATION_TYPE, COMMENT_CODE
    try:
        if payload.get('dispatch_id'):
            item = TatUpdateSideEffectDispatch.objects.get(pk=payload['dispatch_id'], case__group_id=group_id)
            status = retry_sheet_dispatch(item.pk, actor=staff.get('_canonical_user'))
        elif payload.get('remark_operation_id'):
            op = IntegrationOperation.objects.get(pk=payload['remark_operation_id'], operation_type=OPERATION_TYPE)
            TatTrackerEvent.objects.get(pk=op.source_id, transition_code=COMMENT_CODE, case__group_id=group_id)
            retry_remark_publication(op.pk, actor=staff.get('_canonical_user'))
            op.refresh_from_db()
            status = op.status
        else:
            raise ValueError('Choose a saved Sheet update to retry.')
    except PermissionDenied as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=403)
    except (ObjectDoesNotExist, ValidationError):
        return JsonResponse({'ok': False, 'error': 'This Sheet update is no longer available.'}, status=404)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)
    return JsonResponse({'ok': True, 'status': status, 'message': 'Sheet update is queued. Case changes remain saved.'})


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def tat_tracker_settings(request):
    payload = _tat_json_body(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from django.contrib.auth import get_user_model
    from core.services.miniapp_settings import account_summary_payload, preference_payload, tat_settings_payload
    from report_delivery.services import can_manage
    from core.services.workflow_data_mode import WORKFLOW_TAT, serialize_mode
    actor = get_user_model().objects.filter(pk=user.get('user_id')).first()
    if not actor:
        return JsonResponse({'ok': False, 'error': 'Your staff account could not be resolved.'}, status=403)
    try:
        return JsonResponse({'ok': True, 'data': {
            'personal': preference_payload(actor, 'tat_tracker'),
            'report_email_allowed': can_manage(actor, workflow='tat_tracker'),
            'account': account_summary_payload(
                actor,
                'tat_tracker',
                roles=user.get('roles') or [],
                branches=user.get('branches') or [],
                products=user.get('products') or [],
            ),
            'configuration': _tat_recovery_configuration(group_config, user, actor),
            'workflow_mode': serialize_mode(WORKFLOW_TAT),
            # App status now supplies scoped, actionable entries rather than
            # an unscoped group-wide count with no recovery control.
            'dispatch_attention_count': 0,
        }})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=409)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_settings_personal(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from django.contrib.auth import get_user_model
    from core.services.miniapp_settings import update_preference
    actor = get_user_model().objects.filter(pk=user.get('user_id')).first()
    try:
        return JsonResponse({'ok': True, 'data': update_preference(actor, 'tat_tracker', payload.get('preferences') or {})})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_settings_request(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    from core.services.miniapp_settings import save_tat_configuration
    try:
        proposal = save_tat_configuration(
            group_config, user, setting_key=str(payload.get('setting_key') or ''),
            proposed=payload.get('proposed') or {}, reason=payload.get('reason') or '',
            request_id=str(getattr(request, 'miniapp_request_id', '') or ''),
        )
        return JsonResponse({'ok': True, 'data': {'proposal_id': str(proposal.pk), 'status': proposal.status}})
    except PermissionError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_settings_review(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    from core.models import WorkflowConfigurationChangeRequest
    from core.services.miniapp_settings import review_tat_configuration_request
    try:
        from uuid import UUID
        from core.services.telegram_identity import database_group_configuration
        if not WorkflowConfigurationChangeRequest.objects.filter(
            pk=UUID(str(payload.get('proposal_id') or '')),
            group_configuration=database_group_configuration(group_config),
        ).exists():
            raise PermissionError('This settings change is outside the selected TAT group.')
        proposal = review_tat_configuration_request(
            str(payload.get('proposal_id') or ''), user,
            approve=str(payload.get('approve') or '').strip().lower() in {'1', 'true', 'yes', 'approve'},
            review_comment=payload.get('review_comment') or '',
        )
        return JsonResponse({'ok': True, 'data': {'proposal_id': str(proposal.pk), 'status': proposal.status}})
    except PermissionError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=403)
    except (ValueError, WorkflowConfigurationChangeRequest.DoesNotExist) as exc:
        return JsonResponse({'ok': False, 'error': str(exc) or 'Setting proposal was not found.'}, status=400)
@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_create(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.case.create', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import TatCreateValidationError, create_case
    from core.services.miniapp_messages import miniapp_error_response, render_message
    from core.services.workflow_data_mode import WorkflowModeChanged
    try:
        data = create_case(group_config, user, payload)
        from core.models import TatTrackerCase
        from core.services.tat_update_dispatch import dispatch_ids_for_case_revision, dispatch_outcomes_for_case_revision
        case = TatTrackerCase.objects.get(group_id=str(group_config.group_id), case_id=data['summary']['case_id'])
        return JsonResponse({'ok': True, 'data': data,
                             'dispatch_ids': dispatch_ids_for_case_revision(case),
                             'dispatches': dispatch_outcomes_for_case_revision(case),
                             'dispatch_status': 'pending'})
    except WorkflowModeChanged as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': exc.code}, status=409)
    except TatCreateValidationError as exc:
        return miniapp_error_response(
            request,
            exc.code,
            workflow='tat_tracker',
            status=exc.status,
            developer_message=f'{type(exc).__name__}:{exc.code}',
            exception=exc,
            extra={'field_errors': {field: render_message(exc.code) for field in exc.field_errors}},
        )
    except ValueError as exc:
        return miniapp_error_response(
            request,
            'tat_create_validation_failed',
            workflow='tat_tracker',
            status=400,
            developer_message=type(exc).__name__,
            exception=exc,
        )
    except Exception as exc:
        from core.services.miniapp_messages import unexpected_miniapp_error
        return unexpected_miniapp_error(request, exc, workflow='tat_tracker')


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_identity_context(request):
    """Show exact prior-loan context before a deliberate TAT create.

    This is intentionally a read-only, create-authorized lookup: a matching
    customer is normal in TAT and must not be treated as a duplicate or a
    reason to merge loan cases.
    """
    payload = _tat_json_body(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.case.create', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import tat_case_identity_context
    try:
        return JsonResponse({
            'ok': True,
            'data': tat_case_identity_context(
                group_config,
                payload.get('national_id', ''),
                payload.get('primary_phone', ''),
                user=user,
            ),
        })
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        from core.services.miniapp_messages import unexpected_miniapp_error
        return unexpected_miniapp_error(request, exc, workflow='tat_tracker')


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_detail(request):
    payload = _tat_json_body(request)
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import get_case_detail
    try:
        return JsonResponse({'ok': True, 'data': get_case_detail(group_config, user, payload.get('case_id', ''))})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=404)
    except Exception as exc:
        from core.services.miniapp_messages import unexpected_miniapp_error
        return unexpected_miniapp_error(request, exc, workflow='tat_tracker')


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_comments(request):
    """Signed Telegram staff may append notes, not replace or transition a case."""
    if request.content_type != 'application/json':
        return JsonResponse({'ok': False, 'error': 'Reopen TAT Tracker and save the remark again.'}, status=415)
    payload = _tat_json_body(request)
    if not isinstance(payload, dict):
        return JsonResponse({'ok': False, 'error': 'The remark request is invalid.'}, status=400)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    _group_id, group_config, _user_payload, user, error = _tat_context(payload)
    if error:
        return error
    from django.core.exceptions import PermissionDenied
    from core.models import TatTrackerCase, IntegrationOperation
    from core.services.tat_comments import add_remark, RemarkConflict
    from core.services.tat_tracker import serialize_case_detail
    from core.services.workflow_data_mode import WorkflowModeChanged
    try:
        event, operation = add_remark(
            group_config, user, payload.get('case_id', ''), payload.get('comment_text'),
            request_id=str(getattr(request, 'miniapp_request_id', '') or ''),
            expected_mode_version=_workflow_mode_version(payload),
        )
        case = TatTrackerCase.objects.get(pk=event.case_id)
        return JsonResponse({'ok': True, 'data': serialize_case_detail(case, user, workflow=group_config.workflow),
                             'sheet_projection': {'status': operation.status if operation else 'disabled',
                                                  'pending': bool(operation and operation.status != IntegrationOperation.STATUS_SUCCEEDED)}})
    except PermissionDenied as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'permission_denied'}, status=403)
    except TatTrackerCase.DoesNotExist:
        return JsonResponse({'ok': False, 'error': 'This case is no longer available.'}, status=404)
    except (RemarkConflict, WorkflowModeChanged) as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': getattr(exc, 'code', 'tat_comment_conflict')}, status=409)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': 'tat_comment_invalid'}, status=400)
    except Exception as exc:
        from core.services.miniapp_messages import unexpected_miniapp_error
        return unexpected_miniapp_error(request, exc, workflow='tat_tracker')


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_update(request):
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    from core.services.tat_tracker import TatUpdateValidationError, update_case
    from core.services.miniapp_messages import miniapp_error_response
    from core.services.workflow_transitions import (
        WorkflowRevisionConflict,
        WorkflowRevisionRequired,
        parse_expected_revision,
    )
    from core.services.workflow_data_mode import WorkflowModeChanged
    try:
        expected_revision = parse_expected_revision(payload.get('workflow_revision', payload.get('revision')))
        data = update_case(
            group_config,
            user,
            payload.get('case_id', ''),
            payload.get('updates') or [],
            expected_revision=expected_revision,
            expected_mode_version=_workflow_mode_version(payload),
            request_id=str(payload.get('request_id') or request.headers.get('X-Request-ID') or ''),
            requirement_evidence=payload.get('product_requirement_evidence'),
            custom_values=payload.get('product_custom_values'),
            selected_fee_keys=payload.get('product_selected_fee_keys'),
        )
        from core.models import TatTrackerCase, TatUpdateSideEffectDispatch
        from core.services.tat_update_dispatch import (
            dispatch_ids_for_case_revision,
            dispatch_outcomes_for_case_revision,
        )
        case = TatTrackerCase.objects.get(
            group_id=str(group_config.group_id), case_id=str(payload.get('case_id') or ''), is_deleted=False,
        )
        dispatch_ids = dispatch_ids_for_case_revision(case)
        dispatches = dispatch_outcomes_for_case_revision(case)
        sheet_dispatch = next((
            row for row in dispatches if row['effect'] == TatUpdateSideEffectDispatch.EFFECT_SHEET
        ), None)
        return JsonResponse({
            'ok': True,
            'data': data,
            'dispatch_ids': dispatch_ids,
            'dispatch_status': 'pending',
            'dispatches': dispatches,
            'sheet_projection': {
                'enabled': bool(group_config.tat_sheet_projection_enabled),
                'requested': sheet_dispatch is not None,
                'status': sheet_dispatch['status'] if sheet_dispatch else 'disabled',
            },
        })
    except WorkflowModeChanged as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': exc.code}, status=409)
    except WorkflowRevisionConflict as exc:
        return JsonResponse({
            'ok': False,
            'error': str(exc),
            'code': exc.code,
            'expected_revision': exc.expected,
            'actual_revision': exc.actual,
        }, status=409)
    except WorkflowRevisionRequired as exc:
        return JsonResponse({'ok': False, 'error': str(exc), 'code': exc.code}, status=428)
    except TatUpdateValidationError as exc:
        return miniapp_error_response(
            request,
            exc.code,
            workflow='tat_tracker',
            status=exc.status,
            user_message=str(exc),
            developer_message=f'{type(exc).__name__}:{exc.code}',
            exception=exc,
        )
    except ValueError as exc:
        return miniapp_error_response(
            request,
            'tat_update_validation_failed',
            workflow='tat_tracker',
            status=400,
            developer_message=type(exc).__name__,
            exception=exc,
        )
    except Exception as exc:
        from core.services.miniapp_messages import unexpected_miniapp_error
        return unexpected_miniapp_error(request, exc, workflow='tat_tracker')


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def tat_tracker_process_update_dispatches(request):
    """Best-effort client kick; the scheduled processor remains authoritative."""
    payload = _tat_json_body(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, user_payload, user, error = _tat_context(payload)
    if error:
        return error
    capability_error = _tat_capability_error(user, 'tat.home.view', group_config)
    if capability_error:
        return capability_error
    raw_ids = payload.get('dispatch_ids') or []
    if not isinstance(raw_ids, list) or len(raw_ids) > 3:
        return JsonResponse({'ok': False, 'error': 'Choose up to three update dispatches.'}, status=400)
    try:
        dispatch_ids = [str(uuid.UUID(str(value))) for value in raw_ids]
    except (TypeError, ValueError, AttributeError):
        return JsonResponse({'ok': False, 'error': 'One or more update dispatch identifiers are invalid.'}, status=400)
    from core.models import TatUpdateSideEffectDispatch
    rows = list(TatUpdateSideEffectDispatch.objects.select_related('case').filter(
        pk__in=dispatch_ids, case__group_id=str(group_config.group_id),
    ))
    if len(rows) != len(set(dispatch_ids)):
        return JsonResponse({'ok': False, 'error': 'One or more update dispatches are unavailable.'}, status=404)
    from core.services.tat_tracker import get_case_detail
    for case_id in {row.case.case_id for row in rows}:
        get_case_detail(group_config, user, case_id)
    from core.services.tat_update_dispatch import process_dispatches
    processed = process_dispatches(limit=3, dispatch_ids=[str(row.pk) for row in rows])
    refreshed = list(TatUpdateSideEffectDispatch.objects.filter(
        pk__in=[row.pk for row in rows],
    ).order_by('effect_type').values('pk', 'effect_type', 'status', 'last_error_code'))
    dispatches = [{
        'id': str(row['pk']),
        'effect': row['effect_type'],
        'status': row['status'],
        'error_code': row['last_error_code'] if row['status'] in {
            TatUpdateSideEffectDispatch.STATUS_RETRYABLE,
            TatUpdateSideEffectDispatch.STATUS_NEEDS_ATTENTION,
        } else '',
    } for row in refreshed]
    sheet_dispatch = next((
        row for row in dispatches if row['effect'] == TatUpdateSideEffectDispatch.EFFECT_SHEET
    ), None)
    return JsonResponse({
        'ok': True,
        'processed': processed,
        'dispatches': dispatches,
        'sheet_projection': {
            'enabled': bool(group_config.tat_sheet_projection_enabled),
            'requested': sheet_dispatch is not None,
            'status': sheet_dispatch['status'] if sheet_dispatch else 'disabled',
        },
    })


def _dispatch_tat_approval_certificate(case_id: str, user: dict) -> None:
    if not getattr(settings, 'TAT_TRACKER_SIGNATURES_ENABLED', False):
        return
    from core.models import TatTrackerApprovalCertificate
    from core.services.tat_signature import dispatch_certificate

    certificate = TatTrackerApprovalCertificate.objects.filter(
        case__case_id=str(case_id),
        status='awaiting_signature',
        staff_user_id=user.get('user_id'),
        signer_telegram_id=str(user.get('telegram_id') or ''),
    ).order_by('-created_at').first()
    if not certificate:
        return
    try:
        signed_session = dispatch_certificate(certificate)
        certificate.status = 'signed'
        certificate.signed_document_hash = str(signed_session.get('signed_doc_hash') or '')
        certificate.signed_at = timezone.now()
        certificate.save(update_fields=['status', 'signed_document_hash', 'signed_at', 'updated_at'])
    except Exception as exc:
        certificate.status = 'delivery_failed'
        certificate.error = str(exc)
        certificate.save(update_fields=['status', 'error', 'updated_at'])
        logger.warning('TAT certificate delivery failed for %s: %s', certificate.external_reference, exc)


@csrf_exempt
@require_http_methods(["POST"])
def tat_signature_webhook(request):
    secret = str(getattr(settings, 'ESIGNATURES_WEBHOOK_SECRET', ''))
    signature = request.headers.get('X-ESignature-Signature', '')
    timestamp = request.headers.get('X-ESignature-Timestamp', '')
    if not secret or not timestamp or not signature.startswith('v1='):
        return JsonResponse({'ok': False, 'error': 'Unauthorized.'}, status=401)
    expected = hmac.new(secret.encode('utf-8'), f'{timestamp}.'.encode('utf-8') + request.body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature[3:], expected):
        return JsonResponse({'ok': False, 'error': 'Unauthorized.'}, status=401)
    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON.'}, status=400)
    reference = str((payload.get('session') or {}).get('reference_number') or payload.get('reference_number') or '')
    delivery_id = str(request.headers.get('X-ESignature-Delivery') or '')
    event_type = str(request.headers.get('X-ESignature-Event') or payload.get('event_type') or '')
    from core.models import TatTrackerApprovalCertificate
    certificate = TatTrackerApprovalCertificate.objects.filter(external_reference=reference).first()
    if not certificate or (delivery_id and certificate.webhook_delivery_id == delivery_id):
        return JsonResponse({'ok': True})
    if event_type == 'session.fully_signed':
        document = (payload.get('document') or {})
        certificate.status = 'signed'
        certificate.signed_document_hash = str(document.get('sha256_hash') or (payload.get('session') or {}).get('signed_doc_hash') or '')
        certificate.signed_at = timezone.now()
    elif event_type == 'session.declined':
        certificate.status = 'declined'
    if delivery_id:
        certificate.webhook_delivery_id = delivery_id
    certificate.save()
    return JsonResponse({'ok': True})


def _send_tat_next_role_alert(group_config, case_data: dict) -> None:
    from core.services.tat_notifications import MODE_GROUP, notification_mode
    if notification_mode(group_config) != MODE_GROUP:
        return
    from core.services.tat_tracker import next_role_alert

    alert = next_role_alert(group_config, case_data)
    if not alert:
        return
    _post_telegram_reply(chat_id=group_config.group_id, message_data={}, text=alert['text'])
# ---------------------------------------------------------------------------
# Telegram webhook
# ---------------------------------------------------------------------------

@require_http_methods(["GET"])
def order_approval_form(request):
    """Render the Telegram Web App form for order approval updates."""
    if not getattr(settings, 'ORDER_APPROVAL_WEBAPP_ENABLED', False):
        return render(
            request,
            'order_approval/unavailable.html',
            status=410,
        )

    from core.services.order_approval import (
        decode_order_approval_start_param,
        order_approval_branch_choices, order_approval_county_choices,
    )
    from core.services.location_catalog import location_catalog_manifest

    group_id = str(request.GET.get('group_id', '')).strip()
    form_token = str(request.GET.get('token', '')).strip()
    if not group_id or not form_token:
        start_payload = decode_order_approval_start_param(
            request.GET.get('tgWebAppStartParam')
            or request.GET.get('startapp')
            or request.GET.get('start_param')
            or ''
        )
        group_id = group_id or start_payload.get('group_id', '')
        form_token = form_token or start_payload.get('token', '')

    return render(
        request,
        'order_approval/form.html',
        {
            'group_id': group_id,
            'form_token': form_token,
            'max_file_size_mb': getattr(settings, 'MEDIA_MAX_FILE_SIZE_MB', 20),
            'max_files_per_slot': getattr(settings, 'ORDER_APPROVAL_MAX_FILES_PER_SLOT', 10),
            'max_total_upload_mb': getattr(settings, 'ORDER_APPROVAL_MAX_TOTAL_UPLOAD_MB', 30),
            'image_previews_enabled': getattr(
                settings,
                'ORDER_APPROVAL_IMAGE_PREVIEWS_ENABLED',
                False,
            ),
            'image_preview_limit': getattr(settings, 'ORDER_APPROVAL_IMAGE_PREVIEW_LIMIT', 3),
            'branch_choices': order_approval_branch_choices(),
            'county_choices': order_approval_county_choices(),
            'location_catalog': location_catalog_manifest(),
        },
    )


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def order_approval_webapp_submit(request):
    """Accept a Telegram Web App order approval form submission."""
    try:
        from core.services.order_approval import (
            ORDER_APPROVAL_WEBAPP_FIELDS,
            collect_order_approval_uploaded_files,
            process_order_approval_form_submission,
            validate_order_approval_uploaded_files,
        )

        group_id, group_config, auth_payload, error_response_obj = (
            _order_approval_webapp_context(request.POST)
        )
        if error_response_obj:
            return error_response_obj

        upload_errors = validate_order_approval_uploaded_files(request.FILES)
        if upload_errors:
            result = {
                'success': False,
                'status': 'failed',
                'message': " ".join(upload_errors),
                'errors': upload_errors,
                'files_stored': 0,
                'warnings': [],
            }
            _send_order_approval_webapp_chat_reply(
                group_id=group_id,
                result=result,
            )
            return JsonResponse(result, status=400)

        result = process_order_approval_form_submission(
            group_config=group_config,
            fields={
                key: request.POST.get(key, '')
                for key in ORDER_APPROVAL_WEBAPP_FIELDS
            },
            uploaded_files=collect_order_approval_uploaded_files(request.FILES),
            sender=_sender_from_webapp_auth(auth_payload),
            received_at=timezone.now(),
            include_blank_fields=request.POST.get('write_blank_fields') == '1',
            edit_context={
                'id_number': request.POST.get('edit_id_number', ''),
                'sheet': request.POST.get('edit_sheet', ''),
                'row': request.POST.get('edit_row', ''),
                'fingerprint': request.POST.get('edit_fingerprint', ''),
            },
            client_request_id=getattr(request, 'miniapp_request_id', ''),
        )
        if not result.get('idempotent_replay') and result.get('status') != 'conflict':
            _send_order_approval_webapp_chat_reply(
                group_id=group_id,
                result=result,
            )
        if result.get('status') == 'conflict':
            return JsonResponse(result, status=409)
        return JsonResponse(result, status=200 if result.get('success') else 400)
    except Exception as exc:
        logger.error(
            f"Unhandled order approval webapp submit error: {exc}",
            exc_info=True,
        )
        return JsonResponse(
            {
                'success': False,
                'message': 'Submission failed. Please try again or use the chat format.',
            },
            status=500,
        )


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def order_approval_webapp_lookup(request):
    """Load an existing order approval row into the Web App edit form."""
    try:
        from core.services.order_approval import lookup_order_approval_form_record

        group_id, group_config, auth_payload, error_response_obj = (
            _order_approval_webapp_context(request.POST)
        )
        del group_id, auth_payload
        if error_response_obj:
            return error_response_obj

        result = lookup_order_approval_form_record(
            group_config=group_config,
            id_number=request.POST.get('id_number', ''),
        )
        return JsonResponse(result, status=200 if result.get('success') else 400)
    except Exception as exc:
        logger.error(
            f"Unhandled order approval webapp lookup error: {exc}",
            exc_info=True,
        )
        return JsonResponse(
            {
                'success': False,
                'message': 'Lookup failed. Please check the ID and try again.',
            },
            status=500,
        )


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def order_approval_webapp_suggest(request):
    """Return candidate order rows while staff type an ID prefix."""
    try:
        from core.services.order_approval import suggest_order_approval_form_records

        group_id, group_config, auth_payload, error_response_obj = (
            _order_approval_webapp_context(request.POST)
        )
        del group_id, auth_payload
        if error_response_obj:
            return error_response_obj

        result = suggest_order_approval_form_records(
            group_config=group_config,
            id_prefix=request.POST.get('id_prefix', ''),
        )
        return JsonResponse(result, status=200 if result.get('success') else 400)
    except Exception as exc:
        logger.error(
            f"Unhandled order approval webapp suggest error: {exc}",
            exc_info=True,
        )
        return JsonResponse(
            {
                'success': False,
                'message': 'ID search failed. Keep typing or use Load existing.',
                'suggestions': [],
            },
            status=500,
        )


def _order_approval_webapp_context(post_data):
    if not getattr(settings, 'ORDER_APPROVAL_WEBAPP_ENABLED', False):
        return (
            str(post_data.get('group_id') or '').strip(),
            None,
            {},
            JsonResponse(
                {'success': False, 'message': 'Order Approval has been archived and is no longer available.'},
                status=410,
            ),
        )
    from core.services.group_config import GroupRegistry
    from core.services.order_approval import (
        is_order_approval_workflow,
        validate_order_approval_form_token,
        validate_telegram_webapp_init_data,
    )

    group_id = str(post_data.get('group_id', '')).strip()
    is_valid, auth_error, auth_payload = validate_telegram_webapp_init_data(
        post_data.get('init_data', '')
    )
    if not is_valid:
        token_valid, token_error = validate_order_approval_form_token(
            token=post_data.get('form_token', ''),
            group_id=group_id,
        )
        if not token_valid:
            return (
                group_id,
                None,
                {},
                JsonResponse(
                    {'success': False, 'message': auth_error or token_error},
                    status=403,
                ),
            )
        auth_payload = {}

    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not group_config or not is_order_approval_workflow(group_config):
        return (
            group_id,
            None,
            auth_payload,
            JsonResponse(
                {
                    'success': False,
                    'message': 'This Telegram group is not configured for order approvals.',
                },
                status=400,
            ),
        )

    return group_id, group_config, auth_payload, None


def _send_order_approval_webapp_chat_reply(group_id: str, result: dict) -> None:
    if not group_id:
        return

    status = result.get('status', 'failed')
    id_number = result.get('id_number', '')
    if result.get('success'):
        created = status == 'created'
        lines = [
            "ENTRY CREATED" if created else "ENTRY UPDATED",
            "",
        ]
        order_record_id = result.get('order_record_id', '')
        if order_record_id:
            lines.append(f"Order record ID: {order_record_id}")
        lines.append(f"Customer ID: {id_number}")
        customer_name = result.get('customer_name', '')
        if customer_name:
            lines.append(f"Customer: {customer_name}")
        lines.append(f"Files stored: {result.get('files_stored', 0)}")
        from core.services.order_approval import (
            field_change_lines,
            visible_field_changes,
        )

        changes = visible_field_changes(result.get('field_changes') or [])
        lines.extend(["", "Fields saved" if created else "Updated fields"])
        if changes:
            lines.extend(field_change_lines(changes))
        else:
            lines.append("- No field values changed")
    else:
        errors = result.get('errors') or [result.get('message') or 'Please check the form and try again.']
        lines = [
            result.get('title') or "ENTRY NOT SAVED",
            "",
            f"Customer ID: {id_number or 'not provided'}",
            "",
            "Fix",
        ]
        lines.extend(f"- {error}" for error in errors if str(error).strip())

    warnings = result.get('warnings') or []
    if warnings:
        lines.extend(["", "Warnings"])
        lines.extend(f"- {warning}" for warning in warnings[:3])

    _post_telegram_reply(
        chat_id=group_id,
        message_data={},
        text="\n".join(lines),
    )


@require_http_methods(["GET"])
def jawabu_farmers_review(request):
    """Render Mini App review screen for a staged Jawabu Farmers CSV upload."""
    from django.utils.safestring import mark_safe
    from core.models import JawabuFarmerUploadBatch
    from core.services.jawabu_master import decode_farmup_start_param, validate_farmup_review_token

    batch_id = str(request.GET.get('batch_id', '')).strip()
    token = str(request.GET.get('token', '')).strip()
    if not batch_id or not token:
        raw_start_param = (
            request.GET.get('tgWebAppStartParam')
            or request.GET.get('startapp')
            or request.GET.get('start_param')
            or ''
        )
        start_payload = decode_farmup_start_param(raw_start_param)
        batch_id = batch_id or start_payload.get('batch_id', '')
        token = token or start_payload.get('token', '')
        if not batch_id or not token:
            return render(request, 'jawabu_farmers/bootstrap.html')
    valid, error = validate_farmup_review_token(batch_id, token)
    if not valid:
        return render(request, 'jawabu_farmers/unavailable.html', {'message': error}, status=403)
    batch = JawabuFarmerUploadBatch.objects.filter(id=batch_id).first()
    if not batch:
        return render(
            request,
            'jawabu_farmers/unavailable.html',
            {'message': 'This Farmers upload review batch was not found.'},
            status=404,
        )
    payload = {
        'batch_id': str(batch.id),
        'token': token,
        'rows': batch.parsed_rows or [],
        'status': batch.status,
        'import_kind': batch.import_kind or 'farmers',
    }
    return render(request, 'jawabu_farmers/review.html', {'batch': batch, 'batch_json': mark_safe(json.dumps(payload, ensure_ascii=True).replace('</', '<\\/'))})


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def jawabu_farmers_review_commit(request):
    """Commit approved Mini App rows into the Jawabu farmer master table."""
    from core.models import JawabuFarmerUploadBatch
    from core.services.jawabu_master import commit_farmup_review_batch, validate_farmup_review_token

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid request body.'}, status=400)
    batch_id = str(payload.get('batch_id', '')).strip()
    token = str(payload.get('token', '')).strip()
    valid, error = validate_farmup_review_token(batch_id, token)
    if not valid:
        return JsonResponse({'success': False, 'message': error}, status=403)
    batch = JawabuFarmerUploadBatch.objects.filter(id=batch_id).first()
    if not batch:
        return JsonResponse({'success': False, 'message': 'Upload batch was not found.'}, status=404)
    rows = payload.get('rows') or []
    if not isinstance(rows, list):
        return JsonResponse({'success': False, 'message': 'Rows must be a list.'}, status=400)
    from core.services.group_config import GroupRegistry

    group_config = GroupRegistry.get_instance().get_group(batch.group_id)
    if batch.import_kind == 'system_export':
        from core.services.system_export import commit_system_export_review_batch
        result = commit_system_export_review_batch(
            batch,
            rows,
            actor=(str(getattr(request, 'user', '') or '') if getattr(request, 'user', None) and getattr(request.user, 'is_authenticated', False) else batch.sender),
        )
    else:
        result = commit_farmup_review_batch(batch, rows, group_config=group_config)
    result['rows'] = batch.parsed_rows
    sheet_sync = result.get('sheet_sync') or {}
    reply_lines = [
        'Farmers master upload reviewed',
        f"Committed: {result.get('committed', 0)}",
        f"Skipped: {result.get('skipped', 0)}",
        f"Review needed: {result.get('review_needed', 0)}",
    ]
    if sheet_sync.get('enabled'):
        reply_lines.extend([
            '',
            'Master Data sheet sync:',
            f"Created: {sheet_sync.get('created', 0)}",
            f"Updated: {sheet_sync.get('updated', 0)}",
            f"Conflicts: {sheet_sync.get('conflicts', 0)}",
        ])
        if sheet_sync.get('overwritten'):
            reply_lines.append(f"Stale sheet rows overwritten from Django: {sheet_sync.get('overwritten', 0)}")
            for detail in (sheet_sync.get('overwrite_details') or [])[:3]:
                label = (
                    detail.get('customer_name')
                    or detail.get('national_id')
                    or detail.get('primary_phone')
                    or detail.get('duplicate_key')
                    or f"row {detail.get('row_number')}"
                )
                fields = []
                for note in detail.get('overwritten_fields') or []:
                    fields.append(str(note).split(':', 1)[0])
                field_text = ', '.join(fields[:3]) if fields else 'field mismatch'
                reply_lines.append(f"- {label}: {field_text}")
        if sheet_sync.get('conflicts'):
            reply_lines.append('Note: conflicts were committed locally; existing non-empty sheet values were preserved.')
            for detail in (sheet_sync.get('conflict_details') or [])[:3]:
                label = (
                    detail.get('customer_name')
                    or detail.get('national_id')
                    or detail.get('primary_phone')
                    or detail.get('duplicate_key')
                    or f"row {detail.get('row_number')}"
                )
                fields = []
                for note in detail.get('conflicts') or []:
                    fields.append(str(note).split(':', 1)[0])
                field_text = ', '.join(fields[:3]) if fields else 'field mismatch'
                reply_lines.append(f"- {label}: {field_text}")
        if sheet_sync.get('errors'):
            reply_lines.append(f"Warning: {sheet_sync['errors'][0]}")
    else:
        reply_lines.extend(['', 'Master Data sheet sync: not enabled for this group'])
    _post_telegram_reply(chat_id=batch.group_id, message_data={}, text='\n'.join(reply_lines))
    return JsonResponse(result, status=200 if result.get('success') else 400)


@require_http_methods(["GET"])
def fca_review(request):
    from django.shortcuts import render
    from django.utils.safestring import mark_safe
    from core.services.fca import (
        decode_fcaup_start_param,
        fcaup_review_payload,
        validate_fcaup_review_token,
    )

    batch_id = str(request.GET.get('batch_id') or '').strip()
    token = str(request.GET.get('token') or '').strip()
    start_param = str(
        request.GET.get('tgWebAppStartParam')
        or request.GET.get('startapp')
        or request.GET.get('start_param')
        or ''
    ).strip()
    if start_param and (not batch_id or not token):
        decoded = decode_fcaup_start_param(start_param)
        batch_id = batch_id or decoded.get('batch_id', '')
        token = token or decoded.get('token', '')
    valid, error = validate_fcaup_review_token(batch_id, token)
    if not batch_id or not valid:
        return render(
            request,
            'fca_review/unavailable.html',
            {'message': error or 'This FCA review link is missing or invalid.'},
            status=403,
        )
    payload = fcaup_review_payload(batch_id, token)
    return render(
        request,
        'fca_review/review.html',
        {
            'batch_id': batch_id,
            'batch_json': mark_safe(json.dumps(payload)),
        },
    )


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def fca_review_commit(request):
    from core.services.fca import (
        commit_fcaup_review_batch,
        validate_fcaup_review_token,
    )
    from core.services.group_config import GroupRegistry

    try:
        payload = json.loads(request.body or b'{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid JSON payload.'}, status=400)

    batch_id = str(payload.get('batch_id') or '').strip()
    token = str(payload.get('token') or '').strip()
    valid, error = validate_fcaup_review_token(batch_id, token)
    if not batch_id or not valid:
        return JsonResponse({'success': False, 'message': error or 'Invalid FCA review token.'}, status=403)

    from core.models import FcaImportRecord
    first_record = FcaImportRecord.objects.filter(telegram_message_id=batch_id).order_by('created_at').first()
    group_config = None
    if first_record:
        group_config = GroupRegistry.get_instance().get_group(first_record.group_id)
    result = commit_fcaup_review_batch(
        batch_id=batch_id,
        rows=payload.get('rows') or [],
        group_config=group_config,
    )
    return JsonResponse(result, status=200 if result.get('success') else 400)


def _spin_cutover_response():
    return JsonResponse({
        'success': False,
        'ok': False,
        'code': 'spin_workflow_retired',
        'message': 'SPIN requests now run inside the TAT case credit-assessment step. Existing SPIN records remain available to administrators for audit.',
        'tat_url': '/tat-tracker/',
    }, status=410)


@require_http_methods(["GET"])
def spin_form(request):
    """Render the SPIN/CRB request Mini App form."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return redirect('tat_tracker_app')
    from django.utils.safestring import mark_safe
    from core.services.group_config import GroupRegistry
    from core.services.spin_credit import decode_spin_start_param, is_spin_workflow, spin_branch_choices, spin_default_branch

    group_id = str(request.GET.get('group_id', '')).strip()
    form_token = str(request.GET.get('token', '')).strip()
    if not group_id or not form_token:
        start_payload = decode_spin_start_param(
            request.GET.get('tgWebAppStartParam')
            or request.GET.get('startapp')
            or request.GET.get('start_param')
            or ''
        )
        group_id = group_id or start_payload.get('group_id', '')
        form_token = form_token or start_payload.get('token', '')

    branch_choices = []
    default_branch = ''
    if group_id:
        group_config = GroupRegistry.get_instance().get_group(group_id)
        if group_config and is_spin_workflow(group_config):
            branch_choices = spin_branch_choices(group_config)
            default_branch = spin_default_branch(group_config)
    from core.models import Product
    from core.services.product_catalog import (
        active_product_version, product_is_selectable, serialize_product_version,
    )
    product_options = []
    from core.services.workflow_catalog import workflow_product_codes
    allowed_product_codes = set(workflow_product_codes(
        'spin_credit_analysis',
        getattr(group_config, 'workflow', None) or {} if group_id and group_config else {},
    ))
    for product in Product.objects.filter(active=True).order_by('sort_order', 'name'):
        version = active_product_version(product)
        if product.code in allowed_product_codes and version and product_is_selectable(
            product=product, workflow='spin_credit_analysis', channel='portal',
        ):
            product_options.append({
                'code': product.code, 'name': product.name,
                'terms': serialize_product_version(version),
            })
    payload = {
        'group_id': group_id,
        'form_token': form_token,
        'branch_choices': branch_choices,
        'default_branch': default_branch,
        'product_options': product_options,
    }
    from core.services.workflow_data_mode import WORKFLOW_SPIN, serialize_mode
    payload['workflow_mode'] = serialize_mode(WORKFLOW_SPIN)
    return render(
        request,
        'spin/form.html',
        {'form_json': mark_safe(json.dumps(payload, ensure_ascii=True).replace('</', '<\\/'))},
    )


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def spin_form_submit(request):
    """Accept a SPIN/CRB Mini App form submission."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    uploaded_files = []
    content_type = str(request.META.get('CONTENT_TYPE', ''))
    if content_type.startswith('application/json'):
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except json.JSONDecodeError:
            return JsonResponse({'success': False, 'message': 'Invalid request body.'}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({'success': False, 'message': 'Request body must be a JSON object.'}, status=400)
        fields = payload.get('fields') or payload
        if not isinstance(fields, dict):
            return JsonResponse({'success': False, 'message': 'Form fields must be a JSON object.'}, status=400)
    else:
        try:
            payload = request.POST.dict()
            files_map = request.FILES
        except Exception as exc:
            from django.http.multipartparser import MultiPartParserError

            if isinstance(exc, MultiPartParserError):
                return JsonResponse(
                    {
                        'success': False,
                        'status': 'upload_error',
                        'message': 'Telegram could not upload those files. Submit without files first, or retry with fewer/smaller files.',
                        'errors': ['Telegram could not upload those files. Submit without files first, or retry with fewer/smaller files.'],
                    },
                    status=400,
                )
            raise
        fields = payload
        from core.services.spin_credit import collect_spin_uploaded_files, validate_spin_uploaded_files

        upload_errors = validate_spin_uploaded_files(files_map)
        if upload_errors:
            return JsonResponse(
                {
                    'success': False,
                    'status': 'validation_error',
                    'message': 'Fix the highlighted file upload issue and submit again.',
                    'errors': upload_errors,
                },
                status=400,
            )
        uploaded_files = collect_spin_uploaded_files(files_map)

    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    if isinstance(fields, dict) and payload.get('client_request_id'):
        fields.setdefault('client_request_id', payload['client_request_id'])
    group_id, group_config, auth_payload, error_response_obj = _spin_webapp_context(payload)
    if error_response_obj:
        return error_response_obj
    if not _spin_user_has_capability(
        auth_payload, 'spin.request.create', group_config=group_config,
        branch=str(fields.get('branch') or ''),
        product=str(fields.get('product_key') or fields.get('loan_product') or fields.get('product') or ''),
    ):
        return JsonResponse({'success': False, 'message': 'Your assigned SPIN role cannot create requests.'}, status=403)

    from core.services.spin_credit import process_spin_form_submission

    from core.services.workflow_data_mode import WorkflowModeChanged
    try:
        result = process_spin_form_submission(
            group_config=group_config,
            fields=fields,
            sender=_sender_from_webapp_auth(auth_payload),
            received_at=timezone.now(),
            uploaded_files=uploaded_files,
            client_request_id=payload.get('client_request_id') or fields.get('client_request_id', ''),
            actor=_spin_canonical_user(auth_payload),
            expected_mode_version=_workflow_mode_version(payload),
        )
    except WorkflowModeChanged as exc:
        return JsonResponse({'success': False, 'message': str(exc), 'code': exc.code}, status=409)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    if not result.get('idempotent_replay'):
        _send_spin_webapp_chat_reply(group_id, result)
    return JsonResponse(result, status=200 if result.get('success') else 400)


def _spin_webapp_context_get(request, *, allow_form_token: bool = True):
    from core.services.group_config import GroupRegistry
    from core.services.spin_credit import (
        is_spin_workflow,
        validate_spin_form_token,
        validate_spin_telegram_webapp_init_data,
    )
    group_id = str(request.GET.get('group_id', '')).strip()
    init_data = request.GET.get('init_data', '') or request.headers.get('X-Telegram-Init-Data', '')
    form_token = request.GET.get('form_token', '')
    is_valid, auth_error, auth_payload = validate_spin_telegram_webapp_init_data(init_data)
    if not is_valid and allow_form_token:
        token_valid, token_error = validate_spin_form_token(
            token=form_token,
            group_id=group_id,
        )
        if not token_valid:
            return group_id, None, {}, JsonResponse({'success': False, 'message': auth_error or token_error}, status=403)
        auth_payload = {}
    elif not is_valid:
        return group_id, None, {}, JsonResponse({'success': False, 'message': auth_error}, status=403)
    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not group_config or not is_spin_workflow(group_config):
        return group_id, None, auth_payload, JsonResponse({'success': False, 'message': 'This Telegram group is not configured for SPIN/CRB requests.'}, status=400)
    return group_id, group_config, auth_payload, None


@csrf_exempt
@require_http_methods(["GET"])
@miniapp_write_response
def spin_form_requests(request):
    """List SPIN/CRB requests for dashboard."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    group_id, group_config, auth_payload, error_response = _spin_webapp_context_get(
        request,
        allow_form_token=False,
    )
    if error_response:
        return error_response
    from core.services.spin_credit import (
        REQUEST_TYPE_LABELS,
        batch_review_item_summary,
        format_sheet_datetime,
        spin_request_id,
    )
    capabilities = _spin_user_capabilities(auth_payload, group_config=group_config)
    is_analyst = 'spin.request.view' in capabilities
    if not is_analyst:
        return JsonResponse(
            {'success': False, 'message': 'Only designated credit analysts can view SPIN requests.'},
            status=403,
        )
    from core.models import SpinCreditRequest
    from core.services.workflow_data_mode import (
        WORKFLOW_SPIN, operational_spin_requests, operational_spin_review_items, serialize_mode,
    )
    queryset = operational_spin_requests(SpinCreditRequest.objects.filter(group_id=group_id))
    # JSON-backed legacy branch values cannot be safely expressed as a single
    # portable ORM predicate. Evaluate each candidate against the same exact
    # grant tuple before exposing report links.
    queryset = [
        row for row in queryset.order_by('-request_datetime', '-created_at')
        if _spin_user_has_capability(
            auth_payload, 'spin.request.view', group_config=group_config, resource=row,
        )
    ]
    # This response contains CRB/SPIN report links for the authorised analyst.
    # Keep a sensitive-read event without copying report URLs into the ledger.
    from core.services.compliance_audit import record_sensitive_access
    record_sensitive_access(
        workflow='spin',
        action='spin.request.queue.view',
        subject_type='spin_request_queue',
        subject_id=str(group_id),
        actor=_spin_canonical_user(auth_payload),
        actor_label=_sender_from_webapp_auth(auth_payload),
        request_id=str(request.headers.get('X-Request-ID') or ''),
        metadata={'request_count': len(queryset), 'includes_report_links': True},
    )
    data = []
    for r in queryset:
        parsed_f = r.parsed_fields or {}
        data.append({
            'id': str(r.id),
            'request_id': spin_request_id(r),
            'request_datetime': format_sheet_datetime(r.request_datetime) if r.request_datetime else '',
            'requested_by': r.requested_by,
            'request_type': REQUEST_TYPE_LABELS.get(r.request_type, r.request_type),
            'branch': parsed_f.get('branch') or r.source_chat,
            'customer_name': r.customer_name,
            'national_id': r.national_id,
            'primary_phone': r.primary_phone,
            'secondary_phone': r.secondary_phone,
            'customer_type': r.customer_type,
            'loan_product': r.loan_product,
            'product_id': r.product_id,
            'product_version_id': str(r.product_version_id or ''),
            'product_terms': r.product_terms_snapshot,
            'product_quote': r.product_quote_snapshot,
            'product_requirements': r.product_requirement_evidence,
            'product_custom_values': r.product_custom_values,
            'requested_amount': float(r.requested_amount) if r.requested_amount is not None else 0.0,
            'tenor': r.tenor,
            'business_notes': r.business_notes,
            'code': r.code,
            'attachment_names': r.attachment_names or [],
            'media_urls': parsed_f.get('media_urls', '').split('\n') if parsed_f.get('media_urls') else [],
            'import_status': r.import_status,
            'sync_error': r.sync_error,
            'spin_report_url': parsed_f.get('spin_report_url', ''),
            'crb_report_url': parsed_f.get('crb_report_url', ''),
            'credit_analysis_report_url': parsed_f.get('credit_analysis_report_url', ''),
            'analysis_completed_at': parsed_f.get('analysis_completed_at', ''),
            'analysis_completed_by': parsed_f.get('analysis_completed_by', ''),
            'data_mode': r.data_mode,
            'is_pilot': r.data_mode == 'pilot',
            'pilot_cycle_id': str(r.pilot_cycle_id or ''),
        })
    from core.models import SpinBatchReviewItem
    batch_review_items = operational_spin_review_items(SpinBatchReviewItem.objects.filter(
        group_id=group_id,
        status='pending',
    )).order_by('-source_received_at', '-created_at')[:100]
    batch_review_items = [
        item for item in batch_review_items
        if _spin_user_has_capability(
            auth_payload, 'spin.batch.review', group_config=group_config, resource=item,
        )
    ]
    return JsonResponse({
        'success': True,
        'is_analyst': is_analyst,
        'capabilities': sorted(capabilities),
        'workflow_mode': serialize_mode(WORKFLOW_SPIN),
        'requests': data,
        'batch_review_items': [batch_review_item_summary(item) for item in batch_review_items],
    })


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def spin_form_settings(request):
    """Return settings for the verified SPIN staff member only."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid settings request.'}, status=400)
    group_id, group_config, auth_payload, error_response = _spin_webapp_context(payload, allow_form_token=False)
    if error_response:
        return error_response
    if not _spin_user_has_capability(auth_payload, 'spin.request.view', group_config=group_config):
        return JsonResponse({'success': False, 'message': 'Your assigned SPIN role cannot open settings.'}, status=403)
    actor = _spin_canonical_user(auth_payload)
    if actor is None:
        return JsonResponse({'success': False, 'message': 'Your SPIN staff account could not be resolved.'}, status=403)
    from core.services.miniapp_settings import account_summary_payload, preference_payload
    from core.services.telegram_identity import user_access
    from core.services.workflow_data_mode import WORKFLOW_SPIN, serialize_mode

    access = user_access(actor, 'spin_credit_analysis', group_configuration=group_config)
    return JsonResponse({
        'success': True,
        'data': preference_payload(actor, 'spin_credit_analysis'),
        'workflow_mode': serialize_mode(WORKFLOW_SPIN),
        'account': account_summary_payload(
            actor,
            'spin_credit_analysis',
            roles=access.get('roles') or [],
            branches=access.get('branches') or [],
            products=access.get('products') or [],
        ),
    })


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def spin_form_settings_personal(request):
    """Persist only the verified user's SPIN preferences."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid settings request.'}, status=400)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, auth_payload, error_response = _spin_webapp_context(payload, allow_form_token=False)
    if error_response:
        return error_response
    if not _spin_user_has_capability(auth_payload, 'spin.request.view', group_config=group_config):
        return JsonResponse({'success': False, 'message': 'Your assigned SPIN role cannot save settings.'}, status=403)
    actor = _spin_canonical_user(auth_payload)
    if actor is None:
        return JsonResponse({'success': False, 'message': 'Your SPIN staff account could not be resolved.'}, status=403)
    from core.services.miniapp_settings import update_preference
    try:
        return JsonResponse({'success': True, 'data': update_preference(actor, 'spin_credit_analysis', payload.get('preferences') or {})})
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def spin_form_complete(request):
    """Accept analyst completing a SPIN/CRB request and uploading reports."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    payload = request.POST.dict()
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_id, group_config, auth_payload, error_response = _spin_webapp_context(
        payload,
        allow_form_token=False,
    )
    if error_response:
        return error_response
    if not _spin_user_has_capability(auth_payload, 'spin.request.complete', group_config=group_config):
        return JsonResponse({'success': False, 'message': 'Only designated credit analysts can complete requests.'}, status=403)
    request_id = payload.get('request_id')
    if not request_id:
        return JsonResponse({'success': False, 'message': 'Request ID is required.'}, status=400)
    from core.models import SpinCreditRequest
    try:
        record = SpinCreditRequest.objects.get(id=request_id, group_id=group_id)
    except (SpinCreditRequest.DoesNotExist, ValueError):
        return JsonResponse({'success': False, 'message': 'Request not found.'}, status=404)
    if not _spin_user_has_capability(
        auth_payload, 'spin.request.complete', group_config=group_config, resource=record,
    ):
        return JsonResponse({'success': False, 'message': 'This request is outside your assigned SPIN scope.'}, status=403)
    from core.services.workflow_data_mode import WorkflowModeChanged, assert_record_writable
    try:
        assert_record_writable(
            record,
            expected_mode_version=_workflow_mode_version(payload),
        )
    except WorkflowModeChanged as exc:
        return JsonResponse({'success': False, 'message': str(exc), 'code': exc.code}, status=409)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)
    if record.import_status == 'completed':
        parsed_fields = record.parsed_fields or {}
        return JsonResponse({
            'success': True,
            'message': 'Request was already completed.',
            'spin_report_url': parsed_fields.get('spin_report_url'),
            'crb_report_url': parsed_fields.get('crb_report_url'),
            'credit_analysis_report_url': parsed_fields.get('credit_analysis_report_url'),
            'sheet_synced': True,
            'idempotent_replay': True,
        })
    from core.services.product_catalog import missing_product_requirements
    missing_requirements = missing_product_requirements(
        record.product_version, workflow='spin_credit_analysis', stage='completed',
        evidence=record.product_requirement_evidence,
    )
    if missing_requirements:
        return JsonResponse({
            'success': False,
            'message': 'Complete required product evidence before analysis completion: '
                       + ', '.join(item['label'] for item in missing_requirements),
        }, status=400)
    spin_report = request.FILES.get('spin_report')
    crb_report = request.FILES.get('crb_report')
    credit_analysis = request.FILES.get('credit_analysis')
    if not spin_report and not crb_report and not credit_analysis:
        return JsonResponse({'success': False, 'message': 'At least one report file must be uploaded.'}, status=400)
    sender_name = _sender_from_webapp_auth(auth_payload) or 'Credit Analyst'
    from core.services.spin_credit import record_spin_event, upload_report, update_spin_request_in_sheet, spin_request_id
    spin_url = upload_report(group_config, spin_report, 'spin_report', sender_name, record.national_id) if spin_report else None
    crb_url = upload_report(group_config, crb_report, 'crb_report', sender_name, record.national_id) if crb_report else None
    analysis_url = upload_report(group_config, credit_analysis, 'credit_analysis_report', sender_name, record.national_id) if credit_analysis else None
    if not record.parsed_fields:
        record.parsed_fields = {}
    if spin_url:
        record.parsed_fields['spin_report_url'] = spin_url
    if crb_url:
        record.parsed_fields['crb_report_url'] = crb_url
    if analysis_url:
        record.parsed_fields['credit_analysis_report_url'] = analysis_url
    record.parsed_fields['analysis_completed_at'] = timezone.now().isoformat()
    record.parsed_fields['analysis_completed_by'] = sender_name
    record.parsed_fields['credit_analyst_name'] = sender_name
    record.import_status = 'completed'
    record.save(update_fields=['parsed_fields', 'import_status', 'updated_at'])
    record_spin_event(
        record,
        action='spin.request.completed',
        actor=_spin_canonical_user(auth_payload),
        actor_label=sender_name,
        request_id=str(payload.get('client_request_id') or ''),
        source_event_id=f'{record.pk}:completed:{record.updated_at.isoformat()}',
        after_values={'import_status': record.import_status, 'reports_uploaded': len([item for item in (spin_url, crb_url, analysis_url) if item])},
        metadata={'report_types': [name for name, url in (('spin', spin_url), ('crb', crb_url), ('credit_analysis', analysis_url)) if url]},
    )
    sheet_updates = {
        'analysis_status': 'Completed',
        'credit_analyst_name': sender_name,
    }
    url_lines = []
    if spin_url:
        url_lines.append(f"SPIN: {spin_url}")
    if crb_url:
        url_lines.append(f"CRB: {crb_url}")
    if analysis_url:
        url_lines.append(f"Analysis: {analysis_url}")
    if url_lines:
        sheet_updates['analyst_response'] = '\n'.join(url_lines)
    sheet_synced = update_spin_request_in_sheet(group_config, record, sheet_updates)
    tg_lines = [
        'SPIN/CRB ANALYSIS COMPLETED',
        '',
        f"Request ID: {spin_request_id(record)}",
        f"Customer: {record.customer_name}",
        f"Completed by: {sender_name}",
        '',
        'Reports Uploaded:'
    ]
    if spin_url:
        tg_lines.append(f"- SPIN Report: {spin_url}")
    if crb_url:
        tg_lines.append(f"- CRB Report: {crb_url}")
    if analysis_url:
        tg_lines.append(f"- Credit Analysis: {analysis_url}")
    _post_telegram_reply(chat_id=group_config.group_id, message_data={}, text='\n'.join(tg_lines))
    return JsonResponse({
        'success': True,
        'message': 'Request marked completed and reports synced to sheets.',
        'spin_report_url': spin_url,
        'crb_report_url': crb_url,
        'credit_analysis_report_url': analysis_url,
        'sheet_synced': sheet_synced
    })


@csrf_exempt
@require_http_methods(["POST", "PATCH"])
@miniapp_write_response
def spin_form_review_update(request):
    """Apply corrections for a SPIN/CRB request that needs import review."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid request body.'}, status=400)

    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error

    group_id, group_config, auth_payload, error_response = _spin_webapp_context(
        payload,
        allow_form_token=False,
    )
    if error_response:
        return error_response

    if not _spin_user_has_capability(auth_payload, 'spin.request.review', group_config=group_config):
        return JsonResponse(
            {'success': False, 'message': 'Only designated credit analysts can update SPIN reviews.'},
            status=403,
        )

    request_id = str(payload.get('request_id') or '').strip()
    if not request_id:
        return JsonResponse({'success': False, 'message': 'Request ID is required.'}, status=400)

    from core.models import SpinCreditRequest
    from core.services.spin_credit import update_spin_review_request

    try:
        record = SpinCreditRequest.objects.get(id=request_id, group_id=group_id)
    except (SpinCreditRequest.DoesNotExist, ValueError):
        return JsonResponse({'success': False, 'message': 'Request not found.'}, status=404)
    if not _spin_user_has_capability(
        auth_payload, 'spin.request.review', group_config=group_config, resource=record,
    ):
        return JsonResponse({'success': False, 'message': 'This request is outside your assigned SPIN scope.'}, status=403)
    from core.services.workflow_data_mode import WorkflowModeChanged, assert_record_writable
    try:
        assert_record_writable(
            record,
            expected_mode_version=_workflow_mode_version(payload),
        )
    except WorkflowModeChanged as exc:
        return JsonResponse({'success': False, 'message': str(exc), 'code': exc.code}, status=409)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)

    result = update_spin_review_request(
        group_config=group_config,
        record=record,
        fields=payload.get('fields') or payload,
        actor=_spin_canonical_user(auth_payload),
        actor_label=_sender_from_webapp_auth(auth_payload),
        request_id=str(payload.get('client_request_id') or ''),
    )
    status = 200 if result.get('success') else 400
    if result.get('status') == 'not_found':
        status = 404
    return JsonResponse(result, status=status)


@csrf_exempt
@require_http_methods(["POST"])
@miniapp_write_response
def spin_batch_review_resolve(request):
    """Resolve or reject an uncertain SPIN message retained from a WhatsApp batch."""
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return _spin_cutover_response()
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'success': False, 'message': 'Invalid request body.'}, status=400)

    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error

    group_id, group_config, auth_payload, error_response = _spin_webapp_context(
        payload,
        allow_form_token=False,
    )
    if error_response:
        return error_response
    if not _spin_user_has_capability(auth_payload, 'spin.batch.review', group_config=group_config):
        return JsonResponse(
            {'success': False, 'message': 'Only designated credit analysts can resolve SPIN review items.'},
            status=403,
        )
    item_id = str(payload.get('item_id') or '').strip()
    if not item_id:
        return JsonResponse({'success': False, 'message': 'Batch review item is required.'}, status=400)

    from core.models import SpinBatchReviewItem
    from core.services.spin_credit import resolve_spin_batch_review_item
    try:
        item = SpinBatchReviewItem.objects.get(id=item_id, group_id=group_id)
    except (SpinBatchReviewItem.DoesNotExist, ValueError):
        return JsonResponse({'success': False, 'message': 'Batch review item not found.'}, status=404)
    if not _spin_user_has_capability(
        auth_payload, 'spin.batch.review', group_config=group_config, resource=item,
    ):
        return JsonResponse({'success': False, 'message': 'This review item is outside your assigned SPIN scope.'}, status=403)
    from core.services.workflow_data_mode import WorkflowModeChanged, assert_record_writable
    try:
        assert_record_writable(
            item,
            expected_mode_version=_workflow_mode_version(payload),
        )
    except WorkflowModeChanged as exc:
        return JsonResponse({'success': False, 'message': str(exc), 'code': exc.code}, status=409)
    except ValueError as exc:
        return JsonResponse({'success': False, 'message': str(exc)}, status=400)

    result = resolve_spin_batch_review_item(
        group_config=group_config,
        item=item,
        fields=payload.get('fields') or {},
        reviewed_by=_sender_from_webapp_auth(auth_payload) or 'SPIN staff',
        action=str(payload.get('action') or 'resolve'),
    )
    return JsonResponse(result, status=200 if result.get('success') else 400)



def _spin_user_payload(auth_payload: dict) -> dict:
    user_json = (auth_payload or {}).get('user')
    if not user_json:
        return {}
    try:
        value = json.loads(user_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _spin_canonical_user(auth_payload: dict):
    """Resolve the verified Telegram identity already used for SPIN access."""
    user_payload = _spin_user_payload(auth_payload)
    if not user_payload:
        return None
    from core.services.telegram_identity import identity_from_user_payload, resolve_or_bind_telegram_user

    return resolve_or_bind_telegram_user(identity_from_user_payload(user_payload))


def _spin_user_capabilities(auth_payload: dict, *, group_config=None) -> set[str]:
    """Resolve SPIN capabilities from the canonical user and scoped grant."""
    if not getattr(settings, 'SPIN_WEBAPP_REQUIRE_TELEGRAM_AUTH', True):
        # Local/test mode keeps the existing permissive behavior without
        # weakening production Telegram identity enforcement.
        from core.services.telegram_auth import authentication_bypass_allowed
        from core.services.workflow_capabilities import capabilities_for_workflow
        if authentication_bypass_allowed():
            return {item.key for item in capabilities_for_workflow('spin_credit_analysis')}
        return set()
    user_payload = _spin_user_payload(auth_payload)
    if user_payload:
        from core.services.telegram_identity import (
            identity_from_user_payload,
            resolve_or_bind_telegram_user,
            user_access,
        )
        canonical_user = resolve_or_bind_telegram_user(identity_from_user_payload(user_payload))
        access = user_access(
            canonical_user,
            'spin_credit_analysis',
            group_configuration=group_config,
        ) if canonical_user else None
        if access and access.get('authorized'):
            from core.services.workflow_capabilities import effective_capability_keys
            return effective_capability_keys(canonical_user, 'spin_credit_analysis', access=access)
    return set()


def _spin_user_has_capability(
    auth_payload: dict,
    capability: str,
    *,
    group_config=None,
    resource=None,
    branch: str = '',
    product: str = '',
) -> bool:
    if not getattr(settings, 'SPIN_WEBAPP_REQUIRE_TELEGRAM_AUTH', True):
        from core.services.telegram_auth import authentication_bypass_allowed
        if not authentication_bypass_allowed():
            return False
        return capability in _spin_user_capabilities(auth_payload, group_config=group_config)
    canonical_user = _spin_canonical_user(auth_payload)
    if canonical_user is None:
        return False
    from core.services.telegram_identity import user_access
    from core.services.workflow_access import workflow_access_decision
    access = user_access(canonical_user, 'spin_credit_analysis', group_configuration=group_config)
    return workflow_access_decision(
        canonical_user, 'spin_credit_analysis', capability, access=access,
        resource=resource, branch=branch, product=product,
        group_configuration=group_config,
    ).allowed


def _spin_user_is_designated_analyst(auth_payload: dict, *, group_config=None) -> bool:
    """Compatibility helper for older callers; now checks the view capability."""
    return _spin_user_has_capability(auth_payload, 'spin.request.view', group_config=group_config)


def _spin_webapp_context(payload: dict, *, allow_form_token: bool = True):
    from core.services.group_config import GroupRegistry
    from core.services.spin_credit import (
        is_spin_workflow,
        validate_spin_form_token,
        validate_spin_telegram_webapp_init_data,
    )

    group_id = str((payload or {}).get('group_id', '')).strip()
    is_valid, auth_error, auth_payload = validate_spin_telegram_webapp_init_data(
        (payload or {}).get('init_data', '')
    )
    if not is_valid and allow_form_token:
        token_valid, token_error = validate_spin_form_token(
            token=(payload or {}).get('form_token', ''),
            group_id=group_id,
        )
        if not token_valid:
            return (
                group_id,
                None,
                {},
                JsonResponse({'success': False, 'message': auth_error or token_error}, status=403),
            )
        auth_payload = {}
    elif not is_valid:
        return (
            group_id,
            None,
            {},
            JsonResponse({'success': False, 'message': auth_error}, status=403),
        )

    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not group_config or not is_spin_workflow(group_config):
        return (
            group_id,
            None,
            auth_payload,
            JsonResponse(
                {'success': False, 'message': 'This Telegram group is not configured for SPIN/CRB requests.'},
                status=400,
            ),
        )
    return group_id, group_config, auth_payload, None


def _send_spin_webapp_chat_reply(group_id: str, result: dict) -> None:
    if not group_id:
        return
    if result.get('success'):
        lines = [
            'SPIN request submitted ✅',
            '',
            'The request has been received and sent to the credit team for review.',
        ]
        if result.get('request_id'):
            lines.extend(['', f"Request: {result['request_id']}"])
    else:
        lines = [
            'SPIN request needs attention ⚠️',
            '',
            "The request couldn't be submitted because some information is missing or incorrect.",
        ]
        fields = _spin_attention_fields(result)
        lines.extend(['', 'Please check:'])
        lines.extend(f'• {field}' for field in fields)
        lines.extend(['', 'Open SPIN / CRB to fix and resubmit.'])
    _post_telegram_reply(chat_id=group_id, message_data={}, text='\n'.join(lines))


def _spin_attention_fields(result: dict) -> list[str]:
    """Translate validation details into safe, actionable Telegram labels."""
    text = ' '.join([
        str(result.get('message') or ''),
        *(str(item) for item in (result.get('errors') or [])),
    ]).lower()
    candidates = (
        (('phone', 'mobile'), 'Customer phone number'),
        (('national id', 'national_id'), 'Customer National ID'),
        (('document', 'attachment', 'report'), 'Required identification document'),
        (('branch',), 'Branch'),
        (('product',), 'Product'),
        (('customer name', 'customer_name'), 'Customer name'),
    )
    labels = [label for keywords, label in candidates if any(key in text for key in keywords)]
    return labels[:4] or ['Required request information']

@csrf_exempt
@require_http_methods(["POST"])
def telegram_webhook(request):
    """
    Receive a Telegram webhook update.

    Validates the payload, routes to the appropriate handler, and replies
    to the Telegram chat with a human-readable status message.
    """
    try:
        # 1. Request size guard
        try:
            validate_request_size(request)
        except ValidationError as exc:
            return error_response(exc.message, exc.code, exc.status_code)

        # 2. JSON parsing
        try:
            body = json.loads(request.body)
        except json.JSONDecodeError as exc:
            logger.warning(f"Invalid JSON in webhook: {request.body[:100]}")
            return error_response(
                'Invalid JSON in request body',
                code='INVALID_JSON',
                status_code=400,
                details=str(exc),
            )

        # 3. Payload structure
        try:
            validate_webhook_payload(body)
        except ValidationError as exc:
            return error_response(exc.message, exc.code, exc.status_code)

        # 4. Webhook secret check. It is optional only for local/test usage.
        webhook_secret = getattr(settings, 'TELEGRAM_WEBHOOK_SECRET', '')
        if not webhook_secret and not getattr(settings, 'DEBUG', False):
            logger.error("TELEGRAM_WEBHOOK_SECRET is required when DEBUG=False")
            return error_response(
                'Telegram webhook is not configured.',
                code='WEBHOOK_SECRET_REQUIRED',
                status_code=503,
            )
        if webhook_secret:
            provided = (
                request.headers.get('X-Telegram-Bot-Api-Secret-Token')
                or request.headers.get('X-Telegram-Webhook-Secret', '')
            )
            if not hmac.compare_digest(str(provided), str(webhook_secret)):
                logger.warning("Invalid webhook secret")
                return error_response(
                    'Unauthorized: Invalid webhook secret',
                    code='UNAUTHORIZED',
                    status_code=401,
                )

        # 5. Route by update type
        for key in ('message', 'channel_post'):
            if key in body:
                try:
                    validate_message_fields(body[key])
                    onboarding_result = _process_new_chat_members(body[key])
                    if onboarding_result:
                        if onboarding_result.get('status') == 'command':
                            _send_telegram_reply(body[key], onboarding_result)
                        return success_response(onboarding_result)
                    result = _process_telegram_message(body[key])
                    _send_telegram_reply(body[key], result)
                    if result.get('status') == 'partial':
                        warnings = result.get('warnings') or (
                            [result['error']] if result.get('error') else None
                        )
                        return partial_response(result, warnings=warnings)
                    return success_response(result)
                except ValidationError as exc:
                    return error_response(exc.message, exc.code, exc.status_code)

        # Silently ignore unhandled update types (edited_message, etc.)
        logger.debug(f"Ignored update type(s): {list(body.keys())}")
        return success_response({'ignored': True}, message='Update type not processed')

    except Exception as exc:
        logger.error(f"Unhandled error in webhook: {exc}", exc_info=True)
        return error_response(
            'Internal server error',
            code='INTERNAL_ERROR',
            status_code=500,
            details=str(exc),
        )


# ---------------------------------------------------------------------------
# Internal message processing
# ---------------------------------------------------------------------------

def _process_new_chat_members(message_data: dict) -> dict | None:
    members = message_data.get('new_chat_members') or []
    if not members:
        return None
    group_id = str(message_data.get('chat', {}).get('id', ''))
    if not group_id:
        return {'status': 'ignored', 'reason': 'New member update missing chat.id'}
    human_members = [
        member for member in members
        if isinstance(member, dict) and not member.get('is_bot')
    ]
    if not human_members:
        return {'status': 'ignored', 'reason': 'Only bot members joined'}

    from core.services.staff_telegram_onboarding import record_governed_group_join

    public_welcome_members = []
    governed_count = 0
    for member in human_members:
        if record_governed_group_join(
            telegram_id=str(member.get('id') or ''), group_id=group_id,
        ):
            governed_count += 1
        else:
            public_welcome_members.append(member)
    if governed_count == len(human_members):
        return {
            'status': 'ignored',
            'reason': 'Governed staff onboarding already sent a private welcome',
            'onboarded_members': governed_count,
        }
    if governed_count:
        human_members = public_welcome_members

    from core.services.group_config import GroupRegistry
    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not group_config:
        return {'status': 'ignored', 'reason': 'Group is not configured'}
    try:
        from core.services.telegram_launchers import preview_group_launcher
        launcher = preview_group_launcher(group_config)
    except Exception as exc:
        logger.warning('Could not build onboarding launcher for group %s: %s', group_id, exc, exc_info=True)
        return {'status': 'ignored', 'reason': 'No onboarding launcher configured'}

    names = ', '.join(_telegram_member_display_name(member) for member in human_members[:3])
    if len(human_members) > 3:
        names += f' and {len(human_members) - 3} more'
    text = (
        f"Welcome, {names}! 👋\n\n"
        "These are the JBL tools available in this group.\n\n"
        "Select a tool below to get started."
    )
    return {
        'status': 'command',
        'reply_text': text,
        'reply_markup': launcher.get('reply_markup'),
        'onboarded_members': len(human_members),
    }


def _telegram_member_display_name(member: dict) -> str:
    first = str(member.get('first_name') or '').strip()
    last = str(member.get('last_name') or '').strip()
    username = str(member.get('username') or '').strip().lstrip('@')
    name = ' '.join(part for part in [first, last] if part).strip()
    return name or (f'@{username}' if username else 'new team member')


def _process_telegram_message(message_data: dict) -> dict:
    """
    Route a single Telegram message through the processing pipeline.

    Extracts group_id from chat.id, resolves the correct sheet via
    GroupRegistry, then delegates to _process_single_message().
    """
    try:
        group_id = str(message_data.get('chat', {}).get('id', ''))
        if not group_id:
            logger.error("Message has no chat.id - cannot route to group")
            return {'status': 'error', 'error': 'Message missing chat information'}

        telegram_message_id = str(message_data.get('message_id', ''))
        sender = _extract_sender_name(message_data)
        raw_content = _extract_message_content(message_data)
        content = _extract_tagged_message_content(message_data)
        command_content = content if content is not None else raw_content
        has_image = _detect_image(message_data)
        received_at = _extract_timestamp(message_data)
        reply_to_id = str(
            message_data.get('reply_to_message', {}).get('message_id', '')
        )

        from core.services.group_config import GroupRegistry
        group_config = GroupRegistry.get_instance().get_group(group_id)

        if _looks_like_portal_command(command_content):
            logger.info("Routing /portal command for group %s from message %s", group_id, telegram_message_id)
            return _process_portal_command(group_config, sender, telegram_message_id)

        if _looks_like_origination_command(command_content):
            logger.info("Routing /origination command for group %s from message %s", group_id, telegram_message_id)
            return _process_origination_command()

        if not group_config and _looks_like_fcaup_command(command_content):
            logger.warning(
                "Ignoring /fcaup command for unconfigured group %s message %s",
                group_id,
                telegram_message_id,
            )
            return {
                'status': 'command',
                'reply_text': (
                    "FCA upload is not configured for this group.\n"
                    "Ask an admin to add this Telegram group in Django Admin, "
                    "then select the Jawabu HomeBiogas or Order Approval workflow."
                ),
            }
        if group_config:
            from core.services.jawabu import is_jawabu_workflow
            from core.services.spin_credit import is_spin_workflow
            from core.services.tat_tracker import is_tat_tracker_workflow
            from core.services.order_approval import (
                handle_order_approval_message,
                is_order_approval_workflow,
            )
            if _looks_like_fcaup_command(command_content):
                logger.info(
                    "Routing /fcaup command for group %s from message %s",
                    group_id,
                    telegram_message_id,
                )
                return _process_fcaup_command(
                    group_config=group_config,
                    message_data=message_data,
                    sender=sender,
                    telegram_message_id=telegram_message_id,
                )
            if is_spin_workflow(group_config):
                if content is None:
                    logger.debug(
                        f"Ignoring SPIN message {telegram_message_id}: bot was not tagged"
                    )
                    return {
                        'status': 'ignored',
                        'reason': 'Bot was not tagged',
                        'message_id': telegram_message_id,
                    }
                if _looks_like_spin_form_command(content):
                    return _process_spin_form_command(
                        group_config=group_config,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if _looks_like_batch_command(content):
                    return _process_spin_batch_command(
                        group_config=group_config,
                        message_data=message_data,
                        command_content=content,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                from core.services.commands import handle_bot_command
                command_result = handle_bot_command(
                    content,
                    group_id,
                    sender=sender,
                    telegram_message_id=telegram_message_id,
                    telegram_user=message_data.get('from') or {},
                )
                if command_result:
                    return command_result
                return {
                    'status': 'command',
                    'reply_text': (
                        "This group is configured for SPIN/CRB requests.\n"
                        "Send @bot /spin to open the request form, or @bot /batch with a WhatsApp .txt/.zip export."
                    ),
                }

            if is_jawabu_workflow(group_config):
                if content is None:
                    logger.debug(
                        f"Ignoring Jawabu message {telegram_message_id}: "
                        "bot was not tagged"
                    )
                    return {
                        'status': 'ignored',
                        'reason': 'Bot was not tagged',
                        'message_id': telegram_message_id,
                    }
                if _looks_like_fcaup_command(command_content):
                    return _process_fcaup_command(
                        group_config=group_config,
                        message_data=message_data,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if _looks_like_sysup_command(content):
                    return _process_jawabu_sysup_command(
                        group_config=group_config,
                        message_data=message_data,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if _looks_like_farmup_command(content):
                    return _process_jawabu_farmup_command(
                        group_config=group_config,
                        message_data=message_data,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if _looks_like_batch_command(content):
                    return _process_jawabu_batch_command(
                        group_config=group_config,
                        message_data=message_data,
                        command_content=content,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                from core.services.commands import handle_bot_command
                command_result = handle_bot_command(
                    content,
                    group_id,
                    sender=sender,
                    telegram_message_id=telegram_message_id,
                    telegram_user=message_data.get('from') or {},
                )
                if command_result:
                    return command_result
                return {
                    'status': 'command',
                    'reply_text': (
                        "This group is configured for Jawabu HomeBiogas imports.\n"
                        "Send @bot /spin to open the request form, or @bot /batch with a WhatsApp .txt/.zip export."
                    ),
                }
            if is_tat_tracker_workflow(group_config):
                if content is None:
                    logger.debug(
                        f"Ignoring TAT Tracker message {telegram_message_id}: bot was not tagged"
                    )
                    return {
                        'status': 'ignored',
                        'reason': 'Bot was not tagged',
                        'message_id': telegram_message_id,
                    }
                if _looks_like_tat_tracker_command(content):
                    return _process_tat_tracker_command(
                        group_config=group_config,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if _looks_like_tat_batch_format_command(content):
                    from core.services.tat_tracker import tat_batch_format_message
                    return {
                        'status': 'command',
                        'reply_text': tat_batch_format_message(),
                    }
                if _looks_like_batch_command(content):
                    return _process_tat_batch_command(
                        group_config=group_config,
                        message_data=message_data,
                        command_content=content,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                from core.services.commands import handle_bot_command
                command_result = handle_bot_command(
                    content,
                    group_id,
                    sender=sender,
                    telegram_message_id=telegram_message_id,
                    telegram_user=message_data.get('from') or {},
                )
                if command_result:
                    return command_result
                return {
                    'status': 'command',
                    'reply_text': (
                        "This group is configured for the TAT Tracker.\n"
                        "Send @bot /tat to open the tracker Mini App, @bot /tatbatch for batch format, or @bot /batch to upload BRO cases."
                    ),
                }
            if is_order_approval_workflow(group_config):
                if _looks_like_fcaup_command(command_content):
                    return _process_fcaup_command(
                        group_config=group_config,
                        message_data=message_data,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if content is not None and _looks_like_fca_batch_command(content):
                    return _process_fca_batch_command(
                        group_config=group_config,
                        message_data=message_data,
                        sender=sender,
                        telegram_message_id=telegram_message_id,
                    )
                if not getattr(settings, 'ORDER_APPROVAL_WEBAPP_ENABLED', False):
                    return {
                        'status': 'command',
                        'reply_text': 'Order Approval has been archived and is no longer available.',
                    }
                if content is None and not (reply_to_id and has_image):
                    logger.debug(
                        f"Ignoring order approval message {telegram_message_id}: "
                        "bot was not tagged"
                    )
                    return {
                        'status': 'ignored',
                        'reason': 'Bot was not tagged',
                        'message_id': telegram_message_id,
                    }
                return handle_order_approval_message(
                    group_config=group_config,
                    message_data=message_data,
                    content=content or '',
                    sender=sender,
                    received_at=received_at,
                )
            if content is not None and _looks_like_order_approval_content(content):
                workflow_type = (group_config.workflow or {}).get('type') or 'not set'
                logger.warning(
                    "Order approval-shaped message received in group %s, "
                    "but workflow.type is %r",
                    group_id,
                    workflow_type,
                )
                return {
                    'status': 'command',
                    'reply_text': (
                        "This group is not configured for Order Approval updates.\n"
                        f"Current workflow: {workflow_type}\n"
                        "Ask an admin to open this group in Django Admin and set "
                        "Workflow preset to Order Approval, then save."
                    ),
                }

        update_content = content if content is not None else raw_content
        if group_config and _looks_like_fcaup_command(update_content):
            logger.info(
                "Routing /fcaup command from fallback for group %s message %s",
                group_id,
                telegram_message_id,
            )
            return _process_fcaup_command(
                group_config=group_config,
                message_data=message_data,
                sender=sender,
                telegram_message_id=telegram_message_id,
            )
        complaint_workflow = False
        if group_config:
            from core.services.complaint_cases import is_complaint_workflow
            complaint_workflow = is_complaint_workflow(group_config)
        if complaint_workflow and _looks_like_status_update(update_content):
            return {
                'status': 'command',
                'reply_text': 'Use the Complaint Cases Mini App to update complaint status.',
            }
        if reply_to_id and _looks_like_status_update(update_content):
            from core.services.case_updates import handle_case_status_reply
            update_result = handle_case_status_reply(
                group_id=group_id,
                reply_to_telegram_message_id=reply_to_id,
                update_telegram_message_id=telegram_message_id,
                sender=sender,
                content=update_content,
                reply_to_text=_extract_message_content(
                    message_data.get('reply_to_message', {})
                ),
                telegram_user=message_data.get('from') or {},
            )
            if update_result:
                return update_result

        if content is None:
            logger.debug(f"Ignoring message {telegram_message_id}: bot was not tagged")
            return {
                'status': 'ignored',
                'reason': 'Bot was not tagged',
                'message_id': telegram_message_id,
            }

        if not content:
            logger.warning(f"No content in message {telegram_message_id}")
            return {
                'status': 'skipped',
                'reason': 'No message content after bot mention',
                'message_id': telegram_message_id,
            }

        if _looks_like_status_update(content):
            return {
                'status': 'command',
                'reply_text': (
                    "To update a case, reply to the original case message with "
                    "Status: ... or use /update MSG_ID Status: ..."
                ),
            }

        from core.services.commands import handle_bot_command
        if _looks_like_batch_command(content):
            return _process_whatsapp_batch_command(
                message_data=message_data,
                command_content=content,
                sender=sender,
                received_at=received_at,
                group_id=group_id,
                telegram_message_id=telegram_message_id,
            )

        command_result = handle_bot_command(
            content,
            group_id,
            sender=sender,
            telegram_message_id=telegram_message_id,
            telegram_user=message_data.get('from') or {},
        )
        if command_result:
            return command_result

        if complaint_workflow:
            return {
                'status': 'command',
                'reply_text': (
                    'Complaint intake through Telegram messages and batch uploads is retired. '
                    'Use the Complaint Cases Mini App to record a complaint.'
                ),
            }

        messages = _split_if_batch(content, sender, has_image, received_at)

        if len(messages) > 1:
            results = []
            for i, msg in enumerate(messages):
                result = _process_single_message(
                    telegram_message_id=f"{telegram_message_id}_{i}",
                    content=msg['content'],
                    sender=msg['sender'],
                    has_image=has_image,
                    received_at=received_at,
                    group_id=group_id,
                    source_telegram_message_id=telegram_message_id,
                    batch_index=i,
                )
                results.append(result)

            return {
                'status': 'batch_processed',
                'total': len(messages),
                'success': sum(1 for r in results if r.get('status') == 'success'),
                'duplicates': sum(1 for r in results if r.get('status') == 'duplicate'),
                'rejected': sum(1 for r in results if r.get('status') == 'rejected'),
                'results': results,
            }

        return _process_single_message(
            telegram_message_id=telegram_message_id,
            content=content,
            sender=sender,
            has_image=has_image,
            received_at=received_at,
            group_id=group_id,
            source_telegram_message_id=telegram_message_id,
        )

    except Exception as exc:
        logger.error(f"Error processing Telegram message: {exc}", exc_info=True)
        return {'status': 'error', 'error': 'Message could not be processed'}


def _looks_like_batch_command(content: str) -> bool:
    return bool(re.match(r'^/batch(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_tat_batch_format_command(content: str) -> bool:
    return bool(re.match(r'^/tatbatch(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_fca_batch_command(content: str) -> bool:
    return bool(re.match(r'^/batchfca(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_fcaup_command(content: str) -> bool:
    return bool(re.search(r'(?:^|\s)/fcaup(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_farmup_command(content: str) -> bool:
    return bool(re.match(r'^/farmup(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_sysup_command(content: str) -> bool:
    return bool(re.match(r'^/sysup(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_spin_form_command(content: str) -> bool:
    return bool(re.match(r'^/(?:spin|form)(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))

def _looks_like_tat_tracker_command(content: str) -> bool:
    return bool(re.match(r'^/(?:tat|tracker)(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _process_whatsapp_batch_command(
    message_data: dict,
    command_content: str,
    sender: str,
    received_at: datetime,
    group_id: str,
    telegram_message_id: str,
) -> dict:
    return {
        'status': 'command',
        'reply_text': (
            'Complaint batch imports are retired. '
            'Use the Complaint Cases Mini App to record each complaint.'
        ),
    }


def _archived_process_whatsapp_batch_command(
    message_data: dict,
    command_content: str,
    sender: str,
    received_at: datetime,
    group_id: str,
    telegram_message_id: str,
) -> dict:
    """Historical implementation retained only to explain archived records."""
    from core.services.telegram_identity import identity_from_user_payload, resolve_or_bind_telegram_user

    telegram_actor = resolve_or_bind_telegram_user(
        identity_from_user_payload(message_data.get('from') or {})
    )
    if not telegram_actor or not telegram_actor.is_active or not telegram_actor.is_superuser:
        return {
            'status': 'command',
            'reply_text': 'Complaint batch imports are restricted to an active Django Superuser.',
        }
    payload = _batch_command_payload(command_content)
    if message_data.get('document') and not _looks_like_whatsapp_export_payload(payload):
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {
                'status': 'command',
                'reply_text': document_error,
            }
    elif not payload:
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {
                'status': 'command',
                'reply_text': document_error,
            }

    if not payload:
        return {
            'status': 'command',
            'reply_text': (
                "Send a WhatsApp export as a .txt file with:\n"
                "@bot /batch\n\n"
                "Or paste the export text after /batch.\n"
                "Only complete complaint entries are saved."
            ),
        }

    from core.services.parser import analyze_whatsapp_export

    analysis = analyze_whatsapp_export(payload)
    entries = analysis.get('entries') or []
    if not entries:
        return {
            'status': 'command',
            'reply_text': (
                "No WhatsApp export messages were found.\n"
                "Expected lines like:\n"
                "23/05/2026, 12:46 - Staff Name: CUSTOMER COMPLAIN..."
            ),
        }
    configured_max = int(getattr(settings, 'WHATSAPP_BATCH_MAX_MESSAGES', 0) or 0)
    if configured_max > 0 and len(entries) > configured_max:
        return {
            'status': 'command',
            'reply_text': (
                f'This export contains {len(entries)} messages; the configured maximum is '
                f'{configured_max}. Nothing was queued. Split the export and send each part once.'
            ),
        }

    from core.services.complaint_imports import (
        ComplaintImportAuthorizationError,
        ComplaintImportConflict,
        reserve_complaint_import_batch,
    )
    source_hash = hashlib.sha256(payload.encode('utf-8')).hexdigest()
    try:
        reservation = reserve_complaint_import_batch(
            actor=telegram_actor,
            group_id=group_id,
            source_telegram_message_id=telegram_message_id,
            telegram_user_id=str((message_data.get('from') or {}).get('id') or ''),
            source_hash=source_hash,
            source_count=len(entries),
            entries=entries,
            fallback_sender=sender,
            fallback_received_at=received_at,
            analysis_snapshot=analysis,
        )
    except ComplaintImportAuthorizationError as exc:
        return {'status': 'command', 'reply_text': str(exc)}
    except ComplaintImportConflict as exc:
        return {'status': 'command', 'reply_text': str(exc)}
    import_batch = reservation.batch
    if reservation.already_processing:
        return {
            'status': 'command',
            'reply_text': (
                'This complaint batch is already being processed. '
                'The bot will reply when it finishes.'
            ),
        }
    if reservation.already_completed:
        return {
            'status': 'command',
            'reply_text': (
                'This complaint batch was already processed.\n'
                f'Created: {import_batch.created_count}\nMatched existing: {import_batch.matched_count}'
            ),
        }

    return {
        'status': 'command',
        'reply_text': (
            "WhatsApp complaint import queued.\n"
            f"Export messages reserved: {len(entries)}\n"
            "Each entry is durably saved for processing. The bot will reply "
            "again after the scheduled runner completes the import."
        ),
    }


def _batch_append_case_results(results: list[dict], group_id: str) -> dict:
    """Append successfully stored case batch rows to Sheets in one request."""
    parsed_ids = [
        item.get('parsed_message_id')
        for item in results
        if item.get('status') in {'success', 'partial'} and item.get('parsed_message_id')
    ]
    if not parsed_ids:
        return {'status': 'skipped', 'row_count': 0, 'errors': []}

    try:
        from core.models import ParsedMessage
        from core.services.group_config import GroupRegistry
        from core.services.sheets import batch_append_messages

        group_config = GroupRegistry.get_instance().get_group(group_id)
        if not group_config:
            raise RuntimeError('Group is not configured for sheet sync.')

        parsed_messages = list(
            ParsedMessage.objects.filter(pk__in=parsed_ids).order_by(
                'processed_message__raw_message__batch_index',
                'created_at',
            )
        )
        result = batch_append_messages(
            parsed_messages,
            sheet_id=group_config.sheet_id,
            sheet_name=group_config.sheet_name,
            sheet_schema=group_config.sheet_schema_config,
        )
        failure_details = result.get('failure_details') or {}
        failed_ids = set(failure_details.keys())
        for item in results:
            if item.get('message_id') in failed_ids:
                item['status'] = 'partial'
                item['error'] = failure_details[item['message_id']]
        return {
            'status': 'success' if not failed_ids else 'partial',
            'row_count': len(parsed_messages),
            'synced_count': len(result.get('synced_message_ids') or []),
            'failed_count': len(failed_ids),
            'errors': list(failure_details.values())[:3],
        }
    except Exception as exc:
        logger.warning(
            'Case batch sheet append failed for group %s: %s',
            group_id,
            exc,
            exc_info=True,
        )
        try:
            from django.db.models import F
            from core.models import ParsedMessage
            ParsedMessage.objects.filter(pk__in=parsed_ids).update(
                sync_attempts=F('sync_attempts') + 1,
                last_sync_error=str(exc),
            )
        except Exception:
            logger.debug('Could not mark case batch sheet append failure on parsed rows.', exc_info=True)
        for item in results:
            if item.get('status') == 'success' and item.get('parsed_message_id'):
                item['status'] = 'partial'
                item['error'] = str(exc)
        return {
            'status': 'error',
            'row_count': len(parsed_ids),
            'synced_count': 0,
            'failed_count': len(parsed_ids),
            'errors': [str(exc)],
        }


def _sync_case_sheet_for_batch(group_id: str, delete_missing: bool) -> dict:
    """Return a compatibility marker; Sheet rows are never imported."""
    return {
        'status': 'disabled',
        'code': 'SHEET_IMPORT_DISABLED',
        'group_id': str(group_id or ''),
        'errors': ['SHEET_IMPORT_DISABLED'],
    }



def _process_jawabu_farmup_command(
    group_config,
    message_data: dict,
    sender: str,
    telegram_message_id: str,
) -> dict:
    csv_text, filename, document_error = _download_telegram_csv_document(message_data)
    if document_error:
        return {'status': 'command', 'reply_text': document_error}
    if not csv_text:
        return {
            'status': 'command',
            'reply_text': (
                "Attach the Jawabu Farmers CSV and send:\n"
                "@bot /farmup\n\n"
                "The bot will open a review form before anything is written to master data."
            ),
        }

    from core.services.jawabu_master import (
        build_farmup_mini_app_url,
        build_farmup_review_url,
        create_farmup_review_batch,
    )

    batch, stats = create_farmup_review_batch(
        group_id=group_config.group_id,
        telegram_message_id=telegram_message_id,
        sender=sender,
        source_filename=filename,
        csv_text=csv_text,
        group_config=group_config,
    )
    review_url = build_farmup_review_url(str(batch.id))
    mini_app_url = build_farmup_mini_app_url(str(batch.id))
    launch_url = mini_app_url or review_url
    if not review_url:
        return {
            'status': 'command',
            'reply_text': 'CSV parsed, but APP_BASE_URL is not configured so the review form cannot open.',
        }
    launch_note = (
        "Opening as Telegram Mini App."
        if mini_app_url
        else "Mini App short name is not configured; this button opens the secure web review link."
    )
    preflight = stats.get('master_sheet_preflight') or {}
    preflight_note = ''
    if preflight.get('conflicts'):
        preflight_note = (
            f"Master Data preflight conflicts: {preflight.get('conflicts', 0)} "
            "(review before commit)\n"
        )
    button_text = 'Open Farmers Review Mini App' if mini_app_url else 'Open Farmers Review'
    return {
        'status': 'command',
        'reply_text': (
            "Farmers CSV ready for review\n"
            f"Rows extracted: {stats.get('total_rows', 0)}\n"
            f"Rows needing review: {stats.get('review_needed', 0)}\n"
            f"{preflight_note}"
            f"{launch_note}\n\n"
            "Correct any values, then commit approved rows."
        ),
        'reply_markup': {
            'inline_keyboard': [[
                {'text': button_text, 'url': launch_url}
            ]]
        },
    }


def _process_jawabu_sysup_command(
    group_config,
    message_data: dict,
    sender: str,
    telegram_message_id: str,
) -> dict:
    raw, filename, document_error = _download_telegram_system_export_document(message_data)
    if document_error:
        return {'status': 'command', 'reply_text': document_error}
    if not raw:
        return {
            'status': 'command',
            'reply_text': (
                "Attach the Customers Without Loans CSV/XLSX export and send:\n"
                "@bot /sysup\n\n"
                "The bot will open a review form before anything is written to customer records."
            ),
        }
    from core.services.jawabu_master import build_farmup_mini_app_url, build_farmup_review_url
    from core.services.system_export import create_system_export_review_batch
    try:
        batch, stats = create_system_export_review_batch(
            group_id=group_config.group_id,
            telegram_message_id=telegram_message_id,
            sender=sender,
            source_filename=filename,
            content=raw,
        )
    except ValueError as exc:
        return {'status': 'command', 'reply_text': f'System export could not be staged: {exc}'}
    review_url = build_farmup_review_url(str(batch.id))
    mini_app_url = build_farmup_mini_app_url(str(batch.id))
    launch_url = mini_app_url or review_url
    if not review_url:
        return {'status': 'command', 'reply_text': 'System export parsed, but APP_BASE_URL is not configured so the review form cannot open.'}
    button_text = 'Open System Export Review Mini App' if mini_app_url else 'Open System Export Review'
    return {
        'status': 'command',
        'reply_text': (
            'Customers Without Loans export ready for review\n'
            f"Rows extracted: {stats.get('total_rows', 0)}\n"
            f"Rows needing review: {stats.get('review_needed', 0)}\n\n"
            'Confirm each customer match and correct any conflicts before committing.'
        ),
        'reply_markup': {'inline_keyboard': [[{'text': button_text, 'url': launch_url}]]},
    }


def _process_tat_tracker_command(group_config, sender: str, telegram_message_id: str) -> dict:
    from core.services.tat_tracker import build_tat_tracker_mini_app_url, build_tat_tracker_url

    form_url = build_tat_tracker_url(group_config.group_id)
    mini_app_url = build_tat_tracker_mini_app_url(group_config.group_id)
    if not form_url:
        return {
            'status': 'command',
            'reply_text': 'TAT Tracker URL is not configured. Set APP_BASE_URL and redeploy.',
        }

    if mini_app_url:
        button = {'text': 'Open TAT Tracker Mini App', 'url': mini_app_url}
        mode = 'Opening through the Telegram Mini App short link.'
    else:
        button = {'text': 'Open TAT Tracker', 'url': form_url}
        mode = 'Mini App short name is not configured; this button opens the secure web tracker link.'

    return {
        'status': 'command',
        'reply_text': (
            'TAT Tracker\n'
            'Use this to create cases, search cases, and update your assigned workflow stage.\n\n'
            f'{mode}'
        ),
        'reply_markup': {'inline_keyboard': [[button]]},
    }
def _process_spin_form_command(
    group_config,
    sender: str,
    telegram_message_id: str,
) -> dict:
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        from core.services.tat_tracker import build_tat_tracker_mini_app_url, build_tat_tracker_url
        launch_url = build_tat_tracker_mini_app_url(group_config.group_id) or build_tat_tracker_url(group_config.group_id)
        return {
            'status': 'command',
            'reply_text': 'Credit assessment now runs inside the customer TAT case. Open TAT Tracker and use the Credit assessment section.',
            'reply_markup': {'inline_keyboard': [[{'text': 'Open TAT Tracker', 'url': launch_url}]]} if launch_url else None,
        }
    from core.services.spin_credit import build_spin_form_url, build_spin_mini_app_url

    form_url = build_spin_form_url(group_config.group_id)
    mini_app_url = build_spin_mini_app_url(group_config.group_id)
    launch_url = mini_app_url or form_url
    if not launch_url:
        return {
            'status': 'command',
            'reply_text': 'APP_BASE_URL is not configured; cannot open the SPIN/CRB form.',
        }
    launch_note = (
        'Opening as Telegram Mini App.'
        if mini_app_url
        else 'Mini App short name is not configured; this button opens the secure web form link.'
    )
    button_text = 'Open SPIN/CRB Mini App' if mini_app_url else 'Open SPIN/CRB Form'
    return {
        'status': 'command',
        'reply_text': (
            'SPIN/CRB request form is ready.\n'
            f'{launch_note}\n\n'
            'Use Request Type = SPIN/CRB for the normal credit analysis request. Choose only SPIN or only CRB for rare single-report requests.'
        ),
        'reply_markup': {
            'inline_keyboard': [[{'text': button_text, 'url': launch_url}]]
        },
    }

def _process_spin_batch_command(
    group_config,
    message_data: dict,
    command_content: str,
    sender: str,
    telegram_message_id: str,
) -> dict:
    if getattr(settings, 'SPIN_HARD_CUTOVER', False):
        return {
            'status': 'command',
            'reply_text': 'Legacy SPIN WhatsApp imports are closed. Start or open the customer TAT case and use Credit assessment.',
        }
    payload = _batch_command_payload(command_content)
    if message_data.get('document') and not _looks_like_whatsapp_export_payload(payload):
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {'status': 'command', 'reply_text': document_error}
    elif not payload:
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {'status': 'command', 'reply_text': document_error}

    if not payload:
        return {
            'status': 'command',
            'reply_text': (
                "Send the SPIN/CRB/Credit Analysis WhatsApp .txt or .zip export with:\n"
                "@bot /batch\n\n"
                "Supported request formats: labelled SPIN, inline SPIN + credit analysis, "
                "analysis-only, and CRB report requests."
            ),
        }

    document = message_data.get('document') or {}
    source_filename = str(document.get('file_name') or '').strip()
    from core.services.spin_credit import process_spin_batch_export

    return process_spin_batch_export(
        group_config=group_config,
        export_text=payload,
        telegram_message_id=telegram_message_id,
        sender=sender,
        source_filename=source_filename,
    )


def _process_tat_batch_command(
    group_config,
    message_data: dict,
    command_content: str,
    sender: str,
    telegram_message_id: str,
) -> dict:
    payload = _batch_command_payload(command_content)
    if message_data.get('document'):
        filename, content, document_error = _download_telegram_tat_batch_document(message_data)
        if document_error:
            return {'status': 'command', 'reply_text': document_error}
        from core.services.tat_tracker import process_tat_batch_file
        return process_tat_batch_file(
            group_config=group_config,
            filename=filename,
            content=content,
            user_payload=message_data.get('from') or {},
            telegram_message_id=telegram_message_id,
            sender=sender,
        )
    if not payload:
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {'status': 'command', 'reply_text': document_error}

    if not payload:
        from core.services.tat_tracker import tat_batch_format_message
        return {'status': 'command', 'reply_text': tat_batch_format_message()}

    from core.services.tat_tracker import process_tat_batch_upload

    return process_tat_batch_upload(
        group_config=group_config,
        batch_text=payload,
        user_payload=message_data.get('from') or {},
        telegram_message_id=telegram_message_id,
        sender=sender,
    )


def _process_jawabu_batch_command(
    group_config,
    message_data: dict,
    command_content: str,
    sender: str,
    telegram_message_id: str,
) -> dict:
    payload = _batch_command_payload(command_content)
    if message_data.get('document') and not _looks_like_whatsapp_export_payload(payload):
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {'status': 'command', 'reply_text': document_error}
    elif not payload:
        payload, document_error = _download_telegram_text_document(message_data)
        if document_error:
            return {'status': 'command', 'reply_text': document_error}

    if not payload:
        return {
            'status': 'command',
            'reply_text': (
                "Send the Jawabu WhatsApp .txt or .zip export with:\n"
                "@bot /batch\n\n"
                "Records need Customer Name and either National ID or primary phone. Duplicates are "
                "flagged for manual review."
            ),
        }

    from core.services.jawabu import process_jawabu_batch_export

    return process_jawabu_batch_export(
        group_config=group_config,
        export_text=payload,
        telegram_message_id=telegram_message_id,
        sender=sender,
    )



def _process_fcaup_command(
    group_config,
    message_data: dict,
    sender: str,
    telegram_message_id: str,
) -> dict:
    files, document_error = _download_telegram_fca_documents(message_data)
    if document_error:
        return {'status': 'command', 'reply_text': document_error.replace('/batchfca', '/fcaup')}
    if not files:
        return {
            'status': 'command',
            'reply_text': (
                "Attach the agreed FCA Section A .xlsx workbook or a .zip containing FCA workbooks and send:\n"
                "@bot /fcaup\n\n"
                "The bot updates Master Data using ID NUMBER first, then PHONE. "
                "STATUS writes to Jawabu Comment After visit; COMMENT is retained in the chronological case history."
            ),
        }

    from core.services.fca import process_fcaup_files

    return process_fcaup_files(
        group_config=group_config,
        files=files,
        telegram_message_id=telegram_message_id,
        sender=sender,
    )


def _process_fca_batch_command(
    group_config,
    message_data: dict,
    sender: str,
    telegram_message_id: str,
) -> dict:
    files, document_error = _download_telegram_fca_documents(message_data)
    if document_error:
        return {'status': 'command', 'reply_text': document_error}
    if not files:
        return {
            'status': 'command',
            'reply_text': (
                "Attach an FCA .xlsx workbook or a .zip containing FCA workbooks and send:\n"
                "@bot /batchfca\n\n"
                "The target sheet must include FCA VISIT DATE, FCA COMMENT, FCA DECISION, "
                "and FCA IMPORT STATUS columns."
            ),
        }

    from core.services.fca import process_fca_batch_files

    return process_fca_batch_files(
        group_config=group_config,
        files=files,
        telegram_message_id=telegram_message_id,
        sender=sender,
    )


def _batch_command_payload(content: str) -> str:
    text = str(content or '').strip()
    return re.sub(
        r'^/batch(?:@\w+)?\s*',
        '',
        text,
        count=1,
        flags=re.IGNORECASE,
    ).strip()


def _looks_like_whatsapp_export_payload(content: str) -> bool:
    if not content:
        return False
    return bool(
        re.search(
            r'(?:^|\n)\[?\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}'
            r'[\s,]+\d{1,2}:\d{2}(?::\d{2})?\]?\s*'
            r'(?:[-\u2013\u2014]\s*)?[^:\n]{1,80}:\s',
            content,
        )
    )


def _download_telegram_fca_documents(message_data: dict) -> tuple[list[tuple[str, bytes]], str]:
    document = message_data.get('document') or {}
    if not document:
        return [], ''

    filename = str(document.get('file_name') or '').strip()
    mime_type = str(document.get('mime_type') or '').lower()
    lower_filename = filename.lower()
    is_excel = lower_filename.endswith('.xlsx') or mime_type in {
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/octet-stream',
        '',
    }
    is_zip = lower_filename.endswith('.zip') or mime_type in {
        'application/zip',
        'application/x-zip-compressed',
    }
    if not (is_excel or is_zip):
        return [], (
            "The /batchfca command only supports .xlsx files or .zip files containing .xlsx files.\n"
            "Attach the FCA workbook and send @bot /batchfca."
        )

    max_mb = max(1, int(getattr(settings, 'FCA_BATCH_MAX_FILE_SIZE_MB', 10)))
    file_size = int(document.get('file_size') or 0)
    if file_size and file_size > max_mb * 1024 * 1024:
        return [], f"FCA attachment is too large. Maximum size is {max_mb} MB."

    bot_token = settings.TELEGRAM_BOT_TOKEN
    file_id = document.get('file_id')
    if not bot_token or not file_id:
        return [], "Could not download the FCA workbook from Telegram."

    try:
        file_meta = requests.get(
            f'https://api.telegram.org/bot{bot_token}/getFile',
            params={'file_id': file_id},
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_meta.raise_for_status()
        file_path = file_meta.json().get('result', {}).get('file_path', '')
        if not file_path:
            return [], "Telegram did not return a downloadable file path."

        file_response = requests.get(
            f'https://api.telegram.org/file/bot{bot_token}/{file_path}',
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_response.raise_for_status()
        raw = file_response.content
        if len(raw) > max_mb * 1024 * 1024:
            return [], f"FCA attachment is too large. Maximum size is {max_mb} MB."
        return _extract_fca_workbook_files(raw, filename, max_mb), ''
    except requests.Timeout:
        logger.warning("Timed out downloading Telegram FCA workbook")
        return [], "Timed out downloading the FCA workbook. Please resend it."
    except ValueError as exc:
        return [], str(exc)
    except Exception as exc:
        logger.error(f"Failed to download Telegram FCA workbook: {exc}", exc_info=True)
        return [], "Could not download the FCA workbook. Please resend it."


def _extract_fca_workbook_files(raw: bytes, filename: str, max_mb: int) -> list[tuple[str, bytes]]:
    lower_filename = str(filename or '').lower()
    if lower_filename.endswith('.xlsx'):
        return [(filename or 'fca.xlsx', raw)]
    if not lower_filename.endswith('.zip'):
        raise ValueError("FCA attachment must be an .xlsx workbook or .zip file.")

    max_bytes = max(1, int(max_mb)) * 1024 * 1024
    workbooks = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for info in archive.infolist():
            if info.is_dir() or not info.filename.lower().endswith('.xlsx'):
                continue
            if info.filename.startswith('__MACOSX/'):
                continue
            if info.file_size > max_bytes:
                raise ValueError(f"FCA workbook {info.filename} is larger than {max_mb} MB.")
            workbooks.append((info.filename, archive.read(info)))
    if not workbooks:
        raise ValueError("The FCA zip did not contain any .xlsx workbook files.")
    return workbooks



def _download_telegram_csv_document(message_data: dict) -> tuple[str, str, str]:
    document = message_data.get('document') or {}
    if not document:
        return '', '', ''

    filename = str(document.get('file_name') or '').strip() or 'farmers.csv'
    mime_type = str(document.get('mime_type') or '').lower()
    if not (filename.lower().endswith('.csv') or mime_type in {'text/csv', 'application/vnd.ms-excel', 'text/plain', 'application/octet-stream', ''}):
        return '', filename, 'The /farmup command only supports a Jawabu Farmers .csv attachment.'

    file_size = int(document.get('file_size') or 0)
    max_mb = max(1, int(getattr(settings, 'FARMUP_MAX_FILE_SIZE_MB', 5)))
    if file_size and file_size > max_mb * 1024 * 1024:
        return '', filename, f'Farmers CSV is too large. Maximum size is {max_mb} MB.'

    bot_token = settings.TELEGRAM_BOT_TOKEN
    file_id = document.get('file_id')
    if not bot_token or not file_id:
        return '', filename, 'Could not download the Farmers CSV from Telegram.'

    try:
        file_meta = requests.get(
            f'https://api.telegram.org/bot{bot_token}/getFile',
            params={'file_id': file_id},
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_meta.raise_for_status()
        file_path = file_meta.json().get('result', {}).get('file_path', '')
        if not file_path:
            return '', filename, 'Telegram did not return a downloadable file path.'
        file_response = requests.get(
            f'https://api.telegram.org/file/bot{bot_token}/{file_path}',
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_response.raise_for_status()
        raw = file_response.content
        if len(raw) > max_mb * 1024 * 1024:
            return '', filename, f'Farmers CSV is too large. Maximum size is {max_mb} MB.'
        for encoding in ('utf-8-sig', 'utf-8', 'cp1252'):
            try:
                return raw.decode(encoding), filename, ''
            except UnicodeDecodeError:
                continue
        return '', filename, 'Could not read the CSV text encoding. Export it as UTF-8 CSV and retry.'
    except requests.Timeout:
        logger.warning('Timed out downloading Telegram Farmers CSV')
        return '', filename, 'Timed out downloading the Farmers CSV. Please resend it.'
    except Exception as exc:
        logger.error('Failed to download Telegram Farmers CSV: %s', exc, exc_info=True)
        return '', filename, 'Could not download the Farmers CSV. Please resend it.'


def _download_telegram_system_export_document(message_data: dict) -> tuple[bytes, str, str]:
    """Download a /sysup CSV/XLSX without parsing it in the webhook view."""
    document = message_data.get('document') or {}
    if not document:
        return b'', '', ''
    filename = str(document.get('file_name') or '').strip() or 'system-export.csv'
    lower_filename = filename.lower()
    mime_type = str(document.get('mime_type') or '').lower()
    allowed_mimes = {
        'text/csv', 'application/vnd.ms-excel',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/octet-stream', '',
    }
    if not (lower_filename.endswith('.csv') or lower_filename.endswith('.xlsx') or mime_type in allowed_mimes):
        return b'', filename, 'The /sysup command only supports a .csv or .xlsx Customers Without Loans export.'
    if not lower_filename.endswith(('.csv', '.xlsx')):
        filename += '.xlsx' if 'spreadsheetml' in mime_type else '.csv'
    file_size = int(document.get('file_size') or 0)
    max_mb = max(1, int(getattr(settings, 'SYSUP_MAX_FILE_SIZE_MB', 5)))
    if file_size and file_size > max_mb * 1024 * 1024:
        return b'', filename, f'System export is too large. Maximum size is {max_mb} MB.'
    bot_token = settings.TELEGRAM_BOT_TOKEN
    file_id = document.get('file_id')
    if not bot_token or not file_id:
        return b'', filename, 'Could not download the system export from Telegram.'
    try:
        file_meta = requests.get(
            f'https://api.telegram.org/bot{bot_token}/getFile',
            params={'file_id': file_id},
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_meta.raise_for_status()
        file_path = file_meta.json().get('result', {}).get('file_path', '')
        if not file_path:
            return b'', filename, 'Telegram did not return a downloadable file path.'
        file_response = requests.get(
            f'https://api.telegram.org/file/bot{bot_token}/{file_path}',
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_response.raise_for_status()
        raw = file_response.content
        if len(raw) > max_mb * 1024 * 1024:
            return b'', filename, f'System export is too large. Maximum size is {max_mb} MB.'
        return raw, filename, ''
    except requests.Timeout:
        logger.warning('Timed out downloading Telegram system export')
        return b'', filename, 'Timed out downloading the system export. Please resend it.'
    except Exception as exc:
        logger.error('Failed to download Telegram system export: %s', exc, exc_info=True)
        return b'', filename, 'Could not download the system export. Please resend it.'


def _download_telegram_tat_batch_document(message_data: dict) -> tuple[str, bytes, str]:
    document = message_data.get('document') or {}
    if not document:
        return '', b'', ''

    filename = str(document.get('file_name') or '').strip()
    mime_type = str(document.get('mime_type') or '').lower()
    lower_filename = filename.lower()
    is_excel = lower_filename.endswith('.xlsx') or mime_type == 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    is_csv = lower_filename.endswith('.csv') or mime_type in {'text/csv', 'application/vnd.ms-excel'}
    if not (is_excel or is_csv):
        return '', b'', (
            "The TAT /batch command supports Excel .xlsx or CSV files only.\n"
            "Send @bot /tatbatch to see the required columns."
        )

    file_size = int(document.get('file_size') or 0)
    max_mb = max(1, int(getattr(settings, 'WHATSAPP_BATCH_MAX_FILE_SIZE_MB', 5)))
    if file_size and file_size > max_mb * 1024 * 1024:
        return '', b'', f"TAT batch file is too large. Maximum size is {max_mb} MB."

    bot_token = settings.TELEGRAM_BOT_TOKEN
    file_id = document.get('file_id')
    if not bot_token or not file_id:
        return '', b'', "Could not download the TAT batch file from Telegram."

    try:
        file_meta = requests.get(
            f'https://api.telegram.org/bot{bot_token}/getFile',
            params={'file_id': file_id},
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_meta.raise_for_status()
        file_path = file_meta.json().get('result', {}).get('file_path', '')
        if not file_path:
            return '', b'', 'Telegram did not return a downloadable file path.'
        file_response = requests.get(
            f'https://api.telegram.org/file/bot{bot_token}/{file_path}',
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_response.raise_for_status()
        raw = file_response.content
        if len(raw) > max_mb * 1024 * 1024:
            return '', b'', f"TAT batch file is too large. Maximum size is {max_mb} MB."
        return filename, raw, ''
    except requests.Timeout:
        logger.warning('Timed out downloading Telegram TAT batch file')
        return '', b'', 'Timed out downloading the TAT batch file. Please resend it.'
    except Exception as exc:
        logger.error('Failed to download Telegram TAT batch file: %s', exc, exc_info=True)
        return '', b'', 'Could not download the TAT batch file. Please resend it.'


def _download_telegram_text_document(message_data: dict) -> tuple[str, str]:
    document = message_data.get('document') or {}
    if not document:
        return '', ''

    filename = str(document.get('file_name') or '').strip()
    mime_type = str(document.get('mime_type') or '').lower()
    lower_filename = filename.lower()
    is_zip_export = (
        lower_filename.endswith('.zip')
        or mime_type in {'application/zip', 'application/x-zip-compressed'}
    )
    is_text_export = (
        lower_filename.endswith('.txt')
        or mime_type.startswith('text/')
        or mime_type in {'application/octet-stream', ''}
    )
    if not (is_text_export or is_zip_export):
        return '', (
            "The /batch command only supports WhatsApp .txt or .zip exports.\n"
            "Attach the exported chat file and send @bot /batch."
        )

    file_size = int(document.get('file_size') or 0)
    max_mb = max(1, int(getattr(settings, 'WHATSAPP_BATCH_MAX_FILE_SIZE_MB', 5)))
    if file_size and file_size > max_mb * 1024 * 1024:
        return '', f"WhatsApp export is too large. Maximum size is {max_mb} MB."

    bot_token = settings.TELEGRAM_BOT_TOKEN
    file_id = document.get('file_id')
    if not bot_token or not file_id:
        return '', "Could not download the WhatsApp export from Telegram."

    try:
        file_meta = requests.get(
            f'https://api.telegram.org/bot{bot_token}/getFile',
            params={'file_id': file_id},
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_meta.raise_for_status()
        file_path = file_meta.json().get('result', {}).get('file_path', '')
        if not file_path:
            return '', "Telegram did not return a downloadable file path."

        file_response = requests.get(
            f'https://api.telegram.org/file/bot{bot_token}/{file_path}',
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        file_response.raise_for_status()
        raw = file_response.content
        if len(raw) > max_mb * 1024 * 1024:
            return '', f"WhatsApp export is too large. Maximum size is {max_mb} MB."
        return _extract_whatsapp_export_text(raw, filename, max_mb), ''
    except requests.Timeout:
        logger.warning("Timed out downloading Telegram WhatsApp export")
        return '', "Timed out downloading the WhatsApp export. Please resend it."
    except ValueError as exc:
        return '', str(exc)
    except Exception as exc:
        logger.error(f"Failed to download Telegram WhatsApp export: {exc}", exc_info=True)
        return '', "Could not download the WhatsApp export. Please resend it."


def _extract_whatsapp_export_text(raw: bytes, filename: str, max_mb: int) -> str:
    if str(filename or '').lower().endswith('.zip'):
        return _decode_whatsapp_export_zip(raw, max_mb)
    return _decode_whatsapp_export_bytes(raw)


def _decode_whatsapp_export_zip(raw: bytes, max_mb: int) -> str:
    max_bytes = max(1, int(max_mb)) * 1024 * 1024
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            text_files = [
                info for info in archive.infolist()
                if not info.is_dir() and info.filename.lower().endswith('.txt')
            ]
            if not text_files:
                raise ValueError(
                    "The WhatsApp zip did not contain a .txt chat export. "
                    "Use WhatsApp Export Chat and resend the zip."
                )
            text_files.sort(
                key=lambda info: (
                    'whatsapp chat' not in info.filename.lower()
                    and '_chat' not in info.filename.lower(),
                    len(info.filename),
                )
            )
            export_info = text_files[0]
            if export_info.file_size > max_bytes:
                raise ValueError(
                    f"WhatsApp chat text inside the zip is too large. "
                    f"Maximum size is {max_mb} MB."
                )
            return _decode_whatsapp_export_bytes(archive.read(export_info))
    except zipfile.BadZipFile as exc:
        raise ValueError(
            "The attached zip could not be opened. Please export the WhatsApp chat again."
        ) from exc


def _decode_whatsapp_export_bytes(raw: bytes) -> str:
    for encoding in ('utf-8-sig', 'utf-8', 'utf-16', 'latin-1'):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace')


def _process_single_message(
    telegram_message_id: str,
    content: str,
    sender: str,
    has_image: bool,
    received_at: datetime,
    group_id: str = None,
    source_telegram_message_id: str = '',
    batch_index: int = None,
    source: str = 'telegram bot',
    sync_after_success: bool = True,
    defer_sheet_sync: bool = False,
) -> dict:
    """
    Run one message through dedup -> parse -> store -> sheet sync.

    Resolves the sheet_id from GroupRegistry using group_id, then passes
    both down to process_and_store_message so the correct Google Sheet
    receives the data.
    """
    from core.services.storage import MessageRejectedError, process_and_store_message
    from core.services.group_config import GroupRegistry, get_sheet_id_for_group

    try:
        if not group_id:
            return {'status': 'error', 'error': 'No group_id provided'}

        # Resolve sheet_id via GroupRegistry
        registry = GroupRegistry.get_instance()
        group_config = registry.get_group(group_id)
        if not group_config:
            logger.error(f"No config found for group {group_id}")
            # Return a generic error - don't expose the group_id to the caller
            return {
                'status': 'error',
                'error': 'This group is not configured to receive messages.',
            }

        sheet_id = group_config.sheet_id
        sheet_name = group_config.sheet_name
        sheet_schema = group_config.sheet_schema_config

        try:
            parsed_message = process_and_store_message(
                telegram_message_id=telegram_message_id,
                content=content,
                sender=sender,
                received_at=received_at,
                has_image=has_image,
                group_id=group_id,
                sheet_name=sheet_name,
                source=source,
                source_telegram_message_id=source_telegram_message_id,
                batch_index=batch_index,
                sheet_id=sheet_id,       # forwarded to sheets service
                sheet_schema=sheet_schema,
                defer_sheet_sync=defer_sheet_sync,
            )
        except MessageRejectedError as exc:
            return _rejected_message_result(exc)

        if parsed_message is None:
            return {'status': 'duplicate', 'message_id': telegram_message_id}

        # The publish operation above is one-way.  Do not refresh Django from
        # the Sheet after appending a row.

        # Collect captured fields for the Telegram reply
        captured_fields = {}
        field_map = {
            'sender': 'Sender',
            'customer_name': 'Customer Name',
            'customer_phone': 'Phone Number',
            'customer_id': 'Customer ID',
            'branch_region': 'County',
            'complaint_description': 'Complaint Description',
            'complaint_status': 'Status',
            'item': 'Item',
            'quantity': 'Quantity',
            'price': 'Price',
            'gps_link': 'Location',
        }
        for attr, label in field_map.items():
            val = getattr(parsed_message, attr, None)
            if val:
                captured_fields[label] = (
                    str(val)[:140] if attr == 'complaint_description' else str(val)
                )

        result = {
            'status': getattr(parsed_message, '_processing_status', 'success'),
            'message_id': parsed_message.message_id,
            'captured_fields': captured_fields,
            'warnings': getattr(parsed_message, '_processing_warnings', []),
            'parsed_message_id': parsed_message.pk,
        }

        if result['status'] == 'partial':
            sync_error = getattr(parsed_message, '_processing_error', '')
            if sync_error:
                result['error'] = sync_error
            else:
                result['warning'] = (
                    result['warnings'][0]
                    if result.get('warnings')
                    else 'Message processed with partial confidence.'
                )

        return result

    except Exception as exc:
        logger.error(f"Error in _process_single_message: {exc}", exc_info=True)
        return {'status': 'error', 'error': 'Message could not be processed'}


def _rejected_message_result(exc) -> dict:
    parsed = getattr(exc, 'parsed_result', None)
    captured_fields = {}
    field_map = {
        'sender': 'Sender',
        'customer_name': 'Customer Name',
        'customer_phone': 'Phone Number',
        'customer_id': 'Customer ID',
        'branch_region': 'County',
        'problem_description': 'Complaint Description',
    }
    for attr, label in field_map.items():
        value = getattr(parsed, attr, '') if parsed else ''
        if value:
            captured_fields[label] = (
                str(value)[:140] if attr == 'problem_description' else str(value)
            )

    return {
        'status': 'rejected',
        'message': str(exc),
        'missing_fields': list(getattr(exc, 'missing_fields', []) or []),
        'invalid_fields': list(getattr(exc, 'invalid_fields', []) or []),
        'warnings': list(getattr(exc, 'warnings', []) or []),
        'captured_fields': captured_fields,
    }


# ---------------------------------------------------------------------------
# Telegram reply helper
# ---------------------------------------------------------------------------

def _send_telegram_reply(message_data: dict, result: dict) -> None:
    """
    Send a reply to the Telegram chat.

    SECURITY: Error messages must not expose internal identifiers such as
    group IDs, sheet IDs, or stack traces.
    """
    chat_id = message_data.get('chat', {}).get('id')
    if not chat_id:
        return

    bot_token = settings.TELEGRAM_BOT_TOKEN
    if not bot_token:
        return

    status = result.get('status', 'unknown')
    if status == 'ignored':
        return
    if status == 'command':
        text = result.get('reply_text', '')
        if not text:
            return
        _post_telegram_reply(
            chat_id,
            message_data,
            text,
            reply_markup=result.get('reply_markup'),
        )
        return

    captured_fields = result.get('captured_fields', {})

    fields_summary = ''
    if captured_fields:
        captured_lines = [
            f"{label}: {value}"
            for label, value in captured_fields.items()
            if str(value).strip()
        ]
        if captured_lines:
            fields_summary = "\nCaptured:\n" + "\n".join(captured_lines)

    case_id_line = ''
    if result.get('message_id'):
        case_id_line = f"\nCase ID: {result['message_id']} (use this for /update)"

    warning_lines = ''
    warnings = result.get('warnings') or []
    if warnings:
        warning_lines = "\nWarnings:\n" + "\n".join(
            f"- {warning}" for warning in warnings[:5] if str(warning).strip()
        )

    if status == 'success':
        text = (
            f'OK. Message received and saved successfully'
            f'{case_id_line}{fields_summary}{warning_lines}'
        )
    elif status == 'rejected':
        missing = result.get('missing_fields') or []
        invalid = result.get('invalid_fields') or []
        missing_lines = "\n".join(f"- {field}" for field in missing if str(field).strip())
        fix_section = f"\nMissing required fields:\n{missing_lines}" if missing_lines else ''
        invalid_lines = "\n".join(f"- {field}" for field in invalid if str(field).strip())
        invalid_section = f"\nInvalid required fields:\n{invalid_lines}" if invalid_lines else ''
        text = (
            'Rejected. Complaint was not saved because required fields are missing or invalid.'
            f'{fix_section}{invalid_section}{fields_summary}\n\n'
            'Required complaint fields:\n'
            '- NAME\n'
            '- PRIMARY PHONE NUMBER\n'
            '- CUSTOMER NATIONAL ID (numbers only)\n'
            '- NATURE OF THE PROBLEM'
        )
    elif status == 'partial':
        if result.get('error') and 'sheet' in result['error'].lower():
            text = (
                f'Warning: Message saved to database but could not sync to the '
                f'register at this time. It will be retried automatically.'
                f'{case_id_line}{fields_summary}{warning_lines}'
            )
        elif warnings:
            text = (
                f'Warning: Message saved with review notes.'
                f'{case_id_line}{fields_summary}{warning_lines}'
            )
        else:
            text = (
                f'Warning: Message partially processed (some fields were not '
                f'recognised){case_id_line}{fields_summary}{warning_lines}'
            )
    elif status == 'duplicate':
        text = 'Warning: This message has already been processed.'
    elif status == 'skipped':
        text = 'Warning: Message skipped - no text content found.'
    elif status == 'batch_processed':
        success = result.get('success', 0)
        total = result.get('total', 0)
        rejected = result.get('rejected', 0)
        duplicates = result.get('duplicates', 0)
        partial = result.get('partial', 0)
        errors = result.get('errors', 0)
        if result.get('source') == 'whatsapp_export':
            saved = success + partial
            lines = [
                'WhatsApp batch processed',
                f"Export messages found: {result.get('export_messages', total)}",
                f"Complaint entries processed: {total}",
                f"Saved: {saved}",
                f"New cases created: {result.get('new_cases_created', saved)}",
            ]
            existing_matched = result.get('existing_cases_matched', 0)
            if existing_matched:
                lines.append(f"Existing cases matched: {existing_matched}")
                lines.append(f"Already synchronized: {result.get('already_synchronized', 0)}")
                lines.append(f"Synchronization retried: {result.get('synchronization_retried', 0)}")
                lines.append(f"Synchronization succeeded: {result.get('synchronization_succeeded', 0)}")
                lines.append(f"Synchronization failed: {result.get('synchronization_failed', 0)}")
            skipped = result.get('skipped_non_complaint', 0)
            if skipped:
                lines.append(f"Skipped non-complaint chat messages: {skipped}")
            system_lines = result.get('system_lines', 0)
            if system_lines:
                lines.append(f"Skipped WhatsApp system lines: {system_lines}")
            review_needed = result.get('review_needed', 0)
            if review_needed:
                lines.append(f"Saved for manual review: {review_needed}")
            if result.get('truncated'):
                lines.append(
                    f"Processed the first {result.get('max_entries')} export messages because a limit is configured. "
                    "Set WHATSAPP_BATCH_MAX_MESSAGES=0 to process the full export in one upload."
                )
            append_sync = result.get('batch_sheet_append') or {}
            if append_sync:
                append_status = append_sync.get('status', 'unknown')
                lines.append(
                    f"Sheet batch write: {append_status} "
                    f"({append_sync.get('synced_count', 0)} synced, "
                    f"{append_sync.get('failed_count', 0)} failed)"
                )
                append_errors = append_sync.get('errors') or []
                if append_errors:
                    lines.append(f"Sheet batch write warning: {append_errors[0]}")
            for label, key in (
                ('Sheet sync before import', 'sheet_sync_before'),
                ('Sheet sync after import', 'sheet_sync_after'),
            ):
                sync = result.get(key)
                if not sync:
                    continue
                status_text = sync.get('status', 'unknown')
                row_count = sync.get('row_count')
                backend_count = sync.get('backend_count')
                row_text = 'not read' if row_count is None else str(row_count)
                backend_text = 'not evaluated' if backend_count is None else str(backend_count)
                lines.append(
                    f"{label}: {status_text} "
                    f"({row_text} sheet rows, "
                    f"{backend_text} backend cases)"
                )
                sync_errors = sync.get('errors') or []
                if sync_errors:
                    lines.append(f"{label} warning: {sync_errors[0]}")
        else:
            lines = [
                f'Batch processed: {success}/{total} messages saved.',
            ]
        if rejected:
            lines.append(f'Rejected: {rejected}')
        if duplicates:
            lines.append(f'Duplicates skipped: {duplicates}')
        if partial:
            lines.append(f'Saved with review or sync warnings: {partial}')
        if errors:
            lines.append(f'Errors: {errors}')

        rejected_results = [
            item for item in result.get('results', [])
            if item.get('status') == 'rejected'
        ]
        if rejected_results:
            lines.append('')
            lines.append('Rejected case details:')
            for index, item in enumerate(rejected_results[:3], start=1):
                missing = item.get('missing_fields') or []
                invalid = item.get('invalid_fields') or []
                missing_text = ', '.join(str(field) for field in missing if str(field).strip())
                invalid_text = ', '.join(str(field) for field in invalid if str(field).strip())
                reason_parts = []
                if missing_text:
                    reason_parts.append(f'Missing: {missing_text}')
                if invalid_text:
                    reason_parts.append(f'Invalid: {invalid_text}')
                lines.append(f'{index}. {"; ".join(reason_parts) or "Required fields are incomplete"}')
            lines.append('')
            lines.append('Each complaint must include NAME, PRIMARY PHONE NUMBER, numeric CUSTOMER NATIONAL ID, and NATURE OF THE PROBLEM.')

        text = "\n".join(lines)
    elif status == 'spin_batch_processed':
        lines = [
            "SPIN / Credit Analysis import processed",
            f"Export messages found: {result.get('export_messages', 0)}",
            f"SPIN-related candidates: {result.get('spin_candidates', 0)}",
            f"Valid SPIN requests: {result.get('valid_requests', result.get('processed', 0))}",
            f"Incomplete SPIN requests: {result.get('incomplete_requests', 0)}",
            f"Ambiguous messages: {result.get('ambiguous_messages', 0)}",
            f"Retained for Mini App review: {result.get('batch_review_queued', 0)}",
            f"Request messages processed: {result.get('processed', 0)}",
            f"Imported: {result.get('imported', 0)}",
            f"Needs review: {result.get('review_needed', 0)}",
            f"Duplicates skipped: {result.get('duplicates', 0)}",
            f"Failed: {result.get('failed', 0)}",
        ]
        skipped = result.get('skipped', 0)
        if skipped:
            lines.append(f"Skipped other chat messages: {skipped}")
        progress_events = result.get('progress_events', 0)
        if progress_events:
            lines.append(f"Progress replies detected: {progress_events}")
            lines.append(f"Linked to requests: {result.get('linked_progress_events', 0)}")
        sheet_sync = result.get('sheet_sync') or {}
        if sheet_sync:
            sheet_name = sheet_sync.get('sheet_name')
            if sheet_name:
                lines.append(f"Legacy sheet: {sheet_name}")
            if sheet_sync.get('success'):
                lines.append(f"Sheet sync: appended {len(sheet_sync.get('row_numbers') or [])} row(s)")
            else:
                lines.append(f"Sheet sync failed: {sheet_sync.get('error') or 'unknown error'}")
        review_items = result.get('review_items') or []
        if review_items:
            lines.extend(['', 'Review needed'])
            for index, item in enumerate(review_items[:5], start=1):
                missing = ', '.join(item.get('missing_fields') or [])
                label = item.get('customer_name') or item.get('national_id') or item.get('primary_phone') or 'Unknown customer'
                lines.append(f"{index}. {label} - missing {missing or 'required fields'}")
        incomplete_items = result.get('incomplete_items') or []
        if incomplete_items:
            lines.extend(['', 'Incomplete SPIN-related messages'])
            for index, item in enumerate(incomplete_items[:5], start=1):
                keywords = ', '.join(item.get('keywords') or [])
                reason = item.get('reason') or 'Missing customer or loan details'
                lines.append(f"{index}. {reason} ({keywords or 'keyword matched'})")
        ambiguous_items = result.get('ambiguous_items') or []
        if ambiguous_items:
            lines.extend(['', 'Ambiguous customer/loan messages'])
            for index, item in enumerate(ambiguous_items[:5], start=1):
                fields = ', '.join((item.get('identifier_fields') or []) + (item.get('loan_detail_fields') or []))
                lines.append(f"{index}. Details found without SPIN keyword: {fields or 'unknown details'}")
        duplicates = result.get('duplicates_list') or []
        if duplicates:
            lines.extend(['', 'Duplicate source messages skipped'])
            for index, item in enumerate(duplicates[:5], start=1):
                label = item.get('customer_name') or item.get('national_id') or item.get('primary_phone') or 'Unknown customer'
                lines.append(f"{index}. {label}")
        if result.get('message'):
            lines.extend(['', str(result['message'])])
        text = "\n".join(lines)
    elif status == 'jawabu_batch_processed':
        lines = [
            "Jawabu import processed",
            f"Export messages found: {result.get('export_messages', 0)}",
        ]
        skipped_before_start = result.get('skipped_before_start', 0)
        if skipped_before_start:
            lines.append(f"Skipped before configured start date: {skipped_before_start}")
        skipped_already_processed = result.get('skipped_already_processed', 0)
        if skipped_already_processed:
            cutoff = result.get('latest_processed_at') or 'last imported message'
            lines.append(
                f"Skipped already processed messages up to {cutoff}: "
                f"{skipped_already_processed}"
            )
        consolidated = result.get('consolidated', 0)
        lines.extend([
            f"Visit records processed: {result.get('processed', 0)}",
        ])
        if consolidated:
            lines.append(f"Auto-consolidated duplicate media/detail messages: {consolidated}")
        lines.extend([
            f"Imported: {result.get('imported', 0)}",
            f"Duplicates needing review: {result.get('duplicate_review', 0)}",
            f"Rejected: {result.get('rejected', 0)}",
            f"Failed: {result.get('failed', 0)}",
        ])
        duplicates = result.get('duplicates') or []
        if duplicates:
            lines.extend(["", "Manual verification needed"])
            for index, item in enumerate(duplicates[:8], start=1):
                lines.append(
                    f"{index}. ID {item.get('national_id') or 'missing'} | "
                    f"Phone {item.get('primary_phone') or 'missing'}"
                )
                lines.append(f"   {item.get('message') or 'message details unavailable'}")
                if item.get('duplicate_group_id'):
                    lines.append(f"   Group: {item['duplicate_group_id']}")
                existing_messages = item.get('existing_messages') or []
                for existing_message in existing_messages[:3]:
                    lines.append(f"   Existing: {existing_message}")
            if len(duplicates) > 8:
                lines.append(f"...and {len(duplicates) - 8} more duplicate message(s).")

        rejections = result.get('rejections') or []
        if rejections:
            lines.extend(["", "Rejected records"])
            for index, item in enumerate(rejections[:5], start=1):
                missing = ', '.join(item.get('missing_fields') or [])
                lines.append(f"{index}. Missing: {missing or 'required fields'}")
                lines.append(f"   {item.get('message') or 'message details unavailable'}")
            if len(rejections) > 5:
                lines.append(f"...and {len(rejections) - 5} more rejected record(s).")

        if result.get('message'):
            lines.extend(["", str(result['message'])])

        text = "\n".join(lines)
    elif status == 'fcaup_review_ready':
        lines = [
            "FCA upload ready for review",
            f"Files read: {result.get('files', 0)}",
            f"Section A rows extracted: {result.get('processed', 0)}",
            f"Rows needing review: {result.get('review_needed', 0)}",
            "Open the review form, correct values, then commit approved rows.",
        ]
        errors = [error for error in (result.get('errors') or []) if error]
        if errors:
            lines.extend(["", "Warnings"])
            lines.extend(f"- {error}" for error in errors[:5])
        _post_telegram_reply(
            chat_id,
            message_data,
            "\n".join(lines),
            reply_markup=result.get('reply_markup'),
        )
        return
    elif status == 'fcaup_processed':
        lines = [
            "FCA Master Data update processed",
            f"Files read: {result.get('files', 0)}",
            f"Section A rows processed: {result.get('processed', 0)}",
            f"MD rows updated: {result.get('updated', 0)}",
            f"MD rows created: {result.get('created', 0)}",
            f"Review needed: {result.get('review_needed', 0)}",
            f"Failed: {result.get('failed', 0)}",
        ]
        if result.get('duplicates'):
            lines.append(f"Duplicate MD matches: {result.get('duplicates')}")
        if result.get('sheet_tab'):
            lines.append(f"Master tab: {result.get('sheet_tab')}")
        status_counts = result.get('status_counts') or {}
        if status_counts:
            lines.extend(["", "Statuses imported"])
            for key, count in sorted(status_counts.items()):
                lines.append(f"- {key}: {count}")
        reviews = result.get('review_examples') or []
        if reviews:
            lines.extend(["", "Manual review examples"])
            for index, item in enumerate(reviews[:5], start=1):
                lines.append(
                    f"{index}. {item.get('customer_name') or item.get('primary_phone') or 'Unknown customer'}"
                )
                lines.append(f"   {item.get('reason') or 'Needs review'}")
                lines.append(f"   {item.get('source') or ''}")
        errors = [error for error in (result.get('errors') or []) if error]
        if errors:
            lines.extend(["", "Errors"])
            lines.extend(f"- {error}" for error in errors[:5])
        text = "\n".join(lines)
    elif status == 'fca_batch_processed':
        lines = [
            "FCA Excel import processed",
            f"Files read: {result.get('files', 0)}",
            f"Rows processed: {result.get('processed', 0)}",
            f"Imported: {result.get('imported', 0)}",
            f"Review needed: {result.get('review_needed', 0)}",
            f"Failed: {result.get('failed', 0)}",
        ]
        if result.get('sheet_tab'):
            lines.append(f"Target tab: {result.get('sheet_tab')}")
        decision_parts = []
        for key, label in (
            ('approved', 'Approved'),
            ('rejected', 'Rejected'),
            ('deferred', 'Deferred'),
            ('cash', 'Cash'),
        ):
            value = result.get(key, 0)
            if value:
                decision_parts.append(f"{label}: {value}")
        if decision_parts:
            lines.extend(["", "Decisions", ", ".join(decision_parts)])
        if result.get('duplicate_source_rows'):
            lines.append(f"Duplicate source rows flagged: {result.get('duplicate_source_rows')}")
        reviews = result.get('review_examples') or []
        if reviews:
            lines.extend(["", "Manual review examples"])
            for index, item in enumerate(reviews[:5], start=1):
                lines.append(
                    f"{index}. {item.get('customer_name') or item.get('primary_phone') or 'Unknown customer'}"
                )
                lines.append(f"   {item.get('reason') or 'Needs review'}")
                lines.append(f"   {item.get('source') or ''}")
        errors = [error for error in (result.get('errors') or []) if error]
        if errors:
            lines.extend(["", "Errors"])
            lines.extend(f"- {error}" for error in errors[:5])
        text = "\n".join(lines)
    elif status == 'error':
        text = (
            'Error: This message could not be processed. '
            'Please check the format and try again.'
        )
    else:
        text = f'Message received (status: {status})'

    _post_telegram_reply(chat_id, message_data, text)


def _post_telegram_reply(
    chat_id,
    message_data: dict,
    text: str,
    reply_markup: dict = None,
) -> bool:
    try:
        bot_token = settings.TELEGRAM_BOT_TOKEN
        url = f'https://api.telegram.org/bot{bot_token}/sendMessage'
        data = {
            'chat_id': chat_id,
            'text': text[:4000],
        }
        reply_to_message_id = message_data.get('message_id')
        if reply_to_message_id:
            data['reply_to_message_id'] = reply_to_message_id
        if reply_markup:
            data['reply_markup'] = json.dumps(reply_markup)
        response = requests.post(
            url,
            data=data,
            timeout=settings.API_REQUEST_TIMEOUT,
        )
        if not response.ok:
            logger.warning(
                "Telegram reply failed for chat %s: %s %s",
                chat_id,
                response.status_code,
                response.text[:500],
            )
            if reply_markup:
                fallback_data = data.copy()
                fallback_data.pop('reply_markup', None)
                fallback = requests.post(
                    url,
                    data=fallback_data,
                    timeout=settings.API_REQUEST_TIMEOUT,
                )
                if not fallback.ok:
                    logger.warning(
                        "Telegram plain reply fallback failed for chat %s: %s %s",
                        chat_id,
                        fallback.status_code,
                        fallback.text[:500],
                    )
                return bool(fallback.ok)
            return False
        return True
    except requests.Timeout:
        logger.warning(f"Timeout sending Telegram reply to chat {chat_id}")
    except Exception as exc:
        logger.error(f"Failed to send Telegram reply: {exc}")
    return False


# ---------------------------------------------------------------------------
# Manual batch processing
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["POST"])
def process_messages(request):
    """
    Manually trigger processing for a list of messages.

    Each message object may include a 'group_id' field.  If omitted,
    settings.DEFAULT_GROUP_ID is used as a fallback so the endpoint
    remains usable in single-group deployments.

    Request body:
    {
        "messages": [
            {
                "telegram_message_id": "123",
                "content": "Sold 3 bread 50 each to John",
                "sender": "John Doe",
                "received_at": "2026-04-15T10:30:00Z",
                "has_image": false,
                "group_id": "-1001234567890"   # optional
            }
        ]
    }
    """
    try:
        try:
            validate_request_size(request)
        except ValidationError as exc:
            return error_response(exc.message, exc.code, exc.status_code)

        if not _authorize_manual_request(request):
            if response := _manual_auth_failure_response(request):
                return response
            return error_response(
                'Unauthorized: Missing or invalid API token',
                code='UNAUTHORIZED',
                status_code=401,
            )

        try:
            body = json.loads(request.body)
        except json.JSONDecodeError as exc:
            return error_response(
                'Invalid JSON in request body',
                code='INVALID_JSON',
                status_code=400,
                details=str(exc),
            )

        messages = body.get('messages', [])

        is_valid, errors = validate_batch_messages(messages)
        if not is_valid:
            return error_response(
                'Invalid batch: ' + errors[0],
                code='INVALID_BATCH',
                status_code=400,
                data={'errors': errors},
            )

        default_group_id = getattr(settings, 'DEFAULT_GROUP_ID', 'default')
        results = []

        for msg in messages:
            received_at = _parse_received_at(msg.get('received_at'))

            # KEY FIX: pass group_id from the request (or fallback)
            group_id = str(msg.get('group_id', '') or default_group_id).strip()

            result = _process_single_message(
                telegram_message_id=msg.get('telegram_message_id', ''),
                content=msg.get('content', ''),
                sender=msg.get('sender', ''),
                received_at=received_at,
                has_image=msg.get('has_image', False),
                group_id=group_id,
            )
            results.append(result)

        return success_response(
            data={
                'total': len(messages),
                'success': sum(1 for r in results if r.get('status') == 'success'),
                'duplicates': sum(1 for r in results if r.get('status') == 'duplicate'),
                'errors': sum(1 for r in results if r.get('status') == 'error'),
                'results': results,
            },
            message=f'Processed {len(messages)} messages',
        )

    except Exception as exc:
        logger.error(f"Unhandled error in process_messages: {exc}", exc_info=True)
        return error_response(
            'Internal server error',
            code='INTERNAL_ERROR',
            status_code=500,
            details=str(exc),
        )


# ---------------------------------------------------------------------------
# Resync endpoint
# ---------------------------------------------------------------------------

@csrf_exempt
@require_http_methods(["POST"])
def resend_unsynced(request):
    """
    Trigger a resync of unsynced messages to Google Sheets.

    Body (optional JSON):
    { "limit": 100, "max_attempts": 5 }
    """
    try:
        try:
            validate_request_size(request)
        except ValidationError as exc:
            return error_response(exc.message, exc.code, exc.status_code)

        if not _authorize_manual_request(request):
            if response := _manual_auth_failure_response(request):
                return response
            return error_response(
                'Unauthorized: Missing or invalid API token',
                code='UNAUTHORIZED',
                status_code=401,
            )

        body = json.loads(request.body) if request.body else {}
        limit = min(body.get('limit', 100), 500)
        max_attempts = min(
            body.get('max_attempts', settings.MAX_SYNC_ATTEMPTS), 10
        )

        from core.services.storage import bulk_resync_to_sheets
        result = bulk_resync_to_sheets(limit, max_attempts)

        return success_response(data=result, message='Resync operation complete')

    except json.JSONDecodeError as exc:
        return error_response(
            'Invalid JSON in request body',
            code='INVALID_JSON',
            status_code=400,
            details=str(exc),
        )
    except Exception as exc:
        logger.error(f"Unhandled error in resend_unsynced: {exc}", exc_info=True)
        return error_response(
            'Internal server error',
            code='INTERNAL_ERROR',
            status_code=500,
            details=str(exc),
        )


@csrf_exempt
@require_http_methods(["POST"])
def sync_from_sheets(request):
    """
    Deprecated Sheet-to-Django import endpoint.

    Body (optional JSON):
    { "group_id": "-1001234567890", "delete_missing": true }

    If group_id is omitted, every configured group is synced. In legacy
    single-sheet mode this syncs the default group.
    """
    if not _authorize_manual_request(request):
        if response := _manual_auth_failure_response(request):
            return response
        return error_response(
            'Unauthorized: Missing or invalid API token',
            code='UNAUTHORIZED',
            status_code=401,
        )
    return error_response(
        'Google Sheets are view-only; Sheet-to-Django imports are disabled.',
        code='SHEET_IMPORT_DISABLED',
        status_code=410,
    )
    try:
        try:
            validate_request_size(request)
        except ValidationError as exc:
            return error_response(exc.message, exc.code, exc.status_code)

        if not _authorize_manual_request(request):
            return error_response(
                'Unauthorized: Missing or invalid API token',
                code='UNAUTHORIZED',
                status_code=401,
            )

        body = json.loads(request.body) if request.body else {}
        delete_missing = bool(body.get('delete_missing', True))
        group_id = str(body.get('group_id', '')).strip()

        if group_id:
            from core.services.sheet_sync import sync_group_from_sheet
            result = sync_group_from_sheet(
                group_id=group_id,
                delete_missing=delete_missing,
            )
        else:
            from core.services.sheet_sync import sync_all_configured_groups
            result = sync_all_configured_groups(delete_missing=delete_missing)

        if result.get('status') == 'success':
            return success_response(data=result, message='Sheet sync complete')
        return partial_response(
            data=result,
            warnings=result.get('errors') or ['One or more sheet syncs failed'],
            message='Sheet sync partially completed',
        )

    except json.JSONDecodeError as exc:
        return error_response(
            'Invalid JSON in request body',
            code='INVALID_JSON',
            status_code=400,
            details=str(exc),
        )
    except Exception as exc:
        logger.error(f"Unhandled error in sync_from_sheets: {exc}", exc_info=True)
        return error_response(
            'Internal server error',
            code='INTERNAL_ERROR',
            status_code=500,
            details=str(exc),
        )


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _authorize_manual_request(request) -> bool:
    token = getattr(settings, 'API_AUTH_TOKEN', '')
    if not token:
        logger.warning('API_AUTH_TOKEN is not configured')
        return False
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        provided = auth_header.split(' ', 1)[1].strip()
    else:
        provided = request.headers.get('X-API-AUTH-TOKEN', '')
    return provided == token


def _manual_auth_failure_response(request):
    """Throttle repeated bad manual credentials without persisting the token/IP."""
    from core.services.request_throttling import consume_ip

    decision = consume_ip(
        request,
        scope='manual_api_auth_failure:network',
        limit=int(getattr(settings, 'MANUAL_API_AUTH_FAILURE_RATE_LIMIT', 20)),
    )
    if decision.allowed:
        return None
    response = error_response(
        'Too many failed authentication attempts. Try again later.',
        code='RATE_LIMITED',
        status_code=429,
    )
    response['Retry-After'] = str(decision.retry_after)
    return response


def _extract_sender_name(message_data: dict) -> str:
    from_user = message_data.get('from', {})
    if from_user:
        first = from_user.get('first_name', '')
        last = from_user.get('last_name', '')
        username = from_user.get('username', '')
        if first or last:
            return f"{first} {last}".strip()
        if username:
            return username
    return message_data.get('forward_sender_name', '')


def _extract_message_content(message_data: dict) -> str:
    parts = []
    text = message_data.get('text', '')
    caption = message_data.get('caption', '')
    if text:
        parts.append(text)
    if caption:
        parts.append(caption)
    return '\n'.join(parts).strip()


def _extract_tagged_message_content(message_data: dict) -> str | None:
    """
    Return content only when the configured bot username is explicitly tagged.

    Untagged group chatter returns None so the webhook can acknowledge the
    update without parsing, saving, syncing, or replying.
    """
    content = _extract_message_content(message_data)
    bot_username = getattr(settings, 'TELEGRAM_BOT_USERNAME', '').strip().lstrip('@')

    if not bot_username:
        logger.warning('TELEGRAM_BOT_USERNAME is not configured; ignoring webhook message')
        return None

    mention_pattern = re.compile(
        rf'@{re.escape(bot_username)}\b',
        flags=re.IGNORECASE,
    )
    if not mention_pattern.search(content):
        return None

    return mention_pattern.sub('', content).strip()


def _looks_like_status_update(content: str) -> bool:
    from core.services.case_updates import looks_like_status_update
    return looks_like_status_update(content)


def _looks_like_order_approval_content(content: str) -> bool:
    if not content:
        return False
    if re.search(
        r'\bcustomer\s+complain(?:t)?\b|\bnature\s+of\s+(?:the\s+)?problem\b',
        content,
        flags=re.IGNORECASE,
    ):
        return False
    labels = {
        'id',
        'date visited',
        'customer name',
        'primary phone',
        'secondary phone',
        'county',
        'sub-county',
        'sub county',
        'landmark',
        'visited by',
        'hb staff',
        'hb deposit',
        'jbl deposit',
        'comment',
        'imab created',
        'customer no',
        'credit analysis',
        'final decision',
    }
    seen = set()
    for line in content.splitlines():
        if ':' not in line:
            continue
        label = line.split(':', 1)[0].strip().lower()
        if label in labels:
            seen.add(label)
    return 'id' in seen and bool(seen - {'id'})


def _detect_image(message_data: dict) -> bool:
    for key in ('photo', 'document', 'video', 'animation',
                'sticker', 'voice', 'video_note'):
        if key in message_data:
            return True
    if message_data.get('caption') and not message_data.get('text'):
        return True
    return False


def _extract_timestamp(message_data: dict) -> datetime:
    ts = message_data.get('date')
    if ts:
        return datetime.fromtimestamp(ts, tz=dt_timezone.utc)
    return timezone.now()


def _parse_received_at(received_at_raw) -> datetime:
    if not received_at_raw:
        return timezone.now()
    try:
        from dateutil import parser as date_parser
        return date_parser.parse(received_at_raw)
    except Exception:
        try:
            return datetime.fromisoformat(
                received_at_raw.replace('Z', '+00:00')
            )
        except Exception:
            logger.warning(
                f"Could not parse received_at '{received_at_raw}', using now"
            )
            return timezone.now()


def _sender_from_webapp_auth(auth_payload: dict) -> str:
    raw_user = (auth_payload or {}).get('user', '')
    if not raw_user:
        return 'Telegram Web App'
    try:
        user = json.loads(raw_user)
    except json.JSONDecodeError:
        return 'Telegram Web App'

    first = user.get('first_name', '')
    last = user.get('last_name', '')
    username = user.get('username', '')
    if first or last:
        return f"{first} {last}".strip()
    if username:
        return username
    if user.get('id'):
        return f"telegram:{user['id']}"
    return 'Telegram Web App'


def _split_if_batch(
    content: str, sender: str, has_image: bool, received_at: datetime
) -> list:
    from core.services.parser import split_batch_message
    split = split_batch_message(content)
    if len(split) > 1:
        return split
    return [{'sender': sender, 'content': content}]


def _looks_like_portal_command(content: str) -> bool:
    return bool(re.match(r'^/portal(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _looks_like_origination_command(content: str) -> bool:
    return bool(re.match(r'^/origination(?:@\w+)?(?:\s|$)', str(content or '').strip(), re.IGNORECASE))


def _process_origination_command() -> dict:
    from core.services.telegram_launchers import loan_origination_launcher_url
    launch_url = loan_origination_launcher_url()
    if not launch_url:
        return {
            'status': 'command',
            'reply_text': 'Loan Origination is not configured. Ask an administrator to set APP_BASE_URL.',
        }
    return {
        'status': 'command',
        'reply_text': 'JBL Loan Origination is ready. Staff access and branch scope are checked when the app opens.',
        'reply_markup': {'inline_keyboard': [[{'text': 'Open Loan Origination', 'url': launch_url}]]},
    }


def _process_portal_command(
    group_config,
    sender: str,
    telegram_message_id: str,
) -> dict:
    from django.conf import settings
    bot_username = str(getattr(settings, 'TELEGRAM_BOT_USERNAME', '') or '').strip().lstrip('@')
    short_name = str(getattr(settings, 'PORTAL_MINI_APP_SHORT_NAME', '') or '').strip().strip('/')
    base_url = getattr(settings, 'APP_BASE_URL', '').rstrip('/')

    if bot_username and short_name:
        launch_url = f"https://t.me/{bot_username}/{short_name}"
    else:
        if not base_url:
            return {
                'status': 'command',
                'reply_text': 'APP_BASE_URL is not configured; cannot open the Pipeline Portal.',
            }
        launch_url = f"{base_url}/portal/"

    return {
        'status': 'command',
        'reply_text': (
            "JBL Pipeline Portal is ready.\n"
            "Use the portal to view/update JBL visits, credit decisions, and requisition numbers."
        ),
        'reply_markup': {
            'inline_keyboard': [[
                {'text': 'Open Pipeline Portal', 'url': launch_url}
            ]]
        },
    }
