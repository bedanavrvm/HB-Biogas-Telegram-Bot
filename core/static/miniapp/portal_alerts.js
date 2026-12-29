(() => {
  'use strict';
  const sections = [
    ['Personal','user','#portal-settings-account,#portal-personal-settings-form,#portal-private-alerts,.portal-settings-about'],
    ['Tables','columns-3','#portal-table-layouts'],
    ['Teams','users','#portal-branch-teams,#portal-teams,#portal-approval-delegation'],
    ['Targets','timer','#portal-tat-target-settings,#portal-alert-targets'],
    ['Finance','wallet','#portal-packages,#requisition-sequence-panel,#portal-payment-sequence-settings'],
    ['Reminders','bell','#portal-alerts'],
    ['Reports','mail','#portal-report-email-settings'],
    ['Recovery','refresh-cw','#portal-recovery,#portal-settings-operations'],
  ];
  const el = id => document.getElementById(id);
  const icons = root => window.lucide?.createIcons({root});

  async function mount({apiFetch, post, escapeHtml: esc, showToast}) {
    const nav = el('portal-settings-tabs');
    if (!nav || nav.childElementCount) return;
    let active = 'Personal';
    function tabs() {
      nav.replaceChildren();
      for (const [title, icon, selector] of sections) {
        const panels = [...el('page-settings').querySelectorAll(selector)];
        for (const p of panels) p.classList.toggle('portal-tab-inactive', title !== active);
        if (!panels.some(p => !p.closest('[hidden]'))) continue;
        const button = document.createElement('button');
        button.type = 'button';
        button.innerHTML = `<i data-lucide="${icon}" aria-hidden="true"></i>${title}`;
        button.setAttribute('aria-pressed', String(active === title));
        button.onclick = () => {
          active = title;
          tabs();
          [...nav.children].find(b => b.textContent === title)?.focus({preventScroll:true});
          window.dispatchEvent(new Event('resize'));
        };
        nav.append(button);
      }
      nav.style.setProperty('--portal-tab-count', Math.min(nav.childElementCount, 4));
      nav.style.setProperty('--portal-wide-count', nav.childElementCount);
      icons(nav);
    }
    tabs();
    const personal = el('portal-private-alerts');
    const teams = el('portal-teams');
    const targets = el('portal-alert-targets');
    const alerts = el('portal-alerts');
    const labels = {group:'Telegram group', dm:'Telegram DM',email:'Email',whatsapp:'WhatsApp'};
    const checks = (enabled, privateOnly=false) => Object.entries(labels).filter(([key]) => !privateOnly || key !== 'group')
      .map(([key,label]) => `<label class="portal-settings-check"><input type="checkbox" value="${key}" ${enabled.includes(key)?'checked':''}>${label}</label>`).join('');
    const selected = node => [...node.querySelectorAll('input:checked:not(#daily-alerts)')].map(i=>i.value);
    const options = (list,value) => Object.entries(list).map(([id,label]) =>
      `<option value="${esc(id)}" ${id===value?'selected':''}>${esc(label)}</option>`).join('');
    async function request(operation) {
      const {ok,data} = await operation;
      if (!ok || !data?.ok) throw new Error(data?.error || 'Could not load Portal reminders.');
      return data.data;
    }
    function bind(button, fn) {
      button.onclick = async () => {
        button.disabled = true;
        try { await fn(); }
        catch (e) { showToast(e.message,'error'); }
        finally { button.disabled = false; }
      };
    }
    function configure(data) {
      let {policy, group, staff, stages, history} = data;
      let dirty = false;
      const route = row => {
        const card = document.createElement('details');
        card.className = 'portal-route';
        card.open = !row;
        const r = row || {};
        const branches = Object.fromEntries([...data.branches, ...(r.branch?[r.branch]:[])].map(b=>[b,b]));
        const person = value => (value && !staff[value] ? '<option selected value="">Replace inactive staff</option>' : '') + options(staff,value);
        card.innerHTML = `<summary></summary><div class="portal-settings-grid">
          <label>Responsibility<select name="stage">${options(stages,r.stage)}</select></label>
          <label>Branch<select name="branch"><option value="">All branches</option>${options(branches,r.branch)}</select></label>
          <label>Officer<select name="primary" required><option value="">Choose officer</option>${person(r.primary)}</select></label>
          <label>Manager<select name="manager"><option value="">No manager</option>${person(r.manager)}</select></label></div>
          <button type="button" class="btn btn-secondary">Remove route</button>`;
        const update = () => {
          const [stage,branch,primary,manager] = [...card.querySelectorAll('select')].map(s=>s.selectedOptions[0].textContent);
          card.querySelector('summary').innerHTML = `${esc(stage)} · ${esc(branch)}<small>${esc(primary)} → ${esc(manager)}</small>`;
        };
        update();
        card.onchange = update;
        card.querySelector('button').onclick = () => { card.remove(); dirty = true; };
        el('portal-routes').append(card);
      };
      const save = '<button type="button" class="btn btn-primary save-routing">Save reminder settings</button>';
      teams.innerHTML = `<h2>Escalation teams</h2><p class="field-help">Branch assignments take priority over all-branch routes.</p>
        <div id="portal-routes"></div><button type="button" class="btn btn-secondary" id="add-route">Add route</button>${save}`;
      policy.routes.forEach(route);
      el('add-route').onclick = () => { route(); dirty = true; };
      targets.innerHTML = `<h2>Reminder thresholds</h2><div class="portal-settings-grid">
        <label>Warn before deadline (min)<input type="number" min="0" id="warning_minutes" value="${policy.warning_minutes}"></label>
        <label>Escalate after deadline (min)<input type="number" min="0" id="manager_minutes" value="${policy.manager_minutes}"></label>
        <label>Payment inactivity (min)<input type="number" min="1" id="finance_minutes" value="${policy.finance_minutes}"></label></div>
        <p class="field-help">Zero disables early warnings or escalates immediately. Revisits follow the agreed date.</p>${save}`;
      alerts.innerHTML = `<h2>Delivery</h2><div class="portal-settings-grid">${checks(policy.channels)}
        <label class="portal-settings-check"><input type="checkbox" id="daily-alerts" ${policy.scheduled?'checked':''}>Daily</label>
        <label>Nairobi time<input type="time" id="alert-time" value="${esc(policy.time)}"></label></div>${save}
        <div class="portal-settings-action-row"><button type="button" id="alert-preview" class="btn btn-secondary">Preview</button>
        <button type="button" id="alert-send" class="btn btn-primary">Send now</button></div>
        <div id="alert-results" aria-live="polite"></div><h2>Recent deliveries</h2><div id="alert-history"></div>`;
      function receipts() {
        el('alert-history').innerHTML = history.map(r=>`<p><strong>${esc(r.reference)} · ${esc(r.state)}</strong>
          <small>${esc(stages[r.stage])} · ${labels[r.channel]} ${esc(staff[r.recipient] || '')} · ${esc(r.at)}</small></p>`).join('') || 'No deliveries yet.';
      }
      receipts();
      for (const panel of [teams,targets,alerts]) {
        panel.hidden = false;
        panel.oninput = () => { dirty = true; };
        bind(panel.querySelector('.save-routing'), async () => {
          const routes = [...teams.querySelectorAll('details')].map(card=>Object.fromEntries(
            [...card.querySelectorAll('select')].map(s=>[s.name,s.value])));
          const result = await request(post({action:'save',group,version:policy.version,routes,
            channels:selected(alerts),scheduled:el('daily-alerts').checked,time:el('alert-time').value,
            ...Object.fromEntries([...targets.querySelectorAll('input')].map(i=>[i.id,i.valueAsNumber]))}));
          policy = result.policy;
          dirty = false;
          el('alert-results').replaceChildren();
          showToast('Reminder settings saved.','success');
        });
      }
      for (const action of ['preview','send']) bind(el('alert-'+action),async () => {
        if (dirty) throw new Error('Save reminder settings first.');
        if (action==='send' && !window.confirm('Send all due reminders now, including those already sent today?')) return;
        // Continue a bounded send with the same request key so retries skip reserved cases.
        const payload = {action,group,version:policy.version};
        const counts = {accepted:0, failed:0, uncertain:0};
        let run;
        do {
          const result = await request(post(payload));
          history = result.history;
          receipts();
          run = result.run;
          for (const key in counts) counts[key] += Number(run[key] || 0);
          if (run.more) el('alert-results').textContent = 'Sending… ' + counts.accepted + ' accepted';
        } while (run.more);
        Object.assign(run, counts);
        const due = run.items.filter(r=>r.ready);
        el('alert-results').innerHTML = `<strong>${due.length} due</strong> ${action==='send'?
          `· ${run.accepted} accepted · ${run.failed} failed · ${run.uncertain} unconfirmed`:''}` +
          [...due,...run.items.filter(r=>!r.ready)].map(r=>`<p><strong>${esc(r.reference)} · ${esc(stages[r.stage])}</strong>
          <small>${esc([r.branch,r.position,r.timing,r.due].filter(Boolean).join(' · '))}</small>
          <small>${esc((r.issues || []).join(' · '))}</small></p>`).join('');
      });
      if (Object.keys(data.groups).length>1) {
        const chooser = document.createElement('select');
        chooser.setAttribute('aria-label','Portal reminder group');
        chooser.innerHTML = options(data.groups,group);
        nav.before(chooser);
        chooser.onchange = async () => {
          if (dirty && !window.confirm('Discard unsaved routing changes?')) { chooser.value=group; return; }
          chooser.disabled = true;
          try {
            const next = await request(apiFetch('/settings/reminders/?group='+encodeURIComponent(chooser.value)));
            chooser.remove();
            configure(next);
          } catch(e) { chooser.value=group; chooser.disabled=false; showToast(e.message,'error'); }
        };
      }
      tabs();
    }
    try {
      const data = await request(apiFetch('/settings/reminders/'));
      personal.hidden = false;
      personal.innerHTML = `<h2>My Portal reminders</h2><div class="portal-settings-grid">${checks(data.channels,true)}</div>
        <p class="field-help">Selecting WhatsApp gives consent for reminders on your current staff number.</p>
        <button type="button" class="btn btn-secondary">Save channels</button>`;
      bind(personal.querySelector('button'), async () => {
        await request(post({action:'preferences',channels:selected(personal)}));
        showToast('Channels saved.','success');
      });
      if (data.policy) configure(data);
      else tabs();
      await window.PortalBranchTeams?.mount({post,esc,bind,request,options,showToast});
      tabs();
    } catch(e) { showToast(e.message,'error'); }
  }
  window.PortalAlerts = {mount};
})();
