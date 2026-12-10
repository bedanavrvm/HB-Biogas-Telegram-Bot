# Portal timing, search and order numbers

Updated 17/11/2026.

## Case timing

Case History, its progress strip, reports and TAT target settings share this order:
Intake, JBL Visit, Credit Decision, Final Decision, Order Assigned/Sent to HB,
HB Installation, HB Commissioning. Intake is the starting checkpoint; the six
following stages measure the time since their preceding checkpoint.

Only the current stage runs. Rescheduled and other visit outcomes stay within
JBL Visit. Formal deferrals pause the clock; withdrawal/rejection stops it.
Rework or an invalidated/expired approval returns timing to the affected gate.
An assigned order remains at Order Assigned/Sent to HB until its exact signed
version is accepted and released to HB. Commissioning ends delivery timing;
payment does not end it.

Known later workflow progress closes earlier stages even when their old times
are absent. Such durations display Timing unavailable, rather than zero or a
second running clock. Historical completion flags remain visible without
inventing completion dates. Backward timestamps are excluded from measured
durations. Reports retain historical/date-precision estimate labels and exclude
incomplete historical stages from live SLA measurement.

IT should review Settings / TAT targets after release. Unchanged interval keys
retain their targets. Set targets explicitly for the newly merged Credit
Decision and Order Assigned/Sent to HB boundaries; the old split targets are
not added together. Existing audited event snapshots are never rewritten.

## Search

Enter any remembered name words, in any order: `Juliet Mutegi` and `Mutegi
Juliet` both match the synthetic example `Juliet Kawira Mutegi`. Every entered
word must occur within one name field. ID, phone, order and invoice searches
retain their existing behavior. Access scope and other filters still apply
before results are paged.

## Official order numbers

Settings, the selected-case lookup, preview and generation use the same allocator.
Selection determines the group and HB/Eco-conserve partner. Mixed selections
must be separated. With multiple accessible groups, choose the group in Settings
before adjusting its sequence.

An explicit IT sequence adjustment takes precedence over older released slots.
The allocator reads the existing adjustment/cancellation audit records; it does
not delete claims or rewrite orders. An explicitly selected free slot remains
usable; only cancellations recorded after the last adjustment can override that
selection with a reusable number. Occupied and retired numbers remain
unavailable. Preview reserves nothing; concurrent generation still locks the
sequence and validates the preview revision.

If lookup fails, the number field stays empty with Unavailable as its placeholder.
The error and Retry button appear below the fields. Retry reloads the proposal
without assigning a number. Preview/generation continue to validate access,
eligibility and current numbering server-side. Order dates display `dd/mm/yyyy`;
the calendar retains an ISO machine value.

No data repair, historical timestamp backfill, migration or production action is
required by this change. Deployment and any live operational check are separate.


## Order Details - 09/12/2026

The former Order Archive is now **Order Details**. Search by order number,
customer name (words in any order), National ID, phone or customer number.
Search applies before pagination and the return link retains the search.
Select an order to open its dedicated page. Client names open Complete Case
History and its back link returns to the order. The document-history Orders
list links to this same workspace; payment document controls are unchanged.

Order Details owns order preview/download, existing additions, signed-scan
upload/replacement, storage retry and cancellation, subject to existing Portal
capabilities. Adding clients opens the existing preparation/preview flow with
the partner, date and explicit target order. No new permissions are granted.

Status badges use text as well as colour: Cancelled (red), Signed copy received
(green, only an accepted current-version scan), Awaiting signed copy (grey),
and Signed copy pending (amber, with the existing retry/review controls).
A retained signed upload prevents cancellation and additions even before its
Drive storage or approval finishes. The check runs while the order is locked,
so upload and cancellation cannot both win. Existing financial-evidence blocks
still apply. Use Cancel order, not permanent deletion; cancelled membership,
workbook versions and audit evidence remain available.

Cancellation clears the exact case/order assignment, preserves credit/final
approvals and releases eligible cases to Prepare Orders under the appropriate
HB/Eco-conserve tab. The cancelled detail offers View released cases. Existing
scope and filters still govern the queue; cancellation does not invent missing
approvals or override branch/product access. Historical cancelled membership
is retained even if cases later join another order. Number reuse follows the
existing allocator and never rewinds its counter.

Legacy orders carry a small Legacy badge. Their detail is reconstructed from
canonical historical assignments within one group, fulfilment partner and
order reference. Anchor references grant no authority. Native UUIDs distinguish
reused display numbers; ambiguous old number-only links are rejected. Missing
historical documents do not imply a new signature requirement. Historical
records without retained source bytes have no signing or cancellation action.
No batch, signature, approval or file is fabricated to make a legacy row open.

Local verification uses synthetic data and port 8002. Production order 229 was
not present locally; its reported Ready for Order/queue mismatch needs a scoped
read-only production investigation before any specific data repair is proposed.

### Detail controls and downloads - 10/12/2026

The entire order card opens the detail, including by keyboard. The close icon
returns to the retained search. The detail fills the available page width and
does not inherit the modal sheet's otherwise empty viewport height.

Download workbook uses the same named-file downloader as other Portal exports.
Payment Document History also offers its retained workbook without depending on
Drive publication. Links expire after 15 minutes; reopen the relevant page to
renew one. Downloads recheck current access and all retained members. A payment
history link also binds the exact document version and bytes; if these change,
reopen Document History and download again.

After signed-copy upload or storage retry, the open order refreshes its signoff
and status. A retained scan locks additions and cancellation while storage is
pending, as before. Existing attestation and exact-source checks still apply.

### Compact queue and detail - 10/12/2026

Use Filters to choose All orders, Active, Cancelled or Legacy. Active contains
uncancelled native orders with a retained workbook. Legacy retains the existing
historical/missing-workbook classification; a cancelled order missing its file
can also match Legacy. Apply changes the queue, Clear restores all statuses,
and closing without applying preserves the current choice. Search and paging
apply to the filtered, authorized dataset. Closing an order retains that filter.

Each card shows the date, client count and a short name summary. The entire
card opens its detail. Detail actions use labelled icons; hover/assistive labels
identify preview, download, additions, cancellation, invoice upload and Drive
actions whenever current access and order state permit them. The signed-scan
row expands to the existing upload/attestation flow. Client names and phone
links remain operational. A recorded invoice amount of zero displays KES 0;
an absent invoice displays No invoice.
