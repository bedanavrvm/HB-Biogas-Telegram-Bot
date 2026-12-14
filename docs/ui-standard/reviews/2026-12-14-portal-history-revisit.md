# Portal Document History and Revisit details - 14/12/2026

The user's supplied compact guides govern these two Portal screens. Document
History reuses the existing segmented tabs, queue filter button, shared filter
sheet binder, semantic badges and compact icon controls. Revisit details reuse
the current profile, identifier card, Case History link and stage action footer.
No dependencies, fonts, candidate tokens or Phase 6 migration are introduced.

## Layout and interactions

Document History places the filter beside the heading and Orders / Payments
below it. Each card groups its reference, partner/version and status above the
case count, full Nairobi timestamp and preview/open controls. Counts describe
the documents currently shown, respecting the existing history response limit.
Order links retain UUIDs so reused display numbers cannot open the wrong order.
Cancelled, signed, pending, rejected-scan and legacy states remain distinct.
Payment signed-copy upload, retry, replacement, prior scans and earlier workbook
versions retain their existing handlers. Order workbook/Drive actions remain
under the card's details when available; Order Details remains its management
workspace. Downloads retain the original bytes and current authorization.

The shared filter binder supplies focus trapping, Escape/backdrop dismissal and
focus restoration. Applying or clearing a partner reloads the current category;
payment history hides the order-only filter. Existing stale-response protection
is retained. The title still expands additional document information.

Revisit details replace the orange warning block with a neutral card: outcome
and stage, review due date, reason/comment, recorded timestamp, deferred date
and the existing next-action guidance. Comments wrap and remain escaped text.
Rejected/withdrawn cases do not display stale deferral dates. Missing facts are
identified rather than invented. The sheet delegates customer/staff names to
the shared uppercase formatter, including apostrophes. This also corrects the
same local formatter used in Case History; stored names and audit data survive.
No visit, decision, financial fact or permission is changed by this presentation.

## Source-bound evidence

- `core/tests_browser/portal_history_revisit.spec.js`: 320, 390 and 768 px;
  full date/timestamp formatting, month rollover, status colours, UUID links,
  escaped/wrapped comments and rejected/withdrawn/missing-data presentation.
  Filter right-edge alignment is within 1 px; action targets are 44 x 44 px
  with 16 px glyphs. Compact cards remain below 150 px in these fixtures.
- `core/tests_portal_history_ui.py` and
  `core/tests_browser/portal_history_revisit_native.cjs`: signed native Portal
  shell at `127.0.0.1:8002`, isolated `jbl_portal_test` PostgreSQL database,
  synthetic scoped users and loopback-only provider access. The journey applies
  and clears filters, restores focus after Escape, opens previews and the exact
  cancelled order, downloads retained payment bytes and reveals prior versions.
  Officer and read-only roles see the existing Revisit action boundary;
  opening Log visit does not submit a visit or change workflow state/history.
- Screenshots: `test-results/history-revisit-native/history-{320,390,768}.png`
  and `revisit-{light,dark}-{320,390,768}.png`. Visual inspection corrected a
  header alignment conflict, a phantom hidden chip, a small outcome badge and
  the sheet's old title-case formatter. Initial light/dark Telegram launches
  retain the current Portal theme behavior; this is not a new theme system.
- The native browser uses `en-US` and `America/Los_Angeles`; a recorded UTC
  instant on 30/11/2026 displays as `01/12/2026 01:30` in Nairobi. Date-only
  examples include `23/11/2026` and `30/01/2027`.

Existing finance action, signed-upload, compact-layout and decision-density
checks cover surrounding controls. Retained-download authorization/revocation,
Portal navigation, role separation and approval-control tests cover backend
boundaries. All 47 focused browser checks and 34 PostgreSQL checks pass,
including two signed native-shell journeys on port 8002. Logs are
`test-results/history-revisit-focused-final.log`,
`history-revisit-regression.log`, `history-revisit-native-final.log` and
`history-revisit-order-native.log`.

The broad browser run has one remaining pre-existing payment-picker timeout:
`portal_compact_finance.spec.js` cannot locate an enabled candidate checkbox.
The seven old history/replacement expectations now use the current controls
and pass. The remaining picker failure was already reproduced on unchanged
main in the previous release; no unrelated payment-picker code is changed.
The final focused command excludes only that named test. Full CI is not
claimed; existing artifact and browser-client baseline failures remain.

JavaScript syntax (201 first-party files), Python lint, architecture boundaries,
the 225-route write inventory, UI source ratchet and whitespace checks pass.
The artifact/privacy scan has the same 2,451 findings as unchanged main and
zero new findings; no artifact allowlist or legacy UI baseline is changed.

## Shared changes and rollback

Necessary shared touches are Portal template/CSS/action rendering, the detail
sheet's presentation formatter, the three static cache versions in
`core/templates/base_shell.html`, and the UI review registry/index. No shared
models, schema, capabilities, routes or external service settings change.
Rollback application/static files together and advance asset cache versions;
there is no database migration or data reversal.

Physical Telegram devices and real Drive publication are outside these local
checks. Production services remain unchanged by this release.
