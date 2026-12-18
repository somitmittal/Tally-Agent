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

  // Global State
  const state = {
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
    lastIngestionResult: null,
    ocrEngine: 'baidu',
    fileAccount: null,
    authenticated: false,
    user: null,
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
    engineBtnBaidu: document.getElementById('engineBtnBaidu'),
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
  async function init() {
    initTheme();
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

  async function checkAuthSession() {
    try {
      const res = await fetch('/api/auth/me');
      const data = await res.json();
      state.authenticated = Boolean(data.authenticated);
      state.user = data.user || null;
    } catch (err) {
      state.authenticated = false;
      state.user = null;
    }
    renderAuthState();
  }

  function renderAuthState() {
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
      setStep(state.currentStep || 1);
      renderResumeDraftBanner();
      return;
    }

    // Not authenticated: lock workspace and show Google Sign-In Gate
    if (el.userMenuWrap) el.userMenuWrap.classList.add('hidden');
    const suiteBar = document.getElementById('suiteNavBar');
    if (suiteBar) suiteBar.classList.add('hidden');
    ['viewGstr2b', 'viewMis', 'viewRules', 'viewStatutory'].forEach(id => {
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
    el.viewUpload.classList.add('hidden');
    el.viewReview.classList.add('hidden');
    if (el.viewProfile) el.viewProfile.classList.add('hidden');
    if (el.viewHistory) el.viewHistory.classList.add('hidden');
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
      ? new Date(u.signed_in_at * 1000).toLocaleString()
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
      el.historyTableBody.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:24px;">Loading processing history...</td></tr>';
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
    const dateStr = d.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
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
      el.historyTableBody.innerHTML = `<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:28px;">No ${filter === 'all' ? '' : escapeHtml(filter.toUpperCase()) + ' '}files processed yet.</td></tr>`;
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
              <span>📅 ${escapeHtml(grp.label)}</span>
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
            <td>${escapeHtml(it.engine_used || '—')}</td>
            <td>${escapeHtml(it.file_account || '—')}</td>
            <td style="font-size:0.78rem;color:var(--text-muted);">${escapeHtml(tm)}</td>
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
    state.currentStep = 1;
    renderAuthState();
    showToast('Signed out.', 'info');
  }

  function initTheme() {
    const savedTheme = localStorage.getItem('tally_theme');
    let theme = savedTheme;
    if (!theme) {
      theme = (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
    }
    applyTheme(theme);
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
    localStorage.setItem('tally_theme', theme);
  }

  function toggleTheme() {
    const nextTheme = state.currentTheme === 'light' ? 'dark' : 'light';
    applyTheme(nextTheme);
    showToast(`Switched to ${nextTheme === 'light' ? 'Light' : 'Dark'} mode`, 'info');
  }

  async function fetchTallyStatus() {
    try {
      const res = await fetch('/api/status');
      const json = await res.json();
      if (json.success && json.data) {
        const d = json.data;
        state.tallyOnline = d.online;
        state.isMock = d.is_mock;
        state.companyOpen = d.company_open !== undefined ? d.company_open : true;
        state.tallyEndpoint = d.endpoint;
        state.companyName = d.company || 'Primary Company';
        state.knownMasters = d.masters || [];

        // Update UI
        const needsCompany = d.online && !d.is_mock && !state.companyOpen;
        el.statusDot.className = `status-dot ${!d.online ? 'offline' : (needsCompany ? 'warning' : 'online')}`;
        el.statusEndpoint.textContent = d.online ? `Tally: ${d.endpoint}` : 'Tally: Offline';
        if (!d.online) {
          el.statusCompany.textContent = 'Not Connected (Open Tally Prime)';
          el.statusCompany.classList.remove('hidden');
          if (el.companySelect) el.companySelect.classList.add('hidden');
        } else if (needsCompany) {
          el.statusCompany.textContent = '⚠ Open a company in TallyPrime';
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
          showToast('Tally is online on port 9000, but no company is open. Please create or open a company in TallyPrime.', 'error');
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
    dz.addEventListener('click', () => el.fileInput.click());
    el.fileInput.addEventListener('change', (e) => {
      const files = e.target.files;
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
    if (el.engineBtnBaidu && el.engineBtnLlm) {
      el.engineBtnBaidu.addEventListener('click', () => setEngine('baidu'));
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
      renderVouchers();
    });

    el.voucherTypeFilterTabs.addEventListener('click', (e) => {
      if (e.target.classList.contains('filter-tab')) {
        el.voucherTypeFilterTabs.querySelectorAll('.filter-tab').forEach(t => t.classList.remove('active'));
        e.target.classList.add('active');
        state.activeFilter = e.target.dataset.vtype;
        renderVouchers();
      }
    });

    // Commit Button
    el.btnCommitToTally.addEventListener('click', handleCommitToTally);

    // Results Modal
    el.btnCloseResultsModal.addEventListener('click', () => el.resultsModal.classList.add('hidden'));
    el.btnFinishProcess.addEventListener('click', () => {
      el.resultsModal.classList.add('hidden');
      const allSucceeded = state.vouchers.length > 0 && state.vouchers.every(v => v._pushStatus === 'SUCCESS');
      if (allSucceeded) {
        clearDraftState();
        state.vouchers = [];
        state.currentFilename = '';
        state.fileAccount = null;
      }
      setStep(1);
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
          firstFailed.scrollIntoView({ behavior: 'smooth', block: 'center' });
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
  function getDraftStorageKey() {
    const email = (state.user && state.user.email) ? state.user.email.toLowerCase() : 'guest';
    return `tallybridge_draft_${email}`;
  }

  function saveDraftState() {
    if (!state.authenticated || !state.vouchers || !state.vouchers.length) return;
    try {
      const payload = {
        filename: state.currentFilename || 'Document',
        ocrEngine: state.ocrEngine,
        fileAccount: state.fileAccount,
        vouchers: state.vouchers,
        savedAt: Date.now(),
      };
      localStorage.setItem(getDraftStorageKey(), JSON.stringify(payload));
    } catch (err) {
      // Ignore storage quota errors
    }
  }

  function loadDraftState() {
    if (!state.authenticated) return null;
    try {
      const raw = localStorage.getItem(getDraftStorageKey());
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || !Array.isArray(parsed.vouchers) || parsed.vouchers.length === 0) return null;
      return parsed;
    } catch (err) {
      return null;
    }
  }

  function clearDraftState() {
    try {
      localStorage.removeItem(getDraftStorageKey());
    } catch (err) {
      // ignore
    }
  }

  function renderResumeDraftBanner() {
    if (!el.resumeDraftBanner) return;
    const draft = (state.vouchers && state.vouchers.length > 0)
      ? {
          filename: state.currentFilename || 'Document',
          vouchers: state.vouchers,
          savedAt: Date.now(),
        }
      : loadDraftState();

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

    el.resumeDraftTitle.textContent = `Resume "${draft.filename}"`;
    el.resumeDraftSub.textContent = `${parts.join(' • ')} — your edits and failed-record errors are preserved.`;
    el.resumeDraftBanner.classList.remove('hidden');
  }

  function resumeSavedDraft() {
    if (!state.vouchers || state.vouchers.length === 0) {
      const draft = loadDraftState();
      if (!draft) return;
      state.vouchers = draft.vouchers;
      state.currentFilename = draft.filename || 'Document';
      state.fileAccount = draft.fileAccount || null;
      if (draft.ocrEngine) state.ocrEngine = draft.ocrEngine;
    }
    el.currentDocFilename.textContent = state.currentFilename;
    if (el.hudEngineBadge) {
      const isLocal = state.ocrEngine === 'baidu';
      el.hudEngineBadge.textContent = isLocal ? '⚡ Local' : '☁️ Cloud';
      el.hudEngineBadge.style.color = isLocal ? 'var(--accent-emerald)' : 'var(--accent-primary)';
      el.hudEngineBadge.style.borderColor = isLocal ? 'rgba(16, 185, 129, 0.3)' : 'rgba(99, 102, 241, 0.3)';
    }
    setStep(2);
    renderFileAccountBar();
    recalculateVouchers();
    renderVouchers();
    saveDraftState();
  }

  function setEngine(engine) {
    state.ocrEngine = engine;
    if (engine === 'baidu') {
      if (el.engineBtnBaidu) el.engineBtnBaidu.classList.add('active');
      if (el.engineBtnLlm) el.engineBtnLlm.classList.remove('active');
      showToast('Processing Mode: Local (Offline)', 'info');
    } else {
      if (el.engineBtnLlm) el.engineBtnLlm.classList.add('active');
      if (el.engineBtnBaidu) el.engineBtnBaidu.classList.remove('active');
      showToast('Processing Mode: Cloud', 'info');
    }
  }

  function showParsingOverlay(filename) {
    const isLocal = state.ocrEngine === 'baidu';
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

  async function handleFileUpload(file) {
    state.currentFilename = file.name;
    showParsingOverlay(file.name);

    const reader = new FileReader();
    reader.onload = async function (evt) {
      const b64Data = evt.target.result;
      const pdfPassword = el.pdfPassword.value.trim() || undefined;

      try {
        const res = await fetch('/api/parse', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            filename: file.name,
            file_data: b64Data,
            pdf_password: pdfPassword,
            ocr_engine: state.ocrEngine,
          }),
        });

        const json = await res.json();
        hideParsingOverlay();

        if (json.success) {
          handleParseSuccess(json);
        } else {
          showToast(json.error || 'Failed to parse document.', 'error');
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
          ocr_engine: state.ocrEngine,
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
    state.vouchers = json.vouchers || [];
    if (json.known_masters) {
      state.knownMasters = json.known_masters;
    }
    state.fileAccount = json.file_account || null;
    state.currentFilename = json.filename || '';
    el.currentDocFilename.textContent = json.filename;
    if (el.hudEngineBadge) {
      const isLocal = (json.engine_used && json.engine_used.includes('Baidu')) || state.ocrEngine === 'baidu';
      el.hudEngineBadge.textContent = isLocal ? '⚡ Local' : '☁️ Cloud';
      el.hudEngineBadge.style.color = isLocal ? 'var(--accent-emerald)' : 'var(--accent-primary)';
      el.hudEngineBadge.style.borderColor = isLocal ? 'rgba(16, 185, 129, 0.3)' : 'rgba(99, 102, 241, 0.3)';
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
        el.btnFileAccountToggleMode.textContent = '🔍 Select Existing Ledger';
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
  function recalculateVouchers() {
    let globalDr = 0.0;
    let globalCr = 0.0;
    let allBalanced = true;

    state.vouchers.forEach((v, idx) => {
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

      if (!v.is_balanced) allBalanced = false;

      globalDr += vDr;
      globalCr += vCr;
    });

    // Calculate matched vs new ledgers
    const masterSet = new Set((state.knownMasters || []).map(m => m.toLowerCase().trim()));
    const matchedLedgers = new Set();
    const newLedgers = new Set();

    state.vouchers.forEach(v => {
      (v.entries || []).forEach(e => {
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
    if (elMatched) elMatched.textContent = `✔ ${matchedLedgers.size} Matched`;
    if (elNew) elNew.textContent = `+ ${newLedgers.size} New`;

    // Update HUD
    el.hudVouchersCount.textContent = state.vouchers.length;
    el.hudTotalDr.textContent = `₹${globalDr.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    el.hudTotalCr.textContent = `₹${globalCr.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    el.commitCountLabel.textContent = state.vouchers.length;

    if (allBalanced && state.vouchers.length > 0) {
      el.hudBalanceBadge.className = 'balance-indicator-badge balanced';
      el.hudBalanceBadge.innerHTML = '<span class="badge-icon">✔</span> 100% BALANCED';
      el.btnCommitToTally.disabled = false;
    } else {
      el.hudBalanceBadge.className = 'balance-indicator-badge unbalanced';
      el.hudBalanceBadge.innerHTML = '<span class="badge-icon">⚠</span> UNBALANCED';
      el.btnCommitToTally.disabled = false;
    }
    saveDraftState();
  }

  function renderVouchers() {
    const list = el.vouchersList;
    list.innerHTML = '';

    const filtered = state.vouchers.filter(v => {
      // Type filter
      if (state.activeFilter !== 'ALL' && v.voucher_type !== state.activeFilter) {
        return false;
      }
      // Search query
      if (state.searchQuery) {
        const q = state.searchQuery;
        const party = (v.matched_party_ledger || v.party_ledger || '').toLowerCase();
        const narration = (v.narration || '').toLowerCase();
        const ref = (v.reference || '').toLowerCase();
        const hasEntry = v.entries.some(e => (e.ledger || '').toLowerCase().includes(q));
        if (!party.includes(q) && !narration.includes(q) && !ref.includes(q) && !hasEntry) {
          return false;
        }
      }
      return true;
    });

    if (filtered.length === 0) {
      list.innerHTML = `
        <div style="text-align: center; padding: 48px; color: var(--text-dim); background: var(--bg-surface); border-radius: var(--radius-lg); border: 1px dashed var(--border-subtle);">
          <p style="font-size: 1rem; font-weight: 600;">No vouchers match the current filter or search criteria.</p>
        </div>
      `;
      return;
    }

    filtered.forEach((v) => {
      const realIndex = state.vouchers.indexOf(v);
      const card = createVoucherCardElement(v, realIndex);
      list.appendChild(card);
    });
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

    const postedBadgeHtml = v._pushStatus === 'SUCCESS'
      ? `<span class="vcard-posted-badge">✔ Posted</span>`
      : '';

    const errorBannerHtml = v._pushStatus === 'FAILED'
      ? `<div class="vcard-push-error-banner">
           <div class="vcard-push-error-msg">
             <div>
               <span class="error-source-pill ${v._pushErrorSource === 'USER' ? 'source-user' : 'source-tally'}">
                 ${v._pushErrorSource === 'USER' ? '👤 User / Data Error' : '🖥️ Tally Error'}
               </span>
               <div><strong>${escapeHtml(v._pushError || 'Failed to create voucher in Tally.')}</strong></div>
               ${v._pushErrorHint ? `<div class="error-hint-sub">💡 ${escapeHtml(v._pushErrorHint)}</div>` : ''}
             </div>
           </div>
           <button type="button" class="btn-retry-voucher" data-retry-v="${index}">↻ Retry Voucher</button>
         </div>`
      : (v._pushStatus === 'SUCCESS'
        ? `<div class="vcard-push-success-banner">
             <span>✔ Successfully created in Tally — marked as posted and skipped on retry.</span>
           </div>`
        : '');

    // Format Date for input (YYYY-MM-DD or raw YYYYMMDD)
    let displayDate = v.date;
    if (v.date && v.date.length === 8 && !v.date.includes('-')) {
      displayDate = `${v.date.substring(0, 4)}-${v.date.substring(4, 6)}-${v.date.substring(6, 8)}`;
    }

    // Determine if this voucher can use Clean Single-Row Mode (1 file-account line + 1 counterparty line)
    const fileAcctEntries = (v.entries || []).filter(e => e.is_file_account);
    const isSimpleBankVoucher = (v.entries || []).length === 2 && fileAcctEntries.length === 1;
    const isCompactMode = isSimpleBankVoucher && !v._showDoubleEntry;

    const doubleEntryToggleHtml = isSimpleBankVoucher
      ? `<button type="button" class="btn-toggle-double-entry" data-toggle-de="${index}" title="${isCompactMode ? 'Show both Dr & Cr lines (including bank account)' : 'Switch to clean 1-line view'}">
           ${isCompactMode ? '👁 Double-Entry' : '✨ Clean View'}
         </button>`
      : '';

    const flagsHtml = (v.compliance_flags && v.compliance_flags.length)
      ? `<div class="compliance-flags-strip">${v.compliance_flags.map(f =>
          `<span class="compliance-flag-pill ${escapeHtml(f.severity || 'info')}" title="${escapeHtml(f.code || '')}">${f.severity === 'error' ? '✖' : '⚠'} ${escapeHtml(f.message)}</span>`
        ).join('')}</div>`
      : '';

    const saveRuleBtnHtml = `<button type="button" class="btn-save-rule-mini" data-save-rule="${index}" title="Save vendor/keyword -> Tally Ledger rule for future uploads">🧠 Save Rule</button>`;
    const waQuickBtnHtml = `<button type="button" class="btn-save-rule-mini" data-wa-voucher="${index}" title="Share invoice / payment reminder on WhatsApp">💬 WhatsApp</button>`;

    card.innerHTML = `
      <div class="vcard-header">
        <div class="vcard-header-left">
          <span class="vcard-index">#${index + 1}</span>
          <select class="vtype-select ${v.voucher_type}" data-field="voucher_type">
            ${typeOptions}
          </select>
          <input type="date" class="vcard-date-input" value="${escapeHtml(displayDate)}" data-field="date" title="Voucher Date">
          <input type="text" class="vcard-ref-input" value="${escapeHtml(v.reference || '')}" placeholder="Ref / Cheque #" data-field="reference" style="width: 130px;">
          ${v.source_file ? `<span class="badge" title="Source file">${escapeHtml(v.source_file)}</span>` : ''}
        </div>
        <div class="vcard-header-right">
          ${postedBadgeHtml}
          ${waQuickBtnHtml}
          ${saveRuleBtnHtml}
          ${doubleEntryToggleHtml}
          ${balanceHtml}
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
              <th style="width: 50%;">${isCompactMode ? 'Party / Expense / Income Ledger' : 'Ledger Account & Tally Mapping'}</th>
              <th style="width: 20%;">Category (Tally Group)</th>
              <th style="width: 11%;">Dr / Cr</th>
              <th style="width: 15%; text-align: right;">Amount (₹)</th>
              <th style="width: 4%;"></th>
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

    // Tally Groups
    const tallyGroups = [
      'Sundry Debtors',
      'Sundry Creditors',
      'Indirect Expenses',
      'Direct Expenses',
      'Indirect Incomes',
      'Direct Incomes',
      'Bank Accounts',
      'Cash-in-hand',
      'Current Assets',
      'Current Liabilities',
      'Duties & Taxes',
      'Sales Accounts',
      'Purchase Accounts'
    ];
    const currentGroup = entry.parent_group || (isDr ? 'Indirect Expenses' : 'Indirect Incomes');

    // Group column display
    let groupColHtml = '';
    if (isFileAccount) {
      groupColHtml = `<span class="parent-group-pill" title="File-level Bank / Primary Account Group">${currentGroup}</span>`;
    } else if (isNew) {
      const opts = tallyGroups.map(g => `<option value="${g}" ${g === currentGroup ? 'selected' : ''}>${g}</option>`).join('');
      groupColHtml = `
        <select class="parent-group-select" data-e-group="${eIdx}" title="Select Tally Group for this new ledger">
          ${opts}
        </select>
      `;
    } else {
      groupColHtml = `<span class="parent-group-pill" title="Existing Tally Master Group">${currentGroup}</span>`;
    }

    // Ledger column sub-bar
    let subBarHtml = '';
    if (isFileAccount) {
      subBarHtml = `
        <div class="ledger-mode-bar mode-file-account">
          <div class="mode-info">
            <span class="status-tag tag-file-account">🏦 File Tally Account • Synced from top bar</span>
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
            🔍 Pick Existing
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
          el.fileAccountInput.scrollIntoView({ behavior: 'smooth', block: 'center' });
          el.fileAccountInput.focus();
        }
      });
    } else {
      ledgerInput.addEventListener('input', (e) => {
        entry.ledger = e.target.value;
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
          entry.create_as_new = false;
          if (closest && closest.master) {
            entry.ledger = closest.master;
          }
          showToast(`Switched to Existing Ledger. Select from Tally masters.`, 'info');
        } else {
          entry.create_as_new = true;
          if (entry.raw_ledger_name) {
            entry.ledger = entry.raw_ledger_name;
          }
          showToast(`Switched to Create New Ledger in Tally.`, 'info');
        }
        recalculateVouchers();
        renderVouchers();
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
    });

    // Date input
    const dateInput = card.querySelector('.vcard-date-input');
    dateInput.addEventListener('change', (e) => {
      v.date = e.target.value.replace(/-/g, '');
    });

    // Reference
    const refInput = card.querySelector('.vcard-ref-input');
    refInput.addEventListener('input', (e) => {
      v.reference = e.target.value;
    });

    // Narration input
    const narrInput = card.querySelector('.narration-input');
    narrInput.addEventListener('input', (e) => {
      v.narration = e.target.value;
    });

    // Delete Voucher
    const delBtn = card.querySelector('.btn-delete-voucher');
    if (delBtn) {
      delBtn.addEventListener('click', () => {
        state.vouchers.splice(index, 1);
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
        parent_group: 'Cash-in-hand',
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

    if (v.is_balanced) {
      card.classList.remove('unbalanced-card');
    } else {
      card.classList.add('unbalanced-card');
    }

    const badgeWrap = card.querySelector('.vcard-header-right');
    const balanceHtml = v.is_balanced
      ? `<span class="vcard-balance-badge balanced">✔ Balanced</span>`
      : `<span class="vcard-balance-badge unbalanced">⚠ Diff ₹${v.diff.toFixed(2)}</span>
         <button class="btn-fix-balance" title="Auto-adjust entry to balance" data-fix="${index}">Fix</button>`;

    // Update only the balance badge & delete button
    badgeWrap.innerHTML = `
      ${balanceHtml}
      <button class="btn-delete-voucher" title="Delete voucher">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <polyline points="3 6 5 6 21 6"></polyline>
          <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>
        </svg>
      </button>
    `;

    const fixBtn = badgeWrap.querySelector('.btn-fix-balance');
    if (fixBtn) fixBtn.addEventListener('click', () => autoBalanceSingleVoucher(index));

    const delBtn = badgeWrap.querySelector('.btn-delete-voucher');
    if (delBtn) {
      delBtn.addEventListener('click', () => {
        state.vouchers.splice(index, 1);
        recalculateVouchers();
        renderVouchers();
      });
    }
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
  async function handleCommitToTally() {
    if (!state.vouchers.length) {
      showToast('No vouchers available to commit.', 'error');
      return;
    }

    // If some vouchers already succeeded and others failed, retry only the pending/failed ones
    const targetIndices = [];
    state.vouchers.forEach((v, idx) => {
      if (v._pushStatus !== 'SUCCESS') targetIndices.push(idx);
    });
    const indicesToPush = targetIndices.length > 0 ? targetIndices : state.vouchers.map((_, idx) => idx);
    const vouchersToPush = indicesToPush.map(idx => state.vouchers[idx]);

    const isOptional = el.checkIsOptional.checked;
    const autoCreate = el.checkAutoCreateMasters.checked;
    const eduMode = false;

    // Button loading state
    el.btnCommitToTally.disabled = true;
    const originalText = el.btnCommitText.innerHTML;
    el.btnCommitText.innerHTML = `Posting ${vouchersToPush.length} Vouchers...`;

    try {
      const res = await fetch('/api/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          vouchers: vouchersToPush,
          is_optional: isOptional,
          auto_create_masters: autoCreate,
          edu_mode: eduMode,
          company_name: state.companyName,
          filename: state.currentFilename,
        }),
      });

      const json = await res.json();
      el.btnCommitToTally.disabled = false;
      el.btnCommitText.innerHTML = originalText;

      if (!res.ok || !Array.isArray(json.results)) {
        const prefix = json.error_source === 'USER' ? '👤 User / Data Error: ' : '🖥️ Tally Error: ';
        const hint = json.error_hint ? ` — ${json.error_hint}` : '';
        showToast(`${prefix}${json.error || 'Failed to post to Tally.'}${hint}`, 'error');
        return;
      }

      // Map per-record status & error back onto each voucher card
      (json.results || []).forEach((r, i) => {
        const vIdx = indicesToPush[i];
        const v = state.vouchers[vIdx];
        if (!v) return;
        v._pushStatus = r.status === 'SUCCESS' ? 'SUCCESS' : 'FAILED';
        v._pushError = r.status === 'SUCCESS' ? '' : (r.message || 'Rejected by Tally XML Gateway.');
        v._pushErrorSource = r.error_source || 'TALLY';
        v._pushErrorHint = r.error_hint || '';
      });

      renderVouchers();
      saveDraftState();
      state.lastIngestionResult = json;
      showResultsModal(json);
    } catch (err) {
      el.btnCommitToTally.disabled = false;
      el.btnCommitText.innerHTML = originalText;
      showToast(`Error communicating with Tally Gateway: ${err.message}`, 'error');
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
        if (r.status === 'SUCCESS') {
          v._pushStatus = 'SUCCESS';
          v._pushError = '';
          v._pushErrorSource = '';
          v._pushErrorHint = '';
          showToast(`Voucher #${vIdx + 1} posted to Tally!`, 'success');
        } else {
          v._pushStatus = 'FAILED';
          v._pushError = r.message || 'Rejected by Tally XML Gateway.';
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
    const failCount = Number(data.failure_count || 0);

    if (el.resultsBadgeIcon && el.resultsModalTitle && el.resultsModalSubtitle) {
      if (okCount === 0 && failCount > 0) {
        el.resultsBadgeIcon.className = 'results-badge-icon error';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"></circle><line x1="15" y1="9" x2="9" y2="15"></line><line x1="9" y1="9" x2="15" y2="15"></line></svg>`;
        el.resultsModalTitle.textContent = 'Voucher Creation Failed';
        const firstErr = ((data.results || []).find(r => r.status !== 'SUCCESS') || {}).message || 'All vouchers failed to post.';
        el.resultsModalSubtitle.textContent = firstErr;
      } else if (okCount > 0 && failCount > 0) {
        el.resultsBadgeIcon.className = 'results-badge-icon warn';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line></svg>`;
        el.resultsModalTitle.textContent = `Partially Created (${okCount} of ${okCount + failCount} Vouchers)`;
        el.resultsModalSubtitle.textContent = `${okCount} succeeded (shown first below), ${failCount} failed — fix failed cards and retry`;
      } else {
        el.resultsBadgeIcon.className = 'results-badge-icon';
        el.resultsBadgeIcon.innerHTML = `<svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>`;
        el.resultsModalTitle.textContent = 'Vouchers Successfully Created!';
        el.resultsModalSubtitle.textContent = 'Ingested into Tally XML Gateway';
      }
    }

    if (el.btnReviewFailed) {
      if (failCount > 0) el.btnReviewFailed.classList.remove('hidden');
      else el.btnReviewFailed.classList.add('hidden');
    }

    el.resSuccessCount.textContent = okCount;
    el.resMastersCount.textContent = data.new_masters_created || 0;
    el.resFailCount.textContent = failCount;
    el.resModeBadge.textContent = data.is_optional ? 'OPTIONAL' : 'REGULAR';
    el.resModeBadge.style.color = data.is_optional ? 'var(--accent-cyan)' : 'var(--accent-purple)';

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
        ? `<span style="color: var(--accent-emerald); font-weight: 700;">✔ Created</span>`
        : `<span style="color: var(--accent-rose); font-weight: 700;">✘ Failed</span>`;
      const detailsHtml = isOk
        ? `<span class="result-ok-text">Posted</span>`
        : `<div class="result-error-text">
             <span class="error-source-pill ${r.error_source === 'USER' ? 'source-user' : 'source-tally'}">
               ${r.error_source === 'USER' ? '👤 User / Data Error' : '🖥️ Tally Error'}
             </span>
             <div>${escapeHtml(r.message || 'Unknown Tally error')}</div>
             ${r.error_hint ? `<div class="error-hint-sub">💡 ${escapeHtml(r.error_hint)}</div>` : ''}
           </div>`;

      tr.innerHTML = `
        <td>#${escapeHtml(r.index)}</td>
        <td>${escapeHtml(r.date)}</td>
        <td><strong>${escapeHtml(r.voucher_type)}</strong></td>
        <td>${escapeHtml(r.party_ledger)}</td>
        <td>₹${parseFloat(r.amount).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</td>
        <td><span style="font-size: 0.7rem; font-weight: 700; color: ${r.is_optional ? '#22D3EE' : '#CBD5E1'}">${r.is_optional ? 'Optional' : 'Regular'}</span></td>
        <td>${statusBadge}</td>
        <td>${detailsHtml}</td>
      `;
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
  function showAutocomplete(inputEl, candidates, onSelect) {
    const val = inputEl.value.toLowerCase().trim();
    if (!val || candidates.length === 0) {
      closeAutocomplete();
      return;
    }

    const matches = candidates.filter(c => c.toLowerCase().includes(val)).slice(0, 8);
    if (matches.length === 0) {
      closeAutocomplete();
      return;
    }

    const rect = inputEl.getBoundingClientRect();
    const portal = el.autocompletePortal;
    portal.innerHTML = '';
    portal.style.top = `${rect.bottom + window.scrollY + 4}px`;
    portal.style.left = `${rect.left + window.scrollX}px`;
    portal.style.width = `${Math.max(rect.width, 240)}px`;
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
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.innerHTML = `<span class="toast-msg">${escapeHtml(message)}</span>`;
    el.toastContainer.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(8px)';
      toast.style.transition = 'all 0.3s';
      setTimeout(() => toast.remove(), 300);
    }, 4000);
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

  async function handleBatchUpload(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    if (files.length === 1) return handleFileUpload(files[0]);

    showParsingOverlay(`Batch (${files.length} files)`, state.ocrEngine);
    try {
      const payloadFiles = [];
      for (const f of files) {
        const b64 = await readFileAsBase64(f);
        payloadFiles.push({ filename: f.name, file_data: b64 });
      }
      const pdfPassword = (document.getElementById('pdfPassword') || {}).value || '';
      const resp = await fetch('/api/parse/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          files: payloadFiles,
          pdf_password: pdfPassword || null,
          ocr_engine: state.ocrEngine,
        }),
      });
      const json = await resp.json();
      hideParsingOverlay();
      if (json.success) {
        handleParseSuccess(json);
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
      scoreEl.textContent = '🛡️ 100%';
      if (warnEl) warnEl.classList.add('hidden');
      return;
    }
    const score = audit.compliance_score ?? 100;
    const totalFlags = (audit.error_count || 0) + (audit.warning_count || 0);
    scoreEl.textContent = `🛡️ ${score}%`;
    scoreEl.className = `metric-pill ${score >= 85 ? 'matched' : 'new'}`;
    if (warnEl) {
      if (totalFlags > 0) {
        warnEl.textContent = `${totalFlags} Flag${totalFlags > 1 ? 's' : ''}`;
        warnEl.classList.remove('hidden');
      } else {
        warnEl.classList.add('hidden');
      }
    }
  }

  function switchSuiteTab(suite) {
    suiteState.activeSuite = suite;
    document.querySelectorAll('.suite-tab').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.suite === suite);
    });
    const stepper = document.querySelector('.stepper');
    if (stepper) stepper.style.visibility = suite === 'bridge' ? 'visible' : 'hidden';

    ['viewUpload', 'viewReview', 'viewProfile', 'viewHistory', 'viewGstr2b', 'viewMis', 'viewRules', 'viewStatutory'].forEach(id => {
      const node = document.getElementById(id);
      if (node) node.classList.add('hidden');
    });

    if (suite === 'bridge') {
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
    }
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
        <td style="font-family:var(--font-mono);font-size:0.75rem;">${escapeHtml(r.gstin || '-')}</td>
        <td>${escapeHtml(r.party_name)}</td>
        <td style="font-family:var(--font-mono);">${escapeHtml(r.invoice_no || '-')}</td>
        <td>${escapeHtml(r.invoice_date || '-')}</td>
        <td>${fmt(r.gstr2b_value)} <br><small class="text-dim-sm">Tax: ${fmt(r.gstr2b_tax)}</small></td>
        <td>${fmt(r.books_value)} <br><small class="text-dim-sm">Tax: ${fmt(r.books_tax)}</small></td>
        <td style="font-size:0.78rem;">${escapeHtml(r.note)}</td>
      </tr>
    `).join('') : '<tr><td colspan="8" style="text-align:center;padding:24px;">No records in this filter.</td></tr>';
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
      document.getElementById('misRunway').textContent = k.runway_months >= 99 ? '99+ mos' : `${k.runway_months} mos`;

      // Cashflow Chart
      const chart = document.getElementById('misCashflowChart');
      const series = json.cashflow_series || [];
      const maxVal = Math.max(1, ...series.map(s => Math.max(s.inflow, s.outflow)));
      chart.innerHTML = series.length ? series.map(s => `
        <div class="mis-bar-row">
          <span style="font-family:var(--font-mono);">${escapeHtml(s.period)}</span>
          <div class="mis-bar-track" title="Inflow: ${fmt(s.inflow)}"><div class="mis-bar-fill inflow" style="width:${Math.round((s.inflow / maxVal) * 100)}%"></div></div>
          <div class="mis-bar-track" title="Outflow: ${fmt(s.outflow)}"><div class="mis-bar-fill outflow" style="width:${Math.round((s.outflow / maxVal) * 100)}%"></div></div>
          <span style="text-align:right;font-family:var(--font-mono);color:${s.net >= 0 ? 'var(--accent-emerald)' : 'var(--accent-rose)'};">${fmt(s.net)}</span>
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
        ? arr.map(x => `<div class="mis-top-row"><span>${escapeHtml(x.ledger)}</span><strong style="font-family:var(--font-mono);">${fmt(x.amount)}</strong></div>`).join('')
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
        <td style="font-family:var(--font-mono);font-size:0.75rem;">${escapeHtml(r.gstin || '-')}</td>
        <td>${r.hits || 0}</td>
        <td><button type="button" class="btn-secondary" data-del-rule="${escapeHtml(r.id)}" style="padding:4px 10px;font-size:0.75rem;">Delete</button></td>
      </tr>
    `).join('') : '<tr><td colspan="6" style="text-align:center;padding:24px;">No saved ledger rules yet. Add one above or click "🧠 Save Rule" on any voucher!</td></tr>';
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
        <td style="font-family:var(--font-mono);">${fmt(c.gross_amount)}</td>
        <td><span class="recon-status-pill FUZZY_MATCH">${escapeHtml(c.label)}</span></td>
        <td style="font-family:var(--font-mono);color:var(--accent-amber);">${fmt(c.tds_amount)}</td>
        <td style="font-family:var(--font-mono);">${fmt(c.net_payable)}</td>
        <td><button type="button" class="btn-save-rule-mini" data-apply-tds="${c.voucher_index}" data-tds-section="${escapeHtml(c.section_code)}">Deduct &amp; Split TDS</button></td>
      </tr>
    `).join('') : '<tr><td colspan="7" style="text-align:center;padding:20px;">No threshold-crossing TDS candidates detected in staged vouchers.</td></tr>';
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

  // Start app
  window.addEventListener('DOMContentLoaded', () => {
    init();
    initSuiteModules();
  });
})();
