(function () {
  'use strict';
  let deps, current = null, rows = [], options = {}, downloads = {}, previewBody = '', listPage = 1;
  const selected = new Map();
  const el = id => document.getElementById(id);
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const displayDate = iso => iso ? iso.split('-').reverse().join('/') : '';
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
  async function request(path, body) {
    const response = await deps.apiFetch('/fca' + path, body ? {method:'POST', body:JSON.stringify(body)} : {});
    if (!response.ok || !response.data.ok) throw new Error(response.data.error || 'FCA could not be loaded. Retry.');
    return response.data;
  }
  function body() {
    return {id:current?.id || '', revision:current?.revision || 1, visit_date:isoDate(el('fca-date').value),
      participant_ids:[...el('fca-officers').querySelectorAll('input:checked')].map(n => Number(n.value)),
      rows, include_outcomes:el('fca-outcomes').checked};
  }
  async function search() {
    const date = isoDate(el('fca-date').value);
    const data = await request('/options/?' + new URLSearchParams({date, kind:el('fca-kind').value, search:el('fca-search').value}));
    options = data;
    const selectedOfficers = el('fca-officers').querySelectorAll('input').length ? [...el('fca-officers').querySelectorAll('input:checked')].map(n=>Number(n.value)) : current?.participant_ids || [data.actor_id];
    el('fca-officers').innerHTML = '<legend>Participating officers</legend>' + data.officers.map(p => `<label><input type="checkbox" value="${p.id}" ${selectedOfficers.includes(p.id)?'checked':''}>${esc(p.name)}</label>`).join('');
    el('fca-candidates').innerHTML = data.cases.map((r,i) => {
      const blocked = el('fca-kind').value === 'appraisal' && r.deposit_hold && !r.logged;
      return `<button type="button" class="btn btn-secondary" data-fca-add="${i}" ${blocked?'disabled':''}>${esc(r.name)} · ${esc(r.national_id || r.phone)}${blocked?' · Deposit pending':''}</button>`;
    }).join('') || '<p class="meta">No matching cases. Try another name, ID Number or phone.</p>';
  }
  function renderRows() {
    el('fca-rows').innerHTML = rows.map((r,i) => {
      const input = (key,label,amount=false) => `<label>${label}<input data-fca-field="${key}" data-row="${i}" value="${esc(r[key])}" ${amount?'inputmode="decimal"':'maxlength="255"'}></label>`;
      return `<article class="fca-row"><header><strong>${i+1}. ${esc(r.name || 'Collection customer')} · ${r.kind==='collection'?'Collection':'Appraisal'}</strong><button type="button" class="btn btn-secondary" data-fca-remove="${i}" aria-label="Remove row ${i+1}">Remove</button></header><p class="meta">${esc(r.national_id || '')} ${esc(r.location || '')}</p>${r.kind==='collection'?`<div class="fca-collection-fields">${!r.case_id ? `<label class="fca-wide">Portal scope<select data-fca-scope="${i}">${(options.scopes||[]).map((s,j)=>`<option value="${j}" ${String(s.group_id)===String(r.group_id)&&s.branch===r.branch&&s.product===r.product?'selected':''}>${esc(s.label || s.group_id)} · ${esc(s.branch || 'All branches')} · ${esc(s.product || 'All products')}</option>`).join('')}</select></label>${input('name','Customer name')}${input('national_id','ID Number')}${input('phone','Contact')}${input('location','Location')}`:''}${input('balance','Balance (KES)',true)}${input('target','Amount targeted (KES)',true)}${input('collected','Reported collected (KES)',true)}<label class="fca-wide">Comments<textarea data-fca-field="comments" data-row="${i}" maxlength="4000" rows="3">${esc(r.comments)}</textarea></label></div>`:''}</article>`;
    }).join('') || '<p class="meta">Add cases to prepare this FCA.</p>';
    const editable = current?.can_edit !== false;
    el('fca-fields').disabled = !editable;
    document.querySelectorAll('[data-fca-remove]').forEach(n=>{n.disabled=!editable;});
  }
  async function open(id=null, queueRows=[]) {
    current = null; rows = queueRows; options = {}; dirty(); message('Loading FCA…');
    el('fca-editor').classList.add('open');
    el('fca-fields').disabled = false;
    el('fca-officers').innerHTML='<legend>Participating officers</legend>';
    el('fca-preview').innerHTML=''; el('fca-warnings').textContent=''; el('fca-search').value='';
    el('fca-preview-button').hidden=false;
    if (id) {
      const data=await request(`/${encodeURIComponent(id)}/`);
      current=data.fca; downloads=data.downloads; rows=current.rows; el('fca-preview').innerHTML=data.html;
    }
    el('fca-title').textContent=current?.reference || 'Prepare FCA';
    const today = new Intl.DateTimeFormat('en-GB',{timeZone:'Africa/Nairobi',day:'2-digit',month:'2-digit',year:'numeric'}).format(new Date());
    el('fca-date').value=current ? displayDate(current.visit_date) : today;
    el('fca-outcomes').checked=Boolean(current);
    if (!current || current.can_edit) await search();
    else el('fca-officers').textContent=(current.report.officers || []).join(', ');
    renderRows();
    el('fca-preview-button').hidden=current?.can_edit===false;
    el('fca-generate').hidden=current?.can_edit===false;
    el('fca-downloads').hidden=!current?.report?.rows;
    message(current?.report?.rows ? 'Showing the latest generated copy. Preview and generate again to include new results.' : 'Select cases and preview before generating.');
  }
  async function load(page=1) {
    listPage=page;
    const params=new URLSearchParams({page});
    if(el('fca-filter-date')?.value) params.set('date',isoDate(el('fca-filter-date').value));
    const data=await request('/?'+params);
    el('fca-list').innerHTML=data.items.map(f=>`<article class="batch-card"><h3>${esc(f.reference)}</h3><p>${esc(displayDate(f.visit_date))} · ${f.row_count} cases</p><p class="meta">${esc(f.generated_at ? 'Generated '+f.generated_at : 'Not generated')}</p><button type="button" class="btn btn-secondary" data-fca-open="${esc(f.id)}">Open FCA</button></article>`).join('') || '<p class="empty-state">No FCAs for this selection.</p>';
    el('fca-pages').innerHTML=`<button type="button" class="btn btn-secondary" id="fca-prev" ${page<=1?'disabled':''}>Previous</button><span>Page ${page}</span><button type="button" class="btn btn-secondary" id="fca-next" ${!data.more?'disabled':''}>Next</button>`;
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
      if(node.closest('#fca-fields'))dirty();
    });
    el('fca-fields').addEventListener('input',event=>{
      const node=event.target;
      if(node.dataset.fcaField)rows[Number(node.dataset.row)][node.dataset.fcaField]=node.value;
      dirty();
    });
    document.addEventListener('click',event=>{
      const node=event.target.closest('button'); if(!node)return;
      const id=node.id;
      if(id==='fca-close') {el('fca-editor').classList.remove('open');if(el('fca-list'))run(()=>load(listPage));}
      if(id==='fca-clear-selection'){selected.clear();syncSelection();}
      if(id==='fca-from-queue')run(()=>open(null,[...selected.values()].map(r=>({...r}))));
      if(id==='fca-new')run(()=>open());
      if(node.dataset.fcaOpen)run(()=>open(node.dataset.fcaOpen));
      if(id==='fca-find')run(search);
      if(id==='fca-calendar'||id==='fca-filter-calendar')run(()=>{
        const filtering=id==='fca-filter-calendar',input=el(filtering?'fca-filter-date':'fca-date'),picker=el(filtering?'fca-filter-native-date':'fca-native-date');
        picker.value=input.value?isoDate(input.value):'';
        if(picker.showPicker)picker.showPicker();else picker.click();
      });
      if(node.dataset.fcaAdd!==undefined){
        const row=options.cases[Number(node.dataset.fcaAdd)],kind=el('fca-kind').value;
        if(rows.some(r=>r.case_id===row.id&&r.kind===kind)){message('This case is already in this section.');return;}
        rows.push({...row,kind,case_id:row.id});dirty();renderRows();
      }
      if(id==='fca-add-manual'){
        if(!options.scopes?.length){message('Your current scope cannot add manual collection customers.');return;}
        rows.push({kind:'collection',case_id:'',name:'',...options.scopes[0]});dirty();renderRows();
      }
      if(node.dataset.fcaRemove!==undefined){rows.splice(Number(node.dataset.fcaRemove),1);dirty();renderRows();}
      if(id==='fca-prev')run(()=>load(listPage-1));
      if(id==='fca-next')run(()=>load(listPage+1));
      if(id==='fca-preview-button')run(async()=>{
        node.disabled=true;
        try {const payload=body(),data=await request('/preview/',payload);el('fca-preview').innerHTML=data.html;el('fca-warnings').textContent=data.warnings.join(' ');previewBody=JSON.stringify(payload);el('fca-generate').disabled=false;message('Review the FCA below, then generate.');el('fca-preview').scrollIntoView({block:'start',behavior:'smooth'});}
        finally{node.disabled=false;}
      });
      if(id==='fca-generate')run(async()=>{
        if(previewBody!==JSON.stringify(body())){dirty();throw new Error('Preview the changed FCA before generating.');}
        node.disabled=true;
        try {
          const data=await request(current?`/${current.id}/save/`:'/save/',{...body(),generate:true});
          current=data.fca;downloads=data.downloads;rows=current.rows;el('fca-title').textContent=current.reference;el('fca-preview').innerHTML=data.html;
          el('fca-downloads').hidden=false;selected.clear();syncSelection();previewBody='';message('FCA generated. Excel and PDF contain this copy.');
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
    el('fca-native-date').addEventListener('change',()=>{el('fca-date').value=displayDate(el('fca-native-date').value);dirty();});
    el('fca-filter-native-date')?.addEventListener('change',()=>{el('fca-filter-date').value=displayDate(el('fca-filter-native-date').value);});
    el('fca-filter')?.addEventListener('submit',event=>{event.preventDefault();run(()=>load());});
    el('fca-filter')?.addEventListener('reset',()=>{el('fca-filter-date').value='';run(()=>load());});
    syncSelection();
  }
  window.PortalFca={init,load};
})();
