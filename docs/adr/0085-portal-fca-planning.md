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

## Consequences

Regeneration is explicit. Earlier offline copies cannot be recalled. Existing
legacy FCA import commands are separate and are not used by this workspace.
Rows are bounded validated JSON snapshots, as in existing Portal document
workspaces; participants have explicit protected relationships. No automatic
retention purge is introduced; administrative deletion requires separate review.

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
