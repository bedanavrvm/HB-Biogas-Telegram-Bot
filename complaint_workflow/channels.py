"""Complaints-only delivery choices and staff contact checks."""
import re

from django.conf import settings
from django.db import transaction
from django.utils.crypto import salted_hmac

from core.models import ComplianceAuditEvent, GroupSheetConfiguration
from core.services.compliance_audit import record_event
from core.services.complaint_cases import ComplaintCaseError
from core.services.identifiers import normalize_kenyan_phone
from report_delivery.models import ApprovedRecipient
from report_delivery.services import can_manage
from .models import ReminderPolicy, WhatsAppConsent


def availability():
    telegram = bool(settings.TELEGRAM_BOT_TOKEN)
    return {
        'group': telegram,
        'dm': telegram,
        'email': bool(settings.RESEND_API_KEY and settings.COMPLAINT_REMINDER_EMAIL_FROM),
        'whatsapp': bool(settings.COMPLAINT_WA_TOKEN and settings.COMPLAINT_WA_PHONE_ID.isdigit()
                         and re.fullmatch(r'v[0-9]+\.[0-9]+', settings.COMPLAINT_WA_VERSION)
                         and settings.COMPLAINT_WA_TEMPLATE and settings.COMPLAINT_WA_LANGUAGE
                         and settings.TELEGRAM_BOT_USERNAME and settings.COMPLAINT_CASES_MINI_APP_SHORT_NAME),
    }


def enabled(group_id):
    policy = ReminderPolicy.objects.filter(group__group_id=group_id).values_list('channels', flat=True).first()
    return ['group'] if policy is None else policy


def phone(user):
    return normalize_kenyan_phone(getattr(getattr(user, 'staff_profile', None), 'phone_number', ''))


def digest(number):
    return salted_hmac('complaints.whatsapp', number, algorithm='sha256').hexdigest()


def opted_in(group_id, user, number):
    return bool(number and WhatsAppConsent.objects.filter(group__group_id=group_id, user=user,
                                                          phone_digest=digest(number)).exists())


def approved_email(group, user, branch):
    if not user.email:
        return ''
    approvals = ApprovedRecipient.objects.filter(group_configuration=group, workflow='complaint_cases',
        email__iexact=user.email, active=True, suppressed=False, product='').select_related('authorized_by')
    for approval in approvals:
        if (not approval.branch or approval.branch.casefold() == branch.casefold()) and can_manage(
                approval.authorized_by, approval):
            return approval.email
    return ''


def options(group, actor, admin):
    channels = enabled(group.group_id)
    ready = availability()
    data = {'channels': channels, 'available': ready} if admin else {}
    if 'dm' in channels and ready['dm']:
        data['connect_dm'] = True
    number = phone(actor.user)
    consent = opted_in(group.group_id, actor.user, number)
    if consent or ('whatsapp' in channels and ready['whatsapp']):
        data['whatsapp'] = {'ending': number[-4:], 'consent': consent}
    return data


@transaction.atomic
def configure(group, actor, data):
    from .services import permitted
    request_id = str(data.get('client_request_id') or '').strip()
    if not request_id or len(request_id) > 128:
        raise ComplaintCaseError('A valid request ID is required.')
    row = GroupSheetConfiguration.objects.select_for_update().get(group_id=group.group_id)
    key = f'complaint-alerts:{row.pk}:{actor.user.pk}:{request_id}'
    if ComplianceAuditEvent.objects.filter(deduplication_key=key).exists():
        return
    if 'channels' in data:
        if not permitted(group, actor, 'IT'):
            raise ComplaintCaseError('Only Complaints IT can change channels.')
        chosen = data['channels']
        ready = availability()
        if not isinstance(chosen, list) or any(not isinstance(c, str) or c not in ready for c in chosen):
            raise ComplaintCaseError('Invalid reminder channels.')
        old = enabled(group.group_id)
        if old != data.get('previous_channels'):
            raise ComplaintCaseError('Channels changed. Refresh settings.')
        if any(not ready[c] and c not in old for c in chosen):
            raise ComplaintCaseError('Configure the provider first.')
        new = [c for c in ready if c in chosen]
        ReminderPolicy.objects.update_or_create(group=row, defaults={'channels': new})
        field = 'channels'
    else:
        new = data.get('whatsapp_consent')
        number = phone(actor.user)
        if type(new) is not bool or (new and (not number or data.get('ending') != number[-4:]
                or 'whatsapp' not in enabled(group.group_id) or not availability()['whatsapp'])):
            raise ComplaintCaseError('Check your staff mobile number and WhatsApp settings.')
        old = opted_in(group.group_id, actor.user, number)
        if new:
            WhatsAppConsent.objects.update_or_create(group=row, user=actor.user,
                                                     defaults={'phone_digest': digest(number)})
        else:
            WhatsAppConsent.objects.filter(group=row, user=actor.user).delete()
        field = 'whatsapp_consent'
    record_event(workflow='complaint_cases', action=f'complaint.{field}.updated', actor=actor.user,
        subject_type='group', subject_id=str(row.pk), source_model='GroupSheetConfiguration',
        source_event_id=request_id, deduplication_key=key, before_values={field: old}, after_values={field: new})
