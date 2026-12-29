"""Deterministic database catalogue and relationship documentation.

The Django model graph is authoritative for physical identity and relations.
This module adds the business meaning PostgreSQL cannot infer: domain,
lifecycle, retention, source-of-truth status, and repository usage locations.
It never reads customer row values.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
from typing import Any, Iterable

from django.apps import apps
from django.db import connection


ROOT = Path(__file__).resolve().parents[2]
CATALOGUE_APP_LABELS = ('complaint_legacy', 'portal_legacy', 'origination', 'core', 'requisitions', 'payments', 'credit_assessments', 'hb_operations', 'tat_recognition', 'portal_recognition', 'report_delivery', 'ui_review', 'staff_auth', 'portal_reminders', 'complaint_workflow', 'complaint_conversations', 'complaint_publications', 'portal_lafs')
CATALOGUE_APP_LABELS += ('portal_fca', 'sheet_publications')
USAGE_ROOTS = (
    ROOT / 'sheet_publications',
    ROOT / 'portal_fca',
    ROOT / 'complaint_legacy',
    ROOT / 'portal_legacy',
    ROOT / 'portal_reminders', ROOT / 'complaint_workflow', ROOT / 'complaint_conversations', ROOT / 'complaint_publications',
    ROOT / 'report_delivery',
    ROOT / 'ui_review',
    ROOT / 'staff_auth',
    ROOT / 'origination',
    ROOT / 'portal_lafs', ROOT / 'document_signing',
    ROOT / 'core' / 'api', ROOT / 'core' / 'services', ROOT / 'core' / 'management',
    ROOT / 'requisitions', ROOT / 'payments', ROOT / 'credit_assessments', ROOT / 'hb_operations', ROOT / 'tat_recognition', ROOT / 'portal_recognition',
)

DOMAIN_RULES = (
    ('origination', ('Origination', 'LoanOrigination')),
    ('tat', ('Tat', 'WorkflowTat', 'BusinessCalendar')),
    ('complaints', ('Complaint', 'CaseUpdate', 'ParsedMessage', 'RawMessage', 'ProcessedMessage')),
    ('jawabu', ('Jawabu', 'Fca', 'Requisition', 'PaymentDocument', 'Invoice', 'ParsedInvoice')),
    ('catalog', ('Product', 'OperationalLocation', 'BranchServiceArea', 'Location', 'ComplaintCategory')),
    ('access', ('Access', 'Staff', 'UserProfile', 'WorkflowRole', 'EmergencyAccess', 'CapabilityUsage')),
    ('integration', ('Integration', 'Sheet', 'LiveSheet', 'DocumentSignoff')),
    ('audit', ('ComplianceAudit',)),
    ('platform', ('MiniApp', 'DurableJob', 'ProductionRelease', 'WorkflowDataMode', 'PortalMaintenance')),
    ('spin', ('Spin',)),
    ('order_approval', ('OrderApproval', 'MediaAttachment')),
)

# New models must be explicitly declared here. Existing models are covered by
# scripts/database_catalog_existing_models.json and deterministic inference.
MODEL_OVERRIDES: dict[str, dict[str, Any]] = {
    'portal_fca.FcaNumber': {
        'domain': 'portal_fca', 'purpose': 'Permanent short display-number assignment to one UUID Portal FCA plan.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Plan lifetime; removed only with separately reviewed plan deletion. The native number sequence is never manually reset or recycled.',
    },
    'portal_fca.Fca': {
        'domain': 'portal_fca', 'purpose': 'One daily Portal officer plan filled from native visit logs, with an explicitly finalized report and completion actor/time.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Plan lifetime; no automatic purge. Deletion requires separately reviewed administrative backup and scope.',
    },
    'portal_fca.FcaParticipant': {
        'domain': 'portal_fca', 'purpose': 'Named officer membership of one daily FCA; never an access grant.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Plan lifetime; removed with the owning plan. Staff identities remain protected.',
    },
    'core.ComplaintCaseControl': {
        'domain': 'complaints', 'purpose': 'Canonical complaint controls, immutable receiving team, revision, SLA target and publication state.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain with the complaint and its audit history; only disclosed owning-workflow testing deletion may remove it.',
    },
    'complaint_legacy.ImportUpload': {'domain': 'complaint_legacy', 'purpose': 'Private reviewed historical Complaints source and bounded processing checkpoints.', 'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain with imported cases; only explicitly discarded uncommitted uploads may lose source bytes. No automatic purge.'},
    'complaint_legacy.ImportChunk': {'domain': 'complaint_legacy', 'purpose': 'Checksummed original historical Complaints workbook bytes.', 'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain with imported cases; explicit uncommitted discard only.'},
    'complaint_legacy.ImportRow': {'domain': 'complaint_legacy', 'purpose': 'Original and proposed historical facts with explicit import approval and canonical case provenance.', 'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain committed facts with their case; explicit uncommitted discard only.'},
    'portal_legacy.LegacyUpload': {'domain': 'portal_legacy', 'purpose': 'Private bounded upload and durable cutover progress bound to one selected source register.', 'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain committed import evidence; uncommitted versions require explicit IT discard. No automatic purge.'},
    'portal_legacy.LegacyChunk': {'domain': 'portal_legacy', 'purpose': 'Checksummed source and pre-replacement Sheet snapshot bytes.', 'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain committed import evidence; uncommitted versions require explicit IT discard. No automatic purge.'},
    'portal_legacy.LegacyDraft': {'domain': 'portal_legacy', 'purpose': 'Isolated versioned row review and explicit selection.', 'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain committed import evidence; uncommitted versions require explicit IT discard. No automatic purge.'},
    'portal_legacy.LegacyBatch': {'domain': 'portal_legacy', 'purpose': 'Scoped legacy changeover source manifest.', 'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain with the canonical case; no automatic purge.'},
    'portal_legacy.LegacyRow': {'domain': 'portal_legacy', 'purpose': 'Reviewed source evidence and explicit historical exceptions.', 'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain with the canonical case; no automatic purge.'},
    'portal_legacy.LegacyEvent': {'domain': 'portal_legacy', 'purpose': 'Append-only import and continuation confirmation evidence.', 'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active', 'retention': 'Retain with the canonical case; no automatic purge.'},
    'origination.OriginationSigningParticipant': {
        'domain': 'origination', 'purpose': 'Immutable application-owned individual signer and document obligations.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain with application and signing evidence; scoped testing deletion only.',
    },
    'payments.InvoiceNameAgreement': {
        'domain': 'payments', 'purpose': 'Exact signed letter and household facts permitting an invoice-name payment exception.',
        'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Lifetime protected evidence; removed only by the owning configuration reset. No automatic purge.',
    },
    'requisitions.OrderNumberClaim': {
        'domain': 'requisitions', 'purpose': 'Authoritative locked order-number ownership and explicitly released slots.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Lifetime financial evidence; removed only by an owning configuration reset.',
    },
    'requisitions.OrderWorkbookVersion': {
        'domain': 'requisitions', 'purpose': 'Exact immutable generated workbook bytes and membership for each order version.',
        'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Lifetime financial evidence; removed only by an owning configuration reset.',
    },
    'requisitions.OrderWorkspaceEvent': {
        'domain': 'requisitions', 'purpose': 'Append-only generation, amendment and cancellation evidence.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Lifetime financial evidence; removed only by an owning configuration reset.',
    },
    'payments.PaymentNumberClaim': {
        'domain': 'payments', 'purpose': 'Authoritative locked payment-number ownership and explicitly released slots.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Lifetime financial evidence; removed only by an owning configuration reset.',
    },
    'portal_recognition.PortalRecognitionPeriodSnapshot': {
        'domain': 'portal_recognition',
        'purpose': 'Frozen attributed Portal performance facts for one group and settled calendar period.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain until a configuration-scoped Portal reset; no customer names or media.',
    },
    'portal_recognition.PortalRecognitionLiveStanding': {
        'domain': 'portal_recognition',
        'purpose': 'Expiring, per-viewer live Portal rank baseline for one authorized standing.',
        'classification': 'derived_cache', 'source_of_truth': False, 'lifecycle': 'active',
        'retention': 'Delete expired rows in bounded on-demand batches after 45 days, or on owning group reset.',
        'index_reasons': {'portal_live_expiry_idx': 'Find the oldest expired checkpoints for bounded on-demand cleanup.'},
    },
    'tat_recognition.TatRecognitionPeriodSnapshot': {
        'domain': 'tat_recognition',
        'purpose': 'Frozen completed-stage facts for one TAT group and settled calendar period.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain permanently as the final recognition record; no customer names or external media.',
    },
    'tat_recognition.TatRecognitionLiveStanding': {
        'domain': 'tat_recognition',
        'purpose': 'Expiring, per-viewer live rank baseline for one authorized period and filter scope.',
        'classification': 'derived_cache', 'source_of_truth': False, 'lifecycle': 'active',
        'retention': 'Delete expired rows in bounded batches after 45 days without a view, and on TAT or group reset; never a final score.',
        'index_reasons': {'tat_live_expiry_idx': 'Find the oldest expired checkpoints for bounded on-demand cleanup.'},
    },
    'hb_operations.HomeBiogasAction': {
        'domain': 'homebiogas_operations',
        'purpose': 'Authoritative post-order installation and commissioning state for one Portal case.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain permanently with the accepted requisition, case, and installation evidence.',
    },
    'hb_operations.HomeBiogasActionEvent': {
        'domain': 'homebiogas_operations',
        'purpose': 'Append-only evidence for release, progress, and audited milestone corrections.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent; retained with the HomeBiogas action and never edited or deleted.',
    },
    'credit_assessments.CreditAssessment': {
        'domain': 'credit_assessment', 'purpose': 'Authoritative evidence-and-decision lifecycle linked to one TAT case.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain with the permanent TAT case and lending decision.',
    },
    'credit_assessments.StatementMailReceipt': {
        'domain': 'credit_assessment', 'purpose': 'Immutable Gmail receipt metadata and restricted statement artifact pointer.',
        'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain with linked assessment evidence; unlinked receipts follow the controlled inbox retention policy.',
    },
    'credit_assessments.MailboxCursor': {
        'domain': 'credit_assessment', 'purpose': 'Singleton Gmail polling cursor, lease, and health state.',
        'classification': 'configuration_state', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Retain while mailbox ingestion is configured.',
    },
    'credit_assessments.AssessmentDocument': {
        'domain': 'credit_assessment', 'purpose': 'Immutable version binding assessment decisions to exact document bytes.',
        'classification': 'source_evidence', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent with the assessment; Drive holds bytes and Django holds hashes and versions.',
    },
    'credit_assessments.AssessmentSecret': {
        'domain': 'credit_assessment', 'purpose': 'Short-lived authenticated ciphertext for a statement passcode.',
        'classification': 'protected_secret', 'source_of_truth': True, 'lifecycle': 'temporary',
        'retention': 'Destroy ciphertext immediately after analyst use; retain reveal and destruction metadata.',
    },
    'credit_assessments.AnalysisPackage': {
        'domain': 'credit_assessment', 'purpose': 'Immutable analyst report and question-set revision.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent with the assessment decision.',
    },
    'credit_assessments.AnalysisQuestion': {
        'domain': 'credit_assessment', 'purpose': 'Immutable analyst question in a frozen package.',
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent with the package and responses.',
    },
    'credit_assessments.QuestionResponse': {
        'domain': 'credit_assessment', 'purpose': 'Append-only BRO response revision to an analyst question.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent with the lending decision.',
    },
    'credit_assessments.QuestionValidationEvent': {
        'domain': 'credit_assessment', 'purpose': 'Append-only analyst validation of an exact BRO response.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent with the lending decision.',
    },
    'credit_assessments.AssessmentDecision': {
        'domain': 'credit_assessment', 'purpose': 'Immutable manager action bound to exact evidence and revision.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent lending-decision evidence.',
    },
    'credit_assessments.AssessmentEvent': {
        'domain': 'credit_assessment', 'purpose': 'Append-only customer-data-minimized assessment audit history.',
        'classification': 'immutable_event', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': 'Permanent with the assessment.',
    },
    'credit_assessments.EngineJob': {
        'domain': 'credit_assessment', 'purpose': 'Dormant versioned boundary for a future isolated analysis engine.',
        'classification': 'integration_job', 'source_of_truth': False, 'lifecycle': 'dormant',
        'retention': 'Retain with the assessment when the engine is enabled; no jobs are created in this release.',
    },
    'requisitions.OrderSequenceState': {
        'domain': 'requisitions',
        'purpose': 'Group-scoped source of truth for the next official requisition order number.',
        'classification': 'configuration_state',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retain permanently; adjustments are attributed and finalized numbers are never rewritten.',
    },
    'requisitions.OrderSequenceEvent': {
        'domain': 'requisitions',
        'purpose': 'Immutable customer-data-free evidence for each official sequence mutation.',
        'classification': 'immutable_event',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Permanent; sequence audit events are never edited or deleted.',
    },
    'payments.PaymentSequenceState': {
        'domain': 'payments',
        'purpose': 'Group-scoped source of truth for the next official payment number.',
        'classification': 'configuration_state',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retain permanently; only explicitly released unsigned slots may be reused; signed numbers and attribution remain retained.',
    },
    'payments.PaymentBatch': {
        'domain': 'payments',
        'purpose': 'Authoritative payment batch from editable preparation through accepted signed scan.',
        'classification': 'authoritative_record',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retained permanently with payment and signed-document evidence.',
    },
    'payments.PaymentBatchCase': {
        'domain': 'payments',
        'purpose': 'Auditable current and removed membership of a Portal case in one payment batch.',
        'classification': 'business_assignment',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retained permanently with the owning payment batch.',
    },
    'payments.PaymentCaseReview': {
        'domain': 'payments',
        'purpose': 'Current per-case Head of Rural decision bound to exact payment data.',
        'classification': 'authoritative_record',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retained permanently with the owning payment batch.',
    },
    'payments.PaymentSequenceEvent': {
        'domain': 'payments',
        'purpose': 'Immutable evidence for every official payment-number allocation or adjustment.',
        'classification': 'immutable_event',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Permanent; sequence evidence is never edited or deleted.',
    },
    'payments.PackageRevision': {
        'domain': 'payments',
        'purpose': 'Authoritative append-only Portal pricing overrides. Permanent finance audit history.',
        'classification': 'immutable_event',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Permanent evidence for package confirmations and payment workbooks.',
    },
    'payments.PaymentBatchEvent': {
        'domain': 'payments',
        'purpose': 'Append-only customer-data-minimized history of payment batch mutations.',
        'classification': 'immutable_event',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Permanent; retained with the payment batch and signed-document evidence.',
    },
    'core.TatTrackerCase': {
        'domain': 'tat',
        'purpose': 'Authoritative TAT case and its current workflow stage.',
        'classification': 'authoritative_record',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retained with the permanent TAT operational record.',
    },
    'core.ComplianceAuditEvent': {
        'domain': 'audit',
        'purpose': 'Immutable cross-workflow compliance evidence in the verified hash chain.',
        'classification': 'immutable_event',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Permanent; application deletion is prohibited.',
    },
    'core.MiniAppDiagnosticSession': {
        'domain': 'platform',
        'purpose': 'Privacy-safe Mini App lifecycle session telemetry.',
        'classification': 'operational_telemetry',
        'source_of_truth': False,
        'lifecycle': 'temporary',
        'retention': 'Raw retention is configured by MINIAPP_DIAGNOSTICS_RAW_RETENTION_DAYS, then aggregated.',
    },
    'core.MiniAppDiagnosticEvent': {
        'domain': 'platform',
        'purpose': 'Privacy-safe events belonging to a Mini App diagnostic session.',
        'classification': 'operational_telemetry',
        'source_of_truth': False,
        'lifecycle': 'temporary',
        'retention': 'Deleted with expired raw diagnostic sessions after aggregation.',
    },
    'core.MiniAppDiagnosticDailyAggregate': {
        'domain': 'platform',
        'purpose': 'Anonymous daily Mini App diagnostic trend totals.',
        'classification': 'derived_metric',
        'source_of_truth': False,
        'lifecycle': 'active',
        'retention': 'Retention is configured by MINIAPP_DIAGNOSTICS_AGGREGATE_RETENTION_DAYS.',
    },
    'core.MiniAppLegacyWriteDailyAggregate': {
        'domain': 'platform',
        'purpose': 'Anonymous readiness totals for outdated Mini App writes missing retry keys.',
        'classification': 'derived_metric',
        'source_of_truth': False,
        'lifecycle': 'compatibility',
        'retention': 'Bounded by the idempotency readiness observation window and operational policy.',
    },
    'core.ComplianceAuditCheckpoint': {
        'domain': 'audit',
        'purpose': 'Supervised daily checkpoint of the compliance hash-chain head.',
        'classification': 'immutable_snapshot',
        'source_of_truth': False,
        'lifecycle': 'active',
        'retention': 'Retained as compliance evidence; created only by the supervised checkpoint command.',
    },
    'core.FcaImportRecord': {
        'domain': 'jawabu',
        'purpose': 'Auditable staging and review row for one FCA workbook record.',
        'classification': 'processing_record',
        'source_of_truth': False,
        'lifecycle': 'active',
        'retention': 'Retained with its FCA import and Jawabu workflow evidence.',
    },
    'origination.OriginationDocumentProductEligibility': {
        'domain': 'origination',
        'purpose': 'Current product allowlist for one immutable Origination catalogue document version.',
        'classification': 'business_link',
        'source_of_truth': True,
        'lifecycle': 'active',
        'retention': 'Retained while the catalogue document or product history requires it.',
    },
}


def domain_for(model) -> str:
    override = MODEL_OVERRIDES.get(model._meta.label, {})
    if override.get('domain'):
        return str(override['domain'])
    name = model.__name__
    for domain, prefixes in DOMAIN_RULES:
        if name.startswith(prefixes):
            return domain
    return 'platform'


def _purpose(model) -> str:
    doc = re.sub(r'\s+', ' ', str(model.__doc__ or '')).strip()
    if doc and not doc.startswith(f'{model.__name__}('):
        sentence = doc.split('\n', 1)[0].strip()
        if sentence:
            return sentence.rstrip('.') + '.'
    return f'Persists {model._meta.verbose_name_plural} for the owning workflow.'


def _classification(model) -> str:
    name = model.__name__.casefold()
    if 'event' in name or name.endswith('history'):
        return 'immutable_event'
    if 'audit' in name:
        return 'audit_evidence'
    if name.endswith(('assignment', 'eligibility', 'availability', 'alias')):
        return 'business_assignment' if name.endswith('assignment') else 'business_link'
    if name.endswith(('aggregate', 'metric')):
        return 'derived_metric'
    if name.endswith(('state', 'settings', 'policy')):
        return 'configuration_state'
    if name.endswith(('batch', 'item', 'job', 'task', 'challenge')):
        return 'processing_record'
    if name.endswith(('template', 'definition', 'configuration', 'config')):
        return 'configuration'
    return 'authoritative_record'


def _lifecycle(model, classification: str) -> str:
    name = model.__name__.casefold()
    if 'legacy' in name:
        return 'compatibility'
    if any(word in name for word in ('draft', 'heartbeat', 'challenge', 'session')):
        return 'temporary'
    if name.startswith('orderapproval'):
        return 'archived'
    return 'active'


def _retention(model, classification: str, lifecycle: str) -> str:
    if lifecycle == 'temporary':
        return 'Service-managed bounded retention; see the owning service and deployment settings.'
    if classification in {'immutable_event', 'audit_evidence'}:
        return 'Retained with the permanent workflow or compliance audit record.'
    if classification == 'derived_metric':
        return 'Retained according to the reporting or telemetry aggregation policy.'
    if classification in {'configuration', 'configuration_state', 'business_assignment', 'business_link'}:
        return 'Retain while referenced; retire or deactivate instead of deleting governed history.'
    return 'Retained with the owning business record according to its workflow policy.'


def _relations(models: Iterable) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    parents: dict[str, set[str]] = defaultdict(set)
    children: dict[str, set[str]] = defaultdict(set)
    known = {model._meta.label: model for model in models}
    for model in known.values():
        for field in model._meta.concrete_fields:
            if not field.is_relation or not field.related_model:
                continue
            target = field.related_model._meta.label
            parents[model._meta.label].add(target)
            if target in known:
                children[target].add(model._meta.label)
    return (
        {key: sorted(value) for key, value in parents.items()},
        {key: sorted(value) for key, value in children.items()},
    )


def usage_inventory(model_names: Iterable[str]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Find all model call sites in one bounded repository pass."""
    names = sorted(set(model_names), key=len, reverse=True)
    pattern = re.compile(rf'\b({"|".join(re.escape(name) for name in names)})\b')
    locations: dict[str, set[str]] = defaultdict(set)
    writers: dict[str, set[str]] = defaultdict(set)
    mutation_names = 'create|bulk_create|update|update_or_create|get_or_create|delete'
    for root in USAGE_ROOTS:
        if not root.exists():
            continue
        for path in sorted(root.rglob('*.py')):
            try:
                content = path.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            relative = path.relative_to(ROOT).as_posix()
            matched_names = {match.group(1) for match in pattern.finditer(content)}
            for name in matched_names:
                locations[name].add(relative)
                direct_mutation = re.search(
                    rf'\b{re.escape(name)}\.objects[\s\S]{{0,400}}?\.(?:{mutation_names})\s*\(',
                    content,
                )
                if direct_mutation:
                    writers[name].add(relative)
    return (
        {name: sorted(values) for name, values in locations.items()},
        {name: sorted(values) for name, values in writers.items()},
    )


