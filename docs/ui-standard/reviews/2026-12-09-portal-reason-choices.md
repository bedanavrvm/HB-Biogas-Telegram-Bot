# Portal decision reason choices

The user requested removal of Customer unavailable (d03), Deposit pending (d06)
and Reassessment pending (d10) from deferred selections. KYC pending (d02)
becomes KYC/Form Filling; Existing Loan Not Cleared (d11) becomes Servicing a loan.
Rejected Affordability (r01) becomes Affordability/Low cashflow.

The existing metadata-driven selects in JBL visit, credit and final review use
the active catalogue in `core/services/jawabu_approvals.py`. Stable codes retain
their meaning; no renumbering or persisted-data rewrite. Retired codes are
rejected for new decisions, but labels remain available to approval and native
visit history reads through `core/services/portal_decisions.py`. Generic legacy
and payment-review reasons are unchanged. Existing Other/comment validation stays.

JBL draft restoration previously added unknown select values back as options.
It now requires an existing reason option while retaining other saved inputs and
comments. This prevents old drafts from offering a retired code. The Portal shell
asset version and source ratchet record that interaction change. Existing select
layout, typography and source-bound patterns remain; no baseline or Phase 6 change.

## Evidence

- Ten focused backend tests pass, covering exact active labels/codes, rejection
  of retired codes and both historical read paths.
- Six focused real-shell browser checks pass across JBL, credit and final review,
  including retired-draft recovery and widths 320/390/430/1024.
- A native signed-identity check on port 8002 verifies the actual metadata-fed JBL
  form has nine deferred options, both renamed deferred choices, no retired codes
  and the renamed rejected choice. No business submission or provider write.
- [Native deferred form](../../../test-results/portal-reason-choices/native-deferred-390.png),
  [native rejected form](../../../test-results/portal-reason-choices/native-rejected-390.png).
- The broader 39-test backend run has three failed assertions in two existing
  deferred-queue tests; both tests reproduce identically on clean main eef93a12.
  They concern stale outcome/withdrawal queue membership, not reason selection.
- Other tests in the wider browser file have stale extracted-helper/archive
  fixtures (`canWithdraw` and `.portal-batch-extras`); those unrelated scenarios
  are not repaired here. The reason-restore fixture was updated for its existing
  outcome-requirement dependency. Focused reason scenarios pass.
- Ruff is unavailable in this worktree's environment. Python/Django tests,
  JavaScript syntax, UI source review and staged privacy/whitespace checks are
  the applicable local checks. Physical Telegram confirmation is not claimed.

## Handoff

Portal-only catalogue, history labels, draft restoration, shell cache version,
tests and UI registry change. No cross-Mini-App role/permission, workflow state,
schema, configuration, dependency or production-service change. No deployment.
Rollback is a code revert; historical codes and audit evidence survive either
version. The unrelated credit-email research draft remains excluded.
