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
  try { localStorage.removeItem('tb_cloud_consent_a'); localStorage.removeItem('tb_cloud_consent_b'); } catch (e) {}
  const cloudConsent = () => { const el = $('cloudConsent'); return el ? !!el.checked : sessionStorage.getItem('tb_cloud_consent') === '1'; };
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
    v.source = v.source || 'typed';
    // Drafts are scoped to workspace+client: staging here must not
    // merge into (or later resume as) another scope's draft.
    if (TB().claimDraftScope) TB().claimDraftScope();
    st.vouchers = st.vouchers || [];
    $('hudEngineBadge').textContent = 'Draft';
    $('hudComplianceScore').textContent = 'Not checked';
    $('hudComplianceWarnCount').classList.add('hidden');
    st.vouchers.unshift(v);
    st.voucherStatusTab = 'pending';
    // Typed entries have no document: never leave a previous file's
    // name on the review screen.
    st.currentFilename = 'Typed entry';
    const docName = document.getElementById('currentDocFilename');
    if (docName) docName.textContent = 'Typed entry';
    // Same treatment as a parsed file: auto-select when ready, and
    // recalculate so review totals are never stale/zeroed.
    if (TB().isReadyVoucher && TB().isReadyVoucher(v)) v._selected = true;
    if (TB().switchSuiteTab) TB().switchSuiteTab('bridge');
    if (TB().setStep) TB().setStep(2);
    if (TB().recalculateVouchers) TB().recalculateVouchers();
    if (TB().renderVouchers) TB().renderVouchers();
    if (TB().saveDraftState) TB().saveDraftState();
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
    if (btn) btn.addEventListener('click', () => {
      closeCopilot();
      stageVoucher(JSON.parse(JSON.stringify(v)));
    });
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
      const j = await post('/api/ai/entry', { text, client: client(), cloud_consent: cloudConsent(), request_id: rid }, nlAbort.signal);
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
    let stopVoiceIfActive = null;
    if (btn) btn.addEventListener('click', () => {
      if (stopVoiceIfActive && stopVoiceIfActive(true)) return;
      if (inp) draftFromText(inp.value);
    });
    if (inp) inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        if (stopVoiceIfActive && stopVoiceIfActive(true)) return;
        draftFromText(inp.value);
      }
    });
    const voice = $('btnNlVoice');
    if (voice) {
      let activeRec = null;
      let mediaRecorder = null;
      let mediaStream = null;
      let audioChunks = [];
      let timerId = null;
      let recStartedAt = 0;
      let isListening = false;
      let isStarting = false;
      let isTranscribing = false;
      let userStopped = false;
      let draftOnStop = true;
      let finalTranscript = '';
      let latestInterim = '';
      let originalPlaceholder = '';
      let hadError = false;
      let whisperStatus = { available: false, model: 'base' };
      const origHtml = voice.innerHTML;
      const stopIconSvg = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"></rect></svg>';

      post('/api/ai/voice/status', {}).then((s) => {
        if (s && s.available) {
          whisperStatus = s;
          voice.title = `Local Whisper (${s.model}) — audio stays on this computer`;
        }
      }).catch(() => {});

      const fmtElapsed = (ms) => {
        const total = Math.max(0, Math.floor(ms / 1000));
        return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
      };
      const clearTimer = () => {
        if (timerId) { clearInterval(timerId); timerId = null; }
      };
      const setVoiceUi = (listening, labelOverride) => {
        isListening = listening;
        voice.setAttribute('aria-pressed', listening ? 'true' : 'false');
        voice.setAttribute('aria-label', listening ? 'Stop listening' : 'Start voice input');
        voice.classList.toggle('border-destructive/40', listening);
        voice.classList.toggle('bg-destructive/8', listening);
        voice.classList.toggle('text-destructive-foreground', listening);
        if (labelOverride) {
          voice.disabled = true;
          voice.textContent = labelOverride;
          return;
        }
        voice.disabled = false;
        if (listening) {
          const suffix = recStartedAt ? ` · ${fmtElapsed(Date.now() - recStartedAt)}` : '';
          voice.innerHTML = `${stopIconSvg} Stop listening${suffix}`;
        } else {
          voice.innerHTML = origHtml;
        }
      };
      const normalizeSpokenText = (s) => {
        let out = String(s || '');
        out = out.replace(/(\d)\s*,\s*(?=\d)/g, '$1');
        out = out.replace(
          /(?<!\d)(?:\d{1,3}(?:[ \t]+\d{3})+|\d{1,2}(?:[ \t]+\d{2})+[ \t]+\d{3})(?:\.\d+)?(?!\d)/g,
          (m) => m.replace(/[ \t]+/g, ''),
        );
        out = out.replace(/₹\s+(?=\d)/g, '₹');
        out = out.replace(/(\d+(?:\.\d+)?)\s*(?:%|per\s*cent|percent)\b/gi, '$1%');
        out = out.replace(/\s+([,.;:?!])/g, '$1').replace(/[ \t]{2,}/g, ' ').trim();
        return out;
      };
      const pickBestAlternative = (result) => {
        if (!result || !result.length) return '';
        let best = (result[0] && result[0].transcript) || '';
        const topConf = (result[0] && result[0].confidence) || 0;
        for (let j = 1; j < result.length; j++) {
          const alt = result[j];
          if (!alt || !alt.transcript) continue;
          const conf = alt.confidence || 0;
          if (conf >= topConf - 0.12 && /\d/.test(alt.transcript) && !/\d/.test(best)) {
            best = alt.transcript;
          }
        }
        return best;
      };
      const showVoiceStatus = (msg, kind = 'info') => {
        const box = $('nlEntryResult');
        if (box) box.innerHTML = `<p class="${kind === 'error' ? 'ai-flag' : 'ai-note'}">${esc(msg)}</p>`;
        if (TB().showToast) TB().showToast(msg, kind);
      };
      const errorMessage = (code) => {
        switch (code) {
          case 'not-allowed':
          case 'service-not-allowed':
            return 'Microphone access was blocked. Allow microphone permission in your browser site settings and try again.';
          case 'audio-capture':
            return 'No microphone was found. Connect or enable a microphone and try again.';
          case 'no-speech':
            return '';
          case 'network':
            return 'Voice recognition service could not be reached. Check your internet connection or browser speech settings.';
          case 'aborted':
            return '';
          default:
            return `Voice input failed (${code || 'unknown error'}). Try again or type the entry.`;
        }
      };
      const releaseStream = () => {
        if (mediaStream) {
          mediaStream.getTracks().forEach((t) => t.stop());
          mediaStream = null;
        }
      };
      const blobToBase64 = (blob) => new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onloadend = () => {
          const res = String(reader.result || '');
          const comma = res.indexOf(',');
          resolve(comma >= 0 ? res.slice(comma + 1) : res);
        };
        reader.onerror = () => reject(reader.error || new Error('Could not read audio recording.'));
        reader.readAsDataURL(blob);
      });
      const finishSession = (shouldDraft) => {
        clearTimer();
        recStartedAt = 0;
        setVoiceUi(false);
        activeRec = null;
        isStarting = false;
        if (inp) inp.placeholder = originalPlaceholder;
        const spoken = normalizeSpokenText((finalTranscript + ' ' + latestInterim).trim());
        finalTranscript = '';
        latestInterim = '';
        if (spoken && inp) inp.value = spoken;
        if (shouldDraft && !hadError) {
          if (spoken) draftFromText(spoken);
          else showVoiceStatus('Didn’t catch anything — click Voice and try speaking again.', 'info');
        }
      };
      stopVoiceIfActive = (shouldDraft = true) => {
        if (mediaRecorder && mediaRecorder.state !== 'inactive') {
          draftOnStop = shouldDraft;
          try { mediaRecorder.stop(); } catch (e) { releaseStream(); clearTimer(); setVoiceUi(false); }
          return true;
        }
        if (isListening || activeRec) {
          userStopped = true;
          draftOnStop = shouldDraft;
          const rec = activeRec;
          try { rec && rec.stop(); } catch (e) { finishSession(shouldDraft); }
          return true;
        }
        return false;
      };
      const startRecognizer = (SR) => {
        const rec = new SR();
        activeRec = rec;
        rec.lang = 'en-IN';
        rec.interimResults = true;
        rec.maxAlternatives = 3;
        rec.continuous = true;
        rec.onstart = () => {
          isStarting = false;
          recStartedAt = Date.now();
          clearTimer();
          timerId = setInterval(() => { if (isListening) setVoiceUi(true); }, 1000);
          setVoiceUi(true);
          if (inp) inp.placeholder = 'Listening… speak your full entry';
          const box = $('nlEntryResult');
          if (box) box.innerHTML = '<p class="ai-note">Listening… speak your full entry, then click <strong>Stop listening</strong>.</p>';
        };
        rec.onresult = (ev) => {
          latestInterim = '';
          for (let i = ev.resultIndex; i < ev.results.length; i++) {
            const res = ev.results[i];
            const chunk = pickBestAlternative(res);
            if (res.isFinal) finalTranscript += chunk + ' ';
            else latestInterim += chunk;
          }
          const combined = normalizeSpokenText((finalTranscript + latestInterim).trim());
          if (inp && combined) inp.value = combined;
        };
        rec.onerror = (ev) => {
          const code = ev && ev.error;
          if (code === 'no-speech' && !userStopped) return;
          hadError = true;
          userStopped = true;
          const msg = errorMessage(code);
          if (msg) showVoiceStatus(msg, 'error');
        };
        rec.onend = () => {
          if (!userStopped && !hadError) {
            try {
              startRecognizer(SR);
              return;
            } catch (e) { /* fall through and finalize */ }
          }
          finishSession(draftOnStop);
        };
        rec.start();
      };
      const requestMicStream = async () => {
        if (!window.isSecureContext) {
          showVoiceStatus('Voice input requires HTTPS or localhost. Open the app on localhost or HTTPS.', 'error');
          return null;
        }
        if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== 'function') {
          return 'unavailable';
        }
        try {
          if (navigator.permissions && navigator.permissions.query) {
            const perm = await navigator.permissions.query({ name: 'microphone' });
            if (perm && perm.state === 'denied') {
              showVoiceStatus('Microphone is blocked for this site. Click the site settings icon next to the address bar, set Microphone to Allow, and try again.', 'error');
              return null;
            }
          }
        } catch (e) { /* permissions API may not support microphone query */ }
        try {
          const box = $('nlEntryResult');
          if (box) box.innerHTML = '<p class="ai-note">Requesting microphone permission…</p>';
          return await navigator.mediaDevices.getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          });
        } catch (err) {
          const name = err && err.name;
          if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
            showVoiceStatus('Microphone permission denied. Click the site settings icon next to the address bar, allow Microphone, and try again.', 'error');
          } else if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
            showVoiceStatus('No microphone found. Connect or enable a microphone and try again.', 'error');
          } else if (name === 'NotReadableError' || name === 'TrackStartError') {
            showVoiceStatus('Microphone is in use by another app. Close it and try again.', 'error');
          } else {
            showVoiceStatus('Could not access microphone: ' + (err && err.message ? err.message : 'unknown error'), 'error');
          }
          return null;
        }
      };
      const startWhisperRecording = (stream) => {
        const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
        const chosenMime = (typeof MediaRecorder.isTypeSupported === 'function')
          ? (candidates.find((t) => MediaRecorder.isTypeSupported(t)) || '')
          : '';
        const recorder = chosenMime ? new MediaRecorder(stream, { mimeType: chosenMime }) : new MediaRecorder(stream);
        mediaStream = stream;
        mediaRecorder = recorder;
        audioChunks = [];
        draftOnStop = true;
        originalPlaceholder = inp ? inp.placeholder : '';
        recorder.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) audioChunks.push(ev.data);
        };
        recorder.onerror = (ev) => {
          clearTimer();
          releaseStream();
          mediaRecorder = null;
          isStarting = false;
          setVoiceUi(false);
          if (inp) inp.placeholder = originalPlaceholder;
          showVoiceStatus('Recording failed: ' + ((ev && ev.error && ev.error.message) || 'unknown error'), 'error');
        };
        recorder.onstop = async () => {
          clearTimer();
          recStartedAt = 0;
          const mimeType = recorder.mimeType || chosenMime || 'audio/webm';
          const blob = new Blob(audioChunks, { type: mimeType });
          audioChunks = [];
          mediaRecorder = null;
          releaseStream();
          if (inp) inp.placeholder = originalPlaceholder;
          if (!blob.size) {
            setVoiceUi(false);
            showVoiceStatus('Didn’t catch any audio — click Voice and try again.', 'info');
            return;
          }
          isTranscribing = true;
          setVoiceUi(false, 'Transcribing…');
          const box = $('nlEntryResult');
          if (box) box.innerHTML = `<p class="ai-note ai-progress"><span class="ai-spinner"></span><span>Transcribing locally with Whisper (${esc(whisperStatus.model || 'base')})…</span></p>`;
          try {
            const audioBase64 = await blobToBase64(blob);
            const j = await post('/api/ai/transcribe', { audio_base64: audioBase64, mime_type: mimeType });
            const text = normalizeSpokenText(j && j.transcript);
            isTranscribing = false;
            setVoiceUi(false);
            if (!text) {
              showVoiceStatus('No speech detected in the recording — try speaking closer to the mic.', 'info');
              return;
            }
            if (inp) inp.value = text;
            if (draftOnStop) draftFromText(text);
          } catch (err) {
            isTranscribing = false;
            setVoiceUi(false);
            showVoiceStatus(err && err.message ? err.message : 'Local transcription failed.', 'error');
          }
        };
        recorder.start(250);
        isStarting = false;
        recStartedAt = Date.now();
        clearTimer();
        timerId = setInterval(() => { if (isListening) setVoiceUi(true); }, 1000);
        setVoiceUi(true);
        if (inp) inp.placeholder = 'Recording… speak your full entry';
        const box = $('nlEntryResult');
        if (box) box.innerHTML = `<p class="ai-note">Recording locally (Whisper ${esc(whisperStatus.model || 'base')}) — speak your full entry, then click <strong>Stop listening</strong>.</p>`;
      };
      voice.addEventListener('click', async () => {
        if (isTranscribing) return;
        if (isListening || (mediaRecorder && mediaRecorder.state !== 'inactive')) {
          stopVoiceIfActive(true);
          return;
        }
        if (isStarting) return;
        isStarting = true;

        const useWhisper = !!(whisperStatus.available && typeof window.MediaRecorder === 'function');
        const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
        if (!useWhisper && !SR) {
          isStarting = false;
          showVoiceStatus('Voice input is not supported in this browser. Use Chrome or Edge, or type the entry.', 'info');
          return;
        }

        const stream = await requestMicStream();
        if (stream === null) {
          isStarting = false;
          return;
        }

        if (useWhisper && stream !== 'unavailable') {
          try {
            startWhisperRecording(stream);
            return;
          } catch (err) {
            releaseStream();
            if (!SR) {
              isStarting = false;
              setVoiceUi(false);
              showVoiceStatus('Could not start recording: ' + (err && err.message ? err.message : 'unknown error'), 'error');
              return;
            }
          }
        } else if (stream && stream !== 'unavailable') {
          stream.getTracks().forEach((t) => t.stop());
        }

        if (!SR) {
          isStarting = false;
          showVoiceStatus('Voice input is not available on this browser.', 'error');
          return;
        }
        userStopped = false;
        draftOnStop = true;
        hadError = false;
        finalTranscript = '';
        latestInterim = '';
        originalPlaceholder = inp ? inp.placeholder : '';
        if (inp) inp.value = '';
        try {
          startRecognizer(SR);
        } catch (err) {
          isStarting = false;
          hadError = true;
          setVoiceUi(false);
          activeRec = null;
          showVoiceStatus('Could not start microphone: ' + (err && err.message ? err.message : 'unknown error'), 'error');
        }
      });
    }
  }

  // ---------------------------------------------------------- copilot
  function openCopilot() {
    const bd = $('copilotBackdrop'); if (!bd) return;
    if (!TB().state?.authenticated || document.querySelector('#quickJump[open], [aria-modal=true]:not(.hidden), .tb-nav-open')) return;
    if (!bd.open) bd.showModal();
    const inp = $('copilotInput'); if (inp) { inp.focus(); inp.select(); }
  }
  function closeCopilot() { $('copilotBackdrop')?.close(); }
  let copilotAbort = null;
  async function askCopilot(q) {
    const box = $('copilotAnswer'); if (!box || !q.trim()) return;
    if (copilotAbort) copilotAbort.abort();
    const request = new AbortController();
    copilotAbort = request;
    $('copilotSuggestions').classList.add('hidden');
    const started = Date.now();
    box.scrollTop = 0;
    box.replaceChildren(clone('copilotProgress'));
    const tick = setInterval(() => { const e = box.querySelector('[data-ai-elapsed]');
      if (e) e.textContent = Math.round((Date.now() - started) / 1000) + 's'; }, 500);
    const rid = newRequestId();
    const cancelBtn = box.querySelector('[data-ai-cancel]');
    if (cancelBtn) cancelBtn.addEventListener('click', () => { cancelServer(rid); request.abort(); });
    try {
      const j = await post('/api/ai/copilot', { query: q, client: client(), cloud_consent: cloudConsent(), request_id: rid }, request.signal);
      clearInterval(tick);
      if (request !== copilotAbort) return;
      let html = `<p class="ai-answer ${j.intent === 'cant_answer' ? 'ai-cant' : ''}">${esc(j.answer)}</p>`
        + (j.scope ? `<p class="ai-scope">Scope: ${esc(j.scope)}</p>` : '');
      if (j.voucher) html += voucherHtml(j.voucher, j.confidence, j.reasons, j.flags, j.confidence_basis);
      box.innerHTML = html;
      for (const row of j.rows || []) {
        const button = clone('copilotRow');
        button.dataset.aiRoute = row.route || '#/stuck-money';
        button.querySelector('strong').textContent = [row.counterparty, row.client].filter(Boolean).join(' · ');
        button.querySelector('small').textContent = [row.source, row.reference].filter(Boolean).join(' ');
        button.querySelector('[data-amount]').textContent = inr(row.amount);
        box.append(button);
      }
      if (j.route && j.intent !== 'create_entry') {
        const button = clone('copilotRoute');
        button.dataset.aiRoute = j.route;
        box.append(button);
      }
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
        setTimeout(() => { if ($('copilotBackdrop').open && request === copilotAbort) box.querySelector('[data-ai-route]')?.click(); }, 350);
      }
    } catch (e) { clearInterval(tick);
      if (request !== copilotAbort) return;
      box.innerHTML = e.name === 'AbortError'
        ? '<p class="ai-note">Cancelled — nothing was sent.</p>'
        : `<p class="ai-flag">${esc(e.message)}</p>`; }
  }
  function initCopilot() {
    const sugg = ['Show money to recover', 'GST blockers', 'Why is the top item critical?',
      'Draft chases for critical items', 'Paid rent 45000 from HDFC yesterday', 'Open agent inbox'];
    const box = $('copilotSuggestions');
    for (const question of sugg) {
      const button = clone('suggestion');
      button.querySelector('span').textContent = question;
      button.addEventListener('click', () => {
        $('copilotInput').value = question;
        askCopilot(question);
      });
      box.append(button);
    }
    $('btnBriefAsk').addEventListener('click', openCopilot);
    $('copilotForm').addEventListener('submit', event => {
      event.preventDefault();
      askCopilot($('copilotInput').value);
    });
    const btn = $('btnCopilot');
    if (btn) btn.addEventListener('click', openCopilot);
    const bd = $('copilotBackdrop');
    bd.addEventListener('click', (e) => {
      if (e.target !== bd) return;
      const rect = bd.getBoundingClientRect();
      if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) closeCopilot();
    });
    const closeBtn = $('btnCopilotClose'); if (closeBtn) closeBtn.addEventListener('click', closeCopilot);
    const inp = $('copilotInput');
    inp.addEventListener('input', () => {
      if (!inp.value.trim()) {
        copilotAbort?.abort();
        copilotAbort = null;
        $('copilotAnswer').replaceChildren();
        box.classList.remove('hidden');
      }
    });
    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'k' && TB().state?.authenticated) {
        e.preventDefault();
        openCopilot();
        return;
      }
      if (bd.open || e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
      // Agent inbox keyboard: J/K move, A approve, R reject (not while typing)
      const view = $('viewAgentInbox');
      if (!view || view.classList.contains('hidden')) return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) || document.querySelector('dialog[open], [aria-modal=true]:not(.hidden)')) return;
      const cards = [...view.querySelectorAll('[data-action-id]:not(.decided):not(.hidden)')];
      if (!cards.length) return;
      let idx = cards.indexOf(document.activeElement);
      const key = e.key.toLowerCase();
      if (key === 'j' || key === 'k') {
        idx = key === 'j' ? Math.min(cards.length - 1, idx + 1) : Math.max(0, idx - 1);
        cards[idx].scrollIntoView({ block: 'nearest' }); cards[idx].focus();
      } else if ((key === 'a' || key === 'r') && idx >= 0) {
        const btn = cards[idx].querySelector(`[data-ai-decide="${key === 'a' ? 'approved' : 'rejected'}"]`);
        if (btn) btn.click();
      }
    });
  }

  // ---------------------------------------------------------- agent inbox
  const clone = id => $(id).content.firstElementChild.cloneNode(true);
  let lastInbox = null;
  let inboxVersion = 0;
  async function loadAgentInbox() {
    const list = $('agentActionList'); if (!list) return;
    const version = ++inboxVersion;
    $('agentCards').replaceChildren();
    $('agentAudit').replaceChildren();
    $('agentLearned').replaceChildren();
    $('agentBriefLine').textContent = 'Review proposals before sending or posting.';
    $('btnResetDecisions').classList.add('hidden');
    $('btnBulkApprove').classList.add('hidden');
    $('agentPendingLabel').textContent = '';
    $('bulkNote').textContent = '';
    list.innerHTML = '<p class="ai-note">Agents are checking your clients…</p>';
    try {
      const j = await post('/api/ai/inbox', { client: client() });
      if (version !== inboxVersion) return;
      lastInbox = j;
      renderAgentInbox(j);
      updateBadge(j.pending_count);
      renderBrief(j.brief);
    } catch (e) { if (version === inboxVersion) list.innerHTML = `<p class="ai-flag">${esc(e.message)}</p>`; }
  }
  function updateBadge(n) {
    const b = $('agentNavBadge'); if (!b) return;
    b.textContent = n || ''; b.classList.toggle('hidden', !n);
  }
  function renderBrief(brief) {
    const elx = $('homeAgentBrief'); if (!elx || !brief) return;
    elx.classList.remove('hidden');
    $('homeBriefText').textContent = brief.headline;
  }

  function renderAgentInbox(j) {
    const list = $('agentActionList');
    const pending = (j.actions || []).filter(a => a.status === 'pending');
    const decided = (j.actions || []).filter(a => a.status !== 'pending');
    const eligible = pending.filter(a => a.bulk_eligible);
    const excluded = pending.filter(a => a.confidence >= 85 && !a.bulk_eligible).length;
    $('agentModeNote').textContent = j.mode?.label || '';
    $('agentBriefLine').textContent = j.brief?.headline || 'Review each proposal before sending or posting.';
    $('bulkNote').textContent = excluded
      ? `${excluded} high-confidence ${excluded === 1 ? 'item needs' : 'items need'} individual review because of the amount, draft or assumptions.` : '';
    const bulk = $('btnBulkApprove');
    bulk.disabled = false;
    bulk.textContent = `Approve ${eligible.length} high-confidence (≥85%)`;
    bulk.onclick = () => runInboxAction(bulk, '/api/ai/decide-bulk', {
      ids: eligible.map(a => a.id), decision: 'approved',
    });
    const reset = $('btnResetDecisions');
    reset.classList.toggle('hidden', !TB().state?.isDemo);
    reset.onclick = () => runInboxAction(reset, '/api/ai/reset-decisions', {});

    const cards = pending.map(decisionCard);
    const empty = document.createElement('p');
    empty.className = 'rounded-xl border border-dashed border-zinc-400 p-8 text-center text-sm';
    list.replaceChildren(...cards, empty);
    if (decided.length) {
      const history = document.createElement('details');
      const summary = document.createElement('summary');
      summary.className = 'cursor-pointer py-3 font-semibold';
      summary.textContent = `${decided.length} decided`;
      history.append(summary, ...decided.map(decisionCard));
      list.append(history);
    }
    const filters = $('agentCards');
    const agents = [{key: '', label: 'All agents', pending: pending.length}, ...(j.agents || [])];
    filters.replaceChildren(...agents.map(agent => {
      const button = clone('agentFilter');
      button.querySelector('[data-label]').textContent = agent.label;
      button.querySelector('[data-count]').textContent = agent.pending;
      button.title = agent.does || 'Show all pending decisions';
      button.onclick = () => {
        for (const item of filters.children) item.setAttribute('aria-pressed', String(item === button));
        cards.forEach((card, i) => card.classList.toggle('hidden', !!agent.key && pending[i].agent !== agent.key));
        $('agentPendingLabel').textContent = agent.key ? `${agent.label} · ${agent.pending} pending`
          : pending.length ? `${pending.length} pending · ${inr(j.pending_amount)} at stake` : 'All decisions cleared';
        empty.textContent = agent.empty_reason || 'Nothing waiting. New proposals appear as imports and deadlines change.';
        empty.classList.toggle('hidden', agent.pending > 0);
        // Never offer a bulk decision for cards hidden by a filter.
        bulk.classList.toggle('hidden', !!agent.key || !eligible.length);
        $('bulkNote').classList.toggle('hidden', !!agent.key);
      };
      return button;
    }));
    filters.firstElementChild.click();
    const learned = $('agentLearned');
    if (learned) {
      learned.textContent = j.learned?.length ? 'Learned from your approvals' : 'No learned rules yet.';
      for (const rule of j.learned || []) {
        const row = document.createElement('p');
        const undo = clone('undoLearned');
        undo.onclick = () => runInboxAction(undo, '/api/ai/unlearn', { pattern: rule.pattern });
        row.append(`“${rule.pattern}” → ${rule.ledger} `, undo);
        learned.append(row);
      }
    }
    const audit = $('agentAudit');
    if (audit) audit.innerHTML = (j.audit || []).length
      ? '<h4>Audit trail</h4>' + j.audit.slice(0, 12).map((a) =>
          `<p class="ai-audit-row"><span>${esc(String(a.at).replace('T', ' '))}</span> ${esc(a.action)} — ${esc(a.detail)}</p>`).join('')
      : '';
  }
  async function runInboxAction(button, path, body) {
    button.disabled = true;
    try {
      const result = await post(path, body);
      TB().showToast?.(result.message, 'success');
      await loadAgentInbox();
    } catch (error) { TB().showToast?.(error.message, 'error'); }
    finally { button.disabled = false; }
  }

  function decisionCard(a) {
    const card = clone('decision');
    const decided = a.status !== 'pending';
    const set = (key, value) => {
      const node = card.querySelector(`[data-${key}]`);
      node.textContent = value;
      return node;
    };
    card.dataset.actionId = a.id;
    card.classList.toggle('decided', decided);
    set('agent-label', a.agent_label);
    const badge = set('priority', a.priority_bucket);
    const color = a.priority_bucket === 'critical' ? 'bg-rose-50 text-rose-800'
      : a.priority_bucket === 'high' ? 'bg-amber-50 text-amber-900' : 'bg-sky-50 text-sky-900';
    badge.classList.add(...color.split(' '));
    set('confidence', `${a.confidence}% confident`);
    set('amount', inr(a.amount));
    set('title', a.title.replace(' — ' + inr(a.amount), ''));
    set('client', a.client || '');
    set('reason', a.reason);
    set('why', [a.why_ranked, a.source_label, a.reference].filter(Boolean).join(' · '));
    set('basis', (a.confidence_basis || []).join(' · '));
    if (a.draft) {
      card.querySelector('textarea').value = a.draft;
      card.querySelector('textarea').readOnly = decided;
      card.querySelector('[data-ai-decide] span').textContent = 'Approve draft';
    } else {
      card.querySelector('[data-draft]').remove();
      card.querySelector('[data-ai-copy]').remove();
    }
    if (decided) {
      card.querySelector('[data-actions]').remove();
      set('status', `${a.status} — recorded in the audit trail. Nothing was sent automatically.`);
    } else {
      card.querySelector('[data-desk]').href = a.route;
      card.querySelectorAll('[data-ai-decide]').forEach(button => button.onclick = () => decide(button));
    }
    return card;
  }
  async function decide(btn) {
    const card = btn.closest('[data-action-id]'); if (!card) return;
    const id = card.dataset.actionId;
    const draftEl = card.querySelector('textarea');
    const decisions = card.querySelectorAll('[data-ai-decide]');
    decisions.forEach(button => button.disabled = true);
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
    } catch (e) { decisions.forEach(button => button.disabled = false); TB().showToast?.(e.message, 'error'); }
  }
  document.addEventListener('click', async (e) => {
    const copy = e.target.closest('[data-ai-copy]');
    if (!copy) return;
    const card = copy.closest('[data-action-id]');
    const draft = card && card.querySelector('textarea');
    if (draft) {
      try { await navigator.clipboard.writeText(draft.value); }
      catch {
        draft.closest('details').open = true;
        draft.select();
        TB().showToast?.('Copy the selected draft using your keyboard.', 'info');
        return;
      }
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
    const note = document.getElementById('cloudConsentNote');
    if (note && mode.cloud) note.textContent = mode.cloud.admin_consent
      ? ' Administrator consent is ON — your tick here is still required; unticking always stops sending.'
      : ' Administrator consent is OFF — nothing is sent even if you tick this box.';
    const steps = $('aiEngineSteps');
    if (steps && mode.setup) {
      steps.innerHTML = `<div><h4>How processing works</h4><ol>${(mode.setup.steps||[]).map((x) => `<li>${esc(x)}</li>`).join('')}</ol></div>`;
    }
  }
  function initEngineCard() {
    const cloud = $('cloudConsent');
    if (cloud) {
      cloud.checked = sessionStorage.getItem('tb_cloud_consent') === '1';
      const sync = () => { ['cloudConsentA','cloudConsentB'].forEach((id) => { const el = $(id); if (el) { el.checked = cloud.checked; el.dispatchEvent(new Event('change')); } }); };
      cloud.addEventListener('change', () => { if (cloud.checked) sessionStorage.setItem('tb_cloud_consent','1'); else sessionStorage.removeItem('tb_cloud_consent'); sync(); });
      if (cloud.checked) setTimeout(sync, 0);
    }
    const consent = $('cloudConsentA');
    if (consent) {
      consent.checked = sessionStorage.getItem('tb_cloud_consent_a') === '1';
      consent.addEventListener('change', () => {
        if (consent.checked) sessionStorage.setItem('tb_cloud_consent_a', '1');
        else sessionStorage.removeItem('tb_cloud_consent_a');
        if (TB().showToast) TB().showToast(consent.checked
          ? 'Cloud AI consent on for this session — typed sentences may go to a cloud AI provider (administrator consent must also be on).'
          : 'Cloud AI consent off — nothing will be sent, even if administrator consent is on.', 'info');
      });
    }
    const orConsent = $('cloudConsentB');
    if (orConsent) {
      orConsent.checked = sessionStorage.getItem('tb_cloud_consent_b') === '1';
      orConsent.addEventListener('change', () => {
        if (orConsent.checked) sessionStorage.setItem('tb_cloud_consent_b', '1');
        else sessionStorage.removeItem('tb_cloud_consent_b');
        if (TB().showToast) TB().showToast(orConsent.checked
          ? 'Cloud AI consent on for this session — typed sentences may go to a cloud AI provider (administrator consent must also be on).'
          : 'Cloud AI consent off — nothing will be sent, even if administrator consent is on.', 'info');
      });
    }
    const pill = $('aiEnginePill');
    if (pill) pill.addEventListener('click', () => {
      if (TB().switchSuiteTab) TB().switchSuiteTab('bridge');
      setTimeout(() => { const card = $('aiEngineCard');
        if (card) {
          card.open = true;
          card.scrollIntoView({behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth', block:'center'});
        } }, 80);
    });
    const btn = $('btnEngineTest');
    if (btn) btn.addEventListener('click', async () => {
      btn.disabled = true; btn.textContent = 'Testing…';
      try {
        const j = await post('/api/ai/engine-test', { cloud_consent: cloudConsent() });
        const r = $('aiEngineResult'); if (r) r.textContent = j.message;
        renderEngine(j.engine && { ...j.engine, setup: (j.engine || {}).setup });
      } catch (e) {
        const r = $('aiEngineResult'); if (r) r.textContent = e.message;
      }
      btn.disabled = false; btn.textContent = 'Test connection';
    });
  }
  let statusVersion = 0;
  async function refreshStatus() {
    const version = ++statusVersion;
    try {
      const j = await post('/api/ai/status', { client: client() });
      if (statusVersion !== version) return;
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
    // Deep links are handled after the session has started.
    const params = new URLSearchParams(window.location.search);
    if (params.get('demo')) setTimeout(() => { const b = $('btnDemoEntry'); if (b) b.click(); }, 400);
    const deepDelay = params.get('demo') ? 2200 : 900;
    if (params.get('ask')) setTimeout(() => { openCopilot(); const i = $('copilotInput'); if (i) i.value = params.get('ask'); askCopilot(params.get('ask')); }, deepDelay);
    if (params.get('nl')) setTimeout(() => { const i = $('nlEntryInput'); if (i) i.value = params.get('nl'); draftFromText(params.get('nl')); }, deepDelay);
  }

  function clearSession() {
    ++statusVersion;
    ++inboxVersion;
    lastInbox = null;
    $('agentActionList').replaceChildren();
    $('agentAudit').replaceChildren();
    $('agentLearned').replaceChildren();
    $('homeAgentBrief').classList.add('hidden');
    updateBadge(0);
    closeCopilot();
    $('copilotInput').value = '';
    $('copilotInput').dispatchEvent(new Event('input'));
    $('copilotMode').textContent = 'Answers use your workspace data. You review each draft before posting.';
  }

  function onClientChange() {
    clearSession();
    if (TB().suiteState.activeSuite === 'agentinbox') loadAgentInbox();
    refreshStatus();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  window.TBAI = { loadAgentInbox, loadInboxStrip, refreshClientMaster, openCopilot,
                  draftFromText, refreshStatus, onClientChange, clearSession };
})();
