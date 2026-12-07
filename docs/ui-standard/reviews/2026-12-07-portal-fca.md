# Portal daily FCA plans and reports - 07/12/2026

The user approved selecting eligible JBL queue cases across pages, preparing a
daily FCA for one or several officers, and tracking its latest Excel/PDF copy.
Collection rows may use existing scoped cases or an FCA-only manual entry.
Recorded visit status and comments are reporting facts, never workflow decisions.

## User-requested organisation correction

The initial FCA editor listed available cases before a search, mixed editing and
preview actions, and gave full UUIDs priority over dates in history. The user
rejected that arrangement. The corrected editor groups date/team, selected
appraisal visits and collection entries. At the user's explicit follow-up
request, Appraisal and Collections now have separate tab panels with their own
search and rows. This reuses the existing Portal segmented-tab styling. Counts,
searches and entered collection facts survive switching; arrow keys and Home/End
move focus between tabs using tab/tabpanel roles and roving tabindex.

The unclear outcome checkbox is replaced by an FCA copy choice: Planned visits
or After-visit report, with explanatory text above the tabs. It maps to the same
captured include_outcomes boolean and does not change backend logic, visits,
authority, or collection accounting. Planned visits remains the default for new
FCAs; saved copies retain their captured choice. The native journey verifies
both request values, both saved sections and the after-visit missing-visit label.
The synthetic Telegram bridge emits stable viewport events during responsive
checks so the existing sheet-height contract is exercised; physical handset
expansion/keyboard behaviour remains outside this evidence.

Each tab has its own typed search. Blank searches return no cases; a single character
prompts for a second, and clearing hides matches. Delayed responses cannot
replace newer search results. The backend enforces the same minimum query.

Both the list filter and new-plan date start on Nairobi today. History keeps
Today/All dates controls and date/team/count-led cards. Saved copies open to the
preview/download view, with explicit Edit plan. Preparation has one Preview FCA
action; review has Edit plan/Generate; generated copies have Edit plan/Excel/PDF.
Compact mobile report facts are built from the authorised table's rendered
cells; desktop keeps the table. No document payload or export format changes.

The existing Portal compact form, search, selected-row, calendar and sheet
patterns are retained. The leading search icon has a narrow padding override
to prevent the shared field styling from placing text beneath it. Duplicate
warnings are one concise message rather than repeated UUID paragraphs.

Two native Playwright journeys cover typed/cleared/unmatched searches, selected
case addition/removal, existing and manual collections, dates across a month
boundary, a Nairobi day boundary under en-US locale, preview/back, regeneration,
old-link rejection, read-only Operations UI, dark theme and list-error Retry.
The backend run selected 80 tests: 78 passed, the existing shared legacy-policy
failure remains, and the PostgreSQL-only concurrency test was skipped.

Local screenshot evidence, inspected at 320px, 390px and 1280px:

- [Preparation, mobile](../../../test-results/fca-ux/after-editor-390.png).
- [Preparation, desktop](../../../test-results/fca-ux/after-editor-1280.png).
- [Collections tab, mobile](../../../test-results/fca-ux/collections-390.png).
- [Collections tab, dark](../../../test-results/fca-ux/collections-dark-320.png).
- [Today, narrow mobile](../../../test-results/fca-ux/after-list-320.png).
- [Date/team history cards](../../../test-results/fca-ux/after-list-history-390.png).
- [Mobile case-fact preview](../../../test-results/fca-browser/mobile-preview.png).
- [Dark preview](../../../test-results/fca-browser/mobile-dark-320.png).

The shared changes in this correction are limited to the Portal page, shell
asset versions and UI source registry. The FCA transport adds safe team/count
projections and requires a typed case query. Roles, stored reports, schema,
other workflow UIs and deployment configuration are unchanged.

The following describes the original implementation. Its mobile table layout
is superseded by the correction above; the core workflow checks still apply.

## Source and existing patterns

The Portal queue retains its native farmer-card renderer and deposit lock.
`portal_fca.js` adds checkboxes with a selected count and clear action, without
opening the visit sheet. The FCA destination uses the existing Portal navigation
and batch-card list. Its editor reuses `sheet-overlay`, the shared Portal dialog
focus/keyboard handling, existing form controls, and the requisition paper
preview with horizontal table scrolling. Both date controls display dd/mm/yyyy
and use hidden native calendar inputs. Calendar icons use the existing Lucide
asset. Fixed document colours intentionally keep the paper preview readable in
both Telegram themes; the surrounding editor follows Telegram colours.

The source ratchet records `portal.js`, `portal_fca.js`, `portal_fca.css`,
`base_shell.html`, the Portal page and farmer-card fragment, and both FCA
templates. The FCA template folder is also included in its source inventory.
No legacy source baseline, candidate tokens, Phase 6 gate or other workflow's UI
is changed. FCA permissions and migrations are a separate approved part of
ADR 0085, not authority supplied by this design record.

## Native browser evidence

`core/tests_browser/portal_fca_live.spec.js` runs Chromium against the actual
Django Portal shell on loopback port 8002, with synthetic signed Telegram
identities, cases and grants. It uses native FCA APIs and local document exports.
The Telegram SDK is simulated. Screenshots and exported bytes remain ignored
local evidence in `test-results/fca-browser/`; rerun the test to regenerate them.

The journey verifies selection across queue pages, a disabled deposit-held
checkbox, a manual collection customer, ID Number, optional monetary values,
preview before generation, hidden downloads before generation, Excel/PDF
downloads, explicit outcome regeneration, stale-link rejection, opening a saved
FCA from its menu, and scoped read-only Operations access. It also checks shared
dialog accessibility state and absence of JavaScript page errors.

An en-US browser locale retains both 23/11/2026 and 04/12/2026. The list calendar
round-trips those ISO dates to the same fixed visible values. The mobile preview
is captured at 390px and the outcome columns at 1280px; a second 320px capture
uses simulated Telegram dark-theme variables and verifies document contrast and
no document-wide horizontal overflow. The report itself intentionally scrolls
horizontally to retain readable column widths.

- [Mobile planned preview](../../../test-results/fca-browser/mobile-preview.png).
- [Desktop outcome columns](../../../test-results/fca-browser/desktop-outcomes.png).
- [Mobile dark theme](../../../test-results/fca-browser/mobile-dark-320.png).

The first resumed browser run encountered a SQLite write collision with
diagnostic requests. The successful verification uses the existing local
`runserver --noreload --nothreading` option. It supplies interaction evidence,
not PostgreSQL concurrency proof. Automated screenshots do not grant human
design approval.

## Remaining checks

Real Telegram Android/iOS downloads, phone keyboard behaviour, external staff
sharing and PostgreSQL independent-worker locking remain unverified. The local
PostgreSQL test credential is unavailable. No provider writes or production
deployment were performed. See `docs/runbooks/portal-fca.md` and `KNOWN_GAPS.md`
for release and rollback requirements.
