# Portal daily FCA plans and reports - 07/12/2026

The FCA workspace prepares daily plans and after-visit reports using eligible
Portal cases and optional FCA-only collection customers. Generation never logs
a visit, approves a case or interprets comments as decisions.

## Supplied form and short references

On 08-Dec-2026 the user supplied `JBL_FCA_Form_Redesigned.xlsx` as the expected
Excel/PDF output, specified selected officers for To be visited by, County for
Hub, short FCA numbers, meaningful filenames, officer/Hub-led cards and the
`25-May-2026` date convention. These directions supersede earlier FCA document
layout and date examples below; other Mini Apps retain their existing dates.

The [sanitized blank asset](../../../portal_fca/assets/README.md) retains the
logo, two sheets, grouped headings, borders, formulas and approval fields.
Generation fills the preparing actor and selected officers, derives Hub from
captured counties, pads five blank entry slots and expands larger selections
without losing footer merges. PDF and preview share source-bound paper CSS;
PDF page settings stay server-owned so other Portal print surfaces are unaffected.
Paper tables disable shared sticky headers/columns so grouped headings stay above
their rows in both themes; the browser journey checks their actual bounds.
Collected remains visible but blank in plans and is populated after visits.
Collection comments are retained as internal FCA notes, not invented form columns.

Cards lead with FCA - selected officers - Hub, followed by short reference/date,
section counts and generation time. A dedicated native database number claim
keeps references stable through retries/regeneration while UUID authorization
and links remain canonical. API and Telegram SDK share the same server-provided
JBL_FCA_Form number/date/copy filename for both formats. ISO dates remain internal.

Two native Playwright journeys pass on loopback 8002 with synthetic signed
identities and native APIs: selected-officer/County headers, card hierarchy,
short numbers, exact filename handoff, explicit 25-May-2026/01-Jun-2026 and
23-Nov-2026/04-Dec-2026 round trips, Nairobi today under en-US locale, conditional
results, both downloads, regeneration/stale links and scoped read-only Operations.
Screenshots at 320px, 390px and 1280px were visually inspected in both themes:

- [Officer/Hub-led cards](../../../test-results/fca-template/after-list-320.png).
- [Preparation and month-name date](../../../test-results/fca-template/after-editor-390.png).
- [Mobile form preview](../../../test-results/fca-browser/mobile-preview.png).
- [Desktop outcome columns](../../../test-results/fca-browser/desktop-outcomes.png).
- [Dark paper preview](../../../test-results/fca-browser/mobile-dark-320.png).
- [Synthetic Excel print](../../../test-results/fca-template/excel-rendered-1.png).
- [Synthetic PDF appraisal](../../../test-results/fca-template/synthetic-after-1.png).
- [Synthetic PDF collections](../../../test-results/fca-template/synthetic-after-2.png).

Local Excel opened the supplied source read-only for comparison and rendered the
synthetic generated workbook; the source/sample customer content stays ignored.
WeasyPrint output was checked separately. The 93-test backend/regression run
has 90 passes, two PostgreSQL worker skips and the existing unrelated policy
failure documented in KNOWN_GAPS. Tests cover blank-template privacy, canonical
preparer/County mapping, both filename paths, migration backfill, stable numbers,
planned leakage prevention, money/formula safety, 100-row PDF/Excel expansion
and complete long-note continuation without repeated amounts.
The artifact-classification tests also validate the new owned-path boundary.

