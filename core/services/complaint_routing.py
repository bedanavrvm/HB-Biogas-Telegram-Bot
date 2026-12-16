"""Case-owned team routing, after the caller checks Complaint workflow access."""

TEAM_LABELS = {'HB': 'HomeBiogas', 'JBL': 'JBL'}
RECEIVER_ACTIONS = {'complaint.case.close', 'complaint.case.comment'}
REPORTER_ACTIONS = {'complaint.case.reopen', 'complaint.case.verification.comment'}


def creation_team(actor):
    return 'JBL' if actor.role == 'HB_STAFF' else 'HB'


def addressed_team(case):
    from core.models import ComplaintCaseControl
    try:
        return case.complaint_control.addressed_to
    except ComplaintCaseControl.DoesNotExist:
        return 'HB'


def permits(actor, capability, case, *, roles=None):
    if capability == 'complaint.case.verify':
        verified_roles = set(roles if roles is not None else actor.roles or (actor.role,))
        if addressed_team(case) == 'JBL':
            return 'HB_STAFF' in verified_roles
        return 'MANAGER' in verified_roles or (
            'OFFICER' in verified_roles and case.complaint_control.assigned_to_id == actor.user.pk)
    if capability == 'complaint.case.reopen' and case.source == 'complaint_mini_app':
        return False
    if capability not in RECEIVER_ACTIONS | REPORTER_ACTIONS:
        return True
    roles = set(roles if roles is not None else actor.roles or (actor.role,))
    if actor.user.is_superuser or 'IT' in roles:
        return True  # Existing technical override still requires its capability.
    team = addressed_team(case)
    if capability in REPORTER_ACTIONS:
        team = 'JBL' if team == 'HB' else 'HB'
    return bool(roles & ({'HB_STAFF'} if team == 'HB' else {'OFFICER', 'MANAGER'}))
