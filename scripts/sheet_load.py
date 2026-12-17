"""Run with manage.py test scripts.sheet_load on an isolated PostgreSQL test database."""
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from requests.exceptions import ReadTimeout

from complaint_publications.services import queue_sheet, queued_operations
from complaint_publications.worker import publish
from core.models import (IntegrationCircuitState, GroupSheetConfiguration, IntegrationOperation as Job,
                         JawabuFarmerMaster, LiveSheetRecordChange)
from core.services import complaint_cases as cases
from core.services.group_config import GroupConfig
from core.services.external_resilience import remaining_external_seconds
from core.services.jawabu_master import MASTER_SYSTEM_HEADERS
from core.services.portal_publication import (MASTER_OPERATION, attempt_publication,
                                              reserve_farmer_publication, queued_publication_operations)
from core.services.sheets import GoogleSheetsService
from core.tests import FakeMasterDataSheet, FakeJawabuService
from core import tests_complaint_cases as fixtures
from core.tests_correction_publication import Worksheet


class Register(Worksheet):
    delay = 0
    fault = None

    def call(self, mode):
        self.calls[mode] += 1
        if self.delay:
            timeout = remaining_external_seconds(10)
            time.sleep(min(self.delay, timeout))
            if self.delay > timeout:
                raise ReadTimeout('simulated response exceeded request budget')

    def row_values(self, number, **kwargs):
        self.call('reads')
        return super().row_values(number)

    def get_all_values(self):
        self.call('reads')
        return [list(row) for row in self.rows]

    def batch_get(self, ranges, **kwargs):
        self.call('reads')
        if ranges == ['B2:B']:
            return [[[row[1] for row in self.rows[1:]]]]
        if ranges and all(area[0].isdigit() for area in ranges):
            return [[list(self.rows[int(area.split(':')[0])-1])] for area in ranges]
        if ranges == ['1:1', 'B:B']:
            return [[self.rows[0]], [[v] for v in self.col_values(2)]]
        return [[list(self.rows[int(area[1:].split(':')[0])-1])] for area in ranges]

    def batch_update(self, body):
        self.call('writes')
        self.peak = max(self.peak, len(json.dumps(body).encode()))
        if self.fault == 'quota':
            error = RuntimeError('synthetic')
            error.status_code = 429
            error.headers = {'Retry-After': '120'}
            raise error
        for item in body['requests']:
            number = item['updateCells']['start']['rowIndex']
            while len(self.rows) <= number:
                self.rows.append([''] * len(self.rows[0]))
        super().batch_update(body)
        if self.fault == 'timeout':
            raise ReadTimeout('lost acknowledgement')


