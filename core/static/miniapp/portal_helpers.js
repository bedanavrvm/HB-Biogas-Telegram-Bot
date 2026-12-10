(function () {
  'use strict';

  const utils = window.MiniAppUtils || {};
  const escapeHtml = utils.escapeHtml || function (value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, function (character) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[character];
    });
  };

  function fmt(value) {
    return value || '-';
  }

  // Keep the customer location hierarchy in one place. Branch is an
  // operational access/routing value, not part of the customer's physical
  // location, so it must not be appended to this compact card line.
  function locationText(farmer) {
    if (farmer && String(farmer.location_label || '').trim()) return String(farmer.location_label).trim();
    const seen = new Set();
    const parts = [
      farmer && farmer.county,
      farmer && farmer.sub_county,
      farmer && farmer.village,
    ].map(value => String(value || '').trim()).filter(value => {
      const normalized = value.toLocaleLowerCase();
      if (!value || seen.has(normalized)) return false;
      seen.add(normalized);
      return true;
    });
    return parts.join(' | ') || '-';
  }

  function fmtDate(value) {
    if (utils.formatDate) return utils.formatDate(value);
    if (!value) return '-';
    let date;
    if (/^\d{4}-\d{2}-\d{2}$/.test(String(value))) {
      const parts = String(value).split('-').map(Number);
      date = new Date(parts[0], parts[1] - 1, parts[2]);
    } else {
      date = new Date(value);
    }
    if (Number.isNaN(date.getTime())) return String(value);
    const day = String(date.getDate()).padStart(2, '0');
    const month = String(date.getMonth() + 1).padStart(2, '0');
    const year = String(date.getFullYear());
    return `${day}/${month}/${year}`;
  }

  function phoneLink(value) {
    if (window.MiniAppUtils?.phoneLink) return window.MiniAppUtils.phoneLink(value);
    const text = String(value || '').trim();
    const digits = text.replace(/[^0-9+]/g, '');
    return /\d{7,}/.test(digits)
      ? `<a class="portal-phone-link" href="tel:${escapeHtml(digits)}" aria-label="Call ${escapeHtml(text)}">${escapeHtml(text)}</a>`
      : escapeHtml(text || 'Phone not provided');
  }

  function fmtDateTime(value) {
    if (utils.formatDateTime) return utils.formatDateTime(value);
    return fmtDate(value);
  }

  function stageBadge(farmer) {
    const stage = farmer.pipeline_stage || 1;
    const labels = ['-', 'Awaiting JBL', 'JBL Visited', 'Credit Set', 'Ordered', '', '', 'Invoiced'];
    const styles = ['', 'badge-grey', 'badge-blue', 'badge-orange', 'badge-green', '', '', 'badge-green'];
    return `<span class="badge ${styles[stage] || ''}">${escapeHtml(labels[stage] || 'Stage ' + stage)}</span>`;
  }

  function creditBadge(farmer) {
    const decision = farmer.credit_decision_label || farmer.credit_decision;
    if (!decision) return '';
    const map = { Approved: 'badge-green', Rejected: 'badge-red', Deferred: 'badge-orange', Pending: 'badge-grey', 'Exemption Approved': 'badge-green' };
    return `<span class="badge ${map[decision] || 'badge-grey'}">${escapeHtml(decision)}</span>`;
  }

  function finalDecisionBadge(farmer) {
    if (!farmer.final_decision) return '';
    const map = { Approved: 'badge-green', Rejected: 'badge-red', Deferred: 'badge-orange', 'Under Review': 'badge-blue' };
    return `<span class="badge ${map[farmer.final_decision] || 'badge-grey'}">Final: ${escapeHtml(farmer.final_decision)}</span>`;
  }

  function jblBadge(farmer) {
    if (!farmer.jbl_visit_status) return '';
    const status = String(farmer.jbl_visit_status);
    const cls = status.startsWith('Approved') ? 'badge-green'
      : status === 'Visited, Awaiting Credit Analysis' ? 'badge-blue'
      : status.includes('Reject') || status.includes('Cancel') ? 'badge-red'
      : 'badge-orange';
    return `<span class="badge ${cls}">${escapeHtml(status)}</span>`;
  }

  function summaryGrid(items) {
    return items.map(function (item) {
      return `
      <div class="batch-summary-item">
        <strong>${escapeHtml(item.value)}</strong>
        <span>${escapeHtml(item.label)}</span>
      </div>
    `;
    }).join('');
  }

  function renderWarnings(container, warnings) {
    if (!container) return;
    if (!warnings || !warnings.length) {
      container.innerHTML = '';
      return;
    }
    container.innerHTML = `<div class="batch-warning-list">${warnings.map(function (warning) {
      return `<div class="batch-warning">${escapeHtml(warning.message || warning)}</div>`;
    }).join('')}</div>`;
  }

  function batchClientRows(farmers, blockedById, historyLinks) {
    const blocked = blockedById || {};
    if (!farmers.length) return '<div class="empty-state"><div class="es-title">No clients</div></div>';
    return farmers.map(function (farmer) {
      const missing = blocked[farmer.id] || [];
      const invoice = farmer.invoice_number ? `Invoice ${escapeHtml(farmer.invoice_number)}` : 'No invoice';
      if (historyLinks) {
        const hasAmount = farmer.invoice_amount !== null && farmer.invoice_amount !== undefined && farmer.invoice_amount !== '';
        const invoiceLabel = farmer.invoice_number ? (hasAmount ? 'KES ' + utils.formatMoney(farmer.invoice_amount) : 'Invoice ' + farmer.invoice_number) : 'No invoice';
        return `<article class="batch-client-row order-client-card">
          <div class="order-client-heading"><div class="name"><a href="/portal/cases/${encodeURIComponent(farmer.id)}/?from=batches&amp;order=${encodeURIComponent(historyLinks)}">${escapeHtml(farmer.customer_name || 'Unnamed client')}</a></div><span class="order-client-invoice" title="${invoice}"><i data-lucide="receipt-text" aria-hidden="true"></i>${escapeHtml(invoiceLabel)}</span></div>
          <div class="order-client-identifiers"><span><i data-lucide="badge" aria-hidden="true"></i><span class="sr-only">ID </span>${escapeHtml(farmer.national_id || 'Not recorded')}</span><span><i data-lucide="phone" aria-hidden="true"></i>${phoneLink(farmer.primary_phone)}</span></div>
          <div class="order-client-location"><i data-lucide="map-pin" aria-hidden="true"></i><span>${escapeHtml(locationText(farmer))}</span></div>
        </article>`;
      }
      return `
        <div class="batch-client-row">
          <div class="name">${historyLinks ? `<a href="/portal/cases/${encodeURIComponent(farmer.id)}/?from=batches&amp;order=${encodeURIComponent(historyLinks)}">${escapeHtml(farmer.customer_name || 'Unnamed client')}</a>` : escapeHtml(farmer.customer_name || 'Unnamed client')}</div>
          <div class="meta">ID ${escapeHtml(farmer.national_id || '-')} | ${phoneLink(farmer.primary_phone)} | ${escapeHtml(locationText(farmer))}</div>
          <div class="meta">${escapeHtml(invoice)}${farmer.invoice_amount ? ' | KES ' + escapeHtml(utils.formatMoney(farmer.invoice_amount)) : ''}</div>
          ${missing.length ? `<div class="batch-warning" style="margin-top:8px;">Missing: ${missing.map(escapeHtml).join(', ')}</div>` : ''}
        </div>
      `;
    }).join('');
  }

  function invoiceResultsSummary(result) {
    const matchedCount = result.matched_count || 0;
    const totalParsed = result.total_parsed || 0;
    const candidateCount = result.candidate_count ?? 'unknown';
    return result.ok
      ? `Matched ${matchedCount} of ${totalParsed} parsed invoice(s). Candidates in selected batch: ${candidateCount}.`
      : `${result.error || 'Invoice upload needs review.'} Parsed: ${totalParsed}. Matched: ${matchedCount}. Candidates in selected batch: ${candidateCount}.`;
  }

  function invoiceResultRows(result) {
    return (result.results || []).map(function (row) {
      // The governed invoice API exposes canonical lowercase states
      // ("matched", "unmatched", etc.). Older upload responses used title
      // case. Accept both so a successful match is never rendered as a red
      // missing-data result merely because of presentation casing.
      const matched = String(row.status || '').trim().toLowerCase() === 'matched';
      const customerName = escapeHtml(row.customer_name || '-');
      const invoiceNo = escapeHtml(row.invoice_no || '-');
      const status = escapeHtml(row.status || 'Unmatched');
      const reason = row.reason ? `<div style="font-size:11px; color:#7f1d1d; margin-top:2px;">${escapeHtml(row.reason)}</div>` : '';
      const parsed = !matched ? `
          <div style="font-size:11px; color:#475569; margin-top:4px; line-height:1.45;">
            Parsed ID: <strong>${escapeHtml(row.parsed_national_id ?? row.customer_id ?? '-')}</strong> |
            Phone: <strong data-miniapp-phone>${escapeHtml(row.parsed_phone ?? row.customer_phone ?? '-')}</strong> |
            Selected order: <strong>${escapeHtml(row.selected_order_number ?? row.matched_order_number ?? result.order_number ?? '-')}</strong><br>
            Batch candidates: ${escapeHtml(row.batch_candidate_count ?? '-')} |
            ID matches: ${escapeHtml(row.batch_id_match_count ?? '-')} |
            Phone matches: ${escapeHtml(row.batch_phone_match_count ?? '-')} |
            Name matches: ${escapeHtml(row.batch_name_match_count ?? '-')}
          </div>` : '';
      const outside = (row.outside_batch_matches || []).length ? `
          <div style="font-size:11px; color:#7c2d12; margin-top:4px; line-height:1.45;">
            Possible match outside selected order:<br>
            ${(row.outside_batch_matches || []).map(function (match) {
              return `${escapeHtml(match.customer_name || '-')} | ID ${escapeHtml(match.national_id || '-')} - <span data-miniapp-phone>${escapeHtml(match.primary_phone || '-')}</span> | Order ${escapeHtml(match.order_number || '-')} | Status ${escapeHtml(match.status || '-')}`;
            }).join('<br>')}
          </div>` : '';
      return `
        <div style="font-size:13px; padding:6px 8px; background:${matched ? '#f0fdf4' : '#fef2f2'}; border-radius:6px; border:1px solid ${matched ? '#bbf7d0' : '#fecaca'};">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <span style="font-weight:600; color:#1e293b;">${customerName}</span>
            <div style="display:flex; align-items:center; gap:6px;">
              <span style="font-size:11px; font-family:monospace; color:#64748b;">${invoiceNo}</span>
              <span class="badge ${matched ? 'badge-green' : 'badge-red'}" style="font-size:10px; padding:2px 6px;">${status}</span>
            </div>
          </div>
          ${reason}
          ${parsed}
          ${outside}
        </div>`;
    }).join('');
  }

  function invoiceFileSizeLabel(bytes) {
    if (!bytes && bytes !== 0) return 'unknown size';
    if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
    return `${(bytes / 1024).toFixed(1)} KB`;
  }

  function validateInvoiceFile(file, maxBytes, maxMb) {
    if (!file) return 'Select a PDF file first.';
    if (!String(file.name || '').toLowerCase().endsWith('.pdf')) return 'Only PDF files are supported.';
    if (file.size > maxBytes) {
      return `This PDF is ${invoiceFileSizeLabel(file.size)}. Maximum supported size is ${maxMb} MB.`;
    }
    return '';
  }

  function bindHoldToCopy(root, cellSelector) {
    if (!root || root.dataset.holdCopyBound === 'true') return;
    root.dataset.holdCopyBound = 'true';
    let timer = null, start = null, ready = null;
    const clear = () => { clearTimeout(timer); timer = null; start = null; ready = null; };
    root.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0 || event.target.closest('a, button, input, textarea, select, [contenteditable="true"]')) return;
      const cell = event.target.closest(cellSelector);
      if (!cell || !root.contains(cell)) return;
      clear();
      start = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, cell };
      timer = setTimeout(() => { ready = start?.cell || null; utils.haptic?.('light'); }, 500);
    });
    root.addEventListener('pointermove', event => {
      if (!start || event.pointerId !== start.pointerId) return;
      if (Math.abs(event.clientX - start.x) > 8 || Math.abs(event.clientY - start.y) > 8) clear();
    });
    root.addEventListener('pointerup', event => {
      if (!start || event.pointerId !== start.pointerId) return;
      const cell = ready; clear();
      if (!cell) return;
      const value = String(cell.innerText || '').trim();
      if (!value || value === '—') return;
      event.preventDefault();
      if (!navigator.clipboard?.writeText) {
        window.PortalAppShell?.showToast?.('Copy is unavailable on this device.', 'error');
        return;
      }
      try {
        navigator.clipboard.writeText(value).then(
          () => window.PortalAppShell?.showToast?.(`${value} copied`, 'success'),
          () => window.PortalAppShell?.showToast?.('Copy is unavailable on this device.', 'error'),
        );
      } catch (_) {
        window.PortalAppShell?.showToast?.('Copy is unavailable on this device.', 'error');
      }
    });
    root.addEventListener('pointercancel', clear);
    root.addEventListener('scroll', clear, true);
  }

  window.PortalMiniAppHelpers = {
    phoneLink,
    creditBadge,
    batchClientRows,
    bindHoldToCopy,
    finalDecisionBadge,
    fmt,
    fmtDate,
    fmtDateTime,
    invoiceResultRows,
    invoiceResultsSummary,
    invoiceFileSizeLabel,
    jblBadge,
    locationText,
    renderWarnings,
    stageBadge,
    summaryGrid,
    validateInvoiceFile,
  };
  // A contact link is an action of its own, not a click on the containing case.
  document.addEventListener('click', event => {
    if (event.target.closest('a[href^="tel:"]')) event.stopPropagation();
  }, true);
})();
