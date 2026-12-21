"""Render only the complaints reserved for this recipient and delivery."""
from django.conf import settings
from django.template.loader import render_to_string

from .rendering import brand_logo


def build_reminder(address, day, queue_url, rows):
    count = len(rows)
    verification = sum(row['stage'] == 'Actioned' for row in rows)
    branches = {row['branch'] for row in rows}
    logo = brand_logo()
    context = {
        'title': 'Overdue Complaint' if count == 1 else 'Overdue Complaints',
        'date': f'{day.day}-{day:%b-%Y}',
        'branch': rows[0]['branch'] if len(branches) == 1 else '',
        'show_officers': len({row['officer_id'] for row in rows}) > 1,
        'count': count, 'hb': count - verification, 'jbl': verification,
        'rows': sorted(rows, key=lambda row: row['started']),
        'queue_url': queue_url,
        'logo_src': 'cid:' + logo['content_id'] if logo else '',
    }
    branch = context['branch'] or 'Multiple Branches'
    return {
        'from': settings.COMPLAINT_REMINDER_EMAIL_FROM, 'to': [address],
        'subject': f"Complaints Miniapp Reminder [{branch}] - {count} {context['title']} Requiring Attention",
        'html': render_to_string('report_delivery/reminder.html', context),
        'text': render_to_string('report_delivery/reminder.txt', context),
        'attachments': [logo] if logo else [],
    }
