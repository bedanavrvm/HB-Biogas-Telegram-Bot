# Portal invoice layout recovery - 10/12/2026

## Cause and change

Four privately supplied Canva-exported invoice PDFs contain readable text, but
their content streams list metadata headings before metadata values. Plain text
extraction therefore loses the printed invoice-number association and returns
`no_invoice_found`. Changing the PDF's visible appearance is unnecessary.

`core/services/invoice_pdf_layout.py` uses the already installed PDFium dependency
to recover printed rows without rendering or OCR. Only when ordinary parsing
fails, it reconstructs label-bound text for the existing parser. It requires the
HomeBiogas issuer and unique customer/table anchors, checks invoice/date/money
formats, and refuses conflicting or overlapping fields. Customer identity stays
within Bill To; serial numbers stay within their printed table column. The
captured bracketed ID is removed from the customer name as one unit.

The existing isolated worker's time/resource limits remain in force. Parsing
still precedes Drive acceptance. Repeated/merged invoice policy, scoped
authorization, exact matching, signed-order eligibility, Decimal arithmetic and
payment holds remain in the existing services. Original PDFs are unchanged.

## Verification

- All four original PDFs pass the public isolated parser. Name and national ID
  match each supplied file's identity; printed invoice number/date, subtotal,
  discount, total, payment and balance are preserved. Every balance check is OK.
  The verification report records booleans only. No supplied customer data,
  filename, PDF or screenshot is committed.
- 23 focused backend checks pass: positioned and ordinary invoice layouts,
  bracketed identity, issuer/overlap rejection, numbered continuations, merged
  invoice policy, phone matching, upload recovery, delivery limits and timeout.
- One native Playwright test passes on `127.0.0.1:8002` using real signed Telegram
  authentication, a scoped Portal IT grant, the real upload endpoint, real PDF
  worker and local test database. Only external storage/Sheet transport are
  substituted. Two synthetic reordered PDFs upload together and retain their
  exact identity/date/serial/order/Decimal values. They remain unmatched and held
  for review, without creating payments. Screenshots at 390px and 320px were
  inspected in the real Portal shell; no horizontal overflow or browser exception.
- A broader test selection found the existing
  `test_sheet_update_resolves_punctuation_aliases_and_preserves_staff_cells`
  failure: `NamedSheet.row_values` lacks `value_render_option`. The same failure
  was reproduced against unchanged main `fa4cdd87`; it is outside invoice parsing.
- UI source checks, Python/JavaScript syntax and the staged privacy scan pass.
  The repository-wide artifact audit flags existing tracked screenshots/allowlist
  mismatches outside this diff; no artifact or credential is added by this change.

Local artifacts are ignored under `test-results/invoice-layout-*` and
`test-results/canva-invoice-worker-verification.json`. Synthetic regression
fixtures are generated in `core/tests_invoice_layout.py`; no private PDF fixture
is required. Run the browser test with `RUN_INVOICE_LAYOUT=1` and
`core.tests_invoice_layout.PositionedInvoiceBrowserTests` on the area-local test
database. PostgreSQL race tests were not run: no locking/schema behavior changed.
Live Telegram, real Drive acceptance and production deployment were not tested.

## Scope and handoff

The necessary shared-code change is the existing invoice parser used by invoice
pool and order-linked uploads, plus its narrow PDF-layout helper. There are no
model, migration, settings, dependency, template, CSS, workflow or provider changes.
Completed invoice history is not reparsed automatically. Staff can retry a failed
upload through the existing recovery path after this code is released.
