# Compact Order Details - 10/12/2026

## Supplied design and implementation

The user supplied two HTML guides: a compact order queue and an icon-led order
detail. Their explicit override collapses the example status tabs into one
filter. The native Portal shell, navigation, full available width, Telegram
theme and Lucide icons remain. No Tailwind, remote icon/font dependency or
copied customer data is added.

The queue uses a compact sticky title/search area with refresh and Filters.
The filter sheet offers All orders, Active, Cancelled and Legacy. Active means
an uncancelled native order with retained workbook bytes; Legacy uses the
existing missing-workbook/historical classification. A cancelled native order
without retained bytes may also match Legacy. Filtering happens before
pagination, within current Portal authorization. The HTML fragment and JSON
fallback use the same dataset and choices. Search, page links and detail-close
navigation retain the selected status.

Cards use three short rows: order/status, date/client count/View, then a
truncated summary of three names plus any remaining count. The whole card is
a keyboard-accessible link. Text and icons accompany the existing status colours.

The detail uses an inline version badge, date/status header, compact metrics,
named icon actions, signed-scan disclosure and customer cards. Current actions
remain permission/state-dependent: Drive open/storage retry, preview, workbook
download, invoice upload, additions and cancellation. Signed/cancelled/legacy
records retain their restrictions. Client names open authorized Complete Case
History; phones remain telephone links. Invoice badges distinguish a recorded
zero from a missing invoice, using the shared exact money formatter. Locations
retain the existing hierarchy. Preview/download data and document chronology
are unchanged.

## Real-shell evidence

The native synthetic Portal runs on loopback port 8002 with Telegram identity
verification and current capability checks. External network requests are
blocked. Only provider storage is substituted for the retained scan failure/
retry check. The existing serial SQLite server is used.

`requisitions.tests_repairs.OrderRepairBrowserTests` and
`scripts/test_portal_order_repairs.js` exercise all four filters, Clear, Escape
without applying a draft choice, focus return, full-card and keyboard opening,
status-preserving close navigation, saved preview, actual retained order/payment
download bytes, scan failure/retry, signoff refresh and signing locks. They also
verify JSON fallback retains the selected status. Shared-page geometry remains
covered. `requisitions.tests_archive.OrderBrowserTests` retains the separate
search, legacy, client-history, cancellation and queue-return journey.

Inspected screenshots in ignored `test-results/order-repairs-native/`:

- `queue-320.png`, `queue-390.png`, `queue-1280.png`, `queue-dark-390.png`.
- `order-320.png`, `order-390.png`, `order-1280.png`, `order-dark-390.png`.
- `filter-dark-390.png` and `signed-order-1280.png`.

The first visual pass exposed clipped queue content and a stacked client heading.
Explicit grid sizing and approved heading controls corrected them. Native checks
now assert card bounds as well as viewport fit and 44px action targets. Date
checks include 23/11/2026 and the month boundary 01/12/2026. Screenshots and
interaction checks support the supplied design; they are not separate human
design acceptance. Approved baselines and the Phase 6 hold are untouched.

## Verification, handoff and rollback

The focused Django run completes 61 checks: 60 pass and one existing PostgreSQL
concurrency check is skipped. Coverage includes a 31-order cancelled queue with
filtering before pagination, fragment/JSON parity, branch restrictions and
preserved search/filter links. All 81 focused navigation/consistency/finance
browser checks pass. Full Node unit checks, including exact invoice-zero and
escaped customer/reference rendering, pass. JavaScript syntax, Python lint,
architecture and write inventory checks pass.

Shared edits are Portal read filtering, queue/card/detail templates, page CSS,
shared queue URL and optional linked-client rendering, page handlers, asset
versions and the UI review registry. Other client-row consumers retain their
existing layout. No model, migration, permission, financial or workflow write
changes are included. The deferred credit-email research file stays outside
this release.

Rollback is a normal code/static-asset revert; stored cases, documents and audit
evidence require no data rollback. Dedicated PostgreSQL credentials, physical
Telegram delivery and live Drive acceptance remain unavailable. The pre-change
[main CI run](https://github.com/bedanavrvm/HB-Biogas-Telegram-Bot/actions/runs/48490169404)
failed; focused local checks do not certify full CI. No deployment/provider
command is included.
