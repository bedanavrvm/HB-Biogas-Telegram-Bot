'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {test, expect} = require('playwright/test');
const root = path.resolve(__dirname, '../..');
const asset = name => path.join(root, 'core/static/miniapp', name);

async function openCreate(page, role = 'OFFICER', native = false) {
  const template = fs.readFileSync(path.join(root, 'core/templates/complaint_cases/app.html'), 'utf8')
    .replace('{% include "complaint_cases/lucide_icons.html" %}', fs.readFileSync(path.join(root, 'core/templates/complaint_cases/lucide_icons.html'), 'utf8'))
    .replace("{% static 'miniapp/jawabu-logo.png' %}", `data:image/png;base64,${fs.readFileSync(asset('jawabu-logo.png')).toString('base64')}`)
    .replace('{{ complaint_map|json_script:"complaintMapConfig" }}', '')
    .replace(/{#[\s\S]*?#}/g, '').replace(/{%[^%]+%}/g, '')
    .replace(/<script[^>]*>[\s\S]*?<\/script>/g, '').replace(/<link[^>]*>/g, '');
  await page.setContent(template);
  for (const name of ['components.css', 'base.css', 'complaint_cases.css']) await page.addStyleTag({path: asset(name)});
  await page.addScriptTag({path: asset('utils.js')});
  await page.evaluate(({role,native}) => {
    const webApp = {initData: 'synthetic-layout-only', BackButton: {onClick() {}, show() {}, hide() {}}, onEvent() {}};
    if (native) webApp.MainButton = window.main = {
      setText(text){this.text=text;}, show(){this.visible=true;}, hide(){this.visible=false;},
      onClick(fn){this.click=fn;}, offClick(){this.click=null;},
    };
    webApp.requestWriteAccess = done => { window.requestedDM = true; done(true); };
    window.Telegram = {WebApp: webApp};
    Object.assign(window.MiniAppUtils, {initTelegram: () => webApp, setCloseProtection() {},
      bindCreationDraft(form, hooks) {window.__draftHooks = hooks; return {load() {}, clear() {}};}});
    const locations = {branches: [{code: 'TRAINING', name: 'Training Branch'}], counties: [{code: 'TEST', name: 'Training County'}], sub_counties: [{code: 'TEST-SUB', name: 'Training Constituency'}]};
    const matches = ['Training Client', 'Training Client With Several Names For A Longer Wrapped Result', 'Training Client Two'].map((name, i) => ({key: 'fixture-'+i, reference: 'JBL-TEST-'+i, name,
      national_id: '1234567', primary_phone: '0700000000', branch: i === 1 ? 'Training Branch With A Longer Name' : 'Training',
      location: i === 2 ? '' : 'Training County', matched_on: 'name', conflicts: i === 1 ? ['Different entered ID'] : []}));
    const selection = {fields: {portal_source_key: 'fixture-0', portal_source_label: 'JBL-TEST-0', client_name: 'Training Client', customer_id: '1234567', customer_phone: '0700000000', secondary_phone: '', branch_region: 'TRAINING', county: 'TEST', sub_county: 'TEST-SUB', village: 'Training Village'}, location_options: locations, field_issues: {}, warnings: []};
    window.__selection = selection;
    const routing = role === 'IT' || role === 'MANAGER' ? {edit:role==='IT', manage:false,
      alerts:role==='IT'?{channels:['group'],available:{group:true,dm:true,email:false,whatsapp:true}}:{},  resolution_days:5, teams:[], managers:[{id:'1',name:'TEST MANAGER',scopes:['*']}],
      officers:[{id:'2',name:'TRAINING OFFICER',scopes:['*']},{id:'3',name:'SECOND OFFICER',scopes:['training branch']}]} : null;
    window.ComplaintCasesMiniAppApi = {
      async postJson(url, data) {
        if (url === 'bootstrap/') return {data: {routing, legacy_import_allowed:role==='IT', actor: {name: 'Training Officer', role, capabilities: ['complaint.queue.view', 'complaint.case.create', 'complaint.case.sync.retry']}, counts: {}, table_catalogue:[{key:'complaints',label:'Complaints',numbering:'row',columns:[{id:'row',label:'#'},{id:'case',label:'Complaint'}]}], branches: routing ? ['Training Branch','Second Branch'] : ['Training Branch'], categories: ['Product Issue'], location_options: locations}};
        if (url === 'settings/recovery/') return {items:[]};
        if (url === 'settings/reports/') return {data:{enabled:true,presets:['complaints'],groups:[{id:1}],schedules:[]}};
        if (url === 'cases/training-case/') return {case:{case_id:'training-case',reference_number:'CMP-101',
          customer_name:'TRAINING CLIENT',status:'OPEN',addressed_to:'HB',actions:{}}};
        if (url === 'settings/reminders/' && data.send) window.lastSend = data.client_request_id;
        if (url === 'settings/reminders/') return {counts:data.send?{sent:2}:{ready:2,missing_routing:1,resends:window.lastSend?2:0},
          deliveries:[{channel:'dm',recipient:'TRAINING OFFICER',cases:2}],missing_routes:data.send?[]:[{reference:'CMP-101',case_id:'training-case',branch:'Training Branch',
            reason:'Assign a JBL officer. Set up the branch team'}, {reference:'HB',reason:'Link Telegram for HB staff'}]};
        if (url === 'settings/team/' && data.channels) {
          routing.alerts.channels = data.channels;
          routing.alerts.connect_dm = data.channels.includes('dm');
          routing.alerts.whatsapp = {ending:'5678',consent:false};
          return {routing};
        }
        if (url === 'settings/team/' && 'whatsapp_consent' in data) {
          routing.alerts.whatsapp.consent = data.whatsapp_consent;
          return {routing};
        }
        if (url === 'settings/team/' && data.resolution_days) {
          window.targetRequest = data;
          routing.resolution_days = data.resolution_days;
          return {routing};
        }
        if (url === 'settings/team/') return {routing:{...routing,teams:[data]}};
        if (url === 'customers/suggest/') return {data: data.source_key ? {selection} : {matches}};
        if (url === 'cases/') return {cases: [], pagination: {page: 1, pages: 1, total: 0}};
        return {data: {}};
      },
      async getJson() {return {data: locations};},
    };
  }, {role,native});
  if (role === 'IT') for (const name of ['table_layouts','miniapp_recovery','report_email_settings']) {
    await page.addStyleTag({path:asset(name+'.css')});
    await page.addScriptTag({path:asset(name+'.js')});
  }
  await page.addScriptTag({path: asset('complaint_cases.js')});
  await page.locator('#newCaseBtn').click();
}

test.beforeEach(async ({page}, info) => {
  await page.setViewportSize({width: 390, height: 844});
  await openCreate(page, info.title.includes('HB staff') ? 'HB_STAFF' : info.title.includes('IT settings') ? 'IT' : info.title.includes('Manager intake') ? 'MANAGER' : 'OFFICER', info.title.includes('Telegram action'));
});

for (const width of [320,390,768]) test('IT settings '+width,async ({page},info)=>{
  await page.setViewportSize({width,height:800});
  await page.locator('#complaintSettingsBtn').click();
  const tabs=page.locator('.complaint-settings-nav button:visible');
  await expect(tabs).toHaveCount(5);
  await expect(page.locator('#targetForm input')).toHaveValue('5');
  await page.locator('#targetForm input').fill('7');
  await page.locator('#targetForm button').click();
  expect(await page.evaluate(()=>window.targetRequest)).toMatchObject({previous_days:5,resolution_days:7});
  await expect(page.getByLabel('Telegram group',{exact:true})).toBeChecked();
  await expect(page.locator('#channelChoices input[value=email]')).toBeDisabled();
  await page.locator('#channelChoices input[value=dm]').check();
  await page.locator('#channelChoices input[value=whatsapp]').check();
  await expect(page.locator('#previewReminders')).toBeDisabled();
  await page.locator('#alertChannels button').click();
  await page.locator('#personalAlerts summary').click();
  await page.locator('#connectReminderBot').click();
  expect(await page.evaluate(()=>window.requestedDM)).toBe(true);
  await page.locator('#allowWhatsApp').check();
  await expect(page.locator('#allowWhatsApp')).toBeEnabled();
  await expect(page.locator('#allowWhatsApp')).toBeChecked();
  await page.screenshot({path:info.outputPath('channels.png')});
  await page.locator('#personalAlerts summary').click();
  await page.locator('#branchTeams summary').first().click();
  await page.locator('#branchTeams select').first().selectOption('1');
  await page.locator('#branchTeams input').first().check();
  await page.screenshot({path:info.outputPath('roster.png')});
  await page.getByRole('button',{name:'Save team'}).click();
  await expect(page.locator('#branchTeams summary').first()).toContainText('TEST MANAGER');
  await page.locator('#previewReminders').click();
  await expect(page.locator('#reminderResult')).toContainText('Ready to send: 2 · Missing routing: 1');

  await expect(page.locator('#reminderRoutes p')).toContainText(['TRAINING OFFICER', 'Link Telegram for HB staff']);
  const route = page.locator('#reminderRoutes button');
  await expect(route).toContainText('CMP-101');
  await expect(route).toContainText('Training Branch');
  await expect(route).toContainText('Assign a JBL officer. Set up the branch team');
  await page.screenshot({path:info.outputPath('routing.png')});
  await page.locator('#sendReminders').click();
  await expect(route).toHaveCount(0);
  await expect(page.locator('#reminderResult')).toHaveText('Sent: 2');
  const firstSend = await page.evaluate(()=>window.lastSend);
  await page.locator('#previewReminders').click();
  await expect(page.locator('#reminderResult')).toContainText('Already sent today: 2');
  await page.getByRole('button',{name:'Resend reminders'}).click();
  await expect(page.locator('#reminderResult')).toHaveText('Sent: 2');
  expect(await page.evaluate(()=>window.lastSend)).not.toEqual(firstSend);
  for(const tab of await tabs.all()){
    await tab.click();
    await expect(page.locator('.complaint-settings-sections > section:not([hidden])')).toHaveCount(1);
    const panel = page.locator('#'+await tab.getAttribute('aria-controls'));
    await expect(panel).toBeVisible();
    if (await panel.getAttribute('id') === 'complaintReportEmailSettings') {
      await panel.getByRole('button',{name:'Add report'}).click();
      await expect(panel.locator('input[name="title"]')).toBeVisible();
    }
    if(width===320) await page.screenshot({path:info.outputPath((await tab.innerText())+'.png')});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await page.locator('#complaintSettingsClose').click();
  await expect(page.locator('#createView')).toBeVisible();
  await page.locator('#complaintSettingsBtn').click();
  await page.locator('#teamLink').click();
  await page.locator('#previewReminders').click();
  await route.click();
  await expect(page.locator('#detailView')).toBeVisible();
  await expect(page.locator('#detailView')).toContainText('CMP-101');
});

test('officer settings hide restricted controls',async ({page})=>{
  await page.locator('#complaintSettingsBtn').click();
  await expect(page.locator('.complaint-settings-nav button:visible')).toHaveCount(2);
  await expect(page.locator('#previewReminders')).toBeHidden();
  await expect(page.locator('#alertChannels')).toBeHidden();
  await expect(page.locator('#complaintTableLayouts')).not.toHaveAttribute('hidden','');
});

test('selected PDF evidence renders visible pages without a native PDF plug-in', async ({page}, info) => {
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    window.__pdfPreviewRequests = [];
    window.fetch = async (url, options) => {
      window.__pdfPreviewRequests.push({url, group:options.body.get('group_id'), type:options.body.get('file').type});
      return new Response('<html><body><figure><img alt="Synthetic page 1" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII="></figure></body></html>',{headers:{'Content-Type':'text/html'}});
    };
  });
  await page.locator('#createEvidenceInput').setInputFiles({name:'synthetic.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.4\nsynthetic-preview-fixture')});
  await page.locator('#createSelectedEvidence .view-file').click();
  await expect(page.locator('#mediaViewerContent img')).toBeVisible();
  await expect(page.locator('#mediaViewerContent iframe')).toHaveCount(0);
  expect(await page.evaluate(() => window.__pdfPreviewRequests.map(item=>item.url))).toEqual(['/api/complaints/evidence/local-preview/']);
  for (const width of [320,390,768]) {
    await page.setViewportSize({width,height:844});
    const bounds=await page.locator('#mediaViewerContent .secure-media-stage').boundingBox();
    expect(bounds.height).toBeGreaterThan(150);
    await expect(page.locator('#mediaViewerClose')).toBeInViewport();
    await page.screenshot({path:info.outputPath('selected-pdf-'+width+'.png')});
  }
});

