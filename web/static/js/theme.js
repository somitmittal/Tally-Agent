// Run before loading CSS so every entry point paints in the same theme.
(() => {
  const root = document.documentElement;
  const requested = new URLSearchParams(location.search).get('theme');
  let saved;
  try { saved = localStorage.getItem('tally_theme'); } catch {}
  const theme = ['light', 'dark'].includes(requested) ? requested : saved;
  if (theme === 'light' || (!theme && matchMedia('(prefers-color-scheme: light)').matches)) {
    root.dataset.theme = 'light';
  }
  document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('publicTheme')?.addEventListener('click', () => {
      if (root.dataset.theme === 'light') delete root.dataset.theme;
      else root.dataset.theme = 'light';
      try { localStorage.setItem('tally_theme', root.dataset.theme || 'dark'); } catch {}
    });
  });
})();
