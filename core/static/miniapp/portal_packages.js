'use strict';

window.PortalPackages = {
  init({apiFetch, setButtonLoading, showToast, state}) {
    const el = id => document.getElementById(id);
    const panel = el('portal-packages');
    if (!panel || !panel.hidden) return;
    panel.hidden = false;
    const form = el('package-editor');
    const picker = el('package-picker');
    const feedback = el('package-feedback');
    const more = el('package-more');
    const url = '/settings/payment-packages/';
    const fields = {supplier:'Supplier price', base:'Financing base', insurance:'Insurance (%)',
      discount:'Discount', promo:'Promotion included'};
    const standard = [3, 6, 9, 12, 15, 18, 24];
    let packages, selected, dirty = false;

    function numberField(label, name, value, required) {
      const min = required && !['supplier','base'].includes(name) ? 0 : 1;
      return `<label>${label}<input name="${name}" type="number" inputmode="numeric" min="${min}"
        max="${name === 'insurance' ? 100 : 999999999}" ${required ? 'required' : ''}
        value="${Number.isInteger(value) ? value : ''}"></label>`;
    }

    function edit(key) {
      selected = key;
      dirty = false;
      const item = packages[key] || {name:'', instalments:{}, discount:4500, promo:0};
      picker.value = key;
      form.elements.productName.value = item.name;
      form.elements.availability.value = item.active === false ? 'inactive' : 'active';
      form.elements.kind.value = key.startsWith('rodi') ? 'rodi' : 'standard';
      form.elements.kind.disabled = Boolean(key);
      el('package-prices').innerHTML = Object.entries(fields)
        .map(([name,label]) => numberField(label, name, item[name], true)).join('');
      el('package-months').innerHTML = Array.from({length:24}, (_,i) =>
        numberField(`${i+1} mo`, 'month'+(i+1), item.instalments[i+1], false)).join('');
      for (let m=1; m<=24; m++) {
        const input = form.elements['month'+m];
        input.parentElement.hidden = !standard.includes(m) && !input.value;
      }
      more.hidden = false;
      form.hidden = false;
    }

    function render(items, key) {
      packages = items;
      const entries = Object.entries(items);
      state.paymentPackages = Object.fromEntries(entries.filter(([,p]) => p.active !== false));
      el('package-count').textContent = Object.keys(state.paymentPackages).length + ' active';
      picker.replaceChildren(...entries.map(([id,p]) =>
        new Option(p.name + (p.active === false ? ' (inactive)' : ''), id)), new Option('+ New package', ''));
      edit(key ?? entries[0]?.[0] ?? '');
    }

    panel.ontoggle = async () => {
      if (!panel.open || packages) return;
      feedback.textContent = 'Loading packages…';
      try {
        const {ok,data} = await apiFetch(url);
        if (!ok || !data?.ok) throw new Error(data?.error || 'Reopen to retry.');
        render(data.packages);
        feedback.textContent = '';
      } catch (e) { feedback.textContent = e.message; }
    };
    form.oninput = e => { if (e.target !== picker) dirty = true; };
    picker.onchange = () => {
      if (dirty && !window.confirm('Discard unsaved package changes?')) {
        picker.value = selected;
        return;
      }
      feedback.textContent = '';
      edit(picker.value);
    };
    more.onclick = () => {
      el('package-months').querySelectorAll('label').forEach(label => { label.hidden = false; });
      more.hidden = true;
    };
    form.onsubmit = async event => {
      event.preventDefault();
      const values = new FormData(form);
      const terms = {name:values.get('productName').trim(), instalments:{}};
      for (const name of Object.keys(fields)) terms[name] = Number(values.get(name));
      for (let m=1; m<=24; m++) {
        const amount = values.get('month'+m);
        if (amount) terms.instalments[m] = Number(amount);
      }
      const key = selected || values.get('kind') + terms.name.toLowerCase().replace(/[^a-z0-9]/g,'').slice(0,55);
      const body = {key, version:packages[selected]?.version || '', terms, active:values.get('availability') === 'active'};
      const button = form.querySelector('[type=submit]');
      if (button.disabled || !window.confirm('Save ' + terms.name + ' for all Portal branches?')) return;
      setButtonLoading(button,true,'Saving');
      const controls = [...form.querySelectorAll('input,select,button:enabled')].filter(c => !c.disabled);
      controls.forEach(c => { c.disabled = true; });
      try {
        const {ok,data} = await apiFetch(url,{method:'POST',body:JSON.stringify(body)});
        if (!ok || !data?.ok) throw new Error(data?.error || 'Could not save this package.');
        render(data.packages,key);
        feedback.textContent = '';
        showToast('Package saved.', 'success');
      } catch (e) { feedback.textContent = e.message; showToast(e.message,'error'); }
      finally {
        controls.forEach(c => { c.disabled = false; });
        form.elements.kind.disabled = Boolean(selected);
        setButtonLoading(button,false);
      }
    };
  }
};
