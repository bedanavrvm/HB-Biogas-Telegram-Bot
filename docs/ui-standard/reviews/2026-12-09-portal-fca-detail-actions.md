# FCA detail actions, queue typography and rescheduled dates

## User guide and scoped implementation

The user supplied the compact FCA status/actions card as the layout guide.
`portal_fca/templates/portal_fca/editor.html` now groups status and the existing
FCA reference/preparer above paired Log visits and Mark FCA complete controls.
Portal semantic colours, icons, button shapes and the existing shell are reused.
Completion stays server-owned, scoped and confirmation-bound; Planned plans
cannot be completed, readers cannot write, and completed plans remain frozen.
The illustrative Reopen toggle is not a new workflow feature. Day-ended plans
retain their late-update notice and completed plans retain completing attribution.

The old queue title used 16px/500 instead of the base Portal card's 15px/700.
FCA titles now match the shared font family, size, weight and line height, with
metadata using the Portal meta token and weight. The workbook preview retains
its separately scoped supplied-template paper typography. No shared font policy
or workbook layout changes.

The shared `.status` banner has a growing flex basis, including 100% on mobile.
A real-shell screenshot exposed that rule stretching the new card to 495px high.
The FCA pill now explicitly uses a content-sized flex basis; a height regression
was observed failing before the scoped correction and passes afterwards. The
reference stays readable beside it, and both actions retain 44px touch targets.

Rescheduled FCA appraisal rows append the native event's valid `next_visit_date`
after the original comment, for example `Rescheduled: 01-Jun-2027`. Preview,
Excel and PDF consume that same report projection. A later farmer date cannot
replace the saved event date; absent/invalid dates leave the comment unchanged.
Repeated projection does not accumulate suffixes. Completed snapshots are not
rewritten and no visit/case state is advanced.

## Evidence and handoff

- 23 focused real-shell browser checks pass at 320/390/1280px in both themes.
  They cover paired actions, compact height, readable references, inherited
  typography, long preparer names and Planned/Closed/Completed/reader states.
- All three native port-8002 journeys pass, including completion cancellation,
  completion freeze, scoped reader access and Excel/PDF downloads. A read-only
  native visual check on the final CSS passes at 320/390px.
- 54 FCA/navigation backend tests ran: 51 passed, three PostgreSQL-only skips.
  New checks verify appended date order, empty/invalid dates, date boundaries,
  no suffix for other outcomes, event-vs-current-case precedence, and actual
  HTML, Excel cells and extracted PDF text.
- [320px light detail](../../../test-results/fca-detail-actions/detail-320-light.png),
  [390px dark detail](../../../test-results/fca-detail-actions/detail-390-dark.png),
  [native 390px detail](../../../test-results/fca-detail-actions/native-detail-390.png).

Shared changes are shell asset versions and the UI source ratchet; FCA owns the
template, styles, module and report projection. JavaScript syntax, Django checks,
UI ratchet, staged privacy and whitespace checks pass. No candidate tokens,
baseline changes or Phase 6 migration. No schema, configuration, dependency,
permission, provider or production-service change. No deployment. Rollback is
a code revert; no data reversal. Physical Telegram and dedicated PostgreSQL
verification remain unperformed. The unrelated credit-email draft is excluded.
