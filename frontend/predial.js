const CAMPAIGN_ID = 'CMP-GGM-01';
    let complaintSeq = 1;

    function nowIstIso(offsetHours = 0) {
      const d = new Date(Date.now() + offsetHours * 3600 * 1000);
      const ist = new Date(d.getTime() + 5.5 * 3600 * 1000);
      const pad = (n) => String(n).padStart(2, '0');
      // Keep inside 09:00-19:50 IST if default call_time
      return `${ist.getUTCFullYear()}-${pad(ist.getUTCMonth() + 1)}-${pad(ist.getUTCDate())}T${pad(ist.getUTCHours())}:${pad(ist.getUTCMinutes())}:00+05:30`;
    }

    function initDefaults() {
      // Default to yesterday IST so 11:00 / 19:56 demo timestamps are never >5m in the future
      const yestIst = nowIstIso(-24).slice(0, 10);
      document.getElementById('callTimeInput').value = `${yestIst}T11:00:00+05:30`;
      document.getElementById('enquiryAtInput').value = `${yestIst}T09:00:00+05:30`;
    }

    function makePill(dec, ruleCode) {
      const span = document.createElement('span');
      span.className = dec === 'ALLOW' ? 'pill green' : (dec === 'ROUTE_TO_WHATSAPP' ? 'pill amber' : 'pill red');
      span.textContent = ruleCode || '';
      return span;
    }

    let callbackReceiptManuallyEdited = false;
    const cbReceiptEl = document.getElementById('callbackReceiptInput');
    if (cbReceiptEl) {
      cbReceiptEl.addEventListener('input', () => {
        callbackReceiptManuallyEdited = true;
      });
    }

    function renderDecisions(rows, title = 'Live Decisions', opts = {}) {
      document.getElementById('tableTitle').textContent = title;
      const exportCsvBtn = document.getElementById('exportCsvBtn');
      const exportJsonBtn = document.getElementById('exportJsonBtn');
      const hasRows = Array.isArray(rows) && rows.length > 0;
      if (exportCsvBtn) exportCsvBtn.disabled = !hasRows;
      if (exportJsonBtn) exportJsonBtn.disabled = !hasRows;
      let a = 0, w = 0, b = 0;
      rows.forEach((r) => {
        if (r.decision === 'ALLOW') a++;
        else if (r.decision === 'ROUTE_TO_WHATSAPP') w++;
        else b++;
      });
      document.getElementById('countAllow').textContent = String(a);
      document.getElementById('countWa').textContent = String(w);
      document.getElementById('countBlock').textContent = String(b);

      const tbody = document.getElementById('decisionsBody');
      tbody.replaceChildren();
      if (!rows.length) {
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 4;
        td.className = 'mono';
        td.style.color = 'var(--muted)';
        td.textContent = 'No evaluations yet.';
        tr.appendChild(td);
        tbody.appendChild(tr);
        return;
      }
      rows.forEach((r) => {
        const tr = document.createElement('tr');
        const tdPhone = document.createElement('td');
        tdPhone.className = 'mono';
        tdPhone.textContent = r.phone_masked || '***';

        const tdRule = document.createElement('td');
        tdRule.appendChild(makePill(r.decision, r.rule_code));
        if (r.decision === 'ALLOW' && r.dpdp_notice_required) {
          tdRule.appendChild(document.createTextNode(' '));
          const dpdp = document.createElement('span');
          dpdp.className = 'pill';
          dpdp.textContent = 'DPDP Notice';
          tdRule.appendChild(dpdp);
        }

        const tdReason = document.createElement('td');
        tdReason.textContent = r.reason || '';

        const tdRcpt = document.createElement('td');
        tdRcpt.className = 'mono';
        tdRcpt.textContent = r.receipt_id || '';

        tr.append(tdPhone, tdRule, tdReason, tdRcpt);
        tbody.appendChild(tr);
      });

      const firstAllow = rows.find((r) => r.decision === 'ALLOW' && !r.dry_run);
      if (firstAllow && !opts.preserveReceiptInput && !callbackReceiptManuallyEdited && cbReceiptEl && !cbReceiptEl.value.trim()) {
        cbReceiptEl.value = firstAllow.receipt_id;
      }
    }

    async function refreshLive(opts = {}) {
      const resp = await fetch(`/api/v1/campaigns/${CAMPAIGN_ID}`);
      if (!resp.ok) return;
      const data = await resp.json();
      const c = data.campaign;
      document.getElementById('entityLabel').textContent = `Entity: ${c.entity_name} (${c.entity_id})`;
      const cbPill = document.getElementById('cbPill');
      const cnt = c.rolling_10d_unique_complaints || 0;
      const cmpStatusEl = document.getElementById('complaintStatus');
      if (c.cb_status === 'PAUSED') {
        cbPill.className = 'pill red';
        cbPill.textContent = `PAUSED · ${cnt}/3`;
        document.getElementById('resumeBtn').classList.remove('hidden');
        if (cmpStatusEl) {
          cmpStatusEl.textContent = `${cnt} unique complaints in 10 days — campaign paused`;
        }
      } else {
        cbPill.className = 'pill green';
        cbPill.textContent = `GREEN · ${cnt}/3`;
        document.getElementById('resumeBtn').classList.add('hidden');
        if (cmpStatusEl) {
          cmpStatusEl.textContent = cnt === 0
            ? '0 active complaints — breaker ready'
            : `${cnt} unique complaints in 10 days — active`;
        }
      }
      renderDecisions(data.decisions || [], 'Live Decisions', opts);
    }

    document.getElementById('tabSingleBtn').addEventListener('click', () => {
      document.getElementById('tabSingleBtn').classList.add('active');
      document.getElementById('tabCsvBtn').classList.remove('active');
      document.getElementById('panelSingle').classList.remove('hidden');
      document.getElementById('panelCsv').classList.add('hidden');
      renderDecisions([], 'Live Decisions');
      refreshLive();
    });

    let lastDryRunResults = null;
    document.getElementById('tabCsvBtn').addEventListener('click', () => {
      document.getElementById('tabCsvBtn').classList.add('active');
      document.getElementById('tabSingleBtn').classList.remove('active');
      document.getElementById('panelCsv').classList.remove('hidden');
      document.getElementById('panelSingle').classList.add('hidden');
      if (lastDryRunResults) {
        renderDecisions(lastDryRunResults, 'CSV Dry-Run Preview (Not Saved)');
      } else {
        renderDecisions([], 'CSV Dry-Run Preview (Load or Paste CSV)');
      }
    });

    document.getElementById('evaluateBtn').addEventListener('click', async () => {
      const st = document.getElementById('singleStatus');
      const phone = document.getElementById('phoneInput').value.trim();
      if (!phone) {
        st.className = 'status-msg err';
        st.textContent = 'Enter a phone number.';
        return;
      }
      st.className = 'status-msg';
      st.textContent = 'Evaluating...';
      const resp = await fetch('/api/v1/gate/evaluate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          campaign_id: CAMPAIGN_ID,
          caller_series: document.getElementById('callerSeriesSelect').value,
          call_type: document.getElementById('callTypeSelect').value,
          phone,
          consent_type: document.getElementById('consentTypeSelect').value,
          proof_ref: document.getElementById('proofRefInput').value.trim() || null,
          enquiry_at: document.getElementById('enquiryAtInput').value.trim() || null,
          call_time: document.getElementById('callTimeInput').value.trim() || null,
        }),
      });
      const data = await resp.json();
      st.textContent = `${data.decision} (${data.rule_code}) — ${data.receipt_id || data.detail}`;
      if (data.decision === 'ALLOW' && data.receipt_id && cbReceiptEl) {
        cbReceiptEl.value = data.receipt_id;
        callbackReceiptManuallyEdited = false;
      }
      await refreshLive({ preserveReceiptInput: true });
    });

    document.getElementById('loadMessyCsvBtn').addEventListener('click', () => {
      const yest = nowIstIso(-24).slice(0, 10);
      const oldDay = new Date(Date.now() - 9 * 86400 * 1000).toISOString().slice(0, 10);
      document.getElementById('csvInput').value = [
        'phone,call_time,consent_type,proof_ref,enquiry_at',
        `9876543210,${yest}T11:30:00,ENQUIRY_7D,99acres-1,${yest}T09:00:00`,
        `9.19877E+11,${yest}T11:30:00,ENQUIRY_7D,99acres-2,${yest}T09:00:00`,
        `+971501234567,${yest}T11:30:00,ENQUIRY_7D,,${yest}T09:00:00`,
        `9822223333,${yest}T19:56:00,ENQUIRY_7D,magicbricks-1,${yest}T09:00:00`,
        `9833334444,${yest}T11:30:00,ENQUIRY_7D,portal-old,${oldDay}T09:00:00`,
      ].join('\n');
    });

    document.getElementById('runCsvBtn').addEventListener('click', async () => {
      const csvText = document.getElementById('csvInput').value;
      const st = document.getElementById('csvStatus');
      if (!csvText.trim()) {
        st.className = 'status-msg err';
        st.textContent = 'Load or paste a CSV first.';
        return;
      }
      st.className = 'status-msg';
      st.textContent = 'Running dry-run...';
      const resp = await fetch('/api/v1/gate/csv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ csv_text: csvText, campaign_id: CAMPAIGN_ID }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        st.className = 'status-msg err';
        st.textContent = data.detail || data.message || `Invalid CSV (HTTP ${resp.status}).`;
        return;
      }
      lastDryRunResults = data.results || [];
      st.textContent = `Dry-run complete (${lastDryRunResults.length} rows; DB unchanged).`;
      renderDecisions(lastDryRunResults, 'CSV Dry-Run Preview (Not Saved)');
    });

    async function sendCallback(status) {
      const rcpt = document.getElementById('callbackReceiptInput').value.trim();
      const st = document.getElementById('cbStatus');
      if (!rcpt) {
        st.className = 'status-msg err';
        st.textContent = 'Evaluate an ALLOW lead first to get a receipt_id.';
        return;
      }
      const resp = await fetch('/api/v1/dial/callback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ receipt_id: rcpt, status }),
      });
      const data = await resp.json();
      st.className = resp.ok ? 'status-msg' : 'status-msg err';
      st.textContent = resp.ok ? `${data.receipt_id} -> ${data.dial_state}` : (data.detail || 'Error');
      await refreshLive({ preserveReceiptInput: true });
    }
    document.getElementById('cbPlacedBtn').addEventListener('click', () => sendCallback('PLACED'));
    document.getElementById('cbFailedBtn').addEventListener('click', () => sendCallback('FAILED'));

    document.getElementById('logOptOutBtn').addEventListener('click', async () => {
      const phone = document.getElementById('optOutPhoneInput').value.trim();
      const st = document.getElementById('optOutStatus');
      const resp = await fetch('/api/v1/opt-out', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ phone }),
      });
      const data = await resp.json();
      st.className = resp.ok ? 'status-msg' : 'status-msg err';
      st.textContent = resp.ok ? `Suppressed (HMAC ${data.phone_hmac.slice(0, 12)}…, PII deleted)` : (data.detail || 'Error');
    });

    document.getElementById('logComplaintBtn').addEventListener('click', async () => {
      const input = document.getElementById('complaintPhoneInput');
      const phone = input.value.trim();
      const st = document.getElementById('complaintStatus');
      const resp = await fetch('/api/v1/complaints', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ campaign_id: CAMPAIGN_ID, phone, operator_ai_flag: true }),
      });
      const data = await resp.json();
      st.className = resp.ok ? 'status-msg' : 'status-msg err';
      st.textContent = resp.ok ? `${data.unique_10d_complaints} unique complaints in 10 days — ${data.cb_tripped ? 'breaker tripped' : 'active'}` : (data.detail || 'Error');
      complaintSeq++;
      input.value = `+9198111100${String(complaintSeq).padStart(2, '0')}`;
      await refreshLive();
    });

    document.getElementById('resumeBtn').addEventListener('click', async () => {
      await fetch(`/api/v1/campaigns/${CAMPAIGN_ID}/resume`, { method: 'POST' });
      await refreshLive();
    });

    document.getElementById('resetDemoBtn').addEventListener('click', async () => {
      await fetch('/api/v1/demo/reset', { method: 'POST' });
      complaintSeq = 1;
      lastDryRunResults = null;
      callbackReceiptManuallyEdited = false;
      initDefaults();
      document.getElementById('phoneInput').value = '+919876543210';
      document.getElementById('proofRefInput').value = '99acres-lead-101';
      document.getElementById('complaintPhoneInput').value = '+919811110001';
      document.getElementById('callbackReceiptInput').value = '';
      document.getElementById('singleStatus').textContent = '';
      document.getElementById('csvStatus').textContent = '';
      document.getElementById('cbStatus').textContent = '';
      document.getElementById('optOutStatus').textContent = '';
      document.getElementById('complaintStatus').textContent = '';
      await refreshLive();
    });

    function triggerDownload(url, filename) {
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      const exSt = document.getElementById('exportStatus');
      if (exSt) {
        exSt.textContent = `Downloaded ${filename}`;
        setTimeout(() => {
          if (exSt.textContent === `Downloaded ${filename}`) exSt.textContent = '';
        }, 3000);
      }
    }
    document.getElementById('exportCsvBtn').addEventListener('click', () => {
      triggerDownload(`/api/v1/campaigns/${CAMPAIGN_ID}/export?format=csv`, `${CAMPAIGN_ID}_decisions.csv`);
    });
    document.getElementById('exportJsonBtn').addEventListener('click', () => {
      triggerDownload(`/api/v1/campaigns/${CAMPAIGN_ID}/export?format=json`, `${CAMPAIGN_ID}_dispute.json`);
    });

    initDefaults();
    refreshLive();
