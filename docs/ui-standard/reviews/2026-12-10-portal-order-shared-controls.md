# Order shared controls correction - 10/12/2026

The user identified a misplaced search glyph and oversized signed-copy controls
against the dividing line. The previous Order-specific rules duplicated an
existing component. This correction restores the existing implementation.

## Existing sources reused

- `core/templates/portal/partials/queue_tools.html`: Visit/Credit queue search,
  adjacent filter, funnel glyph, clear button hook and applied-filter count.
- `core/templates/portal/portal.html`: Invoice search/filter uses that same
  `portal-queue-tools` / `portal-queue-tools-primary` structure.
- `core/static/miniapp/components.css`: `miniapp-compact-icon` and its shared
  glyph token, already used by Portal email-report settings through
  `core/static/miniapp/report_email_settings.js`.

Orders now uses those search/filter classes and clear-button hook, with an
applied-filter badge. The duplicated input, search glyph, clear button and
filter styling has been removed. Its status choices and state remain unchanged.
Signed-copy preview/open/replacement reuse the existing compact icon control.
One shared signed-row rule restores vertical padding; another prevents the
older finance SVG rule overriding the compact glyph token. Both order detail
and payment document history use that shared row.

## Reproduction and evidence

The native port-8002 check was run before the fix and failed on the reported
symptoms: search glyph 8px above input centre at 320/390/1280px; signed-copy
glyphs 20px; only 0–1px clearance from the row borders.

After the fix, `requisitions.tests_repairs.OrderRepairBrowserTests` measures
Orders, Visit and Credit controls in the actual authenticated Portal shell.
All three have zero search-centre offset, 16px search glyphs, 44px inputs and
44px filter buttons. Signed-copy glyphs are 16px, touch targets remain 44px,
and clearance is 7px above / 6px below, including the one-pixel top border.
The regression asserts the centring, size, clearance and symmetry directly.

Inspected, ignored native artifacts under `test-results/order-repairs-native/`:
`shared-controls.json`, `signed-copy-spacing.json`, `shared-controls-batches-390.png`,
`shared-controls-jbl-390.png`, `shared-controls-credit-390.png` and
`signed-controls-390.png`. Existing mobile/desktop, light/dark, filter, preview,
download, cancellation and signed-scan failure/retry journeys are retained.

Thirteen focused browser checks pass, including the shared signed-copy row at
320/360/390/430/768/1280px in both themes. Its fixture now renders payment history,
the actual current owner of those actions; Order History links to Order Details.
The existing formatting dependency is loaded, matching the real shell.

Resume verification on 10/12/2026 repeated all 13 focused browser checks and
both native Django browser journeys successfully. JavaScript syntax passes for
192 first-party files; the UI source ratchet and diff whitespace checks pass.
Current native screenshots and measured control geometry were inspected again.

## Handoff and limits

### Font consistency follow-up

The Order-specific `font-family: Inter` rule was still overriding the Portal
theme's Plus Jakarta Sans stack on both the queue and detail page. That one
override is removed; the existing shared font and fallback policy now applies
to order headings, search input, cards and client names. No font dependency or
navigation/transition rule changes. The CSS cache version is refreshed.

Three focused Playwright checks first failed with Inter versus Plus Jakarta
Sans, then passed at 320/390/1280px in both theme states. The native authenticated
order journey additionally checks computed font inheritance on the actual queue
and detail route, retaining the existing functional and responsive checks.
Its `typography.json` and refreshed screenshots are under the same ignored
`test-results/order-repairs-native/` artifact directory.

Shared changes are Portal template markup, signed-copy renderer/CSS, cache
versions and the UI review registry. No new component, dependency, database,
permission, workflow or financial behavior is introduced. Phase 6 and approved
baselines are unchanged. Rollback is a code/static-asset revert; stored data
and retained files are unaffected. Physical Telegram remains unverified; no
deployment or external-provider command is included. The deferred credit-email
research note remains outside this change.
