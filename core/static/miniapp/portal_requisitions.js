(function () {
  'use strict';

  let deps = null;
  let invoiceUploadInProgress = false;
  let activeBatch = null;
  let activePaymentPrintPayload = null;
  let activePaymentReviewId = null;
  let sequenceRevision = 0;
  let sequenceGroupId = '';
  let sequencePartner = 'HB';
  let selectionStorageKey = null;
  let selectionRestored = false;
  let selectedDate = '';
  let previewSequence = 0;
  const SELECTION_TTL_MS = 30 * 60 * 1000;

  async function restoreSelection() {
    // Bind minimal recovery to this signed launch (actor + scope). Never store
    // initData itself, customer labels, search text or attachments.
    if (deps.tg?.initData && window.crypto?.subtle) {
      try {
        const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(deps.tg.initData));
        selectionStorageKey = 'portal:order-selection:' + [...new Uint8Array(digest)].map(n => n.toString(16).padStart(2, '0')).join('');
        const saved = JSON.parse(sessionStorage.getItem(selectionStorageKey) || 'null');
        const validCases = Array.isArray(saved?.cases) && saved.cases.every(row =>
          Array.isArray(row) && row.length === 2 && typeof row[0] === 'string'
          && /^[a-zA-Z0-9-]{1,64}$/.test(row[0]) && Number.isInteger(row[1]) && row[1] > 0);
        if (saved && validCases && Date.now() - saved.savedAt >= 0 && Date.now() - saved.savedAt < SELECTION_TTL_MS
            && saved.policyVersion === state().accessPolicyVersion
            && state().capabilities.has('portal.requisition.write')) {
          saved.cases.forEach(([id, revision]) => {
            state().selectedRequisitions.add(id);
            state().selectedRequisitionRevisions.set(id, revision);
          });
          if (/^\d{4}-\d{2}-\d{2}$/.test(saved.date || '')) {
            selectedDate = saved.date;
            if (el('batch-req-date')) el('batch-req-date').value = selectedDate;
          }
        } else sessionStorage.removeItem(selectionStorageKey);
      } catch (_) { /* Storage unavailable: live inspection still preserves state. */ }
    }
    selectionRestored = true;
  }

  function persistSelection() {
    const dateDisplay = el('batch-req-date-display');
    if (dateDisplay) dateDisplay.textContent = el('batch-req-date')?.value ? deps.fmtDate(el('batch-req-date').value) : 'dd/mm/yyyy';
    if (!selectionRestored || !selectionStorageKey) return;
    if (el('batch-req-date')) selectedDate = el('batch-req-date').value;
    try {
      if (!state().selectedRequisitions.size) { sessionStorage.removeItem(selectionStorageKey); return; }
      sessionStorage.setItem(selectionStorageKey, JSON.stringify({
        savedAt: Date.now(), policyVersion: state().accessPolicyVersion,
        cases: [...state().selectedRequisitions].map(id => [id, state().selectedRequisitionRevisions.get(id)]),
        date: selectedDate,
      }));
    } catch (_) { /* Optional recovery must not block order preparation. */ }
  }

  function el(id) { return deps.el(id); }
  function state() { return deps.state; }
  function csrfHeader() { return { 'X-CSRFToken': deps.getCookie('csrftoken') || '' }; }
  function requisitionRequestId() {
    return window.crypto?.randomUUID
      ? window.crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }

  function scheduleRequisitionDriveSync(batch, options = {}) {
    const openWhenReady = Boolean(options.openWhenReady);
    const automatic = options.automatic !== false;
    if (batch?.drive_sync_status === 'succeeded' && batch.drive_url) {
      if (openWhenReady) deps.openPortalLink(batch.drive_url);
      return Promise.resolve(batch);
    }
    if (!batch?.order_number || !['pending', 'retryable_failure'].includes(batch.drive_sync_status)) {
      return Promise.resolve(batch || null);
    }
    // Free Render has no persistent worker. Keep generation local-only, then
    // make one small authenticated Drive attempt after the response is shown.
    return new Promise((resolve) => {
      window.setTimeout(async () => {
        let updated = null;
        try {
          const response = await deps.portalApi.postJson(
            `/requisition-batches/${encodeURIComponent(batch.id || batch.order_number)}/retry-sync/`,
            { automatic }, deps.tg, csrfHeader(),
          );
          updated = response.data?.batch || null;
          if (updated?.drive_sync_status === 'succeeded') {
            deps.showToast('Workbook saved to Drive.', 'success');
            if (openWhenReady && updated.drive_url) deps.openPortalLink(updated.drive_url);
          } else if (updated?.drive_sync_status === 'retryable_failure') {
            deps.showToast('Requisition is saved. Drive storage needs a retry from Batches.', 'warning');
          }
        } catch (_) {
          // Local generation remains valid; persisted state is shown on Batches.
        } finally {
          resolve(updated || batch);
        }
      }, 0);
    });
  }

  function renderPrintableRequisition(data) {
    const caps = value => String(value == null ? '' : value).toUpperCase();
    const farmers = data.farmers || [...(data.ready || []), ...(data.blocked || []).map(item => item.farmer)];
    const rows = farmers.map((farmer, index) => {
      const source = String(farmer.lead_source || '').toLowerCase();
      const isJbl = source.includes('jbl') || source.includes('jawabu');
      const deposit = farmer.deposit_paid_hbg || farmer.actual_receipts || '';
      const preview = farmer.requisition_preview || {
        location: [farmer.sub_county, farmer.village].filter(Boolean).join(' - '),
        hbg_deposit: isJbl ? '' : deposit,
        // JBL deposit is not collected at requisition/order stage. The
        // payment workflow uses the later IMAB/LGF value separately.
        jbl_deposit: '0',
      };
      if (preview.jbl_deposit === null || preview.jbl_deposit === undefined || preview.jbl_deposit === '') {
        preview.jbl_deposit = '0';
      }
      return `<tr>
        <td>${index + 1}</td>
        <td>${deps.escapeHtml(caps(farmer.customer_name || '-'))}</td>
        <td data-miniapp-phone>${deps.escapeHtml(farmer.primary_phone || '-')}</td>
        <td>${deps.escapeHtml(farmer.national_id || '-')}</td>
        <td>${deps.escapeHtml(caps(farmer.credit_decision_label || farmer.credit_decision || '-'))}</td>
        <td>${deps.escapeHtml(caps(farmer.final_decision_comment || ''))}</td>
        <td>${deps.escapeHtml(caps(farmer.county || '-'))}</td>
        <td>${deps.escapeHtml(caps(preview.location || '-'))}</td>
        <td>${paymentAmount(preview.hbg_deposit)}</td>
        <td>${paymentAmount(preview.jbl_deposit)}</td>
        <td>${deps.escapeHtml(caps(farmer.hb_sales_person || '-'))}</td>
      </tr>`;
    }).join('');
    const partnerName = data.fulfillment_partner === 'ECOCONSERVE' ? 'Eco-conserve' : 'HB';
    return `<article class="requisition-print-preview">
      <header><h3>${partnerName} Requisition Form</h3><div><strong>Order No:</strong> ${deps.escapeHtml(data.order_number || '-')}</div><div><strong>Date:</strong> ${deps.escapeHtml(deps.fmtDate(data.requisition_date))}</div></header>
      <div class="requisition-print-scroll"><table>
        <thead><tr><th>No.</th><th>Customer name</th><th>Contact</th><th>ID No.</th><th>Credit analysis</th><th>Callup comment</th><th>County</th><th>Location & nearest landmark</th><th>HBG deposit</th><th>JBL deposit</th><th>HB salesperson</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="11">No clients selected.</td></tr>'}</tbody>
      </table></div>
      <footer><span><strong>Requisitioned by:</strong> __________________</span><span><strong>Signature:</strong> __________________</span><span><strong>Date:</strong> __________________</span><span><strong>Jawabu stamp:</strong> __________________</span></footer>
    </article>`;
  }

  function paymentValue(value) {
    return value === null || value === undefined || value === '' ? '' : deps.escapeHtml(String(value).toUpperCase());
  }

  function paymentAmount(value) {
    if (value === null || value === undefined || value === '') return '';
    return deps.escapeHtml(window.MiniAppUtils.formatMoney(value));
  }

  function requestedPaymentNumber() {
    const input = el('batch-payment-number');
    let value = String(input?.value || '').trim().replace(/^#/, '');
    if (!value) value = String(window.prompt('Enter the payment number (for example, 89):', '') || '').trim().replace(/^#/, '');
    if (!/^\d{1,20}$/.test(value)) {
      deps.showToast('Enter a valid payment number using digits only.', 'error');
      return '';
    }
    if (input) input.value = value;
    return value;
  }

  function renderPrintablePayment(preview) {
    const fact = (label, value, {amount = false} = {}) => value === null || value === undefined || value === ''
      ? '' : `<div><dt>${label}</dt><dd>${amount ? paymentAmount(value) : paymentValue(value)}</dd></div>`;
    const cards = (preview.rows || []).map((row, index) => `<details class="payment-preview-case">
      <summary><span><strong>${index + 1}. ${paymentValue(row.name) || 'UNNAMED CUSTOMER'}</strong><small>${paymentValue(row.cust_no) || 'NO CUSTOMER NUMBER'} · Order ${paymentValue(row.order_no) || '—'}</small></span><span class="payment-preview-case-total"><b>${paymentAmount(row.hb_invoice_amount) || '—'}</b><small>${paymentValue(row.payment_mode) || 'PAYMENT MODE NOT SET'} <span aria-hidden="true">⌄</span></small></span></summary>
      <dl>${fact('Name in IMAB', row.name_imab)}${fact('Branch', row.branch)}${fact('Loan officer', row.loan_officer)}${fact('Primary mobile', row.mobile_no)}${fact('Expected invoice', row.expected_invoice_amount, {amount: true})}${fact('Discount', row.discount, {amount: true})}${fact('HBG deposit', row.deposit_paid_hbg, {amount: true})}${fact('JBL deposit', row.deposit_paid_jbl, {amount: true})}${fact('Loan amount', row.loan_amount, {amount: true})}${fact('Repayment', row.repayment_dates)}${fact('Tenor', row.tenor)}${fact('Product', row.product)}${fact('Call-up comments', row.call_up_comments)}</dl>
      ${row.pricing_warnings?.length ? `<p class="payment-preview-warning">${deps.escapeHtml(row.pricing_warnings.join(' · '))}</p>` : ''}
    </details>`).join('');
    const rows = (preview.rows || []).map((row, index) => `<tr>
      <td>${index + 1}</td><td>${deps.escapeHtml(deps.fmtDate(row.requisition_date))}</td>
      <td>${paymentValue(row.order_no)}</td><td>${paymentValue(row.cust_no)}</td>
      <td>${paymentValue(row.name_imab)}</td><td>${paymentValue(row.name)}</td>
      <td>${paymentValue(row.mobile_no)}</td><td>${paymentValue(row.secondary_mobile)}</td>
      <td>${paymentValue(row.branch)}</td><td>${paymentValue(row.loan_officer)}</td>
      <td class="amount">${paymentAmount(row.hb_invoice_amount)}</td>
      <td class="amount">${paymentAmount(row.expected_invoice_amount)}${row.pricing_warnings?.length ? `<small>${deps.escapeHtml(row.pricing_warnings.join(' · '))}</small>` : ''}</td>
      <td class="amount">${paymentAmount(row.discount)}</td>
      <td class="amount">${paymentAmount(row.deposit_paid_hbg)}</td>
      <td class="amount">${paymentAmount(row.deposit_paid_jbl)}</td>
      <td class="amount">${paymentAmount(row.loan_amount)}</td>
      <td>${deps.escapeHtml(deps.fmtDate(row.repayment_dates))}</td><td>${paymentValue(row.tenor)}</td>
      <td>${paymentValue(row.product)}</td><td>${paymentValue(row.call_up_comments)}</td><td>${paymentValue(row.payment_mode)}</td>
    </tr>`).join('');
    const totals = preview.totals || {};
    const check = preview.reconciliation;
    const total = key => check?.incomplete.includes(key) ? 'Incomplete' : paymentAmount(totals[key]);
    return `<article class="payment-print-preview">
      <header><h3>JBL Payment Schedule${preview.draft ? ' — Draft' : ''}</h3><div><strong>Payment No:</strong> ${preview.draft ? 'Not assigned' : deps.escapeHtml(preview.payment_number || '-')}</div><div><strong>Clients:</strong> ${deps.escapeHtml(preview.ready_count || 0)}</div></header>
      ${preview.draft ? '<p class="payment-preview-draft">Draft preview only. No official payment number has been assigned.</p>' : ''}
      ${(preview.blocked || []).length ? `<details class="payment-preview-warning"><summary>${deps.escapeHtml(preview.blocked.length)} selected case(s) need attention before generation</summary><ul>${preview.blocked.map(item => `<li><strong>${deps.escapeHtml(item.customer_name || 'Unnamed customer')}</strong>: ${deps.escapeHtml((item.missing || []).join(', ') || 'Review payment details')}</li>`).join('')}</ul></details>` : ''}
      ${check ? `<div class="payment-total-strip"><span>Expected <strong>${total('expected_invoice_amount')}</strong></span><span>Loan <strong>${total('loan_amount')}</strong></span><span>Variance (${check.compared}/${preview.rows.length}) <strong>${paymentAmount(check.variance)}</strong></span><span>Check <strong>${check.attention}</strong></span></div>` : ''}
      <div class="payment-total-strip"><span>Balance due <strong>${paymentAmount(totals.hb_invoice_amount) || '0'}</strong></span><span>Discount <strong>${paymentAmount(totals.discount) || '0'}</strong></span><span>HBG deposit <strong>${paymentAmount(totals.deposit_paid_hbg) || '0'}</strong></span><span>JBL deposit <strong>${paymentAmount(totals.deposit_paid_jbl) || '0'}</strong></span></div>
      <div class="payment-preview-switch" role="group" aria-label="Payment preview view"><button type="button" class="active" data-payment-preview-view="customers" aria-pressed="true">By customer</button><button type="button" data-payment-preview-view="sheet" aria-pressed="false">Full sheet</button></div>
      <div class="payment-preview-cases">${cards || '<p>No payment rows available.</p>'}</div>
      <div class="payment-print-scroll" hidden><table>
        <thead><tr><th>No.</th><th>Requisition date</th><th>Order no.</th><th>Cust no.</th><th>Name in IMAB</th><th>Name</th><th>Primary mobile</th><th>Secondary mobile</th><th>Branch</th><th>Loan officer</th><th>HB invoice amount</th><th>Expected invoice amount</th><th>Discount</th><th>Deposit paid to HBG</th><th>Deposit paid to JBL</th><th>Loan amount</th><th>Repayment dates</th><th>Tenor</th><th>Product</th><th>Call up comments</th><th>Payment mode</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="21">No payment rows available.</td></tr>'}</tbody>
      </table></div>
      <footer><span><strong>Prepared by:</strong> __________________</span><span><strong>Checked by:</strong> __________________</span><span><strong>Authorized by:</strong> __________________</span><span><strong>Date:</strong> __________________</span></footer>
    </article>`;
  }

  function paymentReviewValue(row, key, { amount = false, date = false } = {}) {
    const value = row?.[key];
    if (value === null || value === undefined || value === '') return '-';
    if (amount) return paymentAmount(value) || '-';
    if (date) return deps.escapeHtml(deps.fmtDate(value) || value);
    return paymentValue(value) || '-';
  }

  function bindPaymentReviewAccordion(container) {
    const cards = [...(container?.querySelectorAll('[data-payment-case-card]') || [])];
    cards.forEach(card => {
      card.addEventListener('toggle', () => {
        if (!card.open) return;
        // Keep review focused on one client at a time while retaining native
        // details keyboard and accessibility behaviour.
        cards.forEach(other => {
          if (other !== card) other.open = false;
        });
      });
      const input = card.querySelector('.payment-case-comment');
      const preview = card.querySelector('[data-payment-comment-preview]');
      if (!input || !preview) return;
      const previewContainer = preview.closest('.payment-review-comment-preview') || preview;
      const syncCommentPreview = () => {
        const value = String(input.value || '').trim();
        const text = value || 'Not reviewed — no payment comment';
        preview.textContent = text;
        preview.title = text;
        previewContainer.classList.toggle('has-comment', Boolean(value));
      };
      input.addEventListener('input', syncCommentPreview);
      syncCommentPreview();
    });
  }

  function renderPaymentReviewCards(preview, document) {
    const rows = preview.rows || [];
    const comments = document?.case_call_up_comments || {};
    const pendingReview = document?.status === 'pending_review';
    const canReviewPayment = Boolean(state().capabilities?.has('portal.payment.review'));
    if (!rows.length) return '<div class="batch-warning">No payment cases are available for review.</div>';
    const fields = [
      ['Requisition date', 'requisition_date', { date: true }],
      ['Order no.', 'order_no'],
      ['Customer no.', 'cust_no'],
      ['Name in IMAB', 'name_imab'],
      ['Customer name', 'name'],
      ['Primary mobile', 'mobile_no'],
      ['Secondary mobile', 'secondary_mobile'],
      ['Branch', 'branch'],
      ['Loan officer', 'loan_officer'],
      ['HB invoice amount (balance due)', 'hb_invoice_amount', { amount: true }],
      ['Expected invoice amount', 'expected_invoice_amount', { amount: true }],
      ['Discount', 'discount', { amount: true }],
      ['Deposit paid to HBG', 'deposit_paid_hbg', { amount: true }],
      ['Deposit paid to JBL', 'deposit_paid_jbl', { amount: true }],
      ['Loan amount', 'loan_amount', { amount: true }],
      ['Repayment date', 'repayment_dates', { date: true }],
      ['Tenor', 'tenor'],
      ['Product', 'product'],
    ];
    return `<section class="payment-review-case-list"><p class="meta">Review each client using the complete payment row. Open a case for the timeline and supporting documents, then record that client's Head of Rural Call Up Comment.</p>${rows.map((row, index) => {
      const farmerId = String(row.farmer_id || document?.farmer_ids?.[index] || '');
      // Pending reviews must never reuse a legacy row-level comment: older
      // snapshots stored the order/requisition comment in that column. The
      // payment COL is authoritative only from the per-case review map.
      const comment = pendingReview
        ? comments[farmerId] || ''
        : row.call_up_comments || comments[farmerId] || '';
      const orderComment = row.order_call_up_comments
        ? `<div class="payment-review-reference"><strong>Order/requisition comment (reference only)</strong><span>${deps.escapeHtml(row.order_call_up_comments)}</span></div>`
        : '';
      return `<details class="payment-review-case-card" data-payment-case-card>
        <summary class="payment-review-case-summary"><div><span class="payment-review-case-number">Case ${index + 1}</span><h3>${deps.escapeHtml(row.name || row.name_imab || 'Unnamed customer')}</h3><p>${deps.escapeHtml([row.cust_no && `Customer ${row.cust_no}`, row.order_no && `Order ${row.order_no}`].filter(Boolean).join(' | ') || 'Identifiers not recorded')}</p><p class="payment-review-comment-preview${comment ? ' has-comment' : ''}"><span class="payment-review-comment-label">Payment comment (COL)</span><span data-payment-comment-preview>${deps.escapeHtml(comment || 'Not reviewed — no payment comment')}</span></p></div><span class="badge badge-orange">HOR review</span></summary>
        <div class="payment-review-case-body"><div class="payment-review-grid">${fields.map(([label, key, options]) => `<div class="payment-review-field"><span>${deps.escapeHtml(label)}</span><strong>${paymentReviewValue(row, key, options)}</strong></div>`).join('')}</div>
        ${orderComment}
        <div class="payment-review-case-actions"><button type="button" class="btn btn-secondary payment-open-case" data-farmer-id="${deps.escapeHtml(farmerId)}">Open case</button></div>
        <label class="payment-review-comment"><span>Payment Call Up Comment (COL)</span><textarea class="payment-case-comment" data-farmer-id="${deps.escapeHtml(farmerId)}" rows="3" placeholder="HOR decision for this client" required ${canReviewPayment ? '' : 'readonly'}>${deps.escapeHtml(comment)}</textarea></label>
        </div></details>`;
    }).join('')}${canReviewPayment ? `<div class="payment-review-submit"><button type="button" class="btn btn-primary" id="payment-review-approve" data-document-id="${deps.escapeHtml(document.id)}">Approve and create final payment</button></div>` : ''}</section>`;
  }

  async function openPaymentPreview(orderNumber, button) {
    const overlay = el('payment-preview-overlay');
    const target = el('payment-preview-content');
    const sub = el('payment-preview-sub');
    if (!overlay || !target || !orderNumber) return;
    const paymentNumber = requestedPaymentNumber();
    if (!paymentNumber) return;
    overlay.classList.add('open');
    if (el('payment-preview-title')) el('payment-preview-title').textContent = 'Payment Preview';
    if (sub) sub.textContent = `Payment #${paymentNumber} - Order ${orderNumber}`;
    target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    if (button) deps.setButtonLoading(button, true, 'Loading Preview...');
    try {
      const response = await deps.apiFetch('/payment-documents/' + encodeURIComponent(orderNumber) + '/preview-data/?payment_number=' + encodeURIComponent(paymentNumber));
      const preview = response.data?.preview || {};
      if (!response.ok || !response.data?.ok) {
        renderPaymentResult(target, { readiness: { blocked: preview.blocked || [], ready_count: preview.ready_count || 0 } });
        deps.showToast(response.data?.error || 'Payment preview is blocked.', 'error');
        return;
      }
      target.innerHTML = renderPrintablePayment(preview);
      deps.showToast('Payment preview shown in the Mini App.', 'success');
    } catch (err) {
      target.innerHTML = `<div class="batch-warning">${deps.escapeHtml(err.message || 'Could not load payment preview.')}</div>`;
      deps.showToast('Could not load payment preview.', 'error');
    } finally {
      if (button) deps.setButtonLoading(button, false);
    }
  }

  async function openFinalOrderHistory(documentId) {
    const response = await deps.apiFetch('/document-history/orders/' + encodeURIComponent(documentId) + '/preview/');
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.error || 'Could not load final order.', 'error');
    const batch = response.data.batch || {};
    openRequisitionPreview({
      ...batch,
      ready_count: batch.farmer_count || (batch.farmers || []).length,
      blocked_count: 0,
      warning_count: 0,
    }, { readOnly: true });
  }

  async function regenerateOrderHistory(orderNumber, farmerIds = [], requisitionDate = '', button) {
    if (!orderNumber) {
      deps.showToast('This requisition document has no order number.', 'error');
      return;
    }
    let ids = (farmerIds || []).map(value => String(value || '').trim()).filter(Boolean);
    let date = String(requisitionDate || '').trim();
    let batch = {
      order_number: orderNumber,
      requisition_date: date,
      farmers: ids.map(id => ({ id })),
    };
    // History records from older deployments did not expose their farmer
    // snapshot. Resolve the current batch before reusing the normal, audited
    // requisition generation path.
    if (!ids.length || !date) {
      const response = await deps.apiFetch('/requisition-batches/' + encodeURIComponent(orderNumber) + '/');
      if (!response.ok || !response.data?.ok) {
        deps.showToast(response.data?.error || 'Could not load the requisition batch.', 'error');
        return;
      }
      batch = response.data.batch || batch;
      ids = (batch.farmers || []).map(farmer => String(farmer.id || '').trim()).filter(Boolean);
      date = String(batch.requisition_date || '').trim();
      batch.farmers = (batch.farmers || []).filter(farmer => farmer.id);
    }
    if (!ids.length) {
      deps.showToast('No clients are linked to this requisition order.', 'error');
      return;
    }
    if (!date) {
      deps.showToast('This requisition has no date and cannot be regenerated.', 'error');
      return;
    }
    batch.order_number = orderNumber;
    batch.requisition_date = date;
    batch.farmers = batch.farmers?.length ? batch.farmers : ids.map(id => ({ id }));
    await generateRequisitionForBatch(batch, button);
    await deps.loadHistory?.('orders');
  }

  async function regeneratePaymentHistory(documentId, button) {
    if (!documentId) {
      deps.showToast('This payment document has no identifier.', 'error');
      return;
    }
    deps.setButtonLoading(button, true, 'Regenerating...');
    try {
      const response = await deps.portalApi.postJson(
        '/payment-document/' + encodeURIComponent(documentId) + '/regenerate/',
        {},
        deps.tg,
        csrfHeader(),
      );
      if (!response.ok || !response.data?.ok) {
        throw new Error(response.data?.error || 'Could not regenerate the payment document.');
      }
      const newDocument = response.data.document || {};
      deps.showToast(response.data.idempotent_replay
        ? 'The existing payment review is already current.'
        : 'New payment review generated. Head of Rural approval is required.', 'success');
      await deps.loadHistory?.('payments');
      if (newDocument.id) await openFinalPaymentHistory(newDocument.id);
    } catch (error) {
      deps.showToast(error.message || 'Could not regenerate the payment document.', 'error');
    } finally {
      deps.setButtonLoading(button, false);
    }
  }

  async function openFinalPaymentHistory(documentId) {
    const response = await deps.apiFetch('/payment-document-history/' + encodeURIComponent(documentId) + '/');
    if (!response.ok || !response.data?.ok) return deps.showToast(response.data?.error || 'Could not load payment document.', 'error');
    const document = response.data.document || {};
    const preview = response.data.preview || {};
    preview.rows = (preview.rows || []).map((row, index) => ({
      ...row,
      farmer_id: row.farmer_id || document.farmer_ids?.[index] || '',
    }));
    const overlay = el('payment-preview-overlay');
    if (el('payment-preview-title')) el('payment-preview-title').textContent = document.status === 'pending_review' ? 'Payment Review' : 'Payment Preview';
    if (el('payment-preview-sub')) el('payment-preview-sub').textContent = `Payment #${preview.payment_number || '-'} - Order ${preview.order_number || '-'}`;
    if (el('payment-preview-content')) {
      // Pending payment documents are a case-by-case HOR decision surface.
      // Final documents retain the printable table for historical reference.
      const content = el('payment-preview-content');
      const pendingReview = document.status === 'pending_review';
      content.innerHTML = pendingReview ? renderPaymentReviewCards(preview, document) : renderPrintablePayment(preview);
      if (pendingReview) bindPaymentReviewAccordion(content);
    }
    activePaymentReviewId = document.status === 'pending_review' ? document.id : null;
    activePaymentPrintPayload = { orderNumber: preview.order_number, paymentNumber: preview.payment_number };
    overlay?.classList.add('open');
  }

  async function approvePaymentReview(button) {
    const documentId = button?.dataset.documentId || activePaymentReviewId;
    const caseComments = {};
    document.querySelectorAll('.payment-case-comment').forEach(input => {
      const farmerId = String(input.dataset.farmerId || '').trim();
      if (farmerId) caseComments[farmerId] = String(input.value || '').trim();
    });
    const missing = Object.values(caseComments).some(value => !value);
    if (!documentId || !Object.keys(caseComments).length || missing) {
      deps.showToast('Enter a Head of Rural Call Up Comment for every selected case.', 'error');
      return;
    }
    deps.setButtonLoading(button, true, 'Approving...');
    try {
      const response = await deps.portalApi.postJson(
        '/payment-document/' + encodeURIComponent(documentId) + '/approve/',
        { case_call_up_comments: caseComments },
        deps.tg,
        csrfHeader(),
      );
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Could not approve payment.');
      deps.showToast('Payment approved and final workbook stored.', 'success');
      await openFinalPaymentHistory(response.data.document.id);
    } catch (error) {
      deps.showToast(error.message || 'Could not approve payment.', 'error');
    } finally {
      deps.setButtonLoading(button, false);
    }
  }

  function updateBatchPanel() {
    const panel = el('requisition-batch-panel');
    const writable = state().capabilities?.has('portal.requisition.write');
    const heading = document.querySelector('[data-requisition-heading]');
    const help = document.querySelector('[data-requisition-help]');
    if (heading) heading.textContent = writable ? 'Prepare Orders' : 'Orders';
    if (help) help.textContent = writable ? 'Assign an order to approved cases' : 'Approved cases awaiting an order';
    if (!state().capabilities?.has('portal.requisition.write')) {
      state().selectedRequisitions.clear();
      state().selectedRequisitionRevisions.clear();
      persistSelection();
      if (!panel) return;
      panel.hidden = true;
      panel.style.display = 'none';
      return;
    }
    persistSelection();
    if (!panel) return;
    const count = state().selectedRequisitions.size;
    if (count > 0) {
      panel.style.display = 'block';
      if (el('batch-prepare-fields')) el('batch-prepare-fields').hidden = false;
      updateProposedNumber();
      const badge = el('batch-selected-count');
      const visibleIds = new Set([...document.querySelectorAll('#req-list .farmer-card-checkbox')].map(node => node.dataset.id));
      const hiddenCount = [...state().selectedRequisitions].filter(id => !visibleIds.has(id)).length;
      if (badge) badge.textContent = `${count} selected${hiddenCount ? ` · ${hiddenCount} outside this page/filter` : ''}`;
    } else {
      panel.style.display = 'none';
      if (el('batch-prepare-fields')) el('batch-prepare-fields').hidden = true;
    }
  }

  let numberRequest = 0;
  async function updateProposedNumber() {
    const request = ++numberRequest;
    const field = el('batch-order-num');
    if (!field || !state().capabilities?.has('portal.requisition.finalize')) return;
    field.value = '';
    field.placeholder = 'Loading...';
    let status = el('batch-order-number-status');
    if (!status) {
      status = document.createElement('small');
      status.id = 'batch-order-number-status';
      status.className = 'field-help';
      status.setAttribute('role', 'status');
      field.closest('.order-selection-fields').insertAdjacentElement('afterend', status);
      field.setAttribute('aria-describedby', status.id);
    }
    status.replaceChildren();
    try {
      const params = new URLSearchParams({partner: state().requisitionPartner || 'HB'});
      for (const id of state().selectedRequisitions) params.append('farmer_ids', id);
      const result = await deps.apiFetch(`/requisition-queue/options/?${params}`);
      if (request !== numberRequest) return;
      if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Could not load the order number. Retry.');
      field.value = result.data.order_number;
      field.placeholder = '';
      status.replaceChildren();
    } catch (error) {
      if (request !== numberRequest) return;
      field.placeholder = 'Unavailable';
      status.textContent = error.message + ' ';
      const retry = document.createElement('button');
      retry.type = 'button'; retry.className = 'btn btn-secondary'; retry.textContent = 'Retry';
      retry.addEventListener('click', updateProposedNumber);
      status.append(retry);
    }
  }

  async function loadOrderSequence() {
    if (!state().capabilities?.has('portal.requisition.sequence.manage') || !el('requisition-sequence-panel')) return;
    const response = await deps.apiFetch('/requisition-numbering/');
    sequencePartner = String(el('requisition-sequence-partner')?.value || sequencePartner || 'HB');
    const rows = response.data?.sequences || [];
    const groups = [...new Map(rows.map(row => [row.group_id, row])).values()];
    let groupSelect = el('requisition-sequence-group');
    if (groups.length > 1 && !groupSelect) {
      const label = document.createElement('label'); label.textContent = 'Group';
      groupSelect = document.createElement('select'); groupSelect.id = 'requisition-sequence-group';
      for (const group of groups) {
        const option = document.createElement('option'); option.value = group.group_id; option.textContent = group.group_name;
        groupSelect.append(option);
      }
      label.append(groupSelect); el('requisition-sequence-panel').prepend(label);
      groupSelect.addEventListener('change', loadOrderSequence);
    }
    sequenceGroupId = groupSelect?.value || sequenceGroupId || groups[0]?.group_id || '';
    const row = rows.find(item => item.partner === sequencePartner && item.group_id === sequenceGroupId);
    const status = el('requisition-sequence-status');
    if (!response.ok || !response.data?.ok) {
      if (status) status.textContent = response.data?.error || 'Could not load the official sequence.';
      return;
    }
    sequenceRevision = Number(row?.revision || 0);
    if (el('requisition-sequence-panel-summary')) el('requisition-sequence-panel-summary').textContent = (response.data?.sequences || []).map(item => `${item.partner === 'ECOCONSERVE' ? 'Eco' : 'HB'}: ${item.next_order_number}`).join(' · ') || 'Not initialized';
    sequenceGroupId = String(row?.group_id || '');
    if (el('requisition-sequence-next')) el('requisition-sequence-next').value = row?.next_number || '';
    if (status) status.textContent = row
      ? `Next available: ${row.next_order_number}`
      : 'Not initialized. Enter the next number shown on the official paperwork.';
  }

  async function saveOrderSequence(button) {
    const nextNumber = Number(el('requisition-sequence-next')?.value || 0);
    const reason = String(el('requisition-sequence-reason')?.value || '').trim();
    if (!Number.isInteger(nextNumber) || nextNumber < 1 || !reason) {
      deps.showToast('Enter a positive next number and an adjustment reason.', 'error');
      return;
    }
    deps.setButtonLoading(button, true, 'Saving...');
    try {
      const response = await deps.portalApi.postJson('/requisition-numbering/', {
        group_id: sequenceGroupId, next_number: nextNumber,
        partner: sequencePartner, expected_revision: sequenceRevision, reason,
      }, deps.tg, csrfHeader());
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Could not save the sequence.');
      el('requisition-sequence-reason').value = '';
      deps.showToast(`Next official order is ${response.data.next_number}.`, 'success');
      await loadOrderSequence();
    } catch (error) {
      deps.showToast(error.message, 'error');
    } finally {
      deps.setButtonLoading(button, false);
    }
  }

  function currentRequisitionPayload() {
    const reqDateInput = el('batch-req-date');
    if (!reqDateInput) return null;
    const requisition_date = reqDateInput.value.trim();
    const farmer_ids = Array.from(state().selectedRequisitions);
    const workflow_revisions = Object.fromEntries(
      farmer_ids.map(id => [id, Number(state().selectedRequisitionRevisions.get(id) || 0)])
    );
    if (!requisition_date) {
      alert('Please select a Requisition Date.');
      return null;
    }
    if (!farmer_ids.length) {
      alert('No farmers selected.');
      return null;
    }
    return { farmer_ids, workflow_revisions, requisition_date, partner: state().requisitionPartner || 'HB', return_url: true };
  }

  function payloadAtPreviewRevision(payload, preview) {
    const revisions = preview?.workflow_revisions;
    if (!revisions || typeof revisions !== 'object') return payload;
    const currentRevisions = { ...payload.workflow_revisions };
    payload.farmer_ids.forEach(farmerId => {
      const revision = Number(revisions[String(farmerId)]);
      if (!Number.isInteger(revision) || revision < 1) return;
      currentRevisions[String(farmerId)] = revision;
    });
    return { ...payload, workflow_revisions: currentRevisions };
  }

  function openInvoiceOverlay(orderNumber) {
    const overlay = el('invoice-overlay');
    const overlaySub = el('invoice-overlay-sub');
    const batchNumInput = el('invoice-batch-number');
    const fileInput = el('invoice-file-input');
    const fileInfo = el('invoice-file-info');
    const submitBtn = el('invoice-submit-btn');
    const resultsDiv = el('invoice-results');
    if (!overlay || !batchNumInput) return;

    batchNumInput.value = orderNumber;
    overlaySub.textContent = `Batch: ${orderNumber}`;
    fileInput.value = '';
    fileInfo.style.display = 'none';
    fileInfo.textContent = '';
    submitBtn.disabled = true;
    resultsDiv.style.display = 'none';
    overlay.classList.add('open');
  }

  function paymentReadinessRows(items) {
    if (!items || !items.length) return '';
    return items.map(item => `
      <div class="batch-client-row">
        <div class="name">${deps.escapeHtml(item.customer_name || 'Unnamed client')}</div>
        <div class="meta">ID ${deps.escapeHtml(item.national_id || '-')} | ${window.PortalMiniAppHelpers.phoneLink(item.primary_phone)}</div>
        <div class="batch-warning" style="margin-top:8px;">Missing: ${(item.missing || []).map(deps.escapeHtml).join(', ')}</div>
      </div>
    `).join('');
  }

  function renderPaymentResult(target, payload) {
    if (!target) return;
    if (!payload) {
      target.innerHTML = '';
      return;
    }
    if (payload.document) {
      const doc = payload.document;
      const label = doc.status === 'final'
        ? 'Final payment document'
        : doc.status === 'pending_review'
          ? 'Payment draft awaiting Head of Rural review'
          : 'Payment preview';
      target.innerHTML = `
        <div class="batch-warning" style="background:#f0fdf4;border-color:#bbf7d0;color:#166534;margin-top:10px;">
          ${label} generated: ${deps.escapeHtml(doc.filename || '')}
          ${doc.drive_url ? `<button type="button" class="btn btn-secondary" id="batch-payment-open" style="margin-top:8px;width:100%;justify-content:center;" aria-label="Open in Drive" title="Open in Drive"><i data-lucide="external-link" aria-hidden="true"></i></button>` : ''}
        </div>
      `;
      el('batch-payment-open')?.addEventListener('click', () => deps.openPortalLink(doc.drive_url));
      return;
    }
    const readiness = payload.readiness || payload.data || {};
    const blocked = readiness.blocked || [];
    if (blocked.length) {
      target.innerHTML = `
        <div class="batch-warning-list" style="margin-top:10px;">
          <div class="batch-warning">Payment document is blocked for ${blocked.length} client(s). Resolve the missing fields below.</div>
          ${paymentReadinessRows(blocked)}
        </div>
      `;
      return;
    }
    target.innerHTML = `
      <div class="batch-warning" style="background:#f8fafc;border-color:#cbd5e1;color:#334155;margin-top:10px;">
        Payment document ready for ${readiness.ready_count || 0} client(s).
      </div>
    `;
  }

  async function checkPaymentReadiness(orderNumber) {
    const target = el('batch-detail-payment-result');
    if (!target) return;
    target.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    try {
      const { ok, data } = await deps.apiFetch('/payment-documents/' + encodeURIComponent(orderNumber) + '/readiness/');
      if (!ok || !data.ok) throw new Error(data.error || 'Could not check payment readiness.');
      renderPaymentResult(target, data);
    } catch (err) {
      target.innerHTML = `<div class="batch-warning">${deps.escapeHtml(err.message || 'Could not check payment readiness.')}</div>`;
    }
  }

  async function generatePaymentDocument(orderNumber, final, button) {
    const target = el('batch-detail-payment-result');
    const paymentNumber = requestedPaymentNumber();
    if (!paymentNumber) return;
    const label = final ? 'Generating Final...' : 'Loading Preview...';
    deps.setButtonLoading(button, true, label);
    try {
      if (!final) {
        const response = await deps.apiFetch('/payment-documents/' + encodeURIComponent(orderNumber) + '/preview-data/');
        const preview = response.data?.preview || {};
        if (!response.ok || !response.data?.ok) {
          renderPaymentResult(target, { readiness: { blocked: preview.blocked || [], ready_count: preview.ready_count || 0 } });
          throw new Error('Payment preview is blocked. Resolve the listed fields.');
        }
        target.innerHTML = renderPrintablePayment(preview);
        deps.showToast('Payment values preview shown in the Mini App.', 'success');
        return;
      }
      const path = '/payment-documents/' + encodeURIComponent(orderNumber) + '/' + (final ? 'finalize/' : 'preview/');
      const response = await deps.portalApi.postJson(path, { payment_number: paymentNumber }, deps.tg, csrfHeader());
      const data = response.data || {};
      if (!response.ok || !data.ok) {
        renderPaymentResult(target, data);
        deps.showToast(data.error || 'Payment document is not ready.', 'error');
        return;
      }
      renderPaymentResult(target, data);
      deps.showToast(data.idempotent_replay
        ? 'The existing payment review is already current.'
        : data.document?.status === 'pending_review'
        ? 'Payment draft submitted for Head of Rural review.'
        : 'Payment document stored in Drive.', 'success');
    } catch (err) {
      deps.showToast(err.message || 'Payment document generation failed.', 'error');
    } finally {
      deps.setButtonLoading(button, false);
    }
  }

  async function generateRequisitionForBatch(batch, button) {
    const farmers = batch.farmers || [];
    const farmerIds = farmers.map(farmer => farmer.id).filter(Boolean);
    if (!farmerIds.length) {
      deps.showToast('No clients are linked to this order.', 'error');
      return;
    }
    const reqDate = batch.requisition_date || new Date().toISOString().split('T')[0];
    const payload = {
      farmer_ids: farmerIds,
      workflow_revisions: Object.fromEntries(
        farmers.map(farmer => [String(farmer.id), Number(farmer.workflow_revision || 0)])
      ),
      order_number: batch.order_number,
      requisition_date: reqDate,
      return_url: true,
    };
    deps.setButtonLoading(button, true, 'Generating...');
    try {
      const response = await deps.portalApi.postJson('/requisition-queue/generate/', payload, deps.tg, csrfHeader());
      const result = response.data || {};
      if (!response.ok || !result.ok) {
        deps.showToast(result.error || 'Could not generate the requisition form.', 'error');
        return;
      }
      deps.showToast(result.drive_sync_pending
        ? 'Requisition saved. Saving the current workbook to Drive.'
        : 'Requisition form generated and stored.', 'success');
      await scheduleRequisitionDriveSync(result.batch, { openWhenReady: true });
      deps.loadQueue('batches', state().pages.batches || 1);
      openBatchDetail(batch.id || batch.order_number);
    } catch (err) {
      deps.showToast(err.message || 'Could not generate the requisition form.', 'error');
    } finally {
      deps.setButtonLoading(button, false);
    }
  }

  async function previewRequisitionInApp(payload, button) {
    deps.setButtonLoading(button, true, 'Loading Preview...');
    try {
      const response = await deps.portalApi.postJson('/requisition-queue/preview/', payload, deps.tg, csrfHeader());
      if (!response.ok || !response.data?.ok) throw new Error(response.data?.error || 'Could not load preview.');
      openRequisitionPreview(response.data, { readOnly: true });
    } catch (err) { deps.showToast(err.message, 'error'); }
    finally { deps.setButtonLoading(button, false); }
  }

  async function openBatchDetail(orderNumber) {
    const pageReference = document.getElementById('portal-screen')?.dataset.orderReference;
    if (!pageReference) {
      window.location.assign('/portal/orders/' + encodeURIComponent(orderNumber) + '/?' + new URLSearchParams({search: state().searches?.batches || ''}));
      return;
    }
    if (!orderNumber) return;
    const overlay = el('batch-detail-overlay');
    const title = el('batch-detail-title');
    const sub = el('batch-detail-sub');
    const summary = el('batch-detail-summary');
    const actions = el('batch-detail-actions');
    const invoiceResult = el('batch-detail-invoice-result');
    const clients = el('batch-detail-clients');
    title.textContent = 'Order details';
    sub.textContent = 'Loading batch details...';
    summary.innerHTML = '';
    actions.innerHTML = '';
    invoiceResult.innerHTML = '';
    clients.innerHTML = '<div class="empty-state"><div class="spinner-inline"></div></div>';
    overlay.classList.add('open');

    const { ok, data } = await deps.apiFetch('/requisition-batches/' + encodeURIComponent(orderNumber) + '/');
    if (!ok || !data.ok) {
      clients.innerHTML = `<div class="empty-state"><div class="es-title">Could not load batch</div><div class="es-sub">${deps.escapeHtml(data.error || 'Try again.')}</div></div>`;
      return;
    }
    const batch = data.batch;
    title.textContent = `Order ${batch.order_number}`;
    activeBatch = batch;
    const inv = batch.invoice_summary || {};
    sub.textContent = `${batch.requisition_date ? deps.fmtDate(batch.requisition_date) : 'No date'} · ${batch.status_label}${batch.is_legacy ? ' · Legacy' : ''}`;
    const version = el('batch-detail-version');
    if (version) { version.hidden = batch.is_legacy; version.textContent = 'v' + batch.version; }
    const count = el('batch-detail-client-count');
    if (count) count.textContent = `${batch.farmer_count || 0} total`;
    summary.innerHTML = [
      { label: 'Clients', icon: 'users', value: batch.farmer_count || 0 },
      { label: 'Invoiced', icon: 'receipt-text', value: inv.invoiced_count || 0 },
      { label: 'Pending', icon: 'clock-3', value: inv.pending_invoice_count ?? 0 },
    ].map(item => `<div class="order-metric"><i data-lucide="${item.icon}" aria-hidden="true"></i><strong>${deps.escapeHtml(item.value)}</strong><span>${item.label}</span></div>`).join('');
    const hasRequisitionOutput = Boolean(batch.drive_url);
    const legacyRecord = !batch.id;
    const drivePending = batch.status !== 'cancelled' && batch.drive_sync_status === 'pending';
    const driveRetryNeeded = batch.status !== 'cancelled' && batch.drive_sync_status === 'retryable_failure';
    actions.innerHTML = `
      ${hasRequisitionOutput
        ? '<button class="btn btn-primary" id="batch-detail-download" aria-label="Open in Drive" title="Open in Drive"><i data-lucide="external-link" aria-hidden="true"></i></button>'
        : drivePending
          ? '<button class="btn btn-primary" disabled aria-label="Saving to Drive" title="Saving to Drive"><i data-lucide="cloud-upload" aria-hidden="true"></i></button>'
          : driveRetryNeeded
            ? '<button class="btn btn-secondary" id="batch-detail-retry-sync" aria-label="Retry Drive storage" title="Retry Drive storage"><i data-lucide="cloud-upload" aria-hidden="true"></i></button>'
            : ''}
      ${batch.has_requisition_file && batch.status !== 'cancelled' ? '<button class="btn btn-secondary" id="batch-detail-preview" aria-label="Preview order" title="Preview order"><i data-lucide="eye" aria-hidden="true"></i></button>' : ''}
      ${batch.download_url ? '<button type="button" class="btn btn-secondary" data-order-workbook="true" aria-label="Download workbook" title="Download workbook"><i data-lucide="download" aria-hidden="true"></i></button>' : ''}
      ${batch.status !== 'cancelled' && batch.finalized && state().capabilities?.has('portal.invoice.write') ? '<button class="btn btn-secondary" id="batch-detail-upload" aria-label="Upload invoices" title="Upload invoices"><i data-lucide="upload" aria-hidden="true"></i></button>' : ''}
      ${batch.can_cancel && state().capabilities?.has('portal.requisition.write') ? `<a class="btn btn-secondary" aria-label="Add clients" title="Add clients" href="/portal/s/requisition/?partner=${encodeURIComponent(batch.fulfillment_partner)}&date=${encodeURIComponent(batch.requisition_date)}&append_order=${encodeURIComponent(batch.id)}"><i data-lucide="user-round-plus" aria-hidden="true"></i></a>` : ''}
      ${batch.can_cancel && state().capabilities?.has('portal.requisition.finalize') ? '<button class="btn btn-secondary" id="batch-detail-cancel" aria-label="Cancel order" title="Cancel order"><i data-lucide="circle-x" aria-hidden="true"></i></button>' : ''}
    `;
    if (inv.last_invoice_upload_status) {
      const cls = inv.last_invoice_upload_status === 'success' ? 'badge-green' : inv.last_invoice_upload_status === 'partial' ? 'badge-orange' : 'badge-red';
      invoiceResult.innerHTML = `<span class="badge ${cls}">Last invoice upload: ${deps.escapeHtml(inv.last_invoice_upload_status)}</span>${inv.last_invoice_upload_error ? `<div class="batch-warning" style="margin-top:8px;">${deps.escapeHtml(inv.last_invoice_upload_error)}</div>` : ''}`;
    } else {
      invoiceResult.innerHTML = inv.invoiced_count > 0
        ? `<span class="badge badge-green">${inv.invoiced_count} invoiced</span>`
        : '<span class="badge badge-grey">Awaiting invoices</span>';
    }
    const storage = el('batch-detail-storage');
    if (storage) {
      storage.hidden = batch.status === 'cancelled' || !['pending', 'retryable_failure'].includes(batch.drive_sync_status);
      storage.textContent = batch.drive_sync_status === 'pending' ? 'Drive storage pending' : 'Drive storage needs retry';
    }
    if (batch.status !== 'cancelled' && batch.drive_sync_status === 'pending') {
      scheduleRequisitionDriveSync(batch).then((updated) => {
        if (updated?.drive_sync_status === 'succeeded' && activeBatch?.id === batch.id) {
          openBatchDetail(batch.id);
        }
      });
    } else if (batch.status !== 'cancelled' && batch.drive_sync_status === 'retryable_failure') {
      scheduleRequisitionDriveSync(batch);
    }
    if (batch.status === 'cancelled') invoiceResult.innerHTML = `<a class="btn btn-primary" href="/portal/s/requisition/?partner=${encodeURIComponent(batch.fulfillment_partner)}">View released cases</a>`;
    else if (batch.is_legacy) invoiceResult.innerHTML = '';
    const signoff = el('batch-detail-signoff');
    const physical = batch.physical_signoff || {};
    const signoffBinding = JSON.stringify([
      batch.id, batch.version, batch.status, legacyRecord,
      physical.source_version, physical.source_checksum, physical.source_available,
      physical.status, physical.id, physical.can_upload, physical.can_replace,
      physical.approval_role, physical.pending_replacement?.id,
    ]);
    // Keep the native input alive during a picker or same-version storage refresh.
    if (signoff.dataset.binding !== signoffBinding || !signoff.querySelector('.history-signed-scan')) {
      signoff.innerHTML = batch.status === 'cancelled' ? '<p>Cancelled order retained for history.</p>' : legacyRecord ? '<p>Historical record. No retained document is available for signed-copy upload.</p>' : deps.renderOrderSignoff(batch);
      signoff.dataset.binding = signoffBinding;
    }
    clients.innerHTML = deps.portalHelpers.batchClientRows(batch.farmers || [], {}, batch.reference);
    window.lucide?.createIcons();
  }

  async function requestRequisitionPreview(appendBatchId = null) {
    const payload = currentRequisitionPayload();
    if (!payload) return;
    payload.append_batch_id = appendBatchId === null ? (new URLSearchParams(window.location.search).get('append_order') || '') : appendBatchId;
    const sequence = ++previewSequence;
    try {
      deps.showToast('Preparing batch preview...');
      const result = await deps.portalApi.postJson('/requisition-queue/preview/', payload, deps.tg, csrfHeader());
      if (sequence !== previewSequence) return;
      const data = result.data || {};
      if (!result.ok || !data.ok) {
        showRequisitionError(data, 'Could not prepare the order preview. Try again.');
        return;
      }
      const changedIds = payload.farmer_ids.filter(id =>
        Number(data.workflow_revisions?.[id]) > 0
        && Number(data.workflow_revisions[id]) !== Number(payload.workflow_revisions[id]));
      if (changedIds.length) {
        const names = changedIds.map(id => {
          const item = [...(data.ready || []), ...(data.blocked || [])].find(row => String(row.farmer?.id || row.id) === id);
          return item?.farmer?.customer_name || item?.customer_name || 'Selected case';
        });
        data.warnings = [...(data.warnings || []), {
          code: 'case_changed_since_selection',
          message: `Changed since selection: ${names.join(', ')}. Review the updated values in this preview before finalizing.`,
        }];
        data.warning_count = data.warnings.length;
      }
      // The reviewed preview has its own revision binding. Preserve the
      // original selection revision until the operator finalizes or reselects.
      state().pendingRequisitionPayload = {
        ...payloadAtPreviewRevision(payload, data),
        preview_token: data.preview_token,
        finalize_request_id: requisitionRequestId(),
      };
      numberRequest += 1;
      el('batch-order-number-status')?.replaceChildren();
      if (el('batch-order-num')) el('batch-order-num').value = data.order_number;
      openRequisitionPreview(data, { readOnly: false });
    } catch (err) {
      if (sequence !== previewSequence) return;
      deps.showToast('Could not load the order preview. Check your connection and try again.', 'error');
    }
  }

  function showRequisitionError(data, fallback) {
    const details = [];
    for (const [field, messages] of Object.entries(data.field_errors || {})) {
      const label = {requisition_date:'Requisition date',farmer_ids:'Selected cases'}[field] || field.replaceAll('_', ' ');
      for (const message of (Array.isArray(messages) ? messages : [messages])) {
        if (typeof message === 'string' && message.trim()) details.push(`${label}: ${message}`);
      }
    }
    for (const item of data.blocked || []) {
      const name = item.farmer?.customer_name || 'Selected customer';
      for (const reason of item.missing || []) details.push(`${name}: ${reason}`);
    }
    const message = data.error || data.message?.text || fallback;
    deps.showToast(details[0] || message, 'error');
    const target = el('requisition-preview-warnings');
    if (target) target.innerHTML = `<section class="requisition-blocker-list" role="alert"><h3>Order needs attention</h3><p>${deps.escapeHtml(message)}</p>${details.length ? `<ul>${details.map(item => `<li>${deps.escapeHtml(item)}</li>`).join('')}</ul>` : ''}</section>`;
    if ((data.blocked || []).length) {
      const confirm = el('requisition-preview-confirm');
      if (confirm) { confirm.dataset.validationBlocked = 'true'; confirm.disabled = true; }
      const note = el('requisition-finalize-note');
      if (note) { note.hidden = false; note.textContent = 'Correct the listed details in the case, then return to Order Preparation and preview again.'; }
    }
  }

  function downloadRequisitionWorkbook(action) {
    const url = action.href;
    const filename = action.dataset.filename;
    if (!url || !filename) return deps.showToast('Reopen this order in Batches to get a new download link.', 'error');
    deps.downloadPortalFile?.({url, filename});
  }

  function openRequisitionPreview(data, { readOnly = false } = {}) {
    const overlay = el('requisition-preview-overlay');
    const sub = el('requisition-preview-sub');
    const summary = el('requisition-preview-summary');
    const warnings = el('requisition-preview-warnings');
    const list = el('requisition-preview-list');
    const confirm = el('requisition-preview-confirm');
    const cancel = el('requisition-preview-cancel');
    const progress = el('requisition-preview-progress');
    const note = el('requisition-finalize-note');
    sub.textContent = `Order ${data.order_number} - ${deps.fmtDate(data.requisition_date)}`;
    summary.innerHTML = deps.summaryGrid([
      { label: 'Ready', value: String(data.ready_count || 0) },
      { label: 'Blocked', value: String(data.blocked_count || 0) },
      { label: 'Warnings', value: String(data.warning_count || 0) },
    ]);
    deps.renderWarnings(warnings, data.warnings || []);
    const blockers = (data.blocked || []).map(item => {
      const name = item.farmer?.customer_name || 'Selected case';
      return `<article class="requisition-blocked-case"><h4>${deps.escapeHtml(name)}</h4><ul>${(item.missing || []).map(reason => `<li>${deps.escapeHtml(reason)}</li>`).join('') || '<li>This case is not ready. Refresh the case to check its current status.</li>'}</ul></article>`;
    }).join('');
    list.innerHTML = `${blockers ? `<section class="requisition-blocker-list" role="alert"><h3>Fix these items before finalizing</h3>${blockers}</section>` : ''}${renderPrintableRequisition(data)}`;
    if (!readOnly && data.append_candidates?.length) {
      list.insertAdjacentHTML('afterbegin', `<label class="order-append-choice">Order for this date<select id="requisition-append-choice"><option value="">Create a new order</option>${data.append_candidates.map(item => `<option value="${deps.escapeHtml(item.id)}" ${item.id === data.append_batch_id ? 'selected' : ''}>Add to ${deps.escapeHtml(item.order_number)} (${item.farmer_count} cases)</option>`).join('')}</select></label>${data.append_batch_id ? `<p class="meta">${data.existing_count} existing cases included. Generating replaces the unsigned workbook; the order number stays the same.</p>` : ''}`);
      el('requisition-append-choice').addEventListener('change', event => {
        confirm.disabled = true;
        state().pendingRequisitionPayload = null;
        requestRequisitionPreview(event.target.value);
      });
    }
    // A previous generation may have left the progress row visible. History
    // previews are read-only and must never imply that a workbook is being
    // generated or make another generation request.
    if (progress) progress.hidden = true;
    // One visible finalization action: Telegram's main button when supported,
    // otherwise the ordinary page button. The hidden proxy retains its handler.
    confirm.hidden = readOnly;
    confirm.toggleAttribute('aria-hidden', confirm.hidden);
    delete confirm.dataset.validationBlocked;
    delete confirm.dataset.mainActionProxy;
    if (readOnly) confirm.removeAttribute('data-main-action');
    else confirm.dataset.mainAction = `Generate ${data.order_number}`;
    confirm.disabled = readOnly || (data.blocked_count || 0) > 0 || !(data.ready_count || 0);
    confirm.textContent = confirm.disabled && !readOnly
      ? `Resolve ${data.blocked_count || 0} blocked case${Number(data.blocked_count || 0) === 1 ? '' : 's'}`
      : `Generate ${data.order_number}`;
    if (note) {
      note.hidden = readOnly;
      note.textContent = confirm.disabled
        ? 'Fix the highlighted items for each blocked case, then return to Order Preparation and preview again.'
        : 'The order becomes final when its signed copy is accepted.';
    }
    if (cancel) cancel.textContent = readOnly ? 'Close Preview' : 'Back';
    overlay.classList.add('open');
  }

  async function generateRequisitionFromPreview() {
    const payload = state().pendingRequisitionPayload;
    if (!payload) return;
    const confirm = el('requisition-preview-confirm');
    if (state().generatingRequisition) return;
    state().generatingRequisition = true;
    const progress = el('requisition-preview-progress');
    const mainButton = deps.tg?.MainButton;
    const usingTelegramMainButton = Boolean(mainButton);
    if (progress) {
      progress.hidden = false;
      progress.querySelector('span:last-child').textContent = 'Generating and saving Excel…';
    }
    confirm.disabled = true;
    deps.setButtonLoading(confirm, true, 'Finalizing…');
    if (usingTelegramMainButton) {
      mainButton.setText?.('Generating…');
      mainButton.showProgress?.(false);
    }
    try {
      const response = await deps.portalApi.postJson('/requisition-queue/finalize/', {
        preview_token: payload.preview_token,
        client_request_id: payload.finalize_request_id,
      }, deps.tg, csrfHeader());
      const result = response.data || {};
      if (!response.ok || !result.ok) {
        showRequisitionError(result, 'Could not finalize this order. Try again; no new order will be created by retrying.');
        return;
      }
      deps.showToast(result.drive_sync_pending
        ? 'Requisition saved. Saving the current workbook to Drive.'
        : 'Order workbook saved to Order Details. Awaiting signed copy.', 'success');
      const batch = result.batch || {};
      const summary = el('requisition-preview-summary');
      const warnings = el('requisition-preview-warnings');
      const list = el('requisition-preview-list');
      const note = el('requisition-finalize-note');
      if (summary) summary.innerHTML = deps.summaryGrid([
        { label: 'Order', value: String(batch.order_number || '') },
        { label: 'Cases', value: String(batch.farmer_count || 0) },
        { label: 'Date', value: deps.fmtDate(batch.requisition_date) },
      ]);
      if (warnings) warnings.innerHTML = '';
      const downloadUrl = batch.download_url || result.download_url;
      if (list) list.innerHTML = `<div class="requisition-finalized-state" role="status"><i data-lucide="file-check" aria-hidden="true"></i><div><strong>Order ${deps.escapeHtml(batch.order_number || '')} generated</strong><p>Upload the signed copy to release cases for invoices and installation.</p>${downloadUrl ? `<a class="btn btn-secondary" id="requisition-workbook-download" href="${deps.escapeHtml(downloadUrl)}" data-filename="${deps.escapeHtml(batch.filename || result.filename || `JBL_Requisition_Form_${batch.order_number}.xlsx`)}">Download workbook</a>` : ''}</div></div>`;
      if (note) note.hidden = true;
      if (el('requisition-preview-sub')) el('requisition-preview-sub').textContent = 'Official order saved';
      confirm.removeAttribute('data-main-action');
      delete confirm.dataset.mainActionProxy;
      confirm.hidden = true;
      confirm.setAttribute('aria-hidden', 'true');
      if (el('requisition-preview-cancel')) el('requisition-preview-cancel').textContent = 'Done';
      window.lucide?.createIcons();
      scheduleRequisitionDriveSync(batch, { openWhenReady: false });
      state().selectedRequisitions.clear();
      state().selectedRequisitionRevisions.clear();
      state().pendingRequisitionPayload = null;
      el('batch-order-num').value = '';
      el('batch-req-date').value = '';
      updateBatchPanel();
      deps.loadQueue('requisition', 1);
      deps.loadQueue('batches', 1);
    } catch (err) {
      console.error(err);
      deps.showToast('Could not confirm the order result. Check Batches before retrying.', 'error');
    } finally {
      state().generatingRequisition = false;
      if (progress) progress.hidden = true;
      if (usingTelegramMainButton) {
        mainButton.hideProgress?.();
        mainButton.setText?.('Finalize Order');
      }
      if (state().pendingRequisitionPayload) {
        deps.setButtonLoading(confirm, false);
        confirm.disabled = confirm.dataset.validationBlocked === 'true';
      }
    }
  }

  function validateInvoiceFile(file, maxBytes, maxMb) {
    if (deps.portalHelpers.validateInvoiceFile) return deps.portalHelpers.validateInvoiceFile(file, maxBytes, maxMb);
    if (!file) return 'Select a PDF file first.';
    if (!String(file.name || '').toLowerCase().endsWith('.pdf')) return 'Only PDF files are supported.';
    if (file.size > maxBytes) {
      return `This PDF is ${deps.portalHelpers.invoiceFileSizeLabel(file.size)}. Maximum supported size is ${maxMb} MB.`;
    }
    return '';
  }

  function bindInvoiceUpload() {
    const invoiceOverlay = el('invoice-overlay');
    const invoiceOverlayClose = el('invoice-overlay-close');
    const invoiceUploadForm = el('invoice-upload-form');
    const invoiceFileInput = el('invoice-file-input');
    const invoiceFileInfo = el('invoice-file-info');
    const invoiceSubmitBtn = el('invoice-submit-btn');
    const invoiceResults = el('invoice-results');
    const invoiceResultsSummary = el('invoice-results-summary');
    const invoiceResultsList = el('invoice-results-list');
    if (!invoiceOverlay || !invoiceUploadForm) return;

    const invoiceUploadMaxMb = Number(window.PORTAL_CONFIG?.invoiceUploadMaxFileSizeMb || 8);
    const invoiceUploadMaxBytes = Math.max(1, invoiceUploadMaxMb) * 1024 * 1024;

    function closeInvoiceOverlay() {
      invoiceOverlay.classList.remove('open');
    }

    invoiceOverlayClose.addEventListener('click', closeInvoiceOverlay);
    invoiceOverlay.addEventListener('click', e => {
      if (e.target === invoiceOverlay) closeInvoiceOverlay();
    });

    invoiceFileInput.addEventListener('change', () => {
      const file = invoiceFileInput.files[0];
      if (file) {
        const validationError = validateInvoiceFile(file, invoiceUploadMaxBytes, invoiceUploadMaxMb);
        if (validationError) {
          deps.showToast(validationError, 'error');
          invoiceFileInput.value = '';
          invoiceFileInfo.style.display = 'none';
          invoiceSubmitBtn.disabled = true;
          return;
        }
        invoiceFileInfo.textContent = `Selected: ${file.name} (${deps.portalHelpers.invoiceFileSizeLabel(file.size)}). Limit: ${invoiceUploadMaxMb} MB.`;
        invoiceFileInfo.style.display = 'block';
        invoiceSubmitBtn.disabled = false;
      } else {
        invoiceFileInfo.style.display = 'none';
        invoiceSubmitBtn.disabled = true;
      }
    });

    invoiceUploadForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (invoiceUploadInProgress) return;
      const file = invoiceFileInput.files[0];
      const validationError = validateInvoiceFile(file, invoiceUploadMaxBytes, invoiceUploadMaxMb);
      if (validationError) {
        deps.showToast(validationError, 'error');
        return;
      }
      if (navigator.onLine === false) {
        deps.updateConnectionBanner();
        deps.showToast('Offline. Reconnect before uploading invoice PDFs.', 'error');
        return;
      }

      invoiceUploadInProgress = true;
      invoiceSubmitBtn.disabled = true;
      const origBtnText = invoiceSubmitBtn.textContent;
      invoiceSubmitBtn.textContent = 'Extracting & Syncing...';

      try {
        const formData = new FormData(invoiceUploadForm);
        const response = await deps.portalApi.postForm('/requisition-batches/upload-invoices/', formData, deps.tg, csrfHeader());
        if (!response.ok) throw new Error((response.data || {}).error || 'Failed to process invoices.');

        const res = response.data || {};
        if (!res.ok && !(res.results || []).length) throw new Error(res.error || 'Invoice extraction failed.');

        deps.showToast(
          res.ok ? `Invoices processed successfully! Matched ${res.matched_count} of ${res.total_parsed}.` : (res.error || 'No invoice matched. Review the details below.'),
          res.ok ? 'success' : 'error'
        );
        if (res.requires_confirmation) {
          invoiceResultsSummary.textContent = `Review ${res.total_parsed || 0} extracted invoice(s). No farmer or Sheet has been updated yet.`;
          const matchCandidates = res.match_candidates || [];
          const candidateOptions = selectedId => '<option value="">Select the matching applicant</option>' + matchCandidates.map(candidate => `<option value="${deps.escapeHtml(candidate.id)}"${String(candidate.id) === String(selectedId || '') ? ' selected' : ''}>${deps.escapeHtml(String(candidate.applicant_name || candidate.lead_name || 'Unnamed applicant').toUpperCase())} · ID ${deps.escapeHtml(candidate.applicant_national_id || candidate.lead_national_id || '-')}</option>`).join('');
          const comparison = (row, candidate) => `<div class="invoice-upload-comparison"><div><strong>FarmUp lead</strong><span>${deps.escapeHtml(String(candidate?.lead_name || '-').toUpperCase())}</span><small>ID ${deps.escapeHtml(candidate?.lead_national_id || '-')} · <span data-miniapp-phone>${deps.escapeHtml(candidate?.lead_phone || '-')}</span></small></div><div><strong>Invoice holder</strong><span>${deps.escapeHtml(String(row.customer_name || '-').toUpperCase())}</span><small>ID ${deps.escapeHtml(row.customer_id || '-')} · <span data-miniapp-phone>${deps.escapeHtml(row.customer_phone || '-')}</span></small></div><div><strong>SysUp applicant</strong><span>${deps.escapeHtml(String(candidate?.applicant_name || '-').toUpperCase())}</span><small>ID ${deps.escapeHtml(candidate?.applicant_national_id || '-')} · <span data-miniapp-phone>${deps.escapeHtml(candidate?.applicant_phone || '-')}</span></small></div></div>`;
          invoiceResultsList.innerHTML = (res.results || []).map(row => {
            const proposed = matchCandidates.find(candidate => String(candidate.id) === String(row.proposed_farmer_id || '')) || row.proposed_farmer;
            return `
            <div class="batch-client-row invoice-draft-row" data-invoice="${deps.escapeHtml(row.id)}">
              <label>Invoice no<input data-field="invoice_no" value="${deps.escapeHtml(row.invoice_no || '')}"></label>
              <label>Invoice date<input type="text" inputmode="numeric" placeholder="DD-MM-YYYY" data-field="invoice_date" value="${deps.escapeHtml(deps.fmtDate(row.invoice_date || ''))}"></label>
              <label>Customer<input data-field="customer_name" value="${deps.escapeHtml(row.customer_name || '')}"></label>
              <label>ID<input data-field="customer_id" value="${deps.escapeHtml(row.customer_id || '')}"></label>
              <label>Phone<input data-field="customer_phone" value="${deps.escapeHtml(row.customer_phone || '')}"></label>
              <label>Invoice amount<input inputmode="decimal" data-field="invoice_amount" value="${deps.escapeHtml(row.invoice_amount || '')}"></label>
              <label>Discount<input inputmode="decimal" data-field="discount" value="${deps.escapeHtml(row.discount || '')}"></label>
              <label>Payment<input inputmode="decimal" data-field="payment" value="${deps.escapeHtml(row.payment || '')}"></label>
              <label>Balance due<input inputmode="decimal" data-field="balance_due" value="${deps.escapeHtml(row.balance_due || '')}"></label>
              <label class="invoice-draft-match">Match to applicant<select data-field="farmer_id">${candidateOptions(row.proposed_farmer_id)}</select></label>
              ${comparison(row, proposed)}
            </div>`;
          }).join('') + '<button class="btn btn-primary" type="button" id="invoice-confirm-batch">Confirm Entire Batch</button>';
          invoiceResultsList.querySelectorAll('.invoice-draft-row').forEach(draft => {
            draft.querySelector('[data-field="farmer_id"]')?.addEventListener('change', event => {
              const row = (res.results || []).find(item => String(item.id) === String(draft.dataset.invoice)) || {};
              const candidate = matchCandidates.find(item => String(item.id) === String(event.target.value));
              const wrapper = document.createElement('div');
              wrapper.innerHTML = comparison(row, candidate);
              const current = draft.querySelector('.invoice-upload-comparison');
              if (current && wrapper.firstElementChild) current.replaceWith(wrapper.firstElementChild);
            });
          });
          el('invoice-confirm-batch')?.addEventListener('click', async event => {
            deps.setButtonLoading(event.currentTarget, true, 'Confirming...');
            try {
              for (const draft of invoiceResultsList.querySelectorAll('.invoice-draft-row')) {
                const body = {};
                draft.querySelectorAll('[data-field]').forEach(input => { body[input.dataset.field] = input.value; });
                const saved = await deps.apiFetch('/invoice-pool/' + encodeURIComponent(draft.dataset.invoice) + '/draft/', { method: 'POST', body: JSON.stringify(body) });
                if (!saved.ok || !saved.data?.ok) throw new Error(saved.data?.error || 'Could not save an invoice draft.');
              }
              const confirmed = await deps.apiFetch('/invoice-batches/' + encodeURIComponent(res.invoice_batch_id) + '/confirm/', { method: 'POST', body: JSON.stringify({}) });
              if (!confirmed.ok && confirmed.status !== 202) throw new Error(confirmed.data?.error || 'Batch confirmation failed.');
              deps.showToast(confirmed.data?.batch?.sync_status === 'success' ? 'Invoice batch confirmed and synchronized.' : 'Batch committed; Sheet synchronization needs retry.', confirmed.data?.batch?.sync_status === 'success' ? 'success' : 'warning');
              deps.loadQueue('batches', state().pages.batches || 1);
              // Refresh the open batch so the invoiced/pending counters and
              // upload-status badge change immediately after confirmation.
              closeInvoiceOverlay();
              if (activeBatch?.id) await openBatchDetail(activeBatch.id);
            } catch (err) { deps.showToast(err.message, 'error'); }
            finally { deps.setButtonLoading(event.currentTarget, false); }
          });
        } else {
          invoiceResultsSummary.textContent = deps.portalHelpers.invoiceResultsSummary(res);
          invoiceResultsList.innerHTML = deps.portalHelpers.invoiceResultRows(res);
        }
        invoiceResults.style.display = 'block';
        deps.loadQueue('batches', state().pages.batches || 1);
      } catch (err) {
        deps.showToast(err.message, 'error');
      } finally {
        invoiceUploadInProgress = false;
        invoiceSubmitBtn.disabled = false;
        invoiceSubmitBtn.textContent = origBtnText;
      }
    });
  }

  function bindEvents() {
    if (!document.documentElement.dataset.portalRequisitionEventsBound) {
      document.documentElement.dataset.portalRequisitionEventsBound = 'true';
      document.addEventListener('click', async event => {
        const action = event.target.closest(
          '#btn-generate-requisition, #requisition-preview-confirm, #batch-detail-cancel, '
          + '#requisition-preview-close, #requisition-preview-cancel, #batch-detail-close, '
          + '#batch-detail-download, #batch-detail-generate, #batch-detail-preview, '
          + '#batch-detail-upload, #batch-detail-retry-sync, #requisition-sequence-save, #requisition-workbook-download, [data-order-workbook]'
        );
        if (action) {
          event.preventDefault();
          if (action.id === 'btn-generate-requisition') requestRequisitionPreview();
          else if (action.matches('[data-order-workbook]')) deps.downloadPortalFile({url:activeBatch?.download_url, filename:activeBatch?.filename});
          else if (action.id === 'requisition-workbook-download') downloadRequisitionWorkbook(action);
          else if (action.id === 'requisition-sequence-save') saveOrderSequence(action);
          else if (action.id === 'requisition-preview-confirm') generateRequisitionFromPreview();
          else if (action.id === 'batch-detail-cancel') {
            if (!window.confirm(`Cancel order ${activeBatch.order_number}? Cases return to Prepare Orders. Its unsigned number can be reused.`)) return;
            deps.setButtonLoading(action, true, 'Cancelling…');
            deps.portalApi.postJson(`/requisition-batches/${activeBatch.id}/cancel/`, {expected_version: activeBatch.version}, deps.tg, csrfHeader())
              .then(result => {
                if (!result.ok || !result.data?.ok) throw new Error(result.data?.error || 'Cancellation failed.');
                el('batch-detail-overlay').classList.remove('open');
                deps.showToast('Order cancelled.', 'success');
                deps.loadQueue('requisition', 1);
                deps.loadDashboard();
                openBatchDetail(activeBatch.id);
              }).catch(error => deps.showToast(error.message, 'error'))
              .finally(() => deps.setButtonLoading(action, false));
          }
          else if (action.id === 'requisition-preview-close' || action.id === 'requisition-preview-cancel') {
            const confirm = el('requisition-preview-confirm');
            confirm?.removeAttribute('data-main-action');
            if (confirm) {
              confirm.hidden = true;
              confirm.setAttribute('aria-hidden', 'true');
            }
            el('requisition-preview-overlay')?.classList.remove('open');
          }
          else if (action.id === 'batch-detail-close') el('batch-detail-overlay')?.classList.remove('open');
          else if (!activeBatch) deps.showToast('Batch details are unavailable. Close and reopen this batch.', 'error');
          else if (action.id === 'batch-detail-download') deps.openPortalLink(activeBatch.drive_url);
          else if (action.id === 'batch-detail-retry-sync') {
            deps.setButtonLoading(action, true, 'Saving to Drive...');
            const refreshed = await scheduleRequisitionDriveSync(
              { ...activeBatch, drive_sync_status: 'retryable_failure' },
              { openWhenReady: true, automatic: false },
            );
            if (refreshed?.drive_sync_status === 'succeeded') openBatchDetail(activeBatch.id);
            else deps.setButtonLoading(action, false);
          }
          else if (action.id === 'batch-detail-generate') generateRequisitionForBatch(activeBatch, action);
          else if (action.id === 'batch-detail-preview') {
            openRequisitionPreview({...activeBatch, ready: activeBatch.farmers || [], ready_count: activeBatch.farmer_count,
              blocked_count: 0, warning_count: 0, warnings: []}, {readOnly: true});
          }
          else if (action.id === 'batch-detail-upload') openInvoiceOverlay(activeBatch.order_number);
          else el('requisition-preview-overlay')?.classList.remove('open');
          return;
        }
        const requisitionOverlay = event.target.closest('#requisition-preview-overlay');
        if (requisitionOverlay && event.target === requisitionOverlay) {
          const confirm = el('requisition-preview-confirm');
          confirm?.removeAttribute('data-main-action');
          if (confirm) {
            confirm.hidden = true;
            confirm.setAttribute('aria-hidden', 'true');
          }
          requisitionOverlay.classList.remove('open');
        }
        const batchOverlay = event.target.closest('#batch-detail-overlay');
        if (batchOverlay && event.target === batchOverlay) batchOverlay.classList.remove('open');
        const previewView = event.target.closest('[data-payment-preview-view]');
        if (previewView) {
          const preview = previewView.closest('.payment-print-preview');
          const sheet = previewView.dataset.paymentPreviewView === 'sheet';
          preview?.querySelectorAll('[data-payment-preview-view]').forEach(button => {
            const active = button === previewView;
            button.classList.toggle('active', active);
            button.setAttribute('aria-pressed', String(active));
          });
          if (preview) {
            preview.querySelector('.payment-preview-cases').hidden = sheet;
            preview.querySelector('.payment-print-scroll').hidden = !sheet;
          }
          return;
        }
        if (event.target.closest('#payment-preview-close, #payment-preview-done')) el('payment-preview-overlay')?.classList.remove('open');
        const approvePaymentButton = event.target.closest('#payment-review-approve');
        if (approvePaymentButton) {
          event.preventDefault();
          approvePaymentReview(approvePaymentButton);
          return;
        }
        const openPaymentCaseButton = event.target.closest('.payment-open-case');
        if (openPaymentCaseButton) {
          event.preventDefault();
          const farmerId = String(openPaymentCaseButton.dataset.farmerId || '').trim();
          if (!farmerId) {
            deps.showToast('This payment row is not linked to a case.', 'error');
            return;
          }
          if (window.PortalAppShell?.openCaseHistory) {
            window.PortalAppShell.openCaseHistory(farmerId);
          } else {
            window.location.assign('/portal/cases/' + encodeURIComponent(farmerId) + '/');
          }
          return;
        }
        const paymentOverlay = event.target.closest('#payment-preview-overlay');
        if (paymentOverlay && event.target === paymentOverlay) paymentOverlay.classList.remove('open');
      });
    }
    bindInvoiceUpload();
  }

  function init(initialDeps) {
    deps = initialDeps;
    document.addEventListener('click', event => {
      if (!event.target.closest('#batch-clear-selection')) return;
      if (!state().capabilities.has('portal.requisition.write') || state().generatingRequisition) return;
      if (!window.confirm('Clear the selected cases from this order?')) return;
      state().selectedRequisitions.clear();
      state().selectedRequisitionRevisions.clear();
      state().pendingRequisitionPayload = null;
      document.querySelectorAll('#req-list .farmer-card-checkbox').forEach(node => { node.checked = false; });
      updateBatchPanel();
    });
    document.addEventListener('change', event => {
      if (event.target.id === 'batch-req-date') persistSelection();
      if (event.target.id === 'requisition-sequence-partner') loadOrderSequence();
    });
    document.addEventListener('click', event => {
      const tab = event.target.closest('[data-requisition-partner]');
      if (!tab) return;
      const partner = String(tab.dataset.requisitionPartner || 'HB');
      if (!['HB', 'ECOCONSERVE'].includes(partner) || partner === state().requisitionPartner) return;
      if (state().selectedRequisitions.size) {
        state().selectedRequisitions.clear();
        state().selectedRequisitionRevisions.clear();
        state().pendingRequisitionPayload = null;
        persistSelection();
        deps.showToast('Selection cleared. Each order contains one fulfilment partner.', 'info');
      }
      state().requisitionPartner = partner;
      document.querySelectorAll('[data-requisition-partner]').forEach(button => {
        const active = button === tab;
        button.classList.toggle('active', active);
        button.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      updateBatchPanel();
      deps.loadQueue('requisition', 1);
    });
    const orderDate = new URLSearchParams(window.location.search).get('date');
    if (orderDate && el('batch-req-date')) { selectedDate = orderDate; el('batch-req-date').value = orderDate; updateBatchPanel(); }
    bindEvents();
    const reference = document.getElementById('portal-screen')?.dataset.orderReference;
    if (!reference) window.setTimeout(loadOrderSequence, 0);
  }

  window.PortalMiniAppRequisitions = {
    init,
    loadSequence: loadOrderSequence,
    restoreSelection,
    openBatchDetail,
    openInvoiceOverlay,
    openPaymentPreview,
    openFinalOrderHistory,
    openFinalPaymentHistory,
    regenerateOrderHistory,
    regeneratePaymentHistory,
    renderPrintablePayment,
    updateBatchPanel,
  };
})();
