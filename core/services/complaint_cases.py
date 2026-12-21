"""Complaint case Mini App services: authorization, case updates, map data, and evidence."""
from __future__ import annotations

from core.services.presentation import display_name

import hashlib
import json
import logging
import re
import base64
import binascii
from dataclasses import dataclass
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from core.services.workflow_links import include_record_reference

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q, Count, Case, When, Value, IntegerField, DateTimeField, F
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.text import get_valid_filename

from core.models import (
    CaseUpdate,
    ComplaintCaseControl,
    ComplaintCaseEvent,
    ComplaintCaseEvidence,
    ComplaintCaseImportItem,
    ComplaintCaseSequence,
    ComplaintCategory,
    ComplaintCategoryAlias,
    GroupSheetConfiguration,
    JawabuCustomer,
    OperationalLocation,
    ParsedMessage,
    ProcessedMessage,
    RawMessage,
)
from core.services.identifiers import normalize_kenyan_phone, validate_kenyan_national_id
from core.services.order_approval import GoogleDriveMediaStorage
from core.services.sheets import append_parsed_message_to_sheet, get_sheets_service


logger = logging.getLogger(__name__)


ACTIVE_STATUSES = {'Acknowledged', 'Actioned', 'Open', 'Reopened', 'In Progress', 'Review Needed', ''}
STATUS_VALUES = {'Acknowledged', 'Actioned', 'Open', 'Reopened', 'In Progress', 'Closed'}
MANAGER_ROLE = 'MANAGER'


def _voice_group(group_config) -> GroupSheetConfiguration:
    return GroupSheetConfiguration.objects.get(group_id=str(group_config.group_id))


def _validate_complaint_voice(
    *, fields: dict[str, Any], actor: 'ComplaintCaseActor', group_config,
    field_name: str, case: ParsedMessage | None = None,
):
    attempt_id = str(fields.get('voice_transcription_id') or '').strip()
    if not attempt_id:
        return None
    from core.services.portal_voice import VoiceInputError, validate_transcription_reference
    try:
        return validate_transcription_reference(
            attempt_id=attempt_id, user=actor.user, field_name=field_name,
            complaint_group=_voice_group(group_config), complaint_case=case,
        )
    except VoiceInputError as exc:
        raise ComplaintCaseError(str(exc)) from exc


def _accept_complaint_voice(
    *, attempt_id: str, actor: 'ComplaintCaseActor', group_config,
    field_name: str, case: ParsedMessage, accepted_text: str,
) -> None:
    if not attempt_id:
        return
    from core.services.portal_voice import resolve_transcription
    resolve_transcription(
        attempt_id=attempt_id, user=actor.user, field_name=field_name,
        complaint_group=_voice_group(group_config), complaint_case=case,
        accepted_text=accepted_text,
    )
class ComplaintCaseError(ValueError):
    """Staff-safe complaint Mini App validation error."""

    def __init__(self, message: str, *, field_errors=None):
        super().__init__(message)
        self.field_errors = field_errors or {}


class ComplaintCaseConflict(ComplaintCaseError):
    """The client edited a stale complaint revision."""

    def __init__(self, message: str, *, current_revision: int):
        super().__init__(message)
        self.current_revision = current_revision


@dataclass(frozen=True)
class ComplaintCaseActor:
    user: Any
    name: str
    telegram_id: str
    username: str
    role: str
    capabilities: frozenset[str]
    access: dict | None = None
    roles: tuple[str, ...] = ()

    @property
    def is_manager(self) -> bool:
        return 'complaint.case.manage' in self.capabilities


def is_complaint_workflow(group_config) -> bool:
    return str((getattr(group_config, 'workflow', None) or {}).get('type') or 'case') == 'case'


def complaint_sheet_projection_enabled(group_config, case=None) -> bool:
    """Return the backwards-compatible Complaint Cases publication gate."""
    from core.services.complaint_routing import addressed_team
    return bool(getattr(group_config, 'complaint_sheet_projection_enabled', True)) and (
        case is None or addressed_team(case) == 'HB')


def available_categories(group_config):
    """Return active global categories not restricted away from this group."""
    group_id = str(getattr(group_config, 'group_id', '') or '')
    return ComplaintCategory.objects.filter(active=True).filter(
        Q(availability__isnull=True)
        | Q(availability__active=True, availability__group_configuration__group_id=group_id)
    ).distinct().order_by('label')


def resolve_category(group_config, value: Any) -> ComplaintCategory:
    text = ' '.join(str(value or '').split())
    normalized = re.sub(r'[^a-z0-9]+', ' ', text.casefold()).strip()
    categories = available_categories(group_config)
    category = categories.filter(Q(key=text) | Q(label__iexact=text)).first()
    if not category and normalized:
        alias = ComplaintCategoryAlias.objects.filter(
            category__in=categories, normalized_alias=normalized, active=True,
        ).select_related('category').first()
        category = alias.category if alias else None
    if not category:
        raise ComplaintCaseError('Select an available complaint category.')
    return category


def suggest_category(group_config, description: Any) -> dict[str, Any]:
    """Return an allowlisted AI suggestion without assigning workflow state."""
    from core.services.complaint_category_inference import suggest_category as infer_category

    return infer_category(available_categories(group_config), description)


def resolve_branch(value: Any) -> OperationalLocation | None:
    text = ' '.join(str(value or '').split())
    if not text:
        return None
    normalized = re.sub(r'[^a-z0-9]+', '_', text.casefold().replace('\u2019', "'")).strip('_')
    return OperationalLocation.objects.filter(location_type='branch', active=True).filter(
        Q(name__iexact=text) | Q(code__iexact=text)
        | Q(aliases__normalized_alias=normalized, aliases__active=True),
    ).distinct().first()


def match_customer(customer_id: str, customer_phone: str) -> tuple[JawabuCustomer | None, str]:
    id_matches = JawabuCustomer.objects.none()
    phone_matches = JawabuCustomer.objects.none()
    if customer_id:
        id_matches = JawabuCustomer.objects.filter(national_id__iexact=customer_id)
    if customer_phone:
        normalized_phone = normalize_kenyan_phone(customer_phone) or customer_phone
        phone_matches = JawabuCustomer.objects.filter(
            Q(primary_phone=normalized_phone) | Q(phone_history__phone=normalized_phone),
        ).distinct()
    id_ids = set(id_matches.values_list('pk', flat=True))
    phone_ids = set(phone_matches.values_list('pk', flat=True))
    if len(id_ids) == 1 and len(phone_ids) == 1 and id_ids != phone_ids:
        return None, 'conflict'
    if len(id_ids) == 1:
        return id_matches.first(), 'exact_id'
    if len(phone_ids) == 1:
        return phone_matches.first(), 'exact_phone'
    if len(id_ids) > 1 or len(phone_ids) > 1:
        return None, 'ambiguous'
    return None, 'unmatched'


def ensure_case_control(case: ParsedMessage, group_config=None) -> ComplaintCaseControl:
    try:
        control = case.complaint_control
        return ensure_control_reference(control)
    except ComplaintCaseControl.DoesNotExist:
        pass
    category = None
    if group_config:
        try:
            category = resolve_category(group_config, case.complaint_category or 'General complaint')
        except ComplaintCaseError:
            categories = available_categories(group_config)
            category = categories.filter(key='other-complaint').first() or categories.filter(
                label__iexact='Other Complaint',
            ).first()
    branch = resolve_branch(case.branch_region)
    from core.services.location_catalog import resolve_location
    county = resolve_location(case.county, location_type='county') if case.county else None
    sub_county = resolve_location(
        case.sub_county, location_type='sub_county', parent=county,
    ) if case.sub_county else None
    customer, match_status = match_customer(case.customer_id, case.customer_phone)
    priority = category.default_priority if category else 'normal'
    target = {'high': 24, 'normal': 72, 'low': 120}[priority]
    started = case.timestamp or case.created_at or timezone.now()
    control, _ = ComplaintCaseControl.objects.get_or_create(
        parsed_message=case,
        defaults={
            'category': category, 'branch_ref': branch, 'county_ref': county,
            'sub_county_ref': sub_county, 'customer': customer,
            'customer_match_status': match_status, 'priority': priority,
            'sla_target_hours': target, 'sla_started_at': started,
            'sla_due_at': started + timedelta(hours=target),
            'sync_status': (
                'success' if case.synced_to_sheets and not case.last_sync_error
                else ('pending' if complaint_sheet_projection_enabled(group_config, case) else 'not_required')
            ),
        },
    )
    return ensure_control_reference(control)


def staff_actor_for_user(group_config, canonical_user, *, identity=None) -> ComplaintCaseActor:
    """Authorize an already resolved canonical Django user for one complaint group."""
    if canonical_user is None or not canonical_user.is_active:
        raise ComplaintCaseError('Your Telegram account is not configured for complaint cases in this group.')
    profile = getattr(canonical_user, 'staff_profile', None)
    telegram_id = str(
        getattr(identity, 'telegram_id', '') or getattr(profile, 'telegram_id', '') or ''
    ).strip()
    username = str(
        getattr(identity, 'username', '') or getattr(profile, 'telegram_username', '') or ''
    ).strip().lower().lstrip('@')
    from core.services.telegram_identity import user_access
    access = user_access(canonical_user, 'complaint_cases', group_configuration=group_config)
    if not access['authorized']:
        raise ComplaintCaseError('Your Telegram account is not configured for complaint cases in this group.')
    roles = {str(role).upper() for role in access['roles']}
    from core.services.access_policies import WORKFLOW_ROLES
    role_order = {
        role_code: index
        for index, (role_code, _label) in enumerate(WORKFLOW_ROLES['complaint_cases'])
    }
    ordered_roles = tuple(sorted(roles, key=lambda value: (role_order.get(value, 999), value)))
    role = MANAGER_ROLE if MANAGER_ROLE in roles else (
        'OFFICER' if 'OFFICER' in roles else ('HB_STAFF' if 'HB_STAFF' in roles else ('IT' if 'IT' in roles else ''))
    )
    if not role:
        raise ComplaintCaseError('Your user has no complaint-case role for this group.')
    from core.services.workflow_capabilities import effective_capability_keys
    return ComplaintCaseActor(
        user=canonical_user,
        name=canonical_user.get_full_name() or canonical_user.get_username(),
        telegram_id=telegram_id,
        username=username,
        role=role,
        capabilities=frozenset(effective_capability_keys(canonical_user, 'complaint_cases', access=access)),
        access=access,
        roles=ordered_roles,
    )


def staff_actor_for_payload(group_config, auth_payload: dict) -> ComplaintCaseActor:
    """Compatibility adapter for service callers that still hold raw auth fields."""
    user = _telegram_user(auth_payload)
    telegram_id = str(user.get('id') or '').strip()
    username = str(user.get('username') or '').strip().lower().lstrip('@')
    if not telegram_id and not username:
        raise ComplaintCaseError('Telegram identity is missing. Reopen Complaints from Telegram.')
    from core.services.telegram_identity import identity_from_user_payload, resolve_or_bind_telegram_user
    identity = identity_from_user_payload(user)
    canonical_user = resolve_or_bind_telegram_user(identity) if telegram_id else None
    return staff_actor_for_user(group_config, canonical_user, identity=identity)


def actor_can(group_config, actor: ComplaintCaseActor, capability: str, case: ParsedMessage | None = None) -> bool:
    from core.services.workflow_access import workflow_access_decision
    from core.services.complaint_routing import permits, RECEIVER_ACTIONS, REPORTER_ACTIONS
    if case is not None and str(case.group_id) != str(group_config.group_id):
        return False
    decision = workflow_access_decision(
        actor.user, 'complaint_cases', capability, access=actor.access,
        # Complaint transitions use the existing shared queue within a group.
        resource=None if capability in RECEIVER_ACTIONS | REPORTER_ACTIONS | {'complaint.queue.view'} else case,
        group_configuration=group_config,
    )
    return decision.allowed and (case is None or permits(
        actor, capability, case,
        # Active superusers receive their workflow roles from user_access, without grant rows.
        roles=decision.roles if actor.access is not None and not actor.user.is_superuser else None))


def actor_can_access_case(group_config, actor: ComplaintCaseActor, capability: str, case_id: str) -> bool:
    try:
        case = _case_for_group(group_config.group_id, case_id, actor=actor)
    except ComplaintCaseError:
        return False
    return actor_can(group_config, actor, capability, case)


def complaint_visible_capabilities(actor: ComplaintCaseActor):
    return actor.capabilities


def complaint_case_for_voice(group_config, actor: ComplaintCaseActor, case_id: str) -> ParsedMessage:
    """Resolve one group-scoped complaint for an already-authorized voice action."""
    return _case_for_group(group_config.group_id, case_id, actor=actor)


def bootstrap_data(group_config, actor: ComplaintCaseActor) -> dict[str, Any]:
    from complaint_legacy.services import can_manage
    from core.services.complaint_routing import creation_team
    cases = _case_queryset(group_config.group_id, actor=actor)
    from core.services.location_catalog import location_options
    locations = location_options(user=actor.user, access=actor.access)
    resolved = cases.filter(complaint_status='Closed').count()
    needs_details = cases.filter(complaint_status='Review Needed').count()
    total = cases.count()
    from core.models import PortalVoiceTranscriptionAttempt
    from core.services.portal_voice import voice_enabled
    voice_fields = []
    for field_name, capability in (
        (PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION, 'complaint.case.create'),
        (PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE, 'complaint.case.close'),
        (PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_COMMENT, 'complaint.case.comment'),
        (PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_REOPEN_REASON, 'complaint.case.reopen'),
    ):
        if actor_can(group_config, actor, capability):
            voice_fields.append(field_name)
    return {
        'actor': {
            'name': actor.name, 'role': actor.role, 'is_manager': actor.is_manager,
            'roles': list(actor.roles or (actor.role,)),
            'capabilities': sorted(complaint_visible_capabilities(actor)),
        },
        'creation_addressed_to': creation_team(actor),
        'legacy_import_allowed': can_manage(group_config, actor),
        'statuses': ['pending', 'resolved', 'all'],
        'branches': [item['name'] for item in locations['branches']],
        'location_options': locations,
        'categories': list(available_categories(group_config).values_list('label', flat=True)),
        'category_catalogue': list(available_categories(group_config).values('key', 'label', 'description')),
        'evidence_limits': {
            'max_files': int(getattr(settings, 'COMPLAINT_CASE_MAX_FILES_PER_UPDATE', 10)),
            'max_file_size_mb': int(getattr(settings, 'COMPLAINT_CASE_MAX_FILE_SIZE_MB', 10)),
            'max_total_upload_mb': int(getattr(settings, 'COMPLAINT_CASE_MAX_TOTAL_UPLOAD_MB', 30)),
        },
        'voice_input': {
            'enabled': voice_enabled(),
            'max_seconds': int(getattr(settings, 'PORTAL_VOICE_MAX_SECONDS', 30)),
            'fields': voice_fields,
        },
        'counts': {
            'pending': total - resolved,
            'resolved': resolved,
            'needs_details': needs_details,
            'total': total,
        },
    }


def complaint_map_config():
    from urllib.parse import quote
    key = str(getattr(settings, 'CARTO_BASEMAP_API_KEY', '') or '').strip()
    return {'enabled': True, 'tile_url': (
        'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png?key=' + quote(key, safe='')
        if key else 'https://tile.openstreetmap.org/{z}/{x}/{y}.png')}


def filter_county(rows, county):
    """Canonical county first, retaining unclassified historical complaints."""
    value = str(county or '').strip()
    if value == '__missing__':
        return rows.filter(complaint_control__county_ref__isnull=True).filter(
            Q(county='') | Q(county__isnull=True))
    if value:
        return rows.filter(Q(complaint_control__county_ref__name__iexact=value) |
                           Q(complaint_control__county_ref__isnull=True, county__iexact=value))
    return rows


