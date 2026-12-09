# JBL visit validation and FCA download details

The later [FCA interaction correction](2026-12-09-portal-fca-queue.md#interaction-refinements)
supersedes the Files list and filename notices described here. Current FCA
previews omit that list and send the name to Telegram's native download request,
with matching filename and recommended CORS response headers.

The user requested a page-swap icon, visible missing-document warnings, a
1-24-month repayment limit and FCA file details. They explicitly retained the
complete-LAF dependency for repayment inputs and chose file details in the FCA
screen rather than changes to Telegram/device download history.

## Source and behavior

The existing upload icon controls now include accessible Client ID/LAF swap
buttons, shown only for two captured pages. Swapping and retaking still alter
the correct page slots. Missing-page errors previously targeted hidden slots;
the JBL adapter now groups them at the visible document upload control. Both
client and server errors show a toast, preserve drafts, and focus a visible
control. Shared form-error policy is unchanged. Generated shared-helper feedback
is moved below the upload heading so it does not squeeze the action icons.
Document warnings use readable 12px error text; empty feedback stays hidden.

Repayment entry remains hidden until a complete selected or stored LAF exists.
An upload hint explains why. Label, numeric input, frontend and JBL server
validation agree on whole months 1-24. Historical records/shared legacy parsing
are unchanged. Other outcomes and final-review correction policy are independent.

The FCA Files list uses server-provided Excel/PDF names and per-format handoff
states. The shared Portal download helper adds only an optional onStatus callback
and filenames in notices. Existing callers still work without that callback.
Requested, Cancelled, Opened in browser and Failed never mean verified device
delivery. State resets when the FCA revision/report hash changes, and late SDK
callbacks cannot change a different report's file status. There is no localStorage
or persistent download log. Current authorization and expiring proofs remain.

## Verification

Fourteen focused browser checks/journeys pass across the upload, repayment,
download-helper and three native-shell FCA scenarios. Repeated focused runs
also verify the layout correction and late SDK callback handling.

The initial three focused browser checks failed on missing visible document
feedback and the old period label. The corrected checks pass for shared/fallback
errors, either document absent, one LAF page, returned server page errors, draft
retention, complete-LAF visibility, page order/retakes and existing download callers.
Native shell journeys on loopback 8002 cover named FCA files, SDK acceptance,
cancellation, browser fallback, report changes, read-only Operations and the
native Save visit action. Synthetic data/SDK/provider responses remain distinct
from actual Telegram device acceptance. No production provider was called.

Ignored local evidence inspected:

- [Swap icon at 320px](../../../test-results/jbl-swap-icon-320.png).
- [Visible mobile document errors](../../../test-results/jbl-evidence-browser/portal_role_remediation-Mi-9268f-upload-cards-shared-errors-/missing-documents.png).
- [Partial LAF warning](../../../test-results/jbl-camera-browser/portal_camera-One-captured-120db-ible-Page-2-warning-on-save/partial-laf-warning-320.png).
- [Named FCA downloads](../../../test-results/fca-lifecycle/named-downloads-390.png).

Backend selection: 106 tests, 102 passed, three PostgreSQL-only skips and one
unrelated PDF-layout check blocked by missing fitz. It covers repayment bounds,
legacy preservation, failed-forwarding writes, outcome/evidence policy and FCA
authorization/projection. JS/Django checks and migration drift are also checked;
full-suite/Ruff and physical handset delivery are not claimed.

## Shared-code handoff

Shared edits are Portal visit validation in jawabu_pipeline, its form/error adapter,
the Portal download helper's optional callback, shell asset versions and the UI
registry. No other Mini App permission or shared legacy parser changes. Append
source hashes without updating legacy baselines or Phase 6 authorization. No
migration, environment flag or new dependency. Standard code rollback restores
prior behavior; no data/schema reversal is needed. No deployment or main merge.
