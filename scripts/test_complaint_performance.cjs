'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium, expect} = require('playwright/test');

async function main() {
  let raw = ''; for await (const chunk of process.stdin) raw += chunk;
  const input = JSON.parse(raw), origin = new URL(input.origin);
  assert.ok(['127.0.0.1', 'localhost'].includes(origin.hostname));
  const folder = path.resolve('test-results/complaint-performance-native');
  fs.mkdirSync(folder, {recursive:true});
  const browser = await chromium.launch({headless:true}), errors = [], requests = [];
  async function open(proof, entry = '') {
    const context = await browser.newContext({viewport:{width:390,height:844}});
    await context.route('**/*', route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
    await context.addInitScript(value => {
      window.Telegram = {WebApp:{initData:value,colorScheme:'light',themeParams:{},ready(){},expand(){},onEvent(){},
        MainButton:{hide(){},show(){},setText(){},onClick(){},offClick(){}},BackButton:{hide(){},show(){},onClick(fn){window.__tgBack=fn;},offClick(){}}}};
    }, proof);
    await context.setExtraHTTPHeaders({'X-Telegram-Init-Data':proof});
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => requests.push(new URL(request.url()).pathname));
    await page.goto(origin.origin + '/complaints/?group_id=' + input.group + entry);
    return page;
  }
  const reportingAsset = url => /vendor-(ag-grid|chartjs)/.test(url);
  async function visiblePdf(page) {
    const image = page.locator('#mediaViewerContent img');
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate(node => node.naturalWidth)).toBeGreaterThan(100);
    assert.equal(await page.locator('#mediaViewerContent iframe').count(), 0);
    assert.ok((await page.locator('#mediaViewerContent .secure-media-stage').boundingBox()).height > 150);
    await expect(page.getByRole('button', {name:'Next page',exact:true})).toBeInViewport();
    await page.getByRole('button', {name:'Next page',exact:true}).click();
    await expect(page.locator('.secure-media-page-count')).toHaveText('Page 2 / 2');
    await page.getByRole('button', {name:'Zoom in',exact:true}).click();
    await expect(page.locator('.secure-media-stage')).toHaveAttribute('data-zoom', '1.5');
    await page.getByRole('button', {name:'Reset zoom',exact:true}).click();
  }
  try {
    const page = await open(input.officer);
    await expect(page.locator('#caseList .case-row')).toHaveCount(1);
    assert.deepEqual(requests.filter(reportingAsset), []);
    await page.locator('#newCaseBtn').click();
    // A real two-page PDF; only the provider download below is stubbed.
    const pdf = await page.request.post(origin.origin + '/api/complaints/evidence/local-preview/', {
      headers:{'X-Telegram-Init-Data':input.officer}, multipart:{group_id:input.group,
        file:{name:'synthetic.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-invalid-probe')}}});
    assert.equal(pdf.status(), 400);
    const source = Buffer.from(input.pdf, 'base64');
    await page.locator('#createEvidenceInput').setInputFiles({name:'synthetic.pdf',mimeType:'application/pdf',buffer:source});
    await page.locator('#createSelectedEvidence .view-file').click();
    await visiblePdf(page);
    for (const width of [320,390,768]) {
      await page.setViewportSize({width,height:844});
      await expect(page.locator('#mediaViewerClose')).toBeInViewport();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      await page.screenshot({path:path.join(folder, `selected-${width}.png`)});
    }
    await page.locator('#mediaViewerClose').click();
    await expect(page.locator('#createSelectedEvidence li')).toHaveCount(1);
    await page.locator('#createView [data-back]').click();
    await page.locator('#caseList .case-row').click();
    await page.locator('#evidenceList button').click();
    await visiblePdf(page);
    await page.evaluate(() => document.documentElement.dataset.miniappColorScheme='dark');
    await page.screenshot({path:path.join(folder,'saved-dark.png')});
    await page.context().close();

    const reportStart = requests.length;
    const report = await open(input.it, '&view=reports');
    await expect(report.locator('#globalResultCount')).toHaveText('1 complaint found');
    const reportRequests = requests.slice(reportStart);
    assert.equal(reportRequests.filter(url => url === '/api/complaints/cases/').length, 0);
    assert.equal(reportRequests.filter(reportingAsset).length, 5);
    await report.evaluate(() => window.__tgBack());
    await expect(report.locator('#caseList .case-row')).toHaveCount(1);
    await report.locator('#globalWorkspaceBtn').click();
    await expect(report.locator('#globalResultCount')).toHaveText('1 complaint found');
    await expect(report.locator('#complaintReportCharts [data-complaint-chart-slide] canvas').first()).toBeVisible();
    assert.equal(requests.slice(reportStart).filter(reportingAsset).length, 5);
    await report.screenshot({path:path.join(folder,'reports-mobile.png')});
    assert.deepEqual(errors, []);
    console.log('Native PDF pages, zoom, retained selection, mobile layout and lazy reporting passed.');
  } finally {await browser.close();}
}
main().catch(error => {console.error(error);process.exitCode=1;});
