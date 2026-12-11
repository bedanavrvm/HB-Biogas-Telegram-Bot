# Compact Payment Preparation - 11/12/2026

The user's supplied guide defines two compact sections: Invoice deliveries and
Payment batches. Preparation now groups these in separate surface cards with
shared Lucide icons, a sticky heading, named upload/refresh/review/archive actions,
segmented Open/Done/Void/All filters, live counts, clearable payment-number search,
and whole-card batch links. Done and Void retain the existing completed and
cancelled API values. Cancelled cards display Cancelled, rather than Awaiting
approval; unsigned drafts display Draft.

The existing shell, font stack, theme variables, 44px compact icon controls,
status colours, money formatter, pagination and receipt dialog remain in use.
There is no new font, Tailwind dependency, remote icon package or bot footer.
Visible timestamps retain `dd/mm/yyyy HH:mm` in Africa/Nairobi. The stylesheet
uses the Portal token names (`--brand-primary`, `--color-soft`) and scopes layout
changes to `.payment-preparation`. Its active grid overrides the shell's inline
block display only to maintain section spacing. Details and approval layouts
retain their existing structures. Batch search clear and selected-filter ARIA
state use the existing field/button patterns.

Source patterns: `core/templates/portal/partials/queue_tools.html`,
`core/static/miniapp/components.css` compact icons, FCA segmented controls,
and the existing Payment Batch cards and receipt dialog. The supplied guide is
adapted to these patterns. No approved baseline, Design Lab tokens or Phase 6
migration is changed; the source ratchet records this authorized screen update.

## Verification

- Native Playwright uses the actual Django shell at `127.0.0.1:8002`, signed
  synthetic Telegram identity, an ordinary scoped Portal Operations grant, and
  a copied local SQLite database. Membership/readiness fixtures are synthetic;
  list/filter/search, archive/restore and navigation use actual Portal handlers.
- Inspected real-shell screenshots at 320px, 390px, 430px and 1280px cover light
  and dark themes in ignored `test-results/payment-preparation-native/`.
  The computed heading font family matches the shell's shared font stack.
  No horizontal overflow or page exceptions were observed.
- Native interactions cover all four status filters, accurate cancellation
  labels, card/detail/back navigation, search/no-results/clear, receipt review,
  archive/restore, refresh and upload navigation.
- Twenty-nine browser regression checks pass, covering remaining-invoice counts, accessible
  icon actions, status counts, precise money, search recovery and refresh errors,
  alongside invoice preview/upload, payment preview and signed-copy behavior.
- Fifteen backend list-pagination/allocation regressions pass. No payment state,
  eligibility, permission, allocator, workbook or storage service is changed.

## Shared scope and limits

Shared files are the existing Portal template, payment script, scoped Portal CSS,
base-shell asset versions and UI registry. No model, migration, dependency,
configuration or production-grant change is required. Roll back the commit as a
unit to restore the previous presentation; persisted workflow data is unaffected.

This is local browser verification, not a real Telegram-device or live-provider
acceptance test. Production services and deployment remain outside this change.
No PostgreSQL concurrency behavior changes, so PostgreSQL tests are not needed
for this presentation-only task. Monitor receipt actions and batch navigation
after any separately authorized deployment.
