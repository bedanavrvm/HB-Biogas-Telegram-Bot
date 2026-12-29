'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {test, expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');
const asset = name => path.resolve(__dirname, '../static/miniapp', name);
const template = fs.readFileSync(path.resolve(__dirname, '../templates/portal/portal.html'), 'utf8');
const sheet = template.slice(template.indexOf('<div class="sheet-overlay" id="sheet-overlay"'), template.indexOf('<!-- Invoice upload overlay -->'));

// Run the real sheet module, real overlay markup and production CSS cascade.
// Only identity, API replies and evidence bytes are synthetic; no remote calls.
async function mountReview(page, mode = 'final_review') {
  await page.route('http://127.0.0.1:8000/portal/',route=>route.fulfill({contentType:'text/html',body:'<!doctype html><html><body></body></html>'}));
  await page.goto('http://127.0.0.1:8000/portal/');
  await mountPortalShell(page, `<main id="content"><section id="portal-screen" data-history-source="credit"><div id="case360"></div></section>${sheet}</main>`);
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.addScriptTag({path:asset('portal_farmer_sheet.js')});
  await page.evaluate(mode => {
    const el = id => document.getElementById(id);
    const escapeHtml = value => {const node = document.createElement('span'); node.textContent = String(value ?? ''); return node.innerHTML;};
    window.fixtureState = {
      capabilities:new Set(['portal.credit.write','portal.final_review.write','portal.case.read','portal.jbl_media.view','portal.jbl_visit.write','portal.jbl_media.write']),
      metaStatuses:['Visited, Awaiting Credit Analysis','Rescheduled','Rejected by JBL'],
      paymentPackages:{silver:{name:'Silver',instalments:{18:3600}}, premium:{name:'Premium',instalments:{18:4112}}},
      metaCounties:['Training county'],
      jblVisitDraftFields:['jbl-date','jbl-status','jbl-repayment-day','jbl-repayment-tenor'],
      metaDecisions:['Pending','Approved','Rejected','Deferred / On Hold'], metaImabOptions:['Yes','No','Pending'],
      metaFinalDecisions:['Approved','Rejected','Deferred / On Hold'],
      metaPipelineReasons:{rejected:[{value:'r01',label:'Affordability'},{value:'r07',label:'Other reason'}],deferred:[{value:'d01',label:'Customer deciding'},{value:'d12',label:'Other reason'}]},
      voiceInput:{enabled:true,fields:['credit_decision_comment','final_decision_comment']},
    };
    window.fixtureCase = {id:'synthetic-case',customer_name:'Synthetic training customer',county:'Training county',
      workflow_revision:1, credit_decision:'Approved',imab_created:'Yes',customer_no:'90001',
      final_decision:'Approved',repayment_day:12,repayment_day_label:'12th',repayment_tenor_months:24,jbl_media_count:3,
      final_decision_comment:'Customer prefers an afternoon installation.',product_terms:{}};
    window.requests = []; window.toasts = [];
    window.PortalMiniAppFarmerSheet.init({el,state:window.fixtureState,escapeHtml,fmt:value=>value || '-',fmtDate:value=>value || '-',
      openCurrentFarmerSheet:(farmer,mode)=>window.PortalMiniAppFarmerSheet.openFarmerSheet(window.fixtureCase,mode),
      locationText:()=> 'Training county',setButtonLoading:()=>{},onClose:()=>{},
      getCookie:()=>'',portalApi:{postForm:async(url,body)=>{window.requests.push({url,body});return window.visitReply;},
        postJson:async(url,body)=>{window.requests.push({url,body});return window.publicationReply || {ok:true,data:{ok:true}};}},
      apiFetch:async(url,options)=>{window.requests.push({url,body:options?.body}); return {ok:true,data:{ok:true,media:window.testMedia || [], status:'synced'}};},
      showToast:message=>window.toasts.push(message),reloadCurrentQueue:async()=>{},loadDashboard:async()=>{},
    });
    window.PortalMiniAppFarmerSheet.openFarmerSheet(window.fixtureCase, mode);
  },mode);
  await page.evaluate(()=>window.lucide.createIcons());
}

test('officer logs an eligible legacy visit directly', async ({page}, info) => {
  await page.setViewportSize({width:390,height:840});
  await mountReview(page);
  await page.evaluate(()=>{
    fixtureCase.legacy={continuation_confirmed:false,direct_visit_allowed:true};
    fixtureCase.workflow_state='jbl_visit';
    PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'jbl_visit');
  });
  await expect(page.locator('#jbl-comment')).toBeVisible();
  await expect(page.locator('#sheet-form')).not.toContainText('Operations/IT');
  await expect(page.locator('#btn-submit-jbl')).toBeVisible();
  await page.screenshot({path:info.outputPath('direct-visit.png')});
});

test('ambiguous legacy visit prompts for confirmation before collecting fields', async ({page}, info) => {
  await page.setViewportSize({width:390,height:840});
  await mountReview(page);
  await page.addScriptTag({path:asset('portal_legacy.js')});
  await page.evaluate(()=>{
    fixtureCase.legacy={continuation_confirmed:false,row_id:'example',revision:1};
    fixtureCase.workflow_state='jbl_visit';
    PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'jbl_visit');
  });
  await expect(page.locator('#sheet-form')).toContainText('Operations/IT');
  await expect(page.locator('#jbl-date')).toHaveCount(0);
  await page.evaluate(()=>{
    fixtureState.capabilities.add('portal.case.correct');
    window.PortalMiniAppApi={apiFetch:async(url,options)=>{
      fixtureCase.legacy.continuation_confirmed=JSON.parse(options.body).state==='jbl_visit';
      return {ok:true,data:{ok:true}};
    }};
    PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'jbl_visit');
  });
  await expect(page.locator('#legacy-next-state')).toBeVisible();
  await expect(page.locator('#jbl-date')).toHaveCount(0);
  await page.screenshot({path:info.outputPath('legacy-visit.png')});
  await page.selectOption('#legacy-next-state','jbl_visit');
  await page.locator('#sheet-footer button').click();
  await expect(page.locator('#jbl-comment')).toBeVisible();
});

