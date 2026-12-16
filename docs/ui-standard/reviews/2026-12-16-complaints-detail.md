# Complaints detail review, 16/12/2026

The Telegram Mini App reuses the queue team pills, case pencil, disclosure
and camera controls. The pencil exposes assignment and corrections according
to the existing case actions. Verification still takes one click. Imported
cases retain direct closure. Source wording stays in the stored history.

Playwright exercised the Complaints template with synthetic API responses in
`core/tests_browser/complaint_create_mobile.spec.js`. The complaint layout
tests capture native, legacy and camera views at 320, 390, 768 and 1280 px.
The narrow screenshot exposed stretched retry and close buttons. Both now
stay compact. Tests check the name gap, assignment disclosure, retry width,
legacy feedback, camera height and HB sender and officer visibility.

The camera stream is simulated. Physical Telegram capture and live provider
delivery remain unverified. This review changes no design baseline or Phase 6
migration approval.
