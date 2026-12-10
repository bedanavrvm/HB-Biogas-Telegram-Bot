'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

(async () => {
  let input = '';
  for await (const part of process.stdin) input += part;
  const config = JSON.parse(input);
  assert.equal(config.origin, 'http://127.0.0.1:8002');
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => new URL(route.request().url()).origin === config.origin
      ? route.continue() : route.abort());
    await page.addInitScript(initData => {
      window.Telegram = {WebApp: {initData, version: '8.0', colorScheme: 'light', themeParams: {},
        ready() {}, expand() {}, onEvent() {}, offEvent() {}, enableClosingConfirmation() {},
        disableClosingConfirmation() {}, BackButton: {show() {}, hide() {}, onClick() {}, offClick() {}},
        MainButton: {hide() {}, offClick() {}, onClick() {}}}};
    }, config.initData);
    await page.setExtraHTTPHeaders({'X-Telegram-Init-Data': config.initData});
    await page.goto(config.origin + '/portal/s/invoices/upload/');
    await page.locator('#invoice-pool-file').setInputFiles(config.documents.map((value, index) => ({
      name: `Synthetic invoice ${index + 1}.pdf`, mimeType: 'application/pdf', buffer: Buffer.from(value, 'base64'),
    })));
    const uploaded = page.waitForResponse(response =>
      new URL(response.url()).pathname === '/api/portal/invoice-pool/upload/' && response.request().method() === 'POST');
    await page.locator('#invoice-pool-upload-submit').click();
    const response = await uploaded;
    const data = await response.json();
    assert.equal(response.status(), 200, JSON.stringify(data));
    assert.equal(data.total_uploaded, 2);
    assert.equal(data.total_parsed, 2);
    assert.equal(data.total_failed, 0);
    assert.equal(data.auto_matched_count, 0);
    const outcome = page.locator('#invoice-pool-upload-result');
    await outcome.getByText('Successfully uploaded 2 invoice files.', {exact: true}).waitFor();
    assert.match(await outcome.innerText(), /SYN-001/);
    assert.match(await outcome.innerText(), /SYN-002/);
    assert.equal(await page.locator('#invoice-pool-file').evaluate(node => node.files.length), 0);
    fs.mkdirSync(config.artifacts, {recursive: true});
    for (const width of [390, 320]) {
      await page.setViewportSize({width, height: 844});
      await page.screenshot({path: path.join(config.artifacts, `invoice-upload-${width}.png`),
        fullPage: true, animations: 'disabled'});
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow at ${width}`);
    }
    assert.deepEqual(errors, []);
    console.log('Native invoice upload: two reordered PDFs parsed; exact values checked in Django.');
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
