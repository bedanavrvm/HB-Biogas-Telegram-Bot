"""Native Order Details repair acceptance with synthetic retained files."""
import base64
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.signing import TimestampSigner
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook
from pypdf import PdfWriter

from core.models import AccessGrant, DocumentPhysicalSignoff, DocumentSignoffPolicy, PaymentDocument, RequisitionBatch
from core.services.access_grant_governance import governed_access_grant_mutation
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from portal_legacy.models import LegacyBatch, LegacyRow
from requisitions.models import OrderSequenceState
from requisitions.services import claim_number, retain_finalized_requisition
from requisitions import tests_archive as archive


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class PaymentHistoryDownloadTests(LegacyHTTPMixin, TestCase):
    case = archive.OrderArchiveTests.case

    def setUp(self):
        super().setUp()
        self.farmer = self.case(order_number='HB-10')
        self.document = PaymentDocument.objects.create(order_number='HB-10', payment_number='89',
            status='final', filename='Synthetic payment 89.xlsx', file_content=b'synthetic-retained-workbook',
            farmer_ids=[str(self.farmer.pk)])

    def link(self):
        response = self.client.get(reverse('portal_document_history'), {'kind': 'payments'}, **self.headers)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()['documents'][0]['download_url']

    def test_get_and_head_without_telegram_headers_return_the_exact_retained_file(self):
        link = self.link()
        for method in ('get', 'head'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(link)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(response.content, b'synthetic-retained-workbook' if method == 'get' else b'')
                self.assertEqual(response['Content-Length'], '27')
                self.assertIn('Synthetic payment 89.xlsx', response['Content-Disposition'])
                self.assertIn('no-store', response['Cache-Control'])

    def test_retained_bytes_and_version_are_bound_to_the_link(self):
        link = self.link()
        self.document.file_content = b'replacement-workbook'
        self.document.save(update_fields=['file_content'])
        self.assertEqual(self.client.get(link).status_code, 409)
        link = self.link()
        self.document.version += 1
        self.document.save(update_fields=['version'])
        self.assertEqual(self.client.get(link).status_code, 409)

    def test_scope_is_rechecked_for_every_retained_member(self):
        self.staff('IT', branch='Embu')
        link = self.link()
        for change in ('branch', 'group', 'missing'):
            with self.subTest(change=change):
                hidden = self.case(national_id='70000002', branch='Nakuru' if change == 'branch' else 'Embu')
                if change == 'group':
                    hidden.group_configuration = self.other
                    hidden.save(update_fields=['group_configuration'])
                hidden_id = str(hidden.pk)
                if change == 'missing':
                    hidden.delete()
                self.document.farmer_ids = [str(self.farmer.pk), hidden_id]
                self.document.save(update_fields=['farmer_ids'])
                response = self.client.get(link)
                self.assertEqual(response.status_code, 404, response.content)
                self.assertNotIn('Content-Disposition', response)

    def test_revocation_and_inactive_actor_invalidate_existing_links(self):
        officer = self.staff('IT')
        link = self.link()
        officer.is_active = False
        officer.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(link).status_code, 403)
        officer.is_active = True
        officer.save(update_fields=['is_active'])
        with governed_access_grant_mutation('Synthetic download access revocation'):
            AccessGrant.objects.filter(user=officer, workflow='jawabu_portal').delete()
        self.assertEqual(self.client.get(link).status_code, 403)

    def test_other_workflow_does_not_authorize_and_unsigned_or_expired_links_fail(self):
        officer = self.staff('IT', workflow='tat_tracker')
        token = TimestampSigner(salt='portal-payment-workbook-download').sign(json.dumps({
            'document_id': str(self.document.pk), 'version': self.document.version,
            'checksum': sha256(bytes(self.document.file_content)).hexdigest(), 'user_id': str(officer.pk),
        }))
        path = reverse('portal_payment_workbook_download', args=[token])
        self.assertEqual(self.client.get(path).status_code, 403)
        tampered = reverse('portal_payment_workbook_download', args=[token+'tampered'])
        self.assertEqual(self.client.get(tampered).status_code, 404)
        with patch('django.core.signing.time.time', return_value=timezone.now().timestamp()+901):
            self.assertEqual(self.client.get(path).status_code, 404)


