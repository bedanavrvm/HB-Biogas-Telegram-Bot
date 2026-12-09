# FCA queue: supplied compact guide

The user's supplied HTML governs this scoped queue redesign. Reuse the actual
Portal shell, existing icons and theme variables; no Tailwind/font CDN or new
dependency. Preserve the no-default-date filter and right-aligned New FCA action.
The preparation, visit, completion, reporting and download flows remain intact.

## Layout and behavior

The heading stays visible while scrolling. All/Ongoing/Closed form a keyboard
navigable tablist; the existing date sheet opens from All dates. A selected date
uses the existing removable chip. The active tab has a visible inset background.
Cards group reference, dd-Mmm-yyyy visit date and lifecycle badge at the top;
the FCA - officers - Hub title wraps completely. Counts and Nairobi generated
time sit below a divider, with Open at the bottom right. Zero counts are muted.
The shell's real navigation/footer remain rather than adding a hardcoded bot bar.

All includes future Planned FCAs. Closed by date retains late updates until
explicit completion and uses a moon icon; a completed FCA has a check and the
existing Complete qualifier. No date-based status is presented as visit evidence.

The list API accepts allowlisted status values and filters the already authorized
set before pagination. The All count uses that authorized set after any date
filter, never raw database totals. Existing case/team/Operations checks remain.
Status/date changes reset pagination; old async replies cannot replace a newer
selection. Loading, empty, error/retry and date-clearing states remain functional.

## Evidence

All ten focused Playwright checks pass: seven queue checks use the real shell,
CSS, modules and synthetic API responses; three native port-8002 journeys use
signed synthetic identities and actual local authorization. Widths 320/390/1280
and both themes are checked. The tests cover card grouping, long team/Hub names,
creation alignment, opening the same FCA, keyboard tabs, pagination, empty/error
recovery, combined date/status filters and reversed async replies. Date checks
include 23-Nov-2026 and 25-May-2026 with unchanged ISO transport.

Native regressions cover queue selection/pagination, preparation, preview,
downloads, completion, Operations read-only access and native visit-footer scrolling.
An additional read-only native journey checks all three status tabs, retained
counts, sticky creation controls and light/dark viewport fit, with no browser
errors. No external production provider is called.

Ignored synthetic screenshots inspected:

- [Guide card layout at 390px](../../../test-results/fca-queue-verified/portal_fca_queue-FCA-queue-guide-390-light/fca-queue-390-light.png).
- [Small mobile dark layout](../../../test-results/fca-queue-verified/portal_fca_queue-FCA-queue-guide-320-dark/fca-queue-320-dark.png).
- [Native queue at 390px](../../../test-results/fca-queue-native-review/queue-390-light.png).
- [Native queue at 320px dark](../../../test-results/fca-queue-native-review/queue-320-dark.png).
- [Native desktop queue](../../../test-results/fca-queue-native-review/queue-1280-light.png).

Backend: 43 tests, 40 passed and three PostgreSQL-only skips. The new API check
uses more than one page of plans and verifies ongoing, date-closed, explicitly
completed, future and unauthorized plans; counts and combined filters remain
correct. JS syntax, scoped Ruff, Django checks and migration drift pass. UI
registry and scoped secret checks pass before commit. No legacy baselines or
Phase 6 authorization change. Physical Telegram and independent PostgreSQL
worker acceptance remain unverified; dedicated local credentials are unavailable.

## Shared-code handoff

Changes stay in the FCA page/module/styles, its list API and tests. Shared shell
asset versions and the UI source registry are updated. Shared filter/search,
dialog, permission and date helpers are unchanged. JBL queue selection styles
are retained and covered by the native regression. No model, schema, flag,
dependency or deployment change. Code rollback restores the former queue; no
data reversal is required. No main merge/push or production action occurred.

## Interaction refinements

The user's follow-up removes the filename listing from the preview and addresses
the blank native download prompt, preparation flashing before an existing FCA,
status colours, visual consistency and search clearing after an addition.

Existing FCA opening now hides both setup and preview until the requested plan
loads. A request sequence prevents closed/older requests from replacing the
current plan; loading failures retain a focused Retry. Searches clear and refocus
after successful additions, invalidating pending responses. Collection validation
failures/cancellation keep entered data and the original search. Current rows,
team limits and authorization continue through the existing service boundaries.

The file listing and file-status tracking are removed. Excel/PDF actions pass
the exact server-owned name to the existing Telegram helper. The file response
now supplies the [officially recommended download headers](https://core.telegram.org/bots/webapps#downloadfileparams),
including Content-Disposition and Access-Control-Allow-Origin for
https://web.telegram.org. This does not grant API access: current grants, report
hash, revision and token expiry are still required. Physical client confirmation
is outstanding; browser SDK acceptance does not prove handset display/delivery.

Segmented tabs use the existing Portal component class. Ongoing uses shared info
colours, date-Closed warning colours, and explicit completion success colours.
Labels/icons remain visible in both themes. Reviewed current synthetic screenshots:

- [390px light queue](../../../test-results/fca-resumed-browser/portal_fca_queue-FCA-queue-guide-390-light/fca-queue-390-light.png).
- [320px dark queue](../../../test-results/fca-resumed-browser/portal_fca_queue-FCA-queue-guide-320-dark/fca-queue-320-dark.png).
- [Native compact preview](../../../test-results/fca-lifecycle/preview-downloads-390.png).

Current verification: 52 backend/navigation tests ran, 49 passed and three
PostgreSQL-only tests skipped. All 28 queue/media browser checks and three native
port-8002 journeys passed. The native journeys cover real local Django auth,
creation/editing/completion, actual Excel/PDF responses, unchanged filenames in
the SDK handoff, cancellation/fallback, row persistence, read-only Operations and
date boundaries. API tests assert filename and private-cache/CORS headers.
The first threaded SQLite native run hit a write lock; the full native suite then
passed with the local --nothreading server. Independent PostgreSQL remains open.

Django check, migration drift, scoped Ruff, JavaScript syntax (187 files), write
inventory (224 routes), diff whitespace and the source-bound UI ratchet pass.

Shared changes for this follow-up are Portal download-notice copy (including
other Portal callers), shell asset versions, FCA response headers and UI source
ratchet entries. Invoice/media regression checks cover retained callers. No new
grant, schema, dependency, provider or production change. Baselines and Phase 6
authorization are unchanged. Code rollback needs no data reversal.
