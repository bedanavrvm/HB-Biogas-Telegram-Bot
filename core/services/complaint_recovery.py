"""Complaint register recovery; comment/resolution state is never resubmitted."""
from core.services.complaint_cases import _case_queryset, actor_can, complaint_sheet_projection_enabled
from core.services.miniapp_recovery import issue, page_payload, request_action


def status_payload(group, actor, *, page=1):
    from complaint_publications.services import case_state, recovery_detail, recovery_cases
    cases = recovery_cases(group, actor)
    rows = []
    for case in cases:
        control = case.complaint_control
        enabled = complaint_sheet_projection_enabled(group, case)
        state = case_state(group, actor, case)
        sheet = state['sheet']
        action = request_action('Retry publication', f'/api/complaints/cases/{case.message_id}/sync-retry/', {},
                                'Retry publication for the saved changes?') if sheet['can_retry'] or (state['can_retry'] and state['needs_attention']) else None
        rows.append(issue(control.pk, f'{control.reference_number} · Publication',
            detail=recovery_detail(state),
            reference=sheet['key'] or control.pk,
            status='Needs review' if state['needs_attention'] else 'Configuration required' if not enabled and sheet['tracked'] else 'Waiting',
            action=action, steps=['Ask IT to check publisher health and Google access.',
                'Correct the publication problem, then retry.',
                'Changes are saved; retry publication only.']))
    from report_delivery.recovery import recovery_rows
    rows.extend(recovery_rows(actor.user, 'complaint_cases', group=group))
    payload = page_payload(rows, page)
    from complaint_publications.services import SHEET_OPERATION, is_it
    if is_it(actor):
        from core.models import IntegrationOperation
        from sheet_publications.health import summary
        payload['sheets'] = summary(IntegrationOperation.objects.filter(
            operation_type=SHEET_OPERATION, metadata__group_id=group.group_id))
    return payload
