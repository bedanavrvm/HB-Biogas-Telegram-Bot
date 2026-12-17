# Google Sheets publication

Django owns case data. Keep the existing heartbeat and scheduled drain commands running.
The browser and cron use the same durable jobs. Running either drain command without
`--apply` previews work without publishing.

- `python manage.py drain_complaint_publications`
- `python manage.py drain_portal_publications`

## Batching

Set `SHEET_PUBLICATION_BATCH_SIZE` on both the web service and cron runners.
The default and maximum are 10. Set it to 1 and restart those processes to
disable grouping across cases while retaining typed writes and readback.
No migration or queue reset is needed.

The Complaints worker groups existing JBL register rows by group and Complaint ID.
A new case gets a separate write. After a timeout the worker checks its reference
before allocating another row. Drive uploads keep their own receipts and retries.

Portal groups previously published Master Data or Eco-conserve rows with matching
destinations, current revisions and verified row identities. New cases, partner moves,
Orders and manual retries use individual publication. Existing updates retain
per-case ordering. New rows retain destination ordering.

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
