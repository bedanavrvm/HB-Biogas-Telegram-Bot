const fs = require('node:fs');
const path = require('node:path');
const { test, expect } = require('playwright/test');
const { mountPortalShell } = require('./fixtures/portal_shell');

test('Portal package editor saves terms and keeps unknown amounts blank', async ({page}, info) => {
  const template = fs.readFileSync(path.resolve(__dirname, '../templates/portal/portal.html'), 'utf8');
  const panel = template.match(/<details id="portal-packages"[\s\S]*?<\/details>/)[0];
  await page.setViewportSize({width:360,height:820});
  await mountPortalShell(page, '<section id="page-settings" class="page active">'+panel+'</section>');
  await page.addScriptTag({path:path.resolve(__dirname,'../static/miniapp/portal_packages.js')});
  await page.evaluate(() => {
    const packages = {new49:{name:'NEW BIOGAS 49K',supplier:49000,base:49000,discount:4500,
      promo:0,insurance:1,version:'base-1',instalments:{3:15820,6:8405,9:6000,15:4000,18:3500,24:2875}}};
    window.confirm = () => true;
    window.PortalPackages.init({state:{},showToast(){},setButtonLoading(){},apiFetch:async (url,opts) => {
      if (opts) {
        window.saved = JSON.parse(opts.body);
        packages[window.saved.key] = {...window.saved.terms,active:window.saved.active,version:'portal-1'};
      }
      return {ok:true,data:{ok:true,packages}};
    }});
  });
  await page.getByText('Payment packages').click();
  await expect(page.getByLabel('12 mo',{exact:true})).toHaveValue('');
  await page.screenshot({path:info.outputPath('packages.png')});
  expect(await page.locator('#package-editor').evaluate(n=>n.scrollWidth<=n.clientWidth)).toBe(true);
  await page.getByText('Other periods').click();
  await page.getByLabel('7 mo',{exact:true}).fill('7500');
  await page.getByLabel('Supplier price').fill('49500');
  await page.getByText('Save package').click();
  expect(await page.evaluate(()=>window.saved.terms.supplier)).toBe(49500);
  expect(await page.evaluate(()=>window.saved.terms.instalments[12])).toBeUndefined();
  await expect(page.getByLabel('7 mo',{exact:true})).toHaveValue('7500');
  await page.locator('#package-picker').selectOption('');
  await expect(page.getByLabel('Product name')).toHaveValue('');
  await expect(page.locator('[name=kind]')).toBeEnabled();
});
