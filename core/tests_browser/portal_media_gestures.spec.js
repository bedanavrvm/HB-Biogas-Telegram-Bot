'use strict';
const path = require('node:path');
const fs = require('node:fs');
const {test, expect} = require('playwright/test');
const asset = name => path.resolve(__dirname, '../static/miniapp', name);
const {mountPortalShell} = require('./fixtures/portal_shell');

for(const width of [320,390,768])test(`PDF rotation refits pages, retains orientation and resets for a new document at ${width}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});
  await mountPortalShell(page,'<div id="preview" style="height:600px"></div>');
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(()=>{
    const canvas=document.createElement('canvas');canvas.width=800;canvas.height=400;
    canvas.getContext('2d').fillRect(0,0,800,400);
    const png=canvas.toDataURL();window.originalPreview=`<figure><img alt="Page 1" src="${png}"></figure><figure><img alt="Page 2" src="${png}"></figure>`;
    window.rotationBlob=new Blob([originalPreview],{type:'text/html'});
    window.rotationUrl=SecureMediaViewer.renderBlob(document.getElementById('preview'),rotationBlob,{rotate:true});
  });
  const stage=page.locator('.secure-media-stage');
  await expect(page.locator('#preview img')).toHaveJSProperty('naturalWidth',800);
  await page.getByRole('button',{name:'Rotate preview clockwise'}).click();
  await expect(stage).toHaveAttribute('data-rotation','90');
  const box=await stage.boundingBox(),img=await page.locator('#preview img').boundingBox();
  expect(img.width).toBeLessThanOrEqual(box.width+1);expect(img.height).toBeLessThanOrEqual(box.height+1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  const rotate=await page.getByRole('button',{name:'Rotate preview clockwise'}).boundingBox();
  expect(rotate.width).toBeGreaterThanOrEqual(44);expect(rotate.height).toBeGreaterThanOrEqual(44);
  await page.screenshot({path:info.outputPath(`pdf-rotated-${width}.png`),fullPage:true});
  await page.getByRole('button',{name:'Zoom in',exact:true}).click();await expect(stage).toHaveAttribute('data-zoom','1.5');
  await page.getByRole('button',{name:'Next page'}).click();await expect(page.locator('#preview img')).toHaveAttribute('alt','Page 2');
  await expect(stage).toHaveAttribute('data-rotation','90');await expect(stage).toHaveAttribute('data-zoom','1');
  expect(await page.evaluate(()=>rotationBlob.text())).toBe(await page.evaluate(()=>originalPreview));
  await page.evaluate(()=>{SecureMediaViewer.revoke(rotationUrl);SecureMediaViewer.renderBlob(document.getElementById('preview'),rotationBlob,{rotate:true});});
  await expect(page.locator('.secure-media-stage')).toHaveAttribute('data-rotation','0');
});

test('closing a selected PDF aborts its render request and cannot replace a later preview',async({page})=>{
  await page.setContent('<div id="preview"></div>');await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(()=>{
    window.fetch=(_url,options)=>new Promise((_resolve,reject)=>options.signal.addEventListener('abort',()=>{window.previewAborted=true;reject(new Error('aborted'));}));
    const url=SecureMediaViewer.renderBlob(document.getElementById('preview'),new Blob(['%PDF-synthetic'],{type:'application/pdf'}),{rotate:true});
    SecureMediaViewer.revoke(url);document.getElementById('preview').textContent='Later document';
  });
  expect(await page.evaluate(()=>window.previewAborted)).toBe(true);
  await expect(page.locator('#preview')).toHaveText('Later document');
});

test('existing gallery consumers retain next-document controls for single images', async ({page}) => {
  await mountPortalShell(page,'<div id="preview"></div>');
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    window.nextDocumentCalls=0;
    SecureMediaViewer.renderBlob(document.getElementById('preview'),new Blob([
      '<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40"><rect width="40" height="40" fill="white"/></svg>'
    ],{type:'image/svg+xml'}),{onNext:()=>nextDocumentCalls++});
  });
  await page.getByRole('button',{name:'Next page',exact:true}).click();
  expect(await page.evaluate(()=>nextDocumentCalls)).toBe(1);
});

test('selected PDF preview supplies identity and the required submission key', async ({page}) => {
  await page.setContent('<div id="preview"></div>');
  await page.addScriptTag({path:asset('utils.js')});
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    window.Telegram = {WebApp:{initData:'synthetic-preview-proof'}};
    window.fetch = async (_url, options) => {
      window.previewHeaders = options.headers;
      if (!options.headers['Idempotency-Key']) return new Response('', {status:428});
      const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII=';
      return new Response(`<figure><img src="${png}" alt="Page 1"></figure>`);
    };
    SecureMediaViewer.renderBlob(document.getElementById('preview'), new Blob(['%PDF-synthetic'], {type:'application/pdf'}), {rotate:true});
  });
  await expect(page.locator('#preview img')).toHaveCount(1);
  const headers = await page.evaluate(() => previewHeaders);
  expect(headers['X-Request-ID']).toBe(headers['Idempotency-Key']);
  expect(headers['Idempotency-Key']).toBeTruthy();
  expect(headers['X-Telegram-Init-Data']).toBe('synthetic-preview-proof');
});

for(const width of [320,390,768])test(`shared viewer navigation stays at opposite ends ${width}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});
  await page.setContent('<div id="preview"></div>');
  await page.addStyleTag({path:asset('base.css')});
  await page.addStyleTag({path:asset('portal.css')});
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(()=>{
    const png='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII=';
    SecureMediaViewer.renderBlob(document.getElementById('preview'),new Blob([`<html><figure><img src="${png}"></figure><figure><img src="${png}"></figure></html>`],{type:'text/html'}));
  });
  const bar=await page.locator('.secure-media-controls').boundingBox();
  const previous=await page.getByRole('button',{name:'Previous page'}).boundingBox();
  const next=await page.getByRole('button',{name:'Next page'}).boundingBox();
  expect(previous.x-bar.x).toBeLessThanOrEqual(7);
  expect(bar.x+bar.width-next.x-next.width).toBeLessThanOrEqual(7);
  expect(previous.y).toBe(next.y);
  await page.screenshot({path:info.outputPath(`viewer-toolbar-${width}.png`)});
});