test('visit conflict pauses autosave and keeps subsequent typing', async ({page}) => {
  await mountReview(page);
  const posts=[];
  await page.route('**/jbl-queue/*/draft/',route=>{
    if(route.request().method()==='GET') return route.fulfill({json:{ok:true,draft:posts.length
      ? {revision:3,payload:{values:{'jbl-comment':'Remote'}}} : null}});
    posts.push(route.request().postDataJSON());
    return posts.length===1 ? route.fulfill({status:409,json:{ok:false,details:{conflict:true}}})
      : route.fulfill({json:{ok:true,draft:{revision:4}}});
  });
  await page.addScriptTag({path:asset('utils.js')});
  await page.evaluate(()=>{
    fixtureState.jblVisitDraftFields.push('jbl-comment');
    PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'jbl_visit');
  });
  const note=page.locator('#jbl-comment');
  await note.fill('Initial');
  await expect(page.locator('#jbl-draft-conflict')).toBeVisible();
  await expect(note).toBeFocused();
  await note.fill('Latest');
  await page.waitForTimeout(850);
  expect(posts).toHaveLength(1);
  await page.locator('#jbl-use-local-draft').click();
  await expect.poll(()=>posts.length).toBe(2);
  expect(posts[1].revision).toBe(3);
  expect(posts[1].payload.values['jbl-comment']).toBe('Latest');
  await expect(page.locator('#jbl-draft-conflict')).toBeHidden();
});

async function fillVisitFacts(page) {
  await page.selectOption('#jbl-status','Visited, Awaiting Credit Analysis');
  await page.evaluate(()=>{
    document.getElementById('jbl-date').value='2026-12-09';
    document.getElementById('jbl-date-display').value='09/12/2026';
    document.getElementById('jbl-county').innerHTML='<option value="training" selected>Training county</option>';
    document.getElementById('jbl-sub-county').innerHTML='<option value="training" selected>Training constituency</option>';
    document.getElementById('jbl-village').value='Training village';
    document.getElementById('jbl-location-unavailable').value='Training GPS unavailable';
    window.fixtureState.selectedFarmer.visit_evidence={JBL_VISIT_PHOTO:1};
  });
}

for (const width of [320,360,390,430,768,1280]) for (const theme of ['light','dark']) {
  test(`Final review aligns at ${width}px ${theme}`,async({page},info)=>{
    await page.setViewportSize({width,height:850});
    await mountReview(page);
    if(theme==='dark') await page.evaluate(()=>{
      for(const [key,value] of Object.entries({bg:'#111827',secondary_bg:'#1f2937',text:'#f9fafb',hint:'#cbd5e1',button:'#38bdf8',button_text:'#082f49'})) {
        document.documentElement.style.setProperty(`--tg-theme-${key.replaceAll('_','-')}-color`,value);
      }
    });
    await page.locator('#final-repayment-editor summary').click();
    const controls = ['#final-decision','#final-repayment-date','#final-repayment-tenor'];
    const boxes = await Promise.all(controls.map(selector=>page.locator(selector).boundingBox()));
    for(const box of boxes) {expect(box.height).toBeGreaterThanOrEqual(40); expect(Math.abs(box.height-boxes[0].height)).toBeLessThan(2);}
    expect(Math.abs(boxes[1].y-boxes[2].y)).toBeLessThan(2);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await expect(page.locator('#sheet-form')).not.toContainText('Day of the month');
    await page.locator('#final-ready-comment').click();
    await expect(page.locator('#final-comment')).toHaveValue('READY FOR INSTALLATION & PAYMENT\nCustomer prefers an afternoon installation.');
    await expect(page.locator('#final-ready-comment')).toBeDisabled();
    await page.locator('#final-decision').selectOption('Deferred / On Hold');
    await expect(page.locator('#final-ready-comment')).toBeHidden();
    await page.locator('#final-reason-code').selectOption('d01');
    await expect(page.locator('#final-comment')).not.toHaveAttribute('required');
    await page.locator('#final-decision').selectOption('Approved');
    await page.screenshot({path:info.outputPath(`final-review-${width}-${theme}.png`),animations:'disabled'});
  });
}

test('Negative credit hides IMAB, preserves existing identity, and requires only Other comment',async({page})=>{
  await mountReview(page,'credit');
  await page.locator('#credit-decision').selectOption('Deferred / On Hold');
  await expect(page.locator('#credit-imab-row')).toBeHidden();
  await expect(page.locator('#credit-customer-number-row')).toBeHidden();
  await page.locator('#credit-reason-code').selectOption('d01');
  await expect(page.locator('#credit-decision-comment')).not.toHaveAttribute('required');
  await page.locator('#credit-reason-code').selectOption('d12');
  await expect(page.locator('#credit-decision-comment')).toHaveAttribute('required','');
  await expect(page.getByRole('button',{name:'Dictate comment'})).toBeVisible();
  await page.locator('#credit-decision-comment').fill('Synthetic temporary issue');
  await page.locator('#credit-decision').selectOption('Approved');
  await expect(page.locator('#credit-customer-no')).toHaveValue('90001');
  await page.locator('#credit-decision').selectOption('Rejected');
  await page.locator('#credit-reason-code').selectOption('r01');
  await page.locator('#btn-submit-credit').click();
  const body = await page.evaluate(()=>JSON.parse(window.requests.find(request=>request.url==='/credit-queue/synthetic-case/').body));
  expect(body.decision).toBe('Rejected'); expect(body).not.toHaveProperty('imab_created'); expect(body).not.toHaveProperty('customer_no');
});

test('Pending visit preview and Sheet progress update in place', async ({page}) => {
  await page.setViewportSize({width:360,height:720});
  await mountReview(page);
  await page.evaluate(() => {
    window.PortalMiniAppFarmerSheet.closeSheet();
    window.testMedia = [{id:'visit', name:'Visit', category:'LAF', preview_url:'/synthetic',
      upload_status:'running', size:100, published_bytes:45}];
    window.PortalMiniAppFarmerSheet.renderCase360({farmer_id:'case',case_reference:'JBL-42',
      sheet_status:'pending', sections:{identity:{customer_name:'TRAINING'}},
      documents:{farmer_id:'case',visit_media_count:1}});
  });
  await expect(page.getByText('Sheet pending')).toBeVisible();
  await page.locator('[data-case360-tab="documents"]').click();
  await expect(page.getByText('45% · Drive pending')).toBeVisible();
  await expect(page.locator('.case360-document-preview')).toBeVisible();
  await expect(page.locator('.case360-document-open')).toHaveCount(0);
  await page.evaluate(() => Object.assign(window.testMedia[0], {upload_status:'synced',open_url:'/external'}));
  await expect(page.getByText('Sheet synced')).toBeVisible({timeout:8000});
  await expect(page.locator('.case360-document-open')).toBeVisible({timeout:8000});
  await expect(page.getByText('45% · Drive pending')).toHaveCount(0);
});

