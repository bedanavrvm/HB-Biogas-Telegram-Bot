"""Internal, query-time timeline projections for workflow case views.

The source workflow events remain the audit record.  This module only joins
those immutable records with related operational artifacts for staff-facing
history.  It intentionally has no write or synchronization side effects.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from django.db.models import Q
from core.services.activity_changes import recorded_changes

from core.models import (
    JawabuDataQualityResolution,
    JawabuFarmerMaster,
    JawabuPipelineEvent,
    JawabuCustomerFieldProvenance,
    MediaAttachment,
    ParsedInvoice,
    PaymentDocument,
    RequisitionBatch,
    TatTrackerCase,
    WorkflowTimelineAnnotation,
)


def _actor_name(user, fallback: str = '') -> str:
    if user is None:
        return str(fallback or '')
    return user.get_full_name() or user.get_username() or str(fallback or '')


def _origin(source: str) -> str:
    source = str(source or '').strip().lower()
    if source in {'sheet_sync', 'system_export', 'imab', 'sync'}:
        return 'synchronization'
    if source in {'system', 'automation', 'workflow_transition'}:
        return 'automation'
    if source in {'admin_correction', 'admin'}:
        return 'admin'
    if source in {'mini_app', 'portal', 'telegram'}:
        return 'staff'
    return source or 'system'


def _annotations(workflow: str, subject_id: str) -> tuple[dict[str, WorkflowTimelineAnnotation], list[WorkflowTimelineAnnotation]]:
    rows = list(WorkflowTimelineAnnotation.objects.filter(
        workflow=workflow,
        subject_id=str(subject_id),
    ).select_related('actor', 'authority_user'))
    redactions = {
        row.source_event_id: row
        for row in rows
        if row.kind == 'redaction'
    }
    return redactions, rows


def _entry(
    *,
    source_id: str,
    action: str,
    occurred_at,
    actor: str = '',
    authority: str = '',
    source: str = 'system',
    stage: str = '',
    detail: str = '',
    artifact: dict[str, str] | None = None,
    redaction: WorkflowTimelineAnnotation | None = None,
    kind: str = 'event',
    operation_id: str = '',
    changes: list | None = None,
) -> dict[str, Any]:
    public_id = source_id.split(':', 1)[1] if source_id.startswith('jawabu:') else source_id
    entry = {
        # Jawabu Case 360 historically exposed the raw pipeline UUID as `id`.
        # Preserve that contract while carrying the cross-source identifier in
        # `source_event_id` for annotations and future clients.
        'id': public_id,
        'source_event_id': source_id,
        'action': action,
        'title': 'Signed invoice-name agreement accepted' if action == 'invoice_name_agreement_accepted' else action.replace('_', ' ').strip().title(),
        'kind': kind,
        'stage': stage,
        'actor': actor,
        'authority': authority,
        'source': source,
        'origin': _origin(source),
        'detail': detail,
        'occurred_at': occurred_at.isoformat(),
        'artifact': artifact,
        'redacted': bool(redaction),
        'redaction_reason': str(redaction.note or '') if redaction else '',
        'operation_id': str(operation_id or ''),
        'changes': [] if redaction else (changes or []),
    }
    if redaction:
        entry['detail'] = 'Sensitive event content has been redacted.'
        entry['artifact'] = None
    return entry


def _annotation_entries(rows: Iterable[WorkflowTimelineAnnotation]) -> list[dict[str, Any]]:
    entries = []
    for row in rows:
        if row.kind == 'redaction':
            action = 'timeline_entry_redacted'
            detail = row.note or 'Sensitive content redacted by an authorised staff member.'
        elif row.kind == 'correction':
            action = 'timeline_entry_corrected'
            detail = row.note
        else:
            action = 'timeline_artifact_linked'
            detail = row.note
        entries.append(_entry(
            source_id=f'annotation:{row.id}',
            action=action,
            occurred_at=row.created_at,
            actor=_actor_name(row.actor),
            authority=_actor_name(row.authority_user),
            source='admin_correction',
            detail=detail,
            artifact={'name': row.artifact_name, 'url': row.artifact_url} if row.artifact_url else None,
            kind='annotation',
        ))
    return entries


def _timeline_minute(entry: dict[str, Any]) -> str:
    """Return the local event minute used only for staff-facing grouping."""
    return str(entry.get('occurred_at') or '')[:16]


def _append_timeline_children(parent: dict[str, Any], children: Iterable[dict[str, Any]]) -> None:
    """Append evidence once while retaining its immutable source identifier."""
    existing = {str(item.get('source_event_id') or '') for item in parent.setdefault('children', [])}
    for child in children:
        source_event_id = str(child.get('source_event_id') or '')
        if source_event_id and source_event_id in existing:
            continue
        parent['children'].append(child)
        existing.add(source_event_id)


def _group_same_moment_activity(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn noisy import/upload receipts into one operational staff event.

    The immutable pipeline, provenance, and media records are retained as
    expandable children.  This is deliberately a read projection: it changes
    neither the audit ledger nor the underlying event sequence.
    """
    remaining = list(entries)

    # FarmUp commonly creates one intake event and a provenance event per
    # field.  Staff need to see one import, with the changed fields available
    # only if they open it.
    provenance_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in remaining:
        if entry.get('action') != 'customer_field_synchronized':
            continue
        source = str(entry.get('source') or '').strip().casefold()
        provenance_groups.setdefault((_timeline_minute(entry), source), []).append(entry)
    for (minute, source), children in provenance_groups.items():
        parent = next((entry for entry in remaining if (
            entry.get('action') == 'application_imported'
            and _timeline_minute(entry) == minute
            and str(entry.get('source') or '').strip().casefold() == source
        )), None)
        if parent is None:
            first = children[0]
            parent = _entry(
                source_id=f"timeline:source-sync:{minute}:{source or 'system'}",
                action='source_record_synchronized',
                occurred_at=datetime.fromisoformat(first['occurred_at']),
                actor=first.get('actor', ''),
                source=first.get('source', 'system'),
                stage='identity',
                detail='',
                kind='event',
            )
            parent['title'] = 'Customer details updated'
            parent['children'] = []
            remaining.append(parent)
        _append_timeline_children(parent, children)
        parent['detail'] = f"{len(children)} fields updated from {source.title() if source else 'the import'}."
        remaining = [entry for entry in remaining if entry not in children]

    # A completed JBL visit can write its completion receipt, generic media
    # receipts, and individual evidence files in the same request/minute.
    # Present the visit once, then place all supporting uploads beneath it.
    media_actions = {'jbl_media_uploaded', 'visit_media_uploaded'}
    media_by_minute: dict[str, list[dict[str, Any]]] = {}
    for entry in remaining:
        if entry.get('action') in media_actions and entry.get('stage') == 'jbl_visit':
            media_by_minute.setdefault(_timeline_minute(entry), []).append(entry)
    for minute, media_entries in media_by_minute.items():
        parent = next((entry for entry in remaining if (
            entry.get('action') == 'jbl_visit_completed'
            and _timeline_minute(entry) == minute
        )), None)
        if parent is None:
            first = media_entries[0]
            parent = _entry(
                source_id=f'timeline:jbl-visit-media:{minute}',
                action='jbl_visit_evidence_recorded',
                occurred_at=datetime.fromisoformat(first['occurred_at']),
                actor=first.get('actor', ''),
                source='portal',
                stage='jbl_visit',
                kind='event',
            )
            parent['title'] = 'JBL visit evidence recorded'
            parent['children'] = []
            remaining.append(parent)
        for media_entry in media_entries:
            # Generic media receipts are useful only as their attached files;
            # do not show a second empty "media uploaded" row.
            if media_entry.get('action') == 'jbl_media_uploaded':
                _append_timeline_children(parent, media_entry.get('children') or [])
            else:
                _append_timeline_children(parent, [media_entry])
        remaining = [entry for entry in remaining if entry not in media_entries]

    remaining.sort(key=lambda item: item['occurred_at'], reverse=True)
    return remaining


