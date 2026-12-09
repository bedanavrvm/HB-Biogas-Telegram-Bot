# Compact Case History and visit recovery

The user supplied a compact Case History HTML guide and approved implementation.
Its customer summary, separate workflow card, thin progress track and wrapping
stage chips guide this scoped Portal change. The earlier explicit icon-only
Re-sync to Sheet instruction takes precedence over the guide's text button.
The existing shell/theme and detail tabs remain. No Tailwind/CDN dependency,
candidate Design Lab tokens, legacy baseline update or Phase 6 approval.

## Behavior and evidence

The summary keeps case reference, Legacy indicator, current pipeline status,
customer identity, callable phone, branch and distinct IMAB name. Edit/View and
icon-only Re-sync to Sheet retain their original authorization and service calls.
The back control retains its 44px hit area. Workflow labels, current stage and
completion count derive from existing canonical stages, including variable stage
counts; historical populated fields cannot override a returned workflow state.
Overview, Timeline, TAT, Documents and Data Quality continue to work independently.

GPS success previously populated hidden coordinates while leaving server/client
form errors visible. The shared adapter now supports clearing one named error;
Portal uses it only for capture_location on success, with equivalent fallback
cleanup. Other errors, descriptions, form values and files remain. The location
unavailable reason is cleared/hidden as before.

Document preview tiles now show the complete image at card width with controls
outside the image. Thumbnail generation previously forced a square bitmap;
resize and canvas now preserve aspect ratio. Document thumbnails use 640px width
for legibility; supporting-photo thumbnails keep their smaller existing budget.
Swap, retake, preview, delete and ordering remain; PDFs use the existing viewer.

Repayment day uses the existing governed ordinal formatter, lowercased at Portal
output boundaries. Inputs and repayment_day API/storage remain numeric. New
repayment_date text writes, read-only labels, Sheet projections and new payment
rows use 1st/2nd/3rd/5th/11th/21st. Existing uppercase parser compatibility and
default formatter remain. No backfill or rewrite of history/retained documents.

Local evidence (synthetic only; ignored files, not committed customer assets):

- [Native 390px light](../../../test-results/case-history-native/history-390-light.png).
- [Native 320px dark](../../../test-results/case-history-native/history-320-dark.png).
- [Native desktop](../../../test-results/case-history-native/history-1280-light.png).
- [Scoped Operations actions](../../../test-results/case-history-native/history-operations-390.png).
- [Full-width document preview](../../../test-results/case-history-native/visit-upload-390.png).

Playwright uses the real shell/CSS and modules at 320/390/1280px in both themes.
It verifies dynamic stage counts, scoped actions, successful/failed re-sync,
Edit/View, ordinal labels, visible missing-document feedback and GPS failure
followed by success with unrelated errors retained (shared and fallback paths).
Image checks verify full card width and the original 4:3 aspect ratio. Native
port-8002 signed synthetic journeys retain actual API authorization and confirm
visit -> history -> retained visit navigation without browser errors. Synthetic
SDK, camera, GPS and transport responses do not establish physical-device parity.

## Validation and limits

137 focused backend tests pass: visit repayment, payment documents, Case 360 and
payment services. They cover ordinal edge cases, numeric API preservation, new
write/audit consistency, legacy storage preservation, projections and workbooks.
112 browser tests pass across role remediation, camera and case navigation;
six further checks pass after the final Edit/View label change. JS syntax,
Django checks, migration drift, UI registry, scoped Ruff and secret checks pass.
Ruff ran from an isolated uv tool cache with the worktree's Python; no project
or runtime dependency changed.

A broader selection exposed four existing failures: daily TAT snapshots,
provenance history and two signed-scan proof fixtures. An in-memory baseline
rerun loaded the original HEAD versions of all changed Python service modules
and reproduced all four failures without changing working files. The earlier
invoice-cleanup failure was intermittent and passed in subsequent selections.
The full suite, physical handset/GPS/camera and dedicated PostgreSQL checks
remain unverified. No provider write, deployment or main integration occurred.

## Shared-code handoff and rollback

Shared edits: utils.js adds clearField to the form controller; shell asset
versions change; existing Portal pipeline/history projections and payment
serialization/workbook callers use lowercase ordinal text; the UI ratchet appends
source-bound hashes. Other Mini App consumers retain existing formatter and
form behavior unless they explicitly call the new method. No model, migration,
permission grant, flag or dependency change. Roll back the code normally; existing
numeric and ordinal repayment parsers accept both forms. Retained document bytes
and historical audits are untouched.
