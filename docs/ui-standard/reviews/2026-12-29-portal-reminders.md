# Portal settings and reminders

Reuses Portal settings cards, disclosure controls, action buttons, inline help, Lucide icons and segmented navigation. Hidden sections retain their existing permissions. Personal choices remain independent of administrative routes. The new launcher resolves a case UUID through the existing Portal case history route.

## Local evidence

Run Playwright on core/tests_browser/portal_alerts.spec.js and core/tests_browser/portal_packages.spec.js. The synthetic Portal shell uses the real Settings markup and CSS. At 320px the IT view shows two rows of four controls, with one active panel and no horizontal overflow. The Teams and Reminders captures are teams.png and alerts.png. The officer view excludes reminder administration. The tests exercise editing, switching tabs, saving, previewing, confirming and keeping the existing payment package editor operational.

All sends use synthetic responses. These checks do not claim device acceptance or a Design Lab migration.