test('rendered PDF pages use the same zoomable image viewer, not a native PDF frame', async ({page}) => {
  await page.setContent('<div id="preview"></div>');
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    const png = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII=';
    SecureMediaViewer.renderBlob(document.getElementById('preview'), new Blob([
      `<html><body><figure><img src="${png}" alt="Page 1"></figure><figure><img src="${png}" alt="Page 2"></figure></body></html>`,
    ], {type:'text/html'}));
  });
  await expect(page.locator('#preview img')).toHaveCount(1);
  await expect(page.getByRole('button', {name:'Next page'})).toBeVisible();
  await expect(page.locator('#preview iframe')).toHaveCount(0);
  await page.getByRole('button', {name:'Next page'}).click();
  await expect(page.locator('#preview img')).toHaveAttribute('alt','Page 2');
  const stage = page.locator('.secure-media-stage');
  await stage.dispatchEvent('pointerdown', {pointerId:1, clientX:100, clientY:100});
  await stage.dispatchEvent('pointerdown', {pointerId:2, clientX:200, clientY:100});
  await stage.dispatchEvent('pointermove', {pointerId:2, clientX:300, clientY:100});
  await expect(stage).toHaveAttribute('data-zoom','2');
  await stage.dispatchEvent('pointerup', {pointerId:1, clientX:0, clientY:100});
  await stage.dispatchEvent('pointerup', {pointerId:2, clientX:300, clientY:100});
  await expect(page.locator('#preview img')).toHaveAttribute('alt','Page 2');
  await page.getByRole('button', {name:'Reset zoom'}).click();
  await stage.dispatchEvent('pointerdown', {pointerId:3, clientX:100, clientY:100});
  await stage.dispatchEvent('pointerup', {pointerId:3, clientX:230, clientY:100});
  await expect(page.locator('#preview img')).toHaveAttribute('alt','Page 1');
});

test('closing a pending HTML preview prevents late rendering and untrusted HTML never executes', async ({page}) => {
  await page.setContent('<div id="preview"></div>');
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    const blob = new Blob(['synthetic'], {type:'text/html'});
    blob.text = () => new Promise(resolve => window.finishPreview = resolve);
    const url = SecureMediaViewer.renderBlob(document.getElementById('preview'), blob);
    SecureMediaViewer.revoke(url);
    finishPreview('<figure><img src="https://untrusted.invalid/customer"></figure><script>window.previewExecuted=true</script>');
  });
  await expect(page.locator('#preview')).toBeEmpty();
  expect(await page.evaluate(() => window.previewExecuted)).toBeUndefined();
});

