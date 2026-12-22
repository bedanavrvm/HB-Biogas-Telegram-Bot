"""Reserve daily deliveries independently for each channel and recipient."""
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
from contextlib import ExitStack
from datetime import timedelta
from html import escape
import time
from typing import NamedTuple
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch
from django.utils import timezone

from core.services.complaint_cases import build_complaint_cases_launcher_url
from .models import BranchTeam, CaseWorkflow, Reminder
from .services import eligible
from . import channels
from core.services.presentation import display_name
from report_delivery.resend import SubmissionError, submit_email


class Target(NamedTuple):
    group: str
    channel: str
    recipient: str
    address: str
    label: str


def due(now, *, manual=False):
    local = now.astimezone(ZoneInfo('Africa/Nairobi'))
    receipts = Reminder.objects.filter(workflow_id=OuterRef('pk'))
    rows = CaseWorkflow.objects.filter(control__addressed_to='HB', control__sla_due_at__lte=now, version=2,
        control__parsed_message__complaint_status__in=['Open', 'Acknowledged', 'Actioned'])
    if not manual and local.hour < 9:
        rows = rows.exclude(Exists(receipts.filter(day__lt=local.date())))
    return rows.order_by('control__sla_due_at', 'pk')


def destinations(flow, enabled):
    control = flow.control
    branch = control.branch_ref or flow.routing_branch
    issues = []
    if not control.assigned_to_id:
        issues.append('Assign a JBL officer')
    if not branch or not branch.active:
        return [], issues + ['Select an active branch']
    group_id = control.parsed_message.group_id
    team = BranchTeam.objects.select_related('group', 'manager__staff_profile').filter(
        group__group_id=group_id, branch=branch).first()
    if not team:
        return [], issues + ['Set up the branch team']
    if not team.group.enabled or (team.group.workflow or {}).get('type', 'case') != 'case':
        return [], issues + ['Check the Complaints group configuration']
    if not team.manager_id:
        issues.append('Select a branch manager')
    if control.assigned_to_id and not team.officers.filter(pk=control.assigned_to_id).exists():
        issues.append('Add the assigned officer to the branch team')
    people = [(control.assigned_to, 'OFFICER'), (team.manager, 'MANAGER')]
    for person, role in people:
        if person and not eligible(team.group, role, branch.name).filter(user=person).exists():
            issues.append(f'Check {role.lower()} access to Complaints for this branch')
    if issues:
        return [], issues

    targets, mentions = [], []
    ready = channels.availability()
    for channel in enabled:
        if not ready[channel]:
            issues.append(f'Configure {channel} delivery')
    staff = dict(people)
    for person, role in staff.items():
        name = display_name(person.get_full_name() or person.get_username())[:48]
        recipient = str(person.pk)
        telegram = str(getattr(getattr(person, 'staff_profile', None), 'telegram_id', '') or '')
        if telegram.isdigit():
            mentions.append(f'<b><i><a href="tg://user?id={telegram}">{escape(name)}</a></i></b>')
            if 'dm' in enabled and ready['dm']:
                targets.append(Target(group_id, 'dm', recipient, telegram, name))
        elif 'dm' in enabled or 'group' in enabled:
            issues.append(f'Link Telegram for {role.lower()}')
        if 'email' in enabled and ready['email']:
            address, problem = channels.reminder_email(person)
            if address:
                targets.append(Target(group_id, 'email', recipient, address, name))
            else:
                issues.append(f'{problem} for {role.lower()}')
        if 'whatsapp' in enabled and ready['whatsapp']:
            number = channels.phone(person)
            if channels.opted_in(group_id, person, number):
                targets.append(Target(group_id, 'whatsapp', recipient, number, name))
            else:
                issues.append(f'Check WhatsApp opt-in and mobile for {role.lower()}')
    if 'group' in enabled and ready['group'] and len(mentions) == len(staff):
        targets.insert(0, Target(group_id, 'group', '', group_id, ' · '.join(mentions)))
    return targets, issues


def write_missing_route(write):
    def report(item):
        # Keep Telegram message IDs, staff and customer data out of cron logs.
        label = item.get('label', 'Reminder skipped')
        write(f"{label}: {item['reference']} | {item['branch']} | {item['reason']}")
    return report


