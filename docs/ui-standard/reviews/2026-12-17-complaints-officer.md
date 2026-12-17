# Complaints officer view ? 17/12/2026

Telegram Complaints uses existing queue cards, activity rows, evidence viewer, status icons and table layout controls. No standalone browser design changes or Phase 6 migration.

Run the Playwright complaint_create_mobile and complaint_comments specs with one worker and a 90 second test timeout. The synthetic Telegram shell exercises customer draft restoration, queue filters, comments, verification and return navigation. Inspect verify-complaint.png for separation of the HB action from the verification question. Inspect saved-pending-320.png for attachment actions and the preserved comment draft during publication refresh. The portrait test uses AG Grid at 320, 360, 390 and 430 pixels and rotates to landscape to check the frozen range.

Local browser evidence covers simulated responses. Physical Telegram devices, live Google access and production latency remain outside these checks.
