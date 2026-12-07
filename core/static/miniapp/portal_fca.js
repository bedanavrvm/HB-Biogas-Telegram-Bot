(function () {
  'use strict';
  let deps, current = null, rows = [], options = {}, downloads = {}, previewBody = '', listPage = 1;
  const selected = new Map();
  const matches = {appraisal: [], collection: []};
  const searchSequence = {appraisal: 0, collection: 0};
  const el = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const displayDate = iso => iso ? iso.split('-').reverse().join('/') : '';
  const today = () => new Intl.DateTimeFormat('en-GB',{timeZone:'Africa/Nairobi',day:'2-digit',month:'2-digit',year:'numeric'}).format(new Date());
  const icons = () => window.lucide?.createIcons();
  function isoDate(value) {
    if (!/^\d{2}\/\d{2}\/\d{4}$/.test(value)) throw new Error('Enter the date as dd/mm/yyyy.');
    const [day, month, year] = value.split('/').map(Number);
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
  function describeReportType() {
    el('fca-report-help').textContent = el('fca-report-after').checked
      ? 'Includes the appraisal visit status and comments logged for this date.'
      : 'Appraisal visit status and comments stay blank.';
  }
  function showReview(generated) {
    el('fca-fields').hidden = true;
    el('fca-review').hidden = false;
    el('fca-preview-button').hidden = true;
    el('fca-edit').hidden = current?.can_edit === false;
    el('fca-generate').hidden = generated || current?.can_edit === false;
    el('fca-generate').textContent = current ? 'Generate updated FCA' : 'Generate FCA';
    el('fca-downloads').hidden = !generated;
    el('fca-review-status').textContent = generated ? 'Latest generated copy · Download Excel or PDF to share.' : 'Preview · Check the details, then generate your FCA.';
    el('fca-editor').querySelector('.sheet-body').scrollTop = 0;
    el(generated ? 'fca-review-status' : 'fca-generate').focus({preventScroll:true});
  }
  function showPlan() {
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
    el('fca-preview').querySelectorAll('table').forEach(table => {
      const labels = [...table.querySelectorAll('thead th')].map(cell => cell.textContent);
      const cards = document.createElement('div');
      cards.className = 'fca-report-cards';
      cards.innerHTML = [...table.querySelectorAll('tbody tr')].filter(row => row.cells.length > 1).map(row => {
        const cells = [...row.cells];
        return `<article><h5>${esc(cells[1].textContent)}</h5><dl>${cells.slice(2).map((cell,index) => cell.textContent.trim() ? `<div${/comments|location/i.test(labels[index+2])?' class="fca-wide"':''}><dt>${esc(labels[index+2])}</dt><dd>${esc(cell.textContent)}</dd></div>` : '').join('')}</dl></article>`;
      }).join('') || `<p>${esc(table.querySelector('tbody').textContent.trim())}</p>`;
      table.parentElement.after(cards);
    });
  }
  async function request(path, body) {
    const response = await deps.apiFetch('/fca' + path, body ? {method:'POST', body:JSON.stringify(body)} : {});
    if (!response.ok || !response.data.ok) throw new Error(response.data.error || 'FCA could not be loaded. Retry.');
    return response.data;
  }
  function body() {
    return {id:current?.id || '', revision:current?.revision || 1, visit_date:isoDate(el('fca-date').value),
      participant_ids:[...el('fca-officers').querySelectorAll('input:checked')].map(n => Number(n.value)),
      rows, include_outcomes:el('fca-report-after').checked};
  }
  async function search(kind) {
    const sequence = ++searchSequence[kind];
    const query = el(`fca-${kind}-search`).value.trim(), target = el(`fca-${kind}-matches`);
    if (query.length < 2) { target.hidden = !query; target.textContent = query ? 'Type at least 2 characters to search.' : ''; return; }
    target.hidden = false;
    target.textContent = 'Searching…';
    const data = await request('/options/?' + new URLSearchParams({date:isoDate(el('fca-date').value), kind, search:query}));
    if (sequence !== searchSequence[kind]) return;
    matches[kind] = data.cases;
    renderMatches(kind);
  }
  function renderMatches(kind) {
    el(`fca-${kind}-matches`).innerHTML = matches[kind].map((row,index) => {
      const added = rows.some(r => r.case_id === row.id && r.kind === kind);
      const held = kind === 'appraisal' && row.deposit_hold && !row.logged;
      return `<div class="fca-match"><div><strong>${esc(row.name)}</strong><small>${esc([row.national_id,row.phone,row.location].filter(Boolean).join(' · '))}</small></div><button type="button" class="btn btn-secondary" data-fca-add="${index}" data-kind="${kind}" ${added||held?'disabled':''}>${added?'Added':held?'Deposit pending':'Add'}</button></div>`;
    }).join('') || '<p class="meta">No matching cases. Try another name, ID Number or phone.</p>';
  }
  function renderRows() {
    const rendered = rows.map((r,i) => {
      const input = (key,label,amount=false) => `<label>${label}<input data-fca-field="${key}" data-row="${i}" value="${esc(r[key])}" ${amount?'inputmode="decimal"':'maxlength="255"'}></label>`;
      return `<article class="fca-row"><div class="fca-row-heading"><div><strong>${esc(r.name || 'New collection customer')}</strong>${r.national_id||r.location?`<small>${esc([r.national_id,r.location].filter(Boolean).join(' · '))}</small>`:''}</div><button type="button" class="btn btn-secondary" data-fca-remove="${i}" aria-label="Remove ${esc(r.name || 'collection customer')}">Remove</button></div>${r.kind==='collection'?`<div class="fca-collection-fields">${!r.case_id ? `<label class="fca-wide">Branch / group<select data-fca-scope="${i}">${(options.scopes||[]).map((s,j)=>`<option value="${j}" ${String(s.group_id)===String(r.group_id)&&s.branch===r.branch&&s.product===r.product?'selected':''}>${esc([s.label || 'Portal group',s.branch || 'All branches',s.product].filter(Boolean).join(' · '))}</option>`).join('')}</select></label>${input('name','Customer name')}${input('national_id','ID Number')}${input('phone','Contact')}${input('location','Location')}`:''}${input('balance','Balance (KES)',true)}${input('target','Amount targeted (KES)',true)}${input('collected','Reported collected (KES)',true)}<label class="fca-wide">Comments<textarea data-fca-field="comments" data-row="${i}" maxlength="4000" rows="2">${esc(r.comments)}</textarea></label></div>`:''}</article>`;
    });
    for (const kind of ['appraisal','collection']) {
      const count = rows.filter(row => row.kind === kind).length;
      el(`fca-${kind}-count`).textContent = count;
      el(`fca-${kind}-rows`).innerHTML = rendered.filter((_,index) => rows[index].kind === kind).join('') || `<p class="fca-no-rows">${kind==='appraisal'?'Search above to add appraisal cases.':'Optional · Search an existing case or add a customer.'}</p>`;
    }
    el('fca-summary').textContent = `${rows.filter(r=>r.kind==='appraisal').length} appraisal · ${rows.filter(r=>r.kind==='collection').length} collection`;
    const editable = current?.can_edit !== false;
    el('fca-fields').disabled = !editable;
    document.querySelectorAll('[data-fca-remove]').forEach(n=>{n.disabled=!editable;});
  }
  async function open(id=null, queueRows=[]) {
    current = null; rows = queueRows; options = {}; dirty(); message('Loading FCA…');
    el('fca-editor').classList.add('open');
    el('fca-fields').disabled = true;
    el('fca-preview-button').disabled = true;
    el('fca-officers').innerHTML='<legend>Visiting officers</legend>';
    el('fca-preview').innerHTML=''; el('fca-warnings').textContent='';
    for (const kind of ['appraisal','collection']) {
      ++searchSequence[kind]; matches[kind]=[];
      el(`fca-${kind}-search`).value=''; el(`fca-${kind}-matches`).hidden=true;
    }
    showPlan(); message('Loading FCA…');
    if (id) {
      const data=await request(`/${encodeURIComponent(id)}/`);
      current=data.fca; downloads=data.downloads; rows=current.rows; showReport(data.html);
    }
    el('fca-title').textContent=current ? 'FCA · '+displayDate(current.visit_date) : 'Prepare FCA';
    el('fca-date').value=current ? displayDate(current.visit_date) : today();
    el('fca-native-date').value=isoDate(el('fca-date').value);
    el('fca-report-after').checked=Boolean(current?.report?.include_outcomes);
    el('fca-report-planned').checked=!el('fca-report-after').checked;
    describeReportType();
    if (!current || current.can_edit) {
      options=await request('/options/?'+new URLSearchParams({date:isoDate(el('fca-date').value)}));
      const people=current?.participant_ids || [options.actor_id];
      el('fca-officers').innerHTML='<legend>Visiting officers</legend>'+options.officers.map(p=>`<label><input type="checkbox" value="${p.id}" ${people.includes(p.id)?'checked':''}>${esc(p.name)}</label>`).join('');
    }
    else el('fca-officers').textContent=(current.report.officers || []).join(', ');
    renderRows();
    setCaseTab(rows.length && rows.every(row=>row.kind==='collection') ? 'collection' : 'appraisal');
    el('fca-preview-button').disabled=false;
    if (current?.report?.rows) showReview(true);
    message(''); icons();
  }
  async function load(page=1) {
    listPage=page;
    const params=new URLSearchParams({page});
    if(el('fca-filter-date')?.value) params.set('date',isoDate(el('fca-filter-date').value));
    el('fca-list-context').textContent=el('fca-filter-date').value ? 'Visit plans for '+el('fca-filter-date').value : 'All visit dates';
    el('fca-today').setAttribute('aria-pressed',String(el('fca-filter-date').value===today()));
    el('fca-all-dates').setAttribute('aria-pressed',String(!el('fca-filter-date').value));
    el('fca-list').setAttribute('aria-busy','true');
    if (!el('fca-list').children.length) el('fca-list').innerHTML='<p class="meta">Loading FCAs…</p>';
    let data;
    try { data=await request('/?'+params); }
    catch(error) {el('fca-list').innerHTML=`<div class="empty-state"><p>${esc(error.message)}</p><button type="button" class="btn btn-secondary" id="fca-list-retry">Retry</button></div>`;return;}
    finally {el('fca-list').setAttribute('aria-busy','false');}
    el('fca-list').innerHTML=data.items.map(f=>`<article class="fca-list-card"><div class="fca-card-heading"><h3>${esc(displayDate(f.visit_date))}</h3><button type="button" class="btn btn-secondary" data-fca-open="${esc(f.id)}">Open FCA <i data-lucide="arrow-up-right" aria-hidden="true"></i></button></div><p class="fca-card-officers">${esc(f.officers.join(', '))}</p><p>${f.appraisal_count} appraisal · ${f.collection_count} collection</p><p class="meta">${esc(f.generated_at ? 'Generated '+f.generated_at : 'Not generated')}</p><small class="fca-reference">${esc(f.reference)}</small></article>`).join('') || '<div class="empty-state"><p>No FCAs for this date.</p><p class="meta">Choose another date or create a new FCA.</p></div>';
    el('fca-pages').innerHTML=`<button type="button" class="btn btn-secondary" id="fca-prev" ${page<=1?'disabled':''}>Previous</button><span>Page ${page}</span><button type="button" class="btn btn-secondary" id="fca-next" ${!data.more?'disabled':''}>Next</button>`;
    el('fca-pages').hidden=page===1&&!data.more; icons();
  }
  function syncSelection() {
    if (!deps?.hasCapability('portal.fca.write')) {selected.clear();return;}
    document.querySelectorAll('#page-jbl .farmer-card[data-farmer-id]').forEach(card=>{
      let checkbox=card.querySelector('.fca-case-checkbox');
      if(!checkbox) {
        checkbox=document.createElement('input'); checkbox.type='checkbox'; checkbox.className='fca-case-checkbox';
        checkbox.dataset.id=card.dataset.farmerId; checkbox.setAttribute('aria-label','Select case for FCA'); card.prepend(checkbox);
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
    const run=fn=>Promise.resolve().then(fn).catch(e=>{message(e.message);deps.showToast(e.message,'error');});
    for (const kind of ['appraisal','collection']) {
      el(`fca-${kind}-search`).addEventListener('input',()=>{++searchSequence[kind];el(`fca-${kind}-matches`).hidden=true;});
      window.MiniAppComponents.bindSearch({input:el(`fca-${kind}-search`),delay:250,onSearch:()=>run(()=>search(kind))});
    }
    if (el('fca-filter-date')) {
      el('fca-filter-date').value=today();
      el('fca-filter-native-date').value=isoDate(today());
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
      if(node.matches('[data-fca-scope]'))Object.assign(rows[Number(node.dataset.fcaScope)],options.scopes[Number(node.value)]);
      if(node.matches('[name="fca-report-type"]'))describeReportType();
      if(node.matches('#fca-date')) {
        for (const kind of ['appraisal','collection']) {++searchSequence[kind];el(`fca-${kind}-matches`).hidden=true;}
      }
      if(node.closest('#fca-fields')&&!node.matches('[type="search"]'))dirty();
    });
    el('fca-fields').addEventListener('input',event=>{
      const node=event.target;
      if(node.dataset.fcaField)rows[Number(node.dataset.row)][node.dataset.fcaField]=node.value;
      if(!node.matches('[type="search"]'))dirty();
    });
    document.addEventListener('click',event=>{
      const node=event.target.closest('button'); if(!node)return;
      const id=node.id;
      if(node.getAttribute('role')==='tab'&&node.closest('#fca-case-tabs'))setCaseTab(id==='fca-appraisal-tab'?'appraisal':'collection');
      if(id==='fca-close') {el('fca-editor').classList.remove('open');if(el('fca-list'))run(()=>load(listPage));}
      if(id==='fca-clear-selection'){selected.clear();syncSelection();}
      if(id==='fca-from-queue')run(()=>open(null,[...selected.values()].map(r=>({...r}))));
      if(id==='fca-new')run(()=>open());
      if(id==='fca-edit'){showPlan();el('fca-date').focus();}
      if(node.dataset.fcaOpen)run(()=>open(node.dataset.fcaOpen));
      if(id==='fca-calendar'||id==='fca-filter-calendar')run(()=>{
        const filtering=id==='fca-filter-calendar',input=el(filtering?'fca-filter-date':'fca-date'),picker=el(filtering?'fca-filter-native-date':'fca-native-date');
        picker.value=input.value?isoDate(input.value):'';
        if(picker.showPicker)picker.showPicker();else picker.click();
      });
      if(node.dataset.fcaAdd!==undefined){
        const kind=node.dataset.kind,row=matches[kind][Number(node.dataset.fcaAdd)];
        if(rows.some(r=>r.case_id===row.id&&r.kind===kind)){message('This case is already in this section.');return;}
        rows.push({...row,kind,case_id:row.id});dirty();renderRows();renderMatches(kind);
      }
      if(id==='fca-add-manual'){
        if(!options.scopes?.length){message('Your current scope cannot add manual collection customers.');return;}
        rows.push({kind:'collection',case_id:'',name:'',...options.scopes[0]});dirty();renderRows();
        el('fca-collection-rows').querySelector(`[data-row="${rows.length-1}"][data-fca-field="name"]`).focus();
      }
      if(node.dataset.fcaRemove!==undefined){const kind=rows[Number(node.dataset.fcaRemove)].kind;rows.splice(Number(node.dataset.fcaRemove),1);dirty();renderRows();if(!el(`fca-${kind}-matches`).hidden)renderMatches(kind);}
      if(id==='fca-prev')run(()=>load(listPage-1));
      if(id==='fca-next')run(()=>load(listPage+1));
      if(id==='fca-list-retry')run(()=>load(listPage));
      if(id==='fca-today'){el('fca-filter-date').value=today();el('fca-filter-native-date').value=isoDate(today());run(()=>load());}
      if(id==='fca-preview-button')run(async()=>{
        node.disabled=true;
        try {const payload=body(),data=await request('/preview/',payload);showReport(data.html);el('fca-warnings').textContent=data.warnings.length?`Cases also appear in ${data.warnings.length} other FCA${data.warnings.length===1?'':'s'} for this date. You may continue.`:'';previewBody=JSON.stringify(payload);el('fca-generate').disabled=false;message('');showReview(false);}
        finally{node.disabled=false;}
      });
      if(id==='fca-generate')run(async()=>{
        if(previewBody!==JSON.stringify(body())){dirty();throw new Error('Preview the changed FCA before generating.');}
        node.disabled=true;
        try {
          const data=await request(current?`/${current.id}/save/`:'/save/',{...body(),generate:true});
          current=data.fca;downloads=data.downloads;rows=current.rows;el('fca-title').textContent='FCA · '+displayDate(current.visit_date);showReport(data.html);
          selected.clear();syncSelection();previewBody='';message('');showReview(true);
        }catch(error){node.disabled=false;throw error;}
      });
      if(node.dataset.fcaDownload&&current)run(async()=>{
        node.disabled=true;
        try {
          const latest=await request(`/${current.id}/`);
          if(latest.fca.revision!==current.revision)throw new Error('This FCA changed. Reopen it before downloading.');
          downloads=latest.downloads;
          deps.downloadPortalFile({url:downloads[node.dataset.fcaDownload],filename:`${current.reference}.${node.dataset.fcaDownload}`});
        }
        finally {node.disabled=false;}
      });
    });
    el('fca-case-tabs').addEventListener('keydown',event=>{
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const kind = event.key==='Home' ? 'appraisal' : event.key==='End' ? 'collection'
        : el('fca-appraisal-tab').getAttribute('aria-selected')==='true' ? 'collection' : 'appraisal';
      setCaseTab(kind,true);
    });
    el('fca-native-date').addEventListener('change',()=>{el('fca-date').value=displayDate(el('fca-native-date').value);dirty();});
    el('fca-filter-native-date')?.addEventListener('change',()=>{el('fca-filter-date').value=displayDate(el('fca-filter-native-date').value);});
    el('fca-filter')?.addEventListener('submit',event=>{event.preventDefault();run(()=>load());});
    el('fca-filter')?.addEventListener('reset',event=>{event.preventDefault();el('fca-filter-date').value='';el('fca-filter-native-date').value='';run(()=>load());});
    syncSelection();
  }
  window.PortalFca={init,load};
})();