def send(group_id, body, *, fallback=None):
    if fallback is not None:
        response = requests.post(f'https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendRichMessage',
            json={'chat_id': group_id, 'rich_message': {'html': body}}, timeout=(3, 7))
        # Only a definitive method or formatting rejection is safe to resend.
        if response.status_code not in (400, 404):
            response.raise_for_status()
            return str(response.json()['result']['message_id'])
        try:
            error = response.json()
        except ValueError:
            error = {}
        reason = str(error.get('description', '')).lower() if isinstance(error, dict) else ''
        unsupported = (response.status_code == 404 and reason == 'not found') or any(
            token in reason for token in ('method not found', 'unsupported rich message', 'rich messages are not supported',
                                          'unsupported start tag', "can't parse entities"))
        if not unsupported or error.get('ok') is not False:
            response.raise_for_status()
        body = fallback
    response = requests.post(f'https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage',
        json={'chat_id': group_id, 'text': body, 'parse_mode': 'HTML', 'disable_web_page_preview': True},
        timeout=(3, 7))
    response.raise_for_status()
    return str(response.json()['result']['message_id'])


TABLE_START = ('<table bordered striped compact>'
               '<tr><th>Customer</th><th align="right">Age</th><th>Status</th></tr>')


def telegram_row(link, age, stage, *, overdue=False):
    status = {'Open': '🟢 Open', 'Acknowledged': '🟠 Acknowledged',
              'Actioned': '🔵 Verify'}.get(stage, escape(stage))
    age_label = f'{age}d' + (' 🔴 Overdue' if overdue else '')
    return (f'<tr><td>{link}</td><td align="right">{age_label}</td><td>{status}</td></tr>',
            f'{link}\n{age_label} · {status}')


def deliver(target, lines, reserved, day):
    if target.channel == 'group':
        count = len(lines)
        heading = ('<b>⚠️ Overdue Complaints</b>',
                   f'{day.day}-{day:%b-%Y} · {count} {"case" if count == 1 else "cases"}', target.label)
        rows, entries = zip(*lines)
        table = f'<p>{"<br>".join(heading)}</p>' + TABLE_START + ''.join(rows) + '</table>'
        quote = '\n'.join(heading) + '\n<blockquote expandable>' + '\n\n'.join(entries) + '</blockquote>'
        return send(target.address, table, fallback=quote)
    if target.channel == 'email':
        from report_delivery.reminder_email import build_reminder
        payload = build_reminder(target.address, day, build_complaint_cases_launcher_url(target.group), lines)
        return submit_email(payload, key='complaints-' + '-'.join(map(str, reserved)))
    if target.channel == 'whatsapp':
        url = build_complaint_cases_launcher_url(target.group)
        response = requests.post(
            f'https://graph.facebook.com/{settings.COMPLAINT_WA_VERSION}/{settings.COMPLAINT_WA_PHONE_ID}/messages',
            headers={'Authorization': 'Bearer ' + settings.COMPLAINT_WA_TOKEN},
            json={'messaging_product': 'whatsapp', 'to': target.address, 'type': 'template',
                  'template': {'name': settings.COMPLAINT_WA_TEMPLATE,
                               'language': {'code': settings.COMPLAINT_WA_LANGUAGE},
                               'components': [{'type': 'body', 'parameters': [
                                   {'type': 'text', 'text': str(len(reserved))},
                                   {'type': 'text', 'text': url}]}]}},
            timeout=(3, 7), allow_redirects=False)
        response.raise_for_status()
        return str(response.json()['messages'][0]['id'])[:128]
    return send(target.address, '\n'.join(lines))


def delivery_issue(target, state):
    if target.channel != 'dm':
        return f'{target.channel} {state}'
    hint = ' - allow DMs or start the bot, then send again' if state == 'failed' else ''
    return f'dm {state} for {target.label}{hint}'


def reservation(flow, target, now, command):
    # Newest first. A repeated HTTP request must never become a new resend.
    receipts = [r for r in flow.today if (r.channel, r.recipient) == (target.channel, target.recipient)]
    if not receipts:
        return 'new'
    latest = receipts[0]
    if command and any(r.command == command for r in receipts):
        return None
    if latest.state == 'sent' and command:
        return 'resend'
    if command and target.channel == 'dm' and latest.state == 'failed':
        return 'new'
    if latest.state == 'retry' and latest.attempts < 4 and latest.attempted_at <= now - timedelta(minutes=5):
        return 'retry'
    return None


