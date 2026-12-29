(() => {
  'use strict';
  async function mount({post, esc, bind, request, options, showToast}) {
    const root = document.getElementById('portal-branch-teams');
    if (!root) return;
    let group, version, dirty = false;
    const send = (action, body = {}) => request(post({action:'teams_'+action, group, version, ...body}));
    const find = selector => root.querySelector(selector);
    const button = (id, label, primary=false) =>
      `<button type="button" class="btn btn-${primary?'primary':'secondary'}" data-team="${id}">${label}</button>`;
    const on = (id, fn, node=root) => bind(node.querySelector(`[data-team="${id}"]`), fn);
    const discard = () => !dirty || window.confirm('Discard unsaved branch changes?');

    function render(data) {
      if (!data.policy || (!data.edit && !data.policy.enabled)) return;
      const {policy, edit, groups} = data;
      group = data.group;
      version = policy.version;
      dirty = false;
      const teams = policy.teams;
      root.hidden = false;
      root.innerHTML = `<h2>Branch routing · ${policy.enabled?'Active':'Off'}</h2>
        <label>Group<select id="team-group">${options(groups,group)}</select></label>
        <div id="team-editor"></div><div id="team-review"></div>`;
      const chooser = find('#team-group');
      chooser.onchange = async () => {
        if (!discard()) { chooser.value=group; return; }
        chooser.disabled=true;
        try { render(await send('load',{group:chooser.value})); }
        catch(e) { chooser.value=group; chooser.disabled=false; showToast(e.message,'error'); }
      };
      if (edit) {
        const editor = find('#team-editor');
        editor.innerHTML = `<div class="portal-settings-grid">
          <label>EcoConserve default county<select id="team-eco"></select></label>
          ${button('county','Save county')}</div>
          <p class="field-help">Applies to new cases with no county.</p>
          <p class="field-help">Officers share branch cases. Constituencies override county defaults.</p>
          <div id="team-list"></div>
          <div class="portal-settings-grid"><label>Branch<select id="team-branch"></select></label>
          ${button('add','Add branch')}</div>
          <div class="portal-settings-grid">${policy.enabled?'':button('draft','Save draft')}
          ${button('preview','Preview routing',true)}</div><div id="team-impact" aria-live="polite"></div>`;
        const eco=find('#team-eco'), county=policy.eco_county??'Nakuru';
        eco.add(new Option('Off',''));
        for(const name of Object.values(data.counties)){
          eco.add(new Option(name,name,false,name.toLowerCase()===county.toLowerCase()));
        }
        if(county&&!eco.value)eco.add(new Option(county,county,false,true));
        on('county',async()=>{
          const saved=await send('county',{county:eco.value});
          version=saved.policy.version;
          find('#team-impact').replaceChildren();
          showToast('Default county saved.','success');
        });
        const impact = find('#team-impact');
        const changed = () => { dirty=true; impact.replaceChildren(); };
        const available = () => {
          const select = find('#team-branch');
          select.innerHTML = options(Object.fromEntries(Object.entries(data.branches)
            .filter(([key]) => !teams.some(t => t.branch===key))));
          find('[data-team="add"]').disabled = !select.value;
          select.closest('.portal-settings-grid').classList.toggle('portal-tab-inactive', !select.value);
        };
        function card(team, open=false) {
          const node = document.createElement('details');
          node.className='portal-route';
          node.open=open;
          const eligible = list => Object.entries(list).filter(([,p]) =>
            p.branches.includes('') || p.branches.includes(team.branch.toLowerCase()));
          const managers = Object.fromEntries(eligible(data.managers).map(([id,p]) => [id,p.name]));
          const officers = eligible(data.officers);
          const invalid = team.officers.filter(id => !officers.some(([key]) => key===id));
          node.innerHTML = `<summary>${esc(team.branch)}<small></small></summary>
            <label>Head of Rural<select><option value="">Choose manager</option>${options(managers,team.manager)}</select></label>
            <h3>JBL officers</h3><div class="portal-settings-grid">${officers.map(([id,p]) =>
              `<label class="portal-settings-check"><input type="checkbox" value="${esc(id)}"
              ${team.officers.includes(id)?'checked':''}>${esc(p.name)}</label>`).join('') || 'No eligible officers'}</div>
            ${invalid.length?'<p class="field-help">Some officers are no longer eligible. Review the roster before saving.</p>':''}
            <div class="areas"></div>${button('remove','Remove branch')}`;
          const summary = () => {
            node.querySelector('small').textContent = [managers[team.manager] || 'No manager',
              team.officers.length===1?'1 officer':team.officers.length+' officers',
              team.counties.length===1?'1 county':team.counties.length+' counties',
              team.exceptions.length===1?'1 exception':team.exceptions.length+' exceptions'].join(' · ');
          };
          const manager = node.querySelector('select');
          manager.onchange = () => { team.manager=manager.value; changed(); summary(); };
          node.querySelectorAll('input').forEach(input => input.onchange = () => {
            team.officers=Array.from(node.querySelectorAll('input:checked'),i=>i.value);
            changed(); summary();
          });
          for (const [key,label] of [['counties','Counties'],['exceptions','Constituency exceptions']]) {
            const area = document.createElement('div');
            node.querySelector('.areas').append(area);
            function refresh() {
              area.innerHTML = `<label>${label}<select aria-label="${label}"><option value="">Add…</option>
                ${options(Object.fromEntries(Object.entries(data[key]).filter(([id]) => !team[key].includes(id))))}
                </select></label>`;
              for (const id of team[key]) {
                const remove = document.createElement('button');
                remove.type='button';
                remove.className='btn btn-secondary';
                remove.textContent=(data[key][id] || id)+' ×';
                remove.setAttribute('aria-label','Remove '+(data[key][id] || id));
                remove.onclick=()=>{ team[key]=team[key].filter(v=>v!==id); changed(); refresh(); };
                area.append(remove);
              }
              area.querySelector('select').onchange=e=>{
                if (e.target.value) { team[key].push(e.target.value); changed(); refresh(); }
              };
              summary();
            }
            refresh();
          }
          on('remove',()=>{
            teams.splice(teams.indexOf(team),1); node.remove(); changed(); available();
          },node);
          find('#team-list').append(node);
        }
        teams.forEach(t=>card(t));
        available();
        find('[data-team="add"]').onclick=()=>{
          const branch=find('#team-branch').value;
          const team={branch,manager:'',officers:[],counties:[],exceptions:[]};
          teams.push(team); card(team,true); changed(); available();
        };
        if (!policy.enabled) on('draft',async()=>render(await send('draft',{teams})));
        on('preview',async()=>{
          const snapshot=JSON.stringify(teams);
          const p=await send('preview',{teams});
          if (snapshot!==JSON.stringify(teams) || !editor.isConnected) return;
          impact.innerHTML=`<p>${p.unassigned} unassigned cases ·
            ${p.uncovered} cases outside teams</p><p>Officers without a branch · ${esc(p.excluded.join(', ') || 'None')}</p>
            <details class="portal-route"><summary>Coverage · ${p.unmapped.length} unmapped counties</summary>
            ${teams.map(t=>`<p><strong>${esc(t.branch)}</strong><br>${esc([...t.counties.map(c=>data.counties[c]),
              ...t.exceptions.map(c=>data.exceptions[c])].join(', ') || 'No automatic intake')}</p>`).join('')}
            <p>Unmapped · ${esc(p.unmapped.join(', ') || 'None')}</p></details>
            <p class="field-help">Access changes immediately. Existing cases keep their branch.</p>
            ${button('activate',policy.enabled?'Apply changes':'Activate routing',true)}`;
          on('activate',async()=>render(await send('activate',{teams,token:p.token})));
        });
      }
      if (!policy.enabled) return;
      const review=find('#team-review');
      const branches=Object.fromEntries(teams.map(t=>[t.branch,t.branch]));
      function cases(page, search='') {
        review.innerHTML=`<h3>${search?'Matching cases':'Unassigned'} · ${page.total}</h3>
          <div class="portal-settings-grid"><label>Case reference<input placeholder="JBL-…" value="${esc(search)}"></label>
          ${button('search','Search')}</div>`;
        on('search',async()=>{
          const value=review.querySelector('input').value.trim();
          cases(await send('load',{search:value}),value);
        });
        for (const c of page.cases) {
          const node=document.createElement('details');
          node.className='portal-route';
          node.innerHTML=`<summary>JBL-${c.reference} · ${esc(c.name)}<small>
            ${esc([c.county,c.constituency,c.branch || 'Unassigned'].filter(Boolean).join(' · '))}</small></summary>
            <p>Source branch · ${esc(c.source || '—')}<br>Suggested · ${esc(c.suggestion || '—')}</p>
            <label>Branch<select><option value="">Choose branch</option>${options(branches)}</select></label>
            <label>Reason<input required maxlength="500"></label>${button('assign','Assign branch',true)}`;
          review.append(node);
          on('assign',async()=>{
            const branch=node.querySelector('select').value, reason=node.querySelector('input').value.trim();
            if (!branch || !reason) throw new Error('Choose a branch and enter a reason.');
            cases(await send('assign',{reference:c.reference,revision:c.revision,branch,reason}));
            showToast('Branch assigned.','success');
          },node);
        }
        for (const [id,label,offset] of [['prev','Previous',page.offset-10],['next','Next',page.offset+10]]) {
          if (offset<0 || offset>=page.total) continue;
          review.insertAdjacentHTML('beforeend',button(id,label));
          on(id,async()=>cases(await send('load',{offset,search}),search));
        }
      }
      cases(data);
    }
    render(await send('load'));
  }
  window.PortalBranchTeams={mount};
})();
