# Complaints verification and status wording

Reviewed on 16/12/2026. The Telegram Complaints template, case-list partial,
complaint_cases.js and companion stylesheet reuse the existing queue pills,
forms, buttons, settings anchors and collapsible sections. Active covers all
unfinished complaints. Opened, Acknowledged, Actioned and Closed identify the
stage. Needs details and publication state remain independent. The chart uses
Closed for the same cohort as the date and status filters.

Case cards pair the green reported date with elapsed days. Details show the
responsible officer, feedback, return reason, verification, related cases and
a repeat action as applicable. Branch teams reuse Settings form controls.
The browser client uses its current status and report components and suppresses
a duplicate action on Actioned cases. Workflow controls are in the Telegram
Mini App. No new design tokens, baseline replacements or Phase 6 migration.

## Local evidence

The Complaints Playwright suite used synthetic responses. The mobile test
in core/tests_browser/complaint_create_mobile.spec.js checks 23/11/2026 and
01/12/2026, return-reason focus, verification, linked repeat creation and
unlinking at 320 px. The screenshot is emitted as verify-complaint.png under
the test output directory. Reporting checks cover the activity chart and
filter selections. The Django workflow tests separately exercise role checks,
retries, assignments, migration and mocked reminder delivery.

This evidence excludes standalone browser end-to-end acceptance, real Telegram
clients and production providers. See the [routing guide](../../runbooks/complaints-team-routing.md)
and [worker setup](../../runbooks/complaints-browser-publications.md).
