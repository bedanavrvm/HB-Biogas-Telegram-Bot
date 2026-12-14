'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium, expect} = require('playwright/test');

async function main() {
  const input = JSON.parse(fs.readFileSync(0, 'utf8'));
  assert.equal(new URL(input.origin).hostname, '127.0.0.1');
  const output = path.resolve('test-results/officer-native');
  fs.mkdirSync(output, {recursive:true});
  const browser = await chromium.launch({headless:true});
  const errors = [];
  async function open(proof, colorScheme='light') {
    const context = await browser.newContext({viewport:{width:390,height:844}});
    await context.route('**/*', route => new URL(route.request().url()).origin === input.origin ? route.continue() : route.abort());
    await context.setExtraHTTPHeaders({'X-Telegram-Init-Data':proof});
    await context.addInitScript(({proof,colorScheme}) => {
      window.Telegram = {WebApp:{initData:proof,ready(){},expand(){},onEvent(){},colorScheme,themeParams:{},
        MainButton:{hide(){},show(){},setText(){},onClick(){},offClick(){}},BackButton:{hide(){},show(){},onClick(){},offClick(){}}}};
    }, {proof,colorScheme});
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    return page;
  }
  try {
    const officer = await open(input.officer);
    await officer.goto(`${input.origin}/portal/s/credit/`);
    await expect(officer.locator('#credit-list')).toContainText('SYNTHETIC OWN');
    await expect(officer.locator('#credit-list')).not.toContainText('SYNTHETIC COLLEAGUE');
    await expect(officer.locator('[data-credit-ownership="mine"]')).toHaveAttribute('aria-pressed','true');
    await officer.locator('[data-credit-ownership="all"]').click();
    await expect(officer.locator('#credit-list')).toContainText('SYNTHETIC COLLEAGUE');
    await expect(officer.locator('#credit-list')).not.toContainText('SYNTHETIC HIDDEN');
    await expect(officer.locator('body')).not.toContainText('undefined:');
    await expect(officer.locator('[data-portal-filter-count]')).toBeHidden();
    for (const width of [320,390,768]) {
      await officer.setViewportSize({width,height:844});
      assert.equal(await officer.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
      await officer.screenshot({path:path.join(output,`credit-${width}.png`),fullPage:true});
    }
    await officer.setViewportSize({width:390,height:844});
    await officer.goto(`${input.origin}/portal/s/approvals/payments/${input.batch}/`);
    const card = officer.locator(`[data-payment-case="${input.allowed}"]`);
    await expect(card).toBeVisible();
    await expect(officer.locator('#payments-current-cases')).not.toContainText('SYNTHETIC HIDDEN');
    await expect(officer.locator('#payments-detail-total')).toContainText('100');
    await expect(officer.locator('#payments-preview-sheet, #payments-generate, #payments-open-workbook')).toHaveCount(0);
    await card.locator('summary').click();
    await card.locator('textarea').fill('Synthetic officer approval');
    await officer.screenshot({path:path.join(output,'officer-review.png'),fullPage:true});
    const dark = await open(input.officer,'dark');
    await dark.goto(`${input.origin}/portal/s/credit/`);
    await expect(dark.locator('#credit-list')).toContainText('SYNTHETIC OWN');
    await expect(dark.locator('html')).toHaveAttribute('data-miniapp-color-scheme','dark');
    await dark.screenshot({path:path.join(output,'credit-dark.png'),fullPage:true});
    await dark.goto(`${input.origin}/portal/s/approvals/payments/${input.batch}/`);
    await dark.locator(`[data-payment-case="${input.allowed}"] summary`).click();
    await dark.screenshot({path:path.join(output,'officer-review-dark.png'),fullPage:true});
    await dark.context().close();
    await card.locator('.payment-approve').click();
    await expect(officer.locator('#payments-current-cases')).toContainText('Synthetic officer approval');
    const head = await open(input.head);
    await head.goto(`${input.origin}/portal/s/approvals/payments/${input.batch}/`);
    await expect(head.locator('#payments-current-cases')).toContainText('SYNTHETIC OWN');
    const hidden = head.locator(`[data-payment-case="${input.hidden}"]`);
    await hidden.locator('summary').click();
    await hidden.locator('textarea').fill('Synthetic Head of Rural approval');
    await hidden.locator('.payment-approve').click();
    await expect(head.locator('#payments-generate')).toBeVisible();
    await head.screenshot({path:path.join(output,'head-generation.png'),fullPage:true});
    assert.deepEqual(errors,[]);
    console.log('Signed Portal officer credit filters, scoped payment approval and Head of Rural generation passed.');
  } finally { await browser.close(); }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
