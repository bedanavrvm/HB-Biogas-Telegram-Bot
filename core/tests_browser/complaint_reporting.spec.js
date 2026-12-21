'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { test, expect } = require('playwright/test');
const root = path.resolve(__dirname, '../..');
const asset = name => path.join(root, 'core/static/miniapp', name);
const { initData } = require('./fixtures/local_mcp_fixtures.js');

async function openReport(page, {entry='', reportAccess=true}={}) {
  const template = fs.readFileSync(path.join(root, 'core/templates/complaint_cases/app.html'), 'utf8')
    .replace('{% include "complaint_cases/lucide_icons.html" %}', fs.readFileSync(path.join(root, 'core/templates/complaint_cases/lucide_icons.html'), 'utf8'))
    .replace("{% static 'miniapp/jawabu-logo.png' %}", `data:image/png;base64,${fs.readFileSync(asset('jawabu-logo.png')).toString('base64')}`)
    .replace(/{#[\s\S]*?#}/g, '').replace(/{%[^%]*%}/g, '')
    .replace(/<script[^>]*>[\s\S]*?<\/script>/g, '').replace(/<link[^>]*>/g, '');
  if (entry) {
    await page.route('http://127.0.0.1/email-report-entry**', route=>route.fulfill({contentType:'text/html',body:template}));
    await page.goto('http://127.0.0.1/email-report-entry'+entry);
  } else await page.setContent(template);
  await page.addStyleTag({ path: asset('base.css') });
  await page.addStyleTag({ path: asset('components.css') });
  await page.addScriptTag({ path: asset('components.js') });
  await page.addStyleTag({ path: asset('vendor-ag-grid-community-36.1.0.min.css') });
  await page.addStyleTag({ path: asset('vendor-ag-grid-theme-quartz-36.1.0.min.css') });
  await page.addStyleTag({ path: asset('complaint_cases.css') });
  await page.evaluate(initData => {
    document.body.dataset.groupId = '-100-synthetic-report';
    const app = { initData, BackButton: { onClick() {}, show() {}, hide() {} }, onEvent() {} };
    window.MiniAppUtils = { initTelegram: () => app, setCloseProtection() {}, haptic() {}, bindMiniAppTheme(_app, handler) {window.__reportThemeChanged=handler;} };
    window.__reportQueries = [];
    const summary = { total: 12, pending: 8, resolved: 4, time_granularity: 'month',
      filter_options: { branches:[{label:'Training branch',count:12}], categories:[{label:'A long synthetic complaint category used to check wrapping',count:12}] },
      overview:{basis:'reported',counts:{all:12,active:8,closed:4,waiting:8,waiting_overdue:2,overdue:2,band_within:6,band_late3:2,
        accepted:3,rejected:1,repeat:1,eligible:4,met:3,missed:1,response_eligible:12,unanswered:9},
        categories:[{label:'A long synthetic complaint category used to check wrapping',all:12,repeat:1,samples:4,hours:30,eligible:4,missed:1}],
        branches:[{label:'Training branch',active:8,overdue:2,verification:0,eligible:4,met:3}],
        times:{action:[30,4],response_time:[184.53,3],interval:[72,1]},
        periods:[{label:'2026-09',received:12,resolved:4,backlog:8,values:{action:[30,4],verification_time:[4,4],total_time:[34,4],response_time:[184.53,3]}}],
        points:[{id:'one',metric:'action',reference:'CMP-1',date:'2026-09-23',hours:0.2,target:120,met:true}]} };
    window.ComplaintCasesMiniAppApi = {
      async postJson(route, payload) {
        if (route === 'bootstrap/') return { data: { actor:{name:'Training IT',role:'IT',capabilities:['complaint.queue.view','complaint.reports.view','complaint.case.export']},counts:{},branches:[],categories:[],category_catalogue:[] } };
        if (route === 'cases/') return {cases:[],pagination:{page:1,pages:1,total:0},start_index:0};
        window.__reportQueries.push({route,payload}); return {};
      },
      async getJson(route, params) {
        window.__reportQueries.push({route,params});
        if(route === 'reports/summary/') return summary;
        const count=params.metric ? 4 : 12;
        return {results:Array.from({length:count},(_,index)=>({complaint_id:`CMP-TRAIN-${index+1}`,date_reported:'2026-09-12T08:00:00+03:00',status:index<4?'CLOSED':'OPEN',customer_name:`Training customer ${index+1}`,customer_id:'000000',phone_number:'0700000000',branch_region:'Training branch',complaint_category:'Synthetic product issue',days_open:4,resolution_hours:index<4?30:null,hb_response_hours:5,first_response_hours:5,addressed_to_label:'HomeBiogas'})),count,page:1,page_size:50};
      },
    };
  }, initData);
  if (!reportAccess) await page.evaluate(()=>{
    const original=ComplaintCasesMiniAppApi.postJson;
    ComplaintCasesMiniAppApi.postJson=async(route,payload)=>{
      const result=await original(route,payload);
      if(route==='bootstrap/') result.data.actor.capabilities=['complaint.queue.view'];
      return result;
    };
  });
  await page.addScriptTag({ path: asset('vendor-chartjs-4.5.1.umd.min.js') });
  await page.addScriptTag({ path: path.join(root, 'node_modules/ag-grid-community/dist/ag-grid-community.min.js') });
  await page.addScriptTag({ path: asset('complaint_report_charts.js') });
  await page.addStyleTag({ path: asset('report_email_export.css') });
  await page.addScriptTag({ path: asset('report_email_export.js') });
  await page.addScriptTag({ path: asset('complaint_cases.js') });
  if (!reportAccess) return;
  if (!entry) {
    await expect(page.locator('#globalWorkspaceBtn')).toBeVisible();
    await page.locator('#globalWorkspaceBtn').click();
  } else await expect(page.locator('#globalView')).toBeVisible();
  await expect(page.locator('#globalResultCount')).toHaveText(entry.includes('metric=')?'4 complaints found':'12 complaints found');
}

test('complaint Excel uses a visible fallback for blank filename metadata',async({page})=>{
  await openReport(page);
  await page.evaluate(()=>{
    const original=ComplaintCasesMiniAppApi.postJson;
    ComplaintCasesMiniAppApi.postJson=async(route,payload)=>route==='global/export/'
      ? {download_url:'https://miniapp.test/complaints.xlsx',filename:'   '}:original(route,payload);
    const app=MiniAppUtils.initTelegram();
    app.platform='android';
    window.__nativeDownloads=[];
    app.downloadFile=(params,callback)=>{__nativeDownloads.push(params);callback(true);};
  });
  await page.locator('#exportResultsBtn').click();
  await page.getByRole('button',{name:'Download filtered',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>__nativeDownloads.length)).toBe(1);
  expect(await page.evaluate(()=>__nativeDownloads[0].file_name)).toBe('complaints.xlsx');
  await expect(page.locator('#downloadFilename')).toHaveText('complaints.xlsx');
});

test('JBL and HB report sources stay separate and HB exports from Data Overview', async ({page}, info) => {
  await openReport(page);
  await expect(page.locator('[data-reporting-team=JBL]')).toHaveAttribute('aria-pressed','true');
  await page.evaluate(() => {
    const api=ComplaintCasesMiniAppApi, originalGet=api.getJson, originalPost=api.postJson;
    api.getJson=async(route,params)=>{
      const result=await originalGet(route,params);
      if(params.reporting_team!=='HB')return result;
      if(route==='reports/summary/')return {...result,total:2,pending:2,resolved:0,
        by_category:result.by_category.map(row=>({...row,count:2})),activity:[{label:'2026-09',received:2,resolved:0}],
        reported_outcomes:[{label:'2026-09',closed:0,open:2}],open_age:[{key:'under_3',label:'Under 3 days',count:2}],
        timing:{median_resolution_hours:null,on_time_percent:null,resolution_count:0,on_time:0,late:0,response_count:0,response_unavailable:2},
        resolution_trend:[],response_trend:[],resolution_by_category:[],returns:[]};
      return {...result,count:2,results:result.results.slice(0,2).map(row=>({...row,status:'OPEN',resolution_hours:null,first_response_hours:null,hb_response_hours:null,customer_name:'HB reported customer',addressed_to_label:'JBL'}))};
    };
    api.postJson=async(route,payload)=>{
      if(route==='global/export/'){window.__hbExportPayload=payload;return {download_url:'https://miniapp.test/hb.xlsx',filename:'HB-to-JBL-Complaints.xlsx'};}
      return originalPost(route,payload);
    };
    const app=MiniAppUtils.initTelegram();app.platform='android';
    window.__nativeDownloads=[];app.downloadFile=(params,callback)=>{__nativeDownloads.push(params);callback(true);};
  });
  await page.locator('[data-reporting-team=HB]').click();
  await expect(page.locator('#globalResultCount')).toHaveText('2 complaints found');
  await expect(page.locator('[data-reporting-team=HB]')).toHaveAttribute('aria-pressed','true');
  expect((await page.evaluate(()=>__reportQueries.filter(item=>item.params?.reporting_team==='HB'))).length).toBeGreaterThanOrEqual(2);
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:info.outputPath('hb-report-mobile-light.png'),fullPage:true});
  await page.setViewportSize({width:1280,height:900});
  await page.evaluate(()=>document.documentElement.dataset.miniappColorScheme='dark');
  await page.screenshot({path:info.outputPath('hb-report-desktop-dark.png'),fullPage:true});
  await page.locator('#exportResultsBtn').click();
  await page.getByRole('button',{name:'Download filtered',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>__nativeDownloads.length)).toBe(1);
  expect(await page.evaluate(()=>__hbExportPayload.export_scope)).toBe('report');
  expect(await page.evaluate(()=>__hbExportPayload.reporting_team)).toBe('HB');
  await expect(page.locator('#downloadResult')).toBeVisible();
});

