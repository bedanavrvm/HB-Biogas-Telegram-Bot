MODEL_METADATA = {
    f'complaint_workflow.{name}': {
        'domain': 'complaints', 'purpose': purpose,
        'classification': 'authoritative_record', 'source_of_truth': True, 'lifecycle': 'active',
        'retention': retention,
    }
    for name, purpose, retention in (
        ('CaseWorkflow', 'Native verification policy, fix time and explicit repeat relationship.', 'Retain with owning case and audit history.'),
        ('BranchTeam', 'Escalation roster independent of grants.', 'Retain until owning group deletion.'),
        ('ReminderPolicy', 'IT-selected escalation channels.', 'Retain until group deletion.'),
        ('WhatsAppConsent', 'Staff WhatsApp reminder opt-in.', 'Remove on withdrawal, account or group deletion.'),
        ('HBDigest', 'Group-wide private HB reminder receipts.', 'Retain until group or recipient deletion.'),
        ('Reminder', 'Daily channel and recipient reminder reservations and receipts.', 'Retain with owning case. No automatic purge.'),
    )
}
