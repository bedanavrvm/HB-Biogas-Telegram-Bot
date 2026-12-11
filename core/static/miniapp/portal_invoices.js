(function () {
  'use strict';

  let deps = {};
  let state = {
    page: 1,
    status: '',
    review: '',
    search: '',
    loading: false,
    workspace: '',
    selectedInvoice: null,
    selectedIds: new Set(),
    candidateScope: 'operational',
  };
  let searchTimer = null;
  let candidateTimer = null;
  let letterPreviewObjectUrl = '';
  let letterPreviewVersion = 0;
  let invoiceFilterSheet = null;
  let listRequestVersion = 0;
  let invoiceUploadRunning = false;

  function el(id) {
    return deps.el ? deps.el(id) : document.getElementById(id);
  }

  function invoicesScreenIsActive() {
    return document.getElementById('portal-screen')?.dataset.screen === 'invoices';
  }

  function readRoute() {
    const screen = document.getElementById('portal-screen');
    const view = screen?.dataset.invoiceView || 'inbox';
    return {
      view: ['inbox', 'matched', 'ignored', 'all', 'upload', 'detail'].includes(view) ? view : 'inbox',
      invoiceId: screen?.dataset.invoiceId || '',
    };
  }

  function routeUrl(view = 'inbox', invoiceId = '') {
    const base = '/portal/s/invoices/';
    if (view === 'matched') return base + 'matched/';
    if (view === 'ignored') return base + 'ignored/';
    if (view === 'all') return base + 'all/';
    if (view === 'upload') return base + 'upload/';
    if (view === 'detail' && invoiceId) return base + encodeURIComponent(invoiceId) + '/';
    return base;
  }

  function navigate(view = 'inbox', invoiceId = '') {
    const url = routeUrl(view, invoiceId);
    if (window.PortalAppShell?.navigateUrl) {
      window.PortalAppShell.navigateUrl(url);
      return;
    }
    window.location.assign(url);
  }

  function escapeHtml(value) {
    return deps.escapeHtml ? deps.escapeHtml(value) : String(value ?? '').replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function fmtDate(value) {
    return deps.fmtDate ? deps.fmtDate(value) : (value || '-');
  }

  function csrfHeader() {
    const token = deps.getCookie ? deps.getCookie('csrftoken') : '';
    return token ? { 'X-CSRFToken': token } : {};
  }

  function canWriteInvoices() {
    return !deps.state || deps.state.capabilities?.has('portal.invoice.write');
  }

  function requestId() {
    return window.crypto?.randomUUID?.() || 'invoice-identity-' + Date.now() + '-' + Math.random().toString(16).slice(2);
  }

  function closeLetterPreview() {
    letterPreviewVersion += 1;
    if (letterPreviewObjectUrl) {
      window.SecureMediaViewer?.revoke(letterPreviewObjectUrl);
      letterPreviewObjectUrl = '';
    }
  }

  async function openLetterPreview(letter) {
    if (!letter?.preview_url) {
      return deps.showToast('This letter version has no in-app preview. Prepare a new version.', 'error');
    }
    const overlay = el('media-viewer-overlay');
    const title = el('media-viewer-title');
    const sub = el('media-viewer-sub');
    const content = el('media-viewer-content');
    if (!overlay || !content || !window.SecureMediaViewer) {
      return deps.showToast('The secure letter viewer is unavailable. Refresh and retry.', 'error');
    }
    closeLetterPreview();
    const version = letterPreviewVersion;
    if (title) title.textContent = letter.signed ? 'Signed agreement' : 'Corrected-invoice letter';
    if (sub) sub.textContent = (letter.signed ? '' : 'Version ' + String(letter.version || '-') + ' · ') + String(letter.preview_filename || 'PDF preview');
    content.innerHTML = '<div class="media-viewer-loading" role="status"><span class="spinner-inline" aria-hidden="true"></span> Loading letter…</div>';
    const loading = content.firstChild;
    overlay.classList.add('open');
    try {
      const blob = await window.SecureMediaViewer.fetchAuthorizedBlob(letter.preview_url, {
        headers: { ...window.PortalMiniAppApi?.initDataHeader?.(deps.tg), 'X-Request-ID': requestId() },
      });
      if (version !== letterPreviewVersion || !overlay.classList.contains('open') || content.firstChild !== loading) return;
      letterPreviewObjectUrl = window.SecureMediaViewer.renderBlob(content, blob, {
        rotate: true,
        mimeType: 'text/html',
        name: letter.preview_filename || 'Corrected-invoice letter',
      });
    } catch (error) {
      if (version !== letterPreviewVersion || !overlay.classList.contains('open') || content.firstChild !== loading) return;
      content.innerHTML = '<p class="media-viewer-error">' + escapeHtml(error.message || 'Could not open the letter preview.') + '</p>';
    }
  }

  function canManageInvoiceIdentity() {
    return !deps.state || deps.state.capabilities?.has('portal.invoice_identity.manage');
  }

  function money(value) {
    if (value === null || value === undefined || value === '') return '-';
    const display = window.MiniAppUtils.formatMoney(value);
    return 'KES ' + escapeHtml(display);
  }

  function hbgDeposit(invoice) {
    return invoice && invoice.hbg_deposit !== undefined && invoice.hbg_deposit !== null && invoice.hbg_deposit !== ''
      ? invoice.hbg_deposit
      : invoice?.payment;
  }

  function badgeClass(status) {
    return {
      matched: 'badge-green',
      unmatched: 'badge-orange',
      ambiguous: 'badge-blue',
      ignored: 'badge-grey',
      parse_failed: 'badge-red',
      needs_review: 'badge-orange',
    }[status] || 'badge-grey';
  }

  function renderSummary(summary) {
    const target = el('invoice-pool-summary');
    const route = readRoute();
    const needsReview = summary.needs_action_count !== undefined
      ? Number(summary.needs_action_count || 0)
      : Number(summary.draft_count || 0) + Number(summary.unmatched_count || 0) + Number(summary.ambiguous_count || 0);
    const items = route.view === 'upload'
      ? [
          { label: 'Upload batches', value: summary.batch_count || 0 },
          { label: 'Parsed invoices', value: summary.invoice_count || 0 },
          { label: 'Needs review', value: needsReview },
          { label: 'Not parsed', value: summary.parse_failed_batch_count || 0 },
        ]
      : [
          { label: 'Needs review', value: needsReview },
          { label: 'Matched', value: summary.matched_count || 0 },
          { label: 'Ignored', value: summary.ignored_count || 0 },
        ];
    const counts = {
      'invoice-count-needs-review': needsReview,
      'invoice-count-matched': summary.matched_count || 0,
      'invoice-count-ignored': summary.ignored_count || 0,
    };
    Object.entries(counts).forEach(function ([id, value]) {
      const node = el(id);
      if (node) node.textContent = String(value);
    });
    if (!target) return;
    target.innerHTML = items.map(function (item) {
      const key = item.label.toLowerCase().replace(/\s+/g, '-');
      const alert = (key === 'needs-review' || key === 'not-parsed') && Number(item.value) > 0;
      const positive = key === 'matched' && Number(item.value) > 0;
      return '<div class="batch-summary-item invoice-summary-' + key + (alert ? ' has-alert' : '') + (positive ? ' has-positive' : '') + '"><strong>' + escapeHtml(item.value) + '</strong><span>' + escapeHtml(item.label) + '</span></div>';
    }).join('');
  }

  function updateBulkToolbar() {
    const toolbar = el('invoice-bulk-toolbar');
    const count = el('invoice-selected-count');
    if (!canWriteInvoices()) state.selectedIds.clear();
    const selectedCount = state.selectedIds.size;
    const duplicateReview = canWriteInvoices();
    if (toolbar) toolbar.style.display = selectedCount || duplicateReview ? 'block' : 'none';
    if (count) count.textContent = selectedCount + ' selected';
    const selectAll = el('invoice-select-all-duplicates');
    const deleteButton = el('invoice-bulk-delete-duplicates');
    if (selectAll) selectAll.hidden = !duplicateReview;
    if (deleteButton) deleteButton.hidden = true; // Old shells retain this button; Delete selected covers both paths.
    if (el('invoice-bulk-delete')) el('invoice-bulk-delete').hidden = !duplicateReview || !selectedCount;
    if (el('invoice-bulk-ignore')) el('invoice-bulk-ignore').hidden = !selectedCount || state.workspace === 'ignored';
    if (el('invoice-bulk-restore')) el('invoice-bulk-restore').hidden = !selectedCount || state.workspace !== 'ignored';
  }

  function renderInvoices(invoices) {
    state.invoices = invoices;
    const target = el('invoice-pool-list');
    if (!target) return;
    if (!invoices.length) {
      const route = readRoute();
      const copy = route.view === 'matched'
        ? ['No matched invoices', 'Matched invoices will appear here after reconciliation.']
        : route.view === 'ignored'
          ? ['No ignored invoices', 'No invoices have been intentionally excluded from matching.']
          : ['No invoices need review', 'New unmatched or ambiguous invoices will appear here.'];
      target.innerHTML = '<div class="empty-state"><div class="es-title">' + copy[0] + '</div><div class="es-sub">' + copy[1] + '</div></div>';
      updateBulkToolbar();
      return;
    }
    target.innerHTML = invoices.map(function (invoice) {
      const readiness = invoice.payment_readiness || {};
      const missingPaymentDetails = Array.isArray(readiness.missing) ? readiness.missing.filter(value => typeof value === 'string' && value.trim()) : [];
      const orderReferenceAlert = invoice.order_reference_alert || null;
      const secondaryActions = [
        canWriteInvoices() && invoice.status === 'matched' ? '<button type="button" class="invoice-unmatch-action" data-invoice="' + escapeHtml(invoice.id) + '">Unmatch</button>' : '',
        canWriteInvoices() && ['draft', 'unmatched', 'ambiguous', 'matched'].includes(invoice.status) ? '<button type="button" class="invoice-ignore-action" data-invoice="' + escapeHtml(invoice.id) + '">Ignore</button>' : '',
        canWriteInvoices() && invoice.status === 'ignored' ? '<button type="button" class="invoice-restore-action" data-invoice="' + escapeHtml(invoice.id) + '">Restore</button>' : '',
      ].filter(Boolean).join('');
      const reviewReason = orderReferenceAlert ? ''
        : Number(invoice.duplicate_count || 0) > 0 ? `${invoice.duplicate_count} duplicate ${Number(invoice.duplicate_count) === 1 ? 'invoice' : 'invoices'}`
        : invoice.status === 'ambiguous' ? 'More than one possible client match'
        : invoice.status === 'unmatched' ? 'No client match yet'
        : typeof readiness.error === 'string' && readiness.error ? readiness.error
        : Number(readiness.blocked_count || 0) > 0 && missingPaymentDetails.length ? 'Payment needs: ' + missingPaymentDetails.join(', ')
        : invoice.balance_due_check && String(invoice.balance_due_check).toLowerCase() !== 'ok' ? 'Invoice balance needs review'
        : invoice.status === 'matched' ? '' : invoice.review_notes || '';
      const checked = state.selectedIds.has(invoice.id) ? ' checked' : '';
      return [
        '<article class="invoice-pool-card invoice-status-' + escapeHtml(invoice.status || 'unknown') + (checked ? ' is-selected' : '') + '" data-invoice-open="' + escapeHtml(invoice.id) + '" role="link" tabindex="0" aria-label="Open invoice ' + escapeHtml(invoice.invoice_no || '') + '">',
        secondaryActions ? '<details class="invoice-card-menu"><summary aria-label="More invoice actions" title="More actions"><i data-lucide="more-vertical" aria-hidden="true"></i></summary><div>' + secondaryActions + '</div></details>' : '',
        '<div class="invoice-card-main">',
        canWriteInvoices() ? '<label class="invoice-card-select"><input type="checkbox" class="invoice-select-row" data-invoice="' + escapeHtml(invoice.id) + '" aria-label="Select invoice ' + escapeHtml(invoice.invoice_no || '') + '"' + checked + '></label>' : '',
        '<div class="invoice-card-content">',
        '<div class="invoice-card-heading"><strong class="invoice-card-customer">' + escapeHtml(invoice.customer_name || 'Unknown invoice holder') + '</strong></div>',
        '<div class="invoice-card-meta"><span>Invoice ' + escapeHtml(invoice.invoice_no || '-') + '</span>' + (invoice.customer_id ? '<span>ID ' + escapeHtml(invoice.customer_id) + '</span>' : '') + (invoice.matched_order_number ? '<span>' + escapeHtml('Order ' + invoice.matched_order_number) + '</span>' : invoice.customer_phone ? '<span>' + window.PortalMiniAppHelpers.phoneLink(invoice.customer_phone) + '</span>' : '') + '<span class="badge ' + badgeClass(invoice.status) + '">' + escapeHtml(invoice.status || '-') + '</span></div>',
        orderReferenceAlert ? '<div class="invoice-card-warning">' + escapeHtml(orderReferenceAlert.message) + '</div>' : '',
        reviewReason ? '<span class="invoice-card-alert"><i data-lucide="circle-alert" aria-hidden="true"></i>' + escapeHtml(reviewReason) + '</span>' : '',
        '</div>',
        '</div>',
        '</article>',
      ].join('');
    }).join('');
    target.querySelectorAll('.invoice-select-row').forEach(function (input) {
      input.addEventListener('change', function () {
        if (input.checked) state.selectedIds.add(input.dataset.invoice);
        else state.selectedIds.delete(input.dataset.invoice);
        input.closest('.invoice-pool-card')?.classList.toggle('is-selected', input.checked);
        updateBulkToolbar();
      });
    });
    target.querySelectorAll('[data-invoice-open]').forEach(function (card) {
      const open = function (event) {
        if (event.target.closest('input, label, button, summary, details, a, select, textarea')) return;
        openInvoiceDetail(card.dataset.invoiceOpen);
      };
      card.addEventListener('click', open);
      card.addEventListener('keydown', function (event) {
        if (event.target !== card) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openInvoiceDetail(card.dataset.invoiceOpen);
        }
      });
    });
    target.querySelectorAll('.invoice-detail-action').forEach(function (btn) {
      btn.addEventListener('click', function () { openInvoiceDetail(btn.dataset.invoice); });
    });
    target.querySelectorAll('.invoice-match-action').forEach(function (btn) {
      btn.addEventListener('click', function () {
        const invoice = invoices.find(function (item) { return item.id === btn.dataset.invoice; });
        openMatchOverlay(invoice || { id: btn.dataset.invoice });
      });
    });
    target.querySelectorAll('.invoice-unmatch-action').forEach(function (btn) {
      btn.addEventListener('click', function () { unmatchInvoice(btn.dataset.invoice); });
    });
    target.querySelectorAll('.invoice-ignore-action').forEach(function (btn) {
      btn.addEventListener('click', function () { ignoreInvoice(btn.dataset.invoice); });
    });
    target.querySelectorAll('.invoice-restore-action').forEach(function (btn) {
      btn.addEventListener('click', function () { restoreInvoice(btn.dataset.invoice); });
    });
    updateBulkToolbar();
  }

  function renderPagination(pagination) {
    const target = el('pg-invoices');
    if (!target || !pagination || pagination.pages <= 1) {
      if (target) target.innerHTML = '';
      return;
    }
    const prev = pagination.page > 1;
    const next = pagination.page < pagination.pages;
    target.innerHTML = [
      '<button id="pg-prev-invoices" ' + (prev ? '' : 'disabled') + '>Prev</button>',
      '<span class="pg-info">Page ' + escapeHtml(pagination.page) + ' of ' + escapeHtml(pagination.pages) + ' (' + escapeHtml(pagination.total) + ' total)</span>',
      '<button id="pg-next-invoices" ' + (next ? '' : 'disabled') + '>Next</button>',
    ].join('');
    if (prev) el('pg-prev-invoices').addEventListener('click', function () { load(pagination.page - 1); });
    if (next) el('pg-next-invoices').addEventListener('click', function () { load(pagination.page + 1); });
  }

  function renderUploadHistory(batches) {
    const target = el('invoice-upload-history');
    if (!target) return;
    if (!batches.length) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">No invoice uploads yet</div><div class="es-sub">Upload a PDF when HB invoices are received.</div></div>';
      return;
    }
    target.innerHTML = batches.map(function (batch) {
      const sync = batch.sync_status === 'retryable_failure'
        ? '<span class="badge badge-orange">Drive sync needs retry</span>'
        : batch.sync_status === 'pending'
          ? '<span class="badge badge-blue">Drive sync pending</span>'
          : batch.drive_url
            ? '<span class="badge badge-green">Stored in Drive</span>'
            : '';
      return [
        '<article class="farmer-card invoice-upload-history-card">',
        '<div class="invoice-card-heading"><div class="fc-name">' + escapeHtml(batch.original_filename || 'Invoice PDF') + '</div><span class="badge ' + badgeClass(batch.status) + '">' + escapeHtml(batch.status || '-') + '</span></div>',
        '<div class="invoice-card-meta"><span>' + escapeHtml(fmtDate(batch.created_at)) + '</span><span>' + escapeHtml(batch.total_parsed || 0) + ' parsed</span><span>' + escapeHtml(batch.unmatched_count || 0) + ' unmatched</span></div>',
        '<div class="fc-badges invoice-upload-status">' + sync + (batch.error ? '<span class="badge badge-red">' + escapeHtml(batch.error) + '</span>' : '') + '</div>',
        '</article>',
      ].join('');
    }).join('');
  }

  async function loadDetail(invoiceId) {
    const target = el('invoice-detail-page');
    if (!target) return;
    if (!invoiceId) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">Invoice unavailable</div><div class="es-sub">Return to the invoice inbox and choose a record.</div></div>';
      return;
    }
    target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div><div class="es-sub">Loading invoice detail...</div></div>';
    const result = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoiceId) + '/');
    if (!invoicesScreenIsActive() || readRoute().invoiceId !== invoiceId) return;
    if (!result.ok || !result.data?.ok) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">Invoice unavailable</div><div class="es-sub">' + escapeHtml(result.data?.message || result.data?.error || 'Refresh the invoice inbox and try again.') + '</div><button type="button" class="btn btn-secondary invoice-detail-back">Back to invoices</button></div>';
      target.querySelector('.invoice-detail-back')?.addEventListener('click', function () { navigate('inbox'); });
      return;
    }
    renderInvoiceDetail(result.data, target, { routeMode: true });
  }

  async function load(page, extra) {
    if (!invoicesScreenIsActive()) return;
    const requestVersion = ++listRequestVersion;
    state.loading = true;
    try {
      const route = readRoute();
      if (route.view === 'detail') {
        await loadDetail(route.invoiceId);
        return;
      }
      if (state.workspace !== route.view) {
        state.workspace = route.view;
        state.selectedIds.clear();
        state.review = '';
        state.search = '';
      }
      state.page = page || 1;
      const list = el('invoice-pool-list');
      if (list) list.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
      const params = new URLSearchParams({ page: String(state.page) });
      if (['inbox', 'matched', 'ignored'].includes(route.view)) params.set('workspace', route.view);
      if (state.status) params.set('status', state.status);
      if (state.review) params.set('review', state.review);
      if (state.search) params.set('search', state.search);
      if (extra && extra.batch_id) params.set('batch_id', extra.batch_id);
      const result = await deps.apiFetch('/invoice-pool/?' + params.toString());
      if (!invoicesScreenIsActive() || requestVersion !== listRequestVersion) return;
      if (!result.ok || !result.data?.ok) {
        if (list) list.innerHTML = '<div class="empty-state"><div class="es-title">Could not load invoices</div><div class="es-sub">Refresh and try again.</div></div>';
        return;
      }
      renderSummary(result.data.summary || {});
      if (route.view === 'upload') {
        renderUploadHistory(result.data.batches || []);
      } else {
        renderInvoices(result.data.invoices || []);
        renderPagination(result.data.pagination || {});
      }
      if (window.lucide) window.lucide.createIcons();
      if (canWriteInvoices()) cleanupFiles(false, true);
    } catch (_) {
      if (!invoicesScreenIsActive() || requestVersion !== listRequestVersion) return;
      const list = el('invoice-pool-list');
      if (list) list.innerHTML = '<div class="empty-state"><div class="es-title">Could not load invoices</div><div class="es-sub">Refresh and try again.</div></div>';
    } finally {
      if (requestVersion === listRequestVersion) state.loading = false;
    }
  }

  function openMatchOverlay(invoice) {
    state.selectedInvoice = invoice;
    const overlay = el('invoice-match-overlay');
    const summary = el('invoice-match-summary');
    const search = el('invoice-match-search');
    const note = el('invoice-match-note');
    const candidates = el('invoice-match-candidates');
    if (!overlay) return;
    if (summary) {
      summary.innerHTML = [
        '<div class="batch-client-row">',
        '<div class="name">Invoice ' + escapeHtml(invoice.invoice_no || '-') + '</div>',
        '<div class="meta">' + escapeHtml(invoice.customer_name || 'Unknown customer') + ' | ID ' + escapeHtml(invoice.customer_id || '-') + ' | <span data-miniapp-phone>' + escapeHtml(invoice.customer_phone || '-') + '</span></div>',
        '<div class="meta">Amount ' + money(invoice.invoice_amount) + ' | Balance ' + money(invoice.balance_due) + '</div>',
        '</div>',
      ].join('');
    }
    if (search) search.value = [invoice.customer_id, invoice.customer_phone, invoice.customer_name].filter(Boolean)[0] || '';
    if (note) note.value = '';
    state.candidateScope = 'operational';
    if (candidates) candidates.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    overlay.classList.add('open');
    searchCandidates();
    setTimeout(function () { search?.focus(); }, 50);
  }

  function closeMatchOverlay() {
    el('invoice-match-overlay')?.classList.remove('open');
    state.selectedInvoice = null;
  }

  function kv(label, value, { wide = false, phone = false } = {}) {
    return '<div class="invoice-detail-field' + (wide ? ' invoice-detail-field-wide' : '') + '"><div class="meta">' + escapeHtml(label) + '</div><div class="name"' + (phone ? ' data-miniapp-phone' : '') + '>' + escapeHtml(value || '-') + '</div></div>';
  }

  function renderInvoiceDetail(data, target = el('invoice-detail-content'), { routeMode = false } = {}) {
    if (!target) return;
    const invoice = data.invoice || {};
    state.detailInvoice = invoice;
    const batch = data.batch || {};
    const events = data.events || [];
    const duplicates = data.duplicates || [];
    const sourceLink = data.source_pdf_url
      ? '<button type="button" class="invoice-record-action invoice-drive-link" data-url="' + escapeHtml(data.source_pdf_url) + '" aria-label="Open source PDF" title="Open source PDF"><i data-lucide="external-link" aria-hidden="true"></i><span>Source PDF</span></button>'
      : '';
    const identity = invoice.identity || {};
    const orderReferenceNotice = invoice.order_reference_alert
      ? '<div class="invoice-card-warning">' + escapeHtml(invoice.order_reference_alert.message) + '</div>'
      : invoice.printed_order_reference
        ? '<div class="invoice-info-note">Invoice shows Order ' + escapeHtml(invoice.printed_order_reference) + '.</div>'
        : '';
    const identityActions = [];
    const invoiceMatchEligible = identity.match_eligibility?.eligible !== false;
    const hasDifferentIds = identity.discrepancy_codes?.includes('national_id_mismatch');
    const hasMissingId = identity.discrepancy_codes?.includes('national_id_missing');
    if (identity.name_change?.status === 'completed' && identity.name_change.replacement_invoice_id) {
      identityActions.push('<button type="button" class="btn btn-primary invoice-view-replacement">Open corrected invoice</button>');
    }
    if (canManageInvoiceIdentity() && invoiceMatchEligible && !hasDifferentIds && !hasMissingId
        && identity.review?.status === 'flagged_for_review' && !identity.name_change) {
      identityActions.push('<button type="button" class="btn btn-primary invoice-identity-resolve">Resolve identity flag</button>');
    }
    if (canManageInvoiceIdentity() && invoiceMatchEligible && hasDifferentIds && !identity.name_change && !identity.closed_name_change) {
      identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-start">Request corrected invoice</button>');
    }
    if (canManageInvoiceIdentity() && invoiceMatchEligible && hasDifferentIds && identity.closed_name_change) {
      identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-follow-up">Start follow-up</button>');
    }
    if (canManageInvoiceIdentity() && invoiceMatchEligible && identity.name_change?.status === 'draft') {
      identityActions.push('<button type="button" class="btn btn-secondary invoice-name-change-cancel">Cancel request</button>');
      if (hasDifferentIds && identity.review?.status === 'pending') {
        identityActions.push('<button type="button" class="btn btn-primary invoice-identity-reverify">Verify household identity</button>');
      } else if (!identity.name_change.batch_id && identity.review?.status === 'different_person_confirmed') {
        identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-generate">Prepare letter preview</button>');
      }
    }
    if (canManageInvoiceIdentity() && identity.name_change?.batch_status === 'draft') {
      if (!identity.name_change.latest_letter?.is_current || !identity.name_change.latest_letter?.preview_url) {
        identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-generate">Prepare letter preview</button>');
      }
      if (identity.name_change.latest_letter?.is_current) {
        identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-sent">Record letter sent</button>');
      }
    }
    if (canManageInvoiceIdentity() && invoiceMatchEligible && identity.name_change?.status === 'awaiting_replacement') {
      if (!identity.name_change.agreement_accepted) identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-agreement"><i data-lucide="upload" aria-hidden="true"></i>Upload agreed letter</button>');
      identityActions.push('<button type="button" class="btn btn-primary invoice-name-change-replacement">Confirm replacement invoice</button>');
      identityActions.push('<button type="button" class="btn btn-secondary invoice-name-change-correct-sent">Correct sent request</button>');
      identityActions.push('<button type="button" class="btn btn-secondary invoice-name-change-withdraw">Withdraw request</button>');
    }
    const varianceLabels = (identity.discrepancy_codes || []).filter(function (code) {
      return !['national_id_mismatch', 'national_id_missing'].includes(code);
    }).map(function (code) {
      return code === 'name_variance' ? 'Name order or spelling differs' : code === 'phone_mismatch' ? 'Phone number differs' : code;
    });
    const identityNotice = !invoiceMatchEligible
      ? '<div class="invoice-card-warning">' + escapeHtml(identity.match_eligibility?.message || 'This invoice match has no finalized requisition/order. Unmatch it before continuing.') + '</div>'
      : identity.name_change?.status === 'completed'
      ? '<div class="invoice-info-note">This source invoice was replaced. Open the corrected invoice to continue.</div>'
      : hasMissingId
      ? '<div class="invoice-card-warning">A national ID is missing. Correct the parsed invoice or applicant data before continuing.</div>'
      : identity.agreement_accepted
        ? '<div class="invoice-info-note">Signed agreement accepted. The corrected invoice remains outstanding, but does not hold payment.</div>'
      : hasDifferentIds
        ? '<div class="invoice-card-warning">The invoice holder and applicant have different national IDs. A corrected invoice is pending; review this before final payment.</div>'
        : varianceLabels.length
          ? '<div class="invoice-info-note">National ID matches. ' + escapeHtml(varianceLabels.join('. ')) + '.</div>'
          : '<span class="badge badge-green">National ID matches</span>';
    const currentLetter = identity.name_change?.latest_letter;
    const letterPreviewHtml = currentLetter ? [
      '<div class="invoice-letter-preview">',
      '<div><strong>Generated letter</strong><span>Version ' + escapeHtml(currentLetter.version) + ' · ' + escapeHtml(fmtDate(currentLetter.generated_at)) + '</span></div>',
      '<p>' + (currentLetter.preview_url ? 'The complete letter is ready to preview in the app.' : 'This older letter has no PDF preview. Prepare a new version to view it in the app.') + '</p>',
      '<div class="invoice-letter-actions">',
      currentLetter.preview_url ? '<button type="button" class="btn btn-primary invoice-name-change-preview"><i data-lucide="eye" aria-hidden="true"></i>Preview letter</button>' : '',
      currentLetter.download_url ? '<button type="button" class="btn btn-secondary invoice-name-change-download"><i data-lucide="download" aria-hidden="true"></i>Download letter</button>' : '',
      currentLetter.signed_agreement?.preview_url ? '<button type="button" class="btn btn-secondary invoice-name-change-agreement-preview"><i data-lucide="file-check" aria-hidden="true"></i>Signed agreement</button>' : '',
      '</div>',
      '</div>',
    ].join('') : '';
    const identityPanel = identity.invoice_identity ? [
      '<section class="form-section invoice-record-section">',
      '<div class="invoice-section-heading"><h3>Linked people</h3><span class="badge ' + (['Matched', 'Corrected', 'Agreement accepted'].includes(identity.status_label) ? 'badge-green' : identity.status_label === 'Cancelled' ? 'badge-grey' : 'badge-orange') + '">' + escapeHtml(identity.status_label || 'Matched') + '</span></div>',
      '<div class="invoice-identity-comparison">',
      '<div class="invoice-person-lead"><small>Lead</small><strong>' + escapeHtml(identity.lead_identity?.name || '-') + '</strong><span>ID ' + escapeHtml(identity.lead_identity?.national_id || '-') + '</span></div>',
      '<div class="invoice-person-applicant"><small>System applicant</small><strong>' + escapeHtml(identity.applicant_identity?.name || '-') + '</strong><span>ID ' + escapeHtml(identity.applicant_identity?.national_id || '-') + '</span></div>',
      '<div class="invoice-person-holder"><small>Invoice holder</small><strong>' + escapeHtml(identity.invoice_identity.name || '-') + '</strong><span>ID ' + escapeHtml(identity.invoice_identity.national_id || '-') + '</span></div>',
      '</div>',
      identityNotice,
      letterPreviewHtml,
      identity.name_change ? '<div class="invoice-correction-summary"><strong>' + escapeHtml(identity.status_label) + '</strong><span>' + escapeHtml(identity.name_change.relationship_type === 'spouse' ? 'Spouse' : 'Other relative / household member') + (identity.name_change.explanation ? ' · ' + escapeHtml(identity.name_change.explanation) : '') + '</span>' + (identity.name_change.letter_readiness?.blockers?.length ? '<small>' + escapeHtml(identity.name_change.letter_readiness.blockers.join(' ')) + '</small>' : '') + '</div>' : '',
      identityActions.length ? '<div class="invoice-detail-actions">' + identityActions.join('') + '</div>' : '',
      '</section>',
    ].join('') : '';
    const actionButtons = [
      canWriteInvoices() && !['superseded', 'deleted'].includes(invoice.status) ? '<button type="button" class="invoice-record-action invoice-parsed-edit-toggle" title="Edit parsed fields" aria-label="Edit parsed fields"><i data-lucide="pencil" aria-hidden="true"></i><span>Edit fields</span></button>' : '',
      canWriteInvoices() && ['draft', 'unmatched', 'ambiguous', 'ignored'].includes(invoice.status) ? '<button type="button" class="btn btn-primary invoice-detail-match-action">Match invoice</button>' : '',
      canWriteInvoices() && invoice.status === 'matched' ? '<button type="button" class="invoice-record-action invoice-detail-unmatch-action" title="Change applicant match" aria-label="Change applicant match"><i data-lucide="user-round-search" aria-hidden="true"></i><span>Change match</span></button>' : '',
      canWriteInvoices() && ['draft', 'unmatched', 'ambiguous', 'matched'].includes(invoice.status) ? '<button type="button" class="invoice-record-action invoice-detail-ignore-action" title="Ignore invoice" aria-label="Ignore invoice"><i data-lucide="circle-slash" aria-hidden="true"></i><span>Ignore</span></button>' : '',
      canWriteInvoices() && invoice.status === 'ignored' ? '<button type="button" class="invoice-record-action invoice-detail-restore-action" title="Restore invoice" aria-label="Restore invoice"><i data-lucide="rotate-ccw" aria-hidden="true"></i><span>Restore</span></button>' : '',
      canWriteInvoices() ? '<button type="button" class="invoice-record-action invoice-detail-delete-action" title="Delete invoice" aria-label="Delete invoice"><i data-lucide="trash-2" aria-hidden="true"></i><span>Delete</span></button>' : '',
    ].join('');
    const duplicateHtml = duplicates.length
      ? duplicates.map(function (dup) {
        const reasons = dup.exact_duplicate ? 'All invoice details match' : (dup.duplicate_reasons || []).join(', ');
        const remove = canWriteInvoices() && dup.exact_duplicate
          ? '<button type="button" class="invoice-duplicate-remove" data-duplicate-ignore="' + escapeHtml(dup.id) + '" aria-label="Remove duplicate invoice ' + escapeHtml(dup.invoice_no || '') + '" title="Remove duplicate from active invoices"><i data-lucide="trash-2" aria-hidden="true"></i></button>'
          : '';
        return '<div class="batch-client-row invoice-duplicate-row"><div><div class="name">Invoice ' + escapeHtml(dup.invoice_no || '-') + '</div><div class="meta">' + escapeHtml(reasons) + ' | ' + escapeHtml(dup.customer_name || '-') + ' | ' + escapeHtml(dup.status || '-') + '</div></div>' + remove + '</div>';
      }).join('')
      : '<div class="empty-state"><div class="es-title">No matching invoice details</div></div>';
    const eventHtml = events.length
      ? events.map(function (event) {
        const title = String(event.action || 'Invoice updated').replace(/_/g, ' ').replace(/^./, character => character.toUpperCase());
        return '<div class="batch-client-row"><div class="name">' + escapeHtml(title) + ' ' + (event.actor ? '<span class="meta">by ' + escapeHtml(event.actor) + '</span>' : '') + '</div>' + (window.MiniAppActivityChanges?.html(event.changes, {title, detail: event.note}) || '') + (event.note ? '<div>' + (window.MiniAppActivityChanges?.textHtml(event.note) || escapeHtml(event.note)) + '</div>' : '') + '<div class="meta">' + escapeHtml(fmtDate(event.created_at)) + '</div></div>';
      }).join('')
      : '<div class="empty-state"><div class="es-title">No audit events yet</div></div>';
    target.innerHTML = [
      '<section class="invoice-record-summary">',
      '<div class="invoice-record-heading">',
      '<div><div class="fc-name">Invoice ' + escapeHtml(invoice.invoice_no || '-') + '</div>',
      '<div class="invoice-customer-name">' + escapeHtml(invoice.customer_name || 'Unknown customer') + '</div>',
      '<div class="invoice-customer-meta"><span><span class="invoice-meta-label">National ID</span> ' + escapeHtml(invoice.customer_id || '-') + '</span>' + (invoice.customer_phone ? '<span><span class="invoice-meta-label">Phone</span> <span data-miniapp-phone>' + escapeHtml(invoice.customer_phone) + '</span></span>' : '') + '</div></div>',
      '<span class="badge ' + badgeClass(invoice.status) + '">' + escapeHtml(invoice.status || '-') + '</span>',
      '</div>',
      orderReferenceNotice,
      '<div class="invoice-financial-strip">',
      '<span><small>Amount</small><strong>' + money(invoice.invoice_amount) + '</strong></span>',
      '<span><small>HBG deposit</small><strong>' + money(hbgDeposit(invoice)) + '</strong></span>',
      '<span><small>Balance</small><strong>' + money(invoice.balance_due) + '</strong></span>',
      '</div>',
      sourceLink || actionButtons ? '<div class="invoice-detail-actions">' + sourceLink + actionButtons + '</div>' : '',
      '</section>',
      identityPanel,
      correctionActionsHtml(data.correction_suggestions || []),
      '<section class="form-section invoice-record-section">',
      '<div class="invoice-section-heading"><h3>Parsed fields</h3></div>',
      '<div class="invoice-parsed-grid">',
      '<section class="invoice-parsed-group"><h4>Invoice details</h4><div class="invoice-field-grid">',
      kv('Invoice number', invoice.invoice_no),
      kv('Serial No', invoice.serial_number || 'Not found in invoice'),
      kv('Invoice date', fmtDate(invoice.invoice_date)),
      kv('Invoice holder', invoice.customer_name, {wide: true}),
      kv('National ID', invoice.customer_id),
      kv('Phone', invoice.customer_phone, {phone: true}),
      kv('Page', invoice.page),
      kv('Matched order', invoice.matched_order_number),
      kv('Printed order', invoice.printed_order_reference),
      '</div></section>',
      '<section class="invoice-parsed-group"><h4>Amounts</h4><div class="invoice-field-grid">',
      kv('Invoice amount', money(invoice.invoice_amount)),
      kv('Total after discount', money(invoice.total_after_discount)),
      kv('Discount', money(invoice.discount)),
      kv('Payment / HBG deposit', money(invoice.payment)),
      kv('Balance due', money(invoice.balance_due)),
      '</div></section>',
      '<section class="invoice-parsed-group"><h4>Balance checks</h4><div class="invoice-field-grid">',
      kv('Balance check', invoice.balance_due_check),
      kv('Calculated balance', money(invoice.calculated_balance_due)),
      kv('Balance difference', money(invoice.balance_due_difference)),
      kv('Check basis', invoice.balance_due_check_basis, {wide: true}),
      '</div></section>',
      '</div>',
      '<form class="invoice-parsed-edit-form" hidden>',
      '<div class="invoice-parsed-edit-grid">',
      '<label>Invoice number<input name="invoice_no" value="' + escapeHtml(invoice.invoice_no || '') + '"></label>',
      '<label>Invoice date<input name="invoice_date" inputmode="numeric" placeholder="DD-MM-YYYY" value="' + escapeHtml(fmtDate(invoice.invoice_date || '')) + '"></label>',
      '<label>Invoice holder<input name="customer_name" value="' + escapeHtml(invoice.customer_name || '') + '"></label>',
      '<label>National ID<input name="customer_id" inputmode="numeric" value="' + escapeHtml(invoice.customer_id || '') + '"></label>',
      '<label>Phone<input name="customer_phone" inputmode="tel" value="' + escapeHtml(invoice.customer_phone || '') + '"></label>',
      '<label>Invoice amount<input name="invoice_amount" inputmode="decimal" value="' + escapeHtml(invoice.invoice_amount || '') + '"></label>',
      '<label>Total after discount<input name="total_after_discount" inputmode="decimal" value="' + escapeHtml(invoice.total_after_discount || '') + '"></label>',
      '<label>Discount<input name="discount" inputmode="decimal" value="' + escapeHtml(invoice.discount || '') + '"></label>',
      '<label>Payment / HBG deposit<input name="payment" inputmode="decimal" value="' + escapeHtml(invoice.payment || '') + '"></label>',
      '<label>Balance due<input name="balance_due" inputmode="decimal" value="' + escapeHtml(invoice.balance_due || '') + '"></label>',
      '</div>',
      '<label class="invoice-correction-reason">Correction reason<textarea name="correction_reason" rows="2" placeholder="Required for an already matched invoice"></textarea></label>',
      '<div class="invoice-parsed-edit-actions"><button type="button" class="btn btn-secondary invoice-parsed-edit-cancel">Cancel</button><button type="submit" class="btn btn-primary">Save correction</button></div>',
      '</form>',
      '<p class="invoice-record-source-meta">' + escapeHtml(batch.original_filename || invoice.batch_filename || 'No source filename') + (invoice.matched_farmer_name ? ' · ' + escapeHtml(invoice.matched_farmer_name) : '') + '</p>',
      '</section>',
      '<details class="form-section invoice-record-details"' + (duplicates.length ? ' open' : '') + '>',
      '<summary>Similar invoices' + (duplicates.length ? ' (' + escapeHtml(duplicates.length) + ')' : '') + '</summary>',
      duplicateHtml,
      '</details>',
      '<details class="form-section invoice-record-details">',
      '<summary>Audit trail (' + escapeHtml(events.length) + ')</summary>',
      eventHtml,
      '</details>',
    ].join('');
    target.querySelectorAll('.invoice-drive-link').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (deps.openPortalLink) deps.openPortalLink(btn.dataset.url);
        else window.open(btn.dataset.url, '_blank', 'noopener');
      });
    });
    target.querySelector('.invoice-detail-match-action')?.addEventListener('click', function () { openMatchOverlay(invoice); });
    const parsedGrid = target.querySelector('.invoice-parsed-grid');
    const parsedForm = target.querySelector('.invoice-parsed-edit-form');
    const editToggle = target.querySelector('.invoice-parsed-edit-toggle');
    const toggleParsedEdit = function (editing) {
      if (parsedGrid) parsedGrid.hidden = editing;
      if (parsedForm) parsedForm.hidden = !editing;
      const editLabel = editToggle?.querySelector('span');
      if (editLabel) editLabel.textContent = editing ? 'Editing' : 'Edit fields';
    };
    editToggle?.addEventListener('click', function () { toggleParsedEdit(true); });
    target.querySelector('.invoice-parsed-edit-cancel')?.addEventListener('click', function () { toggleParsedEdit(false); });
    parsedForm?.addEventListener('submit', async function (event) {
      event.preventDefault();
      const button = parsedForm.querySelector('[type="submit"]');
      const values = Object.fromEntries(new FormData(parsedForm).entries());
      values.revision = invoice.revision;
      if (invoice.status === 'matched' && !String(values.correction_reason || '').trim()) {
        return deps.showToast('Enter a reason for correcting this matched invoice.', 'error');
      }
      deps.setButtonLoading?.(button, true, 'Saving...');
      try {
        const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoice.id) + '/draft/', {
          method: 'POST', headers: {'Content-Type': 'application/json', ...csrfHeader()}, body: JSON.stringify(values),
        });
        if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Could not save the parsed invoice correction.');
        deps.showToast('Parsed invoice data corrected and audited.', 'success');
        await loadDetail(invoice.id);
      } catch (error) {
        deps.showToast(error.message || 'Could not save the parsed invoice correction.', 'error');
      } finally { deps.setButtonLoading?.(button, false); }
    });
    target.querySelector('.invoice-detail-unmatch-action')?.addEventListener('click', function () { unmatchInvoice(invoice.id); });
    bindCorrectionActions(target, data.correction_suggestions || [], function () { loadDetail(invoice.id); });
    target.querySelector('.invoice-detail-ignore-action')?.addEventListener('click', function () { ignoreInvoice(invoice.id); });
    target.querySelector('.invoice-detail-delete-action')?.addEventListener('click', async function () {
      state.selectedIds = new Set([invoice.id]);
      state.invoices = [invoice];
      if (await bulkInvoiceAction('delete')) navigate('inbox');
    });
    target.querySelectorAll('[data-duplicate-ignore]').forEach(function (button) {
      button.addEventListener('click', async function () {
        await deleteDuplicateInvoice(button.dataset.duplicateIgnore);
      });
    });
    target.querySelector('.invoice-detail-restore-action')?.addEventListener('click', function () { restoreInvoice(invoice.id); });
    target.querySelector('.invoice-name-change-start')?.addEventListener('click', function () { startInvoiceNameChange(invoice); });
    target.querySelector('.invoice-view-replacement')?.addEventListener('click', function () { navigate('detail', identity.name_change.replacement_invoice_id); });
    target.querySelector('.invoice-identity-resolve')?.addEventListener('click', function () { resolveInvoiceIdentityFlag(invoice); });
    target.querySelector('.invoice-identity-reverify')?.addEventListener('click', function () { decideInvoiceIdentity(invoice.id, 'different_person_confirmed'); });
    target.querySelector('.invoice-name-change-cancel')?.addEventListener('click', function () { closeNameChangeRequest(identity.name_change.id, 'cancel', invoice.id); });
    target.querySelector('.invoice-name-change-withdraw')?.addEventListener('click', function () { closeNameChangeRequest(identity.name_change.id, 'withdraw', invoice.id); });
    target.querySelector('.invoice-name-change-follow-up')?.addEventListener('click', function () { startNameChangeFollowUp(identity.closed_name_change.id, invoice.id); });
    target.querySelector('.invoice-name-change-generate')?.addEventListener('click', function () { generateInvoiceNameChangeLetter(identity.name_change, invoice.id, this); });
    target.querySelector('.invoice-name-change-preview')?.addEventListener('click', function () { openLetterPreview(identity.name_change?.latest_letter); });
    target.querySelector('.invoice-name-change-download')?.addEventListener('click', function () {
      downloadInvoiceLetter(identity.name_change?.latest_letter?.id, this);
    });
    target.querySelector('.invoice-name-change-sent')?.addEventListener('click', function () { markInvoiceNameChangeSent(identity.name_change); });
    target.querySelector('.invoice-name-change-agreement')?.addEventListener('click', function () { uploadInvoiceAgreement(identity.name_change, this); });
    target.querySelector('.invoice-name-change-agreement-preview')?.addEventListener('click', function () {
      const signed = currentLetter.signed_agreement;
      openLetterPreview({preview_url:signed.preview_url, preview_filename:signed.filename, signed:true});
    });
    target.querySelector('.invoice-name-change-replacement')?.addEventListener('click', function () { confirmInvoiceReplacement(identity.name_change); });
    target.querySelector('.invoice-name-change-correct-sent')?.addEventListener('click', function () { correctSentInvoiceNameChange(identity.name_change, invoice.id); });
    window.lucide?.createIcons?.();
  }

  async function resolveInvoiceIdentityFlag(invoice) {
    const key = requestId();
    return openInvoiceWorkflowSheet('Resolve identity flag',
      '<p>The invoice and applicant national IDs now match. Record the evidence used to confirm this correction. The original flag stays in history.</p><div class="form-row"><label>Verification note<textarea name="note" rows="3" required></textarea></label></div>',
      'Confirm corrected identity', async values => {
        const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoice.id) + '/identity-review/', {
          method:'POST', headers:{'Content-Type':'application/json', ...csrfHeader()},
          body:JSON.stringify({resolve_flag:true, review_id:invoice.identity.review.id,
            invoice_revision:invoice.revision, note:values.note.trim(), client_request_id:key}),
        });
        if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Identity verification could not be saved.');
        deps.showToast('Corrected identity verified. Original flag retained in history.', 'success');
        await loadDetail(invoice.id);
      });
  }

  async function decideInvoiceIdentity(invoiceId, outcome) {
    const title = outcome === 'same_person_confirmed' ? 'Confirm same person' : outcome === 'flagged_for_review' ? 'Flag for specialist review' : 'Confirm different person';
    if (outcome === 'flagged_for_review') {
      if (!await confirmInvoiceAction(title, 'Keep this invoice on hold for identity review?', 'Flag for review')) return;
      try { return await saveInvoiceIdentityDecision(invoiceId, outcome, ''); }
      catch (error) { return deps.showToast(error.message, 'error'); }
    }
    return openInvoiceWorkflowSheet(title, [
      '<div class="form-row"><label>Verification note</label><textarea name="note" rows="4" required placeholder="Record the evidence and reason for this decision."></textarea></div>',
    ].join(''), 'Save decision', values => saveInvoiceIdentityDecision(invoiceId, outcome, values.note.trim()));
  }

  async function saveInvoiceIdentityDecision(invoiceId, outcome, note) {
    const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoiceId) + '/identity-review/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...csrfHeader() },
      body: JSON.stringify({ outcome, note, client_request_id: requestId() }),
    });
    if (!response.ok || !response.data?.ok) throw new Error(response.data?.message || response.data?.error || 'Identity verification failed.');
    await loadDetail(invoiceId);
  }

  function openInvoiceWorkflowSheet(title, fieldsHtml, submitLabel, onSubmit) {
    return new Promise(function (resolve) {
      const previousFocus = document.activeElement;
      const parents = Array.from(document.querySelectorAll('.sheet-overlay.open')).filter(node => !node.inert);
      parents.forEach(node => { node.inert = true; });
      const overlay = document.createElement('div');
      overlay.className = 'sheet-overlay open invoice-workflow-overlay';
      overlay.setAttribute('role', 'dialog');
      overlay.setAttribute('aria-modal', 'true');
      overlay.setAttribute('aria-labelledby', 'invoice-workflow-title');
      overlay.innerHTML = [
        '<form class="sheet-panel invoice-workflow-form">',
        '<div class="sheet-handle"></div>',
        '<div class="sheet-header"><div><h2 id="invoice-workflow-title">' + escapeHtml(title) + '</h2></div>',
        '<button type="button" class="sheet-close-button miniapp-icon-button" aria-label="Close"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button></div>',
        '<div class="sheet-body"><div class="form-section">' + fieldsHtml + '</div><div class="invoice-workflow-error" role="alert" aria-live="polite"></div></div>',
        '<div class="sheet-footer"><button type="button" class="btn btn-secondary invoice-workflow-cancel">Cancel</button>',
        '<button type="submit" class="btn btn-primary">' + escapeHtml(submitLabel) + '</button></div>',
        '</form>',
      ].join('');
      document.body.appendChild(overlay);
      const form = overlay.querySelector('form');
      let settled = false;
      function close(value) {
        if (settled) return;
        settled = true;
        overlay.removeEventListener('keydown', onKeydown);
        overlay.remove();
        parents.forEach(node => { node.inert = false; });
        previousFocus?.focus?.();
        resolve(value);
      }
      function onKeydown(event) {
        event.stopPropagation();
        if (event.key === 'Escape') close(null);
        if (event.key === 'Tab') {
          const focusable = Array.from(overlay.querySelectorAll('button,select,input,textarea')).filter(function (node) { return !node.disabled; });
          if (!focusable.length) return;
          const first = focusable[0]; const last = focusable[focusable.length - 1];
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
        }
      }
      overlay.querySelector('.sheet-close-button').addEventListener('click', function () { close(null); });
      overlay.querySelector('.invoice-workflow-cancel').addEventListener('click', function () { close(null); });
      overlay.addEventListener('click', function (event) { if (event.target === overlay) close(null); });
      form.addEventListener('submit', async function (event) {
        event.preventDefault();
        if (form.dataset.saving || !form.reportValidity()) return;
        const values = Object.fromEntries(new FormData(form).entries());
        if (!onSubmit) { close(values); return; }
        form.dataset.saving = 'true';
        const button = form.querySelector('[type="submit"]');
        button.disabled = true;
        overlay.querySelector('.invoice-workflow-error').textContent = '';
        try {
          await onSubmit(values);
          close(values);
        } catch (error) {
          overlay.querySelector('.invoice-workflow-error').textContent = error.message || 'Could not save. Try again.';
          deps.showToast(error.message || 'Could not save. Try again.', 'error');
        } finally { delete form.dataset.saving; button.disabled = false; }
      });
      overlay.addEventListener('keydown', onKeydown);
      setTimeout(function () { overlay.querySelector('select,input,textarea,button')?.focus(); }, 30);
    });
  }

  function confirmInvoiceAction(title, message, confirmLabel) {
    return window.PortalDialogs?.confirmAction
      ? window.PortalDialogs.confirmAction(title, message, confirmLabel)
      : Promise.resolve(window.confirm(title + '\n\n' + message));
  }

  async function startInvoiceNameChange(invoice) {
    const identity = invoice.identity || {};
    const values = await openInvoiceWorkflowSheet('Request corrected invoice', [
      '<div class="invoice-workflow-context"><strong>Invoice holder</strong><span>' + escapeHtml(invoice.customer_name || '-') + '</span><small>ID ' + escapeHtml(invoice.customer_id || '-') + '</small></div>',
      '<div class="invoice-workflow-context"><strong>Applicant / borrower</strong><span>' + escapeHtml(identity.applicant_identity?.name || invoice.matched_farmer_name || '-') + '</span><small>ID ' + escapeHtml(identity.applicant_identity?.national_id || '-') + '</small></div>',
      '<div class="form-row"><label>Relationship</label><select name="relationship_type" required><option value="spouse">Spouse</option><option value="household_member">Other relative / household member</option></select></div>',
      '<div class="form-row"><label>Explanation <span class="meta">(required for Other)</span></label><textarea name="explanation" rows="2" placeholder="Add useful context"></textarea></div>',
      '<label class="invoice-confirm-row"><input type="checkbox" name="confirmed" value="yes" required><span>I confirm the invoice belongs to this household person and a corrected invoice is required.</span></label>',
      '<p class="invoice-workflow-info">Send the prepared letter, then upload its signed/agreed copy to clear the identity hold. The corrected invoice remains a follow-up.</p>',
    ].join(''), 'Create request');
    if (!values) return;
    if (values.relationship_type === 'household_member' && !values.explanation?.trim()) {
      return deps.showToast('Explain the relationship when choosing Other relative / household member.', 'error');
    }
    const retryKey = requestId();
    const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoice.id) + '/name-change/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': retryKey, ...csrfHeader() },
      body: JSON.stringify({
        relationship_type: values.relationship_type,
        explanation: values.explanation?.trim() || '',
        confirmed: values.confirmed === 'yes',
        invoice_revision: invoice.revision,
        application_revision: invoice.application_revision,
        client_request_id: retryKey,
      }),
    });
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.message || response.data?.error || 'Could not start the invoice-name change.', 'error');
    deps.showToast(response.data.letter_warning || 'Corrected-invoice request created.', response.data.letter_warning ? 'warning' : 'success');
    loadDetail(invoice.id);
  }

  async function generateInvoiceNameChangeLetter(change, invoiceId, button) {
    if (!change?.id || button?.disabled) return;
    if (button) { button.disabled = true; button.textContent = 'Generating...'; }
    const retryKey = requestId();
    try {
      if (!change.batch_id) {
        const assembled = await deps.apiFetch('/invoice-name-changes/', {
          method:'POST', headers:{'Content-Type':'application/json', ...csrfHeader()},
          body:JSON.stringify({item_ids:[change.id], client_request_id:retryKey + ':assemble'}),
        });
        if (!assembled.ok || !assembled.data?.ok) {
          if (invoiceId) await loadDetail(invoiceId);
          return deps.showToast(assembled.data?.error || 'Could not prepare the correction letter. Reopen the invoice before retrying.', 'error');
        }
        change.batch_id = assembled.data.batch.id;
      }
      const response = await deps.apiFetch('/invoice-name-changes/' + encodeURIComponent(change.batch_id) + '/generate/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': retryKey, ...csrfHeader() },
        body: JSON.stringify({ client_request_id: retryKey }),
      });
      if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.message || response.data?.error || 'Could not generate the letter.', 'error');
      const letter = response.data.batch?.latest_letter;
      if (letter?.preview_url) await openLetterPreview(letter);
      else deps.showToast('The letter was created, but its preview is unavailable. Download the DOCX from the record.', 'warning');
      if (invoiceId) loadDetail(invoiceId);
    } finally {
      if (button?.isConnected) { button.disabled = false; button.textContent = 'Prepare letter preview'; }
    }
  }

  async function markInvoiceNameChangeSent(change) {
    const letter = change?.latest_letter;
    if (!letter?.id || !letter?.is_current) {
      return deps.showToast('Prepare the current letter before recording it as sent.', 'error');
    }
    if (!await confirmInvoiceAction('Record letter sent', letter.filename, 'Record sent')) return;
    const response = await deps.apiFetch('/invoice-name-changes/' + encodeURIComponent(change.batch_id) + '/sent/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...csrfHeader() },
      body: JSON.stringify({ artifact_id: letter.id }),
    });
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.message || response.data?.error || 'Could not record the sent letter.', 'error');
    deps.showToast('Letter sent. Upload the signed/agreed copy when received.', 'success');
    if (change?.original_invoice_id) loadDetail(change.original_invoice_id);
  }

  async function correctSentInvoiceNameChange(change, invoiceId) {
    const values = await openInvoiceWorkflowSheet('Correct sent request', [
      '<div class="form-row"><label>Why is this correction needed?</label><textarea name="reason" rows="2" required></textarea></div>',
      '<div class="form-row"><label>Relationship</label><select name="relationship_type" required><option value="spouse"' + (change.relationship_type === 'spouse' ? ' selected' : '') + '>Spouse</option><option value="household_member"' + (change.relationship_type === 'household_member' ? ' selected' : '') + '>Other relative / household member</option></select></div>',
      '<div class="form-row"><label>Explanation</label><textarea name="explanation" rows="2">' + escapeHtml(change.explanation || '') + '</textarea></div>',
      '<p class="field-help">The already-sent letter stays in the audit history. A new version will be prepared and must be sent again.</p>',
    ].join(''), 'Prepare corrected letter');
    if (!values) return;
    const retryKey = requestId();
    const response = await deps.apiFetch('/invoice-name-change-items/' + encodeURIComponent(change.id) + '/correct-sent/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': retryKey, ...csrfHeader() },
      body: JSON.stringify({
        reason: values.reason.trim(), relationship_type: values.relationship_type,
        explanation: values.explanation.trim(), revision: change.revision,
        client_request_id: retryKey,
      }),
    });
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.message || response.data?.error || 'Could not correct the sent request.', 'error');
    deps.showToast(response.data.letter_warning || 'New letter version prepared.', response.data.letter_warning ? 'warning' : 'success');
    loadDetail(invoiceId);
  }

  async function confirmInvoiceReplacement(change) {
    if (change?.id) openReplacementSelector(change.id);
  }

  function correctionActionsHtml(rows) {
    if (!rows.length) return '';
    return '<section class="invoice-correction-next" aria-label="Corrected invoices">' + rows.map((row, index) =>
      '<div><strong>' + escapeHtml(row.applicant_name || 'Corrected invoice') + '</strong><button type="button" class="btn btn-primary" data-confirm-correction="' + index + '">Confirm corrected invoice</button></div>'
    ).join('') + '</section>';
  }

  function bindCorrectionActions(container, rows, after) {
    container.querySelectorAll('[data-confirm-correction]').forEach(button => {
      button.addEventListener('click', async () => {
        const row = rows[Number(button.dataset.confirmCorrection)];
        if (await confirmReplacementSelection(row.item_id, row, row.revision)) await after?.(button);
      });
    });
  }

  async function confirmReplacementSelection(itemId, row, revision) {
    const invoice = row.invoice || {id:row.invoice_id, revision:row.invoice_revision};
    const warnings = (row.warnings || []).map(text => '<p class="invoice-card-warning">' + escapeHtml(text) + '</p>').join('');
    const save = async values => {
        const result = await deps.apiFetch('/invoice-name-change-items/' + encodeURIComponent(itemId) + '/replacement/', {
          method:'POST', headers:{'Content-Type':'application/json', ...csrfHeader()},
          body:JSON.stringify({replacement_invoice_id:invoice.id, revision, invoice_revision:invoice.revision,
            verification_note:values.verification_note || '', client_request_id:requestId()}),
        });
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.message || result.data?.error || 'Could not confirm the replacement.');
        deps.showToast('Corrected invoice confirmed.', 'success');
    };
    if (!row.phone_note_required) {
      const message = ['Use invoice ' + (invoice.invoice_no || '') + ' as the corrected invoice?', ...(row.warnings || [])].join(' ');
      if (!await confirmInvoiceAction('Confirm corrected invoice', message, 'Confirm replacement')) return false;
      try { await save({}); return true; }
      catch (error) { deps.showToast(error.message || 'Could not confirm the replacement.', 'error'); return false; }
    }
    return openInvoiceWorkflowSheet('Confirm corrected invoice',
      '<p>The national ID matches the applicant.</p>' + warnings +
      '<div class="form-row"><label for="corrected-invoice-note">Phone verification note (required)</label><textarea id="corrected-invoice-note" name="verification_note" rows="3" maxlength="500" required></textarea></div>',
      'Confirm replacement', save);
  }

  async function downloadInvoiceLetter(artifactId, button) {
    if (!artifactId || button?.disabled) return;
    if (button) button.disabled = true;
    try {
      const result = await deps.apiFetch('/invoice-name-changes/' + encodeURIComponent(artifactId) + '/download-link/');
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.message || result.data?.error || 'Could not prepare the letter download.');
      const file = result.data;
      if (!await confirmInvoiceAction('Download letter', file.filename, 'Download')) return;
      if (deps.downloadPortalFile) deps.downloadPortalFile({url:file.download_url, filename:file.filename});
      else if (deps.openPortalLink) deps.openPortalLink(file.download_url);
    } catch (error) { deps.showToast(error.message || 'Could not start the download. Try again.', 'error'); }
    finally { if (button) button.disabled = false; }
  }

  async function uploadInvoiceAgreement(change, button) {
    const letter = change?.latest_letter;
    if (!letter?.id || button?.disabled) return;
    await openInvoiceWorkflowSheet('Upload agreed letter', [
      '<div class="invoice-workflow-context"><strong>Letter to confirm</strong><span>' + escapeHtml(letter.filename) + '</span></div>',
      '<div class="form-row"><label for="invoice-signed-letter">Signed/agreed copy</label><input id="invoice-signed-letter" name="signed_letter" type="file" accept="application/pdf,image/jpeg,image/png" required><small>PDF, JPG or PNG · up to 16 MB</small></div>',
      '<label class="invoice-confirm-row"><input type="checkbox" name="confirmed" value="yes" required><span>I confirm this is the signed/agreed copy of this letter.</span></label>',
    ].join(''), 'Save agreement', async function (values) {
      const form = new FormData(); form.append('signed_letter', values.signed_letter); form.append('confirmed', values.confirmed);
      const response = await deps.portalApi.postForm('/invoice-name-changes/' + encodeURIComponent(letter.id) + '/agreement/', form, deps.tg);
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.message || response.data?.error || 'Could not save the agreed letter.');
      deps.showToast('Agreement saved. The corrected invoice remains outstanding.', 'success');
      await loadDetail(change.original_invoice_id);
    });
  }

  async function createPaymentFromReceipt(receipt, button, container) {
    if (!receipt?.id) return;
    try {
      const latest = await deps.apiFetch('/invoice-receipts/' + encodeURIComponent(receipt.id) + '/');
      if (!latest.ok || !latest.data?.ok) throw new Error('Could not refresh the invoice delivery. Try again.');
      Object.assign(receipt, latest.data.receipt_batch);
    } catch (error) { return deps.showToast(error.message || 'Could not refresh the invoice delivery.', 'error'); }
    const matched = (receipt.items || []).filter(function (item) { return !item.allocated && (item.available_for_payment ?? (item.status === 'matched' && item.farmer_id)); });
    if (!matched.length) { if (button) button.hidden = true; return deps.showToast('No remaining invoices ready for payment.', 'info'); }
    const paymentModes = {};
    // Loan - Jawabu is the normal route.  Cash is an explicit per-invoice
    // exception, not a required choice repeated for every row.
    matched.forEach(function (item) { paymentModes[item.farmer_id] = 'LOAN-JAWABU'; });
    const cashToggles = container?.querySelectorAll?.('[data-invoice-receipt-cash]') || [];
    cashToggles.forEach(function (toggle) {
      if (toggle.getAttribute('aria-pressed') === 'true') paymentModes[toggle.dataset.invoiceReceiptCash] = 'CASH';
    });
    if (!window.confirm('Create one payment batch from this invoice delivery? Held invoice rows will stay visible but will not be payable.')) return;
    if (deps.setButtonLoading) deps.setButtonLoading(button, true, 'Creating...');
    try {
      const response = await deps.apiFetch('/invoice-receipts/' + encodeURIComponent(receipt.id) + '/payment/', {
        method: 'POST', headers: {'Content-Type': 'application/json', ...csrfHeader()},
        body: JSON.stringify({revision: receipt.revision, payment_modes: paymentModes, client_request_id: requestId()}),
      });
      if (response.data?.receipt_batch) {
        Object.assign(receipt, response.data.receipt_batch);
        if (button && !receipt.payable_count) button.hidden = true;
      }
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Could not create the payment batch.');
      const id = response.data.batch?.id;
      if (!id) throw new Error('The payment batch was created but could not be opened.');
      deps.showToast('Payment batch created from the invoice delivery.', 'success');
      if (window.PortalAppShell?.navigateUrl) window.PortalAppShell.navigateUrl('/portal/s/payments/' + encodeURIComponent(id) + '/');
      else window.location.assign('/portal/s/payments/' + encodeURIComponent(id) + '/');
    } catch (error) {
      deps.showToast(error.message || 'Could not create the payment batch.', 'error');
    } finally {
      if (deps.setButtonLoading) deps.setButtonLoading(button, false);
    }
  }

  function toggleReceiptCash(button) {
    const cash = button.getAttribute('aria-pressed') !== 'true';
    button.setAttribute('aria-pressed', cash ? 'true' : 'false');
    button.classList.toggle('is-cash', cash);
    button.title = cash ? 'Cash selected. Switch back to Loan - Jawabu' : 'Switch this invoice to Cash';
    button.setAttribute('aria-label', button.title);
    button.innerHTML = cash
      ? '<i data-lucide="banknote" aria-hidden="true"></i><span>Cash</span>'
      : '<i data-lucide="landmark" aria-hidden="true"></i><span>Loan</span>';
    window.lucide?.createIcons?.();
  }

  async function openInvoiceDetail(invoiceId) {
    if (!invoiceId) return;
    navigate('detail', invoiceId);
  }

  function closeInvoiceDetail() {
    el('invoice-detail-overlay')?.classList.remove('open');
  }

  async function searchCandidates() {
    const search = (el('invoice-match-search')?.value || '').trim();
    const target = el('invoice-match-candidates');
    if (!target) return;
    if (search.length < 2) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">Search farmer records</div><div class="es-sub">Use name, ID, phone, order, or customer no.</div></div>';
      return;
    }
    target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    const params = new URLSearchParams({ search: search });
    if (state.selectedInvoice?.id) params.set('invoice_id', state.selectedInvoice.id);
    params.set('scope', state.candidateScope);
    const result = await deps.apiFetch('/invoice-pool/farmers/?' + params.toString());
    const farmers = result.data?.farmers || [];
    if (!result.ok || !result.data?.ok || !farmers.length) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">No matching applicants</div><div class="es-sub">Try another ID, phone, name, or order.</div>' + (state.candidateScope === 'operational' ? '<button type="button" class="btn btn-secondary invoice-search-history">Search historical applicants</button>' : '<span class="badge badge-orange">Historical records searched</span>') + '</div>';
      target.querySelector('.invoice-search-history')?.addEventListener('click', function () { state.candidateScope = 'historical'; searchCandidates(); });
      return;
    }
    const scopeBanner = result.data.historical_search ? '<div class="invoice-history-banner"><strong>Historical records</strong><span>These applicants are outside the current operational pool. Confirm identity carefully.</span></div>' : '';
    target.innerHTML = scopeBanner + farmers.map(function (farmer) {
      const conflict = farmer.has_invoice
        ? '<div class="batch-warning" style="margin-top:8px;">' + escapeHtml(farmer.invoice_conflict_label || 'This farmer already has an invoice.') + '</div>'
        : '';
      const reasons = Array.isArray(farmer.match_reasons) && farmer.match_reasons.length
        ? '<div class="fc-badges" style="margin-top:6px;">' + farmer.match_reasons.map(function (reason) {
          return '<span class="badge badge-blue">' + escapeHtml(reason) + '</span>';
        }).join('') + '</div>'
        : '';
      const tier = farmer.match_tier || 'search_result';
      const selectable = farmer.selectable !== false;
      const eligibilityWarning = !selectable
        ? '<div class="invoice-card-warning" style="margin-top:8px;">' + escapeHtml(farmer.status_note || 'This client cannot receive an invoice yet.') + '</div>'
        : '';
      const tierLabel = tier === 'strong' ? 'Strong suggestion' : tier === 'likely' ? 'Likely suggestion' : tier === 'possible' ? 'Possible match' : 'Search result';
      const invoice = state.selectedInvoice || {};
      return [
        '<div class="farmer-card batch-card invoice-match-candidate" style="cursor:default;">',
        '<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start;flex-wrap:wrap;">',
        '<div>',
        '<div class="invoice-card-heading"><div class="fc-name">' + escapeHtml(farmer.customer_name || 'Unnamed applicant') + '</div><span class="badge ' + (tier === 'strong' ? 'badge-green' : tier === 'likely' ? 'badge-blue' : 'badge-grey') + '">' + escapeHtml(tierLabel) + '</span></div>',
        '<div class="invoice-match-comparison">',
        '<div><strong>Name</strong><span>Invoice: ' + escapeHtml(invoice.customer_name || '-') + '</span><span>Applicant: ' + escapeHtml(farmer.customer_name || '-') + '</span></div>',
        '<div><strong>National ID</strong><span>Invoice: ' + escapeHtml(invoice.customer_id || '-') + '</span><span>Applicant: ' + escapeHtml(farmer.national_id || '-') + '</span></div>',
        '<div><strong>Phone</strong><span>Invoice: <span data-miniapp-phone>' + escapeHtml(invoice.customer_phone || '-') + '</span></span><span>Applicant: <span data-miniapp-phone>' + escapeHtml(farmer.primary_phone || '-') + '</span></span></div>',
        '</div>',
        '<div class="fc-sub">' + escapeHtml(deps.locationText(farmer)) + (farmer.order_number ? ' | Order ' + escapeHtml(farmer.order_number) : '') + (farmer.customer_no ? ' | Customer No ' + escapeHtml(farmer.customer_no) : '') + '</div>',
        reasons,
        eligibilityWarning,
        conflict,
        '</div>',
        '<button class="btn btn-primary invoice-select-candidate" data-farmer="' + escapeHtml(farmer.id) + '"' + (farmer.has_invoice ? ' data-conflict="1"' : '') + (selectable ? '' : ' disabled') + '>Confirm match</button>',
        '</div>',
        '</div>',
      ].join('');
    }).join('');
    target.querySelectorAll('.invoice-select-candidate:not([disabled])').forEach(function (btn) {
      btn.addEventListener('click', function () {
        matchInvoiceToFarmer(btn.dataset.farmer, btn.dataset.conflict === '1');
      });
    });
  }

  async function matchInvoiceToFarmer(farmerId, hasConflict) {
    if (!state.selectedInvoice?.id) return;
    const invoiceId = state.selectedInvoice.id;
    let response;
    const save = async note => {
      response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoiceId) + '/match/', {
        method:'POST', headers:{'Content-Type':'application/json', ...csrfHeader()},
        body:JSON.stringify({farmer_id:farmerId, note}),
      });
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.message || response.data?.error || 'Could not match invoice.');
    };
    if (hasConflict) {
      if (!await confirmInvoiceAction('Replace matched invoice?', 'This applicant already has an invoice. Continue only if the selected invoice should replace it.', 'Replace invoice')) return;
    }
    try { await save(''); }
    catch (error) { deps.showToast(error.message || 'Could not match invoice.', 'error'); return; }
    deps.showToast(response.data?.drive_archive_warning || 'Invoice matched.', response.data?.drive_archive_warning ? 'warning' : 'success');
    closeMatchOverlay();
    load(state.page);
  }

  async function unmatchInvoice(invoiceId) {
    const invoice = readRoute().view === 'detail' && state.detailInvoice?.id === invoiceId ? state.detailInvoice : (state.invoices || []).find(row => row.id === invoiceId);
    const pending = ['draft', 'awaiting_replacement'].includes(invoice?.identity?.name_change?.status);
    if (!await confirmInvoiceAction(pending ? 'Unmatch invoice and cancel correction?' : 'Unmatch invoice?',
      pending ? 'This cancels the unfinished correction and removes the match. Letters and history are kept.' : 'This removes the invoice-to-applicant link and clears the applicant invoice fields where applicable.', 'Unmatch invoice')) return;
    const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoiceId) + '/unmatch/', {
      method: 'POST',
      body: JSON.stringify({revision:invoice?.revision, client_request_id:requestId()}),
    });
    if (!response.ok || !response.data?.ok) {
      deps.showToast(response.data?.message || response.data?.error || 'Could not unmatch invoice.', 'error');
      return;
    }
    deps.showToast('Invoice unmatched.', 'success');
    load(state.page);
  }

  async function ignoreInvoice(invoiceId, { duplicateOf = '' } = {}) {
    const title = duplicateOf ? 'Remove duplicate invoice?' : 'Ignore invoice?';
    const message = duplicateOf
      ? 'This duplicate will leave the active list and remain available under Ignored. The original invoice is unchanged.'
      : 'This invoice will leave the active list but remain under Ignored. You can match it from there or restore it to the review list.';
    if (!await confirmInvoiceAction(title, message, duplicateOf ? 'Remove duplicate' : 'Ignore invoice')) return false;
    const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoiceId) + '/ignore/', {
      method: 'POST',
      body: JSON.stringify(duplicateOf ? { note: 'Duplicate removed; duplicate of invoice ' + duplicateOf + '.' } : {}),
    });
    if (!response.ok || !response.data?.ok) {
      deps.showToast(response.data?.message || response.data?.error || 'Could not ignore invoice.', 'error');
      return false;
    }
    const archiveWarning = response.data?.drive_archive_warning;
    const sharedPdf = response.data?.shared_pdf;
    deps.showToast(
      archiveWarning || (sharedPdf
        ? 'Invoice ignored. Its PDF also contains active invoices, so the shared file stays in Drive.'
        : response.data?.drive_archived
          ? (duplicateOf ? 'Duplicate removed from active invoices and its PDF filed under Ignored.' : 'Invoice ignored and its PDF filed under Ignored.')
          : 'Invoice ignored. The source PDF location needs review.'),
      archiveWarning ? 'warning' : 'success',
    );
    load(state.page);
    return true;
  }

  async function restoreInvoice(invoiceId) {
    if (!await confirmInvoiceAction('Restore invoice?', 'This invoice will return to the invoice review list.', 'Restore invoice')) return;
    const response = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(invoiceId) + '/restore/', {
      method: 'POST',
      body: JSON.stringify({}),
    });
    if (!response.ok || !response.data?.ok) {
      deps.showToast(response.data?.message || response.data?.error || 'Could not restore invoice.', 'error');
      return;
    }
    deps.showToast(response.data?.drive_archive_warning || 'Invoice restored.', response.data?.drive_archive_warning ? 'warning' : 'success');
    load(state.page);
  }

  async function bulkInvoiceAction(action, options = {}) {
    const ids = Array.from(state.selectedIds);
    if (!ids.length) return deps.showToast('Select at least one invoice first.', 'error');
    const label = action === 'restore' ? 'restore' : ['delete', 'delete_duplicates'].includes(action) ? 'delete' : 'ignore';
    const title = label === 'delete' ? 'Delete selected invoices?' : (label === 'restore' ? 'Restore' : 'Ignore') + ' selected invoices?';
    const message = label === 'delete'
      ? ids.length + ' invoice(s) will be removed from the database. Unused PDFs will be deleted from Drive. Shared files and protected payment evidence are kept. This cannot be undone.'
      : ids.length + ' invoice(s) will be ' + (label === 'restore' ? 'returned to review.' : 'moved to Ignored. Matching is never performed in bulk.');
    const confirmed = await confirmInvoiceAction(
      title,
      message,
      label === 'restore' ? 'Restore selected' : label === 'delete' ? 'Delete invoices' : 'Ignore selected',
    );
    if (!confirmed) return false;
    const response = await deps.apiFetch('/invoice-pool/bulk-action/', {
      method: 'POST',
      body: JSON.stringify({ action: action, invoice_ids: ids, revisions: Object.fromEntries((state.invoices || []).filter(item => ids.includes(item.id)).map(item => [item.id, item.revision])) }),
    });
    if (!response.ok || !response.data?.ok) {
      deps.showToast(response.data?.message || response.data?.error || 'Bulk action failed.', 'error');
      return false;
    }
    state.selectedIds.clear();
    const changed = response.data.changed_count || 0;
    const skipped = response.data.skipped_count || 0;
    const actionMessage = label === 'delete' ? 'Deleted ' : 'Updated ';
    const driveWarning = (response.data.drive_warnings || []).join(' ');
    const sharedPdfNote = response.data.shared_pdf_count
      ? ' Shared source PDF kept because it still contains active invoices.' : '';
    const filedPdfNote = response.data.drive_archived_count
      ? ' Source PDF filed under Ignored.' : '';
    const reasons = [...new Set((response.data.skipped || []).map(item => item.reason).filter(Boolean))];
    deps.showToast(actionMessage + changed + ' invoice(s)' + (skipped ? '; kept ' + skipped + ': ' + reasons.join('; ') : '') + '.' + sharedPdfNote + filedPdfNote + (driveWarning ? ' ' + driveWarning : ''), skipped || driveWarning ? 'warning' : 'success');
    load(state.page);
    if (label === 'delete') cleanupFiles();
    return true;
  }

  async function cleanupFiles(retry = false, quiet = false) {
    if (retry) {
      window.location.assign('/portal/s/settings/?recovery=1');
      return;
    }
    try {
      const response = await deps.apiFetch('/invoice-pool/cleanup/', {method: 'POST', body: JSON.stringify({retry})});
      if (!response.ok || !response.data?.ok) throw new Error('Cleanup unavailable');
      const pending = Number(response.data?.pending_count || 0);
      if (el('invoice-retry-cleanup')) el('invoice-retry-cleanup').hidden = !pending;
      if (pending && !quiet) deps.showToast('Invoices removed. PDF cleanup is pending; you can continue working.', 'warning');
    } catch (_) {
      if (el('invoice-retry-cleanup')) el('invoice-retry-cleanup').hidden = false;
      if (!quiet) deps.showToast('Invoices removed. PDF cleanup will retry separately.', 'warning');
    }
  }

  async function selectAllFilteredDuplicates() {
    if (!canWriteInvoices()) return;
    const params = new URLSearchParams({ workspace: state.workspace || 'inbox', review: 'duplicates', include_duplicate_ids: '1' });
    if (state.status) params.set('status', state.status);
    if (state.search) params.set('search', state.search);
    const button = el('invoice-select-all-duplicates');
    if (button) button.disabled = true;
    try {
      const response = await deps.apiFetch('/invoice-pool/?' + params.toString());
      if (!response.ok || !response.data?.ok) {
        return deps.showToast(response.data?.message || response.data?.error || 'Could not load the duplicate selection.', 'error');
      }
      const ids = response.data.duplicate_ids || [];
      state.selectedIds = new Set(ids.map(String));
      updateBulkToolbar();
      if (el('invoice-pool-list')) {
        const visible = Array.from(el('invoice-pool-list').querySelectorAll('.invoice-select-row'));
        visible.forEach(function (input) {
          input.checked = state.selectedIds.has(input.dataset.invoice);
          input.closest('.invoice-pool-card')?.classList.toggle('is-selected', input.checked);
        });
      }
      deps.showToast(ids.length ? 'Selected ' + ids.length + ' removable duplicate copies. Originals and payment evidence are kept.' : 'No removable duplicate copies. Originals and payment evidence are kept.', ids.length ? 'success' : 'warning');
    } catch (_) {
      deps.showToast('Could not load the duplicate selection. Refresh and try again.', 'error');
    } finally {
      if (button?.isConnected) button.disabled = false;
    }
  }

  async function deleteDuplicateInvoice(invoiceId) {
    state.selectedIds = new Set([String(invoiceId)]);
    const deleted = await bulkInvoiceAction('delete_duplicates', { requireDuplicateFilter: false });
    if (deleted) navigate('inbox');
  }

  function updateNameChangeSelection() {
    const bar = el('invoice-name-change-selection');
    const count = el('invoice-name-change-selected-count');
    const size = state.selectedNameChanges.size;
    if (bar) bar.style.display = size ? 'flex' : 'none';
    if (count) count.textContent = size + ' selected';
  }

  function renderNameChangePagination(pagination) {
    const target = el('pg-invoice-name-changes');
    if (!target || !pagination || pagination.pages <= 1) {
      if (target) target.innerHTML = '';
      return;
    }
    target.innerHTML = '<button type="button" data-page="' + (pagination.page - 1) + '"' + (pagination.page <= 1 ? ' disabled' : '') + '>Prev</button><span class="pg-info">Page ' + escapeHtml(pagination.page) + ' of ' + escapeHtml(pagination.pages) + '</span><button type="button" data-page="' + (pagination.page + 1) + '"' + (pagination.page >= pagination.pages ? ' disabled' : '') + '>Next</button>';
    target.querySelectorAll('button:not([disabled])').forEach(function (button) {
      button.addEventListener('click', function () { loadNameChanges(Number(button.dataset.page)); });
    });
  }

  function renderNameChanges(data) {
    const target = el('invoice-name-change-list');
    if (!target) return;
    const items = data.items || [];
    const batchById = new Map((data.batches || []).map(function (batch) { return [batch.id, batch]; }));
    document.querySelectorAll('#invoice-name-change-tabs [data-count]').forEach(function (badge) {
      badge.textContent = data.counts?.[badge.dataset.count] || 0;
    });
    document.querySelectorAll('#invoice-name-change-tabs [data-segment]').forEach(function (button) {
      button.classList.toggle('active', button.dataset.segment === state.nameChangeSegment);
    });
    if (!items.length) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">No requests in this view</div><div class="es-sub">Requests move here as identity verification, letters, and replacements progress.</div></div>';
      renderNameChangePagination(data.pagination || {});
      return;
    }
    target.innerHTML = items.map(function (item) {
      const ready = item.status === 'draft' && !item.batch_id;
      const batch = item.batch_id ? batchById.get(item.batch_id) : null;
      const checked = state.selectedNameChanges.has(item.id) ? ' checked' : '';
      const age = item.age_days ? '<span class="badge badge-orange">' + escapeHtml(item.age_days) + ' day' + (item.age_days === 1 ? '' : 's') + ' here</span>' : '<span class="badge badge-grey">Updated today</span>';
      let primary = '';
      let secondary = '';
      if (batch?.status === 'draft') {
        primary = batch.latest_letter?.is_current && batch.latest_letter?.drive_url
          ? '<button type="button" class="btn btn-primary name-change-record-sent" data-batch="' + escapeHtml(batch.id) + '">Record sent</button>'
          : '<button type="button" class="btn btn-primary name-change-generate" data-batch="' + escapeHtml(batch.id) + '">Generate letter</button>';
        secondary = batch.latest_letter?.download_url ? '<button type="button" class="name-change-download" data-artifact="' + escapeHtml(batch.latest_letter.id) + '">Download current letter</button>' : '';
      } else if (item.status === 'awaiting_replacement') {
        primary = '<button type="button" class="btn btn-primary name-change-replacement" data-item="' + escapeHtml(item.id) + '">Select replacement</button>';
        secondary = '<button type="button" class="name-change-close" data-item="' + escapeHtml(item.id) + '" data-action="withdraw">Withdraw request</button>';
      } else if (item.status === 'cancelled' || item.status === 'withdrawn') {
        primary = '<button type="button" class="btn btn-primary name-change-follow-up" data-item="' + escapeHtml(item.id) + '">Start follow-up</button>';
      } else if (ready) {
        secondary = '<button type="button" class="name-change-close" data-item="' + escapeHtml(item.id) + '" data-action="cancel">Cancel request</button>';
      }
      return [
        '<article class="farmer-card invoice-name-change-card" data-item="' + escapeHtml(item.id) + '">',
        '<div class="invoice-name-change-card-main">',
        ready ? '<input type="checkbox" class="name-change-select" data-item="' + escapeHtml(item.id) + '" aria-label="Select ' + escapeHtml(item.applicant_name) + '"' + checked + '>' : '<span></span>',
        '<div><div class="invoice-card-heading"><div class="fc-name">' + escapeHtml(item.applicant_name || 'Applicant') + '</div><span class="badge ' + (item.status === 'completed' ? 'badge-green' : item.status === 'withdrawn' || item.status === 'cancelled' ? 'badge-grey' : 'badge-blue') + '">' + escapeHtml(item.status.replaceAll('_', ' ')) + '</span></div>',
        '<div class="fc-sub">Invoice holder: ' + escapeHtml(item.invoice_holder_name || '-') + ' · Invoice ' + escapeHtml(item.original_invoice_no || '-') + '</div>',
        '<div class="fc-badges">' + age + (item.batch_reference ? '<span class="badge badge-blue">' + escapeHtml(item.batch_reference) + '</span>' : '<span class="badge badge-grey">Not yet in a letter</span>') + '</div>',
        item.closed_reason ? '<div class="invoice-card-warning">' + escapeHtml(item.closed_reason) + '</div>' : '',
        '</div></div>',
        '<div class="invoice-card-actions">' + primary + '<details class="invoice-card-menu"><summary>More</summary><div><button type="button" class="name-change-open-invoice" data-invoice="' + escapeHtml(item.original_invoice_id) + '">View source invoice</button>' + secondary + '</div></details></div>',
        '</article>',
      ].join('');
    }).join('');
    target.querySelectorAll('.name-change-select').forEach(function (input) {
      input.addEventListener('change', function () {
        if (input.checked) state.selectedNameChanges.add(input.dataset.item);
        else state.selectedNameChanges.delete(input.dataset.item);
        updateNameChangeSelection();
      });
    });
    target.querySelectorAll('.name-change-open-invoice').forEach(function (button) { button.addEventListener('click', function () { window.sessionStorage?.setItem('portalInvoiceDetailReturn', 'name_changes'); window.sessionStorage?.setItem('portalInvoiceNameChangeFocus', button.closest('[data-item]')?.dataset.item || ''); openInvoiceDetail(button.dataset.invoice); }); });
    target.querySelectorAll('.name-change-generate').forEach(function (button) {
      button.addEventListener('click', function () {
        const batch = batchById.get(button.dataset.batch); if (batch) generateInvoiceNameChangeLetter({ batch_id: batch.id }, '', button).then(function () { loadNameChanges(state.nameChangePage); });
      });
    });
    target.querySelectorAll('.name-change-record-sent').forEach(function (button) { button.addEventListener('click', function () { const batch = batchById.get(button.dataset.batch); if (batch) markInvoiceNameChangeSent({ batch_id: batch.id, latest_letter: batch.latest_letter }).then(function () { loadNameChanges(state.nameChangePage); }); }); });
    target.querySelectorAll('.name-change-download').forEach(function (button) { button.addEventListener('click', function () {
      downloadInvoiceLetter(button.dataset.artifact, button);
    }); });
    target.querySelectorAll('.name-change-close').forEach(function (button) { button.addEventListener('click', function () { closeNameChangeRequest(button.dataset.item, button.dataset.action); }); });
    target.querySelectorAll('.name-change-follow-up').forEach(function (button) { button.addEventListener('click', function () { startNameChangeFollowUp(button.dataset.item); }); });
    target.querySelectorAll('.name-change-replacement').forEach(function (button) { button.addEventListener('click', function () { openReplacementSelector(button.dataset.item); }); });
    renderNameChangePagination(data.pagination || {});
    const focusId = window.sessionStorage?.getItem('portalInvoiceNameChangeFocus');
    if (focusId) {
      const focused = target.querySelector('[data-item="' + CSS.escape(focusId) + '"]');
      if (focused) { focused.scrollIntoView({ block: 'center' }); focused.classList.add('is-focused'); }
      window.sessionStorage?.removeItem('portalInvoiceNameChangeFocus');
    }
    updateNameChangeSelection();
  }

  async function loadNameChanges(page) {
    state.nameChangePage = page || 1;
    const params = new URLSearchParams({ segment: state.nameChangeSegment, page: String(state.nameChangePage) });
    if (state.nameChangeSearch) params.set('search', state.nameChangeSearch);
    const target = el('invoice-name-change-list');
    if (target) target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    const response = await deps.apiFetch('/invoice-name-changes/?' + params.toString());
    if (!response.ok || !response.data?.ok) {
      if (target) target.innerHTML = '<div class="empty-state"><div class="es-title">Could not load name changes</div><div class="es-sub">Refresh and try again.</div></div>';
      return;
    }
    renderNameChanges(response.data);
  }

  async function createNameChangeBatch() {
    const itemIds = Array.from(state.selectedNameChanges);
    if (!itemIds.length) return;
    const key = requestId();
    const response = await deps.apiFetch('/invoice-name-changes/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key, ...csrfHeader() },
      body: JSON.stringify({ item_ids: itemIds, client_request_id: key }),
    });
    if (!response.ok || !response.data?.ok) {
      const conflicts = response.data?.conflicts || [];
      const detail = conflicts.length ? conflicts.map(function (item) { return item.applicant_name + ': ' + item.reason.replaceAll('_', ' '); }).join('\n') : (response.data?.message || response.data?.error);
      deps.showToast(detail || 'Could not create the letter batch.', 'error');
      state.selectedNameChanges = new Set(response.data?.available_item_ids || itemIds);
      return loadNameChanges(state.nameChangePage);
    }
    state.selectedNameChanges.clear();
    state.nameChangeSegment = 'draft_letters';
    deps.showToast('Letter batch created.', 'success');
    loadNameChanges(1);
  }

  async function closeNameChangeRequest(itemId, action, invoiceId = '') {
    const withdraw = action === 'withdraw';
    const message = withdraw
      ? 'Confirm that HB has been told to disregard the sent request. Existing letters remain in history; this does not approve the invoice or release its identity hold.'
      : 'Cancel this unsent request? No letter will be sent. The invoice and its history will remain.';
    if (!await confirmInvoiceAction(withdraw ? 'Withdraw sent request?' : 'Cancel request?', message, withdraw ? 'Confirm withdrawal' : 'Cancel request')) return;
    const response = await deps.apiFetch('/invoice-name-change-items/' + encodeURIComponent(itemId) + '/close/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...csrfHeader() },
      body: JSON.stringify({ action, hb_notified: withdraw, client_request_id: requestId() }),
    });
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.message || response.data?.error || 'Could not close the request.', 'error');
    deps.showToast(withdraw ? 'Request withdrawn.' : 'Request cancelled.', 'success');
    if (invoiceId) await loadDetail(invoiceId);
    else loadNameChanges(state.nameChangePage);
  }

  async function startNameChangeFollowUp(itemId, invoiceId = '') {
    if (!await confirmInvoiceAction('Start follow-up request?', 'The previous request and letters remain unchanged. Identity must be verified again before preparing a new letter.', 'Start follow-up')) return;
    const key = requestId();
    const response = await deps.apiFetch('/invoice-name-change-items/' + encodeURIComponent(itemId) + '/follow-up/', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key, ...csrfHeader() }, body: JSON.stringify({ client_request_id: key }),
    });
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.message || response.data?.error || 'Could not start the follow-up.', 'error');
    if (invoiceId) { await loadDetail(invoiceId); return; }
    window.sessionStorage?.setItem('portalInvoiceNameChangeFocus', response.data.name_change.id);
    window.sessionStorage?.setItem('portalInvoiceDetailReturn', 'name_changes');
    openInvoiceDetail(response.data.name_change.original_invoice_id);
  }

  async function openReplacementSelector(itemId) {
    const overlay = document.createElement('div');
    overlay.className = 'sheet-overlay open invoice-workflow-overlay';
    overlay.setAttribute('role', 'dialog'); overlay.setAttribute('aria-modal', 'true'); overlay.setAttribute('aria-labelledby', 'replacement-sheet-title');
    overlay.innerHTML = '<div class="sheet-panel invoice-workflow-form"><div class="sheet-handle"></div><div class="sheet-header"><div><h2 id="replacement-sheet-title">Select corrected invoice</h2><p class="sheet-sub">The national ID must match. Name differences are shown for review.</p></div><button type="button" class="sheet-close-button miniapp-icon-button" aria-label="Close"><i data-lucide="x" aria-hidden="true"></i></button></div><div class="sheet-body"><label class="invoice-search-control"><span class="sr-only">Search replacement invoices</span><input type="search" placeholder="Name, ID, phone, or invoice"></label><div class="replacement-candidate-list farmer-list"></div></div></div>';
    document.body.appendChild(overlay);
    const list = overlay.querySelector('.replacement-candidate-list');
    const input = overlay.querySelector('input');
    function close() { overlay.remove(); }
    async function search() {
      list.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
      const params = new URLSearchParams(); if (input.value.trim()) params.set('search', input.value.trim());
      const response = await deps.apiFetch('/invoice-name-change-items/' + encodeURIComponent(itemId) + '/replacement-candidates/?' + params.toString());
      const rows = response.data?.candidates || [];
      if (!response.ok || !response.data?.ok) { list.innerHTML = '<div class="empty-state"><div class="es-title">Could not load corrected invoices</div><div class="es-sub">' + escapeHtml(response.data?.message || response.data?.error || 'Refresh and try again.') + '</div></div>'; return; }
      if (!rows.length) { list.innerHTML = '<div class="empty-state"><div class="es-title">No replacement invoices found</div><div class="es-sub">Upload the corrected PDF, then search again.</div></div>'; return; }
      list.innerHTML = rows.map(function (row) {
        const inv = row.invoice;
        const identityMatches = row.id_match;
        const badge = identityMatches
          ? '<span class="badge badge-green">Identity matches</span>'
          : '<span class="badge badge-grey">Cannot select</span>';
        const phone = inv.customer_phone ? ' · <span data-miniapp-phone>' + escapeHtml(inv.customer_phone) + '</span>' : '';
        return '<article class="farmer-card replacement-candidate"><div><div class="invoice-card-heading"><div class="fc-name">Invoice ' + escapeHtml(inv.invoice_no || '-') + '</div>' + badge + '</div><div class="fc-sub">' + escapeHtml(inv.customer_name || '-') + ' · ID ' + escapeHtml(inv.customer_id || '-') + phone + ' · ' + escapeHtml(inv.status) + '</div>' + (row.status_note ? '<div class="invoice-card-warning">' + escapeHtml(row.status_note) + '</div>' : '') + '</div><button type="button" class="btn btn-primary choose-replacement" data-invoice="' + escapeHtml(inv.id) + '"' + (row.selectable ? '' : ' disabled') + '>Select</button></article>';
      }).join('');
      list.querySelectorAll('.choose-replacement:not([disabled])').forEach(function (button) { button.addEventListener('click', async function () {
        const row = rows.find(row => row.invoice.id === button.dataset.invoice);
        const values = await confirmReplacementSelection(itemId, row, response.data.revision);
        if (!values) return;
        close();
        const route = readRoute();
        if (route.view === 'detail') loadDetail(route.invoiceId);
        else loadNameChanges(state.nameChangePage);
      }); });
    }
    overlay.querySelector('.sheet-close-button').addEventListener('click', close); overlay.addEventListener('click', function (event) { if (event.target === overlay) close(); });
    input.addEventListener('input', function () { clearTimeout(candidateTimer); candidateTimer = setTimeout(search, 300); });
    search(); setTimeout(function () { input.focus(); }, 30);
  }

  function bindFilters() {
    if (document.documentElement.dataset.invoiceFiltersBound === 'true') return;
    document.documentElement.dataset.invoiceFiltersBound = 'true';
    const components = window.MiniAppComponents || {};
    const syncFilterPresentation = function () {
      const select = el('invoice-pool-review');
      const count = el('invoice-filter-count');
      const activeCount = state.review ? 1 : 0;
      if (count) { count.hidden = !activeCount; count.textContent = String(activeCount); }
      components.renderFilterChips?.(el('invoice-filter-chips'), state.review ? {
        review: {label: 'Show', text: select?.selectedOptions?.[0]?.textContent || state.review, value: state.review},
      } : {}, function () {
        state.selectedIds.clear();
        state.review = '';
        if (select) select.value = '';
        syncFilterPresentation();
        load(1);
      });
    };
    invoiceFilterSheet = components.bindFilterSheet?.({
      trigger: el('invoice-filter-trigger'), overlay: el('invoice-filter-overlay'),
      sheet: el('invoice-filter-sheet'), form: el('invoice-filter-form'), onApply: function () {},
    });
    syncFilterPresentation();
    document.addEventListener('change', function (event) {
      if (event.target.id === 'invoice-pool-review') {
        if (state.review !== (event.target.value || '')) state.selectedIds.clear();
        state.review = event.target.value || '';
      }
      else return;
      syncFilterPresentation();
      updateBulkToolbar();
      load(1);
    });
    document.addEventListener('input', function (event) {
      if (event.target.id === 'invoice-name-change-search') {
        clearTimeout(searchTimer);
        state.nameChangeSearch = event.target.value.trim();
        searchTimer = setTimeout(function () { loadNameChanges(1); }, 300);
        return;
      }
      if (event.target.id !== 'invoice-pool-search') return;
      if (el('invoice-pool-search-clear')) el('invoice-pool-search-clear').hidden = !event.target.value;
      if (state.search !== event.target.value.trim()) state.selectedIds.clear();
      clearTimeout(searchTimer);
      state.search = event.target.value.trim();
      updateBulkToolbar();
      searchTimer = setTimeout(function () { load(1); }, 350);
    });
    document.addEventListener('click', function (event) {
      const segment = event.target.closest('#invoice-name-change-tabs [data-segment]');
      if (segment) {
        state.nameChangeSegment = segment.dataset.segment;
        state.selectedNameChanges.clear();
        updateNameChangeSelection();
        loadNameChanges(1);
        return;
      }
      if (event.target.closest('#invoice-name-change-create-batch')) {
        createNameChangeBatch();
        return;
      }
      if (event.target.closest('#invoice-name-change-clear')) {
        state.selectedNameChanges.clear();
        document.querySelectorAll('.name-change-select').forEach(function (input) { input.checked = false; });
        updateNameChangeSelection();
        return;
      }
      if (event.target.closest('#invoice-pool-search-clear')) {
        state.selectedIds.clear();
        state.search = '';
        if (el('invoice-pool-search')) { el('invoice-pool-search').value = ''; el('invoice-pool-search').focus(); }
        el('invoice-pool-search-clear').hidden = true;
        load(1);
        return;
      }
      if (event.target.closest('#invoice-pool-clear')) {
        state.selectedIds.clear();
        state.review = '';
        if (el('invoice-pool-review')) el('invoice-pool-review').value = '';
        syncFilterPresentation();
        invoiceFilterSheet?.close?.();
        load(1);
      }
    });
  }

  function bindMatchOverlay() {
    el('invoice-match-close')?.addEventListener('click', closeMatchOverlay);
    el('invoice-match-overlay')?.addEventListener('click', function (event) {
      if (event.target === el('invoice-match-overlay')) closeMatchOverlay();
    });
    el('invoice-match-search')?.addEventListener('input', function () {
      clearTimeout(candidateTimer);
      candidateTimer = setTimeout(searchCandidates, 300);
    });
    el('invoice-detail-close')?.addEventListener('click', closeInvoiceDetail);
    el('invoice-detail-overlay')?.addEventListener('click', function (event) {
      if (event.target === el('invoice-detail-overlay')) closeInvoiceDetail();
    });
  }

  function bindBulkActions() {
    if (document.documentElement.dataset.invoiceBulkActionsBound === 'true') return;
    document.documentElement.dataset.invoiceBulkActionsBound = 'true';
    document.addEventListener('click', function (event) {
      const button = event.target.closest('#invoice-select-all-duplicates, #invoice-bulk-delete-duplicates, #invoice-bulk-delete, #invoice-retry-cleanup, #invoice-bulk-ignore, #invoice-bulk-restore, #invoice-selection-clear');
      if (!button) return;
      if (button.id === 'invoice-select-all-duplicates') {
        selectAllFilteredDuplicates();
        return;
      }
      if (button.id === 'invoice-bulk-delete') return bulkInvoiceAction('delete');
      if (button.id === 'invoice-retry-cleanup') return cleanupFiles(true);
      if (button.id === 'invoice-bulk-delete-duplicates') {
        bulkInvoiceAction('delete_duplicates');
        return;
      }
      if (button.id === 'invoice-bulk-ignore') {
        bulkInvoiceAction('ignore');
        return;
      }
      if (button.id === 'invoice-bulk-restore') {
        bulkInvoiceAction('restore');
        return;
      }
      state.selectedIds.clear();
      document.querySelectorAll('.invoice-select-row').forEach(function (input) { input.checked = false; });
      updateBulkToolbar();
    });
  }

  function bindUpload() {
    if (document.documentElement.dataset.invoicePoolUploadBound === 'true') return;
    document.documentElement.dataset.invoicePoolUploadBound = 'true';
    document.addEventListener('change', function (event) {
      if (event.target.id !== 'invoice-pool-file') return;
      const files = event.target.files ? Array.from(event.target.files) : [];
      const dropzone = document.getElementById('invoice-pool-dropzone');
      const title = document.getElementById('invoice-pool-file-title');
      const detail = document.getElementById('invoice-pool-file-detail');
      dropzone?.classList.toggle('has-selection', files.length > 0);
      if (title) title.textContent = files.length ? (files.length === 1 ? files[0].name : files.length + ' invoice PDFs selected') : 'Upload invoice PDFs';
      if (detail) detail.textContent = files.length > 1 ? files.slice(0, 3).map(function (file) { return file.name; }).join(' · ') : (files.length ? 'Ready to upload and parse' : 'One invoice per file. Select separate PDFs together.');
    });
    document.addEventListener('submit', async function (event) {
      const form = event.target.closest('#invoice-pool-upload-form');
      if (!form) return;
      event.preventDefault();
      if (invoiceUploadRunning) return;
      const fileInput = form.querySelector('#invoice-pool-file');
      const resultBox = form.parentElement?.querySelector('#invoice-pool-upload-result');
      const submit = form.querySelector('#invoice-pool-upload-submit');
      const files = fileInput?.files ? Array.from(fileInput.files) : [];
      if (!files.length) return deps.showToast('Select at least one invoice PDF first.', 'error');
      const invalid = files.find(function (file) {
        return !String(file.name || '').toLowerCase().endsWith('.pdf');
      });
      if (invalid) return deps.showToast('Only PDF invoices are supported: ' + invalid.name, 'error');
      const formData = new FormData();
      const orderNumber = form.querySelector('#invoice-pool-order')?.value?.trim() || '';
      if (orderNumber) formData.append('order_number', orderNumber);
      files.forEach(function (file) {
        formData.append('file', file);
      });
      invoiceUploadRunning = true;
      let uploadConfirmed = false;
      if (deps.setButtonLoading) deps.setButtonLoading(submit, true, files.length > 1 ? 'Uploading PDFs...' : 'Uploading...');
      if (resultBox) resultBox.innerHTML = '<div class="invoice-upload-outcome" role="status"><span class="spinner-inline" aria-hidden="true"></span> Uploading and checking invoices…</div>';
      try {
        // Parsing/Drive acceptance can exceed the ordinary 20-second read
        // timeout. Await the server outcome; aborting here does not undo saves.
        const response = await deps.portalApi.postForm('/invoice-pool/upload/', formData, deps.tg, csrfHeader(), {timeoutMs: 0});
        const data = response.data || {};
        if (response.ok && data.ok !== true) throw new Error('Upload response could not be confirmed.');
        if (!response.ok || data.ok === false) {
          const failures = Array.isArray(data.failures) ? data.failures : [];
          const failureHtml = failures.length
            ? '<ul class="mini-list">' + failures.map(function (item) {
                return '<li><strong>' + escapeHtml(item.filename || 'PDF') + ':</strong> ' + escapeHtml(item.error || 'Upload failed') + '</li>';
              }).join('') + '</ul>'
            : '';
          if (resultBox) resultBox.innerHTML = '<div class="batch-warning" style="margin-top:10px;">' + escapeHtml(data.error || 'Invoice upload failed.') + failureHtml + '</div>';
          deps.showToast(data.error || 'Invoice upload failed.', 'error');
          return;
        }
        uploadConfirmed = true;
        const duplicateFiles = Array.isArray(data.duplicate_files) ? data.duplicate_files : [];
        if (data.status === 'duplicate') {
          if (resultBox) resultBox.innerHTML = '<div class="invoice-upload-outcome" role="status"><strong>No new file was uploaded.</strong><p>The same PDF is already in this invoice group.</p><ul class="mini-list">' + duplicateFiles.map(function (item) {
            return '<li>' + escapeHtml(item.filename || 'PDF') + ' matches ' + escapeHtml(item.existing_filename || 'an earlier upload') + '.</li>';
          }).join('') + '</ul></div>';
          deps.showToast('This PDF is already uploaded. No duplicate was created.', 'warning');
          return;
        }
        if (fileInput) fileInput.value = '';
        const dropzone = document.getElementById('invoice-pool-dropzone');
        dropzone?.classList.remove('has-selection');
        dropzone?.classList.add('upload-complete');
        const title = document.getElementById('invoice-pool-file-title');
        const detail = document.getElementById('invoice-pool-file-detail');
        if (title) title.textContent = files.length > 1 ? files.length + ' invoice PDFs uploaded' : (files[0]?.name || 'Invoice PDF') + ' uploaded';
        if (detail) detail.textContent = 'Tap to select another invoice PDF';
        if (resultBox) {
          const uploaded = Number(data.total_uploaded || 0);
          const failed = Number(data.total_failed || 0);
          const matched = Number(data.auto_matched_count || 0);
          const review = Number(data.manual_review_count || data.unmatched_count || 0);
          const failures = Array.isArray(data.failures) ? data.failures : [];
          const duplicateRows = duplicateFiles;
          const reviewRows = Array.isArray(data.manual_review) ? data.manual_review : [];
          const matchedRows = Array.isArray(data.auto_matched) ? data.auto_matched : [];
          const receipt = data.receipt_batch || {};
          const list = function (items, value) {
            return items.length ? '<ul class="mini-list">' + items.map(function (item) { return '<li>' + escapeHtml(value(item)) + '</li>'; }).join('') + '</ul>' : '';
          };
          const receiptPayable = Array.isArray(receipt.items) ? receipt.items.filter(function (item) { return !item.allocated && (item.available_for_payment ?? (['matched', 'name_change'].includes(item.status) && item.farmer_id)); }) : [];
          const receiptHeld = Array.isArray(receipt.items) ? receipt.items.filter(function (item) { return !item.allocated && (!['matched', 'name_change'].includes(item.status) || !item.farmer_id); }) : [];
          const modeRows = receiptPayable.map(function (item) {
            const label = item.applicant_name || item.invoice_holder_name || item.invoice_no || 'Matched invoice';
            const note = item.status === 'name_change' ? (item.reason || 'Corrected invoice pending.') : 'Loan - Jawabu';
            return '<div class="invoice-receipt-mode"><span><strong>' + escapeHtml(label) + '</strong><small>' + escapeHtml(note) + '</small></span><button type="button" class="invoice-receipt-cash-toggle" data-invoice-receipt-cash="' + escapeHtml(item.farmer_id) + '" aria-pressed="false" aria-label="Switch ' + escapeHtml(label) + ' to Cash" title="Switch this invoice to Cash"><i data-lucide="landmark" aria-hidden="true"></i><span>Loan</span></button></div>';
          }).join('');
          resultBox.innerHTML = '<div class="invoice-upload-outcome" role="status">'
            + '<strong>Successfully uploaded ' + escapeHtml(uploaded) + ' invoice file' + (uploaded === 1 ? '' : 's') + '.</strong>'
            + '<div class="invoice-upload-counts"><span>' + escapeHtml(matched) + ' auto-matched</span><span>' + escapeHtml(review) + ' need manual review</span><span>' + escapeHtml(failed) + ' failed</span></div>'
            + (matchedRows.length ? '<h4>Auto-matched</h4>' + list(matchedRows, function (item) { return (item.filename || 'PDF') + ': Invoice ' + (item.invoice_no || '-') + ' — ' + (item.customer_name || 'Unknown customer'); }) : '')
            + (reviewRows.length ? '<h4>Manual review</h4>' + list(reviewRows, function (item) { return (item.filename || 'PDF') + ': Invoice ' + (item.invoice_no || '-') + ' — ' + (item.reason || 'Review required'); }) : '')
            + (failures.length ? '<h4>Failed files</h4>' + list(failures, function (item) { return (item.filename || 'PDF') + ': ' + (item.error || 'Upload failed'); }) : '')
            + (duplicateRows.length ? '<h4>Already uploaded</h4>' + list(duplicateRows, function (item) { return (item.filename || 'PDF') + ' matches ' + (item.existing_filename || 'an earlier upload') + '; no new Drive file or invoice was created.'; }) : '')
            + correctionActionsHtml(data.correction_suggestions || [])
            + (receipt.id ? '<div class="invoice-receipt-next"><strong>Invoice delivery recorded</strong><span>' + escapeHtml(receipt.total_count || 0) + ' invoice row(s) stay together for payment.</span>'
              + (receiptPayable.length ? '<div class="invoice-receipt-modes">' + modeRows + '</div>' : '')
              + (receipt.allocated_count ? '<span>' + escapeHtml(receipt.allocated_count) + ' already in payment</span>' : '')
              + (receipt.payment_batches || []).map(function (batch) { return '<a class="btn btn-secondary" href="/portal/s/payments/' + encodeURIComponent(batch.id) + '/">' + (batch.payment_number ? 'Payment #' + escapeHtml(batch.payment_number) : 'Open payment') + '</a>'; }).join('')
              + '<button type="button" class="btn btn-primary invoice-receipt-create-payment"' + (!receiptPayable.length ? ' disabled' : '') + (receipt.remaining_count === 0 ? ' hidden' : '') + '>Create payment batch</button>'
              + (receiptPayable.some(function (item) { return item.status === 'name_change'; }) ? '<span class="invoice-receipt-hint">An ID correction is still pending for this draft.</span>' : '')
              + (receiptHeld.length ? '<span class="badge badge-orange">' + escapeHtml(receiptHeld.length) + ' held for correction or review</span>' : '')
              + (!receiptPayable.length && receiptHeld.length ? '<span class="invoice-receipt-hint">Resolve a held invoice before it can be added to payment.</span>' : '')
              + '</div>' : '')
            + '</div>';
          resultBox.querySelector('.invoice-receipt-create-payment')?.addEventListener('click', function () { createPaymentFromReceipt(receipt, this, resultBox); });
          bindCorrectionActions(resultBox, data.correction_suggestions || [], async function (button) {
            button.disabled = true;
            button.textContent = 'Correction completed';
            const payment = resultBox.querySelector('.invoice-receipt-create-payment');
            if (payment) payment.disabled = false;
            if (!resultBox.querySelector('[data-confirm-correction]:not(:disabled)')) {
              resultBox.querySelectorAll('.invoice-receipt-hint').forEach(node => node.remove());
            }
            await load(1);
          });
          resultBox.querySelectorAll('.invoice-receipt-cash-toggle').forEach(function (toggle) {
            toggle.addEventListener('click', function () { toggleReceiptCash(toggle); });
          });
          window.lucide?.createIcons?.();
        }
        deps.showToast('Uploaded ' + (data.total_uploaded || 0) + ' invoice file(s): ' + (data.auto_matched_count || 0) + ' auto-matched, ' + (data.manual_review_count || data.unmatched_count || 0) + ' need review.', data.total_failed ? 'warning' : 'success');
        load(1);
      } catch (error) {
        const message = uploadConfirmed
          ? 'Upload confirmed. Refresh to see the results.'
          : 'Could not confirm the upload. Check Recent uploads before retrying.';
        if (resultBox) resultBox.innerHTML = '<div class="batch-warning" role="status" style="margin-top:10px;">' + message + '</div>';
        deps.showToast(message, 'warning');
        load(1);
      } finally {
        invoiceUploadRunning = false;
        if (deps.setButtonLoading) deps.setButtonLoading(submit, false);
      }
    });
  }

  function init(inputDeps) {
    deps = inputDeps || {};
    bindFilters();
    bindUpload();
    bindMatchOverlay();
    bindBulkActions();
    el('media-viewer-close')?.addEventListener('click', closeLetterPreview);
    el('media-viewer-overlay')?.addEventListener('click', function (event) {
      if (event.target === this) closeLetterPreview();
    });
    window.addEventListener('beforeunload', closeLetterPreview);
  }

  window.PortalMiniAppInvoices = {
    confirmAction: confirmInvoiceAction,
    init,
    load,
  };
})();
