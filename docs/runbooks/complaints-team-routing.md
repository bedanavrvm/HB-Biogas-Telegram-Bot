# Complaint routing and Master Data clearing

Implemented locally on 02/12/2026. Django retains the receiving team when the
complaint is created; users see a compact **To JBL** or **To HomeBiogas** badge.
There is no recipient selector.

## Reporting-team separation — 04/12/2026

The Google Sheet is the JBL-reported register. HB-to-JBL complaints retain their
records, actions, history and evidence in Django, and do not queue Sheet writes.
Migration 0217 marks their existing Sheet status as not required without deleting
cases or audit evidence. Old queued Sheet jobs finish without contacting Google;
Drive evidence publication remains available. This migration does not remove any
existing Google Sheet rows.

Reports default to JBL complaints, with a separate HB complaints toggle. No
combined reporting cohort is offered or accepted by the server. Historical-data
selection remains independent. Excel downloads, chart selections, comparisons
and emailed reports preserve the reporting team. First-response timing uses the
receiving team's response, including JBL responses to HB complaints.

**Export HB complaints** downloads the current group's authorized HB-to-JBL
records using the register workbook layout. Existing Complaint export permissions
apply; this does not add HB export authority or transfer Portal permissions.
Telegram download links expire and recheck the user's current Complaint access.

The HB creation form has no Branch selector. A branch supplied by Master Data
autofill is preserved, while Constituency and Village/Nearest Landmark can be
blank. County remains required. Supplied locations must still be valid. JBL
creation requirements remain unchanged.

| Reporter in Complaints | Addressed to | Resolution comments and Resolve | Verification comments and Reopen |
| --- | --- | --- | --- |
| Officer or Manager | HomeBiogas | Complaint HB staff | Complaint Officers or Managers |
| HB staff | JBL | Complaint Officers or Managers | Complaint HB staff |

Current account, capability and group checks still apply. Portal grants supply
no Complaint authority. Existing scoped IT technical override remains. Staff
with multiple Complaint roles retain the actions those roles actually permit.
When someone has both JBL and HB grants, the existing primary-role precedence
determines new-case routing (Manager, Officer, HB, IT).

Existing complaints and historical imports default to HomeBiogas. Migration
0216 adds the receiving-team field and audited built-in role policies without
creating staff grants or changing historical statuses, dates or authors.
`addressed_to` is server-owned and read-only in intake, corrections and API
projections. No reassignment flow is introduced.

The receiving team may add resolution comments to an open complaint and resolve
it with a note. The reporting team may record findings on open or closed cases
and reopen a closed case with a reason. There is no new verification status or
mandatory approval step. Comments never close/reopen a case or restart its SLA.
First-response timing uses the first recorded receiving-team resolution comment
or closure; verification never counts as a response. Historical timing remains
excluded or qualified under the existing report policy. Retained `hb_response`
metric keys remain compatible; the UI and export say First Response.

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

The register adds **Addressed To**. **Reported By** and **Verification Comments**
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
