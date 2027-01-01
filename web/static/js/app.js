/**
 * TallyBridge AI — Frontend Controller
 * Reactive client application managing document ingestion, live voucher staging, and Tally XML posting.
 */

(function () {
  'use strict';

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  // Dates are DD/MM/YYYY everywhere user-visible (Indian convention),
  // regardless of browser locale. Internal values stay YYYYMMDD/ISO.
  function fmtDDMMYYYY(value) {
    if (!value) return '—';
    const str = String(value).trim();
    let m = str.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (m) return `${m[3]}/${m[2]}/${m[1]}`;
    m = str.match(/^(\d{4})(\d{2})(\d{2})$/);
    if (m) return `${m[3]}/${m[2]}/${m[1]}`;
    m = str.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    if (m) return str;
    const d = new Date(str);
    if (!Number.isNaN(d.getTime())) {
      const dd = String(d.getDate()).padStart(2, '0');
      const mm = String(d.getMonth() + 1).padStart(2, '0');
      return `${dd}/${mm}/${d.getFullYear()}`;
    }
    return str;
  }
  function fmtDDMMYYYYTime(value) {
    if (!value) return '—';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return fmtDDMMYYYY(value);
    // Always IST (Asia/Kolkata), whatever the browser timezone is —
    // ledger/queue/pairing times shown in UTC misled users (R3).
    try {
      const parts = {};
      new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Asia/Kolkata', day: '2-digit', month: '2-digit',
        year: 'numeric', hour: '2-digit', minute: '2-digit',
        hourCycle: 'h23',
      }).formatToParts(d).forEach(p => { parts[p.type] = p.value; });
      return `${parts.day}/${parts.month}/${parts.year} ` +
        `${parts.hour}:${parts.minute} IST`;
    } catch (err) {
      const hh = String(d.getHours()).padStart(2, '0');
      const mi = String(d.getMinutes()).padStart(2, '0');
      const dd = String(d.getDate()).padStart(2, '0');
      const mm = String(d.getMonth() + 1).padStart(2, '0');
      return `${dd}/${mm}/${d.getFullYear()} ${hh}:${mi}`;
    }
  }
  function creditWord(n) { return Number(n) === 1 ? 'credit' : 'credits'; }
  function voucherWord(n) { return Number(n) === 1 ? 'voucher' : 'vouchers'; }
  function ledgerWord(n) { return Number(n) === 1 ? 'ledger' : 'ledgers'; }
  // Defence in depth for old ledger rows: never show gateway URLs,
  // IPs, ports or XML-server jargon in a refund memo.
  function userSafeMemo(memo) {
    const text = String(memo || '');
    if (/cannot connect|not reachable|connection refused/i.test(text)) {
      return 'TallyPrime was not reachable on the connector PC — ' +
        'nothing was posted.';
    }
    return text
      .replace(/https?:\/\/\S+/gi, '')
      .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b/g, '')
      .replace(/\blocalhost(?::\d+)?\b/gi, '')
      .replace(/\bXML Server\b/gi, 'Tally')
      .replace(/\bport \d+\b/gi, '')
      .replace(/\s{2,}/g, ' ').trim();
  }
  function supportNote(support) {
    if (!support) return 'No support channel published yet (pre-launch placeholder): there is no human support email/phone today, payments are not live, and credit grants come only from your workspace administrator.';
    return support.published
      ? 'Support: ' + support.email + '. ' + (support.note || '')
      : support.label + '. ' + (support.note || '');
  }
  let accountPanelTimer = null;
  function deviceId() {
    try {
      let id = window.localStorage.getItem('tb_device_id');
      if (!id) {
        id = 'dev_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
        window.localStorage.setItem('tb_device_id', id);
      }
      return id;
    } catch (err) { return ''; }
  }
  function parseDDMMYYYY(str) {
    const m = String(str || '').trim().match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
    if (!m) return null;
    const dd = m[1].padStart(2, '0'); const mm = m[2].padStart(2, '0');
    if (Number(dd) < 1 || Number(dd) > 31 || Number(mm) < 1 || Number(mm) > 12) return null;
    return `${m[3]}${mm}${dd}`;
  }
  function userSafeMailNote(verification) {
    if (!verification) return '';
    return verification.email_sent
      ? ' Verification email sent — check your inbox.'
      : ' No verification email was sent just now; you can still sign in and resend it later from Account security.';
  }

  const scrollBehavior = () => matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';

  // Global State
  const state = {
    localMode: false,
    connector: null,
    creditBalance: null,
    currentStep: 1,
    tallyOnline: false,
    isMock: true,
    companyOpen: true,
    noCompanyWarned: false,
    tallyEndpoint: '',
    companyName: 'Primary Company',
    knownMasters: [],
    currentFilename: '',
    vouchers: [],
    activeFilter: 'ALL',
    searchQuery: '',
    voucherStatusTab: 'pending',
    compactList: false,
    compactLimit: 100,
    expandedIndex: null,
    lastIngestionResult: null,
    ocrEngine: 'local',
    fileAccount: null,
    authenticated: false,
    user: null,
    account: null,
    googleClientId: '',
    demoAllowed: false,
    userHistory: [],
    userHistoryCounts: { all: 0, pdf: 0, image: 0, excel: 0, csv: 0, other: 0 },
    historyFilter: 'all',
  };

  // DOM Elements
  const el = {
    // Nav & Status
    statusDot: document.getElementById('statusDot'),
    statusEndpoint: document.getElementById('statusEndpoint'),
    statusCompany: document.getElementById('statusCompany'),
    companySelect: document.getElementById('companySelect'),
    btnThemeToggle: document.getElementById('btnThemeToggle'),
    themeToggleText: document.getElementById('themeToggleText'),
    engineBtnLocal: document.getElementById('engineBtnLocal'),
    engineBtnLlm: document.getElementById('engineBtnLlm'),
    step1: document.getElementById('stepIndicator1'),
    step2: document.getElementById('stepIndicator2'),
    step3: document.getElementById('stepIndicator3'),

    // Views & Auth
    viewAuth: document.getElementById('viewAuth'),
    userMenuWrap: document.getElementById('userMenuWrap'),
    userProfilePill: document.getElementById('userProfilePill'),
    userProfileDropdown: document.getElementById('userProfileDropdown'),
    btnMenuProfile: document.getElementById('btnMenuProfile'),
    btnMenuHistory: document.getElementById('btnMenuHistory'),
    userAvatar: document.getElementById('userAvatar'),
    userAvatarFallback: document.getElementById('userAvatarFallback'),
    userNameLabel: document.getElementById('userNameLabel'),
    userEmailLabel: document.getElementById('userEmailLabel'),
    dropdownAvatar: document.getElementById('dropdownAvatar'),
    dropdownAvatarFallback: document.getElementById('dropdownAvatarFallback'),
    dropdownUserName: document.getElementById('dropdownUserName'),
    dropdownUserEmail: document.getElementById('dropdownUserEmail'),
    btnLogout: document.getElementById('btnLogout'),
    viewProfile: document.getElementById('viewProfile'),
    profilePageBody: document.getElementById('profilePageBody'),
    btnBackFromProfile: document.getElementById('btnBackFromProfile'),
    viewHistory: document.getElementById('viewHistory'),
    historyTypeTabs: document.getElementById('historyTypeTabs'),
    historyTableBody: document.getElementById('historyTableBody'),
    btnBackFromHistory: document.getElementById('btnBackFromHistory'),
    btnClearHistory: document.getElementById('btnClearHistory'),
    histCountAll: document.getElementById('histCountAll'),
    histCountPdf: document.getElementById('histCountPdf'),
    histCountImage: document.getElementById('histCountImage'),
    histCountExcel: document.getElementById('histCountExcel'),
    histCountCsv: document.getElementById('histCountCsv'),
    histStatAll: document.getElementById('histStatAll'),
    histStatPdf: document.getElementById('histStatPdf'),
    histStatImage: document.getElementById('histStatImage'),
    histStatExcel: document.getElementById('histStatExcel'),
    histStatCsv: document.getElementById('histStatCsv'),
    authErrorBanner: document.getElementById('authErrorBanner'),
    btnGoogleSignIn: document.getElementById('btnGoogleSignIn'),
    viewUpload: document.getElementById('viewUpload'),
    resumeDraftBanner: document.getElementById('resumeDraftBanner'),
    resumeDraftTitle: document.getElementById('resumeDraftTitle'),
    resumeDraftSub: document.getElementById('resumeDraftSub'),
    btnResumeDraft: document.getElementById('btnResumeDraft'),
    btnDiscardDraft: document.getElementById('btnDiscardDraft'),
    viewReview: document.getElementById('viewReview'),
    dropZone: document.getElementById('dropZone'),
    fileInput: document.getElementById('fileInput'),
    pdfPassword: document.getElementById('pdfPassword'),

    // Parsing Overlay
    parsingOverlay: document.getElementById('parsingOverlay'),
    parsingTitle: document.getElementById('parsingTitle'),
    parsingFilename: document.getElementById('parsingFilename'),
    stepParse1: document.getElementById('stepParse1'),
    stepParse2: document.getElementById('stepParse2'),
    stepParse3: document.getElementById('stepParse3'),
    stepParse4: document.getElementById('stepParse4'),

    // Review HUD
    btnBackToUpload: document.getElementById('btnBackToUpload'),
    currentDocFilename: document.getElementById('currentDocFilename'),
    hudEngineBadge: document.getElementById('hudEngineBadge'),
    hudVouchersCount: document.getElementById('hudVouchersCount'),
    hudTotalDr: document.getElementById('hudTotalDr'),
    hudTotalCr: document.getElementById('hudTotalCr'),
    hudBalanceBadge: document.getElementById('hudBalanceBadge'),
    btnAddVoucher: document.getElementById('btnAddVoucher'),
    btnAutoBalanceAll: document.getElementById('btnAutoBalanceAll'),
    btnExportExcel: document.getElementById('btnExportExcel'),

    // File-Level Tally Account Bar
    fileAccountBar: document.getElementById('fileAccountBar'),
    fileAccountSub: document.getElementById('fileAccountSub'),
    fileAccountInput: document.getElementById('fileAccountInput'),
    fileAccountStatusRow: document.getElementById('fileAccountStatusRow'),
    btnFileAccountToggleMode: document.getElementById('btnFileAccountToggleMode'),

    // Filter & Search
    filterSearchInput: document.getElementById('filterSearchInput'),
    voucherTypeFilterTabs: document.getElementById('voucherTypeFilterTabs'),
    vouchersList: document.getElementById('vouchersList'),

    // Commit Footer
    checkIsOptional: document.getElementById('checkIsOptional'),
    checkAutoCreateMasters: document.getElementById('checkAutoCreateMasters'),
    btnCommitToTally: document.getElementById('btnCommitToTally'),
    btnCommitText: document.getElementById('btnCommitText'),
    commitCountLabel: document.getElementById('commitCountLabel'),
    tabPending: document.getElementById('tabPending'),
    tabCompleted: document.getElementById('tabCompleted'),
    pendingCount: document.getElementById('pendingCount'),
    completedCount: document.getElementById('completedCount'),
    selectionBar: document.getElementById('selectionBar'),
    checkSelectAllReady: document.getElementById('checkSelectAllReady'),
    selectionSummary: document.getElementById('selectionSummary'),
    selectionNote: document.getElementById('selectionNote'),
    btnClearSelection: document.getElementById('btnClearSelection'),

    // Results Modal
    resultsModal: document.getElementById('resultsModal'),
    resultsBadgeIcon: document.getElementById('resultsBadgeIcon'),
    resultsModalTitle: document.getElementById('resultsModalTitle'),
    resultsModalSubtitle: document.getElementById('resultsModalSubtitle'),
    btnCloseResultsModal: document.getElementById('btnCloseResultsModal'),
    resSuccessCount: document.getElementById('resSuccessCount'),
    resMastersCount: document.getElementById('resMastersCount'),
    resModeBadge: document.getElementById('resModeBadge'),
    resFailCount: document.getElementById('resFailCount'),
    resultsTableBody: document.getElementById('resultsTableBody'),
    btnReviewFailed: document.getElementById('btnReviewFailed'),
    btnDownloadAuditLog: document.getElementById('btnDownloadAuditLog'),
    btnFinishProcess: document.getElementById('btnFinishProcess'),

    // Toast & Autocomplete Portal
    toastContainer: document.getElementById('toastContainer'),
    autocompletePortal: document.getElementById('autocompletePortal'),
  };

  // ==========================================================================
  // INITIALIZATION & TALLY STATUS
  // ==========================================================================
  function renderCreditsPill() {
    const pill = document.getElementById('creditsPill');
    if (!pill) return;
    const show = state.authenticated && state.account
      && state.account.registered && !state.isDemo;
    pill.classList.toggle('hidden', !show);
    if (show) {
      const bal = state.account.credit_balance;
      state.creditBalance = bal;
      pill.textContent = `Credits: ${bal}`;
      pill.title = `${bal} ${creditWord(bal)} · parsing and review included · 1 credit per voucher posted to Tally`;
    }
    const preview = document.getElementById('uploadCostPreview');
    if (preview) {
      preview.textContent = show
        ? `Parsing is included — no credit is charged for this upload. Balance ${state.account.credit_balance} ${creditWord(state.account.credit_balance)}; posting costs 1 credit per voucher.`
        : (state.isDemo ? 'Demo — no credits are charged.' : '');
    }
    const fr = document.getElementById('firstRunCredits');
    if (fr && show) fr.textContent = `Balance in ${state.account.workspace_name || 'this workspace'}: ${state.account.credit_balance} ${creditWord(state.account.credit_balance)} · parsing and review included · 1 credit per voucher posted to Tally.`
      + (Number(state.account.credit_balance) <= 0
          && Array.isArray(state.account.workspaces)
          && state.account.workspaces.length > 1
        ? ' Additional workspaces start at 0 \u2014 the 100 starter credits are once per mailbox and are not shared between workspaces.'
        : '');
    const isZero = show && Number(state.account.credit_balance) <= 0;
    let zeroText = '';
    if (isZero) {
      const extraWs = Array.isArray(state.account.workspaces)
        && state.account.workspaces.length > 1;
      zeroText = (extraWs
        ? 'This workspace has 0 credits. Starter credits (100) are granted once per mailbox to your first workspace only \u2014 additional workspaces start at 0 and credits are not shared between workspaces. '
        : 'This workspace has 0 credits. ')
        + 'You can keep uploading, parsing and reviewing vouchers for free here. Posting to Tally needs credits in this workspace (1 per voucher). Payments are not live yet, so ask your administrator to grant credits to this workspace (support details: Support page).';
    }
    document.querySelectorAll('.tb-zero-banner').forEach(zero => {
      zero.classList.toggle('hidden', !isZero);
      const zt = zero.querySelector('#zeroCreditsText, .tb-zero-text');
      if (zt && isZero) zt.textContent = zeroText;
    });
  }

  function applyLocalityCopy() {
    const local = Boolean(state.localMode);
    const wedge = document.getElementById('localityWedge');
    if (wedge) wedge.textContent = local
      ? 'Local-first: client files stay on your machine unless you explicitly choose Cloud.'
      : 'Hosted: documents you upload go to your workspace for processing with the Local engine — no cloud AI unless you explicitly consent — and posting reaches Tally only through the paired connector on your PC.';
    const badge = document.getElementById('engineLocalBadge');
    if (badge) badge.textContent = local ? 'OFFLINE' : 'NO CLOUD AI';
    const btn = document.getElementById('engineBtnLocal');
    if (btn) btn.title = local
      ? 'Processed on this computer — nothing sent out'
      : 'Local engine in your workspace — no cloud AI provider';
    const steps = document.getElementById('tallyWizardSteps');
    if (steps && local) steps.innerHTML =
      '<li><strong>Open TallyPrime</strong> on this computer and open your company.</li>' +
      '<li>In Tally, press <strong>F1 (Help) &rarr; Settings &rarr; Connectivity</strong>.</li>' +
      '<li>Set <strong>&ldquo;TallyPrime acts as&rdquo;</strong> to <strong>Server</strong>. Accept and restart Tally if asked.</li>' +
      '<li>Come back here and check the connection.</li>';
  }

  function renderFirstRunCta() {
    const box = document.getElementById('firstRunCta');
    if (!box) return;
    const acct = state.account;
    const show = state.authenticated && !state.isDemo && acct
      && acct.registered
      && (!((acct.companies || []).length)
          || !(acct.connector && acct.connector.paired));
    box.classList.toggle('hidden', !show);
    const homeEmpty = document.getElementById('homeEmpty');
    if (homeEmpty && show) homeEmpty.classList.add('hidden');
    if (!show) return;
    const text = document.getElementById('firstRunText');
    if (text) {
      text.textContent = (acct.companies || []).length
        ? `Company registered: ${acct.companies.join(', ')}. Next: pair the connector on the Tally PC, then upload your first document. Posting queues to your connector and lands as optional vouchers you approve in Tally.`
        : '1. Connect Tally: register your company and pair the connector on the Tally PC.  2. Upload your first document (bank statement, invoice, journal — any entry) and review the draft vouchers. Posting queues to your connector and lands as optional vouchers you approve in Tally.';
    }
    renderCreditsPill();
  }

  async function init() {
    applyTheme(document.documentElement.dataset.theme || 'dark');
    hideParsingOverlay();
    setupEventListeners();
    setupAuthEventListeners();
    await checkAuthSession();
    await fetchTallyStatus();
    setInterval(fetchTallyStatus, 8000);
  }

  function setupAuthEventListeners() {
    const params = new URLSearchParams(window.location.search);
    const authErr = params.get('auth_error');
    if (authErr && el.authErrorBanner) {
      el.authErrorBanner.textContent = authErr;
      el.authErrorBanner.classList.remove('hidden');
      window.history.replaceState({}, document.title, window.location.pathname);
    }
    if (el.btnGoogleSignIn) {
      el.btnGoogleSignIn.addEventListener('click', (e) => {
        if (state.oauthConfigured === false) {
          e.preventDefault();
          const gNote = document.getElementById('googleSignInNote');
          if (gNote) gNote.classList.remove('hidden');
          const email = document.getElementById('signinEmail');
          if (email) email.focus();
          return;
        }
        const isTauri = Boolean(window.__TAURI_INTERNALS__ || window.__TAURI__);
        if (!isTauri) {
          return; // Normal browser: follow /api/auth/google/login redirect
        }
        e.preventDefault();
        startDesktopGoogleAuth();
      });
    }
    if (el.btnLogout) {
      el.btnLogout.addEventListener('click', signOut);
    }
    const demoBtn = document.getElementById('btnDemoEntry');
    if (demoBtn) demoBtn.addEventListener('click', enterDemo);
    const about = document.getElementById('aboutTally');
    const story = document.getElementById('demoStory');
    story.addEventListener('toggle', () => {
      const image = story.querySelector('img');
      if (story.open && !image.src) image.src = matchMedia('(prefers-reduced-motion: reduce)').matches
        ? '/static/demo/frame-2-home.png' : image.dataset.src;
    });
    document.getElementById('btnAbout').addEventListener('click', () => about.showModal());
    document.getElementById('authTheme').addEventListener('click', toggleTheme);
    const reveal = document.getElementById('showPassword');
    reveal.addEventListener('click', () => {
      const input = document.getElementById('signinPassword');
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      reveal.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
      reveal.querySelectorAll('svg').forEach(icon => icon.classList.toggle('hidden'));
    });
    window.addEventListener('hashchange', () => {
      if (!state.authenticated) showAuthForm(true);
    });
    const signupForm = document.getElementById('signupForm');
    if (signupForm) signupForm.addEventListener('submit', submitSignup);
    const signinForm = document.getElementById('signinForm');
    if (signinForm) signinForm.addEventListener('submit', submitEmailSignIn);
    const resetForm = document.getElementById('resetForm');
    if (resetForm) resetForm.addEventListener('submit', submitResetPassword);
    const forgotBtn = document.getElementById('btnForgot');
    if (forgotBtn) forgotBtn.addEventListener('click', () => requestAuthMail('reset'));
    const resendBtn = document.getElementById('btnResendVerify');
    if (resendBtn) resendBtn.addEventListener('click', () => {
      about.close();
      requestAuthMail('verify');
      document.getElementById('signinEmail').focus();
    });
    // If the operator has switched payments live, say so plainly
    // instead of leaving the not-live placeholder copy up.
    fetch('/api/platform/plans').then(r => r.json()).then(plans => {
      if (!plans || !plans.payments_live) return;
      const note = document.getElementById('pricingLiveNote');
      if (note) note.innerHTML = '<strong>Checkout is live.</strong> ' +
        'Starter credits are free; paid credits are added only after ' +
        'the payment provider confirms. 1 credit per voucher posted, ' +
        'parsing included.';
      document.querySelectorAll('[data-checkout]').forEach(btn => {
        btn.textContent = btn.textContent.replace(' — payments not live', '');
      });
    }).catch(() => {});
    document.querySelectorAll('[data-checkout]').forEach(btn => {
      btn.addEventListener('click', () =>
        checkout(btn.getAttribute('data-checkout'),
                 document.getElementById('checkoutStatus')));
    });
    const menuCredits = document.getElementById('btnMenuCredits');
    if (menuCredits) menuCredits.addEventListener('click', () => openAccountPanel('credits'));
    const menuConnector = document.getElementById('btnMenuConnector');
    if (menuConnector) menuConnector.addEventListener('click', () => openAccountPanel('connector'));
    const menuSecurity = document.getElementById('btnMenuSecurity');
    if (menuSecurity) menuSecurity.addEventListener('click', () => openAccountPanel('security'));
    const creditsPill = document.getElementById('creditsPill');
    if (creditsPill) creditsPill.addEventListener('click', () => openAccountPanel('credits'));
    const frConnect = document.getElementById('btnFirstRunConnect');
    if (frConnect) frConnect.addEventListener('click', () => openAccountPanel('connector'));
    const frUpload = document.getElementById('btnFirstRunUpload');
    if (frUpload) frUpload.addEventListener('click', () => switchSuiteTab('bridge'));
    const zeroBtn = document.getElementById('btnZeroCredits');
    if (zeroBtn) zeroBtn.addEventListener('click', () => openAccountPanel('credits'));
    const wizConnect = document.getElementById('btnTallyWizardConnect');
    if (wizConnect) wizConnect.addEventListener('click', () => {
      document.getElementById('tallyWizard')?.classList.add('hidden');
      document.getElementById('tallyWizardScrim')?.classList.add('hidden');
      openAccountPanel('connector');
    });
    const accountClose = document.getElementById('btnAccountClose');
    if (accountClose) accountClose.addEventListener('click', closeAccountPanel);
    const accountBackdrop = document.getElementById('accountBackdrop');
    if (accountBackdrop) accountBackdrop.addEventListener('click', (e) => {
      if (e.target === accountBackdrop) closeAccountPanel();
    });
    handleAuthTokens();
    initTallyWizard();
    initGlobalClientSwitch();
    initDeskClientSync();
    initBannerDismiss();
  }

  async function startDesktopGoogleAuth() {
    if (el.authErrorBanner) el.authErrorBanner.classList.add('hidden');
    showToast('Opening Google Sign-In in your browser...', 'info');
    try {
      const res = await fetch('/api/auth/google/start-desktop', { method: 'POST' });
      const data = await res.json();
      if (!data.success || !data.login_id) {
        if (el.authErrorBanner) {
          el.authErrorBanner.textContent = data.error || 'Failed to start Google Sign-In.';
          el.authErrorBanner.classList.remove('hidden');
        }
        return;
      }

      const loginId = data.login_id;
      const startTime = Date.now();
      const pollTimer = setInterval(async () => {
        if (Date.now() - startTime > 300000) {
          clearInterval(pollTimer);
          return;
        }
        try {
          const pRes = await fetch(`/api/auth/google/poll?login_id=${encodeURIComponent(loginId)}`);
          const pData = await pRes.json();
          if (pData.authenticated && pData.user) {
            clearInterval(pollTimer);
            state.authenticated = true;
            state.user = pData.user;
            renderAuthState();
            showToast(`Signed in as ${pData.user.email}`, 'success');
          } else if (pData.expired) {
            clearInterval(pollTimer);
          }
        } catch (err) {
          // keep polling
        }
      }, 1500);
    } catch (err) {
      showToast('Failed to start Google Sign-In.', 'error');
    }
  }

  async function submitSignup(e) {
    e.preventDefault();
    const status = document.getElementById('signupStatus');
    const btn = document.getElementById('btnSignup');
    const payload = {
      workspace_name: document.getElementById('signupWorkspace').value.trim(),
      display_name: document.getElementById('signupName').value.trim(),
      email: document.getElementById('signupEmail').value.trim(),
      password: document.getElementById('signupPassword').value,
      website: document.getElementById('signupWebsite').value,
      device_id: deviceId(),
    };
    if (!payload.email || payload.password.length < 10) {
      status.textContent = 'Enter a valid email and a password of 10+ characters.';
      return;
    }
    btn.disabled = true; status.textContent = 'Creating your account and workspace…';
    try {
      const res = await fetch('/api/platform/signup', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error((data.error && data.error.message) || data.error || ('Signup failed (HTTP ' + res.status + ')'));
      const verifyNote = userSafeMailNote(data.verification);
      status.textContent = (data.message || 'Workspace ready.') + verifyNote;
      showToast(data.message || 'Workspace ready.', 'success');
      // Active immediately: sign straight in with the same credentials.
      await emailLogin(payload.email, payload.password);
      document.getElementById('signupPassword').value = '';
    } catch (err) {
      status.textContent = err.message;
    } finally { btn.disabled = false; }
  }

  async function apiJson(path, payload) {
    const res = await fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error((data.error && data.error.message) || data.message || data.error || ('Request failed (HTTP ' + res.status + ')'));
      err.data = data; err.status = res.status;
      throw err;
    }
    return data;
  }

  async function emailLogin(email, password) {
    const data = await apiJson('/api/auth/email/login', { email, password });
    state.authenticated = true;
    state.user = data.user;
    state.account = data.account || null;
    renderAuthState();
    fetchTallyStatus();
    return data;
  }

  async function submitEmailSignIn(e) {
    e.preventDefault();
    const status = document.getElementById('signinStatus');
    const btn = document.getElementById('btnEmailSignIn');
    const email = document.getElementById('signinEmail').value.trim();
    const password = document.getElementById('signinPassword').value;
    if (!email || !password) { status.textContent = 'Enter your email and password.'; return; }
    btn.disabled = true; status.textContent = 'Signing in…';
    try {
      await emailLogin(email, password);
      document.getElementById('signinPassword').value = '';
      status.textContent = '';
      showToast('Signed in as ' + email, 'success');
    } catch (err) { status.textContent = err.message; }
    finally { btn.disabled = false; }
  }

  async function requestAuthMail(kind) {
    const status = document.getElementById('signinStatus');
    const email = document.getElementById('signinEmail').value.trim();
    if (!email) { status.textContent = 'Enter your email above first, then retry.'; return; }
    status.textContent = 'Requesting…';
    try {
      const path = kind === 'reset'
        ? '/api/platform/auth/forgot-password'
        : '/api/platform/auth/request-verification';
      const data = await apiJson(path, { email });
      status.textContent = data.message || 'Request received.';
      if (data.dev_link) {
        // Development preview only (server opt-in): show the link so a
        // local developer can click it. Never enabled when hosted.
        const a = document.createElement('a');
        a.href = data.dev_link; a.textContent = ' Open the development link';
        status.appendChild(a);
      }
    } catch (err) { status.textContent = err.message; }
  }

  let pendingResetToken = '';
  async function handleAuthTokens() {
    const params = new URLSearchParams(window.location.search);
    const verifyToken = params.get('verify_token');
    const resetToken = params.get('reset_token');
    if (!verifyToken && !resetToken) return;
    window.history.replaceState({}, document.title, window.location.pathname);
    if (verifyToken) {
      const status = document.getElementById('verifyStatus');
      try {
        const data = await apiJson('/api/platform/auth/verify-email', { token: verifyToken });
        if (status) status.textContent = data.message || 'Email verified.';
        showToast('Email verified.', 'success');
        if (state.account) state.account.email_verified = true;
      } catch (err) { if (status) status.textContent = err.message; }
    }
    if (resetToken) {
      pendingResetToken = resetToken;
      showAuthForm(true);
    }
  }

  async function submitResetPassword(e) {
    e.preventDefault();
    const status = document.getElementById('resetStatus');
    const password = document.getElementById('resetPassword').value;
    if (!pendingResetToken) { status.textContent = 'This reset link is missing. Request a new one.'; return; }
    if (password.length < 10) { status.textContent = 'Password must be at least 10 characters.'; return; }
    try {
      const data = await apiJson('/api/platform/auth/reset-password',
        { token: pendingResetToken, password });
      pendingResetToken = '';
      document.getElementById('resetPassword').value = '';
      status.textContent = data.message || 'Password updated. Sign in now.';
      showAuthForm(true);
      showToast('Password updated — sign in with your new password.', 'success');
    } catch (err) { status.textContent = err.message; }
  }

  function loadRazorpayCheckout() {
    return new Promise((resolve, reject) => {
      if (window.Razorpay) return resolve(window.Razorpay);
      const s = document.createElement('script');
      s.src = 'https://checkout.razorpay.com/v1/checkout.js';
      s.onload = () => resolve(window.Razorpay);
      s.onerror = () => reject(new Error('Could not load the payment window. Nothing was charged.'));
      document.head.appendChild(s);
    });
  }

  async function checkout(itemId, statusEl) {
    // Server decides: 501 payments_not_live placeholder (grants
    // nothing) until payments are configured live, then a Razorpay
    // order / Stripe redirect. Credits arrive only via the provider
    // webhook — this callback never claims success by itself.
    if (!state.authenticated || !state.account || !state.account.workspace_id) {
      const msg = 'Create your workspace first (100 starter credits, one grant per mailbox), then buy packs from Credits & plans.';
      if (statusEl) statusEl.textContent = msg;
      showToast(msg, 'info');
      const signup = document.getElementById('signup');
      if (signup) signup.scrollIntoView({ behavior: scrollBehavior() });
      return;
    }
    try {
      const data = await apiJson(
        '/api/platform/workspaces/' + state.account.workspace_id + '/checkout',
        { item_id: itemId });
      if (data.checkout_url) {  // Stripe hosted checkout
        if (statusEl) statusEl.textContent = data.message || 'Redirecting to secure checkout…';
        window.location.assign(data.checkout_url);
        return;
      }
      if (data.provider === 'razorpay' && data.razorpay) {
        const Razorpay = await loadRazorpayCheckout();
        const rzp = new Razorpay({
          key: data.razorpay.key_id, order_id: data.razorpay.order_id,
          amount: data.razorpay.amount, currency: data.razorpay.currency,
          name: data.razorpay.name, description: data.razorpay.description,
          handler: async (resp) => {
            try {
              const v = await apiJson(
                '/api/platform/workspaces/' + state.account.workspace_id + '/checkout/verify',
                resp);
              if (statusEl) statusEl.textContent = v.message || '';
              showToast(v.message || 'Payment received — credits appear after confirmation.', 'info');
              setTimeout(() => refreshAccount(), 3000);
            } catch (err) {
              if (statusEl) statusEl.textContent = err.message;
            }
          },
          modal: { ondismiss: () => {
            if (statusEl) statusEl.textContent = 'Checkout closed — nothing was charged.';
          } },
        });
        rzp.open();
        return;
      }
      if (statusEl) statusEl.textContent = data.message || '';
      showToast(data.message || 'Checkout is not live yet.', 'info');
    } catch (err) {
      const msg = (err.data && err.data.message) || err.message;
      if (statusEl) statusEl.textContent = msg;
      showToast(msg, 'info');
    }
  }

  function closeAccountPanel() {
    if (accountPanelTimer) { clearInterval(accountPanelTimer); accountPanelTimer = null; }
    const backdrop = document.getElementById('accountBackdrop');
    if (backdrop) backdrop.classList.add('hidden');
  }
  function connectorStatusText(account) {
    if (!account) return '';
    return account.connector && account.connector.online
      ? `Connector online: ${account.connector.agent_name || 'Tally connector'} for ${(account.companies || []).join(', ')}${account.connector.queued_jobs ? ` · ${account.connector.queued_jobs} queued` : ''}. Masters sync runs automatically on pairing and can be re-run below.`
      : account.connector && account.connector.paired
        ? `Connector paired but offline for ${(account.companies || []).join(', ')}. Start it on the Tally PC; queued vouchers and masters sync run on reconnect.`
        : (account.companies || []).length
          ? `Company registered: ${account.companies.join(', ')} — bound to this workspace. Pair the connector below to post; masters sync then runs automatically.`
          : 'No company registered yet. Register it below (self-serve) and pair the connector; masters sync then runs automatically.';
  }
  // Live-refresh the open account panel (critic R3: masters/connector
  // status went stale while the panel stayed open).
  function startAccountPanelLiveRefresh() {
    if (accountPanelTimer) clearInterval(accountPanelTimer);
    let lastMastersSig = '';
    accountPanelTimer = setInterval(async () => {
      const backdrop = document.getElementById('accountBackdrop');
      if (!backdrop || backdrop.classList.contains('hidden')) {
        clearInterval(accountPanelTimer); accountPanelTimer = null; return;
      }
      const account = await refreshAccount();
      if (!account || !account.registered) return;
      const line = document.getElementById('connectorStatusLine');
      if (line) line.textContent = connectorStatusText(account);
      const sig = JSON.stringify((account.connector && account.connector.masters) || []);
      await loadMastersStatus(account);
      if (sig && sig !== lastMastersSig) {
        if (lastMastersSig) fetchTallyStatus();
        lastMastersSig = sig;
      }
    }, 4000);
  }

  async function refreshAccount() {
    try {
      const res = await fetch('/api/auth/me');
      const data = await res.json();
      state.account = data.account || null;
      const sub = document.getElementById('menuCreditsSub');
      if (sub && state.account && state.account.registered) {
        sub.textContent = state.account.credit_balance + ' credits · ' +
          (state.account.workspace_name || 'workspace');
      }
      renderCreditsPill(); renderFirstRunCta();
      renderWorkspaceClientSwitch();
    } catch (err) { /* keep last known account */ }
    return state.account;
  }

  async function loadCreditLedger(account) {
    const box = document.getElementById('creditLedger');
    if (!box || !account.workspace_id) return;
    try {
      const res = await fetch('/api/platform/workspaces/' + account.workspace_id + '/balance');
      const data = await res.json();
      const rows = data.ledger || [];
      if (!rows.length) { box.innerHTML = '<p>No credit movements yet.</p>'; return; }
      let running = Number(data.balance);
      const html = rows.map(r => {
        const net = Number(r.net || 0);
        const after = running; running -= net;
        // A usage row is a hold taken at queue time — never label it
        // "Posted voucher" for a job that failed/was cancelled (R3).
        const label = r.label || { grant: 'Credit grant', purchase: 'Credit purchase', usage: 'Posting hold — voucher queued', refund: 'Refund — voucher did not post', adjustment: 'Adjustment' }[r.kind] || r.kind;
        const memo = userSafeMemo(r.display_memo || r.memo || '');
        return '<tr><td>' + escapeHtml(fmtDDMMYYYYTime(r.created_at)) + '</td><td>' +
          escapeHtml(label) + (memo ? '<br><span class="muted">' + escapeHtml(memo) + '</span>' : '') +
          '</td><td class="tb-num">' + (net > 0 ? '+' : '') + net + '</td><td class="tb-num">' + after + '</td></tr>';
      }).join('');
      box.innerHTML = '<div class="tb-ledger-wrap"><table class="tb-ledger"><thead><tr>' +
        '<th>When (IST)</th><th>What</th><th class="tb-num">Credits</th><th class="tb-num">Balance</th></tr></thead>' +
        '<tbody>' + html + '</tbody></table></div>' +
        '<p class="muted">Parsing is included — charges appear only for vouchers queued/posted to Tally; refunds appear for failed, cancelled or expired jobs.</p>';
    } catch (err) { box.innerHTML = '<p>Ledger could not be loaded. Retry from Credits &amp; plans.</p>'; }
  }

  async function loadQueueJobs(account) {
    const box = document.getElementById('queueJobs');
    if (!box || !account.workspace_id) return;
    try {
      const res = await fetch('/api/platform/workspaces/' + account.workspace_id + '/jobs');
      const data = await res.json();
      const jobs = (data.jobs || []).filter(j => ['queued', 'claimed'].includes(j.status));
      if (!jobs.length) {
        box.innerHTML = '<p>No queued jobs. Queued vouchers can be cancelled here while still queued; jobs left queued over 72 hours expire with an automatic refund.</p>';
        return;
      }
      box.innerHTML = jobs.map(j => {
        const ref = (j.payload && j.payload.voucher && j.payload.voucher.reference) || j.job_type;
        const retrying = Number(j.attempts || 0) > 0 && j.error;
        return '<div class="tb-pack-row"><span><strong>' + escapeHtml(ref) + '</strong> · ' +
          escapeHtml(j.company_id) + ' · ' + escapeHtml(j.status) +
          (retrying ? '<br><span class="muted">' + escapeHtml(userSafeMemo(j.error)) + '</span>' : '') +
          '<br><span class="muted">Queued ' + escapeHtml(fmtDDMMYYYYTime(j.created_at)) +
          (j.queue_expires_at ? ' · expires ' + escapeHtml(fmtDDMMYYYYTime(j.queue_expires_at)) + ' (credit refunded)' : '') +
          '</span></span>' +
          (j.status === 'queued'
            ? '<button type="button" class="btn-secondary" data-cancel-job="' + escapeHtml(j.id) + '">Cancel + refund</button>'
            : '<span class="muted">Posting… cannot cancel</span>') + '</div>';
      }).join('');
      box.querySelectorAll('[data-cancel-job]').forEach(btn => {
        btn.addEventListener('click', async () => {
          btn.disabled = true;
          try {
            const out = await apiJson('/api/platform/workspaces/' + account.workspace_id +
              '/jobs/' + btn.getAttribute('data-cancel-job') + '/cancel', {});
            showToast('Queued job cancelled — credit refunded. Balance ' + out.credit_balance + '.', 'success');
            await refreshAccount();
            loadQueueJobs(state.account); loadCreditLedger(state.account);
          } catch (err) { showToast(err.message, 'error'); btn.disabled = false; }
        });
      });
    } catch (err) { box.innerHTML = '<p>Queue could not be loaded.</p>'; }
  }

  async function loadMastersStatus(account) {
    const box = document.getElementById('mastersStatus');
    if (!box || !account.workspace_id) return;
    try {
      const res = await fetch('/api/platform/workspaces/' + account.workspace_id + '/masters');
      const data = await res.json();
      const rows = data.masters || [];
      const companies = account.companies || [];
      if (!companies.length) { box.innerHTML = '<p><strong>Tally masters:</strong> register a company first, then sync.</p>'; return; }
      box.innerHTML = companies.map(c => {
        const m = rows.find(r => r.company_id === c);
        const pending = m && m.pending_sync
          ? ' <strong>Sync in progress…</strong> this panel refreshes automatically.'
          : '';
        return '<p><strong>Tally masters — ' + escapeHtml(c) + ':</strong> ' +
          (m && m.count
            ? m.count + ' ledgers synced ' + escapeHtml(fmtDDMMYYYYTime(m.synced_at)) +
              (m.stale
                ? '. <strong>These masters are over 24 hours old — re-sync before posting</strong> so new Tally ledgers are not mistaken for missing ones.'
                : '. Review matches against these; auto-create is off by default.')
            : 'not synced yet. Masters sync runs automatically when the connector pairs; sync now so review can tell existing ledgers from new ones instead of guessing.') +
          pending + '</p>';
      }).join('');
    } catch (err) { box.innerHTML = '<p>Tally masters status could not be loaded.</p>'; }
  }

  async function syncMasters(account) {
    const status = document.getElementById('mastersSyncStatus');
    // Fresh account first: a stale connector snapshot said "offline"
    // seconds after a successful pair (critic R3).
    account = (await refreshAccount()) || account;
    const company = (document.getElementById('pairCompany') || {}).value
      ? document.getElementById('pairCompany').value.trim()
      : (account.companies || [])[0];
    if (!company) { if (status) status.textContent = 'Register your Tally company first.'; return; }
    if (status) status.textContent = 'Queueing masters sync for ' + company + '…';
    try {
      const before = await fetch('/api/platform/workspaces/' + account.workspace_id +
        '/companies/' + encodeURIComponent(company) + '/masters')
        .then(r => r.json()).catch(() => ({}));
      const out = await apiJson('/api/platform/workspaces/' + account.workspace_id +
        '/companies/' + encodeURIComponent(company) + '/masters/sync', {});
      const online = account.connector && account.connector.online;
      if (status) status.textContent = out.message + (online
        ? ' Waiting for the connector to fetch ledgers from Tally…'
        : ' The connector looks offline — it will sync when it reconnects (queued jobs expire after 72 hours).');
      showToast('Masters sync queued for ' + company + ' — no credits charged.', 'info');
      loadMastersStatus(account);
      // Poll live until the sync lands (or ~60s), updating this panel
      // in place — no close/reopen needed to see the result.
      let tries = 0;
      const timer = setInterval(async () => {
        tries += 1;
        const st = document.getElementById('mastersSyncStatus');
        if (!st || tries > 20) { clearInterval(timer); return; }
        try {
          const now = await fetch('/api/platform/workspaces/' + account.workspace_id +
            '/companies/' + encodeURIComponent(company) + '/masters')
            .then(r => r.json());
          const fresh = await refreshAccount();
          const line = document.getElementById('connectorStatusLine');
          if (line && fresh) line.textContent = connectorStatusText(fresh);
          loadMastersStatus(fresh || account);
          if (!now.pending_sync && now.synced_at &&
              now.synced_at !== before.synced_at) {
            clearInterval(timer);
            st.textContent = 'Masters synced: ' + now.count +
              ' ledgers from ' + company + ' at ' +
              fmtDDMMYYYYTime(now.synced_at) +
              '. Review now matches against these.';
            fetchTallyStatus();
          } else if (!now.pending_sync && tries > 2 && !online) {
            clearInterval(timer);
          }
        } catch (err) { /* keep polling */ }
      }, 3000);
    } catch (err) { if (status) status.textContent = err.message; }
  }


  // -- Connectors hub: one card per connector; each opens its own
  // detail view with only that connector's status, steps and fields.
  const CONNECTOR_CARDS = [
    { id: 'tally', name: 'TallyPrime', kind: 'Windows connector',
      blurb: 'Post vouchers into TallyPrime on your Windows PC.' },
    { id: 'tally_cloud', name: 'Tally Cloud', kind: 'Windows connector',
      blurb: 'TallyPrime on a cloud VM — same connector, paired the same way.' },
    { id: 'odoo', name: 'Odoo', kind: 'API connect',
      blurb: 'Connect your Odoo database with your own credentials.' },
    { id: 'zoho_books', name: 'Zoho Books', kind: 'API connect',
      blurb: 'Connect Zoho Books with your own Zoho API client (no one-click sign-in).' },
    { id: 'quickbooks_online', name: 'QuickBooks', kind: 'API connect',
      blurb: 'Connect QuickBooks Online with your own credentials.' },
    { id: 'xero', name: 'Xero', kind: 'API connect',
      blurb: 'Connect Xero with your own credentials.' },
    { id: 'busy', name: 'Busy', kind: 'File import',
      blurb: 'No public API — export from Busy and upload the file.' },
    { id: 'marg', name: 'Marg', kind: 'File import',
      blurb: 'No public API — export from Marg and upload the file.' },
    { id: 'vyapar', name: 'Vyapar', kind: 'File import',
      blurb: 'No public API — export from Vyapar and upload the file.' },
  ];
  function connectorCardStatus(account, card) {
    if (card.id === 'tally' || card.id === 'tally_cloud') {
      const c = account.connector || {};
      if (c.online) return { label: 'Connected', cls: 'ok' };
      if (c.paired) return { label: 'Paired · offline', cls: 'warn' };
      if ((account.companies || []).length)
        return { label: 'Company registered', cls: 'warn' };
      return { label: 'Not connected', cls: 'off' };
    }
    const pr = (state.providers || []).find(p => p.provider === card.id);
    if (!pr) return { label: '…', cls: 'off' };
    if (pr.status !== 'live_capable') return { label: 'File import', cls: 'off' };
    if (pr.saved && pr.last_test_status === 'ok')
      return { label: 'Connected', cls: 'ok' };
    if (pr.saved) return { label: 'Saved · not tested', cls: 'warn' };
    return { label: 'Not connected', cls: 'off' };
  }
  function renderConnectorHub(account) {
    const wrap = document.getElementById('connectorHubWrap');
    if (!wrap) return;
    wrap.innerHTML =
      '<p class="muted">Pick a connector. Each one opens its own setup — ' +
      'status, steps and only the fields it needs.</p>' +
      '<div class="tb-conn-grid">' + CONNECTOR_CARDS.map(card => {
        const st = connectorCardStatus(account, card);
        return '<button type="button" class="tb-conn-card" data-connector-card="'
          + card.id + '">'
          + '<span class="tb-conn-card-top"><strong>' + escapeHtml(card.name)
          + '</strong><span class="tb-conn-chip ' + st.cls + '">'
          + escapeHtml(st.label) + '</span></span>'
          + '<span class="tb-conn-kind">' + escapeHtml(card.kind) + '</span>'
          + '<span class="tb-conn-blurb">' + escapeHtml(card.blurb) + '</span>'
          + '<span class="tb-conn-open">Open setup →</span></button>';
      }).join('') + '</div>';
    wrap.querySelectorAll('[data-connector-card]').forEach(btn => {
      btn.addEventListener('click', () =>
        openConnectorDetail(account, btn.getAttribute('data-connector-card')));
    });
  }
  function connectorDetailShell(card, statusHtml, bodyHtml) {
    return '<button type="button" class="btn-secondary tb-conn-back" '
      + 'id="btnConnectorBack">← All connectors</button>'
      + '<div class="tb-conn-detail-head"><h4>' + escapeHtml(card.name)
      + '</h4><span class="tb-conn-kind">' + escapeHtml(card.kind)
      + '</span></div>' + statusHtml + bodyHtml;
  }
  function bindConnectorBack(account) {
    const back = document.getElementById('btnConnectorBack');
    if (back) back.addEventListener('click', async () => {
      const fresh = (await refreshAccount()) || account;
      renderConnectorHub(fresh);
      loadProviders(fresh);
    });
  }
  // The deployment serves either a standalone .exe or the unsigned
  // developer .zip bundle (bridge-connector-*-dev.zip, needs Python).
  // Every label must name the artefact /api/connector/info actually
  // reports \u2014 never promise an .exe over a .zip download.
  function connectorArtefact(info) {
    const filename = (info && info.filename) || '';
    const isExe = filename.toLowerCase().endsWith('.exe');
    return {
      isExe, filename,
      kindLabel: isExe
        ? 'Windows app (.exe) \u00b7 unsigned'
        : 'Developer bundle (.zip) \u00b7 unsigned \u00b7 needs Python 3.11+',
      buttonLabel: isExe
        ? 'Download connector (.exe)'
        : 'Download connector (.zip developer bundle)',
      stepHtml: isExe
        ? 'Download <strong>' + escapeHtml(filename || 'TallyBridge-Connector.exe')
          + '</strong> on the Tally PC \u2014 one file, nothing to install, no Python. '
          + 'Unsigned for now: Windows may warn, choose More info \u2192 Run anyway.'
        : 'Download <strong>' + escapeHtml(filename || 'the connector .zip')
          + '</strong> on the Tally PC. This deployment serves the unsigned '
          + '<strong>developer bundle (.zip)</strong>, not a standalone .exe yet: '
          + 'unzip it to a permanent folder (needs Python 3.11+) and double-click '
          + '<strong>install-connector.bat</strong>. Windows may warn about unsigned '
          + 'scripts \u2014 verify the SHA-256 below first.',
      openLabel: isExe
        ? 'open the .exe and paste it'
        : 'run install-connector.bat from the unzipped folder and paste it when asked',
    };
  }
  function syncMastersButtonState(account) {
    const btn = document.getElementById('btnSyncMasters');
    const hint = document.getElementById('mastersSyncHint');
    if (!btn) return;
    const hasCompany = Boolean(account && (account.companies || []).length);
    btn.disabled = !hasCompany;
    btn.setAttribute('aria-disabled', hasCompany ? 'false' : 'true');
    btn.title = hasCompany
      ? 'Fetch ledger masters from Tally (no credits charged)'
      : 'Register your Tally company first \u2014 sync unlocks after registration';
    if (hint) hint.textContent = hasCompany
      ? 'Masters sync is free (no credits). It also runs automatically when the connector pairs.'
      : 'Sync is disabled until a company is registered above.';
  }
  function openConnectorDetail(account, id) {
    const wrap = document.getElementById('connectorHubWrap');
    const card = CONNECTOR_CARDS.find(c => c.id === id);
    if (!wrap || !card) return;
    if (id === 'tally' || id === 'tally_cloud') {
      const cloud = id === 'tally_cloud';
      const hasCompany = Boolean((account.companies || []).length);
      wrap.innerHTML = connectorDetailShell(card,
        '<p id="connectorStatusLine">' + escapeHtml(connectorStatusText(account)) + '</p>',
        '<ol class="tb-conn-steps">'
        + '<li>Register your company name exactly as it appears in Tally.</li>'
        + '<li id="connectorDownloadStep">Download the connector package on the '
        + (cloud ? 'cloud VM / machine where TallyPrime runs' : 'Windows PC where TallyPrime runs')
        + ' \u2014 checking which package this deployment serves\u2026</li>'
        + '<li>Get a one-time pairing code below, <span id="connectorOpenStep">open the connector and paste it</span>. '
        + 'It then starts automatically at sign-in.</li>'
        + '<li>Open your company in TallyPrime and enable its connectivity server. '
        + 'Masters sync runs automatically once paired.</li></ol>'
        + (cloud ? '<p class="muted">No separate Tally Cloud API login \u2014 the same connector pairs from the cloud machine.</p>' : '')
        + '<p><a class="btn-primary-commit" id="connectorDownloadBtn" href="/api/connector/download">'
        + 'Download connector</a></p>'
        + '<p class="muted tb-sha" id="connectorBundleInfo">Loading package checksum\u2026</p>'
        + '<label>Company name exactly as in Tally'
        + '<input id="pairCompany" placeholder="e.g. Sharma Traders" value="'
        + escapeHtml((account.companies || [])[0] || '') + '"></label>'
        + '<button type="button" class="btn-primary-commit" id="btnMintPairing">'
        + 'Register company + get pairing code</button>'
        + '<div id="pairingWizard"></div>'
        + '<div id="mastersStatus"><p>Loading synced Tally masters\u2026</p></div>'
        + '<button type="button" class="btn-secondary" id="btnSyncMasters"'
        + (hasCompany ? '' : ' disabled aria-disabled="true"')
        + ' aria-describedby="mastersSyncHint">Sync masters from Tally</button>'
        + '<p class="muted" id="mastersSyncHint"></p>'
        + '<p id="mastersSyncStatus" role="status" aria-live="polite"></p>'
        + '<p class="muted">Full guide: <a href="/connector">connector download page</a>.</p>');
      bindConnectorBack(account);
      syncMastersButtonState(account);
      fetch('/api/connector/info').then(r => r.json()).then(info => {
        const art = connectorArtefact(info);
        const kind = wrap.querySelector('.tb-conn-kind');
        if (kind) kind.textContent = art.kindLabel;
        const step = document.getElementById('connectorDownloadStep');
        if (step) step.innerHTML = art.stepHtml;
        const openStep = document.getElementById('connectorOpenStep');
        if (openStep) openStep.textContent = art.openLabel;
        const btn = document.getElementById('connectorDownloadBtn');
        if (btn) btn.textContent = art.buttonLabel;
        const elInfo = document.getElementById('connectorBundleInfo');
        if (elInfo) elInfo.textContent = info.filename + ' \u00b7 '
          + Math.round(info.size_bytes / 1024) + ' KB \u00b7 SHA-256 ' + info.sha256
          + ' \u00b7 signed: ' + (info.signed ? 'yes' : 'no');
      }).catch(() => {
        const elInfo = document.getElementById('connectorBundleInfo');
        if (elInfo) elInfo.textContent = 'Package details unavailable right now \u2014 the download button still works; check the downloaded file name before running it.';
      });
      const mintBtn = document.getElementById('btnMintPairing');
      if (mintBtn) mintBtn.addEventListener('click', mintPairingCode);
      const syncBtn = document.getElementById('btnSyncMasters');
      if (syncBtn) syncBtn.addEventListener('click', () => syncMasters(account));
      loadMastersStatus(account);
      return;
    }
    const pr = (state.providers || []).find(p => p.provider === id);
    if (!pr) {
      wrap.innerHTML = connectorDetailShell(card, '',
        '<p>Loading ' + escapeHtml(card.name) + '…</p>');
      bindConnectorBack(account);
      loadProviders(account).then(() => openConnectorDetail(account, id));
      return;
    }
    const live = pr.status === 'live_capable';
    const stateLine = pr.saved
      ? (pr.last_test_status === 'ok'
          ? '<strong>Connected</strong> — ' + escapeHtml(pr.last_test_message || '')
          : '<strong>Saved, not connected yet</strong>'
            + (pr.last_test_message ? ' — last test: ' + escapeHtml(pr.last_test_message)
                                    : ' — run Test connection.'))
      : (live ? 'Not connected yet.'
              : 'File import only — ' + escapeHtml(card.name)
                + ' has no public API we can connect to.');
    const isZoho = pr.provider === 'zoho_books';
    const steps = !live
      ? '<ol class="tb-conn-steps"><li>Export your entries/report from '
        + escapeHtml(card.name) + ' (Excel/CSV).</li>'
        + '<li>Upload the file in Create entries \u2014 vouchers are drafted for your review.</li></ol>'
      : isZoho
        ? '<p class="tb-conn-note"><strong>No one-click Zoho sign-in here.</strong> '
          + 'Zoho requires your own API client, so you create it once in Zoho '
          + 'and paste the values below. Nothing is connected until Test passes.</p>'
          + '<ol class="tb-conn-steps">'
          + '<li>Open <a href="https://api-console.zoho.in/" target="_blank" rel="noopener noreferrer">Zoho API Console (India)</a> '
          + '(<a href="https://api-console.zoho.com/" target="_blank" rel="noopener noreferrer">global</a> if your Zoho account is not in India), '
          + 'add a <strong>Self Client</strong>, and copy its Client ID + Client secret.</li>'
          + '<li>In the Self Client, generate a code with Zoho Books scopes '
          + '(e.g. <code>ZohoBooks.fullaccess.all</code>), then exchange it for a '
          + '<strong>refresh token</strong> as Zoho describes in its '
          + '<a href="https://www.zoho.com/accounts/protocol/oauth.html" target="_blank" rel="noopener noreferrer">OAuth guide</a>. '
          + 'API reference: <a href="https://www.zoho.com/books/api/v3/" target="_blank" rel="noopener noreferrer">Zoho Books API v3</a>.</li>'
          + '<li>Paste refresh token + Client ID + Client secret below (recommended), '
          + 'plus your Organisation ID. A short-lived access token alone also works '
          + 'but expires within about an hour.</li>'
          + '<li>Save, then Test connection. Credentials are encrypted, write-only, '
          + 'and never shown again.</li></ol>'
        : '<ol class="tb-conn-steps"><li>Paste your own API credentials below. '
          + 'They are encrypted, write-only, and never shown again.</li>'
          + '<li>Save, then Test connection. It counts as connected only when the test passes.</li></ol>';
    const humanLabel = c => c.label
      || String(c.name || '').replace(/_/g, ' ').replace(/^./, ch => ch.toUpperCase());
    const zohoGroups = {
      refresh_token: 'Recommended: refresh-token sign-in (auto-renews)',
      access_token: 'Alternative: short-lived access token',
      organization_id: 'Your Zoho Books organisation',
      api_domain: 'Advanced: data centre (usually leave blank)',
    };
    const fields = live ? pr.credentials.map(c =>
      (isZoho && zohoGroups[c.name]
        ? '<h5 class="tb-field-group">' + escapeHtml(zohoGroups[c.name]) + '</h5>' : '')
      + '<label>' + escapeHtml(humanLabel(c)) + (c.required && !isZoho ? ' *' : '')
      + (pr.fields && pr.fields[c.name] ? ' (saved: ' + escapeHtml(pr.fields[c.name]) + ')' : '')
      + (c.help ? '<span class="tb-field-help">' + escapeHtml(c.help) + '</span>' : '')
      + '<input data-provider-field="' + escapeHtml(c.name) + '" type="'
      + (c.secret ? 'password' : 'text') + '" autocomplete="off" placeholder="'
      + escapeHtml(humanLabel(c)) + '"></label>').join('') : '';
    wrap.innerHTML = connectorDetailShell(card,
      '<p>' + stateLine + '</p>',
      steps
      + '<div data-provider="' + escapeHtml(pr.provider) + '">' + fields
      + (live
          ? '<div class="tb-conn-actions"><button type="button" class="btn-primary-commit" data-provider-save>Save credentials</button>'
            + '<button type="button" class="btn-secondary" data-provider-test>Test connection</button>'
            + (pr.saved ? '<button type="button" class="btn-secondary" data-provider-delete>Disconnect</button>' : '')
            + '</div>'
          : '<div class="tb-conn-actions"><button type="button" class="btn-primary-commit" data-provider-file>Upload export file</button></div>')
      + '<p class="muted" data-provider-status role="status" aria-live="polite"></p></div>');
    bindConnectorBack(account);
    bindProviderDetail(account, pr.provider);
  }
  function bindProviderDetail(account, name) {
    const base = '/api/platform/workspaces/' + account.workspace_id + '/providers';
    const card = document.querySelector('[data-provider="' + name + '"]');
    if (!card) return;
    const status = card.querySelector('[data-provider-status]');
    const save = card.querySelector('[data-provider-save]');
    if (save) save.addEventListener('click', async () => {
      const credentials = {};
      card.querySelectorAll('[data-provider-field]').forEach(inp => {
        if (inp.value.trim()) credentials[inp.getAttribute('data-provider-field')] = inp.value.trim();
      });
      status.textContent = 'Saving…';
      try {
        const r = await apiJson(base + '/' + name, { credentials });
        status.textContent = r.message || 'Saved.';
        await loadProviders(account);
        openConnectorDetail(account, name);
      } catch (err) { status.textContent = err.message; }
    });
    const test = card.querySelector('[data-provider-test]');
    if (test) test.addEventListener('click', async () => {
      status.textContent = 'Testing against the provider…';
      try {
        const r = await apiJson(base + '/' + name + '/test', {});
        status.textContent = r.message || (r.ok ? 'Connected.' : 'Not connected.');
        if (r.ok) { await loadProviders(account); openConnectorDetail(account, name); }
      } catch (err) { status.textContent = err.message; }
    });
    const del = card.querySelector('[data-provider-delete]');
    if (del) del.addEventListener('click', async () => {
      try {
        await fetch(base + '/' + name, { method: 'DELETE' });
        await loadProviders(account);
        openConnectorDetail(account, name);
      } catch (err) { status.textContent = err.message; }
    });
    const file = card.querySelector('[data-provider-file]');
    if (file) file.addEventListener('click', () => {
      closeAccountPanel();
      if (typeof setStep === 'function') setStep(1);
    });
  }
  async function loadProviders(account) {
    if (!account || !account.workspace_id) return;
    const base = '/api/platform/workspaces/' + account.workspace_id + '/providers';
    try {
      const res = await fetch(base);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error((data.error && data.error.message) || 'Could not load providers');
      state.providers = data.providers || [];
    } catch (err) {
      state.providers = state.providers || [];
      const wrap = document.getElementById('connectorHubWrap');
      if (wrap && wrap.querySelector('.tb-conn-grid'))
        wrap.insertAdjacentHTML('beforeend',
          '<p class="muted">' + escapeHtml(err.message) + '</p>');
      return;
    }
    // Refresh hub chips if the grid is showing (not a detail view).
    if (document.querySelector('#connectorHubWrap .tb-conn-grid'))
      renderConnectorHub(account);
  }

  async function openAccountPanel(section) {
    // One topic per modal: Connectors must not drag credits/account
    // security along (critic P1) and vice versa.
    if (section === 'accountConnector') section = 'connector';
    if (!['credits', 'connector', 'security'].includes(section)) section = 'credits';
    closeUserMenu();
    const titleEl = document.getElementById('accountTitle');
    if (titleEl) titleEl.textContent = {
      credits: 'Credits & plans', connector: 'Connectors',
      security: 'Account security' }[section];
    const backdrop = document.getElementById('accountBackdrop');
    const body = document.getElementById('accountBody');
    if (!backdrop || !body) return;
    backdrop.classList.remove('hidden');
    body.innerHTML = '<p>Loading your account…</p>';
    const account = await refreshAccount();
    if (!account || !account.registered) {
      if (section === 'connector') {
        body.innerHTML =
          '<h3 id="accountConnector">Connect TallyPrime</h3>' +
          '<p>Download the TallyBridge Connector on the Windows PC where TallyPrime runs — ' +
          'no IT setup, static IP, or router changes required.</p>' +
          '<p class="my-3.5"><a class="btn-primary-commit" href="/connector">Open Connector Download &amp; Guide &rarr;</a></p>' +
          '<p class="muted">When you are ready to connect your own live Tally company, ' +
          '<a href="#signup" id="accountSignupLink">create a free workspace</a> ' +
          '(100 starter credits, no card) to get your 1-time pairing code.</p>';
        const link = document.getElementById('accountSignupLink');
        if (link) link.addEventListener('click', closeAccountPanel);
        return;
      }
      body.innerHTML = '<p>Your workspace is created automatically when you sign in. ' +
        'If you are seeing this, this sign-in (' + escapeHtml((account && account.email) || (state.user && state.user.email) || '') +
        ') could not be given one — the account may be suspended, or the mailbox is disposable. ' +
        'Sign in with a permanent work email, or contact support.</p>' +
        '<button type="button" class="btn-primary-commit" id="btnRetryWorkspace">Retry</button>';
      const retry = document.getElementById('btnRetryWorkspace');
      if (retry) retry.addEventListener('click', () => openAccountPanel(section));
      return;
    }
    const plans = await fetch('/api/platform/plans').then(r => r.json()).catch(() => null);
    const packs = plans ? plans.credit_packs : [];
    const verified = account.email_verified
      ? '<span>Verified</span>'
      : '<strong>Not verified yet.</strong> Verification does not block sign-in or starter credits; it will be required before buying credits once payments launch.';
    const headerHtml =
      '<p><strong>' + escapeHtml(account.workspace_name || 'Workspace') + '</strong> · ' +
      escapeHtml(account.email || '') + ' · role ' + escapeHtml(account.member_role || 'member') + '</p>';
    const creditsHtml =
      '<h3 id="accountCredits">Credits</h3>' +
      '<p><span class="tb-balance-big">' + account.credit_balance + '</span> ' + creditWord(account.credit_balance) + '</p>' +
      (Number(account.credit_balance) <= 0
        ? '<p class="tb-zero-inline"><strong>Out of credits in '
          + escapeHtml(account.workspace_name || 'this workspace') + ':</strong> '
          + (Array.isArray(account.workspaces) && account.workspaces.length > 1
            ? 'additional workspaces start at 0 \u2014 the 100 starter credits are once per mailbox and credits are not shared between workspaces. '
            : '')
          + 'Parsing and review still work; posting is paused until credits are added to this workspace.</p>' : '') +
      '<p>Parsing, review and AI drafting are included. ' +
      '<strong>1 credit per voucher posted to Tally</strong>, held when queued and ' +
      'auto-refunded if it fails, is cancelled while queued, or expires after 72 hours queued. ' +
      'Credits never expire. ' +
      (plans && plans.payments_live
        ? '<strong>Checkout is live.</strong> Credits are added only after the payment provider confirms via webhook. '
        : '<strong>Payments are not live yet</strong> — buying below charges nothing and adds nothing; ' +
          'ask your administrator to grant credits until checkout launches. ') +
      escapeHtml(supportNote(account.support || (plans && plans.support))) + '</p>' +
      '<h4>Credit ledger</h4><div id="creditLedger"><p>Loading ledger…</p></div>' +
      '<h4>Queued jobs</h4><div id="queueJobs"><p>Loading queue…</p></div>' +
      packs.map(p =>
        '<div class="tb-pack-row"><span><strong>' + escapeHtml(p.name) + '</strong> — ~₹' +
        p.price_inr + ' (indicative)<br>' + escapeHtml(p.blurb) + '</span>' +
        '<button type="button" class="btn-secondary" data-account-checkout="' + p.id + '">' + (plans && plans.payments_live ? 'Buy credits' : 'Buy — payments not live') + '</button></div>'
      ).join('') +
      '<div class="tb-pack-row"><span><strong>Firm plan (proposed)</strong> — ~₹7,000/year including <strong>24,000 credits upfront for the year (~2,000/month average)</strong>, parsing included; unused credits roll over and never expire, top-ups at pack rates. Proposed allowance so you can do the maths; confirmed in writing before any charge.</span>' +
      '<button type="button" class="btn-secondary" data-account-checkout="firm">' + (plans && plans.payments_live ? 'Buy credits' : 'Buy — payments not live') + '</button></div>' +
      (plans && plans.operator && !plans.operator.published
        ? '<p class="muted"><strong>Operator placeholder:</strong> ' +
          escapeHtml(plans.operator.note) + '</p>' : '') +
      '<p id="accountCheckoutStatus" role="status" aria-live="polite"></p>';
    const connectorsHtml =
      '<h3 id="accountConnector">Connectors</h3>' +
      '<div id="connectorHubWrap"><p>Loading connectors…</p></div>';
    const securityHtml =
      '<h3 id="accountSecurity">Account security</h3>' +
      '<p>Email: ' + escapeHtml(account.email || '') + ' — ' + verified + '</p>' +
      (account.email_verified ? '' :
        '<button type="button" class="btn-secondary" id="btnAccountResendVerify">Resend verification email</button>' +
        '<p id="accountVerifyStatus" role="status" aria-live="polite"></p>') +
      '<form id="changePasswordForm" novalidate>' +
      '<label>Current password<input id="currentPassword" type="password" autocomplete="current-password" required></label>' +
      '<label>New password (10+ characters)<input id="newPassword" type="password" autocomplete="new-password" minlength="10" required></label>' +
      '<button type="submit" class="btn-secondary">Change password</button>' +
      '<p id="changePasswordStatus" role="status" aria-live="polite"></p></form>';
    body.innerHTML = headerHtml + (section === 'connector' ? connectorsHtml
      : section === 'security' ? securityHtml : creditsHtml);
    body.querySelectorAll('[data-account-checkout]').forEach(btn => {
      btn.addEventListener('click', () =>
        checkout(btn.getAttribute('data-account-checkout'),
                 document.getElementById('accountCheckoutStatus')));
    });
    if (section === 'credits') { loadCreditLedger(account); loadQueueJobs(account); }
    if (section === 'connector') {
      renderConnectorHub(account); loadProviders(account);
      startAccountPanelLiveRefresh();
    }
    const resend = document.getElementById('btnAccountResendVerify');
    if (resend) resend.addEventListener('click', async () => {
      const status = document.getElementById('accountVerifyStatus');
      try {
        const data = await apiJson('/api/platform/auth/request-verification',
          { email: account.email });
        status.textContent = data.message || 'Request received.';
        if (data.dev_link) {
          const a = document.createElement('a');
          a.href = data.dev_link; a.textContent = ' Open the development link';
          status.appendChild(a);
        }
      } catch (err) { status.textContent = err.message; }
    });
    const changeForm = document.getElementById('changePasswordForm');
    if (changeForm) changeForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const status = document.getElementById('changePasswordStatus');
      try {
        const data = await apiJson('/api/auth/change-password', {
          current_password: document.getElementById('currentPassword').value,
          new_password: document.getElementById('newPassword').value,
        });
        status.textContent = data.message || 'Password updated.';
        changeForm.reset();
      } catch (err) { status.textContent = err.message; }
    });
  }

  async function mintPairingCode() {
    const wizard = document.getElementById('pairingWizard');
    const company = document.getElementById('pairCompany').value.trim();
    const account = state.account;
    if (!company) { wizard.innerHTML = '<p>Enter your Tally company name first.</p>'; return; }
    wizard.innerHTML = '<p>Registering company and minting a one-time code…</p>';
    try {
      await apiJson('/api/platform/workspaces/' + account.workspace_id + '/companies',
        { company_id: company, display_name: company });
      const freshAcct = await refreshAccount(); await fetchTallyStatus();
      syncMastersButtonState(freshAcct || state.account);
      const minted = await apiJson(
        '/api/platform/workspaces/' + account.workspace_id + '/pairing-codes',
        { allowed_companies: [company], ttl_minutes: 15 });
      const origin = window.location.origin;
      wizard.innerHTML =
        '<ol>' +
        '<li id="wizardDownloadStep">Download the connector package on the Tally PC '
        + '(checking which package this deployment serves\u2026).</li>' +
        '<li>Open <strong>' + escapeHtml(company) + '</strong> in TallyPrime and enable its connectivity server.</li>' +
        '<li><span id="wizardOpenStep">Open the connector</span> and paste this one-time code when asked (expires ' + escapeHtml(fmtDDMMYYYYTime(minted.expires_at)) + '). It then starts automatically when you sign in to Windows:<br>' +
        '<span class="tb-pair-code">' + escapeHtml(minted.pairing_code) + '</span><br>' +
        'Server address: <span class="tb-pair-code">' + escapeHtml(origin) + '</span></li>' +
        '<li>Manual alternative (developer .zip bundle, from the unzipped folder):</li></ol>' +
        '<p class="tb-code-block">python -m connector_agent --server ' + escapeHtml(origin) +
        ' pair --code ' + escapeHtml(minted.pairing_code) + ' --name "Office PC"\n' +
        'python -m connector_agent --server ' + escapeHtml(origin) + ' run --executor tally</p>' +
        '<p>Once connected, <strong>masters sync runs automatically</strong> \u2014 ledger names are fetched from Tally so review matches your real ledgers. This panel refreshes live; you can re-sync any time with <strong>Sync masters from Tally</strong> above.</p>' +
        '<p id="pairingStatus">Waiting for the connector to connect\u2026</p>';
      fetch('/api/connector/info').then(r => r.json()).then(info => {
        const art = connectorArtefact(info);
        const step = document.getElementById('wizardDownloadStep');
        if (step) step.innerHTML = art.stepHtml;
        const openStep = document.getElementById('wizardOpenStep');
        if (openStep) openStep.textContent = art.isExe
          ? 'Double-click the .exe' : 'Run install-connector.bat from the unzipped folder';
      }).catch(() => {});
      pollPairingStatus(account.workspace_id);
    } catch (err) {
      wizard.innerHTML = '<p>' + escapeHtml(err.message) + '</p>';
    }
  }

  function pollPairingStatus(workspaceId) {
    let tries = 0;
    const timer = setInterval(async () => {
      tries += 1;
      const status = document.getElementById('pairingStatus');
      if (!status || tries > 60) { clearInterval(timer); return; }
      try {
        const res = await fetch('/api/platform/workspaces/' + workspaceId + '/agents');
        const data = await res.json();
        const agents = data.agents || [];
        const online = agents.find(a => a.last_heartbeat_at &&
          (Date.now() - new Date(a.last_heartbeat_at).getTime()) < 120000);
        if (online) {
          status.textContent = 'Connector connected: ' + (online.name || 'Tally connector') +
            ' for ' + ((online.allowed_companies || []).join(', ') || 'your company') +
            '. Masters sync was queued automatically — watch the Tally masters line above; it refreshes live.';
          clearInterval(timer);
          refreshAccount().then(fresh => {
            const line = document.getElementById('connectorStatusLine');
            if (line && fresh) line.textContent = connectorStatusText(fresh);
            if (fresh) loadMastersStatus(fresh);
          });
          fetchTallyStatus();
        } else if (agents.length) {
          status.textContent = 'Connector paired — waiting for its first heartbeat. Make sure the run command is still running on the Tally PC.';
        }
      } catch (err) { /* keep polling */ }
    }, 5000);
  }

  async function checkAuthSession() {
    try {
      const res = await fetch('/api/auth/me');
      const data = await res.json();
      state.authenticated = Boolean(data.authenticated);
      state.user = data.user || null;
      state.account = data.account || null;
      state.localMode = Boolean(data.local_mode);
      applyLocalityCopy();
      state.demoAvailable = data.demo_available !== false;
      document.getElementById('demoEntry').classList.toggle('hidden', !state.demoAvailable);
      state.oauthConfigured = Boolean(data.oauth_configured);
      document.getElementById('googleOption').classList.toggle('hidden', !state.oauthConfigured);
    } catch (err) {
      state.authenticated = false;
      state.user = null;
    }
    if (!state.authenticated && /^#\//.test(window.location.hash || '')) {
      // Deep link into the workspace: open the local demo instead of a wall.
      await enterDemo();
      return;
    }
    renderAuthState();
  }

  function showAuthForm(focus = false) {
    const active = pendingResetToken ? 'resetForm' : location.hash === '#signup' ? 'signup' : 'signin';
    for (const id of ['signin', 'signup', 'resetForm']) {
      document.getElementById(id).classList.toggle('hidden', id !== active);
    }
    document.getElementById('btnResendVerify').classList.toggle('hidden', active !== 'signin');
    if (focus) document.getElementById(active).querySelector('input').focus();
  }

  function renderAuthState() {
    const signedIn = Boolean(state.authenticated && state.user);
    if (signedIn && document.getElementById('aboutTally').open) document.getElementById('aboutTally').close();
    document.getElementById('workspace').classList.toggle('hidden', !signedIn);
    if (!signedIn) {
      window.TBAI?.clearSession();
      document.title = 'TallyBridge AI — Your AI agent for Tally';
      showAuthForm();
    }
    const menuCreditsSub = document.getElementById('menuCreditsSub');
    if (menuCreditsSub && state.account && state.account.registered) {
      menuCreditsSub.textContent = state.account.credit_balance + ' credits · ' +
        (state.account.workspace_name || 'workspace');
    }
    renderCreditsPill(); renderFirstRunCta();
    if (state.authenticated && state.user) {
      el.viewAuth.classList.add('hidden');
      if (el.userMenuWrap) el.userMenuWrap.classList.remove('hidden');
      el.userNameLabel.textContent = state.user.name || 'Signed-in User';
      el.userEmailLabel.textContent = state.user.email || '';

      if (el.dropdownUserName) el.dropdownUserName.textContent = state.user.name || 'Signed-in User';
      if (el.dropdownUserEmail) el.dropdownUserEmail.textContent = state.user.email || '';

      if (state.user.picture) {
        el.userAvatar.src = state.user.picture;
        el.userAvatar.classList.remove('hidden');
        el.userAvatarFallback.classList.add('hidden');
        if (el.dropdownAvatar) {
          el.dropdownAvatar.src = state.user.picture;
          el.dropdownAvatar.classList.remove('hidden');
        }
        if (el.dropdownAvatarFallback) el.dropdownAvatarFallback.classList.add('hidden');
      } else {
        const initial = (state.user.name || 'U').charAt(0).toUpperCase();
        el.userAvatar.classList.add('hidden');
        el.userAvatarFallback.classList.remove('hidden');
        el.userAvatarFallback.textContent = initial;
        if (el.dropdownAvatar) el.dropdownAvatar.classList.add('hidden');
        if (el.dropdownAvatarFallback) {
          el.dropdownAvatarFallback.classList.remove('hidden');
          el.dropdownAvatarFallback.textContent = initial;
        }
      }
      if (el.userMenuWrap) el.userMenuWrap.classList.remove('hidden');
      const suiteBar = document.getElementById('suiteNavBar');
      if (suiteBar) suiteBar.classList.remove('hidden');
      const menuBtn = document.getElementById('btnMobileNav');
      if (menuBtn) menuBtn.classList.remove('hidden');
      const isDemo = state.user.provider === 'demo';
      state.isDemo = isDemo;
      // Real workspace: no demo/sample affordances, only the user's own data.
      ['btnHomeSample','btnGstDemo','btnGstDemo2','btnItDemo','btnItDemo2','btnCaDemo','btnCaDemo2',
       'btnExDemo','btnExDemo2','btnStuckDemo','btnIntakeMessy','btnIntakeClean','btnP2Demo','btnTallyMock','tallyMockNote']
        .forEach(id => { const n = document.getElementById(id); if (n) n.classList.toggle('hidden', !isDemo); });
      document.querySelectorAll('p.text-dim-sm').forEach(n => {
        if (/Sample data uses invented/.test(n.textContent)) n.classList.toggle('hidden', !isDemo);
      });
      const badge = document.getElementById('demoBadge');
      if (badge) badge.classList.toggle('hidden', !isDemo);
      const csw = document.getElementById('clientSwitchWrap');
      if (csw) csw.classList.remove('hidden');
      const wsw = document.getElementById('workspaceSwitchWrap');
      if (wsw) wsw.classList.toggle('hidden', isDemo);
      renderWorkspaceClientSwitch();
      routeFromHashOrHome();
      window.TBAI?.refreshStatus();
      renderResumeDraftBanner();
      try {
        const notice = sessionStorage.getItem('tb_workspace_notice');
        if (notice) {
          sessionStorage.removeItem('tb_workspace_notice');
          showToast(notice, 'info');
        }
      } catch (e) { /* ignore */ }
      return;
    }

    // Not authenticated: lock workspace and show Google Sign-In Gate
    if (el.userMenuWrap) el.userMenuWrap.classList.add('hidden');
    const suiteBar = document.getElementById('suiteNavBar');
    if (suiteBar) suiteBar.classList.add('hidden');
    const menuBtn = document.getElementById('btnMobileNav');
    if (menuBtn) menuBtn.classList.add('hidden');
    ['viewHome', 'viewGstClose', 'viewIncomeTax', 'viewCloseAudit', 'viewExportDesk', 'viewGstr2b', 'viewMis', 'viewRules', 'viewStatutory', 'viewStuckMoney', 'viewIntake', 'viewImportCentre', 'viewContacts', 'viewAgentInbox'].forEach(id => {
      const node = document.getElementById(id);
      if (node) node.classList.add('hidden');
    });
    if (el.userProfileDropdown) el.userProfileDropdown.classList.add('hidden');
    if (el.viewProfile) el.viewProfile.classList.add('hidden');
    if (el.viewHistory) el.viewHistory.classList.add('hidden');
    el.viewUpload.classList.add('hidden');
    el.viewReview.classList.add('hidden');
    el.viewAuth.classList.remove('hidden');
  }

  function closeUserMenu() {
    if (el.userProfileDropdown) el.userProfileDropdown.classList.add('hidden');
    if (el.userProfilePill) el.userProfilePill.setAttribute('aria-expanded', 'false');
  }

  function showFullScreenAccountView(viewEl) {
    ['viewUpload','viewReview','viewProfile','viewHistory','viewHome','viewGstClose','viewIncomeTax','viewCloseAudit','viewExportDesk','viewGstr2b','viewMis','viewRules','viewStatutory','viewStuckMoney','viewIntake','viewImportCentre','viewContacts'].forEach(id => {
      const n = document.getElementById(id); if (n) n.classList.add('hidden');
    });
    document.querySelectorAll('.suite-tab').forEach(b => { b.classList.remove('active'); b.removeAttribute('aria-current'); });
    if (viewEl) viewEl.classList.remove('hidden');
  }

  function openProfileModal() {
    closeUserMenu();
    if (!state.user || !el.viewProfile || !el.profilePageBody) return;
    const u = state.user;
    const initial = escapeHtml((u.name || 'U').charAt(0).toUpperCase());
    const avatarHtml = u.picture
      ? `<img class="profile-modal-avatar" src="${escapeHtml(u.picture)}" alt="Avatar" referrerpolicy="no-referrer">`
      : `<span class="profile-modal-avatar-fallback">${initial}</span>`;

    const signedInStr = u.signed_in_at
      ? fmtDDMMYYYYTime(new Date(u.signed_in_at * 1000))
      : 'Active session';

    el.profilePageBody.innerHTML = `
      <div class="profile-hero">
        ${avatarHtml}
        <div class="profile-hero-info">
          <div class="profile-hero-name">${escapeHtml(u.name || 'Google User')}</div>
          <div class="profile-hero-email">
            <span>${escapeHtml(u.email || '')}</span>
            ${u.email_verified !== false ? '<span class="verified-pill">✔ Verified</span>' : ''}
          </div>
        </div>
      </div>
      <div class="profile-fields-grid">
        <div class="profile-field">
          <span class="profile-field-label">FIRST NAME</span>
          <span class="profile-field-val">${escapeHtml(u.given_name || (u.name || '').split(' ')[0] || '—')}</span>
        </div>
        <div class="profile-field">
          <span class="profile-field-label">LAST NAME</span>
          <span class="profile-field-val">${escapeHtml(u.family_name || (u.name || '').split(' ').slice(1).join(' ') || '—')}</span>
        </div>
        ${u.hd ? `<div class="profile-field"><span class="profile-field-label">WORKSPACE DOMAIN</span><span class="profile-field-val">${escapeHtml(u.hd)}</span></div>` : ''}
        <div class="profile-field">
          <span class="profile-field-label">SIGNED IN AT</span>
          <span class="profile-field-val">${escapeHtml(signedInStr)}</span>
        </div>
      </div>
    `;
    showFullScreenAccountView(el.viewProfile);
  }

  async function openHistoryModal() {
    closeUserMenu();
    if (!el.viewHistory) return;
    showFullScreenAccountView(el.viewHistory);
    if (el.historyTableBody) {
      el.historyTableBody.innerHTML = '<tr><td colspan="7" class="text-center p-6 text-zinc-600 dark:text-zinc-300">Loading processing history...</td></tr>';
    }
    try {
      const res = await fetch('/api/user/history');
      const data = await res.json();
      if (data.success) {
        state.userHistory = data.items || [];
        state.userHistoryCounts = data.counts || { all: 0, pdf: 0, image: 0, excel: 0, csv: 0, other: 0 };
      }
    } catch (err) {
      showToast('Failed to load history.', 'error');
    }
    renderHistoryModal();
  }

  function formatHistoryDayLabel(ts) {
    if (!ts) return 'Unknown Date';
    const d = new Date(ts * 1000);
    const now = new Date();
    const todayKey = `${now.getFullYear()}-${now.getMonth()}-${now.getDate()}`;
    const yest = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    const yestKey = `${yest.getFullYear()}-${yest.getMonth()}-${yest.getDate()}`;
    const itemKey = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
    const dateStr = fmtDDMMYYYY(d);
    if (itemKey === todayKey) return `Today — ${dateStr}`;
    if (itemKey === yestKey) return `Yesterday — ${dateStr}`;
    return dateStr;
  }

  function renderHistoryModal() {
    const c = state.userHistoryCounts || {};
    if (el.histCountAll) el.histCountAll.textContent = c.all || 0;
    if (el.histCountPdf) el.histCountPdf.textContent = c.pdf || 0;
    if (el.histCountImage) el.histCountImage.textContent = c.image || 0;
    if (el.histCountExcel) el.histCountExcel.textContent = c.excel || 0;
    if (el.histCountCsv) el.histCountCsv.textContent = c.csv || 0;
    if (el.histStatAll) el.histStatAll.textContent = c.all || 0;
    if (el.histStatPdf) el.histStatPdf.textContent = c.pdf || 0;
    if (el.histStatImage) el.histStatImage.textContent = c.image || 0;
    if (el.histStatExcel) el.histStatExcel.textContent = c.excel || 0;
    if (el.histStatCsv) el.histStatCsv.textContent = c.csv || 0;

    if (!el.historyTableBody) return;
    const filter = state.historyFilter || 'all';
    const items = (state.userHistory || []).filter(it => filter === 'all' || it.file_type === filter);

    if (!items.length) {
      el.historyTableBody.innerHTML = `<tr><td colspan="7" class="text-center p-7 text-zinc-600 dark:text-zinc-300">No ${filter === 'all' ? '' : escapeHtml(filter.toUpperCase()) + ' '}files processed yet.</td></tr>`;
      return;
    }

    // Group items day-wise while preserving chronological order (newest first)
    const dayGroups = [];
    const dayMap = new Map();
    items.forEach(it => {
      const label = formatHistoryDayLabel(it.timestamp);
      if (!dayMap.has(label)) {
        const grp = { label, items: [] };
        dayMap.set(label, grp);
        dayGroups.push(grp);
      }
      dayMap.get(label).items.push(it);
    });

    el.historyTableBody.innerHTML = dayGroups.map(grp => {
      const dayHeader = `
        <tr class="history-day-row">
          <td colspan="7">
            <div class="history-day-header">
              <span>${escapeHtml(grp.label)}</span>
              <span class="history-day-count">${grp.items.length} file${grp.items.length === 1 ? '' : 's'}</span>
            </div>
          </td>
        </tr>
      `;
      const rows = grp.items.map(it => {
        const tm = it.timestamp ? new Date(it.timestamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—';
        const amt = parseFloat(it.total_debit || it.total_credit || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 });
        const fType = (it.file_type || 'other').toUpperCase();
        return `
          <tr>
            <td><strong>${escapeHtml(it.filename)}</strong></td>
            <td><span class="history-type-badge type-${escapeHtml(it.file_type || 'other')}">${escapeHtml(fType)}</span></td>
            <td>${escapeHtml(it.vouchers_count || 0)}</td>
            <td>₹${escapeHtml(amt)}</td>
            <td>${escapeHtml(/baidu|rapidocr|offline|local/i.test(it.engine_used || '') ? 'Local' : (it.engine_used ? 'Cloud' : '—'))}</td>
            <td>${escapeHtml(it.file_account || '—')}</td>
            <td class="text-xs text-zinc-600 dark:text-zinc-300">${escapeHtml(tm)}</td>
          </tr>
        `;
      }).join('');
      return dayHeader + rows;
    }).join('');
  }

  async function signOut() {
    try {
      await fetch('/api/auth/logout', { method: 'POST' });
    } catch (err) {
      // ignore
    }
    state.authenticated = false;
    state.user = null;
    state.vouchers = [];
    state._draftScope = null;
    state.currentStep = 1;
    window.history.replaceState({}, '', location.pathname);
    renderAuthState();
    showToast('Signed out.', 'info');
  }

  function applyTheme(theme) {
    state.currentTheme = theme;
    if (theme === 'light') {
      document.documentElement.setAttribute('data-theme', 'light');
      if (el.themeToggleText) el.themeToggleText.textContent = 'Dark';
    } else {
      document.documentElement.removeAttribute('data-theme');
      if (el.themeToggleText) el.themeToggleText.textContent = 'Light';
    }
    document.getElementById('authTheme').setAttribute('aria-pressed', String(theme === 'dark'));
    localStorage.setItem('tally_theme', theme);
  }

  function toggleTheme() {
    const nextTheme = state.currentTheme === 'light' ? 'dark' : 'light';
    applyTheme(nextTheme);
  }

  async function fetchTallyStatus() {
    if (!state.authenticated) return;  // no pre-demo Tally nag / 401 polling
    try {
      const res = await fetch('/api/status');
      const json = await res.json();
      if (json.success && json.data) {
        const d = json.data;
        state.tallyOnline = d.online;
        state.isMock = d.is_demo;
        state.companyOpen = d.company_open !== undefined ? d.company_open : true;
        state.tallyEndpoint = d.endpoint;
        state.companyName = d.company || 'Primary Company';
        state.knownMasters = d.masters || [];
        state.connector = d.connector || null;
        if (d.credit_balance !== undefined && d.credit_balance !== null
            && state.account) {
          state.account.credit_balance = d.credit_balance;
          if (d.connector) state.account.connector = d.connector;
          if ((d.companies || []).length) state.account.companies = d.companies;
          renderCreditsPill(); renderFirstRunCta();
        }

        // Update UI — hosted pill reflects the paired connector agent
        const conn = d.connector || {};
        const needsCompany = d.online && !d.is_demo && !state.companyOpen;
        el.statusDot.className = `status-dot ${d.online && !needsCompany ? 'online' : (conn.paired ? 'warning' : 'offline')}`;
        el.statusEndpoint.textContent = d.is_demo ? 'Demo Tally'
          : d.hosted
            ? (conn.online ? 'Connector online'
               : conn.paired ? 'Connector offline' : 'Connect Tally')
            : d.online ? 'Tally connected' : 'Tally not connected';
        const cta = document.getElementById('tallySetupCta');
        if (cta) cta.textContent = d.is_demo ? 'Demo'
          : conn.online ? 'Connected' : conn.paired ? 'Paired' : 'Set up';
        updateTallyWizardStatus(d);
        if (d.hosted && !d.is_demo) {
          const queued = conn.queued_jobs ? ` · ${conn.queued_jobs} queued` : '';
          if (Array.isArray(d.companies) && d.companies.length > 1) {
            el.statusCompany.classList.add('hidden');
            el.companySelect.classList.remove('hidden');
            el.companySelect.innerHTML = d.companies.map(c =>
              `<option value="${escapeHtml(c)}" ${c === state.companyName ? 'selected' : ''}>${escapeHtml(c)}</option>`).join('');
          } else {
            el.statusCompany.classList.remove('hidden');
            if (el.companySelect) el.companySelect.classList.add('hidden');
            el.statusCompany.textContent = conn.paired
              ? `${state.companyName}${queued}`
              : (d.companies && d.companies.length
                  ? `${state.companyName} — pair connector`
                  : 'Register company + pair connector');
          }
        } else if (!d.online && !d.is_demo) {
          el.statusCompany.textContent = 'Click to connect Tally';
          el.statusCompany.classList.remove('hidden');
          if (el.companySelect) el.companySelect.classList.add('hidden');
        } else if (needsCompany) {
          el.statusCompany.textContent = 'Open a company in TallyPrime';
          el.statusCompany.classList.remove('hidden');
          if (el.companySelect) el.companySelect.classList.add('hidden');
        } else if (el.companySelect && Array.isArray(d.companies) && d.companies.length > 1) {
          el.statusCompany.classList.add('hidden');
          el.companySelect.classList.remove('hidden');
          el.companySelect.innerHTML = d.companies.map(c => {
            const sel = c === state.companyName ? 'selected' : '';
            const label = c === state.companyName ? `${c} (${state.knownMasters.length} Ledgers)` : c;
            return `<option value="${escapeHtml(c)}" ${sel}>${escapeHtml(label)}</option>`;
          }).join('');
        } else {
          el.statusCompany.classList.remove('hidden');
          if (el.companySelect) el.companySelect.classList.add('hidden');
          el.statusCompany.textContent = `Company: ${state.companyName} (${state.knownMasters.length} Ledgers)`;
        }

        if (needsCompany && !state.noCompanyWarned) {
          state.noCompanyWarned = true;
          showToast('TallyPrime is running, but no company is open. Open your company in Tally, then test the connection.', 'error');
        } else if (!needsCompany) {
          state.noCompanyWarned = false;
        }
      }
    } catch (err) {
      console.warn('Status check failed:', err);
    }
  }

  // ==========================================================================
  // FILE UPLOAD & PROCESSING
  // ==========================================================================
  function setupEventListeners() {
    // Drag & Drop
    document.getElementById('p2ContactSearch')?.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing) document.getElementById('btnP2ContactSearch').click();
    });
    const exportsMenu = document.getElementById('contactExports');
    exportsMenu?.addEventListener('keydown', e => {
      if (e.key === 'Escape') {
        exportsMenu.open = false;
        exportsMenu.querySelector('summary').focus();
      }
    });
    document.addEventListener('click', e => {
      if (exportsMenu?.open && (!exportsMenu.contains(e.target) || e.target.closest('button'))) exportsMenu.open = false;
    });
    const dz = el.dropZone;
    ['dragenter', 'dragover'].forEach(name => {
      dz.addEventListener(name, (e) => { e.preventDefault(); e.stopPropagation(); dz.classList.add('dragover'); });
    });
    ['dragleave', 'drop'].forEach(name => {
      dz.addEventListener(name, (e) => { e.preventDefault(); e.stopPropagation(); dz.classList.remove('dragover'); });
    });
    dz.addEventListener('drop', (e) => {
      const files = e.dataTransfer.files;
      if (files && files.length > 1) {
        handleBatchUpload(files);
      } else if (files && files[0]) {
        handleFileUpload(files[0]);
      }
    });
    dz.addEventListener('click', (event) => {
      if (event.target === el.fileInput) return;
      if (event.target.closest('#btnCameraSnap')) document.getElementById('cameraInput').click();
      else el.fileInput.click();
    });
    el.fileInput.addEventListener('change', (e) => {
      const files = e.target.files;
      const picked = files ? [...files] : [];
      e.target.value = '';
      if (picked.length > 1) { handleBatchUpload(picked); return; }
      if (picked[0]) { handleFileUpload(picked[0]); return; }
      if (files && files.length > 1) {
        handleBatchUpload(files);
      } else if (files && files[0]) {
        handleFileUpload(files[0]);
      }
    });

    // Theme Toggle
    if (el.btnThemeToggle) {
      el.btnThemeToggle.addEventListener('click', toggleTheme);
    }
    if (el.companySelect) {
      el.companySelect.addEventListener('change', async (e) => {
        const chosen = e.target.value;
        if (!chosen) return;
        try {
          const res = await fetch('/api/company/select', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ company: chosen }),
          });
          const json = await res.json();
          if (json.success && json.data) {
            state.companyName = json.data.company;
            state.knownMasters = json.data.masters || [];
            showToast(`Switched Tally company to "${state.companyName}" (${state.knownMasters.length} Ledgers)`, 'success');
            await fetchTallyStatus();
            if (state.vouchers && state.vouchers.length > 0 && state.currentStep === 2) {
              renderFileAccountBar();
              recalculateVouchers();
              renderVouchers();
            }
          } else {
            showToast(json.error || 'Failed to switch company.', 'error');
          }
        } catch (err) {
          showToast('Error switching Tally company.', 'error');
        }
      });
    }

    // Engine Selector Buttons
    if (el.engineBtnLocal && el.engineBtnLlm) {
      el.engineBtnLocal.addEventListener('click', () => setEngine('local'));
      el.engineBtnLlm.addEventListener('click', () => setEngine('llm'));
    }

    // Navigation & Studio
    if (el.userProfilePill && el.userProfileDropdown) {
      el.userProfilePill.addEventListener('click', (e) => {
        e.stopPropagation();
        const isOpen = !el.userProfileDropdown.classList.contains('hidden');
        if (isOpen) closeUserMenu();
        else {
          el.userProfileDropdown.classList.remove('hidden');
          el.userProfilePill.setAttribute('aria-expanded', 'true');
        }
      });
    }
    if (el.btnMenuProfile) el.btnMenuProfile.addEventListener('click', openProfileModal);
    if (el.btnMenuHistory) el.btnMenuHistory.addEventListener('click', openHistoryModal);
    if (el.btnBackFromProfile) el.btnBackFromProfile.addEventListener('click', () => setStep(state.currentStep || 1));
    if (el.btnBackFromHistory) el.btnBackFromHistory.addEventListener('click', () => setStep(state.currentStep || 1));
    if (el.historyTypeTabs) {
      el.historyTypeTabs.addEventListener('click', (e) => {
        const btn = e.target.closest('.filter-tab');
        if (!btn) return;
        el.historyTypeTabs.querySelectorAll('.filter-tab').forEach(t => t.classList.remove('active'));
        btn.classList.add('active');
        state.historyFilter = btn.dataset.ftype || 'all';
        renderHistoryModal();
      });
    }
    if (el.btnClearHistory) {
      el.btnClearHistory.addEventListener('click', async () => {
        try {
          const res = await fetch('/api/user/history/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
          const data = await res.json();
          if (data.success) {
            state.userHistory = [];
            state.userHistoryCounts = data.counts;
            renderHistoryModal();
            showToast('Processing history cleared.', 'info');
          }
        } catch (err) {
          showToast('Failed to clear history.', 'error');
        }
      });
    }
    document.addEventListener('click', (e) => {
      if (!e.target.closest('#userMenuWrap')) closeUserMenu();
    });
    // Mobile navigation drawer (hamburger) + Escape closes menus
    const btnMobileNav = document.getElementById('btnMobileNav');
    const suiteNavBar = document.getElementById('suiteNavBar');
    const navScrim = document.getElementById('navScrim');
    function setMobileNav(open) {
      if (!suiteNavBar || !btnMobileNav) return;
      suiteNavBar.classList.toggle('tb-nav-open', open);
      if (navScrim) navScrim.classList.toggle('hidden', !open);
      const wasOpen = btnMobileNav.getAttribute('aria-expanded') === 'true';
      if (wasOpen !== open) {
        document.body.classList.toggle('overflow-hidden', open);
        document.documentElement.classList.toggle('overflow-hidden', open);
        document.querySelector('.top-nav').inert = open;
        document.getElementById('mainContent').inert = open;
        if (open) document.getElementById('btnMobileNavClose').focus();
        else btnMobileNav.focus();
      }
      btnMobileNav.setAttribute('aria-expanded', String(open));
      btnMobileNav.setAttribute('aria-label', open ? 'Close navigation menu' : 'Open navigation menu');
    }
    if (btnMobileNav) btnMobileNav.addEventListener('click', (e) => {
      e.stopPropagation();
      setMobileNav(!suiteNavBar.classList.contains('tb-nav-open'));
    });
    matchMedia('(max-width: 900px)').addEventListener('change', () => setMobileNav(false));
    if (navScrim) navScrim.addEventListener('click', () => setMobileNav(false));
    const btnNavClose = document.getElementById('btnMobileNavClose');
    if (btnNavClose) btnNavClose.addEventListener('click', () => setMobileNav(false));
    if (suiteNavBar) suiteNavBar.addEventListener('click', (e) => {
      if (e.target.closest('.tb-nav-item')) setMobileNav(false);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { closeUserMenu(); setMobileNav(false); }
    });

    el.btnBackToUpload.addEventListener('click', () => setStep(1));
    el.btnAddVoucher.addEventListener('click', addNewVoucher);
    el.btnAutoBalanceAll.addEventListener('click', autoBalanceAllVouchers);
    el.btnExportExcel.addEventListener('click', exportVouchersExcel);

    // File-Level Tally Account Bar
    if (el.fileAccountInput) {
      el.fileAccountInput.addEventListener('input', (e) => {
        const val = e.target.value;
        showAutocomplete(el.fileAccountInput, state.knownMasters, (chosen) => {
          applyFileAccountLedger(chosen, true);
          showToast(`Tally Account for entire file set to: "${chosen}"`, 'success');
        });
        // Live sync typed value without re-rendering full list on every keystroke
        if (state.fileAccount) {
          state.fileAccount.ledger = val;
        }
      });
      el.fileAccountInput.addEventListener('change', (e) => {
        const val = e.target.value.trim();
        if (val) {
          const exact = (state.knownMasters || []).find(
            m => m.trim().toLowerCase() === val.toLowerCase()
          );
          applyFileAccountLedger(exact || val, !!exact);
        }
      });
    }

    if (el.btnFileAccountToggleMode) {
      el.btnFileAccountToggleMode.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (!state.fileAccount) return;
        const isExact = (state.knownMasters || []).some(
          m => m.trim().toLowerCase() === (state.fileAccount.ledger || '').trim().toLowerCase()
        );
        if (!isExact) {
          const closest = getClosestExistingMaster(state.fileAccount.raw_name || state.fileAccount.ledger, state.knownMasters);
          if (closest && closest.master) {
            applyFileAccountLedger(closest.master, true);
            showToast(`Mapped file account to existing Tally master: "${closest.master}"`, 'success');
          } else {
            el.fileAccountInput.focus();
            showAutocomplete(el.fileAccountInput, state.knownMasters, (chosen) => {
              applyFileAccountLedger(chosen, true);
              showToast(`Tally Account for entire file set to: "${chosen}"`, 'success');
            });
          }
        } else {
          const raw = state.fileAccount.raw_name || state.fileAccount.ledger;
          applyFileAccountLedger(raw, false);
          showToast(`Switched file account to Create New Ledger: "${raw}"`, 'info');
        }
      });
    }

    // Filters & Search
    el.filterSearchInput.addEventListener('input', (e) => {
      state.searchQuery = e.target.value.toLowerCase().trim();
      state._lastSelectVoucher = null;
      renderVouchers();
    });

    el.voucherTypeFilterTabs.addEventListener('click', (e) => {
      if (e.target.classList.contains('filter-tab')) {
        el.voucherTypeFilterTabs.querySelectorAll('.filter-tab').forEach(t => t.classList.remove('active'));
        e.target.classList.add('active');
        state.activeFilter = e.target.dataset.vtype;
        state._lastSelectVoucher = null;
        renderVouchers();
      }
    });

    // Commit Button
    el.btnCommitToTally.addEventListener('click', handleCommitToTally);
    document.getElementById('btnConfirmPostYes')?.addEventListener('click', doPostSelectedToTally);
    document.getElementById('btnConfirmPostCancel')?.addEventListener('click', () =>
      document.getElementById('confirmPostModal')?.classList.add('hidden'));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') document.getElementById('confirmPostModal')?.classList.add('hidden');
    });
    document.getElementById('confirmPostModal')?.addEventListener('click', (e) => {
      if (e.target.id === 'confirmPostModal') e.target.classList.add('hidden');
    });
    if (el.tabPending) el.tabPending.addEventListener('click', () => setVoucherStatusTab('pending'));
    if (el.tabCompleted) el.tabCompleted.addEventListener('click', () => setVoucherStatusTab('completed'));
    if (el.checkSelectAllReady) el.checkSelectAllReady.addEventListener('change', (e) => {
      renderedVouchers().filter(isReadyVoucher).forEach(v => { v._selected = e.target.checked; });
      renderVouchers();
      saveDraftState();
    });
    document.getElementById('btnToggleCompact')?.addEventListener('click', (e) => {
      state.compactList = !state.compactList;
      e.target.textContent = state.compactList ? 'Card view' : 'Compact list';
      renderVouchers();
    });
    if (el.btnClearSelection) el.btnClearSelection.addEventListener('click', () => {
      state._lastSelectVoucher = null;
      state.vouchers.forEach(v => { v._selected = false; });
      renderVouchers();
      saveDraftState();
    });

    // Results Modal
    el.btnCloseResultsModal.addEventListener('click', () => el.resultsModal.classList.add('hidden'));
    el.btnFinishProcess.addEventListener('click', () => {
      el.resultsModal.classList.add('hidden');
      const pendingLeft = state.vouchers.some(v => !isCompletedVoucher(v));
      setStep(2);
      setVoucherStatusTab(pendingLeft ? 'pending' : 'completed');
    });
    if (el.btnResumeDraft) {
      el.btnResumeDraft.addEventListener('click', resumeSavedDraft);
    }
    if (el.btnDiscardDraft) {
      el.btnDiscardDraft.addEventListener('click', () => {
        clearDraftState();
        state.vouchers = [];
        state.currentFilename = '';
        state.fileAccount = null;
        renderResumeDraftBanner();
        showToast('Saved draft discarded.', 'info');
      });
    }
    if (el.btnReviewFailed) {
      el.btnReviewFailed.addEventListener('click', () => {
        el.resultsModal.classList.add('hidden');
        const firstFailed = document.querySelector('.voucher-card.failed-card');
        if (firstFailed) {
          firstFailed.scrollIntoView({ behavior: scrollBehavior(), block: 'center' });
        }
      });
    }
    el.btnDownloadAuditLog.addEventListener('click', downloadAuditLog);

    // Close autocomplete on click outside
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.autocomplete-portal') && !e.target.closest('.has-autocomplete')) {
        closeAutocomplete();
      }
    });
  }

  function setStep(step) {
    state.currentStep = step;
    if (el.viewProfile) el.viewProfile.classList.add('hidden');
    if (el.viewHistory) el.viewHistory.classList.add('hidden');
    [el.step1, el.step2, el.step3].forEach((s, idx) => {
      if (idx + 1 === step) s.classList.add('active');
      else s.classList.remove('active');
    });

    if (!state.authenticated) {
      el.viewUpload.classList.add('hidden');
      el.viewReview.classList.add('hidden');
      el.viewAuth.classList.remove('hidden');
      return;
    }

    el.viewAuth.classList.add('hidden');
    syncNavActive('bridge');
    if (step === 1) {
      el.viewUpload.classList.remove('hidden');
      el.viewReview.classList.add('hidden');
      renderResumeDraftBanner();
    } else {
      el.viewUpload.classList.add('hidden');
      el.viewReview.classList.remove('hidden');
    }
  }

  // ==========================================================================
  // WORKSPACE DRAFT PERSISTENCE (SURVIVES BACK / REFRESH / PARTIAL FAILURES)
  // ==========================================================================
  // A draft belongs to exactly one (account, workspace, client).
  // The old email-only key leaked the resume banner (and the draft
  // itself) into every other workspace/client of the same login —
  // critic P0, screenshot 06. Legacy keys are deleted, never read:
  // their scope is unknowable, so resuming one anywhere is unsafe.
  function currentDraftScope() {
    const email = (state.user && state.user.email)
      ? state.user.email.toLowerCase() : 'guest';
    const workspace = (state.account && state.account.workspace_id)
      || (state.isDemo ? 'demo' : '');
    const sel = document.getElementById('globalClientSelect');
    const client = sel && sel.value && sel.value !== '__new__'
      ? sel.value
      : ((state.account && state.account.selected_client) || '');
    return { email, workspace, workspaceName:
      (state.account && state.account.workspace_name) || '',
      client: client || '' };
  }
  function draftStorageKey(scope) {
    const sc = scope || currentDraftScope();
    return 'tallybridge_draft_v2_' + encodeURIComponent(sc.email)
      + '_' + encodeURIComponent(sc.workspace || 'none')
      + '_' + encodeURIComponent(sc.client || '__all_clients__');
  }
  function getDraftStorageKey() { return draftStorageKey(); }
  function purgeLegacyDraftKey() {
    try {
      const email = (state.user && state.user.email)
        ? state.user.email.toLowerCase() : 'guest';
      localStorage.removeItem(`tallybridge_draft_${email}`);
    } catch (err) { /* ignore */ }
  }
  function sameDraftScope(a, b) {
    return Boolean(a && b && a.email === b.email
      && a.workspace === b.workspace && (a.client || '') === (b.client || ''));
  }
  // Called before new vouchers replace/extend the in-memory list
  // (upload, typed entry): the list now belongs to the current
  // workspace+client. Any previous scope's draft stays saved under
  // its own key and is only offered again back in that scope.
  function claimDraftScope() {
    if (state.vouchers && state.vouchers.length
        && (!state._draftScope
            || !sameDraftScope(state._draftScope, currentDraftScope()))) {
      if (state._draftScope) saveDraftState();  // persist under its own scope first
      state.vouchers = [];
      state.currentFilename = '';
      state.fileAccount = null;
    }
    state._draftScope = currentDraftScope();
    return state._draftScope;
  }

  function saveDraftState() {
    if (!state.authenticated || !state.vouchers || !state.vouchers.length) return;
    try {
      if (!state._draftScope) state._draftScope = currentDraftScope();
      const scope = state._draftScope;
      const payload = {
        filename: state.currentFilename || 'Document',
        ocrEngine: state.ocrEngine,
        fileAccount: state.fileAccount,
        vouchers: state.vouchers,
        savedAt: Date.now(),
        scope: { email: scope.email, workspace: scope.workspace,
                 workspaceName: scope.workspaceName || '',
                 client: scope.client || '' },
      };
      localStorage.setItem(draftStorageKey(scope), JSON.stringify(payload));
      purgeLegacyDraftKey();
    } catch (err) {
      // Ignore storage quota errors
    }
  }

  function loadDraftState() {
    if (!state.authenticated) return null;
    purgeLegacyDraftKey();
    try {
      const scope = currentDraftScope();
      const raw = localStorage.getItem(draftStorageKey(scope));
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || !Array.isArray(parsed.vouchers) || parsed.vouchers.length === 0) return null;
      // Defence in depth: even under the scoped key, refuse a payload
      // whose recorded scope is not the active workspace+client.
      if (!parsed.scope || !sameDraftScope(parsed.scope, scope)) return null;
      return parsed;
    } catch (err) {
      return null;
    }
  }

  function clearDraftState() {
    try {
      localStorage.removeItem(draftStorageKey(
        state._draftScope && sameDraftScope(state._draftScope, currentDraftScope())
          ? state._draftScope : currentDraftScope()));
      purgeLegacyDraftKey();
    } catch (err) {
      // ignore
    }
    state._draftScope = null;
  }

  function renderResumeDraftBanner() {
    if (!el.resumeDraftBanner) return;
    const scope = currentDraftScope();
    const inMemory = (state.vouchers && state.vouchers.length > 0
        && state._draftScope && sameDraftScope(state._draftScope, scope))
      ? {
          filename: state.currentFilename || 'Document',
          vouchers: state.vouchers,
          savedAt: Date.now(),
          scope,
        }
      : null;
    const draft = inMemory || loadDraftState();

    if (!draft || !draft.vouchers || draft.vouchers.length === 0) {
      el.resumeDraftBanner.classList.add('hidden');
      return;
    }

    const total = draft.vouchers.length;
    const posted = draft.vouchers.filter(v => v._pushStatus === 'SUCCESS').length;
    const failed = draft.vouchers.filter(v => v._pushStatus === 'FAILED').length;
    const pending = total - posted - failed;

    if (posted === total) {
      el.resumeDraftBanner.classList.add('hidden');
      return;
    }

    const parts = [`${total} total`];
    if (posted > 0) parts.push(`${posted} posted`);
    if (failed > 0) parts.push(`${failed} failed`);
    if (pending > 0 && (posted > 0 || failed > 0)) parts.push(`${pending} pending`);

    const scopeLabel = [scope.workspaceName || 'This workspace',
      scope.client ? `client ${scope.client}` : 'all clients'].join(' \u00b7 ');
    el.resumeDraftTitle.textContent = `Resume "${draft.filename}"`;
    el.resumeDraftSub.textContent = `${scopeLabel} \u2014 ${parts.join(' \u2022 ')} \u2014 your edits and failed-record errors are preserved. Drafts never carry across workspaces or clients.`;
    el.resumeDraftBanner.classList.remove('hidden');
  }

  function resumeSavedDraft() {
    const scope = currentDraftScope();
    if (!state.vouchers || state.vouchers.length === 0
        || !state._draftScope || !sameDraftScope(state._draftScope, scope)) {
      const draft = loadDraftState();
      if (!draft) { renderResumeDraftBanner(); return; }
      state.vouchers = draft.vouchers;
      state._draftScope = scope;
      state.currentFilename = draft.filename || 'Document';
      state.fileAccount = draft.fileAccount || null;
      if (draft.ocrEngine) state.ocrEngine = draft.ocrEngine;
    }
    el.currentDocFilename.textContent = state.currentFilename;
    if (el.hudEngineBadge) {
      const isLocal = state.ocrEngine === 'local';
      el.hudEngineBadge.textContent = isLocal ? 'Local' : 'Cloud';
      el.hudEngineBadge.classList.toggle('cloud', !isLocal);
    }
    setStep(2);
    renderFileAccountBar();
    recalculateVouchers();
    renderVouchers();
    saveDraftState();
  }

  function setEngine(engine) {
    state.ocrEngine = engine;
    el.engineBtnLocal?.setAttribute('aria-pressed', String(engine === 'local'));
    el.engineBtnLlm?.setAttribute('aria-pressed', String(engine === 'llm'));
    if (engine === 'llm') document.getElementById('aiEngineCard').open = true;
    if (engine === 'local') {
      if (el.engineBtnLocal) el.engineBtnLocal.classList.add('active');
      if (el.engineBtnLlm) el.engineBtnLlm.classList.remove('active');
      showToast('Processing Mode: Local (Offline)', 'info');
    } else {
      if (el.engineBtnLlm) el.engineBtnLlm.classList.add('active');
      if (el.engineBtnLocal) el.engineBtnLocal.classList.remove('active');
      showToast('Processing Mode: Cloud', 'info');
    }
  }

  function showParsingOverlay(filename) {
    const isLocal = state.ocrEngine === 'local';
    el.parsingTitle.textContent = isLocal ? 'Processing Locally...' : 'Processing in Cloud...';
    el.parsingFilename.textContent = `Analyzing: ${filename} (${isLocal ? 'Local Mode' : 'Cloud Mode'})`;
    el.parsingOverlay.classList.remove('hidden');
    el.stepParse1.className = 'step-row done';
    el.stepParse2.className = 'step-row in-progress';
    el.stepParse3.className = 'step-row';
    el.stepParse4.className = 'step-row';

    setTimeout(() => {
      el.stepParse2.className = 'step-row done';
      el.stepParse3.className = 'step-row in-progress';
    }, 400);
  }

  function hideParsingOverlay() {
    el.parsingOverlay.classList.add('hidden');
  }

  let pendingPasswordSubmit = null;

  function openFilePasswordModal(displayName, errorMsg, onSubmit) {
    pendingPasswordSubmit = onSubmit || null;
    const modal = document.getElementById('filePasswordModal');
    const fnameEl = document.getElementById('pwModalFilename');
    const errEl = document.getElementById('pwModalError');
    const inputEl = document.getElementById('pwModalInput');
    if (!modal || !inputEl) {
      showToast(errorMsg || 'This file is password-protected. Enter the password under Protected File Password Options.', 'error');
      return;
    }
    if (fnameEl) fnameEl.textContent = displayName || 'This file';
    if (errEl) {
      if (errorMsg) {
        errEl.textContent = errorMsg;
        errEl.classList.remove('hidden');
      } else {
        errEl.textContent = '';
        errEl.classList.add('hidden');
      }
    }
    inputEl.value = '';
    modal.classList.remove('hidden');
    setTimeout(() => inputEl.focus(), 50);
  }

  function closeFilePasswordModal() {
    const modal = document.getElementById('filePasswordModal');
    if (modal) modal.classList.add('hidden');
    pendingPasswordSubmit = null;
  }

  (function bindFilePasswordModal() {
    const form = document.getElementById('pwModalForm');
    const cancelBtn = document.getElementById('pwModalCancelBtn');
    const inputEl = document.getElementById('pwModalInput');
    if (cancelBtn) cancelBtn.addEventListener('click', closeFilePasswordModal);
    if (form) {
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        const cb = pendingPasswordSubmit;
        const pw = inputEl ? inputEl.value.trim() : '';
        if (!cb || !pw) return;
        closeFilePasswordModal();
        cb(pw);
      });
    }
  })();

  async function handleFileUpload(file, passwordOverride) {
    state.currentFilename = file.name;
    showParsingOverlay(file.name);

    const reader = new FileReader();
    reader.onload = async function (evt) {
      const b64Data = evt.target.result;
      const pdfPassword = (passwordOverride !== undefined ? passwordOverride : (el.pdfPassword ? el.pdfPassword.value.trim() : '')) || undefined;

      try {
        const res = await fetch('/api/parse', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            filename: file.name,
            file_data: b64Data,
            password: pdfPassword,
            pdf_password: pdfPassword,
            ocr_engine: state.ocrEngine, cloud_consent: !!(document.getElementById('cloudConsent')||{}).checked,
          }),
        });

        let json = await res.json();
        // Slow OCR: server returns 202 + poll URL instead of holding
        // the request open past proxy timeouts. Poll until done.
        const _pollStart = Date.now();
        while (json && json.status === 'processing' && json.poll_url) {
          if (Date.now() - _pollStart > 15 * 60 * 1000) {
            json = { success: false, error: 'Still processing after 15 minutes. Please retry, or upload CSV/Excel for instant parsing.' };
            break;
          }
          await new Promise(r => setTimeout(r, 3000));
          const _pollUrl = json.poll_url;
          const pres = await fetch(_pollUrl);
          json = await pres.json();
        }
        hideParsingOverlay();

        if (json.success) {
          handleParseSuccess(json);
        } else if (json.error_code === 'PASSWORD_REQUIRED' || json.error_code === 'PASSWORD_INVALID') {
          openFilePasswordModal(
            file.name,
            json.error_code === 'PASSWORD_INVALID'
              ? (json.error || 'Incorrect password. Please try again.')
              : '',
            (enteredPw) => handleFileUpload(file, enteredPw)
          );
        } else {
          showToast(json.error || 'Failed to parse document.', 'error');
          refreshAccount();
        }
      } catch (err) {
        hideParsingOverlay();
        showToast(`Server communication error: ${err.message}`, 'error');
      }
    };
    reader.readAsDataURL(file);
  }

  async function loadSampleFile(sampleName) {
    state.currentFilename = sampleName;
    showParsingOverlay(sampleName);

    try {
      const res = await fetch('/api/sample/load', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sample_name: sampleName,
          ocr_engine: state.ocrEngine, cloud_consent: !!(document.getElementById('cloudConsent')||{}).checked,
        }),
      });
      const json = await res.json();
      hideParsingOverlay();

      if (json.success) {
        handleParseSuccess(json);
      } else {
        showToast(json.error || 'Failed to load sample.', 'error');
      }
    } catch (err) {
      hideParsingOverlay();
      showToast(`Error loading sample: ${err.message}`, 'error');
    }
  }

  function handleParseSuccess(json) {
    if (json.credit_balance !== undefined && json.credit_balance !== null
        && state.account) {
      state.account.credit_balance = json.credit_balance;
      renderCreditsPill();
      showToast(json.credits_charged
        ? `Parsed — ${json.credits_charged} ${creditWord(json.credits_charged)} charged · balance ${json.credit_balance}.`
        : `Parsed — no credit charged (parsing is included)${json.credit_balance != null ? ' · balance ' + json.credit_balance : ''}.`, 'success');
    }
    state._draftScope = currentDraftScope();
    state.vouchers = json.vouchers || [];
    state.voucherStatusTab = 'pending';
    state.compactList = state.vouchers.length > 30;
    state._lastSelectVoucher = null;
    state.expandedIndex = null;
    state.compactLimit = 100;
    markDuplicatesAndSource();
    state.vouchers.forEach(v => { if (isReadyVoucher(v)) v._selected = true; });
    const dupCount = state.vouchers.filter(v => v._duplicateOfCompleted).length;
    if (dupCount) setTimeout(() => showToast(`${dupCount} ${voucherWord(dupCount)} look like duplicates of already-posted entries — held in Pending for your review.`, 'error'), 600);
    if (json.known_masters) {
      state.knownMasters = json.known_masters;
    }
    state.fileAccount = json.file_account || null;
    state.currentFilename = json.filename || '';
    el.currentDocFilename.textContent = json.filename || 'Imported entries';
    if (el.hudEngineBadge) {
      const isLocal = (json.engine_used && /baidu|offline|local/i.test(json.engine_used)) || state.ocrEngine === 'local';
      el.hudEngineBadge.textContent = isLocal ? 'Local' : 'Cloud';
      el.hudEngineBadge.classList.toggle('cloud', !isLocal);
    }
    updateComplianceHud(json.compliance_audit);
    showToast(`Successfully extracted ${state.vouchers.length} vouchers!`, 'success');
    setStep(2);
    renderFileAccountBar();
    recalculateVouchers();
    renderVouchers();
    saveDraftState();
  }

  function applyFileAccountLedger(newLedger, isMatched) {
    if (!state.fileAccount) return;
    state.fileAccount.ledger = newLedger;
    state.fileAccount.is_matched = !!isMatched;
    state.fileAccount.matched_master = isMatched ? newLedger : null;
    state.fileAccount.create_as_new = !isMatched;

    let updatedCount = 0;
    state.vouchers.forEach(v => {
      (v.entries || []).forEach(entry => {
        if (entry.is_file_account) {
          entry.ledger = newLedger;
          entry.is_matched = !!isMatched;
          entry.matched_master = isMatched ? newLedger : null;
          entry.create_as_new = !isMatched;
          updatedCount++;
        }
      });
    });

    renderFileAccountBar();
    recalculateVouchers();
    renderVouchers();
    return updatedCount;
  }

  function renderFileAccountBar() {
    if (!el.fileAccountBar) return;
    if (!state.fileAccount || !state.fileAccount.ledger) {
      el.fileAccountBar.classList.add('hidden');
      return;
    }

    el.fileAccountBar.classList.remove('hidden');
    const fa = state.fileAccount;
    const currentLedger = fa.ledger || '';
    el.fileAccountInput.value = currentLedger;

    const syncedCount = state.vouchers.reduce(
      (acc, v) => acc + (v.entries || []).filter(e => e.is_file_account).length,
      0
    );
    if (el.fileAccountSub) {
      el.fileAccountSub.textContent = `Applied to ${syncedCount} record${syncedCount === 1 ? '' : 's'} in this file`;
    }

    const isExactMatch = (state.knownMasters || []).some(
      m => m.trim().toLowerCase() === currentLedger.trim().toLowerCase()
    );

    if (isExactMatch) {
      el.fileAccountStatusRow.innerHTML = `
        <span class="status-tag tag-existing">✔ Existing Tally Ledger</span>
      `;
      if (el.btnFileAccountToggleMode) {
        el.btnFileAccountToggleMode.textContent = '+ Create as New Ledger';
      }
    } else {
      const closest = getClosestExistingMaster(fa.raw_name || currentLedger, state.knownMasters);
      let closestHtml = '';
      if (closest && closest.score >= 40) {
        const safeMaster = escapeHtml(closest.master);
        closestHtml = `
          <div class="closest-suggestion-bar">
            <span class="spark">⚡ Most Relevant Tally Account:</span>
            <button type="button" class="btn-use-match" id="btnUseFileAccountMatch" data-master="${safeMaster}">
              Use "${safeMaster}" (${closest.score}%)
            </button>
          </div>
        `;
      }
      el.fileAccountStatusRow.innerHTML = `
        <span class="status-tag tag-new">🆕 New Ledger (will create in Tally)</span>
        ${closestHtml}
      `;
      const btnUse = document.getElementById('btnUseFileAccountMatch');
      if (btnUse) {
        btnUse.addEventListener('click', (e) => {
          e.preventDefault();
          e.stopPropagation();
          const chosen = btnUse.dataset.master;
          applyFileAccountLedger(chosen, true);
          showToast(`Applied "${chosen}" as the Tally Account for all ${syncedCount} records!`, 'success');
        });
      }
      if (el.btnFileAccountToggleMode) {
        el.btnFileAccountToggleMode.textContent = 'Select existing ledger';
      }
    }
  }

  // ==========================================================================
  // LEDGER INTELLIGENCE & MATCHING ENGINE
  // ==========================================================================
  function computeDiceSimilarity(s1, s2) {
    if (s1 === s2) return 1.0;
    if (s1.length < 2 || s2.length < 2) return 0.0;
    const getBigrams = str => {
      const bigrams = new Map();
      for (let i = 0; i < str.length - 1; i++) {
        const bigram = str.substring(i, i + 2);
        bigrams.set(bigram, (bigrams.get(bigram) || 0) + 1);
      }
      return bigrams;
    };
    const b1 = getBigrams(s1);
    const b2 = getBigrams(s2);
    let intersection = 0;
    b1.forEach((count, bigram) => {
      if (b2.has(bigram)) intersection += Math.min(count, b2.get(bigram));
    });
    return (2.0 * intersection) / ((s1.length - 1) + (s2.length - 1));
  }

  function getLedgerMatchInfo(name, knownMasters) {
    if (!name || typeof name !== 'string') {
      return { isMatched: false, matchedMaster: null, suggestedMaster: null, score: 0 };
    }
    const clean = name.trim().toLowerCase();
    if (!clean) {
      return { isMatched: false, matchedMaster: null, suggestedMaster: null, score: 0 };
    }
    if (!knownMasters || knownMasters.length === 0) {
      return { isMatched: false, matchedMaster: null, suggestedMaster: null, score: 0 };
    }

    // Exact match check (case-insensitive)
    const exact = knownMasters.find(m => m.trim().toLowerCase() === clean);
    if (exact) {
      return { isMatched: true, matchedMaster: exact, suggestedMaster: null, score: 100 };
    }

    // Fuzzy matching against known masters
    const isTargetBank = /bank|hdfc|sbi|icici|axis|kotak|pnb|canara/.test(clean);
    let best = null;
    let bestScore = 0;

    const noiseWords = new Set(['india', 'pvt', 'ltd', 'limited', 'account', 'a/c', 'ac', 'the', 'of', 'and', '&', 'services', 'solutions', 'co', 'corp']);
    const targetWords = clean.replace(/[^a-z0-9]/g, ' ').split(/\s+/).filter(w => w && !noiseWords.has(w));
    const targetSet = new Set(targetWords);

    for (const master of knownMasters) {
      const mClean = master.trim().toLowerCase();
      const isMasterBank = /bank|hdfc|sbi|icici|axis|kotak|pnb|canara/.test(mClean);

      // Guard: non-bank target shouldn't match bank master
      if (!isTargetBank && isMasterBank) continue;

      let score = 0;
      if (mClean === clean) {
        score = 100;
      } else {
        const mWords = mClean.replace(/[^a-z0-9]/g, ' ').split(/\s+/).filter(w => w && !noiseWords.has(w));
        const mSet = new Set(mWords);

        // Word overlap
        let overlap = 0;
        targetSet.forEach(w => { if (mSet.has(w)) overlap++; });
        const totalUnion = new Set([...targetSet, ...mSet]).size;
        const jaccard = totalUnion > 0 ? (overlap / totalUnion) * 100 : 0;

        // Substring match boost
        let subBoost = 0;
        if (clean.includes(mClean) || mClean.includes(clean)) {
          subBoost = 25;
        }

        // Letter bigram / Dice coefficient
        const dice = computeDiceSimilarity(clean, mClean) * 100;

        score = Math.round(Math.max(jaccard + subBoost, dice));
      }

      if (score > bestScore) {
        bestScore = score;
        best = master;
      }
    }

    if (bestScore >= 40 && best) {
      return { isMatched: false, matchedMaster: null, suggestedMaster: best, score: Math.min(bestScore, 99) };
    }

    return { isMatched: false, matchedMaster: null, suggestedMaster: null, score: bestScore };
  }

  function getClosestExistingMaster(name, knownMasters) {
    if (!name || typeof name !== 'string' || !knownMasters || knownMasters.length === 0) return null;
    const clean = name.trim().toLowerCase();
    if (!clean) return null;

    const isTargetBank = /bank|hdfc|sbi|icici|axis|kotak|pnb|canara/.test(clean);
    let best = null;
    let bestScore = 0;

    const noiseWords = new Set(['india', 'pvt', 'ltd', 'limited', 'account', 'a/c', 'ac', 'the', 'of', 'and', '&', 'services', 'solutions', 'co', 'corp']);
    const targetWords = clean.replace(/[^a-z0-9]/g, ' ').split(/\s+/).filter(w => w && !noiseWords.has(w));
    const targetSet = new Set(targetWords);

    for (const master of knownMasters) {
      const mClean = master.trim().toLowerCase();
      const isMasterBank = /bank|hdfc|sbi|icici|axis|kotak|pnb|canara/.test(mClean);
      if (!isTargetBank && isMasterBank) continue;

      let score = 0;
      if (mClean === clean) {
        score = 100;
      } else {
        const mWords = mClean.replace(/[^a-z0-9]/g, ' ').split(/\s+/).filter(w => w && !noiseWords.has(w));
        const mSet = new Set(mWords);

        let overlap = 0;
        targetSet.forEach(w => { if (mSet.has(w)) overlap++; });
        const totalUnion = new Set([...targetSet, ...mSet]).size;
        const jaccard = totalUnion > 0 ? (overlap / totalUnion) * 100 : 0;

        let subBoost = 0;
        if (clean.includes(mClean) || mClean.includes(clean)) {
          subBoost = 25;
        }

        const dice = computeDiceSimilarity(clean, mClean) * 100;
        score = Math.round(Math.max(jaccard + subBoost, dice));
      }

      if (score > bestScore) {
        bestScore = score;
        best = master;
      }
    }

    if (bestScore >= 35 && best) {
      return { master: best, score: Math.min(bestScore, 99) };
    }
    return null;
  }

  // ==========================================================================
  // VOUCHER STAGING & CALCULATION ENGINE
  // ==========================================================================

  // ==========================================================================
  // MULTI-SELECT + PENDING/COMPLETED SEGREGATION
  // Mirrors voucher_selection.py; the server re-checks every gate on post.
  // ==========================================================================
  function isCompletedVoucher(v) { return v._pushStatus === 'SUCCESS'; }
  function voucherAmount(v) {
    return (v.entries || []).reduce((sum, e) => {
      const amt = parseFloat(e.amount) || 0;
      return amt > 0 ? sum + amt : sum;
    }, 0);
  }
  function eligibilityReasons(v) {
    if (isCompletedVoucher(v)) return ['Already posted — see Completed'];
    if (v._pushStatus === 'QUEUED') return ['Queued for your connector — it will post automatically'];
    const reasons = [];
    const entries = v.entries || [];
    if (!entries.length || entries.some(e => !(e.ledger || '').trim())) {
      reasons.push('Missing ledger name on an entry line');
    }
    if (entries.length && voucherAmount(v) <= 0) reasons.push('Amount is zero — nothing to post');
    if (v._selected && !hasDupOverride(v)) {
      const fp = voucherFingerprint(v);
      const twin = state.vouchers.some(o => o !== v && o._selected
        && !isCompletedVoucher(o) && voucherFingerprint(o) === fp);
      if (twin) reasons.push('Identical to another selected voucher — deselect one, or override if both are genuine');
    }
    if (v._duplicateOfCompleted && !hasDupOverride(v)) reasons.push('Possible duplicate — same date, reference, amount and party already posted (see Completed history)');
    const total = entries.reduce((sum, e) => sum + (parseFloat(e.amount) || 0), 0);
    if (entries.length && Math.abs(total) >= 0.05) reasons.push('Debits and credits do not balance');
    let conf = (v.confidence !== undefined && v.confidence !== null) ? parseFloat(v.confidence)
      : ((v._confidence !== undefined && v._confidence !== null) ? parseFloat(v._confidence) : null);
    if (conf !== null && !Number.isNaN(conf)) {
      if (conf <= 1) conf *= 100;
      if (conf < 75) reasons.push(`Confidence ${Math.round(conf)}% is below the 75% gate — review individually`);
    }
    if (v.bulk_eligible === false) {
      reasons.push(v.bulk_exclusion_reason || 'Review individually — not eligible for bulk posting');
    }
    const flag = (v.compliance_flags || []).find(f => f && f.severity === 'error');
    if (flag) reasons.push(flag.message || 'Compliance error must be resolved first');
    if (v.blocking_exception) reasons.push(String(v.blocking_exception));
    return reasons;
  }
  function isReadyVoucher(v) { return eligibilityReasons(v).length === 0; }
  // Ledgers on this voucher that synced Tally masters do not contain.
  // Empty when masters are unsynced (unknown, not "all missing").
  function voucherMissingLedgers(v) {
    const masters = state.knownMasters || [];
    if (!masters.length) return [];
    const set = new Set(masters.map(m => String(m).toLowerCase().trim()));
    const missing = [];
    (v.entries || []).forEach(e => {
      const led = (e.ledger || '').trim();
      if (led && !set.has(led.toLowerCase()) && !missing.includes(led)) {
        missing.push(led);
      }
    });
    return missing;
  }
  // Badge truth (critic R3): a voucher whose ledger is not in Tally is
  // not plain "Ready" — it will fail unless the ledger is created or
  // mapped. It stays selectable so the confirm modal can enable
  // auto-create for the batch.
  function voucherBadge(v) {
    if (isCompletedVoucher(v)) return { cls: 'vcard-posted-badge', text: 'Completed' };
    if (v._pushStatus === 'QUEUED') return { cls: 'vcard-ready-badge', text: 'Queued for connector' };
    if (!isReadyVoucher(v)) {
      return { cls: 'vcard-review-badge',
               text: (v._duplicateOfCompleted && !hasDupOverride(v))
                 ? 'Possible duplicate' : 'Needs review' };
    }
    const missing = voucherMissingLedgers(v);
    if (missing.length) {
      return { cls: 'vcard-ledger-badge',
               text: 'Ready — new ' + ledgerWord(missing.length) + ' to create' };
    }
    return { cls: 'vcard-ready-badge', text: 'Ready' };
  }
  function hasDupOverride(v) {
    return !!v._duplicateOverrideFp && v._duplicateOverrideFp === voucherFingerprint(v);
  }
  function voucherFingerprint(v) {
    // Must match server voucher_selection.fingerprint exactly.
    const collapse = x => String(x || '').replace(/\s+/g, ' ').trim().toLowerCase().replace(/^[ .,]+|[ .,]+$/g, '');
    const canonCompany = x => collapse(x).replace(/[^a-z0-9 ]+/g, ' ').replace(/\s+/g, ' ').trim()
      .replace(/ (private limited|pvt ltd|limited|ltd|llp)$/, '');
    const canonDate = raw => {
      const t = String(raw || '').trim();
      const months = {jan:'01',feb:'02',mar:'03',apr:'04',may:'05',jun:'06',jul:'07',aug:'08',sep:'09',oct:'10',nov:'11',dec:'12'};
      let m = t.match(/^(\d{4})-(\d{2})-(\d{2})/); if (m) return m[1]+m[2]+m[3];
      m = t.match(/^(\d{1,2})[\/.-](\d{1,2})[\/.-](\d{4})$/);
      if (m) return m[3]+m[2].padStart(2,'0')+m[1].padStart(2,'0');
      m = t.match(/^(\d{1,2})[\/.-](\d{1,2})[\/.-](\d{2})$/);
      if (m) return '20'+m[3]+m[2].padStart(2,'0')+m[1].padStart(2,'0');
      m = t.match(/^(\d{1,2})[- ]([A-Za-z]{3,})[- ](\d{4})$/);
      if (m && months[m[2].slice(0,3).toLowerCase()]) return m[3]+months[m[2].slice(0,3).toLowerCase()]+m[1].padStart(2,'0');
      return t.replace(/\D/g, '');
    };
    const byLedger = {};
    (v.entries || []).forEach(e => {
      const amt = Math.round((parseFloat(e.amount) || 0) * 100) / 100;
      if (!amt) return;
      const k = collapse(e.ledger);
      byLedger[k] = Math.round(((byLedger[k] || 0) + amt) * 100) / 100;
    });
    const lines = Object.keys(byLedger).filter(k => byLedger[k] !== 0)
      .map(k => `${k}=${byLedger[k].toFixed(2)}`).sort().join(';');
    return [canonCompany(state.companyName), collapse(v.voucher_type),
            canonDate(v.date), collapse(v.reference).replace(/[^a-z0-9]+/g, ''), lines].join('|');
  }
  function completedFingerprints() {
    try { return new Set(JSON.parse(localStorage.getItem('tallybridge_completed_fps') || '[]')); }
    catch (e) { return new Set(); }
  }
  function rememberCompleted(v) {
    try {
      const fps = completedFingerprints();
      fps.add(voucherFingerprint(v));
      localStorage.setItem('tallybridge_completed_fps', JSON.stringify([...fps].slice(-2000)));
    } catch (e) { /* storage unavailable */ }
  }
  function markDuplicatesAndSource() {
    const fps = completedFingerprints();
    state.vouchers.forEach(v => {
      if (v._sourceAmount === undefined) v._sourceAmount = voucherAmount(v);
      v._duplicateOfCompleted = !isCompletedVoucher(v) && fps.has(voucherFingerprint(v));
      if (v._duplicateOfCompleted) v._selected = false;
    });
  }
  function renderedVouchers() {
    const vis = visibleVouchers();
    return state.compactList ? vis.slice(0, state.compactLimit) : vis;
  }
  function visibleVouchers() {
    return state.vouchers.filter(v => {
      if (state.voucherStatusTab === 'completed' ? !isCompletedVoucher(v) : isCompletedVoucher(v)) return false;
      if (state.activeFilter !== 'ALL' && v.voucher_type !== state.activeFilter) return false;
      if (state.searchQuery) {
        const q = state.searchQuery;
        const party = (v.matched_party_ledger || v.party_ledger || '').toLowerCase();
        const narration = (v.narration || '').toLowerCase();
        const ref = (v.reference || '').toLowerCase();
        const hasEntry = (v.entries || []).some(e => (e.ledger || '').toLowerCase().includes(q));
        if (!party.includes(q) && !narration.includes(q) && !ref.includes(q) && !hasEntry) return false;
      }
      return true;
    });
  }
  function fmtINR(n) {
    return '₹' + n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function updateSelectionUI() {
    const fps = completedFingerprints();
    state.vouchers.forEach(v => {
      v._duplicateOfCompleted = !isCompletedVoucher(v) && fps.has(voucherFingerprint(v));
    });
    // A voucher that became ineligible or completed can never stay selected.
    state.vouchers.forEach(v => { if (v._selected && !isReadyVoucher(v)) v._selected = false; });
    const pending = state.vouchers.filter(v => !isCompletedVoucher(v));
    const completed = state.vouchers.filter(isCompletedVoucher);
    const selected = pending.filter(v => v._selected && isReadyVoucher(v));
    const needsReview = pending.filter(v => !isReadyVoucher(v)).length;
    const total = selected.reduce((sum, v) => sum + voucherAmount(v), 0);
    if (el.pendingCount) el.pendingCount.textContent = pending.length;
    if (el.completedCount) el.completedCount.textContent = completed.length;
    if (el.tabPending) {
      el.tabPending.classList.toggle('active', state.voucherStatusTab === 'pending');
      el.tabPending.setAttribute('aria-selected', state.voucherStatusTab === 'pending');
    }
    if (el.tabCompleted) {
      el.tabCompleted.classList.toggle('active', state.voucherStatusTab === 'completed');
      el.tabCompleted.setAttribute('aria-selected', state.voucherStatusTab === 'completed');
    }
    if (el.selectionBar) el.selectionBar.classList.toggle('hidden', state.voucherStatusTab !== 'pending');
    const hiddenSelected = selected.filter(v => !renderedVouchers().includes(v)).length;
    if (el.selectionSummary) {
      const bal = state.account && state.account.registered
        ? state.account.credit_balance : null;
      el.selectionSummary.textContent = selected.length
        ? `${selected.length} selected · ${fmtINR(total)}${bal !== null && !state.localMode ? ` · cost up to ${selected.length} ${creditWord(selected.length)} · balance ${bal}` : ''}${hiddenSelected ? ` (${hiddenSelected} hidden by filter — will also post)` : ''}`
        : '0 selected — tick vouchers to post them together';
    }
    const selectAllLabel = document.querySelector('.select-all-label span');
    if (selectAllLabel) {
      const readyVisible = renderedVouchers().filter(isReadyVoucher).length;
      selectAllLabel.textContent = `Select all ready (visible ${readyVisible})`;
    }
    let dupBulkBtn = document.getElementById('btnDupBulkOverride');
    const dupPending = pending.filter(v => v._duplicateOfCompleted && !hasDupOverride(v));
    if (dupPending.length && el.selectionBar) {
      if (!dupBulkBtn) {
        dupBulkBtn = document.createElement('button');
        dupBulkBtn.type = 'button';
        dupBulkBtn.id = 'btnDupBulkOverride';
        dupBulkBtn.className = 'btn-clear-selection';
        dupBulkBtn.addEventListener('click', () => {
          state.vouchers.forEach(v => {
            if (v._duplicateOfCompleted && !hasDupOverride(v)) { v._duplicateOverrideFp = voucherFingerprint(v); v._selected = isReadyVoucher(v); }
          });
          renderVouchers(); saveDraftState();
        });
        el.selectionBar.appendChild(dupBulkBtn);
      }
      dupBulkBtn.textContent = `Post ${dupPending.length} ${voucherWord(dupPending.length)} anyway — duplicates checked`;
      dupBulkBtn.classList.remove('hidden');
    } else if (dupBulkBtn) dupBulkBtn.classList.add('hidden');
    const compactBtn = document.getElementById('btnToggleCompact');
    if (compactBtn) compactBtn.textContent = state.compactList ? 'Card view' : 'Compact list';
    const footer = document.querySelector('.commit-footer-bar');
    if (footer) footer.classList.toggle('hidden', state.voucherStatusTab === 'completed');
    if (el.selectionNote) {
      el.selectionNote.textContent = needsReview
        ? `${needsReview} need${needsReview === 1 ? 's' : ''} review first (reason on card)`
        : '';
    }
    if (el.btnClearSelection) el.btnClearSelection.classList.toggle('hidden', !selected.length);
    if (el.checkSelectAllReady) {
      const readyVisible = renderedVouchers().filter(isReadyVoucher);
      const selVisible = readyVisible.filter(v => v._selected).length;
      el.checkSelectAllReady.checked = readyVisible.length > 0 && selVisible === readyVisible.length;
      el.checkSelectAllReady.indeterminate = selVisible > 0 && selVisible < readyVisible.length;
      el.checkSelectAllReady.disabled = readyVisible.length === 0;
    }
    if (el.commitCountLabel) el.commitCountLabel.textContent = selected.length;
    if (el.btnCommitToTally) el.btnCommitToTally.disabled = selected.length === 0;
  }
  function setVoucherStatusTab(tab) {
    state.voucherStatusTab = tab;
    state._lastSelectVoucher = null;
    renderVouchers();
  }

  function recalculateVouchers() {
    state.vouchers.forEach((v) => {
      let vDr = 0.0;
      let vCr = 0.0;

      v.entries.forEach(e => {
        const amt = parseFloat(e.amount) || 0.0;
        if (amt < 0) vDr += Math.abs(amt);
        else vCr += amt;
      });

      v.total_debit = Math.round(vDr * 100) / 100;
      v.total_credit = Math.round(vCr * 100) / 100;
      const diff = Math.abs(vDr - vCr);
      v.is_balanced = diff < 0.05;
      v.diff = Math.round(diff * 100) / 100;
    });
    updateReviewSummary();
    saveDraftState();
  }

  // Typed drafts and imported documents share one summary. Reading the entries
  // here preserves the validation result of the workflow that produced them.
  function updateReviewSummary() {
    let globalDr = 0, globalCr = 0;
    const allBalanced = state.vouchers.every(v => v.is_balanced);
    // Calculate matched vs new ledgers
    const masterSet = new Set((state.knownMasters || []).map(m => m.toLowerCase().trim()));
    const matchedLedgers = new Set();
    const newLedgers = new Set();

    state.vouchers.forEach(v => {
      (v.entries || []).forEach(e => {
        const amount = parseFloat(e.amount) || 0;
        if (amount < 0) globalDr -= amount;
        else globalCr += amount;
        const led = (e.ledger || '').trim();
        if (led) {
          if (masterSet.has(led.toLowerCase())) {
            matchedLedgers.add(led.toLowerCase());
          } else {
            newLedgers.add(led.toLowerCase());
          }
        }
      });
      const pLed = (v.matched_party_ledger || v.party_ledger || '').trim();
      if (pLed) {
        if (masterSet.has(pLed.toLowerCase())) {
          matchedLedgers.add(pLed.toLowerCase());
        } else {
          newLedgers.add(pLed.toLowerCase());
        }
      }
    });

    const elMatched = document.getElementById('hudMatchedLedgersCount');
    const elNew = document.getElementById('hudNewLedgersCount');
    if (elMatched) elMatched.textContent = state.tallyOnline || state.isMock ? `${matchedLedgers.size} in Tally` : 'Tally not checked';
    if (elNew) elNew.textContent = state.tallyOnline || state.isMock ? `${newLedgers.size} to create` : `${newLedgers.size} ledgers to verify`;

    // Update HUD
    el.hudVouchersCount.textContent = state.vouchers.length;
    el.hudTotalDr.textContent = `₹${globalDr.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    el.hudTotalCr.textContent = `₹${globalCr.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

    if (allBalanced && state.vouchers.length > 0) {
      el.hudBalanceBadge.className = 'balance-indicator-badge balanced';
      el.hudBalanceBadge.textContent = 'Balanced — debits equal credits';
    } else {
      el.hudBalanceBadge.className = 'balance-indicator-badge unbalanced';
      el.hudBalanceBadge.textContent = 'Not balanced yet';
    }
    updateSelectionUI();
  }

  function renderVouchers() {
    const list = el.vouchersList;
    list.innerHTML = '';
    const filtered = visibleVouchers();
    updateSelectionUI();
    if (filtered.length === 0) {
      const completed = state.voucherStatusTab === 'completed';
      const anyInTab = state.vouchers.some(v => completed ? isCompletedVoucher(v) : !isCompletedVoucher(v));
      const title = anyInTab ? 'No vouchers match the current filter or search.'
        : (completed ? 'Nothing completed yet' : 'All caught up — no pending vouchers');
      const sub = anyInTab ? 'Try clearing the search or type filter.'
        : (completed ? 'Vouchers you post to Tally will move here automatically.'
                     : 'Posted vouchers are under Completed. Upload a file to add more.');
      list.innerHTML = `<div class="voucher-empty-state"><p class="voucher-empty-title">${title}</p><p class="voucher-empty-sub">${sub}</p></div>`;
      return;
    }
    if (state.compactList) {
      filtered.slice(0, state.compactLimit).forEach((v) => {
        const idx = state.vouchers.indexOf(v);
        list.appendChild(createCompactRowElement(v, idx));
        if (state.expandedIndex === idx) list.appendChild(createVoucherCardElement(v, idx));
      });
      if (filtered.length > state.compactLimit) {
        const more = document.createElement('button');
        more.type = 'button';
        more.className = 'btn-show-more-vouchers';
        more.textContent = `Show more (${filtered.length - state.compactLimit} remaining)`;
        more.addEventListener('click', () => { state.compactLimit += 100; renderVouchers(); });
        list.appendChild(more);
      }
      return;
    }
    filtered.forEach((v) => {
      list.appendChild(createVoucherCardElement(v, state.vouchers.indexOf(v)));
    });
  }



  function handleShiftSelect(v, index, check, e) {
    if (e.shiftKey && state._lastSelectVoucher && state._lastSelectVoucher !== v) {
      const rendered = renderedVouchers();
      const a = rendered.indexOf(state._lastSelectVoucher);
      const b = rendered.indexOf(v);
      if (a !== -1 && b !== -1) {
        const [lo, hi] = [Math.min(a, b), Math.max(a, b)];
        rendered.slice(lo, hi + 1).forEach(rv => {
          if (isReadyVoucher(rv)) rv._selected = check.checked;
        });
        renderVouchers(); saveDraftState();
      }
    }
    state._lastSelectVoucher = v;
    state._lastSelectIndex = index;
  }

  function createCompactRowElement(v, index) {
    const row = document.createElement('div');
    const completed = isCompletedVoucher(v);
    const ready = isReadyVoucher(v);
    row.className = `voucher-compact-row${v._selected && ready ? ' selected-card' : ''}`;
    const party = v.matched_party_ledger || v.party_ledger || (v.entries || []).map(e => e.ledger).join(' / ');
    const d = String(v.date || '').replace(/-/g, '');
    const dateLabel = d.length === 8 ? `${d.slice(6)}/${d.slice(4, 6)}/${d.slice(0, 4)}` : (v.date || '');
    row.innerHTML = `
      ${completed ? '<span class="compact-done">✔</span>' : `<label class="voucher-select"><input type="checkbox" class="voucher-select-check" ${v._selected && ready ? 'checked' : ''} ${ready ? '' : 'disabled'} aria-label="Select voucher ${index + 1}"></label>`}
      <span class="compact-index">#${index + 1}</span>
      <span class="compact-date">${escapeHtml(dateLabel)}</span>
      <span class="compact-party">${escapeHtml(party)}</span>
      <span class="compact-type">${escapeHtml(v.voucher_type || '')}</span>
      <span class="compact-amount">${fmtINR(voucherAmount(v))}</span>
      <span class="${voucherBadge(v).cls}">${voucherBadge(v).text}</span>
      ${(!completed && v._duplicateOfCompleted && !hasDupOverride(v)) ? '<button type="button" class="btn-dup-override">Post anyway — I checked</button>' : ''}
      <button type="button" class="btn-compact-edit">Edit</button>`;
    const check = row.querySelector('.voucher-select-check');
    if (check) check.addEventListener('click', (e) => handleShiftSelect(v, index, check, e));
    if (check) check.addEventListener('change', () => {
      v._selected = check.checked && isReadyVoucher(v);
      row.classList.toggle('selected-card', v._selected);
      updateSelectionUI(); saveDraftState();
    });
    row.querySelector('.btn-dup-override')?.addEventListener('click', () => {
      v._duplicateOverrideFp = voucherFingerprint(v); v._selected = true;
      renderVouchers(); saveDraftState();
    });
    row.querySelector('.btn-compact-edit').addEventListener('click', () => {
      state.expandedIndex = state.expandedIndex === index ? null : index;
      renderVouchers();
      document.querySelector(`.voucher-card[data-index="${index}"]`)?.scrollIntoView({ block: 'center' });
    });
    return row;
  }

  function createVoucherCardElement(v, index) {
    const card = document.createElement('div');
    const pushStateClass = v._pushStatus === 'FAILED' ? 'failed-card' : (v._pushStatus === 'SUCCESS' ? 'posted-card' : '');
    card.className = `voucher-card ${v.is_balanced ? '' : 'unbalanced-card'} ${pushStateClass}`.trim();
    card.dataset.index = index;

    // Header HTML
    const vTypes = ['Payment', 'Receipt', 'Contra', 'Purchase', 'Sales', 'Journal'];
    const typeOptions = vTypes.map(t => `<option value="${t}" ${v.voucher_type === t ? 'selected' : ''}>${t}</option>`).join('');

    const balanceHtml = v.is_balanced
      ? `<span class="vcard-balance-badge balanced">✔ Balanced</span>`
      : `<span class="vcard-balance-badge unbalanced">⚠ Diff ₹${v.diff.toFixed(2)}</span>
         <button class="btn-fix-balance" title="Auto-adjust entry to balance" data-fix="${index}">Fix</button>`;

    const completed = isCompletedVoucher(v);
    const reasons = eligibilityReasons(v);
    const ready = reasons.length === 0;
    const selectHtml = completed ? '' : `
      <label class="voucher-select" title="${ready ? 'Select this voucher to post with others' : escapeHtml(reasons.join('; '))}">
        <input type="checkbox" class="voucher-select-check" data-select-v="${index}" ${v._selected && ready ? 'checked' : ''} ${ready ? '' : 'disabled'} aria-label="Select voucher ${index + 1} for posting">
      </label>`;
    const dupOverrideHtml = (!completed && v._duplicateOfCompleted && !hasDupOverride(v))
      ? `<div class="vcard-dup-banner">This looks like an entry already posted for this company. If it is a genuine repeat payment, <button type="button" class="btn-dup-override" data-dup-override="${index}">Post anyway — I checked</button></div>` : '';
    const varianceHtml = (!completed && v._sourceAmount !== undefined
        && Math.abs(voucherAmount(v) - v._sourceAmount) >= 0.01)
      ? `<div class="vcard-variance-banner">Amount changed from extracted ${fmtINR(v._sourceAmount)} to ${fmtINR(voucherAmount(v))} — check against the source document.</div>` : '';
    const reasonHtml = (!completed && !ready && v._pushStatus !== 'QUEUED')
      ? `<div class="vcard-reason-banner">Cannot post in bulk yet: ${escapeHtml(reasons.join('; '))}</div>` : '';
    const badgeInfo = voucherBadge(v);
    const postedBadgeHtml = completed
      ? `<span class="vcard-posted-badge">✔ Completed</span>`
      : `<span class="${badgeInfo.cls}">${badgeInfo.text}</span>`;
    const missingLedgers = (!completed && ready) ? voucherMissingLedgers(v) : [];
    const missingLedgerHtml = missingLedgers.length
      ? `<div class="vcard-ledger-banner">Ledger not in Tally yet: <strong>${missingLedgers.map(escapeHtml).join(', ')}</strong>. Map it to an existing ledger, or enable <strong>create missing ledgers</strong> in the confirm step when posting — otherwise Tally will reject this voucher (credit auto-refunded).</div>`
      : '';

    const errorBannerHtml = v._pushStatus === 'FAILED'
      ? `<div class="vcard-push-error-banner">
           <div class="vcard-push-error-msg">
             <div>
               <span class="error-source-pill ${v._pushErrorSource === 'USER' ? 'source-user' : 'source-tally'}">
                 ${v._pushErrorSource === 'USER' ? 'Check this entry' : 'Tally could not accept this'}
               </span>
               <div><strong>${escapeHtml(v._pushError || 'Failed to create voucher in Tally.')}</strong></div>
               ${v._pushErrorHint ? `<div class="error-hint-sub">${escapeHtml(v._pushErrorHint)}</div>` : ''}
             </div>
           </div>
           <button type="button" class="btn-retry-voucher" data-retry-v="${index}">Retry voucher</button>
         </div>`
      : (v._pushStatus === 'QUEUED'
        ? `<div class="vcard-push-success-banner"><span>Queued for your connector — this voucher will post to Tally automatically${state.connector && !state.connector.online ? ' when the connector reconnects' : ''}. Credit held; auto-refunded if posting fails.</span></div>`
        : (v._pushStatus === 'SUCCESS'
        ? `<div class="vcard-push-success-banner">
             <span>Completed — posted to Tally${v._postedAt ? ' on ' + escapeHtml(fmtDDMMYYYYTime(v._postedAt)) : ''}${v._postedRef ? ' · Ref ' + escapeHtml(v._postedRef) : ''}${v._postedOptional ? ' · Optional voucher' : ''}. Read-only.</span>
           </div>`
        : ''));

    // Date shown/edited as DD/MM/YYYY everywhere (internal YYYYMMDD)
    const displayDate = fmtDDMMYYYY(v.date);

    // Determine if this voucher can use Clean Single-Row Mode (1 file-account line + 1 counterparty line)
    const fileAcctEntries = (v.entries || []).filter(e => e.is_file_account);
    const isSimpleBankVoucher = (v.entries || []).length === 2 && fileAcctEntries.length === 1;
    const isCompactMode = isSimpleBankVoucher && !v._showDoubleEntry;

    const doubleEntryToggleHtml = isSimpleBankVoucher
      ? `<button type="button" class="btn-toggle-double-entry" data-toggle-de="${index}" title="${isCompactMode ? 'Show both Dr & Cr lines (including bank account)' : 'Switch to clean 1-line view'}">
           ${isCompactMode ? 'Double-entry view' : 'Clean view'}
         </button>`
      : '';

    const flagsHtml = (v.compliance_flags && v.compliance_flags.length)
      ? `<div class="compliance-flags-strip">${v.compliance_flags.map(f =>
          `<span class="compliance-flag-pill ${escapeHtml(f.severity || 'info')}" title="${escapeHtml(f.code || '')}">${f.severity === 'error' ? '✖' : '⚠'} ${escapeHtml(f.message)}</span>`
        ).join('')}</div>`
      : '';

    const saveRuleBtnHtml = `<button type="button" class="btn-save-rule-mini" data-save-rule="${index}" title="Save vendor/keyword -> Tally Ledger rule for future uploads">Save rule</button>`;
    const waQuickBtnHtml = `<button type="button" class="btn-save-rule-mini" data-wa-voucher="${index}" title="Share invoice / payment reminder on WhatsApp">WhatsApp draft</button>`;

    card.innerHTML = `
      <div class="vcard-header">
        <div class="vcard-header-left">
          ${selectHtml}
          <span class="vcard-index">#${index + 1}</span>
          <select class="vtype-select ${v.voucher_type}" data-field="voucher_type">
            ${typeOptions}
          </select>
          <input type="text" class="vcard-date-input" value="${escapeHtml(displayDate)}" data-field="date" title="Voucher date (DD/MM/YYYY)" placeholder="DD/MM/YYYY" inputmode="numeric" aria-label="Voucher date DD/MM/YYYY">
          <input type="text" class="vcard-ref-input w-32" value="${escapeHtml(v.reference || '')}" placeholder="Ref / Cheque #" data-field="reference">
          ${v.source_file ? `<span class="badge" title="Source file">${escapeHtml(v.source_file)}</span>` : ''}
        </div>
        <div class="vcard-header-right">
          ${postedBadgeHtml}
          ${waQuickBtnHtml}
          ${saveRuleBtnHtml}
          ${doubleEntryToggleHtml}
          <span class="vcard-balance-wrap">${balanceHtml}</span>
          <button class="btn-delete-voucher" title="Delete voucher" data-delete-v="${index}">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <polyline points="3 6 5 6 21 6"></polyline>
              <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>
            </svg>
          </button>
        </div>
      </div>

      <div class="vcard-body">
        ${flagsHtml}
        ${missingLedgerHtml}
        ${reasonHtml}
        ${dupOverrideHtml}
        ${varianceHtml}
        ${errorBannerHtml}
        <div class="vcard-meta-row single-field compact-narration-row">
          <div class="meta-field full-width">
            <label>REMARKS / NARRATION</label>
            <input type="text" class="narration-input" value="${escapeHtml(v.narration || '')}" placeholder="Transaction details, invoice number, party remarks..." data-field="narration">
          </div>
        </div>

        <table class="line-items-table">
          <thead>
            <tr>
              <th class="w-1/2">${isCompactMode ? 'Party / Expense / Income Ledger' : 'Ledger Account & Tally Mapping'}</th>
              <th class="w-1/5">Category (Tally Group)</th>
              <th class="w-1/9">Dr / Cr</th>
              <th class="w-3/20 text-right">Amount (₹)</th>
              <th class="w-1/25"></th>
            </tr>
          </thead>
          <tbody class="line-items-body">
            <!-- Entries rendered below -->
          </tbody>
        </table>

        <button class="btn-add-line" data-add-line="${index}">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="12" y1="5" x2="12" y2="19"></line>
            <line x1="5" y1="12" x2="19" y2="12"></line>
          </svg>
          <span>${isCompactMode ? 'Split Transaction (Add Line)' : 'Add Entry Line'}</span>
        </button>
      </div>
    `;

    // Render Line Items (skip the redundant file-account row in clean mode)
    const tbody = card.querySelector('.line-items-body');
    v.entries.forEach((e, eIdx) => {
      if (isCompactMode && e.is_file_account) return;
      const row = createEntryRowElement(e, index, eIdx, isCompactMode);
      tbody.appendChild(row);
    });

    // Wire Card Events
    wireVoucherCardEvents(card, index);
    if (v._selected && ready) card.classList.add('selected-card');
    const dupBtn = card.querySelector('.btn-dup-override');
    if (dupBtn) dupBtn.addEventListener('click', () => {
      v._duplicateOverrideFp = voucherFingerprint(v);
      showToast(`Voucher #${index + 1} marked as a genuine repeat — you can select it now.`, 'info');
      renderVouchers(); saveDraftState();
    });
    const check = card.querySelector('.voucher-select-check');
    if (check) check.addEventListener('click', (e) => handleShiftSelect(v, index, check, e));
    if (check) check.addEventListener('change', () => {
      v._selected = check.checked && isReadyVoucher(v);
      card.classList.toggle('selected-card', v._selected);
      updateSelectionUI();
      saveDraftState();
    });
    if (completed) {
      card.classList.add('completed-card');
      card.querySelectorAll('input, select, textarea, button').forEach(node => {
        if (!node.classList.contains('btn-toggle-double-entry')) node.disabled = true;
      });
    }
    return card;
  }

  function createEntryRowElement(entry, vIdx, eIdx, isCompactMode = false) {
    const tr = document.createElement('tr');
    tr.dataset.vIndex = vIdx;
    tr.dataset.eIndex = eIdx;

    const amt = parseFloat(entry.amount) || 0.0;
    const isDr = amt < 0;
    const absAmt = Math.abs(amt).toFixed(2);

    // Keep raw extracted name intact
    if (!entry.raw_ledger_name) {
      entry.raw_ledger_name = entry.ledger || '';
    }
    const rawName = entry.raw_ledger_name;

    // Check if current ledger matches an existing Tally master
    const isExactMatch = (state.knownMasters || []).some(
      m => m.trim().toLowerCase() === (entry.ledger || '').trim().toLowerCase()
    );

    // Determine mode: Create as New vs Use Existing
    if (entry.create_as_new === undefined) {
      entry.create_as_new = !isExactMatch;
    }
    const isNew = entry.create_as_new;

    const isFileAccount = !!entry.is_file_account;

    // Closest match from known masters (only for non-file-account counterparty lines)
    const closest = isFileAccount ? null : getClosestExistingMaster(rawName, state.knownMasters);

    // Tally Groups (exact Tally Prime built-in group names)
    const tallyGroups = [
      'Sundry Debtors',
      'Sundry Creditors',
      'Indirect Expenses',
      'Direct Expenses',
      'Indirect Incomes',
      'Direct Incomes',
      'Bank Accounts',
      'Cash-in-Hand',
      'Current Assets',
      'Current Liabilities',
      'Duties & Taxes',
      'Loans (Liability)',
      'Sales Accounts',
      'Purchase Accounts',
      'Fixed Assets',
      'Capital Account',
      'Investments',
      'Suspense A/c'
    ];
    const currentGroup = (entry.parent_group || '').trim() || (isDr ? 'Indirect Expenses' : 'Indirect Incomes');
    const matchedGroupOption = tallyGroups.find(g => g.toLowerCase() === currentGroup.toLowerCase());
    if (!matchedGroupOption && currentGroup) {
      tallyGroups.push(currentGroup);
    }
    const selectedGroup = matchedGroupOption || currentGroup;

    // Group column display
    let groupColHtml = '';
    if (isFileAccount) {
      groupColHtml = `<span class="parent-group-pill" title="File-level Bank / Primary Account Group">${selectedGroup}</span>`;
    } else if (isNew) {
      const opts = tallyGroups.map(g => `<option value="${g}" ${g === selectedGroup ? 'selected' : ''}>${g}</option>`).join('');
      groupColHtml = `
        <select class="parent-group-select" data-e-group="${eIdx}" title="Select Tally Group for this new ledger">
          ${opts}
        </select>
      `;
    } else {
      groupColHtml = `<span class="parent-group-pill" title="Existing Tally Master Group">${selectedGroup}</span>`;
    }

    // Ledger column sub-bar
    let subBarHtml = '';
    if (isFileAccount) {
      subBarHtml = `
        <div class="ledger-mode-bar mode-file-account">
          <div class="mode-info">
            <span class="status-tag tag-file-account">File Tally account • Synced from top bar</span>
          </div>
        </div>
      `;
    } else if (isNew) {
      let closestChipHtml = '';
      if (closest && closest.score >= 40) {
        const safeMaster = escapeHtml(closest.master);
        closestChipHtml = `
          <div class="closest-suggestion-bar">
            <span class="spark">⚡ Closest Master:</span>
            <button type="button" class="btn-use-match" data-master="${safeMaster}" title="Click to use existing master '${safeMaster}' instead of creating a new ledger">
              Use "${safeMaster}" (${closest.score}%)
            </button>
          </div>
        `;
      }

      subBarHtml = `
        <div class="ledger-mode-bar mode-new">
          <div class="mode-info">
            <span class="status-tag tag-new">🆕 New Ledger</span>
            ${closestChipHtml}
          </div>
          <button type="button" class="btn-toggle-mode" data-action="switch-to-existing" title="Select an existing ledger from your Tally Chart of Accounts">
            Pick existing
          </button>
        </div>
      `;
    } else {
      subBarHtml = `
        <div class="ledger-mode-bar mode-existing">
          <div class="mode-info">
            <span class="status-tag tag-existing">✔ Matched in Tally</span>
          </div>
          <button type="button" class="btn-toggle-mode" data-action="switch-to-new" title="Create this as a brand new ledger in Tally instead">
            + Create New
          </button>
        </div>
      `;
    }

    tr.innerHTML = `
      <td>
        <div class="ledger-input-wrap">
          <input type="text" class="line-ledger-input ${isFileAccount ? 'file-account-synced-input' : 'has-autocomplete'}" 
                 value="${escapeHtml(entry.ledger || '')}" 
                 ${isFileAccount ? 'readonly title="Managed by the Tally Account for This File bar above"' : ''}
                 placeholder="${isNew ? 'Enter new ledger name...' : 'Type or search existing Tally master...'}" 
                 data-e-field="ledger">
          ${subBarHtml}
        </div>
      </td>
      <td>
        ${groupColHtml}
      </td>
      <td>
        <div class="drcr-toggle">
          <button type="button" class="drcr-btn dr ${isDr ? 'active' : ''}" data-drcr="DR">Dr</button>
          <button type="button" class="drcr-btn cr ${!isDr ? 'active' : ''}" data-drcr="CR">Cr</button>
        </div>
      </td>
      <td>
        <div class="amount-input-wrap">
          <span class="currency-sym">₹</span>
          <input type="number" step="0.01" class="line-amount-input" value="${absAmt}" data-e-field="amount">
        </div>
      </td>
      <td>
        <button type="button" class="btn-remove-line" title="Delete entry line" data-remove-line="${eIdx}">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="18" y1="6" x2="6" y2="18"></line>
            <line x1="6" y1="6" x2="18" y2="18"></line>
          </svg>
        </button>
      </td>
    `;

    // Dr / Cr Toggle
    const drBtn = tr.querySelector('.drcr-btn.dr');
    const crBtn = tr.querySelector('.drcr-btn.cr');
    const amtInput = tr.querySelector('.line-amount-input');

    const syncHiddenFileAccount = () => {
      if (!isCompactMode) return;
      const v = state.vouchers[vIdx];
      if (!v) return;
      const hiddenBank = (v.entries || []).find(item => item.is_file_account);
      if (hiddenBank) {
        hiddenBank.amount = -entry.amount;
      }
    };

    drBtn.addEventListener('click', () => {
      drBtn.classList.add('active');
      crBtn.classList.remove('active');
      entry.amount = -Math.abs(parseFloat(amtInput.value) || 0.0);
      syncHiddenFileAccount();
      recalculateVouchers();
      updateVoucherCardUI(vIdx);
    });

    crBtn.addEventListener('click', () => {
      crBtn.classList.add('active');
      drBtn.classList.remove('active');
      entry.amount = Math.abs(parseFloat(amtInput.value) || 0.0);
      syncHiddenFileAccount();
      recalculateVouchers();
      updateVoucherCardUI(vIdx);
    });

    amtInput.addEventListener('input', (e) => {
      const val = parseFloat(e.target.value) || 0.0;
      const isCurrentlyDr = drBtn.classList.contains('active');
      entry.amount = isCurrentlyDr ? -Math.abs(val) : Math.abs(val);
      syncHiddenFileAccount();
      recalculateVouchers();
      updateVoucherCardUI(vIdx);
    });

    // Ledger Autocomplete & Input
    const ledgerInput = tr.querySelector('.line-ledger-input');
    if (isFileAccount) {
      ledgerInput.addEventListener('click', () => {
        if (el.fileAccountInput) {
          el.fileAccountInput.scrollIntoView({ behavior: scrollBehavior(), block: 'center' });
          el.fileAccountInput.focus();
        }
      });
    } else {
      ledgerInput.addEventListener('input', (e) => {
        entry.ledger = e.target.value;
        recalculateVouchers();
        updateVoucherCardUI(vIdx);
        showAutocomplete(ledgerInput, state.knownMasters, (chosen) => {
          entry.ledger = chosen;
          entry.create_as_new = false;
          entry.is_matched = true;
          entry.matched_master = chosen;
          ledgerInput.value = chosen;
          recalculateVouchers();
          renderVouchers();
          showToast(`Selected Tally Master: "${chosen}"`, 'info');
        });
      });
      ledgerInput.addEventListener('change', () => {
        recalculateVouchers();
        renderVouchers();
      });
    }

    // Closest Match Button
    const btnUseMatch = tr.querySelector('.btn-use-match');
    if (btnUseMatch) {
      btnUseMatch.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const masterName = btnUseMatch.dataset.master;
        entry.ledger = masterName;
        entry.create_as_new = false;
        recalculateVouchers();
        renderVouchers();
        showToast(`Assigned Existing Tally Master: "${masterName}"`, 'success');
      });
    }

    // Toggle Mode Button (Switch between Existing and New)
    const btnToggle = tr.querySelector('.btn-toggle-mode');
    if (btnToggle) {
      btnToggle.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const action = btnToggle.dataset.action;
        if (action === 'switch-to-existing') {
          if (!state.knownMasters || state.knownMasters.length === 0) {
            showToast('No Tally master ledgers loaded yet. Check Tally connection or open a company.', 'error');
            return;
          }
          if (ledgerInput) {
            ledgerInput.focus();
            ledgerInput.select();
            showAutocomplete(ledgerInput, state.knownMasters, (chosen) => {
              entry.ledger = chosen;
              entry.create_as_new = false;
              entry.is_matched = true;
              entry.matched_master = chosen;
              ledgerInput.value = chosen;
              recalculateVouchers();
              renderVouchers();
              showToast(`Selected Tally Master: "${chosen}"`, 'success');
            }, true);
          }
          return;
        } else {
          entry.create_as_new = true;
          if (entry.raw_ledger_name) {
            entry.ledger = entry.raw_ledger_name;
          }
          showToast(`Switched to Create New Ledger in Tally.`, 'info');
          recalculateVouchers();
          renderVouchers();
        }
      });
    }

    // Parent Group Select (for new ledgers)
    const groupSelect = tr.querySelector('.parent-group-select');
    if (groupSelect) {
      groupSelect.addEventListener('change', (e) => {
        entry.parent_group = e.target.value;
        recalculateVouchers();
      });
    }

    // Remove Line
    tr.querySelector('.btn-remove-line').addEventListener('click', () => {
      if (state.vouchers[vIdx].entries.length <= 1) {
        showToast('A voucher must have at least one entry.', 'error');
        return;
      }
      state.vouchers[vIdx].entries.splice(eIdx, 1);
      recalculateVouchers();
      renderVouchers();
    });

    return tr;
  }

  function wireVoucherCardEvents(card, index) {
    const v = state.vouchers[index];

    // Type select
    const typeSelect = card.querySelector('.vtype-select');
    typeSelect.addEventListener('change', (e) => {
      v.voucher_type = e.target.value;
      typeSelect.className = `vtype-select ${e.target.value}`;
      recalculateVouchers(); updateVoucherCardUI(index); saveDraftState();
    });

    // Date input
    const dateInput = card.querySelector('.vcard-date-input');
    dateInput.addEventListener('change', (e) => {
      const parsed = parseDDMMYYYY(e.target.value);
      if (!parsed) {
        showToast('Enter the voucher date as DD/MM/YYYY.', 'error');
        e.target.value = fmtDDMMYYYY(v.date);
        return;
      }
      v.date = parsed;
      recalculateVouchers(); updateVoucherCardUI(index); saveDraftState();
    });

    // Reference
    const refInput = card.querySelector('.vcard-ref-input');
    refInput.addEventListener('input', (e) => {
      v.reference = e.target.value;
      recalculateVouchers(); updateVoucherCardUI(index); saveDraftState();
    });

    // Narration input
    const narrInput = card.querySelector('.narration-input');
    narrInput.addEventListener('input', (e) => {
      v.narration = e.target.value;
      saveDraftState();
    });

    // Delete Voucher
    const delBtn = card.querySelector('.btn-delete-voucher');
    if (delBtn) {
      delBtn.addEventListener('click', () => {
        state.vouchers.splice(index, 1);
        state.expandedIndex = null; state._lastSelectVoucher = null;
        recalculateVouchers();
        renderVouchers();
        showToast('Voucher deleted.', 'info');
      });
    }

    // Add Line
    card.querySelector('.btn-add-line').addEventListener('click', () => {
      v.entries.push({
        ledger: 'Cash',
        amount: 0.0,
        parent_group: 'Cash-in-Hand',
        create_as_new: false,
      });
      recalculateVouchers();
      renderVouchers();
    });

    // Toggle Clean View / Double-Entry View
    const toggleDeBtn = card.querySelector('.btn-toggle-double-entry');
    if (toggleDeBtn) {
      toggleDeBtn.addEventListener('click', () => {
        v._showDoubleEntry = !v._showDoubleEntry;
        renderVouchers();
      });
    }

    // Balance Fix Button
    const fixBtn = card.querySelector('.btn-fix-balance');
    if (fixBtn) {
      fixBtn.addEventListener('click', () => {
        autoBalanceSingleVoucher(index);
      });
    }

    // Retry Single Failed Voucher
    const retryBtn = card.querySelector('.btn-retry-voucher');
    if (retryBtn) {
      retryBtn.addEventListener('click', () => {
        retrySingleVoucher(index, retryBtn);
      });
    }
  }

  function updateVoucherCardUI(index) {
    const card = document.querySelector(`.voucher-card[data-index="${index}"]`);
    if (!card) return;
    const v = state.vouchers[index];
    card.classList.toggle('unbalanced-card', !v.is_balanced);
    const wrap = card.querySelector('.vcard-balance-wrap');
    if (wrap) {
      wrap.innerHTML = v.is_balanced
        ? `<span class="vcard-balance-badge balanced">✔ Balanced</span>`
        : `<span class="vcard-balance-badge unbalanced">⚠ Diff ₹${(v.diff || 0).toFixed(2)}</span>
           <button class="btn-fix-balance" title="Auto-adjust entry to balance" data-fix="${index}">Fix</button>`;
      const fixBtn = wrap.querySelector('.btn-fix-balance');
      if (fixBtn) fixBtn.addEventListener('click', () => autoBalanceSingleVoucher(index));
    }
    // Selection state, badge and reason must always agree with eligibility.
    v._duplicateOfCompleted = !isCompletedVoucher(v) && completedFingerprints().has(voucherFingerprint(v));
    const reasons = eligibilityReasons(v);
    const ready = reasons.length === 0;
    if (!ready) v._selected = false;
    const check = card.querySelector('.voucher-select-check');
    if (check) { check.checked = !!v._selected && ready; check.disabled = !ready; }
    card.classList.toggle('selected-card', !!v._selected && ready);
    const badge = card.querySelector('.vcard-ready-badge, .vcard-review-badge, .vcard-ledger-badge');
    if (badge && !isCompletedVoucher(v)) {
      const info = voucherBadge(v);
      badge.className = info.cls;
      badge.textContent = info.text;
    }
    v._duplicateOfCompleted = !isCompletedVoucher(v) && completedFingerprints().has(voucherFingerprint(v));
    let varBanner = card.querySelector('.vcard-variance-banner');
    const variance = v._sourceAmount !== undefined && Math.abs(voucherAmount(v) - v._sourceAmount) >= 0.01;
    if (variance && !isCompletedVoucher(v)) {
      if (!varBanner) {
        varBanner = document.createElement('div');
        varBanner.className = 'vcard-variance-banner';
        card.querySelector('.vcard-body')?.prepend(varBanner);
      }
      varBanner.textContent = `Amount changed from extracted ${fmtINR(v._sourceAmount)} to ${fmtINR(voucherAmount(v))} — check against the source document.`;
    } else if (varBanner) varBanner.remove();
    const dupBanner = card.querySelector('.vcard-dup-banner');
    if (dupBanner && (!v._duplicateOfCompleted || hasDupOverride(v))) dupBanner.remove();
    if (!dupBanner && v._duplicateOfCompleted && !hasDupOverride(v) && !isCompletedVoucher(v)) {
      const b = document.createElement('div');
      b.className = 'vcard-dup-banner';
      b.innerHTML = `This looks like an entry already posted for this company. If it is a genuine repeat payment, <button type="button" class="btn-dup-override">Post anyway — I checked</button>`;
      b.querySelector('.btn-dup-override').addEventListener('click', () => {
        v._duplicateOverrideFp = voucherFingerprint(v); renderVouchers(); saveDraftState();
      });
      card.querySelector('.vcard-body')?.prepend(b);
    }
    const rowEl = card.previousElementSibling;
    if (rowEl && rowEl.classList.contains('voucher-compact-row')) {
      rowEl.replaceWith(createCompactRowElement(v, index));
    }
    if (false) {
      const amtEl = rowEl.querySelector('.compact-amount');
      if (amtEl) amtEl.textContent = fmtINR(voucherAmount(v));
      const badgeEl = rowEl.querySelector('.vcard-ready-badge, .vcard-review-badge, .vcard-ledger-badge, .vcard-posted-badge');
      if (badgeEl && !isCompletedVoucher(v)) {
        const info = voucherBadge(v);
        badgeEl.className = info.cls;
        badgeEl.textContent = info.text;
      }
      const rowCheck = rowEl.querySelector('.voucher-select-check');
      if (rowCheck) { rowCheck.checked = !!v._selected; rowCheck.disabled = eligibilityReasons(v).length !== 0; }
    }
    let banner = card.querySelector('.vcard-reason-banner');
    if (!ready && !isCompletedVoucher(v)) {
      if (!banner) {
        banner = document.createElement('div');
        banner.className = 'vcard-reason-banner';
        const body = card.querySelector('.vcard-body');
        if (body) body.prepend(banner);
      }
      banner.textContent = `Cannot post in bulk yet: ${reasons.join('; ')}`;
    } else if (banner) banner.remove();
    updateSelectionUI();
  }

  function autoBalanceSingleVoucher(index) {
    const v = state.vouchers[index];
    if (v.is_balanced || !v.entries.length) return;

    // Adjust the last entry to absorb the difference
    const lastEntry = v.entries[v.entries.length - 1];
    const otherSum = v.entries.slice(0, -1).reduce((acc, e) => acc + parseFloat(e.amount), 0.0);
    lastEntry.amount = -otherSum;

    recalculateVouchers();
    renderVouchers();
    showToast(`Voucher #${index + 1} auto-balanced to 0.00.`, 'success');
  }

  function autoBalanceAllVouchers() {
    state.vouchers.forEach((v, idx) => {
      if (!v.is_balanced && v.entries.length) {
        const last = v.entries[v.entries.length - 1];
        const otherSum = v.entries.slice(0, -1).reduce((acc, e) => acc + parseFloat(e.amount), 0.0);
        last.amount = -otherSum;
      }
    });
    recalculateVouchers();
    renderVouchers();
    showToast('All vouchers successfully balanced!', 'success');
  }

  function addNewVoucher() {
    const today = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    const newV = {
      voucher_type: 'Payment',
      date: today,
      matched_party_ledger: 'Cash',
      party_ledger: 'Cash',
      narration: 'Manual voucher entry',
      reference: `MAN-${Date.now().toString().slice(-4)}`,
      entries: [
        { ledger: 'Purchase Account', amount: -1000.0, parent_group: 'Purchase Accounts' },
        { ledger: 'Cash', amount: 1000.0, parent_group: 'Cash-in-Hand' },
      ],
    };
    state.vouchers.unshift(newV);
    state.expandedIndex = null; state._lastSelectVoucher = null;
    recalculateVouchers();
    renderVouchers();
    showToast('New voucher draft created.', 'info');
  }

  async function exportVouchersExcel() {
    if (!state.vouchers.length) {
      showToast('No vouchers available to export.', 'error');
      return;
    }
    try {
      const res = await fetch('/api/export/excel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          vouchers: state.vouchers,
          filename: state.currentFilename || 'tally_vouchers',
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        showToast(err.error || 'Failed to export Excel file.', 'error');
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const dlAnchor = document.createElement('a');
      const base = (state.currentFilename || 'tally_vouchers').replace(/\.[^/.]+$/, '');
      dlAnchor.href = url;
      dlAnchor.download = `${base}_tally_vouchers.xlsx`;
      document.body.appendChild(dlAnchor);
      dlAnchor.click();
      dlAnchor.remove();
      URL.revokeObjectURL(url);
      showToast('Vouchers exported as Excel (.xlsx)!', 'success');
    } catch (err) {
      showToast(`Excel export error: ${err.message}`, 'error');
    }
  }

  // ==========================================================================
  // COMMIT TO TALLY XML GATEWAY
  // ==========================================================================
  function handleCommitToTally() {
    const selected = state.vouchers.filter(v => v._selected && isReadyVoucher(v));
    if (!selected.length) {
      showToast('Tick at least one ready voucher, then post the selected ones together.', 'error');
      return;
    }
    const byType = {};
    selected.forEach(v => { byType[v.voucher_type] = (byType[v.voucher_type] || 0) + voucherAmount(v); });
    const typeLines = Object.entries(byType)
      .map(([t, amt]) => `<li>${escapeHtml(t)}: <strong>${fmtINR(amt)}</strong></li>`).join('');
    const masterSet = new Set((state.knownMasters || []).map(m => m.toLowerCase().trim()));
    const newLedgers = new Set();
    selected.forEach(v => (v.entries || []).forEach(e => {
      const led = (e.ledger || '').trim();
      if (led && !masterSet.has(led.toLowerCase())) newLedgers.add(led);
    }));
    const optional = el.checkIsOptional.checked;
    const grandTotal = selected.reduce((sum, v) => sum + voucherAmount(v), 0);
    const hiddenSelected = selected.filter(v => !renderedVouchers().includes(v)).length;
    const dates = selected.map(v => String(v.date || '').replace(/-/g, '')).filter(Boolean).sort();
    const fmtDate = d => d && d.length === 8 ? `${d.slice(6)}/${d.slice(4, 6)}/${d.slice(0, 4)}` : d;
    const dateRange = dates.length ? (dates[0] === dates[dates.length - 1]
      ? fmtDate(dates[0]) : `${fmtDate(dates[0])} to ${fmtDate(dates[dates.length - 1])}`) : '';
    const acct = state.account && state.account.registered ? state.account : null;
    const billed = Boolean(acct && !state.localMode && !state.isMock);
    const balance = billed ? Number(acct.credit_balance || 0) : null;
    const cost = selected.length;
    const insufficient = billed && balance < cost;
    const costHtml = billed
      ? `<p id="confirmCostPreview"><strong>Cost preview:</strong> up to ${cost} ${creditWord(cost)} (1 per voucher posted; parsing was included) · balance ${balance} → ${balance - cost} after posting. Credits are held when queued and auto-refunded if Tally/the connector rejects a voucher, you cancel it while queued, or it expires after 72 hours queued; already-posted vouchers are never charged again.${insufficient ? ' <strong>Not enough credits — nothing will be queued or charged. Payments are not live yet; ask your administrator to grant credits.</strong>' : ''}</p>`
      : '<p id="confirmCostPreview">No credits are charged in demo/local mode.</p>';
    const companyLabel = (state.companyName && state.companyName !== 'Not Connected')
      ? state.companyName
      : ((acct && (acct.selected_company || (acct.companies || [])[0])) || 'your registered company');
    const mastersKnown = (state.knownMasters || []).length > 0;
    const autoCreateOn = el.checkAutoCreateMasters.checked;
    const newLedgerList = [...newLedgers].slice(0, 10).map(escapeHtml).join(', ')
      + (newLedgers.size > 10 ? '…' : '');
    // In-modal missing-ledger choice (critic R3): enable/disable
    // auto-create for THIS batch here, instead of Go back + hunt for
    // the page-bottom toggle or accept queue→fail→refund.
    const ledgerHtml = !newLedgers.size
      ? '<p>All ledgers already exist in Tally.</p>'
      : `<div class="confirm-ledger-box">
           <p><strong>${newLedgers.size} ${ledgerWord(newLedgers.size)} not in Tally yet:</strong> ${newLedgerList}</p>
           <label class="confirm-auto-create">
             <input type="checkbox" id="confirmAutoCreateMasters" ${autoCreateOn ? 'checked' : ''}>
             <span><strong>Create ${newLedgers.size === 1 ? 'this ledger' : 'these ' + newLedgers.size + ' ledgers'} in Tally for this batch</strong>
             (auto-create missing ledgers). Only for genuinely new parties — a near-duplicate of an existing ledger pollutes your books, so map look-alikes to the existing ledger instead.</span>
           </label>
           <p id="confirmLedgerNote">${autoCreateOn
             ? 'Auto-create is ON for this batch: the connector creates the missing ' + ledgerWord(newLedgers.size) + ' first, then posts.'
             : 'Auto-create is OFF: Tally will likely reject vouchers using ' + (newLedgers.size === 1 ? 'this ledger' : 'these ledgers') + ' (credit auto-refunded). Tick the box above to create ' + (newLedgers.size === 1 ? 'it' : 'them') + ' in this batch, or Go back and map to an existing ledger.'}</p>
         </div>`;
    const body = document.getElementById('confirmPostBody');
    if (body) body.innerHTML = `
      <p><strong>${selected.length} ${voucherWord(selected.length)}</strong> will post to
         <strong>${escapeHtml(companyLabel)}</strong>
         as <strong>${optional ? 'Optional vouchers (do not affect books until approved in Tally)' : 'Regular vouchers (affect books immediately)'}</strong>.</p>
      <ul class="confirm-post-types">${typeLines}</ul>
      <p>Total selected value: <strong>${fmtINR(grandTotal)}</strong>${dateRange ? ` · Voucher dates: ${dateRange}` : ''}</p>
      ${hiddenSelected ? `<p><strong>${hiddenSelected} selected ${voucherWord(hiddenSelected)} ${hiddenSelected === 1 ? 'is' : 'are'} not on screen (filter/search/pagination) and will also post.</strong></p>` : ''}
      ${selected.filter(v => v._sourceAmount !== undefined && Math.abs(voucherAmount(v) - v._sourceAmount) >= 0.01).length
        ? `<p><strong>${selected.filter(v => v._sourceAmount !== undefined && Math.abs(voucherAmount(v) - v._sourceAmount) >= 0.01).length} selected ${voucherWord(selected.filter(v => v._sourceAmount !== undefined && Math.abs(voucherAmount(v) - v._sourceAmount) >= 0.01).length)} have amounts changed from the source document.</strong></p>` : ''}
      ${ledgerHtml}
      ${billed && !mastersKnown ? '<p><strong>Tally masters are not synced yet</strong>, so existing ledgers may look new and the list above may overstate what is missing. <button type="button" class="btn-secondary" id="confirmSyncMastersFirst">Sync masters first</button> — or keep auto-create off unless these are genuinely new parties.</p>' : ''}
      ${costHtml}
      <p class="confirm-post-note">Hosted posting queues signed jobs to your paired connector: vouchers show Queued, then move to Completed once Tally accepts them. Cancel a still-queued job from Credits &amp; plans for a refund; jobs queued over 72 hours expire with a refund. Anything rejected stays in Pending with the reason and its credit is auto-refunded.</p>`;
    const modal = document.getElementById('confirmPostModal');
    modal?.classList.remove('hidden');
    const confirmAuto = document.getElementById('confirmAutoCreateMasters');
    if (confirmAuto) confirmAuto.addEventListener('change', () => {
      // Sync the page toggle so doPostSelectedToTally uses this choice,
      // then re-render the modal copy to match.
      el.checkAutoCreateMasters.checked = confirmAuto.checked;
      handleCommitToTally();
      document.getElementById('confirmAutoCreateMasters')?.focus();
    });
    const syncFirst = document.getElementById('confirmSyncMastersFirst');
    if (syncFirst) syncFirst.addEventListener('click', () => {
      modal?.classList.add('hidden');
      openAccountPanel('connector');
    });
    const yesBtn = document.getElementById('btnConfirmPostYes');
    if (yesBtn) {
      yesBtn.disabled = insufficient;
      yesBtn.textContent = newLedgers.size && autoCreateOn
        ? 'Yes, create ledgers + post'
        : 'Yes, post them';
      if (!insufficient) yesBtn.focus();
    }
  }

  function applyPushResult(v, r) {
    if (!v || !r) return;
    if (r.status === 'SUCCESS') {
      v._pushStatus = 'SUCCESS';
      v._pushError = ''; v._pushErrorSource = ''; v._pushErrorHint = '';
      v._selected = false; v._jobId = r.job_id || v._jobId || '';
      v._postedAt = r.posted_at || new Date().toISOString();
      v._postedRef = r.reference || v.reference || '';
      v._postedOptional = !!r.is_optional;
      rememberCompleted(v);
    } else if (r.status === 'QUEUED') {
      v._pushStatus = 'QUEUED';
      v._pushError = ''; v._pushErrorSource = ''; v._pushErrorHint = '';
      v._selected = false; v._jobId = r.job_id || '';
      v._jobStatus = r.job_status || 'queued';
    } else {
      v._pushStatus = 'FAILED';
      v._pushError = r.message || 'Tally did not accept this voucher.';
      v._pushErrorSource = r.error_source || 'TALLY';
      v._pushErrorHint = r.error_hint || '';
    }
  }

  function pollPushJobs(jobIds) {
    const ids = [...new Set((jobIds || []).filter(Boolean))];
    if (!ids.length) return;
    let tries = 0;
    const timer = setInterval(async () => {
      tries += 1;
      try {
        const res = await fetch('/api/push/jobs?ids=' + encodeURIComponent(ids.join(',')));
        const data = await res.json();
        if (!res.ok || !Array.isArray(data.jobs)) { clearInterval(timer); return; }
        if (data.credit_balance !== undefined && state.account) {
          state.account.credit_balance = data.credit_balance;
          if (data.connector) { state.account.connector = data.connector; state.connector = data.connector; }
          renderCreditsPill();
        }
        let changed = false;
        const retrying = data.jobs.find(j =>
          ['queued', 'claimed'].includes(j.status) &&
          Number(j.attempts || 0) > 0 && j.error);
        if (retrying && !pollPushJobs._retryNoted) {
          pollPushJobs._retryNoted = true;
          showToast(userSafeMemo(retrying.error), 'info');
        }
        data.jobs.forEach(j => {
          const v = state.vouchers[j.client_index] ||
            state.vouchers.find(x => x._jobId === j.job_id);
          if (!v) return;
          if (j.status === 'completed' && v._pushStatus !== 'SUCCESS') {
            applyPushResult(v, { status: 'SUCCESS', job_id: j.job_id,
              reference: j.reference, posted_at: j.completed_at });
            changed = true;
          } else if (['failed', 'cancelled', 'expired'].includes(j.status) && v._pushStatus === 'QUEUED') {
            applyPushResult(v, { status: 'FAILED', message:
              (j.error || 'Posting did not complete.') + ' Credit auto-refunded.' });
            changed = true;
          } else if (v._pushStatus === 'QUEUED' && v._jobStatus !== j.status) {
            v._jobStatus = j.status; changed = true;
          }
        });
        if (changed) { renderVouchers(); saveDraftState(); }
        const open = data.jobs.some(j => j.status === 'queued' || j.status === 'claimed');
        if (!open) {
          clearInterval(timer);
          refreshAccount(); fetchTallyStatus();
          const done = data.jobs.filter(j => j.status === 'completed').length;
          const failed = data.jobs.filter(j => ['failed', 'cancelled', 'expired'].includes(j.status)).length;
          if (done) showToast(`${done} ${voucherWord(done)} posted to Tally and moved to Completed.${failed ? ` ${failed} did not post — credit auto-refunded.` : ''}`, failed ? 'info' : 'success');
          else if (failed) showToast(`${failed} ${voucherWord(failed)} did not post — credit auto-refunded. See Pending for the reason.`, 'error');
        } else if (tries >= 60) {
          clearInterval(timer);
          showToast('Still queued for your connector — vouchers will post when it reconnects. Cancel from Credits & plans for a refund, or they expire after 72 hours queued with a refund.', 'info');
          refreshAccount(); fetchTallyStatus();
        }
      } catch (err) { if (tries >= 60) clearInterval(timer); }
    }, 3000);
  }

  async function doPostSelectedToTally() {
    document.getElementById('confirmPostModal')?.classList.add('hidden');
    const indicesToPush = [];
    state.vouchers.forEach((v, idx) => {
      if (v._selected && isReadyVoucher(v)) indicesToPush.push(idx);
    });
    if (!indicesToPush.length) {
      showToast('Tick at least one ready voucher, then post the selected ones together.', 'error');
      return;
    }
    const vouchersToPush = indicesToPush.map(idx => ({ ...state.vouchers[idx], _client_index: idx }));
    const isOptional = el.checkIsOptional.checked;
    const autoCreate = el.checkAutoCreateMasters.checked;
    el.btnCommitToTally.disabled = true;
    const originalText = el.btnCommitText.innerHTML;
    el.btnCommitText.innerHTML = `Posting ${vouchersToPush.length} selected…`;
    try {
      const res = await fetch('/api/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          vouchers: vouchersToPush,
          bulk_selected: true,
          completed_fingerprints: [...completedFingerprints()],
          is_optional: isOptional,
          auto_create_masters: autoCreate,
          edu_mode: false,
          company_name: state.companyName,
          filename: state.currentFilename,
        }),
      });
      const json = await res.json();
      el.btnCommitText.innerHTML = originalText;
      el.commitCountLabel = document.getElementById('commitCountLabel');
      if (!Array.isArray(json.results)) {
        const hint = json.error_hint ? ` — ${json.error_hint}` : '';
        showToast(`${json.error || 'Failed to post to Tally.'}${hint}`, 'error');
        updateSelectionUI();
        return;
      }
      // Per-voucher outcome: successes move to Completed, failures and
      // skipped stay in Pending with their reason on the card.
      (json.results || []).forEach((r) => {
        applyPushResult(state.vouchers[r.client_index], r);
      });
      if (json.credit_balance !== undefined && json.credit_balance !== null
          && state.account) {
        state.account.credit_balance = json.credit_balance;
        if (json.connector) { state.account.connector = json.connector; state.connector = json.connector; }
        renderCreditsPill(); renderFirstRunCta();
      }
      pollPushJobs((json.results || []).filter(r => r.status === 'QUEUED')
        .map(r => r.job_id));
      const pendingLeft = state.vouchers.some(v => !isCompletedVoucher(v));
      state.voucherStatusTab = pendingLeft ? 'pending' : 'completed';
      renderVouchers();
      saveDraftState();
      state.lastIngestionResult = json;
      showResultsModal(json);
    } catch (err) {
      el.btnCommitText.innerHTML = originalText;
      el.commitCountLabel = document.getElementById('commitCountLabel');
      updateSelectionUI();
      showToast('Could not reach the TallyBridge server on this computer. Your selection is still here — retry in a moment.', 'error');
    }
  }

  async function retrySingleVoucher(vIdx, btnEl) {
    const v = state.vouchers[vIdx];
    if (!v) return;

    const isOptional = el.checkIsOptional.checked;
    const autoCreate = el.checkAutoCreateMasters.checked;
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = 'Retrying...';
    }

    try {
      const res = await fetch('/api/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          completed_fingerprints: [...completedFingerprints()],
          vouchers: [v],
          is_optional: isOptional,
          auto_create_masters: autoCreate,
          edu_mode: false,
          company_name: state.companyName,
          filename: state.currentFilename,
        }),
      });
      const json = await res.json();
      if (!res.ok || !Array.isArray(json.results)) {
        v._pushStatus = 'FAILED';
        v._pushError = json.error || 'Failed to post voucher to Tally.';
        v._pushErrorSource = json.error_source || 'TALLY';
        v._pushErrorHint = json.error_hint || '';
        showToast(v._pushError, 'error');
      } else {
        const r = (json.results || [])[0] || {};
        if (r.status === 'QUEUED') {
          applyPushResult(v, r);
          pollPushJobs([r.job_id]);
          showToast(`Voucher #${vIdx + 1} queued for your connector — it will post automatically.`, 'info');
        } else if (r.status === 'SUCCESS') {
          v._pushStatus = 'SUCCESS';
          v._pushError = '';
          v._pushErrorSource = '';
          v._pushErrorHint = '';
          v._selected = false;
          v._postedAt = r.posted_at || new Date().toISOString();
          v._postedRef = r.reference || v.reference || '';
          v._postedOptional = !!r.is_optional;
          rememberCompleted(v);
          if ((json.record_warnings || []).length || (json.orphan_masters || []).length) {
            state.lastIngestionResult = json; showResultsModal(json);
          } else {
            showToast(`Voucher #${vIdx + 1} posted to Tally and moved to Completed.`, 'success');
          }
        } else {
          v._pushStatus = 'FAILED';
          v._pushError = r.message || 'Tally did not accept this voucher.';
          v._pushErrorSource = r.error_source || 'TALLY';
          v._pushErrorHint = r.error_hint || '';
          showToast(`Voucher #${vIdx + 1} failed: ${v._pushError}`, 'error');
        }
      }
    } catch (err) {
      v._pushStatus = 'FAILED';
      v._pushError = err.message;
      showToast(`Retry failed: ${err.message}`, 'error');
    }
    renderVouchers();
    saveDraftState();
  }

  function showResultsModal(data) {
    const okCount = Number(data.success_count || 0);
    const queuedCount = Number(data.queued_count || 0);
    const failCount = Number(data.failure_count || 0);

    const skippedCount = Number(data.skipped_count || 0);
    const warnings = [...(data.record_warnings || []),
      ...(data.orphan_masters || []).map(o => `Unused ledger "${o.name}": ${o.message || 'check it in Tally before deleting manually.'}`)];
    const hasWarnings = warnings.length > 0;
    if (el.resultsBadgeIcon && el.resultsModalTitle && el.resultsModalSubtitle) {
      if (queuedCount > 0 && okCount === 0 && failCount === 0) {
        el.resultsBadgeIcon.className = 'results-badge-icon warn';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>`;
        el.resultsModalTitle.textContent = `Queued for your connector (${queuedCount})`;
        el.resultsModalSubtitle.textContent = data.message || 'Vouchers are queued as signed jobs and will move to Completed once Tally accepts them. Failed posts are auto-refunded.';
      } else if (okCount === 0 && skippedCount > 0 && failCount === 0) {
        el.resultsBadgeIcon.className = 'results-badge-icon warn';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>`;
        el.resultsModalTitle.textContent = 'Nothing was posted';
        el.resultsModalSubtitle.textContent = `${skippedCount} selected ${voucherWord(skippedCount)} were skipped — each card in Pending shows why.`;
      } else if (okCount === 0 && failCount > 0) {
        el.resultsBadgeIcon.className = 'results-badge-icon error';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"></circle><line x1="15" y1="9" x2="9" y2="15"></line><line x1="9" y1="9" x2="15" y2="15"></line></svg>`;
        el.resultsModalTitle.textContent = 'Voucher Creation Failed';
        const firstErr = ((data.results || []).find(r => r.status !== 'SUCCESS') || {}).message || 'All vouchers failed to post.';
        el.resultsModalSubtitle.textContent = firstErr;
      } else if (hasWarnings) {
        el.resultsBadgeIcon.className = 'results-badge-icon warn';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line></svg>`;
        el.resultsModalTitle.textContent = 'Posted — but check these warnings';
        el.resultsModalSubtitle.textContent = warnings.join(' ');
      } else if (okCount > 0 && failCount > 0) {
        el.resultsBadgeIcon.className = 'results-badge-icon warn';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line></svg>`;
        el.resultsModalTitle.textContent = `Partially Created (${okCount} of ${okCount + failCount} Vouchers)`;
        el.resultsModalSubtitle.textContent = `${okCount} moved to Completed, ${failCount + Number(data.skipped_count || 0)} still in Pending — fix those cards and retry`;
      } else {
        el.resultsBadgeIcon.className = 'results-badge-icon';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>`;
        el.resultsModalTitle.textContent = 'Vouchers Successfully Created!';
        el.resultsModalSubtitle.textContent = 'Posted vouchers moved to the Completed tab';
      }
    }

    if (el.btnReviewFailed) {
      if (failCount > 0) el.btnReviewFailed.classList.remove('hidden');
      else el.btnReviewFailed.classList.add('hidden');
    }

    el.resSuccessCount.textContent = okCount + queuedCount;
    el.resMastersCount.textContent = data.new_masters_created || 0;
    el.resFailCount.textContent = failCount + skippedCount;
    el.resModeBadge.textContent = data.is_optional ? 'OPTIONAL' : 'REGULAR';
    el.resModeBadge.classList.toggle('optional', data.is_optional);

    const tbody = el.resultsTableBody;
    tbody.innerHTML = '';

    const sortedResults = [...(data.results || [])].sort((a, b) => {
      const aOk = a.status === 'SUCCESS' ? 0 : 1;
      const bOk = b.status === 'SUCCESS' ? 0 : 1;
      if (aOk !== bOk) return aOk - bOk;
      return (a.index || 0) - (b.index || 0);
    });

    sortedResults.forEach(r => {
      const tr = document.createElement('tr');
      const isOk = r.status === 'SUCCESS';
      tr.className = isOk ? 'res-row-success' : 'res-row-failed';
      const statusBadge = isOk
        ? `<span class="text-emerald-700 dark:text-emerald-300 font-bold">✔ Completed</span>`
        : (r.status === 'QUEUED'
          ? `<span class="text-amber-700 dark:text-amber-300 font-bold">◐ Queued for connector</span>`
          : (r.status === 'SKIPPED'
          ? `<span class="text-amber-700 dark:text-amber-300 font-bold">◐ Skipped — review</span>`
          : `<span class="text-rose-700 dark:text-rose-300 font-bold">✘ Failed — still pending</span>`));
      const detailsHtml = isOk
        ? `<span class="result-ok-text">Posted</span>`
        : (r.status === 'QUEUED'
          ? `<span class="result-ok-text">${escapeHtml(r.message || 'Queued — will post via connector')}</span>`
        : `<div class="result-error-text">
             <span class="error-source-pill ${r.error_source === 'USER' ? 'source-user' : 'source-tally'}">
               ${r.error_source === 'USER' ? 'Check this entry' : 'Tally could not accept this'}
             </span>
             <div>${escapeHtml(r.message || 'Unknown Tally error')}</div>
             ${r.error_hint ? `<div class="error-hint-sub">${escapeHtml(r.error_hint)}</div>` : ''}
           </div>`);

      tr.innerHTML = `
        <td>#${escapeHtml((r.client_index !== undefined ? r.client_index + 1 : r.index))}</td>
        <td>${escapeHtml(String(r.date || '').replace(/^(\d{4})(\d{2})(\d{2})$/, '$3/$2/$1'))}</td>
        <td><strong>${escapeHtml(r.voucher_type)}</strong></td>
        <td>${escapeHtml(r.party_ledger)}</td>
        <td>₹${parseFloat(r.amount).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
        <td><span class="text-xs font-semibold ${r.is_optional ? 'text-teal-700 dark:text-teal-300' : 'text-zinc-600 dark:text-zinc-300'}">${r.is_optional ? 'Optional' : 'Regular'}</span></td>
        <td>${statusBadge}</td>
        <td>${detailsHtml}</td>
      `;
      tbody.appendChild(tr);
    });

    warnings.forEach(w => {
      const tr = document.createElement('tr');
      tr.className = 'res-row-failed';
      tr.innerHTML = `<td colspan="8"><div class="result-error-text"><span class="error-source-pill source-user">Warning — action needed</span><div>${escapeHtml(w)}</div></div></td>`;
      tbody.appendChild(tr);
    });
    el.resultsModal.classList.remove('hidden');
  }

  function downloadAuditLog() {
    if (!state.lastIngestionResult) return;
    const dataStr = 'data:text/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(state.lastIngestionResult, null, 2));
    const dlAnchor = document.createElement('a');
    dlAnchor.setAttribute('href', dataStr);
    dlAnchor.setAttribute('download', `tally_audit_log_${Date.now()}.json`);
    dlAnchor.click();
  }

  // ==========================================================================
  // AUTOCOMPLETE POPUP
  // ==========================================================================
  function showAutocomplete(inputEl, candidates, onSelect, showAll = false) {
    if (!candidates || candidates.length === 0) {
      closeAutocomplete();
      return;
    }

    const val = (inputEl.value || '').toLowerCase().trim();
    let matches;
    if (!val) {
      if (!showAll) {
        closeAutocomplete();
        return;
      }
      matches = candidates.slice(0, 50);
    } else {
      matches = candidates.filter(c => c.toLowerCase().includes(val)).slice(0, 50);
      if (matches.length === 0) {
        if (!showAll) {
          closeAutocomplete();
          return;
        }
        // Raw extracted text doesn't match any Tally master yet — show all live masters
        matches = candidates.slice(0, 50);
      }
    }

    const rect = inputEl.getBoundingClientRect();
    const portal = el.autocompletePortal;
    portal.innerHTML = '';
    portal.style.top = `${rect.bottom + window.scrollY + 4}px`;
    portal.style.left = `${rect.left + window.scrollX}px`;
    portal.style.width = `${Math.max(rect.width, 240)}px`;
    portal.classList.add('max-h-70', 'overflow-y-auto');
    portal.classList.remove('hidden');

    matches.forEach(m => {
      const item = document.createElement('div');
      item.className = 'autocomplete-item';
      item.innerHTML = `
        <span>${escapeHtml(m)}</span>
        <span class="autocomplete-sub">Master</span>
      `;
      item.addEventListener('mousedown', (e) => {
        e.preventDefault();
        onSelect(m);
        closeAutocomplete();
      });
      portal.appendChild(item);
    });
  }

  function closeAutocomplete() {
    el.autocompletePortal.classList.add('hidden');
  }

  // ==========================================================================
  // TOAST NOTIFICATIONS
  // ==========================================================================
  function showToast(message, type = 'info') {
    const clean = String(message || '').replace(/^[\u{1F300}-\u{1FAFF}\u2600-\u27BF]\s*/u, '');
    if (el.toastContainer && [...el.toastContainer.querySelectorAll('.toast-msg')].some(n => n.textContent === clean)) return;
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.setAttribute('role', type === 'error' ? 'alert' : 'status');
    toast.innerHTML = `<span class="toast-msg">${escapeHtml(clean)}</span>` +
      '<button type="button" class="toast-close" aria-label="Dismiss notification">&times;</button>';
    const dismiss = () => { toast.classList.add('opacity-0'); document.body.classList.remove('tb-toast-open'); setTimeout(() => toast.remove(), 250); };
    toast.querySelector('.toast-close').addEventListener('click', dismiss);
    el.toastContainer.appendChild(toast);
    document.body.classList.add('tb-toast-open');
    while (el.toastContainer.children.length > 1) el.toastContainer.firstChild.remove();
    setTimeout(dismiss, type === 'error' ? 7000 : 3500); // every toast expires; close button dismisses sooner
  }

  // ==========================================================================
  // SUITE MODULES: BATCH UPLOAD, COMPLIANCE HUD, GSTR-2B, MIS & LEDGER RULES
  // ==========================================================================
  const suiteState = {
    activeSuite: 'bridge',
    gstr2bFile: null,
    booksFile: null,
    reconData: null,
    reconFilter: 'ALL',
    rules: [],
  };

  function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error(`Failed to read ${file.name}`));
      reader.readAsDataURL(file);
    });
  }

  async function handleBatchUpload(fileList, filePasswords) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (files.length === 1) return handleFileUpload(files[0]);

    const pwMap = Object.assign({}, filePasswords || {});
    showParsingOverlay(`Batch (${files.length} files)`, state.ocrEngine);
    try {
      const payloadFiles = [];
      for (const f of files) {
        const b64 = await readFileAsBase64(f);
        payloadFiles.push({ filename: f.name, file_data: b64 });
      }
      const pdfPassword = (el.pdfPassword ? el.pdfPassword.value.trim() : '') || null;
      const resp = await fetch('/api/parse/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          files: payloadFiles,
          password: pdfPassword,
          pdf_password: pdfPassword,
          file_passwords: pwMap,
          ocr_engine: state.ocrEngine, cloud_consent: !!(document.getElementById('cloudConsent')||{}).checked,
        }),
      });
      const json = await resp.json();
      hideParsingOverlay();
      if (json.success) {
        handleParseSuccess(json);
        if (Array.isArray(json.locked_files) && json.locked_files.length > 0) {
          const lf = json.locked_files[0];
          openFilePasswordModal(
            lf.filename,
            lf.error_code === 'PASSWORD_INVALID' ? lf.error : `${lf.filename} is password-protected — unlock to include it in this batch.`,
            (enteredPw) => {
              pwMap[lf.filename] = enteredPw;
              handleBatchUpload(files, pwMap);
            }
          );
        }
      } else if (json.error_code === 'PASSWORD_REQUIRED' || json.error_code === 'PASSWORD_INVALID') {
        const lockedName = json.filename || (json.locked_files && json.locked_files[0] && json.locked_files[0].filename) || 'Protected file';
        openFilePasswordModal(
          lockedName,
          json.error_code === 'PASSWORD_INVALID' ? (json.error || 'Incorrect password. Please try again.') : '',
          (enteredPw) => {
            pwMap[lockedName] = enteredPw;
            handleBatchUpload(files, pwMap);
          }
        );
      } else {
        showToast(json.error || 'Batch parsing failed.', 'error');
      }
    } catch (err) {
      hideParsingOverlay();
      showToast(`Batch error: ${err.message}`, 'error');
    }
  }

  function updateComplianceHud(audit) {
    const scoreEl = document.getElementById('hudComplianceScore');
    const warnEl = document.getElementById('hudComplianceWarnCount');
    if (!scoreEl) return;
    if (!audit) {
      scoreEl.textContent = 'No flags';
      if (warnEl) warnEl.classList.add('hidden');
      return;
    }
    const totalFlags = (audit.error_count || 0) + (audit.warning_count || 0);
    scoreEl.textContent = totalFlags ? `${totalFlags} check${totalFlags > 1 ? 's' : ''} to review` : 'No flags';
    scoreEl.className = `metric-pill ${totalFlags ? 'new' : 'matched'}`;
    if (warnEl) {
      if (totalFlags > 0) {
        warnEl.textContent = '';
        warnEl.classList.add('hidden');
      } else {
        warnEl.classList.add('hidden');
      }
    }
  }

  const SUITE_TITLES = { home: 'Home', stuckmoney: 'Money to recover', gstclose: 'GST month-end', incometax: 'Income tax / TDS', closeaudit: 'Balance sheet', exportdesk: 'Exports', agentinbox: 'Agent inbox', importcentre: 'Inbox', contacts: 'Contacts', bridge: 'Create entries', intake: 'Month-end check', gstr2b: 'GST 2B matching', mis: 'Cash flow', rules: 'Ledger rules', statutory: 'Statutory tools' };
  const SUITE_HASH = { home: '#/home', stuckmoney: '#/stuck-money', gstclose: '#/gst-close', incometax: '#/income-tax', closeaudit: '#/close-audit', exportdesk: '#/export-desk', agentinbox: '#/agent-inbox', importcentre: '#/imports', contacts: '#/contacts', bridge: '#/vouchers', intake: '#/month-close', gstr2b: '#/more/gstr2b', mis: '#/more/mis', rules: '#/more/rules', statutory: '#/more/statutory' };
  const HASH_SUITE = Object.fromEntries(Object.entries(SUITE_HASH).map(([k, v]) => [v, k]));
  let suppressHashRoute = false;

  function syncNavActive(suite) {
    document.querySelectorAll('.suite-tab').forEach(btn => {
      const on = btn.dataset.suite === suite;
      btn.classList.toggle('active', on);
      if (on) btn.setAttribute('aria-current', 'page'); else btn.removeAttribute('aria-current');
      const grp = btn.closest('details.tb-nav-details');
      if (grp && on) grp.open = true;
    });
  }
  function clearToasts() {
    if (el.toastContainer) el.toastContainer.innerHTML = '';
  }

  function routeFromHashOrHome() {
    const suite = HASH_SUITE[(window.location.hash || '').split('?')[0]];
    switchSuiteTab(suite || 'home');
  }

  function switchSuiteTab(suite) {
    if (!SUITE_TITLES[suite]) suite = 'home';
    suiteState.activeSuite = suite;
    clearToasts();  // notifications never follow the user across pages
    const rm = document.getElementById('resultsModal');
    if (rm) rm.classList.add('hidden');  // success modal never follows navigation
    syncNavActive(suite);
    document.title = `${SUITE_TITLES[suite]} — TallyBridge AI`;
    if (SUITE_HASH[suite] && window.location.hash !== SUITE_HASH[suite]) {
      suppressHashRoute = true;
      window.location.hash = SUITE_HASH[suite];
      setTimeout(() => { suppressHashRoute = false; }, 0);
    }
    const stepper = document.querySelector('.stepper');
    if (stepper) stepper.classList.toggle('hidden', suite !== 'bridge');

    ['viewUpload', 'viewReview', 'viewProfile', 'viewHistory', 'viewHome', 'viewGstClose', 'viewIncomeTax', 'viewCloseAudit', 'viewExportDesk', 'viewGstr2b', 'viewMis', 'viewRules', 'viewStatutory', 'viewStuckMoney', 'viewIntake', 'viewImportCentre', 'viewContacts', 'viewAgentInbox'].forEach(id => {
      const node = document.getElementById(id);
      if (node) node.classList.add('hidden');
    });

    if (suite === 'home') {
      document.getElementById('viewHome').classList.remove('hidden');
      loadHomeDashboard();
    } else if (suite === 'gstclose') {
      document.getElementById('viewGstClose').classList.remove('hidden');
      loadGstClose();
    } else if (suite === 'incometax') {
      document.getElementById('viewIncomeTax').classList.remove('hidden');
      loadIncomeTax();
    } else if (suite === 'closeaudit') {
      const caView = document.getElementById('viewCloseAudit');
      if (caView) caView.classList.remove('hidden');
      loadCloseAudit();
    } else if (suite === 'exportdesk') {
      const exView = document.getElementById('viewExportDesk');
      if (exView) exView.classList.remove('hidden');
      loadExportDesk();
    } else if (suite === 'bridge') {
      setStep(state.vouchers && state.vouchers.length ? 2 : 1);
    } else if (suite === 'gstr2b') {
      document.getElementById('viewGstr2b').classList.remove('hidden');
    } else if (suite === 'mis') {
      document.getElementById('viewMis').classList.remove('hidden');
      loadMisAnalytics();
    } else if (suite === 'rules') {
      document.getElementById('viewRules').classList.remove('hidden');
      loadRulesList();
    } else if (suite === 'statutory') {
      document.getElementById('viewStatutory').classList.remove('hidden');
      scanTdsCandidates();
      scanEwayCandidates();
    } else if (suite === 'stuckmoney') {
      document.getElementById('viewStuckMoney').classList.remove('hidden');
      loadStuckFromImports();
    } else if (suite === 'intake') {
      document.getElementById('viewIntake').classList.remove('hidden');
    } else if (suite === 'importcentre') {
      document.getElementById('viewImportCentre').classList.remove('hidden');
      if (window.TBAI) window.TBAI.loadInboxStrip();
      if (window.TBAI) window.TBAI.refreshClientMaster();
    } else if (suite === 'agentinbox') {
      document.getElementById('viewAgentInbox').classList.remove('hidden');
      if (window.TBAI) window.TBAI.loadAgentInbox();
    } else if (suite === 'contacts') {
      document.getElementById('viewContacts').classList.remove('hidden');
      loadP2Contacts();
      loadP2Followups();
    }
    const main = document.getElementById('mainContent');
    if (main) main.scrollTop = 0;
    window.scrollTo(0, 0);
  }

  async function runGstr2bRecon() {
    if (!suiteState.gstr2bFile) {
      showToast('Please select a GSTR-2B file (JSON, Excel, or CSV) first.', 'error');
      return;
    }
    try {
      const g2bData = await readFileAsBase64(suiteState.gstr2bFile);
      const body = {
        gstr2b_filename: suiteState.gstr2bFile.name,
        gstr2b_data: g2bData,
        staged_vouchers: state.vouchers || [],
      };
      if (suiteState.booksFile) {
        body.books_filename = suiteState.booksFile.name;
        body.books_data = await readFileAsBase64(suiteState.booksFile);
      }
      const resp = await fetch('/api/gst/reconcile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const json = await resp.json();
      if (!json.success) {
        showToast(json.error || 'Reconciliation failed.', 'error');
        return;
      }
      suiteState.reconData = json;
      renderReconResults(json);
      showToast('GSTR-2B reconciliation complete!', 'success');
    } catch (err) {
      showToast(`Reconciliation error: ${err.message}`, 'error');
    }
  }

  function renderReconResults(data) {
    document.getElementById('reconResultsArea').classList.remove('hidden');
    document.getElementById('btnExportReconExcel').classList.remove('hidden');
    const s = data.summary || {};
    const c = s.counts || {};
    document.getElementById('reconMatchRate').textContent = `${s.match_rate_pct || 0}%`;
    document.getElementById('reconMatchedCount').textContent = (c.MATCHED || 0) + (c.FUZZY_MATCH || 0);
    document.getElementById('reconMismatchCount').textContent = c.AMOUNT_MISMATCH || 0;
    document.getElementById('reconMissing2bCount').textContent = c.MISSING_IN_2B || 0;
    document.getElementById('reconMissingBooksCount').textContent = c.MISSING_IN_BOOKS || 0;

    const t = data.gstr3b_table4 || {};
    const fmt = (n) => `₹${Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    document.getElementById('t3b4a5').textContent = fmt(t.table_4a_5_all_other_itc);
    document.getElementById('t3b4a3').textContent = fmt(t.table_4a_3_inward_rcm);
    document.getElementById('t3b4d1').textContent = fmt(t.table_4d_1_ineligible_17_5);
    document.getElementById('t3bNet').textContent = fmt(t.net_eligible_itc);
    document.getElementById('t3bRisk').textContent = fmt(t.itc_at_risk);
    document.getElementById('t3bUnclaimed').textContent = fmt(t.unclaimed_itc);

    renderReconTable();
  }

  function renderReconTable() {
    const tbody = document.getElementById('reconTableBody');
    if (!tbody || !suiteState.reconData) return;
    const rows = (suiteState.reconData.rows || []).filter(r =>
      suiteState.reconFilter === 'ALL' || r.status === suiteState.reconFilter
    );
    const fmt = (n) => `₹${Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    tbody.innerHTML = rows.length ? rows.map(r => `
      <tr>
        <td><span class="recon-status-pill ${escapeHtml(r.status)}">${escapeHtml(r.status.replace(/_/g, ' '))}</span></td>
        <td class="font-mono text-xs">${escapeHtml(r.gstin || '-')}</td>
        <td>${escapeHtml(r.party_name)}</td>
        <td class="font-mono">${escapeHtml(r.invoice_no || '-')}</td>
        <td>${escapeHtml(r.invoice_date || '-')}</td>
        <td>${fmt(r.gstr2b_value)} <br><small class="text-dim-sm">Tax: ${fmt(r.gstr2b_tax)}</small></td>
        <td>${fmt(r.books_value)} <br><small class="text-dim-sm">Tax: ${fmt(r.books_tax)}</small></td>
        <td class="text-xs">${escapeHtml(r.note)}</td>
      </tr>
    `).join('') : '<tr><td colspan="8" class="text-center p-6">No records in this filter.</td></tr>';
  }

  async function loadMisAnalytics() {
    const openingCash = Number((document.getElementById('misOpeningCash') || {}).value || 0);
    try {
      const resp = await fetch('/api/mis/analytics', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ vouchers: state.vouchers || [], include_tally: true, opening_cash: openingCash }),
      });
      const json = await resp.json();
      if (!json.success) return;
      const k = json.kpis || {};
      const fmt = (n) => `₹${Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
      document.getElementById('misTotalInflow').textContent = fmt(k.total_inflow);
      document.getElementById('misTotalOutflow').textContent = fmt(k.total_outflow);
      document.getElementById('misNetCashflow').textContent = fmt(k.net_cashflow);
      document.getElementById('misMonthlyBurn').textContent = fmt(k.avg_monthly_burn);
      document.getElementById('misRunway').textContent = (!k.total_inflow && !k.total_outflow) ? 'Add entries first' : 'Needs 3+ months of data';

      // Cashflow Chart
      const chart = document.getElementById('misCashflowChart');
      const series = json.cashflow_series || [];
      const maxVal = Math.max(1, ...series.map(s => Math.max(s.inflow, s.outflow)));
      chart.innerHTML = series.length ? series.map(s => `
        <div class="mis-bar-row">
          <span class="font-mono">${escapeHtml(s.period)}</span>
          <div class="mis-bar-track" title="Inflow: ${fmt(s.inflow)}">${chartBar(s.inflow / maxVal * 100, 'text-emerald-500')}</div>
          <div class="mis-bar-track" title="Outflow: ${fmt(s.outflow)}">${chartBar(s.outflow / maxVal * 100, 'text-rose-500')}</div>
          <span class="text-right font-mono ${s.net >= 0 ? 'text-emerald-700 dark:text-emerald-300' : 'text-rose-700 dark:text-rose-300'}">${fmt(s.net)}</span>
        </div>
      `).join('') : '<p class="text-dim-sm">Upload bank statements / invoices or connect Tally to view monthly cash flow.</p>';

      // Ageing
      const ag = json.ageing || { receivables: {}, payables: {} };
      const renderAgeRow = (label, b) => `
        <div class="ageing-row">
          <strong>${label}</strong>
          <div class="ageing-cell"><span>0-30d</span><strong>${fmt(b['0_30'])}</strong></div>
          <div class="ageing-cell"><span>31-60d</span><strong>${fmt(b['31_60'])}</strong></div>
          <div class="ageing-cell"><span>61-90d</span><strong>${fmt(b['61_90'])}</strong></div>
          <div class="ageing-cell"><span>90+d</span><strong>${fmt(b['90_plus'])}</strong></div>
        </div>`;
      document.getElementById('misAgeingBox').innerHTML =
        renderAgeRow('Receivables (AR)', ag.receivables || {}) +
        renderAgeRow('Payables (AP)', ag.payables || {});

      const renderTop = (arr, emptyMsg) => arr && arr.length
        ? arr.map(x => `<div class="mis-top-row"><span>${escapeHtml(x.ledger)}</span><strong class="font-mono">${fmt(x.amount)}</strong></div>`).join('')
        : `<p class="text-dim-sm">${emptyMsg}</p>`;
      document.getElementById('misTopExpenses').innerHTML = renderTop(json.top_expenses, 'No expense vouchers yet.');
      document.getElementById('misTopIncomes').innerHTML = renderTop(json.top_incomes, 'No revenue vouchers yet.');
    } catch (err) {
      console.error(err);
    }
  }

  async function loadRulesList() {
    try {
      const resp = await fetch('/api/rules');
      const json = await resp.json();
      if (json.success) {
        suiteState.rules = json.rules || [];
        renderRulesTable();
      }
    } catch (err) {
      console.error(err);
    }
  }

  function renderRulesTable() {
    const tbody = document.getElementById('rulesTableBody');
    if (!tbody) return;
    tbody.innerHTML = suiteState.rules.length ? suiteState.rules.map(r => `
      <tr>
        <td><strong>${escapeHtml(r.pattern)}</strong></td>
        <td>${escapeHtml(r.ledger_name)}</td>
        <td>${escapeHtml(r.voucher_type || 'Any')}</td>
        <td class="font-mono text-xs">${escapeHtml(r.gstin || '-')}</td>
        <td>${r.hits || 0}</td>
        <td><button type="button" class="btn-secondary" data-del-rule="${escapeHtml(r.id)}">Delete</button></td>
      </tr>
    `).join('') : '<tr><td colspan="6" class="text-center p-6">No saved ledger rules yet. Add one above or click "Save rule" on any voucher.</td></tr>';
  }

  async function saveRuleApi(pattern, ledgerName, voucherType, gstin) {
    const resp = await fetch('/api/rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pattern, ledger_name: ledgerName, voucher_type: voucherType || '', gstin: gstin || '' }),
    });
    const json = await resp.json();
    if (json.success) {
      suiteState.rules = json.rules || [];
      renderRulesTable();
      showToast(`Saved rule: "${pattern}" → "${ledgerName}"`, 'success');
    } else {
      showToast(json.error || 'Failed to save rule.', 'error');
    }
  }

  // ---- Stuck-Money Desk + Month-Close Gate ----
  const stuckState = { items: [], dataset: null };
  const inr = (n) => '₹' + Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 });
  const pluralN = (n, word) => { n = Number(n || 0); return n + ' ' + word + (n === 1 ? '' : 's'); };
  const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  function fmtDate(iso) { return fmtDDMMYYYY(iso); }
  function fmtPeriod(per) {
    const m = String(per || '').match(/^(\d{4})-(\d{2})$/);
    return m ? `${m[2]}/${m[1]}` : (per || '—');
  }
  function relDeadline(item) {
    const d = item && item.days_to_deadline;
    if (d === null || d === undefined) return '';
    if (d < 0) return `${Math.abs(d)}d overdue`;
    if (d === 0) return 'due today';
    return `due in ${d}d`;
  }
  function pill(text, kind) { return `<span class="tb-pill${kind ? ' tb-pill-' + kind : ''}">${escapeHtml(text)}</span>`; }
  function priorityPill(p) {
    const v = String(p || '').toLowerCase();
    return pill(v ? v[0].toUpperCase() + v.slice(1) : '—', v === 'critical' ? 'danger' : v === 'high' ? 'warn' : v === 'medium' ? 'info' : '');
  }
  function statusPill(s) {
    const v = String(s || '').replace(/_/g, ' ');
    const kind = /recover|eligible|done|received|matched|ready/.test(v) ? 'ok'
      : /overdue|blocked|critical|reject|missing|error/.test(v) ? 'danger'
      : /promis|pending|warn|watch|due/.test(v) ? 'warn' : 'info';
    return pill(v ? v[0].toUpperCase() + v.slice(1) : '—', kind);
  }
  async function copyText(text, okMsg) {
    try { await navigator.clipboard.writeText(text); showToast(okMsg || 'Copied to clipboard', 'success'); }
    catch (e) { showToast('Copy failed — select the text and copy manually.', 'error'); }
  }

  async function loadStuckDemo() {
    const resp = await fetch('/api/stuck-money/demo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const json = await resp.json();
    if (!json.success) { showToast(json.error || 'Failed to load demo', 'error'); return; }
    stuckState.dataset = json.dataset;
    renderStuckQueue(json);
  }

  function renderStuckQueue(json) {
    if (json) stuckState.lastJson = json;
    json = stuckState.lastJson || { items: [], summary: {} };
    stuckState.items = json.items || [];
    const s = json.summary || {};
    document.getElementById('stuckSummary').innerHTML =
      `<div><strong>${inr(s.total_at_stake)}</strong><br><span class="text-dim-sm">at stake (${s.open_items ?? 0} open items, ${(s.clients || []).length} clients)</span></div>` +
      `<div><strong>${inr((s.due_within_7_days || {}).amount)}</strong><br><span class="text-dim-sm">due within 7 days</span></div>` +
      `<div><strong>${inr(s.total_recovered)}</strong><br><span class="text-dim-sm">recovered (${s.recovery_rate_percent || 0}%)</span></div>` +
      `<div><strong>${s.duplicates_skipped || 0} dup · ${s.data_issues || 0} data issues</strong><br><span class="text-dim-sm">skipped / flagged on import</span></div>`;
    const q = ((document.getElementById('stuckSearch') || {}).value || '').toLowerCase();
    const pf = (document.getElementById('stuckPriorityFilter') || {}).value || '';
    const activeClient = (document.getElementById('globalClientSelect') || {}).value || '';
    const rows = stuckState.items.map((item, idx) => ({ item, idx })).filter(({ item }) =>
      (!activeClient || item.client === activeClient) &&
      (!pf || String(item.priority_bucket).toLowerCase() === pf) &&
      (!q || [item.counterparty, item.client, item.reference, item.source_label].join(' ').toLowerCase().includes(q)));
    const countEl = document.getElementById('stuckCount');
    if (countEl) countEl.textContent = `${rows.length} of ${stuckState.items.length} items`;
    const body = document.getElementById('stuckTableBody');
    body.innerHTML = rows.map(({ item, idx }) => `
      <tr class="tb-queue-row" data-stuck-row="${idx}" tabindex="0" aria-label="Open evidence for ${escapeHtml(item.counterparty)}">
        <td>${priorityPill(item.priority_bucket)}<span class="tb-score" title="Score = amount × urgency (past deadline counts most)">score ${Number(item.priority_score || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</span></td>
        <td>${escapeHtml(item.source_label)}<span class="tb-cell-sub">${escapeHtml(item.client)}</span></td>
        <td><strong>${escapeHtml(item.counterparty)}</strong><span class="tb-cell-sub tb-mono">${escapeHtml(item.reference)}</span></td>
        <td class="tb-num"><strong>${inr(item.amount_at_stake)}</strong></td>
        <td>${item.deadline ? fmtDate(item.deadline) : 'No deadline'}${relDeadline(item) ? `<span class="tb-cell-sub">${relDeadline(item)}</span>` : ''}</td>
        <td>${statusPill(item.status)}</td>
        <td><button type="button" class="btn-secondary tb-btn-sm tb-open-btn" data-stuck-idx="${idx}">Evidence &amp; chase</button></td>
      </tr>`).join('') || `<tr><td colspan="7" class="text-center p-5">${stuckState.items.length ? 'No items match this search/filter.' : 'Nothing blocked yet. Import client files to build your queue.'}</td></tr>`;
    body.querySelectorAll('[data-stuck-idx]').forEach(btn => {
      btn.addEventListener('click', (e) => { e.stopPropagation(); renderStuckDetail(stuckState.items[Number(btn.dataset.stuckIdx)]); });
    });
    body.querySelectorAll('[data-stuck-row]').forEach(row => {
      const open = () => renderStuckDetail(stuckState.items[Number(row.dataset.stuckRow)]);
      row.addEventListener('click', open);
      row.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
    });
    syncGlobalClients((s.clients || []));
    document.getElementById('stuckNote').textContent = json.ranking_note || '';
    /* drawer opens only on explicit click — never below the fold */
  }

  function closeStuckDrawer() {
    const d = document.getElementById('stuckDetail');
    const scrim = document.getElementById('stuckScrim');
    if (d) d.classList.add('hidden');
    if (scrim) scrim.classList.add('hidden');
  }
  function renderStuckDetail(item) {
    if (!item) return;
    const statuses = ['new', 'chasing', 'replied', 'promised', 'escalated', 'recovered', 'written_off'];
    const drawer = document.getElementById('stuckDetail');
    const scrim = document.getElementById('stuckScrim');
    drawer.classList.remove('hidden');
    if (scrim) { scrim.classList.remove('hidden'); scrim.onclick = closeStuckDrawer; }
    drawer.innerHTML = `
      <div class="tb-drawer-head"><h3>${escapeHtml(item.counterparty)} · ${inr(item.amount_at_stake)}</h3>
      <button type="button" class="tb-modal-close" id="btnStuckClose" aria-label="Close evidence panel">&times;</button></div>
      <p class="tb-drawer-sub">${escapeHtml(item.source_label)} — ${escapeHtml(item.client)} · ${escapeHtml(item.reference || '')}</p>
      <p class="tb-why"><strong>Why ${escapeHtml(String(item.priority_bucket || '').toLowerCase())}:</strong> score ${Number(item.priority_score || 0).toLocaleString('en-IN', { maximumFractionDigits: 0 })} = ${inr(item.amount_at_stake)} × urgency${item.days_to_deadline === null || item.days_to_deadline === undefined ? ' (no deadline set, so urgency is low)' : item.days_to_deadline < 0 ? ` (${Math.abs(item.days_to_deadline)} days past deadline)` : ` (due in ${item.days_to_deadline} days)`}.</p>
      <p>${escapeHtml(item.reason)}</p>
      <p><strong>Next action:</strong> ${escapeHtml(item.next_action)}</p>
      <p><strong>Evidence pack:</strong></p>
      <ul>${(item.evidence || []).map(e => `<li>${escapeHtml(e)}</li>`).join('')}</ul>
      <p><strong>Chase draft (approve before sending):</strong></p>
      <textarea rows="4" id="stuckChaseDraft" readonly aria-label="Chase draft">${escapeHtml(item.chase_draft)}</textarea>
      <div class="tb-approve"><label><input type="checkbox" id="stuckApprove"> I reviewed this draft</label>
      <button type="button" class="btn-secondary tb-btn-sm" id="btnStuckCopy" disabled>Copy draft</button>
      <span class="text-dim-sm">TallyBridge sends nothing — you send it.</span></div>
      <div class="flex flex-wrap gap-2 mt-2 items-center">
        <label>Status
          <select id="stuckStatusSelect">${statuses.map(st => `<option value="${st}"${st === item.status ? ' selected' : ''}>${st}</option>`).join('')}</select>
        </label>
        <label>Recovered ₹ <input type="number" id="stuckRecoveredInput" min="0" value="${item.recovered_amount || 0}" class="w-32"></label>
        <button type="button" class="btn-primary-commit" id="btnStuckSave">Save status</button>
      </div>`;
    const closeBtn = document.getElementById('btnStuckClose');
    if (closeBtn) { closeBtn.addEventListener('click', closeStuckDrawer); closeBtn.focus(); }
    const appr = document.getElementById('stuckApprove');
    if (appr) appr.addEventListener('change', () => { document.getElementById('btnStuckCopy').disabled = !appr.checked; });
    const cp = document.getElementById('btnStuckCopy');
    if (cp) cp.addEventListener('click', () => copyText(document.getElementById('stuckChaseDraft').value, 'Chase draft copied'));
    document.getElementById('btnStuckSave').addEventListener('click', async () => {
      const resp = await fetch('/api/stuck-money/status', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          item_id: item.id,
          status: document.getElementById('stuckStatusSelect').value,
          recovered_amount: Number(document.getElementById('stuckRecoveredInput').value || 0),
        }),
      });
      const json = await resp.json();
      if (!json.success) { showToast(json.error || 'Save failed', 'error'); return; }
      showToast('Status saved', 'success');
      if (stuckState.dataset) {
        const evalResp = await fetch('/api/stuck-money/evaluate', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ dataset: stuckState.dataset }),
        });
        renderStuckQueue(await evalResp.json());
      }
    });
  }

  async function exportStuckCsv() {
    const resp = await fetch('/api/stuck-money/export', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dataset: stuckState.dataset || undefined }),
    });
    const json = await resp.json();
    if (!json.success) { showToast(json.error || 'Export failed', 'error'); return; }
    const blob = new Blob([json.csv], { type: 'text/csv' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = json.filename || 'stuck_money_queue.csv';
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const gateState = { result: null };
  async function loadIntakeDemo(variant) {
    const resp = await fetch('/api/intake/demo', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ variant }),
    });
    const json = await resp.json();
    if (!json.success) { showToast(json.error || 'Gate check failed', 'error'); return; }
    gateState.result = json;
    const s = json.summary || {};
    const blocked = String(json.status).toLowerCase() !== 'ready' && (s.errors || 0) > 0;
    document.getElementById('intakeSummary').innerHTML =
      `<p class="tb-banner ${blocked ? 'tb-banner-danger' : 'tb-banner-info'}">` +
      `<strong>${escapeHtml(json.client_name)}</strong> · ${escapeHtml(fmtPeriod(json.period) === json.period ? json.period : fmtPeriod(json.period))} · ` +
      `${statusPill(json.status)} Completeness ${json.completeness_percent}% · ${s.errors} blocking · ${s.warnings} warnings` +
      (blocked ? '<br>Push blocked — resolve the blocking exceptions or record a reviewer override before posting.' : '<br>This client-month looks ready to post.') + '</p>';
    document.getElementById('intakeChecklist').innerHTML =
      '<ul class="tb-checklist">' + (json.checklist || []).map(c =>
        `<li class="${c.status === 'received' ? 'done' : ''}">${c.status === 'received' ? '✓' : '✗'} ${escapeHtml(c.label)}${c.account_last4 ? ' (…' + escapeHtml(c.account_last4) + ')' : ''} — ${escapeHtml(c.status)}</li>`).join('') + '</ul>';
    document.getElementById('intakeTableBody').innerHTML =
      (json.exceptions || []).map(e => `
        <tr><td>${statusPill(e.severity)}</td><td><strong>${escapeHtml(e.title)}</strong></td>
        <td>${escapeHtml(e.detail)}</td><td>${escapeHtml(e.action)}</td></tr>`).join('')
      || '<tr><td colspan="4" class="text-center p-5">No exceptions — this client-month is ready to post.</td></tr>';
    document.getElementById('intakeQuery').value = json.client_query || '';
  }

  // ---- Phase 2: Import Centre, Contacts, Reply tracking ----
  const p2State = { items: [], contacts: [] };

  async function p2Post(path, body) {
    const resp = await fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    const json = await resp.json();
    if (!json.success) throw new Error(json.error || 'Request failed');
    return json;
  }

  async function p2ImportPayload() {
    const fileInput = document.getElementById('p2File');
    const file = fileInput && fileInput.files[0];
    if (!file) throw new Error('Choose a file first');
    return {
      kind: document.getElementById('p2Kind').value,
      client: document.getElementById('p2Client').value.trim(),
      direction: document.getElementById('p2Direction').value,
      filename: file.name,
      file_data: await readFileAsBase64(file),
    };
  }

  function renderP2ImportResult(json, committed) {
    const sum = (json.import && json.import.summary) || json.summary || {};
    const errors = json.errors || (json.import && json.import.errors_detail) || [];
    const warnings = json.warnings || (json.import && json.import.warnings_detail) || [];
    document.getElementById('p2ImportSummary').innerHTML =
      `<strong>${committed ? 'Import committed' : 'Preview only — nothing stored yet'}</strong> · ` +
      `accepted ${sum.accepted ?? 0} · duplicates in file ${sum.duplicates_in_file ?? 0} · ` +
      `errors ${sum.errors ?? errors.length} · warnings ${sum.warnings ?? warnings.length}` +
      (json.import ? ` · added ${json.import.added} · already imported ${json.import.duplicates_skipped}` : '') +
      (json.label ? `<br><span class="text-dim-sm">${escapeHtml(json.label)}</span>` : '');
    const mapping = json.mapping || {};
    const mappingHtml = Object.keys(mapping).length
      ? '<p><strong>Column mapping:</strong> ' + Object.entries(mapping)
          .map(([k, v]) => `${escapeHtml(k)} → ${escapeHtml(v)}`).join(' · ') + '</p>' : '';
    const issueList = (title, rows) => rows.length
      ? `<p><strong>${title}:</strong></p><ul>` + rows.slice(0, 20).map(e =>
          `<li>Row ${e.row ?? '—'} ${escapeHtml(e.field || '')}: ${escapeHtml(e.message || '')}</li>`).join('') + '</ul>' : '';
    const preview = json.preview_rows || [];
    let previewHtml = '';
    if (preview.length) {
      const keys = Object.keys(preview[0]).filter(k => !k.startsWith('_') && k !== 'dedupe_key').slice(0, 8);
      const cell = (k, v) => {
        if (v === null || v === undefined || v === '') return '—';
        if (/amount|value|tax|itc|balance|total/i.test(k) && !isNaN(Number(v))) return inr(v);
        if (/date/i.test(k)) return fmtDate(v);
        return escapeHtml(String(v));
      };
      previewHtml = `<p><strong>Preview (first ${Math.min(preview.length, 10)} rows):</strong></p>` +
        '<div class="results-table-wrap tb-table-wrap"><table class="results-table tb-table"><thead><tr>' +
        keys.map(k => `<th scope="col">${escapeHtml(k.replace(/_/g, ' '))}</th>`).join('') + '</tr></thead><tbody>' +
        preview.slice(0, 10).map(r => '<tr>' + keys.map(k => `<td>${cell(k, r[k])}</td>`).join('') + '</tr>').join('') +
        '</tbody></table></div>' +
        '<details class="tb-details"><summary>Developer details (raw preview JSON)</summary><pre>' +
        escapeHtml(JSON.stringify(preview.slice(0, 5), null, 1)) + '</pre></details>';
    }
    document.getElementById('p2ImportDetail').innerHTML =
      mappingHtml + issueList('Errors (rows skipped)', errors) +
      issueList('Warnings', warnings) + previewHtml;
    const commitBtn = document.getElementById('btnP2Commit');
    if (commitBtn && !committed) { commitBtn.disabled = false; commitBtn.title = 'Commit the previewed file'; }
  }

  function renderP2Queue(json) {
    if (json) p2State.lastJson = json;
    json = p2State.lastJson || { items: [], summary: {} };
    p2State.items = json.items || [];
    const s = json.summary || {};
    document.getElementById('p2QueueSummary').innerHTML =
      `<div><strong>${inr(s.total_at_stake)}</strong><br><span class="text-dim-sm">at stake (${s.open_items ?? 0} open, ${(s.clients || []).length} clients)</span></div>` +
      `<div><strong>${inr(s.total_recovered)}</strong><br><span class="text-dim-sm">recovered (${s.recovery_rate_percent || 0}%)</span></div>` +
      `<div><strong>${(json.unmatched_counterparties || []).length} unmatched</strong><br><span class="text-dim-sm">counterparties need contacts</span></div>` +
      `<div><strong>${(json.followups || []).length} follow-ups due</strong><br><span class="text-dim-sm">reply tracking</span></div>`;
    const q = ((document.getElementById('p2QueueSearch') || {}).value || '').toLowerCase();
    const cf = (document.getElementById('p2QueueContactFilter') || {}).value || '';
    const rows = p2State.items.map((item, idx) => ({ item, idx })).filter(({ item }) =>
      (!cf || (cf === 'matched') === Boolean(item.contact)) &&
      (!q || [item.counterparty, item.client, item.reference, item.source_label].join(' ').toLowerCase().includes(q)));
    const countEl = document.getElementById('p2QueueCount');
    if (countEl) countEl.textContent = `${rows.length} of ${p2State.items.length} items`;
    const body = document.getElementById('p2QueueBody');
    body.innerHTML = rows.map(({ item, idx }) => `
      <tr>
        <td>${priorityPill(item.priority_bucket)}</td>
        <td>${escapeHtml(item.source_label)}</td>
        <td>${escapeHtml(item.client)}</td>
        <td><strong>${escapeHtml(item.counterparty)}</strong></td>
        <td class="tb-mono">${escapeHtml(item.reference)}</td>
        <td class="tb-num"><strong>${inr(item.amount_at_stake)}</strong></td>
        <td>${fmtDate(item.deadline)}${relDeadline(item) ? `<br><span class="text-dim-sm">${relDeadline(item)}</span>` : ''}</td>
        <td>${item.contact ? pill('Matched: ' + item.contact.name, 'ok') : pill('Unmatched', 'warn')}</td>
        <td>${statusPill(item.status)}</td>
        <td><button type="button" class="btn-secondary tb-btn-sm" data-p2-idx="${idx}">Timeline</button></td>
      </tr>`).join('') || `<tr><td colspan="10" class="text-center p-5">${p2State.items.length ? 'No items match this search/filter.' : 'No open items from imports yet. Import a file to get started.'}</td></tr>`;
    body.querySelectorAll('[data-p2-idx]').forEach(btn => {
      btn.addEventListener('click', () => renderP2ItemDetail(p2State.items[Number(btn.dataset.p2Idx)]));
    });
    renderP2Unmatched(json.unmatched_counterparties || []);
    renderP2Followups(json.followups || []);
    if (p2State.items.length) renderP2ItemDetail(p2State.items[0]);
  }

  function renderP2ItemDetail(item) {
    if (!item) return;
    const timeline = (item.timeline || []).map(e =>
      `<li>${fmtDate(e.event_date)} · <strong>${escapeHtml(String(e.event_type).replace(/_/g, ' '))}</strong>` +
      (e.promise_date ? ` · promise ${fmtDate(e.promise_date)}` : '') +
      (e.amount_recovered ? ` · recovered ${inr(e.amount_recovered)}` : '') +
      (e.next_follow_up ? ` · next follow-up ${fmtDate(e.next_follow_up)}` : '') +
      (e.evidence_note ? ` · evidence: ${escapeHtml(e.evidence_note)}` : '') +
      (e.note ? ` · ${escapeHtml(e.note)}` : '') + '</li>').join('');
    document.getElementById('p2ItemDetail').innerHTML = `
      <h3>${escapeHtml(item.source_label)} — ${escapeHtml(item.client)} · ${escapeHtml(item.counterparty)} · ${inr(item.amount_at_stake)}</h3>
      <p>${escapeHtml(item.reason)}</p>
      <p><strong>Contact:</strong> ${item.contact
        ? escapeHtml(item.contact.name) + ' · ' + escapeHtml(item.contact.email || '') + ' · ' + escapeHtml(item.contact.phone || '')
        : 'Unmatched — add this counterparty in Contacts & Follow-ups'}</p>
      <p><strong>Provenance:</strong> ${item.provenance
        ? escapeHtml(item.provenance.file || '') + ' row ' + escapeHtml(String(item.provenance.row ?? ''))
        : 'demo/dataset'}</p>
      <p><strong>Chase draft (approve before sending — software sends nothing):</strong></p>
      <textarea rows="3" id="p2ChaseDraft" readonly aria-label="Chase draft">${escapeHtml(item.chase_draft)}</textarea>
      <div class="tb-approve"><label><input type="checkbox" id="p2Approve"> I reviewed this draft</label>
      <button type="button" class="btn-secondary tb-btn-sm" id="btnP2Copy" disabled>Copy draft</button></div>
      <h4>Reply timeline</h4>
      <ul>${timeline || '<li>No events yet.</li>'}</ul>
      <div class="flex flex-wrap gap-2 items-end">
        <label>Event<br><select id="p2EventType">
          <option value="chase_approved">Chase approved</option>
          <option value="chase_sent">Chase sent (by human)</option>
          <option value="reply_received">Reply received</option>
          <option value="promise">Promise to pay/file</option>
          <option value="partial_recovery">Partial recovery</option>
          <option value="recovered">Recovered</option>
          <option value="escalated">Escalated</option>
          <option value="follow_up">Follow-up scheduled</option>
          <option value="note">Note</option>
        </select></label>
        <label>Promise date<br><input type="date" id="p2PromiseDate"></label>
        <label>Amount promised ₹<br><input type="number" id="p2AmountPromised" min="0" class="w-32"></label>
        <label>Amount recovered ₹<br><input type="number" id="p2AmountRecovered" min="0" class="w-32"></label>
        <label>Next follow-up<br><input type="date" id="p2NextFollowUp"></label>
        <label>Evidence note<br><input type="text" id="p2EvidenceNote" placeholder="bank credit / 2B / 26AS"></label>
        <label>Note<br><input type="text" id="p2EventNote"></label>
        <button type="button" class="btn-primary-commit" id="btnP2EventSave">Record event</button>
      </div>`;
    const p2Appr = document.getElementById('p2Approve');
    if (p2Appr) p2Appr.addEventListener('change', () => { document.getElementById('btnP2Copy').disabled = !p2Appr.checked; });
    const p2Cp = document.getElementById('btnP2Copy');
    if (p2Cp) p2Cp.addEventListener('click', () => copyText(document.getElementById('p2ChaseDraft').value, 'Chase draft copied'));
    document.getElementById('btnP2EventSave').addEventListener('click', async () => {
      try {
        const json = await p2Post('/api/phase2/timeline/add', {
          event: {
            item_id: item.id, client: item.client,
            counterparty: item.counterparty,
            contact_id: item.contact ? item.contact.id : null,
            current_status: item.status,
            event_type: document.getElementById('p2EventType').value,
            promise_date: document.getElementById('p2PromiseDate').value || null,
            amount_promised: Number(document.getElementById('p2AmountPromised').value || 0) || null,
            amount_recovered: Number(document.getElementById('p2AmountRecovered').value || 0) || null,
            next_follow_up: document.getElementById('p2NextFollowUp').value || null,
            evidence_note: document.getElementById('p2EvidenceNote').value,
            note: document.getElementById('p2EventNote').value,
          },
        });
        showToast('Timeline event recorded', 'success');
        renderP2Queue(json);
      } catch (err) { showToast(err.message, 'error'); }
    });
  }

  function renderP2Unmatched(rows) {
    const node = document.getElementById('p2Unmatched');
    if (!node) return;
    node.innerHTML = rows.length ? '<ul>' + rows.map((r, i) =>
      `<li><strong>${escapeHtml(r.counterparty)}</strong> (${escapeHtml(r.client)}) — ${r.items} item(s), ${inr(r.amount_at_stake)}` +
      (r.fuzzy_candidate ? ` · possible match: ${escapeHtml(r.fuzzy_candidate.name)} (${Math.round(r.fuzzy_candidate.similarity * 100)}%) — confirm before linking` : '') +
      ` <button type="button" class="btn-secondary tb-btn-sm" data-add-contact="${i}">Add contact</button></li>`).join('') + '</ul>'
      : '<p>All counterparties matched to contacts.</p>';
    node.querySelectorAll('[data-add-contact]').forEach(btn => btn.addEventListener('click', () => {
      const r = rows[Number(btn.dataset.addContact)];
      switchSuiteTab('contacts');
      document.getElementById('p2ContactId').value = '';
      document.getElementById('p2ContactName').value = r.counterparty || '';
      document.getElementById('p2ContactClient').value = r.client || '';
      document.getElementById('p2ContactName').focus();
      showToast('Contact form prefilled — add email/phone, then Save contact.', 'info');
    }));
  }

  function renderP2Followups(rows) {
    const node = document.getElementById('p2Followups');
    if (!node) return;
    node.innerHTML = rows.length ? '<ul>' + rows.map(r =>
      `<li><strong>${escapeHtml(r.counterparty || '')}</strong> (${escapeHtml(r.client || '')}) — ${escapeHtml(r.source_label || '')} ${inr(r.amount_at_stake)} · ${escapeHtml((r.reasons || []).join('; '))}</li>`).join('') + '</ul>'
      : '<p>No follow-ups due in the next 7 days.</p>';
  }

  async function loadP2Contacts() {
    try {
      const json = await p2Post('/api/phase2/contacts/list', {
        query: (document.getElementById('p2ContactSearch') || {}).value || '',
      });
      p2State.contacts = json.contacts || [];
      renderP2ContactsTable();
    } catch (err) { showToast(err.message, 'error'); }
  }

  function renderP2ContactsTable() {
      const tf = (document.getElementById('p2ContactTypeFilter') || {}).value || '';
      const rows = p2State.contacts.map((c, idx) => ({ c, idx })).filter(({ c }) => !tf || c.type === tf);
      document.getElementById('p2ContactsBody').innerHTML =
        rows.map(({ c, idx }) => `
          <tr><td>${escapeHtml(c.name)}</td><td>${escapeHtml(c.type)}</td>
          <td>${escapeHtml(c.client || '')}</td><td>${escapeHtml(c.gstin || '')}</td>
          <td>${escapeHtml(c.tan || '')}</td><td>${escapeHtml(c.email || '')}</td>
          <td>${escapeHtml(c.phone || '')}</td><td>${escapeHtml(c.udyam_category || '')}</td>
          <td><button type="button" class="btn-secondary tb-btn-sm" data-p2-contact="${idx}">Edit</button></td></tr>`).join('')
        || `<tr><td colspan="9" class="text-center p-5">${p2State.contacts.length ? 'No contacts of this type.' : 'No contacts yet — import contacts or add one below.'}</td></tr>`;
      document.querySelectorAll('[data-p2-contact]').forEach(btn => {
        btn.addEventListener('click', () => {
          const c = p2State.contacts[Number(btn.dataset.p2Contact)];
          document.getElementById('p2ContactId').value = c.id || '';
          document.getElementById('p2ContactName').value = c.name || '';
          document.getElementById('p2ContactType').value = c.type || 'other';
          document.getElementById('p2ContactClient').value = c.client || '';
          document.getElementById('p2ContactGstin').value = c.gstin || '';
          document.getElementById('p2ContactTan').value = c.tan || '';
          document.getElementById('p2ContactEmail').value = c.email || '';
          document.getElementById('p2ContactPhone').value = c.phone || '';
          document.getElementById('p2ContactUdyam').value = c.udyam_category || '';
        });
      });
  }

  async function loadP2Followups() {
    try {
      const json = await p2Post('/api/phase2/followups', {});
      renderP2Unmatched(json.unmatched_counterparties || []);
      renderP2Followups(json.followups || []);
    } catch (err) { showToast(err.message, 'error'); }
  }

  function downloadCsv(json) {
    const blob = new Blob([json.csv], { type: 'text/csv' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = json.filename || 'export.csv';
    a.click();
    URL.revokeObjectURL(a.href);
  }

  function initPhase2() {
    const bind = (id, fn) => {
      const node = document.getElementById(id);
      if (node) node.addEventListener('click', fn);
    };
    bind('btnP2Preview', async () => {
      try { renderP2ImportResult(await p2Post('/api/phase2/import/preview', await p2ImportPayload()), false); }
      catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2Commit', async () => {
      if (!window.confirm('Commit this import? Previewed rows will be stored and added to the queue. Re-importing the same file adds nothing twice.')) return;
      try {
        const json = await p2Post('/api/phase2/import/commit', await p2ImportPayload());
        renderP2ImportResult(json, true);
        renderP2Queue(json);
        showToast('Import committed', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2Demo', async () => {
      try {
        const json = await p2Post('/api/phase2/import/demo', {});
        renderP2ImportResult({ summary: { accepted: (json.demo_imports || []).reduce((a, i) => a + i.added, 0), errors: 0, warnings: 0 }, label: json.label }, true);
        renderP2Queue(json);
        showToast('Sample data loaded (invented names and amounts)', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2Queue', async () => {
      try { renderP2Queue(await p2Post('/api/phase2/queue', {})); }
      catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2ContactSearch', loadP2Contacts);
    bind('btnP2ContactSave', async () => {
      const cName = document.getElementById('p2ContactName').value.trim();
      const cClient = document.getElementById('p2ContactClient').value.trim();
      const cEmail = document.getElementById('p2ContactEmail').value.trim();
      if (!cName || !cClient) { showToast('Name and client are required to save a contact.', 'error'); return; }
      if (cEmail && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cEmail)) { showToast('Email looks incomplete — check it and save again.', 'error'); return; }
      try {
        await p2Post('/api/phase2/contacts/save', { contact: {
          id: document.getElementById('p2ContactId').value || null,
          name: document.getElementById('p2ContactName').value,
          type: document.getElementById('p2ContactType').value,
          client: document.getElementById('p2ContactClient').value,
          gstin: document.getElementById('p2ContactGstin').value,
          tan: document.getElementById('p2ContactTan').value,
          email: document.getElementById('p2ContactEmail').value,
          phone: document.getElementById('p2ContactPhone').value,
          udyam_category: document.getElementById('p2ContactUdyam').value,
        }});
        showToast('Contact saved', 'success');
        loadP2Contacts();
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2ContactsExport', async () => {
      try { downloadCsv(await p2Post('/api/phase2/export', { what: 'contacts' })); }
      catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2FollowupsExport', async () => {
      try { downloadCsv(await p2Post('/api/phase2/export', { what: 'followups' })); }
      catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnP2TimelineExport', async () => {
      try { downloadCsv(await p2Post('/api/phase2/export', { what: 'timeline' })); }
      catch (err) { showToast(err.message, 'error'); }
    });
  }

  // ==========================================================================
  // PHASE 3 UI: Home dashboard + GST Close + navigation helpers
  // ==========================================================================
  const homeState = { loading: false };
  const gstState = { list: [], ws: null, loaded: false, tab: 'readiness', selectedEntry: null };
  const caState = { list: [], ws: null, loaded: false, loading: false, tab: 'overview', selectedConf: null, confSearch: '', confState: '' };
  const exState = { list: [], ws: null, loaded: false, loading: false, tab: 'overview', sel: {}, search: {}, filter: {} };

  async function loadStuckFromImports() {
    if (stuckState.items && stuckState.items.length) return;
    try {
      const json = await p2Post('/api/phase2/queue', {});
      if ((json.items || []).length) renderStuckQueue(json);
    } catch (e) { /* Stuck page keeps its sample-data empty state */ }
  }

  function kpiCard(label, value, sub, gotoSuite, kind) {
    return `<button type="button" class="tb-kpi${kind ? ' tb-kpi-' + kind : ''}" data-goto="${gotoSuite}" aria-label="${escapeHtml(label)}: ${escapeHtml(value)}. ${escapeHtml(sub)}">
      <span class="tb-kpi-label">${escapeHtml(label)}</span>
      <span class="tb-kpi-value">${escapeHtml(value)}</span>
      <span class="tb-kpi-sub">${escapeHtml(sub)}</span></button>`;
  }

  async function loadHomeDashboard() {
    if (homeState.loading) return;
    homeState.loading = true;
    const greet = document.getElementById('homeGreeting');
    const today = new Date();
    if (greet) greet.textContent = fmtDDMMYYYY(today);
    const settle = async (fn) => { try { return { ok: true, data: await fn() }; } catch (e) { return { ok: false, error: e }; } };
    const [queueR, followR, gstR, itR, caR, exR] = await Promise.all([
      settle(() => p2Post('/api/phase2/queue', {})),
      settle(() => p2Post('/api/phase2/followups', {})),
      settle(() => p2Post('/api/phase3/workspace', {})),
      settle(() => p2Post('/api/phase4/workspaces', {})),
      settle(() => p2Post('/api/phase5/workspaces', {})),
      settle(() => p2Post('/api/phase6/workspaces', {})),
    ]);
    homeState.loading = false;
    const queue = queueR.ok ? queueR.data : null;
    const follow = followR.ok ? followR.data : null;
    const gstWs = gstR.ok ? (gstR.data.workspaces || []) : null;
    const s = (queue && queue.summary) || {};
    const hasQueue = Boolean(queue && (s.open_items > 0 || s.rows_seen > 0));
    const unmatched = follow ? (follow.unmatched_counterparties || []) : (queue ? (queue.unmatched_counterparties || []) : null);
    const followups = follow ? (follow.followups || []) : (queue ? (queue.followups || []) : null);
    const itWs = itR.ok ? (itR.data.workspaces || []) : null;
    const itPick = itWs && itWs.length
      ? [...itWs].sort((a, b) => ((b.checklist || {}).status === 'blocked') - ((a.checklist || {}).status === 'blocked') || String(b.fy).localeCompare(String(a.fy)))[0]
      : null;
    const caWs = caR.ok ? (caR.data.workspaces || []) : null;
    const caPick = caWs && caWs.length
      ? [...caWs].sort((a, b) => (caBlocked(b) - caBlocked(a)) || String(b.fy).localeCompare(String(a.fy)))[0]
      : null;
    const exWs = exR.ok ? (exR.data.workspaces || []) : null;
    const exPick = exWs && exWs.length
      ? [...exWs].sort((a, b) => (exBlocked(b) - exBlocked(a)) ||
          caNum((b.summary || {}).stuck_total) - caNum((a.summary || {}).stuck_total) ||
          String(b.fy).localeCompare(String(a.fy)))[0]
      : null;
    const gstPick = gstWs && gstWs.length
      ? [...gstWs].sort((a, b) => ((b.checklist || {}).status === 'blocked') - ((a.checklist || {}).status === 'blocked') || String(b.period).localeCompare(String(a.period)))[0]
      : null;

    const emptyEl = document.getElementById('homeEmpty');
    const isEmptyHome = !hasQueue && !gstPick && !itPick && !caPick && !exPick;
    if (emptyEl) emptyEl.classList.toggle('hidden', !isEmptyHome || !(document.getElementById('firstRunCta') || {}).classList?.contains('hidden'));
    // Empty home (critic R3): no wall of "Not started" KPI cards above
    // the start-here CTA. Cards return as soon as any desk has data.
    const kpiGrid = document.getElementById('homeKpis');
    if (kpiGrid) kpiGrid.classList.toggle('hidden', isEmptyHome);

    const cards = [];
    cards.push(!queueR.ok
      ? kpiCard('At stake', "Couldn't load", 'Check the local server, then Refresh', 'importcentre', 'danger')
      : hasQueue
        ? kpiCard('At stake', inr(s.total_at_stake), `${s.open_items} open items · ${(s.clients || []).length} clients · ${inr(s.total_recovered)} recovered`, 'stuckmoney')
        : kpiCard('At stake', 'No data yet', 'Import client files to build the queue', 'importcentre'));
    cards.push(followups === null
      ? kpiCard('Follow-ups due', "Couldn't load", 'Open Contacts to retry', 'contacts', 'danger')
      : kpiCard('Follow-ups due', String(followups.length), followups.length ? 'Due in the next 7 days' : 'Nothing due in the next 7 days', 'contacts', followups.length ? 'warn' : 'ok'));
    cards.push(!gstR.ok
      ? kpiCard('GST month-end', "Couldn't load", 'Open GST Close to retry', 'gstclose', 'danger')
      : gstPick
        ? kpiCard('GST month-end', `${(gstPick.checklist || {}).readiness_score ?? '—'}%`,
            `${gstPick.client} · ${fmtPeriod(gstPick.period)} · ${(gstPick.checklist || {}).status || ''}${((gstPick.checklist || {}).blockers || []).length ? ' · ' + gstPick.checklist.blockers.length + ' blockers' : ''} · Net ITC ${inr((gstPick.summary || {}).net_itc_4c)}`,
            'gstclose', (gstPick.checklist || {}).status === 'blocked' ? 'danger' : 'ok')
        : kpiCard('GST month-end', 'No data yet', 'Import a purchase register + GSTR-2B to begin', 'gstclose'));
    cards.push(!itR.ok
      ? kpiCard('Income tax / TDS', "Couldn't load", 'Open Income Tax / TDS to retry', 'incometax', 'danger')
      : itPick
        ? kpiCard('Income tax / TDS', `${(itPick.checklist || {}).readiness_score ?? '—'}%`,
            `${itPick.client} · FY ${itPick.fy} · TDS at stake ${inr((itPick.summary || {}).receivable_at_stake)} · payable shortfall ${inr((itPick.summary || {}).payable_shortfall)}${(itPick.summary || {}).advance_next_due ? ' · advance tax ' + inr(itPick.summary.advance_next_due.shortfall) + ' by ' + fmtDate(itPick.summary.advance_next_due.due_date) : ''}`,
            'incometax', (itPick.checklist || {}).status === 'blocked' ? 'danger' : 'ok')
        : kpiCard('Income tax / TDS', 'No data yet', 'Import TDS books, 26AS or AIS to begin', 'incometax'));
    cards.push(!caR.ok
      ? kpiCard('Balance sheet', "Couldn't load", 'Open Close & Audit to retry', 'closeaudit', 'danger')
      : caPick
        ? kpiCard('Balance sheet', `${caScore(caPick) ?? '—'}%`,
            `${caPick.client} · FY ${caPick.fy} · screening ${inr(caAtStake(caPick))} · ${(caPick.summary || {}).confirmations_open || 0} confirmations open · ${(caPick.summary || {}).pbc_overdue || 0} PBC overdue`,
            'closeaudit', caBlocked(caPick) ? 'danger' : 'ok')
        : kpiCard('Balance sheet', 'No data yet', 'Import a trial balance to begin', 'closeaudit'));
    cards.push(!exR.ok
      ? kpiCard('Exports', "Couldn't load", 'Open Export Desk to retry', 'exportdesk', 'danger')
      : exPick
        ? kpiCard('Exports', `${exScore(exPick) ?? '—'}%`,
            `${exPick.client} · FY ${exPick.fy} · ${inr((exPick.summary || {}).stuck_total)} stuck · ${(exPick.summary || {}).exceptions_open || 0} exceptions (${(exPick.summary || {}).exceptions_overdue || 0} overdue) · realization overdue ${inr((exPick.summary || {}).realization_overdue_amount)}`,
            'exportdesk', exBlocked(exPick) ? 'danger' : 'ok')
        : kpiCard('Exports', 'No data yet', 'Import shipments or incentives to begin', 'exportdesk'));
    cards.push(unmatched === null
      ? kpiCard('Unmatched', "Couldn't load", 'Open Contacts to retry', 'contacts', 'danger')
      : kpiCard('Unmatched counterparties', String(unmatched.length),
          unmatched.length ? `${inr(unmatched.reduce((a, u) => a + (u.amount_at_stake || 0), 0))} needs a contact to chase` : 'All counterparties matched',
          'contacts', unmatched.length ? 'warn' : 'ok'));
    const gate = gateState.result;
    cards.push(gate
      ? kpiCard('Month-Close gate', String(gate.status || '').toUpperCase() || '—',
          `${gate.client_name} · ${(gate.summary || {}).errors ?? 0} blocking · completeness ${gate.completeness_percent}%`,
          'intake', (gate.summary || {}).errors ? 'danger' : 'ok')
      : kpiCard('Month-Close gate', 'Not run yet', 'Run a check before posting a client-month', 'intake'));
    document.getElementById('homeKpis').innerHTML = cards.join('');

    const attn = document.getElementById('homeAttention');
    const itAttn = itPick && (((itPick.summary || {}).receivable_at_stake > 0) || ((itPick.summary || {}).payable_overdue > 0) || ((itPick.summary || {}).correction_followups_overdue > 0))
      ? `<button type="button" class="tb-attn-row" data-goto="incometax">${priorityPill('high')}<span class="tb-attn-main"><strong>Income Tax / TDS — ${escapeHtml(itPick.client)} FY ${escapeHtml(itPick.fy)}</strong><span class="tb-attn-sub">${pluralN((itPick.summary || {}).receivable_open, 'TDS credit exception')} · ${pluralN((itPick.summary || {}).correction_followups_overdue, 'correction follow-up')} overdue · ${pluralN((itPick.summary || {}).payable_overdue, 'overdue deposit')}</span></span><span class="tb-attn-amt">${inr((itPick.summary || {}).receivable_at_stake)}</span></button>`
      : '';
    const caAttn = caPick && (caBlocked(caPick) || caAtStake(caPick) > 0 || ((caPick.summary || {}).pbc_overdue > 0))
      ? `<button type="button" class="tb-attn-row" data-goto="closeaudit">${priorityPill(caBlocked(caPick) ? 'critical' : 'high')}<span class="tb-attn-main"><strong>Close &amp; Audit — ${escapeHtml(caPick.client)} FY ${escapeHtml(caPick.fy)}</strong><span class="tb-attn-sub">${caScore(caPick) ?? '—'}% ready${caBlocked(caPick) ? ' · blocked' : ''} · ${(caPick.summary || {}).confirmations_open || 0} confirmations open · ${(caPick.summary || {}).allocations_open || 0} allocations open · ${(caPick.summary || {}).pbc_overdue || 0} PBC overdue</span></span><span class="tb-attn-amt">${inr(caAtStake(caPick))}</span></button>`
      : '';
    const exAttn = exPick && (exBlocked(exPick) || caNum((exPick.summary || {}).stuck_total) > 0 ||
        ((exPick.summary || {}).exceptions_overdue || 0) > 0)
      ? `<button type="button" class="tb-attn-row" data-goto="exportdesk">${priorityPill(exBlocked(exPick) ? 'critical' : 'high')}<span class="tb-attn-main"><strong>Export Desk — ${escapeHtml(exPick.client)} FY ${escapeHtml(exPick.fy)}</strong><span class="tb-attn-sub">${exScore(exPick) ?? '—'}% ready${exBlocked(exPick) ? ' · blocked' : ''} · ${(exPick.summary || {}).exceptions_open || 0} exceptions (${(exPick.summary || {}).exceptions_overdue || 0} overdue) · incentives stuck ${inr((exPick.summary || {}).incentives_stuck)} · scrip expiring ${inr((exPick.summary || {}).scrip_expiring_amount)}</span></span><span class="tb-attn-amt">${inr((exPick.summary || {}).stuck_total)}</span></button>`
      : '';
    if (!queueR.ok) attn.innerHTML = caAttn + exAttn + '<p class="text-dim-sm">Couldn\'t load the queue. <button type="button" class="btn-secondary tb-btn-sm" id="btnHomeRetry">Retry</button></p>';
    else if (!hasQueue) attn.innerHTML = (caAttn + itAttn + exAttn) || '<p class="text-dim-sm">Nothing here yet. Import outstanding, a purchase register or GSTR-2B — to get started.</p>';
    else if (!(queue.items || []).length) attn.innerHTML = (caAttn + itAttn + exAttn) || '<p class="text-dim-sm">All clear — no open stuck-money items.</p>';
    else attn.innerHTML = caAttn + itAttn + exAttn + queue.items.slice(0, 5).map((item, i) => `
      <button type="button" class="tb-attn-row" data-attn-idx="${i}">
        ${priorityPill(item.priority_bucket)}
        <span class="tb-attn-main"><strong>${escapeHtml(item.counterparty)}</strong>
        <span class="tb-attn-sub">${escapeHtml(item.source_label)} · ${escapeHtml(item.client)} · ${fmtDate(item.deadline)}${relDeadline(item) ? ' · ' + relDeadline(item) : ''}</span></span>
        <span class="tb-attn-amt">${inr(item.amount_at_stake)}</span>
      </button>`).join('');
    attn.querySelectorAll('[data-attn-idx]').forEach(btn => btn.addEventListener('click', () => {
      const item = queue.items[Number(btn.dataset.attnIdx)];
      switchSuiteTab('importcentre');
      if (p2State.lastJson) renderP2Queue(p2State.lastJson);
      renderP2ItemDetail(item);
      const d = document.getElementById('p2ItemDetail');
      if (d) d.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
    }));
    const retry = document.getElementById('btnHomeRetry');
    if (retry) retry.addEventListener('click', loadHomeDashboard);

    const steps = [
      [Boolean(state.connector ? state.connector.online : state.tallyOnline), 'Connect Tally (register company + pair connector)', 'bridge'],
      [hasQueue, 'Import your first client file', 'importcentre'],
      [Boolean(unmatched && unmatched.length === 0 && hasQueue), 'Resolve unmatched counterparties', 'contacts'],
      [Boolean(gstPick), 'Run a GST monthly close', 'gstclose'],
      [Boolean(itPick), 'Review Income Tax / TDS credits', 'incometax'],
      [Boolean(caPick), 'Review balance-sheet close & audit readiness', 'closeaudit'],
      [Boolean(exPick), 'Review export incentives, realization & obligations', 'exportdesk'],
      [Boolean(gate), 'Run the Month-Close gate', 'intake'],
    ];
    document.getElementById('homeChecklist').innerHTML = steps.map(([done, label, suite]) =>
      `<li><a class="flex min-h-11 items-center gap-2 hover:underline ${done ? 'text-teal-700 dark:text-teal-300' : 'text-inherit'}" href="${SUITE_HASH[suite]}" data-goto="${suite}"><span aria-label="${done ? 'Done' : 'Pending'}">${done ? '✓' : '○'}</span>${escapeHtml(label)}</a></li>`).join('');
    renderHomeWow({ s, hasQueue, gstPick, itPick, caPick, exPick });
  }

  // ---- GST Close ----
  const GST_STATE_LABELS = {
    eligible_to_claim: ['Eligible to claim', 'ok'], claimed: ['Claimed', 'ok'],
    ineligible_permanent: ['Ineligible', 'danger'], time_barred_16_4: ['Time-barred 16(4)', 'danger'],
    rule37_reversal_due: ['Rule 37 reversal due', 'danger'], rule37a_reversal_due: ['Rule 37A reversal due', 'danger'],
    rule37_reclaim_eligible: ['Rule 37 re-claimable', 'info'], rule37a_reclaim_eligible: ['Rule 37A re-claimable', 'info'],
    claimed_payment_watch: ['Payment watch (180d)', 'warn'], ims_pending: ['IMS pending', 'warn'],
    ims_rejected: ['IMS rejected', 'danger'], missing_in_2b: ['Missing in GSTR-2B', 'danger'],
    credit_note: ['Credit note', 'info'], not_in_books: ['Not in books', 'warn'],
    unknown_payment_status: ['Payment status unknown', 'warn'],
  };
  function gstStatePill(st) {
    const [label, kind] = GST_STATE_LABELS[st] || [String(st || '—').replace(/_/g, ' '), 'info'];
    return pill(label, kind);
  }

  async function loadGstClose(force) {
    if (gstState.loaded && !force) { renderGstClose(); return; }
    try {
      const list = await p2Post('/api/phase3/workspaces', {});
      gstState.list = list.workspaces || [];
      gstState.loaded = true;
      if (!gstState.list.length) { gstState.ws = null; renderGstClose(); return; }
      const cur = gstState.ws;
      const pick = (cur && gstState.list.find(w => w.client === cur.client && w.period === cur.period))
        || gstState.list.find(w => /Sharma/.test(w.client) && w.period === '2026-11')
        || gstState.list[0];
      await fetchGstWorkspace(pick.client, pick.period);
    } catch (err) {
      showToast(`Couldn't load GST Close: ${err.message}`, 'error');
      gstState.ws = null; renderGstClose();
    }
  }

  async function fetchGstWorkspace(client, period) {
    const json = await p2Post('/api/phase3/workspace', { client, period });
    gstState.ws = (json.workspaces || []).find(w => w.client === client && w.period === period) || (json.workspaces || [])[0] || null;
    renderGstClose();
  }

  function renderGstSelectors() {
    const clientSel = document.getElementById('gstClientSelect');
    const periodSel = document.getElementById('gstPeriodSelect');
    if (!clientSel || !periodSel) return;
    const clients = [...new Set(gstState.list.map(w => w.client))];
    const curClient = gstState.ws ? gstState.ws.client : clients[0];
    clientSel.innerHTML = clients.length
      ? clients.map(c => `<option value="${escapeHtml(c)}"${c === curClient ? ' selected' : ''}>${escapeHtml(c)}</option>`).join('')
      : '<option value="">No client yet</option>';
    const periods = gstState.list.filter(w => w.client === curClient).map(w => w.period).sort().reverse();
    const curPeriod = gstState.ws ? gstState.ws.period : periods[0];
    periodSel.innerHTML = periods.length
      ? periods.map(p => `<option value="${escapeHtml(p)}"${p === curPeriod ? ' selected' : ''}>${escapeHtml(fmtPeriod(p))}</option>`).join('')
      : '<option value="">—</option>';
    const meta = document.getElementById('gstWsMeta');
    if (meta) meta.textContent = gstState.ws
      ? `${gstState.ws.client_gstin || ''} · ${(gstState.ws.entries || []).length} entries · as of ${fmtDate(gstState.ws.as_of)}`
      : '';
  }

  function renderGstClose() {
    renderGstSelectors();
    const empty = document.getElementById('gstEmpty');
    const body = document.getElementById('gstBody');
    if (!gstState.ws) { empty.classList.remove('hidden'); body.classList.add('hidden'); return; }
    empty.classList.add('hidden'); body.classList.remove('hidden');
    document.querySelectorAll('[data-gst-tab]').forEach(t => {
      const on = t.dataset.gstTab === gstState.tab;
      t.classList.toggle('active', on); t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    ['Readiness', 'Table4', 'Register', 'Rule37', 'Ims', 'Chases'].forEach(name => {
      const elx = document.getElementById('gstPanel' + name);
      if (elx) elx.classList.toggle('hidden', name.toLowerCase() !== gstState.tab);
    });
    renderGstReadiness(); renderGstTable4(); renderGstRegister(); renderGstRule37(); renderGstIms(); renderGstChases();
  }

  function renderGstReadiness() {
    const ws = gstState.ws; if (!ws) return;
    const cl = ws.checklist || {}; const s = ws.summary || {};
    const score = cl.readiness_score ?? s.readiness_score ?? 0;
    const signoff = (cl.items || []).find(i => i.key === 'human_signoff');
    document.getElementById('gstPanelReadiness').innerHTML = `
      <div class="tb-card">
        <div class="tb-readiness">
          <div><div class="tb-score">${escapeHtml(score)}%</div><div class="text-dim-sm">readiness · ${escapeHtml(ws.client)} · ${escapeHtml(fmtPeriod(ws.period))}</div></div>
          <div class="tb-progress" role="progressbar" aria-valuenow="${escapeHtml(score)}" aria-valuemin="0" aria-valuemax="100" aria-label="GST close readiness">${chartBar(score)}</div>
          ${statusPill(cl.status || s.close_status || '')}
        </div>
        <div class="tb-kpi-row">
          <div><strong>${inr(s.net_itc_4c)}</strong><br><span class="text-dim-sm">Net ITC 4C</span></div>
          <div><strong>${inr((s.rule37_reversal_due || 0) + (s.rule37a_reversal_due || 0))}</strong><br><span class="text-dim-sm">Reversals due (37/37A)</span></div>
          <div><strong>${inr(s.ims_pending_value)}</strong><br><span class="text-dim-sm">IMS pending ITC</span></div>
          <div><strong>${inr(s.interest_estimate_total)}</strong><br><span class="text-dim-sm">Interest estimate (screening)</span></div>
        </div>
        ${(cl.blockers || []).length ? `<h3>Blockers — fix before filing</h3><ul class="tb-check-rows">${cl.blockers.map(b => `<li>${pill('Blocker', 'danger')}<span class="tb-check-main">${escapeHtml(b)}</span></li>`).join('')}</ul>` : '<p>No blockers recorded.</p>'}
        ${(cl.warnings || []).length ? `<h3 class="mt-3">Warnings</h3><ul class="tb-check-rows">${cl.warnings.map(w => `<li>${pill('Warning', 'warn')}<span class="tb-check-main">${escapeHtml(w)}</span></li>`).join('')}</ul>` : ''}
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Close checklist</h2>
        ${signoff ? `<button type="button" class="btn-secondary tb-btn-sm" id="btnGstSignoff">${signoff.status === 'done' ? 'Undo human sign-off' : 'Record human sign-off'}</button>` : ''}</div>
        <ul class="tb-check-rows">${(cl.items || []).map(i => `
          <li>${statusPill(i.status)}<span class="tb-check-main">${escapeHtml(i.label)}<small>${escapeHtml(i.detail || '')}</small></span></li>`).join('')}
        </ul>
        ${(ws.data_issues || []).length ? `<details class="tb-details"><summary>Data issues (${ws.data_issues.length})</summary><ul>${ws.data_issues.map(d => `<li>${escapeHtml(typeof d === 'string' ? d : (d.message || JSON.stringify(d)))}</li>`).join('')}</ul></details>` : ''}
      </div>`;
    const so = document.getElementById('btnGstSignoff');
    if (so) so.addEventListener('click', async () => {
      try {
        const json = await p2Post('/api/phase3/checklist/update', {
          client: ws.client, period: ws.period,
          checklist_inputs: { human_signoff: signoff.status === 'done' ? 'pending' : 'done' },
        });
        gstState.ws = (json.workspaces || []).find(w => w.client === ws.client && w.period === ws.period) || gstState.ws;
        renderGstClose();
        showToast('Checklist updated. Sign-off is a record only — filing stays human.', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
  }

  function renderGstTable4() {
    const ws = gstState.ws; if (!ws) return;
    const t = ws.table4 || {}; const rows = t.rows || {};
    const order = ['4A1', '4A2', '4A3', '4A4', '4A5', '4A', '4B1', '4B2', '4B', '4C', '4D1', '4D2'];
    const card = (key, label, kind) => rows[key]
      ? kpiCard(label, inr(rows[key].total), rows[key].label, 'gstclose', kind) : '';
    document.getElementById('gstPanelTable4').innerHTML = `
      <div class="tb-t4-grid">
        ${card('4A', '4A · ITC available')}${card('4B', '4B · Reversed', 'warn')}
        ${card('4C', '4C · Net ITC available', 'ok')}${card('4D1', '4D(1) · Reclaimed')}
      </div>
      ${(t.variances || []).length ? `<p class="tb-banner tb-banner-warn"><strong>Variance vs reported figures:</strong> ${t.variances.map(v => `${escapeHtml(v.row)} computed ${inr(v.computed)} vs reported ${inr(v.reported)} (difference ${inr(v.variance)})`).join('; ')}. Explain before filing — portal auto-population is authoritative.</p>` : ''}
      <div class="tb-card">
        <div class="tb-card-head"><h2>GSTR-3B Table 4 — ${escapeHtml(ws.client)} · ${escapeHtml(fmtPeriod(ws.period))}</h2>
        <button type="button" class="btn-secondary tb-btn-sm" id="btnGstCopyT4">Copy values</button></div>
        <div class="results-table-wrap tb-table-wrap"><table class="results-table tb-table">
          <caption class="tb-sr">Table 4 rows with drilldown</caption>
          <thead><tr><th scope="col">Row</th><th scope="col" class="tb-num">IGST</th><th scope="col" class="tb-num">CGST</th><th scope="col" class="tb-num">SGST</th><th scope="col" class="tb-num">Total</th><th scope="col">Drilldown</th></tr></thead>
          <tbody>${order.filter(k => rows[k]).map(k => { const r = rows[k]; return `
            <tr${k === '4C' ? ' class="font-bold"' : ''}>
              <td>${escapeHtml(r.label || k)}</td>
              <td class="tb-num">${inr(r.igst)}</td><td class="tb-num">${inr(r.cgst)}</td>
              <td class="tb-num">${inr(r.sgst)}</td><td class="tb-num"><strong>${inr(r.total)}</strong></td>
              <td>${(r.drilldown || []).length ? `<details class="tb-drill"><summary>${r.drilldown.length} entr${r.drilldown.length === 1 ? 'y' : 'ies'}</summary>
                ${r.drilldown.map(d => `<div>${escapeHtml(d.supplier)} · <span class="tb-mono">${escapeHtml(d.invoice_no)}</span> · ${inr(d.total)} · ${escapeHtml(String(d.state).replace(/_/g, ' '))}</div>`).join('')}</details>` : '—'}</td>
            </tr>`; }).join('')}
          </tbody></table></div>
        ${(t.excluded_from_table4 || []).length ? `<h3 class="mt-3">Excluded from Table 4</h3><ul class="tb-check-rows">${t.excluded_from_table4.map(x => `<li>${gstStatePill(x.state)}<span class="tb-check-main">${escapeHtml(x.supplier)} · <span class="tb-mono">${escapeHtml(x.invoice_no)}</span> · ${inr(x.itc_total)}<small>${escapeHtml(x.reason || '')}</small></span></li>`).join('')}</ul>` : ''}
        ${t.reclaim_ledger_check ? `<details class="tb-details"><summary>Reversal / reclaim ledger check</summary><p>Opening balance ${inr(t.reclaim_ledger_check.opening_reversal_ledger_balance)} · current 4B(2) ${inr(t.reclaim_ledger_check.current_4B2)} · computed 4D(1) ${inr(t.reclaim_ledger_check.computed_4D1)}${t.reclaim_ledger_check.exceeds ? ' · <strong>exceeds the ledger balance — portal warning likely</strong>' : ''}. ${escapeHtml(t.reclaim_ledger_check.note || '')}</p></details>` : ''}
        <p class="text-dim-sm">Screening aid only — verify on the GST portal before filing.</p>
      </div>`;
    const cp = document.getElementById('btnGstCopyT4');
    if (cp) cp.addEventListener('click', () => copyText(
      order.filter(k => rows[k]).map(k => `${rows[k].label}\t${rows[k].total}`).join('\n'), 'Table 4 values copied'));
  }

  function gstFilteredEntries() {
    const ws = gstState.ws; if (!ws) return [];
    const q = ((document.getElementById('gstRegSearch') || {}).value || '').toLowerCase();
    const st = (document.getElementById('gstRegState') || {}).value || '';
    const sup = (document.getElementById('gstRegSupplier') || {}).value || '';
    return (ws.entries || []).filter(e =>
      (!st || e.state === st) && (!sup || e.supplier === sup) &&
      (!q || [e.supplier, e.invoice_no, e.supplier_gstin].join(' ').toLowerCase().includes(q)));
  }

  function renderGstRegister() {
    const ws = gstState.ws; if (!ws) return;
    const stateSel = document.getElementById('gstRegState');
    const supSel = document.getElementById('gstRegSupplier');
    if (stateSel && !stateSel.options.length) {
      const states = [...new Set((ws.entries || []).map(e => e.state))];
      stateSel.innerHTML = '<option value="">All states</option>' + states.map(s =>
        `<option value="${escapeHtml(s)}">${escapeHtml((GST_STATE_LABELS[s] || [s])[0])}</option>`).join('');
    }
    if (supSel) {
      const cur = supSel.value;
      const sups = [...new Set((ws.entries || []).map(e => e.supplier))].sort();
      supSel.innerHTML = '<option value="">All suppliers</option>' + sups.map(s =>
        `<option value="${escapeHtml(s)}"${s === cur ? ' selected' : ''}>${escapeHtml(s)}</option>`).join('');
    }
    const rows = gstFilteredEntries();
    const countEl = document.getElementById('gstRegCount');
    if (countEl) countEl.textContent = `${rows.length} of ${(ws.entries || []).length} entries`;
    const tot = (fn) => rows.reduce((a, e) => a + fn(e), 0);
    document.getElementById('gstRegTotals').innerHTML =
      `<div><strong>${inr(tot(e => e.itc_total || 0))}</strong><br><span class="text-dim-sm">ITC shown</span></div>` +
      `<div><strong>${inr(tot(e => e.state === 'eligible_to_claim' || e.state === 'claimed' ? (e.itc_total || 0) : 0))}</strong><br><span class="text-dim-sm">Eligible / claimed</span></div>` +
      `<div><strong>${inr(tot(e => /missing_in_2b|ims_pending|ims_rejected/.test(e.state) ? (e.itc_total || 0) : 0))}</strong><br><span class="text-dim-sm">At risk (2B/IMS)</span></div>`;
    document.getElementById('gstRegBody').innerHTML = rows.map(e => `
      <tr class="tb-row-btn" data-gst-entry="${escapeHtml(e.id)}" tabindex="0" aria-label="Detail for ${escapeHtml(e.supplier)} invoice ${escapeHtml(e.invoice_no)}">
        <td><strong>${escapeHtml(e.supplier)}</strong><br><span class="tb-mono">${escapeHtml(e.supplier_gstin || '—')}</span></td>
        <td class="tb-mono">${escapeHtml(e.invoice_no)}</td>
        <td>${fmtDate(e.invoice_date)}</td>
        <td class="tb-num">${inr(e.taxable_value)}</td>
        <td class="tb-num"><strong>${inr(e.itc_total)}</strong></td>
        <td>${e.in_gstr2b ? pill('In 2B', 'ok') : pill('Not in 2B', 'danger')}</td>
        <td>${statusPill((e.ims || {}).action || e.ims_action || 'unknown')}</td>
        <td>${gstStatePill(e.state)}</td>
        <td><button type="button" class="btn-secondary tb-btn-sm" data-gst-entry-btn="${escapeHtml(e.id)}">Detail</button></td>
      </tr>`).join('') || '<tr><td colspan="9" class="text-center p-5">No entries match this search/filter.</td></tr>';
    document.querySelectorAll('[data-gst-entry-btn]').forEach(b =>
      b.addEventListener('click', () => renderGstEntryDetail(b.dataset.gstEntryBtn)));
    document.querySelectorAll('[data-gst-entry]').forEach(r =>
      r.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') renderGstEntryDetail(r.dataset.gstEntry); }));
    if (gstState.selectedEntry) renderGstEntryDetail(gstState.selectedEntry, true);
  }

  function decisionFormHtml(entryId) {
    return `<form class="tb-decision" data-decision-form="${escapeHtml(entryId)}">
      <label class="tb-field"><span>IMS decision</span>
        <select name="decision" aria-label="IMS decision">
          <option value="accept">Accept</option><option value="reject">Reject (note required)</option>
          <option value="pending">Keep pending</option><option value="needs_info">Needs info</option>
        </select></label>
      <label class="tb-field"><span>Note</span>
        <textarea name="note" rows="2" placeholder="Why? Required for reject" aria-label="Decision note"></textarea></label>
      <label class="tb-approve"><input type="checkbox" name="portal"> Portal action already done by me</label>
      <button type="submit" class="btn-primary-commit tb-btn-sm">Record decision</button>
      <span class="tb-field-error" data-decision-error role="alert"></span>
      <span class="text-dim-sm">Recording a decision does not act on the portal. Do the IMS action there, then recompute GSTR-2B.</span>
    </form>`;
  }

  function renderGstEntryDetail(entryId, keep) {
    const ws = gstState.ws; if (!ws) return;
    const e = (ws.entries || []).find(x => x.id === entryId);
    const box = document.getElementById('gstRegDetail');
    if (!e || !box) return;
    gstState.selectedEntry = entryId;
    const r37 = e.rule37 || {}; const r37a = e.rule37a || {};
    box.innerHTML = `<div class="tb-detail-card">
      <h3>${escapeHtml(e.supplier)} · <span class="tb-mono">${escapeHtml(e.invoice_no)}</span> · ${inr(e.itc_total)} ITC</h3>
      <p>${gstStatePill(e.state)} ${statusPill('IMS ' + ((e.ims || {}).action || 'unknown'))}
      ${e.decision ? pill('Decision: ' + e.decision.decision, 'info') : ''}</p>
      <p class="mt-2"><strong>Next action:</strong> ${escapeHtml(e.next_action || '—')}</p>
      <p class="text-dim-sm">Invoice ${fmtDate(e.invoice_date)} · taxable ${inr(e.taxable_value)} · IGST ${inr((e.heads || {}).igst)} · CGST ${inr((e.heads || {}).cgst)} · SGST ${inr((e.heads || {}).sgst)}
      · in books ${e.in_books ? 'yes' : 'no'} · in GSTR-2B ${e.in_gstr2b ? 'yes' : 'no'}
      ${(e.flags || []).length ? ' · flags: ' + escapeHtml(e.flags.join(', ')) : ''}
      ${e.provenance ? ` · source ${escapeHtml(e.provenance.file || '')} row ${escapeHtml(String(e.provenance.row ?? ''))}` : ''}</p>
      <p class="text-dim-sm">Rule 37: 180-day deadline ${fmtDate(r37.deadline_180)} · unpaid now ${inr(r37.unpaid_now)} · reversal ${inr(r37.reversal_amount)} · re-claimable ${inr(r37.reclaim_eligible_now)}
      · Rule 37A: reversal ${inr(r37a.reversal_amount)} · re-claimable ${inr(r37a.reclaim_eligible_now)}
      · Sec 16(4) deadline ${fmtDate((e.sec16_4 || {}).deadline)}</p>
      ${e.decision ? `<p class="text-dim-sm">Recorded decision: ${escapeHtml(e.decision.decision)}${e.decision.note ? ' — ' + escapeHtml(e.decision.note) : ''} (portal action ${e.decision.portal_action_done ? 'marked done' : 'not yet marked done'})</p>` : ''}
      ${decisionFormHtml(e.id)}
    </div>`;
    wireDecisionForms(box);
    if (!keep) box.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' });
  }

  function wireDecisionForms(root) {
    (root || document).querySelectorAll('[data-decision-form]').forEach(form => {
      if (form.dataset.wired) return; form.dataset.wired = '1';
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const ws = gstState.ws; if (!ws) return;
        const decision = form.querySelector('[name="decision"]').value;
        const note = form.querySelector('[name="note"]').value.trim();
        const errEl = form.querySelector('[data-decision-error]');
        if (decision === 'reject' && !note) {
          errEl.textContent = 'A reject decision needs a note — record why ITC is being removed.';
          form.querySelector('[name="note"]').focus();
          return;
        }
        errEl.textContent = '';
        try {
          const json = await p2Post('/api/phase3/decision/record', { decision: {
            entry_id: form.dataset.decisionForm, client: ws.client, period: ws.period,
            decision, note, decided_by: (state.user && state.user.name) || 'CA',
            portal_action_done: form.querySelector('[name="portal"]').checked,
          }});
          gstState.ws = (json.workspaces || []).find(w => w.client === ws.client && w.period === ws.period) || gstState.ws;
          renderGstClose();
          showToast(`Decision recorded (${decision}). Now do the IMS action on the portal, then recompute GSTR-2B.`, 'success');
        } catch (err) { errEl.textContent = err.message; showToast(err.message, 'error'); }
      });
    });
  }

  function ruleTable(title, explain, rows, cols) {
    return `<div class="tb-card"><h2>${escapeHtml(title)}</h2><p class="text-dim-sm mb-2.5">${escapeHtml(explain)}</p>
      ${rows.length ? `<div class="results-table-wrap tb-table-wrap"><table class="results-table tb-table">
        <thead><tr>${cols.map(c => `<th scope="col"${c.num ? ' class="tb-num"' : ''}>${escapeHtml(c.label)}</th>`).join('')}</tr></thead>
        <tbody>${rows.map(r => `<tr>${cols.map(c => `<td${c.num ? ' class="tb-num"' : ''}>${c.fn(r)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
        : '<p>Nothing due here for this client-period.</p>'}</div>`;
  }

  function renderGstRule37() {
    const ws = gstState.ws; if (!ws) return;
    const entries = ws.entries || [];
    const base = [
      { label: 'Supplier', fn: e => `<strong>${escapeHtml(e.supplier)}</strong>` },
      { label: 'Invoice', fn: e => `<span class="tb-mono">${escapeHtml(e.invoice_no)}</span>` },
      { label: 'Invoice date', fn: e => fmtDate(e.invoice_date) },
      { label: 'ITC', num: true, fn: e => inr(e.itc_total) },
    ];
    const r37 = entries.filter(e => (e.rule37 || {}).reversal_due || (e.rule37 || {}).reclaim_eligible_now > 0 || e.state === 'claimed_payment_watch');
    const r37a = entries.filter(e => (e.rule37a || {}).reversal_due || (e.rule37a || {}).reclaim_eligible_now > 0);
    document.getElementById('gstPanelRule37').innerHTML =
      ruleTable('Rule 37 — supplier not paid within 180 days',
        'If the supplier is not paid within 180 days of the invoice, reverse the proportionate ITC (with interest); re-claim it when paid.',
        r37, [...base,
          { label: '180-day deadline', fn: e => fmtDate((e.rule37 || {}).deadline_180) },
          { label: 'Unpaid now', num: true, fn: e => inr((e.rule37 || {}).unpaid_now) },
          { label: 'Reverse', num: true, fn: e => `<strong>${inr((e.rule37 || {}).reversal_amount)}</strong>` },
          { label: 'Re-claimable', num: true, fn: e => inr((e.rule37 || {}).reclaim_eligible_now) },
          { label: 'State', fn: e => gstStatePill(e.state) }]) +
      ruleTable('Rule 37A — supplier has not furnished GSTR-3B',
        'If the supplier does not furnish GSTR-3B for the period they reported the invoice in, reverse the ITC by the November deadline; re-claim when they file.',
        r37a, [...base,
          { label: 'Reverse by', fn: e => fmtDate((e.rule37a || {}).reversal_furnish_by) },
          { label: 'Reverse', num: true, fn: e => `<strong>${inr((e.rule37a || {}).reversal_amount)}</strong>` },
          { label: 'Re-claimable', num: true, fn: e => inr((e.rule37a || {}).reclaim_eligible_now) },
          { label: 'State', fn: e => gstStatePill(e.state) }]);
  }

  function renderGstIms() {
    const ws = gstState.ws; if (!ws) return;
    const ims = ws.ims_ageing || {};
    const buckets = ims.by_ageing_bucket || {};
    const pending = ims.pending_items || [];
    document.getElementById('gstPanelIms').innerHTML = `
      <div class="tb-kpi-row">${Object.entries(buckets).map(([k, v]) =>
        `<div><strong>${v.items} · ${inr(v.itc_value)}</strong><br><span class="text-dim-sm">${escapeHtml(k)} days${v.pending_items ? ` · ${v.pending_items} pending` : ''}</span></div>`).join('')}</div>
      <div class="tb-card">
        <h2>IMS by action</h2>
        <ul class="tb-check-rows">${Object.entries(ims.by_action || {}).map(([k, v]) =>
          `<li>${statusPill(k)}<span class="tb-check-main">${v.items} item(s) · ${inr(v.itc_value)} ITC</span></li>`).join('') || '<li>No IMS records.</li>'}</ul>
        <p class="text-dim-sm mt-2">${escapeHtml(ims.note || 'No action in IMS means deemed accepted when draft GSTR-2B generates; pending/rejected stay out.')}</p>
      </div>
      <div class="tb-card"><h2>Pending IMS decisions (${pending.length})</h2>
      ${pending.length ? pending.map(p => `
        <div class="tb-detail-card">
          <strong>${escapeHtml(p.supplier)}</strong> · <span class="tb-mono">${escapeHtml(p.invoice_no)}</span> · ${inr(p.itc_total)} ITC
          · ${p.age_days ?? '—'} days old (${escapeHtml(p.ageing_bucket || '')})
          <p class="text-dim-sm">${escapeHtml(p.action_needed || 'Decide accept/reject in IMS; recompute GSTR-2B before filing.')}</p>
          ${decisionFormHtml(p.entry_id)}
        </div>`).join('') : '<p>No pending IMS items. Accept/reject decisions can also be recorded from the ITC Register.</p>'}
      </div>`;
    wireDecisionForms(document.getElementById('gstPanelIms'));
  }

  function renderGstChases() {
    const ws = gstState.ws; if (!ws) return;
    const chases = ws.supplier_chases || [];
    document.getElementById('gstPanelChases').innerHTML = chases.length ? chases.map((c, i) => `
      <div class="tb-card tb-chase">
        <div class="tb-card-head"><h2>${escapeHtml(c.supplier)} · ${inr(c.itc_at_stake)} at stake</h2>
        ${c.contact ? pill('Contact matched', 'ok') : pill('Unmatched contact', 'warn')}</div>
        <p class="text-dim-sm">Invoices: ${escapeHtml(c.invoice_refs || '')} · ${escapeHtml((c.kinds || []).join(', ').replace(/_/g, ' '))}
        ${c.contact ? ` · ${escapeHtml(c.contact.name || '')} ${escapeHtml(c.contact.email || '')}` : ' · add this supplier in Contacts to chase by email/WhatsApp'}</p>
        <textarea readonly aria-label="Supplier chase draft for ${escapeHtml(c.supplier)}" id="gstChase${i}">${escapeHtml(c.draft || '')}</textarea>
        <div class="tb-approve">
          <label><input type="checkbox" data-chase-approve="${i}"> I reviewed this draft</label>
          <button type="button" class="btn-secondary tb-btn-sm" data-chase-copy="${i}" disabled>Copy draft</button>
          <span class="text-dim-sm">Human approval required — TallyBridge sends nothing.</span>
        </div>
      </div>`).join('')
      : '<div class="tb-card"><p>No supplier chases needed for this client-period.</p></div>';
    document.querySelectorAll('[data-chase-approve]').forEach(cb => cb.addEventListener('change', () => {
      document.querySelector(`[data-chase-copy="${cb.dataset.chaseApprove}"]`).disabled = !cb.checked;
    }));
    document.querySelectorAll('[data-chase-copy]').forEach(btn => btn.addEventListener('click', () =>
      copyText(document.getElementById('gstChase' + btn.dataset.chaseCopy).value, 'Chase draft copied')));
  }

  async function gstLoadDemo() {
    try {
      const json = await p2Post('/api/phase3/demo', {});
      gstState.loaded = true;
      const list = await p2Post('/api/phase3/workspaces', {});
      gstState.list = list.workspaces || [];
      gstState.ws = (json.workspaces || []).find(w => /Sharma/.test(w.client) && w.period === '2026-11') || (json.workspaces || [])[0] || null;
      gstState.selectedEntry = null;
      const st = document.getElementById('gstRegState'); if (st) st.innerHTML = '';
      renderGstClose();
      showToast('Sample GST close loaded (invented names/GSTINs/amounts)', 'success');
    } catch (err) { showToast(err.message, 'error'); }
  }

  // ==========================================================================
  // PHASE 4 UI: Income Tax / TDS desk
  // ==========================================================================
  const itState = { list: [], ws: null, tab: 'overview', selectedRecv: null, selectedAis: null };
  const IT_STATE_LABELS = {
    matched: ['Matched', 'ok'], matched_with_flags: ['Matched · check flags', 'warn'],
    short_credit: ['Short credit', 'danger'], missing_credit: ['Missing credit', 'danger'],
    excess_credit: ['Excess credit', 'warn'],
    correction_requested: ['Correction requested', 'warn'],
    correction_acknowledged: ['Correction acknowledged', 'warn'],
    correction_filed_by_deductor: ['Correction filed by deductor', 'info'],
    correction_processed: ['Correction processed', 'info'],
    correction_rejected: ['Correction rejected', 'danger'],
    corrected_reflected: ['Corrected · reflected', 'ok'], closed: ['Closed', 'ok'],
    overdue: ['Overdue', 'danger'], due_soon: ['Due soon', 'warn'],
    pending_deposit: ['Pending deposit', 'info'], deposited: ['Deposited', 'ok'],
    filed: ['Filed', 'ok'], not_due: ['Not due yet', 'info'], no_rows: ['No rows', 'info'],
    issued: ['Issued', 'ok'], pending: ['Pending', 'warn'],
    paid: ['Paid', 'ok'], upcoming: ['Upcoming', 'info'],
  };
  function itPill(st) {
    const [label, kind] = IT_STATE_LABELS[st] || [String(st || '—').replace(/_/g, ' '), 'info'];
    return pill(label, kind);
  }
  const titleCase = (v) => String(v || '—').replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());

  async function loadIncomeTax() {
    try {
      const list = await p2Post('/api/phase4/workspaces', {});
      itState.list = list.workspaces || [];
      if (!itState.list.length) { itState.ws = null; renderIncomeTax(); return; }
      const cur = itState.ws;
      const pick = (cur && itState.list.find(w => w.client === cur.client && w.fy === cur.fy))
        || itState.list.find(w => /Sharma/.test(w.client) && w.fy === '2026-27')
        || itState.list[0];
      await fetchItWorkspace(pick.client, pick.fy);
    } catch (err) {
      showToast(`Couldn't load Income Tax / TDS: ${err.message}`, 'error');
      itState.ws = null; renderIncomeTax();
    }
  }

  async function fetchItWorkspace(client, fy) {
    const json = await p2Post('/api/phase4/workspace', { client, fy });
    itState.ws = (json.workspaces || []).find(w => w.client === client && w.fy === fy)
      || (json.workspaces || [])[0] || null;
    renderIncomeTax();
  }

  function renderItSelectors() {
    const clientSel = document.getElementById('itClientSelect');
    const fySel = document.getElementById('itFySelect');
    if (!clientSel || !fySel) return;
    const clients = [...new Set(itState.list.map(w => w.client))];
    const curClient = itState.ws ? itState.ws.client : clients[0];
    clientSel.innerHTML = clients.length
      ? clients.map(c => `<option value="${escapeHtml(c)}"${c === curClient ? ' selected' : ''}>${escapeHtml(c)}</option>`).join('')
      : '<option value="">No client yet</option>';
    const fys = itState.list.filter(w => w.client === curClient).map(w => w.fy).sort().reverse();
    const curFy = itState.ws ? itState.ws.fy : fys[0];
    fySel.innerHTML = fys.length
      ? fys.map(f => `<option value="${escapeHtml(f)}"${f === curFy ? ' selected' : ''}>FY ${escapeHtml(f)}</option>`).join('')
      : '<option value="">—</option>';
    const meta = document.getElementById('itWsMeta');
    if (meta) meta.textContent = itState.ws
      ? `${itState.ws.regime.act} · AY ${itState.ws.assessment_year} · as of ${fmtDate(itState.ws.as_of)}`
      : '';
  }

  function renderIncomeTax() {
    renderItSelectors();
    const empty = document.getElementById('itEmpty');
    const body = document.getElementById('itBody');
    if (!empty || !body) return;
    if (!itState.ws) { empty.classList.remove('hidden'); body.classList.add('hidden'); return; }
    empty.classList.add('hidden'); body.classList.remove('hidden');
    document.querySelectorAll('[data-it-tab]').forEach(t => {
      const on = t.dataset.itTab === itState.tab;
      t.classList.toggle('active', on); t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    [['Overview', 'overview'], ['Receivables', 'receivables'], ['Ais', 'ais'],
     ['Payable', 'payable'], ['Advance', 'advance']].forEach(([name, tab]) => {
      const elx = document.getElementById('itPanel' + name);
      if (elx) elx.classList.toggle('hidden', tab !== itState.tab);
    });
    renderItOverview(); renderItReceivables(); renderItAis(); renderItPayable(); renderItAdvance();
  }

  function renderItOverview() {
    const ws = itState.ws; if (!ws) return;
    const cl = ws.checklist || {}; const s = ws.summary || {};
    const score = cl.readiness_score ?? 0;
    document.getElementById('itPanelOverview').innerHTML = `
      <div class="tb-card">
        <div class="tb-readiness">
          <div><div class="tb-score">${escapeHtml(score)}%</div>
          <div class="text-dim-sm">readiness · ${escapeHtml(ws.client)} · FY ${escapeHtml(ws.fy)} (AY ${escapeHtml(ws.assessment_year)})</div></div>
          <div class="tb-progress" role="progressbar" aria-valuenow="${escapeHtml(score)}" aria-valuemin="0" aria-valuemax="100" aria-label="Income tax readiness">${chartBar(score)}</div>
          ${statusPill(cl.status || '')}
        </div>
        <p class="text-dim-sm">${escapeHtml(ws.regime.act)} · ${escapeHtml(ws.regime.note)}</p>
        <div class="tb-kpi-row">
          <div><strong>${inr(s.receivable_at_stake)}</strong><br><span class="text-dim-sm">TDS credit at stake (${s.receivable_open || 0} open)</span></div>
          <div><strong>${inr(s.payable_shortfall)}</strong><br><span class="text-dim-sm">TDS payable shortfall (${s.payable_overdue || 0} overdue)</span></div>
          <div><strong>${s.ais_open || 0}</strong><br><span class="text-dim-sm">AIS variances open (${inr(s.ais_variance_abs)})</span></div>
          <div><strong>${s.advance_next_due ? inr(s.advance_next_due.shortfall) : '—'}</strong><br><span class="text-dim-sm">${s.advance_next_due ? 'Advance tax by ' + fmtDate(s.advance_next_due.due_date) : 'No advance-tax instalment due'}</span></div>
        </div>
        ${(cl.blockers || []).length ? `<h3>Blockers</h3><ul class="tb-check-rows">${cl.blockers.map(b => `<li>${pill('Blocker', 'danger')}<span class="tb-check-main">${escapeHtml(b)}</span></li>`).join('')}</ul>` : '<p>No blockers recorded.</p>'}
        ${(cl.warnings || []).length ? `<h3 class="mt-3">Warnings</h3><ul class="tb-check-rows">${cl.warnings.map(w => `<li>${pill('Warning', 'warn')}<span class="tb-check-main">${escapeHtml(w)}</span></li>`).join('')}</ul>` : ''}
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>FY checklist</h2>
        <button type="button" class="btn-secondary tb-btn-sm" id="btnItSignoff">${cl.signoff_by ? 'Signed off by ' + escapeHtml(cl.signoff_by) : 'Record human sign-off'}</button></div>
        <ul class="tb-check-rows">${(cl.items || []).map(i => `
          <li>${pill(i.done ? 'Done' : (i.blocking ? 'Blocker' : 'Pending'), i.done ? 'ok' : (i.blocking ? 'danger' : 'warn'))}<span class="tb-check-main">${escapeHtml(i.label)}</span></li>`).join('')}
        </ul>
        <p class="text-dim-sm">${escapeHtml(ws.disclaimer)}</p>
      </div>`;
    const so = document.getElementById('btnItSignoff');
    if (so && !cl.signoff_by) so.addEventListener('click', async () => {
      const by = window.prompt('Sign-off name (record only — filing stays human):', '');
      if (!by) return;
      try {
        const json = await p2Post('/api/phase4/action', { action: { kind: 'checklist', client: ws.client, fy: ws.fy, signoff_by: by } });
        itState.ws = (json.workspaces || [])[0] || ws;
        renderIncomeTax(); showToast('Sign-off recorded', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
  }

  function renderItReceivables() {
    const ws = itState.ws; if (!ws) return;
    const rows = ws.receivables || [];
    const stateSel = document.getElementById('itRecvState');
    if (stateSel && !stateSel.options.length) {
      const states = [...new Set(rows.map(r => r.lifecycle))];
      stateSel.innerHTML = '<option value="">All states</option>' +
        states.map(st => `<option value="${escapeHtml(st)}">${escapeHtml((IT_STATE_LABELS[st] || [titleCase(st)])[0])}</option>`).join('');
    }
    const q = ((document.getElementById('itRecvSearch') || {}).value || '').toLowerCase();
    const st = stateSel ? stateSel.value : '';
    const shown = rows.filter(r =>
      (!st || r.lifecycle === st) &&
      (!q || `${r.deductor} ${r.deductor_tan || ''}`.toLowerCase().includes(q)));
    const count = document.getElementById('itRecvCount');
    if (count) count.textContent = `${shown.length} of ${rows.length} · ${inr(shown.reduce((a, r) => a + (r.amount_at_stake || 0), 0))} at stake`;
    document.getElementById('itRecvBody').innerHTML = shown.map(r => `
      <tr>
        <td><strong>${escapeHtml(r.deductor || '—')}</strong><br><span class="text-dim-sm">${escapeHtml(r.deductor_tan || 'No TAN')} · ${escapeHtml(r.section || '')}${r.flags.length ? ' · ' + escapeHtml(r.flags.map(titleCase).join(', ')) : ''}</span></td>
        <td>${escapeHtml(r.quarter || '—')}</td>
        <td class="tb-num">${inr(r.books_tds)}</td>
        <td class="tb-num">${r.credit_26as === null ? '—' : inr(r.credit_26as)}</td>
        <td class="tb-num">${r.credit_ais === null ? '—' : inr(r.credit_ais)}</td>
        <td class="tb-num"><strong>${inr(r.amount_at_stake)}</strong></td>
        <td>${itPill(r.lifecycle)}<br><span class="text-dim-sm">${r.age_days === null ? '' : r.age_days + 'd · ' + escapeHtml(r.age_bucket)}</span></td>
        <td>${escapeHtml(titleCase(r.correction.status))}${r.correction.follow_up_overdue ? '<br>' + pill('Follow-up overdue', 'danger') : ''}</td>
        <td><button type="button" class="btn-secondary tb-btn-sm" data-it-recv="${escapeHtml(r.id)}" aria-label="Detail for ${escapeHtml(r.deductor || 'deductor')}">Detail</button></td>
      </tr>`).join('')
      || '<tr><td colspan="9" class="text-center p-5">No TDS receivable rows match.</td></tr>';
    document.querySelectorAll('[data-it-recv]').forEach(btn => btn.addEventListener('click', () => {
      itState.selectedRecv = rows.find(r => r.id === btn.dataset.itRecv) || null;
      renderItRecvDetail();
    }));
    renderItRecvDetail();
  }

  function renderItRecvDetail() {
    const box = document.getElementById('itRecvDetail');
    const r = itState.selectedRecv;
    if (!box) return;
    if (!r) { box.innerHTML = '<p class="text-dim-sm">Select Detail on a row for evidence, the correction tracker and a chase draft.</p>'; return; }
    const ev = r.evidence || {};
    const corr = r.correction || {};
    box.innerHTML = `
      <div class="tb-card" id="itRecvDetailCard">
        <div class="tb-card-head"><h2>${escapeHtml(r.deductor || 'Deductor')} — ${escapeHtml(r.quarter || '')} FY ${escapeHtml(r.fy)}</h2>${itPill(r.lifecycle)}</div>
        <p>Books ${inr(r.books_tds)} · Form 26AS ${r.credit_26as === null ? '—' : inr(r.credit_26as)} · AIS ${r.credit_ais === null ? '—' : inr(r.credit_ais)} · Form 16A ${r.form16a_tds === null ? '—' : inr(r.form16a_tds)} · variance ${inr(r.variance)} · contact: ${escapeHtml(r.contact_match.contact || titleCase(r.contact_match.status))}${(r.contact_match.candidates || []).length ? ' (fuzzy: ' + escapeHtml(r.contact_match.candidates.join(', ')) + ' — confirm, never auto-matched)' : ''}</p>
        <h3>Evidence checklist</h3>
        <ul class="tb-check-rows">${Object.entries(ev).map(([k, v]) => `<li>${pill(v ? 'Have' : 'Missing', v ? 'ok' : 'warn')}<span class="tb-check-main">${escapeHtml(titleCase(k))}</span></li>`).join('')}</ul>
        <h3 class="mt-3">Deductor correction tracker</h3>
        <p class="text-dim-sm">Type: ${escapeHtml(titleCase(corr.type || '—'))} · requested ${fmtDate(corr.request_date)} · response: ${escapeHtml(corr.response || '—')} · acknowledgement: ${escapeHtml(corr.acknowledgement || '—')} · follow-up ${fmtDate(corr.follow_up_due)}${corr.closure_proof ? ' · closure proof: ' + escapeHtml(corr.closure_proof) : ''}</p>
        <div class="tb-toolbar">
          <label class="tb-field"><span>Correction status (manual)</span>
            <select id="itCorrStatus" aria-label="Correction status">
              ${['not_requested', 'requested', 'acknowledged', 'filed_by_deductor', 'processed', 'reflected', 'rejected', 'closed'].map(st => `<option value="${st}"${st === corr.status ? ' selected' : ''}>${escapeHtml(titleCase(st))}</option>`).join('')}
            </select></label>
          <label class="tb-field"><span>Follow-up due</span><input type="date" id="itCorrFollow" value="${escapeHtml(corr.follow_up_due || '')}" aria-label="Follow-up due date"></label>
          <label class="tb-field"><span>Closure proof (needed to close)</span><input type="text" id="itCorrProof" value="${escapeHtml(corr.closure_proof || '')}" placeholder="Updated 26AS reference" aria-label="Closure proof"></label>
          <button type="button" class="btn-secondary" id="btnItCorrSave">Save correction status</button>
        </div>
        ${r.chase_draft ? `<h3 class="mt-3">Chase draft (human sends)</h3>
        <textarea class="tb-draft" id="itChaseDraft" rows="9" aria-label="Chase draft">${escapeHtml(r.chase_draft)}</textarea>
        <div class="tb-toolbar"><label><input type="checkbox" id="itChaseApprove"> I reviewed this draft</label>
        <button type="button" class="btn-secondary tb-btn-sm" id="btnItChaseCopy" disabled>Copy draft</button>
        <span class="text-dim-sm">Linked to Contacts/Stuck-Money shape; TallyBridge sends nothing.</span></div>` : '<p class="text-dim-sm">No chase needed for this row.</p>'}
      </div>`;
    const save = document.getElementById('btnItCorrSave');
    if (save) save.addEventListener('click', async () => {
      try {
        const json = await p2Post('/api/phase4/action', { action: {
          kind: 'correction', client: itState.ws.client, fy: itState.ws.fy, id: r.id,
          status: document.getElementById('itCorrStatus').value,
          follow_up_due: document.getElementById('itCorrFollow').value || null,
          closure_proof: document.getElementById('itCorrProof').value || null } });
        itState.ws = (json.workspaces || [])[0] || itState.ws;
        itState.selectedRecv = (itState.ws.receivables || []).find(x => x.id === r.id) || null;
        renderIncomeTax(); showToast('Correction status saved (manual tracker — TRACES action stays human)', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    const approve = document.getElementById('itChaseApprove');
    if (approve) approve.addEventListener('change', () => {
      document.getElementById('btnItChaseCopy').disabled = !approve.checked;
    });
    const copy = document.getElementById('btnItChaseCopy');
    if (copy) copy.addEventListener('click', () =>
      copyText(document.getElementById('itChaseDraft').value, 'Chase draft copied'));
  }

  function renderItAis() {
    const ws = itState.ws; if (!ws) return;
    const rows = ws.ais_items || [];
    const catSel = document.getElementById('itAisCategory');
    if (catSel && !catSel.options.length) {
      const cats = [...new Set(rows.map(a => a.category))];
      catSel.innerHTML = '<option value="">All categories</option>' +
        cats.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(titleCase(c))}</option>`).join('');
    }
    const q = ((document.getElementById('itAisSearch') || {}).value || '').toLowerCase();
    const cat = catSel ? catSel.value : '';
    const shown = rows.filter(a =>
      (!cat || a.category === cat) &&
      (!q || `${a.description || ''} ${a.source || ''} ${a.info_code || ''}`.toLowerCase().includes(q)));
    const count = document.getElementById('itAisCount');
    if (count) count.textContent = `${shown.length} of ${rows.length} AIS items`;
    document.getElementById('itAisBody').innerHTML = shown.map(a => `
      <tr>
        <td><strong>${escapeHtml(a.description || a.info_code || '—')}</strong><br><span class="text-dim-sm">${escapeHtml(a.info_code || '')}</span></td>
        <td>${escapeHtml(a.source || '—')}</td>
        <td class="tb-num">${inr(a.ais_amount)}</td>
        <td class="tb-num">${a.books_amount === null ? '—' : inr(a.books_amount)}</td>
        <td class="tb-num"><strong>${a.variance === null ? '—' : inr(a.variance)}</strong></td>
        <td>${pill(titleCase(a.category), a.category === 'correct' ? 'ok' : 'warn')}</td>
        <td>${escapeHtml(titleCase(a.feedback.status))}</td>
        <td><button type="button" class="btn-secondary tb-btn-sm" data-it-ais="${escapeHtml(a.id)}" aria-label="Feedback detail">Detail</button></td>
      </tr>`).join('')
      || '<tr><td colspan="8" class="text-center p-5">No AIS items match.</td></tr>';
    document.querySelectorAll('[data-it-ais]').forEach(btn => btn.addEventListener('click', () => {
      itState.selectedAis = rows.find(a => a.id === btn.dataset.itAis) || null;
      renderItAisDetail();
    }));
    renderItAisDetail();
  }

  function renderItAisDetail() {
    const box = document.getElementById('itAisDetail');
    const a = itState.selectedAis;
    if (!box) return;
    if (!a) { box.innerHTML = '<p class="text-dim-sm">Select Detail for the feedback draft and evidence pack. AIS is the comprehensive statement; TIS is its category summary; Form 26AS now shows TDS/TCS only.</p>'; return; }
    box.innerHTML = `
      <div class="tb-card">
        <div class="tb-card-head"><h2>${escapeHtml(a.description || 'AIS item')}</h2>${pill(titleCase(a.category), a.category === 'correct' ? 'ok' : 'warn')}</div>
        <p>AIS ${inr(a.ais_amount)} · books ${a.books_amount === null ? '—' : inr(a.books_amount)} · portal option to confirm: <strong>${escapeHtml(a.portal_option)}</strong></p>
        <p class="text-dim-sm">Evidence: ${escapeHtml(a.evidence || 'ledger extract / bank statement / return computation')} · feedback status: ${escapeHtml(titleCase(a.feedback.status))}${a.feedback.reference ? ' · ref ' + escapeHtml(a.feedback.reference) : ''}</p>
        <div class="tb-toolbar">
          <label class="tb-field"><span>Feedback status (manual)</span>
            <select id="itAisStatus" aria-label="AIS feedback status">
              ${['not_started', 'draft', 'submitted_by_human', 'pending_source', 'accepted', 'rejected'].map(st => `<option value="${st}"${st === a.feedback.status ? ' selected' : ''}>${escapeHtml(titleCase(st))}</option>`).join('')}
            </select></label>
          <button type="button" class="btn-secondary" id="btnItAisSave">Save feedback status</button>
          <span class="text-dim-sm">Taxpayer submits on the e-filing portal — never here.</span>
        </div>
        ${a.feedback_draft ? `<textarea class="tb-draft" id="itAisDraft" rows="7" aria-label="AIS feedback draft">${escapeHtml(a.feedback_draft)}</textarea>
        <div class="tb-toolbar"><label><input type="checkbox" id="itAisApprove"> I reviewed this draft</label>
        <button type="button" class="btn-secondary tb-btn-sm" id="btnItAisCopy" disabled>Copy draft</button></div>` : '<p class="text-dim-sm">Agrees to books — no feedback draft needed.</p>'}
      </div>`;
    const save = document.getElementById('btnItAisSave');
    if (save) save.addEventListener('click', async () => {
      try {
        const json = await p2Post('/api/phase4/action', { action: {
          kind: 'ais_feedback', client: itState.ws.client, fy: itState.ws.fy, id: a.id,
          status: document.getElementById('itAisStatus').value } });
        itState.ws = (json.workspaces || [])[0] || itState.ws;
        itState.selectedAis = (itState.ws.ais_items || []).find(x => x.id === a.id) || null;
        renderIncomeTax(); showToast('AIS feedback status saved', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    const approve = document.getElementById('itAisApprove');
    if (approve) approve.addEventListener('change', () => {
      document.getElementById('btnItAisCopy').disabled = !approve.checked;
    });
    const copy = document.getElementById('btnItAisCopy');
    if (copy) copy.addEventListener('click', () =>
      copyText(document.getElementById('itAisDraft').value, 'AIS feedback draft copied'));
  }

  function renderItPayable() {
    const ws = itState.ws; if (!ws) return;
    const s = ws.summary || {};
    document.getElementById('itPanelPayable').innerHTML = `
      <div class="tb-kpi-row">
        <div><strong>${inr(s.payable_shortfall)}</strong><br><span class="text-dim-sm">Deposit shortfall</span></div>
        <div><strong>${s.payable_overdue || 0}</strong><br><span class="text-dim-sm">Overdue deposits</span></div>
        <div><strong>${inr(s.interest_estimate_total)}</strong><br><span class="text-dim-sm">Interest estimate (screening)</span></div>
        <div><strong>${inr(s.late_fee_estimate_total)}</strong><br><span class="text-dim-sm">Late-fee estimate (screening)</span></div>
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Deduction register &amp; challan mapping</h2></div>
        <p class="text-dim-sm">Deposit due 7th of following month (March: 30 Apr non-government; challan-cum-statement cases 30 days from month-end). Interest screening: 1%/month non-deduction, 1.5%/month non-deposit, part month counts (Sec 201(1A) / new-Act 398). Verify on TRACES.</p>
        <div class="results-table-wrap tb-table-wrap"><table class="results-table tb-table">
          <caption class="tb-sr">TDS payable ageing by deductee</caption>
          <thead><tr><th scope="col">Deductee</th><th scope="col">Section</th><th scope="col" class="tb-num">TDS</th><th scope="col">Deducted</th><th scope="col">Deposit due</th><th scope="col" class="tb-num">Challan mapped</th><th scope="col" class="tb-num">Shortfall</th><th scope="col">State</th></tr></thead>
          <tbody>${(ws.payables || []).map(p => `
            <tr><td><strong>${escapeHtml(p.deductee || '—')}</strong><br><span class="text-dim-sm">${escapeHtml(p.deductee_pan || 'No PAN')}${p.flags.length ? ' · ' + escapeHtml(p.flags.map(titleCase).join(', ')) : ''}${p.lower_deduction_cert && p.lower_deduction_cert.number ? ' · LDC ' + escapeHtml(p.lower_deduction_cert.number) + ' to ' + fmtDate(p.lower_deduction_cert.valid_to) : ''}</span></td>
            <td>${escapeHtml(p.section || '—')}<br><span class="text-dim-sm">${escapeHtml(p.quarter || '')}</span></td>
            <td class="tb-num">${inr(p.tds_amount)}</td><td>${fmtDate(p.deduction_date)}</td>
            <td>${fmtDate(p.deposit_due_date)}${p.days_overdue ? '<br><span class="text-dim-sm">' + p.days_overdue + 'd overdue</span>' : ''}</td>
            <td class="tb-num">${inr(p.challan.amount_mapped)}<br><span class="text-dim-sm">${escapeHtml(p.challan.bsr || '')} ${escapeHtml(p.challan.serial || '')} ${fmtDate(p.challan.date)}</span></td>
            <td class="tb-num"><strong>${inr(p.deposit_shortfall)}</strong>${p.interest_estimate.total ? '<br><span class="text-dim-sm">interest est. ' + inr(p.interest_estimate.total) + '</span>' : ''}</td>
            <td>${itPill(p.state)}</td></tr>`).join('')
            || '<tr><td colspan="8" class="text-center p-5">No payable rows.</td></tr>'}
          </tbody></table></div>
      </div>
      <div class="tb-two-col">
        <div class="tb-card"><div class="tb-card-head"><h2>Quarterly statements</h2></div>
          <ul class="tb-check-rows">${(ws.statements || []).map(st => `
            <li>${itPill(st.status)}<span class="tb-check-main">${escapeHtml(st.form_label)} ${escapeHtml(st.quarter)} — due ${fmtDate(st.due_date)}<small>${st.filed_date ? 'Filed ' + fmtDate(st.filed_date) + ' · ' + escapeHtml(st.acknowledgement || '') : st.rows + ' rows'} · tax ${inr(st.tax_in_statement)} · PAN errors ${st.pan_errors}${st.late_fee_estimate.fee ? ' · late-fee est. ' + inr(st.late_fee_estimate.fee) + ' (' + st.late_fee_estimate.days_late + 'd × ₹200, capped)' : ''}</small></span></li>`).join('')}</ul>
          <p class="text-dim-sm">Due 31 Jul / 31 Oct / 31 Jan / 31 May. Late fee screening Sec 234E / new-Act 427.</p>
        </div>
        <div class="tb-card"><div class="tb-card-head"><h2>Certificates (Form 16/16A)</h2></div>
          <ul class="tb-check-rows">${(ws.certificates || []).map(c => `
            <li>${itPill(c.status)}<span class="tb-check-main">${escapeHtml(c.form_label)} ${escapeHtml(c.quarter)} — due ${fmtDate(c.due_date)}<small>${c.issued_date ? 'Issued ' + fmtDate(c.issued_date) : 'Not issued yet'}</small></span></li>`).join('') || '<li>No certificates tracked.</li>'}</ul>
          <p class="text-dim-sm">Form 16A/131 within 15 days of statement due date; Form 16/130 by 15 June after the FY.</p>
        </div>
      </div>`;
  }

  function renderItAdvance() {
    const ws = itState.ws; if (!ws) return;
    const adv = ws.advance_tax;
    if (!adv) {
      document.getElementById('itPanelAdvance').innerHTML =
        '<div class="tb-card"><p>No advance-tax inputs yet for this client-FY. Import an advance-tax CSV or add estimated liability + TDS/TCS credit by importing a file.</p></div>';
      return;
    }
    document.getElementById('itPanelAdvance').innerHTML = `
      <div class="tb-kpi-row">
        <div><strong>${inr(adv.estimated_liability)}</strong><br><span class="text-dim-sm">Estimated liability (input)</span></div>
        <div><strong>${inr(adv.tds_tcs_credit)}</strong><br><span class="text-dim-sm">TDS/TCS credit (input)</span></div>
        <div><strong>${inr(adv.net_payable)}</strong><br><span class="text-dim-sm">Net payable${adv.below_threshold ? ' · below ₹10,000 threshold' : ''}</span></div>
        <div><strong>${inr(adv.paid_total)}</strong><br><span class="text-dim-sm">Paid · balance ${inr(adv.balance)}</span></div>
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Instalment schedule ${adv.presumptive_single_instalment ? '(presumptive — single instalment by 15 Mar)' : '(15% / 45% / 75% / 100%)'}</h2></div>
        <div class="results-table-wrap tb-table-wrap"><table class="results-table tb-table">
          <caption class="tb-sr">Advance-tax instalments</caption>
          <thead><tr><th scope="col">Due</th><th scope="col" class="tb-num">Cumulative %</th><th scope="col" class="tb-num">Required</th><th scope="col" class="tb-num">Paid by due</th><th scope="col" class="tb-num">Shortfall</th><th scope="col">Status</th><th scope="col" class="tb-num">234C est.</th></tr></thead>
          <tbody>${adv.instalments.map(i => `
            <tr><td>${fmtDate(i.due_date)}</td><td class="tb-num">${i.cumulative_pct}%</td>
            <td class="tb-num">${inr(i.required_cumulative)}</td><td class="tb-num">${inr(i.paid_by_due)}</td>
            <td class="tb-num"><strong>${inr(i.shortfall)}</strong>${i.safe_harbour ? '<br><span class="text-dim-sm">safe harbour ' + i.safe_harbour.pct + '% ' + (i.safe_harbour.met ? 'met' : 'missed') + '</span>' : ''}</td>
            <td>${itPill(i.status)}</td><td class="tb-num">${i.interest_234c_estimate ? inr(i.interest_234c_estimate) : '—'}</td></tr>`).join('')}
          </tbody></table></div>
        <p class="text-dim-sm">Payments: ${(adv.payments || []).map(p => `${fmtDate(p.date)} ${inr(p.amount)}`).join(' · ') || 'none recorded'} ·
        234C screening total ${inr(adv.interest_234c_estimate)} · 234B ${adv.interest_234b_estimate.applicable ? inr(adv.interest_234b_estimate.interest) : 'not applicable on current inputs'} (new-Act 425/424 for tax year 2026-27).</p>
        <details class="tb-details"><summary>Assumptions — read before relying on estimates</summary>
          <ul>${adv.assumptions.map(a => `<li>${escapeHtml(a)}</li>`).join('')}</ul></details>
        <h3 class="mt-3">Client reminder draft (human sends)</h3>
        <textarea class="tb-draft" id="itAdvDraft" rows="6" aria-label="Advance tax reminder draft">${escapeHtml(adv.reminder_draft || '')}</textarea>
        <div class="tb-toolbar"><label><input type="checkbox" id="itAdvApprove"> I reviewed this draft</label>
        <button type="button" class="btn-secondary tb-btn-sm" id="btnItAdvCopy" disabled>Copy draft</button></div>
      </div>`;
    const approve = document.getElementById('itAdvApprove');
    if (approve) approve.addEventListener('change', () => {
      document.getElementById('btnItAdvCopy').disabled = !approve.checked;
    });
    const copy = document.getElementById('btnItAdvCopy');
    if (copy) copy.addEventListener('click', () =>
      copyText(document.getElementById('itAdvDraft').value, 'Reminder draft copied'));
  }

  async function itLoadDemo() {
    try {
      const json = await p2Post('/api/phase4/demo', {});
      const list = await p2Post('/api/phase4/workspaces', {});
      itState.list = list.workspaces || [];
      itState.ws = (json.workspaces || []).find(w => /Sharma/.test(w.client) && w.fy === '2026-27')
        || (json.workspaces || [])[0] || null;
      itState.selectedRecv = null; itState.selectedAis = null;
      ['itRecvState', 'itAisCategory'].forEach(id => {
        const n = document.getElementById(id); if (n) n.innerHTML = '';
      });
      renderIncomeTax();
      showToast('Sample income-tax desk loaded (invented names/PANs/TANs/amounts)', 'success');
    } catch (err) { showToast(err.message, 'error'); }
  }

  function initPhase4Ui() {
    const bind = (id, ev, fn) => { const n = document.getElementById(id); if (n) n.addEventListener(ev, fn); };
    bind('btnItDemo', 'click', itLoadDemo);
    bind('btnItDemo2', 'click', itLoadDemo);
    bind('btnItFromImports', 'click', async () => {
      if (!window.confirm('Build TDS receivable workspaces from TDS books / 26AS / AIS already imported, and store them?')) return;
      try {
        const json = await p2Post('/api/phase4/from-phase2', { fy: '2026-27', commit: true });
        if (!(json.workspaces || []).length) {
          showToast('Nothing to build yet — import TDS books / 26AS / AIS first (Imports).', 'error');
          return;
        }
        itState.ws = json.workspaces[0];
        await loadIncomeTax();
        showToast('Income-tax workspace built from imports. ' + (json.adapter_note || ''), 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('itClientSelect', 'change', async (e) => {
      const fys = itState.list.filter(w => w.client === e.target.value).map(w => w.fy).sort().reverse();
      itState.selectedRecv = null; itState.selectedAis = null;
      try { await fetchItWorkspace(e.target.value, fys[0]); } catch (err) { showToast(err.message, 'error'); }
    });
    bind('itFySelect', 'change', async (e) => {
      itState.selectedRecv = null; itState.selectedAis = null;
      try { await fetchItWorkspace(document.getElementById('itClientSelect').value, e.target.value); }
      catch (err) { showToast(err.message, 'error'); }
    });
    document.querySelectorAll('[data-it-tab]').forEach(t => t.addEventListener('click', () => {
      itState.tab = t.dataset.itTab; renderIncomeTax();
    }));
    bind('btnItExport', 'click', async () => {
      if (!itState.ws) { showToast('Load an income-tax workspace first, then export.', 'error'); return; }
      const what = document.getElementById('itExportWhat').value;
      try {
        const json = await p2Post('/api/phase4/export', { what, client: itState.ws.client, fy: itState.ws.fy });
        const isJson = what === 'json';
        const blob = new Blob([isJson ? JSON.stringify(json.json, null, 2) : json.csv],
          { type: isJson ? 'application/json' : 'text/csv' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = json.filename || (isJson ? 'income_tax_pack.json' : 'income_tax_export.csv');
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        showToast(`Exported ${a.download}`, 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('itRecvSearch', 'input', () => renderItReceivables());
    bind('itRecvState', 'change', () => renderItReceivables());
    bind('itAisSearch', 'input', () => renderItAis());
    bind('itAisCategory', 'change', () => renderItAis());
  }

  // ==========================================================================
  // PHASE 5 UI: Balance-sheet Close & Audit readiness + Home "wow" hero
  // API: POST /api/phase5/{demo,workspaces,workspace,action,export}
  // Nothing is filed or sent; actions only record human decisions.
  // ==========================================================================
  const CA_PANELS = [['Overview', 'overview'], ['Trial', 'trial'], ['Schedules', 'schedules'],
    ['Msme', 'msme'], ['Confirmations', 'confirmations'], ['Allocations', 'allocations'],
    ['Pbc', 'pbc'], ['Clauses', 'clauses']];
  const caNum = (v) => { const n = Number(v); return Number.isFinite(n) ? n : 0; };
  const caPct = (v) => Math.max(0, Math.min(100, Math.round(caNum(v))));
  const caArr = (v) => (Array.isArray(v) ? v : []);
  function caText(v) {
    if (v === null || v === undefined) return '';
    if (Array.isArray(v)) return v.map(caText).filter(Boolean).join(', ');
    if (typeof v === 'object') {
      return caText(v.label || v.message || v.detail || v.name || v.reason || v.status ||
        Object.entries(v).filter(([, x]) => x !== null && x !== undefined && x !== '')
          .map(([k, x]) => `${titleCase(k)}: ${caText(x)}`).join(' · '));
    }
    return String(v);
  }
  function caScore(ws) {
    if (!ws) return null;
    const v = (ws.readiness || {}).score ?? (ws.checklist || {}).readiness_score ?? ws.readiness_score;
    return (v === null || v === undefined || v === '') ? null : caPct(v);
  }
  function caBlocked(ws) {
    if (!ws) return false;
    if ((ws.readiness || {}).blocked !== undefined) return Boolean(ws.readiness.blocked);
    return (ws.checklist || {}).status === 'blocked' || caArr((ws.readiness || {}).blockers).length > 0;
  }
  function caAtStake(ws) {
    const s = (ws && ws.summary) || {};
    return Math.abs(caNum(s.tb_difference)) + caNum(s.unmapped_amount) + caNum(s.suspense_amount) +
      caNum(s.msme_disallowance_screening) + caNum(s.confirmations_difference) + caNum(s.allocations_amount);
  }
  function caPill(st) {
    const v = String(st || '').toLowerCase();
    const kind = /agreed|received|accepted|approved|ready|done|paid|closed|matched|complete|not_applicable|signed|locked/.test(v) ? 'ok'
      : /overdue|blocked|disput|difference|reject|unmapped|suspense|missing|error|disallow/.test(v) ? 'danger'
      : /pending|requested|open|no_reply|watch|due|partial|suggested|in_progress|warn/.test(v) ? 'warn' : 'info';
    return pill(st ? titleCase(st) : '—', kind);
  }
  function caFlags(flags) {
    const list = caArr(flags).map(caText).filter(Boolean);
    return list.length ? list.map(f => pill(titleCase(f), /overdue|unmapped|suspense|missing|disallow|blocked/.test(f.toLowerCase()) ? 'danger' : 'warn')).join(' ') : '<span class="text-dim-sm">—</span>';
  }
  function caLocked() { return Boolean(caState.ws && (caState.ws.lock || {}).locked); }
  function caDis() { return caLocked() ? ' disabled title="Workspace is locked — reopen it on Overview to record changes"' : ''; }
  function caOptions(current, defaults, allValues) {
    const vals = [...new Set([...(allValues || []), ...(defaults || []), current].filter(Boolean).map(String))];
    return vals.map(v => `<option value="${escapeHtml(v)}"${v === String(current || '') ? ' selected' : ''}>${escapeHtml(titleCase(v))}</option>`).join('');
  }
  function caEl() {
    for (const id of arguments) { const n = document.getElementById(id); if (n) return n; }
    return null;
  }
  function caWsFrom(json, client, fy) {
    if (!json || typeof json !== 'object') return null;
    if (json.workspace && typeof json.workspace === 'object') return json.workspace;
    const list = caArr(json.workspaces);
    if (list.length) {
      return list.find(w => (!client || w.client === client) && (!fy || String(w.fy) === String(fy))) || list[0];
    }
    return (json.client || json.readiness || json.summary) ? json : null;
  }

  // ---- Home hero / rings / quick actions ----
  function homeRing(label, score, sub, suite) {
    const pct = score === null || score === undefined ? 0 : caPct(score);
    const shown = score === null || score === undefined ? '—' : `${pct}%`;
    const row = document.getElementById('readinessRow').content.firstElementChild.cloneNode(true);
    row.dataset.goto = suite;
    row.title = sub;
    row.setAttribute('aria-label', `${label} readiness ${shown}. ${sub}`);
    row.querySelector('[data-label]').textContent = label;
    row.querySelector('[data-score]').textContent = shown;
    row.querySelector('progress').value = pct;
    return row;
  }
  function renderHomeQuickActions(subs) {
    const box = document.getElementById('homeQuickActions');
    if (!box) return;
    const s = subs || {};
    const svg = (paths) => `<span class="tb-quick-ic" aria-hidden="true"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" focusable="false">${paths}</svg></span>`;
    const tiles = [
      ['stuckmoney', 'Money to recover', s.stuckmoney || 'Blocked & overdue queue', '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 3"/>'],
      ['gstclose', 'GST month-end', s.gstclose || 'ITC readiness & Table 4', '<path d="M5 2h14v20l-2.3-1.4L14.4 22l-2.4-1.4L9.6 22l-2.3-1.4L5 22Z"/><path d="M8.5 7h7M8.5 11h7M8.5 15h4.5"/>'],
      ['incometax', 'Income Tax / TDS', s.incometax || 'Credits, AIS & advance tax', '<path d="M3 22h18M6 18v-7M10 18v-7M14 18v-7M18 18v-7"/><path d="m12 2 9 5H3Z"/>'],
      ['closeaudit', 'Balance sheet', s.closeaudit || 'Trial balance & schedules', '<path d="M12 22s8-3.6 8-10V5l-8-3-8 3v7c0 6.4 8 10 8 10Z"/><path d="m9 11.5 2 2 4-4.5"/>'],
      ['exportdesk', 'Exports', s.exportdesk || 'Incentives, realization & e-BRC', '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a15.5 15.5 0 0 1 0 18M12 3a15.5 15.5 0 0 0 0 18"/>'],
      ['importcentre', 'Import inbox', s.importcentre || 'Bring in client files', '<path d="M12 3v12m0 0 4-4m-4 4-4-4"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>'],
      ['bridge', 'Create entries', s.bridge || 'Any document to review-ready vouchers', '<path d="m12 2 9 5-9 5-9-5Z"/><path d="m3 12 9 5 9-5M3 17l9 5 9-5"/>'],
    ];
    box.innerHTML = tiles.map(([suite, label, sub, icon]) =>
      `<button type="button" class="tb-quick-tile" data-goto="${suite}" aria-label="${escapeHtml(label)}: ${escapeHtml(sub)}">${svg(icon)}<span class="tb-quick-tile-main"><strong>${escapeHtml(label)}</strong><span>${escapeHtml(sub)}</span></span><span class="tb-quick-arrow" aria-hidden="true">&rarr;</span></button>`).join('');
  }
  function renderHomeWow(ctx) {
    const c = ctx || {};
    const s = c.s || {};
    const ca = c.caPick || null;
    const ex = c.exPick || null;
    const it = c.itPick || null;
    const gst = c.gstPick || null;
    const caAmt = ca ? caAtStake(ca) : 0;
    const itAmt = it ? caNum((it.summary || {}).receivable_at_stake) : 0;
    const exAmt = ex ? caNum((ex.summary || {}).stuck_total) : 0;
    const heroAmt = c.hasQueue ? caNum(s.total_at_stake) : (caAmt + itAmt + exAmt);
    const isEmptyHome = !c.hasQueue && !ca && !it && !ex && !gst;
    const amtEl = document.getElementById('homeHeroAmount');
    if (amtEl) {
      // Never lead a new workspace with "₹0" (critic R3).
      amtEl.textContent = heroAmt > 0 ? inr(heroAmt)
        : isEmptyHome ? 'No client data yet' : '₹0';
      amtEl.classList.toggle('tb-hero-amount-empty', isEmptyHome);
    }
    const eyebrow = document.getElementById('homeHeroEyebrow');
    if (eyebrow) {
      eyebrow.textContent = c.hasQueue
        ? `Money at stake · ${s.open_items || 0} open items · ${(s.clients || []).length} ${(s.clients || []).length === 1 ? 'client' : 'clients'}`
        : (ca || it || ex) ? 'At stake · across your close desks'
        : 'Your accounting ecosystem — start here';
    }
    const sub = document.getElementById('homeHeroSub');
    if (sub) {
      const bits = [];
      if (c.hasQueue) bits.push(`${inr(s.total_recovered)} recovered so far`);
      if (ca) bits.push(`Close & Audit screening ${inr(caAmt)} (${ca.client || 'client'} FY ${ca.fy || ''})`);
      if (it) bits.push(`TDS credit at stake ${inr(itAmt)}`);
      if (gst) bits.push(`Net ITC ${inr((gst.summary || {}).net_itc_4c)} (${gst.client || 'client'} ${fmtPeriod(gst.period)})`);
      if (ex) bits.push(`Export stuck ${inr(exAmt)} (${ex.client || 'client'} FY ${ex.fy || ''})`);
      sub.textContent = bits.length ? bits.slice(0, 3).join(' · ') + '.'
        : 'Connect Tally and upload your first document, or import a client file — money at stake, GST/TDS readiness and deadlines will appear here, ranked by what to do next.';
    }
    const rings = document.getElementById('homeRings');
    if (rings) {
      // Four "Not started" rings help nobody on day one; show them
      // once at least one desk has data.
      rings.classList.toggle('hidden', isEmptyHome);
      rings.replaceChildren(
        homeRing('GST month-end', gst ? ((gst.checklist || {}).readiness_score ?? null) : null,
          gst ? `${gst.client || ''} · ${fmtPeriod(gst.period)}` : 'Import to begin', 'gstclose'),
        homeRing('Income tax / TDS', it ? ((it.checklist || {}).readiness_score ?? null) : null,
          it ? `${it.client || ''} · FY ${it.fy || ''}` : 'Import to begin', 'incometax'),
        homeRing('Balance sheet', ca ? caScore(ca) : null,
          ca ? `${ca.client || ''} · FY ${ca.fy || ''}${caBlocked(ca) ? ' · blocked' : ''}` : 'Import to begin', 'closeaudit'),
        homeRing('Exports', ex ? exScore(ex) : null,
          ex ? `${ex.client || ''} · FY ${ex.fy || ''}${exBlocked(ex) ? ' · blocked' : ''}` : 'Import to begin', 'exportdesk'));
    }
    renderHomeQuickActions({
      stuckmoney: c.hasQueue ? `${inr(s.total_at_stake)} · ${s.open_items || 0} open` : 'Blocked & overdue queue',
      gstclose: gst ? `${(gst.checklist || {}).readiness_score ?? '—'}% ready · ${fmtPeriod(gst.period)}` : 'Monthly ITC close pack',
      incometax: it ? `${(it.checklist || {}).readiness_score ?? '—'}% ready · ${inr(itAmt)} TDS at stake` : 'Credits, AIS & advance tax',
      closeaudit: ca ? `${caScore(ca) ?? '—'}% ready · ${inr(caAmt)} screening` : 'Balance-sheet readiness',
      exportdesk: ex ? `${exScore(ex) ?? '—'}% ready · ${inr(exAmt)} stuck · ${(ex.summary || {}).exceptions_open || 0} exceptions` : 'Incentives, realization & e-BRC',
    });
  }

  // ---- Close & Audit (Phase 5) ----
  async function loadCloseAudit(force) {
    if (caState.loaded && !force) { renderCloseAudit(); return; }
    if (caState.loading) return;
    caState.loading = true;
    try {
      const list = await p2Post('/api/phase5/workspaces', {});
      caState.list = caArr(list.workspaces);
      caState.loaded = true;
      if (!caState.list.length) { caState.ws = null; renderCloseAudit(); return; }
      const cur = caState.ws;
      const pick = (cur && caState.list.find(w => w.client === cur.client && String(w.fy) === String(cur.fy)))
        || caState.list.find(w => /Sharma/.test(w.client || ''))
        || caState.list[0];
      await fetchCaWorkspace(pick.client, pick.fy);
    } catch (err) {
      caState.loaded = true;
      showToast(`Couldn't load Close & Audit: ${err.message}`, 'error');
      caState.ws = null; renderCloseAudit();
    } finally { caState.loading = false; }
  }

  async function fetchCaWorkspace(client, fy) {
    const json = await p2Post('/api/phase5/workspace', { client, fy });
    caState.ws = caWsFrom(json, client, fy);
    if (caState.ws && !caState.list.some(w => w.client === caState.ws.client && String(w.fy) === String(caState.ws.fy))) {
      caState.list = [...caState.list, { client: caState.ws.client, fy: caState.ws.fy }];
    }
    renderCloseAudit();
  }

  async function caLoadDemo() {
    try {
      const json = await p2Post('/api/phase5/demo', {});
      const list = await p2Post('/api/phase5/workspaces', {}).catch(() => ({ workspaces: [] }));
      caState.list = caArr(list.workspaces);
      caState.loaded = true;
      caState.ws = caWsFrom(json) || (caState.list.length ? caWsFrom(list) : null);
      caState.selectedConf = null; caState.confSearch = ''; caState.confState = '';
      if (caState.ws && caState.list.length &&
          !caState.list.some(w => w.client === caState.ws.client && String(w.fy) === String(caState.ws.fy))) {
        caState.list = [...caState.list, { client: caState.ws.client, fy: caState.ws.fy }];
      }
      if (!caState.ws && caState.list.length) await fetchCaWorkspace(caState.list[0].client, caState.list[0].fy);
      else renderCloseAudit();
      showToast('Sample close & audit workspace loaded (invented names and amounts)', 'success');
    } catch (err) { showToast(err.message, 'error'); }
  }

  async function caAction(action, okMsg) {
    const ws = caState.ws;
    if (!ws) { showToast('Load a close workspace first.', 'error'); return; }
    try {
      const json = await p2Post('/api/phase5/action', {
        action: { client: ws.client, fy: ws.fy, ...action },
      });
      const next = caWsFrom(json, ws.client, ws.fy);
      if (next) { caState.ws = next; renderCloseAudit(); }
      else await fetchCaWorkspace(ws.client, ws.fy);
      showToast(okMsg || 'Recorded', 'success');
    } catch (err) { showToast(err.message, 'error'); renderCloseAudit(); }
  }

  async function caExport() {
    const ws = caState.ws;
    if (!ws) { showToast('Load a close workspace first, then export.', 'error'); return; }
    const sel = caEl('caExportWhat', 'closeAuditExportWhat');
    const what = (sel && sel.value) || 'close_pack_json';
    try {
      const json = await p2Post('/api/phase5/export', { what, client: ws.client, fy: ws.fy });
      const content = json.content !== undefined ? json.content
        : (json.csv !== undefined ? json.csv : JSON.stringify(json.json || json, null, 2));
      const blob = new Blob([typeof content === 'string' ? content : JSON.stringify(content, null, 2)],
        { type: json.content_type || 'application/octet-stream' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = json.filename || 'close_audit_export';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      showToast(`Exported ${a.download}`, 'success');
    } catch (err) { showToast(err.message, 'error'); }
  }

  function renderCaSelectors() {
    const clientSel = caEl('caClientSelect', 'closeAuditClientSelect');
    const fySel = caEl('caFySelect', 'closeAuditFySelect');
    const clients = [...new Set(caState.list.map(w => w.client).filter(Boolean))];
    const curClient = caState.ws ? caState.ws.client : clients[0];
    if (clientSel) {
      clientSel.innerHTML = clients.length
        ? clients.map(c => `<option value="${escapeHtml(c)}"${c === curClient ? ' selected' : ''}>${escapeHtml(c)}</option>`).join('')
        : '<option value="">No client yet</option>';
    }
    const fys = [...new Set(caState.list.filter(w => w.client === curClient).map(w => String(w.fy)).filter(Boolean))].sort().reverse();
    const curFy = caState.ws ? String(caState.ws.fy) : fys[0];
    if (fySel) {
      fySel.innerHTML = fys.length
        ? fys.map(f => `<option value="${escapeHtml(f)}"${f === curFy ? ' selected' : ''}>FY ${escapeHtml(f)}</option>`).join('')
        : '<option value="">—</option>';
    }
    const meta = caEl('caWsMeta', 'closeAuditWsMeta');
    if (meta) {
      const ws = caState.ws;
      meta.textContent = ws
        ? [titleCase(String(ws.entity_type || '').replace(/_/g, ' ')), ws.fy_label || (ws.fy ? `FY ${ws.fy}` : ''),
           ws.regime && typeof ws.regime === 'object'
             ? `${ws.regime.act || ''} · ${ws.regime.audit_form || ''} · MSME Sec ${ws.regime.msme_section || ''}` : caText(ws.regime),
           ws.as_of ? `as of ${fmtDate(ws.as_of)}` : '', caLocked() ? 'LOCKED' : ''].filter(Boolean).join(' · ')
        : '';
    }
    const expSel = caEl('caExportWhat', 'closeAuditExportWhat');
    if (expSel && !expSel.options.length) {
      expSel.innerHTML = '<option value="close_pack_json">Close pack (JSON)</option>';
    }
  }

  function caNormTab(tab) {
    const t = String(tab || 'overview').toLowerCase().replace(/[^a-z]/g, '');
    const alias = { trialbalance: 'trial', tb: 'trial', msme43bh: 'msme', confirmation: 'confirmations',
      allocation: 'allocations', clause: 'clauses', schedule: 'schedules' };
    const norm = alias[t] || t;
    return CA_PANELS.some(([, k]) => k === norm) ? norm : 'overview';
  }

  function renderCloseAudit() {
    renderCaSelectors();
    const empty = caEl('caEmpty', 'closeAuditEmpty');
    const body = caEl('caBody', 'closeAuditBody');
    if (!caState.ws) {
      if (empty) empty.classList.remove('hidden');
      if (body) body.classList.add('hidden');
      CA_PANELS.forEach(([name]) => {
        const p = document.getElementById('caPanel' + name);
        if (p && !body) p.innerHTML = '';
      });
      return;
    }
    if (empty) empty.classList.add('hidden');
    if (body) body.classList.remove('hidden');
    caState.tab = caNormTab(caState.tab);
    document.querySelectorAll('[data-ca-tab]').forEach(t => {
      const on = caNormTab(t.dataset.caTab) === caState.tab;
      t.classList.toggle('active', on); t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    CA_PANELS.forEach(([name, tab]) => {
      const p = document.getElementById('caPanel' + name);
      if (p) p.classList.toggle('hidden', tab !== caState.tab);
    });
    renderCaOverview(); renderCaTrial(); renderCaSchedules(); renderCaMsme();
    renderCaConfirmations(); renderCaAllocations(); renderCaPbc(); renderCaClauses();
  }

  function caPerson(v) {
    if (!v) return '';
    if (typeof v === 'string') return v;
    return [v.name || v.by || v.signoff_by, v.date || v.signed_at ? fmtDate(v.date || v.signed_at) : '']
      .filter(Boolean).join(' · ');
  }

  function renderCaOverview() {
    const panel = document.getElementById('caPanelOverview');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const r = ws.readiness || {};
    const s = ws.summary || {};
    const score = caScore(ws) ?? 0;
    const checklist = caArr(r.checklist || (ws.checklist || {}).items);
    const blockers = caArr(r.blockers || (ws.checklist || {}).blockers);
    const warnings = caArr(r.warnings || (ws.checklist || {}).warnings);
    const signoff = ws.signoff || {};
    const lock = ws.lock || {};
    const trail = caArr(ws.audit_trail);
    const kpi = (val, label) => `<div><strong>${escapeHtml(val)}</strong><br><span class="text-dim-sm">${escapeHtml(label)}</span></div>`;
    panel.innerHTML = `
      <div class="tb-card">
        <div class="tb-readiness">
          ${readinessRing('Balance-sheet', score)}
          <div><div class="tb-score">${score}%</div>
          <div class="text-dim-sm">balance-sheet readiness · ${escapeHtml(ws.client || '')} · ${escapeHtml(ws.fy_label || ('FY ' + (ws.fy || '')))}${ws.entity_type ? ' · ' + escapeHtml(ws.entity_type) : ''}</div></div>
          <div class="tb-progress" role="progressbar" aria-valuenow="${score}" aria-valuemin="0" aria-valuemax="100" aria-label="Close readiness">${chartBar(score)}</div>
          ${caBlocked(ws) ? pill('Blocked', 'danger') : pill('Not blocked', 'ok')}
          ${lock.locked ? pill('Locked', 'info') : ''}
        </div>
        <div class="tb-kpi-row">
          ${kpi(inr(s.tb_difference), 'Trial-balance difference')}
          ${kpi(`${s.unmapped_count || 0} · ${inr(s.unmapped_amount)}`, 'Unmapped ledgers')}
          ${kpi(inr(s.suspense_amount), 'In suspense')}
          ${kpi(inr(s.msme_disallowance_screening), `MSME 43B(h) screening (${inr(s.msme_overdue_amount)} overdue)`)}
          ${kpi(`${s.confirmations_open || 0} · ${inr(s.confirmations_difference)}`, 'Confirmations open · difference')}
          ${kpi(`${s.allocations_open || 0} · ${inr(s.allocations_amount)}`, 'Allocations open')}
          ${kpi(`${s.pbc_open || 0} (${s.pbc_overdue || 0} overdue)`, 'PBC items open')}
          ${kpi(`${s.schedules_ready || 0}/${s.schedules_total || 0}`, 'Schedules ready')}
        </div>
        ${blockers.length ? `<h3>Blockers</h3><ul class="tb-check-rows">${blockers.map(b => `<li>${pill('Blocker', 'danger')}<span class="tb-check-main">${escapeHtml(caText(b))}</span></li>`).join('')}</ul>` : '<p>No blockers recorded.</p>'}
        ${warnings.length ? `<h3 class="mt-3">Warnings</h3><ul class="tb-check-rows">${warnings.map(w => `<li>${pill('Warning', 'warn')}<span class="tb-check-main">${escapeHtml(caText(w))}</span></li>`).join('')}</ul>` : ''}
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Close checklist</h2><span class="tb-count">${checklist.filter(i => i.done).length} of ${checklist.length} done</span></div>
        <ul class="tb-check-rows">${checklist.map(i => `
          <li>${pill(i.done ? 'Done' : 'Pending', i.done ? 'ok' : 'warn')}
            <span class="tb-check-main"><label><input type="checkbox" data-ca-check="${escapeHtml(i.key || '')}"${i.done ? ' checked' : ''}${caDis()}> ${escapeHtml(i.label || i.key || '')}</label>
            <small>${[i.area ? titleCase(i.area) : '', i.owner || '', i.due_date ? 'due ' + fmtDate(i.due_date) : ''].filter(Boolean).map(escapeHtml).join(' · ')}</small></span></li>`).join('')
          || '<li>No checklist items.</li>'}</ul>
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Sign-off &amp; lock</h2>${lock.locked ? pill('Locked', 'info') : pill('Open', 'warn')}</div>
        ${['preparer', 'reviewer'].map(role => `
          <div class="tb-toolbar">
            <span><strong>${titleCase(role)}:</strong> ${escapeHtml(caPerson(signoff[role]) || 'not signed off')}</span>
            <label class="tb-field"><span>${titleCase(role)} name</span>
              <input type="text" id="caSignoff${titleCase(role)}Name" placeholder="Name (record only)" aria-label="${titleCase(role)} sign-off name"${caDis()}></label>
            <button type="button" class="btn-secondary tb-btn-sm" data-ca-signoff="${role}"${caDis()}>Record ${role} sign-off</button>
          </div>`).join('')}
        ${lock.locked
          ? `<p class="text-dim-sm">Locked${lock.reason ? ': ' + escapeHtml(caText(lock.reason)) : ''}. Reopening needs a reason and is audit-trailed.</p>
             <div class="tb-toolbar">
               <label class="tb-field"><span>Reopen reason</span><input type="text" id="caReopenReason" placeholder="Why is this being reopened?" aria-label="Reopen reason"></label>
               <button type="button" class="btn-secondary" id="btnCaReopen">Reopen workspace</button>
             </div>`
          : `<div class="tb-toolbar"><button type="button" class="btn-secondary" id="btnCaLock">Lock workspace</button>
             <span class="text-dim-sm">Locking freezes recorded decisions until a reasoned reopen.</span></div>`}
        ${ws.disclaimer ? `<p class="text-dim-sm">${escapeHtml(ws.disclaimer)}</p>` : ''}
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Audit trail</h2><span class="tb-count">${trail.length} entr${trail.length === 1 ? 'y' : 'ies'}</span></div>
        <ul class="tb-check-rows">${[...trail].reverse().map(e => `
          <li>${pill(titleCase(e.action || 'action'), 'info')}<span class="tb-check-main">${escapeHtml(caText(e.detail))}
            <small>${escapeHtml(e.ts ? fmtDate(e.ts) + (String(e.ts).includes('T') ? ' ' + String(e.ts).slice(11, 16) : '') : '')}</small></span></li>`).join('')
          || '<li>No actions recorded yet.</li>'}</ul>
      </div>`;
    panel.querySelectorAll('[data-ca-check]').forEach(box => box.addEventListener('change', () =>
      caAction({ type: 'checklist_toggle', key: box.dataset.caCheck, done: box.checked }, 'Checklist updated')));
    panel.querySelectorAll('[data-ca-signoff]').forEach(btn => btn.addEventListener('click', () => {
      const role = btn.dataset.caSignoff;
      const input = document.getElementById('caSignoff' + titleCase(role) + 'Name');
      const name = input ? input.value.trim() : '';
      if (!name) { showToast(`Enter the ${role} name first.`, 'error'); if (input) input.focus(); return; }
      caAction({ type: 'signoff', role, name }, `${titleCase(role)} sign-off recorded`);
    }));
    const lockBtn = document.getElementById('btnCaLock');
    if (lockBtn) lockBtn.addEventListener('click', () => {
      if (window.confirm('Lock this close workspace? Decisions freeze until a reasoned reopen.')) {
        caAction({ type: 'lock' }, 'Workspace locked');
      }
    });
    const reopenBtn = document.getElementById('btnCaReopen');
    if (reopenBtn) reopenBtn.addEventListener('click', () => {
      const input = document.getElementById('caReopenReason');
      const reason = input ? input.value.trim() : '';
      if (!reason) { showToast('Enter a reopen reason first.', 'error'); if (input) input.focus(); return; }
      caAction({ type: 'reopen', reason }, 'Workspace reopened');
    });
  }

  function renderCaTrial() {
    const panel = document.getElementById('caPanelTrial');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const tb = ws.trial_balance || {};
    const rows = caArr(tb.rows);
    const totals = tb.totals || {};
    const schedTotals = Array.isArray(tb.schedule_totals)
      ? tb.schedule_totals.map(x => [x.label || x.schedule || x.key || '—', x])
      : Object.entries(tb.schedule_totals || {}).map(([k, v]) =>
          [k, (v && typeof v === 'object') ? v : { amount: v }]);
    const varPct = (v) => (v === null || v === undefined || v === '') ? '—'
      : `${caNum(v) > 0 ? '+' : ''}${caNum(v).toLocaleString('en-IN', { maximumFractionDigits: 1 })}%`;
    panel.innerHTML = `
      <div class="tb-card">
        <div class="tb-kpi-row">
          <div><strong>${inr(totals.debit)}</strong><br><span class="text-dim-sm">Total debit</span></div>
          <div><strong>${inr(totals.credit)}</strong><br><span class="text-dim-sm">Total credit</span></div>
          <div><strong>${inr(totals.difference ?? (ws.summary || {}).tb_difference)}</strong><br><span class="text-dim-sm">Difference (must be ₹0)</span></div>
          <div><strong>${rows.length}</strong><br><span class="text-dim-sm">Ledgers · ${(ws.summary || {}).unmapped_count || 0} unmapped</span></div>
        </div>
        ${schedTotals.length ? `<h3>Schedule totals</h3><div class="tb-kpi-row">${schedTotals.map(([label, v]) =>
          `<div><strong>${inr(v.amount ?? ((caNum(v.debit) - caNum(v.credit)) || v.total))}</strong><br><span class="text-dim-sm">${escapeHtml(titleCase(label))}${v.debit !== undefined || v.credit !== undefined ? ` · Dr ${inr(v.debit)} / Cr ${inr(v.credit)}` : ''}</span></div>`).join('')}</div>` : ''}
      </div>
      <div class="tb-card"><div class="tb-table-wrap"><table class="tb-table">
        <caption class="tb-sr">Trial balance with mapping, prior-year variance and flags</caption>
        <thead><tr><th scope="col">Ledger</th><th scope="col">Group / Schedule</th><th scope="col" class="tb-num">Debit</th><th scope="col" class="tb-num">Credit</th><th scope="col" class="tb-num">Prior Dr / Cr</th><th scope="col" class="tb-num">Variance</th><th scope="col">Age</th><th scope="col">Flags</th></tr></thead>
        <tbody>${rows.map(r => `<tr>
          <td><strong>${escapeHtml(r.ledger || '—')}</strong></td>
          <td>${escapeHtml(r.group || '—')}<br><span class="text-dim-sm">${r.mapped_schedule ? escapeHtml(titleCase(r.mapped_schedule)) : pill('Unmapped', 'danger')}</span></td>
          <td class="tb-num">${caNum(r.debit) ? inr(r.debit) : '—'}</td>
          <td class="tb-num">${caNum(r.credit) ? inr(r.credit) : '—'}</td>
          <td class="tb-num">${inr(r.prior_debit)} / ${inr(r.prior_credit)}</td>
          <td class="tb-num">${varPct(r.variance_pct)}</td>
          <td>${r.age_days === null || r.age_days === undefined ? '—' : `${caNum(r.age_days)}d`}</td>
          <td>${caFlags(r.flags)}</td></tr>`).join('')
          || '<tr><td colspan="8" class="text-center p-5">No trial-balance rows.</td></tr>'}</tbody>
        <tfoot><tr><td colspan="2"><strong>Totals</strong></td><td class="tb-num"><strong>${inr(totals.debit)}</strong></td><td class="tb-num"><strong>${inr(totals.credit)}</strong></td><td colspan="4"><span class="text-dim-sm">Difference ${inr(totals.difference ?? (ws.summary || {}).tb_difference)}</span></td></tr></tfoot>
      </table></div></div>`;
  }

  function renderCaSchedules() {
    const panel = document.getElementById('caPanelSchedules');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const schedules = caArr(ws.schedules);
    caState._evidence = [];
    panel.innerHTML = schedules.length ? `<div class="tb-kpi-grid">${schedules.map(sc => {
      const pct = caPct(sc.readiness_pct);
      const ev = caArr(sc.evidence);
      return `<div class="tb-card">
        <div class="tb-card-head"><h2>${escapeHtml(sc.label || titleCase(sc.key || 'Schedule'))}</h2>${pct >= 100 ? pill('Ready', 'ok') : pill(`${pct}%`, pct >= 60 ? 'warn' : 'danger')}</div>
        <p><strong>${inr(sc.amount)}</strong> <span class="text-dim-sm">· evidence ${sc.evidence_have ?? ev.filter(e => e.have).length}/${sc.evidence_total ?? ev.length}</span></p>
        <div class="tb-progress" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100" aria-label="${escapeHtml(sc.label || 'Schedule')} readiness">${chartBar(pct)}</div>
        <ul class="tb-check-rows">${ev.map(e => {
          const idx = caState._evidence.push({ schedule_key: sc.key, label: e.label }) - 1;
          return `<li>${pill(e.have ? 'Have' : 'Missing', e.have ? 'ok' : 'warn')}
            <span class="tb-check-main"><label><input type="checkbox" data-ca-ev="${idx}"${e.have ? ' checked' : ''}${caDis()}> ${escapeHtml(e.label || '')}</label></span></li>`;
        }).join('') || '<li>No evidence items listed.</li>'}</ul>
        ${sc.note ? `<p class="text-dim-sm">${escapeHtml(caText(sc.note))}</p>` : ''}
      </div>`;
    }).join('')}</div>`
      : '<div class="tb-card"><p>No schedules yet for this workspace.</p></div>';
    panel.querySelectorAll('[data-ca-ev]').forEach(box => box.addEventListener('change', () => {
      const ref = caState._evidence[Number(box.dataset.caEv)] || {};
      caAction({ type: 'schedule_evidence', schedule_key: ref.schedule_key, label: ref.label, have: box.checked },
        'Evidence updated');
    }));
  }

  function renderCaMsme() {
    const panel = document.getElementById('caPanelMsme');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const msme = ws.msme || {};
    const rows = caArr(msme.rows);
    const t = msme.totals || {};
    panel.innerHTML = `
      <div class="tb-card">
        <div class="tb-kpi-row">
          <div><strong>${inr(t.disallowance_screening ?? (ws.summary || {}).msme_disallowance_screening)}</strong><br><span class="text-dim-sm">43B(h) disallowance screening</span></div>
          <div><strong>${inr(t.overdue_amount ?? (ws.summary || {}).msme_overdue_amount)}</strong><br><span class="text-dim-sm">Overdue to MSME vendors</span></div>
          <div><strong>${rows.length}</strong><br><span class="text-dim-sm">Vendor rows tracked</span></div>
        </div>
        <p class="text-dim-sm">Screening only — 43B(h) disallowance depends on the vendor's Udyam category, agreed terms (15/45 days) and actual payment date. Verify before computing taxable income; nothing is filed automatically.</p>
      </div>
      <div class="tb-card"><div class="tb-table-wrap"><table class="tb-table">
        <caption class="tb-sr">MSME payables and section 43B(h) screening</caption>
        <thead><tr><th scope="col">Vendor</th><th scope="col">Category / Udyam</th><th scope="col" class="tb-num">Amount</th><th scope="col">Due</th><th scope="col">State</th><th scope="col" class="tb-num">Disallowance screening</th><th scope="col">Paid</th><th scope="col">Flags</th></tr></thead>
        <tbody>${rows.map(r => `<tr>
          <td><strong>${escapeHtml(r.vendor || '—')}</strong></td>
          <td>${escapeHtml(titleCase(r.category || '—'))}<br><span class="text-dim-sm">${escapeHtml(r.udyam || 'No Udyam on record')}</span></td>
          <td class="tb-num">${inr(r.amount)}</td>
          <td>${fmtDate(r.due_date)}${caNum(r.days_overdue) > 0 ? `<br><span class="text-dim-sm">${caNum(r.days_overdue)}d overdue</span>` : ''}</td>
          <td>${caPill(r.state)}</td>
          <td class="tb-num">${caNum(r.disallowance_screening) ? `<strong>${inr(r.disallowance_screening)}</strong>` : '—'}</td>
          <td>${r.paid_date ? fmtDate(r.paid_date) : '<span class="text-dim-sm">Unpaid</span>'}</td>
          <td>${caFlags(r.flags)}</td></tr>`).join('')
          || '<tr><td colspan="8" class="text-center p-5">No MSME vendor rows.</td></tr>'}</tbody>
      </table></div></div>`;
  }

  function caConfKey(r) { return `${r.party || ''}|${r.type || ''}`; }
  function renderCaConfirmations() {
    const panel = document.getElementById('caPanelConfirmations');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const searchEl = document.getElementById('caConfSearch');
    if (searchEl && !searchEl.dataset.caBound) {
      searchEl.dataset.caBound = '1';
      searchEl.addEventListener('input', (e) => { caState.confSearch = e.target.value; renderCaConfTable(); });
      const stEl = document.getElementById('caConfState');
      if (stEl) stEl.addEventListener('change', (e) => { caState.confState = e.target.value; renderCaConfTable(); });
    }
    if (!searchEl) {
      panel.innerHTML = `
        <div class="tb-toolbar" role="search">
          <label class="tb-field"><span>Search</span><input type="search" id="caConfSearch" placeholder="Party, type, contact…" aria-label="Search confirmations" value="${escapeHtml(caState.confSearch)}"></label>
          <label class="tb-field"><span>State</span><select id="caConfState" aria-label="Filter confirmations by state"></select></label>
          <span class="tb-count" id="caConfCount" aria-live="polite"></span>
        </div>
        <div id="caConfTableWrap"></div>
        <div id="caConfDetail"></div>`;
      document.getElementById('caConfSearch').addEventListener('input', (e) => {
        caState.confSearch = e.target.value; renderCaConfTable();
      });
      document.getElementById('caConfState').addEventListener('change', (e) => {
        caState.confState = e.target.value; renderCaConfTable();
      });
    }
    const rows = caArr((ws.confirmations || {}).rows);
    const stateSel = document.getElementById('caConfState');
    const states = [...new Set(rows.map(r => r.state || r.status).filter(Boolean).map(String))];
    stateSel.innerHTML = '<option value="">All states</option>' +
      states.map(st => `<option value="${escapeHtml(st)}"${st === caState.confState ? ' selected' : ''}>${escapeHtml(titleCase(st))}</option>`).join('');
    renderCaConfTable();
  }
  function renderCaConfTable() {
    const wrap = document.getElementById('caConfTableWrap');
    const tbody = document.getElementById('caConfBody');
    const ws = caState.ws;
    if ((!wrap && !tbody) || !ws) return;
    const conf = ws.confirmations || {};
    const rows = caArr(conf.rows);
    const q = String(caState.confSearch || '').toLowerCase();
    const shown = rows.filter(r =>
      (!caState.confState || String(r.state || r.status || '') === caState.confState) &&
      (!q || `${r.party || ''} ${r.type || ''} ${caText(r.contact)}`.toLowerCase().includes(q)));
    const count = document.getElementById('caConfCount');
    if (count) {
      const sum = conf.summary || {};
      count.textContent = `${shown.length} of ${rows.length} · ${sum.open ?? (ws.summary || {}).confirmations_open ?? 0} open · difference ${inr(sum.difference ?? (ws.summary || {}).confirmations_difference)}`;
    }
    const rowHtml = (r) => `<tr>
        <td><strong>${escapeHtml(r.party || '—')}</strong><br><span class="text-dim-sm">${escapeHtml(titleCase(r.type || ''))}${r.contact ? ' · ' + escapeHtml(caText(r.contact)) : ''}</span></td>
        <td class="tb-num">${inr(r.balance)}</td>
        <td>${r.confirmed_balance === null || r.confirmed_balance === undefined ? '<span class="text-dim-sm">Not received</span>' : inr(r.confirmed_balance)}${caNum(r.difference) ? `<br><span class="text-dim-sm">diff <strong>${inr(r.difference)}</strong></span>` : ''}</td>
        <td>${caPill(r.state)}${r.status && r.status !== r.state ? '<br>' + caPill(r.status) : ''}</td>
        <td>${r.age_days === null || r.age_days === undefined ? '—' : `${caNum(r.age_days)}d`}</td>
        <td><button type="button" class="btn-secondary tb-btn-sm" data-ca-conf="${escapeHtml(caConfKey(r))}" aria-label="Detail for ${escapeHtml(r.party || 'party')}">Detail</button></td></tr>`;
    const emptyRow = '<tr><td colspan="6" class="text-center p-5">No confirmations match this search/filter.</td></tr>';
    if (tbody) {
      tbody.innerHTML = shown.map(rowHtml).join('') || emptyRow;
    } else {
      wrap.innerHTML = `<div class="tb-card"><div class="tb-table-wrap"><table class="tb-table">
      <caption class="tb-sr">External confirmations — select Detail for the draft letter and status</caption>
      <thead><tr><th scope="col">Party / Ledger</th><th scope="col" class="tb-num">Balance</th><th scope="col">Confirmation</th><th scope="col">State</th><th scope="col">Age / Due</th><th scope="col"><span class="tb-sr">Detail</span></th></tr></thead>
      <tbody>${shown.map(rowHtml).join('') || emptyRow}</tbody>
    </table></div></div>`;
    }
    const confRoot = tbody || wrap;
    confRoot.querySelectorAll('[data-ca-conf]').forEach(btn => btn.addEventListener('click', () => {
      caState.selectedConf = btn.dataset.caConf;
      renderCaConfDetail();
      const d = document.getElementById('caConfDetail');
      if (d) d.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' });
    }));
    renderCaConfDetail();
  }
  function renderCaConfDetail() {
    const box = document.getElementById('caConfDetail');
    const ws = caState.ws;
    if (!box || !ws) return;
    const rows = caArr((ws.confirmations || {}).rows);
    const r = rows.find(x => caConfKey(x) === caState.selectedConf) || null;
    if (!r) {
      box.innerHTML = '<p class="text-dim-sm">Select Detail on a row for the draft confirmation letter, status and resolution.</p>';
      return;
    }
    const statuses = [...new Set(rows.map(x => x.status).filter(Boolean).map(String))];
    box.innerHTML = `
      <div class="tb-card">
        <div class="tb-card-head"><h2>${escapeHtml(r.party || 'Party')} — ${escapeHtml(titleCase(r.type || 'confirmation'))}</h2>${caPill(r.state)}</div>
        <p>Books ${inr(r.balance)} · confirmed ${r.confirmed_balance === null || r.confirmed_balance === undefined ? 'not received' : inr(r.confirmed_balance)} · difference ${inr(r.difference)}${r.contact ? ' · contact: ' + escapeHtml(caText(r.contact)) : ''}</p>
        ${r.draft ? `<h3>Draft confirmation letter (human sends)</h3>
          <textarea class="tb-draft" id="caConfDraft" rows="10" aria-label="Draft confirmation letter">${escapeHtml(r.draft)}</textarea>
          <div class="tb-toolbar"><label><input type="checkbox" id="caConfApprove"> I reviewed this draft</label>
          <button type="button" class="btn-secondary tb-btn-sm" id="btnCaConfCopy" disabled>Copy draft</button>
          <span class="text-dim-sm">TallyBridge sends nothing.</span></div>`
          : '<p class="text-dim-sm">No draft letter for this row.</p>'}
        <div class="tb-toolbar">
          <label class="tb-field"><span>Status (manual)</span>
            <select id="caConfStatus" aria-label="Confirmation status"${caDis()}>
              ${caOptions(r.status, ['open', 'requested', 'received', 'agreed', 'difference', 'disputed', 'no_reply', 'alternative_procedure', 'closed'], statuses)}
            </select></label>
          <label class="tb-field"><span>Resolution</span><input type="text" id="caConfResolution" value="${escapeHtml(r.resolution || '')}" placeholder="How was the difference resolved?" aria-label="Resolution"${caDis()}></label>
          <label class="tb-field"><span>Alternative procedure</span><input type="text" id="caConfAlt" value="${escapeHtml(r.alternative_procedure || '')}" placeholder="e.g. subsequent receipts tested" aria-label="Alternative procedure"${caDis()}></label>
          <button type="button" class="btn-secondary" id="btnCaConfSave"${caDis()}>Save status</button>
        </div>
      </div>`;
    const approve = document.getElementById('caConfApprove');
    const copy = document.getElementById('btnCaConfCopy');
    if (approve && copy) approve.addEventListener('change', () => { copy.disabled = !approve.checked; });
    if (copy) copy.addEventListener('click', () =>
      copyText(document.getElementById('caConfDraft').value, 'Confirmation draft copied'));
    const save = document.getElementById('btnCaConfSave');
    if (save) save.addEventListener('click', () => caAction({
      type: 'confirmation_status', party: r.party, confirmation_type: r.type, party_type: r.type,
      status: document.getElementById('caConfStatus').value,
      resolution: document.getElementById('caConfResolution').value.trim(),
      alternative_procedure: document.getElementById('caConfAlt').value.trim(),
    }, 'Confirmation status recorded'));
  }

  function renderCaAllocations() {
    const panel = document.getElementById('caPanelAllocations');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const alloc = ws.allocations || {};
    const rows = caArr(alloc.rows);
    const sum = alloc.summary || {};
    caState._alloc = [];
    panel.innerHTML = `
      <div class="tb-card"><div class="tb-kpi-row">
        <div><strong>${sum.open ?? (ws.summary || {}).allocations_open ?? rows.length}</strong><br><span class="text-dim-sm">Unallocated items open</span></div>
        <div><strong>${inr(sum.amount ?? (ws.summary || {}).allocations_amount)}</strong><br><span class="text-dim-sm">Amount awaiting allocation</span></div>
      </div><p class="text-dim-sm">Suggestions are never auto-posted — approve or reject each match; the decision is audit-trailed.</p></div>
      ${rows.map(r => {
        const decided = /approved|rejected|allocated|closed|done/i.test(String(r.status || ''));
        return `<div class="tb-card">
          <div class="tb-card-head"><h2>${escapeHtml(r.party || 'Party')} · ${inr(r.amount)}</h2>${caPill(r.status || 'open')}</div>
          <p class="text-dim-sm">${escapeHtml(titleCase(r.type || ''))} · ${fmtDate(r.date)}${r.reference ? ' · ref ' + escapeHtml(r.reference) : ''}</p>
          ${caArr(r.suggestions).length ? `<ul class="tb-check-rows">${caArr(r.suggestions).map(sg => {
            const idx = caState._alloc.push({ id: r.id, bill: sg.bill }) - 1;
            const conf = sg.confidence === null || sg.confidence === undefined ? null
              : caPct(caNum(sg.confidence) <= 1 ? caNum(sg.confidence) * 100 : sg.confidence);
            return `<li>${conf === null ? pill('Match', 'info') : pill(`${conf}% match`, conf >= 80 ? 'ok' : conf >= 50 ? 'warn' : 'danger')}
              <span class="tb-check-main"><strong>${escapeHtml(caText(sg.bill) || 'Bill')}</strong> · ${inr(sg.amount)}
              <small>${escapeHtml(caText(sg.reasons))}</small></span>
              ${decided ? '' : `<button type="button" class="btn-secondary tb-btn-sm" data-ca-alloc-approve="${idx}"${caDis()}>Approve</button>
              <button type="button" class="btn-secondary tb-btn-sm" data-ca-alloc-reject="${idx}"${caDis()}>Reject</button>`}</li>`;
          }).join('')}</ul>` : '<p class="text-dim-sm">No bill suggestions for this item — allocate manually in Tally.</p>'}
        </div>`;
      }).join('') || '<div class="tb-card"><p>No unallocated items.</p></div>'}`;
    const decide = (idx, decision) => {
      const ref = caState._alloc[idx] || {};
      caAction({ type: 'allocation_decision', id: ref.id, decision, bill: ref.bill },
        decision === 'approved' ? 'Allocation approved (record only — post in Tally)' : 'Suggestion rejected');
    };
    panel.querySelectorAll('[data-ca-alloc-approve]').forEach(b =>
      b.addEventListener('click', () => decide(Number(b.dataset.caAllocApprove), 'approved')));
    panel.querySelectorAll('[data-ca-alloc-reject]').forEach(b =>
      b.addEventListener('click', () => decide(Number(b.dataset.caAllocReject), 'rejected')));
  }

  function renderCaPbc() {
    const panel = document.getElementById('caPanelPbc');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const pbc = ws.pbc || {};
    const rows = caArr(pbc.rows);
    const sum = pbc.summary || {};
    const statuses = [...new Set(rows.map(r => r.status).filter(Boolean).map(String))];
    panel.innerHTML = `
      <div class="tb-card"><div class="tb-kpi-row">
        <div><strong>${sum.open ?? (ws.summary || {}).pbc_open ?? rows.length}</strong><br><span class="text-dim-sm">PBC items open</span></div>
        <div><strong>${sum.overdue ?? (ws.summary || {}).pbc_overdue ?? 0}</strong><br><span class="text-dim-sm">Overdue</span></div>
        <div><strong>${rows.length}</strong><br><span class="text-dim-sm">Total requested</span></div>
      </div></div>
      <div class="tb-card"><div class="tb-table-wrap"><table class="tb-table">
        <caption class="tb-sr">Provided-by-client (PBC) request list</caption>
        <thead><tr><th scope="col">Area / Clause</th><th scope="col">Item requested</th><th scope="col">Owner</th><th scope="col">Due</th><th scope="col">Status</th><th scope="col">Evidence</th></tr></thead>
        <tbody>${rows.map((r, i) => `<tr>
          <td>${escapeHtml(titleCase(r.area || '—'))}<br><span class="text-dim-sm">${escapeHtml(r.clause || '')}</span></td>
          <td><strong>${escapeHtml(r.item || '—')}</strong>${r.overdue ? ' ' + pill('Overdue', 'danger') : ''}</td>
          <td>${escapeHtml(r.owner || '—')}</td>
          <td>${fmtDate(r.due_date)}</td>
          <td><select data-ca-pbc="${i}" aria-label="PBC status for ${escapeHtml(r.item || 'item')}"${caDis()}>
            ${caOptions(r.status, ['pending', 'requested', 'received', 'reviewed', 'accepted', 'overdue', 'not_applicable'], statuses)}
          </select></td>
          <td>${escapeHtml(caText(r.evidence) || '—')}</td></tr>`).join('')
          || '<tr><td colspan="6" class="text-center p-5">No PBC items.</td></tr>'}</tbody>
      </table></div></div>`;
    panel.querySelectorAll('[data-ca-pbc]').forEach(sel => sel.addEventListener('change', () => {
      const r = rows[Number(sel.dataset.caPbc)] || {};
      caAction({ type: 'pbc_status', item: r.item, status: sel.value }, 'PBC status recorded');
    }));
  }

  function renderCaClauses() {
    const panel = document.getElementById('caPanelClauses');
    const ws = caState.ws;
    if (!panel || !ws) return;
    const rows = caArr(ws.clauses);
    const statuses = [...new Set(rows.map(r => r.status).filter(Boolean).map(String))];
    panel.innerHTML = `
      <div class="tb-card"><p class="text-dim-sm">Tax-audit clause readiness (screening) — applicability and reporting stay with the signing CA. Nothing is filed automatically.</p></div>
      <div class="tb-card"><div class="tb-table-wrap"><table class="tb-table">
        <caption class="tb-sr">Tax-audit clauses, applicability and evidence</caption>
        <thead><tr><th scope="col">Clause</th><th scope="col">Reporting area</th><th scope="col">Applicable</th><th scope="col">Status</th><th scope="col" class="tb-num">Amount</th><th scope="col">Evidence</th></tr></thead>
        <tbody>${rows.map((r, i) => `<tr>
          <td><strong>${escapeHtml(r.clause || '—')}</strong></td>
          <td>${escapeHtml(r.label || '—')}</td>
          <td>${r.applicable === false || /^(no|false|not)/i.test(String(r.applicable)) ? pill('Not applicable', 'info') : pill('Applicable', 'warn')}</td>
          <td><select data-ca-clause="${i}" aria-label="Clause ${escapeHtml(r.clause || '')} status"${caDis()}>
            ${caOptions(r.status, ['pending', 'in_progress', 'done', 'blocked', 'not_applicable'], statuses)}
          </select></td>
          <td class="tb-num">${r.amount === null || r.amount === undefined ? '—' : inr(r.amount)}</td>
          <td>${escapeHtml(caText(r.evidence) || '—')}</td></tr>`).join('')
          || '<tr><td colspan="6" class="text-center p-5">No clauses tracked for this entity type.</td></tr>'}</tbody>
      </table></div></div>`;
    panel.querySelectorAll('[data-ca-clause]').forEach(sel => sel.addEventListener('change', () => {
      const r = rows[Number(sel.dataset.caClause)] || {};
      caAction({ type: 'clause_status', clause: r.clause, status: sel.value }, 'Clause status recorded');
    }));
  }

  function initPhase5Ui() {
    const bind = (id, ev, fn) => { const n = document.getElementById(id); if (n) n.addEventListener(ev, fn); };
    ['btnCaDemo', 'btnCaDemo2', 'btnCloseAuditDemo', 'btnCloseAuditDemo2'].forEach(id => bind(id, 'click', caLoadDemo));
    ['btnCaExport', 'btnCloseAuditExport'].forEach(id => bind(id, 'click', caExport));
    const onClient = async (e) => {
      const fys = caState.list.filter(w => w.client === e.target.value).map(w => String(w.fy)).sort().reverse();
      caState.selectedConf = null;
      try { await fetchCaWorkspace(e.target.value, fys[0]); } catch (err) { showToast(err.message, 'error'); }
    };
    const onFy = async (e) => {
      const clientSel = caEl('caClientSelect', 'closeAuditClientSelect');
      caState.selectedConf = null;
      try { await fetchCaWorkspace(clientSel ? clientSel.value : undefined, e.target.value); }
      catch (err) { showToast(err.message, 'error'); }
    };
    bind('caClientSelect', 'change', onClient); bind('closeAuditClientSelect', 'change', onClient);
    bind('caFySelect', 'change', onFy); bind('closeAuditFySelect', 'change', onFy);
    document.querySelectorAll('[data-ca-tab]').forEach(t => t.addEventListener('click', () => {
      caState.tab = caNormTab(t.dataset.caTab); renderCloseAudit();
    }));
    renderHomeQuickActions();
  }

  // ==========================================================================
  // PHASE 6 UI: Export Desk (shipments, incentives/refunds, RFD deficiencies,
  // realization/e-BRC, EPCG/AA obligations)
  // API: POST /api/phase6/{demo,workspaces,workspace,action,export,import/csv}
  // Screening/working papers only. Nothing is filed, submitted or sent;
  // actions only record human decisions, drafts need human review.
  // ==========================================================================
  const EX_PANELS = [['Overview', 'overview'], ['Shipments', 'shipments'],
    ['Incentives', 'incentives'], ['Rfd', 'rfd'], ['Realization', 'realization'],
    ['Obligations', 'obligations']];
  const EX_STUCK_CATS = [
    ['incentives', 'Incentives', 'text-teal-500'], ['refunds', 'Refunds', 'text-sky-500'],
    ['realization', 'Realization', 'text-rose-400'], ['scrip_expiring', 'Scrip expiring', 'text-amber-400'],
    ['obligations', 'Obligations', 'text-violet-400'],
  ];
  const EX_AGE_COLORS = ['text-emerald-400', 'text-teal-500', 'text-amber-400', 'text-orange-400', 'text-rose-400', 'text-rose-600'];

  function exScore(ws) {
    if (!ws) return null;
    const v = (ws.readiness || {}).score ?? ws.readiness_score;
    return (v === null || v === undefined || v === '') ? null : caPct(v);
  }
  function exBlocked(ws) {
    if (!ws) return false;
    if ((ws.readiness || {}).blocked !== undefined) return Boolean(ws.readiness.blocked);
    return (ws.readiness || {}).status === 'blocked' ||
      caArr((ws.readiness || {}).blockers).length > 0;
  }
  function exRows(section) {
    const ws = exState.ws;
    if (!ws) return [];
    const sec = ws[section];
    if (Array.isArray(sec)) return sec;
    return caArr(sec && sec.rows);
  }
  function exSecSummary(section) {
    const ws = exState.ws;
    const sec = ws && ws[section];
    return (sec && !Array.isArray(sec) && sec.summary) || {};
  }
  function exPill(st) {
    const v = String(st || '').toLowerCase();
    const kind = /credited|realized|realised|issued|fulfilled|accepted|closed|done|ready|matched|filed|egm|leo|complete|utilised|utilized|approved|paid/.test(v) ? 'ok'
      : /overdue|expired|blocked|reject|deficiency|mismatch|missing|caution|critical|error|shortfall/.test(v) ? 'danger'
      : /pending|open|expected|claimed|watch|due|partial|draft|in_progress|expiring|requested|outstanding|warn/.test(v) ? 'warn' : 'info';
    return pill(st ? titleCase(st) : '—', kind);
  }
  function exUrgencyPill(u) {
    const v = String(u || '').toLowerCase();
    return pill(u ? titleCase(u) : '—',
      (v === 'critical' || v === 'overdue') ? 'danger'
        : (v === 'high' || v === 'due_7') ? 'warn'
        : (v === 'medium' || v === 'due_30') ? 'info' : '');
  }
  function exFlags(flags) {
    const list = caArr(flags).map(caText).filter(Boolean);
    return list.length
      ? list.map(f => pill(titleCase(f),
          /overdue|expired|missing|mismatch|caution|deficiency|blocked/.test(f.toLowerCase()) ? 'danger' : 'warn')).join(' ')
      : '<span class="text-dim-sm">—</span>';
  }
  function exDaysPill(days, overdueLabel) {
    if (days === null || days === undefined || days === '') return '';
    const d = caNum(days);
    if (d < 0) return pill(`${Math.abs(d)}d ${overdueLabel || 'overdue'}`, 'danger');
    if (d === 0) return pill('Due today', 'warn');
    return pill(`${d}d left`, d <= 30 ? 'warn' : 'info');
  }
  function exSchemeLabel(sc) {
    const map = { rodtep: 'RoDTEP', rosctl: 'RoSCTL', drawback: 'Duty Drawback',
      igst_refund: 'IGST refund', lut: 'LUT', epcg: 'EPCG', meis: 'MEIS', seis: 'SEIS' };
    return map[String(sc || '').toLowerCase()] || titleCase(sc || 'Incentive');
  }
  function exKeyOf(r, fallback) {
    return String((r && (r.id ?? r.key ?? r.ref ?? r.arn ?? r.invoice_no)) ?? fallback ?? '');
  }
  function exWsFrom(json, client, fy, iec) {
    if (!json || typeof json !== 'object') return null;
    if (json.workspace && typeof json.workspace === 'object') return json.workspace;
    const list = caArr(json.workspaces);
    if (list.length) {
      return list.find(w => (!client || w.client === client) &&
        (!fy || String(w.fy) === String(fy)) &&
        (!iec || String(w.iec || '') === String(iec))) || list[0];
    }
    return (json.client || json.readiness || json.summary) ? json : null;
  }
  function exIsEvaluated(ws) {
    return Boolean(ws && (ws.shipments || ws.checklist || ws.exceptions || ws.incentives));
  }

  async function loadExportDesk(force) {
    if (exState.loaded && !force) { renderExportDesk(); return; }
    if (exState.loading) return;
    exState.loading = true;
    try {
      const list = await p2Post('/api/phase6/workspaces', {});
      exState.list = caArr(list.workspaces);
      exState.loaded = true;
      if (!exState.list.length) { exState.ws = null; renderExportDesk(); return; }
      const cur = exState.ws;
      const pick = (cur && exState.list.find(w => w.client === cur.client &&
          String(w.fy) === String(cur.fy) && String(w.iec || '') === String(cur.iec || '')))
        || exState.list.find(w => exBlocked(w)) || exState.list[0];
      if (exIsEvaluated(pick) && !force) { exState.ws = pick; renderExportDesk(); return; }
      await fetchExWorkspace(pick.client, pick.fy, pick.iec);
    } catch (err) {
      exState.loaded = true;
      showToast(`Couldn't load Export Desk: ${err.message}`, 'error');
      exState.ws = null; renderExportDesk();
    } finally { exState.loading = false; }
  }

  async function fetchExWorkspace(client, fy, iec) {
    const json = await p2Post('/api/phase6/workspace', { client, fy, iec });
    exState.ws = exWsFrom(json, client, fy, iec);
    if (exState.ws && !exState.list.some(w => w.client === exState.ws.client &&
        String(w.fy) === String(exState.ws.fy) &&
        String(w.iec || '') === String(exState.ws.iec || ''))) {
      exState.list = [...exState.list,
        { client: exState.ws.client, fy: exState.ws.fy, fy_label: exState.ws.fy_label, iec: exState.ws.iec }];
    }
    renderExportDesk();
  }

  async function exLoadDemo() {
    try {
      const json = await p2Post('/api/phase6/demo', {});
      const list = await p2Post('/api/phase6/workspaces', {}).catch(() => ({ workspaces: [] }));
      exState.list = caArr(list.workspaces);
      exState.loaded = true;
      exState.ws = exWsFrom(json) || (exState.list.length ? exWsFrom(list) : null);
      exState.sel = {};
      if (exState.ws && !exIsEvaluated(exState.ws)) {
        await fetchExWorkspace(exState.ws.client, exState.ws.fy, exState.ws.iec);
      } else if (!exState.ws && exState.list.length) {
        await fetchExWorkspace(exState.list[0].client, exState.list[0].fy, exState.list[0].iec);
      } else renderExportDesk();
      showToast('Sample export desk loaded (invented names, IECs and amounts)', 'success');
    } catch (err) { showToast(err.message, 'error'); }
  }

  async function exAction(action, okMsg) {
    const ws = exState.ws;
    if (!ws) { showToast('Load an export workspace first.', 'error'); return; }
    try {
      const json = await p2Post('/api/phase6/action', {
        action: { client: ws.client, fy: ws.fy, iec: ws.iec, ...action },
      });
      const next = exWsFrom(json, ws.client, ws.fy, ws.iec);
      if (next && exIsEvaluated(next)) { exState.ws = next; renderExportDesk(); }
      else await fetchExWorkspace(ws.client, ws.fy, ws.iec);
      showToast(okMsg || 'Recorded', 'success');
    } catch (err) { showToast(err.message, 'error'); renderExportDesk(); }
  }

  async function exExport() {
    const ws = exState.ws;
    if (!ws) { showToast('Load an export workspace first, then export.', 'error'); return; }
    const sel = document.getElementById('exExportWhat');
    const what = (sel && sel.value) || 'export_pack_json';
    try {
      const json = await p2Post('/api/phase6/export',
        { what, client: ws.client, fy: ws.fy, iec: ws.iec });
      const content = json.content !== undefined ? json.content
        : (json.csv !== undefined ? json.csv : JSON.stringify(json.json || json, null, 2));
      const blob = new Blob([typeof content === 'string' ? content : JSON.stringify(content, null, 2)],
        { type: json.content_type || 'application/octet-stream' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = json.filename || 'export_desk_export';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
      showToast(`Exported ${a.download}`, 'success');
    } catch (err) { showToast(err.message, 'error'); }
  }

  function renderExSelectors() {
    const clientSel = document.getElementById('exClientSelect');
    const fySel = document.getElementById('exFySelect');
    const iecSel = document.getElementById('exIecSelect');
    const clients = [...new Set(exState.list.map(w => w.client).filter(Boolean))];
    const curClient = exState.ws ? exState.ws.client : clients[0];
    if (clientSel) {
      clientSel.innerHTML = clients.length
        ? clients.map(c => `<option value="${escapeHtml(c)}"${c === curClient ? ' selected' : ''}>${escapeHtml(c)}</option>`).join('')
        : '<option value="">No client yet</option>';
    }
    const fyRows = exState.list.filter(w => w.client === curClient);
    const fys = [...new Set(fyRows.map(w => String(w.fy)).filter(Boolean))].sort().reverse();
    const curFy = exState.ws ? String(exState.ws.fy) : fys[0];
    if (fySel) {
      fySel.innerHTML = fys.length
        ? fys.map(f => {
            const lbl = (fyRows.find(w => String(w.fy) === f) || {}).fy_label;
            return `<option value="${escapeHtml(f)}"${f === curFy ? ' selected' : ''}>${escapeHtml(lbl || ('FY ' + f))}</option>`;
          }).join('')
        : '<option value="">—</option>';
    }
    const iecs = [...new Set(exState.list
      .filter(w => w.client === curClient && String(w.fy) === String(curFy))
      .map(w => String(w.iec || '')).filter(Boolean))];
    const curIec = exState.ws ? String(exState.ws.iec || '') : iecs[0];
    if (iecSel) {
      iecSel.innerHTML = iecs.length
        ? iecs.map(i => `<option value="${escapeHtml(i)}"${i === curIec ? ' selected' : ''}>${escapeHtml(i)}</option>`).join('')
        : '<option value="">—</option>';
    }
    const meta = document.getElementById('exWsMeta');
    if (meta) {
      const ws = exState.ws;
      meta.textContent = ws ? [
        ws.iec ? `IEC ${ws.iec}` : '',
        caArr(ws.gstins).length ? `GSTIN ${caArr(ws.gstins).join(', ')}` : '',
        ws.ad_bank ? `AD bank ${ws.ad_bank}${ws.ad_branch ? ' · ' + ws.ad_branch : ''}${ws.ad_code ? ' · AD code ' + ws.ad_code : ''}` : '',
        ws.cha ? `CHA ${caText(ws.cha)}` : '',
        ws.as_of ? `as of ${fmtDate(ws.as_of)}` : '',
      ].filter(Boolean).join(' · ') : '';
    }
  }

  function renderExportDesk() {
    renderExSelectors();
    const empty = document.getElementById('exEmpty');
    const body = document.getElementById('exBody');
    if (!exState.ws) {
      if (empty) empty.classList.remove('hidden');
      if (body) body.classList.add('hidden');
      return;
    }
    if (empty) empty.classList.add('hidden');
    if (body) body.classList.remove('hidden');
    if (!EX_PANELS.some(([, k]) => k === exState.tab)) exState.tab = 'overview';
    document.querySelectorAll('[data-ex-tab]').forEach(t => {
      const on = t.dataset.exTab === exState.tab;
      t.classList.toggle('active', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    EX_PANELS.forEach(([name, tab]) => {
      const p = document.getElementById('exPanel' + name);
      if (p) p.classList.toggle('hidden', tab !== exState.tab);
    });
    renderExOverview(); renderExShipments(); renderExIncentives();
    renderExRfd(); renderExRealization(); renderExObligations();
  }

  // Chart values are data attributes of SVG geometry. The colors come
  // from Tailwind and are shared with the accompanying text legend.
  function chartBar(percent, color = 'text-teal-600 dark:text-teal-300') {
    return `<svg class="block h-full w-full ${color}" aria-hidden="true">
      <rect width="${caPct(percent)}%" height="100%" fill="currentColor" rx="4"/></svg>`;
  }

  function ringSegment(start, percent, color) {
    return `<circle cx="50" cy="50" r="44" pathLength="100" class="${color}"
      fill="none" stroke="currentColor" stroke-width="11"
      stroke-dasharray="${percent} 100" stroke-dashoffset="${-start}"/>`;
  }

  function chartRing(segments) {
    return `<svg viewBox="0 0 100 100" class="absolute inset-0 size-full -rotate-90" aria-hidden="true">
      ${ringSegment(0, 100, 'text-zinc-400/25')}${segments}</svg>`;
  }

  function readinessRing(label, score) {
    return `<span class="relative grid size-24 shrink-0 place-items-center" role="img" aria-label="${label} readiness ${score}%">
      ${chartRing(ringSegment(0, caPct(score), 'text-teal-400'))}
      <span class="font-semibold tabular-nums">${score}%</span></span>`;
  }

  function exAgeingBars(buckets) {
    const rows = caArr(buckets);
    if (!rows.length) return '<p class="text-dim-sm">No ageing buckets yet.</p>';
    const max = Math.max(1, ...rows.map(b => caNum(b.amount)));
    return `<div class="ex-bars" role="img" aria-label="Realization ageing: ${escapeHtml(rows.map(b => `${b.label || ''} ${inr(b.amount)}`).join(', '))}">` +
      rows.map((b, i) => `
        <div class="ex-bar-row">
          <span class="ex-bar-label">${escapeHtml(b.label || '—')}</span>
          <span class="ex-bar-track">${chartBar(caNum(b.amount) / max * 100, EX_AGE_COLORS[Math.min(i, EX_AGE_COLORS.length - 1)])}</span>
          <span class="ex-bar-amt"><strong>${inr(b.amount)}</strong> <span class="text-dim-sm">(${b.count || 0})</span></span>
        </div>`).join('') + '</div>';
  }

  function exDonut(byCat, total) {
    const cats = EX_STUCK_CATS.map(([key, label, color]) =>
      ({ key, label, color, amount: caNum((byCat || {})[key]) }));
    const extra = Object.keys(byCat || {}).filter(k => !EX_STUCK_CATS.some(([key]) => key === k));
    extra.forEach((k, i) => cats.push({ key: k, label: titleCase(k),
      color: EX_AGE_COLORS[i % EX_AGE_COLORS.length], amount: caNum(byCat[k]) }));
    const sum = cats.reduce((a, c) => a + c.amount, 0);
    const denom = sum > 0 ? sum : 1;
    let acc = 0;
    const segments = cats.filter(c => c.amount > 0).map(c => {
      const from = acc / denom * 100; acc += c.amount;
      return ringSegment(from, c.amount / denom * 100, c.color);
    });
    return `<div class="ex-donut-wrap">
      <div class="relative grid size-36 shrink-0 place-items-center max-sm:mx-auto" role="img"
        aria-label="Stuck money by category: ${escapeHtml(cats.map(c => `${c.label} ${inr(c.amount)}`).join(', '))}">
        ${chartRing(segments.join(''))}
        <span class="ex-donut-centre"><strong>${inr(total ?? sum)}</strong><small>stuck</small></span>
      </div>
      <ul class="ex-legend">${cats.map(c => `
        <li><span class="ex-dot bg-current ${c.color}" aria-hidden="true"></span>
          <span class="ex-legend-label">${escapeHtml(c.label)}</span>
          <strong>${inr(c.amount)}</strong>
          <span class="text-dim-sm">${sum ? Math.round(c.amount / sum * 100) : 0}%</span></li>`).join('')}
      </ul></div>`;
  }

  function exDraftBlock(idPrefix, label, draft) {
    if (!draft) return `<p class="text-dim-sm">No ${escapeHtml(label.toLowerCase())} draft for this row.</p>`;
    return `<h3>${escapeHtml(label)} draft (review, then send it yourself)</h3>
      <textarea class="tb-draft" id="${idPrefix}Draft" rows="8" aria-label="${escapeHtml(label)} draft">${escapeHtml(draft)}</textarea>
      <div class="tb-toolbar tb-approve">
        <label><input type="checkbox" id="${idPrefix}Approve"> I reviewed this draft</label>
        <button type="button" class="btn-secondary tb-btn-sm" id="btn${idPrefix}Copy" disabled>Copy draft</button>
        <span class="text-dim-sm">TallyBridge sends nothing.</span>
      </div>`;
  }
  function exBindDraft(root, idPrefix, okMsg) {
    const approve = root.querySelector('#' + idPrefix + 'Approve');
    const copy = root.querySelector('#btn' + idPrefix + 'Copy');
    if (approve && copy) approve.addEventListener('change', () => { copy.disabled = !approve.checked; });
    if (copy) copy.addEventListener('click', () => {
      const ta = root.querySelector('#' + idPrefix + 'Draft');
      if (ta) copyText(ta.value, okMsg || 'Draft copied');
    });
  }
  function exStatusSaveHtml(idPrefix, label, current, defaults, allValues) {
    return `<div class="tb-toolbar">
      <label class="tb-field"><span>${escapeHtml(label)} (record only)</span>
        <select id="${idPrefix}Status" aria-label="${escapeHtml(label)}">${caOptions(current, defaults, allValues)}</select></label>
      <label class="tb-field"><span>Note</span>
        <input type="text" id="${idPrefix}Note" placeholder="Evidence / reference" aria-label="Status note"></label>
      <button type="button" class="btn-secondary" id="btn${idPrefix}Save">Save status</button>
    </div>`;
  }
  function exBindStatusSave(root, idPrefix, type, id, okMsg) {
    const save = root.querySelector('#btn' + idPrefix + 'Save');
    if (!save) return;
    save.addEventListener('click', () => {
      const sel = root.querySelector('#' + idPrefix + 'Status');
      const note = root.querySelector('#' + idPrefix + 'Note');
      exAction({ type, id, status: sel ? sel.value : '',
        note: note ? note.value.trim() : '' }, okMsg);
    });
  }

  function renderExOverview() {
    const panel = document.getElementById('exPanelOverview');
    const ws = exState.ws;
    if (!panel || !ws) return;
    const r = ws.readiness || {};
    const s = ws.summary || {};
    const score = exScore(ws) ?? 0;
    const checklist = caArr(ws.checklist);
    const blockers = caArr(r.blockers);
    const warnings = caArr(r.warnings);
    const signoff = ws.signoff || {};
    const trail = caArr(ws.audit_trail);
    const exceptions = [...caArr(ws.exceptions)]
      .sort((a, b) => caNum(b.score) - caNum(a.score));
    const buckets = caArr((ws.realization || {}).ageing_buckets);
    const kpi = (val, label) =>
      `<div><strong>${escapeHtml(val)}</strong><br><span class="text-dim-sm">${escapeHtml(label)}</span></div>`;
    panel.innerHTML = `
      <div class="tb-card ex-hero">
        <div class="ex-hero-main">
          <p class="tb-hero-eyebrow">${escapeHtml(ws.client || 'Exporter')} &middot; ${escapeHtml(ws.fy_label || ('FY ' + (ws.fy || '')))}${ws.iec ? ' &middot; IEC ' + escapeHtml(ws.iec) : ''}</p>
          <p class="ex-hero-amount">${inr(s.stuck_total)}</p>
          <p class="ex-hero-sub">stuck across incentives, refunds and unrealised export proceeds (expiring scrips and export obligations tracked separately below)
            &middot; ${s.exceptions_open || 0} exceptions open (${s.exceptions_overdue || 0} overdue)
            &middot; ${s.shipments_open || 0} of ${s.shipments_total || 0} shipments open. Nothing is filed or sent automatically.</p>
          <div class="ex-hero-pills">${exBlocked(ws) ? pill('Blocked', 'danger') : pill('Not blocked', 'ok')}
            ${r.status && !exBlocked(ws) ? exPill(r.status) : ''}
            ${signoff.complete || s.signoff_complete ? pill('Sign-off complete', 'ok') : pill('Sign-off pending', 'warn')}</div>
        </div>
        <div class="ex-hero-ring">
          ${readinessRing('Export', score)}
          <span class="ex-hero-ring-label">Export readiness</span>
          <div class="tb-progress" role="progressbar" aria-valuenow="${score}" aria-valuemin="0"
            aria-valuemax="100" aria-label="Export readiness">${chartBar(score)}</div>
        </div>
      </div>
      <div class="tb-card"><div class="tb-kpi-row">
        ${kpi(inr(s.stuck_total), 'Total stuck')}
        ${kpi(inr(s.realization_overdue_amount), `Realization overdue (${inr(s.realization_open_amount)} open)`)}
        ${kpi(inr(s.incentives_stuck), 'Incentives stuck')}
        ${kpi(inr(s.scrip_expiring_amount), 'Scrip expiring / expired')}
        ${kpi(`${s.exceptions_open || 0} (${s.exceptions_overdue || 0} overdue)`, 'Exceptions open')}
        ${kpi(`${score}%`, 'Readiness')}
        ${kpi(String(s.ebrc_pending || 0), 'e-BRC pending')}
        ${kpi(String(s.rfd_deficiency_open || 0), 'RFD deficiencies open')}
        ${kpi(String(s.obligations_open || 0), 'Obligations open')}
      </div></div>
      <div class="tb-two-col">
        <div class="tb-card">
          <div class="tb-card-head"><h2>Stuck by category</h2></div>
          ${exDonut(s.stuck_by_category || {}, s.stuck_total)}
        </div>
        <div class="tb-card">
          <div class="tb-card-head"><h2>Realization ageing</h2>
            <button type="button" class="btn-secondary tb-btn-sm" data-ex-goto="realization">Open realization</button></div>
          ${exAgeingBars(buckets)}
        </div>
      </div>
      <div class="tb-card">
        <div class="tb-card-head"><h2>Exception queue</h2>
          <span class="tb-count">${exceptions.length} ranked by amount &times; deadline</span></div>
        <div class="tb-table-wrap"><table class="tb-table">
          <caption class="tb-sr">Ranked export exceptions</caption>
          <thead><tr><th scope="col">Exception</th><th scope="col" class="tb-num">Amount</th>
            <th scope="col">Due</th><th scope="col">Urgency</th><th scope="col">State</th>
            <th scope="col">Next action</th></tr></thead>
          <tbody>${exceptions.map(e => `<tr>
            <td><strong>${escapeHtml(e.title || titleCase(e.category || 'Exception'))}</strong>
              <br><span class="text-dim-sm">${escapeHtml(titleCase(e.category || ''))}${e.ref ? ' · ' + escapeHtml(caText(e.ref)) : ''}</span></td>
            <td class="tb-num"><strong>${inr(e.amount)}</strong></td>
            <td>${fmtDate(e.due_date)}<br>${exDaysPill(e.days_to_due)}</td>
            <td>${exUrgencyPill(e.urgency)}</td>
            <td>${exPill(e.state || e.status)}</td>
            <td>${escapeHtml(caText(e.next_action) || '—')}</td></tr>`).join('')
            || '<tr><td colspan="6" class="text-center p-5">No open exceptions — this export desk is clear.</td></tr>'}
          </tbody></table></div>
      </div>
      <div class="tb-two-col">
        <div class="tb-card">
          <div class="tb-card-head"><h2>Readiness</h2>
            <span class="tb-count">${checklist.filter(i => i.done).length} of ${checklist.length} checklist done</span></div>
          ${blockers.length ? `<h3>Blockers</h3><ul class="tb-check-rows">${blockers.map(b =>
            `<li>${pill('Blocker', 'danger')}<span class="tb-check-main">${escapeHtml(caText(b))}</span></li>`).join('')}</ul>`
            : '<p>No blockers recorded.</p>'}
          ${warnings.length ? `<h3 class="mt-3">Warnings</h3><ul class="tb-check-rows">${warnings.map(w =>
            `<li>${pill('Warning', 'warn')}<span class="tb-check-main">${escapeHtml(caText(w))}</span></li>`).join('')}</ul>` : ''}
          <h3 class="mt-3.5">Export checklist</h3>
          <ul class="tb-check-rows">${checklist.map(i => `
            <li>${pill(i.done ? 'Done' : 'Pending', i.done ? 'ok' : 'warn')}
              <span class="tb-check-main"><label><input type="checkbox" data-ex-check="${escapeHtml(i.key || '')}"${i.done ? ' checked' : ''}> ${escapeHtml(i.label || i.key || '')}</label>
              <small>${[i.area ? titleCase(i.area) : '', i.blocking ? 'blocking' : '',
                i.done_source ? i.done_source : '', i.owner || '',
                i.due_date ? 'due ' + fmtDate(i.due_date) : ''].filter(Boolean).map(escapeHtml).join(' · ')}</small></span></li>`).join('')
            || '<li>No checklist items.</li>'}</ul>
        </div>
        <div>
          <div class="tb-card">
            <div class="tb-card-head"><h2>Sign-off</h2>
              ${signoff.complete || s.signoff_complete ? pill('Complete', 'ok') : pill('Pending', 'warn')}</div>
            ${['preparer', 'reviewer'].map(role => `
              <div class="tb-toolbar">
                <span><strong>${titleCase(role)}:</strong> ${escapeHtml(caPerson(signoff[role]) || 'not signed off')}</span>
                <label class="tb-field"><span>${titleCase(role)} name</span>
                  <input type="text" id="exSignoff${titleCase(role)}Name" placeholder="Name (record only)"
                    aria-label="${titleCase(role)} sign-off name"></label>
                <button type="button" class="btn-secondary tb-btn-sm" data-ex-signoff="${role}">Record ${role} sign-off</button>
              </div>`).join('')}
            ${ws.disclaimer ? `<p class="text-dim-sm">${escapeHtml(ws.disclaimer)}</p>` : ''}
          </div>
          <div class="tb-card">
            <div class="tb-card-head"><h2>Audit trail</h2>
              <span class="tb-count">${trail.length} entr${trail.length === 1 ? 'y' : 'ies'}</span></div>
            <ul class="tb-check-rows">${[...trail].reverse().slice(0, 12).map(e => `
              <li>${pill(titleCase(e.action || e.type || 'action'), 'info')}
                <span class="tb-check-main">${escapeHtml(caText(e.detail || e.note || e.details))}
                <small>${escapeHtml(e.ts ? fmtDate(e.ts) + (String(e.ts).includes('T') ? ' ' + String(e.ts).slice(11, 16) : '')
                  : (e.at ? fmtDDMMYYYYTime(new Date(caNum(e.at) * 1000)) : ''))}${e.by ? ' · ' + escapeHtml(caText(e.by)) : ''}</small></span></li>`).join('')
              || '<li>No actions recorded yet.</li>'}</ul>
          </div>
        </div>
      </div>`;
    panel.querySelectorAll('[data-ex-check]').forEach(box => box.addEventListener('change', () =>
      exAction({ type: 'checklist', key: box.dataset.exCheck, done: box.checked },
        'Checklist updated')));
    panel.querySelectorAll('[data-ex-signoff]').forEach(btn => btn.addEventListener('click', () => {
      const role = btn.dataset.exSignoff;
      const input = document.getElementById('exSignoff' + titleCase(role) + 'Name');
      const name = input ? input.value.trim() : '';
      if (!name) { showToast(`Enter the ${role} name first.`, 'error'); if (input) input.focus(); return; }
      exAction({ type: 'signoff', role, name }, `${titleCase(role)} sign-off recorded`);
    }));
    panel.querySelectorAll('[data-ex-goto]').forEach(btn => btn.addEventListener('click', () => {
      exState.tab = btn.dataset.exGoto; renderExportDesk();
    }));
  }

  function exFilterSelect(id, values, current, allLabel) {
    const sel = document.getElementById(id);
    if (!sel) return;
    sel.innerHTML = `<option value="">${escapeHtml(allLabel)}</option>` +
      values.map(v => `<option value="${escapeHtml(v)}"${v === current ? ' selected' : ''}>${escapeHtml(titleCase(v))}</option>`).join('');
  }
  function exTable(caption, heads, bodyHtml, cols) {
    return `<div class="tb-card"><div class="tb-table-wrap"><table class="tb-table">
      <caption class="tb-sr">${escapeHtml(caption)}</caption>
      <thead><tr>${heads.map(h =>
        `<th scope="col"${h.num ? ' class="tb-num"' : ''}>${escapeHtml(h.label)}</th>`).join('')}</tr></thead>
      <tbody>${bodyHtml || `<tr><td colspan="${cols}" class="text-center p-5">No rows match this search/filter.</td></tr>`}</tbody>
      </table></div></div>`;
  }
  function exBindRowDetail(root, attr, selKey, renderDetail) {
    root.querySelectorAll('[' + attr + ']').forEach(node => {
      node.addEventListener('click', (e) => {
        if (e.target.closest('select,input,textarea,a')) return;
        exState.sel[selKey] = node.getAttribute(attr);
        renderDetail();
        root.querySelectorAll('tr[' + attr + ']').forEach(tr =>
          tr.classList.toggle('ex-row-selected', tr.getAttribute(attr) === exState.sel[selKey]));
        const d = document.getElementById(renderDetail.detailId);
        if (d) d.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' });
      });
    });
  }

  function renderExShipments() {
    const rows = exRows('shipments');
    const sum = exSecSummary('shipments');
    const states = [...new Set(rows.map(r => r.state || r.status).filter(Boolean).map(String))];
    exFilterSelect('exShipState', states, exState.filter.shipState || '', 'All states');
    const q = String(exState.search.ship || '').toLowerCase();
    const shown = rows.filter(r =>
      (!exState.filter.shipState || String(r.state || r.status || '') === exState.filter.shipState) &&
      (!q || [r.invoice_no, r.shipping_bill_no, r.buyer, r.country, r.port,
        caArr(r.schemes).join(' ')].join(' ').toLowerCase().includes(q)));
    const count = document.getElementById('exShipCount');
    if (count) count.textContent = `${shown.length} of ${rows.length} shipments · ${sum.open ?? (exState.ws.summary || {}).shipments_open ?? 0} open`;
    const summaryEl = document.getElementById('exShipSummary');
    if (summaryEl) summaryEl.innerHTML = `<div class="tb-card"><div class="tb-kpi-row">
      <div><strong>${rows.length}</strong><br><span class="text-dim-sm">Shipments</span></div>
      <div><strong>${inr(sum.fob_total ?? rows.reduce((a, r) => a + caNum(r.fob_inr), 0))}</strong><br><span class="text-dim-sm">FOB value</span></div>
      <div><strong>${inr(sum.igst_total ?? sum.igst_paid_total ?? rows.reduce((a, r) => a + caNum(r.igst_paid), 0))}</strong><br><span class="text-dim-sm">IGST paid</span></div>
      <div><strong>${sum.mismatch_rows ?? sum.mismatches ?? rows.reduce((a, r) => a + caArr(r.mismatches).length, 0)}</strong><br><span class="text-dim-sm">Mismatches</span></div>
      </div></div>`;
    const tableEl = document.getElementById('exShipTable');
    if (!tableEl) return;
    tableEl.innerHTML = exTable('Shipments — select a row for documents, mismatches and timeline',
      [{ label: 'Invoice / Buyer' }, { label: 'Shipping bill / Port' }, { label: 'LEO / EGM' },
       { label: 'FOB', num: true }, { label: 'IGST paid', num: true }, { label: 'Schemes' },
       { label: 'State' }, { label: 'Mismatches' }, { label: 'Detail' }],
      shown.map((r, i) => {
        const key = exKeyOf(r, i);
        const mism = caArr(r.mismatches);
        return `<tr data-ex-ship="${escapeHtml(key)}" class="${key === exState.sel.ship ? 'ex-row-selected' : ''}">
          <td><strong>${escapeHtml(r.invoice_no || '—')}</strong><br><span class="text-dim-sm">${escapeHtml(r.buyer || '')}${r.country ? ' · ' + escapeHtml(r.country) : ''}${r.currency ? ' · ' + escapeHtml(r.currency) : ''}</span></td>
          <td><span class="tb-mono">${escapeHtml(r.shipping_bill_no || '—')}</span><br><span class="text-dim-sm">${escapeHtml(r.port || '')}</span></td>
          <td>${fmtDate(r.leo_date)}<br><span class="text-dim-sm">EGM ${fmtDate(r.egm_date)}</span></td>
          <td class="tb-num"><strong>${inr(r.fob_inr)}</strong></td>
          <td class="tb-num">${inr(r.igst_paid)}</td>
          <td>${caArr(r.schemes).map(sc => pill(exSchemeLabel(sc), 'info')).join(' ') || '<span class="text-dim-sm">—</span>'}</td>
          <td>${exPill(r.state || r.status)}</td>
          <td>${mism.length ? pill(`${mism.length} mismatch${mism.length === 1 ? '' : 'es'}`, 'danger') : pill('Clear', 'ok')}</td>
          <td><button type="button" class="btn-secondary tb-btn-sm" data-ex-ship="${escapeHtml(key)}"
            aria-label="Detail for shipment ${escapeHtml(r.invoice_no || key)}">Detail</button></td></tr>`;
      }).join(''), 9);
    renderExShipDetail();
    exBindRowDetail(tableEl, 'data-ex-ship', 'ship', renderExShipDetail);
  }
  renderExShipDetail.detailId = 'exShipDetail';
  function exDocRows(documents) {
    if (Array.isArray(documents)) return documents.map(d =>
      (d && typeof d === 'object')
        ? { label: d.label || d.name || d.document || d.type || 'Document',
            done: Boolean(d.done ?? d.have ?? d.received ??
              /have|received|done|filed|ok/i.test(String(d.status || ''))),
            note: d.note || d.status || '' }
        : { label: String(d), done: true, note: '' });
    if (documents && typeof documents === 'object') return Object.entries(documents).map(([k, v]) =>
      ({ label: titleCase(k), done: Boolean(v === true || (v && typeof v === 'object' && (v.done ?? v.have))),
         note: typeof v === 'string' ? v : '' }));
    return [];
  }
  function renderExShipDetail() {
    const box = document.getElementById('exShipDetail');
    if (!box || !exState.ws) return;
    const rows = exRows('shipments');
    const r = rows.find((x, i) => exKeyOf(x, i) === exState.sel.ship) || null;
    if (!r) {
      box.innerHTML = '<p class="text-dim-sm">Select Detail on a shipment for its document checklist, mismatches and timeline.</p>';
      return;
    }
    const docs = exDocRows(r.documents);
    const steps = [
      ['Invoice', r.invoice_date || r.date, r.invoice_no],
      ['Shipping bill', r.shipping_bill_date || r.sb_date, r.shipping_bill_no],
      ['LEO', r.leo_date, r.port],
      ['EGM', r.egm_date, r.egm_no],
    ];
    const statuses = [...new Set(rows.map(x => x.state || x.status).filter(Boolean).map(String))];
    box.innerHTML = `<div class="tb-card">
      <div class="tb-card-head"><h2>${escapeHtml(r.invoice_no || 'Shipment')} — ${escapeHtml(r.buyer || '')}</h2>${exPill(r.state || r.status)}</div>
      <p>FOB ${inr(r.fob_inr)}${r.currency ? ' · ' + escapeHtml(r.currency) : ''} · IGST paid ${inr(r.igst_paid)}
        · SB <span class="tb-mono">${escapeHtml(r.shipping_bill_no || '—')}</span> at ${escapeHtml(r.port || '—')}
        ${caArr(r.schemes).length ? ' · schemes ' + escapeHtml(caArr(r.schemes).map(exSchemeLabel).join(', ')) : ''}</p>
      <ol class="ex-timeline" aria-label="Shipment timeline">${steps.map(([label, date, ref]) => `
        <li class="${date ? 'done' : ''}"><span class="ex-timeline-dot" aria-hidden="true"></span>
          <strong>${escapeHtml(label)}</strong>
          <small>${date ? fmtDate(date) : 'pending'}${ref ? ' · ' + escapeHtml(caText(ref)) : ''}</small></li>`).join('')}
      </ol>
      <div class="tb-two-col">
        <div><h3>Documents</h3>
          <ul class="tb-check-rows">${docs.map(d => `
            <li>${pill(d.done ? 'Have' : 'Missing', d.done ? 'ok' : 'warn')}
              <span class="tb-check-main">${escapeHtml(d.label)}
              ${d.note ? `<small>${escapeHtml(caText(d.note))}</small>` : ''}</span></li>`).join('')
            || '<li>No document checklist recorded.</li>'}</ul></div>
        <div><h3>Mismatches &amp; flags</h3>
          <ul class="tb-check-rows">${caArr(r.mismatches).map(m =>
            `<li>${pill('Mismatch', 'danger')}<span class="tb-check-main">${escapeHtml(caText(m))}</span></li>`).join('')
            || '<li>No mismatches recorded.</li>'}</ul>
          <p class="mt-2">${exFlags(r.flags)}</p>
          ${r.next_action ? `<p><strong>Next action:</strong> ${escapeHtml(caText(r.next_action))}</p>` : ''}
        </div>
      </div>
      ${exStatusSaveHtml('exShip', 'Shipment status',
        ['draft', 'filed', 'leo', 'egm_filed', 'closed', 'cancelled'].includes(r.status) ? r.status : (r.state || r.status),
        ['draft', 'filed', 'leo', 'egm_filed', 'closed', 'cancelled'], [])}
    </div>`;
    exBindStatusSave(box, 'exShip', 'shipment_status', r.id ?? exState.sel.ship,
      'Shipment status recorded');
  }

  function renderExIncentives() {
    const rows = exRows('incentives');
    const sum = exSecSummary('incentives');
    const schemes = [...new Set(rows.map(r => r.scheme).filter(Boolean).map(String))];
    exFilterSelect('exIncScheme', schemes, exState.filter.incScheme || '', 'All schemes');
    const q = String(exState.search.inc || '').toLowerCase();
    const shown = rows.filter(r =>
      (!exState.filter.incScheme || String(r.scheme || '') === exState.filter.incScheme) &&
      (!q || [r.scheme, r.ref, r.scroll_no, r.arn, r.scrip_no, r.status]
        .join(' ').toLowerCase().includes(q)));
    const count = document.getElementById('exIncCount');
    if (count) count.textContent = `${shown.length} of ${rows.length} incentive rows · stuck ${inr(sum.stuck_total ?? (exState.ws.summary || {}).incentives_stuck)}`;
    const summaryEl = document.getElementById('exIncSummary');
    if (summaryEl) summaryEl.innerHTML = `<div class="tb-card"><div class="tb-kpi-row">
      <div><strong>${inr(sum.expected_total ?? rows.reduce((a, r) => a + caNum(r.expected_amount), 0))}</strong><br><span class="text-dim-sm">Expected</span></div>
      <div><strong>${inr(sum.credited_total ?? rows.reduce((a, r) => a + caNum(r.credited_amount), 0))}</strong><br><span class="text-dim-sm">Credited</span></div>
      <div><strong>${inr(sum.stuck_total ?? (exState.ws.summary || {}).incentives_stuck)}</strong><br><span class="text-dim-sm">Stuck</span></div>
      <div><strong>${inr(sum.scrip_expiring_amount ?? (exState.ws.summary || {}).scrip_expiring_amount)}</strong><br><span class="text-dim-sm">Scrip expiring / expired</span></div>
      </div></div>`;
    const tableEl = document.getElementById('exIncTable');
    if (!tableEl) return;
    tableEl.innerHTML = exTable('Incentives and refunds — select a row for detail and status',
      [{ label: 'Scheme / Ref' }, { label: 'Expected', num: true }, { label: 'Claimed', num: true },
       { label: 'Credited', num: true }, { label: 'Stuck', num: true }, { label: 'Status' },
       { label: 'Scrip expiry' }, { label: 'Detail' }],
      shown.map((r, i) => {
        const key = exKeyOf(r, i);
        const days = (r.days_to_expiry === null || r.days_to_expiry === undefined)
          ? null : caNum(r.days_to_expiry);
        const rowCls = days !== null && days < 0 ? 'ex-row-danger'
          : days !== null && days <= 30 ? 'ex-row-warn' : '';
        return `<tr data-ex-inc="${escapeHtml(key)}" class="${rowCls}${key === exState.sel.inc ? ' ex-row-selected' : ''}">
          <td><strong>${escapeHtml(exSchemeLabel(r.scheme))}</strong>
            <br><span class="text-dim-sm tb-mono">${escapeHtml(caText(r.ref || r.scroll_no || r.arn || r.scrip_no) || '—')}</span></td>
          <td class="tb-num">${r.expected_amount === null || r.expected_amount === undefined ? '—' : inr(r.expected_amount)}</td>
          <td class="tb-num">${r.claimed_amount === null || r.claimed_amount === undefined ? '—' : inr(r.claimed_amount)}</td>
          <td class="tb-num">${inr(r.credited_amount)}</td>
          <td class="tb-num"><strong>${inr(r.stuck_amount)}</strong></td>
          <td>${exPill(r.status)}</td>
          <td>${r.scrip_expiry ? fmtDate(r.scrip_expiry) : '<span class="text-dim-sm">—</span>'}
            ${days !== null ? '<br>' + exDaysPill(days, 'expired') : ''}</td>
          <td><button type="button" class="btn-secondary tb-btn-sm" data-ex-inc="${escapeHtml(key)}"
            aria-label="Detail for ${escapeHtml(exSchemeLabel(r.scheme))} ${escapeHtml(caText(r.ref))}">Detail</button></td></tr>`;
      }).join(''), 8);
    renderExIncDetail();
    exBindRowDetail(tableEl, 'data-ex-inc', 'inc', renderExIncDetail);
  }
  renderExIncDetail.detailId = 'exIncDetail';
  function renderExIncDetail() {
    const box = document.getElementById('exIncDetail');
    if (!box || !exState.ws) return;
    const rows = exRows('incentives');
    const r = rows.find((x, i) => exKeyOf(x, i) === exState.sel.inc) || null;
    if (!r) {
      box.innerHTML = '<p class="text-dim-sm">Select Detail on an incentive row for scroll / ARN / scrip references and status.</p>';
      return;
    }
    const statuses = [...new Set(rows.map(x => x.status).filter(Boolean).map(String))];
    box.innerHTML = `<div class="tb-card">
      <div class="tb-card-head"><h2>${escapeHtml(exSchemeLabel(r.scheme))} — ${escapeHtml(caText(r.ref) || '')}</h2>${exPill(r.status)}</div>
      <div class="tb-kpi-row">
        <div><strong>${r.expected_amount === null || r.expected_amount === undefined ? '—' : inr(r.expected_amount)}</strong><br><span class="text-dim-sm">Expected</span></div>
        <div><strong>${r.claimed_amount === null || r.claimed_amount === undefined ? '—' : inr(r.claimed_amount)}</strong><br><span class="text-dim-sm">Claimed</span></div>
        <div><strong>${inr(r.credited_amount)}</strong><br><span class="text-dim-sm">Credited</span></div>
        <div><strong>${inr(r.stuck_amount)}</strong><br><span class="text-dim-sm">Stuck${(r.ageing_days ?? r.age_days) !== null && (r.ageing_days ?? r.age_days) !== undefined ? ' · ' + caNum(r.ageing_days ?? r.age_days) + 'd old' : ''}</span></div>
      </div>
      <p>${[r.scroll_no ? 'Scroll ' + r.scroll_no : '', r.arn ? 'ARN ' + r.arn : '',
        r.scrip_no ? 'Scrip ' + r.scrip_no : '',
        r.scrip_expiry ? 'scrip expiry ' + fmtDate(r.scrip_expiry) : '']
        .filter(Boolean).map(escapeHtml).join(' · ') || 'No scroll / ARN / scrip reference recorded.'}
        ${r.days_to_expiry !== null && r.days_to_expiry !== undefined ? ' ' + exDaysPill(r.days_to_expiry, 'expired') : ''}</p>
      <p>${exFlags(r.flags)}</p>
      ${r.next_action ? `<p><strong>Next action:</strong> ${escapeHtml(caText(r.next_action))}</p>` : ''}
      ${exStatusSaveHtml('exInc', 'Incentive status', r.status,
        ['expected', 'claimed', 'scroll_generated', 'deficiency', 'reply_filed_by_human',
         'approved', 'credited', 'scrip_generated', 'transferred', 'used', 'expired', 'rejected'],
        statuses.filter(st => ['expected', 'claimed', 'scroll_generated', 'deficiency',
          'reply_filed_by_human', 'approved', 'credited', 'scrip_generated', 'transferred',
          'used', 'expired', 'rejected'].includes(st)))}
    </div>`;
    exBindStatusSave(box, 'exInc', 'incentive_status', r.id ?? exState.sel.inc,
      'Incentive status recorded');
  }

  function renderExRfd() {
    const rows = exRows('rfd');
    const sum = exSecSummary('rfd');
    const statuses = [...new Set(rows.map(r => r.status).filter(Boolean).map(String))];
    exFilterSelect('exRfdStatus', statuses, exState.filter.rfdStatus || '', 'All statuses');
    const q = String(exState.search.rfd || '').toLowerCase();
    const shown = rows.filter(r =>
      (!exState.filter.rfdStatus || String(r.status || '') === exState.filter.rfdStatus) &&
      (!q || [r.arn, r.category, r.owner, r.status].join(' ').toLowerCase().includes(q)));
    const count = document.getElementById('exRfdCount');
    if (count) count.textContent = `${shown.length} of ${rows.length} RFD deficiencies · ${sum.open ?? (exState.ws.summary || {}).rfd_deficiency_open ?? 0} open`;
    const summaryEl = document.getElementById('exRfdSummary');
    if (summaryEl) summaryEl.innerHTML = `<div class="tb-card"><div class="tb-kpi-row">
      <div><strong>${sum.open ?? rows.length}</strong><br><span class="text-dim-sm">Deficiencies open</span></div>
      <div><strong>${sum.overdue ?? rows.filter(r => r.overdue).length}</strong><br><span class="text-dim-sm">Reply overdue</span></div>
      <div><strong>${inr(sum.amount_open ?? sum.amount_total ?? rows.reduce((a, r) => a + caNum(r.amount), 0))}</strong><br><span class="text-dim-sm">Refund amount at stake</span></div>
      </div><p class="text-dim-sm">Reply drafts are working papers — file the reply yourself on the GST portal after review.</p></div>`;
    const tableEl = document.getElementById('exRfdTable');
    if (!tableEl) return;
    tableEl.innerHTML = exTable('RFD deficiencies — select a row for evidence and reply draft',
      [{ label: 'ARN / Category' }, { label: 'Amount', num: true }, { label: 'Memo' },
       { label: 'Reply due' }, { label: 'Owner' }, { label: 'Status' }, { label: 'Detail' }],
      shown.map((r, i) => {
        const key = exKeyOf(r, i);
        return `<tr data-ex-rfd="${escapeHtml(key)}" class="${r.overdue ? 'ex-row-danger' : ''}${key === exState.sel.rfd ? ' ex-row-selected' : ''}">
          <td><strong class="tb-mono">${escapeHtml(r.arn || '—')}</strong>
            <br><span class="text-dim-sm">${escapeHtml(titleCase(r.category || ''))}</span></td>
          <td class="tb-num"><strong>${inr(r.amount)}</strong></td>
          <td>${fmtDate(r.memo_date)}</td>
          <td>${fmtDate(r.reply_due_date)}${r.overdue ? '<br>' + pill('Overdue', 'danger') : ''}</td>
          <td>${escapeHtml(r.owner || '—')}</td>
          <td>${exPill(r.status)}</td>
          <td><button type="button" class="btn-secondary tb-btn-sm" data-ex-rfd="${escapeHtml(key)}"
            aria-label="Detail for RFD deficiency ${escapeHtml(r.arn || key)}">Detail</button></td></tr>`;
      }).join(''), 7);
    renderExRfdDetail();
    exBindRowDetail(tableEl, 'data-ex-rfd', 'rfd', renderExRfdDetail);
  }
  renderExRfdDetail.detailId = 'exRfdDetail';
  function renderExRfdDetail() {
    const box = document.getElementById('exRfdDetail');
    if (!box || !exState.ws) return;
    const rows = exRows('rfd');
    const r = rows.find((x, i) => exKeyOf(x, i) === exState.sel.rfd) || null;
    if (!r) {
      box.innerHTML = '<p class="text-dim-sm">Select Detail on an RFD deficiency for its evidence list and reply draft.</p>';
      return;
    }
    const evidence = Array.isArray(r.evidence) ? r.evidence
      : (r.evidence ? [r.evidence] : []);
    const statuses = [...new Set(rows.map(x => x.status).filter(Boolean).map(String))];
    box.innerHTML = `<div class="tb-card">
      <div class="tb-card-head"><h2>RFD ${escapeHtml(r.arn || '')} — ${escapeHtml(titleCase(r.category || 'deficiency'))}</h2>
        ${r.overdue ? pill('Reply overdue', 'danger') : exPill(r.status)}</div>
      <p>Amount ${inr(r.amount)} · memo ${fmtDate(r.memo_date)} · reply due ${fmtDate(r.reply_due_date)}
        · owner ${escapeHtml(r.owner || '—')}</p>
      <h3>Evidence to attach</h3>
      <ul class="tb-check-rows">${evidence.map(e =>
        `<li>${pill('Evidence', 'info')}<span class="tb-check-main">${escapeHtml(caText(e))}</span></li>`).join('')
        || '<li>No evidence list recorded.</li>'}</ul>
      ${exDraftBlock('exRfd', 'RFD reply', r.reply_draft)}
      ${exStatusSaveHtml('exRfd', 'RFD status', r.status,
        ['open', 'reply_drafted', 'resubmitted_by_human', 'accepted', 'rejected', 'closed'],
        statuses.filter(st => ['open', 'reply_drafted', 'resubmitted_by_human',
          'accepted', 'rejected', 'closed'].includes(st)))}
    </div>`;
    exBindDraft(box, 'exRfd', 'RFD reply draft copied');
    exBindStatusSave(box, 'exRfd', 'rfd_status', r.id ?? exState.sel.rfd,
      'RFD status recorded');
  }

  function exRealIsEbrcPending(r) {
    if (r.ebrc_pending !== undefined && r.ebrc_pending !== null) return Boolean(r.ebrc_pending);
    return !r.ebrc_no || /pending/i.test(String(r.status || r.edpms_status || ''));
  }
  function exOutstanding(r) { return r.outstanding ?? r.outstanding_inr; }
  function exEffectiveDue(r) { return r.effective_due || r.effective_due_date || r.due_date; }
  function exRealIsCaution(r) {
    const v = r.caution_risk;
    return v === true || (typeof v === 'string' && /high|caution|listed|yes/i.test(v)) ||
      caNum(v) > 0;
  }
  function renderExRealization() {
    const rows = exRows('realization');
    const sum = exSecSummary('realization');
    const buckets = caArr((exState.ws.realization || {}).ageing_buckets);
    const ageingEl = document.getElementById('exRealAgeing');
    if (ageingEl) ageingEl.innerHTML = `<div class="tb-card">
      <div class="tb-card-head"><h2>Realization ageing</h2>
        <span class="tb-count">open ${inr(sum.open_amount ?? (exState.ws.summary || {}).realization_open_amount)}
          · overdue ${inr(sum.overdue_amount ?? (exState.ws.summary || {}).realization_overdue_amount)}
          · e-BRC pending ${sum.ebrc_pending ?? (exState.ws.summary || {}).ebrc_pending ?? 0}</span></div>
      ${exAgeingBars(buckets)}</div>`;
    const f = exState.filter.real || '';
    const q = String(exState.search.real || '').toLowerCase();
    const shown = rows.filter(r =>
      (!f || (f === 'overdue' && caNum(r.overdue_days) > 0) ||
        (f === 'ebrc_pending' && exRealIsEbrcPending(r)) ||
        (f === 'caution' && exRealIsCaution(r))) &&
      (!q || [r.buyer, r.invoice_no, r.shipping_bill_no, r.edpms_status, r.ebrc_no]
        .join(' ').toLowerCase().includes(q)));
    const count = document.getElementById('exRealCount');
    if (count) count.textContent = `${shown.length} of ${rows.length} realization rows`;
    const tableEl = document.getElementById('exRealTable');
    if (!tableEl) return;
    tableEl.innerHTML = exTable('Realization and e-BRC — select a row for chase drafts and status',
      [{ label: 'Buyer / Invoice' }, { label: 'Amount', num: true }, { label: 'Realized', num: true },
       { label: 'Outstanding', num: true }, { label: 'Due' }, { label: 'EDPMS / e-BRC' },
       { label: 'Ageing' }, { label: 'Detail' }],
      shown.map((r, i) => {
        const key = exKeyOf(r, i);
        const overdue = caNum(r.overdue_days) > 0;
        return `<tr data-ex-real="${escapeHtml(key)}" class="${overdue ? 'ex-row-danger' : ''}${key === exState.sel.real ? ' ex-row-selected' : ''}">
          <td><strong>${escapeHtml(r.buyer || '—')}</strong>
            <br><span class="text-dim-sm">${escapeHtml(r.invoice_no || '')} · SB <span class="tb-mono">${escapeHtml(r.shipping_bill_no || '—')}</span>${r.currency ? ' · ' + escapeHtml(r.currency) : ''}</span>
            ${exRealIsCaution(r) ? '<br>' + pill('Caution-list risk', 'danger') : ''}</td>
          <td class="tb-num">${inr(r.amount_inr)}</td>
          <td class="tb-num">${inr(r.realized_inr)}</td>
          <td class="tb-num"><strong>${inr(exOutstanding(r))}</strong></td>
          <td>${fmtDate(exEffectiveDue(r))}
            ${overdue ? '<br>' + pill(`${caNum(r.overdue_days)}d overdue`, 'danger') : ''}</td>
          <td>${exPill(r.edpms_status || r.status)}
            <br><span class="text-dim-sm">${r.ebrc_no ? 'e-BRC ' + escapeHtml(r.ebrc_no) : 'e-BRC pending'}${r.fira_ref ? ' · FIRA ' + escapeHtml(r.fira_ref) : ''}</span></td>
          <td>${escapeHtml(r.ageing_bucket || '—')}</td>
          <td><button type="button" class="btn-secondary tb-btn-sm" data-ex-real="${escapeHtml(key)}"
            aria-label="Detail for realization ${escapeHtml(r.invoice_no || key)}">Detail</button></td></tr>`;
      }).join(''), 8);
    renderExRealDetail();
    exBindRowDetail(tableEl, 'data-ex-real', 'real', renderExRealDetail);
  }
  renderExRealDetail.detailId = 'exRealDetail';
  function renderExRealDetail() {
    const box = document.getElementById('exRealDetail');
    if (!box || !exState.ws) return;
    const rows = exRows('realization');
    const r = rows.find((x, i) => exKeyOf(x, i) === exState.sel.real) || null;
    if (!r) {
      box.innerHTML = '<p class="text-dim-sm">Select Detail on a realization row for buyer / AD-bank drafts and status.</p>';
      return;
    }
    const statuses = [...new Set(rows.map(x => x.status || x.edpms_status).filter(Boolean).map(String))];
    box.innerHTML = `<div class="tb-card">
      <div class="tb-card-head"><h2>${escapeHtml(r.buyer || 'Buyer')} — ${escapeHtml(r.invoice_no || '')}</h2>
        ${caNum(r.overdue_days) > 0 ? pill(`${caNum(r.overdue_days)}d overdue`, 'danger') : exPill(r.edpms_status || r.status)}</div>
      <p>Shipped ${fmtDate(r.shipment_date)} · amount ${inr(r.amount_inr)} · realized ${inr(r.realized_inr)}
        · outstanding <strong>${inr(exOutstanding(r))}</strong> · due ${fmtDate(exEffectiveDue(r))}
        · EDPMS ${escapeHtml(titleCase(r.edpms_status || '—'))}
        · ${r.ebrc_no ? 'e-BRC ' + escapeHtml(r.ebrc_no) : 'e-BRC pending'}${r.fira_ref ? ' · FIRA ' + escapeHtml(r.fira_ref) : ''}
        ${exRealIsCaution(r) ? ' · ' + pill('Caution-list risk', 'danger') : ''}</p>
      <p>${exFlags(r.flags)}</p>
      ${r.next_action ? `<p><strong>Next action:</strong> ${escapeHtml(caText(r.next_action))}</p>` : ''}
      ${exDraftBlock('exRealChase', 'Buyer chase', r.chase_draft)}
      ${exDraftBlock('exRealBank', 'AD-bank', r.ad_bank_draft)}
      ${exStatusSaveHtml('exReal', 'Realization status',
        ['open', 'partial', 'overdue', 'closed', 'written_off'].includes(r.status) ? r.status
          : (['open', 'partial', 'overdue', 'closed'].includes(r.state) ? r.state : 'open'),
        ['open', 'partial', 'overdue', 'closed', 'written_off'], [])}
    </div>`;
    exBindDraft(box, 'exRealChase', 'Buyer chase draft copied');
    exBindDraft(box, 'exRealBank', 'AD-bank draft copied');
    exBindStatusSave(box, 'exReal', 'realization_status', r.id ?? exState.sel.real,
      'Realization status recorded');
  }

  function renderExObligations() {
    const rows = exRows('obligations');
    const sum = exSecSummary('obligations');
    const summaryEl = document.getElementById('exOblSummary');
    if (summaryEl) summaryEl.innerHTML = `<div class="tb-card"><div class="tb-kpi-row">
      <div><strong>${sum.open ?? (exState.ws.summary || {}).obligations_open ?? rows.length}</strong><br><span class="text-dim-sm">Obligations open</span></div>
      <div><strong>${sum.overdue ?? rows.filter(r => caNum(r.days_to_deadline) < 0).length}</strong><br><span class="text-dim-sm">Past deadline</span></div>
      <div><strong>${inr(sum.eo_remaining_total ?? rows.reduce((a, r) => a + caNum(r.eo_remaining), 0))}</strong><br><span class="text-dim-sm">Export obligation remaining</span></div>
      </div><p class="text-dim-sm">EPCG / Advance Authorisation screening only — confirm EO, block-wise periods and extensions on DGFT before acting.</p></div>`;
    const bodyEl = document.getElementById('exOblBody');
    if (!bodyEl) return;
    const statuses = [...new Set(rows.map(r => r.status).filter(Boolean).map(String))];
    bodyEl.innerHTML = rows.length ? `<div class="tb-kpi-grid">${rows.map((r, i) => {
      const pct = caNum(r.eo_required)
        ? caPct(caNum(r.eo_fulfilled) / caNum(r.eo_required) * 100)
        : caPct(r.eo_pct);
      const days = (r.days_to_deadline === null || r.days_to_deadline === undefined)
        ? null : caNum(r.days_to_deadline);
      return `<div class="tb-card ex-obl-card${days !== null && days < 0 ? ' ex-card-danger' : ''}">
        <div class="tb-card-head"><h2>${escapeHtml(titleCase(r.type || 'Obligation'))}</h2>${exPill(r.status)}</div>
        <p><span class="tb-mono">${escapeHtml(caText(r.ref) || '—')}</span>
          ${r.owner ? ' · owner ' + escapeHtml(r.owner) : ''}</p>
        <p>Deadline <strong>${fmtDate(r.deadline)}</strong> ${days !== null ? exDaysPill(days) : ''}
          ${r.valid_until ? '<br><span class="text-dim-sm">valid until ' + fmtDate(r.valid_until) + '</span>' : ''}</p>
        <div class="tb-bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"
          aria-label="Export obligation fulfilled ${pct}%">
          ${chartBar(pct, pct >= 100 ? 'text-emerald-500' : pct >= 60 ? 'text-teal-500' : pct >= 30 ? 'text-amber-500' : 'text-rose-500')}</div>
        <p class="text-dim-sm mt-1.5">EO ${pct}% fulfilled ·
          ${inr(r.eo_fulfilled)} of ${inr(r.eo_required)} · remaining <strong>${inr(r.eo_remaining)}</strong></p>
        <p>${exFlags(r.flags)}</p>
        <div class="tb-toolbar">
          <label class="tb-field"><span>Status (record only)</span>
            <select id="exOblStatus${i}" aria-label="Obligation status for ${escapeHtml(caText(r.ref))}">
              ${caOptions(r.status, ['open', 'completed', 'fulfilled', 'closed', 'done',
                'renewed', 'overdue'],
                statuses.filter(st => ['open', 'completed', 'fulfilled', 'closed', 'done',
                  'renewed', 'overdue'].includes(st)))}</select></label>
          <button type="button" class="btn-secondary tb-btn-sm" data-ex-obl-save="${i}">Save status</button>
        </div>
      </div>`;
    }).join('')}</div>`
      : '<div class="tb-card"><p>No export obligations tracked for this IEC.</p></div>';
    bodyEl.querySelectorAll('[data-ex-obl-save]').forEach(btn =>
      btn.addEventListener('click', () => {
        const i = Number(btn.dataset.exOblSave);
        const r = rows[i] || {};
        const sel = document.getElementById('exOblStatus' + i);
        exAction({ type: 'obligation_status', id: r.id ?? exKeyOf(r, i),
          status: sel ? sel.value : '' }, 'Obligation status recorded');
      }));
  }

  async function exImportPayload(commit) {
    const ws = exState.ws;
    if (!ws) throw new Error('Load an export workspace first, then import into it.');
    const kindSel = document.getElementById('exImportKind');
    const fileInput = document.getElementById('exImportFile');
    const textEl = document.getElementById('exImportText');
    const file = fileInput && fileInput.files && fileInput.files[0];
    let content = textEl ? textEl.value : '';
    let filename = '';
    if (file) { content = await file.text(); filename = file.name; }
    if (!String(content || '').trim()) throw new Error('Choose a CSV file or paste CSV content first.');
    return { kind: kindSel ? kindSel.value : 'shipments', content,
      client: ws.client, fy: ws.fy, iec: ws.iec, commit: Boolean(commit), filename };
  }
  function renderExImportResult(json, committed) {
    const box = document.getElementById('exImportResult');
    if (!box) return;
    const sum = json.summary || (json.import && json.import.summary) || {};
    const errors = caArr(json.errors || (json.import && json.import.errors_detail));
    const warnings = caArr(json.warnings || (json.import && json.import.warnings_detail));
    const preview = caArr(json.preview_rows || json.rows || json.preview);
    const accepted = sum.accepted ?? json.accepted ?? json.added ??
      (json.import && json.import.added) ??
      (typeof json.rows === 'number' ? json.rows : preview.length);
    let previewHtml = '';
    if (preview.length && typeof preview[0] === 'object') {
      const keys = Object.keys(preview[0]).filter(k => !k.startsWith('_')).slice(0, 6);
      previewHtml = `<p><strong>Preview (first ${Math.min(preview.length, 5)} rows):</strong></p>
        <div class="tb-table-wrap"><table class="tb-table"><thead><tr>
        ${keys.map(k => `<th scope="col">${escapeHtml(k.replace(/_/g, ' '))}</th>`).join('')}
        </tr></thead><tbody>
        ${preview.slice(0, 5).map(r => '<tr>' + keys.map(k =>
          `<td>${escapeHtml(caText(r[k]) || '—')}</td>`).join('') + '</tr>').join('')}
        </tbody></table></div>`;
    }
    const issueList = (title, list) => list.length
      ? `<p><strong>${escapeHtml(title)}:</strong></p><ul>${list.slice(0, 20).map(e =>
          `<li>${typeof e === 'string' ? escapeHtml(e)
            : `Row ${e.row ?? '—'} ${escapeHtml(e.field || '')}: ${escapeHtml(e.message || caText(e))}`}</li>`).join('')}</ul>`
      : '';
    box.innerHTML = `<p><strong>${committed ? 'Import committed' : 'Preview only — nothing stored yet'}</strong>
        · rows ${accepted} · errors ${sum.errors ?? errors.length}
        · warnings ${sum.warnings ?? warnings.length}
        ${json.added !== undefined ? `· added ${json.added}` : ''}
        ${json.duplicates_skipped !== undefined ? `· duplicates skipped ${json.duplicates_skipped}` : ''}</p>
      ${issueList('Errors (rows skipped)', errors)}
      ${issueList('Warnings', warnings)}${previewHtml}`;
    const commitBtn = document.getElementById('btnExImportCommit');
    if (commitBtn && !committed) {
      commitBtn.disabled = false;
      commitBtn.title = 'Commit the previewed CSV';
    }
  }

  function initPhase6Ui() {
    const bind = (id, ev, fn) => { const n = document.getElementById(id); if (n) n.addEventListener(ev, fn); };
    ['btnExDemo', 'btnExDemo2'].forEach(id => bind(id, 'click', exLoadDemo));
    bind('btnExExport', 'click', exExport);
    bind('btnExRefresh', 'click', () => loadExportDesk(true));
    const pickFor = (client, fy) => {
      const rows = exState.list.filter(w => w.client === client &&
        (!fy || String(w.fy) === String(fy)))
        .sort((a, b) => String(b.fy).localeCompare(String(a.fy)));
      return rows[0] || null;
    };
    const goTo = async (pick) => {
      if (!pick) return;
      exState.sel = {};
      try { await fetchExWorkspace(pick.client, pick.fy, pick.iec); }
      catch (err) { showToast(err.message, 'error'); }
    };
    bind('exClientSelect', 'change', (e) => goTo(pickFor(e.target.value)));
    bind('exFySelect', 'change', (e) => {
      const clientSel = document.getElementById('exClientSelect');
      goTo(pickFor(clientSel ? clientSel.value : '', e.target.value));
    });
    bind('exIecSelect', 'change', (e) => {
      const clientSel = document.getElementById('exClientSelect');
      const fySel = document.getElementById('exFySelect');
      exState.sel = {};
      fetchExWorkspace(clientSel ? clientSel.value : undefined,
        fySel ? fySel.value : undefined, e.target.value)
        .catch(err => showToast(err.message, 'error'));
    });
    const tabs = [...document.querySelectorAll('[data-ex-tab]')];
    tabs.forEach((t, i) => {
      t.addEventListener('click', () => { exState.tab = t.dataset.exTab; renderExportDesk(); });
      t.addEventListener('keydown', (e) => {
        let next = null;
        if (e.key === 'ArrowRight') next = tabs[(i + 1) % tabs.length];
        else if (e.key === 'ArrowLeft') next = tabs[(i - 1 + tabs.length) % tabs.length];
        else if (e.key === 'Home') next = tabs[0];
        else if (e.key === 'End') next = tabs[tabs.length - 1];
        if (next) {
          e.preventDefault();
          exState.tab = next.dataset.exTab;
          renderExportDesk();
          next.focus();
        }
      });
    });
    const searchBind = (id, key, render) => bind(id, 'input', (e) => {
      exState.search[key] = e.target.value; render();
    });
    const filterBind = (id, key, render) => bind(id, 'change', (e) => {
      exState.filter[key] = e.target.value; render();
    });
    searchBind('exShipSearch', 'ship', renderExShipments);
    filterBind('exShipState', 'shipState', renderExShipments);
    searchBind('exIncSearch', 'inc', renderExIncentives);
    filterBind('exIncScheme', 'incScheme', renderExIncentives);
    searchBind('exRfdSearch', 'rfd', renderExRfd);
    filterBind('exRfdStatus', 'rfdStatus', renderExRfd);
    searchBind('exRealSearch', 'real', renderExRealization);
    filterBind('exRealFilter', 'real', renderExRealization);
    const invalidateImport = () => {
      const b = document.getElementById('btnExImportCommit');
      if (b) { b.disabled = true; b.title = 'Preview the current CSV first'; }
    };
    ['exImportKind', 'exImportFile', 'exImportText'].forEach(id =>
      bind(id, id === 'exImportText' ? 'input' : 'change', invalidateImport));
    bind('btnExImportPreview', 'click', async () => {
      try {
        renderExImportResult(
          await p2Post('/api/phase6/import/csv', await exImportPayload(false)), false);
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('btnExImportCommit', 'click', async () => {
      if (!window.confirm('Commit this CSV import into the current export workspace? Previewed rows will be stored.')) return;
      try {
        const json = await p2Post('/api/phase6/import/csv', await exImportPayload(true));
        renderExImportResult(json, true);
        await fetchExWorkspace(exState.ws.client, exState.ws.fy, exState.ws.iec);
        showToast('Export CSV import committed', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
  }

  function initPhase3Ui() {
    document.addEventListener('click', (e) => {
      const go = e.target.closest('[data-goto]');
      if (go) { e.preventDefault(); switchSuiteTab(go.dataset.goto); }
    });
    window.addEventListener('hashchange', () => {
      if (suppressHashRoute || !state.authenticated) return;
      const suite = HASH_SUITE[(window.location.hash || '').split('?')[0]];
      if (suite && suite !== suiteState.activeSuite) switchSuiteTab(suite);
    });
    const bind = (id, ev, fn) => { const n = document.getElementById(id); if (n) n.addEventListener(ev, fn); };
    bind('btnHomeRefresh', 'click', () => {
      loadHomeDashboard();
      window.TBAI?.refreshStatus();
    });
    bind('btnHomeSample', 'click', async () => {
      try {
        await p2Post('/api/demo/load', {});
        caState.loaded = false; exState.loaded = false; gstState.loaded = false;
        if (window.TBAI) window.TBAI.refreshClientMaster();
        showToast('Sample data loaded (invented names and amounts)', 'success');
        loadHomeDashboard();
      } catch (err) { showToast(err.message, 'error'); }
    });
    initPhase4Ui();
    initPhase5Ui();
    initPhase6Ui();
    bind('btnGstDemo', 'click', gstLoadDemo);
    bind('btnGstDemo2', 'click', gstLoadDemo);
    bind('btnGstFromImports', 'click', async () => {
      const client = (document.getElementById('gstClientSelect') || {}).value || undefined;
      const period = (document.getElementById('gstPeriodSelect') || {}).value || undefined;
      if (!window.confirm('Build a GST close pack from purchase register / GSTR-2B / payables already imported, and store it?')) return;
      try {
        const json = await p2Post('/api/phase3/from-phase2', { client, period, commit: true });
        if (!(json.workspaces || []).length) {
          showToast('No close pack could be built yet — import a purchase register and GSTR-2B for the client first (Imports).', 'error');
          return;
        }
        gstState.loaded = false; gstState.ws = json.workspaces[0];
        await loadGstClose(true);
        showToast('GST close pack built from imports. Check the flags — imported rows may lack tax-head splits or payment dates.', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    bind('gstClientSelect', 'change', async (e) => {
      const periods = gstState.list.filter(w => w.client === e.target.value).map(w => w.period).sort().reverse();
      gstState.selectedEntry = null;
      const st = document.getElementById('gstRegState'); if (st) st.innerHTML = '';
      try { await fetchGstWorkspace(e.target.value, periods[0]); } catch (err) { showToast(err.message, 'error'); }
    });
    bind('gstPeriodSelect', 'change', async (e) => {
      gstState.selectedEntry = null;
      const st = document.getElementById('gstRegState'); if (st) st.innerHTML = '';
      try { await fetchGstWorkspace(document.getElementById('gstClientSelect').value, e.target.value); }
      catch (err) { showToast(err.message, 'error'); }
    });
    document.querySelectorAll('[data-gst-tab]').forEach(t => t.addEventListener('click', () => {
      gstState.tab = t.dataset.gstTab; renderGstClose();
    }));
    bind('btnGstExport', 'click', async () => {
      if (!gstState.ws) { showToast('Load a GST close pack first, then export.', 'error'); return; }
      const what = document.getElementById('gstExportWhat').value;
      try {
        const json = await p2Post('/api/phase3/export', { what, client: gstState.ws.client, period: gstState.ws.period });
        const isJson = what === 'json';
        const blob = new Blob([isJson ? JSON.stringify(json.json, null, 2) : json.csv],
          { type: isJson ? 'application/json' : 'text/csv' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = json.filename || (isJson ? 'gst_close_pack.json' : 'gst_export.csv');
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
        showToast(`Exported ${a.download}`, 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
    ['gstRegSearch', 'gstRegState', 'gstRegSupplier'].forEach(id =>
      bind(id, id === 'gstRegSearch' ? 'input' : 'change', () => renderGstRegister()));
    bind('stuckSearch', 'input', () => renderStuckQueue());
    bind('stuckPriorityFilter', 'change', () => renderStuckQueue());
    bind('p2QueueSearch', 'input', () => renderP2Queue());
    bind('p2QueueContactFilter', 'change', () => renderP2Queue());
    bind('p2ContactTypeFilter', 'change', () => renderP2ContactsTable());
    bind('btnP2ContactClear', 'click', () => {
      ['p2ContactId', 'p2ContactName', 'p2ContactClient', 'p2ContactGstin', 'p2ContactTan', 'p2ContactEmail', 'p2ContactPhone']
        .forEach(id => { const n = document.getElementById(id); if (n) n.value = ''; });
      document.getElementById('p2ContactName').focus();
    });
    bind('btnIntakeCopy', 'click', () =>
      copyText(document.getElementById('intakeQuery').value, 'Client query draft copied'));
    // Import: direction only matters for tally outstanding; preview invalidation
    const kindSel = document.getElementById('p2Kind');
    const dirWrap = document.getElementById('p2Direction');
    const syncDirection = () => {
      if (!kindSel || !dirWrap) return;
      const relevant = kindSel.value === 'tally_outstanding';
      dirWrap.disabled = !relevant;
      dirWrap.title = relevant ? '' : 'Direction only applies to Tally outstanding imports';
      if (dirWrap.parentElement) dirWrap.parentElement.classList.toggle('opacity-60', !relevant);
    };
    const invalidatePreview = () => {
      const b = document.getElementById('btnP2Commit');
      if (b) { b.disabled = true; b.title = 'Preview the current file first'; }
      syncDirection();
    };
    ['p2Kind', 'p2Client', 'p2Direction', 'p2File'].forEach(id => bind(id, 'change', invalidatePreview));
    syncDirection();
  }

  function initSuiteModules() {
    document.querySelectorAll('.suite-tab').forEach(btn => {
      btn.addEventListener('click', () => switchSuiteTab(btn.dataset.suite));
    });

    const g2bIn = document.getElementById('gstr2bFileInput');
    if (g2bIn) g2bIn.addEventListener('change', (e) => {
      suiteState.gstr2bFile = e.target.files[0] || null;
      document.getElementById('gstr2bPickedName').textContent = suiteState.gstr2bFile ? suiteState.gstr2bFile.name : 'No file selected';
    });

    const bkIn = document.getElementById('booksFileInput');
    if (bkIn) bkIn.addEventListener('change', (e) => {
      suiteState.booksFile = e.target.files[0] || null;
      document.getElementById('booksPickedName').textContent = suiteState.booksFile ? suiteState.booksFile.name : 'Auto: Staged Vouchers / Live Tally';
    });

    const btnRecon = document.getElementById('btnRunRecon');
    if (btnRecon) btnRecon.addEventListener('click', runGstr2bRecon);

    initPhase2();
    initPhase3Ui();
    const btnStuckDemo = document.getElementById('btnStuckDemo');
    if (btnStuckDemo) btnStuckDemo.addEventListener('click', loadStuckDemo);
    const btnStuckExport = document.getElementById('btnStuckExport');
    if (btnStuckExport) btnStuckExport.addEventListener('click', exportStuckCsv);
    const btnIntakeMessy = document.getElementById('btnIntakeMessy');
    if (btnIntakeMessy) btnIntakeMessy.addEventListener('click', () => loadIntakeDemo('messy'));
    const btnIntakeClean = document.getElementById('btnIntakeClean');
    if (btnIntakeClean) btnIntakeClean.addEventListener('click', () => loadIntakeDemo('clean'));

    const btnCheckGstin = document.getElementById('btnCheckGstin');
    if (btnCheckGstin) btnCheckGstin.addEventListener('click', async () => {
      const val = (document.getElementById('gstinCheckInput').value || '').trim().toUpperCase();
      const badge = document.getElementById('gstinCheckResult');
      const resp = await fetch('/api/gst/validate-gstin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gstin: val }),
      });
      const res = await resp.json();
      badge.classList.remove('hidden', 'ok', 'err');
      if (res.valid) {
        badge.classList.add('ok');
        badge.textContent = `✔ Valid (${res.state_name})`;
      } else {
        badge.classList.add('err');
        badge.textContent = `✖ ${res.error || 'Invalid GSTIN'}`;
      }
    });

    document.querySelectorAll('#reconFilterTabs .filter-tab').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#reconFilterTabs .filter-tab').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        suiteState.reconFilter = btn.dataset.rstatus;
        renderReconTable();
      });
    });

    const btnExportRecon = document.getElementById('btnExportReconExcel');
    if (btnExportRecon) btnExportRecon.addEventListener('click', async () => {
      if (!suiteState.reconData || !suiteState.reconData.rows) return;
      const resp = await fetch('/api/gst/reconcile/export', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ rows: suiteState.reconData.rows }),
      });
      const json = await resp.json();
      if (json.success && json.file_data) {
        const a = document.createElement('a');
        a.href = `data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,${json.file_data}`;
        a.download = json.filename;
        a.click();
      }
    });

    const btnMis = document.getElementById('btnRefreshMis');
    if (btnMis) btnMis.addEventListener('click', loadMisAnalytics);

    const btnAddRule = document.getElementById('btnAddRule');
    if (btnAddRule) btnAddRule.addEventListener('click', async () => {
      const pat = document.getElementById('rulePatternInput').value.trim();
      const led = document.getElementById('ruleLedgerInput').value.trim();
      const vt = document.getElementById('ruleVtypeInput').value;
      const gst = document.getElementById('ruleGstinInput').value.trim().toUpperCase();
      if (!pat || !led) return showToast('Enter both Keyword/Pattern and Target Tally Ledger.', 'error');
      await saveRuleApi(pat, led, vt, gst);
      document.getElementById('rulePatternInput').value = '';
      document.getElementById('ruleLedgerInput').value = '';
      document.getElementById('ruleGstinInput').value = '';
    });

    const rulesBody = document.getElementById('rulesTableBody');
    if (rulesBody) rulesBody.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-del-rule]');
      if (!btn) return;
      const resp = await fetch('/api/rules/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: btn.dataset.delRule }),
      });
      const json = await resp.json();
      if (json.success) {
        suiteState.rules = json.rules || [];
        renderRulesTable();
        showToast('Rule deleted.', 'info');
      }
    });

    // Quick "Save Rule" button inside Voucher Review cards
    if (el.vouchersList) el.vouchersList.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-save-rule]');
      if (!btn) return;
      const idx = Number(btn.dataset.saveRule);
      const v = state.vouchers[idx];
      if (!v) return;
      const nonBank = (v.entries || []).find(en => !en.is_file_account && !/bank|cash|cgst|sgst|igst/i.test(en.ledger || ''));
      const defaultLedger = (nonBank && nonBank.ledger) || '';
      const defaultPattern = (v.narration || defaultLedger).split(/[\s/\-]+/).slice(0, 3).join(' ').trim();
      const pat = window.prompt('Keyword or Vendor Name to match in future uploads:', defaultPattern);
      if (!pat) return;
      const led = window.prompt('Target Tally Ledger Name:', defaultLedger);
      if (!led) return;
      await saveRuleApi(pat, led, v.voucher_type || '', v.gstin || '');
    });

    // Quick "WhatsApp" button inside Voucher Review cards
    if (el.vouchersList) el.vouchersList.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-wa-voucher]');
      if (!btn) return;
      const idx = Number(btn.dataset.waVoucher);
      const v = state.vouchers[idx];
      if (!v) return;
      const nonBank = (v.entries || []).find(en => !en.is_file_account && !/bank|cash|cgst|sgst|igst/i.test(en.ledger || ''));
      const party = (nonBank && nonBank.ledger) || 'Customer';
      const amt = (v.entries || []).reduce((acc, en) => acc + (Number(en.amount) < 0 ? Math.abs(Number(en.amount)) : 0), 0);
      document.getElementById('waPartyInput').value = party;
      document.getElementById('waAmountInput').value = amt.toFixed(2);
      document.getElementById('waRefInput').value = v.reference || '';
      const tpl = v.voucher_type === 'Receipt' ? 'payment_receipt' : (v.voucher_type === 'Sales' ? 'invoice_share' : 'payment_reminder');
      document.getElementById('waTemplateSelect').value = tpl;
      switchSuiteTab('statutory');
    });

    // Mobile Camera Snap upload
    const camInput = document.getElementById('cameraInput');
    if (camInput) camInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files[0]) {
        handleFileUpload(e.target.files[0]);
      }
    });

    // WhatsApp Share / Copy
    const btnWa = document.getElementById('btnGenerateWa');
    if (btnWa) btnWa.addEventListener('click', async () => {
      const res = await fetchWhatsAppPayload();
      if (res && res.url) window.open(res.url, '_blank', 'noopener');
    });
    const btnCopyWa = document.getElementById('btnCopyWa');
    if (btnCopyWa) btnCopyWa.addEventListener('click', async () => {
      const res = await fetchWhatsAppPayload();
      if (res && res.message && navigator.clipboard) {
        await navigator.clipboard.writeText(res.message);
        showToast('WhatsApp message copied to clipboard!', 'success');
      }
    });

    // TDS & E-Way Bill handlers
    const btnTds = document.getElementById('btnScanTds');
    if (btnTds) btnTds.addEventListener('click', scanTdsCandidates);
    const tdsBody = document.getElementById('tdsTableBody');
    if (tdsBody) tdsBody.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-apply-tds]');
      if (!btn) return;
      const idx = Number(btn.dataset.applyTds);
      const sec = btn.dataset.tdsSection;
      const v = state.vouchers[idx];
      if (!v) return;
      const resp = await fetch('/api/tds/apply', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voucher: v, section_code: sec }),
      });
      const json = await resp.json();
      if (json.success && json.voucher) {
        state.vouchers[idx] = json.voucher;
        recalculateVouchers();
        renderVouchers();
        scanTdsCandidates();
        showToast(`TDS (${sec}) split into voucher #${idx + 1}!`, 'success');
      } else {
        showToast(json.error || 'Could not apply TDS.', 'error');
      }
    });

    const btnEway = document.getElementById('btnScanEway');
    if (btnEway) btnEway.addEventListener('click', scanEwayCandidates);
    const ewayBox = document.getElementById('ewayListBox');
    if (ewayBox) ewayBox.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-export-eway]');
      if (!btn) return;
      const idx = Number(btn.dataset.exportEway);
      const v = state.vouchers[idx];
      if (!v) return;
      const resp = await fetch('/api/eway/json', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          voucher: v,
          from_gstin: document.getElementById('ewayFromGstin').value,
          from_pincode: document.getElementById('ewayFromPin').value,
          to_pincode: document.getElementById('ewayToPin').value,
          vehicle_no: document.getElementById('ewayVehicle').value,
          hsn_code: document.getElementById('ewayHsn').value,
        }),
      });
      const json = await resp.json();
      if (json.success && json.eway_json) {
        const blob = new Blob([JSON.stringify(json.eway_json, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `EWayBill_${v.reference || idx + 1}.json`;
        a.click();
        URL.revokeObjectURL(url);
        showToast('NIC E-Way Bill JSON downloaded!', 'success');
      }
    });
  }

  async function fetchWhatsAppPayload() {
    const resp = await fetch('/api/whatsapp/link', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        party_name: document.getElementById('waPartyInput').value || 'Customer',
        phone: document.getElementById('waPhoneInput').value || '',
        amount: Number(document.getElementById('waAmountInput').value || 0),
        reference: document.getElementById('waRefInput').value || '',
        template_type: document.getElementById('waTemplateSelect').value || 'payment_reminder',
      }),
    });
    const json = await resp.json();
    if (json.success) {
      const box = document.getElementById('waPreviewBox');
      if (box) {
        box.textContent = json.message;
        box.classList.remove('hidden');
      }
    }
    return json;
  }

  async function scanTdsCandidates() {
    const tbody = document.getElementById('tdsTableBody');
    if (!tbody) return;
    const resp = await fetch('/api/tds/detect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ vouchers: state.vouchers || [] }),
    });
    const json = await resp.json();
    const list = (json && json.candidates) || [];
    const fmt = (n) => `₹${Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    tbody.innerHTML = list.length ? list.map(c => `
      <tr>
        <td>${escapeHtml(c.date)}</td>
        <td><strong>${escapeHtml(c.party)}</strong></td>
        <td class="font-mono">${fmt(c.gross_amount)}</td>
        <td><span class="recon-status-pill FUZZY_MATCH">${escapeHtml(c.label)}</span></td>
        <td class="font-mono text-amber-700 dark:text-amber-300">${fmt(c.tds_amount)}</td>
        <td class="font-mono">${fmt(c.net_payable)}</td>
        <td><button type="button" class="btn-save-rule-mini" data-apply-tds="${c.voucher_index}" data-tds-section="${escapeHtml(c.section_code)}">Deduct &amp; Split TDS</button></td>
      </tr>
    `).join('') : '<tr><td colspan="7" class="text-center p-5">No threshold-crossing TDS candidates detected in staged vouchers.</td></tr>';
  }

  async function scanEwayCandidates() {
    const box = document.getElementById('ewayListBox');
    if (!box) return;
    const resp = await fetch('/api/eway/check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ vouchers: state.vouchers || [] }),
    });
    const json = await resp.json();
    const items = (json && json.items) || [];
    const fmt = (n) => `₹${Number(n || 0).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    box.innerHTML = items.length ? items.map(it => `
      <div class="mis-top-row">
        <span><strong>${escapeHtml(it.party)}</strong> (${escapeHtml(it.voucher_type)} • ${escapeHtml(it.reference || '-')}) — ${fmt(it.amount)}</span>
        <button type="button" class="btn-save-rule-mini" data-export-eway="${it.voucher_index}">Download NIC JSON</button>
      </div>
    `).join('') : '<p class="text-dim-sm">No Sales/Purchase vouchers &ge; ₹50,000 staged yet.</p>';
  }


  // ---- Critic round-1 fixes: demo entry, Tally wizard, global client, banners ----
  async function enterDemo() {
    const btn = document.getElementById('btnDemoEntry');
    const label = btn.querySelector('span');
    btn.disabled = true;
    label.textContent = 'Opening demo…';
    try {
      const res = await fetch('/api/auth/demo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      const data = await res.json();
      if (!data.success || !data.user) throw new Error(data.error || 'Demo could not start.');
      state.authenticated = true;
      state.user = data.user;
      try { await fetch('/api/demo/load', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); } catch (e) { /* desks can still load samples */ }
      renderAuthState();
      if (window.TBAI) window.TBAI.refreshClientMaster();
    } catch (err) {
      if (el.authErrorBanner) { el.authErrorBanner.textContent = err.message; el.authErrorBanner.classList.remove('hidden'); }
    } finally {
      btn.disabled = false;
      label.textContent = 'Explore demo';
    }
  }

  function updateTallyWizardStatus(d) {
    const box = document.getElementById('tallyWizardStatus');
    const mockBtn = document.getElementById('btnTallyMock');
    if (mockBtn) mockBtn.textContent = state.isMock ? 'Turn demo Tally off' : 'Use demo Tally instead';
    if (!box || !d) return;
    if (d.is_demo) box.innerHTML = '<strong>Demo Tally is on.</strong> Vouchers post to a practice company — never to real books.';
    else if (d.hosted && d.connector && d.connector.online) box.innerHTML = `<strong>Connector online.</strong> ${escapeHtml(d.connector.agent_name || 'Tally connector')} is heartbeating for ${escapeHtml(d.company || '')}${d.connector.queued_jobs ? ` · ${d.connector.queued_jobs} job(s) queued` : ''}. Queued vouchers post to Tally automatically.`;
    else if (d.hosted && d.connector && d.connector.paired) box.innerHTML = `<strong>Connector paired but offline.</strong> Start the connector on the Tally PC — queued vouchers will post when it reconnects. Last heartbeat: ${escapeHtml(fmtDDMMYYYYTime(d.connector.last_heartbeat_at))}.`;
    else if (d.hosted) box.innerHTML = '<strong>No connector paired yet.</strong> Register your company and pair the connector in Connect Tally — posting queues signed jobs to it.';
    else if (d.online && d.company_open) box.innerHTML = `<strong>Connected.</strong> Company open in TallyPrime: ${escapeHtml(d.company || '')}. You can post optional vouchers now.`;
    else if (d.online) box.innerHTML = '<strong>TallyPrime is running, but no company is open.</strong> Open your company in Tally, then test again.';
    else box.innerHTML = '<strong>Not connected yet.</strong> Follow the four steps below — it takes about two minutes.';
  }
  function openTallyWizard() {
    document.getElementById('tallyWizard')?.classList.remove('hidden');
    document.getElementById('tallyWizardScrim')?.classList.remove('hidden');
    fetchTallyStatus();
    document.getElementById('btnTallyTest')?.focus();
  }
  function closeTallyWizard() {
    document.getElementById('tallyWizard')?.classList.add('hidden');
    document.getElementById('tallyWizardScrim')?.classList.add('hidden');
  }
  function initTallyWizard() {
    const pill = document.getElementById('tallyStatusPill');
    if (pill) pill.addEventListener('click', (e) => {
      if (e.target.id === 'companySelect') return;
      openTallyWizard();
    });
    document.getElementById('btnTallyWizardClose')?.addEventListener('click', closeTallyWizard);
    document.getElementById('tallyWizardScrim')?.addEventListener('click', closeTallyWizard);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { closeTallyWizard(); closeStuckDrawer(); }
    });
    document.getElementById('btnTallyTest')?.addEventListener('click', async () => {
      const box = document.getElementById('tallyWizardStatus');
      if (box) box.textContent = 'Checking connector status…';
      await fetchTallyStatus();
      if (state.connector && state.connector.online) showToast('Connector online — queued vouchers will post to Tally.', 'success');
      else if (state.connector && state.connector.paired) showToast('Connector paired but offline. Start it on the Tally PC; queued vouchers post on reconnect.', 'info');
      else if (state.tallyOnline && state.companyOpen && !state.isMock) showToast('Tally connected — company open and ready.', 'success');
      else if (state.isMock) showToast('Demo Tally is on — safe to practise posting.', 'info');
      else showToast('Not connected yet. Register your company and pair the connector in Connect Tally.', 'error');
    });
    document.getElementById('btnTallyMock')?.addEventListener('click', async () => {
      try {
        const res = await fetch('/api/mock/toggle', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enable: !state.isMock }) });
        const data = await res.json();
        if (!data.success) throw new Error(data.error || 'Could not switch demo Tally.');
        await fetchTallyStatus();
        showToast(state.isMock ? 'Demo Tally on — vouchers post to a practice company only.' : 'Demo Tally off — posting needs real TallyPrime.', 'success');
      } catch (err) { showToast(err.message, 'error'); }
    });
  }

  // Compact workspace + client switcher. Workspaces/clients come from
  // the account summary (server-scoped); switching reloads so every
  // desk rebinds to the new workspace's state.
  function syncProfilePillWorkspace() {
    const account = state.account;
    const wsName = (account && account.workspace_name) || '';
    const line = document.getElementById('userWorkspaceLabel');
    if (line) {
      line.textContent = wsName ? `Workspace: ${wsName}` : '';
      line.title = wsName ? `Active workspace: ${wsName}` : '';
    }
    const drop = document.getElementById('dropdownWorkspaceLabel');
    if (drop) drop.textContent = wsName ? `Active workspace: ${wsName}` : '';
    const pill = document.getElementById('userProfilePill');
    if (pill) {
      const who = (state.user && (state.user.name || state.user.email)) || 'Account';
      pill.title = wsName ? `${who} \u00b7 active workspace ${wsName}` : who;
      pill.setAttribute('aria-label',
        wsName ? `Account menu \u2014 active workspace ${wsName}` : 'Account menu');
    }
    const sub = document.getElementById('menuCreditsSub');
    if (sub && account && account.registered) {
      sub.textContent = account.credit_balance + ' credits \u00b7 ' + (wsName || 'workspace');
    }
  }
  function renderWorkspaceClientSwitch() {
    const account = state.account;
    const wsel = document.getElementById('globalWorkspaceSelect');
    const csel = document.getElementById('globalClientSelect');
    syncProfilePillWorkspace();
    if (!account || !account.registered) return;
    if (wsel && Array.isArray(account.workspaces)) {
      wsel.innerHTML = account.workspaces.map(w =>
        `<option value="${escapeHtml(w.id)}"${w.current ? ' selected' : ''}>${escapeHtml(w.name)}</option>`).join('')
        + '<option value="__new__">+ New workspace\u2026 (starts at 0 credits)</option>';
      wsel.title = 'Active workspace: ' + (account.workspace_name || '')
        + ' \u00b7 ' + account.credit_balance + ' credits in this workspace';
      wsel.setAttribute('aria-label',
        'Active workspace: ' + (account.workspace_name || ''));
    }
    if (csel && Array.isArray(account.clients)) {
      const names = account.clients.map(c => c.name);
      csel.innerHTML = '<option value="">All clients</option>'
        + names.map(n => `<option value="${escapeHtml(n)}">${escapeHtml(n)}</option>`).join('')
        + '<option value="__new__">+ New client\u2026</option>';
      csel.value = names.includes(account.selected_client)
        ? account.selected_client : '';
      csel.title = csel.value
        ? `Active client: ${csel.value} (in ${account.workspace_name || 'this workspace'})`
        : `All clients in ${account.workspace_name || 'this workspace'}`;
    }
  }
  function initWorkspaceSwitch() {
    const wsel = document.getElementById('globalWorkspaceSelect');
    if (!wsel || wsel.dataset.bound) return;
    wsel.dataset.bound = '1';
    wsel.addEventListener('change', async () => {
      const value = wsel.value;
      try {
        if (value === '__new__') {
          const ok = window.confirm(
            'Create an additional workspace?\n\n'
            + 'It starts at 0 credits: the 100 starter credits are granted '
            + 'once per mailbox to your first workspace only, and credits '
            + 'are not shared between workspaces.\n\n'
            + 'Uploading, parsing and reviewing stay free in the new '
            + 'workspace; posting to Tally needs credits granted to that '
            + 'workspace (1 per voucher). Clients, connectors and drafts '
            + 'are separate per workspace.');
          if (!ok) { renderWorkspaceClientSwitch(); return; }
          const name = window.prompt(
            'New workspace name (e.g. second firm / branch). '
            + 'Reminder: it starts at 0 credits.');
          if (!name || !name.trim()) { renderWorkspaceClientSwitch(); return; }
          saveDraftState();  // keep this workspace's draft under its own key
          const r = await apiJson('/api/account/workspaces/create', { name: name.trim() });
          try {
            sessionStorage.setItem('tb_workspace_notice',
              r.message || 'Workspace created \u2014 it starts at 0 credits (starter credits are once per mailbox).');
          } catch (e) { /* toast below still shows pre-reload */ }
          showToast(r.message || 'Workspace created.', 'success');
        } else {
          saveDraftState();
          await apiJson('/api/account/workspaces/switch', { workspace_id: value });
        }
        window.location.reload();
      } catch (err) {
        showToast(err.message, 'error');
        renderWorkspaceClientSwitch();
      }
    });
  }
  function syncGlobalClients(clients) {
    // Real accounts: the server-scoped list is authoritative (rendered
    // from the account summary) — never merge another workspace's
    // clients in from local state.
    if (state.account && state.account.registered) {
      renderWorkspaceClientSwitch();
      return;
    }
    const sel = document.getElementById('globalClientSelect');
    if (!sel || !Array.isArray(clients) || !clients.length) return;
    const current = sel.value || '';
    const known = new Set([...sel.options].map(o => o.value));
    clients.forEach(c => {
      if (c && !known.has(c)) { const o = document.createElement('option'); o.value = c; o.textContent = c; sel.appendChild(o); }
    });
    if (current && [...sel.options].some(o => o.value === current)) sel.value = current;
  }
  function initGlobalClientSwitch() {
    const sel = document.getElementById('globalClientSelect');
    if (!sel) return;
    try { localStorage.removeItem('tb_client'); } catch (e) {}
    initWorkspaceSwitch();
    const echoClient = () => {
      sel.title = sel.value ? `Active client: ${sel.value}` : 'All clients';
      const echo = document.getElementById('homeActiveClient');
      if (echo) {
        echo.textContent = sel.value ? `Active client · ${sel.value}` : '';
        echo.classList.toggle('hidden', !sel.value);
      }
      const scope = document.getElementById('homeHeroScope');
      if (scope) scope.classList.toggle('hidden', !sel.value);
      const title = document.getElementById('homeTitle');
      if (title) title.textContent = sel.value ? 'Today\u2019s priorities' : 'Today, across your clients';
    };
    echoClient();
    sel.addEventListener('change', async () => {
      if (sel.value === '__new__') {
        const name = window.prompt('New client name (added to this workspace only):');
        if (!name || !name.trim()) { renderWorkspaceClientSwitch(); return; }
        try {
          await apiJson('/api/account/clients/create', { name: name.trim() });
          await refreshAccount();
          if (window.TBAI) window.TBAI.refreshClientMaster();
          renderResumeDraftBanner();
          showToast('Client added to this workspace.', 'success');
        } catch (err) { showToast(err.message, 'error'); renderWorkspaceClientSwitch(); }
        echoClient();
        return;
      }
      if (state.account && state.account.registered) {
        // Persist selection per workspace on the server (optimistic
        // locally so draft scoping follows the switch immediately).
        state.account.selected_client = sel.value;
        apiJson('/api/account/clients/switch', { name: sel.value })
          .catch(err => showToast(err.message, 'error'));
      }
      echoClient();
      // Resume banner is scoped to workspace+client: re-evaluate so
      // another client's draft is never offered here.
      renderResumeDraftBanner();
      // Prefill import client + matching desk selectors where the client exists.
      ['p2Client', 'p2ContactClient'].forEach(id => {
        const n = document.getElementById(id);
        if (n && sel.value && [...n.options].some(o => o.value === sel.value)) n.value = sel.value;
      });
      document.querySelectorAll('select[id$="ClientSelect"]').forEach(s => {
        if (sel.value && [...s.options].some(o => o.value === sel.value) && s.value !== sel.value) {
          s.value = sel.value; s.dispatchEvent(new Event('change'));
        }
      });
      if (window.TBAI) window.TBAI.onClientChange(sel.value);
      if (suiteState.activeSuite === 'stuckmoney') renderStuckQueue();
      // No toast on client switch: the persistent active-client echo is the feedback.
    });
  }

  function initDeskClientSync() {
    document.addEventListener('change', (e) => {
      const s = e.target;
      if (!s || !/ClientSelect$/.test(s.id || '') || s.id === 'globalClientSelect') return;
      const g = document.getElementById('globalClientSelect');
      if (g && s.value && g.value !== s.value && [...g.options].some(o => o.value === s.value)) {
        g.value = s.value;
        if (window.TBAI) window.TBAI.onClientChange(s.value);
      }
    });
  }
  function initBannerDismiss() {
    document.querySelectorAll('.tb-banner-slim').forEach((banner, i) => {
      const key = 'tb_banner_' + i;
      if (localStorage.getItem(key) === 'dismissed') { banner.classList.add('hidden'); return; }
      const btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'tb-banner-close'; btn.setAttribute('aria-label', 'Dismiss this note');
      btn.textContent = '×';
      btn.addEventListener('click', () => { banner.classList.add('hidden'); localStorage.setItem(key, 'dismissed'); });
      banner.appendChild(btn);
    });
  }

  window.TB = { state, suiteState, switchSuiteTab, showToast, renderVouchers, setStep,
                recalculateVouchers, isReadyVoucher,
                escapeHtml, inr, syncGlobalClients, enterDemo, renderP2Queue, p2Post,
                saveDraftState, claimDraftScope, currentDraftScope, draftStorageKey,
                activeClient: () => (document.getElementById('globalClientSelect') || {}).value || '' };

  // Start app
  window.addEventListener('DOMContentLoaded', () => {
    init();
    initSuiteModules();
  });
})();
