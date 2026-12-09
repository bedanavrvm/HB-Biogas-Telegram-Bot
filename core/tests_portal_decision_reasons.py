"""Portal reason lists do not reinterpret legacy or payment decisions."""
from django.test import SimpleTestCase
from django.test import RequestFactory
from unittest.mock import patch
from types import SimpleNamespace
from inspect import unwrap
import json
from core.services.jawabu_approvals import (
    REJECTED_REASONS, DEFERRED_REASONS, validate_pipeline_reason,
    validate_reason, JawabuApprovalError,
    record_approval, approval_payload,
)


class PipelineReasonTests(SimpleTestCase):
    def test_deferred_catalogue_preserves_codes_and_retires_unavailable_choices(self):
        self.assertEqual(dict(REJECTED_REASONS)['r01'], 'Affordability/Low cashflow')
        self.assertEqual(dict(DEFERRED_REASONS), {
            'd01': 'Customer deciding', 'd02': 'KYC/Form Filling',
            'd04': 'Site not prepared', 'd05': 'Not enough livestock',
            'd07': 'Family/spouse deciding', 'd08': 'Health/personal circumstances',
            'd09': 'Land/ownership issue pending', 'd11': 'Servicing a loan',
            'd12': 'Other reason',
        })
        for code in ['d03', 'd06', 'd10']:
            with self.subTest(code=code):
                with self.assertRaises(JawabuApprovalError):
                    validate_pipeline_reason(decision='Deferred / On Hold', reason_code=code)
                with self.assertRaises(JawabuApprovalError):
                    validate_reason(decision='Deferred / On Hold', reason_code=code)

    def test_retired_reason_labels_survive_approval_and_visit_history_reads(self):
        from core.services.portal_decisions import decision_context
        from unittest.mock import Mock
        for code, label in [('d03', 'Customer unavailable'), ('d06', 'Deposit pending'),
                            ('d10', 'Reassessment pending')]:
            with self.subTest(code=code):
                record = SimpleNamespace(status='active', decision='Deferred / On Hold',
                                         reason_code=code, comment='', expires_at=None,
                                         STATUS_INVALIDATED='invalidated', conditions=Mock())
                record.conditions.all.return_value = []
                with patch('core.services.jawabu_approvals.current_approval', return_value=record):
                    payload = approval_payload(None)
                self.assertEqual(payload['credit']['reason_label'], label)
                self.assertEqual(payload['final_review']['reason_label'], label)
                event = SimpleNamespace(new_values={'status': 'Deferred / On Hold', 'reason_code': code})
                farmer = SimpleNamespace(deferred_stage='jbl_visit', jbl_visit_comment='',
                                         deferred_at=None, pipeline_events=Mock())
                farmer.pipeline_events.filter.return_value.order_by.return_value.first.return_value = event
                event.occurred_at = SimpleNamespace(isoformat=lambda: '2026-12-09T10:00:00+03:00')
                with patch('core.services.jawabu_pipeline.current_workflow_state', return_value='deferred'), \
                     patch('portal_legacy.services.case_payload', return_value=None):
                    self.assertEqual(decision_context(farmer, {})['reason_label'], label)
                self.assertEqual(event.new_values['reason_code'], code)

    def test_all_outcomes_and_other_explanations(self):
        for decision, reasons in [('Rejected', REJECTED_REASONS), ('Rejected by JBL', REJECTED_REASONS),
                                  ('Deferred / On Hold', DEFERRED_REASONS)]:
            for code, label in reasons:
                with self.subTest(decision=decision, code=code):
                    note = 'Synthetic explanation' if code in {'r07', 'd12'} else ''
                    self.assertEqual(validate_pipeline_reason(decision=decision, reason_code=code.upper(), comment=note), code)
                    if code in {'r07', 'd12'}:
                        with self.assertRaises(JawabuApprovalError):
                            validate_pipeline_reason(decision=decision, reason_code=code)

    def test_mismatched_lists_and_legacy_new_submissions_are_rejected(self):
        for decision, reason in [('Rejected','d01'),('Deferred / On Hold','r01'),('Approved','r01'),
                                 ('Rejected','affordability'),('Rejected','')]:
            with self.subTest(decision=decision, reason=reason), self.assertRaises(JawabuApprovalError):
                validate_pipeline_reason(decision=decision, reason_code=reason)

    def test_legacy_validation_remains_available(self):
        self.assertEqual(validate_reason(decision='Rejected', reason_code='affordability')[1], 'affordability')
        self.assertEqual(validate_reason(decision='Rejected', reason_code='r01')[1], 'r01')
        with self.assertRaises(JawabuApprovalError):
            validate_reason(decision='Approved', reason_code='d01')

    def test_non_negative_outcomes_need_no_reason(self):
        for outcome in ['Approved','Rescheduled','Opted for Cash','Opted for Other Partner']:
            self.assertEqual(validate_pipeline_reason(decision=outcome), '')

    def test_payment_review_does_not_accept_pipeline_codes(self):
        with self.assertRaises(JawabuApprovalError):
            unwrap(record_approval)(farmer=None, gate='payment_review', decision='Rejected', reason_code='R01')

    def test_api_returns_a_field_error_for_invalid_reason(self):
        from core.api.portal_views import _portal_pipeline_reason_error
        response = _portal_pipeline_reason_error({'reason_code':'d01'}, 'Rejected', '')
        self.assertEqual(response.status_code, 400)
        self.assertIn('reason_code', json.loads(response.content)['field_errors'])
        self.assertIsNone(_portal_pipeline_reason_error({'reason_code':'r01'}, 'Rejected', ''))


class FarmupSourceRowsTests(SimpleTestCase):
    def test_source_rows_are_scoped_read_only_and_paged(self):
        from core.api.portal_views import portal_farmup_detail
        batch = SimpleNamespace(total_rows=60, source_content=b'Name,Comment\nSynthetic lead,Original text\n', import_kind='farmers')
        with patch('core.api.portal_views._portal_read_access_error', return_value=None), \
             patch('core.api.portal_views._portal_farmup_in_scope', return_value=batch) as scope, \
             patch('core.services.portal_imports.serialize_import_batch') as serialize, \
             patch('core.services.portal_imports.validate_portal_farmup') as validate:
            request = RequestFactory().get('/synthetic/', {'source_page':1})
            result = unwrap(portal_farmup_detail)(request, 'synthetic-batch')
            self.assertEqual(result.status_code, 200)
            data = json.loads(result.content)
            self.assertEqual(data['source_table']['headers'], ['Name','Comment'])
            self.assertEqual(data['source_table']['rows'], [['Synthetic lead','Original text']])
            scope.assert_called_once_with(request, 'synthetic-batch')
            serialize.assert_not_called()
            validate.assert_not_called()

    def test_unavailable_batch_does_not_expose_source(self):
        from core.api.portal_views import portal_farmup_detail
        with patch('core.api.portal_views._portal_read_access_error', return_value=None), \
             patch('core.api.portal_views._portal_farmup_in_scope', return_value=None), \
             patch('core.services.portal_imports.source_table_page') as source:
            result = unwrap(portal_farmup_detail)(RequestFactory().get('/synthetic/', {'source_page':1}), 'outside-scope')
            self.assertEqual(result.status_code, 404)
            source.assert_not_called()
