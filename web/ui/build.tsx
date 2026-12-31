// Render only the React-owned regions. Python and Tauri serve the same static page.
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { CacheProvider } from '@emotion/react';
import createCache from '@emotion/cache';
import { copyFileSync, readFileSync, writeFileSync } from 'node:fs';
import { Overview, AgentInbox, Copilot } from './agent/Agent';
import { PublicHeader, PublicFooter, AdminLogin, SignedIn } from './public/Public';
import { Connector } from './public/Connector';
import { buttonBase, variants } from './shared';
import { Entry } from './workspace/Entry';
import { headings, QuickJump } from './workspace/Pages';
import { Welcome } from './auth/Welcome';

const cache = createCache({key: 'kit'});
cache.compat = true;
function renderPage(file:string, regions:Record<string,React.ReactNode>) {
  let page = readFileSync(file, 'utf8');
  for (const [name, component] of Object.entries(regions)) {
    const start = `<!-- build:${name} -->`, end = `<!-- /build:${name} -->`;
    const before = page.indexOf(start), after = page.indexOf(end);
    if (before < 0 || after < before) throw new Error(`Missing build markers for ${name}`);
    const html = renderToStaticMarkup(<CacheProvider value={cache}>{component}</CacheProvider>);
    page = page.slice(0, before + start.length) + '\n' + html.replace(/><(section|form|dialog|nav|footer|article|main|template|h[1-3])\b/g, '>\n<$1') + '\n' + page.slice(after);
  }
  writeFileSync(file, page);
}

renderPage('web/static/index.html', {
  ...headings, quickJump: <QuickJump/>, entry: <Entry/>, welcome: <Welcome/>, overview: <Overview/>, agent: <AgentInbox/>, copilot: <Copilot/>
});
renderPage('web/static/desktop-signin.html', {signedIn: <SignedIn/>});
for (const page of ['support','terms','privacy','connector','admin','demo/storyboard']) {
  renderPage('web/static/' + page + '.html', {
    publicHeader: <PublicHeader page={page}/>, publicFooter: <PublicFooter/>,
    ...(page === 'connector' && {connector:<Connector/>}),
    ...(page === 'admin' && {adminLogin:<AdminLogin/>}),
  });
}
// Limit Tailwind's reset to the migrated regions. Existing desks rely on
// browser defaults, particularly for headings, tables and form controls.
const reset = readFileSync('node_modules/tailwindcss/preflight.css', 'utf8');
const kit = Object.values(cache.inserted).filter(v => typeof v === 'string').join('\n');
writeFileSync('web/ui/kit.generated.css', `
  @layer base { @scope (.public-page, #quickJump, #viewAuth, #viewHome, #viewAgentInbox, #copilotBackdrop) { ${reset} } }
  @layer kit { ${kit} }
  /* The server and client render some buttons from live accounting data.
     Apply the same kit recipes without replacing their event targets. */
  @layer components {
    :is(.btn-primary-commit,.btn-secondary,.btn-back,.admin button:not(.MuiButton-root)) {
      @apply ${buttonBase} px-4 py-2;
    }
    :is(.btn-secondary,.btn-back,.admin button:not(.primary,.MuiButton-root)) {
      @apply ${variants.outline};
    }
    :is(.btn-primary-commit,.admin button.primary) {
      @apply ${variants.primary} bg-none border-0;
    }
  }
`);

for (const font of ['Inter', 'Newsreader']) {
  const name = font.toLowerCase();
  const source = `node_modules/@fontsource-variable/${name}`;
  copyFileSync(`${source}/LICENSE`, `web/static/fonts/${font}-LICENSE.txt`);
  for (const style of font === 'Inter' ? ['normal'] : ['normal', 'italic']) {
    const file = `${name}-latin-wght-${style}.woff2`;
    copyFileSync(`${source}/files/${file}`, `web/static/fonts/${file}`);
  }
}
