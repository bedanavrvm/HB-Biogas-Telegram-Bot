# Complaints background publication

[Start here for the current Complaints workflow, team setup and Render cron instructions](../../COMPLAINTS_SETUP.md).

Browser writes and Telegram creation, resolution, comments, reopening and cached
creation follow-ups commit the complaint/action, validated original file bytes
and publication jobs in one Django transaction. A confirmed save lets staff
leave the page. Google Drive and enabled Google Sheets projections then run
through the existing integration ledger. Upload permission is checked before
the transition; a denied file never closes a complaint.

Telegram creation includes selected originals in the first save. It no longer
starts a second client request that can reset a newly typed verification draft.
Saved evidence shows publication pending until Drive confirms completion. The
old `finish-created` endpoint remains available for cached clients and retains
their originals through the same durable boundary.

## Deployment requirement

Apply the checked-in complaint_publications and complaint_workflow migrations.
The Mini App can request a short publication pass while active. Schedule one
independent Complaints worker every five minutes (`*/5 * * * *`) to cover
closed sessions and delayed retries. Keep the TAT schedule separate.

On the cron service alone, set `STAFF_BROWSER_AUTH_ENABLED=False` and
`STAFF_BROWSER_COMPLAINTS_ENABLED=False`. Otherwise a Python-only build
can fail with `staff_auth.E006` before processing the queue. Keep the web
service's browser settings and artifact verification unchanged.

Preview due publications and overdue reminder routing without provider calls.

```sh
python manage.py drain_complaint_publications --reminders
```

Review missing routes under [Settings → Teams](complaints-team-routing.md).
Configure the Telegram bot token and Complaints launcher before enabling
reminders. Use the following scheduled command for both functions.

```sh
python manage.py drain_complaint_publications --apply --reminders --limit 10 --max-seconds 50
```

Omit `--reminders` for publication alone. JBL branch escalations start at the captured deadline
(default 120 hours). Subsequent reminders run from 09:00 Nairobi time each day while
the case stays active. Each group message mentions the assigned officer
and branch manager and links up to ten complaints, earliest deadline first.
Tap a customer name in the Telegram table to open the complaint. Age counts
completed 24-hour periods. **Verify** means HB has actioned the case and JBL
needs to confirm the fix. If Telegram rejects the rich format as unsupported,
the bot sends an expandable list instead. A timeout never triggers this fallback.
Scheduled runs skip deliveries already sent that day.
Complaints IT can use **Settings > Teams > Preview reminders** to see how many
deliveries were already sent today. Confirm to send both JBL escalations and eligible private HB summaries
again, including those already sent. Repeat preview and confirm for each resend.
Each confirmation keeps a separate receipt. Replaying the same request is safe. An uncertain delivery waits until the
next day. Check failed and uncertain receipts after provider outages.

### HB daily summary

Apply migration `complaint_workflow.0005_hb_digest` before updating the worker.
The same cron command sends a private group-wide summary on its first run at or
after 09:00 Nairobi time. Keep the cron schedule running through the day.
IT can also preview and send from Settings > Teams before 09:00. A manual send
counts for the day. A new confirmation can resend. Counts represent case
deliveries, so one summary covering ten cases contributes ten per destination.

Enable Telegram DM and/or email in Teams. Active staff with the Complaints
HB_STAFF grant and queue access receive all branches within their group,
including cases without an assigned officer. Telegram needs a linked account
and bot permission. Email uses the staff address and respects suppressions.
No HB summary goes to the group chat or WhatsApp.

The summary includes JBL complaints waiting on HB, HB reports waiting on JBL,
and HB reports ready for HB verification. Closed cases and cases awaiting JBL
verification are excluded. All pending ages qualify. Overdue uses the stored
deadline when present. Telegram DMs show a Customer, Age and Status table
for each nonempty section. Tap a customer to open the complaint. Long tables
repeat the section heading on continuation messages. An unsupported format
falls back to expandable lists.
An uncertain or partially delivered digest is held for the day to avoid duplicates.