Actor retry locking uses the PostgreSQL no-key form so participant foreign keys
remain possible while retries serialize; see the
[Django locking reference](https://docs.djangoproject.com/en/5.2/ref/models/querysets/#select-for-update).
Independent-worker proof still requires the dedicated local PostgreSQL database.
The release must coordinate migration 0004 and worker cutover with FCA writes
paused; mixed-version rolling writes are outside this bounded implementation.
Older cards can show currently authorized counties, but saved reports never
backfill header facts from live data. Regenerate older copies to capture the new
County/preparer fields. No provider writes or production deployment occurred.

Shared changes are the FCA transport, Portal shell asset references, database
catalogue, artifact classification/allowlist, UI inventory and FCA date exception
in AGENTS.md. Source hashes are appended without changing legacy baselines or
Phase 6 authorization. New number metadata and reversal are in ADR 0085/runbook.

## User-provided compact layout

On 08/12/2026 the user supplied a complete Prepare FCA HTML/CSS guide and
explicitly requested right-aligned New FCA and no initial list-date selection.
This direction supersedes the layout and today-filter default recorded below.

The native editor now has three compact cards: Visit setup combines the date
with a segmented Planned/After-visit choice; Visiting officers combines selected
chips and search in one wrapping control; Cases contains tabs, contextual search,
added counts and compact selected rows. The calendar button remains functional.
Existing IDs, native radio keyboard behaviour, tab semantics, search clearing,
collection pencil/save/cancel, scope validation and document actions remain.
There are no added Tailwind/font/icon downloads or fixed sample identities.
The supplied shapes, spacing, type sizes and primary action colours are scoped
to this dialog, including narrow overrides of enforced shared shapes; surrounding
surfaces still follow Telegram themes. No global component stylesheet changes.

The list initially requests all authorized dates without a date parameter,
count badge or filter chip. Explicit Apply/Clear and removable chips still work.
The new plan independently defaults to Nairobi today. New FCA aligns to the
header's right content edge at 320px, 390px and 1280px.

Both native journeys in `core/tests_browser/portal_fca_live.spec.js` pass against
the synthetic loopback server on port 8002. They also verify the first selected
row fits the initial mobile editor, native copy-switch arrow keys, tab keyboard
navigation, search/clear, 120-officer lookup, retained collections, preview,
generation/downloads, read-only Operations, invalid-date recovery and Retry.
The Nairobi day-boundary test displays 08/12/2026; fixed visible dates also
round-trip 23/11/2026 and 04/12/2026 under en-US locale.

Inspected current screenshots (ignored local evidence):

- [Compact preparation, 390px](../../../test-results/fca-compact/after-editor-390.png).
- [Desktop preparation](../../../test-results/fca-compact/after-editor-1280.png).
- [Inline officer search](../../../test-results/fca-compact/officer-search-390.png).
- [Collection rows](../../../test-results/fca-compact/collection-compact-390.png).
- [Dark collections, 320px](../../../test-results/fca-compact/collections-dark-320.png).
- [Unfiltered history and right-aligned action](../../../test-results/fca-compact/after-list-320.png).

Shared edits are the Portal FCA page, FCA asset versions and the source-review
registry. The native backend/export journeys exercise unchanged server code;
the backend regression suite was not rerun for this presentation-only correction.
Excel restyling is awaiting the user's workbook template. Production and provider
services remain unchanged. Physical Telegram and PostgreSQL concurrency evidence
remain outside these local browser checks; no Phase 6 adoption is implied.

The following sections retain the 07/12/2026 iteration's source/evidence history.

## User-requested organisation correction

The earlier iteration introduced typed case search, separate Appraisal and
Collections tabs, Nairobi today defaults, date/team history and separate
preparation/preview steps. The user's subsequent correction supersedes its
mobile fact cards, inline collection fields, full officer roster and date toolbar.

## Filter and collection correction

The current implementation follows the user's explicit direction and the
[primary-source research](2026-12-07-portal-fca-ux-research.md). Existing source
patterns inspected and reused:

- Portal queue/invoice filter sheets and Document History: one Filters trigger,
  removable applied date chip, date/calendar inside the sheet, Apply and Clear.
  A cancelled draft filter never changes the list; invalid dates keep it open.
- Portal form sections: distinct Visit details, Visiting officers and FCA copy
  groups. The two case tabs retain their own entries, searches and counts.
- Portal search and clear-button binding: case and officer queries start empty,
  need two characters and have an X that clears only the query. Results have a
  Search results heading; persistent selections have Added cases/customers.
- Existing selected chips: only the selected officers are initially loaded.
  Officer searches return at most 20 authorized matches with a narrowing hint;
  up to ten selected officers wrap within the section instead of filling a roster.
- Existing pencil actions: one collection add/edit form, followed by a compact
  saved summary with pencil and X. Save validates on the server; Cancel retains
  the previous row and focus returns to its pencil. Open drafts block preview.
- Orders `requisition-print-preview` and `requisition-print-scroll`: the same
  spreadsheet table on mobile and desktop, with accessible horizontal scrolling.
  Fixed paper colours remain readable in Telegram light and dark themes.

Planned visits hides collection results/comments in both entry and generated
HTML/Excel/PDF. After-visit report reveals them; switching modes retains editable
values. Logged appraisal results still come only from dated native visit events.

Manual collection entry asks no branch/group question. The server captures one
scope from authorized plan/case context or one complete scope shared by the actor
and team. Ambiguity asks for an existing case as context; no first-option guess.
Validated row data returns to the client so later edits retain captured scope.
Old explicit-scope callers retain complete grant validation. No participant
membership or hidden field supplies case authority.

## Native browser and backend evidence

`core/tests_browser/portal_fca_live.spec.js` runs two opt-in Chromium journeys
against the actual Django Portal shell and APIs on loopback port 8002. Identities,
grants, twelve cases and 120 additional officers are synthetic. The Telegram SDK
is simulated, including stable viewport events during resizing. Native local
Excel/PDF bytes are generated and downloaded; screenshots and bytes stay ignored.

Both journeys pass: queue selection across pages/deposit lock; 120-officer
bounded search/narrow/add/clear; separate case results and selections; clear X;
collection add, conditional results, save, pencil, cancel and retained values;
planned export suppression; tab keyboard navigation; preview/back/generate;
regeneration and stale-link rejection; scoped read-only Operations; filter
Apply/Clear/chip removal/cancel/invalid date; list Retry; and no JavaScript errors.
Visible dates retain 23/11/2026 and 04/12/2026 under en-US locale, with Nairobi
today verified across a UTC day boundary.

Screenshots inspected at 320px, 390px and 1280px:

- [Preparation, mobile](../../../test-results/fca-refined/after-editor-390.png).
- [Preparation, desktop](../../../test-results/fca-refined/after-editor-1280.png).
- [Filter sheet](../../../test-results/fca-refined/filter-card-390.png).
- [Officer search](../../../test-results/fca-refined/officer-search-390.png).
- [Search results and added cases](../../../test-results/fca-refined/results-and-added-390.png).
- [Collection add form](../../../test-results/fca-refined/collection-add-390.png).
- [Collapsed collection rows](../../../test-results/fca-refined/collection-compact-390.png).
- [Dark collections](../../../test-results/fca-refined/collections-dark-320.png).
- [Mobile table preview](../../../test-results/fca-browser/mobile-preview.png).
- [Desktop outcome columns](../../../test-results/fca-browser/desktop-outcomes.png).
- [Dark table preview](../../../test-results/fca-browser/mobile-dark-320.png).

Visual review caught and corrected inherited search positioning and clipped
selected chips. Keyboard verification caught an early loading-state race; the
editor now remains disabled until its selected team finishes loading.
The scoped backend/regression run selects 84 tests: 82 pass, one unchanged shared
legacy-policy failure remains and one PostgreSQL-only concurrency test is skipped.
Tests cover missing/forged/ambiguous/revoked scope, manual context retention,
large officer lookup and planned/after-visit HTML/Excel/PDF projection separately.

## Shared changes and verification limits

Shared edits are limited to the Portal FCA page, shell asset versions, FCA API
transport, generated database usage references and UI documentation/source ratchet. Existing shared search/filter
helpers, permission services, visit/order behaviour, deployment configuration and
schema are unchanged. No legacy source baseline, candidate token or Phase 6 gate
is updated; the registry appends the current reviewed source hashes only.

Real Telegram Android/iOS download/keyboard behaviour, external staff sharing and
PostgreSQL independent-worker locking remain unverified. The area-specific local
PostgreSQL credential is unavailable. Local SQLite uses the existing
`--noreload --nothreading` workaround for diagnostic write contention, which is
not concurrency proof. No provider writes, production migration or deployment.
Automated evidence does not supply human design approval. Release/rollback and
known repository-wide check failures remain in the FCA runbook and KNOWN_GAPS.