COMMENT_SOURCES = ('mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment')


def list_cases_page(
    group_config, actor: ComplaintCaseActor | None = None, query: str = '', status: str = 'pending',
    branch: str = '', priority: str = '', assignment: str = '', sla: str = '', cursor: str = '', limit: int = 40,
    page: int | str | None = None, page_size: int = 10, category: str = '',
    stage: str = '', search_mode: str = 'default', order: str = '', focus_key: str = '',
    county: str = '', date_from: str = '', date_to: str = '', reporting_team: str = '',
) -> dict[str, Any]:
    cases = _case_queryset(group_config.group_id, actor=actor)
    if reporting_team:
        if reporting_team not in ('JBL', 'HB'):
            raise ComplaintCaseError('Choose JBL or HB.')
        cases = cases.filter(complaint_control__addressed_to='HB' if reporting_team == 'JBL' else 'JBL')
    if stage in ('open', 'acknowledged', 'actioned', 'reopened'):
        cases = _filter_status(cases, stage)
    if stage == 'unassigned':
        cases = cases.filter(complaint_control__workflow__isnull=False, complaint_control__assigned_to__isnull=True)
    if search_mode == 'reference_or_name':
        if query.strip():
            cases = cases.filter(Q(complaint_control__reference_number__icontains=query.strip()) |
                                 Q(customer_name__icontains=query.strip()))
    elif search_mode == 'default':
        cases = _filter_query(cases, query)
    else:
        raise ComplaintCaseError('The requested search mode is invalid.')
    from .complaint_register import _parse_filter_date
    start = _parse_filter_date(date_from, 'Start date')
    end = _parse_filter_date(date_to, 'End date', end=True)
    if start and end and start > end:
        raise ComplaintCaseError('End date must not be before start date.')
    cases = cases.annotate(queue_filter_date=Coalesce('timestamp', 'created_at'))
    if start:
        cases = cases.filter(queue_filter_date__gte=start)
    if end:
        cases = cases.filter(queue_filter_date__lte=end)

    def county_filter(rows):
        return filter_county(rows, county)

    def branch_filter(rows):
        if not branch:
            return rows
        return rows.filter(Q(complaint_control__branch_ref__name__iexact=branch) |
                           Q(complaint_control__branch_ref__isnull=True, branch_region__iexact=branch))

    def category_filter(rows):
        if not category:
            return rows
        return rows.filter(Q(complaint_control__category__label__iexact=category) |
                           Q(complaint_control__category__isnull=True, complaint_category__iexact=category))

    def options(rows, canonical, legacy):
        counts, labels = Counter(), {}
        for current, historical, total in rows.order_by().values(canonical, legacy).annotate(
                option_count=Count('pk', distinct=True)).values_list(canonical, legacy, 'option_count'):
            label = str(current or historical or '').strip()
            if label:
                counts[label.casefold()] += total
                labels.setdefault(label.casefold(), label)
        return [{'label': labels[key], 'count': counts[key]} for key in sorted(counts)]

    # Facets are drawn only from this actor's queue, before pagination. Each
    # facet keeps its alternatives while respecting the other selected facet.
    counts = {}
    if page not in (None, ''):
        counts = county_filter(category_filter(branch_filter(cases))).aggregate(
            total=Count('pk', distinct=True), resolved=Count('pk', filter=Q(complaint_status='Closed'), distinct=True))
        counts['pending'] = counts['total'] - counts['resolved']
    cases = _filter_status(cases, status)
    filter_options = {
        'branches': options(county_filter(category_filter(cases)), 'complaint_control__branch_ref__name', 'branch_region'),
        'categories': options(county_filter(branch_filter(cases)), 'complaint_control__category__label', 'complaint_category'),
        'counties': options(category_filter(branch_filter(cases)), 'complaint_control__county_ref__name', 'county'),
    }
    cases = county_filter(category_filter(branch_filter(cases)))
    cases = cases.annotate(hb_comment_count=Count(
        'case_updates', filter=Q(case_updates__source='mini_app_comment'),
    ), comment_count=Count('case_updates', filter=Q(case_updates__source__in=COMMENT_SOURCES), distinct=True),
        queue_actioned_at=F('complaint_control__workflow__actioned_at'),
        queue_reported_at=Coalesce('timestamp', 'created_at'),
        queue_resolved_at=Coalesce('date_resolved', 'timestamp', 'created_at'))
    if status in {'pending', 'active'}:
        cases = cases.exclude(complaint_status='Closed').order_by('queue_reported_at', 'pk')
    elif status in {'resolved', 'closed', 'Closed'}:
        cases = cases.filter(complaint_status='Closed').order_by('-queue_resolved_at', '-queue_reported_at', '-pk')
    else:
        cases = cases.order_by('-queue_reported_at', '-pk')
    ordering = []
    if order:
        if order not in {'oldest', 'newest', 'priority', 'overdue'} or page in (None, ''):
            raise ComplaintCaseError('The requested queue order is invalid.')
        cases = cases.annotate(queue_reported_at=Coalesce('timestamp', 'created_at'))
        ordering = ['queue_reported_at', 'pk'] if order == 'oldest' else ['-queue_reported_at', '-pk']
        if order == 'priority':
            cases = cases.annotate(queue_priority=Case(
                When(complaint_control__priority='high', then=Value(0)),
                When(complaint_control__priority='normal', then=Value(1)),
                When(complaint_control__priority='low', then=Value(2)),
                default=Value(3), output_field=IntegerField()))
            ordering = ['queue_priority', 'queue_reported_at', 'pk']
        elif order == 'overdue':
            current = timezone.now()
            usable = ~Q(complaint_status='Closed') & Q(complaint_control__sla_due_at__isnull=False,
                complaint_control__sla_started_at__lte=current, complaint_control__sla_target_hours__gt=0)
            cases = cases.annotate(
                queue_sla_band=Case(When(usable & Q(complaint_control__sla_due_at__lt=current), then=Value(0)),
                    When(usable, then=Value(1)), default=Value(2), output_field=IntegerField()),
                queue_deadline=Case(When(usable, then=F('complaint_control__sla_due_at')),
                    default=Value(current.replace(year=9999, month=1, day=1)), output_field=DateTimeField()))
            ordering = ['queue_sla_band', 'queue_deadline', 'queue_reported_at', 'pk']
        cases = cases.order_by(*ordering)
    if page not in (None, ''):
        try:
            requested_page = max(1, int(page))
            bounded_page_size = max(1, min(int(page_size or 10), 10))
        except (TypeError, ValueError):
            raise ComplaintCaseError('The requested case-list page is invalid. Refresh the queue.')
        total = counts[status] if status in ('pending', 'resolved') else cases.count()
        pages = max(1, (total + bounded_page_size - 1) // bounded_page_size)
        current_page = min(requested_page, pages)
        offset = (current_page - 1) * bounded_page_size
        rows = list(cases[offset:offset + bounded_page_size])
        navigation = None
        if order and focus_key:
            fields = [key.lstrip('-') for key in ordering]
            focus = cases.filter(pk=focus_key).values(*fields).first()
            if focus:
                def neighbours(before):
                    condition, equal = Q(pk__in=[]), Q()
                    for key in ordering:
                        field = key.lstrip('-')
                        operator = 'lt' if before != key.startswith('-') else 'gt'
                        condition |= equal & Q(**{field + '__' + operator: focus[field]})
                        equal &= Q(**{field: focus[field]})
                    return cases.filter(condition)
                before, after = neighbours(True), neighbours(False)
                position = before.count() + 1
                reverse = [key[1:] if key.startswith('-') else '-' + key for key in ordering]
                previous = before.order_by(*reverse).values_list('pk', flat=True).first()
                following = after.values_list('pk', flat=True).first()
                navigation = {'position': position, 'total': total,
                    'previous': {'key': str(previous), 'page': (position - 2) // bounded_page_size + 1} if previous else None,
                    'next': {'key': str(following), 'page': position // bounded_page_size + 1} if following else None}
        return {
            'items': [serialize_case(case) for case in rows],
            **({'navigation': navigation} if order else {}),
            'filter_options': filter_options, 'counts': counts,
            'next_cursor': '',
            'start_index': offset + 1 if rows else 0,
            'pagination': {
                'page': current_page,
                'pages': pages,
                'total': total,
                'page_size': bounded_page_size,
            },
        }
    # Cursor comparisons follow the same complete, non-null ordering as the rows.
    pending_order = status in {'pending', 'active'}
    closed_order = status in {'resolved', 'closed', 'Closed'}
    cases = cases.order_by('queue_reported_at', 'pk') if pending_order else cases.order_by(
        *(['-queue_resolved_at'] if closed_order else []), '-queue_reported_at', '-pk')
    if cursor:
        try:
            from uuid import UUID
            decoded_cursor = json.loads(base64.urlsafe_b64decode(cursor + ('=' * (-len(cursor) % 4))).decode())
            cursor_id = UUID(str(decoded_cursor['id']))
            cursor_at = datetime.fromisoformat(decoded_cursor['at'])
            if timezone.is_naive(cursor_at):
                cursor_at = timezone.make_aware(cursor_at, timezone.get_current_timezone())
            comparison = 'gt' if pending_order else 'lt'
            condition = Q(**{'queue_reported_at__' + comparison: cursor_at}) | Q(
                queue_reported_at=cursor_at, **{'pk__' + comparison: cursor_id})
            if closed_order:
                closed_at = decoded_cursor.get('resolved_at')
                # Older clients omitted the primary closed-order key.
                closed_at = datetime.fromisoformat(closed_at) if closed_at else cases.filter(
                    pk=cursor_id).values_list('queue_resolved_at', flat=True).get()
                if timezone.is_naive(closed_at):
                    closed_at = timezone.make_aware(closed_at, timezone.get_current_timezone())
                condition = Q(queue_resolved_at__lt=closed_at) | (Q(queue_resolved_at=closed_at) & condition)
            cases = cases.filter(condition)
        except (KeyError, TypeError, ValueError, AttributeError, ParsedMessage.DoesNotExist, UnicodeDecodeError, json.JSONDecodeError, binascii.Error):
            raise ComplaintCaseError('The case-list cursor is invalid. Refresh the queue.')
    page_size = max(1, min(int(limit or 40), 100))
    rows = list(cases[:page_size + 1])
    next_cursor = ''
    if len(rows) > page_size:
        last = rows[page_size - 1]
        raw_cursor = json.dumps({
            'at': last.queue_reported_at.isoformat(), 'id': str(last.pk),
            **({'resolved_at': last.queue_resolved_at.isoformat()} if closed_order else {}),
        }, separators=(',', ':')).encode()
        next_cursor = base64.urlsafe_b64encode(raw_cursor).decode().rstrip('=')
    return {
        'items': [serialize_case(case) for case in rows[:page_size]],
        'filter_options': filter_options,
        'next_cursor': next_cursor,
        'start_index': 1,
        'pagination': None,
    }


def list_cases(group_config, actor: ComplaintCaseActor | None = None, **filters) -> list[dict[str, Any]]:
    """Compatibility list facade; HTTP callers use ``list_cases_page`` for cursors."""
    return list_cases_page(group_config, actor, **filters)['items']


def case_detail(group_config, case_id: str, actor: ComplaintCaseActor | None = None, *, paged_history=False) -> dict[str, Any]:
    case = _case_for_group(group_config.group_id, case_id, actor=actor, prefetch_updates=False)
    payload = serialize_case(case)
    payload['actions'] = {name: bool(actor and actor_can(group_config, actor, capability, case)) for name, capability in (
        ('close', 'complaint.case.close'), ('comment', 'complaint.case.comment'),
        ('verification_comment', 'complaint.case.verification.comment'), ('reopen', 'complaint.case.reopen'),
        ('complete_details', 'complaint.case.details.complete'))}
    if actor:
        from complaint_workflow.services import actions, detail
        payload['actions'].update(actions(group_config, actor, case))
        payload.update(detail(group_config, actor, case))
    payload['sheet_projection_enabled'] = complaint_sheet_projection_enabled(group_config, case)
    if case.complaint_control.addressed_to == 'JBL':
        payload['sync_status'] = 'not_required'
    if not payload['sheet_projection_enabled'] and payload['sync_status'] in {'pending', 'failed'}:
        payload['sync_status'] = 'suspended'
    from core.services.complaint_corrections import permitted, values as correction_values
    if permitted(group_config, actor, case):
        payload['correction_values'] = correction_values(case)
    payload['raw_message'] = case.raw_message
    payload['resolution_details'] = case.resolution_details
    if paged_history:
        page = case_history_page(group_config, case_id, actor)
        payload['resolution_comments'] = []
        payload['updates'] = page['items']
        payload['history_next_cursor'] = page['next_cursor']
        resolution = case.case_updates.filter(new_status='Closed').exclude(source__in=['mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment', 'mini_app_correction']).order_by('-created_at', '-pk').first()
        reopen = case.case_updates.filter(new_status='Reopened').exclude(source__in=('mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment', 'mini_app_correction')).order_by('-created_at', '-pk').first()
    else:
        updates = list(case.case_updates.prefetch_related('evidence').order_by('-created_at', '-pk'))
        payload['resolution_comments'] = [serialize_update(update) for update in updates if update.source == 'mini_app_comment']
        payload['updates'] = complaint_history(case, updates)
        resolution = next((item for item in updates if item.new_status == 'Closed' and item.source not in {'mini_app_comment','mini_app_verification_comment','browser_staff_comment','mini_app_correction'}), None)
        reopen = next((item for item in updates if item.new_status == 'Reopened' and item.source not in ('mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment', 'mini_app_correction')), None)
    payload['latest_resolution'] = serialize_update(resolution) if resolution else None
    payload['latest_reopen'] = serialize_update(reopen) if reopen else None
    payload['evidence'] = case_evidence(group_config, actor, case)
    payload['location'] = location_for_case(case)
    return payload


def publication_status(group_config, actor, case_id):
    case = _case_for_group(group_config.group_id, case_id, actor=actor, prefetch_updates=False)
    status = case.complaint_control.sync_status
    if case.complaint_control.addressed_to == 'JBL':
        status = 'not_required'
    elif status in {'failed', 'pending'} and not complaint_sheet_projection_enabled(group_config, case):
        status = 'suspended'
    return {'sync_status': status, 'evidence': case_evidence(group_config, actor, case)}


def case_evidence(group_config, actor, case):
    files = [file for file in case.complaint_evidence.all() if str(file.group_id) == str(case.group_id)]
    items = [serialize_evidence(evidence) for evidence in files]
    if files and actor and actor_can(group_config, actor, 'complaint.case.evidence.view', case):
        from complaint_publications.models import UploadFile
        staged = dict(UploadFile.objects.filter(evidence__parsed_message=case, received_at__isnull=False,
            attempt__group__group_id=case.group_id, content__isnull=False).values_list('evidence_id', 'operation__status'))
        for evidence, data in zip(files, items):
            if evidence.upload_status == 'success':
                if evidence.drive_url.startswith(('https://drive.google.com/', 'https://docs.google.com/')):
                    data['drive_link'] = evidence.drive_url
            elif evidence.pk in staged:
                data['previewable'] = True
                data['preview_url'] = f'/api/complaints/evidence/{evidence.pk}/open/'
                data['uploading'] = staged[evidence.pk] == 'running'
                data['sharing_pending'] = bool(evidence.drive_file_id)
    return items


def case_history_page(group_config, case_id: str, actor: ComplaintCaseActor, *, cursor=''):
    """Authorized keyset history, with a bounded page and case-bound cursor.

    New comments cannot shift older pages. Every page rechecks the current
    owning workflow/group; a cursor itself never grants access.
    """
    # Do not prefetch the entire history/evidence as ordinary detail does.
    case = _case_queryset(group_config.group_id, actor=actor).filter(message_id=str(case_id)).first()
    if case is None:
        raise ComplaintCaseError('Complaint case was not found in this group.')
    return complaint_history_page(case, cursor=cursor)


def complaint_history_page(case: ParsedMessage, *, cursor=''):
    """Page immutable activity after the caller authorizes its owning read scope."""
    from uuid import UUID
    from django.core import signing
    from django.utils.dateparse import parse_datetime

    if not isinstance(cursor, str) or len(cursor) > 1500:
        raise ComplaintCaseError('Refresh the complaint activity and try again.', field_errors={'history_cursor': 'invalid'})
    updates = case.case_updates.prefetch_related('evidence').order_by('-created_at', '-pk')
    if cursor:
        try:
            value = signing.loads(cursor, salt='complaint-history-page-v1', max_age=3600)
            if value['case'] != str(case.pk):
                raise ValueError
            stamp = parse_datetime(value['at'])
            key = UUID(value['key'])
            if stamp is None or timezone.is_naive(stamp):
                raise ValueError
        except (signing.BadSignature, ValueError, TypeError, KeyError, AttributeError):
            raise ComplaintCaseError('Refresh the complaint activity and try again.', field_errors={'history_cursor': 'invalid'}) from None
        updates = updates.filter(Q(created_at__lt=stamp) | Q(created_at=stamp, pk__lt=key))
    page = list(updates[:26])
    more = len(page) > 25
    page = page[:25]
    legacy = not more and (case.source == 'complaint_legacy' or (bool(case.resolution_details) and not case.case_updates.filter(
        new_status='Closed').exclude(source__in=('mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment', 'mini_app_correction')).exists()))
    rows = complaint_history(case, page, include_legacy_resolution=legacy)
    next_cursor = signing.dumps({'case': str(case.pk), 'at': page[-1].created_at.isoformat(),
                                 'key': str(page[-1].pk)}, salt='complaint-history-page-v1') if more else ''
    return {'items': rows, 'next_cursor': next_cursor}


def update_case(
    group_config,
    actor: ComplaintCaseActor,
    case_id: str,
    fields: dict[str, Any],
    uploaded_files: list,
    *,
    required_capability: str = 'complaint.case.update',
) -> dict[str, Any]:
    request_id = str(fields.get('client_request_id') or '').strip()
    if not request_id:
        raise ComplaintCaseError('The update request is missing its retry identifier. Refresh and try again.')
    case = _case_for_group(group_config.group_id, case_id, actor=actor)
    if case.source == 'complaint_mini_app' and required_capability == 'complaint.case.update':
        raise ComplaintCaseError('Use the complaint action or verification controls.')
    # Complaint work is a shared queue inside the configured group. The case
    # lookup above enforces that hard boundary; branch-scoped grants must not
    # make a visible group case impossible to resolve or reopen.
    if not actor_can(group_config, actor, required_capability, case):
        raise ComplaintCaseError('Your role does not permit this complaint transition in the configured group.')
    if uploaded_files and not actor_can(group_config, actor, 'complaint.case.evidence.manage', case):
        raise ComplaintCaseError('Your role cannot upload complaint evidence.')
    control = ensure_case_control(case, group_config)
    existing_event = control.events.filter(request_id=request_id).first()
    if existing_event:
        existing = CaseUpdate.objects.filter(parsed_message=case, client_request_id=request_id).first()
        requested_status = str(fields.get('status') or '').strip()
        requested_note = str(
            fields.get('resolution_text') if fields.get('resolution_text') is not None else fields.get('reason') or ''
        ).strip()
        if existing_event.actor_id != actor.user.pk or not existing or existing.new_status != requested_status or existing.resolution_text != requested_note:
            raise ComplaintCaseError('That retry identifier was already used for a different transition.')
        if uploaded_files:
            validate_uploaded_files(uploaded_files)
            store_evidence(group_config, case, existing, actor, uploaded_files)
        return case_detail(group_config, case_id, actor)
    try:
        expected_revision = int(fields.get('expected_revision'))
    except (TypeError, ValueError):
        raise ComplaintCaseError('Refresh this case before saving; its revision is missing.')
    if control.revision != expected_revision:
        raise ComplaintCaseConflict(
            'This complaint changed while you were editing it. Review the latest resolution and your retained draft.',
            current_revision=control.revision,
        )
    validate_uploaded_files(uploaded_files)
    values = validate_update_fields(group_config, case, actor, {**fields, 'has_evidence': bool(uploaded_files)})
    voice_attempt = None
    voice_field = ''
    if fields.get('voice_transcription_id'):
        from core.models import PortalVoiceTranscriptionAttempt
        voice_field = {
            'complaint.case.close': PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_NOTE,
            'complaint.case.reopen': PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_REOPEN_REASON,
        }.get(required_capability, '')
        if not voice_field:
            raise ComplaintCaseError('Voice input is not enabled for this complaint action.')
        voice_attempt = _validate_complaint_voice(
            fields=fields, actor=actor, group_config=group_config,
            field_name=voice_field, case=case,
        )
    payload_hash = mutation_payload_hash(values)
    try:
        update_record = apply_case_update(
            group_config, case, actor, values, request_id, expected_revision, payload_hash,
        )
    except IntegrityError:
        # A double tap can race the optimistic lookup above. The database
        # constraint is authoritative; return the first completed update.
        return case_detail(group_config, case_id, actor)
    store_evidence(group_config, case, update_record, actor, uploaded_files)
    if voice_attempt:
        try:
            _accept_complaint_voice(
                attempt_id=str(voice_attempt.pk), actor=actor, group_config=group_config,
                field_name=voice_field, case=case,
                accepted_text=values['note'],
            )
        except Exception as exc:
            logger.warning(
                'Complaint voice cleanup pending: case=%s attempt=%s error=%s',
                case.pk, voice_attempt.pk, type(exc).__name__,
            )
    return case_detail(group_config, case_id, actor)


def resolve_case(group_config, actor, case_id: str, fields: dict[str, Any], uploaded_files: list) -> dict[str, Any]:
    case = _case_for_group(group_config.group_id, case_id, actor=actor, prefetch_updates=False)
    status = 'Actioned' if case.source == 'complaint_mini_app' else 'Closed'
    return update_case(
        group_config, actor, case_id,
        {**fields, 'status': status}, uploaded_files,
        required_capability='complaint.case.close',
    )


def _feedback_text(case, source, *, runs=None):
    from complaint_legacy.services import historical_notes
    field = 'resolution_comments' if source == 'mini_app_comment' else 'jbl_verification_comments'
    text = historical_notes(case, field) or ''
    separator = '\n\n'
    for update in case.case_updates.filter(source=source).prefetch_related('evidence').order_by('created_at', 'pk'):
        if text:
            text += separator
        separator = '\n────────────────────\n'
        text += f'{update.resolution_text}\n{timezone.localtime(update.created_at):%d/%m/%Y %H:%M} — {update.updated_by}'
        if runs is not None:
            text = _sheet_files(case, text, update.evidence.all(), runs)
        else:
            for item in update.evidence.all():
                text += f'\n{item.original_filename}: {item.drive_url or "Publication pending"}'
    if runs and runs[-1]['startIndex'] == len(text.encode('utf-16-le')) // 2:
        runs.pop()
    return text


def resolution_comments_text(case, *, runs=None):
    return _feedback_text(case, 'mini_app_comment', runs=runs)


def verification_comments_text(case, *, runs=None):
    return _feedback_text(case, 'mini_app_verification_comment', runs=runs)


def verification_comment_case(group_config, actor, case_id, fields, uploaded_files=()):
    return comment_case(group_config, actor, case_id, fields, uploaded_files, kind='jbl')


def comment_case(group_config, actor: ComplaintCaseActor, case_id: str, fields: dict[str, Any], uploaded_files=(), *, kind='hb') -> dict[str, Any]:
    case = _case_for_group(group_config.group_id, case_id, actor=actor)
    capability = 'complaint.case.verification.comment' if kind == 'jbl' else 'complaint.case.comment'
    if not actor_can(group_config, actor, capability, case):
        raise ComplaintCaseError('Your role cannot add this type of complaint comment.')
    validate_uploaded_files(uploaded_files)
    if uploaded_files and not actor_can(group_config, actor, 'complaint.case.evidence.manage', case):
        raise ComplaintCaseError('Your role cannot upload complaint evidence.')
    request_id = str(fields.get('client_request_id') or '').strip()
    note = str(fields.get('comment_text') or '').strip()
    if not request_id or len(request_id) > 128:
        raise ComplaintCaseError('Refresh this case before saving; its retry identifier is missing or invalid.')
    if not note or len(note) > 5000:
        raise ComplaintCaseError('Add a comment of 5,000 characters or fewer.')
    files = []
    for upload in uploaded_files:
        content = upload.read(); upload.seek(0)
        files.append({'name': upload.name, 'sha256': hashlib.sha256(content).hexdigest()})
    action = 'verification_commented' if kind == 'jbl' else 'commented'
    digest = mutation_payload_hash({'action': action, 'note': note, 'actor': str(actor.user.pk), 'files': files})
    control = ensure_case_control(case, group_config)
    with transaction.atomic():
        case = ParsedMessage.objects.select_for_update().get(pk=case.pk)
        control = ComplaintCaseControl.objects.select_for_update().get(pk=control.pk)
        existing = control.events.filter(request_id=request_id).first()
        if existing:
            legacy_digest = mutation_payload_hash({'action':'commented','note':note,'actor':str(actor.user.pk)}) if kind == 'hb' and not files else ''
            # Older clients hashed the explicit acknowledgement checkbox as an action.
            if kind == 'hb' and existing.action == 'acknowledged':
                legacy_digest = mutation_payload_hash({'action': 'acknowledged', 'note': note,
                    'actor': str(actor.user.pk), 'files': files})
            if existing.action not in {action, 'acknowledged'} or existing.payload_hash not in {digest, legacy_digest}:
                raise ComplaintCaseError('That retry identifier was already used for another action or comment.')
            return case_detail(group_config, case_id, actor)
        try:
            expected_revision = int(fields.get('expected_revision'))
        except (TypeError, ValueError):
            raise ComplaintCaseError('Refresh this case before saving; its revision is missing.')
        if control.revision != expected_revision:
            raise ComplaintCaseConflict('This complaint changed. Review the latest details; your comment is retained.',
                                        current_revision=control.revision)
        if kind == 'hb' and case.complaint_status == 'Closed':
            raise ComplaintCaseError('Resolution comments can only be saved while the complaint is open.')
        from core.models import PortalVoiceTranscriptionAttempt
        voice_field = PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_RESOLUTION_COMMENT
        voice = _validate_complaint_voice(fields=fields, actor=actor, group_config=group_config,
                                          field_name=voice_field, case=case)
        projection_enabled = complaint_sheet_projection_enabled(group_config, case)
        before = control_snapshot(control, case)
        if kind == 'hb' and case.source == 'complaint_mini_app' and case.complaint_status == 'Open':
            case.complaint_status = 'Acknowledged'
            case.save(update_fields=['complaint_status'])
            action = 'acknowledged'
        update = CaseUpdate.objects.create(
            parsed_message=case, group_id=case.group_id, updated_by=actor.name,
            old_status=before['status'], new_status=case.complaint_status,
            resolution_text=note, raw_update_text='Complaint Cases Mini App comment',
            source='mini_app_verification_comment' if kind == 'jbl' else 'mini_app_comment', client_request_id=request_id,
            sync_status='pending' if projection_enabled else 'not_required',
        )
        control.revision += 1
        control.sync_status = update.sync_status
        control.sync_error = ''
        control.save(update_fields=['revision', 'sync_status', 'sync_error', 'updated_at'])
        ComplaintCaseEvent.objects.create(
            case=control, revision=control.revision, action=action, actor=actor.user,
            actor_label=actor.name, request_id=request_id, payload_hash=digest,
            before_values=before, after_values=control_snapshot(control, case), reason=note,
        )
        record_complaint_update(update, case, actor, action=f'complaint.case.{action}')
        store_evidence(group_config, case, update, actor, uploaded_files)
    if voice:
        try:
            _accept_complaint_voice(attempt_id=str(voice.pk), actor=actor, group_config=group_config,
                                    field_name=voice_field, case=case, accepted_text=note)
        except Exception:
            logger.warning('Complaint comment voice cleanup pending: update=%s', update.pk)
    from complaint_publications.services import defer_sheet
    if projection_enabled and defer_sheet(group_config, case):
        return case_detail(group_config, case_id, actor)
    if projection_enabled:
        try:
            synced = update_sheet_case(group_config, case, {'resolution_comments': resolution_comments_text(case),
                'jbl_verification_comments': verification_comments_text(case), 'resolution_history': resolution_history_text(case)})
        except Exception:
            logger.exception('Complaint comment publication failed: update=%s', update.pk)
            synced = False
        update.sync_status = 'success' if synced else 'failed'
        update.sync_error = '' if synced else 'Comment saved; Sheet publication is pending.'
        update.save(update_fields=['sync_status', 'sync_error'])
        ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
            sync_status=update.sync_status, sync_error=update.sync_error,
        )
    return case_detail(group_config, case_id, actor)


def reopen_case(group_config, actor, case_id: str, fields: dict[str, Any], uploaded_files=()) -> dict[str, Any]:
    """Return a resolved complaint to the shared queue with an audited reason."""
    reason = fields.get('reason') if fields.get('reason') is not None else fields.get('resolution_text')
    return update_case(
        group_config, actor, case_id,
        {**fields, 'status': 'Reopened', 'resolution_text': reason}, uploaded_files,
        required_capability='complaint.case.reopen',
    )


def create_complaint_case(
    group_config,
    actor: ComplaintCaseActor,
    fields: dict[str, Any],
    uploaded_files: list,
) -> dict[str, Any]:
    if not actor_can(group_config, actor, 'complaint.case.create'):
        raise ComplaintCaseError('Your role does not permit creating complaints in this group.')
    if uploaded_files and not actor_can(group_config, actor, 'complaint.case.evidence.manage'):
        raise ComplaintCaseError('Your role cannot upload complaint evidence.')
    request_id = create_request_id(fields.get('client_request_id'))
    validate_uploaded_files(uploaded_files)
    if 'addressed_to' in fields:
        raise ComplaintCaseError('The receiving team is assigned automatically.')
    values = validate_new_case_fields(group_config, actor, request_id, fields)
    from core.services.complaint_routing import creation_team
    values['addressed_to'] = creation_team(actor)
    from core.services.complaint_category_inference import verify_inference_token
    inference_evidence = verify_inference_token(
        fields.get('category_inference_token'), values['complaint_description'],
    )
    for key in ('assigned_to_id', 'routing_branch', 'repeat_of'):
        if fields.get(key):
            values[key] = str(fields[key])
    payload_hash = mutation_payload_hash(values)
    request_hash = complaint_case_hash(group_config.group_id, request_id)
    case = ParsedMessage.objects.filter(
        group_id=str(group_config.group_id),
        processed_message__message_hash=request_hash,
    ).first()
    created = False
    create_update = None
    voice_attempt = None

    if not case:
        if fields.get('voice_transcription_id'):
            from core.models import PortalVoiceTranscriptionAttempt
            voice_attempt = _validate_complaint_voice(
                fields=fields, actor=actor, group_config=group_config,
                field_name=PortalVoiceTranscriptionAttempt.FIELD_COMPLAINT_DESCRIPTION,
            )
        try:
            with transaction.atomic():
                case = ParsedMessage.objects.select_for_update().filter(
                    group_id=str(group_config.group_id),
                    processed_message__message_hash=request_hash,
                ).first()
                if not case:
                    message_id = next_complaint_case_id(group_config)
                    raw_content = new_case_raw_content(values, actor)
                    raw_message = RawMessage.objects.create(
                        telegram_message_id=message_id,
                        sender=actor.name,
                        content=raw_content,
                        received_at=timezone.now(),
                        has_image=bool(uploaded_files),
                    )
                    processed_message = ProcessedMessage.objects.create(
                        message_hash=request_hash,
                        raw_message=raw_message,
                        status='success',
                    )
                    case = ParsedMessage.objects.create(
                        processed_message=processed_message,
                        message_id=message_id,
                        timestamp=timezone.now(),
                        sender=actor.name,
                        raw_message=raw_content,
                        gps_link=values['gps_link'],
                        image_flag=bool(uploaded_files),
                        source='complaint_mini_app',
                        customer_name=values['client_name'],
                        customer_phone=values['customer_phone'],
                        secondary_phone=values['secondary_phone'],
                        customer_id=values['customer_id'],
                        county=values['county'],
                        sub_county=values['sub_county'],
                        village=values['village'],
                        branch_region=values['branch_region'],
                        complaint_category=values['complaint_category'],
                        complaint_description=values['complaint_description'],
                        complaint_status='Open',
                        group_id=str(group_config.group_id),
                        sheet_id=str(getattr(group_config, 'sheet_id', '') or ''),
                        sheet_name=str(getattr(group_config, 'sheet_name', '') or ''),
                    )
                    projection_enabled = complaint_sheet_projection_enabled(group_config, case) and values['addressed_to'] == 'HB'
                    control = create_case_control(case, values, group_config)
                    from complaint_workflow.services import initialize
                    initialize(group_config, actor, case, control, fields)
                    create_update = CaseUpdate.objects.create(
                        parsed_message=case,
                        group_id=case.group_id,
                        updated_by=actor.name,
                        old_status='',
                        new_status='Open',
                        resolution_text='Complaint recorded.',
                        raw_update_text='Complaint created in Complaint Cases Mini App',
                        source='mini_app_create',
                        client_request_id=request_id,
                        gps_link=values['gps_link'],
                        latitude=values['latitude'],
                        longitude=values['longitude'],
                        sync_status='pending' if projection_enabled else 'not_required',
                    )
                    ComplaintCaseEvent.objects.create(
                        case=control, revision=control.revision, action='created', actor=actor.user,
                        actor_label=actor.name, request_id=request_id, payload_hash=payload_hash,
                        after_values={**control_snapshot(control, case), **({'portal_biodata_source': values['portal_source_key']} if values.get('portal_source_key') else {})},
                    )
                    record_complaint_update(create_update, case, actor, action='complaint.case.created')
                    created = True
        except IntegrityError:
            case = ParsedMessage.objects.filter(
                group_id=str(group_config.group_id),
                processed_message__message_hash=request_hash,
            ).first()
            if not case:
                raise

    if created and inference_evidence:
        try:
            record_category_inference_review(
                case, actor, request_id=request_id,
                final_category_key=values['category'].key,
                evidence=inference_evidence,
            )
        except Exception as exc:
            logger.warning(
                'Complaint category inference audit unavailable: case=%s error=%s',
                case.pk, type(exc).__name__,
            )

    if created and voice_attempt:
        try:
            _accept_complaint_voice(
                attempt_id=str(voice_attempt.pk), actor=actor, group_config=group_config,
                field_name=voice_attempt.FIELD_COMPLAINT_DESCRIPTION, case=case,
                accepted_text=values['complaint_description'],
            )
        except Exception as exc:
            logger.warning(
                'Complaint voice cleanup pending: case=%s attempt=%s error=%s',
                case.pk, voice_attempt.pk, type(exc).__name__,
            )

    control = ensure_case_control(case, group_config)
    existing_event = control.events.filter(request_id=request_id).first()
    if existing_event and existing_event.actor_id != actor.user.pk:
        raise ComplaintCaseError('This creation request belongs to another officer.')
    if existing_event and existing_event.payload_hash and existing_event.payload_hash != payload_hash:
        # Pre-routing creates did not include a receiving team in their hash.
        legacy_replay = (
            'addressed_to' not in existing_event.after_values
            and control.addressed_to == values['addressed_to']
            and existing_event.payload_hash == mutation_payload_hash({
                key: value for key, value in values.items() if key != 'addressed_to'
            })
        )
        if not legacy_replay:
            raise ComplaintCaseError('That retry identifier was already used for different complaint details.')
    if not create_update:
        create_update = CaseUpdate.objects.filter(parsed_message=case, client_request_id=request_id).first()
    if create_update and uploaded_files:
        store_evidence(group_config, case, create_update, actor, uploaded_files)
    projection_enabled = complaint_sheet_projection_enabled(group_config, case)
    if not projection_enabled and not created:
        # A cached create retry after cutover must not erase a real pre-cutover
        # pending/failed publication. It remains suspended until re-enabled.
        return {
            'case': case_detail(group_config, case.message_id, actor),
            'created': False,
            'synced_to_sheet': control.sync_status == 'success',
            'sheet_projection_enabled': False,
        }
    # The canonical Django record is the successful create result. Google
    # Sheets is a projection and must not hold the officer's request open.
    # The current Mini App immediately follows with ``finish-created``; an
    # interrupted client leaves a visible pending state for the existing
    # Manager/IT retry action.
    synced = bool(case.synced_to_sheets) if projection_enabled else False
    sync_status = ('success' if synced else 'pending') if projection_enabled else 'not_required'
    sync_error = ''
    control.sync_status = sync_status
    control.sync_error = sync_error
    control.last_sync_at = timezone.now() if synced else control.last_sync_at
    ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
        sync_status=control.sync_status, sync_error=control.sync_error, last_sync_at=control.last_sync_at,
    )
    if create_update:
        create_update.sync_status = sync_status
        create_update.sync_error = sync_error
        create_update.save(update_fields=['sync_status', 'sync_error'])
    return {
        'case': case_detail(group_config, case.message_id, actor),
        'created': created,
        'synced_to_sheet': synced,
        'sheet_projection_enabled': projection_enabled,
        'publication_deferred': bool(projection_enabled and not synced),
    }


def create_request_id(value: Any) -> str:
    request_id = str(value or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{7,127}', request_id):
        raise ComplaintCaseError('The create request is missing a valid retry identifier. Refresh and try again.')
    return request_id


def validate_new_case_fields(
    group_config, actor: ComplaintCaseActor, request_id: str, fields: dict[str, Any],
) -> dict[str, Any]:
    hb_intake = getattr(actor, 'role', '') == 'HB_STAFF'
    location_text = limited_case_text if hb_intake else required_case_text
    errors = {}
    checks = {
        'client_name': normalize_customer_name,
        'branch_region': lambda value: location_text(value, 'Branch'),
        'complaint_category': lambda value: required_case_text(value, 'Complaint category'),
        'complaint_description': required_description,
        'customer_id': numeric_customer_id,
        'county': lambda value: required_case_text(value, 'County'),
        'sub_county': lambda value: location_text(value, 'Constituency'),
        'village': lambda value: location_text(value, 'Village/Nearest Landmark'),
    }
    for key, check in checks.items():
        try:
            result = check(fields.get(key))
            if key == 'customer_id' and not result:
                errors[key] = 'Enter the Customer National ID.'
        except ComplaintCaseError as exc:
            errors[key] = str(exc)
    phone = normalize_kenyan_phone(fields.get('customer_phone'))
    secondary = normalize_kenyan_phone(fields.get('secondary_phone'))
    if not phone:
        errors['customer_phone'] = 'Enter a valid Kenyan phone number.' if fields.get('customer_phone') else 'Enter the primary phone number.'
    if str(fields.get('secondary_phone') or '').strip() and not secondary:
        errors['secondary_phone'] = 'Enter a valid secondary Kenyan phone number.'
    elif secondary and phone == secondary:
        errors['secondary_phone'] = 'Primary and secondary phone numbers must be different.'
    if errors:
        first = next(errors[key] for key in (
            'client_name', 'branch_region', 'complaint_category', 'complaint_description',
            'customer_id', 'customer_phone', 'secondary_phone', 'county', 'sub_county', 'village',
        ) if key in errors)
        raise ComplaintCaseError(first, field_errors=errors)
    client_name = normalize_customer_name(fields.get('client_name'))
    branch_region = location_text(fields.get('branch_region'), 'Branch')
    category_text = required_case_text(fields.get('complaint_category'), 'Complaint category')
    complaint_description = required_description(fields.get('complaint_description'))
    customer_id = numeric_customer_id(fields.get('customer_id'))
    if not customer_id:
        raise ComplaintCaseError('Enter the Customer National ID.')
    phone_input = str(fields.get('customer_phone') or '').strip()
    if not phone_input:
        raise ComplaintCaseError('Enter the primary phone number.')
    customer_phone = normalize_kenyan_phone(phone_input) if phone_input else ''
    if phone_input and not customer_phone:
        raise ComplaintCaseError('Enter a valid Kenyan phone number.')
    secondary_input = str(fields.get('secondary_phone') or '').strip()
    secondary_phone = normalize_kenyan_phone(secondary_input) if secondary_input else ''
    if secondary_input and not secondary_phone:
        raise ComplaintCaseError('Enter a valid secondary Kenyan phone number or leave it blank.')
    if secondary_phone and secondary_phone == customer_phone:
        raise ComplaintCaseError('Primary and secondary phone numbers must be different.')
    category = resolve_category(group_config, category_text)
    latitude, longitude, gps_link = normalize_location(fields)
    county_value = required_case_text(fields.get('county'), 'County')
    sub_county_value = location_text(fields.get('sub_county'), 'Constituency')
    village = location_text(fields.get('village'), 'Village/Nearest Landmark')
    from core.services.location_catalog import LocationCatalogError, validate_location_selection
    try:
        branch_ref, county_ref, sub_county_ref = validate_location_selection(
            branch_value=branch_region, county_value=county_value,
            sub_county_value=sub_county_value, source_workflow='complaint_cases',
            source_model='ParsedMessage', source_record_id=request_id,
            actor=actor.user, request_id=request_id,
        )
    except LocationCatalogError as exc:
        raise ComplaintCaseError(str(exc)) from exc
    if not county_ref or (not hb_intake and (not branch_ref or not sub_county_ref)):
        raise ComplaintCaseError('Choose an active county.' if hb_intake else 'Choose an active branch, county, and constituency.')
    if (branch_region and not branch_ref) or (sub_county_value and not sub_county_ref):
        raise ComplaintCaseError('Choose an active location or leave the optional field blank.')
    from core.services.workflow_access import workflow_access_decision
    if not workflow_access_decision(
        actor.user, 'complaint_cases', 'complaint.case.create', access=actor.access,
        group_configuration=group_config, branch=branch_ref.name if branch_ref else '',
    ).allowed:
        raise ComplaintCaseError('Choose a branch within your authorized complaint scope.')
    customer, match_status = match_customer(customer_id, customer_phone)
    from core.services.complaint_customer_lookup import source as portal_source
    source_key = str(portal_source(fields['portal_source_key']).pk) if fields.get('portal_source_key') else ''
    return {
        **({'portal_source_key': source_key} if source_key else {}),
        'client_name': client_name,
        'customer_phone': customer_phone,
        'secondary_phone': secondary_phone,
        'customer_id': customer_id,
        'county': county_ref.name,
        'sub_county': sub_county_ref.name if sub_county_ref else '',
        'village': village,
        'branch_region': branch_ref.name if branch_ref else '',
        'complaint_category': category.label,
        'category': category,
        'branch_ref': branch_ref,
        'county_ref': county_ref,
        'sub_county_ref': sub_county_ref,
        'customer': customer,
        'customer_match_status': match_status,
        'complaint_description': complaint_description,
        'latitude': latitude,
        'longitude': longitude,
        'gps_link': gps_link,
    }


def create_case_control(case: ParsedMessage, values: dict[str, Any], group_config=None) -> ComplaintCaseControl:
    priority = values['category'].default_priority
    from complaint_workflow.services import resolution_days
    target = 24 * resolution_days(case.group_id) if case.source == 'complaint_mini_app' else {'high': 24, 'normal': 72, 'low': 120}[priority]
    started = case.timestamp or timezone.now()
    control = ComplaintCaseControl.objects.create(
        parsed_message=case, addressed_to=values.get('addressed_to', 'HB'),
        category=values['category'], branch_ref=values['branch_ref'],
        county_ref=values['county_ref'], sub_county_ref=values['sub_county_ref'],
        customer=values['customer'], customer_match_status=values['customer_match_status'],
        priority=priority, sla_target_hours=target, sla_started_at=started,
        sla_due_at=started + timedelta(hours=target),
        sync_status='pending' if complaint_sheet_projection_enabled(group_config, case) and values.get('addressed_to', 'HB') == 'HB' else 'not_required',
    )
    return ensure_control_reference(control)


def mutation_payload_hash(values: dict[str, Any]) -> str:
    safe_values = {
        key: (str(value.pk) if hasattr(value, 'pk') else str(value) if isinstance(value, Decimal) else value)
        for key, value in values.items()
        if key not in {'has_evidence'}
    }
    return hashlib.sha256(json.dumps(safe_values, sort_keys=True, default=str).encode()).hexdigest()


def required_case_text(value: Any, label: str) -> str:
    text = limited_case_text(value, label)
    if not text:
        raise ComplaintCaseError(f'{label} is required.')
    return text


def required_description(value: Any) -> str:
    """Keep descriptions useful while still bounding untrusted Mini App input."""
    text = str(value or '').strip()
    if not text:
        raise ComplaintCaseError('Complaint description is required.')
    if len(text) > 5000:
        raise ComplaintCaseError('Complaint description must be 5,000 characters or fewer.')
    return text


def limited_case_text(value: Any, label: str) -> str:
    text = str(value or '').strip()
    if len(text) > 255:
        raise ComplaintCaseError(f'{label} must be 255 characters or fewer.')
    return text


def normalize_customer_name(value: Any) -> str:
    return display_name(required_case_text(value, 'Customer name'))


def numeric_customer_id(value: Any) -> str:
    """Validate a National ID while preserving leading zeroes."""
    text = limited_case_text(value, 'Customer National ID')
    if not text:
        return ''
    if not validate_kenyan_national_id(text):
        raise ComplaintCaseError('National ID must contain 1 to 9 digits only. Do not enter the card serial number.')
    return text


def complaint_case_message_id(group_id: str, request_id: str) -> str:
    return f'CMP-MA-{hashlib.sha256(f"{group_id}:{request_id}".encode()).hexdigest()[:24]}'


def next_complaint_case_id(group_config_or_id, *, reference_at=None) -> str:
    """Allocate the next staff-facing complaint reference for one group/year."""
    group_id = str(
        getattr(group_config_or_id, 'group_id', group_config_or_id) or 'default'
    )
    reference_time = reference_at or timezone.now()
    if timezone.is_naive(reference_time):
        reference_time = timezone.make_aware(
            reference_time, timezone.get_current_timezone()
        )
    year = timezone.localtime(reference_time).year
    sequence, _ = ComplaintCaseSequence.objects.select_for_update().get_or_create(
        group_id=group_id,
        year=year,
        defaults={'next_number': 1},
    )
    while True:
        number = sequence.next_number
        sequence.next_number = number + 1
        sequence.save(update_fields=['next_number', 'updated_at'])
        case_id = f'CMP-{year}-{number:03d}'
        if not ParsedMessage.objects.filter(group_id=group_id, message_id=case_id).exists():
            return case_id


@transaction.atomic
def next_complaint_reference() -> str:
    """Allocate one globally unique, short reference without exposing source message IDs."""
    sequence, _ = ComplaintCaseSequence.objects.select_for_update().get_or_create(
        group_id='__complaint_global__', year=0, defaults={'next_number': 1},
    )
    while True:
        number = sequence.next_number
        sequence.next_number = number + 1
        sequence.save(update_fields=['next_number', 'updated_at'])
        reference = f'CMP-{number}'
        if not ComplaintCaseControl.objects.filter(reference_number=reference).exists():
            return reference


def ensure_control_reference(control: ComplaintCaseControl) -> ComplaintCaseControl:
    """Assign a reference once under a row lock; retries return the existing value."""
    if control.reference_number:
        return control
    with transaction.atomic():
        locked = ComplaintCaseControl.objects.select_for_update().get(pk=control.pk)
        if not locked.reference_number:
            locked.reference_number = next_complaint_reference()
            locked.save(update_fields=['reference_number', 'updated_at'])
        return locked


def complete_review_details(
    group_config,
    actor: ComplaintCaseActor,
    case_id: str,
    fields: dict[str, Any],
) -> dict[str, Any]:
    """Complete identifiers on a Review Needed case and return it to Pending."""
    request_id = create_request_id(fields.get('client_request_id'))
    case = _case_for_group(group_config.group_id, case_id, actor=actor)
    if not actor_can(group_config, actor, 'complaint.case.details.complete', case):
        raise ComplaintCaseError('Your role does not permit completing complaint details in this group.')
    control = ensure_case_control(case, group_config)
    values = validate_review_completion_fields(group_config, case, fields)
    payload_hash = mutation_payload_hash(values)
    existing_event = control.events.filter(request_id=request_id).first()
    if existing_event:
        if existing_event.action != 'details_completed' or existing_event.payload_hash != payload_hash:
            raise ComplaintCaseError('That retry identifier was already used for different complaint details.')
        return case_detail(group_config, case_id, actor)
    try:
        expected_revision = int(fields.get('expected_revision'))
    except (TypeError, ValueError):
        raise ComplaintCaseError('Refresh this case before saving; its revision is missing.')
    if case.complaint_status != 'Review Needed':
        raise ComplaintCaseError('Only a complaint marked Needs More Information can use this action.')
    if control.revision != expected_revision:
        raise ComplaintCaseConflict(
            'This complaint changed while you were completing its details. Review the latest case and try again.',
            current_revision=control.revision,
        )
    projection_enabled = complaint_sheet_projection_enabled(group_config, case)
    try:
        case, control, update, replayed = _persist_review_completion(
            case=case,
            actor=actor,
            values=values,
            request_id=request_id,
            payload_hash=payload_hash,
            expected_revision=expected_revision,
            projection_enabled=projection_enabled,
        )
    except IntegrityError:
        replay = ComplaintCaseEvent.objects.filter(case=control, request_id=request_id).first()
        if replay and replay.action == 'details_completed' and replay.payload_hash == payload_hash:
            return case_detail(group_config, case_id, actor)
        raise
    if replayed:
        return case_detail(group_config, case_id, actor)
    from complaint_publications.services import defer_sheet
    if projection_enabled and defer_sheet(group_config, case):
        return case_detail(group_config, case_id, actor)
    if projection_enabled:
        try:
            synced = (
                update_sheet_case(group_config, case, {
                    'customer_phone': case.customer_phone,
                    'customer_id': case.customer_id,
                    'complaint_category': case.complaint_category,
                    'status': 'Open',
                })
                if case.synced_to_sheets else sync_new_case_to_sheet(group_config, case)
            )
        except Exception:
            logger.exception('Complaint detail-completion publication failed for case %s.', case.pk)
            synced = False
        update.sync_status = 'success' if synced else 'failed'
        update.sync_error = '' if synced else 'The local details are saved; complaint register publication is pending.'
    else:
        synced = False
        update.sync_status = 'not_required'
        update.sync_error = ''
    update.save(update_fields=['sync_status', 'sync_error'])
    control.sync_status = update.sync_status
    control.sync_error = update.sync_error
    control.last_sync_at = timezone.now() if synced else control.last_sync_at
    ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
        sync_status=control.sync_status, sync_error=control.sync_error, last_sync_at=control.last_sync_at,
    )
    return case_detail(group_config, case_id, actor)


def _persist_review_completion(
    *, case, actor, values, request_id: str, payload_hash: str,
    expected_revision: int, projection_enabled: bool,
):
    with transaction.atomic():
        case = ParsedMessage.objects.select_for_update().get(pk=case.pk)
        control = ComplaintCaseControl.objects.select_for_update().get(parsed_message=case)
        if case.complaint_status != 'Review Needed':
            replay = control.events.filter(request_id=request_id).first()
            if replay and replay.action == 'details_completed' and replay.payload_hash == payload_hash:
                update = CaseUpdate.objects.get(parsed_message=case, client_request_id=request_id)
                return case, control, update, True
            raise ComplaintCaseError('Only a complaint marked Needs More Information can use this action.')
        if control.revision != expected_revision:
            raise ComplaintCaseConflict(
                'This complaint changed while you were completing its details. Review the latest case and try again.',
                current_revision=control.revision,
            )
        before = control_snapshot(control, case)
        case.customer_phone = values['customer_phone']
        case.customer_id = values['customer_id']
        case.complaint_category = values['category'].label
        case.complaint_status = 'Open'
        case.save(update_fields=[
            'customer_phone', 'customer_id', 'complaint_category', 'complaint_status',
        ])
        control.category = values['category']
        control.customer = values['customer']
        control.customer_match_status = values['customer_match_status']
        control.revision += 1
        control.sync_status = 'pending' if projection_enabled else 'not_required'
        control.sync_error = ''
        control.save(update_fields=[
            'category', 'customer', 'customer_match_status', 'revision',
            'sync_status', 'sync_error', 'updated_at',
        ])
        update = CaseUpdate.objects.create(
            parsed_message=case,
            group_id=case.group_id,
            updated_by=actor.name,
            old_status='Review Needed',
            new_status='Open',
            resolution_text='Required customer details completed.',
            raw_update_text='Complaint review details completed in Complaint Cases Mini App',
            source='mini_app_review_completion',
            client_request_id=request_id,
            sync_status='pending' if projection_enabled else 'not_required',
        )
        ComplaintCaseEvent.objects.create(
            case=control,
            revision=control.revision,
            action='details_completed',
            actor=actor.user,
            actor_label=actor.name,
            request_id=request_id,
            payload_hash=payload_hash,
            before_values=before,
            after_values=control_snapshot(control, case),
            reason='Required customer identifiers and category confirmed.',
        )
        record_complaint_update(update, case, actor, action='complaint.case.details_completed')
        return case, control, update, False


def validate_review_completion_fields(group_config, case: ParsedMessage, fields: dict[str, Any]) -> dict[str, Any]:
    submitted_phone = str(fields.get('customer_phone') or '').strip()
    if case.customer_phone and submitted_phone:
        normalized_submitted = normalize_kenyan_phone(submitted_phone)
        normalized_existing = normalize_kenyan_phone(case.customer_phone) or case.customer_phone
        if normalized_submitted != normalized_existing:
            raise ComplaintCaseError('The existing phone number cannot be changed in this completion action.')
    phone_input = str(case.customer_phone or submitted_phone).strip()
    customer_phone = normalize_kenyan_phone(phone_input) if phone_input else ''
    if not customer_phone:
        raise ComplaintCaseError('Enter the missing valid Kenyan phone number.')
    submitted_id = numeric_customer_id(fields.get('customer_id'))
    existing_id = str(case.customer_id or '').strip()
    existing_id_is_numeric = bool(existing_id and existing_id.isascii() and existing_id.isdigit())
    if existing_id_is_numeric and submitted_id and submitted_id != existing_id:
        raise ComplaintCaseError('The existing customer ID cannot be changed in this completion action.')
    customer_id = existing_id if existing_id_is_numeric else submitted_id
    if not customer_id:
        raise ComplaintCaseError('Enter the missing customer ID.')
    category = resolve_category(group_config, fields.get('complaint_category') or case.complaint_category)
    customer, match_status = match_customer(customer_id, customer_phone)
    return {
        'customer_phone': customer_phone,
        'customer_id': customer_id,
        'category': category,
        'customer': customer,
        'customer_match_status': match_status,
    }


def complaint_case_hash(group_id: str, request_id: str) -> str:
    return hashlib.sha256(f'complaint-mini-app:{group_id}:{request_id}'.encode()).hexdigest()


def new_case_raw_content(values: dict[str, Any], actor: ComplaintCaseActor) -> str:
    return json.dumps(
        {
            'source': 'complaint_mini_app',
            'created_by': actor.name,
            'client_name': values['client_name'],
            'customer_phone': values['customer_phone'],
            'secondary_phone': values['secondary_phone'],
            'customer_id': values['customer_id'],
            'county': values['county'],
            'sub_county': values['sub_county'],
            'village': values['village'],
            'branch_region': values['branch_region'],
            'complaint_category': values['complaint_category'],
            'complaint_description': values['complaint_description'],
            'gps_link': values['gps_link'],
        },
        sort_keys=True,
    )


def sync_new_case_to_sheet(group_config, case: ParsedMessage) -> bool:
    if not complaint_sheet_projection_enabled(group_config, case):
        raise ComplaintCaseError('Sheet projection is disabled for this complaint group.')
    if case.synced_to_sheets and not case.last_sync_error:
        return True
    return append_parsed_message_to_sheet(
        case,
        sheet_id=str(getattr(group_config, 'sheet_id', '') or ''),
        sheet_name=str(getattr(group_config, 'sheet_name', '') or ''),
        sheet_schema=getattr(group_config, 'sheet_schema_config', None),
    )


def validate_update_fields(group_config, case: ParsedMessage, actor: ComplaintCaseActor, fields: dict[str, Any]) -> dict[str, Any]:
    control = ensure_case_control(case, group_config)
    status = str(fields.get('status') or case.complaint_status or 'Open').strip()
    if case.source == 'complaint_mini_app':
        actioning = status == 'Actioned' and case.complaint_status in ('Open', 'Acknowledged')
        verifying = status in ('Open', 'Closed') and case.complaint_status == 'Actioned'
        if not ((actioning and actor_can(group_config, actor, 'complaint.case.close', case)) or
                (verifying and actor_can(group_config, actor, 'complaint.case.verify', case))):
            raise ComplaintCaseError('This action is unavailable for your team or the current stage.')
        note = str(fields.get('resolution_text') or '').strip()
        if len(note) > 5000 or (status != 'Closed' and not note):
            raise ComplaintCaseError('Describe the action or reason in 1 to 5,000 characters.')
        latitude, longitude, gps_link = normalize_location(fields)
        return {'status': status, 'note': note, 'latitude': latitude, 'longitude': longitude, 'gps_link': gps_link}
    if status not in {'Open', 'Reopened', 'Closed'}:
        raise ComplaintCaseError('Complaint cases can only be Opened, Reopened, or Closed.')
    if status == 'Closed' and case.complaint_status != 'Closed' and not actor_can(group_config, actor, 'complaint.case.close', case):
        raise ComplaintCaseError('Only the receiving team can resolve this complaint.')
    if case.complaint_status == 'Closed' and status != 'Closed' and not actor_can(group_config, actor, 'complaint.case.reopen', case):
        raise ComplaintCaseError('Your role cannot reopen this complaint.')
    if case.complaint_status == 'Closed' and status == 'Closed':
        raise ComplaintCaseError('This complaint is already resolved.')
    if status == 'Reopened' and case.complaint_status != 'Closed':
        raise ComplaintCaseError('Only a closed complaint can be reopened.')
    if case.complaint_status != 'Closed' and status == 'Open':
        raise ComplaintCaseError('Use Resolve when the complaint has been addressed.')
    note = str(fields.get('resolution_text') or '').strip()
    if len(note) > 5000:
        raise ComplaintCaseError('The update note must be 5,000 characters or fewer.')
    if not note:
        raise ComplaintCaseError(
            'Add a resolution note.' if status == 'Closed' else 'Explain why this complaint needs to be reopened.'
        )
    latitude, longitude, gps_link = normalize_location(fields)
    return {
        'status': status, 'note': note, 'latitude': latitude, 'longitude': longitude,
        'gps_link': gps_link,
    }


def normalize_location(fields: dict[str, Any]) -> tuple[Decimal | None, Decimal | None, str]:
    latitude = decimal_coordinate(fields.get('latitude'), minimum=-90, maximum=90, label='Latitude')
    longitude = decimal_coordinate(fields.get('longitude'), minimum=-180, maximum=180, label='Longitude')
    if (latitude is None) != (longitude is None):
        raise ComplaintCaseError('Capture both latitude and longitude, or leave both blank.')
    gps_link = google_maps_url(latitude, longitude) if latitude is not None else ''
    return latitude, longitude, gps_link


def decimal_coordinate(value: Any, *, minimum: int, maximum: int, label: str) -> Decimal | None:
    if value is None or str(value).strip() == '':
        return None
    try:
        coordinate = Decimal(str(value)).quantize(Decimal('0.000001'))
    except (InvalidOperation, ValueError):
        raise ComplaintCaseError(f'{label} is invalid.')
    if not coordinate.is_finite() or not Decimal(minimum) <= coordinate <= Decimal(maximum):
        raise ComplaintCaseError(f'{label} is outside the valid range.')
    return coordinate


def apply_case_update(
    group_config, case: ParsedMessage, actor: ComplaintCaseActor, values: dict[str, Any],
    request_id: str, expected_revision: int, payload_hash: str,
) -> CaseUpdate:
    with transaction.atomic():
        case = ParsedMessage.objects.select_for_update().get(pk=case.pk)
        control = ComplaintCaseControl.objects.select_for_update().get(parsed_message=case)
        if control.revision != expected_revision:
            raise ComplaintCaseConflict(
                'This complaint changed while you were editing it. Review the latest version and try again.',
                current_revision=control.revision,
            )
        validate_update_fields(group_config, case, actor, {'status': values['status'], 'resolution_text': values['note']})
        resolved_at = timezone.now() if values['status'] == 'Closed' else None
        resolution_details = case.resolution_details
        if values['note']:
            resolution_details = append_resolution_note(resolution_details, actor.name, values['note'])
        before = control_snapshot(control, case)
        projection_enabled = complaint_sheet_projection_enabled(group_config, case)
        update = CaseUpdate.objects.create(
            parsed_message=case,
            group_id=case.group_id,
            updated_by=actor.name,
            old_status=case.complaint_status or '',
            new_status=values['status'],
            resolution_text=values['note'],
            raw_update_text='Complaint Cases Mini App update',
            source='mini_app',
            client_request_id=request_id,
            gps_link=values['gps_link'],
            latitude=values['latitude'],
            longitude=values['longitude'],
            sync_status='pending' if projection_enabled else 'not_required',
        )
        update_case_fields(case, values, resolution_details, resolved_at)
        reopened = before['status'] == 'Closed' and values['status'] == 'Reopened'
        action = 'reopened' if reopened else 'resolved'
        if case.source == 'complaint_mini_app':
            action = {'Closed': 'verified', 'Open': 'returned', 'Actioned': 'actioned'}[values['status']]
            if action == 'actioned':
                control.workflow.actioned_at = update.created_at
                control.workflow.save(update_fields=['actioned_at'])
        control.revision += 1
        control.sync_status = 'pending' if projection_enabled else 'not_required'
        control.sync_error = ''
        control.save(update_fields=['revision', 'sync_status', 'sync_error', 'updated_at'])
        ComplaintCaseEvent.objects.create(
            case=control, revision=control.revision, action=action, actor=actor.user,
            actor_label=actor.name, request_id=request_id, payload_hash=payload_hash,
            before_values=before, after_values=control_snapshot(control, case), reason=values['note'],
        )
        record_complaint_update(update, case, actor, action=f'complaint.case.{action}')
    from complaint_publications.services import defer_sheet
    if projection_enabled and defer_sheet(group_config, case):
        return update
    if projection_enabled:
        try:
            synced = update_sheet_case(group_config, case, sheet_updates(case, values, resolution_details, resolved_at))
        except Exception:
            logger.exception('Complaint update publication failed for case %s.', case.pk)
            synced = False
        update.sync_status = 'success' if synced else 'failed'
        update.sync_error = '' if synced else 'The local update is saved; complaint register publication is pending.'
    else:
        synced = False
        update.sync_status = 'not_required'
        update.sync_error = ''
    update.save(update_fields=['sync_status', 'sync_error'])
    control.sync_status = update.sync_status
    control.sync_error = update.sync_error
    control.last_sync_at = timezone.now() if synced else control.last_sync_at
    ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
        sync_status=control.sync_status, sync_error=control.sync_error, last_sync_at=control.last_sync_at,
    )
    return update


def record_complaint_update(update: CaseUpdate, case: ParsedMessage, actor: ComplaintCaseActor, *, action: str) -> None:
    """Project a complaint-case write into the shared, immutable audit ledger."""
    from core.services.compliance_audit import record_event

    record_event(
        workflow='complaint_cases',
        action=action,
        category='workflow_transition' if update.old_status != update.new_status else 'workflow',
        origin='human' if update.source.startswith('mini_app') or update.source == 'browser_staff_comment' else 'external_sync',
        subject_type='complaint_case',
        subject_id=str(case.pk),
        customer_reference=str(case.message_id),
        actor=actor.user,
        authority_user=actor.user,
        actor_label=actor.name,
        authority_label=actor.name,
        request_id=update.client_request_id,
        source_model='CaseUpdate',
        source_event_id=str(update.pk),
        deduplication_key=f'complaint:CaseUpdate:{update.pk}',
        before_values={'status': update.old_status} if update.old_status else {},
        after_values={
            'status': update.new_status,
            'risk_level': update.risk_level,
            'loan_at_risk': update.loan_at_risk,
        },
        metadata={
            'source': update.source,
            'actor_role': actor.role,
            'actor_affiliation': complaint_actor_affiliation(actor, update),
            'addressed_to': case.complaint_control.addressed_to,
            'has_resolution_note': bool(update.resolution_text),
            'has_location': bool(update.gps_link),
        },
        sensitive=True,
        occurred_at=update.created_at,
    )


def record_category_inference_review(
    case: ParsedMessage,
    actor: ComplaintCaseActor,
    *,
    request_id: str,
    final_category_key: str,
    evidence: dict[str, Any],
) -> None:
    """Audit suggestion-versus-selection without retaining complaint prose."""
    from core.models import ComplianceAuditEvent
    from core.services.compliance_audit import record_event

    suggested = str(evidence.get('category_key') or '')
    alternatives = [str(value) for value in (evidence.get('alternative_keys') or [])[:2]]
    record_event(
        workflow='complaint_cases',
        action='complaint.category_suggestion_reviewed',
        category='workflow',
        origin=ComplianceAuditEvent.ORIGIN_SYSTEM,
        subject_type='complaint_case',
        subject_id=str(case.pk),
        customer_reference=str(case.message_id),
        actor=actor.user,
        authority_user=actor.user,
        actor_label=actor.name,
        authority_label=actor.name,
        request_id=request_id,
        source_model='ParsedMessage',
        source_event_id=f'{case.pk}:category-inference',
        deduplication_key=f'complaint:category-inference:{case.pk}',
        after_values={
            'suggested_category_key': suggested,
            'alternative_category_keys': alternatives,
            'final_category_key': str(final_category_key or ''),
            'accepted': bool(suggested and suggested == str(final_category_key or '')),
        },
        metadata={
            'state': str(evidence.get('state') or ''),
            'confidence': str(evidence.get('confidence') or ''),
            'model': str(evidence.get('model') or ''),
            'prompt_version': str(evidence.get('prompt_version') or ''),
            'catalogue_digest': str(evidence.get('catalogue_digest') or ''),
            'mode': str(evidence.get('mode') or ''),
        },
        sensitive=False,
    )


def update_case_fields(case: ParsedMessage, values: dict[str, Any], resolution_details: str, resolved_at) -> None:
    case.complaint_status = values['status']
    case.resolution_details = resolution_details
    if resolved_at:
        case.date_resolved = resolved_at
    elif case.complaint_status != 'Closed':
        case.date_resolved = None
    if values['gps_link']:
        case.gps_link = values['gps_link']
    case.save(update_fields=['complaint_status', 'resolution_details', 'date_resolved', 'gps_link'])


def sheet_updates(case: ParsedMessage, values: dict[str, Any], resolution_details: str, resolved_at) -> dict[str, str]:
    from core.services.complaint_timing import elapsed_days
    days_open = elapsed_days(case)
    updates = {
        'status': public_case_status(case),
        'resolution_details': latest_resolution_text(case),
        'resolution_comments': resolution_comments_text(case),
        'jbl_verification_comments': verification_comments_text(case),
        'resolution_history': resolution_history_text(case),
        'days_open': days_open if days_open is not None else '',
    }
    if resolved_at:
        updates['date_resolved'] = timezone.localtime(resolved_at).strftime('%d/%m/%Y')
    elif values['status'] == 'Reopened':
        updates['date_resolved'] = ''
    if values['gps_link']:
        updates['gps_link'] = values['gps_link']
    return updates


def update_sheet_case(group_config, case: ParsedMessage, updates: dict[str, str]) -> bool:
    if not complaint_sheet_projection_enabled(group_config, case):
        raise ComplaintCaseError('Sheet projection is disabled for this complaint group.')
    service = get_sheets_service(
        sheet_id=group_config.sheet_id,
        sheet_name=group_config.sheet_name,
        sheet_schema=group_config.sheet_schema_config,
    )
    ensure_case_control(case, group_config)
    from core.services.complaint_publication import publish_case_snapshot
    return publish_case_snapshot(group_config, case, service)


def retry_case_sync(group_config, actor: ComplaintCaseActor, case_id: str, *, request_id='') -> dict[str, Any]:
    from core.services.complaint_timing import elapsed_days
    if not complaint_sheet_projection_enabled(group_config):
        raise ComplaintCaseError('Sheet projection is disabled. Ask Complaint IT to enable it before retrying.')
    if request_id:
        # The outer leased receipt deduplicates transport retries. Its result
        # stores only a sync state, never another copy of complaint details.
        from core.services.external_resilience import reserve_operation, execute_operation, ExternalOperationError
        from core.models import IntegrationOperation
        case = _case_for_group(group_config.group_id, case_id, actor=actor)
        if not actor_can(group_config, actor, 'complaint.case.sync.retry', case):
            raise ComplaintCaseError('Your role cannot retry publication for this case.')
        if case.complaint_control.addressed_to == 'JBL':
            return case_detail(group_config, case_id, actor)
        operation, _ = reserve_operation(integration=IntegrationOperation.INTEGRATION_GOOGLE_SHEETS,
            operation_type='complaint_case.sync_retry_request', source_model='ComplaintCaseControl',
            source_id=str(ensure_case_control(case, group_config).pk), requested_by=actor.user,
            deduplication_key=f'complaint-sync-retry:{actor.user.pk}:{case.pk}:{request_id}', max_attempts=1)
        try:
            execute_operation(operation, lambda: {'sync_status': retry_case_sync(group_config, actor, case_id)['sync_status']}, attempt_budget=1)
        except ExternalOperationError as exc:
            raise ComplaintCaseError('The Sheet update could not be retried. Check App status for help; your complaint is saved.') from exc
        return case_detail(group_config, case_id, actor)
    if not complaint_sheet_projection_enabled(group_config):
        raise ComplaintCaseError(
            'Sheet projection is disabled. Re-enable it before retrying suspended publications.'
        )
    case = _case_for_group(group_config.group_id, case_id, actor=actor)
    if not actor_can(group_config, actor, 'complaint.case.sync.retry', case):
        raise ComplaintCaseError('Your role cannot retry publication for this case.')
    control = ensure_case_control(case, group_config)
    if control.addressed_to == 'JBL':
        return case_detail(group_config, case_id, actor)
    days_open = elapsed_days(case)
    updates = {
        'status': public_case_status(case),
        'resolution_details': latest_resolution_text(case),
        'resolution_comments': resolution_comments_text(case),
        'jbl_verification_comments': verification_comments_text(case),
        'resolution_history': resolution_history_text(case),
        'gps_link': case.gps_link or '',
        'days_open': days_open if days_open is not None else '',
    }
    if case.date_resolved:
        updates['date_resolved'] = timezone.localtime(case.date_resolved).strftime('%d/%m/%Y')
    elif case.complaint_status == 'Reopened':
        updates['date_resolved'] = ''
    try:
        synced = update_sheet_case(group_config, case, updates) if case.synced_to_sheets else sync_new_case_to_sheet(group_config, case)
    except Exception:
        logger.exception('Complaint publication retry failed for case %s.', case.pk)
        synced = False
    control.sync_status = 'success' if synced else 'failed'
    control.sync_error = '' if synced else 'Complaint register publication is still pending.'
    control.last_sync_at = timezone.now() if synced else control.last_sync_at
    ComplaintCaseControl.objects.filter(pk=control.pk, revision=control.revision).update(
        sync_status=control.sync_status, sync_error=control.sync_error, last_sync_at=control.last_sync_at,
    )
    ComplaintCaseEvent.objects.create(
        case=control, revision=control.revision, action='sync_retried', actor=actor.user,
        actor_label=actor.name, after_values={'sync_status': control.sync_status},
    )
    return case_detail(group_config, case_id, actor)


def finish_created_case(
    group_config,
    actor: ComplaintCaseActor,
    case_id: str,
    *,
    creation_request_id: str,
    uploaded_files: list,
) -> dict[str, Any]:
    """Finish slow external work after a Mini App case is safely committed."""
    request_id = create_request_id(creation_request_id)
    case = _case_for_group(group_config.group_id, case_id, actor=actor)
    control = ensure_case_control(case, group_config)
    creation = control.events.filter(
        action='created', request_id=request_id, actor=actor.user,
    ).first()
    if not creation:
        raise ComplaintCaseError('This case-creation follow-up is not available to your account.')
    create_update = CaseUpdate.objects.filter(
        parsed_message=case, client_request_id=request_id,
    ).first()
    if not create_update:
        raise ComplaintCaseError('The complaint creation audit record is unavailable.')

    if uploaded_files and not actor_can(group_config, actor, 'complaint.case.evidence.manage', case):
        raise ComplaintCaseError('Your role cannot upload complaint evidence.')
    validate_uploaded_files(uploaded_files)
    if uploaded_files:
        store_evidence(group_config, case, create_update, actor, uploaded_files)

    from complaint_publications.services import defer_sheet
    if defer_sheet(group_config, case):
        return case_detail(group_config, case_id, actor)
    if complaint_sheet_projection_enabled(group_config, case):
        try:
            synced = True if case.synced_to_sheets else sync_new_case_to_sheet(group_config, case)
        except Exception:
            logger.exception('Deferred complaint publication failed for case %s.', case.pk)
            synced = False
        control.sync_status = 'success' if synced else 'failed'
        control.sync_error = '' if synced else (
            case.last_sync_error or 'Complaint register publication is still pending.'
        )
        control.last_sync_at = timezone.now() if synced else control.last_sync_at
        control.save(update_fields=['sync_status', 'sync_error', 'last_sync_at', 'updated_at'])
        create_update.sync_status = control.sync_status
        create_update.sync_error = control.sync_error
        create_update.save(update_fields=['sync_status', 'sync_error'])
    return case_detail(group_config, case_id, actor)


def retained_preview(evidence):
    from complaint_publications.models import UploadFile
    row = UploadFile.objects.filter(
        evidence=evidence, attempt__case_id=evidence.parsed_message_id,
        attempt__group__group_id=evidence.group_id, attempt__committed_at__isnull=False,
        received_at__isnull=False, content__isnull=False, content_hash=evidence.content_hash,
        mime_type=evidence.mime_type, size=evidence.size,
    ).only('content').first()
    if row is not None:
        content = bytes(row.content)
        if len(content) == evidence.size and hashlib.sha256(content).hexdigest() == evidence.content_hash:
            return content
    return None


def evidence_for_preview(group_config, actor: ComplaintCaseActor, evidence_id: str, *, original_download=False) -> ComplaintCaseEvidence:
    evidence = ComplaintCaseEvidence.objects.select_related('parsed_message').filter(
        pk=evidence_id, parsed_message__group_id=group_config.group_id,
    ).first()
    if not evidence or str(evidence.group_id) != str(group_config.group_id):
        raise ComplaintCaseError('Evidence is unavailable.')
    case = _case_for_group(group_config.group_id, evidence.parsed_message.message_id, actor=actor)
    if not actor_can(group_config, actor, 'complaint.case.evidence.view', case):
        raise ComplaintCaseError('Your role cannot view evidence for this case.')
    if not original_download and evidence.mime_type not in {'image/jpeg', 'image/png', 'image/webp', 'application/pdf'}:
        raise ComplaintCaseError('This older evidence type cannot be previewed inside the Mini App.')
    if evidence.upload_status != 'success' or not evidence.drive_file_id:
        if original_download:
            raise ComplaintCaseError('Evidence is unavailable.')
        evidence.preview_content = retained_preview(evidence)
        if evidence.preview_content is None:
            raise ComplaintCaseError('Evidence is unavailable.')
    return evidence


def record_evidence_preview(group_config, actor: ComplaintCaseActor, evidence: ComplaintCaseEvidence) -> None:
    case = _case_for_group(group_config.group_id, evidence.parsed_message.message_id, actor=actor)
    if case.pk != evidence.parsed_message_id:
        raise ComplaintCaseError('Evidence is unavailable.')
    control = ensure_case_control(case, group_config)
    ComplaintCaseEvent.objects.create(
        case=control, revision=control.revision, action='evidence_opened', actor=actor.user,
        actor_label=actor.name, after_values={'evidence_id': str(evidence.pk)},
    )


def append_resolution_note(existing: str, actor_name: str, note: str) -> str:
    if not note:
        return existing or ''
    stamped_note = f'[{timezone.localtime():%d/%m/%Y %H:%M} {actor_name}] {note}'
    return '\n'.join(part for part in [existing.strip(), stamped_note] if part)


def resolution_history_entries(case: ParsedMessage, *, separate_files=False) -> list[dict]:
    entries = []
    updates = case.case_updates.exclude(source='browser_staff_comment').prefetch_related('evidence').order_by('created_at', 'pk')
    for update in updates:
        action = 'VERIFICATION COMMENT' if update.source == 'mini_app_verification_comment' else 'RESOLUTION COMMENT' if update.source == 'mini_app_comment' else 'CLOSED' if update.new_status == 'Closed' and update.old_status != 'Closed' else 'REOPENED' if update.new_status == 'Reopened' and update.old_status == 'Closed' else 'UPDATED'
        if update.old_status != update.new_status and update.source in ('mini_app', 'mini_app_comment'):
            action = {('Actioned','Open'): 'RETURNED FOR ACTION', ('Actioned','Closed'): 'VERIFIED AND CLOSED'}.get(
                (update.old_status, update.new_status), update.new_status.upper())
        local_time = timezone.localtime(update.created_at)
        entries.append({
            'timestamp': local_time.strftime('%d/%m/%Y %H:%M'),
            'actor': update.updated_by or 'Unknown staff member',
            'action': action,
            **({'files': list(update.evidence.all())} if separate_files else {}),
            'reason': (update.resolution_text or '') if separate_files else '\n'.join([update.resolution_text or '', *[f'{e.original_filename}: {e.drive_url or "Publication pending"}' for e in update.evidence.all()]]),
        })
    return entries


def _sheet_files(case, text, files, runs):
    for file in files:
        if file.parsed_message_id != case.pk or file.group_id != case.group_id:
            raise ValueError('Complaint evidence ownership mismatch.')
        name = file.original_filename or file.storage_filename or 'Attachment'
        text += '\n' if text else ''
        url = file.drive_url
        if file.upload_status != 'success' or not url:
            text += name + ' (Publication pending)'
        elif url.startswith(('https://drive.google.com/', 'https://docs.google.com/')):
            # Sheets indexes rich text in UTF-16 code units.
            start = len(text.encode('utf-16-le')) // 2
            text += name
            runs.append({'startIndex': start, 'format': {'link': {'uri': url}}})
            runs.append({'startIndex': start + len(name.encode('utf-16-le')) // 2, 'format': {}})
        else:
            text += name
    return text


def latest_resolution_text(case: ParsedMessage, *, runs=None) -> str:
    update = case.case_updates.filter(new_status='Actioned' if case.source == 'complaint_mini_app' and hasattr(case.complaint_control, 'workflow') else 'Closed').exclude(source__in=['assignment', 'mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment', 'mini_app_correction']).order_by('-created_at', '-pk').first()
    if not update:
        return case.resolution_details or ''
    local_time = timezone.localtime(update.created_at)
    text = '\n'.join(filter(None, (
        update.resolution_text or '',
        f'{local_time:%d/%m/%Y %H:%M} · {update.updated_by or "Unknown staff member"}',
    )))
    if runs is not None:
        text = _sheet_files(case, text, update.evidence.all(), runs)
        if runs and runs[-1]['startIndex'] == len(text.encode('utf-16-le')) // 2:
            runs.pop()
    return text


def resolution_history_text(case: ParsedMessage, *, runs=None) -> str:
    from complaint_legacy.services import historical_notes
    text = historical_notes(case, 'resolution_history')
    for entry in resolution_history_entries(case, separate_files=runs is not None):
        text += ('\n\n' if text else '') + entry['reason']
        if runs is not None:
            text = _sheet_files(case, text, entry['files'], runs)
        if entry['reason'] or entry.get('files'):
            text += '\n'
        text += f"{entry['action']} · {entry['timestamp']} · {entry['actor']}"
    return text


def resolution_sheet_cells(case):
    runs = {'resolution_details': [], 'resolution_history': [], 'resolution_comments': [], 'jbl_verification_comments': []}
    values = {
        'resolution_details': latest_resolution_text(case, runs=runs['resolution_details']),
        'resolution_history': resolution_history_text(case, runs=runs['resolution_history']),
        'jbl_verification_comments': verification_comments_text(case, runs=runs['jbl_verification_comments']),
        'resolution_comments': resolution_comments_text(case, runs=runs['resolution_comments']),
    }
    return values, {field: links for field, links in runs.items() if links}


def validate_uploaded_files(uploaded_files: list) -> None:
    max_files = int(getattr(settings, 'COMPLAINT_CASE_MAX_FILES_PER_UPDATE', 10))
    max_file_bytes = int(getattr(settings, 'COMPLAINT_CASE_MAX_FILE_SIZE_MB', 10)) * 1024 * 1024
    max_bytes = int(getattr(settings, 'COMPLAINT_CASE_MAX_TOTAL_UPLOAD_MB', 30)) * 1024 * 1024
    if len(uploaded_files) > max_files:
        raise ComplaintCaseError(f'Upload at most {max_files} evidence files at a time.')
    total_size = sum(int(getattr(file_obj, 'size', 0) or 0) for file_obj in uploaded_files)
    if total_size > max_bytes:
        raise ComplaintCaseError('The selected evidence files are too large for one update.')
    for file_obj in uploaded_files:
        if int(getattr(file_obj, 'size', 0) or 0) > max_file_bytes:
            raise ComplaintCaseError(f'Each evidence file must be {max_file_bytes // (1024 * 1024)} MB or smaller.')
        if not detected_upload_type(file_obj):
            raise ComplaintCaseError('Evidence must be a genuine JPEG, PNG, WebP, or PDF file.')


def allowed_upload(file_obj) -> bool:
    return bool(detected_upload_type(file_obj))


def detected_upload_type(file_obj) -> str:
    """Verify file signatures instead of trusting browser MIME metadata."""
    suffix = Path(str(getattr(file_obj, 'name', '') or '')).suffix.lower()
    position = file_obj.tell() if hasattr(file_obj, 'tell') else 0
    content = file_obj.read()
    if hasattr(file_obj, 'seek'):
        file_obj.seek(position)
    if suffix in {'.jpg', '.jpeg'} and content.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if suffix == '.png' and content.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if suffix == '.webp' and len(content) >= 12 and content[:4] == b'RIFF' and content[8:12] == b'WEBP':
        return 'image/webp'
    if suffix == '.pdf' and content.startswith(b'%PDF-'):
        return 'application/pdf'
    return ''


def store_evidence(group_config, case: ParsedMessage, update: CaseUpdate, actor: ComplaintCaseActor, uploaded_files: list) -> None:
    for index, file_obj in enumerate(uploaded_files, start=1):
        store_evidence_file(group_config, case, update, actor, file_obj, index)


def store_evidence_file(group_config, case, update, actor, file_obj, index: int) -> None:
    from complaint_publications.services import defer_evidence
    detected_mime = detected_upload_type(file_obj)
    content = file_obj.read()
    content_hash = hashlib.sha256(content).hexdigest()
    existing_for_update = ComplaintCaseEvidence.objects.filter(
        case_update=update, content_hash=content_hash,
    ).first()
    if existing_for_update and existing_for_update.upload_status == 'success':
        defer_evidence(group_config, case, existing_for_update)
        return
    duplicate = ComplaintCaseEvidence.objects.filter(
        parsed_message=case,
        content_hash=content_hash,
        upload_status='success',
    ).exclude(drive_url='').first()
    original_filename = str(getattr(file_obj, 'name', '') or '')
    if existing_for_update:
        evidence = existing_for_update
    elif duplicate:
        storage_filename = duplicate.storage_filename or evidence_filename(
            group_config, case, actor, original_filename, index,
        )
        evidence = ComplaintCaseEvidence.objects.create(
            parsed_message=case, case_update=update, group_id=case.group_id,
            uploaded_by=actor.name, original_filename=original_filename,
            storage_filename=storage_filename,
            mime_type=detected_mime or str(getattr(file_obj, 'content_type', '') or ''),
            size=len(content), content_hash=content_hash,
        )
    else:
        with transaction.atomic():
            ParsedMessage.objects.select_for_update().get(pk=case.pk)
            evidence_number = ComplaintCaseEvidence.objects.filter(parsed_message=case).count() + 1
            storage_filename = evidence_filename(
                group_config, case, actor, original_filename, evidence_number,
            )
            evidence = ComplaintCaseEvidence.objects.create(
                parsed_message=case, case_update=update, group_id=case.group_id,
                uploaded_by=actor.name, original_filename=original_filename,
                storage_filename=storage_filename,
                mime_type=detected_mime or str(getattr(file_obj, 'content_type', '') or ''),
                size=len(content), content_hash=content_hash,
            )
    if duplicate:
        evidence.drive_file_id = duplicate.drive_file_id
        evidence.drive_url = duplicate.drive_url
        evidence.upload_status = 'success'
        evidence.upload_error = 'Reused existing evidence upload.'
        evidence.save(update_fields=['drive_file_id', 'drive_url', 'upload_status', 'upload_error'])
        record_complaint_evidence(evidence, case, actor, action='complaint.evidence.reused')
        defer_evidence(group_config, case, evidence)
        return
    if defer_evidence(group_config, case, evidence):
        record_complaint_evidence(evidence, case, actor, action='complaint.evidence.received')
        return
    try:
        file_id, file_url = GoogleDriveMediaStorage().upload(
            data=content,
            filename=evidence.storage_filename,
            mime_type=evidence.mime_type or 'application/octet-stream',
            id_number=f'CASE_{case.message_id}',
            received_at=timezone.now(),
            group_config=group_config,
            workflow_key='Complaint Cases',
            record_type='Case',
            record_key=case.message_id,
        )
    except Exception:
        logger.exception('Complaint evidence upload failed for evidence %s.', evidence.pk)
        evidence.upload_status = 'failed'
        evidence.upload_error = 'Evidence upload failed. Upload the file again to retry.'
        evidence.save(update_fields=['upload_status', 'upload_error'])
        record_complaint_evidence(evidence, case, actor, action='complaint.evidence.upload_failed')
        return
    evidence.drive_file_id = file_id
    evidence.drive_url = file_url
    evidence.upload_status = 'success'
    evidence.save(update_fields=['drive_file_id', 'drive_url', 'upload_status'])
    record_complaint_evidence(evidence, case, actor, action='complaint.evidence.uploaded')


def record_complaint_evidence(
    evidence: ComplaintCaseEvidence,
    case: ParsedMessage,
    actor: ComplaintCaseActor,
    *,
    action: str,
) -> None:
    """Log evidence handling without copying document names or document bytes."""
    from core.services.compliance_audit import record_event

    record_event(
        workflow='complaint_cases',
        action=action,
        category='document',
        origin='human',
        subject_type='complaint_case',
        subject_id=str(case.pk),
        customer_reference=str(case.message_id),
        actor=actor.user,
        authority_user=actor.user,
        actor_label=actor.name,
        authority_label=actor.name,
        source_model='ComplaintCaseEvidence',
        source_event_id=str(evidence.pk),
        deduplication_key=f'complaint:ComplaintCaseEvidence:{evidence.pk}:{action}',
        after_values={'upload_status': evidence.upload_status},
        metadata={
            'content_hash': evidence.content_hash,
            'mime_type': evidence.mime_type,
            'size': evidence.size,
            'case_update_id': str(evidence.case_update_id),
        },
        sensitive=True,
        occurred_at=evidence.created_at,
    )


def evidence_filename(
    group_config,
    case: ParsedMessage,
    actor: ComplaintCaseActor,
    original_filename: str,
    index: int,
) -> str:
    extension = Path(get_valid_filename(original_filename or '')).suffix.lower()
    if extension not in {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}:
        extension = ''
    reference = ensure_case_control(case, group_config).reference_number or case.message_id
    safe_reference = re.sub(r'[^A-Za-z0-9-]+', '-', str(reference or '')).strip('-')
    prefix = 'HB-EV' if actor.role == 'HB_STAFF' else 'JBL-EV'
    return f'{prefix}-{safe_reference}-{max(1, int(index))}{extension}'


def control_snapshot(control: ComplaintCaseControl, case: ParsedMessage) -> dict[str, Any]:
    return {
        'status': case.complaint_status or 'Open',
        'addressed_to': control.addressed_to,
        'customer_name': case.customer_name, 'national_id': case.customer_id,
        'primary_phone': case.customer_phone, 'gps_link': case.gps_link,
        'resolution_details': case.resolution_details,
        'county': case.county, 'sub_county': case.sub_county, 'village': case.village,
        'complaint_description': case.complaint_description,
        'category_key': control.category.key if control.category_id else '',
        'branch_code': control.branch_ref.code if control.branch_ref_id else '',
        'county_code': control.county_ref.code if control.county_ref_id else '',
        'sub_county_code': control.sub_county_ref.code if control.sub_county_ref_id else '',
        'customer_id': str(control.customer_id or ''),
        'customer_match_status': control.customer_match_status,
        'assigned_to_id': str(control.assigned_to_id or ''),
        'priority': control.priority,
        'sla_target_hours': control.sla_target_hours,
        'sla_started_at': control.sla_started_at.isoformat() if control.sla_started_at else '',
        'sla_due_at': control.sla_due_at.isoformat() if control.sla_due_at else '',
        'revision': control.revision,
        'sync_status': control.sync_status,
    }


def sla_payload(control: ComplaintCaseControl, case: ParsedMessage) -> dict[str, Any]:
    now = timezone.now()
    from core.services.complaint_timing import case_timing
    timing = case_timing(control, case, now=now)
    due, target = control.sla_due_at, control.sla_target_hours
    ended = case.date_resolved if case.complaint_status == 'Closed' else now
    usable = timing['elapsed_seconds'] is not None and due is not None and bool(target and target > 0)
    remaining = int((due - ended).total_seconds()) if usable and ended else None
    state = 'unavailable' if not usable else 'closed' if case.complaint_status == 'Closed' else (
        'overdue' if remaining < 0 else 'due_soon' if remaining <= max(1, target // 4) * 3600 else 'on_track')
    return {
        'state': state, 'elapsed_hours': int(timing['elapsed_seconds'] // 3600) if timing['elapsed_seconds'] is not None else None,
        'remaining_hours': remaining // 3600 if remaining is not None else None,
        'remaining_seconds': remaining, 'target_hours': target, 'due_at': format_datetime(due),
        'started_at': control.sla_started_at.isoformat() if control.sla_started_at else None,
        'deadline_at': due.isoformat() if due else None,
        'resolved_at': case.date_resolved.isoformat() if case.date_resolved else None,
        'server_now': now.isoformat(), 'resolution_hours': timing['resolution_hours'], 'on_time': timing['on_time'],
    }


def public_case_status(case):
    if case.complaint_status in ('Closed', 'Reopened', 'Actioned', 'Acknowledged'):
        return case.complaint_status.upper()
    return 'OPENED'


@include_record_reference('case')
def serialize_case(case: ParsedMessage) -> dict[str, Any]:
    control = ensure_case_control(case)
    resolved = case.complaint_status == 'Closed'
    source = (
        {'type': 'officer', 'label': ''}
        if case.source == 'complaint_mini_app'
        else {'type': 'telegram', 'label': 'Telegram report'}
    )
    try:
        imported = case.complaint_import_item
    except ComplaintCaseImportItem.DoesNotExist:
        imported = None
    if imported:
        batch = imported.batch
        source = {
            'type': 'batch',
            'label': 'Imported complaint',
            'actor': display_name(batch.actor_label) or 'Uploader unavailable',
            'created_at': format_datetime(batch.created_at),
        }
    elif case.source == 'whatsapp_export':
        source = {'type': 'legacy_batch', 'label': 'Imported from another system'}
    elif case.source == 'complaint_legacy':
        source = {'type': 'legacy_workbook', 'label': 'Legacy workbook; historical details may be incomplete'}
    reported_at = case.timestamp or case.created_at
    from core.services.complaint_timing import elapsed_days
    age_days = elapsed_days(case)
    if resolved and age_days is None:
        age_label = 'Closure date unknown'
    elif resolved:
        age_label = f'Closed after {age_days} day' + ('s' if age_days != 1 else '')
    else:
        age_label = ('Reported date unavailable' if age_days is None else 'Open under 24h' if age_days == 0
                     else f'Open for {age_days} day' + ('s' if age_days != 1 else ''))
    # Keep the existing wire code for older clients. Staff surfaces use Opened.
    public_status = public_case_status(case)
    if public_status == 'OPENED':
        public_status = 'OPEN'
    return {
        'id': str(case.id),
        'case_id': case.message_id,
        'reference_number': control.reference_number,
        'addressed_to': control.addressed_to,
        'addressed_to_label': 'JBL' if control.addressed_to == 'JBL' else 'HomeBiogas',
        'customer_name': display_name(case.customer_name),
        'customer_phone': case.customer_phone,
        'secondary_phone': case.secondary_phone,
        'customer_id': case.customer_id,
        'county': case.county,
        'constituency': case.sub_county,
        'village': case.village,
        'branch': case.branch_region,
        'category': control.category.label if control.category_id else case.complaint_category,
        'description': case.complaint_description,
        'status': public_status,
        'stored_status': case.complaint_status or 'Open',
        'needs_details': case.complaint_status == 'Review Needed',
        'reported_at': format_datetime(case.timestamp),
        'recorded_at': format_datetime(case.created_at),
        'reported_at_iso': timezone.localtime(reported_at).isoformat(),
        'recorded_at_iso': timezone.localtime(case.created_at).isoformat(),
        'days_open': age_days,
        'age_label': age_label,
        'actioned_at': format_datetime(getattr(case, 'queue_actioned_at', None)) if resolved else '',
        'source_attribution': source,
        'risk_level': case.risk_level,
        'priority': control.priority,
        'sla': sla_payload(control, case),
        'revision': control.revision,
        'customer_match_status': control.customer_match_status,
        'comment_count': (case.comment_count if hasattr(case, 'comment_count') else
                          case.case_updates.filter(source__in=COMMENT_SOURCES).count()),
        'hb_comment_count': (case.hb_comment_count if hasattr(case, 'hb_comment_count') else
                             case.case_updates.filter(source='mini_app_comment').count()),
        'sync_status': control.sync_status,
        'sync_error': control.sync_error,
    }


def serialize_update(update: CaseUpdate) -> dict[str, Any]:
    return {
        'evidence': [serialize_evidence(e) for e in update.evidence.all()],
        'id': str(update.pk),
        'old_status': update.old_status,
        'status': update.new_status,
        'note': update.resolution_text,
        'updated_by': display_name(update.updated_by),
        'created_at': format_datetime(update.created_at),
        'gps_link': update.gps_link,
        'action': ('verification_commented' if update.source == 'mini_app_verification_comment' else 'commented' if update.source == 'mini_app_comment' else
                   'staff_commented' if update.source == 'browser_staff_comment' else ''),
    }


def complaint_actor_affiliation(actor: ComplaintCaseActor, update: CaseUpdate) -> str:
    """Capture the role used for this action, not a later live grant."""
    from core.services.complaint_routing import addressed_team
    roles = set(actor.roles or (actor.role,))
    receiver = addressed_team(update.parsed_message)
    if update.source == 'browser_staff_comment':
        return 'HB' if 'HB_STAFF' in roles else 'IT' if 'IT' in roles else 'JBL'
    if update.source == 'mini_app_verification_comment':
        team = 'JBL' if receiver == 'HB' else 'HB'
    elif update.source == 'mini_app_comment':
        team = receiver
    elif update.new_status == 'Reopened':
        team = 'JBL' if receiver == 'HB' else 'HB'
    elif update.source == 'mini_app' and update.old_status == 'Actioned':
        team = 'JBL' if receiver == 'HB' else 'HB'
    elif update.new_status in ('Closed', 'Actioned'):
        team = receiver
    else:
        return 'HB' if actor.role == 'HB_STAFF' else 'JBL' if roles & {'OFFICER', 'MANAGER'} else ''
    if (team == 'HB' and 'HB_STAFF' in roles) or (team == 'JBL' and roles & {'OFFICER', 'MANAGER'}):
        return team
    return ''


def complaint_display_changes(changes, locations, categories):
    """Human labels for the read projection; immutable recorded values stay intact."""
    fields = {change['field'] for change in changes}
    location_fields = {'county_code': ('county', 'county'),
                       'sub_county_code': ('sub_county', 'sub_county'),
                       'branch_code': ('branch', 'branch')}
    result = []
    for change in changes:
        field = change['field']
        if field == 'priority':
            continue
        item = dict(change)
        if field in location_fields:
            kind, text_field = location_fields[field]
            if text_field in fields:
                continue  # One county change, not its name AND its storage code.
            for side in ('old', 'new'):
                value = change.get(f'{side}_value')
                if value:
                    item[f'{side}_display'] = locations.get((kind, value), f'Unknown {kind.replace("_", "-")}')
        elif field == 'category_key':
            for side in ('old', 'new'):
                value = change.get(f'{side}_value')
                if value:
                    item[f'{side}_display'] = categories.get(value, 'Unknown category')
        result.append(item)
    return result


def complaint_history(case: ParsedMessage, updates=None, *, include_legacy_resolution=True) -> list[dict[str, Any]]:
    """One read-only history with immutable affiliation and legacy evidence."""
    from core.models import ComplianceAuditEvent

    updates = list(updates if updates is not None else case.case_updates.prefetch_related('evidence').order_by('-created_at', '-pk'))
    events = ComplianceAuditEvent.objects.filter(
        workflow='complaint_cases', source_model='CaseUpdate',
        source_event_id__in=[str(update.pk) for update in updates],
    ).values_list('source_event_id', 'metadata')
    metadata = dict(events)
    from core.services.activity_changes import FIELD_LABELS, recorded_changes
    # customer_id in this snapshot is a global identity UUID, not an ID-card number.
    history_labels = {key: label for key, label in FIELD_LABELS.items() if key != 'customer_id'}
    # Match by immutable request key, never by approximate timestamps or live state.
    recorded = {event.request_id: event for event in ComplaintCaseEvent.objects.filter(
        case__parsed_message=case, request_id__in=[update.client_request_id for update in updates if update.client_request_id])}
    rows = []
    for update in updates:
        row = serialize_update(update)
        event = recorded.get(update.client_request_id) if update.client_request_id else None
        if event:
            row['updated_by'] = row['updated_by'] or display_name(event.actor_label)
            row['action'] = event.action
            row['action_group'] = str(event.pk)
        elif not row['action']:
            row['action'] = ('created' if not update.old_status else
                             'resolved' if update.new_status == 'Closed' else
                             'reopened' if update.new_status == 'Reopened' else 'updated')
        labels = history_labels
        if event and event.action == 'fields_corrected':
            labels = {**history_labels, 'customer_id':'National ID', 'sub_county':'Constituency', 'village':'Village / Landmark',
                'branch_region':'Branch', 'complaint_category':'Complaint type',
                'complaint_description':'Description', 'timestamp':'Reported at', 'date_resolved':'Closed at'}
        row['changes'] = recorded_changes(event.before_values, event.after_values, labels=labels) if event else recorded_changes(
            {'status': update.old_status} if update.old_status else {}, {'status': update.new_status})
        evidence = metadata.get(str(update.pk), {})
        if 'actor_affiliation' in evidence:
            affiliation = evidence['actor_affiliation']
        elif evidence.get('actor_role') == 'HB_STAFF':
            affiliation = 'HB'
        elif evidence.get('actor_role') in {'OFFICER', 'MANAGER'}:
            affiliation = 'JBL'
        else:
            affiliation = ''
        row['actor_affiliation'] = affiliation if affiliation in {'HB', 'JBL'} else ''
        rows.append(row)
    if include_legacy_resolution and case.source == 'complaint_legacy':
        from complaint_legacy.services import historical_notes
        imported = case.complaint_legacy_rows.filter(committed_at__isnull=False).order_by('committed_at', 'pk').first()
        if imported:
            event = ComplaintCaseEvent.objects.filter(case__parsed_message=case, action='legacy_imported').order_by('created_at', 'pk').first()
            notes = [f'Historical source snapshot. Reported date: {imported.values.get("date_reported", "")}. Historical authors and unknown closure dates were not inferred.',
                     imported.values.get('resolution_details', '')]
            sections = [{'label': 'Resolution', 'text': notes[1]}] if notes[1] else []
            notes.extend(historical_notes(case, field, sections=sections) for field in ('resolution_comments', 'jbl_verification_comments', 'resolution_history'))
            rows.append({'id': f'legacy-import:{case.pk}', 'action': 'legacy_imported', 'legacy_sections': sections, 'status': imported.proposal['fields']['status'],
                         'note': '\n\n'.join(filter(None, notes)), 'updated_by': display_name(event.actor_label) if event else '',
                         'created_at': format_datetime(imported.committed_at), 'actor_affiliation': ''})
    elif include_legacy_resolution and case.source != 'complaint_mini_app' and case.date_resolved and case.resolution_details and not any(update.new_status == 'Closed' and update.source not in ('mini_app_comment', 'mini_app_verification_comment', 'browser_staff_comment', 'mini_app_correction') for update in updates):
        # Some imported complaints predate CaseUpdate; do not lose their note.
        rows.append({'id': f'legacy-resolution:{case.pk}', 'action': 'legacy_resolution', 'status': case.complaint_status,
                     'note': case.resolution_details, 'updated_by': '',
                     'created_at': format_datetime(case.date_resolved), 'actor_affiliation': ''})
    codes = {change.get(f'{side}_value') for row in rows for change in row.get('changes', [])
             if change['field'] in {'county_code', 'sub_county_code', 'branch_code'}
             for side in ('old', 'new') if change.get(f'{side}_value')}
    category_keys = {change.get(f'{side}_value') for row in rows for change in row.get('changes', [])
                     if change['field'] == 'category_key'
                     for side in ('old', 'new') if change.get(f'{side}_value')}
    locations = {(kind, code): name for kind, code, name in
                 OperationalLocation.objects.filter(code__in=codes).values_list('location_type', 'code', 'name')} if codes else {}
    categories = dict(ComplaintCategory.objects.filter(key__in=category_keys).values_list('key', 'label')) if category_keys else {}
    for row in rows:
        row['display_changes'] = complaint_display_changes(row.get('changes', []), locations, categories)
    return rows


def serialize_evidence(evidence: ComplaintCaseEvidence) -> dict[str, Any]:
    previewable = (
        evidence.upload_status == 'success'
        and bool(evidence.drive_file_id)
        and evidence.mime_type in {'image/jpeg', 'image/png', 'image/webp', 'application/pdf'}
    )
    return {
        'id': str(evidence.id),
        'name': evidence.storage_filename or evidence.original_filename,
        'mime_type': evidence.mime_type,
        'preview_url': f'/api/complaints/evidence/{evidence.id}/open/' if previewable else '',
        'previewable': previewable,
        'status': evidence.upload_status,
        'created_at': format_datetime(evidence.created_at),
        'created_at_iso': evidence.created_at.isoformat(),
        'uploaded_by': evidence.uploaded_by,
        'size': evidence.size,
    }


def location_for_case(case: ParsedMessage) -> dict[str, str]:
    update = case.case_updates.exclude(latitude__isnull=True).exclude(longitude__isnull=True).first()
    if update:
        latitude, longitude = update.latitude, update.longitude
        return {'latitude': str(latitude), 'longitude': str(longitude), 'url': google_maps_url(latitude, longitude)}
    latitude, longitude = coordinates_from_link(case.gps_link)
    return {'latitude': latitude, 'longitude': longitude, 'url': case.gps_link or google_maps_url(latitude, longitude)}


def coordinates_from_link(link: str) -> tuple[str, str]:
    text = str(link or '')
    match = re.search(r'@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)', text)
    if not match:
        params = parse_qs(urlparse(text).query)
        query = (params.get('q') or params.get('query') or [''])[0]
        match = re.match(r'(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)', query)
    return (match.group(1), match.group(2)) if match else ('', '')


def google_maps_url(latitude, longitude) -> str:
    if latitude in (None, '') or longitude in (None, ''):
        return ''
    return f'https://www.google.com/maps/search/?{urlencode({"api": "1", "query": f"{latitude},{longitude}"})}'


def format_datetime(value) -> str:
    return timezone.localtime(value).strftime('%d/%m/%Y %H:%M') if value else ''


def _case_queryset(group_id: str, actor: ComplaintCaseActor | None = None):
    cases = ParsedMessage.objects.filter(group_id=str(group_id)).select_related(
        'complaint_control__category', 'complaint_control__branch_ref',
        'complaint_control__county_ref', 'complaint_control__sub_county_ref',
        'complaint_control__customer', 'complaint_control__assigned_to',
        'complaint_import_item__batch',
    ).defer('complaint_import_item__normalized_entry_snapshot',
            'complaint_import_item__batch__analysis_snapshot').order_by('-timestamp', '-pk')
    # Complaint work is deliberately shared across branches inside one
    # configured Telegram group. The group filter above remains the hard
    # tenant boundary; branch-scoped AccessGrants do not hide group cases.
    return cases


def _case_for_group(group_id: str, case_id: str, actor: ComplaintCaseActor | None = None, *, prefetch_updates=True) -> ParsedMessage:
    related = ('case_updates', 'complaint_evidence') if prefetch_updates else ('complaint_evidence',)
    case = _case_queryset(group_id, actor=actor).prefetch_related(*related).filter(message_id=str(case_id)).first()
    if not case:
        raise ComplaintCaseError('Complaint case was not found in this group.')
    return case


def _filter_status(cases, status: str):
    if status in STATUS_VALUES:
        return cases.filter(complaint_status=status)
    if status == 'active':
        return cases.filter(Q(complaint_status__in=ACTIVE_STATUSES) | Q(complaint_status=''))
    if status == 'closed':
        return cases.filter(complaint_status='Closed')
    if status == 'reopened':
        return cases.filter(complaint_status='Reopened')
    if status in ('acknowledged', 'actioned'):
        return cases.filter(complaint_status=status.title())
    if status == 'open':
        return cases.exclude(complaint_status__in=['Closed', 'Reopened', 'Acknowledged', 'Actioned'])
    if status == 'resolved':
        return cases.filter(complaint_status='Closed')
    if status == 'pending':
        return cases.exclude(complaint_status='Closed')
    if status == 'needs_details':
        return cases.filter(complaint_status='Review Needed')
    return cases


def _filter_branch(cases, branch: str):
    text = str(branch or '').strip()
    return cases.filter(branch_region=text) if text else cases


def _filter_query(cases, query: str):
    text = str(query or '').strip()
    if not text:
        return cases
    return cases.filter(
        Q(message_id__icontains=text)
        | Q(complaint_control__reference_number__icontains=text)
        | Q(customer_name__icontains=text)
        | Q(customer_phone__icontains=text)
        | Q(customer_id__icontains=text)
        | Q(branch_region__icontains=text)
        | Q(complaint_description__icontains=text)
    )


def _telegram_user(auth_payload: dict) -> dict:
    raw_user = (auth_payload or {}).get('user', '')
    try:
        return json.loads(raw_user) if raw_user else {}
    except json.JSONDecodeError:
        return {}


def create_complaint_launcher_start_param(group_id: str, case_id='') -> str:
    payload = json.dumps({'group_id': str(group_id), 'launcher': 'jbl_apps', **({'case_id': str(case_id)} if case_id else {})}, separators=(',', ':'))
    return base64.urlsafe_b64encode(payload.encode('utf-8')).decode('ascii').rstrip('=')


def decode_complaint_start_param(start_param: str) -> dict[str, str]:
    value = str(start_param or '').strip()
    if not value:
        return {}
    try:
        decoded = base64.urlsafe_b64decode(value + ('=' * (-len(value) % 4))).decode('utf-8')
        payload = json.loads(decoded)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return {'group_id': str(payload.get('group_id') or ''), **({'case_id': str(payload['case_id'])} if payload.get('case_id') else {})} if isinstance(payload, dict) else {}


def build_complaint_cases_launcher_url(group_id: str, case_id='') -> str:
    bot_username = str(getattr(settings, 'TELEGRAM_BOT_USERNAME', '') or '').strip().lstrip('@')
    short_name = str(getattr(settings, 'COMPLAINT_CASES_MINI_APP_SHORT_NAME', '') or '').strip().strip('/')
    if bot_username and short_name:
        return f'https://t.me/{bot_username}/{short_name}?startapp={create_complaint_launcher_start_param(group_id, case_id)}'
    base_url = str(getattr(settings, 'APP_BASE_URL', '') or '').rstrip('/')
    query = urlencode({'group_id': str(group_id), **({'case_id': str(case_id)} if case_id else {})})
    return f'{base_url}/complaints/?{query}' if base_url else ''