def submission(submit):
    message_id = ''
    try:
        message_id = submit()
        state = 'sent'
    except SubmissionError as exc:
        state = 'uncertain' if exc.ambiguous else 'retry' if exc.retryable else 'failed'
    except requests.HTTPError as exc:
        state = 'retry' if exc.response.status_code == 429 or exc.response.status_code >= 500 else 'failed'
    except requests.ConnectTimeout:
        state = 'retry'
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
        state = 'uncertain'
    return state, message_id


def dispatch(*, seconds=15, now=None, preview=False, manual_group=None, command='', on_missing=None, details=None):
    from .hb_digest import dispatch_hb
    now = now or timezone.now()
    start = time.monotonic()
    options = dict(now=now, preview=preview, manual_group=manual_group, command=command,
                   on_missing=on_missing, details=details)
    # Only provider I/O overlaps. Reserve and record receipts on the request thread.
    pending = {}
    limit = 3
    with ThreadPoolExecutor(max_workers=limit) as pool:
        def finish(key):
            future, record = pending.pop(key)
            record(future.result())

        def schedule(key, submit, record):
            if key in pending:
                finish(key)
            pending[key] = pool.submit(submit), record
            if len(pending) == limit:
                done, _ = wait([job for job, _ in pending.values()], return_when=FIRST_COMPLETED)
                for address, (job, _) in list(pending.items()):
                    if job in done:
                        finish(address)

        if manual_group is not None and not preview:
            options['schedule'] = schedule
        try:
            counts = dispatch_jbl(seconds=seconds, **options)
            hb = dispatch_hb(deadline=start + seconds, **options)
        finally:
            # Persist other receipts even if one provider raises unexpectedly.
            with ExitStack() as remaining:
                for key in reversed(pending):
                    remaining.callback(finish, key)
    for key, value in hb.items():
        counts[key] = counts.get(key, 0) + value
    return dict(counts)


def immediate(key, submit, record):
    record(submit())