test('Email attention link opens scoped late resolutions after authentication',async({page})=>{
  await openReport(page,{entry:'?view=reports&branch=Training%20branch&date_from=2026-10-05&date_to=2026-10-11&date_basis=resolved&metric=late'});
  const query=await page.evaluate(()=>window.__reportQueries.filter(item=>item.route==='reports/data/').at(-1).params);
  expect(query).toMatchObject({branch:'Training branch',metric:'late',date_basis:'resolved',date_from:'2026-10-05',date_to:'2026-10-11'});
  await expect(page.locator('#complaintChartSelection')).toHaveText('Late resolutions ×');
});

test('Email report link does not grant report access',async({page})=>{
  await openReport(page,{entry:'?view=reports&metric=late',reportAccess:false});
  await expect(page.locator('#globalView')).toBeHidden();
  expect(await page.evaluate(()=>window.__reportQueries.length)).toBe(0);
});

test('graph drill-down reveals only the winning successful table request',async({page})=>{
  await openReport(page);
  await page.evaluate(()=>{
    const original=ComplaintCasesMiniAppApi.getJson;
    window.__reveals=[];
    document.getElementById('complaintReportGrid').scrollIntoView=options=>__reveals.push(options);
    window.__pendingTables=[];
    ComplaintCasesMiniAppApi.getJson=(route,...args)=>route==='reports/data/'
      ? new Promise((resolve,reject)=>__pendingTables.push({resolve:async()=>resolve(await original(route,...args)),reject}))
      : original(route,...args);
  });
  await showActivity(page);
  const selection=page.locator('[data-complaint-chart="activity"] .chart-drill-controls select');
  await selection.selectOption('1-0');
  await expect.poll(()=>page.evaluate(()=>__pendingTables.length)).toBe(1);
  expect(await page.evaluate(()=>__reveals.length)).toBe(0);
  await selection.selectOption('0-0');
  await expect.poll(()=>page.evaluate(()=>__pendingTables.length)).toBe(2);
  await page.evaluate(()=>__pendingTables[0].resolve());
  expect(await page.evaluate(()=>__reveals.length)).toBe(0);
  await page.evaluate(()=>__pendingTables[1].resolve());
  await expect.poll(()=>page.evaluate(()=>__reveals.length)).toBe(1);
  await expect(page.locator('#complaintReportGrid')).toBeFocused();
});

