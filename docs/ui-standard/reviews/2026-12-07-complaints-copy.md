# Complaints Mini App wording — 07/12/2026

The user approved the Telegram-only label audit and requested the necessary
corrections. This change reuses the current shell, headings, labels, upload
components, category hints, chart help and recovery dialogs. It introduces no
design tokens, CSS redesign, baseline replacement or Phase 6 migration.

## Wording and retained meaning

- Remove repeated shell/create/settings/report/camera/preview eyebrows. Keep
  Complaint Details on the actual detail screen; creation says New Complaint.
- Use Master Data in suggestions and source warnings, including the warning
  prefixes used to attach issues to their corresponding fields.
- Use Attachments (Optional) once per upload section and retain file-count,
  individual-size and total-size limits. Capture and replacement instructions
  retain when files upload and when the original image is replaced.
- Comments say that they do not close a complaint. Resolution has one useful
  checklist; reopening retains its required reason without repeated history
  reassurance. Missing-identifier cases say Needs Details. Stored status values,
  transition permissions, audit history and required fields are unchanged.
- Empty/default category instructions are hidden; actual configured category
  descriptions, ambiguous suggestions and unavailable-type recovery remain.
  An inference result with no suggestion does not add a redundant instruction.
- Sheet status distinguishes Not Applicable (not_required) from Paused
  (suspended). An accepted retry says queued, never synced. Recovery keeps
  concrete failure/header/retry details and its support reference. Shell
  commands and worker lease/backoff instructions remain in the IT runbooks,
  including docs/runbooks/complaints-browser-publications.md and
  docs/runbooks/complaint-corrections-and-sheet-refresh.md.
- Recovery timestamps use dd/mm/yyyy HH:mm in Africa/Nairobi, including a UTC
  midnight boundary and a month boundary. The duplicate job ID is omitted from
  the visible description; the issue support reference and underlying job
  metadata remain available.
- Chart explanations remain collapsed behind their accessible help buttons.
  Historical estimates still warn about missing timing and using current
  targets. Live-app and historical measurements remain distinct.
- Complaint email settings omit the background-processing sentence and provider
  configuration variable names. Other workflows retain their existing wording.
  Recipient approval, uncertain-send warnings and destructive legacy-changeover
  confirmation remain. No browser frontend, grants or production data change.
- Changed Complaint JavaScript URLs receive cache-version increments.

## Validation evidence

Existing Playwright journeys load the actual Telegram template, styles and
JavaScript with synthetic actors and stubbed API/provider responses. They check
creation/selection/clear, configured category guidance, missing-type recovery,
comment drafts and status, reports/charts/filters/downloads, email settings and
recovery at mobile and desktop sizes in both themes. They are not a signed
production Telegram session or real-provider acceptance.

Inspected screenshots from this run:

- test-results/complaint-copy-playwright/miniapp_workflow_controls--54626-ls-fit-390px-in-both-themes/complaint-create-390-light.png
- test-results/complaint-copy-playwright/complaint_reporting-compla-41bf8-rter-filter-and-one-KPI-row/compact-chart-controls-320.png
- test-results/complaint-copy-playwright/complaint_comments-HB-comm-5833f-open-and-fit-narrow-screens/hb-comments-mobile.png

The original clear-selection test incorrectly required coordinates in a status
label which the unchanged source already replaces with Location captured on
this device. The same failure was reproduced against HEAD's unmodified
complaint_cases.js in test-results/complaint-copy-baseline-output. The check now
asserts the actual retained latitude, longitude and device origin in the draft
payload, plus the visible source label, evidence and complaint fields.

Focused Django checks cover the Mini App asset contract, Master Data lookup
warnings and recovery date presentation. The source ratchet records the reviewed
copy-only changes; approved baselines and migration_authorized remain unchanged.

Results: the 40 Complaint creation/comment/report/control cases pass across the
focused runs after correcting the retained-location assertion. Six Complaint
recovery layouts and ten shared report-settings cases also pass, including the
unchanged Portal/TAT settings behavior. Seven Master Data lookup tests passed;
the final asset/recovery run passed three tests. The asset-only check now uses
SimpleTestCase, and its older Start Date/End Date expectation follows the existing
From/To labels. All 184 first-party JavaScript syntax checks, Python compilation,
the UI source ratchet and whitespace checks passed. Production was not deployed
or exercised, and camera/GPS hardware and external delivery were not tested.
