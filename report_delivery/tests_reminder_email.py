from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from .reminder_email import build_reminder


def sample_rows():
    return [
        dict(name='TEST & SAMPLE', age=6, started=3, stage='Actioned', branch='East',
             officer_id=1, officer='TRAINING OFFICER', url='https://example.org/case/3'),
        dict(name='SYNTHETIC CLIENT', age=12, started=1, stage='Open', branch='West',
             officer_id=2, officer='SECOND OFFICER', url='https://example.org/case/1'),
        dict(name='SYNTHETIC CLIENT', age=8, started=2, stage='Acknowledged', branch='West',
             officer_id=2, officer='SECOND OFFICER', url='https://example.org/case/2'),
    ]


class ReminderEmailTests(SimpleTestCase):
    def test_branch_subject_and_status(self):
        payload = build_reminder('staff@example.org', date(2026, 11, 7), 'https://example.org/', sample_rows()[1:])
        self.assertEqual(payload['subject'], 'Complaints Miniapp Reminder [West] - 2 Overdue Complaints Requiring Attention')
        self.assertIn('>West</h2>', payload['html'])
        self.assertIn('>Open</span>', payload['html'])
        self.assertEqual(payload['html'].count('width="33.33%"'), 6)
        for heading in ('Customer', 'Days open', 'Status'):
            self.assertIn(f'align="center" style="text-align:center">{heading}</th>', payload['html'])
        for body in (payload['html'], payload['text']):
            self.assertIn('7-Nov-2026', body)
            self.assertNotIn('Opened', body)

    def test_hb_digest_omits_branches(self):
        rows = [dict(row, addressed_to='HB', section='Awaiting HB action') for row in sample_rows()[1:]]
        payload = build_reminder('staff@example.org', date(2026, 11, 7), 'https://example.org/', rows, hb_digest=True)
        for field in ('subject', 'html', 'text'):
            self.assertNotIn('West', payload[field])
            self.assertNotIn('branch', payload[field].lower())
            self.assertIn('2 pending', payload[field].lower())

    def test_manager_digest(self):
        payload = build_reminder('staff@example.org', date(2026, 11, 23), 'https://example.org/', sample_rows())
        html = payload['html']
        self.assertEqual(payload['subject'], 'Complaints Miniapp Reminder [Multiple Branches] - 3 Overdue Complaints Requiring Attention')
        self.assertEqual(len(payload['attachments']), 1)
        self.assertIn('cid:' + payload['attachments'][0]['content_id'], html)
        self.assertIn('23-Nov-2026', html)
        self.assertIn('TEST &amp; SAMPLE', html)
        self.assertIn('Overdue: 3 | Awaiting HB Response: 2 | Awaiting JBL Response: 1', payload['text'])
        for body in [html, payload['text']]:
            self.assertLess(body.index('/case/1'), body.index('/case/2'))
            self.assertLess(body.index('/case/2'), body.index('/case/3'))
            self.assertNotIn('Officer:', body)
            for label in ('East', 'West', 'TRAINING OFFICER', 'SECOND OFFICER', 'Awaiting verification'):
                self.assertIn(label, body)

    @patch('report_delivery.rendering.BRAND_LOGO_PATH')
    def test_single_case_without_logo(self, logo):
        logo.read_bytes.side_effect = FileNotFoundError()
        payload = build_reminder('staff@example.org', date(2026, 12, 1), 'https://example.org/', sample_rows()[:1])
        self.assertEqual(payload['attachments'], [])
        self.assertNotIn('cid:', payload['html'])
        self.assertIn('1-Dec-2026', payload['text'])
        self.assertIn('TEST & SAMPLE', payload['text'])
        self.assertNotIn('TRAINING OFFICER', payload['html'])
        self.assertIn('href="https://example.org/"', payload['html'])
