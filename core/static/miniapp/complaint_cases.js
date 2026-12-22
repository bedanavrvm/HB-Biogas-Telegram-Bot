(function () {
  'use strict';

  const apiClient = window.ComplaintCasesMiniAppApi;
  const utils = window.MiniAppUtils || {};
  const telegram = utils.initTelegram ? utils.initTelegram() : window.Telegram?.WebApp;
  const $ = id => document.getElementById(id);
  let reportOwner = '';
  function saveComplaintReportState() {
    if (!reportOwner) return;
    const fields = {};
    for (const input of $('globalFilters').elements) if (input.name && !['search', 'query'].includes(input.name)) fields[input.name] = input.type === 'checkbox' ? input.checked : input.value;
    try {sessionStorage.setItem('complaint-report-session', JSON.stringify({owner:reportOwner,fields,
      panel:state.reportPanel,slide:state.reportChartSlide,display:state.reportChartDisplay,granularity:state.reportGranularity,
      drill:state.reportDrill,charts:window.ComplaintReportCharts?.snapshot()}));} catch (_) {}
  }
  async function restoreComplaintReportState() {
    if (!state.initData || !crypto.subtle) return;
    reportOwner = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(state.initData+'|'+state.groupId)))).map(byte=>byte.toString(16).padStart(2,'0')).join('');
    try {
      const saved = JSON.parse(sessionStorage.getItem('complaint-report-session') || 'null');
      if (saved?.owner !== reportOwner) return;
      for (const [name,value] of Object.entries(saved.fields||{})) {
        const input = $('globalFilters').elements.namedItem(name); if (!input) continue;
        if (input.type === 'checkbox') input.checked = Boolean(value);
        else {if (input.tagName === 'SELECT' && value && ![...input.options].some(option=>option.value===value)) input.add(new Option(String(value),String(value)));input.value=String(value);}
      }
      if (['operations','performance','insights'].includes(saved.panel)) state.reportPanel = saved.panel;
      state.reportChartSlide = Number(saved.slide)||0; state.reportChartDisplay = saved.display==='list'?'list':'carousel';
      state.reportGranularity = ['day','week','month','year'].includes(saved.granularity)?saved.granularity:'month';
      document.querySelectorAll('.chart-granularity select').forEach(select => {select.value=state.reportGranularity;});
      state.reportDrill = saved.drill || null; window.ComplaintReportCharts?.restore(saved.charts);
      $('complaintChartSelection').hidden=!state.reportDrill;
      if(state.reportDrill)$('complaintChartSelection').textContent=state.reportDrill.label+' ×';
      updateReportDateControls();
    } catch (_) {}
  }
  const state = {
    groupId: document.body.dataset.groupId || '',
    initData: telegram?.initData || '',
    status: 'pending', query: '', page: 1, pages: 1,
    queueFilters: {branch:'', category:'', county:'', order:'oldest', date_mode:'all', date_from:'', date_to:'', report_month:'', report_year:'', report_quarter:'1'}, queueSequence: 0, queueFilterReturnFocus: null,
    capabilities: new Set(), currentCase: null, submitting: false,
    debounce: null, queueAbort: null, summaryAbort: null, reportRefreshSequence: 0,
    suggestionTimer: null, suggestionSequence: 0, suggestionUnavailableUntil: 0,
    locationSource: '', suggestedCategory: null, categoryInferenceToken: '', categorySuggestionCache: new Map(), latitude: '', longitude: '',
    workspace: 'queue', returnWorkspace: 'queue', globalLoaded: false,
    globalOverview: null, globalPage: 1, globalPages: 1, globalPageSize: 50,
    globalSort: '-date_reported', reportGridApi: null, reportGridZoom: null, reportGridLoading: false,
    reportGridCopyTimer: null, reportGridCopyPointerId: null, reportGridCopyStart: null, reportGridCopyReadyCell: null,
    categoryChartType: 'bar', reportGranularity: 'month',
    reportChartDisplay: (() => { try { return localStorage.getItem('complaint-report-chart-display') === 'list' ? 'list' : 'carousel'; } catch (error) { return 'carousel'; } })(),
    reportPanel:'operations', reportChartSlide: 0, reportChartTouchStart: null,
    reportFilterSheetOpen: false, reportFilterSnapshot: null, reportFilterReturnFocus: null,
    reportSummarySequence: 0, reportTableSequence: 0, reportSearchTimer: null,
    reportTableAbortController: null,
    evidence: { create: [], resolve: [], comment: [], reopen: [] },
    categoryDescriptions: new Map(),
    locationOptions: { branches: [], counties: [], sub_counties: [] },
    locationOptionsLoading: false, locationOptionsSequence: 0,
    evidenceLimits: { max_files: 10, max_file_size_mb: 10, max_total_upload_mb: 30 },
    cameraStream: null, cameraTarget: '', cameraReplaceId: '', cameraSessionStartCount: 0,
    mediaViewerObjectUrl: '', mediaViewerRestoreFocus: null,
    mediaViewerMode: '', mediaViewerTarget: '', mediaViewerItemId: '',
    mediaViewerRequestSequence: 0, mediaViewerAbort: null, persistedEvidence: [],
    categoriesAvailable: false,
    exportObjectUrl: '', exportDownloadUrl: '', exportFilename: '', exportFile: null,
    errorRetry: null,
    pendingWrites: new Map(),
    errorRetryTimer: null,
    voiceInput: { enabled: false, max_seconds: 30, fields: [] },
  };
  let voiceRecorder = null;
  let voiceStream = null;
  let voiceChunks = [];
  let voiceStartedAt = 0;
  let voiceStopTimer = null;
  let discardVoiceOnStop = false;
  let activeVoiceAttempt = null;
  const acceptedVoiceAttempts = {};
  const VOICE_LANGUAGE_KEY = 'portal:voice-language';
  const VOICE_LANGUAGE_ORDER = ['auto', 'en', 'sw'];
  const VOICE_LANGUAGE_LABELS = { auto: 'Auto', en: 'ENG', sw: 'KIS' };
  utils.installAccessibleForms?.();
  let creationDraft = null;
  const contactValidators = {
    customer_id: value => /^\d{1,9}$/.test(String(value).trim()) ? '' : 'Enter a National ID using 1 to 9 digits.',
    customer_phone: value => normalizedKenyanPhone(value) ? '' : 'Enter a valid Kenyan mobile number.',
    secondary_phone: (value, input, formNode) => !String(value).trim() ? '' : !normalizedKenyanPhone(value)
      ? 'Enter a valid secondary mobile number.' : normalizedKenyanPhone(value) === normalizedKenyanPhone(formNode.elements.customer_phone?.value)
        ? 'Use a different number for the secondary mobile.' : '',
  };
  utils.bindAccessibleForm?.($('createCaseForm'), {validators: contactValidators, validate: formNode => {
    const constituency = formNode.elements.sub_county;
    return state.locationOptionsLoading ? {sub_county: 'Wait for the location choices to finish loading.'}
      : state.hbIntake && !constituency.value ? {}
      : constituency.disabled || ![...constituency.options].some(option => option.value && option.value === constituency.value)
        ? {sub_county: 'Choose a constituency within the selected county.'} : {};
  }});
  utils.bindAccessibleForm?.($('completeDetailsForm'), {validators: contactValidators});

  function requestId(prefix) {
    return utils.createRequestId
      ? utils.createRequestId(prefix || 'complaint')
      : `${prefix || 'complaint'}-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }
  function can(key) { return state.capabilities.has(key); }
  function notify(message, error, feedback = 'success') {
    if (!error) clearPresentedError();
    if (window.MiniAppRuntime?.showToast) {
      window.MiniAppRuntime.showToast(message, { tone: error ? 'error' : 'success' });
      utils.haptic?.(error ? 'error' : feedback);
      return;
    }
    const node = $('toast');
    node.textContent = message || '';
    node.classList.toggle('error', !!error);
    node.classList.add('visible');
    utils.haptic?.(error ? 'error' : feedback);
    clearTimeout(node._timer);
    node._timer = setTimeout(() => node.classList.remove('visible'), 4000);
  }
  function pendingWriteId(key, prefix) {
    if (!state.pendingWrites.has(key)) state.pendingWrites.set(key, requestId(prefix));
    return state.pendingWrites.get(key);
  }
  function settleWrite(key, error) {
    const status = Number(error?.status || 0);
    if (!error || (status >= 400 && status < 500)) state.pendingWrites.delete(key);
  }
  function clearPresentedError() {
    const banner = $('errorBanner');
    if (banner) banner.hidden = true;
    state.errorRetry = null;
    if (state.errorRetryTimer) clearInterval(state.errorRetryTimer);
    state.errorRetryTimer = null;
  }
  function focusErrorField(error) {
    const fieldErrors = error.fieldErrors || error.payload?.field_errors || error.payload?.errors;
    if (fieldErrors && Object.keys(fieldErrors).length) {
      const formNode = [$('createCaseForm'), $('completeDetailsForm'), $('commentForm'), $('resolveForm'), $('reopenForm')]
        .find(node => node?.getClientRects().length && !node.closest('[hidden]'));
      if (formNode) { utils.bindAccessibleForm?.(formNode)?.show(fieldErrors); return; }
    }
    const fields = Array.isArray(error?.details?.fields)
      ? error.details.fields : (error?.details?.field ? [error.details.field] : []);
    let first = null;
    fields.forEach(name => {
      const node = document.getElementsByName(String(name))[0];
      if (!node) return;
      node.setAttribute('aria-invalid', 'true');
      if (!first) first = node;
    });
    if (first) first.focus({ preventScroll: false });
  }
  function presentError(error, retry) {
    if (!error || error.name === 'AbortError') return;
    const presentation = error.presentation || error.payload?.presentation || {};
    if (presentation.surface_hint === 'toast' && presentation.persistence === 'transient') {
      notify(error.message || 'We could not complete that action.', true);
      return;
    }
    const banner = $('errorBanner');
    if (!banner) { notify(error.message || 'We could not complete that action.', true); return; }
    state.errorRetry = typeof retry === 'function' ? retry : null;
    $('errorBannerTitle').textContent = presentation.tone === 'warning' ? 'Please check' : 'Action needed';
    $('errorBannerMessage').textContent = error.message || 'We could not complete that action.';
    const reference = String(error.supportReference || error.payload?.support_reference || utils.displaySupportReference?.(error.requestId || error.payload?.request_id) || '').trim();
    $('errorBannerReference').textContent = reference ? `Reference: ${reference}` : '';
    $('errorBannerReference').hidden = !reference;
    $('errorBannerRetry').hidden = !state.errorRetry;
    $('errorBannerCloseApp').hidden = !['authentication_required', 'outdated_client'].includes(error.code || error.payload?.code || '');
    $('errorBannerDismiss').hidden = presentation.persistence === 'until_resolved';
    banner.hidden = false;
    const retryAfter = Math.min(300, Math.max(0, Number(error.details?.retry_after || 0)));
    if (state.errorRetry && retryAfter) {
      let remaining = Math.ceil(retryAfter);
      const retryButton = $('errorBannerRetry');
      retryButton.disabled = true;
      retryButton.textContent = `Try Again in ${remaining}s`;
      state.errorRetryTimer = setInterval(() => {
        remaining -= 1;
        if (remaining > 0) { retryButton.textContent = `Try Again in ${remaining}s`; return; }
        clearInterval(state.errorRetryTimer); state.errorRetryTimer = null;
        retryButton.disabled = false; retryButton.textContent = 'Try Again';
      }, 1000);
    } else {
      $('errorBannerRetry').disabled = false;
      $('errorBannerRetry').textContent = 'Try Again';
    }
    focusErrorField(error);
    banner.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    utils.haptic?.('error');
  }
  function json(path, payload, requestSettings) {
    return apiClient.postJson(path, Object.assign({ group_id: state.groupId }, payload || {}), state.initData, utils, requestSettings);
  }
  function getJson(path, params, requestSettings) {
    return apiClient.getJson(path, Object.assign({ group_id: state.groupId }, params || {}), state.initData, utils, requestSettings);
  }
  function form(path, data, groupId) {
    return apiClient.postForm(path, data, state.initData, groupId || state.groupId, utils);
  }
  function textNode(tag, value, className) {
    const node = document.createElement(tag);
    node.textContent = value == null ? '' : String(value);
    if (className) node.className = className;
    return node;
  }
  function iconNode(name, className) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', ['lucide', className || ''].filter(Boolean).join(' '));
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', `#lucide-${name}`);
    svg.appendChild(use);
    return svg;
  }
  function buttonWithIcon(label, icon, className) {
    const button = document.createElement('button');
    button.type = 'button';
    if (className) button.className = className;
    button.append(iconNode(icon), textNode('span', label));
    return button;
  }
  async function copyReportCell(cell) {
    const rowIndex = Number(cell?.closest('.ag-row')?.getAttribute('row-index'));
    const columnId = cell?.getAttribute('col-id');
    if (!Number.isInteger(rowIndex) || !columnId || !state.reportGridApi) return false;
    const row = state.reportGridApi.getDisplayedRowAtIndex(rowIndex);
    const column = state.reportGridApi.getColumn(columnId);
    const value = String(cell.innerText || '').trim();
    if (!row || !column || !value) return false;
    try {
      await navigator.clipboard.writeText(value);
      notify(`Copied: ${value}`);
      return true;
    } catch (_) {
      notify('Copy was unavailable on this device.', true);
      return false;
    }
  }
  function clearReportGridCopy() {
    clearTimeout(state.reportGridCopyTimer);
    state.reportGridCopyTimer = null;
    state.reportGridCopyPointerId = null;
    state.reportGridCopyStart = null;
    state.reportGridCopyReadyCell = null;
  }
  function bindReportGridCopy() {
    const grid = $('complaintReportGrid');
    if (grid.dataset.copyBound === 'true') return;
    grid.dataset.copyBound = 'true';
    grid.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0 || event.target.closest('a, button, input, textarea, select')) return;
      const cell = event.target.closest('.ag-cell');
      if (!cell || !grid.contains(cell)) return;
      clearReportGridCopy();
      state.reportGridCopyPointerId = event.pointerId;
      state.reportGridCopyStart = { x: event.clientX, y: event.clientY, cell };
      state.reportGridCopyTimer = setTimeout(() => {
        const current = state.reportGridCopyStart;
        if (!current || event.pointerId !== state.reportGridCopyPointerId) return;
        state.reportGridCopyTimer = null;
        state.reportGridCopyReadyCell = current.cell;
        utils.haptic?.('light');
      }, 500);
    });
    grid.addEventListener('pointermove', event => {
      const start = state.reportGridCopyStart;
      if (!start || event.pointerId !== state.reportGridCopyPointerId) return;
      if (Math.abs(event.clientX - start.x) > 8 || Math.abs(event.clientY - start.y) > 8) clearReportGridCopy();
    });
    const finish = event => {
      const readyCell = event.pointerId === state.reportGridCopyPointerId ? state.reportGridCopyReadyCell : null;
      if (readyCell && event.type === 'pointerup') {
        event.preventDefault();
        void copyReportCell(readyCell);
      }
      if (event.pointerId === state.reportGridCopyPointerId) clearReportGridCopy();
    };
    grid.addEventListener('pointerup', finish);
    grid.addEventListener('pointercancel', finish);
  }

  function savedVoiceLanguage() {
    try {
      const value = localStorage.getItem(VOICE_LANGUAGE_KEY) || 'auto';
      return VOICE_LANGUAGE_ORDER.includes(value) ? value : 'auto';
    } catch (_) { return 'auto'; }
  }
  function detectedLanguageLabel(language) {
    const value = String(language || '').trim().toLowerCase();
    if (value === 'en' || value.startsWith('english')) return 'English';
    if (value === 'sw' || value.startsWith('swahili') || value.startsWith('kiswahili')) return 'Kiswahili';
    return value;
  }
  function voiceWidgetMarkup(fieldName, inputId) {
    const language = savedVoiceLanguage();
    return `<div class="voice-input" data-voice-field="${fieldName}" data-input-id="${inputId}" data-language-mode="${language}">
      <button type="button" class="voice-record-button" data-voice-action="record" aria-pressed="false" aria-label="Start voice input" title="Start voice input">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/></svg><span class="voice-record-label">Voice input</span>
      </button>
      <button type="button" class="voice-language-button" data-voice-action="language" aria-label="Recording language: ${VOICE_LANGUAGE_LABELS[language]}. Tap to change.">${VOICE_LANGUAGE_LABELS[language]}</button>
      <small class="voice-status" role="status" aria-live="polite" hidden></small>
      <div class="voice-review" hidden>
        <div class="voice-review-text"><p class="voice-transcript" aria-label="Transcription to review"></p><small class="voice-detected-language"></small></div>
        <div class="voice-review-actions" aria-label="Transcription actions">
          <button type="button" data-voice-action="append" aria-label="Append transcription">Append</button>
          <button type="button" data-voice-action="replace" aria-label="Replace text with transcription">Replace</button>
          <button type="button" data-voice-action="retry" aria-label="Transcribe recording again">Retry</button>
          <button type="button" class="voice-action-cancel" data-voice-action="cancel" aria-label="Cancel transcription">Cancel</button>
        </div>
      </div>
    </div>`;
  }
  function setVoiceStatus(widget, message, statusName) {
    const node = widget?.querySelector('.voice-status');
    if (!node) return;
    node.textContent = message || ''; node.dataset.state = statusName || ''; node.hidden = !message;
  }
  function voiceMimeType() {
    return ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']
      .find(value => window.MediaRecorder?.isTypeSupported?.(value)) || '';
  }
  function releaseVoiceStream() {
    clearTimeout(voiceStopTimer); voiceStopTimer = null;
    voiceStream?.getTracks?.().forEach(track => track.stop());
    voiceStream = null; voiceRecorder = null;
  }
  function caseIdForVoiceField(fieldName) {
    return fieldName === 'complaint_description' ? '' : String(state.currentCase?.case_id || '');
  }
  function groupIdForVoiceField(fieldName) {
    return fieldName === 'complaint_description'
      ? state.groupId
      : String(state.currentCase?.group_id || state.groupId);
  }
  async function transcribeVoice(widget, blob, durationMs, retryAttemptId) {
    const data = new FormData();
    data.set('client_request_id', requestId('complaint-voice'));
    data.set('field_name', widget.dataset.voiceField);
    data.set('duration_ms', String(Math.max(1, Math.round(durationMs))));
    data.set('language_mode', widget.dataset.languageMode || 'auto');
    const caseId = caseIdForVoiceField(widget.dataset.voiceField);
    if (caseId) data.set('case_id', caseId);
    if (retryAttemptId) data.set('retry_attempt_id', retryAttemptId);
    if (blob) data.set('audio', blob, blob.type.includes('mp4') ? 'recording.m4a' : 'recording.webm');
    const recordButton = widget.querySelector('[data-voice-action="record"]');
    recordButton.disabled = true; setVoiceStatus(widget, 'Transcribing...', 'loading');
    try {
      const voiceGroupId = groupIdForVoiceField(widget.dataset.voiceField);
      const response = await form('voice-transcriptions/', data, voiceGroupId);
      activeVoiceAttempt = {
        id: response.transcription_id, fieldName: widget.dataset.voiceField,
        inputId: widget.dataset.inputId, transcript: response.text,
        retryAvailable: Boolean(response.retry_available), durationMs,
        groupId: voiceGroupId, caseId,
      };
      widget.querySelector('.voice-transcript').textContent = response.text;
      widget.querySelector('.voice-review').hidden = false;
      widget.querySelector('[data-voice-action="retry"]').disabled = !response.retry_available;
      const detected = detectedLanguageLabel(response.detected_language);
      widget.querySelector('.voice-detected-language').textContent = (response.requested_language || widget.dataset.languageMode) === 'auto'
        ? (detected ? `Auto detected: ${detected}` : 'Auto detection used')
        : `Recorded as ${widget.dataset.languageMode === 'sw' ? 'Kiswahili' : 'English'}`;
      setVoiceStatus(widget, '', 'review');
      utils.setCloseProtection?.('complaint-voice', true);
    } catch (error) {
      setVoiceStatus(widget, error.message || 'Transcription is unavailable. Your typed text is unchanged.', 'error');
      if (retryAttemptId && activeVoiceAttempt?.id === retryAttemptId) widget.querySelector('.voice-review').hidden = false;
      presentError(error, () => transcribeVoice(widget, null, durationMs, retryAttemptId || activeVoiceAttempt?.id || ''));
    } finally { recordButton.disabled = false; }
  }
  function stopVoiceRecording(widget, discard) {
    discardVoiceOnStop = Boolean(discard);
    if (voiceRecorder?.state === 'recording') voiceRecorder.stop();
    const button = widget?.querySelector('[data-voice-action="record"]');
    button?.setAttribute('aria-pressed', 'false');
    button?.setAttribute('aria-label', 'Start voice input');
    if (button?.querySelector('.voice-record-label')) button.querySelector('.voice-record-label').textContent = 'Voice input';
    widget?.classList.remove('recording');
  }
  async function startVoiceRecording(widget) {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      setVoiceStatus(widget, 'Voice recording is unavailable on this phone. Type the note instead.', 'error'); return;
    }
    if (activeVoiceAttempt) {
      const previousWidget = document.querySelector(`.voice-input[data-voice-field="${activeVoiceAttempt.fieldName}"]`);
      if (previousWidget) {
        previousWidget.querySelector('.voice-review').hidden = true;
        setVoiceStatus(previousWidget, 'Cancelled. Your typed text is unchanged.', '');
      }
      await cancelVoiceAttempt(activeVoiceAttempt);
    }
    try {
      voiceStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mimeType = voiceMimeType();
      voiceRecorder = mimeType ? new MediaRecorder(voiceStream, { mimeType }) : new MediaRecorder(voiceStream);
      voiceChunks = []; discardVoiceOnStop = false; voiceStartedAt = Date.now();
      voiceRecorder.addEventListener('dataavailable', event => { if (event.data?.size) voiceChunks.push(event.data); });
      voiceRecorder.addEventListener('stop', () => {
        const recorderMime = voiceRecorder?.mimeType || mimeType || 'audio/webm';
        const duration = Math.max(1, Date.now() - voiceStartedAt);
        const blob = new Blob(voiceChunks, { type: recorderMime });
        const discard = discardVoiceOnStop; discardVoiceOnStop = false; releaseVoiceStream();
        if (!discard) void transcribeVoice(widget, blob, duration);
      }, { once: true });
      voiceRecorder.start();
      const button = widget.querySelector('[data-voice-action="record"]');
      button.setAttribute('aria-pressed', 'true'); button.setAttribute('aria-label', 'Stop recording');
      button.querySelector('.voice-record-label').textContent = 'Stop';
      widget.classList.add('recording'); setVoiceStatus(widget, 'Recording... tap Stop when finished.', 'recording');
      utils.setCloseProtection?.('complaint-voice', true);
      voiceStopTimer = setTimeout(() => stopVoiceRecording(widget), Number(state.voiceInput.max_seconds || 30) * 1000);
    } catch (_) {
      releaseVoiceStream();
      setVoiceStatus(widget, 'Microphone unavailable. Allow Telegram microphone access, then reopen the Mini App.', 'error');
    }
  }
  async function cancelVoiceAttempt(attempt) {
    if (!attempt?.id) return;
    if (activeVoiceAttempt?.id === attempt.id) activeVoiceAttempt = null;
    const data = new FormData(); data.set('client_request_id', requestId('complaint-voice-cancel'));
    try { await form(`voice-transcriptions/${encodeURIComponent(attempt.id)}/cancel/`, data, attempt.groupId || state.groupId); }
    catch (_) { /* Expiry cleanup remains authoritative. */ }
  }
  function resetVoiceField(fieldName, cancel = true) {
    const widget = document.querySelector(`.voice-input[data-voice-field="${fieldName}"]`);
    if (activeVoiceAttempt?.fieldName === fieldName) {
      const attempt = activeVoiceAttempt; activeVoiceAttempt = null;
      if (cancel) void cancelVoiceAttempt(attempt);
    }
    if (acceptedVoiceAttempts[fieldName]) {
      const attempt = acceptedVoiceAttempts[fieldName]; delete acceptedVoiceAttempts[fieldName];
      if (cancel) void cancelVoiceAttempt(attempt);
    }
    if (widget) { widget.querySelector('.voice-review').hidden = true; setVoiceStatus(widget, '', ''); }
  }
  function wireVoiceWidget(slot) {
    const fieldName = slot.dataset.voiceField;
    if (!state.voiceInput.enabled || !state.voiceInput.fields.includes(fieldName)) return;
    slot.innerHTML = voiceWidgetMarkup(fieldName, slot.dataset.inputId); slot.hidden = false;
    const widget = slot.firstElementChild;
    widget.addEventListener('click', async event => {
      const action = event.target.closest('[data-voice-action]')?.dataset.voiceAction;
      if (!action) return;
      if (action === 'language') {
        const current = widget.dataset.languageMode || 'auto';
        const next = VOICE_LANGUAGE_ORDER[(VOICE_LANGUAGE_ORDER.indexOf(current) + 1) % VOICE_LANGUAGE_ORDER.length];
        widget.dataset.languageMode = next; event.target.textContent = VOICE_LANGUAGE_LABELS[next];
        event.target.setAttribute('aria-label', `Recording language: ${VOICE_LANGUAGE_LABELS[next]}. Tap to change.`);
        try { localStorage.setItem(VOICE_LANGUAGE_KEY, next); } catch (_) {}
        return;
      }
      if (action === 'record') {
        if (voiceRecorder?.state === 'recording') stopVoiceRecording(widget); else await startVoiceRecording(widget);
        return;
      }
      const attempt = activeVoiceAttempt;
      if (!attempt || attempt.fieldName !== fieldName) return;
      if (action === 'retry') { widget.querySelector('.voice-review').hidden = true; await transcribeVoice(widget, null, attempt.durationMs, attempt.id); return; }
      if (action === 'cancel') {
        widget.querySelector('.voice-review').hidden = true;
        setVoiceStatus(widget, 'Cancelled. Your typed text is unchanged.', '');
        await cancelVoiceAttempt(attempt); utils.setCloseProtection?.('complaint-voice', false); return;
      }
      const input = $(attempt.inputId); if (!input) return;
      input.value = action === 'append' && input.value.trim() ? `${input.value.trim()} ${attempt.transcript}` : attempt.transcript;
      const previous = acceptedVoiceAttempts[fieldName];
      if (previous && previous.id !== attempt.id) void cancelVoiceAttempt(previous);
      acceptedVoiceAttempts[fieldName] = attempt; activeVoiceAttempt = null;
      widget.querySelector('.voice-review').hidden = true;
      setVoiceStatus(widget, 'Inserted. You can edit the text before saving.', 'accepted');
      input.dispatchEvent(new Event('input', { bubbles: true })); input.focus();
    });
  }
  function initializeVoiceInput() {
    document.querySelectorAll('.voice-input-slot').forEach(wireVoiceWidget);
  }
  function discardPendingVoice() {
    const recordingWidget = document.querySelector('.voice-input.recording');
    if (recordingWidget) stopVoiceRecording(recordingWidget, true);
    if (activeVoiceAttempt) void cancelVoiceAttempt(activeVoiceAttempt);
    Object.keys(acceptedVoiceAttempts).forEach(fieldName => resetVoiceField(fieldName));
    utils.setCloseProtection?.('complaint-voice', false);
  }
  function metaItem(icon, value) {
    const node = document.createElement('span');
    const text = textNode('span', value);
    if (icon === 'phone') text.dataset.miniappPhone = '';
    node.append(iconNode(icon), text);
    return node;
  }
  function loadingNode(label) {
    const node = document.createElement('span'); node.className = 'inline-loading'; node.setAttribute('role', 'status');
    const spinner = document.createElement('span'); spinner.className = 'spinner-inline'; spinner.setAttribute('aria-hidden', 'true');
    node.append(spinner, textNode('span', label || 'Loading...')); return node;
  }
  function setActionLoading(button, loading, label) {
    if (utils.setButtonLoading) utils.setButtonLoading(button, loading, label);
    else if (button) button.disabled = !!loading;
  }
  function bindCollapsingHeader() {
    const header = $('appHeader');
    if (!header) return;
    let previousY = Math.max(0, window.scrollY || 0); let scheduled = false;
    const update = () => {
      scheduled = false;
      const currentY = Math.max(0, window.scrollY || 0); const delta = currentY - previousY;
      if (currentY <= 12 || delta < -4 || header.contains(document.activeElement)) header.classList.remove('header-hidden');
      else if (currentY > header.offsetHeight && delta > 4) header.classList.add('header-hidden');
      previousY = currentY;
    };
    window.addEventListener('scroll', () => {
      if (!scheduled) { scheduled = true; window.requestAnimationFrame(update); }
    }, { passive: true });
    header.addEventListener('focusin', () => header.classList.remove('header-hidden'));
  }
  function statusStack(item) {
    const stack = document.createElement('div');
    stack.className = 'status-stack';
    const resolved = item.status === 'CLOSED' || item.status === 'Closed';
    const statusKey = displayStatus(item.status).toLowerCase();
    const status = textNode('span', displayStatus(item.status), `status-pill ${statusKey}`);
    status.prepend(iconNode(resolved ? 'circle-check' : 'clock'));
    stack.appendChild(status);
    const badge = document.createElement('span');
    showTeam(badge, item);
    stack.appendChild(badge);
    if (item.source_attribution?.type === 'legacy_workbook') stack.append(textNode('span','Legacy','legacy-flag'));
    const comments = item.comment_count ?? item.hb_comment_count;
    if (comments > 0) {
      const badge = textNode('span', String(comments), 'hb-comment-count');
      badge.setAttribute('aria-label', `${comments} comment${comments === 1 ? '' : 's'}`);
      badge.prepend(iconNode('message-circle'));
      stack.appendChild(badge);
    }
    if (item.needs_details) stack.appendChild(textNode('span', 'Needs Details', 'needs-details-pill'));
    return stack;
  }
  function showTeam(pill, item) {
    const target = item.addressed_to === 'JBL' ? 'JBL' : 'HB';
    const incoming = state.viewerTeam === target;
    const team = incoming ? (target === 'JBL' ? 'HB' : 'JBL') : target;
    pill.textContent = (incoming ? 'From ' : 'To ') + team;
    pill.className = 'status-pill team-' + team.toLowerCase();
  }

  function displayStatus(status) {
    const key = String(status || 'open').toLowerCase();
    return ({pending:'Opened', open:'Opened', opened:'Opened', acknowledged:'Acknowledged',
      actioned:'Actioned', reopened:'Reopened', resolved:'Closed', closed:'Closed'})[key] || status;
  }

  function setView(name) {
    if (name !== 'detailView') clearTimeout(publicationTimer);
    if (name !== 'globalView' && state.reportFilterSheetOpen) closeComplaintReportFilters({ restoreFocus: false });
    if (!$('cameraOverlay').hidden) closeCamera();
    if (!$('mediaViewerOverlay').hidden) closeMediaViewer();
    ['queueView', 'globalView', 'createView', 'detailView', 'settingsView'].forEach(id => { $(id).hidden = id !== name; });
    $('loadingState').hidden = true;
    $('appHeader').hidden = name === 'settingsView';
    const queueWorkspace = name === 'queueView';
    $('workspaceTabs').hidden = !queueWorkspace;
    if (queueWorkspace) state.workspace = 'queue';
    $('queueWorkspaceBtn').classList.toggle('active', queueWorkspace);
    $('globalWorkspaceBtn').classList.remove('active');
    telegram?.BackButton?.[queueWorkspace ? 'hide' : 'show']();
    window.scrollTo({ top: 0, behavior: 'instant' });
  }

  const customerPanel = $('portalCustomerSuggestions'), customerForm = $('createCaseForm');
  let customerSequence=0,customerTimer,hasMasterDataBiodata=false;
  function customerStatus(message){customerPanel.hidden=false;customerPanel.replaceChildren(textNode('p',message));customerPanel.firstChild.setAttribute('role','status');}
  function customerFieldNotes(selection){
    customerForm.querySelectorAll('[data-portal-field-note]').forEach(node=>node.remove());
    for(const [field,message] of Object.entries(selection.field_issues||{})){
      const control=customerForm.elements[field];if(control&&control.value===selection.fields[field]){
        const note=textNode('small',message,'cmp-customer-warning');note.dataset.portalFieldNote='';(control.closest('label')||control.closest('.customer-name-field'))?.appendChild(note);
      }
    }
  }
  function customerClearButton(){
    hasMasterDataBiodata=true;
    const button=$('clearPortalSelection');button.hidden=false;button.onclick=()=>{
      if(state.locationSource==='master_data')setCreationLocation(null,'');
      ++customerSequence;clearTimeout(customerTimer);customerForm.elements.portal_source_key.value='';customerForm.elements.portal_source_label.value='';customerPanel.hidden=true;
      linkRepeat(); hasMasterDataBiodata=false;button.hidden=true;
      ++state.locationOptionsSequence;state.locationOptionsLoading=false;
      for(const name of ['client_name','customer_id','customer_phone','secondary_phone','branch_region','county','sub_county','village'])customerForm.elements[name].value='';
      locationSelectOptions(customerForm.elements.county,[],'Select branch first');
      locationSelectOptions(customerForm.elements.sub_county,[],'Select county first');customerForm.elements.sub_county.disabled=true;
      $('createSaveBtn').disabled=!state.categoriesAvailable;
      customerForm.querySelectorAll('[data-portal-field-note]').forEach(node=>node.remove());
      $('createSaveState').textContent='Not saved';customerForm.dispatchEvent(new Event('input',{bubbles:true}));
      refreshOwner(); customerForm.elements.client_name.focus();
    };
  }
  function customerSelectionWarnings(selection){
    customerPanel.replaceChildren();
    selection.warnings.forEach(message=>customerPanel.appendChild(textNode('p',message,'cmp-customer-warning')));
    customerPanel.hidden=!customerPanel.childElementCount;
  }
  async function searchPortalCustomers(sequence){
    if(sequence!==customerSequence||state.submitting)return;
    const fields=customerForm.elements;
    customerStatus('Searching Master Data…');
    try{
      const result=await json('customers/suggest/',{client_name:fields.client_name.value,customer_id:fields.customer_id.value,customer_phone:fields.customer_phone.value});
      if(sequence!==customerSequence||state.submitting)return;
      const matches=result.data.matches||[];customerStatus(matches.length?'Select a Master Data match.':'No match found. Enter details manually.');
      const group=document.createElement('div');group.setAttribute('role','group');group.setAttribute('aria-label','Matching Master Data customers');customerPanel.appendChild(group);
      matches.forEach(item=>{
        const button=document.createElement('button');button.type='button';button.dataset.customerChoice=item.key;
        button.append(textNode('strong',`${item.name||'Name not recorded'} · ${item.reference}`),textNode('span',`ID ${item.national_id||'not recorded'} · ${item.primary_phone||'Phone not recorded'} · ${item.branch}`),textNode('span',item.location),textNode('small',`Matched by ${item.matched_on}${item.conflicts.length?' · '+item.conflicts.join(' · '):''}`));
        button.onclick=()=>applyPortalCustomer(item.key);group.appendChild(button);
      });
    }catch{if(sequence===customerSequence)customerLookupError();}
  }
  function customerLookupError(){
    customerStatus('Customer lookup unavailable. Continue manually or retry.');
    const retry=textNode('button','Retry customer lookup');retry.type='button';retry.onclick=()=>searchPortalCustomers(++customerSequence);customerPanel.appendChild(retry);
  }
  async function applyPortalCustomer(key){
    if(state.submitting)return;
    const sequence=++customerSequence;clearTimeout(customerTimer);customerStatus('Loading customer…');
    try{
      const response=await json('customers/suggest/',{source_key:key});
      if(sequence!==customerSequence||state.submitting)return;
      const selection=response.data.selection,options=selection.location_options;
      ++state.locationOptionsSequence;
      state.locationOptionsLoading=false;state.locationOptions=options;$('createSaveBtn').disabled=!state.categoriesAvailable;
      locationSelectOptions(customerForm.elements.branch_region,options.branches,'Select branch');
      locationSelectOptions(customerForm.elements.county,options.counties,'Select county');
      locationSelectOptions(customerForm.elements.sub_county,options.sub_counties,'Select constituency');
      for(const [name,value] of Object.entries(selection.fields))customerForm.elements[name].value=value;
      if(state.locationSource!=='device') setCreationLocation(selection.location, selection.location?'master_data':'');
      customerFieldNotes(selection);
      customerForm.elements.sub_county.disabled=!selection.fields.county;
      customerSelectionWarnings(selection);
      refreshOwner(); customerClearButton();
      $('createSaveState').textContent='Not saved';
      customerForm.dispatchEvent(new Event('input',{bubbles:true}));
    }catch{if(sequence===customerSequence)customerLookupError();}
  }
  ['client_name','customer_id','customer_phone'].forEach(name=>{
    customerForm.elements[name].setAttribute('aria-controls','portalCustomerSuggestions');
    customerForm.elements[name].addEventListener('keydown',event=>{
      if(event.key==='Escape'&&!customerPanel.hidden&&!customerForm.elements.portal_source_key.value){event.preventDefault();event.stopPropagation();customerPanel.hidden=true;++customerSequence;clearTimeout(customerTimer);}
    });
    customerForm.elements[name].addEventListener('input',()=>{
      const sequence=++customerSequence;clearTimeout(customerTimer);customerPanel.hidden=true;
      $('clearPortalSelection').hidden=!hasMasterDataBiodata;
      customerForm.elements.portal_source_key.value='';customerForm.elements.portal_source_label.value='';
      if(state.submitting)return;
      const fields=customerForm.elements;
      if(fields.client_name.value.trim().length<3&&fields.customer_id.value.trim().length<3&&fields.customer_phone.value.replace(/\D/g,'').length<4)return;
      customerTimer=setTimeout(()=>searchPortalCustomers(sequence),300);
    });
  });
  customerForm.addEventListener('reset',()=>{hasMasterDataBiodata=false;++state.locationOptionsSequence;++customerSequence;clearTimeout(customerTimer);customerPanel.hidden=true;$('clearPortalSelection').hidden=true;
    state.locationOptionsLoading=false;$('createSaveBtn').disabled=state.submitting||!state.categoriesAvailable;});
  customerPanel.addEventListener('keydown',event=>{
    if(event.key==='Escape'){customerPanel.hidden=true;++customerSequence;clearTimeout(customerTimer);return;}
    if(!['ArrowDown','ArrowUp'].includes(event.key))return;
    const buttons=[...customerPanel.querySelectorAll('[data-customer-choice]')],index=buttons.indexOf(document.activeElement);
    if(buttons.length){event.preventDefault();buttons[(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length].focus();}
  });
  function selectOptions(select, values, placeholder) {
    select.replaceChildren(textNode('option', placeholder));
    select.firstElementChild.value = '';
    (values || []).forEach(item => {
      const option = textNode('option', typeof item === 'string' ? item : item.label);
      option.value = typeof item === 'string' ? item : item.value;
      select.appendChild(option);
    });
  }
  function locationSelectOptions(select, values, placeholder) {
    select.replaceChildren(textNode('option', placeholder)); select.firstElementChild.value = '';
    (values || []).forEach(item => {
      const option = textNode('option', item.name || item.label || item.code);
      option.value = item.code || item.value || item.name;
      select.appendChild(option);
    });
  }
  function setComplaintCategories(data) {
    const categories = data.categories || [];
    state.categoriesAvailable = categories.length > 0;
    for (const id of ['createCaseForm', 'completeDetailsForm']) {
      const select = $(id).elements.complaint_category, previous = select.value;
      selectOptions(select, categories, categories.length ? 'Select complaint type' : 'Complaint types unavailable');
      if ([...select.options].some(item => item.value === previous)) select.value = previous;
      select.disabled = !state.categoriesAvailable;
    }
    state.categoryDescriptions = new Map((data.category_catalogue || []).map(item => [item.label, item.description]));
    let retry = $('retryComplaintTypes');
    if (!retry) {
      retry = document.createElement('button'); retry.id = 'retryComplaintTypes'; retry.type = 'button'; retry.textContent = 'Reload complaint types';
      $('categoryGuidance').after(retry);
      retry.onclick = async () => {
        retry.disabled = true;
        try { const response = await json('bootstrap/'); setComplaintCategories(response.data); updateCategoryGuidance(); }
        catch (error) { presentError(error, () => retry.click()); }
        finally { retry.disabled = false; }
      };
    }
    retry.hidden = state.categoriesAvailable;
    $('createSaveBtn').disabled = state.submitting || state.locationOptionsLoading || !state.categoriesAvailable;
  }
  async function refreshLocationOptions() {
    const formNode = $('createCaseForm');
    const branch = formNode.elements.branch_region.value;
    const county = formNode.elements.county.value;
    const constituency = formNode.elements.sub_county.value;
    const sequence = ++state.locationOptionsSequence;
    state.locationOptionsLoading = true; $('createSaveBtn').disabled = true;
    try {
      const response = await getJson('location-options/', { branch, county });
      if (sequence !== state.locationOptionsSequence) return;
      state.locationOptions = response.data || {};
      const previousCounty = county;
      locationSelectOptions(formNode.elements.county, state.locationOptions.counties, 'Select county');
      const retainedCounty = [...formNode.elements.county.options].some(option => option.value === previousCounty);
      if (retainedCounty) formNode.elements.county.value = previousCounty;
      locationSelectOptions(
        formNode.elements.sub_county,
        retainedCounty ? state.locationOptions.sub_counties : [],
        retainedCounty ? 'Select constituency' : 'Select county first',
      );
      formNode.elements.sub_county.disabled = !retainedCounty;
      if ([...formNode.elements.sub_county.options].some(option => option.value === constituency)) formNode.elements.sub_county.value = constituency;
    } catch(error) {
      if(sequence===state.locationOptionsSequence)throw error;
    } finally {
      if (sequence === state.locationOptionsSequence) {
        state.locationOptionsLoading = false; $('createSaveBtn').disabled = state.submitting || !state.categoriesAvailable;
      }
    }
  }
  function updateCounts(counts) {
    $('pendingCount').textContent = counts.pending || 0;
    $('resolvedCount').textContent = counts.resolved || 0;
    $('totalCount').textContent = counts.total || 0;
  }

  function staffChoices(role, branch) {
    return (state.routing?.[role] || []).filter(person => !branch ||
      person.scopes.includes('*') || person.scopes.some(scope => scope.toLowerCase() === branch.toLowerCase())).map(person => ({
        value: person.id, label: person.name + (person.linked === false ? ' · Telegram missing' : ''),
        scopes: person.scopes
      }));
  }

  function officerChoices(select, branch, current) {
    const people = staffChoices('officers', branch);
    const team = state.routing?.teams.find(row => row.branch === branch);
    const members = people.filter(person => team?.officers.includes(person.value));
    const available = members.length ? members : people;
    selectOptions(select, available, available.length ? 'Select officer' : 'No eligible officers');
    select.value = available.length === 1 ? available[0].value : current || '';
    select.required = true;
  }

  function refreshOwner() {
    const fields = customerForm.elements;
    const choosing = state.managerIntake;
    const branch = fields.branch_region.value && fields.branch_region.selectedOptions[0].text;
    $('ownerField').hidden = !choosing;
    fields.assigned_to_id.disabled = !choosing || !branch;
    $('createBranchField').classList.toggle('full', !choosing);
    fields.routing_branch.disabled = true;
    if (!branch) selectOptions(fields.assigned_to_id, [], 'Select branch first');
    else if (choosing) officerChoices(fields.assigned_to_id, branch, fields.assigned_to_id.value);
  }

  async function runReminders(send) {
    const preview = $('previewReminders'), confirm = $('sendReminders'), result = $('reminderResult');
    const routes = $('reminderRoutes');
    routes.replaceChildren();
    preview.disabled = confirm.disabled = true;
    confirm.hidden = true;
    result.textContent = send ? 'Sending…' : 'Checking reminders…';
    try {
      const {counts, missing_routes = [], deliveries = []} = await json('settings/reminders/', {send, client_request_id:requestId('reminders')});
      const missing = counts.missing_routing ? ' · Missing routing: ' + counts.missing_routing : '';
      if (send) {
        const attempted = ['sent','retry','failed','uncertain'].reduce((n,k)=>n+(counts[k]||0),0);
        result.textContent = ['Sent: ' + (counts.sent || 0), counts.retry && 'Retrying: ' + counts.retry,
          counts.failed && 'Failed: ' + counts.failed, counts.uncertain && 'Unconfirmed: ' + counts.uncertain,
          counts.ready > attempted && 'Remaining: ' + (counts.ready-attempted)].filter(Boolean).join(' · ') + missing;
      } else {
        result.textContent = (counts.ready ? 'Ready to send: ' + counts.ready : 'No reminders ready') + missing;
        if (counts.resends) result.textContent += ' \u00b7 Already sent today: ' + counts.resends;
        confirm.textContent = counts.resends ? (counts.ready === counts.resends ? 'Resend reminders' : 'Send and resend reminders') : 'Send reminders now';
        confirm.hidden = !counts.ready;
      }
      if (!send && deliveries.length) routes.append(textNode('small', 'Case deliveries by destination'));
      if (!send) for (const item of deliveries) {
        const row = document.createElement('p');
        row.append(textNode('span', channelNames[item.channel] + (item.channel === 'group' ? '' : ' / ' + item.recipient)),
          textNode('strong', String(item.cases)));
        routes.append(row);
      }
      for (const item of missing_routes) {
        if (!item.case_id) {
          routes.append(textNode('p', item.reason, 'muted'));
          continue;
        }
        const row = document.createElement('button');
        row.type = 'button';
        row.append(textNode('strong', item.reference, 'case-reference'), textNode('span', item.branch),
          textNode('small', item.reason, 'muted'));
        row.onclick = () => openCase(item.case_id);
        routes.append(row);
      }
    } catch (error) {
      result.textContent = send ? 'Delivery unconfirmed. Check delivery logs.' : 'Preview unavailable.';
      presentError(error);
    } finally { preview.disabled = confirm.disabled = false; }
  }
  $('previewReminders').onclick = () => runReminders(false);
  $('sendReminders').onclick = () => runReminders(true);

  const channelNames = {group:'Telegram group', dm:'Telegram DM', email:'Email', whatsapp:'WhatsApp'};
  async function saveAlerts(payload, button) {
    button.disabled = true;
    try {
      const result = await json('settings/team/', {...payload, client_request_id:requestId('alerts')});
      state.routing = result.routing;
      notify('Reminder settings saved.');
    } catch (error) { presentError(error); }
    finally {
      button.disabled = false;
      renderAlerts(state.routing?.alerts);
    }
  }

  function renderAlerts(alerts) {
    $('sendReminders').hidden = true;
    $('reminderResult').textContent = '';
    $('reminderRoutes').replaceChildren();
    const dm = $('connectReminderBot'), wa = $('allowWhatsApp'), form = $('alertChannels');
    $('personalAlerts').hidden = !(alerts?.connect_dm || alerts?.whatsapp);
    dm.hidden = !alerts?.connect_dm;
    dm.onclick = () => {
      if (!telegram?.requestWriteAccess || (telegram.isVersionAtLeast && !telegram.isVersionAtLeast('6.9'))) {
        notify('Open the bot in a private chat and tap Start.');
        return;
      }
      telegram.requestWriteAccess(ok => notify(ok ? 'Telegram DMs enabled.' : 'Open the bot and tap Start.'));
    };
    const choice = alerts?.whatsapp;
    wa.parentElement.hidden = !choice;
    if (choice) {
      wa.checked = choice.consent;
      wa.disabled = !choice.ending && !choice.consent;
      wa.nextElementSibling.textContent = choice.ending ? 'Allow WhatsApp reminders on number ending ' + choice.ending :
        'Add a mobile number to your staff profile.';
      wa.onchange = () => saveAlerts({whatsapp_consent:wa.checked, ending:choice.ending}, wa);
    }
    form.hidden = !alerts?.channels;
    if (form.hidden) return;
    const choices = $('channelChoices');
    choices.replaceChildren();
    for (const [key, name] of Object.entries(channelNames)) {
      const label = document.createElement('label'), box = document.createElement('input');
      box.type = 'checkbox';
      box.value = key;
      box.checked = alerts.channels.includes(key);
      box.disabled = !alerts.available[key] && !box.checked;
      label.append(box, textNode('span', name));
      if (!alerts.available[key]) label.append(textNode('small', 'Setup needed'));
      choices.append(label);
    }
    form.onchange = () => {
      $('sendReminders').hidden = true;
      $('reminderRoutes').replaceChildren();
      $('reminderResult').textContent = 'Save channels before previewing.';
      $('previewReminders').disabled = true;
    };
    $('previewReminders').disabled = false;
    form.onsubmit = event => {
      event.preventDefault();
      const channels = [...choices.querySelectorAll(':checked')].map(input => input.value);
      saveAlerts({channels, previous_channels:alerts.channels}, form.querySelector('button'));
    };
  }

  function renderTeams(expanded) {
    const routing = state.routing;
    $('teamLink').hidden = !(routing?.edit || routing?.manage);
    $('reminderControls').hidden = !routing?.edit;
    const target = $('targetForm');
    target.hidden = !routing?.edit;
    if (routing?.edit) {
      target.elements.days.value = routing.resolution_days || 5;
      target.onsubmit = async event => {
        event.preventDefault();
        const button = target.querySelector('button');
        button.disabled = true;
        try {
          const result = await json('settings/team/', {resolution_days:target.elements.days.valueAsNumber,
            previous_days:state.routing.resolution_days, client_request_id:requestId('target')});
          state.routing = result.routing;
          notify('Resolution target saved.');
        } catch (error) { presentError(error); } finally { button.disabled = false; }
      };
    }
    renderAlerts(routing?.alerts);
    if ($('teamLink').hidden) return;
    const container = $('branchTeams');
    $('teamCount').textContent = state.branches.length + (state.branches.length === 1 ? ' team' : ' teams');
    container.replaceChildren();
    for (const branch of state.branches) {
      const team = routing.teams.find(row => row.branch === branch);
      const box = document.createElement('details');
      const managers = staffChoices('managers', branch);
      const manager = managers.find(row => row.value === team?.manager);
      const officers = staffChoices('officers', branch);
      const members = officers.filter(row => team?.officers.includes(row.value));
      box.open = branch === expanded;
      const summary = document.createElement('summary'), info = document.createElement('span');
      info.append(textNode('strong', branch), textNode('small', (manager?.label || 'No manager') +
        ' · ' + members.length + (members.length === 1 ? ' officer' : ' officers')));
      summary.append(iconNode('map-pin'), info, iconNode('chevron-right'));
      box.append(summary);
      if (!routing.edit) {
        for (const officer of members) box.append(textNode('p', officer.label));
      } else {
        const formNode = document.createElement('form');
        const label = textNode('label', 'Manager'), select = document.createElement('select');
        selectOptions(select, managers, 'No manager');
        select.value = manager?.value || '';
        label.append(select); formNode.append(label);
        const heading = textNode('div','Officers','team-heading');
        heading.append(textNode('small','Branch access'));
        formNode.append(heading);
        for (const person of officers) {
          const row = textNode('label', person.label, 'team-member');
          const input = document.createElement('input');
          input.type = 'checkbox'; input.name = 'officer'; input.value = person.value;
          input.checked = members.includes(person);
          row.prepend(input);
          row.append(textNode('small', person.scopes.map(s => s === '*' ? 'All branches' : s).join(', ')));
          formNode.append(row);
        }
        const save = textNode('button', 'Save team', 'primary');
        save.type = 'submit'; formNode.append(save);
        formNode.onsubmit = async event => {
          event.preventDefault(); save.disabled = true;
          try {
            const result = await json('settings/team/', {branch, manager:select.value,
              officers:new FormData(formNode).getAll('officer'), revision:team?.revision || 0,
              client_request_id:requestId('team')});
            state.routing = result.routing;
            renderTeams(branch); refreshOwner(); notify('Team saved.');
          } catch (error) { presentError(error); } finally { save.disabled = false; }
        };
        box.append(formNode);
      }
      container.append(box);
    }
  }

  function returnAfterDecision() {
    const global = state.returnWorkspace === 'global';
    setView(global ? 'globalView' : 'queueView');
    if (global) { void refreshGlobal(); void refreshCounts(); }
    else void loadCases();
  }

  async function workflowAction(item, action, data, button) {
    if (state.submitting) return;
    const key = action + ':' + item.case_id + ':' + item.revision;
    button.disabled = state.submitting = true;
    try {
      const response = await json('cases/' + encodeURIComponent(item.case_id) + '/' + action + '/',
        {...data, group_id:item.group_id || state.groupId, expected_revision:item.revision, client_request_id:pendingWriteId(key, action)});
      settleWrite(key);
      if (action === 'verify') { wakePublication(item.group_id || state.groupId); returnAfterDecision(); }
      else if (item.global_read) { await refreshGlobal(); await openGlobalCase(item.id); }
      else { renderDetail(response.case); void refreshCounts(); }
      notify({verify:'Complaint closed.', return:'Returned for action.', assign:'Officer assigned.'}[action]);
    } catch (error) {
      settleWrite(key, error);
      if (error.status === 409) showConflict(error); else presentError(error);
    } finally { button.disabled = state.submitting = false; }
  }

  function linkRepeat(key = '', reference = '') {
    const label = $('repeatLabel');
    customerForm.elements.repeat_of.value = key;
    label.hidden = !key;
    label.dataset.reference = reference;
    label.replaceChildren();
    if (!key) return;
    const remove = document.createElement('button');
    remove.className = 'icon-button';
    remove.setAttribute('aria-label', 'Remove link');
    remove.append(iconNode('x'));
    remove.type = 'button';
    remove.onclick = () => {
      if (!window.confirm('Are you sure you want to unlink ' + reference + '? The copied details will stay.')) return;
      linkRepeat();
      customerForm.dispatchEvent(new Event('input', {bubbles:true}));
    };
    label.append('Repeat of ' + reference + ' ', remove);
  }

  async function startRepeat(item) {
    const f = customerForm.elements;
    if (state.evidence.create.length || f.client_name.value || f.complaint_description.value) {
      notify('Finish your draft first.', true); return;
    }
    const pick = (select, value) => {
      select.value = [...select.options].find(opt => opt.text === value || opt.value === value)?.value || '';
    };
    const options = await getJson('location-options/', {branch:item.branch || '', county:item.county || ''});
    locationSelectOptions(f.branch_region, options.data.branches, 'Select branch');
    locationSelectOptions(f.county, options.data.counties, 'Select county');
    locationSelectOptions(f.sub_county, options.data.sub_counties, 'Select constituency');
    pick(f.branch_region, item.branch); pick(f.county, item.county); pick(f.sub_county, item.constituency);
    f.sub_county.disabled = !f.county.value;
    for (const key of ['customer_phone','customer_id','secondary_phone','village']) f[key].value = item[key] || '';
    f.client_name.value = item.customer_name;
    linkRepeat(item.case_id, item.reference_number);
    f.complaint_description.value = item.description || '';
    pick(f.complaint_category, item.category);
    updateCategoryGuidance();
    refreshOwner();
    if (!f.assigned_to_id.disabled && item.assigned_to_id &&
        [...f.assigned_to_id.options].some(option => option.value === String(item.assigned_to_id))) {
      f.assigned_to_id.value = item.assigned_to_id;
    }
    setView('createView');
    setCreationLocation(item.location, 'repeat');
    customerForm.dispatchEvent(new Event('input',{bubbles:true}));
  }

  function renderWorkflow(item, actions, preserveDraft) {
    const local = !item.global_read;
    $('workflowPanel').hidden = !actions.verify;
    $('returnedSummary').hidden = !item.return_note;
    $('returnedNote').textContent = item.return_note || '';
    $('returnedTime').textContent = [item.returned_by, item.returned_at].filter(Boolean).join(' / ');
    $('assignPanel').hidden = !(local && actions.assign);
    $('verifyPanel').hidden = !actions.verify;
    $('repeatComplaint').hidden = !(local && actions.repeat);
    if (!preserveDraft) {
      $('returnPanel').open = false;
      $('returnReason').value = '';
    }
    if (local && actions.assign) {
      const branch = $('assignBranch'), officer = $('assignOfficer');
      selectOptions(branch, state.branches, 'Select branch');
      branch.value = item.routing_branch || '';
      branch.disabled = !!item.branch;
      branch.onchange = () => officerChoices(officer, branch.value, item.assigned_to_id);
      branch.onchange();
      $('saveAssignment').onclick = event => workflowAction(item, 'assign', {assigned_to_id:officer.value, routing_branch:branch.value}, event.currentTarget);
    }
    $('fixTime').textContent = [item.actioned_by, item.actioned_at].filter(Boolean).join(' \u00b7 ');
    $('fixSummary').textContent = item.action_note || item.resolution_details || '';
    $('verifyFix').onclick = event => {
      if (!$('returnPanel').open && $('commentForm').hidden && actions.verify)
        return workflowAction(item, 'verify', {}, event.currentTarget);
    };
    $('returnFix').onclick = event => {
      const reason = $('returnReason').value.trim();
      if (!reason) return $('returnReason').focus();
      return workflowAction(item, 'return', {reason}, event.currentTarget);
    };
    $('repeatComplaint').onclick = () => startRepeat(item).catch(error => presentError(error));
    const related = $('relatedCases'); related.replaceChildren();
    for (const row of item.related_cases || []) {
      const link = textNode('button', [row.relation, row.reference, row.date, displayStatus(row.status)].filter(Boolean).join(' · '));
      link.type = 'button'; link.onclick = () => openCase(row.case_id); related.append(link);
    }
    document.querySelector('#resolveForm .resolution-note-field > span').textContent = actions.action ? 'Action Taken' : 'Resolution Note';
    $('complaintResolutionNote').placeholder = actions.action
      ? 'Describe the issue and what you did to fix it.'
      : 'Describe the fix and whether the customer confirmed they were satisfied.';
    $('resolveTab').textContent = actions.action ? 'Mark Actioned' : 'Close';
    for (const node of document.querySelectorAll('#resolveForm h2, #resolveForm button[type=submit] span'))
      node.textContent = actions.action ? 'Mark Actioned' : 'Close Complaint';
  }

  const pumping = new Set();
  const requested = new Set();
  async function wakePublication(group = state.groupId) {
    if (pumping.has(group)) {
      requested.add(group);
      return;
    }
    pumping.add(group);
    try {
      for (let remaining = 5; remaining && !document.hidden && navigator.onLine; remaining--) {
        requested.delete(group);
        const result = await json('publication/pump/', {group_id:group, client_request_id:requestId('sheet')});
        if (!result.more && !requested.has(group)) break;
      }
    } catch { /* Scheduled drain owns retries when the app disconnects. */ }
    finally {
      pumping.delete(group);
      const item = state.currentCase;
      if (item && (item.group_id || state.groupId) === group && publicationPending(item) && !$('detailView').hidden) {
        watchPublication(item, 0);
      }
      if (requested.delete(group)) void wakePublication(group);
    }
  }

  async function bootstrap() {
    try {
      const response = await json('bootstrap/');
      const data = response.data;
      window.MiniAppTableLayouts?.configure(data.table_catalogue, data.personal?.table_layouts);
      state.capabilities = new Set(data.actor.capabilities || []);
      state.hbIntake = data.actor.role === 'HB_STAFF';
      state.managerIntake = data.actor.role === 'MANAGER' && can('complaint.case.create');
      state.viewerTeam = state.hbIntake ? 'HB' : ['OFFICER','MANAGER'].includes(data.actor.role) ? 'JBL' : '';
      state.branches = data.branches || [];
      state.routing = data.routing;
      selectOptions(customerForm.elements.routing_branch, state.branches, 'Select branch');
      renderTeams();
      $('createBranchField').hidden = state.hbIntake;
      for (const name of ['branch_region', 'sub_county', 'village']) $('createCaseForm').elements[name].required = !state.hbIntake;
      $('createConstituencyLabel').textContent = 'Constituency' + (state.hbIntake ? ' (optional)' : '');
      $('createLandmarkLabel').textContent = 'Village/Nearest Landmark' + (state.hbIntake ? ' (optional)' : '');
      document.querySelectorAll('[data-required-capability]').forEach(node => {
        node.hidden = !can(node.dataset.requiredCapability);
      });
      state.evidenceLimits = Object.assign(state.evidenceLimits, data.evidence_limits || {});
      state.voiceInput = Object.assign(state.voiceInput, data.voice_input || {});
      const actorRoles = Array.isArray(data.actor.roles) && data.actor.roles.length
        ? data.actor.roles : [data.actor.role].filter(Boolean);
      $('actorLine').textContent = [data.actor.name, ...actorRoles].join(' · ');
      if ($('complaintSettingsBtn')) $('complaintSettingsBtn').hidden = false;
      if ($('complaintLegacyImportBtn')) $('complaintLegacyImportBtn').hidden = !data.legacy_import_allowed;
      $('settingsRole').textContent = data.routing?.edit ? 'IT' : String(data.actor.role || 'Staff').replaceAll('_',' ');
      $('complaintReportSettingsLink').hidden = !(data.report_email_allowed ?? actorRoles.some(role => ['IT', 'SUPERUSER'].includes(String(role).toUpperCase())));
      updateCounts(data.counts || {});
      $('newCaseBtn').hidden = !can('complaint.case.create');
      $('workspaceTabs').classList.toggle('single-tab', !can('complaint.reports.view'));
      $('exportAllBtn').hidden = true;
      $('exportResultsBtn').hidden = !(can('complaint.reports.view') && can('complaint.case.export'));
      if ($('emailResultsBtn')) $('emailResultsBtn').hidden = $('exportResultsBtn').hidden;
      selectOptions($('createCaseForm').elements.branch_region, data.branches, 'Select branch');
      refreshOwner();
      state.locationOptions = data.location_options || state.locationOptions;
      locationSelectOptions($('createCaseForm').elements.county, state.locationOptions.counties, 'Select county');
      $('createAddressedTo').textContent='To '+(data.creation_addressed_to==='JBL'?'JBL':'HB');
      $('createAddressedTo').className='status-pill team-'+(data.creation_addressed_to==='JBL'?'jbl':'hb');
      setComplaintCategories(data);
      await restoreComplaintReportState();
      if (!creationDraft && can('complaint.case.create')) creationDraft = utils.bindCreationDraft?.($('createCaseForm'), {
        workflow: 'complaint_create', contextKey: state.groupId, initData: () => state.initData, status: $('createSaveState'),
        collect: () => ({repeat_of:customerForm.elements.repeat_of.value,repeat_reference:$('repeatLabel').dataset.reference||'',latitude:state.latitude,longitude:state.longitude,location_source:state.locationSource,master_data_biodata:hasMasterDataBiodata?'1':'',portal_source_key:customerForm.elements.portal_source_key.value,portal_source_label:customerForm.elements.portal_source_label.value}),
        restore: async payload => {
          const category = customerForm.elements.complaint_category;
          if (payload.complaint_category) {
            const saved = String(payload.complaint_category).trim().toLowerCase();
            category.value = [...category.options].find(o => o.value.trim().toLowerCase() === saved)?.value || '';
            if (!category.value) notify('Choose an available complaint type.', true);
          }
          const sequence=++customerSequence,locationSequence=++state.locationOptionsSequence;
          setCreationLocation(payload.latitude&&payload.longitude?payload:null, payload.location_source||'device');
          hasMasterDataBiodata=!!(payload.master_data_biodata==='1'||payload.portal_source_key);
          if(hasMasterDataBiodata)customerClearButton();
          customerForm.elements.portal_source_key.value=payload.portal_source_key||'';customerForm.elements.portal_source_label.value=payload.portal_source_label||'';
          const response=await getJson('location-options/',{branch:payload.branch_region||'',county:payload.county||''});
          if(sequence!==customerSequence||locationSequence!==state.locationOptionsSequence)return;
          for(const [name,items] of [['branch_region',response.data.branches],['county',response.data.counties],['sub_county',response.data.sub_counties]]){
            locationSelectOptions(customerForm.elements[name],items,'Select '+name.replace('_',' '));
            const match=(items||[]).find(item=>item.code===payload[name]||item.name.toLowerCase()===String(payload[name]||'').toLowerCase());
            customerForm.elements[name].value=match?.code||'';
          }
          customerForm.elements.sub_county.disabled=!customerForm.elements.county.value;
          const control = $('createCaseForm').elements.sub_county;
          linkRepeat(payload.repeat_of, payload.repeat_reference);
          refreshOwner();
          if (payload.assigned_to_id) customerForm.elements.assigned_to_id.value = payload.assigned_to_id;
          updateCategoryGuidance();
          if(payload.portal_source_key){
            customerPanel.replaceChildren();customerPanel.hidden=true;customerClearButton();
            const key=payload.portal_source_key;
            void json('customers/suggest/',{source_key:key}).then(result=>{
              if(sequence===customerSequence&&customerForm.elements.portal_source_key.value===key){customerFieldNotes(result.data.selection);customerSelectionWarnings(result.data.selection);}
            }).catch(()=>{if(sequence===customerSequence&&customerForm.elements.portal_source_key.value===key)customerStatus('Master Data match unavailable. Clear the selection to continue manually.');});
          }
          if (payload.sub_county && !control.value) return 'Draft restored. Choose the constituency again; its availability changed. Reselect any files.';
        },
      });
      initializeVoiceInput();
      updateEvidenceHints();
      setView('queueView');
      const reportEntry = new URLSearchParams(window.location.search);
      if (reportEntry.get('view') !== 'reports' || !can('complaint.reports.view')) await loadCases();
      const initialCase = document.body.dataset.initialCase;
      if (initialCase && !initialCase.includes('{')) await openCase(initialCase);
      if(document.body.dataset.initialView==='settingsView')openComplaintSettings(false);
      if (reportEntry.get('view') === 'reports' && can('complaint.reports.view')) {
        const formNode = $('globalFilters');
        for (const key of ['branch', 'category', 'status', 'date_from', 'date_to', 'date_basis']) {
          const input = formNode.elements[key];
          if (input && reportEntry.has(key)) {
            const value = reportEntry.get(key);
            if (['branch', 'category'].includes(key)) preserveSelectOptions(input, [{label: value}], key === 'branch' ? 'Any Branch' : 'Any Category');
            input.value = key === 'status' ? value.toLowerCase() : value;
          }
        }
        formNode.elements.date_mode.value = reportEntry.get('date_from') ? 'custom' : 'all';
        updateReportDateControls();
        // Read-only drill-down uses the same server filters as graph clicks.
        const metric = reportEntry.get('metric');
        if (['late', 'resolution'].includes(metric)) {
          state.reportDrill = { filters: {metric, date_basis: 'resolved'}, label: metric === 'late' ? 'Late resolutions' : 'Resolution time' };
          $('complaintChartSelection').hidden = false;
          $('complaintChartSelection').textContent = state.reportDrill.label + ' ×';
        }
        await openGlobalWorkspace();
      }
    } catch (error) {
      $('loadingState').textContent = error.message || 'Complaints could not be opened.';
      presentError(error, bootstrap);
    }
  }

  async function loadCases() {
    const sequence = ++state.queueSequence;
    state.queueAbort?.abort();
    const controller = new AbortController(); state.queueAbort = controller;
    $('caseList').replaceChildren(loadingNode('Loading complaints...'));
    try {
      const response = await json('cases/', { status: state.status, query: state.query, page: state.page, ...state.queueFilters }, {signal:controller.signal});
      if (sequence !== state.queueSequence) return;
      if (response.counts) updateCounts(response.counts);
      syncQueueFilterOptions(response.filter_options || {});
      const pagination = response.pagination || { page: 1, pages: 1, total: response.cases.length };
      state.page = pagination.page; state.pages = pagination.pages;
      $('queueResultCount').textContent = `${pagination.total} complaint${pagination.total === 1 ? '' : 's'}`;
      if (response.cases?.some(row => row.sync_status === 'pending')) wakePublication();
      renderCases(response.cases || [], response.start_index || 0);
      $('queuePagination').hidden = pagination.pages <= 1;
      $('queuePageLabel').textContent = `Page ${pagination.page} of ${pagination.pages}`;
      $('queuePreviousBtn').disabled = pagination.page <= 1;
      $('queueNextBtn').disabled = pagination.page >= pagination.pages;
    } catch (error) {
      if (sequence !== state.queueSequence) return;
      $('caseList').replaceChildren(textNode('p', 'Complaints could not be loaded.', 'empty'));
      presentError(error, loadCases);
    } finally {
      if (state.queueAbort === controller) state.queueAbort = null;
    }
  }

  function syncQueueFilterOptions(options) {
    const form = $('complaintQueueFilters');
    for (const [name, key, placeholder] of [['branch','branches','All branches'],['category','categories','All types'],['county','counties','All Counties']]) {
      const select = form.elements[name];
      select.replaceChildren(new Option(placeholder, ''));
      if(name==='county')select.add(new Option('Not Recorded','__missing__'));
      for (const item of options[key] || [])if(item.label!=='Not provided')select.add(new Option(item.label, item.label));
      const selected = state.queueFilters[name];
      if (selected && ![...select.options].some(option=>option.value===selected)) select.add(new Option(`${selected} (no matches)`, selected));
      select.value = selected;
    }
    const count = (state.queueFilters.date_mode&&state.queueFilters.date_mode!=='all'?1:0)+Object.entries(state.queueFilters).filter(([name,value])=>['branch','county','category','stage','reporting_team'].includes(name)&&value).length;
    $('complaintQueueFilterCount').textContent = String(count);
    $('complaintQueueFilterCount').hidden = !count;
  }
  function closeQueueFilters() {
    $('complaintQueueFilterOverlay').hidden = true;
    document.body.classList.remove('complaint-filter-open');
    state.queueFilterReturnFocus?.focus?.(); state.queueFilterReturnFocus = null;
  }
  function openQueueFilters() {
    state.queueFilterReturnFocus = document.activeElement;
    const form = $('complaintQueueFilters');
    for (const input of form.elements)if(input.name)input.value=state.queueFilters[input.name]||'';
    updatePeriodControls(form);form.querySelectorAll('input[type="date"]').forEach(input=>input._syncDisplay?.());
    $('complaintQueueFilterOverlay').hidden = false;
    document.body.classList.add('complaint-filter-open');
    $('complaintQueueFilterSheet').focus();
  }

  function renderCases(cases, start) {
    const list = $('caseList'); list.replaceChildren();
    if (!cases.length) { list.appendChild(textNode('p', 'No complaints match this view.', 'empty')); return; }
    cases.forEach((item, index) => {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'case-row'; button.dataset.caseId = item.case_id;
      const body = document.createElement('div');
      const meta = document.createElement('div'); meta.className = 'case-meta-line';
      meta.append(
        metaItem(item.customer_phone ? 'phone' : 'file', item.customer_phone || item.customer_id || 'Customer details required'),
        metaItem('tag', item.category || 'Other Complaint'),
        metaItem('map-pin', item.branch || 'Branch not provided'),
      );
      const resolved = item.status === 'CLOSED' || item.status === 'Closed';
      const age = document.createElement('p');
      age.className = `case-age ${resolved ? 'resolved' : (item.needs_details ? 'attention' : 'pending')}`;
      age.append(iconNode(resolved ? 'circle-check' : 'clock'), textNode('span', item.age_label || ''));
      const date = resolved ? item.actioned_at : item.reported_at;
      if (date) age.append(textNode('span', date.slice(0, 10), resolved ? 'actioned-date' : 'reported-date'));
      body.append(
        textNode('p', `#${start + index} · ${item.reference_number || item.case_id}`, 'case-reference'),
        textNode('h2', item.customer_name || 'Unnamed customer'),
        meta,
        age,
      );
      button.append(body, statusStack(item));
      button.addEventListener('click', () => openCase(item.case_id));
      list.appendChild(button);
    });
  }

  async function openCase(caseId) {
    const source = document.querySelector(`[data-case-id="${CSS.escape(caseId)}"]`);
    setActionLoading(source, true, 'Opening');
    try {
      const response = await json(`cases/${encodeURIComponent(caseId)}/`);
      response.case.group_id = state.groupId; response.case.global_read = false;
      state.returnWorkspace = 'queue'; renderDetail(response.case); setView('detailView');
    } catch (error) { presentError(error, () => openCase(caseId)); }
    finally { setActionLoading(source, false); }
  }
  async function openGlobalCase(caseUuid) {
    try {
      const response = await json(`global/cases/${encodeURIComponent(caseUuid)}/`);
      response.case.global_read = true; state.returnWorkspace = 'global';
      renderDetail(response.case); setView('detailView');
    } catch (error) { presentError(error, () => openGlobalCase(caseUuid)); }
  }
  function syncLabel(value) {
    return ({ success: 'Synced', pending: 'Pending', failed: 'Failed', not_required: 'Not Applicable', suspended: 'Paused' })[value] || value || 'Not recorded';
  }

  function showSheetState(value) {
    const stateNode = $('sheetState');
    const label = 'Sheet Sync: ' + syncLabel(value);
    stateNode.title = label;
    stateNode.dataset.state = value || '';
    const symbol = {success:'cloud-check', pending:'upload', failed:'x'}[value] || 'clock';
    const text = textNode('span', label);
    if (value === 'success' || value === 'pending') text.className = 'detail-accessible';
    stateNode.replaceChildren(iconNode(symbol), text);
  }

  function detailField(icon, label, value) {
    const field = metaItem(icon, value);
    field.title = label;
    field.setAttribute('role', 'group');
    field.setAttribute('aria-label', label);
    return field;
  }

  function selectHbAction(action) {
    if (voiceRecorder?.state === 'recording') { notify('Finish your recording before switching actions.'); return; }
    const commenting = action === 'comment' && !$('commentTab').hidden;
    const returning = action === 'return' && !$('verifyPanel').hidden;
    const reopening = action === 'reopen' && !$('reopenTab').hidden;
    state.hbAction = commenting ? 'comment' : returning ? 'return' : reopening ? 'reopen' : 'default';
    $('returnPanel').open = returning;
    $('verifyFix').hidden = commenting || returning;
    $('commentForm').hidden = !commenting;
    $('resolveForm').hidden = commenting || returning || !state.canResolve;
    $('reopenForm').hidden = !reopening;
    for (const key of ['comment','resolve','reopen'])
      $(key+'Tab').setAttribute('aria-expanded', String(!$(key+'Form').hidden));
    mainAction?.sync();
  }

  function renderDetail(item, preserveDraft) {
    if (!preserveDraft && state.currentCase?.case_id !== item.case_id) {
      resetVoiceField('complaint_resolution_note');
      resetVoiceField('complaint_resolution_comment');
      resetVoiceField('complaint_reopen_reason');
    }
    state.currentCase = item;
    $('detailCaseId').textContent = item.reference_number || item.case_id;
    const editor = $('complaint-correction');
    editor.hidden = !(item.correction_values || (!item.global_read && item.actions?.assign));
    editor.open = false;
    editor.ontoggle = null;
    editor.querySelector('form')?.remove();
    const toggle = editor.querySelector('summary');
    toggle.title = item.correction_values ? 'Edit complaint fields' : 'Assign officer';
    toggle.setAttribute('aria-label',toggle.title);
    if(item.correction_values){
      const formNode=document.createElement('form');formNode.className='complaint-correction-form';
      const labels={customer_name:'Customer Name',customer_id:'National ID',customer_phone:'Primary Phone',secondary_phone:'Alternate Phone',branch_region:'Branch',county:'County',sub_county:'Constituency',village:'Village / Landmark',complaint_category:'Complaint Type',complaint_description:'Description',timestamp:'Reported At (Nairobi)',date_resolved:'Closed At (Nairobi)'};
      Object.entries(labels).forEach(([key,title])=>{
        if(!(key in item.correction_values))return;
        const label=document.createElement('label');label.appendChild(textNode('span',title));
        const input=document.createElement(['county','sub_county'].includes(key)?'select':key==='complaint_description'?'textarea':'input');input.name=key;
        if(['customer_name','complaint_description'].includes(key))label.className='correction-full';
        if(['timestamp','date_resolved'].includes(key)){
          input.type='datetime-local';input.step='1';input.required=key==='timestamp';
          input.value=(item.correction_values[key]||'').slice(0,19);input.dataset.originalValue=input.value;label.className='correction-date';
        }else{if(['county','sub_county'].includes(key))input.add(new Option(item.correction_values[key]||'Not set',item.correction_values[key]||''));input.value=item.correction_values[key]||'';if(key==='complaint_description')input.rows=3;}
        if(['timestamp','date_resolved'].includes(key)){
          const wrap=document.createElement('div');wrap.className='complaint-correction-date';
          const display=document.createElement('input');display.type='text';display.placeholder='dd/mm/yyyy HH:mm';display.required=key==='timestamp';display.dataset.correctionDate=key;display.inputMode='numeric';
          const format=value=>value?value.slice(8,10)+'/'+value.slice(5,7)+'/'+value.slice(0,4)+' '+value.slice(11,16):'';
          display.value=format(input.value);
          display.oninput=()=>{
            const match=display.value.match(/^(\d{2})\/(\d{2})\/(\d{4}) (\d{2}):(\d{2})$/);
            if(!display.value&&!display.required){input.value='';display.setCustomValidity('');return;}
            const value=match?`${match[3]}-${match[2]}-${match[1]}T${match[4]}:${match[5]}`:'';
            const probe=new Date(value+'+03:00');
            const valid=match&&Number.isFinite(probe.getTime())&&Number(match[4])<24&&Number(match[5])<60&&new Date(Number(match[3]),Number(match[2])-1,Number(match[1])).getDate()===Number(match[1]);
            display.setCustomValidity(valid?'':'Use dd/mm/yyyy HH:mm.');if(valid)input.value=value;
          };
          const calendar=textNode('button','');calendar.type='button';calendar.className='icon-button';calendar.setAttribute('aria-label','Choose '+title.toLowerCase());
          calendar.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/></svg>';
          calendar.onclick=()=>{try{input.showPicker();}catch{display.focus();}};
          input.className='correction-native-picker';input.tabIndex=-1;input.setAttribute('aria-hidden','true');input.onchange=()=>{display.value=format(input.value);display.setCustomValidity('');};
          wrap.append(display,calendar,input);label.appendChild(wrap);
        }else label.appendChild(input);
        formNode.appendChild(label);
      });
      const save=textNode('button','Save correction');save.type='submit';formNode.appendChild(save);editor.appendChild(formNode);
      const locationHint=textNode('small','');locationHint.setAttribute('role','status');formNode.insertBefore(locationHint,save);
      let locationRequest=0;
      async function loadCorrectionLocations(){
        const request=++locationRequest,county=formNode.elements.county,sub=formNode.elements.sub_county;
        if(!county||!sub)return;
        save.disabled=true;
        const countyValue=county.value,subValue=sub.value;
        try{
          const response=await getJson('location-options/',{case_id:item.case_id,branch:formNode.elements.branch_region?.value||'',county:countyValue});
          if(request!==locationRequest||!formNode.isConnected)return;
          let historical=false;
          for(const [control,options,value,label] of [[county,response.data.counties,countyValue,'Not set'],[sub,response.data.sub_counties,subValue,'Not set']]){
            locationSelectOptions(control,(options||[]).map(location=>({...location,code:location.name})),label);
            if(value&&![...control.options].some(option=>option.value===value)){control.add(new Option(value+' (historical value)',value));historical=true;}
            control.value=value;
          }
          sub.disabled=!county.value;locationHint.textContent=historical?'Historical location retained. Choose a listed value when correcting it.':'';
        }catch(error){if(request===locationRequest){locationHint.replaceChildren(document.createTextNode('Location choices unavailable. Your edits are retained. '));const retry=textNode('button','Retry');retry.type='button';retry.onclick=loadCorrectionLocations;locationHint.appendChild(retry);}}
        finally{if(request===locationRequest)save.disabled=false;}
      }
      formNode.elements.county?.addEventListener('change',()=>{formNode.elements.sub_county.value='';loadCorrectionLocations();});
      formNode.elements.branch_region?.addEventListener('change',loadCorrectionLocations);
      editor.ontoggle=()=>{if(editor.open)loadCorrectionLocations();};
      formNode.addEventListener('submit',async event=>{event.preventDefault();save.disabled=true;try{const fields={...Object.fromEntries(new FormData(formNode)),expected_revision:item.revision,client_request_id:pendingWriteId('correct:'+item.case_id,'complaint-correction')};
        for(const key of ['county','sub_county'])if(formNode.elements[key])fields[key]=formNode.elements[key].value;
        for(const key of ['timestamp','date_resolved']){
          const input=formNode.elements.namedItem(key);if(!input)continue;
          const original=item.correction_values[key]||'';
          fields[key]=input.value===input.dataset.originalValue?original:input.value?input.value+'+03:00':'';
        }
        const response=await json('cases/'+encodeURIComponent(item.case_id)+'/correct/',fields,item.group_id||state.groupId);settleWrite('correct:'+item.case_id);renderDetail(response.case);notify('Correction saved.');}catch(error){settleWrite('correct:'+item.case_id,error);if(error.status===409)showConflict(error);else presentError(error);}finally{save.disabled=false;}});
    }
    $('detailName').textContent = item.customer_name || 'Unnamed customer';
    showTeam($('detailAddressedTo'), item);
    $('detailLegacy').hidden = item.source_attribution?.type !== 'legacy_workbook';
    $('detailStatus').textContent = displayStatus(item.status);
    $('detailStatus').className = `status-pill ${displayStatus(item.status).toLowerCase()}`;
    $('detailNeedsDetails').hidden = !item.needs_details;
    const ids = $('detailIdentifiers'); ids.replaceChildren();
    if (item.customer_phone) ids.append(detailField('phone', 'Phone', item.customer_phone));
    if (item.customer_id) ids.append(detailField('id-card', 'National ID', item.customer_id));
    $('detailDescription').textContent = item.description || 'No description recorded.';
    const meta = $('detailMeta'); meta.replaceChildren();
    if (item.category) {
      const category = detailField('tag', 'Complaint type', item.category);
      category.className = 'complaint-type';
      meta.append(category);
    }
    if (item.branch) meta.append(detailField('map-pin', 'Branch', item.branch));
    if (item.reported_at) meta.append(detailField('clock', 'Reported', item.reported_at));
    if (item.assigned_to) {
      const owner = detailField('headset', 'JBL officer', item.assigned_to);
      owner.id = 'caseOwner';
      meta.append(owner);
    }
    const source = item.source_attribution || {};
    $('detailSource').textContent = ['officer','legacy_workbook'].includes(source.type) ? ''
      : (source.type === 'batch' ? `${source.label} · Uploaded by ${source.actor} · ${source.created_at}` : (source.label || ''));
    $('detailSource').hidden = !$('detailSource').textContent;
    $('detailSync').querySelector('button')?.remove();
    showSheetState(item.sync_status);
    if(!item.global_read && item.sheet_projection_enabled && can('complaint.case.sync.retry')){
      const resync=document.createElement('button');
      resync.type='button'; resync.className='icon-button'; resync.title='Retry publication';
      resync.setAttribute('aria-label',resync.title); resync.append(iconNode('refresh-cw'));
      resync.onclick=async()=>{resync.disabled=true;try{const result=await json('cases/'+encodeURIComponent(item.case_id)+'/sync-retry/',{refresh_snapshot:!!item.sheet_projection_enabled,client_request_id:pendingWriteId('resync:'+item.case_id,'complaint-resync')},item.group_id||state.groupId);settleWrite('resync:'+item.case_id);renderDetail(result.case);notify('Publication retry requested.');}catch(error){settleWrite('resync:'+item.case_id,error);presentError(error);}finally{resync.disabled=false;}};
      $('detailSync').appendChild(resync);
    }

    if (!preserveDraft) $('evidencePanel').open = true;
    renderEvidence(item.evidence || []); renderActivity(item.updates || []);
    $('evidencePanel').hidden = !!item.global_read && !item.evidence?.length; $('activityPanel').hidden = false;
    const actions = item.actions || {
      close: can('complaint.case.close'), reopen: can('complaint.case.reopen'),
      comment: can('complaint.case.comment'), verification_comment: can('complaint.case.verification.comment'),
      complete_details: can('complaint.case.details.complete'),
    };
    renderWorkflow(item, actions, preserveDraft);
    if (publicationPending(item)) {
      wakePublication(item.group_id || state.groupId);
      watchPublication(item);
    }
    $('completeDetailsForm').hidden = !item.needs_details || !actions.complete_details;
    const closed = ['Closed', 'CLOSED', 'Resolved'].includes(item.stored_status || item.status);
    const hbComment = actions.comment && !closed;
    state.canResolve = !!(actions.close || actions.action) && !closed;
    $('commentTab').hidden = !(hbComment || actions.verification_comment);
    $('resolveTab').hidden = !actions.close || closed;
    $('reopenTab').hidden = !actions.reopen || !closed;
    $('hbActionTabs').hidden = ['commentTab','resolveTab','reopenTab'].every(id => $(id).hidden);
    $('commentTypeLabel').hidden = !(hbComment && actions.verification_comment);
    const commentType = actions.verification_comment && !(hbComment && actions.action) ? 'jbl' : 'hb';
    if (!preserveDraft || !hbComment || !actions.verification_comment) $('commentType').value = commentType;
    $('commentOwner').hidden = true;
    const receiver = item.addressed_to === 'JBL' ? 'JBL' : 'HB';
    $('commentType').options[0].textContent = receiver === 'HB' ? 'JBL' : 'HB';
    $('commentType').options[1].textContent = receiver;
    const reporter = receiver === 'HB' ? 'JBL' : 'HB';
    $('commentType').onchange = () => {
      const pending = item.workflow_version === 2 && ['OPEN', 'ACKNOWLEDGED'].includes(item.status);
      $('commentHelp').textContent = pending && $('commentType').value === 'jbl'
        ? `${receiver} must mark it Actioned before ${reporter} can close it.`
        : pending && item.status === 'OPEN' ? `The first comment from ${receiver} acknowledges the complaint.`
        : 'Comments do not close the complaint.';
    };
    $('commentType').onchange();
    $('fixTeam').textContent = 'Actioned by ' + receiver;
    const waiting = $('waitingForTeam');
    waiting.hidden = item.workflow_version !== 2 || closed || actions.verify || state.canResolve || item.needs_details;
    waiting.replaceChildren();
    if (!waiting.hidden) {
      const verification = item.status === 'ACTIONED';
      const action = item.status === 'ACKNOWLEDGED' || item.return_note || item.returned_at;
      const stage = verification ? 'verification' : action ? 'action' : 'acknowledgement';
      const art = document.createElement('span');
      art.className = 'waiting-art';
      art.setAttribute('aria-hidden', 'true');
      const icons = verification ? ['user', 'circle-help', 'check'] : action ? ['wrench'] : ['mail', 'clock'];
      for (const icon of icons) art.append(iconNode(icon, 'waiting-' + icon));
      waiting.dataset.stage = stage;
      waiting.append(art, textNode('span', 'Awaiting ' + (verification ? reporter : receiver) + ' ' + stage));
    }
    selectHbAction(preserveDraft ? state.hbAction : 'default');
    $('detailBackLabel').textContent = state.returnWorkspace === 'global' ? 'Overview' : 'Complaints';
    if (!preserveDraft) {
      $('completeDetailsForm').reset(); $('resolveForm').reset(); $('commentForm').reset(); $('commentType').value = commentType; $('reopenForm').reset();
      clearEvidence('resolve'); clearEvidence('comment'); clearEvidence('reopen'); $('conflictPanel').hidden = true;
      const complete = $('completeDetailsForm').elements;
      complete.customer_phone.value = item.customer_phone || '';
      complete.customer_phone.readOnly = !!item.customer_phone;
      complete.customer_id.value = item.customer_id || '';
      complete.customer_id.readOnly = !!item.customer_id && /^\d+$/.test(item.customer_id);
      complete.complaint_category.value = item.category || '';
    }
  }

  function displayHistoryNote(note) {
    const value = String(note || '');
    const friendlyLegacyNotes = {
      'the case is now fully resolved': 'Complaint marked as resolved',
      'the case was resolved': 'Complaint resolved',
      'the customer is still complaining': 'Customer reported the issue again',
    };
    return friendlyLegacyNotes[value.trim().toLowerCase()] || value;
  }
  let publicationTimer;
  function publicationPending(item) {
    return item.sync_status === 'pending' || item.evidence?.some(file => file.status === 'pending');
  }
  function watchPublication(item, delay = 3000) {
    clearTimeout(publicationTimer);
    const timer = setTimeout(async () => {
      const current = () => timer === publicationTimer && state.currentCase === item && !$('detailView').hidden;
      if (!current()) return;
      if (!document.hidden && navigator.onLine) {
        try {
          const path = item.global_read ? 'global/cases/' + encodeURIComponent(item.id) : 'cases/' + encodeURIComponent(item.case_id);
          const {case: fresh} = await json(path + '/', item.global_read ? {} : {group_id:item.group_id || state.groupId, publication_only:true});
          if (!current()) return;
          // Only merge publication facts. Never advance the revision under an unsaved form.
          const files = new Map((fresh.evidence || []).map(file => [file.id, file]));
          const updated = (item.evidence || []).map(file => files.get(file.id) || file);
          const changed = JSON.stringify(updated) !== JSON.stringify(item.evidence);
          item.evidence = updated;
          item.sync_status = fresh.sync_status;
          showSheetState(item.sync_status);
          if (changed) {
            renderEvidence(item.evidence);
            const expanded = $('activityList').querySelector('[aria-expanded="true"]');
            renderActivity(item.updates || []);
            if (expanded) $('activityList').querySelector('.previous-comments')?.click();
          }
        } catch { /* A later read can recover without resubmitting the change. */ }
      }
      if (current() && publicationPending(item)) watchPublication(item, Math.min(delay * 2 || 3000, 30000));
    }, delay);
    publicationTimer = timer;
  }

  function renderEvidence(items) {
    $('attachmentCount').textContent = '(' + items.length + ')';
    const node = $('evidenceList'); node.replaceChildren();
    state.persistedEvidence = (items || []).filter(item => item.preview_url);
    if (!items.length) { node.appendChild(textNode('p', 'No attachments available.', 'muted')); return; }
    items.forEach(item => {
      const row = document.createElement('div'); row.className = 'item evidence-item'; row.appendChild(textNode('strong', item.name));
      if (item.status !== 'success') {
        const failed = item.status === 'failed';
        const label = item.sharing_pending ? (failed ? 'Drive sharing restricted' : 'Sharing pending')
          : failed ? 'Upload needs attention' : item.uploading ? 'Uploading' : 'Upload pending';
        const status = textNode('small', failed ? label : 'Saved', 'file-state');
        status.title = label; status.setAttribute('aria-label', 'Saved. ' + label);
        status.append(iconNode(failed || item.uploading ? 'refresh-cw' : 'clock', item.uploading ? 'uploading' : ''));
        row.append(status);
        if (failed && (state.currentCase.global_read ? state.currentCase.actions?.sync_retry : can('complaint.case.sync.retry'))) {
          const retry = buttonWithIcon('Retry', 'refresh-cw', 'media-link');
          retry.onclick = async () => {
            retry.disabled = true;
            const current = state.currentCase;
            try {
              await json('cases/' + encodeURIComponent(current.case_id) + '/sync-retry/',
                {group_id:current.group_id || state.groupId, client_request_id:requestId('retry')});
              if (state.currentCase === current) { wakePublication(current.group_id || state.groupId); watchPublication(current); }
            } catch (error) { presentError(error); }
            finally { retry.disabled = false; }
          };
          row.append(retry);
        }
      } else {
        const done = iconNode('circle-check'); done.setAttribute('title', 'Published'); row.append(done);
      }
      if (item.preview_url) {
        const button = buttonWithIcon('View', 'eye', 'media-link');
        button.addEventListener('click', () => openPersistedEvidence(item, button));
        row.appendChild(button);
      } else if (item.status === 'success') {
        row.appendChild(textNode('small', 'Preview unavailable', 'muted'));
      }
      node.appendChild(row);
    });
  }
  function mediaHeaders(accessRequestId) {
    return { 'X-Telegram-Init-Data': state.initData, 'X-Request-ID': accessRequestId || requestId('complaint-evidence') };
  }
  let complaintImageGestures = null;
  function resetMediaViewerGestures() {
    complaintImageGestures?.dispose(); complaintImageGestures = null;
  }
  function activateMediaViewerGestures() {
    resetMediaViewerGestures();
    const content = $('mediaViewerContent'); const image = content.querySelector('.media-viewer-image');
    content.setAttribute('aria-label', image
      ? 'File preview. Swipe left or right to browse files. Pinch to zoom this image.'
      : 'File preview. Swipe left or right to browse files.');
    if (image) complaintImageGestures = window.SecureMediaViewer.bindImageGestures(content, image, {onNavigate:navigateMediaViewer});
  }
  function closeMediaViewer() {
    state.mediaViewerRequestSequence += 1;
    state.mediaViewerAbort?.abort(); state.mediaViewerAbort = null;
    resetMediaViewerGestures();
    $('mediaViewerOverlay').hidden = true; $('mediaViewerContent').replaceChildren();
    $('mediaViewerActions').hidden = true;
    window.SecureMediaViewer?.revoke(state.mediaViewerObjectUrl); state.mediaViewerObjectUrl = '';
    state.mediaViewerMode = ''; state.mediaViewerTarget = ''; state.mediaViewerItemId = '';
    const restore = state.mediaViewerRestoreFocus; state.mediaViewerRestoreFocus = null; restore?.focus?.();
  }
  function showMediaViewer(restoreFocus) {
    state.mediaViewerAbort?.abort();
    state.mediaViewerAbort = new AbortController();
    resetMediaViewerGestures();
    if (!$('mediaViewerOverlay').hidden) {
      window.SecureMediaViewer?.revoke(state.mediaViewerObjectUrl); state.mediaViewerObjectUrl = '';
      $('mediaViewerContent').replaceChildren();
    } else {
      state.mediaViewerRestoreFocus = restoreFocus || null;
    }
    $('mediaViewerTitle').textContent = 'File Preview';
    $('mediaViewerContent').replaceChildren(loadingNode('Loading secure file...')); $('mediaViewerOverlay').hidden = false;
  }
  function mediaViewerEntries() {
    if (state.mediaViewerMode === 'selected') return state.evidence[state.mediaViewerTarget] || [];
    if (state.mediaViewerMode === 'persisted') return state.persistedEvidence || [];
    return [];
  }
  function updateMediaViewerControls(item) {
    const entries = mediaViewerEntries();
    const index = entries.findIndex(entry => state.mediaViewerMode === 'selected'
      ? entry.id === state.mediaViewerItemId
      : entry.preview_url === state.mediaViewerItemId);
    $('mediaViewerSub').textContent = index >= 0
      ? `${index + 1} of ${entries.length} · ${item?.file?.name || item?.name || 'Attachment'}`
      : (item?.file?.name || item?.name || 'Attachment');
    const localImage = state.mediaViewerMode === 'selected' && item?.file?.type.startsWith('image/');
    $('mediaViewerActions').hidden = state.mediaViewerMode !== 'selected';
    $('mediaViewerPrevious').hidden = $('mediaViewerNext').hidden = !localImage || entries.length < 2;
    $('mediaViewerPrevious').disabled = index <= 0;
    $('mediaViewerNext').disabled = index < 0 || index >= entries.length - 1;
    const selected = state.mediaViewerMode === 'selected';
    $('mediaViewerActions').dataset.mode = selected
      ? (localImage ? (entries.length === 1 ? 'single-image' : 'selected-image') : 'selected-file')
      : 'persisted';
    $('mediaViewerDelete').hidden = !selected;
    $('mediaViewerRetake').hidden = !selected || !String(item?.file?.type || '').startsWith('image/');
  }
  async function openPersistedEvidence(item, button) {
    state.mediaViewerMode = 'persisted'; state.mediaViewerTarget = '';
    state.mediaViewerItemId = item.preview_url; showMediaViewer(button);
    updateMediaViewerControls(item);
    const requestSequence = ++state.mediaViewerRequestSequence;
    try {
      const viewer = window.SecureMediaViewer;
      if (!viewer) throw new Error('The secure evidence viewer is unavailable. Refresh and retry.');
      const groupId = state.currentCase.group_id || state.groupId; const accessRequestId = requestId('complaint-evidence');
      const blob = await viewer.fetchAuthorizedBlob(item.preview_url, {
        method: 'POST',
        signal: state.mediaViewerAbort.signal,
        headers: { ...mediaHeaders(accessRequestId), 'Content-Type': 'application/json', 'Idempotency-Key': accessRequestId },
        body: JSON.stringify({ group_id: groupId, client_request_id: accessRequestId }),
      });
      if (requestSequence !== state.mediaViewerRequestSequence || state.mediaViewerItemId !== item.preview_url) return;
      state.mediaViewerObjectUrl = viewer.renderBlob($('mediaViewerContent'), blob, {
        mimeType: item.mime_type || '', name: item.name || 'Complaint evidence',
        onNext:() => navigateMediaViewer(1), onPrevious:() => navigateMediaViewer(-1),
      });
    } catch (error) {
      if (requestSequence !== state.mediaViewerRequestSequence) return;
      $('mediaViewerContent').replaceChildren(textNode('p', `${error.message || 'The evidence could not be opened.'} Close this view and retry.`, 'media-viewer-error'));
    }
  }
  function renderActivity(items) {
    const node = $('activityList'); node.replaceChildren();
    if (!items.length) { node.appendChild(textNode('p', 'No complaint history available.', 'muted')); return; }
    const grouped = [], groups = new Map();
    items.forEach(item => {
      // Only records explicitly tied to the same operation may share an entry.
      // Separate comments/actions are never merged just because their times match.
      const key = item.action_group && item.action !== 'commented'
        ? JSON.stringify([item.action_group, item.action, item.updated_by, item.actor_affiliation]) : '';
      const existing = key && groups.get(key);
      if (existing) {
        existing.notes = [...new Set([...existing.notes, item.note].filter(Boolean))];
        existing.changes.push(...(item.display_changes || item.changes || []));
      } else {
        const entry = {...item, notes:item.note ? [item.note] : [], changes:[...(item.display_changes || item.changes || [])]};
        grouped.push(entry);
        if (key) groups.set(key, entry);
      }
    });
    const comments = [];
    grouped.forEach(item => {
      const row = document.createElement('div'); row.className = 'item history-item';
      if (item.legacy_sections) {
        const body = document.createElement('div');
        body.className = 'legacy-notes';
        for (const section of item.legacy_sections) {
          body.append(textNode('strong', section.label), textNode('p', section.text));
        }
        const source = document.createElement('details');
        source.append(textNode('summary','Source details'), textNode('p', [
          'Legacy workbook', item.updated_by && 'Imported by ' + item.updated_by, item.created_at
        ].filter(Boolean).join(' · ')),textNode('small','Original authors and times may be unavailable.'));
        body.append(source);
        row.append(iconNode('history','item-icon'),body);
        node.append(row);
        return;
      }
      const actions = {legacy_resolution:'Historical resolution', verification_enabled:'Verification enabled by', acknowledged:'Acknowledged by', actioned:'Actioned by', verified:'Verified and closed by', returned:'Returned for action by', assigned:'Assigned by', fields_corrected:'Complaint fields corrected by IT', legacy_imported:'Historical complaint imported by', created:'Complaint recorded by', commented:'Comment by', verification_commented:'Comment by', staff_commented:'Comment by', resolved:'Closed by', reopened:'Reopened by', details_completed:'Details completed by', updated:'Updated by'};
      const action = actions[item.action] || (item.status === 'Closed' ? 'Closed by' : item.status === 'Reopened' ? 'Reopened by' : !item.old_status && item.status === 'Open' ? 'Complaint recorded by' : 'Updated by');
      const creation = action === 'Complaint recorded by';
      const content = document.createElement('div');
      const affiliation = ['JBL', 'HB'].includes(item.actor_affiliation) ? item.actor_affiliation : 'Role unknown';
      const heading = document.createElement('div'); heading.className = 'history-heading';
      const affiliationClass = affiliation === 'Role unknown' ? 'unknown' : affiliation.toLowerCase();
      heading.append(textNode('strong', item.updated_by ? `${action} ${item.updated_by}` : action.replace(/ by$/, '')), textNode('span', affiliation, `history-affiliation history-affiliation-${affiliationClass}`));
      content.append(heading);
      const noteText = item.notes.filter(note => !/^(complaint recorded|complaint (marked as )?resolved|the case (is now fully|was) resolved)[.!]?$/i.test(String(note).trim())).join('\n');
      if (noteText) {
        const note = document.createElement('div');
        if (window.MiniAppActivityChanges) note.innerHTML = window.MiniAppActivityChanges.textHtml(displayHistoryNote(noteText));
        else note.textContent = displayHistoryNote(noteText);
        content.append(note);
      }
      (item.evidence || []).forEach(file => {
        const found = state.currentCase.evidence?.find(e => e.id === file.id);
        const url = found?.drive_link;
        const linked = /^https:\/\/(drive|docs)\.google\.com\//.test(url || '');
        const link = textNode(linked ? 'a' : 'span', file.name, 'history-file');
        link.prepend(iconNode('paperclip'));
        if (linked) {
          link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer';
          if (window.Telegram?.WebApp?.openLink) link.onclick = event => {
            event.preventDefault(); window.Telegram.WebApp.openLink(url);
          };
        }
        content.append(link);
      });
      content.append(textNode('small', item.created_at || '', 'muted'));
      const changes = creation ? [] : item.changes.filter(change =>
        !['priority', 'status'].includes(change.field) && !(item.notes.length && change.field === 'resolution_details'));
      window.MiniAppActivityChanges?.append(content, changes, {title: action, detail: noteText});
      row.append(iconNode(item.status === 'Closed' ? 'circle-check' : 'history', 'item-icon'), content);
      if (['commented','verification_commented','staff_commented'].includes(item.action)) comments.push(row);
      node.appendChild(row);
    });
    if (comments.length > 1) {
      const toggle = textNode('button', '', 'previous-comments');
      toggle.type = 'button';
      const expand = open => {
        toggle.setAttribute('aria-expanded', String(open));
        toggle.textContent = (open ? 'Hide' : 'View') + ' previous comments (' + (comments.length - 1) + ')';
        for (const row of comments.slice(1)) row.hidden = !open;
      };
      toggle.onclick = () => expand(comments[1].hidden);
      comments[0].after(toggle);
      expand(false);
    }
  }

  function showConflict(error) {
    const current = error.payload?.current_case;
    if (!current) { presentError(error); return; }
    const draft = $('returnReason').value || $('commentForm').elements.comment_text.value || $('resolveForm').elements.resolution_text.value || $('reopenForm').elements.reason.value || (current.needs_details ? 'Your entered complaint details remain in the form.' : '');
    current.group_id = state.currentCase.group_id; current.global_read = state.currentCase.global_read;
    state.currentCase = current; $('conflictMessage').textContent = error.message;
    const resolution = current.resolution_comments?.[0] || current.latest_resolution;
    $('conflictWinningNote').textContent = resolution ? `${resolution.note}\n— ${resolution.updated_by}, ${resolution.created_at}` : 'Review the latest complaint before trying again.';
    $('conflictDraft').textContent = draft || 'No draft text was entered.';
    $('copyConflictDraftBtn').disabled = !draft || draft.startsWith('Your entered complaint details');
    renderDetail(current, true); $('conflictPanel').hidden = false;
    $('conflictPanel').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  async function copyConflictDraft() {
    const draft = $('conflictDraft').textContent;
    if (!draft || $('copyConflictDraftBtn').disabled) return;
    try { await navigator.clipboard.writeText(draft); notify('Your draft was copied.'); }
    catch (_) { notify('Copy was unavailable. Select and copy the retained draft above.', true); }
  }

  function appendEvidence(data, target) {
    state.evidence[target].forEach(item => data.append('evidence', item.file, item.file.name));
  }
  async function submitTransition(event, action) {
    event.preventDefault(); if (!state.currentCase || state.submitting) return;
    const formNode = event.currentTarget; const data = new FormData(formNode);
    if (!validateRequiredForm(formNode)) return;
    const targetGroup = state.currentCase.group_id || state.groupId;
    data.set('expected_revision', state.currentCase.revision);
    const writeKey = `transition:${action}:${state.currentCase.case_id}`;
    data.set('client_request_id', pendingWriteId(writeKey, 'complaint-transition'));
    const voiceField = action === 'comments' ? 'complaint_resolution_comment' : (action === 'resolve' ? 'complaint_resolution_note' : 'complaint_reopen_reason');
    if (acceptedVoiceAttempts[voiceField]?.id) data.set('voice_transcription_id', acceptedVoiceAttempts[voiceField].id);
    const evidenceTarget = action === 'comments' ? 'comment' : action;
    appendEvidence(data, evidenceTarget);
    const button = formNode.querySelector('button[type="submit"]');
    state.submitting = true; setActionLoading(button, true, action === 'comments' ? 'Saving' : (action === 'resolve' ? 'Saving' : 'Reopening')); utils.setCloseProtection?.('complaint-operation', true);
    try {
      const response = await form(`cases/${encodeURIComponent(state.currentCase.case_id)}/${action}/`, data, targetGroup);
      settleWrite(writeKey);
      resetVoiceField(voiceField, false);
      response.case.group_id = targetGroup; notify(response.message); clearEvidence(evidenceTarget);
      utils.setCloseProtection?.('complaint-transition-draft', false);
      if (action === 'resolve' && state.currentCase.actions?.action) {
        formNode.reset(); wakePublication(targetGroup); returnAfterDecision(); return;
      }
      void refreshCounts();
      if (action === 'comments') {
        response.case.global_read = state.currentCase.global_read;
        response.case.actions ||= state.currentCase.actions;
        renderDetail(response.case, true);
        if (state.returnWorkspace === 'global') await refreshGlobal();
      } else if (state.returnWorkspace === 'global') { await refreshGlobal(); await openGlobalCase(response.case.id); }
      else { response.case.global_read = false; renderDetail(response.case); }
      if (action === 'comments') {
        $('commentForm').elements.comment_text.value = '';
        selectHbAction('default');
        utils.setCloseProtection?.('complaint-transition-draft', !!$('returnReason').value || !!$('resolveForm').elements.resolution_text.value || state.evidence.resolve.length > 0);
      }
    } catch (error) { settleWrite(writeKey, error); if (error.status === 409) showConflict(error); else presentError(error, () => formNode.requestSubmit()); }
    finally { state.submitting = false; setActionLoading(button, false); utils.setCloseProtection?.('complaint-operation', false); }
  }

  async function submitCompleteDetails(event) {
    event.preventDefault(); if (!state.currentCase || state.submitting) return;
    const formNode = event.currentTarget; const data = new FormData(formNode);
    const idError = validateCustomerId(formNode.elements.customer_id);
    if (idError) return notify(idError, true);
    if (!validateContactPair(formNode) || !validateRequiredForm(formNode)) return;
    const targetGroup = state.currentCase.group_id || state.groupId;
    data.set('expected_revision', state.currentCase.revision);
    const writeKey = `details:${state.currentCase.case_id}`;
    data.set('client_request_id', pendingWriteId(writeKey, 'complaint-details'));
    const button = formNode.querySelector('button[type="submit"]');
    state.submitting = true; setActionLoading(button, true, 'Saving details'); utils.setCloseProtection?.('complaint-operation', true);
    try {
      const response = await form(`cases/${encodeURIComponent(state.currentCase.case_id)}/complete-details/`, data, targetGroup);
      settleWrite(writeKey);
      response.case.group_id = targetGroup; notify(response.message);
      utils.setCloseProtection?.('complaint-transition-draft', false); await refreshCounts();
      if (state.returnWorkspace === 'global') { await refreshGlobal(); await openGlobalCase(response.case.id); }
      else { response.case.global_read = false; renderDetail(response.case); }
    } catch (error) { settleWrite(writeKey, error); if (error.status === 409) showConflict(error); else presentError(error, () => formNode.requestSubmit()); }
    finally { state.submitting = false; setActionLoading(button, false); utils.setCloseProtection?.('complaint-operation', false); }
  }

  async function refreshCounts() {
    const sequence = state.queueSequence;
    try {
      const response = await json('cases/', {status:state.status, query:state.query, page:state.page, ...state.queueFilters});
      if (sequence === state.queueSequence && response.counts) updateCounts(response.counts);
    }
    catch (_) { /* Keep the last confirmed counts. */ }
  }
  async function submitCreate(event) {
    event.preventDefault(); if (state.submitting) return;
    const formNode = event.currentTarget;
    normalizeCustomerNameInput(formNode.elements.client_name);
    const data = new FormData(formNode);
    if (!validateContactPair(formNode) || !validateCreateFields(formNode)) return;
    const writeKey = 'create';
    const creationRequestId = pendingWriteId(writeKey, 'complaint-create');
    appendEvidence(data, 'create');
    data.set('client_request_id', creationRequestId);
    if (acceptedVoiceAttempts.complaint_description?.id) {
      data.set('voice_transcription_id', acceptedVoiceAttempts.complaint_description.id);
    }
    if (state.categoryInferenceToken) data.set('category_inference_token', state.categoryInferenceToken);
    if (state.latitude) { data.set('latitude', state.latitude); data.set('longitude', state.longitude); }
    const button = $('createSaveBtn'); state.submitting = true; setActionLoading(button, true, 'Creating');
    utils.setCloseProtection?.('complaint-operation', true); $('createSaveState').textContent = 'Saving…';
    try {
      const response = await form('cases/create/', data); settleWrite(writeKey);
      void creationDraft?.clear();
      resetVoiceField('complaint_description', false); formNode.reset();
      linkRepeat(); refreshOwner();
      locationSelectOptions(formNode.elements.sub_county, [], 'Select county first');
      formNode.elements.sub_county.disabled = true;
      state.latitude = ''; state.longitude = ''; resetLocationCapture(); hideSuggestion();
      utils.setCloseProtection?.('complaint-create-draft', false); $('createSaveState').textContent = 'Saved';
      notify(`${response.message || 'Complaint saved.'} ${response.case.reference_number || ''}`.trim()); void refreshCounts(); state.returnWorkspace = 'queue';
      response.case.group_id = state.groupId; response.case.global_read = false;
      renderDetail(response.case); setView('detailView');
      clearEvidence('create');
    } catch (error) { settleWrite(writeKey, error); $('createSaveState').textContent = 'Not Saved'; presentError(error, () => formNode.requestSubmit()); }
    finally { state.submitting = false; setActionLoading(button, false); utils.setCloseProtection?.('complaint-operation', false); }
  }
  function normalizedKenyanPhone(value) {
    if (utils.normalizeKenyanPhone) return utils.normalizeKenyanPhone(value);
    const raw = String(value || '').trim();
    if (!raw || !/^[0-9+\s()-]+$/.test(raw) || (raw.match(/\+/g) || []).length > 1 || (raw.includes('+') && !raw.startsWith('+'))) return '';
    let digits = raw.replace(/[\s()\-+]/g, '');
    if (digits.startsWith('00254')) digits = digits.slice(2);
    else if (digits.startsWith('005')) digits = `254${digits.slice(3)}`;
    if (/^2540[17]\d{8}$/.test(digits)) digits = `254${digits.slice(4)}`;
    else if (/^0[17]\d{8}$/.test(digits)) digits = `254${digits.slice(1)}`;
    else if (/^[17]\d{8}$/.test(digits)) digits = `254${digits}`;
    return /^254[17]\d{8}$/.test(digits) && !digits.startsWith('254199') ? digits : '';
  }
  function setFieldError(input, message) {
    if (!input) return;
    input.setCustomValidity(message || '');
    input.setAttribute('aria-invalid', message ? 'true' : 'false');
  }
  function showFirstFormError(formNode) {
    const invalid = formNode.querySelector(':invalid');
    if (invalid) {
      invalid.focus(); invalid.reportValidity();
      notify(invalid.validationMessage || 'Review the highlighted field.', true);
    }
    return false;
  }
  function validateRequiredForm(formNode) {
    if (utils.bindAccessibleForm) return utils.bindAccessibleForm(formNode).validate();
    for (const input of formNode.querySelectorAll('[required]')) {
      setFieldError(
        input,
        String(input.value || '').trim()
          ? ''
          : `${input.closest('label')?.querySelector('span')?.textContent || input.name.replace(/_/g, ' ')} is required.`,
      );
    }
    return formNode.checkValidity() || showFirstFormError(formNode);
  }
  function validateContactPair(formNode) {
    if (utils.bindAccessibleForm) return utils.bindAccessibleForm(formNode).validate();
    const primary = formNode.elements.customer_phone;
    const secondary = formNode.elements.secondary_phone;
    const primaryValue = String(primary?.value || '').trim();
    const secondaryValue = String(secondary?.value || '').trim();
    const normalizedPrimary = primaryValue ? normalizedKenyanPhone(primaryValue) : '';
    const normalizedSecondary = secondaryValue ? normalizedKenyanPhone(secondaryValue) : '';
    setFieldError(
      primary,
      !primaryValue ? 'Primary Mobile Number is required.' : (!normalizedPrimary ? 'Enter a valid Kenyan mobile number.' : ''),
    );
    setFieldError(secondary, secondaryValue && !normalizedSecondary ? 'Enter a valid secondary Kenyan mobile number or leave it blank.' : '');
    if (normalizedPrimary && normalizedSecondary && normalizedPrimary === normalizedSecondary) {
      setFieldError(secondary, 'Primary and secondary phone numbers must be different.');
    }
    if (!formNode.checkValidity()) return showFirstFormError(formNode);
    return true;
  }
  function validateCreateFields(formNode) {
    if (state.locationOptionsLoading) {
      notify('Wait for the location choices to finish loading.', true);
      return false;
    }
    const whitespaceFields = ['client_name', 'complaint_description', ...(state.hbIntake ? [] : ['village'])];
    whitespaceFields.forEach(name => {
      const input = formNode.elements[name];
      setFieldError(input, String(input?.value || '').trim() ? '' : `${name.replace(/_/g, ' ')} is required.`);
    });
    const constituency = formNode.elements.sub_county;
    const validConstituency = (state.hbIntake && !constituency.value) || !constituency.disabled && [...constituency.options].some(
      option => option.value && option.value === constituency.value,
    );
    setFieldError(constituency, validConstituency ? '' : 'Choose a constituency available for the selected county and branch.');
    return validateRequiredForm(formNode);
  }
  function normalizeCustomerNameInput(input) {
    if (!input) return;
    input.value = window.MiniAppUtils.displayName(input.value);
  }
  function setLocationCaptureState(kind, buttonLabel, detail) {
    const button = $('captureLocationBtn'); const status = $('captureState');
    button.disabled = kind === 'capturing';
    button.classList.toggle('location-capturing', kind === 'capturing');
    button.classList.toggle('location-success', kind === 'success');
    button.classList.toggle('location-error', kind === 'error');
    const label = button.querySelector('span'); if (label) label.textContent = buttonLabel;
    status.classList.toggle('location-coordinate', kind === 'success');
    status.classList.toggle('location-error-text', kind === 'error');
    status.textContent = detail;
  }
  function resetLocationCapture() {
    setCreationLocation(null,'');
    setLocationCaptureState('idle', 'Use Current Location', '');
  }
  let creationMap=null, creationMarker=null, creationMapGeneration=0;
  function setCreationLocation(location,source) {
    const lat=Number(location?.latitude),lng=Number(location?.longitude);
    const valid=location&&location.latitude!==''&&location.longitude!==''&&Number.isFinite(lat)&&Number.isFinite(lng)&&Math.abs(lat)<=90&&Math.abs(lng)<=180;
    state.latitude=valid?String(location.latitude):'';state.longitude=valid?String(location.longitude):'';state.locationSource=valid?source:'';
    const generation=++creationMapGeneration,container=$('createLocationMap');if(!container)return;
    container.hidden=!valid;
    if(!valid){creationMap?.remove();creationMap=null;creationMarker=null;return;}
    const link=$('createLocationLink');link.href='https://www.google.com/maps/search/?api=1&query='+encodeURIComponent(lat+','+lng);
    $('captureState').textContent=source==='master_data'?'Location from Master Data':'Location captured on this device';
    $('createLocationMapStatus').textContent='';$('createLocationRetry').hidden=true;
    void window.MiniAppAssetLoader.loadLeaflet().then(L=>{
      if(generation!==creationMapGeneration)return;
      if(!creationMap){
        creationMap=L.map($('createLocationCanvas'),{scrollWheelZoom:false}).setView([lat,lng],17);
        const config=JSON.parse($('complaintMapConfig').textContent||'{}');
        L.tileLayer(config?.tile_url||'https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,referrerPolicy:'strict-origin-when-cross-origin',attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'+(config?.tile_url?.includes('cartocdn.com')?' &copy; CARTO':'')}).on('tileerror',()=>{$('createLocationMapStatus').textContent='Map tiles unavailable. You can still open the map pin.';$('createLocationRetry').hidden=false;}).addTo(creationMap);
        creationMarker=L.marker([lat,lng],{icon:L.divIcon({className:'complaint-map-pin',html:'<svg width="28" height="36" viewBox="0 0 32 40" aria-hidden="true"><path d="M16 39S1 23 1 16a15 15 0 0 1 30 0c0 7-15 23-15 23Z" fill="#15803d" stroke="white" stroke-width="2"/><circle cx="16" cy="16" r="5" fill="white"/></svg>',iconSize:[28,36],iconAnchor:[14,36]})}).addTo(creationMap);
      }else{creationMap.setView([lat,lng],17);creationMarker.setLatLng([lat,lng]);}
      requestAnimationFrame(()=>creationMap?.invalidateSize());
    }).catch(()=>{if(generation===creationMapGeneration){$('createLocationMapStatus').textContent='Map unavailable. You can still open the map pin.';$('createLocationRetry').hidden=false;}});
  }
  $('createLocationRecenter')?.addEventListener('click',()=>creationMap?.setView([Number(state.latitude),Number(state.longitude)],17));
  $('createLocationRetry')?.addEventListener('click',()=>{creationMap?.remove();creationMap=null;setCreationLocation({latitude:state.latitude,longitude:state.longitude},state.locationSource);});
  function captureLocation() {
    if (!navigator.geolocation) {
      setLocationCaptureState('error', 'Location Unavailable', 'This device cannot provide a GPS location.');
      notify('Location is unavailable on this device.', true); return;
    }
    setLocationCaptureState('capturing', 'Capturing Location…', 'Waiting for an accurate GPS position…');
    navigator.geolocation.getCurrentPosition(position => {
      setCreationLocation({latitude:position.coords.latitude.toFixed(6),longitude:position.coords.longitude.toFixed(6)},'device');
      customerForm.dispatchEvent(new Event('input',{bubbles:true}));
      setLocationCaptureState('success', 'Location Captured', `GPS: ${state.latitude}, ${state.longitude}`);
      utils.haptic?.('success');
    }, () => {
      setLocationCaptureState('error', 'Try Location Again', 'Location was not captured. Check location permission and try again.');
      notify('Location permission was not available.', true);
    }, { enableHighAccuracy: true, timeout: 12000 });
  }

  function updateEvidenceHints() {
    const limits = state.evidenceLimits;
    const text = `Up to ${limits.max_files} files · ${limits.max_file_size_mb} MB each · ${limits.max_total_upload_mb} MB total`;
    ['create', 'resolve', 'comment', 'reopen'].forEach(target => { $(`${target}EvidenceHint`).textContent = text; });
  }
  function acceptedEvidence(file) {
    const name = String(file.name || '').toLowerCase();
    return ['image/jpeg', 'image/png', 'image/webp', 'application/pdf'].includes(file.type)
      || name.endsWith('.jpg') || name.endsWith('.jpeg') || name.endsWith('.png') || name.endsWith('.webp') || name.endsWith('.pdf');
  }
  function addFiles(target, files) {
    let added = false;
    for (const file of Array.from(files || [])) {
      const queued = state.evidence[target];
      const total = queued.reduce((sum, item) => sum + item.file.size, 0);
      if (!acceptedEvidence(file)) { notify(`${file.name || 'That file'} is not a supported evidence type.`, true); continue; }
      if (file.size > state.evidenceLimits.max_file_size_mb * 1024 * 1024) { notify(`${file.name} exceeds the ${state.evidenceLimits.max_file_size_mb} MB file limit.`, true); continue; }
      if (queued.length >= state.evidenceLimits.max_files) { notify(`You can attach up to ${state.evidenceLimits.max_files} files.`, true); continue; }
      if (total + file.size > state.evidenceLimits.max_total_upload_mb * 1024 * 1024) { notify(`These files would exceed the ${state.evidenceLimits.max_total_upload_mb} MB total limit.`, true); continue; }
      queued.push({ id: requestId('evidence-file'), file, preview: URL.createObjectURL(file) });
      added = true;
    }
    renderSelectedEvidence(target);
    if (added) utils.setCloseProtection?.(`complaint-${target}-evidence`, true);
    return added;
  }
  function removeEvidence(target, id) {
    const index = state.evidence[target].findIndex(item => item.id === id);
    if (index < 0) return;
    const [removed] = state.evidence[target].splice(index, 1);
    if (removed.preview) URL.revokeObjectURL(removed.preview);
    renderSelectedEvidence(target);
    if (!state.evidence[target].length) utils.setCloseProtection?.(`complaint-${target}-evidence`, false);
  }
  function clearEvidence(target) {
    state.evidence[target].forEach(item => { if (item.preview) URL.revokeObjectURL(item.preview); });
    state.evidence[target] = []; renderSelectedEvidence(target);
    utils.setCloseProtection?.(`complaint-${target}-evidence`, false);
  }
  function renderSelectedEvidence(target) {
    const list = $(`${target}SelectedEvidence`); list.replaceChildren();
    state.evidence[target].forEach(item => {
      const row = document.createElement('li');
      if (item.file.type.startsWith('image/')) { const image = document.createElement('img'); image.src = item.preview; image.alt = ''; row.appendChild(image); }
      else row.appendChild(textNode('span', item.file.name.split('.').pop()?.toUpperCase() || 'FILE', 'file-icon'));
      row.appendChild(textNode('span', item.file.name, 'file-name'));
      const view = buttonWithIcon('View', 'eye', 'view-file');
      view.addEventListener('click', () => openSelectedEvidence(target, item.id, view)); row.appendChild(view);
      const remove = buttonWithIcon('Remove', 'trash-2', 'remove-file');
      remove.addEventListener('click', () => removeEvidence(target, item.id)); row.appendChild(remove); list.appendChild(row);
    });
  }
  async function openSelectedEvidence(target, itemId, button) {
    const item = state.evidence[target].find(entry => entry.id === itemId);
    if (!item) return;
    state.mediaViewerMode = 'selected'; state.mediaViewerTarget = target; state.mediaViewerItemId = item.id;
    const viewer = window.SecureMediaViewer; showMediaViewer(button);
    updateMediaViewerControls(item);
    if (!viewer) {
      $('mediaViewerContent').replaceChildren(textNode('p', 'The secure evidence viewer is unavailable. Refresh and retry.', 'media-viewer-error'));
      return;
    }
    const sequence = ++state.mediaViewerRequestSequence;
    try {
      if (item.file.type === 'application/pdf' || /\.pdf$/i.test(item.file.name)) {
        const data = new FormData(); data.set('group_id', state.groupId); data.set('file', item.file, item.file.name);
        const blob = await viewer.fetchAuthorizedBlob('/api/complaints/evidence/local-preview/', {
          method:'POST', headers:mediaHeaders(), body:data, signal:state.mediaViewerAbort.signal,
        });
        if (sequence !== state.mediaViewerRequestSequence) return;
        state.mediaViewerObjectUrl = viewer.renderBlob($('mediaViewerContent'), blob, {
          name:item.file.name, onNext:()=>navigateMediaViewer(1), onPrevious:()=>navigateMediaViewer(-1),
        });
      } else {
        state.mediaViewerObjectUrl = viewer.renderBlob($('mediaViewerContent'), item.file, { mimeType:item.file.type, name:item.file.name, gestures:false });
        activateMediaViewerGestures();
      }
    } catch (error) {
      if (sequence === state.mediaViewerRequestSequence && error.name !== 'AbortError') {
        $('mediaViewerContent').replaceChildren(textNode('p', error.message || 'The PDF could not be previewed. Close and retry.', 'media-viewer-error'));
      }
    }
  }

  let cameraSession = 0;
  function stopCamera() {
    ++cameraSession;
    state.cameraStream?.getTracks?.().forEach(track => track.stop());
    state.cameraStream = null;
    if ($('cameraVideo')) $('cameraVideo').srcObject = null;
  }
  function closeCamera(options) {
    stopCamera(); $('cameraOverlay').hidden = true; document.body.classList.remove('camera-open');
    const focusTarget = options?.focusTarget || (state.cameraTarget ? document.querySelector(`[data-camera-target="${state.cameraTarget}"]`) : null);
    state.cameraTarget = ''; state.cameraReplaceId = ''; if (options?.restoreFocus !== false) focusTarget?.focus?.();
  }
  function updateCameraCaptureState() {
    const count = Math.max(0, (state.evidence[state.cameraTarget]?.length || 0) - state.cameraSessionStartCount);
    $('cameraCaptureState').textContent = state.cameraReplaceId
      ? 'The original stays selected until the replacement is captured.'
      : (count ? `${count} photo${count === 1 ? '' : 's'} added this session` : 'No photos added yet');
  }
  async function openCamera(target, options) {
    if (!navigator.mediaDevices?.getUserMedia) return notify('Camera unavailable. Use Upload Files.', true);
    if (!options?.replaceId && state.evidence[target].length >= state.evidenceLimits.max_files) return notify(`You can attach up to ${state.evidenceLimits.max_files} files. Delete one before taking another photo.`, true);
    state.cameraTarget = target; state.cameraReplaceId = options?.replaceId || '';
    state.cameraSessionStartCount = state.evidence[target].length;
    $('cameraTitle').textContent = state.cameraReplaceId ? 'Retake Photo' : 'Take Photos';
    $('cameraHelp').textContent = state.cameraReplaceId
      ? 'Your current photo stays until you take a replacement.'
      : 'Take photos, then tap Done. Files upload when you submit.';
    $('cameraCaptureBtn').textContent = state.cameraReplaceId ? 'Retake Photo' : 'Take Photo';
    updateCameraCaptureState(); $('cameraOverlay').hidden = false; document.body.classList.add('camera-open');
    const session = ++cameraSession;
    window.Telegram?.WebApp?.expand?.();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: 'environment' } }, audio: false });
      if (session !== cameraSession) { stream.getTracks().forEach(track => track.stop()); return; }
      state.cameraStream = stream;
      $('cameraVideo').srcObject = stream; await $('cameraVideo').play(); $('cameraCaptureBtn').focus();
    } catch (_) { if (session !== cameraSession) return; closeCamera({ restoreFocus: true }); notify('Camera access was unavailable. Allow permission or use Upload Files.', true); }
  }
  async function captureCameraPhoto() {
    const video = $('cameraVideo'); const button = $('cameraCaptureBtn');
    if (!video.videoWidth || !video.videoHeight) return notify('The camera is still starting. Try again.', true);
    button.disabled = true;
    const canvas = $('cameraCanvas'); const maximum = 2000;
    const scale = Math.min(1, maximum / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale)); canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    canvas.getContext('2d')?.drawImage(video, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', .88));
    button.disabled = false;
    if (!blob) return notify('The photo could not be captured. Try again.', true);
    const target = state.cameraTarget; const replaceId = state.cameraReplaceId;
    const file = new File([blob], `complaint-evidence-${Date.now()}.jpg`, { type: 'image/jpeg' });
    if (replaceId) {
      const items = state.evidence[target]; const index = items.findIndex(item => item.id === replaceId);
      if (index < 0) { closeCamera({ restoreFocus: false }); return notify('That photo is no longer selected.', true); }
      const oldItem = items[index];
      const totalBytes = items.reduce((sum, item) => sum + item.file.size, 0) - oldItem.file.size + file.size;
      if (file.size > state.evidenceLimits.max_file_size_mb * 1024 * 1024 || totalBytes > state.evidenceLimits.max_total_upload_mb * 1024 * 1024) {
        return notify('The replacement photo exceeds the configured attachment limits.', true);
      }
      if (oldItem.preview) URL.revokeObjectURL(oldItem.preview);
      const replacement = { id: requestId('evidence-file'), file, preview: URL.createObjectURL(file) };
      items.splice(index, 1, replacement); renderSelectedEvidence(target);
      closeCamera({ restoreFocus: false }); openSelectedEvidence(target, replacement.id, null);
      notify('Photo retaken. Review it or retake it again.', false, 'light');
      return;
    }
    if (addFiles(target, [file])) {
      updateCameraCaptureState();
      notify('Photo added. Take another photo or tap Done.', false, 'light');
    }
  }

  function navigateMediaViewer(offset) {
    const entries = mediaViewerEntries();
    const index = entries.findIndex(entry => state.mediaViewerMode === 'selected'
      ? entry.id === state.mediaViewerItemId
      : entry.preview_url === state.mediaViewerItemId);
    const target = entries[index + offset];
    if (!target) return false;
    if (state.mediaViewerMode === 'selected') openSelectedEvidence(state.mediaViewerTarget, target.id, null);
    else openPersistedEvidence(target, null);
    return true;
  }
  function deleteSelectedMediaFromViewer() {
    if (state.mediaViewerMode !== 'selected') return;
    const target = state.mediaViewerTarget; const entries = mediaViewerEntries();
    const index = entries.findIndex(item => item.id === state.mediaViewerItemId);
    if (index < 0) return;
    removeEvidence(target, state.mediaViewerItemId);
    const remaining = state.evidence[target];
    if (!remaining.length) { closeMediaViewer(); notify('Attachment deleted.'); return; }
    openSelectedEvidence(target, remaining[Math.min(index, remaining.length - 1)].id, null);
    notify('Attachment deleted.');
  }
  function retakeSelectedMediaFromViewer() {
    if (state.mediaViewerMode !== 'selected') return;
    const target = state.mediaViewerTarget; const itemId = state.mediaViewerItemId;
    const item = state.evidence[target]?.find(entry => entry.id === itemId);
    if (!item || !String(item.file.type || '').startsWith('image/')) return;
    closeMediaViewer(); openCamera(target, { replaceId: itemId });
  }

  function hideSuggestion({ clearToken = true } = {}) {
    state.suggestedCategory = null;
    if (clearToken) state.categoryInferenceToken = '';
    $('categorySuggestion').hidden = true;
    $('categorySuggestion').classList.remove('checking', 'ambiguous');
  }
  function applyCategorySuggestion(result) {
    const chip = $('categorySuggestion');
    state.categoryInferenceToken = String(result?.inference_token || '');
    state.suggestedCategory = result?.suggestion || null;
    chip.disabled = true;
    chip.className = 'category-suggestion';
    if (result?.mode === 'shadow' || result?.mode === 'off') {
      chip.hidden = true;
      return;
    }
    if (result?.state === 'ambiguous') {
      const labels = (result.candidates || []).map(item => item.label).filter(Boolean).slice(0, 2);
      chip.hidden = false;
      chip.classList.add('ambiguous');
      chip.textContent = labels.length ? `Possible: ${labels.join(' / ')} — choose one` : 'More than one type may apply — choose one';
      return;
    }
    if (result?.suggestion) {
      chip.hidden = false;
      chip.disabled = false;
      chip.textContent = result.suggestion.label;
      return;
    }
    chip.hidden = result?.state !== 'unavailable';
    chip.textContent = 'Suggestion unavailable. Choose a type.';
  }
  async function requestCategorySuggestion(description) {
    const sequence = ++state.suggestionSequence;
    const chip = $('categorySuggestion'); chip.hidden = false; chip.disabled = true; chip.className = 'category-suggestion checking'; chip.textContent = 'Checking category...';
    if (Date.now() < state.suggestionUnavailableUntil) {
      applyCategorySuggestion({ state: 'unavailable', mode: 'suggest' });
      return;
    }
    const cacheKey = description.toLocaleLowerCase();
    try {
      let result = state.categorySuggestionCache.get(cacheKey);
      if (!result) {
        const response = await json('categories/suggest/', { description });
        result = response.data || {};
        if (result.state === 'unavailable') state.suggestionUnavailableUntil = Date.now() + 30000;
        else state.categorySuggestionCache.set(cacheKey, result);
      }
      if (sequence !== state.suggestionSequence) return;
      applyCategorySuggestion(result);
    } catch (_) {
      state.suggestionUnavailableUntil = Date.now() + 30000;
      if (sequence === state.suggestionSequence) applyCategorySuggestion({ state: 'unavailable', mode: 'suggest' });
    }
  }
  function scheduleCategorySuggestion(event) {
    clearTimeout(state.suggestionTimer); const description = event.target.value.trim();
    state.categoryInferenceToken = '';
    if (description.length < 20) { hideSuggestion(); return; }
    // Wait for a meaningful pause in typing so slow mobile input does not
    // start several provider calls for successive partial descriptions.
    state.suggestionTimer = setTimeout(() => requestCategorySuggestion(description), 1500);
  }
  function updateCategoryGuidance() {
    const label = $('createCaseForm').elements.complaint_category.value.trim();
    const hint = $('categoryGuidance');
    hint.textContent = state.categoryDescriptions.get(label) || '';
    hint.hidden = !hint.textContent;
  }

  function renderMetrics(metrics) {
    const data = metrics.overview;
    if (!data) return;
    document.querySelector('.overview-tabs').hidden = false;
    const c = data.counts;
    const rate = c.eligible ? Number(((c.met || 0) * 100 / c.eligible).toFixed(1)) + '%' : '\u2014';
    const cards = [
      ['all', data.basis === 'resolved' ? 'Total' : 'Reported', c.all || 0, 'Selected complaints'],
      ['active', 'Active', c.active || 0, 'Awaiting action or verification'],
      ['closed', 'Closed', c.closed || 0, 'Finally closed'],
      ['overdue', 'Overdue', c.overdue || 0, 'Active past the overall deadline, including verification'],
      ['action', 'Action Time', window.ComplaintReportCharts.hours(data.times.action?.[0]),
        'Median time with the receiving team, excluding verification'],
      ['eligible', 'On Time', rate, 'Action within the original target'],
    ];
    const node = $('globalMetrics'); node.replaceChildren();
    cards.forEach(([key,label,value,help]) => {
      const card = document.createElement('button');
      card.type = 'button'; card.className = 'metric-card metric-' + key;
      card.title = help; card.setAttribute('aria-label', label + ' ' + value + '. ' + help);
      card.append(textNode('strong', value), textNode('span', label));
      if (key === 'eligible') card.append(textNode('small', (c.met || 0) + ' of ' + (c.eligible || 0)));
      if (key === 'action') card.append(textNode('small', (data.times.action?.[1] || 0) + ' cases'));
      card.onclick = () => selectComplaintChart({metric:'overview', metric_value:key, date_basis:data.basis}, label);
      node.appendChild(card);
    });
  }
  function refreshComplaintTheme() {
    syncComplaintGridTheme();
    if (state.globalOverview) renderReportCharts(state.globalOverview);
    state.reportGridApi?.refreshCells?.({ force: true });
  }
  function formatChartPeriodDate(value, granularity) {
    return window.MiniAppReportControls.formatChartDate(value);
  }
  function setChartState(_name, message) { window.ComplaintReportCharts?.state(message); }
  function selectComplaintChart(filters, label) {
    state.reportDrill = { filters, label };
    saveComplaintReportState();
    const chip = $('complaintChartSelection'); chip.hidden = false; chip.textContent = label + ' ×';
    state.globalPage = 1;
    loadGlobalCases(currentTableFilters(), {reveal: true});
  }
  function syncComplaintGridTheme() {
    const dark = document.documentElement.dataset.miniappColorScheme === 'dark';
    $('complaintReportGrid').classList.toggle('ag-theme-quartz-dark', dark);
    $('complaintReportGrid').classList.toggle('ag-theme-quartz', !dark);
  }
  function currentTableFilters() {
    const base = currentReportFilters();
    const selected = Object.assign({}, base, state.reportDrill?.filters || {}, {reporting_team: base.reporting_team});
    // A monthly chart bucket must not expand a narrower custom date range.
    if (base.date_from && (!selected.date_from || selected.date_from < base.date_from)) selected.date_from = base.date_from;
    if (base.date_to && (!selected.date_to || selected.date_to > base.date_to)) selected.date_to = base.date_to;
    return selected;
  }
  function resetReportDrill() {
    state.reportDrill = null; $('complaintChartSelection').hidden = true;
  }
  function clearComplaintChartSelection() {
    resetReportDrill();
    saveComplaintReportState();
    state.globalPage = 1; loadGlobalCases(currentTableFilters());
  }
  function renderReportCharts(summary) {
    window.ComplaintReportCharts.render(summary, {
      hb: $('globalFilters').elements.reporting_team.value === 'HB', categoryType: state.categoryChartType, onSelect: selectComplaintChart, onCase: openGlobalCase,
      formatPeriod: formatChartPeriodDate,
      onStateChange: saveComplaintReportState,
    });
    syncComplaintChartDisplay();
    saveComplaintReportState();
  }
  function complaintChartSlides() {
    const hb = $('globalFilters').elements.reporting_team.value === 'HB';
    return Array.from($('complaintReportCharts').querySelectorAll('[data-complaint-chart-slide]')).filter(slide => {
      slide.hidden = slide.dataset.panel !== state.reportPanel || (hb && slide.dataset.complaintChart === 'branch');
      return !slide.hidden;
    });
  }
  function syncComplaintChartDisplay() {
    document.querySelectorAll('[data-overview-tab]').forEach(button => {
      const active = button.dataset.overviewTab === state.reportPanel;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    });
    const slides = complaintChartSlides();
    state.reportChartSlide = Math.max(0, Math.min(state.reportChartSlide, slides.length - 1));
    const carousel = state.reportChartDisplay === 'carousel';
    $('complaintReportCharts').classList.toggle('carousel', carousel);
    $('complaintReportCharts').classList.toggle('list', !carousel);
    slides.forEach((slide, index) => {
      slide.classList.toggle('carousel-inactive', carousel && index !== state.reportChartSlide);
      slide.setAttribute('aria-hidden', String(carousel && index !== state.reportChartSlide));
    });
    document.querySelectorAll('[data-complaint-chart-display]').forEach(button => {
      const active = button.dataset.complaintChartDisplay === state.reportChartDisplay;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    });
    $('complaintChartPagination').hidden = !carousel;
    $('complaintChartPosition').textContent = `${state.reportChartSlide + 1} of ${slides.length}`;
    $('complaintChartPrevious').disabled = state.reportChartSlide === 0;
    $('complaintChartNext').disabled = state.reportChartSlide >= slides.length - 1;
    window.requestAnimationFrame(() => {
      window.ComplaintReportCharts?.resize();
    });
  }
  function setComplaintChartDisplay(display) {
    state.reportChartDisplay = display === 'list' ? 'list' : 'carousel';
    try { localStorage.setItem('complaint-report-chart-display', state.reportChartDisplay); } catch (error) {}
    syncComplaintChartDisplay(); utils.haptic?.('light');
  }
  function moveComplaintChart(direction) {
    if (state.reportChartDisplay !== 'carousel') return;
    const next = Math.max(0, Math.min(complaintChartSlides().length - 1, state.reportChartSlide + direction));
    if (next === state.reportChartSlide) return;
    state.reportChartSlide = next; syncComplaintChartDisplay(); saveComplaintReportState(); utils.haptic?.('light');
  }
  function preserveSelectOptions(select, items, placeholder) {
    const selected = select.value;
    select.replaceChildren(new Option(placeholder,''));
    items.forEach(item=>select.add(new Option(item.label,item.value||item.label)));
    if (Array.from(select.options).some(option => option.value === selected)) select.value = selected;
  }
  function populateGlobalFilters(summary) {
    const formNode = $('globalFilters');
    preserveSelectOptions(formNode.elements.county, [{label:'Not Recorded',value:'__missing__'},...(summary.filter_options?.counties||[]).filter(row=>row.label!=='Not provided')], 'All Counties');
    preserveSelectOptions(formNode.elements.branch, summary.filter_options?.branches || [], 'Any Branch');
    preserveSelectOptions(formNode.elements.category, summary.filter_options?.categories || [], 'Any Category');
  }
  function showChartLoading() { setChartState('category', 'Loading complaint types...'); setChartState('time', 'Loading complaint history...'); }
  async function loadGlobalOverview(filters) {
    const sequence = ++state.reportSummarySequence; showChartLoading();
    state.summaryAbort?.abort();
    const controller = new AbortController(); state.summaryAbort = controller;
    try {
      const summary = await getJson('reports/summary/', Object.assign({}, filters, { overview: 1, granularity: state.reportGranularity }), {signal:controller.signal});
      if (sequence !== state.reportSummarySequence) return null;
      state.globalOverview = summary; renderMetrics(summary); populateGlobalFilters(summary); renderReportCharts(summary);
      state.globalLoaded = true; return summary;
    } catch (error) {
      if (sequence === state.reportSummarySequence) {
        setChartState('category', error.message); setChartState('time', error.message); presentError(error, refreshReport);
      }
      return null;
    } finally {
      if (state.summaryAbort === controller) state.summaryAbort = null;
    }
  }
  function updateReportDateControls(){updatePeriodControls($('globalFilters'));$('globalFilters').querySelectorAll('input[type="date"]').forEach(input=>input._syncDisplay?.());}
  function snapshotComplaintReportFilters() {
    return Array.from($('globalFilters').elements).filter(input => input.name).map(input => [input.name, input.type==='checkbox'?input.checked:input.value]);
  }
  function closeComplaintReportFilters({ applied = false, restoreFocus = true } = {}) {
    if (!state.reportFilterSheetOpen) return;
    if (!applied && state.reportFilterSnapshot) {
      state.reportFilterSnapshot.forEach(([name, value]) => { const input=$('globalFilters').elements[name];if(input.type==='checkbox')input.checked=value;else input.value=value; });
      updateReportDateControls();
    }
    state.reportFilterSheetOpen = false;
    state.reportFilterSnapshot = null;
    $('complaintReportFilterOverlay').hidden = true;
    $('complaintReportFilterOverlay').setAttribute('aria-hidden', 'true');
    document.body.classList.remove('complaint-filter-open');
    if (restoreFocus) state.reportFilterReturnFocus?.focus?.();
    state.reportFilterReturnFocus = null;
  }
  function openComplaintReportFilters() {
    if (state.reportFilterSheetOpen) return;
    if (state.reportSearchTimer) {
      clearTimeout(state.reportSearchTimer);
      state.reportSearchTimer = null;
      refreshReport();
    }
    state.reportFilterSheetOpen = true;
    state.reportFilterSnapshot = snapshotComplaintReportFilters();
    state.reportFilterReturnFocus = document.activeElement;
    $('complaintReportFilterOverlay').hidden = false;
    $('complaintReportFilterOverlay').setAttribute('aria-hidden', 'false');
    document.body.classList.add('complaint-filter-open');
    $('complaintReportFilterSheet').focus();
    utils.haptic?.('light');
  }
  function syncComplaintFilterSummary(filters) {
    const formNode = $('globalFilters');
    const active = ['status', 'branch', 'county', 'category'].filter(name => formNode.elements[name].value);
    if (formNode.elements.date_mode.value !== 'all') active.push('date');
    const badge = $('complaintActiveFilterCount');
    badge.textContent = String(active.length); badge.hidden = !active.length;
    const labels = [formNode.elements.status, formNode.elements.branch, formNode.elements.county, formNode.elements.category]
      .filter(input => input.value).map(input => input.selectedOptions[0]?.textContent || input.value);
    $('complaintFilterSummary').textContent = labels.length ? labels.join(' · ') : 'All complaints';
    $('reportPeriodLabel').textContent = reportPeriodText(filters);
  }
  function updatePeriodControls(form) {
    const mode=form.elements.date_mode.value;
    form.querySelectorAll('[data-period]').forEach(node=>{node.hidden=!node.dataset.period.split(' ').includes(mode);});
    const now=Object.fromEntries(new Intl.DateTimeFormat('en-GB',{timeZone:'Africa/Nairobi',year:'numeric',month:'2-digit'}).formatToParts(new Date()).map(part=>[part.type,part.value]));
    if(!form.elements.report_year.value)form.elements.report_year.value=now.year;
    if(!form.elements.report_month.value)form.elements.report_month.value=now.year+'-'+now.month;
    if(!form.elements.report_quarter.value)form.elements.report_quarter.value=String(Math.ceil(Number(now.month)/3));
  }
  function periodPayload(form) {
    const mode=form.elements.date_mode.value, year=form.elements.report_year.value;
    if(mode==='all')return {date_from:'',date_to:''};
    if(mode==='month'){const [date_from,date_to]=monthBoundaries(form.elements.report_month.value);return {date_from,date_to};}
    if(['quarter','year'].includes(mode)){
      if(!/^\d{4}$/.test(year)||Number(year)<1900||Number(year)>9998)throw new Error('Enter a year from 1900 to 9998.');
      const month=mode==='year'?1:(Number(form.elements.report_quarter.value)-1)*3+1, span=mode==='year'?12:3;
      return {date_from:`${year}-${String(month).padStart(2,'0')}-01`,date_to:new Date(Date.UTC(Number(year),month-1+span,0)).toISOString().slice(0,10)};
    }
    const date_from=form.elements.date_from.value,date_to=mode==='day'?date_from:form.elements.date_to.value;
    if(!date_from&&!date_to)throw new Error('Choose a date or date range.');
    if(date_from&&date_to&&date_from>date_to)throw new Error('End date must not be before start date.');
    return {date_from,date_to};
  }
  function bindFilterDates(form) {
    form.querySelectorAll('input[type="date"]').forEach(native=>{
      const wrap=document.createElement('div');wrap.className='complaint-correction-date';
      const display=document.createElement('input');display.type='text';display.placeholder='dd/mm/yyyy';display.inputMode='numeric';display.setAttribute('aria-label',native.closest('label').textContent.trim());
      const calendar=textNode('button','');calendar.type='button';calendar.className='icon-button';calendar.setAttribute('aria-label','Choose '+display.getAttribute('aria-label').toLowerCase());calendar.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/></svg>';
      native.before(wrap);wrap.append(display,calendar,native);native.className='correction-native-picker';native.tabIndex=-1;native.setAttribute('aria-hidden','true');
      const sync=()=>{display.value=formatReportDate(native.value);display.setCustomValidity('');};native.addEventListener('change',sync);native._syncDisplay=sync;
      display.oninput=()=>{const m=/^(\d{2})\/(\d{2})\/(\d{4})$/.exec(display.value),value=m?`${m[3]}-${m[2]}-${m[1]}`:'';const probe=new Date(value+'T12:00:00Z');const valid=!display.value||m&&Number.isFinite(probe.valueOf())&&probe.toISOString().slice(0,10)===value;display.setCustomValidity(valid?'':'Use dd/mm/yyyy.');native.value=valid?value:'';};
      calendar.onclick=()=>{try{native.showPicker();}catch{display.focus();}};
    });
    form.addEventListener('change',event=>{if(event.target.name==='date_mode')updatePeriodControls(form);});
  }
  function monthBoundaries(value) {
    const match = /^(\d{4})-(\d{2})$/.exec(value || '');
    if (!match) throw new Error('Select the month you want to report on.');
    const year = Number(match[1]); const month = Number(match[2]);
    const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
    return [`${value}-01`, `${value}-${String(lastDay).padStart(2, '0')}`];
  }
  function globalFilterPayload() {
    const formNode = $('globalFilters'); const values = {};
    for (const name of ['search', 'status', 'branch', 'county', 'category', 'date_basis']) if (formNode.elements[name].value) values[name] = formNode.elements[name].value;
    const mode = formNode.elements.date_mode.value;
    values.date_mode = mode;
    values.historical_scope = formNode.elements.include_historical.checked ? 'include' : 'exclude';
    values.reporting_team = formNode.elements.reporting_team.value;
    document.querySelectorAll('[data-reporting-team]').forEach(button => {
      const selected = button.dataset.reportingTeam === values.reporting_team;
      button.classList.toggle('active', selected); button.setAttribute('aria-pressed', String(selected));
    });
    Object.assign(values,periodPayload(formNode));
    return values;
  }
  function reportPeriodText(filters) {
    const formNode = $('globalFilters'); const mode = formNode.elements.date_mode.value;
    const basis = filters.date_basis === 'resolved' ? 'Closed' : 'Reported';
    if(mode==='year')return `${basis} ? ${formNode.elements.report_year.value}`;
    if(mode==='day')return `${basis} ? ${formatReportDate(filters.date_from)}`;
    if (mode === 'quarter') return `${basis} · Q${formNode.elements.report_quarter.value} ${formNode.elements.report_year.value}`;
    if (mode === 'month' && formNode.elements.report_month.value) {
      const [year, month] = formNode.elements.report_month.value.split('-').map(Number);
      return `${basis} · ${new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(Date.UTC(year, month - 1, 1)))}`;
    }
    if (mode === 'custom') {
      const format = value => value ? formatReportDate(value) : '';
      const basis = filters.date_basis === 'resolved' ? 'Closed' : 'Reported';
      if (filters.date_from && filters.date_to) return `${basis} ${format(filters.date_from)} – ${format(filters.date_to)}`;
      return filters.date_from ? `${basis} from ${format(filters.date_from)}` : `${basis} through ${format(filters.date_to)}`;
    }
    return `All ${basis.toLowerCase()} dates`;
  }
  function currentReportFilters() {
    const filters = globalFilterPayload(); syncComplaintFilterSummary(filters); return filters;
  }
  let reportAssetsLoading = null;
  async function ensureReportAssets() {
    const assets = window.COMPLAINT_REPORT_ASSETS;
    if (!assets && window.agGrid && window.Chart) return;
    if (!reportAssetsLoading) {
      const loader = window.MiniAppAssetLoader;
      if (!loader || !assets) throw new Error('Report controls could not load. Refresh and retry.');
      reportAssetsLoading = Promise.all([
        ...(assets.gridStyles || []).map(url => loader.loadStyle(url)),
        loader.loadScript(assets.gridScript, 'agGrid'),
        loader.loadScript(assets.chartScript, 'Chart'),
      ]).catch(error => { reportAssetsLoading = null; throw error; });
    }
    await reportAssetsLoading;
  }
  async function refreshReport(options) {
    let filters; try { filters = currentReportFilters(); } catch (error) { notify(error.message, true); return; }
    const sequence = ++state.reportRefreshSequence;
    if (!window.agGrid || !window.Chart) {
      $('globalResultCount').textContent = 'Loading report controls...'; showChartLoading();
    }
    try { await ensureReportAssets(); }
    catch (error) {
      if (sequence === state.reportRefreshSequence) {
        $('globalResultCount').textContent = 'Report controls could not be loaded.';
        presentError(error, () => refreshReport(options));
      }
      return;
    }
    if (sequence !== state.reportRefreshSequence) return;
    const settings = Object.assign({ summary: true, table: true }, options || {}); const requests = [];
    if (settings.summary) requests.push(loadGlobalOverview(filters));
    if (settings.table) requests.push(loadGlobalCases(currentTableFilters()));
    await Promise.all(requests);
  }
  function formatReportDate(value) {
    if (!value) return '';
    const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (match) return `${match[3]}/${match[2]}/${match[1]}`;
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return value;
    return [String(parsed.getDate()).padStart(2, '0'), String(parsed.getMonth()+1).padStart(2, '0'), parsed.getFullYear()].join('/');
  }
  function formatReportUppercase(value) {
    return typeof value === 'string' ? value.toUpperCase() : value;
  }
  function reportStatusRenderer(params) {
    const label = displayStatus(params.value);
    const statusKey = String(label).trim().toLowerCase().replace(/[^a-z0-9]+/g, '-');
    return textNode('span', label, `report-status ${statusKey}`);
  }
  function reportGpsRenderer(params) {
    if (!params.value) return '';
    const link = textNode('a', 'Open Map', 'report-gps');
    link.href = params.value; link.target = '_blank'; link.rel = 'noopener noreferrer';
    return link;
  }
  function bindReportGridZoom() {
    if (state.reportGridZoom || !window.MiniAppAgGridZoom) return;
    state.reportGridZoom = window.MiniAppAgGridZoom.bind({
      container: $('complaintGridZoom'),
      gridElement: $('complaintReportGrid'),
      outButton: $('complaintGridZoomOut'),
      resetButton: $('complaintGridZoomReset'),
      inButton: $('complaintGridZoomIn'),
      storageKey: 'complaint-report-grid-zoom',
      apiProvider: () => state.reportGridApi,
      defaults: { fontSize: 11, gridSize: 4, rowHeight: 34, headerHeight: 36, cellPadding: 4, smallFontSize: 10 },
    });
  }
  function initializeReportGrid() {
    if (state.reportGridApi || !window.agGrid) return;
    syncComplaintGridTheme();
    const touchManagedColumns = window.matchMedia('(max-width: 700px), (pointer: coarse)').matches;
    window.agGrid.ModuleRegistry.registerModules([window.agGrid.AllCommunityModule]);
    state.reportGridApi = window.agGrid.createGrid($('complaintReportGrid'), {
      theme: 'legacy', rowData: [], animateRows: false, suppressMultiSort: true,
      suppressMovableColumns: true, suppressColumnMoveAnimation: true,
      suppressCellFocus: false, ensureDomOrder: true, overlayNoRowsTemplate: 'No complaints match these filters.',
      tooltipShowDelay: 350, tooltipShowMode: 'whenTruncated',
      defaultColDef: { minWidth:48, tooltipValueGetter:p => p.valueFormatted ?? p.value, sortable: true, resizable: !touchManagedColumns, suppressHeaderMenuButton: true, unSortIcon: true },
      columnDefs: [
        { headerName: '#', colId: 'row_number', width: 52, minWidth: 52, maxWidth: 52, sortable: false, resizable: false, pinned: 'left', valueGetter: p => ((state.globalPage - 1) * state.globalPageSize) + p.node.rowIndex + 1 },
        { headerName: 'Complaint ID', field: 'complaint_id', width: 125, sortable: false, cellRenderer: p => { const link=textNode('button',formatReportUppercase(p.value),'report-case-link');link.type='button';link.setAttribute('aria-label',`Open complaint ${p.value}`);link.onclick=()=>openGlobalCase(p.data.record_id);return link;} },
        { headerName: 'Date Reported', field: 'date_reported', width: 130, valueFormatter: p => formatReportDate(p.value) },
        { headerName: 'Status', field: 'status', width: 170, cellRenderer: reportStatusRenderer },
        { headerName: 'Customer Name', field: 'customer_name', width: 190, sortable: false, valueFormatter: p => formatReportUppercase(p.value) },
        { headerName: 'Customer National ID', field: 'customer_id', width: 155, sortable: false },
        { headerName: 'Primary Phone Number', field: 'phone_number', width: 165, sortable: false },
        { headerName: 'Secondary Phone No', field: 'secondary_phone_number', width: 155, sortable: false },
        { headerName: 'County', field: 'county', width: 135, sortable: false, valueFormatter: p => formatReportUppercase(p.value) },
        { headerName: 'Constituency', field: 'constituency', width: 155, sortable: false, valueFormatter: p => formatReportUppercase(p.value) },
        { headerName: 'Village', field: 'village', width: 145, sortable: false, valueFormatter: p => formatReportUppercase(p.value) },
        { headerName: 'Branch', field: 'branch_region', width: 145, valueFormatter: p => formatReportUppercase(p.value) },
        {headerName:'Addressed To',field:'addressed_to_label',width:140,sortable:false},
        { headerName: 'Reported By', field: 'reported_by', width: 165, sortable: false, valueFormatter: p => formatReportUppercase(p.value) },
        { headerName: 'Complaint Type', field: 'complaint_category', width: 180, sortable: false, valueFormatter: p => formatReportUppercase(p.value) },
        { headerName: 'Complaint Description', field: 'complaint_description', width: 280, sortable: false },
        { headerName: 'GPS Link', field: 'gps_link', width: 105, sortable: false, cellRenderer: reportGpsRenderer },
        { headerName: 'Resolution Details', field: 'resolution_details', width: 260, sortable: false },
        { headerName: 'Resolution Comments', field: 'resolution_comments', width: 300, sortable: false },
        { headerName: 'JBL Comments', field: 'jbl_verification_comments', width: 300, sortable: false },
        { headerName: 'Date Closed', field: 'date_resolved', width: 130, valueFormatter: p => formatReportDate(p.value) },
        { headerName: 'Days Open', field: 'days_open', width: 105, type: 'numericColumn' },
        { headerName: 'Resolution time', field: 'resolution_hours', width: 130, sortable: false, valueFormatter: p => window.ComplaintReportCharts.hours(p.value) },
        { headerName: 'First response', colId: 'hb_response_hours', field: 'first_response_hours', width: 125, sortable: false, valueFormatter: p => window.ComplaintReportCharts.hours(p.value) },
        { headerName: 'Data origin / timing', field: 'timing_note', width: 185, sortable: false, tooltipField: 'timing_note', valueFormatter: p => p.data?.historical ? ([p.data.resolution_hours,p.data.first_response_hours].some(value=>value!=null) ? 'Historical · Estimate' : 'Historical · No timing') : p.data?.target_basis==='current_target_estimate' ? 'App · Estimate' : 'App workflow' },
        { headerName: 'Resolution History', field: 'resolution_history_count', width: 145, sortable: false, valueFormatter: p => p.value ? `${p.value} ${p.value === 1 ? 'entry' : 'entries'}` : 'No history' },
      ],
      onSortChanged: event => {
        if (state.reportGridLoading) return;
        const selected = event.api.getColumnState().find(column => column.sort);
        const allowed = { date_reported: 'date_reported', status: 'status', branch_region: 'branch_region', days_open: 'days_open', date_resolved: 'date_resolved' };
        state.globalSort = selected && allowed[selected.colId]
          ? `${selected.sort === 'desc' ? '-' : ''}${allowed[selected.colId]}` : '-date_reported';
        state.globalPage = 1; refreshReport({ summary: false });
      },
    });
    bindReportGridCopy();
    window.MiniAppTableLayouts?.attach('report', state.reportGridApi, $('complaintReportGrid'), {compactFrozen:true});
    state.reportGridZoom?.refresh();
  }
  async function loadGlobalCases(filters, {reveal = false} = {}) {
    const sequence = ++state.reportTableSequence;
    state.reportTableAbortController?.abort();
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    state.reportTableAbortController = controller;
    let requestTimedOut = false;
    const reportRequestId = requestId('complaint-report');
    let timeout;
    const timeoutPromise = new Promise((resolve, reject) => {
      timeout = setTimeout(() => {
        requestTimedOut = true; controller?.abort();
        reject(new Error('The complaints table request timed out.'));
      }, 20000);
    });
    initializeReportGrid();
    state.reportGridLoading = true; state.reportGridApi?.showLoadingOverlay();
    try {
      const response = await Promise.race([getJson('reports/data/', Object.assign({}, filters, {overview:1,
        page: state.globalPage, page_size: state.globalPageSize, sort: state.globalSort,
      }), { signal: controller?.signal, requestId: reportRequestId }), timeoutPromise]);
      if (sequence !== state.reportTableSequence) return;
      state.globalPage = response.page; state.globalPages = Math.max(1, Math.ceil(response.count / response.page_size));
      $('globalResultCount').textContent = `${response.count} complaint${response.count === 1 ? '' : 's'} found`;
      const rows = response.results || [];
      state.reportGridApi?.setGridOption('rowData', rows);
      if (rows.length) state.reportGridApi?.hideOverlay();
      else state.reportGridApi?.showNoRowsOverlay();
      $('globalPagination').hidden = state.globalPages <= 1;
      $('globalPageLabel').textContent = `Page ${state.globalPage} of ${state.globalPages}`;
      $('globalPreviousBtn').disabled = state.globalPage <= 1; $('globalNextBtn').disabled = state.globalPage >= state.globalPages;
      if (reveal) {
        const table = $('complaintReportGrid');
        table.setAttribute('tabindex', '-1');
        table.focus({preventScroll: true});
        table.scrollIntoView({block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
      }
    } catch (error) {
      if (sequence === state.reportTableSequence) {
        state.reportGridApi?.hideOverlay(); state.reportGridApi?.showNoRowsOverlay();
        const displayed = requestTimedOut && utils.clientRequestError
          ? utils.clientRequestError('timeout', { headers: { 'X-Request-ID': reportRequestId } }) : error;
        presentError(displayed, () => refreshReport({ summary: false }));
      }
    } finally {
      clearTimeout(timeout);
      if (sequence === state.reportTableSequence) {
        state.reportGridLoading = false;
        if (state.reportTableAbortController === controller) state.reportTableAbortController = null;
      }
    }
  }
  async function openGlobalWorkspace() {
    if (!can('complaint.reports.view')) return notify('Management report access is not assigned to your account.', true);
    state.returnWorkspace = 'queue'; setView('globalView');
    await refreshReport();
  }
  async function refreshGlobal() { await refreshReport(); }

  async function prepareExport(mode) {
    if ($('exportResultsBtn').disabled) return;
    try {
      const scope = await window.MiniAppReportControls.chooseExcelExport({ trigger: $('exportResultsBtn') });
      if (!scope) return;
      $('downloadResult').hidden = true;
      state.exportFilters = scope === 'filtered' ? currentTableFilters() : null;
      await confirmExport();
    } catch (error) { presentError(error, openGlobalWorkspace); }
  }
  function cancelExport() { document.querySelector('.miniapp-excel-dialog[open]')?.close(); }
  function releaseExportDownload() {
    if (state.exportObjectUrl) URL.revokeObjectURL(state.exportObjectUrl);
    state.exportObjectUrl = ''; state.exportDownloadUrl = '';
    state.exportFilename = ''; state.exportFile = null;
  }
  function startExportDownload() {
    if (!state.exportObjectUrl || !state.exportFilename) return false;
    const link = document.createElement('a');
    link.href = state.exportObjectUrl; link.download = state.exportFilename;
    document.body.appendChild(link); link.click(); link.remove();
    return true;
  }
  function isMobileExportClient() {
    const platform = String(telegram?.platform || '').toLowerCase();
    return ['android', 'ios'].includes(platform) || /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || '');
  }
  function telegramNativeDownloadAvailable() {
    return isMobileExportClient() && typeof telegram?.downloadFile === 'function';
  }
  function showExportDownload(filename, nativeAvailable) {
    $('downloadFilename').textContent = filename;
    $('downloadResultTitle').textContent = nativeAvailable ? 'Excel file ready' : 'Download started';
    const message = $('downloadResultMessage'); const filenameNode = $('downloadFilename');
    message.replaceChildren(filenameNode, document.createTextNode(nativeAvailable
      ? ' is ready. Save it to your device, then open it with Excel or Google Sheets.'
      : ' was sent to your device. Check Downloads or your browser’s download list.'));
    $('openExportBtn').hidden = !nativeAvailable;
    $('downloadResult').hidden = false;
  }
  async function openExportNatively(options) {
    const settings = options || {};
    if (!state.exportDownloadUrl || !state.exportFilename) {
      if (!settings.quiet) notify('That download link is no longer available. Create a new complaints download.', true);
      return false;
    }
    if (telegramNativeDownloadAvailable()) {
      const accepted = await new Promise(resolve => {
        try {
          telegram.downloadFile({ url: state.exportDownloadUrl, file_name: state.exportFilename }, value => resolve(value !== false));
        } catch (_) { resolve(false); }
      });
      if (!settings.quiet) notify(accepted ? 'Download started. Check your phone downloads.' : 'Download cancelled.', !accepted);
      return accepted;
    }
    try {
      if (typeof telegram?.openLink === 'function') telegram.openLink(state.exportDownloadUrl);
      else window.open(state.exportDownloadUrl, '_blank', 'noopener,noreferrer');
      if (!settings.quiet) notify('The download opened in your phone browser.');
      return true;
    } catch (_) {
      if (!settings.quiet) notify('The phone could not open the download. Try again or update Telegram.', true);
      return false;
    }
  }
  async function confirmExport(exportScope = 'report') {
    const button = $('exportResultsBtn'); setActionLoading(button, true, 'Downloading');
    try {
      const exportPayload = Object.assign({}, state.exportFilters || {}, {
        confirm_all: !state.exportFilters, confirm_results: !!state.exportFilters, historical_scope:currentReportFilters().historical_scope,
        reporting_team: currentReportFilters().reporting_team,
        export_scope: 'report',
        client_request_id: requestId('complaint-export'),
      });
      if (isMobileExportClient()) {
        const result = await json('global/export/', {
          ...exportPayload, delivery: 'signed_url',
        });
        releaseExportDownload();
        state.exportDownloadUrl = result.download_url;
        state.exportFilename = String(result.filename || '').trim() || 'complaints.xlsx';
        showExportDownload(state.exportFilename, true);
        const opened = await openExportNatively({ quiet: true });
        notify(opened
          ? 'Download started. Check your phone downloads.'
          : 'Excel file ready. Tap Open Excel File to download it.');
        return;
      }
      const result = await apiClient.postBlob('global/export/', { group_id: state.groupId, ...exportPayload }, state.initData, utils);
      releaseExportDownload();
      state.exportObjectUrl = URL.createObjectURL(result.blob);
      state.exportFilename = String(result.filename || '').trim() || 'complaints.xlsx';
      state.exportFile = typeof File === 'function' ? new File([result.blob], state.exportFilename, {
        type: result.blob.type || 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      }) : null;
      showExportDownload(state.exportFilename, false);
      startExportDownload(); notify(`Download started. Check Downloads for ${state.exportFilename}.`);
    } catch (error) { presentError(error, () => confirmExport(exportScope)); }
    finally { setActionLoading(button, false); }
  }
  function downloadAgain() {
    if (state.exportDownloadUrl) return openExportNatively();
    if (!startExportDownload()) return notify('That download is no longer available. Create a new complaints download.', true);
    notify(`Download started again. Check Downloads for ${state.exportFilename}.`);
  }
  function returnPrevious() {
    if (window.MiniAppRecovery?.closeTop()) return;
    if (window.MiniAppReportEmailExport?.closeActive()) return;
    if (!$('settingsView').hidden) { closeComplaintSettings(); return; }
    if (state.reportFilterSheetOpen) { closeComplaintReportFilters(); return; }
    if (!$('mediaViewerOverlay').hidden) { closeMediaViewer(); return; }
    if (!$('cameraOverlay').hidden) { closeCamera(); return; }
    if (document.querySelector('.miniapp-excel-dialog[open]')) { cancelExport(); return; }
    if (!$('createView').hidden) resetVoiceField('complaint_description');
    if (!$('detailView').hidden) {
      resetVoiceField('complaint_resolution_note'); resetVoiceField('complaint_reopen_reason');
      resetVoiceField('complaint_resolution_comment');
    }
    if (!$('globalView').hidden) { setView('queueView'); loadCases(); return; }
    if (state.returnWorkspace === 'global') { setView('globalView'); refreshReport(); }
    else { setView('queueView'); loadCases(); }
  }

  document.querySelectorAll('[data-status]').forEach(button => button.addEventListener('click', () => {
    state.status = button.dataset.status; state.page = 1;
    document.querySelectorAll('[data-status]').forEach(item => item.classList.toggle('active', item === button)); loadCases();
  }));
  $('caseSearch').addEventListener('input', event => { state.query = event.target.value; state.page = 1; clearTimeout(state.debounce); state.debounce = setTimeout(loadCases, state.query ? 250 : 0); });
  $('openComplaintQueueFilters').addEventListener('click', openQueueFilters);
  $('closeComplaintQueueFilters').addEventListener('click', closeQueueFilters);
  $('complaintQueueFilterOverlay').addEventListener('click', event=>{if(event.target===event.currentTarget)closeQueueFilters();});
  $('complaintQueueFilters').addEventListener('submit', event=>{
    event.preventDefault(); try {state.queueFilters={...Object.fromEntries(new FormData(event.currentTarget)),...periodPayload(event.currentTarget)};}catch(error){notify(error.message,true);return;}
    state.page=1; closeQueueFilters(); loadCases();
  });
  $('resetComplaintQueueFilters').addEventListener('click', ()=>{
    state.queueFilters={branch:'',category:'',county:'',order:'oldest',date_mode:'all'}; state.page=1; closeQueueFilters(); loadCases();
  });
  $('complaintQueueFilterSheet').addEventListener('keydown', event=>{
    if(event.key==='Escape'){event.preventDefault();closeQueueFilters();return;}
    if(event.key!=='Tab')return;
    const nodes=[...event.currentTarget.querySelectorAll('button:not(:disabled), select:not(:disabled), input:not(:disabled)')];
    const first=nodes[0],last=nodes.at(-1);
    if(event.shiftKey&&(document.activeElement===first||document.activeElement===event.currentTarget)){event.preventDefault();last.focus();}
    else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}
  });
  $('queuePreviousBtn').addEventListener('click', () => { if (state.page > 1) { state.page -= 1; loadCases(); } });
  $('queueNextBtn').addEventListener('click', () => { if (state.page < state.pages) { state.page += 1; loadCases(); } });
  $('globalPreviousBtn').addEventListener('click', () => { if (state.globalPage > 1) { state.globalPage -= 1; refreshReport({ summary: false }); } });
  $('globalNextBtn').addEventListener('click', () => { if (state.globalPage < state.globalPages) { state.globalPage += 1; refreshReport({ summary: false }); } });
  $('queueWorkspaceBtn').addEventListener('click', () => { setView('queueView'); loadCases(); });
  $('globalWorkspaceBtn').addEventListener('click', openGlobalWorkspace);
  $('reportBackBtn').addEventListener('click', () => { setView('queueView'); loadCases(); });
  $('openComplaintReportFilters').addEventListener('click', openComplaintReportFilters);
  $('closeComplaintReportFilters').addEventListener('click', () => closeComplaintReportFilters());
  $('complaintReportFilterOverlay').addEventListener('click', event => { if (event.target === event.currentTarget) closeComplaintReportFilters(); });
  $('complaintReportFilterSheet').addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); closeComplaintReportFilters(); return; }
    if (event.key !== 'Tab') return;
    const focusable = Array.from($('complaintReportFilterSheet').querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled)'));
    const first = focusable[0]; const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  $('globalFilters').addEventListener('submit', event => {
    event.preventDefault();
    try { globalFilterPayload(); } catch (error) {
      notify(error.message, true);
      const formNode = $('globalFilters');
      (formNode.elements.date_mode.value === 'month' ? formNode.elements.report_month : formNode.elements.date_mode.value === 'quarter' ? formNode.elements.report_year : formNode.elements.date_from).focus();
      return;
    }
    clearTimeout(state.reportSearchTimer); state.reportSearchTimer = null; state.globalPage = 1;
    resetReportDrill();
    saveComplaintReportState();
    closeComplaintReportFilters({ applied: true }); refreshReport();
  });
  $('clearGlobalFiltersBtn').addEventListener('click', () => {
    const search = $('globalSearch').value;
    const team=$('globalFilters').elements.reporting_team.value;
    $('globalFilters').reset();$('globalFilters').elements.reporting_team.value=team;
    $('globalSearch').value = search;
    updateReportDateControls();
    $('globalFilters').elements.status.focus();
  });
  $('globalFilters').addEventListener('change', event => { if (event.target.name === 'date_mode') updateReportDateControls(); });
  $('globalSearch').addEventListener('input', event => {
    clearTimeout(state.reportSearchTimer);
    state.globalPage = 1;
    state.reportSearchTimer = setTimeout(() => {
      state.reportSearchTimer = null;
      refreshReport();
    }, event.target.value ? 250 : 0);
  });
  document.querySelectorAll('[data-complaint-chart-display]').forEach(button => button.addEventListener('click', () => setComplaintChartDisplay(button.dataset.complaintChartDisplay)));
  const panelSlides = {};
  document.querySelectorAll('[data-overview-tab]').forEach(button => button.addEventListener('click', () => {
    panelSlides[state.reportPanel] = state.reportChartSlide;
    state.reportPanel = button.dataset.overviewTab;
    state.reportChartSlide = panelSlides[state.reportPanel] || 0;
    syncComplaintChartDisplay();
    saveComplaintReportState();
  }));
  $('complaintChartPrevious').addEventListener('click', () => moveComplaintChart(-1));
  $('complaintChartNext').addEventListener('click', () => moveComplaintChart(1));
  $('complaintReportCharts').addEventListener('keydown', event => {
    if (event.target.closest('button, input, select, textarea, a')) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault(); moveComplaintChart(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  $('complaintReportCharts').addEventListener('touchstart', event => {
    state.reportChartTouchStart = null;
    if (state.reportChartDisplay !== 'carousel' || event.touches.length !== 1) return;
    state.reportChartTouchStart = { x: event.touches[0].clientX, y: event.touches[0].clientY };
  }, { passive: true });
  $('complaintReportCharts').addEventListener('touchend', event => {
    if (!state.reportChartTouchStart || !event.changedTouches.length) return;
    const deltaX = event.changedTouches[0].clientX - state.reportChartTouchStart.x;
    const deltaY = event.changedTouches[0].clientY - state.reportChartTouchStart.y;
    state.reportChartTouchStart = null;
    if (Math.abs(deltaX) >= 45 && Math.abs(deltaX) > Math.abs(deltaY) * 1.2) moveComplaintChart(deltaX < 0 ? 1 : -1);
  }, { passive: true });
  $('complaintReportCharts').addEventListener('touchcancel', () => { state.reportChartTouchStart = null; }, { passive: true });
  document.querySelectorAll('[data-category-chart]').forEach(button => button.addEventListener('click', () => {
    state.categoryChartType = button.dataset.categoryChart;
    window.ComplaintReportCharts.categoryType(state.categoryChartType);
    document.querySelectorAll('[data-category-chart]').forEach(option => {
      const active = option === button; option.classList.toggle('active', active); option.setAttribute('aria-pressed', String(active));
    });
    if (state.globalOverview) renderReportCharts(state.globalOverview);
  }));
  // One report time grouping, available on every time-series slide. Copies
  // stay synchronized so swiping never silently changes the population.
  ['resolution', 'response'].forEach(key => {
    const head = document.querySelector(`[data-complaint-chart="${key}"] .report-chart-head`);
    if (!head) return;
    const label = $('reportGranularity').parentElement.cloneNode(true);
    label.querySelector('select').removeAttribute('id');
    head.appendChild(label);
  });
  document.querySelectorAll('.chart-granularity select').forEach(control => control.addEventListener('change', event => {
    state.reportGranularity = event.target.value;
    document.querySelectorAll('.chart-granularity select').forEach(select => { select.value = state.reportGranularity; });
    refreshReport({ table: false }); utils.haptic?.('light');
  }));
  $('exportAllBtn').addEventListener('click', () => prepareExport('all'));
  document.querySelectorAll('[data-reporting-team]').forEach(button => button.addEventListener('click', () => {
    resetReportDrill();
    $('globalFilters').elements.reporting_team.value = button.dataset.reportingTeam;
    state.globalPage = 1; saveComplaintReportState(); void refreshReport();
  }));
  $('exportResultsBtn').addEventListener('click', () => prepareExport('results'));
  window.MiniAppReportEmailExport?.attach($('emailResultsBtn'), () => ({
    workflow:'complaint_cases', preset:'complaints', title:'Complaints overview', filters:currentTableFilters(), telegram,
    post:payload => json('reports/email/', payload), notify:(message,tone) => notify(message,tone !== 'ok'),
  }));
  $('complaintChartSelection').addEventListener('click', clearComplaintChartSelection);
  $('openExportBtn').addEventListener('click', () => openExportNatively());
  $('downloadAgainBtn').addEventListener('click', downloadAgain);
  $('newCaseBtn').addEventListener('click', () => { resetVoiceField('complaint_description'); state.returnWorkspace = 'queue'; setView('createView'); void creationDraft?.load(); });
  document.querySelectorAll('[data-back]').forEach(button => button.addEventListener('click', returnPrevious));
  let settingsReturnView='queueView';
  function closeComplaintSettings() {
    setView(settingsReturnView); if(location.pathname!=='blank')try{history.replaceState(null,'','/complaints/'+location.search);}catch{}
    $('complaintSettingsBtn').focus();
  }
  const settingsTabs = Array.from(document.querySelectorAll('.complaint-settings-nav button'));
  function selectSettingsTab(tab) {
    const target = tab.getAttribute('aria-controls');
    for (const button of settingsTabs) {
      button.setAttribute('aria-pressed', String(button === tab));
      $(button.getAttribute('aria-controls')).hidden = button !== tab;
    }
    window.scrollTo(0,0);
    if (target === 'complaintTableLayouts') {
      const host = $(target);
      window.MiniAppTableLayouts?.mount(host, {
        load: async () => (await json('bootstrap/')).data,
        save: async payload => (await json('settings/personal/', payload)).data,
      });
      const editor = host.querySelector('details');
      if (editor) editor.open = true;
    }
    if (target === 'complaintRecovery') window.MiniAppRecovery?.mount($('complaintRecovery'), {
      prefix:'/api/complaints/',load:page=>json('settings/recovery/',{page}),
      request:(endpoint,payload)=>json(endpoint.slice('/api/complaints/'.length),payload),
      notify:(message,kind)=>notify(message,kind==='error','light'),
    });
    if(target === 'complaintReportEmailSettings')window.MiniAppReportEmailSettings?.mount($('complaintReportEmailSettings'),payload=>json('settings/reports/',payload), {autoLoad:true});
  }
  for (const button of settingsTabs) button.onclick = () => selectSettingsTab(button);
  function openComplaintSettings(push=true) {
    if(push)settingsReturnView=['queueView','globalView','createView','detailView'].find(id=>!$(id).hidden)||'queueView';
    $('complaintLegacySettingsLink').hidden=$('complaintLegacyImportBtn').hidden;
    setView('settingsView');
    selectSettingsTab(settingsTabs.find(b=>!b.hidden && b.getAttribute('aria-pressed')==='true') || settingsTabs.find(b=>!b.hidden));
    if(push)try{history.pushState(null,'','/complaints/settings/'+location.search);}catch{}
    $('complaintSettingsTitle').focus();
  }
  $('complaintSettingsBtn')?.addEventListener('click',()=>openComplaintSettings());
  window.addEventListener('popstate',()=>{if(location.pathname==='/complaints/settings/')openComplaintSettings(false);else if(!$('settingsView').hidden)setView(settingsReturnView);});
  $('complaintLegacyImportBtn')?.addEventListener('click', () => {
    closeComplaintSettings();
    if (document.getElementById('complaint-legacy-frame')) return;
    const frame = document.createElement('iframe');
    frame.id = 'complaint-legacy-frame'; frame.title = 'Complaints legacy import';
    frame.src = '/complaints/legacy-import/?group_id=' + encodeURIComponent(state.groupId);
    document.body.append(frame); frame.focus();
  });
  $('complaintSettingsClose')?.addEventListener('click', closeComplaintSettings);
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!$('settingsView').hidden&&!document.querySelector('.recovery-dialog[open]')){event.preventDefault();closeComplaintSettings();}});
  $('refreshBtn').addEventListener('click', () => {
    if(!$('settingsView').hidden){openComplaintSettings(false);return;}
    if (!$('queueView').hidden) { state.page = 1; loadCases(); }
    else if (!$('globalView').hidden) refreshGlobal();
    else if (state.currentCase?.global_read) openGlobalCase(state.currentCase.id);
    else if (state.currentCase) openCase(state.currentCase.case_id);
  });
  $('captureLocationBtn').addEventListener('click', captureLocation);
  document.querySelectorAll('[data-files-target]').forEach(button => button.addEventListener('click', () => $(`${button.dataset.filesTarget}EvidenceInput`).click()));
  document.querySelectorAll('[data-camera-target]').forEach(button => button.addEventListener('click', () => openCamera(button.dataset.cameraTarget)));
  ['create', 'resolve', 'comment', 'reopen'].forEach(target => $(`${target}EvidenceInput`).addEventListener('change', event => { if(addFiles(target, event.target.files))utils.haptic?.('light'); event.target.value = ''; }));
  $('cameraCloseBtn').addEventListener('click', () => closeCamera()); $('cameraCancelBtn').addEventListener('click', () => closeCamera()); $('cameraCaptureBtn').addEventListener('click', captureCameraPhoto);
  $('cameraOverlay').addEventListener('click', event => { if (event.target === event.currentTarget) closeCamera(); });
  $('mediaViewerClose').addEventListener('click', closeMediaViewer);
  $('mediaViewerPrevious').addEventListener('click', () => navigateMediaViewer(-1));
  $('mediaViewerNext').addEventListener('click', () => navigateMediaViewer(1));
  $('mediaViewerDelete').addEventListener('click', deleteSelectedMediaFromViewer);
  $('mediaViewerRetake').addEventListener('click', retakeSelectedMediaFromViewer);
  $('mediaViewerOverlay').addEventListener('click', event => { if (event.target === event.currentTarget) closeMediaViewer(); });
  $('createCaseForm').elements.complaint_description.addEventListener('input', scheduleCategorySuggestion);
  $('createCaseForm').elements.complaint_category.addEventListener('input', updateCategoryGuidance);
  $('createCaseForm').elements.complaint_category.addEventListener('change', updateCategoryGuidance);
  customerForm.elements.routing_branch.addEventListener('change', refreshOwner);
  customerForm.elements.branch_region.addEventListener('change', refreshOwner);
  $('createCaseForm').elements.branch_region.addEventListener('change', () => refreshLocationOptions().catch(error => presentError(error, refreshLocationOptions)));
  $('createCaseForm').elements.county.addEventListener('change', () => refreshLocationOptions().catch(error => presentError(error, refreshLocationOptions)));
  $('createCaseForm').elements.client_name.addEventListener('blur', event => normalizeCustomerNameInput(event.currentTarget));
  document.querySelectorAll('#createCaseForm input, #createCaseForm textarea, #createCaseForm select, #completeDetailsForm input, #completeDetailsForm select, #resolveForm textarea, #commentForm textarea, #reopenForm textarea').forEach(input => input.addEventListener('input', () => {
    input.setCustomValidity(''); input.setAttribute('aria-invalid', 'false');
  }));
  $('categorySuggestion').addEventListener('click', () => {
    if (!state.suggestedCategory) return;
    $('createCaseForm').elements.complaint_category.value = state.suggestedCategory.label;
    $('createCaseForm').elements.complaint_category.dispatchEvent(new Event('change', {bubbles:true}));
    $('categorySuggestion').textContent = `${state.suggestedCategory.label} selected`;
    $('categorySuggestion').disabled = true;
  });
  $('createCaseForm').addEventListener('submit', submitCreate);
  $('completeDetailsForm').addEventListener('submit', submitCompleteDetails);
  $('resolveForm').addEventListener('submit', event => submitTransition(event, 'resolve'));
  $('commentForm').addEventListener('submit', event => submitTransition(event, 'comments'));
  $('commentTab').addEventListener('click', () => { if (!state.submitting) selectHbAction(state.hbAction === 'comment' ? 'default' : 'comment'); });
  $('reopenTab').addEventListener('click', () => { if (!state.submitting) selectHbAction(state.hbAction === 'reopen' ? 'default' : 'reopen'); });
  $('resolveTab').addEventListener('click', () => { if (!state.submitting) selectHbAction('resolve'); });
  $('returnPanel').querySelector('summary').addEventListener('click', event => {
    if (state.submitting || voiceRecorder?.state === 'recording') {
      event.preventDefault();
      if (!state.submitting) notify('Finish your recording before switching actions.');
    }
  });
  $('returnPanel').addEventListener('toggle', () => {
    if ($('returnPanel').open) selectHbAction('return');
    else if (state.hbAction === 'return') selectHbAction('default');
  });
  $('reopenForm').addEventListener('submit', event => submitTransition(event, 'reopen'));
  $('copyConflictDraftBtn').addEventListener('click', copyConflictDraft);
  $('errorBannerDismiss').addEventListener('click', clearPresentedError);
  $('errorBannerRetry').addEventListener('click', () => {
    const retry = state.errorRetry;
    clearPresentedError();
    if (retry) Promise.resolve().then(retry).catch(error => presentError(error, retry));
  });
  $('errorBannerCloseApp').addEventListener('click', () => telegram?.close?.());
  $('reviewConflictBtn').addEventListener('click', () => state.currentCase.global_read ? openGlobalCase(state.currentCase.id) : openCase(state.currentCase.case_id));
  $('createCaseForm').addEventListener('input', () => utils.setCloseProtection?.('complaint-create-draft', true));
  $('createCaseForm').addEventListener('change', () => utils.setCloseProtection?.('complaint-create-draft', true));
  ['completeDetailsForm', 'resolveForm', 'commentForm', 'reopenForm'].forEach(id => $(id).addEventListener('input', () => utils.setCloseProtection?.('complaint-transition-draft', true)));
  document.addEventListener('click', event => {
    const button = event.target.closest?.('button');
    const confirmsAction = button?.type === 'submit' || ['cameraCaptureBtn','captureLocationBtn'].includes(button?.id);
    if (button && !button.disabled && !confirmsAction) utils.haptic?.('light');
  }, { capture: true });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      closeCamera({ restoreFocus: false });
      const widget = document.querySelector('.voice-input.recording');
      if (widget) stopVoiceRecording(widget, true);
    }
  });
  window.addEventListener('pagehide', () => { discardPendingVoice(); closeCamera({ restoreFocus: false }); closeMediaViewer(); releaseExportDownload(); });
  window.addEventListener('beforeunload', () => { releaseVoiceStream(); stopCamera(); window.SecureMediaViewer?.revoke(state.mediaViewerObjectUrl); releaseExportDownload(); });
  telegram?.onEvent?.('deactivated', () => { discardPendingVoice(); closeCamera({ restoreFocus: false }); });
  telegram?.BackButton?.onClick(returnPrevious);
  bindFilterDates($('globalFilters'));bindFilterDates($('complaintQueueFilters'));
  updateReportDateControls();
  bindCollapsingHeader();
  const mainAction = utils.bindMainAction?.({telegram, resolve:() => {
    if ([...document.querySelectorAll('[role="dialog"]')].some(node => !node.hidden && node.getClientRects().length)
        || !$('cameraOverlay').hidden || !$('mediaViewerOverlay').hidden) return null;
    if (!$('detailView').hidden) {
      if (!$('conflictPanel').hidden || $('complaint-correction').open) return null;
      if (!$('verifyPanel').hidden && $('commentForm').hidden)
        return $('returnPanel').open ? $('returnFix') : $('verifyFix');
    }
    return [...document.querySelectorAll('#createCaseForm button[type="submit"], #commentForm button[type="submit"], #completeDetailsForm button[type="submit"], #resolveForm button[type="submit"], #reopenForm button[type="submit"]')]
      .find(button => button.getClientRects().length && !button.closest('[hidden]')) || null;
  }});
  $('complaint-correction').addEventListener('toggle', () => mainAction?.sync());
  bindReportGridZoom();
  utils.bindMiniAppTheme?.(telegram, refreshComplaintTheme);
  bootstrap();
}());
