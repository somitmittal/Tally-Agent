/* ==========================================================================
   TALLYBRIDGE AI — ZERO-DEPENDENCY UX POLISH (ux-polish.js)
   Adds:
     1. Scroll-aware top-nav shadow (.is-scrolled)
     2. Escape-key closing for modals (#filePasswordModal, command palette)
     3. Instant Cmd/Ctrl + K Command Palette to jump anywhere in 1 keystroke
   ========================================================================== */
(function () {
  'use strict';

  // 1. Scroll-aware frosted header
  function bindScrollNav() {
    const nav = document.querySelector('.top-nav');
    if (!nav) return;
    const onScroll = () => {
      nav.classList.toggle('is-scrolled', window.scrollY > 8);
    };
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
  }

  // 2. Command Palette actions
  const ACTIONS = [
    { label: 'Home dashboard', hint: 'Route', run: () => { window.location.hash = '#/home'; } },
    { label: 'Stuck-Money Desk', hint: 'Route', run: () => { window.location.hash = '#/stuck-money'; } },
    { label: 'Vouchers & Upload', hint: 'Route', run: () => { window.location.hash = '#/vouchers'; } },
    { label: 'GST Month-End Close', hint: 'Route', run: () => { window.location.hash = '#/gst-close'; } },
    { label: 'Income Tax & TDS', hint: 'Route', run: () => { window.location.hash = '#/income-tax'; } },
    { label: 'Imports & Statements', hint: 'Route', run: () => { window.location.hash = '#/imports'; } },
    { label: 'Connect TallyPrime (Download & Guide)', hint: 'Page', run: () => { window.location.href = '/connector'; } },
    { label: 'Toggle Light / Dark Theme', hint: 'Action', run: () => { const b = document.getElementById('btnThemeToggle') || document.querySelector('.btn-theme-toggle'); if (b) b.click(); } },
  ];

  let backdrop, input, listEl, activeIdx = 0, filtered = ACTIONS.slice();

  function buildPalette() {
    if (backdrop) return;
    backdrop = document.createElement('div');
    backdrop.className = 'tb-cmd-backdrop hidden';
    backdrop.setAttribute('role', 'dialog');
    backdrop.setAttribute('aria-modal', 'true');
    backdrop.setAttribute('aria-label', 'Quick jump command palette');
    backdrop.innerHTML =
      '<div class="tb-cmd-dialog">' +
        '<input type="text" class="tb-cmd-input" placeholder="Jump to a workspace, page, or action…" autocomplete="off">' +
        '<ul class="tb-cmd-list"></ul>' +
        '<div class="tb-cmd-footer"><span>↑↓ Navigate · Enter Open</span><span>Esc Close</span></div>' +
      '</div>';
    document.body.appendChild(backdrop);

    input = backdrop.querySelector('.tb-cmd-input');
    listEl = backdrop.querySelector('.tb-cmd-list');

    backdrop.addEventListener('click', (e) => {
      if (e.target === backdrop) closePalette();
    });
    input.addEventListener('input', () => {
      const q = input.value.trim().toLowerCase();
      filtered = ACTIONS.filter((a) => !q || a.label.toLowerCase().includes(q) || a.hint.toLowerCase().includes(q));
      activeIdx = 0;
      renderList();
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        activeIdx = Math.min(filtered.length - 1, activeIdx + 1);
        renderList();
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        activeIdx = Math.max(0, activeIdx - 1);
        renderList();
      } else if (e.key === 'Enter' && filtered[activeIdx]) {
        e.preventDefault();
        const act = filtered[activeIdx];
        closePalette();
        act.run();
      }
    });
  }

  function renderList() {
    listEl.innerHTML = '';
    if (!filtered.length) {
      const li = document.createElement('li');
      li.className = 'tb-cmd-item';
      li.style.opacity = '0.6';
      li.textContent = 'No matching commands';
      listEl.appendChild(li);
      return;
    }
    filtered.forEach((act, idx) => {
      const li = document.createElement('li');
      li.className = 'tb-cmd-item' + (idx === activeIdx ? ' active' : '');
      li.innerHTML = '<span>' + act.label + '</span><span class="tb-cmd-kbd">' + act.hint + '</span>';
      li.addEventListener('mouseenter', () => { activeIdx = idx; renderList(); });
      li.addEventListener('click', () => { closePalette(); act.run(); });
      listEl.appendChild(li);
    });
  }

  function openPalette() {
    buildPalette();
    input.value = '';
    filtered = ACTIONS.slice();
    activeIdx = 0;
    renderList();
    backdrop.classList.remove('hidden');
    setTimeout(() => input.focus(), 20);
  }

  function closePalette() {
    if (backdrop) backdrop.classList.add('hidden');
  }

  // 3. Global keyboard shortcuts
  document.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (backdrop && !backdrop.classList.contains('hidden')) closePalette();
      else openPalette();
      return;
    }
    if (e.key === 'Escape') {
      if (backdrop && !backdrop.classList.contains('hidden')) {
        closePalette();
        return;
      }
      const pwModal = document.getElementById('filePasswordModal');
      if (pwModal && !pwModal.classList.contains('hidden')) {
        pwModal.classList.add('hidden');
      }
    }
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindScrollNav);
  } else {
    bindScrollNav();
  }
})();
