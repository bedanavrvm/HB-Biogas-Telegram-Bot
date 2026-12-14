'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {test, expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');
const template = fs.readFileSync(path.resolve(__dirname, '../templates/portal/portal.html'), 'utf8');
const filters = template.match(/<nav class="portal-invoice-tabs payment-batch-filters"[\s\S]*?<\/nav>/)[0]
  .replace(/{% if active_screen == 'payment_approvals' %}[\s\S]*?{% else %}/, '').replace('{% endif %}', '');
const search = template.match(/<label class="portal-queue-search" for="payments-batch-search">[\s\S]*?<\/label>/)[0];
const deliveries = template.match(/<details id="payments-receipts-panel"[\s\S]*?<\/details>/)[0];

for (const width of [320, 430]) test(`payment preparation filters, search recovery and linked cards at ${width}px`, async ({page}) => {
  await page.setViewportSize({width, height:844});
  await mountPortalShell(page, `<div id="portal-screen" data-screen="payments"><section id="page-payments" class="page active payment-preparation">
    <button id="payments-refresh" type="button">Refresh</button><section class="payment-batches-panel"><span id="payments-batches-total"></span>
    ${filters}${search}<div id="payments-batches"></div><nav id="payments-pagination"></nav></section>${deliveries}</section></div>`);
  await page.addScriptTag({path:path.resolve(__dirname, '../static/miniapp/utils.js')});
  await page.addScriptTag({path:path.resolve(__dirname, '../static/miniapp/portal_payments.js')});
  await page.evaluate(async () => {
    const batches = [
      {id:'open', payment_number:601, status:'draft', counts:{total:1}, total_amount:'1000.50'},
      {id:'done', payment_number:602, status:'completed', counts:{total:2}, total_amount:'2000'},
      {id:'void', payment_number:603, status:'cancelled', counts:{total:0}, total_amount:'0'},
    ];
    window.paymentRequests = [];
    window.failPayments = false;
    window.PortalAppShell = {navigateUrl:url => {window.lastPaymentNavigation = url;}};
    PortalMiniAppPayments.init({el:id=>document.getElementById(id), escapeHtml:value=>String(value??''),
      state:{capabilities:new Set(['portal.payment.prepare'])}, showToast(){},
      apiFetch:async url=>{
        window.paymentRequests.push(url);
        if (url.includes('/invoice-receipts/')) return {ok:true,data:{ok:true,batches:[{
          id:'mixed',created_at:'2026-11-23T06:15:00Z',status:'open',total_count:99,remaining_count:4,
          counts:{matched:99},remaining_counts:{matched:1,name_change:1,review:2},
        }]}};
        if (window.failPayments) return {ok:false,data:{error:'Synthetic payment connection failure'}};
        const params = new URL(url,'http://synthetic.test').searchParams;
        const status = params.get('status'), search = params.get('search');
        const visible = batches.filter(batch=>(!search || String(batch.payment_number)===search)
          && (status==='all' || (status==='open' ? batch.status==='draft' : batch.status===status)));
        return {ok:true,data:{ok:true,batches:visible,counts:{open:1,completed:1,cancelled:1,all:3},pagination:{page:1,pages:1,total:visible.length}}};
      },
    });
    await PortalMiniAppPayments.load();
  });
  await expect(page.locator('#payments-batches-total')).toHaveText('3 total');
  await expect(page.locator('#payments-receipts-panel')).not.toHaveAttribute('open','');
  await expect(page.locator('#payments-receipts-summary')).toHaveText('1 · 1 ready');
  await expect(page.locator('#payments-receipts-list')).toBeHidden();
  await page.locator('#payments-receipts-panel > summary').click();
  await expect(page.locator('#payments-receipts-list')).toContainText('1 ready');
  await expect(page.locator('#payments-receipts-list')).toContainText('1 correction');
  await expect(page.locator('#payments-receipts-list')).toContainText('2 to review');
  await expect(page.getByRole('button',{name:'Review delivery 23/11/2026 09:15'})).toBeVisible();
  await expect(page.locator('.payment-batch-card')).toContainText('KES 1,000.5');
  const active = value => page.locator(`[data-payment-batch-filter="${value}"]`);
  await expect(active('open')).toHaveAttribute('aria-pressed','true');
  await active('completed').click();
  await expect(page.locator('.payment-batch-card')).toContainText('Payment #602');
  await active('cancelled').click();
  await expect(page.locator('.payment-batch-card')).toContainText('Cancelled');
  await expect(page.locator('.payment-batch-card')).not.toContainText('Awaiting approval');
  await page.locator('.payment-batch-card').click();
  expect(await page.evaluate(()=>window.lastPaymentNavigation)).toContain('/payments/void/?status=cancelled');
  await active('all').click();
  await expect(page.locator('.payment-batch-card')).toHaveCount(3);
  await page.locator('#payments-batch-search').fill('999');
  await expect(page.locator('#payments-batches')).toHaveText('No matching payments');
  await page.getByRole('button',{name:'Clear payment search'}).click();
  await expect(page.locator('#payments-batch-search')).toHaveValue('');
  await expect(page.locator('#payments-batch-search')).toBeFocused();
  await expect(page.locator('#payments-batch-search-clear')).toBeHidden();
  await expect(page.locator('.payment-batch-card')).toHaveCount(3);
  await page.evaluate(()=>{window.failPayments=true;});
  await page.locator('#payments-refresh').click();
  await expect(page.locator('#payments-batches')).toContainText('Synthetic payment connection failure');
  await page.evaluate(()=>{window.failPayments=false;});
  await page.locator('#payments-refresh').click();
  await expect(page.locator('.payment-batch-card')).toHaveCount(3);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
});

