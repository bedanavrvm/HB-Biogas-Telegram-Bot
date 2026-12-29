const fs = require('node:fs');
const path = require('node:path');
const {test, expect} = require('playwright/test');
const {mountPortalShell} = require('./fixtures/portal_shell');

for (const admin of [true,false]) test('Portal routing and private settings, IT '+admin,async ({page},info)=>{
  const template = fs.readFileSync(path.resolve(__dirname,'../templates/portal/portal.html'),'utf8');
  const content = template.slice(template.indexOf('<section id="page-settings"'),template.indexOf('<!-- Farmer detail sheet -->'))
    .replace(/{%[^]*?%}/g,'');
  await page.setViewportSize({width:320,height:780});
  await mountPortalShell(page,content);
  await page.addScriptTag({path:path.resolve(__dirname,'../static/miniapp/portal_alerts.js')});
  await page.evaluate(async admin=>{
    window.sent = [];
    const data = {channels:['dm','email'],groups:{}};
    if(admin) {
      Object.assign(data,{group:'1',groups:{1:'Training'},staff:{1:'TRAINING OFFICER',2:'TRAINING MANAGER'},
        stages:{credit:'Credit decision',revisit:'Rescheduled visit'},branches:['Training branch'],history:[],
        policy:{version:1,scheduled:false,time:'09:00',routes:[],channels:['email'],warning_minutes:0,manager_minutes:0,finance_minutes:1440}});
      for(const id of ['portal-settings-operations-panel','portal-packages','portal-report-email-settings']) document.getElementById(id).hidden=false;
    }
    await PortalAlerts.mount({escapeHtml:String,showToast:()=>{},apiFetch:async()=>({ok:true,data:{ok:true,data}}),
      post:async body=>{
        window.sent.push(body);
        return {ok:true,data:{ok:true,data:{policy:{version:2},history:[],run:{items:[{ready:true,stage:'credit',reference:'JBL-123',issues:['Assign a team']}]}}}};
      }});
  },admin);
  const tab = title=>page.locator('#portal-settings-tabs').getByText(title,{exact:true});
  await expect(page.locator('#portal-private-alerts')).toBeVisible();
  await page.getByText('Save channels').click();
  if(!admin) {
    await expect(tab('Reminders')).toHaveCount(0);
    await expect(tab('Teams')).toHaveCount(0);
    return;
  }
  await tab('Teams').click();
  await page.locator('#add-route').click();
  await page.locator('#portal-routes [name=primary]').selectOption('1');
  await page.locator('#portal-routes [name=manager]').selectOption('2');
  await tab('Targets').click();
  await page.locator('#manager_minutes').fill('30');
  await tab('Teams').click();
  await page.locator('#portal-teams .save-routing').click();
  await expect.poll(()=>page.evaluate(()=>window.sent[1].manager_minutes)).toBe(30);
  await expect(page.locator('#portal-routes [name=manager]')).toHaveValue('2');
  await page.screenshot({path:info.outputPath('teams.png')});
  await tab('Reminders').click();
  await page.locator('#alert-preview').click();
  await expect(page.locator('#alert-results')).toContainText('Assign a team');
  await expect(page.locator('#portal-teams')).toBeHidden();
  await page.screenshot({path:info.outputPath('alerts.png')});
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(320);
  page.once('dialog', d=>d.accept());
  await page.locator('#alert-send').click();
  await expect.poll(()=>page.evaluate(()=>window.sent.at(-1).action)).toBe('send');
});
