# Delivery disclosure and workbook totals repair - 11/12/2026

Invoice deliveries now uses a native details disclosure, collapsed by default.
Its summary shows the delivery count and ready count. Expanding exposes the
existing rows and archive/restore control. Refresh updates the summary without
forcing the disclosure open. This reuses existing Portal disclosures, compact
icons, typography and colours; no new tokens or Phase 6 migration is introduced.

The reported workbook traceback failed before Drive publication. The totals
writer attempted to convert worksheet formula/text cells into Decimal solely
to choose a number format. A synthetic formula fixture reproduced the same
InvalidOperation at that exact line. The writer now calculates a format only
from actual numeric cells; otherwise the template's number format survives.
Excel SUM formulas, calculated cells and source financial amounts remain intact.
The official number allocator and retry behavior are unchanged.

Regression coverage includes formula cells, text, formatted numeric strings,
boolean cells, fractional money, and complete in-memory workbook generation
with a calculated column after shrinking the template. No production template,
customer data or retained workbook was read or changed. The precise offending
cell in the deployed template remains uninspected.

Thirty-four focused backend tests and 21 browser checks pass, including full
workbook generation with a retained calculated column and the disclosure's
default-hidden behavior. Django, JavaScript syntax and UI-registry checks pass.

Native Playwright on loopback port 8002 verifies a collapsed delivery area below
72px at mobile and desktop widths, expansion, status filters, search/clear,
review, archive/restore and upload/detail/back navigation. Inspected light/dark
screenshots at 320/390/430/1280px remain in ignored
`test-results/payment-preparation-native/`. The browser fixture uses signed
synthetic Telegram identity, ordinary scoped Portal grants and an isolated
SQLite copy. Eligibility/readiness are substituted only for local synthetic
fixtures; navigation and archive writes use real handlers.

Shared scope: `core/services/payment_documents.py` totals formatting, Portal
template/CSS/payment renderer, base-shell asset versions and UI source registry.
No models, migrations, dependencies, grants, official-number policy or production
configuration change is required. Existing saved document bytes are untouched.
Rollback is the commit as a unit; no schema or data rollback is needed.

Live provider acceptance, production regeneration and physical Telegram-device
testing remain unverified. No deployment commands or production actions are
included. This change adds no PostgreSQL-specific behavior.
