"""Signed native Complaints PDF and deferred-report checks, with synthetic bytes."""
import base64
import json
import os
import socket
import subprocess
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

from core import tests_complaint_cases as fixtures
from core import tests_complaint_performance as performance
from core.models import CaseUpdate, ComplaintCaseEvidence
from core.services.complaint_cases import ensure_case_control
from core.tests_telegram_authentication import BOT_TOKEN, signed_init_data


@skipUnless(os.environ.get('RUN_COMPLAINT_PERFORMANCE_E2E') == '1', 'Opt-in native browser verification')
@override_settings(ROOT_URLCONF='config.urls', DEBUG=True, TELEGRAM_BOT_TOKEN=BOT_TOKEN,
                   SECURE_SSL_REDIRECT=False, REPORT_EMAIL_DELIVERY_ENABLED=False)
class ComplaintPerformanceBrowser(StaticLiveServerTestCase):
    host = '127.0.0.1'
    port = 8002
    setUp = fixtures.ComplaintCaseServiceTests.setUp
    create_case = fixtures.ComplaintCaseServiceTests.create_case

    def test_selected_and_saved_pdf_and_on_demand_reports(self):
        ensure_case_control(self.case, self.config)
        self.group.complaint_sheet_projection_enabled = False
        self.group.save(update_fields=['complaint_sheet_projection_enabled'])
        pdf = performance.ComplaintReadPerformanceTests.pdf()
        update = CaseUpdate.objects.create(parsed_message=self.case, group_id=self.case.group_id,
            source='mini_app_comment', updated_by='Synthetic officer', resolution_text='Synthetic evidence.')
        ComplaintCaseEvidence.objects.create(parsed_message=self.case, case_update=update, group_id=self.case.group_id,
            original_filename='synthetic.pdf', mime_type='application/pdf', upload_status='success',
            content_hash='a' * 64, drive_file_id='synthetic-preview-only', size=len(pdf))
        original = socket.socket.connect

        def local_only(sock, address):
            if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', 'localhost', '::1'}:
                raise AssertionError('External IO blocked')
            return original(sock, address)

        with patch('socket.socket.connect', local_only), patch(
            'core.api.complaint_case_views.GoogleDriveMediaStorage') as storage:
            storage.return_value.download.return_value = pdf
            result = subprocess.run(['node', str(Path(settings.BASE_DIR) / 'scripts/test_complaint_performance.cjs')],
                input=json.dumps({'origin': self.live_server_url, 'group': self.group.group_id,
                    'officer': signed_init_data(user={'id': 100}), 'it': signed_init_data(user={'id': 400}),
                    'pdf': base64.b64encode(pdf).decode()}),
                cwd=settings.BASE_DIR, text=True, capture_output=True, timeout=120)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-5000:])
            storage.return_value.download.assert_called_once_with('synthetic-preview-only')
        print(result.stdout)
