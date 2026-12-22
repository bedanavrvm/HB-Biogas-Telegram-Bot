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
