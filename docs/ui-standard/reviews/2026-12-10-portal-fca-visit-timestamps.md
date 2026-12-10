# FCA visit-log timestamps - 10/12/2026

The user asked to resume the unfinished FCA timestamp work. The existing
Actual visit date column now retains the visit date and adds `Logged: HH:mm`
from the captured visit event. Late entry includes the log's own date:

```text
31-May-2026
Logged: 01-Jun-2026 00:10
```

Nairobi conversion is explicit, including when another timezone is active.
The label identifies recording time; no actual visit clock time is invented.
Existing `recorded_at` data supplies the value without adding a report field,
changing report hashes or looking up newer case events for completed reports.
Historical rows without an aware, valid timestamp keep their actual date alone.
Planned, unlogged and outcome-only rows remain without a visit timestamp.

## Existing pattern and evidence

Reuse the supplied form's wrapped date cell and row-height calculation. The
same report context feeds preview, Excel and PDF. No column, CSS, template,
navigation, token or governed UI source changes; the source ratchet baseline
stays intact and Phase 6 remains on hold.

53 focused backend checks pass, including exact shared output, same-day logs,
late entry at Nairobi midnight across May/June, another active timezone, invalid
or missing historical timestamps, future/unlogged/nonphysical blanks, unchanged
report data and frozen completion. Existing permission, retry, download and
workflow-isolation checks are retained.

The native acceptance uses the real Portal shell, signed synthetic identities
and APIs on local port 8002, with a serial SQLite server. It checks both date
cases at 390px and 1280px, report-hash consistency and authenticated Excel/PDF
downloads, and denies unsigned detail requests. That native journey passes;
mobile/desktop screenshots were inspected. Ruff, JavaScript syntax, architecture
boundaries, the 224-route write inventory and the UI source ratchet also pass.
Screenshots:

- [same-day, 390px](../../../test-results/fca-timestamps-native/same-day-390.png)
- [late entry, 390px](../../../test-results/fca-timestamps-native/late-entry-390.png)
- [late entry, 1280px](../../../test-results/fca-timestamps-native/late-entry-1280.png)

## Handoff and rollback

Production code changes are limited to `portal_fca/documents.py`. Tests reuse
the Portal order suite's serial live-server harness without changing it. No
shared production module, capability, migration, environment setting or provider
integration changes. Shared documentation changes are the UI catalogue links.
The unrelated credit-email research note remains local.

Revert this commit to restore date-only cells. Saved reports, visit/audit facts,
case stages and financial data remain intact. Dedicated local PostgreSQL and
physical Telegram acceptance remain unverified; existing full-CI baseline
failures are outside this presentation change. No deployment is included.
