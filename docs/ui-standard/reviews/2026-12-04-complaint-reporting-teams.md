# Complaint reporting teams and HB intake — 04/12/2026

HB intake retains the current form controls and paired County/Constituency row.
The Branch selector is hidden; an existing Master Data branch can still be
retained. Constituency and Village/Nearest Landmark are labelled optional and
are optional in both client and server validation. County, customer identity,
phone, complaint type and description remain required. Entered locations still
use the active catalogue and existing authorization checks. JBL intake retains
its location requirements.

Reports reuse selected buttons for **JBL complaints** and **HB complaints**.
JBL is the default. The server accepts exactly one reporting team, including
charts, timing, comparisons, table drills, Excel and emailed reports. The team
survives report navigation; chart presentation and personal columns remain
independent. Existing historical-data controls remain. JBL reports use cases
addressed to HomeBiogas; HB reports use cases addressed to JBL. Recipient is
immutable and is not inferred from later comment authors.

The queue exposes **Export HB complaints** to existing Complaint export roles.
The browser exposes the same action in Workspace tools. The existing register
workbook supplies columns, safe text cells, date formats, status colours,
filters and the frozen header. This export always selects HB-to-JBL records
within the current group and actor's authorized scope. Signed Telegram downloads
recheck current access and cannot change their signed export scope.

No new CSS, candidate tokens, approved screenshot baselines, browser activation
flags, role grants or Phase 6 adoption are introduced. Shared browser transport
test assets accept the same two hash-checked table-layout files already
allowlisted by the production build verifier.

## Evidence and boundaries

- The actual Django/Telegram shell, PostgreSQL and signed synthetic HB identity
  save a complaint with Branch, Constituency and Landmark blank, then exercise
  JBL resolution and HB reopening. Provider IO is blocked. Screenshots
  `test-results/complaint-routing-native/08-hb-optional-locations-mobile.png`
  and `09-hb-optional-locations-desktop-dark.png` were inspected.
- Thirty Playwright checks cover the template, styles and scripts, including
  source switching, selected-team requests, a separate queue export, mobile
  layouts, copied-data clearing and retained report controls. API fixtures
  demonstrate UI behavior; Django tests establish actual data scope.
- Register/service tests exercise source isolation, omitted/invalid HB fields,
  unchanged JBL requirements, idempotency, no Sheet calls through HB creation,
  resolution or old queued jobs, workbook contents and download revocation.
- Native browser and unchanged-commit regression checks are recorded separately
  in `test-results/complaint-teams-browser-native.log` and
  `test-results/complaint-browser-baseline.log`. All five broader browser
  queue/recovery failures also reproduce at unchanged commit 2091bce3.
- The focused Django suite passed 155 tests with one PostgreSQL-only check
  skipped on SQLite. The native React/company-auth HB form also passed against
  PostgreSQL; its four light/dark desktop/mobile screenshots are in
  `test-results/complaints-browser-operations/dist-complaints-operations/`.
  County/Constituency alignment and optional markers were inspected. The Node 22
  browser build, TypeScript, lint and UI source ratchet passed.
- An additional PostgreSQL routing run passed 18 checks. Its older migration
  contract check failed because the reused local test database lacks migration
  0216's database default; this cached schema is not fresh-database acceptance.
  The new HB publication/no-op and cohort checks passed on PostgreSQL.

No production customer record, Sheet, Drive file or Telegram delivery was
changed. Deployment and physical-device acceptance are separate.
