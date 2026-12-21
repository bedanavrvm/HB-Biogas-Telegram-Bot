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

## Manager intake

New Complaint reuses the required JBL officer select next to Branch. The
manager can choose after selecting a branch, without team administration.
Playwright checked the two controls on one row at 320 px (manager.png),
the change to a different branch with a single eligible officer, and the
officer ID in the submitted multipart form. HB intake keeps this field
hidden and disabled. The mobile tests used synthetic responses.

## Publication timing

The existing status indicator and form layout stay in place. In the mobile
creation test, a simulated Drive response signals queued work. Playwright
checks that a second request starts within two seconds, the upload indicator
clears and the next comment draft survives. The test captures the detail view
at 320, 390 and 768 px. This checks client scheduling with simulated responses.
