(function () {
  'use strict';
  let deps, current = null, rows = [], downloads = {}, reportHash = '', previewBody = '', listPage = 1, dateFilter = '', statusFilter = 'all', listSequence = 0, filterSheet;
  let collectionDraft = null, editingIndex = -1, loadingPlan = false, officerMore = false;
  let filenames = {}, openSequence = 0, opening = null;
  const selected = new Map();
  const officers = new Map();
  const matches = {appraisal: [], collection: [], officer: []};
  const searchSequence = {appraisal: 0, collection: 0, officer: 0};
  const el = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  const displayDate = iso => {if(!iso)return '';const [year,month,day]=iso.split('-');return `${day}-${months[Number(month)-1]}-${year}`;};
  const today = () => new Intl.DateTimeFormat('en-GB',{timeZone:'Africa/Nairobi',day:'2-digit',month:'short',year:'numeric'}).format(new Date()).replaceAll(' ','-');
  const icons = () => window.lucide?.createIcons();
  function isoDate(value) {
    if (!/^\d{2}-[A-Za-z]{3}-\d{4}$/.test(value)) throw new Error('Enter the date as 25-May-2026.');
    const [dayText, monthText, yearText] = value.split('-');
    const day=Number(dayText),month=months.findIndex(name=>name.toLowerCase()===monthText.toLowerCase())+1,year=Number(yearText);
    const date = new Date(Date.UTC(year, month - 1, day));
    if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) throw new Error('Enter a valid date.');
    return `${year}-${String(month).padStart(2,'0')}-${String(day).padStart(2,'0')}`;
  }
  function message(text) { el('fca-message').textContent = text; }
  function dirty() {
    previewBody = '';
    el('fca-generate').disabled = true;
    el('fca-downloads').hidden = true;
  }
  function setCaseTab(kind, focus=false) {
    for (const name of ['appraisal','collection']) {
      const active = name === kind, tab = el(`fca-${name}-tab`);
      tab.setAttribute('aria-selected',String(active));
      tab.tabIndex = active ? 0 : -1;
      tab.classList.toggle('active',active);
      el(`fca-${name}-panel`).hidden = !active;
    }
    if (focus) el(`fca-${kind}-tab`).focus();
  }
  const canEnterCollected = () => Boolean(current?.id) && current.can_edit !== false;
  function describeVisitDate() {
    el('fca-collection-outcomes').hidden = !canEnterCollected();
    renderRows();
  }
  function showLifecycle(generated) {
    el('fca-lifecycle').hidden = !generated;
    el('fca-approve').hidden = !generated || !current?.can_approve;
    el('fca-complete').hidden = !generated || !current?.can_complete;
    if (!generated) return;
    const status = current.completed_at ? 'Completed' : current.status[0].toUpperCase()+current.status.slice(1);
    const icon = current.completed_at ? 'circle-check' : current.status==='closed' ? 'moon' : current.status==='planned' ? 'calendar-clock' : 'clock-3';
    el('fca-status').innerHTML = `<i data-lucide="${icon}" aria-hidden="true"></i><span>${esc(status)}</span>`;
    el('fca-lifecycle-reference').textContent = [current.reference,window.MiniAppUtils.displayName(current.report.prepared_by)].filter(Boolean).join(' \u00b7 ');
    el('fca-status').dataset.fcaStatus = current.status;
    const pending=current.report.rows.filter(row=>row.kind==='appraisal'&&!row.event_id&&!row.actual_date);
    const missing=pending.filter(row=>!row.other_visit).length;
    const other=pending.length-missing;
    el('fca-log-visits').hidden = Boolean(current.completed_at) || current.can_edit===false;
    el('fca-log-visits').href = '/portal/s/jbl/?fca='+encodeURIComponent(current.id);
    el('fca-lifecycle-actions').hidden = el('fca-approve').hidden && el('fca-log-visits').hidden && el('fca-complete').hidden;
    el('fca-status').dataset.fcaComplete=String(Boolean(current.completed_at));
    const details=current.completed_at
      ? [`Completed by ${window.MiniAppUtils.displayName(current.completed_by)}`]
      : [current.status==='closed'?'Day ended. Late updates allowed.':'', current.status!=='planned'&&missing?`${missing} visit${missing===1?'':'s'} not logged`:''];
    if(other)details.push(other+' visited on another date.');
    if(current.report.approval)details.push('Approved by '+current.report.approval.name);
    el('fca-lifecycle-detail').textContent=details.filter(Boolean).join(' ');
    el('fca-lifecycle-detail').hidden=!el('fca-lifecycle-detail').textContent;
    icons();
  }
  let linksAt=0, refreshing=false;
  async function refreshReport(){
    const previous=current, sequence=openSequence;
    if(refreshing||!previous||document.hidden||!el('fca-editor')?.classList.contains('open')||el('fca-downloads').hidden)return;
    refreshing=true;
    try{
      const data=await request('/'+previous.id+'/');
      if(sequence!==openSequence||current!==previous||el('fca-downloads').hidden)return;
      if(previous.revision!==data.fca.revision)return await open(previous.id);
      current=data.fca;rows=current.rows;downloads=data.downloads;filenames=data.filenames;linksAt=Date.now();
      if(reportHash!==data.report_hash||previous.can_approve!==current.can_approve||previous.can_edit!==current.can_edit){
        reportHash=data.report_hash;showReport(data.html);showLifecycle(true);
        el('fca-edit').hidden=current.can_edit===false;
      }
    }finally{refreshing=false;}
  }
  const run=fn=>Promise.resolve().then(fn).catch(e=>{message(e.message);deps.showToast(e.message,'error');});
  const checkReport=()=>{if(current&&(!current.completed_at||Date.now()-linksAt>480000))run(refreshReport);};
  window.addEventListener('focus',checkReport);
  document.addEventListener('visibilitychange',checkReport);
  window.setInterval(checkReport,30000);
  function showReview(generated) {
    if(generated)linksAt=Date.now();
    el('fca-loading').hidden=true;
    el('fca-editor').querySelector('.sheet-footer').hidden=false;
    el('fca-fields').hidden = true;
    el('fca-review').hidden = false;
    el('fca-preview-button').hidden = true;
    el('fca-edit').hidden = current?.can_edit === false;
    el('fca-generate').hidden = generated || current?.can_edit === false;
    el('fca-generate').textContent = current ? 'Save changes' : 'Save FCA';
    el('fca-downloads').hidden = !generated;
    showLifecycle(generated);
    el('fca-editor').querySelector('.sheet-body').scrollTop = 0;
    el(generated ? 'fca-title' : 'fca-generate').focus({preventScroll:true});
  }
  function showPlan() {
    el('fca-loading').hidden=true;
    el('fca-editor').querySelector('.sheet-footer').hidden=false;
    el('fca-fields').hidden = false;
    el('fca-review').hidden = true;
    el('fca-preview-button').hidden = false;
    el('fca-edit').hidden = true;
    el('fca-generate').hidden = true;
    el('fca-downloads').hidden = true;
    el('fca-editor').querySelector('.sheet-body').scrollTop = 0;
    message('');
  }
  function showReport(html) {
    el('fca-preview').innerHTML = html;
    el('fca-preview').querySelectorAll('.requisition-print-scroll').forEach(scroll => {
      scroll.tabIndex = 0;
      scroll.setAttribute('role','region');
      scroll.setAttribute('aria-label',`${scroll.dataset.section} table. Scroll horizontally for all columns.`);
    });
  }
  async function request(path, body) {
    const response = await deps.apiFetch('/fca' + path, body ? {method:'POST', body:JSON.stringify(body)} : {});
    if (!response.ok || !response.data.ok) throw new Error(response.data.error || 'FCA could not be loaded. Retry.');
    return response.data;
  }
  function body(planRows=rows) {
    return {id:current?.id || '', revision:current?.revision || 1, visit_date:isoDate(el('fca-date').value),
      participant_ids:[...officers.keys()], rows:planRows};
  }
  function clearSearch(kind, focus=true) {
    ++searchSequence[kind];matches[kind]=[];
    const input=el(`fca-${kind}-search`);
    input.value='';input.dispatchEvent(new Event('input',{bubbles:true}));
    el(`fca-${kind}-matches`).replaceChildren();el(`fca-${kind}-matches`).hidden=true;
    el(`fca-${kind}-clear`).hidden=true;
    if(focus)input.focus();
  }
  async function search(kind) {
    const sequence = ++searchSequence[kind];
    const query = el(`fca-${kind}-search`).value.trim(), target = el(`fca-${kind}-matches`);
    if (query.length < 2) { target.hidden = !query; target.textContent = query ? 'Enter at least 2 characters.' : ''; return; }
    target.hidden = false;
    target.textContent = 'Searching…';
    let data;
    try { data = await request('/options/?' + new URLSearchParams(kind==='officer'
      ? {officer_search:query} : {date:isoDate(el('fca-date').value), kind, search:query})); }
    catch(error) {
      if(sequence!==searchSequence[kind]||query!==el(`fca-${kind}-search`).value.trim())return;
      throw error;
    }
    if (sequence !== searchSequence[kind] || query !== el(`fca-${kind}-search`).value.trim()) return;
    matches[kind] = kind==='officer' ? data.officers : data.cases;
    if (kind==='officer') {officerMore=data.officers_more;renderOfficerMatches();return;}
    renderMatches(kind);
  }
  function renderMatches(kind) {
    el(`fca-${kind}-matches`).innerHTML = '<h4>Search results</h4>'+ (matches[kind].map((row,index) => {
      const added = rows.some(r => r.case_id === row.id && r.kind === kind);
      const held = kind === 'appraisal' && row.deposit_hold && !row.logged;
      return `<div class="fca-match"><div><strong>${esc(window.MiniAppUtils.displayName(row.name))}</strong><small>${esc([row.national_id,row.location].filter(Boolean).join(' · '))}</small>${phoneLink(row.phone)}</div><button type="button" class="btn btn-secondary" data-fca-add="${index}" data-kind="${kind}" ${added||held||collectionDraft?'disabled':''}>${added?'Added':held?'Deposit pending':'Add'}</button></div>`;
    }).join('') || '<p class="meta">No matching cases.</p>');
    icons();
  }
  function phoneLink(phone) {
    const dial = String(phone || '').replace(/[^+0-9]/g,'');
    return /\d/.test(dial) ? `<a class="portal-phone-link" href="tel:${esc(dial)}">${esc(phone)}</a>` : '';
  }
  function renderOfficerMatches() {
    el('fca-officer-matches').innerHTML='<h4>Search results</h4>'+(matches.officer.map((person,index)=>
      `<div class="fca-match"><strong>${esc(window.MiniAppUtils.displayName(person.name))}</strong><button type="button" class="btn btn-secondary" data-fca-officer-add="${index}" ${officers.has(person.id)||officers.size>=10?'disabled':''}>${officers.has(person.id)?'Added':'Add'}</button></div>`
    ).join('')||'<p class="meta">No matching officers.</p>')+(officerMore?'<p class="meta">20 matches. Refine your search.</p>':'');
  }
  function renderOfficers() {
    el('fca-officer-count').textContent=`${officers.size} / 10`;
    el('fca-selected-officers').innerHTML=[...officers].map(([id,name])=>
      `<button type="button" class="miniapp-filter-chip" data-fca-officer-remove="${id}" aria-label="Remove ${esc(window.MiniAppUtils.displayName(name))} from visiting officers">${esc(window.MiniAppUtils.displayName(name))} <i data-lucide="x" aria-hidden="true"></i></button>`
    ).join('')||'';
    if(!el('fca-officer-matches').hidden)renderOfficerMatches();
    icons();
  }
  function renderRows() {
    const rendered = rows.map((r,i) => {
      const facts = [['balance','Balance'],['target','Target']];
      if(canEnterCollected())facts.push(['collected','Collected']);
      return `<article class="fca-row"><div class="fca-row-heading"><div><strong>${esc(window.MiniAppUtils.displayName(r.name))}</strong><small>${esc([r.national_id,r.location].filter(Boolean).join(' · '))}</small>${phoneLink(r.phone)}</div><div class="fca-row-actions">${r.kind==='collection'?`<button type="button" class="miniapp-icon-button" data-fca-edit="${i}" aria-label="Edit ${esc(window.MiniAppUtils.displayName(r.name))}"><i data-lucide="pencil" aria-hidden="true"></i></button>`:''}<button type="button" class="miniapp-icon-button" data-fca-remove="${i}" aria-label="Remove ${esc(window.MiniAppUtils.displayName(r.name))}"><i data-lucide="x" aria-hidden="true"></i></button></div></div>${r.kind==='collection'?`<p class="fca-row-facts">${facts.filter(([key])=>r[key]!==undefined&&r[key]!=='').map(([key,label])=>`${label}: KES ${esc(window.MiniAppUtils.formatMoney(r[key]))}`).join(' · ')||'No amounts entered'}</p>`:''}</article>`;
    });
    for (const kind of ['appraisal','collection']) {
      const count = rows.filter(row => row.kind === kind).length;
      el(`fca-${kind}-count`).textContent = count;
      el(`fca-${kind}-selected-count`).textContent = `${count} selected`;
      el(`fca-${kind}-rows`).innerHTML = rendered.filter((_,index) => rows[index].kind === kind).join('') || `<p class="fca-no-rows">${kind==='appraisal'?'No cases added':'No customers added'}</p>`;
    }
    el('fca-summary').textContent = `${rows.filter(r=>r.kind==='appraisal').length} appraisal · ${rows.filter(r=>r.kind==='collection').length} collection`;
    const editable = current?.can_edit !== false;
    el('fca-fields').disabled = loadingPlan||!editable;
    el('fca-preview-button').disabled=loadingPlan||Boolean(collectionDraft)||!editable;
    el('fca-add-manual').disabled=Boolean(collectionDraft);
    document.querySelectorAll('[data-fca-remove],[data-fca-edit]').forEach(n=>{n.disabled=!editable||Boolean(collectionDraft);});
    for(const kind of ['appraisal','collection'])if(!el(`fca-${kind}-matches`).hidden&&matches[kind].length)renderMatches(kind);
    icons();
  }
  function editCollection(row={}, index=-1) {
    collectionDraft={...row,kind:'collection',case_id:row.case_id||''};editingIndex=index;
    el('fca-collection-editor-title').textContent=index<0?(row.case_id?'Collection \u00b7 '+window.MiniAppUtils.displayName(row.name)+' \u00b7 '+(row.national_id||row.phone||''):'Add collection customer'):`Edit ${window.MiniAppUtils.displayName(row.name)}`;
    el('fca-collection-save').textContent=index<0?'Add customer':'Save changes';
    el('fca-collection-editor-message').textContent='';
    el('fca-collection-identity').hidden=Boolean(row.case_id);
    el('fca-collection-comments').open=false;
    el('fca-collection-editor').querySelectorAll('[data-fca-collection-field]').forEach(input=>{input.value=row[input.dataset.fcaCollectionField]||'';});
    el('fca-collection-editor').hidden=false;
    renderRows();
    el('fca-added').hidden=true;
    requestAnimationFrame(()=>el('fca-collection-editor').scrollIntoView({block:'start'}));
    el('fca-collection-editor').querySelector(row.case_id?'[data-fca-collection-field="balance"]':'[data-fca-collection-field="name"]').focus();
  }
  function closeCollection() {
    const index=editingIndex;
    collectionDraft=null;editingIndex=-1;
    el('fca-collection-editor').hidden=true;
    renderRows();
    (el('fca-collection-rows').querySelector(`[data-fca-edit="${index}"]`)||el('fca-add-manual')).focus();
  }
  async function saveCollection() {
    const editor=el('fca-collection-editor'),button=el('fca-collection-save');
    for(const input of editor.querySelectorAll('[data-fca-collection-field]')) {
      if(input.closest('[hidden]'))continue;
      if(!input.reportValidity())return;
    }
    editor.querySelectorAll('[data-fca-collection-field]').forEach(input=>{collectionDraft[input.dataset.fcaCollectionField]=input.value;});
    const candidate=rows.map(row=>({...row}));
    if(editingIndex<0)candidate.push({...collectionDraft});else candidate[editingIndex]={...collectionDraft};
    button.disabled=true;
    el('fca-collection-cancel').disabled=true;
    try {
      const data=await request('/preview/',body(candidate));
      const added=editingIndex<0;
      rows=data.rows;dirty();closeCollection();
      if(added){
        clearSearch('collection',false);
        const notice=el('fca-added');
        notice.textContent=window.MiniAppUtils.displayName(rows.at(-1).name)+' added to this FCA.';
        notice.hidden=false;
        el('fca-collection-rows').lastElementChild?.scrollIntoView({block:'nearest'});
        message(notice.textContent);
      }
    }catch(error){el('fca-collection-editor-message').textContent=error.message;}
    finally{button.disabled=false;el('fca-collection-cancel').disabled=false;}
  }
  async function open(id=null, queueRows=[]) {
    el('fca-added').hidden=true;
    const sequence=++openSequence, editor=el('fca-editor');
    const active=()=>sequence===openSequence&&editor.classList.contains('open');
    opening={id,queueRows};
    loadingPlan=true;current=null;rows=queueRows;officers.clear();officerMore=false;collectionDraft=null;editingIndex=-1;dirty();message('');
    el('fca-title').textContent=id?'FCA':'Prepare FCA';
    el('fca-summary').textContent='';
    el('fca-fields').hidden=true;el('fca-fields').disabled=true;
    el('fca-preview-button').hidden=true;el('fca-preview-button').disabled=true;
    el('fca-review').hidden=true;editor.querySelector('.sheet-footer').hidden=true;
    el('fca-loading').hidden=false;el('fca-loading-message').textContent='Loading FCA\u2026';el('fca-open-retry').hidden=true;
    el('fca-selected-officers').replaceChildren();el('fca-collection-editor').hidden=true;
    el('fca-preview').innerHTML='';el('fca-warnings').textContent='';
    for(const kind of ['appraisal','collection','officer'])clearSearch(kind,false);
    editor.classList.add('open');
    try {
      if(id) {
        const data=await request(`/${encodeURIComponent(id)}/`);
        if(!active())return;
        current=data.fca;downloads=data.downloads;reportHash=data.report_hash;rows=current.rows;filenames=data.filenames;showReport(data.html);
      }
      el('fca-title').textContent=current?'FCA \u00b7 '+displayDate(current.visit_date):'Prepare FCA';
      el('fca-date').value=current?displayDate(current.visit_date):today();
      el('fca-native-date').value=isoDate(el('fca-date').value);
      describeVisitDate();
      if(!current||current.can_edit) {
        const params=new URLSearchParams({date:isoDate(el('fca-date').value)});
        if(current)params.set('participant_ids',current.participant_ids.join(','));
        const options=await request('/options/?'+params);
        if(!active())return;
        const people=current?.participant_ids||[options.actor_id];
        people.forEach(id=>officers.set(id,options.officers.find(person=>person.id===id)?.name||'Unavailable officer'));
      }
      renderOfficers();loadingPlan=false;renderRows();
      setCaseTab(rows.length&&rows.every(row=>row.kind==='collection')?'collection':'appraisal');
      if(current?.report?.rows)showReview(true);else showPlan();
      message('');icons();
    }catch(error) {
      if(!active())return;
      loadingPlan=false;
      el('fca-loading-message').textContent=error.message;el('fca-open-retry').hidden=false;
      el('fca-open-retry').focus();
    }
  }
  async function load(page=1) {
    const sequence=++listSequence;
    listPage=page;
    const params=new URLSearchParams({page});
    if(dateFilter) params.set('date',isoDate(dateFilter));
    if(statusFilter!=='all') params.set('status',statusFilter);
    el('fca-list-context').textContent=dateFilter ? 'Visit plans for '+dateFilter : 'All visit dates';
    el('fca-filter-label').textContent=dateFilter ? 'Visit date' : 'All dates';
    el('fca-filter-count').textContent=dateFilter?'1':'0';el('fca-filter-count').hidden=!dateFilter;
    window.MiniAppComponents.renderFilterChips(el('fca-filter-chips'),{date:{label:'Visit date',value:dateFilter}},()=>{dateFilter='';load().catch(error=>deps.showToast(error.message,'error'));});
    el('fca-list').setAttribute('aria-busy','true');
    el('fca-pages').hidden=true;
    if (!el('fca-list').children.length) el('fca-list').innerHTML='<p class="meta">Loading FCAs&#8230;</p>';
    let data;
    try { data=await request('/?'+params); }
    catch(error) {if(sequence===listSequence)el('fca-list').innerHTML=`<div class="empty-state"><p>${esc(error.message)}</p><button type="button" class="btn btn-secondary" id="fca-list-retry">Retry</button></div>`;return;}
    finally {if(sequence===listSequence)el('fca-list').setAttribute('aria-busy','false');}
    if(sequence!==listSequence)return;
    el('fca-all-count').textContent=`(${data.total})`;
    el('fca-list').innerHTML=data.items.map(f=>`<article class="fca-list-card" data-status="${esc(f.status)}">
      <div class="fca-card-top"><div class="fca-card-details"><span class="fca-card-reference">${esc(f.reference)}</span> <span class="fca-card-date"><i data-lucide="calendar-days" aria-hidden="true"></i>${esc(displayDate(f.visit_date))}</span></div><span class="badge" data-fca-status="${esc(f.status)}" data-fca-complete="${Boolean(f.completed)}"><i data-lucide="${f.completed?'circle-check':f.status==='closed'?'moon':f.status==='planned'?'calendar-clock':'clock-3'}" aria-hidden="true"></i>${esc(f.status[0].toUpperCase()+f.status.slice(1))}${f.completed?' &#183; Complete':''}</span></div>
      <h3>${esc(`FCA - ${f.officers.map(window.MiniAppUtils.displayName).join(', ') || 'Officers not recorded'} - ${f.hub || 'Hub not recorded'}`)}</h3>
      <div class="fca-card-footer"><div class="fca-card-facts"><div class="fca-card-counts"><span class="${f.appraisal_count?'':'fca-zero-count'}"><i data-lucide="clipboard-list" aria-hidden="true"></i>${f.appraisal_count} appraisal</span><span class="${f.collection_count?'':'fca-zero-count'}"><i data-lucide="banknote" aria-hidden="true"></i>${f.collection_count} collection</span></div><p class="meta">${esc(f.generated_at ? 'Generated '+f.generated_at.replace(/ (\d{2}:\d{2})$/,' \u00b7 $1') : 'Not generated')}</p></div><button type="button" class="btn btn-secondary" data-fca-open="${esc(f.id)}" aria-label="Open ${esc(f.reference)}">Open <i data-lucide="arrow-up-right" aria-hidden="true"></i></button></div>
    </article>`).join('') || `<div class="empty-state"><p>${statusFilter!=='all'?`No ${statusFilter} FCAs${dateFilter?' for this date':''}.`:dateFilter?'No FCAs for this date.':'No FCAs yet.'}</p></div>`;
    el('fca-pages').innerHTML=`<button type="button" class="btn btn-secondary" id="fca-prev" ${page<=1?'disabled':''}>Previous</button><span>Page ${page}</span><button type="button" class="btn btn-secondary" id="fca-next" ${!data.more?'disabled':''}>Next</button>`;
    el('fca-pages').hidden=page===1&&!data.more; icons();
  }
  function setStatus(value, focus=false) {
    statusFilter=value;
    el('fca-status-tabs').querySelectorAll('[role="tab"]').forEach(tab=>{
      const active=tab.dataset.fcaStatusFilter===value;
      tab.setAttribute('aria-selected',String(active));tab.classList.toggle('active',active);tab.tabIndex=active?0:-1;
      if(active&&focus)tab.focus();
    });
    el('fca-list').setAttribute('aria-labelledby','fca-status-'+value);
    return load();
  }
  function syncSelection() {
    if (!deps?.hasCapability('portal.fca.write')) {selected.clear();return;}
    document.querySelectorAll('#page-jbl .farmer-card[data-farmer-id]').forEach(card=>{
      let checkbox=card.querySelector('.fca-case-checkbox');
      if(!checkbox) {
        checkbox=document.createElement('input'); checkbox.type='checkbox'; checkbox.className='fca-case-checkbox';
        checkbox.dataset.id=card.dataset.farmerId; checkbox.setAttribute('aria-label','Select case for FCA'); (card.querySelector('.jbl-queue-card-bottom')||card).prepend(checkbox);
      }
      checkbox.disabled=card.dataset.depositHold==='true';
      if(checkbox.disabled)selected.delete(checkbox.dataset.id);
      checkbox.checked=selected.has(checkbox.dataset.id);
    });
    const count=el('fca-selected-count'),label=`${selected.size} selected`;
    if(count&&count.textContent!==label)count.textContent=label;
    if(el('fca-from-queue'))el('fca-from-queue').disabled=!selected.size;
  }
  function init(value) {
    deps=value;
    if (!el('fca-editor'))return;
    for (const kind of ['appraisal','collection','officer']) {
      el(`fca-${kind}-search`).addEventListener('input',()=>{++searchSequence[kind];el(`fca-${kind}-matches`).hidden=true;});
      window.MiniAppComponents.bindSearch({input:el(`fca-${kind}-search`),clearButton:el(`fca-${kind}-clear`),delay:250,onSearch:()=>run(()=>search(kind))});
    }
    if (el('fca-filter-date')) {
      const dateInput=el('fca-filter-date');
      const validate=()=>{try{if(dateInput.value)isoDate(dateInput.value);dateInput.setCustomValidity('');}catch(error){dateInput.setCustomValidity(error.message);}};
      dateInput.addEventListener('input',validate);
      el('fca-filter-trigger').addEventListener('click',()=>{
        dateInput.value=dateFilter;el('fca-filter-native-date').value=dateFilter?isoDate(dateFilter):'';validate();
      });
      filterSheet=window.MiniAppComponents.bindFilterSheet({trigger:el('fca-filter-trigger'),overlay:el('fca-filter-overlay'),sheet:el('fca-filter-sheet'),form:el('fca-filter'),onApply:()=>{dateFilter=dateInput.value;run(()=>load());}});
    }
    const queue=el('page-jbl');
    if(queue)new MutationObserver(syncSelection).observe(queue,{childList:true,subtree:true});
    document.addEventListener('click',event=>{
      const checkbox=event.target.closest('.fca-case-checkbox');
      if(checkbox)event.stopPropagation();
    },true);
    document.addEventListener('change',event=>{
      const node=event.target;
      if(node.matches('.fca-case-checkbox')) {
        if(node.checked) selected.set(node.dataset.id,{kind:'appraisal',case_id:node.dataset.id,name:node.closest('.farmer-card').querySelector('.fc-name')?.textContent || 'Selected case'});
        else selected.delete(node.dataset.id);
        syncSelection();
      }
      if(node.matches('#fca-date')) {
        for (const kind of ['appraisal','collection']) {++searchSequence[kind];el(`fca-${kind}-matches`).hidden=true;}
        try{describeVisitDate();}catch(error){message(error.message);}
      }
      if(node.closest('#fca-fields')&&!node.matches('[type="search"]'))dirty();
    });
    el('fca-fields').addEventListener('input',event=>{
      const node=event.target;
      if(!node.matches('[type="search"]')&&!node.closest('#fca-collection-editor'))dirty();
    });
    document.addEventListener('click',event=>{
      const node=event.target.closest('button'); if(!node)return;
      const id=node.id;
      if(node.getAttribute('role')==='tab'&&node.closest('#fca-case-tabs'))setCaseTab(id==='fca-appraisal-tab'?'appraisal':'collection');
      if(id==='fca-close') {++openSequence;el('fca-editor').classList.remove('open');if(el('fca-list'))run(()=>load(listPage));}
      if(id==='fca-clear-selection'){selected.clear();syncSelection();}
      if(id==='fca-from-queue')run(()=>open(null,[...selected.values()].map(r=>({...r}))));
      if(node.dataset.fcaStatusFilter)run(()=>setStatus(node.dataset.fcaStatusFilter));
      if(id==='fca-open-retry'&&opening)run(()=>open(opening.id,opening.queueRows));
      if(id==='fca-new')run(()=>open());
      if(id==='fca-edit'){showPlan();describeVisitDate();el('fca-date').focus();}
      if(node.dataset.fcaOpen)run(()=>open(node.dataset.fcaOpen));
      if(id==='fca-calendar'||id==='fca-filter-calendar')run(()=>{
        const filtering=id==='fca-filter-calendar',input=el(filtering?'fca-filter-date':'fca-date'),picker=el(filtering?'fca-filter-native-date':'fca-native-date');
        picker.value=input.value?isoDate(input.value):'';
        if(picker.showPicker)picker.showPicker();else picker.click();
      });
      if(node.dataset.fcaAdd!==undefined){
        const kind=node.dataset.kind,row=matches[kind][Number(node.dataset.fcaAdd)];
        if(rows.some(r=>r.case_id===row.id&&r.kind===kind)){message('This case is already in this section.');return;}
        if(kind==='collection'){clearSearch(kind,false);editCollection({...row,kind,case_id:row.id});}
        else {rows.push({...row,kind,case_id:row.id});dirty();clearSearch(kind);renderRows();}
      }
      if(node.dataset.fcaOfficerAdd!==undefined) {
        const person=matches.officer[Number(node.dataset.fcaOfficerAdd)];
        if(officers.size<10){officers.set(person.id,person.name);dirty();clearSearch('officer');renderOfficers();}
      }
      if(node.dataset.fcaOfficerRemove){officers.delete(Number(node.dataset.fcaOfficerRemove));dirty();clearSearch('officer');renderOfficers();}
      if(id==='fca-add-manual')editCollection();
      if(node.dataset.fcaEdit!==undefined)editCollection(rows[Number(node.dataset.fcaEdit)],Number(node.dataset.fcaEdit));
      if(id==='fca-collection-cancel')closeCollection();
      if(id==='fca-collection-save')run(()=>saveCollection());
      if(node.dataset.fcaRemove!==undefined){el('fca-added').hidden=true;const kind=rows[Number(node.dataset.fcaRemove)].kind;rows.splice(Number(node.dataset.fcaRemove),1);dirty();renderRows();if(!el(`fca-${kind}-matches`).hidden)renderMatches(kind);el(`fca-${kind}-search`).focus();}
      if(id==='fca-prev')run(()=>load(listPage-1));
      if(id==='fca-next')run(()=>load(listPage+1));
      if(id==='fca-list-retry')run(()=>load(listPage));
      if(id==='fca-filter-clear'){dateFilter='';filterSheet.close();run(()=>load());}
      if(id==='fca-preview-button')run(async()=>{
        if(collectionDraft)throw new Error('Save or cancel the collection customer before previewing.');
        node.disabled=true;
        try {const payload=body(),data=await request('/preview/',payload);showReport(data.html);el('fca-warnings').textContent=data.warnings.length?`Also on ${data.warnings.length} other FCA${data.warnings.length===1?'':'s'} for this date.`:'';previewBody=JSON.stringify(payload);el('fca-generate').disabled=false;message('');showReview(false);}
        finally{node.disabled=false;}
      });
      if(id==='fca-generate')run(async()=>{
        if(previewBody!==JSON.stringify(body())){dirty();throw new Error('Preview the changed FCA before generating.');}
        node.disabled=true;
        try {
          const data=await request(current?`/${current.id}/save/`:'/save/',{...body(),generate:true});
          current=data.fca;downloads=data.downloads;reportHash=data.report_hash;rows=current.rows;filenames=data.filenames;el('fca-title').textContent='FCA · '+displayDate(current.visit_date);showReport(data.html);
          selected.clear();syncSelection();previewBody='';message('');showReview(true);
        }catch(error){node.disabled=false;throw error;}
      });
      if(id==='fca-approve'&&current)run(async()=>{
        const sequence=openSequence;
        node.disabled=true;
        try {
          const data=await request('/'+current.id+'/save/',{action:'approve',revision:current.revision});
          if(sequence!==openSequence)return;
          current=data.fca;downloads=data.downloads;reportHash=data.report_hash;filenames=data.filenames;
          showReport(data.html);showReview(true);message('FCA approved.');
        }finally{node.disabled=false;}
      });
      if(id==='fca-complete'&&current)run(async()=>{
        if(!await window.PortalDialogs.confirmAction('Mark FCA complete?', 'Further changes will be locked.', 'Complete FCA'))return;
        node.disabled=true;
        try {
          const data=await request(`/${current.id}/save/`,{action:'complete',revision:current.revision,report_hash:reportHash});
          current=data.fca;downloads=data.downloads;reportHash=data.report_hash;filenames=data.filenames;showReport(data.html);showReview(true);message('FCA marked complete.');
        }finally{node.disabled=false;}
      });
      if(node.dataset.fcaDownload&&current)run(async()=>{
        const kind=node.dataset.fcaDownload;
        if(Date.now()-linksAt>540000){
          await refreshReport();
          message('Downloads refreshed. Choose the file again.');
          return;
        }
        // Keep Telegram's native dialog in the original tap. The endpoint rechecks the report hash.
        deps.downloadPortalFile({url:downloads[kind],filename:filenames[kind]});
      });
    });
    el('fca-status-tabs')?.addEventListener('keydown',event=>{
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const values=['all','ongoing','closed'],index=values.indexOf(statusFilter);
      const next=event.key==='Home'?0:event.key==='End'?2:(index+(event.key==='ArrowRight'?1:2))%3;
      run(()=>setStatus(values[next],true));
    });
    el('fca-case-tabs').addEventListener('keydown',event=>{
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const kind = event.key==='Home' ? 'appraisal' : event.key==='End' ? 'collection'
        : el('fca-appraisal-tab').getAttribute('aria-selected')==='true' ? 'collection' : 'appraisal';
      setCaseTab(kind,true);
    });
    el('fca-native-date').addEventListener('change',()=>{el('fca-date').value=displayDate(el('fca-native-date').value);el('fca-date').dispatchEvent(new Event('change',{bubbles:true}));});
    el('fca-filter-native-date')?.addEventListener('change',()=>{el('fca-filter-date').value=displayDate(el('fca-filter-native-date').value);el('fca-filter-date').setCustomValidity('');});
    syncSelection();
  }
  async function queueFilter(){
    const select=el('jbl-fca');
    if(!select||select.dataset.bound||!deps.hasCapability('portal.fca.view'))return;
    select.dataset.bound='1';
    const url=new URL(location.href), id=url.searchParams.get('fca');
    try{
      const data=await request('/?choices=1');
      if(!data.items.length&&!id)return;
      for(const plan of data.items)select.add(new Option(plan.reference+' \u00b7 '+displayDate(plan.visit_date),plan.id));
      select.value=id||'';
      el('jbl-fca-filter').hidden=false;
      select.onchange=()=>{
        if(select.value)url.searchParams.set('fca',select.value);else url.searchParams.delete('fca');
        location.assign(url.href);
      };
      if(id&&select.value){
        const {fca}=await request('/'+encodeURIComponent(id)+'/');
        const members=el('jbl-fca-members');
        members.querySelector('div').replaceChildren(...fca.report.rows.map(row=>{
          const p=document.createElement('p');
          p.textContent=[window.MiniAppUtils.displayName(row.name),row.kind==='collection'?'Collection':row.status,row.pipeline].filter(Boolean).join(' \u00b7 ');
          return p;
        }));
        members.hidden=false;
      }
    }catch(e){delete select.dataset.bound;deps.showToast(e.message,'error');}
  }
  window.PortalFca={init,load,queueFilter};
})();
