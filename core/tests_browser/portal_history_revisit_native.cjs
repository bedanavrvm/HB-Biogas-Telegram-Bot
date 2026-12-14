'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium,expect} = require('playwright/test');

async function main() {
  const input=JSON.parse(fs.readFileSync(0,'utf8'));
  assert.equal(new URL(input.origin).hostname,'127.0.0.1');
  const artifacts=path.resolve('test-results/history-revisit-native');fs.mkdirSync(artifacts,{recursive:true});
  const browser=await chromium.launch({headless:true}),errors=[];
  async function open(proof,scheme='light') {
    const context=await browser.newContext({viewport:{width:390,height:844},locale:'en-US',timezoneId:'America/Los_Angeles'});
    await context.route('**/*',route=>new URL(route.request().url()).origin===input.origin?route.continue():route.abort());
    await context.setExtraHTTPHeaders({'X-Telegram-Init-Data':proof});
    await context.addInitScript(({proof,scheme})=>{
      window.__downloads=[];
      window.Telegram={WebApp:{initData:proof,ready(){},expand(){},onEvent(){},colorScheme:scheme,themeParams:{},
        downloadFile(options,callback){window.__downloads.push(options);callback(true);},
        MainButton:{show(){},hide(){},setText(){},onClick(){},offClick(){}},BackButton:{show(){},hide(){},onClick(){},offClick(){}}}};
    },{proof,scheme});
    const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));return page;
  }
  try {
    const page=await open(input.admin);
    await page.goto(`${input.origin}/portal/s/history/`);
    await expect(page.locator('#history-list .history-document-card')).toHaveCount(4);
    const card=id=>page.locator('.history-document-card').filter({has:page.locator(`.history-view-document[data-id="${id}"]`)});
    await expect(card(input.orders.signed).locator('.history-document-status')).toHaveText('Signed copy');
    await expect(card(input.orders.cancelled).locator('.history-document-status')).toHaveText('Cancelled');
    await expect(card(input.orders.pending).locator('.history-document-status')).toHaveText('Awaiting signed copy');
    await expect(card(input.orders.legacy).locator('.history-document-status')).toHaveText('Legacy');
    for(const width of [320,390,768]) {
      await page.setViewportSize({width,height:844});
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      await expect(page.locator('#history-filter-open')).toBeInViewport();
      await page.screenshot({path:path.join(artifacts,`history-${width}.png`),fullPage:true});
    }
    await page.setViewportSize({width:390,height:844});
    await page.locator('#history-filter-open').click();
    await page.locator('#history-filter-close').press('Escape');
    await expect(page.locator('#history-filter-sheet')).toBeHidden();
    await expect(page.locator('#history-filter-open')).toBeFocused();
    await page.locator('#history-filter-open').click();
    await page.locator('#history-partner').selectOption('ECOCONSERVE');
    await page.locator('#history-filter-apply').click();
    await expect(page.locator('#history-list .history-document-card')).toHaveCount(1);
    await expect(page.locator('#history-count-orders')).toHaveText('1');
    await page.locator('#history-filter-open').click();await page.locator('#history-filter-clear').click();
    await expect(page.locator('#history-list .history-document-card')).toHaveCount(4);
    await card(input.orders.signed).locator('.history-show-details').click();
    await expect(card(input.orders.signed).locator('.history-document-details')).toContainText('SYNTHETIC OFFICER');
    await card(input.orders.signed).locator('.history-view-document').click();
    await expect(page.locator('#requisition-preview-overlay')).toHaveClass(/open/);
    await page.locator('#requisition-preview-close').click();
    await card(input.orders.cancelled).locator('.history-open-order').click();
    await expect(page).toHaveURL(new RegExp(`/portal/orders/${input.orders.cancelled}/`));
    await expect(page.locator('#batch-detail-sub')).toContainText('Cancelled');
    await page.goto(`${input.origin}/portal/s/history/`);
    await page.locator('[data-kind="payments"]').click();
    await expect(page.locator('#history-filter-open')).toBeHidden();
    await expect(page.locator('#history-list .history-document-card')).toHaveCount(1);
    await expect(page.locator('.history-document-reference')).toContainText('Payment #17');
    await page.locator('.history-open-excel').click();
    const download=(await page.evaluate(()=>window.__downloads)).at(-1);
    assert.ok(download?.url);
    const downloaded=await page.request.get(download.url,{headers:{'X-Telegram-Init-Data':''}});
    assert.equal(downloaded.status(),200);assert.ok((await downloaded.body()).equals(Buffer.from(input.workbook,'base64')));
    await page.locator('.history-show-details').click();
    await expect(page.locator('.history-document-details')).toContainText('1 previous version retained');

    for(const scheme of ['light','dark']) {
      const officer=await open(input.officer,scheme);
      await officer.goto(`${input.origin}/portal/s/deferred/`);
      await officer.getByText('SYNTHETIC REVISIT CLIENT',{exact:true}).click();
      await expect(officer.locator('#sheet-name')).toHaveText('SYNTHETIC REVISIT CLIENT');
      await expect(officer.locator('.revisit-summary')).toContainText('Deferred · JBL visit');
      await expect(officer.locator('.revisit-review-due')).toHaveText('Due 30/01/2027');
      await expect(officer.locator('.revisit-summary-meta time')).toHaveText('01/12/2026 01:30');
      await expect(officer.locator('.revisit-reason')).toContainText('Synthetic client is still unsure');
      for(const width of [320,390,768]) {
        await officer.setViewportSize({width,height:844});
        assert.equal(await officer.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
        await expect(officer.locator('#sheet-footer button',{hasText:'Log visit'})).toBeInViewport();
        await officer.screenshot({path:path.join(artifacts,`revisit-${scheme}-${width}.png`)});
      }
      await officer.locator('#sheet-footer button',{hasText:'Log visit'}).click();
      await expect(officer.locator('#jbl-status')).toBeVisible();
      await officer.context().close();
    }
    const reader=await open(input.reader);
    await reader.goto(`${input.origin}/portal/s/deferred/`);
    await reader.getByText('SYNTHETIC REVISIT CLIENT',{exact:true}).click();
    await expect(reader.locator('.revisit-guidance')).toContainText('responsible team');
    await expect(reader.locator('#sheet-footer button')).toHaveCount(0);
    assert.deepEqual(errors,[]);
    console.log('Native history filters, UUID links, preview, retained download, versions and gated revisit action passed.');
  } finally {await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
