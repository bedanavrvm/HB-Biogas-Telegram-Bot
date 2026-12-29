// portal.js - JBL Pipeline Portal Mini App

(() => {
  'use strict';
  // Init Telegram Web App
  const utils = window.MiniAppUtils || {};
  const portalHelpers = window.PortalMiniAppHelpers || {};
  const portalApi = window.PortalMiniAppApi || {};
  const portalQueues = window.PortalMiniAppQueues || {};
  const portalFarmerSheet = window.PortalMiniAppFarmerSheet || {};
  const portalFilters = window.PortalMiniAppFilters || {};
  const portalRequisitions = window.PortalMiniAppRequisitions || {};
  const portalInvoices = window.PortalMiniAppInvoices || {};
  const portalPayments = window.PortalMiniAppPayments || {};
  const portalHbActions = window.PortalMiniAppHbActions || {};
  const portalImports = window.PortalMiniAppImports || {};
  const portalFarmUp = window.PortalMiniAppFarmUp || {};
  const portalReports = window.PortalMiniAppReports || {};
  const tg = utils.initTelegram ? utils.initTelegram({ closingConfirmation: false }) : window.Telegram?.WebApp;
  if (tg && !utils.initTelegram) {
    tg.ready();
    tg.expand();
  }
  // State
  const portalUiContext = utils.createUiContext ? utils.createUiContext('portal') : null;
  const restoredPortalUi = portalUiContext?.read?.() || {};
  let state = {
    activePage: document.getElementById('portal-screen')?.dataset.screen || 'dashboard',
    counts: {},
    dashboard: null,
    queues: { jbl: [], my_visits: [], credit: [], final: [], requisition: [], deferred: [], all: [], batches: [] },
    pagination: {},
    pages: { jbl: 1, my_visits: 1, credit: 1, final: 1, requisition: 1, deferred: 1, all: 1, batches: 1 },
    search: '',
    searches: {},
    filtersByQueue: {},
    metaStatuses: [],
    metaDecisions: [],
    metaImabOptions: [],
    metaFinalDecisions: [],
    metaApprovalReasons: [],
    metaPipelineReasons: {},
    approvalDelegationGates: [],
    metaBranches: [],
    metaCounties: [],
    metaLocationCatalog: {},
    cartoBasemaps: { enabled: false, light_url: '', dark_url: '' },
    businessDate: '',
    jblVisitMediaMaxBytes: 20 * 1024 * 1024,
    jblVisitMediaMaxFiles: 6,
    jblVisitMediaMaxTotalBytes: 40 * 1024 * 1024,
    jblVisitDraftFields: [],
    voiceInput: { enabled: false, maxSeconds: 30, fields: [] },
    personalPreference: null,
    portalSettings: null,
    portalDelegationOptions: null,
    workspace: null,
    workspaceOrdering: 'queue_default',
    capabilities: new Set(),
    accessPolicyVersion: null,
    selectedFarmer: null,
    activeMode: null, // 'jbl_visit' | 'credit' | 'final_review' | 'requisition'
    filters: {
      county: '',
      branch: '',
    },
    selectedRequisitions: new Set(),
    selectedRequisitionRevisions: new Map(),
    requisitionPartner: 'HB',
    pendingRequisitionPayload: null
  };
  state.actor = { name: '', roles: [] };
  state.lastRefreshedAt = 0;
  let historyKind = 'orders';
  let historyLoadVersion = 0;
  let historyPartner = 'all';
  let lastShellScreen = null;
  const queueLoadVersions = new Map();
  const queueLoadsActive = new Map();
  const queueReadControllers = new Map();
  let metaReadPromise = null;
  let dashboardLoadVersion = 0;
  let dashboardLoading = false;
  let dashboardFetchPromise = null;
  let dashboardFetchedAt = 0;
  let caseHistoryLoadVersion = 0;
  let farmerSheetOpenVersion = 0;
  const CASE_HISTORY_WATCHDOG_MS = 22000;
  const NOTIFICATION_FOCUS_MS = 6500;
  let notificationQueueFocus = null;
  let notificationQueueFocusTimer = null;

  async function fetchDashboardPayload({ force = false, maxAgeMs = 15000 } = {}) {
    if (!force && state.dashboard && Date.now() - dashboardFetchedAt < maxAgeMs) {
      return { ok: true, status: 200, data: state.dashboard, requestId: '' };
    }
    if (dashboardFetchPromise) return dashboardFetchPromise;
    dashboardFetchPromise = apiFetch('/dashboard/');
    try {
      const result = await dashboardFetchPromise;
      if (result.ok) {
        state.dashboard = result.data || {};
        dashboardFetchedAt = Date.now();
      }
      return result;
    } finally {
      dashboardFetchPromise = null;
    }
  }

  function currentScreenRoot() {
    return document.getElementById('portal-screen');
  }

  function routeSignature(page, root = currentScreenRoot()) {
    return `${page}:${root?.dataset.caseFarmerId || ''}:${root?.dataset.reportView || ''}:${root?.dataset.reportId || ''}:${root?.dataset.reportStep || ''}:${root?.dataset.invoiceView || ''}:${root?.dataset.invoiceId || ''}:${root?.dataset.paymentBatchId || ''}`;
  }

  function isCurrentScreen(page) {
    const root = currentScreenRoot();
    return Boolean(root && state.activePage === page && root.dataset.screen === page);
  }

  function roleLabel(roles) {
    return (roles || []).map(role => String(role).replace(/_/g, ' ').toLowerCase().replace(/\b\w/g, letter => letter.toUpperCase())).join(', ');
  }

  function updatePortalContext() {
    const name = el('portal-actor-name');
    const role = el('portal-actor-role');
    const freshness = el('portal-freshness');
    const dot = document.querySelector('.portal-connection-dot');
    if (name) name.textContent = state.actor?.name || 'Portal staff';
    if (role) role.textContent = roleLabel(state.actor?.roles);
    if (dot) dot.classList.toggle('is-offline', navigator.onLine === false);
    if (!freshness) return;
    if (!state.lastRefreshedAt) {
      freshness.textContent = navigator.onLine === false ? 'Offline' : 'Loading current data';
      return;
    }
    const ageSeconds = Math.max(0, Math.floor((Date.now() - state.lastRefreshedAt) / 1000));
    const age = ageSeconds < 10 ? 'Updated now'
      : ageSeconds < 60 ? `Updated ${ageSeconds}s ago`
      : `Updated ${Math.floor(ageSeconds / 60)}m ago`;
    freshness.textContent = navigator.onLine === false ? `${age} · Offline` : age;
    freshness.classList.toggle('is-stale', ageSeconds >= 90);
  }

  function markPortalFresh(calculatedAt) {
    const parsed = Date.parse(String(calculatedAt || ''));
    state.lastRefreshedAt = Number.isFinite(parsed) ? parsed : Date.now();
    updatePortalContext();
  }

  function renderScreenLoadFailure(page, error) {
    if (!isCurrentScreen(page)) return;
    const root = currentScreenRoot();
    if (!root) return;
    const target = page === 'case_history'
      ? el('case-history-content')
      : root.querySelector('.page.active') || root;
    if (!target) return;
    target.innerHTML = '<section class="shell-error miniapp-feedback" data-tone="error" role="alert"><h2>Screen could not finish loading</h2><p>'
      + escapeHtml(error?.message || 'The Portal could not prepare this screen.')
      + '</p><button type="button" class="btn btn-secondary portal-screen-retry" data-page="'
      + escapeHtml(page) + '">Retry</button></section>';
  }

  function runScreenLoader(page) {
    try {
      return Promise.resolve(loadPage(page)).catch(error => {
        console.warn(`Portal ${page} load failed.`, error);
        renderScreenLoadFailure(page, error);
      });
    } catch (error) {
      console.warn(`Portal ${page} activation failed.`, error);
      renderScreenLoadFailure(page, error);
      return Promise.resolve();
    }
  }

  function beginQueueLoad(page) {
    const next = Number(queueLoadVersions.get(page) || 0) + 1;
    queueLoadVersions.set(page, next);
    return next;
  }

  function isCurrentQueueLoad(page, version) {
    return isCurrentScreen(page) && queueLoadVersions.get(page) === version;
  }

  function clearNotificationQueueFocus() {
    if (notificationQueueFocusTimer !== null) window.clearTimeout(notificationQueueFocusTimer);
    notificationQueueFocusTimer = null;
    document.querySelectorAll('.farmer-card.notification-focus').forEach(card => {
      card.classList.remove('notification-focus');
      if (card.dataset.notificationFocusTabindexAdded === 'true') {
        card.removeAttribute('tabindex');
        delete card.dataset.notificationFocusTabindexAdded;
      }
    });
    notificationQueueFocus = null;
  }

  function removeNotificationFocusParams() {
    const params = new URLSearchParams(window.location.search);
    if (!params.has('focus') && !params.has('attention')) return;
    params.delete('focus');
    params.delete('attention');
    const query = params.toString();
    window.history.replaceState(window.history.state, '', window.location.pathname + (query ? `?${query}` : '') + window.location.hash);
  }

  function hasActiveNotificationQueueFocus(qKey = '') {
    if (!notificationQueueFocus) return false;
    if (notificationQueueFocus.expiresAt && Date.now() >= notificationQueueFocus.expiresAt) {
      clearNotificationQueueFocus();
      return false;
    }
    return !qKey || notificationQueueFocus.qKey === qKey;
  }

  function unmountPreviousScreen(nextPage) {
    if (notificationQueueFocus && notificationQueueFocus.qKey !== nextPage) {
      clearNotificationQueueFocus();
    }
    // Chart.js owns canvas resources that must be released when the Reports
    // screen is actually left. Report editor steps are separate URLs, but are
    // still one live Reports workspace: tearing it down between Fields,
    // Filters, and Review invalidates its in-flight load token and can leave
    // the replacement route showing its static loader indefinitely.
    if (state.activePage === 'reports' && nextPage !== 'reports') {
      portalReports.unmount?.();
    }
  }

  function rememberPortalUi() {
    portalUiContext?.write?.({
      activePage: state.activePage,
    });
  }

  const PAGE_CAPABILITIES = {
    dashboard: 'portal.dashboard.view',
    performance: 'portal.performance.view',
    jbl: 'portal.jbl_queue.view',
    my_visits: 'portal.jbl_followup.view',
    fca: 'portal.fca.view',
    credit: 'portal.credit_queue.view',
    final: 'portal.final_review.view',
    requisition: 'portal.requisition.view',
    deferred: 'portal.deferred.view',
    all: 'portal.case.read',
    case_history: 'portal.case.read',
    batches: 'portal.batches.view',
    invoices: 'portal.invoice.view',
    payments: 'portal.payment.view',
    payment_approvals: 'portal.payment.review',
    history: 'portal.documents.view',
    imports: 'portal.imports.view',
    legacy: 'portal.legacy.manage',
    farmup: 'portal.farmup.view',
    reports: 'portal.reports.view',
    settings: null,
  };

  // Workspace shortcuts are deliberately dormant during the production Portal
  // rollout.  This client-side gate also protects an already-open, cached
  // Portal page after the template controls have been removed.  It is not an
  // authorization decision: the retained API remains server-side IT-gated.
  const PORTAL_WORKSPACE_UI_ENABLED = false;

  // Helpers
  function el(id) { return document.getElementById(id); }

  function hasCapability(capability) {
    return !capability || state.capabilities.has(capability);
  }

  function portalScreenUrl(page) {
    return document.querySelector(`.shell-nav-link[data-screen="${page}"]`)?.href || `/portal/s/${encodeURIComponent(page)}/`;
  }

  function navigateToUrl(url) {
    if (!url) return;
    const destination = new URL(url, window.location.origin);
    const current = new URL(window.location.href);
    if (destination.pathname === current.pathname && destination.search === current.search) {
      return;
    }
    if (window.PortalCaseNavigation?.canOpen?.(destination.href)) {
      return window.PortalCaseNavigation.open(destination.href);
    }
    if (window.MiniAppUtils?.canNavigatePage?.(destination.href) === false) return;
    window.PortalCaseNavigation?.release?.();
    window.location.assign(destination.href);
  }

  function navigateTo(page) {
    if (!hasCapability(PAGE_CAPABILITIES[page])) {
      showToast('This Portal screen is not available to your role.', 'error');
      return;
    }
    navigateToUrl(portalScreenUrl(page));
  }

  // The workspace feature can only return through an approved rollout.  Keep
  // its existing server-side capability check so re-enabling the UI never
  // broadens access by accident.
  function canManagePortalWorkspace() {
    return PORTAL_WORKSPACE_UI_ENABLED && hasCapability('portal.workspace.manage');
  }

  function applyWorkspaceVisibility() {
    const allowed = canManagePortalWorkspace();
    document.querySelectorAll('[data-portal-workspace]').forEach(node => {
      node.hidden = !allowed;
    });
    if (!allowed) state.workspace = null;
  }

  function applyCapabilityVisibility() {
    document.querySelectorAll('[data-required-capability]').forEach(node => {
      node.hidden = !hasCapability(node.dataset.requiredCapability);
    });
  }

  function firstPermittedPage() {
    return Object.keys(PAGE_CAPABILITIES).find(page => hasCapability(PAGE_CAPABILITIES[page])) || '';
  }

  function apiBase() { return portalApi.apiBase ? portalApi.apiBase() : '/api/portal'; }

  function initDataHeader() {
    if (portalApi.initDataHeader) return portalApi.initDataHeader(tg);
    const raw = tg?.initData || '';
    return utils.initDataHeader ? utils.initDataHeader(raw) : (raw ? { 'X-Telegram-Init-Data': raw } : {});
  }

  function configureHtmx() {
    if (!window.htmx) return;
    // Portal API calls already have a bounded timeout. Route swaps use htmx
    // directly, so give them the same protection rather than leaving a
    // phone user on a permanent loading screen when a WebView request stalls.
    window.htmx.config.timeout = 20000;
    document.body.addEventListener('htmx:configRequest', event => {
      const raw = tg?.initData || '';
      if (raw) event.detail.headers['X-Telegram-Init-Data'] = raw;
    });
    document.body.addEventListener('htmx:afterSwap', event => {
      const qKey = queueKeyForList(event.detail.target?.id);
      if (qKey) {
        if (qKey === 'batches') hydrateHtmxBatchCards(event.detail.target);
        else hydrateHtmxFarmerCards(event.detail.target);
        const page = new URL(event.detail.xhr.responseURL).searchParams.get('page');
        state.pages[qKey] = parseInt(page || '1', 10) || 1;
        if (window.lucide) window.lucide.createIcons();
      }
    });
  }

  const fallbackAmbiguousWriteKeys = new Map();

  function fallbackWriteFingerprint(path, method, body) {
    const source = `${method}:${path}:${String(body || '')}`;
    let hash = 2166136261;
    for (let index = 0; index < source.length; index += 1) {
      hash ^= source.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    return `${method}:${path}:${(hash >>> 0).toString(16)}`;
  }

  async function apiFetch(path, opts = {}) {
    if (portalApi.apiFetch) return portalApi.apiFetch(path, opts, tg);
    const headers = { 'Content-Type': 'application/json', 'X-MiniApp-Message-Contract': '2', ...initDataHeader(), ...(opts.headers || {}) };
    const requestOptions = { ...opts, headers };
    const method = String(requestOptions.method || 'GET').toUpperCase();
    const isWrite = ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method);
    let fingerprint = '';
    let body = null;
    if (isWrite && typeof requestOptions.body === 'string') {
      try { body = JSON.parse(requestOptions.body); } catch (_) { /* Header identity still applies. */ }
    }
    if (isWrite) {
      fingerprint = fallbackWriteFingerprint(path, method, requestOptions.body || '');
      const key = body?.client_request_id
        || headers['Idempotency-Key']
        || headers['X-Request-ID']
        || fallbackAmbiguousWriteKeys.get(fingerprint)
        || utils.createRequestId?.('portal')
        || `portal-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      fallbackAmbiguousWriteKeys.set(fingerprint, key);
      headers['Idempotency-Key'] = key;
      headers['X-Request-ID'] = key;
      if (body && typeof body === 'object' && !Array.isArray(body) && !body.client_request_id) {
        body.client_request_id = key;
        requestOptions.body = JSON.stringify(body);
      }
    }
    if (!requestOptions.method || String(requestOptions.method).toUpperCase() === 'GET') {
      requestOptions.cache = 'no-store';
    }
    try {
      const operation = () => fetch(apiBase() + path, requestOptions);
      const res = await (isWrite && utils.singleFlight
        ? utils.singleFlight(headers['Idempotency-Key'], operation)
        : operation());
      if (fingerprint && res.status > 0 && res.status < 500) {
        fallbackAmbiguousWriteKeys.delete(fingerprint);
      }
      const raw = await res.json().catch(() => ({}));
      const data = utils.normalizeResponsePayload ? utils.normalizeResponsePayload(res, raw) : raw;
      return { ok: res.ok, status: res.status, data };
    } catch (_) {
      return {
        ok: false,
        status: 0,
        data: { ok: false, error: navigator.onLine === false ? 'You appear to be offline. Reconnect, then try again.' : 'Could not reach the Portal. Check your connection and try again.' },
      };
    }
  }

  let _toastTimer = null;
  function showToast(msg, type = '') {
    if (window.MiniAppRuntime?.showToast) {
      window.MiniAppRuntime.showToast(msg, { tone: ['success', 'error', 'warning', 'info'].includes(type) ? type : 'info' });
      return;
    }
    const t = el('toast');
    if (utils.showToast) {
      utils.showToast(t, msg, {
        className: 'toast show' + (type ? ' ' + type + '-toast' : ''),
        resetClassName: 'toast',
        timeout: 3000,
      });
      return;
    }
    t.textContent = msg;
    t.className = 'toast show' + (type ? ' ' + type + '-toast' : '');
    clearTimeout(_toastTimer);
    _toastTimer = setTimeout(() => { t.classList.remove('show'); }, 3000);
  }

  function updateConnectionBanner() {
    const banner = el('portal-offline-banner');
    const offline = navigator.onLine === false;
    if (banner) banner.style.display = offline ? 'block' : 'none';
    const dot = document.querySelector('.portal-connection-dot');
    if (dot) dot.classList.toggle('is-offline', offline);
    const label = document.querySelector('.portal-connection-label');
    if (label) label.textContent = offline ? 'Offline' : 'Active';
  }

  window.addEventListener('online', () => {
    updateConnectionBanner();
    showToast('Back online.', 'success');
  });
  window.addEventListener('offline', () => {
    updateConnectionBanner();
    showToast('Offline. Loaded data remains visible, but updates need a connection.', 'error');
  });

  function escapeHtml(value) {
    if (utils.escapeHtml) return utils.escapeHtml(value);
    return String(value ?? '').replace(/[&<>"']/g, ch => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;'
    }[ch]));
  }

  function setButtonLoading(button, loading, label) {
    if (utils.setButtonLoading) {
      utils.setButtonLoading(button, loading, label);
      return;
    }
    if (!button) return;
    if (loading) {
      if (!button.dataset.originalHtml) button.dataset.originalHtml = button.innerHTML;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.innerHTML = '<span class="spinner-inline" aria-hidden="true"></span><span>' + escapeHtml(label || 'Working') + '</span>';
    } else {
      button.disabled = false;
      button.removeAttribute('aria-busy');
      if (button.dataset.originalHtml) {
        button.innerHTML = button.dataset.originalHtml;
        delete button.dataset.originalHtml;
      }
    }
  }

  function fmt(v) { return portalHelpers.fmt ? portalHelpers.fmt(v) : (v || '-'); }
  function locationText(farmer) {
    if (portalHelpers.locationText) return portalHelpers.locationText(farmer);
    return [farmer?.county, farmer?.sub_county, farmer?.village]
      .map(value => String(value || '').trim()).filter(Boolean).join(' | ') || '-';
  }
  function fmtDate(v) {
    if (portalHelpers.fmtDateTime) return portalHelpers.fmtDateTime(v);
    if (!v) return '-';
    let d;
    if (/^\d{4}-\d{2}-\d{2}$/.test(String(v))) {
      const [year, month, day] = String(v).split('-').map(Number);
      d = new Date(year, month - 1, day);
    } else {
      d = new Date(v);
    }
    if (isNaN(d.getTime())) return String(v);
    const day = String(d.getDate()).padStart(2, '0');
    const month = String(d.getMonth() + 1).padStart(2, '0');
    const year = String(d.getFullYear());
    return `${day}/${month}/${year}`;
  }

  function fmtDateTime(v) {
    if (!v) return '-';
    if (portalHelpers.fmtDateTime) return portalHelpers.fmtDateTime(v);
    if (utils.formatDateTime) return utils.formatDateTime(v);
    const text = String(v);
    const match = text.match(/(?:T|\s)(\d{1,2}):(\d{2})/);
    return `${fmtDate(v)}${match ? ` ${String(match[1]).padStart(2, '0')}:${match[2]}` : ''}`;
  }

  function stageBadge(farmer) {
    if (portalHelpers.stageBadge) return portalHelpers.stageBadge(farmer);
    const stage = farmer.pipeline_stage || 1;
    const labels = ['-', 'Awaiting JBL', 'JBL Visited', 'Credit Set', 'Ordered', '', '', 'Invoiced'];
    const styles = ['', 'badge-grey', 'badge-blue', 'badge-orange', 'badge-green', '', '', 'badge-green'];
    return `<span class="badge ${styles[stage] || ''}">${labels[stage] || 'Stage ' + stage}</span>`;
  }

  function creditBadge(farmer) {
    if (portalHelpers.creditBadge) return portalHelpers.creditBadge(farmer);
    const decision = farmer.credit_decision_label || farmer.credit_decision;
    if (!decision) return '';
    const map = { Approved: 'badge-green', Rejected: 'badge-red', Deferred: 'badge-orange', Pending: 'badge-grey', 'Exemption Approved': 'badge-green' };
    return `<span class="badge ${map[decision] || 'badge-grey'}">${escapeHtml(decision)}</span>`;
  }

  function finalDecisionBadge(farmer) {
    if (portalHelpers.finalDecisionBadge) return portalHelpers.finalDecisionBadge(farmer);
    if (!farmer.final_decision) return '';
    const map = { Approved: 'badge-green', Rejected: 'badge-red', Deferred: 'badge-orange', 'Under Review': 'badge-blue' };
    return `<span class="badge ${map[farmer.final_decision] || 'badge-grey'}">Final: ${farmer.final_decision}</span>`;
  }

  function jblBadge(farmer) {
    if (portalHelpers.jblBadge) return portalHelpers.jblBadge(farmer);
    if (!farmer.jbl_visit_status) return '';
    const cls = farmer.jbl_visit_status.startsWith('Approved') ? 'badge-green'
      : farmer.jbl_visit_status === 'Visited, Awaiting Credit Analysis' ? 'badge-blue'
      : farmer.jbl_visit_status.includes('Reject') || farmer.jbl_visit_status.includes('Cancel') ? 'badge-red'
      : 'badge-orange';
    return `<span class="badge ${cls}">${farmer.jbl_visit_status}</span>`;
  }
  // Legacy in-page tabs can still exist in cached markup, but top-level
  // navigation must use the canonical Portal route rather than toggling a
  // hidden sibling screen in place.
  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      navigateTo(btn.dataset.page);
    });
  });

  function switchPage(page) {
    unmountPreviousScreen(page);
    state.activePage = page;
    rememberPortalUi();
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.page === page));
    document.querySelectorAll('.shell-nav-link').forEach(link => {
      const screens = String(link.dataset.screens || link.dataset.screen || '').split(/\s+/).filter(Boolean);
      link.classList.toggle('active', screens.includes(page));
    });

    // Inspection is not abandonment of the batch. Successful finalization or
    // loss of write access owns selection cleanup.
    updateBatchPanel();

    const pageElement = document.getElementById('page-' + page);
    if (pageElement) {
      pageElement.style.display = 'block';
      pageElement.classList.add('active');
    }
    portalFilters.setupQueueTools?.(page);
    return Boolean(pageElement);
  }
  // Dashboard
  async function loadDashboard(options = {}) {
    const loading = el('dash-loading');
    if (!loading || !isCurrentScreen('dashboard')) return;
    if (options.skipIfBusy && dashboardLoading) return;
    dashboardLoading = true;
    const refreshButton = el('dashboard-refresh');
    if (refreshButton) {
      refreshButton.disabled = true;
      refreshButton.setAttribute('aria-busy', 'true');
      refreshButton.classList.add('is-loading');
    }
    const hasLoadedHome = Boolean(state.dashboard?.calculated_at);
    loading.innerHTML = '<span class="dashboard-loading-copy"><span class="spinner-inline" aria-hidden="true"></span> Loading your work…</span>'
      + (hasLoadedHome ? '' : '<div class="dashboard-skeletons" aria-hidden="true"><span></span><span></span><span></span></div>');
    loading.style.display = 'block';
    loading.setAttribute('aria-busy', 'true');
    ['portal-home-health', 'portal-home-actions', 'portal-home-caught-up',
      'portal-home-queues', 'portal-home-shortcuts', 'portal-home-overview'].forEach(id => {
      if (!hasLoadedHome && el(id)) el(id).hidden = true;
    });
    if (el('dash-counts')) el('dash-counts').style.display = 'none';
    if (el('dashboard-overview')) el('dashboard-overview').hidden = true;
    const loadVersion = ++dashboardLoadVersion;
    const { ok, status, data, requestId } = await fetchDashboardPayload({ force: Boolean(options.force) });
    dashboardLoading = false;
    if (!isCurrentScreen('dashboard') || loadVersion !== dashboardLoadVersion) return;
    if (refreshButton) {
      refreshButton.disabled = false;
      refreshButton.removeAttribute('aria-busy');
      refreshButton.classList.remove('is-loading');
    }
    if (!ok) {
      const message = data?.error || data?.message || 'The dashboard request failed.';
      const guidance = status === 403
        ? 'Ask an administrator to add your Telegram account to Users and grant Jawabu Portal access, then refresh.'
        : 'Check your connection and try again.';
      loading.innerHTML = '<strong>Dashboard unavailable</strong><span>'
        + escapeHtml(message) + '</span><span>' + escapeHtml(guidance) + '</span>';
      const supportReference = data?.support_reference || utils.displaySupportReference?.(requestId) || '';
      if (supportReference) loading.insertAdjacentHTML('beforeend', '<span class="error-reference">Reference: ' + escapeHtml(supportReference) + '</span>');
      loading.insertAdjacentHTML('beforeend', '<button type="button" class="btn btn-secondary portal-dashboard-retry">Retry</button>');
      loading.setAttribute('aria-busy', 'false');
      loading.style.display = 'block';
      return;
    }
    loading.setAttribute('aria-busy', 'false');
    loading.style.display = 'none';
    state.counts = data.counts || {};
    state.dashboard = data || {};
    markPortalFresh(data.calculated_at);
    renderPortalHome();
    renderPortalNotifications(data);
    if (canManagePortalWorkspace()) {
      try { await loadPortalWorkspace({ includeSummary: true }); } catch (_) { /* Workspace shortcuts are non-critical to queue work. */ }
    }
  }

  function renderPortalHome() {
    const dashboard = state.dashboard || {};
    const home = dashboard.home || {};
    if (el('dashboard-scope')) el('dashboard-scope').textContent = dashboard.scope?.label || 'Your authorized work';
    if (el('dashboard-as-of')) el('dashboard-as-of').textContent = dashboard.as_of ? `Updated ${fmtDateTime(dashboard.as_of)}` : 'Current data';
    const actions = home.actions || [];
    const health = home.system_health || [];
    const queues = home.queues || [];
    const shortcuts = home.shortcuts || [];
    const setSection = (sectionId, listId, items, render) => {
      const section = el(sectionId);
      const list = el(listId);
      if (!section || !list) return;
      section.hidden = !items.length;
      list.innerHTML = items.map(render).join('');
    };
    const homeRow = item => `<a class="portal-home-row dashboard-route-link ${item.severity === 'urgent' ? 'urgent' : ''}" href="${escapeHtml(item.url || '#')}"><span><strong>${escapeHtml(item.label || 'Case')}</strong><small>${escapeHtml(item.detail || '')}</small>${[item.context, item.workflow && item.workflow !== 'Portal' ? item.workflow : ''].filter(Boolean).length ? `<small>${escapeHtml([item.context, item.workflow && item.workflow !== 'Portal' ? item.workflow : ''].filter(Boolean).join(' · '))}</small>` : ''}</span><i data-lucide="chevron-right" aria-hidden="true"></i></a>`;
    setSection('portal-home-actions', 'portal-home-actions-list', actions, homeRow);
    setSection('portal-home-health', 'portal-home-health-list', health, item => {
      const retry = item.action?.type === 'publication_retry' && Array.isArray(item.action.operation_ids) && item.action.operation_ids.length;
      if (retry) return `<article class="portal-home-row"><span><strong>${escapeHtml(item.label || 'Google Sheet update')}</strong><small>${escapeHtml(item.detail || '')}</small></span><button type="button" class="btn btn-secondary" data-publication-retry data-publication-operation-ids="${escapeHtml(JSON.stringify(item.action.operation_ids))}">${escapeHtml(item.action.label || 'Retry update')}</button></article>`;
      if (item.action?.type === 'publication_wake') return `<article class="portal-home-row"><span><strong>${escapeHtml(item.label || 'Google Sheet update')}</strong><small>${escapeHtml(item.detail || '')}</small></span><button type="button" class="btn btn-secondary" data-publication-wake>${escapeHtml(item.action.label || 'Resume updates')}</button></article>`;
      return homeRow(item);
    });
    setSection('portal-home-queues', 'portal-home-queues-list', queues, item => `<a class="portal-home-row dashboard-route-link" href="${escapeHtml(item.url)}"><span><strong>${escapeHtml(item.label)}</strong><small>${item.workflow && item.workflow !== 'Portal' ? `${escapeHtml(item.workflow)} · ` : ''}${escapeHtml(item.count)} awaiting action</small></span><i data-lucide="chevron-right" aria-hidden="true"></i></a>`);
    setSection('portal-home-shortcuts', 'portal-home-shortcuts-list', shortcuts, item => `<a class="portal-home-row dashboard-route-link" href="${escapeHtml(item.url)}"><span><strong>${escapeHtml(item.label)}</strong>${item.workflow && item.workflow !== 'Portal' ? `<small>${escapeHtml(item.workflow)} workspace</small>` : ''}</span><i data-lucide="chevron-right" aria-hidden="true"></i></a>`);
    const oversight = home.oversight ? (dashboard.pipeline_distribution || []).filter(item => item.count) : [];
    setSection('portal-home-overview', 'portal-home-overview-list', oversight, item => `<div class="portal-home-row"><span><strong>${escapeHtml(item.label)}</strong><small>Visible in your scope</small></span><b>${escapeHtml(item.count)}</b></div>`);
    const caughtUp = el('portal-home-caught-up');
    if (caughtUp) caughtUp.hidden = Boolean(actions.length || health.length);
    const next = el('portal-home-next');
    if (next) next.href = home.next_url || '/portal/s/settings/';
    if (window.lucide) window.lucide.createIcons();
  }

  function renderDashboard() {
    const c = state.counts;
    if (el('cnt-jbl')) el('cnt-jbl').textContent = c.jbl_queue ?? '-';
    if (el('cnt-credit')) el('cnt-credit').textContent = c.credit_queue ?? '-';
    if (el('cnt-final')) el('cnt-final').textContent = c.final_review_queue ?? '-';
    if (el('cnt-requisition')) el('cnt-requisition').textContent = c.requisition_queue ?? '-';
    if (el('cnt-hb-actions')) el('cnt-hb-actions').textContent = c.hb_actions ?? '-';
    if (el('cnt-deferred')) el('cnt-deferred').textContent = c.deferred ?? '-';
    if (el('cnt-total')) el('cnt-total').textContent = c.total ?? '-';
    // Update tab badges
    setBadge('tab-badge-jbl', c.jbl_queue);
    setBadge('tab-badge-credit', c.credit_queue);
    setBadge('tab-badge-final', c.final_review_queue);
    setBadge('tab-badge-req', c.requisition_queue);
    if (el('dash-counts')) el('dash-counts').style.display = 'none';
    const dashboard = state.dashboard || {};
    const overview = dashboard.overview || {
      total_active: c.total || 0,
      in_progress: (c.jbl_queue || 0) + (c.credit_queue || 0) + (c.final_review_queue || 0),
      attention: (dashboard.attention || []).reduce((sum, item) => sum + Number(item.count || 0), 0),
      ready_for_order: c.requisition_queue || 0,
    };
    if (el('dashboard-scope')) el('dashboard-scope').textContent = dashboard.scope?.label || 'Work available to you';
    if (el('dashboard-as-of')) el('dashboard-as-of').textContent = dashboard.as_of ? `Updated ${fmtDateTime(dashboard.as_of)}` : 'Current data';
    const overviewTarget = el('dashboard-overview');
    if (overviewTarget) {
      overviewTarget.hidden = false;
      overviewTarget.innerHTML = [
        ['Active', overview.total_active], ['In progress', overview.in_progress],
        ['Attention', overview.attention], ['Ready for order', overview.ready_for_order],
      ].map(([label, value]) => `<div><strong>${escapeHtml(value ?? 0)}</strong><span>${escapeHtml(label)}</span></div>`).join('');
    }
    const attention = dashboard.attention || [];
    const attentionSection = el('dashboard-attention');
    const attentionList = el('dashboard-attention-list');
    if (attentionSection && attentionList) {
      attentionSection.hidden = !attention.length;
      attentionList.innerHTML = attention.map(item => {
        const retry = item.action?.type === 'publication_retry'
          && Array.isArray(item.action.operation_ids) && item.action.operation_ids.length;
        if (retry) {
          return `<article class="dashboard-action-card ${item.severity === 'urgent' ? 'urgent' : ''}"><span><strong>${escapeHtml(item.label || 'Google Sheet update')}</strong><span>${escapeHtml(item.detail || item.severity || 'Review needed')}</span></span><div class="dashboard-action-controls"><b>${escapeHtml(item.count || 0)}</b><button type="button" class="btn btn-secondary" data-publication-retry data-publication-operation-ids="${escapeHtml(JSON.stringify(item.action.operation_ids))}">${escapeHtml(item.action.label || 'Retry update')}</button></div></article>`;
        }
        if (item.action?.type === 'publication_wake') return `<article class="dashboard-action-card ${item.severity === 'urgent' ? 'urgent' : ''}"><span><strong>${escapeHtml(item.label || 'Google Sheet update')}</strong><span>${escapeHtml(item.detail || '')}</span></span><div class="dashboard-action-controls"><b>${escapeHtml(item.count || 0)}</b><button type="button" class="btn btn-secondary" data-publication-wake>${escapeHtml(item.action.label || 'Resume updates')}</button></div></article>`;
        return `<a class="dashboard-action-card dashboard-route-link ${item.severity === 'urgent' ? 'urgent' : ''}" href="${escapeHtml(item.url || '#')}"><span><strong>${escapeHtml(item.label || 'Needs attention')}</strong><span>${escapeHtml(item.detail || item.severity || 'review')}</span></span><b>${escapeHtml(item.count || 0)}</b></a>`;
      }).join('');
    }
    const activity = dashboard.business_metrics || [];
    const activitySection = el('dashboard-activity');
    if (activitySection) {
      activitySection.hidden = false;
      activitySection.classList.toggle('is-empty', !activity.length);
    }
    if (el('dashboard-activity-list')) {
      el('dashboard-activity-list').innerHTML = activity.length
        ? activity.map(item => `<div class="dashboard-business-metric"><span>${escapeHtml(item.label)}</span><strong>${escapeHtml(item.today)}</strong><small>today</small><b>${escapeHtml(item.last_7_days)}</b><small>7 days</small></div>`).join('')
        : '<div class="empty-state compact"><div class="es-sub">No completed pipeline work in the last 7 days.</div></div>';
    }
    const distribution = dashboard.pipeline_distribution || [];
    if (el('dashboard-pipeline')) {
      const pipeline = dashboard.pipeline || distribution;
      el('dashboard-pipeline').innerHTML = pipeline.length
        ? pipeline.map((item, index) => `<a class="dashboard-pipeline-stage dashboard-route-link" href="${escapeHtml(item.url || '#')}" style="--pipeline-fill:${Math.max(0, Math.min(100, Number(item.percent || 0)))}%"><span class="dashboard-stage-index">${index + 1}</span><span><strong>${escapeHtml(item.label)}</strong><small>${escapeHtml(item.count)} case${Number(item.count) === 1 ? '' : 's'}</small></span>${item.urgent_count ? `<b title="Urgent">${escapeHtml(item.urgent_count)}</b>` : ''}<i data-lucide="chevron-right" aria-hidden="true"></i></a>`).join('')
        : '<div class="empty-state"><div class="es-sub">No actionable queues for this role.</div></div>';
    }
    if (el('dashboard-pipeline-distribution')) {
      el('dashboard-pipeline-distribution').innerHTML = distribution.length
        ? distribution.map(item => `<div class="dashboard-metric-row"><span>${escapeHtml(item.label)}</span><strong>${escapeHtml(item.count)}</strong></div>`).join('')
        : '<div class="empty-state"><div class="es-sub">No actionable queues for this role.</div></div>';
    }
    const recent = dashboard.recent_cases || [];
    const recentSection = el('dashboard-recent');
    const recentList = el('dashboard-recent-list');
    if (recentSection && recentList) {
      recentSection.hidden = !recent.length;
      recentList.innerHTML = recent.slice(0, 5).map(item => `<a class="dashboard-case-row dashboard-route-link" href="${escapeHtml(item.url)}"><span><strong>${escapeHtml(item.customer_name || 'Unnamed customer')}</strong><small>${escapeHtml([item.branch, item.stage].filter(Boolean).join(' · '))}</small></span><span class="dashboard-case-reason">${escapeHtml(item.reason || 'Recently updated')}</span><i data-lucide="chevron-right" aria-hidden="true"></i></a>`).join('');
    }
    if (window.lucide) {
      window.lucide.createIcons();
    }
  }

  function setBadge(id, count) {
    const badge = el(id);
    if (!badge) return;
    if (count && count > 0) {
      badge.textContent = count > 99 ? '99+' : count;
      badge.style.display = 'inline-flex';
    } else {
      badge.style.display = 'none';
    }
  }

  // Keep dashboard routes delegated so cards added during a refresh work.
  document.addEventListener('click', event => {
    const card = event.target.closest('.count-card[data-page], .dashboard-total[data-page]');
    if (!card) return;
    event.preventDefault();
    navigateTo(card.dataset.page);
  });
  document.addEventListener('click', event => {
    const refresh = event.target.closest('#dashboard-refresh');
    if (refresh) {
      event.preventDefault();
      loadDashboard({ force: true });
      return;
    }
    if (event.target.closest('.portal-dashboard-retry')) {
      event.preventDefault();
      loadDashboard({ force: true });
      return;
    }
    const routeLink = event.target.closest('.dashboard-route-link');
    if (!routeLink) return;
    event.preventDefault();
    navigateToUrl(routeLink.href);
  });
  document.addEventListener('click', event => {
    if (!event.target.closest('[data-publication-wake]')) return;
    event.preventDefault();
    portalApi.wakePublicationPump?.();
    showToast('Google Sheet updates will continue in the background.', 'success');
  });
  document.addEventListener('click', async event => {
    const button = event.target.closest('[data-publication-retry]');
    if (!button || button.disabled) return;
    event.preventDefault();
    let operationIds = [];
    try { operationIds = JSON.parse(button.dataset.publicationOperationIds || '[]'); } catch (_) { operationIds = []; }
    if (!operationIds.length) {
      showToast('No Google Sheet update is available to retry.', 'error');
      return;
    }
    button.disabled = true;
    const originalLabel = button.textContent;
    if (!await window.MiniAppRecovery.confirm('Retry sync', 'Retry the selected Sheet update? No case or approval will be submitted again.')) {
      button.disabled = false;
      return;
    }
    button.textContent = 'Queuing…';
    let failedMessage = '';
    let needsAttention = false;
    try { for (const operationId of operationIds) {
      const result = await portalApi.postJson('/publication/attempt/', {
        operation_id: String(operationId), manual_retry: true,
      }, tg);
      if (!result.ok || !result.data?.ok) {
        failedMessage = result.data?.error || 'The Sheet retry could not be queued.';
        break;
      }
      needsAttention = needsAttention || Boolean(result.data?.needs_attention);
    } } catch (error) { failedMessage = error.message || 'The retry could not be checked. Open App status before trying again.'; }
    finally { button.disabled = false; button.textContent = originalLabel; }
    if (failedMessage) showToast(`Google Sheet update was not retried: ${failedMessage}`, 'error');
    else if (needsAttention) showToast('Google Sheet update still needs attention. Review the related case before retrying.', 'warning');
    else showToast('Google Sheet update retry queued.', 'success');
    await loadDashboard({ force: true });
    loadPortalNotifications();
  });
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-credit-ownership]');
    if (!button) return;
    state.filtersByQueue.credit ||= {};
    state.filtersByQueue.credit.ownership = button.dataset.creditOwnership;
    portalFilters.rememberPage?.('credit');
    loadQueue('credit', 1);
  });
  document.addEventListener('click', async event => {
    const button = event.target.closest('[data-queue-refresh]');
    if (!button) return;
    event.preventDefault();
    const queueKey = button.dataset.queueRefresh;
    if (!queueConfig[queueKey] || button.disabled) return;
    button.disabled = true;
    button.setAttribute('aria-busy', 'true');
    button.classList.add('is-loading');
    try {
      await loadQueue(queueKey, state.pages[queueKey] || 1);
    } finally {
      button.disabled = false;
      button.removeAttribute('aria-busy');
      button.classList.remove('is-loading');
    }
  });
  // Generic queue loader
  const queueConfig = portalQueues.config ? portalQueues.config() : {
    jbl: { endpoint: '/jbl-queue/', fragmentEndpoint: '/queues/jbl/fragment/', listId: 'jbl-list', pageKey: 'jbl', mode: 'jbl_visit', emptyTitle: 'JBL visit queue is clear', emptySub: 'No farmer is waiting for a JBL visit.' },
    credit: { endpoint: '/credit-queue/', fragmentEndpoint: '/queues/credit/fragment/', listId: 'credit-list', pageKey: 'credit', mode: 'credit', emptyTitle: 'Credit queue is clear', emptySub: 'No farmer is waiting for credit analysis.' },
    final: { endpoint: '/final-review-queue/', fragmentEndpoint: '/queues/final/fragment/', listId: 'final-list', pageKey: 'final', mode: 'final_review', emptyTitle: 'Order approval queue is clear', emptySub: 'No client is waiting for an order approval decision.' },
    requisition: { endpoint: '/requisition-queue/', fragmentEndpoint: '/queues/requisition/fragment/', listId: 'req-list', pageKey: 'requisition', mode: 'requisition', emptyTitle: 'No orders to assign', emptySub: 'Approved cases awaiting an order number will appear here.' },
    deferred: { endpoint: '/deferred/', fragmentEndpoint: '/queues/deferred/fragment/', listId: 'deferred-list', pageKey: 'deferred', mode: null, emptyTitle: 'No deferred cases', emptySub: 'No farmers are deferred or flagged.' },
    all: { endpoint: '/farmers/', fragmentEndpoint: '/queues/all/fragment/', listId: 'all-list', pageKey: 'all', mode: null, emptyTitle: 'No farmers found', emptySub: 'Try a different search term.' },
    batches: { endpoint: '/requisition-batches/', fragmentEndpoint: '/requisition-batches/fragment/', listId: 'batches-list', pageKey: 'batches', mode: null, emptyTitle: 'No batches found', emptySub: 'No requisition batches have been generated yet.' },
  };

  function queueKeyForList(listId) {
    if (portalQueues.queueKeyForList) return portalQueues.queueKeyForList(listId);
    if (!listId) return null;
    const entry = Object.entries(queueConfig).find(([, cfg]) => cfg.listId === listId && cfg.fragmentEndpoint);
    return entry ? entry[0] : null;
  }

  function queueFailureMarkup(qKey, message, requestId) {
    const supportReference = utils.displaySupportReference?.(requestId) || '';
    return `<div class="empty-state queue-empty-state queue-error miniapp-feedback" data-tone="error" role="alert"><div class="es-icon">!</div><div class="es-title">Queue unavailable</div><div class="es-sub">${escapeHtml(message || 'The queue could not be loaded.')}</div><button type="button" class="btn btn-secondary queue-retry" data-queue="${escapeHtml(qKey)}">Try Again</button>${supportReference ? `<div class="es-sub error-reference">Reference: ${escapeHtml(supportReference)}</div>` : ''}</div>`;
  }

  let notificationInbox = null;
  function portalNotificationInbox() {
    if (notificationInbox) return notificationInbox;
    notificationInbox = window.MiniAppComponents.createPagedInbox({
      root: el('portal-notification-panel'), badge: el('portal-notification-count'),
      loadPage: async page => {
        const result = Number(page) === 1 && (state.activePage === 'dashboard' || dashboardFetchPromise)
          ? await fetchDashboardPayload()
          : await apiFetch(`/dashboard/?notification_page=${page}&notifications_only=1`);
        if (!result.ok) throw new Error(result.data?.message || 'Notifications could not be loaded. Try again.');
        return result.data;
      },
      onError: error => showToast(error.message, 'error'),
      renderItems: (list, rows) => {
        list.innerHTML = rows.length
          ? rows.map(item => {
            const copy = `<span><strong>${escapeHtml(item.label || 'Needs attention')}</strong><small>${escapeHtml([item.detail, item.context].filter(Boolean).join(' · '))}</small></span>`;
            if (item.action?.type === 'publication_retry') return `<article class="portal-notification-row">${copy}<button type="button" class="btn btn-secondary" data-publication-retry data-publication-operation-ids="${escapeHtml(JSON.stringify(item.action.operation_ids || []))}">${escapeHtml(item.action.label || 'Retry sync')}</button></article>`;
            if (item.action?.type === 'publication_wake') return `<article class="portal-notification-row">${copy}<button type="button" class="btn btn-secondary" data-publication-wake>${escapeHtml(item.action.label || 'Resume updates')}</button></article>`;
            return `<a class="portal-notification-row ${item.severity === 'urgent' ? 'urgent' : ''}" href="${escapeHtml(item.url || '#')}">${copy}${item.kind === 'system' ? `<b>${escapeHtml(item.count || 0)}</b>` : '<b aria-hidden="true">!</b>'}<i data-lucide="chevron-right" aria-hidden="true"></i></a>`;
          }).join('')
          : '<div class="empty-state"><div class="es-title">No assigned work</div><div class="es-sub">New cases requiring your role will appear here.</div></div>';
        if (window.lucide) window.lucide.createIcons();
      },
    });
    return notificationInbox;
  }

  function renderPortalNotifications(payload) {
    portalNotificationInbox().setPayload(payload);
  }

  async function loadPortalNotifications() {
    if (!hasCapability('portal.dashboard.view')) return;
    await portalNotificationInbox().load();
  }

  function focusRequestedQueueCard(qKey, listEl) {
    if (!notificationQueueFocus) {
      const params = new URLSearchParams(window.location.search);
      const farmerId = params.get('focus');
      if (!farmerId || params.get('attention') !== '1') return;
      notificationQueueFocus = {
        qKey,
        farmerId,
        expiresAt: 0,
        announced: false,
      };
    }
    if (!hasActiveNotificationQueueFocus(qKey)) return;
    const { farmerId } = notificationQueueFocus;
    const card = [...listEl.querySelectorAll('[data-farmer-id]')].find(item => String(item.dataset.farmerId) === farmerId);
    if (!card) {
      clearNotificationQueueFocus();
      removeNotificationFocusParams();
      return;
    }
    if (!notificationQueueFocus.expiresAt) {
      notificationQueueFocus.expiresAt = Date.now() + NOTIFICATION_FOCUS_MS;
      removeNotificationFocusParams();
    }
    card.classList.add('notification-focus');
    if (!card.hasAttribute('tabindex')) {
      card.setAttribute('tabindex', '-1');
      card.dataset.notificationFocusTabindexAdded = 'true';
    }
    if (!notificationQueueFocus.announced) {
      notificationQueueFocus.announced = true;
      window.requestAnimationFrame(() => {
        if (!card.isConnected || !hasActiveNotificationQueueFocus(qKey)) return;
        card.scrollIntoView({ block: 'center', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
        card.focus({ preventScroll: true });
      });
    }
    if (notificationQueueFocusTimer !== null) window.clearTimeout(notificationQueueFocusTimer);
    const remaining = Math.max(0, notificationQueueFocus.expiresAt - Date.now());
    notificationQueueFocusTimer = window.setTimeout(clearNotificationQueueFocus, remaining);
  }

  function portalPerformanceRow(item) {
    const rank = item.ranked ? `#${item.rank}` : 'Building sample';
    const cohort = item.cohort && item.cohort !== item.label ? ` · ${item.cohort}` : '';
    return `<article class="performance-row${item.ranked ? '' : ' unranked'}"><span class="performance-rank">${escapeHtml(rank)}</span><span><strong>${escapeHtml(item.label)}</strong><small>${escapeHtml(item.visits_completed)} visits${escapeHtml(cohort)} · ${escapeHtml(item.credit_conversion)}% to credit</small><small>${escapeHtml(item.final_conversion)}% final approval · ${escapeHtml(item.payment_conversion)}% payment-finalized · ${escapeHtml(item.pending_outcome)} pending</small></span><b>${escapeHtml(item.score)}<small>quality floor</small></b></article>`;
  }

  function portalPersonalPerformance(rows) {
    return rows.map(item => `<div class="performance-personal-cohort"><span>${escapeHtml(item.cohort || 'Assigned scope')}</span><strong>${item.ranked ? `#${escapeHtml(item.rank)} · ` : ''}${escapeHtml(item.score)} quality floor</strong><small>${escapeHtml(item.visits_completed)} visits · ${escapeHtml(item.credit_conversion)}% to credit${item.ranked ? '' : ' · building sample'}</small></div>`).join('');
  }

  async function loadPortalPerformance() {
    if (!isCurrentScreen('performance')) return;
    if (!window.PortalRecognitionUI) throw new Error('Performance screen is unavailable. Refresh and try again.');
    return window.PortalRecognitionUI.load({ apiFetch, showToast });
  }

  function renderQueueFailure(listEl, qKey, page, message, requestId) {
    if (!listEl) return;
    listEl.innerHTML = queueFailureMarkup(qKey, message, requestId);
    listEl.querySelector('.queue-retry')?.addEventListener('click', () => loadQueue(qKey, state.pages[qKey] || page));
  }

  async function loadQueue(qKey, page = 1, options = {}) {
    const cfg = queueConfig[qKey];
    if (!cfg) return;
    const listEl = el(cfg.listId);
    if (!listEl || !isCurrentScreen(qKey)) return;
    if (options.skipIfBusy && Number(queueLoadsActive.get(qKey) || 0) > 0) return;
    queueLoadsActive.set(qKey, Number(queueLoadsActive.get(qKey) || 0) + 1);
    const preserveView = Boolean(options.preserveView);
    const savedScrollY = preserveView ? el('content')?.scrollTop || 0 : 0;
    if (preserveView) listEl.style.minHeight = `${listEl.offsetHeight}px`;
    const loadVersion = beginQueueLoad(qKey);
    queueReadControllers.get(qKey)?.abort();
    const controller = new AbortController();
    queueReadControllers.set(qKey, controller);
    listEl.innerHTML = '<div class="mini-skeleton-list" role="status" aria-label="Loading queue">'
      + (utils.skeletonCards ? utils.skeletonCards(3) : '<div class="empty-state"><div class="spinner-inline"></div></div>')
      + '</div>';

    try {
      // The JBL queue is server-rendered for its compact mobile cards.  The
      // former JSON-then-fragment path evaluated the same queryset twice and
      // could leave staff waiting behind two slow requests.  Fetch the single
      // authoritative fragment instead; a failed/timed-out request now lands
      // on the normal retry state.
      if (qKey === 'jbl' && cfg.fragmentEndpoint && window.htmx) {
        const query=new URLSearchParams(location.search);
        if(query.get('attention')==='1'&&query.get('focus')&&hasCapability('portal.jbl_visit.write')){
          const id=query.get('focus');
          const html=await portalApi.fetchHtml(cfg.fragmentEndpoint+'?visit='+encodeURIComponent(id),{signal:controller.signal},tg);
          if(!isCurrentQueueLoad(qKey,loadVersion))return;
          const card=new DOMParser().parseFromString(html,'text/html').querySelector('.htmx-farmer-card[data-farmer-id]');
          removeNotificationFocusParams();
          if(card?.dataset.farmerId===id&&card.dataset.depositHold!=='true')openQueueCase({id},'jbl');
          else showToast('This visit is no longer available.','info');
        }
        window.PortalFca?.queueFilter();
        const rendered = await renderQueueFragment(qKey, page, loadVersion, controller.signal);
        if (!isCurrentQueueLoad(qKey, loadVersion)) return;
        if (!rendered) {
          renderQueueFailure(listEl, qKey, page, 'The JBL visit queue could not be loaded. Please try again.');
          return;
        }
        state.queues[qKey] = [];
        state.pagination[qKey] = {};
        state.pages[qKey] = page;
        updateFilterOptions([]);
        markPortalFresh(listEl.querySelector('[data-calculated-at]')?.dataset.calculatedAt);
        focusRequestedQueueCard(qKey, listEl);
        return;
      }
      if (qKey === 'batches' && window.htmx && cfg.fragmentEndpoint) {
        const rendered = await renderQueueFragment(qKey, page, loadVersion, controller.signal);
        if (!isCurrentQueueLoad(qKey, loadVersion)) return;
        if (rendered) {
          if (el('pg-batches')) el('pg-batches').innerHTML = '';
          markPortalFresh(listEl.querySelector('[data-calculated-at]')?.dataset.calculatedAt);
          return;
        }
      }
      const url = portalQueues.queueUrl ? portalQueues.queueUrl(qKey, page, state) : cfg.endpoint + '?page=' + page;
      const { ok, data, requestId } = await apiFetch(url, {signal: controller.signal});
      if (!isCurrentQueueLoad(qKey, loadVersion)) return;
      if (!ok) {
        renderQueueFailure(listEl, qKey, page, data?.error, requestId);
        return;
      }

      if (qKey === 'batches') {
        const batches = data.batches || [];
        state.queues[qKey] = batches;
        state.pagination[qKey] = data.pagination || {};
        state.pages[qKey] = page;
        renderBatchesList(listEl, batches, cfg);
        renderPagination(qKey, data.pagination);
        markPortalFresh(data.calculated_at);
        return;
      }

      if (qKey === 'credit' && data.ownership) {
        state.filtersByQueue.credit ||= {};
        state.filtersByQueue.credit.ownership = data.ownership;
        document.querySelectorAll('[data-credit-ownership]').forEach(button => {
          const selected = button.dataset.creditOwnership === data.ownership;
          button.setAttribute('aria-pressed', String(selected));
          button.classList.toggle('active', selected);
        });
      }
      const farmers = data.farmers || [];
      if (data.filter_options) {
        state.queueFilterOptions ||= {};
        state.queueFilterOptions[qKey] = data.filter_options;
      }
      if (qKey === 'requisition') {
        const counts = data.partner_counts || {};
        const hb = el('requisition-partner-count-hb');
        const eco = el('requisition-partner-count-eco');
        if (hb) hb.textContent = String(counts.HB || 0);
        if (eco) eco.textContent = String(counts.ECOCONSERVE || 0);
      }
      state.queues[qKey] = farmers;
      state.pagination[qKey] = data.pagination || {};
      state.pages[qKey] = page;

      // Apply filtering
      if (cfg.fragmentEndpoint && window.htmx) {
        updateFilterOptions(farmers);
        const rendered = await renderQueueFragment(qKey, page, loadVersion, controller.signal);
        if (!isCurrentQueueLoad(qKey, loadVersion)) return;
        if (rendered) {
          const pgEl = el('pg-' + qKey);
          if (pgEl) pgEl.innerHTML = '';
        } else if (qKey !== 'dashboard' && qKey !== 'all') {
          renderFarmerList(listEl, farmers, cfg, qKey);
          renderPagination(qKey, data.pagination);
        } else {
          if (qKey === 'all') updateFilterOptions(farmers);
          renderFarmerList(listEl, farmers, cfg, qKey);
          renderPagination(qKey, data.pagination);
        }
      } else if (qKey !== 'dashboard' && qKey !== 'all') {
        updateFilterOptions(farmers);
        renderFarmerList(listEl, farmers, cfg, qKey);
      } else {
        if (qKey === 'all') updateFilterOptions(farmers);
        renderFarmerList(listEl, farmers, cfg, qKey);
      }
      if (!(cfg.fragmentEndpoint && window.htmx)) {
        renderPagination(qKey, data.pagination);
      }
      markPortalFresh(data.calculated_at || listEl.querySelector('[data-calculated-at]')?.dataset.calculatedAt);
      focusRequestedQueueCard(qKey, listEl);
    } catch (error) {
      if (!isCurrentQueueLoad(qKey, loadVersion)) return;
      renderQueueFailure(listEl, qKey, page, 'The queue could not be loaded. Please try again.');
    } finally {
      queueLoadsActive.set(qKey, Math.max(0, Number(queueLoadsActive.get(qKey) || 1) - 1));
      portalFilters.rememberPage?.(qKey);
      if (qKey === 'requisition') updateBatchPanel();
      if (preserveView) {
        listEl.style.minHeight = '';
        window.requestAnimationFrame(() => el('content')?.scrollTo({ top: savedScrollY, behavior: 'auto' }));
      }
    }
  }

  async function renderQueueFragment(qKey, page = 1, loadVersion = null, signal) {
    if (portalQueues.renderFragment) {
      return portalQueues.renderFragment(qKey, page, {
        el,
        fetchHtml: async (path) => {
          const response = await fetch(apiBase() + path, { headers: initDataHeader(), cache: 'no-store', signal });
          const text = await response.text();
          if (!response.ok) throw new Error(text || 'Could not load queue.');
          return text;
        },
        hydrateBatchCards: hydrateHtmxBatchCards,
        hydrateFarmerCards: hydrateHtmxFarmerCards,
        portalApi,
        state,
        tg,
        signal,
        isCurrent: () => loadVersion === null || isCurrentQueueLoad(qKey, loadVersion),
      });
    }
    const cfg = queueConfig[qKey];
    const list = cfg ? el(cfg.listId) : null;
    if (!cfg?.fragmentEndpoint || !window.htmx || !list) return false;
    const params = new URLSearchParams({ page: String(page) });
    if(qKey==='jbl'){
      const fca=new URLSearchParams(location.search).get('fca');
      if(fca)params.set('fca',fca);
    }
    const queueSearch = String(state.searches?.[qKey] || '').trim();
    if (queueSearch) params.set('search', queueSearch);
    const queueFilters = state.filtersByQueue?.[qKey] || {};
    ['county', 'branch', 'status', 'ordering', 'ownership'].forEach(key => {
      const values = Array.isArray(queueFilters[key]) ? queueFilters[key] : [queueFilters[key]];
      values.forEach(value => { if (String(value || '').trim()) params.append(key, value); });
    });
    try {
      const fragmentPath = cfg.fragmentEndpoint + '?' + params.toString();
      const html = portalApi.fetchHtml
        ? await portalApi.fetchHtml(fragmentPath, {signal}, tg)
        : utils.fetchHtml
          ? await utils.fetchHtml(apiBase() + fragmentPath, { headers: initDataHeader(), signal })
        : await fetch(apiBase() + cfg.fragmentEndpoint + '?' + params.toString(), { headers: initDataHeader(), signal }).then(async (response) => {
          const text = await response.text();
          if (!response.ok) throw new Error(text || 'Could not load queue.');
          return text;
        });
      if (loadVersion !== null && !isCurrentQueueLoad(qKey, loadVersion)) return false;
      list.innerHTML = html;
      const count = list.querySelector('[data-portal-result-count]');
      if (count) portalFilters.updateResultCount?.(qKey, count.dataset.total);
      if (qKey === 'batches') hydrateHtmxBatchCards(list);
      else hydrateHtmxFarmerCards(list);
      state.pages[qKey] = page;
      if (window.lucide) window.lucide.createIcons();
      return true;
    } catch (error) {
      return false;
    }
  }

  function hydrateHtmxFarmerCards(root) {
    root.querySelectorAll('.htmx-farmer-card[data-farmer-id]').forEach(card => {
      if (card.dataset.bound === '1') return;
      card.dataset.bound = '1';
      const status = card.querySelector('.jbl-pending-visit-badge, .my-visit-status-badge, .operational-queue-status');
      if (status) status.insertAdjacentHTML('afterbegin', portalFarmerSheet.waitIcon(status.textContent.trim()));
      const requisitionCheckbox = card.querySelector('.farmer-card-checkbox');
      if (requisitionCheckbox && !hasCapability('portal.requisition.write')) {
        requisitionCheckbox.checked = false;
        requisitionCheckbox.disabled = true;
        requisitionCheckbox.setAttribute('aria-label', 'Order generation is not assigned to your role');
      }
      if (requisitionCheckbox && state.selectedRequisitions.has(requisitionCheckbox.dataset.id)) {
        requisitionCheckbox.checked = true;
        // Rendering newer data does not accept a changed selected revision.
      }
      requisitionCheckbox?.addEventListener('click', event => event.stopPropagation());
      requisitionCheckbox?.addEventListener('change', event => {
        if (!hasCapability('portal.requisition.write')) {
          event.target.checked = false;
          return;
        }
        event.stopPropagation();
        const id = event.target.dataset.id;
        if (event.target.checked) {
          state.selectedRequisitions.add(id);
          state.selectedRequisitionRevisions.set(id, Number(event.target.dataset.revision || 1));
        } else {
          state.selectedRequisitions.delete(id);
          state.selectedRequisitionRevisions.delete(id);
        }
        updateBatchPanel();
      });
      card.addEventListener('click', async () => {
        if (card.dataset.depositHold === 'true') return;
        const queue = card.dataset.qkey || state.activePage;
        return openQueueCase({ id: card.dataset.farmerId }, queue, card.dataset.mode || null);
      });
    });
    root.querySelectorAll('.btn-open-payment-review').forEach(button => {
      if (button.dataset.bound === '1') return;
      button.dataset.bound = '1';
      button.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        openPaymentReviewDocument(button.dataset.paymentDocumentId);
      });
    });
  }

  function hydrateHtmxBatchCards(root) {
    if (!hasCapability('portal.invoice.write')) {
      root.querySelectorAll('.btn-upload-invoices').forEach(button => button.remove());
    }
    if (!hasCapability('portal.requisition.write')) {
      root.querySelectorAll('.btn-retry-batch').forEach(button => button.remove());
    }
    root.querySelectorAll('.btn-view-batch').forEach(btn => {
      if (btn.dataset.bound === '1') return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        openBatchDetail(btn.dataset.order);
      });
    });
    root.querySelectorAll('.btn-download-batch').forEach(btn => {
      if (btn.dataset.bound === '1') return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        const url = btn.dataset.url || '';
        if (!url) {
          showToast('This batch has no saved requisition file. Regenerate it first.', 'error');
          return;
        }
        openPortalLink(url);
      });
    });
    root.querySelectorAll('.btn-upload-invoices').forEach(btn => {
      if (btn.dataset.bound === '1') return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        openInvoiceOverlay(btn.dataset.order);
      });
    });
  }

  function renderBatchesList(listEl, batches, cfg) {
    if (!batches.length) { listEl.innerHTML = '<div class="empty-state"><div class="es-title">No orders found</div></div>'; return; }
    listEl.innerHTML = batches.map(b => {
      const status = b.status_label === 'Historical order' ? 'Historical · Legacy' : b.status_label + (b.is_legacy ? ' · Legacy' : '');
      const icon = b.status === 'cancelled' ? 'circle-x' : b.is_legacy ? 'history' : b.status_colour === 'green' ? 'circle-check' : 'clock-3';
      const names = (b.farmers || []).slice(0, 3).map(f => f.customer_name || 'Unnamed').join(', ') || 'No clients recorded';
      return `<a class="farmer-card batch-card" href="${escapeHtml(b.detail_url)}" aria-label="View order ${escapeHtml(b.order_number)}"><div class="batch-card-heading"><strong class="fc-name">Order ${escapeHtml(b.order_number)}</strong><span class="order-status badge-${escapeHtml(b.status_colour)}"><i data-lucide="${icon}" aria-hidden="true"></i><span>${escapeHtml(status)}</span></span></div><div class="order-card-facts"><span><i data-lucide="calendar-days" aria-hidden="true"></i>${escapeHtml(b.requisition_date ? fmtDate(b.requisition_date) : 'No date')}</span><span><i data-lucide="users" aria-hidden="true"></i>${b.farmer_count} client${b.farmer_count === 1 ? '' : 's'}</span><span class="order-card-view" aria-hidden="true">View<i data-lucide="chevron-right"></i></span></div><div class="batch-card-meta-row"><i data-lucide="user-round" aria-hidden="true"></i><span>${escapeHtml(names)}${b.farmer_count > 3 ? ' +' + (b.farmer_count - 3) : ''}</span></div></a>`;
    }).join('');
    window.lucide?.createIcons();
  }

  function openPortalLink(url) {
    if (!url) return;
    if (tg?.openLink) tg.openLink(url);
    else window.open(url, '_blank', 'noopener');
  }

  function downloadPortalFile({ url, filename, onStatus }) {
    if (!url) {
      showToast('This download is unavailable. Reopen the record and try again.', 'error');
      onStatus?.('failed');
      return;
    }
    const safeFilename = String(filename || 'download').trim() || 'download';
    if (typeof tg?.downloadFile === 'function' && (!tg.isVersionAtLeast || tg.isVersionAtLeast('8.0'))) {
      try {
        tg.downloadFile({ url, file_name: safeFilename }, accepted => {
          onStatus?.(accepted === false ? 'cancelled' : 'requested');
          showToast(
            accepted === false ? 'Download cancelled.' : 'Download requested.',
            accepted === false ? 'info' : 'success',
          );
        });
        return;
      } catch (_) {
        // Older Telegram clients may expose the SDK method without supporting it.
      }
    }
    openPortalLink(url);
    onStatus?.('browser-opened');
    showToast('Opened in browser.', 'info');
  }

  function summaryGrid(items) {
    if (portalHelpers.summaryGrid) return portalHelpers.summaryGrid(items);
    return items.map(item => `
      <div class="batch-summary-item">
        <strong>${escapeHtml(item.value)}</strong>
        <span>${escapeHtml(item.label)}</span>
      </div>
    `).join('');
  }

  function batchClientRows(farmers, blockedById = {}) {
    if (portalHelpers.batchClientRows) return portalHelpers.batchClientRows(farmers, blockedById);
    if (!farmers.length) return '<div class="empty-state"><div class="es-title">No clients</div></div>';
    return farmers.map(f => {
      const missing = blockedById[f.id] || [];
      const invoice = f.invoice_number ? `Invoice ${escapeHtml(f.invoice_number)}` : 'No invoice';
      return `
        <div class="batch-client-row">
          <div class="name">${escapeHtml(f.customer_name || 'Unnamed client')}</div>
          <div class="meta">ID ${escapeHtml(f.national_id || '-')} | ${window.PortalMiniAppHelpers.phoneLink(f.primary_phone)} | ${escapeHtml(f.county || '-')}</div>
          <div class="meta">${escapeHtml(invoice)}${f.invoice_amount ? ' | KES ' + escapeHtml(window.MiniAppUtils.formatMoney(f.invoice_amount)) : ''}</div>
          ${missing.length ? `<div class="batch-warning" style="margin-top:8px;">Missing: ${missing.map(escapeHtml).join(', ')}</div>` : ''}
        </div>
      `;
    }).join('');
  }

  function renderWarnings(container, warnings) {
    if (portalHelpers.renderWarnings) {
      portalHelpers.renderWarnings(container, warnings);
      return;
    }
    if (!container) return;
    if (!warnings || !warnings.length) {
      container.innerHTML = '';
      return;
    }
    container.innerHTML = `<div class="batch-warning-list">${warnings.map(w => `<div class="batch-warning">${escapeHtml(w.message || w)}</div>`).join('')}</div>`;
  }

  function openInvoiceOverlay(orderNumber) {
    if (portalRequisitions.openInvoiceOverlay) {
      portalRequisitions.openInvoiceOverlay(orderNumber);
    }
  }

  function openPaymentReviewDocument(documentId) {
    if (!documentId) return;
    if (portalRequisitions.openFinalPaymentHistory) {
      portalRequisitions.openFinalPaymentHistory(documentId);
    } else {
      showToast('Payment review is unavailable. Refresh the portal and try again.', 'error');
    }
  }

  function openQueueCase(farmer, queue, mode) {
    const policy = {
      jbl: 'jbl_visit', credit: 'credit', final: 'final_review', deferred: 'deferred',
      all: 'history', my_visits: 'history', requisition: 'history',
    };
    if (!Object.prototype.hasOwnProperty.call(policy, queue)) {
      showToast('This queue cannot open a case. Refresh the screen and try again.', 'error');
      return;
    }
    if (policy[queue] === 'history') {
      portalFilters.rememberSelection?.(queue, farmer.id);
      return navigateToUrl(caseHistoryUrl(farmer.id, queue));
    }
    return openCurrentFarmerSheet(farmer, policy[queue]);
  }

  async function openBatchDetail(orderNumber) {
    if (portalRequisitions.openBatchDetail) {
      return portalRequisitions.openBatchDetail(orderNumber);
    }
  }

  function renderVisitQueueCard(f, qKey) {
    const displayNumber = f.display_number
      ? `<span class="farmer-card-number" aria-label="Queue position ${escapeHtml(String(f.display_number))}">#${escapeHtml(String(f.display_number))}</span>`
      : '';
    const name = escapeHtml(f.customer_name || f.national_id || f.primary_phone || 'Unknown');
    const locationValue = locationText(f);
    const location = escapeHtml(locationValue === '-' ? 'Location not provided' : locationValue);
    const phone = escapeHtml(f.primary_phone || 'Phone not provided');
    const unit = escapeHtml(f.unit_number || 'not provided');
    const isJblQueue = qKey === 'jbl';
    const status = escapeHtml(isJblQueue ? (f.deposit?.deposit_hold ? 'Deposit pending' : f.jbl_visit_status === 'Rescheduled' ? 'Rescheduled' : 'Pending Visit') : (f.current_pipeline_state || f.jbl_visit_status || 'Submitted'));
    const datePrefix = isJblQueue ? 'HB visit' : 'JBL visit';
    const rawVisitDate = isJblQueue ? f.hbg_visit_date : f.jbl_visit_date;
    const visitDateLabel = isJblQueue ? f.hbg_visit_date_label : f.jbl_visit_date_label;
    const visitDate = escapeHtml(visitDateLabel || (rawVisitDate ? fmtDate(rawVisitDate) : 'Date not provided'));

    return `
      <div class="jbl-queue-card-content">
        <div class="jbl-queue-card-heading">
          <div class="jbl-queue-card-identity">${displayNumber}<span class="fc-name">${name}</span></div>
          <span class="badge ${isJblQueue ? 'jbl-pending-visit-badge' : 'my-visit-status-badge'}">${status}</span>
        </div>
        <div class="jbl-queue-card-details">
          <span class="jbl-queue-card-meta"><i data-lucide="map-pin" aria-hidden="true"></i><span>${location}</span></span>
          <span class="jbl-queue-card-meta jbl-queue-card-phone"><i data-lucide="phone" aria-hidden="true"></i>${isJblQueue && f.deposit?.deposit_hold ? escapeHtml(f.primary_phone || 'Phone not provided') : window.PortalMiniAppHelpers.phoneLink(f.primary_phone)}</span>
        </div>
        ${isJblQueue && f.deposit?.deposit_hold ? `<p class="field-help">Paid: ${f.deposit.recorded_amount === null ? 'Not recorded' : `KES ${escapeHtml(window.MiniAppUtils.formatMoney(f.deposit.recorded_amount))}`} · Required: KES 5,000 · Outstanding: KES ${escapeHtml(window.MiniAppUtils.formatMoney(f.deposit.shortfall))}</p>` : ''}
        ${isJblQueue && f.jbl_visit_status === 'Rescheduled' ? `<p class="field-help">Next visit: ${escapeHtml(f.next_visit_date ? fmtDate(f.next_visit_date) : 'Date not set')}</p>` : ''}
        <div class="jbl-queue-card-bottom">
          <span class="badge badge-grey">Unit ${unit}</span>
          <span class="jbl-queue-card-date"><i data-lucide="calendar-days" aria-hidden="true"></i><span>${datePrefix}: ${visitDate}</span></span>
        </div>
      </div>`;
  }

  function renderOperationalQueueCard(f, qKey) {
    const displayNumber = f.display_number
      ? `<span class="farmer-card-number" aria-label="Queue position ${escapeHtml(String(f.display_number))}">#${escapeHtml(String(f.display_number))}</span>`
      : '';
    const name = escapeHtml(f.customer_name || f.national_id || f.primary_phone || 'Unknown');
    const locationValue = locationText(f);
    const location = escapeHtml(locationValue === '-' ? 'Location not provided' : locationValue);
    const phone = escapeHtml(f.primary_phone || 'Phone not provided');
    const status = escapeHtml(f.current_pipeline_state || 'In Progress');
    const creditLabel = f.credit_decision_label || f.credit_decision;
    const creditStyle = creditLabel === 'Legacy' ? 'badge-grey' : 'badge-green';
    const badges = [];
    if (f.unit_number) badges.push(`<span class="badge badge-grey">Unit ${escapeHtml(f.unit_number)}</span>`);
    if (f.reappraisal_required) badges.push(`<span class="badge badge-red">Reappraisal required since ${escapeHtml(f.deferred_until || '')}</span>`);
    if (qKey === 'credit' && f.jbl_visit_status) badges.push(`<span class="badge badge-orange">${escapeHtml(f.jbl_visit_status)}</span>`);
    if (qKey === 'final' && f.credit_decision) badges.push(`<span class="badge ${creditStyle}">${escapeHtml(creditLabel)}</span>`);
    if (qKey === 'requisition' && f.final_decision) badges.push(`<span class="badge badge-green">Final: ${escapeHtml(f.final_decision)}</span>`);
    if (qKey === 'all') {
      if (f.order_number) badges.push(`<span class="badge badge-green">Order: ${escapeHtml(f.order_number)}</span>`);
      else if (f.final_decision) badges.push(`<span class="badge badge-green">Final: ${escapeHtml(f.final_decision)}</span>`);
      else if (f.credit_decision && f.credit_decision !== 'Pending') badges.push(`<span class="badge ${creditStyle}">${escapeHtml(creditLabel)}</span>`);
      else if (f.jbl_visit_status) badges.push(`<span class="badge badge-orange">${escapeHtml(f.jbl_visit_status)}</span>`);
    }
    return `<div class="operational-queue-card-content">
      <div class="operational-queue-card-heading">
        <div class="operational-queue-card-identity">${displayNumber}<span class="fc-name">${name}</span></div>
        <span class="badge operational-queue-status">${status}</span>
      </div>
      <div class="operational-queue-card-details">
        <span class="operational-queue-card-meta"><i data-lucide="map-pin" aria-hidden="true"></i><span>${location}</span></span>
        <span class="operational-queue-card-meta operational-queue-card-phone"><i data-lucide="phone" aria-hidden="true"></i>${window.PortalMiniAppHelpers.phoneLink(f.primary_phone)}</span>
      </div>
      ${badges.length ? `<div class="operational-queue-card-bottom">${badges.join('')}</div>` : ''}
    </div>`;
  }


  function renderFarmerList(listEl, farmers, cfg, qKey) {
    if (!farmers.length) {
      listEl.innerHTML = `<div class="empty-state queue-empty-state"><div class="es-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="m5 12 4.2 4.2L19 6.5"/></svg></div><div class="es-title">${cfg.emptyTitle}</div><div class="es-sub">${cfg.emptySub}</div></div>`;
      return;
    }
    listEl.innerHTML = farmers.map((f, i) => `
      <div class="farmer-card${qKey === 'jbl' && f.deposit?.deposit_hold ? ' deposit-held-card' : ''}${qKey === 'requisition' ? ' requisition-card' : ''}${qKey === 'jbl' || qKey === 'my_visits' ? '' : ' operational-farmer-card'}" data-deposit-hold="${qKey === 'jbl' && Boolean(f.deposit?.deposit_hold)}" ${qKey === 'jbl' && f.deposit?.deposit_hold ? 'aria-disabled="true"' : ''} data-qkey="${qKey}" data-farmer-id="${escapeHtml(f.id || '')}" data-idx="${i}" id="fc-${qKey}-${i}">
        ${qKey === 'requisition' && hasCapability('portal.requisition.write') ? `
          <input type="checkbox" class="farmer-card-checkbox" data-id="${escapeHtml(f.id || '')}" data-revision="${escapeHtml(String(f.workflow_revision || 1))}" ${state.selectedRequisitions.has(f.id) ? 'checked' : ''} onclick="event.stopPropagation();">
        ` : ''}
        ${qKey === 'jbl' || qKey === 'my_visits' ? renderVisitQueueCard(f, qKey) : renderOperationalQueueCard(f, qKey)}
      </div>
    `).join('');

    listEl.querySelectorAll('.farmer-card').forEach(card => {
      card.addEventListener('click', () => {
        if (card.dataset.depositHold === 'true') return;
        const qKey = card.dataset.qkey;
        const farmerId = card.dataset.farmerId;
        const farmer = (state.queues[qKey] || []).find(item => String(item.id) === String(farmerId)) || { id: farmerId };
        return openQueueCase(farmer, qKey, cfg.mode);
      });
    });

    listEl.querySelectorAll('.btn-open-payment-review').forEach(button => {
      button.addEventListener('click', event => {
        event.preventDefault();
        event.stopPropagation();
        openPaymentReviewDocument(button.dataset.paymentDocumentId);
      });
    });

    if (qKey === 'requisition') {
      listEl.querySelectorAll('.farmer-card-checkbox').forEach(cb => {
        cb.disabled = !hasCapability('portal.requisition.write');
        cb.addEventListener('change', () => {
          if (!hasCapability('portal.requisition.write')) { cb.checked = false; return; }
          const id = cb.dataset.id;
          if (cb.checked) {
            state.selectedRequisitions.add(id);
            state.selectedRequisitionRevisions.set(id, Number(cb.dataset.revision || 1));
          } else {
            state.selectedRequisitions.delete(id);
            state.selectedRequisitionRevisions.delete(id);
          }
          updateBatchPanel();
        });
      });
    }
  }

  function updateFilterOptions(farmers) {
    if (portalFilters.updateFilterOptions) portalFilters.updateFilterOptions(farmers);
  }

  function applyFilters() {
    if (portalFilters.applyFilters) portalFilters.applyFilters();
  }

  function renderPagination(qKey, pg) {
    const list = el(queueConfig[qKey]?.listId);
    if (list && pg) {
      portalFilters.updateResultCount?.(qKey, pg.total);
      let count = list.querySelector('[data-portal-result-count]');
      if (!count) {
        count = document.createElement('div'); count.className = 'portal-result-count';
        count.dataset.portalResultCount = ''; count.setAttribute('role', 'status');
        count.setAttribute('aria-live', 'polite'); list.prepend(count);
      }
      count.textContent = `${pg.total} matching case${Number(pg.total) === 1 ? '' : 's'}`;
      count.dataset.total = String(pg.total);
    }
    const pgEl = el('pg-' + qKey);
    if (!pgEl || !pg || pg.pages <= 1) { if (pgEl) pgEl.innerHTML = ''; return; }
    const links = Array.isArray(pg.page_links) && pg.page_links.length
      ? pg.page_links
      : Array.from({ length: Math.min(pg.pages, 5) }, (_, index) => index + 1);
    pgEl.innerHTML = `
      <button type="button" class="pagination-icon" data-queue-page="${pg.page - 1}" data-queue-key="${qKey}" aria-label="Previous page" ${pg.page > 1 ? '' : 'disabled'}><i data-lucide="chevron-left" aria-hidden="true"></i></button>
      <div class="pagination-pages">${links.map(page => page
        ? `<button type="button" class="pagination-page${page === pg.page ? ' is-current' : ''}" data-queue-page="${page}" data-queue-key="${qKey}" aria-label="Page ${page}" ${page === pg.page ? 'aria-current="page" disabled' : ''}>${page}</button>`
        : '<span class="pagination-ellipsis" aria-hidden="true">…</span>').join('')}</div>
      <button type="button" class="pagination-icon" data-queue-page="${pg.page + 1}" data-queue-key="${qKey}" aria-label="Next page" ${pg.page < pg.pages ? '' : 'disabled'}><i data-lucide="chevron-right" aria-hidden="true"></i></button>
      <span class="pagination-total">${pg.total} entries</span>
    `;
    if (window.lucide) window.lucide.createIcons();
  }
  // Detail sheet
  function openFarmerSheet(farmer, mode) {
    if (portalFarmerSheet.openFarmerSheet) {
      portalFarmerSheet.openFarmerSheet(farmer, mode);
      appendWorkspacePinControl(farmer);
    }
  }

  // Queue responses are intentionally compact and may have been loaded before
  // a field visit or correction changed the farmer's location.  Always resolve
  // the selected card against the canonical detail endpoint before rendering.
  async function openCurrentFarmerSheet(farmer, mode) {
    if (!farmer || !farmer.id) return;
    if (notificationQueueFocus && String(notificationQueueFocus.farmerId) === String(farmer.id)) {
      clearNotificationQueueFocus();
    }
    const openVersion = ++farmerSheetOpenVersion;
    const sourceRoot = currentScreenRoot();
    if (queueConfig[state.activePage]) portalFilters.rememberSelection?.(state.activePage, farmer.id);
    try {
      const requestOptions = canManagePortalWorkspace()
        ? { headers: { 'X-Portal-Workspace-Open-Key': newWorkspaceOpenKey() } }
        : undefined;
      const { ok, data } = await apiFetch('/farmers/' + encodeURIComponent(farmer.id) + '/', requestOptions);
      if (openVersion !== farmerSheetOpenVersion || currentScreenRoot() !== sourceRoot) return;
      if (!ok || !data || !data.ok || !data.farmer) {
        showToast((data && data.error) || 'Could not load current farmer details.', 'error');
        return;
      }
      openFarmerSheet(data.farmer, mode);
    } catch (error) {
      showToast('Could not load current farmer details. Check your connection and retry.', 'error');
    }
  }

  function reloadCurrentQueue() {
    const p = state.activePage;
    if (queueConfig[p]) return loadQueue(p, state.pages[p] || 1, { preserveView: true });
    return Promise.resolve();
  }

  // An assigned order leaves the "Ready for order" queue by design.  Take the
  // operator straight to the durable batch view so the newly assigned client
  // and its in-app requisition preview remain visible instead of appearing to
  // vanish after the form is submitted.
  function openAssignedOrder(orderNumber) {
    if (!orderNumber) return;
    // The durable detail sheet is mounted in the current Portal document.
    // Open it here instead of losing the new order across a page navigation.
    openBatchDetail(orderNumber);
  }
  // Meta (dropdown values)
  function loadMeta() {
    if (!metaReadPromise) metaReadPromise = readMeta().finally(() => { metaReadPromise = null; });
    return metaReadPromise;
  }

  async function readMeta() {
    const { ok, data } = await apiFetch('/meta/');
    if (!ok || !data || data.ok === false) return false;
    state.paymentPackages = data.payment_packages || {};
    state.metaStatuses = data.jbl_visit_statuses || [];
    state.metaDecisions = data.credit_decisions || [];
    state.metaImabOptions = data.imab_created_options || [];
    state.metaFinalDecisions = data.final_decisions || [];
    state.metaApprovalReasons = data.approval_reasons || [];
    state.metaPipelineReasons = data.pipeline_reasons || {};
    state.approvalDelegationGates = data.approval_delegation_gates || [];
    state.metaBranches = data.branches || [];
    state.metaCounties = data.counties || [];
    state.metaLocationCatalog = data.location_catalog || {};
    state.cartoBasemaps = data.carto_basemaps || { enabled: false, light_url: '', dark_url: '' };
    state.businessDate = data.business_date || state.businessDate;
    state.jblVisitMediaMaxBytes = Number(data.jbl_visit_media_max_bytes || state.jblVisitMediaMaxBytes);
    state.jblVisitMediaMaxFiles = Number(data.jbl_visit_media_max_files || state.jblVisitMediaMaxFiles);
    state.jblVisitMediaMaxTotalBytes = Number(data.jbl_visit_media_max_total_bytes || state.jblVisitMediaMaxTotalBytes);
    state.jblVisitRequirements = data.jbl_visit_requirements || {};
    state.jblVisitDraftFields = Array.isArray(data.jbl_visit_draft_fields) ? data.jbl_visit_draft_fields : [];
    state.voiceInput = data.voice_input || state.voiceInput;
    state.actor = data.actor || state.actor;
    state.reportSessionKey = data.report_session_key || '';
    updatePortalContext();
    const nextPolicyVersion = data.access_policy_version || null;
    if (state.accessPolicyVersion && nextPolicyVersion && state.accessPolicyVersion !== nextPolicyVersion) {
      window.location.reload();
      return;
    }
    state.accessPolicyVersion = nextPolicyVersion;
    state.capabilities = new Set(data.capabilities || []);
    applyCapabilityVisibility();
    const orderReference = el('portal-screen')?.dataset.orderReference;
    if (orderReference) await portalRequisitions.openBatchDetail(orderReference);
    portalFilters.setupQueueTools?.(state.activePage);
    applyWorkspaceVisibility();
    return true;
  }

  function paymentHistoryScope(document) {
    // Payment number plus order is the operator-facing batch identity.
    // Versions may carry different farmer snapshots, but they are still
    // revisions of the same payment/order and should not become duplicate
    // top-level cards. Keeping the order in the key prevents an unrelated
    // batch that happens to reuse a payment number from being merged.
    const payment = String(document?.payment_number || '').trim();
    const order = String(document?.order_number || '').trim();
    return payment ? `payment:${payment}::order:${order}` : `order:${order}`;
  }

  function collapsePaymentHistoryVersions(documents) {
    const grouped = new Map();
    (documents || []).forEach(document => {
      const key = paymentHistoryScope(document);
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(document);
    });
    return [...grouped.values()].map(versions => {
      versions.sort((left, right) => Number(right.version || 0) - Number(left.version || 0));
      return { ...versions[0], previous_versions: versions.slice(1) };
    });
  }

  function physicalSignoffMarkup(document, kind) {
    const signoff = document?.physical_signoff || {};
    const type = kind === 'payments' ? 'payment' : 'requisition';
    const status = String(signoff.status || 'awaiting_signed_scan');
    const role = signoff.approval_role ? `Configured approver: ${escapeHtml(signoff.approval_role)}.` : 'No approver role is configured.';
    if (status === 'signed_approved') {
      return `<section class="physical-signoff physical-signoff-approved"><strong>Signed copy</strong><div class="history-document-actions" role="group" aria-label="Signed copy actions">${signoff.preview_url ? `<button type="button" class="miniapp-compact-icon history-preview-signed-scan" data-url="${escapeHtml(signoff.preview_url)}" data-filename="${escapeHtml(signoff.scan_filename)}" aria-label="Preview signed scan" title="Preview signed scan"><i data-lucide="eye" aria-hidden="true"></i></button>` : ''}${signoff.drive_url ? `<button type="button" class="miniapp-compact-icon history-open-signed-scan" data-url="${escapeHtml(signoff.drive_url)}" aria-label="Open signed scan in Drive" title="Open in Drive"><i data-lucide="external-link" aria-hidden="true"></i></button>` : ''}${signoff.can_replace ? '<button type="button" class="miniapp-compact-icon history-show-replacement" aria-label="Replace signed scan" title="Replace signed scan"><i data-lucide="replace" aria-hidden="true"></i></button>' : ''}</div></section>${signoff.pending_replacement ? `<button type="button" class="btn btn-secondary history-retry-signed-scan" data-signoff-id="${escapeHtml(signoff.pending_replacement.id)}">Retry replacement</button>` : ''}`;
    }
    if (status === 'legacy_not_signable') {
      return `<section class="physical-signoff physical-signoff-muted"><div><strong>Legacy workbook</strong><span>Its source bytes were not retained. Regenerate this document before attaching a signed scan.</span></div></section>`;
    }
    if (status === 'upload_pending' || status === 'upload_failed') {
      const pendingCopy = status === 'upload_pending'
        ? 'The earlier request stopped before approval was recorded. Finish it using the retained scan.'
        : (signoff.drive_error || 'The scan has not reached Drive yet.');
      return `<section class="physical-signoff physical-signoff-warning"><div><strong>Signed scan retained; upload needs finishing</strong><span>${escapeHtml(pendingCopy)}</span></div>${signoff.id ? `<button type="button" class="btn btn-secondary history-retry-signed-scan" data-signoff-id="${escapeHtml(signoff.id)}">Finish upload</button>` : ''}</section>`;
    }
    if (status === 'rejected') {
      return `<section class="physical-signoff physical-signoff-warning"><div><strong>Signed scan rejected</strong><span>${escapeHtml(signoff.rejection_reason || 'Attach a new signed scan after correcting it.')}</span></div></section>`;
    }
    if (!signoff.can_upload) {
      return `<section class="physical-signoff physical-signoff-muted"><div><strong>Awaiting signed copy</strong><span>${role}</span></div></section>`;
    }
    return signedScanUploadMarkup(document, type);
  }

  function openDocumentHistoryPanel(button) {
    const card = button.closest('.history-document-card');
    const panel = card?.querySelector(button.matches('.history-show-replacement') ? '.physical-signoff-upload' : '.history-document-details');
    if (panel) {
      panel.hidden = button.matches('.history-show-replacement') ? false : !panel.hidden;
      button.setAttribute('aria-expanded', String(!panel.hidden));
      panel.open = true;
    }
    const menu = button.closest('details');
    if (menu) menu.open = false;
  }

  function refreshSignedDocument(card) {
    if (card?.id === 'batch-detail-signoff') {
      return openBatchDetail(el('portal-screen')?.dataset.orderReference);
    }
    return loadHistory(historyKind);
  }

  function signedScanUploadMarkup(document, type, replaces = '') {
    return `<details class="physical-signoff physical-signoff-upload" ${replaces ? 'hidden' : ''}><summary><span><strong>${replaces ? 'Replace signed scan' : 'Attach signed scan'}</strong></span></summary><div class="physical-signoff-form"><label class="invoice-upload-dropzone"><span class="upload-icon">&#8593;</span><strong>Tap to choose signed PDF or image</strong><small>PDF, JPG, or PNG. One complete, readable scan.</small><input class="history-signed-scan" type="file" accept="application/pdf,image/jpeg,image/png" hidden></label><small class="history-signed-scan-status" role="status" aria-live="polite">Choose a file to continue.</small><label class="physical-signoff-attestation"><input class="history-signoff-attest" type="checkbox"> I confirm this is the complete signed and stamped copy of this exact document version.</label><button type="button" class="btn btn-primary history-upload-signed-scan" data-replaces="${escapeHtml(replaces)}" data-document-type="${type}" data-document-id="${escapeHtml(document.id)}" data-source-version="${escapeHtml(document.physical_signoff?.source_version || document.version || 0)}" data-source-checksum="${escapeHtml(document.physical_signoff?.source_checksum || '')}">${replaces ? 'Replace scan' : 'Upload signed scan'}</button></div></details>`;
  }

  function priorPhysicalSignoffsMarkup(document) {
    const prior = document?.physical_signoff?.previous_approved || [];
    if (!prior.length) return '';
    return `<details class="history-previous-versions physical-signoff-prior"><summary>${prior.length} earlier signed version${prior.length === 1 ? '' : 's'} retained</summary><div>${prior.map(item => `<div class="history-previous-version"><span>v${escapeHtml(item.source_version || 0)} - signed scan retained</span>${item.drive_url ? `<button type="button" class="miniapp-icon-button history-open-signed-scan" data-url="${escapeHtml(item.drive_url)}" aria-label="Open signed scan in Drive" title="Open in Drive"><i data-lucide="external-link" aria-hidden="true"></i></button>` : ''}</div>`).join('')}</div></details>`;
  }

  function renderDocumentHistory(documents, kind) {
    const target = el('history-list');
    if (!target) return;
    const count = el(`history-count-${kind}`);
    if (count) { count.hidden = false; count.textContent = documents.length; count.title = `${documents.length} documents shown`; }
    if (!documents.length) {
      target.innerHTML = `<div class="empty-state"><div class="es-title">No ${kind} documents yet</div><div class="es-sub">${kind === 'orders' ? 'Generated orders will appear here.' : 'Generated payment reviews and final documents will appear here.'}</div></div>`;
      return;
    }
    target.innerHTML = documents.map(doc => {
      const previousVersions = kind === 'payments' && doc.previous_versions?.length
        ? `<details class="history-previous-versions"><summary>${doc.previous_versions.length} previous version${doc.previous_versions.length === 1 ? '' : 's'} retained</summary><div>${doc.previous_versions.map(previous => `<div class="history-previous-version"><span>v${escapeHtml(previous.version || 0)} - ${escapeHtml(previous.status === 'final' ? 'Final' : previous.status === 'pending_review' ? 'Awaiting Head of Rural review' : previous.status === 'failed' ? 'Storage failed' : 'Saved')}</span><button type="button" class="btn btn-secondary history-view-document" data-kind="payments" data-id="${escapeHtml(previous.id)}">View</button>${previous.physical_signoff?.status === 'signed_approved' && previous.physical_signoff?.drive_url ? `<button type="button" class="miniapp-icon-button history-open-signed-scan" data-url="${escapeHtml(previous.physical_signoff.drive_url)}" aria-label="Open signed scan in Drive" title="Open in Drive"><i data-lucide="external-link" aria-hidden="true"></i></button>` : ''}</div>`).join('')}</div></details>`
        : '';
      const syncBadge = doc.sync_status === 'retryable_failure'
        ? `<span class="badge badge-red" title="${escapeHtml(doc.sync_error || 'External storage failed')}">Storage retry needed</span>`
        : doc.sync_status === 'pending'
          ? '<span class="badge badge-orange">Storage syncing</span>'
          : '';
      const signed = doc.physical_signoff || {};
      let status = {label: kind === 'payments' ? 'Awaiting payment review' : 'Awaiting signed copy', tone: 'grey', icon: 'clock'};
      if (doc.status === 'cancelled') status = {label: 'Cancelled', tone: 'red', icon: 'circle-x'};
      else if (signed.status === 'signed_approved') status = {label: 'Signed copy', tone: 'green', icon: 'circle-check'};
      else if (signed.status === 'rejected') status = {label: 'Scan rejected', tone: 'red', icon: 'circle-x'};
      else if (signed.status === 'upload_failed' || signed.status === 'upload_pending' || doc.scan_retained) status = {label: 'Signed copy pending', tone: 'orange', icon: 'file-clock'};
      else if (signed.status === 'legacy_not_signable') status = {label: 'Legacy', tone: 'grey', icon: 'history'};
      else if (kind === 'payments' && doc.status === 'failed') status = {label: 'Storage retry needed', tone: 'red', icon: 'circle-alert'};
      else if (kind === 'payments' && ['final', 'completed', 'awaiting_scan'].includes(doc.status)) status = {label: 'Awaiting signed copy', tone: 'grey', icon: 'clock'};
      const reference = kind === 'payments' ? `Payment #${doc.payment_number || '-'}` : `Order ${doc.order_number || '-'}`;
      const workbook = doc.download_url ? `<button type="button" class="miniapp-compact-icon history-open-excel" data-download="true" data-filename="${escapeHtml(doc.filename || `${kind === 'payments' ? 'Payment' : 'Order'}-${doc.payment_number || doc.order_number || 'workbook'}.xlsx`)}" data-url="${escapeHtml(doc.download_url)}" aria-label="Download workbook" title="Download workbook"><i data-lucide="download" aria-hidden="true"></i></button>` : doc.drive_url ? `<button type="button" class="miniapp-compact-icon history-open-excel" data-url="${escapeHtml(doc.drive_url)}" aria-label="Open in Drive" title="Open in Drive"><i data-lucide="external-link" aria-hidden="true"></i></button>` : '';
      return `<article class="farmer-card history-document-card">
        <header class="miniapp-panel-heading history-document-header">
        <button type="button" class="fc-name history-document-title history-show-details" aria-expanded="false" title="Document details"><span class="history-document-reference"><span>${escapeHtml(reference)}</span>${doc.sync_status === 'succeeded' ? '<span class="history-drive-indicator" role="img" aria-label="Stored in Drive" title="Stored in Drive"></span>' : ''}<span class="history-document-version">${kind === 'payments' ? '' : `${escapeHtml(doc.fulfillment_partner === 'ECOCONSERVE' ? 'ECO' : 'HB')} · `}v${escapeHtml(doc.version || 0)}</span></span></button>
        <span class="badge badge-${status.tone} history-document-status"><i data-lucide="${status.icon}" aria-hidden="true"></i>${escapeHtml(status.label)}</span>
        </header>
        <div class="history-document-toolbar">
        <div class="history-document-meta"><span><i data-lucide="folder-open" aria-hidden="true"></i>${escapeHtml(doc.row_count || 0)} ${Number(doc.row_count) === 1 ? 'case' : 'cases'}</span><time datetime="${escapeHtml(doc.workbook_generated_at || doc.generated_at || '')}"><i data-lucide="clock" aria-hidden="true"></i>${escapeHtml(fmtDateTime(doc.workbook_generated_at || doc.generated_at))}</time></div>
        <div class="history-document-actions" role="group" aria-label="Workbook actions">
          <button type="button" class="miniapp-compact-icon history-view-document" data-kind="${kind}" data-id="${escapeHtml(doc.id)}" data-order="${escapeHtml(doc.order_number || '')}" aria-label="${kind === 'payments' && doc.status === 'pending_review' ? 'Review payment' : 'Preview workbook'}" title="Preview workbook"><i data-lucide="eye" aria-hidden="true"></i></button>
          ${kind === 'orders' ? `<a class="miniapp-compact-icon history-open-order" href="/portal/orders/${encodeURIComponent(doc.id)}/" aria-label="Open ${escapeHtml(reference)}" title="Open order"><i data-lucide="external-link" aria-hidden="true"></i></a>` : workbook}
        </div>
        </div>
        ${syncBadge}
        ${kind === 'payments' ? physicalSignoffMarkup(doc, kind) : ''}
        ${kind === 'payments' && doc.physical_signoff?.can_replace && doc.physical_signoff?.status === 'signed_approved' ? signedScanUploadMarkup(doc, kind === 'payments' ? 'payment' : 'requisition', doc.physical_signoff.id) : ''}
        <section class="history-document-details" hidden><div class="history-document-detail-body">${doc.generated_by ? `<p>Generated by ${escapeHtml(window.MiniAppUtils?.displayName?.(doc.generated_by) || doc.generated_by)}</p>` : ''}${kind === 'payments' ? `<p>Order ${escapeHtml(doc.order_number || '-')}</p>` : `<div class="history-document-actions" aria-label="Workbook download">${workbook}</div>`}
        ${priorPhysicalSignoffsMarkup(doc)}
        ${previousVersions}
        </div></section>
      </article>`;
    }).join('');
  }
  async function loadHistory(kind = historyKind) {
    const reference = el('portal-screen')?.dataset.orderReference;
    if (reference) { await portalRequisitions.openBatchDetail(reference); return; }
    const loadVersion = ++historyLoadVersion;
    historyKind = kind;
    const target = el('history-list');
    if (!target || !isCurrentScreen('history')) return;
    if (target) target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    document.querySelectorAll('.history-kind').forEach(button => {
      button.classList.toggle('active', button.dataset.kind === kind);
      button.setAttribute('aria-pressed', String(button.dataset.kind === kind));
    });
    const partnerFilters = el('history-order-partner-filters');
    if (partnerFilters) partnerFilters.hidden = kind !== 'orders';
    const filterButton = el('history-filter-open');
    if (filterButton) {
      const filtered = kind === 'orders' && historyPartner !== 'all';
      filterButton.classList.toggle('has-active-filter', filtered);
      filterButton.setAttribute('aria-label', filtered ? `Filter document history: ${historyPartner === 'HB' ? 'HB' : 'Eco-conserve'} selected` : 'Filter document history');
    }
    partnerFilters?.querySelectorAll('[data-history-partner]').forEach(button => {
      const selected = button.dataset.historyPartner === historyPartner;
      button.classList.toggle('btn-primary', selected);
      button.classList.toggle('btn-secondary', !selected);
      button.setAttribute('aria-pressed', selected ? 'true' : 'false');
    });
    const query = new URLSearchParams({ kind });
    if (kind === 'orders' && historyPartner !== 'all') query.set('partner', historyPartner);
    const { ok, data } = await apiFetch('/document-history/?' + query.toString());
    if (loadVersion !== historyLoadVersion || !isCurrentScreen('history')) return;
    if (!ok || !data.ok) {
      if (target) target.innerHTML = '<div class="empty-state"><div class="es-title">Could not load document history</div></div>';
      return;
    }
    const documents = kind === 'payments'
      ? collapsePaymentHistoryVersions(data.documents || [])
      : (data.documents || []);
    renderDocumentHistory(documents, kind);
    window.lucide?.createIcons();
  }

  function caseHistoryUrl(farmerId, source = state.activePage) {
    return farmerId
      ? `/portal/cases/${encodeURIComponent(farmerId)}/?from=${encodeURIComponent(queueConfig[source] ? source : 'all')}`
      : '/portal/s/case_history/';
  }

  function showCaseHistorySearch() {
    const results = el('case-history-results');
    const selected = el('case-history-selected');
    if (results) results.hidden = false;
    if (selected) selected.hidden = true;
  }

  async function loadCaseHistoryFarmer(farmerId, { pushUrl = false } = {}) {
    if (!farmerId) {
      showCaseHistorySearch();
      return;
    }
    if (pushUrl) {
      navigateToUrl(caseHistoryUrl(farmerId));
      return;
    }
    const results = el('case-history-results');
    const selected = el('case-history-selected');
    const content = el('case-history-content');
    if (!selected || !content) return;
    if (results) results.hidden = true;
    selected.hidden = false;
    if (window.PortalCaseHistoryLoader?.load) {
      return window.PortalCaseHistoryLoader.load(farmerId);
    }
    const loadVersion = ++caseHistoryLoadVersion;
    const loadToken = `${loadVersion}:${farmerId}`;
    content.dataset.caseHistoryLoadToken = loadToken;
    content.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div><div class="es-sub">Loading complete case history...</div></div>';
    const ownsCurrentContent = () => (
      document.body.contains(content)
      && content.dataset.caseHistoryLoadToken === loadToken
      && currentScreenRoot()?.dataset.screen === 'case_history'
      && currentScreenRoot()?.dataset.caseFarmerId === String(farmerId)
    );
    const renderFailure = message => {
      if (!ownsCurrentContent()) return;
      content.dataset.caseHistoryLoadState = 'error';
      content.innerHTML = `<div class="batch-warning"><strong>Could not load complete case history</strong><p>${escapeHtml(message || 'Check your connection and try again.')}</p><button type="button" class="btn btn-secondary case-history-retry" data-farmer-id="${escapeHtml(farmerId)}">Retry</button></div>`;
    };
    const watchdog = window.setTimeout(() => {
      renderFailure('The case history took too long to load. Check your connection and try again.');
    }, CASE_HISTORY_WATCHDOG_MS);
    const requestOptions = canManagePortalWorkspace()
      ? { headers: { 'X-Portal-Workspace-Open-Key': newWorkspaceOpenKey() } }
      : undefined;
    try {
      const { ok, data } = await apiFetch('/farmers/' + encodeURIComponent(farmerId) + '/', requestOptions);
      if (!ownsCurrentContent()) return;
      if (!ok || !data?.ok) throw new Error(data?.error || 'Could not load case history.');
      if (!data.case360 || typeof portalFarmerSheet.renderCase360 !== 'function') {
        throw new Error('The complete case history could not be displayed.');
      }
      content.dataset.caseHistoryLoadState = 'loaded';
      portalFarmerSheet.renderCase360(data.case360, content);
    } catch (error) {
      renderFailure(error.message);
    } finally {
      window.clearTimeout(watchdog);
    }
  }

  async function searchCaseHistory(query) {
    const target = el('case-history-results');
    if (!target) return;
    const normalized = String(query || '').trim();
    if (!normalized) {
      target.innerHTML = '<div class="empty-state"><div class="es-title">Enter a search term</div><div class="es-sub">Use a customer name, telephone number, or national ID.</div></div>';
      return;
    }
    showCaseHistorySearch();
    target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    const { ok, data } = await apiFetch('/farmers/?search=' + encodeURIComponent(normalized));
    if (!isCurrentScreen('case_history')) return;
    if (!ok || !data?.ok) {
      target.innerHTML = `<div class="batch-warning">${escapeHtml(data?.error || 'Could not search cases.')}</div>`;
      return;
    }
    const farmers = data.farmers || [];
    target.innerHTML = farmers.length ? farmers.map(farmer => `
      <article class="farmer-card case-history-result">
        <div class="fc-top"><div><div class="fc-name">${escapeHtml(farmer.customer_name || 'Unnamed customer')}</div><div class="fc-sub">${escapeHtml(farmer.national_id || 'No ID')} | ${window.PortalMiniAppHelpers.phoneLink(farmer.primary_phone)}</div></div></div>
        <div class="fc-sub">${escapeHtml(locationText(farmer))}</div>
        <button type="button" class="btn btn-primary case-history-open" data-farmer-id="${escapeHtml(farmer.id)}">Open Case History</button>
      </article>`).join('') : '<div class="empty-state"><div class="es-title">No matching cases</div><div class="es-sub">Check the spelling, telephone number, or national ID.</div></div>';
  }

  function loadCaseHistory() {
    const farmerId = document.getElementById('portal-screen')?.dataset.caseFarmerId;
    if (farmerId) return loadCaseHistoryFarmer(farmerId);
    showCaseHistorySearch();
    return Promise.resolve();
  }

  // Page router
  function loadPage(page) {
    if (page === 'fca') return window.PortalFca.load();
    if (page === 'legacy') return window.PortalLegacyImporter.init();
    if (page === 'dashboard') return loadDashboard();
    if (page === 'performance') return loadPortalPerformance();
    if (page === 'hb_actions' && portalHbActions.load) return portalHbActions.load();
    if (page === 'invoices' && portalInvoices.load) return portalInvoices.load(1);
    if (page === 'history') return loadHistory();
    if (page === 'case_history') return loadCaseHistory();
    if ((page === 'payments' || page === 'payment_approvals') && portalPayments.load) return portalPayments.load();
    if (page === 'imports' && portalImports.load) return portalImports.load();
    if (page === 'farmup' && portalFarmUp.load) return portalFarmUp.load();
    else if (page === 'reports' && portalReports.load) {
      if (!state.reportSessionKey) return loadMeta().then(ready => {
        if (!ready || !state.reportSessionKey) throw new Error('Report access could not be loaded. Retry this page.');
        return loadPage(page);
      });
      return portalReports.load({
        tg,
        sessionKey: state.reportSessionKey,
        canManage: hasCapability('portal.reports.manage'),
      });
    }
    if (page === 'settings') return loadPortalSettings(true);
    if (queueConfig[page]) return loadQueue(page, state.pages[page] || 1).then(async () => {
      const actionCase = new URLSearchParams(window.location.search).get('action_case');
      if (actionCase) {
        const cleaned = new URL(window.location.href);
        cleaned.searchParams.delete('action_case');
        window.history.replaceState(window.history.state, '', cleaned.href);
      }
      if (actionCase && ['jbl', 'credit', 'final'].includes(page) && isCurrentScreen(page)) return openQueueCase({id:actionCase}, page);
    });
    throw new Error(`No loader is registered for ${page}.`);
  }

  function populatePortalSettingScreens(screens, selected) {
    const select = el('portal-preference-default-screen');
    if (!select) return;
    select.replaceChildren();
    const defaultOption = document.createElement('option');
    defaultOption.value = '';
    defaultOption.textContent = 'Role default';
    select.appendChild(defaultOption);
    (screens || []).forEach((screen) => {
      const option = document.createElement('option');
      option.value = screen.key;
      option.textContent = screen.label;
      select.appendChild(option);
    });
    select.value = selected || '';
  }

  function populatePortalSettingSelect(id, items, selected, emptyLabel) {
    const select = el(id);
    if (!select) return;
    select.replaceChildren();
    const empty = document.createElement('option');
    empty.value = '';
    empty.textContent = emptyLabel;
    select.appendChild(empty);
    (items || []).forEach((item) => {
      const option = document.createElement('option');
      option.value = item.value ?? item.key ?? item;
      option.textContent = item.label ?? item.value ?? item;
      select.appendChild(option);
    });
    select.value = selected || '';
  }

  function delegationDateTimeValue(hoursFromNow = 8) {
    const date = new Date(Date.now() + hoursFromNow * 60 * 60 * 1000);
    date.setMinutes(date.getMinutes() - date.getTimezoneOffset());
    return date.toISOString().slice(0, 16);
  }

  function delegationMarkup(item, history = false) {
    const scope = [item.branch || 'All branches', item.product || 'All products'].join(' · ');
    const activity = history
      ? (item.revoked_at ? `Revoked ${fmtDateTime(item.revoked_at)}` : `Expired ${fmtDateTime(item.expires_at)}`)
      : `Ends ${fmtDateTime(item.expires_at)}`;
    const revokeForm = history ? '' : `<form class="portal-delegation-revoke-form" data-delegation-id="${escapeHtml(item.id)}">
      <label class="sr-only" for="delegation-revoke-${escapeHtml(item.id)}">Reason for revoking delegation</label>
      <input id="delegation-revoke-${escapeHtml(item.id)}" name="reason" maxlength="2000" required placeholder="Reason for revoking">
      <button class="btn btn-secondary" type="submit">Revoke</button>
    </form>`;
    return `<article class="portal-delegation-row${history ? ' is-history' : ''}">
      <div><strong>${escapeHtml(item.delegate)} · ${escapeHtml(item.gate_label)}</strong>
        <span>${escapeHtml(scope)} · ${escapeHtml(activity)}</span>
        <span>Granted by ${escapeHtml(item.authorized_by)}: ${escapeHtml(item.reason || 'No reason recorded.')}</span>
        ${item.revocation_reason ? `<span>Revocation: ${escapeHtml(item.revocation_reason)}</span>` : ''}
      </div>${revokeForm}
    </article>`;
  }

  function renderPortalHealth(target, health, canManageMaintenance = false) {
    const labels = {
      database: 'Database',
      requisition_template: 'Order template',
      payment_template: 'Payment template',
      order_storage: 'Order storage',
      payment_storage: 'Payment storage',
    };
    const checks = Object.entries(health.checks || {}).map(([key, value]) => `<div class="portal-health-check${value === 'ok' ? '' : ' is-degraded'}"><strong>${escapeHtml(labels[key] || key)}</strong><span>${escapeHtml(value === 'ok' ? 'Ready' : value === 'missing' ? 'Needs configuration' : 'Retry needed')}</span></div>`).join('');
    const retryCount = Number(health.due_order_retries || 0) + Number(health.due_payment_retries || 0);
    const repairHelp = document.createElement('div');
    repairHelp.className = 'portal-health-repair-help';
    for (const [key, value] of Object.entries(health.checks || {})) {
      if (value === 'ok') continue;
      const row = document.createElement('p');
      row.textContent = key === 'requisition_template' ? 'Ask an administrator to activate a validated order template in Django Admin → Requisition templates.'
        : key === 'payment_template' ? 'Ask an administrator to activate a validated payment template in Django Admin → Payment document templates.'
        : key === 'database' ? 'The app cannot reach its database. Contact IT with the support reference; do not submit the record again.'
        : 'Open App status above to check the saved document and retry its storage update.';
      if (![...repairHelp.children].some(node => node.textContent === row.textContent)) repairHelp.append(row);
    }
    if (repairHelp.childElementCount) {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'btn btn-secondary';
      button.textContent = 'Check app status';
      button.addEventListener('click', () => {
        const status = el('portal-recovery');
        status?.scrollIntoView({block:'start',behavior:'smooth'});
        status?.querySelector('[data-check]')?.click();
        status?.querySelector('[data-check]')?.focus({preventScroll:true});
      });
      repairHelp.append(button);
    }
    const status = String(health.status || 'down');
    const maintenanceMode = health.maintenance?.mode || 'live';
    const statusCopy = {
      live: 'Live — Portal is ready for normal work.',
      maintenance: `Under maintenance — staff can view records but new changes are paused.${health.maintenance?.reason ? ` ${health.maintenance.reason}` : ''}`,
      degraded: `Some document operations need attention${retryCount ? ` (${retryCount} retry${retryCount === 1 ? '' : 'ies'} due)` : ''}.`,
      down: 'Portal readiness could not be confirmed. Do not submit a new change until it is checked.',
    }[status] || 'System readiness could not be confirmed.';
    const maintenanceControls = canManageMaintenance ? `<form class="portal-maintenance-form" data-portal-maintenance-form>
      <h3>Maintenance mode</h3><p>Under maintenance keeps Portal readable and pauses new writes. Existing requests already in progress can finish.</p>
      <label>Mode<select name="mode"><option value="live"${maintenanceMode !== 'maintenance' ? ' selected' : ''}>Live</option><option value="maintenance"${maintenanceMode === 'maintenance' ? ' selected' : ''}>Under maintenance</option></select></label>
      <label class="maintenance-reason">Reason<textarea name="reason" maxlength="500" placeholder="Required when pausing new Portal changes">${escapeHtml(health.maintenance?.reason || '')}</textarea></label>
      <button type="submit" class="btn btn-secondary">Save maintenance mode</button>
    </form>` : '';
    target.innerHTML = `<div class="portal-readiness-heading status-${escapeHtml(status)}"><span class="portal-status-pulse" aria-hidden="true"></span><div><h2>System readiness</h2><p>${escapeHtml(statusCopy)}</p></div></div><details class="portal-readiness-details"${status !== 'live' ? ' open' : ''}><summary>Checks <span>${Object.values(health.checks || {}).filter(value => value !== 'ok').length} need attention</span></summary><div class="portal-health-grid">${checks}</div>${maintenanceControls}</details>`;
    if (repairHelp.childElementCount) target.querySelector('.portal-readiness-details')?.append(repairHelp);
    const form = target.querySelector('[data-portal-maintenance-form]');
    form?.addEventListener('submit', async (event) => {
      event.preventDefault();
      const button = form.querySelector('button[type="submit"]');
      const mode = form.elements.mode?.value || 'live';
      const reason = String(form.elements.reason?.value || '').trim();
      if (mode === 'maintenance' && !reason) {
        showToast('Enter a reason before putting Portal into maintenance mode.', 'error');
        return;
      }
      setButtonLoading(button, true, 'Saving');
      try {
        const result = await portalApi.postJson('/health/maintenance/', { mode, reason }, tg);
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Maintenance mode could not be updated.');
        showToast(mode === 'maintenance' ? 'Portal is now read-only for staff.' : 'Portal is live again.', 'success');
        await renderPortalOperations({ health: true, maintenance: true });
      } catch (error) {
        showToast(error.message || 'Maintenance mode could not be updated.', 'error');
      } finally {
        setButtonLoading(button, false);
      }
    });
  }

  function renderPortalDelegations(target, payload) {
    const delegates = payload.delegates || [];
    const gates = payload.gates || [];
    state.portalDelegationOptions = payload;
    target.innerHTML = `<h2>Temporary approval delegation</h2><p>Head of Rural can cover one approval gate temporarily. A reason, exact scope, and expiry are mandatory.</p>
      <form id="portal-delegation-form" class="portal-delegation-form">
        <label>Delegate<select id="portal-delegation-delegate" required><option value="">Choose staff member</option>${delegates.map(item => `<option value="${escapeHtml(item.id)}">${escapeHtml(item.label)}</option>`).join('')}</select></label>
        <label>Approval gate<select id="portal-delegation-gate" required><option value="">Choose approval gate</option>${gates.map(item => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`).join('')}</select></label>
        <label>Branch<select id="portal-delegation-branch" disabled><option value="">Choose delegate first</option></select></label>
        <label>Expires at<input id="portal-delegation-expiry" type="datetime-local" required value="${delegationDateTimeValue()}" max="${delegationDateTimeValue(14 * 24)}"></label>
        <label class="delegation-reason">Reason<textarea id="portal-delegation-reason" maxlength="2000" required placeholder="For example: annual leave cover"></textarea></label>
        <div class="form-actions"><button id="portal-create-delegation" class="btn btn-primary" type="submit">Grant temporary authority</button></div>
      </form>
      <div class="portal-delegation-list"><h3>Active delegations</h3>${payload.active?.length ? payload.active.map(item => delegationMarkup(item)).join('') : '<p class="portal-delegation-empty">No active temporary delegations.</p>'}</div>
      ${payload.history?.length ? `<details class="history-previous-versions"><summary>Recent expired or revoked delegations</summary><div class="portal-delegation-list">${payload.history.map(item => delegationMarkup(item, true)).join('')}</div></details>` : ''}
    `;
  }

  function populateDelegationBranchChoices() {
    const delegateSelect = el('portal-delegation-delegate');
    const branchSelect = el('portal-delegation-branch');
    if (!delegateSelect || !branchSelect) return;
    const candidate = (state.portalDelegationOptions?.delegates || []).find(item => String(item.id) === String(delegateSelect.value));
    branchSelect.replaceChildren();
    if (!candidate) {
      branchSelect.disabled = true;
      const option = document.createElement('option');
      option.value = '';
      option.textContent = 'Choose delegate first';
      branchSelect.appendChild(option);
      return;
    }
    branchSelect.disabled = false;
    if (candidate.all_branches) {
      const allOption = document.createElement('option');
      allOption.value = '';
      allOption.textContent = 'All branches';
      branchSelect.appendChild(allOption);
    }
    (candidate.branches || []).forEach((branch) => {
      const option = document.createElement('option');
      option.value = branch;
      option.textContent = branch;
      branchSelect.appendChild(option);
    });
    if (!candidate.all_branches && candidate.branches?.length === 1) branchSelect.value = candidate.branches[0];
  }

  async function loadApprovalDelegations() {
    const target = el('portal-approval-delegation-content');
    if (!target || !hasCapability('portal.approval.delegation.authorize')) return;
    if (el('portal-approval-delegation')) el('portal-approval-delegation').hidden = false;
    target.innerHTML = '<p class="portal-approval-controls-loading">Loading temporary approval cover…</p>';
    try {
      const { ok, data } = await apiFetch('/settings/delegations/');
      if (!ok || !data?.ok) throw new Error(data?.error || 'Temporary approval cover could not be loaded.');
      renderPortalDelegations(target, data.data || {});
    } catch (error) {
      target.innerHTML = `<p class="portal-approval-controls-loading">${escapeHtml(error.message || 'Temporary approval cover could not be loaded.')}</p>`;
    }
  }

  async function renderPortalOperations(operations) {
    const target = el('portal-settings-operations');
    if (!target) return;
    target.replaceChildren();
    const tasks = [];
    if (operations?.health) {
      const healthTarget = document.createElement('div');
      healthTarget.className = 'portal-operation-card';
      healthTarget.innerHTML = '<h2>System readiness</h2><p>Checking templates and document storage…</p>';
      target.appendChild(healthTarget);
      tasks.push(apiFetch('/health/').then(({ ok, data }) => {
        if (!ok || !data.ok) throw new Error(data.error || 'System readiness could not be loaded.');
        renderPortalHealth(healthTarget, data, Boolean(operations?.maintenance));
      }).catch(error => { healthTarget.innerHTML = `<div class="portal-readiness-heading status-down"><span class="portal-status-pulse" aria-hidden="true"></span><div><h2>System readiness</h2><p>${escapeHtml(error.message || 'Portal readiness could not be loaded.')}</p></div></div>`; }));
    }
    await Promise.all(tasks);
  }

  async function loadPortalSettings(loadOperations = false) {
    window.MiniAppRecovery?.mount(el('portal-recovery'), {
      variant: 'portal',
      prefix: '/api/portal/',
      load: async page => { const result = await apiFetch(`/settings/recovery/?page=${page}`); if (!result.ok) throw new Error(result.data?.error || 'App status could not be loaded.'); return result.data; },
      request: (endpoint, payload) => portalApi.postJson(endpoint.slice('/api/portal'.length), payload, tg),
      afterRetry: () => portalApi.wakePublicationPump(),
      notify: showToast,
    });
    const { ok, data } = await apiFetch('/settings/');
    if (!ok || !data.ok) throw new Error(data.error || 'Portal settings could not be loaded.');
    const personal = data.data?.personal || {};
    state.personalPreference = personal;
    window.MiniAppTableLayouts?.configure(data.data?.table_catalogue, personal.table_layouts);
    window.MiniAppTableLayouts?.mount(el('portal-table-layouts'), {
      load: async () => {const result = await apiFetch('/settings/'); if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Layouts could not load.'); return result.data.data;},
      save: async payload => {const result = await portalApi.postJson('/settings/', payload, tg); if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Layout could not save.'); return result.data.data;},
    });
    state.portalSettings = data.data || {};
    const reportEmail = data.data?.report_email || {};
    if (reportEmail.allowed) window.MiniAppReportEmailSettings?.mount(el('portal-report-email-manager'), async payload => {
      const result = await portalApi.postJson('/settings/reports/', payload, tg);
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not load or save report settings.');
      return result.data;
    });
    if (el('portal-report-email-settings')) el('portal-report-email-settings').hidden = !reportEmail.allowed;
    if (el('portal-report-email-send')) el('portal-report-email-send').disabled = !reportEmail.enabled || !reportEmail.active_schedules;
    if (el('portal-report-email-status')) el('portal-report-email-status').textContent = !reportEmail.enabled ? 'IT must configure email delivery first.' : `${reportEmail.active_schedules || 0} active schedule(s)`;
    if (utils.renderSettingsAccount) utils.renderSettingsAccount(el('portal-settings-account'), data.data?.account || {});
    if (el('portal-settings-release')) el('portal-settings-release').textContent = data.data?.account?.app_release || 'Current release';
    populatePortalSettingScreens(data.data?.screens || [], personal.default_screen);
    populatePortalSettingSelect('portal-preference-default-queue', data.data?.queues || [], personal.default_filters?.queue, 'Use landing screen');
    if (el('portal-preference-compact-cards')) el('portal-preference-compact-cards').checked = Boolean(personal.compact_cards);
    document.body.classList.toggle('portal-compact-cards', Boolean(personal.compact_cards));
    applyWorkspaceVisibility();
    if (loadOperations && data.data?.operations?.payment_packages) {
      window.PortalPackages?.init({apiFetch, setButtonLoading, showToast, state});
    }
    if (loadOperations) window.PortalAlerts?.mount({apiFetch, escapeHtml, showToast,
      post: payload => portalApi.postJson('/settings/reminders/', payload, tg)});
    if (loadOperations && hasCapability('portal.approval.delegation.authorize')) {
      await loadApprovalDelegations();
    }
    if (loadOperations && data.data?.operations_settings) {
      await renderPortalOperations(data.data?.operations || {});
      if (data.data?.operations?.payment_sequence) await portalPayments.loadSequence?.();
      if (data.data?.operations?.requisition_sequence) await portalRequisitions.loadSequence?.();
      if (data.data?.operations?.tat_targets) await loadPortalTatTargets();
    }
    return personal;
  }

  let pendingReportEmailKey = '';
  async function checkPortalReportDelivery(ids, button, pass=0) {
    try {
      const result=await portalApi.postJson('/settings/reports/', {action:'status',delivery_ids:ids}, tg);
      if(!result.ok||!result.data?.ok)throw new Error('Could not check delivery.');
      const rows=result.data.data?.deliveries||[];
      const pending=rows.some(row=>['queued','processing','retry'].includes(row.status));
      const issues=[...new Set(rows.filter(row=>row.issue).map(row=>row.issue))];
      const accepted=rows.filter(row=>['accepted','delivered'].includes(row.status)).length;
      const message=issues.length?issues.join(' · '):pending?'Sending reports…':`${accepted} report email(s) accepted by the email provider.`;
      if(el('portal-report-email-status'))el('portal-report-email-status').textContent=message;
      if(pending&&pass<20){window.setTimeout(()=>checkPortalReportDelivery(ids,button,pass+1),3000);return;}
      if(!pending&&rows.length&&rows.every(row=>['accepted','delivered','skipped'].includes(row.status)))pendingReportEmailKey='';
      delete button.dataset.reportSending;button.disabled=false;
    } catch(error) {
      if(el('portal-report-email-status'))el('portal-report-email-status').textContent='Could not check delivery. Refresh before sending another copy.';
      delete button.dataset.reportSending;button.disabled=false;
    }
  }
  document.addEventListener('click', async event => {
    const button = event.target.closest('#portal-report-email-send');
    if (!button || button.disabled) return;
    if (!window.confirm('Send all active report schedules in your scope to their approved recipients?')) return;
    pendingReportEmailKey = pendingReportEmailKey || window.crypto.randomUUID();
    button.disabled = true;
    try {
      const result = await portalApi.postJson('/settings/reports/send/', { client_request_id: pendingReportEmailKey }, tg);
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not queue report emails.');
      if(!result.data.delivery_ids?.length)pendingReportEmailKey = '';
      const message = result.data.message || 'Report emails queued.';
      if (el('portal-report-email-status')) el('portal-report-email-status').textContent = message;
      showToast(message, 'success');
      if(result.data.delivery_ids?.length){button.dataset.reportSending='true';checkPortalReportDelivery(result.data.delivery_ids,button);}
    } catch (error) {
      // Preserve the action key when the response is lost: retry reserves the
      // same deliveries rather than disclosing the same report twice.
      showToast(error.message || 'Could not queue report emails.', 'error');
    } finally {
      if(button.dataset.reportSending!=='true')button.disabled = false;
    }
  });

  function renderPortalTatTargets(targets) {
    const panel = el('portal-tat-target-settings');
    const stages = el('portal-tat-stage-targets');
    if (!panel || !stages) return;
    panel.hidden = false;
    if (el('portal-tat-overall-target')) el('portal-tat-overall-target').value = targets.overall_minutes ?? '';
    stages.innerHTML = (targets.stages || []).map(stage => `<label>${escapeHtml(stage.label)}<input type="number" min="1" inputmode="numeric" data-portal-tat-stage="${escapeHtml(stage.key)}" value="${escapeHtml(stage.target_minutes ?? '')}" placeholder="Optional minutes"></label>`).join('');
    if (el('portal-tat-target-settings-summary')) el('portal-tat-target-settings-summary').textContent = `${targets.overall_minutes ? targets.overall_minutes + ' min overall' : 'Overall unset'} · ${(targets.stages || []).length} stages`;
    if (el('portal-tat-target-status')) el('portal-tat-target-status').textContent = 'Targets are saved per new stage start.';
  }

  async function loadPortalTatTargets() {
    const { ok, data } = await apiFetch('/settings/tat-targets/');
    if (!ok || !data.ok) throw new Error(data.error || 'Portal TAT targets could not be loaded.');
    renderPortalTatTargets(data.data || {});
  }

  async function savePortalTatTargets(form) {
    const stages = {};
    form.querySelectorAll('[data-portal-tat-stage]').forEach(input => {
      stages[input.dataset.portalTatStage] = input.value.trim();
    });
    const payload = { overall_minutes: el('portal-tat-overall-target')?.value.trim() || '', stages };
    const { ok, data } = await apiFetch('/settings/tat-targets/', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    });
    if (!ok || !data.ok) throw new Error(data.error || 'Portal TAT targets could not be saved.');
    renderPortalTatTargets(data.data || {});
    showToast('Portal TAT targets saved. New stages will use them.', 'success');
  }

  function newWorkspaceOpenKey() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID();
    return 'portal-open-' + Date.now() + '-' + Math.random().toString(36).slice(2);
  }

  function workspaceCaseMarkup(item, { pinAction = false } = {}) {
    const meta = [item.branch, String(item.workflow_state || '').replace(/_/g, ' ')].filter(Boolean).join(' · ');
    const action = pinAction
      ? '<button type="button" class="workspace-toggle-pin" data-farmer-id="' + escapeHtml(item.farmer_id) + '">Unpin</button>'
      : '<button type="button" class="workspace-toggle-pin workspace-primary" data-farmer-id="' + escapeHtml(item.farmer_id) + '">Pin</button>';
    return '<article class="portal-workspace-item"><button type="button" class="portal-workspace-item-main workspace-open-case" data-farmer-id="' + escapeHtml(item.farmer_id) + '"><strong>' + escapeHtml(item.customer_name || 'Unnamed customer') + '</strong><span>' + escapeHtml(meta || 'Open case') + '</span></button><div class="portal-workspace-item-actions">' + action + '</div></article>';
  }

  function workspaceSelectOptions(items, selected, blankLabel) {
    const rows = blankLabel ? [{ key: '', label: blankLabel }, ...(items || [])] : (items || []);
    return rows.map(item => {
      const key = String(item?.key ?? item?.value ?? item ?? '');
      const label = String(item?.label ?? item ?? key);
      return '<option value="' + escapeHtml(key) + '"' + (key === String(selected || '') ? ' selected' : '') + '>' + escapeHtml(label) + '</option>';
    }).join('');
  }

  function workspaceEditFormMarkup(view) {
    const settings = state.portalSettings || {};
    const filters = view.filters || {};
    return '<form class="portal-workspace-edit-form" data-view-id="' + escapeHtml(view.id) + '" hidden>'
      + '<label>View name<input name="name" maxlength="60" required value="' + escapeHtml(view.name) + '"></label>'
      + '<label>Screen<select name="screen">' + workspaceSelectOptions(settings.screens || [], view.screen) + '</select></label>'
      + '<label>Queue<select name="queue">' + workspaceSelectOptions(settings.queues || [], view.queue, 'Use screen') + '</select></label>'
      + '<label>Branch<select name="branch">' + workspaceSelectOptions(settings.branches || [], filters.branch, 'All permitted branches') + '</select></label>'
      + '<label>Order<select name="ordering">' + workspaceSelectOptions([{ key: 'queue_default', label: 'Queue default' }, { key: 'newest', label: 'Newest first' }], view.ordering) + '</select></label>'
      + '<div class="portal-workspace-edit-actions"><button type="submit" class="workspace-primary">Save view</button><button type="button" class="workspace-cancel-edit">Cancel</button></div>'
      + '</form>';
  }

  function workspaceViewMarkup(view, { settings = false } = {}) {
    const destination = view.queue || view.screen || 'Portal';
    const stateLabel = view.available ? destination.replace(/_/g, ' ') : 'Unavailable';
    const notice = view.available ? '' : '<span>' + escapeHtml(view.unavailable_reason || 'This view is no longer available to your Portal access.') + '</span>';
    let actions = '';
    if (settings) {
      actions = '<button type="button" class="workspace-open-view workspace-primary" data-view-id="' + escapeHtml(view.id) + '"' + (view.available ? '' : ' disabled') + '>Open</button>'
        + '<button type="button" class="workspace-set-startup" data-view-id="' + escapeHtml(view.id) + '"' + (view.available || view.is_startup ? '' : ' disabled') + '>' + (view.is_startup ? 'Startup' : 'Set startup') + '</button>'
        + '<button type="button" class="workspace-edit-view" data-view-id="' + escapeHtml(view.id) + '">Edit</button>'
        + '<button type="button" class="workspace-delete-view" data-view-id="' + escapeHtml(view.id) + '">Delete</button>';
    } else if (view.available) {
      actions = '<button type="button" class="workspace-open-view workspace-primary" data-view-id="' + escapeHtml(view.id) + '">Open</button>';
    }
    return '<article class="portal-workspace-item' + (view.available ? '' : ' is-unavailable') + '"><div class="portal-workspace-item-main"><strong>' + escapeHtml(view.name) + (view.is_startup ? ' · Startup' : '') + '</strong><span>' + escapeHtml(stateLabel) + ' · ' + escapeHtml(view.ordering === 'newest' ? 'Newest first' : 'Queue default') + '</span>' + notice + '</div><div class="portal-workspace-item-actions">' + actions + '</div>' + (settings ? workspaceEditFormMarkup(view) : '') + '</article>';
  }

  function renderPortalWorkspace() {
    if (!canManagePortalWorkspace()) {
      const dashboard = el('portal-workspace-dashboard');
      if (dashboard) dashboard.hidden = true;
      return;
    }
    const workspace = state.workspace;
    if (!workspace) return;
    const dashboard = el('portal-workspace-dashboard');
    const summary = workspace.summary || {};
    if (dashboard) {
      dashboard.hidden = false;
      const defaultCount = summary.default_view_count == null ? '—' : String(summary.default_view_count);
      const summaryTarget = el('portal-workspace-summary');
      if (summaryTarget) {
        summaryTarget.innerHTML = [
          [defaultCount, summary.default_view_label || 'Portal default'],
          [String(summary.overdue_count || 0), 'Overdue visible'],
          [String(summary.pinned_count || 0), 'Pinned cases'],
          [String(summary.recent_count || 0), 'Recent cases'],
        ].map(item => '<div class="portal-workspace-summary-item"><strong>' + escapeHtml(item[0]) + '</strong><span>' + escapeHtml(item[1]) + '</span></div>').join('');
      }
      const pins = workspace.pinned || [];
      const recents = workspace.recent || [];
      const pinTarget = el('portal-workspace-pins');
      const recentTarget = el('portal-workspace-recents');
      const viewTarget = el('portal-workspace-dashboard-views');
      if (pinTarget) pinTarget.innerHTML = pins.length ? pins.map(item => workspaceCaseMarkup(item, { pinAction: true })).join('') : '<p class="portal-workspace-empty">Pin an open case to keep it here.</p>';
      if (recentTarget) recentTarget.innerHTML = recents.length ? recents.map(item => workspaceCaseMarkup(item)).join('') : '<p class="portal-workspace-empty">Recently opened cases appear here.</p>';
      if (viewTarget) {
        const availableViews = (workspace.views || []).filter(view => view.available).slice(0, 3);
        viewTarget.innerHTML = availableViews.length ? availableViews.map(view => workspaceViewMarkup(view)).join('') : '';
      }
    }
    const settingsTarget = el('portal-workspace-saved-views');
    if (settingsTarget) {
      const views = workspace.views || [];
      settingsTarget.innerHTML = views.length ? views.map(view => workspaceViewMarkup(view, { settings: true })).join('') : '<p class="portal-workspace-empty">No saved views yet. Open a queue, choose your filters, then save it here.</p>';
    }
    if (el('portal-workspace-view-order')) el('portal-workspace-view-order').value = state.workspaceOrdering || 'queue_default';
  }

  async function loadPortalWorkspace({ includeSummary = false } = {}) {
    if (!canManagePortalWorkspace()) {
      applyWorkspaceVisibility();
      return null;
    }
    const { ok, data } = await apiFetch(includeSummary ? '/workspace/?summary=1' : '/workspace/');
    if (!ok || !data?.ok) throw new Error(data?.error || 'Workspace could not be loaded.');
    state.workspace = data.data || {};
    renderPortalWorkspace();
    return state.workspace;
  }

  function applyWorkspaceView(view) {
    if (!view?.available) {
      showToast(view?.unavailable_reason || 'This saved view is unavailable.', 'error');
      return;
    }
    state.workspaceOrdering = view.ordering === 'newest' ? 'newest' : 'queue_default';
    state.filters.branch = String(view.filters?.branch || '');
    const destination = String(view.queue || view.screen || '');
    if (!destination || !hasCapability(PAGE_CAPABILITIES[destination])) {
      showToast('This saved view is no longer available to your Portal access.', 'error');
      return;
    }
    rememberPortalUi();
    navigateTo(destination);
  }

  function currentWorkspaceViewPayload() {
    const queue = queueConfig[state.activePage] ? state.activePage : '';
    return {
      name: el('portal-workspace-view-name')?.value || '',
      screen: state.activePage || 'dashboard',
      queue,
      filters: {
        branch: state.filters.branch || '',
        status: '',
      },
      ordering: el('portal-workspace-view-order')?.value || state.workspaceOrdering || 'queue_default',
    };
  }

  function appendWorkspacePinControl(farmer) {
    if (!canManagePortalWorkspace()) return;
    const footer = el('sheet-footer');
    if (!footer || !farmer?.id) return;
    footer.querySelector('.workspace-toggle-pin')?.remove();
    const pinned = Boolean((state.workspace?.pinned || []).some(item => String(item.farmer_id) === String(farmer.id)));
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary workspace-toggle-pin';
    button.dataset.farmerId = farmer.id;
    button.textContent = pinned ? 'Unpin case' : 'Pin case';
    footer.prepend(button);
  }
  // Bootstrap
  async function init() {
    configureHtmx();
    if (!await loadMeta()) {
      const screen = el('portal-screen');
      if (screen) {
        screen.innerHTML = '<section class="shell-error" role="alert"><h2>Portal could not load</h2><p>We could not check your access or load this screen. Check your connection and try again.</p><button type="button" class="btn btn-secondary" id="portal-startup-retry">Retry</button></section>';
        el('portal-startup-retry')?.addEventListener('click', () => window.location.reload());
      }
      return;
    }
    const launch = /^case_([a-f0-9]{8})([a-f0-9]{4})([a-f0-9]{4})([a-f0-9]{4})([a-f0-9]{12})$/i.exec(tg?.initDataUnsafe?.start_param || '');
    if (launch && location.pathname === '/portal/') {
      location.replace(caseHistoryUrl(launch.slice(1).join('-'), 'all'));
      return;
    }
    portalApi.startPublicationPump?.(tg);
    loadPortalNotifications().catch(() => {});
    await portalRequisitions.restoreSelection?.();
    try { await loadPortalSettings(); } catch (_) { /* Settings are non-critical to opening the workflow. */ }
    if (canManagePortalWorkspace()) {
      try { await loadPortalWorkspace(); } catch (_) { /* Workspace is optional convenience data. */ }
    }
    const runtime = window.MiniAppRuntime;
    if (runtime?.createVisibleInterval) {
      runtime.createVisibleInterval(loadMeta, 60000, { immediateOnResume: true });
      runtime.createVisibleInterval(() => loadPortalNotifications().catch(() => {}), 60000, { immediateOnResume: true });
      runtime.createVisibleInterval(function () {
        if (!state.lastRefreshedAt || Date.now() - state.lastRefreshedAt < 30000) return;
        if (state.activePage === 'dashboard') return loadDashboard({ skipIfBusy: true });
        if (queueConfig[state.activePage]) {
          if (hasActiveNotificationQueueFocus(state.activePage)) return;
          return loadQueue(state.activePage, state.pages[state.activePage] || 1, { preserveView: true, skipIfBusy: true });
        }
      }, 60000, { immediateOnResume: true });
      runtime.createVisibleInterval(updatePortalContext, 10000, { immediateOnResume: true });
    } else {
      window.setInterval(loadMeta, 60000);
      window.setInterval(updatePortalContext, 10000);
    }
    const shellScreen = document.getElementById('portal-screen')?.dataset.screen || 'dashboard';
    const isRootLanding = /\/portal\/?$/.test(window.location.pathname);
    const savedFilters = state.personalPreference?.default_filters || {};
    const startupView = isRootLanding ? state.workspace?.startup_view : null;
    if (startupView) state.workspaceOrdering = startupView.ordering === 'newest' ? 'newest' : 'queue_default';
    const savedQueue = isRootLanding ? String(startupView?.queue || savedFilters.queue || '') : '';
    const requestedPage = savedQueue && hasCapability(PAGE_CAPABILITIES[savedQueue])
      ? savedQueue
      : (isRootLanding && (startupView?.screen || state.personalPreference?.default_screen)
        ? (startupView?.screen || state.personalPreference.default_screen)
        : shellScreen);
    const initialPage = hasCapability(PAGE_CAPABILITIES[requestedPage])
      ? requestedPage : firstPermittedPage();
    if (!initialPage) {
      document.getElementById('portal-screen').innerHTML = '<section class="shell-error" role="alert"><h2>Access not configured</h2><p>Ask an administrator to assign a Portal role and capability.</p></section>';
      return;
    }
    // A cold `/portal/` visit may honour the user's authorised landing
    // preference, but every explicit Portal URL wins over stale browser UI
    // state. This keeps deep links and Telegram Back deterministic.
    if (initialPage !== shellScreen) {
      navigateTo(initialPage);
      return;
    }
    const shellSignature = routeSignature(shellScreen);
    const alreadyActivated = lastShellScreen === shellSignature;
    lastShellScreen = shellSignature;
    switchPage(shellScreen);
    if (!alreadyActivated) {
      const loaded = runScreenLoader(shellScreen);
      if (shellScreen === 'jbl' && new URLSearchParams(window.location.search).get('create') === '1'
          && hasCapability('portal.jbl_lead.create')) {
        Promise.resolve(loaded).then(() => {
          const params = new URLSearchParams(window.location.search);
          params.delete('create');
          window.history.replaceState(window.history.state, '', window.location.pathname + (params.size ? `?${params}` : ''));
          portalFarmerSheet.openNewJblLeadSheet?.();
        });
      }
    }
    if (window.lucide) {
      window.lucide.createIcons();
    }
  }

  function updateBatchPanel() {
    if (portalRequisitions.updateBatchPanel) {
      portalRequisitions.updateBatchPanel();
    }
  }

  document.addEventListener('click', async event => {
    const dormantWorkspaceControl = event.target.closest(
      '[data-portal-workspace], .workspace-manage, .workspace-clear-recents, '
      + '.workspace-open-case, .workspace-toggle-pin, .workspace-open-view, '
      + '.workspace-set-startup, .workspace-edit-view, .workspace-cancel-edit, '
      + '.workspace-delete-view'
    );
    if (dormantWorkspaceControl && !PORTAL_WORKSPACE_UI_ENABLED) {
      event.preventDefault();
      return;
    }
    const manageWorkspaceButton = event.target.closest('.workspace-manage');
    if (manageWorkspaceButton) {
      event.preventDefault();
      if (!canManagePortalWorkspace()) return;
      navigateTo('settings');
      return;
    }
    const clearRecentsButton = event.target.closest('.workspace-clear-recents');
    if (clearRecentsButton) {
      event.preventDefault();
      setButtonLoading(clearRecentsButton, true, 'Clearing');
      portalApi.postJson('/workspace/recents/clear/', {}, tg)
        .then(result => {
          if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not clear recently opened cases.');
          return loadPortalWorkspace();
        })
        .then(() => showToast('Recently opened cases were cleared from this workspace.', 'success'))
        .catch(error => showToast(error.message || 'Could not clear recently opened cases.', 'error'))
        .finally(() => setButtonLoading(clearRecentsButton, false));
      return;
    }
    const openWorkspaceCaseButton = event.target.closest('.workspace-open-case');
    if (openWorkspaceCaseButton) {
      event.preventDefault();
      openCurrentFarmerSheet({ id: openWorkspaceCaseButton.dataset.farmerId }, null);
      return;
    }
    const pinWorkspaceCaseButton = event.target.closest('.workspace-toggle-pin');
    if (pinWorkspaceCaseButton) {
      event.preventDefault();
      const farmerId = pinWorkspaceCaseButton.dataset.farmerId || '';
      const currentlyPinned = Boolean((state.workspace?.pinned || []).some(item => String(item.farmer_id) === String(farmerId)));
      setButtonLoading(pinWorkspaceCaseButton, true, currentlyPinned ? 'Unpinning' : 'Pinning');
      portalApi.postJson(`/workspace/cases/${encodeURIComponent(farmerId)}/${currentlyPinned ? 'unpin' : 'pin'}/`, {}, tg)
        .then(result => {
          if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not update the case pin.');
          return loadPortalWorkspace();
        })
        .then(() => {
          pinWorkspaceCaseButton.textContent = currentlyPinned ? 'Pin case' : 'Unpin case';
          showToast(currentlyPinned ? 'Case unpinned.' : 'Case pinned.', 'success');
        })
        .catch(error => showToast(error.message || 'Could not update the case pin.', 'error'))
        .finally(() => setButtonLoading(pinWorkspaceCaseButton, false));
      return;
    }
    const openWorkspaceViewButton = event.target.closest('.workspace-open-view');
    if (openWorkspaceViewButton) {
      event.preventDefault();
      setButtonLoading(openWorkspaceViewButton, true, 'Opening');
      portalApi.postJson(`/workspace/views/${encodeURIComponent(openWorkspaceViewButton.dataset.viewId || '')}/activate/`, {}, tg)
        .then(result => {
          if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not open this saved view.');
          applyWorkspaceView(result.data.data);
          return loadPortalWorkspace();
        })
        .catch(error => showToast(error.message || 'Could not open this saved view.', 'error'))
        .finally(() => setButtonLoading(openWorkspaceViewButton, false));
      return;
    }
    const startupWorkspaceViewButton = event.target.closest('.workspace-set-startup');
    if (startupWorkspaceViewButton) {
      event.preventDefault();
      setButtonLoading(startupWorkspaceViewButton, true, 'Saving');
      portalApi.postJson(`/workspace/views/${encodeURIComponent(startupWorkspaceViewButton.dataset.viewId || '')}/startup/`, {}, tg)
        .then(result => {
          if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not set the startup view.');
          return loadPortalWorkspace();
        })
        .then(() => showToast('Portal startup view updated.', 'success'))
        .catch(error => showToast(error.message || 'Could not set the startup view.', 'error'))
        .finally(() => setButtonLoading(startupWorkspaceViewButton, false));
      return;
    }
    const editWorkspaceViewButton = event.target.closest('.workspace-edit-view');
    if (editWorkspaceViewButton) {
      event.preventDefault();
      const card = editWorkspaceViewButton.closest('.portal-workspace-item');
      const form = card?.querySelector('.portal-workspace-edit-form');
      if (!form) return;
      document.querySelectorAll('.portal-workspace-edit-form').forEach(other => {
        if (other !== form) other.hidden = true;
      });
      form.hidden = !form.hidden;
      editWorkspaceViewButton.textContent = form.hidden ? 'Edit' : 'Close edit';
      return;
    }
    const cancelWorkspaceEditButton = event.target.closest('.workspace-cancel-edit');
    if (cancelWorkspaceEditButton) {
      event.preventDefault();
      const form = cancelWorkspaceEditButton.closest('.portal-workspace-edit-form');
      if (form) form.hidden = true;
      const card = cancelWorkspaceEditButton.closest('.portal-workspace-item');
      const editButton = card?.querySelector('.workspace-edit-view');
      if (editButton) editButton.textContent = 'Edit';
      return;
    }
    const deleteWorkspaceViewButton = event.target.closest('.workspace-delete-view');
    if (deleteWorkspaceViewButton) {
      event.preventDefault();
      if (!window.confirm('Delete this personal saved view?')) return;
      setButtonLoading(deleteWorkspaceViewButton, true, 'Deleting');
      apiFetch(`/workspace/views/${encodeURIComponent(deleteWorkspaceViewButton.dataset.viewId || '')}/`, { method: 'DELETE' })
        .then(result => {
          if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not delete this saved view.');
          return loadPortalWorkspace();
        }).then(() => showToast('Saved view deleted.', 'success'))
        .catch(error => showToast(error.message || 'Could not delete this saved view.', 'error'))
        .finally(() => setButtonLoading(deleteWorkspaceViewButton, false));
      return;
    }
    const openCaseHistoryButton = event.target.closest('.case-history-open');
    if (openCaseHistoryButton) {
      event.preventDefault();
      navigateToUrl(caseHistoryUrl(openCaseHistoryButton.dataset.farmerId));
      return;
    }
    const retryCaseHistoryButton = event.target.closest('.case-history-retry');
    if (retryCaseHistoryButton) {
      event.preventDefault();
      loadCaseHistoryFarmer(retryCaseHistoryButton.dataset.farmerId || '');
      return;
    }
    if (event.target.closest('#case-history-back, .case-history-back[data-return-screen]')) {
      event.preventDefault();
      if (window.PortalCaseNavigation?.back?.()) return;
      if (event.target.closest('#case-history-back')) { showCaseHistorySearch(); return; }
      navigateTo(event.target.closest('.case-history-back')?.dataset.returnScreen || 'all');
      return;
    }
    const kindButton = event.target.closest('.history-kind');
    if (kindButton) {
      event.preventDefault();
      loadHistory(kindButton.dataset.kind || 'orders');
      return;
    }
    const documentDisclosure = event.target.closest('.history-show-details, .history-show-replacement');
    if (documentDisclosure) {
      openDocumentHistoryPanel(documentDisclosure);
      return;
    }
    const excelButton = event.target.closest('.history-open-excel');
    if (excelButton) {
      event.preventDefault();
      if (excelButton.dataset.download === 'true') downloadPortalFile({url: excelButton.dataset.url || '', filename: excelButton.dataset.filename || 'workbook.xlsx'});
      else openPortalLink(excelButton.dataset.url || '');
      return;
    }
    const signedScanButton = event.target.closest('.history-open-signed-scan');
    if (signedScanButton) {
      event.preventDefault();
      openPortalLink(signedScanButton.dataset.url || '');
      return;
    }
    const previewScanButton = event.target.closest('.history-preview-signed-scan');
    if (previewScanButton) {
      event.preventDefault();
      portalFarmerSheet.openDocumentPreview({ preview_url: previewScanButton.dataset.url, preview_title: 'Signed scan', name: previewScanButton.dataset.filename || 'Signed scan', mime_type: previewScanButton.dataset.mime });
      return;
    }
    const uploadSignedScanButton = event.target.closest('.history-upload-signed-scan');
    if (uploadSignedScanButton) {
      event.preventDefault();
      const card = uploadSignedScanButton.closest('.history-document-card');
      const file = card?.querySelector('.history-signed-scan')?.files?.[0];
      const attested = Boolean(card?.querySelector('.history-signoff-attest')?.checked);
      if (!file || !attested) {
        showToast('Choose the signed scan and confirm that it is complete, signed, stamped, readable, and matches this document version.', 'error');
        return;
      }
      const formData = new FormData();
      formData.append('signed_scan', file);
      formData.append('attested_complete', 'true');
      formData.append('expected_version', uploadSignedScanButton.dataset.sourceVersion || '');
      formData.append('expected_source_checksum', uploadSignedScanButton.dataset.sourceChecksum || '');
      if (uploadSignedScanButton.dataset.replaces) {
        if (uploadSignedScanButton.disabled) return;
        uploadSignedScanButton.disabled = true;
        if (!await window.PortalDialogs.confirmAction('Replace signed scan?', 'The previous scan stays in history. Case progress and approvals remain unchanged.', 'Replace scan')) {
          uploadSignedScanButton.disabled = false;
          return;
        }
        formData.append('replaces_signoff_id', uploadSignedScanButton.dataset.replaces);
      }
      const status = card?.querySelector('.history-signed-scan-status');
      if (status) status.textContent = `Uploading ${file.name}…`;
      setButtonLoading(uploadSignedScanButton, true, 'Uploading...');
      portalApi.postForm(
        `/document-signoffs/${encodeURIComponent(uploadSignedScanButton.dataset.documentType || '')}/${encodeURIComponent(uploadSignedScanButton.dataset.documentId || '')}/upload/`,
        formData,
        tg,
      ).then(async result => {
        if (!result.ok && !result.data?.pending_retry) throw new Error(result.data?.error || 'Could not store the signed scan.');
        if (status) status.textContent = result.data?.pending_retry ? 'Signed scan saved. Drive upload needs retry.' : 'Signed scan uploaded.';
        showToast(result.data?.pending_retry ? 'Signed scan retained; its Drive upload needs a retry.' : 'Signed and stamped scan retained.', result.data?.pending_retry ? 'error' : 'success');
        await refreshSignedDocument(card);
      }).catch(error => { if (status) status.textContent = 'Upload failed. The selected file is still ready to retry.'; showToast(error.message || 'Could not store the signed scan.', 'error'); })
        .finally(() => setButtonLoading(uploadSignedScanButton, false));
      return;
    }
    const retrySignedScanButton = event.target.closest('.history-retry-signed-scan');
    if (retrySignedScanButton) {
      event.preventDefault();
      setButtonLoading(retrySignedScanButton, true, 'Retrying...');
      portalApi.postForm(
        `/document-signoffs/${encodeURIComponent(retrySignedScanButton.dataset.signoffId || '')}/retry/`,
        new FormData(),
        tg,
      ).then(async result => {
        if (!result.ok && !result.data?.pending_retry) throw new Error(result.data?.error || 'Could not retry the signed scan upload.');
        showToast(result.data?.pending_retry ? 'Drive still unavailable; the signed scan remains retained for retry.' : 'Signed scan uploaded and approved.', result.data?.pending_retry ? 'error' : 'success');
        await refreshSignedDocument(retrySignedScanButton.closest('.history-document-card'));
      }).catch(error => showToast(error.message || 'Could not retry the signed scan upload.', 'error'))
        .finally(() => setButtonLoading(retrySignedScanButton, false));
      return;
    }
    const viewButton = event.target.closest('.history-view-document');
    if (!viewButton) return;
    event.preventDefault();
    if (viewButton.dataset.kind === 'payments') portalRequisitions.openFinalPaymentHistory?.(viewButton.dataset.id);
    else portalRequisitions.openFinalOrderHistory?.(viewButton.dataset.id);
  });

  document.addEventListener('click', event => {
    const retry = event.target.closest('.portal-screen-retry');
    if (!retry) return;
    event.preventDefault();
    runScreenLoader(retry.dataset.page || state.activePage);
  });
  document.addEventListener('click', event => {
    const pageButton = event.target.closest('[data-queue-page][data-queue-key]');
    if (pageButton) {
      event.preventDefault();
      if (pageButton.disabled) return;
      const page = Number.parseInt(pageButton.dataset.queuePage || '1', 10);
      const queueKey = pageButton.dataset.queueKey || '';
      if (queueConfig[queueKey] && Number.isInteger(page) && page > 0) loadQueue(queueKey, page);
      return;
    }
  });

  document.addEventListener('change', event => {
    if (event.target.matches('.history-signed-scan')) {
      const file = event.target.files?.[0];
      const card = event.target.closest('.history-document-card');
      const status = card?.querySelector('.history-signed-scan-status');
      const title = event.target.closest('.invoice-upload-dropzone')?.querySelector('strong');
      if (status) status.textContent = file ? `${file.name} selected. Confirm the scan, then upload.` : 'Choose a file to continue.';
      if (title) title.textContent = file ? file.name : 'Tap to choose signed PDF or image';
    }
    if (event.target.matches('#portal-preference-compact-cards')) {
      document.body.classList.toggle('portal-compact-cards', Boolean(event.target.checked));
    }
    if (event.target.matches('#portal-delegation-delegate')) {
      populateDelegationBranchChoices();
    }
  });

  document.addEventListener('click', event => {
    if (!event.target.matches('#portal-clear-personal-settings')) return;
    event.preventDefault();
    const button = event.target;
    setButtonLoading(button, true, 'Clearing');
    portalApi.postJson('/settings/', {
      preferences: {
        default_screen: '',
        default_filters: {},
        compact_cards: false,
      },
    }, tg).then((result) => {
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not clear Portal defaults.');
      state.personalPreference = result.data.data || null;
      document.body.classList.remove('portal-compact-cards');
      return loadPortalSettings(true);
    }).then(() => showToast('Your Portal defaults were cleared.', 'success'))
      .catch((error) => showToast(error.message, 'error'))
      .finally(() => setButtonLoading(button, false));
  });

  document.addEventListener('submit', event => {
    if (event.target.matches('#portal-tat-target-form')) {
      event.preventDefault();
      const form = event.target;
      const button = form.querySelector('button[type="submit"]');
      setButtonLoading(button, true, 'Saving');
      savePortalTatTargets(form).catch(error => showToast(error.message || 'Portal TAT targets could not be saved.', 'error'))
        .finally(() => setButtonLoading(button, false));
      return;
    }
    if (!PORTAL_WORKSPACE_UI_ENABLED && (
      event.target.matches('.portal-workspace-edit-form')
      || event.target.matches('#portal-workspace-save-view-form')
    )) {
      event.preventDefault();
      return;
    }
    if (event.target.matches('.portal-workspace-edit-form')) {
      event.preventDefault();
      const form = event.target;
      const button = form.querySelector('button[type="submit"]');
      const payload = {
        name: form.elements.name?.value || '',
        screen: form.elements.screen?.value || '',
        queue: form.elements.queue?.value || '',
        filters: {
          branch: form.elements.branch?.value || '',
          status: form.elements.status?.value || '',
        },
        ordering: form.elements.ordering?.value || 'queue_default',
      };
      setButtonLoading(button, true, 'Saving');
      apiFetch(`/workspace/views/${encodeURIComponent(form.dataset.viewId || '')}/`, {
        method: 'PATCH', body: JSON.stringify(payload),
      }).then(result => {
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not update this saved view.');
        return loadPortalWorkspace();
      }).then(() => showToast('Saved view updated.', 'success'))
        .catch(error => showToast(error.message || 'Could not update this saved view.', 'error'))
        .finally(() => setButtonLoading(button, false));
      return;
    }
    if (event.target.matches('#portal-workspace-save-view-form')) {
      event.preventDefault();
      const button = el('portal-workspace-save-view');
      const payload = currentWorkspaceViewPayload();
      setButtonLoading(button, true, 'Saving');
      portalApi.postJson('/workspace/views/', payload, tg).then(result => {
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not save this Portal view.');
        if (el('portal-workspace-view-name')) el('portal-workspace-view-name').value = '';
        state.workspaceOrdering = payload.ordering === 'newest' ? 'newest' : 'queue_default';
        return loadPortalWorkspace();
      }).then(() => showToast('Personal Portal view saved.', 'success'))
        .catch(error => showToast(error.message || 'Could not save this Portal view.', 'error'))
        .finally(() => setButtonLoading(button, false));
      return;
    }
    if (event.target.matches('#portal-personal-settings-form')) {
      event.preventDefault();
      const button = el('portal-save-personal-settings');
      setButtonLoading(button, true, 'Saving');
      portalApi.postJson('/settings/', {
        preferences: {
          default_screen: el('portal-preference-default-screen')?.value || '',
          default_filters: {
            queue: el('portal-preference-default-queue')?.value || '',
            status: '',
          },
          compact_cards: Boolean(el('portal-preference-compact-cards')?.checked),
        },
      }, tg).then((result) => {
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not save Portal settings.');
        state.personalPreference = result.data.data || null;
        document.body.classList.toggle('portal-compact-cards', Boolean(state.personalPreference?.compact_cards));
        showToast('Your Portal settings were saved.', 'success');
      }).catch((error) => showToast(error.message, 'error')).finally(() => setButtonLoading(button, false));
      return;
    }
    if (event.target.matches('#portal-delegation-form')) {
      event.preventDefault();
      const button = el('portal-create-delegation');
      setButtonLoading(button, true, 'Granting');
      portalApi.postJson('/settings/delegations/', {
        delegate_id: el('portal-delegation-delegate')?.value || '',
        gate: el('portal-delegation-gate')?.value || '',
        branch: el('portal-delegation-branch')?.value || '',
        expires_at: el('portal-delegation-expiry')?.value || '',
        reason: el('portal-delegation-reason')?.value || '',
      }, tg).then((result) => {
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not grant temporary authority.');
        return loadApprovalDelegations();
      }).then(() => showToast('Temporary approval authority was granted and audit-logged.', 'success'))
        .catch((error) => showToast(error.message, 'error'))
        .finally(() => setButtonLoading(button, false));
      return;
    }
    if (event.target.matches('.portal-delegation-revoke-form')) {
      event.preventDefault();
      const form = event.target;
      const button = form.querySelector('button[type="submit"]');
      const reason = form.querySelector('[name="reason"]')?.value || '';
      setButtonLoading(button, true, 'Revoking');
      portalApi.postJson(`/settings/delegations/${encodeURIComponent(form.dataset.delegationId || '')}/revoke/`, { reason }, tg).then((result) => {
        if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not revoke temporary authority.');
        return loadApprovalDelegations();
      }).then(() => showToast('Temporary approval authority was revoked and audit-logged.', 'success'))
        .catch((error) => showToast(error.message, 'error'))
        .finally(() => setButtonLoading(button, false));
      return;
    }
    if (!event.target.matches('#case-history-search-form')) return;
    event.preventDefault();
    searchCaseHistory(el('case-history-search')?.value);
  });

  window.PortalAppShell = {
    hasCapability,
    showToast,
    downloadPortalFile,
    activate(page) {
      if (!page) return;
      const root = currentScreenRoot();
      // A Reports editor step is a route-backed nested screen. Include it in
      // the activation signature so Fields -> Filters -> Review always loads
      // the newly swapped root instead of leaving its static placeholder.
      const screenSignature = routeSignature(page, root);
      const changed = lastShellScreen !== screenSignature;
      lastShellScreen = screenSignature;
      switchPage(page);
      applyCapabilityVisibility();
      const loaded = changed ? runScreenLoader(page) : Promise.resolve();
      if (window.lucide) window.lucide.createIcons();
      return loaded;
    },
    openCaseHistory(farmerId) {
      navigateToUrl(caseHistoryUrl(farmerId));
    },
    navigateUrl(url, options) {
      navigateToUrl(url, options);
    },
  };

  function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
      const cookies = document.cookie.split(';');
      for (let i = 0; i < cookies.length; i++) {
        const cookie = cookies[i].trim();
        if (cookie.substring(0, name.length + 1) === (name + '=')) {
          cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
          break;
        }
      }
    }
    return cookieValue;
  }
  if (portalFarmerSheet.init) {
    portalFarmerSheet.init({
      apiFetch,
      el,
      escapeHtml,
      fmt,
      fmtDate,
      getCookie,
      loadDashboard,
      locationText,
      openCurrentFarmerSheet,
      onClose: () => portalFilters.restorePosition?.(state.activePage),
      openAssignedOrder,
      openPortalLink,
      downloadPortalFile,
      portalApi,
      reloadCurrentQueue,
      setButtonLoading,
      showToast,
      state,
      tg,
    });
  }
  if (portalFilters.init) {
    portalFilters.init({
      applyFilters,
      creditBadge,
      el,
      escapeHtml,
      fmt,
      fmtDate,
      jblBadge,
      loadQueue,
      locationText,
      openFarmerSheet,
      openCurrentFarmerSheet,
      openPaymentReviewDocument,
      queueConfig,
      renderQueueFragment,
      renderOperationalQueueCard,
      renderVisitQueueCard,
      stageBadge,
      state,
      updateBatchPanel,
    });
  }
  const orderSearch = el('order-search');
  if (orderSearch) {
    const params = new URLSearchParams(window.location.search);
    orderSearch.value = params.get('search') || '';
    const statuses = {all: 'Filters', active: 'Active', cancelled: 'Cancelled', legacy: 'Legacy'};
    state.filtersByQueue.batches = {status: Object.hasOwn(statuses, params.get('status')) ? params.get('status') : 'all'};
    state.searches.batches = orderSearch.value;
    const clear = el('order-search-clear');
    let timer;
    const syncOrderFilters = () => {
      const status = state.filtersByQueue.batches.status;
      el('order-filter-label').textContent = statuses[status];
      el('order-filter-trigger').classList.toggle('active', status !== 'all');
      el('order-filter-count').hidden = status === 'all';
      const query = new URLSearchParams({search: orderSearch.value});
      if (status !== 'all') query.set('status', status);
      window.history.replaceState(null, '', window.location.pathname + '?' + query);
    };
    const searchOrders = () => {
      state.searches.batches = orderSearch.value;
      clear.hidden = !orderSearch.value;
      syncOrderFilters();
      clearTimeout(timer); timer = setTimeout(() => loadQueue('batches', 1), 250);
    };
    const applyOrderStatus = status => {
      clearTimeout(timer);
      state.filtersByQueue.batches.status = status;
      syncOrderFilters();
      loadQueue('batches', 1);
    };
    el('order-filter-trigger').addEventListener('click', () => { el('order-status').value = state.filtersByQueue.batches.status; });
    const orderFilters = window.MiniAppComponents.bindFilterSheet({
      trigger: el('order-filter-trigger'), overlay: el('order-filter-overlay'), sheet: el('order-filter-sheet'),
      form: el('order-filter-form'), onApply: data => applyOrderStatus(data.get('status')),
    });
    el('order-filter-clear').addEventListener('click', () => { el('order-status').value = 'all'; applyOrderStatus('all'); orderFilters.close(); });
    syncOrderFilters();
    clear.hidden = !orderSearch.value;
    orderSearch.addEventListener('input', searchOrders);
    clear.addEventListener('click', () => { orderSearch.value = ''; searchOrders(); orderSearch.focus(); });
  }
  const returnedPartner = new URLSearchParams(window.location.search).get('partner');
  if (state.activePage === 'requisition' && ['HB', 'ECOCONSERVE'].includes(returnedPartner)) {
    state.requisitionPartner = returnedPartner;
  }
  if (portalRequisitions.init) {
    portalRequisitions.init({
      apiFetch,
      batchClientRows,
      el,
      escapeHtml,
      fmtDate,
      getCookie,
      loadHistory,
      loadQueue,
      openPortalLink,
      downloadPortalFile,
      portalApi,
      portalHelpers,
      loadDashboard,
      renderOrderSignoff: batch => physicalSignoffMarkup(batch, 'orders') + (batch.physical_signoff?.can_replace && batch.physical_signoff?.status === 'signed_approved' ? signedScanUploadMarkup(batch, 'requisition', batch.physical_signoff.id) : ''),
      renderWarnings,
      setButtonLoading,
      showToast,
      state,
      summaryGrid,
      tg,
      updateConnectionBanner,
    });
  }
  if (portalInvoices.init) {
    portalInvoices.init({
      apiFetch,
      el,
      escapeHtml,
      fmtDate,
      getCookie,
      locationText,
      openPortalLink,
      downloadPortalFile,
      portalApi,
      setButtonLoading,
      showToast,
      state,
      summaryGrid,
      tg,
    });
  }
  if (portalPayments.init) {
    portalPayments.init({
      apiFetch,
      el,
      escapeHtml,
      getCookie,
      openPortalLink,
      downloadPortalFile,
      portalApi,
      requisitions: portalRequisitions,
      setButtonLoading,
      showToast,
      state,
      tg,
    });
  }
  el('jbl-create-lead')?.addEventListener('click', () => {
    if (!hasCapability('portal.jbl_lead.create')) {
      showToast('Your role is not assigned to create JBL leads.', 'error');
      return;
    }
    portalFarmerSheet.openNewJblLeadSheet?.();
  });

  const historyFilter = window.MiniAppComponents?.bindFilterSheet?.({
    trigger: el('history-filter-open'), overlay: el('history-filter-sheet'), sheet: el('history-filter-panel'),
    form: el('history-filter-form'),
    onApply: form => { historyPartner = form.get('partner') || 'all'; loadHistory(historyKind); },
  });
  el('history-filter-open')?.addEventListener('click', () => { el('history-partner').value = historyPartner; });
  el('history-filter-clear')?.addEventListener('click', () => {
    historyPartner = 'all'; historyFilter?.close(); loadHistory(historyKind);
  });
  if (portalHbActions.init) {
    portalHbActions.init({
      escapeHtml, fmtDate, openPortalLink, portalApi, setButtonLoading,
      showToast, state, tg,
    });
  }

  el('portal-notification-button')?.addEventListener('click', () => {
    const panel = el('portal-notification-panel');
    const opening = panel.hidden;
    panel.hidden = !opening;
    el('portal-notification-button').setAttribute('aria-expanded', String(opening));
    window.dispatchEvent(new CustomEvent('portal:inbox-change'));
    if (opening) el('portal-notification-close').focus();
    if (opening) loadPortalNotifications().catch(() => {});
  });
  el('portal-notification-close')?.addEventListener('click', () => {
    el('portal-notification-panel').hidden = true;
    el('portal-notification-button').setAttribute('aria-expanded', 'false');
    window.dispatchEvent(new CustomEvent('portal:inbox-change'));
    el('portal-notification-button').focus();
  });
  el('portal-notification-panel')?.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); el('portal-notification-close').click(); }
  });
  el('portal-notification-list')?.addEventListener('click', event => {
    const link = event.target.closest('a[href]');
    if (link) { event.preventDefault(); navigateToUrl(link.href); }
  });

  window.PortalFca?.init({apiFetch, hasCapability, showToast, tg, downloadPortalFile});
  updateConnectionBanner();
  window.PortalCaseNavigation?.init?.({
    headers: initDataHeader, hasCapability, showToast,
    rememberSelection: (queue, id) => portalFilters.rememberSelection?.(queue, id),
    activate: page => window.PortalAppShell.activate(page),
  });
  // A case-history deep link is operationally important and must not wait for
  // optional Portal bootstrap calls (metadata, settings, and workspace). Those
  // calls each have their own network timeout and used to leave this server-
  // rendered spinner visible while they ran sequentially.
  window.MiniAppUtils?.installAccessibleForms?.();
  init();

})();
