# Complaints reliability repair - 11/12/2026

## Scope and reused controls

The user requested repairs for all eight production-readiness audit findings.
The existing create form, evidence picker, detail card, muted attachment status,
recovery action and shared feedback remain in place. There is no new component,
CSS/token change, browser activation or Phase 6 migration.

Selected originals now travel with the first native create request. The server
retains bytes, canonical writes and publication jobs transactionally through
the existing publication boundary. The obsolete client follow-up is removed;
it previously reset a verification comment typed while publication finished.
An attachment displays Saved; upload pending until confirmed by Drive. A failed
legacy upload names the need for Complaints IT review without asserting that
unretained historical bytes exist. Success feedback no longer claims an upload
completed just because a complaint was saved.

The detail's existing retry button now reads Retry publication and requests
only the applicable work. Drive recovery remains usable with Sheet projection
disabled. Recovery entries use that same label and retain existing confirmation
and feedback controls. No download, financial record or workflow stage is
inferred from a comment or file.

## Behavior and evidence

`core.tests_complaint_reliability` covers rejected upload authority before state
changes, retained originals/jobs, changed-payload and exact retries, cached
creation follow-ups, provider failure followed by successful publication,
Drive-only recovery, shared-group comments and cross-group denial, complete
cursor traversal with null/tied dates, and bounded queue queries.

The real signed Telegram shell runs through
`core.tests_browser.complaint_routing.ComplaintRoutingBrowser` on port 8002.
Its synthetic PostgreSQL journey restores/clears a draft, creates an HB case
with a file, retains subsequently typed verification findings, resolves as JBL
and reopens as HB. Outbound sockets are denied. Original bytes and a committed
receipt are asserted in Django. The creation status and retained draft are
visible in `test-results/complaint-routing-native/03-hb-reported-mobile.png`;
desktop/light/dark and final reopened states use the adjacent screenshots.
These artifacts are ignored synthetic evidence, not production/customer data.

The standalone mobile creation regression proves one save carries the original
file and leaves the next comment intact. Existing comments, clearing,
correction and report layout checks retain the current patterns at 320–1280px.
Dates remain dd/mm/yyyy with Nairobi timestamps. The asset URL change is a
nonvisual cache refresh. The source registry records these changes rather than
altering approved baselines. Screenshots and tests establish the repaired
behavior; they do not imply separate human design acceptance.

## Backend and shared-code handoff

Queue facets aggregate in SQL, imported attribution loads in the page query,
and existing references avoid repeated row locks. Missing-reference allocation
still locks and rechecks its row. Cursor ordering includes deterministic UUID
ties and creation-date fallbacks. Recovery counts clear unrelated row ordering
before aggregation. Fixtures use the governed access setup and assert the
current capitalization, page size, pending publication and register contract.

Shared files are the existing core Complaints adapters/services/tests, the
Complaints section of report-delivery tests, the native template asset version,
and UI review records. No shared model, migration, dependency, production
configuration, external file or unrelated Portal workflow changes.

The canonical publication runbook retains the independent publisher requirement
and rollback instructions. Live Google delivery, actual production scheduling,
backups and physical Telegram devices remain separate acceptance work.

## Final verification

- PostgreSQL: 257 tests, 256 passed and one optional actual-import/browser-build
  acceptance skipped. This includes comment/resolution races, independent import
  publishers and workers, all ten new reliability regressions, and the signed
  native journey on port 8002. The disposable loopback cluster uses this
  worktree's dedicated jbl_portal_test database; no operational database is used.
- Playwright: 32 passed, eight separate browser-build specimens skipped because
  that build/dependency workspace is absent locally. Native mobile create,
  retained comments, correction controls and reporting checks passed.
- Queue benchmark: five SQL queries for ten cards from 31 cases, versus 45 in
  the audit. Existing fixtures and exact SQL-budget assertions cover the gain.
- Focused Python lint, first-party JavaScript syntax (197 files), architecture,
  224-route write inventory, UI source ratchet and migration drift checks pass.
  No schema changes are detected. The original deferred credit-email research
  note is excluded from this change.

Render auto-deploy is enabled on the linked main branch. The repair commit and
merge message carry the documented [skip render] marker to preserve production;
no service setting, deploy, migration or publisher schedule is changed remotely.

The repository-wide artifact/privacy audit still reports 2,451 findings on both
this branch and unchanged main (6eb2ac05), with zero new findings and zero in the
changed files. These existing allowlist/controlled-artifact failures are not
silenced or repaired by this scoped change; full repository CI is not certified
as green. New screenshots remain ignored and no customer data is committed.
