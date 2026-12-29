'use strict';
const fs=require('node:fs'),path=require('node:path');
const {test,expect}=require('playwright/test');
const {mountPortalShell}=require('./fixtures/portal_shell');
const asset=name=>path.resolve(__dirname,'../static/miniapp',name);
const template=fs.readFileSync(path.resolve(__dirname,'../templates/portal/portal.html'),'utf8');
const queue=template.slice(template.indexOf('  <section id="page-fca"'),template.indexOf("  {% if active_screen == 'jbl' %}"));
const editor=fs.readFileSync(path.resolve(__dirname,'../../portal_fca/templates/portal_fca/editor.html'),'utf8');
async function mountQueue(page,theme='light'){
  await mountPortalShell(page,`<main id="content"><div id="portal-screen">${queue}</div></main>${editor}`);
  for(const name of ['components.js','utils.js','portal_dialogs.js','portal_fca.js'])await page.addScriptTag({path:asset(name)});
  await page.evaluate(theme=>{
    const colors=theme==='dark'?{bg_color:'#17171e',secondary_bg_color:'#20202c',text_color:'#fff',hint_color:'#a8a8b3',button_color:'#63a7eb',button_text_color:'#10131a',link_color:'#63a7eb'}:{bg_color:'#f8fafc',secondary_bg_color:'#fff',text_color:'#0f172a',hint_color:'#475569',button_color:'#0284c7',button_text_color:'#fff',link_color:'#0284c7'};
    for(const [key,value]of Object.entries(colors))document.documentElement.style.setProperty('--tg-theme-'+key.replaceAll('_','-'),value);
    document.documentElement.dataset.miniappColorScheme=theme;
    window.listCalls=[];window.toasts=[];window.pendingLists=[];
    window.plans=[{id:'ongoing',reference:'FCA-000002',visit_date:'2026-12-09',status:'ongoing',completed:false,officers:['Training Officer'],hub:'NYERI',appraisal_count:1,collection_count:0,generated_at:'09-Dec-2026 08:17'},
      {id:'closed',reference:'FCA-000001',visit_date:'2026-12-08',status:'closed',completed:false,officers:['Training Officer','Training Colleague'],hub:"MURANG'A, NAKURU, NYERI",appraisal_count:2,collection_count:1,generated_at:'08-Dec-2026 08:36'},
      {id:'future',reference:'FCA-000003',visit_date:'2026-12-10',status:'planned',completed:false,officers:['Training Officer'],hub:'NYERI',appraisal_count:1,collection_count:0,generated_at:'09-Dec-2026 08:40'},
      {id:'complete',reference:'FCA-000004',visit_date:'2026-12-09',status:'closed',completed:true,officers:['Training Colleague'],hub:'NAKURU',appraisal_count:0,collection_count:2,generated_at:'09-Dec-2026 08:50'}];
    PortalFca.init({hasCapability:()=>true,showToast:message=>toasts.push(message),apiFetch:async (url,options)=>{
      const parsed=new URL(url,'http://local.test');
      if(parsed.pathname==='/fca/'){
        const query=Object.fromEntries(parsed.searchParams);listCalls.push(query);
        let all=plans.filter(plan=>!query.date||plan.visit_date===query.date);
        const total=all.length;all=all.filter(plan=>!query.status||plan.status===query.status);
        const offset=(Number(query.page||1)-1)*2;
        const response={ok:true,data:{ok:true,total,items:all.slice(offset,offset+2),more:all.length>offset+2}};
        if(window.holdLists)return new Promise(resolve=>pendingLists.push(()=>resolve(response)));
        if(window.failList)return {ok:false,data:{error:'Synthetic queue unavailable'}};
        return response;
      }
      if(parsed.pathname==='/fca/preview/')return window.failPreview?{ok:false,data:{error:'Synthetic validation error'}}:{ok:true,data:{ok:true,rows:JSON.parse(options.body).rows,html:'<p>Synthetic report</p>',warnings:[]}};
      if(parsed.pathname==='/fca/options/'){
        const query=parsed.searchParams;
        const people=[{id:1,name:'Training Officer'},{id:2,name:'Training Colleague'},{id:3,name:'Training Helper'}];
        const cases=[{id:'alice',name:'Training Alice',national_id:'TEST-1',phone:'0700000001'},{id:'ben',name:'Training Ben',national_id:'TEST-2'}];
        const response={ok:true,data:{ok:true,actor_id:1,officers:people.filter(p=>!query.get('officer_search')||p.name.toLowerCase().includes(query.get('officer_search').toLowerCase())),cases:cases.filter(p=>p.name.toLowerCase().includes((query.get('search')||'').toLowerCase()))}};
        if(window.holdSearch&&(query.has('search')||query.has('officer_search')))return new Promise(resolve=>(window.pendingSearch||=[]).push(()=>resolve(window.failHeldSearch?{ok:false,data:{error:'Old search failed'}}:response)));
        return response;
      }
      if(parsed.pathname==='/fca/ongoing/save/'){
        window.approvalBody=JSON.parse(options.body);
        window.detailOverrides={can_approve:false,report:{rows:[],approval:{name:'TEST MANAGER'}}};
        parsed.pathname='/fca/ongoing/';
      }
      const plan=plans.find(plan=>parsed.pathname===`/fca/${plan.id}/`);
      if(plan){window.openedPlan=plan.id;
        if(window.failDetail)return {ok:false,data:{error:'Synthetic load error'}};
        const response={ok:true,data:{ok:true,fca:{...plan,revision:1,participant_ids:[1],can_edit:!!window.editablePlan,can_complete:!!window.completablePlan,rows:window.planRows||[],report:{rows:[],prepared_by:window.preparedBy||'Training Officer'},...window.detailOverrides},downloads:{},filenames:{},report_hash:'synthetic',html:'<p>Synthetic report</p>'}};
        if(window.holdDetails)return new Promise(resolve=>(window.pendingDetails||=[]).push(()=>resolve(response)));
        return response;}
      throw new Error('Unexpected fixture URL '+url);
    }});
    return PortalFca.load();
  },theme);
}
for(const width of [320,390,1280])for(const theme of ['light','dark'])test(`FCA queue guide ${width} ${theme}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});await mountQueue(page,theme);
  await expect(page.locator('#fca-status-all')).toHaveText('All (4)');
  await expect(page.locator('#fca-filter-label')).toHaveText('All dates');
  expect(await page.evaluate(()=>listCalls[0])).toEqual({page:'1'});
  await expect(page.locator('.fca-list-card')).toHaveCount(2);
  expect(await page.locator('.fca-card-top .badge').evaluateAll(nodes=>new Set(nodes.map(n=>getComputedStyle(n).backgroundColor)).size)).toBe(2);
  await expect(page.locator('.fca-card-reference').first()).toHaveText('FCA-000002');
  await expect(page.locator('.fca-card-date').first()).toHaveText('09-Dec-2026');
  await expect(page.locator('.fca-list-card h3').first()).toHaveText('FCA - TRAINING OFFICER - NYERI');
  expect(await page.evaluate(()=>{
    const card=document.createElement('div');card.className='farmer-card';
    card.innerHTML='<span class="fc-name">Reference title</span>';document.body.append(card);
    const expected=getComputedStyle(card.firstChild),actual=getComputedStyle(document.querySelector('.fca-list-card h3'));
    const same=['fontFamily','fontSize','fontWeight','lineHeight'].every(property=>expected[property]===actual[property]);
    card.remove();return same;
  })).toBe(true);
  await expect(page.locator('.fca-card-footer').first()).toContainText('1 appraisal0 collection');
  const card=page.locator('.fca-list-card').first(),open=card.getByRole('button',{name:'Open FCA-000002',exact:true});
  const bounds=await card.boundingBox(),button=await open.boundingBox();
  expect(button.y).toBeGreaterThan(bounds.y+bounds.height/2);
  const newBounds=await page.locator('#fca-new').boundingBox(),header=await page.locator('#page-fca > header').boundingBox();
  expect(Math.abs(newBounds.x+newBounds.width-header.x-header.width)).toBeLessThan(2);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath(`fca-queue-${width}-${theme}.png`),animations:'disabled'});
  await page.locator('#fca-status-ongoing').click();await expect(page.locator('.fca-list-card')).toHaveCount(1);
  await expect(page.locator('#fca-status-ongoing')).toHaveAttribute('aria-selected','true');
  expect(await page.evaluate(()=>listCalls.at(-1))).toEqual({page:'1',status:'ongoing'});
  await page.locator('#fca-status-closed').focus();await page.keyboard.press('End');
  await expect(page.locator('#fca-status-closed')).toBeFocused();
  await expect(page.locator('.fca-list-card')).toHaveCount(2);
  await expect(page.locator('[data-fca-status="closed"]').last()).toHaveText('Closed · Complete');
  expect(await page.locator('.fca-card-top .badge').evaluateAll(nodes=>new Set(nodes.map(n=>getComputedStyle(n).backgroundColor)).size)).toBe(2);
  await page.keyboard.press('Home');await expect(page.locator('#fca-status-all')).toBeFocused();
  await page.locator('#fca-next').click();await expect(page.locator('.fca-list-card h3').first()).toContainText('TRAINING OFFICER');
  await expect(page.locator('[data-fca-status="planned"]')).toHaveText('Planned');
  await page.locator('#fca-status-ongoing').click();await expect(page.locator('#fca-pages')).toBeHidden();
  await page.getByRole('button',{name:'Open FCA-000002',exact:true}).click();
  expect(await page.evaluate(()=>toasts)).toEqual([]);
  await expect(page.locator('#fca-review')).toBeVisible();expect(await page.evaluate(()=>openedPlan)).toBe('ongoing');
});

for(const width of [320,390,1280])for(const theme of ['light','dark'])test(`FCA detail status and paired actions ${width} ${theme}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});await mountQueue(page,theme);
  await page.evaluate(()=>{window.editablePlan=true;window.completablePlan=true;});
  await page.locator('[data-fca-open]').first().click();
  const panel=page.getByRole('region',{name:'FCA status and actions'});
  await expect(panel).toBeVisible();
  await expect(page.locator('#fca-lifecycle-reference')).toHaveText('FCA-000002 · TRAINING OFFICER');
  await expect(page.locator('#fca-status')).toHaveText('Ongoing');
  await expect(page.locator('#fca-status svg')).toBeVisible();
  const log=page.locator('#fca-log-visits'),complete=page.locator('#fca-complete');
  await expect(log).toHaveAttribute('href','/portal/s/jbl/?fca=ongoing');
  await expect(log).toBeInViewport({ratio:1});await expect(complete).toBeInViewport({ratio:1});
  const left=await log.boundingBox(),right=await complete.boundingBox(),card=await panel.boundingBox();
  expect(card.height).toBeLessThan(180);
  expect((await page.locator('#fca-status').boundingBox()).width).toBeLessThan(140);
  expect((await page.locator('#fca-lifecycle-reference').boundingBox()).width).toBeGreaterThan(100);
  expect(Math.abs(left.y-right.y)).toBeLessThan(1);expect(right.x).toBeGreaterThan(left.x+left.width);
  expect(left.height).toBeGreaterThanOrEqual(44);expect(right.height).toBeGreaterThanOrEqual(44);
  const preview=await page.locator('#fca-preview').boundingBox();
  expect(card.y+card.height).toBeLessThanOrEqual(preview.y);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  await page.screenshot({path:info.outputPath(`fca-detail-${width}-${theme}.png`),animations:'disabled'});
});