async function showActivity(page){
  await page.locator('#complaintChartNext').click();
  await page.locator('#complaintChartNext').click();
}

for (const width of [320, 360, 390, 430, 768, 1280]) {
  test(`complaint reports fit ${width}px, carousel and drill-down stay aligned`, async ({ page }, testInfo) => {
    const errors=[];page.on('pageerror',error=>errors.push(error.message));
    await page.setViewportSize({width,height:850});
    await openReport(page);
    for(const dark of [false,true]) {
      await page.evaluate(dark=>{document.documentElement.dataset.miniappColorScheme=dark?'dark':'light';window.__reportThemeChanged();},dark);
      await expect(page.locator('#complaintChartPosition')).toHaveText('1 of 3');
      await expect(page.locator('[data-complaint-chart="position"]')).toBeVisible();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
      if(dark)expect(await page.locator('#complaintReportGrid .ag-root-wrapper').evaluate(node=>getComputedStyle(node).backgroundColor)).not.toBe('rgb(255, 255, 255)');
      await page.screenshot({path:testInfo.outputPath(`report-${width}-${dark?'dark':'light'}.png`),fullPage:true});
    }
    await page.locator('#openComplaintReportFilters').click();
    await expect(page.locator('#globalFilters select[name="date_basis"]')).toBeVisible();
    const heading=await page.locator('#complaintReportFilterSheet .complaint-report-filter-head').boundingBox();
    const close=await page.locator('#closeComplaintReportFilters').boundingBox();
    expect(heading.x+heading.width-close.x-close.width).toBeLessThan(16);
    expect(Math.abs(heading.y+heading.height/2-close.y-close.height/2)).toBeLessThan(8);
    await page.screenshot({path:testInfo.outputPath(`filters-${width}.png`)});
    await page.locator('#closeComplaintReportFilters').click();
    await showActivity(page);
    const activity=page.locator('[data-complaint-chart="activity"]');
    await activity.locator('select').last().selectOption('1-0');
    await expect(activity.getByRole('button',{name:'Show cases'})).toHaveCount(0);
    await expect(page.locator('#complaintChartSelection')).toContainText('Closed');
    const pill=await page.locator('#complaintChartSelection').boundingBox(), search=await page.locator('.report-search').boundingBox();
    expect(pill.y+pill.height).toBeLessThanOrEqual(search.y);
    await expect(page.locator('#globalResultCount')).toHaveText('4 complaints found');
    await expect(page.locator('#complaintReportGrid')).toBeFocused();
    expect(await page.evaluate(()=>window.__reportQueries.filter(x=>x.route==='reports/data/').at(-1).params)).toMatchObject({date_basis:'closures',metric:'closures',date_from:'2026-09-01',date_to:'2026-09-30'});
    await page.locator('#exportResultsBtn').click();
    await expect(page.locator('#miniapp-excel-dialog')).toBeVisible();
    expect(await page.evaluate(()=>window.__reportQueries.filter(x=>x.route==='reports/data/').at(-1).params.metric)).toBe('closures');
    await page.getByRole('button', { name: 'Close download options' }).click();
    await expect(page.locator('#exportResultsBtn')).toBeFocused();
    await page.locator('#complaintChartSelection').click();
    await expect(page.locator('#globalResultCount')).toHaveText('12 complaints found');
    await page.evaluate(()=>{
      const form=document.getElementById('globalFilters');
      form.elements.date_mode.value='custom';form.elements.date_from.value='2026-09-10';form.elements.date_to.value='2026-09-20';
      form.dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}));
    });
    await expect(page.locator('#globalResultCount')).toHaveText('12 complaints found');
    await activity.locator('select').last().selectOption('0-0');
    await expect(page.locator('#globalResultCount')).toHaveText('4 complaints found');
    expect(await page.evaluate(()=>window.__reportQueries.filter(x=>x.route==='reports/data/').at(-1).params)).toMatchObject({date_from:'2026-09-10',date_to:'2026-09-20'});
    for (const panel of ['performance','insights']){
      await page.locator('[data-overview-tab="'+panel+'"]').click();
      for (let i=0;i<4;i++){
        await expect(page.locator('#complaintChartPosition')).toHaveText((i+1)+' of 4');
        const slide=page.locator('[data-complaint-chart]:visible');
        await expect(slide).toHaveCount(1);
        for(const dark of [false,true]){
          await page.evaluate(dark=>{document.documentElement.dataset.miniappColorScheme=dark?'dark':'light';window.__reportThemeChanged();},dark);
          expect(await slide.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
        }
        if(i<3)await page.locator('#complaintChartNext').click();
      }
    }
    await page.locator('#complaintChartPrevious').click();
    await page.locator('#complaintChartPrevious').click();
    await page.screenshot({path:testInfo.outputPath(`category-time-${width}.png`)});
    expect(errors).toEqual([]);
  });
}

