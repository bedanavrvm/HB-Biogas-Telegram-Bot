(() => {
  'use strict';
  const api = window.PortalMiniAppApi || {};
  const utils = window.MiniAppUtils || {};
  const helpers = window.PortalMiniAppHelpers || {};
  const tg = window.Telegram?.WebApp;
  const editableFields = ['National ID', 'Primary Phone', 'Secondary Phone', 'Application Action', 'Additional Unit Reason', 'County', 'HBG Visit Date', 'Deposit Paid to HB', 'HB Sales Person'];
  const requiredFields = ['Customer Name', 'National ID', 'Primary Phone', 'Secondary Phone', 'County', 'HBG Visit Date', 'Deposit Paid to HB', 'HB Sales Person'];
  let batches = [], active = null, gridApi = null, gridAssetPromise = null;
  let search = '', needsReviewOnly = false, mappingOpen = false, commitRequestKey = '';
  let commitRecovery = null;
  let reviewMode = 'table';
  try { reviewMode = sessionStorage.getItem('portal-farmup-review-mode') === 'carousel' ? 'carousel' : 'table'; } catch (_) {}
  let carouselIndex = 0, pickerActive = false, pickerHadSelection = false;
  let gridLayoutFrame = 0;
  let publicationRefreshTimer = null;

  function node(id) { return document.getElementById(id); }
  function activeScreen() { return node('portal-screen')?.dataset.screen === 'farmup'; }
  function can(key) { return window.PortalAppShell?.hasCapability?.(key) !== false; }
  function escapeHtml(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function requestId(prefix) { return utils.createRequestId?.(prefix) || `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2)}`; }
  function icon(name) { return `<i data-lucide="${name}" aria-hidden="true"></i>`; }
  function setLoading(button, loading, label = 'Working') {
    if (utils.setButtonLoading) return utils.setButtonLoading(button, loading, label);
    if (!button) return;
    if (loading) { button.dataset.label = button.textContent; button.disabled = true; button.textContent = label; }
    else { button.disabled = false; button.textContent = button.dataset.label || button.textContent; }
  }
  function feedback(message, tone = 'info') {
    const target = node('portal-farmup-feedback'); if (!target) return;
    target.className = `portal-import-feedback ${tone}`; target.textContent = message;
  }
  function showUploadFile(form, filename, uploaded = false) {
    const label = form?.querySelector('[data-farmup-file-label]');
    if (!label) return;
    label.textContent = uploaded ? `Uploaded: ${filename}` : `Selected: ${filename}`;
    const fileControl = label.closest('.farmup-file-control, .invoice-upload-dropzone');
    if (fileControl) fileControl.dataset.uploadState = uploaded ? 'uploaded' : 'selected';
    const status = form.querySelector('[data-farmup-upload-status]');
    if (status) status.textContent = uploaded ? 'CSV uploaded successfully. Review the rows below, or tap to choose another file.' : 'File selected. Tap Upload CSV to continue.';
  }
  function isBlank(value) { return !String(value ?? '').trim(); }
  function normalized(value) { return String(value ?? '').trim().replace(/\s+/g, ' ').toLocaleLowerCase(); }
  function fieldEdited(row, field) { return normalized(row[field]) !== String(row._baseline?.[field] ?? ''); }
  function editedFields(row) { return (active?.editable_fields || editableFields).filter(field => fieldEdited(row, field)); }
  function rowWorkflowChanged(row) { return row.disposition !== row._baselineDisposition || Boolean(row.approved) !== row._baselineApproved; }
  function syncDirtyProtection() {
    const dirty = (active?.rows || []).some(row => editedFields(row).length || rowWorkflowChanged(row));
    utils.setCloseProtection?.('portal-farmup-review-dirty', dirty);
  }
  function clearDirtyProtection() { utils.setCloseProtection?.('portal-farmup-review-dirty', false); }
  function localIssues(row) {
    const issues = [];
    requiredFields.forEach(field => { if (isBlank(row[field])) issues.push({severity:'blocker', field, message:`${field} is required`}); });
    if (!['update_existing', 'create_additional_unit'].includes(row['Application Action'] || 'update_existing')) issues.push({severity:'blocker', field:'Application Action', message:'Application Action must be selected'});
    if (row['Application Action'] === 'create_additional_unit' && isBlank(row['Additional Unit Reason'])) issues.push({severity:'blocker', field:'Additional Unit Reason', message:'Additional Unit Reason is required'});
    const nationalId = String(row['National ID'] || '').trim();
    if (nationalId && !/^\d{1,9}$/.test(nationalId)) issues.push({severity:'blocker', field:'National ID', message:'National ID must contain 1 to 9 digits only'});
    return issues;
  }
  function fieldInvalid(row, field) {
    return (row._issues || []).some(issue => issue.severity === 'blocker' && (
      issue.field === field || String(issue.message || '').toLocaleLowerCase().startsWith(field.toLocaleLowerCase())
    ));
  }
  function applyIssues(row, issues) {
    row._issues = Array.isArray(issues) ? issues : localIssues(row);
    const blocker = row._issues.some(item => item.severity === 'blocker');
    const warning = row._issues.some(item => item.severity === 'warning');
    row._state = blocker ? 'needs_correction' : (warning ? 'warning' : 'ready');
    if (blocker || (warning && !row.warning_acknowledged)) row.approved = false;
  }
  function prepareRows() {
    (active?.rows || []).forEach(row => {
      row.warning_acknowledged = Boolean(row.warning_acknowledged);
      const validation = (active.validation || []).find(item => String(item.row_id) === String(row.row_id));
      row.disposition = validation?.disposition || row.disposition || (row.approved ? 'commit_now' : 'hold');
      row.approved = row.disposition === 'commit_now';
      row.update_acknowledged = Boolean(validation?.update_acknowledged ?? row.update_acknowledged);
      row._match = validation?.match || row._match || {kind:'unknown', changed_fields:[]};
      applyIssues(row, validation?.issues || localIssues(row));
      if (!row._baseline) row._baseline = Object.fromEntries((active.editable_fields || editableFields).map(field => [field, normalized(row[field])]));
      if (row._baselineDisposition === undefined) row._baselineDisposition = row.disposition;
      if (row._baselineApproved === undefined) row._baselineApproved = Boolean(row.approved);
    });
  }
  function rowSelectable(row) { if (['unchanged','identity_conflict'].includes(row?._match?.kind)) return false; if (!['commit_now','hold'].includes(row?.disposition)) return false; return row?._state === 'ready' || (row?._state === 'warning' && row.warning_acknowledged); }
  function visibleReviewRows() {
    const term = search.trim().toLocaleLowerCase();
    return (active?.rows || []).filter(row => (!needsReviewOnly || row._state !== 'ready') && (!term || Object.values(row).some(value => typeof value !== 'object' && String(value ?? '').toLocaleLowerCase().includes(term))));
  }
  function reviewCounts() {
    const rows = active?.rows || [], visibleIds = new Set(visibleReviewRows().map(row => String(row.row_id)));
    const filterActive = Boolean(search.trim() || needsReviewOnly);
    return {
      selected: rows.filter(r => r.approved && rowSelectable(r)).length,
      creates: rows.filter(r => r.approved && ['new','additional_unit'].includes(r._match?.kind)).length,
      updates: rows.filter(r => r.approved && r._match?.kind === 'update').length,
      unchanged: rows.filter(r => r._match?.kind === 'unchanged' || r.disposition === 'already_committed').length,
      held: rows.filter(r => r.disposition === 'hold').length,
      excluded: rows.filter(r => ['exclude','excluded'].includes(r.disposition)).length,
      removed: rows.filter(r => r._source_state === 'removed').length,
      unresolved: rows.filter(r => r._state !== 'ready' && !r.approved).length,
      hidden: rows.filter(r => r.approved && filterActive && !visibleIds.has(String(r.row_id))).length,
      valid: rows.filter(r => rowSelectable(r)).length,
      editedCells: rows.reduce((total, row) => total + editedFields(row).length, 0),
      editedRows: rows.filter(row => editedFields(row).length).length,
    };
  }
  function updateSummary() {
    const c = reviewCounts(), target = node('farmup-selection-summary');
    if (target) target.innerHTML = `<span class="selected"><strong>${c.selected}</strong><small>to commit</small></span><span class="edited"><strong>${c.editedCells}</strong><small>edits</small></span><span><strong>${c.held}</strong><small>held</small></span><span class="danger"><strong>${c.unresolved}</strong><small>unresolved</small></span>${c.hidden ? `<span><strong>${c.hidden}</strong><small>selected hidden</small></span>` : ''}`;
    const selectAll = node('farmup-select-all'); if (selectAll) selectAll.title = `Select all ${c.valid} eligible cases`;
    if (node('farmup-commit')) node('farmup-commit').disabled = !c.selected;
    syncDirtyProtection();
  }
  function loadGridAssets() {
    if (window.agGrid) return Promise.resolve();
    if (gridAssetPromise) return gridAssetPromise;
    const config = window.PORTAL_CONFIG || {};
    (config.farmupAgGridStyles || []).forEach(href => { if (!document.querySelector(`link[href="${href}"]`)) { const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = href; document.head.append(link); } });
    gridAssetPromise = new Promise((resolve, reject) => { const script = document.createElement('script'); script.src = config.farmupAgGridScript; script.onload = resolve; script.onerror = () => reject(new Error('The FarmUp table could not be loaded.')); document.head.append(script); });
    return gridAssetPromise;
  }
  function archiveBadge(batch) {
    if (batch.archive_state === 'archived') return '<span class="badge badge-green">Drive archived</span>';
    if (batch.archive_state === 'needs_attention') return '<span class="badge badge-orange">Drive needs attention</span>';
    return '<span class="badge badge-blue">Archive pending</span>';
  }
  function publicationBadge(batch) {
    const status = batch.publication?.status;
    if (status === 'synced') return '<span class="badge badge-green">Sheet updated</span>';
    if (status === 'needs_attention') return `<button type="button" class="badge badge-orange farmup-sync-status" data-batch-id="${escapeHtml(batch.id)}">${batch.publication?.identity_review ? 'Identity review needed' : 'Sheet update needs retry'}</button>`;
    if (status === 'pending') {
      const due = batch.publication?.next_retry_at;
      const progress = `${Number(batch.publication.synced || 0)}/${Number(batch.publication.total || 0)} Sheet updates`;
      const ahead = Number(batch.publication.ahead_count || 0);
      return `<button type="button" class="badge badge-blue farmup-sync-status" data-batch-id="${escapeHtml(batch.id)}">${escapeHtml(progress)}${ahead ? ` · ${ahead} ahead` : ''}</button> <span class="badge badge-blue"${due ? ` data-sheet-retry-at="${escapeHtml(due)}"` : ''}>${due ? 'Retry timing' : 'Queued'}</span>`;
    }
    return '';
  }
  function showPublicationReceipt() {
    const receipt = node('farmup-commit-receipt');
    if (!receipt || !active) return;
    const publication = active.publication || {};
    receipt.hidden = !publication.status || publication.status === 'not_required';
    if (receipt.hidden) return;
    receipt.textContent = publication.status === 'synced'
      ? `${publication.synced || 0} Google Sheet update(s) complete.`
      : publication.status === 'needs_attention'
        ? `${publication.needs_attention || 0} Google Sheet update${publication.needs_attention === 1 ? '' : 's'} need attention.${publication.identity_review ? ` ${publication.identity_review} need identity review before retry.` : ''} Portal data is saved.`
        : `Portal data is saved. ${publication.synced || 0}/${publication.total || 0} Google Sheet updates complete.${publication.ahead_count ? ` ${publication.ahead_count} earlier update${publication.ahead_count === 1 ? ' is' : 's are'} ahead. ` : ' '}Updates continue in the background; you can leave this worklist.`;
  }
  function updatePublicationRetryTimers() {
    document.querySelectorAll('[data-sheet-retry-at]').forEach(element => {
      const due = Date.parse(element.dataset.sheetRetryAt || '');
      if (!Number.isFinite(due)) { element.textContent = 'Sheet update queued'; return; }
      const remaining = Math.max(0, Math.ceil((due - Date.now()) / 1000));
      if (!remaining) { element.textContent = 'Retry available now'; return; }
      element.textContent = remaining >= 60
        ? `Retry in about ${Math.ceil(remaining / 60)} min`
        : `Retry in about ${remaining} sec`;
      element.title = 'Estimated earliest retry time; completion may take longer.';
    });
  }
  function renderBatches() {
    const target = node('portal-farmup-list'); if (!target) return;
    const visibleBatches = batches.filter(batch => !batch.is_portal_archived);
    const pending = visibleBatches.find(batch => Number(batch.remaining_count || 0) > 0);
    const badge = node('farmup-pending-badge');
    if (badge) {
      badge.hidden = !pending;
      badge.innerHTML = pending ? `${icon('calendar-days')}<span>${escapeHtml(pending.period_label || 'Current month')}: <strong>${Number(pending.remaining_count)} rows pending review</strong></span>` : '';
    }
    const action = node('farmup-pending-action');
    if (action) {
      action.hidden = !pending || Boolean(active);
      action.innerHTML = pending ? `<button type="button" class="btn farmup-open" data-batch-id="${escapeHtml(pending.id)}">${pending.mapping_state === 'needs_mapping' ? 'Map columns to review' : `Review ${Number(pending.remaining_count)} pending rows`}${icon('arrow-right')}</button>` : '';
    }
    if (!visibleBatches.length) { target.innerHTML = '<div class="empty-state"><div class="es-title">No active FarmUp batches</div><div class="es-sub">Upload a Farmers CSV to begin. Archived records remain retained.</div></div>'; return; }
    target.innerHTML = visibleBatches.map(batch => {
      const remaining = Number(batch.remaining_count || 0);
      const attention = !batch.is_portal_archived && (remaining > 0 || batch.mapping_state === 'needs_mapping');
      const state = batch.is_portal_archived ? 'Archived' : attention ? `${remaining} remaining` : 'Completed';
      return `<article class="portal-import-card farmup-batch-card ${attention ? 'needs-review' : 'settled'}"><div class="portal-import-card-title"><div><div class="farmup-batch-name"><h3>${escapeHtml(batch.source_filename || 'Farmers CSV')}</h3><span class="farmup-version">v${Number(batch.version_number || 1)}</span></div><p>${escapeHtml(batch.period_label || '')}${batch.created_at ? ` · ${escapeHtml(batch.created_at)}` : ''}</p></div><span class="farmup-batch-state ${attention ? 'pending' : batch.is_portal_archived ? 'archived' : 'completed'}">${state}</span></div><div class="farmup-batch-counts"><span><strong>${remaining}</strong> remaining</span><span class="committed"><strong>${Number(batch.committed_count || 0)}</strong> committed</span><span>${Number(batch.total_rows || 0)} total</span></div><div class="farmup-batch-publication">${archiveBadge(batch)}${publicationBadge(batch)}</div>${batch.mapping_state === 'needs_mapping' ? '<p class="farmup-mapping-alert">Map columns before reviewing rows.</p>' : ''}<div class="portal-import-actions"><button type="button" class="btn ${attention ? 'btn-primary' : 'btn-secondary'} farmup-open" data-batch-id="${escapeHtml(batch.id)}">${batch.mapping_state === 'needs_mapping' ? 'Map columns' : attention ? 'Review rows' : 'View result'}</button>${batch.archive_state === 'needs_attention' && can('portal.farmup.stage') ? `<button type="button" class="btn btn-secondary farmup-drive-retry" data-batch-id="${escapeHtml(batch.id)}">Retry Drive archive</button>` : ''}${can('portal.farmup.stage') && !batch.is_portal_archived ? `<button type="button" class="btn btn-secondary farmup-archive" data-batch-id="${escapeHtml(batch.id)}">Archive</button>` : ''}</div></article>`;
    }).join('');
    updatePublicationRetryTimers();
    window.lucide?.createIcons?.();
  }
  async function load({silent = false} = {}) {
    if (!activeScreen()) return;
    const target = node('portal-farmup-list');
    if (!silent && target) target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div><div class="es-sub">Loading FarmUp batches...</div></div>';
    const result = await api.apiFetch('/farmup/', {}, tg);
    if (!activeScreen()) return;
    if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'FarmUp batches could not be loaded.');
    batches = (Array.isArray(result.data.batches) ? result.data.batches : []).filter(batch => batch && typeof batch === 'object');
    const current = active && batches.find(batch => batch.id === active.id || batch.worklist_id === active.worklist_id);
    if (current) { active.publication = current.publication; showPublicationReceipt(); }
    renderBatches();
    if (node('portal-farmup-upload')) node('portal-farmup-upload').hidden = !can('portal.farmup.stage');
  }
  function statusTooltip(params) { const changes = params.data?._match?.changed_fields || []; return [(params.data?._issues || []).map(item => item.message).join('; '), params.data?._match?.consequence || '', changes.length ? `Changes: ${changes.join(', ')}` : ''].filter(Boolean).join('; ') || 'This row is ready to commit.'; }
  function statusRenderer(params) {
    const wrap = document.createElement('div'); wrap.className = 'farmup-grid-status';
    const match = params.data._match?.kind;
    const label = params.data.disposition === 'committed' ? 'Committed' : (match === 'unchanged' || params.data.disposition === 'already_committed') ? 'Already committed' : match === 'update' ? 'Will update' : match === 'new' ? 'New' : params.data._state === 'needs_correction' ? 'Needs correction' : (params.data._state === 'warning' ? 'Warning' : 'Ready');
    const badge = document.createElement('span'); badge.className = `farmup-row-state ${params.data._state}`; badge.textContent = label; wrap.append(badge);
    if (params.data._state === 'warning') { const button = document.createElement('button'); button.type = 'button'; button.className = 'farmup-acknowledge'; button.textContent = params.data.warning_acknowledged ? 'Acknowledged' : (match === 'update' ? 'Acknowledge update' : 'Acknowledge'); button.setAttribute('aria-pressed', String(Boolean(params.data.warning_acknowledged))); button.addEventListener('click', event => { event.stopPropagation(); params.data.warning_acknowledged = !params.data.warning_acknowledged; if (match === 'update') params.data.update_acknowledged = params.data.warning_acknowledged; if (!params.data.warning_acknowledged) { params.data.approved = false; params.data.disposition = 'hold'; params.node.setSelected(false); } params.api.redrawRows({rowNodes:[params.node]}); if (reviewMode === 'carousel') renderCarousel(); updateSummary(); }); wrap.append(button); }
    return wrap;
  }
  function applicationActionLabel(value, row) {
    if (value === 'create_additional_unit') return 'Create a new unit';
    return row?._match?.kind === 'new' ? 'Create the first unit' : 'Use the existing unit';
  }
  function layoutGrid() {
    window.cancelAnimationFrame(gridLayoutFrame);
    gridLayoutFrame = window.requestAnimationFrame(() => {
      const grid = node('farmup-grid');
      if (!grid || reviewMode !== 'table' || grid.closest('[hidden]')) return;
      const viewport = window.visualViewport;
      let viewportBottom = (Number(viewport?.offsetTop) || 0) + (Number(viewport?.height) || window.innerHeight || 640);
      const content = document.getElementById('content');
      if (content) {
        const contentStyle = window.getComputedStyle(content);
        const contentBottom = content.getBoundingClientRect().bottom - (parseFloat(contentStyle.paddingBottom) || 0) - (parseFloat(contentStyle.borderBottomWidth) || 0);
        viewportBottom = Math.min(viewportBottom, contentBottom);
      }
      const top = grid.getBoundingClientRect().top;
      const commitHeight = node('farmup-commit')?.closest('.farmup-commit-bar')?.getBoundingClientRect().height || 0;
      // Header (32px), eight 32px data rows, and the horizontal scrollbar.
      // Keep that minimum even on a short phone viewport; the page can scroll
      // but the review table must remain useful without one-row-at-a-time work.
      grid.style.height = `${Math.max(320, Math.min(680, Math.floor(viewportBottom - top - commitHeight - 12)))}px`;
      grid.style.scrollMarginBottom = `${commitHeight + 18}px`;
      try {
        gridApi?.setColumnsPinned?.(['state'], window.innerWidth > 700 ? 'left' : null);
        gridApi?.doLayout?.();
      } catch (_) { /* Element sizing still works on older AG Grid builds. */ }
    });
  }
  function setRowField(row, field, value, input) {
    row[field] = value; active.validation = []; applyIssues(row, localIssues(row));
    if (!rowSelectable(row)) { row.disposition = 'hold'; row.approved = false; gridApi?.getRowNode(String(row.row_id))?.setSelected(false); }
    if (input) { const label = input.closest('.farmup-carousel-field'); label?.classList.toggle('edited', fieldEdited(row, field)); label?.classList.toggle('invalid', fieldInvalid(row, field)); }
    gridApi?.refreshCells({force:true}); gridApi?.redrawRows(); updateSummary();
  }
  function initializeGrid() {
    if (gridApi || !window.agGrid || !node('farmup-grid')) return;
    helpers.bindHoldToCopy?.(node('farmup-grid'), '.ag-cell:not([col-id="selected"]):not([col-id="state"])');
    window.agGrid.ModuleRegistry.registerModules([window.agGrid.AllCommunityModule]);
    const textColumn = (field, width = 150) => ({field, headerName:field, width, editable:can('portal.farmup.commit'), tooltipValueGetter:p => String(p.value || ''), cellClassRules:{'farmup-cell-edited':p => fieldEdited(p.data, field),'farmup-cell-invalid':p => fieldInvalid(p.data, field)}});
    gridApi = window.agGrid.createGrid(node('farmup-grid'), {
      theme:'legacy', rowData:active.rows || [], animateRows:false, ensureDomOrder:true, rowHeight:32, headerHeight:32, suppressMovableColumns:true, enableBrowserTooltips:true,
      alwaysShowHorizontalScroll:true, scrollbarWidth:16,
      getRowId:p => String(p.data.row_id), rowSelection:'multiple', suppressRowClickSelection:true,
      isExternalFilterPresent:() => needsReviewOnly, doesExternalFilterPass:p => !needsReviewOnly || p.data._state !== 'ready',
      defaultColDef:{sortable:true, resizable:true, suppressHeaderMenuButton:true},
      columnDefs:[
        {headerName:'#', colId:'row_number', width:48, minWidth:48, maxWidth:48, pinned:'left', lockPinned:true, sortable:false, resizable:false, valueGetter:p => p.node.rowIndex + 1},
        {headerName:'', colId:'selected', width:40, minWidth:40, maxWidth:40, pinned:'left', sortable:false, resizable:false, checkboxSelection:p => rowSelectable(p.data), cellClass:'farmup-selection-cell'},
        {headerName:'State', colId:'state', width:142, pinned:window.innerWidth > 700 ? 'left' : null, sortable:false, cellRenderer:statusRenderer, tooltipValueGetter:statusTooltip},
        {field:'Source Row', headerName:'Row', width:62, editable:false}, {field:'Customer Name', headerName:'FarmUp name', width:180, editable:false, tooltipValueGetter:p => String(p.value || '')}, textColumn('National ID',120), textColumn('Primary Phone',135), textColumn('Secondary Phone',135),
        {field:'Application Action', headerName:'Unit decision', width:190, editable:can('portal.farmup.commit'), cellEditor:'agSelectCellEditor', cellEditorParams:{values:['update_existing','create_additional_unit']}, valueFormatter:p => applicationActionLabel(p.value, p.data), cellClassRules:{'farmup-cell-edited':p => fieldEdited(p.data, 'Application Action'),'farmup-cell-invalid':p => fieldInvalid(p.data, 'Application Action')}},
        textColumn('Additional Unit Reason',190), textColumn('County',120), textColumn('HBG Visit Date',135), textColumn('Deposit Paid to HB',140), textColumn('HB Sales Person',150),
        {colId:'validation_notes', headerName:'Validation notes', width:280, editable:false, valueGetter:p => (p.data._issues || []).map(i => i.message).join('; '), tooltipValueGetter:statusTooltip},
      ],
      rowClassRules:{'farmup-grid-row-blocked':p => p.data._state === 'needs_correction','farmup-grid-row-warning':p => p.data._state === 'warning','farmup-grid-row-unselected':p => p.data._state === 'ready' && !p.data.approved},
      onGridReady:event => { event.api.forEachNode(n => n.setSelected(Boolean(n.data.approved && rowSelectable(n.data)))); updateSummary(); layoutGrid(); },
      onSelectionChanged:event => { event.api.forEachNode(n => { if (['exclude','committed','already_committed','excluded'].includes(n.data.disposition)) return; n.data.approved = n.isSelected() && rowSelectable(n.data); n.data.disposition = n.data.approved ? 'commit_now' : 'hold'; }); event.api.redrawRows(); if (reviewMode === 'carousel') renderCarousel(); updateSummary(); },
      onCellValueChanged:event => setRowField(event.data, event.colDef.field, event.newValue),
      onCellEditingStarted:event => setTimeout(() => event.event?.target?.scrollIntoView?.({block:'center', inline:'nearest'}), 80),
    });
    window.MiniAppTableLayouts?.attach('farmup', gridApi, node('farmup-grid'), {compactFrozen:true});
  }
  function renderCarousel() {
    const target = node('farmup-carousel'); if (!target || !active) return;
    const rows = visibleReviewRows(); carouselIndex = Math.max(0, Math.min(carouselIndex, Math.max(0, rows.length - 1)));
    if (!rows.length) { target.innerHTML = '<div class="empty-state"><div class="es-title">No matching cases</div></div>'; return; }
    target.innerHTML = `<div class="farmup-carousel-track">${rows.map((row, index) => `<article class="farmup-carousel-card ${escapeHtml(row._state)}" data-row-id="${escapeHtml(row.row_id)}"><header><label><input type="checkbox" class="farmup-carousel-select" ${row.approved ? 'checked' : ''} ${rowSelectable(row) ? '' : 'disabled'}><span>Commit</span></label><div><strong>${escapeHtml(row['Customer Name'] || 'Unnamed farmer')}</strong><small>Row ${escapeHtml(row['Source Row'] || row.row_id)} · ${escapeHtml(row['National ID'] || 'No ID')}</small></div><b>${index + 1}/${rows.length}</b></header><p>${escapeHtml(statusTooltip({data:row}))}</p><div class="farmup-carousel-fields">${(active.editable_fields || editableFields).filter(field => field !== 'Additional Unit Reason' || row['Application Action'] === 'create_additional_unit').map(field => { const select = field === 'Application Action'; const label = select ? 'Unit decision' : field; return `<label class="farmup-carousel-field${fieldEdited(row, field) ? ' edited' : ''}${fieldInvalid(row, field) ? ' invalid' : ''}"><span>${escapeHtml(label)}${fieldEdited(row, field) ? '<b title="Edited">●</b>' : ''}</span>${select ? `<select data-field="${escapeHtml(field)}" ${can('portal.farmup.commit') ? '' : 'disabled'}><option value="update_existing"${row[field] === 'update_existing' ? ' selected' : ''}>${escapeHtml(applicationActionLabel('update_existing', row))}</option><option value="create_additional_unit"${row[field] === 'create_additional_unit' ? ' selected' : ''}>Create a new unit</option></select>` : `<input data-field="${escapeHtml(field)}" value="${escapeHtml(row[field] || '')}" ${can('portal.farmup.commit') ? '' : 'disabled'}>`}</label>`; }).join('')}</div></article>`).join('')}</div><div class="farmup-carousel-nav"><button type="button" class="icon-button" id="farmup-carousel-prev" aria-label="Previous case" title="Previous case">${icon('chevron-left')}</button><span>${carouselIndex + 1} of ${rows.length}</span><button type="button" class="icon-button" id="farmup-carousel-next" aria-label="Next case" title="Next case">${icon('chevron-right')}</button></div>`;
    const track = target.querySelector('.farmup-carousel-track');
    requestAnimationFrame(() => track?.children[carouselIndex]?.scrollIntoView({behavior:'instant', inline:'start', block:'nearest'}));
    track?.addEventListener('scroll', () => { const width = track.clientWidth || 1; carouselIndex = Math.max(0, Math.min(rows.length - 1, Math.round(track.scrollLeft / width))); const counter = target.querySelector('.farmup-carousel-nav span'); if (counter) counter.textContent = `${carouselIndex + 1} of ${rows.length}`; }, {passive:true});
    target.querySelectorAll('[data-field]').forEach(input => input.addEventListener('input', () => { const row = rows.find(item => String(item.row_id) === input.closest('[data-row-id]').dataset.rowId); if (row) setRowField(row, input.dataset.field, input.value, input); }));
    target.querySelectorAll('.farmup-carousel-select').forEach(input => input.addEventListener('change', () => { const row = rows.find(item => String(item.row_id) === input.closest('[data-row-id]').dataset.rowId); if (!row) return; row.approved = input.checked; row.disposition = input.checked ? 'commit_now' : 'hold'; gridApi?.getRowNode(String(row.row_id))?.setSelected(input.checked); updateSummary(); }));
    window.lucide?.createIcons?.();
  }
  function setReviewMode(mode) {
    reviewMode = mode === 'carousel' ? 'carousel' : 'table'; try { sessionStorage.setItem('portal-farmup-review-mode', reviewMode); } catch (_) {}
    node('farmup-grid-wrap')?.toggleAttribute('hidden', reviewMode !== 'table'); node('farmup-carousel')?.toggleAttribute('hidden', reviewMode !== 'carousel');
    document.querySelectorAll('[data-farmup-mode]').forEach(button => { const selected = button.dataset.farmupMode === reviewMode; button.classList.toggle('active', selected); button.setAttribute('aria-pressed', String(selected)); });
    if (reviewMode === 'carousel') renderCarousel();
    else layoutGrid();
  }
  function mappingSummary(mapping) { return `${(mapping?.columns || []).filter(i => i.target_field).length} mapped · ${(mapping?.columns || []).filter(i => !i.target_field && i.resolution !== 'unresolved').length} ignored`; }
  function renderMapping() {
    const target = node('farmup-mapping-panel'); if (!target) return;
    const mapping = active.mapping || {}, mustMap = mapping.state === 'needs_mapping'; target.hidden = false;
    if (!mappingOpen && !mustMap) { target.innerHTML = `<div class="farmup-mapping-summary"><div><strong>Column mapping</strong><span>${escapeHtml(mappingSummary(mapping))}. Column order does not matter.</span></div>${can('portal.farmup.stage') && !active.committed_count ? '<button type="button" class="btn btn-secondary" id="farmup-review-mapping">Review mapping</button>' : ''}</div>`; return; }
    const options = mapping.canonical_fields || [];
    const rows = (mapping.columns || []).map(column => `<div class="farmup-mapping-row" data-source-id="${escapeHtml(column.source_id)}"><div><strong>${column.column_number}. ${escapeHtml(column.source_header || '(blank header)')}</strong><span>${(column.sample_values || []).map(escapeHtml).join(' · ') || 'No sample values'}</span></div><label><span>Maps to</span><select class="farmup-mapping-target"><option value="">Ignore this column</option>${options.map(option => `<option value="${escapeHtml(option.key)}"${option.key === column.target_field ? ' selected' : ''}>${escapeHtml(option.label)}${option.required ? ' *' : ''}</option>`).join('')}</select></label></div>`).join('');
    const missing = (mapping.missing_required_fields || []).map(key => options.find(item => item.key === key)?.label || key);
    target.innerHTML = `<div class="farmup-mapping-heading"><div><strong>${mustMap ? 'Match CSV columns before review' : 'Review column mapping'}</strong><span>Choose a system field or explicitly ignore each source column.</span></div></div>${missing.length ? `<div class="farmup-mapping-missing"><strong>Not supplied:</strong> ${missing.map(escapeHtml).join(', ')}. Enter these values during review.</div>` : ''}<div class="farmup-mapping-list">${rows}</div><div class="portal-import-actions"><button type="button" class="btn btn-secondary" id="farmup-cancel-mapping"${mustMap ? ' hidden' : ''}>Cancel</button><button type="button" class="btn btn-primary" id="farmup-save-mapping">Apply mapping</button></div>`;
  }
  async function renderEditor() {
    const target = node('portal-farmup-review'); if (!target || !active) return;
    if (node('farmup-pending-action')) node('farmup-pending-action').hidden = true;
    if (gridApi) { gridApi.destroy(); gridApi = null; } prepareRows(); target.hidden = false;
    const tools = `<div class="farmup-toolbar"><label class="farmup-search-field"><i aria-hidden="true">${icon('search')}</i><input id="farmup-search" type="search" value="${escapeHtml(search)}" placeholder="Search rows, names or IDs" aria-label="Search FarmUp rows"></label><div class="farmup-toolbar-actions"><div class="farmup-mode-toggle" role="group" aria-label="Review layout"><button type="button" data-farmup-mode="table" aria-label="Table review" title="Table review">${icon('table-2')}</button><button type="button" data-farmup-mode="carousel" aria-label="Swipe review" title="Swipe review">${icon('gallery-horizontal')}</button></div><button class="btn btn-secondary ${needsReviewOnly ? 'active' : ''}" id="farmup-review-filter" aria-pressed="${needsReviewOnly}">Needs review</button><details class="farmup-bulk-actions"><summary aria-label="More row actions" title="More row actions">${icon('sliders-horizontal')}</summary><div><button type="button" id="farmup-select-all">${icon('list-checks')} Select eligible</button><button type="button" id="farmup-clear-all">${icon('pause')} Hold all</button><button type="button" id="farmup-exclude-selected">${icon('circle-minus')} Exclude selected</button><button type="button" id="farmup-restore-excluded">${icon('undo-2')} Restore exclusions</button></div></details></div></div>`;
    const review = active.mapping?.state === 'needs_mapping' ? '' : `${tools}<div id="farmup-selection-summary" class="farmup-selection-summary" aria-live="polite"></div><div id="farmup-grid-wrap" class="farmup-grid-wrap" role="region" aria-label="FarmUp editable review table. Scroll horizontally to reach all fields." tabindex="0"><div id="farmup-grid" class="ag-theme-quartz farmup-grid"></div></div><div id="farmup-carousel" class="farmup-carousel" hidden></div>${can('portal.farmup.commit') && active.status !== 'committed' ? '<div class="farmup-commit-bar"><span>Selected rows commit now; other rows stay held.</span><button class="btn btn-primary" id="farmup-commit">Review commit</button></div>' : ''}`;
    const routeBack = Boolean(node('portal-screen')?.dataset.farmupBatchId);
    target.innerHTML = `<div class="portal-import-review-heading"><button class="farmup-review-back" id="farmup-close" aria-label="Back to monthly list" title="Back to monthly list">${icon('arrow-left')}</button><div><span class="settings-eyebrow">${escapeHtml(active.period_label || 'Monthly list')} · V${Number(active.version_number || 1)}</span><h2>${escapeHtml(active.source_filename || 'Monthly farmer list')}</h2></div><div class="portal-import-actions">${can('portal.publication.retry') && active.committed_count ? `<button class="btn btn-secondary" id="farmup-repair">${icon('wrench')} Find missing updates</button>` : ''}${routeBack ? '' : `<button class="icon-button" id="farmup-close-inline" aria-label="Close review" title="Close review">${icon('x')}</button>`}</div></div><div id="farmup-commit-receipt" class="farmup-commit-receipt" hidden></div><div class="farmup-review-setup">${can('portal.farmup.stage') && active.is_current_version ? `<form id="farmup-version-upload" class="farmup-version-upload"><div><span class="farmup-setup-label">Updated CSV</span><label class="farmup-file-picker"><input type="file" name="file" data-farmup-file required><i aria-hidden="true">${icon('file-up')}</i><span data-farmup-file-label>Choose updated file</span></label></div><button class="btn btn-secondary" type="submit">Upload</button></form>` : ''}<section id="farmup-mapping-panel" class="farmup-mapping-panel"></section></div>${review}<details class="portal-import-source" id="farmup-source"><summary>Source rows</summary><div id="farmup-source-content"></div></details>`;
    const actions = target.querySelector('.portal-import-review-heading .portal-import-actions');
    if (can('portal.publication.retry') && active.publication?.failed_operation_ids?.length) {
      actions?.insertAdjacentHTML('afterbegin', `<button type="button" class="btn btn-secondary" id="farmup-retry-sync">Retry Sheet updates</button>`);
    }
    const repairButton = node('farmup-repair');
    if (repairButton) repairButton.textContent = 'Find missing updates';
    renderMapping(); window.lucide?.createIcons?.();
    node('farmup-source')?.addEventListener('toggle', event => {
      if (event.target.open && !node('farmup-source-content')?.childElementCount) loadSourceRows();
    });
    showPublicationReceipt();
    if (active.mapping?.state !== 'needs_mapping') { try { await loadGridAssets(); if (active && activeScreen()) { initializeGrid(); setReviewMode(reviewMode); updateSummary(); } } catch (error) { feedback(error.message, 'error'); } }
  }
  async function openBatch(batchId) {
    const result = await api.apiFetch(`/farmup/${encodeURIComponent(batchId)}/`, {}, tg);
    if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'FarmUp preview could not be loaded.');
    clearDirtyProtection(); active = result.data.batch; commitRequestKey = ''; search = ''; needsReviewOnly = false; carouselIndex = 0; mappingOpen = active.mapping?.state === 'needs_mapping'; await renderEditor();
  }
  function reviewUrl(batchId) { return `/portal/s/farmup/${encodeURIComponent(batchId)}/`; }
  function routeToReview(batchId) {
    if (/^\/portal(?:\/|$)/.test(window.location.pathname) && !node('portal-screen')?.dataset.farmupBatchId) {
      window.location.assign(reviewUrl(batchId));
      return true;
    }
    return false;
  }
  function validateFarmupFile(input) {
    const file = input?.files?.[0]; if (!file) return false;
    const maxMb = Number(window.PORTAL_CONFIG?.farmupMaxFileSizeMb || 5);
    if (!String(file.name || '').toLocaleLowerCase().endsWith('.csv')) { input.value = ''; throw new Error('Choose a CSV file. Android may label CSV files with a generic type; the filename must end in .csv.'); }
    if (file.size > maxMb * 1024 * 1024) { input.value = ''; throw new Error(`This CSV exceeds the ${maxMb} MB upload limit.`); }
    return true;
  }
  async function upload(form) {
    const input = form.querySelector('[data-farmup-file]'); validateFarmupFile(input);
    const filename = input.files[0].name;
    const button = form.querySelector('button[type="submit"]'); setLoading(button, true, 'Uploading');
    const fileControl = input.closest('.farmup-file-control, .invoice-upload-dropzone');
    if (fileControl) fileControl.dataset.uploadState = 'uploading';
    const status = form.querySelector('[data-farmup-upload-status]');
    if (status) status.textContent = `Uploading ${filename}…`;
    try {
      const body = new FormData(form); body.set('client_request_id', requestId('portal-farmup-stage'));
      const result = await api.postForm('/farmup/stage/', body, tg);
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'FarmUp upload failed.');
      input.value = ''; showUploadFile(form, filename, true);
      utils.setCloseProtection?.('portal-farmup-file-selected', false);
      const message = result.data.replayed ? `${filename} was already uploaded. Opening its worklist.` : `${filename} uploaded successfully. Review the rows before committing.`;
      window.PortalAppShell?.showToast?.(message, 'success'); feedback(message, 'success');
      try { if (!routeToReview(result.data.batch.id)) { await load({silent:true}); await openBatch(result.data.batch.id); } }
      catch (error) { feedback(`CSV uploaded successfully, but its review could not open. Refresh to retry. ${error.message || ''}`, 'error'); }
      if (result.data.archive_operation_id) await attemptDrive(result.data.archive_operation_id, true);
    } catch (error) {
      if (fileControl) fileControl.dataset.uploadState = 'error';
      if (status) status.textContent = 'Upload failed. Your selected CSV is ready to retry.';
      throw error;
    } finally { setLoading(button, false); }
  }
  async function uploadVersion(form) {
    const input = form.querySelector('[data-farmup-file]'); validateFarmupFile(input);
    const button = form.querySelector('button[type="submit"]'); setLoading(button, true, 'Reconciling');
    try { const body = new FormData(form); body.set('client_request_id', requestId('portal-farmup-version')); const result = await api.postForm(`/farmup/${encodeURIComponent(active.id)}/versions/`, body, tg); if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Updated farmer list could not be checked. Try again.'); utils.setCloseProtection?.('portal-farmup-file-selected', false); const message = result.data.replayed ? 'This version already exists. The current list was reopened.' : result.data.message; window.PortalAppShell?.showToast?.(message, 'success'); await load({silent:true}); await openBatch(result.data.batch.id); if (result.data.archive_operation_id) await attemptDrive(result.data.archive_operation_id, true); } finally { setLoading(button, false); }
  }
  function submittedRows() { gridApi?.stopEditing(); return (active.rows || []).map(row => ({row_id:row.row_id, approved:Boolean(row.approved), disposition:row.disposition || (row.approved ? 'commit_now' : 'hold'), warning_acknowledged:Boolean(row.warning_acknowledged), update_acknowledged:Boolean(row.update_acknowledged), ...Object.fromEntries((active.editable_fields || editableFields).map(field => [field, row[field] || '']))})); }
  async function validateReview() {
    const result = await api.postJson(`/farmup/${encodeURIComponent(active.id)}/validate/`, {revision_token:active.revision_token, rows:submittedRows()}, tg);
    if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'FarmUp rows could not be validated.');
    active.validation = result.data.rows || []; prepareRows(); gridApi?.forEachNode(n => n.setSelected(Boolean(n.data.approved && rowSelectable(n.data)))); gridApi?.refreshCells({force:true}); gridApi?.redrawRows(); if (reviewMode === 'carousel') renderCarousel(); updateSummary(); return result.data;
  }
  function confirmDialog(title, counts, message, confirmLabel) {
    const dialog = document.createElement('dialog'); dialog.className = 'farmup-confirm-dialog';
    dialog.innerHTML = `<form method="dialog"><h2>${escapeHtml(title)}</h2><div class="farmup-counters">${Object.entries(counts).map(([label,value]) => `<span><strong>${Number(value || 0)}</strong>${escapeHtml(label.replaceAll('_',' '))}</span>`).join('')}</div><p>${escapeHtml(message)}</p><div class="portal-import-actions"><button value="cancel" class="btn btn-secondary">Go back</button><button value="confirm" class="btn btn-primary">${escapeHtml(confirmLabel)}</button></div></form>`;
    document.body.append(dialog); dialog.showModal(); return new Promise(resolve => dialog.addEventListener('close', () => { const confirmed = dialog.returnValue === 'confirm'; dialog.remove(); resolve(confirmed); }, {once:true}));
  }
  async function commit() {
    const batchId = active?.id;
    if (!batchId) return;
    const button = node('farmup-commit'); setLoading(button, true, 'Validating');
    try {
      if (commitRecovery?.batchId === batchId) {
        const localRows = new Map(submittedRows().map(row => [String(row.row_id), row]));
        setLoading(button, true, 'Confirming last save');
        const result = await api.postJson(`/farmup/${encodeURIComponent(batchId)}/commit/`, commitRecovery.payload, tg);
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'The last save is still unconfirmed. Retry to check it.');
        if (active?.id !== batchId || !activeScreen()) return;
        active = {...active, ...result.data.batch};
        active.rows.forEach(row => {
          const local = localRows.get(String(row.row_id));
          if (local) Object.assign(row, local);
        });
        commitRecovery = null; commitRequestKey = '';
        if (!active.rows.some(row => row.approved)) clearDirtyProtection();
        await renderEditor();
        const message = `Last save confirmed: ${result.data.result?.committed || 0} rows saved. Review any remaining rows before committing again.`;
        feedback(message, 'success'); window.PortalAppShell?.showToast?.(message, 'success');
        return;
      }
      const validation = await validateReview();
      if (active?.id !== batchId || !activeScreen()) return;
      const invalid = (validation.rows || []).some(row => row.selected && (row.issues.some(i => i.severity === 'blocker') || (row.issues.some(i => i.severity === 'warning') && !row.warning_acknowledged)));
      if (invalid) { feedback('Some selected rows still need correction or warning acknowledgement.', 'error'); return; }
      const edits = reviewCounts(); const counts = {...validation.counts, edited_cells:edits.editedCells, edited_rows:edits.editedRows};
      if (!await confirmDialog('Commit selected FarmUp rows?', counts, 'Django commits first. Held and unresolved rows remain in this monthly worklist; Sheet publication is queued separately.', `Commit ${counts.selected || 0} selected`)) return;
      if (active?.id !== batchId || !activeScreen()) return;
      let pending = submittedRows().filter(row => row.approved).map(row => String(row.row_id));
      const total = pending.length, receipt = {committed:0, created:0, updated:0, held:0};
      let published = false;
      while (pending.length) {
        if (active?.id !== batchId || !activeScreen()) return;
        // Keep each canonical save within the ordinary request timeout.
        const selected = new Set(pending.slice(0, 50));
        const rows = submittedRows().map(row => ({...row,
          approved:selected.has(String(row.row_id)),
          disposition:selected.has(String(row.row_id)) ? 'commit_now' : (row.disposition === 'commit_now' ? 'hold' : row.disposition),
        }));
        setLoading(button, true, `Saving ${total - pending.length} of ${total}`);
        const key = commitRequestKey || requestId('portal-farmup-commit'); commitRequestKey = key;
        const payload = {revision_token:active.revision_token, rows, client_request_id:key};
        commitRecovery = {batchId, payload};
        const result = await api.postJson(`/farmup/${encodeURIComponent(batchId)}/commit/`, payload, tg);
        if (result.status >= 400 && result.status < 500 && ![401,403].includes(result.status)) commitRecovery = null;
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'FarmUp commit failed. Saved rows are retained; refresh before continuing.');
        if (active?.id !== batchId || !activeScreen()) return;
        const saved = result.data.result || {};
        commitRecovery = null; commitRequestKey = '';
        active = {...active, ...result.data.batch};
        for (const key of ['committed','created','updated']) receipt[key] += Number(saved[key] || 0);
        receipt.held = Number(saved.held || 0);
        published ||= Boolean(saved.publications?.length);
        pending = pending.filter(id => !selected.has(id));
        const remaining = new Set(pending);
        active.rows.forEach(row => {
          if (remaining.has(String(row.row_id))) { row.approved = true; row.disposition = 'commit_now'; }
        });
        if (!saved.success) throw new Error(saved.message || 'Some selected rows need correction. Saved rows are retained.');
        feedback(`${receipt.committed} of ${total} selected rows saved.`, 'info');
      }
      clearDirtyProtection(); const message = `${receipt.committed} added to Portal — ${receipt.created} new, ${receipt.updated} updated. ${receipt.held} held.${published ? ' Google Sheet update queued.' : ''}`; window.PortalAppShell?.showToast?.(message, 'success'); feedback(message, 'success'); await load({silent:true}); await openBatch(batchId);
    } catch (error) { if (active?.id === batchId && activeScreen()) await renderEditor(); feedback(error.message, 'error'); window.PortalAppShell?.showToast?.(error.message, 'error'); } finally { setLoading(button, false); }
  }
  async function repairSheet() {
    const button = node('farmup-repair'); setLoading(button, true, 'Checking');
    try {
      const previewResult = await api.apiFetch(`/farmup/${encodeURIComponent(active.id)}/repair-preview/?revision_token=${encodeURIComponent(active.revision_token)}`, {}, tg);
      if (!previewResult.ok || !previewResult.data?.ok) throw new Error(previewResult.data?.error || 'Sheet repair preview could not be loaded.');
      const preview = previewResult.data.preview, counts = preview.counts || {};
      if (!preview.sheet_enabled) throw new Error('Master Data Sheet synchronization is not enabled for this Jawabu group.');
      if (!counts.repairable && !counts.pending) {
        const message = counts.identity_review ? `${counts.identity_review} case${counts.identity_review === 1 ? '' : 's'} need identity review. Check the affected case and Master Data Sheet row before retrying.` : counts.invalid_deposits ? `${counts.synced || 0} synced. Fix ${counts.invalid_deposits} invalid deposit${counts.invalid_deposits === 1 ? '' : 's'} before syncing the remaining records.` : 'All eligible farmer records are already synced.';
        feedback(message, counts.identity_review || counts.invalid_deposits ? 'warning' : 'success');
        window.PortalAppShell?.showToast?.(message, counts.identity_review || counts.invalid_deposits ? 'warning' : 'success');
        return;
      }
      if (!await confirmDialog(`${counts.repairable ? 'Repair' : 'Continue syncing'} ${preview.period_label || 'this month'}?`, counts, `${counts.synced || 0} already synced; ${counts.pending || 0} already queued.${counts.identity_review ? ` ${counts.identity_review} identity conflict${counts.identity_review === 1 ? '' : 's'} excluded until reviewed.` : ''} Only missing or failed publications need new repairs. Review rows and selections will not change.`, counts.repairable ? `Repair ${counts.repairable} farmers` : 'Continue sync')) return;
      setLoading(button, true, 'Queuing'); const key = requestId('portal-farmup-repair');
      const result = await api.postJson(`/farmup/${encodeURIComponent(active.id)}/repair/`, {revision_token:active.revision_token, client_request_id:key}, tg);
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Sheet repair could not be queued.');

      const repaired = result.data.result?.repairable || 0, skipped = result.data.result?.skipped_invalid_deposits || 0;
      const continuing = result.data.result?.continuing || 0;
      const message = `${repaired} new repair${repaired === 1 ? '' : 's'} queued${continuing ? `; continuing ${continuing} queued sync${continuing === 1 ? '' : 's'}` : ''}${skipped ? `; ${skipped} invalid deposit${skipped === 1 ? '' : 's'} skipped` : ''}.`;
      window.PortalAppShell?.showToast?.(message, 'success'); feedback(message, 'success'); await load({silent:true});
      api.wakePublicationPump?.();
    } catch (error) { feedback(error.message, 'error'); window.PortalAppShell?.showToast?.(error.message, 'error'); } finally { setLoading(button, false); }
  }
  async function loadSourceRows(page = 1) {
    const batchId = active?.id, target = node('farmup-source-content');
    if (!batchId || !target) return;
    const requestNumber = (target._sourceRequest || 0) + 1;
    target._sourceRequest = requestNumber;
    target.textContent = 'Loading source rows…';
    try {
      const result = await api.apiFetch(`/farmup/${encodeURIComponent(batchId)}/?source_page=${page}`, {}, tg);
      if (active?.id !== batchId || !target.isConnected || target._sourceRequest !== requestNumber) return;
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Source rows unavailable.');
      const table = result.data.source_table || {}, paging = result.data.pagination || {};
      target.innerHTML = `<div class="portal-import-table-wrap"><table class="portal-import-table"><thead><tr>${(table.headers || []).map(c => `<th>${escapeHtml(c)}</th>`).join('')}</tr></thead><tbody>${(table.rows || []).map(row => `<tr>${row.map(v => `<td>${escapeHtml(v ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div><div class="farmup-source-pages"><button type="button" data-source-page="${paging.page - 1}" ${paging.page <= 1 ? 'disabled' : ''}>Previous</button><span>${paging.page} / ${paging.pages}</span><button type="button" data-source-page="${paging.page + 1}" ${paging.page >= paging.pages ? 'disabled' : ''}>Next</button></div>`;
      target.querySelectorAll('[data-source-page]').forEach(button => button.addEventListener('click', () => loadSourceRows(Number(button.dataset.sourcePage))));
    } catch (error) {
      if (active?.id !== batchId || !target.isConnected || target._sourceRequest !== requestNumber) return;
      target.innerHTML = `<p role="alert">${escapeHtml(error.message)}</p><button type="button">Retry</button>`;
      target.querySelector('button')?.addEventListener('click', () => loadSourceRows(page));
    }
  }
  async function retryFailedSync() {
    const ids = active?.publication?.failed_operation_ids || [];
    if (!ids.length) return;
    if (!await confirmDialog('Retry failed Sheet updates?', {failed: ids.length}, 'Each failed update will be queued again. Your saved Portal case data will not change.', `Retry ${ids.length}`)) return;
    const button = node('farmup-retry-sync'); setLoading(button, true, 'Queuing');
    try {
      for (const operationId of ids) {
        const result = await api.postJson('/publication/attempt/', {operation_id: operationId, manual_retry: true}, tg);
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'The Sheet update could not be queued.');
      }
      window.PortalAppShell?.showToast?.('Failed Sheet updates queued again.', 'success');
      api.wakePublicationPump?.();
      await load({silent:true});
      await openBatch(active.id);
    } catch (error) {
      feedback(error.message, 'error'); window.PortalAppShell?.showToast?.(error.message, 'error');
    } finally { setLoading(button, false); }
  }
  async function saveMapping() {
    const button = node('farmup-save-mapping');
    const decisions = [...document.querySelectorAll('.farmup-mapping-row')].map(row => ({source_id:row.dataset.sourceId, target_field:row.querySelector('.farmup-mapping-target')?.value || ''}));
    const chosen = decisions.map(i => i.target_field).filter(Boolean); if (new Set(chosen).size !== chosen.length) { feedback('Each system field can be matched to only one CSV column.', 'error'); return; }
    if ((active.rows || []).length && !window.confirm('Applying this mapping will reparse the original CSV and discard current edits and selections. Continue?')) return;
    setLoading(button, true, 'Applying');
    try { const result = await api.postJson(`/farmup/${encodeURIComponent(active.id)}/mapping/`, {revision_token:active.revision_token, mapping:decisions}, tg); if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Column mapping could not be applied.'); clearDirtyProtection(); active = result.data.batch; active.validation = []; mappingOpen = false; commitRequestKey = ''; await renderEditor(); await load({silent:true}); feedback('Column mapping applied. Review the parsed rows.', 'success'); } catch (error) { feedback(error.message, 'error'); } finally { setLoading(button, false); }
  }
  async function attemptDrive(operationId, silent = false) { if (!operationId) throw new Error('The Drive archive operation is unavailable.'); const result = await api.postJson('/farmup/archive-attempt/', {operation_id:operationId}, tg); if (!result.ok || !result.data?.ok) { if (silent) return; throw new Error(result.data?.error || 'Drive archive retry failed.'); } if (!silent) feedback('FarmUp source archived to Drive.', 'success'); await load({silent:true}); }
  function moveCarousel(delta) { const track = node('farmup-carousel')?.querySelector('.farmup-carousel-track'); if (!track) return; carouselIndex = Math.max(0, Math.min(track.children.length - 1, carouselIndex + delta)); track.children[carouselIndex]?.scrollIntoView({behavior:'smooth', inline:'start', block:'nearest'}); }
  function finishPicker() { pickerActive = false; utils.setCloseProtection?.('portal-farmup-file-picker', false); }

  document.addEventListener('submit', event => { if (event.target.matches('#portal-farmup-upload')) { event.preventDefault(); return upload(event.target).catch(error => { feedback(error.message, 'error'); window.PortalAppShell?.showToast?.(error.message, 'error'); }); } if (event.target.matches('#farmup-version-upload')) { event.preventDefault(); return uploadVersion(event.target).catch(error => { feedback(error.message, 'error'); window.PortalAppShell?.showToast?.(error.message, 'error'); }); } });
  document.addEventListener('input', event => { if (event.target.id !== 'farmup-search') return; search = event.target.value; gridApi?.setGridOption('quickFilterText', search); carouselIndex = 0; if (reviewMode === 'carousel') renderCarousel(); updateSummary(); });
  document.addEventListener('click', event => {
    const sync = event.target.closest('.farmup-sync-status'); if (sync) { if (routeToReview(sync.dataset.batchId)) return; return openBatch(sync.dataset.batchId).catch(error => feedback(error.message, 'error')); }
    const open = event.target.closest('.farmup-open'); if (open) { if (routeToReview(open.dataset.batchId)) return; return openBatch(open.dataset.batchId).catch(error => feedback(error.message, 'error')); }
    if (event.target.closest('#portal-farmup-refresh')) { api.wakePublicationPump?.(); return load().catch(error => feedback(error.message, 'error')); }
    if (event.target.closest('#farmup-close, #farmup-close-inline')) { if ((active?.rows || []).some(row => editedFields(row).length || rowWorkflowChanged(row)) && !window.confirm('Discard uncommitted FarmUp edits and selections?')) return; clearDirtyProtection(); gridApi?.destroy(); gridApi = null; if (node('portal-screen')?.dataset.farmupBatchId) { window.location.assign('/portal/s/farmup/'); return; } node('portal-farmup-review').hidden = true; active = null; renderBatches(); return; }
    const mode = event.target.closest('[data-farmup-mode]'); if (mode) return setReviewMode(mode.dataset.farmupMode);
    if (event.target.closest('#farmup-review-filter')) { needsReviewOnly = !needsReviewOnly; gridApi?.onFilterChanged(); event.target.closest('button').classList.toggle('active', needsReviewOnly); event.target.closest('button').setAttribute('aria-pressed', String(needsReviewOnly)); carouselIndex = 0; if (reviewMode === 'carousel') renderCarousel(); updateSummary(); return; }
    if (event.target.closest('.farmup-bulk-actions button')) event.target.closest('.farmup-bulk-actions')?.removeAttribute('open');
    if (event.target.closest('#farmup-select-all')) { gridApi?.forEachNodeAfterFilter(n => { if (rowSelectable(n.data)) { n.data.disposition = 'commit_now'; n.data.approved = true; n.setSelected(true); } }); updateSummary(); return; }
    if (event.target.closest('#farmup-clear-all')) { gridApi?.forEachNode(n => { if (!['committed','already_committed','excluded'].includes(n.data.disposition)) { n.data.disposition = 'hold'; n.data.approved = false; n.setSelected(false); } }); updateSummary(); return; }
    if (event.target.closest('#farmup-exclude-selected')) { gridApi?.getSelectedNodes().forEach(n => { n.data.disposition = 'exclude'; n.data.approved = false; n.setSelected(false); }); gridApi?.redrawRows(); updateSummary(); return; }
    if (event.target.closest('#farmup-restore-excluded')) { gridApi?.forEachNode(n => { if (n.data.disposition === 'exclude') n.data.disposition = 'hold'; }); gridApi?.redrawRows(); updateSummary(); return; }
    if (event.target.closest('#farmup-carousel-prev')) return moveCarousel(-1); if (event.target.closest('#farmup-carousel-next')) return moveCarousel(1);
    if (event.target.closest('#farmup-review-mapping')) { mappingOpen = true; renderMapping(); return; } if (event.target.closest('#farmup-cancel-mapping')) { mappingOpen = false; renderMapping(); return; }
    if (event.target.closest('#farmup-save-mapping')) return saveMapping(); if (event.target.closest('#farmup-commit')) return commit(); if (event.target.closest('#farmup-repair')) return repairSheet(); if (event.target.closest('#farmup-retry-sync')) return retryFailedSync();
    const retry = event.target.closest('.farmup-drive-retry'); if (retry) { const batch = batches.find(item => item.id === retry.dataset.batchId); return attemptDrive(batch?.archive_operation_id).catch(error => feedback(error.message, 'error')); }
    const archive = event.target.closest('.farmup-archive'); if (archive && window.confirm('Archive this batch from the FarmUp working list? Retained evidence will remain available.')) api.postJson(`/farmup/${encodeURIComponent(archive.dataset.batchId)}/archive/`, {}, tg).then(result => { if (!result.ok) throw new Error(result.data?.error); return load({silent:true}); }).catch(error => feedback(error.message, 'error'));
  });
  document.addEventListener('click', event => { if (!event.target.matches('[data-farmup-file]')) return; pickerActive = true; pickerHadSelection = false; utils.setCloseProtection?.('portal-farmup-file-picker', true); }, true);
  document.addEventListener('cancel', event => { if (event.target.matches('[data-farmup-file]')) finishPicker(); }, true);
  document.addEventListener('change', event => { if (!event.target.matches('[data-farmup-file]')) return; pickerHadSelection = Boolean(event.target.files?.length); finishPicker(); if (!pickerHadSelection) return; try { validateFarmupFile(event.target); showUploadFile(event.target.form, event.target.files[0].name); utils.setCloseProtection?.('portal-farmup-file-selected', true); } catch (error) { utils.setCloseProtection?.('portal-farmup-file-selected', false); feedback(error.message, 'error'); } }, true);
  function pickerReturned() { if (pickerActive) setTimeout(() => { if (pickerActive && !pickerHadSelection) finishPicker(); }, 80); if (document.visibilityState === 'visible') tg?.disableVerticalSwipes?.(); }
  window.addEventListener('focus', pickerReturned); document.addEventListener('visibilitychange', pickerReturned);
  function onViewportChange() { layoutGrid(); const editor = document.querySelector('.farmup-grid .ag-cell-inline-editing input, .farmup-grid .ag-cell-inline-editing select, .farmup-carousel :focus'); editor?.scrollIntoView?.({block:'center', inline:'nearest'}); }
  window.visualViewport?.addEventListener('resize', onViewportChange);
  window.addEventListener('resize', layoutGrid);
  window.addEventListener('orientationchange', layoutGrid);
  window.setInterval(() => { if (document.visibilityState === 'visible' && activeScreen()) updatePublicationRetryTimers(); }, 1000);
  window.addEventListener('portal:publication-updated', () => {
    if (!activeScreen()) return;
    if (publicationRefreshTimer) window.clearTimeout(publicationRefreshTimer);
    publicationRefreshTimer = window.setTimeout(() => {
      publicationRefreshTimer = null;
      load({silent:true}).catch(() => {});
    }, 350);
  });
  tg?.onEvent?.('viewportChanged', layoutGrid);
  async function loadScreen() {
    const batchId = node('portal-screen')?.dataset.farmupBatchId;
    if (batchId) { await openBatch(batchId); return; }
    return load();
  }
  window.PortalMiniAppFarmUp = {load: loadScreen};
})();
