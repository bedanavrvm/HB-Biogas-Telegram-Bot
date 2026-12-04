"""Opt-in actual Django/PostgreSQL/Playwright customer-prefill journey."""
import json
import os
from pathlib import Path
import socket
import subprocess
from unittest import skipUnless
from unittest.mock import patch
from allauth.account.models import EmailAddress
from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from core.tests_complaint_customer_lookup import DirectoryFixture
from core.tests_telegram_authentication import BOT_TOKEN
from core.models import ComplaintCategory, ComplaintCaseEvent, ParsedMessage, ComplianceAuditChainState
from staff_auth.tests import PASSWORD, TEST_KEY, admit_synthetic_user
from complaint_legacy.test_support import ComplaintBook


@skipUnless(os.environ.get('RUN_COMPLAINT_FILTERS_E2E')=='1','Opt-in native browser verification')
@override_settings(ROOT_URLCONF='config.urls',DEBUG=True,TELEGRAM_BOT_TOKEN=BOT_TOKEN,
    STAFF_BROWSER_AUTH_ENABLED=True,STAFF_BROWSER_COMPLAINTS_ENABLED=True,STAFF_MFA_ENCRYPTION_KEYS=[TEST_KEY],
    SECURE_SSL_REDIRECT=False,SESSION_COOKIE_SECURE=False,CSRF_COOKIE_SECURE=False,
    ACCOUNT_EMAIL_NOTIFICATIONS=False,ACCOUNT_CHANGE_EMAIL=False,
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    CACHES={'default':{'BACKEND':'staff_auth.security_cache.PostgresSecurityCache','KEY_FUNCTION':'staff_auth.cache_keys.native_cache_key'}})
class ComplaintFiltersMapsBrowser(DirectoryFixture, StaticLiveServerTestCase):
    def test_filters_maps_settings_and_exports_in_real_shells(self):
        cache.clear()
        self.owner.complaint_sheet_projection_enabled = False
        self.owner.save(update_fields=['complaint_sheet_projection_enabled'])
        ComplaintCategory.objects.get_or_create(key='synthetic-map-review', defaults={'label':'Synthetic system issue'})
        self.farmer.latitude_value = '-0.300000'
        self.farmer.longitude_value = '36.100000'
        self.farmer.save(update_fields=['latitude_value','longitude_value'])
        self.user.set_password(PASSWORD)
        self.user.email='filters-review@example.invalid'
        self.user.save()
        admit_synthetic_user(self.user)
        EmailAddress.objects.create(user=self.user,email=self.user.email,primary=True,verified=True)
        TOTP.activate(self.user,generate_totp_secret())
        code=RecoveryCodes.activate(self.user).get_unused_codes()[0]
        root=Path(settings.BASE_DIR)
        folder=root/'test-results/complaint-filters-maps'
        folder.mkdir(exist_ok=True)
        original=socket.socket.connect
        def local_only(sock,address):
            if not isinstance(address,tuple) or address[0] not in {'127.0.0.1','localhost','::1'}:
                raise AssertionError('External server IO blocked')
            return original(sock,address)
        with patch('socket.socket.connect',local_only):
            result=subprocess.run(['node',str(root/'scripts/test_complaint_filters_maps.cjs')],input=json.dumps({
                'origin':self.live_server_url,'group':self.owner.group_id,'key':self.owner.pk,
                'initData':self.headers['HTTP_X_TELEGRAM_INIT_DATA'],'username':self.user.username,
                'password':PASSWORD,'code':code,'sourceKey':str(self.farmer.pk)}),
                cwd=root,text=True,capture_output=True,timeout=240)
        self.assertEqual(result.returncode,0,(result.stdout+result.stderr)[-7000:])
        self.assertFalse(ParsedMessage.objects.exists())
        print(result.stdout)
