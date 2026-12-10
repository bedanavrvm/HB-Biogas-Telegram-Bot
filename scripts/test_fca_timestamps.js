'use strict';
// Real signed Portal APIs and synthetic FCA rows on loopback port 8002 only.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

(async () => {
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  const config = JSON.parse(input);
  assert.equal(new URL(config.origin).origin, 'http://127.0.0.1:8002');
  fs.mkdirSync(config.artifacts, {recursive:true});
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({viewport:{width:390,height:844}, locale:'en-US'});
    const failures = [];
    page.on('pageerror', error => failures.push(error.message));
    await page.route('**/*', route => new URL(route.request().url()).origin === config.origin ? route.continue() : route.abort());
    const headers = {'X-Telegram-Init-Data':config.initData};
    await page.setExtraHTTPHeaders(headers);
    await page.addInitScript(initData => {
      window.Telegram = {WebApp:{initData,ready(){},expand(){},onEvent(){},offEvent(){},
        enableClosingConfirmation(){},disableClosingConfirmation(){},themeParams:{},colorScheme:'light',
        BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}}}};
    }, config.initData);
    for (const plan of config.plans) {
      await page.goto(config.origin + '/portal/s/fca/');
      await page.locator(`[data-fca-open="${plan.id}"]`).click();
      const cell = page.locator('#fca-preview .fca-paper-appraisal .fca-data-table tbody tr').first().locator('td').nth(7);
      await cell.waitFor();
      assert.equal((await cell.innerText()).trim(), plan.stamp);
      for (const width of [390,1280]) {
        await page.setViewportSize({width,height:844});
        await cell.scrollIntoViewIfNeeded();
        await page.screenshot({path:path.join(config.artifacts, `${plan.label}-${width}.png`)});
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      }
      const detail = config.origin + `/api/portal/fca/${plan.id}/`;
      assert.equal((await page.request.get(detail)).status(), 403);
      const response = await page.request.get(detail, {headers});
      assert.equal(response.status(), 200);
      const data = await response.json();
      assert.equal(data.report_hash, plan.hash);
      assert(data.html.includes(plan.stamp));
      for (const kind of ['xlsx','pdf']) {
        const download = await page.request.get(data.downloads[kind], {headers});
        assert.equal(download.status(), 200);
        assert((await download.body()).length > 1000);
      }
    }
    assert.deepEqual(failures, []);
    console.log('Native FCA same-day and late-entry timestamps passed at 390px and 1280px, with Excel/PDF downloads.');
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1;});
