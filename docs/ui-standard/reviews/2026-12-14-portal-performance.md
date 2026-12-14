# Portal audit repairs - 14/12/2026

User request: fix the ten findings from the Portal performance and stability
audit. Existing components, font, dates, permissions and workflow stages remain
the presentation and authorization sources. This is not a Phase 6 migration.

## Findings and repairs

| Finding | Repair and regression boundary |
| --- | --- |
| Payment membership and submission can deadlock | Submission and workbook preparation acquire Group before Batch, matching membership changes. Joined reads lock only the intended Batch row. Two independent PostgreSQL connections exercise membership against both submission and generation. The losing stale request receives the normal revision conflict. |
| Order template download holds finance locks | Fetch the template and render before the transaction. Recheck scope, workflow revisions, allocator revision, number, partner, append membership and signed-copy gates under locks before committing. A case changed during rendering produces HTTP 409 without allocating an order. |
| Urgent counts stop at twenty cases | Use the complete valid escalation-ID set, independently of preview limits. A 25-case regression requires 25 urgent cases. |
| Archived deliveries overwrite a newer Active view | Sequence delivery requests and discard stale successes and errors after filters or routes change. Playwright resolves Active before an older Archive response and requires the Active delivery to remain. |
| Payment candidate readiness performs per-case reads | Prefetch matched invoices, identity reviews, name changes and approvals. Reuse one identity-gate result per row; skip presentation details in readiness. Retain signed-agreement validation, current approval expiry and eligibility checks. |
| FCA archive performs per-plan case queries | Fetch current cases once for the candidate archive and reuse them for each plan's snapshot/current-scope checks. Participant membership still grants no case authority. |
| Visit cards repeat fulfilment reads | Prefetch the page's HB action relationship. Reuse it only on explicitly preloaded objects; other workflow reads retain their fresh lookup. |
| Dashboard failures multiply queries and sort the full inbox | Batch accessible failure cases and legacy fences, reuse failure groups, project notification fields, and select only the requested top items rather than sorting the complete inbox. Preserve exact counts, ordering, deduplication and page recovery. |
| Every screen loads unrelated screen modules | Include eight optional modules only in their owning screens. Retain shared case forms, history, FCA, orders and signing controls for cross-screen actions. Signed-order replacement now uses the shared dialog directly. |
| Old test fixtures block safety checks | Use governed grant fixture setup, explicit role policies and the audit singleton. Payment-candidate HTTP fixtures now use signed Telegram identity. Update FCA browser expectations to the required uppercase names. |

## Measurements

Synthetic data and local PostgreSQL only. Query counts are HTTP-request counts,
including authorization; timings are local observations, not production SLOs.

| Measurement | Before | After |
| --- | ---: | ---: |
| Twenty payment candidates, SQL statements | 182 | 26 |
| Ten visit cards, SQL statements | 39 | 20 |
| Visit-card HB action queries | 20 | 1 |
| One hundred FCA plans, first page SQL statements | 111 | 12 |
| Dashboard SQL statements with twenty failed publications | 153 | 69 |
| Added SQL statements for those twenty failures | 87 | 4 |
| Initial resource bytes, uncompressed | 2,347,082 | 1,937,629 |
| Initial scripts, including the blocked external Telegram script | 40 | 32 |
| One cold queue startup, simulated slow network/CPU | 13.175 s | 11.151 s |

Startup conditions: Chromium, cache disabled, 120 ms latency, 200,000 bytes/s
download, 90,000 bytes/s upload, fourfold CPU throttling, ten visible cards.
External requests were blocked. The font stack remains Plus Jakarta Sans with
the existing platform fallbacks. No JavaScript page errors occurred in the
signed local browser journey across JBL, payments, invoices, imports, FarmUp,
reports, performance, legacy, HB actions, order history and FCA.

## Evidence and verification

- `core/tests_portal_performance.py`: query budgets, exact totals, owning-screen
  script inclusion, real two-connection locks and rendering revision conflict.
- `core/tests_portal_dashboard.py`: notification pages, scope, recovery,
  invalid/deleted integration sources and exact task counts.
- `core/tests_browser/portal_payment_preparation.spec.js`: stale delivery race,
  filters, search and recovery at 320/430 px.
- `core/tests_browser/portal_fca_queue.spec.js`: queue/detail, accessibility,
  status, search, collection editing and stale-response behavior.
- Local native browser evidence: `test-results/portal-audit-fixed/`, including
  `measurements.json`, JBL screenshots at 320/390/768 px, visit sheet bottom,
  payment queue and empty invoices/orders/FCA screens. Original measurements
  remain in `test-results/portal-audit-native/`.
- Local logs: `portal-fix-regressions-final.log`, `portal-fix-domain-accepted.log`,
  `portal-fix-browser-final.log`, `portal-fix-browser-safety.log`, and
  `portal-fix-native.log`, under `test-results/`.

The focused safety run passed 59 tests. The broader backend run completed 226
tests successfully, with two skips: an opt-in native invoice/FarmUp browser
check and an absent optional requisition workbook. The 26 FCA/payment queue
browser checks passed. Architecture boundaries, the 225-route write inventory,
UI ratchet, Python lint, JavaScript syntax and whitespace checks passed. The
artifact scan found zero staged-file findings; its 2,451 existing repository
findings are outside this change.

Visual inspection confirmed the existing queue spacing, card controls, shared
navigation and typography. The native visit fixture's county warning reflects
its deliberately unconfigured county; it is not a production case. One slower
dashboard request completed during live-server teardown after its browser
session was deleted; the journey assertions and page-error capture passed.

## Limits and shared-code handoff

FCA authorization still inspects candidate plan snapshots to preserve exact
scope and counts. Dashboard notifications still enumerate scoped tasks for
exact deduplication and totals; their projections and page selection are
lighter, rather than a new persisted inbox. Very large archives/backlogs can
still require a separate measured data-model change. Cold startup remains
11.2 seconds in this constrained single run.

Shared changes are `base_shell.html` (used by Portal), invoice identity gating,
approval lookup, pipeline HB-action lookup, payment document readiness,
publication recovery, and this UI registry/review. Defaults outside explicitly
prefetched read projections retain their existing behavior. There are no
schema, production configuration, provider-delivery or deployment changes.
Real Telegram WebView/device latency and live Google delivery were not tested.

The broader mixed-workflow browser run also found an existing Complaints test
expecting mixed-case input after the shared uppercase requirement. Its 92
other tests passed, one was skipped. The isolated Portal native-action check
passes; no Complaints files were changed here.