def _related_applications(farmer, scope):
    from django.db.models import Q
    from core.services.identifiers import normalize_kenyan_phone
    from core.services.jawabu_case_reference import display_case_reference
    from core.services.jawabu_master import is_valid_national_id
    from core.services.presentation import display_name

    match = Q(customer_id=farmer.customer_id) if farmer.customer_id else Q()
    national_id = (farmer.national_id or '').strip()
    phone = normalize_kenyan_phone(farmer.primary_phone)
    if scope is not None:
        if is_valid_national_id(national_id):
            match |= Q(national_id=national_id)
        if phone:
            match |= Q(primary_phone__in=[phone, '+' + phone, '0' + phone[3:], phone[3:]])
    if not match:
        return []
    cases = scope if scope is not None else farmer.customer.applications.all()
    result = []
    for case in cases.filter(match).exclude(pk=farmer.pk).order_by('-updated_at', 'pk')[:20]:
        confirmed = bool(farmer.customer_id and farmer.customer_id == case.customer_id)
        label = 'Same customer' if confirmed else (
            'Matching ID' if national_id and national_id == case.national_id else 'Matching phone')
        result.append({'id': str(case.pk), 'reference': display_case_reference(case),
                       'unit_number': case.unit_number if confirmed else None, 'match': label,
                       'status': case.status, 'customer_name': display_name(case.customer_name)})
    return result