@skipUnless(os.environ.get('RUN_ORDER_REPAIRS') == '1', 'Opt-in native order repair check')
@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class OrderRepairBrowserTests(LegacyHTTPMixin, StaticLiveServerTestCase):
    server_thread_class = archive.SerialPortalServer
    host = '127.0.0.1'
    port = 8002
    case = archive.OrderArchiveTests.case
    attach = archive.OrderArchiveTests.attach

    def test_order_details_layout_downloads_and_signed_scan_refresh(self):
        self.sequence = OrderSequenceState.objects.create(group_configuration=self.group, partner='HB', next_number=10)
        book = Workbook()
        book.active.append(['Synthetic retained workbook'])
        stream = BytesIO()
        book.save(stream)
        workbook = stream.getvalue()
        from django.db import transaction
        with transaction.atomic():
            batch = retain_finalized_requisition(group_configuration=self.group, fulfillment_partner='HB',
                order_number='HB-10', version=1, finalized_at=timezone.now(), finalized_by=self.actor,
                filename='Synthetic order HB-10.xlsx', file_content=workbook,
                content_checksum=sha256(workbook).hexdigest(), farmer_ids=[], requisition_date=date(2026, 11, 23))
            claim_number(self.sequence, batch, actor=self.actor, request_id='native-repair-order')
        farmer = self.attach(batch)
        # Retained facts from the old legacy-continuation handler must not mask the signed handover.
        farmer.source = 'portal_legacy'
        farmer.legacy_fulfillment_partner = 'HB'
        farmer.workflow_state = 'order'
        farmer.save(update_fields=['source', 'legacy_fulfillment_partner', 'workflow_state'])
        review_case = self.case(order_number='', national_id='70000100',
            customer_name='Synthetic stage review client', source='portal_legacy',
            legacy_fulfillment_partner='HB', workflow_state='jbl_visit')
        legacy = LegacyBatch.objects.create(group=self.group, namespace='synthetic-stage-review',
            source_hash='a'*64, created_by=self.actor)
        LegacyRow.objects.create(batch=legacy, source_sheet='Master Data', source_row=2,
            source_hash=legacy.source_hash, farmer=review_case, committed_at=timezone.now(),
            publication_ready=True, continuation_confirmed=True, values={},
            proposal={'fields':{}, 'state':'jbl_visit', 'outcome':'APPROVED'})
        additional = [self.case(national_id=str(70000010+i), customer_name=f'Synthetic Field Customer {i}',
            order_number=batch.order_number, requisition_batch=batch, county='Meru', sub_county='Training Area',
            village='Synthetic village') for i in range(3)]
        batch.farmer_ids += [str(item.pk) for item in additional]
        batch.save(update_fields=['farmer_ids'])
        RequisitionBatch.objects.create(group_configuration=self.group, order_number='HB-CANCELLED',
            status='cancelled', file_content=b'synthetic', requisition_date=date(2026, 12, 1))
        self.case(order_number='229', national_id='70000002', customer_name='Historical Beta Customer', requisition_date=date(2026, 12, 1))
        PaymentDocument.objects.create(order_number=batch.order_number, payment_number='89', status='final',
            filename='Synthetic payment 89.xlsx', file_content=workbook, farmer_ids=[str(farmer.pk)])
        DocumentSignoffPolicy.objects.update_or_create(document_type='requisition',
            defaults={'approval_role':'IT', 'approval_roles':['IT'], 'is_active':True})
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        scan = BytesIO()
        writer.write(scan)
        attempts = []
        def storage_upload(*args, **kwargs):
            attempts.append(True)
            if len(attempts) == 1:
                raise RuntimeError('Synthetic provider unavailable')
            return 'synthetic-scan', 'https://drive.google.com/file/d/synthetic-scan/view'
        with patch('core.services.order_approval.GoogleDriveMediaStorage', return_value=SimpleNamespace(upload=storage_upload)), \
                patch('core.services.portal_publication.reserve_farmer_publication'):
            result = subprocess.run(['node', str(Path(settings.BASE_DIR) / 'scripts/test_portal_order_repairs.js')],
                input=json.dumps(dict(origin=self.live_server_url, initData=self.headers['HTTP_X_TELEGRAM_INIT_DATA'],
                    order_id=str(batch.pk), review_case_id=str(review_case.pk),
                    review_write_url=reverse('portal_complete_jbl_visit', args=[review_case.pk]),
                    filename=batch.filename, payment_filename='Synthetic payment 89.xlsx',
                    workbook=base64.b64encode(workbook).decode(), scan=base64.b64encode(scan.getvalue()).decode(),
                    artifacts=str(Path(settings.BASE_DIR) / 'test-results/order-repairs-native'))),
                capture_output=True, text=True, timeout=180, cwd=settings.BASE_DIR)
        self.assertEqual(result.returncode, 0, result.stdout + '\n' + result.stderr)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(DocumentPhysicalSignoff.objects.filter(requisition_batch=batch).count(), 1)
        self.assertEqual(DocumentPhysicalSignoff.objects.get(requisition_batch=batch).status, 'signed_approved')
