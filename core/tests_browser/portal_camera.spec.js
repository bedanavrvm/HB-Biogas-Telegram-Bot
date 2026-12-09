'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {test, expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');
const asset = name => path.resolve(__dirname, '../static/miniapp', name);
const template = fs.readFileSync(path.resolve(__dirname, '../templates/portal/portal.html'), 'utf8');
const sheet = template.slice(template.indexOf('<div class="sheet-overlay" id="sheet-overlay"'), template.indexOf('<!-- Invoice upload overlay -->'));

async function mountCamera(page, newLead = false) {
  await page.route('http://127.0.0.1:8000/portal/', route=>route.fulfill({contentType:'text/html',body:'<!doctype html><body></body>'}));
  await page.goto('http://127.0.0.1:8000/portal/');
  await mountPortalShell(page, sheet);
  await page.addScriptTag({path:asset('utils.js')});
  await page.addScriptTag({path:asset('secure_media_viewer.js')});
  await page.addScriptTag({path:asset('portal_farmer_sheet.js')});
  await page.evaluate(newLead => {
    window.cameraRequests = 0; window.cameraStops = 0; window.cameraToasts = [];
    Object.defineProperty(navigator, 'mediaDevices', {configurable:true, value:{async getUserMedia() {
      window.cameraRequests++;
      const stream = new MediaStream();
      stream.getTracks = () => [{stop() {window.cameraStops++;}}];
      return stream;
    }}});
    HTMLMediaElement.prototype.play = async function () {};
    HTMLMediaElement.prototype.pause = function () {};
    Object.defineProperty(HTMLVideoElement.prototype,'videoWidth',{configurable:true,get:()=>640});
    Object.defineProperty(HTMLVideoElement.prototype,'videoHeight',{configurable:true,get:()=>480});
    // Keep real canvas encoding and a detailed synthetic frame above 4 KB.
    const contextFor = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (...args) {
      const context = contextFor.apply(this,args);
      if (context?.drawImage) context.drawImage=()=>{
        for (let y=0;y<this.height;y+=8) for (let x=0;x<this.width;x+=8) {
          context.fillStyle=(x+y)%16?'#f1c040':'#2369b0'; context.fillRect(x,y,8,8);
        }
      };
      return context;
    };
    window.shutterFeedback=[];
    window.Telegram={WebApp:{version:'8.0',isVersionAtLeast:()=>true,HapticFeedback:{
      impactOccurred(style){window.shutterFeedback.push({type:'impact',style});},
      notificationOccurred(){},
    }}};
    Object.defineProperty(navigator,'vibrate',{configurable:true,value:duration=>{
      window.shutterFeedback.push({type:'vibrate',duration});return true;
    }});
    const state = {capabilities:new Set(['portal.case.read','portal.jbl_visit.write','portal.jbl_media.write']),
      metaStatuses:['Visited'],metaCounties:[],jblVisitMediaMaxFiles:6,businessDate:'2026-10-08'};
    window.PortalMiniAppFarmerSheet.init({el:id=>document.getElementById(id),state,
      escapeHtml:value=>String(value ?? ''),fmt:value=>String(value ?? '-'),fmtDate:value=>String(value ?? '-'),
      locationText:()=>'-',showToast:message=>window.cameraToasts.push(message),
      apiFetch:async()=>({ok:true,data:{ok:true,counties:[],sub_counties:[]}})});
    window.PortalMiniAppFarmerSheet.openFarmerSheet({id:'synthetic-camera-case',customer_name:'Training customer',workflow_revision:1,is_new_jbl_lead:newLead},'jbl_visit');
    if (newLead) {
      const deposit = document.getElementById('jbl-new-lead-hb-deposit');
      deposit.value = '5000'; deposit.dispatchEvent(new Event('input', {bubbles:true}));
    }
    window.lucide.createIcons();
  }, newLead);
}

test('new office lead below threshold hides visit capture until deposit is sufficient', async ({page}) => {
  await mountCamera(page, true);
  await page.locator('#jbl-new-lead-hb-deposit').fill('2000');
  await expect(page.locator('#btn-submit-jbl')).toHaveText('Save lead awaiting deposit');
  await expect(page.locator('[data-jbl-field="visit_date"]')).toBeHidden();
  await expect(page.locator('[data-camera-category="CLIENT_ID"]')).toBeHidden();
  expect(await page.evaluate(() => window.cameraRequests)).toBe(0);
  await page.locator('#jbl-new-lead-hb-deposit').fill('5000');
  await expect(page.locator('#btn-submit-jbl')).toHaveText('Log JBL Visit');
  await expect(page.locator('[data-jbl-field="visit_date"]')).toBeVisible();
});

