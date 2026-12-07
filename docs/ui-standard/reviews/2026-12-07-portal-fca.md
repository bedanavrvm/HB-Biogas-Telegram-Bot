# Portal daily FCA plans and reports - 07/12/2026

The user approved selecting eligible JBL queue cases across pages, preparing a
daily FCA for one or several officers, and tracking its latest Excel/PDF copy.
Collection rows may use existing scoped cases or an FCA-only manual entry.
Recorded visit status and comments are reporting facts, never workflow decisions.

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
