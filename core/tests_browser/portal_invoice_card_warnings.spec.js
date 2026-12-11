'use strict';
const path = require('node:path');
const fs = require('node:fs');
const {test, expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');

test('matched cards show only their own actionable issues', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await mountPortalShell(page,'<div id="portal-screen" data-screen="invoices" data-invoice-view="matched"><div id="invoice-pool-list"></div></div>');
  for (const name of ['utils.js','portal_helpers.js','portal_invoices.js']) {
    await page.addScriptTag({path:path.resolve(__dirname,'../static/miniapp',name)});
  }
  await page.evaluate(async()=>{
    const base = {status:'matched',invoice_no:'SYN-1',customer_name:'SYNTHETIC CUSTOMER',balance_due_check:'OK',
      review_notes:'Automatically matched by exact national ID.'};
    PortalMiniAppInvoices.init({state:{capabilities:new Set(['portal.invoice.view'])},showToast(){},apiFetch:async()=>({ok:true,data:{ok:true,
      invoices:[
        {...base,id:'ready',payment_readiness:{ready_count:1,blocked_count:0,missing:[]}},
        {...base,id:'blocked',payment_readiness:{ready_count:0,blocked_count:1,missing:['Repayment Dates']}},
        {...base,id:'balance',balance_due_check:'Mismatch'},
      ],summary:{},batches:[],pagination:{},
    }})});
    await PortalMiniAppInvoices.load();
  });
  await expect(page.locator('[data-invoice-open="ready"] .invoice-card-alert')).toHaveCount(0);
  await expect(page.locator('[data-invoice-open="blocked"] .invoice-card-alert')).toHaveText('Payment needs: Repayment Dates');
  await expect(page.locator('[data-invoice-open="balance"] .invoice-card-alert')).toHaveText('Invoice balance needs review');
  await expect(page.locator('#invoice-pool-list')).not.toContainText('Payment details need review');
});

test('native matched invoice cards and historical Farmers dates', async ({page}) => {
  test.skip(!process.env.PORTAL_NATIVE_ACCEPTANCE, 'Native port-8002 fixture required');
  const config=JSON.parse(process.env.PORTAL_NATIVE_ACCEPTANCE);
  expect(new URL(config.origin).origin).toBe('http://127.0.0.1:8002');
  await page.setViewportSize({width:390,height:844});
  await page.route('**/*',r=>new URL(r.request().url()).origin===config.origin?r.continue():r.abort());
  await page.setExtraHTTPHeaders({'X-Telegram-Init-Data':config.initData});
  await page.addInitScript(initData=>{
    sessionStorage.setItem('portal-farmup-review-mode','carousel');
    window.Telegram={WebApp:{initData,version:'8.0',colorScheme:'light',themeParams:{},ready(){},expand(){},onEvent(){},offEvent(){},
      BackButton:{show(){},hide(){},onClick(){},offClick(){}},MainButton:{hide(){},offClick(){},onClick(){}}}};
  },config.initData);
  fs.mkdirSync(config.artifacts,{recursive:true});
  await page.goto(config.origin+'/portal/s/invoices/matched/');
  const ready=page.getByRole('link',{name:'Open invoice SYN-READY',exact:true});
  await expect(ready).toBeVisible();
  await expect(ready.locator('.invoice-card-alert')).toHaveCount(0);
  await expect(page.getByRole('link',{name:'Open invoice SYN-BLOCKED',exact:true}).locator('.invoice-card-alert')).toHaveText('Payment needs: Repayment Dates');
  await page.screenshot({path:path.join(config.artifacts,'matched-390.png'),fullPage:true,animations:'disabled'});
  await page.goto(config.origin+'/portal/s/farmup/');
  await page.locator(`.farmup-open[data-batch-id="${config.farmup}"]`).first().click();
  await expect(page.locator('input[data-field="HBG Visit Date"]')).toHaveValue('11/01/2026');
  await expect(page.locator('#portal-farmup-review')).not.toContainText('HBG Visit Date must be a valid calendar date');
  await page.screenshot({path:path.join(config.artifacts,'farmup-date-390.png'),fullPage:true,animations:'disabled'});
  await page.waitForLoadState('networkidle');
});
