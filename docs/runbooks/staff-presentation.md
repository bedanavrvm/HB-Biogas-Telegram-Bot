# Staff names and monetary presentation

Customer and staff names use UPPERCASE across Portal, Complaints, TAT and
Origination. Use `core.services.presentation.display_name` in presentation
payloads, normal Sheet projections and new documents, or
`MiniAppUtils.displayName` in client-only displays. This preserves apostrophes
and hyphens: `Jane Ndun'Gu` displays as `JANE NDUN'GU`.

Money remains Decimal in validation, calculations and Django fields. Use
`display_money` or `MiniAppUtils.formatMoney` for display. Whole amounts have no
decimal part; fractional amounts retain significant digits: `1000.00` becomes
`1,000`, `1000.50` becomes `1,000.5`, and `1000.01` becomes `1,000.01`.
Blank stays blank, distinct from zero. The JavaScript formatter handles decimal
strings directly; converting them through Number can lose significant digits.
Editable financial inputs retain machine-readable values.

New Excel money cells retain numeric values. Use `money_number_format` for the
cell and its calculated total, so fractional amounts remain visible. FCA HTML,
PDF and Excel share the report context; formatting leaves the captured report,
its hash and workflow revision unchanged.

Existing imported source rows, audit snapshots, entered Origination payloads,
signing snapshots and retained document bytes keep their original values.
Normal subsequent Sheet publication presents uppercase names; this change does
not issue a historical bulk rewrite or change existing Sheet rounding policies.
Existing permissions, customer matching, identifiers, visits and financial
records keep their owning workflow rules.

Names and amounts reuse existing controls. This is a presentation convention,
with no schema, permission, dependency or infrastructure change. Release and
validation evidence is in the
[source-bound review](../ui-standard/reviews/2026-12-09-staff-presentation.md).
