# Google Sheets publication

Django owns case data. The Mini App heartbeat and scheduled worker use the same leased jobs.

## Installation and rollback

1. Deploy the same build and settings to web and cron. Run the normal database migrations before starting the new code. Verify `python manage.py showmigrations sheet_publications` shows 0001 applied. The quota ledger requires one additional PostgreSQL connection per active publisher.
2. Inspect due counts with `python manage.py drain_sheet_publications`. This makes no Google calls. Adding `--reconcile` reads a sample from Google without publishing.
3. Replace the separate Portal and Complaints publication schedules with one cron job every minute (`* * * * *`). Leave scheduled reports and the heartbeat enabled. Use the existing credentials, production browser build and checks. Run the following command on a deployment already authorized for reminders.

   ```sh
   python manage.py drain_sheet_publications --apply --max-seconds 50 --reminders --reconcile
   ```

4. Omit `--reminders` to suppress chat dispatch. Reminder checks and retained file cleanup each run at most once per five minutes. The default tick reserves 19 seconds for pending legacy Complaints because the importer needs at least 18 seconds to start. Portal legacy cutover stays operator controlled.
5. Roll back batching by setting `SHEET_PUBLICATION_BATCH_SIZE=1` on web and cron. Restore prior schedules if reverting the runner. Keep the ledger and all durable jobs. The separate commands `drain_portal_publications` and `drain_complaint_publications` remain available. Never enable duplicate reminder schedules.

## Limits and recovery

The scheduled worker alternates between queues. It groups compatible edits in batches of up to 5, 10, 15 or 25 according to the available backlog. The ceiling defaults to 25. A batch taking over five seconds reduces the next selection to five. Grouped requests are limited to 1.8 MB before submission. Incompatible records fall back to smaller or individual writes.

Complaints group up to ten new records. A retry checks each reference before allocating rows. Drive uploads use separate receipts. Portal groups verified existing Master Data, Eco-conserve and Orders rows by destination. New Portal rows and partner moves retain individual checks. Updates may pass unrelated inserts while preserving order for the same case. Work older than fifteen minutes gains priority.

With `SHEET_QUOTA_ENABLED=True`, participating publishers share a rolling minute of 48 scheduled reads and 48 scheduled writes. Interactive work can use the final 12 in each pool. Unmetered clients sharing the account can still cause Google throttling. A local wait defers the operation without spending an attempt. Provider 429 responses pause calls across publishers. Repeated transient Sheets failures open the circuit for 30, 60, 120, 300 and then 600 seconds. Configuration failures pause the affected destination for five minutes. Explicit repair jobs can recheck it.

In Settings, open Recovery and expand Sheets for scoped queue age, last sync, next retry and shared request counts. Check logs for `Sheet alert` and `Sheet recovered`. The runner logs transitions for five and fifteen minute backlogs, repeated failures, schema problems, 80 percent call usage and three failed runs. A runner that never starts requires separate cron monitoring.

## Reconciliation

With `--reconcile`, an idle tick can inspect one register every fifteen minutes. It rotates across enabled Complaints, Master Data and Eco-conserve destinations and samples up to ten distinct cases from the latest 500 receipts per destination. Review the aggregate missing, duplicate, moved or differing row counts. Never import manual changes implicitly. Orders use immediate readback only.

Leave `--repair-links` off for inspection. Together with `--apply --reconcile` it permits only a guarded refresh of Resolution Comments matching the original text with known evidence. Use `refresh_complaint_links` for individual reviewed references. A missing, duplicated or conflicting row requires investigation.

## Offline load tests

Run `python manage.py test scripts.sheet_load sheet_publications.tests` against an isolated PostgreSQL test installation. The load harness uses synthetic rows and a simulated gateway. It measures database and adapter behavior, excluding real provider latency and quotas. The quota tests separately exercise shared reservations. Never extrapolate a sustained production rate from these timings.

## Checking a rollout

Compare similar loads before and after rollout. Filter application logs for
`Sheet publication type=` and compare reads, writes, elapsed milliseconds and
queue age in seconds. Counts include attempted HTTP requests, even on timeout.
Compare against verified rows, pending jobs and oldest pending age. A successful
heartbeat HTTP response alone does not confirm delivery.

If failures rise, reduce the batch size and inspect the original pending operation.
Verify the destination, header names and unique record ID before retrying.
Do not delete queue records or resubmit cases. A lost Google acknowledgement can
leave the Sheet ahead of the local receipt. Failed batches leave unverified jobs
available for recovery under the existing retry policy.