test('an older archive response cannot replace active invoice deliveries', async ({page}) => {
  await mountPortalShell(page,`<div id="portal-screen" data-screen="payments"><section id="page-payments" class="page active payment-preparation"><div id="payments-batches"></div>${deliveries}</section></div>`);
  await page.addScriptTag({path:path.resolve(__dirname, '../static/miniapp/utils.js')});
  await page.addScriptTag({path:path.resolve(__dirname, '../static/miniapp/portal_payments.js')});
  await page.evaluate(async()=>{
   window.__receiptReads=0;window.__releaseReceipts=[];
   const row=archived=>({id:archived?'archived':'active',archived,created_at:'2026-12-11T06:00:00Z',status:'open',total_count:1,remaining_count:1,counts:{matched:1},remaining_counts:{matched:1}});
   window.PortalMiniAppPayments.init({el:id=>document.getElementById(id),state:{capabilities:new Set(['portal.payment.prepare'])},showToast(){},escapeHtml:value=>String(value??''),apiFetch:async url=>{
    if(!url.includes('/invoice-receipts/'))return{ok:true,data:{ok:true,batches:[],counts:{},pagination:{page:1,pages:1,total:0}}};
    ++window.__receiptReads;
    const result={ok:true,data:{ok:true,batches:[row(url.includes('archived=1'))]}};
    if(window.__receiptReads===1)return result;
    return new Promise(resolve=>window.__releaseReceipts.push(()=>resolve(result)));
   }});
   await window.PortalMiniAppPayments.load();
  });
  await page.locator('#payments-receipts-panel > summary').click();
  await expect(page.locator('[data-payment-receipt="active"]')).toHaveCount(1);
  await page.locator('#payments-receipts-toggle').click();
  await expect.poll(()=>page.evaluate(()=>window.__releaseReceipts.length)).toBe(1);
  await page.locator('#payments-receipts-toggle').click();
  await expect.poll(()=>page.evaluate(()=>window.__releaseReceipts.length)).toBe(2);
  await page.evaluate(()=>window.__releaseReceipts[1]());
  await expect(page.locator('[data-payment-receipt="active"]')).toHaveCount(1);
  await page.evaluate(()=>window.__releaseReceipts[0]());
  await page.evaluate(()=>new Promise(requestAnimationFrame));
  await expect(page.locator('[data-payment-receipt="active"]')).toHaveCount(1);
  await expect(page.locator('[data-payment-receipt="archived"]')).toHaveCount(0);
  await expect(page.locator('#payments-receipts-toggle')).toHaveAttribute('aria-pressed','false');
});