test('saved PDF evidence has a visible raster preview and controls', async ({page}) => {
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    const item={id:'synthetic-pdf-case',case_id:'synthetic-pdf-case',customer_name:'SYNTHETIC CLIENT',status:'OPEN',revision:1,
      sync_status:'not_required',updates:[],evidence:[{id:'synthetic-pdf',name:'Synthetic.pdf',mime_type:'application/pdf',status:'success',preview_url:'/synthetic/published-pdf'}]};
    const original=window.ComplaintCasesMiniAppApi.postJson;
    window.ComplaintCasesMiniAppApi.postJson=async (path,...args)=>path==='cases/'?{cases:[item],pagination:{page:1,pages:1,total:1},start_index:1}:path==='cases/synthetic-pdf-case/'?{case:item}:original(path,...args);
    window.fetch=async()=>new Response('<html><body><figure><img alt="Synthetic saved page" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j7ioAAAAASUVORK5CYII="></figure></body></html>',{headers:{'Content-Type':'text/html'}});
  });
  await page.locator('#createView [data-back]').click();
  await page.locator('#caseList .case-row').click();
  await expect(page.locator('#attachmentCount')).toHaveText('(1)');
  await page.locator('#evidencePanel summary').click();
  await expect(page.locator('#evidenceList button')).toBeHidden();
  await page.locator('#evidencePanel summary').click();
  await page.locator('#evidenceList button').click();
  await expect(page.locator('#mediaViewerContent img')).toBeVisible();
  await expect(page.locator('#mediaViewerContent iframe')).toHaveCount(0);
  expect((await page.locator('#mediaViewerContent .secure-media-stage').boundingBox()).height).toBeGreaterThan(150);
  await expect(page.getByRole('button',{name:'Zoom in',exact:true})).toBeInViewport();
});

