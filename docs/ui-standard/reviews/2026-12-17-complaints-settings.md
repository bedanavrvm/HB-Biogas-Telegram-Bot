# Complaints settings and verification · 17/12/2026

The supplied compact Settings design uses the existing Complaints header buttons,
Lucide sprite, disclosure rows and shared layouts, recovery and email components.
No Phase 6 migration or design baseline change.

Run Playwright against core/tests_browser/complaint_create_mobile.spec.js and
core/tests_browser/report_email_settings.spec.js. The synthetic IT fixture
uses the Mini App template with mocked data at 320, 390 and 768 px. Inspect
roster.png for the Settings header, team controls and branch badges. At 320 px
inspect Layouts.png, Reports.png and Recovery.png for the shared panels.
The checks cover branch saving, reminder preview and send, restricted officer
access, one active section, returning to the prior view and report drafts.
Report auto-loading is opt-in for the Complaints tab. Other callers retain
their existing load button.

The verification scenario separates the pending action hint from the final
close button. Server tests cover the role checks and mock Telegram delivery.
This review does not establish physical Telegram or production acceptance.
