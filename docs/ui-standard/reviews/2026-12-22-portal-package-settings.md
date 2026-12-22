# Portal payment packages

Portal Settings reuses the existing settings card, expandable summary, form grid, action row and shared loading state. Global editors can create or update one package at a time. The product options on visits and payment reviews submit the version displayed.

Playwright used the Portal shell fixture and production template at 360 px. The initial phone screenshot stacked all prices. The revised grid pairs supplier and financing amounts, keeps names full width and displays instalments in three columns. The test opens the panel, changes a price, adds another period, saves with a blank 12-month value and opens the new package form. Reproduce with portal_packages.spec.js and inspect packages.png in the test output.

Local synthetic API responses only. No Phase 6 migration or baseline changes.
