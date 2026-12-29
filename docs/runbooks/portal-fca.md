# Portal FCA: planning, visits and completion

Names and monetary values follow the shared
[staff presentation contract](staff-presentation.md) in preview and new exports.

## Prepare once

The FCA page starts with all accessible dates and no date filter. Filters contains
one date control; Apply selects a date and Clear/removing its chip returns to all
dates. New FCA remains right aligned in the sticky heading. All/Ongoing/Closed
tabs filter authorized plans before pagination and reset to the first page.
All includes future Planned FCAs; its count respects the selected date scope.
Cards show reference, date and status above FCA - selected officers - Hub,
then section counts, generated time and Open below a divider. Closed by date
uses a different icon from an FCA explicitly marked Complete.
FCA dates use `25-May-2026`; timestamps append Nairobi `HH:mm`. API/storage and
hidden native calendar values remain ISO.

In JBL Visit Queue, use the bottom-left card checkbox, including across pages,
then Prepare FCA. Deposit-pending cases remain disabled. Alternatively choose
New FCA. Its visit date defaults to Nairobi today. Select one to ten officers
through searchable chips; searches show at most 20 matches and never the full
roster. Every officer must already have complete Portal FCA scope for every row.

Appraisal and Collections have separate search and added-case lists. Type at least
two characters of a name, ID or phone; X clears search without removing added
cases. Row X removes a case. Duplicate cases on another FCA for the date produce
a warning without disclosing private teams or references. Preview, review and
Save FCA. There is no copy-mode selector or second after-visit form to prepare.

## Find a visit

Choose a visit under Needs your action to open its visit form. A deposit hold
or a case that left the queue cannot be opened this way. In JBL Visit Queue
choose an FCA, or choose Log visits on its preview. The queue shows matching
appraisal cases still awaiting visits. Expand All FCA customers for the full
list, including collections and cases that have left the queue. Select All FCAs
to clear the filter.

In Settings > Teams, IT can change the EcoConserve default county or choose
Off and select Save county. The starting default is Nakuru. This only fills
missing counties at intake and does not reassign existing cases.

## Planned, Ongoing and Closed

Status is derived at read time in Africa/Nairobi, without a scheduler or state
mutation:

- Planned: the specified visit date is in the future.
- Ongoing: it is the specified visit date.
- Closed: that day has ended, or an officer explicitly marked the FCA complete.

Closed by date does not assert that visits happened. Late logs, collection
results and additional cases remain allowed until explicit completion. The
workspace distinguishes day-ended/awaiting completion from a finalized report.

## During visits and late entry

Log visits through the existing JBL Visit Queue form. The same FCA reads those
dated native events when opened or downloaded; no regeneration or copy switch
is needed. Its UUID, short number and selected cases remain the same.
A physical visit belongs to its actual date, including late entry. Outcome-only
records such as Rescheduled belong to the Nairobi action date. Missing logs say
No visit logged. If an event is missing, an exact match on the JBL visit
date supplies the recorded outcome without inventing a log timestamp.
Visits on another date are identified separately. The current case position
appears alongside the day-specific outcome. Open saved previews refresh on
return and every 30 seconds while visible until completion.
Comments never become approval, credit decisions or visits.
The Actual visit date cell also shows `Logged: HH:mm` from the captured visit
event, in Africa/Nairobi. If entry occurred on another day, it shows the full
log date, for example `31-May-2026` followed by `Logged: 01-Jun-2026 00:10`.
This is the recording time; the actual visit date stays intact. Preview, Excel
and PDF use the same wrapped cell. Planned, unlogged and outcome-only rows have
no visit timestamp. Historical rows without a reliable captured timestamp retain
their date alone; completed reports use their frozen values.
For Rescheduled outcomes with a valid next visit date, the report appends
`Rescheduled: 25-May-2027` after the saved visit comment. The date belongs to that
event, not a later case edit, and appears in preview, Excel and PDF. Missing or
invalid historical dates leave the comment unchanged. Completed reports remain
frozen.

Edit FCA adds cases or changes collection facts without re-entering the plan.
Collected is hidden while preparing a new FCA. Save the plan, open it and choose
Edit FCA, then use the collection customer's pencil to enter collected amounts.
Any saved, editable FCA permits entry, including future-dated plans; their
reports omit collection outcomes until the visit date. Internal comments are
available during preparation and editing behind a collapsed disclosure. They
remain internal and do not appear in the supplied export form. Search results
and added customer cards include a telephone link when a number is available.
For a JBL lead not yet shared by HB, use the existing New JBL lead/first-visit
flow. Search for and add its resulting case to this same FCA. A logged case can
be added for that date after leaving the visit queue. This creates no alternative
intake route or deposit bypass for unlogged cases.

Before completion, appraisal outcomes are projected live onto captured customer,
County and team data. Current case scope is still checked. Completed reports
are frozen; later native case corrections retain their own history and never
silently rewrite the finalized FCA.

## Mark complete

Open the FCA, review its current report and select Mark FCA complete. The
card above the report pairs Log visits and Mark FCA complete beneath its
status and FCA reference/preparer. Planned FCAs have no completion action;
read-only and completed FCAs expose no write actions. The
confirmation explains that further FCA edits will be locked. Clients without
visit logs remain explicitly unlogged; completion never fabricates a visit or
advances case workflow. Completion is allowed on or after the visit date.

The server checks officer authority, complete case scope, plan revision and the
reviewed report hash, then locks the FCA/cases, captures the report and records
completing actor/time. A changed visit result requires reopening and review.
Retries cannot complete twice. The final Excel/PDF downloads use this retained
report and the same FCA number.

