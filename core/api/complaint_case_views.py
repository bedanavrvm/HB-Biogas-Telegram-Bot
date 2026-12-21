"""HTTP boundary for the group-scoped Complaint Cases Telegram Mini App."""
from __future__ import annotations

import json
import logging
import time
from django.core.exceptions import PermissionDenied
from functools import wraps

from django.conf import settings
from django.core import signing
from django.contrib.auth import get_user_model
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from core.services.complaint_cases import (
    ComplaintCaseConflict,
    ComplaintCaseError,
    actor_can_access_case,
    actor_can,
    bootstrap_data,
    case_detail,
    complete_review_details,
    create_complaint_case,
    decode_complaint_start_param,
    evidence_for_preview,
    finish_created_case,
    is_complaint_workflow,
    complaint_sheet_projection_enabled,
    complaint_case_for_voice,
    list_cases_page,
    reopen_case,
    record_evidence_preview,
    resolve_case,
    comment_case,
    complaint_visible_capabilities,
    retry_case_sync,
    staff_actor_for_user,
    suggest_category,
    update_case,
)
from core.services.group_config import GroupRegistry
from core.services.order_approval import GoogleDriveMediaStorage
from core.services.miniapp_messages import miniapp_error_response, request_reference, unexpected_miniapp_error


logger = logging.getLogger(__name__)


def _complaint_voice_error(exc):
    payload = {'ok': False, 'error': str(exc), 'code': getattr(exc, 'code', 'invalid_request')}
    if getattr(exc, 'retry_after', None):
        payload['retry_after'] = exc.retry_after
    return JsonResponse(payload, status=getattr(exc, 'status', 400))


def _complaint_error(request, exc: Exception, *, status: int = 400, code: str = ''):
    """Expose only the deliberately staff-safe ComplaintCaseError copy."""
    stable_code = code or ({403: 'permission_denied', 404: 'item_not_found'}.get(status, 'validation_failed'))
    return miniapp_error_response(
        request, stable_code, workflow='complaints', status=status,
        user_message=str(exc), developer_message=type(exc).__name__,
        extra={'field_errors': getattr(exc, 'field_errors', {})},
    )


def _unexpected_complaint_error(request, exc):
    if isinstance(exc, PermissionDenied):
        return miniapp_error_response(request, 'permission_denied', workflow='complaints', status=403)
    return unexpected_miniapp_error(request, exc, workflow='complaints')


def _bind_miniapp_write_request(request, payload: dict):
    from core.services.miniapp_requests import (
        bind_miniapp_request_identity,
        idempotency_error_response,
    )
    try:
        bind_miniapp_request_identity(request, payload)
    except ValueError as exc:
        return idempotency_error_response(exc, request)
    return None


def miniapp_write_response(view_func):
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
                response = _unexpected_complaint_error(request, exc)
        response = attach_miniapp_request_metadata(request, response)
        return normalize_miniapp_response(request, response, workflow="complaints")
    return wrapped


@require_http_methods(['GET'])
def complaint_cases_app(request, initial_view="queueView"):
    """Render a shell only; every case API action still verifies Telegram identity."""
    from core.services.complaint_cases import complaint_map_config
    start_payload = decode_complaint_start_param(
        request.GET.get('tgWebAppStartParam') or request.GET.get('startapp') or ''
    )
    return render(
        request,
        'complaint_cases/app.html',
        {'group_id': request.GET.get('group_id') or start_payload.get('group_id', ''), 'initial_view': initial_view, 'initial_case': request.GET.get('case_id') or start_payload.get('case_id', ''), 'complaint_map': complaint_map_config()},
    )


def _json_body(request) -> dict:
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _request_payload(request) -> dict:
    if request.method == 'GET':
        return request.GET.dict()
    return request.POST.dict() if request.content_type.startswith('multipart/') else _json_body(request)


def _complaint_report_filters(payload: dict) -> dict:
    return {
        'branch': payload.get('branch'),
        'county': payload.get('county'),
        'category': payload.get('category'),
        'status': payload.get('status'),
        'date_from': payload.get('date_from'),
        'date_to': payload.get('date_to'),
        'search': payload.get('search'),
        'date_basis': payload.get('date_basis'),
        'metric': payload.get('metric'),
        'metric_value': payload.get('metric_value'),
        'historical_scope': payload.get('historical_scope'),
        'reporting_team': payload.get('reporting_team'),
        'timing_origin': payload.get('timing_origin'),
    }