test('a newer queue filter cancels the old request without an error banner', async ({page}) => {
  await page.evaluate(() => { window.__fixtureApi = window.ComplaintCasesMiniAppApi; });
  await page.addScriptTag({path:asset('complaint_cases_api.js')});
  await page.evaluate(() => {
    Object.assign(window.__fixtureApi, window.ComplaintCasesMiniAppApi);
    window.__queueReads = [];
    window.MiniAppUtils.fetchJson = async (url, options) => {
      const signal = options.signal;
      window.__queueReads.push({signal, url});
      if (window.__queueReads.length === 1) return new Promise((resolve, reject) => {
        signal.addEventListener('abort', () => reject(new DOMException('Superseded', 'AbortError')));
      });
      return {cases:[],pagination:{page:1,pages:1,total:0}};
    };
  });
  await page.locator('#createView [data-back]').click();
  await expect.poll(() => page.evaluate(() => window.__queueReads.length)).toBe(1);
  await page.locator('[data-status="resolved"]').click();
  await expect(page.locator('#caseList .empty')).toBeVisible();
  expect(await page.evaluate(() => window.__queueReads[0].signal.aborted)).toBe(true);
  await expect(page.locator('#errorBanner')).toBeHidden();
});

test('a failed PDF preview keeps the selected original and shows the error', async ({page}) => {
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.evaluate(() => {
    window.fetch = async () => new Response(JSON.stringify({message:'This PDF could not be previewed safely.'}),
      {status:400,headers:{'Content-Type':'application/json'}});
  });
  await page.locator('#createEvidenceInput').setInputFiles({name:'synthetic.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.4\ninvalid')});
  await page.locator('#createSelectedEvidence .view-file').click();
  await expect(page.locator('.media-viewer-error')).toContainText('This PDF could not be previewed safely.');
  await page.locator('#mediaViewerClose').click();
  await expect(page.locator('#createSelectedEvidence li')).toHaveCount(1);
});

