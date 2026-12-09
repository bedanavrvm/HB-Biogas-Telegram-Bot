(function () {
  'use strict';

  const QUEUE_CONFIG = {
    jbl: { endpoint: '/jbl-queue/', fragmentEndpoint: '/queues/jbl/fragment/', listId: 'jbl-list', pageKey: 'jbl', mode: 'jbl_visit', emptyTitle: 'JBL visit queue is clear', emptySub: 'No farmer is waiting for a JBL visit.' },
    my_visits: { endpoint: '/my-visits/', fragmentEndpoint: '/queues/my_visits/fragment/', listId: 'my-visits-list', pageKey: 'my_visits', mode: null, emptyTitle: 'No submitted JBL visits', emptySub: 'Cases you log after a JBL visit will appear here.' },
    credit: { endpoint: '/credit-queue/', fragmentEndpoint: '/queues/credit/fragment/', listId: 'credit-list', pageKey: 'credit', mode: 'credit', emptyTitle: 'Credit queue is clear', emptySub: 'No farmer is waiting for credit analysis.' },
    final: { endpoint: '/final-review-queue/', fragmentEndpoint: '/queues/final/fragment/', listId: 'final-list', pageKey: 'final', mode: 'final_review', emptyTitle: 'Final review queue is clear', emptySub: 'No client is waiting for Head of Rural review.' },
    requisition: { endpoint: '/requisition-queue/', fragmentEndpoint: null, listId: 'req-list', pageKey: 'requisition', mode: 'requisition', emptyTitle: 'No orders to assign', emptySub: 'Approved cases awaiting an order number will appear here.' },
    deferred: { endpoint: '/deferred/', fragmentEndpoint: '/queues/deferred/fragment/', listId: 'deferred-list', pageKey: 'deferred', mode: null, emptyTitle: 'No deferred cases', emptySub: 'No farmers are deferred or flagged.' },
    all: { endpoint: '/farmers/', fragmentEndpoint: '/queues/all/fragment/', listId: 'all-list', pageKey: 'all', mode: null, emptyTitle: 'No farmers found', emptySub: 'Try a different search term.' },
    batches: { endpoint: '/requisition-batches/', fragmentEndpoint: '/requisition-batches/fragment/', listId: 'batches-list', pageKey: 'batches', mode: null, emptyTitle: 'No batches found', emptySub: 'No requisition batches have been generated yet.' },
  };

  function config() {
    return QUEUE_CONFIG;
  }

  function getConfig(queueKey) {
    return QUEUE_CONFIG[queueKey] || null;
  }

  function queueKeyForList(listId) {
    if (!listId) return null;
    const entry = Object.entries(QUEUE_CONFIG).find(function ([, cfg]) {
      return cfg.listId === listId && cfg.fragmentEndpoint;
    });
    return entry ? entry[0] : null;
  }

  function appendCommonFilters(params, state, queueKey) {
    const filters = (state.filtersByQueue || {})[queueKey] || {};
    ['county', 'branch', 'status', 'hbg_visit_date_from', 'hbg_visit_date_to', 'jbl_visit_date_from', 'jbl_visit_date_to', 'ordering'].forEach(function (key) {
      const values = Array.isArray(filters[key]) ? filters[key] : [filters[key]];
      values.forEach(value => { if (String(value || '').trim()) params.append(key, value); });
    });
    if (!params.has('ordering') && state.workspaceOrdering === 'newest') params.set('ordering', 'newest');
  }

  function appendSearch(params, state, queueKey) {
    const search = String((state.searches || {})[queueKey] || '').trim();
    if (search) params.set('search', search);
  }

  function queueUrl(queueKey, page, state) {
    const cfg = getConfig(queueKey);
    if (!cfg) return '';
    const params = new URLSearchParams({ page: String(page || 1) });
    appendSearch(params, state, queueKey);
    if (queueKey === 'requisition') params.set('partner', state.requisitionPartner || 'HB');
    if (queueKey === 'requisition') params.set('partner', state.requisitionPartner || 'HB');
    if (queueKey !== 'batches') appendCommonFilters(params, state, queueKey);
    return cfg.endpoint + '?' + params.toString();
  }

  function fragmentPath(queueKey, page, state) {
    const cfg = getConfig(queueKey);
    if (!cfg || !cfg.fragmentEndpoint) return '';
    const params = new URLSearchParams({ page: String(page || 1) });
    appendSearch(params, state, queueKey);
    if (queueKey === 'requisition') params.set('partner', state.requisitionPartner || 'HB');
    if (queueKey === 'requisition') params.set('partner', state.requisitionPartner || 'HB');
    appendCommonFilters(params, state, queueKey);
    return cfg.fragmentEndpoint + '?' + params.toString();
  }

  async function renderFragment(queueKey, page, deps) {
    const cfg = getConfig(queueKey);
    const list = cfg && deps.el ? deps.el(cfg.listId) : null;
    if (!cfg || !cfg.fragmentEndpoint || !window.htmx || !list) return false;
    try {
      const path = fragmentPath(queueKey, page, deps.state || {});
      const html = deps.portalApi && deps.portalApi.fetchHtml
        ? await deps.portalApi.fetchHtml(path, {signal: deps.signal}, deps.tg)
        : await deps.fetchHtml(path);
      // A search, filter change, or route change may have started a newer
      // request while this one was in transit. Do not let an old response
      // replace the current queue (or leave its current loader behind).
      if (deps.isCurrent && !deps.isCurrent()) return false;
      list.innerHTML = html;
      if (deps.state) {
        const options = list.querySelector('#portal-jbl-filter-options, #portal-queue-filter-options');
        try {
          deps.state.queueFilterOptions ||= {};
          deps.state.queueFilterOptions[queueKey] = options ? JSON.parse(options.textContent) : null;
        } catch (_) {
          deps.state.queueFilterOptions[queueKey] = null;
        }
      }
      const count = list.querySelector('[data-portal-result-count]');
      if (count) window.PortalMiniAppFilters?.updateResultCount(queueKey, count.dataset.total);
      if (queueKey === 'batches') deps.hydrateBatchCards(list);
      else deps.hydrateFarmerCards(list);
      if (deps.state && deps.state.pages) deps.state.pages[queueKey] = page || 1;
      if (window.lucide) window.lucide.createIcons();
      return true;
    } catch (error) {
      return false;
    }
  }

  window.PortalMiniAppQueues = {
    config,
    fragmentPath,
    getConfig,
    queueKeyForList,
    queueUrl,
    renderFragment,
  };
})();
