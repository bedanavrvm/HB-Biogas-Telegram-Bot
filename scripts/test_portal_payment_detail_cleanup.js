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
  const batchId = '00000000-0000-0000-0000-000000000001';
  const farmerId = '00000000-0000-0000-0000-000000000002';
  const batch = {id: batchId, revision: 1, status: 'draft', status_label: 'Draft',
    counts: {total: 1, approved: 0, pending: 1, returned: 0}, total_amount: '1000', activity: [],
    cases: [{farmer_id: farmerId, customer_name: 'SYNTHETIC CLIENT', case_reference: 'JBL-SYNTHETIC',
      national_id: '70000001', primary_phone: '254700000001', branch: 'SYNTHETIC BRANCH',
      invoice_number: 'SYN-001', order_number: 'HB-229', invoice_amount: '1000', amount: '1000',
      payment_mode: 'LOAN-JAWABU', payment_mode_label: 'Loan - Jawabu', decision: 'pending', comment: ''}],
    held_items: [{invoice_no: 'HELD-001', status_label: 'Needs correction',
      invoice_holder_name: 'SYNTHETIC HELD CLIENT', reason: 'Synthetic unmatched invoice', can_add_to_payment: false}]};
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({viewport: {width: 390, height: 844}});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== config.origin) return route.abort();
      if (url.pathname.startsWith('/api/portal/payments/batches/')) {
        return route.fulfill({json: {ok: true, batch, batches: [batch]}});
      }
      if (url.pathname.startsWith('/api/portal/payments/candidates/')) {
        return route.fulfill({json: {ok: true, candidates: [], pagination: {total: 0}}});
      }
      return route.continue();
    });
    await page.addInitScript(initData => {
      window.Telegram = {WebApp: {initData, version: '8.0', colorScheme: 'light', themeParams: {},
        ready() {}, expand() {}, onEvent() {}, offEvent() {}, enableClosingConfirmation() {},
        disableClosingConfirmation() {}, BackButton: {show() {}, hide() {}, onClick() {}, offClick() {}},
        MainButton: {hide() {}, offClick() {}, onClick() {}}}};
    }, config.initData);
    await page.setExtraHTTPHeaders({'X-Telegram-Init-Data': config.initData});
    await page.goto(`${config.origin}/portal/s/payments/${batchId}/`);
    await page.locator('[data-payment-case]').waitFor();
    assert.equal(await page.locator('#payments-held-section, #payments-held-items, .payment-held-item').count(), 0);
    assert.ok(!(await page.locator('body').innerText()).includes('Not included in payment'));
    assert.ok(!(await page.locator('body').innerText()).includes('SYNTHETIC HELD CLIENT'));
    assert.ok(await page.locator('#payments-search').isVisible());
    await page.locator('[data-payment-case] > summary').click();
    const history = page.getByRole('button', {name: 'View case details for SYNTHETIC CLIENT', exact: true});
    assert.ok(await history.isVisible());
    assert.equal(await history.getAttribute('data-case-url'), `/portal/cases/${farmerId}/?from=payments`);
    assert.ok((await page.locator('[data-payment-case]').innerText()).includes('HB-229'));
    fs.mkdirSync(config.artifacts, {recursive: true});
    for (const width of [390, 320]) {
      await page.setViewportSize({width, height: 844});
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow at ${width}`);
      await page.screenshot({path: path.join(config.artifacts, `payment-detail-${width}.png`), fullPage: true, animations: 'disabled'});
    }
    assert.deepEqual(errors, []);
    console.log('Native payment detail: no held delivery section; normal case details and search remain visible.');
  } finally { await browser.close(); }
})().catch(error => {console.error(error); process.exitCode = 1;});