## Optional manager approval

A Portal Head of Rural opens a saved FCA and selects Approve FCA once.
The authenticated manager's name appears in Approved by on the preview,
Excel and PDF. The manager needs approval authority for every row, including
its original and current scope. No submission or separate approval queue is
required. Officers can preview, save, download and complete without approval.

Approval covers the plan. Changing the day, team or customer list clears it.
Routine visit updates preserve it. Completion freezes the report, so obtain
any desired approval before marking complete.

The creator and selected officers may edit/complete within their independent
Portal authority. Scoped Operations reads/downloads. Existing scoped Portal IT
and active Superuser technical overrides remain. Membership never grants case
access. Both captured and current scope are checked, including final downloads.

## Collections

When you select Add, search clears and the customer appears above the fields.
Add customer confirms the entry in the draft. Save FCA to keep it.

Choose an existing Portal case, or Add customer for someone absent from Portal.
Manual entries capture name, optional ID/phone/location/County and FCA-only
amounts. Missing identity is not invented. Scope comes from authorized cases or
one unambiguous scope shared by the team; no branch/group selector is shown.
When ambiguous, add an accessible existing case first.

Balance, Targeted and Collected accept optional non-negative Decimal KES amounts
with at most two decimal places. Collection outcome inputs appear on/after the
visit date. Use the pencil to record collected amounts/internal comments and
save the row; Cancel retains prior values. Fields collapse after saving.
These facts never create a customer case or update balances, payments or ledgers.
Collection comments remain internal; the supplied form has no comments column.

## Form and downloads

The [sanitized supplied workbook](../../portal_fca/assets/README.md) governs
Excel, PDF and preview. Prepared by captures the preparing actor; To be visited
by contains selected officers; Hub lists case counties. Manual County is explicit,
never guessed from an address. Approved by stays blank until a manager approves.
Five entry slots expand for larger selections; grouped table headings repeat on
printed pages. Long appraisal comments continue without repeating amounts.
Future plans leave outcomes/Collected blank. Outcomes then fill automatically.

References such as FCA-123 are permanent native database number claims,
independent of finance. UUIDs remain canonical for access, links and audit.
Filename suffix follows lifecycle automatically: Planned, Ongoing or After_Visit,
for example `JBL_FCA_Form_123_25-May-2026_After_Visit.pdf`. Names contain no
customer/officer identity. API and Telegram native downloads use identical names.

The preview has compact Excel/PDF download buttons without a filename listing.
The server-provided name is passed to Telegram as `file_name`; the file response
uses the same name in Content-Disposition and includes the recommended
Access-Control-Allow-Origin header for https://web.telegram.org. Short notices
report request/cancellation/browser handoff, never verified device delivery.
See [Telegram's download contract](https://core.telegram.org/bots/webapps#downloadfileparams).

Opening a saved FCA shows a loading state before its preview, with retry on
failure. Closing or opening a different FCA discards stale responses. Searches
clear and regain focus after adding an appraisal case, officer or saved new
collection customer. Unsaved/failed collection edits retain their input.
Status colours reuse Portal informational, warning and success colours;
Closed by date remains distinct from explicit completion.

Links expire after ten minutes and bind actor, plan revision and current report
hash. New native outcomes invalidate older live links; the preview renews links in the background
so a tap can open the native download dialog immediately. Access revocation is rechecked on every
request. Completed reports stay frozen. Offline copies cannot be recalled.
Application and ingress logs must mask `/api/portal/fca-download/<proof>/` paths.

## Local verification and release

Use `.venv/Scripts/python.exe`, port 8002 and this Portal worktree. Native local
Playwright journeys require synthetic identities/fixtures and PORTAL_FCA_LIVE;
never point them at production. The local SQLite server uses `--noreload
--nothreading` to avoid diagnostic write contention. SQLite cannot establish
PostgreSQL locking. Worker tests require loopback `jbl_portal_test` through
`scripts/test_postgres.ps1 portal_fca`; credentials remain unavailable locally.

Focused checks cover date boundaries, live projection, missing visits, late leads,
scoped completion/retry, changed-report rejection, frozen final downloads and
existing money/privacy protections. Browser evidence includes native/fallback
visit buttons, footer bounds while scrolling, bottom-left selection, state and
completion controls, both themes, preserved forms and download filenames.
[Source and verification record](../ui-standard/reviews/2026-12-08-portal-fca-lifecycle.md).
Physical Telegram keyboard/camera/download and PostgreSQL acceptance remain open;
full-suite/Ruff evidence is not claimed. The existing legacy shared policy test
failure remains documented in KNOWN_GAPS.

Apply Portal FCA migrations 0001-0006 during a separately approved release.
Pause FCA writes through migration and worker cutover: old code neither creates
short-number claims nor enforces completion locks. No mixed-version write window.
No new configuration, dependency, scheduler or external provider is required.
Old reports/plans are never retrospectively marked complete. Older captured
County/preparer gaps need an explicit plan edit/save before completion.

Back up completion metadata before reversal:
`.venv/Scripts/python.exe manage.py migrate portal_fca 0004`.
This removes completion actor/time and its edit lock, preserving plans, number
claims, native visits and audit. To reverse short-number allocation separately,
back up the mapping then migrate portal_fca 0003. UUID plans/audit survive; number
backfill after deletions may assign different short references. Destructive
`migrate portal_fca zero` requires its own reviewed export/backup and removes
plans/memberships/capability additions, not canonical cases/visits/audit.
No production mutation, merge, main push or deployment is authorized here.
