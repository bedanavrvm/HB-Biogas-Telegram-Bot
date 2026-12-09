# Portal Order Details - 09/12/2026

## Source and ownership

The owner requested order/client search, navigable historical membership,
quiet Legacy markers, red/green/grey order states and one order-management
workspace. They selected cancellation with retained history, a lock as soon as
signed-scan evidence is uploaded, and renamed Order Archive to Order Details.

The existing Portal shell, clearable invoice search pattern, semantic badges,
client rows, Case History route, signed-scan controls and retry mechanisms are
reused. Native UUIDs and scoped historical anchors distinguish reused order
numbers. Legacy missing source bytes remain read-only. Document History links
to the order detail; payment document actions are unchanged. No candidate
foundations, approved baselines or Phase 6 migration changed.

## Real-shell evidence

`requisitions.tests_archive.OrderBrowserTests` runs the authenticated native
Portal on loopback port 8002 with synthetic records and Google/Telegram network
traffic blocked. `scripts/test_portal_order_details.js` checks search, legacy
opening, name-to-case navigation, cancellation, queue reappearance, the signed
upload disclosure, document-history links and visible dates 23/11/2026 and
01/12/2026. It captures 390px mobile and 1280px desktop views and checks viewport
fit and browser exceptions. Screenshots were inspected, including the client
links and compact status badges. Local artifacts (ignored, reproducible):

- `test-results/order-details-native/search-390.png`
- `test-results/order-details-native/order-390.png`
- `test-results/order-details-native/legacy-390.png`
- `test-results/order-details-native/legacy-1280.png`

This is engineering evidence for the supplied behavior and existing patterns,
not separate human design acceptance. SQLite uses a serial live server because
threaded audit writes encountered locking; this is not PostgreSQL concurrency
acceptance. The dedicated PostgreSQL role currently requires an unavailable
password. The guarded scan/cancel worker regression remains a release gate.

## Backend evidence and limits

The final focused run has 47 passing backend/navigation tests and one
PostgreSQL-only skip; the native browser journey also passes. JavaScript syntax
and the source-review ratchet pass.

The focused suite covers native and historical search, off-page customer
matches, ambiguous/reused numbers, allowed/denied scopes, inactive-account
revocation, scan-pending cancellation denial through actual multipart upload and retry,
retained cancelled membership,
number reuse and actual queue reappearance. Existing requisition operation and
Portal navigation checks are included. See the local focused/browser logs.

A wider legacy capability/API suite also exposed direct AccessGrant fixture
writes rejected by the existing governed-write guard, missing audit singleton
state after live-server flush, and unauthenticated older API requests returning
403. These are not claimed as passing acceptance. The focused run uses a fresh
area-local synthetic seed. No access rules were weakened to make tests pass.

Production order 229 is absent locally, so its particular persisted-state issue
has not been diagnosed or repaired. No production/provider writes, migration,
new dependency or effective capability change occurred.

## Shared changes

Portal routes/navigation, API serialization, the shell asset versions, the
optional history-link mode in the shared client-row helper, Portal CSS and the
UI source registry are shared edits. The helper's other callers retain plain
client labels. The runbook, existing finance ADR, operating-guide glossary and
changelog record the cancellation clarification. Existing cancellation and
signing locks are retained; new persistent state is not introduced.

The full-repository artifact audit also reports existing image allowlist/hash
findings outside this change. Its unchanged reviewed baselines were not rewritten.
The scoped audit of all 24 changed source/documentation files passes.
