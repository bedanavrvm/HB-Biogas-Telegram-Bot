# Complaints email review 21/12/2026

The existing email settings form uses its native selector for reporting team.
Group-wide IT can choose HB, which clears and hides Branch. Existing schedules
remain JBL and the schedule list identifies the team. Other apps retain the
existing form. The Complaints shell loads the new asset version.

Run report_email_settings.spec.js and report_email_export.spec.js in Playwright.
Inspect complaint-email-cmp_tat-320.png for the HB form, the JBL Summary
counterpart for Branch, and the polish previews in light and dark at 320 and
1280 pixels. Synthetic recipients and mocked saves only. No Phase 6 migration
or approval of a new design pattern.

Period controls reuse the same select and help text patterns. The 320px
Complaints fixture covers a monthly period with separate delivery cadence,
full November comparison, hidden snapshot controls and the saved payload.
Comparison previews at 320px and 1280px exercise the two-line period heading.
