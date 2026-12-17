# Complaint actions · 17/12/2026

The Complaints Mini App reuses the shared Telegram main action binding, inline
fallback buttons and disclosure controls. Existing server permissions determine
which transitions are offered. No design baseline or Phase 6 change.

Run the complaint_create_mobile and complaint_comments Playwright specs.
The Telegram action scenarios use a synthetic MainButton and mocked case API.
At 320, 390 and 768 px inspect verification.png for the fix, satisfaction prompt,
return disclosure and collapsed comment editor. The native button is outside
the page screenshot. Tests check its label and click target, draft switching,
preview visibility, return and closure. The comments spec checks history order,
comment disclosure and inline controls. Physical Telegram verification remains
separate.
