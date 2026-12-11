"""Complaints local PDF previews and read performance, using synthetic records."""
from io import BytesIO
from html.parser import HTMLParser
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from reportlab.pdfgen import canvas

from complaint_publications.models import UploadFile
from core import tests_complaint_cases as fixtures
from core.models import AccessGrant, CaseUpdate, ComplaintCaseControl, ComplaintCaseEvidence, WorkflowRoleCapability
from core.services import complaint_cases as cases
from core.tests_telegram_authentication import BOT_TOKEN, signed_init_data


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, COMPLAINT_CASES_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   ROOT_URLCONF='config.urls', SECURE_SSL_REDIRECT=False)
class ComplaintReadPerformanceTests(TestCase):
    setUp = fixtures.ComplaintCaseServiceTests.setUp
    create_case = fixtures.ComplaintCaseServiceTests.create_case
    actor = fixtures.ComplaintCaseServiceTests.actor

    @staticmethod
    def pdf():
        output = BytesIO()
        book = canvas.Canvas(output)
        for page in (1, 2):
            book.setFont('Helvetica-Bold', 18)
            book.drawString(60, 750, 'SYNTHETIC COMPLAINT EVIDENCE')
            book.setFont('Helvetica', 12)
            book.drawString(60, 715, f'Page {page} - local preview test only')
            for line in range(8):
                book.drawString(60, 650 - line * 40, f'Synthetic evidence line {line + 1}')
            book.rect(50, 260, 490, 510)
            book.showPage()
        book.save()
        return output.getvalue()

    def preview(self, *, content=None, actor=100, authenticated=True):
        return self.client.post(reverse('complaint_cases_local_evidence_preview'),
            {'group_id': self.group.group_id, 'client_request_id': 'synthetic-complaint-preview',
             'file': SimpleUploadedFile('synthetic.pdf', content if content is not None else self.pdf(), 'application/pdf')},
            **({'HTTP_X_TELEGRAM_INIT_DATA': signed_init_data(user={'id': actor})} if authenticated else {}))

    def test_pdf_renders_real_pages_without_saving_a_case_or_publishing_files(self):
        with patch('core.api.complaint_case_views.GoogleDriveMediaStorage') as drive:
            response = self.preview()
        self.assertEqual(response.status_code, 200, response.content[:200])
        self.assertContains(response, 'data-total-pages="2"')
        self.assertContains(response, 'data:image/jpeg;base64,', count=2)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertFalse(ComplaintCaseControl.objects.exists())
        self.assertFalse(UploadFile.objects.exists())
        self.assertFalse(ComplaintCaseEvidence.objects.exists())
        drive.assert_not_called()

    def test_unsigned_or_revoked_upload_authority_cannot_render(self):
        self.assertEqual(self.preview(authenticated=False).status_code, 403)
        WorkflowRoleCapability.objects.filter(workflow='complaint_cases', role='OFFICER',
            capability_key='complaint.case.evidence.manage').update(enabled=True, effect='deny')
        self.assertEqual(self.preview().status_code, 403)

    def test_portal_role_does_not_grant_complaints_preview_access(self):
        AccessGrant.objects.filter(user=self.officer, workflow='complaint_cases').delete()
        AccessGrant.objects.create(user=self.officer, workflow='jawabu_portal', role='IT', group_configuration=self.group)
        self.assertEqual(self.preview().status_code, 403)

    def test_invalid_pdf_is_a_visible_validation_error(self):
        self.assertEqual(self.preview(content=b'not a PDF').status_code, 400)
        self.assertEqual(self.preview(content=b'%PDF-1.4\ntruncated').status_code, 400)

    def test_pdf_byte_limit_is_checked_before_rendering(self):
        with override_settings(COMPLAINT_CASE_MAX_FILE_SIZE_MB=1), patch(
            'core.services.secure_media_preview.pdf_preview_html') as render:
            self.assertEqual(self.preview(content=b'%PDF-' + b'0' * 1024 * 1024).status_code, 400)
        render.assert_not_called()

    def test_queue_shell_does_not_eagerly_load_reporting_libraries(self):
        class Assets(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []

            def handle_starttag(self, tag, attrs):
                values = dict(attrs)
                if tag in {'script', 'link'}:
                    self.urls.append(values.get('src') or values.get('href') or '')

        response = self.client.get('/complaints/', {'group_id': self.group.group_id})
        self.assertEqual(response.status_code, 200)
        assets = Assets()
        assets.feed(response.content.decode())
        self.assertFalse([url for url in assets.urls if 'vendor-ag-grid' in url or 'vendor-chartjs' in url])

    def test_long_history_keeps_complete_feedback_and_attachments_with_bounded_queries(self):
        actor = self.actor('300')
        cases.ensure_case_control(self.case, self.config)
        updates = CaseUpdate.objects.bulk_create([CaseUpdate(parsed_message=self.case, group_id=self.case.group_id,
            source='mini_app_comment', updated_by='Synthetic author', resolution_text='Synthetic feedback.',
            old_status='Open', new_status='Open') for _ in range(150)])
        for index, update in enumerate(updates[:2]):
            ComplaintCaseEvidence.objects.create(parsed_message=self.case, case_update=update, group_id=self.case.group_id,
                original_filename=f'synthetic-{index}.pdf', mime_type='application/pdf', content_hash=str(index)*64)
        with CaptureQueriesContext(connection) as queries:
            detail = cases.case_detail(self.config, self.case.message_id, actor)
        self.assertLessEqual(len(queries), 20)
        self.assertEqual(len(detail['resolution_comments']), 150)
        self.assertEqual(sum(len(row['evidence']) for row in detail['resolution_comments']), 2)
        self.assertEqual(len({row['id'] for row in detail['updates']}), 150)
