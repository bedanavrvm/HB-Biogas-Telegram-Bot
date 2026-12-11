# Delivery allocation and invoice re-upload - 11/12/2026

Invoice deliveries previously relied on their originating Payment Batch link.
They missed cases added manually to another batch and could still invite staff
to create a duplicate payment. Delivery reads now resolve current invoice
matches and active per-case membership, excluding cancelled batches. Completed
membership still counts. Reads do not rewrite invoice or delivery evidence.

The existing delivery dialog shows remaining cases, their existing Loan/Cash
control and authorized links to payments already containing other cases. The
waiting list excludes fully allocated deliveries. Removal or cancellation
reopens the remaining work. Creation rechecks membership under the group lock,
adds only remaining payable cases, reuses an editable originating batch where
authorized, and otherwise retains provenance in the batch event ledger. An
already allocated single accessible batch is returned without an empty batch;
split allocation returns refreshed delivery state. Inaccessible batch details
and links are omitted. Current case scope is checked again after late matching.

The upload result uses the same allocation facts and existing payment links.
A narrow hidden-selector rule prevents button display styles from overriding
the native hidden attribute. Delivery timestamps use the shared Nairobi date
formatter. There are no new components or design tokens, baseline changes or
Phase 6 migration. Asset-version changes are nonvisual cache invalidation.

Deleted-source uploads now use a new durable Drive identity. Retrying that
upload still reuses one operation, including after a local filename change.
Old unfinished operations keep their previous identity. Original evidence,
live-duplicate detection and protected-payment deletion gates remain intact.

Verification includes regression tests that first reproduced the old file-ID
replay and deleted-request replay, service and HTTP allocation checks, protected
evidence and cleanup retry tests, and existing payment workflow checks. Native
Playwright at `127.0.0.1:8002` uses signed synthetic Telegram authentication,
actual Django reads/writes and an isolated local SQLite copy. Only eligibility
and readiness checks are substituted for synthetic fixtures; payment membership
and delivery services run normally. It verifies remaining-only creation, an
existing payment link, fully allocated hiding, and reopening after removal.
Inspected light/dark screenshots at 320px and 390px are in the ignored
`test-results/delivery-native/` folder. Browser regression checks also cover
authenticated invoice preview, upload recovery, hidden allocation actions,
signed-scan controls and Nairobi dates across a month boundary.

Final checks: 71 backend tests pass with one PostgreSQL-only race test skipped;
27 browser checks pass. A final 20-test allocation/re-upload rerun passes after
the scope check adjustment. Django system checks, first-party JavaScript syntax
(195 files), the UI registry and `git diff --check` pass.

Shared changes: the existing Drive transport accepts an optional upload identity
while preserving other callers' existing keys; Portal's base shell updates
invoice/payment/CSS versions; this source review is registered in the shared
UI ratchet. No models, migrations, dependencies, grants, production settings,
provider writes or deployment are included. Roll back the commit as a unit;
retained upload metadata and allocation facts do not require a schema rollback.

The PostgreSQL race test is checked in but unexecuted: the dedicated loopback
`jbl_portal_test` connection requires local credentials. SQLite cannot validate
row-lock behavior. Drive is mocked; real provider acceptance and cleanup remain
unverified. Monitor allocation conflicts and retired-file cleanup failures after
any separately authorized deployment.
