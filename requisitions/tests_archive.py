"""Order discovery and cancellation through signed Portal routes."""
import json
import os
from time import perf_counter
from unittest import skipUnless
from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from datetime import date
from hashlib import sha256
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from core.models import JawabuFarmerMaster, RequisitionBatch, DocumentPhysicalSignoff
from core.tests_telegram_authentication import BOT_TOKEN
from portal_legacy.tests import LegacyHTTPMixin
from requisitions.models import OrderSequenceState
from requisitions.tests import UnsignedFinanceWorkspaceTests


@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class OrderArchiveTests(LegacyHTTPMixin, TestCase):
    order = UnsignedFinanceWorkspaceTests.order
    sign = UnsignedFinanceWorkspaceTests.sign

    def setUp(self):
        super().setUp()
        self.sequence = OrderSequenceState.objects.create(group_configuration=self.group, partner='HB', next_number=10)

    def case(self, **values):
        return JawabuFarmerMaster.objects.create(group_configuration=self.group,
            customer_name=values.pop('customer_name', 'Synthetic Alpha Customer'),
            national_id=values.pop('national_id', '70000001'), primary_phone='254700000001',
            branch=values.pop('branch', 'Embu'), county=values.pop('county', 'Meru'),
            credit_decision='Approved', final_decision='Approved', status='active', **values)

    def get(self, route, args=(), **query):
        return self.client.get(reverse(route, args=args), query, **self.headers)

    def attach(self, batch, **values):
        farmer = self.case(order_number=batch.order_number, requisition_batch=batch,
                           requisition_date=batch.requisition_date, workflow_state='invoice', **values)
        batch.farmer_ids = [str(farmer.pk)]
        batch.save(update_fields=['farmer_ids'])
        return farmer

    def test_search_native_and_legacy_before_pagination(self):
        native = self.order()
        farmer = self.attach(native)
        historical = self.case(order_number='229', customer_name='Historical Beta Customer', national_id='70000002')
        for term in ('HB-10', '10', 'Customer Alpha', '70000001', '254700000001'):
            result = self.get('portal_requisition_batches', search=term).json()
            self.assertIn(str(native.pk), [r['id'] for r in result['batches']])
        row = self.get('portal_requisition_batches', search='Beta').json()['batches'][0]
        self.assertTrue(row['is_legacy'])
        self.assertEqual(row['reference'], f'legacy:{historical.pk}')
        self.assertFalse(row['can_cancel'])
        detail = self.get('portal_requisition_batch_detail', [row['reference']])
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()['batch']['farmers'][0]['id'], str(historical.pk))
        self.assertEqual(self.get('portal_requisition_batch_detail', ['229']).status_code, 200)
        page = self.get('portal_order_detail_screen', [row['reference']], search='Beta')
        self.assertContains(page, 'Back to Order Details')
        fragment = self.get('portal_requisition_batches_fragment', search='Beta')
        self.assertContains(fragment, 'Legacy')
        self.assertNotContains(fragment, 'Synthetic Alpha Customer')

    def test_cancel_returns_case_in_correct_partner_queue_and_retains_membership(self):
        batch = self.order()
        farmer = self.attach(batch)
        with patch('core.services.portal_publication.reserve_farmer_publication'):
            response = self.client.post(reverse('portal_requisition_batch_cancel', args=[str(batch.pk)]),
                json.dumps({'expected_version': 1, 'client_request_id': 'archive-cancel'}),
                content_type='application/json', **self.headers)
        self.assertEqual(response.status_code, 200, response.content)
        for _ in range(2):
            result = self.get('portal_requisition_queue', partner='HB').json()
            self.assertIn(str(farmer.pk), [f['id'] for f in result['farmers']])
        detail = self.get('portal_requisition_batch_detail', [str(batch.pk)]).json()['batch']
        self.assertEqual(detail['status_label'], 'Cancelled')
        self.assertEqual(detail['status_colour'], 'red')
        self.assertEqual(detail['farmers'][0]['id'], str(farmer.pk))
        replacement = self.order()
        farmer.refresh_from_db()
        farmer.requisition_batch = replacement
        farmer.order_number = replacement.order_number
        farmer.save(update_fields=['order_number', 'requisition_batch'])
        self.assertEqual(self.get('portal_requisition_batch_detail', [str(batch.pk)]).json()['batch']['farmers'][0]['id'], str(farmer.pk))

    def test_status_filter_is_applied_before_pagination_and_matches_fragment(self):
        active = self.order()
        self.attach(active)
        historical = self.case(order_number='229', national_id='70000002')
        for number in range(31):
            RequisitionBatch.objects.create(group_configuration=self.group, order_number=f'HB-CANCEL-{number}',
                status='cancelled', file_content=b'synthetic', requisition_date=date(2026, 12, 1))
        for status, expected in [('active', 1), ('legacy', 1), ('cancelled', 31), ('all', 33)]:
            with self.subTest(status=status):
                data = self.get('portal_requisition_batches', status=status).json()
                self.assertEqual(data['pagination']['total'], expected)
                fragment = self.get('portal_requisition_batches_fragment', status=status)
                if status == 'active':
                    self.assertEqual(data['batches'][0]['id'], str(active.pk))
                    self.assertContains(fragment, 'Order HB-10')
                elif status == 'legacy':
                    self.assertEqual(data['batches'][0]['reference'], f'legacy:{historical.pk}')
                    self.assertContains(fragment, 'Historical &middot; Legacy')
                elif status == 'cancelled':
                    self.assertContains(fragment, 'status=cancelled')
                    self.assertEqual(len(self.get('portal_requisition_batches', status=status, page=2).json()['batches']), 1)
        searched = self.get('portal_requisition_batches', status='active', search='Alpha').json()['batches']
        self.assertEqual([row['id'] for row in searched], [str(active.pk)])
        self.assertIn('status=active', searched[0]['detail_url'])
        self.staff('IT', branch='Nakuru')
        self.assertEqual(self.get('portal_requisition_batches', status='active').json()['batches'], [])

    def test_scan_retention_blocks_cancel_even_before_acceptance(self):
        from requisitions.services import cancel_order
        for state in ('upload_pending', 'upload_failed', 'signed_approved', 'rejected'):
            batch = RequisitionBatch.objects.create(group_configuration=self.group, order_number='HB-'+state,
                file_content=b'synthetic', content_checksum=sha256(b'synthetic').hexdigest())
            DocumentPhysicalSignoff.objects.create(document_type='requisition', requisition_batch=batch,
                source_version=batch.version, source_checksum=batch.content_checksum, source_filename='synthetic.xlsx',
                source_content_type=batch.content_type, scan_checksum='a'*64, scan_filename='synthetic.pdf',
                scan_content_type='application/pdf', uploaded_by=self.actor, status=state)
            with self.assertRaisesMessage(ValueError, 'cannot be cancelled'):
                cancel_order(batch.pk, expected_version=batch.version, actor=self.actor, request_id='cancel-'+state)
            detail = self.get('portal_requisition_batch_detail', [str(batch.pk)]).json()['batch']
            self.assertFalse(detail['can_cancel'])

    def test_scope_and_revocation_cover_native_and_legacy(self):
        batch = self.order()
        self.attach(batch, branch='Nakuru')
        legacy = self.case(order_number='229', branch='Nakuru')
        self.staff('IT', branch='Embu')
        self.assertEqual(self.get('portal_requisition_batches').json()['batches'], [])
        self.assertIn(self.get('portal_requisition_batch_detail', [str(batch.pk)]).status_code, (403,404))
        self.assertIn(self.get('portal_requisition_batch_detail', [f'legacy:{legacy.pk}']).status_code, (403,404))
        self.staff('IT', workflow='tat_tracker')
        self.assertEqual(self.get('portal_requisition_batches').status_code, 403)

    def test_native_and_legacy_same_number_and_separate_legacy_groups(self):
        batch = self.order()
        self.attach(batch)
        legacy = self.case(order_number=batch.order_number)
        other = self.case(order_number='229', customer_name='Other group')
        other.group_configuration = self.other
        other.save(update_fields=['group_configuration'])
        self.case(order_number='229')
        rows = self.get('portal_requisition_batches').json()['batches']
        self.assertEqual(len([r for r in rows if r['order_number']==batch.order_number]), 2)
        self.assertEqual(self.get('portal_requisition_batch_detail', ['229']).status_code, 409)
        row = next(r for r in rows if r['reference']==f'legacy:{legacy.pk}')
        self.assertEqual(len(self.get('portal_requisition_batch_detail', [row['reference']]).json()['batch']['farmers']), 1)

    def test_retained_upload_locks_cancellation_through_api(self):
        from io import BytesIO
        from pypdf import PdfWriter
        from django.core.files.uploadedfile import SimpleUploadedFile
        from core.models import DocumentSignoffPolicy
        batch=self.order()
        self.attach(batch)
        DocumentSignoffPolicy.objects.update_or_create(document_type='requisition',
            defaults={'approval_role':'IT','approval_roles':['IT'],'is_active':True})
        writer=PdfWriter()
        writer.add_blank_page(width=100,height=100)
        stream=BytesIO()
        writer.write(stream)
        def upload():
            return self.client.post(f'/api/portal/document-signoffs/requisition/{batch.pk}/upload/', {
                'signed_scan':SimpleUploadedFile('synthetic-signed.pdf',stream.getvalue(),content_type='application/pdf'),
                'attested_complete':'true','expected_version':batch.version,'expected_source_checksum':batch.content_checksum,
            }, HTTP_IDEMPOTENCY_KEY='signed-upload-boundary', **self.headers)
        with patch('core.services.document_signoffs._upload_to_drive', side_effect=lambda signoff, **kw:signoff):
            first=upload()
            self.assertIn(first.status_code,(200,202),first.content)
            self.assertTrue(first.json()['pending_retry'])
            self.assertIn(upload().status_code,(200,202))
        self.assertEqual(DocumentPhysicalSignoff.objects.filter(requisition_batch=batch).count(),1)
        response=self.client.post(reverse('portal_requisition_batch_cancel',args=[str(batch.pk)]),
            json.dumps({'expected_version':batch.version,'client_request_id':'cancel-after-upload'}),
            content_type='application/json',**self.headers)
        self.assertEqual(response.status_code,409)
        detail=self.get('portal_requisition_batch_detail',[str(batch.pk)]).json()['batch']
        self.assertEqual(detail['status_label'],'Signed copy pending')
        self.assertFalse(detail['can_cancel'])

    def test_search_matches_clients_outside_first_page(self):
        for number in range(12):
            RequisitionBatch.objects.create(group_configuration=self.group, order_number=f'HB-{number+100}',
                requisition_date=date(2026,12,1), farmer_ids=[])
        batch=self.order()
        self.attach(batch)
        result=self.get('portal_requisition_batches', search='Customer Alpha').json()
        self.assertEqual(len(result['batches']),1)
        self.assertEqual(result['batches'][0]['id'],str(batch.pk))

    def test_order_location_filters_can_match_different_members(self):
        batch = self.order()
        first = self.attach(batch, county='Meru', branch='Embu')
        second = self.case(order_number=batch.order_number, requisition_batch=batch,
            county='Nakuru', branch='Nairobi', national_id='70000002')
        batch.farmer_ids = [str(first.pk), str(second.pk)]
        batch.save(update_fields=['farmer_ids'])
        result = self.get('portal_requisition_batches', county='Meru', branch='Nairobi').json()
        self.assertEqual([row['id'] for row in result['batches']], [str(batch.pk)])

    def test_one_inaccessible_member_hides_the_entire_order(self):
        batch = self.order()
        first = self.attach(batch)
        hidden = self.case(order_number=batch.order_number, requisition_batch=batch,
            branch='Nakuru', national_id='70000002')
        batch.farmer_ids = [str(first.pk), str(hidden.pk)]
        batch.save(update_fields=['farmer_ids'])
        self.case(order_number='229', national_id='70000003')
        self.case(order_number='229', branch='Nakuru', national_id='70000004')
        self.staff('IT', branch='Embu')
        for term in ('', batch.order_number, first.customer_name, '229'):
            result = self.get('portal_requisition_batches', search=term).json()
            self.assertEqual(result['batches'], [])
            self.assertEqual(result['pagination']['total'], 0)

    def test_only_the_requested_page_is_serialized_in_the_original_order(self):
        from core.api import portal_views
        batches = RequisitionBatch.objects.bulk_create([
            RequisitionBatch(group_configuration=self.group, order_number=f'HB-SYNTHETIC-{n}',
                requisition_date=date(2026, 12, 1), file_content=b'synthetic-workbook') for n in range(31)])
        expected = [str(batch.pk) for batch in sorted(batches,
            key=lambda batch: (batch.requisition_date, batch.updated_at, batch.order_number), reverse=True)]
        for page, ids in [(1, expected[:30]), (2, expected[30:])]:
            with patch.object(portal_views, '_serialize_batch', wraps=portal_views._serialize_batch) as serialize:
                response = self.get('portal_requisition_batches', page=page).json()
            self.assertEqual([row['id'] for row in response['batches']], ids)
            self.assertEqual(response['pagination']['total'], 31)
            self.assertEqual(serialize.call_count, len(ids))

    def test_scope_is_rechecked_after_page_cases_are_loaded(self):
        from core.api import portal_views
        batch = self.order()
        farmer = self.attach(batch)
        self.staff('IT', branch='Embu')
        paginate = portal_views._paginate_list

        def move_scope(*args, **kwargs):
            page = paginate(*args, **kwargs)
            JawabuFarmerMaster.objects.filter(pk=farmer.pk).update(branch='Nakuru')
            return page

        with patch.object(portal_views, '_paginate_list', side_effect=move_scope):
            response = self.get('portal_requisition_batches')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['batches'], [])

    def test_membership_changes_during_the_list_read_cannot_expose_a_new_case(self):
        from core.api import portal_views
        batch = self.order()
        farmer = self.attach(batch)
        hidden = self.case(branch='Nakuru', national_id='70000002')
        self.staff('IT', branch='Embu')
        paginate = portal_views._paginate_list

        def change_membership(*args, **kwargs):
            page = paginate(*args, **kwargs)
            RequisitionBatch.objects.filter(pk=batch.pk).update(farmer_ids=[str(farmer.pk), str(hidden.pk)])
            return page

        with patch.object(portal_views, '_paginate_list', side_effect=change_membership):
            response = self.get('portal_requisition_batches')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['batches'], [])

    def test_preview_membership_and_missing_case_ids_preserve_list_membership(self):
        from uuid import uuid4
        legacy = self.case(order_number='229')
        RequisitionBatch.objects.create(group_configuration=self.group, order_number='229',
            farmer_ids=[str(legacy.pk)], status='preview')
        self.assertEqual(self.get('portal_requisition_batches').json()['batches'], [])
        batch = self.order()
        farmer = self.attach(batch)
        batch.farmer_ids.append(str(uuid4()))
        batch.save(update_fields=['farmer_ids'])
        result = self.get('portal_requisition_batches').json()['batches']
        self.assertEqual([row['id'] for row in result], [str(batch.pk)])
        self.assertEqual([row['id'] for row in result[0]['farmers']], [str(farmer.pk)])

    def test_page_work_does_not_grow_with_off_page_orders(self):
        from core.api import portal_views
        batch = self.order()
        self.attach(batch)

        def measure():
            times, counts, serialized = [], [], []
            for _ in range(3):
                with patch.object(portal_views, '_serialize_batch', wraps=portal_views._serialize_batch) as serialize:
                    with CaptureQueriesContext(connection) as queries:
                        start = perf_counter()
                        response = self.get('portal_requisition_batches', search='Alpha')
                        times.append(round((perf_counter() - start) * 1000, 2))
                self.assertEqual(response.status_code, 200)
                self.assertEqual([row['id'] for row in response.json()['batches']], [str(batch.pk)])
                counts.append(len(queries))
                serialized.append(serialize.call_count)
            return {'ms': times, 'queries': counts, 'serialized': serialized}

        small = measure()
        for number in range(60):
            other = RequisitionBatch.objects.create(group_configuration=self.group,
                order_number=f'HB-SYNTHETIC-{number}', file_content=b'synthetic-workbook' * 512)
            self.attach(other, customer_name=f'Synthetic Other {number}', national_id=str(71000000 + number))
        large = measure()
        print('ORDER_LIST_MEASUREMENT ' + json.dumps({'small': small, 'large': large}))
        self.assertLessEqual(max(large['queries']), max(small['queries']) + 4)
        self.assertEqual(large['serialized'], [1, 1, 1])

    def test_inactive_actor_cannot_reopen_saved_details(self):
        batch=self.order()
        self.attach(batch)
        actor=self.staff('IT')
        self.assertEqual(self.get('portal_requisition_batch_detail',[str(batch.pk)]).status_code,200)
        actor.is_active=False
        actor.save(update_fields=['is_active'])
        self.assertIn(self.get('portal_requisition_batch_detail',[str(batch.pk)]).status_code,(401,403))


