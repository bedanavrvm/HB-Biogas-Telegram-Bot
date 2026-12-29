# Portal branch routing

Settings → Teams reuses the Portal reminder disclosures, settings grid, labelled controls and primary and secondary buttons. The group selector separates the rosters of different Portal groups. The activation button appears after preview and disappears on edits.

The synthetic Portal shell in `core/tests_browser/portal_branch_teams.spec.js` exercises manager and officer selection, county and constituency choices, invalidated preview and activation at 360 px. Inspect `routing.png` in the Playwright output. The existing reminder tests cover tab switching and hidden administrative controls at 320 px. These local browser checks use simulated responses.