for(const fallback of [false,true])test(`shutter requests one physical pulse before encoding, fallback=${fallback}`,async({page})=>{
  await mountCamera(page);
  await page.evaluate(fallback=>{
    if(fallback)window.Telegram.WebApp.HapticFeedback.impactOccurred=()=>{throw new Error('Unsupported');};
    const encode=HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob=function(...args){window.shutterFeedback.push({type:'encode'});return encode.apply(this,args);};
  },fallback);
  await page.locator('[data-camera-category="CLIENT_ID"]').click();
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-live-camera-title')).toContainText('Back');
  const feedback=await page.evaluate(()=>window.shutterFeedback);
  expect(feedback[0]).toEqual(fallback?{type:'vibrate',duration:35}:{type:'impact',style:'heavy'});
  expect(feedback.filter(item=>item.type!=='encode')).toHaveLength(1);
  expect(feedback.some(item=>item.type==='encode')).toBe(true);
  await page.locator('#jbl-camera-close').click();
  const before=await page.evaluate(()=>shutterFeedback.length);
  await page.locator('#jbl-camera-shutter').dispatchEvent('click');
  expect(await page.evaluate(()=>shutterFeedback.length)).toBe(before);
});

for (const newLead of [false, true]) test(`Portal ${newLead ? 'new lead' : 'existing case'} camera icon opens with shared validation active`, async ({page}, info) => {
  await page.setViewportSize({width:390,height:820});
  await mountCamera(page, newLead);
  await expect(page.locator('#jbl-evidence-details > .jbl-support-card')).toBeVisible();
  await page.locator('[data-camera-category="CLIENT_ID"] svg').click();
  await expect(page.locator('#jbl-camera-overlay')).toHaveClass(/open/);
  await expect(page.locator('#jbl-camera-shutter')).toBeEnabled();
  expect(await page.evaluate(()=>window.cameraRequests)).toBe(1);
  await page.screenshot({path:info.outputPath('portal-camera-open-390.png'),animations:'disabled'});
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-live-camera-title')).toHaveText('Client ID — Back');
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-id-media-name')).toContainText('Ready');
  await expect(page.locator('#jbl-live-camera-title')).toHaveText('LAF — Page 1');
  await page.locator('#jbl-camera-shutter').click();
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-laf-media-name')).toContainText('Ready');
  await expect(page.locator('#jbl-live-camera-title')).toHaveText('Supporting photos');
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-visit-photo-media-name')).toContainText('1 selected');
  expect(await page.evaluate(()=>window.cameraRequests)).toBe(1);
  await page.locator('#jbl-camera-close').click();
  expect(await page.evaluate(()=>window.cameraStops)).toBe(1);
  await page.locator('.jbl-document-slot-preview').first().click();
  await expect(page.locator('#media-viewer-overlay')).toHaveClass(/open/);
  await page.locator('#media-viewer-close').click();
  await page.locator('.jbl-media-remove').last().click();
  await expect(page.locator('#jbl-visit-photo-media-name')).toHaveText('No files selected');
});

test('Create lead camera permission errors show feedback instead of silently doing nothing', async ({page}) => {
  await mountCamera(page,true);
  await expect(page.locator('#jbl-evidence-details > .jbl-support-card')).toBeVisible();
  await page.evaluate(()=>{navigator.mediaDevices.getUserMedia=async()=>{throw new DOMException('Synthetic permission denial','NotAllowedError');};});
  await page.locator('[data-camera-category="CLIENT_ID"]').click();
  await expect(page.locator('#jbl-camera-status')).toContainText('If you allowed access, tap Retry camera');
  await expect(page.locator('#jbl-camera-overlay')).toHaveClass(/open/);
  await expect(page.locator('#jbl-camera-retry')).toBeVisible();
  await page.locator('#jbl-camera-close').click();
  await page.evaluate(()=>{Object.defineProperty(navigator,'mediaDevices',{value:undefined});});
  await page.locator('[data-camera-category="CLIENT_ID"]').click();
  await expect.poll(()=>page.evaluate(()=>window.cameraToasts.at(-1))).toContain('Use Upload document');
});