test('empty timing charts remain honest and keyboard-friendly', async ({page})=>{
  await openReport(page);
  await page.evaluate(()=>window.ComplaintReportCharts.render({timing:{}},{onSelect(){},formatPeriod:value=>value}));
  await expect(page.locator('[data-complaint-chart="resolution"] .chart-state')).toHaveText('Timing unavailable for this period.');
  await expect(page.locator('[data-complaint-chart="response"] .chart-state')).toHaveText('Timing unavailable for this period.');
  await expect(page.locator('.chart-drill-controls')).toHaveCount(0);
  await page.locator('#complaintChartNext').focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#complaintChartPosition')).toHaveText('2 of 3');
});

test('historical report context stays compact and near the end of the table', async ({page})=>{
  await openReport(page);
  const nativeMetric=await page.locator('.metric-action strong').innerText();
  await page.evaluate(()=>{
    const original=ComplaintCasesMiniAppApi.getJson;
    ComplaintCasesMiniAppApi.getJson=async(route,params)=>{
      const result=await original(route,params);
      if(route==='reports/summary/')return {...result,historical:{timing:{median_resolution_hours:48,median_response_hours:null,on_time_percent:null,resolution_count:1,resolution_excluded:849,on_time:0,late:0},resolution_trend:[],response_trend:[],resolution_by_category:[]}};
      if(route==='reports/data/')result.results=result.results.map((row,index)=>({...row,historical:index<2,target_basis:index<2?'current_target_estimate':'captured',timing_note:index<2?'Historical — may be inaccurate; approximate duration from recorded dates; current target estimate.':'Recorded workflow timing',resolution_hours:index===0?null:row.resolution_hours,hb_response_hours:index===0?null:row.hb_response_hours,first_response_hours:index===0?null:row.first_response_hours}));
      return result;
    };
  });
  await page.locator('#openComplaintReportFilters').click();
  await page.locator('[name=include_historical]').check();
  await page.locator('#globalApplyFiltersBtn').click();
  await expect(page.locator('[data-historical-timing]')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('Historical median resolution:');
  await expect(page.locator('.metric-action strong')).toHaveText(nativeMetric);
  const order=await page.evaluate(()=>{
    const api=agGrid.getGridApi(document.getElementById('complaintReportGrid'));
    api.ensureColumnVisible('timing_note','end');
    return api.getColumnState().map(column=>column.colId);
  });
  expect(order.at(-2)).toBe('timing_note');
  await expect(page.locator('.ag-cell[col-id="timing_note"]').nth(0)).toHaveText('Historical · No timing');
  await expect(page.locator('.ag-cell[col-id="timing_note"]').nth(1)).toHaveText('Historical · Estimate');
  await expect(page.locator('.ag-cell[col-id="timing_note"]').nth(2)).toHaveText('App workflow');
  await page.evaluate(()=>agGrid.getGridApi(document.getElementById('complaintReportGrid')).ensureColumnVisible('date_reported','start'));
  await expect(page.locator('.ag-cell[col-id="date_reported"]').first()).toHaveText('12/09/2026');
});

test('complaint report controls use compact icons, a Quarter filter and two KPI rows', async ({page}, info) => {
  await page.setViewportSize({width:320,height:850}); await openReport(page);
  await expect(page.locator('#globalView h2')).toHaveText('Complaints Overview');
  await expect(page.locator('#globalView')).not.toContainText('Read-only organization-wide complaint data');
  await showActivity(page);
  const activity=page.locator('[data-complaint-chart="activity"]');
  await activity.getByLabel('Chart options',{exact:true}).click();
  const line=activity.getByRole('button',{name:'Line chart',exact:true});
  await expect(line.locator('svg')).toHaveCount(1);
  const box=await line.boundingBox(); expect(box.width).toBeLessThanOrEqual(44); expect(box.height).toBeLessThanOrEqual(44);
  const grouping=await activity.locator('#reportGranularity').boundingBox();
  expect(Math.abs(box.y-grouping.y)).toBeLessThan(2);
  await page.screenshot({path:info.outputPath('compact-chart-controls-320.png'),fullPage:true});
  await activity.getByLabel('Chart options',{exact:true}).click();
  await activity.getByLabel('About this chart',{exact:true}).click();
  await expect(activity.locator('.miniapp-chart-help-content')).not.toContainText('Reported vs resolved');
  const kpis=await page.locator('#globalMetrics .metric-card').evaluateAll(nodes=>nodes.map(node=>({text:node.textContent,y:node.getBoundingClientRect().top})));
  expect(kpis).toHaveLength(6); expect(new Set(kpis.map(item=>item.y)).size).toBe(2);
  expect(kpis.map(item=>item.text).join(' ')).toMatch(/Action Time.*On Time/);
  await page.locator('#openComplaintReportFilters').click();
  await page.locator('#globalFilters [name=date_mode]').selectOption('quarter');
  await page.locator('#globalFilters [name=report_year]').fill('2026'); await page.locator('#globalFilters [name=report_quarter]').selectOption('3');
  await page.screenshot({path:info.outputPath('quarter-filters-320.png'),fullPage:true});
  await page.locator('#globalApplyFiltersBtn').click();
  await expect.poll(()=>page.evaluate(()=>__reportQueries.filter(item=>item.route==='reports/data/').at(-1).params)).toMatchObject({date_from:'2026-07-01',date_to:'2026-09-30'});
  await expect(page.locator('#complaintReportCharts')).not.toContainText('Received');
  expect(await page.evaluate(()=>{const c=Chart.getChart(document.getElementById('timeChart'));return c.data.labels;})).toEqual(['01/09/2026']);
});

test('complaint charts show their units on the value axis and in tooltips', async ({page}) => {
  await openReport(page);
  const units = await page.evaluate(() => [...document.querySelectorAll('[data-complaint-chart] canvas')].filter(canvas=>Chart.getChart(canvas)).map(canvas => {
    const chart = Chart.getChart(canvas), horizontal = chart.options.indexAxis === 'y';
    return { key:canvas.closest('[data-complaint-chart]').dataset.complaintChart,
      axis:chart.options.scales[horizontal ? 'x' : 'y']?.title?.text || chart.options.plugins.subtitle?.text,
      tooltip:chart.options.plugins.tooltip.callbacks.label({dataset:chart.data.datasets[0],raw:chart.data.datasets[0].data[0],dataIndex:0}) };
  }));
  for (const item of units) {
    const duration = ['resolution','category_time','response'].includes(item.key);
    expect(item.axis).toBe(duration ? 'Days' : 'Complaint(s)');
    expect(item.tooltip).toMatch(duration ? /[\d.]+d/ : /complaints/);
  }
  expect(units.find(item=>item.key==='response').tooltip).toContain('7.7d');
});

test('actual chart points and series changes immediately select the correct cohort', async ({page}) => {
  await openReport(page);
  await showActivity(page);
  await page.waitForTimeout(200);
  expect(await page.evaluate(()=>Chart.getChart(document.getElementById('timeChart')).data.datasets.map(d=>({label:d.label,data:d.data})))).toEqual([
    {label:'Reported',data:[12]},{label:'Closed',data:[4]},{label:'Backlog',data:[8]},
  ]);
  const point = await page.evaluate(() => {
    const chart=Chart.getChart(document.getElementById('timeChart'));
    const point=chart.getDatasetMeta(1).data[0], rect=chart.canvas.getBoundingClientRect();
    return {x:rect.x+point.x,y:rect.y+point.y};
  });
  await page.mouse.click(point.x,point.y);
  await expect.poll(()=>page.evaluate(()=>__reportQueries.filter(item=>item.route==='reports/data/').at(-1).params.metric)).toBe('closures');
  await page.locator('[data-complaint-chart="activity"] .chart-drill-controls select').selectOption('0-0');
  await expect.poll(()=>page.evaluate(()=>__reportQueries.filter(item=>item.route==='reports/data/').at(-1).params.metric)).toBe('received');
  await page.locator('#complaintChartSelection').click();
  await expect(page.locator('#complaintChartSelection')).toBeHidden();
  expect(await page.evaluate(()=>__reportQueries.filter(item=>item.route==='reports/data/').at(-1).params.metric)).toBeUndefined();
});

for (const width of [320,360,390,430,768,1280]) test(`complaint queue filters share the search row at ${width}px`, async ({page},info)=>{
  await page.setViewportSize({width,height:850}); await openReport(page);
  await page.locator('#reportBackBtn').click();
  await expect(page.locator('#queueView h2')).toHaveCount(0);
  await expect(page.locator('#queueResultCount')).toHaveClass('sr-only');
  await page.evaluate(()=>{
    const post=ComplaintCasesMiniAppApi.postJson;
    ComplaintCasesMiniAppApi.postJson=async(route,payload)=>{
      if(route!=='cases/')return post(route,payload);
      window.__queuePayload=payload;
      return {cases:[],pagination:{page:1,pages:1,total:0},filter_options:{branches:[{label:'Training',count:2}],categories:[{label:'Burner',count:2}]}};
    };
    document.getElementById('complaintSettingsBtn').hidden=false;
  });
  await page.locator('#caseSearch').fill('Training');
  await expect.poll(()=>page.evaluate(()=>window.__queuePayload?.query)).toBe('Training');
  await page.locator('#openComplaintQueueFilters').click();
  await page.locator('#complaintQueueFilters [name=branch]').selectOption('Training');
  await page.locator('#complaintQueueFilters [name=category]').selectOption('Burner');
  await page.getByRole('button',{name:'Apply',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>window.__queuePayload)).toMatchObject({query:'Training',branch:'Training',category:'Burner',page:1});
  await expect(page.locator('#complaintQueueFilterCount')).toHaveText('2');
  for(const dark of [false,true]) {
    await page.evaluate(value=>{document.documentElement.dataset.miniappColorScheme=value?'dark':'light';window.__reportThemeChanged();},dark);
    const search=await page.locator('#caseSearch').boundingBox(),filter=await page.locator('#openComplaintQueueFilters').boundingBox();
    expect(Math.abs(search.y+search.height/2-filter.y-filter.height/2)).toBeLessThan(1);
    expect(filter.x).toBeGreaterThan(search.x+search.width);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.screenshot({path:info.outputPath(`complaint-queue-${width}-${dark?'dark':'light'}.png`),fullPage:true});
    await page.locator('#openComplaintQueueFilters').click();
    await page.screenshot({path:info.outputPath(`complaint-queue-filters-${width}-${dark?'dark':'light'}.png`),fullPage:true});
    await page.keyboard.press('Escape');
    await expect(page.locator('#openComplaintQueueFilters')).toBeFocused();
  }
  await page.locator('#openComplaintQueueFilters').click();
  await page.locator('#resetComplaintQueueFilters').click();
  await expect.poll(()=>page.evaluate(()=>window.__queuePayload)).toMatchObject({branch:'',category:'',query:'Training'});
});

test('Real Complaints envelope sends current result filters without leaving the report',async({page},info)=>{
  await page.setViewportSize({width:390,height:850});await openReport(page);
  const email=await page.locator('#emailResultsBtn').boundingBox();const exportButton=await page.locator('#exportResultsBtn').boundingBox();
  expect(Math.abs(email.y-exportButton.y)).toBeLessThan(4);
  await page.evaluate(()=>{const post=ComplaintCasesMiniAppApi.postJson;ComplaintCasesMiniAppApi.postJson=async(route,payload)=>{
    if(route==='reports/email/'){window.__emailPayload=payload;return {ok:true,status:'accepted',delivery_id:'synthetic'};}return post(route,payload);
  };});
  await page.getByRole('button',{name:'Email report',exact:true}).click();await page.getByLabel('Email address').fill('management@example.invalid');
  await page.screenshot({path:info.outputPath('complaints-real-email-390.png'),fullPage:true});
  await page.getByRole('button',{name:'Send',exact:true}).click();await expect(page.locator('.report-email-dialog [role=status]')).toHaveText('Accepted for delivery.');
  expect(await page.evaluate(()=>window.__emailPayload.group_id)).toBe('-100-synthetic-report');
  await page.getByRole('button',{name:'Close email report'}).click();await expect(page.locator('#globalView')).toBeVisible();
});

test('trend grouping stays synchronized and chart borders match their purpose', async ({page}, info)=>{
  await page.setViewportSize({width:320,height:850});
  await openReport(page);
  await expect(page.locator('.chart-granularity select')).toHaveCount(3);
  for (const [key, grouping] of [['response','week'],['resolution','day'],['activity','month']]) {
    if(key==='response')await page.locator('[data-overview-tab="performance"]').click();
    if(key==='resolution')await page.locator('#complaintChartNext').click();
    if(key==='activity'){
      await page.locator('[data-overview-tab="operations"]').click();
      await showActivity(page);
    }
    await page.locator(`[data-complaint-chart="${key}"]`).getByLabel('Chart options', {exact:true}).click();
    await page.locator(`[data-complaint-chart="${key}"] .chart-granularity select`).selectOption(grouping);
    await expect.poll(()=>page.evaluate(()=>window.__reportQueries.filter(item=>item.route==='reports/summary/').at(-1).params.granularity)).toBe(grouping);
    expect(await page.locator('.chart-granularity select').evaluateAll(nodes=>nodes.map(node=>node.value))).toEqual(Array(3).fill(grouping));
    expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
    await page.screenshot({path:info.outputPath(`${key}-320.png`)});
  }
  const widths = await page.evaluate(()=>Array.from(document.querySelectorAll('[data-complaint-chart] canvas')).flatMap(canvas=>{
    const chart=Chart.getChart(canvas);return chart ? chart.data.datasets.map(dataset=>({type:dataset.type||chart.config.type,width:dataset.borderWidth ?? Chart.defaults.elements.line.borderWidth})) : [];
  }));
  expect(widths.filter(item=>item.type==='bar').every(item=>item.width===0)).toBe(true);
  expect(widths.filter(item=>item.type==='line').every(item=>item.width>0)).toBe(true);
});


test('routing and first response keep the existing report column identity', async ({page}, info) => {
  await openReport(page);
  const response = await page.evaluate(() => {
    const api = agGrid.getGridApi(document.getElementById('complaintReportGrid'));
    const response = api.getColumnDef('hb_response_hours');
    api.ensureColumnVisible('addressed_to_label');
    return {field:response.field,title:response.headerName};
  });
  expect(response).toEqual({field:'first_response_hours',title:'First response'});
  await expect(page.locator('.ag-cell[col-id="addressed_to_label"]').first()).toHaveText('HomeBiogas');
  await expect(page.locator('[data-complaint-chart="response"]')).toHaveAttribute('aria-label','First response time');
  await page.locator('#complaintReportGrid').scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath('complaint-report-routing.png')});
});

