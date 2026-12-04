# Complaints filters, map preview and Settings - 04/12/2026

The user's approved plan retains the existing Complaint shell, paired fields,
filter sheets, table layout editor, recovery controls, report delivery editor and
Leaflet assets. This is a bounded extension, not a Design Lab migration or an
approved baseline replacement. No roles, browser admissions, release switches,
production records or external Sheet/Drive data are changed.

## Behavior and interfaces

- Queue and Data Overview accept county plus reported-date/day, month, quarter,
  year and custom ranges. Reports retain their date basis. API dates are ISO;
  staff controls and displayed complete dates use dd/mm/yyyy. Calendar ranges
  use Nairobi midnight boundaries. County filtering prefers canonical location
  references and falls back to historical text. All Counties includes missing
  values; Not Recorded explicitly selects missing data. Filters apply before
  counts, pagination, case navigation, charts and filtered Excel publication.
- Data Overview retains its JBL/HB selector and Download Excel control. Filtered
  and all exports remain within the selected reporting cohort and existing
  reporting/export authority. The extra queue and Workspace tools HB export
  entry points are removed; existing authorized API compatibility remains.
- The selected Master Data customer response adds a validated coordinate pair
  separately from biodata. Suggestions do not disclose coordinates. Canonical
  numeric coordinates win over historical numeric text, then locally parsed
  map URLs. No geocoding, short-link resolution or Portal workflow grants.
- Create previews reuse Leaflet and the existing browser map. Captured pins
  survive later customer selection. Changing or clearing a Master Data selection
  replaces/removes only a Master Data pin. GPS and source survive server drafts;
  capture, source selection and restored drafts use the same validated save path.
  Map Location and Supporting Documents are explicitly optional; other existing
  intake requirements stay intact. Receiving-team badges say To JBL (green) or
  To HB (red), independently of reporting cohort.
- Telegram Settings is a dedicated shell view at /complaints/settings/, with
  Back, history/direct-entry handling and existing authorized category controls.
  Standalone Settings groups preferences, table layouts, recovery, report
  delivery and authorized legacy import. The two preference selects
  reuse the native select pattern already used by the queue, retaining legibility
  in dark Settings. No new card stack,
  authority, dependency or persistent model is introduced.

## Maps and reference adaptations

Use the configured CARTO key with the existing Voyager layer. Without a key,
use the standard OpenStreetMap endpoint with visible attribution and an origin
Referer; normal browser caching remains in effect. Only visible map tiles load.
See the [provider policy](https://operations.osmfoundation.org/policies/tiles/).
The standalone image CSP explicitly admits only the additional OSM tile host;
script/connect/frame policy and page no-referrer behavior remain unchanged.
A CARTO response containing an API-key watermark was observed during review,
so keyless CARTO is not used as the fallback. Tile errors retain an external pin
link and Retry without blocking creation. Automated tests substitute labelled
synthetic tiles and explicitly abort them for the failure path; they do not
bulk-fetch community tiles. Map facts already entered above the create preview
are omitted there, while the existing detail map retains its facts.

## Implementation files

- Shared behavior: core/services/complaint_cases.py, complaint_register.py and
  complaint_customer_lookup.py; Telegram/browser API adapters forward the same
  allowlisted filters and selection shape. core/api/views.py retains GPS draft
  fields; core/api/browser_urls.py adds the Settings shell route.
- Telegram: core/templates/complaint_cases/app.html and the existing
  core/static/miniapp/complaint_cases.js/.css.
- Standalone: browser/src/complaints-operations-workspace.tsx, settings, report
  filters/navigation, customer suggestions, existing map, destination badges and
  shared date/file controls. staff_auth/production.py admits the exact tile image
  origin without changing authentication or connect/script policy.
- Focused Django, draft, production-CSP and Playwright tests accompany the change;
  the source ratchet, component index and browser design record reference it.

## Evidence and limitations

- 91 focused PostgreSQL tests passed: customer directory authorization/ranking,
  canonical county and Nairobi boundaries, report/Excel filtering, creation,
  draft privacy/revisions/coordinate retention, plus a real native-session and
  signed-Telegram Playwright journey on isolated records. Logs:
  test-results/complaint-filters-final.log.
- 35 Playwright report/layout/settings checks passed across 320-1280 px, including
  team-specific downloads, filter cancel/reset, keyboard handling and retained
  settings editor state. Log: test-results/complaint-filters-playwright-final.log.
- The real-shell journey uses PostgreSQL password/MFA sessions for the standalone
  client and independent signed Telegram launch for its Mini App. It verifies
  source/manual pin precedence, clear, restored drafts, failed tiles, direct
  Settings entry, retained filters, fixed-format dates 23/11/2026 and 01/12/2026,
  and the actual HB Excel download. Server provider IO is blocked. Source:
  core/tests_browser/complaint_filters_maps.py and
  scripts/test_complaint_filters_maps.cjs. No test account is operational.
- Screenshots under test-results/complaint-filters-maps/ include Telegram create
  in both themes, date/county filters, Settings and an HB overview; standalone
  create maps, Settings in both sizes/themes, date/county filters and HB reports.
  These are actual shells with synthetic identities and map tiles, not design
  baselines or real-provider delivery acceptance.
- Five production asset/CSP checks and the final native Playwright rerun passed
  separately after the last UI adjustment.
- Node 22 production asset build and TypeScript checks passed. The UI source
  ratchet binds these sources to this record; Phase 6 remains on hold.
- Five pre-existing broad native-browser queue/recovery failures remain outside
  this change. The previous review records their unchanged-commit reproduction
  at 2091bce3; the broader run here encountered the same names. See
  test-results/complaint-filters-postgres.log and the preceding reporting-team
  review. No production deployment, production import, live Sheet write or
  real-user browser admission was performed.