test('Manager intake creation sends originals with the save and retains the next comment draft', async ({page}, info) => {
  await page.evaluate(() => {
    window.__createWrites = [];
    window.pumpCalls = 0;
    const drive = new Promise(resolve => { window.finishDrive = resolve; });
    const post = window.ComplaintCasesMiniAppApi.postJson;
    window.ComplaintCasesMiniAppApi.postJson = async (url, data) => {
      if (url === 'publication/pump/') {
        window.pumpCalls++;
        if (window.pumpCalls === 1) await drive;
        return {processed:1, more:window.pumpCalls === 1};
      }
      if (url === 'cases/CMP-SYNTHETIC/') return {case:{sync_status:'success', evidence:[
        {id:'synthetic-evidence', name:'synthetic.png', status:'success', preview_url:'/preview', drive_link:'https://drive.google.com/file/d/example/view'}]}};
      return post(url,data);
    };
    window.ComplaintCasesMiniAppApi.postForm = async (url, data) => {
      window.__createWrites.push({url, files:data.getAll('evidence').length, officer:data.get('assigned_to_id')});
      return {ok:true, publication_deferred:true, message:'Complaint saved. Publication pending.', case:{
        id:'synthetic-created', case_id:'CMP-SYNTHETIC', customer_name:'SYNTHETIC CLIENT', status:'OPEN',
        revision:1, addressed_to:'HB', sheet_projection_enabled:true, sync_status:'pending',
        actions:{verification_comment:true}, updates:[{action:'created',updated_by:'TEST',evidence:[{id:'synthetic-evidence',name:'synthetic.png'}]}],
        evidence:[{id:'synthetic-evidence',name:'synthetic.png',status:'pending',preview_url:'/preview'}],
      }};
    };
  });
  const form = page.locator('#createCaseForm');
  await form.locator('[name=branch_region]').selectOption({label:'Training Branch'});
  await form.locator('[name=assigned_to_id]').selectOption('3');
  await form.locator('[name=county]').selectOption('TEST');
  await form.locator('[name=sub_county]').selectOption('TEST-SUB');
  await form.locator('[name=village]').fill('Synthetic landmark');
  await form.locator('[name=complaint_category]').selectOption('Product Issue');
  await form.locator('[name=client_name]').fill('Synthetic Client');
  await form.locator('[name=customer_id]').fill('1234567');
  await form.locator('[name=customer_phone]').fill('0700000000');
  await form.locator('[name=complaint_description]').fill('Synthetic problem requiring field feedback.');
  await page.locator('#createEvidenceInput').setInputFiles({name:'synthetic.png',mimeType:'image/png',
    buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZcAAAAASUVORK5CYII=','base64')});
  await page.locator('#createSelectedEvidence .view-file').click();
  const widths = await page.locator('#mediaViewerActions button:visible').evaluateAll(all=>all.map(el=>el.offsetWidth));
  expect(widths).toHaveLength(2);
  expect(widths[0]).toBeGreaterThan(110);
  expect(Math.abs(widths[0]-widths[1])).toBeLessThan(2);
  await page.locator('#mediaViewerClose').click();
  await page.locator('#createSaveBtn').click();
  await expect(page.locator('#detailView')).toBeVisible();
  await page.locator('#commentTab').click();
  await page.locator('#commentForm [name=comment_text]').fill('Keep my verification findings.');
  await expect(page.locator('#evidenceList .file-state')).toHaveAttribute('aria-label','Saved. Upload pending');
  await expect(page.locator('#evidenceList button')).toHaveText('View');
  await page.evaluate(() => window.finishDrive());
  await expect.poll(() => page.evaluate(() => window.pumpCalls), {timeout:2000}).toBe(2);
  await expect(page.locator('#activityList a.history-file')).toHaveAttribute('href','https://drive.google.com/file/d/example/view');
  await expect(page.locator('#evidenceList .file-state')).toHaveCount(0);
  expect(await page.evaluate(() => window.__createWrites)).toEqual([{url:'cases/create/',files:1,officer:'3'}]);
  await expect(page.locator('#commentForm [name=comment_text]')).toHaveValue('Keep my verification findings.');
  await expect(page.locator('body')).not.toContainText('evidence uploaded');
  for (const width of [320, 390, 768]) {
    await page.setViewportSize({width, height:844});
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({path:info.outputPath('saved-pending-' + width + '.png'),fullPage:true});
  }
});

test('customer suggestions align wrapped and short results on mobile', async ({page}, info) => {
  await page.locator('[name=client_name]').fill('Training');
  await expect(page.locator('[data-customer-choice]')).toHaveCount(3);
  for (const width of [320, 390, 768]) {
    await page.setViewportSize({width, height: 844});
    await page.locator('#portalCustomerSuggestions').scrollIntoViewIfNeeded();
    await page.screenshot({path: info.outputPath('suggestions-'+width+'.png')});
    const rows = await page.locator('[data-customer-choice]').evaluateAll(nodes => nodes.map(node => {
      const box = node.getBoundingClientRect();
      return {left: box.left, right: box.right, text: [...node.children].map(child => child.getBoundingClientRect().left)};
    }));
    for (const row of rows) {
      expect(Math.abs(row.left-rows[0].left)).toBeLessThan(1);
      for (const left of row.text) expect(Math.abs(left-row.left-10)).toBeLessThan(1);
    }
  }
});

test('inline clear removes copied biodata, retains complaint details and survives edits and drafts', async ({page}, info) => {
  const errors = []; page.on('pageerror', error => errors.push(error.message));
  await page.locator('[name=complaint_description]').fill('Keep the entered complaint');
  await page.locator('[name=client_name]').fill('Training');
  await page.locator('[data-customer-choice]').first().click();
  const clear = page.getByRole('button', {name: 'Clear Master Data selection', exact: true});
  await expect(clear).toBeVisible();
  await expect(page.getByText('Biodata copied from Master Data. You can edit these fields.', {exact: true})).toHaveCount(0);
  await expect(page.locator('#portalCustomerSuggestions')).toBeHidden();
  const name = page.locator('[name=client_name]');
  const inputBox = await name.boundingBox(), clearBox = await clear.boundingBox();
  expect(Math.abs(inputBox.x+inputBox.width-clearBox.x-clearBox.width)).toBeLessThan(1);
  expect(clearBox.y+clearBox.height).toBeLessThanOrEqual(inputBox.y);
  await name.scrollIntoViewIfNeeded();
  await page.screenshot({path: info.outputPath('selected-mobile.png')});
  await page.emulateMedia({colorScheme: 'dark'});
  await page.screenshot({path: info.outputPath('selected-mobile-dark.png')});
  await clear.click();
  await expect(clear).toBeHidden();
  await expect(page.locator('[name=portal_source_key]')).toHaveValue('');
  for (const field of ['client_name', 'customer_id', 'customer_phone', 'secondary_phone', 'branch_region', 'county', 'sub_county', 'village']) {
    await expect(page.locator(`#createCaseForm [name=${field}]`)).toHaveValue('');
  }
  await expect(page.locator('[name=complaint_description]')).toHaveValue('Keep the entered complaint');
  await name.fill('Training'); await page.locator('[data-customer-choice]').first().click();
  await page.locator('#createCaseForm [name=customer_id]').fill('7654321'); await expect(clear).toBeVisible();
  const draft = await page.evaluate(() => window.__draftHooks.collect());
  expect(draft.master_data_biodata).toBe('1');
  expect(draft.portal_source_key).toBe('');
  await clear.click();
  await expect(page.locator('#createCaseForm [name=customer_id]')).toHaveValue('');
  await page.evaluate(async draft => window.__draftHooks.restore({...draft, complaint_category:'product issue'}), draft);
  await expect(page.locator('#createCaseForm [name=complaint_category]')).toHaveValue('Product Issue');
  await expect(clear).toBeVisible();
  await clear.click();
  await page.evaluate(async () => window.__draftHooks.restore({portal_source_key: 'fixture-0', portal_source_label: 'JBL-TEST-0', branch_region: 'TRAINING', county: 'TEST', sub_county: 'TEST-SUB'}));
  await expect(clear).toBeVisible();
  await expect(page.getByText('Biodata copied from Master Data. You can edit these fields.', {exact: true})).toHaveCount(0);
  await page.locator('#createCaseForm').evaluate(form => form.reset()); await expect(clear).toBeHidden();
  expect(errors).toEqual([]);
});

test('clear preserves complaint evidence and ignores stale biodata and location responses', async ({page}) => {
  await page.locator('[name=client_name]').fill('Training');
  await page.locator('[data-customer-choice]').first().click();
  await page.locator('[name=complaint_description]').fill('Keep this complaint');
  await page.locator('#createCaseForm [name=complaint_category]').selectOption({label: 'Product Issue'});
  await page.evaluate(() => Object.defineProperty(navigator,'geolocation',{configurable:true,value:{getCurrentPosition(success){success({coords:{latitude:-1.234567,longitude:36.123456}});}}}));
  await page.locator('#captureLocationBtn').click();
  const chooser = page.waitForEvent('filechooser');
  await page.locator('[data-files-target=create]').click();
  await (await chooser).setFiles({name:'evidence.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.4 synthetic')});
  await page.evaluate(() => {
    window.ComplaintCasesMiniAppApi.getJson = () => new Promise(resolve => {window.__releaseLocation = resolve;});
  });
  await page.locator('#createCaseForm [name=county]').dispatchEvent('change');
  await page.getByRole('button', {name:'Clear Master Data selection',exact:true}).click();
  await page.evaluate(() => window.__releaseLocation({data:window.__selection.location_options}));
  await expect(page.locator('#createCaseForm [name=county]')).toHaveValue('');
  await expect(page.locator('#createCaseForm [name=sub_county]')).toHaveValue('');
  await expect(page.locator('#captureState')).toHaveText('Location captured on this device');
  expect(await page.evaluate(() => window.__draftHooks.collect())).toMatchObject({
    latitude: '-1.234567', longitude: '36.123456', location_source: 'device',
  });
  await expect(page.locator('#createSelectedEvidence')).toContainText('evidence.pdf');
  await expect(page.locator('[name=complaint_description]')).toHaveValue('Keep this complaint');
  await expect(page.locator('#createCaseForm [name=complaint_category]')).toHaveValue('Product Issue');
  await expect(page.locator('#createSaveBtn')).toBeEnabled();
});

test('selection review warnings remain visible and the clear icon supports the keyboard', async ({page}) => {
  await page.evaluate(() => {window.__selection.warnings = ['Review the historical location']; window.__selection.field_issues = {client_name: 'Review the customer name'};});
  await page.locator('[name=client_name]').fill('Training'); await page.locator('[data-customer-choice]').first().click();
  await expect(page.locator('#portalCustomerSuggestions')).toHaveText('Review the historical location');
  await expect(page.locator('.customer-name-field [data-portal-field-note]')).toHaveText('Review the customer name');
  const clear = page.getByRole('button', {name: 'Clear Master Data selection', exact: true});
  await clear.focus(); await page.keyboard.press('Enter');
  await expect(clear).toBeHidden();
  await expect(page.locator('[name=client_name]')).toBeFocused();
  await expect(page.locator('[data-portal-field-note]')).toHaveCount(0);
  await expect(page.locator('#portalCustomerSuggestions')).toBeHidden();
});

test('supporting document actions fill the available row', async ({page}, info) => {
  for (const width of [320, 390, 768]) {
    await page.setViewportSize({width, height: 844});
    const actions = page.locator('.create-evidence-picker .evidence-actions');
    await actions.scrollIntoViewIfNeeded();
    await page.screenshot({path: info.outputPath('evidence-'+width+'.png')});
    const parent = await page.locator('.create-evidence-picker').evaluate(node => {
      const box = node.getBoundingClientRect(), style = getComputedStyle(node);
      return {left: box.left+parseFloat(style.paddingLeft)+parseFloat(style.borderLeftWidth), right: box.right-parseFloat(style.paddingRight)-parseFloat(style.borderRightWidth)};
    });
    const buttons = await actions.locator('button').evaluateAll(nodes => nodes.map(node => {
      const box = node.getBoundingClientRect(); return {left: box.left, right: box.right, width: box.width, top: box.top};
    }));
    expect(Math.abs(buttons[0].left-parent.left)).toBeLessThan(1);
    expect(Math.abs(buttons[1].right-parent.right)).toBeLessThan(1);
    expect(Math.abs(buttons[0].width-buttons[1].width)).toBeLessThan(1);
    expect(buttons[0].top).toBe(buttons[1].top);
  }
  const chooser = page.waitForEvent('filechooser');
  await page.locator('[data-files-target=create]').click();
  await (await chooser).setFiles({name: 'training.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\nSynthetic local attachment')});
  await expect(page.locator('#createSelectedEvidence')).toContainText('training.pdf');
});

