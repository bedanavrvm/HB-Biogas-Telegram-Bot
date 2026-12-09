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
