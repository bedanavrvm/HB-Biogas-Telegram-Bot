"""One reservation per case and destination, with cross-branch digests."""
from collections import defaultdict
from hashlib import sha256
from time import monotonic
from html import escape

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from complaint_workflow.channels import phone, reminder_email
from complaint_workflow.reminders import send
from core.services.portal_permissions import portal_access_decision
from core.services.presentation import display_name
from core.services.telegram_launchers import _pipeline_portal_url
from report_delivery.resend import SubmissionError, submit_email
from .models import Delivery
from .policy import STAGES, name, people, policy, preferences
from .worklist import NAIROBI, describe, worklist


def destination(channel, user, group):
    if channel in ('dm', 'group'):
        if not settings.TELEGRAM_BOT_TOKEN:
            return '', 'Configure Telegram'
        if channel == 'group':
            return (group.group_id, '') if group.group_id.startswith('-') and group.group_id[1:].isdigit() else ('', 'Check group chat ID')
        chat = str(getattr(getattr(user, 'staff_profile', None), 'telegram_id', '') or '')
        return (chat, '') if chat.isdigit() else ('', 'Link Telegram')
    if channel == 'email':
        if not settings.RESEND_API_KEY or not settings.PORTAL_REMINDER_EMAIL_FROM:
            return '', 'Configure email'
        return reminder_email(user)
    if not (settings.PORTAL_WA_TEMPLATE and settings.COMPLAINT_WA_TOKEN and settings.COMPLAINT_WA_PHONE_ID.isdigit()
            and settings.COMPLAINT_WA_VERSION and settings.COMPLAINT_WA_LANGUAGE):
        return '', 'Configure WhatsApp'
    return phone(user), ''


def deliver(channel, address, entries, key):
    heading = 'Jawabu Portal · Pending actions'
    rows, lines = [], []
    for farmer, info, mentions in entries:
        url = _pipeline_portal_url() + '?startapp=case_' + farmer.pk.hex
        customer = escape(display_name(farmer.customer_name) or info['reference'])
        link = f'<a href="{escape(url)}">{customer}</a>'
        label = f"{STAGES[info['stage']]} · {info['timing']} · {info['due']}"
        if info['position'] == 'Returned for correction':
            label += ' · Returned'
        detail = label + ('<br>' + mentions if mentions else '')
        rows.append(f'<tr><td>{link}</td><td>{detail}</td></tr>')
        lines.append(f'{link}\n{detail.replace("<br>", chr(10))}')
    table = '<table bordered striped compact><tr><th>Customer</th><th>Next action</th></tr>' + ''.join(rows) + '</table>'
    if channel in ('dm', 'group'):
        quote = '\n\n'.join(lines)
        return send(address, f'<p><b>{heading}</b></p>{table}',
                    fallback=f'<b>{heading}</b>\n<blockquote expandable>{quote}</blockquote>')
    if channel == 'email':
        html = ('<div style="font:15px Arial;color:#172b4d;max-width:960px;margin:auto">'
                '<h2 style="background:#075985;color:white;padding:18px">JBL · Jawabu Portal</h2>'
                f'<h3>{len(entries)} pending actions</h3>' +
                table.replace('bordered striped compact', 'width="100%" cellpadding="10" style="text-align:left"')
                .replace('<td>', '<td style="border-bottom:1px solid #dbe4ef">') + '</div>')
        return submit_email({'from': settings.PORTAL_REMINDER_EMAIL_FROM, 'to': [address],
                             'subject': heading, 'html': html}, key='portal-' + key)
    # WhatsApp uses an approved count and launcher template, without customer data.
    response = requests.post(f'https://graph.facebook.com/{settings.COMPLAINT_WA_VERSION}/{settings.COMPLAINT_WA_PHONE_ID}/messages',
        headers={'Authorization': 'Bearer ' + settings.COMPLAINT_WA_TOKEN}, timeout=(3, 7),
        json={'messaging_product': 'whatsapp', 'to': address, 'type': 'template', 'template': {
            'name': settings.PORTAL_WA_TEMPLATE, 'language': {'code': settings.COMPLAINT_WA_LANGUAGE},
            'components': [{'type': 'body', 'parameters': [{'type': 'text', 'text': str(len(entries))},
                                                           {'type': 'text', 'text': _pipeline_portal_url()}]}]}})
    response.raise_for_status()
    return response.json()['messages'][0]['id']


