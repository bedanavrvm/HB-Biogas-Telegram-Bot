"""Claim a complaint at most once per Nairobi day before contacting Telegram."""
from collections import defaultdict
from datetime import timedelta
from html import escape
import time
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from core.services.complaint_cases import build_complaint_cases_launcher_url, public_case_status
from .models import BranchTeam, CaseWorkflow, Reminder
from .services import eligible


def due(now, *, manual=False):
    local = now.astimezone(ZoneInfo('Africa/Nairobi'))
    receipts = Reminder.objects.filter(workflow_id=OuterRef('pk'))
    blocked = receipts.filter(day=local.date()).exclude(state='retry', attempts__lt=4,
        attempted_at__lte=now - timedelta(minutes=5))
    rows = CaseWorkflow.objects.filter(control__addressed_to='HB', control__sla_due_at__lte=now, version=2,
        control__parsed_message__complaint_status__in=['Open', 'Acknowledged', 'Actioned']).exclude(Exists(blocked))
    if not manual and local.hour < 9:
        rows = rows.exclude(Exists(receipts.filter(day__lt=local.date())))
    return rows.order_by('control__sla_due_at', 'pk')


def destination(flow):
    control = flow.control
    branch = control.branch_ref or flow.routing_branch
    if not branch or not branch.active or not control.assigned_to_id:
        return
    team = BranchTeam.objects.select_related('group', 'manager__staff_profile').filter(
        group__group_id=control.parsed_message.group_id, group__enabled=True,
        branch=branch, officers=control.assigned_to_id, manager__isnull=False).first()
    if not team or (team.group.workflow or {}).get('type', 'case') != 'case':
        return
    recipients = []
    for person, role in [(control.assigned_to, 'OFFICER'), (team.manager, 'MANAGER')]:
        telegram_id = str(getattr(getattr(person, 'staff_profile', None), 'telegram_id', '') or '')
        if not telegram_id.isdigit() or not eligible(team.group, role, branch.name).filter(user=person).exists():
            return
        label = escape((person.get_full_name() or person.get_username()).upper()[:48])
        recipients.append(f'<a href="tg://user?id={telegram_id}">{label}</a>')
    return (team.group.group_id, *recipients)


def send(group_id, body):
    response = requests.post(f'https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage',
        json={'chat_id': group_id, 'text': body, 'parse_mode': 'HTML', 'disable_web_page_preview': True},
        timeout=(3, 7))
    response.raise_for_status()
    return str(response.json()['result']['message_id'])


def dispatch(*, seconds=15, now=None, preview=False, manual_group=None):
    now = now or timezone.now()
    day = now.astimezone(ZoneInfo('Africa/Nairobi')).date()
    deadline = time.monotonic() + seconds
    counts = defaultdict(int)
    batches = defaultdict(list)
    stale = Reminder.objects.filter(state='sending', attempted_at__lt=now-timedelta(minutes=10))
    rows = due(now, manual=manual_group is not None).select_related('control__parsed_message', 'control__branch_ref',
        'control__assigned_to__staff_profile', 'routing_branch')
    if manual_group is not None:
        rows = rows.filter(control__parsed_message__group_id=manual_group)
        stale = stale.filter(workflow__control__parsed_message__group_id=manual_group)
    if not preview:
        stale.update(state='uncertain')
    routes = {}
    for flow in rows.iterator():
        if not preview and time.monotonic() >= deadline:
            break
        control = flow.control
        key = (control.parsed_message.group_id, control.branch_ref_id or flow.routing_branch_id, control.assigned_to_id)
        if key not in routes:
            routes[key] = destination(flow)
        target = routes[key]
        if not target:
            counts['missing_routing'] += 1
            continue
        counts['ready'] += 1
        batches[target].append(flow.pk)
    if preview or not batches:
        return dict(counts)
    if not getattr(settings, 'TELEGRAM_BOT_TOKEN', ''):
        raise RuntimeError('Configure Telegram before enabling complaint reminders.')
    for target, ids in batches.items():
        group_id, officer, manager = target
        for offset in range(0, len(ids), 10):
            if time.monotonic() >= deadline:
                return dict(counts)
            lines = [f'<b>Overdue complaints</b> · {day:%d/%m/%Y}', f'{officer} · {manager}']
            reserved = []
            with transaction.atomic():
                # Serialize with case transitions. Recheck status, routing and receipts after locking.
                from core.models import ParsedMessage
                keys = ids[offset:offset+10]
                list(ParsedMessage.objects.select_for_update().filter(complaint_control__pk__in=keys)
                     .order_by('pk').values_list('pk', flat=True))
                for flow in rows.filter(pk__in=keys):
                    if destination(flow) != target:
                        continue
                    control = flow.control
                    case = control.parsed_message
                    url = build_complaint_cases_launcher_url(group_id, case_id=case.message_id)
                    if not url:
                        raise RuntimeError('Configure a Complaints launcher before enabling reminders.')
                    receipt, created = Reminder.objects.get_or_create(workflow=flow, day=day,
                        defaults={'attempted_at': now, 'state': 'sending'})
                    if not created:
                        if receipt.state != 'retry':
                            continue
                        receipt.attempts += 1
                        receipt.attempted_at, receipt.state = now, 'sending'
                        receipt.save()
                    reserved.append(receipt.pk)
                    age = (now - control.sla_started_at).days
                    stage = public_case_status(case).title()
                    if stage == 'Actioned':
                        team = 'JBL' if control.addressed_to == 'HB' else 'HB'
                        stage = f'Actioned · awaiting {team} verification'
                    lines.append(f'<a href="{escape(url)}">{escape(control.reference_number or 'Complaint')}</a> · {age} days · {stage}')
            if not reserved:
                continue
            message_id = ''
            try:
                message_id = send(group_id, '\n'.join(lines))
                state = 'sent'
            except requests.HTTPError as exc:
                state = 'retry' if exc.response.status_code == 429 or exc.response.status_code >= 500 else 'failed'
            except requests.ConnectTimeout:
                state = 'retry'
            except (requests.RequestException, ValueError, KeyError, TypeError):
                state = 'uncertain'
            receipts = Reminder.objects.filter(pk__in=reserved)
            receipts.update(state=state, message_id=message_id)
            if state == 'retry':
                receipts.filter(attempts__gte=4).update(state='failed')
            counts[state] += len(reserved)
    return dict(counts)
