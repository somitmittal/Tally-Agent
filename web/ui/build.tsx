// Render EVERY UI region from React/coss DS into static HTML served by Python and Tauri.
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { copyFileSync, readFileSync, writeFileSync } from 'node:fs';
import { AgentInbox, Copilot, Overview } from './agent/Agent';
import { Welcome } from './auth/Welcome';
import { AdminConsole, AdminHeaderActions, AdminModal } from './public/Admin';
import { Connector } from './public/Connector';
import { PrivacyNotice, SupportNotice, TermsNotice } from './public/Legal';
import { AdminLogin, PublicFooter, PublicHeader, SignedIn } from './public/Public';
import { buttonBase } from './shared';
import {
  CaActions,
  CloseAuditBody,
  EntryPrivacyCard,
  EntryTopBanners,
  ExActions,
  ExportDeskBody,
  GstActions,
  GstCloseBody,
  IncomeTaxBody,
  ItActions,
} from './workspace/Desks';
import { Entry } from './workspace/Entry';
import { HomeExtras } from './workspace/HomeExtras';
import { headings, QuickJump } from './workspace/Pages';
import { ReviewBody } from './workspace/Review';
import {
  AccountPanel,
  ConfirmPostModal,
  FilePasswordModal,
  ParsingOverlay,
  ResultsModal,
  Sidebar,
  TallyWizard,
  TopNav,
} from './workspace/Shell';
import {
  ContactsBody,
  Gstr2bActions,
  Gstr2bBody,
  HistoryActions,
  HistoryBackButton,
  HistoryBody,
  ImportCentreBody,
  IntakeBody,
  MisActions,
  MisBody,
  ProfileBackButton,
  ProfileCard,
  RulesBody,
  StatutoryBody,
  StuckMoneyBody,
} from './workspace/SuiteViews';

function renderPage(file: string, regions: Record<string, React.ReactNode>) {
  let page = readFileSync(file, 'utf8');
  for (const [name, component] of Object.entries(regions)) {
    const start = `<!-- build:${name} -->`;
    const end = `<!-- /build:${name} -->`;
    const before = page.indexOf(start);
    const after = page.indexOf(end);
    if (before < 0 || after < before) throw new Error(`Missing build markers for ${name} in ${file}`);
    const html = renderToStaticMarkup(component);
    page =
      page.slice(0, before + start.length) +
      '\n' +
      html.replace(/><(section|form|dialog|nav|footer|article|main|template|h[1-3])\b/g, '>\n<$1') +
      '\n' +
      page.slice(after);
  }
  writeFileSync(file, page);
}

renderPage('web/static/index.html', {
  ...headings,
  welcome: <Welcome />,
  topNav: <TopNav />,
  sidebar: <Sidebar />,
  overview: <Overview />,
  homeExtras: <HomeExtras />,
  gstActions: <GstActions />,
  gstCloseBody: <GstCloseBody />,
  itActions: <ItActions />,
  incomeTaxBody: <IncomeTaxBody />,
  caActions: <CaActions />,
  closeAuditBody: <CloseAuditBody />,
  exActions: <ExActions />,
  exportDeskBody: <ExportDeskBody />,
  entryTopBanners: <EntryTopBanners />,
  entry: <Entry />,
  entryPrivacy: <EntryPrivacyCard />,
  filePasswordModal: <FilePasswordModal />,
  parsingOverlay: <ParsingOverlay />,
  reviewBody: <ReviewBody />,
  confirmPostModal: <ConfirmPostModal />,
  resultsModal: <ResultsModal />,
  profileBack: <ProfileBackButton />,
  profileCard: <ProfileCard />,
  historyBack: <HistoryBackButton />,
  historyActions: <HistoryActions />,
  historyBody: <HistoryBody />,
  gstr2bActions: <Gstr2bActions />,
  gstr2bBody: <Gstr2bBody />,
  misActions: <MisActions />,
  misBody: <MisBody />,
  rulesBody: <RulesBody />,
  statutoryBody: <StatutoryBody />,
  stuckMoneyBody: <StuckMoneyBody />,
  intakeBody: <IntakeBody />,
  importCentreBody: <ImportCentreBody />,
  agent: <AgentInbox />,
  contactsBody: <ContactsBody />,
  tallyWizard: <TallyWizard />,
  accountPanel: <AccountPanel />,
  quickJump: <QuickJump />,
  copilot: <Copilot />,
});

renderPage('web/static/desktop-signin.html', { signedIn: <SignedIn /> });

for (const page of ['support', 'terms', 'privacy', 'connector', 'admin', 'demo/storyboard']) {
  renderPage('web/static/' + page + '.html', {
    publicHeader: <PublicHeader page={page} />,
    publicFooter: <PublicFooter />,
    ...(page === 'support' && { supportNotice: <SupportNotice /> }),
    ...(page === 'terms' && { termsNotice: <TermsNotice /> }),
    ...(page === 'privacy' && { privacyNotice: <PrivacyNotice /> }),
    ...(page === 'connector' && { connector: <Connector /> }),
    ...(page === 'admin' && {
      adminHeaderActions: <AdminHeaderActions />,
      adminLogin: <AdminLogin />,
      adminConsole: <AdminConsole />,
      adminModal: <AdminModal />,
    }),
  });
}

// Apply Tailwind preflight scoped across every page/workspace region so the
// entire UI shares consistent coss UI resets while preserving legacy cascade order.
const reset = readFileSync('node_modules/tailwindcss/preflight.css', 'utf8');
writeFileSync(
  'web/ui/kit.generated.css',
  `
  @layer base {
    @scope (.public-page, #workspace, #quickJump, #viewAuth, #copilotBackdrop, #modalBackdrop) {
      ${reset}
    }
  }
  /* Dynamic JS/server-rendered controls share exact coss UI button recipes. */
  @layer components {
    :is(.btn-primary-commit,.btn-primary,.btn-secondary,.btn-back,.admin button:not([data-slot=button])) {
      @apply ${buttonBase} px-4 py-2;
    }
    :is(.btn-secondary,.btn-back,.admin button:not(.primary,.danger,[data-slot=button])) {
      @apply border border-input bg-popover not-dark:bg-clip-padding text-foreground shadow-xs/5 hover:bg-accent/50 dark:bg-input/32 dark:hover:bg-input/64;
    }
    :is(.btn-primary-commit,.btn-primary,.admin button.primary:not([data-slot=button])) {
      @apply border border-primary bg-primary bg-none text-primary-foreground shadow-primary/20 shadow-xs hover:bg-primary/90;
    }
    .admin button.danger:not([data-slot=button]),
    .admin button.danger[data-slot=button] {
      @apply border border-destructive/32 bg-popover text-destructive-foreground shadow-xs/5 hover:border-destructive/50 hover:bg-destructive/6 dark:bg-input/32;
    }
    :is(.btn-secondary,.btn-back).tb-btn-sm,
    .btn-primary-commit.tb-btn-sm {
      @apply min-h-9 px-3 py-1.5 text-xs;
    }
  }
`,
);

for (const font of ['Inter', 'Newsreader']) {
  const name = font.toLowerCase();
  const source = `node_modules/@fontsource-variable/${name}`;
  copyFileSync(`${source}/LICENSE`, `web/static/fonts/${font}-LICENSE.txt`);
  for (const style of font === 'Inter' ? ['normal'] : ['normal', 'italic']) {
    const file = `${name}-latin-wght-${style}.woff2`;
    copyFileSync(`${source}/files/${file}`, `web/static/fonts/${file}`);
  }
}
