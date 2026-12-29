# Portal FCA officer and manager controls

Reuses the Portal queue select, existing FCA sheet, tab and action buttons,
inline status messages, Teams field grid and existing document sign-off row.
The shell changes only refresh asset versions. No new design system or token.

Local evidence uses synthetic customers. The Playwright FCA queue suite covers
light and dark views at 320, 390 and 1280 pixels, collection selection and
validation, paired visit and completion controls and the optional approval
button. The Django live-server timestamp journey renders the Portal shell
at 390 and 1280 pixels and checks authenticated Excel and PDF downloads.
Review images include collection-edit-390.png and late-entry-390.png under
test-results. Device Telegram dialogs, production data and external Sheets
delivery are outside these checks.
