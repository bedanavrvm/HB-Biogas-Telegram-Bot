'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {test,expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');
const root = path.resolve(__dirname,'..');
const asset = name=>path.join(root,'static/miniapp',name);
const portal = fs.readFileSync(asset('portal.js'),'utf8');
const sheet = fs.readFileSync(asset('portal_farmer_sheet.js'),'utf8');
const template = fs.readFileSync(path.join(root,'templates/portal/portal.html'),'utf8');
const history = template.slice(template.indexOf('  <section id="page-history"'),template.indexOf("  {% if active_screen == 'farmup' %}"))
  .replace(/{%[^]*?%}/g,'').replace(/{{[^]*?}}/g,'');
const renderer = portal.slice(portal.indexOf('  function physicalSignoffMarkup('),portal.indexOf('  async function loadHistory('));
const summary = sheet.match(/  function revisitSummary\([^]*?\n  \}/)[0];

test('visit recovery shows file progress and rechecks restored product terms', async ({page}, info) => {
  await page.setViewportSize({width: 360, height: 780});
  await setup(page, `<section class="page active"><div id="files" class="case360-documents"></div>
    <input id="jbl-instalment" value="5000"><input id="jbl-no-instalment" type="checkbox">
    <input id="jbl-repayment-tenor" value="12"><select id="jbl-package"></select><small id="jbl-match"></small></section>`);
  const functions = ['caseDocumentKind','renderCaseDocumentList','trackDrive','applyJblVisitDraft',
    'jblVisitDraftValues','updatePackageOptions'].map(name => sheet.match(new RegExp('  function '+name+'\\([^]*?\\n  }'))[0]);
  await page.addScriptTag({content:`
    const el=id=>document.getElementById(id), deps={escapeHtml:MiniAppUtils.escapeHtml};
    const watchProgress=()=>{}, updateJblOutcomeRequirements=()=>{}, setGpsUnavailableReasonVisible=()=>{}, jblLocationRefresh=null;
    const product={name:'Silver',version:'1',instalments:{12:5000}};
    const state=()=>({paymentPackages:{silver:product},jblVisitDraftFields:['jbl-instalment','jbl-package','jbl-package-version']});
    ${functions.join('\n')}
    renderCaseDocumentList([{name:'Visit.pdf', mime_type:'application/pdf',upload_status:'retryable_failure',
      published_bytes:1,size:4,upload_detail:'Drive timed out · Retry after 01/12/2026 09:00'}],el('files'));
    updatePackageOptions(false);
    const draft={values:jblVisitDraftValues()};
    applyJblVisitDraft(draft);
    window.changePrice=()=>{product.version='2';applyJblVisitDraft(draft)};
  `});
  await expect(page.locator('#files')).toContainText('25% · Drive timed out · Retry after 01/12/2026 09:00');
  await expect(page.locator('#jbl-package')).toHaveValue('silver');
  await page.evaluate(()=>window.changePrice());
  await expect(page.locator('#jbl-package')).toHaveValue('');
  await expect(page.locator('#jbl-match')).toContainText('Confirm it again');
  await page.locator('#files').screenshot({path:info.outputPath('portal-recovery.png')});
});

async function setup(page,content) {
  await mountPortalShell(page,content);
  await page.addScriptTag({path:asset('utils.js')});
}
async function renderHistory(page, documents,kind='orders') {
  await setup(page,history.replace('class="page"','class="page active"'));
  await page.addScriptTag({content:`const el=id=>document.getElementById(id),escapeHtml=MiniAppUtils.escapeHtml,fmtDateTime=MiniAppUtils.formatDateTime; ${renderer}; window.renderHistory=renderDocumentHistory;`});
  await page.evaluate(({documents,kind})=>{renderHistory(documents,kind);lucide.createIcons();},{documents,kind});
}
const item = (id,status,signoff)=>({id,order_number:'HB-229',row_count:4,version:1,fulfillment_partner:'HB',status,
  generated_at:'2026-11-30T22:30:00Z',generated_by:'Synthetic officer',download_url:'/synthetic/workbook',physical_signoff:{status:signoff}});

