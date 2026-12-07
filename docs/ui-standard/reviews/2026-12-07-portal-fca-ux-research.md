# Portal FCA interaction research - 07/12/2026

The correction should reuse Portal's filter sheet, compact form sections,
search suggestions, row pencils and Orders paper preview. The user's latest
direction supersedes the earlier FCA review's mobile fact cards and expanded
collection forms. This note records primary-source guidance and its application;
it is not browser acceptance or a new design-system adoption.

## Source inspected

The [component index](../component-index.md), [UI standard](../README.md),
[ADR 0085](../../adr/0085-portal-fca-planning.md),
[FCA runbook](../../runbooks/portal-fca.md),
[editor](../../../portal_fca/templates/portal_fca/editor.html),
[FCA JavaScript](../../../core/static/miniapp/portal_fca.js) and
[FCA styles](../../../core/static/miniapp/portal_fca.css) were read. The source
at the start of this correction rendered every officer checkbox, gave suggestions and selected rows
similar borders, left all collection inputs expanded, and substituted report
cards for the table below 600px. The Portal page already contains the
`history-filter-sheet` with Clear/Apply controls and pencil actions.

## Bounded recommendations

### Date filtering

Reuse the existing Portal filter-card/sheet interaction: one Filters trigger and
a concise current-date summary on the list. Put date entry and its calendar
button together inside that filter surface. Use its existing Apply and Clear
actions; avoid a second permanently visible Show/Today/All dates toolbar.
Keep Nairobi today as the initial state and make the cleared state visibly mean
all dates. This is a product-specific application of the Ministry of Justice's
guidance to offer only needed filters, apply them together, and expose removable
active filters. Its component is marked "To be reviewed", so use the guidance
alongside the existing Portal pattern rather than copying its implementation.
[MOJ filter](https://design-patterns.service.justice.gov.uk/components/filter/).

Visible dates remain `dd/mm/yyyy`; native picker and payload values remain ISO.
The repository instruction owns that format decision.

### Section hierarchy

Use short, consistent headings above the related controls: Plan details,
Visiting officers and FCA copy, followed by the existing Appraisal/Collections
tabs. Within a tab, distinguish Find a case from Added cases with a count.
Use existing compact spacing, a subtle divider and stronger section text rather
than enlarging every field or nesting many cards. GOV.UK recommends consistent
heading levels for structure and fieldsets with descriptive legends for related
inputs. The exact section labels and density are this repository's decision.
[GOV.UK headings](https://design-system.service.gov.uk/styles/headings/),
[GOV.UK fieldset](https://design-system.service.gov.uk/components/fieldset/).

### More than 100 visiting officers

Replace the permanently expanded roster with a labelled Search officers input,
a bounded results area with explicit Add buttons, and the currently selected
officers as compact removable rows or chips. Searching must leave existing
selections intact; already selected officers must not be added twice. Keep the
creator's current default selection. Native search, buttons and labels fit the
existing case-search implementation and avoid a new widget dependency.

USWDS identifies long lists and limited space as reasons to support typed
selection, but also documents current assistive-technology concerns in its
combobox. Its example is not a ready-made multiselect. WAI's combobox pattern
describes accepting one suggestion at a time, including a recipient-list example;
if a true popup combobox is introduced, implement its complete keyboard and
expanded/active-option semantics. A plain search with separately focusable Add
buttons should retain native semantics instead of claiming incomplete
combobox/listbox roles.
[USWDS combo box](https://designsystem.digital.gov/components/combo-box/),
[WAI combobox pattern](https://www.w3.org/WAI/ARIA/apg/patterns/combobox/).

### Search results and selected cases

Show a visibly titled Search results area immediately under the input. Use
light suggestion rows with an Add action; label the separate persistent list
Added cases and display its count. A check/Added label can identify an existing
selection, while an explicit X button removes the selected row. Show a clear X
inside the search control to clear the query and its suggestions without
removing selected cases. Do not rely on colour alone to distinguish these states.
The Home Office guidance supports keyboard access, visible field labels and
non-colour meaning in search interfaces; the exact two-list composition follows
the user's request.
[Home Office search pattern](https://design.homeoffice.gov.uk/design-system/patterns/help-users-to/search-for-something).

Give icon buttons contextual accessible names such as Clear case search,
Remove [customer] and Edit collection for [customer]. Retain visible focus and
the existing icon-button hit area. W3C specifies at least 24 by 24 CSS pixels
unless a defined spacing or other exception applies; a small drawn icon does
not require a small clickable button.
[W3C target size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html).

### Spreadsheet preview

Retain the same tabular report on mobile and desktop, using the existing Orders
paper surface and its own horizontal scroll container. Remove the mobile-only
fact-card conversion; retain column headings, row alignment and readable amounts.
The surrounding heading and preview actions must still fit the viewport.
GOV.UK recommends tables for comparing rows and columns. W3C explicitly permits
two-dimensional data tables in their own scrollable container while surrounding
content reflows. This supports the requested spreadsheet presentation; it does
not exempt the entire sheet from responsive behaviour.
[GOV.UK table](https://design-system.service.gov.uk/components/table/),
[W3C reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html).

### Manual collection entry and after-visit fields

The manual customer form should ask for name, ID Number, contact, location,
balance and target, using current optionality rules. Remove branch/group as
routine customer-entry questions. GOV.UK recommends asking only for information
needed and making carried-forward answers reusable. Derive internal scope from
an authoritative Portal context when it is unambiguous; this UX recommendation
does not make a guessed scope valid.
[GOV.UK question pages](https://design-system.service.gov.uk/patterns/question-pages/).

For Planned visits, omit Reported collected and Comments from entry; reveal them
when After-visit report is selected. That choice describes which reporting facts
to enter and does not record a visit. Retain previously entered after-visit values
when switching the UI mode, and test the planned-copy projection separately so
hidden facts cannot unexpectedly leak into a plan. GOV.UK supports revealing a
related question only when its controlling answer makes it relevant. The FCA
copy choice supplies the explicit condition here.
[GOV.UK conditional questions](https://design-system.service.gov.uk/components/radios/#conditionally-revealing-a-related-question).

After adding a collection entry, show its customer and relevant entered amounts
in a compact summary row with a pencil and X. Open the populated form only for
add/edit, with Save and Cancel; Cancel preserves the existing saved row. Avoid
keeping a complete form open for every customer. GOV.UK summary lists support
contextual per-row actions and preserving entered answers when returning to edit.
[GOV.UK summary list](https://design-system.service.gov.uk/components/summary-list/).

## Authorization boundary and verification

ADR 0085 requires captured and current scope checks and explicitly denies access
based on FCA participant membership alone. Removing visible branch/group controls
must retain those checks. A server-derived scope must come from the actor's
current authorized Portal context, not the first client option, another team's
row or a caller-supplied hidden value. If the context has several equally valid
scopes, fail with actionable feedback instead of silently assigning one. Team
compatibility and every selected case's access remain server-validated.
[ADR 0085](../../adr/0085-portal-fca-planning.md).

Acceptance needs native Portal journeys at 320px, 390px and desktop: filter
apply/clear; explicit `23/11/2026` and `04/12/2026` dates; a 100+ officer fixture;
query clearing versus selected-row removal; tab state retention; collection
save/cancel/reopen; planned/after-visit switches without data loss; and horizontal
table scrolling without page overflow. Keyboard checks must cover all icon
actions and focus after removal/edit. API tests must separately cover absent,
forged, revoked and ambiguous scope, plus duplicate submissions and unchanged
latest-copy download rules. Screenshots alone do not establish these behaviours.

This research changes no implementation, grants or production data. It does not
verify a physical Telegram handset or certify the eventual corrected interface.