def jawabu_case_timeline(farmer: JawabuFarmerMaster, *, related_scope=None) -> dict[str, Any]:
    """Return the unified internal history for a Jawabu application."""
    redactions, annotations = _annotations('jawabu_pipeline', str(farmer.pk))
    entries: list[dict[str, Any]] = []
    # Keep a pathological event history from holding a mobile request open
    # indefinitely. The complete append-only ledger remains in Django/Admin;
    # Case History is a bounded operational projection.
    for event in farmer.pipeline_events.select_related('actor_user', 'authority_user').order_by('-occurred_at', '-created_at')[:500]:
        source_id = f'jawabu:{event.id}'
        entry = _entry(
            source_id=source_id,
            action=event.action,
            occurred_at=event.occurred_at,
            actor=_actor_name(event.actor_user, event.actor),
            authority=_actor_name(event.authority_user),
            source=event.source,
            stage=event.stage_key,
            detail=event.reason,
            redaction=redactions.get(source_id),
            operation_id=event.request_id,
        )
        entry['changes'] = [] if entry['redacted'] else recorded_changes(event.old_values, event.new_values)
        entries.append(entry)

    # Post-order work belongs to the HB domain.  It is surfaced here as a
    # parent action, not copied into the Portal event log.
    from hb_operations.models import HomeBiogasActionEvent
    for event in HomeBiogasActionEvent.objects.filter(action__farmer=farmer).select_related('actor').order_by('-created_at')[:100]:
        source_id = f'hb:{event.id}'
        entry = _entry(
            source_id=source_id,
            action=event.event_type,
            occurred_at=event.created_at,
            actor=_actor_name(event.actor, event.actor_label),
            source='portal',
            stage='homebiogas',
            detail=event.reason,
            redaction=redactions.get(source_id),
            operation_id=event.request_id,
        )
        entry['changes'] = [] if entry['redacted'] else recorded_changes(event.previous_values, event.new_values)
        entries.append(entry)

    for provenance in farmer.field_provenance.order_by('-occurred_at')[:100]:
        source_id = f'provenance:{provenance.id}'
        entries.append(_entry(
            source_id=source_id,
            action='customer_field_synchronized',
            occurred_at=provenance.occurred_at,
            actor=provenance.actor,
            source=provenance.source,
            stage='identity',
            detail=f'{provenance.field_name} updated from {provenance.source_reference or provenance.source}.',
            redaction=redactions.get(source_id),
            kind='provenance',
            changes=recorded_changes({provenance.field_name: provenance.old_value}, {provenance.field_name: provenance.new_value}),
        ))

    for resolution in JawabuDataQualityResolution.objects.filter(issue__farmer=farmer).select_related('issue').order_by('-created_at')[:100]:
        source_id = f'quality:{resolution.id}'
        entries.append(_entry(
            source_id=source_id,
            action=f'data_quality_{resolution.action}',
            occurred_at=resolution.created_at,
            actor=resolution.actor,
            source='admin_correction',
            stage='data_quality',
            detail=resolution.note,
            redaction=redactions.get(source_id),
            kind='data_quality',
        ))

    national_id = str(farmer.national_id or '').strip()
    if national_id or farmer.pk:
        media_query = Q(jawabu_farmer=farmer)
        if national_id:
            media_query |= Q(
                business_key_type='id_number', business_key_value=national_id,
            )
        for media in MediaAttachment.objects.filter(
            media_query, upload_status='success',
        ).order_by('-created_at')[:100]:
            source_id = f'media:{media.id}'
            media_entry = _entry(
                source_id=source_id,
                action='visit_media_uploaded',
                occurred_at=media.created_at,
                actor=media.sender,
                source='telegram',
                stage='jbl_visit',
                detail=media.file_type or 'Visit media',
                artifact={'name': media.original_filename or 'Visit media', 'url': media.drive_url} if media.drive_url else None,
                redaction=redactions.get(source_id),
                kind='document',
                operation_id=media.portal_operation_id,
            )
            media_entry['title'] = str(media.file_type or 'Visit media').replace('_', ' ').title()
            entries.append(media_entry)

    if farmer.order_number:
        from requisitions.services import order_for_farmer
        requisition = order_for_farmer(farmer)
        if requisition:
            source_id = f'requisition:{requisition.id}'
            entries.append(_entry(
                source_id=source_id,
                action='requisition_generated',
                occurred_at=requisition.updated_at,
                actor=requisition.generated_by,
                source='portal',
                stage='order',
                detail=f'Order {requisition.order_number}, version {requisition.version}.',
                artifact={'name': requisition.filename, 'url': requisition.drive_url} if requisition.drive_url else None,
                redaction=redactions.get(source_id),
                kind='document',
            ))

    for invoice in ParsedInvoice.objects.filter(matched_farmer=farmer).select_related('batch').order_by('-updated_at')[:20]:
        source_id = f'invoice:{invoice.id}'
        entries.append(_entry(
            source_id=source_id,
            action=f'invoice_{invoice.status}',
            occurred_at=invoice.updated_at,
            source='synchronization',
            stage='invoice',
            detail=invoice.invoice_no or 'Invoice record',
            artifact={'name': invoice.batch.original_filename, 'url': invoice.batch.drive_url} if invoice.batch.drive_url else None,
            redaction=redactions.get(source_id),
            kind='document',
        ))

    # A payment document is generated from an order batch.  Filtering at the
    # database avoids scanning every historic payment document on every case
    # detail request while retaining all versions for this case's order.
    for document in PaymentDocument.objects.filter(
        order_number=farmer.order_number,
        status__in=['pending_review', 'reviewed', 'final'],
    ).order_by('-updated_at')[:50]:
        source_id = f'payment:{document.id}'
        entries.append(_entry(
            source_id=source_id,
            action=f'payment_{document.status}',
            occurred_at=document.finalized_at or document.reviewed_at or document.updated_at,
            actor=document.finalized_by or document.reviewed_by or document.generated_by,
            source='portal',
            stage='payment',
            detail=f'Payment {document.payment_number or document.order_number}, version {document.version}.',
            artifact={'name': document.filename, 'url': document.drive_url} if document.drive_url else None,
            redaction=redactions.get(source_id),
            kind='document',
        ))

    entries.extend(_annotation_entries(annotations))
    entries.sort(key=lambda item: item['occurred_at'], reverse=True)
    related_cases = _related_applications(farmer, related_scope)
    # A single staff action can generate multiple field/document events.  The
    # UI consumes this grouping to keep the default timeline scannable while
    # retaining every child record on demand.
    grouped: list[dict[str, Any]] = []
    parents = {
        entry['operation_id']: entry
        for entry in entries
        if entry['kind'] == 'event' and entry.get('operation_id')
    }
    for parent in parents.values():
        parent.setdefault('children', [])
    for entry in entries:
        operation_id = entry.get('operation_id') or ''
        is_parent = entry['kind'] == 'event' and bool(operation_id)
        parent = parents.get(operation_id)
        if not is_parent and parent is not None:
            parent['children'].append(entry)
        elif is_parent or parent is None:
            grouped.append(entry)
    grouped.sort(key=lambda item: item['occurred_at'], reverse=True)
    projected = _group_same_moment_activity(grouped)
    for entry in projected:
        if entry['redacted']:
            entry['changes'] = []
            entry['children'] = []
    return {'entries': projected, 'related_cases': related_cases}


