# FCA form source

The user supplied `JBL_FCA_Form_Redesigned.xlsx` on 08-Dec-2026 as the expected
Appraisal/Collections Excel and PDF layout. Its source SHA-256 is
`fd47dad04a53870f6677d8c808f9bb7ad94306537865054e482b277ef7930a0d`.

`fca_form.xlsx` retains the two sheets, embedded Jawabu logo, grouped headings,
column widths, borders, totals and approval fields. All example customer rows,
names, references, counties, dates, timestamps and personal document metadata
were cleared. Only known static labels and total formulas remain. The exact
sanitized bytes are pinned in `scripts/tracked_artifact_allowlist.json`.

Generation fills metadata and at least five numbered rows, expands beyond five
without discarding footer merges/styles, repeats the two header rows on print,
and fits each sheet to one A4 landscape page wide. Rows may span multiple pages.
Long visit notes continue on additional rows without repeating amounts.
Blank amount cells retain numeric formatting for later entry.
To be visited by expands to fit the selected officers. Approved by stays blank.
The matching HTML/PDF renderer uses the same captured fields, amounts and logo.

New reports capture the preparing actor and each selected case's County.
Collection-only manual entries may supply County explicitly; it is never guessed
from an address. Planned copies retain empty outcome/Collected fields. Free-text
collection comments remain saved but have no column in the supplied layout.
