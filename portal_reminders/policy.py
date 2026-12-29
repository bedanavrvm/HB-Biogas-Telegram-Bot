"""Portal routes do not confer case access."""
import re

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.crypto import salted_hmac

from complaint_workflow.channels import phone
from core.models import GroupSheetConfiguration
from core.services.compliance_audit import record_event
from core.services.portal_permissions import portal_access_decision
from core.services.presentation import display_name
from core.services.telegram_identity import user_access
from .models import Preference

STAGES = {
    'jbl_visit': 'JBL visit', 'revisit': 'Rescheduled visit', 'credit': 'Credit decision',
    'final_review': 'Final decision', 'order': 'Order preparation', 'signed_order': 'Signed order',
    'installation': 'Installation', 'commissioning': 'Commissioning',
    'payment_review': 'Payment review', 'signed_payment': 'Signed payment',
}
CHANNELS = ('group', 'dm', 'email', 'whatsapp')
DEFAULT = dict(version=0, scheduled=False, time='09:00', channels=[], routes=[],
               warning_minutes=0, manager_minutes=0, finance_minutes=1440)


def groups():
    for group in GroupSheetConfiguration.objects.filter(enabled=True).order_by('pk'):
        workflow = group.workflow or {}
        if workflow.get('type') in ('jawabu', 'jawabu_homebiogas') or workflow.get('master_sync_enabled'):
            yield group


def manages(user, group):
    access = user_access(user, 'jawabu_portal', group_configuration=group)
    return user.is_superuser or any(g.role == 'IT' and not g.branch and not g.product
        and g.group_configuration_id in (None, group.pk) for g in access['grants'])


def policy(group):
    return {**DEFAULT, **((group.workflow or {}).get('portal_reminders') or {})}


def people(group, ids=None):
    users = get_user_model().objects.filter(is_active=True, access_grants__workflow='jawabu_portal',
        access_grants__active=True).select_related('staff_profile', 'portal_alerts').distinct()
    if ids is not None:
        users = users.filter(pk__in=ids)
    result = {}
    for user in users:
        access = user_access(user, 'jawabu_portal', group_configuration=group)
        if access['authorized'] and portal_access_decision(user, 'portal.case.read', access=access,
                group_configuration=group, enforce_group_scope=True).allowed:
            result[str(user.pk)] = (user, access)
    return result


def name(user):
    return display_name(user.get_full_name() or user.get_username())


def consent(user):
    number = phone(user)
    return salted_hmac('portal.whatsapp', number, algorithm='sha256').hexdigest() if number else ''


def preferences(user):
    pref = getattr(user, 'portal_alerts', None)
    channels = list(pref.channels) if pref else ['dm', 'email']
    if 'whatsapp' in channels and (not pref.consent or pref.consent != consent(user)):
        channels.remove('whatsapp')
    return channels


def validate_channels(data, allowed):
    if not isinstance(data, list) or any(x not in allowed for x in data):
        raise ValueError('Choose valid channels.')
    return sorted(set(data))


def save_preferences(user, data):
    channels = validate_channels(data, CHANNELS[1:])
    token = consent(user) if 'whatsapp' in channels else ''
    if 'whatsapp' in channels and not token:
        raise ValueError('Add your mobile number before enabling WhatsApp.')
    user.portal_alerts, _ = Preference.objects.update_or_create(user=user, defaults=dict(channels=channels, consent=token))


@transaction.atomic
def save(group, actor, data):
    locked = GroupSheetConfiguration.objects.select_for_update().get(pk=group.pk, enabled=True)
    before = policy(locked)
    if data.get('version') != before['version']:
        raise ValueError('Settings changed. Reopen Settings before saving.')
    updated = dict(version=before['version'] + 1, scheduled=data.get('scheduled') is True,
                   channels=validate_channels(data.get('channels'), CHANNELS), routes=[])
    if updated['scheduled'] and not updated['channels']:
        raise ValueError('Select a reminder channel.')
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(data.get('time'))):
        raise ValueError('Enter Nairobi time as HH:mm.')
    updated['time'] = data['time']
    for key in ('manager_minutes', 'warning_minutes', 'finance_minutes'):
        value = data.get(key)
        if type(value) is not int or not int(key == 'finance_minutes') <= value <= 525600:
            raise ValueError('Check the reminder thresholds in minutes.')
        updated[key] = value
    staff = people(locked)
    seen = set()
    routes = data.get('routes')
    if not isinstance(routes, list):
        raise ValueError('Check the team assignments.')
    for route in routes:
        if not isinstance(route, dict) or route.get('stage') not in STAGES:
            raise ValueError('Select a responsibility.')
        branch = str(route.get('branch') or '').strip()
        key = (route['stage'], branch.casefold())
        if key in seen or len(branch) > 128:
            raise ValueError('Use one route per branch and responsibility.')
        seen.add(key)
        primary, manager = str(route.get('primary', '')), str(route.get('manager', ''))
        if primary not in staff or (manager and manager not in staff):
            raise ValueError('Choose active Portal staff with case access.')
        updated['routes'].append(dict(branch=branch, stage=key[0], primary=primary, manager=manager))
    locked.workflow = {**locked.workflow, 'portal_reminders': updated}
    locked.save(update_fields=['workflow', 'updated_at'])
    record_event(deduplication_key=f"portal.reminders:{group.pk}:{updated['version']}", workflow='portal', action='portal.reminders.updated', category='configuration',
                 origin='human', subject_type='group_sheet_configuration', subject_id=str(group.pk),
                 actor=actor, actor_label=name(actor), before_values=before, after_values=updated, sensitive=True)
    return updated
