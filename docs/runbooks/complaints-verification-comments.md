# Complaints: verification comments

Updated on 02/12/2026. See [automatic team routing](complaints-team-routing.md)
for creation, role scope, clearing copied biodata and migration details.

The receiving team records resolution feedback and resolves an open complaint.
The reporting team records verification findings on open or closed complaints
and may reopen a closed complaint with a reason. JBL reports go to HomeBiogas;
HB reports go to JBL. Complaint Officers and Managers handle JBL-addressed
resolution work. Current account, capability and group checks apply, with the
existing scoped IT technical override. Other Mini App grants confer no
Complaint authority.

Verification is an append-only comment policy, not another approval stage.
Open, Reopened and Closed retain their meanings. There is no Verified status
or mandatory verification gate. Staff with both team roles may choose the
comment type permitted on the selected case.

A satisfactory finding can remain a comment on the closed case. An
unsatisfactory finding can be followed by Reopen with a reason. A comment alone
does not certify verification, close or reopen a case, restart its clock, or
unlock ordinary staff conversation. Management interprets the findings; there
is no machine-enforced verification completion count.

## Attachments and history

Both comment forms and Reopen use the existing photo/PDF picker: JPEG, PNG, WebP or PDF,
up to 10 files, 10 MB each and 30 MB total per submission. A nonblank comment
of at most 5,000 characters is required; Reopen requires its reopening reason.
Reopen is hidden while the case is open, including after reopening.
Server signature checks validate
the files. Comment text and retained file receipts commit together in Django;
Google availability does not block the save. Existing request keys prevent a
retry from creating another comment. A changed payload needs a new request key.

The existing publisher uploads retained bytes to private Drive storage and
publishes the Sheet separately. Drive completion queues a follow-up Sheet
snapshot so attachment links replace pending labels even when Sheets completed
first. Failed publication retains the canonical comment and original bytes for
the existing scoped IT recovery process. See
[the publisher runbook](complaints-browser-publications.md).

Resolution and verification comments, their files, and closure/reopen actions appear in case
History, newest first. Sheet Resolution History contains the same operational
notes and status changes, oldest first. Ordinary conversation messages retain
their separate conversation handling. Verification notes never replace Resolution
Details or the latest receiving-team resolution.

## Register and elapsed time

The projected register and Excel export contain separate columns:

- **Resolution Comments:** receiving-team feedback.
- **Verification Comments:** reporting-team findings, actor, Nairobi timestamp and
  attachment references.
- **Resolution History:** chronological operational notes and transitions.
- **Resolution Details / Date Resolved:** latest receiving-team closure.

Days Open and “Closed after X days” remain elapsed calendar days from the
original reported timestamp to the latest closure. While reopened, the endpoint
is the current time. Temporarily closed intervals count. Reopening clears only
the current resolution date; comments leave reported date, resolution date,
resolution text and SLA start unchanged.

Example: reported on day 0, closed on day 3, reopened on day 8, and finally
closed on day 8 displays **Closed after 8 days**. A verification comment on day
9 leaves it at 8 days.

## Deployment preparation

Add the exact header **JBL Verification Comments** to each enabled Complaint
register before enabling the updated publisher. Column position is immaterial:
the adapter maps named headers and rejects missing or duplicate headers. A
missing column leaves publication retryable; it must not rewrite the workbook
layout or lose the saved comment.

Normal deployment must apply migration
`0212_complaint_verification_comments`, deploy the updated client and publisher,
and rebuild the standalone Complaints operations artifact. The migration ships
the built-in JBL comment/reopen permissions and updates explicit saved Complaint
schema mappings. No staff shell command or new persistent model is required.
Existing browser release/admission flags and production approval remain governed
by their current runbooks.

Local review did not deploy this change, alter an operational database, or write
to real Sheets/Drive/Telegram. Evidence and limits:
[source-bound review](../ui-standard/reviews/2026-10-31-complaint-verification-comments.md).
