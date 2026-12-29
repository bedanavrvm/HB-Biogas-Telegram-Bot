'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {test,expect}=require('playwright/test');
const {mountPortalShell,addOfflineStyle}=require('./fixtures/portal_shell');
const root=path.resolve(__dirname,'../..');
const script=fs.readFileSync(path.join(root,'core/static/miniapp/report_email_settings.js'),'utf8');
const style=fs.readFileSync(path.join(root,'core/static/miniapp/report_email_settings.css'),'utf8');

test('Portal daily delivery can compare this month with all of last month',async({page},info)=>{
  await page.setViewportSize({width:360,height:800});
  await mountPortalShell(page,'<section id="settings"></section>');
  await page.addStyleTag({content:style});
  await page.addScriptTag({content:script});
  await page.evaluate(()=>{
    window.confirm=()=>true;
    const data={enabled:true,presets:['pipeline','outcomes','finance'],groups:[{id:1,label:'Training'}],schedules:[],
      period_examples:{monthly:{current:{period:'01/12/2026 – 23/12/2026 09:00 EAT',full:'01/11/2026 – 30/11/2026'}}}};
    MiniAppReportEmailSettings.mount(document.querySelector('#settings'),async payload=>{
      if(payload.action==='save')window.saved=payload;
      return {data};
    },{autoLoad:true});
  });
  await page.getByRole('button',{name:'Add report'}).click();
  await expect(page.getByLabel('Compare against')).toBeHidden();
  await page.locator('[name=preset]').selectOption('outcomes');
  await page.getByLabel('Compare against').selectOption('full');
  await expect(page.locator('#reportPeriodHelp')).toContainText('30/11/2026');
  await page.getByLabel('Report name',{exact:true}).fill('Monthly results');
  await page.getByLabel('Recipients',{exact:true}).fill('synthetic@example.invalid');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath('portal-comparison.png'),fullPage:true});
  await page.getByRole('button',{name:'Save',exact:true}).click();
  expect(await page.evaluate(()=>window.saved)).toMatchObject({comparison:'full',frequency:'daily',coverage:'current',reporting_period:'monthly'});
});

test('Complaint report choices explain the cohort and save the selected preset',async({page},info)=>{
  await page.setViewportSize({width:320,height:800});
  await page.setContent('<section id="settings"></section>');await page.addStyleTag({content:style});await page.addScriptTag({content:script});
  await page.evaluate(()=>{
    window.confirm=()=>true;window.saved=[];
    const data={enabled:true,period_examples:{monthly:{current:{period:'1-Dec-2026 – Today',matched:'1-Nov-2026 – 21-Nov-2026',full:'1-Nov-2026 – 30-Nov-2026'}}},presets:['complaints','cmp_tat','cmp_open'],groups:[{id:1,label:'Synthetic'}],
      preset_options:[{value:'complaints',label:'Summary',description:'Period activity and current open cases.'},
        {value:'cmp_tat',label:'Turnaround performance',description:'First response, action, verification and returns for complaints reported in the period.'},
        {value:'cmp_open',label:'Open-case follow-up',description:'All currently unresolved complaints, including older cases.'}],
      branches_by_group:{'1':[{value:'',label:'All branches'}]},schedules:[]};
    MiniAppReportEmailSettings.mount(document.getElementById('settings'),async payload=>{
      if(payload.action==='save')window.saved.push(payload);
      return {data};
    });
  });
  await page.getByRole('button',{name:'Manage reports'}).click();
  for(const [preset,label,description] of [['complaints','Summary','Period activity'],['cmp_tat','Turnaround performance','First response, action'],['cmp_open','Open-case follow-up','including older cases']]){
    await page.getByRole('button',{name:'Add report'}).click();
    await page.getByRole('combobox',{name:'Report',exact:true}).selectOption(preset);
    await expect(page.locator('#reportPresetHelp')).toContainText(description);
    const team=page.getByLabel('Reporting team');
    await expect(team).toHaveValue('JBL');
    if(preset==='cmp_tat'){
      await team.selectOption('HB');
      await expect(page.locator('select[name=branch]')).toBeHidden();
    }
    await page.getByRole('combobox',{name:'Delivery frequency',exact:true}).selectOption('monthly');
    if(preset==='cmp_open'){
      await expect(page.locator('select[name=comparison]')).toBeHidden();
    }else{
      await expect(page.locator('#reportPeriodHelp')).toContainText('21-Nov-2026');
      await page.getByLabel('Compare against').selectOption('full');
      await expect(page.locator('#reportPeriodHelp')).toContainText('Compared with 1-Nov-2026 – 30-Nov-2026');
    }
    await page.getByRole('combobox',{name:'Delivery frequency',exact:true}).selectOption('yearly');
    await expect(page.locator('#reportPeriodHelp')).toContainText('On January 1');
    await expect(page.locator('#reportPeriodHelp')).toContainText(preset==='cmp_open'?'current open cases':'1-Dec-2026 – Today');
    await page.getByLabel('Report name',{exact:true}).fill(label);
    await page.getByLabel('Recipients',{exact:true}).fill('synthetic@example.invalid');
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.screenshot({path:info.outputPath(`complaint-email-${preset}-320.png`),fullPage:true});
    await page.getByRole('button',{name:'Save',exact:true}).click();
  }
  expect(await page.evaluate(()=>window.saved.map(item=>item.comparison || ''))).toEqual(['full','full','']);
  expect(await page.evaluate(()=>window.saved.map(item=>item.reporting_team))).toEqual(['JBL','HB','JBL']);
  expect(await page.evaluate(()=>window.saved.map(item=>item.preset))).toEqual(['complaints','cmp_tat','cmp_open']);
  expect(await page.evaluate(()=>window.saved.every(item=>item.frequency==='yearly'))).toBe(true);
});

