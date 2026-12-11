'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

async function main() {
  let raw = ''; for await (const chunk of process.stdin) raw += chunk;
  const input = JSON.parse(raw), origin = new URL(input.origin);
  assert.ok(['127.0.0.1', 'localhost'].includes(origin.hostname));
  const folder = path.resolve('test-results/complaint-routing-native'); fs.mkdirSync(folder, {recursive:true});
  const browser = await chromium.launch({headless:true}), errors = [];
  async function open(proof) {
    const context = await browser.newContext({viewport:{width:390,height:844}});
    await context.route('**/*', route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
    await context.addInitScript(value => {
      window.Telegram = {WebApp:{initData:value,colorScheme:'light',themeParams:{},ready(){},expand(){},onEvent(){},
        MainButton:{hide(){},show(){},setText(){},onClick(fn){window.__tgMainClick=fn;},offClick(){}},BackButton:{hide(){},show(){},onClick(){},offClick(){}}}};
    }, proof);
    await context.setExtraHTTPHeaders({'X-Telegram-Init-Data':proof});
    const page = await context.newPage(); page.on('pageerror', error => errors.push(error.message));
    await page.goto(origin.origin + '/complaints/?group_id=' + input.group);
    await page.locator('#newCaseBtn').click();
    return page;
  }
  async function snap(page, name) {await page.screenshot({path:path.join(folder,name+'.png'),fullPage:true});}
  try {
    const hb = await open(input.hb), form = hb.locator('#createCaseForm');
    assert.equal(await hb.locator('#createAddressedTo').innerText(), 'To JBL');
    assert.equal(await hb.locator('#createBranchField').isVisible(), false);
    for (const name of ['branch_region', 'sub_county', 'village']) assert.equal(await form.locator(`[name=${name}]`).evaluate(node => node.required), false);
    assert.equal(await form.locator('[name=county]').evaluate(node => node.required), true);
    await form.locator('[name=complaint_description]').fill('Synthetic receiving-team review.');
    await form.locator('[name=customer_id]').fill('90123456');
    await hb.locator(`[data-customer-choice="${input.sourceKey}"]`).click();
    await hb.getByRole('button',{name:'Clear Master Data selection',exact:true}).waitFor();
    await form.locator('[name=client_name]').fill('Edited synthetic name');
    await form.locator('[name=village]').fill('Edited synthetic village');
    const clear = hb.getByRole('button',{name:'Clear Master Data selection',exact:true});
    await clear.waitFor(); await snap(hb,'01-selected-mobile');
    await hb.waitForFunction(() => document.getElementById('createSaveState').textContent.includes('Draft saved'));
    await hb.reload(); await hb.locator('#newCaseBtn').click();
    await hb.getByRole('button',{name:'Restore',exact:true}).click();
    await clear.waitFor();
    assert.equal((await form.locator('[name=client_name]').inputValue()).toLowerCase(),'edited synthetic name');
    await clear.click();
    for (const field of ['client_name','customer_id','customer_phone','secondary_phone','branch_region','county','sub_county','village']) {
      assert.equal(await form.locator(`[name=${field}]`).inputValue(), '');
    }
    assert.equal(await form.locator('[name=complaint_description]').inputValue(),'Synthetic receiving-team review.');
    await snap(hb,'02-cleared-mobile');
    await form.locator('[name=customer_id]').fill('90123456');
    await hb.locator(`[data-customer-choice="${input.sourceKey}"]`).click();
    await hb.getByRole('button',{name:'Clear Master Data selection',exact:true}).waitFor();
    await form.locator('[name=complaint_category]').selectOption({label:'Synthetic routing issue'});
    await form.evaluate(node => {for (const name of ['branch_region','sub_county','village']) node.elements[name].value='';});
    await snap(hb,'08-hb-optional-locations-mobile');
    await hb.setViewportSize({width:1280,height:900});
    await hb.evaluate(() => document.documentElement.dataset.miniappColorScheme='dark');
    await snap(hb,'09-hb-optional-locations-desktop-dark');
    await hb.setViewportSize({width:390,height:844});
    await hb.evaluate(() => document.documentElement.dataset.miniappColorScheme='light');
    await hb.locator('#createEvidenceInput').setInputFiles({name:'synthetic.png',mimeType:'image/png',
      buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRZcAAAAASUVORK5CYII=','base64')});
    await hb.evaluate(() => window.__tgMainClick());
    await hb.locator('#detailView:not([hidden])').waitFor();
    await hb.locator('#evidenceList').getByText('Saved; upload pending.',{exact:true}).waitFor();
    const comment = hb.locator('#commentForm [name=comment_text]');
    await comment.fill('Synthetic retained verification findings.');
    await hb.waitForLoadState('networkidle');
    assert.equal(await comment.inputValue(),'Synthetic retained verification findings.');
    assert.equal((await hb.locator('body').innerText()).includes('evidence uploaded'),false);
    assert.equal(await hb.locator('#detailAddressedTo').innerText(),'To JBL');
    assert.equal(await hb.locator('#resolveTab').isVisible(),false);
    assert.equal(await hb.locator('#commentTab').isVisible(),true);
    await snap(hb,'03-hb-reported-mobile');
    const officer = await open(input.officer);
    assert.equal(await officer.locator('#createAddressedTo').innerText(),'To HB');
    assert.equal(await officer.locator('#createBranchField').isVisible(), true);
    for (const name of ['branch_region','sub_county','village']) assert.equal(await officer.locator(`#createCaseForm [name=${name}]`).evaluate(node => node.required), true);
    await officer.locator('#createView [data-back]').click();
    await officer.locator('#caseList .case-row').first().click();
    await officer.locator('#resolveTab').click();
    await officer.locator('#complaintResolutionNote').fill('Synthetic JBL remedy.');
    await officer.evaluate(() => window.__tgMainClick());
    await officer.locator('#detailStatus').filter({hasText:'CLOSED'}).waitFor();
    await snap(officer,'04-jbl-resolved-mobile');
    await officer.setViewportSize({width:1280,height:900}); await snap(officer,'05-jbl-desktop');
    await officer.evaluate(() => document.documentElement.dataset.miniappColorScheme='dark'); await snap(officer,'06-jbl-dark');
    await hb.reload(); await hb.locator('[data-status=resolved]').click(); await hb.locator('#caseList .case-row').first().click();
    await hb.locator('#reopenTab').click();
    await hb.locator('#reopenForm textarea').fill('Synthetic verification found the issue persists.');
    await hb.evaluate(() => window.__tgMainClick());
    await hb.locator('#detailStatus').filter({hasText:'REOPENED'}).waitFor();
    await snap(hb,'07-hb-reopened-mobile');
    assert.deepEqual(errors, []);
    console.log('Real-shell clear, HB creation, JBL resolution and HB reopening passed.');
  } finally {await browser.close();}
}
main().catch(error => {console.error(error);process.exitCode=1;});
