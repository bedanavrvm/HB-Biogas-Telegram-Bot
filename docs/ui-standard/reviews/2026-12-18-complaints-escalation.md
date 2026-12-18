# Complaints reminder diagnostics

Settings > Teams reuses the Complaints case reference button and muted text.
Each skipped complaint gets its own row with the branch and suggested repairs.
The existing case detail handler rechecks access. Preview and send replace the
list, and the summary distinguishes ready cases from missing routes.

Playwright `core/tests_browser/complaint_create_mobile.spec.js`, IT settings,
rendered the Telegram shell with synthetic data at 320, 390 and 768 px.
The routing.png capture at 320 px showed the reference and wrapped repair text
without clipping. The checks cover preview counts, row content and clearing
after send, then open the referenced complaint from a fresh preview. No live Telegram messages or design migration.

## Delivery channels

The IT channel form reuses the Teams checkbox and target form patterns.
Personal Telegram and WhatsApp controls use a disclosure outside the
IT-only panel so staff can opt in from their own Settings. Preview uses
the existing result area and groups counts by destination.

The same three IT settings tests cover provider availability, saving channels,
a synthetic Telegram permission prompt, WhatsApp opt-in, and the recipient
breakdown. The officer check keeps the group policy hidden. channels.png
at 320 px shows the phone suffix, provider status and wrapped labels.
Provider calls and native handset prompts require separate validation.

## IT resends

The existing preview status shows how many deliveries were sent today. The
confirmation button reads **Resend reminders** when all are repeats and
**Send and resend reminders** for a mix. The template updates the script version.
Playwright IT settings checks at 320, 390 and 768 px exercised a second preview
and resend with distinct request IDs against synthetic responses.
