'use strict';
// Opt-in acceptance against the synthetic loopback FCA server used by portal_fca_live.spec.js.
const {test, expect} = require('playwright/test');
const crypto = require('node:crypto');
const fs = require('node:fs');
test.skip(!process.env.PORTAL_FCA_LIVE, 'Requires synthetic local fixtures on port 8002.');

test('native Portal keeps uppercase names and exact money in FCA preview', async ({page}) => {
  const fields = {auth_date: String(Math.floor(Date.now()/1000)), user: JSON.stringify({id:980001, first_name:'Synthetic Officer'})};
  const secret = crypto.createHmac('sha256', 'WebAppData').update('synthetic-fca-browser-token').digest();
  fields.hash = crypto.createHmac('sha256', secret).update(Object.keys(fields).sort().map(key => `${key}=${fields[key]}`).join('\n')).digest('hex');
  await page.route('**/*', route => new URL(route.request().url()).origin === 'http://127.0.0.1:8002'
    ? route.continue() : route.abort());
  await page.setExtraHTTPHeaders({'X-Telegram-Init-Data':new URLSearchParams(fields).toString()});
  await page.addInitScript(initData => {
    window.Telegram = {WebApp: {initData, ready(){}, expand(){}, onEvent(){}, offEvent(){},
      enableClosingConfirmation(){}, disableClosingConfirmation(){}, themeParams:{}, colorScheme:'light',
      BackButton:{show(){},hide(){},onClick(){},offClick(){}}, HapticFeedback:{notificationOccurred(){}}}};
  }, new URLSearchParams(fields).toString());
  const failures = [];
  page.on('pageerror', error => failures.push(error.message));
  await page.setViewportSize({width:390,height:844});
  await page.goto('http://127.0.0.1:8002/portal/s/jbl/');
  await expect(page.locator('.fc-name').filter({hasText:'SYNTHETIC FCA CLIENT'}).first()).toBeVisible();
  await page.goto('http://127.0.0.1:8002/portal/s/fca/');
  await page.locator('#fca-new').click();
  await expect(page.locator('#fca-selected-officers button')).toHaveCount(1);
  await page.locator('#fca-date').fill('31-May-2027');
  await page.locator('#fca-date').dispatchEvent('change');
  await page.locator('#fca-collection-tab').click();
  await page.locator('#fca-add-manual').click();
  await page.locator('[data-fca-collection-field="name"]').fill("Jane Ndun'Gu");
  await page.locator('[data-fca-collection-field="balance"]').fill('1000.50');
  await page.locator('[data-fca-collection-field="target"]').fill('1000.00');
  await page.locator('#fca-collection-save').click();
  await expect(page.locator('#fca-collection-rows')).toContainText("JANE NDUN'GU");
  await expect(page.locator('#fca-collection-rows')).toContainText('KES 1,000.5');
  await page.locator('#fca-date').fill('01-Jun-2027');
  await page.locator('#fca-date').dispatchEvent('change');
  await page.locator('#fca-preview-button').click();
  await expect(page.locator('#fca-preview')).toContainText('01-Jun-2027');
  await expect(page.locator('#fca-preview')).toContainText("JANE NDUN'GU");
  await expect(page.locator('#fca-preview')).toContainText('1,000.5');
  await expect(page.locator('#fca-preview')).not.toContainText('1,000.50');
  await page.locator('#fca-generate').click();
  await expect(page.locator('#fca-lifecycle')).toBeVisible();
  await expect(page.locator('#fca-log-visits')).toBeVisible();
  await expect(page.locator('#fca-lifecycle-reference')).toContainText('SYNTHETIC OFFICER');
  fs.mkdirSync('test-results/presentation-native',{recursive:true});
  for (const width of [390,1280]) {
    await page.setViewportSize({width,height:844});
    await expect(page.locator('#fca-lifecycle')).toBeVisible();
    await page.screenshot({path:`test-results/presentation-native/fca-${width}.png`,fullPage:true});
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await page.locator('#fca-preview .fca-paper-collection').scrollIntoViewIfNeeded();
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:'test-results/presentation-native/collection-390.png'});
  expect(failures).toEqual([]);
});