test('reported dates, verification, and repeat complaint at mobile width', async ({page}, info) => {
  await page.setViewportSize({width:320, height:800});
  await page.evaluate(() => {
    const item = {case_id:'training-id', reference_number:'CMP-TEST', status:'ACTIONED', age_label:'Open for 5 days',
      reported_at:'23/11/2026 09:00', revision:3, workflow_version:2, action_note:'Valve replaced', description:'Valve leak', category:'Product Issue',
      customer_name:'TRAINING CLIENT', customer_id:'1234567', customer_phone:'0700000000',
      branch:'Training Branch', county:'Training County', constituency:'Training Constituency',
      actions:{verify:true}, related_cases:[], updates:[], evidence:[]};
    const api = window.ComplaintCasesMiniAppApi, post = api.postJson;
    api.postJson = async (path, data) => {
      if (path === 'cases/') return {cases:[item, {...item, case_id:'second', status:'OPEN', age_label:'Open for 1 day', reported_at:'01/12/2026 10:30'}]};
      if (path === 'cases/second/') return {case:{...item,case_id:'second',status:'OPEN',addressed_to:'HB',return_note:'Valve still leaking',returned_by:'TEST OFFICER',returned_at:'01/12/2026 10:30',actions:{verification_comment:true}}};
      if (path === 'cases/training-id/') return {case:item};
      if (path === 'cases/training-id/verify/') {
        window.__verification = data;
        Object.assign(item, {status:'CLOSED', age_label:'Closed after 9 days', actioned_at:'01/12/2026 11:25', revision:4, actions:{repeat:true}}); return {case:item};
      }
      return post(path, data);
    };
  });
  await page.locator('#createView [data-back]').click();
  await expect(page.locator('.reported-date')).toHaveText(['23/11/2026','01/12/2026']);
  await expect(page.locator('[data-case-id=second]')).toContainText('Opened');
  await page.locator('[data-case-id=second]').click();
  await expect(page.locator('#returnedSummary')).toContainText('Valve still leaking');
  await expect(page.locator('#returnedTime')).toContainText('01/12/2026 10:30');
  await expect(page.locator('#acknowledgeLabel')).toHaveCount(0);
  await expect(page.locator('#waitingForTeam')).toHaveText('Awaiting HB action');
  await expect(page.locator('.waiting-wrench')).toBeVisible();
  await page.locator('#commentTab').click();
  await expect(page.locator('#commentHelp')).toContainText('HB must mark it Actioned before JBL can close');
  await expect(page.locator('#verifyFix')).toBeHidden();
  await page.locator('#detailView [data-back]').first().click();
  await page.locator('[data-case-id=training-id]').click();
  await expect(page.locator('#detailStatus')).toHaveText('Actioned');
  await expect(page.locator('#fixSummary')).toHaveText('Valve replaced');
  await expect(page.locator('#reopenTab')).toBeHidden();
  await page.locator('#returnPanel summary').click();
  await page.locator('#returnFix').click();
  await expect(page.locator('#returnReason')).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  await page.screenshot({path:info.outputPath('verify-complaint.png'),fullPage:true});
  await expect(page.locator('#verifyFix')).toBeHidden();
  await page.locator('#returnPanel summary').click();
  await page.locator('#verifyFix').click();
  await expect(page.locator('#queueView')).toBeVisible();
  await page.locator('[data-case-id=training-id]').click();
  await expect(page.locator('#detailStatus')).toHaveText('Closed');
  expect(await page.evaluate(() => window.__verification.expected_revision)).toBe(3);
  await expect(page.locator('#workflowPanel')).toBeHidden();
  await expect(page.locator('.detail-navigation #repeatComplaint')).toHaveAccessibleName('Repeat complaint');
  await page.locator('#evidencePanel summary').click();
  await expect(page.locator('#evidenceList')).toBeHidden();
  expect((await page.locator('#repeatComplaint').boundingBox()).width).toBeLessThanOrEqual(44);
  await page.screenshot({path:info.outputPath('closed-detail.png'),fullPage:true});
  await page.locator('#detailBackBtn').click();
  await expect(page.locator('.actioned-date')).toHaveText('01/12/2026');
  await page.screenshot({path:info.outputPath('closed-card.png'),fullPage:true});
  await page.locator('[data-case-id=training-id]').click();
  await page.locator('#repeatComplaint').click();
  await expect(page.locator('#createCaseForm [name=client_name]')).toHaveValue('TRAINING CLIENT');
  await expect(page.locator('#createCaseForm [name=repeat_of]')).toHaveValue('training-id');
  await expect(page.locator('#createCaseForm [name=complaint_category]')).toHaveValue('Product Issue');
  page.once('dialog', dialog=>dialog.dismiss());
  await page.getByRole('button',{name:'Remove link'}).click();
  await expect(page.locator('#createCaseForm [name=repeat_of]')).toHaveValue('training-id');
  page.once('dialog', dialog=>dialog.accept());
  await page.getByRole('button',{name:'Remove link'}).click();
  await expect(page.locator('#createCaseForm [name=repeat_of]')).toHaveValue('');
  await expect(page.locator('#createCaseForm [name=complaint_description]')).toHaveValue('Valve leak');
});

