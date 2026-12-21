# Mini App email reports

## Branded overview and filtered exports

New emails contain the management overview and one Excel attachment, not a PDF.
Project-owned templates provide JBL branding, key figures, readable dates and
report scope. A bare `REPORT_EMAIL_FROM` address gets the display name JBL BOT;
you can explicitly set `REPORT_EMAIL_FROM=JBL BOT <it@your-verified-domain>`.
Explicitly configured display names are preserved. Existing frozen submissions
retain their original bytes and attachments on retry.

Complaints emails use `JBL Bot | Complaints(JBL) | Complaints overview - Monthly | 1-Jan-2026 - 31-Jan-2026`.
The source is JBL or HB. The title, frequency and period reflect the report.
Branch and county restrictions appear in the body. Email dates use the same
day, abbreviated month and four-digit year as the subject.

Other report subjects use `{TELEGRAM_BOT_DISPLAY_NAME} | {Mini App} | {Report name} -
{Frequency} | {Timeframe}` with `/ {scope}` only for an actual branch, county or
product restriction. Unrestricted subjects omit "All approved cases". The header identifies the same app/cadence
without a long heading. Scheduled cadence is captured in delivery configuration;
one-off exports say On demand. Only readable branch/county/product scope is
included, never search/customer values, auth data or numeric group identifiers.
Already frozen subjects/payloads do not change on retry. TAT attachments omit
Responsible Person and use Current stage, Case created, Case finished and
Target result. Native TAT exports retain heatmap percentages/colour/sample
comments; scheduled duration cells retain numeric two-decimal minute formatting.

The shared fluid email uses up to 900px on desktop: title and date stamp,
a short factual summary for Complaints overview/Open-case follow-up, attachment
note, up to six KPIs, full-width Needs attention, two complementary complaint
charts and top-five tables, then the footer. There is no long verdict paragraph
or app link in either HTML or plain text. Segoe UI/Helvetica Neue/Arial fallbacks
use 15px body, 14px tables, 12px KPI labels and 28px numbers (20px duration phrases).
The data-as-of timestamp sits directly beneath JBL BOT / MANAGEMENT REPORT.
Selected and comparison dates share one row, using compact unambiguous ranges
and a numeric fallback at the narrowest widths. Full dates remain in the subject
and plain-text alternative. On phones KPIs form two columns. Nested-table panel pairs stack below 600px;
charts pair with charts, tables with tables, and lone panels use full width.
Large KES figures use M/B in tiles; exact amounts remain in plain text, Excel
and the tile's title. A navy structural accent and light dividers replace coloured
box walls. Comparison arrows say more/fewer, higher/lower or longer/quicker and
use higher/lower-is-better colours; reported volume is neutral. Absolute on-time
rates are green at 80%+, amber at 60-79%, red below 60%, independently of movement.

