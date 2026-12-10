# Uppercase names and precise money display - 09/12/2026

The user approved uppercase names across the four Mini Apps, previews/new
exports and normal Sheet projections, plus money without trailing fractional
zeros. Examples: `Jane Ndun'Gu` becomes `JANE NDUN'GU`; `1000.00` becomes `1,000`;
`1000.50` becomes `1,000.5`. Existing source/audit values and retained signed
documents are preserved. The [formatting contract](../../runbooks/staff-presentation.md)
owns the rules.

## Existing patterns and scope

Existing identity text, numeric cells, inputs and report tables are reused.
Shared Python and MiniAppUtils formatters feed explicit name/money callers;
there is no generic JSON or DOM rewrite, stylesheet migration or new token.
Utility cache versions advance in all consuming shells. Cache-only template
edits are nonvisual source-ratchet exceptions. Phase 6 remains on hold.

Portal performance and compact FCA actions are already released separately:
[order queue](2026-12-09-portal-order-performance.md),
[FCA actions](2026-12-09-portal-fca-detail-actions.md). This release preserves
their behavior and query bounds.

## Evidence

- Python and JavaScript examples cover apostrophes, Unicode, blanks, zero,
  negative amounts, fractional precision and decimal strings larger than the
  JavaScript safe integer limit.
- Native Django checks cover Portal cards/projections, Complaints creation and
  customer suggestions, TAT summary/Sheet presentation, Origination identity
  summaries, FCA outcomes/permissions/retries and scoped order reads.
- FCA preview, Excel and PDF checks compare the same names and numeric values,
  preserve leading-zero IDs and prove the original report is unchanged. Payment
  workbook totals retain their formula and use the total's actual precision;
  curated report exports use numeric money cells.
- The native Portal shell on port 8002 verifies uppercase queue names, manual
  collection entry, exact displayed amounts, preview/save and the compact
  lifecycle card. Fixed FCA dates cross `31-May-2027` to `01-Jun-2027`.
  Screenshots: [390px FCA](../../../test-results/presentation-native/fca-390.png),
  [1280px FCA](../../../test-results/presentation-native/fca-1280.png),
  [collection values](../../../test-results/presentation-native/collection-390.png).
- The native review uses a serial local SQLite server; a threaded attempt hit
  diagnostic/audit write contention. This establishes local UI behavior, not
  PostgreSQL concurrency or production latency.

Final candidate: 92 focused backend tests pass. The native formatting journey
and the authenticated Order Details/cancellation journey each pass on port
8002. Of 113 fixture browser checks, 112 pass together; the remaining check hit
ENOSPC while saving a screenshot and passes on its targeted retry. Four
optional-ID photo checks are excluded after reproducing their missing-element
failure with the unchanged HEAD client. Shared Node checks, Ruff, JS syntax,
Django checks, migration drift, architecture boundaries, the 224-route write
inventory, UI source ratchet and the 64-file staged privacy audit pass.

The unchanged dependency-parity checker reports an unmapped local `scripts`
import. Main already has failed artifact/UI-capture, browser-client review and
production-shaped PostgreSQL jobs at
[88d3f0c0](https://github.com/bedanavrvm/HB-Biogas-Telegram-Bot/actions/runs/48328443602).
This release does not certify those full suites. Dedicated local PostgreSQL
credentials and physical Telegram checks remain unavailable. The order-list
regression retains 30 warmed queries and one serialized order with 60 extra
off-page orders; local warmed reads are approximately 22-25ms, not a production
latency promise. Existing retained finance workbooks are not regenerated.

## Shared-code handoff and rollback

Shared changes are `core.services.presentation`, the Django presentation
filters, MiniAppUtils and shell asset versions; explicit serializers and
projections in Portal, Complaints, TAT and Origination; new document renderers;
the UI registry and regression fixtures. Portal/FCA owns the release.

No migration, production data rewrite, provider call or deployment is required.
Reverting the commit restores prior presentation. New Portal/Complaints names
entered while the convention is active remain uppercase; existing audit and
retained files remain intact. The pre-existing uncommitted FCA visit-timestamp
work and credit-email research note are excluded from this release.