for(const state of ['planned','closed','completed','reader'])test(`FCA detail preserves ${state} actions`,async({page})=>{
  await page.setViewportSize({width:320,height:844});await mountQueue(page);
  await page.evaluate(state=>{
    window.editablePlan=state!=='reader'&&state!=='completed';
    window.completablePlan=state==='closed';
    window.preparedBy='Training officer with a deliberately long display name';
    window.detailOverrides={status:state==='completed'?'closed':state==='reader'?'ongoing':state,
      completed_at:state==='completed'?'2026-12-09T10:00:00+03:00':'',completed_by:'Training Officer'};
  },state);
  await page.locator('[data-fca-open]').first().click();
  await expect(page.locator('#fca-lifecycle')).toBeVisible();
  await expect(page.locator('#fca-lifecycle-reference')).toContainText('DELIBERATELY LONG');
  if(state==='completed'||state==='reader'){
    await expect(page.locator('#fca-lifecycle-actions')).toBeHidden();
    await expect(page.locator('#fca-edit')).toBeHidden();
  }else{
    await expect(page.locator('#fca-log-visits')).toBeVisible();
    if(state==='planned')await expect(page.locator('#fca-complete')).toBeHidden();
    else await expect(page.locator('#fca-complete')).toBeVisible();
  }
  if(state==='completed'){
    await expect(page.locator('#fca-status')).toHaveText('Completed');
    await expect(page.locator('#fca-lifecycle-detail')).toHaveText('Completed by TRAINING OFFICER');
  }
  await expect(page.getByRole('button',{name:'Reopen FCA'})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
});

test('Saved FCA opens through a loading state without exposing preparation, and supports retry and close',async({page})=>{
  await mountQueue(page);
  await page.evaluate(()=>window.holdDetails=true);
  await page.getByRole('button',{name:'Open FCA-000002',exact:true}).click();
  await expect(page.locator('#fca-title')).toHaveText('FCA');
  await expect(page.locator('#fca-loading')).toContainText('Loading FCA');
  await expect(page.locator('#fca-fields')).toBeHidden();
  await expect(page.locator('#fca-preview-button')).toBeHidden();
  await page.locator('#fca-close').click();
  await page.evaluate(()=>pendingDetails.shift()());
  await expect(page.locator('#fca-editor')).not.toHaveClass(/open/);
  await page.evaluate(()=>{window.holdDetails=false;window.failDetail=true;});
  await page.getByRole('button',{name:'Open FCA-000002',exact:true}).click();
  await expect(page.locator('#fca-loading')).toContainText('Synthetic load error');
  await expect(page.locator('#fca-fields')).toBeHidden();
  await page.evaluate(()=>window.failDetail=false);
  await page.locator('#fca-open-retry').click();
  await expect(page.locator('#fca-review')).toBeVisible();
  await expect(page.locator('#fca-title')).toBeFocused();
  await expect(page.locator('#fca-file-details,#fca-file-list,#fca-review-status')).toHaveCount(0);
  await page.locator('#fca-close').click();
  await page.evaluate(()=>window.holdDetails=true);
  await page.getByRole('button',{name:'Open FCA-000002',exact:true}).click();
  await expect.poll(()=>page.evaluate(()=>pendingDetails.length)).toBe(1);
  await page.locator('#fca-close').click();
  await page.evaluate(()=>window.holdDetails=false);
  await page.getByRole('button',{name:'Open FCA-000001',exact:true}).click();
  await expect(page.locator('#fca-title')).toContainText('08-Dec-2026');
  await page.evaluate(()=>pendingDetails.shift()());
  await expect(page.locator('#fca-title')).toContainText('08-Dec-2026');
});

test('Clearing an added case or officer also invalidates pending search results',async({page})=>{
  await mountQueue(page);await page.locator('#fca-new').click();
  await expect(page.locator('#fca-fields')).toBeVisible();
  for(const [kind,oldQuery,newQuery]of [['appraisal','Ben','Alice'],['officer','Helper','Colleague']]){
    await page.evaluate(()=>window.holdSearch=true);
    await page.locator(`#fca-${kind}-search`).fill(oldQuery);
    await expect.poll(()=>page.evaluate(()=>window.pendingSearch?.length)).toBe(1);
    await page.evaluate(()=>window.holdSearch=false);
    await page.locator(`#fca-${kind}-search`).fill(newQuery);
    await page.locator(`#fca-${kind}-matches`).getByRole('button',{name:'Add',exact:true}).click();
    await page.evaluate(()=>{window.failHeldSearch=true;pendingSearch.shift()();});
    await expect(page.locator(`#fca-${kind}-search`)).toHaveValue('');
    await expect(page.locator(`#fca-${kind}-matches`)).toBeHidden();
    expect(await page.evaluate(()=>toasts)).toEqual([]);
  }
});

test('FCA additions clear and refocus searches while collection failures and cancellation preserve input',async({page})=>{
  await mountQueue(page);await page.locator('#fca-new').click();
  await expect(page.locator('#fca-fields')).toBeVisible();
  for(const name of ['Alice','Ben']){
    await page.locator('#fca-appraisal-search').fill(name);
    await page.locator('#fca-appraisal-matches').getByRole('button',{name:'Add',exact:true}).click();
    await expect(page.locator('#fca-appraisal-search')).toHaveValue('');
    await expect(page.locator('#fca-appraisal-search')).toBeFocused();
    await expect(page.locator('#fca-appraisal-matches')).toBeHidden();
    await expect(page.locator('#fca-appraisal-clear')).toBeHidden();
  }
  await expect(page.locator('#fca-appraisal-rows .fca-row')).toHaveCount(2);
  for(const name of ['Colleague','Helper']){
    await page.locator('#fca-officer-search').fill(name);
    await page.locator('#fca-officer-matches').getByRole('button',{name:'Add',exact:true}).click();
    await expect(page.locator('#fca-officer-search')).toHaveValue('');
    await expect(page.locator('#fca-officer-search')).toBeFocused();
    await expect(page.locator('#fca-officer-matches')).toBeHidden();
  }
  await expect(page.locator('#fca-officer-count')).toHaveText('3 / 10');
  await page.locator('#fca-collection-tab').click();await page.locator('#fca-collection-search').fill('Alice');
  await page.locator('#fca-collection-matches').getByRole('button',{name:'Add',exact:true}).click();
  await expect(page.locator('#fca-collection-editor-title')).toContainText('TRAINING ALICE');
  await expect(page.locator('#fca-collection-matches')).toBeHidden();
  await page.locator('#fca-collection-cancel').click();
  await expect(page.locator('#fca-collection-search')).toHaveValue('');
  await page.locator('#fca-collection-search').fill('Alice');
  await page.locator('#fca-collection-matches').getByRole('button',{name:'Add',exact:true}).click();
  await page.evaluate(()=>window.failPreview=true);await page.locator('#fca-collection-save').click();
  await expect(page.locator('#fca-collection-editor-message')).toHaveText('Synthetic validation error');
  await expect(page.locator('#fca-collection-search')).toHaveValue('');
  await page.evaluate(()=>window.failPreview=false);await page.locator('#fca-collection-save').click();
  await expect(page.locator('#fca-collection-search')).toHaveValue('');
  await expect(page.locator('#fca-added')).toContainText('TRAINING ALICE');
  await page.locator('#fca-collection-search').fill('Ben');
  await page.getByRole('button',{name:'Edit TRAINING ALICE',exact:true}).click();await page.locator('#fca-collection-save').click();
  await expect(page.locator('#fca-collection-search')).toHaveValue('Ben');
});
for(const width of [320,390,768])test(`FCA collection planning and saved editing at ${width}`,async({page},info)=>{
  await page.setViewportSize({width,height:844});await mountQueue(page,width===320?'dark':'light');
  await page.locator('#fca-new').click();
  await page.locator('#fca-appraisal-search').fill('Alice');
  const appraisalPhone=page.locator('#fca-appraisal-matches a[href="tel:0700000001"]');
  await expect(appraisalPhone).toHaveText('0700000001');
  await page.locator('#fca-appraisal-matches').getByRole('button',{name:'Add',exact:true}).click();
  await expect(page.locator('#fca-appraisal-rows a[href="tel:0700000001"]')).toBeVisible();
  await page.locator('#fca-collection-tab').click();await page.locator('#fca-collection-search').fill('Alice');
  await expect(page.locator('#fca-collection-matches a[href="tel:0700000001"]')).toBeVisible();
  await page.locator('#fca-collection-matches').getByRole('button',{name:'Add',exact:true}).click();
  await expect(page.locator('[data-fca-collection-field="collected"]')).toBeHidden();
  const comments=page.locator('#fca-collection-comments');
  await expect(comments).not.toHaveAttribute('open');
  await comments.locator('summary').click();
  await page.locator('#fca-comments').fill('Internal planning note');
  await comments.locator('summary').click();
  await page.locator('#fca-collection-save').click();
  await expect(page.locator('#fca-collection-rows a[href="tel:0700000001"]')).toBeVisible();
  await page.getByRole('button',{name:'Edit TRAINING ALICE',exact:true}).click();
  await expect(comments).not.toHaveAttribute('open');
  await expect(page.locator('#fca-comments')).toHaveValue('Internal planning note');
  await expect(page.locator('[data-fca-collection-field="collected"]')).toBeHidden();
  await page.locator('#fca-collection-cancel').click();await page.locator('#fca-close').click();
  await page.evaluate(()=>{
    window.editablePlan=true;
    window.planRows=[{kind:'collection',name:'Training Alice',phone:'0700000001',target:'500',collected:'125',comments:'Internal saved note'}];
  });
  await page.locator('[data-fca-open]').first().click();
  await page.locator('#fca-edit').click();
  await page.locator('#fca-date').fill('25-May-2099');
  await page.locator('#fca-collection-tab').click();
  await page.getByRole('button',{name:'Edit TRAINING ALICE',exact:true}).click();
  await expect(page.locator('[data-fca-collection-field="collected"]')).toBeVisible();
  await expect(page.locator('[data-fca-collection-field="collected"]')).toHaveValue('125');
  await expect(comments).not.toHaveAttribute('open');
  await page.locator('[data-fca-collection-field="collected"]').fill('150');
  await page.locator('#fca-collection-save').click();
  await expect(page.locator('#fca-collection-rows')).toContainText('Collected: KES 150');
  await page.getByRole('button',{name:'Edit TRAINING ALICE',exact:true}).click();
  await comments.locator('summary').click();
  await expect(page.locator('#fca-comments')).toHaveValue('Internal saved note');
  await comments.locator('summary').click();
  await expect(page.locator('[data-fca-collection-field="collected"]')).toHaveValue('150');
  await page.screenshot({path:info.outputPath(`collection-edit-${width}.png`),animations:'disabled'});
});

test('FCA queue date filters, empty/error recovery and late requests preserve the chosen status',async({page})=>{
  await page.setViewportSize({width:390,height:844});await mountQueue(page);
  await page.locator('#fca-status-ongoing').click();await expect(page.locator('.fca-list-card')).toHaveCount(1);
  await page.locator('#fca-filter-trigger').click();
  for(const [iso,display]of [['2026-11-23','23-Nov-2026'],['2026-05-25','25-May-2026']]){
    await page.locator('#fca-filter-native-date').evaluate((node,value)=>{node.value=value;node.dispatchEvent(new Event('change',{bubbles:true}));},iso);
    await expect(page.locator('#fca-filter-date')).toHaveValue(display);
  }
  await page.locator('#fca-filter').getByRole('button',{name:'Apply',exact:true}).click();
  await expect(page.locator('#fca-list')).toContainText('No ongoing FCAs for this date.');
  expect(await page.evaluate(()=>listCalls.at(-1))).toEqual({page:'1',date:'2026-05-25',status:'ongoing'});
  await page.getByRole('button',{name:'Remove Visit date filter',exact:true}).click();
  await expect(page.locator('.fca-list-card')).toHaveCount(1);await expect(page.locator('#fca-filter-label')).toHaveText('All dates');
  await page.evaluate(()=>window.holdLists=true);
  await page.locator('#fca-status-closed').click();await page.locator('#fca-status-ongoing').click();
  await expect.poll(()=>page.evaluate(()=>pendingLists.length)).toBe(2);
  await page.evaluate(()=>{pendingLists[1]();pendingLists[0]();window.holdLists=false;});
  await expect(page.locator('.fca-list-card')).toHaveCount(1);await expect(page.locator('.fca-list-card')).toHaveAttribute('data-status','ongoing');
  await page.evaluate(()=>window.failList=true);await page.locator('#fca-status-closed').click();
  await expect(page.locator('#fca-list')).toContainText('Synthetic queue unavailable');await expect(page.locator('#fca-pages')).toBeHidden();
  await page.evaluate(()=>window.failList=false);await page.locator('#fca-list-retry').click();await expect(page.locator('.fca-list-card')).toHaveCount(2);
  await expect(page.locator('#fca-status-closed')).toHaveAttribute('aria-selected','true');
});

test('Manager can approve directly without editing or blocking downloads',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await mountQueue(page,'light');
  await page.evaluate(()=>window.detailOverrides={can_approve:true});
  await page.locator('[data-fca-open]').first().click();
  await expect(page.locator('#fca-downloads')).toBeVisible();
  await expect(page.locator('#fca-edit')).toBeHidden();
  await page.getByRole('button',{name:'Approve FCA'}).click();
  await expect(page.locator('#fca-lifecycle-detail')).toContainText('Approved by TEST MANAGER');
  await expect(page.locator('#fca-approve')).toBeHidden();
  expect(await page.evaluate(()=>window.approvalBody)).toEqual({action:'approve',revision:1});
});