for (const width of [320,390,768,1280]) test('complaint layout '+width,async ({page},info)=>{
  await page.setViewportSize({width,height:800});
  await page.evaluate(()=>{
    const stream=document.createElement('canvas').captureStream();
    const mediaDevices={getUserMedia:async()=>stream};
    Object.defineProperty(navigator,'mediaDevices',{value:mediaDevices,configurable:true});
    HTMLMediaElement.prototype.play=async()=>{};
  });
  await page.locator('#createView [data-camera-target]').first().click();
  await page.locator('#cameraOverlay').waitFor();
  await page.screenshot({path:info.outputPath('camera.png')});
  const camera=await page.locator('.camera-sheet').boundingBox();
  await page.locator('#cameraCloseBtn').click();
  await page.evaluate(()=>{
    const base={case_id:'test',reference_number:'CMP-123',status:'OPEN',reported_at:'01/12/2026 09:30',
      customer_name:'TRAINING CUSTOMER WITH A LONG NAME', customer_id:'12345678',customer_phone:'0700000000',
      category:'Service',branch:'Biogas Unit',assigned_to:'TEST OFFICER',description:'Valve needs inspection.',addressed_to:'HB',sync_status:'success',
      sheet_projection_enabled:true,workflow_version:2,actions:{assign:true},updates:[],evidence:[]};
    const legacy={...base,case_id:'old',source_attribution:{type:'legacy_workbook',label:'Legacy workbook'},
      actions:{close:true},workflow_version:1,updates:[{action:'legacy_imported',note:'Historical source snapshot.',
        legacy_sections:[{label:'HB feedback',text:'Valve repaired.'}],created_at:'01/12/2026 10:00'}]};
    window.ComplaintCasesMiniAppApi.postJson=async path=>{
      if(path==='cases/')return {cases:[base,legacy]};
      if(path.endsWith('/sync-retry/'))return {case:{...base,sync_status:'pending'}};
      if(path==='publication/pump/')return new Promise(resolve=>{window.finishSync=()=>resolve({more:false});});
      return {case:path.includes('/old/')?legacy:base};
    };
  });
  await page.locator('#createView [data-back]').click();
  await page.locator('[data-case-id=test]').click();
  await page.screenshot({path:info.outputPath('native.png')});
  await expect(page.locator('#detailMeta > span')).toHaveCount(4);
  await expect(page.locator('.detail-note svg')).toHaveCount(0);
  expect(await page.locator('.detail-badges .status-pill').evaluateAll(nodes =>
    nodes.every(node => getComputedStyle(node, '::before').content === 'none'))).toBe(true);
  await expect(page.locator('#sheetState use')).toHaveAttribute('href','#lucide-cloud');
  expect(await page.locator('#sheetState svg').evaluate(svg => svg.getBBox().width)).toBeGreaterThan(0);
  await expect(page.locator('#sheetState')).toHaveAttribute('data-state','success');
  await expect(page.locator('#detailSync button')).toHaveCount(1);
  expect(await page.locator('.case-summary').evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
  if(width===390){
    await page.getByRole('button',{name:'Retry publication'}).click();
    await expect(page.locator('#sheetState')).toHaveAttribute('data-state','pending');
    await page.evaluate(()=>window.finishSync());
    await expect(page.locator('#sheetState')).toHaveAttribute('data-state','success',{timeout:8000});
    await expect(page.locator('#detailSync button')).toHaveCount(1);
  }
  expect((await page.getByRole('button',{name:'Retry publication'}).boundingBox()).width).toBeLessThanOrEqual(40);
  await expect(page.locator('#assignPanel')).toBeHidden();
  await page.locator('#complaint-correction summary').click();
  await expect(page.locator('#assignPanel')).toBeVisible();
  await page.locator('#complaint-correction summary').click();
  const name=await page.locator('#detailName').boundingBox();
  const ids=await page.locator('#detailIdentifiers').boundingBox();
  await page.locator('#detailView [data-back]').first().click();
  await page.locator('[data-case-id=old]').click();
  await page.screenshot({path:info.outputPath('legacy.png'),fullPage:true});
  expect(camera.height).toBeGreaterThanOrEqual(798);
  expect(ids.y-name.y-name.height).toBeLessThan(10);
  await expect(page.locator('#detailView')).toContainText('Valve repaired.');
  await expect(page.locator('#detailView')).not.toContainText('Historical source snapshot');
});

test('HB staff see the JBL sender and assigned officer',async ({page},info)=>{
  await page.setViewportSize({width:360,height:800});
  await page.evaluate(()=>{
    const item={case_id:'test',reference_number:'CMP-123',status:'OPEN',customer_name:'TRAINING CUSTOMER',
      addressed_to:'HB', assigned_to:'TEST OFFICER',return_note:'Valve still leaking.\nPlease revisit.',returned_by:'TEST OFFICER',returned_at:'01/12/2026 10:30',actions:{},updates:[],evidence:[]};
    window.ComplaintCasesMiniAppApi.postJson=async path=>path==='cases/'?{cases:[item]}:{case:item};
  });
  await page.locator('#createView [data-back]').click();
  await expect(page.locator('[data-case-id=test]')).toContainText(/From JBL/i);
  await page.locator('[data-case-id=test]').click();
  await expect(page.locator('#caseOwner')).toHaveText(/TEST OFFICER/);
  await expect(page.locator('#returnedSummary')).toHaveCSS('border-inline-start-width','3px');
  await expect(page.locator('#returnedNote')).toHaveCSS('white-space','pre-wrap');
  await page.locator('#returnedSummary').screenshot({path:info.outputPath('returned.png')});
  await expect(page.locator('#complaint-correction')).toBeHidden();
});

test('Awaiting indicators follow the responsible team and motion preference', async ({page},info)=>{
  await page.setViewportSize({width:320,height:800});
  await page.evaluate(()=>{
    const cases=['OPEN','ACKNOWLEDGED','ACTIONED','CLOSED'].map(status=>({
      case_id:status,reference_number:'CMP-'+status,status,workflow_version:2,
      addressed_to:status==='OPEN'?'HB':'JBL',customer_name:'TEST CLIENT',actions:{},updates:[],evidence:[]
    }));
    window.ComplaintCasesMiniAppApi.postJson=async path=>path==='cases/'?{cases}:
      {case:cases.find(row=>path==='cases/'+row.case_id+'/')};
  });
  await page.locator('#createView [data-back]').click();
  const waiting=page.locator('#waitingForTeam');
  for(const [status,label,icon] of [['OPEN','HB acknowledgement','clock'],['ACKNOWLEDGED','JBL action','wrench'],['ACTIONED','HB verification','circle-help']]){
    await page.emulateMedia({reducedMotion:'no-preference'});
    await page.locator('[data-case-id="'+status+'"]').click();
    await expect(waiting).toHaveText('Awaiting '+label);
    await expect(waiting.locator('.waiting-art')).toHaveAttribute('aria-hidden','true');
    const animated=waiting.locator('.waiting-'+icon);
    await expect(animated).toHaveCSS('animation-name',/^waiting-/);
    if(status==='ACTIONED'){
      for(const [time,opacity] of [[500,'0'],[1800,'1']]){
        await waiting.evaluate((el,ms)=>el.getAnimations({subtree:true}).forEach(a=>{a.pause();a.currentTime=ms;}),time);
        await expect(waiting.locator('.waiting-check')).toHaveCSS('opacity',opacity);
        await expect(animated).toHaveCSS('opacity',opacity==='1'?'0':'1');
      }
    }
    await page.emulateMedia({reducedMotion:'reduce'});
    await expect(animated).toHaveCSS('animation-name','none');
    expect(await waiting.evaluate(el=>el.getAnimations({subtree:true}).length)).toBe(0);
    await waiting.screenshot({path:info.outputPath(status+'.png')});
    await page.locator('#detailBackBtn').click();
  }
  await page.locator('[data-case-id=CLOSED]').click();
  await expect(waiting).toBeHidden();
});

for (const [width,team] of [[320,'HB'],[390,'JBL'],[768,'HB']]) test('Telegram action '+width, async ({page},info)=>{
  await page.setViewportSize({width,height:800});
  await page.evaluate(team=>{
    const api=window.ComplaintCasesMiniAppApi, post=api.postJson;
    const item={case_id:'verify',reference_number:'CMP-TEST',customer_name:'TEST CLIENT',status:'ACTIONED',
      workflow_version:2,revision:3,addressed_to:team,action_note:'Valve replaced',actions:{verify:true,verification_comment:true,comment:true}};
    api.postJson=async (path,data)=>{
      if(path==='cases/')return {cases:[item,{...item,case_id:'work'}]};
      if(path==='cases/work/')return {case:{...item,case_id:'work',status:'ACKNOWLEDGED',actions:{action:true,comment:true}}};
      if(path==='cases/verify/')return {case:item};
      if(path==='cases/verify/verify/'){
        window.closedRevision=data.expected_revision;
        return {case:{...item,status:'CLOSED',actions:{}}};
      }
      return post(path,data);
    };
  },team);
  const action=label=>expect.poll(()=>page.evaluate(()=>main.visible?main.text:'')).toBe(label);
  await page.locator('#createView [data-back]').click();
  await page.locator('[data-case-id=work]').click();
  await action('Mark Actioned');
  await expect(page.locator('#waitingForTeam')).toBeHidden();
  await page.locator('#detailBackBtn').click();
  await action('');
  await page.locator('[data-case-id=verify]').click();
  await action('Verify and close');
  await expect(page.locator('#fixTeam')).toHaveText('Actioned by '+team);
  await expect(page.locator('#verifyFix')).toBeHidden();
  await page.locator('#workflowPanel').scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath('verification.png')});
  await page.locator('#commentTab').click();
  await action('Save comment');
  await page.locator('#complaintResolutionComment').fill('Draft feedback');
  await page.locator('#commentEvidenceInput').setInputFiles({name:'draft.png',mimeType:'image/png',
    buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZcAAAAASUVORK5CYII=','base64')});
  await expect(page.locator('#commentSelectedEvidence li')).toHaveCount(1);
  await page.locator('#commentSelectedEvidence .view-file').click();
  await action('');
  await page.locator('#mediaViewerClose').click();
  await action('Save comment');
  await page.locator('#returnPanel summary').click();
  await action('Return for action');
  await expect(page.locator('#commentForm')).toBeHidden();
  await page.locator('#returnReason').fill('Still leaking');
  await page.locator('#commentTab').click();
  await action('Save comment');
  await expect(page.locator('#complaintResolutionComment')).toHaveValue('Draft feedback');
  await expect(page.locator('#commentSelectedEvidence li')).toHaveCount(1);
  await page.locator('#commentTab').click();
  await action('Verify and close');
  await page.locator('#returnPanel summary').click();
  await expect(page.locator('#returnReason')).toHaveValue('Still leaking');
  await page.locator('#returnPanel summary').click();
  await action('Verify and close');
  await page.evaluate(()=>main.click());
  await expect(page.locator('#queueView')).toBeVisible();
  await action('');
  expect(await page.evaluate(()=>window.closedRevision)).toBe(3);
});

test('frozen range compresses in portrait and restores in landscape', async ({page}) => {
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
    MiniAppTableLayouts.configure([],{report:{freeze_through:'second'}});
    MiniAppTableLayouts.attach('report',testGrid,grid,{compactFrozen:true});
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

test('Manager intake pairs officer and branch', async ({page},info)=>{
  await page.setViewportSize({width:320,height:800});
  await page.locator('#createBranchField select').selectOption({label:'Training Branch'});
  const officer = page.locator('#ownerField select');
  await expect(officer).toHaveValue('');
  await officer.selectOption('3');
  expect((await page.locator('#ownerField').boundingBox()).y).toBe((await page.locator('#createBranchField').boundingBox()).y);
  await page.screenshot({path:info.outputPath('manager.png')});
  await page.locator('#createBranchField select').selectOption({label:'Second Branch'});
  await expect(officer).toHaveValue('2');
  await expect(officer.locator('option[value="3"]')).toHaveCount(0);
});

test('HB staff can report without officer routing',async({page})=>{
  await expect(page.locator('#ownerField')).toBeHidden();
  await expect(page.locator('#ownerField select')).toBeDisabled();
  await expect(page.locator('#routingField')).toBeHidden();
});
