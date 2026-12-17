# Sheet recovery diagnostics · 17/12/2026

Portal and Complaints reuse the existing App status disclosure and refresh button.
The optional Sheets disclosure shows queue age while collapsed and shared call
counts and Nairobi timestamps when expanded. Server-side operations permissions
control the payload. No new retry permission or change to the selection controls.

Chromium Playwright component check at 360 × 640 used the actual recovery script,
base and recovery styles, synthetic status and one waiting item for each variant.
Checked opening the disclosure, dates 23/11/2026 and 01/12/2026, viewport fit
and refresh. Screenshots were reviewed locally under test-results.
Full Telegram and live Google acceptance remain outstanding.
The two template changes bump the asset version only. No Phase 6 migration.