def _context(request, payload: dict):
    init_data = request.headers.get('X-Telegram-Init-Data', '') or payload.get('init_data', '')
    require_auth = bool(
        getattr(settings, 'COMPLAINT_CASES_WEBAPP_REQUIRE_TELEGRAM_AUTH', True)
    )
    identity = None
    canonical_user = None
    if require_auth:
        from core.services.telegram_identity import (
            TelegramAuthenticationError,
            resolve_or_bind_telegram_user,
            validate_telegram_init_data,
        )
        try:
            _auth_payload, identity = validate_telegram_init_data(
                init_data,
                max_age_seconds=int(getattr(
                    settings, 'COMPLAINT_CASES_WEBAPP_AUTH_MAX_AGE_SECONDS', 86400,
                )),
            )
        except TelegramAuthenticationError as exc:
            return None, None, JsonResponse({'ok': False, 'error': str(exc)}, status=403)
        canonical_user = resolve_or_bind_telegram_user(identity)
    else:
        from core.services.telegram_auth import authentication_bypass_allowed

        if not authentication_bypass_allowed():
            return None, None, JsonResponse({
                'ok': False,
                'error': 'Telegram Mini App authentication can only be disabled in an explicit local or test runtime.',
            }, status=403)
        if getattr(request.user, 'is_authenticated', False) and request.user.is_active:
            canonical_user = request.user
        else:
            return None, None, JsonResponse({
                'ok': False,
                'error': 'Sign in with a local Django test user before using authentication-disabled mode.',
            }, status=403)
    group_id = str(payload.get('group_id') or '').strip()
    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not group_config or not is_complaint_workflow(group_config):
        return None, None, JsonResponse(
            {'ok': False, 'error': 'Complaint Cases is not configured for this Telegram group.'},
            status=403,
        )
    try:
        return group_config, staff_actor_for_user(
            group_config, canonical_user, identity=identity,
        ), None
    except ComplaintCaseError as exc:
        return None, None, _complaint_error(request, exc, status=403)