def report(label, n, durations, **extra):
    print('LOAD', label, n, 'seconds', round(sum(durations), 3), 'p95_ms',
          round(sorted(durations)[(95*len(durations)-1)//100]*1000), extra, flush=True)


class Synthetic:
    def setUp(self):
        assert connection.vendor == 'postgresql' and connection.settings_dict['NAME'].startswith('test_')
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('offline only')))
        self.config = GroupConfig(group_id='-100100', sheet_id='test', sheet_name='Complaints', workflow={'type':'case'})
        GroupSheetConfiguration.objects.create(group_id='-100100', sheet_id='test', sheet_name='Complaints', workflow={'type':'case'})
        self.service = GoogleSheetsService(sheet_schema={'schema_version': 2})
        self.sheet = Register(self.service.sheet_columns, ['']*len(self.service.sheet_columns))
        self.sheet.rows.pop()
        self.sheet.calls = Counter()
        self.sheet.peak = 0
        self.service._sheet = self.sheet
        self.service._initialized = True
        self.enterContext(patch.object(cases, 'get_sheets_service', return_value=self.service))

    def seed(self, n, new=False):
        self.expected = {}
        for i in range(n):
            case = fixtures.ComplaintCaseServiceTests.create_case(self, '-100100', f'LOAD-{i}')
            case.customer_name = f'SYNTHETIC {i}'
            case.synced_to_sheets = not new
            case.save()
            queue_sheet(self.config, case)
            ref = cases.ensure_case_control(case).reference_number
            self.expected[ref] = case.customer_name
            if not new:
                row = ['']*len(self.service.sheet_columns)
                row[1] = ref
                self.sheet.rows.append(row)

    def drain(self, size=10):
        durations = []
        for _ in range(len(self.expected)+1):
            t = time.perf_counter()
            jobs = list(queued_operations()[:size])
            if not jobs:
                break
            publish(jobs[0], batch=jobs[1:])
            durations.append(time.perf_counter()-t)
        self.verify()
        report(self._testMethodName, len(self.expected), durations, **self.sheet.calls, peak_bytes=self.sheet.peak)

    def verify(self):
        self.assertEqual(Job.objects.filter(status='succeeded').count(), len(self.expected))
        self.assertEqual(len(self.sheet.rows), len(self.expected)+1)
        idx = self.service.sheet_columns.index('Customer Name')
        self.assertEqual({row[1]:row[idx] for row in self.sheet.rows[1:]}, self.expected)


class Burst(Synthetic, TestCase):
    def test_bulk(self):
        self.seed(5000)
        self.drain(101)

    def test_scheduled_batch_and_reconciliation(self):
        from django.core.management import call_command
        from sheet_publications.reconcile import sample
        self.seed(20)
        self.enterContext(patch.object(GoogleSheetsService, 'get_instance', return_value=self.service))
        call_command('drain_sheet_publications', '--apply')
        self.verify()
        self.assertEqual(self.sheet.calls['writes'], 2)
        self.assertEqual(self.sheet.calls['reads'], 5)
        self.assertEqual(sample()['matched'], 10)
        for row in self.sheet.rows[1:]:
            row[self.service.sheet_columns.index('Customer Name')] = 'MANUAL'
        self.assertEqual(sample()['review'], 10)
        self.assertEqual(self.sheet.calls['writes'], 2)

    def test_individual(self):
        self.seed(100)
        self.drain(1)

    def test_new(self):
        self.seed(500, new=True)
        self.drain(101)
        self.assertEqual(self.sheet.calls['writes'], 50)

    def test_slow(self):
        self.seed(30)
        self.sheet.delay = 0.8
        self.drain()

    def test_heartbeat_budget(self):
        self.seed(10)
        jobs = list(queued_operations())
        self.sheet.delay = 2.6
        start = time.perf_counter()
        publish(jobs[0], seconds=10, batch=jobs[1:])
        print('LOAD slow heartbeat', round(time.perf_counter()-start, 2),
              Counter(Job.objects.values_list('status', flat=True)), flush=True)
        self.assertEqual(Job.objects.filter(status='retryable_failure').count(), 1)
        self.assertEqual(Job.objects.filter(status='pending').count(), 9)
        self.sheet.delay = 0
        Job.objects.update(next_retry_at=None)
        self.drain()

    def test_read_quota(self):
        self.seed(260)
        original = self.sheet.call
        def limited(mode):
            original(mode)
            if mode == 'reads' and self.sheet.calls[mode] > 60:
                error = RuntimeError('synthetic read quota')
                error.status_code = 429
                raise error
        self.sheet.call = limited
        for _ in range(30):
            jobs = list(queued_operations()[:10])
            if not jobs:
                break
            publish(jobs[0], batch=jobs[1:])
            if IntegrationCircuitState.objects.filter(status='open').exists():
                break
        print('LOAD quota stop', dict(self.sheet.calls), Counter(Job.objects.values_list('status', flat=True)), flush=True)
        self.assertTrue(IntegrationCircuitState.objects.filter(status='open').exists())
        self.assertFalse(Job.objects.filter(status='dead_letter').exists())
        self.sheet.call = original
        # Advance only the isolated test database's retry and circuit deadlines.
        IntegrationCircuitState.objects.update(next_probe_at=timezone.now())
        Job.objects.update(next_retry_at=None)
        self.drain()

    def test_failures(self):
        self.seed(20)
        for mode in ['quota', 'timeout']:
            self.sheet.fault = mode
            jobs = list(queued_operations()[:10])
            publish(jobs[0], batch=jobs[1:])
            jobs[0].refresh_from_db()
            self.assertEqual(jobs[0].status, 'retryable_failure')
            if mode == 'quota':
                self.assertGreater((jobs[0].next_retry_at-timezone.now()).total_seconds(), 115)
        self.sheet.fault = None
        Job.objects.update(next_retry_at=None)
        self.drain()


class Race(Synthetic, TransactionTestCase):
    def test_shared_limit(self):
        from sheet_publications.quota import QuotaWait, background, metered, reserve, usage
        barrier = Barrier(10, timeout=20)
        def worker(_):
            try:
                barrier.wait()
                with background(), metered():
                    for i in range(10):
                        try:
                            reserve('writes')
                        except QuotaWait:
                            return i
                    return 10
            finally:
                connections.close_all()
        with ThreadPoolExecutor(10) as pool:
            self.assertEqual(sum(pool.map(worker, range(10))), 48)
        self.assertEqual(usage()['writes'], 48)

    def test_ten_workers(self):
        self.seed(40)
        self.sheet.delay = 0.025
        barrier = Barrier(10, timeout=20)
        def worker(_):
            try:
                jobs = list(queued_operations()[:10])
                barrier.wait()
                publish(jobs[0], batch=jobs[1:])
            finally:
                connections.close_all()
        with ThreadPoolExecutor(10) as pool:
            list(pool.map(worker, range(10)))
        self.assertEqual(self.sheet.calls['writes'], 1)
        self.drain()


class Portal(TestCase):
    @override_settings(PORTAL_PUBLICATION_MIN_SPACING_SECONDS=0)
    def test_orders(self):
        from core.services.portal_publication import INTERNAL_ORDER_OPERATION as kind
        group = GroupSheetConfiguration.objects.create(group_id='-202', sheet_id='test', sheet_name='Orders',
            workflow={'type':'jawabu','internal_order_sync_enabled':True, 'internal_order_sheet_id':'test',
                      'internal_order_sheet_name':'Orders','internal_order_header_row':3,'internal_order_data_start_row':5})
        headers = ['ORDER RECORD ID', 'Duplicate Key', 'CUSTOMER NAME', 'VILLAGE']
        sheet = FakeMasterDataSheet(headers)
        sheet.values = [[], [], headers, []]
        self.enterContext(patch.object(GoogleSheetsService, 'get_instance', return_value=FakeJawabuService(sheet)))
        for i in range(2):
            farmer = JawabuFarmerMaster.objects.create(group_configuration=group, customer_name=f'SYNTHETIC {i}',
                duplicate_key=f'test-{i}', county='Kiambu', village=f'ZONE {i}')
            sheet.values.append([f'ORDER-{i}', farmer.duplicate_key, '', ''])
            LiveSheetRecordChange.objects.create(group_configuration=group, group_id=group.group_id,
                sheet_id=group.sheet_id, sheet_tab='Orders', row_number=i+5,
                record_key=farmer.duplicate_key, action='create', status='success')
            old = reserve_farmer_publication(farmer, deduplication_namespace='previous', operation_types=[kind])[0]
            old.status = Job.STATUS_SUCCEEDED
            old.metadata['result'] = {'action': kind}
            old.save()
            reserve_farmer_publication(farmer, operation_types=[kind])
        result = attempt_publication(queued_publication_operations().first(), batch_limit=10)
        self.assertEqual(result.get('batch_size'), 2)
        self.assertEqual([row[3] for row in sheet.values[4:]], ['ZONE 0', 'ZONE 1'])

    @override_settings(PORTAL_PUBLICATION_MIN_SPACING_SECONDS=0)
    def test_edits(self):
        assert connection.vendor == 'postgresql' and connection.settings_dict['NAME'].startswith('test_')
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('offline only')))
        group = GroupSheetConfiguration.objects.create(group_id='-200', sheet_id='test', sheet_name='Master Data',
            workflow={'type':'jawabu','master_sync_enabled':True, 'master_sheet_id':'test',
                      'master_sheet_name':'Master Data','master_header_row':3,'master_data_start_row':5})
        headers = ['No.', 'Case ID', 'Customer Name', 'Unit Number', 'Serial No', 'HB Deposit Date',
                   'Village', *MASTER_SYSTEM_HEADERS]
        sheet = FakeMasterDataSheet(headers)
        sheet.values = [[], [], headers, []]
        self.enterContext(patch.object(GoogleSheetsService, 'get_instance', return_value=FakeJawabuService(sheet)))
        n = 100
        for i in range(n):
            farmer = JawabuFarmerMaster.objects.create(group_configuration=group, customer_name=f'SYNTHETIC {i}',
                                                       county='Kiambu', village=f'ZONE {i}')
            row = [''] * len(headers)
            row[headers.index('Master Record ID')] = str(farmer.pk)
            sheet.values.append(row)
            LiveSheetRecordChange.objects.create(group_configuration=group, group_id=group.group_id,
                sheet_id=group.sheet_id, sheet_tab='Master Data', row_number=i+5,
                record_key=str(farmer.pk), action='create', status='success')
            old = reserve_farmer_publication(farmer, deduplication_namespace='previous', operation_types=[MASTER_OPERATION])[0]
            old.status = Job.STATUS_SUCCEEDED
            old.metadata['result'] = {'action': MASTER_OPERATION}
            old.save()
            reserve_farmer_publication(farmer, operation_types=[MASTER_OPERATION])
        durations = []
        for _ in range(n):
            t = time.perf_counter()
            leader = queued_publication_operations().first()
            if not leader:
                break
            outcome = attempt_publication(leader, batch_limit=10)
            self.assertFalse(outcome.get('error'))
            durations.append(time.perf_counter()-t)
        self.assertEqual(Job.objects.filter(status='succeeded').count(), n*2)
        self.assertEqual(LiveSheetRecordChange.objects.filter(action='update').count(), n)
        self.assertEqual([row[headers.index('Village')] for row in sheet.values[4:]], [f'ZONE {i}' for i in range(n)])
        report('portal', n, durations, writes=len(sheet.spreadsheet.requests))
        from sheet_publications.reconcile import sample
        self.assertEqual(sample()['matched'], 10)
        for row in sheet.values[4:]:
            row[headers.index('Village')] = 'MANUAL'
        self.assertEqual(sample()['review'], 10)
        self.assertEqual(len(sheet.spreadsheet.requests), 10)

