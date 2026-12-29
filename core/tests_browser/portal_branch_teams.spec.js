const fs = require('node:fs');
const path = require('node:path');
const {test, expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');

test('IT previews and activates branch routing on mobile', async ({page},info) => {
  const template = fs.readFileSync(path.resolve(__dirname,'../templates/portal/portal.html'),'utf8');
  await page.setViewportSize({width:360,height:820});
  await mountPortalShell(page,template.slice(template.indexOf('<section id="page-settings"'),
    template.indexOf('<!-- Farmer detail sheet -->')).replace(/{%[^]*?%}/g,''));
  for (const file of ['portal_branch_teams','portal_alerts'])
    await page.addScriptTag({path:path.resolve(__dirname,'../static/miniapp/'+file+'.js')});
  await page.evaluate(async()=>{
    const data = {edit:true,group:'1',groups:{1:'Training'}, branches:{East:'East'}, counties:{X:'Central'},
      exceptions:{Y:'West / Eastside'}, managers:{1:{name:'TRAINING MANAGER',branches:['']}},
      officers:{2:{name:'TRAINING OFFICER',branches:['east']}},policy:{enabled:false,version:0,teams:[]}};
    const ok = value=>({ok:true,data:{ok:true,data:value}});
    await PortalAlerts.mount({escapeHtml:String,showToast:console.error,apiFetch:async()=>ok({channels:[]}),
      post:async body=>{
        if(body.action==='teams_preview') return ok({excluded:[],unassigned:2,uncovered:0,unmapped:['West'],token:'preview'});
        if(body.action==='teams_activate') {
          window.activation=body;
          return ok({...data,policy:{enabled:true,version:1,teams:body.teams},cases:[
            {reference:42,revision:3,name:'TRAINING CASE',county:'Central',suggestion:'East'}
          ],total:1,offset:0});
        }
        if(body.action==='teams_assign') {
          window.assignment=body;
          return ok({cases:[],total:0,offset:0});
        }
        return ok(data);
      }});
  });
  await page.locator('#portal-settings-tabs').getByText('Teams').click();
  const panel=page.locator('#portal-branch-teams');
  await panel.getByText('Add branch').click();
  await panel.getByLabel('Head of Rural').selectOption('1');
  await panel.getByLabel('TRAINING OFFICER').check();
  await panel.getByLabel('Counties',{exact:true}).selectOption('X');
  await panel.getByText('Preview routing').click();
  await expect(panel.getByText('Activate routing')).toBeVisible();
  await panel.getByLabel('Constituency exceptions').selectOption('Y');
  await expect(panel.getByText('Activate routing')).toHaveCount(0);
  await panel.getByText('Preview routing').click();
  await expect(panel.evaluate(el=>el.scrollWidth<=el.clientWidth)).resolves.toBeTruthy();
  await panel.screenshot({path:info.outputPath('routing.png')});
  await panel.getByText('Activate routing').click();
  await expect(panel.getByText('Branch routing · Active')).toBeVisible();
  expect(await page.evaluate(()=>window.activation.teams)).toEqual([
    {branch:'East', manager:'1', officers:['2'], counties:['X'], exceptions:['Y']}]);
  const review=panel.locator('#team-review');
  await review.getByText('JBL-42',{exact:false}).click();
  await review.getByLabel('Branch').selectOption('East');
  await review.getByLabel('Reason').fill('Verified location');
  await review.getByText('Assign branch').click();
  await expect(review.getByText('Unassigned · 0')).toBeVisible();
  expect(await page.evaluate(()=>window.assignment)).toMatchObject({
    group:'1', version:1, reference:42, revision:3, branch:'East', reason:'Verified location'
  });
});