test('Create lead file picker is wired independently from server draft recovery', async ({page}) => {
  await mountCamera(page,true);
  await expect(page.locator('#jbl-evidence-details > .jbl-support-card')).toBeVisible();
  const comment=await page.locator('.jbl-comment-section').boundingBox();
  const heading=await page.locator('#jbl-evidence-summary').boundingBox();
  const media=await page.locator('#jbl-evidence-details > .jbl-support-card').boundingBox();
  expect(heading.y-comment.y-comment.height).toBeGreaterThanOrEqual(10);
  expect(media.y).toBeGreaterThan(heading.y+heading.height);
  expect(await page.locator('#jbl-evidence-summary').evaluate(node=>{
    const reference=[...document.querySelectorAll('.jbl-section-label')].find(item=>item.textContent==='Comment');
    return ['fontSize','fontWeight','color'].every(property=>getComputedStyle(node)[property]===getComputedStyle(reference)[property]);
  })).toBe(true);
  await expect(page.locator('.jbl-document-slot:visible')).toHaveCount(0);
  await expect(page.locator('#jbl-id-media-complete')).not.toHaveAttribute('multiple');
  const png=Buffer.from(await page.evaluate(()=>{const canvas=document.createElement('canvas');canvas.width=640;canvas.height=480;canvas.getContext('2d').fillRect(0,0,640,480);return canvas.toDataURL('image/png').split(',')[1];}),'base64');
  const fileChooser = page.waitForEvent('filechooser');
  await page.getByRole('button', {name:'Upload Client ID document', exact:true}).focus();
  await page.keyboard.press('Enter');
  await (await fileChooser).setFiles({name:'synthetic-combined-id.png',mimeType:'image/png',buffer:Buffer.concat([png,Buffer.alloc(5000)])});
  await expect(page.locator('.jbl-document-slot:visible')).toHaveCount(0);
  await expect(page.locator('#jbl-id-media-complete')).toHaveValue('');
  await expect(page.locator('#jbl-id-media-name')).toHaveText('Document selected');
  await expect(page.locator('#jbl-id-media-previews')).toContainText('synthetic-combined-id.png');
  const uploaded=page.locator('#jbl-id-media-previews > .jbl-media-preview-item');
  const uploadedImage=uploaded.locator('img');
  await expect(uploadedImage).toHaveCSS('object-fit','contain');
  expect(Math.abs((await uploadedImage.boundingBox()).width-(await uploaded.boundingBox()).width)).toBeLessThan(2);
  await page.locator('#jbl-id-media-complete').evaluate(input => {
    const files = new DataTransfer();
    for (const name of ['page1.png', 'page2.png']) files.items.add(new File([new Uint8Array(5000)], name, {type:'image/png'}));
    input.files = files.files;
    input.dispatchEvent(new Event('change', {bubbles:true}));
  });
  await expect.poll(()=>page.evaluate(()=>window.cameraToasts.at(-1))).toBe('Choose one complete PDF or image.');
  await expect(page.locator('#jbl-id-media-previews')).toContainText('synthetic-combined-id.png');
  await page.locator('#jbl-id-media-previews .jbl-media-remove').click();
  await expect(page.locator('#jbl-id-media-name')).toHaveText('No document selected');
  await expect(page.locator('.jbl-document-slot:visible')).toHaveCount(0);
});

test('granted camera with blocked playback retries in place without reporting denied permission', async ({page}) => {
  await mountCamera(page);
  await page.evaluate(() => {
    let calls = 0;
    HTMLMediaElement.prototype.play = async function () {
      if (++calls === 1) throw new DOMException('Synthetic autoplay block', 'NotAllowedError');
    };
  });
  await page.locator('[data-camera-category="CLIENT_ID"]').click();
  await expect(page.locator('#jbl-camera-overlay')).toHaveClass(/open/);
  await expect(page.locator('#jbl-camera-status')).toContainText('preview');
  await expect(page.locator('#jbl-camera-retry')).toBeVisible();
  expect(await page.evaluate(() => window.cameraToasts.join(' '))).not.toContain('permission was denied');
  expect((await page.locator('#jbl-camera-retry').boundingBox()).height).toBeLessThanOrEqual(44);
  await page.locator('#jbl-camera-retry').click();
  await expect(page.locator('#jbl-camera-shutter')).toBeEnabled();
  expect(await page.evaluate(() => window.cameraRequests)).toBe(1);
});

