# Portal FCA plans and daily reports

## Prepare and share

The FCA page starts with all accessible visit dates and no date filter selected.
Open Filters to choose a visit date, then Apply. Clear, or remove the date chip,
to return to all dates. The date field and calendar stay inside the filter sheet.
New FCA stays at the right of the page heading. Saved cards show date, team and appraisal/
collection counts; opening one goes directly to its latest preview and downloads.
Choose Edit plan to change it or include newly recorded visit outcomes.

In JBL Visit Queue, select eligible cards, including across pages, then choose
Generate FCA. Deposit-pending cases remain unselectable. Alternatively open FCA
and choose New FCA. Choose one planned date and one or several officers visiting
together. The new plan's date defaults to today in Africa/Nairobi, independently
of the list filter. Visit date and the Planned/After-visit copy switch share the
compact Visit setup card. All officers must already have Portal FCA authority for every row.
Search officers by name and Add them to the selected team; X removes a selection.
The roster is never expanded in full: searches return at most 20 matches, and
one FCA supports up to ten officers. Selected chips and the officer search share
one wrapping control. Narrow the name when more matches exist.

Search and add appraisal cases or collection cases. An appraisal can also be
added after its visit has been logged for the selected date. A duplicate case
on another FCA for that date produces a warning; it does not block generation.
Another team's private reference and roster are not disclosed.

Appraisal and Collections are tabs within one Cases card, each with its own
search and selected-case list/count. Switching tabs preserves entered values and selections;
both sections are included in the combined FCA.
Type at least two characters of a name, ID Number or phone to see matches;
the search's X clears the query and hides results without removing added cases.
Search results and Added cases/customers have separate headings and actions.
Opening an FCA never lists every available case.
Add customer in Collections is the manual fallback for someone absent from
Portal. Review the selected rows, then choose Preview FCA. The preview replaces
the editing form; Edit plan returns to it without losing the entries. Downloads
appear after generation. Preview uses the Orders paper/table pattern on mobile
and desktop; scroll within each table to inspect every column. Excel/PDF use
the same captured report data.

Choose the FCA copy: Planned visits leaves appraisal visit status and comments
blank and omits collection results/comments from the form and exports.
After-visit report includes what officers logged for the selected date and
reveals the manually entered collection results/comments. Switching copies
retains saved collection values; planned copies never include them. This choice
never records a visit or advances a workflow.

Preview FCA, review the report, then Generate FCA. Download Excel or PDF
and share through the existing external staff process. Both downloads use the
same captured data. The footer is for external approval/signature only; there
is no Portal FCA approval step and generation never records a visit.

## After visits

Continue to log visits through the existing JBL visit form. Open the saved FCA,
choose Edit plan, select After-visit report, then preview and generate again. Comments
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
customer records name, ID Number, contact and location. Portal resolves its scope
from the current plan/cases or one unambiguous scope shared by the actor and
visiting team; no branch/group question is shown. If several scopes remain,
add an accessible existing case first to establish context. Captured scope and
current case/team access are still checked. The entry belongs only to this FCA and creates no customer or
intake case. Missing source identifiers remain blank; no identity is invented.

Balance, amount targeted and reported amount collected are optional, non-negative
KES values with at most two decimal places. Comments combine outcome, remarks
and next follow-up commitments. Officers edit these collection facts directly.
They never update a loan balance, payment, disbursement or other financial ledger.
Save the entry to collapse it into a compact customer/amount row. Its pencil
reopens the populated form; Save changes applies edits and Cancel keeps the
previous row. Save or cancel an open entry before previewing. X removes a row.
Collection customers, balances and targets remain in both copies; collected
amounts and comments belong only to the after-visit report.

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

The final local run on 07/12/2026 selected 84 tests across FCA, Portal navigation,
workflow capabilities and channel context: 82 passed, the PostgreSQL-only test
was skipped, and the unchanged shared capability test failed on a legacy
Origination key. Both native Playwright FCA journeys passed, including typed
search/clear, a 120-officer fixture, filter Apply/Clear, collection save/cancel/pencil,
conditional outcomes, spreadsheet scrolling, mobile/desktop, dark-theme preview,
read-only Operations, Retry, keyboard focus and Nairobi/en-US dates. UI source, migration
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
