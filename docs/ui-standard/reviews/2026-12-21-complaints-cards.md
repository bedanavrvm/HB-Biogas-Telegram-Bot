# Complaints cards and detail navigation

Closed cards pair elapsed time to closure with the latest receiving-team action
date in the danger colour. Missing action dates stay blank. Active cards keep
their green report date. The existing Repeat action uses an accessible icon
opposite Back. Attachments open by default and show a count when collapsed.

Playwright in complaint_create_mobile.spec.js exercised a returned complaint,
verification, the repeat form and a saved PDF after collapsing and reopening
attachments. Reviewed closed-card.png and closed-detail.png at 320 px with
synthetic cases. The header button measures 40 px and the attachment count
sits on the same line as its heading. No design migration or permission change.

## HB reminder preview

Settings > Teams uses the same preview and confirmation. A missing HB contact
belongs to the group, so the preview displays plain text without a case link.
Playwright IT settings checks passed at 320, 390 and 768 px with a synthetic
HB routing issue alongside a clickable JBL case. No live provider calls.