test('clients with existing gesture controllers keep one image and no duplicate controls', async ({page}) => {
  await page.setContent('<div id="preview"></div>');
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => SecureMediaViewer.renderBlob(document.getElementById('preview'), new Blob(['synthetic'], {type:'image/png'}), {gestures:false}));
  await expect(page.locator('#preview > img')).toHaveCount(1);
  await expect(page.locator('#preview button')).toHaveCount(0);
  await expect(page.locator('#preview .secure-media-stage')).toHaveCount(0);
});

for (const width of [320, 430, 768, 1280]) {
  test(`corrected-invoice dialog uses aligned compact real components at ${width}px`, async ({page}, info) => {
    await page.setViewportSize({width, height:900});
    await mountPortalShell(page, '<div id="portal-screen" data-screen="invoices" data-invoice-view="detail" data-invoice-id="training-invoice"><div id="invoice-detail-page"></div></div>');
    await page.evaluate(() => document.body.classList.add('portal-app', 'workflow-standard'));
    await page.addScriptTag({path:asset('portal_invoices.js')});
    await page.evaluate(async () => {
      PortalMiniAppInvoices.init({state:{capabilities:new Set(['portal.invoice.write','portal.invoice_identity.manage'])},
        tg:{initData:'synthetic-only'}, showToast() {}, apiFetch:async () => ({ok:true, data:{ok:true, invoice:{
          id:'training-invoice', revision:1, status:'matched', invoice_no:'TRAIN-10', customer_name:'Training Invoice Holder', customer_id:'99999992',
          identity:{blocker:'invoice_name_change_required', status_label:'Correction required', discrepancy_codes:['national_id_mismatch'],
            invoice_identity:{name:'Training Invoice Holder', national_id:'99999992'},
            applicant_identity:{name:'Training Applicant', national_id:'99999991'}},
        }, events:[], duplicates:[]}})});
      await PortalMiniAppInvoices.load(1);
    });
    await page.locator('.invoice-name-change-start').click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByRole('heading', {name:'Request corrected invoice'})).toBeVisible();
    const close = await dialog.getByRole('button', {name:'Close', exact:true}).boundingBox();
    const header = await dialog.locator('.sheet-header').boundingBox();
    // Chromium can return 43.99998px while a transform settles.
    expect(close.width).toBeCloseTo(44, 1);
    expect(close.height).toBeCloseTo(44, 1);
    expect(header.x + header.width - close.x - close.width).toBeLessThan(20);
    const panel = await dialog.locator('.sheet-panel').boundingBox();
    expect(panel.height).toBeLessThan(760);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await expect(dialog.locator('.invoice-workflow-context')).toHaveCount(2);
    await page.waitForTimeout(300);
    await page.screenshot({path:info.outputPath(`invoice-correction-${width}.png`)});
  });
}

