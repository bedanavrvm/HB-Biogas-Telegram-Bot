# Legacy confirmation and native progression - 10/12/2026

## Contract and cause

User direction: explicitly confirm the current legacy stage before the first
native action. Preserve cases that already have native visits, decisions or
orders; confirmation must not reroute them after progression.

The reported order sequence reproduced two defects. Selecting Ready for order
left a saved continuation that Case History prioritized over the accepted HB
release. Selecting Existing order / HB handover could create a historical HB
baseline for an unsigned native order, suppressing its later native release.

## Repair and existing controls

- `portal_legacy/continuation.py` identifies committed legacy origins still
  awaiting explicit stage-confirmation evidence. An inferred continuation flag
  alone is insufficient. Native workflow events, a retained order relationship
  or native HB progression preserve existing operational cases.
- `portal_legacy/services.py` projects that requirement through the existing
  Case History disclosure. First review accepts a suggested stage; subsequent
  native actions own progression. Duplicate confirmation replays preserve later
  changes. Native orders retain their assigned state and signed-copy gate,
  displaying Awaiting signed order before acceptance.
- `portal_legacy/fence.py` serializes case write admission before provider calls
  and canonical mutations. Unconfirmed, visible selections receive HTTP 409
  `legacy_confirmation_required`. Owning scopes still decide access; reports,
  import/reconciliation administration and durable publication retain their
  existing boundaries. Register-replacement and initial-publication holds remain.
- Portal stage services and HB transitions also check confirmation at their
  native write boundaries. Case History recognizes recorded current-cycle HB
  releases and confirmed historical baselines without inventing missing dates.

The existing confirmation select, button, feedback and Case History layout are
reused. No new styling, component, token, font or Phase 6 migration is involved.

## Verification

Forty-eight focused database/HTTP checks pass. The native Playwright journey
also passes against the authenticated Portal shell on port 8002.

`portal_legacy.tests_order_handover` reproduced the original sequence before
the repair. It now verifies both continuation choices, unsigned/accepted stage
boundaries, storage failure/retry, retained historical evidence, stale saved
continuations and rejection of backwards routing.

`portal_legacy.tests_continuation_stages` covers confirmed JBL Visit → Credit →
Final Review → Order, native order assignment, deferred-stage resumption,
terminal rejections, first-action denial through service and current HTTP
routes, native-progress preservation and independent branch scope. Historical
HB installation and commissioning remain usable after explicit review.

Chronology regressions check native handover precedence and ensure a prior
cycle's handover does not release a new cycle. Selected existing HB release,
version-denial, installation/commissioning and Case History tests are retained.
Partial-import tests explicitly confirm before operational corrections, and
still verify register holds, complete document membership and denied authority.

The authenticated native port-8002 Playwright journey verifies an inferred
legacy stage is blocked, confirms it through the real disclosure, sees the
disclosure disappear after refresh, and reaches normal visit validation.
It then uploads/retries a signed order, opens the client through its order card
and sees **6 / 7 · HB Installation** despite the old saved continuation.
Existing selection-preservation, retained downloads, fonts, responsive layout
and shared-shell checks are retained.

Inspected ignored screenshots under `test-results/order-repairs-native/`:
`legacy-stage-review-390.png`, `legacy-stage-confirmed-390.png` and
`legacy-order-after-signature-390.png`.

## Validation limits and handoff

Tests use the Portal interpreter, explicit Django test mode and a dedicated
local SQLite database. PostgreSQL authentication was unavailable; no local
PostgreSQL configuration was altered. The broad SQLite attempt includes
unsupported PostgreSQL JSON containment in reconciliation. Existing previsit
publication/count assertions also fail against unchanged HEAD service functions;
the serial assertion failed in broader runs but passed isolated baseline runs.
The broad withdrawal-label expectation also differs from its current catalogue.
These broader suites are not reported as passing.

Shared-code changes are the Portal API write guard, Portal pipeline/Case History
services, HB write boundary and repository guidance. No other Mini App roles,
models, schema, configuration, dependencies, financial values or retained
document bytes change. No production record was inspected or rewritten.
No migration or external provider action is required by this code change.
Normal separately authorized release is still required; no deployment included.
Rollback is a code revert; original source facts, confirmations and signed scans
remain retained. Physical Telegram and real Drive delivery remain unverified.