Complaint cards show the measured median, captured targets and a comparison
where available. The current backlog has no previous-period comparison.
Durations use minutes, hours or days. First response follows the receiving
team. Needs attention highlights late actions, outstanding responses and
overall overdue work. Nairobi dates use dd/mm/yyyy. Customer-level detail
stays in the authorized workbook. Emails deliberately have no app links. Previously
supported authenticated Reports entry routes remain available, but email rendering
does not use them. Email delivery does not grant recipients Mini App access.
Sources without comparison/exception facts
(including Portal/TAT presets that do not capture a prior period) say unavailable;
they are never given fabricated previous scores or targets.
The existing project logo is embedded as a local base64 inline attachment using
[Resend Content-ID](https://resend.com/changelog/embed-images-using-cid); no
remote image URL, tracking pixel or new hosting is needed. If the packaged logo
is unavailable, text branding remains and the report can still be sent.
Two complaint chart panels use offline PNGs with the existing Pillow dependency.
Activity and timing trends use lines with markers. A single interval
uses bars. Current position and deadline bands use horizontal bars. Blue, green,
red and amber match the Mini App's meanings. Cartesian axes are darker and
thicker than the grid; zero-denominator compositions show an honest empty state.
Graphs have a bounded height (at most 220px at their 420px desktop display width).
Category/branch counts use a top-five HTML table instead of more large images.
A successfully rendered graph is not repeated as a table; unreadable/unsupported
graphs and rendering failures use a clearly labelled five-date preview instead.
Plain text retains the captured figures. Scheduled Excel attachments are capped at 2,000 rows. Images have meaningful
data alternatives and a visible latest-value summary. PNGs use the same
inline Content-ID mechanism as the logo. No interactive tabs, remote assets,
public download links, browser process or additional dependency is required.
The Excel remains the only report file; logo/graphs are additional inline images.
The existing serialized 10-MiB ceiling includes all inline image bytes.
The attachment notice is not a fake download button or a public report link.
New formatting affects only emails, never scoring/cohort rules or workbook cells.
New captures add aggregate chart/interpretation facts; already frozen deliveries
keep their exact existing bytes on retry. No migration or new setting is needed.
Actual Gmail/Outlook rendering and client-controlled dark-mode inversion still
require inbox verification; local browser previews are not that certification.

In Portal Reports, TAT Reports or Complaints Data Overview, tap the envelope
beside Excel export, enter one address and Send. The current applied filters,
including search/chart selections, are captured when the dialog opens. The
email uses the same native workbook exporter as Download Excel. It never
creates a recurring schedule or permanently approves that destination.
Existing export permission is required; schedule management remains IT-only.
Each reservation records its requester and destination; customer values and
email addresses are not included in diagnostic logs. Access is checked again
before disclosure; changed grants block the captured report rather than
silently broadening or narrowing it. Suppression also applies to one-off sends.

Close/Cancel/Escape/Telegram Back return to the existing report, without waiting
for delivery. Queued and Sending are not proof of delivery: Accepted means
Resend accepted it, while Delivered requires its signed webhook. Immediate
dispatch is best-effort and database-leased; a process restart or occupied
worker slots retains the queued work. Status checks and the existing processor
can resume it; this does not introduce an unattended retry scheduler.

Apply `python manage.py migrate report_delivery` through `0006_yearly_frequency`.
0006 adds Yearly to the frequency choices and updates the sending-time column
comment; it does not rewrite schedules or deliveries. Reverse this metadata with
`python manage.py migrate report_delivery 0005_alter_reportschedule_preset`.
Before reverting application code, pause/reconfigure yearly schedules and retain
their pending delivery evidence: older code does not understand yearly cadence.
Reversing only the report-choice metadata uses
`python manage.py migrate report_delivery 0004_reportdelivery_one_off`.
There is no data rewrite or new column in 0005. Before rolling back application
code, pause/reconfigure focused schedules and drain or retain their pending
deliveries: older code does not understand `cmp_tat`/`cmp_open`. Keep the additive
schema and disclosure history; never delete evidence to roll back.
The earlier one-off migration has its own guard:
Rollback command: `python manage.py migrate report_delivery 0003_remove_approvedrecipient_report_recipient_scope_unique_and_more`.
Disable sending first. Reversal is guarded if one-off evidence exists: retain
the additive schema when rolling back application code, or restore a verified
pre-release backup. No rollback automatically deletes disclosure evidence.
Production migrations or test emails require explicit operator approval.

Send now starts immediately after commit without a shell command. Delivery
progress appears in Settings; the web request does not wait for generation or
submission. The recurring scheduler remains a separate operator setup below.

## Mini App Settings: Portal, TAT and Complaints

Each app now owns its email report schedules and recipient approvals. Portal
offers Pipeline, Outcomes and Finance; TAT offers completed-period TAT outcomes;
Complaints offers Summary, Turnaround performance and Open-case follow-up.
Existing `complaints` schedules remain Summary without automatically creating
or activating additional schedules. No cross-workflow customer joins are made.

### Complaints report choices and comparisons

In Complaints, open **Settings > Reports > Add report**. Choose one reporting team
per schedule. Existing schedules continue to report JBL complaints. Group-wide
IT can select HB for complaints reported to JBL. HB schedules require group-wide
recipients and omit branch breakdowns. Saving a changed scope invalidates queued
work for the prior revision. Apply migration report_delivery.0007 before rollout.

Apply migration `report_delivery.0008` before deploying configurable periods.
In **Settings → Reports**, edit a Summary or Turnaround performance schedule.
Delivery frequency controls when it runs. Reporting period controls which
calendar day, Monday-based week, month, quarter or year it covers in Nairobi.

For a daily December progress report, choose **Daily**, **Month**, **To date**
and **Full previous period**. On 21-Dec-2026 the report shows **1-Dec-2026 – Today**
compared with **1-Nov-2026 – 30-Nov-2026**. The subject gives the actual dates.
The example under the selectors previews Send now as of loading Settings.
Scheduled runs use their due time. Send now uses the request time.

New schedules default to month to date against **Same elapsed period**.
At 09:00 on 21-Dec-2026 this compares through 09:00 on 21-Nov-2026.
If the earlier period is shorter, only the change calculation is capped.
**No comparison** hides previous values. **Completed** selects the most recent
finished calendar period. Existing schedules keep their completed window
and full comparison until edited. Open-case follow-up stays a snapshot.

The report selects complaints by report time before the cutoff. Both cohorts
use the latest known outcomes at generation. The attachment contains the
headline cohort only, subject to the scheduled row limit.

- **Summary** covers complaints reported in the period. Current position includes
  Opened, Acknowledged, Returned, Actioned and Closed. The activity trend uses
  event dates and can include older closures. Linked repeats, type and JBL branch
  breakdowns use the selected cases.
- **Turnaround performance** uses the same reported cohort. It separates median
  first response, action, verification and total time. Older complaints actioned
  or closed during the period are counted separately. Each return resumes the
  action clock. Action SLA includes only Actioned and Closed cases with reliable
  app timing and a captured target. Equality meets target. Verification time
  is excluded from action time. Live reminders still run through closure.
- **Open-case follow-up** shows all currently active complaints regardless of
  reporting date, grouped by stage, responsibility and deadline. It has no
  prior-period comparison.

Scheduled workbooks contain the first 2,000 matching rows, newest first. Totals
cover every match. One-off emails from Data Overview use the selected register
filters, including team and historical scope. Historical timing is shown separately
when included and never scored. Missing measurements display a dash.

For Data Overview exports, completed Nairobi periods compare with the preceding period. Partial periods
compare equal elapsed time and show the cutoff. Unbounded, drill-down and
closed-date selections omit comparisons. Customer information stays in Excel.
Capture remains in the existing repeatable-read transaction; retries reuse the
exact frozen payload even when source data or templates subsequently change.

IT opens **Settings → Email reports → Manage reports** in Portal/TAT. In
Complaints, the header **gear icon** opens the Settings panel. Add a report,
choose its cadence and Nairobi sending time, enter recipient addresses
(one per line), choose Active, and Save. Confirming approves those addresses
for that app and retained group/selected branch/product scope. The group is
kept internally, not exposed as a dropdown. Branches use configured scoped
choices, not free text. Blank scope fields mean the
whole selected group; narrower IT grants cannot approve broader scope.

The pencil edits a schedule; the send icon queues that schedule immediately.
The existing Portal Send reports now control queues all active Portal schedules
only. Closing Complaints Settings returns to the same screen and retains
unsaved fields. Credentials remain in deployment environment settings, never
in the Mini App. Suppressed addresses require explicit Admin review.

TAT reports use the existing Period Performance cohort and operational data-mode
rules. Complaints cohorts follow the selected report type above; status/backlog
are current, not reconstructed historical status. Both Excel attachments are capped at 2,000
rows for scheduled reports, with full-scope counts stated in the email. One-off
sends retain the native download's limits (Portal 2,000; TAT 10,000; Complaints
uses its existing register export). One shared runner handles all apps.

