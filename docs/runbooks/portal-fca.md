# Portal FCA plans and daily reports

## Prepare and share

In JBL Visit Queue, select eligible cards, including across pages, then choose
Generate FCA. Deposit-pending cases remain unselectable. Alternatively open FCA
and choose New FCA. Choose one planned date and one or several officers visiting
together. All officers must already have Portal FCA authority for every row.

Search and add appraisal cases or collection cases. An appraisal can also be
added after its visit has been logged for the selected date. A duplicate case
on another FCA for that date produces a warning; it does not block generation.
Another team's private reference and roster are not disclosed.

Preview FCA, review the table, then Generate latest FCA. Download Excel or PDF
and share through the existing external staff process. Both downloads use the
same captured data. The footer is for external approval/signature only; there
is no Portal FCA approval step and generation never records a visit.

## After visits

Continue to log visits through the existing JBL visit form. Open the saved FCA,
select Include recorded visit outcomes, preview and generate again. Comments
are free text: even “approved” never becomes credit or final approval.

Physical visit results use the actual visit date in their audit event, not the
submission date or the current pipeline stage. Late entry therefore belongs to
the day the visit happened. An explicitly recorded Rescheduled outcome appears
on its Nairobi action date; a physical unsuccessful visit uses its actual date.
For today's/past reports with outcomes included, an unlogged row says No visit
logged. Future plans and planned-only copies leave status and visit comments
blank. There is no separate planning-notes field.

FCA lists plans by date, with a date filter and paging. The creator and current
participating officers edit. Operations reads/downloads within existing scope.
The existing scoped Portal IT and active Superuser technical override remains.
Membership never supplies access to a case. Captured and current scopes are
checked, so a case moved outside your scope can make the entire FCA unavailable;
request a scoped administrator's review rather than omitting hidden rows.

Only the latest generated copy remains downloadable. Changes require a new
preview/generation. Previously shared offline copies cannot be recalled.

## Collections

Select an existing Portal case first. For a customer absent from Portal, Add
collection customer records name, ID Number, contact, location and explicit
Portal scope. The entry belongs only to this FCA and creates no customer or
intake case. Missing source identifiers remain blank; no identity is invented.

Balance, amount targeted and reported amount collected are optional, non-negative
KES values with at most two decimal places. Comments combine outcome, remarks
and next follow-up commitments. Officers edit these collection facts directly.
They never update a loan balance, payment, disbursement or other financial ledger.
Collection rows remain in both planned and after-visit copies.

## Local verification and release

Use `.venv/Scripts/python.exe`, this Portal worktree and port 8002. Focused tests:
`.venv/Scripts/python.exe manage.py test portal_fca core.tests_portal_navigation`.
For the synthetic SQLite browser journey, use
`.venv/Scripts/python.exe manage.py runserver 127.0.0.1:8002 --noreload --nothreading`
to avoid concurrent diagnostic writes contending with FCA saves. Do not treat
this local server setting as concurrency verification.
PostgreSQL worker tests require `TEST_DATABASE_URL` targeting loopback
`jbl_portal_test`; run `scripts/test_postgres.ps1 portal_fca` when configured.
SQLite does not verify PostgreSQL locking. The optional native Playwright test
`core/tests_browser/portal_fca_live.spec.js` requires `PORTAL_FCA_LIVE=true` and
the synthetic local officer/customer fixtures described in that test's evidence
record; never point it at production.
The source and interaction record is
`docs/ui-standard/reviews/2026-12-07-portal-fca.md`. The shared UI registry adds
the FCA template directory and source hashes without changing legacy baselines.

The final local run on 07/12/2026 selected 78 tests across FCA, Portal navigation,
workflow capabilities and channel context: 76 passed, the PostgreSQL-only test
was skipped, and the unchanged shared capability test failed on a legacy
Origination key. The native Playwright FCA journey passed, including mobile,
desktop, dark-theme preview and en-US date-format checks. UI source, migration
graph/drift, database catalogue freshness and JavaScript syntax checks passed.
The full repository suite and Ruff were not run; Ruff is unavailable locally.
Repository-wide environment/dependency parity checks still fail on existing
missing example settings and an unmapped `scripts` import. Detailed limitations
are in `KNOWN_GAPS.md`, including historical artifact-audit failures. The scoped
FCA changed/new-file artifact and high-confidence secret-pattern scan passed.

No new dependency, environment flag, Drive folder, Sheet projection or scheduler
is required. In a separately approved release, apply `portal_fca` migrations
0001–0003. The capability migration adds officer view/write and Operations view,
audits the additions and increments the access-policy version for open clients.
No existing visit, credit, order or payment grant changes.

Downloads use a ten-minute exact-copy link because Telegram's native downloader
cannot attach initData. Each request rechecks active identity, team membership,
scope and report revision. Regeneration invalidates earlier links. The FCA
logging filter masks proof in application/Django logs; deployment-owned ingress
logging must also mask `/api/portal/fca-download/<proof>/` paths.

Prefer application rollback while preserving records. Destructive local reversal
after an authorized export/backup is:
`.venv/Scripts/python.exe manage.py migrate portal_fca zero`.
This removes plans/memberships and reverses the added capability grants; case,
visit and compliance history survive. Production migration, merge, push and
deployment require their separate authorization.