from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test.testcases import LiveServerThread, QuietWSGIRequestHandler
from django.core.servers.basehttp import WSGIServer


class SerialPortalServer(LiveServerThread):
    # SQLite acceptance uses one request at a time; PostgreSQL locking is a separate gate.
    def _create_server(self, connections_override=None):
        return WSGIServer((self.host, self.port), QuietWSGIRequestHandler, allow_reuse_address=False)



@skipUnless(os.environ.get('RUN_ORDER_BROWSER') == '1', 'Opt-in native Portal browser check')
@override_settings(TELEGRAM_BOT_TOKEN=BOT_TOKEN, PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True, SECURE_SSL_REDIRECT=False)
class OrderBrowserTests(LegacyHTTPMixin, StaticLiveServerTestCase):
    server_thread_class = SerialPortalServer
    host = '127.0.0.1'
    port = 8002
    order = OrderArchiveTests.order
    sign = OrderArchiveTests.sign
    case = OrderArchiveTests.case
    attach = OrderArchiveTests.attach

    def test_order_journey(self):
        import subprocess
        from pathlib import Path
        from django.conf import settings
        self.sequence = OrderSequenceState.objects.create(group_configuration=self.group, partner='HB', next_number=10)
        batch = self.order()
        batch.requisition_date = date(2026,11,23)
        batch.save(update_fields=['requisition_date'])
        self.attach(batch)
        legacy = self.case(order_number='229', customer_name='Historical Beta Customer', national_id='70000002', requisition_date=date(2026,12,1))
        from core.models import DocumentSignoffPolicy
        DocumentSignoffPolicy.objects.update_or_create(document_type='requisition', defaults={'approval_role':'IT','approval_roles':['IT'],'is_active':True})
        signed = self.order('HB-11')
        self.sign(signed)
        root = Path(settings.BASE_DIR)
        with patch('core.services.portal_publication.reserve_farmer_publication'):
            result = subprocess.run(['node', str(root/'scripts/test_portal_order_details.js')],
                input=json.dumps({'origin': self.live_server_url, 'initData': self.headers['HTTP_X_TELEGRAM_INIT_DATA'],
                    'artifacts':str(root/'test-results/order-details-native')}),
                text=True, capture_output=True, timeout=180, cwd=root)
        self.assertEqual(result.returncode, 0, result.stdout+'\n'+result.stderr)




