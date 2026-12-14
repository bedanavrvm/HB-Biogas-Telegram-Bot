# Portal officer credit and payment reviews

Approved workflow, 14/12/2026:

1. The JBL officer completes Credit Analysis, including IMAB creation and the
   customer number. Their approval sends the case to Head of Rural.
2. Head of Rural retains final order approval. Operations selects finally
   approved cases in Prepare Orders and generates the order.
3. In Payment Review, an authorised officer **or** Head of Rural may approve or
   return a case with a comment. A second approval is not required.
4. Existing authorised staff generate the payment workbook after every active
   case has a current approval. New officer review access does not grant
   generation, batch editing, numbering or document-signing authority.

## Access and review behavior

- Credit defaults to My cases for officers; All authorised cases permits
  colleague coverage. Ownership uses the latest completed JBL visit's saved
  actor, matching My Visits. Typed officer names grant no ownership.
- Existing analysts, Operations and technical administrators retain their
  authorised queue defaults. Group, branch and product grants remain complete
  tuples, checked independently of all other Mini Apps.
- Officers review only authorised cases. Mixed-scope payment responses include
  visible cases and their subtotals, with hidden case history and full workbook
  links removed. Preparation and generation still require whole-batch scope.
- Review records retain the actual reviewer and time; comments belong to the
  recorded Approve/Return decision. Payment-fact changes reopen review using
  existing revision and digest checks. Signed payments retain their locks.

## Permission deployment

`core.0218_portal_officer_review_permissions` adds JBL officer credit viewing,
credit decisions, payment viewing and payment case review. It separates
`portal.payment.generate`, preserving existing configured reviewer roles'
generation authority before adding new officer permissions. Existing explicit
denials survive; additions are audited and advance the policy version. Replays
do not promote the newly added officer review grant into generation authority.
The policy-version increment makes active Mini Apps refresh their permissions;
every request continues to resolve current grants and scope on the server.

`payments.0009_reviewer_neutral_metadata` updates reviewer descriptions and
display labels without rewriting decisions. No new approval stage or model is
introduced. Permissions become available when the migrations are deployed;
there is no separate staff shell command. Reversing the data migration does
not revoke approved staff policy: use the governed permission matrix for any
subsequently authorised revocation.

For an authorised code rollback, restore the previous application and static
assets together. Reverse metadata with
`.venv/Scripts/python.exe manage.py migrate payments 0008_paymentnumberclaim_retired`.
`.venv/Scripts/python.exe manage.py migrate core 0217_hb_complaints_without_sheet_projection`
removes the permission migration's applied marker only; its audited policy rows
remain deliberately intact. Review/revoke those additions through the governed
permission matrix before restoring code that conflates review and generation.
Retain all payment decisions, documents and audit records. Neither reversal is
a production action authorised by this implementation.

## Missing invoice balance

Zero is a valid recorded amount. Parsing, editing, verification and audit
comparisons distinguish zero from blank.

Readiness still blocks a genuinely missing balance. When the current matched
invoice has a printed balance but the case projection is blank, the warning
says **Invoice balance not saved to case**. An authorised invoice correction
save, with a reason, can reconcile that missing balance from the exact current
invoice. A reconciliation-only save preserves later deposit values, records an
audit event, advances the case revision and invalidates affected unsigned
payment reviews. Repeating the saved correction is a no-op. An old invoice
cannot supply the repair, and signed/completed payments block it.

No balance is inferred from arithmetic; reads never repair data. No historical
backfill or production correction runs as part of deployment.

Local PDF extraction succeeds, but neither local operational database contains
the reported saved match. Live invoice/case values remain unverified. Diagnose
the deployed revision, retained extraction and canonical case balance together
before any separately authorised production repair. This release makes no
production data correction or historical backfill.
