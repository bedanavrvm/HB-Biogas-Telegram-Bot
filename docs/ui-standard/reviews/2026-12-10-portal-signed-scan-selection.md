# Order signed-copy selection - 10/12/2026

## Cause and existing component

The user reported that a signed-copy filename appeared and then disappeared.
`portal_requisitions.js::openBatchDetail` replaced the entire signed-copy form
on every refresh. Its background workbook-storage callback invokes that same
function, destroying the native file input and resetting the attestation.

Keep the existing `portal.js::signedScanUploadMarkup` subtree when the exact
order, source version/checksum, signing state and authority are unchanged.
This also protects a picker opened before its change event fires. Replace the
subtree on a material change, including retained upload, a new workbook,
cancellation or loss of upload authority. No file bytes enter browser storage.
Other detail sections still refresh. The consuming script cache version changes.

This is a nonvisual lifecycle repair to the existing disclosure, native input
and attestation. Existing Portal typography, icon controls, transitions and
layout remain the sources; no candidate component or Phase 6 migration.

## Native evidence

The port-8002 `requisitions.tests_repairs.OrderRepairBrowserTests` regression
first failed with an undefined selected filename after an order refresh.
With the repair it passes, exercising the actual authenticated Django shell:

- Open the file chooser, refresh while it is open, then select a synthetic PDF.
- Refresh after selection and after attestation; both remain available.
- Reject an upload without attestation without clearing the selection.
- Simulate pending-to-successful workbook storage through the actual automatic
  retry/refresh callback; preserve the selected file and attestation.
- Simulate a changed source version/checksum; discard the stale selection and
  attestation. Revoke upload authority; remove the upload input.
- Upload to the real local endpoint, retain the scan after a synthetic Drive
  failure, retry storage successfully and refresh the signed-copy status.
  Exactly one signoff is retained and cancellation is locked.

The test also retains its mobile/desktop, light/dark, shared-font, card navigation,
preview/download, customer-link and shell-geometry assertions. Native screenshots
are ignored under `test-results/order-repairs-native/`; the inspected
`selected-scan-after-refresh-390.png` shows the filename and checked attestation
following the background storage refresh.

## Handoff and limits

Portal-only script behavior; shared changes are the base-shell asset version,
UI review registry/index and changelog. No schema, configuration, dependencies,
workflow decisions or permission changes. Backend exact-version and authority
checks remain in force. Rollback is a code/static-asset revert; retained files
and data are unaffected. Physical Telegram and real Drive delivery are not
verified. No deployment or production-service action is included.
