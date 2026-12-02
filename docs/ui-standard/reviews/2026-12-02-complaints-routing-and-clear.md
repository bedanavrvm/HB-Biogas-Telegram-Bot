# Complaints routing and customer clearing — 02/12/2026

The user approved clearing copied Master Data biodata with × and two-way
complaint handling. The destination is automatic, displayed as a small badge;
there is no recipient picker or additional workflow stage.

## Retained source patterns

`core/templates/complaint_cases/app.html` and
`core/static/miniapp/complaint_cases.js` retain the existing compact × next to
Customer name. It clears all copied identity/location fields, including manual
edits, and retains description, category, GPS and selected files. Local request
generations invalidate older customer and location responses. The server draft
allowlist retains a string marker so clearing is available after manual edits
and draft restoration. No source identity or permission is inferred from it.

Queue/detail destinations reuse `status-pill` and the existing status stack.
Creation places the same compact badge in its current heading. Receiving-team
actions come from the server; the current comment/resolve/reopen panels remain.
History, report columns and chart help use neutral resolution, verification and
first-response labels. Current category, SLA, table and historical-data controls
remain. No new CSS, candidate token, approved baseline or Phase 6 adoption.

## Browser evidence

`core/tests_browser/complaint_create_mobile.spec.js` renders the current Django
template, CSS and JS in Playwright. It reproduced the bug before correction:
the name remained Training Client after ×. It now covers copied fields, manual
edits, draft metadata/restoration, keyboard focus, stale location responses,
retained category/description/GPS/files, suggestion alignment and evidence
actions at 320/390/768px. `complaint_comments.spec.js` preserves comment drafts,
status, haptics and narrow-screen/dark-theme controls. Six scenarios passed.
These API-fixture tests do not prove Django authorization.

`core/tests_browser/complaint_routing.py` plus
`scripts/test_complaint_routing.cjs` use an actual Django live server,
PostgreSQL, real signed Telegram test identities, independent Complaint grants,
real customer lookup and creation/action APIs. The Telegram host MainButton is
stubbed; application callbacks, validation and HTTP writes are real. External
network connections are blocked and Sheet projection is disabled for the
synthetic group. This journey passed:

- HB selects Master Data, edits biodata, saves a draft, reloads/restores it,
  then clears identity/location fields while preserving the complaint.
- HB creates a complaint addressed to JBL and cannot resolve it.
- A Complaint Officer resolves it; HB then reopens it after verification.

Screenshots remain private/local in `test-results/complaint-routing-native/`:
01 selected mobile, 02 cleared mobile, 03 HB-reported mobile, 04 JBL-resolved
mobile, 05 desktop, 06 dark desktop and 07 HB-reopened mobile. The compact
destination/status stack, clear control and team-attributed history were
visually inspected. Unit/API tests separately cover both directions, denials,
replay, timing, Sheet upgrades and field/date projection. PostgreSQL concurrency
coverage checks comment-versus-resolution revision races.

No production migration/deploy, real staff admission, real Sheet/Drive write,
Telegram delivery or physical-device acceptance is claimed. Browser-channel
flags and the design-migration hold stay unchanged.


## Final checks

- Fresh PostgreSQL: 133 tests passed, including migration defaults/constraints,
  both routing directions, browser API authorization, replay across the schema
  change, retained layout identifiers, timing, Sheet headers and a revision race.
  Log: `test-results/complaint-pg-final.log`.
- SQLite: 128 tests completed successfully, with the PostgreSQL-only race
  skipped. This includes the generated catalogue/current metadata checks.
- Playwright: 30 distinct scenarios verified across create, comments and reports.
  The initial combined run passed 29; the historical timing fixture needed its
  new first-response fact, and its focused recheck passed. Logs:
  `test-results/complaint-playwright-final.log` and
  `test-results/complaint-report-recheck.log`. The report column check preserves
  the old response column ID and the chart now says First response time.
- Django system checks, migration drift check, UI source ratchet and diff check
  passed. Generated catalogue documentation was refreshed without live rows.
- A separate broad catalogue test still detects the existing explicit
  `RequisitionBatch.order_number` index duplication
  (`core_requis_order_n_097497_idx`). It also fails on unchanged commit a0009954;
  it is outside this Complaint change. Baseline log:
  `test-results/complaint-baseline-catalog.log`.
