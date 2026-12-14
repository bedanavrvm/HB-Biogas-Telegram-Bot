# Portal officer review access - 14/12/2026

User-approved officer credit ownership and payment reviews reuse the current
Portal shell, segmented tabs, queue tools and payment review cards. No font,
colour system, candidate tokens or Phase 6 migration is introduced.

Credit adds My cases / All authorised cases above the existing search. The
selection persists with the queue state and is applied to JSON and fragment
requests. Ownership is not duplicated as a filter chip or counted as a filter
sheet selection. Existing name, date and money formats remain in use.

Payment review uses the current comment, Approve and Return controls. Comments
use reviewer-neutral wording. Officers receive no generation, preview, signed
copy or download controls through their review-only access. Head of Rural's
generation control remains after all current case reviews are approved.

## Behavior and visual evidence

`core/tests_browser/portal_officer_reviews_native.cjs` runs inside the signed
Django/PostgreSQL shell on loopback port 8002. It checks officer defaults,
branch coverage, hidden payment cases/totals, officer approval and independent
Head of Rural approval/generation availability. External requests are blocked;
the test never generates or publishes a workbook.

Native screenshots in `test-results/officer-native/` cover credit at 320, 390
and 768 px, the officer's expanded review and Head of Rural's generation state.
Visual inspection caught and corrected a duplicate `undefined: all` filter
chip; the regression now asserts its absence and the unused filter badge is
hidden. The screenshots retain the shared Portal typography and card controls.
Initial dark launches cover the credit ownership and expanded payment review
with the same authenticated shell. Live theme switching remains a separate
known limitation, recorded in `KNOWN_GAPS.md`.

Backend evidence is in `core/tests_portal_officer_reviews.py` and
`core/tests_invoice_balance_projection.py`: scoped permissions, migration
idempotency/denials, reviewer attribution, generation denial, mixed-scope
responses and audited balance reconciliation. Existing review, document,
dashboard and concurrency tests remain part of the acceptance run.

Shared changes: Portal API/permission helpers and role catalogue; permission
and reviewer metadata migrations; payment serialization and queue access;
invoice parsing/correction and payment readiness; Portal shell, filters and
queue controls; UI source registry. No other Mini App's grants are changed.
See [the operational runbook](../../runbooks/portal-officer-reviews.md) for the
workflow, migration behavior and the reported invoice's live-verification limitation.

## Release verification

All 205 tests in the resumed PostgreSQL acceptance command pass, covering officer access and revocation,
permission migration replay/denials, invoice identity and balance projection,
payment documents and batch concurrency, approval controls, role separation,
dashboard and performance regressions. The native journey uses port 8002 and
`jbl_portal_test` on the isolated loopback PostgreSQL cluster. Logs:
`test-results/officer-resume-acceptance-final.log`.

Payment preparation, signed-copy upload, preview identity and finance actions
have 28 passing browser checks. Eight older compact-finance checks fail on both
this branch and unchanged main; the old markup/picker expectations are recorded
with baseline artifacts in `KNOWN_GAPS.md`. The separate shared capability
suite also has the same 38 baseline fixture errors on unchanged main. These
runs do not establish repository-wide green CI.

Python lint, JavaScript syntax, architecture boundaries, the 225-route write
inventory, UI source ratchet, migration graph (328 migrations), database
governance and dry-run migration drift checks pass. Artifact/privacy scans find
the same 2,451 repository findings as unchanged main, zero new findings and zero
findings in the 32 staged files. No baseline or artifact allowlist was weakened.

Core migration 0218 and payments metadata migration 0009 are checked in for a
separately approved deployment. There are no new configuration variables,
dependencies or historical backfills. The application/static rollback and
retained permission-audit behavior are documented in the runbook. This release
uses `[skip render]` for commits and the merge to leave production unchanged.
