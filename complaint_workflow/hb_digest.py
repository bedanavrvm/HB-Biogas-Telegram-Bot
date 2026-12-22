"""One private HB worklist per Complaints group, staff member and channel."""
from collections import Counter
from datetime import timedelta
from functools import partial
from html import escape
import time
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q

from core.models import ComplaintCaseControl, GroupSheetConfiguration
from core.services.complaint_cases import (ComplaintCaseError, build_complaint_cases_launcher_url,
                                           is_complaint_workflow, staff_actor_for_user)
from core.services.presentation import display_name
from report_delivery.reminder_email import build_reminder
from report_delivery.resend import submit_email
from . import channels, reminders
from .models import HBDigest
from .services import grants

HEADINGS = ('Awaiting HB action', 'Awaiting JBL action', 'Awaiting HB verification')


def worklist(group, now):
    pending = Q(parsed_message__complaint_status__in=['Open', 'Pending', 'Acknowledged', 'Reopened', 'Review Needed'])
    verify = Q(addressed_to='JBL', parsed_message__complaint_status='Actioned')
    controls = ComplaintCaseControl.objects.filter(pending | verify, parsed_message__group_id=group.group_id,
        addressed_to__in=['HB', 'JBL']).select_related('parsed_message').only(
            'addressed_to', 'reference_number', 'sla_started_at', 'sla_due_at', 'parsed_message__message_id',
            'parsed_message__customer_name', 'parsed_message__timestamp',
            'parsed_message__created_at', 'parsed_message__complaint_status').order_by('sla_started_at', 'pk')
    sections = {heading: [] for heading in HEADINGS}
    for control in controls:
        case = control.parsed_message
        started = control.sla_started_at or case.timestamp or case.created_at
        heading = HEADINGS[0] if control.addressed_to == 'HB' else HEADINGS[1]
        if case.complaint_status == 'Actioned':
            heading = HEADINGS[2]
        sections[heading].append({
            'section': heading, 'addressed_to': control.addressed_to,
            'name': display_name(case.customer_name) or control.reference_number or 'Complaint',
            'url': build_complaint_cases_launcher_url(group.group_id, case_id=case.message_id),
            'age': max(0, (now - started).days),
            'stage': case.complaint_status, 'overdue': bool(control.sla_due_at and control.sla_due_at <= now),
        })
    return [row for section in sections.values() for row in section]


def messages(rows, day):
    title = f'<b>HB complaints</b> · {day.day}-{day:%b-%Y}'
    body, quote, heading = f'<p>{title}</p>', title, None
    for row in rows:
        link = f'<a href="{escape(row["url"])}">{escape(row["name"])}</a>'
        line, entry = reminders.telegram_row(link, row['age'], row['stage'], overdue=row['overdue'])
        section = f'<b>{escape(row["section"])}</b>'
        header = f'<p>{section}</p>' + reminders.TABLE_START
        # The table is longer than its fallback. Split only between complete rows.
        extra = len('</table>' + header) if heading != row['section'] else 0
        if heading and len(body) + extra + len(line) + len('</table>') > 3900:
            yield body + '</table>', quote + '</blockquote>'
            body, quote, heading = f'<p>{title}</p>', title, None
        if heading != row['section']:
            if heading:
                body += '</table>'
                quote += '</blockquote>'
            heading = row['section']
            body += header
            quote += f'\n\n{section}\n<blockquote expandable>'
        else:
            quote += '\n\n'
        body += line
        quote += entry
    if heading:
        yield body + '</table>', quote + '</blockquote>'


def recipients(group):
    seen = set()
    for grant in grants(group, 'HB_STAFF'):
        user = grant.user
        if user.pk in seen:
            continue
        seen.add(user.pk)
        try:
            actor = staff_actor_for_user(group, user)
        except ComplaintCaseError:
            continue
        if 'HB_STAFF' in actor.roles and 'complaint.queue.view' in actor.capabilities:
            yield actor