Without `--apply`, the command only counts due work: it makes no provider calls
and deletes no staged bytes. The worker uses the deployment's existing database,
Google credentials, Drive folder rules and Sheet projection configuration. No
new browser credential or storage service is needed. Native creation, resolution,
comment, reopen and cached follow-up actions enqueue through this publisher. Concurrent workers claim
and fence jobs through PostgreSQL; a live transfer renews its lease. Restarted
transfers query their retained resumable session and reconcile remote acceptance
with a stable operation marker before creating a new object.

This schedule is **not** commissioned by application changes. Check its heartbeat
before releasing changes that enqueue publications. Keep the existing
default-off browser release flags and follow the staff browser production
runbook before release. Building assets alone does not start a publisher.

## Progress and recovery

Each file has one percentage: measured browser receipt contributes 0–49%, the
validated durable Django receipt is 50%, acknowledged Drive bytes contribute
50–99%, and a verified result committed to canonical evidence is 100%.
The saved-record panel polls while visible/online and offers explicit refresh.
It distinguishes a queued file, scheduled retry, unavailable publisher and
failure needing Complaints IT. Successful files remain usable independently.

Transient provider failures use eight attempts, exponential delay from one
minute up to one hour, jitter and any longer provider `Retry-After`. A rate-limit
403 is transient; authorization errors are permanent. Disabled groups or Sheet
projections pause work without consuming the retry budget. Existing integration
circuit protection and short external-call budgets still apply.
Where a legacy Sheet adapter returns only `False`, the worker treats that as
temporary unavailability and uses its bounded retry schedule; provider-specific
headers cannot be recovered from a boolean result.

An active Superuser or staff with the **Complaint Cases IT** role may review
Workspace tools → Publication needs attention or Django Admin → Complaint
publication files → Needs attention. Other workflow IT grants supply no access.
Restore publisher health or correct provider configuration first, then use
**Retry failed publication**. This creates an audited successor job; failure
history, canonical records and evidence identities survive. Do not clear live
leases, delete retained payloads or ask staff to re-enter a saved complaint.
No outbound alerts or notification centre is introduced.

Drive retries do not require Sheet projection. A group with Sheets disabled, or
an HB-to-JBL case that does not use the JBL register, can still retry saved
evidence. Disabled Sheet jobs stay paused. An explicit request to refresh a
Sheet snapshot still requires that case's projection to be enabled.

The case detail and recovery entry use the same shared group queue as complaint
actions. Branch-scoped staff can open and comment on visible group cases;
evidence viewing/uploading and IT corrections retain their separate capability
and scope checks. Other groups and other Mini Apps grant no authority.

## Retention and rollback

Successful temporary bytes become eligible for bounded cleanup **24 hours after
verified publication**. Private resumable URLs are removed with those bytes.
Unpublished committed originals have no automatic expiry: retain them until IT
resolves the publication. Uncommitted staging attempts expire after 24 hours.
Receipts follow the owning complaint's governed retention/deletion closure.
Raw file bytes and resumable URLs are excluded from the browser JSON, logging
and Admin fields.

Monitor the `complaint_browser_publications` runner heartbeat, due backlog,
dead-letter jobs and retained payload storage. A heartbeat older than 15 minutes
produces an in-app diagnostic. Run cleanup through the scheduled command; each
pass is bounded to 100 abandoned attempts and 100 successful payloads.

Roll back application code without dropping these tables. Reversing the initial
migration refuses a populated upload ledger to preserve originals and receipts.
Removing that guard or deleting the ledger requires a separate reviewed data
retention decision. No schema or permission migration is required for the
11/12/2026 reliability repair. Roll back code/static assets together, retain the
publication tables and original bytes, and continue draining already saved jobs.

Design decisions and local verification:
[Settings recovery and legacy receipt guide](sheet-recovery-and-legacy-receipts.md),
[design record](../../browser/STITCH-DESIGN-DECISIONS.md),
[source-bound review](../ui-standard/reviews/2026-10-28-complaints-stitch-components.md).
