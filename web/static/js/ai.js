/* TallyBridge AI-native layer: Cmd-K copilot, agent approval inbox,
   natural-language any-entries intake. Agents propose; humans approve.
   Figures come from local state only — never invented. */
(function () {
  'use strict';
  const TB = () => window.TB || {};
  const esc = (s) => (TB().escapeHtml ? TB().escapeHtml(s) : String(s ?? ''));
  const inr = (n) => (TB().inr ? TB().inr(n) : '₹' + Number(n || 0).toLocaleString('en-IN'));
  const client = () => (TB().activeClient ? TB().activeClient() : '');
  const $ = (id) => document.getElementById(id);

  // Consent is per browser SESSION (sessionStorage), never inherited
  // forever on a shared office PC; legacy localStorage consent is cleared.
  try { localStorage.removeItem('tb_gemini_consent'); localStorage.removeItem('tb_openrouter_consent'); } catch (e) {}
  const geminiConsent = () => {
    const el = $('geminiConsent');
    return el ? !!el.checked : sessionStorage.getItem('tb_gemini_consent') === '1';
  };
  const openrouterConsent = () => {
    const el = $('openrouterConsent');
    return el ? !!el.checked : sessionStorage.getItem('tb_openrouter_consent') === '1';
  };
  const newRequestId = () => 'ai-' + Date.now().toString(36) + '-'
    + Math.random().toString(36).slice(2, 10);
  const cancelServer = (rid) => {
    if (!rid) return;
    fetch('/api/ai/cancel', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ request_id: rid }) }).catch(() => {});
  };
  async function post(path, body, signal) {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                  body: JSON.stringify(body || {}), signal });
    const j = await r.json().catch(() => ({}));
    if (!r.ok && !j.voucher) throw new Error(j.error || 'Request failed');
    return j;
  }
  const confPill = (c, basis) => `<span class="ai-conf ${c >= 85 ? 'hi' : c >= 75 ? 'mid' : 'low'}" title="${esc((basis || []).join(' · ') || 'Confidence — below 75% blocks posting until review')}">${c}% confident</span>`;
  const basisHtml = (basis) => (basis && basis.length)
    ? `<p class="ai-basis">Confidence basis: ${basis.map(esc).join(' · ')}</p>` : '';

  // ---------------------------------------------------------- client master
  async function refreshClientMaster() {
    try {
      const j = await post('/api/clients', {});
      const clients = j.clients || [];
      if (TB().syncGlobalClients) TB().syncGlobalClients(clients);
      ['p2Client', 'p2ContactClient'].forEach((id) => {
        const sel = $(id); if (!sel) return;
        const cur = sel.value || client();
        sel.innerHTML = '<option value="">Choose client…</option>' +
          clients.map((c) => `<option value="${esc(c)}"${c === cur ? ' selected' : ''}>${esc(c)}</option>`).join('') +
          '<option value="__new__">+ New client…</option>';
        sel.onchange = async () => {
          if (sel.value !== '__new__') return;
          const name = window.prompt('New client name (added to the client master):');
          if (!name) { sel.value = ''; return; }
          await post('/api/clients', { name });
          await refreshClientMaster();
          sel.value = name;
          const g = $('globalClientSelect');
          if (g) { g.value = name; g.dispatchEvent(new Event('change')); }
        };
      });
      return clients;
    } catch (e) { return []; }
  }

  // ---------------------------------------------------------- voucher draft
  function stageVoucher(v) {
    const st = TB().state; if (!st || !v) return;
    const diff = (v.entries || []).reduce((a, e) => a + Number(e.amount || 0), 0);
    v.is_balanced = Math.abs(diff) < 0.01;
    v.diff = Math.abs(diff);
    v.matched_party_ledger = v.party_ledger;
    st.vouchers = st.vouchers || [];
    st.vouchers.unshift(v);
    if (TB().switchSuiteTab) TB().switchSuiteTab('bridge');
    if (TB().setStep) TB().setStep(2);
    if (TB().renderVouchers) TB().renderVouchers();
  }
  function voucherHtml(v, conf, reasons, flags, basis) {
    const rows = (v.entries || []).map((e) =>
      `<div class="ai-vrow"><span>${esc(e.ledger)}</span><span class="${e.amount < 0 ? 'ai-dr' : 'ai-cr'}">${e.amount < 0 ? 'Dr' : 'Cr'} ${inr(Math.abs(e.amount))}</span></div>`).join('');
    const blocked = conf < 75;
    const mainLedger = (v.entries || []).find((e) => e.amount < 0);
    const learnWord = (String(v.narration || '').match(/\b(swiggy|zomato|rent|kiraya|chai|electricity|bijli|salary|fuel|petrol)\b/i) || [])[1];
    return `<div class="ai-voucher">
      <div class="ai-voucher-head"><strong>${esc(v.voucher_type)} voucher</strong>
        <span>${esc(String(v.date).replace(/(\d{4})(\d{2})(\d{2})/, '$3-$2-$1'))}</span>${confPill(conf, basis || v.ai_confidence_basis)}
        <span class="ai-balanced">Balanced — debits equal credits</span></div>
      ${rows}
      ${basisHtml(basis || v.ai_confidence_basis)}
      <ul class="ai-reasons">${(reasons || []).map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
      ${(flags || []).map((f) => `<p class="ai-flag">Check: ${esc(f)}</p>`).join('')}
      ${blocked ? `<label class="ai-gate"><input type="checkbox" data-ai-gate> I reviewed the ledger and amount — confidence is below 75%, so posting stays blocked until I confirm.</label>` : ''}
      <div class="ai-voucher-actions">
        <button type="button" class="btn-primary-commit" data-ai-stage ${blocked ? 'disabled' : ''}>Review &amp; post as optional voucher</button>
        ${learnWord && mainLedger ? `<button type="button" class="btn-secondary" data-ai-learn="${esc(learnWord.toLowerCase())}" data-ai-ledger="${esc(mainLedger.ledger)}">Remember “${esc(learnWord)}” → ${esc(mainLedger.ledger)}</button>` : ''}
        <span class="ai-note">Edit any line in review. Nothing posts until you commit.</span>
      </div></div>`;
  }
  function bindStage(root, v) {
    if (!root) return;
    const btn = root.querySelector('[data-ai-stage]');
    const gate = root.querySelector('[data-ai-gate]');
    if (gate && btn) gate.addEventListener('change', () => { btn.disabled = !gate.checked; });
    if (btn) btn.addEventListener('click', () => stageVoucher(JSON.parse(JSON.stringify(v))));
    const learn = root.querySelector('[data-ai-learn]');
    if (learn) learn.addEventListener('click', async () => {
      const j = await post('/api/ai/learn', { pattern: learn.dataset.aiLearn, ledger: learn.dataset.aiLedger });
      learn.disabled = true; learn.textContent = 'Learned ✓';
      if (TB().showToast) TB().showToast(j.message, 'success');
    });
  }

  // ---------------------------------------------------------- NL intake
  const EXAMPLES = ['Paid rent 45000 from HDFC yesterday', 'Received 1.2 lakh from Acme Traders via HDFC',
    'Sold goods 118000 to Acme with 18% GST', 'Purchased packaging 59000 from Metro with 18% GST',
    'Paid Swiggy 350 from HDFC for staff lunch', 'Journal depreciation 25000'];
  let nlAbort = null;
  async function draftFromText(text, target) {
    const box = target || $('nlEntryResult');
    if (nlAbort) nlAbort.abort();
    nlAbort = new AbortController();
    const started = Date.now();
    if (box) box.innerHTML = '<p class="ai-note ai-progress"><span class="ai-spinner"></span>'
      + '<span>Parsing (local model first, ~8s budget)… <span data-ai-elapsed>0s</span></span>'
      + '<button type="button" class="btn-secondary tb-btn-sm" data-ai-cancel>Cancel</button></p>';
    const tick = setInterval(() => { const e = box && box.querySelector('[data-ai-elapsed]');
      if (e) e.textContent = Math.round((Date.now() - started) / 1000) + 's'; }, 500);
    const rid = newRequestId();
    const cancelBtn = box && box.querySelector('[data-ai-cancel]');
    if (cancelBtn) cancelBtn.addEventListener('click', () => { cancelServer(rid); nlAbort && nlAbort.abort(); });
    try {
      const j = await post('/api/ai/entry', { text, client: client(), gemini_consent: geminiConsent(), openrouter_consent: openrouterConsent(), request_id: rid }, nlAbort.signal);
      clearInterval(tick);
      if (box) { box.innerHTML = voucherHtml(j.voucher, j.confidence, j.reasons, j.flags, j.confidence_basis)
        + (j.parser ? `<p class="ai-parser-note">${esc(j.parser.label)}${j.parser.latency_ms != null ? ' · ' + j.parser.latency_ms + ' ms' : ''}</p>` : '');
        bindStage(box, j.voucher); renderEngine(j.mode); }
      return j;
    } catch (e) {
      clearInterval(tick);
      if (box) box.innerHTML = e.name === 'AbortError'
        ? '<p class="ai-note">Cancelled — nothing was drafted or sent.</p>'
        : `<p class="ai-flag">${esc(e.message)}</p>`;
      return null;
    }
  }
  function initNlIntake() {
    const chips = $('nlExamples');
    if (chips) chips.innerHTML = EXAMPLES.map((x) =>
      `<button type="button" class="ai-chip" data-nl-example="${esc(x)}">${esc(x)}</button>`).join('');
    document.addEventListener('click', (e) => {
      const chip = e.target.closest('[data-nl-example]');
      if (chip) { const inp = $('nlEntryInput'); if (inp) inp.value = chip.dataset.nlExample; draftFromText(chip.dataset.nlExample); }
    });
    const btn = $('btnNlDraft'), inp = $('nlEntryInput');
    if (btn) btn.addEventListener('click', () => inp && draftFromText(inp.value));
    if (inp) inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') draftFromText(inp.value); });
    const voice = $('btnNlVoice');
    if (voice) voice.addEventListener('click', () => {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) { if (TB().showToast) TB().showToast('Voice input is not supported in this browser — type the entry instead.', 'info'); return; }
      const rec = new SR(); rec.lang = 'en-IN';
      rec.onresult = (ev) => { const txt = ev.results[0][0].transcript; if (inp) inp.value = txt; draftFromText(txt); };
      rec.start();
    });
  }

  // ---------------------------------------------------------- copilot
  function openCopilot() {
    const bd = $('copilotBackdrop'); if (!bd) return;
    bd.classList.remove('hidden');
    const inp = $('copilotInput'); if (inp) { inp.focus(); inp.select(); }
  }
  function closeCopilot() { const bd = $('copilotBackdrop'); if (bd) bd.classList.add('hidden'); }
  let copilotAbort = null;
  async function askCopilot(q) {
    const box = $('copilotAnswer'); if (!box || !q.trim()) return;
    if (copilotAbort) copilotAbort.abort();
    copilotAbort = new AbortController();
    const started = Date.now();
    box.innerHTML = '<p class="ai-note ai-progress"><span class="ai-spinner"></span>'
      + '<span>Checking your local data (~8s budget)… <span data-ai-elapsed>0s</span></span>'
      + '<button type="button" class="btn-secondary tb-btn-sm" data-ai-cancel>Cancel</button></p>';
    const tick = setInterval(() => { const e = box.querySelector('[data-ai-elapsed]');
      if (e) e.textContent = Math.round((Date.now() - started) / 1000) + 's'; }, 500);
    const rid = newRequestId();
    const cancelBtn = box.querySelector('[data-ai-cancel]');
    if (cancelBtn) cancelBtn.addEventListener('click', () => { cancelServer(rid); copilotAbort && copilotAbort.abort(); });
    try {
      const j = await post('/api/ai/copilot', { query: q, client: client(), gemini_consent: geminiConsent(), openrouter_consent: openrouterConsent(), request_id: rid }, copilotAbort.signal);
      clearInterval(tick);
      let html = `<p class="ai-answer ${j.intent === 'cant_answer' ? 'ai-cant' : ''}">${esc(j.answer)}</p>`
        + (j.scope ? `<p class="ai-scope">Scope: ${esc(j.scope)}</p>` : '');
      if (j.voucher) html += voucherHtml(j.voucher, j.confidence, j.reasons, j.flags, j.confidence_basis);
      if ((j.rows || []).length) {
        html += '<div class="ai-rows">' + j.rows.map((r) =>
          `<button type="button" class="ai-row" data-ai-route="${esc(r.route || '#/stuck-money')}">
             <span><strong>${esc(r.counterparty || '')}</strong> · ${esc(r.client || '')}<small>${esc(r.source || '')} ${esc(r.reference || '')}</small></span>
             <span class="ai-row-amt">${inr(r.amount)}</span></button>`).join('') + '</div>';
      }
      if (j.route && j.intent !== 'create_entry') {
        html += `<button type="button" class="btn-secondary ai-open-desk" data-ai-route="${esc(j.route)}">Open in workspace →</button>`;
      }
      box.innerHTML = html;
      if (j.voucher) bindStage(box, j.voucher);
      const mode = $('copilotMode');
      if (mode) mode.textContent = (j.parser ? j.parser.label
        + (j.parser.latency_ms != null ? ' · ' + j.parser.latency_ms + ' ms' : '') + ' — ' : '')
        + (j.mode ? j.mode.privacy : '');
      renderEngine(j.mode);
      box.querySelectorAll('[data-ai-route]').forEach((b) => b.addEventListener('click', () => {
        closeCopilot();
        const suite = { '#/stuck-money': 'stuckmoney', '#/gst-close': 'gstclose', '#/income-tax': 'incometax',
          '#/close-audit': 'closeaudit', '#/export-desk': 'exportdesk', '#/imports': 'importcentre',
          '#/contacts': 'contacts', '#/home': 'home', '#/agent-inbox': 'agentinbox', '#/vouchers': 'bridge' }[b.dataset.aiRoute];
        if (suite && TB().switchSuiteTab) TB().switchSuiteTab(suite);
      }));
      if (j.intent === 'navigate' && j.route) {
        setTimeout(() => { const b = box.querySelector('[data-ai-route]'); if (b) b.click(); }, 350);
      }
    } catch (e) { clearInterval(tick);
      box.innerHTML = e.name === 'AbortError'
        ? '<p class="ai-note">Cancelled — nothing was sent.</p>'
        : `<p class="ai-flag">${esc(e.message)}</p>`; }
  }
  function initCopilot() {
    const sugg = ['Show money to recover', 'GST blockers', 'Why is the top item critical?',
      'Draft chases for critical items', 'Paid rent 45000 from HDFC yesterday', 'Open agent inbox'];
    const box = $('copilotSuggestions');
    if (box) box.innerHTML = sugg.map((s) => `<button type="button" class="ai-chip" data-copilot-q="${esc(s)}">${esc(s)}</button>`).join('');
    document.addEventListener('click', (e) => {
      const chip = e.target.closest('[data-copilot-q]');
      if (chip) { const inp = $('copilotInput'); if (inp) inp.value = chip.dataset.copilotQ; askCopilot(chip.dataset.copilotQ); }
    });
    const btn = $('btnCopilot');
    if (btn) btn.addEventListener('click', openCopilot);
    const bd = $('copilotBackdrop');
    if (bd) bd.addEventListener('click', (e) => { if (e.target === bd) closeCopilot(); });
    const closeBtn = $('btnCopilotClose'); if (closeBtn) closeBtn.addEventListener('click', closeCopilot);
    const inp = $('copilotInput');
    if (inp) inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') askCopilot(inp.value); });
    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openCopilot(); }
      if (e.key === 'Escape') closeCopilot();
      // Agent inbox keyboard: J/K move, A approve, R reject (not while typing)
      const view = $('viewAgentInbox');
      if (!view || view.classList.contains('hidden')) return;
      if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
      const cards = [...view.querySelectorAll('.ai-action:not(.decided)')];
      if (!cards.length) return;
      let idx = cards.findIndex((c) => c.classList.contains('focused'));
      const key = e.key.toLowerCase();
      if (key === 'j' || key === 'k') {
        idx = key === 'j' ? Math.min(cards.length - 1, idx + 1) : Math.max(0, idx - 1);
        cards.forEach((c, i) => c.classList.toggle('focused', i === idx));
        cards[idx].scrollIntoView({ block: 'nearest' }); cards[idx].focus();
      } else if ((key === 'a' || key === 'r') && idx >= 0) {
        const btn = cards[idx].querySelector(`[data-ai-decide="${key === 'a' ? 'approved' : 'rejected'}"]`);
        if (btn) btn.click();
      }
    });
  }

  // ---------------------------------------------------------- agent inbox
  let lastInbox = null;
  async function loadAgentInbox() {
    const list = $('agentActionList'); if (!list) return;
    list.innerHTML = '<p class="ai-note">Agents are checking your clients…</p>';
    try {
      const j = await post('/api/ai/inbox', { client: client() });
      lastInbox = j;
      renderAgentInbox(j);
      updateBadge(j.pending_count);
      renderBrief(j.brief);
    } catch (e) { list.innerHTML = `<p class="ai-flag">${esc(e.message)}</p>`; }
  }
  function updateBadge(n) {
    const b = $('agentNavBadge'); if (!b) return;
    b.textContent = n || ''; b.classList.toggle('hidden', !n);
  }
  function renderBrief(brief) {
    const elx = $('homeAgentBrief'); if (!elx || !brief) return;
    elx.classList.remove('hidden');
    elx.innerHTML = `<span class="ai-spark" aria-hidden="true">✦</span>
      <div><strong>Agent brief</strong><span>${esc(brief.headline)}</span></div>
      <button type="button" class="btn-primary-commit" data-goto="agentinbox">Review decisions</button>
      <button type="button" class="btn-secondary" id="btnBriefAsk">Ask AI</button>`;
    const ask = $('btnBriefAsk'); if (ask) ask.addEventListener('click', openCopilot);
  }
  function renderAgentInbox(j) {
    const cards = $('agentCards');
    if (cards) cards.innerHTML = (j.agents || []).map((a) =>
      `<div class="ai-agent-card"><strong>${esc(a.label)}</strong><span>${esc(a.does)}</span>
       <em>${a.pending} waiting</em>${a.empty_reason ? `<small>${esc(a.empty_reason)}</small>` : ''}</div>`).join('');
    const label = $('agentPendingLabel');
    const pendingAll = (j.actions || []).filter((a) => a.status === 'pending');
    const hiConf = pendingAll.filter((a) => a.bulk_eligible);
    const bulkExcluded = pendingAll.filter((a) => a.confidence >= 85 && !a.bulk_eligible).length;
    if (label) label.innerHTML = (j.pending_count
      ? `${j.pending_count} decision${j.pending_count === 1 ? '' : 's'} · ${inr(j.pending_amount)} at stake`
      : 'All decisions cleared')
      + ` <span class="ai-kbd-hint">Keys: <kbd>J</kbd>/<kbd>K</kbd> move · <kbd>A</kbd> approve · <kbd>R</kbd> reject</span>`
      + (hiConf.length ? ` <button type="button" class="btn-secondary" id="btnBulkApprove">Approve ${hiConf.length} high-confidence (≥85%)</button>` : '')
      + (bulkExcluded ? ` <span class="ai-note">${bulkExcluded} high-confidence item${bulkExcluded === 1 ? '' : 's'} excluded from bulk (chase/large/assumptions) — review individually.</span>` : '')
      + ' <button type="button" class="btn-secondary" id="btnResetDecisions">Reset demo decisions</button>';
    const bulk = $('btnBulkApprove');
    if (bulk) bulk.addEventListener('click', async () => {
      bulk.disabled = true;
      const r = await post('/api/ai/decide-bulk', { ids: hiConf.map((a) => a.id), decision: 'approved' });
      if (TB().showToast) TB().showToast(r.message, 'success');
      loadAgentInbox();
    });
    const reset = $('btnResetDecisions');
    if (reset) reset.addEventListener('click', async () => {
      const r = await post('/api/ai/reset-decisions', {});
      if (TB().showToast) TB().showToast(r.message, 'success');
      loadAgentInbox();
    });
    const mode = $('agentModeNote');
    if (mode && j.mode) mode.textContent = j.mode.label;
    const brief = $('agentBriefLine');
    if (brief && j.brief) brief.textContent = j.brief.headline;
    const list = $('agentActionList');
    const pending = (j.actions || []).filter((a) => a.status === 'pending');
    const done = (j.actions || []).filter((a) => a.status !== 'pending');
    list.innerHTML = (pending.length ? pending.map(actionHtml).join('')
      : '<div class="ai-empty"><strong>Nothing waiting.</strong><span>Agents will surface new proposals here as imports and deadlines change.</span></div>')
      + (done.length ? `<details class="tb-details"><summary>${done.length} decided</summary>${done.map(actionHtml).join('')}</details>` : '');
    list.querySelectorAll('[data-ai-decide]').forEach((btn) => btn.addEventListener('click', () => decide(btn)));
    const learned = $('agentLearned');
    if (learned) {
      learned.innerHTML = (j.learned || []).length
        ? '<h4>Learned from your approvals</h4>' + j.learned.map((r) =>
            `<p class="ai-learned">Learned: “${esc(r.pattern)}” → <strong>${esc(r.ledger)}</strong> `
            + `<button type="button" class="btn-secondary tb-btn-sm" data-ai-unlearn="${esc(r.pattern)}">Undo</button></p>`).join('')
        : '<p class="ai-note">No learned rules yet — correct a ledger once and TallyBridge remembers it, visibly, with undo.</p>';
      learned.querySelectorAll('[data-ai-unlearn]').forEach((b) => b.addEventListener('click', async () => {
        const r = await post('/api/ai/unlearn', { pattern: b.dataset.aiUnlearn });
        if (TB().showToast) TB().showToast(r.message, 'success');
        loadAgentInbox();
      }));
    }
    const audit = $('agentAudit');
    if (audit) audit.innerHTML = (j.audit || []).length
      ? '<h4>Audit trail</h4>' + j.audit.slice(0, 12).map((a) =>
          `<p class="ai-audit-row"><span>${esc(String(a.at).replace('T', ' '))}</span> ${esc(a.action)} — ${esc(a.detail)}</p>`).join('')
      : '';
  }
  function actionHtml(a) {
    const decided = a.status !== 'pending';
    const draftPreview = a.draft ? a.draft.replace(/\s+/g, ' ').slice(0, 110) + '…' : '';
    return `<article class="ai-action compact ${decided ? 'decided' : ''}" data-action-id="${esc(a.id)}" tabindex="0">
      <div class="ai-action-main">
        <div class="ai-action-top"><span class="ai-agent-tag">${esc(a.agent_label)}</span>
          <span class="tb-pill tb-pill-${a.priority_bucket === 'critical' ? 'danger' : a.priority_bucket === 'high' ? 'warn' : 'info'}">${esc(a.priority_bucket)}</span>
          ${confPill(a.confidence, a.confidence_basis)}<span class="ai-action-amt">${inr(a.amount)}</span></div>
        <h3>${esc(a.title)}</h3>
        <p class="ai-reason-1">${esc(a.reason)}</p>
        <p class="ai-why">${esc(a.why_ranked)} · ${esc(a.source_label)} ${esc(a.reference)}</p>
        ${basisHtml(a.confidence_basis)}
        ${a.draft ? `<details class="ai-draft-wrap"><summary>Chase draft — ${esc(draftPreview)}</summary>
          <textarea class="ai-draft" rows="4" aria-label="Chase draft — edit before approving">${esc(a.draft)}</textarea></details>` : ''}
        ${decided ? `<p class="ai-status">${esc(a.status)} — recorded in audit trail. Nothing was sent automatically.</p>` : `
        <div class="ai-action-btns">
          <button type="button" class="btn-primary-commit" data-ai-decide="approved">Approve${a.draft ? ' draft' : ''}</button>
          ${a.draft ? '<button type="button" class="btn-secondary" data-ai-copy>Copy draft</button>' : ''}
          <button type="button" class="btn-secondary" data-ai-decide="rejected">Reject</button>
          <a class="ai-open-link" href="${esc(a.route)}">Open desk →</a>
        </div>`}
      </div></article>`;
  }
  async function decide(btn) {
    const card = btn.closest('[data-action-id]'); if (!card) return;
    const id = card.dataset.actionId;
    const draftEl = card.querySelector('.ai-draft');
    btn.disabled = true;
    try {
      const r = await post('/api/ai/decide', { id, decision: btn.dataset.aiDecide,
                                     edited_draft: draftEl ? draftEl.value : '' });
      const action = lastInbox && (lastInbox.actions || []).find((a) => a.id === id);
      if (TB().showToast) TB().showToast(r.message || 'Logged.', 'success');
      if (btn.dataset.aiDecide === 'approved' && action && action.voucher) {
        stageVoucher(JSON.parse(JSON.stringify(action.voucher)));
        if (TB().showToast) TB().showToast('Draft staged in review — nothing posts until you commit.', 'success');
      }
      loadAgentInbox();
    } catch (e) { btn.disabled = false; if (TB().showToast) TB().showToast(e.message, 'error'); }
  }
  document.addEventListener('click', async (e) => {
    const copy = e.target.closest('[data-ai-copy]');
    if (!copy) return;
    const card = copy.closest('[data-action-id]');
    const draft = card && card.querySelector('.ai-draft');
    if (draft) { await navigator.clipboard.writeText(draft.value).catch(() => {}); 
      if (TB().showToast) TB().showToast('Draft copied — paste it into WhatsApp or email.', 'success'); }
  });

  // ---------------------------------------------------------- unified inbox strip
  async function loadInboxStrip() {
    const strip = $('inboxUnifiedStrip'); if (!strip) return;
    try {
      const j = await post('/api/ai/inbox', { client: client() });
      const follow = (j.followups || []).length;
      strip.innerHTML = `
        <button type="button" class="ai-strip-tile" data-goto="agentinbox"><strong>${j.pending_count}</strong><span>agent decisions</span></button>
        <button type="button" class="ai-strip-tile" data-goto="stuckmoney"><strong>${inr(j.pending_amount)}</strong><span>money to recover</span></button>
        <button type="button" class="ai-strip-tile" data-goto="contacts"><strong>${follow}</strong><span>follow-ups due</span></button>
        <button type="button" class="ai-strip-tile" id="stripNl"><strong>✦ Type an entry</strong><span>any entry, one line</span></button>`;
      const nl = $('stripNl');
      if (nl) nl.addEventListener('click', () => { if (TB().switchSuiteTab) TB().switchSuiteTab('bridge');
        setTimeout(() => { const i = $('nlEntryInput'); if (i) i.focus(); }, 60); });
      updateBadge(j.pending_count);
      if (TB().p2Post && TB().renderP2Queue) TB().renderP2Queue(await TB().p2Post('/api/phase2/queue', {}));
    } catch (e) { /* strip is progressive enhancement */ }
  }

  function renderEngine(mode) {
    if (!mode) return;
    ['aiEnginePill', 'aiEnginePillCard'].forEach((id) => {
      const el = $(id); if (el) el.textContent = mode.pill || mode.label || 'Offline rules';
    });
    const priv = $('aiEnginePrivacy');
    if (priv) priv.textContent = (mode.privacy || '')
      + ' The model only parses language; every figure is computed locally from your data.';
    const consentEl = $('geminiConsent');
    if (consentEl && mode.gemini) {
      const note = document.getElementById('geminiConsentEnvNote');
      if (note) note.textContent = mode.gemini.consent_env
        ? ' Server consent (TALLYBRIDGE_GEMINI_CONSENT) is ON — your tick here is still required; unticking always stops sending.'
        : ' Server consent (TALLYBRIDGE_GEMINI_CONSENT=yes) is OFF — nothing is sent even if you tick this box, until the server opt-in is set.';
    }
    const orEl = $('openrouterConsent');
    if (orEl && mode.openrouter) {
      const note = document.getElementById('openrouterConsentEnvNote');
      if (note) note.textContent = mode.openrouter.consent_env
        ? ' Server consent (TALLYBRIDGE_OPENROUTER_CONSENT) is ON — your tick here is still required; unticking always stops sending.'
        : ' Server consent (TALLYBRIDGE_OPENROUTER_CONSENT=yes) is OFF — nothing is sent even if you tick this box, until the server opt-in is set.';
    }
    const steps = $('aiEngineSteps');
    if (steps && mode.setup) {
      const fmt = (x) => esc(x).replace(/(ollama pull [\w.:-]+|GEMINI_API_KEY|GEMINI_MODEL|OPENROUTER_API_KEY|OPENROUTER_MODEL)/g, '<code>$1</code>');
      steps.innerHTML =
        `<div><h4>Option 1 — Ollama local (recommended, private)</h4><ol>${mode.setup.ollama_steps.map((x) => `<li>${fmt(x)}</li>`).join('')}</ol></div>`
        + `<div><h4>Option 2 — OpenRouter free API</h4><ol>${(mode.setup.openrouter_steps || []).map((x) => `<li>${fmt(x)}</li>`).join('')}</ol></div>`
        + `<div><h4>Option 3 — Gemini free API</h4><ol>${mode.setup.gemini_steps.map((x) => `<li>${fmt(x)}</li>`).join('')}</ol></div>`;
    }
  }
  function initEngineCard() {
    const consent = $('geminiConsent');
    if (consent) {
      consent.checked = sessionStorage.getItem('tb_gemini_consent') === '1';
      consent.addEventListener('change', () => {
        if (consent.checked) sessionStorage.setItem('tb_gemini_consent', '1');
        else sessionStorage.removeItem('tb_gemini_consent');
        if (TB().showToast) TB().showToast(consent.checked
          ? 'Gemini consent on for this browser session — typed sentences may go to Google free tier (server consent must also be on).'
          : 'Gemini consent off — nothing will be sent to Google, even if server consent is on.', 'info');
      });
    }
    const orConsent = $('openrouterConsent');
    if (orConsent) {
      orConsent.checked = sessionStorage.getItem('tb_openrouter_consent') === '1';
      orConsent.addEventListener('change', () => {
        if (orConsent.checked) sessionStorage.setItem('tb_openrouter_consent', '1');
        else sessionStorage.removeItem('tb_openrouter_consent');
        if (TB().showToast) TB().showToast(orConsent.checked
          ? 'OpenRouter consent on for this browser session — typed sentences may go to OpenRouter and the upstream provider (server consent must also be on).'
          : 'OpenRouter consent off — nothing will be sent to OpenRouter, even if server consent is on.', 'info');
      });
    }
    const pill = $('aiEnginePill');
    if (pill) pill.addEventListener('click', () => {
      if (TB().switchSuiteTab) TB().switchSuiteTab('bridge');
      setTimeout(() => { const card = $('aiEngineCard');
        if (card) card.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 80);
    });
    const btn = $('btnEngineTest');
    if (btn) btn.addEventListener('click', async () => {
      btn.disabled = true; btn.textContent = 'Testing…';
      try {
        const j = await post('/api/ai/engine-test', { gemini_consent: geminiConsent(), openrouter_consent: openrouterConsent() });
        const r = $('aiEngineResult'); if (r) r.textContent = j.message;
        renderEngine(j.engine && { ...j.engine, setup: (j.engine || {}).setup });
      } catch (e) {
        const r = $('aiEngineResult'); if (r) r.textContent = e.message;
      }
      btn.disabled = false; btn.textContent = 'Test connection';
    });
  }
  async function refreshStatus() {
    try {
      const j = await post('/api/ai/status', { client: client() });
      renderEngine(j.mode);
      updateBadge(j.pending_decisions);
      renderBrief(j.brief);
      if (TB().syncGlobalClients) TB().syncGlobalClients(j.clients || []);
    } catch (e) { /* not signed in yet */ }
  }

  function init() {
    initCopilot(); initNlIntake(); initEngineCard(); refreshClientMaster();
    const file = $('p2File');
    if (file) file.addEventListener('change', () => {
      const n = $('p2FileName');
      if (n) n.textContent = file.files && file.files[0] ? file.files[0].name : 'Choose file…';
    });
    // brief + badge once authenticated (poll briefly, then stop)
    const params = new URLSearchParams(window.location.search);
    if (params.get('theme') === 'dark') { localStorage.setItem('tally_theme', 'dark'); document.documentElement.removeAttribute('data-theme'); }
    if (params.get('theme') === 'light') { localStorage.setItem('tally_theme', 'light'); document.documentElement.setAttribute('data-theme', 'light'); }
    if (params.get('demo')) setTimeout(() => { const b = $('btnDemoEntry'); if (b) b.click(); }, 400);
    const deepDelay = params.get('demo') ? 2200 : 900;
    if (params.get('ask')) setTimeout(() => { openCopilot(); const i = $('copilotInput'); if (i) i.value = params.get('ask'); askCopilot(params.get('ask')); }, deepDelay);
    if (params.get('nl')) setTimeout(() => { const i = $('nlEntryInput'); if (i) i.value = params.get('nl'); draftFromText(params.get('nl')); }, deepDelay);
    let tries = 0;
    const t = setInterval(() => {
      tries += 1;
      if (TB().state && TB().state.authenticated) { refreshStatus(); clearInterval(t); }
      if (tries > 40) clearInterval(t);
    }, 500);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  window.TBAI = { loadAgentInbox, loadInboxStrip, refreshClientMaster, openCopilot,
                  draftFromText, onClientChange: () => { refreshStatus(); } };
})();
