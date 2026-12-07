# Portal daily FCA plans and reports - 07/12/2026

The FCA workspace prepares daily plans and after-visit reports using eligible
Portal cases and optional FCA-only collection customers. Generation never logs
a visit, approves a case or interprets comments as decisions.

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
