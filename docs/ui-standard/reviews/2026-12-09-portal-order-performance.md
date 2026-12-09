# Portal order-queue performance

The user authorized finishing the pending order-queue performance work. This
change preserves the existing Portal shell, order cards, filters, details and
fallback/error controls. It is a nonvisual source-ratchet update, not a new
design, legacy-baseline replacement or Phase 6 migration. The unrelated credit
email research document in the worktree is outside this commit.

## Implementation and compatibility

The shared list payload for JSON and HTML first reads lightweight membership,
date and grouping metadata. It applies complete Portal case grants and group
scope, customer/order search and location filters, then sorts and paginates.
Only page members receive full case loading, workbook bytes and serialization.
The response shape and pagination contract are unchanged.

Existing details are preserved: native retained membership includes intentional
empty lists; deleted case IDs are ignored as before; preview membership suppresses
duplicate legacy groups; cancelled membership does not. County and branch filters
can match different members of an order, as previously. Legacy groups still use
group, partner and number together, with stable case anchors and ordering.
An order with any inaccessible member remains hidden. Loaded page cases are
rechecked before disclosure; a changed native membership or deleted batch is
omitted rather than mixing old scope with a new document. A concurrent change can
leave a shorter page until refresh; downloads/detail actions retain their checks.

The normal order queue now requests its HTML fragment directly, avoiding the
preceding JSON evaluation. JSON remains the fallback. Queue request controllers
pass abort signals through both fragment and JSON paths; existing generation
checks prevent stale rendering, including the helper fallback. No write request
is cancelled. Concurrent metadata calls share one in-flight read, then clear the
promise for later refreshes. Freshness updates and retry behavior remain.

## Measurements and verification

The regression compares one matching populated order with the same order plus
60 other populated orders, using three reads per sample. An in-memory baseline
loaded the original HEAD list function without changing tracked files. With the
larger set it made 808 SQL queries and serialized 61 orders per request; the new
path uses 30 queries and serializes one. Warm baseline responses were about
621-624ms locally. Revised local timing varies with machine load; query and
serialization counts are the acceptance assertions, not a latency promise.
Metadata scanning still grows with candidates; this is not a constant-time or
production-scale benchmark.

Focused backend tests cover pre-pagination search and ordering, both native and
legacy scope denial, mixed authorized/unauthorized membership, missing IDs,
preview/cancelled/reused numbers, concurrent scope/membership changes and page-only
serialization. Existing cancellation, signed-scan and navigation checks are retained.

All 62 `portal_case_navigation.spec.js` checks pass, including single-request HTML
loading, JSON fallback, cancellation of a pending fragment by a newer search,
stale response suppression and coalesced metadata reads. The authenticated native
journey uses port 8002 and synthetic records, checks that initial HTML loading
makes no JSON list request, and covers search, legacy details, Case History,
cancellation, queue return and browser fallback. Inspected screenshots:

- [390px searched order queue](../../../test-results/order-details-native/search-390.png).
- [390px order detail](../../../test-results/order-details-native/order-390.png).
- [1280px legacy detail](../../../test-results/order-details-native/legacy-1280.png).

A reused SQLite test database had no audit-chain singleton after a prior live
server flush. Two older finance tests consequently failed before reaching their
cancellation assertions. A fresh ignored copy of the existing synthetic local
seed restores that prerequisite and passes the focused backend/native suite;
no production or persisted audit chain was reset. Local comment warnings are
silenced because SQLite cannot implement PostgreSQL table/column comments.
Physical Telegram, PostgreSQL workers and production-volume timing are unverified.

Final fresh-seed selection: 41 tests ran, 40 passed (including the native browser
journey) and one dedicated-PostgreSQL test skipped. The final larger sample used
30 queries and one serialization per request at 21-22ms on this local machine.
Scoped Ruff, JS syntax, Django checks, migration drift, write inventory (224
routes), source ratchet and scoped secret checks pass.

## Shared-code handoff and rollback

Shared changes are the Portal list API payload builder, queue-read orchestration,
the fragment helper's optional abort signal, shell asset versions and the UI
registry. No new endpoint, model, migration, grant, configuration or dependency.
Permission changes remain owned by their workflows. Ordinary code rollback
restores the old list path with no data reversal. No production/provider action,
main push, merge or deployment is part of this work.