Apply `0003_remove_approvedrecipient_report_recipient_scope_unique_and_more`:
existing schedules/approvals retain Portal ownership. Pause the runner and export
or remove TAT/Complaints configurations before reversing with
`python manage.py migrate report_delivery 0002_alter_approvedrecipient_authorized_by_and_more`.
Removing workflow ownership while retaining cross-app schedules is unsafe.

Portal Pipeline, Outcomes and Finance reports can be emailed through Resend.
This is independent of Gmail credit appraisal ingestion. Sending is **off by
default**; this change does not configure DNS, contact recipients or deploy a
scheduler.

## Operator setup

1. Apply reviewed `report_delivery` migrations through `0006` in your approved
   release process. These changes affect only delivery/configuration tables.
2. In Resend, verify an organization-owned sending domain using the DNS records
   it supplies. Configure SPF/DKIM and the organization's DMARC policy. Disable
   open/click tracking for this reporting domain.
3. Store `RESEND_API_KEY`, `REPORT_EMAIL_FROM` and `RESEND_WEBHOOK_SECRET` in
   Render's environment secret store. `REPORT_EMAIL_REPLY_TO` is optional.
   The sender must use the verified domain. Restrict the API key to sending.
4. Add a Resend webhook at `/api/report-delivery/resend/webhook/` for sent,
   delivered, delivery-delayed, bounced, complained and failed events. The raw
   body is verified using Svix HMAC and a five-minute timestamp tolerance.
