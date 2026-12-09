# One FCA through completion and the JBL visit footer

The user's 08-Dec-2026 correction supersedes the FCA copy selector: officers plan
once, native visit logs fill that same FCA and the officer explicitly completes
it. The user confirmed that date-closed FCAs accept late logs and added cases
until completion. FCA month-name dates and the supplied workbook remain in force.

## Source and interaction

The existing three-card editor, case tabs, searchable officers, pencil controls,
clearable searches and paper preview remain. Copy-mode controls/styles are removed.
Date determines available collection-result inputs. Queue cards add the lifecycle
status below their officer/Hub heading. Opening an FCA shows current native results
and completion controls. Day-ended reports explain that late updates are allowed;
completed reports show completing officer and become read-only. Shared Portal
confirmation explains the lock and that missing logs stay missing.

JBL selection occupies the card's bottom-left footer, with unit/date facts beside
it. A scoped margin override defeats shared checkbox auto-centering. Deposit-held
checkboxes remain disabled; click isolation and cross-page selection still work.

Telegram's native MainButton previously hid the HTML visit action using
visibility:hidden while retaining its footer height/padding/background. The
JBL-only footer now collapses when its sole button is native. Clipping retains
the button's layout rectangle so the shared resolver and callback remain bound.
The ordinary browser fallback still shows the HTML button. Other workflow footers
and shared helpers are unchanged. No candidate tokens or Phase 6 migration.

## Evidence and limits

Three native-shell Playwright journeys pass with synthetic signed identities on
loopback 8002. They cover no copy selector, date-driven collection inputs, retained
forms, filenames, late-editable Closed state, completion/cancellation, final locks,
Operations denial, bottom-left selection and native/fallback visit actions. Native
footer/scroll bounds are checked at 320px, 390px and 1280px. The native callback
still validates the form without dispatching an invalid visit. Synthetic County
is outside the location catalogue: this is not successful visit submission or
physical Telegram acceptance.

Visually inspected ignored evidence:

- [Bottom-left selection](../../../test-results/fca-lifecycle/queue-selection-390.png).
- [Closed, awaiting completion](../../../test-results/fca-lifecycle/closed-awaiting-completion.png).
- [Completed FCA](../../../test-results/fca-lifecycle/completed-320.png).
- [Native visit footer, mobile](../../../test-results/fca-lifecycle/native-visit-footer-390.png).
- [Native visit footer, desktop](../../../test-results/fca-lifecycle/native-visit-footer-1280.png).

The 101-test FCA/navigation/capability/channel regression has 97 passes, three
PostgreSQL worker skips and the existing unrelated capability-policy failure in
KNOWN_GAPS. Tests cover Nairobi midnight boundaries, late dated logs, added JBL
office leads, the actual native visit service filling preview without regeneration,
live download invalidation, scoped/review-bound completion, retries,
frozen reports, missing visits, privacy and money. Concurrent completion is in the
PostgreSQL worker tests; local credentials remain unavailable. Physical Telegram
keyboard/camera/download and full-suite/Ruff evidence remain unclaimed.

## Shared-code handoff and release

Shared changes are the Portal FCA API, Portal visit-footer CSS, queue card/page
templates, shell asset versions, write inventory, database catalogue and UI
registry. AGENTS records the clarified FCA lifecycle. All are scoped to Portal;
no role/grant/dependency/configuration or provider service changes. Source hashes
are appended without changing legacy baselines or migration_authorized:false.

Migration 0005 adds nullable completion actor/time. Pause FCA writes through
migration/worker cutover because old workers do not enforce completion locks.
Back up completion metadata before reversal with
`.venv/Scripts/python.exe manage.py migrate portal_fca 0004`.
Reversal removes the edit lock, retaining plans/numbers/native visits/audit.
No production migration, main merge/push or deployment occurred.
