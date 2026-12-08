"""Synthetic FCA projection, transport, disclosure and retry contracts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
import hashlib
import hmac
import importlib
import json
import logging
import time
from urllib.parse import urlencode, urlsplit
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db import connection, close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook
from pypdf import PdfReader

from core.models import (AccessControlPolicyState, AccessGrant, ComplianceAuditChainState, GroupSheetConfiguration,
                         JawabuFarmerMaster, JawabuPipelineEvent, UserProfile, WorkflowRoleCapability)
from core.services.telegram_identity import user_access
from . import documents, services as svc
from .models import Fca, FcaNumber
from .formatting import display_date


class Fixtures:
    def setUp(self):
        ComplianceAuditChainState.objects.get_or_create(singleton=1)
        self.group = GroupSheetConfiguration.objects.create(group_id='synthetic-fca-group', display_name='Synthetic FCA')
        self.officer = get_user_model().objects.create_user(username='fca-officer', first_name='Synthetic Officer')
        self.colleague = get_user_model().objects.create_user(username='fca-colleague', first_name='Synthetic Colleague')
        self.operations = get_user_model().objects.create_user(username='fca-operations')
        for index, (user, role) in enumerate([(self.officer, 'JBL_OFFICER'), (self.colleague, 'JBL_OFFICER'), (self.operations, 'OPERATIONS_ADMIN')], 900001):
            UserProfile.objects.create(user=user, telegram_id=str(index))
            AccessGrant.objects.create(user=user, workflow='jawabu_portal', role=role, group_configuration=self.group, branch='Synthetic Branch')
            for key in ['portal.fca.view'] + (['portal.fca.write'] if role == 'JBL_OFFICER' else []):
                WorkflowRoleCapability.objects.get_or_create(workflow='jawabu_portal', role=role, capability_key=key, defaults={'enabled': True, 'effect': 'allow'})
        self.farmer = JawabuFarmerMaster.objects.create(group_configuration=self.group, customer_name='Synthetic Client',
            national_id='00012345', primary_phone='254700000001', branch='Synthetic Branch', county='Synthetic County',
            hbg_visit_date=date(2026, 11, 23), sign_date='2026-11-23', deposit_paid_hbg=Decimal('5000.00'),
            workflow_state='jbl_visit', status='active')
        self.day = date(2026, 12, 4)

    def access(self, user=None):
        return user_access(user or self.officer, 'jawabu_portal')

    def body(self, **extra):
        return dict(visit_date=self.day.isoformat(), participant_ids=[self.officer.pk, self.colleague.pk],
                    rows=[dict(kind='appraisal', case_id=str(self.farmer.pk))], generate=True, **extra)

    def save(self, body=None, key='synthetic-fca-1', fca=None, user=None):
        user = user or self.officer
        return svc.save_plan(user, self.access(user), body or self.body(), key, fca.pk if fca else None)

    def event(self, day=None, action='jbl_visit_completed', **extra):
        values = dict(visit_date=(day or self.day).isoformat(), status='Visited, Awaiting Credit Analysis',
                      officer='Synthetic Officer', comment='approved is free text, not a credit decision', visit_occurred=True)
        values.update(extra)
        return JawabuPipelineEvent.objects.create(farmer=self.farmer, action=action, stage_key='jbl_visit', actor='Synthetic Officer', new_values=values)


class FcaServiceTests(Fixtures, TestCase):
    def test_deployment_grants_are_idempotent_and_refresh_open_clients(self):
        migration = importlib.import_module('portal_fca.migrations.0002_fca_capabilities')
        policies = WorkflowRoleCapability.objects.filter(workflow='jawabu_portal', capability_key__in=['portal.fca.view', 'portal.fca.write'])
        policies.delete()
        state, _ = AccessControlPolicyState.objects.get_or_create(singleton=1)
        version = state.version
        migration.seed(apps, None)
        self.assertEqual(policies.count(), 3)
        state.refresh_from_db()
        self.assertEqual(state.version, version + 1)
        migration.seed(apps, None)
        state.refresh_from_db()
        self.assertEqual(state.version, version + 1)
        migration.unseed(apps, None)
        self.assertFalse(policies.exists())
        state.refresh_from_db()
        self.assertEqual(state.version, version + 2)

    def test_deployment_grants_preserve_an_existing_explicit_denial(self):
        migration = importlib.import_module('portal_fca.migrations.0002_fca_capabilities')
        policy = WorkflowRoleCapability.objects.get(workflow='jawabu_portal', role='JBL_OFFICER', capability_key='portal.fca.write')
        policy.enabled, policy.effect = False, 'deny'
        policy.save()
        migration.seed(apps, None)
        migration.unseed(apps, None)
        policy.refresh_from_db()
        self.assertFalse(policy.enabled)
        self.assertEqual(policy.effect, 'deny')

    def test_planned_blanks_and_generation_does_not_change_case(self):
        before = JawabuFarmerMaster.objects.filter(pk=self.farmer.pk).values().get()
        self.event()
        fca = self.save(self.body(include_outcomes=False))
        self.assertEqual(fca.report['rows'][0]['status'], '')
        self.assertEqual(fca.report['rows'][0]['comments'], '')
        self.assertEqual(before, JawabuFarmerMaster.objects.filter(pk=self.farmer.pk).values().get())

    def test_actual_date_wins_over_late_entry_and_later_pipeline_status(self):
        self.event()
        self.farmer.credit_decision = 'Rejected'
        self.farmer.save(update_fields=['credit_decision'])
        fca = self.save(self.body(include_outcomes=True))
        row = fca.report['rows'][0]
        self.assertEqual(row['actual_date'], '2026-12-04')
        self.assertEqual(row['status'], 'Visited, Awaiting Credit Analysis')
        self.assertIn('free text', row['comments'])
        later = svc.visit_result(self.farmer, self.day + timedelta(days=1))
        self.assertEqual(later['status'], 'No visit logged')

    def test_rescheduled_and_no_visit_are_distinct(self):
        event = self.event(action='jbl_outcome_recorded', status='Rescheduled', visit_occurred=False, visit_date=None, comment='Not available')
        original_day = timezone.localtime(event.occurred_at).date()
        self.assertEqual(svc.visit_result(self.farmer, original_day)['status'], 'Rescheduled')
        self.assertEqual(svc.visit_result(self.farmer, original_day - timedelta(days=1))['status'], 'No visit logged')
        self.assertEqual(svc.visit_result(self.farmer, original_day)['actual_date'], '')

    def test_collection_manual_identity_amounts_and_comments_do_not_create_cases(self):
        row = dict(kind='collection', group_id=str(self.group.pk), branch='Synthetic Branch', product='',
                   name='Synthetic Collection', national_id='0004321', phone='0700000002', location='Synthetic Village',
                   balance='1000.01', target='500', collected='123.45', comments='Part paid; follow up 08/12/2026. approved paid rejected')
        body = self.body(include_outcomes=True)
        body['rows'].append(row)
        before = JawabuFarmerMaster.objects.count()
        fca = self.save(body)
        self.assertEqual(JawabuFarmerMaster.objects.count(), before)
        collection = fca.report['rows'][1]
        self.assertEqual(collection['collected'], '123.45')
        self.assertEqual(collection['national_id'], '0004321')
        self.assertNotIn('status', collection)
        self.assertEqual(fca.report['rows'][0]['status'], 'No visit logged')
        for invalid in ['-1', 'NaN', '1.001', 'Infinity']:
            with self.subTest(invalid=invalid), self.assertRaises(svc.FcaError):
                svc.money(invalid)

    def test_deposit_hold_denies_new_plan_but_collection_can_select_existing_case(self):
        self.farmer.deposit_paid_hbg = Decimal('0')
        self.farmer.save(update_fields=['deposit_paid_hbg'])
        with self.assertRaises(svc.FcaError):
            self.save()
        body = self.body()
        body['rows'][0]['kind'] = 'collection'
        self.assertEqual(self.save(body).rows[0]['case_id'], str(self.farmer.pk))

    def test_manual_collection_infers_one_shared_scope_without_a_selector(self):
        body = self.body()
        manual = dict(kind='collection', name='Synthetic Collection', target='500')
        body['rows'] = [manual]
        fca = self.save(body)
        self.assertEqual({key: fca.rows[0][key] for key in ('group_id', 'branch', 'product')}, svc.scope_for(self.farmer))

    def test_ambiguous_manual_scope_uses_case_context_and_never_an_arbitrary_group(self):
        other = GroupSheetConfiguration.objects.create(group_id='second-synthetic-fca')
        for user in [self.officer, self.colleague]:
            AccessGrant.objects.create(user=user, workflow='jawabu_portal', role='JBL_OFFICER', group_configuration=other, branch='Other Branch')
        body = self.body()
        manual = dict(kind='collection', name='Synthetic Collection')
        body['rows'] = [manual]
        with self.assertRaisesMessage(svc.FcaError, 'Add an existing case'):
            self.save(body)
        body['rows'].insert(0, dict(kind='collection', case_id=str(self.farmer.pk)))
        fca = self.save(body)
        self.assertEqual(fca.rows[1]['group_id'], str(self.group.pk))
        # An existing plan keeps its captured scope even when linked rows are removed.
        body.update(revision=1, rows=[manual])
        updated = self.save(body, key='manual-scope-update', fca=fca)
        self.assertEqual(updated.rows[0]['group_id'], str(self.group.pk))
        AccessGrant.objects.filter(user=self.colleague, group_configuration=self.group).update(active=False)
        body.update(revision=2)
        with self.assertRaises(svc.FcaError):
            self.save(body, key='manual-scope-revoked', fca=updated)

    def test_planned_collection_hides_outcomes_in_all_exports_and_preserves_editable_values(self):
        body = self.body(include_outcomes=False)
        body['rows'] = [dict(kind='collection', name='Synthetic Collection', target='500', collected='100.25', comments='Synthetic after-visit note')]
        fca = self.save(body)
        self.assertEqual(fca.rows[0]['collected'], '100.25')
        self.assertEqual(fca.report['rows'][0]['collected'], '')
        self.assertEqual(fca.report['rows'][0]['comments'], '')
        html = documents.html(fca.report)
        self.assertNotIn('Reported collected', html)
        self.assertNotIn('Synthetic after-visit note', html)
        workbook = load_workbook(BytesIO(documents.excel(fca.report, fca.reference)))
        self.assertEqual(workbook['Collections']['J13'].value, 'COLLECTED')
        self.assertIsNone(workbook['Collections']['J14'].value)
        self.assertEqual(workbook['Collections']['J14'].data_type, 'n')
        self.assertEqual(workbook['Collections']['J14'].number_format, '#,##0.00')
        pdf_text = ''.join(page.extract_text() for page in PdfReader(BytesIO(documents.pdf(fca.report, fca.reference))).pages)
        self.assertNotIn('Reported collected', pdf_text)
        self.assertNotIn('Synthetic after-visit note', pdf_text)
        body.update(include_outcomes=True, revision=1)
        updated = self.save(body, key='collection-outcomes', fca=fca)
        self.assertEqual(updated.report['rows'][0]['collected'], '100.25')
        self.assertEqual(load_workbook(BytesIO(documents.excel(updated.report, updated.reference)))['Collections']['J14'].value, 100.25)
        self.assertNotIn('Synthetic after-visit note', documents.html(updated.report))

    def test_retry_hash_revision_and_latest_copy(self):
        body = self.body()
        fca = self.save(body)
        replay = self.save(body)
        self.assertEqual(fca.pk, replay.pk)
        self.assertEqual(Fca.objects.count(), 1)
        with self.assertRaises(svc.FcaError):
            self.save(self.body(include_outcomes=True))
        self.event()
        updated = self.body(include_outcomes=True, revision=1)
        fca = self.save(updated, key='synthetic-fca-update', fca=fca)
        self.assertEqual(fca.revision, 2)
        self.assertEqual(len(fca.report['rows']), 1)
        self.assertEqual(fca.report['rows'][0]['status'], 'Visited, Awaiting Credit Analysis')
        with self.assertRaises(svc.FcaError):
            self.save(updated, key='synthetic-stale', fca=fca)

    def test_team_and_operations_access_rechecks_grants_and_both_scopes(self):
        fca = self.save()
        self.assertTrue(svc.can_open(fca, self.colleague, self.access(self.colleague), write=True))
        self.assertTrue(svc.can_open(fca, self.operations, self.access(self.operations)))
        self.assertFalse(svc.can_open(fca, self.operations, self.access(self.operations), write=True))
        outsider = get_user_model().objects.create_user(username='outsider')
        AccessGrant.objects.create(user=outsider, workflow='jawabu_portal', role='JBL_OFFICER', branch='Synthetic Branch', group_configuration=self.group)
        self.assertFalse(svc.can_open(fca, outsider, self.access(outsider)))
        AccessGrant.objects.filter(user=self.colleague).update(active=False)
        self.assertFalse(svc.can_open(fca, self.colleague, self.access(self.colleague)))
        self.farmer.branch = 'Different Branch'
        self.farmer.save(update_fields=['branch'])
        self.assertFalse(svc.can_open(fca, self.officer, self.access()))

    def test_forged_cross_group_manual_and_participant_scope_denied(self):
        other = GroupSheetConfiguration.objects.create(group_id='other-synthetic')
        body = self.body()
        body['rows'] = [dict(kind='collection', group_id=str(other.pk), branch='Synthetic Branch', product='', name='Hidden')]
        with self.assertRaises(PermissionDenied):
            self.save(body)
        grant = AccessGrant.objects.get(user=self.colleague)
        grant.branch = 'Another Branch'
        grant.save()
        with self.assertRaises(PermissionDenied):
            self.save()

    def test_nonmember_cannot_borrow_operations_or_it_role_from_another_branch(self):
        fca = self.save()
        outsider = get_user_model().objects.create_user(username='split-scope-reader')
        AccessGrant.objects.create(user=outsider, workflow='jawabu_portal', role='JBL_OFFICER', branch='Synthetic Branch', group_configuration=self.group)
        for role in ['OPERATIONS_ADMIN', 'IT']:
            grant = AccessGrant.objects.create(user=outsider, workflow='jawabu_portal', role=role, branch='Another Branch', group_configuration=self.group)
            self.assertFalse(svc.can_open(fca, outsider, self.access(outsider)))
            grant.delete()

    def test_download_proof_is_redacted_in_logs(self):
        from .logging import DownloadProofFilter
        record = logging.LogRecord('django', logging.WARNING, '', 0, 'Denied: %s', ('/api/portal/fca-download/synthetic-proof/xlsx/',), None)
        DownloadProofFilter().filter(record)
        self.assertNotIn('synthetic-proof', record.getMessage())
        self.assertIn('[redacted]', record.getMessage())

    def test_duplicate_warns_and_allows_without_disclosing_private_plan(self):
        fca = self.save()
        warnings = svc.duplicate_warnings(self.day, fca.rows, self.officer, self.access())
        self.assertIn(fca.reference, warnings[0])
        second = self.save(key='synthetic-second')
        self.assertNotEqual(fca.pk, second.pk)

    def test_excel_pdf_identity_dates_and_formula_safety(self):
        self.farmer.customer_name = '=1+1'
        self.farmer.save(update_fields=['customer_name'])
        self.event()
        fca = self.save(self.body(include_outcomes=True))
        workbook = load_workbook(BytesIO(documents.excel(fca.report, fca.reference)))
        ws = workbook['Appraisal visits']
        self.assertEqual(ws['D14'].data_type, 's')
        self.assertEqual(ws['E14'].value, '00012345')
        self.assertEqual(ws['J14'].value, '04-Dec-2026')
        self.assertEqual(ws.print_title_rows, '$12:$13')
        rendered = documents.html(fca.report, fca.reference)
        self.assertIn('ID No.', rendered)
        self.assertIn('04-Dec-2026', rendered)
        pdf = PdfReader(BytesIO(documents.pdf(fca.report, fca.reference)))
        self.assertIn('00012345', ''.join(page.extract_text() for page in pdf.pages))

    def test_short_number_is_unique_stable_and_reused_by_retries_and_regeneration(self):
        first = self.save()
        other = self.save(key='number-other', user=self.colleague)
        self.assertRegex(first.reference, r'^FCA-\d{6}$')
        self.assertEqual(other.number_record.number, first.number_record.number + 1)
        self.assertEqual(self.save().reference, first.reference)
        body = self.body(revision=1, include_outcomes=True)
        self.assertEqual(self.save(body, key='number-update', fca=first).reference, first.reference)
        self.assertEqual(FcaNumber.objects.filter(fca__in=[first, other]).count(), 2)

    def test_number_backfill_is_ordered_and_idempotent(self):
        migration = importlib.import_module('portal_fca.migrations.0004_short_reference_numbers')
        earlier = Fca.objects.create(creator=self.officer, visit_date=self.day)
        later = Fca.objects.create(creator=self.officer, visit_date=self.day)
        migration.assign_numbers(apps, None)
        self.assertLess(earlier.number_record.number, later.number_record.number)
        count = FcaNumber.objects.count()
        migration.assign_numbers(apps, None)
        self.assertEqual(FcaNumber.objects.count(), count)

    def test_template_metadata_officers_counties_and_dates_are_captured(self):
        body = self.body(include_outcomes=True)
        body['prepared_by'] = 'Forged preparer'
        body['rows'][0]['county'] = 'Forged County'
        body['rows'].append(dict(kind='collection', name='Synthetic Collection', county='Synthetic Collection County', balance='1200.50', target='500', collected='100.25'))
        fca = self.save(body)
        self.assertEqual(fca.report['prepared_by'], 'Synthetic Officer')
        book = load_workbook(BytesIO(documents.excel(fca.report, fca.reference)))
        self.assertEqual(book['Appraisal visits']['E8'].value, fca.reference)
        self.assertEqual(book['Appraisal visits']['E9'].value, 'Synthetic Officer')
        self.assertEqual(book['Appraisal visits']['M8'].value, '04-Dec-2026')
        self.assertEqual(book['Appraisal visits']['M9'].value, 'SYNTHETIC COUNTY')
        self.assertEqual(book['Collections']['I9'].value, 'SYNTHETIC COLLECTION COUNTY')
        self.assertEqual(book['Collections']['E21'].value, ', '.join(fca.report['officers']))
        self.assertIsNone(book['Collections']['E23'].value)
        self.assertIn('SUM(H14:H18)', book['Collections']['H19'].value)
        self.assertEqual(book['Collections']['J14'].value, 100.25)
        self.assertEqual(len(book['Appraisal visits']._images), 1)
        self.assertEqual(book['Collections'].page_setup.fitToWidth, 1)
        self.assertEqual(display_date(date(2026, 5, 25)), '25-May-2026')
        self.assertEqual(display_date(date(2026, 6, 1)), '01-Jun-2026')
        # Regeneration captures new facts; downloads never consult changed live identities.
        self.farmer.county = 'Changed County'
        self.farmer.save(update_fields=['county'])
        self.assertEqual(documents.report_context(fca.report)['sections'][0]['hub'], 'SYNTHETIC COUNTY')

    def test_checked_in_template_is_blank_and_has_no_personal_metadata(self):
        book = load_workbook(documents.TEMPLATE)
        self.assertEqual(book.properties.creator, 'JBL')
        self.assertIsNone(book.properties.lastModifiedBy)
        self.assertFalse(book._external_links)
        for sheet in book:
            self.assertTrue(all(cell.value is None for row in sheet.iter_rows(min_row=14, max_row=18) for cell in row))
            for name in ['E8', 'E9', 'M8', 'M9', 'I8', 'I9', 'E21', 'E23', 'M25', 'J26']:
                cell = sheet[name]
                if cell.value is not None:
                    self.assertIn(cell.value, ['Date:', 'HUB:'])
            self.assertFalse(any(cell.comment or cell.hyperlink for row in sheet for cell in row))

    def test_expanding_both_sections_keeps_totals_footers_and_all_pdf_rows(self):
        body = self.body(include_outcomes=True)
        fca = self.save(body)
        report = dict(fca.report)
        report['rows'] = [dict(fca.report['rows'][0], name=f'Synthetic Appraisal {i:03}', deposit='5000.25') for i in range(1, 51)]
        report['rows'] += [dict(kind='collection', name=f'Synthetic Collection {i:03}', national_id='00012345', phone='0700000001', location='Synthetic Village', county='Synthetic County', balance='1200.50', target='500', collected='100.25') for i in range(1, 51)]
        book = load_workbook(BytesIO(documents.excel(report, fca.reference)))
        for sheet, name in [('Appraisal visits', 'Synthetic Appraisal 050'), ('Collections', 'Synthetic Collection 050')]:
            self.assertEqual(book[sheet]['D63'].value, name)
            self.assertEqual(book[sheet]['C64'].value, 'TOTAL')
            self.assertEqual(book[sheet]['C66'].value, 'To be visited by:')
            self.assertEqual(book[sheet]['E66'].value, ', '.join(report['officers']))
            self.assertIn('C64:', str(book[sheet].merged_cells))
        self.assertIn('H14:H63', book['Collections']['H64'].value)
        pdf = PdfReader(BytesIO(documents.pdf(report, fca.reference)))
        self.assertGreater(len(pdf.pages), 2)
        content = '\n'.join(page.extract_text() for page in pdf.pages)
        self.assertIn('Synthetic Appraisal 050', content)
        self.assertIn('Synthetic Collection 050', content)
        self.assertIn('250,012.50', content)
        self.assertIn('60,025.00', content)
        self.assertIn('5,012.50', content)

    def test_long_visit_comments_continue_without_losing_text_or_repeating_amounts(self):
        fca = self.save(self.body(include_outcomes=True))
        note = ''.join(f'Synthetic visit note {i:03}: follow up.\n' for i in range(100))
        fca.report['rows'][0]['comments'] = note
        context = documents.report_context(fca.report)
        rendered = context['sections'][0]['rows']
        self.assertEqual(''.join(row['values'][-1] for row in rendered), note)
        self.assertEqual(sum(bool(row['values'][5]) for row in rendered), 1)
        book = load_workbook(BytesIO(documents.excel(fca.report, fca.reference)))
        sheet = book['Appraisal visits']
        total = next(row[0].row for row in sheet if row[2].value == 'TOTAL')
        self.assertEqual(''.join(sheet.cell(i, 13).value or '' for i in range(14, total)), note)
        pdf = PdfReader(BytesIO(documents.pdf(fca.report, fca.reference)))
        text = '\n'.join(page.extract_text() for page in pdf.pages)
        self.assertIn('Synthetic visit note 099', text)
        self.assertIn('(continued)', text)


@override_settings(TELEGRAM_BOT_TOKEN='synthetic-fca-token', PORTAL_WEBAPP_REQUIRE_TELEGRAM_AUTH=True)
class FcaApiTests(Fixtures, TestCase):
    def signed(self, telegram_id=900001):
        values = dict(auth_date=str(int(time.time())), user=json.dumps({'id':telegram_id, 'first_name':'Synthetic'}))
        secret = hmac.new(b'WebAppData', b'synthetic-fca-token', hashlib.sha256).digest()
        values['hash'] = hmac.new(secret, '\n'.join(f'{k}={values[k]}' for k in sorted(values)).encode(), hashlib.sha256).hexdigest()
        return urlencode(values)

    def post(self, path, body, key='api-fca-key', telegram_id=900001):
        return self.client.post(path, json.dumps(body), content_type='application/json',
            HTTP_X_TELEGRAM_INIT_DATA=self.signed(telegram_id), HTTP_X_REQUEST_ID=key)

    def test_auth_preview_save_download_and_revocation(self):
        self.assertEqual(self.client.get('/api/portal/fca/').status_code, 403)
        preview = self.post('/api/portal/fca/preview/', self.body())
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()['rows'][0]['group_id'], str(self.group.pk))
        self.assertEqual(Fca.objects.count(), 0)
        response = self.post('/api/portal/fca/save/', self.body())
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        download = urlsplit(data['downloads']['xlsx']).path
        self.assertEqual(self.client.get(download).status_code, 200)
        AccessGrant.objects.filter(user=self.officer).update(active=False)
        self.assertEqual(self.client.get(download).status_code, 403)

    def test_operations_read_denied_edit_and_stale_download(self):
        data = self.post('/api/portal/fca/save/', self.body()).json()
        detail = f"/api/portal/fca/{data['fca']['id']}/"
        response = self.client.get(detail, HTTP_X_TELEGRAM_INIT_DATA=self.signed(900003))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(response.json()['fca']['can_edit'])
        self.assertEqual(self.post(detail+'save/', self.body(revision=1), key='ops-fca-key', telegram_id=900003).status_code, 403)
        updated = self.post(detail+'save/', self.body(revision=1), key='api-update')
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.client.get(urlsplit(data['downloads']['xlsx']).path).status_code, 404)

    def test_preview_rejects_invalid_plan_reference(self):
        self.assertEqual(self.post('/api/portal/fca/preview/', self.body(id='not-a-uuid')).status_code, 404)

    def test_case_lookup_requires_typed_search_and_keeps_case_scope(self):
        path = '/api/portal/fca/options/'
        headers = {'HTTP_X_TELEGRAM_INIT_DATA': self.signed()}
        for query in ['', 'S']:
            response = self.client.get(path, {'search': query}, **headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['cases'], [])
            self.assertTrue(response.json()['officers'])
        response = self.client.get(path, {'search': 'Synthetic Client'}, **headers)
        self.assertEqual([row['id'] for row in response.json()['cases']], [str(self.farmer.pk)])
        self.farmer.branch = 'Another Branch'
        self.farmer.save(update_fields=['branch'])
        response = self.client.get(path, {'search': 'Synthetic Client'}, **headers)
        self.assertEqual(response.json()['cases'], [])

    def test_list_projects_date_team_and_section_counts(self):
        fca = self.save()
        response = self.client.get('/api/portal/fca/', {'date': self.day.isoformat()}, HTTP_X_TELEGRAM_INIT_DATA=self.signed())
        self.assertEqual(response.status_code, 200)
        item = response.json()['items'][0]
        self.assertEqual(item['id'], str(fca.pk))
        self.assertEqual(item['visit_date'], self.day.isoformat())
        self.assertEqual(item['hub'], 'SYNTHETIC COUNTY')
        self.assertCountEqual(item['officers'], ['Synthetic Officer', 'Synthetic Colleague'])
        self.assertEqual((item['appraisal_count'], item['collection_count']), (1, 0))

    def test_download_names_are_shared_by_api_and_both_responses(self):
        data = self.post('/api/portal/fca/save/', self.body()).json()
        number = data['fca']['reference'].removeprefix('FCA-')
        for kind in ['xlsx', 'pdf']:
            expected = f'JBL_FCA_Form_{number}_04-Dec-2026_Planned.{kind}'
            self.assertEqual(data['filenames'][kind], expected)
            response = self.client.get(urlsplit(data['downloads'][kind]).path)
            self.assertEqual(response['Content-Disposition'], f'attachment; filename="{expected}"')
        updated = self.post(f"/api/portal/fca/{data['fca']['id']}/save/", self.body(revision=1, include_outcomes=True), key='filename-after').json()
        self.assertIn('_After_Visit.xlsx', updated['filenames']['xlsx'])

    def test_legacy_card_hub_uses_current_authority_without_rewriting_reports(self):
        fca = self.save()
        fca.rows[0].pop('county')
        fca.report['rows'][0].pop('county')
        fca.save(update_fields=['rows', 'report'])
        self.farmer.county = 'Current Synthetic County'
        self.farmer.save(update_fields=['county'])
        response = self.client.get('/api/portal/fca/', HTTP_X_TELEGRAM_INIT_DATA=self.signed()).json()
        self.assertEqual(response['items'][0]['hub'], 'CURRENT SYNTHETIC COUNTY')
        fca.refresh_from_db()
        self.assertEqual(documents.report_context(fca.report)['sections'][0]['hub'], '')
        self.farmer.branch = 'Another Branch'
        self.farmer.save(update_fields=['branch'])
        self.assertEqual(self.client.get('/api/portal/fca/', HTTP_X_TELEGRAM_INIT_DATA=self.signed()).json()['items'], [])

    def test_officer_lookup_is_bounded_searchable_and_bootstraps_only_selected_people(self):
        users = get_user_model().objects.bulk_create([get_user_model()(username=f'synthetic-roster-{i:03}', first_name=f'Synthetic Roster {i:03}') for i in range(110)])
        AccessGrant.objects.bulk_create([AccessGrant(user=user, workflow='jawabu_portal', role='JBL_OFFICER', group_configuration=self.group, branch='Synthetic Branch') for user in users])
        path = '/api/portal/fca/options/'
        headers = {'HTTP_X_TELEGRAM_INIT_DATA': self.signed()}
        initial = self.client.get(path, **headers).json()
        self.assertEqual(initial['officers'], [dict(id=self.officer.pk, name='Synthetic Officer')])
        selected = self.client.get(path, {'participant_ids': f'{self.officer.pk},{self.colleague.pk}'}, **headers).json()
        self.assertCountEqual([person['id'] for person in selected['officers']], [self.officer.pk, self.colleague.pk])
        matches = self.client.get(path, {'officer_search': 'Synthetic Roster'}, **headers).json()
        self.assertEqual(len(matches['officers']), 20)
        self.assertTrue(matches['officers_more'])
        exact = self.client.get(path, {'officer_search': 'Roster 109'}, **headers).json()
        self.assertEqual([person['id'] for person in exact['officers']], [users[109].pk])
        AccessGrant.objects.filter(user=users[109]).update(active=False)
        self.assertEqual(self.client.get(path, {'officer_search': 'Roster 109'}, **headers).json()['officers'], [])
        self.assertEqual(self.client.get(path, {'officer_search': 'S'}, **headers).json()['officers'], [])

    def test_download_rejects_tampered_and_expired_proofs(self):
        data = self.post('/api/portal/fca/save/', self.body()).json()
        path = urlsplit(data['downloads']['xlsx']).path
        self.assertEqual(self.client.get(path.replace('/xlsx/', '/csv/')).status_code, 404)
        self.assertEqual(self.client.get('/api/portal/fca-download/tampered/xlsx/').status_code, 404)
        future = time.time() + 601
        with patch('django.core.signing.time.time', return_value=future):
            self.assertEqual(self.client.get(path).status_code, 404)


@skipUnless(connection.vendor == 'postgresql', 'Independent worker locking requires the area-specific PostgreSQL test database.')
class FcaConcurrentTests(Fixtures, TransactionTestCase):
    def test_independent_officers_sharing_a_team_receive_distinct_numbers(self):
        def worker(person_id):
            close_old_connections()
            try:
                user = get_user_model().objects.get(pk=person_id)
                return svc.save_plan(user, self.access(user), self.body(), 'parallel-number').reference
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as workers:
            references = list(workers.map(worker, [self.officer.pk, self.colleague.pk]))
        self.assertEqual(len(set(references)), 2)
        self.assertEqual(FcaNumber.objects.count(), 2)

    def test_independent_create_retry_yields_one_fca(self):
        def worker(_):
            close_old_connections()
            try:
                user = get_user_model().objects.get(pk=self.officer.pk)
                return str(svc.save_plan(user, self.access(user), self.body(), 'parallel-fca').pk)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as workers:
            ids = list(workers.map(worker, range(2)))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(Fca.objects.count(), 1)
