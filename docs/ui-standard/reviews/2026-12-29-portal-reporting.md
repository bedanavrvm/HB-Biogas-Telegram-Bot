# Portal reporting review

The Portal Settings editor reuses the existing Complaints period selectors, preview and save path. Pipeline stays a live snapshot. Outcomes and Finance offer independent cadence and period controls. The shared HTML email uses the existing comparison heading once.

Reports uses the existing chart cards, help, theme, dataset controls and case selection. Case duration points use Chart.js without connecting lines. Changing time grouping clears date buckets across tabs while retaining stage filters.

## Local evidence

- Playwright in the Portal shell at 360 px exercised monthly coverage, full comparison, save and horizontal fit. The synthetic screenshot is produced by the Portal daily delivery test in core/tests_browser/report_email_settings.spec.js.
- core/tests_browser/portal_reporting.spec.js tests duration units, point selection, filter persistence and export actions.
- Browser fixtures use synthetic responses. No physical Telegram client, external mail or production data was involved.