test('Current position separates Closed from active and overdue cases',async({page})=>{
  await page.setViewportSize({width:375,height:812});
  await openReport(page);
  const choices=page.getByLabel('Select Current position cases');
  await expect(choices.locator('option').filter({hasText:'Closed'})).toHaveText(['Closed | 4 complaints']);
  const chart=await page.evaluate(()=>Chart.getChart('positionChart').data);
  expect(chart.labels).toEqual(['Opened','Acknowledged','Returned','Actioned','Closed']);
  expect(chart.datasets.map(d=>d.data.at(-1))).toEqual([null,null,4]);
  expect(chart.datasets[2].backgroundColor).toBe('#168354');
  await choices.selectOption({label:'Closed | 4 complaints'});
  await expect.poll(()=>page.evaluate(()=>__reportQueries.filter(q=>q.route==='reports/data/').at(-1).params))
    .toMatchObject({metric:'overview',metric_value:'closed'});
});

test('overview cards, branches and team changes keep the selected register scoped',async({page})=>{
  await openReport(page);
  await page.locator('.metric-overdue').click();
  const filters=()=>page.evaluate(()=>__reportQueries.filter(q=>q.route==='reports/data/').at(-1).params);
  await expect.poll(filters).toMatchObject({metric:'overview',metric_value:'overdue'});
  await page.locator('[data-overview-tab="insights"]').click();
  await page.locator('[data-category-chart="pie"]').click();
  await expect(page.locator('#categoryChart')).toBeVisible();
  for(let i=0;i<3;i++)await page.locator('#complaintChartNext').click();
  await page.getByRole('button',{name:'Training branch Late 2'}).click();
  await expect.poll(filters).toMatchObject({branch:'Training branch',metric_value:'overdue'});
  await page.locator('[data-reporting-team="HB"]').click();
  await expect.poll(filters).toMatchObject({reporting_team:'HB'});
  expect((await filters()).branch).toBeUndefined();
  await expect(page.locator('[data-complaint-chart="branch"]')).toBeHidden();
  await expect(page.locator('#complaintChartPosition')).toHaveText('3 of 3');
});

test('individual resolution dots show the date, target and scaled minutes', async ({page},info)=>{
  await page.setViewportSize({width:320,height:800});
  await openReport(page);
  await page.locator('[data-overview-tab="performance"]').click();
  await page.locator('#complaintChartNext').click();
  const slide=page.locator('[data-complaint-chart="resolution"]');
  await slide.locator('.case-dots').click();
  await expect(slide.locator('.chart-drill-controls option').last()).toContainText('CMP-1 / 23/09/2026 / Action / Target 5d / 12min');
  expect(await page.evaluate(()=>Chart.getChart(document.getElementById('resolutionChart')).options.scales.y.title.text)).toBe('Minutes');
  expect(await page.evaluate(()=>Chart.getChart(document.getElementById('resolutionChart')).scales.x.ticks.map(t=>t.label))).toEqual(['23/09/2026']);
  await page.screenshot({path:info.outputPath('dots.png')});
  await slide.locator('.case-dots').click();
  await expect(slide.locator('.case-dots')).toHaveText('All cases');
});
