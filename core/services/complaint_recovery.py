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
        action = request_action('Retry Sheet Sync', f'/api/complaints/cases/{case.message_id}/sync-retry/', {},
                                'Retry Sheet sync for the saved changes?') if sheet['can_retry'] else None
        rows.append(issue(control.pk, f'{control.reference_number} · Sheet update',
            detail=recovery_detail(state),
            reference=sheet['key'] or control.pk,
            status='Configuration required' if not enabled else 'Needs review' if state['needs_attention'] else 'Waiting',
            action=action, steps=['Ask IT to check the Sheet connection, required columns and Google access.',
                'Fix the connection, then retry Sheet sync.',
                'Changes are saved. Retry Sheet sync only.']))
    from report_delivery.recovery import recovery_rows
    rows.extend(recovery_rows(actor.user, 'complaint_cases', group=group))
    return page_payload(rows, page)
