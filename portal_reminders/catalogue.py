MODEL_METADATA = {
    'portal_reminders.' + name: {
        'domain': 'portal', 'purpose': purpose, 'classification': 'authoritative_record',
        'source_of_truth': True, 'lifecycle': 'active', 'retention': retention,
    }
    for name, purpose, retention in (
        ('Preference', 'Personal Portal reminder channels and consent.', 'Delete with staff account.'),
        ('Delivery', 'Portal escalation reservations and provider receipts.', 'Retain for audit. No automatic purge.'),
    )
}