def dispatch_jbl(*, seconds=15, now=None, preview=False, manual_group=None, command='', on_missing=None,
                 details=None, schedule=immediate):
    from core.models import ParsedMessage
    if command and manual_group is None:
        raise ValueError('Manual sends require a group.')
    now = now or timezone.now()
    day = now.astimezone(ZoneInfo('Africa/Nairobi')).date()
    deadline = time.monotonic() + seconds
    counts = defaultdict(int)
    batches = defaultdict(list)
    stale = Reminder.objects.filter(state='sending', attempted_at__lt=now-timedelta(minutes=10))
    rows = due(now, manual=manual_group is not None).select_related('control__parsed_message', 'control__branch_ref',
        'control__assigned_to__staff_profile', 'routing_branch').prefetch_related(
            Prefetch('reminders', queryset=Reminder.objects.filter(day=day).order_by('-pk'), to_attr='today'))
    if manual_group is not None:
        rows = rows.filter(control__parsed_message__group_id=manual_group)
        stale = stale.filter(workflow__control__parsed_message__group_id=manual_group)
    if not preview:
        stale.update(state='uncertain')
    routes, policies = {}, {}
    starts = {}
    for flow in rows.iterator(chunk_size=100):
        control = flow.control
        group_id = control.parsed_message.group_id
        if group_id not in policies:
            policies[group_id] = channels.enabled(group_id)
        if not policies[group_id]:
            continue
        key = (group_id, control.branch_ref_id or flow.routing_branch_id, control.assigned_to_id)
        if key not in routes:
            routes[key] = destinations(flow, policies[group_id])
        targets, issues = routes[key]
        if issues:
            counts['missing_routing'] += 1
            if on_missing:
                branch = control.branch_ref or flow.routing_branch
                accepted = sorted({r.channel for r in flow.today if r.state == 'sent'})
                status = '. Sent today: ' + ', '.join(accepted) if accepted else ''
                on_missing({'reference': control.reference_number or 'No reference',
                            'branch': branch.name if branch else 'No branch',
                            'case_id': control.parsed_message.message_id,
                            'reason': '. '.join(issues) + status,
                            **({'label': 'Partial reminder routing'} if targets else {})})
        for target in targets:
            if preview and on_missing:
                receipt = next((r for r in flow.today if (r.channel, r.recipient) == (target.channel, target.recipient)), None)
                if receipt and receipt.state in ('failed', 'uncertain', 'retry'):
                    branch = control.branch_ref or flow.routing_branch
                    on_missing({'reference': control.reference_number, 'branch': branch.name,
                                'case_id': control.parsed_message.message_id,
                                'label': 'Reminder delivery',
                                'reason': delivery_issue(target, receipt.state)})
            action = reservation(flow, target, now, command)
            if action:
                if action == 'resend':
                    counts['resends'] += 1
                counts['ready'] += 1
                if target.channel == 'email':
                    starts[flow.pk] = control.sla_started_at
                batches[target].append(flow.pk)
    if details is not None:
        for target, ids in batches.items():
            details.append({'channel': target.channel, 'recipient': target.label if target.recipient else 'Group',
                            'cases': len(ids)})
    if preview:
        return dict(counts)
    for target, ids in batches.items():
        if target.channel == 'email':
            ids.sort(key=starts.__getitem__)
        for offset in range(0, len(ids), 10):
            if time.monotonic() >= deadline:
                return counts
            lines = []
            if target.channel == 'dm':
                lines.append(f'<b>Overdue complaints</b> \u00b7 {day.day}-{day:%b-%Y}')
            reserved, cases = [], []
            with transaction.atomic():
                keys = ids[offset:offset+10]
                list(ParsedMessage.objects.select_for_update().filter(complaint_control__pk__in=keys)
                     .order_by('pk').values_list('pk', flat=True))
                enabled = channels.enabled(target.group)
                for flow in rows.filter(pk__in=keys):
                    action = reservation(flow, target, now, command)
                    if not action or target not in destinations(flow, enabled)[0]:
                        continue
                    control = flow.control
                    case = control.parsed_message
                    url = build_complaint_cases_launcher_url(target.group, case_id=case.message_id)
                    if not url:
                        raise RuntimeError('Configure a Complaints launcher before enabling reminders.')
                    if action == 'retry':
                        receipt = next(r for r in flow.today if (r.channel, r.recipient) == (target.channel, target.recipient))
                        receipt.attempts += 1
                        receipt.attempted_at, receipt.state = now, 'sending'
                        receipt.save()
                    else:
                        receipt = Reminder.objects.create(workflow=flow, day=day, command=command,
                            channel=target.channel, recipient=target.recipient, attempted_at=now, state='sending')
                    reserved.append(receipt.pk)
                    branch = control.branch_ref or flow.routing_branch
                    cases.append((control.reference_number, branch.name, case.message_id))
                    age = (now - control.sla_started_at).days
                    stage = case.complaint_status
                    name = display_name(case.customer_name) or control.reference_number or 'Complaint'
                    if target.channel == 'email':
                        officer = control.assigned_to
                        lines.append({'name': name, 'url': url, 'age': age, 'stage': stage,
                                      'started': control.sla_started_at, 'branch': branch.name,
                                      'officer_id': officer.pk,
                                      'officer': display_name(officer.get_full_name() or officer.get_username())})
                        continue
                    link = f'<a href="{escape(url)}">{escape(name)}</a>'
                    if target.channel == 'group':
                        lines.append(telegram_row(link, age, stage))
                        continue
                    stage = {
                        'Open': '\U0001f7e2 Open',
                        'Acknowledged': '\U0001f7e0 Acknowledged',
                        'Actioned': '\U0001f535 Actioned \u00b7 awaiting JBL verification',
                    }[stage]
                    lines.append(f'{link} \u00b7 {age} days \u00b7 {stage}')
            if not reserved:
                continue

            def record(result, reserved=reserved, cases=cases, target=target):
                state, message_id = result
                receipts = Reminder.objects.filter(pk__in=reserved)
                receipts.update(state=state, message_id=message_id)
                if state == 'retry':
                    exhausted = receipts.filter(attempts__gte=4).update(state='failed')
                    if exhausted:
                        counts['failed'] += exhausted
                        counts['retry'] += len(reserved) - exhausted
                        return
                counts[state] += len(reserved)
                if state != 'sent' and on_missing:
                    for reference, branch, case_id in cases:
                        on_missing({'reference': reference, 'branch': branch, 'case_id': case_id,
                                    'label': 'Reminder delivery',
                                    'reason': delivery_issue(target, state)})

            submit = partial(deliver, target, lines, reserved, day)
            schedule((target.channel, target.address), partial(submission, submit), record)
    return counts