def tat_case_timeline(case: TatTrackerCase) -> dict[str, Any]:
    """Return the same normalized history contract for a TAT case."""
    redactions, annotations = _annotations('tat_tracker', str(case.pk))
    entries = []
    operations = {}
    from core.services.tat_tracker import product_for_case, role_display_name
    try:
        stage_kinds = {stage.key: stage.kind for stage in product_for_case(case).stages}
    except ValueError:
        stage_kinds = {}
    earlier_remarks = None
    legacy_values = set()
    for event in case.events.select_related('actor_user', 'authority_user').order_by('-created_at'):
        # These two rows are idempotency/transition receipts created alongside
        # the actual staff event. Keep them in the immutable audit store while
        # omitting the duplicate, technical entry from the staff timeline.
        if (
            event.source == 'workflow_transition'
            and event.stage_key == 'workflow_transition'
            and event.transition_code in {'tat.stage.advance', 'tat.case.update'}
        ):
            continue
        source_id = f'tat:{event.id}'
        if event.stage_key == 'remarks':
            # Existing attributed notes (including redacted ones) must not
            # reappear as a second, unattributed copy of the same content.
            legacy_values.add(event.new_value)
        comment = event.transition_code == 'comment.add'
        timestamp = stage_kinds.get(event.stage_key) == 'timestamp' or event.stage_key == 'created'
        value_kind = ('comment' if comment else 'timestamp_correction' if timestamp and event.source == 'admin_correction'
                      else 'timestamp' if timestamp else 'outcome' if stage_kinds.get(event.stage_key) == 'dropdown' else 'changes')
        entry = _entry(
            source_id=source_id,
            action=event.transition_code or event.stage_key or 'case_updated',
            occurred_at=event.created_at,
            actor=(event.actor_name or _actor_name(event.actor_user)) if comment else _actor_name(event.actor_user, event.actor_name),
            authority=_actor_name(event.authority_user),
            source=event.source,
            stage=event.stage_label or event.stage_key,
            detail=event.new_value if comment else event.reason,
            changes=[] if comment or value_kind == 'timestamp' else recorded_changes({'value': event.old_value}, {'value': event.new_value},
                                     labels={'value': event.stage_label or event.stage_key or 'Value'}),
            redaction=redactions.get(source_id),
            operation_id=str(getattr(event, 'request_id', '') or ''),
        )
        entry['value_kind'] = value_kind
        entry['outcome'] = event.new_value if value_kind == 'outcome' and not entry['redacted'] else ''
        entry['actor_roles'] = ', '.join(role_display_name(role) for role in event.actor_role.split(',') if role) if comment else ''
        if comment and event.old_value and not entry['redacted']:
            earlier_remarks = event.old_value
        request_id = entry['operation_id']
        # Only explicit request/revision linkage can group staff changes.
        # Identical stage names or neighboring timestamps are not evidence.
        key = (request_id, getattr(event.actor_user, 'pk', None) or getattr(event, 'actor_telegram_id', '') or event.actor_name,
               getattr(event.authority_user, 'pk', None), event.source, event.transition_code,
               getattr(event, 'revision_before', None), getattr(event, 'revision_after', None))
        groupable = bool(request_id) and not entry['redacted'] and event.source in {'mini_app','telegram','admin_correction'}
        parent = operations.get(key) if groupable else None
        if parent:
            if not parent.get('children'):
                parent['children'] = [dict(parent, changes=list(parent['changes']))]
            parent['children'].append(entry)
            parent['changes'].extend(entry['changes'])
            if entry['detail'] and entry['detail'] not in parent['detail'].split('\n'):
                parent['detail'] = '\n'.join(filter(None, [parent['detail'], entry['detail']]))
            if parent['stage'] != entry['stage']:
                parent['stage'] = 'Case details updated'
                parent['value_kind'] = 'changes'
                parent['outcome'] = ''
        else:
            entries.append(entry)
            if groupable:
                operations[key] = entry
    entries.extend(_annotation_entries(annotations))
    entries.sort(key=lambda item: item['occurred_at'], reverse=True)
    if earlier_remarks is None and not case.events.filter(transition_code='comment.add').exists():
        # Legacy text has no known author/time. Do not invent either.
        earlier_remarks = case.remarks
    if earlier_remarks and earlier_remarks not in legacy_values:
        entries.append({'id': f'legacy-remarks:{case.pk}', 'stage': 'Earlier remarks', 'detail': earlier_remarks,
                        'value_kind': 'comment', 'actor': '', 'actor_roles': '', 'occurred_at': '',
                        'changes': [], 'redacted': False})
    return {'entries': entries, 'related_cases': []}
