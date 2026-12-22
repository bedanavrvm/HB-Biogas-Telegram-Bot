'use strict';
const path = require('node:path');
const fs = require('node:fs');
const { test, expect } = require('playwright/test');
const { mountPortalShell, addOfflineStyle } = require('./fixtures/portal_shell');
const asset = name => path.resolve(__dirname, '../static/miniapp', name);
const portalTemplate = fs.readFileSync(path.resolve(__dirname, '../templates/portal/portal.html'), 'utf8');
const orderPanel = portalTemplate.slice(portalTemplate.indexOf('    <div id="requisition-batch-panel"'), portalTemplate.indexOf('    <div id="req-list"'));
const partnerTabs = portalTemplate.match(/<nav class="portal-segmented-tabs" id="requisition-partner-tabs"[\s\S]*?<\/nav>/)[0];
const queueIds = { jbl: 'jbl-list', credit: 'credit-list', final: 'final-list', requisition: 'req-list', deferred: 'deferred-list', my_visits: 'my-visits-list', all: 'all-list', batches: 'batches-list' };

async function boot(page, queue, serverCards = false, capabilities = null, options = {}) {
  await page.setViewportSize({ width: 390, height: 740 });
  await page.route('http://miniapp.test/**', route => {
    const url = new URL(route.request().url());
    if (url.pathname.startsWith('/portal/cases/')) {
      return route.fulfill({ contentType: 'text/html', body: `<div id="portal-screen" data-screen="case_history" data-case-farmer-id="case-1" data-top-level="false"><section id="page-case_history"><a class="case-history-back" href="/portal/s/${queue}/" data-return-screen="${queue}" aria-label="Back"><span class="sr-only">Back</span></a><div id="case-history-selected"><div id="case-history-content"></div></div></section></div>` });
    }
    return route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>Portal queue</title>' });
  });
  const focusQuery = options.notificationFocus ? '?focus=case-1&attention=1' : '';
  await page.goto(`http://miniapp.test/portal/s/${queue}/${focusQuery}`);
  await page.setContent(`<main id="content" style="height:600px;overflow:auto"><div id="portal-screen" data-screen="${queue}" data-top-level="true"><section id="page-${queue}" class="page active">
    <div data-portal-queue-tools="${queue}"><input data-portal-queue-search value=""></div><button type="button" data-queue-refresh="${queue}">Refresh</button><div id="requisition-batch-panel"><span id="batch-selected-count"></span><input type="date" id="batch-req-date"><button id="btn-generate-requisition">Prepare selected batch</button><button id="batch-clear-selection">Clear selection</button></div>
    <div style="height:450px"></div><div id="${queueIds[queue]}"></div><div style="height:700px"></div></section></div>
    <div class="sheet-overlay" id="sheet-overlay"><div id="sheet-navigation"><button id="sheet-back"><span></span></button></div><div id="sheet-avatar"></div><div id="sheet-header-state"></div><div id="sheet-header-status"></div><button id="sheet-close" class="sheet-close-button"></button><h2 id="sheet-name"></h2><p id="sheet-sub"></p><ul id="sheet-info"></ul><div class="sheet-quick-actions"><section id="sheet-client-media"></section><a id="case360-toggle"></a></div><div id="sheet-gate-warning"></div><div id="sheet-form"></div><div id="sheet-footer"></div></div>
    <div class="sheet-overlay" id="media-viewer-overlay"><button class="sheet-close-button" id="media-viewer-close">Close media</button></div></main><div id="toast"></div>`);
  if (queue === 'requisition') await page.evaluate(({panel,tabs}) => {
    document.getElementById('requisition-batch-panel').outerHTML = tabs + panel;
  }, {panel:orderPanel,tabs:partnerTabs});
  await page.addStyleTag({ content: '.sheet-overlay{display:none}.sheet-overlay.open{display:block}.farmer-card{padding:12px;border:1px solid #ddd;cursor:pointer}.sheet-close-button{width:28px;height:28px}' });
  for (const name of ['utils.js', 'components.js', 'portal_helpers.js', 'portal_queues.js', 'portal_filters.js', 'portal_case_navigation.js', 'portal_farmer_sheet.js', 'portal_requisitions.js']) await page.addScriptTag({ path: asset(name) });
  await page.evaluate(({ serverCards, capabilities, delayMeta, depositHeld, detailHeld }) => {
    window.__writes = [];
    window.__revision = 7;
    window.__backHandler = null;
    window.__fragmentLoads = 0;
    window.__metaCalls = 0; window.__batchJsonCalls = 0; window.__pendingFragments = []; window.__abortedFragments = 0;
    window.__notificationScrolls = 0;
    Element.prototype.scrollIntoView = function () { window.__notificationScrolls += 1; };
    window.Telegram = { WebApp: { ready() {}, expand() {}, onEvent() {}, BackButton: {
      onClick(fn) { window.__backHandler = fn; }, offClick() {}, show() {}, hide() {},
    } } };
    const originalInit = window.PortalMiniAppRequisitions.init;
    window.PortalMiniAppRequisitions.init = deps => { window.__state = deps.state; originalInit(deps); };
    const farmer = () => ({ id: 'case-1', customer_name: 'Synthetic farmer', workflow_revision: window.__revision, final_decision: 'Approved', deferred_stage: 'credit', deferred_at: '2026-09-01', deferred_until: '2026-12-01', credit_decision: 'Deferred / On Hold', location_label: '-', jbl_visit_status: 'Visited', deposit:{deposit_hold:Boolean(depositHeld), shortfall:'3000.00'} });
    window.PortalMiniAppApi = {
      initDataHeader: () => ({}),
      apiFetch: async url => {
        if (url === '/meta/') {
          window.__metaCalls++;
          const response = { ok: true, data: { ok: true, capabilities: capabilities || ['portal.case.read', 'portal.batches.view', 'portal.requisition.write', 'portal.requisition.finalize', 'portal.requisition.view', 'portal.jbl_queue.view', 'portal.jbl_followup.view', 'portal.credit_queue.view', 'portal.final_review.view', 'portal.deferred.view', 'portal.jbl_visit.write', 'portal.credit.write', 'portal.final_review.write'], access_policy_version: 1 } };
          if (!delayMeta) return response;
          return new Promise(resolve => { window.__resolvePortalMeta = () => resolve(response); });
        }
        if (url === '/settings/') return { ok: true, data: { ok: true, data: {} } };
        if(url.startsWith('/requisition-batches/')){window.__batchJsonCalls++;return {ok:true,data:{ok:true,batches:[{order_number:'HB-101',detail_url:'/portal/orders/synthetic/',status_colour:'grey',status_label:'Awaiting signed copy',farmer_count:1}],pagination:{page:1,pages:1}}};}
        if (url.startsWith('/requisition-queue/options/')) return { ok: true, data: { ok: true, order_number: url.includes('ECOCONSERVE') ? 'ECO-24' : 'HB-104' } };
        if (url.startsWith('/farmers/case-1/')) return { ok: true, data: { ok: true, farmer: {...farmer(), ...(detailHeld ? {deposit:{deposit_hold:true}} : {})}, case360: { identity: { customer_name: 'Synthetic farmer' }, intake: {}, stages: {}, timeline: [], documents: {} } } };
        return { ok: true, data: { ok: true, farmers: [farmer()], pagination: { page: 1, pages: 1 } } };
      },
      fetchHtml: async (url, options={}) => {
        window.__fragmentLoads += 1;
        if(url.startsWith('/requisition-batches/fragment/')){
          if(window.__fragmentError)throw new Error('Synthetic fragment failure');
          const html=`<article class="batch-card htmx-batch-card">Synthetic order ${window.__fragmentLoads}</article>`;
          if(window.__deferBatchFragments)return new Promise((resolve,reject)=>{
            window.__pendingFragments.push(()=>resolve(html));
            options.signal?.addEventListener('abort',()=>{window.__abortedFragments++;reject(new DOMException('Aborted','AbortError'));},{once:true});
          });
          return html;
        }
        const key = url.match(/\/queues\/(\w+)\//)[1];
        return `<div class="farmer-card htmx-farmer-card" data-farmer-id="case-1" data-deposit-hold="${Boolean(depositHeld)}" data-qkey="${key}">${key === 'requisition' ? `<input type="checkbox" class="farmer-card-checkbox" data-id="case-1" data-revision="${window.__revision}">` : ''}Synthetic farmer</div>`;
      },
      postJson: async (url, payload) => { window.__writes.push({ url, payload }); return { ok: false, data: { ok: false, error: 'This case changed. Review it before preparing the order.' } }; },
    };
    if (serverCards) window.htmx = { config: {} };
  }, { serverCards, capabilities, delayMeta: Boolean(options.delayMeta), depositHeld:options.depositHeld, detailHeld:options.detailHeld });
  await page.addScriptTag({ path: asset('portal.js') });
  if (options.activateDuringMeta) {
    await page.evaluate(queueKey => window.PortalAppShell.activate(queueKey), queue);
  }
  if (options.delayMeta) {
    await page.evaluate(() => window.__resolvePortalMeta());
  }
  await page.addScriptTag({ path: asset('miniapp-nav.js') });
  await expect(page.locator(queue==='batches'?'.batch-card':'.farmer-card')).toHaveCount(1);
}

test('Order queue requests a single fragment and keeps JSON fallback available',async({page})=>{
  await boot(page,'batches',true);
  expect(await page.evaluate(()=>__fragmentLoads)).toBe(1);
  expect(await page.evaluate(()=>__batchJsonCalls)).toBe(0);
  await page.evaluate(()=>window.__fragmentError=true);
  await page.locator('[data-queue-refresh="batches"]').click();
  await expect(page.locator('.batch-card')).toContainText('Order HB-101');
  expect(await page.evaluate(()=>__batchJsonCalls)).toBe(1);
});

test('Newer order reads cancel the previous fragment and concurrent metadata reads coalesce',async({page})=>{
  await boot(page,'batches',true,null,{delayMeta:true,activateDuringMeta:true});
  expect(await page.evaluate(()=>__metaCalls)).toBe(1);
  const initial=await page.evaluate(()=>__fragmentLoads);
  await page.evaluate(()=>window.__deferBatchFragments=true);
  await page.locator('[data-queue-refresh="batches"]').click();
  await expect.poll(()=>page.evaluate(()=>__pendingFragments.length)).toBe(1);
  await page.locator('[data-portal-queue-search]').fill('Latest');
  await expect.poll(()=>page.evaluate(()=>__pendingFragments.length)).toBe(2);
  expect(await page.evaluate(()=>__abortedFragments)).toBe(1);
  await page.evaluate(()=>__pendingFragments[1]());
  await expect(page.locator('.batch-card')).toContainText(`Synthetic order ${initial+2}`);
  expect(await page.evaluate(()=>__batchJsonCalls)).toBe(0);
  await page.evaluate(()=>__pendingFragments[0]());
  await expect(page.locator('.batch-card')).toContainText(`Synthetic order ${initial+2}`);
});

for (const serverCards of [false,true]) {
  test(`deposit-held JBL card cannot open the visit sheet (${serverCards?'server':'client'})`, async ({page}) => {
    await boot(page,'jbl',serverCards,null,{depositHeld:true});
    await page.locator('.farmer-card').dispatchEvent('click');
    await expect(page.locator('#sheet-overlay')).not.toHaveClass(/open/);
    expect(await page.evaluate(()=>window.__state.selectedFarmer)).toBeFalsy();
  });
}

test('a newly held canonical case cannot open from a stale cleared queue card', async ({page}) => {
  await boot(page,'jbl',false,null,{detailHeld:true});
  await page.locator('.farmer-card').click();
  await expect(page.locator('#toast')).toContainText('Awaiting HB deposit');
  await expect(page.locator('#sheet-overlay')).not.toHaveClass(/open/);
});

for (const serverCards of [false,true]) for (const width of [320,768]) {
  test(`order selection immediately opens date, number and preview at ${width}px (${serverCards?'server':'client'})`, async ({page},info) => {
    await boot(page,'requisition',serverCards);
    await page.setViewportSize({width,height:850});
    await page.evaluate(() => document.body.classList.add('portal-app','workflow-standard'));
    for (const name of ['base.css','components.css','portal.css','workflow_standard.css','theme.css']) await addOfflineStyle(page,name);
    await page.addScriptTag({path:asset('vendor-lucide-1.44.0.min.js')});
    await page.evaluate(() => window.lucide.createIcons());
    await expect(page.locator('#requisition-batch-panel')).toBeHidden();
    await page.locator('.farmer-card-checkbox').check();
    await expect(page.locator('#batch-prepare-fields')).toBeVisible();
    await expect(page.locator('#batch-prepare-order')).toHaveCount(0);
    await expect(page.locator('#batch-order-num')).toHaveValue('HB-104');
    const [numberBox, dateBox] = await page.evaluate(() => ['batch-order-num','batch-req-date'].map(id => {const node = document.getElementById(id); const box = (node.closest('.portal-filter-date-control') || node).getBoundingClientRect(); return {x:box.x,y:box.y,width:box.width};}));
    expect(dateBox.y).toBeCloseTo(numberBox.y, 0);
    expect(dateBox.x).toBeGreaterThan(numberBox.x + numberBox.width);
    expect((await page.locator('#requisition-batch-panel').boundingBox()).height).toBeLessThan(180);
    await expect(page.getByRole('button',{name:'Preview Form',exact:true})).toBeVisible();
    await expect(page.locator('#batch-clear-selection svg')).toBeVisible();
    expect((await page.locator('#batch-clear-selection').boundingBox()).width).toBe(44);
    await page.locator('#batch-req-date').fill('2026-10-07');
    await page.locator('#batch-req-date').dispatchEvent('change');
    await expect(page.locator('#batch-req-date-display')).toHaveText('07/10/2026');
    await page.locator('#batch-req-date').fill('2026-11-23');
    await page.locator('#batch-req-date').dispatchEvent('change');
    await expect(page.locator('#batch-req-date-display')).toHaveText('23/11/2026');
    await page.locator('#batch-req-date').fill('2026-12-01');
    await page.locator('#batch-req-date').dispatchEvent('change');
    await expect(page.locator('#batch-req-date-display')).toHaveText('01/12/2026');
    await page.locator('#batch-req-date').fill('2026-10-07');
    await page.locator('#batch-req-date').dispatchEvent('change');
    for (const theme of ['light','dark']) {
      await page.evaluate(theme => {
        const root=document.documentElement;root.dataset.miniappColorScheme=theme;
        const colors=theme==='dark'?{bg:'#17171e',surface:'#20202c',text:'#ffffff',hint:'#a8a8b3'}:{bg:'#f5f7f8',surface:'#ffffff',text:'#17212b',hint:'#6d7a86'};
        for (const [key,value] of Object.entries({'bg-color':colors.bg,'secondary-bg-color':colors.surface,'text-color':colors.text,'hint-color':colors.hint})) root.style.setProperty(`--tg-theme-${key}`,value);
      },theme);
      await expect(page.locator('#requisition-batch-panel')).toHaveCSS('background-color',theme==='dark'?'rgb(32, 32, 44)':'rgb(255, 255, 255)');
      await page.locator('#requisition-batch-panel').scrollIntoViewIfNeeded();
      await page.locator('#requisition-batch-panel').screenshot({path:info.outputPath(`order-selection-${width}-${theme}.png`)});
      expect(await page.evaluate(() => document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    }
    await page.locator('.farmer-card-checkbox').uncheck();
    await expect(page.locator('#requisition-batch-panel')).toBeHidden();
    await page.locator('.farmer-card-checkbox').check();
    await expect(page.locator('#batch-prepare-fields')).toBeVisible();
    await expect(page.locator('#batch-req-date')).toHaveValue('2026-10-07');
    await page.locator('[data-requisition-partner="ECOCONSERVE"]').click();
    await expect(page.locator('#requisition-batch-panel')).toBeHidden();
    await page.locator('.farmer-card-checkbox').check();
    await expect(page.locator('#batch-order-num')).toHaveValue('ECO-24');
    expect(await page.evaluate(() => window.__writes.length)).toBe(0);
  });
}

test('queue sort label is Oldest cases', async ({page}) => {
  const tools=fs.readFileSync(path.resolve(__dirname,'../templates/portal/partials/queue_tools.html'),'utf8');
  await page.setContent(tools.replace(/{%[\s\S]*?%}|{{[\s\S]*?}}/g,''));
  await expect(page.locator('select[name="ordering"] option').first()).toHaveText('Oldest cases');
  expect(tools).not.toContain('Needs attention first');
});

test('order number lookup failure leaves the date and preview usable', async ({page}) => {
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await boot(page,'requisition');
  await page.evaluate(() => {
    const original=PortalMiniAppApi.apiFetch;
    PortalMiniAppApi.apiFetch=async (...args) => {
      if (args[0].startsWith('/requisition-queue/options/')) throw new Error('Synthetic offline lookup');
      return original(...args);
    };
  });
  await page.locator('.farmer-card-checkbox').check();
  await expect(page.locator('#batch-order-num')).toHaveAttribute('placeholder','Unavailable');
  await expect(page.locator('#batch-order-number-status')).toContainText('Synthetic offline lookup');
  await expect(page.locator('#batch-order-num')).toHaveValue('');
  await page.evaluate(() => {
    const original=PortalMiniAppApi.apiFetch;
    PortalMiniAppApi.apiFetch=async (...args) => args[0].startsWith('/requisition-queue/options/')
      ? {ok:true,data:{ok:true,order_number:'HB-104'}} : original(...args);
  });
  await page.locator('#batch-order-number-status button').click();
  await expect(page.locator('#batch-order-num')).toHaveValue('HB-104');
  await expect(page.locator('#batch-order-number-status')).toBeEmpty();
  await expect(page.locator('#batch-req-date')).toBeVisible();
  await expect(page.locator('#btn-generate-requisition')).toBeEnabled();
  expect(errors).toEqual([]);
});

test('case progress and TAT use one chronological stage and show unknown timing without a zero timer', async ({page}) => {
  await boot(page,'all');
  await page.evaluate(() => {
    const labels = ['Intake','JBL Visit','Credit Decision','Final Decision','Order Assigned/Sent to HB','HB Installation','HB Commissioning'];
    const target = document.createElement('section'); target.id='synthetic-tat'; document.body.append(target);
    PortalMiniAppFarmerSheet.renderCase360({sections:{identity:{customer_name:'Synthetic case'}}, workflow_state:'order', tat:{
      historical_timestamps_available:true, elapsed_seconds:7200, running:true,
      stages:labels.map((label,index)=>({label,stage_state:index<3?'completed':index===3?'in_progress':'pending',
        started_at:'2026-11-17T06:00:00Z',elapsed_seconds:index===3?3600:null,running:index===3})),
    }},target);
  });
  await page.locator('#synthetic-tat [data-case360-tab="tat"]').click();
  await expect(page.locator('#synthetic-tat .case360-tat-row')).toHaveCount(7);
  await expect(page.locator('#synthetic-tat .case360-tat-row [data-running="true"]')).toHaveCount(1);
  await expect(page.locator('#synthetic-tat .case360-tat-row').nth(1).locator('[data-server-counter]')).toHaveCount(0);
  await expect(page.locator('#synthetic-tat .case360-flow .current')).toHaveText('Final Decision');
  await expect(page.locator('#synthetic-tat .case360-flow .complete')).toHaveCount(3);
});

test('notification focus survives a fragment refresh without scrolling twice', async ({ page }) => {
  await boot(page, 'final', true, null, { notificationFocus: true });
  await expect(page.locator('.farmer-card')).toHaveClass(/notification-focus/);
  await expect(page).not.toHaveURL(/focus=|attention=/);
  expect(await page.evaluate(() => window.__notificationScrolls)).toBe(1);

  await page.locator('[data-queue-refresh="final"]').click();
  await expect(page.locator('.farmer-card')).toHaveClass(/notification-focus/);
  expect(await page.evaluate(() => window.__notificationScrolls)).toBe(1);

  await page.locator('.farmer-card').click();
  await expect(page.locator('.farmer-card')).not.toHaveClass(/notification-focus/);
});

test('Portal bootstrap does not reload a route already activated by the navigation shell', async ({ page }) => {
  await boot(page, 'final', true, null, { delayMeta: true, activateDuringMeta: true });
  await expect.poll(() => page.evaluate(() => window.__fragmentLoads)).toBe(1);
});

test('Case History uses one compact mobile back control', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.setContent(`<body class="workflow-standard portal-app"><main id="content"><div id="portal-screen" data-screen="case_history"><section id="page-case_history" class="page active"><header class="case-history-page-header"><a class="case-history-back" href="/portal/s/jbl/" aria-label="Back to JBL Visit"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 19-7-7 7-7"></path><path d="M19 12H5"></path></svg><span class="sr-only">Back to JBL Visit</span></a><div><h1>Complete Case History</h1><p class="meta">Full customer record, workflow timeline, TAT, documents, and data quality</p></div></header></section></div></main></body>`);
  for (const name of ['base.css', 'workflow_standard.css', 'portal.css']) await addOfflineStyle(page,name);
  const back = page.locator('.case-history-back');
  await expect(back).toHaveCount(1);
  await expect(page.locator('.case-history-action')).toHaveCount(0);
  const box = await back.boundingBox();
  expect(box.width).toBe(44);
  expect(box.height).toBe(44);
  expect(await back.evaluate(node => getComputedStyle(node).borderTopWidth)).toBe('0px');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
});

for (const serverCards of [false, true]) {
  const rendering = serverCards ? 'server fragments' : 'client cards';
  test(`Portal ${rendering}: selection and captured revisions survive history and all Back controls`, async ({ page }, testInfo) => {
    await boot(page, 'requisition', serverCards);
    await page.locator('.farmer-card-checkbox').check();
    await expect(page).toHaveURL(/\/s\/requisition\/$/);
    await page.locator('#batch-req-date').fill('2026-09-14');
    await page.locator('[data-portal-queue-search]').fill('Ephemeral search');
    await page.evaluate(() => {
      window.__state.searches.requisition = 'Ephemeral search';
      window.__state.pages.requisition = 3;
      window.__state.filtersByQueue.requisition = { county: 'Kiambu', ordering: 'newest' };
      document.getElementById('content').scrollTop = 300;
    });
    await page.locator('.farmer-card').click({ position: { x: 140, y: 10 } });
    await expect(page).toHaveURL(/\/cases\/case-1\/\?from=requisition$/);
    await expect(page.locator('#portal-screen')).toHaveAttribute('data-screen', 'case_history');
    await page.evaluate(() => { window.__revision = 8; });
    await page.locator('.case-history-back').click();
    await expect(page.locator('.farmer-card-checkbox')).toBeChecked();
    await expect(page.locator('#batch-req-date')).toHaveValue('2026-09-14');
    await expect(page.locator('[data-portal-queue-search]')).toHaveValue('Ephemeral search');
    await expect.poll(() => page.evaluate(() => window.__state.selectedRequisitionRevisions.get('case-1'))).toBe(7);
    await expect.poll(() => page.evaluate(() => document.getElementById('content').scrollTop)).toBe(300);
    expect(await page.evaluate(() => window.__state.filtersByQueue.requisition.ordering)).toBe('newest');
    // Forward reopens history; Telegram Back uses the same source entry.
    await page.goForward();
    await expect(page.locator('#portal-screen')).toHaveAttribute('data-screen', 'case_history');
    await page.evaluate(() => window.__backHandler());
    await expect(page.locator('.farmer-card-checkbox')).toBeChecked();
    await page.locator('#btn-generate-requisition').click();
    await expect(page.locator('#toast')).toContainText('This case changed');
    expect(await page.evaluate(() => window.__writes[0].payload.workflow_revisions)).toEqual({ 'case-1': 7 });
    expect(await page.evaluate(() => window.__state.selectedRequisitions.size)).toBe(1);
    await page.screenshot({ path: testInfo.outputPath('order-selection-restored.png'), fullPage: true });
    await page.locator('.farmer-card').click({ position: { x: 140, y: 10 } });
    await expect(page).toHaveURL(/\/cases\/case-1/);
    await page.goBack();
    await expect(page.locator('.farmer-card-checkbox')).toBeChecked();
    expect(await page.evaluate(() => Object.values(sessionStorage).join(' ') + Object.values(localStorage).join(' '))).not.toContain('Ephemeral search');
  });

  for (const [queue, button] of [['jbl', '#btn-submit-jbl'], ['credit', '#btn-submit-credit'], ['final', '#btn-submit-final']]) {
    test(`Portal ${rendering}: ${queue} card exposes its original action immediately`, async ({ page }) => {
      await boot(page, queue, serverCards);
      await page.locator('.farmer-card').click();
      await expect(page.locator(button)).toBeVisible();
      await expect(page).toHaveURL(new RegExp('/s/' + queue + '/$'));
      expect(await page.evaluate(() => window.__writes.length)).toBe(0);
    });
  }
  for (const queue of ['all', 'my_visits']) {
    test(`Portal ${rendering}: ${queue} card opens complete history without a work action`, async ({ page }) => {
      await boot(page, queue, serverCards);
      await page.locator('.farmer-card').click();
      await expect(page).toHaveURL(new RegExp('/cases/case-1/\\?from=' + queue + '$'));
      await expect(page.locator('#portal-screen')).toHaveAttribute('data-screen', 'case_history');
      expect(await page.evaluate(() => window.__writes.length)).toBe(0);
    });
  }
}

test('Portal case inspection denial leaves original screen and selection intact', async ({ page }) => {
  await boot(page, 'requisition');
  await page.locator('.farmer-card-checkbox').check();
  await page.route('http://miniapp.test/portal/cases/**', route => route.fulfill({ status: 403, body: 'Denied' }));
  await page.locator('.farmer-card').click({ position: { x: 140, y: 10 } });
  await expect(page.locator('#toast')).toContainText('no longer have access');
  await expect(page.locator('.farmer-card-checkbox')).toBeChecked();
  await expect(page).toHaveURL(/\/s\/requisition\/$/);
});

test('Portal deferred review gates the existing stage action and blocks expired cases', async ({ page }) => {
  await boot(page, 'deferred', false, ['portal.deferred.view', 'portal.case.read']);
  await page.locator('.farmer-card').click();
  await expect(page.locator('#sheet-form')).toContainText('Deferred');
  await expect(page.locator('#sheet-overlay')).toHaveClass(/operational-detail-sheet/);
  await expect(page.locator('#sheet-navigation')).toBeVisible();
  await expect(page.locator('#sheet-back')).toContainText('Revisit Cases');
  await expect(page.locator('#sheet-header-state')).toHaveText('Paused');
  await expect(page.locator('#sheet-form .revisit-summary')).toBeVisible();
  await expect(page.locator('#sheet-footer button')).toHaveCount(0);
  await page.evaluate(() => {
    window.__state.capabilities.add('portal.credit.write');
    window.PortalMiniAppFarmerSheet.openFarmerSheet({ id: 'case-1', deferred_stage: 'credit', deferred_until: '2026-09-01', reappraisal_required: true }, 'deferred');
  });
  await expect(page.locator('#sheet-form')).toContainText('fresh FarmUp appraisal');
  await expect(page.locator('#sheet-footer button')).toHaveCount(0);
  await page.evaluate(() => window.PortalMiniAppFarmerSheet.openFarmerSheet({ id: 'case-1', deferred_stage: 'credit', deferred_until: '2026-12-01' }, 'deferred'));
  await page.locator('#sheet-footer button').click();
  await expect(page.locator('#btn-submit-credit')).toBeVisible();
});

test('Portal unfinished visit and local media survive inspection; nested Back closes media first', async ({ page }) => {
  await boot(page, 'jbl');
  await page.evaluate(() => window.__state.capabilities.add('portal.jbl_media.write'));
  await page.locator('.farmer-card').click();
  await page.locator('#jbl-comment').fill('Synthetic unfinished visit notes');
  await selectVisitPhoto(page);
  await page.locator('#case360-toggle').click();
  await expect(page).toHaveURL(/\/cases\/case-1/);
  await expect(page.locator('#sheet-overlay')).not.toHaveClass(/open/);
  await page.evaluate(() => document.getElementById('media-viewer-overlay').classList.add('open'));
  await page.goBack();
  await expect(page).toHaveURL(/\/cases\/case-1/);
  await expect(page.locator('#media-viewer-overlay')).not.toHaveClass(/open/);
  await expect(page.locator('.case-history-back')).toHaveAttribute('aria-label', 'Back to JBL Visit');
  await page.locator('.case-history-back').click();
  await expect(page.locator('#btn-submit-jbl')).toBeVisible();
  await expect(page.locator('#jbl-comment')).toHaveValue('Synthetic unfinished visit notes');
  await expect(page.locator('#jbl-visit-photo-media-name')).toContainText('1 selected');
});

async function selectVisitPhoto(page) {
  const image = await page.evaluate(() => {
    const canvas = document.createElement('canvas'); canvas.width = 256; canvas.height = 256;
    const context = canvas.getContext('2d');
    for (let x = 0; x < 256; x += 8) for (let y = 0; y < 256; y += 8) {
      context.fillStyle = `hsl(${(x * 13 + y * 17) % 360} 80% 50%)`;
      context.fillRect(x, y, 8, 8);
    }
    return canvas.toDataURL('image/jpeg').split(',')[1];
  });
  await page.locator('#jbl-visit-photo-media').setInputFiles({ name: 'synthetic.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(image, 'base64') });
  await expect(page.locator('#jbl-visit-photo-media-name')).toContainText('1 selected');
}

test('Portal case inspection timeout leaves the source usable', async ({ page }) => {
  await boot(page, 'all');
  await page.evaluate(() => {
    const original = window.fetch;
    window.fetch = (url, options) => String(url).includes('/portal/cases/')
      ? new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new DOMException('Timeout', 'AbortError'))))
      : original(url, options);
  });
  await page.clock.install();
  await page.locator('.farmer-card').click();
  await page.clock.runFor(21000);
  await expect(page.locator('#toast')).toContainText('took too long');
  await expect(page.locator('#portal-screen')).toHaveAttribute('data-screen', 'all');
  await expect(page.locator('#portal-screen')).not.toHaveAttribute('aria-busy', 'true');
});

test('Portal order selection recovery is minimal, expiring and signed-launch/policy bound', async ({ page }) => {
  await page.route('http://localhost/**', route => route.fulfill({ contentType: 'text/html', body: '<main id="content"><div id="requisition-batch-panel"><span id="batch-selected-count"></span><input id="batch-req-date" type="date" value="2026-09-14"></div><div id="req-list"></div></main>' }));
  await page.goto('http://localhost/order');
  await page.addScriptTag({ path: asset('portal_requisitions.js') });
  await page.evaluate(async () => {
    window.newSelectionSession = async (launch, version = 1) => {
      window.selectionState = { accessPolicyVersion: version, capabilities: new Set(['portal.requisition.write']), selectedRequisitions: new Set(), selectedRequisitionRevisions: new Map() };
      window.PortalMiniAppRequisitions.init({ state: window.selectionState, tg: { initData: launch }, el: id => document.getElementById(id) });
      await window.PortalMiniAppRequisitions.restoreSelection();
    };
    await window.newSelectionSession('synthetic-signed-launch-A');
    selectionState.selectedRequisitions.add('case-1');
    selectionState.selectedRequisitionRevisions.set('case-1', 7);
    window.PortalMiniAppRequisitions.updateBatchPanel();
  });
  const stored = await page.evaluate(() => Object.values(sessionStorage).join(' '));
  expect(stored).toContain('case-1');
  expect(stored).not.toContain('signed-launch');
  await page.evaluate(async () => { document.getElementById('batch-req-date').value = ''; await newSelectionSession('synthetic-signed-launch-A'); });
  expect(await page.evaluate(() => selectionState.selectedRequisitionRevisions.get('case-1'))).toBe(7);
  await expect(page.locator('#batch-req-date')).toHaveValue('2026-09-14');
  await page.evaluate(() => newSelectionSession('synthetic-signed-launch-B'));
  expect(await page.evaluate(() => selectionState.selectedRequisitions.size)).toBe(0);
  await page.evaluate(() => newSelectionSession('synthetic-signed-launch-A', 2));
  expect(await page.evaluate(() => selectionState.selectedRequisitions.size)).toBe(0);
  await page.evaluate(async () => {
    await newSelectionSession('synthetic-signed-launch-A', 2);
    selectionState.selectedRequisitions.add('case-1');
    selectionState.selectedRequisitionRevisions.set('case-1', 7);
    PortalMiniAppRequisitions.updateBatchPanel();
    const key = Object.keys(sessionStorage)[0];
    const old = JSON.parse(sessionStorage.getItem(key));
    old.savedAt = Date.now() - 31 * 60 * 1000;
    sessionStorage.setItem(key, JSON.stringify(old));
    await newSelectionSession('synthetic-signed-launch-A', 2);
  });
  expect(await page.evaluate(() => selectionState.selectedRequisitions.size)).toBe(0);
});

test('Portal changed-case preview names the change without advancing the selection revision', async ({ page }) => {
  await boot(page, 'requisition');
  await page.locator('.farmer-card-checkbox').check();
  await page.locator('#batch-req-date').fill('2026-09-14');
  await page.evaluate(() => {
    document.getElementById('content').insertAdjacentHTML('beforeend', `<div id="requisition-preview-overlay" class="sheet-overlay"><p id="requisition-preview-sub"></p><div id="requisition-preview-summary"></div><div id="requisition-preview-warnings"></div><div id="requisition-preview-list"></div><div id="requisition-preview-progress"><span></span><span></span></div><p id="requisition-finalize-note"></p><button id="requisition-preview-cancel"></button><button id="requisition-preview-confirm"></button></div>`);
    PortalMiniAppApi.postJson = async () => ({ ok: true, data: { ok: true,
      workflow_revisions: { 'case-1': 8 }, preview_token: 'synthetic-preview', order_number: '1',
      requisition_date: '2026-09-14', ready_count: 1, blocked_count: 0,
      ready: [{ farmer: { id: 'case-1', customer_name: 'Synthetic updated farmer' } }], blocked: [], warnings: [],
    } });
  });
  await page.locator('#btn-generate-requisition').click();
  await expect(page.locator('#requisition-preview-warnings')).toContainText('Changed since selection: Synthetic updated farmer');
  expect(await page.evaluate(() => window.__state.selectedRequisitionRevisions.get('case-1'))).toBe(7);
  expect(await page.evaluate(() => window.__state.pendingRequisitionPayload.workflow_revisions['case-1'])).toBe(8);
});

test('Portal inspection preserves edits but remains blocked during a write', async ({ page }) => {
  await boot(page, 'all');
  await page.evaluate(() => MiniAppUtils.setCloseProtection('network-write:synthetic', true));
  await page.locator('.farmer-card').click();
  await expect(page).toHaveURL(/\/s\/all\/$/);
  await page.evaluate(() => MiniAppUtils.setCloseProtection('network-write:synthetic', false));
  await page.locator('.farmer-card').click();
  await expect(page).toHaveURL(/\/cases\/case-1/);
});

test('Portal a failed repeat inspection preserves the existing Forward entry', async ({ page }) => {
  await boot(page, 'requisition');
  await page.locator('.farmer-card-checkbox').check();
  await page.locator('.farmer-card').click({ position: { x: 140, y: 10 } });
  await expect(page).toHaveURL(/\/cases\/case-1/);
  await page.goBack();
  await expect(page.locator('.farmer-card-checkbox')).toBeChecked();
  await page.route('http://miniapp.test/portal/cases/**', route => route.fulfill({ status: 503, body: 'Unavailable' }));
  await page.locator('.farmer-card').click({ position: { x: 140, y: 10 } });
  await expect(page.locator('#toast')).toContainText('Could not open');
  await page.goForward();
  await expect(page.locator('#portal-screen')).toHaveAttribute('data-screen', 'case_history');
});

test('Portal read-only order viewers cannot select cases', async ({ page }) => {
  await boot(page, 'requisition', false, ['portal.requisition.view', 'portal.case.read']);
  await expect(page.locator('.farmer-card-checkbox')).toHaveCount(0);
  expect(await page.evaluate(() => window.__state.selectedRequisitions.size)).toBe(0);
});

test('Portal explicit selection clearing requires confirmation', async ({ page }) => {
  await boot(page, 'requisition');
  await page.locator('.farmer-card-checkbox').check();
  page.once('dialog', dialog => dialog.dismiss());
  await page.locator('#batch-clear-selection').click();
  await expect(page.locator('.farmer-card-checkbox')).toBeChecked();
  page.once('dialog', dialog => dialog.accept());
  await page.locator('#batch-clear-selection').click();
  await expect(page.locator('.farmer-card-checkbox')).not.toBeChecked();
  expect(await page.evaluate(() => window.__state.selectedRequisitions.size)).toBe(0);
});

test('Portal invalid history markup does not replace the queue', async ({ page }) => {
  await boot(page, 'all');
  await page.route('http://miniapp.test/portal/cases/**', route => route.fulfill({ contentType: 'text/html', body: '<div id="portal-screen" data-screen="all">Invalid history response</div>' }));
  await page.locator('.farmer-card').click();
  await expect(page.locator('#toast')).toContainText('could not start');
  await expect(page.locator('.farmer-card')).toHaveCount(1);
  await expect(page).toHaveURL(/\/s\/all\/$/);
});

for (const exit of ['sheet-back', 'telegram']) test(`Portal ${exit} keeps visit photos when discard is cancelled`, async ({page}) => {
  await boot(page, 'jbl');
  await page.evaluate(() => window.__state.capabilities.add('portal.jbl_media.write'));
  await page.locator('.farmer-card').click();
  await selectVisitPhoto(page);
  page.once('dialog', dialog => dialog.dismiss());
  if (exit === 'telegram') await page.evaluate(() => window.__backHandler());
  else await page.locator('#sheet-back').click();
  await expect(page.locator('#sheet-overlay')).toHaveClass(/open/);
  await expect(page.locator('#jbl-visit-photo-media-name')).toContainText('1 selected');
  expect(await page.evaluate(() => window.__writes)).toEqual([]);
  page.once('dialog', dialog => dialog.accept());
  if (exit === 'telegram') await page.evaluate(() => window.__backHandler());
  else await page.locator('#sheet-back').click();
  await expect(page.locator('#sheet-overlay')).not.toHaveClass(/open/);
  await page.locator('.farmer-card').click();
  await expect(page.locator('#jbl-visit-photo-media-name')).toContainText('No files selected');
});

const backMarkup = id => portalTemplate.match(new RegExp(`<([a-z]+)\\b(?=[^>]*id="${id}")[^>]*>[\\s\\S]*?<\\/\\1>`))[0];
const depositTemplate = fs.readFileSync(path.resolve(__dirname, '../templates/portal/partials/hb_deposit_detail.html'), 'utf8');
for (const item of [
  {name:'invoice', screen:'invoices', markup:backMarkup('invoice-detail-route-back'), url:'/portal/s/invoices/invoice-1/', parent:'/portal/s/invoices/'},
  {name:'installation', screen:'hb_actions', markup:backMarkup('hb-action-back'), url:'/portal/s/hb-actions/case-1/?workstream=installation', parent:'/portal/s/hb-actions/?queue=installation'},
  {name:'commissioning', screen:'hb_actions', markup:backMarkup('hb-action-back'), url:'/portal/s/hb-actions/case-1/?workstream=commissioning', parent:'/portal/s/hb-actions/?queue=commissioning'},
  {name:'deposit', screen:'hb_actions', markup:depositTemplate.match(/<a class="case-history-back"[\s\S]*?<\/a>/)[0], url:'/portal/s/hb-actions/case-1/?workstream=deposits', parent:'/portal/s/hb-actions/?queue=deposits'},
]) for (const canReadAll of [true, false]) test(`Portal ${item.name} Back returns to its own parent with All Cases access=${canReadAll}`, async ({page}) => {
  await boot(page, 'all');
  await page.addStyleTag({content:'.case-history-back{display:inline-flex;min-width:32px;min-height:32px}'});
  const markup = item.markup.replace(/{% url '([^']+)' %}/g, (_, name) => name === 'portal_invoices_screen' ? '/portal/s/invoices/' : '/portal/s/hb-actions/')
    .replace(/{{ hb_action_workstream\|default:'installation' }}/g, item.name);
  await page.evaluate(({screen, url, markup, canReadAll}) => {
    history.replaceState({}, '', url);
    document.getElementById('portal-screen').dataset.screen = screen;
    document.getElementById('page-all').insertAdjacentHTML('afterbegin', markup);
    if (!canReadAll) window.__state.capabilities.delete('portal.case.read');
  }, {...item, markup, canReadAll});
  await page.locator('.case-history-back').click();
  await expect(page).toHaveURL('http://miniapp.test' + item.parent);
});

async function bootBackShell(page, url, {topLevel = false, body = ''} = {}) {
  await page.route('http://miniapp.test/**', route => route.fulfill({contentType:'text/html', body:'<!doctype html><title>Synthetic Portal</title>'}));
  await page.goto('http://miniapp.test' + url);
  await mountPortalShell(page, `<div id="portal-screen" data-screen="payments" data-top-level="${topLevel}">${body}</div>`);
  await page.route('http://miniapp.test/**', route => route.fulfill({contentType:'text/html', body:'<!doctype html><title>Synthetic Portal destination</title>'}));
  await page.evaluate(() => {
    document.querySelector('#sidebar nav').innerHTML = ['dashboard','invoices','payments','farmup','hb_actions'].map(screen => `<a class="shell-nav-link" data-screen="${screen}" href="/portal/s/${screen === 'hb_actions' ? 'hb-actions' : screen}/">${screen}</a>`).join('');
    window.__back = null;
    window.__backVisible = false;
    window.Telegram = {WebApp:{ready(){},expand(){},onEvent(){},BackButton:{onClick(fn){window.__back=fn;},offClick(){window.__back=null;},show(){window.__backVisible=true;},hide(){window.__backVisible=false;}}}};
    window.PortalAppShell = {activate(){}};
  });
  for (const name of ['utils.js','portal_dialogs.js','miniapp-nav.js']) await page.addScriptTag({path:asset(name)});
  await page.evaluate(() => document.dispatchEvent(new Event('DOMContentLoaded')));
}

for (const [url, parent] of [
  ['/portal/s/payments/batch-1/?status=completed&page=3&search=104', '/portal/s/payments/?status=completed&page=3&search=104'],
  ['/portal/s/approvals/payments/batch-1/?status=in_review&page=2&search=23', '/portal/s/approvals/payments/?status=in_review&page=2&search=23'],
  ['/portal/s/farmup/batch-1/', '/portal/s/farmup/'],
  ['/portal/s/hb-actions/case-1/?workstream=deposits', '/portal/s/hb-actions/?queue=deposits'],
  ['/portal/s/hb-actions/case-1/?workstream=commissioning', '/portal/s/hb-actions/?queue=commissioning'],
  ['/portal/s/invoices/invoice-1/', '/portal/s/invoices/'],
]) test(`Portal Telegram Back uses the parent of ${url}`, async ({page}) => {
  await bootBackShell(page, url);
  await page.evaluate(() => window.__back());
  await expect(page).toHaveURL('http://miniapp.test' + parent);
});

test('Portal Telegram Back uses the rendered HB workstream on an inferred commissioning deep link', async ({page}) => {
  await bootBackShell(page, '/portal/s/hb-actions/case-1/', {body:'<a id="hb-action-back" href="/portal/s/hb-actions/?queue=commissioning">Back</a>'});
  await page.evaluate(() => window.__back());
  await expect(page).toHaveURL('http://miniapp.test/portal/s/hb-actions/?queue=commissioning');
});

for (const topLevel of [true, false]) test(`Portal Telegram Back dismisses the drawer before navigating, top level=${topLevel}`, async ({page}) => {
  const url = topLevel ? '/portal/s/payments/' : '/portal/s/payments/batch-1/';
  await bootBackShell(page, url, {topLevel});
  await page.locator('#shell-menu-button').click();
  await expect.poll(() => page.evaluate(() => window.__backVisible)).toBe(true);
  await page.evaluate(() => window.__back());
  await expect(page.locator('#sidebar')).not.toHaveClass(/open/);
  await expect(page.locator('#shell-menu-button')).toBeFocused();
  await expect(page).toHaveURL('http://miniapp.test' + url);
  await expect.poll(() => page.evaluate(() => window.__backVisible)).toBe(!topLevel);
});

test('Portal Telegram Back cancels payment confirmation without submitting or leaving the batch', async ({page}) => {
  await bootBackShell(page, '/portal/s/payments/batch-1/', {body:backMarkup('payment-submit-confirm')});
  await page.evaluate(() => {
    window.__submissions=0;
    const dialog=document.getElementById('payment-submit-confirm');
    dialog.addEventListener('close', () => {if(dialog.returnValue === 'confirm') window.__submissions++;});
    dialog.showModal();
  });
  await page.evaluate(() => window.__back());
  await expect(page.locator('#payment-submit-confirm')).not.toHaveAttribute('open');
  expect(await page.evaluate(() => document.getElementById('payment-submit-confirm').returnValue)).toBe('cancel');
  expect(await page.evaluate(() => window.__submissions)).toBe(0);
  await expect(page).toHaveURL('http://miniapp.test/portal/s/payments/batch-1/');
});

test('Portal Telegram Back honours a dialog cancellation guard', async ({page}) => {
  await bootBackShell(page, '/portal/s/payments/batch-1/', {body:'<dialog id="guarded"><button>Wait</button></dialog>'});
  await page.evaluate(() => {const dialog=document.getElementById('guarded');dialog.addEventListener('cancel', event => event.preventDefault());dialog.showModal();});
  await page.evaluate(() => window.__back());
  await expect(page.locator('#guarded')).toHaveAttribute('open');
  await expect(page).toHaveURL('http://miniapp.test/portal/s/payments/batch-1/');
});

test('Portal parent Back retains unsaved edits and blocks navigation during a write', async ({page}) => {
  await bootBackShell(page, '/portal/s/payments/batch-1/?status=completed&page=3');
  await page.evaluate(() => MiniAppUtils.setCloseProtection('synthetic-unsaved', true));
  page.once('dialog', dialog => dialog.dismiss());
  await page.evaluate(() => window.__back());
  await expect(page).toHaveURL('http://miniapp.test/portal/s/payments/batch-1/?status=completed&page=3');
  await page.evaluate(() => {
    MiniAppUtils.setCloseProtection('synthetic-unsaved', false);
    MiniAppUtils.setCloseProtection('network-write:synthetic', true);
  });
  await page.evaluate(() => window.__back());
  await expect(page).toHaveURL('http://miniapp.test/portal/s/payments/batch-1/?status=completed&page=3');
  await page.evaluate(() => {
    MiniAppUtils.setCloseProtection('network-write:synthetic', false);
    window.__back();
  });
  await expect(page).toHaveURL('http://miniapp.test/portal/s/payments/?status=completed&page=3');
});

for (const theme of ['light','dark']) test(`Portal Telegram Back cancels the active confirmation before its parent in ${theme}`, async ({page}, info) => {
  await page.setViewportSize({width:320,height:740});
  await bootBackShell(page, '/portal/s/payments/batch-1/', {body:'<div id="parent" class="sheet-overlay open" role="dialog" aria-modal="true"><div class="sheet-panel"><button class="sheet-close-button">Close</button><p>Synthetic payment</p></div></div>'});
  await page.evaluate(theme => {
    document.documentElement.dataset.miniappColorScheme = theme;
    const colors = theme === 'dark' ? {bg:'#17171e','secondary-bg':'#20202c',text:'#ffffff',hint:'#a8a8b3'} : {bg:'#f5f7f8','secondary-bg':'#ffffff',text:'#17212b',hint:'#6d7a86'};
    for (const [key,value] of Object.entries(colors)) document.documentElement.style.setProperty(`--tg-theme-${key}-color`, value);
    window.__confirmationResult='pending';
    window.PortalDialogs.confirmAction('Remove case?', 'Remove the synthetic case from this batch?', 'Remove').then(result => {window.__confirmationResult=result;});
  }, theme);
  await expect(page.locator('.invoice-action-confirm-overlay')).toBeVisible();
  await expect(page.locator('.invoice-action-confirm')).toHaveCSS('background-color', theme === 'dark' ? 'rgb(32, 32, 44)' : 'rgb(255, 255, 255)');
  await page.screenshot({path:info.outputPath(`back-confirmation-${theme}.png`)});
  await page.evaluate(() => window.__back());
  await expect(page.locator('.invoice-action-confirm-overlay')).toHaveCount(0);
  expect(await page.evaluate(() => window.__confirmationResult)).toBe(false);
  await expect(page.locator('#parent')).toHaveClass(/open/);
  await expect(page.locator('#parent')).not.toHaveAttribute('inert');
  await expect(page).toHaveURL('http://miniapp.test/portal/s/payments/batch-1/');
});
