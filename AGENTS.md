# AGENTS.md

## Purpose

This file is the operating guide for AI coding agents and human contributors working in this repository.

The repository is a Django-based operational workflow platform for JBL/Jawabu HomeBiogas. Telegram is the primary message-ingestion, user-identity, command, notification, and Mini App channel. Django stores workflow state and audit history. Google Sheets and Google Drive integrate the platform with existing staff operations.

The repository name is historical. Do not treat this as a small Telegram bot or a single complaint parser. It currently contains several business-critical workflows:

- Complaint and case ingestion from Telegram/forwarded WhatsApp content
- Complaint case management Mini App, including map pins and Drive evidence
- Jawabu farmer intake and pipeline processing
- FCA review/import workflows
- JBL site-visit processing
- Credit and final-decision processing
- Requisition and invoice generation
- Order approval, including media uploads
- SPIN credit requests and analyst completion
- TAT tracking with role- and stage-based rules
- Google Sheets and Google Drive synchronization

Changes can affect operational data, customer records, approvals, financial values, documents, and staff workflows. Work conservatively, preserve auditability, and validate changes at the narrowest affected boundary before running broad tests.

---

## Quick reference (read this first)

For Portal officer credit/payment reviews or a missing invoice balance, read
`docs/runbooks/portal-officer-reviews.md`. Case review never grants payment
workbook generation; `portal.payment.generate` remains separate. Repair a
missing canonical balance only through an authorised, audited correction of
the exact current invoice; preserve zero, later deposits and signed payments.

For Portal legacy stage confirmation or signed-order handover, read
`docs/runbooks/portal-legacy-importer.md#confirm-before-the-first-native-action`.
Allow scoped JBL officers to log clear awaiting or rescheduled legacy visits directly.
Require explicit stage confirmation for ambiguous imports and other first native actions.
Preserve existing native progress and the official order's signed-copy gate.

For Portal FCA planning, collections or daily exports, read ADR 0085 and
`docs/runbooks/portal-fca.md`. FCA generation never records visits or infers
decisions from comments. One plan fills from native visit logs until explicit
officer completion freezes it. Date-based Closed still permits late updates
until completion. No Planned/After-visit copy selector is used. Downloads recheck
the current report hash and revision;
participant membership never grants case access.

For Portal Biogas form filling or shared signing changes, read ADR 0084 and
`docs/runbooks/portal-biogas-laf.md`. Upload stays primary; form filling defaults
off via `PORTAL_LAF_FORM_ENABLED`. In-person client/guarantor signing uses consent
and the authenticated officer's witness, without OTP. `document_signing` shares
rendering and UI, never grants or approvals. Portal remote signing remains deferred.

For browser authentication cache, concurrency or release-readiness work, read
ADR 0074 and `docs/runbooks/browser-channel-parity.md`: the approved route is
PostgreSQL-only native security state. For production routes, onboarding or
deployment, also read ADR 0075 and `docs/runbooks/staff-browser-production.md`.
The user authorized conditional Complaints delivery; keep default-off flags until
the reviewed deployment and existing-staff admission are explicitly approved.
Verify migrations and independent-worker tests before acceptance. Earlier dormant
slice descriptions below are historical; no Portal/Origination/TAT activation follows.

If you read nothing else, follow these:

**Date format: always display and accept staff-facing dates as `dd/mm/yyyy` (zero-padded day/month, four-digit year) across every workflow, form, table, chart, notification, report, Sheet/export, document and user-facing reply. For timestamps, append `HH:mm` in `Africa/Nairobi`. Use explicit formatting and a formatted input with a calendar button when browser-native rendering would change the visible format. Keep ISO dates in machine payloads/storage and hidden native picker values. Verify an unambiguous example such as `23/11/2026` and a month-boundary value; include this check whenever date UI changes.**

**Portal FCA exception (user direction, 08-Dec-2026): display and accept FCA dates as `dd-Mmm-yyyy`, for example `25-May-2026`, across FCA screens, reports and download names. ISO payload/storage values remain unchanged; all other workflows retain the date rule above.**

**Presentation:** Display customer and staff names in UPPERCASE. Use shared name/money formatters; show whole money without decimals and trim fractional trailing zeros. Preserve Decimal arithmetic, original source/audit values and retained signed documents. Read `docs/runbooks/staff-presentation.md` when changing Mini App values, previews, exports or Sheet projections.

