"""Render only the complaints reserved for this recipient and delivery."""
from django.conf import settings
from django.template.loader import render_to_string

from .rendering import brand_logo


def build_reminder(address, day, queue_url, rows, *, hb_digest=False):
    count = len(rows)
    verification = sum(row['stage'] == 'Actioned' for row in rows)
    hb = sum(row['addressed_to'] == 'HB' for row in rows) if hb_digest else count - verification
    jbl = count - hb - verification if hb_digest else verification
    metrics = ([(hb, 'HB action'), (jbl, 'JBL action'), (verification, 'HB verification')] if hb_digest else
               [(count, 'Overdue'), (hb, 'Awaiting HB Response'), (jbl, 'Awaiting JBL Response')])
    branches = {row['branch'] for row in rows} if not hb_digest else set()
    logo = brand_logo()
    context = {
        'hb_digest': hb_digest,
        'title': 'HB Complaints' if hb_digest else ('Overdue Complaint' if count == 1 else 'Overdue Complaints'),
        'date': f'{day.day}-{day:%b-%Y}',
        'branch': rows[0]['branch'] if len(branches) == 1 else '',
        'show_officers': not hb_digest and len({row['officer_id'] for row in rows}) > 1,
        'count': count, 'hb': hb, 'jbl': jbl, 'metrics': metrics,
        'rows': rows if hb_digest else sorted(rows, key=lambda row: row['started']),
        'queue_url': queue_url,
        'logo_src': 'cid:' + logo['content_id'] if logo else '',
    }
    branch = context['branch'] or 'Multiple Branches'
    subject = (f"Complaints Miniapp Reminder [HB] - {count} Pending Complaint{'s' if count != 1 else ''}"
               if hb_digest else f"Complaints Miniapp Reminder [{branch}] - {count} {context['title']} Requiring Attention")
    return {
        'from': settings.COMPLAINT_REMINDER_EMAIL_FROM, 'to': [address],
        'subject': subject,
        'html': render_to_string('report_delivery/reminder.html', context),
        'text': render_to_string('report_delivery/reminder.txt', context),
        'attachments': [logo] if logo else [],
    }
