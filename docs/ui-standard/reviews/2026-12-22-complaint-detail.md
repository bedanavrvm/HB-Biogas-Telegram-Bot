# Telegram complaint detail card · 22/12/2026

The supplied guide uses a compact header, paired contact fields, a description
and paired metadata. The Telegram card keeps the blue reference, existing
team and status colours, local Lucide sprite and the authorized correction
disclosure. The decorative clipboard drops out at 380px and below.

The sync indicator uses the case publication state. Its accessible label and
tooltip remain available when the visible label is hidden. Exceptions retain
text. Reduced motion disables the pulse and retry animation.

Run Playwright with `complaint_create_mobile.spec.js complaint_comments.spec.js
--grep "complaint layout|HB staff see|HB comments|Telegram action"`.
The synthetic shell renders native and legacy cases at 320, 390, 768 and
1280px. Inspect native.png and legacy.png. The 390px test holds a mocked
publication request to check pending and success without reloading. Other
checks cover dialing, officer assignment, HB attribution and comment drafts.
No live publication or Phase 6 migration.

The detail badges use colour and text without leading dots. The description
has no chat icon. Successful sync uses the bundled Lucide Cloud outline and
keeps its separate green pulse. The complaint layout tests check the rendered
cloud, both badge styles and the plain description. All ten focused Playwright
checks passed. The 320px and 390px native screenshots were inspected locally.

The waiting line uses a mail and clock for acknowledgement, a wrench for
acknowledged or returned cases, and a person with alternating question and
check marks for verification. Only the text announces the responsible team.
The Playwright test "Awaiting indicators" checks both motion settings and
the verification swap. OPEN.png, ACKNOWLEDGED.png and ACTIONED.png show
the static variants at 320px. The reported dates test covers returned work.
