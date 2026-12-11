# Invoice warnings and Farmers dates - 11/12/2026

## Problem and resulting behavior

Matched invoice cards used an order-wide payment blocker count. One blocked
customer therefore flagged ready siblings with the generic Payment details
need review message. The API now selects the matched case's own readiness facts
for the card, detail and payment-ready/blocked filters. A healthy matched card
has no alert; a blocked one names its missing fields, for example Payment needs:
Repayment Dates. Readiness errors remain explicit and cannot mark a case ready.
Identity, duplicate, order-reference and balance warnings retain their controls.
Historical automatic-match notes remain retained without becoming warning text.

The existing Invoice card alert and matched-state styling are reused; there is
no new component. Payment readiness and financial/workflow authorization are
not changed by this read projection.

Spreadsheet dates can arrive as text such as `2026-01-11T00:00:00`. The shared
Portal date parser now recognizes a complete ISO calendar date followed by
midnight (also space-separated or zero fractional seconds). It validates the
calendar date and does not truncate nonmidnight or malformed text. Farmers
review responses display the date as `11/01/2026` with no time. New and older
staged worklists both benefit when opened/validated. The display uses copies of
the rows; retained source bytes, stored review rows and revision tokens are
not rewritten by a read. Invalid dates retain their review blocker.

## Evidence

Date tests failed before the fix on the reported timestamp, old-list review and
display format. The focused date/readiness regressions now pass. They cover two
customers in one order with different readiness, case-specific filtering,
unavailable/incomplete readiness, old and new staged dates, invalid dates,
unchanged stored data, 23/11/2026 and the month boundary 01/12/2026.

`core.tests_invoice_payment_readiness.InvoiceFarmupBrowserTests` uses the actual
authenticated Portal shell and APIs on loopback port 8002. Synthetic ready and
blocked facts substitute only the payment readiness calculation. Authorization,
invoice serialization, FarmUp source validation and UI rendering execute
natively; Google/Telegram browser requests are blocked. The native run passes
both the isolated card checks and the integrated journey: the ready card has
no warning, the blocked sibling has its own missing-field warning, and the
retained older Farmers row displays 11/01/2026 without a calendar-date blocker.

Inspected screenshots, ignored and reproducible:

- `test-results/invoice-farmup-native/matched-390.png`
- `test-results/invoice-farmup-native/farmup-date-390.png`

The standalone card and 320px FarmUp upload browser checks also pass. JavaScript
syntax, focused Python lint, architecture and write-route inventory checks pass.
The broader isolated backend run has 45 passes and four failures: older mapping,
archive, repair and SysUp endpoint fixtures omit signed Telegram identity and
receive 403. That suite is not certified as fully passing; access checks are
not weakened to accommodate those fixtures. The new signed native journey passes.
This evidence establishes the requested behavior, not separate human design
acceptance. Approved baselines and the Phase 6 hold remain unchanged.

## Shared-code handoff and limits

Shared changes are the Portal invoice serializer/read filters, common Portal
business-date parser, Farmers review projection, invoice-card renderer, asset
version and UI source registry. No schema, dependency or financial/workflow
write is introduced. Reverting code/static assets needs no data rollback.

Local checks use isolated SQLite. PostgreSQL, physical Telegram and the user's
actual production worklist are not certified. No production/provider or deploy
command is included. The deferred credit-email research note remains local.
