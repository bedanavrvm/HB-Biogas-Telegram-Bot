# FCA collections and Portal visit gallery

## Authorized behavior and existing patterns

The user approved saved-FCA editing for collection amounts, initially collapsed
internal comments, blue customer telephone links, horizontal swap arrows and a
single gallery toolbar with swipe navigation. Reuse Portal telephone links,
native details disclosures, icon buttons and the existing secure media viewer.
This is a bounded refinement of the supplied FCA and visit designs; no candidate
tokens, baseline changes or Phase 6 migration.

New FCA preparation hides Collected, including editing an unsaved preview.
Any saved, editable FCA exposes Collected after Edit FCA, even before its visit
date. Date-based report projection remains independent: future reports omit
collection outcomes. Completed/read-only plans remain locked. Comments collapse
when a customer editor opens and retain their value when closed. Both search
results and added appraisal/collection cards expose existing phone numbers as
blue telephone links. Collection facts still create no payment or ledger entry.

Selected photos and saved case documents share one bottom toolbar. Previous/next
traverse PDF pages and then adjacent files; backward traversal enters the previous
file at its last page. The second row holds file/page position and selected-photo
retake/remove actions. Zoom, fit, rotation, keyboard navigation, swipe and pinch
remain available. Zoomed swipes pan instead of changing files. Saved-file
navigation remains available during loading/error states, and authenticated
fetching, cancellation and object-URL cleanup remain in the existing boundary.

The shutter now requests one heavy impact synchronously before image encoding,
using the existing Telegram helper and vibration fallback. This strengthens the
existing pulse; it does not establish the cause of a physical-device failure.
Telegram does not acknowledge actual vibration, so physical Android acceptance
remains a separate check. No global haptic policy changes.

## Shared-code handoff

`secure_media_viewer.js` adds optional `onControlsReady(controls)` and
`startAtEnd` settings. Existing consumers keep their defaults. Portal uses the
hook to place counters/actions inside the existing toolbar, including asynchronously
rendered PDFs. Portal CSS and shell asset versions, the FCA template and UI source
ratchet change. Shared authorization, document processing, money rules, report
projections and leaderboard scoring are unchanged. No schema, dependency,
provider, production-service or deployment change; code rollback needs no data
reversal. The unrelated credit-email research draft is excluded.

## Verification

All 88 focused real-shell browser checks passed. The PDF-boundary and selected
gallery checks were rerun after adding backward last-page assertions and a
dark-theme fixture. All three native port-8002 journeys passed with signed
synthetic identities and real Django authorization, saves, row persistence,
report previews and Excel/PDF responses. Native collection entry verifies that
an unsaved plan hides Collected and a saved future-dated edit exposes it while
retaining internal comments. No remote provider is used.

Reviewed local screenshots:

- [320px dark gallery](../../../test-results/fca-collections-gallery/gallery-320-dark.png).
- [390px light gallery](../../../test-results/fca-collections-gallery/gallery-390-light.png).
- [320px PDF toolbar](../../../test-results/fca-collections-gallery/pdf-gallery-320.png).
- [320px dark collection editor](../../../test-results/fca-collections-gallery/collection-320-dark.png).
- [390px light collection editor](../../../test-results/fca-collections-gallery/collection-390-light.png).

Focused FCA/navigation backend checks: 52 ran, 49 passed, three PostgreSQL-only
checks skipped. The broader 102-test run found one unrelated existing failure:
`PortalAccessHardeningTests.test_multi_role_policy_change_is_one_atomic_request`
expects a capability set without `portal.origination.signing.staff`. The same
assertion fails on the clean main checkout at 2dcd10c4; it is not changed here.
One intermediate runner omitted Django's `test` argv marker and hit the access-
grant fixture guard; the corrected focused runner passed. Initial browser runs
also encountered system-drive exhaustion and slow temporary-volume teardown;
final runs used E: for temporary files and passed without weakening timeouts.

JavaScript syntax (188 files), UI source ratchet and whitespace checks pass.
Physical vibration cannot be certified by a mocked Telegram API or Playwright.
Independent PostgreSQL checks remain unverified; no dedicated local credentials
are configured. No production or deployment acceptance is claimed.