def run(group, *, apply=False, command='', actor=None, now=None, budget=None):
    now = now or timezone.now()
    local = now.astimezone(NAIROBI)
    config = policy(group)
    if apply and not command and (not config['scheduled'] or local.strftime('%H:%M') < config['time']):
        return {'scheduled': False}
    routes = {(r['stage'], r['branch'].casefold()): r for r in config['routes']}
    ids = {r[k] for r in routes.values() for k in ('primary','manager') if r[k]}
    from .teams import configuration
    routing = configuration(group)
    teams = {t['branch'].casefold(): t for t in routing['teams']} if routing['enabled'] else {}
    for team in teams.values():
        ids.update([*team['officers'], team['manager']])
    staff = people(group, ids)
    choices = {pk: preferences(user) for pk, (user, _) in staff.items()}
    batches = defaultdict(list)
    results = []
    for item in worklist(group, config, now):
        farmer, stage, _, _, batch = item
        info = describe(item, config, now)
        results.append(info)
        if not info['ready']:
            continue
        issues = info['issues'] = []
        route = routes.get((stage, farmer.branch.strip().casefold())) or routes.get((stage, ''))
        if not route and stage in ('jbl_visit', 'revisit'):
            route = teams.get(farmer.branch.strip().casefold())
        if not route:
            issues.append('Assign a team')
            continue
        if not config['channels']:
            issues.append('Select channels')
            continue
        if not settings.TELEGRAM_BOT_USERNAME or not settings.PORTAL_MINI_APP_SHORT_NAME:
            issues.append('Configure Portal launcher')
            continue
        recipients = {}
        targets = [('primary', pk) for pk in route.get('officers', [route.get('primary')])]
        if info['escalate']:
            targets.append(('manager', route['manager']))
        for role, pk in targets:
            if pk not in staff:
                issues.append('Check ' + role + ' assignment')
                continue
            user, access = staff[pk]
            caps = ['portal.case.read']
            if batch:
                caps.append('portal.payment.view')
            if stage in ('installation','commissioning'):
                caps.append('portal.hb_action.view')
            if not all(portal_access_decision(user, cap, access=access, resource=farmer,
                    group_configuration=group, enforce_group_scope=True).allowed for cap in caps):
                issues.append('Check ' + role + ' access')
                continue
            recipients[pk] = user
        if not recipients:
            continue
        for channel in config['channels']:
            targets = {'': None} if channel == 'group' else recipients
            for pk, user in targets.items():
                if pk and channel not in choices[pk]:
                    issues.append(f'{name(user)} · {channel} disabled')
                    continue
                address, error = destination(channel, user, group)
                if not address:
                    issues.append((name(user) + ' · ' if pk else '') + (error or 'Missing address'))
                    continue
                mentions = []
                if channel == 'group':
                    for person in recipients.values():
                        chat, _ = destination('dm', person, group)
                        label = escape(name(person)[:40])
                        mentions.append(f'<b><i><a href="tg://user?id={chat}">{label}</a></i></b>' if chat else label)
                key = sha256(f'{group.pk}:{command or local.date()}:{farmer.pk}:{stage}:{batch}:{channel}:{pk}'.encode()).hexdigest()
                batches[channel, pk, address].append((key, (farmer, info, ' · '.join(mentions))))
    totals = dict(accepted=0, duplicate=0, uncertain=0, failed=0)
    if apply:
        started = monotonic()
        for (channel, pk, address), rows in batches.items():
            for start in range(0, len(rows), 6):
                reserved, entries = [], []
                chunk = rows[start:start+6]
                known = set(Delivery.objects.filter(key__in=[k for k, _ in chunk]).values_list('key', flat=True))
                totals['duplicate'] += len(known)
                if len(known) == len(chunk):
                    continue
                if budget and monotonic() - started >= budget:
                    return dict(items=[], more=True, **totals)
                with transaction.atomic():
                    for key, entry in chunk:
                        if key in known:
                            continue
                        info = entry[1]
                        row, created = Delivery.objects.get_or_create(key=key, defaults=dict(group=group, channel=channel,
                            recipient=pk, actor=str(actor.pk) if actor else '', reference=info['reference'], stage=info['stage']))
                        if created:
                            reserved.append(row.pk)
                            entries.append(entry)
                        else:
                            totals['duplicate'] += 1
                if not reserved:
                    continue
                receipt = ''
                try:
                    receipt = deliver(channel, address, entries, str(reserved[0]))
                    state = 'accepted'
                except SubmissionError as exc:
                    state = 'uncertain' if exc.ambiguous else 'failed'
                except requests.HTTPError as exc:
                    state = 'failed' if exc.response is not None and 400 <= exc.response.status_code < 500 else 'uncertain'
                except Exception:
                    # A lost acknowledgement must never cause an automatic duplicate.
                    state = 'uncertain'
                Delivery.objects.filter(pk__in=reserved).update(state=state, receipt=str(receipt)[:160])
                totals[state] += len(entries)
    return dict(items=results, **totals)