for(const outcome of ['accepted','failed'])test(`Send report automatically checks delivery and shows ${outcome}`,async({page})=>{
  await page.setContent('<section id="settings"></section>');await page.addScriptTag({content:script});
  await page.evaluate(()=>{
    window.confirm=()=>true;window.sent=0;
    const schedule={id:'synthetic-schedule',title:'Synthetic report',frequency:'daily',active:true,recipients:['reports@example.invalid']};
    window.MiniAppReportEmailSettings.mount(document.getElementById('settings'),async p=>{
      if(p.action==='list')return {data:{enabled:true,presets:['pipeline'],groups:[{id:1,label:'Synthetic'}],schedules:[schedule]}};
      if(p.action==='send'){window.sent++;return {data:{message:'Sending report.',delivery_ids:['00000000-0000-4000-8000-000000000001']}};}
      return new Promise(resolve=>window.deliveryStatus=resolve);
    });
  });
  await page.getByRole('button',{name:'Manage reports'}).click();
  await page.getByRole('button',{name:'Send Synthetic report',exact:true}).click();
  await expect(page.getByRole('button',{name:'Send Synthetic report',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'Send Synthetic report',exact:true}).evaluate(b=>b.click());
  expect(await page.evaluate(()=>window.sent)).toBe(1);
  await page.evaluate(outcome=>window.deliveryStatus({data:{deliveries:[{status:outcome,issue:outcome==='failed'?'Check the verified sender and delivery settings in Resend.':''}]}}),outcome);
  await expect(page.getByRole('status')).toHaveText(outcome==='accepted'?'1 accepted by email provider':'Check the verified sender and delivery settings in Resend.');
  await expect(page.getByRole('button',{name:'Send Synthetic report',exact:true})).toBeEnabled();
});

test('Portal Add report opens recipients and cadence in the real Settings shell with delivery disabled',async({page})=>{
  const {mountPortalShell}=require('./fixtures/portal_shell');
  const template=fs.readFileSync(path.join(root,'core/templates/portal/portal.html'),'utf8');
  const section=template.match(/<section id="portal-report-email-settings"[^]*?<\/section>/)[0].replace(' hidden>','>');
  await page.setViewportSize({width:360,height:740});
  await mountPortalShell(page,`<main class="page active">${section}</main>`);
  await page.addScriptTag({content:script});
  await page.addScriptTag({path:path.join(root,'core/static/miniapp/portal_api.js')});
  await page.evaluate(()=>{window.reportRequests=[];window.fetch=async url=>{window.reportRequests.push(url);return new Response(JSON.stringify({ok:true,data:{enabled:false,presets:['pipeline','outcomes','finance'],groups:[{id:1,label:'Synthetic group'}],schedules:[]}}),{status:200,headers:{'Content-Type':'application/json'}});};});
  const source=fs.readFileSync(path.join(root,'core/static/miniapp/portal.js'),'utf8');
  const binding=source.match(/    if \(reportEmail.allowed\) window.MiniAppReportEmailSettings[^]*?\n    if \(el\('portal-report-email-settings'\)\)/)[0].split("\n    if (el(")[0];
  await page.addScriptTag({content:`const reportEmail={allowed:true};const el=id=>document.getElementById(id);const portalApi=window.PortalMiniAppApi;const tg=null;${binding}`});
  await page.getByRole('button',{name:'Manage reports'}).click();
  expect(await page.evaluate(()=>window.reportRequests)).toEqual(['/api/portal/settings/reports/']);
  await page.getByRole('button',{name:'Add report'}).click();
  await expect(page.getByLabel('Recipients',{exact:true})).toBeVisible();
  await expect(page.getByRole('combobox',{name:'Delivery frequency',exact:true})).toBeVisible();
  await expect(page.getByLabel('Time (Nairobi)',{exact:true})).toBeVisible();
  await expect(page.getByRole('combobox',{name:'Group',exact:true})).toHaveCount(0);
  await expect(page.getByRole('combobox',{name:'Branch',exact:true})).toBeVisible();
  await page.screenshot({path:'test-results/portal-add-report-real-settings.png',fullPage:true});
});

test('Add report remains usable without WebView crypto helpers and focuses the editor',async({page})=>{
  await page.setContent('<section id="settings"></section>');
  await page.addScriptTag({content:script});
  await page.evaluate(()=>{
    Object.defineProperty(window.crypto,'randomUUID',{value:undefined,configurable:true});
    Object.defineProperty(window.crypto,'getRandomValues',{value:undefined,configurable:true});
    window.MiniAppReportEmailSettings.mount(document.getElementById('settings'),async()=>({data:{enabled:false,presets:['pipeline'],groups:[{id:1,label:'Synthetic group'}],schedules:[]}}));
  });
  await page.getByRole('button',{name:'Manage reports'}).click();
  await page.getByRole('button',{name:'Add report'}).click();
  await expect(page.getByLabel('Report name',{exact:true})).toBeVisible();
  await expect(page.getByLabel('Report name',{exact:true})).toBeFocused();
});

for(const app of ['portal','tat','complaints']) {
  test(`${app} recipient settings fit mobile and save configured addresses`,async({page})=>{
    for(const width of [320,360,390,430]) {
      await page.setViewportSize({width,height:740});
      if(app==='portal') {
        await mountPortalShell(page,'<div id="portal-screen"><section id="settings" class="portal-settings-card"></section></div>');
      } else {
        const template=fs.readFileSync(path.join(root,`core/templates/${app==='tat'?'tat_tracker':'complaint_cases'}/app.html`),'utf8');
        await page.route(/^https?:\/\//,route=>route.abort());
        await page.setContent(`<body><main class="${app==='tat'?'tat-app':'complaint-app'}"><section id="settings" class="${app==='tat'?'form-card':'panel'}"></section></main></body>`);
        for(const match of template.matchAll(/<link[^>]+static 'miniapp\/([^']+\.css)'/g))await addOfflineStyle(page,match[1]);
      }
      await page.addScriptTag({content:script});
      await page.evaluate(app=>{
        window.confirm=()=>true;
        window.calls=[];
        const config={enabled:true,presets:[app==='portal'?'pipeline':app==='tat'?'tat':'complaints'],groups:[{id:1,label:'Synthetic test group'}],schedules:[]};
        window.MiniAppReportEmailSettings.mount(document.getElementById('settings'),async payload=>{window.calls.push(payload);return {data:config};});
      },app);
      await page.getByRole('button',{name:'Manage reports'}).click();
      await page.getByRole('button',{name:'Add report'}).click();
      await page.getByRole('combobox',{name:app==='complaints'?'Delivery frequency':'Frequency',exact:true}).selectOption('yearly');
      await expect(page.locator('#reportPeriodHelp')).toContainText('On January 1');
      await page.getByLabel('Report name',{exact:true}).fill('Synthetic report');
      await page.getByLabel('Recipients',{exact:true}).fill('first@example.invalid\nsecond@example.invalid');
      await page.getByLabel('Active',{exact:true}).check();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      await page.screenshot({path:`test-results/${app}-email-settings-${width}.png`,fullPage:true});
      await page.getByRole('button',{name:'Save',exact:true}).click();
      await expect(page.locator('#settings').getByRole('status')).toHaveText('Report settings saved.');
      expect(await page.evaluate(()=>window.calls.at(-1).recipients)).toEqual(['first@example.invalid','second@example.invalid']);
      expect(await page.evaluate(()=>window.calls.at(-1).active)).toBe(true);
      expect(await page.evaluate(()=>window.calls.at(-1).frequency)).toBe('yearly');
    }
  });
}

test('Save is single flight and preserves editor on failure',async({page})=>{
  await page.setContent('<section id="settings"></section>');await page.addScriptTag({content:script});
  await page.evaluate(()=>{
    window.confirm=()=>true;window.saveCalls=0;
    window.MiniAppReportEmailSettings.mount(document.getElementById('settings'),async p=>{
      if(p.action==='list')return {data:{enabled:false,presets:['complaints'],groups:[{id:1,label:'Test'}],schedules:[]}};
      window.saveCalls++;return new Promise((_,reject)=>window.fail=()=>reject(new Error('Synthetic connection lost')));
    });
  });
  await page.getByRole('button',{name:'Manage reports'}).click();await page.getByRole('button',{name:'Add report'}).click();
  await page.getByLabel('Report name',{exact:true}).fill('Test');await page.getByLabel('Recipients',{exact:true}).fill('reports@example.invalid');
  await page.getByRole('button',{name:'Save',exact:true}).click();await expect(page.getByRole('button',{name:'Save',exact:true})).toBeDisabled();
  await page.getByRole('button',{name:'Save',exact:true}).evaluate(b=>b.click());
  expect(await page.evaluate(()=>window.saveCalls)).toBe(1);
  await page.evaluate(()=>window.fail());
  await expect(page.getByLabel('Recipients',{exact:true})).toHaveValue('reports@example.invalid');
  await expect(page.getByRole('status')).toHaveText('Synthetic connection lost');
});

test('Complaints header settings closes with Back and preserves the report editor',async({page})=>{
  const {initData}=require('./fixtures/local_mcp_fixtures.js');
  const template=fs.readFileSync(path.join(root,'core/templates/complaint_cases/app.html'),'utf8')
    .replace('{% include "complaint_cases/lucide_icons.html" %}',fs.readFileSync(path.join(root,'core/templates/complaint_cases/lucide_icons.html'),'utf8'))
    .replace("{% static 'miniapp/jawabu-logo.png' %}",`data:image/png;base64,${fs.readFileSync(path.join(root,'core/static/miniapp/jawabu-logo.png')).toString('base64')}`)
    .replace(/\{%[^]*?%\}/g,'').replace(/<script[^]*?<\/script>/g,'').replace(/<link[^>]+>/g,'');
  await page.setViewportSize({width:320,height:740});await page.setContent(template);
  for(const asset of ['base.css','complaint_cases.css','report_email_settings.css','miniapp_recovery.css'])await page.addStyleTag({path:path.join(root,'core/static/miniapp',asset)});
  await page.evaluate(initData=>{
    const app={initData,BackButton:{onClick(fn){window.back=fn;},show(){},hide(){}},onEvent(){}};
    window.MiniAppUtils={initTelegram:()=>app,setCloseProtection(){},haptic(){}};
    window.ComplaintCasesMiniAppApi={async postJson(route){
      if(route==='bootstrap/')return {data:{actor:{name:'Synthetic IT',role:'IT',capabilities:['complaint.queue.view']},counts:{},branches:[],categories:[],category_catalogue:[]}};
      if(route==='settings/recovery/')return {data:{items:[],pagination:{page:1,pages:1,total:0}}};
      if(route==='settings/reports/')return {data:{enabled:false,presets:['complaints'],groups:[{id:1,label:'Synthetic group'}],schedules:[]}};
      return {cases:[],pagination:{page:1,pages:1,total:0},start_index:0};
    }};
  },initData);
  await page.addScriptTag({content:script});
  await page.addScriptTag({path:path.join(root,'core/static/miniapp/miniapp_recovery.js')});
  await page.addScriptTag({path:path.join(root,'core/static/miniapp/complaint_cases.js')});
  for(const width of [320,360,390,430]) {
  await page.setViewportSize({width,height:740});
  const brand=await page.locator('.app-brand').boundingBox();
  const refresh=await page.locator('#refreshBtn').boundingBox();
  const settings=await page.locator('#complaintSettingsBtn').boundingBox();
  expect(settings.x).toBeGreaterThan(brand.x+brand.width-1);
  expect(Math.abs(refresh.y-settings.y)).toBeLessThan(2);
  expect(refresh.x+refresh.width).toBeGreaterThan(width-20);
  expect(Math.abs(refresh.y+refresh.height/2-(brand.y+brand.height/2))).toBeLessThan(3);
  await page.screenshot({path:`test-results/complaints-header-settings-${width}.png`});
  }
  await page.setViewportSize({width:320,height:740});
  await page.locator('#complaintSettingsBtn').click();await expect(page.locator('#settingsView')).toBeVisible();
  await page.locator('[aria-controls=complaintRecovery]').click();
  await expect(page.locator('#complaintRecovery')).toContainText('No updates need attention.');
  await page.locator('#complaintReportSettingsLink').click();await page.getByRole('button',{name:'Add report'}).click();
  await page.getByLabel('Recipients',{exact:true}).fill('reports@example.invalid');
  await page.screenshot({path:'test-results/complaints-settings-sheet-320.png'});
  await page.evaluate(()=>window.back());await expect(page.locator('#settingsView')).toBeHidden();
  await expect(page.locator('#complaintSettingsBtn')).toBeFocused();
  await page.locator('#complaintSettingsBtn').click();await expect(page.getByLabel('Recipients',{exact:true})).toHaveValue('reports@example.invalid');
  await page.keyboard.press('Escape');await expect(page.locator('#settingsView')).toBeHidden();
});