def dispatch_hb(*, now, deadline, preview, manual_group, command, on_missing, details,
                schedule=reminders.immediate):
    local = now.astimezone(ZoneInfo('Africa/Nairobi'))
    counts = Counter()
    if manual_group is None and local.hour < 9:
        return counts
    groups = GroupSheetConfiguration.objects.filter(enabled=True, complaint_reminder_policy__isnull=False)
    if manual_group is not None:
        groups = groups.filter(group_id=manual_group)
    ready = channels.availability()
    for group in groups:
        if not is_complaint_workflow(group):
            continue
        enabled = [c for c in channels.enabled(group.group_id) if c in ('dm', 'email') and ready[c]]
        if not enabled:
            continue
        day = local.date()
        ledger = HBDigest.objects.filter(group=group, day=day)
        if not preview:
            ledger.filter(state='sending', attempted_at__lt=now-timedelta(minutes=10)).update(state='uncertain')
        rows = worklist(group, now)
        if not rows:
            continue
        url = build_complaint_cases_launcher_url(group.group_id)
        if not url or any(not r['url'] for r in rows):
            raise RuntimeError('Configure a Complaints launcher before enabling reminders.')
        for actor in recipients(group):
            for channel in enabled:
                label = 'HB · ' + display_name(actor.user.get_full_name() or actor.user.get_username())
                target = ledger.filter(recipient=actor.user, channel=channel)
                latest = target.order_by('-pk').first()
                if latest and latest.state in ('sending', 'uncertain'):
                    if preview and on_missing:
                        on_missing({'label': 'HB summary', 'reference': 'HB', 'branch': 'All branches',
                                    'reason': f'{channel} {latest.state} for {label}'})
                    continue
                if command and target.filter(command=command).exists():
                    continue
                if not command and latest and not (not latest.command and latest.state == 'retry' and latest.attempts < 4
                        and latest.attempted_at <= now - timedelta(minutes=5)):
                    continue
                if channel == 'email':
                    address, issue = channels.reminder_email(actor.user)
                else:
                    address = actor.telegram_id
                    issue = '' if address.isdigit() else 'Link Telegram'
                if issue:
                    counts['missing_routing'] += 1
                    if on_missing:
                        on_missing({'label': 'HB summary', 'reference': 'HB', 'branch': 'All branches',
                                    'reason': issue + ' for ' + label})
                    continue
                counts['ready'] += len(rows)
                if latest and latest.state == 'sent':
                    counts['resends'] += len(rows)
                if details is not None:
                    details.append({'channel': channel, 'recipient': label, 'cases': len(rows)})
                if preview or time.monotonic() >= deadline:
                    continue
                with transaction.atomic():
                    receipt, created = target.select_for_update().get_or_create(group=group, day=day,
                        recipient=actor.user, channel=channel, command=command,
                        defaults={'state': 'sending', 'attempted_at': now})
                    if not created:
                        if command or receipt.state != 'retry' or receipt.attempted_at > now - timedelta(minutes=5):
                            continue
                        receipt.attempts += 1
                        receipt.state, receipt.attempted_at = 'sending', now
                        receipt.save()

                def record(result, receipt=receipt, channel=channel, label=label, size=len(rows)):
                    state, ids = result
                    receipt.message_ids.extend(ids)
                    if state == 'retry' and (command or receipt.attempts >= 4):
                        state = 'failed'
                    receipt.state = state
                    receipt.save(update_fields=['message_ids', 'state'])
                    counts[state] += size
                    if state != 'sent' and on_missing:
                        on_missing({'label': 'HB summary', 'reference': 'HB', 'branch': 'All branches',
                                    'reason': f'{channel} {state} for {label}'})

                submit = partial(_deliver, channel, address, day, url, rows, receipt.pk)
                schedule((channel, address), submit, record)
    return counts


def _deliver(channel, address, day, url, rows, receipt_id):
    if channel == 'email':
        payload = build_reminder(address, day, url, rows, hb_digest=True)
        state, ack = reminders.submission(lambda: submit_email(payload, key=f'complaints-hb-{receipt_id}'))
        return state, [ack] if ack else []
    ids = []
    for body, quote in messages(rows, day):
        state, ack = reminders.submission(lambda: reminders.send(address, body, fallback=quote))
        if state != 'sent':
            return ('uncertain' if ids else state), ids
        ids.append(ack)
    return 'sent', ids