5. In Django Admin → Scheduled reports → Approved recipients, explicitly
   approve each address and its group/branch/product disclosure scope. A blank
   branch/product permits the whole group. An email account is not a Portal
   access grant. Scope approval is required even for Workspace addresses.
6. Add a Report schedule, select its preset, group and narrowing filters, and
   assign approved recipients. Preview the PDF; queue a test to one assigned
   address. Enable the schedule only after checking its scope and output.
7. Set `REPORT_EMAIL_DELIVERY_ENABLED=True` and schedule this command **every
   minute**, using the deployment's approved scheduler:

   ```text
   python manage.py process_report_deliveries --apply --limit 5 --max-seconds 50
   ```

   This runner is for unattended recurring schedules, not Portal Sheet
   publication. **Send now does not require it:** after the reservation commits,
   a bounded background thread claims the requested reports and submits them.
   The HTTP request never waits for workbook generation or Resend. Settings checks
   display acceptance or a safe failure reason. Reopening Settings wakes pending
   work after an interrupted process; durable leases and provider keys prevent
   duplicate submission. Two workers per process, at most 50 claims per wake,
   protect the web service. Worker restarts can interrupt progress; this is not
   an always-on job service. The minute cadence controls unattended dispatch
   latency, not five messages per schedule every minute: each occurrence is
   reserved once. More than five ready recipient deliveries drain across later
   invocations; retries obey backoff.

## Staff controls

- **Portal Settings → Email reports → Send reports now**: visible only to IT
  (or active Superusers). Confirm to queue all active schedules within your
  complete grant scopes. The app remains usable. It cannot widen recipient
  scope or send arbitrary addresses. It starts immediate background processing
  and checks delivery status automatically. Provider acceptance is not proof
  of inbox delivery; verified webhooks establish Delivered status.
- **Admin schedule → Preview / Send / Pause**: preview makes no provider call;
  Send now queues all assigned recipients; Queue test queues only the selected
  approved recipient. Tests use real approved addresses when delivery is enabled.
- **Report deliveries**: shows queued/accepted/delivered/retry/failure states,
  safe issue codes, attempts and next retry. “Accepted” is provider acceptance;
  “Delivered” is delivery evidence, not read evidence.
- **Review retry**: reuses the exact payload and key for unaccepted, still-safe
  deliveries. A changed scope/configuration requires a fresh reviewed report.
- A bounced/complained-about email is suppressed across every approval for that
  address. IT must investigate and explicitly clear suppression after review.

## Period and data rules

- Default time is 08:00 Nairobi. Configured Complaints periods follow the rules above.
  For other schedules, daily reports cover yesterday; Monday's weekly
  report covers the previous Monday–Sunday; day-one monthly reports cover the
  previous month; quarter reports run January/April/July/October day one and
  cover the previous quarter. Calendar boundaries include leap days.
  Yearly reports run January 1 and cover January 1–December 31 of the previous
  year. Monthly means the previous full calendar month, not a rolling 30 days.
  Send now and Admin preview use that same last-completed-period rule, even
  before the configured dispatch time. The settings explain the covered period;
  email headers state the exact dates. Current-backlog reports stay explicitly
  labelled snapshots, regardless of sending cadence.
