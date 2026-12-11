"""Opt-in real Django/Telegram-shell acceptance with synthetic records only."""
import json
import os
from pathlib import Path
import socket
import subprocess
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

from core.models import AccessGrant, ComplaintCategory, ParsedMessage, UserProfile
from core.services.access_grant_governance import governed_access_grant_mutation
from core.tests_complaint_customer_lookup import DirectoryFixture
from core.tests_telegram_authentication import BOT_TOKEN, signed_init_data


@skipUnless(os.environ.get('RUN_COMPLAINT_ROUTING_E2E') == '1', 'Opt-in native browser verification')
@override_settings(ROOT_URLCONF='config.urls', DEBUG=True, TELEGRAM_BOT_TOKEN=BOT_TOKEN,
                   SECURE_SSL_REDIRECT=False, REPORT_EMAIL_DELIVERY_ENABLED=False)
class ComplaintRoutingBrowser(DirectoryFixture, StaticLiveServerTestCase):
    host = '127.0.0.1'
    port = 8002

    def test_clear_and_bidirectional_complaints_in_real_shell(self):
        self.owner.complaint_sheet_projection_enabled = False
        self.owner.save(update_fields=['complaint_sheet_projection_enabled'])
        ComplaintCategory.objects.get_or_create(key='synthetic-routing', defaults={'label': 'Synthetic routing issue'})
        with governed_access_grant_mutation('Synthetic routing browser fixtures'):
            AccessGrant.objects.filter(user=self.user).delete()
            AccessGrant.objects.create(user=self.user, workflow='complaint_cases', role='OFFICER', group_configuration=self.owner)
            hb = get_user_model().objects.create_user(username='synthetic-hb-reporter')
            UserProfile.objects.create(user=hb, telegram_id='995002')
            AccessGrant.objects.create(user=hb, workflow='complaint_cases', role='HB_STAFF', group_configuration=self.owner)
        original = socket.socket.connect
        def local_only(sock, address):
            if not isinstance(address, tuple) or address[0] not in {'127.0.0.1', 'localhost', '::1'}:
                raise AssertionError('External IO blocked')
            return original(sock, address)
        with patch('socket.socket.connect', local_only):
            result = subprocess.run(['node', str(Path(settings.BASE_DIR) / 'scripts/test_complaint_routing.cjs')],
                input=json.dumps({'origin': self.live_server_url, 'group': self.owner.group_id,
                    'officer': self.headers['HTTP_X_TELEGRAM_INIT_DATA'], 'hb': signed_init_data(user={'id': 995002}),
                    'sourceKey': str(self.farmer.pk)}), cwd=settings.BASE_DIR, text=True, capture_output=True, timeout=180)
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-5000:])
        records = ParsedMessage.objects.filter(group_id=self.owner.group_id)
        self.assertEqual(records.count(), 1)
        self.assertEqual(records.get().complaint_control.addressed_to, 'JBL')
        self.assertEqual(records.get().complaint_status, 'Reopened')
        self.assertEqual((records.get().branch_region, records.get().sub_county, records.get().village), ('', '', ''))
        from complaint_publications.models import UploadFile
        receipt = UploadFile.objects.get(evidence__parsed_message=records.get())
        self.assertIsNotNone(receipt.content)
        self.assertIsNotNone(receipt.attempt.committed_at)
        print(result.stdout)