def _capability_error(actor, capability: str, group_config, *, resource=None, branch: str = ''):
    from core.services.workflow_access import workflow_access_decision
    decision = workflow_access_decision(
        actor.user, 'complaint_cases', capability, access=actor.access,
        group_configuration=group_config, resource=resource, branch=branch,
    )
    allowed = actor_can(group_config, actor, capability, resource) if resource is not None else decision.allowed
    if not allowed:
        return JsonResponse({'ok': False, 'error': 'Your assigned complaint-case role does not permit this action.'}, status=403)
    from core.services.access_control import record_capability_usage
    record_capability_usage(actor.user, 'complaint_cases', capability)
    return None


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_bootstrap(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.queue.view', group_config)
    if capability_error:
        return capability_error
    from core.services.access_control import policy_version
    from core.services.miniapp_settings import account_summary_payload, preference_payload
    from core.services.telegram_identity import user_access
    data = bootstrap_data(group_config, actor)
    from complaint_workflow.services import directory
    data['routing'] = directory(group_config, actor)
    from report_delivery.services import can_manage
    data['report_email_allowed'] = can_manage(actor.user, workflow='complaint_cases')
    data['access_policy_version'] = policy_version()
    data['personal'] = preference_payload(actor.user, 'complaint_cases')
    from core.services.table_layouts import catalogue
    data['table_catalogue'] = catalogue(actor.user, 'complaint_cases', actor.access)
    access = user_access(actor.user, 'complaint_cases', group_configuration=group_config)
    data['account'] = account_summary_payload(
        actor.user,
        'complaint_cases',
        roles=access.get('roles') or [],
        branches=access.get('branches') or [],
        products=access.get('products') or [],
    )
    return JsonResponse({'ok': True, 'data': data})


@require_http_methods(['GET'])
@miniapp_write_response
def complaint_cases_location_options(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    case = None
    if payload.get('case_id'):
        from core.services.complaint_corrections import permitted
        from core.services.complaint_cases import _case_for_group
        try:
            case = _case_for_group(group_config.group_id, payload['case_id'], actor=actor)
        except ComplaintCaseError as exc:
            return _complaint_error(request, exc)
        if not permitted(group_config, actor, case):
            return JsonResponse({'ok': False, 'error': 'You cannot edit this complaint.'}, status=403)
    capability_error = _capability_error(actor, 'complaint.case.manage' if case else 'complaint.case.create', group_config, resource=case)
    if capability_error:
        return capability_error
    from core.services.location_catalog import LocationCatalogError, location_options
    try:
        options = location_options(
            user=actor.user, access=actor.access,
            branch_value=payload.get('branch') or '',
            county_value=payload.get('county') or '',
        )
    except LocationCatalogError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    return JsonResponse({'ok': True, 'data': options})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_category_suggestion(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.queue.view', group_config)
    if capability_error:
        return capability_error
    return JsonResponse({
        'ok': True,
        'data': suggest_category(group_config, payload.get('description')),
    })


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_customer_suggestions(request):
    body = _request_payload(request)
    group, actor, error = _context(request, body)
    if error: return error
    error = _capability_error(actor, 'complaint.case.create', group)
    if error: return error
    from core.services.complaint_customer_lookup import lookup
    try:
        return JsonResponse({'ok': True, 'data': lookup(group, actor, {k:v for k,v in body.items()
            if k not in {'group_id','init_data','client_request_id'}})})
    except ComplaintCaseError as exc: return _complaint_error(request, exc)


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_voice_transcription(request):
    """Transcribe one authorized complaint field without changing its value."""
    from core.models import GroupSheetConfiguration, PortalVoiceTranscriptionAttempt
    from core.services.portal_voice import (
        VoiceInputError, cleanup_expired_transcriptions, create_transcription,
    )

    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    field_name = str(payload.get('field_name') or '').strip()
    capability = {
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION: 'complaint.case.create',
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE: 'complaint.case.close',
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_COMMENT: 'complaint.case.comment',
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_REOPEN_REASON: 'complaint.case.reopen',
    }.get(field_name)
    if not capability:
        return JsonResponse({'ok': False, 'error': 'Voice input is not enabled for this field.', 'code': 'unsupported_field'}, status=400)
    complaint_case = None
    case_id = str(payload.get('case_id') or '').strip()
    if field_name == PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION:
        if case_id:
            return JsonResponse({'ok': False, 'error': 'A new complaint recording cannot reference an existing case.', 'code': 'invalid_subject'}, status=400)
    else:
        if not case_id:
            return JsonResponse({'ok': False, 'error': 'Select a complaint before recording this note.', 'code': 'invalid_subject'}, status=400)
        try:
            complaint_case = complaint_case_for_voice(group_config, actor, case_id)
        except ComplaintCaseError as exc:
            return _complaint_error(request, exc, status=404)
    if capability == 'complaint.case.comment' and actor_can(group_config, actor, 'complaint.case.verification.comment', complaint_case):
        capability = 'complaint.case.verification.comment'
    capability_error = _capability_error(actor, capability, group_config, resource=complaint_case)
    if capability_error:
        return capability_error
    try:
        if PortalVoiceTranscriptionAttempt.objects.filter(
            expires_at__lte=timezone.now(),
        ).exclude(deletion_status='deleted').exists():
            cleanup_expired_transcriptions(limit=5)
    except Exception:
        logger.exception('Request-assisted Complaint voice cleanup failed')
    source_attempt = None
    source_id = str(payload.get('retry_attempt_id') or '').strip()
    if source_id:
        source_attempt = PortalVoiceTranscriptionAttempt.objects.filter(pk=source_id).first()
        if source_attempt is None:
            return JsonResponse({'ok': False, 'error': 'That retry recording is no longer available.', 'code': 'not_found'}, status=404)
    uploaded = request.FILES.get('audio')
    if source_attempt is None and uploaded is None:
        return JsonResponse({'ok': False, 'error': 'A recording is required.', 'code': 'empty_audio'}, status=400)
    if uploaded is not None and uploaded.size > 5 * 1024 * 1024:
        return JsonResponse({'ok': False, 'error': 'The recording is too large.', 'code': 'audio_too_large'}, status=413)
    group_record = GroupSheetConfiguration.objects.get(group_id=str(group_config.group_id))
    try:
        attempt, replayed = create_transcription(
            user=actor.user, complaint_group=group_record, complaint_case=complaint_case,
            field_name=field_name, request_id=str(payload.get('client_request_id') or ''),
            duration_ms=int(payload.get('duration_ms') or 0),
            audio=uploaded.read() if uploaded is not None else None,
            mime_type=getattr(uploaded, 'content_type', '') if uploaded is not None else '',
            source_attempt=source_attempt,
            language_mode=str(payload.get('language_mode') or ''),
        )
    except (TypeError, ValueError) as exc:
        if isinstance(exc, VoiceInputError):
            return _complaint_voice_error(exc)
        return JsonResponse({'ok': False, 'error': 'Recording duration is invalid.', 'code': 'invalid_duration'}, status=400)
    return JsonResponse({
        'ok': attempt.status == attempt.STATUS_TRANSCRIBED,
        'transcription_id': str(attempt.id), 'text': attempt.transcript,
        'status': attempt.status, 'requested_language': attempt.requested_language,
        'detected_language': attempt.detected_language,
        'retry_available': bool(attempt.drive_file_id and attempt.expires_at > timezone.now()),
        'expires_at': attempt.expires_at.isoformat(), 'idempotent_replay': replayed,
    })


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_voice_transcription_cancel(request, attempt_id: str):
    from core.models import GroupSheetConfiguration, PortalVoiceTranscriptionAttempt
    from core.services.portal_voice import VoiceInputError, resolve_transcription

    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    attempt = PortalVoiceTranscriptionAttempt.objects.select_related('complaint_case').filter(
        pk=attempt_id, user=actor.user,
    ).first()
    group_record = GroupSheetConfiguration.objects.get(group_id=str(group_config.group_id))
    if attempt is None or attempt.complaint_group_id != group_record.pk or attempt.field_name not in {
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION,
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE,
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_REOPEN_REASON,
    }:
        return JsonResponse({'ok': False, 'error': 'Voice transcription not found.'}, status=404)
    capability = {
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION: 'complaint.case.create',
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE: 'complaint.case.close',
        PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_REOPEN_REASON: 'complaint.case.reopen',
    }[attempt.field_name]
    capability_error = _capability_error(actor, capability, group_config, resource=attempt.complaint_case)
    if capability_error:
        return capability_error
    try:
        resolve_transcription(
            attempt_id=attempt.pk, user=actor.user, field_name=attempt.field_name,
            complaint_group=group_record, complaint_case=attempt.complaint_case,
            accepted=False,
        )
    except VoiceInputError as exc:
        return _complaint_voice_error(exc)
    return JsonResponse({'ok': True, 'status': 'cancelled'})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_settings_personal(request):
    """Persist only the authenticated officer's Complaint Case preferences."""
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.queue.view', group_config)
    if capability_error:
        return capability_error
    from core.services.miniapp_settings import update_preference
    try:
        return JsonResponse({'ok': True, 'data': update_preference(actor.user, 'complaint_cases', payload.get('preferences') or {},
            expected_layouts=payload.get('expected_table_layouts'))})
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_list(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.queue.view', group_config)
    if capability_error:
        return capability_error
    try:
        result = list_cases_page(
            group_config, actor,
            reporting_team=payload.get('reporting_team') or '',
            query=str(payload.get('query') or ''), status=str(payload.get('status') or 'pending'),
            branch=str(payload.get('branch') or ''), category=str(payload.get('category') or ''),
            county=str(payload.get('county') or ''), date_from=payload.get('date_from'), date_to=payload.get('date_to'),
            order=str(payload.get('order') or ''), stage=str(payload.get('stage') or ''),
            cursor=str(payload.get('cursor') or ''), limit=10,
            page=payload.get('page') if 'page' in payload else None, page_size=10,
        )
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    return JsonResponse({
        'ok': True,
        'cases': result['items'],
        'counts': result.get('counts', {}),
        'next_cursor': result['next_cursor'],
        'pagination': result.get('pagination'),
        'filter_options': result.get('filter_options', {}),
        'start_index': result.get('start_index', 0),
    })


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_list_fragment(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.queue.view', group_config)
    if capability_error:
        return capability_error
    try:
        result = list_cases_page(
            group_config, actor,
            reporting_team=payload.get('reporting_team') or '',
            query=str(payload.get('query') or ''), status=str(payload.get('status') or 'pending'),
            branch=str(payload.get('branch') or ''), category=str(payload.get('category') or ''),
            county=str(payload.get('county') or ''), date_from=payload.get('date_from'), date_to=payload.get('date_to'),
            page=payload.get('page') or 1, page_size=10,
        )
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    return render(request, 'complaint_cases/partials/case_list.html', {
        'cases': result['items'],
        'counts': result.get('counts', {}),
        'next_cursor': result['next_cursor'],
        'start_index': result.get('start_index', 0),
        'pagination': result.get('pagination'),
    })


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_global_overview(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.complaint_register import register_overview
    return JsonResponse({'ok': True, 'data': register_overview()})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_global_list(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.complaint_register import register_page
    try:
        result = register_page(
            filters=payload.get('filters') or {}, page=payload.get('page') or 1,
            page_size=50, sort=str(payload.get('sort') or '-reported_at'),
        )
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    return JsonResponse({'ok': True, **result})


def _global_target_actions(actor, item: dict) -> dict[str, bool]:
    """Re-resolve target-group grants; launch-group authority never leaks into writes."""
    from core.models import GroupSheetConfiguration
    from core.services.group_config import GroupConfig

    row = GroupSheetConfiguration.objects.filter(group_id=item['group_id'], enabled=True).first()
    if not row or str((row.workflow or {}).get('type') or 'case') != 'case':
        return {'close': False, 'reopen': False, 'complete_details': False, 'sync_retry': False}
    target_config = GroupConfig(**row.as_group_config_kwargs())
    try:
        target_actor = staff_actor_for_user(target_config, actor.user)
    except ComplaintCaseError:
        return {'close': False, 'reopen': False, 'complete_details': False, 'sync_retry': False}
    from core.models import ParsedMessage
    case = ParsedMessage.objects.get(pk=item['id'], group_id=row.group_id)
    from complaint_workflow.services import actions, detail
    from core.services.complaint_cases import case_evidence
    if actor_can(target_config, target_actor, 'complaint.queue.view', case):
        info = detail(target_config, target_actor, case)
        for key in ('workflow_version', 'action_note', 'actioned_at', 'actioned_by', 'return_note', 'returned_by', 'returned_at'):
            item[key] = info[key]
        if actor_can(target_config, target_actor, 'complaint.case.evidence.view', case):
            item['evidence'] = case_evidence(target_config, target_actor, case)
    return {
        'close': actor_can(target_config, target_actor, 'complaint.case.close', case),
        'comment': actor_can(target_config, target_actor, 'complaint.case.comment', case),
        'verification_comment': actor_can(target_config, target_actor, 'complaint.case.verification.comment', case),
        'reopen': actor_can(target_config, target_actor, 'complaint.case.reopen', case),
        **actions(target_config, target_actor, case),
        'complete_details': actor_can(target_config, target_actor, 'complaint.case.details.complete'),
        'sync_retry': (
            complaint_sheet_projection_enabled(target_config, case)
            and actor_can(target_config, target_actor, 'complaint.case.sync.retry')
        ),
    }


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_global_detail(request, case_uuid):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.complaint_register import register_case
    try:
        item = register_case(str(case_uuid))
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc, status=404)
    item['actions'] = _global_target_actions(actor, item)
    return JsonResponse({'ok': True, 'case': item})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_global_export(request):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    export_scope = payload.get('export_scope', 'report')
    if export_scope not in {'report', 'hb_group'}:
        return JsonResponse({'ok': False, 'error': 'Choose a valid export.'}, status=400)
    if export_scope == 'report':
        capability_error = _capability_error(actor, 'complaint.reports.view', group_config)
        if capability_error:
            return capability_error
    capability_error = _capability_error(actor, 'complaint.case.export', group_config)
    if capability_error:
        return capability_error
    if export_scope == 'report' and payload.get('confirm_all') is not True and payload.get('confirm_results') is not True:
        return JsonResponse({
            'ok': False,
            'code': 'export_confirmation_required',
            'message': 'Confirm that you intend to export every complaint case across all groups.',
        }, status=400)
    from core.services.complaint_register import export_filename, export_register_xlsx, hb_export_queryset as _hb_export_queryset
    export_request_id = str(
        payload.get('client_request_id') or request.headers.get('X-Request-ID') or ''
    )
    export_filters = ({'reporting_team': 'HB', 'historical_scope': 'include'} if export_scope == 'hb_group' else
        _complaint_report_filters(payload) if payload.get('confirm_results') is True else
        {'historical_scope':payload.get('historical_scope') or 'exclude', 'reporting_team':payload.get('reporting_team') or 'JBL'})
    filename = export_filename(filtered=export_filters is not None, reporting_team=export_filters.get('reporting_team', 'JBL'))
    from core.services.complaint_register import validate_report_filters, encode_export_filters
    if export_filters is not None:
        try:
            validate_report_filters(export_filters)
        except ComplaintCaseError as exc:
            return JsonResponse({'ok': False, 'message': str(exc), 'code': 'invalid_report_query'}, status=400)
    if payload.get('delivery') == 'signed_url':
        token = signing.dumps({
            'user_id': str(actor.user.pk),
            'group_id': str(group_config.group_id),
            'request_id': export_request_id,
            'export_scope': export_scope,
            'filter_token': encode_export_filters(export_filters) if export_filters is not None else None,
        }, salt='complaint-register-download', compress=True)
        return JsonResponse({
            'ok': True,
            'download_url': request.build_absolute_uri(reverse(
                'complaint_cases_global_export_download', args=[token],
            )),
            'filename': filename,
        })
    try:
        workbook, row_count = export_register_xlsx(
            actor=actor.user,
            request_id=export_request_id,
            filters=export_filters,
            overview=export_scope == 'report', base_queryset=_hb_export_queryset(group_config, actor) if export_scope == 'hb_group' else None,
        )
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    response = HttpResponse(
        workbook,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['X-Export-Row-Count'] = str(row_count)
    return response


@csrf_exempt
@require_http_methods(['GET', 'HEAD'])
def complaint_cases_global_export_download(request, token: str):
    """Serve an authorized XLSX through an HTTPS URL Telegram can download."""
    try:
        payload = signing.loads(
            token, salt='complaint-register-download', max_age=300,
        )
        user_id = str(payload['user_id'])
        group_id = str(payload['group_id'])
        export_request_id = str(payload['request_id'])
        export_scope = payload.get('export_scope', 'report')
        if export_scope not in {'report', 'hb_group'}:
            raise ValueError('Invalid export scope')
        from core.services.complaint_register import decode_export_filters
        export_filters = decode_export_filters(payload['filter_token']) if payload.get('filter_token') else None
    except (signing.BadSignature, signing.SignatureExpired, KeyError, TypeError, ValueError):
        return JsonResponse({'ok': False, 'error': 'This download link has expired.'}, status=404)

    actor_user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    group_config = GroupRegistry.get_instance().get_group(group_id)
    if not actor_user or not group_config or not is_complaint_workflow(group_config):
        return JsonResponse({'ok': False, 'error': 'This download is no longer authorized.'}, status=403)
    try:
        actor = staff_actor_for_user(group_config, actor_user)
    except ComplaintCaseError:
        return JsonResponse({'ok': False, 'error': 'This download is no longer authorized.'}, status=403)
    if not (
        (export_scope == 'hb_group' or actor_can(group_config, actor, 'complaint.reports.view'))
        and actor_can(group_config, actor, 'complaint.case.export')
    ):
        return JsonResponse({'ok': False, 'error': 'This download is no longer authorized.'}, status=403)

    from core.services.complaint_register import export_filename, export_register_xlsx, hb_export_queryset as _hb_export_queryset
    if export_scope == 'hb_group':
        export_filters = {'reporting_team': 'HB', 'historical_scope': 'include'}
    filename = export_filename(filtered=export_filters is not None, reporting_team=(export_filters or {}).get('reporting_team', 'JBL'))
    workbook = b''
    row_count = ''
    if request.method == 'GET':
        try:
            workbook, row_count = export_register_xlsx(
                actor=actor_user, request_id=export_request_id,
                filters=export_filters,
                overview=export_scope == 'report', base_queryset=_hb_export_queryset(group_config, actor) if export_scope == 'hb_group' else None,
            )
        except Exception as exc:
            return _unexpected_complaint_error(request, exc)
    response = HttpResponse(
        workbook,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    response['Access-Control-Allow-Origin'] = 'https://web.telegram.org'
    if row_count != '':
        response['X-Export-Row-Count'] = str(row_count)
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['GET'])
@miniapp_write_response
def complaint_reports_data(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.complaint_register import complaint_report_page
    try:
        result = complaint_report_page(
            overview=str(payload.get('overview')) == '1',
            filters=_complaint_report_filters(payload),
            page=payload.get('page') or 1,
            page_size=payload.get('page_size') or 50,
            sort=payload.get('sort') or '-date_reported',
        )
    except ComplaintCaseError as exc:
        return JsonResponse({'ok': False, 'message': str(exc), 'code': 'invalid_report_query'}, status=400)
    response = JsonResponse(result)
    response['Cache-Control'] = 'private, no-store'
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['GET'])
@miniapp_write_response
def complaint_reports_summary(request):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.reports.view', group_config)
    if capability_error:
        return capability_error
    from core.services.complaint_register import complaint_report_summary
    try:
        result = complaint_report_summary(
            overview=str(payload.get('overview')) == '1',
            filters=_complaint_report_filters(payload),
            granularity=payload.get('granularity') or 'month',
        )
    except ComplaintCaseError as exc:
        return JsonResponse({'ok': False, 'message': str(exc), 'code': 'invalid_report_query'}, status=400)
    response = JsonResponse(result)
    response['Cache-Control'] = 'private, no-store'
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_create(request):
    started_at = time.monotonic()
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.create', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import browser_write, queue_sheet
        from core.models import ParsedMessage
        with browser_write(group_config, actor, 'cases/create/', payload, request.FILES.getlist('evidence')) as retained:
            result = create_complaint_case(group_config, actor, payload, retained['files'])
            if result.get('publication_deferred'):
                case = retained['case'] or ParsedMessage.objects.get(pk=result['case']['id'], group_id=group_config.group_id)
                queue_sheet(group_config, case)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    if not actor_can_access_case(group_config, actor, 'complaint.case.source.view', result['case']['case_id']):
        result['case'].pop('raw_message', None)
    message = 'Complaint created.' if result['created'] else 'Existing complaint opened.'
    if result.get('sheet_projection_enabled', False) and not result.get('synced_to_sheet', False):
        message += ' The Sheet sync is pending.'
    response = JsonResponse(
        {'ok': True, 'case': result['case'], 'message': message,
         'publication_deferred': result.get('publication_deferred', False)},
        status=201 if result['created'] else 200,
    )
    elapsed_ms = (time.monotonic() - started_at) * 1000
    response['Server-Timing'] = f'complaint_create;dur={elapsed_ms:.1f}'
    if elapsed_ms >= 5000:
        logger.warning(
            'Complaint local create exceeded five seconds: duration_ms=%.1f files=%s group=%s request_id=%s',
            elapsed_ms, len(request.FILES.getlist('evidence')), group_config.group_id, request_reference(request),
        )
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_finish_created(request, case_id: str):
    """Complete Drive and Sheet work after the canonical case was committed."""
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.create', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import browser_write
        from core.models import ParsedMessage
        case = ParsedMessage.objects.filter(message_id=case_id, group_id=group_config.group_id).first()
        if case is None:
            raise ComplaintCaseError('Complaint not found in this workspace.')
        with browser_write(group_config, actor, f'cases/{case.pk}/finish-created/', payload, request.FILES.getlist('evidence')) as retained:
            detail = finish_created_case(group_config, actor, case_id,
                creation_request_id=str(payload.get('creation_request_id') or ''), uploaded_files=retained['files'])
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    return JsonResponse({
        'ok': True, 'case': detail,
        'message': 'Changes saved. Publication is queued.',
    })


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_detail(request, case_id: str):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.queue.view', group_config)
    if capability_error:
        return capability_error
    try:
        if payload.get('publication_only') is True:
            from core.services.complaint_cases import publication_status
            return JsonResponse({'ok': True, 'case': publication_status(group_config, actor, case_id)})
        detail = case_detail(group_config, case_id, actor)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc, status=404)
    if not actor_can_access_case(group_config, actor, 'complaint.case.source.view', case_id):
        detail.pop('raw_message', None)
    return JsonResponse({'ok': True, 'case': detail})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_update(request, case_id: str):
    """Temporary cached-client transition endpoint."""
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.update', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import browser_write
        from core.models import ParsedMessage
        case = ParsedMessage.objects.filter(message_id=case_id, group_id=group_config.group_id).first()
        if case is None:
            raise ComplaintCaseError('Complaint not found in this workspace.')
        action = 'reopen' if payload.get('status') == 'Reopened' else 'resolve'
        with browser_write(group_config, actor, f'cases/{case.pk}/{action}/', payload, request.FILES.getlist('evidence')) as retained:
            result = update_case(group_config, actor, case_id, payload, retained['files'])
    except ComplaintCaseConflict as exc:
        return _conflict_response(group_config, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    if not actor_can_access_case(group_config, actor, 'complaint.case.source.view', case_id):
        result.pop('raw_message', None)
    logger.warning(
        'Deprecated complaint update endpoint used for case %s by user %s.',
        case_id, actor.user.pk,
    )
    response = JsonResponse({'ok': True, 'case': result, 'message': 'Case transition saved.'})
    response['Deprecation'] = 'true'
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_complete_details(request, case_id: str):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.details.complete', group_config)
    if capability_error:
        return capability_error
    try:
        result = complete_review_details(group_config, actor, case_id, payload)
    except ComplaintCaseConflict as exc:
        return _conflict_response(group_config, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    return JsonResponse({'ok': True, 'case': result, 'message': 'Required details completed.'})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_correct(request, case_id: str):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.manage', group_config)
    if capability_error:
        return capability_error
    try:
        from core.services.complaint_corrections import correct, permitted
        if not permitted(group_config, actor):
            return JsonResponse({'ok': False, 'code': 'permission_denied', 'error': 'Only Complaints IT can correct fields.'}, status=403)
        result = correct(group_config, actor, case_id, payload)
    except ComplaintCaseConflict as exc:
        return _conflict_response(group_config, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    return JsonResponse({'ok': True, 'case': result, 'message': 'Correction saved.'})


def _conflict_response(group_config, actor, case_id: str, exc: ComplaintCaseConflict):
    current = case_detail(group_config, case_id, actor)
    current.pop('raw_message', None)
    return JsonResponse({
        'ok': False,
        'error': str(exc),
        'code': 'revision_conflict',
        'current_revision': exc.current_revision,
        'current_case': current,
    }, status=409)


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_resolve(request, case_id: str):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.close', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import browser_write
        from core.models import ParsedMessage
        case = ParsedMessage.objects.filter(message_id=case_id, group_id=group_config.group_id).first()
        if case is None:
            raise ComplaintCaseError('Complaint not found in this workspace.')
        with browser_write(group_config, actor, f'cases/{case.pk}/resolve/', payload, request.FILES.getlist('evidence')) as retained:
            if retained['attempt'] and retained['attempt'].committed_at:
                result = case_detail(group_config, case_id, actor)
            else:
                result = resolve_case(group_config, actor, case_id, payload, retained['files'])
    except ComplaintCaseConflict as exc:
        return _conflict_response(group_config, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    return JsonResponse({'ok': True, 'case': result, 'message': 'Marked actioned.' if result.get('status') == 'ACTIONED' else 'Complaint resolved.'})


@csrf_exempt  # Verified Telegram initData, not cookie-based authentication.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_comment(request, case_id: str):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    kind = payload.get('comment_type', 'hb')
    if kind not in {'hb', 'jbl'}: return JsonResponse({'ok': False, 'error': 'Choose HB or JBL comment.'}, status=400)
    capability_error = _capability_error(actor, 'complaint.case.verification.comment' if kind == 'jbl' else 'complaint.case.comment', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import browser_write
        from core.models import ParsedMessage
        case = ParsedMessage.objects.filter(message_id=case_id, group_id=group_config.group_id).first()
        if case is None:
            raise ComplaintCaseError('Complaint not found in this workspace.')
        files = request.FILES.getlist('evidence')
        action = 'verification-comment' if kind == 'jbl' else 'comment'
        if not actor_can(group_config, actor, 'complaint.case.verification.comment' if kind == 'jbl' else 'complaint.case.comment', case):
            return JsonResponse({'ok': False, 'error': 'Your team cannot add this type of comment to this complaint.'}, status=403)
        with browser_write(group_config, actor, f'cases/{case.pk}/{action}/', payload, files) as retained:
            if retained['attempt'] and retained['attempt'].committed_at:
                result = case_detail(group_config, case_id, actor)
            else:
                result = comment_case(group_config, actor, case_id, payload, retained['files'], kind=kind)
    except ComplaintCaseConflict as exc:
        return _conflict_response(group_config, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    return JsonResponse({'ok': True, 'case': result, 'message': 'Comment saved.'})


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_reopen(request, case_id: str):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.reopen', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import browser_write
        from core.models import ParsedMessage
        case = ParsedMessage.objects.filter(message_id=case_id, group_id=group_config.group_id).first()
        if case is None:
            raise ComplaintCaseError('Complaint not found in this workspace.')
        if not actor_can(group_config, actor, 'complaint.case.reopen', case):
            return JsonResponse({'ok': False, 'error': 'Only the reporting team can reopen this complaint.'}, status=403)
        with browser_write(group_config, actor, f'cases/{case.pk}/reopen/', payload, request.FILES.getlist('evidence')) as retained:
            if retained['attempt'] and retained['attempt'].committed_at:
                result = case_detail(group_config, case_id, actor)
            else:
                result = reopen_case(group_config, actor, case_id, payload, retained['files'])
    except ComplaintCaseConflict as exc:
        return _conflict_response(group_config, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    except Exception as exc:
        return _unexpected_complaint_error(request, exc)
    return JsonResponse({'ok': True, 'case': result, 'message': 'Complaint reopened.'})


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_local_evidence_preview(request):
    """Preview an officer's selected PDF without storing or publishing its bytes."""
    payload = _request_payload(request)
    group, actor, error = _context(request, payload)
    if error:
        return error
    if error := _capability_error(actor, 'complaint.case.evidence.manage', group):
        return error
    document = request.FILES.get('file')
    if not document:
        return _complaint_error(request, ComplaintCaseError('Choose a PDF to preview.'))
    try:
        from core.services.complaint_cases import detected_upload_type, validate_uploaded_files
        from core.services.secure_media_preview import pdf_preview_html
        validate_uploaded_files([document])
        if detected_upload_type(document) != 'application/pdf':
            raise ComplaintCaseError('Choose a PDF to preview.')
        content = pdf_preview_html(document.read(), 'Selected evidence', show_filename=False)
    except (ComplaintCaseError, ValueError) as exc:
        return _complaint_error(request, exc)
    response = HttpResponse(content, content_type='text/html; charset=utf-8')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_evidence_access(request, evidence_id: str):
    payload = _request_payload(request)
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.evidence.view', group_config)
    if capability_error:
        return capability_error
    try:
        evidence = evidence_for_preview(group_config, actor, evidence_id)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc, status=404)
    try:
        content = getattr(evidence, 'preview_content', None) or GoogleDriveMediaStorage().download(evidence.drive_file_id)
    except Exception:
        logger.exception('Could not stream complaint evidence %s.', evidence.pk)
        return JsonResponse({
            'ok': False,
            'error': 'The evidence could not be loaded from secure storage. Please retry shortly.',
        }, status=503)

    mime_type = str(evidence.mime_type or '').lower().split(';', 1)[0]
    if mime_type == 'application/pdf':
        try:
            from core.services.secure_media_preview import pdf_preview_html

            content = pdf_preview_html(content, evidence.original_filename or 'Complaint evidence.pdf')
            mime_type = 'text/html; charset=utf-8'
        except Exception:
            logger.exception('Could not prepare complaint PDF evidence %s.', evidence.pk)
            return JsonResponse({
                'ok': False,
                'error': 'This PDF could not be prepared for in-app viewing. Please retry shortly.',
            }, status=503)

    record_evidence_preview(group_config, actor, evidence)
    from django.utils.http import content_disposition_header

    response = HttpResponse(content, content_type=mime_type)
    response['Content-Disposition'] = content_disposition_header(
        False, evidence.storage_filename or evidence.original_filename or 'complaint-evidence'
    )
    response['Cache-Control'] = 'private, no-store, max-age=0'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt  # Verified Telegram initData is the non-cookie authentication mechanism.
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_recovery_status(request):
    payload = _request_payload(request)
    group, actor, error = _context(request, payload)
    if error:
        return error
    if error := _capability_error(actor, 'complaint.queue.view', group):
        return error
    from core.services.complaint_recovery import status_payload
    from core.services.miniapp_recovery import status_response
    return status_response(status_payload(group, actor, page=payload.get('page', 1)))


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_cases_sync_retry(request, case_id: str):
    payload = _request_payload(request)
    key_error = _bind_miniapp_write_request(request, payload)
    if key_error:
        return key_error
    group_config, actor, error = _context(request, payload)
    if error:
        return error
    capability_error = _capability_error(actor, 'complaint.case.sync.retry', group_config)
    if capability_error:
        return capability_error
    try:
        from complaint_publications.services import request_retry
        from core.models import ParsedMessage
        case = ParsedMessage.objects.filter(group_id=group_config.group_id, message_id=case_id).first()
        if case is None:
            raise ComplaintCaseError('Complaint not found in this group.')
        if not actor_can_access_case(group_config, actor, 'complaint.case.sync.retry', case_id):
            return JsonResponse({'ok': False, 'error': 'This publication is outside your scope.'}, status=403)
        request_retry(group_config, actor, case, refresh_snapshot=payload.get('refresh_snapshot') is True,
                      request_id=payload.get('client_request_id', ''))
        detail = case_detail(group_config, case_id, actor)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
    return JsonResponse({'ok': True, 'case': detail, 'message': 'Publication queued. Check status for the result.'})


@csrf_exempt
@require_http_methods(['POST'])
@miniapp_write_response
def complaint_workflow_action(request, action, case_id=''):
    from complaint_workflow import services
    from core.services.complaint_cases import update_case
    payload = _request_payload(request)
    error = _bind_miniapp_write_request(request, payload)
    if error:
        return error
    group, actor, error = _context(request, payload)
    if error:
        return error
    error = _capability_error(actor, 'complaint.queue.view', group)
    if error:
        return error
    try:
        if action == 'reminders':
            from hashlib import sha256
            from complaint_workflow.reminders import dispatch
            if not services.permitted(group, actor, 'IT'):
                raise ComplaintCaseError('Only Complaints IT can trigger reminders.')
            if not payload.get('client_request_id'):
                raise ComplaintCaseError('A request ID is required.')
            try:
                missing_routes, deliveries = [], []
                command = sha256(payload['client_request_id'].encode()).hexdigest()
                counts = dispatch(manual_group=group.group_id, command=command, preview=payload.get('send') is not True,
                                  on_missing=missing_routes.append, details=deliveries)
            except RuntimeError as exc:
                raise ComplaintCaseError('Check the Telegram bot and Complaints launcher settings.') from exc
            return JsonResponse({'ok': True, 'counts': counts, 'missing_routes': missing_routes, 'deliveries': deliveries})
        if action == 'team':
            if 'channels' in payload or 'whatsapp_consent' in payload:
                from complaint_workflow.channels import configure
                configure(group, actor, payload)
            elif 'resolution_days' in payload:
                services.set_target(group, actor, payload)
            else:
                services.save_team(group, actor, payload)
            return JsonResponse({'ok': True, 'routing': services.directory(group, actor)})
        if action == 'pump':
            from complaint_publications.worker import pump
            return JsonResponse({'ok': True, **pump(group)})
        if action == 'assign':
            services.assign(group, actor, case_id, payload)
            result = case_detail(group, case_id, actor)
        else:
            from complaint_publications.services import browser_write
            case = services.ParsedMessage.objects.filter(group_id=group.group_id, message_id=case_id,
                source='complaint_mini_app').first()
            if not case:
                raise ComplaintCaseError('This complaint is unavailable.')
            with browser_write(group, actor, f'cases/{case.pk}/verify/', payload, []):
                result = update_case(group, actor, case_id, {
                    'client_request_id': payload.get('client_request_id'),
                    'expected_revision': payload.get('expected_revision'),
                    'status': 'Closed' if action == 'verify' else 'Open',
                    'resolution_text': '' if action == 'verify' else payload.get('reason'),
                }, [], required_capability=services.VERIFY)
        if not actor_can_access_case(group, actor, 'complaint.case.source.view', case_id):
            result.pop('raw_message', None)
        return JsonResponse({'ok': True, 'case': result})
    except ComplaintCaseConflict as exc:
        return _conflict_response(group, actor, case_id, exc)
    except ComplaintCaseError as exc:
        return _complaint_error(request, exc)