test('Returned credit case keeps its current reason visible and previous comments folded',async({page},info)=>{
  await page.setViewportSize({width:320,height:740});
  await mountReview(page,'credit');
  await page.evaluate(()=>window.PortalMiniAppFarmerSheet.openFarmerSheet({...window.fixtureCase,
    customer_name:'TRAINING FARMER WITH A LONG NAME', branch:'Training branch', case_reference:'JBL-9999',
    current_pipeline_state:'Awaiting Credit Analysis',payment_terms:{package:{name:'BIOGAS SILVER'}},
    return_reason:'Recheck <income> evidence',jbl_visit_comment:'Site review completed'},'credit'));
  await expect(page.locator('#sheet-header-status svg.portal-wait')).toBeVisible();
  await expect(page.locator('#sheet-info')).toContainText('BIOGAS SILVER');
  await expect(page.locator('.portal-return')).toContainText('Recheck <income> evidence');
  await expect(page.getByText('Site review completed')).toBeHidden();
  await page.screenshot({path:info.outputPath('returned-credit.png'),animations:'disabled'});
  await page.getByText('JBL visit comment',{exact:true}).click();
  await expect(page.getByText('Site review completed')).toBeVisible();
  expect(await page.locator('.sheet-body').first().evaluate(node=>node.scrollWidth-node.clientWidth)).toBeLessThanOrEqual(1);
});

test('Gallery navigates, retries a failed document, and returns to the unchanged review',async({page},info)=>{
  await page.setViewportSize({width:390,height:850});
  await mountReview(page);
  await page.locator('#final-comment').fill('Unsaved review text');
  await page.locator('#final-comment').focus();
  await page.evaluate(()=>{
    window.evidenceCalls = []; let failed = false;
    window.fetch = async(url,options)=>{
      window.evidenceCalls.push({url,hasSignal:!!options.signal});
      if(url==='/synthetic/id' && !failed) {failed=true; return {ok:false,json:async()=>({message:'Synthetic interrupted download'})};}
      const image = new Blob(['<svg xmlns="http://www.w3.org/2000/svg" width="280" height="300"><rect width="280" height="300" fill="#dfeef7"/><text x="40" y="150">Training evidence</text></svg>'],{type:'image/svg+xml'});
      return {ok:true,blob:async()=>image};
    };
    window.gallery = [{preview_url:'/synthetic/photo',name:'Visit photo',mime_type:'image/svg+xml'},
      {preview_url:'/synthetic/id',name:'Client ID',mime_type:'image/svg+xml'},
      {preview_url:'/synthetic/laf',name:'LAF',mime_type:'image/svg+xml'}];
    window.PortalMiniAppFarmerSheet.openDocumentPreview(window.gallery[0],window.gallery);
  });
  await expect(page.locator('#media-viewer-content img')).toBeVisible();
  await expect(page.locator('.secure-media-controls .portal-gallery-position')).toHaveCount(1);
  await expect(page.locator('.portal-gallery-position')).toContainText('Document 1 / 3');
  await expect(page.locator('#media-viewer-content [role=toolbar]')).toHaveCount(1);
  await expect(page.getByRole('button',{name:'Previous page'})).toBeDisabled();
  await page.getByRole('button',{name:'Next page'}).click();
  await expect(page.locator('#media-viewer-content')).toContainText('Synthetic interrupted download');
  await page.getByRole('button',{name:'Retry',exact:true}).click();
  await expect(page.locator('#media-viewer-content img')).toBeVisible();
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('.portal-gallery-position')).toContainText('3 / 3');
  await expect(page.getByRole('button',{name:'Next page'})).toBeDisabled();
  expect((await page.getByRole('button',{name:'Next page'}).boundingBox()).width).toBeCloseTo(44,1);
  await page.locator('#media-viewer-content img').dispatchEvent('pointerdown',{clientX:100,clientY:100});
  await page.locator('#media-viewer-content img').dispatchEvent('pointerup',{clientX:220,clientY:100});
  await expect(page.locator('.portal-gallery-position')).toContainText('2 / 3');
  await expect(page.locator('#media-viewer-content img')).toBeVisible();
  await page.locator('#media-viewer-content img').dispatchEvent('pointerdown',{clientX:220,clientY:100});
  await page.locator('#media-viewer-content img').dispatchEvent('pointerup',{clientX:100,clientY:100});
  await expect(page.locator('.portal-gallery-position')).toContainText('3 / 3');
  await expect(page.locator('#media-viewer-overlay')).toHaveCSS('opacity','1');
  await expect(page.locator('.media-viewer-panel')).toHaveCSS('background-color','rgb(255, 255, 255)');
  await page.screenshot({path:info.outputPath('gallery.png'),animations:'disabled'});
  await page.keyboard.press('Escape');
  await expect(page.locator('#media-viewer-overlay')).not.toHaveClass(/open/);
  await expect(page.locator('#sheet-overlay')).toHaveClass(/open/);
  await expect(page.locator('#final-comment')).toBeFocused();
  await expect(page.locator('#final-comment')).toHaveValue('Unsaved review text');
  expect(await page.evaluate(()=>window.evidenceCalls.map(call=>call.url))).toEqual(['/synthetic/photo','/synthetic/id','/synthetic/id','/synthetic/laf','/synthetic/id','/synthetic/laf']);
  expect(await page.evaluate(()=>window.evidenceCalls.every(call=>call.hasSignal))).toBe(true);
});

test('Case History keeps loan-cycle order for every entry source',async({page})=>{
  await mountReview(page);
  const order = ['identity','intake','jbl_visit','credit','final_review','order','invoice','homebiogas'];
  for(const source of ['jbl','my_visits','credit','final','all']) {
    await page.evaluate(({source,order})=>{
      document.getElementById('portal-screen').dataset.historySource=source;
      const sections = Object.fromEntries([...order].reverse().map(key=>[key,{}]));
      window.PortalMiniAppFarmerSheet.renderCase360({sections});
    },{source,order});
    expect(await page.locator('[data-case-section]').evaluateAll(nodes=>nodes.map(node=>node.dataset.caseSection))).toEqual(order);
    const selected = {jbl:'jbl_visit',my_visits:'jbl_visit',credit:'credit',final:'final_review'}[source];
    if(selected) await expect(page.locator(`[data-case-section="${selected}"]`)).toHaveAttribute('open','');
  }
});

