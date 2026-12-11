# Complaints performance and PDF preview - 11/12/2026

## Findings and changes

| Path | Finding | Scoped repair |
| --- | --- | --- |
| Selected evidence | The local PDF was passed to a sandboxed native PDF iframe. WebViews without a PDF plug-in displayed a blank preview. | Send the selected PDF to the existing bounded rasterizer through a Complaints-authorized endpoint. Display its page images with the shared secure viewer. |
| Queue startup | AG Grid, Chart.js and three report styles loaded before staff opened Reports. | Load the existing vendored assets on first report access; reuse the shared asset loader and its retry behavior. |
| Long case history | Feedback serialization queried attachments separately for every comment, alongside a second history load. | Serialize feedback and history from one ordered, attachment-prefetched set. Keep every comment and attachment. |
| Rapid filtering | Superseded queue and report-summary requests continued downloading. | Abort the previous fetch, retain response sequence checks, and suppress stale errors. Closing/changing evidence also aborts its fetch. |
| Direct report entry | An email/report link loaded the queue before loading the requested report. | Open the authorized report directly; links still grant no access. |

The original selected-PDF browser check fails because there is no rendered page
image. It passes with this repair. Saved PDFs already use server-rendered pages;
the native check covers both paths rather than changing the shared renderer.
Invalid/oversized PDFs receive visible validation errors and preview failure
leaves the original selected file available for submission.

## Measurements

Same disposable local PostgreSQL database, same synthetic case, 150 feedback
comments, five measured runs per version after warming each path:

| Measurement | Before | After |
| --- | ---: | ---: |
| Detail SQL statements | 164 | 12 |
| Median detail service time | 241.0 ms | 58.5 ms |
| Report assets requested on queue startup | 5 | 0 |
| Deferred asset bytes, uncompressed | 1,855,964 | 0 on queue |
| Deferred asset bytes, gzip | 486,730 | 0 on queue |

Asset byte totals come from the checked-in vendor files. They are downloaded
when Reports opens; this is a startup saving, not removal of report features.
The latency result is a local service benchmark, not production page latency.
Aborting a fetch prevents stale client work; it does not cancel a Django query
that the server has already started.
The comparison uses the original detail function from `0eaf0d68` and the repaired
function against the same test database and actor.

## Reused controls and verification

Existing upload rows, error feedback, close/delete controls, page navigation,
zoom, report charts and table remain. No CSS, typography, design tokens,
dependencies, schema or workflow transition changes. Dates retain dd/mm/yyyy
and Nairobi timestamps. The template versions refresh changed scripts only.
The UI source registry appends these sources without changing legacy baselines
or the Phase 6 hold.

- PostgreSQL: 116 tests pass, including read budgets, complete history/evidence,
  invalid/oversized PDFs, unsigned/revoked and Portal-only access denial,
  existing Complaints actions, publication reliability and media downloads.
- Native signed Telegram-shell check on port 8002: real two-page PDF bytes,
  local rasterizer, saved-evidence endpoint, paging, zoom, retained selection,
  320/390/768px previews, dark saved preview and deferred report loading pass.
  Google download is stubbed and outbound sockets are blocked. The report
  requests its five assets once, skips queue loading on direct entry and reuses
  the assets after returning to the queue.
- Playwright component regressions: 36 pass. Nine separate optional specimens
  remain skipped by their existing gates; these are not claimed as acceptance.
- Ignored synthetic artifacts: `test-results/complaint-performance-native/`,
  `test-results/complaint-baseline-browser.log`,
  `test-results/complaint-speed-comparison.log` and
  `test-results/complaint-performance-browser.log`, with the additional
  cancellation/error checks in `test-results/complaint-cancellation.log`.

Python lint, JavaScript syntax, architecture boundaries, the 225-route write
inventory, UI source checks and staged whitespace checks pass. The repository
artifact/privacy scan still reports the 2,451 findings recorded by the preceding
reliability review, with zero findings in these 15 changed files. Existing
allowlist/artifact issues are not changed or silenced; repository-wide CI is not
certified green.

## Handoff and remaining opportunities

Shared files are the existing `core/api/urls.py` route catalogue,
`core/miniapp_write_inventory.py` and the UI source records. The handler,
service, scripts and template are Complaints-specific. The shared PDF renderer,
secure viewer and asset loader are reused unchanged. The new preview endpoint
requires current signed Telegram identity, a configured Complaints group and
its independent evidence-upload capability. It enforces upload byte/type limits
and the renderer's page/pixel/output/time limits. It creates no case, evidence
receipt or external file; normal authentication/capability telemetry remains.

For very large histories, the existing paged-history API is a possible next
step, requiring a deliberate mobile history interaction change. This repair
preserves the current full-history contract. Real-device/network traces would
help prioritize any remaining slow provider downloads or report aggregation.
No shared cache or broader redesign is needed for the measured fixes.

Local rendering requires a connection; PDF previews remain bounded to eight
pages with the existing limit notice. Physical Telegram devices, live Google
delivery and production latency are unverified. Production services, publisher
schedules and deployment settings remain unchanged. Git commit messages use
the documented `[skip render]` marker to avoid a main-branch auto-deploy.
