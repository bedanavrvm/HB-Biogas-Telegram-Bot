# Complaint routing and Master Data clearing

[Start here for the current Complaints workflow, team setup and Render cron instructions](../../COMPLAINTS_SETUP.md).

Implemented locally on 02/12/2026. Django retains the receiving team when the
complaint is created; users see a compact **To JBL** or **To HomeBiogas** badge.
There is no recipient selector.

## Shared Sheet and separate reports

With Sheet publication enabled, new complaints from both teams use the same
23-column register. **Addressed To** identifies the receiver. JBL means HB
reported the complaint, and HomeBiogas means JBL reported it. **Reported By**
remains the staff name. No additional team column is needed.

Older HB cases enter the register on the next saved edit, comment or workflow
change. No bulk backfill runs. A pending Drive upload alone does not publish
an untouched HB case. Comments from JBL go to **JBL Comments** and comments
from HB go to **Resolution Comments** in either direction. History labels a
plain comment **COMMENT** and records status changes separately.

Reports default to JBL complaints, with a separate HB complaints toggle. No
combined reporting cohort is offered or accepted by the server. Historical-data
selection remains independent. Excel downloads, chart selections, comparisons
and emailed reports preserve the reporting team. First-response timing uses the
receiving team's response, including JBL responses to HB complaints.

**Export HB complaints** downloads the current group's authorized HB-to-JBL
records using the register workbook layout. Existing Complaint export permissions
apply; this does not add HB export authority or transfer Portal permissions.
Telegram download links expire and recheck the user's current Complaint access.

## Native complaint stages

| Stage | What happened | Next step |
| --- | --- | --- |
| Opened | A complaint was reported or returned with a reason. | The receiving team comments or records a fix. |
| Acknowledged | The receiving team has commented. | Record the fix and its details. |
| Actioned | The receiving team has recorded a fix. The original deadline still applies. | The reporting team verifies the result or returns it for action. |
| Closed | The reporting team accepted the result. | For a recurrence, create a linked repeat complaint with a fresh reference and deadline. |

**Active** groups all unfinished complaints. Reopened remains available for
historical records. Needs details flags incomplete records. Neither is a new
step in this flow. A receiving team can record a fix without a separate comment.
Returning it requires a reason and keeps the original clock and previous action
in history. A repeat must match the customer and reporting team of a closed case.

| Reported by | Records the fix | Verifies and closes or returns |
| --- | --- | --- |
| JBL | HB staff | Assigned JBL officer or an authorized JBL manager |
| HB | JBL officer or manager | HB staff |

The receiving team is fixed at creation. Complaint grants, group and branch
checks still apply. An IT grant alone cannot verify a fix. Use the Telegram
Mini App for assignment, verification, returns and linked repeats.

## Responsibility and reminders

Under **Settings → Teams**, Complaints IT selects each branch manager and the
officers they supervise. Managers can review the map and reassign active cases.
The map provides notification routing only. The assigned officer and manager
both need current Complaints access and linked Telegram accounts.

JBL managers choose an officer alongside Branch. Other JBL officers own their
new cases by default. A repeat retains the previous eligible officer. HB reports
require neither a JBL officer nor routing branch. They appear in the
[HB daily summary](complaints-browser-publications.md#hb-daily-summary) and stay
outside JBL branch escalations.
County is required. Constituency and nearest landmark remain optional for HB.

Complaints IT can set the group target for new complaints in Settings > Teams.
The default is 120 elapsed hours, including weekends. The
[publication worker](complaints-browser-publications.md) checks for overdue
cases even when the Mini App is closed. Missing routes are skipped and counted.
Check the branch, assignment, team map and Telegram links before retrying.

Migration 0002 in complaint_workflow adopts active native cases, retains the
original start, and classifies receiving-team comments since the last reopening
as acknowledgement. It queues eligible JBL register updates. Closed records and
historical imports keep their existing evidence and timing.

## Master Data ×

Selecting a Master Data customer enables the × beside Customer name. It stays
available after manual identity edits and saved-draft restoration. Pressing it
clears name, ID, both phones, branch, county, constituency, village and the
source link, including edits to those copied fields. It retains complaint type,
description, GPS pin and selected files. Older pending customer/location
responses cannot repopulate the cleared form. The cleared draft is saved through
the existing draft mechanism; files still require re-selection after reopening.

The draft-only `master_data_biodata` string records whether the form came from a
selection, even after identity edits invalidate its source link. It grants no
authority and is never submitted as a complaint field.

## Sheets and exports

The register adds **Addressed To**. **Reported By** and **JBL Comments**
replace the old JBL-specific headings. Known old headings remain accepted when
reading historical workbooks. Publication upgrades an otherwise valid Complaint
register under the existing Sheet mutex, renaming the two headers in place and
appending Addressed To after existing columns. No case rows, IDs, formulas or
extra columns are moved or cleared. Duplicate or incomplete contracts fail
closed. Header writes are read back before publication proceeds; retries are
idempotent. Existing rows receive their team value on the next normal snapshot
publication; the migration does not contact Google or backfill every Sheet row.

Exports include the receiving team, neutral feedback headings and first-response
timing. Visible dates use dd/mm/yyyy and Nairobi timestamps use dd/mm/yyyy HH:mm.

Deployment must run checked-in migrations and collect static assets. This change
does not enable browser authentication, admit staff or alter deployment flags.


Compatibility note: retained API comment-type values `hb` and `jbl` identify
resolution and verification phases respectively; they no longer identify the
receiving team. New-case routing is read from the case itself. Creates retried
from before migration 0216 retain their original complaint and team; the old
payload hash is accepted only when the original details and team still match.
The response column keeps its prior grid ID so existing personal layouts and
frozen-column preferences survive the neutral label change.