test('double tapping a camera while permission is pending starts only one request', async ({page}) => {
  await mountCamera(page);
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = () => {
      window.cameraRequests++;
      return new Promise(resolve => { window.resolveCamera = () => {
        const stream = new MediaStream(); stream.getTracks = () => [{stop() {window.cameraStops++;}}];
        resolve(stream);
      }; });
    };
    document.querySelector('[data-camera-category="CLIENT_ID"]').click();
    document.querySelector('[data-camera-category="CLIENT_ID"]').click();
  });
  expect(await page.evaluate(() => window.cameraRequests)).toBe(1);
  await page.evaluate(() => window.resolveCamera());
  await expect(page.locator('#jbl-camera-shutter')).toBeEnabled();
  await page.locator('#jbl-camera-close').click();
  expect(await page.evaluate(() => window.cameraStops)).toBe(1);
});

test('camera acquisition recovers on Retry without reopening the Mini App', async ({page}) => {
  await mountCamera(page);
  await page.evaluate(() => {
    const acquire = navigator.mediaDevices.getUserMedia;
    let first = true;
    navigator.mediaDevices.getUserMedia = async () => {
      if (first) { first = false; throw new DOMException('Synthetic permission race', 'NotAllowedError'); }
      return acquire();
    };
  });
  await page.locator('[data-camera-category="CLIENT_ID"]').click();
  await expect(page.locator('#jbl-camera-status')).toContainText('If you allowed access');
  await page.locator('#jbl-camera-retry').click();
  await expect(page.locator('#jbl-camera-shutter')).toBeEnabled();
  await expect(page.locator('#jbl-camera-retry')).toBeHidden();
});

test('closing during camera permission releases a late stream instead of reopening preview', async ({page}) => {
  await mountCamera(page);
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = () => new Promise(resolve => {
      window.resolveCamera = () => {
        const stream = new MediaStream();stream.getTracks = () => [{stop() {window.cameraStops++;}}];resolve(stream);
      };
    });
  });
  await page.locator('[data-camera-category="CLIENT_ID"]').click();
  await page.locator('#jbl-camera-close').click();
  await page.evaluate(() => window.resolveCamera());
  await expect.poll(() => page.evaluate(() => window.cameraStops)).toBe(1);
  await expect(page.locator('#jbl-camera-overlay')).not.toHaveClass(/open/);
  await expect(page.locator('#jbl-camera-shutter')).toBeDisabled();
});

test('LAF repayment entry waits for both camera pages and supports page retakes', async ({page}) => {
  await mountCamera(page);
  await expect(page.locator('#jbl-evidence-details > .jbl-support-card')).toBeVisible();
  await page.locator('[data-camera-category="LAF"]').click();
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-repayment-section')).toBeHidden();
  await expect(page.locator('#jbl-live-camera-title')).toContainText('Page 2');
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-laf-media-name')).toContainText('Ready');
  await page.locator('#jbl-camera-close').click();
  await expect(page.locator('#jbl-repayment-section')).toBeVisible();
  const swap=page.getByRole('button',{name:'Swap LAF pages',exact:true});
  await expect(swap).toHaveText('');
  await expect(swap.locator('svg')).toBeVisible();
  const front=page.locator('[data-jbl-field="laf_page_1"] .jbl-document-slot-preview');
  const back=page.locator('[data-jbl-field="laf_page_2"] .jbl-document-slot-preview');
  const frontId=await front.getAttribute('data-media-item-id'),backId=await back.getAttribute('data-media-item-id');
  const imageBox=await front.locator('img').boundingBox();
  const tileBox=await front.locator('..').boundingBox();
  expect(Math.abs(imageBox.width-tileBox.width)).toBeLessThan(3);
  expect(Math.abs(imageBox.width/imageBox.height-640/480)).toBeLessThan(.02);
  await expect(front.locator('img')).toHaveCSS('object-fit','contain');
  await swap.click();
  await expect(front).toHaveAttribute('data-media-item-id',backId);
  await expect(back).toHaveAttribute('data-media-item-id',frontId);
  await page.setViewportSize({width:320,height:800});
  await swap.scrollIntoViewIfNeeded();
  await page.screenshot({path:'test-results/jbl-swap-icon-320.png',animations:'disabled'});
  await page.locator('[data-jbl-field="laf_page_1"] .jbl-document-slot-preview').click();
  await page.locator('[data-selection-preview-action="retake"]').click();
  await expect(page.locator('#jbl-live-camera-title')).toContainText('Page 1');
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-laf-media-name')).toContainText('Ready');
});