test('sent-letter download names the file and agreement upload sends the file with attestation', async ({page}) => {
  await mountPortalShell(page, '<div id="portal-screen" data-screen="invoices" data-invoice-view="detail" data-invoice-id="training-invoice"><div id="invoice-detail-page"></div></div>');
  await page.addScriptTag({path:asset('portal_dialogs.js')});
  await page.addScriptTag({path:asset('portal_invoices.js')});
  const source = fs.readFileSync(asset('portal.js'), 'utf8');
  const downloadCode = source.slice(source.indexOf('  function downloadPortalFile('), source.indexOf('  function summaryGrid('));
  await page.addScriptTag({content:`(function () {
    const tg = {downloadFile(values, callback) { window.downloadCalls.push(values); callback(true); }};
    const showToast = message => window.notices.push(message);
    const openPortalLink = () => { throw new Error('Unexpected download fallback'); };
    ${downloadCode}
    window.syntheticDownloadPortalFile = downloadPortalFile;
  })();`});
  await page.evaluate(async () => {
    window.downloadCalls = []; window.uploadCalls = []; window.notices = [];
    PortalMiniAppInvoices.init({state:{capabilities:new Set(['portal.invoice.write','portal.invoice_identity.manage'])},
      tg:{initData:'synthetic-only'}, showToast:message => notices.push(message),
      downloadPortalFile:window.syntheticDownloadPortalFile,
      portalApi:{postForm:async (url,form,tg) => {
        uploadCalls.push({url, filename:form.get('signed_letter').name, confirmed:form.get('confirmed'), initData:tg.initData});
        return {ok:true, data:{ok:true}};
      }}, apiFetch:async (url) => url.endsWith('/download-link/')
        ? {ok:true, data:{ok:true, filename:'Training-name-change.docx', download_url:'https://example.invalid/synthetic-letter/'}}
        : ({ok:true, data:{ok:true, invoice:{
        id:'training-invoice', status:'matched', invoice_no:'TRAIN-10', customer_name:'Training holder',
        identity:{status_label:'Waiting for corrected invoice', discrepancy_codes:['national_id_mismatch'],
          invoice_identity:{name:'Training holder', national_id:'99999992'}, applicant_identity:{name:'Training applicant', national_id:'99999991'},
          name_change:{id:'training-change', batch_id:'training-request', batch_status:'awaiting_replacements',
            status:'awaiting_replacement', original_invoice_id:'training-invoice',
            latest_letter:{id:'training-letter', filename:'Training-name-change.docx', download_url:'/synthetic-letter/', version:1}}},
      }, events:[], duplicates:[]}})});
    await PortalMiniAppInvoices.load(1);
  });
  await page.locator('.invoice-name-change-download').click();
  await expect(page.getByRole('dialog')).toContainText('Training-name-change.docx');
  await page.getByRole('button', {name:'Download', exact:true}).click();
  expect(await page.evaluate(() => downloadCalls[0])).toEqual({url:'https://example.invalid/synthetic-letter/', file_name:'Training-name-change.docx'});
  expect(await page.evaluate(() => notices.some(message => message.includes('Download requested: Training-name-change.docx')))).toBe(true);
  await page.locator('.invoice-name-change-agreement').click();
  await page.locator('#invoice-signed-letter').setInputFiles({name:'Training-agreed.pdf', mimeType:'application/pdf', buffer:Buffer.from('%PDF-synthetic-fixture')});
  await page.locator('input[name="confirmed"]').check();
  await page.getByRole('button', {name:'Save agreement', exact:true}).click();
  await expect.poll(() => page.evaluate(() => uploadCalls.length)).toBe(1);
  expect(await page.evaluate(() => uploadCalls[0])).toEqual({url:'/invoice-name-changes/training-letter/agreement/',
    filename:'Training-agreed.pdf', confirmed:'yes', initData:'synthetic-only'});
});

test('receipt-origin editable batch retains the case search after refresh', async ({page}) => {
  await mountPortalShell(page, `<div id="portal-screen" data-screen="payments" data-payment-batch-id="training-batch">
    <section id="payments-detail"><h2 id="payments-detail-title"></h2><p id="payments-detail-meta"></p><b id="payments-detail-total"></b>
    <div id="payments-current-cases"></div><div id="payments-activity"></div><div id="payments-primary-action"></div>
    <section id="payments-add-panel"><input id="payments-search" type="search"><div id="payments-list"></div>
    <span id="payments-result-count"></span><span id="payments-selected-count"></span><button id="payments-clear-selection">Clear</button>
    <button id="payments-add-selected">Add selected</button></section></section></div>`);
  await page.addScriptTag({path:asset('portal_payments.js')});
  await page.evaluate(async () => {
    PortalMiniAppPayments.init({el:id=>document.getElementById(id), escapeHtml:value=>String(value ?? ''),
      state:{capabilities:new Set(['portal.payment.prepare'])}, showToast() {},
      apiFetch:async url => ({ok:true, data:url.startsWith('/payments/candidates/') ? {ok:true, ready:[], blocked:[], pending_review:[]} : {
        ok:true, batch:{id:'training-batch', receipt_batch_id:'training-delivery', status:'draft', revision:1,
          total_amount:'0', counts:{total:0}, cases:[], held_items:[], activity:[]}}})});
    await PortalMiniAppPayments.load();
  });
  await expect(page.locator('#payments-search')).toBeVisible();
  await page.evaluate(() => PortalMiniAppPayments.load());
  await expect(page.locator('#payments-search')).toBeVisible();
});
