# Complaints Data Overview review, 21/12/2026

The Telegram shell reuses the existing team switcher, segmented buttons, metric
cards, chart help, carousel, list, filter dialog and register. The three sections
group operations, performance and insights. Ranked buttons allow full category
labels, percentages and case counts. Branch cells expose the selected measure
and branch by accessible name. HB reporting omits this matrix.
Current position shows Closed as a green bar and a single selectable option.
The mobile regression checks its register query and excludes it from both active series.

Run the synthetic fixture in core/tests_browser/complaint_reporting.spec.js
with Playwright. The fixture loads the real shell and local chart assets with
stubbed Telegram and report responses. Inspect report-320-light.png, the dark
counterpart, category-time-320.png and dots.png in the Playwright output.
The checks exercise six viewport widths, chart grouping, drill selection, team
switches and date-axis scaling. A single observation on 23/09/2026 must have
only that tick. See COMPLAINTS_SETUP.md for counting and eligibility rules.

Local review only. No human design sign-off, Phase 6 adoption or live delivery.