for(const width of [320,390,768])test(`selected camera gallery has one toolbar and swipes at ${width}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});await mountCamera(page);
  if(width===320)await page.evaluate(()=>{
    const tg=window.Telegram.WebApp;
    tg.colorScheme='dark';tg.themeParams={bg_color:'#17212b',text_color:'#f5f5f5',secondary_bg_color:'#232e3c',hint_color:'#a4acb5',button_color:'#5288c1',button_text_color:'#ffffff',link_color:'#63a7eb'};
    for(const [key,value]of Object.entries(tg.themeParams))document.documentElement.style.setProperty('--tg-theme-'+key.replaceAll('_','-'),value);
    MiniAppUtils.bindMiniAppTheme(tg);
  });
  await page.locator('[data-camera-category="LAF"]').click();
  await page.locator('#jbl-camera-shutter').click();
  await expect(page.locator('#jbl-live-camera-title')).toContainText('Page 2');
  await page.locator('#jbl-camera-shutter').click();
  await page.locator('#jbl-camera-close').click();
  await page.locator('[data-jbl-field="laf_page_1"] .jbl-document-slot-preview').click();
  const content=page.locator('#media-viewer-content'),stage=content.locator('.secure-media-stage');
  if(width===320)await expect(page.locator('.media-viewer-panel')).not.toHaveCSS('background-color','rgb(255, 255, 255)');
  await expect(content.getByRole('toolbar')).toHaveCount(1);
  await expect(content.locator('.portal-gallery-position')).toHaveText('File 1 / 2');
  await expect(content.getByRole('button',{name:'Previous page',exact:true})).toBeDisabled();
  await expect(content.locator('[data-selection-preview-action="retake"]')).toBeInViewport({ratio:1});
  await expect(content.locator('[data-selection-preview-action="remove"]')).toBeInViewport({ratio:1});
  const bar=await content.getByRole('toolbar').boundingBox(),area=await stage.boundingBox();
  expect(bar.height).toBeLessThanOrEqual(112);
  expect(area.height).toBeGreaterThan(400);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await stage.dispatchEvent('pointerdown',{pointerId:11,clientX:230,clientY:200});
  await stage.dispatchEvent('pointerup',{pointerId:11,clientX:100,clientY:200});
  await expect(content.locator('.portal-gallery-position')).toHaveText('File 2 / 2');
  await expect(content.getByRole('button',{name:'Next page',exact:true})).toBeDisabled();
  await content.getByRole('button',{name:'Zoom in',exact:true}).click();
  await stage.dispatchEvent('pointerdown',{pointerId:12,clientX:100,clientY:200});
  await stage.dispatchEvent('pointermove',{pointerId:12,clientX:230,clientY:200});
  await stage.dispatchEvent('pointerup',{pointerId:12,clientX:230,clientY:200});
  await expect(content.locator('.portal-gallery-position')).toHaveText('File 2 / 2');
  await content.getByRole('button',{name:'Reset zoom',exact:true}).click();
  await stage.dispatchEvent('pointerdown',{pointerId:13,clientX:100,clientY:200});
  await stage.dispatchEvent('pointerup',{pointerId:13,clientX:230,clientY:200});
  await expect(content.locator('.portal-gallery-position')).toHaveText('File 1 / 2');
  await page.screenshot({path:info.outputPath(`selected-gallery-${width}.png`),animations:'disabled'});
  await content.locator('[data-selection-preview-action="remove"]').click();
  await expect(content.locator('.portal-gallery-position')).toHaveText('File 1 / 1');
  await expect(content.getByRole('button',{name:'Next page',exact:true})).toBeHidden();
  await content.locator('[data-selection-preview-action="retake"]').click();
  await expect(page.locator('#jbl-camera-overlay')).toHaveClass(/open/);
});

test('One captured LAF page shows a visible Page 2 warning on save',async({page},info)=>{
  await mountCamera(page);
  await page.locator('#jbl-status').evaluate(select=>select.add(new Option('Visited, Awaiting Credit Analysis','Visited, Awaiting Credit Analysis')));
  await page.locator('#jbl-status').selectOption('Visited, Awaiting Credit Analysis');
  await page.locator('[data-camera-category="LAF"]').click();
  await page.locator('#jbl-camera-shutter').click();
  await page.locator('#jbl-camera-close').click();
  await page.locator('#btn-submit-jbl').click();
  const error=page.locator('.jbl-document-upload[data-media-category="LAF"] > .miniapp-field-error');
  await expect(error).toBeVisible();await expect(error).toContainText('Page 2');
  await expect(error).not.toContainText('Page 1');
  await expect(page.locator('#jbl-repayment-section')).toBeHidden();
  await expect(page.getByRole('button',{name:'Swap LAF pages',exact:true})).toBeHidden();
  await page.setViewportSize({width:320,height:800});
  await error.scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath('partial-laf-warning-320.png'),animations:'disabled'});
});