def _live_statistics() -> dict[str, dict[str, Any]]:
    if connection.vendor != 'postgresql':
        return {}
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT c.relname, COALESCE(c.reltuples, 0)::bigint,
                   pg_total_relation_size(c.oid), obj_description(c.oid, 'pg_class')
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = current_schema() AND c.relkind = 'r'
        """)
        return {
            row[0]: {'estimated_rows': row[1], 'storage_bytes': row[2], 'database_comment': row[3] or ''}
            for row in cursor.fetchall()
        }


def database_catalog(*, include_usage: bool = True, include_live: bool = False) -> list[dict[str, Any]]:
    models = sorted(
        (
            model
            for app_label in CATALOGUE_APP_LABELS
            for model in apps.get_app_config(app_label).get_models()
        ),
        key=lambda model: model._meta.db_table,
    )
    parents, children = _relations(models)
    live = _live_statistics() if include_live else {}
    usages, writers = usage_inventory(model.__name__ for model in models) if include_usage else ({}, {})
    entries = []
    for model in models:
        override = MODEL_OVERRIDES.get(model._meta.label, {})
        classification = str(override.get('classification') or _classification(model))
        lifecycle = str(override.get('lifecycle') or _lifecycle(model, classification))
        domain = domain_for(model)
        parent_labels = parents.get(model._meta.label, [])
        child_labels = children.get(model._meta.label, [])
        entries.append({
            'domain': domain,
            'table': model._meta.db_table,
            'django_model': model._meta.label,
            'application_area': domain.replace('_', ' ').title(),
            'purpose': str(override.get('purpose') or _purpose(model)),
            'classification': classification,
            'source_of_truth': bool(override.get('source_of_truth', classification not in {'derived_metric', 'operational_telemetry'})),
            'lifecycle': lifecycle,
            'retention': str(override.get('retention') or _retention(model, classification, lifecycle)),
            'parents': parent_labels,
            'children': child_labels,
            'cross_domain_parents': [
                label for label in parent_labels
                if domain_for(apps.get_model(label)) != domain
            ],
            'used_by': usages.get(model.__name__, []),
            'direct_orm_writers': writers.get(model.__name__, []),
            'column_count': len(model._meta.concrete_fields),
            'explicit_indexes': [index.name or '<migration-generated>' for index in model._meta.indexes],
            **live.get(model._meta.db_table, {}),
        })
    return entries


def table_comment(entry: dict[str, Any]) -> str:
    parents = ', '.join(entry.get('parents', [])[:6]) or 'none'
    children = ', '.join(entry.get('children', [])[:6]) or 'none'
    usage = ', '.join(entry.get('used_by', [])[:6]) or 'owning Django model and workflow service'
    return (
        f"Domain: {entry['domain']}. Purpose: {entry['purpose']} "
        f"Classification: {entry['classification']}. Source of truth: "
        f"{'yes' if entry['source_of_truth'] else 'no'}. Lifecycle: {entry['lifecycle']}. "
        f"Retention: {entry['retention']} Parents: {parents}. Children: {children}. Code usage: {usage}."
    )


def column_comment(field) -> str:
    help_text = re.sub(r'\s+', ' ', str(field.help_text or '')).strip()
    if help_text:
        return help_text
    if field.is_relation and field.related_model:
        on_delete = getattr(getattr(field, 'remote_field', None), 'on_delete', None)
        delete_name = getattr(on_delete, '__name__', 'unspecified')
        return f'Reference to {field.related_model._meta.db_table}; deletion behavior: {delete_name}.'
    label = str(field.verbose_name or field.name).strip()
    return f'{label[:1].upper()}{label[1:]} ({field.get_internal_type()}).'


# The bounded app declares its own governance metadata.
from origination.catalogue import MODEL_METADATA
MODEL_OVERRIDES.update(MODEL_METADATA)
from origination.catalogue import PHONE_IDENTITY_METADATA
MODEL_OVERRIDES.update(PHONE_IDENTITY_METADATA)
from report_delivery.catalogue import MODEL_METADATA as REPORT_DELIVERY_METADATA
MODEL_OVERRIDES.update(REPORT_DELIVERY_METADATA)
from ui_review.catalogue import MODEL_METADATA as UI_REVIEW_METADATA
MODEL_OVERRIDES.update(UI_REVIEW_METADATA)
from staff_auth.catalogue import MODEL_METADATA as STAFF_AUTH_METADATA
MODEL_OVERRIDES.update(STAFF_AUTH_METADATA)
from portal_reminders.catalogue import MODEL_METADATA as PORTAL_REMINDER_METADATA
from complaint_workflow.catalogue import MODEL_METADATA as COMPLAINT_WORKFLOW_METADATA
MODEL_OVERRIDES.update(PORTAL_REMINDER_METADATA)
MODEL_OVERRIDES.update(COMPLAINT_WORKFLOW_METADATA)
from complaint_conversations.catalogue import MODEL_METADATA as CONVERSATION_METADATA
MODEL_OVERRIDES.update(CONVERSATION_METADATA)

from complaint_publications.catalogue import MODEL_METADATA as COMPLAINT_PUBLICATION_METADATA
MODEL_OVERRIDES.update(COMPLAINT_PUBLICATION_METADATA)
from portal_lafs.catalogue import MODEL_METADATA as PORTAL_LAF_METADATA
MODEL_OVERRIDES.update(PORTAL_LAF_METADATA)

from sheet_publications.catalogue import MODEL_METADATA as SHEET_METADATA
MODEL_OVERRIDES.update(SHEET_METADATA)
