# ADR 0085: Portal FCA planning and daily visit reports

Date: 07/12/2026

## Context

Officers share daily Field Control Visit Approval Forms outside Portal. A plan
must survive its cases leaving the visit queue, without granting workflow
authority or interpreting free-text comments as decisions.

## Decision

The approved FCA workspace belongs to `portal_fca`. Django owns plans, named
participants, collection-only entries and one latest generated report. Each row
retains its group/branch/product scope; both captured and current case scope are
checked before disclosure. Participant membership supplies no case authority.
Creator/participants edit; scoped Operations reads. Portal IT/Superuser retain
the existing technical override. New FCA capabilities do not change visit grants.

Appraisal results project native dated visit/outcome events. Physical visits use
their actual date, including late entry; outcome-only actions use their Nairobi
action date. Unlogged past plans show No visit logged. No comment interpretation,
case transition, deposit override, collection accounting or provider write occurs.
Collections use scoped case selection or explicit manual identity. The server
captures manual scope from the authorized plan/cases or a single complete scope
shared by the actor and visiting team. Ambiguity requires an existing case for
context; the UI never asks for branch/group or guesses the first available scope.
Legacy explicit scope payloads remain subject to the same complete grant checks.
Planned copies omit collected amounts and collection comments; after-visit copies
include those manually entered facts. Editable values survive mode changes.

Generation captures a single report payload used by preview, Excel and PDF.
Only that latest payload is downloadable. Audit receipts retain edits and request
binding, not a document-version archive. Existing openpyxl and WeasyPrint render
downloads locally. A blank approval footer is for external approval only.

### Supplied form and short references - 08/12/2026

The user's redesigned workbook now owns the Appraisal/Collections layout for
Excel, PDF and preview. Only a metadata-sanitized blank copy is retained in
`portal_fca/assets/`; no sample identities, populated dates or customer rows.
Prepared by captures the generating actor, To be visited by captures the selected
officers, and Hub lists the selected rows' counties. Collected remains a blank
column on plans and is populated only on explicit after-visit copies. This
supersedes omission of that column, not the rule against leaking saved outcomes.
Collection comments remain stored but have no column in the supplied form.

FCA references become stable `FCA-1` numbers through a Portal-owned
one-to-one number claim with a native auto-incrementing primary key. The existing
UUID remains canonical for URLs, authorization and audit. Allocate a claim only
inside the successful create transaction; retries reuse it and regeneration never
allocates again. Backfill existing plans in creation/UUID order. Numbers are
independent of finance, never manually reset or automatically recycled, and
remain for the plan lifetime. Numbers display without leading zeroes.

### Optional approval, 29/12/2026

A scoped Portal Head of Rural may approve a saved plan in one action before
completion. The server records manager identity, time and revision and fills
the existing Approved by field. Approval neither grants editing nor gates
preview, generation, downloads or completion. A date, participant or customer
change invalidates the sign-off. Live outcomes and pipeline changes do not.
An exact canonical visit date can supply a missing event's visit facts.
Other dates remain distinct and no visit event or credit is created.

FCA cards lead with FCA - selected officers - Hub. Visible FCA dates use the
user's explicit `25-May-2026` convention, with Nairobi time on timestamps; other
workflows retain their existing format. Download names share one server-owned
`JBL_FCA_Form_<number>_<date>_<Planned|After_Visit>.<xlsx|pdf>` convention.
Older report snapshots lack newly captured header facts until regeneration;
downloads never fill those gaps from current case state.

Reversal: `.venv/Scripts/python.exe manage.py migrate portal_fca 0003` removes
short-number assignments while retaining plans, UUIDs and audit. Back up the
number mapping before any separately authorized production reversal; reapplying
can assign different display numbers after intervening plan deletion.

## Consequences

### One plan through completion - 08-Dec-2026

The user clarified that planning and after-visit reporting are one FCA, never
an officer-selected copy mode. Its Nairobi visit date derives Planned (future),
Ongoing (today) or Closed (past); explicit completion also closes it. Day-end
does not assert that every client was visited. The user explicitly allows late
logs and additions to a date-closed FCA until it is marked complete.

Before completion, opening/downloading projects current dated native visit
events onto the same captured plan. No case workflow write or provider call is
added. Existing JBL lead creation/first-visit logging remains the authoritative
entry route; its resulting case can be added to this FCA. Collection results
remain officer-entered FCA facts, never inferred payments or ledger changes.

Completion is an authenticated, scoped, revision- and report-hash-bound action
through the existing idempotent save boundary. Lock the FCA and its cases,
capture the reviewed final report and record completing actor/time. Completed
plans cannot be edited; native case workflows remain independent. Missing visit
logs stay explicitly missing. Downloads bind both plan revision and current
report hash, so a newly logged outcome invalidates an older live-report link.
Read-time projections never write, allocate numbers, schedule closure or rewrite
completed reports. Existing plans are not retrospectively marked complete.

Migration 0005 adds nullable completion actor/time to the existing bounded-domain
model. Reversal after backing up completed-report metadata:
`.venv/Scripts/python.exe manage.py migrate portal_fca 0004`.
This removes completion metadata and its edit lock; plans, UUIDs, short numbers,
native visits and audit survive. No configuration/dependency or production change.

Live projection stops at explicit completion. Earlier offline copies cannot be recalled. Existing
legacy FCA import commands are separate and are not used by this workspace.
Rows are bounded validated JSON snapshots, as in existing Portal document
workspaces; participants have explicit protected relationships. No automatic
retention purge is introduced; administrative deletion requires separate review.

### Visit-log timestamp presentation - 10/12/2026

The existing `recorded_at` value captures the native visit event's occurrence
time. Render it beside the actual visit date as an explicitly labelled Logged
time in Africa/Nairobi; include its full date for a late entry on a different
day. The visit day still governs FCA membership. A visit clock time is not
inferred from the recording time. Planned, unlogged and nonphysical outcomes
remain blank in that cell. Missing, naive or invalid historical timestamp values
leave the actual date alone. Completed reports use only their captured values.

This is shared HTML/Excel/PDF presentation over existing report data, with no
new field, migration, backfill, workflow action or provider write. Report hashes
and revisions retain their existing meaning. Code rollback restores the earlier
date-only display while preserving plans, visit events and completed reports.

## Alternatives considered

Reusing order models would couple visit plans to finance numbering/sign-off.
Live case fields lose date-specific outcomes. Retaining document versions conflicts
with the approved latest-copy-only requirement. A collection ledger exceeds scope.

## Rollback

Prefer code rollback preserving FCA/audit data. Before any destructive reversal,
export FCA records under authorized backup procedures. Local schema reversal:
`.venv/Scripts/python.exe manage.py migrate portal_fca zero`. This removes FCA
tables and their capability additions, refreshes policy versions, and leaves
case/visit/compliance history intact. No production migration is authorized here.
