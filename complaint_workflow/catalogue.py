MODEL_METADATA = {
    f'complaint_workflow.{name}': {
        'domain': 'complaints', 'purpose': purpose,
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': retention,
    }
    for name, purpose, retention in (
        ('CaseWorkflow', 'Native verification policy, fix time and explicit repeat relationship.', 'Retain with owning case and audit history.'),
        ('BranchTeam', 'Escalation roster independent of grants.', 'Retain until owning group deletion.'),
        ('Reminder', 'Daily Telegram reminder reservations and receipts.', 'Retain with owning case. No automatic purge.'),
    )
}
