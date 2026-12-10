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
      window.__downloads=[];
      window.Telegram={WebApp:{initData,version:'8.0',colorScheme:'light',themeParams:{},ready(){},expand(){},onEvent(){},offEvent(){},
        enableClosingConfirmation(){},disableClosingConfirmation(){},BackButton:{show(){},hide(){},onClick(){},offClick(){}},
        MainButton:{hide(){},offClick(){},onClick(){}},downloadFile(options,callback){window.__downloads.push(options);callback(true);}}};
    },config.initData);
    const go=async url=>{await page.setExtraHTTPHeaders({'X-Telegram-Init-Data':config.initData});await page.goto(config.origin+url);};
    fs.mkdirSync(config.artifacts,{recursive:true});
    await go('/portal/s/batches/?search=Alpha');
    await page.locator('.batch-card-meta-row').first().waitFor();
    await page.locator('.batch-card-meta-row').first().click();
    try {await page.waitForURL('**/portal/orders/**',{timeout:1200});}
    catch {failures.push('Whole order card does not open Order Details');await page.locator('.batch-card a.fc-name').first().click();}
    await page.locator('#batch-detail-clients .name a').waitFor();
    for(const width of [320,390,1280]) {
      await page.setViewportSize({width,height:844});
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
      check(sizes.panelHeight<=sizes.childrenHeight+4,`Order panel creates blank space below its content at ${width}px`);
      await page.screenshot({path:path.join(config.artifacts,`order-${width}.png`),fullPage:true,animations:'disabled'});
    }
    await page.locator('#batch-detail-return').click();
    await page.waitForURL('**/portal/s/batches/?search=Alpha');
    await page.getByRole('link',{name:'View order HB-10',exact:true}).focus();
    await page.keyboard.press('Enter');
    await page.locator('#batch-detail-clients .name a').waitFor();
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
    await page.locator('#batch-detail-signoff .history-signed-scan').setInputFiles({name:'Synthetic signed order.pdf',mimeType:'application/pdf',buffer:Buffer.from(config.scan,'base64')});
    await page.locator('.history-signoff-attest').check();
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
    check((await page.locator('#batch-detail-actions').innerText()).includes('Signed copy received'),'Order status does not refresh after signature');
    await page.screenshot({path:path.join(config.artifacts,'signed-order-1280.png'),fullPage:true});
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
    const geometry=[];
    for(const screen of ['batches','jbl','credit','history','payments']) {
      await page.setViewportSize({width:390,height:844});
      await go(`/portal/s/${screen}/`);
      await page.locator(`#page-${screen}.active`).waitFor();
      await page.locator('#bottom-tabs .shell-nav-link').first().waitFor();
      await page.waitForFunction(()=>![...document.querySelectorAll('.page.active .spinner-inline')].some(e=>e.getClientRects().length));
      const measure=await page.evaluate(()=>{
        const content=document.getElementById('content'),active=document.querySelector('.page.active');
        const box=active.getBoundingClientRect(),outer=content.getBoundingClientRect();
        return {screen:document.getElementById('portal-screen').dataset.screen,client:content.clientHeight,
          scroll:content.scrollHeight,activeHeight:box.height,activeTop:box.top-outer.top,
          paddingBottom:parseFloat(getComputedStyle(content).paddingBottom),overflow:document.documentElement.scrollWidth>innerWidth};
      });
      geometry.push(measure);
      check(!measure.overflow,`Shared ${screen} page overflows`);
      check(measure.scroll<=Math.max(measure.client,measure.activeTop+measure.activeHeight+measure.paddingBottom)+2,
        `Shared ${screen} page adds blank scrolling space below its content`);
    }
    fs.writeFileSync(path.join(config.artifacts,'shared-shell.json'),JSON.stringify(geometry,null,2));
    assert.deepEqual(failures,[]);
    console.log('Order page/card, signed scan failure/retry and actual order/payment downloads passed.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
