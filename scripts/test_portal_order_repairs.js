'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

(async () => {
  let input=''; for await (const part of process.stdin) input+=part;
  const config=JSON.parse(input);
  assert.equal(new URL(config.origin).origin,'http://127.0.0.1:8002');
  const failures=[];
  const check=(ok,message)=>{if(!ok)failures.push(message);};
  const browser=await chromium.launch();
  try {
    const page=await browser.newPage({viewport:{width:390,height:844},acceptDownloads:true});
    let historyRequests=0;
    page.on('request',r=>{if(new URL(r.url()).pathname==='/api/portal/document-history/')historyRequests++;});
    page.setDefaultTimeout(10000);
    page.on('pageerror',e=>failures.push('Browser exception: '+e.message));
    await page.route('**/*',r=>new URL(r.request().url()).origin===config.origin?r.continue():r.abort());
    await page.addInitScript(initData=>{
      window.__downloads=[]; window.__themeHandlers=[];
      window.Telegram={WebApp:{initData,version:'8.0',colorScheme:'light',themeParams:{},ready(){},expand(){},onEvent(name,handler){if(name==='themeChanged')window.__themeHandlers.push(handler);},offEvent(){},
        enableClosingConfirmation(){},disableClosingConfirmation(){},BackButton:{show(){},hide(){},onClick(){},offClick(){}},
        MainButton:{hide(){},offClick(){},onClick(){}},downloadFile(options,callback){window.__downloads.push(options);callback(true);}}};
    },config.initData);
    const go=async url=>{await page.setExtraHTTPHeaders({'X-Telegram-Init-Data':config.initData});await page.goto(config.origin+url);};
    fs.mkdirSync(config.artifacts,{recursive:true});
    const theme=async dark=>page.evaluate(dark=>{
      const app=window.Telegram.WebApp;
      app.colorScheme=dark?'dark':'light';
      app.themeParams=dark?{bg_color:'#17171e',secondary_bg_color:'#20202c',text_color:'#ffffff',hint_color:'#a8a8b3',link_color:'#72bdff',button_color:'#2481cc',button_text_color:'#ffffff'}:{};
      for(const handler of window.__themeHandlers)handler();
    },dark);
    await go(`/portal/cases/${config.review_case_id}/`);
    const review=page.locator('[data-legacy-confirm]');
    await review.locator('summary').click();
    await page.locator('#legacy-next-state').selectOption('jbl_visit');
    const firstAction=()=>page.request.post(config.origin+config.review_write_url,{
      data:{},headers:{'X-Telegram-Init-Data':config.initData,'X-Request-ID':`synthetic-review-${Date.now()}`}});
    const held=await firstAction();
    check(held.status()===409&&(await held.json()).code==='legacy_confirmation_required','Unconfirmed inferred legacy stage admits a workflow action');
    await page.screenshot({path:path.join(config.artifacts,'legacy-stage-review-390.png'),fullPage:true,animations:'disabled'});
    await page.getByRole('button',{name:'Confirm legacy continuation',exact:true}).click();
    await review.waitFor({state:'detached'});
    const admitted=await firstAction();
    check([400,428].includes(admitted.status()),'Confirmed case cannot reach the normal visit validation');
    check((await admitted.json()).code!=='legacy_confirmation_required','Confirmed legacy stage remains held');
    await page.screenshot({path:path.join(config.artifacts,'legacy-stage-confirmed-390.png'),fullPage:true,animations:'disabled'});
    await go('/portal/s/batches/');
    await page.locator('.batch-card').first().waitFor();
    const typography=[];
    const checkFont=async selector=>{
      const actual=await page.locator(selector).evaluateAll(nodes=>({shared:getComputedStyle(document.body).fontFamily,
        elements:nodes.map(node=>({tag:node.tagName,font:getComputedStyle(node).fontFamily}))}));
      typography.push({selector,...actual});
      check(actual.elements.length>0&&actual.elements.every(node=>node.font===actual.shared),`Order typography differs from Portal: ${JSON.stringify(actual)}`);
    };
    await checkFont('#page-batches,#page-batches h1,#order-search,.batch-card .fc-name');
    await page.getByRole('button',{name:'Filter orders',exact:true}).click();
    await page.getByLabel('Status',{exact:true}).selectOption('cancelled');
    await page.keyboard.press('Escape');
    check(await page.locator('#order-filter-label').innerText()==='Filters','Dismissed filter applies an unconfirmed choice');
    check(await page.getByRole('button',{name:'Filter orders',exact:true}).evaluate(e=>e===document.activeElement),'Filter dismissal loses focus');
    const filter = async status => {
      await page.locator('.batch-card').first().waitFor();
      await page.getByRole('button',{name:'Filter orders',exact:true}).click();
      await page.getByLabel('Status',{exact:true}).selectOption(status);
      const request=page.waitForResponse(r=>r.url().includes('/requisition-batches/fragment/')&&new URL(r.url()).searchParams.get('status')===status);
      await page.getByRole('button',{name:'Apply filters',exact:true}).click();
      await request;
      await page.waitForFunction(()=>!document.querySelector('#batches-list .mini-skeleton-list'));
    };
    await filter('legacy');
    check(await page.locator('.batch-card').count()===1,'Legacy filter does not cover the server queue');
    check((await page.locator('#batches-list').innerText()).includes('229'),'Legacy order missing');
    await page.getByRole('link',{name:'View order 229',exact:true}).click();
    await page.locator('#batch-detail-clients .name a').first().waitFor();
    await page.locator('#batch-detail-return').click();
    check(new URL(page.url()).searchParams.get('status')==='legacy','Close loses order status filter');
    await filter('cancelled');
    check((await page.locator('#batches-list').innerText()).includes('HB-CANCELLED'),'Cancelled filter lost its order');
    await filter('active');
    check(await page.locator('.batch-card').count()===1,'Active filter includes historical/cancelled records');
    await page.getByRole('button',{name:'Filter orders',exact:true}).click();
    await page.getByRole('button',{name:'Clear',exact:true}).click();
    await page.locator('#order-filter-overlay').waitFor({state:'hidden'});
    await page.waitForFunction(()=>document.querySelectorAll('.batch-card').length===3);
    for(const width of [320,390,1280]) {
      await page.setViewportSize({width,height:844});
      await checkFont('#page-batches,#page-batches h1,#order-search,.batch-card .fc-name');
      await page.screenshot({path:path.join(config.artifacts,`queue-${width}.png`),fullPage:true,animations:'disabled'});
      check(await page.locator('#page-batches [role="tablist"]').count()===0,'Queue keeps status tabs outside filters');
      check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`Order queue overflows at ${width}px`);
      check(await page.locator('.batch-card').evaluateAll(cards=>cards.every(card=>card.getBoundingClientRect().right<=innerWidth)),`Order cards are clipped at ${width}px`);
      const search=await page.locator('#page-batches .portal-queue-search').evaluate(label=>{
        const icon=label.querySelector(':scope > svg').getBoundingClientRect(), input=label.querySelector('input').getBoundingClientRect();
        return {iconY:icon.y+icon.height/2,inputY:input.y+input.height/2};
      });
      check(Math.abs(search.iconY-search.inputY)<=1,`Search glyph is not vertically centered at ${width}px: ${JSON.stringify(search)}`);
    }
    await page.setViewportSize({width:390,height:844});
    await theme(true);
    await page.screenshot({path:path.join(config.artifacts,'queue-dark-390.png'),fullPage:true,animations:'disabled'});
    await page.getByRole('button',{name:'Filter orders',exact:true}).click();
    await page.screenshot({path:path.join(config.artifacts,'filter-dark-390.png'),fullPage:true,animations:'disabled'});
    await page.keyboard.press('Escape');
    await go('/portal/s/batches/?search=Alpha');
    await page.locator('.batch-card-meta-row').first().waitFor();
    await page.locator('.batch-card-meta-row').first().click();
    try {await page.waitForURL('**/portal/orders/**',{timeout:1200});}
    catch {failures.push('Whole order card does not open Order Details');await page.locator('.batch-card').first().click();}
    await page.locator('#batch-detail-clients .name a').first().waitFor();
    for(const width of [320,390,1280]) {
      await page.setViewportSize({width,height:844});
      await checkFont('.order-detail-page,#batch-detail-title,.order-client-card .name a');
      const sizes=await page.evaluate(()=>({content:document.getElementById('content').getBoundingClientRect().width,
        panel:document.querySelector('.order-detail-page>.sheet-panel').getBoundingClientRect().width,
        border:getComputedStyle(document.querySelector('.order-detail-page>.sheet-panel')).borderTopWidth,
        close:document.querySelector('#batch-detail-overlay .sheet-header .miniapp-icon-button')?.getBoundingClientRect().width||0,
        overflow:document.documentElement.scrollWidth>innerWidth,
        panelHeight:document.querySelector('.order-detail-page>.sheet-panel').getBoundingClientRect().height,
        childrenHeight:[...document.querySelector('.order-detail-page>.sheet-panel').children].reduce((sum,e)=>sum+e.getBoundingClientRect().height,0)}));
      fs.writeFileSync(path.join(config.artifacts,`layout-${width}.json`),JSON.stringify(sizes));
      check(sizes.panel>=sizes.content-2,`Order detail is not full width at ${width}px: ${JSON.stringify(sizes)}`);
      check(sizes.close>=40,`Order detail lacks a stable close control at ${width}px`);
      check(!sizes.overflow,`Order detail overflows at ${width}px`);
      check(await page.locator('.order-client-card').evaluateAll(cards=>cards.every(card=>card.getBoundingClientRect().right<=innerWidth)),`Client cards are clipped at ${width}px`);
      check(await page.locator('#batch-detail-actions .btn').evaluateAll(buttons=>buttons.every(button=>button.getBoundingClientRect().width>=44)),`Order actions are too small at ${width}px`);
      check(sizes.panelHeight<=sizes.childrenHeight+4,`Order panel creates blank space below its content at ${width}px`);
      await page.screenshot({path:path.join(config.artifacts,`order-${width}.png`),fullPage:true,animations:'disabled'});
    }
    await page.setViewportSize({width:390,height:844});
    await theme(true);
    await page.screenshot({path:path.join(config.artifacts,'order-dark-390.png'),fullPage:true,animations:'disabled'});
    await page.locator('#batch-detail-return').click();
    await page.waitForURL('**/portal/s/batches/?search=Alpha');
    await page.getByRole('link',{name:'View order HB-10',exact:true}).focus();
    await page.keyboard.press('Enter');
    await page.locator('#batch-detail-clients .name a').first().waitFor();
    await page.locator('#batch-detail-preview').click();
    await page.locator('#requisition-preview-overlay.open').waitFor();
    check((await page.locator('#requisition-preview-list').innerText()).includes('SYNTHETIC ALPHA CUSTOMER'),'Order preview lost retained clients');
    check(await page.locator('#requisition-preview-confirm').isHidden(),'Saved order preview exposes generation');
    await page.locator('#requisition-preview-close').click();
    await page.setExtraHTTPHeaders({});
    const download=page.locator('[data-order-workbook]');
    const direct=page.waitForEvent('download',{timeout:1500}).catch(()=>null);
    await download.click();
    await direct;
    let requests=await page.evaluate(()=>window.__downloads);
    check(requests.length===1,'Order workbook does not use the Mini App downloader');
    if(requests.length){
      check(requests[0].file_name===config.filename,'Order filename not preserved');
      const response=await page.request.get(requests[0].url);
      check(response.status()===200,'Order download requires unavailable Telegram headers');
      if(response.ok())check((await response.body()).equals(Buffer.from(config.workbook,'base64')),'Order bytes changed');
    }
    await page.locator('#batch-detail-signoff summary').click();
    const choosingScan=page.waitForEvent('filechooser');
    await page.locator('#batch-detail-signoff .invoice-upload-dropzone').click();
    const scanPicker=await choosingScan;
    await page.evaluate(id=>PortalMiniAppRequisitions.openBatchDetail(id),config.order_id);
    await scanPicker.setFiles({name:'Synthetic signed order.pdf',mimeType:'application/pdf',buffer:Buffer.from(config.scan,'base64')});
    const scanInput=page.locator('#batch-detail-signoff .history-signed-scan');
    await page.locator('.history-signed-scan-status').filter({hasText:'Synthetic signed order.pdf selected'}).waitFor();
    await page.evaluate(id=>PortalMiniAppRequisitions.openBatchDetail(id),config.order_id);
    assert.equal(await scanInput.evaluate(input=>input.files?.[0]?.name),'Synthetic signed order.pdf','Refreshing this order clears the selected signed copy');
    await page.locator('.history-upload-signed-scan').click();
    check(await scanInput.evaluate(input=>input.files?.[0]?.name==='Synthetic signed order.pdf'),'Missing attestation clears the selected scan');
    await page.locator('.history-signoff-attest').check();
    await page.evaluate(id=>PortalMiniAppRequisitions.openBatchDetail(id),config.order_id);
    check(await scanInput.evaluate(input=>input.files?.[0]?.name==='Synthetic signed order.pdf'),'A repeated order refresh clears the selected scan');
    check(await page.locator('.history-signoff-attest').isChecked(),'Same-version refresh clears the scan attestation');
    const detailUrl=`${config.origin}/api/portal/requisition-batches/${config.order_id}/`;
    const refreshBatch=async change=>{
      await page.route(detailUrl,async route=>{
        const response=await route.fetch(),data=await response.json();
        change(data.batch);
        await route.fulfill({response,json:data});
      },{times:1});
      await page.evaluate(id=>PortalMiniAppRequisitions.openBatchDetail(id),config.order_id);
    };
    const reselectScan=async()=>{
      await page.locator('#batch-detail-signoff summary').click();
      await scanInput.setInputFiles({name:'Synthetic signed order.pdf',mimeType:'application/pdf',buffer:Buffer.from(config.scan,'base64')});
      await page.locator('.history-signoff-attest').check();
    };
    await page.route(`${detailUrl}retry-sync/`,route=>route.fulfill({json:{ok:true,batch:{id:config.order_id,drive_sync_status:'succeeded'}}}),{times:1});
    const storageRetry=page.waitForResponse(response=>response.url()===`${detailUrl}retry-sync/`&&response.request().method()==='POST');
    await refreshBatch(batch=>{batch.drive_sync_status='pending';});
    await storageRetry;
    await page.locator('#batch-detail-storage').waitFor({state:'hidden'});
    check(await scanInput.evaluate(input=>input.files?.[0]?.name==='Synthetic signed order.pdf'),'Background Drive refresh clears the selected scan');
    check(await page.locator('.history-signoff-attest').isChecked(),'Background Drive refresh clears attestation');
    await page.screenshot({path:path.join(config.artifacts,'selected-scan-after-refresh-390.png'),fullPage:true,animations:'disabled'});
    await refreshBatch(batch=>{batch.version+=1;batch.physical_signoff.source_version+=1;batch.physical_signoff.source_checksum='changed-workbook';});
    check(await scanInput.evaluate(input=>input.files.length===0),'Changed workbook retains a scan selected for the previous version');
    check(!await page.locator('.history-signoff-attest').isChecked(),'Changed workbook retains the previous attestation');
    await page.evaluate(id=>PortalMiniAppRequisitions.openBatchDetail(id),config.order_id);
    await reselectScan();
    await refreshBatch(batch=>{batch.physical_signoff.can_upload=false;});
    check(await scanInput.count()===0,'Revoked signing authority retains the upload input');
    await page.evaluate(id=>PortalMiniAppRequisitions.openBatchDetail(id),config.order_id);
    await reselectScan();
    const historyBefore=historyRequests;
    await page.locator('.history-upload-signed-scan').click();
    try {await page.locator('#batch-detail-signoff .history-retry-signed-scan').waitFor({timeout:2000});}
    catch {failures.push('Retained signed upload does not refresh Order Details');await go(`/portal/orders/${config.order_id}/`);}
    await page.locator('#batch-detail-signoff .history-retry-signed-scan').waitFor();
    check(historyRequests===historyBefore,'Order upload refresh loads off-screen Document History');
    check(await page.locator('#batch-detail-cancel').count()===0,'Retained scan leaves cancellation visible');
    await page.locator('#batch-detail-signoff .history-retry-signed-scan').click();
    try {await page.locator('#batch-detail-signoff .physical-signoff-approved').waitFor({timeout:2000});}
    catch {failures.push('Signed-scan retry does not refresh Order Details');await go(`/portal/orders/${config.order_id}/`);}
    await page.locator('#batch-detail-signoff .physical-signoff-approved').waitFor();
    check(historyRequests===historyBefore,'Order retry refresh loads off-screen Document History');
    check((await page.locator('#batch-detail-sub').innerText()).includes('Signed copy received'),'Order status does not refresh after signature');
    const signedSpacing=await page.locator('#batch-detail-signoff .physical-signoff-approved').evaluate(row=>{
      const rect=row.getBoundingClientRect();
      return [...row.querySelectorAll('button')].map(button=>{
        const box=button.getBoundingClientRect(),glyph=button.querySelector('svg').getBoundingClientRect();
        return {glyph:glyph.width,top:box.top-rect.top,bottom:rect.bottom-box.bottom,target:box.height};
      });
    });
    fs.writeFileSync(path.join(config.artifacts,'signed-copy-spacing.json'),JSON.stringify(signedSpacing));
    check(signedSpacing.length>=2&&signedSpacing.every(item=>item.glyph<=18),'Signed copy glyphs exceed the shared compact icon size');
    check(signedSpacing.every(item=>item.top>=6&&item.bottom>=6),'Signed copy actions touch the row borders');
    check(signedSpacing.every(item=>Math.abs(item.top-item.bottom)<=1),'Signed copy row spacing is asymmetric');
    check(signedSpacing.every(item=>item.target>=44),'Signed copy touch targets are too small');
    await page.setViewportSize({width:390,height:844});
    await page.screenshot({path:path.join(config.artifacts,'signed-controls-390.png'),fullPage:true,animations:'disabled'});
    await page.screenshot({path:path.join(config.artifacts,'signed-order-1280.png'),fullPage:true});
    await page.setExtraHTTPHeaders({'X-Telegram-Init-Data':config.initData});
    await page.locator('#batch-detail-clients .name a').first().click();
    await page.locator('.case360-workflow-heading strong').waitFor();
    check((await page.locator('.case360-workflow-heading strong').innerText()).includes('6 / 7 · HB Installation'),
      'Legacy continuation keeps Case History at Order after the signed copy is accepted');
    await page.screenshot({path:path.join(config.artifacts,'legacy-order-after-signature-390.png'),fullPage:true,animations:'disabled'});
    await go('/portal/s/history/');
    await page.locator('.history-kind[data-kind="payments"]').click();
    await page.locator('#history-list .history-document-card').first().waitFor();
    const paymentDownload=page.locator('.history-open-excel').first();
    requests=[];
    if(await paymentDownload.count()) {
      await page.setExtraHTTPHeaders({});
      await paymentDownload.click();
      requests=await page.evaluate(()=>window.__downloads);
    }
    check(requests.length===1,'Payment workbook does not use the Mini App downloader');
    if(requests.length){
      const response=await page.request.get(requests[0].url);
      check(response.status()===200,'Payment download requires unavailable Telegram headers');
      if(response.ok())check((await response.body()).equals(Buffer.from(config.workbook,'base64')),'Payment bytes changed');
    }
    const geometry=[], controls={};
    for(const screen of ['batches','jbl','credit','history','payments']) {
      await page.setViewportSize({width:390,height:844});
      await go(`/portal/s/${screen}/`);
      await page.locator(`#page-${screen}.active`).waitFor();
      await page.locator('#bottom-tabs .shell-nav-link').first().waitFor();
      await page.waitForFunction(()=>![...document.querySelectorAll('.page.active .spinner-inline,.page.active .mini-skeleton-list')].some(e=>e.getClientRects().length));
      const measure=await page.evaluate(()=>{
        const content=document.getElementById('content'),active=document.querySelector('.page.active');
        const box=active.getBoundingClientRect(),outer=content.getBoundingClientRect();
        return {screen:document.getElementById('portal-screen').dataset.screen,client:content.clientHeight,
          scroll:content.scrollHeight,activeHeight:box.height,activeTop:box.top-outer.top,
          paddingBottom:parseFloat(getComputedStyle(content).paddingBottom),overflow:document.documentElement.scrollWidth>innerWidth};
      });
      geometry.push(measure);
      if(['batches','jbl','credit'].includes(screen)) {
        controls[screen]=await page.locator(`#page-${screen} .portal-queue-search`).first().evaluate(label=>{
          const input=label.querySelector('input').getBoundingClientRect(),icon=label.querySelector(':scope > svg').getBoundingClientRect();
          const filter=label.parentElement.querySelector('.miniapp-filter-trigger').getBoundingClientRect();
          return {offset:icon.y+icon.height/2-input.y-input.height/2,glyph:icon.width,inputHeight:input.height,filterHeight:filter.height};
        });
        await page.screenshot({path:path.join(config.artifacts,`shared-controls-${screen}-390.png`),fullPage:true,animations:'disabled'});
        check(Math.abs(controls[screen].offset)<=1,`Shared ${screen} search glyph is not centered`);
      }
      check(!measure.overflow,`Shared ${screen} page overflows`);
      check(measure.scroll<=Math.max(measure.client,measure.activeTop+measure.activeHeight+measure.paddingBottom)+2,
        `Shared ${screen} page adds blank scrolling space below its content`);
    }
    fs.writeFileSync(path.join(config.artifacts,'shared-shell.json'),JSON.stringify(geometry,null,2));
    fs.writeFileSync(path.join(config.artifacts,'shared-controls.json'),JSON.stringify(controls,null,2));
    fs.writeFileSync(path.join(config.artifacts,'typography.json'),JSON.stringify(typography,null,2));
    check(controls.batches.glyph===controls.credit.glyph&&controls.batches.inputHeight===controls.credit.inputHeight&&controls.batches.filterHeight===controls.credit.filterHeight,'Orders search/filter geometry differs from Credit');
    await page.route('**/vendor-htmx-*.js*',r=>r.abort());
    await go('/portal/s/batches/?status=legacy');
    await page.locator('#batches-list .batch-card').first().waitFor();
    check(await page.locator('#batches-list .batch-card').count()===1,'JSON fallback drops the selected status');
    check((await page.locator('#batches-list').innerText()).includes('Historical · Legacy'),'JSON fallback drops the compact legacy status');
    await page.waitForLoadState('networkidle');
    assert.deepEqual(failures,[]);
    console.log('Order page/card, signed scan failure/retry and actual order/payment downloads passed.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
