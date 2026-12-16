(function () {
  'use strict';

  const SESSION_KEY = 'huvo_sim_session_id';
  let sessionId = sessionStorage.getItem(SESSION_KEY) || '';
  let sending = false;
  let resetArmed = false;
  let resetTimer = null;
  let activeDialogContext = null;

  const threadEl = document.getElementById('simChatThread');
  const formEl = document.getElementById('simChatForm');
  const inputEl = document.getElementById('simChatInput');
  const sendBtn = document.getElementById('simChatSendBtn');
  const resetBtn = document.getElementById('simResetBtn');
  const statusEl = document.getElementById('simContactStatus');
  const listDialog = document.getElementById('simListDialog');
  const listTitleEl = document.getElementById('simListTitle');
  const listBodyEl = document.getElementById('simListBody');
  const listCloseBtn = document.getElementById('simListCloseBtn');

  function syncEngineLink() {
    const engineLink = document.querySelector('.sim-notice-links a[href*="huvoai.vercel.app"]');
    if (!engineLink) return;
    const base = 'https://huvoai.vercel.app/';
    engineLink.href = sessionId ? `${base}?session_id=${encodeURIComponent(sessionId)}` : base;
  }

  function setSessionId(nextId) {
    sessionId = nextId;
    sessionStorage.setItem(SESSION_KEY, sessionId);
    syncEngineLink();
  }

  syncEngineLink();

  function getHeaders() {
    const h = { 'Content-Type': 'application/json' };
    if (sessionId) h['X-Session-ID'] = sessionId;
    return h;
  }

  function formatTime(tsSeconds) {
    const d = tsSeconds ? new Date(tsSeconds * 1000) : new Date();
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  }

  function createSvgIcon(kind) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('aria-hidden', 'true');
    if (kind === 'clock') {
      svg.setAttribute('viewBox', '0 0 16 16');
      svg.setAttribute('width', '14');
      svg.setAttribute('height', '14');
      svg.setAttribute('class', 'tick-icon');
      svg.setAttribute('aria-label', 'Sending');
      const p = document.createElementNS(ns, 'path');
      p.setAttribute('fill', 'currentColor');
      p.setAttribute('d', 'M8 1.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zm0 11.7a5.2 5.2 0 1 1 0-10.4 5.2 5.2 0 0 1 0 10.4zm.65-8.45h-1.3v3.9l3.25 1.95.65-1.06-2.6-1.54V4.75z');
      svg.appendChild(p);
    } else if (kind === 'double-check') {
      svg.setAttribute('viewBox', '0 0 16 11');
      svg.setAttribute('width', '16');
      svg.setAttribute('height', '11');
      svg.setAttribute('class', 'tick-icon');
      svg.setAttribute('aria-label', 'Delivered');
      const p = document.createElementNS(ns, 'path');
      p.setAttribute('fill', 'currentColor');
      p.setAttribute('d', 'M11.071.653a.457.457 0 0 0-.304-.102.493.493 0 0 0-.381.178l-6.19 7.636-2.405-2.272a.463.463 0 0 0-.336-.146.47.47 0 0 0-.343.146l-.311.31a.445.445 0 0 0-.14.337c0 .136.047.25.14.343l2.996 2.996a.724.724 0 0 0 .501.203.697.697 0 0 0 .546-.266l6.672-8.417a.497.497 0 0 0 .108-.299.441.441 0 0 0-.19-.374l-.363-.273zm3.562 0a.457.457 0 0 0-.304-.102.493.493 0 0 0-.381.178l-6.19 7.636-1.2-1.134-.635.785 1.564 1.564a.724.724 0 0 0 .501.203.697.697 0 0 0 .546-.266l6.672-8.417a.497.497 0 0 0 .108-.299.441.441 0 0 0-.19-.374l-.363-.273z');
      svg.appendChild(p);
    } else if (kind === 'list') {
      svg.setAttribute('viewBox', '0 0 16 16');
      svg.setAttribute('width', '16');
      svg.setAttribute('height', '16');
      const p = document.createElementNS(ns, 'path');
      p.setAttribute('fill', 'currentColor');
      p.setAttribute('d', 'M2.5 4a.75.75 0 0 1 .75-.75h9.5a.75.75 0 0 1 0 1.5h-9.5A.75.75 0 0 1 2.5 4zm0 4a.75.75 0 0 1 .75-.75h9.5a.75.75 0 0 1 0 1.5h-9.5A.75.75 0 0 1 2.5 8zm0 4a.75.75 0 0 1 .75-.75h9.5a.75.75 0 0 1 0 1.5h-9.5A.75.75 0 0 1 2.5 12z');
      svg.appendChild(p);
    }
    return svg;
  }

  function scrollThreadToBottom() {
    const reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    requestAnimationFrame(() => {
      threadEl.scrollTo({
        top: threadEl.scrollHeight,
        behavior: reduced ? 'auto' : 'smooth',
      });
    });
  }

  function updateSendButtonState() {
    if (!sendBtn || !inputEl) return;
    sendBtn.disabled = sending || inputEl.value.trim().length === 0;
  }

  function setSendingState(flag, statusText) {
    sending = flag;
    if (resetBtn) resetBtn.disabled = flag;
    if (statusEl) statusEl.textContent = statusText || (flag ? 'Sending...' : 'Business Account');
    document.querySelectorAll('.reply-btn:not([data-superseded="true"]), .list-trigger-btn:not([data-superseded="true"])').forEach((btn) => {
      btn.disabled = flag;
    });
    updateSendButtonState();
  }

  function supersedeAllInteractiveCards() {
    document.querySelectorAll('.reply-btn, .list-trigger-btn').forEach((btn) => {
      btn.disabled = true;
      btn.setAttribute('aria-disabled', 'true');
      btn.setAttribute('data-superseded', 'true');
    });
  }

  function supersedeCard(cardEl) {
    if (!cardEl) return;
    cardEl.querySelectorAll('button').forEach((btn) => {
      btn.disabled = true;
      btn.setAttribute('aria-disabled', 'true');
      btn.setAttribute('data-superseded', 'true');
    });
  }

  function restoreCardIfNotGloballySuperseded(cardEl) {
    if (!cardEl) return;
    cardEl.querySelectorAll('button').forEach((btn) => {
      btn.disabled = false;
      btn.removeAttribute('aria-disabled');
      btn.removeAttribute('data-superseded');
    });
  }

  function appendUserBubble(displayText) {
    const group = document.createElement('div');
    group.className = 'msg-group is-user';

    const bubble = document.createElement('div');
    bubble.className = 'msg msg-user';

    const body = document.createElement('div');
    body.textContent = displayText;
    bubble.appendChild(body);

    const footer = document.createElement('div');
    footer.className = 'msg-footer';

    const timeSpan = document.createElement('span');
    timeSpan.textContent = formatTime();
    footer.appendChild(timeSpan);

    const receiptSlot = document.createElement('span');
    receiptSlot.appendChild(createSvgIcon('clock'));
    footer.appendChild(receiptSlot);

    bubble.appendChild(footer);
    group.appendChild(bubble);
    threadEl.appendChild(group);
    scrollThreadToBottom();

    return { group, footer, receiptSlot };
  }

  function appendBotMessage(msg, outcome) {
    const group = document.createElement('div');
    group.className = 'msg-group';

    const bubble = document.createElement('div');
    bubble.className = 'msg msg-bot';
    if (outcome === 'STATUTORY_BLOCKED' || outcome === 'LOCKED' || outcome === 'REJECTED') {
      bubble.classList.add('is-blocked');
    } else if (outcome === 'CONFIRMED') {
      bubble.classList.add('is-confirmed');
    } else if (outcome === 'INVALID_CODE' || outcome === 'STAGED') {
      bubble.classList.add('is-warn');
    }

    if (msg.type === 'interactive' && msg.interactive) {
      const inter = msg.interactive;
      if (inter.header && inter.header.text) {
        const headerDiv = document.createElement('div');
        headerDiv.className = 'msg-header';
        headerDiv.textContent = inter.header.text;
        bubble.appendChild(headerDiv);
      }

      const bodyDiv = document.createElement('div');
      bodyDiv.textContent = (inter.body && inter.body.text) ? inter.body.text : '';
      bubble.appendChild(bodyDiv);

      if (inter.footer && inter.footer.text) {
        const noteDiv = document.createElement('div');
        noteDiv.className = 'msg-footer-note';
        noteDiv.textContent = inter.footer.text;
        bubble.appendChild(noteDiv);
      }
    } else {
      const bodyDiv = document.createElement('div');
      bodyDiv.textContent = (msg.text && msg.text.body) ? msg.text.body : '';
      bubble.appendChild(bodyDiv);
    }

    const footer = document.createElement('div');
    footer.className = 'msg-footer';
    const timeSpan = document.createElement('span');
    timeSpan.textContent = formatTime();
    footer.appendChild(timeSpan);
    bubble.appendChild(footer);
    group.appendChild(bubble);

    if (msg.type === 'interactive' && msg.interactive) {
      const inter = msg.interactive;
      const action = inter.action || {};

      if (inter.type === 'button' && Array.isArray(action.buttons) && action.buttons.length > 0) {
        const stack = document.createElement('div');
        stack.className = 'reply-buttons';
        action.buttons.slice(0, 3).forEach((btnDef) => {
          const reply = btnDef && btnDef.reply ? btnDef.reply : null;
          if (!reply || !reply.id || !reply.title) return;
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'reply-btn';
          btn.textContent = reply.title;
          btn.addEventListener('click', () => {
            supersedeCard(stack);
            if (reply.id === '__welcome_hi__') {
              dispatchPayload({ type: 'text', message: 'hi' }, 'hi', stack);
              return;
            }
            dispatchPayload(
              {
                type: 'interactive',
                interaction_type: 'button_reply',
                id: reply.id,
                title: reply.title,
              },
              reply.title,
              stack
            );
          });
          stack.appendChild(btn);
        });
        group.appendChild(stack);
      } else if (inter.type === 'list' && Array.isArray(action.sections) && action.sections.length > 0) {
        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.className = 'list-trigger-btn';
        trigger.setAttribute('aria-haspopup', 'dialog');
        trigger.appendChild(createSvgIcon('list'));
        const label = document.createElement('span');
        label.textContent = action.button || 'View options';
        trigger.appendChild(label);
        trigger.addEventListener('click', () => {
          openListDialog(inter, trigger);
        });
        group.appendChild(trigger);
      }
    }

    threadEl.appendChild(group);
    scrollThreadToBottom();
  }

  function openListDialog(inter, triggerBtn) {
    if (!listDialog || !listBodyEl || !listTitleEl) return;
    const action = inter.action || {};
    listTitleEl.textContent = action.button || 'Options';
    listBodyEl.innerHTML = '';

    activeDialogContext = { triggerBtn };

    const sections = Array.isArray(action.sections) ? action.sections : [];
    let rowCount = 0;
    sections.forEach((sec) => {
      if (sec.title) {
        const secTitle = document.createElement('div');
        secTitle.className = 'list-section-title';
        secTitle.textContent = sec.title;
        listBodyEl.appendChild(secTitle);
      }
      const rows = Array.isArray(sec.rows) ? sec.rows : [];
      rows.forEach((row) => {
        if (rowCount >= 10 || !row || !row.id || !row.title) return;
        rowCount += 1;
        const optBtn = document.createElement('button');
        optBtn.type = 'button';
        optBtn.className = 'list-option-btn';

        const textWrap = document.createElement('div');
        textWrap.className = 'list-option-text';
        const titleEl = document.createElement('div');
        titleEl.className = 'list-option-title';
        titleEl.textContent = row.title;
        textWrap.appendChild(titleEl);

        if (row.description) {
          const descEl = document.createElement('div');
          descEl.className = 'list-option-desc';
          descEl.textContent = row.description;
          textWrap.appendChild(descEl);
        }

        const radioEl = document.createElement('span');
        radioEl.className = 'list-option-radio';
        radioEl.setAttribute('aria-hidden', 'true');

        optBtn.appendChild(textWrap);
        optBtn.appendChild(radioEl);

        optBtn.addEventListener('click', () => {
          closeListDialog(false);
          if (triggerBtn) {
            triggerBtn.disabled = true;
            triggerBtn.setAttribute('aria-disabled', 'true');
            triggerBtn.setAttribute('data-superseded', 'true');
          }
          dispatchPayload(
            {
              type: 'interactive',
              interaction_type: 'list_reply',
              id: row.id,
              title: row.title,
              description: row.description || undefined,
            },
            row.title,
            triggerBtn ? triggerBtn.parentElement : null
          );
        });

        listBodyEl.appendChild(optBtn);
      });
    });

    listDialog.showModal();
    const firstOpt = listBodyEl.querySelector('.list-option-btn');
    if (firstOpt) {
      firstOpt.focus();
    } else if (listCloseBtn) {
      listCloseBtn.focus();
    }
  }

  function closeListDialog(restoreFocus) {
    if (listDialog && listDialog.open) {
      listDialog.close();
    }
    if (restoreFocus) {
      if (activeDialogContext && activeDialogContext.triggerBtn && !activeDialogContext.triggerBtn.disabled) {
        activeDialogContext.triggerBtn.focus();
      } else if (inputEl) {
        inputEl.focus();
      }
    }
    activeDialogContext = null;
  }

  function attachRetry(outBubble, payload, displayText, sourceCard) {
    const retryBtn = document.createElement('button');
    retryBtn.type = 'button';
    retryBtn.className = 'msg-retry';
    retryBtn.textContent = 'Retry';
    retryBtn.addEventListener('click', () => {
      retryBtn.remove();
      dispatchPayload(payload, displayText, sourceCard);
    });
    outBubble.footer.appendChild(retryBtn);
  }

  async function dispatchPayload(payload, displayText, sourceCard) {
    if (sending) return;
    setSendingState(true, 'Sending...');
    const out = appendUserBubble(displayText);

    const requestBody = Object.assign({}, payload, { session_id: sessionId || null });
    let nextStatus = 'Business Account';

    try {
      const resp = await fetch('/api/send', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify(requestBody),
      });
      const data = await resp.json().catch(() => ({}));

      if (!resp.ok || data.webhook_http_status !== 200) {
        out.receiptSlot.textContent = '';
        const errSpan = document.createElement('span');
        errSpan.className = 'msg-status-err';
        errSpan.textContent = 'Failed';
        out.receiptSlot.appendChild(errSpan);
        attachRetry(out, payload, displayText, sourceCard);
        if (sourceCard) restoreCardIfNotGloballySuperseded(sourceCard);
        appendBotMessage(
          { type: 'text', text: { body: data.message || 'Could not deliver message (HTTP ' + resp.status + ').' } },
          'REJECTED'
        );
        return;
      }

      out.receiptSlot.textContent = '';
      out.receiptSlot.appendChild(createSvgIcon('double-check'));

      if (data.session_id) {
        setSessionId(data.session_id);
      }

      const outbound = Array.isArray(data.outbound_messages) ? data.outbound_messages : [];
      const hasInteractive = outbound.some((m) => m && m.type === 'interactive');
      if (hasInteractive) {
        supersedeAllInteractiveCards();
      }

      if (outbound.length > 0) {
        outbound.forEach((m) => appendBotMessage(m, data.outcome));
      } else if (data.reply) {
        appendBotMessage({ type: 'text', text: { body: data.reply } }, data.outcome);
      }
    } catch (_) {
      nextStatus = 'Offline';
      out.receiptSlot.textContent = '';
      const errSpan = document.createElement('span');
      errSpan.className = 'msg-status-err';
      errSpan.textContent = 'Offline';
      out.receiptSlot.appendChild(errSpan);
      attachRetry(out, payload, displayText, sourceCard);
      if (sourceCard) restoreCardIfNotGloballySuperseded(sourceCard);
      appendBotMessage(
        { type: 'text', text: { body: 'Network offline. Tap Retry when back online.' } },
        'REJECTED'
      );
    } finally {
      setSendingState(false, nextStatus);
      if (inputEl) inputEl.focus();
    }
  }

  async function resetSession() {
    if (sending) return;
    setSendingState(true, 'Sending...');
    try {
      const resp = await fetch('/api/reset', {
        method: 'POST',
        headers: getHeaders(),
        body: JSON.stringify({ session_id: sessionId || null }),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.session_id) {
        setSessionId(data.session_id);
        threadEl.innerHTML = '<div class="day-pill">Today</div>';
        appendBotMessage(
          {
            type: 'interactive',
            interactive: {
              type: 'button',
              body: {
                text: 'Welcome to Huvo Fact Engine. Tap Open Menu to browse Sector 79 Heights and Green Meadows, Noida, or type a command like BSP 8900.',
              },
              action: {
                buttons: [{ type: 'reply', reply: { id: '__welcome_hi__', title: 'Open Menu' } }],
              },
            },
          },
          'HELP'
        );
      }
    } finally {
      setSendingState(false, 'Business Account');
      if (inputEl) inputEl.focus();
    }
  }

  async function bootstrapSession() {
    try {
      const resp = await fetch('/api/state', { headers: getHeaders() });
      if (resp.ok) {
        const data = await resp.json();
        if (data.session_id && !sessionId) {
          setSessionId(data.session_id);
        }
      }
    } catch (_) {
      // Offline on initial load; user can still attempt to send.
    }
    appendBotMessage(
      {
        type: 'interactive',
        interactive: {
          type: 'button',
          body: {
            text: 'Welcome to Huvo Fact Engine. Tap Open Menu to browse Sector 79 Heights and Green Meadows, Noida, or type a command like BSP 8900.',
          },
          action: {
            buttons: [{ type: 'reply', reply: { id: '__welcome_hi__', title: 'Open Menu' } }],
          },
        },
      },
      'HELP'
    );
  }

  if (formEl && inputEl) {
    inputEl.addEventListener('input', updateSendButtonState);
    formEl.addEventListener('submit', (e) => {
      e.preventDefault();
      const text = inputEl.value.trim();
      if (!text || sending) return;
      inputEl.value = '';
      updateSendButtonState();
      dispatchPayload({ type: 'text', message: text }, text, null);
    });
  }

  if (resetBtn) {
    resetBtn.addEventListener('click', () => {
      if (!resetArmed) {
        resetArmed = true;
        resetBtn.textContent = 'Confirm?';
        resetTimer = setTimeout(() => {
          resetArmed = false;
          resetBtn.textContent = 'New chat';
        }, 3500);
        return;
      }
      clearTimeout(resetTimer);
      resetArmed = false;
      resetBtn.textContent = 'New chat';
      resetSession();
    });
  }

  if (listCloseBtn) {
    listCloseBtn.addEventListener('click', () => closeListDialog(true));
  }

  if (listDialog) {
    listDialog.addEventListener('click', (e) => {
      if (e.target === listDialog) {
        closeListDialog(true);
      }
    });
    listDialog.addEventListener('cancel', () => {
      closeListDialog(true);
    });
    listDialog.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
      const options = Array.from(listBodyEl.querySelectorAll('.list-option-btn'));
      if (!options.length) return;
      e.preventDefault();
      if (e.key === 'Home') {
        options[0].focus();
        return;
      }
      if (e.key === 'End') {
        options[options.length - 1].focus();
        return;
      }
      const idx = options.indexOf(document.activeElement);
      const nextIdx = e.key === 'ArrowDown'
        ? (idx + 1) % options.length
        : (idx <= 0 ? options.length - 1 : idx - 1);
      options[nextIdx].focus();
    });
  }

  bootstrapSession();
})();
