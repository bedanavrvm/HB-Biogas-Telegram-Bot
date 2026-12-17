# Complaint routing and timing review, 17/12/2026

The Telegram Mini App reuses the complaint form grid, team settings, filter
sheet, action summary and report carousel. No standalone client changes or
Phase 6 migration.

Run the Playwright complaint_create_mobile and complaint_reporting specs
with one worker. The synthetic manager.png at 320px shows the officer picker
beside Branch. The selection uses the existing native dropdown for long names.
The repeat scenario checks cancellation and confirmation of unlinking while
preserving the description, and shows the returned reason and Nairobi date.
The creation scenario compares the two visible single-photo toolbar widths.
The IT settings scenarios exercise a change from five to seven days.

The dots.png capture at 320px shows Resolution Time and On Time within a
single row of equal cards. The test toggles from median to individual cases,
checks the 23/09/2026 label and a 12-minute duration, and restores the median.
The chart selector supports cases whose dots coincide.

Local browser tests use simulated Telegram and API responses. They do not
establish physical device or provider delivery acceptance.