1. **Never commit secrets or customer data** — tokens, service-account JSON, phone numbers, IDs, photos, spreadsheets. See [Security and privacy rules](#security-and-privacy-rules).
2. **Every write path must be idempotent.** Telegram retries webhooks; Mini Apps can double-submit. Check for existing records before creating new ones.
3. **Telegram authentication ≠ authorization.** A valid `initData` signature only proves Telegram identity — check the actor is an approved staff member for that action, branch, or group.
4. **Money is `Decimal`, never `float`.** Route all financial fields through `Decimal` and decimal DB fields.
5. **Django is the source of truth for workflow state.** Google Sheets is a synchronized view, not a second database — never let Sheets silently override backend state without a defined conflict rule.
6. **State transitions are validated server-side**, never trusted from client input.
7. **Never perform real external side effects by default** — no writes to production Sheets/Drive, no messages to real Telegram groups, no webhook changes — unless explicitly requested and authorized. See [External side effects](#external-side-effects).
8. **Don't trust root-level Markdown docs as current truth.** Code, migrations, tests, and settings win over old status write-ups (see [Instruction precedence](#instruction-precedence)).
9. **One bounded change per PR.** Don't mix architecture refactors with business-rule changes.
10. Unsure which workflow owns something? Check the [Workflow ownership guide](#workflow-ownership-guide) before guessing.
11. **New persistent models require a bounded-domain app and database-catalogue metadata.** Do not add new models to the legacy `core` app. Use the predictable `<domain>_<entity>_<role>` table convention and declare purpose, lifecycle, retention, source-of-truth status, PostgreSQL table/column comments, intentional reverse relationship names, and a reason for every explicit index. Never change production schema outside a checked-in Django migration.
12. **Mini App roles are independent.** Resolve every role and capability within its own workflow (`tat_tracker`, `complaint_cases`, `jawabu_portal`, or `loan_origination`). A BM, CA, officer, HB or IT grant in one Mini App supplies no authority in another. TAT BM stage changes belong to TAT; they must not change Origination roles, signers or application requirements. Ship approved built-in permission additions in checked-in deployment migrations rather than requiring a separate staff shell command.
13. **UI review:** Before changing Mini App appearance or interaction, read `docs/ui-standard/README.md` and the component index. Reuse an approved source-bound pattern or submit a lab candidate with real-shell screenshots and behaviour evidence. Record intentional/nonvisual exceptions in the UI source ratchet. Candidate tokens are lab-only; Phase 6 migration requires separate explicit user approval. Never infer approval from generated screenshots or update baselines merely to pass CI. Standalone browser styling follows `browser/AGENTS.md`: the user's supplied code/CSS and screenshots supersede ADS styling now and for future requests (28 October 2026). Preserve real interactions and record source-bound Playwright evidence; imports, lint and viewport fit alone do not establish design quality or full adoption.

---

## Domain glossary

The workflows in this repo use organization-specific shorthand. An agent unfamiliar with JBL/HomeBiogas operations should treat this as required reading before touching business logic.

| Term | Meaning in this codebase |
|---|---|
| **JBL** | Jawabu Biashara Limited — the credit-only microfinance institution this platform serves. |
| **Jawabu** | Short form used across services/models for JBL-related farmer/customer records and pipeline. |
| **HomeBiogas** | The biogas-financing product line and associated field/order workflows. |
| **FCA** | Field Control Visit / field review workflow — data collected during in-field visits, reviewed and imported into the platform. |
| **TAT** | Turnaround Time — tracked per loan/case stage with role- and product-based rules (`tat_tracker.py`). |
| **BM analysis approval** | BM's Approved/Declined decision after M-PESA submission and before Admin verification, distinct from the later BM response to CA. Published successors apply to new cases only; this does not activate the draft credit-assessment workflow. |
| **TAT configuration binding** | The case-level classification proving which stage definition governs a TAT case: `versioned`, `legacy_assumed`, or `unresolved`. Versioned cases retain exact immutable stage bytes; unresolved cases are read-only until audited reconciliation. |
| **TAT Control Center** | The Superuser-only guided setup, stage-design, routing-maintenance, and built-in-register workspace. It projects durable Django configuration and never grants workflow access by itself. |
| **TAT loan-cycle path** | The immutable Standard, Standard + Valuation, HOCC, or HOCC + Valuation path selected from the product version and original requested amount when a case is created. A later BRO-entered final loan amount may be lower but never changes the frozen path. |
| **TAT Recognition final snapshot** | The immutable group-wide stage facts captured on the first authorized view more than 30 days after a month, quarter, or year ends. Current staff grants still determine which facts a viewer can see; subsequent workflow corrections do not rewrite the final snapshot. |
| **TAT Recognition live standing** | An expiring, per-viewer rank checkpoint for one live period, authorized scope, view, and filter. It supports up/down movement across sessions, is not an authoritative score, and is never used for final snapshots. |
| **TAT remark** | An append-only, request-keyed staff comment on an accessible case, including finished cases. Saved actor, applicable TAT roles and Nairobi time accompany it. Remarks never change workflow revision, update/completion times, stages, scores, tasks or signatures. Event-keyed Sheet projections use the existing TAT processor; read ADR 0051 before changing this boundary. |
| **SPIN** | Credit/CRB-report-linked request workflow handled by `spin_credit.py`, completed by credit analysts. |
| **TAT credit assessment** | The governed appraisal evidence and decision workflow linked one-to-one to a TAT case. It matches a forwarded M-PESA statement, retains the pre-appraisal and signed-LAF consent reference, freezes analyst reports/questions, records BRO responses and analyst validation, and binds Branch Manager decisions to exact evidence revisions. TAT owns timing/routing; `credit_assessments` owns evidence and decisions. |
| **Workflow data mode** | The immutable Pilot or Production classification captured when a SPIN/TAT operational record is created. Production records remain operational; while a workflow is in Pilot mode, normal reads also include only its currently active Pilot cycle. |
| **Pilot cycle** | A versioned SPIN or TAT test-data scope. Rotating a cycle closes the old scope, makes it read-only and purge-eligible, and starts a new active scope that cannot be purged. |
| **Global product** | The stable `Product` identity shared across workflows. Commercial terms and product-specific configuration belong to immutable, effective-dated `ProductVersion` records; workflow cases retain their selected version and snapshots. |
| **Product catalogue reset** | A testing-only, active-Superuser clean-slate control. It hard-deletes unused draft product families, retains connected or governed legacy products as inactive tombstones, revokes their live availability/access, and never deletes operational records or external files. |
| **Permanent selected-product deletion** | A separate testing-gated, active-Superuser Products Admin action that physically deletes the exact selected global products and their Origination application/signing rows. Other workflows block the entire selection; shared documents, canonical fields, customer identities, compliance evidence and external files survive. One signed confirmation binds the actor and selection; no manual audit note is required. |
| **Selected Mini App testing deletion** | An opt-in active-Superuser action for reviewed configuration and operational models. Its impact confirmation binds exact records and linked owners; case history is removed only within that disclosed closure. Independent evidence, shared identities, access grants and Drive files survive. Sheet cleanup is durable and retriable; deleted finance numbers remain consumed. |
| **Origination LAF bootstrap** | Opt-in release-stage preparation of eleven reviewed, metadata-sanitized blank PDFs as unpublished, unassigned shared-value document drafts. A stable leased operation and durable completion evidence make automatic bootstrap resumable and one-time per installation, even if the seed fingerprint changes. Existing edited, assigned or retired documents are reused; deleted completed seeds require explicit force to recreate. Never run from startup or cron. |
| **Global location** | The stable `OperationalLocation` identity for branches, counties, and sub-counties. Codes and hierarchy are immutable; aliases preserve legacy labels, branch service areas govern availability, and workflow records retain canonical references plus historical display values. |
| **Mini App** | A Telegram Web App (mobile-first web UI launched inside Telegram) backed by Django templates/static assets under the owning app; legacy workflows use `core`, and Loan Origination uses `origination`. |
| **Mini App record reference** | A versioned, allowlisted workflow/entity/UUID reference for future explicit interlinkage. It contains no customer identity or access token, grants no authority, and resolves only through the owning workflow's current authorization. |
| **`initData`** | Telegram's signed payload proving a Mini App session belongs to a specific Telegram user; must be HMAC-verified server-side before trust. |
| **Browser MFA assurance** | Server-owned proof that the existing Django user completed company password plus allauth TOTP/recovery authentication. It never grants workflow authority. P1a `staff_auth` is dormant, has no production login/enrollment/business URLs, and must stay disabled; Telegram signed-launch access is unchanged. |
| **Browser TOTP use claim** | P1b.2b.2's expiring shared database claim after native TOTP validation in the closed browser adapter. It prevents reuse across independent worker caches, retains only a factor-seed HMAC and expiry, and grants no assurance or workflow authority. Never clear live claims; read ADR 0064. Native shared rate-limit cache and operational M1 acceptance remain separate gates. |
| **Browser admission** | Explicit existing-staff browser-channel opt-in and revocation generation in `staff_auth.StaffBrowserAdmission`. Audited active-Superuser authorize/suspend/revoke/reset actions never change Telegram, shared sessions, passwords or workflow grants. P1b.1 is backend-only and remains globally disabled; see ADR 0061 and `codebase-analysis-docs/assets/STAFF_BROWSER_LIFECYCLE.md`. |
| **Company browser boundary** | Dormant cookie/CSRF JSON password/MFA/state/logout handlers in `staff_auth/browser_api.py`. Future business endpoints must require `require_company_browser_user` plus their own workflow authorization, not identity assurance alone. A password-only enrollment session is never business access. No production auth routes are mounted; see ADR 0062 and `codebase-analysis-docs/assets/STAFF_BROWSER_JSON_AUTH.md`. |
| **React browser client** | The separate React/Atlassian Design System workspace in `browser/`, locally built under ADR 0066. P1c.4's fixed-value preview and separate review controls remain disconnected. P1c.5 adds a separately built dormant native sign-in client under ADR 0067, tested only against isolated Django/allauth sessions. Short password/code steps, autofill, automatic resume and inline recovery are required. P1c.6 adds guided initial-password, local QR enrollment and one-time recovery handoff under ADR 0068. P2a / ADR 0070 adds a separate closed Complaints read workspace with existing owning-workflow authority and synthetic native-session tests alongside remaining M1 work; real admission still requires M1/privacy/named-reader acceptance. Technical checks do not certify full design conformance or operational delivery. Production stays off/unmounted; no Telegram migration. See `browser/DESIGN.md`, `browser/DEPENDENCIES.md` and decision section 13. |
| **Local Complaints demo** | P2a.2 / ADR 0072 extends ADR 0071's no-account React/ADS review at loopback 8767 with Officer/Manager creation/uploads, HB feedback/resolution, Manager reopen/completion, scoped IT and Portal-only denial. Built-in Complaint capabilities are read from the checked-in catalogue. The standalone server verifies assets and an immutable dedicated v2 SQLite seed; entered values, history and file bytes stay in bounded process memory until reset/restart. Same-origin demo POSTs never initialize Django, read deployment settings, grant company assurance, open operational databases or enable real staff access. Native P2a remains read-only. Walkthrough/restart: browser/README.md; M1/production/P3 and Telegram migration remain gated. |
| **Browser dependency decision** | ADR 0066's bounded local React/ADS build approval under the user's “resolve it and proceed” instruction. Exact lock/archive binding, one legacy context React-peer exception, fixed selector-parser security override, readable notices and excluded brand/font/image assets are mandatory. This does not accept production distribution, every ADS material or M1. |
| **Browser access preview** | First-party synthetic access-page wireframe under `codebase-analysis-docs/assets/browser-access-preview/`, served only on loopback by `scripts/serve_browser_access_preview.py`. Fixed demo values and in-memory navigation never authenticate, send proof or grant workflow access. It is a review artifact, not the React/ADS client, dependency approval or production mount. |
| **Closed browser enrollment** | P1b.2b.1's dormant, CSRF-protected native TOTP setup and one-time recovery-code handoff for an existing admitted password-only browser session. Fresh native password recheck, current admission, encrypted seeds and transactional audit are mandatory. Setup never issues MFA assurance, replaces factors or grants workflow access; explicit logout and fresh password/MFA login follow. Routes remain unmounted and browser off; see ADR 0063 and `codebase-analysis-docs/assets/STAFF_BROWSER_ENROLLMENT.md`. |
| **Closed staff initial setup** | P1b.2b.3's dormant preparation, native mailbox-proof and first-password backend for the exact existing active, browser-admitted non-Admin account with an unusable password. It never creates an account, resets usable credentials, sends/exports proof or grants login/MFA/workflow authority. First-password setting changes that account's Django session hash; Telegram signed-launch identity/grants remain. Read ADR 0065 and `codebase-analysis-docs/assets/STAFF_BROWSER_INITIAL_SETUP.md`; transport/frontend/M1 are still required. |
| **Browser dependency review snapshot** | D13a's exact forensic manifest, review-only npm lock and integrity-checked archive/licence/asset metadata under `codebase-analysis-docs/assets/BROWSER_DEPENDENCY_*`. React overrides mask a confirmed original-peer conflict; this is not an installation-ready stack, production manifest, legal clearance or dependency approval. The offline inspector/checker never executes candidate code; resolve findings and obtain scope acceptance before installation. |
| **Portal** | The aggregated staff-facing view across pipeline/workflow data, served by `core/api/portal_views.py`. |
| **Portal report** | An IT-only, catalogue-constrained live report over canonical Portal cases. It is not a generic SQL/ORM builder and has no cross-workflow identity join. |
| **Scheduled Portal report** | An approved group/branch/product-scoped email report for one completed Nairobi period; current backlog and financial snapshot bases remain distinct from period activity. |
| **Portal Performance standing** | A capability-scoped, JBL-officer-owned case-milestone ranking. The officer who first logs the JBL visit earns one point when that case reaches each accepted visit, credit, final approval, signed-order, installation, and commissioning milestone; payment has no point. Live rank movement is a temporary viewer checkpoint. Settled periods retain immutable, scoring-policy-versioned group facts so older final standings remain unchanged. |
| **QA tracker** | A bounded, Unfold-native internal test registry and release checklist. Django retains scoped human Pass/Fail/Blocked executions and private Drive screenshot references; on-demand PDF reports compare releases without spreadsheet editing. |
| **Design Lab** | Disabled-by-default, active-Superuser-only synthetic UI comparison workspace for Portal, TAT, Complaints and Origination. Immutable source-bound revisions, evidence and decisions describe a design standard, not operational authority or permission to migrate apps. |
| **FarmUp monthly worklist** | The group-scoped, month-labelled Portal intake workspace whose immutable CSV versions are reconciled cumulatively. Committed unchanged rows are recognized, unselected rows remain held, and Google publication is tracked separately from canonical Django commits. |
| **Official requisition order** | A UUID-identified order workspace with transactionally allocated HB/ECO display numbering. Unsigned orders support explicit same-group/partner/date additions and cancellation; each workbook version is retained. A retained signed-scan upload locks additions and cancellation, including pending/failed storage; acceptance of the exact current version remains the HB release event. Drive is publication only. |
| **Portal document chronology** | New order previews/workbooks list oldest intake first. Payment previews/workbooks list Eco-conserve first, then HB, oldest first within each partner. Intake age uses HBG visit date, legacy sign date, then Nairobi case creation date; stable creation/reference/UUID ties prevent selection/name ordering. Existing retained documents are never reordered. |
| **Released finance number** | A locked order/payment allocator claim made reusable only by explicit unsigned cancellation. Reuse selects the lowest released claim without rewinding counters; historical workspaces retain their UUIDs, numbers and evidence. Number-only links must reject ambiguity. |
| **HB Action** | The hard-cutover, post-order HomeBiogas installation and commissioning workspace. A case enters only when the exact official requisition version receives an accepted signed/stamped scan; Django owns state and audit history, with one-way Master Data publication. Commissioning cannot predate installation, and installation is read-only after commissioning. |
| **HB deposit hold** | Pre-visit financial eligibility in the Portal HB Actions Deposits workstream. Blank, zero or cumulative HB totals below KES 5,000 remain visible but disabled in the JBL queue. Scoped Portal HB staff edit totals with append-only audit; decreases require a reason. The editor locks after the current cycle's first recorded JBL visit. HB-owned totals survive later FarmUp differences; invoice/payment authority stays separate. |
| **Payment batch** | A group-scoped payment workspace where every case independently selects `LOAN-JAWABU` or `CASH`. Its official consecutive number is allocated when the fully reviewed workbook is generated. Head of Rural reviews the payment facts, not unrelated pipeline revisions. Membership remains editable until an exact signed scan is accepted; material changes invalidate superseded workbooks. |
| **Jawabu Case ID** | The immutable Django UUID projected into the visible Master Data `Case ID` column and hidden metadata. Sheet publication uses it before mutable customer identifiers so retries and later corrections update one row instead of creating duplicates. |
| **Portal Sheet status** | The twelve-value `PortalSheetStatus` catalogue populates the existing Current Pipeline State column for both initial legacy loading and later publication. Approved — Order Processing means approved and awaiting an order number; an issued order moves to Installation in Progress unless physical completion is known. Mini App authority stays independent, with no invented approval actor/date, signature or HB handover. Unqualified approval without a stage/order remains Legacy. Only the pre-visit stage can display Pending Minimum Deposit. Credit Decision separately displays Legacy for committed initial-import history until native Portal visit/credit activity; stored historical outcomes and real recorded actors/dates remain intact. |
| **Legacy identity review** | Historical initial-import rows may retain a blank National ID with a Data Quality warning. Explicit potential-additional-unit selection preserves a repeated reported ID without confirming customer identity or allocating a customer unit relationship. Normal validation retains manual historical source-conflict/unit findings until documented review; an identity/scope edit invalidates prior selection. New intake requirements and workflow access stay independent. Read `docs/runbooks/portal-legacy-quality-review.md`. |
| **Complaint case import batch** | The auditable record of one Superuser-authorized WhatsApp complaint export import. It attributes imported cases to the uploader and source message without making the spreadsheet or Telegram message a second workflow database. |
| **Complaint Needs details** | A legacy Pending complaint stored as `Review Needed` before both identifiers became mandatory. New Mini App and Telegram/WhatsApp complaint intake requires both a primary phone number and a digits-only Customer National ID; incomplete intake is rejected without creating workflow rows. An authorized Complaint Officer or Manager may complete historical records through an audited, revision-checked action. |
| **Complaint HB resolver** | A staff member with an explicit Complaint Cases `HB_STAFF` grant. They view complaint cases and evidence and uniquely resolve Pending complaints; a Jawabu Portal HB grant does not implicitly grant Complaint Cases access. |
| **Complaint resolution comment** | Append-only HB feedback on an open complaint. Saving a comment records its actor and time but never closes the case or changes resolution details or SLA timing. Queue badges count all saved comments, not unread comments. |
| **Complaint reference** | The globally unique sequential staff-facing identifier such as `CMP-1` or `CMP-1004`. Legacy references such as `CMP000001` remain valid and unchanged. Source Telegram/message IDs and UUIDs remain immutable internal identifiers and are not the operational reference shown to staff. |
| **Loan origination application** | A revision-controlled, product-schema snapshot captured by a field officer and frozen into a local signing package. Each application retains its captured completion policy: legacy independent review, ordered approval signatures, or an Admin-configured all-required signing plan. Existing applications are never converted automatically. |
| **Origination approval sequence** | Product-versioned ordered final approver roles, snapshotted when an application is created. New applications capture a short acknowledgement; historical packages retain their approved consent. BM approves first; an explicitly configured Management signature may follow. Officers, credit analysts and approvers are distinct people. Legacy applications are never backfilled. |
| **Origination signing acknowledgement** | Short agreement bound to the exact document bundle and configured approval. New applications capture it automatically; editable drafts adopt on an audited save. Existing packages and signed bytes retain their consent. Read ADR 0048. |
| **Origination application copy** | Authorized combined or individual PDF download: unsigned before approval, exact original signed bundle or its manifest-bound pages after approval. Downloads never count as review, signing or approval. Expiring links recheck current access, revision and document selection. |
| **Origination unsigned completion** | New catalogue applications with no required signatures on any selected document finish as Completed, not Approved. Required supporting-document signatures retain the signing flow; historical applications keep their captured policy. Read ADR 0054 before changing completion or document-owned signer authority. |
| **Origination typed mark** | New version-2 signatures use a hash-pinned local PNG shared by preview and PDF, retained in the existing action/session metadata. Never regenerate historical marks or change signed bytes. Read ADR 0049. |
| **Origination signing-link SMS provider** | The SMS provider retained by one external signing link. Changing the deployment default affects new links only. SMS acceptance and handset delivery are evidence, never signature verification or approval. Read ADR 0056 before changing dispatch, retry or receipt handling. |
| **Origination identity copy** | Optional borrower/two-guarantor complete ID evidence, bound to saved identity fields. Front/back capture reuses Portal validation/collation. Existing submitted requirements remain unchanged; editable drafts adopt on a recorded save. |
| **Origination phone registration check** | Optional scoped-IT pilot checking a saved Applicant primary/alternate phone against the Applicant National ID through Daraja. Thirty-day exact-pair evidence may be reused across Origination applications, with an application-local confirmed receipt; no handset possession, consent, signature or approval is inferred. Fifty dispatch reservations per Nairobi day, no automatic paid retries. Read ADR 0058. |
| **Origination signing plan** | An opt-in application-specific list of individual participants configured through Django Admin. Product and Document defaults supply compatible obligations; officers send links but cannot change requirements. All required signatures and stamps complete approval in any order. Submitted plans retain their participant identities and exact consent; withdrawal creates an editable successor without rewriting history. |
| **Origination applicant** | The person or entity applying for a loan. Use Applicant in Origination forms and operational UI; Customer is the matched global identity, Borrower is the contractual/signing role, and Party is the collective document-participant term. |
| **Origination data field** | A global canonical variable shared by product forms and LAF templates. Its key and type are immutable; product versions may customize presentation while applications retain governed schema snapshots. |
| **Origination value contract** | An explicitly selected version-2 field meaning: subject, application/document ownership, units, reporting period and allowlisted entered/calculated/workflow source. It does not reinterpret legacy schemas or invent later workflow facts. |
| **Origination shared value** | A value stored once on the application and reused across its selected documents. Document-only inputs remain on the exact document instance; conflicting subjects, sources, units and repeating structures cannot be combined. |
| **Origination form projection** | Placed PDF fields plus essential operational inputs, derived from captured layouts. Unsigned same-family updates follow ADR 0060; signed documents retain their layouts. Read ADR 0047 before changing visibility or hidden-field validation. |
| **Origination person-role binding** | An officer-confirmed reuse of a spouse, next of kin or referee for a document-defined guarantor slot. It never automatically matches people by name or phone, merges customer identities or authorizes a signature. |
| **Origination document packet** | The ordered generated-document set frozen for one application: exactly one officer-selected Main LAF plus any officer-selected supporting documents. Historical packets may retain older required/rule-triggered selection sources. Every document keeps its immutable template, mapping, field, signer, preview, and signing snapshot. |
| **Origination document catalogue** | The independent allowlisted library of immutable Main LAF and supporting-document versions. Unsigned applications automatically adopt published same-family updates on officer open/resume and before submission, retaining compatible answers and invalidating prior unsigned reviews/links. Any confirmed signature fixes the whole bundle. The chooser manages document selection; changing Main LAF family still creates a blank replacement. Read ADRs 0057 and 0060 before changing adoption, replacement or signature locks. |
| **Origination authoring workspaces** | Product owns details, lending terms and eligible document selection; the independent Document editor owns PDF, signers, fields and placement. Both autosave drafts and have one Publish for their own records. Product publication never publishes PDFs. Shared updates and one-product copies are explicit. Unsigned application adoption follows ADR 0060; signed snapshots remain fixed. |
| **Origination document publication warnings** | Document Publish records the saved PDF and valid layout even with unfinished fields, signers or placements in every environment. Warning counts never block publication. Access, source integrity, valid supplied geometry and revision checks still apply. Published is not application-ready; required signature geometry is checked before creating a signing package or links. See ADR 0046. |
| **Change of invoice name** | Inline pre-payment action on Portal invoice detail when an HB invoice carries a different national ID, commonly a spouse's. It preserves the lead, applicant, original invoice, household link and versioned letter. Identity remains held until a corrected replacement invoice is confirmed or the exact sent letter has an accepted signed agreement. Only SysUp changes the canonical applicant identity; no Sheet fields are added. |
| **Invoice-name agreement** | Immutable, private signed/agreed copy of the exact sent correction letter, retained in `payments`. It clears that correction's identity hold while its case, invoice and confirmed household facts remain unchanged. It leaves the corrected invoice outstanding and does not approve financial values, replace Head of Rural review or bypass signed-order/payment finality. |
| **Household relationship** | An Operations-confirmed link between a JBL applicant and a distinct spouse or household person. Exact normalized national ID is the only automatic reuse key; phone is supporting evidence only, and the relationship never merges their legal customer identities. |
| **Head of Rural** | The Portal label for the stable scoped Mini App role (`BUSINESS_ADMIN`), responsible for final/payment approvals. It is distinct from Django `is_staff`. |
| **Operations Administrator** | A scoped Portal role (`OPERATIONS_ADMIN`) for operational processing such as orders, invoices, and payment preparation; it does not grant Head of Rural approvals or JBL visit logging. |
| **Origination Branch Manager** | A scoped Loan Origination role (`BM`) that may view in-scope Origination signing work and complete Branch Manager or shared management-approval signer slots. It does not prepare/dispatch packets or inherit TAT authority. |
| **Origination Management** | A scoped Loan Origination role (`MANAGEMENT`) that may view in-scope Origination signing work and complete the shared management-approval signer slot. It does not prepare/dispatch packets or inherit unrelated workflow authority. |
| **Django Superuser** | Active `is_superuser` is the explicitly approved technical break-glass override across Mini App capabilities and scopes. It is auditable and is not the same staff business role as Head of Rural or Operations Administrator. |
| **IT** | The mandatory technical override role in every access-controlled Mini App workflow. It receives every workflow capability but remains bounded by its active `AccessGrant` group, branch, and product scope; it is never inferred from Django technical-admin flags. Sensitive overrides must remain explicit and auditable. |
| **Access Control Checker** | A Django Admin staff user appointed by a technical Superuser to independently review Mini App access-policy requests. It is not a Mini App workflow role. |
| **Staff lifecycle plan** | One durable, revision-checked change that atomically coordinates staff activation, permanent AccessGrants, TAT routing, temporary delegations, or offboarding. An active Django Superuser applies it directly by default or may deliberately send it for independent checker review. It never manages Django Superuser status. |
| **Telegram staff onboarding** | The post-lifecycle handoff for Telegram staff: single-use identity activation, an authorization-filtered private welcome, explicit one-use group invitations, and shared group-launcher publication. AccessGrant authorizes Mini Apps; accepting a Telegram invite controls group membership. |
| **User hard deletion** | Active-Superuser-only physical deletion of another Django user without checker approval. Immutable identity/relationship evidence remains, live access and routing are removed, compliance actor IDs and hashes remain unchanged, and the final active Superuser cannot be removed. |

If new domain terms are introduced by a change, add them here rather than only in a service docstring — this table is the first place agents and new contributors look.

---

## Instruction precedence

When instructions conflict, follow this order:

1. Explicit user request
2. Security, privacy, and data-integrity requirements in this file
3. More specific `AGENTS.md` files in subdirectories, if added later
4. Existing tests and database constraints
5. Current implementation conventions
6. Historical documentation

Many root-level Markdown documents describe earlier versions of the project. They are useful context, not necessarily current truth. Prefer executable code, migrations, tests, current settings, and current URL routing over claims such as "complete," "production ready," "MVP," or old file counts.

---

## Agent skills

### Issue tracker

GitHub Issues: read `docs/agents/issue-tracker.md` before publishing specs,
creating tickets, triaging work, or managing issue dependencies.

### Triage labels

Use the five canonical triage roles in `docs/agents/triage-labels.md` before
applying or creating triage labels.

### Domain docs

Single shared documentation layout: read `docs/agents/domain.md` before domain
exploration, terminology changes, or architecture decisions.

---

## Repository map

### Main entry points

- `manage.py` — Django management entry point
- `config/settings.py` — application settings and environment variables
- `config/urls.py` — project-level URL routing
- `staff_auth/` — dormant company-browser password/MFA integration, encrypted vendor secrets and admission checks; see `codebase-analysis-docs/assets/STAFF_BROWSER_MFA_FOUNDATION.md` and ADR 0060. Do not mount vendor account URLs or treat raw Admin edits as provisioning/recovery.
- `scripts/serve_browser_access_preview.py` — historical loopback-only custom access wireframe. No Django, real credentials, API, cookie or persistent storage. See decision section 6; current actual React/ADS demo is in `browser/` and section 7. Neither opens M1.
- `browser/` — separate, pinned React/ADS local access demo. P1c.4 uses focused single-column forms, persistent SectionMessage feedback, flat surfaces, the Navigation System workspace and a separate Select-based review entry. Follow `browser/AGENTS.md` and current official docs before changing patterns. Typed cssMap/tokens and full recommended lint remain; natural mobile/large-text scroll is preserved. The supported Parcel/Compiled build binds sources/modules/notices. `scripts/serve_ads_browser_preview.py` serves hashed assets on loopback; see ADR 0066, `browser/README.md` and decision section 10. Root Telegram manifests/assets and dormant auth remain separate.
- `staff_auth/lifecycle.py` — P1b.1 explicit browser opt-in, suspension, browser-only revision revocation and audited MFA reset; `manage_staff_browser` previews by default. No automatic staff enrollment, new workflow grants, real reset or production application is authorized by implementing this service. Migration `staff_auth.0001_initial` is additive; normal rollback preserves state. See `codebase-analysis-docs/assets/STAFF_BROWSER_LIFECYCLE.md` and ADR 0061.
- `browser/src/access.html`, `auth-transport.ts` and `staff-access.tsx` — P1c.5 separately built dormant native sign-in client under ADR 0067. Fixed same-origin cookie/CSRF, automatic stage resume, autofill, retained usernames and inline recovery; no credential persistence or automatic replay. Never serve it as the fixed-value demo. P1c.6 adds guided first-password/QR enrollment/recovery under ADR 0068; proof is masked in captures. Production mounting and actual delivery/support remain separate; see decision section 12.
- `staff_auth/transport_test_urls.py`, `transport_test_settings.py`, `tests_transport.py` and `scripts/test_staff_browser_transport.js` — opt-in isolated full-schema/loopback React-to-native-auth tests. Test guards, ephemeral synthetic proof over stdin and proof-free evidence are mandatory. Test probes are not business endpoints; no real staff/provider/database may be used. Production URLs/settings/E006 stay unchanged. Password login may clear only its own stale browser cookie to start a fresh password/MFA attempt; ordinary Admin/other-channel cookies remain protected.
- `staff_auth/enrollment.py` and `enrollment_state.py` — closed backend native TOTP setup/recovery handoff and nonprivileged progress. Never treat setup as MFA login, re-show/regenerate lost recovery codes, or mount routes before remaining operational/M1 gates. See ADR 0063 and `codebase-analysis-docs/assets/STAFF_BROWSER_ENROLLMENT.md`.
- `staff_auth/replay.py` — P1b.2b.2 shared one-use claim after native browser TOTP validation; never a replacement verifier or global cache backend. `staff_auth.0002_stafftotpreplaystate` is additive; preserve live claims during rollback. `purge_staff_totp_replays` previews one expired-only batch unless `--apply` is supplied. See ADR 0064 and `codebase-analysis-docs/assets/STAFF_BROWSER_REPLAY_GUARD.md`; browser remains off and routes unmounted.
- `staff_auth/initial_setup.py` and `setup_api.py` — P1b.2b.3 exact existing-account preparation and three unmounted CSRF setup handlers using native email/password primitives. `prepare_staff_browser_setup` previews; apply needs a current active Superuser, revision/snapshot/request/reason. Never export proof or reset existing usable/Admin credentials. Migration `staff_auth.0003_staffbrowsersetupgrant` is additive; `purge_staff_browser_setups` removes expired grants only on explicit apply. No delivery/UI is supplied; see ADR 0065 and `codebase-analysis-docs/assets/STAFF_BROWSER_INITIAL_SETUP.md`.
- `staff_auth/abuse.py`, `cache_keys.py` and `checks.py` — P1b.2b.4 browser-only native proxy/IP policy, safe throttle/failure feedback and HMAC native cache keys via Django's key hook. Ordinary workflow cache keys and Telegram limits are unchanged. E007/E008 require a reviewed shared backend/privacy hook on activation; the default remains local and E006 remains blocking. No shared cache service/client is provisioned; capacity, topology, concurrency, rollback/live-window and M1 acceptance remain required. See ADR 0069 and the current STAFF_BROWSER_REPLAY_GUARD.md addendum.
- `core/api/urls.py` — canonical `/api/` workflow and API route definitions
- `core/api/browser_urls.py` — intentional root browser/Mini App entry points
- `core/api/legacy_urls.py` — individually declared, logged root compatibility aliases
- `requisitions/` — bounded order-number governance domain; owns the group-scoped official requisition sequence
- Before changing unsigned order/payment amendment, cancellation, number reuse or rollback, read `docs/adr/0039-unsigned-finance-workspaces.md`; exact workspace identity and signed-version finality are required.
- `hb_operations/` — bounded post-order HomeBiogas installation/commissioning state and append-only audit history
- `hb_operations/deposits.py` — separate pre-visit cumulative HB totals, first-visit gate, scoped revision/request-key edits and import ownership. `portal.hb_deposit.view/write` are Portal-only; Operations view, HB edits, existing technical overrides apply. Migration `0208_hb_deposit_capabilities` seeds approved defaults and refreshes policy versions. See `codebase-analysis-docs/assets/HB_DEPOSITS.md` before changing aliases, reconciliation or the visit lock.
- `portal_recognition/` — settled Portal Performance facts and expiring live-rank checkpoints
- Portal Performance's awaiting-visit list is current, case-read-authorized Portal backlog, paged ten at a time. It never contributes points or changes settled standings. Portal Home projects only Portal-owned integration-operation types; the shared operation table is not a cross-Mini-App inbox.
- `report_delivery/` — approved report recipients, schedules, durable Resend deliveries and signed delivery receipts; read `report_delivery/README.md` before changing email disclosure, retries, scheduling or retention.
- `core/api/views.py` — Telegram webhook and several Mini App/API endpoints
- `core/api/portal_views.py` — Jawabu pipeline portal endpoints
- `core/models.py` — legacy workflow and shared catalogue/identity models
- `origination/` — bounded Loan Origination models, services, authorization, routes, admin, templates, and assets
- `core/admin.py` — Django admin registrations and operations

### Business services

Business rules belong in `core/services/`, not in templates or oversized view functions.

Key modules:

- `case_updates.py` — complaint/case update processing
- `complaint_imports.py` — Superuser-authorized, idempotent complaint import reservations, immutable source attribution, and batch finalization
- `complaint_register.py` — organization-wide complaint metrics, allowlisted register/detail projections, filtered paging, and audited all-case XLSX exports
- `commands.py` — Telegram command handling
- `deduplication.py` — message and case deduplication
- `fca.py` — FCA parsing/import behaviour
- `group_config.py` — Telegram-group/workflow configuration
- `group_reset.py` — controlled group data resets
- `invoice_parser.py` — invoice extraction and parsing
- `invoice_duplicates.py` — exact invoice-content comparison; ID/phone/number-only matches are suggestions, not duplicate-delete authority. Before changing replacement or unmatch handling, read `docs/runbooks/portal-invoice-corrections.md`.
- `invoice_cleanup.py` — scoped physical invoice deletion, independent audit retention, and durable removal of unused Drive PDFs; payment and identity evidence and shared PDFs remain protected
- `invoice_identity.py` — national-ID-led invoice identity verification, confirmed household links, and pre-payment invoice-name changes
- `docx_pdf_preview.py` — bounded local companion-PDF rendering of governed invoice-name-change DOCX artifacts for secure Telegram WebView preview
- `jawabu.py` — Jawabu message processing
- `jawabu_media_access.py` — fail-closed, transactional native and compliance auditing for Portal evidence retrieval
- `jbl_visit_documents.py` — local validated front/back Client ID and two-page LAF collation using existing WeasyPrint; complete PDFs remain case-linked protected evidence
- `jawabu_customer_quality.py` — canonical customer matching, phone history, product checks, and field provenance
- `jawabu_data_quality.py` — read-only active-case and staged `/sysup` reconciliation reports
- `jawabu_master.py` — master farmer-record operations
- `jawabu_pipeline.py` — pipeline state and transition logic
- `live_sheet_records.py` — sheet-originated record-change handling
- `locations.py` — compatibility helpers exposing active branch and county labels
- `location_catalog.py` — governed branch/county/sub-county resolution, aliases, branch service areas, mapping review, readiness, and strict-policy publication
- `miniapp_drafts.py` — short-lived, user-owned field-only recovery drafts for eligible Mini App forms; current Portal JBL Visit recovery uses the shared service and never persists attachments
- `miniapp_launcher.py` — read-only JBL Apps discovery; every destination uses its own current workflow grants. BotFather's Main Mini App URL is configured separately from group launchers; see `docs/runbooks/origination-ui-and-downloads.md` for cutover and download verification.
- `order_approval.py` — order-approval workflow and attachments
- `parser.py` — complaint/message parsing
- `product_catalog.py` — canonical product resolution, effective-dated Superuser publication, availability assignments, mapping review, requirements, and typed custom attributes
- `product_catalog_full_reset.py` — testing-only hard deletion of unused draft product families plus inactive tombstones for connected or governed legacy references
- `product_permanent_deletion.py` — exact-selection, testing-gated global product/Origination-history deletion; other workflows block, shared evidence survives
- `miniapp_deletion.py` — selected cross-Mini-App testing deletion; read ADR 0044 before changing its ownership registry, confirmation, provider cleanup or finance-number retirement.
- `product_quotes.py` — Decimal-only product quote calculations for interest, repayment frequency, and fixed/percentage fees
- `origination_commercial_terms.py` — officer-entered contractual lending terms, arithmetic/policy readiness, immutable quote hashes, and exact revision-bound Superuser exceptions
- `requisition.py` — requisition generation and files
- `sheet_analyzer.py` — spreadsheet inspection
- `sheet_schema.py` — expected sheet structure and mappings
- `sheet_columns.py` — unique named Sheet bindings and freshness checks. Before changing Sheet reads, writes, cleanup or Apps Script addressing, read `docs/adr/0050-named-sheet-columns-and-bm-analysis-approval.md` and `docs/runbooks/named-sheet-columns-and-bm-stage.md`; numeric coordinates are derived transport details, never fallback authority.
- `sync_governance.py` — publication-only register contracts, drift audits, and Drive sharing inspection
- `sheet_sync.py` — synchronization orchestration
- `sheets.py` — low-level Google Sheets gateway
- `spin_credit.py` — SPIN request parsing and workflow logic
- `credit_assessments/` — bounded TAT credit-assessment domain, Gmail statement intake, evidence versions, questions/responses, decisions, and dormant future engine boundary
- `storage.py` — media/file storage abstraction
- `tat_tracker.py` — TAT workflow configuration and transitions
- `tat_comments.py` — append-only TAT remarks and event-keyed named-cell Sheet publication; canonical saves never call a provider
- `tat_reporting.py` — capability-scoped TAT workload/performance reports, server-filtered paging, audited XLSX export, and bounded historical-metric rebuilds
- `tat_notifications.py` — TAT responsibility routing, durable private task inboxes, Telegram deep links, delivery retries, backup escalation, and cumulative privacy-safe group exceptions
- `tat_responsibilities.py` — canonical TAT stage/role ownership, roster validation, configuration health, and responsibility audit snapshots; it routes work but never grants access
- `workflow_data_mode.py` — independent SPIN/TAT Pilot/Production switches, immutable creation snapshots, centralized operational visibility, cycle rotation, and stale-client write protection
- `workflow_pilot_purge.py` — Superuser-only manifest-based cleanup of closed SPIN/TAT Pilot cycles with Sheet fingerprint readiness, verified row deletion, resumable locks, and no Drive deletion
- `telegram_command_menu.py` — Telegram command registration
- `workflow_presets.py` — workflow definitions/presets
- `workflow_transitions.py` — shared revision validation and transition-conflict responses
- `workflow_sla.py` — read-only SLA evaluation and idempotent pending follow-up records
- `business_calendar.py` — official Nairobi business-hours and admin-managed public-holiday calculations
- `business_admin.py` — read-only legacy-role cutover validation for the `BUSINESS_ADMIN` operational role
- `workflow_timeline.py` — read-only, append-only-event timeline projections for Portal and TAT case history
- `workflow_escalations.py` — scoped read models for current in-app escalation context
- `portal_workspace.py` — retained but currently IT-restricted Portal saved views, pins, recents, and their bounded retention
- `portal_dashboard.py` — capability- and branch-scoped Portal action-dashboard queues, attention signals, activity, and recent cases
- `portal_recognition.py` — separately scored accepted-work and target-backed TAT standings from attributed Portal milestones
- `portal_maintenance.py` — IT-controlled Portal read-only maintenance state and audit evidence
- `portal_reporting.py` — IT-only, catalogue-constrained live Portal reports, chart aggregates, XLSX exports, and reporting audit events
- `loan_origination.py` — product-neutral origination schemas, revision-aware drafts, maker-checker review, append-only events, and local signing-package preparation
- `origination_esign.py` — verified packet signing sessions, immutable consent/signature binding, Africa's Talking OTP delivery, throttling, and signed-PDF archival
- `origination/services/origination_sms.py` and `origination_sms_delivery.py` — provider-pinned Africa's Talking/Advanta transport, single-attempt submissions and authenticated delivery lookups; reuse existing operation records and never replay sends during reconciliation. Schedule `process_origination_deliveries --apply` once per minute; read ADR 0056 and `docs/origination-otp-integration-setup.md` before cutover.
- `origination/services/signature_appearance.py` — pinned local typed-mark images shared by preview, confirmation and PDF; historical captures retain their rendering path
- `origination/services/identity_copies.py` — optional saved-subject ID evidence and Portal front/back collation adapter; no new storage provider or identity matching
- `origination/services/origination_signing_plans.py` — individual participant plans and current-actor task projections; read ADR 0045 before changing completion, identity binding, withdrawal or legacy compatibility. Product defaults and application overrides belong in Django Admin; document capacity stays in the Document editor.
- `origination_consent.py` — short acknowledgement snapshots for new applications; retained historical approved-consent versions and deterministic notice pages
- `origination/services/application_copies.py` — scoped, revision-bound unsigned/final application downloads. Before changing acknowledgement adoption, downloads or signing dates, read ADR 0048. New applications use short captured acknowledgement; historical packages retain their consent. Copies never count as review/signing and native download links recheck current access.
- `origination_final_review.py` — independent post-sign approval, exact-hash review, targeted signature invalidation, and correction routing
- `origination_setup.py` — derived guided-product-setup readiness, dependency hashes, optimistic-concurrency contracts, signed calibration returns, and append-only step evidence
- `origination_document_catalogue.py` — product allowlists, contract-equivalent Main LAF resolution, catalogue readiness, selection digests, and cross-document canonical-field compatibility
- `origination/services/origination_document_choices.py` — draft-owned Manage documents choices, exact new supporting-document captures and selected-document evidence reconciliation. Form projection and signing-plan reconciliation must follow selection changes; historical signed bytes never follow today's catalogue.
- `origination/services/origination_value_contracts.py` — version-2 shared/local value compilation, allowlisted projections, explicit person reuse, visible row capacities and pure frozen-value boundaries; read ADR 0042 before changing it.
- `origination/services/origination_field_rules.py` and `origination_country_choices.py` — snapshot-owned input rules and offline active-country seed choices; read `docs/origination/main-laf-canonical-map.md` before changing field types, rule merging or country activation. Existing application snapshots remain unchanged.
- `origination/services/origination_support_laf_seeds.py` — exact blank supporting-PDF references and unpublished seed contracts; native legal roles and ambiguous paper fields require explicit review, never inferred authority.
- `origination/services/origination_laf_bootstrap.py` — optional one-time release bootstrap; private reviewed assets, durable lease/completion marker, no assignment or publication
- `invoice_finance_origination_seed.py` — reviewed, idempotent Invoice Finance canonical-field/schema/signer contract used by the dry-run-first LAF setup command; it never publishes PDF coordinates
- `generic_jawabu_laf_seed.py` — reviewed reusable Jawabu LAF canonical-field, repeating-table, evidence, and signer contract; product assignment and PDF coordinates remain explicit Admin actions
- `reporting_relationships.py` — read-only model-relationship inventory used to govern future report-source expansion; it never creates cross-workflow customer joins
- `workflow_capabilities.py` — centrally defined Mini App capabilities and role policy resolution
- `miniapp_requests.py` — shared canonical Mini App request-key binding, strict-mode policy, and response metadata
- `miniapp_idempotency.py` — privacy-safe daily legacy-write aggregates used by production readiness
- `miniapp_messages.py` — versioned plain-language Mini App message catalogue, compatibility contract, correlation references, and privacy-safe error boundary
- `miniapp_settings.py` — typed preferences and audited TAT settings; authorized IT saves apply immediately. Before changing routine confirmations or direct settings saves, read ADR 0053; access grants and loan/payment approvals remain separate.
- `tat_presentation.py` — global audited TAT Mini App presentation policy, including the optional business-hours visibility switch
- `miniapp_diagnostics.py` — privacy-safe Mini App lifecycle telemetry, idempotent signal ingestion, recovery classification, and aggregate retention
- `request_throttling.py` — database-backed focused abuse limits using only keyed identity/network digests; never applies to Telegram webhook retries
- `external_resilience.py` — bounded synchronous retry, durable external-operation register, and circuit state
- `invoice_processing_limits.py` — shared invoice delivery/page/time budgets; `scripts/invoice_pdf_worker.py` isolates parsing and native preview rendering with a parent-enforced timeout. Retain invoice hash, Drive acceptance checkpoint and attempt ownership when resuming an interrupted upload.
- `durable_jobs.py` — aggregate health and privacy-safe heartbeat evidence for database-leased complaint-import and TAT-repair runners
- `production_release.py` — read-only migration-plan inspection, immutable release attribution, and durable secret-free release evidence
- `origination_production.py` — enabled Origination signing/conditional-approval production readiness projection
- `superuser_bootstrap.py` — transactional, idempotent deployment Superuser bootstrap
- `fresh_database_baseline.py` — read-first, fresh-database-only reconciliation of governed locations, products, complaint categories, capabilities, and singleton policies
- `environment_audit.py` — value-safe environment-name audit and conservative removal of deprecated or redundant default dotenv entries
- `database_catalog.py` — customer-data-free database dictionary, bounded-domain classification, relationship maps, PostgreSQL comments, and code-usage discovery
- `portal_publication.py` — durable, request-assisted Portal register publication for free Render; local workflow commits never wait for Google Sheets
- `payments/services.py` — governed payment batches, consecutive numbering, per-case Head of Rural review, workbook invalidation, and signed-scan finality
- `hb_operations/services.py` — accepted-requisition release, scoped HB queues, validated progression/corrections, and one-way publication reservations
- `access_control.py` — maker-checker access changes, emergency grants, notifications, and policy versioning
- `staff_lifecycle.py` — atomic idempotent Superuser staff lifecycle execution, optional checker review, access, routing, leave, return, offboarding, and Telegram activation controls
- `user_hard_delete.py` — unilateral Superuser account hard deletion, immutable identity manifests, audit preservation, force-unassignment, and coverage-gap evidence
- `tat_full_reset.py` — testing-only, Superuser-gated clean-slate deletion of TAT-owned database state without touching Sheets, external files, shared catalogues, access control, compliance evidence, or SPIN
- `access_grant_governance.py` — runtime context guard preventing permanent AccessGrant mutations outside approved services
- `access_control_reporting.py` — access-control evidence exports, parity, and least-privilege diagnostics
- `document_signoffs.py` — immutable source/workbook binding and physically signed/stamped scan retention for requisitions and payments
- `compliance_audit.py` — cross-workflow immutable audit ledger, integrity verification, evidence exports, and supervised checkpoints
- `jawabu_approvals.py` — append-only Portal approval gates, conditions, expiry, invalidation, and scoped temporary delegation

- `portal_imports.py`: capability-scoped FarmUp/SysUp staging, review and canonical commit services, plus durable restricted-Drive archival; Google publication is separate from Django commit success.

### Frontend Mini Apps

Templates:

- `core/templates/order_approval/`
- `core/templates/jawabu_farmers/`
- `core/templates/fca_review/`
- `core/templates/spin/`
- `core/templates/tat_tracker/`
- `core/templates/portal/`
- `core/templates/complaint_cases/`

Static assets:

- `core/static/miniapp/`

`core/static/miniapp/vendor-chartjs-4.5.1.umd.min.js` is intentionally vendored
for the Portal reporting workspace. Chart.js 4.5.1 provides responsive charts
without a build step; a runtime CDN was rejected for unreliable field/offline
connectivity, and hand-written canvas charting was rejected for maintenance risk.

The Portal shell also vendors HTMX 2.0.4, Lucide 1.44.0, and Leaflet 1.9.4
under `core/static/miniapp/`, with matching license files. These pinned local
assets keep navigation, icons, and maps available on unreliable field
connections. Do not replace them with runtime CDN imports; update the pinned
asset and its license together.

`core/static/miniapp/components.js` and `components.css` contain shared,
framework-free Mini App interaction primitives. Portal is the first consumer;
rollout to another Mini App must be separately reviewed so an approved TAT or
Complaints interaction is not changed implicitly. `asset_loader.js` loads
vendored optional UI assets (currently Portal maps) on demand and must not be
used to introduce runtime CDN dependencies.

`portal_case_navigation.js` owns only the bounded read-only Case History
inspection detour. It retains one originating screen/form in memory and uses
the canonical case URL for Back/Forward; top-level Portal navigation remains
full GET page loads. Never persist search, customer records, form values or
attachments as navigation context. Order selection recovery contains only IDs,
captured revisions and the preparation date, expires after 30 minutes, and is
bound to the signed Telegram launch and access-policy version.

`core/static/miniapp/vendor-ag-grid-community-36.1.0.min.js`, its styles, and
the matching Quartz icon-font stylesheet are intentionally vendored for the
management-only Complaints Data Overview. Only
AG Grid Community is permitted; Enterprise packages and features are excluded.
The checked-in license file must remain beside these assets.

The Mini Apps use Django templates and mostly vanilla JavaScript. Preserve Telegram Web App compatibility and mobile-first behaviour.

### Tests

- `core/tests.py`
- `core/tests_pipeline.py`
- `core/tests_order_approval.py`
- `core/tests_spin_credit.py`
- `core/tests_tat_tracker.py`
- `core/tests_group_reset.py`
- `core/tests_sheets_validation.py`
- `core/tests_data_quality.py`
- `core/test_data_quality_simple.py`
- `core/tests_reliability.py`
- `core/tests_portal_approval_controls.py`
- `core/tests_portal_reporting.py`
- `core/tests_loan_origination.py`
- `core/tests_laf_seed_documentation.py`
- `core/tests_staff_lifecycle.py`
- `core/tests_user_hard_delete.py`
- `core/tests_tat_full_reset.py`
- `core/tests_product_catalog_full_reset.py`
- `core/tests_fresh_database_baseline.py`
- `core/tests_environment_audit.py`
- `core/tests_database_catalog.py`
- `core/tests_telegram_authentication.py`
- `core/tests_durable_jobs.py`
- `core/tests_idempotency_cutover.py`
- `core/tests_phase6_routes_and_throttling.py`
- `core/tests_release_sequencing.py`
- `core/tests_portal_imports.py`
- `core/tests_js/tat_bro_assignment.test.js` — TAT creator default, complete BRO option, duplicate-label, and canonical assignment client contracts
- `core/tests_js/tat_case_validation.test.js` — product-specific TAT amount limits and pre-submit client validation contracts
- `core/tests_browser/miniapp_flows.spec.js` — intercepted Chromium contracts for
  first-party Mini App bootstrap, failure, retry, and mobile behaviour
- `scripts/tests/` — CI-governance script unit tests

### Operational integrations and examples

The repository root contains Google Apps Script files, spreadsheet examples, deployment notes, and historical implementation documents. Treat real-looking spreadsheets, exports, media, and credentials as sensitive even when the repository is private.

> **Drift check:** this map reflects the repository's structure as of the last time this file was reviewed. If a listed file/module no longer exists, or a new top-level service has been added, update this section as part of your change rather than leaving it stale.

---

## Environment variables

This is a template of variables this class of system typically needs. Treat it as a checklist to reconcile against the actual `.env.example` and `config/settings.py` — do not assume a name below is exactly correct until you've confirmed it in the repo.

| Variable | Purpose | Sensitive? |
|---|---|---|
| `DJANGO_SECRET_KEY` | Django cryptographic signing key | Yes |
| `STAFF_BROWSER_AUTH_ENABLED` | P1a browser-MFA foundation admission; keep `False`, activation deliberately fails until operational flows are accepted | No |
| `STAFF_MFA_ENCRYPTION_KEYS` | Dedicated newest-first Fernet keys in the deployment secret store; never reuse `DJANGO_SECRET_KEY`; retain old decrypt keys while needed | Yes |
| `STAFF_BROWSER_SESSION_AGE_SECONDS` | Proposed browser assurance age, default eight hours; no authority or effect on Telegram signed-launch age | No |
| `DEBUG` | Django debug mode toggle (must be `False` in production) | No |
| `ALLOWED_HOSTS` | Django allowed host list | No |
| `DATABASE_URL` | PostgreSQL connection string (production) / SQLite for local dev | Yes |
| `TELEGRAM_BOT_TOKEN` | Bot API token used for sending messages / Bot API calls | Yes |
| `TELEGRAM_WEBHOOK_SECRET` | Shared secret validated on incoming webhook requests | Yes |
| `API_AUTH_TOKEN` | Token protecting manual/admin/script-facing endpoints | Yes |
| `APP_RELEASE` | Immutable Git commit or deployment identifier used as the release audit key | No |
| `RELEASE_BACKUP_REFERENCE` | Required immutable provider backup/snapshot reference verified before migration | No; store only the reference, never a credential or URL token |
| `RELEASE_ALLOW_NO_BACKUP` | Explicit audited release override when the database plan cannot provide a snapshot; records `no-backup:<environment>` in release evidence, including production | No |
| `RELEASE_ACTOR` / `RELEASE_ENVIRONMENT` | Non-secret deployment actor and environment attribution stored with release evidence | No |
| `SENTRY_DSN` | Production error-monitoring endpoint; configure only in Render secrets | Yes |
| `SENTRY_ENVIRONMENT` / `SENTRY_TRACES_SAMPLE_RATE` | Sentry environment label and approved performance-sampling rate | No |
| `SENTRY_BROWSER_DSN` / `SENTRY_BROWSER_TRACES_SAMPLE_RATE` | Separate public Browser Sentry project DSN and approved trace rate for staff Mini Apps; Replay is not enabled | Treat the DSN as deployment configuration |
| `MINIAPP_DIAGNOSTICS_ENABLED` / `MINIAPP_DIAGNOSTICS_HEARTBEAT_SECONDS` | Enables first-party Mini App lifecycle telemetry and controls visible-only heartbeat frequency | No |
| `MINIAPP_DIAGNOSTICS_RAW_RETENTION_DAYS` / `MINIAPP_DIAGNOSTICS_AGGREGATE_RETENTION_DAYS` | Raw diagnostics and anonymous daily-rollup retention windows | No |
| `MINIAPP_DIAGNOSTICS_TOKEN_MAX_AGE_SECONDS` / `MINIAPP_DIAGNOSTICS_MAX_PAYLOAD_BYTES` | Bounds signed signal-token lifetime and diagnostic ingestion payload size | No |
| `PUBLIC_RATE_LIMIT_WINDOW_SECONDS` | Shared fixed-window duration for focused public-boundary throttles | No |
| `STAFF_ACTIVATION_RATE_LIMIT` / `TELEGRAM_SESSION_LOGIN_RATE_LIMIT` | Limits activation and Telegram-to-Django session attempts per privacy-safe identity/network key | No |
| `SIGNING_TOKEN_RATE_LIMIT` / `MINIAPP_DIAGNOSTICS_RATE_LIMIT` / `MANUAL_API_AUTH_FAILURE_RATE_LIMIT` | Limits public signing, diagnostics, and repeated invalid manual credentials; Telegram webhooks are exempt | No |
| `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_APPLICATION_CREDENTIALS` | Service-account credentials for Sheets/Drive API access | Yes |
| Sheet/Drive IDs (e.g. `*_SHEET_ID`, `*_FOLDER_ID`) | Identify target spreadsheets/folders per workflow | Treat as sensitive unless confirmed non-sensitive |
| `TAT_TRACKER_SIGNATURES_ENABLED` | Enables external TAT e-signature dispatch and stage gating | No |
| `PRODUCT_CATALOG_FULL_RESET_ENABLED` | Enables the testing-only Superuser product catalogue reset; defaults to disabled | No |
| `ESIGNATURES_BASE_URL` / `ESIGNATURES_API_KEY` / `ESIGNATURES_WEBHOOK_SECRET` | Active TAT e-signature provider endpoint, credential, and callback verification secret | Yes except the base URL |
| `TAT_NOTIFICATION_SCHEDULER_REQUIRED` / `TAT_NOTIFICATION_PROCESSOR_LOCK_SECONDS` | Requires the production private-alert runner and bounds its database-backed overlap lease | No |
| `TAT_NOTIFICATION_SCHEDULER_MAX_SILENCE_SECONDS` / `TAT_NOTIFICATION_RUN_RETENTION_DAYS` | Controls the missed-run readiness threshold and privacy-safe processor-health retention | No |
| `DOCUMENT_SIGNOFF_MAX_FILE_SIZE_MB` | Maximum accepted PDF/JPG/PNG physical sign-off scan; real scan files remain in approved Drive storage | No |
| `COMPLIANCE_AUDIT_CHECKPOINT_DELIVERY_ENABLED` | Enables explicitly requested daily checkpoint delivery; defaults to disabled | No |
| `COMPLIANCE_AUDIT_CHECKPOINT_RECIPIENT` | Controlled compliance mailbox for approved checkpoint delivery | Treat as sensitive operational contact data |
| `REQUIRE_MINIAPP_IDEMPOTENCY_KEY` | Enables strict rejection of Mini App writes without a retry key after cached-client verification | No |
| `DURABLE_JOB_RUNNERS_SHADOW_MODE` / `DURABLE_JOB_LEASE_SECONDS` / `DURABLE_JOB_RUNNER_MAX_SILENCE_SECONDS` | Starts complaint/TAT runners at one record per invocation, bounds stale-lease recovery, and controls readiness freshness | No |
| `COMPLAINT_IMPORT_RUNNER_REQUIRED` / `TAT_REPAIR_RUNNER_REQUIRED` | Requires fresh scheduled-runner heartbeats in production readiness after controlled bootstrap | No |
| `COMPLAINT_IMPORT_RUNNER_MAX_ITEMS` / `TAT_REPAIR_RUNNER_MAX_CASES` | Bounds item/case work per scheduled invocation outside shadow mode | No |
| `MINIAPP_IDEMPOTENCY_OBSERVATION_DAYS` | Bounded lookback for anonymous legacy-write readiness diagnostics (default 14 days) | No |
| `ACCESS_GRANT_GOVERNANCE_ENFORCED` | Rejects permanent AccessGrant writes outside approved access-control and staff-lifecycle service contexts; enabled in production | No |
| `GOOGLE_SHEETS_MAX_RETRIES` | Maximum bounded synchronous Google Sheets write attempts (default 4) | No |
| `SYSUP_MAX_FILE_SIZE_MB` / `SYSUP_MAX_ROWS_PER_UPLOAD` | Maximum `/sysup` input size and non-blank rows parsed in a Render web request | No |
| `SYSUP_COMMIT_MAX_ROWS_PER_REQUEST` | Approved `/sysup` rows committed per request; remaining rows stay staged for the next commit | No |
| `TAT_REPAIR_RETRY_BASE_SECONDS` | Base delay for bounded Google Sheets quota backoff during Admin TAT repair retries | No |
| `TAT_REPAIR_CASE_DELAY_SECONDS` | Delay between Admin TAT repair case writes to stay below Google Sheets per-minute quotas | No |
| `COMPLAINT_CASES_MINI_APP_SHORT_NAME` | Telegram Mini App short name for complaint cases | No |
| `ORIGINATION_MINI_APP_SHORT_NAME` | BotFather short name for the standalone Loan Origination Mini App | No |
| `STAFF_ACTIVATION_MINI_APP_SHORT_NAME` | BotFather short name whose Mini App URL points to `/staff/activate/` for signed staff identity activation | No |
| `ORIGINATION_TEMPLATE_MAX_FILE_SIZE_MB` | PDF size limit for versioned Origination legal templates managed in Django Admin; templates use the existing `GOOGLE_DRIVE_MEDIA_FOLDER_ID` root | No |
| `ORIGINATION_FULL_RESET_ENABLED` | Testing-only gate for the active-Superuser Django Admin action that empties Origination database models while leaving Drive files and other workflows untouched; defaults to disabled | No |
| `ORIGINATION_PRODUCT_FAMILY_PURGE_ENABLED` | Testing-only gate for Origination family purge and the separate permanent selected global-product/Origination-history deletion action. Both preserve external files; only the selected-product action removes global Products. Defaults to disabled | No |
| `ORIGINATION_LAF_BOOTSTRAP_ENABLED` / `ORIGINATION_LAF_BOOTSTRAP_ACTOR` | Optional release-stage one-time blank-LAF draft bootstrap; active Superuser actor, falling back to `DJANGO_SUPERUSER_USERNAME`; disabled by default | No |
| `INVOICE_NAME_CHANGE_TEMPLATE_MAX_FILE_SIZE_MB` | DOCX size limit for governed invoice-name-change letter templates uploaded in Django Admin | No |
| `ORIGINATION_EVIDENCE_MAX_FILE_SIZE_MB` / `ORIGINATION_EVIDENCE_MAX_FILES_PER_REQUIREMENT` / `ORIGINATION_EVIDENCE_MAX_TOTAL_UPLOAD_MB` | File, requirement, and application limits for validated Origination requirement evidence stored under the restricted Drive media root | No |
| `ORIGINATION_TEST_SIGNING_ENABLED` | Enables the visibly watermarked drawn/typed-signature and controlled-stamp simulator outside production only; defaults to disabled | No |
| `ORIGINATION_ESIGN_ENABLED` | Explicit master gate for verified Origination e-signing; defaults to disabled | No |
| `ORIGINATION_SMS_PROVIDER` | `africas_talking` (default) or `advanta`, captured only when a new signing link is created | No |
| `ORIGINATION_ADVANTA_PARTNER_ID` / `ORIGINATION_ADVANTA_API_KEY` / `ORIGINATION_ADVANTA_SENDER_ID` | Advanta account and approved transactional sender; retain original-provider credentials while its links remain active | Store in deployment secrets |
| `ORIGINATION_CONDITIONAL_APPROVAL_ENABLED` | Enables the officer-confirmed, post-sign checker flow only when an immutable approved consent policy is active; defaults to disabled | No |
| `AFRICASTALKING_SMS_ENVIRONMENT` | Africa's Talking mode (`sandbox` or `production`); must agree with the application environment | No |
| `AFRICASTALKING_USERNAME` / `AFRICASTALKING_API_KEY` | Server-only Africa's Talking credentials for signing invitations and OTP delivery | Yes |
| `AFRICASTALKING_SENDER_ID` | Optional approved Africa's Talking production Sender ID | Treat as sensitive operational configuration |
| `ORIGINATION_SIGNING_LINK_TTL_HOURS` | Lifetime of an opaque signer link, bounded by the signing service | No |
| `ORIGINATION_SIGNING_BASE_URL` | Optional HTTPS origin for compact `/s/` signer links; blank falls back to `APP_BASE_URL` | No |
| `COMPLAINT_CASES_WEBAPP_REQUIRE_TELEGRAM_AUTH` | Requires verified Telegram Mini App identity for complaint case APIs | No |
| `TELEGRAM_AUTH_MAX_AGE_SECONDS` | Maximum age accepted by the shared Telegram-to-Django authentication backend | No |
| `COMPLAINT_CASE_MAX_FILES_PER_UPDATE` / `COMPLAINT_CASE_MAX_FILE_SIZE_MB` / `COMPLAINT_CASE_MAX_TOTAL_UPLOAD_MB` | Per-update count, per-file size, and total-size limits for complaint evidence uploads | No |
| `PORTAL_JBL_VISIT_MAX_FILES` / `PORTAL_JBL_VISIT_MAX_TOTAL_UPLOAD_MB` | Supporting-photo count (separate from four fixed document captures) and combined source/generated upload-size limits for one Portal JBL Visit submission | No |
| `CARTO_BASEMAP_API_KEY` | Browser-visible CARTO key for authenticated Portal map tiles; register and restrict it to the deployed Portal domain | Treat as deployment configuration |
| `ORDER_APPROVAL_MAX_FILES_PER_SLOT` / `ORDER_APPROVAL_MAX_TOTAL_UPLOAD_MB` | Per-slot count and reviewed 30 MB total limit for one Order Approval submission | No |
| `PORTAL_VOICE_INPUT_ENABLED` / `PORTAL_VOICE_PROVIDER` / `PORTAL_VOICE_MODEL` | Disabled-by-default Portal dictation pilot and approved transcription provider/model | No |
| `GROQ_API_KEY` | Server-only Groq transcription credential; enable Zero Data Retention before operational use | Yes |
| `PORTAL_VOICE_MAX_SECONDS` / `PORTAL_VOICE_DAILY_REQUEST_LIMIT` / `PORTAL_VOICE_DAILY_AUDIO_SECONDS` / `PORTAL_VOICE_USER_DAILY_REQUEST_LIMIT` / `PORTAL_VOICE_RETRY_RETENTION_MINUTES` | Recording, free-tier quota, and temporary Drive retry limits | No |
| `COMPLAINT_CATEGORY_AI_MODE` | Complaint-category inference mode (`off`, `shadow`, or `suggest`); start in `shadow` before staff-visible rollout | No |
| `COMPLAINT_CATEGORY_AI_API_URL` / `COMPLAINT_CATEGORY_AI_MODEL` | Provider base URL and explicitly configured model for advisory complaint-category inference; Google AI uses the native `generateContent` contract | Treat as deployment configuration |
| `COMPLAINT_CATEGORY_AI_API_KEY` | Server-only credential for advisory complaint-category inference | Yes |
| `COMPLAINT_CATEGORY_AI_TIMEOUT_SECONDS` / `COMPLAINT_CATEGORY_AI_MAX_TOKENS` / `COMPLAINT_CATEGORY_AI_PROMPT_VERSION` / `COMPLAINT_CATEGORY_AI_TOKEN_MAX_AGE_SECONDS` | Bounded provider-call and signed-evidence settings for complaint-category inference | No |

When adding a new configuration value, add it to `.env.example` with a placeholder (never a real value) in the same change, and add it to this table.

---

## Architectural model

Use this model when reasoning about changes:

```text
Telegram groups / Telegram Mini Apps
                 |
                 v
       Django HTTP/API boundary
                 |
                 v
      Workflow application services
                 |
       +---------+----------+
       |                    |
       v                    v
 Django database       Google integrations
       |              (Sheets / Drive)
       v                    |
 Audit and state            v
                    Staff-facing registers/files
```

### Intended responsibilities

**Telegram**

- Receives forwarded messages, commands, files, and replies
- Supplies signed Mini App identity data
- Launches workflow interfaces
- Delivers confirmations, errors, and operational notifications

**Django**

- Validates requests and identities
- Applies business rules
- Stores canonical workflow state and audit history
- Enforces idempotency and data integrity
- Generates files
- Coordinates external integrations

**Google Sheets**

- Provides staff-facing registers and reporting
- May provide explicitly designated manual-entry fields
- Must not silently become an uncontrolled second database

**Google Drive**

- Stores workflow media and supporting documents when configured

### Source-of-truth rule

For every field changed or introduced, identify its owner:

- `backend-owned`
- `sheet-owned`
- `formula-owned`
- `derived`
- `immutable`

Do not implement bidirectional synchronization without defining conflict behaviour. Prefer Django as the authoritative system for workflow state and use Sheets as a synchronized operational view.

---

## Critical invariants

These invariants must be preserved unless the task explicitly redesigns them and includes migrations, tests, and documentation.

### 1. Raw input must remain auditable

Never overwrite or discard original Telegram/WhatsApp content merely because parsing succeeds. Raw input, processing status, parsed output, and errors should remain traceable.

### 2. Processing must be idempotent

Telegram may retry webhooks. Users may resubmit Mini App forms. Networks may retry requests. A repeated request must not silently create duplicate cases, payments, approvals, farmer records, requisitions, or media.

Use and preserve:

- Telegram message identifiers
- Group identifiers
- Message/content hashes
- Request IDs
- Existing unique constraints
- Explicit duplicate checks
- Transactional state transitions

Do not weaken database constraints to make a failing test pass.

### 3. Group context must not leak

Most Telegram message IDs are only meaningful with their group/chat context. Queries involving group-routed data must include the correct group or configuration scope.

Do not assume all users should see all configured groups. Portal aggregation is an existing behaviour, not a universal authorization rule.

### 4. Authentication is not authorization

A valid Telegram `initData` signature proves Telegram identity. It does not prove that the user is an approved JBL/Jawabu staff member or that they may operate every workflow, branch, group, or stage.

When adding protected behaviour, enforce both:

- cryptographic Telegram authentication (see [Telegram Mini App authentication](#telegram-mini-app-authentication)); and
- business authorization by approved identity, role, branch, group, or workflow.

### 5. Workflow transitions must be validated server-side

Never trust a client-provided status, stage, amount, role, branch, or decision without server-side validation.

For staged workflows:

- Validate the current state
- Validate the requested transition
- Validate required fields and attachments
- Validate actor permissions
- Record the actor and timestamp
- Preserve transition history

### 6. Financial and identifier values require precise handling

Do not use floating-point arithmetic for money. Use `Decimal` and database decimal fields. All monetary amounts in this system are KES unless a workflow explicitly states otherwise.

Normalize Kenyan phone numbers and IDs (e.g. `+254...` / `07...` variants) through shared helpers. Do not duplicate ad hoc normalization in views or JavaScript when a service already exists.

### 7. External synchronization failure must not corrupt local state

Google Sheets or Drive may be unavailable. Code must distinguish:

- local transaction success
- external synchronization success
- retryable external failure
- permanent validation failure

Do not mark a record fully synchronized before the external operation succeeds. Preserve retry metadata and useful error information without exposing secrets to users.

### 8. Files must be validated before processing

Apply configured size/count restrictions. Validate content type, extension, and parser expectations. Treat uploaded spreadsheets, PDFs, images, and WhatsApp exports as untrusted input.

Do not trust user filenames for storage paths. Use safe generated names and preserve original names only as metadata.

### 9. Production errors must not expose internals

Log full exceptions server-side. Return a stable, user-safe error response. Do not return stack traces, database errors, file paths, service-account details, raw Google API responses, or secrets.

### 10. Audit records must be append-oriented

Case updates, workflow events, decisions, sync attempts, and staff actions should be recorded rather than destructively rewritten. Correcting a mistake should usually create a new event/update while preserving history.

### 11. Timestamps are timezone-aware and locally meaningful

JBL operates in Kenya (`Africa/Nairobi`, UTC+3, no DST). Use `django.utils.timezone` for all datetime handling; never construct naive datetimes for TAT/stage calculations. When displaying times to staff in Mini Apps or Sheets, convert from UTC storage to `Africa/Nairobi` at the display boundary, not in the database layer.

---

## Security and privacy rules

### Never commit

- `.env`
- Telegram bot tokens
- Telegram webhook secrets
- Django secret keys
- API auth tokens
- Google service-account JSON
- private database URLs
- customer IDs, phone numbers, photos, signatures, invoices, chat exports, or production spreadsheets
- private Google Sheet or Drive identifiers unless explicitly approved and non-sensitive

Update `.env.example` with placeholders when adding configuration.

### If a secret is accidentally committed

Treat this as an incident, not a cleanup task:

1. Rotate the credential immediately at the source (Telegram BotFather for bot tokens, Google Cloud Console for service accounts, Django settings for secret key) — a `git revert` alone does not invalidate an exposed secret.
2. Do not rely on removing the file from the latest commit; it remains in Git history unless history is rewritten, which has its own risks on a shared repo and should be coordinated, not done unilaterally by an agent.
3. Report what was exposed, for how long, and what was rotated in the PR/commit description.

### Historical repository data

The repository has contained operational spreadsheets, WhatsApp exports, and customer media. Deleting a file from the working tree does not remove it from Git history.

Agents must not:

- copy production data into tests or fixtures
- quote customer data in commits or pull requests
- add generated customer files to the repository
- use real tokens in CI checks
- assume private Git hosting is sufficient data protection

Use synthetic fixtures.

The executable repository check is `python scripts/audit_tracked_artifacts.py`.
Controlled binaries are ignored by default and must be reviewed and hash-pinned
before they are committed. See
[`docs/repository-data-artifact-policy.md`](docs/repository-data-artifact-policy.md)
for the allowlist, sanitized-fixture, and historical-response procedure.

### Telegram webhook

The production webhook must require `TELEGRAM_WEBHOOK_SECRET`. Preserve constant-time secret comparison. Do not add alternate unauthenticated webhook routes.

### Telegram Mini App authentication

Do not reimplement Telegram `initData` validation separately for new workflows. Reuse or extract a shared authenticator that:

1. Parses the query string
2. Removes the supplied hash
3. Constructs the canonical data-check string
4. Derives the signing key from the bot token
5. Calculates HMAC-SHA256
6. Uses constant-time comparison
7. Checks `auth_date` age
8. Returns a normalized Telegram user identity

Tests must cover invalid hash, expired data, malformed payload, missing user, and valid payload.

### Manual APIs

Endpoints intended for scripts/admin operations must require `API_AUTH_TOKEN` or stronger authorization. Do not use obscurity or an uncommon URL as protection.

### CSRF exemptions

`@csrf_exempt` is permitted only when a route has an appropriate non-cookie authentication mechanism, such as Telegram webhook secret validation or verified Telegram `initData`.

Every new exemption requires an explicit reason and tests proving unauthorized requests are rejected.

### Logging

Logs must be useful without leaking full personal data or secrets. Prefer record IDs, group IDs, workflow names, and correlation IDs. Redact tokens, authorization headers, signed Telegram payloads, credentials, and sensitive document content.

---

## External API limits and backoff

Origination phone registration uses `origination/services/phone_identity.py` and
`daraja_phone_identity.py`, capability `origination.identity.phone.verify`, and
`ORIGINATION_PHONE_ID_CHECK_ENABLED` (default false). The pilot is server-enforced
IT-only, plus active Superuser; no other workflow's grant supplies authority.
`ORIGINATION_PHONE_ID_CHECK_DAILY_LIMIT` defaults to 50 and must be 1..50.
`DARAJA_ENVIRONMENT` is sandbox/production; `DARAJA_CONSUMER_KEY`,
`DARAJA_CONSUMER_SECRET`, `DARAJA_SHORTCODE`, and the separate stable
`DARAJA_PHONE_ID_HMAC_KEY` belong in the deployment secret store. Never perform
real calls by default. No provider retries, callbacks, Sheets publication,
workflow revisions, signing changes or automatic expiry deletion are permitted.
Operational rollback is disabling the flag; destructive schema reversal is
`python manage.py migrate origination 0009_signer_sms_provider`, then
`python manage.py migrate core 0206_advanta_integration`, only after authorized
backup/export and checking for later migrations. See ADR 0058 and
`codebase-analysis-docs/assets/PHONE_ID_CHECKS.md`.

Both Telegram and Google APIs enforce rate limits that this platform can realistically hit during bulk operations (bulk Sheet reconciliation, mass notifications, large imports):

- **Telegram Bot API**: expect `429` responses with a `retry_after` value during bursts (e.g. broadcasting to many groups, rapid `setMyCommands` calls). Respect `retry_after` rather than a fixed retry interval; do not busy-loop retries.
- **Google Sheets/Drive APIs**: expect quota errors (HTTP 429/`RATE_LIMIT_EXCEEDED`, or `403` quota variants) under bulk writes. Batch reads/writes where the API supports it instead of per-row calls, and back off with jitter on retry.

When adding or modifying bulk operations, make retry/backoff behaviour explicit and covered by a test (mocking the rate-limit response), rather than relying on the caller happening to be slow.

---

## Coding conventions

### Python

- Confirm the actual pinned Python/Django versions in `requirements.txt`/`pyproject.toml` and `runtime.txt` before assuming a specific version — treat any version stated elsewhere in older docs as a starting point to verify, not a guarantee.
- Use four-space indentation
- Use `snake_case` for functions, variables, modules, and model fields
- Use `PascalCase` for classes and Django models
- Prefer type hints for new service-layer functions
- Prefer small pure helpers for parsing and normalization
- Keep HTTP concerns in views and business logic in services
- Use `transaction.atomic()` for multi-write state changes
- Use `select_for_update()` when concurrent transitions could conflict
- Use timezone-aware datetimes through `django.utils.timezone`
- Use `Decimal` for money
- Use Django settings rather than reading environment variables throughout the codebase
- Use structured, actionable error messages and dedicated exceptions where helpful
- If a linter/formatter config exists (e.g. `ruff`, `black`, `isort`, `flake8` — check for their config files at the repo root), run it before committing rather than hand-formatting to match surrounding code by eye.

### Django models and migrations

- Every model change requires a migration
- Never edit an applied migration to change production behaviour; create a new migration
- Add indexes for frequent queue/status/group lookups when justified
- Add database constraints for invariants that must survive concurrency
- Define `related_name` deliberately
- Avoid adding nullable fields without understanding existing records and backfill behaviour
- For status fields, use `TextChoices` or the established local convention
- Preserve audit timestamps and actor fields

After model changes, run:

```bash
python manage.py makemigrations --check --dry-run
python manage.py migrate
```

When a migration is intentionally needed:

```bash
python manage.py makemigrations core
python manage.py migrate
python manage.py makemigrations --check --dry-run
```

Review generated migrations before accepting them.

### Views and APIs

A view should normally:

1. Authenticate
2. Authorize
3. Parse and validate input
4. Call a service/application function
5. Map expected errors to stable responses
6. Return a response

Do not add substantial parsing, spreadsheet logic, file generation, or state-machine logic directly to `core/api/views.py` or `portal_views.py`.

Use consistent JSON response structures within each workflow. Preserve existing clients when changing response fields.

### Services

Service functions should make dependencies and side effects clear. Prefer explicit inputs over reading request globals. Separate:

- parsing
- validation
- state transition
- persistence
- external synchronization
- notification formatting

When a function performs multiple side effects, document ordering and partial-failure behaviour.

### JavaScript and templates

- Keep Mini Apps mobile-first
- Use Telegram theme variables when available
- Do not trust client-side validation as enforcement
- Escape user-controlled output
- Keep API URLs generated from Django or centralized in one client helper
- Preserve loading, retry, empty, success, and error states
- Prevent accidental duplicate submissions
- Validate with `node --check` for standalone Apps Script/JavaScript where applicable
- Include screenshots or a clear manual test record for visible changes

### Google Apps Script

Root `.gs` files are deployed separately from Django. A change may require both source-code updates and staff-side redeployment.

When changing Apps Script:

- Avoid hard-coded secrets
- Preserve expected sheet/tab/header names or provide a migration path
- Run syntax checks
- Document deployment/version steps
- Test against a copy of a spreadsheet, not production data

---

## Workflow ownership guide

Use this table to locate the likely change surface for a given workflow, and what must be preserved when touching it.

| Workflow | Key files | Preserve |
|---|---|---|
| **Portal imports** | `services/portal_imports.py`, `core/api/portal_views.py`, `templates/portal/`, `static/miniapp/portal_imports.js`, `core/tests_portal_imports.py` | Capability- and group-scoped staging/review/commit, original-source retention, idempotent monthly worklists, and separate publication/archive state |
| **Complaint/case ingestion** | `core/api/views.py`, `services/parser.py`, `services/deduplication.py`, `services/case_updates.py`, `services/sheets.py`, `services/sheet_sync.py`, `core/models.py`, `core/tests.py`, `core/tests_data_quality.py` | Raw-message audit history, deduplication, group context, bot-owned vs. staff-owned sheet fields |
| **Complaint Cases Mini App** | `core/api/complaint_case_views.py`, `services/complaint_cases.py`, `services/complaint_register.py`, `templates/complaint_cases/`, `static/miniapp/complaint_cases.*`, `core/tests_complaint_cases.py` | Verified Telegram identity plus named group roles, a group-wide shared Pending/Resolved queue, an organization-wide allowlisted register/export, optional Sheet projection, Officer creation/reopen, Manager resolution, append-only case/evidence history, idempotent transitions, and Drive failure metadata |
| **Group/workflow configuration** | `services/group_config.py`, `services/workflow_presets.py`, `services/workflow_capabilities.py`, `services/access_control.py`, `services/telegram_command_menu.py`, `core/models.py`, `core/admin.py`, `core/tests_pipeline.py`, `core/tests_workflow_capabilities.py` | Database-managed group configuration and Mini App role capability policy; permanent policy changes require independent approval, while Django Superuser Access Grant overrides remain immediate, audit-logged, and policy-versioned |
| **Global product catalogue** | `services/product_catalog.py`, `services/product_quotes.py`, `core/models.py`, `core/admin.py`, `core/migrations/`, `core/tests_product_catalog.py` | Stable product codes, immutable effective-dated terms, Decimal money, non-overlapping publication periods, Superuser-only publication audit, explicit availability, staged unknown mappings, and version/snapshot retention on workflow cases |
| **Jawabu/FCA pipeline** | `services/jawabu.py`, `services/jawabu_master.py`, `services/jawabu_pipeline.py`, `services/fca.py`, `services/portal_workspace.py`, `services/portal_maintenance.py`, `services/portal_reporting.py`, `services/reporting_relationships.py`, `core/api/views.py`, `core/api/portal_views.py`, `templates/jawabu_farmers/`, `templates/fca_review/`, `templates/portal/`, `static/miniapp/portal.*`, `core/tests_pipeline.py`, `core/tests_portal_reporting.py` | Controlled state transitions, atomic JBL visit completion with evidence, decision history, actor/timestamp metadata, private workspace data that never expands live case access, and IT-only reports built only from the safe server-owned catalogue |
| **Jawabu customer data quality** | `services/jawabu_customer_quality.py`, `services/jawabu_data_quality.py`, `services/jawabu_validation.py`, `services/system_export.py`, `core/tests_system_export.py`, `core/tests_jawabu_data_quality.py` | Exact identifier matching only, review-only name candidates, append-only provenance, controlled branches/counties/products, and no Sheet-originated overwrite |
| **Requisitions and invoices** | `services/requisition.py`, `services/invoice_parser.py`, `services/document_signoffs.py`, `core/api/portal_views.py`, `core/models.py`, requisition templates/workbooks, `core/tests_pipeline.py` | Money handling, order numbers, filenames, generated workbook contents, physical signed-scan/source-hash binding, download authorization, idempotency |
| **Order approval** | `services/order_approval.py`, `core/api/views.py`, `templates/order_approval/`, `services/storage.py`, `core/models.py`, `core/tests_order_approval.py`, `order_approval_apps_script.gs` | Telegram authentication, lookup/suggestion APIs, attachment limits, duplicate submissions, media storage failures, sheet sync |
| **SPIN credit** | `services/spin_credit.py`, `core/api/views.py`, `templates/spin/`, `static/miniapp/spin_form.*`, `core/models.py`, `core/tests_spin_credit.py` | Analyst authorization, request-type requirements, phone/ID/amount normalization, attachment handling, completion audit fields |
| **TAT tracker** | `services/tat_tracker.py`, `services/tat_reporting.py`, `services/business_calendar.py`, `services/workflow_sla.py`, `services/workflow_timeline.py`, `core/api/views.py`, `templates/tat_tracker/`, `static/miniapp/tat_tracker.*`, `tat_tracker_apps_script.gs`, `core/models.py`, `core/tests_tat_tracker.py` | Role restrictions, branch/product scope, stage prerequisites, duplicate create requests, official business-hour SLA calculations, append-only event history, capability-scoped reporting, and idempotent escalation/reporting snapshots |
| **Google Sheets/Drive integrations** | `services/sheets.py`, `services/sheet_sync.py`, `services/sheet_schema.py`, `services/sheet_analyzer.py`, `services/live_sheet_records.py`, `services/sync_governance.py`, `services/storage.py`, `core/tests_sheets_validation.py` | Sheets remain view-only; contracts declare per-field owner, audits are explicit read-only calls, duplicate-row deletion requires post-delete immutable-ID verification and canonical re-publication |

---

## Adding a new workflow

The existing workflows (order approval, SPIN, TAT tracker, Jawabu/FCA) share a repeatable shape. When adding a new one, follow the same pattern rather than inventing a new structure:

1. **Model(s)** in `core/models.py` — include actor, timestamp, and status/stage fields from the start; register in `core/admin.py`.
2. **Service module** in `core/services/<workflow>.py` — parsing, validation, state-transition, and persistence logic, kept separate from Telegram/HTTP concerns.
3. **View(s)** in `core/api/views.py` (or a new file if the workflow is large) — authenticate → authorize → parse/validate → call service → map errors → respond. Register routes in `core/api/urls.py`.
4. **Mini App template + static assets** (if the workflow needs a UI) under `core/templates/<workflow>/` and `core/static/miniapp/` — mobile-first, Telegram theme variables, loading/error/empty states, duplicate-submit prevention.
5. **Tests** in a dedicated `core/tests_<workflow>.py` — cover authentication, authorization, valid/invalid transitions, idempotency, and any file/media handling per [Test requirements by change type](#test-requirements-by-change-type).
6. **Sheet/Drive integration** (if applicable) — define field ownership explicitly (`backend-owned`/`sheet-owned`/`formula-owned`/`derived`/`immutable`) before writing sync code.
7. **Documentation** — add the workflow to the [Repository map](#repository-map) and [Workflow ownership guide](#workflow-ownership-guide) tables, and add any new domain terms to the [Domain glossary](#domain-glossary).
8. **Environment variables** — add any new config to `.env.example` and the [Environment variables](#environment-variables) table.

---

## Development setup

### Create an environment

```bash
python -m venv .venv
```

Activate it:

```bash
# Linux/macOS
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1
```

Install dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Create local configuration:

```bash
cp .env.example .env
```

Use SQLite for isolated local work unless PostgreSQL-specific behaviour is under test. Never point local tests at a production database, Sheet, Drive folder, or Telegram webhook.

Apply migrations:

```bash
python manage.py migrate
```

Run the server:

```bash
python manage.py runserver
```

Health endpoint:

```text
GET /api/health/
```

`/api/` is the canonical API prefix. Root routes are limited to browser/Mini App
entry points, health, compact signing, and the individually reviewed compatibility
aliases in `core/api/legacy_urls.py`. Never restore a blanket root include.

---

## Validation commands

### Fast syntax and configuration checks

```bash
python -m compileall config core
python manage.py check
python manage.py makemigrations --check --dry-run
ruff check config core scripts
python scripts/check_settings_env_parity.py
python scripts/check_dependency_parity.py
python scripts/check_miniapp_write_inventory.py
python scripts/check_repository_artifacts.py
python scripts/check_dependency_vulnerabilities.py
python scripts/check_migration_graph.py
```

First-party frontend checks use the committed Node lockfile:

```bash
npm ci
npm run check:js
npm run test:node
npm run test:browser
```

### Focused tests

Run the nearest suite first:

```bash
python manage.py test core.tests_tat_tracker
python manage.py test core.tests_spin_credit
python manage.py test core.tests_order_approval
python manage.py test core.tests_pipeline
python manage.py test core.tests_sheets_validation
python manage.py test core.tests_group_reset
python manage.py test core.tests_data_quality
python manage.py test core.tests_system_export core.tests_jawabu_data_quality
```

Run a class or method when iterating:

```bash
python manage.py test core.tests_tat_tracker.TatTrackerApiTests
python manage.py test core.tests_tat_tracker.TatTrackerApiTests.test_name
```

Use the actual class/method name from the test file.

### Read-only Jawabu data-quality audit

```bash
python manage.py audit_jawabu_data_quality
python manage.py audit_jawabu_data_quality --batch <batch-uuid>
python manage.py audit_jawabu_data_quality --strict
```

This command reports active-case or staged `/sysup` exceptions only. It never
merges customers, edits Django records, or writes to Sheets/Drive.

### Full suite

```bash
python manage.py test
```

### Coverage

```bash
coverage erase
coverage run --branch --source=core manage.py test
coverage json -o coverage.json
python scripts/check_coverage_quality.py
coverage report -m
```

Coverage is reported by subsystem and compared with the reviewed baseline. See
`docs/ci-and-frontend-quality-gates.md`; do not lower the baseline as routine
test maintenance.

### Apps Script syntax

```bash
cp order_approval_apps_script.gs /tmp/order_approval_apps_script.js
node --check /tmp/order_approval_apps_script.js
```

Repeat for other `.gs` files changed in the task.

### Deployment-oriented checks

```bash
python manage.py collectstatic --noinput
python manage.py check --deploy
```

`check --deploy` may report expected local-environment warnings. Do not suppress legitimate production-security warnings without justification.

---

## Test requirements by change type

### Parser or normalization change

Add tests for:

- expected format
- missing fields
- malformed fields
- whitespace/case variants
- Kenyan phone formats where relevant
- amount/date edge cases
- multiple cases in one input
- non-target messages
- duplicate inputs

### Model/state change

Add tests for:

- valid transition
- invalid transition
- concurrent/idempotent retry
- database constraints
- actor and timestamp recording
- migration compatibility with existing data

### Authentication/authorization change

Add tests for:

- missing credentials
- malformed credentials
- invalid signature/token
- expired Telegram data
- authenticated but unauthorized actor
- authorized actor
- wrong group/branch/role

### Sheet synchronization change

Add tests for:

- expected headers
- reordered headers
- missing required headers
- formula-owned columns
- append/update distinction
- external failure
- retry metadata
- duplicate prevention
- local state after sync failure

### File/media change

Add tests for:

- valid upload
- oversize file
- unsupported type
- excessive count/total size
- unsafe filename
- storage failure
- duplicate content where hashing is used
- authorization to download/access

### Mini App UI change

Verify manually on a narrow mobile viewport and, where possible, Telegram's webview. Check:

- light and dark Telegram themes
- keyboard-open layout
- loading/error/empty states
- double-tap/double-submit behaviour
- stale session/auth data
- slow network
- long names and values
- attachment selection/cancellation

---

## External side effects

Agents must not perform real external writes unless explicitly requested and properly authorized.

Do not, by default:

- register or replace a production Telegram webhook
- call `setMyCommands` against the production bot
- write to production Google Sheets
- upload to production Google Drive
- send Telegram messages to real groups/users
- run destructive synchronization
- reset group data
- generate or expose real customer documents

Use mocks, local fixtures, test groups, copied spreadsheets, and development credentials.

If a management command can mutate external systems, inspect it before running it and state the intended target.

---

## Data migration and synchronization discipline

Before changing schemas or mappings:

1. Identify existing records affected
2. Identify external sheet columns affected
3. Define source-of-truth ownership
4. Define backfill/default behaviour
5. Define rollback behaviour
6. Add migration tests or data checks
7. Update `.env.example`, admin, scripts, and documentation as needed

Never silently reinterpret an existing status value or spreadsheet column. Introduce a mapping or migration.

For destructive reset/sync behaviour, require explicit scope and make the operation repeatable and auditable.

---

## Background work and reliability

Long-running work should not be added casually to a request/response path or a process-local thread.

Examples:

- large WhatsApp imports
- bulk Sheet reconciliation
- Google Drive uploads
- invoice parsing
- requisition generation
- large spreadsheet writes

For new critical background work, prefer a durable job model/queue. At minimum, persist:

- job identity
- requested by
- requested at
- status
- progress/counts
- retry count
- last error
- completion timestamp
- idempotency key

Do not assume a Render/Gunicorn worker will remain alive after returning a response.

---

## Refactoring guidance

The current `core` app is a large modular monolith. Improve boundaries incrementally; do not perform an unrequested "big bang" rewrite.

Preferred extraction direction:

```text
telegram_gateway
staff/authorization
group_configuration
complaints
jawabu
order_approval
spin
tat_tracker
requisitions
integrations/google_sheets
integrations/google_drive
```

When refactoring:

- preserve public routes unless migration is intentional
- preserve model/table names unless a migration is necessary
- move tests with behaviour
- avoid circular imports
- keep shared integration code workflow-agnostic
- introduce compatibility wrappers when moving heavily used functions
- make one bounded change per pull request where practical

Do not mix broad architecture refactors with unrelated business-rule changes.

---

## Documentation rules

Scheduled Portal email configuration uses `REPORT_EMAIL_DELIVERY_ENABLED` (off by default), `RESEND_API_KEY`, `REPORT_EMAIL_FROM`, optional `REPORT_EMAIL_REPLY_TO`, and `RESEND_WEBHOOK_SECRET`. Store secrets in the deployment environment secret store. `process_report_deliveries --apply` is the explicitly approved scheduled email runner; it does not change request-assisted Sheet publication or Gmail appraisal ingestion. Email requests only reserve durable work. Recipient approval and one complete current IT grant must encompass the entire disclosure scope at every send.

When behaviour changes, update the smallest canonical document that users or operators rely on.

Prefer documenting:

- current architecture
- current environment variables
- deployment steps
- staff workflow steps
- data ownership
- security model
- migration/rollback instructions

Every reviewed LAF seed must create or update one dedicated Markdown reference
under `docs/origination/` in the same change. The reference must identify the
source template and seed command and document every canonical mapping, data
type, input/system ownership, required flag, validation/choice contract, PDF
render mode or condition, repeating structure, signer/stamp slot, evidence
requirement, product-assignment rule, and the boundary between seeded semantic
configuration and human-owned alignment coordinates. Keep one file per LAF;
do not hide these contracts only in a general setup guide.

Do not create another "implementation complete" or duplicate summary file. Update an existing canonical document or place historical notes under an archive location.

Code comments should explain why a non-obvious rule exists, not repeat the code.

---

## Agent working standards

These are standing controls for this repository. They are part of the
definition of done, not follow-up documentation work.

Last reviewed: 29-July-2026. Revisit this section whenever a Mini App is added
or a settled architecture decision is explicitly reopened.

### Canonical documentation

- Record an ADR under `docs/adr/` **before** implementing a structural decision:
  an architecture pattern, model with broad operational impact, external
  dependency, workflow stage, or decision costly to reverse. Use Context →
  Decision → Consequences → Alternatives considered.
- Keep this file current in the same change as any new environment variable,
  service, capability, external API dependency, or operational rule.
- Keep `docs/glossary.md` as the shared vocabulary for workflow keys, role
  codes, capability naming, stages, and canonical staff identity fields. The
  code catalogues remain authoritative; do not create competing copies in
  individual Mini Apps.
- Append a dated, plain-language entry to `CHANGELOG.md` for every visible or
  behaviour-changing release. Record diagnosed limitations and their supported
  workaround in `KNOWN_GAPS.md` immediately.
- Add a new secret/configuration value to `.env.example` in the same change.
  Document only its purpose and the approved secret store; never a real value.

### Settled architecture

Do not reopen these decisions without stating the material change that makes
the existing choice unsuitable and obtaining explicit approval:

| Decision | Repository position |
|---|---|
| Mini App delivery | Telegram Bot API plus Django-rendered Telegram Mini Apps |
| Additional browser authentication | Existing Django users plus user-selected allauth TOTP/recovery, browser-first. P1a/P1b remain disabled; P1b.2a JSON/storage and P1b.2b.1 closed native enrollment/recovery handoff are not an operational product. Setup never grants assurance; explicit fresh password/MFA login follows. Production routes remain unmounted. Provisioning, shared replay cache, support, reviewed UI and M1 acceptance precede activation. No forced Telegram password/MFA cutover. |
| Frontend interaction | Existing Telegram UI stays server-rendered HTML/htmx/Alpine/shared JavaScript. Separate React + ADS supplies the local synthetic preview (ADR 0066) and a separately built dormant native sign-in client tested only against isolated Django/allauth sessions (ADR 0067). Exact dependency/notice/asset and source-review controls govern both. Guided onboarding is present in the closed client (ADR 0068); actual delivery/support, production transport/static integration and operational M1 remain open. No Telegram SPA rewrite or Design Lab migration approval. |
| Workflow authority | Django/PostgreSQL owns state; Sheets and Drive are synchronized operational views/files |
| PDF rendering | Use the existing server-side WeasyPrint path where a PDF is explicitly required; never rely on mobile `window.print()` |
| Portal PDF preview | `pypdfium2==5.12.1` rasterizes authorized PDFs into Portal-owned page images because Android Telegram WebView blocks protected PDF blobs and embedded Google viewer responses; `pypdf` cannot render pages and PyMuPDF's AGPL licence is unsuitable. |
| Workflow transitions | Server-side service/state-transition validation is mandatory. `django-fsm` is **not currently installed**; introducing it or replacing existing transition services requires an ADR, dependency justification, and explicit approval. |

The repository does not currently have a Nuxt/Firebase frontend. Do not document
or introduce one as if it were deployed.

### High-blast-radius confirmation gate

Always stop for explicit user approval before any of the following. Never infer
approval from a prior session, a code change, or a passing test:

- production Render deployment;
- applying a migration to production, especially one touching `auth.User`,
  `UserProfile`, `AccessGrant`, roles, or capability policy;
- changing the effective permission/capability matrix or access-grant logic;
- a schema migration without a documented rollback path;
- adding an external dependency (state why it is needed and why the closest
  alternative is insufficient);
- an operation affecting payments, disbursement, sanctions, or production
  customer financial data.

For every schema migration, state the exact reversal command in the PR/commit
and release record. For example: `python manage.py migrate core 0071_accesscontrolpolicystate_and_more`.

### Required engineering evidence

- Permission, capability, and FSM/state-transition changes require at least
  one allowed/happy-path test and one explicit denial/invalid-transition test.
- Writes reachable from Telegram/Mini App retries must have an idempotency key,
  duplicate guard, or safe upsert; do not rely on the client avoiding a retry.
- Changes to roles, access grants, or capabilities must state how active
  sessions/cache are invalidated or refreshed. Do not leave stale access live.
- Shared Mini App semantics live in `core/static/miniapp/base.css`,
  `core/static/miniapp/utils.js`, and the capability services. Reuse them;
  do not re-invent status colors, icons, feedback, or capability checks per
  Mini App.
- Recovery controls follow ADR 0052 and `docs/runbooks/miniapp-recovery.md`.
  Share the App status presentation, not authority or retry execution. New
  warning types need an owner-scoped repair or a concrete administrator handoff;
  never replay a business submission or link to a Settings dead end.
- A cross-workflow identity or access change must be labelled as affecting
  Portal, Complaint Cases, TAT, and/or SPIN rather than treated as local-only.

### Session continuity and audit readiness

- At the start of a new implementation session, recap the deployed state,
  active migrations, and open questions, then wait for confirmation before
  changing code. A previous chat summary is not authorization for an
  irreversible action.
- At the end of a notable implementation session, update `CHANGELOG.md` and/or
  `KNOWN_GAPS.md` with what changed, what remains unverified, and any action
  required from the operator.
- Access-policy changes must remain maker-checker controlled and audit logged;
  the only exception is the documented Django Superuser override for direct
  `AccessGrant` administration, which still records before/after evidence and
  increments the policy version so active Mini Apps refresh their access;
  periodically run and record the access-control audit/spot-check.
- Keep backup RPO/RTO targets, restoration-drill evidence, credential rotation,
  and emergency-access procedures in `PRODUCTION_RUNBOOK.md`. Do not claim a
  target is met without recorded evidence from a restoration drill.

---

## Commit and pull-request expectations

### Commits

Use focused, descriptive messages, for example:

```text
Fix duplicate TAT case creation on retried requests
Require staff role for SPIN analyst completion
Preserve sheet-owned status during complaint resync
Add retry metadata for Drive upload failures
```

Do not include customer data, secrets, generated production files, or unrelated formatting changes.

### Pull requests

Include:

- workflow(s) affected
- problem and root cause
- implementation approach
- security/data-integrity implications
- migrations and backfill requirements
- environment-variable changes
- external deployment steps
- tests run and results
- screenshots for Mini App changes
- rollback notes for risky changes

Explicitly call out any change to:

- authentication/authorization
- status transitions
- spreadsheet headers or formulas
- generated workbook format
- money calculations
- data deletion/reset behaviour
- webhook configuration

---

## Definition of done

A change is complete only when all relevant items are true:

- Behaviour is implemented in the correct layer
- Authentication and authorization are enforced
- Idempotency and concurrency were considered
- Data ownership and sync behaviour are clear
- Errors are safe for users and useful in logs
- Tests cover success, failure, and retry paths
- Model changes have reviewed migrations
- Focused tests pass
- Full tests pass, or unrelated failures are documented with evidence
- No secret or customer data was added
- `.env.example` reflects new settings
- User/operator documentation is updated
- External deployment steps are documented
- Visible UI changes were manually checked

---

## Agent response format

At the end of a coding task, report:

1. What changed
2. Why it changed
3. Files changed
4. Tests/checks run and their results
5. Migrations/configuration/deployment actions required
6. Remaining risks or unresolved issues

Be explicit when a test or external integration could not be executed. Never claim a production integration works based only on mocked tests.

For the platform-independence work, deliver one bounded phase at a time in the
user-specified order: Complaints, TAT, Origination, then Portal. Every phase
handoff and every proposed or completed merge/deployment must include a
change-specific checklist of additions, affected workflows, migrations,
configuration/dependencies, verification, Telegram compatibility, items to
monitor, rollback and unresolved gates. Start from
`codebase-analysis-docs/assets/PLATFORM_INDEPENDENCE_RELEASE_CHECKLIST.md`;
complete only applicable items and mark unknown/not-run items explicitly.
A separate Git branch or approval to implement is not permission to merge,
deploy, change production grants or bypass the plan's identity prerequisites.

---

## Quick decision checklist

Before editing, ask internally:

- Which workflow owns this behaviour?
- Is the code path a webhook, Mini App, manual API, management command, or background job?
- What authenticates the caller?
- What authorizes the action?
- What prevents duplicate execution?
- Which database records and external rows/files change?
- Who owns each affected field?
- What happens if Google or Telegram fails halfway?
- What audit record proves what happened?
- Which focused test file should change?

If these questions do not have clear answers, inspect more code before modifying behaviour.
