import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import audit_tracked_artifacts
from scripts.audit_tracked_artifacts import (
    CLASSIFICATION_PATH_PREFIXES,
    controlled_artifact,
    load_allowlist,
    secret_categories,
)


class TrackedArtifactAuditTests(TestCase):
    def test_fca_templates_are_accepted_only_in_the_owned_asset_directory(self):
        metadata = dict(sha256='0' * 64, classification='blank_portal_fca_template', purpose='Boundary test')
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'allowlist.json'
            for relative in ['exports/customer.xlsx', 'portal_fca/assets/fca_form.xlsx']:
                with self.subTest(relative=relative):
                    path.write_text(json.dumps(dict(version=1, artifacts={relative: metadata})), encoding='utf-8')
                    with patch.object(audit_tracked_artifacts, 'ALLOWLIST_PATH', path):
                        if relative.startswith('portal_fca/'):
                            self.assertIn(relative, load_allowlist())
                        else:
                            with self.assertRaisesRegex(ValueError, 'outside portal_fca/assets/'):
                                load_allowlist()

    def test_blank_business_documents_have_one_private_bounded_directory(self):
        self.assertEqual(CLASSIFICATION_PATH_PREFIXES['blank_business_document'], 'origination/assets/lafs/')

    def test_controlled_artifact_extensions_are_case_insensitive(self):
        self.assertTrue(controlled_artifact("exports/customer-data.XLSX"))
        self.assertTrue(controlled_artifact("screenshots/review.JpG"))
        self.assertTrue(controlled_artifact("~$working-copy.xlsx"))
        self.assertFalse(controlled_artifact("core/services/parser.py"))

    def test_secret_scanner_returns_categories_without_secret_values(self):
        content = b'prefix -----BEGIN ' + b'PRIVATE KEY----- suffix'
        self.assertEqual(secret_categories(content), ["private_key"])

    def test_service_account_structure_is_detected(self):
        content = b'{"type": "service_' + b'account", "private_' + b'key": "redacted"}'
        self.assertIn("google_service_account", secret_categories(content))

    def test_placeholders_do_not_trigger_high_confidence_patterns(self):
        content = b'TELEGRAM_BOT_TOKEN=your-token API_KEY=example'
        self.assertEqual(secret_categories(content), [])

    def test_sanitized_fixture_classification_has_one_bounded_directory(self):
        self.assertEqual(
            CLASSIFICATION_PATH_PREFIXES["sanitized_test_fixture"],
            "core/test_fixtures/sanitized/",
        )

    def test_signature_fonts_are_controlled_and_bounded(self):
        from scripts.audit_tracked_artifacts import controlled_artifact
        self.assertTrue(controlled_artifact('origination/assets/signature_fonts/caveat.ttf'))
        self.assertEqual(CLASSIFICATION_PATH_PREFIXES['public_signature_font'],
                         'origination/assets/signature_fonts/')

    def test_allowlist_rejects_fixture_classification_outside_fixture_directory(self):
        payload = {
            "version": 1,
            "artifacts": {
                "exports/customer-data.csv": {
                    "sha256": "0" * 64,
                    "classification": "sanitized_test_fixture",
                    "purpose": "invalid path test",
                }
            },
        }
        with TemporaryDirectory() as directory:
            path = Path(directory) / "allowlist.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            with patch.object(audit_tracked_artifacts, "ALLOWLIST_PATH", path):
                with self.assertRaisesRegex(ValueError, "outside core/test_fixtures/sanitized"):
                    load_allowlist()
