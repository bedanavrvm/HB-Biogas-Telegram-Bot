# Portal Order Details repairs - 10/12/2026

## Scope and existing patterns

Complete the previously interrupted Order Details repair: whole-card opening,
one full-width detail surface, a stable close control, real retained workbook
downloads and signed-scan upload/retry refresh. Preserve Case History links,
search, cancellation, signing authority and oldest-HB-visit document chronology.
The FCA timestamp work was completed separately and is not changed here.

Reuse Portal cards, icon controls, page transitions, document disclosures and
the shared named-file downloader. No candidate tokens, approved baselines or
Phase 6 migration are introduced. This record is engineering verification of
the requested repair, not separate human design acceptance.

## Reproduction and real-shell evidence

`requisitions.tests_repairs.OrderRepairBrowserTests` runs the actual signed
Portal on loopback port 8002. All records, workbooks and scans are synthetic.
External requests are blocked; the storage constructor is substituted to fail
once, then succeed. Native signing, retention, authorization and approval code
still execute. SQLite uses the existing serial server.

The initial red run reproduced non-clickable card bodies, missing close controls,
342px detail width inside a 390px screen, the 720px desktop cap, an order download
bypassing the Mini App downloader and a missing retained payment download.

`scripts/test_portal_order_repairs.js` verifies:

- Card-body and keyboard opening, and close navigation retaining the search.
- Detail width, a 44px close control, no horizontal overflow and no artificial
  sheet height at 320px, 390px and 1280px. The panel now fills its content area.
- Saved order preview with retained clients and no generation action.
- Named order/payment SDK download requests followed by actual header-free HTTP
  downloads whose bytes equal the retained workbooks.
- Retained scan after storage failure, cancellation lock, retry, accepted status
  and exactly one signoff. Upload/retry refresh the open order without fetching
  off-screen Document History.
- Shared shell geometry after navigation/data settle on Orders, Visits, Credit,
  History and Payments. No extra scrolling footer is present on those pages.
  The inline order panel inherited viewport height from the modal sheet; its
  height and width constraints are now overridden locally.

Ignored, reproducible artifacts: `test-results/order-repairs-native/` contains
`order-320.png`, `order-390.png`, `order-1280.png`, `signed-order-1280.png`,
`layout-*.json` and `shared-shell.json`. The screenshots were inspected.
Existing page transition styles remain. The separate native Order Details
journey also verifies legacy/client links, month-boundary dates 23/11/2026 and
01/12/2026, cancellation, queue return and JSON fallback.

## Authorization and download boundary

Payment Document History now offers retained bytes even without a Drive URL.
Its 15-minute signed continuation binds the document UUID, version, content hash
and actor. Every GET/HEAD rechecks an active actor, current Portal Documents
capability and the complete retained case membership. Missing or newly hidden
members deny the whole file. Changes to bytes/version invalidate old links.
Successful reads use the existing sensitive-access audit.

The existing payment-batch continuation retains its separate Payment capability
and batch scope checks. No capability, schema, signing rule or publication
behavior changes. Downloads do not generate or republish a document.

## Verification and limits

The focused run completes 60 checks: 59 pass and one PostgreSQL-only check is
skipped, including both passing native browser journeys. Focused payment download
tests cover GET/HEAD bytes and
metadata, changed content/version, branch/group/missing-member restrictions,
revoked/inactive actors, independent workflow denial and tampered/expired links.
Document chronology and retained-document regressions pass. The full Node unit
command, JavaScript syntax, focused Python lint, architecture and write-route
inventory checks pass. Django configuration and migration-drift checks pass.
All 31 focused finance browser checks pass, including confirmation cancellation,
duplicate-click protection, scan recovery and 320px light/dark confirmation UI.

Older finance browser fixtures omitted `utils.js`, which now owns shared money
formatting. Their focused fixtures load that existing dependency before the
finance modules, matching the actual shell. The scan fixture now also supplies
the current server-owned upload permission flag; a denial test proves that a
capability alone does not expose signing controls. No production authority or
formatter change is used to hide fixture errors.

The pre-change [main CI run](https://github.com/bedanavrvm/HB-Biogas-Telegram-Bot/actions/runs/48482503656)
already fails artifact auditing, synthetic UI capture, the separate browser
client graph check and PostgreSQL production-shaped tests. Full-repository CI
is not certified by the focused checks above; unrelated baselines are retained.

Dedicated `jbl_portal_test` credentials remain unavailable. SQLite evidence does
not certify PostgreSQL locks, independent workers, physical Telegram SDK file
delivery, live Drive storage or production order 229. The native downloader is
recorded by a Telegram SDK adapter; its issued URLs are fetched through real HTTP.
No production database, provider or deployment command is part of this work.

## Shared-code handoff and rollback

Shared edits are Portal API history/download handling, card/template controls,
Portal CSS and delegated handlers, shell asset versions and UI review registry.
Three focused browser fixtures are aligned with current dependencies/API data.
There are no migrations, new settings or dependencies. The unrelated deferred
credit-email research file remains outside this release.

Rollback is a normal code revert with refreshed static assets; no data rollback
is needed. Reverting removes the new history download link. Existing retained
documents, signoffs, approvals, financial state and audit evidence survive.
