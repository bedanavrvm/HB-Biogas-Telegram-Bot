MODEL_METADATA = {
    'sheet_publications.PublicationState': {
        'domain': 'sheets', 'purpose': 'Coordinate Google Sheets capacity, recovery and reconciliation between processes.',
        'classification': 'derived_cache', 'source_of_truth': False, 'lifecycle': 'active',
        'retention': 'Rolling counters expire after 60 seconds. Replace runner and destination checkpoints in place.',
        'index_reasons': {},
    },
}