- Pipeline is the **current backlog at generation**, not historical pipeline
  reconstruction. Outcomes uses activity in the completed period. Finance uses
  the period's matching cases with **current recorded financial values**, not
  historical cash flow. These bases are stated in attachments and email.
- Each recipient delivery captures summary, charts and case rows from one
  database snapshot. Its email overview and XLSX serialize those same facts. Scheduled Excel has the
  Portal's existing 2,000-row limit; summaries/charts cover all matching cases.
  Both row count and limit are shown. Narrow the scope when all rows are needed.
- Empty reports are sent unless Skip empty is selected. A failed report build
  never becomes an empty report. Email content exceeding the conservative
  10-MiB serialized payload ceiling fails instead of silently dropping files.
- After downtime, only the latest due occurrence is reserved. Older skipped
  occurrences are counted on the schedule; delayed generation is labelled.

## Reliability, privacy and recovery

- Every delivery is one recipient only. Complete current IT grant tuples and
  recipient approval are rechecked before capture and just before submission.
  Revocation, recipient edits, schedule revision changes and pauses block stale
  work. Admin permission defaults cannot bypass these checks.
- Workers claim a five-minute compare-and-swap database lease; provider calls
  use fixed HTTPS endpoints, 5-second connect and 20-second read timeouts and a
  per-delivery idempotency key. Network/provider temporary failures retry with
  bounded exponential backoff, at most six automatic attempts.
- Deleting an approving account clears its live approval reference and blocks
  pending sends; it does not prevent the existing staff hard-deletion workflow.
- Resend retains idempotency keys for 24 hours. At 23h55 after the first attempt,
  unresolved work becomes **Uncertain** and automatic retry stops. Inspect
  Resend's provider history before deciding whether a new manual send is safe.
  Never mark it failed and send again merely because the client lost a response.
- Signed webhook receipts are deduplicated, retain no recipient/body data, and
  reconcile even if the webhook arrives before the API response is persisted.
  Delivered/suppression evidence takes precedence over delayed/sent evidence.
- Report rows and exact base64 email payloads are erased after 30 days; delivery
  metadata and webhook receipts after 180 days. Each runner does bounded cleanup.
  When sending is disabled, continue retention with:

  ```text
  python manage.py purge_report_deliveries --apply
  ```

- Logs/error metadata contain safe categories, not provider response bodies,
  email addresses, IDs or customer report rows. PDFs fetch no URLs or files.
  Retained payloads are sensitive database data: apply existing backup/access
  controls. An email already delivered cannot be recalled by DB cleanup.

## Validation and rollout

Run `python manage.py test report_delivery core.tests_portal_report_insights
core.tests_portal_reporting` using the local PostgreSQL test profile for
production parity. All provider calls in tests are mocked and all cases are
synthetic. Run the Portal email Settings Playwright checks for mobile layout
and single-flight confirmation behavior.

Filtered send and presentation checks:

```text
python manage.py test report_delivery --noinput
npx playwright test core/tests_browser/report_email_export.spec.js core/tests_browser/portal_reporting.spec.js core/tests_browser/complaint_reporting.spec.js
```

These use synthetic data and mocked delivery. Browser email previews verify
layout, not Gmail/Outlook rendering or actual inbox delivery.

Full app removal (not a routine rollback): disable sending and stop the runner; export configuration
and history if required; run `python manage.py migrate report_delivery zero`.
The one-off evidence guard described above must be respected. This deletes this app's records, not Portal cases or external emails. Reapply
with `python manage.py migrate report_delivery`. Domain/DNS, provider delivery,
production migrations and scheduler operation require operator verification;
local tests do not prove them.

Provider contracts: [Resend send API](https://resend.com/docs/api-reference/emails/send-email),
[idempotency](https://resend.com/docs/dashboard/emails/idempotency-keys),
[Svix manual verification](https://docs.svix.com/receiving/verifying-payloads/how-manual).