for (const width of [320,390,768]) test(`compact history cards, status and controls fit ${width}px`,async({page},info)=>{
  await page.setViewportSize({width,height:844});
  await renderHistory(page,[item('signed','generated','signed_approved'),item('cancelled','cancelled','awaiting_signed_scan'),
    item('pending','generated','awaiting_signed_scan'),item('legacy','generated','legacy_not_signable')]);
  await expect(page.locator('.history-document-status')).toHaveText(['Signed copy','Cancelled','Awaiting signed copy','Legacy']);
  await expect(page.locator('#history-count-orders')).toHaveText('4');
  await expect(page.locator('.history-document-status.badge-green')).toHaveCount(1);
  await expect(page.locator('.history-document-status.badge-red')).toHaveCount(1);
  await expect(page.locator('.history-document-meta time').first()).toHaveText('01/12/2026 01:30');
  await expect(page.locator('.history-open-order').first()).toHaveAttribute('href','/portal/orders/signed/');
  await expect(page.locator('.history-document-details').first()).toBeHidden();
  const heading=await page.locator('.history-heading').boundingBox();
  const filter=await page.locator('#history-filter-open').boundingBox();
  expect(Math.abs(heading.x+heading.width-filter.x-filter.width)).toBeLessThan(1);
  const card=await page.locator('.history-document-card').first().boundingBox();
  expect(card.height).toBeLessThan(150);
  for(const node of await page.locator('.history-document-toolbar .miniapp-compact-icon').all()) {
    const box=await node.boundingBox();expect(box.width).toBe(44);expect(box.height).toBe(44);
    expect((await node.locator('svg').boundingBox()).width).toBe(16);
  }
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath(`history-${width}.png`),fullPage:true});
});

test('payment history retains signed-copy, download and prior version controls',async({page})=>{
  const doc={...item('payment','final','signed_approved'),payment_number:'17',physical_signoff:{status:'signed_approved',id:'scan',
    can_replace:true,preview_url:'/synthetic/scan',drive_url:'/synthetic/drive',scan_filename:'Synthetic.pdf'},
    previous_versions:[{id:'prior',version:1,status:'pending_review'}]};
  await renderHistory(page,[doc],'payments');
  await expect(page.getByRole('button',{name:'Download workbook',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Preview signed scan',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Replace signed scan',exact:true})).toBeVisible();
  await page.locator('.history-show-replacement').evaluate(node=>openDocumentHistoryPanel(node));
  await expect(page.locator('.physical-signoff-upload')).toBeVisible();
  await expect(page.locator('.history-signed-scan')).toHaveAttribute('accept','application/pdf,image/jpeg,image/png');
  await page.locator('.history-show-details').evaluate(node=>openDocumentHistoryPanel(node));
  await expect(page.locator('.history-document-details')).toContainText('SYNTHETIC OFFICER');
  await expect(page.locator('.history-document-details')).toContainText('1 previous version retained');
});

test('history distinguishes rejected scans, pending storage, payment review and empty results',async({page})=>{
  await renderHistory(page,[{...item('rejected','final','rejected'),scan_retained:true},
    item('pending','final','upload_pending'),item('failed','failed','awaiting_signed_scan'),
    item('review','pending_review','awaiting_signed_scan')],'payments');
  await expect(page.locator('.history-document-status')).toHaveText([
    'Scan rejected','Signed copy pending','Storage retry needed','Awaiting payment review']);
  await page.evaluate(()=>renderHistory([],'orders'));
  await expect(page.locator('#history-count-orders')).toHaveText('0');
  await expect(page.locator('.es-sub')).toHaveText('Generated orders will appear here.');
});

for (const width of [320,390,768]) test(`revisit summary preserves dates and wraps long notes at ${width}px`,async({page},info)=>{
  await page.setViewportSize({width,height:844});
  await setup(page,'<section class="page active"><div id="summary"></div></section>');
  await page.evaluate(code=>{
    const deps={escapeHtml:MiniAppUtils.escapeHtml,fmtDate:MiniAppUtils.formatDateTime};
    eval(code+`;window.renderRevisit=(farmer)=>document.getElementById('summary').innerHTML=revisitSummary(farmer,'Review the case and complete the existing stage action below.');`);
    renderRevisit({workflow_state:'deferred',deferred_stage:'jbl_visit',deferred_at:'2026-11-30T22:30:00Z',deferred_until:'2027-01-30',
      decision_context:{outcome:'Deferred',stage_label:'JBL visit',reason_label:'Customer deciding',recorded_at:'2026-11-30T22:30:00Z',
        comment:'Synthetic note with <img src=x onerror=alert(1)> and a long follow-up commitment that must remain fully readable.'}});
    lucide.createIcons();
  },summary);
  await expect(page.locator('.revisit-summary')).toContainText('Deferred — JBL visit');
  await expect(page.locator('.revisit-review-due')).toHaveText('Due 30/01/2027');
  await expect(page.locator('.revisit-summary-meta time:first-of-type')).toHaveText('01/12/2026 01:30');
  await expect(page.locator('.revisit-summary')).toHaveCSS('border-left-width','1px');
  await expect(page.locator('.revisit-reason img')).toHaveCount(0);
  await expect(page.locator('.revisit-reason')).toContainText('<img src=x');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath(`revisit-${width}.png`),fullPage:true});
  for(const state of ['rejected','withdrawn']) {
    await page.evaluate(state=>renderRevisit({workflow_state:state,deferred_until:'2027-01-30',decision_context:{outcome:state}}),state);
    await expect(page.locator('.revisit-review-due')).toHaveCount(0);
    await expect(page.locator('.revisit-summary-meta')).toHaveCount(0);
    await expect(page.locator('.revisit-summary')).toContainText('Reason not recorded');
  }
});
