(function () {
  'use strict';

  let deps = null;
  let mapInstance = null;
  let mapMarker = null;
  let currentMapLocation = null;
  let activeMediaObjectUrl = '';
  let clientMediaGallery = [];
  let clientMediaIndex = -1;
  let mediaPreviewController = null;
  let mediaReturnFocus = null;
  let activeJblSelectionPreviewId = '';
  let jblPreviewSequence = 0;
  let jblServerDraft = null;
  let jblServerDraftFarmerId = '';
  let jblDraftInputVersion = 0;
  let jblLocationRefresh = null;
  let pendingJblDraftConflict = null;
  let pendingJblWorkflowConflict = null;
  let case360CounterCleanup = null;
  let jblMediaSelections = { CLIENT_ID: [], LAF: [], JBL_VISIT_PHOTO: [] };
  const jblDocumentSlots = {
    CLIENT_ID: ['client_id_front', 'client_id_back'], LAF: ['laf_page_1', 'laf_page_2'],
  };
  const jblDocumentLabels = { CLIENT_ID: ['Front', 'Back'], LAF: ['Page 1', 'Page 2'] };
  let jblCameraSide = null;
  let jblThumbnailQueue = Promise.resolve();
  let jblCameraStream = null;
  let jblCameraStarting = false;
  let jblCameraPreviewReady = false;
  let jblCameraCategory = '';
  let jblCameraRequestId = 0;
  let jblCameraReplaceId = '';
  let workflowServerDraft = null;
  let workflowServerDraftKey = '';
  let workflowDraftInputVersion = 0;
  let voiceRecorder = null;
  let voiceStream = null;
  let voiceChunks = [];
  let voiceStartedAt = 0;
  let voiceStopTimer = null;
  let voiceReleaseTimer = null;
  let discardVoiceOnStop = false;
  let activeVoiceAttempt = null;
  let pendingJblVisitSubmission = null;
  const acceptedVoiceAttempts = {};
  const VOICE_LANGUAGE_KEY = 'portal:voice-language';
  const VOICE_LANGUAGE_ORDER = ['auto', 'en', 'sw'];
  const VOICE_LANGUAGE_LABELS = { auto: 'Auto', en: 'ENG', sw: 'KIS' };

  const MODE_WRITE_CAPABILITIES = {
    jbl_visit: 'portal.jbl_visit.write',
    credit: 'portal.credit.write',
    final_review: 'portal.final_review.write',
  };

  function el(id) { return deps.el(id); }
  function state() { return deps.state; }
  function hasCapability(capability) { return !capability || state().capabilities?.has(capability); }
  function canUpdateMode(mode, capability) {
    if (hasCapability(capability)) return true;
    const gateByMode = { credit: 'credit', final_review: 'final_review' };
    return Boolean(gateByMode[mode] && state().approvalDelegationGates?.includes(gateByMode[mode]));
  }
  function requestId() { return window.crypto?.randomUUID?.() || `portal-${Date.now()}-${Math.random().toString(16).slice(2)}`; }
  function normalizeKenyanMobile(value) {
    if (window.MiniAppUtils?.normalizeKenyanPhone) return window.MiniAppUtils.normalizeKenyanPhone(value);
    let text = String(value || '').trim();
    if (!text || !/^[0-9+\s()\-]+$/.test(text) || (text.match(/\+/g) || []).length > 1 || (text.includes('+') && !text.startsWith('+'))) return '';
    text = text.replace(/[\s()\-]/g, '');
    if (text.startsWith('+')) text = text.slice(1);
    if (text.startsWith('00254')) text = text.slice(2);
    else if (text.startsWith('005')) text = `254${text.slice(3)}`;
    if (/^2540[17]\d{8}$/.test(text)) text = `254${text.slice(4)}`;
    else if (/^0[17]\d{8}$/.test(text)) text = `254${text.slice(1)}`;
    else if (/^[17]\d{8}$/.test(text)) text = `254${text}`;
    return /^254[17]\d{8}$/.test(text) && !text.startsWith('254199') ? text : '';
  }

  function persistedJblSubmission(farmerId) {
    try {
      return JSON.parse(sessionStorage.getItem(`portal:jbl:submission:${farmerId}`) || 'null');
    } catch (_) {
      return null;
    }
  }

  async function reconcilePersistedJblSubmission(farmer) {
    const persisted = persistedJblSubmission(farmer.id);
    if (!persisted?.key) return false;
    try {
      const check = await deps.apiFetch(
        `/jbl-queue/${encodeURIComponent(farmer.id)}/completion-status/?request_id=${encodeURIComponent(persisted.key)}`,
      );
      if (!check.ok || !check.data?.completed) return false;
      if (check.data.visit_logged === false && jblMediaItems().length) {
        savedJblOutcomeSubmission = {key: persisted.key};
        if (check.data.farmer) Object.assign(farmer, check.data.farmer);
        return false;
      }
      pendingJblVisitSubmission = null;
      sessionStorage.removeItem(`portal:jbl:submission:${farmer.id}`);
      await clearJblVisitDraft(farmer);
      closeSheet({ saveDraft: false });
      await Promise.all([deps.reloadCurrentQueue(), deps.loadDashboard()]);
      deps.showToast(check.data.visit_logged === false ? 'This outcome was already saved without a visit.' : 'This visit was already saved.', 'success');
      return true;
    } catch (_) {
      return false;
    }
  }

  function savedVoiceLanguage() {
    try {
      const value = localStorage.getItem(VOICE_LANGUAGE_KEY) || 'auto';
      return VOICE_LANGUAGE_ORDER.includes(value) ? value : 'auto';
    } catch (_error) {
      return 'auto';
    }
  }

  function detectedLanguageLabel(language) {
    const value = String(language || '').trim().toLowerCase();
    if (value === 'en' || value.startsWith('english')) return 'English';
    if (value === 'sw' || value.startsWith('swahili') || value.startsWith('kiswahili')) return 'Kiswahili';
    return value ? humanLabel(value) : '';
  }

  function voiceWidget(fieldName, inputId) {
    if (!state().voiceInput?.enabled || !state().voiceInput?.fields?.includes(fieldName)) return '';
    const language = savedVoiceLanguage();
    return `<div class="voice-input" data-voice-field="${fieldName}" data-input-id="${inputId}" data-language-mode="${language}">
      <button type="button" class="voice-record-button" data-voice-action="record" aria-pressed="false" aria-label="Dictate comment" title="Dictate comment">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 17v5M8 22h8"/></svg><span class="voice-record-label sr-only">Dictate</span><span class="voice-record-visible-label" aria-hidden="true">Voice Input</span>
      </button>
      <button type="button" class="voice-language-button active" data-voice-action="language" data-language-mode-value="${language}" aria-label="Recording language: ${VOICE_LANGUAGE_LABELS[language]}. Tap to change.">${VOICE_LANGUAGE_LABELS[language]}</button>
      <small class="voice-status" aria-live="polite" hidden></small>
      <div class="voice-review" hidden>
        <div><p class="voice-transcript" aria-label="Transcription to review"></p><small class="voice-detected-language"></small></div>
        <div class="voice-review-actions" aria-label="Transcription actions">
          <button type="button" class="voice-action-button" data-voice-action="append" aria-label="Append transcription" title="Append"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg><span class="sr-only">Append</span></button>
          <button type="button" class="voice-action-button" data-voice-action="replace" aria-label="Replace field with transcription" title="Replace"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 7h-9a4 4 0 0 0-4 4v1M4 17h9a4 4 0 0 0 4-4v-1"/><path d="m17 4 3 3-3 3M7 14l-3 3 3 3"/></svg><span class="sr-only">Replace</span></button>
          <button type="button" class="voice-action-button" data-voice-action="retry" aria-label="Transcribe recording again" title="Retry"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/></svg><span class="sr-only">Retry</span></button>
          <button type="button" class="voice-action-button voice-action-cancel" data-voice-action="cancel" aria-label="Cancel transcription" title="Cancel"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg><span class="sr-only">Cancel</span></button>
        </div>
      </div>
    </div>`;
  }

  function voiceMimeType() {
    const candidates = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus'];
    return candidates.find(value => window.MediaRecorder?.isTypeSupported?.(value)) || '';
  }

  function setVoiceStatus(widget, message, stateName = '') {
    const status = widget?.querySelector('.voice-status');
    if (status) { status.textContent = message; status.dataset.state = stateName; status.hidden = !message; }
  }

  function releaseVoiceStream() {
    window.clearTimeout(voiceStopTimer);
    window.clearTimeout(voiceReleaseTimer);
    voiceStopTimer = null;
    voiceReleaseTimer = null;
    voiceStream?.getTracks?.().forEach(track => track.stop());
    voiceStream = null;
    voiceRecorder = null;
  }

  function parkVoiceStream() {
    window.clearTimeout(voiceStopTimer);
    window.clearTimeout(voiceReleaseTimer);
    voiceStopTimer = null;
    voiceRecorder = null;
    voiceStream?.getTracks?.().forEach(track => { track.enabled = false; });
    // Retain the current WebView grant only for quick corrections. The audio
    // track is disabled while parked and fully released after one minute.
    voiceReleaseTimer = window.setTimeout(releaseVoiceStream, 60000);
  }

  async function transcribeVoice(widget, blob, durationMs, retryAttemptId = '') {
    const farmer = state().selectedFarmer;
    if (!farmer) return;
    const key = requestId();
    const formData = new FormData();
    formData.set('client_request_id', key);
    formData.set('field_name', widget.dataset.voiceField);
    formData.set('duration_ms', String(Math.max(1, Math.round(durationMs))));
    formData.set('language_mode', widget.dataset.languageMode || 'auto');
    if (retryAttemptId) formData.set('retry_attempt_id', retryAttemptId);
    if (blob) formData.set('audio', blob, blob.type.includes('mp4') ? 'recording.m4a' : 'recording.webm');
    setVoiceStatus(widget, 'Transcribing...', 'loading');
    const button = widget.querySelector('[data-voice-action="record"]');
    if (button) button.disabled = true;
    try {
      const { ok, data } = await deps.portalApi.postForm(
        `/farmers/${encodeURIComponent(farmer.id)}/voice-transcriptions/`, formData, deps.tg,
        { 'X-CSRFToken': deps.getCookie('csrftoken') || '', 'X-Request-ID': key, 'Idempotency-Key': key },
      );
      if (!ok || !data?.text) throw new Error(data?.error || 'Transcription failed.');
      activeVoiceAttempt = {
        id: data.transcription_id, fieldName: widget.dataset.voiceField,
        inputId: widget.dataset.inputId, transcript: data.text,
        retryAvailable: Boolean(data.retry_available), durationMs,
        requestedLanguage: data.requested_language || widget.dataset.languageMode || 'auto',
        detectedLanguage: data.detected_language || '',
      };
      widget.querySelector('.voice-transcript').textContent = data.text;
      widget.querySelector('.voice-review').hidden = false;
      widget.querySelector('[data-voice-action="retry"]').disabled = !data.retry_available;
      const detected = detectedLanguageLabel(data.detected_language);
      const selected = activeVoiceAttempt.requestedLanguage;
      const detectedNode = widget.querySelector('.voice-detected-language');
      if (detectedNode) detectedNode.textContent = selected === 'auto'
        ? (detected ? `Auto detected: ${detected}` : 'Auto detection used')
        : `Recorded as ${selected === 'sw' ? 'Kiswahili' : 'English'}`;
      setVoiceStatus(widget, '', 'review');
    } catch (error) {
      setVoiceStatus(widget, error.message || 'Transcription is unavailable. Please type the comment.', 'error');
      if (retryAttemptId && activeVoiceAttempt?.id === retryAttemptId) {
        widget.querySelector('.voice-review').hidden = false;
      }
      deps.showToast(error.message || 'Transcription is unavailable. Please type the comment.', 'error');
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function startVoiceRecording(widget) {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      setVoiceStatus(widget, 'Voice recording is unavailable on this phone. Use keyboard dictation or type.', 'error');
      return;
    }
    try {
      window.clearTimeout(voiceReleaseTimer);
      voiceReleaseTimer = null;
      const reusableStream = voiceStream?.getAudioTracks?.().some(track => track.readyState === 'live');
      if (!reusableStream) voiceStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      voiceStream.getTracks().forEach(track => { track.enabled = true; });
      const mimeType = voiceMimeType();
      voiceRecorder = mimeType ? new MediaRecorder(voiceStream, { mimeType }) : new MediaRecorder(voiceStream);
      discardVoiceOnStop = false;
      voiceChunks = [];
      voiceStartedAt = Date.now();
      voiceRecorder.addEventListener('dataavailable', event => { if (event.data?.size) voiceChunks.push(event.data); });
      voiceRecorder.addEventListener('stop', () => {
        const duration = Math.max(1, Date.now() - voiceStartedAt);
        const blob = new Blob(voiceChunks, { type: voiceRecorder?.mimeType || mimeType || 'audio/webm' });
        if (discardVoiceOnStop) {
          discardVoiceOnStop = false;
          releaseVoiceStream();
          return;
        }
        parkVoiceStream();
        transcribeVoice(widget, blob, duration);
      }, { once: true });
      voiceRecorder.start();
      const button = widget.querySelector('[data-voice-action="record"]');
      button?.setAttribute('aria-pressed', 'true');
      widget.querySelector('.voice-record-label').textContent = 'Stop recording';
      button?.setAttribute('aria-label', 'Stop recording');
      button?.setAttribute('title', 'Stop recording');
      widget.classList.add('recording');
      setVoiceStatus(widget, 'Recording... tap Stop when finished.', 'recording');
      voiceStopTimer = window.setTimeout(() => stopVoiceRecording(widget), Number(state().voiceInput.maxSeconds || 30) * 1000);
    } catch (_error) {
      releaseVoiceStream();
      setVoiceStatus(widget, 'Microphone unavailable. Allow Telegram microphone access in phone Settings, then reopen this Mini App.', 'error');
    }
  }

  function stopVoiceRecording(widget) {
    if (voiceRecorder?.state === 'recording') voiceRecorder.stop();
    const button = widget.querySelector('[data-voice-action="record"]');
    button?.setAttribute('aria-pressed', 'false');
    widget.querySelector('.voice-record-label').textContent = 'Dictate';
    button?.setAttribute('aria-label', 'Dictate comment');
    button?.setAttribute('title', 'Dictate comment');
    widget.classList.remove('recording');
  }

  async function cancelVoiceAttempt(attempt = activeVoiceAttempt) {
    if (!attempt?.id) return;
    const id = attempt.id;
    if (activeVoiceAttempt?.id === id) activeVoiceAttempt = null;
    try {
      await deps.apiFetch(`/voice-transcriptions/${encodeURIComponent(id)}/cancel/`, {
        method: 'POST', body: JSON.stringify({ request_id: requestId() }),
      });
    } catch (_error) {}
  }

  function wireVoiceWidget(fieldName) {
    const widget = document.querySelector(`.voice-input[data-voice-field="${fieldName}"]`);
    if (!widget) return;
    widget.addEventListener('click', event => {
      const action = event.target.closest('[data-voice-action]')?.dataset.voiceAction;
      if (!action) return;
      if (action === 'language') {
        const button = event.target.closest('[data-language-mode-value]');
        const current = widget.dataset.languageMode || 'auto';
        const next = VOICE_LANGUAGE_ORDER[(VOICE_LANGUAGE_ORDER.indexOf(current) + 1) % VOICE_LANGUAGE_ORDER.length];
        widget.dataset.languageMode = next;
        const label = VOICE_LANGUAGE_LABELS[next];
        button.dataset.languageModeValue = next;
        button.textContent = label;
        button.setAttribute('aria-label', `Recording language: ${label}. Tap to change.`);
        try { localStorage.setItem(VOICE_LANGUAGE_KEY, next); } catch (_error) {}
        setVoiceStatus(widget, '', 'language');
        deps.showToast(`${label} voice mode`, 'info');
        return;
      }
      if (action === 'record') {
        if (voiceRecorder?.state === 'recording') stopVoiceRecording(widget);
        else startVoiceRecording(widget);
        return;
      }
      const attempt = activeVoiceAttempt;
      if (!attempt || attempt.fieldName !== fieldName) return;
      if (action === 'retry') {
        widget.querySelector('.voice-review').hidden = true;
        transcribeVoice(widget, null, attempt.durationMs, attempt.id);
        return;
      }
      if (action === 'cancel') {
        widget.querySelector('.voice-review').hidden = true;
        setVoiceStatus(widget, 'Transcription cancelled. Your typed text is unchanged.', '');
        cancelVoiceAttempt(attempt);
        return;
      }
      const input = el(attempt.inputId);
      if (!input) return;
      input.value = action === 'append' && input.value.trim()
        ? `${input.value.trim()} ${attempt.transcript}`
        : attempt.transcript;
      const previousAcceptedId = acceptedVoiceAttempts[fieldName];
      if (previousAcceptedId && previousAcceptedId !== attempt.id) {
        cancelVoiceAttempt({ id: previousAcceptedId, fieldName });
      }
      acceptedVoiceAttempts[fieldName] = attempt.id;
      activeVoiceAttempt = null;
      widget.querySelector('.voice-review').hidden = true;
      setVoiceStatus(widget, 'Transcription inserted. Edit it if needed, then save the form.', 'accepted');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.focus();
    });
  }

  function humanLabel(value) {
    return String(value || '').replace(/_/g, ' ').replace(/\b\w/g, char => char.toUpperCase());
  }

  function displayName(value) {
    return window.MiniAppUtils?.displayName?.(value) || String(value || '').trim().toUpperCase();
  }

  function jblStatusLabel(farmer) {
    return farmer?.jbl_visit_date || farmer?.jbl_visit_status
      ? deps.fmt(farmer.jbl_visit_status || 'Visit logged')
      : 'Pending Visit';
  }

  function formatTatMinutes(value) {
    const number = Number(String(value ?? '').replace(/,/g, '').trim());
    if (!Number.isFinite(number)) return '';
    let minutes = Math.max(0, Math.round(number));
    const days = Math.floor(minutes / 1440);
    minutes %= 1440;
    const hours = Math.floor(minutes / 60);
    minutes %= 60;
    const parts = [];
    if (days) parts.push(`${days} day${days === 1 ? '' : 's'}`);
    if (hours) parts.push(`${hours} hr${hours === 1 ? '' : 's'}`);
    if (minutes || !parts.length) parts.push(`${minutes} min`);
    return parts.join(' + ');
  }

  const CASE_SECTION_META = {
    identity: ['Customer Identity', 'Core identifiers and contact details'],
    intake: ['Intake', 'Origin, location, sales, and deposit information'],
    jbl_visit: ['JBL Visit', 'Field visit outcome and officer notes'],
    credit: ['Credit Analysis', 'Credit decision and IMAB preparation'],
    final_review: ['Final Review', 'Final decision and repayment terms'],
    order: ['Order', 'Requisition and product details'],
    homebiogas: ['HomeBiogas delivery', 'Installation and commissioning progress'],
    invoice: ['Invoice & Balance', 'Confirmed invoice and payment amounts'],
  };

  function renderCaseFieldValue(key, value) {
    let text = value == null || value === '' ? '-' : String(value);
    if (['customer_name', 'system_name', 'lead_name', 'officer', 'system_loan_officer', 'hb_sales_person'].includes(key)) text = displayName(text);
    if (['county', 'constituency', 'village', 'branch'].includes(key)) text = text.toUpperCase();
    if (['primary_phone', 'secondary_phone', 'phone_number'].includes(key)) return `<span data-miniapp-phone>${deps.escapeHtml(text)}</span>`;
    // GPS links originate in imported/master data. Only turn an explicitly
    // absolute HTTP(S) URL into a link; everything else stays escaped text so
    // a malformed value cannot become executable markup.
    if (key === 'gps_link' && /^https?:\/\//i.test(text)) {
      const href = deps.escapeHtml(text);
      return `<a class="case360-link" href="${href}" target="_blank" rel="noopener">Open map ↗</a>`;
    }
    return deps.escapeHtml(text);
  }

  function renderBusinessSection(section, sectionName = '', statusEditor = '') {
    const displayed = { ...(section || {}) };
    if (sectionName === 'credit' && displayed.decision_label) displayed.decision = displayed.decision_label;
    delete displayed.decision_label;
    if (displayed.repayment_day_label) displayed.repayment_day = displayed.repayment_day_label;
    delete displayed.repayment_day_label;
    if (statusEditor) { delete displayed.status; delete displayed.decision; }
    return `<div class="case360-grid">${statusEditor}${Object.entries(displayed).map(([key, value]) =>
      `<div class="case360-field ${['comment', 'payment_comment', 'gps_link'].includes(key) ? 'wide' : ''} ${value === null || value === '' ? 'empty' : ''}"><span>${deps.escapeHtml(sectionName === 'final_review' && key === 'comment' ? 'Order / requisition comment' : sectionName === 'final_review' && key === 'payment_comment' ? 'Payment comment (COL)' : humanLabel(key))}</span><strong>${renderCaseFieldValue(key, value)}</strong></div>`
    ).join('')}</div>`;
  }

  function caseStageFlow(sections, workflowState = '', pausedStage = '', stages = []) {
    const hb = sections.homebiogas || {};
    const steps = [
      ['Intake', Boolean(sections.identity?.customer_name || sections.intake?.hbg_visit_date)],
      ['JBL Visit', Boolean(sections.jbl_visit?.visit_date)],
      ['Credit Analysis', Boolean(sections.credit?.decision && sections.credit.decision !== 'Pending')],
      ['Head of Rural Review', Boolean(sections.final_review?.decision)],
      ['Order Submitted', Boolean(sections.order?.order_number)],
      ['Installation', Boolean(hb.installation_status === 'installed')],
      ['Commissioning', Boolean(hb.commissioning_status === 'commissioned')],
    ];
    const stateIndex = {
      jbl_visit: 1,
      credit: 2, final_review: 3, order: 4, ordered: 5,
    };
    // The workflow state is canonical. The older field-presence fallback is
    // retained for records created before state integrity existed.
    let current = Object.prototype.hasOwnProperty.call(stateIndex, workflowState)
      ? stateIndex[workflowState] : steps.findIndex(([, complete]) => !complete);
    if (workflowState === 'withdrawn' && pausedStage in stateIndex) current = stateIndex[pausedStage];
    if (hb.commissioning_status === 'commissioned') current = steps.length;
    else if (hb.installation_status === 'installed') current = 6;
    else if (hb.released_at) current = 5;
    if (current < 0) current = steps.length - 1;
    const displaySteps = stages.length ? stages.map(stage => [stage.label, stage.stage_state === 'completed']) : steps;
    const progress = displaySteps.map(([label, complete], index) => ({label,
      status: stages.length ? (complete ? 'complete' : ['in_progress', 'paused', 'timing_unavailable'].includes(stages[index].stage_state) ? 'current' : 'pending')
        : index < current ? 'complete' : index === current ? 'current' : 'pending'}));
    const activeIndex = progress.findIndex(step => step.status === 'current');
    const completed = progress.filter(step => step.status === 'complete').length;
    const position = activeIndex < 0 ? completed : activeIndex + 1;
    const stageLabel = activeIndex < 0 ? (completed === progress.length ? 'Completed' : 'Awaiting next stage') : progress[activeIndex].label;
    return `<section class="case360-workflow" aria-label="Workflow timeline"><div class="case360-workflow-heading"><span>Workflow</span><strong>${position} / ${progress.length} &#183; ${deps.escapeHtml(stageLabel)}</strong></div><div class="case360-progress" role="progressbar" aria-label="Completed workflow stages" aria-valuemin="0" aria-valuemax="${progress.length}" aria-valuenow="${completed}"><span style="width:${completed / progress.length * 100}%"></span></div><ol class="case360-flow" aria-label="Case progress">${progress.map(({label, status}) => {
      // A historical value can remain populated after a case is returned to
      // JBL. Render from canonical step status, not the stale value itself.
      const icon = status === 'complete'
        ? '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>'
        : status === 'current'
          ? '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>'
          : '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 018 0v3"/></svg>';
      return `<li class="${status}" aria-label="${deps.escapeHtml(label)}, ${status}"${status === 'current' ? ' aria-current="step"' : ''}><span>${icon}</span><small>${deps.escapeHtml(label)}</small></li>`;
    }).join('')}</ol></section>`;
  }

  function caseHeader(sections, workflowState = '', currentPipelineState = '', canCorrect = false, caseReference = '', pausedStage = '', isLegacy = false, stages = []) {
    const identity = sections.identity || {};
    const intake = sections.intake || {};
    const systemName = identity.system_name && identity.system_name !== identity.customer_name
      ? `IMAB: ${displayName(identity.system_name)}`
      : '';
    const status = currentPipelineState || (sections.invoice?.number ? 'Invoiced'
      : sections.order?.order_number ? 'Ordered'
      : sections.final_review?.decision || sections.credit?.decision || sections.jbl_visit?.status || 'Intake received');
    return `<header class="case360-hero">
      <div class="case360-summary-top"><div class="case360-reference"><i data-lucide="folder-open" aria-hidden="true"></i><span>${deps.escapeHtml(caseReference || 'Customer case')}</span>${isLegacy ? '<span class="case360-legacy-badge" title="Imported historical data">Legacy</span>' : ''}</div><span class="case360-status">${waitIcon(status)}${deps.escapeHtml(status)}</span></div>
      <div class="case360-customer"><span class="case360-avatar" aria-hidden="true"><i data-lucide="user"></i></span><div class="case360-identity"><h2>${deps.escapeHtml(displayName(identity.customer_name || 'Unnamed Customer'))}</h2><div class="case360-bio">${identity.national_id ? `<span>ID ${deps.escapeHtml(identity.national_id)}</span>` : ''}${identity.primary_phone ? `<a class="portal-phone-link" href="tel:${deps.escapeHtml(String(identity.primary_phone).replace(/[^+0-9]/g, ''))}"><i data-lucide="phone" aria-hidden="true"></i>${deps.escapeHtml(identity.primary_phone)}</a>` : ''}${intake.branch ? `<span>${deps.escapeHtml(String(intake.branch).toUpperCase())}</span>` : ''}${systemName ? `<span>${deps.escapeHtml(systemName)}</span>` : ''}</div></div></div>
      <div class="case360-hero-actions">${canCorrect ? '<button type="button" class="case360-edit-toggle" aria-label="Edit case fields" title="Edit case fields"><i data-lucide="pencil" aria-hidden="true"></i><span>Edit</span></button>' : ''}</div>
    </header>${caseStageFlow(sections, workflowState, pausedStage, stages)}`;
  }

  function caseCorrectionMarkup(correction) {
    const groups = {};
    (correction?.fields || []).forEach(field => {
      (groups[field.section] ||= []).push(field);
    });
    const fields = Object.entries(groups).map(([section, items]) => `<fieldset><legend>${deps.escapeHtml(humanLabel(section))}</legend><div class="case360-correction-grid">${items.map(field => {
      if (field.type === 'location_county' || field.type === 'location_sub_county') {
        return `<label><span>${deps.escapeHtml(field.label)}</span><select data-case-correction-field="${deps.escapeHtml(field.key)}" data-original-value="${deps.escapeHtml(field.value || '')}"><option value="">Choose ${deps.escapeHtml(field.label.toLowerCase())}</option>${field.value ? `<option value="${deps.escapeHtml(field.value)}" selected>${deps.escapeHtml(field.value)}</option>` : ''}</select></label>`;
      }
      const inputMode = field.type === 'date' ? ' inputmode="numeric" placeholder="DD-MM-YYYY"' : field.type === 'money' ? ' inputmode="decimal"' : '';
      const type = field.type === 'tel' ? 'tel' : 'text';
      return `<label><span>${deps.escapeHtml(field.label)}</span><input type="${type}" data-case-correction-field="${deps.escapeHtml(field.key)}" data-original-value="${deps.escapeHtml(field.value || '')}" value="${deps.escapeHtml(field.value || '')}"${inputMode}></label>`;
    }).join('')}</div></fieldset>`).join('');
    return `<form class="case360-correction-form" hidden>${fields}<label class="case360-correction-reason"><span>Correction reason</span><textarea data-case-correction-reason rows="2" required placeholder="State what was wrong and why this correction is required"></textarea></label><div class="case360-correction-actions"><button type="button" class="btn btn-secondary case360-correction-cancel">Return to view mode</button><button type="submit" class="btn btn-primary">Save correction</button></div></form>`;
  }

  function caseTatCounter(record, key) {
    if (record?.elapsed_seconds == null || record.elapsed_seconds === '') return '-';
    const elapsed = Number(record?.elapsed_seconds);
    if (!Number.isFinite(elapsed)) return '-';
    const label = window.MiniAppRuntime?.formatElapsedSeconds?.(elapsed) || formatTatMinutes(elapsed / 60);
    return `<span class="live-tat-counter" data-server-counter data-case360-counter="${deps.escapeHtml(key)}" data-elapsed-seconds="${elapsed}" data-calculated-at="${deps.escapeHtml(record.calculated_at || '')}" data-running="${record.running ? 'true' : 'false'}" data-target-seconds="${record.target_seconds == null ? '' : deps.escapeHtml(record.target_seconds)}">${deps.escapeHtml(label)}</span>`;
  }

  function updateCase360Counter(node, elapsed) {
    const target = Number(node.dataset.targetSeconds);
    const badge = node.closest('.case360-tat-row, .case360-tat-total')?.querySelector('.case360-sla');
    if (!badge || !Number.isFinite(target) || target <= 0) return;
    const status = elapsed > target ? 'over' : elapsed >= target * 0.8 ? 'near' : 'within';
    badge.classList.remove('within', 'near', 'over');
    badge.classList.add(status);
    badge.textContent = humanLabel(status);
  }

  function caseDocumentKind(item) {
    const mime = String(item?.mime_type || '').toLowerCase();
    if (mime.includes('pdf')) return 'PDF';
    if (mime.startsWith('image/')) return 'IMG';
    if (mime.includes('spreadsheet') || mime.includes('excel')) return 'XLSX';
    return 'DOC';
  }

  // Poll only the active case. Never reload the form or its selected files.
  function watchProgress(node, refresh) {
    let delay = 3000;
    async function poll() {
      if (!node.isConnected) return;
      if (!document.hidden && !node.closest('[hidden]') && navigator.onLine !== false) {
        try {
          if (await refresh()) return;
        } catch (_) { /* Keep the last confirmed state on network loss. */ }
        delay = Math.min(30000, delay * 2);
      }
      window.setTimeout(poll, delay);
    }
    window.setTimeout(poll, delay);
  }

  function showSheetProgress(root, data) {
    if (!data.sheet_status || data.sheet_status === 'not_required') return;
    const label = document.createElement('span');
    label.className = 'field-help portal-sync';
    label.setAttribute('role', 'status');
    root.querySelector('.case360-hero-actions')?.prepend(label);
    let watching = false;
    function update(status) {
      watching = ['pending', 'publishing'].includes(status);
      const caption = ({synced: 'Sheet synced', pending: 'Sheet pending', publishing: 'Syncing',
        needs_attention: 'Check sync'})[status] || '';
      label.title = caption;
      label.dataset.status = status;
      const icon = ({synced:'cloud-check', pending:'cloud-upload', publishing:'cloud-upload',
        needs_attention:'cloud-alert'})[status] || 'cloud';
      label.innerHTML = `<i data-lucide="${icon}" aria-hidden="true"></i><span>${caption}</span>`;
      window.lucide?.createIcons({root:label});
      return !watching;
    }
    function watch() {
      watchProgress(label, async () => {
        const result = await deps.apiFetch('/farmers/' + encodeURIComponent(data.farmer_id) + '/?publication_only=1');
        return result.status === 403 || result.status === 404 || (result.ok && update(result.data.status));
      });
    }
    if (!update(data.sheet_status)) watch();
    return () => {
      const start = !watching;
      update('pending');
      if (start) watch();
    };
  }

  function trackDrive(target, items, render) {
    const pending = items.filter(item => item.upload_status && item.upload_status !== 'synced');
    if (!pending.length) return;
    const farmerId = target.dataset.farmerId;
    let marker;
    for (const item of pending) {
      const index = items.indexOf(item);
      const row = target.children[index];
      const failed = ['dead_letter', 'unavailable'].includes(item.upload_status);
      const label = document.createElement('small');
      label.className = 'field-help';
      const percent = Math.min(99, Math.floor(100 * (item.published_bytes || 0) / (item.size || 1)));
      const detail = item.upload_detail || (failed ? 'Drive upload failed' : 'Drive pending');
      label.textContent = percent ? `${percent}% · ${detail}` : detail;
      row.querySelector('strong, .client-media-copy')?.append(document.createElement('br'), label);
      marker = label;
      if (item.upload_status === 'dead_letter' && hasCapability('portal.publication.retry')) {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'media-link';
        retry.textContent = 'Retry';
        retry.onclick = async () => {
          retry.disabled = true;
          try {
            const response = await deps.portalApi.postJson('/publication/attempt/', {retry_visit_file:item.id}, deps.tg);
            if (!response.ok) throw new Error();
            if (!retry.isConnected) return;
            item.upload_status = 'pending';
            item.upload_detail = '';
            render(items, target);
          } catch (_) {
            deps.showToast('Could not retry this file.', 'error');
            retry.disabled = false;
          }
        };
        row.querySelector('.case360-document-actions, .client-media-actions')?.append(retry);
      }
    }
    if (pending.every(item => ['dead_letter', 'unavailable'].includes(item.upload_status))) return;
    watchProgress(marker, async () => {
      const result = await deps.apiFetch('/jbl-queue/' + encodeURIComponent(farmerId) + '/media/list/');
      if (!marker.isConnected || target.dataset.farmerId !== farmerId || [403,404].includes(result.status)) return true;
      if (!result.ok || !result.data?.media) return false;
      const media = result.data.media;
      if (!pending.some(item => media.some(next => next.id === item.id &&
          (next.upload_status !== item.upload_status || next.upload_detail !== item.upload_detail || next.published_bytes !== item.published_bytes)))) return false;
      render(items.map(item => ({...item, ...media.find(next => next.id === item.id)})), target);
      return true;
    });
  }

  function renderCaseDocumentList(items, target) {
    if (!target) return;
    target._caseDocuments = items;
    target.innerHTML = items.length ? items.map((item, index) => `
      <article class="case360-document">
        <span>${deps.escapeHtml(caseDocumentKind(item))}</span>
        <strong title="${deps.escapeHtml(item.name || 'Document')}">${deps.escapeHtml(item.name || 'Document')}</strong>
        <div class="case360-document-actions">
          ${item.preview_url ? `<button type="button" class="media-link case360-document-preview" data-document-index="${index}" aria-label="Preview document" title="Preview document"><i data-lucide="eye" aria-hidden="true"></i></button>` : ''}
          ${item.open_url ? `<button type="button" class="media-link case360-document-open" data-document-index="${index}" aria-label="Open document externally" title="Open externally"><i data-lucide="external-link" aria-hidden="true"></i></button>` : ''}
        </div>
      </article>`).join('') : '<div class="empty-state">No linked documents.</div>';
    if (window.lucide) window.lucide.createIcons();
    trackDrive(target, items, renderCaseDocumentList);
    target.querySelectorAll('.case360-document-preview').forEach(button => button.addEventListener('click', () => {
      const item = items[Number(button.dataset.documentIndex)];
      if (item) openClientMediaPreview(item);
    }));
    target.querySelectorAll('.case360-document-open').forEach(button => button.addEventListener('click', async () => {
      const item = items[Number(button.dataset.documentIndex)];
      if (!item) return;
      if (item.kind === 'visit_media') openClientMediaExternally(item, target, button);
      else if (item.prepare_external) {
        const label = button.innerHTML;
        button.disabled = true;
        button.textContent = 'Preparing...';
        try {
          const result = await deps.apiFetch(item.open_url);
          if (!result.ok || !result.data?.open_url) throw new Error(result.data?.error || 'Could not prepare this document.');
          deps.openPortalLink(result.data.open_url);
        } catch (error) {
          deps.showToast(error.message || 'Could not open this document externally.', 'error');
        } finally {
          button.disabled = false;
          button.innerHTML = label;
        }
      } else deps.openPortalLink(item.open_url);
    }));
  }

  async function loadCase360Documents(documents, target) {
    if (!target || target.dataset.loaded === 'true') return;
    const farmerId = String(documents?.farmer_id || state().selectedFarmer?.id || '');
    const retained = Array.isArray(documents?.items) ? documents.items : [];
    target.dataset.farmerId = farmerId;
    if (!farmerId) {
      renderCaseDocumentList(retained, target);
      return;
    }
    target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div> Loading secure evidence...</div>';
    try {
      const result = await deps.apiFetch('/jbl-queue/' + encodeURIComponent(farmerId) + '/media/list/');
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not load visit evidence.');
      const visitMedia = (result.data.media || []).map(item => ({ ...item, kind: 'visit_media' }));
      target.dataset.loaded = 'true';
      renderCaseDocumentList([...visitMedia, ...retained], target);
    } catch (error) {
      renderCaseDocumentList(retained, target);
      const warning = document.createElement('div');
      warning.innerHTML = caseNotice('Evidence Unavailable', `<p>${deps.escapeHtml(error.message || 'Visit evidence could not be loaded. Retry by reopening Documents.')}</p>`);
      target.prepend(warning);
    }
  }

  function renderTimelineEvent(event) {
    const changes = event.redacted ? '' : (window.MiniAppActivityChanges?.html(event.changes, {title: event.title, detail: event.detail}) || '');
    const children = !event.redacted && Array.isArray(event.children) ? event.children : [];
    const childMarkup = children.length ? `<details class="case360-timeline-children"><summary>${children.every(child => child.artifact) ? 'Documents' : 'Details'} (${children.length})</summary>${children.map(child => `<div>${child.changes?.length && !child.redacted ? (window.MiniAppActivityChanges?.html(child.changes, {title: child.title}) || '') : `<strong>${deps.escapeHtml(child.title || humanLabel(child.action))}</strong>${child.detail ? `<span>${deps.escapeHtml(child.detail)}</span>` : ''}`}${child.artifact?.url ? `<a class="case360-link" href="${deps.escapeHtml(child.artifact.url)}" target="_blank" rel="noopener">${deps.escapeHtml(child.artifact.name || 'Open document')} ↗</a>` : ''}</div>`).join('')}</details>` : '';
    const source = String(event.source || '').trim().toLowerCase();
    const sourceLabel = source === 'farmup' ? 'FarmUp' : '';
    const actor = event.actor || sourceLabel || (event.origin === 'staff' ? 'Staff action' : 'System');
    const detail = event.detail ? (window.MiniAppActivityChanges?.textHtml(event.detail) || deps.escapeHtml(event.detail)) : '';
    return `<article class="${event.redacted ? 'redacted' : ''}"><div class="case360-timeline-entry"><div class="case360-timeline-entry-heading"><strong>${deps.escapeHtml(event.title || humanLabel(event.action))}</strong><time>${deps.escapeHtml(deps.fmtDate(event.occurred_at))}</time></div><small>${deps.escapeHtml(actor)}</small>${detail ? `<div>${detail}</div>` : ''}${changes}${event.artifact?.url ? `<a class="case360-link" href="${deps.escapeHtml(event.artifact.url)}" target="_blank" rel="noopener">${deps.escapeHtml(event.artifact.name || 'Open linked document')} ↗</a>` : ''}${childMarkup}</div></article>`;
  }

  function decisionDate(context) {
    const value = context?.recorded_at ? new Date(context.recorded_at) : null;
    if (!value || !Number.isFinite(value.getTime())) return '';
    return `<p>Recorded: ${deps.escapeHtml(new Intl.DateTimeFormat('en-GB', {timeZone:'Africa/Nairobi', day:'2-digit', month:'2-digit', year:'numeric', hour:'2-digit', minute:'2-digit'}).format(value).replace(',', ''))}</p>`;
  }

  function decisionSummary(context) {
    if (!context) return '';
    return `<section class="batch-warning deferred-summary"><h3>${deps.escapeHtml(context.outcome)} &#8212; ${deps.escapeHtml(humanLabel(context.stage_label || 'Stage Not Recorded'))}</h3><p><strong>Reason:</strong> ${deps.escapeHtml(context.reason_label || 'Reason not recorded')}</p>${context.comment ? `<p>${deps.escapeHtml(context.comment)}</p>` : ''}${decisionDate(context)}</section>`;
  }

  function revisitSummary(farmer, guidance) {
    const context = farmer.decision_context || {};
    const paused = !['rejected', 'withdrawn'].includes(farmer.workflow_state);
    const outcome = context.outcome || (farmer.workflow_state === 'rejected' ? 'Rejected' : farmer.workflow_state === 'withdrawn' ? 'Withdrawn' : 'Deferred');
    const stage = context.stage_label || {jbl_visit:'JBL visit', credit:'Credit analysis', final:'Head of Rural review'}[farmer.deferred_stage] || 'Stage not recorded';
    const recorded = context.recorded_at ? deps.fmtDate(context.recorded_at) : '';
    const deferred = paused && farmer.deferred_at ? deps.fmtDate(farmer.deferred_at).split(' ')[0] : '';
    return `<section class="revisit-summary" aria-label="${deps.escapeHtml(outcome)} details">
      <div class="revisit-summary-heading"><span class="badge ${farmer.workflow_state === 'rejected' ? 'badge-red' : 'badge-grey'}"><i data-lucide="${paused ? 'circle-pause' : farmer.workflow_state === 'rejected' ? 'circle-x' : 'log-out'}" aria-hidden="true"></i>${deps.escapeHtml(outcome)} &#8212; ${deps.escapeHtml(stage)}</span>${paused ? `<span class="revisit-review-due"><i data-lucide="calendar-check" aria-hidden="true"></i>${farmer.deferred_until ? `Due ${deps.escapeHtml(deps.fmtDate(farmer.deferred_until))}` : 'Review date not recorded'}</span>` : ''}</div>
      <div class="revisit-reason"><i data-lucide="message-square" aria-hidden="true"></i><div><strong>${deps.escapeHtml(context.reason_label || 'Reason not recorded')}</strong>${context.comment ? `<p>${deps.escapeHtml(context.comment)}</p>` : ''}</div></div>
      ${recorded || deferred ? `<div class="revisit-summary-meta">${recorded ? `<span title="Recorded"><i data-lucide="clock" aria-hidden="true"></i><span class="sr-only">Recorded: </span><time datetime="${deps.escapeHtml(context.recorded_at)}">${deps.escapeHtml(recorded)}</time></span>` : ''}${deferred ? `<span title="Deferred date"><i data-lucide="calendar-days" aria-hidden="true"></i><span class="sr-only">Deferred: </span>${deps.escapeHtml(deferred)}</span>` : ''}</div>` : ''}
      <p class="revisit-guidance"><i data-lucide="info" aria-hidden="true"></i><span>${deps.escapeHtml(guidance)}</span></p>
    </section>`;
  }

  function caseNotice(title, content) {
    return `<details class="case360-section case360-notice"><summary><strong>${deps.escapeHtml(title)}</strong><span class="case360-chevron" aria-hidden="true"></span></summary><div class="case360-notice-body">${content}</div></details>`;
  }

  const WITHDRAWAL_STAGES = {
    jbl_visit: ['JBL Visit', 'portal.jbl_visit.write'], credit: ['Credit Analysis', 'portal.credit.write'],
    final_review: ['Head of Rural Review', 'portal.final_review.write'], order: ['Order Preparation', 'portal.requisition.write'],
  };

  function withdrawalStage(farmer) {
    return farmer.workflow_state === 'deferred' ? ({final: 'final_review'}[farmer.deferred_stage] || farmer.deferred_stage) : farmer.workflow_state;
  }

  function canWithdraw(farmer) {
    const stage = withdrawalStage(farmer);
    const protectedEvidence = farmer.order_number || farmer.sections?.order?.order_number || farmer.invoice_number || farmer.sections?.invoice?.number || farmer.sections?.homebiogas?.released_at;
    return !farmer.is_new_jbl_lead && !protectedEvidence && Boolean(WITHDRAWAL_STAGES[stage]) && hasCapability(WITHDRAWAL_STAGES[stage][1]);
  }

  function stageStatusMarkup(farmer, name) {
    if (!canWithdraw(farmer) || name !== withdrawalStage(farmer)) return '';
    const current = farmer.sections?.[name]?.decision_label || farmer.sections?.[name]?.decision || farmer.sections?.[name]?.status || farmer.current_pipeline_state || 'Current Stage';
    return `<div class="case360-field wide" data-stage-status><label>Status<select data-stage-status-value><option value="">${deps.escapeHtml(current)}</option><option value="Withdrawn">Withdrawn</option></select></label><div data-stage-withdrawal-fields hidden><label>Withdrawal Reason<textarea data-stage-withdrawal-note maxlength="4000" rows="2"></textarea></label><button type="button" class="btn btn-secondary" data-stage-status-save>Save Status</button></div></div>`;
  }

  async function submitStageWithdrawal(farmer, reason, button, root = null) {
    const note = String(reason || '').trim();
    if (!note || note.length > 4000) { deps.showToast('Explain the client withdrawal in a note of 1–4000 characters.', 'error'); return; }
    if (state().selectedFarmer?.id === (farmer.id || farmer.farmer_id) && state().activeMode === 'jbl_visit' && jblMediaItems().length) {
      deps.showToast('Save or remove the selected visit attachments before changing the case status.', 'error'); return;
    }
    const signature = JSON.stringify([farmer.workflow_revision, note]);
    if (button.dataset.withdrawalSignature !== signature) {
      button.dataset.withdrawalSignature = signature;
      button.dataset.withdrawalKey = requestId();
    }
    deps.setButtonLoading?.(button, true, 'Saving…');
    let failed = false;
    try {
      if (!button.dataset.withdrawalSaved) {
        const response = await deps.apiFetch(`/cases/${encodeURIComponent(farmer.id || farmer.farmer_id)}/withdrawal/`, {method: 'POST',
          body: JSON.stringify({action: 'withdraw', reason: note, workflow_revision: farmer.workflow_revision, request_id: button.dataset.withdrawalKey})});
        if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'The status could not be saved.');
        button.dataset.withdrawalSaved = 'true';
        if (root) button.closest('[data-stage-status]').querySelectorAll('select,textarea').forEach(input => { input.disabled = true; });
      }
      if (root) {
        const updated = await deps.apiFetch(`/farmers/${encodeURIComponent(farmer.id || farmer.farmer_id)}/`);
        if (!updated.ok || !updated.data?.case360) throw new Error('Status saved. Retry to load the updated case.');
        if (root.isConnected) renderCase360(updated.data.case360, root);
      } else {
        if (state().activeMode === 'jbl_visit') await clearJblVisitDraft(farmer);
        else if (WORKFLOW_DRAFT_CONFIG[state().activeMode]) await clearWorkflowDraft(farmer, state().activeMode);
        closeSheet({saveDraft: false});
      }
      await Promise.allSettled([deps.reloadCurrentQueue(), deps.loadDashboard()]);
      deps.showToast('Case status saved: Withdrawn.', 'success');
    } catch (error) { failed = true; deps.showToast(error.message, 'error'); }
    finally {
      deps.setButtonLoading?.(button, false);
      if (failed && button.dataset.withdrawalSaved) button.textContent = button.dataset.mainAction = 'Retry loading case';
    }
  }

  function withdrawalMarkup(farmer) {
    if (farmer.workflow_state !== 'withdrawn') return '';
    let stage = farmer.withdrawn_stage;
    if (stage === 'final') stage = 'final_review';
    if (!WITHDRAWAL_STAGES[stage]) return '<p class="field-help">The withdrawal stage was not recorded. Ask IT to review the historical source before resuming.</p>';
    if (!hasCapability(WITHDRAWAL_STAGES[stage][1])) return '';
    const order = farmer.order_number || farmer.sections?.order?.order_number;
    if (order || farmer.invoice_number || farmer.sections?.invoice?.number || farmer.sections?.homebiogas?.released_at) return '';
    return `<details class="case360-section" data-withdrawal><summary><span>Resume Case</span><span class="case360-chevron" aria-hidden="true"></span></summary><div class="case360-grid"><div class="wide"><p class="field-help">Resume this case at ${WITHDRAWAL_STAGES[stage][0]}. Withdrawal does not require reappraisal.</p><label>Required Note<textarea data-withdrawal-note maxlength="4000" rows="2" aria-label="Withdrawal or resumption note"></textarea></label><button type="button" class="btn btn-secondary" data-withdrawal-action="resume">Resume Case</button><p data-withdrawal-error role="alert" hidden></p></div></div></details>`;
  }

  function wireWithdrawal(root, farmer, detail = false) {
    const button = root.querySelector('[data-withdrawal-action]');
    if (!button) return;
    const key = requestId();
    button.addEventListener('click', async () => {
      const reason = root.querySelector('[data-withdrawal-note]').value.trim();
      const feedback = root.querySelector('[data-withdrawal-error]');
      if (!reason) { feedback.hidden = false; feedback.textContent = 'Enter a note explaining the client’s decision.'; return; }
      const id = farmer.id || farmer.farmer_id;
      if (state().selectedFarmer?.id === id && state().activeMode === 'jbl_visit' && jblMediaItems().length) {
        feedback.hidden = false; feedback.textContent = 'Save or remove the selected visit attachments before changing the case state.'; return;
      }
      button.disabled = true;
      try {
        const response = await deps.apiFetch(`/cases/${encodeURIComponent(id)}/withdrawal/`, {method: 'POST',
          body: JSON.stringify({action: button.dataset.withdrawalAction, reason, workflow_revision: farmer.workflow_revision, request_id: key})});
        if (!response.ok) throw new Error(response.data?.error || 'The action could not be saved.');
        if (detail) {
          const updated = await deps.apiFetch(`/farmers/${encodeURIComponent(id)}/`);
          if (!updated.ok) throw new Error('Saved. Reload this case to see its updated state.');
          renderCase360(updated.data.case360, root);
        } else closeSheet({saveDraft: false});
        await Promise.all([deps.reloadCurrentQueue(), deps.loadDashboard()]);
        deps.showToast('Case Resumed', 'success');
      } catch (error) { feedback.hidden = false; feedback.textContent = error.message; button.disabled = false; }
    });
  }

  function renderCase360(data, target) {
    const root = target || el('case360');
    if (!root || !data) return;
    const sections = data.sections || {};
    const timeline = data.timeline || [];
    const tat = data.tat || {};
    const escalation = data.escalation || null;
    const relatedCases = data.related_cases || [];
    const householdRelationships = data.household_relationships || [];
    const invoiceNameChanges = data.invoice_name_changes || [];
    const documents = data.documents || {};
    const validation = data.validation || [];
    const stageRows = (tat.stages || []).map((stage, index) => `<article class="case360-tat-row"><span class="case360-stage-number">${index + 1}</span><div><strong>${deps.escapeHtml(stage.label)}</strong><small>${deps.escapeHtml(humanLabel(stage.stage_state || (stage.completed_at ? 'completed' : stage.running ? 'in_progress' : 'timing_unavailable')))}${stage.timing_note && stage.stage_state !== 'timing_unavailable' ? ' - ' + deps.escapeHtml(stage.timing_note) : ''}</small></div><div><strong>${caseTatCounter(stage, `stage-${index}`)}</strong><span class="case360-sla ${deps.escapeHtml(stage.status || '')}">${deps.escapeHtml(humanLabel(stage.status || ''))}</span></div></article>`).join('');
    const docLinks = Array.isArray(documents.items) ? documents.items : [
      documents.requisition,
      documents.invoice,
      ...(documents.payments || []),
    ].filter(Boolean).map(item => ({ ...item, open_url: item.open_url || item.url || '' }));
    const tabs = [
      ['overview', 'Overview', ''],
      ['timeline', 'Timeline', timeline.length],
      ['tat', 'TAT', (tat.stages || []).length],
      ['documents', 'Documents', docLinks.length + Number(documents.visit_media_count || (documents.visit_media || []).length || 0)],
      ['quality', 'Data Quality', validation.length],
    ];
    const source = document.getElementById('portal-screen')?.dataset.historySource
      || new URLSearchParams(window.location.search).get('from');
    const preferredSection = { jbl: 'jbl_visit', my_visits: 'jbl_visit', credit: 'credit', final: 'final_review' }[source];
    const sectionOrder = ['identity', 'intake', 'jbl_visit', 'credit', 'final_review', 'order', 'invoice', 'homebiogas'];
    const orderedSections = Object.entries(sections).sort(([left], [right]) =>
      (sectionOrder.indexOf(left) < 0 ? 99 : sectionOrder.indexOf(left))
      - (sectionOrder.indexOf(right) < 0 ? 99 : sectionOrder.indexOf(right)));
    const sectionCards = orderedSections.map(([name, values]) => {
      const meta = CASE_SECTION_META[name] || [humanLabel(name), ''];
      return `<details class="case360-section" data-case-section="${deps.escapeHtml(name)}"${name === preferredSection ? ' open' : ''}><summary><div><h3>${deps.escapeHtml(meta[0])}</h3><p>${deps.escapeHtml(meta[1])}</p></div><span class="case360-chevron" aria-hidden="true"></span></summary>${renderBusinessSection(values, name, stageStatusMarkup(data, name))}</details>`;
    }).join('');
    const relatedCaseCards = relatedCases.length ? `<details class="case360-section"><summary><div><h3>Related cases</h3><p>Shared contact details alone cannot confirm identity.</p></div><span class="case360-chevron" aria-hidden="true"></span></summary><div class="case360-related-cases">${relatedCases.map(item => `<button type="button" class="case360-related-case" data-related-farmer="${deps.escapeHtml(item.id)}"><strong>${deps.escapeHtml(item.reference || '')} · ${deps.escapeHtml(item.unit_number ? 'Unit ' + item.unit_number : item.match)}</strong><span>${deps.escapeHtml(item.customer_name || 'Customer')} · ${deps.escapeHtml(humanLabel(item.status || ''))}</span></button>`).join('')}</div></details>` : '';
    const householdCards = householdRelationships.length ? `<details class="case360-section"><summary><div><h3>Confirmed Household</h3><p>Distinct identities remain linked, never merged</p></div><span class="case360-chevron" aria-hidden="true"></span></summary><div class="case360-related-cases">${householdRelationships.map(item => `<div class="case360-related-case"><strong>${deps.escapeHtml(item.name || 'Household member')}</strong><span>${item.direction === 'to_applicant' ? 'Applicant linked through this household' : deps.escapeHtml(humanLabel(item.relationship_type || ''))} · ID ${deps.escapeHtml(item.national_id || '-')} · ${deps.escapeHtml(humanLabel(item.status || ''))}</span></div>`).join('')}</div></details>` : '';
    const invoiceChangeCards = invoiceNameChanges.length ? `<details class="case360-section"><summary><div><h3>Invoice Name Changes</h3><p>Original and corrected invoice history</p></div><span class="case360-chevron" aria-hidden="true"></span></summary><div class="case360-related-cases">${invoiceNameChanges.map(item => `<div class="case360-related-case"><strong>${deps.escapeHtml(item.original_invoice || '-')} → ${deps.escapeHtml(item.replacement_invoice || 'Awaiting replacement')}</strong><span>${deps.escapeHtml(humanLabel(item.status || ''))} · ${deps.escapeHtml(item.batch_reference || '')}</span></div>`).join('')}</div></details>` : '';
    const escalationAlert = escalation ? `<div class="case360-escalation level-${deps.escapeHtml(escalation.escalation_level)}"><strong>SLA escalation: ${deps.escapeHtml(escalation.routing_role)}</strong><span>${deps.escapeHtml(formatTatMinutes(escalation.overdue_minutes))} overdue at ${deps.escapeHtml(escalation.threshold_percent)}% threshold</span></div>` : '';
    const notices = [data.legacy ? `<section class="batch-warning"><strong>Legacy record</strong><p>${data.legacy.publication_ready ? 'Register publication enabled after review.' : 'Register publication held until live row bindings are reviewed.'}</p><p>${deps.escapeHtml(data.legacy.source_sheet)} &#183; source row ${deps.escapeHtml(data.legacy.source_row)}</p><p>${deps.escapeHtml(data.legacy.comment || '')}</p>${Object.entries(data.legacy.reported_references || {}).map(([label, value]) => `<p>Reported ${deps.escapeHtml(label)}: ${deps.escapeHtml(value)}</p>`).join('')}${Object.entries(data.legacy.reported_receipts || {}).map(([label, value]) => `<p>${deps.escapeHtml(label)}: KES ${deps.escapeHtml(value)}</p>`).join('')}${data.legacy.receipt_issue ? `<p role="alert">${deps.escapeHtml(data.legacy.receipt_issue)}</p>` : ''}${Object.entries(data.legacy.historical_fields || {}).map(([label,value]) => `<p><strong>Historical ${deps.escapeHtml(label)}:</strong> ${deps.escapeHtml(value)}</p>`).join('')}${Object.entries(data.legacy.historical_contacts || {}).map(([label,value]) => `<p role="status">&#9888; ${deps.escapeHtml(label)}: ${deps.escapeHtml(value)} — incomplete legacy phone</p>`).join('')}${Object.entries(data.legacy.source_notes || {}).map(([label, note]) => `<p><strong>${deps.escapeHtml(label)}:</strong> ${deps.escapeHtml(note)}</p>`).join('')}<p>${deps.escapeHtml((data.legacy.issues || []).join('; '))}</p><p>Not recorded in source: ${deps.escapeHtml((data.legacy.missing_fields || []).join(', ') || 'None of the tracked fields')}</p></section>` : '', escalationAlert].filter(Boolean);
    const caseNotices = notices.length ? `<div data-case-notices>${caseNotice(`Case Notices (${notices.length})`, notices.join(''))}</div>` : '';
    root.innerHTML = `
      ${caseHeader(sections, data.workflow_state || '', data.current_pipeline_state || '', Boolean(data.can_correct), data.case_reference || '', data.withdrawn_stage || '', Boolean(data.legacy), tat.stages || [])}
      <div class="case360-tabs" role="tablist">
        ${tabs.map(([key, label, count], index) => `<button type="button" role="tab" aria-selected="${index ? 'false' : 'true'}" data-case360-tab="${key}" class="${index ? '' : 'active'}"><span>${label}</span>${count !== '' ? `<b>${count}</b>` : ''}</button>`).join('')}
      </div>
      <section class="case360-panel" role="tabpanel" data-case360-panel="overview">${returnNotice(data.return_reason)}${decisionSummary(data.decision_context)}${caseNotices}${withdrawalMarkup(data)}${data.legacy && (!data.legacy.continuation_confirmed || data.legacy.needs_hb_handover) && data.can_correct ? '<details class="case360-section case360-notice" data-legacy-confirm><summary><strong>Legacy Continuation · Review Required</strong><span class="case360-chevron" aria-hidden="true"></span></summary><div class="case360-notice-body"><div data-legacy-form></div><div data-legacy-footer></div></div></details>' : ''}${data.can_correct ? caseCorrectionMarkup(data.correction) : ''}<div class="case360-view-content"><div class="case360-sections">${sectionCards}${householdCards}${invoiceChangeCards}</div></div></section>
      <section class="case360-panel" role="tabpanel" data-case360-panel="timeline" hidden>
        <div class="case360-panel-heading"><div><h3>Case Timeline</h3><p>Recorded actions in chronological order</p></div><strong>${timeline.length} events</strong></div>
        ${timeline.length ? `<div class="case360-timeline">${timeline.map(renderTimelineEvent).join('')}</div>` : '<div class="empty-state">No exact events recorded yet.</div>'}
        ${relatedCaseCards}
      </section>
      <section class="case360-panel" role="tabpanel" data-case360-panel="tat" hidden>
        <div class="case360-panel-heading"><div><h3>Turnaround Time</h3><p>Time spent at each tracked workflow stage</p></div></div>
        ${tat.historical_timestamps_available ? '' : caseNotice('Timing Data Limitations', '<p>Historical stage timestamps were not inferred. TAT begins with exact events recorded after tracking was enabled.</p>')}
        <div class="case360-tat-total"><div><span>Pipeline TAT (wall clock)</span><strong>${caseTatCounter(tat, 'overall')}</strong><small>Measured from exact Portal and HomeBiogas milestones.</small></div><span class="case360-sla ${deps.escapeHtml(tat.status || '')}">${deps.escapeHtml(humanLabel(tat.status || ''))}</span></div><div class="case360-tat-list">${stageRows}</div>
      </section>
      <section class="case360-panel" role="tabpanel" data-case360-panel="documents" hidden><div class="case360-panel-heading"><div><h3>Case Documents</h3><p>View supported evidence without leaving Portal, or open a file in its external app.</p></div></div><div class="case360-documents" data-case360-documents></div></section>
      <section class="case360-panel" role="tabpanel" data-case360-panel="quality" hidden><div class="case360-panel-heading"><div><h3>Data Quality</h3><p>Validation checks requiring staff attention</p></div></div>${validation.length ? `<div class="case360-quality-list">${validation.map(issue => `<article><span>!</span><div><strong>${deps.escapeHtml(humanLabel(issue.field))}</strong><p>${deps.escapeHtml(issue.message)}</p></div></article>`).join('')}</div>` : `<div class="case360-valid"><strong>${data.legacy ? 'No current validation errors' : 'All checks passed'}</strong><span>${data.legacy ? 'Historical gaps remain unknown; see legacy source details.' : 'All monitored business fields are valid.'}</span></div>`}</section>`;
    root.hidden = false;
    if (window.lucide) window.lucide.createIcons({ attrs: { 'stroke-width': 2 } });
    wireWithdrawal(root, data, true);
    const watchSheet = showSheetProgress(root, data);
    if (data.can_resync) {
      const button = document.createElement('button'); button.type = 'button'; button.className = 'case360-resync';
      button.setAttribute('aria-label', 'Re-sync to Sheet'); button.title = 'Re-sync to Sheet';
      button.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 7v5h-5M4 17v-5h5"/><path d="M6.1 7a7 7 0 0 1 11.6-2L20 8M4 16l2.3 3A7 7 0 0 0 17.9 17"/></svg>';
      root.querySelector('.case360-hero-actions')?.appendChild(button);
      button.onclick = async () => {
        button.disabled = true;
        try {
          const result = await deps.portalApi.postJson('/publication/attempt/', {farmer_id:data.farmer_id,refresh_snapshot:true}, deps.tg);
          if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not queue the Sheet refresh.');
          watchSheet?.();
          deps.showToast('Sheet refresh queued.', 'success');
        } catch (error) { deps.showToast(error.message, 'error'); }
        finally { button.disabled = false; }
      };
    }
    root.querySelectorAll('[data-stage-status]').forEach(editor => {
      const status = editor.querySelector('[data-stage-status-value]');
      const fields = editor.querySelector('[data-stage-withdrawal-fields]');
      status.addEventListener('change', () => { fields.hidden = status.value !== 'Withdrawn'; });
      editor.querySelector('[data-stage-status-save]').addEventListener('click', event => submitStageWithdrawal(data, editor.querySelector('[data-stage-withdrawal-note]').value, event.currentTarget, root));
    });
    const legacyConfirm = root.querySelector('[data-legacy-confirm]');
    if (legacyConfirm) {
      window.PortalLegacyCapabilities = ['portal.case.correct'].filter(hasCapability);
      window.PortalLegacy?.confirmation({legacy:data.legacy}, legacyConfirm.querySelector('[data-legacy-form]'), legacyConfirm.querySelector('[data-legacy-footer]'), async () => {
        const response = await deps.apiFetch('/farmers/' + encodeURIComponent(documents.farmer_id) + '/');
        if (!response.ok || !response.data?.ok || !response.data.case360) throw new Error('Could not load the updated case.');
        if (!root.isConnected || root.querySelector('[data-legacy-confirm]') !== legacyConfirm) return;
        renderCase360(response.data.case360, root);
        deps.showToast('Legacy continuation saved.', 'success');
        await Promise.allSettled([deps.reloadCurrentQueue(), deps.loadDashboard()]);
      });
    }
    renderCaseDocumentList(docLinks, root.querySelector('[data-case360-documents]'));
    if (case360CounterCleanup) case360CounterCleanup();
    case360CounterCleanup = window.MiniAppRuntime?.bindServerCounters?.(root, {
      selector: '[data-server-counter]',
      onTick: updateCase360Counter,
    }) || null;
    root.querySelectorAll('[data-case360-tab]').forEach(button => button.addEventListener('click', () => {
      root.querySelectorAll('[data-case360-tab]').forEach(item => {
        item.classList.toggle('active', item === button);
        item.setAttribute('aria-selected', String(item === button));
      });
      root.querySelectorAll('[data-case360-panel]').forEach(panel => { panel.hidden = panel.dataset.case360Panel !== button.dataset.case360Tab; });
      if (button.dataset.case360Tab === 'documents') {
        loadCase360Documents(documents, root.querySelector('[data-case360-documents]'));
      }
    }));
    root.querySelectorAll('[data-related-farmer]').forEach(button => button.addEventListener('click', () => {
      window.location.assign('/portal/cases/' + encodeURIComponent(button.dataset.relatedFarmer) + '/');
    }));
    const correctionForm = root.querySelector('.case360-correction-form');
    const correctionCounty = correctionForm?.querySelector('[data-case-correction-field="county"]');
    const correctionConstituency = correctionForm?.querySelector('[data-case-correction-field="sub_county"]');
    if (correctionCounty && correctionConstituency) {
      let locationRequest = 0;
      let locationTouched = false;
      const loadCorrectionLocations = async (county, constituency) => {
        const version = ++locationRequest;
        const query = new URLSearchParams({ branch: sections.intake?.branch || '', county });
        const { ok, data: options } = await deps.apiFetch(`/location-options/?${query.toString()}`);
        if (version !== locationRequest || !correctionForm.isConnected) return;
        if (!ok || !options?.ok) {
          deps.showToast(options?.error || 'Could not load location choices.', 'error');
          return;
        }
        replaceLocationOptions(correctionCounty, options.counties, county, 'Choose county');
        replaceLocationOptions(correctionConstituency, options.sub_counties, constituency, 'Choose constituency');
        // A legacy value may not be in today's catalogue. Keep it visible so
        // an unrelated Case History correction never clears it implicitly.
        if (county && !correctionCounty.value) {
          correctionCounty.add(new Option(county, county, true, true));
        }
        if (constituency && !correctionConstituency.value) {
          correctionConstituency.add(new Option(constituency, constituency, true, true));
        }
        if (!locationTouched) {
          correctionCounty.dataset.originalValue = correctionCounty.value;
          correctionConstituency.dataset.originalValue = correctionConstituency.value;
        }
      };
      correctionCounty.addEventListener('change', () => {
        locationTouched = true;
        loadCorrectionLocations(correctionCounty.value, '');
      });
      correctionConstituency.addEventListener('change', () => { locationTouched = true; });
      loadCorrectionLocations(correctionCounty.value, correctionConstituency.value);
    }
    const correctionToggle = root.querySelector('.case360-edit-toggle');
    const viewContent = root.querySelector('.case360-view-content');
    const setCorrectionMode = enabled => {
      if (!correctionForm || !correctionToggle || !viewContent) return;
      correctionForm.hidden = !enabled;
      viewContent.hidden = enabled;
      root.classList.toggle('case360-editing', enabled);
      correctionToggle.classList.toggle('active', enabled);
      correctionToggle.querySelector('span').textContent = enabled ? 'View' : 'Edit';
      correctionToggle.setAttribute('aria-label', enabled ? 'Return to view mode' : 'Edit case fields');
      correctionToggle.title = enabled ? 'Return to view mode' : 'Edit case fields';
      if (enabled) correctionForm.querySelector('input')?.focus();
    };
    correctionToggle?.addEventListener('click', () => setCorrectionMode(correctionForm?.hidden !== false));
    correctionForm?.querySelector('.case360-correction-cancel')?.addEventListener('click', () => setCorrectionMode(false));
    correctionForm?.addEventListener('submit', async event => {
      event.preventDefault();
      const submit = correctionForm.querySelector('button[type="submit"]');
      const values = {};
      correctionForm.querySelectorAll('[data-case-correction-field]').forEach(input => {
        if (input.value !== input.dataset.originalValue) values[input.dataset.caseCorrectionField] = input.value;
      });
      if (!Object.keys(values).length) {
        deps.showToast('Change at least one field before saving.', 'info');
        return;
      }
      const reason = correctionForm.querySelector('[data-case-correction-reason]')?.value?.trim() || '';
      if (!reason) { deps.showToast('Enter a correction reason for the audit timeline.', 'error'); return; }
      deps.setButtonLoading?.(submit, true, 'Saving');
      try {
        const farmerId = documents.farmer_id || state().selectedFarmer?.id;
        const requestId = window.crypto?.randomUUID?.() || `case-correction-${Date.now()}`;
        const response = await deps.apiFetch('/farmers/' + encodeURIComponent(farmerId) + '/correction/', {
          method: 'POST',
          body: JSON.stringify({ values, reason, expected_revision: data.correction?.workflow_revision, request_id: requestId }),
          headers: { 'X-Request-ID': requestId },
        });
        if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'The case correction could not be saved.');
        deps.showToast('Case correction saved and added to the timeline.', 'success');
        renderCase360(response.data.case360, root);
      } catch (error) {
        deps.showToast(error.message || 'The case correction could not be saved.', 'error');
      } finally {
        deps.setButtonLoading?.(submit, false);
      }
    });
  }

  async function loadCase360(farmer) {
    const root = el('case360');
    if (!root) return;
    root.hidden = false;
    root.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    if (farmer.case360) return renderCase360(farmer.case360);
    try {
      const response = await deps.apiFetch('/farmers/' + farmer.id + '/');
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Could not load Case 360.');
      renderCase360(response.data.case360);
    } catch (error) {
      root.innerHTML = `<div class="batch-warning">${deps.escapeHtml(error.message || 'Could not load Case 360.')}</div>`;
    }
  }

  function waitIcon(status) {
    const icon = {
      'Pending Visit':'map-pin', 'Awaiting JBL Visit':'map-pin', 'JBL Visit Rescheduled':'calendar-clock',
      'Awaiting Credit Analysis':'file-search', 'Awaiting Head of Rural Review':'clipboard-check',
      'Installation in Progress':'wrench', 'Installed — Awaiting Commissioning':'clipboard-check',
      'Awaiting signed order':'file-signature', 'Ready for Order':'clipboard-list',
    }[status];
    return icon ? `<i class="portal-wait" data-lucide="${icon}" aria-hidden="true"></i>` : '';
  }

  function returnNotice(reason) {
    return reason ? `<section class="batch-warning portal-return"><strong>Returned for review</strong><p>${deps.escapeHtml(reason)}</p></section>` : '';
  }

  function summaryFields(farmer, mode) {
    const product = farmer.payment_terms?.package?.name || farmer.product_terms?.product_name || farmer.payment_product;
    const common = [
      ['National ID', deps.fmt(farmer.national_id)],
      ['Phone', `<span data-miniapp-phone>${deps.escapeHtml(farmer.primary_phone || '-')}</span>`],
    ];
    const byMode = {
      jbl_visit: [
        ...(farmer.jbl_visit_status === 'Rescheduled' ? [['Next Visit', farmer.next_visit_date ? deps.fmtDate(farmer.next_visit_date) : 'Not set']] : []),
        ['HBG Visit Date', deps.fmtDate(farmer.hbg_visit_date || farmer.sign_date)],
        ['HB Sales Person', deps.fmt(farmer.hb_sales_person)],
      ],
      credit: [
        ['JBL Visit', deps.fmtDate(farmer.jbl_visit_date)],
        ['JBL Officer', deps.fmt(farmer.jbl_officer)],
        ['JBL Status', jblStatusLabel(farmer)],
      ],
      final_review: [
        ['Credit Decision', deps.fmt(farmer.credit_decision_label || farmer.credit_decision)],
        ['IMAB Created', deps.fmt(farmer.imab_created)],
        ['Customer No.', deps.fmt(farmer.customer_no)],
      ],
      requisition: [
        ['Final Decision', deps.fmt(farmer.final_decision)],
        ['Customer No.', deps.fmt(farmer.customer_no)],
        ['Current Order No.', deps.fmt(farmer.order_number)],
      ],
    };
    if (farmer.branch) common.push(['Branch', deps.escapeHtml(farmer.branch)]);
    if (product) common.push(['Product', deps.escapeHtml(product)]);
    return common.concat(byMode[mode] || []);
  }

  function farmerInitials(name) {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return 'JB';
    return `${parts[0][0] || ''}${parts.length > 1 ? parts[parts.length - 1][0] || '' : ''}`.toUpperCase();
  }

  function openFarmerSheet(farmer, mode) {
    if (mode === 'jbl_visit' && !farmer.is_new_jbl_lead && farmer.deposit?.deposit_hold) {
      deps.showToast(farmer.deposit.reason || 'Awaiting HB deposit. This case unlocks when KES 5,000 is recorded.', 'error');
      return;
    }
    state().selectedFarmer = farmer;
    state().activeMode = mode;
    const isNewLead = Boolean(farmer.is_new_jbl_lead);
    activeVoiceAttempt = null;
    Object.keys(acceptedVoiceAttempts).forEach(key => delete acceptedVoiceAttempts[key]);

    const sheetOverlay = el('sheet-overlay');
    const isJblVisit = mode === 'jbl_visit';
    const isOperationalDetail = ['jbl_visit', 'credit', 'final_review', 'deferred'].includes(mode);
    sheetOverlay?.classList.toggle('jbl-visit-sheet', isJblVisit);
    sheetOverlay?.classList.toggle('credit-analysis-sheet', mode === 'credit');
    sheetOverlay?.classList.toggle('final-review-sheet', mode === 'final_review');
    sheetOverlay?.classList.toggle('operational-detail-sheet', isOperationalDetail);
    el('sheet-name').textContent = isNewLead ? 'Create and visit' : displayName(farmer.customer_name || 'Unknown Farmer');
    const location = deps.locationText(farmer);
    el('sheet-sub').textContent = isNewLead ? 'Add customer details, then log the first JBL visit.' : (location !== '-' ? location : '');
    if (!isNewLead && location === '-' && farmer.primary_phone) el('sheet-sub').innerHTML = `<span data-miniapp-phone>${deps.escapeHtml(farmer.primary_phone)}</span>`;
    const navigation = el('sheet-navigation');
    if (navigation) navigation.hidden = !isOperationalDetail;
    const backButton = el('sheet-back');
    if (backButton) {
      const backLabels = { jbl_visit: 'Visits', credit: 'Credit', final_review: 'Reviews', deferred: 'Revisit Cases' };
      const label = backButton.querySelector('span');
      if (label) label.textContent = backLabels[mode] || 'Back';
      backButton.setAttribute('aria-label', `Back to ${backLabels[mode] || 'queue'}`);
    }
    const headerState = el('sheet-header-state');
    if (headerState) {
      headerState.textContent = isNewLead ? '' : mode === 'deferred' ? farmer.workflow_state === 'legacy_review' ? 'Legacy review' : farmer.workflow_state === 'rejected' ? 'Rejected' : 'Paused' : isOperationalDetail ? 'Autosave on' : '';
      headerState.dataset.state = '';
    }
    const avatar = el('sheet-avatar');
    if (avatar) {
      avatar.hidden = !isOperationalDetail || isNewLead;
      avatar.textContent = isOperationalDetail && !isNewLead ? farmerInitials(farmer.customer_name) : '';
    }
    const headerStatus = el('sheet-header-status');
    if (headerStatus) {
      const statusByMode = {
        jbl_visit: jblStatusLabel(farmer),
        credit: farmer.credit_decision || 'Pending',
        final_review: farmer.final_decision || 'Under Review',
        deferred: farmer.workflow_state === 'legacy_review' ? 'Legacy review' : farmer.workflow_state === 'rejected' ? 'Rejected' : farmer.workflow_state === 'withdrawn' ? 'Withdrawn' : farmer.reappraisal_required ? 'Reappraisal required' : 'Deferred',
      };
      headerStatus.hidden = !isOperationalDetail || isNewLead;
      const stage = farmer.current_pipeline_state || {jbl_visit:'Awaiting JBL Visit',credit:'Awaiting Credit Analysis',
        final_review:'Awaiting Head of Rural Review'}[mode];
      headerStatus.innerHTML = headerStatus.hidden ? '' : waitIcon(stage) + deps.escapeHtml(
        mode === 'deferred' || farmer.workflow_state === 'legacy_review' ? statusByMode[mode] : stage);
      const ref = el('sheet-navigation')?.querySelector('.portal-case-ref');
      ref?.remove();
      if (farmer.case_reference && !isNewLead && isOperationalDetail) {
        const reference = document.createElement('strong');
        reference.className = 'portal-case-ref';
        reference.textContent = farmer.case_reference;
        headerState?.before(reference);
      }
    }
    if (el('sheet-close')) el('sheet-close').hidden = isOperationalDetail;

    const infoFields = summaryFields(farmer, mode);

    const mediaCount = Number(farmer.jbl_media_count || 0);
    el('sheet-info').hidden = isNewLead;
    el('sheet-info').innerHTML = isNewLead ? '' : infoFields.map(([label, value]) => {
      const isJblStatus = label === 'JBL Status' && mode === 'credit';
      const statusClass = isJblStatus ? ' info-row-credit-status' : '';
      return `<li class="info-row${statusClass}"><span class="ir-label">${deps.escapeHtml(label)}</span><span class="ir-value">${isJblStatus ? `<span class="visit-status-pill">${value}</span>` : value}</span></li>`;
    }).join('');
    const mediaSection = el('sheet-client-media');
    if (mediaSection) {
      const canViewMedia = hasCapability('portal.jbl_media.view') && mediaCount >= 1;
      const isCompactOperationsMode = ['jbl_visit', 'credit'].includes(mode);
      const compactMediaLabel = `${mediaCount} Media File${mediaCount === 1 ? '' : 's'}`;
      const fullMediaLabel = `View ${mediaCount} media file${mediaCount === 1 ? '' : 's'}`;
      const collapsedMediaLabel = isCompactOperationsMode ? compactMediaLabel : fullMediaLabel;
      const expandedMediaLabel = `Client Media (${mediaCount})`;
      const mediaIcon = isCompactOperationsMode ? 'paperclip' : 'image';
      document.querySelector('.sheet-quick-actions')?.classList.toggle('has-client-media', canViewMedia);
      mediaSection.hidden = !canViewMedia;
      mediaSection.innerHTML = canViewMedia
        ? `<button type="button" class="btn btn-secondary sheet-client-media-toggle" id="btn-view-client-media" aria-expanded="false" data-collapsed-label="${collapsedMediaLabel}" data-expanded-label="${expandedMediaLabel}"><i data-lucide="${mediaIcon}" aria-hidden="true"></i><span class="sheet-action-label">${collapsedMediaLabel}</span></button><div id="final-client-media" class="media-links client-media-links" hidden></div>`
        : '';
      el('btn-view-client-media')?.addEventListener('click', () => toggleClientMedia(farmer.id));
    }
    sheetOverlay?.classList.remove('client-media-open');
    const caseToggle = el('case360-toggle');
    caseToggle.innerHTML = `<i data-lucide="history" aria-hidden="true"></i><span>${['jbl_visit', 'credit'].includes(mode) ? 'Case History' : 'Open Case History'}</span>`;
    const historySource = {jbl_visit:'jbl',credit:'credit',final_review:'final',deferred:'deferred',requisition:'requisition'}[mode] || 'all';
    caseToggle.href = `/portal/cases/${encodeURIComponent(farmer.id)}/?from=${historySource}`;
    caseToggle.hidden = isNewLead || !hasCapability('portal.case.read');
    const quickActions = document.querySelector('.sheet-quick-actions');
    if (quickActions) quickActions.hidden = isNewLead;
    caseToggle.onclick = event => {
      if (window.PortalCaseNavigation?.canOpen?.(caseToggle.href)) {
        event.preventDefault();
        // The inspection detour retains this exact form and its attachments.
        // Starting a draft write here would block our own navigation guard.
        window.PortalCaseNavigation.open(caseToggle.href);
        return;
      }
      if (window.MiniAppUtils?.canNavigatePage?.(caseToggle.href) === false) { event.preventDefault(); return; }
      // Save recoverable fields before ordinary document navigation. Attachments
      // remain local and the shared navigation guard handles discard approval.
      if (mode === 'jbl_visit') saveJblVisitDraft(farmer, { immediate: true });
      if (WORKFLOW_DRAFT_CONFIG[mode]) saveWorkflowDraft(farmer, mode, { immediate: true });
    };

    const formEl = el('sheet-form');
    const footerEl = el('sheet-footer');
    formEl.oninput = null;
    formEl.onchange = null;
    window.MiniAppUtils?.bindAccessibleForm?.(formEl)?.dispose();
    formEl.innerHTML = '';
    footerEl.innerHTML = '';
    el('sheet-gate-warning').style.display = 'none';

    const writeCapability = MODE_WRITE_CAPABILITIES[mode];
    window.PortalLegacyCapabilities = ['portal.case.correct'].filter(hasCapability);
    const needsConfirmation = farmer.legacy && (farmer.workflow_state === 'legacy_review'
      || (farmer.legacy.continuation_confirmed === false
        && !(mode === 'jbl_visit' && farmer.legacy.direct_visit_allowed)));
    if (needsConfirmation) {
      if (headerState) headerState.textContent = 'Legacy review';
      window.PortalLegacy?.confirmation(farmer, formEl, footerEl, () => {
        const stage = el('legacy-next-state')?.value;
        closeSheet({saveDraft: false});
        if (stage === 'jbl_visit' && canUpdateMode('jbl_visit', MODE_WRITE_CAPABILITIES.jbl_visit)) {
          return deps.openCurrentFarmerSheet(farmer, 'jbl_visit');
        }
        return window.PortalAppShell.navigateUrl('/portal/cases/' + encodeURIComponent(farmer.id) + '/?from=' + encodeURIComponent(state().activePage || 'deferred'));
      });
    } else if (writeCapability && !canUpdateMode(mode, writeCapability)) {
      formEl.innerHTML = '<div class="field-help">Your role can view this case but is not assigned to update this workflow stage.</div>';
    } else if (mode === 'jbl_visit') {
      stopJblLiveCamera();
      resetJblMediaSelections();
      formEl.innerHTML = buildJblForm(farmer);
      wireDecisionReasonFields('jbl');
      footerEl.innerHTML = '<button class="primary" id="btn-submit-jbl" data-main-action="Log JBL Visit">Log JBL Visit</button>';
      el('btn-submit-jbl').addEventListener('click', submitJblVisit);
      wireJblDateInput();
      wireJblDateInput('jbl-next-visit-date');
      wireGpsButton();
      wireJblVisitMedia(farmer);
      el('jbl-status')?.addEventListener('change', () => updateJblOutcomeRequirements({ changed: true }));
      el('jbl-visit-occurred')?.addEventListener('change', () => updateJblOutcomeRequirements());
      updateJblOutcomeRequirements({ changed: true });
      if (!isNewLead) wireJblVisitDraft(farmer);
      wireJblLocationFields(farmer);
      if (isNewLead) {
        el('jbl-new-lead-hb-deposit')?.addEventListener('input', updateOfficeDepositHold);
        updateOfficeDepositHold();
      }
      wireVoiceWidget('jbl_visit_comment');
      if (!isNewLead) sessionStorage.setItem(JBL_ACTIVE_DRAFT_KEY, farmer.id);
    } else if (mode === 'credit') {
      formEl.innerHTML = buildCreditForm(farmer);
      footerEl.innerHTML = '<button class="primary" id="btn-submit-credit" data-main-action="Set Credit Decision">Set Credit Decision</button>';
      el('btn-submit-credit').addEventListener('click', submitCreditDecision);
      wireCreditImabFields();
      wireDecisionReasonFields('credit');
      wireWorkflowDraft(farmer, mode);
      wireVoiceWidget('credit_decision_comment');
    } else if (mode === 'final_review') {
      formEl.innerHTML = buildFinalReviewForm(farmer);
      footerEl.innerHTML = '<button class="primary" id="btn-submit-final" data-main-action="Save Final Review">Save Final Review</button>';
      el('btn-submit-final').addEventListener('click', submitFinalDecision);
      wireDecisionReasonFields('final');
      wireFinalCommentShortcut();
      wireFinalRepaymentFields(farmer);
      wireWorkflowDraft(farmer, mode);
      wireVoiceWidget('final_decision_comment');
    } else if (mode === 'deferred') {
      const rejected = farmer.workflow_state === 'rejected';
      const withdrawn = farmer.workflow_state === 'withdrawn';
      const next = {
        jbl_visit: ['jbl_visit', 'Log visit', 'portal.jbl_visit.write'],
        credit: ['credit', 'Review credit', 'portal.credit.write'],
        final: ['final_review', 'Review decision', 'portal.final_review.write'],
      }[farmer.deferred_stage];
      const guidance = rejected || withdrawn ? 'View the decision and its reason in Case History.' : farmer.reappraisal_required ? 'Ask Operations to commit a fresh FarmUp appraisal for this existing unit. JBL must then log a new visit before credit or final review.'
          : next && canUpdateMode(next[0], next[2]) ? 'Review the case and complete the existing stage action below.'
            : 'Your role can inspect this case. The responsible team must complete the next action.';
      formEl.innerHTML = revisitSummary(farmer, guidance);
      if (!withdrawn && !rejected && farmer.reappraisal_required && hasCapability('portal.farmup.commit')) {
        const button = document.createElement('button');
        button.className = 'primary'; button.textContent = 'Open FarmUp';
        button.onclick = () => { closeSheet({ saveDraft: false }); window.PortalAppShell?.navigateUrl?.('/portal/s/farmup/'); };
        button.dataset.mainAction = button.textContent;
        footerEl.appendChild(button);
      } else if (!withdrawn && !rejected && !farmer.reappraisal_required && next && canUpdateMode(next[0], next[2])) {
        const button = document.createElement('button');
        button.className = 'primary';
        button.textContent = button.dataset.mainAction = next[1];
        button.onclick = () => deps.openCurrentFarmerSheet({ id: farmer.id }, next[0]);
        footerEl.appendChild(button);
      }
    } else if (mode === 'requisition') {
      formEl.innerHTML = buildRequisitionBatchNotice();
    }
    if (!isNewLead && !needsConfirmation) {
      formEl.insertAdjacentHTML('beforeend', withdrawalMarkup(farmer));
      wireWithdrawal(formEl, farmer);
      window.PortalLaf?.mount({farmer, mode, root: formEl, apiFetch: deps.apiFetch,
        onChange: values => {
          if (mode !== 'jbl_visit') return;
          updateJblRepaymentFields();
          const amount = values?.monthly_instalment ?? values?.monthly_installment;
          if (amount && el('jbl-instalment') && !el('jbl-instalment').value && !el('jbl-no-instalment').checked) {
            el('jbl-instalment').value = amount;
            updatePackageOptions(false);
          }
        }});
    }
    if (!isNewLead && isOperationalDetail) {
      const credit = farmer.approvals?.credit;
      const creditNote = mode === 'final_review' && credit?.decision === farmer.credit_decision
        && !['invalidated','expired'].includes(credit?.state) ? credit?.comment : '';
      const visitNote = ['final_review','credit'].includes(mode) ? farmer.jbl_visit_comment : '';
      const notes = [creditNote && caseNotice('Credit comment', deps.escapeHtml(creditNote)),
        visitNote && caseNotice('JBL visit comment', deps.escapeHtml(visitNote))].filter(Boolean).join('');
      formEl.insertAdjacentHTML('afterbegin', returnNotice(farmer.return_reason) + notes);
    }
    sheetOverlay?.classList.add('open');
    window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'), {
      validate: portalFormErrors,
      resolveField: field => [...document.querySelectorAll('[data-jbl-field]')]
        .find(node => node.dataset.jblField === field)?.querySelector('input:not([type="hidden"]),select,textarea,button'),
    })?.clear();
    const lat = parseFloat(farmer.latitude);
    const lng = parseFloat(farmer.longitude);
    // Leaflet measures its container when it is created. The sheet is hidden
    // until this point, so initialize after opening and invalidate on the next
    // frame to avoid intermittent blank maps in Telegram WebView.
    if (!isNaN(lat) && !isNaN(lng)) {
      window.requestAnimationFrame(() => {
        if (!el('sheet-overlay')?.classList.contains('open')) return;
        const leafletReady = window.MiniAppAssetLoader?.loadLeaflet?.() || Promise.resolve();
        leafletReady
          .then(() => {
            if (el('sheet-overlay')?.classList.contains('open')) initMap(lat, lng);
          })
          .catch(() => initMap(lat, lng));
      });
    } else {
      destroyMap();
    }
    if (window.lucide) window.lucide.createIcons();
  }

  function portalMarkerIcon() {
    return L.divIcon({
      className: 'portal-map-marker',
      html: '<i data-lucide="map-pin" aria-hidden="true"></i>',
      iconSize: [30, 36],
      iconAnchor: [15, 36],
      popupAnchor: [0, -32],
    });
  }

  function initMap(lat, lng) {
    const mapContainer = el('sheet-map-container');
    if (!mapContainer) return;
    const sameLocation = currentMapLocation?.lat === lat && currentMapLocation?.lng === lng;
    currentMapLocation = { lat, lng };
    // The visit workspace confirms capture with compact coordinates beside
    // the GPS action. Avoid constructing an off-screen Leaflet map there.
    if (state().activeMode === 'jbl_visit') {
      mapContainer.style.display = 'none';
      return;
    }
    mapContainer.style.display = 'block';
    const mapLink = el('sheet-map-link');
    const mapMeta = el('sheet-map-meta');
    const mapTitle = mapContainer.querySelector('.sheet-map-heading strong');
    const isOperationalSummary = state().activeMode !== 'jbl_visit';
    mapContainer.classList.toggle('credit-gps-summary', state().activeMode === 'credit');
    mapContainer.classList.toggle('operational-gps-summary', isOperationalSummary);
    if (mapTitle) mapTitle.textContent = isOperationalSummary ? 'Recorded GPS' : 'Recorded location';
    if (mapMeta) mapMeta.textContent = `GPS: ${lat.toFixed(6)}, ${lng.toFixed(6)}`;
    if (mapLink) {
      mapLink.href = `https://www.google.com/maps?q=${encodeURIComponent(`${lat},${lng}`)}`;
      mapLink.hidden = false;
    }
    const basemaps = state().cartoBasemaps || {};
    // The labelled street style retains buildings/places at review zooms;
    // the dark overview style deliberately suppresses this useful detail.
    const tileUrl = basemaps.light_url;
    if (!window.L || !basemaps.enabled || !tileUrl) {
      mapContainer.classList.add('map-unavailable');
      if (mapInstance) {
        mapInstance.remove();
        mapInstance = null;
        mapMarker = null;
      }
      const fallback = el('sheet-map-fallback');
      if (fallback) fallback.hidden = false;
      return;
    }

    const attribution = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; <a href="https://carto.com/attributions">CARTO</a>';
    const showMapFallback = () => {
      mapContainer.classList.add('map-unavailable');
      const fallback = el('sheet-map-fallback');
      if (fallback) fallback.hidden = false;
    };
    const hideMapFallback = () => {
      mapContainer.classList.remove('map-unavailable');
      const fallback = el('sheet-map-fallback');
      if (fallback) fallback.hidden = true;
    };

    if (!mapInstance) {
      mapContainer.classList.remove('map-unavailable');
      mapInstance = L.map('sheet-map', { zoomControl: false, attributionControl: true }).setView([lat, lng], 18);
      const zoom = L.control({position: 'topleft'});
      zoom.onAdd = () => {
        const controls = L.DomUtil.create('div', 'portal-map-zoom');
        L.DomEvent.disableClickPropagation(controls);
        for (const [label, icon, delta] of [['Zoom in', 'plus', 1], ['Zoom out', 'minus', -1]]) {
          const button = document.createElement('button');
          button.type = 'button'; button.className = 'map-refresh-button';
          button.title = label; button.setAttribute('aria-label', label);
          button.innerHTML = `<i data-lucide="${icon}" aria-hidden="true"></i>`;
          button.onclick = () => mapInstance.setZoom(mapInstance.getZoom() + delta);
          controls.append(button);
        }
        return controls;
      };
      zoom.addTo(mapInstance);
      mapInstance.on('popupopen', event => {
        const close = event.popup.getElement()?.querySelector('.leaflet-popup-close-button');
        if (close) close.innerHTML = '<i data-lucide="x" aria-hidden="true"></i>';
        window.lucide?.createIcons();
      });
      const tiles = L.tileLayer(tileUrl, { attribution, maxZoom: 20 }).addTo(mapInstance);
      // Leaflet emits load after failed tiles too; retain the visible recovery link.
      let tilesFailed = false;
      tiles.on('loading', () => { tilesFailed = false; });
      tiles.on('tileerror', () => { tilesFailed = true; showMapFallback(); });
      tiles.on('load', () => { if (!tilesFailed) hideMapFallback(); });
      mapMarker = L.marker([lat, lng], { icon: portalMarkerIcon(), title: 'Recorded location', alt: 'Recorded location' }).addTo(mapInstance).bindPopup(`Recorded location<br><small>${lat.toFixed(6)}, ${lng.toFixed(6)}</small>`);
    } else {
      if (!sameLocation) mapInstance.setView([lat, lng], 18);
      mapInstance.eachLayer(layer => {
        if (layer instanceof L.TileLayer) layer.setUrl(tileUrl);
      });
      if (mapMarker) mapMarker.setLatLng([lat, lng]);
      else mapMarker = L.marker([lat, lng], { icon: portalMarkerIcon(), title: 'Recorded location', alt: 'Recorded location' }).addTo(mapInstance);
      mapMarker.bindPopup(`Recorded location<br><small>${lat.toFixed(6)}, ${lng.toFixed(6)}</small>`);
    }

    setTimeout(() => {
      if (mapInstance) mapInstance.invalidateSize();
    }, 100);
    window.requestAnimationFrame(() => mapInstance?.invalidateSize());
    window.lucide?.createIcons();
  }

  function destroyMap() {
    const mapContainer = el('sheet-map-container');
    if (mapContainer) {
      mapContainer.style.display = 'none';
      mapContainer.classList.remove('map-unavailable', 'credit-gps-summary', 'operational-gps-summary');
    }
    const mapLink = el('sheet-map-link');
    if (mapLink) mapLink.hidden = true;
    const fallback = el('sheet-map-fallback');
    if (fallback) fallback.hidden = true;
    currentMapLocation = null;
  }

  function refreshMap() {
    if (!currentMapLocation) return;
    const { lat, lng } = currentMapLocation;
    const fallback = el('sheet-map-fallback');
    if (!state().cartoBasemaps?.enabled) {
      if (fallback) fallback.hidden = false;
      return;
    }
    if (fallback) fallback.hidden = true;
    if (mapInstance) {
      mapInstance.invalidateSize(true);
      mapInstance.eachLayer(layer => {
        if (layer instanceof window.L.TileLayer) layer.redraw();
      });
    } else {
      initMap(lat, lng);
    }
  }

  function localIsoDate() {
    const now = new Date();
    const year = now.getFullYear();
    const month = String(now.getMonth() + 1).padStart(2, '0');
    const day = String(now.getDate()).padStart(2, '0');
    return `${year}-${month}-${day}`;
  }

  function displayDateFromIso(value) {
    const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    return match ? `${match[3]}/${match[2]}/${match[1]}` : '';
  }

  function isoDateFromDisplay(value) {
    const match = String(value || '').trim().match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    if (!match) return '';
    const year = match[3];
    const iso = `${year}-${match[2]}-${match[1]}`;
    const parsed = new Date(Number(year), Number(match[2]) - 1, Number(match[1]));
    if (
      Number.isNaN(parsed.getTime())
      || parsed.getFullYear() !== Number(year)
      || parsed.getMonth() + 1 !== Number(match[2])
      || parsed.getDate() !== Number(match[1])
    ) return '';
    return iso;
  }

  function syncJblDateControls(isoValue, id = 'jbl-date') {
    const iso = String(isoValue || '');
    const value = el(id);
    const display = el(id + '-display');
    const picker = el(id + '-picker');
    if (value) value.value = iso;
    if (picker) picker.value = iso;
    if (display) display.value = displayDateFromIso(iso);
  }

  function commitJblDisplayDate({ showError = false, id = 'jbl-date' } = {}) {
    const display = el(id + '-display');
    const value = el(id);
    if (!display || !value) return false;
    const iso = isoDateFromDisplay(display.value);
    const minimum = el(id + '-picker')?.min || '';
    const maximum = el(id + '-picker')?.max || '';
    if (!iso || (minimum && iso < minimum) || (maximum && iso > maximum)) {
      value.value = '';
      if (showError) {
        const range = minimum && maximum
          ? `${displayDateFromIso(minimum)} to ${displayDateFromIso(maximum)}`
          : minimum ? `on or after ${displayDateFromIso(minimum)}` : `on or before ${displayDateFromIso(maximum)}`;
        deps.showToast(`Enter the visit date as dd/mm/yyyy within ${range}.`, 'error');
        display.focus();
      }
      return false;
    }
    syncJblDateControls(iso, id);
    return true;
  }

  function calendarIcon() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
  }

  function wireJblDateInput(id = 'jbl-date') {
    const display = el(id + '-display');
    const picker = el(id + '-picker');
    const open = el(id + '-open');
    if (!display || !picker || !open) return;
    display.addEventListener('input', () => {
      commitJblDisplayDate({ id });
    });
    // Keep entry interruption-free. Full date validation and visible errors
    // belong to the explicit Log JBL Visit submission path.
    display.addEventListener('blur', () => commitJblDisplayDate({ showError: false, id }));
    picker.addEventListener('change', () => {
      if (picker.value) syncJblDateControls(picker.value, id);
    });
    open.addEventListener('click', () => {
      try {
        if (typeof picker.showPicker === 'function') picker.showPicker();
        else picker.click();
      } catch (_error) {
        picker.click();
      }
    });
  }

  let savedJblOutcomeSubmission = null;

  function buildJblForm(farmer) {
    savedJblOutcomeSubmission = null;
    const today = state().businessDate || localIsoDate();
    const hbgVisitDate = farmer.hbg_visit_date || '';
    const defaultVisitDate = farmer.jbl_visit_date || today;
    const statusOptions = [...new Set([...state().metaStatuses, ...(canWithdraw(farmer) ? ['Withdrawn'] : [])])].filter(status => status !== 'JBL to Schedule Visit').map(status =>
      `<option value="${deps.escapeHtml(status)}"${farmer.jbl_visit_status === status ? ' selected' : ''}${farmer.deposit?.deposit_hold && JBL_FORWARD_VISIT_STATUSES.has(status) ? ' disabled' : ''}>${deps.escapeHtml(status)}</option>`
    ).join('');
    const catalogCounties = state().metaLocationCatalog?.counties || (state().metaCounties || []).map(name => ({ code: name, name }));
    const selectedCounty = String(farmer.county_ref_code || farmer.county || '').toLowerCase();
    const countyOptions = catalogCounties.map(county =>
      `<option value="${deps.escapeHtml(county.code)}"${[county.code, county.name].map(value => String(value || '').toLowerCase()).includes(selectedCounty) ? ' selected' : ''}>${deps.escapeHtml(county.name)}</option>`
    ).join('');
    const legacySubCounty = farmer.sub_county
      ? `<option value="${deps.escapeHtml(farmer.sub_county)}" selected>${deps.escapeHtml(farmer.sub_county)}</option>`
      : '';
    const maximumMediaFiles = Number(state().jblVisitMediaMaxFiles || 6);
    const canWriteMedia = hasCapability('portal.jbl_media.write');
    const mediaFields = canWriteMedia ? `
      <p class="jbl-evidence-help">Upload one complete PDF or image per document, or use the camera for separate sides/pages.</p>
      <div class="jbl-media-grid">
        ${jblDocumentMarkup('CLIENT_ID', 'Client ID')}
        ${jblDocumentMarkup('LAF', 'LAF')}
        ${jblMediaCategoryMarkup({
          category: 'JBL_VISIT_PHOTO', title: 'Supporting Photos',
          pickerId: 'jbl-visit-photo-media', cameraId: 'jbl-visit-photo-camera',
          accept: 'image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp',
        })}
      </div>
      <small class="jbl-media-limit-help" id="jbl-media-budget">Up to ${maximumMediaFiles} supporting photos, plus both documents. ${Math.round(Number(state().jblVisitMediaMaxTotalBytes || 40 * 1024 * 1024) / (1024 * 1024))} MB combined.</small>
      ${farmer.jbl_media_count ? `<small class="jbl-existing-media-help">${farmer.jbl_media_count} existing media file${farmer.jbl_media_count === 1 ? '' : 's'} on this visit record.</small>` : ''}` : '';
    const isNewLead = Boolean(farmer.is_new_jbl_lead);
    const newLeadFields = isNewLead ? `
      <p class="jbl-section-label">Lead details</p>
      <div class="form-section form-grid jbl-details-grid jbl-new-lead-fields">
        <div class="form-row" data-jbl-field="customer_name"><label>Customer name <span class="required-marker" aria-hidden="true">*</span></label><input id="jbl-new-lead-name" type="text" maxlength="255" autocomplete="name" placeholder="Full name"><small class="jbl-field-error" data-error-message-for="customer_name"></small></div>
        <div class="form-row" data-jbl-field="national_id"><label>National ID <span class="required-marker" aria-hidden="true">*</span></label><input id="jbl-new-lead-id" type="text" inputmode="numeric" maxlength="9" autocomplete="off" placeholder="1 to 9 digits"><small class="jbl-field-error" data-error-message-for="national_id"></small></div>
        <div class="form-row" data-jbl-field="primary_phone"><label>Primary mobile number <span class="required-marker" aria-hidden="true">*</span></label><input id="jbl-new-lead-phone" type="tel" inputmode="tel" maxlength="20" autocomplete="tel" placeholder="e.g. 0712 345 678"><small class="jbl-field-error" data-error-message-for="primary_phone"></small></div>
        <div class="form-row" data-jbl-field="deposit_paid_hbg"><label>HB deposit paid <small>Optional</small></label><input id="jbl-new-lead-hb-deposit" type="text" inputmode="decimal" maxlength="16" placeholder="KES amount"><small class="jbl-field-error" data-error-message-for="deposit_paid_hbg"></small></div>
        <div class="form-row form-row-wide" data-jbl-field="hb_sales_person"><label>HB sales person <small>Optional</small></label><input id="jbl-new-lead-hb-sales-person" type="text" maxlength="255" placeholder="Name"><small class="jbl-field-error" data-error-message-for="hb_sales_person"></small></div>
      </div>` : '';
    return `
      <section id="jbl-workflow-conflict" class="jbl-workflow-conflict" role="alert" tabindex="-1" hidden><strong>This case changed since you opened it.</strong><p id="jbl-workflow-conflict-message"></p><p>Your draft and selected files are still here. Review the latest case before retrying.</p><button type="button" id="jbl-review-latest">Review latest case and keep my draft</button></section>
      <section id="jbl-draft-conflict" class="jbl-workflow-conflict" role="alert" tabindex="-1" hidden><strong>This draft changed on another device.</strong><p>Choose which field-only draft to continue with. Files are never included.</p><div class="jbl-conflict-actions"><button type="button" id="jbl-use-local-draft">Use this device</button><button type="button" id="jbl-use-server-draft">Use saved draft</button></div></section>
      ${newLeadFields}
      <p class="jbl-section-label">Visit details</p>
      <div class="form-section form-grid jbl-details-grid">
        <div class="form-row" data-jbl-field="visit_status"><label>Outcome <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label><select id="jbl-status" aria-required="true"><option value="">- Select -</option>${statusOptions}</select><small class="jbl-field-error" data-error-message-for="visit_status"></small></div>
        <div class="form-row"><label for="jbl-visit-occurred">Physical visit</label><select id="jbl-visit-occurred"><option value="false">No - record outcome only</option><option value="true">Yes - a visit took place</option></select><small class="field-help" id="jbl-outcome-help">Choose an outcome first. Only physical visits count in visit reports.</small></div>
        <div class="form-row" data-jbl-field="next_visit_date" hidden><label for="jbl-next-visit-date-display">Next visit date <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label><div class="jbl-date-control"><input type="text" id="jbl-next-visit-date-display" inputmode="numeric" autocomplete="off" maxlength="10" placeholder="dd/mm/yyyy" value="${deps.escapeHtml(displayDateFromIso(farmer.next_visit_date))}" aria-describedby="jbl-next-visit-error"><button type="button" id="jbl-next-visit-date-open" class="jbl-date-open" aria-label="Open next visit date picker" title="Choose next visit date">${calendarIcon()}</button><input type="date" id="jbl-next-visit-date-picker" class="native-date-proxy" min="${deps.escapeHtml(today)}" value="${deps.escapeHtml(farmer.next_visit_date || '')}" tabindex="-1" aria-hidden="true"><input type="hidden" id="jbl-next-visit-date" value="${deps.escapeHtml(farmer.next_visit_date || '')}"></div><small id="jbl-next-visit-error" class="jbl-field-error" data-error-message-for="next_visit_date"></small></div>
        <div class="form-row" data-jbl-field="visit_date"><label title="JBL visits follow the HBG visit and cannot be future-dated.">Visit Date <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label><div class="jbl-date-control"><input type="text" id="jbl-date-display" inputmode="numeric" autocomplete="off" maxlength="10" placeholder="dd/mm/yyyy" aria-required="true" value="${deps.escapeHtml(displayDateFromIso(defaultVisitDate))}"><button type="button" id="jbl-date-open" class="jbl-date-open" aria-label="Open native visit date picker" title="Choose visit date">${calendarIcon()}</button><input type="date" id="jbl-date-picker" class="native-date-proxy" min="${deps.escapeHtml(hbgVisitDate)}" max="${deps.escapeHtml(today)}" value="${deps.escapeHtml(defaultVisitDate)}" tabindex="-1" aria-hidden="true"><input type="hidden" id="jbl-date" value="${deps.escapeHtml(defaultVisitDate)}"></div><small class="jbl-field-error" data-error-message-for="visit_date"></small></div>
        <div class="form-row form-row-wide" data-jbl-physical><label>Officer Name</label><input type="text" id="jbl-officer" placeholder="Your staff identity" value="${deps.escapeHtml(farmer.jbl_officer || '')}"></div>
        ${decisionReasonMarkup('jbl', false)}
        <div class="form-row" data-jbl-field="county"><label>County <span class="required-marker" aria-hidden="true">*</span></label><select id="jbl-county" required><option value="">- Select county -</option>${countyOptions}</select><small class="jbl-field-error" data-error-message-for="county"></small></div>
        <div class="form-row" data-jbl-field="sub_county"><label>Constituency <span class="required-marker" aria-hidden="true">*</span></label><select id="jbl-sub-county" required><option value="">- Select -</option>${legacySubCounty}</select><small class="jbl-field-error" data-error-message-for="sub_county"></small></div>
        <div class="form-row form-row-wide" data-jbl-field="village"><label for="jbl-village">Village / landmark <span class="required-marker" aria-hidden="true">*</span></label><input type="text" id="jbl-village" placeholder="Village or landmark" required maxlength="255" aria-describedby="jbl-village-error" value="${deps.escapeHtml(farmer.village || '')}"><small id="jbl-village-error" class="jbl-field-error" data-error-message-for="village"></small></div>
      </div>
      <p class="jbl-section-label">Comment</p>
      <section class="jbl-comment-section"><div class="jbl-comment-control"><textarea id="jbl-comment" aria-label="Comment" rows="2" placeholder="Additional notes">${deps.escapeHtml(farmer.jbl_visit_comment || '')}</textarea>${voiceWidget('jbl_visit_comment', 'jbl-comment')}</div></section>
      <section id="jbl-evidence-details" aria-labelledby="jbl-evidence-summary"><p id="jbl-evidence-summary" class="jbl-section-label">Optional evidence</p>
        <div class="jbl-support-card">
        ${canWriteMedia ? `<div class="media-upload-control">${mediaFields}</div>` : ''}
        <div class="gps-capture-row" data-jbl-field="capture_location" data-jbl-forward>
          <div class="gps-capture-summary"><span class="gps-capture-icon"><i data-lucide="map-pin" aria-hidden="true"></i></span><span><strong>GPS Location</strong><small id="gps-coords" class="field-help">Not captured yet</small></span></div>
          <button type="button" id="btn-gps" class="secondary"><span>Capture</span></button>
          <input type="hidden" id="jbl-lat" value="">
          <input type="hidden" id="jbl-lng" value="">
          <div id="jbl-location-unavailable-wrap" hidden>
            <label class="field-help" for="jbl-location-unavailable">GPS could not be captured. Explain why before forwarding.</label>
            <input type="text" id="jbl-location-unavailable" maxlength="255" placeholder="e.g. phone location was disabled">
          </div>
          <small class="jbl-field-error" data-error-message-for="capture_location"></small>
        </div>
        </div>
      </section>
      <p id="jbl-repayment-upload-hint" class="field-help" hidden>Upload the complete LAF to enter repayment terms.</p>
      <section id="jbl-repayment-section" hidden>
        <p class="jbl-section-label">Repayment Terms</p>
        <div class="form-section form-grid jbl-details-grid">
          <div class="form-row" data-jbl-field="repayment_date"><label for="jbl-repayment-day">Repayment day <span class="required-marker" aria-hidden="true">*</span></label><input type="number" id="jbl-repayment-day" min="1" max="31" step="1" inputmode="numeric" placeholder="5th or 12th" value="${deps.escapeHtml(farmer.repayment_day || '')}" disabled><small class="jbl-field-error" data-error-message-for="repayment_date"></small></div>
          <div class="form-row" data-jbl-field="repayment_tenor"><label for="jbl-repayment-tenor">Period (1–24 months) <span class="required-marker" aria-hidden="true">*</span></label><input type="number" id="jbl-repayment-tenor" min="1" max="24" step="1" inputmode="numeric" placeholder="Months" value="${deps.escapeHtml(farmer.repayment_tenor_months || '')}" disabled><small class="jbl-field-error" data-error-message-for="repayment_tenor"></small></div>
          <div class="form-row" data-jbl-field="monthly_instalment">
          <label for="jbl-instalment">Monthly instalment (KES)</label>
          <input type="number" id="jbl-instalment" inputmode="decimal" min="0.01" step="0.01" value="${deps.escapeHtml(farmer.payment_terms?.instalment || '')}">
          <small class="jbl-field-error" data-error-message-for="monthly_instalment"></small>
          </div>
          <div class="form-row"><label class="payment-check"><input type="checkbox" id="jbl-no-instalment" ${farmer.payment_terms?.not_on_laf ? 'checked' : ''}> Not on LAF</label></div>
          <div class="form-row form-row-wide"><label for="jbl-package">Payment product</label>
          <select id="jbl-package"></select><small class="field-help" id="jbl-match" aria-live="polite"></small></div>
        </div>
        <small class="field-help" id="jbl-repayment-help">Enter the agreed terms from the LAF.</small>
      </section>
      <section id="jbl-evidence-pending" class="jbl-workflow-conflict" role="status" hidden></section>
    `;
  }

  function replaceLocationOptions(select, items, selectedValue, placeholder) {
    if (!select) return;
    const selected = String(selectedValue || '').toLowerCase();
    select.replaceChildren(new Option(placeholder, ''));
    (items || []).forEach(item => {
      const option = new Option(item.name, item.code);
      option.selected = [item.code, item.name].some(value => String(value || '').toLowerCase() === selected);
      select.add(option);
    });
  }

  async function wireJblLocationFields(farmer) {
    const countySelect = el('jbl-county');
    const subCountySelect = el('jbl-sub-county');
    if (!countySelect || !subCountySelect) return;
    let requestVersion = 0;
    const sales=el('jbl-new-lead-hb-sales-person');
    let ecoCounty='';
    const applyDefault=()=>{
      if(!sales||!ecoCounty||countySelect.value||!/^(?:HB[\s._/-]*)?ECO[\s._/-]*CONSERVE(?:[\s._/-]*JAWABU)?$/i.test(sales.value.trim()))return;
      const match=Array.from(countySelect.options).find(o=>o.text.toUpperCase()===ecoCounty.toUpperCase());
      if(match){countySelect.value=match.value;countySelect.dispatchEvent(new Event('change',{bubbles:true}));}
    };
    sales?.addEventListener('input',applyDefault);
    const loadOptions = async (selectedCounty = countySelect.value, selectedSubCounty = subCountySelect.value) => {
      const version = ++requestVersion;
      const branch = farmer.branch_ref_code || farmer.branch || '';
      const query = new URLSearchParams({ branch, county: selectedCounty });
      if(sales)query.set('lead','1');
      const { ok, data } = await deps.apiFetch(`/location-options/?${query.toString()}`);
      if (version !== requestVersion || countySelect !== el('jbl-county')) return;
      if (!ok || !data?.ok) {
        deps.showToast(data?.error || 'Could not load governed location choices.', 'error');
        return;
      }
      replaceLocationOptions(countySelect, data.counties, selectedCounty, '- Select county -');
      replaceLocationOptions(subCountySelect, data.sub_counties, selectedSubCounty, '- Select -');
      ecoCounty=data.eco_county||'';
      if(!selectedCounty)applyDefault();
      if (selectedCounty && !countySelect.value) deps.showToast('The saved county is no longer available. Choose it again.', 'error');
      if (selectedSubCounty && !subCountySelect.value) deps.showToast('The saved constituency is no longer available. Choose it again.', 'error');
    };
    jblLocationRefresh = loadOptions;
    countySelect.addEventListener('change', () => {
      loadOptions(countySelect.value, '');
    });
    await loadOptions(countySelect.value || farmer.county_ref_code || farmer.county || '',
      subCountySelect.value || farmer.sub_county_ref_code || farmer.sub_county || '');
  }

  function jblDraftKey(farmerId) { return `portal:jbl-visit-draft:${farmerId}`; }
  const JBL_ACTIVE_DRAFT_KEY = 'portal:jbl-visit-active';

  function cameraIcon() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.5 4 16 7h3a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2h3l1.5-3h5Z"/><circle cx="12" cy="13" r="3"/></svg>';
  }

  function pickerIcon() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"/><path d="M12 11v5M9.5 13.5H14.5"/></svg>';
  }

  function removeIcon() {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg>';
  }

  function jblMediaCategoryMarkup({ category, title, pickerId, cameraId, accept }) {
    const safeTitle = deps.escapeHtml(title);
    const fieldKey = category === 'LAF' ? 'laf_files' : 'jbl_visit_photo_files';
    return `<section class="media-category-upload" data-media-category="${category}" data-jbl-field="${fieldKey}">
      <div class="jbl-media-category-heading">
        <div class="jbl-media-category-copy"><strong>${safeTitle}</strong><small class="jbl-media-selection-summary" id="${pickerId}-name" aria-live="polite">No files selected</small></div>
        <div class="jbl-media-source-actions">
          <button type="button" class="jbl-media-icon-button" data-input-id="${pickerId}" aria-label="Upload ${safeTitle}" title="Upload photos">${pickerIcon()}</button>
          <button type="button" class="jbl-media-icon-button" id="${cameraId}" data-camera-category="${category}" aria-label="Open live camera for ${safeTitle}" title="Open camera">${cameraIcon()}<span class="sr-only">Open camera</span></button>
        </div>
      </div>
      <div class="jbl-media-preview-list" id="${pickerId}-previews"></div>
      <input class="sr-only" type="file" id="${pickerId}" data-media-category="${category}" multiple accept="${accept}">
      <small class="jbl-field-error" data-error-message-for="${fieldKey}"></small>
    </section>`;
  }

  function jblDocumentMarkup(category, title) {
    const inputId = jblMediaInputId(category);
    return `<section class="media-category-upload jbl-document-upload" data-media-category="${category}" data-jbl-field="${category === 'CLIENT_ID' ? 'client_id_files' : 'laf_files'}">
      <div class="jbl-media-category-heading">
        <div class="jbl-media-category-copy"><strong>${title}</strong><small class="jbl-media-selection-summary" id="${inputId}-name" aria-live="polite">No document selected</small></div>
        <div class="jbl-media-source-actions">
          <button type="button" class="jbl-media-icon-button" data-swap-document="${category}" aria-label="Swap ${title} ${category === 'CLIENT_ID' ? 'sides' : 'pages'}" title="Swap page order" hidden><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7h18m-4-4 4 4-4 4M21 17H3m4-4-4 4 4 4"/></svg></button>
          <button type="button" class="jbl-media-icon-button" data-input-id="${inputId}-complete" aria-label="Upload ${title} document" title="Upload document">${pickerIcon()}</button>
          <button type="button" class="jbl-media-icon-button" data-camera-category="${category}" aria-label="Capture ${title} photos" title="Capture photos">${cameraIcon()}</button>
        </div>
      </div>
      <input class="sr-only" type="file" id="${inputId}-complete" data-media-category="${category}" accept="application/pdf,image/jpeg,image/png,image/webp,.pdf,.jpg,.jpeg,.png,.webp">
      <small class="jbl-field-error" data-error-message-for="${category === 'CLIENT_ID' ? 'client_id_files' : 'laf_files'}"></small>
      <div class="jbl-media-preview-list" id="${inputId}-previews"></div>
      <div class="jbl-document-slots" hidden>${jblDocumentSlots[category].map((field, side) => `<div class="jbl-document-slot" data-jbl-field="${field}" hidden>
        <span>${jblDocumentLabels[category][side]}</span>
        <button type="button" class="jbl-document-slot-preview" data-media-item-id="" aria-label="Review ${title} ${jblDocumentLabels[category][side]}" hidden></button>
        <small class="jbl-field-error" data-error-message-for="${field}"></small></div>`).join('')}</div>
    </section>`;
  }

  function stopJblLiveCamera() {
    jblCameraRequestId += 1;
    jblCameraStarting = false;
    jblCameraPreviewReady = false;
    jblCameraStream?.getTracks?.().forEach(track => track.stop());
    jblCameraStream = null;
    jblCameraCategory = '';
    jblCameraReplaceId = '';
    jblCameraSide = null;
    const video = el('jbl-camera-video');
    if (video) {
      video.pause?.();
      video.srcObject = null;
    }
    el('jbl-camera-overlay')?.classList.remove('open');
    const shutter = el('jbl-camera-shutter');
    if (shutter) shutter.disabled = true;
    if (el('jbl-camera-retry')) el('jbl-camera-retry').hidden = true;
  }

  function updateJblCameraCaptureState() {
    const status = el('jbl-camera-capture-state');
    const title = el('jbl-live-camera-title');
    const shutter = el('jbl-camera-shutter');
    const documentTitle = jblCameraCategory === 'CLIENT_ID' ? 'Client ID' : 'LAF';
    if (jblDocumentSlots[jblCameraCategory]) {
      const step = jblDocumentLabels[jblCameraCategory][jblCameraSide];
      if (title) title.textContent = `${documentTitle} — ${step}`;
      if (status) status.textContent = '';
      if (shutter) {
        shutter.setAttribute('aria-label', `${jblCameraReplaceId ? 'Retake' : 'Capture'} ${documentTitle} ${step}`);
        shutter.innerHTML = '<i data-lucide="camera" aria-hidden="true"></i>';
      }
    } else {
      if (title) title.textContent = jblCameraReplaceId ? 'Retake supporting photo' : 'Supporting photos';
      if (status) status.textContent = `${jblMediaSelections.JBL_VISIT_PHOTO.length} of ${Number(state().jblVisitMediaMaxFiles || 6)} supporting photos selected. Tap Done when finished.`;
      if (shutter) {
        shutter.setAttribute('aria-label', jblCameraReplaceId ? 'Retake supporting photo' : 'Take supporting photo');
        shutter.innerHTML = '<i data-lucide="camera" aria-hidden="true"></i>';
      }
      if (shutter && jblCameraPreviewReady) shutter.disabled = !jblCameraReplaceId && jblMediaSelections.JBL_VISIT_PHOTO.length >= Number(state().jblVisitMediaMaxFiles || 6);
    }
    const steps = el('jbl-camera-steps');
    if (window.lucide) window.lucide.createIcons();
    if (steps) steps.innerHTML = ['CLIENT_ID', 'LAF'].flatMap(category =>
      jblDocumentLabels[category].map((label, side) => {
        const selected = jblMediaSelections[category].some(item => item.side === side);
        const active = jblCameraCategory === category && jblCameraSide === side;
        return `<button type="button" class="jbl-camera-step${selected ? ' captured' : ''}${active ? ' active' : ''}" data-camera-step-category="${category}" data-camera-step-side="${side}" aria-label="${category === 'CLIENT_ID' ? 'Client ID' : 'LAF'} ${label}${selected ? ', retake available' : ', not captured'}" aria-current="${active ? 'step' : 'false'}">${category === 'CLIENT_ID' ? 'ID' : 'LAF'} ${label}${selected ? ' ✓' : ''}</button>`;
      })
    ).join('') + `<button type="button" class="jbl-camera-step${jblCameraCategory === 'JBL_VISIT_PHOTO' ? ' active' : ''}" data-camera-step-category="JBL_VISIT_PHOTO">Photos</button>`;
  }

  function setJblCameraTarget(category, side = null, replaceId = '') {
    jblCameraCategory = category;
    jblCameraSide = jblDocumentSlots[category]
      ? side ?? [0, 1].find(value => !jblMediaSelections[category].some(item => item.side === value)) ?? 0
      : null;
    jblCameraReplaceId = replaceId || (jblDocumentSlots[category]
      ? jblMediaSelections[category].find(item => !item.complete && item.side === jblCameraSide)?.id : '') || '';
    updateJblCameraCaptureState();
  }

  function advanceJblCameraTarget() {
    const categories = jblCameraCategory === 'LAF' ? ['LAF', 'CLIENT_ID'] : ['CLIENT_ID', 'LAF'];
    for (const category of categories) {
      if (jblMediaSelections[category].some(item => item.complete)) continue;
      const side = [0, 1].find(value => !jblMediaSelections[category].some(item => item.side === value));
      if (side !== undefined) { setJblCameraTarget(category, side); return; }
    }
    setJblCameraTarget('JBL_VISIT_PHOTO');
  }

  async function startJblLiveCamera(category, { replaceId = '', side = null } = {}) {
    const panel = el('jbl-camera-overlay');
    const video = el('jbl-camera-video');
    const status = el('jbl-camera-status');
    const shutter = el('jbl-camera-shutter');
    if (!panel || !video || !navigator.mediaDevices?.getUserMedia) {
      deps.showToast('Live camera is not available in this Telegram WebView. Use Upload document to choose a complete PDF or image.', 'error');
      return;
    }
    if (category === 'JBL_VISIT_PHOTO' && !replaceId && jblMediaSelections.JBL_VISIT_PHOTO.length >= Number(state().jblVisitMediaMaxFiles || 6)) {
      deps.showToast(`A JBL visit can include at most ${Number(state().jblVisitMediaMaxFiles || 6)} supporting photos.`, 'error');
      return;
    }
    if (panel.classList.contains('open') && (jblCameraStarting || jblCameraPreviewReady)) {
      setJblCameraTarget(category, side, replaceId);
      return;
    }
    if (jblCameraStream && !panel.classList.contains('open')) stopJblLiveCamera();
    const cameraRequestId = ++jblCameraRequestId;
    jblCameraStarting = true;
    jblCameraPreviewReady = false;
    setJblCameraTarget(category, side ?? jblMediaSelections[category]?.find(item => item.id === replaceId)?.side ?? null, replaceId);
    panel.classList.add('open');
    if (status) { status.hidden = false; status.textContent = 'Starting camera…'; }
    if (shutter) shutter.disabled = true;
    if (el('jbl-camera-retry')) el('jbl-camera-retry').hidden = true;
    try {
      const stream = jblCameraStream || await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: 'environment' },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
        },
      });
      if (cameraRequestId !== jblCameraRequestId || !jblCameraCategory || !panel.classList.contains('open')) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      jblCameraStream = stream;
      video.srcObject = stream;
      video.muted = true;
      video.playsInline = true;
      await video.play();
      if (cameraRequestId !== jblCameraRequestId) return;
      jblCameraPreviewReady = true;
      if (status) status.hidden = true;
      if (shutter) shutter.disabled = false;
      updateJblCameraCaptureState();
    } catch (error) {
      if (cameraRequestId !== jblCameraRequestId) return;
      const message = jblCameraStream
        ? 'Camera access is allowed, but the preview paused. Tap Retry camera.'
        : ['NotAllowedError', 'PermissionDeniedError', 'SecurityError'].includes(error?.name)
          ? 'Telegram could not open the camera. If you allowed access, tap Retry camera. If access is blocked, enable Camera for Telegram in your settings.'
          : 'The camera could not start. Close other camera apps and tap Retry camera, or upload the document.';
      if (status) { status.hidden = false; status.textContent = message; }
      if (el('jbl-camera-retry')) el('jbl-camera-retry').hidden = false;
      if (shutter) shutter.disabled = true;
    } finally {
      if (cameraRequestId === jblCameraRequestId) jblCameraStarting = false;
    }
  }

  function capturedJblPhotoBlob(video) {
    const sourceWidth = Number(video.videoWidth || 0);
    const sourceHeight = Number(video.videoHeight || 0);
    if (!sourceWidth || !sourceHeight) return Promise.resolve(null);
    const scale = Math.min(1, (jblDocumentSlots[jblCameraCategory] ? 3000 : 1920) / Math.max(sourceWidth, sourceHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(sourceWidth * scale));
    canvas.height = Math.max(1, Math.round(sourceHeight * scale));
    const context = canvas.getContext('2d');
    if (!context) return Promise.resolve(null);
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise(resolve => canvas.toBlob(blob => {
      canvas.width = 1;
      canvas.height = 1;
      resolve(blob);
    }, 'image/jpeg', 0.86));
  }

  function playJblShutterClick() {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    try {
      const audioContext = new AudioContextClass();
      const oscillator = audioContext.createOscillator();
      const volume = audioContext.createGain();
      oscillator.type = 'square';
      oscillator.frequency.setValueAtTime(1100, audioContext.currentTime);
      volume.gain.setValueAtTime(0.025, audioContext.currentTime);
      volume.gain.exponentialRampToValueAtTime(0.001, audioContext.currentTime + 0.045);
      oscillator.connect(volume);
      volume.connect(audioContext.destination);
      oscillator.onended = () => audioContext.close().catch(() => {});
      oscillator.start();
      oscillator.stop(audioContext.currentTime + 0.045);
    } catch (_error) {
      // Feedback is optional; a missing audio device must never block capture.
    }
  }

  async function captureJblLivePhoto() {
    const video = el('jbl-camera-video');
    const shutter = el('jbl-camera-shutter');
    if (!video || !jblCameraStream || !jblCameraCategory || shutter?.disabled) return;
    // Request the shutter pulse while this handler still owns the user's
    // activation. Waiting for canvas compression first is unreliable in real
    // Telegram Android WebViews and was the reason capture appeared silent.
    let feltShutter = false;
    if (window.MiniAppUtils?.impactWithFallback) {
      feltShutter = window.MiniAppUtils.impactWithFallback('heavy', 35);
    } else {
      feltShutter = Boolean(window.MiniAppUtils?.haptic?.('heavy'));
      if (!feltShutter) {
        try { feltShutter = Boolean(navigator.vibrate?.(35)); } catch (_error) {}
      }
    }
    if (!feltShutter) playJblShutterClick();
    if (shutter) shutter.disabled = true;
    const captureRequestId = jblCameraRequestId;
    try {
      const blob = await capturedJblPhotoBlob(video);
      if (captureRequestId !== jblCameraRequestId || !jblCameraCategory) return;
      if (!blob) throw new Error('empty camera frame');
      const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
      const prefix = jblCameraCategory === 'CLIENT_ID' ? 'client-id-photo'
        : jblCameraCategory === 'LAF' ? 'laf-photo' : 'visit-photo';
      const file = new File([blob], `${prefix}-${timestamp}-${requestId()}.jpg`, {
        type: 'image/jpeg',
        lastModified: Date.now(),
      });
      if (jblCameraReplaceId) {
        const replacementId = replaceJblMediaFile(jblCameraCategory, jblCameraReplaceId, file);
        if (replacementId) {
          advanceJblCameraTarget();
        }
      } else if (addJblMediaFiles(jblCameraCategory, [file], { side: jblCameraSide })) {
        if (jblDocumentSlots[jblCameraCategory]) {
          advanceJblCameraTarget();
          return;
        }
        updateJblCameraCaptureState();
      }
    } catch (_error) {
      deps.showToast('The photo could not be captured. Keep the camera open and retry.', 'error');
    } finally {
      if (shutter && jblCameraStream && (jblCameraCategory !== 'JBL_VISIT_PHOTO' || jblCameraReplaceId || jblMediaSelections.JBL_VISIT_PHOTO.length < Number(state().jblVisitMediaMaxFiles || 6))) shutter.disabled = false;
    }
  }

  function jblMediaFingerprint(file) {
    return [file.name, file.size, file.lastModified, file.type].join('|');
  }

  function jblMediaItems() {
    return Object.values(jblMediaSelections).flat();
  }

  function revokeJblThumbnail(item) {
    if (item?.thumbnailUrl) URL.revokeObjectURL(item.thumbnailUrl);
    if (item) item.thumbnailUrl = '';
  }

  function resetJblMediaSelections() {
    jblMediaItems().forEach(revokeJblThumbnail);
    jblMediaSelections = { CLIENT_ID: [], LAF: [], JBL_VISIT_PHOTO: [] };
    window.MiniAppUtils?.setCloseProtection?.('portal-jbl-media-selected', false);
  }

  function formatMediaBytes(bytes) {
    if (bytes <= 0) return '0 KB';
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function jblMediaInputId(category) {
    return category === 'CLIENT_ID' ? 'jbl-id-media' : category === 'LAF' ? 'jbl-laf-media' : 'jbl-visit-photo-media';
  }

  function renderJblMediaCategory(category) {
    const inputId = jblMediaInputId(category);
    const items = jblMediaSelections[category] || [];
    const summary = el(`${inputId}-name`);
    if (summary) {
      const totalBytes = items.reduce((total, item) => total + item.file.size, 0);
      summary.textContent = items.length ? `${items.length} selected · ${formatMediaBytes(totalBytes)}` : 'No files selected';
      if (jblDocumentSlots[category]) summary.textContent = items.length === 2
        ? 'Ready · one complete document'
        : items.length ? `${items.length} of 2 captured` : 'No document selected';
    }
    const complete = items.some(item => item.complete);
    const section = document.querySelector(`[data-media-category="${category}"].jbl-document-upload`);
    if (section) {
      section.querySelector('.jbl-document-slots').hidden = complete || !items.length;
      section.querySelector('[data-swap-document]').hidden = complete || items.length !== 2;
    }
    if (jblDocumentSlots[category] && !complete) {
      if (el(`${inputId}-previews`)) el(`${inputId}-previews`).innerHTML = '';
      jblDocumentSlots[category].forEach((field, side) => {
        const slot = document.querySelector(`.jbl-document-slot[data-jbl-field="${field}"]`);
        const preview = slot?.querySelector('.jbl-document-slot-preview');
        const item = items.find(candidate => candidate.side === side);
        if (!slot || !preview) return;
        slot.hidden = !item;
        slot.classList.toggle('captured', Boolean(item));
        preview.hidden = !item;
        preview.dataset.mediaItemId = item?.id || '';
        preview.innerHTML = item?.thumbnailUrl ? `<img src="${item.thumbnailUrl}" alt="">` : '✓';
      });
      return;
    }
    if (summary && complete) summary.textContent = 'Document selected';
    const previews = el(`${inputId}-previews`);
    if (!previews) return;
    previews.innerHTML = items.map(item => {
      const safeName = deps.escapeHtml(jblDocumentSlots[category] && !item.complete ? jblDocumentLabels[category][item.side] : item.file.name || 'Evidence file');
      const isImage = String(item.file.type || '').startsWith('image/');
      const visual = item.thumbnailUrl
        ? `<img src="${item.thumbnailUrl}" alt="">`
        : `<span class="jbl-media-preview-placeholder" aria-hidden="true">${isImage ? cameraIcon() : 'PDF'}</span>`;
      return `<div class="jbl-media-preview-item" data-media-category="${category}" data-media-item-id="${item.id}" role="button" tabindex="0" aria-label="Preview ${safeName}">
        ${visual}<span class="jbl-media-preview-name" title="${safeName}">${safeName}</span>
        <button type="button" class="jbl-media-preview-open" data-media-item-id="${item.id}" aria-label="Preview ${safeName}" title="Preview"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg><span class="sr-only">Preview</span></button>
        <button type="button" class="jbl-media-remove" data-media-category="${category}" data-media-item-id="${item.id}" aria-label="Remove ${safeName}" title="Remove">${removeIcon()}<span class="sr-only">Remove</span></button>
      </div>`;
    }).join('');
  }

  function renderJblMediaSelections() {
    updateJblRepaymentFields();
    renderJblMediaCategory('CLIENT_ID');
    renderJblMediaCategory('LAF');
    renderJblMediaCategory('JBL_VISIT_PHOTO');
    const budget = el('jbl-media-budget');
    if (budget) {
      const maximum = Number(state().jblVisitMediaMaxFiles || 6);
      const remaining = Number(state().jblVisitMediaMaxTotalBytes || 40 * 1024 * 1024)
        - jblMediaItems().reduce((sum, item) => sum + item.file.size, 0);
      budget.textContent = `${jblMediaSelections.JBL_VISIT_PHOTO.length} of ${maximum} supporting photos · ${formatMediaBytes(Math.max(0, remaining))} remaining for this submission.`;
    }
  }

  function allowedJblMediaFile(file, category) {
    const extension = String(file.name || '').toLowerCase().match(/\.[^.]+$/)?.[0] || '';
    const allowed = new Set(['.jpg', '.jpeg', '.png', '.webp']);
    return allowed.has(extension) || Boolean(jblDocumentSlots[category] && extension === '.pdf');
  }

  function canvasThumbnailBlob(bitmap) {
    const canvas = document.createElement('canvas');
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext('2d');
    context.drawImage(bitmap, 0, 0);
    return new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.68));
  }

  async function generateJblThumbnail(category, item) {
    if (!String(item.file.type || '').startsWith('image/') || !window.createImageBitmap) return;
    let bitmap;
    try {
      bitmap = await window.createImageBitmap(item.file, {
        resizeWidth: jblDocumentSlots[category] ? 640 : 160, resizeQuality: 'low',
      });
      const thumbnailBlob = await canvasThumbnailBlob(bitmap);
      const stillSelected = jblMediaSelections[category]?.some(candidate => candidate.id === item.id);
      if (!thumbnailBlob || !stillSelected) return;
      item.thumbnailUrl = URL.createObjectURL(thumbnailBlob);
      renderJblMediaCategory(category);
    } catch (_error) {
      // The generic image placeholder remains usable if this WebView cannot
      // decode a thumbnail. The original file is never decoded as a fallback.
    } finally {
      bitmap?.close?.();
    }
  }

  function queueJblThumbnail(category, item) {
    jblThumbnailQueue = jblThumbnailQueue
      .then(() => generateJblThumbnail(category, item))
      .catch(() => {});
  }

  function addJblMediaFiles(category, files, { side = null, upload = false } = {}) {
    const additions = Array.from(files || []);
    if (!additions.length || !jblMediaSelections[category]) return false;
    const complete = Boolean(upload && additions.length === 1);
    if (upload && additions.length !== 1) {
      deps.showToast('Choose one complete PDF or image.', 'error'); return false;
    }
    const replacingDocument = Boolean(jblDocumentSlots[category] && (upload || jblMediaSelections[category].some(item => item.complete)));
    if (jblDocumentSlots[category] && !replacingDocument) {
      if (side !== null && additions.length !== 1) {
        deps.showToast('Choose one photo for this side or page.', 'error'); return false;
      }
      const existing = side !== null && jblMediaSelections[category].find(item => item.side === side);
      if (existing) return Boolean(replaceJblMediaFile(category, existing.id, additions[0]));
      if (jblMediaSelections[category].length + additions.length > 2) {
        deps.showToast('This document has two captures. Replace a side or page to change it.', 'error'); return false;
      }
    }
    const retainedItems = jblMediaItems().filter(item => !replacingDocument || item.category !== category);
    const existingFingerprints = new Set(retainedItems.map(item => jblMediaFingerprint(item.file)));
    const unique = additions.filter(file => {
      const fingerprint = jblMediaFingerprint(file);
      if (existingFingerprints.has(fingerprint)) return false;
      existingFingerprints.add(fingerprint);
      return true;
    });
    if (!unique.length) {
      deps.showToast('Those files are already selected.', 'info');
      return false;
    }
    const invalid = unique.find(file => !allowedJblMediaFile(file, category) || !upload && /\.pdf$/i.test(file.name));
    if (invalid) {
      deps.showToast(`${invalid.name} is not an accepted evidence type.`, 'error');
      return false;
    }
    const maxBytes = Number(state().jblVisitMediaMaxBytes || 20 * 1024 * 1024);
    if (unique.some(file => file.size < 4096)) {
      deps.showToast('A selected photo is too small to be reliable evidence. Choose a clear photo of at least 4 KB.', 'error'); return false;
    }
    const oversize = unique.find(file => file.size > maxBytes);
    if (oversize) {
      deps.showToast(`${oversize.name} is larger than the ${Math.round(maxBytes / (1024 * 1024))} MB evidence limit.`, 'error');
      return false;
    }
    const maximumFiles = Number(state().jblVisitMediaMaxFiles || 6);
    if (category === 'JBL_VISIT_PHOTO' && jblMediaSelections.JBL_VISIT_PHOTO.length + unique.length > maximumFiles) {
      deps.showToast(`A JBL visit can include at most ${maximumFiles} supporting photos.`, 'error');
      return false;
    }
    const totalBytes = [...retainedItems.map(item => item.file), ...unique]
      .reduce((total, file) => total + file.size, 0);
    const maximumTotalBytes = Number(state().jblVisitMediaMaxTotalBytes || 40 * 1024 * 1024);
    if (totalBytes > maximumTotalBytes) {
      deps.showToast(`JBL visit evidence cannot exceed ${Math.round(maximumTotalBytes / (1024 * 1024))} MB in one submission.`, 'error');
      return false;
    }
    if (replacingDocument) {
      jblMediaSelections[category].forEach(revokeJblThumbnail);
      jblMediaSelections[category] = [];
    }
    unique.forEach(file => {
      const chosenSide = jblDocumentSlots[category] ? side ?? [0, 1].find(value => !jblMediaSelections[category].some(item => item.side === value)) : null;
      const item = { id: requestId(), category, side: chosenSide, complete, file, thumbnailUrl: '' };
      jblMediaSelections[category].push(item);
      jblMediaSelections[category].sort((a, b) => (a.side ?? 0) - (b.side ?? 0));
      queueJblThumbnail(category, item);
    });
    renderJblMediaSelections();
    window.MiniAppUtils?.setCloseProtection?.('portal-jbl-media-selected', true);
    return true;
  }

  function replaceJblMediaFile(category, itemId, file) {
    const items = jblMediaSelections[category] || [];
    const index = items.findIndex(item => item.id === itemId);
    if (index < 0 || !String(items[index].file.type || '').startsWith('image/')) return '';
    const maxBytes = Number(state().jblVisitMediaMaxBytes || 20 * 1024 * 1024);
    const maximumTotalBytes = Number(state().jblVisitMediaMaxTotalBytes || 40 * 1024 * 1024);
    const total = jblMediaItems().reduce((sum, item) => sum + item.file.size, 0) - items[index].file.size + file.size;
    if (!allowedJblMediaFile(file, category) || file.size < 4096 || file.size > maxBytes || total > maximumTotalBytes) {
      deps.showToast('The retake exceeds the accepted type or evidence size limit. The original photo is unchanged.', 'error');
      return '';
    }
    revokeJblThumbnail(items[index]);
    const replacement = { id: requestId(), category, side: items[index].side, complete: items[index].complete, file, thumbnailUrl: '' };
    items[index] = replacement;
    queueJblThumbnail(category, replacement);
    renderJblMediaSelections();
    return replacement.id;
  }

  function removeJblMediaItem(category, itemId) {
    const items = jblMediaSelections[category] || [];
    const index = items.findIndex(item => item.id === itemId);
    if (index < 0) return;
    revokeJblThumbnail(items[index]);
    items.splice(index, 1);
    renderJblMediaSelections();
    window.MiniAppUtils?.setCloseProtection?.('portal-jbl-media-selected', jblMediaItems().length > 0);
  }

  function selectedJblPreviewEntries() {
    return ['CLIENT_ID', 'LAF', 'JBL_VISIT_PHOTO'].flatMap(category =>
      (jblMediaSelections[category] || []).map(item => ({ category, item }))
    );
  }

  async function openSelectedJblMediaPreview(itemId, startAtEnd = false) {
    const entries = selectedJblPreviewEntries();
    const index = entries.findIndex(entry => entry.item.id === itemId);
    if (index < 0) return;
    const { category, item } = entries[index];
    const overlay = el('media-viewer-overlay');
    const title = el('media-viewer-title');
    const sub = el('media-viewer-sub');
    const content = el('media-viewer-content');
    if (!overlay || !content) return;
    const sequence = ++jblPreviewSequence;
    const nextUrl = URL.createObjectURL(item.file);
    if (!overlay.classList.contains('open')) {
      content.innerHTML = '<div class="media-viewer-loading" role="status">Loading photo…</div>';
      overlay.classList.add('open');
    }
    if (String(item.file.type || '').startsWith('image/')) {
      const preloader = new Image();
      preloader.src = nextUrl;
      try { await preloader.decode(); } catch (_error) { /* WebView fallback: render the original file. */ }
    }
    if (sequence !== jblPreviewSequence || !overlay.classList.contains('open')) {
      URL.revokeObjectURL(nextUrl);
      return;
    }
    const previousUrl = activeMediaObjectUrl;
    activeMediaObjectUrl = nextUrl;
    activeJblSelectionPreviewId = item.id;
    if (title) title.textContent = jblDocumentSlots[category]
      ? `Review ${category === 'CLIENT_ID' ? 'Client ID' : 'LAF'} — ${(item.complete ? 'Complete document' : jblDocumentLabels[category][item.side])}` : 'Review supporting photo';
    if (sub) sub.textContent = `${index + 1} of ${entries.length} · ${item.file.name}`;
    content.classList.add('jbl-selection-preview-active');
    const actions = `<div class="jbl-selection-viewer-actions">
        ${!item.complete && String(item.file.type || '').startsWith('image/') ? `<button type="button" class="jbl-selection-retake" data-selection-preview-action="retake" data-media-category="${category}" data-media-item-id="${item.id}" aria-label="Retake this photo" title="Retake photo"><i data-lucide="camera" aria-hidden="true"></i></button>` : ''}
        <button type="button" class="jbl-selection-delete" data-selection-preview-action="remove" data-media-category="${category}" data-media-item-id="${item.id}" aria-label="Remove this selected file" title="Remove"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 10v6M14 10v6"/></svg><span class="sr-only">Remove</span></button>
      </div>`;
    content.innerHTML = '<div class="jbl-selection-viewer"><div class="jbl-selection-viewer-stage"></div></div>';
    const stage = content.querySelector('.jbl-selection-viewer-stage');
    if (window.SecureMediaViewer) {
      URL.revokeObjectURL(nextUrl);
      activeMediaObjectUrl = window.SecureMediaViewer.renderBlob(stage, item.file, {
        rotate: true,
        startAtEnd,
        name: item.file.name || 'Selected evidence',
        imageClass: 'media-viewer-image jbl-selection-viewer-image',
        onNext: index < entries.length - 1 ? () => navigateSelectedJblPreview(1) : undefined,
        onPrevious: index > 0 ? () => navigateSelectedJblPreview(-1) : undefined,
        onControlsReady: controls => configureGalleryToolbar(controls, `File ${index + 1} / ${entries.length}`, actions),
      });
    } else {
      const image = new Image(); image.src = nextUrl; image.alt = item.file.name || 'Selected evidence';
      image.className = 'media-viewer-image jbl-selection-viewer-image'; stage.appendChild(image);
      stage.insertAdjacentHTML('afterend', actions);
    }
    overlay.classList.add('open');
    if (previousUrl) {
      if (window.SecureMediaViewer) window.SecureMediaViewer.revoke(previousUrl);
      else URL.revokeObjectURL(previousUrl);
    }
  }

  function configureGalleryToolbar(controls, position, actions = '') {
    controls.classList.add('portal-gallery-toolbar');
    const footer = document.createElement('div');
    footer.className = 'portal-gallery-footer';
    const meta = document.createElement('div');
    meta.className = 'portal-gallery-meta';
    const counter = document.createElement('span');
    counter.className = 'portal-gallery-position';
    counter.setAttribute('role', 'status');
    counter.textContent = position;
    meta.append(counter, controls.querySelector('.secure-media-page-count'));
    footer.append(meta);
    footer.insertAdjacentHTML('beforeend', actions);
    controls.append(footer);
    window.lucide?.createIcons();
  }

  function navigateSelectedJblPreview(offset) {
    const entries = selectedJblPreviewEntries();
    const currentIndex = entries.findIndex(entry => entry.item.id === activeJblSelectionPreviewId);
    const target = entries[currentIndex + offset];
    if (target) openSelectedJblMediaPreview(target.item.id, offset < 0);
  }

  function removeActiveJblPreview(category, itemId) {
    const entries = selectedJblPreviewEntries();
    const index = entries.findIndex(entry => entry.item.id === itemId);
    removeJblMediaItem(category, itemId);
    const remaining = selectedJblPreviewEntries();
    if (!remaining.length) {
      closeMediaViewer();
      return;
    }
    openSelectedJblMediaPreview(remaining[Math.min(index, remaining.length - 1)].item.id);
  }

  function jblVisitDraftValues() {
    const values = {};
    (state().jblVisitDraftFields || []).forEach(id => {
      if (id === 'jbl-package-version') {
        values[id] = el('jbl-package')?.selectedOptions[0]?.dataset.version || '';
        return;
      }
      values[id] = id === 'jbl-no-instalment' ? String(el(id)?.checked) : el(id)?.value || '';
    });
    return values;
  }

  function setJblDraftState(message, stateName) {
    const status = el('jbl-draft-state');
    if (status) {
      status.textContent = message;
      status.dataset.state = stateName || '';
    }
    const headerStatus = el('sheet-header-state');
    if (headerStatus && state().activeMode === 'jbl_visit') {
      headerStatus.textContent = message || 'Autosave on';
      headerStatus.dataset.state = stateName || '';
    }
  }

  function jblLocalDraft(farmer) {
    try {
      const raw = sessionStorage.getItem(jblDraftKey(farmer.id));
      const draft = raw ? JSON.parse(raw) : null;
      return draft?.values ? draft : null;
    } catch (_error) {
      sessionStorage.removeItem(jblDraftKey(farmer.id));
      return null;
    }
  }

  function applyJblVisitDraft(draft) {
    if (!draft?.values) return false;
    // JSON storage does not guarantee key order. Populate outcome-dependent
    // reason choices before restoring the selected reason.
    const status = el('jbl-status');
    if (status && draft.values['jbl-status'] !== undefined) {
      status.value = draft.values['jbl-status'];
      status.dispatchEvent(new Event('change', {bubbles: true}));
    }
    Object.entries(draft.values).forEach(([id, value]) => {
      if (id === 'jbl-status' || id === 'jbl-package') return;
      if (id === 'jbl-no-instalment') { el(id).checked = value === 'true'; return; }
      const field = el(id);
      if (!field) return;
      if (field.tagName === 'SELECT' && id !== 'jbl-reason-code' && value && !Array.from(field.options).some(option => option.value === value)) {
        field.add(new Option(value, value));
      }
      field.value = value;
    });
    updateJblOutcomeRequirements();
    if ('jbl-instalment' in draft.values) {
      updatePackageOptions(false);
      if ('jbl-package' in draft.values) {
        const select = el('jbl-package');
        select.value = draft.values['jbl-package'];
        if (draft.values['jbl-package'] && (!select.value ||
            select.selectedOptions[0].dataset.version !== (draft.values['jbl-package-version'] || ''))) {
          select.value = '';
          el('jbl-match').textContent = 'Payment product changed. Confirm it again.';
        }
      }
    }
    el('jbl-reason-code')?.dispatchEvent(new Event('change', {bubbles: true}));
    if (jblLocationRefresh && ('jbl-county' in draft.values || 'jbl-sub-county' in draft.values)) {
      jblLocationRefresh(draft.values['jbl-county'] || '', draft.values['jbl-sub-county'] || '');
    }
    if (draft.values['jbl-date']) syncJblDateControls(draft.values['jbl-date']);
    if (draft.values['jbl-next-visit-date']) syncJblDateControls(draft.values['jbl-next-visit-date'], 'jbl-next-visit-date');
    const help = el('gps-coords');
    if (help && draft.values['jbl-lat'] && draft.values['jbl-lng']) {
      help.textContent = `Captured: ${draft.values['jbl-lat']}, ${draft.values['jbl-lng']}`;
      help.classList.add('gps-captured');
      const button = el('btn-gps');
      if (button) button.innerHTML = '<i data-lucide="check" aria-hidden="true"></i><span>Recapture</span>';
    }
    setGpsUnavailableReasonVisible(
      !draft.values['jbl-lat'] && !draft.values['jbl-lng'] && !!draft.values['jbl-location-unavailable'],
    );
    return true;
  }

  function ensureJblServerDraft(farmer) {
    if (!farmer?.id || !window.MiniAppUtils?.createServerDraft) return null;
    if (jblServerDraft && jblServerDraftFarmerId === String(farmer.id)) return jblServerDraft;
    jblServerDraftFarmerId = String(farmer.id);
    jblServerDraft = window.MiniAppUtils.createServerDraft({
      workflow: 'portal_jbl_visit',
      contextKey: String(farmer.id),
      baseUrl: `/api/portal/jbl-queue/${encodeURIComponent(farmer.id)}/draft/`,
      initData: () => deps.tg?.initData || '',
      requestId,
      onSaving: () => setJblDraftState('Saving…', 'saving'),
      onSaved: () => setJblDraftState('Saved', 'saved'),
      onError: error => handleJblDraftSaveError(farmer, error),
      onCleared: () => setJblDraftState('', ''),
    });
    return jblServerDraft;
  }

  function saveJblVisitDraft(farmer, { immediate = false } = {}) {
    if (!farmer?.id || !el('jbl-date')) return;
    if (!(state().jblVisitDraftFields || []).length) {
      setJblDraftState('Autosave unavailable', 'local-only');
      return null;
    }
    const draft = {
      farmer_id: farmer.id,
      values: jblVisitDraftValues(),
      saved_at: Date.now(),
      workflow_revision: Number(farmer.workflow_revision || 1),
    };
    try { sessionStorage.setItem(jblDraftKey(farmer.id), JSON.stringify(draft)); } catch (_error) {}
    const serverDraft = ensureJblServerDraft(farmer);
    if (!serverDraft || !navigator.onLine || pendingJblDraftConflict) return draft;
    const save = immediate ? serverDraft.save(draft) : serverDraft.schedule(draft);
    if (immediate && save?.catch) save.catch(() => {});
    return draft;
  }

  async function handleJblDraftSaveError(farmer, error) {
    if (state().selectedFarmer?.id !== farmer.id || state().activeMode !== 'jbl_visit' || pendingJblDraftConflict) return;
    if (!(error?.payload?.conflict || error?.details?.conflict) || !jblServerDraft) {
      setJblDraftState('Saved on this device', 'local-only');
      return;
    }
    const conflict = pendingJblDraftConflict = { farmer };
    try {
      const remoteDraft = await jblServerDraft.load();
      if (pendingJblDraftConflict !== conflict || state().selectedFarmer?.id !== farmer.id) return;
      if (!remoteDraft?.payload?.values) {
        pendingJblDraftConflict = null;
        setJblDraftState('Saved on this device', 'local-only');
        return;
      }
      conflict.remoteDraft = remoteDraft;
      const panel = el('jbl-draft-conflict');
      if (panel) panel.hidden = false;
      setJblDraftState('Draft conflict', 'conflict');
    } catch (_loadError) {
      if (pendingJblDraftConflict !== conflict) return;
      pendingJblDraftConflict = null;
      setJblDraftState('Saved on this device', 'local-only');
    }
  }

  function resolveJblDraftConflict(choice) {
    const conflict = pendingJblDraftConflict;
    if (!conflict?.remoteDraft) return;
    if (choice === 'server') {
      if (applyJblVisitDraft(conflict.remoteDraft?.payload)) {
        try { sessionStorage.setItem(jblDraftKey(conflict.farmer.id), JSON.stringify(conflict.remoteDraft.payload)); } catch (_error) {}
      }
      setJblDraftState('Draft restored · reselect files', 'restored');
    }
    pendingJblDraftConflict = null;
    if (el('jbl-draft-conflict')) el('jbl-draft-conflict').hidden = true;
    if (choice === 'local') saveJblVisitDraft(conflict.farmer, { immediate: true });
  }

  function restoreJblVisitDraft(farmer) {
    const draft = jblLocalDraft(farmer);
    if (applyJblVisitDraft(draft)) {
      setJblDraftState('Draft restored · reselect files', 'restored');
    }
    return draft;
  }

  async function restoreJblVisitServerDraft(farmer, localDraft, inputVersion) {
    const serverDraft = ensureJblServerDraft(farmer);
    if (!serverDraft) return;
    try {
      const remoteDraft = await serverDraft.load();
      const remote = remoteDraft?.payload;
      const localSavedAt = Number(localDraft?.saved_at || 0);
      const remoteSavedAt = Number(remote?.saved_at || 0);
      // Do not overwrite fields the officer has started typing while the
      // network request was in flight. The device-local copy wins ties.
      if (
        remote?.values
        && jblServerDraftFarmerId === String(farmer.id)
        && state().selectedFarmer?.id === farmer.id
        && jblDraftInputVersion === inputVersion
        && remoteSavedAt > localSavedAt
      ) {
        applyJblVisitDraft(remote);
        try { sessionStorage.setItem(jblDraftKey(farmer.id), JSON.stringify(remote)); } catch (_error) {}
        setJblDraftState('Draft restored · reselect files', 'restored');
        if (Number(remote.workflow_revision || 1) !== Number(farmer.workflow_revision || 1)) {
          showJblWorkflowConflict(
            Number(remote.workflow_revision || 1),
            Number(farmer.workflow_revision || 1),
            'This restored draft was created before the latest case update.',
            { saveDraft: false },
          );
        }
      } else if (!localDraft) {
        setJblDraftState('Autosave on', 'ready');
      }
    } catch (_error) {
      // A local copy still protects the current session. The status below is
      // deliberately informative rather than a disruptive autosave toast.
      if (!localDraft) setJblDraftState('Waiting for connection', 'offline');
    }
  }

  async function clearJblVisitDraft(farmer) {
    if (farmer?.id) sessionStorage.removeItem(jblDraftKey(farmer.id));
    if (jblServerDraftFarmerId === String(farmer?.id || '')) {
      const draft = jblServerDraft;
      jblServerDraft = null;
      jblServerDraftFarmerId = '';
      if (draft) {
        try { await draft.clear(); } catch (_error) {}
      }
    }
  }

  function setGpsUnavailableReasonVisible(visible) {
    const wrapper = el('jbl-location-unavailable-wrap');
    const field = el('jbl-location-unavailable');
    if (!wrapper) return;
    wrapper.hidden = !visible;
    if (!visible && field) field.value = '';
  }

  function selectedJblFilesAreValid() {
    const maxBytes = Number(state().jblVisitMediaMaxBytes || 20 * 1024 * 1024);
    const files = jblMediaItems().map(item => item.file);
    const oversize = files.find(file => file.size > maxBytes);
    if (oversize) {
      const maxMb = Math.round(maxBytes / (1024 * 1024));
      deps.showToast(`${oversize.name} is larger than the ${maxMb} MB evidence limit.`, 'error');
      return false;
    }
    const maximumFiles = Number(state().jblVisitMediaMaxFiles || 6);
    if (jblMediaSelections.JBL_VISIT_PHOTO.length > maximumFiles) {
      deps.showToast(`A JBL visit can include at most ${maximumFiles} supporting photos.`, 'error');
      return false;
    }
    const maximumTotalBytes = Number(state().jblVisitMediaMaxTotalBytes || 40 * 1024 * 1024);
    if (files.reduce((total, file) => total + file.size, 0) > maximumTotalBytes) {
      deps.showToast(`JBL visit evidence cannot exceed ${Math.round(maximumTotalBytes / (1024 * 1024))} MB in one submission.`, 'error');
      return false;
    }
    return true;
  }

  const JBL_FORWARD_VISIT_STATUSES = new Set(['Visited, Awaiting Credit Analysis']);

  function clearJblFieldErrors() {
    window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'))?.clear();
    document.querySelectorAll('[data-jbl-field]').forEach(node => {
      node.classList.remove('invalid');
      node.querySelectorAll('[aria-invalid="true"]').forEach(control => control.removeAttribute('aria-invalid'));
    });
    document.querySelectorAll('[data-error-message-for]').forEach(node => { node.textContent = ''; });
  }

  function showJblFieldErrors(errors) {
    clearJblFieldErrors();
    const visibleErrors = {};
    for (const [field, message] of Object.entries(errors || {})) {
      if (!message) continue;
      const category = Object.keys(jblDocumentSlots).find(key => jblDocumentSlots[key].includes(field));
      const target = category ? (category === 'CLIENT_ID' ? 'client_id_files' : 'laf_files') : field;
      visibleErrors[target] = [visibleErrors[target], message].filter(Boolean).join(' ');
    }
    errors = visibleErrors;
    const messages = Object.values(errors);
    if (messages.length) {
      const documents = ['client_id_files','laf_files'].map(key => errors[key]).filter(Boolean);
      deps.showToast('Visit not saved. ' + (documents.join(' ') || messages[0]), 'error');
    }
    const controlFor = field => Array.from(document.querySelector(`[data-jbl-field="${field}"]`)
      ?.querySelectorAll('input:not([type="hidden"]):not([type="file"]),select,textarea,button') || [])
      .find(control => !control.disabled && !control.closest('[hidden],.hidden') && control.getClientRects().length);
    const controller = window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'), {resolveField: controlFor});
    if (controller) {
      const shown = controller.show(errors);
      // Evidence feedback belongs below the card heading, outside its action row.
      document.querySelectorAll('.jbl-document-upload').forEach(card => {
        card.querySelectorAll('.jbl-media-source-actions .miniapp-field-error').forEach(output =>
          card.querySelector('.jbl-media-category-heading').insertAdjacentElement('afterend', output));
      });
      return shown;
    }
    const entries = Object.entries(errors || {}).filter(([, message]) => Boolean(message));
    if (!entries.length) return false;
    entries.forEach(([field, message]) => {
      const wrapper = document.querySelector(`[data-jbl-field="${field}"]`);
      wrapper?.classList.add('invalid');
      const control = controlFor(field);
      control?.setAttribute('aria-invalid', 'true');
      const detail = document.querySelector(`[data-error-message-for="${field}"]`);
      if (detail) detail.textContent = message;
    });
    const first = entries.map(([field]) => controlFor(field)).find(Boolean);
    first?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    window.setTimeout(() => first?.focus(), 180);
    return true;
  }

  function officeDepositHeld() {
    if (!state().selectedFarmer?.is_new_jbl_lead) return false;
    const raw = (el('jbl-new-lead-hb-deposit')?.value || '').trim().replace(/,/g, '');
    return !raw || (Number.isFinite(Number(raw)) && Number(raw) < 5000);
  }

  function updateOfficeDepositHold() {
    const held = officeDepositHeld();
    document.querySelectorAll('[data-jbl-field="visit_date"], [data-jbl-field="next_visit_date"], [data-jbl-field="visit_status"], #jbl-evidence-details, .jbl-support-card, .jbl-comment-section').forEach(node => {
      node.hidden = held;
      node.querySelectorAll('input,select,textarea,button').forEach(control => { control.disabled = held; });
    });
    const button = el('btn-submit-jbl');
    if (button) { button.textContent = held ? 'Save lead awaiting deposit' : 'Log JBL Visit'; button.dataset.mainAction = button.textContent; }
    el('sheet-sub').textContent = held ? 'Save intake for HB follow-up.' : 'Add customer details, then log the first JBL visit.';
  }

  function updateJblOutcomeRequirements({ changed = false } = {}) {
    const status = el('jbl-status')?.value || '';
    const forward = Boolean(state().jblVisitRequirements?.[status]?.forward ?? JBL_FORWARD_VISIT_STATUSES.has(status));
    const occurrence = el('jbl-visit-occurred');
    if (!occurrence) return;
    if (changed) occurrence.value = forward ? 'true' : 'false';
    occurrence.disabled = forward;
    const physical = forward || occurrence.value === 'true';
    const rescheduled = status === 'Rescheduled' && !officeDepositHeld();
    const nextDate = el('jbl-next-visit-date-display');
    if (nextDate) {
      nextDate.closest('[data-jbl-field]').hidden = !rescheduled;
      nextDate.disabled = !rescheduled;
      nextDate.closest('[data-jbl-field]').querySelectorAll('input,button').forEach(control => { control.disabled = !rescheduled; });
      nextDate.required = rescheduled;
      nextDate.setAttribute('aria-required', String(rescheduled));
    }
    document.querySelectorAll('[data-jbl-field="visit_date"], [data-jbl-physical]').forEach(node => { node.hidden = !physical; });
    ['county', 'sub_county', 'village'].forEach(field => {
      const row = document.querySelector(`[data-jbl-field="${field}"]`);
      if (row) {
        row.hidden = !forward && !state().selectedFarmer?.is_new_jbl_lead;
        const input = row.querySelector('input,select');
        input.required = forward || Boolean(state().selectedFarmer?.is_new_jbl_lead);
        input.setAttribute('aria-required', String(input.required));
      }
    });
    el('jbl-date-display')?.setAttribute('aria-required', String(physical));
    document.querySelector('[data-jbl-forward]')?.toggleAttribute('hidden', !forward);
    if (el('jbl-evidence-summary')) el('jbl-evidence-summary').textContent = forward ? 'Required visit evidence and location' : 'Optional evidence';
    if (el('jbl-outcome-help')) {
      el('jbl-outcome-help').textContent = forward ? 'A physical visit, full deposit, location and complete evidence are required to forward.' : '';
      el('jbl-outcome-help').hidden = !forward;
    }
    updateJblRepaymentFields();
    const button = el('btn-submit-jbl');
    if (button) button.textContent = button.dataset.mainAction = physical ? 'Save visit outcome' : 'Save outcome';
  }

  function hasCompleteJblLaf() {
    const selected = jblMediaSelections.LAF || [];
    return Number(state().selectedFarmer?.visit_evidence?.LAF || 0) > 0
      || selected.some(item => item.complete)
      || [0, 1].every(side => selected.some(item => item.side === side));
  }

  function updatePackageOptions(initial) {
    const select = el('jbl-package');
    const input = el('jbl-instalment');
    const missing = el('jbl-no-instalment').checked;
    input.disabled = select.disabled || missing;
    input.required = !input.disabled;
    const amount = missing ? 0 : Number(input.value);
    const months = el('jbl-repayment-tenor').value;
    const entries = Object.entries(state().paymentPackages || {}).map(([key, pkg]) =>
      ({key, name:pkg.name, expected:pkg.instalments[months]}));
    if (amount) entries.sort((a,b) => Math.abs((a.expected ?? Infinity)-amount) - Math.abs((b.expected ?? Infinity)-amount));
    const exact = entries.filter(item => item.expected === amount);
    select.replaceChildren(new Option('Confirm during review', ''));
    for (const item of entries) {
      const delta = Math.abs(item.expected - amount);
      const hint = item.expected && amount ? ' · ' + item.expected.toLocaleString('en-KE') + (delta ? ' (Δ ' + delta.toLocaleString('en-KE') + ')' : ' · Exact') : '';
      const option = new Option(item.name + hint, item.key);
      option.dataset.version = state().paymentPackages[item.key].version || '';
      select.add(option);
    }
    const prior = state().selectedFarmer?.payment_terms;
    select.value = initial && prior?.package?.key && String(prior.months) === months
      ? prior.package.key : exact.length === 1 ? exact[0].key : '';
    el('jbl-match').textContent = amount && !select.value && entries[0]?.expected
      ? 'Closest: ' + entries.filter(item => item.expected).slice(0,2).map(item => item.name + ' · ' + item.expected.toLocaleString('en-KE')).join(' / ') : '';
  }

  function updateJblRepaymentFields() {
    const section = el('jbl-repayment-section');
    if (!section) return;
    const ready = hasCompleteJblLaf();
    const forward = JBL_FORWARD_VISIT_STATUSES.has(el('jbl-status')?.value || '');
    section.hidden = !ready;
    el('jbl-repayment-upload-hint').hidden = ready || !forward;
    const packageSelect = el('jbl-package');
    packageSelect.disabled = el('jbl-no-instalment').disabled = !ready || !forward;
    if (!packageSelect.options.length) {
      el('jbl-instalment').oninput = el('jbl-repayment-tenor').oninput =
        el('jbl-no-instalment').onchange = () => updatePackageOptions(false);
      updatePackageOptions(true);
    } else {
      el('jbl-instalment').disabled = packageSelect.disabled || el('jbl-no-instalment').checked;
      el('jbl-instalment').required = !el('jbl-instalment').disabled;
    }
    ['jbl-repayment-day', 'jbl-repayment-tenor'].forEach(id => {
      const input = el(id);
      input.disabled = !ready || !forward;
      input.required = ready && forward;
      input.setAttribute('aria-required', String(input.required));
    });
    section.querySelectorAll('.required-marker').forEach(marker => { marker.hidden = !forward; });
    el('jbl-repayment-help').textContent = forward ? 'Use the signed LAF. Confirm the package if the amount was rounded.' : 'Not required for this outcome. Existing repayment terms are kept.';
  }

  function validateJblVisitFields() {
    const errors = {};
    if (state().selectedFarmer?.is_new_jbl_lead) {
      if (!el('jbl-new-lead-name')?.value.trim()) errors.customer_name = 'Enter the customer name.';
      if (!/^\d{1,9}$/.test((el('jbl-new-lead-id')?.value || '').trim())) errors.national_id = 'Enter a National ID using 1 to 9 digits only.';
      if (!normalizeKenyanMobile(el('jbl-new-lead-phone')?.value || '')) errors.primary_phone = 'Enter a valid Kenyan mobile number.';
      const raw = (el('jbl-new-lead-hb-deposit')?.value || '').trim().replace(/,/g, '');
      if (raw && (!/^\d+(?:\.\d{1,2})?$/.test(raw) || Number(raw) > 9999999999.99)) errors.deposit_paid_hbg = 'Enter a valid non-negative KES amount with at most two decimal places.';
      if (officeDepositHeld()) {
        if (!el('jbl-county')?.value) errors.county = 'Choose the customer county.';
        if (!el('jbl-sub-county')?.value) errors.sub_county = 'Choose the constituency.';
        return errors;
      }
    }
    const status = el('jbl-status')?.value || '';
    if (!status) errors.visit_status = 'Select the JBL visit outcome.';
    if (status === 'Rescheduled') {
      const planned = el('jbl-next-visit-date')?.value || '';
      const today = state().businessDate || localIsoDate();
      if (!planned) errors.next_visit_date = 'Enter the next visit date.';
      else if (planned < today) errors.next_visit_date = 'Next visit date cannot be earlier than today.';
    }
    const forward = JBL_FORWARD_VISIT_STATUSES.has(status);
    if ((forward || el('jbl-visit-occurred')?.value === 'true') && !el('jbl-date')?.value) errors.visit_date = 'Enter the JBL visit date.';
    if (forward) {
      if (!el('jbl-county')?.value) errors.county = 'Choose the county where this visit was done.';
      if (!el('jbl-sub-county')?.value) errors.sub_county = 'Choose the constituency where this visit was done.';
      const village = el('jbl-village')?.value.trim() || '';
      if (!village) errors.village = 'Enter the village.';
      else if (village.length > 255) errors.village = 'Village must be 255 characters or fewer.';
    }
    Object.entries(jblDocumentSlots).forEach(([category, slots]) => {
      const existing = Number(state().selectedFarmer?.visit_evidence?.[category] || 0);
      if (forward && !jblMediaSelections[category].some(item => item.complete) && (!existing || jblMediaSelections[category].length)) slots.forEach((field, side) => {
        if (!jblMediaSelections[category].some(item => item.side === side)) errors[field] = `Capture ${category === 'CLIENT_ID' ? 'Client ID' : 'LAF'} ${jblDocumentLabels[category][side]}.`;
      });
    });
    if (forward && hasCompleteJblLaf()) {
      const day = el('jbl-repayment-day')?.value.trim() || '';
      if (!el('jbl-no-instalment').checked && !(Number(el('jbl-instalment').value) > 0))
        errors.monthly_instalment = 'Enter the instalment or select Not on LAF.';
      const months = el('jbl-repayment-tenor')?.value.trim() || '';
      if (!/^[0-9]{1,2}$/.test(day) || Number(day) < 1 || Number(day) > 31) errors.repayment_date = 'Enter a repayment day from 1 to 31.';
      if (!/^[0-9]{1,2}$/.test(months) || Number(months) < 1 || Number(months) > 24) errors.repayment_tenor = 'Enter a repayment period from 1 to 24 whole months.';
    }
    if (JBL_FORWARD_VISIT_STATUSES.has(status)) {
      if (!jblMediaSelections.JBL_VISIT_PHOTO.length && !Number(state().selectedFarmer?.visit_evidence?.JBL_VISIT_PHOTO || 0)) errors.jbl_visit_photo_files = 'Add at least one supporting photo for this outcome.';
      const hasCoordinates = Boolean(el('jbl-lat')?.value && el('jbl-lng')?.value);
      if (!hasCoordinates && !el('jbl-location-unavailable')?.value.trim()) {
        errors.capture_location = 'Capture GPS or explain why the visit location was unavailable.';
        setGpsUnavailableReasonVisible(true);
      }
    }
    return errors;
  }

  function showJblWorkflowConflict(expected, actual, message, options = {}) {
    pendingJblWorkflowConflict = { expected, actual };
    const panel = el('jbl-workflow-conflict');
    const detail = el('jbl-workflow-conflict-message');
    if (detail) detail.textContent = `${message || 'Another staff member updated this case.'} You opened revision ${expected}; the case is now revision ${actual}.`;
    if (panel) { panel.hidden = false; panel.focus(); }
    if (el('btn-submit-jbl')) el('btn-submit-jbl').disabled = true;
    if (options.saveDraft !== false) saveJblVisitDraft(state().selectedFarmer, { immediate: true });
  }

  async function reviewLatestJblCase() {
    const farmer = state().selectedFarmer;
    if (!farmer || !pendingJblWorkflowConflict) return;
    const result = await deps.apiFetch(`/farmers/${encodeURIComponent(farmer.id)}/`);
    if (!result.ok || !result.data?.farmer) {
      deps.showToast(result.data?.error || 'The latest case could not be loaded. Retry before submitting.', 'error');
      return;
    }
    Object.assign(farmer, result.data.farmer);
    pendingJblWorkflowConflict = null;
    if (el('jbl-workflow-conflict')) el('jbl-workflow-conflict').hidden = true;
    if (el('btn-submit-jbl')) el('btn-submit-jbl').disabled = false;
    saveJblVisitDraft(farmer, { immediate: true });
    deps.showToast('Latest case loaded. Your draft remains in the form; review it before submitting.', 'info');
  }

  function wireJblVisitDraft(farmer) {
    pendingJblDraftConflict = null;
    jblDraftInputVersion = 0;
    const localDraft = restoreJblVisitDraft(farmer);
    restoreJblVisitServerDraft(farmer, localDraft, jblDraftInputVersion);
    el('jbl-review-latest')?.addEventListener('click', reviewLatestJblCase);
    el('jbl-use-local-draft')?.addEventListener('click', () => resolveJblDraftConflict('local'));
    el('jbl-use-server-draft')?.addEventListener('click', () => resolveJblDraftConflict('server'));
    const form = el('sheet-form');
    if (form) form.oninput = () => {
      jblDraftInputVersion += 1;
      saveJblVisitDraft(farmer);
    };
    if (form) form.onchange = () => {
      jblDraftInputVersion += 1;
      saveJblVisitDraft(farmer);
    };
  }

  // Media capture belongs to both Create lead and existing visits. Recovery
  // wiring is separate: an unsaved lead has no server draft to restore/save.
  function wireJblVisitMedia(farmer) {
    ['jbl-id-media-complete', 'jbl-laf-media-complete', 'jbl-visit-photo-media'].forEach(id => {
      el(id)?.addEventListener('change', () => {
        const input = el(id);
        addJblMediaFiles(input?.dataset.mediaCategory, input?.files, { side: input?.dataset.mediaSide !== undefined ? Number(input.dataset.mediaSide) : null, upload: id.endsWith('-complete') });
        if (input) input.value = '';
        if (!farmer.is_new_jbl_lead) {
          jblDraftInputVersion += 1;
          saveJblVisitDraft(farmer);
        }
      });
    });
    el('sheet-form')?.querySelector('.media-upload-control')?.addEventListener('click', event => {
      const picker = event.target.closest('button[data-input-id]');
      if (picker) {
        el(picker.dataset.inputId)?.click();
        return;
      }
      const swap = event.target.closest('[data-swap-document]');
      if (swap) {
        jblMediaSelections[swap.dataset.swapDocument].forEach(item => { item.side = 1 - item.side; });
        renderJblMediaSelections(); return;
      }
      const cameraButton = event.target.closest('[data-camera-category]');
      if (cameraButton) {
        startJblLiveCamera(cameraButton.dataset.cameraCategory, { side: cameraButton.dataset.cameraSide !== undefined ? Number(cameraButton.dataset.cameraSide) : null });
        return;
      }
      const removeButton = event.target.closest('.jbl-media-remove');
      if (!removeButton) return;
      removeJblMediaItem(removeButton.dataset.mediaCategory, removeButton.dataset.mediaItemId);
      return;
    });
    el('sheet-form')?.querySelector('.media-upload-control')?.addEventListener('click', event => {
      if (event.target.closest('.jbl-media-remove, [data-camera-category], .jbl-media-icon-button')) return;
      const documentPreview = event.target.closest('.jbl-document-slot-preview');
      if (documentPreview) {
        openSelectedJblMediaPreview(documentPreview.dataset.mediaItemId);
        return;
      }
      const previewButton = event.target.closest('.jbl-media-preview-open');
      if (previewButton) {
        openSelectedJblMediaPreview(previewButton.dataset.mediaItemId);
        return;
      }
      const previewItem = event.target.closest('.jbl-media-preview-item');
      if (previewItem) openSelectedJblMediaPreview(previewItem.dataset.mediaItemId);
    });
    el('sheet-form')?.querySelector('.media-upload-control')?.addEventListener('keydown', event => {
      if (event.target.closest('button')) return;
      const previewItem = event.target.closest('.jbl-media-preview-item');
      if (previewItem && ['Enter', ' '].includes(event.key)) {
        event.preventDefault();
        openSelectedJblMediaPreview(previewItem.dataset.mediaItemId);
        return;
      }
    });
  }

  const PORTAL_ACTIVE_WORKFLOW_DRAFT_KEY = 'portal:case-workflow-active';
  const WORKFLOW_DRAFT_CONFIG = {
    credit: {
      fields: ['credit-decision', 'credit-reason-code', 'credit-decision-comment', 'credit-imab', 'credit-customer-no'],
      endpoint: farmerId => `/api/portal/credit-queue/${encodeURIComponent(farmerId)}/draft/`,
    },
    final_review: {
      fields: ['final-decision', 'final-reason-code', 'final-repayment-date', 'final-repayment-tenor', 'final-edit-repayment', 'final-comment'],
      endpoint: farmerId => `/api/portal/final-review-queue/${encodeURIComponent(farmerId)}/draft/`,
    },
  };

  function workflowDraftKey(mode, farmerId) { return `portal:${mode}-draft:${farmerId}`; }

  function workflowDraftValues(mode) {
    const values = {};
    (WORKFLOW_DRAFT_CONFIG[mode]?.fields || []).forEach(id => { values[id] = el(id)?.value || ''; });
    return values;
  }

  function setWorkflowDraftState(message, stateName) {
    const status = el('workflow-draft-state');
    if (!status) return;
    status.textContent = message;
    status.dataset.state = stateName || '';
  }

  function localWorkflowDraft(farmer, mode) {
    const key = workflowDraftKey(mode, farmer.id);
    try {
      const draft = JSON.parse(sessionStorage.getItem(key) || 'null');
      return draft?.values ? draft : null;
    } catch (_error) {
      sessionStorage.removeItem(key);
      return null;
    }
  }

  function applyWorkflowDraft(draft, mode) {
    if (!draft?.values) return false;
    Object.entries(draft.values).forEach(([id, value]) => {
      const field = el(id);
      if (field) field.value = value;
    });
    if (mode === 'credit') {
      el('credit-imab')?.dispatchEvent(new Event('change'));
      el('credit-decision')?.dispatchEvent(new Event('change'));
      el('credit-reason-code')?.dispatchEvent(new Event('change'));
    }
    if (mode === 'final_review') {
      const editor = el('final-repayment-editor');
      if (editor) {
        const modeValue = draft.values['final-edit-repayment'];
        editor.open = modeValue === 'true' || modeValue === undefined && ['final-repayment-date', 'final-repayment-tenor'].some(id => draft.values[id] !== undefined && draft.values[id] !== el(id)?.dataset.savedValue);
        syncFinalRepaymentFields();
      }
      el('final-decision')?.dispatchEvent(new Event('change'));
      el('final-reason-code')?.dispatchEvent(new Event('change'));
    }
    return true;
  }

  function ensureWorkflowServerDraft(farmer, mode) {
    const config = WORKFLOW_DRAFT_CONFIG[mode];
    if (!config || !farmer?.id || !window.MiniAppUtils?.createServerDraft) return null;
    const key = `${mode}:${farmer.id}`;
    if (workflowServerDraft && workflowServerDraftKey === key) return workflowServerDraft;
    workflowServerDraftKey = key;
    workflowServerDraft = window.MiniAppUtils.createServerDraft({
      workflow: `portal_${mode}`,
      contextKey: String(farmer.id),
      baseUrl: config.endpoint(farmer.id),
      initData: () => deps.tg?.initData || '',
      requestId,
      onSaving: () => setWorkflowDraftState('Saving…', 'saving'),
      onSaved: () => setWorkflowDraftState('Saved', 'saved'),
      onError: () => setWorkflowDraftState('Saved on this device', 'local-only'),
      onCleared: () => setWorkflowDraftState('', ''),
    });
    return workflowServerDraft;
  }

  function saveWorkflowDraft(farmer, mode, { immediate = false } = {}) {
    const config = WORKFLOW_DRAFT_CONFIG[mode];
    if (!config || !farmer?.id || !el(config.fields[0])) return null;
    const draft = { farmer_id: farmer.id, mode, values: workflowDraftValues(mode), saved_at: Date.now() };
    try {
      sessionStorage.setItem(workflowDraftKey(mode, farmer.id), JSON.stringify(draft));
      sessionStorage.setItem(PORTAL_ACTIVE_WORKFLOW_DRAFT_KEY, JSON.stringify({ farmer_id: farmer.id, mode }));
    } catch (_error) {}
    const serverDraft = ensureWorkflowServerDraft(farmer, mode);
    if (!serverDraft || !navigator.onLine) return draft;
    const save = immediate ? serverDraft.save(draft) : serverDraft.schedule(draft);
    if (immediate && save?.catch) save.catch(() => {});
    return draft;
  }

  async function restoreWorkflowServerDraft(farmer, mode, localDraft, inputVersion) {
    const serverDraft = ensureWorkflowServerDraft(farmer, mode);
    if (!serverDraft) return;
    try {
      const remote = (await serverDraft.load())?.payload;
      if (
        remote?.values
        && workflowServerDraftKey === `${mode}:${farmer.id}`
        && String(state().selectedFarmer?.id || '') === String(farmer.id)
        && state().activeMode === mode
        && workflowDraftInputVersion === inputVersion
        && Number(remote.saved_at || 0) > Number(localDraft?.saved_at || 0)
      ) {
        applyWorkflowDraft(remote, mode);
        sessionStorage.setItem(workflowDraftKey(mode, farmer.id), JSON.stringify(remote));
        setWorkflowDraftState('Draft restored', 'restored');
      } else if (!localDraft) {
        setWorkflowDraftState('Autosave on', 'ready');
      }
    } catch (_error) {
      if (!localDraft) setWorkflowDraftState('Waiting for connection', 'offline');
    }
  }

  function wireWorkflowDraft(farmer, mode) {
    workflowDraftInputVersion = 0;
    const localDraft = localWorkflowDraft(farmer, mode);
    if (applyWorkflowDraft(localDraft, mode)) setWorkflowDraftState('Draft restored', 'restored');
    restoreWorkflowServerDraft(farmer, mode, localDraft, workflowDraftInputVersion);
    const recordEdit = () => {
      workflowDraftInputVersion += 1;
      saveWorkflowDraft(farmer, mode);
    };
    const form = el('sheet-form');
    if (form) {
      form.oninput = recordEdit;
      form.onchange = recordEdit;
    }
  }

  async function clearWorkflowDraft(farmer, mode) {
    if (farmer?.id) sessionStorage.removeItem(workflowDraftKey(mode, farmer.id));
    sessionStorage.removeItem(PORTAL_ACTIVE_WORKFLOW_DRAFT_KEY);
    if (workflowServerDraftKey === `${mode}:${farmer?.id || ''}`) {
      const draft = workflowServerDraft;
      workflowServerDraft = null;
      workflowServerDraftKey = '';
      if (draft) {
        try { await draft.clear(); } catch (_error) {}
      }
    }
  }

  function wireGpsButton() {
    const btn = el('btn-gps');
    if (!btn) return;
    btn.addEventListener('click', () => {
      if (!navigator.geolocation) {
        setGpsUnavailableReasonVisible(true);
        deps.showToast('GPS is not supported by your browser', 'error');
        return;
      }
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-inline" aria-hidden="true"></span><span>Capturing</span>';
      navigator.geolocation.getCurrentPosition(
        position => {
          const lat = position.coords.latitude;
          const lng = position.coords.longitude;
          el('jbl-lat').value = lat;
          el('jbl-lng').value = lng;
          setGpsUnavailableReasonVisible(false);
          window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'))?.clearField('capture_location');
          const gpsField = document.querySelector('[data-jbl-field="capture_location"]');
          gpsField?.classList.remove('invalid');
          gpsField?.querySelectorAll('[aria-invalid]').forEach(control => control.removeAttribute('aria-invalid'));
          const gpsError = gpsField?.querySelector('[data-error-message-for="capture_location"]');
          if (gpsError) gpsError.textContent = '';
          const coords = el('gps-coords');
          coords.textContent = `${lat.toFixed(6)}, ${lng.toFixed(6)}`;
          coords.classList.add('gps-captured');
          initMap(lat, lng);
          btn.innerHTML = '<i data-lucide="check" aria-hidden="true"></i><span>Recapture</span>';
          btn.disabled = false;
          if (window.lucide) window.lucide.createIcons();
          deps.showToast('GPS location captured', 'success');
        },
        error => {
          btn.disabled = false;
          btn.innerHTML = 'Try Capture Again';
          let msg = 'Failed to get location';
          if (error.code === error.PERMISSION_DENIED) msg = 'Location permission denied';
          else if (error.code === error.POSITION_UNAVAILABLE) msg = 'Location unavailable';
          else if (error.code === error.TIMEOUT) msg = 'Location request timed out';
          const coords = el('gps-coords');
          if (coords) {
            coords.classList.remove('gps-captured');
            coords.innerHTML = `${deps.escapeHtml(msg)}${error.code === error.PERMISSION_DENIED ? ' <button type="button" class="btn btn-secondary gps-settings-button" id="gps-open-settings">Open location settings</button>' : ''}`;
            coords.querySelector('#gps-open-settings')?.addEventListener('click', openLocationSettings);
          }
          setGpsUnavailableReasonVisible(true);
          deps.showToast(msg, 'error');
        },
        { enableHighAccuracy: true, timeout: 8000, maximumAge: 0 }
      );
    });
  }

  function openLocationSettings() {
    // Telegram does not expose a portable OS-settings API. Android accepts
    // this intent in most clients; other platforms receive a clear fallback.
    const isAndroid = /Android/i.test(navigator.userAgent || '');
    const settingsUrl = isAndroid
      ? 'intent:#Intent;action=android.settings.LOCATION_SOURCE_SETTINGS;end'
      : '';
    try {
      if (settingsUrl) window.location.href = settingsUrl;
      else deps.showToast('Open phone Settings → Privacy/Location and allow Telegram to use your location, then try again.', 'error');
    } catch (error) {
      deps.showToast('Open your phone settings and enable Location for Telegram.', 'error');
    }
  }

  function buildCreditForm(farmer) {
    const creditRecheck = ['invalidated', 'expired'].includes(farmer.approvals?.credit?.state)
      ? '<p class="field-help" role="status">Credit approval needs a fresh review. Check the updated case details, then record a new decision.</p>'
      : '';
    const currentDecision = farmer.credit_decision || 'Pending';
    const decisionOptions = [...new Set([...state().metaDecisions, ...(canWithdraw(farmer) ? ['Withdrawn'] : [])])].filter(decision => decision !== 'Pending').map(decision =>
      `<option value="${deps.escapeHtml(decision)}"${currentDecision === decision ? ' selected' : ''}>${deps.escapeHtml(decision === 'Deferred / On Hold' ? 'Deferred' : decision)}</option>`
    ).join('');
    const currentImabStatus = farmer.imab_created || 'Pending';
    const imabValues = state().metaImabOptions.length ? [...state().metaImabOptions] : ['Yes', 'No', 'Pending'];
    if (!imabValues.includes('Pending')) imabValues.push('Pending');
    const imabOptions = imabValues.map(value =>
      `<option value="${deps.escapeHtml(value)}"${currentImabStatus === value ? ' selected' : ''}>${deps.escapeHtml(value)}</option>`
    ).join('');
    const customerNoDisabled = currentImabStatus !== 'Yes';
    const spinReferences = (farmer.spin_references || []).map((reference, index) => {
      const links = (reference.links || []).map(link => `<a class="media-link" href="${deps.escapeHtml(link.url)}" target="_blank" rel="noopener">${deps.escapeHtml(link.label)}</a>`).join('');
      const names = (reference.attachment_names || []).map(name => deps.escapeHtml(name)).join(', ');
      return `<article class="credit-reference"><div><strong>${deps.escapeHtml(reference.request_type || `SPIN/CRB request ${index + 1}`)}</strong><small>${deps.escapeHtml(reference.status || '')}${reference.created_at ? ` · ${deps.escapeHtml(deps.fmtDate(reference.created_at))}` : ''}</small></div>${links || (names ? `<small>Uploaded: ${names}</small>` : '<small>No report link recorded yet.</small>')}</article>`;
    }).join('');
    return `
      ${creditRecheck}
      <div class="form-section form-grid credit-analysis-form">
        ${spinReferences ? `<div class="credit-reference-panel"><div class="field-help"><strong>SPIN / CRB reference</strong> · reports already uploaded for this customer</div>${spinReferences}</div>` : ''}
        <div class="form-row"><label>Credit Decision <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label><select id="credit-decision" aria-required="true"><option value="">- Select a decision -</option>${decisionOptions}</select></div>
        <div class="form-row" id="credit-imab-row"${currentDecision !== 'Approved' ? ' hidden' : ''}><label for="credit-imab">Created on iMAB? <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label><select id="credit-imab">${imabOptions}</select></div>
        ${decisionReasonMarkup('credit', true)}
        <div class="form-row form-row-wide credit-customer-number-row" id="credit-customer-number-row"${currentDecision !== 'Approved' ? ' hidden' : ''}>
          <span class="credit-customer-number-heading"><label>Customer No.</label><span id="credit-imab-help" class="field-help credit-customer-requirement">${customerNoDisabled ? 'Available after iMAB creation' : 'Required before Head of Rural review'}</span></span>
          <input type="text" id="credit-customer-no" inputmode="numeric" pattern="[0-9]*" placeholder="IMAB customer number" value="${deps.escapeHtml(farmer.customer_no || '')}"${customerNoDisabled ? ' disabled' : ''}>
        </div>
        <p id="workflow-draft-state" class="field-help jbl-draft-state form-row-wide" aria-live="polite" title="Form fields save automatically.">Autosave on</p>
      </div>
      ${productConfigurationMarkup(farmer, 'credit_decision')}
    `;
  }

  function decisionReasonMarkup(prefix, includeOtherNote) {
    return `<div class="form-row form-row-wide decision-reason-row" id="${prefix}-reason-row" hidden>
      <label for="${prefix}-reason-code">Decision reason <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label>
      <select id="${prefix}-reason-code"><option value="">- Select a reason -</option></select>
      <small class="jbl-field-error" id="${prefix}-reason-error" role="alert"></small>
    </div>${includeOtherNote ? `<div class="form-row form-row-wide decision-other-note" id="${prefix}-other-note-row" hidden>
      <label for="${prefix}-decision-comment">Comment <span id="${prefix}-comment-required" class="required-marker" aria-hidden="true" hidden>*</span></label>
      <textarea id="${prefix}-decision-comment" rows="2" placeholder="Briefly explain the decision"></textarea>
      <small class="jbl-field-error" id="${prefix}-comment-error" role="alert"></small>
      ${prefix === 'credit' ? voiceWidget('credit_decision_comment', 'credit-decision-comment') : ''}
    </div>` : ''}`;
  }

  function decisionNeedsReason(value) {
    return ['Rejected', 'Rejected by JBL', 'Deferred / On Hold'].includes(String(value || '').trim());
  }

  function wireDecisionReasonFields(prefix) {
    const decision = el(`${prefix}-decision`) || (prefix === 'jbl' ? el('jbl-status') : null);
    const reason = el(`${prefix}-reason-code`);
    const reasonRow = el(`${prefix}-reason-row`);
    const note = el(`${prefix}-decision-comment`) || (prefix === 'final' ? el('final-comment') : prefix === 'jbl' ? el('jbl-comment') : null);
    const noteRow = el(`${prefix}-other-note-row`);
    const noteRequiredMarker = el(`${prefix}-comment-required`);
    if (!decision || !reason || !reasonRow) return;
    const syncReason = () => {
      const required = decisionNeedsReason(decision.value);
      const withdrawn = decision.value === 'Withdrawn';
      const kind = decision.value === 'Deferred / On Hold' ? 'deferred' : 'rejected';
      if (reason.dataset.kind !== kind) {
        reason.innerHTML = '<option value="">Select a reason</option>' + (state().metaPipelineReasons?.[kind] || []).map(item => `<option value="${deps.escapeHtml(item.value)}">${deps.escapeHtml(item.label)}</option>`).join('');
        reason.dataset.kind = kind;
      }
      reasonRow.hidden = !required;
      reason.required = required;
      reason.setAttribute('aria-required', String(required));
      if (!required) {
        reason.value = '';
        if (el(`${prefix}-reason-error`)) el(`${prefix}-reason-error`).textContent = '';
      }
      const needsNote = withdrawn || required && ['r07','d12'].includes(reason.value);
      if (prefix === 'jbl') {
        const help = el('jbl-reason-error');
        if (help) help.textContent = reason.value === 'r05' ? 'Consent refused or cannot be obtained; use Deferred if the decision is pending.' : reason.value === 'd05' ? 'Additional livestock is expected before proceeding.' : needsNote ? 'Explain the other reason in Comment.' : '';
      }
      if (noteRow) noteRow.hidden = !(required || withdrawn);
      if (noteRequiredMarker) noteRequiredMarker.hidden = !needsNote;
      if (note) {
        note.required = needsNote;
        note.setAttribute('aria-required', String(needsNote));
        if (!needsNote && el(`${prefix}-comment-error`)) el(`${prefix}-comment-error`).textContent = '';
      }
      const submit = el(prefix === 'jbl' ? 'btn-submit-jbl' : prefix === 'credit' ? 'btn-submit-credit' : 'btn-submit-final');
      if (submit) {
        submit.dataset.decisionLabel ||= submit.textContent;
        submit.textContent = submit.dataset.mainAction = withdrawn ? 'Save Status' : submit.dataset.decisionLabel;
      }
    };
    decision.addEventListener('change', syncReason);
    reason.addEventListener('change', syncReason);
    syncReason();
  }

  function validateDecisionReason(prefix, decisionValue, commentValue = '') {
    const reason = el(`${prefix}-reason-code`);
    const reasonError = el(`${prefix}-reason-error`);
    const comment = el(`${prefix}-decision-comment`) || (prefix === 'final' ? el('final-comment') : prefix === 'jbl' ? el('jbl-comment') : null);
    const commentError = el(`${prefix}-comment-error`);
    if (reasonError) reasonError.textContent = '';
    if (commentError) commentError.textContent = '';
    if (!decisionNeedsReason(decisionValue)) return '';
    if (!reason?.value) {
      if (reasonError) reasonError.textContent = 'Choose a reason for this decision.';
      reason?.focus();
      return null;
    }
    if (['r07','d12'].includes(reason.value) && !String(comment?.value || commentValue || '').trim()) {
      if (commentError) commentError.textContent = 'Explain the decision when reason is Other.';
      (comment || el('final-comment'))?.focus();
      return null;
    }
    return reason.value;
  }

  function decisionFieldErrors(prefix, decisionValue) {
    if (!decisionNeedsReason(decisionValue)) return {};
    const reason = el(`${prefix}-reason-code`);
    const comment = el(`${prefix}-decision-comment`) || el(prefix === 'final' ? 'final-comment' : 'jbl-comment');
    if (!reason?.value) return {[`${prefix}-reason-code`]: 'Choose a reason for this decision.'};
    return ['r07', 'd12'].includes(reason.value) && !String(comment?.value || '').trim()
      ? {[comment.id]: 'Explain the decision when reason is Other.'} : {};
  }

  function portalFormErrors() {
    const mode = state().activeMode;
    if (mode === 'jbl_visit') return {...validateJblVisitFields(), ...decisionFieldErrors('jbl', el('jbl-status')?.value)};
    if (mode === 'credit') {
      const decision = el('credit-decision')?.value || '';
      const errors = {...decisionFieldErrors('credit', decision)};
      if (!decision) errors['credit-decision'] = 'Choose the credit decision.';
      if (decision === 'Approved') {
        if (el('credit-imab')?.value !== 'Yes') errors['credit-imab'] = 'Create the customer in IMAB before sending for review.';
        if (!(el('credit-customer-no')?.value || '').replace(/[^0-9]/g, '')) errors['credit-customer-no'] = 'Enter the IMAB Customer No.';
      }
      return errors;
    }
    if (mode === 'final_review') {
      const decision = el('final-decision')?.value || '';
      return {...decisionFieldErrors('final', decision), ...(!decision ? {'final-decision': 'Choose the final decision.'} : {})};
    }
    return {};
  }

  function wireCreditImabFields() {
    const decision = el('credit-decision');
    const imab = el('credit-imab');
    const customerNo = el('credit-customer-no');
    const help = el('credit-imab-help');
    if (!imab || !customerNo) return;
    const sync = () => {
      const approved = decision?.value === 'Approved';
      if (el('credit-imab-row')) el('credit-imab-row').hidden = !approved;
      if (el('credit-customer-number-row')) el('credit-customer-number-row').hidden = !approved;
      const requirements = el('sheet-form')?.querySelector('.product-configuration');
      if (requirements) requirements.hidden = !approved;
      imab.required = approved;
      imab.setAttribute('aria-required', String(approved));
      imab.disabled = !approved;
      const enabled = approved && imab.value === 'Yes';
      customerNo.disabled = !enabled;
      customerNo.required = enabled;
      if (help) {
        help.textContent = enabled
          ? 'Required before Head of Rural review'
          : 'Available after iMAB creation';
      }
    };
    imab.addEventListener('change', sync);
    decision?.addEventListener('change', sync);
    sync();
  }

  function productConfigurationControl(item, value, dataName) {
    const data = `${dataName}="${deps.escapeHtml(item.key)}"`;
    if (['boolean', 'checkbox', 'eligibility'].includes(item.type)) {
      return `<label class="checkbox-row"><input type="checkbox" ${data}${value === true ? ' checked' : ''}><span>Confirmed</span></label>`;
    }
    if (item.type === 'choice') {
      return `<select ${data}><option value="">Choose</option>${(item.options || []).map(option => `<option value="${deps.escapeHtml(option)}"${value === option ? ' selected' : ''}>${deps.escapeHtml(option)}</option>`).join('')}</select>`;
    }
    const type = item.type === 'date' ? 'date' : ['number', 'money', 'amount'].includes(item.type) ? 'number' : 'text';
    return `<input type="${type}" ${data} value="${deps.escapeHtml(value ?? '')}"${type === 'number' ? ' step="any" inputmode="decimal"' : ''}${item.type === 'document' ? ' placeholder="Document reference or evidence note"' : ''}>`;
  }

  function productConfigurationMarkup(farmer, stage) {
    const terms = farmer.product_terms || {};
    const requirements = (terms.requirements || []).filter(item =>
      item.enforcement_stage === stage && (!item.workflow || item.workflow === 'jawabu_portal')
    );
    const attributes = (terms.custom_attributes || []).filter(item =>
      !(item.workflows || []).length || item.workflows.includes('jawabu_portal')
    );
    if (!requirements.length && !attributes.length) return '';
    const requirementRows = requirements.map(item => `<div class="form-row"><label>${deps.escapeHtml(item.label)}${item.required ? ' *' : ''}</label>${item.description ? `<small class="field-help">${deps.escapeHtml(item.description)}</small>` : ''}${productConfigurationControl(item, farmer.product_requirements?.[item.key], 'data-product-requirement')}</div>`).join('');
    const attributeRows = attributes.map(item => `<div class="form-row"><label>${deps.escapeHtml(item.label)}${item.required ? ' *' : ''}</label>${item.help_text ? `<small class="field-help">${deps.escapeHtml(item.help_text)}</small>` : ''}${productConfigurationControl(item, farmer.product_custom_values?.[item.key] ?? item.default, 'data-product-custom')}</div>`).join('');
    return `<div class="form-section form-grid product-configuration"><div class="form-row form-row-wide"><strong>${deps.escapeHtml(terms.product_name || farmer.payment_product || 'Product')} requirements</strong></div>${requirementRows}${attributeRows}</div>`;
  }

  function collectProductConfiguration() {
    const requirementEvidence = {};
    const customValues = {};
    el('sheet-form')?.querySelectorAll('[data-product-requirement]').forEach(input => {
      requirementEvidence[input.dataset.productRequirement] = input.type === 'checkbox' ? input.checked : input.value;
    });
    el('sheet-form')?.querySelectorAll('[data-product-custom]').forEach(input => {
      customValues[input.dataset.productCustom] = input.type === 'checkbox' ? input.checked : input.value;
    });
    return { requirementEvidence, customValues };
  }

  function buildFinalReviewForm(farmer) {
    const finalRecheck = ['invalidated', 'expired'].includes(farmer.approvals?.final_review?.state)
      ? '<p class="field-help" role="status">Head of Rural approval needs a fresh review. Check the updated case details, then record a new decision.</p>'
      : '';
    const decisionOptions = [...new Set([...state().metaFinalDecisions, ...(canWithdraw(farmer) ? ['Withdrawn'] : [])])].map(decision =>
      `<option value="${deps.escapeHtml(decision)}"${farmer.final_decision === decision ? ' selected' : ''}>${deps.escapeHtml(decision === 'Deferred / On Hold' ? 'Deferred' : decision)}</option>`
    ).join('');
    const phoneDigits = String(farmer.primary_phone || '').replace(/\D/g, '');
    const phone = phoneDigits.startsWith('0')
      ? `254${phoneDigits.slice(1)}`
      : phoneDigits;
    return `
      ${finalRecheck}
      <div class="form-section form-grid final-review-grid">
        <div class="form-row">
          <label>Client Phone</label>
          <div class="phone-action-field">
            <span data-miniapp-phone>${deps.escapeHtml(farmer.primary_phone || '-')}</span>
            ${phone ? `<a class="phone-call-button" href="tel:+${phone}" aria-label="Call ${deps.escapeHtml(farmer.primary_phone || 'client')}" title="Call customer"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.12 4.18 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.9.33 1.77.63 2.6a2 2 0 0 1-.45 2.11L8.02 9.7a16 16 0 0 0 6.28 6.28l1.27-1.27a2 2 0 0 1 2.11-.45c.83.3 1.7.51 2.6.63A2 2 0 0 1 22 16.92Z"/></svg><span class="sr-only">Call customer</span></a>` : ''}
          </div>
        </div>
        <div class="form-row"><label>Final Decision <span class="required-marker" aria-hidden="true">*</span><span class="sr-only"> required</span></label><select id="final-decision" aria-required="true"><option value="">- Select -</option>${decisionOptions}</select></div>
        ${decisionReasonMarkup('final', false)}
        <div class="form-row form-row-wide">
          <details id="final-repayment-editor"><summary title="Edit repayment terms" aria-label="Edit repayment terms"><span class="field-help">Repayment day: <strong>${deps.escapeHtml(farmer.repayment_day_label || 'Not captured')}</strong> · Period: <strong>${farmer.repayment_tenor_months ? deps.escapeHtml(farmer.repayment_tenor_months) + ' months' : 'Not captured'}</strong></span><span class="final-repayment-toggle"><i data-lucide="pencil" aria-hidden="true"></i></span></summary>
            <div class="form-section form-grid">
              <div class="form-row"><label for="final-repayment-date">Repayment day</label><input type="number" id="final-repayment-date" min="1" max="31" step="1" inputmode="numeric" placeholder="5th or 12th" value="${deps.escapeHtml(farmer.repayment_day || '')}" data-saved-value="${deps.escapeHtml(farmer.repayment_day || '')}" disabled></div>
              <div class="form-row"><label for="final-repayment-tenor">Period (months)</label><input type="number" id="final-repayment-tenor" min="1" max="120" step="1" inputmode="numeric" placeholder="Months" value="${deps.escapeHtml(farmer.repayment_tenor_months || '')}" data-saved-value="${deps.escapeHtml(farmer.repayment_tenor_months || '')}" disabled></div>
            </div>
            <small class="field-help">Corrections save with this final review and appear in Case History.</small>
          </details><input type="hidden" id="final-edit-repayment" value="false">
        </div>
        <div class="form-row form-row-wide final-comment-row"><label for="final-comment">After-call Comments <span id="final-comment-required" class="required-marker" aria-hidden="true" hidden>*</span></label><button type="button" id="final-ready-comment" class="btn btn-secondary final-comment-shortcut"${farmer.final_decision !== 'Approved' ? ' hidden' : ''}>READY FOR INSTALLATION &amp; PAYMENT</button><textarea id="final-comment" rows="3" placeholder="Add call notes or other details">${deps.escapeHtml(farmer.final_decision_comment || '')}</textarea><small class="jbl-field-error" id="final-comment-error" role="alert"></small>${voiceWidget('final_decision_comment', 'final-comment')}</div>
        <p id="workflow-draft-state" class="field-help jbl-draft-state form-row-wide" aria-live="polite" title="Form fields save automatically.">Autosave on</p>
      </div>
      ${productConfigurationMarkup(farmer, 'final_decision')}
    `;
  }

  function syncFinalRepaymentFields() {
    const editor = el('final-repayment-editor');
    if (!editor) return;
    el('final-edit-repayment').value = String(editor.open);
    ['final-repayment-date', 'final-repayment-tenor'].forEach(id => { el(id).disabled = !editor.open; });
  }

  function wireFinalRepaymentFields(farmer) {
    const editor = el('final-repayment-editor');
    editor?.addEventListener('toggle', () => {
      syncFinalRepaymentFields();
      saveWorkflowDraft(farmer, 'final_review');
    });
    syncFinalRepaymentFields();
  }

  function wireFinalCommentShortcut() {
    const decision = el('final-decision');
    const button = el('final-ready-comment');
    const comment = el('final-comment');
    if (!decision || !button || !comment) return;
    const phrase = 'READY FOR INSTALLATION & PAYMENT';
    const sync = () => {
      button.hidden = decision.value !== 'Approved';
      button.disabled = comment.value.toUpperCase().includes(phrase);
    };
    decision.addEventListener('change', sync);
    comment.addEventListener('input', sync);
    button.addEventListener('click', () => {
      if (decision.value !== 'Approved' || comment.value.toUpperCase().includes(phrase)) return;
      comment.value = phrase + (comment.value.trim() ? `\n${comment.value}` : '');
      comment.dispatchEvent(new Event('input', { bubbles: true }));
      comment.focus();
    });
    sync();
  }

  function toggleClientMedia(farmerId) {
    const button = el('btn-view-client-media');
    const target = el('final-client-media');
    if (!farmerId || !target) return;
    if (!target.hidden) {
      target.hidden = true;
      el('sheet-overlay')?.classList.remove('client-media-open');
      if (button) {
        button.setAttribute('aria-expanded', 'false');
        const label = button.querySelector('.sheet-action-label');
        if (label) label.textContent = button.dataset.collapsedLabel || 'View client media';
      }
      return;
    }
    target.hidden = false;
    el('sheet-overlay')?.classList.add('client-media-open');
    if (button) {
      button.setAttribute('aria-expanded', 'true');
      const label = button.querySelector('.sheet-action-label');
      if (label) label.textContent = button.dataset.expandedLabel || 'Hide client media';
    }
    if (target.dataset.loaded === 'true') return;
    loadClientMedia(farmerId);
  }

  async function loadClientMedia(farmerId) {
    const button = el('btn-view-client-media');
    const target = el('final-client-media');
    if (!farmerId || !target) return;
    button && (button.disabled = true);
    target.innerHTML = '<span class="field-help">Loading client media...</span>';
    try {
      const result = await deps.apiFetch('/jbl-queue/' + encodeURIComponent(farmerId) + '/media/list/');
      const media = result.data?.media || [];
      if (!result.ok || !result.data?.ok) {
        target.innerHTML = `<span class="field-help">${deps.escapeHtml(result.data?.error || 'Could not load client media.')}</span>`;
        return;
      }
      target.dataset.farmerId = farmerId;
      target.dataset.loaded = 'true';
      renderClientMediaLinks(media, target);
      return;
    } catch (error) {
      target.innerHTML = '<span class="field-help">Could not load client media. Check your connection and retry.</span>';
    } finally {
      if (button) button.disabled = false;
    }
  }

  function renderClientMediaLinks(media, target) {
    target.innerHTML = media.length
      ? media.map((item, index) => {
        const isPhoto = item.category === 'JBL_VISIT_PHOTO';
        const isLaf = item.category === 'LAF';
        const categoryLabel = item.category === 'CLIENT_ID' ? 'Client ID' : isPhoto ? 'Supporting Photo' : isLaf ? 'Signed LAF Document' : 'Client Media';
        const icon = item.category === 'CLIENT_ID' ? 'contact' : isPhoto ? 'image' : isLaf ? 'file-text' : 'paperclip';
        const categoryClass = item.category === 'CLIENT_ID' ? ' client-media-id' : isPhoto ? ' client-media-photo' : isLaf ? ' client-media-laf' : ' client-media-legacy';
        return `
        <article class="client-media-item${categoryClass}">
          <div class="client-media-summary">
            <span class="client-media-type-icon"><i data-lucide="${icon}" aria-hidden="true"></i></span>
            <span class="client-media-copy"><span class="client-media-category">${categoryLabel}</span><span class="client-media-name">${deps.escapeHtml(item.name || `Client media ${index + 1}`)}</span></span>
          </div>
          <div class="client-media-actions">
            ${item.preview_url
              ? `<button type="button" class="media-link media-preview-link" data-media-index="${index}"><i data-lucide="eye" aria-hidden="true"></i><span>View</span></button>`
              : '<span class="media-link media-link-unavailable">No preview</span>'}
            ${item.open_url
              ? `<button type="button" class="media-link media-external-link" data-media-external-index="${index}" title="Open externally" aria-label="Open externally"><i data-lucide="external-link" aria-hidden="true"></i></button>`
              : ''}
          </div>
        </article>
      `;
      }).join('')
      : '<span class="field-help">No Client ID, LAF, or supporting photo has been uploaded for this client.</span>';
    trackDrive(target, media, renderClientMediaLinks);
    target.querySelectorAll('.media-preview-link').forEach(link => {
      link.addEventListener('click', () => {
        const item = media[Number(link.dataset.mediaIndex)];
        if (item) openClientMediaPreview(item, media);
      });
    });
    target.querySelectorAll('.media-external-link').forEach(link => {
      link.addEventListener('click', () => {
        const item = media[Number(link.dataset.mediaExternalIndex)];
        if (item) openClientMediaExternally(item, target, link);
      });
    });
    if (window.lucide) window.lucide.createIcons();
  }

  async function openClientMediaExternally(item, target, button) {
    const farmerId = target.dataset.farmerId;
    if (!farmerId) return;
    const originalContent = button.innerHTML;
    button.disabled = true;
    button.innerHTML = '<span class="spinner-inline" aria-hidden="true"></span><span class="sr-only">Preparing media</span>';
    try {
      // Refresh immediately before launching because the short-lived external
      // link is intentionally not reusable after a staff member waits in the
      // case for a while. The new link remains scoped to this attachment.
      const result = await deps.apiFetch('/jbl-queue/' + encodeURIComponent(farmerId) + '/media/list/');
      const latest = (result.data?.media || []).find(candidate => String(candidate.id) === String(item.id));
      if (!result.ok || !latest?.open_url) {
        throw new Error(result.data?.error || 'Could not prepare this media for download.');
      }
      deps.openPortalLink(latest.open_url);
    } catch (error) {
      deps.showToast(error.message || 'Could not open this media externally.', 'error');
    } finally {
      button.disabled = false;
      button.innerHTML = originalContent;
      if (window.lucide) window.lucide.createIcons();
    }
  }

  function closeMediaViewer({ restoreFocus = true } = {}) {
    jblPreviewSequence += 1;
    mediaPreviewController?.abort();
    mediaPreviewController = null;
    el('media-viewer-overlay')?.classList.remove('open');
    const content = el('media-viewer-content');
    if (content) {
      content.replaceChildren();
      content.classList.remove('jbl-selection-preview-active', 'portal-gallery-active');
    }
    if (activeMediaObjectUrl) {
      if (window.SecureMediaViewer) window.SecureMediaViewer.revoke(activeMediaObjectUrl);
      else URL.revokeObjectURL(activeMediaObjectUrl);
      activeMediaObjectUrl = '';
    }
    activeJblSelectionPreviewId = '';
    clientMediaGallery = [];
    clientMediaIndex = -1;
    if (restoreFocus) {
      if (mediaReturnFocus?.isConnected) mediaReturnFocus.focus({ preventScroll: true });
      mediaReturnFocus = null;
    }
  }

  function mediaPreviewHeaders() {
    const fromPortalApi = deps.portalApi?.initDataHeader?.(deps.tg) || {};
    if (Object.keys(fromPortalApi).length) return { ...fromPortalApi, 'X-Request-ID': requestId() };
    return deps.tg?.initData
      ? { 'X-Telegram-Init-Data': deps.tg.initData, 'X-Request-ID': requestId() }
      : { 'X-Request-ID': requestId() };
  }

  async function openClientMediaPreview(item, gallery = [item], startAtEnd = false) {
    const overlay = el('media-viewer-overlay');
    const title = el('media-viewer-title');
    const sub = el('media-viewer-sub');
    const content = el('media-viewer-content');
    if (!overlay || !content || !item?.preview_url) return;

    if (!overlay.classList.contains('open')) mediaReturnFocus = document.activeElement;
    closeMediaViewer({ restoreFocus: false });
    clientMediaGallery = gallery.filter(entry => entry?.preview_url);
    clientMediaIndex = clientMediaGallery.indexOf(item);
    if (clientMediaIndex < 0) { clientMediaGallery = [item]; clientMediaIndex = 0; }
    mediaPreviewController = new AbortController();
    const previewSequence = jblPreviewSequence;
    if (title) title.textContent = item.preview_title || (item.category === 'CLIENT_ID' ? 'Client ID' : item.category === 'JBL_VISIT_PHOTO' ? 'Supporting photo' : item.category === 'LAF' ? 'Signed LAF' : 'Document');
    if (sub) sub.textContent = item.name || 'Client media';
    content.classList.add('portal-gallery-active');
    content.innerHTML = '<div class="client-media-preview-stage"><div class="media-viewer-loading" role="status"><span class="spinner-inline" aria-hidden="true"></span> Loading secure media…</div></div>';
    const stage = content.querySelector('.client-media-preview-stage');
    const pendingControls = document.createElement('div');
    pendingControls.className = 'secure-media-controls';
    pendingControls.setAttribute('role', 'toolbar');
    pendingControls.setAttribute('aria-label', 'Preview controls');
    pendingControls.innerHTML = `<button type="button" class="miniapp-icon-button secure-media-previous" data-client-media-offset="-1" aria-label="Previous page"${clientMediaIndex === 0 ? ' disabled' : ''}><i data-lucide="chevron-left" aria-hidden="true"></i></button><span class="secure-media-page-count" hidden></span><button type="button" class="miniapp-icon-button secure-media-next" data-client-media-offset="1" aria-label="Next page"${clientMediaIndex === clientMediaGallery.length - 1 ? ' disabled' : ''}><i data-lucide="chevron-right" aria-hidden="true"></i></button>`;
    configureGalleryToolbar(pendingControls, `Document ${clientMediaIndex + 1} / ${clientMediaGallery.length}`);
    content.append(pendingControls);
    overlay.classList.add('open');
    window.lucide?.createIcons();
    el('media-viewer-close')?.focus();
    try {
      const viewer = window.SecureMediaViewer;
      if (!viewer) throw new Error('The secure media viewer is unavailable. Refresh the Portal and retry.');
      const blob = await viewer.fetchAuthorizedBlob(item.preview_url, { headers: mediaPreviewHeaders(), signal: mediaPreviewController.signal });
      if (previewSequence !== jblPreviewSequence || !overlay.classList.contains('open')) return;
      activeMediaObjectUrl = viewer.renderBlob(stage, blob, {
        rotate: true,
        startAtEnd,
        mimeType: item.mime_type,
        name: item.name || 'Client media',
        onNext: clientMediaIndex < clientMediaGallery.length - 1 ? () => navigateClientMedia(1) : undefined,
        onPrevious: clientMediaIndex > 0 ? () => navigateClientMedia(-1) : undefined,
        onControlsReady: controls => {
          configureGalleryToolbar(controls, `Document ${clientMediaIndex + 1} / ${clientMediaGallery.length}`);
          pendingControls.replaceWith(controls);
        },
      });
    } catch (error) {
      if (previewSequence !== jblPreviewSequence || !overlay.classList.contains('open')) return;
      stage.innerHTML = `<div class="media-viewer-error"><p>${deps.escapeHtml(error.message || 'Could not open this media.')}</p><button type="button" class="btn btn-secondary" data-client-media-retry>Retry</button></div>`;
    }
  }

  function navigateClientMedia(offset) {
    const gallery = clientMediaGallery;
    const target = gallery[clientMediaIndex + offset];
    if (target) openClientMediaPreview(target, gallery, offset < 0);
  }

  function buildRequisitionBatchNotice() {
    if (!hasCapability('portal.requisition.write')) return '<div class="field-help">View the approved case and its documents in Case History.</div>';
    return `
      <div class="form-section">
        <div class="field-help">Select this case using its checkbox in the Orders queue, then assign one order batch from the selected cases panel. Payment product is supplied later by the controlled system export.</div>
      </div>
    `;
  }

  function closeSheet({ saveDraft = true } = {}) {
    const farmer = state().selectedFarmer;
    if (saveDraft && state().activeMode === 'jbl_visit' && jblMediaItems().length
        && !window.confirm('Selected photos and files cannot be saved in the draft. Close and discard them?')) return;
    // Closing a sheet, opening case history, or Telegram temporarily replacing
    // this WebView must never discard unfinished visit fields. Successful
    // submission is the sole path that clears this private recovery draft.
    if (saveDraft && state().activeMode === 'jbl_visit') saveJblVisitDraft(farmer, { immediate: true });
    if (saveDraft && WORKFLOW_DRAFT_CONFIG[state().activeMode]) saveWorkflowDraft(farmer, state().activeMode, { immediate: true });
    sessionStorage.removeItem(JBL_ACTIVE_DRAFT_KEY);
    sessionStorage.removeItem(PORTAL_ACTIVE_WORKFLOW_DRAFT_KEY);
    if (voiceRecorder?.state === 'recording') { discardVoiceOnStop = true; voiceRecorder.stop(); }
    else releaseVoiceStream();
    if (activeVoiceAttempt) cancelVoiceAttempt(activeVoiceAttempt);
    Object.entries(acceptedVoiceAttempts).forEach(([fieldName, id]) => {
      cancelVoiceAttempt({ id, fieldName });
      delete acceptedVoiceAttempts[fieldName];
    });
    stopJblLiveCamera();
    jblLocationRefresh = null;
    closeMediaViewer();
    if (case360CounterCleanup) case360CounterCleanup();
    case360CounterCleanup = null;
    resetJblMediaSelections();
    el('sheet-overlay')?.classList.remove('open', 'jbl-visit-sheet', 'credit-analysis-sheet');
    state().selectedFarmer = null;
    state().activeMode = null;
    destroyMap();
    deps.onClose?.();
  }

  async function submitJblVisit() {
    const farmer = state().selectedFarmer;
    if (!farmer) return;
    if (el('jbl-status')?.value === 'Withdrawn') return submitStageWithdrawal(farmer, el('jbl-comment')?.value, el('btn-submit-jbl'));
    const isNewLead = Boolean(farmer.is_new_jbl_lead && !savedJblOutcomeSubmission);
    const heldIntake = officeDepositHeld();
    if (pendingJblWorkflowConflict) {
      el('jbl-workflow-conflict')?.focus();
      deps.showToast('Review the latest case before submitting this draft.', 'error');
      return;
    }
    if (!savedJblOutcomeSubmission && !isNewLead && await reconcilePersistedJblSubmission(farmer)) return;
    const visitStatus = el('jbl-status')?.value || '';
    const physical = JBL_FORWARD_VISIT_STATUSES.has(visitStatus) || el('jbl-visit-occurred')?.value === 'true';
    const forward = JBL_FORWARD_VISIT_STATUSES.has(visitStatus);
    const fields = savedJblOutcomeSubmission ? {} : portalFormErrors();
    if (physical && !heldIntake && !commitJblDisplayDate({ showError: false })) fields.visit_date = 'Enter a valid visit date in dd/mm/yyyy format.';
    if (showJblFieldErrors(fields)) return;
    const visitReason = heldIntake ? '' : validateDecisionReason('jbl', visitStatus);
    if (visitReason === null) return;

    stopJblLiveCamera();
    if (forward && !heldIntake && !selectedJblFilesAreValid()) return;
    if (!navigator.onLine) {
      deps.showToast('You are offline. Keep the form open and retry when connected.', 'error');
      return;
    }
    const btn = el('btn-submit-jbl');
    const formData = new FormData();
    const submissionSignature = JSON.stringify({
      farmerId: String(farmer.id || ''),
      revision: Number(farmer.workflow_revision || 1),
      visitDate: el('jbl-date')?.value || '',
      visitStatus, physical,
      nextVisitDate: visitStatus === 'Rescheduled' ? el('jbl-next-visit-date')?.value || '' : '',
      repaymentDate: forward ? el('jbl-repayment-day')?.value || '' : null,
      paymentTerms: forward ? [el('jbl-instalment')?.value, el('jbl-no-instalment')?.checked, el('jbl-package')?.value] : null,
      repaymentTenor: forward ? el('jbl-repayment-tenor')?.value || '' : null,
      officer: el('jbl-officer')?.value || '',
      county: el('jbl-county')?.value || '',
      subCounty: el('jbl-sub-county')?.value || '',
      village: el('jbl-village')?.value || '',
      comment: el('jbl-comment')?.value || '',
      voiceTranscriptionId: acceptedVoiceAttempts.jbl_visit_comment || '',
      latitude: el('jbl-lat')?.value || '',
      longitude: el('jbl-lng')?.value || '',
      locationUnavailableReason: el('jbl-location-unavailable')?.value || '',
      files: jblMediaItems().map(item => ({
        category: item.category || '', name: item.file?.name || '', size: item.file?.size || 0,
        side: item.side,
        type: item.file?.type || '', modified: item.file?.lastModified || 0,
      })),
      newLead: isNewLead ? {
        name: el('jbl-new-lead-name')?.value || '', id: el('jbl-new-lead-id')?.value || '',
        phone: el('jbl-new-lead-phone')?.value || '', deposit: el('jbl-new-lead-hb-deposit')?.value || '',
        salesPerson: el('jbl-new-lead-hb-sales-person')?.value || '',
      } : null,
    });
    const persistedSubmission = persistedJblSubmission(farmer.id);
    const priorSubmission = pendingJblVisitSubmission?.signature === submissionSignature
      ? pendingJblVisitSubmission
      : persistedSubmission?.signature === submissionSignature ? persistedSubmission : null;
    const key = savedJblOutcomeSubmission?.key || priorSubmission?.key || requestId();
    pendingJblVisitSubmission = { signature: submissionSignature, key };
    if (!isNewLead) sessionStorage.setItem(`portal:jbl:submission:${farmer.id}`, JSON.stringify(pendingJblVisitSubmission));
    formData.set('client_request_id', key);
    formData.set('workflow_revision', String(Number(farmer.workflow_revision || 1)));
    formData.set('visit_occurred', String(physical));
    formData.set('visit_date', physical ? el('jbl-date')?.value || '' : '');
    formData.set('visit_status', visitStatus);
    formData.set('next_visit_date', visitStatus === 'Rescheduled' ? el('jbl-next-visit-date')?.value || '' : '');
    if (forward && !heldIntake) {
      formData.set('repayment_date', el('jbl-repayment-day')?.value || '');
      formData.set('monthly_instalment', el('jbl-instalment')?.value || '');
      formData.set('not_on_laf', String(!!el('jbl-no-instalment')?.checked));
      const key = el('jbl-package')?.value || '';
      formData.set('payment_package', key);
      formData.set('package_version', el('jbl-package')?.selectedOptions[0]?.dataset.version || '');
      formData.set('repayment_tenor', el('jbl-repayment-tenor')?.value || '');
    }
    formData.set('reason_code', visitReason);
    formData.set('officer', el('jbl-officer')?.value || '');
    formData.set('county', el('jbl-county')?.value || '');
    formData.set('sub_county', el('jbl-sub-county')?.value || '');
    formData.set('village', el('jbl-village')?.value || '');
    formData.set('comment', el('jbl-comment')?.value || '');
    if (isNewLead) {
      formData.set('customer_name', el('jbl-new-lead-name')?.value || '');
      formData.set('national_id', el('jbl-new-lead-id')?.value || '');
      formData.set('primary_phone', el('jbl-new-lead-phone')?.value || '');
      formData.set('deposit_paid_hbg', el('jbl-new-lead-hb-deposit')?.value || '');
      formData.set('hb_sales_person', el('jbl-new-lead-hb-sales-person')?.value || '');
    }
    if (acceptedVoiceAttempts.jbl_visit_comment) formData.set('voice_transcription_id', acceptedVoiceAttempts.jbl_visit_comment);
    formData.set('capture_latitude', el('jbl-lat')?.value || '');
    formData.set('capture_longitude', el('jbl-lng')?.value || '');
    formData.set('location_unavailable_reason', el('jbl-location-unavailable')?.value || '');
    Object.entries(jblDocumentSlots).forEach(([category, slots]) => {
      if (heldIntake) return;
      jblMediaSelections[category].forEach(item => formData.append(item.complete ? (category === 'CLIENT_ID' ? 'client_id_files' : 'laf_files') : slots[item.side], item.file));
    });
    if (!heldIntake) jblMediaSelections.JBL_VISIT_PHOTO.forEach(item => formData.append('jbl_visit_photo_files', item.file));
    el('sheet-form')?.querySelectorAll('.jbl-media-icon-button, .jbl-media-preview-open, .jbl-media-remove').forEach(control => {
      control.classList.add('is-disabled');
      control.setAttribute('aria-disabled', 'true');
      if (control.matches('button')) control.disabled = true;
    });
    el('sheet-form')?.querySelectorAll('input[type="file"]').forEach(input => { input.disabled = true; });
    deps.setButtonLoading(btn, true, heldIntake ? 'Saving lead…' : 'Logging visit…');
    // Do not abort a slow multipart request: it may already be committing on
    // the server. The stable request key makes an explicit retry safe instead.
    const slowUploadNotice = window.setTimeout(() => {
      deps.showToast('Upload is taking longer than usual. Keep this screen open until it confirms that the visit was saved.', 'info');
    }, 12000);
    let response;
    try {
      response = await deps.portalApi.postForm(
        isNewLead ? '/jbl-queue/create-and-complete/' : '/jbl-queue/' + farmer.id + '/complete-visit/',
        formData,
        deps.tg,
        { 'X-CSRFToken': deps.getCookie('csrftoken') || '', 'X-Request-ID': key, 'Idempotency-Key': key },
        { timeoutMs: 0 },
      );
    } catch (error) {
      deps.showToast('The response was interrupted. Checking whether the visit was saved...', 'info');
      let check = { ok: false, data: null };
      try {
        check = isNewLead ? { ok: false, data: null } : await deps.apiFetch(
          `/jbl-queue/${encodeURIComponent(farmer.id)}/completion-status/?request_id=${encodeURIComponent(key)}`,
        );
      } catch (_) {
        // Network recovery can fail for the same reason as the original
        // response. Keep the exact request key and form so retry is safe.
      }
      if (check.ok && check.data?.completed) {
        response = { ok: true, data: { ...check.data, ok: true, already_completed: true, stored_count: 0, evidence_pending: !forward && jblMediaItems().length > 0, errors: [{error: 'Outcome confirmed. Retry to confirm the selected evidence.'}] } };
      } else {
        deps.showToast('The visit was not confirmed. Your form is still here; retry to safely continue the same request.', 'warning');
        return;
      }
    } finally {
      window.clearTimeout(slowUploadNotice);
      deps.setButtonLoading(btn, false);
      el('sheet-form')?.querySelectorAll('.jbl-media-icon-button, .jbl-media-preview-open, .jbl-media-remove').forEach(control => {
        control.classList.remove('is-disabled');
        control.removeAttribute('aria-disabled');
        if (control.matches('button')) control.disabled = false;
      });
      el('sheet-form')?.querySelectorAll('input[type="file"]').forEach(input => { input.disabled = false; });
    }
    const { ok, data } = response;
    if (!ok) {
      if (data.code === 'workflow_revision_conflict') {
        showJblWorkflowConflict(
          Number(data.expected_revision || farmer.workflow_revision || 1),
          Number(data.actual_revision || farmer.workflow_revision || 1),
          data.error,
        );
        return;
      }
      if (data.field_errors && showJblFieldErrors(data.field_errors)) return;
      const recovered = data.evidence_saved ? ' Evidence was saved; retry to log the visit.' : '';
      deps.showToast((data.error || 'Visit could not be saved.') + recovered, 'error');
      return;
    }
    pendingJblVisitSubmission = null;
    if (!isNewLead) sessionStorage.removeItem(`portal:jbl:submission:${farmer.id}`);
    const uploaded = Number(data.stored_count || 0);
    if (data.farmer) Object.assign(farmer, data.farmer);
    (data.successful_categories || []).forEach(category => {
      jblMediaSelections[category].forEach(revokeJblThumbnail);
      jblMediaSelections[category] = [];
    });
    if (data.evidence_pending) {
      savedJblOutcomeSubmission = {key};
      const notice = el('jbl-evidence-pending');
      notice.hidden = false;
      notice.textContent = 'Outcome saved. Evidence still pending: ' + (data.errors || []).map(item => item.error).join(' ') + ' Your selected files remain here. Retry evidence or close this form.';
      el('sheet-form').querySelectorAll('input:not([type="file"]),select,textarea').forEach(input => { input.disabled = true; });
      btn.textContent = btn.dataset.mainAction = 'Retry evidence only';
      renderJblMediaSelections();
      deps.showToast('Outcome saved. Optional evidence needs attention.', 'warning');
      return;
    }
    const successMessage = data.intake_saved && data.visit_logged === false ? 'Lead saved; awaiting HB deposit. No JBL visit recorded.' : data.visit_logged === false ? 'Outcome saved. No physical visit recorded.' : data.already_completed ? 'This visit was already saved.' : `JBL visit logged${uploaded ? ` with ${uploaded} new evidence file${uploaded === 1 ? '' : 's'}` : ''}.`;
    if (!isNewLead) await clearJblVisitDraft(farmer);
    closeSheet({ saveDraft: false });
    await Promise.all([deps.reloadCurrentQueue(), deps.loadDashboard()]);
    deps.showToast(successMessage, 'success');
  }

  async function submitCreditDecision() {
    const farmer = state().selectedFarmer;
    if (!farmer) return;
    if (el('credit-decision')?.value === 'Withdrawn') return submitStageWithdrawal(farmer, el('credit-decision-comment')?.value, el('btn-submit-credit'));
    if (window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'))?.validate() === false) return;
    const decision = el('credit-decision')?.value || '';
    const imabCreated = el('credit-imab')?.value || '';
    const customerNo = (el('credit-customer-no')?.value || '').replace(/[^0-9]/g, '');
    const reasonCode = validateDecisionReason('credit', decision);
    const decisionComment = el('credit-decision-comment')?.value || '';
    const productConfiguration = collectProductConfiguration();
    if (!decision) return deps.showToast('Please select a decision', 'error');
    if (reasonCode === null) return deps.showToast('Complete the decision reason.', 'error');
    if (decision === 'Approved' && imabCreated !== 'Yes') return deps.showToast('Create the customer in IMAB before sending this case to Head of Rural review.', 'error');
    if (decision === 'Approved' && !customerNo) return deps.showToast('Enter the IMAB Customer No before sending this case to Head of Rural review.', 'error');

    const btn = el('btn-submit-credit');
    deps.setButtonLoading(btn, true, 'Saving...');
    const { ok, data } = await deps.apiFetch('/credit-queue/' + farmer.id + '/', {
      method: 'POST',
      body: JSON.stringify({
        request_id: requestId(), workflow_revision: Number(farmer.workflow_revision || 1),
        decision, ...(decision === 'Approved' ? { imab_created: imabCreated, customer_no: customerNo } : {}),
        reason_code: reasonCode,
        decision_comment: decisionComment,
        voice_transcription_id: acceptedVoiceAttempts.credit_decision_comment || '',
        product_requirement_evidence: productConfiguration.requirementEvidence,
        product_custom_values: productConfiguration.customValues,
      }),
    });
    deps.setButtonLoading(btn, false);
    if (!ok) return deps.showToast(data.error || 'Save failed', 'error');
    await clearWorkflowDraft(farmer, 'credit');
    closeSheet({ saveDraft: false });
    await Promise.all([deps.reloadCurrentQueue(), deps.loadDashboard()]);
    deps.showToast('Credit decision saved', 'success');
  }

  async function submitFinalDecision() {
    const farmer = state().selectedFarmer;
    if (!farmer) return;
    if (el('final-decision')?.value === 'Withdrawn') return submitStageWithdrawal(farmer, el('final-comment')?.value, el('btn-submit-final'));
    if (window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'))?.validate() === false) return;
    const finalDecision = el('final-decision')?.value || '';
    const decisionComment = el('final-comment')?.value || '';
    const reasonCode = validateDecisionReason('final', finalDecision, decisionComment);
    const repaymentDate = el('final-repayment-date')?.value || '';
    const repaymentTenor = el('final-repayment-tenor')?.value || '';
    const productConfiguration = collectProductConfiguration();
    if (!finalDecision) return deps.showToast('Please select a final decision', 'error');
    if (reasonCode === null) return deps.showToast('Complete the decision reason.', 'error');

    const btn = el('btn-submit-final');
    deps.setButtonLoading(btn, true, 'Saving...');
    const { ok, data } = await deps.apiFetch('/final-review-queue/' + farmer.id + '/', {
      method: 'POST',
      body: JSON.stringify({
        request_id: requestId(),
        workflow_revision: Number(farmer.workflow_revision || 1),
        final_decision: finalDecision,
        reason_code: reasonCode,
        decision_comment: decisionComment,
        voice_transcription_id: acceptedVoiceAttempts.final_decision_comment || '',
        ...(el('final-repayment-editor')?.open ? {repayment_date: repaymentDate, repayment_tenor: repaymentTenor} : {}),
        product_requirement_evidence: productConfiguration.requirementEvidence,
        product_custom_values: productConfiguration.customValues,
      }),
    });
    deps.setButtonLoading(btn, false);
    if (!ok) return deps.showToast(data.error || 'Save failed', 'error');
    await clearWorkflowDraft(farmer, 'final_review');
    closeSheet({ saveDraft: false });
    await Promise.all([deps.reloadCurrentQueue(), deps.loadDashboard()]);
    deps.showToast('Final review saved', 'success');
  }

  function bindEvents() {
    if (document.documentElement.dataset.portalSheetCloseBound) return;
    document.documentElement.dataset.portalSheetCloseBound = 'true';
    el('jbl-camera-close')?.addEventListener('click', stopJblLiveCamera);
    el('jbl-camera-done')?.addEventListener('click', stopJblLiveCamera);
    el('jbl-camera-shutter')?.addEventListener('click', captureJblLivePhoto);
    el('jbl-camera-retry')?.addEventListener('click', () => startJblLiveCamera(jblCameraCategory, {side: jblCameraSide, replaceId: jblCameraReplaceId}));
    document.addEventListener('keydown', event => {
      if (!el('media-viewer-overlay')?.classList.contains('open')) return;
      if (event.key === 'Escape') { event.preventDefault(); closeMediaViewer(); return; }
      if (event.target.closest('input,textarea,select,iframe,[contenteditable]')) return;
      if (['ArrowLeft', 'ArrowRight'].includes(event.key)) {
        const button = el('media-viewer-content')?.querySelector(event.key === 'ArrowLeft' ? '.secure-media-previous' : '.secure-media-next');
        if (button) { event.preventDefault(); button.click(); }
      }
    });
    document.addEventListener('click', event => {
      const mediaNav = event.target.closest('[data-client-media-offset]');
      if (mediaNav) { navigateClientMedia(Number(mediaNav.dataset.clientMediaOffset)); return; }
      if (event.target.closest('[data-client-media-retry]')) { navigateClientMedia(0); return; }
      const cameraStep = event.target.closest('[data-camera-step-category]');
      if (cameraStep && el('jbl-camera-overlay')?.classList.contains('open')) {
        setJblCameraTarget(cameraStep.dataset.cameraStepCategory,
          cameraStep.dataset.cameraStepSide !== undefined ? Number(cameraStep.dataset.cameraStepSide) : null);
        if (jblCameraPreviewReady) el('jbl-camera-shutter').disabled =
          jblCameraCategory === 'JBL_VISIT_PHOTO' && !jblCameraReplaceId
          && jblMediaSelections.JBL_VISIT_PHOTO.length >= Number(state().jblVisitMediaMaxFiles || 6);
        return;
      }
      if (event.target.closest('#sheet-close')) {
        closeSheet();
        return;
      }
      if (event.target.closest('#sheet-back')) {
        closeSheet();
        return;
      }
      if (event.target.closest('#media-viewer-close')) {
        closeMediaViewer();
        return;
      }
      const selectionAction = event.target.closest('[data-selection-preview-action]');
      if (selectionAction) {
        const action = selectionAction.dataset.selectionPreviewAction;
        if (action === 'retake') {
          const category = selectionAction.dataset.mediaCategory;
          const itemId = selectionAction.dataset.mediaItemId;
          closeMediaViewer();
          startJblLiveCamera(category, { replaceId: itemId });
        }
        if (action === 'remove') {
          removeActiveJblPreview(selectionAction.dataset.mediaCategory, selectionAction.dataset.mediaItemId);
        }
        return;
      }
      if (event.target.closest('#sheet-map-refresh')) {
        refreshMap();
        return;
      }
      const overlay = event.target.closest('#sheet-overlay');
      if (overlay && event.target === overlay) closeSheet();
      const mediaOverlay = event.target.closest('#media-viewer-overlay');
      if (mediaOverlay && event.target === mediaOverlay) closeMediaViewer();
      const cameraOverlay = event.target.closest('#jbl-camera-overlay');
      if (cameraOverlay && event.target === cameraOverlay) stopJblLiveCamera();
    });
  }

  async function restoreJblVisitAfterWebViewReturn() {
    const farmerId = sessionStorage.getItem(JBL_ACTIVE_DRAFT_KEY);
    if (!farmerId || state().selectedFarmer) return;
    try {
      const { ok, data } = await deps.apiFetch(`/farmers/${encodeURIComponent(farmerId)}/`);
      if (!ok || !data?.ok || !data.farmer) throw new Error('The draft case is no longer available.');
      openFarmerSheet(data.farmer, 'jbl_visit');
    } catch (_error) {
      sessionStorage.removeItem(JBL_ACTIVE_DRAFT_KEY);
    }
  }

  async function restoreWorkflowDraftAfterWebViewReturn() {
    if (state().selectedFarmer) return;
    let active;
    try { active = JSON.parse(sessionStorage.getItem(PORTAL_ACTIVE_WORKFLOW_DRAFT_KEY) || 'null'); } catch (_error) { active = null; }
    if (!active?.farmer_id || !WORKFLOW_DRAFT_CONFIG[active.mode]) return;
    try {
      const { ok, data } = await deps.apiFetch(`/farmers/${encodeURIComponent(active.farmer_id)}/`);
      if (!ok || !data?.ok || !data.farmer) throw new Error('The draft case is no longer available.');
      openFarmerSheet(data.farmer, active.mode);
    } catch (_error) {
      sessionStorage.removeItem(PORTAL_ACTIVE_WORKFLOW_DRAFT_KEY);
    }
  }

  function init(initialDeps) {
    deps = initialDeps;
    window.MiniAppUtils?.bindAccessibleForm?.(el('sheet-form'));
    bindEvents();
    deps.tg?.onEvent?.('deactivated', () => {
      if (state().activeMode === 'jbl_visit') {
        saveJblVisitDraft(state().selectedFarmer, { immediate: true });
        stopJblLiveCamera();
      }
      if (WORKFLOW_DRAFT_CONFIG[state().activeMode]) {
        saveWorkflowDraft(state().selectedFarmer, state().activeMode, { immediate: true });
      }
    });
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden' && state().activeMode === 'jbl_visit') {
        saveJblVisitDraft(state().selectedFarmer, { immediate: true });
        stopJblLiveCamera();
      }
      if (document.visibilityState === 'hidden' && WORKFLOW_DRAFT_CONFIG[state().activeMode]) {
        saveWorkflowDraft(state().selectedFarmer, state().activeMode, { immediate: true });
      }
    });
    window.addEventListener('pagehide', () => {
      if (state().activeMode === 'jbl_visit') {
        saveJblVisitDraft(state().selectedFarmer, { immediate: true });
        stopJblLiveCamera();
      }
      if (WORKFLOW_DRAFT_CONFIG[state().activeMode]) saveWorkflowDraft(state().selectedFarmer, state().activeMode, { immediate: true });
    });
    window.addEventListener('pageshow', () => {
      restoreJblVisitAfterWebViewReturn();
      restoreWorkflowDraftAfterWebViewReturn();
    });
    window.setTimeout(restoreJblVisitAfterWebViewReturn, 0);
    window.setTimeout(restoreWorkflowDraftAfterWebViewReturn, 0);
  }

  window.PortalMiniAppFarmerSheet = {
    waitIcon,
    openDocumentPreview: openClientMediaPreview,
    init,
    openFarmerSheet,
    openNewJblLeadSheet() {
      if (!hasCapability('portal.jbl_lead.create')) {
        deps.showToast('Your role is not assigned to create JBL leads.', 'error');
        return;
      }
      openFarmerSheet({
        id: 'new-office-lead', is_new_jbl_lead: true, customer_name: '', primary_phone: '',
        county: '', sub_county: '', village: '', workflow_revision: 1, visit_evidence: {},
      }, 'jbl_visit');
    },
    closeSheet,
    renderCase360,
  };
})();