@skipUnless(connection.vendor == 'postgresql', 'Requires dedicated local jbl_portal_test PostgreSQL')
class OrderScanLockTests(LegacyHTTPMixin, TransactionTestCase):
    order = OrderArchiveTests.order

    def test_upload_and_cancel_serialize_on_order(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from requisitions.services import cancel_order
        self.sequence=OrderSequenceState.objects.create(group_configuration=self.group,partner='HB',next_number=10)
        batch=self.order()
        locked,release=Event(),Event()
        def upload():
            try:
                with transaction.atomic():
                    current=RequisitionBatch.objects.select_for_update().get(pk=batch.pk)
                    DocumentPhysicalSignoff.objects.create(document_type='requisition',requisition_batch=current,
                        source_version=current.version,source_checksum=current.content_checksum,source_filename=current.filename,
                        source_content_type=current.content_type,scan_checksum='a'*64,scan_filename='synthetic.pdf',
                        scan_content_type='application/pdf',uploaded_by=self.actor,status='upload_pending')
                    locked.set()
                    if not release.wait(10): raise AssertionError('Upload lock timed out')
            finally: connections.close_all()
        def cancel():
            try:
                with self.assertRaisesMessage(ValueError,'scan has been uploaded'):
                    cancel_order(batch.pk,expected_version=1,actor=self.actor,request_id='concurrent-cancel')
            finally: connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as workers:
            first=workers.submit(upload)
            try:
                self.assertTrue(locked.wait(10))
                second=workers.submit(cancel)
            finally: release.set()
            first.result(timeout=15)
            second.result(timeout=15)
        batch.refresh_from_db()
        self.assertNotEqual(batch.status,'cancelled')