for(const shared of [false,true]) test(`GPS recapture clears only location feedback (${shared?'shared':'fallback'})`,async({page})=>{
  await mountReview(page,'jbl_visit');
  if(shared) await page.addScriptTag({path:asset('utils.js')});
  await fillVisitFacts(page);
  await page.evaluate(()=>{
    document.getElementById('jbl-location-unavailable').value='';
    Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success,failure){
      failure({code:2,POSITION_UNAVAILABLE:2});
    }}});
  });
  await page.locator('#btn-gps').click();
  await expect(page.locator('#gps-coords')).toHaveText('Location unavailable');
  await page.locator('#btn-submit-jbl').click();
  const gps=page.locator('[data-jbl-field="capture_location"]');
  await expect(gps).toContainText('Capture GPS or explain');
  const laf=page.locator('.jbl-document-upload[data-media-category="LAF"]');
  await expect(laf).toContainText(/Capture|Upload/);
  await page.evaluate(()=>{navigator.geolocation.getCurrentPosition=success=>success({coords:{latitude:-0.4,longitude:36.9}});});
  await page.locator('#btn-gps').click();
  await expect(page.locator('#gps-coords')).toHaveText('-0.400000, 36.900000');
  await expect(gps).not.toContainText('Capture GPS or explain');
  await expect(gps.locator('[aria-invalid="true"]')).toHaveCount(0);
  await expect(page.locator('#btn-gps')).not.toHaveAttribute('aria-describedby',/error/);
  await expect(page.locator('#jbl-location-unavailable-wrap')).toBeHidden();
  await expect(laf.locator('.miniapp-field-error,.jbl-field-error').filter({hasText:/Capture|Upload/}).first()).toBeVisible();
  await expect(page.locator('#jbl-village')).toHaveValue('Training village');
});

