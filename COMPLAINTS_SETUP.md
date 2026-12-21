# Complaints Mini App and Render cron setup

Use this guide for the verified closure workflow introduced in commit `9be9e5e9`.
Start with [staff actions](#staff-actions) to find a feature or go straight to
[Render setup](#render-setup) to schedule the worker.

[Find skipped reminders and repair routing](#escalation-setup-and-troubleshooting)

## Staff actions

HB sees **From JBL** in green for JBL complaints. JBL sees **To HB** in red.
An assigned JBL officer appears under the case information. When there is no
assignment, the name is hidden. The pencil shows only the operations your
role permits. Assignment and customer corrections have separate save buttons.

**Legacy** marks workbook imports. Read the original feedback in Complaint
History and expand **Source details** for import information. These complaints
keep their existing closure rules. **Take Photos** opens a full-height camera.
The preview preserves the whole frame, so some devices may show black bars.

Open the **Complaints** Telegram Mini App in the relevant group. Start from
the local **Complaints** queue for case actions. **Data Overview** is for
reporting and downloads. Available controls depend on your Complaints role,
group, branch and the current stage.

| What you want to do | Where to go |
| --- | --- |
| See outstanding work | **Complaints → Active**. Each active card shows the reported date in green beside the elapsed time. |
| Find cases awaiting verification | **Active → filter icon beside Search complaints → Stage → Actioned → Apply**. Open a result to see the fix. |
| Find cases with no officer | **Active → filter icon → Stage → Unassigned → Apply**. Managers can assign these from the case. |
| Change the responsible officer | As a manager, open an active case → **pencil → Assign officer** → choose **Responsible branch** if editable → **JBL officer → Save assignment**. |
| Set up managers and officers | **Settings → Teams → Team & Escalation Map**. Complaints IT edits the map. Managers can view it. |
| Find previous complaints | Open the case and follow a related complaint by its reference and date. A matching customer alone does not make an issue a repeat. |
| Report the same issue again | **Closed → open the original case → Repeat complaint**. Check the prefilled details and enter the new complaint. Tap the **x** beside the repeat reference and confirm to unlink it while keeping the copied details. |
| Download a register | **Data Overview → JBL complaints** or **HB complaints → Download Excel**. Each download uses the selected team. The shared Google Sheet uses **Addressed To**. JBL means HB reported the complaint. HomeBiogas means JBL reported it. Existing HB complaints enter the Sheet on their next edit. |
| Check a delayed update | Open the case and check **Sheet Sync**. Authorized staff can use the **Retry publication** icon at the right of Sheet Sync or review **Settings → Recovery**. Do not submit the complaint again. |

### Who closes a complaint?

| Reported by | Who records the fix | Who verifies or returns it |
| --- | --- | --- |
| JBL | HB staff | Assigned JBL officer or authorized JBL manager |
| HB | JBL officer or manager | HB staff |

For a complaint reported by JBL, follow these steps.

1. **Opened** — JBL records the complaint. An officer who creates it is assigned automatically.
2. **Acknowledged** follows the receiving team's first comment automatically. Reporting-team comments leave the stage unchanged.
3. **Actioned** — HB chooses **Mark Actioned**, describes the fix and submits. HB can do this directly if the issue is already fixed. The original deadline still applies.
4. **Closed** — The assigned JBL officer or a JBL manager checks the fix, confirms customer satisfaction and taps **Verify and close**. If the problem persists, expand **Return for action**, enter a **Reason** and tap **Return for action**. The stage returns to **Opened** and retains the original deadline and history.

For HB-reported cases, JBL marks the fix **Actioned** and HB verifies and closes.
Telegram shows **Mark Actioned** for the receiving team and **Verify and close**
for the authorized reviewer once actioned. Expand **Add comment** or **Return
for action** to switch the bottom button. Collapse the editor to return to the
stage action. Drafts stay in the form while switching editors on the same case.
Saving a comment never closes a complaint. In **Complaint History**, select
**View previous comments** to show earlier comments in their original order.

**Active** groups unfinished complaints. **Reopened** is retained for older records.
For a new occurrence after verified closure, use **Repeat complaint**. It gets a
new reference and deadline. Historical imports can retain older controls.

Use **Reported by** in queue filters to choose All, From JBL or From HB.

## Data Overview

Select JBL or HB complaints. The receiving team is HB for JBL reports and JBL
for HB reports. Choose Reported for intake cohorts or Closed for completed cases.
Cards show the current state of the selection. Closed cohorts have no active cases.

- **Operations** shows all five positions, including Closed in green.
  Only active cases can be overdue. Due soon means 24 hours
  or less. Overdue means the original deadline has passed, including verification.
  Activity uses event dates and counts distinct complaints per period. Backlog
  includes earlier outstanding cases and is hidden for incomplete histories.
- **Performance** shows the median first receiving-team response and coverage.
  Action Time adds the periods with the receiving team. Verification Time adds
  all review periods on closed cases. Total spans reporting through closure.
  Choose All cases and select a duration to inspect individual dots. The case
  selector also opens overlapping observations.
- **On Time** compares action time to the captured target, including equality.
  Only currently Actioned and Closed complaints with reliable action timing and
  a captured target qualify. Returns resume action time and remove cases from
  this percentage until actioned again. Live reminder deadlines are unchanged.
  Quality counts the first verification decision once per case and shows
  repeat returns separately.
- **Insights** ranks types, shows sample sizes and counts explicitly linked
  repeats. Recurrence intervals begin at the prior closure. Select a JBL branch
  column to sort and a cell to filter. HB has no branch matrix.

Imported cases are initially excluded. Estimated historical durations appear
separately and never contribute to action SLA. Missing timing is left blank.
Select a card, chart segment or case group to filter the register. Choose
Download Excel and filtered results for those cases. Resolution Time includes
all elapsed hours. The appended columns contain response and action dates,
action and verification hours, captured target, action SLA, active overdue hours,
returns, first verification outcome and repeat reference.

## Escalation setup and troubleshooting

### Prepare the team map

1. Sign in with Complaints IT access. Open **Settings → Teams**, expand a branch, select its **Manager**, tick the officers who report to that manager and select **Save team**. Repeat for each branch.
2. Check that both the manager and each officer have active Complaints grants covering that group and branch, and linked Telegram accounts. Resolve any **Telegram missing** labels. The map itself grants no access.
3. Have a manager assign outstanding cases using **Stage → Unassigned**. Also check that assigned officers belong to the right branch team. A case can have an officer and still lack a valid reminder route.
4. HB reports require no JBL officer or responsible branch. They never trigger manual or scheduled escalation.

Under **Settings > Teams**, Complaints IT can set the resolution target for the current group (1 to 365 whole days). The default is five completed days, including weekends. Each new case or repeat keeps the target set when it was created. Changing the setting leaves existing deadlines unchanged. Only active JBL reports are eligible for reminders.

At the default target the first reminder is eligible after 120 hours.
For example, a complaint reported on 01/12/2026 at 14:20 reaches its deadline on
06/12/2026 at 14:20 Nairobi time. The next eligible run mentions the officer and
manager in the complaint group. Further reminders are eligible from 09:00
Nairobi time on subsequent days until closure. Messages group up to ten cases
for the same recipients and contain case links. Missing routes are skipped.

### Configure reminder channels

Run `python manage.py migrate` before starting the updated web service and
worker. Use the same secrets and launcher settings on both. The migration
preserves existing daily receipts as Telegram group sends. Keep the existing
cron command with `--apply --reminders`. No extra scheduler is needed.

1. Open **Settings > Teams > Reminder channels** as Complaints IT. Select
   channels and save for the current group. Only **Telegram group** starts on.
   Clearing all choices pauses reminders without changing SLA deadlines.
2. **Setup needed** means a required server setting is absent or invalid.
   A configured switch cannot verify provider approval or handset delivery.
   Saving a channel makes already overdue cases eligible on the next run.
3. In **Preview reminders**, review the number of case deliveries per channel
   and recipient. One case can count five times when group, DM and email are
   selected for two staff. The same person in both roles receives one copy per
   private channel. A broken private contact does not prevent other valid sends.
4. Group posts mention both staff. Telegram and email use the uppercase customer
   name as the link to the exact case, falling back to the CMP reference if
   blank. Enable only for groups and inboxes authorized to see client names.
   Links still require current Complaints access.

| Channel | Setup |
| --- | --- |
| Telegram group | Configure `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME` and `COMPLAINT_CASES_MINI_APP_SHORT_NAME`. Ensure the bot can post in the group. |
| Telegram DM | Each officer and manager opens **Settings > My reminder preferences > Allow Telegram DMs**, then accepts the Telegram prompt. On older clients open the bot privately and tap **Start**. A linked account alone cannot guarantee delivery. |
| Email | Set `RESEND_API_KEY` and `COMPLAINT_REMINDER_EMAIL_FROM` using a verified sender. Reminders use the assigned officer and branch manager's staff account email addresses directly. Both must have active Complaints access for the group and branch. Missing, invalid or suppressed addresses are skipped individually. Separate recipient approval still applies to scheduled reports. |
| WhatsApp | Configure the Meta Cloud API sender and template below. Staff must opt in individually. |

#### WhatsApp Business setup

Use a registered business sender. Set `COMPLAINT_WA_TOKEN` in the service's
secret settings, `COMPLAINT_WA_PHONE_ID` to its numeric sender ID,
`COMPLAINT_WA_VERSION` to a supported Graph API version including the v prefix,
`COMPLAINT_WA_TEMPLATE` to the approved template name and
`COMPLAINT_WA_LANGUAGE` to the exact approved locale (default `en_US`).
Request a body-only template with two positional text parameters, for example

> You have {{1}} overdue complaints to review. Open Complaints at {{2}} to check the current queue.

The first value is the batch count and the second is the group Mini App link.
WhatsApp receives no client names or complaint descriptions. Provider charges
may apply. Follow the [WhatsApp Business messaging policy](https://business.whatsapp.com/policy/).

After IT enables WhatsApp, each recipient checks their staff profile's Kenyan
mobile number and opens **Settings > My reminder preferences**. Confirm the
last four digits and tick **Allow WhatsApp reminders**. Untick to withdraw.
Changing the number requires fresh consent. Never use a customer's mobile.

### Send overdue reminders from Settings

In the Complaints Mini App, open **Settings → Teams → Preview reminders** with
Complaints IT access. The preview counts eligible cases in the current Telegram
group and flags missing routes. Check the branch manager, assigned officer
and Telegram links before sending.

Select **Send reminders now** to recheck eligibility and send via all saved channels.
Manual runs can start before 09:00 for cases already due. They share the
scheduled job's daily limit per case, channel and recipient in Nairobi.
Preview again to check for remaining cases. Check the chat before investigating
an unconfirmed delivery and check the relevant provider logs. Sent means
provider acceptance. Retryable failures wait at least five minutes, up to four
attempts per day. Uncertain results are held to avoid duplicates. A fresh
preview shows today's failed or uncertain deliveries for current routes.
Keep the cron job enabled for automatic reminders.

Settings shows one section at a time. **Layouts** manages personal columns,
**Recovery** shows pending updates, **Reports** manages email schedules and
**Import** opens historical intake. Access depends on Complaints permissions.

### Which cases did the job skip?

In **Settings > Teams > Preview reminders**, IT can tap a skipped CMP reference to
open the case with normal case permissions. Each line gives the branch and the
fixes needed. Preview sends nothing and reserves no reminders. It shows current
eligibility for this group, so a later preview may differ from an earlier run.

Search the Render logs for these messages.

- `Reminder skipped` means no enabled route was available for this complaint.
- `Partial reminder routing` means at least one route was available. The
  listed problem affects only some destinations. `Sent today` shows channels
  with at least one accepted delivery before the run began. It does not
  confirm that every recipient received or read a message.
- `Reminder delivery` identifies a provider failure, retry or uncertain result.

One complaint counts once in `missing_routing` even if it needs multiple fixes.
A partial route can count in both `ready` and `missing_routing`.

For example, this training case needs both IT and a manager.

```text
Reminder skipped: CMP-101 | Training Branch | Assign a JBL officer. Set up the branch team
Reminders: {'missing_routing': 1}
```

| Message | Who can fix it and how |
| --- | --- |
| Set up the branch team or select a branch manager | Complaints IT opens **Settings > Teams**, chooses the branch, manager and officers, then saves the team. |
| Assign a JBL officer | A Complaints manager opens **Active > Stage > Unassigned**, opens the case, taps the pencil, selects **Assign officer** and saves the assignment. Saving a team alone leaves existing cases unassigned. |
| Add the assigned officer to the branch team | IT updates the team if the officer is correct. Otherwise a manager reassigns the complaint. |
| Missing branch, group, access or Telegram link | Ask the administrator to check the active branch, enabled Complaints group, current role and branch scope, and the staff member's linked Telegram account. |

Preview again after saving. Overdue JBL cases in the verification workflow stay
eligible while Opened, Acknowledged or Actioned, including after return for more
work. Closing ends reminders. Legacy direct-close cases are excluded.
Once repaired, a case can go out on the next eligible cron run. Use **Send
reminders now** only if you want to notify the group immediately.

For a read-only check across groups, run
`python manage.py drain_complaint_publications --reminders` without `--apply`.
This uses scheduled timing, including the 09:00 limit on repeat reminders.
See [Render setup](#render-setup) before enabling a job. Keep one scheduler.

## Refresh existing Drive links

New and updated JBL complaints link uploaded filenames in **Resolution
Details** for the latest fix, **Resolution Comments** for feedback and **Resolution History** for individual
updates. Drive access stays unchanged. Text copied from a workbook has no
verified file association and stays plain.

After deployment, preview the existing register from a configured Django
shell environment. Replace GROUP_ID with the exact Telegram group ID.

```sh
python manage.py refresh_complaint_links --group-id=GROUP_ID
```

Preview reads the Sheet and lists eligible complaint references. Review the
ones marked **ready** and supply each approved reference explicitly.

```sh
python manage.py refresh_complaint_links --group-id=GROUP_ID --reference CMP-123 --reference CMP-456 --apply
```

To repair only **Resolution Comments**, add `--comments-only` to both commands.
This leaves Resolution Details and Resolution History untouched.

Apply rechecks each row and rewrites only the resolution cells with known links.
Run in small batches while the register is idle. Avoid sorting or editing during
the run. Missing or duplicate references, changed text and formulas need review.
Already matching text can be relinked safely. Preview checks cell text and file
records, not existing link formatting. The command never appends rows or changes
complaint status.

## Render setup

Use **one Complaints cron job** for Google Sheets, Drive evidence, legacy
publication and reminders. The Mini App heartbeat can process a due Sheet
update while someone is using it. Cron also runs with the Mini App closed.
The five-minute interval is a check frequency. Backlogs and provider retries
can take longer.

### 1. Check the release

- Confirm the web service has deployed the workflow version or a later compatible release, including static assets and migrations. In the web service Shell, run `python manage.py showmigrations complaint_workflow complaint_publications`. Look for `[X]` beside `0001_initial`, `0002_verified_closure` and all publication migrations. If missing, finish the normal release before enabling live runs.
- In the [Render Dashboard](https://dashboard.render.com/), look for an existing cron whose command contains `drain_complaint_publications`. Update that job if present. Keep the TAT cron separate. For an existing live worker, run the preview in the web service Shell so its regular schedule continues.

### 2. Create the job in preview mode

Choose **New → Cron Job**, connect the same Git repository as the web service
and use the settings below. Render schedules use UTC. This interval works
unchanged in Nairobi. See [Render cron jobs](https://render.com/docs/cronjobs)
for scheduling, billing and manual runs.

| Render field | Value |
| --- | --- |
| Name | `jbl-complaints-maintenance` (suggested) |
| Branch | Same deployed branch as the web service, normally `main` |
| Region | Same as the web service and database |
| Root directory | Repository root, where `manage.py` lives. Leave blank for this repo. |
| Runtime | Python, same version as the web service |
| Build command | `pip install -r requirements.txt && python manage.py check` |
| Schedule | `*/5 * * * *` |
| Command for preview | `python manage.py drain_complaint_publications --reminders` |

Under **Environment**, link the relevant shared environment group or set
the equivalent values from the web service. Keep secrets in Render.

**Set these two overrides directly on the cron service**, even when using a
shared environment group. Leave the web service and shared group unchanged.

```dotenv
STAFF_BROWSER_AUTH_ENABLED=False
STAFF_BROWSER_COMPLAINTS_ENABLED=False
```

If the job fails with `staff_auth.E006` asking for a browser artifact, save
these overrides, rebuild the cron and run the preview again. Django runs
system checks before the command starts. The cron processes saved work from
both channels without serving browser sign-in or browser assets. The web
service builds and verifies those assets separately. Keep system checks on.

| Setting | What to check |
| --- | --- |
| `DATABASE_URL`, `DJANGO_SECRET_KEY`, `DEBUG` | Same production PostgreSQL database and Django secret as the web service, with debug disabled. Missing database configuration can select local SQLite. |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | Make the service account JSON available to the cron under **Secret Files**. Point this setting to its actual path, for example `/etc/secrets/credentials.json`. The account needs access to the configured Sheet and Drive folder. |
| `GOOGLE_DRIVE_MEDIA_FOLDER_ID` | Set the same parent folder ID as the web service. Use the ID alone. The cron's service account must be able to create files there. |
| Group settings | Match the web service's group and Google configuration, including `GROUP_MAPPING_JSON` if used. Check that the Complaints group and its JBL Sheet projection are enabled. |
| `TELEGRAM_BOT_TOKEN` | Same bot as the web service, with permission to post in the complaint group. |
| `TELEGRAM_BOT_USERNAME`, `COMPLAINT_CASES_MINI_APP_SHORT_NAME` | Use the registered Telegram launcher. If that pair is unavailable, the app uses `APP_BASE_URL` for links. |

Create the cron job. After the build succeeds, wait for a scheduled run or
choose **Trigger Run** while idle. Triggering during a run cancels it.
Open **Logs** and check both preview lines.

- `Reminder routing:` counts currently due reminders in preview. Check both skipped and partial routing lines above the summary. `ready` counts individual case deliveries. `missing_routing` means the branch, assignment, manager, grants or Telegram links need attention. `{}` means none are due. It does not validate every branch.
- `DRY RUN:` reports due publications and imported cases awaiting verification. Preview makes no provider calls and cannot prove delivery or Google access.

### 3. Enable the live command

In the cron job's **Settings**, edit **Command** and save. Choose **one** command.
The live command processes eligible work across all configured Complaints groups
in the connected database. Review overdue counts first, since existing cases
can generate group messages on the first live run.

**Publication and reminders**

```sh
python manage.py drain_complaint_publications --apply --reminders --limit 10 --max-seconds 50
```

**Publication only**, including while the team map is being completed

```sh
python manage.py drain_complaint_publications --apply --limit 10 --max-seconds 50
```

Removing `--reminders` stops new scheduled reminders while publication continues.
Removing `--apply` returns the job to preview and stops live processing by this cron.
While the Mini App is visible and online, it immediately requests publication
after saving. Each request processes one compatible Sheet batch or one Drive
file up to 1 MiB. The app continues for up to five requests while work is due,
then refreshes the open complaint. New rows and edits have equal priority.
Cron handles larger files, remaining work, disconnected sessions and scheduled
retries. Provider backoff still applies to both paths.

### 4. Verify and troubleshoot

For **Saved; upload pending.**, check for a recent `APPLY` run. A preview
or a failed Django system check cannot upload files. Refresh the complaint
after the run. Avoid submitting the same evidence again.

To inspect the queue without accessing file contents, run this in the web
service Shell against the same database as the cron.

```sh
python manage.py shell -c "
from django.db.models import Count
from django.utils import timezone
from complaint_publications.models import UploadFile
from complaint_publications.services import RUNNER
from core.models import DurableJobRunnerHeartbeat
runner = DurableJobRunnerHeartbeat.objects.filter(pk=RUNNER).first()
print('Last worker heartbeat', timezone.localtime(runner.heartbeat_at).strftime('%d/%m/%Y %H:%M'), runner.status) if runner else print('No worker heartbeat')
rows = UploadFile.objects.filter(evidence__upload_status__in=['pending','failed'])
print(list(rows.values('operation__status','operation__attempts','operation__last_error_code').annotate(files=Count('pk')).order_by('operation__status')))
"
```

Zero attempts with a stale or absent heartbeat suggests the worker is not
processing this database. For repeated attempts, check the error code and
the cron's own folder and credential settings. For terminal failures use
**Settings → Recovery** after correcting the cause.

| What you see | What to do |
| --- | --- |
| `APPLY:` | Check the count remaining due over several runs. Inspected work can include retries. Confirm a known JBL update in the Sheet and check **Sheet Sync** on the same case. |
| `Reminders:` | Check `sent` against eligible cases and confirm the group message and case link. Counts are per case, so one message can cover several cases. |
| `Reminders failed` alongside a successful run | Publication continues after reminder errors. Check the bot token, launcher and logs. A green run alone cannot confirm delivery. |
| `retry`, `failed` or `uncertain` | Safe retries are limited to four attempts per case per day. For uncertain delivery check the group first. The worker avoids another send that day. |
| No **Teams** or no action button | Confirm the deployed version, reopen the Telegram Mini App, check the Complaints role and stage, and open the case from the group queue. Portal permissions are separate. |
| The Sheet stays unchanged | Check that the complaint was reported by JBL, verify the cron database and Google secret file, and review **Settings → Recovery**. A scheduled retry may still be waiting. |

More detail is available in the [routing guide](docs/runbooks/complaints-team-routing.md)
and [publication runbook](docs/runbooks/complaints-browser-publications.md).
