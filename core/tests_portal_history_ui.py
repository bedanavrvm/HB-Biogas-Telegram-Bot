"""Opt-in signed Portal history and revisit interaction checks with synthetic data."""
import base64
from datetime import date, datetime, timezone as utc_timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import subprocess
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.utils import timezone
from openpyxl import Workbook

from core.models import (
    DocumentPhysicalSignoff, JawabuFarmerMaster, JawabuPipelineEvent, PaymentDocument,
    RequisitionBatch, WorkflowRoleCapability,
)
from core.services.workflow_capabilities import default_enabled_capability_keys
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin


@skipUnless(os.environ.get('RUN_PORTAL_HISTORY_UI') == '1', 'Opt-in native Portal UI journey')
@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True,
                   SECURE_SSL_REDIRECT=False, DEBUG=True)
class PortalHistoryRevisitBrowser(LegacyHTTPMixin, StaticLiveServerTestCase):
    host = '127.0.0.1'
    port = 8002

    def test_history_actions_and_revisit_read_only_boundaries(self):
        for role in ['JBL_OFFICER', 'CREDIT_ANALYST']:
            for key in default_enabled_capability_keys('jawabu_portal', role):
                WorkflowRoleCapability.objects.get_or_create(workflow='jawabu_portal', role=role,
                    capability_key=key, defaults={'effect':'allow'})
        workbook = Workbook()
        workbook.active.append(['Synthetic retained workbook'])
        stream = BytesIO()
        workbook.save(stream)
        content = stream.getvalue()
        orders = {}
        for index, (kind, number, status, partner) in enumerate([
            ('signed','HB-229','generated','HB'), ('cancelled','HB-229','cancelled','HB'),
            ('pending','HB-230','generated','HB'), ('legacy','ECO-42','generated','ECOCONSERVE'),
        ]):
            farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group,
                customer_name=f'SYNTHETIC DOCUMENT CASE {index}', branch='Embu',
                national_id=str(90000010+index), order_number=number)
            batch = RequisitionBatch.objects.create(group_configuration=self.group, order_number=number,
                status=status, fulfillment_partner=partner, version=index+1, farmer_ids=[str(farmer.pk)], farmer_count=1,
                requisition_date=date(2026,11,23), finalized_at=timezone.now() if kind!='legacy' else None,
                filename=f'Synthetic {kind}.xlsx', generated_by='Synthetic officer', file_content=content if kind!='legacy' else b'',
                content_checksum=sha256(content).hexdigest() if kind!='legacy' else '')
            orders[kind] = str(batch.pk)
            farmer.requisition_batch = batch
            farmer.save(update_fields=['requisition_batch'])
            if kind == 'signed':
                DocumentPhysicalSignoff.objects.create(document_type='requisition', requisition_batch=batch,
                    source_version=batch.version, source_checksum=batch.content_checksum, status='signed_approved',
                    uploaded_by=self.actor, approved_by=self.actor, approved_at=timezone.now(),
                    scan_checksum='a'*64, scan_filename='Synthetic signed.pdf', scan_content_type='application/pdf')
                payment_farmer = farmer
        for version,status in [(1,'pending_review'),(2,'final')]:
            PaymentDocument.objects.create(order_number='HB-229', payment_number='17', version=version,
                status=status, filename=f'Synthetic payment v{version}.xlsx', file_content=content,
                farmer_ids=[str(payment_farmer.pk)], row_count=1)
        deferred_at = datetime(2026,11,30,22,30,tzinfo=utc_timezone.utc)
        farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group, customer_name='SYNTHETIC REVISIT CLIENT',
            branch='Embu', national_id='90000100', primary_phone='0700000000', hbg_visit_date=date(2026,11,23),
            deposit_paid_hbg='5000', workflow_state='deferred', jbl_visit_status='Deferred / On Hold',
            jbl_visit_comment='Synthetic client is still unsure', deferred_stage='jbl_visit',
            deferred_at=deferred_at, deferred_until=date(2027,1,30))
        JawabuPipelineEvent.objects.create(farmer=farmer, action='jbl_visit_completed', stage_key='jbl_visit',
            occurred_at=deferred_at, new_values={'status':'Deferred / On Hold', 'reason_code':'d01'}, actor_user=self.actor)
        officer = self.staff('JBL_OFFICER', branch='Embu')
        officer_proof = self.headers['HTTP_X_TELEGRAM_INIT_DATA']
        self.staff('CREDIT_ANALYST', branch='Embu')
        reader_proof = self.headers['HTTP_X_TELEGRAM_INIT_DATA']
        self.bind(self.actor, 991001)
        event_count = JawabuPipelineEvent.objects.count()
        connect = socket.socket.connect

        def local_only(sock, address):
            if not isinstance(address,tuple) or address[0] not in {'127.0.0.1','localhost','::1'}:
                raise AssertionError('External provider access blocked')
            return connect(sock,address)

        with patch('socket.socket.connect',local_only):
            result = subprocess.run(['node', str(Path(settings.BASE_DIR)/'core/tests_browser/portal_history_revisit_native.cjs')],
                input=json.dumps({'origin':self.live_server_url, 'admin':self.headers['HTTP_X_TELEGRAM_INIT_DATA'],
                    'officer':officer_proof, 'reader':reader_proof, 'orders':orders, 'farmer':str(farmer.pk),
                    'workbook':base64.b64encode(content).decode()}), cwd=settings.BASE_DIR,
                text=True,capture_output=True,timeout=150)
        self.assertEqual(result.returncode,0,(result.stdout+result.stderr)[-5000:])
        farmer.refresh_from_db()
        self.assertEqual(farmer.workflow_state,'deferred')
        self.assertIsNone(farmer.jbl_visit_date)
        self.assertEqual(JawabuPipelineEvent.objects.count(),event_count)
        self.assertEqual(officer.access_grants.count(),1)
