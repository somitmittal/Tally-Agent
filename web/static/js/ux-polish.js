/* ==========================================================================
   TALLYBRIDGE AI — ZERO-DEPENDENCY UX POLISH (ux-polish.js)
   Adds:
     1. Scroll-aware top-nav shadow (.is-scrolled)
     2. Escape-key closing for modals (#filePasswordModal, command palette)
     3. Instant Cmd/Ctrl + Shift + K Command Palette to jump anywhere in 1 keystroke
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
    ...Array.from(document.querySelectorAll('#suiteNavBar [data-suite]'), button => ({
      label: button.querySelector('.tb-nav-label')?.textContent.trim() || button.textContent.trim(),
      hint: 'Workspace',
      run: () => button.click(),
    })),
    { label: 'Connect TallyPrime (Download & Guide)', hint: 'Page', run: () => { window.location.href = '/connector'; } },
    { label: 'Toggle Light / Dark Theme', hint: 'Action', run: () => { const b = document.getElementById('btnThemeToggle') || document.querySelector('.btn-theme-toggle'); if (b) b.click(); } },
  ];

  const palette = document.getElementById('quickJump');
  const input = document.getElementById('jumpInput');
  const list = document.getElementById('jumpList');
  let active = 0, filtered = ACTIONS;

  function highlight(index, scroll = false) {
    const option = list.children[index];
    if (!filtered[index] || !option) return;
    list.children[active]?.setAttribute('aria-selected', 'false');
    active = index;
    option.setAttribute('aria-selected', 'true');
    input.setAttribute('aria-activedescendant', option.id);
    if (scroll) option.scrollIntoView({block: 'nearest'});
  }

  function search() {
    const query = input.value.trim().toLowerCase();
    filtered = ACTIONS.filter(action => (action.label + ' ' + action.hint).toLowerCase().includes(query));
    list.replaceChildren();
    input.removeAttribute('aria-activedescendant');
    if (!filtered.length) {
      const empty = document.createElement('li');
      empty.textContent = 'No matching commands';
      empty.setAttribute('role', 'status');
      list.append(empty);
      return;
    }
    filtered.forEach((action, index) => {
      const option = document.createElement('li');
      option.id = 'jumpOption' + index;
      option.className = 'tb-cmd-item';
      option.setAttribute('role', 'option');
      option.textContent = action.label;
      const hint = document.createElement('span');
      hint.className = 'tb-cmd-kbd';
      hint.textContent = action.hint;
      option.append(hint);
      option.addEventListener('pointermove', () => highlight(index));
      option.addEventListener('click', () => { palette.close(); action.run(); });
      list.append(option);
    });
    highlight(0, true);
  }

  input.addEventListener('input', search);
  input.addEventListener('keydown', e => {
    if (e.isComposing || !filtered.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const direction = e.key === 'ArrowDown' ? 1 : -1;
      highlight((active + direction + filtered.length) % filtered.length, true);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      list.children[active].click();
    }
  });
  palette.addEventListener('click', e => {
    if (e.target !== palette) return;
    const box = palette.getBoundingClientRect();
    if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) palette.close();
  });

  document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === 'k' && window.TB?.state.authenticated) {
      e.preventDefault();
      if (palette.open) return palette.close();
      if (document.querySelector('dialog[open], [aria-modal=true]:not(.hidden), .tb-nav-open')) return;
      palette.showModal();
      input.value = '';
      search();
      input.focus();
    }
    if (e.key === 'Escape' && !document.querySelector('dialog[open]')) {
      document.getElementById('filePasswordModal')?.classList.add('hidden');
    }
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindScrollNav);
  } else {
    bindScrollNav();
  }
})();
