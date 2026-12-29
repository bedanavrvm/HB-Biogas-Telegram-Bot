"""Canonical Telegram authentication and User access resolution."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction


TELEGRAM_AUTH_MAX_AGE_LIMIT_SECONDS = 86400
TELEGRAM_AUTH_FUTURE_TOLERANCE_SECONDS = 0


class TelegramAuthenticationError(ValueError):
    pass


@dataclass(frozen=True)
class TelegramIdentity:
    telegram_id: str
    username: str
    first_name: str
    last_name: str
    payload: dict


def identity_from_user_payload(user_payload: dict) -> TelegramIdentity:
    return TelegramIdentity(
        telegram_id=str(user_payload.get('id') or '').strip(),
        username=str(user_payload.get('username') or '').strip().lstrip('@'),
        first_name=str(user_payload.get('first_name') or '').strip(),
        last_name=str(user_payload.get('last_name') or '').strip(),
        payload=user_payload,
    )


def validate_telegram_init_data(
    init_data: str, *, bot_token: str | None = None, max_age_seconds: int | None = None,
) -> tuple[dict, TelegramIdentity]:
    """Validate Telegram initData once, including signature and freshness."""
    token = str(
        bot_token if bot_token is not None else getattr(settings, 'TELEGRAM_BOT_TOKEN', '')
    ).strip()
    if not token:
        raise TelegramAuthenticationError('Telegram bot authentication is not configured.')
    if not init_data:
        raise TelegramAuthenticationError('Telegram Mini App authentication data is missing.')
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = pairs.pop('hash', '')
    if not received_hash:
        raise TelegramAuthenticationError('Telegram Mini App hash is missing.')
    data_check_string = '\n'.join(f'{key}={value}' for key, value in sorted(pairs.items()))
    secret_key = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated_hash, received_hash):
        raise TelegramAuthenticationError('Telegram Mini App authentication failed.')
    configured_max_age = (
        max_age_seconds
        if max_age_seconds is not None
        else getattr(settings, 'TELEGRAM_AUTH_MAX_AGE_SECONDS', 86400)
    )
    try:
        max_age = int(configured_max_age)
    except (TypeError, ValueError) as exc:
        raise TelegramAuthenticationError(
            'Telegram Mini App authentication age is not configured safely.'
        ) from exc
    if max_age <= 0 or max_age > TELEGRAM_AUTH_MAX_AGE_LIMIT_SECONDS:
        raise TelegramAuthenticationError(
            f'Telegram Mini App authentication age must be between 1 and '
            f'{TELEGRAM_AUTH_MAX_AGE_LIMIT_SECONDS} seconds.'
        )
    try:
        auth_date = int(pairs.get('auth_date') or '')
    except (TypeError, ValueError) as exc:
        raise TelegramAuthenticationError('Telegram Mini App auth_date is invalid.') from exc
    now = time.time()
    if auth_date > now + TELEGRAM_AUTH_FUTURE_TOLERANCE_SECONDS:
        raise TelegramAuthenticationError('Telegram Mini App auth_date is in the future.')
    if auth_date <= 0 or now - auth_date > max_age:
        raise TelegramAuthenticationError('Telegram Mini App authentication expired.')
    try:
        user_payload = json.loads(pairs.get('user') or '')
    except (TypeError, ValueError) as exc:
        raise TelegramAuthenticationError('Telegram Mini App user data is malformed.') from exc
    if not isinstance(user_payload, dict):
        raise TelegramAuthenticationError('Telegram Mini App user data is malformed.')
    telegram_id = str(user_payload.get('id') or '').strip()
    if not telegram_id:
        raise TelegramAuthenticationError('Telegram Mini App user ID is missing.')
    identity = identity_from_user_payload(user_payload)
    from core.services.channel_context import bind_verified_channel
    bind_verified_channel('telegram', 'telegram_init_data')
    return pairs, identity


def resolve_user_by_telegram_id(telegram_id: str):
    """Resolve the canonical active User by immutable Telegram ID."""
    from core.models import UserProfile
    profile = UserProfile.objects.select_related('user').filter(telegram_id=str(telegram_id)).first()
    return profile.user if profile and profile.user.is_active else None


@transaction.atomic
def resolve_or_bind_telegram_user(identity: TelegramIdentity, *, activation_code: str = ''):
    """Resolve by immutable ID, or bind an enrolled user with activation proof.

    Legacy enrolled profiles without an activation challenge retain their
    existing username-matched binding path.  Newly onboarded staff receive a
    challenge and therefore cannot bind until the single-use code is supplied.
    """
    from core.models import UserProfile
    user = resolve_user_by_telegram_id(identity.telegram_id)
    if user:
        return user
    if not identity.username:
        return None
    profile = UserProfile.objects.select_for_update().select_related('user').filter(
        telegram_id='', telegram_username__iexact=identity.username,
    ).first()
    if not profile or not profile.user.is_active:
        return None
    if UserProfile.objects.filter(telegram_id=identity.telegram_id).exclude(pk=profile.pk).exists():
        return None
    activation_required = bool((profile.telegram_metadata or {}).get('activation_required'))
    if activation_required or profile.user.telegram_staff_activations.exists():
        from core.services.staff_lifecycle import consume_telegram_activation

        if not consume_telegram_activation(user=profile.user, code=activation_code):
            return None
    profile.telegram_id = identity.telegram_id
    profile.telegram_username = identity.username
    profile.telegram_metadata = {
        **(profile.telegram_metadata or {}),
        'first_name': identity.first_name,
        'last_name': identity.last_name,
        'bound_from_signed_init_data': True,
        'activation_required': False,
    }
    profile.save(update_fields=['telegram_id', 'telegram_username', 'telegram_metadata', 'updated_at'])
    bound_user = profile.user
    if bound_user.is_superuser:
        from core.services.compliance_audit import record_event
        telegram_digest = hashlib.sha256(identity.telegram_id.encode()).hexdigest()
        record_event(
            workflow='access_control', action='superuser.telegram_identity_bound',
            category='authentication', subject_type='user', subject_id=str(bound_user.pk),
            actor=bound_user, authority_user=bound_user,
            request_id=f'superuser-telegram-binding:{bound_user.pk}:{telegram_digest[:16]}',
            source_model='UserProfile', source_event_id=f'{profile.pk}:{telegram_digest[:16]}',
            deduplication_key=f'superuser-telegram-binding:{bound_user.pk}:{telegram_digest}',
            metadata={'telegram_id_sha256': telegram_digest}, sensitive=True,
        )
    return profile.user


def user_access(user, workflow: str, *, group_configuration=None) -> dict:
    """Return canonical Mini App roles and scopes from active AccessGrants.

    Django Groups remain available for Django Admin permission bundles and
    never grant Mini App access. Active AccessGrants are the normal authority
    path. An active Django Superuser is the explicitly approved technical
    break-glass exception and receives every code-owned role without branch or
    product limits; callers still receive the real actor identity for audit.
    """
    from core.models import AccessGrant, EmergencyAccessGrant
    from django.utils import timezone
    from core.services.access_policies import WORKFLOW_ROLES, canonical_access_role
    if not user or not user.is_active:
        return {'authorized': False, 'roles': [], 'branches': [], 'products': [], 'grants': []}
    if user.is_superuser:
        return {
            'authorized': True,
            'roles': [role for role, _label in WORKFLOW_ROLES.get(workflow, ())],
            'branches': [],
            'products': [],
            'grants': [],
            'emergency_grants': [],
            'technical_override': True,
        }
    grants = AccessGrant.objects.filter(user=user, workflow=workflow, active=True)
    database_group = database_group_configuration(group_configuration)
    if group_configuration is not None:
        if database_group is None:
            grants = grants.filter(group_configuration__isnull=True)
        else:
            # SQL ``IN (NULL, value)`` never matches NULL.  Global grants use
            # a NULL group scope and must explicitly remain eligible for every
            # compatible configured group.
            from django.db.models import Q
            grants = grants.filter(
                Q(group_configuration__isnull=True)
                | Q(group_configuration=database_group)
            )
    grants = list(grants.select_related('group_configuration'))
    emergency_grants = EmergencyAccessGrant.objects.filter(
        user=user, workflow=workflow, revoked_at__isnull=True, expires_at__gt=timezone.now(),
    )
    if group_configuration is not None:
        if database_group is None:
            emergency_grants = emergency_grants.filter(group_configuration__isnull=True)
        else:
            from django.db.models import Q
            emergency_grants = emergency_grants.filter(
                Q(group_configuration__isnull=True)
                | Q(group_configuration=database_group)
            )
    emergency_grants = list(emergency_grants.select_related('group_configuration'))
    if workflow == 'jawabu_portal':
        from portal_reminders.teams import officer_scopes
        grants = officer_scopes(grants, database_group)
        emergency_grants = officer_scopes(emergency_grants, database_group)
    grant_roles = {
        canonical_access_role(workflow, grant.role)
        for grant in [*grants, *emergency_grants]
        if grant.role
    }
    roles = grant_roles
    return {
        'authorized': bool(grants or emergency_grants),
        'roles': sorted(roles),
        'branches': sorted({grant.branch for grant in [*grants, *emergency_grants] if grant.branch}),
        'products': sorted({grant.product for grant in [*grants, *emergency_grants] if grant.product}),
        'grants': [*grants, *emergency_grants],
        'emergency_grants': emergency_grants,
    }


def database_group_configuration(group_configuration):
    """Resolve runtime GroupConfig values to their database configuration row."""
    if group_configuration is None:
        return None
    from core.models import GroupSheetConfiguration
    if isinstance(group_configuration, GroupSheetConfiguration):
        return group_configuration
    group_id = str(getattr(group_configuration, 'group_id', '') or '').strip()
    if not group_id:
        return None
    return GroupSheetConfiguration.objects.filter(group_id=group_id).first()


def username_for_telegram_id(telegram_id: str) -> str:
    return f'tg_{telegram_id}'
