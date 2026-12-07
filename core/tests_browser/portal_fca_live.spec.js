'use strict';
// Opt-in native Portal acceptance against synthetic local fixtures, never production.
const {test, expect} = require('playwright/test');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

test.skip(!process.env.PORTAL_FCA_LIVE, 'Requires the synthetic local Portal server on port 8002.');
test.use({locale:'en-US'});

function signedIdentity(id) {
  const values = {auth_date:String(Math.floor(Date.now()/1000)),user:JSON.stringify({id,first_name:'Synthetic Officer'})};
  const secret=crypto.createHmac('sha256','WebAppData').update('synthetic-fca-browser-token').digest();
  values.hash=crypto.createHmac('sha256',secret).update(Object.keys(values).sort().map(k=>`${k}=${values[k]}`).join('\n')).digest('hex');
  return new URLSearchParams(values).toString();
}

test('FCA selection, collection entry, native preview, latest copy and scoped Operations read', async ({page, browser}) => {
  test.setTimeout(90000);
  page.setDefaultTimeout(15000);
  const failures=[];
  page.on('pageerror',e=>failures.push(e.message));
  await page.route('https://telegram.org/js/telegram-web-app.js', route=>route.fulfill({contentType:'text/javascript',body:
    `window.Telegram={WebApp:{initData:${JSON.stringify(signedIdentity(980001))},ready(){},expand(){},onEvent(){},offEvent(){},enableClosingConfirmation(){},disableClosingConfirmation(){},themeParams:{},colorScheme:'light',version:'8.0',BackButton:{show(){},hide(){},onClick(){},offClick(){}},HapticFeedback:{notificationOccurred(){}},openLink(){}}};`}));
  await page.setViewportSize({width:390,height:844});
  await page.goto('http://127.0.0.1:8002/portal/s/jbl/');
  await expect(page.locator('.fca-case-checkbox')).toHaveCount(10);
  await page.locator('.fca-case-checkbox').first().check();
  await expect(page.locator('#fca-selected-count')).toHaveText('1 selected');
  await expect(page.locator('#sheet-overlay')).not.toHaveClass(/open/);
  // Queue pagination must preserve the selected case in memory.
  await page.locator('#page-jbl').getByRole('button',{name:'Next page',exact:true}).click();
  await expect(page.locator('.fca-case-checkbox')).toHaveCount(2);
  await expect(page.locator('.fca-case-checkbox:disabled')).toHaveCount(1);
  await page.locator('.fca-case-checkbox:not(:disabled)').check();
  await expect(page.locator('#fca-selected-count')).toHaveText('2 selected');
  await page.locator('#fca-from-queue').click();
  await expect(page.locator('#fca-editor')).toHaveClass(/open/);
  await expect(page.locator('#fca-editor')).toHaveAttribute('aria-hidden','false');
  await expect(page.locator('#fca-candidates button').first()).toBeVisible();
  await page.locator('#fca-date').fill('23/11/2026');
  await expect(page.locator('#fca-date')).toHaveValue('23/11/2026');
  await page.locator('#fca-date').fill('04/12/2026');
  await page.locator('#fca-add-manual').click();
  await page.locator('[data-fca-field="name"]').fill('Synthetic Collection Customer');
  await page.locator('[data-fca-field="national_id"]').fill('000123456');
  await page.locator('[data-fca-field="phone"]').fill('0700000003');
  await page.locator('[data-fca-field="location"]').fill('Synthetic collection village');
  await page.locator('[data-fca-field="balance"]').fill('1200.50');
  await page.locator('[data-fca-field="target"]').fill('500');
  await page.locator('[data-fca-field="collected"]').fill('100.25');
  await page.locator('[data-fca-field="comments"]').fill('Part paid; follow up 08/12/2026.');
  await page.locator('#fca-preview-button').click();
  await expect(page.locator('#fca-generate')).toBeEnabled();
  await expect(page.locator('#fca-preview')).toContainText('04/12/2026');
  await expect(page.locator('#fca-preview')).toContainText('ID Number');
  await expect(page.locator('#fca-preview')).toContainText('000123456');
  await expect(page.locator('#fca-downloads')).toBeHidden();
  const evidence=path.resolve('test-results/fca-browser');fs.mkdirSync(evidence,{recursive:true});
  await page.screenshot({path:path.join(evidence,'mobile-preview.png'),fullPage:true});
  const saveResponse=page.waitForResponse(r=>r.url().includes('/api/portal/fca/save/')&&r.request().method()==='POST');
  await page.locator('#fca-generate').click();
  const saved=await (await saveResponse).json();
  expect(saved.ok).toBeTruthy();
  await expect(page.locator('#fca-downloads')).toBeVisible();
  for(const [kind,url] of Object.entries(saved.downloads)){
    const download=await page.request.get(url);
    expect(download.status()).toBe(200);
    fs.writeFileSync(path.join(evidence,`synthetic-fca.${kind}`),await download.body());
  }
  await page.locator('#fca-outcomes').check();
  await page.locator('#fca-preview-button').click();
  await expect(page.locator('#fca-generate')).toBeEnabled();
  await expect(page.locator('#fca-preview')).toContainText('No visit logged');
  const updateResponse=page.waitForResponse(r=>r.url().includes(`/${saved.fca.id}/save/`));
  await page.locator('#fca-generate').click();
  const updated=await(await updateResponse).json();
  expect(updated.ok,JSON.stringify(updated)).toBeTruthy();
  expect(updated.fca.revision).toBe(2);
  expect((await page.request.get(saved.downloads.xlsx)).status()).toBe(404);
  await page.setViewportSize({width:1280,height:900});
  await page.locator('#fca-preview .requisition-print-scroll').evaluateAll(nodes=>nodes.forEach(node=>{node.scrollLeft=node.scrollWidth;}));
  await page.screenshot({path:path.join(evidence,'desktop-outcomes.png'),fullPage:true});
  await page.locator('#fca-close').click();
  await expect(page.locator('#fca-editor')).toHaveAttribute('aria-hidden','true');
  await page.goto('http://127.0.0.1:8002/portal/s/fca/');
  await expect(page.getByRole('button',{name:'Choose FCA filter date',exact:true})).toBeVisible();
  for(const [iso,display] of [['2026-11-23','23/11/2026'],['2026-12-04','04/12/2026']]){
    await page.locator('#fca-filter-native-date').evaluate((input,value)=>{input.value=value;input.dispatchEvent(new Event('change',{bubbles:true}));},iso);
    await expect(page.locator('#fca-filter-date')).toHaveValue(display);
  }
  await page.getByRole('button',{name:'Filter',exact:true}).click();
  await expect(page.locator(`[data-fca-open="${saved.fca.id}"]`)).toBeVisible();
  await page.locator(`[data-fca-open="${saved.fca.id}"]`).click();
  await expect(page.locator('#fca-preview')).toContainText('Synthetic Collection Customer');
  await expect(page.locator('#fca-downloads')).toBeVisible();
  await page.setViewportSize({width:320,height:800});
  await page.evaluate(()=>{
    const tg=window.Telegram.WebApp;
    tg.colorScheme='dark';tg.themeParams={bg_color:'#17212b',text_color:'#f5f5f5',secondary_bg_color:'#232e3c',hint_color:'#a4acb5',button_color:'#5288c1',button_text_color:'#ffffff'};
    for(const [key,value] of Object.entries(tg.themeParams))document.documentElement.style.setProperty('--tg-theme-'+key.replaceAll('_','-'),value);
    window.MiniAppUtils.bindMiniAppTheme(tg);
  });
  await expect(page.locator('html')).toHaveAttribute('data-miniapp-color-scheme','dark');
  await expect(page.locator('#fca-preview td').first()).toHaveCSS('background-color','rgb(255, 255, 255)');
  await expect(page.locator('#fca-preview th').first()).toHaveCSS('color','rgb(17, 24, 39)');
  await expect(page.locator('#fca-close')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBeTruthy();
  await page.locator('#fca-preview').scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(evidence,'mobile-dark-320.png'),fullPage:true});
  const operations=await browser.newContext({extraHTTPHeaders:{'X-Telegram-Init-Data':signedIdentity(980003)}});
  const detail=await operations.request.get(`http://127.0.0.1:8002/api/portal/fca/${saved.fca.id}/`);
  expect(detail.status()).toBe(200);expect((await detail.json()).fca.can_edit).toBeFalsy();
  await operations.close();
  expect(failures).toEqual([]);
});
