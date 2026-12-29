(function () {
  'use strict';

  const MESSAGE_CONTRACT_VERSION = '2';
  const handledMessageCodes = Object.freeze(['origination_shared_signer_phone']);
  const closeProtectionReasons = new Set();
  let telegramInstance = null;
  let telegramInitialized = false;
  let closingConfirmationEnabled = null;
  let writeProtectionInstalled = false;
  let approvedPageNavigation = false;
  let approvedDestination = '';
  let approvedAt = 0;

  function displayName(value) { return String(value ?? '').trim().replace(/\s+/g, ' ').toUpperCase(); }

  function formatMoney(value, blank = '') {
    if (value === null || value === undefined || value === '') return blank;
    const raw = String(value).replace(/,/g, '').trim();
    const parts = raw.match(/^([+-]?)(\d+)(?:\.(\d*))?$/);
    if (!parts) return ['NaN', 'Infinity', '-Infinity'].includes(raw) ? blank : String(value);
    const whole = parts[2].replace(/^0+(?=\d)/, '');
    const fraction = (parts[3] || '').replace(/0+$/, '');
    const sign = parts[1] === '-' && (whole !== '0' || fraction) ? '-' : '';
    return sign + whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (fraction ? '.' + fraction : '');
  }

  // Contact presentation only: never infer a phone from arbitrary numeric text
  // (national IDs and invoice numbers can look identical). Kenya is the local
  // numbering context; other countries must supply an explicit + or 00 prefix.
  function phoneHref(value) {
    const text = String(value ?? '').trim();
    if (!/^(?:\+|00)?[\d\s().-]+$/.test(text)) return '';
    let digits = text.replace(/\D/g, '');
    if (text.startsWith('00')) digits = digits.slice(2);
    else if (digits.startsWith('0')) digits = '254' + digits.slice(1);
    else if (/^[17]\d{8}$/.test(digits) && !text.startsWith('+')) digits = '254' + digits;
    else if (!text.startsWith('+') && !digits.startsWith('254')) return '';
    return /^[1-9]\d{6,14}$/.test(digits) ? 'tel:+' + digits : '';
  }

  function phoneLink(value) {
    const text = String(value ?? '').trim();
    const href = phoneHref(text);
    return href ? '<a class="miniapp-phone-link" href="' + href + '" aria-label="Call ' + escapeHtml(text) + '">' + escapeHtml(text) + '</a>' : escapeHtml(text || '-');
  }

  function phoneNode(value) {
    const href = phoneHref(value);
    const node = document.createElement(href ? 'a' : 'span');
    node.textContent = String(value ?? '').trim() || '-';
    if (href) {
      node.className = 'miniapp-phone-link'; node.href = href;
      node.setAttribute('aria-label', 'Call ' + node.textContent);
    }
    return node;
  }

  const phoneFieldSelector = '[data-miniapp-phone],.ag-cell[col-id*="phone" i],.ag-cell[col-id*="mobile" i]';
  function hydratePhoneLinks(root) {
    if (!root?.querySelectorAll) return;
    const fields = [...(root.matches?.(phoneFieldSelector) ? [root] : []), ...root.querySelectorAll(phoneFieldSelector)];
    fields.forEach(field => {
      if (field.closest('a,input,textarea,select,[contenteditable="true"]') || field.querySelector('a,input,textarea,select')) return;
      const href = phoneHref(field.textContent);
      if (href) field.replaceChildren(phoneNode(field.textContent));
    });
  }

  // The same declarative contact field covers AJAX, htmx and virtualized grids.
  // Only added contact nodes are visited; there is no page-wide number scanning.
  if (typeof MutationObserver !== 'undefined' && document.documentElement) {
    hydratePhoneLinks(document);
    new MutationObserver(records => records.forEach(record => record.addedNodes.forEach(node => hydratePhoneLinks(node.nodeType === 1 ? node : node.parentElement))))
      .observe(document.documentElement, {childList: true, subtree: true});
    document.addEventListener('click', event => {
      if (event.target.closest?.('a[href^="tel:"]')) event.stopPropagation();
    }, true);
  }

  function miniAppColorScheme(tg) {
    const telegramScheme = String(tg && tg.colorScheme || '').toLowerCase();
    if (telegramScheme === 'dark' || telegramScheme === 'light') return telegramScheme;
    return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
      ? 'dark'
      : 'light';
  }

  function applyMiniAppTheme(tg) {
    const colorScheme = miniAppColorScheme(tg);
    if (typeof document === 'undefined' || !document.documentElement) return colorScheme;
    const root = document.documentElement;
    root.dataset.miniappColorScheme = colorScheme;
    root.style.colorScheme = colorScheme;
    const theme = tg && tg.themeParams || {};
    const background = String(theme.bg_color || '').trim();
    const bottomBar = String(theme.bottom_bar_bg_color || theme.secondary_bg_color || background).trim();
    try {
      if (background && typeof tg.setHeaderColor === 'function') tg.setHeaderColor(background);
    } catch (error) {}
    try {
      if (background && typeof tg.setBackgroundColor === 'function') tg.setBackgroundColor(background);
    } catch (error) {}
    try {
      if (bottomBar && typeof tg.setBottomBarColor === 'function') tg.setBottomBarColor(bottomBar);
    } catch (error) {}
    return colorScheme;
  }

  function bindMiniAppTheme(tg, onChange) {
    const refresh = function () {
      const colorScheme = applyMiniAppTheme(tg);
      if (typeof onChange === 'function') onChange(colorScheme);
      return colorScheme;
    };
    if (tg && typeof tg.onEvent === 'function') tg.onEvent('themeChanged', refresh);
    if (window.matchMedia) {
      const media = window.matchMedia('(prefers-color-scheme: dark)');
      if (typeof media.addEventListener === 'function') media.addEventListener('change', refresh);
      else if (typeof media.addListener === 'function') media.addListener(refresh);
    }
    return { colorScheme: refresh(), refresh: refresh };
  }

  function telegramWebApp() {
    return window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  }

  function syncClosingConfirmation() {
    const tg = telegramInstance || telegramWebApp();
    if (!tg) return false;
    const shouldEnable = closeProtectionReasons.size > 0;
    if (closingConfirmationEnabled === shouldEnable) return shouldEnable;
    const method = shouldEnable ? 'enableClosingConfirmation' : 'disableClosingConfirmation';
    if (typeof tg[method] === 'function') {
      tg[method]();
      closingConfirmationEnabled = shouldEnable;
    }
    return shouldEnable;
  }

  function setCloseProtection(reason, active) {
    const key = String(reason || '').trim();
    if (!key) throw new Error('Close protection requires a stable reason.');
    if (active) closeProtectionReasons.add(key);
    else closeProtectionReasons.delete(key);
    return syncClosingConfirmation();
  }

  function clearCloseProtection() {
    closeProtectionReasons.clear();
    return syncClosingConfirmation();
  }

  // Portal routes use document navigation. Keep the existing dirty-form and
  // in-flight-write protections effective when leaving the current document.
  function canNavigatePage(url = window.location.href, options = {}) {
    const destination = new URL(url, window.location.href).href;
    if ([...closeProtectionReasons].some(reason => reason.startsWith('network-write:')
        && !(options.preserveEdits === true && reason.startsWith('network-write:portal-draft:')))) {
      window.MiniAppRuntime?.showToast?.('Please wait for the current action to finish.', { tone: 'error' });
      return false;
    }
    if (options.preserveEdits === true) return true;
    // A route anchor may also have a programmatic click handler. Reuse the
    // approval only for that same destination during the same click dispatch.
    const alreadyApproved = approvedDestination === destination && Date.now() - approvedAt < 500;
    if (closeProtectionReasons.size && !alreadyApproved
        && !window.confirm('Discard unsaved changes and leave this screen?')) {
      return false;
    }
    approvedPageNavigation = true;
    approvedDestination = destination;
    approvedAt = Date.now();
    window.setTimeout(() => { approvedPageNavigation = false; }, 3000);
    return true;
  }

  if (/^\/portal\//.test(window.location?.pathname || '') && typeof window.addEventListener === 'function') {
    window.addEventListener('beforeunload', function (event) {
      if (approvedPageNavigation || !closeProtectionReasons.size) return;
      event.preventDefault();
      event.returnValue = '';
    });
  }

  function protectWhile(reason, operation) {
    setCloseProtection(reason, true);
    let result;
    try {
      result = typeof operation === 'function' ? operation() : operation;
    } catch (error) {
      setCloseProtection(reason, false);
      throw error;
    }
    return Promise.resolve(result).finally(function () {
      setCloseProtection(reason, false);
    });
  }

  function installWriteProtection() {
    if (writeProtectionInstalled || typeof window.fetch !== 'function') return;
    const originalFetch = window.fetch;
    window.fetch = function () {
      const args = arguments;
      const input = args[0];
      const options = args[1] || {};
      const method = String(options.method || (input && input.method) || 'GET').toUpperCase();
      const url = String((input && input.url) || input || '');
      if (method === 'GET' || method === 'HEAD' || url.indexOf('/miniapp-diagnostics/') >= 0) {
        return originalFetch.apply(this, args);
      }
      const requestUrl = new URL(url, window.location.href);
      // Durable publication is coordination, not an unsaved staff action.
      // Leaving the document must not depend on a Google request completing.
      if (requestUrl.origin === window.location.origin
          && ['/api/portal/publication/pump/', '/api/portal/invoice-pool/cleanup/'].includes(requestUrl.pathname)) {
        return originalFetch.apply(this, args);
      }
      // Only field-recovery drafts are safe during the in-memory Portal
      // inspection detour. Invoice edits and workflow submissions still block.
      const portalDraft = requestUrl.origin === window.location.origin
        && /^\/api\/portal\/(jbl-queue|credit-queue|final-review-queue)\/[^/]+\/draft\/$/.test(requestUrl.pathname);
      const reason = (portalDraft ? 'network-write:portal-draft:' : 'network-write:') + createRequestId('write');
      setCloseProtection(reason, true);
      try {
        return Promise.resolve(originalFetch.apply(this, args)).finally(function () {
          setCloseProtection(reason, false);
        });
      } catch (error) {
        setCloseProtection(reason, false);
        throw error;
      }
    };
    writeProtectionInstalled = true;
  }

  function formSignature(form) {
    if (!form || typeof window.FormData !== 'function') return '';
    const entries = [];
    new FormData(form).forEach(function (value, key) {
      const normalized = value && typeof value === 'object' && 'name' in value
        ? [value.name, value.size, value.type]
        : String(value);
      entries.push([key, normalized]);
    });
    return JSON.stringify(entries);
  }

  function bindFormCloseProtection(form, reason, readSignature) {
    if (!form) return { markClean: function () {}, markDirty: function () {}, isDirty: function () { return false; } };
    const signature = () => readSignature ? readSignature() : formSignature(form);
    let baseline = signature();
    function sync() {
      setCloseProtection(reason, signature() !== baseline);
    }
    function markClean() {
      baseline = signature();
      setCloseProtection(reason, false);
    }
    function markDirty() {
      setCloseProtection(reason, true);
    }
    function isDirty() {
      return signature() !== baseline;
    }
    form.addEventListener('input', sync);
    form.addEventListener('change', sync);
    const onReset = () => window.setTimeout(markClean, 0);
    form.addEventListener('reset', onReset);
    function destroy() {
      form.removeEventListener('input', sync);
      form.removeEventListener('change', sync);
      form.removeEventListener('reset', onReset);
      setCloseProtection(reason, false);
    }
    return { markClean, markDirty, isDirty, destroy };
  }

  function initTelegram(options) {
    const tg = telegramWebApp();
    if (!tg) return null;
    telegramInstance = tg;
    if (!telegramInitialized) {
      tg.ready();
      tg.expand();
      if (typeof tg.disableVerticalSwipes === 'function') tg.disableVerticalSwipes();
      installWriteProtection();
      telegramInitialized = true;
      window.MiniAppDiagnostics?.record?.('client_capability', {
        action: 'gesture_policy',
        statusBucket: typeof tg.disableVerticalSwipes === 'function' ? 'ok' : 'unknown',
      });
    }
    if (options && options.closingConfirmation === true) {
      closeProtectionReasons.add('legacy-initialization');
    } else if (options && options.closingConfirmation === false) {
      closeProtectionReasons.delete('legacy-initialization');
    }
    syncClosingConfirmation();
    return tg;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (character) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character];
    });
  }

  function initDataHeader(initData) {
    return initData ? { 'X-Telegram-Init-Data': initData } : {};
  }

  function formBody(payload) {
    return new URLSearchParams(payload || {}).toString();
  }

  function createRequestId(prefix) {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') return window.crypto.randomUUID();
    return String(prefix || 'miniapp') + '-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12);
  }

  function ensureRequestId(payload, prefix) {
    const target = payload && typeof payload === 'object' ? payload : {};
    const existing = target.client_request_id || target.request_id || target.create_request_id;
    const key = existing || createRequestId(prefix);
    if (!target.client_request_id) target.client_request_id = key;
    return key;
  }

  function idempotencyHeaders(requestId) {
    const key = requestId || createRequestId();
    return { 'X-Request-ID': key, 'Idempotency-Key': key, 'X-MiniApp-Message-Contract': MESSAGE_CONTRACT_VERSION };
  }

  const idempotentActionsInFlight = new Map();

  function singleFlight(requestId, operation) {
    const key = String(requestId || '');
    if (key && idempotentActionsInFlight.has(key)) return idempotentActionsInFlight.get(key);
    const promise = Promise.resolve().then(operation);
    if (!key) return promise;
    idempotentActionsInFlight.set(key, promise);
    promise.finally(function () {
      if (idempotentActionsInFlight.get(key) === promise) idempotentActionsInFlight.delete(key);
    }).catch(function () {});
    return promise;
  }

  function setXhrIdempotencyHeaders(xhr, requestId) {
    const headers = idempotencyHeaders(requestId);
    xhr.setRequestHeader('X-Request-ID', headers['X-Request-ID']);
    xhr.setRequestHeader('Idempotency-Key', headers['Idempotency-Key']);
    xhr.setRequestHeader('X-MiniApp-Message-Contract', MESSAGE_CONTRACT_VERSION);
    return headers['X-Request-ID'];
  }

  function messageHeaders(headers) {
    return Object.assign({}, headers || {}, { 'X-MiniApp-Message-Contract': MESSAGE_CONTRACT_VERSION });
  }

  function fallbackMessage(status) {
    if (status === 401) return 'Your Telegram session has expired. Close and reopen the Mini App, then try again.';
    if (status === 403) return 'You do not have access to this action. Contact a JBL administrator if you think this is a mistake.';
    if (status === 404) return 'This item is no longer available. Return to the list and refresh it.';
    if (status === 409) return 'This information was updated elsewhere. Reload the latest version before continuing.';
    if (status === 429) return 'There have been too many attempts. Please wait a short while and try again.';
    if (status >= 500) return 'We cannot complete this right now. Please try again shortly.';
    return 'We could not complete that action. Check the information and try again.';
  }

  function displaySupportReference(value) {
    const supplied = String(value || '').trim().toUpperCase();
    if (/^ERR-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$/.test(supplied)) return supplied;
    const compact = supplied.replace(/[^0-9A-Z]/g, '');
    if (!compact) return '';
    const tail = compact.slice(-8).padStart(8, '0');
    return `ERR-${tail.slice(0, 4)}-${tail.slice(4)}`;
  }

  function normalizeResponsePayload(response, payload, fallback) {
    const data = payload && typeof payload === 'object' ? payload : {};
    const currentContract = response && response.headers
      ? response.headers.get('X-MiniApp-Message-Contract') === MESSAGE_CONTRACT_VERSION : false;
    const requestId = data.request_id || (response && response.headers ? response.headers.get('X-Request-ID') : '') || '';
    const supportReference = displaySupportReference(data.support_reference || requestId);
    const failed = !response || !response.ok || data.ok === false || data.success === false;
    const suppliedPresentation = data.presentation && typeof data.presentation === 'object'
      ? data.presentation : {};
    const retryAfter = response && response.headers ? response.headers.get('Retry-After') : '';
    if (retryAfter && !data.details?.retry_after) {
      data.details = Object.assign({}, data.details || {}, { retry_after: String(retryAfter).slice(0, 160) });
    }
    data.presentation = {
      tone: suppliedPresentation.tone || (failed ? (response?.status === 409 || response?.status === 429 ? 'warning' : 'error') : 'success'),
      persistence: suppliedPresentation.persistence || (failed ? 'until_resolved' : 'transient'),
      surface_hint: suppliedPresentation.surface_hint || (failed ? 'banner' : 'toast'),
    };
    if (failed) {
      // Raw legacy `error` text is accepted only from a pre-contract server.
      // Current servers must provide reviewed `message` copy.
      const message = data.message || (!currentContract ? data.error : '') || fallback || fallbackMessage(response ? response.status : 0);
      data.message = message;
      // Local compatibility for existing screen code. Version-2 servers do
      // not need to transmit the deprecated mirror to updated clients.
      data.error = message;
    }
    data.request_id = requestId;
    data.support_reference = supportReference;
    return data;
  }

  function apiError(response, payload, fallback) {
    const data = normalizeResponsePayload(response, payload, fallback);
    const error = new Error(data.message || fallbackMessage(response ? response.status : 0));
    error.code = data.code || '';
    error.status = response ? response.status : 0;
    error.details = data.details || {};
    error.presentation = data.presentation || {};
    error.requestId = data.request_id || '';
    error.supportReference = data.support_reference || '';
    error.payload = data;
    error.fieldErrors = data.field_errors || data.errors || {};
    return error;
  }

  function requestHeaderValue(options, name) {
    const headers = options && options.headers;
    if (!headers) return '';
    if (typeof headers.get === 'function') return headers.get(name) || '';
    const wanted = String(name).toLowerCase();
    const key = Object.keys(headers).find(function (item) { return String(item).toLowerCase() === wanted; });
    return key ? String(headers[key] || '') : '';
  }

  function clientRequestError(kind, options) {
    const requestId = requestHeaderValue(options, 'X-Request-ID');
    const timeout = kind === 'timeout';
    const invalidResponse = kind === 'invalid_response';
    const error = new Error(
      timeout
        ? 'This is taking longer than expected. Check your connection and try again.'
        : invalidResponse
          ? 'The server returned an unreadable response. Please try again.'
          : 'The app could not reach JBL. Check your connection and try again.'
    );
    error.code = timeout ? 'client_request_timeout' : (invalidResponse ? 'client_invalid_response' : 'client_network_unavailable');
    error.status = 0;
    error.details = {};
    error.presentation = { tone: 'error', persistence: 'until_resolved', surface_hint: 'banner' };
    error.requestId = requestId;
    error.supportReference = displaySupportReference(requestId);
    error.payload = {
      ok: false,
      success: false,
      code: error.code,
      message: error.message,
      request_id: requestId,
      support_reference: error.supportReference,
      presentation: error.presentation,
    };
    return error;
  }

  async function safeFetch(url, options) {
    try {
      return await fetch(url, options);
    } catch (error) {
      if (error && error.name === 'AbortError') throw error;
      if (error && error.name === 'TimeoutError') throw clientRequestError('timeout', options);
      throw clientRequestError('network', options);
    }
  }

  function parseDisplayDate(value) {
    if (!value) return null;
    const text = String(value).trim();
    const display = text.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    const iso = display ? [text, display[3], display[2], display[1]] : text.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (iso) {
      const date = new Date(Number(iso[1]), Number(iso[2]) - 1, Number(iso[3]));
      return date.getFullYear() === Number(iso[1]) && date.getMonth() + 1 === Number(iso[2]) && date.getDate() === Number(iso[3]) ? date : null;
    }
    const date = new Date(text);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function formatDate(value) {
    const date = parseDisplayDate(value);
    if (!date) return value ? String(value) : '-';
    const day = String(date.getDate()).padStart(2, '0');
    const month = String(date.getMonth() + 1).padStart(2, '0');
    return day + '/' + month + '/' + date.getFullYear();
  }

  function formatDateTime(value) {
    if (!value) return '-';
    const text = String(value).trim();
    if (/^(?:\d{4}-\d{2}-\d{2}|\d{2}\/\d{2}\/\d{4})$/.test(text)) return formatDate(text);
    const date = new Date(text);
    if (Number.isNaN(date.getTime())) return text;
    const parts = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Africa/Nairobi', day: '2-digit', month: '2-digit', year: 'numeric',
      hour: '2-digit', minute: '2-digit', hour12: false,
    }).formatToParts(date).reduce(function (result, part) {
      if (part.type !== 'literal') result[part.type] = part.value;
      return result;
    }, {});
    return `${parts.day}/${parts.month}/${parts.year} ${parts.hour}:${parts.minute}`;
  }

  async function fetchJson(url, options) {
    const requestOptions = Object.assign({}, options || {});
    requestOptions.headers = messageHeaders(requestOptions.headers);
    const method = String(requestOptions.method || 'GET').toUpperCase();
    if (!requestHeaderValue(requestOptions, 'X-Request-ID')) {
      requestOptions.headers['X-Request-ID'] = createRequestId('miniapp-read');
    }
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      let bodyKey = '';
      if (typeof requestOptions.body === 'string') {
        try {
          const parsed = JSON.parse(requestOptions.body);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            bodyKey = parsed.client_request_id || parsed.request_id || '';
            const key = bodyKey || requestOptions.headers['Idempotency-Key'] || requestOptions.headers['X-Request-ID'] || createRequestId();
            if (!parsed.client_request_id) parsed.client_request_id = key;
            requestOptions.body = JSON.stringify(parsed);
            bodyKey = key;
          }
        } catch (_) { /* Non-JSON request bodies are still keyed by headers. */ }
      }
      const key = bodyKey || requestOptions.headers['Idempotency-Key'] || requestOptions.headers['X-Request-ID'] || createRequestId();
      Object.assign(requestOptions.headers, idempotencyHeaders(key));
    }
    const response = await safeFetch(url, requestOptions);
    let parsed = null;
    try {
      parsed = await response.json();
    } catch (_) {
      if (response.ok && response.status !== 204) throw clientRequestError('invalid_response', requestOptions);
      parsed = {};
    }
    const data = normalizeResponsePayload(response, parsed);
    if (!response.ok || data.ok === false) {
      throw apiError(response, data);
    }
    return data;
  }

  async function fetchHtml(url, options) {
    const requestOptions = Object.assign({}, options || {});
    requestOptions.headers = messageHeaders(requestOptions.headers);
    const method = String(requestOptions.method || 'GET').toUpperCase();
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      const key = requestOptions.headers['Idempotency-Key'] || requestOptions.headers['X-Request-ID'] || createRequestId();
      Object.assign(requestOptions.headers, idempotencyHeaders(key));
    }
    const response = await safeFetch(url, requestOptions);
    const html = await response.text();
    if (!response.ok) {
      let payload = {};
      try { payload = JSON.parse(html); } catch (_) { payload = {}; }
      throw apiError(response, payload);
    }
    return html;
  }

  function setButtonLoading(button, loading, label) {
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

  function setButtonFeedback(button, state, label) {
    if (!button) return;
    const nextState = state || 'idle';
    if (nextState === 'loading') return setButtonLoading(button, true, label);
    if (nextState === 'success') {
      if (!button.dataset.originalHtml) button.dataset.originalHtml = button.innerHTML;
      button.disabled = true;
      button.removeAttribute('aria-busy');
      button.dataset.feedbackState = 'success';
      button.innerHTML = '<span aria-hidden="true">&#10003;</span><span>' + escapeHtml(label || 'Saved') + '</span>';
      haptic('success');
      return;
    }
    if (nextState === 'error') {
      button.removeAttribute('aria-busy');
      button.dataset.feedbackState = 'error';
      haptic('error');
      return;
    }
    delete button.dataset.feedbackState;
    setButtonLoading(button, false);
  }

  async function runButtonAction(button, action, options) {
    const settings = options || {};
    if (!button || button.disabled) return false;
    setButtonFeedback(button, 'loading', settings.loadingLabel || 'Working');
    try {
      const protectionReason = button._miniAppCloseProtectionReason
        || ('button-action:' + (button.id || createRequestId('button')));
      button._miniAppCloseProtectionReason = protectionReason;
      const result = await protectWhile(protectionReason, action);
      if (result === false) {
        setButtonFeedback(button, 'error');
        setButtonFeedback(button, 'idle');
        return false;
      }
      if (button.isConnected) {
        setButtonFeedback(button, 'success', settings.successLabel || 'Saved');
        await new Promise(function (resolve) { window.setTimeout(resolve, settings.successDuration || 800); });
      }
      return result;
    } catch (error) {
      setButtonFeedback(button, 'error');
      throw error;
    } finally {
      if (button.isConnected) setButtonFeedback(button, 'idle');
    }
  }

  function showToast(toast, message, options) {
    const settings = options || {};
    const tone = settings.error || /(?:^|\s)(?:error|danger)-toast(?:\s|$)/.test(settings.className || '')
      ? 'error'
      : (/(?:^|\s)success(?:-toast)?(?:\s|$)/.test(settings.className || '') ? 'success' : 'info');
    if (window.MiniAppRuntime?.showToast) {
      window.MiniAppRuntime.showToast(message, { tone, timeout: settings.timeout });
      if (tone === 'error') haptic('error');
      else if (tone === 'success') haptic('success');
      return;
    }
    if (!toast) return;
    toast.textContent = message || '';
    toast.className = settings.className || ('toast visible' + (settings.error ? ' error' : ''));
    if (settings.error || /(?:^|\s)(?:error|danger)-toast(?:\s|$)/.test(toast.className)) haptic('error');
    else if (/(?:^|\s)success(?:-toast)?(?:\s|$)/.test(toast.className)) haptic('success');
    window.clearTimeout(toast._miniAppToastTimer);
    toast._miniAppToastTimer = window.setTimeout(function () {
      toast.className = settings.resetClassName || 'toast';
    }, settings.timeout || 5000);
  }

  function haptic(kind) {
    const app = window.Telegram?.WebApp;
    const feedback = app?.HapticFeedback;
    const fallback = () => {
      try { return typeof window.navigator?.vibrate === 'function' && Boolean(window.navigator.vibrate(kind === 'error' ? [35,40,35] : 35)); }
      catch (_) { return false; }
    };
    if (!feedback || (typeof app.isVersionAtLeast === 'function' && !app.isVersionAtLeast('6.1'))) return fallback();
    try {
      if (kind === 'error' || kind === 'warning' || kind === 'success') {
        feedback.notificationOccurred(kind === 'warning' ? 'warning' : kind);
      } else {
        feedback.impactOccurred(kind || 'light');
      }
      return true;
    } catch (_) {
      // Haptics are an optional Telegram enhancement. Never affect the
      // completed server-side action if a client does not support them.
      return fallback();
    }
  }

  function impactWithFallback(kind, durationMs) {
    if (haptic(kind || 'medium')) return true;
    try {
      if (typeof window.navigator?.vibrate === 'function') {
        return Boolean(window.navigator.vibrate(Math.max(1, Number(durationMs || 35))));
      }
    } catch (_) {
      // Browser vibration is also best-effort. It must never interrupt the
      // action that requested physical feedback.
    }
    return false;
  }

  function skeletonCards(count) {
    return Array.from({ length: Math.max(1, count || 3) }, function () {
      return '<article class="mini-skeleton-card" aria-hidden="true"><span></span><span></span><span></span></article>';
    }).join('');
  }

  function createServerDraft(options) {
    const settings = options || {};
    const workflow = String(settings.workflow || '');
    const contextKey = String(settings.contextKey || '');
    const baseUrl = settings.baseUrl || (
      '/api/miniapp-drafts/' + encodeURIComponent(workflow) + '/' + encodeURIComponent(contextKey) + '/'
    );
    let revision = null;
    let timer = null;
    let savePromise = null;
    let pendingPayload = null;
    const closeProtectionReason = 'server-draft:' + (workflow || 'unknown');

    function headers(method) {
      const result = { 'Content-Type': 'application/json', 'X-MiniApp-Message-Contract': MESSAGE_CONTRACT_VERSION };
      if (settings.initData) result['X-Telegram-Init-Data'] = settings.initData();
      if (settings.token) result['X-MiniApp-Context-Token'] = settings.token();
      // Portal applies the same retry-key policy to draft writes as it does to
      // workflow writes. A fresh key is correct here: draft revision locking,
      // rather than a workflow-side effect, is what makes repeated autosaves safe.
      if (!['GET', 'HEAD'].includes(String(method || 'GET').toUpperCase())) {
        const key = settings.requestId ? settings.requestId() : createRequestId('draft');
        Object.assign(result, idempotencyHeaders(key));
      }
      return result;
    }

    async function request(method, payload) {
      const response = await fetch(baseUrl, {
        method: method,
        headers: headers(method),
        body: payload === undefined ? undefined : JSON.stringify(payload),
        credentials: 'same-origin',
      });
      const data = normalizeResponsePayload(
        response,
        await response.json().catch(function () { return {}; }),
        'Draft could not be saved.',
      );
      if (!response.ok || data.ok === false) {
        const error = apiError(response, data, 'Draft could not be saved.');
        error.conflict = response.status === 409 || Boolean(data.conflict);
        throw error;
      }
      return data;
    }

    async function load() {
      const data = await request('GET');
      revision = data.draft?.revision ?? null;
      return data.draft || null;
    }

    async function save(payload) {
      // Keep the newest edit while a previous request is still in flight.
      // Dropping it here would make a fast typist lose their last change until
      // they touch the form again.
      pendingPayload = payload;
      if (savePromise) return savePromise;
      savePromise = (async function () {
        let savedDraft = null;
        while (pendingPayload !== null) {
          const nextPayload = pendingPayload;
          pendingPayload = null;
          const data = await request('POST', { payload: nextPayload, revision: revision });
          revision = data.draft.revision;
          savedDraft = data.draft;
          settings.onSaved?.(savedDraft);
        }
        setCloseProtection(closeProtectionReason, false);
        return savedDraft;
      })()
        .catch(function (error) {
          // Never replay a queued edit over a revision loaded for conflict review.
          if (error.conflict) window.clearTimeout(timer);
          settings.onError?.(error);
          throw error;
        })
        .finally(function () { savePromise = null; });
      return savePromise;
    }

    function schedule(payload, delay) {
      window.clearTimeout(timer);
      setCloseProtection(closeProtectionReason, true);
      settings.onSaving?.();
      timer = window.setTimeout(function () {
        save(payload).catch(function () { /* surfaced by onError */ });
      }, delay == null ? 700 : delay);
    }

    async function clear() {
      window.clearTimeout(timer);
      pendingPayload = null;
      // Do not let an older autosave recreate a draft immediately after it
      // has been cleared following a successful submission.
      if (savePromise) {
        try { await savePromise; } catch (_) { /* deletion is still safe */ }
      }
      await request('DELETE');
      revision = null;
      setCloseProtection(closeProtectionReason, false);
      settings.onCleared?.();
    }

    return { load: load, save: save, schedule: schedule, clear: clear };
  }

  // Shared presentation only: callers retain their workflow validators and writes.
  const formControllers = new WeakMap();
  let formControlSequence = 0;
  function bindAccessibleForm(form, options) {
    if (!form) return null;
    if (formControllers.has(form)) {
      formControllers.get(form).configure(options);
      return formControllers.get(form);
    }
    let settings = options || {};
    let errors = {};
    let notice = null;
    const outputs = new Map();
    const controls = () => Array.from(form.querySelectorAll('input,select,textarea'));
    const keyFor = control => control.name || control.dataset.field || control.dataset.documentField || control.id;
    const enabled = control => !control.disabled && !control.readOnly && control.type !== 'hidden'
      && !control.closest('[hidden],.hidden') && control.getClientRects().length > 0;
    function labelFor(control) {
      const label = control.labels?.[0] || control.closest('label');
      const source = label?.querySelector(':scope > span:not(.miniapp-required-mark)') || label;
      if (source) {
        const copy = source.cloneNode(true);
        copy.querySelectorAll('input,select,textarea,button,small,.miniapp-required-mark,.miniapp-field-error').forEach(node => node.remove());
        const text = copy.textContent.replace(/\*/g, '').trim();
        if (text) return text;
      }
      return control.getAttribute('aria-label') || control.placeholder || 'This field';
    }
    function prepare() {
      form.classList.add('miniapp-form');
      if (form.tagName === 'FORM') form.noValidate = true;
      controls().forEach(control => {
        if (control.type === 'hidden') return;
        control.id ||= `miniapp-field-${++formControlSequence}`;
        let label = control.labels?.[0] || control.closest('label');
        const wrapper = control.closest('.form-row,.laf-field') || control.parentElement;
        if (!label && wrapper?.querySelectorAll('input:not([type="hidden"]),select,textarea').length === 1) {
          label = wrapper.querySelector('label:not([for])');
          if (label) label.htmlFor = control.id;
        }
        if (label && label.querySelectorAll('input,select,textarea').length === 1) label.htmlFor = control.id;
        if (control.required && label && !label.querySelector('.miniapp-required-mark,.required-mark,.required-marker')) {
          const mark = document.createElement('span');
          mark.className = 'miniapp-required-mark'; mark.textContent = ' *'; mark.setAttribute('aria-hidden', 'true');
          let title = label.querySelector(':scope > span');
          if (!title) {
            title = document.createElement('span');
            for (const node of [...label.childNodes]) {
              if (node === control) break;
              if (node.nodeType === Node.TEXT_NODE) title.append(node);
            }
            label.insertBefore(title, control.parentNode === label ? control : label.firstChild);
          }
          title.append(mark);
        }
        if (control.required) control.setAttribute('aria-required', 'true');
        else { control.removeAttribute('aria-required'); label?.querySelector('.miniapp-required-mark')?.remove(); }
        if (/(^|_)phone$/.test(control.name) && control.type === 'text') {
          control.type = 'tel'; control.inputMode = 'tel'; control.autocomplete ||= 'tel';
        }
        if (control.type === 'file' && !control.labels?.length && !control.hasAttribute('aria-label')) control.setAttribute('aria-label', 'Choose supporting files');
        if (settings.alignFields && label && control.parentElement === label
            && label.parentElement.matches('.form-grid,.product-configuration-panel,.assessment-questions')
            && !['checkbox','radio','hidden'].includes(control.type)
            && label.querySelectorAll('input,select,textarea').length === 1) {
          label.parentElement.classList.add('miniapp-aligned-grid');
          label.classList.add('miniapp-aligned-field');
          let caption = label.querySelector(':scope > .miniapp-field-caption');
          if (!caption) {
            caption = label.querySelector(':scope > span:not(.miniapp-field-feedback)');
            if (!caption) {
              caption = document.createElement('span');
              for (const node of [...label.childNodes]) {
                if (node === control) break;
                if (node.nodeType === Node.TEXT_NODE) caption.append(node);
              }
              label.prepend(caption);
            }
            caption.classList.add('miniapp-field-caption');
          }
          // Preserve rich captions (for example numbered analyst questions),
          // while keeping explanatory notes in the feedback track.
          for (const node of [...label.childNodes]) {
            if (node === control) break;
            if (node !== caption && !(node.nodeType === Node.ELEMENT_NODE && node.matches('small,.miniapp-field-feedback'))) {
              caption.insertBefore(node, caption.querySelector(':scope > .miniapp-required-mark'));
            }
          }
          let feedback = label.querySelector(':scope > .miniapp-field-feedback');
          if (!feedback) {
            feedback = document.createElement('span'); feedback.className = 'miniapp-field-feedback';
            label.append(feedback);
          }
          label.querySelectorAll(':scope > small').forEach(note => feedback.append(note));
        }
      });
    }
    function messageFor(control) {
      const custom = settings.validators?.[keyFor(control)]?.(control.value, control, form);
      if (custom) return custom;
      const label = labelFor(control);
      if (control.required && ((['checkbox', 'radio'].includes(control.type) && !control.checked)
        || (!['checkbox', 'radio'].includes(control.type) && !String(control.value || '').trim()))) {
        if (control.type === 'radio' && controls().some(other => other.name === control.name && other.checked)) return '';
        return ['SELECT', 'INPUT'].includes(control.tagName) && (control.tagName === 'SELECT' || control.type === 'checkbox')
          ? `Choose ${label.toLowerCase()}.` : `Enter ${label.toLowerCase()}.`;
      }
      if (control.validity && !control.validity.valid) return control.validity.customError
        ? control.validationMessage : `Check ${label.toLowerCase()}: ${control.validationMessage}`;
      return '';
    }
    function collect() {
      prepare();
      const result = {};
      controls().filter(enabled).forEach(control => {
        const message = messageFor(control);
        if (message) result[keyFor(control)] = message;
      });
      return Object.assign(result, settings.validate?.(form) || {});
    }
    function findControl(key) {
      return settings.resolveField?.(key) || controls().find(control => [keyFor(control), control.id].includes(key))
        || form.querySelector(`[data-error-target="${String(key).replace(/[^a-z0-9_-]/gi, '')}"]`);
    }
    function associate(control, output, add) {
      const ids = new Set((control.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
      if (add) ids.add(output.id); else ids.delete(output.id);
      if (ids.size) control.setAttribute('aria-describedby', Array.from(ids).join(' '));
      else control.removeAttribute('aria-describedby');
    }
    function show(nextErrors, focus = true) {
      prepare(); errors = Object.fromEntries(Object.entries(nextErrors || {}).filter(([, message]) => Boolean(message)));
      outputs.forEach((output, control) => {
        output.hidden = true; output.textContent = ''; associate(control, output, false);
        control.removeAttribute('aria-invalid');
      });
      const entries = Object.entries(errors);
      entries.forEach(([key, message]) => {
        const control = findControl(key);
        if (!control) return;
        let output = outputs.get(control);
        if (!output) {
          output = document.createElement('small'); output.className = 'miniapp-field-error';
          output.id = `${control.id}-error`;
          const feedback = control.closest('.miniapp-aligned-field')?.querySelector(':scope > .miniapp-field-feedback');
          if (feedback) feedback.append(output); else control.insertAdjacentElement('afterend', output);
          outputs.set(control, output);
        }
        output.textContent = String(message); output.hidden = false;
        control.setAttribute('aria-invalid', 'true'); associate(control, output, true);
      });
      notice?.remove(); notice = null;
      if (!entries.length) return false;
      // Field errors belong beside fields, not in a duplicate list above them.
      // Keep one notice only for failures that cannot be attached to a field.
      const unassigned = entries.find(([key]) => !findControl(key) && !settings.isFieldError?.(key));
      if (unassigned) {
        notice = document.createElement('p'); notice.className = 'miniapp-form-notice';
        notice.tabIndex = -1; notice.setAttribute('role', 'alert');
        notice.textContent = String(unassigned[1]); form.prepend(notice);
      }
      if (focus) {
        for (const [key] of entries) {
          const control = findControl(key);
          if (control && !control.closest('[hidden],.hidden') && control.getClientRects().length) {
            control.focus(); control.scrollIntoView?.({block: 'center'}); break;
          }
          // Multi-step editors can open the section containing this field.
          if (settings.focusField?.(key) === true) break;
        }
        if (unassigned && !entries.some(([key]) => findControl(key))) notice?.focus();
      }
      return true;
    }
    function validate() { return !show(collect()); }
    function corrected(event) {
      prepare();
      const control = event.target;
      const key = keyFor(control);
      if (!(key in errors) && !Object.keys(errors).some(name => findControl(name) === control)) return;
      const next = collect();
      // Do not flag untouched fields while somebody corrects a prior submission.
      const remaining = Object.fromEntries(Object.keys(errors).filter(name => next[name]).map(name => [name, next[name]]));
      show(remaining, false);
    }
    const submit = event => {
      if (!validate()) { event.preventDefault(); event.stopImmediatePropagation(); }
    };
    const reset = () => show({}, false);
    const phoneBlur = event => {
      const control = event.target;
      if (!/(^|_)phone$/.test(control.name || '') || control.readOnly || control.disabled) return;
      const normalized = normalizeKenyanPhone(control.value);
      if (!normalized || control.value === normalized) return;
      control.value = normalized;
      control.dispatchEvent(new Event('input', {bubbles: true}));
    };
    form.addEventListener('submit', submit, true);
    form.addEventListener('input', corrected);
    form.addEventListener('change', corrected);
    form.addEventListener('reset', reset);
    form.addEventListener('focusout', phoneBlur);
    const controller = {
      collect, show, validate, clear: reset,
      clearField(key) { const next = {...errors}; delete next[key]; return show(next, false); },
      configure(next) { settings = {...settings, ...next}; prepare(); },
      dispose() {
        form.removeEventListener('submit', submit, true); form.removeEventListener('input', corrected);
        form.removeEventListener('change', corrected); form.removeEventListener('reset', reset);
        form.removeEventListener('focusout', phoneBlur);
        reset(); outputs.forEach(output => output.remove()); formControllers.delete(form);
      },
    };
    formControllers.set(form, controller); prepare(); return controller;
  }

  function normalizeKenyanPhone(value) {
    const raw = String(value || '').trim();
    if (!raw || !/^[+\d\s()\-]+$/.test(raw) || (raw.includes('+') && (!raw.startsWith('+') || (raw.match(/\+/g) || []).length > 1))) return '';
    let digits = raw.replace(/\D/g, '');
    if (digits.startsWith('00254')) digits = digits.slice(2);
    else if (digits.startsWith('005')) digits = `254${digits.slice(3)}`;
    if (/^2540[17]\d{8}$/.test(digits)) digits = `254${digits.slice(4)}`;
    else if (/^0[17]\d{8}$/.test(digits)) digits = `254${digits.slice(1)}`;
    else if (/^[17]\d{8}$/.test(digits)) digits = `254${digits}`;
    return /^254[17]\d{8}$/.test(digits) && !digits.startsWith('254199') ? digits : '';
  }

  function installAccessibleForms(root, options) {
    const scope = root || document;
    const mount = () => scope.querySelectorAll('form:not([method="dialog"])').forEach(form => bindAccessibleForm(form, options));
    mount();
    const observer = new MutationObserver(mount);
    observer.observe(scope === document ? document.body : scope, {childList: true, subtree: true});
    return () => observer.disconnect();
  }

  function bindCreationDraft(form, options) {
    const settings = options || {};
    if (!form || !settings.contextKey) return null;
    let ready = false, prompt = null, loading = null, generation = 0, retry = null;
    const status = () => settings.status || form.querySelector('[data-draft-status]');
    const text = message => { if (status()) status().textContent = message; };
    const collect = () => ({...Object.fromEntries(Array.from(form.elements).filter(control =>
      control.name && !['file', 'password', 'submit', 'button', 'hidden'].includes(control.type)
      && !/(token|init_data|signature|otp|request_id)/i.test(control.name)
    ).map(control => [control.name, control.type === 'checkbox' ? control.checked : control.value])), ...settings.collect?.()});
    const draft = createServerDraft({...settings,
      onSaved: () => { retry?.remove(); retry = null; text('Draft saved'); setCloseProtection(`creation-draft:${settings.workflow}`, false); },
      onError: error => {
        ready = !error.conflict;
        text(error.conflict ? 'Draft changed on another device. Reopen this form to review it.' : 'Draft not saved. Your entered values remain here.');
        if (!retry && status()) {
          retry = document.createElement('button'); retry.type = 'button'; retry.textContent = 'Retry draft';
          retry.onclick = async () => {
            retry.remove(); retry = null;
            if (error.conflict) await load(); else draft.schedule(collect(), 0);
          };
          status().insertAdjacentElement('afterend', retry);
        }
      },
    });
    const restore = async payload => {
      for (const control of Array.from(form.elements)) {
        if (!control.name || !(control.name in payload) || ['file', 'password', 'hidden'].includes(control.type)) continue;
        if (control.type === 'checkbox') control.checked = Boolean(payload[control.name]);
        else control.value = String(payload[control.name] ?? '');
      }
      const warning = await settings.restore?.(payload);
      formControllers.get(form)?.clear();
      const hasFiles = Array.from(form.elements).some(control => control.type === 'file');
      text(warning || (hasFiles ? 'Draft restored. Reselect any files before submitting.' : 'Draft restored.'));
      setCloseProtection(`creation-draft:${settings.workflow}`, false);
    };
    async function load() {
      if (ready || loading || prompt) return loading;
      const started = generation;
      loading = (async () => {
        try {
          const existing = await draft.load();
          if (!existing) { ready = true; if (generation !== started) draft.schedule(collect()); return; }
          prompt = document.createElement('aside'); prompt.className = 'miniapp-draft-prompt';
          const title = document.createElement('strong'); title.textContent = 'You have a saved draft'; prompt.append(title);
          for (const [label, action] of [['Restore', async () => restore(existing.payload)], ['Discard', async () => { await draft.clear(); text('Draft discarded'); }]]) {
            const button = document.createElement('button'); button.type = 'button';
            const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            icon.setAttribute('viewBox', '0 0 24 24'); icon.setAttribute('aria-hidden', 'true');
            icon.innerHTML = label === 'Restore'
              ? '<path d="M3 10a9 9 0 1 1 2 8M3 4v6h6"/>'
              : '<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7"/>';
            button.append(icon, document.createTextNode(label));
            button.dataset.draftAction = label.toLowerCase();
            button.onclick = async () => {
              prompt.querySelectorAll('button').forEach(item => { item.disabled = true; });
              try { await action(); prompt.remove(); prompt = null; ready = true; }
              catch (_) { prompt?.querySelectorAll('button').forEach(item => { item.disabled = false; }); text('Could not recover the draft. Try again.'); }
            };
            prompt.append(button);
          }
          form.prepend(prompt);
        } catch (_) { text('Draft recovery unavailable. Your entered values remain here.'); }
        finally { loading = null; }
      })();
      return loading;
    }
    function changed() {
      generation += 1;
      setCloseProtection(`creation-draft:${settings.workflow}`, true);
      if (ready) draft.schedule(collect());
    }
    form.addEventListener('input', changed); form.addEventListener('change', changed);
    return {load, async clear() {
      ready = false; prompt?.remove(); prompt = null;
      retry?.remove(); retry = null;
      try { await draft.clear(); ready = true; }
      catch (_) { text('Submitted. The recovery draft could not be cleared; discard it if it reappears.'); }
      setCloseProtection(`creation-draft:${settings.workflow}`, false);
    }};
  }

  function createUiContext(key) {
    const storageKey = `miniapp-ui:${String(key || '')}`;
    function read() {
      try {
        const value = JSON.parse(window.sessionStorage.getItem(storageKey) || '{}');
        return value && typeof value === 'object' ? value : {};
      } catch (_) { return {}; }
    }
    function write(value) {
      try { window.sessionStorage.setItem(storageKey, JSON.stringify(value || {})); } catch (_) {}
    }
    return { read: read, write: write };
  }

  // One native primary action per page. Dispatch through the existing DOM
  // button so form validation, confirmation and idempotency remain unchanged.
  let mainActionOwner = null;
  function bindMainAction(options) {
    const settings = options || {};
    const telegram = settings.telegram || telegramWebApp();
    let action = null, bound = false, disposed = false, scheduled = false;
    const native = telegram?.MainButton;
    function click() { if (action?.isConnected && !action.disabled) action.click(); }
    function release() {
      if (bound) { try { native?.offClick?.(click); } catch (_) {} }
      bound = false;
      if (action?.classList.contains('miniapp-native-action')) action.classList.remove('miniapp-native-action');
      if (action?.hasAttribute('aria-hidden')) action.removeAttribute('aria-hidden');
      action = null;
      try { native?.hideProgress?.(); native?.hide?.(); } catch (_) {}
    }
    const controller = {sync, dispose() {
      disposed = true; observer.disconnect(); window.removeEventListener('pagehide', controller.dispose);
      release(); if (mainActionOwner === controller) mainActionOwner = null;
    }};
    function sync() {
      if (disposed) return;
      let next;
      try { next = settings.resolve?.(); } catch (_) { next = null; }
      if (next !== action) release();
      if (!next || !native || !telegram?.initData || typeof native.onClick !== 'function') { release(); return; }
      if (mainActionOwner !== controller) { mainActionOwner?.dispose(); mainActionOwner = controller; }
      action = next;
      try {
        native.setText(next.dataset.mainAction || next.dataset.primaryAction || next.textContent.trim() || 'Continue');
        if (next.disabled) native.disable?.(); else native.enable?.();
        if (next.getAttribute('aria-busy') === 'true' || settings.busy?.()) native.showProgress?.(false);
        else native.hideProgress?.();
        if (!bound) { native.onClick(click); bound = true; }
        native.show();
        // Keep layout/visibility checks stable while removing the duplicate
        // visual action and its keyboard stop. Programmatic click still works.
        if (!next.classList.contains('miniapp-native-action')) next.classList.add('miniapp-native-action');
        if (next.getAttribute('aria-hidden') !== 'true') next.setAttribute('aria-hidden', 'true');
      } catch (_) { release(); }
    }
    const observer = new MutationObserver(() => {
      if (scheduled || disposed) return;
      scheduled = true; queueMicrotask(() => { scheduled = false; sync(); });
    });
    observer.observe(document.body, {subtree:true, childList:true, attributes:true,
      attributeFilter:['hidden', 'disabled', 'aria-busy', 'class']});
    window.addEventListener('pagehide', controller.dispose);
    sync(); return controller;
  }

  function renderSettingsAccount(target, account) {
    if (!target) return;
    target.hidden = false;
    const data = account || {};
    target.replaceChildren();
    const heading = document.createElement('div');
    heading.className = 'miniapp-settings-account-heading';
    const title = document.createElement('strong');
    title.textContent = displayName(data.display_name) || 'My account';
    const subtitle = document.createElement('span');
    subtitle.textContent = data.workflow_label || 'Mini App access';
    heading.append(title, subtitle);

    const facts = document.createElement('div');
    facts.className = 'miniapp-settings-account-facts';
    const entries = [];
    if (data.telegram_username) entries.push(['Telegram', '@' + String(data.telegram_username).replace(/^@/, '')]);
    else entries.push(['Telegram', data.telegram_linked ? 'Linked' : 'Link pending']);
    if (data.email) entries.push(['Email', data.email]);
    if (data.phone_number) entries.push(['Contact', data.phone_number]);
    if (Array.isArray(data.roles) && data.roles.length) entries.push(['Role', data.roles.map((role) => role.label || role.key).join(', ')]);
    if (Array.isArray(data.branches) && data.branches.length) entries.push(['Branch scope', data.branches.join(', ')]);
    if (Array.isArray(data.products) && data.products.length) entries.push(['Product scope', data.products.join(', ')]);
    entries.forEach(function (entry) {
      const row = document.createElement('div');
      const label = document.createElement('span');
      const value = document.createElement('strong');
      label.textContent = entry[0];
      if (entry[0] === 'Contact') value.appendChild(phoneNode(entry[1]));
      else value.textContent = entry[1];
      row.append(label, value);
      facts.appendChild(row);
    });
    const note = document.createElement('p');
    note.className = 'miniapp-settings-account-note';
    note.textContent = 'Account details and workflow access are managed by JBL administrators. Contact an administrator to correct them.';
    target.append(heading, facts, note);
  }

  // Apply Telegram's current palette before application bootstrap. Pages that
  // load this shared utility in <head> avoid a light flash in a dark Telegram
  // session; bindMiniAppTheme adds the live themeChanged subscription later.
  applyMiniAppTheme(telegramWebApp());

  window.MiniAppUtils = {
    displayName: displayName,
    formatMoney: formatMoney,
    phoneHref: phoneHref,
    phoneLink: phoneLink,
    phoneNode: phoneNode,
    hydratePhoneLinks: hydratePhoneLinks,
    apiError: apiError,
    escapeHtml: escapeHtml,
    fetchHtml: fetchHtml,
    fetchJson: fetchJson,
    formatDate: formatDate,
    formatDateTime: formatDateTime,
    formBody: formBody,
    initDataHeader: initDataHeader,
    initTelegram: initTelegram,
    setCloseProtection: setCloseProtection,
    clearCloseProtection: clearCloseProtection,
    canNavigatePage: canNavigatePage,
    protectWhile: protectWhile,
    bindFormCloseProtection: bindFormCloseProtection,
    bindMiniAppTheme: bindMiniAppTheme,
    haptic: haptic,
    impactWithFallback: impactWithFallback,
    skeletonCards: skeletonCards,
    createServerDraft: createServerDraft,
    bindAccessibleForm: bindAccessibleForm,
    normalizeKenyanPhone: normalizeKenyanPhone,
    installAccessibleForms: installAccessibleForms,
    bindCreationDraft: bindCreationDraft,
    bindMainAction: bindMainAction,
    createUiContext: createUiContext,
    renderSettingsAccount: renderSettingsAccount,
    createRequestId: createRequestId,
    ensureRequestId: ensureRequestId,
    idempotencyHeaders: idempotencyHeaders,
    setXhrIdempotencyHeaders: setXhrIdempotencyHeaders,
    singleFlight: singleFlight,
    handledMessageCodes: handledMessageCodes,
    messageHeaders: messageHeaders,
    normalizeResponsePayload: normalizeResponsePayload,
    displaySupportReference: displaySupportReference,
    clientRequestError: clientRequestError,
    runButtonAction: runButtonAction,
    setButtonFeedback: setButtonFeedback,
    setButtonLoading: setButtonLoading,
    showToast: showToast,
  };
})();
