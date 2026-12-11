# Invoice order references and Payment Batch cleanup - 11/12/2026

## User direction and change

The printed invoice reference `229` incorrectly warned against canonical order
`HB-229`. The existing comparison normalized numeric leading zeroes but treated
the official prefix as part of a different literal number. The invoice warning
now accepts an omitted HB/ECO prefix and numeric leading zeroes. Different
numbers, explicitly different partner prefixes and exceptional references retain
their warning. The original printed/expected values remain in the response.

Payment Batch no longer renders the **Invoice delivery / Not included in
payment** section. Remove its template node, renderer, dedicated add handler and
unused CSS. Existing case search/detail, receipt inbox/dialog, payment modes,
preview and signed-copy workflows retain their controls. The payment-script
cache key changes so existing clients receive the cleanup.

This reuses the current payment detail pattern by removing a section. There
are no new controls, spacing/type tokens, candidate tokens or baseline changes;
Phase 6 remains on hold. The stylesheet deletion and script cache key are
intentional nonvisual changes. Legacy source hashes remain untouched; the
reviewed overrides bind only these authorized edits.

## Evidence

- The new comparison test failed for `229` versus `HB-229` before the fix.
  Four focused test methods cover numeric/prefixed aliases, zeroes, real
  number/partner mismatches, exceptional literals and missing references.
- Twelve backend checks pass, including the existing invoice-file policy and
  invoice identity/order-extraction regression.
- Native Playwright on `127.0.0.1:8002` uses the actual Django Portal page and
  signed synthetic Telegram identity. Batch API responses contain a synthetic
  case and an unmatched held invoice. The removed section is absent despite
  the held payload. Normal case disclosure, case-history navigation target and
  case search remain visible; there is no horizontal overflow or page exception.
  The batch JSON is substituted, so this is UI evidence, not a payment-write test.
- Real-shell screenshots at 390px and 320px are inspected under ignored
  `test-results/payment-detail-cleanup-native/payment-detail-*.png`.
- Seventeen existing browser checks pass for payment preview identity, mobile/
  desktop layouts and signed-copy upload/attestation/retry behavior.

## Scope and limits

Shared-code changes are the invoice review comparison and Portal base-shell
payment asset version. There are no model, migration, permission, money,
matching-authority, receipt API or payment-state changes. The backend still
retains receipt membership and held-row facts; this removes their batch-detail
presentation. Corrected cases remain available through normal case selection.

Tests use local synthetic data, an area-local SQLite database and blocked
non-loopback browser traffic. PostgreSQL race tests are unnecessary for this
read-only comparison/UI change and were not run. Live Telegram, real provider
delivery and production deployment remain unverified; no deployment is included.