for(const width of [320,390,1280]) for(const theme of ['light','dark']) test(`Compact Case History ${width} ${theme}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});
  await mountReview(page);
  await page.evaluate(theme=>{
    window.PortalMiniAppFarmerSheet.closeSheet();
    document.documentElement.dataset.miniappColorScheme=theme;
    const colors=theme==='dark' ? {bg_color:'#17171e',secondary_bg_color:'#20202c',text_color:'#ffffff',hint_color:'#a8a8b3',button_color:'#63a7eb',button_text_color:'#10131a',link_color:'#63a7eb'} : {bg_color:'#f8fafc',secondary_bg_color:'#ffffff',text_color:'#0f172a',hint_color:'#475569',button_color:'#0284c7',button_text_color:'#ffffff',link_color:'#0284c7'};
    for(const [key,value] of Object.entries(colors)) document.documentElement.style.setProperty('--tg-theme-'+key.replaceAll('_','-'),value);
    document.getElementById('portal-screen').insertAdjacentHTML('afterbegin', '<header class="case-history-page-header"><a class="case-history-back" href="/portal/" aria-label="Back to Portal"><i data-lucide="arrow-left"></i></a><div><h1>Complete Case History</h1><p class="meta">Record, workflow timeline, TAT &amp; documents</p></div></header>');
    window.historyFixture={farmer_id:'synthetic-case',case_reference:'JBL-42',workflow_state:'jbl_visit',current_pipeline_state:'Awaiting JBL Visit',can_correct:true,can_resync:true,
      sections:{identity:{customer_name:'Synthetic training customer',national_id:'TEST-ID',primary_phone:'0000000000'},intake:{branch:'Training'},final_review:{repayment_day:21,repayment_day_label:'21st'}},
      tat:{stages:[{label:'Intake',stage_state:'completed'},{label:'JBL Visit',stage_state:'in_progress'},{label:'Credit Analysis',stage_state:'not_started'},{label:'Head of Rural Review',stage_state:'not_started'}]},correction:{fields:[]}};
    window.PortalMiniAppFarmerSheet.renderCase360(window.historyFixture);
  },theme);
  await expect(page.locator('.case360-workflow-heading')).toHaveText('Workflow2 / 4 · JBL Visit');
  await expect(page.getByRole('progressbar')).toHaveAttribute('aria-valuenow','1');
  await expect(page.locator('.case360-flow [aria-current="step"]')).toContainText('JBL Visit');
  const sync=page.getByRole('button',{name:'Re-sync to Sheet',exact:true});
  await expect(sync).toHaveText('');await expect(sync.locator('svg')).toBeVisible();
  expect((await sync.boundingBox()).width).toBe(40);
  await sync.click();
  expect(await page.evaluate(()=>window.requests.at(-1))).toEqual({url:'/publication/attempt/',body:{farmer_id:'synthetic-case',refresh_snapshot:true}});
  await expect.poll(()=>page.evaluate(()=>window.toasts.at(-1))).toBe('Sheet refresh queued.');
  await page.evaluate(()=>window.publicationReply={ok:false,data:{error:'Synthetic refresh unavailable'}});
  await sync.click();
  await expect.poll(()=>page.evaluate(()=>window.toasts.at(-1))).toBe('Synthetic refresh unavailable');
  await expect(sync).toBeEnabled();
  await expect(page.locator('.case360-bio a')).toHaveAttribute('href','tel:0000000000');
  await expect(page.getByRole('button',{name:'Edit case fields',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Edit case fields',exact:true}).click();
  await expect(page.locator('.case360-correction-form')).toBeVisible();
  await expect(page.locator('.case360-edit-toggle')).toHaveText('View');
  await expect(page.locator('.case360-edit-toggle')).toHaveAttribute('aria-label','Return to view mode');
  await page.locator('.case360-edit-toggle').click();
  await expect(page.locator('.case360-correction-form')).toBeHidden();
  await page.locator('[data-case-section="final_review"] summary').click();
  await expect(page.locator('[data-case-section="final_review"]')).toContainText('21st');
  await expect(page.locator('[data-case-section="final_review"]')).not.toContainText('Repayment Day Label');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath(`case-history-${width}-${theme}.png`),animations:'disabled'});
  await page.evaluate(()=>{window.historyFixture.can_correct=false;window.historyFixture.can_resync=false;window.PortalMiniAppFarmerSheet.renderCase360(window.historyFixture);});
  await expect(page.getByRole('button',{name:'Re-sync to Sheet',exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Edit case fields',exact:true})).toHaveCount(0);
});

test('Server-rendered PDF previews keep gallery controls inside the mobile viewport',async({page},info)=>{
  await page.setViewportSize({width:320,height:650});
  await mountReview(page);
  await page.evaluate(()=>{
    window.fetch = async()=>({ok:true,blob:async()=>new Blob([
      '<!doctype html><html><body><figure><img alt="Page 1" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII="></figure><figure><img alt="Page 2" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII="></figure></body></html>'
    ],{type:'text/html'})});
    const documents = [{preview_url:'/synthetic/pdf-1',name:'Synthetic LAF',mime_type:'application/pdf'},
      {preview_url:'/synthetic/pdf-2',name:'Synthetic ID',mime_type:'application/pdf'}];
    window.PortalMiniAppFarmerSheet.openDocumentPreview(documents[0],documents);
  });
  await expect(page.locator('#media-viewer-content img')).toBeVisible();
  await expect(page.locator('#media-viewer-content iframe')).toHaveCount(0);
  await expect(page.locator('.secure-media-page-count')).toHaveText('Page 1 / 2');
  await page.getByRole('button',{name:'Next page',exact:true}).click();
  await expect(page.locator('.secure-media-page-count')).toHaveText('Page 2 / 2');
  await expect(page.getByRole('button',{name:'Next page',exact:true})).toBeEnabled();
  await expect(page.locator('.portal-gallery-position')).toContainText('Document 1 / 2');
  await expect(page.getByRole('button',{name:'Next page'})).toBeInViewport({ratio:1});
  await page.getByRole('button',{name:'Next page'}).click();
  await expect(page.locator('.portal-gallery-position')).toContainText('2 / 2');
  const stage=page.locator('#media-viewer-content .secure-media-stage');
  await stage.dispatchEvent('pointerdown',{pointerId:21,clientX:100,clientY:200});
  await stage.dispatchEvent('pointerup',{pointerId:21,clientX:230,clientY:200});
  await expect(page.locator('.portal-gallery-position')).toHaveText('Document 1 / 2');
  await expect(page.locator('.secure-media-page-count')).toHaveText('Page 2 / 2');
  await stage.dispatchEvent('pointerdown',{pointerId:22,clientX:230,clientY:200});
  await stage.dispatchEvent('pointerup',{pointerId:22,clientX:100,clientY:200});
  await expect(page.locator('.portal-gallery-position')).toHaveText('Document 2 / 2');
  await expect(page.locator('.secure-media-page-count')).toHaveText('Page 1 / 2');
  await stage.dispatchEvent('pointerdown',{pointerId:23,clientX:230,clientY:200});
  await stage.dispatchEvent('pointerup',{pointerId:23,clientX:100,clientY:200});
  await expect(page.locator('.secure-media-page-count')).toHaveText('Page 2 / 2');
  await expect(page.getByRole('button',{name:'Next page',exact:true})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Previous page'})).toBeInViewport({ratio:1});
  await expect(page.locator('#media-viewer-close')).toBeInViewport({ratio:1});
  await page.screenshot({path:info.outputPath('pdf-gallery-320.png'),animations:'disabled'});
  await page.setViewportSize({width:1280,height:850});
  const zoomOut=await page.getByRole('button',{name:'Zoom out',exact:true}).boundingBox();
  const fit=await page.getByRole('button',{name:'Reset zoom',exact:true}).boundingBox();
  expect(fit.x-zoomOut.x-zoomOut.width).toBeLessThanOrEqual(8);
  const toolbar=page.locator('#media-viewer-content [role="toolbar"]');
  await expect(toolbar).toHaveCount(1);
  const previous=await page.getByRole('button',{name:'Previous page',exact:true}).boundingBox();
  const next=await page.getByRole('button',{name:'Next page',exact:true}).boundingBox();
  const bar=await toolbar.boundingBox();
  expect(previous.x-bar.x).toBeLessThanOrEqual(7);
  expect(bar.x+bar.width-next.x-next.width).toBeLessThanOrEqual(7);
});

test('Rejected cases stay inspectable without offering stale deferred stage actions',async({page})=>{
  await mountReview(page);
  await page.evaluate(()=>window.PortalMiniAppFarmerSheet.openFarmerSheet({...window.fixtureCase,
    workflow_state:'rejected',deferred_stage:'credit',credit_decision:'Rejected',
    decision_context:{comment:'Synthetic rejected reason',stage_label:'Credit analysis'}},'deferred'));
  await expect(page.locator('#sheet-header-status')).toHaveText('Rejected');
  await expect(page.locator('#sheet-form')).toContainText('Rejected — Credit analysis');
  await expect(page.locator('#sheet-form')).toContainText('Synthetic rejected reason');
  await expect(page.locator('#sheet-form')).not.toContainText('Review due');
  await expect(page.locator('#sheet-footer button')).toHaveCount(0);
});

test('Late media is aborted and cannot replace the newer selection; Telegram Back closes preview only',async({page})=>{
  await mountReview(page);
  await page.evaluate(()=>{
    window.Telegram={WebApp:{onEvent(){},BackButton:{onClick(fn){window.telegramBack=fn;},offClick(){},show(){},hide(){}}}};
    window.abortSeen=false;
    window.fetch=async(url,options)=> {
      if(url==='/synthetic/slow') return new Promise(resolve=>{
        options.signal.addEventListener('abort',()=>{window.abortSeen=true;});
        window.finishSlow=()=>resolve({ok:true,blob:async()=>new Blob(['old'],{type:'text/plain'})});
      });
      return {ok:true,blob:async()=>new Blob(['new'],{type:'text/plain'})};
    };
    window.gallery=[{preview_url:'/synthetic/slow',name:'Old file'},{preview_url:'/synthetic/new',name:'New file'}];
    window.PortalMiniAppFarmerSheet.openDocumentPreview(window.gallery[0],window.gallery);
  });
  await page.addScriptTag({path:asset('miniapp-nav.js')});
  await page.getByRole('button',{name:'Next page'}).click();
  await expect(page.locator('#media-viewer-content iframe')).toHaveAttribute('title','New file');
  await page.evaluate(()=>window.finishSlow());
  await expect(page.locator('#media-viewer-content iframe')).toHaveAttribute('title','New file');
  expect(await page.evaluate(()=>window.abortSeen)).toBe(true);
  await page.evaluate(()=>window.telegramBack());
  await expect(page.locator('#media-viewer-overlay')).not.toHaveClass(/open/);
  await expect(page.locator('#sheet-overlay')).toHaveClass(/open/);
});

test('Review maps use labelled street detail and retain user zoom on refresh',async({page})=>{
  await mountReview(page,'credit');
  await page.evaluate(()=>{
    window.mapViews=[]; window.mapSizes=0; window.tileUrls=[];
    class TileLayer {addTo(){return this;} on(){return this;} setUrl(url){window.tileUrls.push(url);return this;} redraw(){return this;}}
    window.L={TileLayer,divIcon:()=>({}),map:()=>({
      setView(coords,zoom){window.mapViews.push({coords,zoom});return this;},
      eachLayer(fn){fn(new TileLayer());},invalidateSize(){window.mapSizes++;},remove(){},
    }),tileLayer:url=>{window.tileUrls.push(url);return new TileLayer();},
    marker:()=>({addTo(){return this;},bindPopup(){return this;},setLatLng(){return this;}})};
    window.fixtureState.cartoBasemaps={enabled:true,light_url:'/synthetic/labelled-tiles',dark_url:'/synthetic/overview-tiles'};
    window.PortalMiniAppFarmerSheet.openFarmerSheet({...window.fixtureCase,latitude:-0.25,longitude:36.1},'credit');
  });
  await expect.poll(()=>page.evaluate(()=>window.mapViews.length)).toBe(1);
  await page.locator('#sheet-map-refresh').click();
  expect(await page.evaluate(()=>window.mapViews)).toEqual([{coords:[-0.25,36.1],zoom:18}]);
  expect(await page.evaluate(()=>window.tileUrls.every(url=>url==='/synthetic/labelled-tiles'))).toBe(true);
  await expect.poll(()=>page.evaluate(()=>window.mapSizes)).toBeGreaterThan(0);
});

test('Home shows compact first-load progress and retains work through a failed refresh',async({page},info)=>{
  await page.setViewportSize({width:320,height:850});
  const home = template.slice(template.indexOf('<section id="page-dashboard"'),template.indexOf('<div id="dashboard-legacy"'));
  await mountPortalShell(page, `<main id="content"><div id="portal-screen" data-screen="dashboard">${home}</section></div></main>`);
  const source = fs.readFileSync(asset('portal.js'),'utf8');
  const loader = source.slice(source.indexOf('  async function loadDashboard('),source.indexOf('  function renderPortalHome()'));
  await page.addScriptTag({content:`
    const el = id => document.getElementById(id);
    const state = {}; let dashboardLoading = false; let dashboardLoadVersion = 0;
    const isCurrentScreen = screen => screen === 'dashboard';
    const utils = {}; const escapeHtml = value => {const node = document.createElement('span');node.textContent = value;return node.innerHTML;};
    const markPortalFresh = () => {}; const renderPortalNotifications = () => {};
    const canManagePortalWorkspace = () => false;
    const fetchDashboardPayload = () => new Promise(resolve => window.finishHomeRequest = resolve);
    const renderPortalHome = () => {
      el('portal-home-actions').hidden = false;
      el('portal-home-actions-list').textContent = 'Synthetic customer: log visit';
    };
    ${loader}
    window.refreshHome = loadDashboard;
    window.refreshHome();
  `});
  await expect(page.locator('#dash-loading .spinner-inline')).toBeVisible();
  await expect(page.locator('#dash-loading')).toHaveAttribute('aria-busy','true');
  const heading = await page.locator('.dashboard-intro').boundingBox();
  const refresh = await page.locator('#dashboard-refresh').boundingBox();
  expect(refresh.y).toBeLessThan(heading.y+15);
  expect(refresh.x+refresh.width).toBeCloseTo(heading.x+heading.width,1);
  const rows = await page.locator('.dashboard-skeletons span').evaluateAll(nodes=>nodes.map(node=>({x:node.getBoundingClientRect().x,y:node.getBoundingClientRect().y,height:node.getBoundingClientRect().height})));
  expect(rows).toHaveLength(3);
  expect(new Set(rows.map(row=>row.x)).size).toBe(1);
  expect(rows[1].y).toBeGreaterThan(rows[0].y+rows[0].height);
  await page.screenshot({path:info.outputPath('home-loading-320.png'),animations:'disabled'});
  await page.evaluate(()=>window.finishHomeRequest({ok:true,data:{calculated_at:'2026-10-06T08:00:00+03:00'}}));
  await expect(page.locator('#portal-home-actions')).toBeVisible();
  await page.evaluate(()=>{window.refreshHome();});
  await expect(page.locator('#portal-home-actions-list')).toHaveText('Synthetic customer: log visit');
  await expect(page.locator('.dashboard-skeletons')).toHaveCount(0);
  await expect(page.locator('#dashboard-refresh')).toBeDisabled();
  await page.evaluate(()=>window.finishHomeRequest({ok:false,status:503,data:{message:'Synthetic connection failure'}}));
  await expect(page.getByRole('button',{name:'Retry',exact:true})).toBeVisible();
  await expect(page.locator('#portal-home-actions')).toBeVisible();
  await expect(page.locator('#dashboard-refresh')).toBeEnabled();
});

test('Camera uses one document target and an accessible icon-only capture control',async({page})=>{
  await mountReview(page);
  const source = fs.readFileSync(asset('portal_farmer_sheet.js'),'utf8');
  const captureState = source.slice(source.indexOf('  function updateJblCameraCaptureState()'),source.indexOf('  function setJblCameraTarget('));
  await page.addScriptTag({content:`
    const el = id => document.getElementById(id); const state = () => ({});
    const jblDocumentSlots = {CLIENT_ID:2,LAF:2};
    const jblDocumentLabels = {CLIENT_ID:['Front','Back'],LAF:['Page 1','Page 2']};
    const jblMediaSelections = {CLIENT_ID:[],LAF:[],JBL_VISIT_PHOTO:[]};
    let jblCameraCategory = 'CLIENT_ID', jblCameraSide = 0, jblCameraReplaceId = '', jblCameraStream = null;
    ${captureState}
    el('jbl-camera-overlay').classList.add('open');
    updateJblCameraCaptureState();
    window.testRetake = () => {jblCameraReplaceId='synthetic-photo'; updateJblCameraCaptureState();};
  `});
  await expect(page.locator('#jbl-live-camera-title')).toHaveText('Client ID — Front');
  await expect(page.locator('#jbl-camera-capture-state')).toBeEmpty();
  await expect(page.locator('#jbl-camera-shutter')).toHaveAttribute('aria-label','Capture Client ID Front');
  await expect(page.locator('#jbl-camera-shutter')).toHaveText('');
  await expect(page.locator('#jbl-camera-shutter svg')).toBeVisible();
  await page.evaluate(()=>window.testRetake());
  await expect(page.locator('#jbl-camera-shutter')).toHaveAttribute('aria-label','Retake Client ID Front');
  await expect(page.locator('#jbl-camera-capture-state')).toBeEmpty();
});


test('Visit repayment terms follow complete LAF selection and preserve their draft',async({page},info)=>{
  await mountReview(page,'jbl_visit');
  await page.selectOption('#jbl-status','Visited, Awaiting Credit Analysis');
  await expect(page.locator('#jbl-repayment-section')).toBeHidden();
  const laf={name:'synthetic-laf.pdf',mimeType:'application/pdf',buffer:Buffer.alloc(5000,65)};
  await page.setInputFiles('#jbl-laf-media-complete',laf);
  await expect(page.locator('#jbl-repayment-section')).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  await page.locator('#jbl-repayment-section').scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath('repayment-terms-390.png')});
  await expect(page.locator('#jbl-repayment-day')).toHaveAttribute('placeholder','5th or 12th');
  await expect(page.getByLabel('Period (1–24 months)',{exact:false})).toHaveAttribute('max','24');
  await expect(page.locator('#jbl-repayment-section')).not.toHaveClass(/jbl-support-card/);
  await expect(page.locator('#jbl-repayment-day')).toHaveAttribute('required','');
  await page.fill('#jbl-repayment-day','17');await page.fill('#jbl-repayment-tenor','18');
  await page.fill('#jbl-instalment','3700');
  await expect(page.locator('#jbl-package')).toHaveValue('');
  await expect(page.locator('#jbl-match')).toContainText('Silver');
  await page.fill('#jbl-instalment','3600');
  await expect(page.locator('#jbl-package')).toHaveValue('silver');
  await expect(page.locator('#jbl-instalment')).toHaveAttribute('required','');
  await page.check('#jbl-no-instalment');
  await expect(page.locator('#jbl-instalment')).toBeDisabled();
  await page.uncheck('#jbl-no-instalment');
  await page.locator('#jbl-laf-media-previews .jbl-media-remove').click();
  await expect(page.locator('#jbl-repayment-section')).toBeHidden();
  await expect(page.locator('#jbl-repayment-day')).toHaveValue('17');
  await page.setInputFiles('#jbl-laf-media-complete',laf);
  await expect(page.locator('#jbl-repayment-tenor')).toHaveValue('18');
  await page.selectOption('#jbl-status','Rescheduled');
  await expect(page.locator('#jbl-next-visit-date-display')).toBeVisible();
  await expect(page.locator('#jbl-next-visit-date-display')).toHaveAttribute('required','');
  await expect(page.locator('#jbl-outcome-help')).toBeHidden();
  await expect(page.locator('#jbl-evidence-details > .jbl-support-card')).toBeVisible();
  await expect(page.locator('#jbl-evidence-details summary')).toHaveCount(0);
  await expect(page.locator('#jbl-repayment-day')).toBeDisabled();
  await expect(page.locator('#jbl-repayment-day')).not.toHaveAttribute('required');
  await page.selectOption('#jbl-status','Visited, Awaiting Credit Analysis');
  await expect(page.locator('#jbl-repayment-day')).toBeEnabled();
  await expect(page.locator('#jbl-repayment-day')).toHaveValue('17');
});

for (const accessible of [false,true]) test(`Missing visit documents focus visible upload cards (${accessible?'shared':'fallback'} errors)`,async({page},info)=>{
  await mountReview(page,'jbl_visit');
  if(accessible)await page.addScriptTag({path:asset('utils.js')});
  await fillVisitFacts(page);
  await page.locator('#btn-submit-jbl').click();
  for(const category of ['CLIENT_ID','LAF']) {
    const card=page.locator(`.jbl-document-upload[data-media-category="${category}"]`);
    await expect(card.locator('.miniapp-field-error,.jbl-field-error').filter({hasText:/Capture|Upload/}).first()).toBeVisible();
  }
  await expect.poll(()=>page.evaluate(()=>window.toasts.join(' '))).toMatch(/Visit not saved/);
  await expect(page.getByRole('button',{name:'Upload Client ID document',exact:true})).toBeFocused();
  await expect(page.locator('#jbl-repayment-section')).toBeHidden();
  await expect(page.locator('#jbl-repayment-upload-hint')).toBeVisible();
  await expect(page.locator('.jbl-media-source-actions .miniapp-field-error')).toHaveCount(0);
  await page.setViewportSize({width:390,height:844});
  await page.getByRole('button',{name:'Upload Client ID document',exact:true}).scrollIntoViewIfNeeded();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
  await page.screenshot({path:info.outputPath('missing-documents.png'),animations:'disabled'});
});

for(const present of ['CLIENT_ID','LAF'])test(`Missing other document remains visible after ${present} upload`,async({page})=>{
  await mountReview(page,'jbl_visit');
  await page.addScriptTag({path:asset('utils.js')});
  await fillVisitFacts(page);
  const input=present==='LAF'?'#jbl-laf-media-complete':'#jbl-id-media-complete';
  await page.setInputFiles(input,{name:'synthetic-document.pdf',mimeType:'application/pdf',buffer:Buffer.alloc(5000,65)});
  await page.locator('#btn-submit-jbl').click();
  const missing=present==='LAF'?'CLIENT_ID':'LAF';
  await expect(page.locator(`[data-media-category="${missing}"] > .miniapp-field-error`)).toBeVisible();
  await expect(page.locator(`[data-media-category="${present}"] > .miniapp-field-error`)).toHaveCount(0);
  await expect(page.locator('#jbl-repayment-section'))[present==='LAF'?'toBeVisible':'toBeHidden']();
});

test('Server document page errors stay visible and retain the visit draft',async({page})=>{
  await mountReview(page,'jbl_visit');
  await page.addScriptTag({path:asset('utils.js')});
  await fillVisitFacts(page);
  for(const input of ['#jbl-laf-media-complete','#jbl-id-media-complete'])
    await page.setInputFiles(input,{name:'synthetic-document.pdf',mimeType:'application/pdf',buffer:Buffer.alloc(5000,65)});
  await page.evaluate(()=>{
    window.visitReply={ok:false,status:400,data:{error:'Missing evidence',field_errors:{client_id_front:'Capture Client ID front.',laf_page_2:'Capture LAF Page 2.'}}};
  });
  await page.check('#jbl-no-instalment');
  await page.locator('#jbl-comment').fill('Retain this draft after rejection');
  await page.locator('#btn-submit-jbl').click();
  for(const category of ['CLIENT_ID','LAF'])await expect(page.locator(`[data-media-category="${category}"] > .miniapp-field-error`)).toBeVisible();
  await expect(page.getByRole('button',{name:'Upload Client ID document',exact:true})).toBeFocused();
  await expect(page.locator('#jbl-comment')).toHaveValue('Retain this draft after rejection');
  await expect(page.locator('#jbl-repayment-tenor')).toHaveValue('24');
  expect(await page.evaluate(()=>window.requests.filter(r=>r.url.includes('/complete-visit/')).length)).toBe(1);
  await expect.poll(()=>page.evaluate(()=>window.toasts.join(' '))).toContain('Visit not saved');
});

test('An existing stored LAF reveals saved repayment terms without another upload',async({page})=>{
  await mountReview(page,'jbl_visit');
  await page.evaluate(()=>{
    fixtureCase.visit_evidence={LAF:1};
    PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'jbl_visit');
  });
  await page.selectOption('#jbl-status','Visited, Awaiting Credit Analysis');
  await expect(page.locator('#jbl-repayment-section')).toBeVisible();
  await expect(page.locator('#jbl-repayment-day')).toHaveValue('12');
  await expect(page.locator('#jbl-repayment-tenor')).toHaveValue('24');
  await expect(page.locator('#jbl-evidence-details #jbl-repayment-section')).toHaveCount(0);
});

test('Final review submits no repayment changes unless correction is opened',async({page})=>{
  await mountReview(page);
  await expect(page.locator('#final-repayment-date')).toBeHidden();
  await expect(page.locator('#final-repayment-date')).toBeDisabled();
  await page.locator('#btn-submit-final').click();
  const body=await page.evaluate(()=>JSON.parse(requests.find(item=>item.url.includes('/final-review-queue/')).body));
  expect(body).not.toHaveProperty('repayment_date');expect(body).not.toHaveProperty('repayment_tenor');
});

test('Final repayment correction values and editor mode survive reopening',async({page})=>{
  await mountReview(page);
  await expect(page.locator('#sheet-form')).not.toContainText('Edit repayment terms');
  await expect(page.locator('#final-repayment-editor summary svg')).toBeVisible();
  await page.locator('#final-repayment-editor summary').click();
  await page.fill('#final-repayment-date','20');await page.fill('#final-repayment-tenor','18');
  await page.locator('#sheet-back').click();
  await page.evaluate(()=>PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'final_review'));
  await expect(page.locator('#final-repayment-editor')).toHaveAttribute('open','');
  await expect(page.locator('#final-repayment-date')).toHaveValue('20');
  await expect(page.locator('#final-repayment-tenor')).toHaveValue('18');
  await page.locator('#btn-submit-final').click();
  const body=await page.evaluate(()=>JSON.parse(requests.find(item=>item.url.includes('/final-review-queue/')).body));
  expect(body.repayment_date).toBe('20');expect(body.repayment_tenor).toBe('18');
});

test('Repayment pencil collapses corrections and excludes them from submission', async ({page}) => {
  await mountReview(page);
  const pencil = page.locator('#final-repayment-editor summary');
  await pencil.click();
  await page.fill('#final-repayment-date','20');
  await pencil.click();
  await expect(page.locator('#final-repayment-date')).toBeHidden();
  await expect(page.locator('#final-repayment-date')).toBeDisabled();
  await page.locator('#btn-submit-final').click();
  const body=await page.evaluate(()=>JSON.parse(requests.find(item=>item.url.includes('/final-review-queue/')).body));
  expect(body).not.toHaveProperty('repayment_date');
});

test('Biogas form action is an icon alongside upload and camera, with the feature gate retained', async ({page}) => {
  await mountReview(page,'jbl_visit');
  await page.addStyleTag({path:path.resolve(__dirname,'../../portal_lafs/static/portal_lafs/form.css')});
  await page.addScriptTag({path:path.resolve(__dirname,'../../portal_lafs/static/portal_lafs/form.js')});
  await page.evaluate(async () => {
    window.lafEnabled = true;
    window.lafCalls = [];
    window.lafVersion = null;
    window.mountLaf = () => PortalLaf.mount({farmer:fixtureCase,mode:'jbl_visit',root:document.getElementById('sheet-form'),
      apiFetch:async (_url,options) => {
        if (options?.method === 'POST') {
          lafCalls.push(JSON.parse(options.body));
          lafVersion = {id:'synthetic-version',revision:1,can_edit:true,schema:{fields:[]},values:{},slots:[],progress:'Draft',archive_status:'Waiting'};
        }
        return {ok:true,data:{ok:true,enabled:lafEnabled,available:true,version:lafVersion,active_source:'upload'}};
      }});
    await mountLaf();
  });
  const actions = page.locator('[data-media-category="LAF"] .jbl-media-source-actions');
  const fill = actions.getByRole('button',{name:'Fill Biogas LAF',exact:true});
  await expect(fill).toBeVisible();
  await expect(fill).toHaveText('');
  await expect(actions.locator('button:visible')).toHaveCount(3);
  await fill.click();
  await expect(page.locator('.portal-laf-dialog')).toBeVisible();
  expect(await page.evaluate(()=>lafCalls[0].action)).toBe('start');
  await page.locator('.portal-laf-dialog [data-close]').click();
  await expect(actions.getByRole('button',{name:'Resume Biogas LAF'})).toBeVisible();
  await page.evaluate(async () => {
    lafEnabled=false;
    document.querySelector('.portal-laf-action').remove();document.querySelector('.portal-laf-panel').remove();
    await mountLaf();
  });
  await expect(page.locator('.portal-laf-action')).toBeHidden();
});

test('Visit dates keep dd/mm/yyyy under a US browser locale and retain ISO transport', async ({browser}) => {
  const context = await browser.newContext({locale:'en-US'});
  const page = await context.newPage();
  try {
    await mountReview(page,'jbl_visit');
    await page.evaluate(()=>{fixtureState.businessDate='2026-11-12';PortalMiniAppFarmerSheet.openFarmerSheet(fixtureCase,'jbl_visit');});
    await page.selectOption('#jbl-status','Rescheduled');
    await expect(page.locator('#jbl-next-visit-date-display')).toHaveAttribute('placeholder','dd/mm/yyyy');
    await page.locator('#jbl-next-visit-date-display').fill('23/11/2026');
    await expect(page.locator('#jbl-next-visit-date')).toHaveValue('2026-11-23');
    await page.locator('#jbl-next-visit-date-display').fill('31/11/2026');
    await expect(page.locator('#jbl-next-visit-date')).toHaveValue('');
    await page.evaluate(()=>{const picker=document.querySelector('#jbl-next-visit-date-picker');picker.value='2026-12-03';picker.dispatchEvent(new Event('change',{bubbles:true}));});
    await expect(page.locator('#jbl-next-visit-date-display')).toHaveValue('03/12/2026');
    await page.selectOption('#jbl-visit-occurred','true');
    await page.locator('#jbl-date-display').fill('04/03/2026');
    await expect(page.locator('#jbl-date')).toHaveValue('2026-03-04');
    await page.locator('#jbl-date-display').fill('04-03-26');
    await expect(page.locator('#jbl-date')).toHaveValue('');
  } finally {await context.close();}
});

test('Portal frozen range compresses in portrait and restores in landscape', async ({page}) => {
  await page.addScriptTag({path:asset('table_layouts.js')});
  await page.addScriptTag({path:asset('vendor-ag-grid-community-36.1.0.min.js')});
  await page.evaluate(() => {
    const grid = document.createElement('div');
    grid.style.cssText='width:100vw;height:250px';
    document.body.append(grid);
    window.agGrid.ModuleRegistry.registerModules([window.agGrid.AllCommunityModule]);
    window.testGrid = window.agGrid.createGrid(grid, {defaultColDef:{minWidth:48},columnDefs:[
      {colId:'row_number',width:52,pinned:'left'}, {field:'first',width:125}, {field:'second',width:180}, {field:'other',width:400}
    ]});
    MiniAppTableLayouts.configure([],{'report.training':{freeze_through:'second'}});
    MiniAppTableLayouts.attach('report.training',testGrid,grid,{compactFrozen:true});
  });
  for (const width of [320,360,390,430,900]) {
    await page.setViewportSize({width,height:800});
    await expect.poll(() => page.evaluate(() => {
      const cols = testGrid.getColumnState().filter(c=>c.pinned==='left');
      const sum = cols.reduce((n,c)=>n+c.width,0);
      return cols.length===3 && sum<=innerWidth/2 && (innerWidth<900 || sum===357);
    })).toBe(true);
  }
});
