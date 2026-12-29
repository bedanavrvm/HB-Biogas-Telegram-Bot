"""Controlled Mini App capability catalogue and effective-access resolver.

The catalogue deliberately lives in code: endpoints and UI modules need stable,
reviewable capability keys.  Administrators may change which *existing role*
receives each capability through ``WorkflowRoleCapability``; they cannot invent
an unguarded capability or a role that the workflow does not understand.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable

from core.services.access_policies import BUSINESS_ADMIN_ROLE, OPERATIONS_ADMIN_ROLE


@dataclass(frozen=True)
class CapabilityDefinition:
    key: str
    workflow: str
    label: str
    module: str
    default_roles: frozenset[str]
    requires: tuple[str, ...] = ()


def _roles(*roles: str) -> frozenset[str]:
    return frozenset(roles)


_STATIC_CAPABILITIES: tuple[CapabilityDefinition, ...] = (
    CapabilityDefinition('origination.application.delete', 'loan_origination', 'Delete own unsigned application', 'Origination', _roles('JBL_OFFICER', 'IT'), ('origination.view',)),
    CapabilityDefinition('origination.application.invalidate', 'loan_origination', 'Invalidate own signed application', 'Origination', _roles('JBL_OFFICER', 'IT'), ('origination.view',)),
    CapabilityDefinition('origination.identity.phone.verify', 'loan_origination', 'Check Applicant phone registration (IT pilot)', 'Applicant identity', _roles('IT'), ('origination.view',)),
    # Jawabu Portal: a view capability owns a screen; write capabilities own
    # consequential actions on that screen.
    CapabilityDefinition('portal.dashboard.view', 'jawabu_portal', 'View role-tailored Home', 'Home', _roles('JBL_OFFICER', 'CREDIT_ANALYST', 'HB_STAFF', 'BM', 'MANAGEMENT', OPERATIONS_ADMIN_ROLE, 'IT', BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.performance.view', 'jawabu_portal', 'View Portal team and personal performance', 'Dashboard', _roles('JBL_OFFICER', 'CREDIT_ANALYST', 'HB_STAFF', OPERATIONS_ADMIN_ROLE, 'IT', BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.performance.people.view', 'jawabu_portal', 'View named Portal performance', 'Dashboard', _roles('IT', BUSINESS_ADMIN_ROLE), ('portal.performance.view',)),
    CapabilityDefinition('portal.case.read', 'jawabu_portal', 'View all cases and case history', 'Cases', _roles('JBL_OFFICER', 'CREDIT_ANALYST', 'HB_STAFF', OPERATIONS_ADMIN_ROLE, 'IT', BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.case.correct', 'jawabu_portal', 'Correct case master data with audit evidence', 'Cases', _roles(OPERATIONS_ADMIN_ROLE, 'IT'), ('portal.case.read',)),
    CapabilityDefinition('portal.deferred.view', 'jawabu_portal', 'View deferred cases', 'Cases', _roles('JBL_OFFICER', 'CREDIT_ANALYST', 'HB_STAFF', OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE), ('portal.case.read',)),
    CapabilityDefinition('portal.jbl_queue.view', 'jawabu_portal', 'View JBL visit queue', 'JBL visit', _roles('JBL_OFFICER', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.fca.view', 'jawabu_portal', 'View daily FCA plans and reports', 'JBL visit', _roles('JBL_OFFICER', OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.fca.approve', 'jawabu_portal', 'Approve an FCA', 'JBL visit', _roles(BUSINESS_ADMIN_ROLE), ('portal.fca.view',)),
    CapabilityDefinition('portal.fca.write', 'jawabu_portal', 'Prepare team FCA plans and reports', 'JBL visit', _roles('JBL_OFFICER'), ('portal.fca.view',)),
    CapabilityDefinition('portal.jbl_followup.view', 'jawabu_portal', 'View my submitted JBL visits', 'JBL visit', _roles('JBL_OFFICER'), ('portal.case.read',)),
    CapabilityDefinition('portal.jbl_lead.create', 'jawabu_portal', 'Create a JBL office lead and log its first visit', 'JBL visit', _roles('JBL_OFFICER'), ('portal.jbl_queue.view', 'portal.jbl_visit.write')),
    CapabilityDefinition('portal.jbl_visit.write', 'jawabu_portal', 'Log JBL visit', 'JBL visit', _roles('JBL_OFFICER'), ('portal.jbl_queue.view',)),
    CapabilityDefinition('portal.jbl_media.view', 'jawabu_portal', 'View JBL visit media', 'JBL visit', _roles('JBL_OFFICER', 'CREDIT_ANALYST', OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE), ('portal.case.read',)),
    CapabilityDefinition('portal.jbl_media.write', 'jawabu_portal', 'Upload JBL visit media', 'JBL visit', _roles('JBL_OFFICER'), ('portal.jbl_queue.view',)),
    CapabilityDefinition('portal.credit_queue.view', 'jawabu_portal', 'View credit queue', 'Credit', _roles('JBL_OFFICER', 'CREDIT_ANALYST', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.credit.write', 'jawabu_portal', 'Record credit analysis', 'Credit', _roles('JBL_OFFICER', 'CREDIT_ANALYST', OPERATIONS_ADMIN_ROLE), ('portal.credit_queue.view',)),
    CapabilityDefinition('portal.final_review.view', 'jawabu_portal', 'View Head of Rural review', 'Review', _roles(BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.final_review.write', 'jawabu_portal', 'Record final and payment review', 'Review', _roles(BUSINESS_ADMIN_ROLE), ('portal.final_review.view',)),
    CapabilityDefinition('portal.requisition.view', 'jawabu_portal', 'View requisition queue', 'Orders', _roles('JBL_OFFICER', 'HB_STAFF', OPERATIONS_ADMIN_ROLE, 'IT')),
    CapabilityDefinition('portal.requisition.write', 'jawabu_portal', 'Assign orders and generate requisitions', 'Orders', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE), ('portal.requisition.view',)),
    CapabilityDefinition('portal.requisition.finalize', 'jawabu_portal', 'Finalize official requisition orders', 'Orders', _roles(OPERATIONS_ADMIN_ROLE), ('portal.requisition.view',)),
    CapabilityDefinition('portal.requisition.sequence.manage', 'jawabu_portal', 'Align the official requisition number sequence', 'Orders', _roles('IT', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.batches.view', 'jawabu_portal', 'View requisition batches', 'Orders', _roles(OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.hb_deposit.view', 'jawabu_portal', 'View HB pre-visit deposits and Activity', 'HomeBiogas deposits', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE), ('portal.hb_action.view',)),
    CapabilityDefinition('portal.hb_deposit.write', 'jawabu_portal', 'Record and correct HB pre-visit deposit totals', 'HomeBiogas deposits', _roles('HB_STAFF'), ('portal.hb_deposit.view',)),
    CapabilityDefinition('portal.hb_action.view', 'jawabu_portal', 'View HomeBiogas installation and commissioning work', 'HomeBiogas action', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.hb_action.write', 'jawabu_portal', 'Record installation and commissioning progress', 'HomeBiogas action', _roles('HB_STAFF'), ('portal.hb_action.view',)),
    CapabilityDefinition('portal.hb_action.correct', 'jawabu_portal', 'Correct installation and commissioning records with audit evidence', 'HomeBiogas action', _roles('HB_STAFF'), ('portal.hb_action.view',)),
    CapabilityDefinition('portal.invoice.view', 'jawabu_portal', 'View invoices', 'Invoices', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.invoice.write', 'jawabu_portal', 'Upload, match, and edit invoices', 'Invoices', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE), ('portal.invoice.view',)),
    CapabilityDefinition('portal.invoice_identity.manage', 'jawabu_portal', 'Verify invoice identity and manage invoice-name changes', 'Invoices', _roles(OPERATIONS_ADMIN_ROLE), ('portal.invoice.view',)),
    CapabilityDefinition('portal.payment.view', 'jawabu_portal', 'View payment workspace', 'Payments', _roles('JBL_OFFICER', 'HB_STAFF', OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.payment.prepare', 'jawabu_portal', 'Prepare payment batch', 'Payments', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE), ('portal.payment.view',)),
    CapabilityDefinition('portal.payment.review', 'jawabu_portal', 'Approve payment cases', 'Payments', _roles('JBL_OFFICER', BUSINESS_ADMIN_ROLE), ('portal.payment.view',)),
    CapabilityDefinition('portal.payment.generate', 'jawabu_portal', 'Generate reviewed payment workbook', 'Payments', _roles(BUSINESS_ADMIN_ROLE), ('portal.payment.review',)),
    CapabilityDefinition('portal.payment.packages.manage', 'jawabu_portal', 'Manage Portal payment packages', 'Payments', _roles('IT'), ('portal.settings.operations.view',)),
    CapabilityDefinition('portal.payment.sequence.manage', 'jawabu_portal', 'Align the official payment number sequence', 'Payments', _roles('IT', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.approval.delegation.authorize', 'jawabu_portal', 'Authorize temporary approval delegation', 'Review controls', _roles(BUSINESS_ADMIN_ROLE), ('portal.case.read',)),
    CapabilityDefinition('portal.documents.view', 'jawabu_portal', 'View generated documents', 'Documents', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('portal.documents.regenerate', 'jawabu_portal', 'Regenerate generated documents', 'Documents', _roles('HB_STAFF', OPERATIONS_ADMIN_ROLE), ('portal.documents.view',)),
    CapabilityDefinition('portal.documents.sign', 'jawabu_portal', 'Upload and attest physically signed documents', 'Documents', _roles(OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE), ('portal.documents.view',)),
    CapabilityDefinition('origination.view', 'loan_origination', 'View loan origination applications', 'Origination', _roles('JBL_OFFICER', 'BM', 'MANAGEMENT', 'CA', OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('origination.create', 'loan_origination', 'Create and edit loan origination applications', 'Origination', _roles('JBL_OFFICER'), ('origination.view',)),
    CapabilityDefinition('origination.review', 'loan_origination', 'Review loan origination applications', 'Origination', _roles(OPERATIONS_ADMIN_ROLE, BUSINESS_ADMIN_ROLE), ('origination.view',)),
    CapabilityDefinition('origination.signing.start', 'loan_origination', 'Start approved origination signing packages', 'Origination', _roles(OPERATIONS_ADMIN_ROLE), ('origination.review',)),
    CapabilityDefinition('origination.signing.staff', 'loan_origination', 'Complete assigned staff signature slots', 'Origination', _roles('JBL_OFFICER', 'BM', 'MANAGEMENT', 'CA'), ('origination.view',)),
    # SysUp remains an IT-only source-review workflow. FarmUp has a dedicated
    # intake screen and independently governed read/stage/commit actions.
    CapabilityDefinition('portal.legacy.manage', 'jawabu_portal', 'Import reviewed historical Master Data', 'Imports', _roles('IT'), ('portal.case.read',)),
    CapabilityDefinition('portal.imports.view', 'jawabu_portal', 'Stage and review SysUp imports', 'Imports', _roles('IT', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.imports.commit', 'jawabu_portal', 'Commit reviewed SysUp borrower data', 'Imports', _roles('IT', OPERATIONS_ADMIN_ROLE), ('portal.imports.view',)),
    CapabilityDefinition('portal.farmup.view', 'jawabu_portal', 'View FarmUp intake batches', 'Data intake', _roles('IT', OPERATIONS_ADMIN_ROLE)),
    CapabilityDefinition('portal.farmup.stage', 'jawabu_portal', 'Stage FarmUp intake files', 'Data intake', _roles('IT', OPERATIONS_ADMIN_ROLE), ('portal.farmup.view',)),
    CapabilityDefinition('portal.farmup.commit', 'jawabu_portal', 'Correct and commit FarmUp intake rows', 'Data intake', _roles('IT', OPERATIONS_ADMIN_ROLE), ('portal.farmup.view',)),
    # Reports are intentionally an IT-only, catalogue-constrained view of the
    # Portal case model. They never grant case, document, or media access.
    CapabilityDefinition('portal.reports.view', 'jawabu_portal', 'View controlled Portal reports', 'Reporting', _roles('IT')),
    CapabilityDefinition('portal.reports.manage', 'jawabu_portal', 'Create and manage controlled Portal reports', 'Reporting', _roles('IT'), ('portal.reports.view',)),
    CapabilityDefinition('portal.settings.operations.view', 'jawabu_portal', 'View Portal operational settings', 'Operations', _roles(OPERATIONS_ADMIN_ROLE, 'IT')),
    CapabilityDefinition('portal.tat.targets.manage', 'jawabu_portal', 'Manage Portal pipeline TAT targets', 'TAT settings', _roles('IT'), ('portal.settings.operations.view',)),
    CapabilityDefinition('portal.health.read', 'jawabu_portal', 'View workflow health', 'Operations', _roles(OPERATIONS_ADMIN_ROLE, 'IT')),
    CapabilityDefinition('portal.health.maintenance.manage', 'jawabu_portal', 'Set Portal maintenance mode', 'Operations', _roles('IT'), ('portal.health.read',)),
    CapabilityDefinition('portal.publication.retry', 'jawabu_portal', 'Retry durable Portal register publication', 'Operations', _roles(OPERATIONS_ADMIN_ROLE, 'IT'), ('portal.case.read',)),
    CapabilityDefinition('portal.workspace.manage', 'jawabu_portal', 'Use private saved views, pins, and recents', 'IT support', _roles('IT'), ('portal.case.read',)),
    # Complaint cases.
    CapabilityDefinition('complaint.queue.view', 'complaint_cases', 'View complaint queue', 'Cases', _roles('OFFICER', 'MANAGER', 'HB_STAFF', 'IT')),
    CapabilityDefinition('complaint.legacy.manage', 'complaint_cases', 'Import reviewed historical complaints', 'Legacy import', _roles('IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.create', 'complaint_cases', 'Create complaints', 'Cases', _roles('OFFICER', 'MANAGER', 'HB_STAFF'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.details.complete', 'complaint_cases', 'Complete missing complaint intake details', 'Cases', _roles('OFFICER', 'MANAGER'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.update', 'complaint_cases', 'Legacy complaint transition endpoint', 'Compatibility', _roles('MANAGER'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.verify', 'complaint_cases', 'Verify or return a fix', 'Transitions', _roles('OFFICER', 'MANAGER', 'HB_STAFF'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.close', 'complaint_cases', 'Record a fix or resolve a legacy complaint', 'Transitions', _roles('OFFICER', 'MANAGER', 'HB_STAFF'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.comment', 'complaint_cases', 'Add resolution comments', 'Cases', _roles('OFFICER', 'MANAGER', 'HB_STAFF'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.conversation.participate', 'complaint_cases', 'Participate in the staff conversation', 'Cases', _roles('OFFICER', 'MANAGER', 'HB_STAFF', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.verification.comment', 'complaint_cases', 'Add verification comments', 'Cases', _roles('OFFICER', 'MANAGER', 'HB_STAFF', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.reopen', 'complaint_cases', 'Reopen complaints', 'Transitions', _roles('OFFICER', 'MANAGER', 'HB_STAFF', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.source.view', 'complaint_cases', 'View confidential complaint source', 'Evidence', _roles('MANAGER'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.evidence.view', 'complaint_cases', 'View complaint evidence', 'Evidence', _roles('OFFICER', 'MANAGER', 'HB_STAFF', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.evidence.manage', 'complaint_cases', 'Upload complaint evidence', 'Evidence', _roles('OFFICER', 'MANAGER', 'HB_STAFF', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.sync.retry', 'complaint_cases', 'Retry complaint register publication', 'Operations', _roles('MANAGER', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.export', 'complaint_cases', 'Export the global complaint register', 'Cases', _roles('OFFICER', 'MANAGER', 'IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.reports.view', 'complaint_cases', 'View complaint management reports', 'Reporting', _roles('IT'), ('complaint.queue.view',)),
    CapabilityDefinition('complaint.case.manage', 'complaint_cases', 'Legacy complaint manager access', 'Cases', _roles('MANAGER'), ('complaint.queue.view',)),
    # TAT tracker.  Individual stages are appended dynamically below.
    CapabilityDefinition('tat.home.view', 'tat_tracker', 'View TAT queue', 'Queue', _roles('BRO', BUSINESS_ADMIN_ROLE, 'CA', 'BM', 'SECRETARY', 'CHAIR', 'LOAN_APPROVER', 'FINANCE', 'IT', 'MANAGEMENT')),
    CapabilityDefinition('tat.recognition.view', 'tat_tracker', 'View team and personal TAT recognition', 'Reporting', _roles('BRO', BUSINESS_ADMIN_ROLE, 'CA', 'BM', 'SECRETARY', 'CHAIR', 'LOAN_APPROVER', 'FINANCE', 'IT', 'MANAGEMENT'), ('tat.home.view',)),
    CapabilityDefinition('tat.recognition.people.view', 'tat_tracker', 'View named TAT recognition', 'Reporting', _roles('IT', 'MANAGEMENT'), ('tat.recognition.view',)),
    CapabilityDefinition('tat.reports.view', 'tat_tracker', 'View TAT reports', 'Reporting', _roles('IT', 'MANAGEMENT'), ('tat.home.view',)),
    CapabilityDefinition('tat.reports.people.view', 'tat_tracker', 'View named TAT performance', 'Reporting', _roles('IT', 'MANAGEMENT'), ('tat.reports.view',)),
    *(CapabilityDefinition(
        f'tat.reports.insight.{key}', 'tat_tracker', f'View TAT report: {label}', 'Report insights',
        _roles('IT') if key == 'target_review_signals' else _roles('IT', 'MANAGEMENT'),
        ('tat.reports.view',),
    ) for key, label in (
        ('trend', 'Workload over Time'), ('case_progression', 'Case Stage Progression'),
        ('backlog_age', 'Current-stage Backlog Age'), ('sla_compliance', 'SLA Compliance'),
        ('tat_percentiles', 'TAT Percentiles'), ('stage_target', 'Stage Against Target'),
        ('explorer', 'Operational Comparison'), ('heatmap', 'Operational Heatmap'),
        ('target_review_signals', 'Target Review Signals'), ('oldest_cases', 'Oldest Active Cases'),
    )),
    CapabilityDefinition('tat.case.create', 'tat_tracker', 'Create TAT cases', 'Cases', _roles('BRO', BUSINESS_ADMIN_ROLE, 'IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.case.search', 'tat_tracker', 'Search TAT cases', 'Cases', _roles('BRO', BUSINESS_ADMIN_ROLE, 'CA', 'BM', 'SECRETARY', 'CHAIR', 'LOAN_APPROVER', 'FINANCE', 'IT', 'MANAGEMENT'), ('tat.home.view',)),
    CapabilityDefinition('tat.case.correct', 'tat_tracker', 'Correct TAT case details', 'Cases', _roles('BRO', 'IT', BUSINESS_ADMIN_ROLE), ('tat.home.view',)),
    CapabilityDefinition('tat.stage.correct', 'tat_tracker', 'Correct completed TAT stages', 'Cases', _roles('IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.publication.retry', 'tat_tracker', 'Retry TAT Sheet updates', 'Operations', _roles('IT'), ('tat.home.view',)),
    # Built-in actions must be discoverable even while a product is unavailable
    # or a worker cached the catalogue before its stage configuration changed.
    CapabilityDefinition('tat.stage.bm_analysis_approval.update', 'tat_tracker', 'Record BM analysis approval', 'TAT stages', _roles('BM', 'IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.batch.upload', 'tat_tracker', 'Upload TAT case batches', 'Cases', _roles('BRO', 'IT')),
    CapabilityDefinition('tat.targets.manage', 'tat_tracker', 'Manage TAT targets (legacy)', 'Settings', _roles('IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.settings.targets.propose', 'tat_tracker', 'Propose TAT target changes', 'Settings', _roles('IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.settings.targets.approve', 'tat_tracker', 'Approve TAT target changes', 'Settings', _roles(BUSINESS_ADMIN_ROLE), ('tat.home.view',)),
    CapabilityDefinition('tat.settings.calendar.propose', 'tat_tracker', 'Propose business calendar changes', 'Settings', _roles('IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.settings.calendar.approve', 'tat_tracker', 'Approve business calendar changes', 'Settings', _roles(BUSINESS_ADMIN_ROLE), ('tat.home.view',)),
    CapabilityDefinition('tat.settings.escalation.propose', 'tat_tracker', 'Propose TAT escalation changes', 'Settings', _roles('IT'), ('tat.home.view',)),
    CapabilityDefinition('tat.settings.escalation.approve', 'tat_tracker', 'Approve TAT escalation changes', 'Settings', _roles(BUSINESS_ADMIN_ROLE), ('tat.home.view',)),
    # SPIN / Credit Analysis.
    CapabilityDefinition('spin.request.view', 'spin_credit_analysis', 'View SPIN requests', 'Requests', _roles('CREDIT_ANALYST', 'IT', BUSINESS_ADMIN_ROLE)),
    CapabilityDefinition('spin.request.create', 'spin_credit_analysis', 'Create SPIN requests', 'Requests', _roles('CREDIT_ANALYST', BUSINESS_ADMIN_ROLE), ('spin.request.view',)),
    CapabilityDefinition('spin.request.review', 'spin_credit_analysis', 'Review and correct SPIN requests', 'Requests', _roles('CREDIT_ANALYST', BUSINESS_ADMIN_ROLE), ('spin.request.view',)),
    CapabilityDefinition('spin.request.complete', 'spin_credit_analysis', 'Complete SPIN analysis and upload reports', 'Requests', _roles('CREDIT_ANALYST', BUSINESS_ADMIN_ROLE), ('spin.request.view',)),
    CapabilityDefinition('spin.batch.review', 'spin_credit_analysis', 'Resolve SPIN batch review items', 'Requests', _roles('CREDIT_ANALYST', BUSINESS_ADMIN_ROLE), ('spin.request.view',)),
)


@lru_cache(maxsize=1)
def capability_definitions() -> tuple[CapabilityDefinition, ...]:
    """Return static capabilities plus the configured TAT stage catalogue."""
    definitions = list(_STATIC_CAPABILITIES)
    try:
        # Lazy import avoids a module cycle while the TAT service starts.
        from core.services.tat_tracker import configured_products

        stages: dict[str, tuple[str, str]] = {}
        for product in configured_products():
            for stage in product.stages:
                stages.setdefault(stage.key, (stage.label, stage.role))
        for stage_key, (label, role) in sorted(stages.items()):
            if any(item.key == f'tat.stage.{stage_key}.update' for item in definitions):
                continue
            definitions.append(CapabilityDefinition(
                f'tat.stage.{stage_key}.update',
                'tat_tracker',
                f'Update TAT stage: {label}',
                'TAT stages',
                _roles(role, 'IT'),
                ('tat.home.view',),
            ))
    except Exception:
        # A broken optional TAT configuration must not make every other Mini
        # App permissive; known static capabilities remain available.
        pass
    return tuple(definitions)


def capability_definition(workflow: str, key: str) -> CapabilityDefinition | None:
    workflow = str(workflow or '').strip()
    key = str(key or '').strip()
    return next((item for item in capability_definitions() if item.workflow == workflow and item.key == key), None)


def capabilities_for_workflow(workflow: str) -> tuple[CapabilityDefinition, ...]:
    return tuple(item for item in capability_definitions() if item.workflow == workflow)


def default_enabled_capability_keys(workflow: str, role: str) -> set[str]:
    normalized_role = str(role or '').strip().upper()
    if normalized_role == 'IT':
        return {item.key for item in capabilities_for_workflow(workflow)}
    return {
        item.key for item in capabilities_for_workflow(workflow)
        if normalized_role in item.default_roles
    }


def dependency_closure(workflow: str, capability_keys: Iterable[str]) -> set[str]:
    """Add required screen capabilities and ignore invalid supplied keys."""
    available = {item.key: item for item in capabilities_for_workflow(workflow)}
    selected = {key for key in capability_keys if key in available}
    pending = list(selected)
    while pending:
        key = pending.pop()
        for required in available[key].requires:
            if required not in selected and required in available:
                selected.add(required)
                pending.append(required)
    return selected


def _policy_enabled_keys(workflow: str, roles: Iterable[str]) -> set[str]:
    from core.models import WorkflowRoleCapability

    normalized_roles = {str(role or '').strip().upper() for role in roles if str(role or '').strip()}
    if not normalized_roles:
        return set()
    return set(
        WorkflowRoleCapability.objects.filter(
            workflow=workflow,
            role__in=normalized_roles,
            effect=WorkflowRoleCapability.EFFECT_ALLOW,
        ).values_list('capability_key', flat=True)
    )


def effective_capability_keys(user, workflow: str, *, access: dict | None = None) -> set[str]:
    """Return policy-approved capabilities for an already scope-authorized user."""
    if not user or not user.is_active:
        return set()
    available = {item.key for item in capabilities_for_workflow(workflow)}
    # A Django Superuser is the technical break-glass authority requested for
    # this deployment.  It is intentionally separate from BUSINESS_ADMIN
    # (Head of Rural): ordinary staff still receive only the matrix policy and
    # every action continues to carry its normal audit identity.
    if user.is_superuser:
        return available
    roles = (access or {}).get('roles') or []
    if any(str(role or '').strip().upper() == 'IT' for role in roles):
        return available
    enabled = _policy_enabled_keys(workflow, roles).intersection(available)
    if workflow == 'tat_tracker':
        enabled = {key for key in enabled if not key.startswith('tat.reports.insight.') or 'tat.reports.view' in enabled}
        if 'tat.reports.people.view' in enabled and 'tat.reports.view' not in enabled:
            enabled.discard('tat.reports.people.view')
        enabled.discard('tat.reports.insight.target_review_signals')
    return enabled


def has_capability(user, workflow: str, capability_key: str, *, access: dict | None = None) -> bool:
    if capability_definition(workflow, capability_key) is None:
        return False
    return capability_key in effective_capability_keys(user, workflow, access=access)


def capabilities_payload(user, workflow: str, *, access: dict | None = None) -> list[str]:
    return sorted(effective_capability_keys(user, workflow, access=access))
