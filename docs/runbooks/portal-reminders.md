# Portal reminders

## Before enabling delivery

Deploy the Portal code and run `python manage.py migrate`. Use the same database and environment for the web and cron services. Scheduling starts off with no routes and no channels. The existing SLA checker still only records escalations.

Open **Portal → Settings**. Personal and Tables contain personal defaults and layouts. Finance contains payment packages and numbering. Recovery contains publication and system health. Reports retains scheduled reports.

A group-wide Portal IT grant or active superuser is required for reminder administration. A branch-limited IT role cannot manage a whole group. Choose the reminder group if more than one is available. Cases with no owning group are excluded. Changing a route never grants Portal access.

1. In **Teams**, choose Add route, the responsibility, an officer and optionally their manager. Use All branches for a default. A branch-specific route overrides that default. Set a separate route for rescheduled visits. For consolidated HB digests, assign the same HB recipients across branches for installation and commissioning. Temporary approval cover is separate.
2. In **Targets**, review the existing Portal stage targets in minutes. Captured targets stay with their stage. Set advance warning minutes (zero disables), escalation delay (zero includes the manager once overdue), and the payment inactivity threshold (default 1,440 minutes since the batch last changed). These settings only govern reminders.
3. In **Reminders**, select channels and a daily Nairobi time. Save reminder settings saves all three reminder panels together. Save stage TAT changes separately.
4. Choose **Preview**. Check the references and routing issues. Preview does not reserve or deliver messages. A missing manager does not block the officer. Each private recipient needs current Portal case access, including branch and product scope. HB and payment work also requires the respective view permission.
5. **Send now** asks for confirmation. It includes eligible cases already sent today, even with Daily off. Each confirmed click is a new send. Keep the screen open until the result appears. Automatic and manual runs have separate reservations.
6. Enable **Daily** and save after checking routes. Set a scheduler to run every 15 minutes (`*/15 * * * *`) with the command below. The first run at or after the chosen time picks up eligible work. Later runs pick up newly eligible destinations or cases.

```sh
python manage.py send_portal_reminders --apply
```

Omit `--apply` for a read-only preview, even before the scheduled time. Cron logs show case references and routing issues. Scheduled sends reserve each case, stage, payment batch where relevant, channel and destination once per Nairobi day. Delivery history lists the latest 50 case receipts. Accepted means the provider acknowledged submission. An uncertain or stuck sending receipt needs provider verification before an intentional resend. The automatic run skips existing reservations to avoid duplicates.

## Timing

- Deposit holds have no officer deadline. A revisit uses its agreed Nairobi date. It is due on that date and overdue the following day. A missing date needs correction.
- Other pipeline stages use the running Portal clock. Paused, terminal or missing clocks do not create a deadline. A returned case shows its current correction status. Signed orders use the existing order clock until HB release.
- Payment reviews include active pending members. Signed payments use batches awaiting a scan. These are independent of the case clock.
- Digests combine branches by destination and split after six entries. Telegram and email customer links open authenticated Case History. No case action is taken by opening a link.

## Provider setup

Configure `TELEGRAM_BOT_USERNAME` and `PORTAL_MINI_APP_SHORT_NAME` for Portal links. Keep credentials in service environment settings.

- Telegram uses `TELEGRAM_BOT_TOKEN`. DMs need linked staff Telegram accounts that can receive the bot. Group delivery goes to the configured Telegram chat. Verify its membership is authorised to see customer names across all branches before enabling this channel.
- Email uses `RESEND_API_KEY` and `PORTAL_REMINDER_EMAIL_FROM` (defaults to the configured Complaints sender). Suppressed addresses are skipped.
- WhatsApp uses the existing transport settings `COMPLAINT_WA_TOKEN`, `COMPLAINT_WA_PHONE_ID`, `COMPLAINT_WA_VERSION` and `COMPLAINT_WA_LANGUAGE`. Configure a separate approved `PORTAL_WA_TEMPLATE` with two text body parameters in order, the item count and Portal URL. No customer names go into this template.
- Staff can change private delivery under **Personal → My Portal reminders**. DM and email default on, subject to IT channel selection. WhatsApp requires explicit Portal consent and a valid staff phone. Changing the number requires renewed consent. Private preferences do not change group delivery.
