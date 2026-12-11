from datetime import date

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from core.models import GroupSheetConfiguration
from core.services.jawabu_validation import parse_business_date
from core.services.portal_imports import (
    farmup_revision_token, serialize_import_batch, stage_portal_import, validate_portal_farmup,
)


class SpreadsheetDateTests(SimpleTestCase):
    def test_midnight_spreadsheet_values_are_calendar_dates(self):
        for value in ('2026-01-11T00:00:00', '2026-01-11 00:00:00', '2026-01-11T00:00:00.000'):
            with self.subTest(value=value):
                self.assertEqual(parse_business_date(value), date(2026, 1, 11))

    def test_invalid_or_nonmidnight_text_is_not_silently_truncated(self):
        for value in ('2026-02-30T00:00:00', '2026-01-11T12:30:00', '2026-01-11T00:00:01', '2026-01-11T00:00:00junk'):
            self.assertIsNone(parse_business_date(value))


class FarmupDateReviewTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(username='synthetic-date-review')
        self.group = GroupSheetConfiguration.objects.create(group_id='-100synthetic-date',
            workflow={'type': 'jawabu_homebiogas'})

    def stage(self, value):
        content = ('Full Name,ID NUMBER,HBG Hub,Mobile,Phone,Actual Receipts,Sign Date,Sales Person\n'
            f'SYNTHETIC CUSTOMER,70000001,Embu,254700000001,254700000002,5000,{value},SYNTHETIC OFFICER\n').encode()
        return stage_portal_import(kind='farmup', filename='synthetic.csv', content=content,
            request_id='synthetic-date-'+value, actor=self.actor, allowed_group_ids={self.group.group_id})[0]

    def test_new_and_old_worklists_validate_without_invented_visit_time(self):
        batch = self.stage('2026-01-11T00:00:00')
        for old in (False, True):
            with self.subTest(old=old):
                if old:
                    batch.parsed_rows[0]['HBG Visit Date'] = '2026-01-11T00:00:00'
                    batch.save(update_fields=['parsed_rows'])
                token = farmup_revision_token(batch)
                displayed = serialize_import_batch(batch, include_rows=True)['rows'][0]
                self.assertEqual(displayed['HBG Visit Date'], '11/01/2026')
                _, validation, _ = validate_portal_farmup(batch_id=str(batch.pk), rows=[displayed],
                    revision_token=token, allowed_group_ids={self.group.group_id})
                self.assertFalse(any('valid calendar date' in item['message'] for item in validation[0]['issues']))
                if old:
                    batch.refresh_from_db()
                    self.assertEqual(batch.parsed_rows[0]['HBG Visit Date'], '2026-01-11T00:00:00')

    def test_display_is_fixed_across_a_month_boundary_and_invalid_dates_remain(self):
        batch = self.stage('23/11/2026')
        for value, expected in [('23/11/2026', '23/11/2026'), ('2026-12-01T00:00:00', '01/12/2026'),
                                ('2026-02-30T00:00:00', '2026-02-30T00:00:00')]:
            batch.parsed_rows[0]['HBG Visit Date'] = value
            displayed = serialize_import_batch(batch, include_rows=True)['rows'][0]
            self.assertEqual(displayed['HBG Visit Date'], expected)
            if value.startswith('2026-02-30'):
                _, validation, _ = validate_portal_farmup(batch_id=str(batch.pk), rows=[displayed],
                    revision_token=farmup_revision_token(batch), allowed_group_ids={self.group.group_id})
                self.assertTrue(any('valid calendar date' in item['message'] for item in validation[0]['issues']))
