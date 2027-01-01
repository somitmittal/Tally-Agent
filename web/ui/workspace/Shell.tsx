import React from 'react';
import {
  ArrowLeftRight,
  CalendarCheck,
  Check,
  ChevronDown,
  CircleDollarSign,
  Download,
  FileBarChart,
  FileText,
  Globe,
  History,
  Home,
  Layers,
  Lock,
  LogOut,
  Mail,
  Menu,
  Moon,
  Plug,
  Receipt,
  RefreshCw,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Sun,
  User,
  Users,
  Wallet,
  X,
} from 'lucide-react';
import {
  Badge,
  Button as CossButton,
  Card,
  Input,
  Select,
  Separator,
  Spinner,
  Table,
  TableBody,
  TableHead,
  TableHeader,
  TableRow,
} from '../coss';
import { Button } from '../shared';

export function TopNav() {
  return (
    <header className="top-nav">
      <div className="nav-left">
        <CossButton
          variant="ghost"
          size="icon"
          className="tb-menu-btn hidden lg:hidden"
          id="btnMobileNav"
          aria-label="Open navigation menu"
          aria-expanded="false"
          aria-controls="suiteNavBar"
        >
          <Menu size={20} strokeWidth={2.2} aria-hidden="true" />
        </CossButton>
        <div className="brand">
          <img src="/static/images/mark.svg" width="36" height="36" alt="" />
          <div className="brand-text">
            <span className="brand-title">
              TallyBridge <span className="font-medium text-teal-700 dark:text-teal-300">AI</span>
            </span>
          </div>
        </div>
      </div>

      <div className="nav-center">
        <div className="stepper">
          <div className="step-item active" id="stepIndicator1">
            <span className="step-num">1</span>
            <span className="step-label">Upload File</span>
          </div>
          <div className="step-divider" />
          <div className="step-item" id="stepIndicator2">
            <span className="step-num">2</span>
            <span className="step-label">Review &amp; Edit</span>
          </div>
          <div className="step-divider" />
          <div className="step-item" id="stepIndicator3">
            <span className="step-num">3</span>
            <span className="step-label">Post to Tally</span>
          </div>
        </div>
      </div>

      <div className="nav-right">
        <Badge
          variant="warning"
          className="tb-demo-badge hidden"
          id="demoBadge"
          title="You are exploring with invented sample data"
        >
          Demo
        </Badge>
        <label className="tb-client-switch tb-ws-switch hidden" id="workspaceSwitchWrap">
          <span className="tb-switch-label">Workspace</span>
          <Select id="globalWorkspaceSelect" size="sm" aria-label="Active workspace" />
        </label>
        <label className="tb-client-switch hidden" id="clientSwitchWrap">
          <span className="tb-switch-label">Client</span>
          <Select id="globalClientSelect" size="sm" aria-label="Active client across desks">
            <option value="">All clients</option>
          </Select>
        </label>

        <Card className="tally-status-card flex-row items-center gap-2 rounded-lg p-1.5" id="tallyStatusCard">
          <CossButton
            variant="ghost"
            className="flex h-auto min-w-0 flex-1 items-center gap-2 border-0 bg-transparent p-0 text-left text-inherit shadow-none hover:bg-transparent"
            id="tallyStatusPill"
            aria-label="Tally connection status — tap for guided setup"
            title="Tally connection — click for guided setup"
            aria-haspopup="dialog"
          >
            <span className="status-dot offline" id="statusDot" />
            <span className="tally-short" aria-hidden="true">
              Tally
            </span>
            <div className="status-info">
              <div className="status-headline">
                <span className="status-name" id="statusEndpoint">
                  Tally not connected
                </span>
              </div>
              <span className="company-name" id="statusCompany">
                Click to connect Tally
              </span>
            </div>
            <span className="tally-setup-cta" id="tallySetupCta">
              Set up
            </span>
          </CossButton>
          <Select
            id="companySelect"
            size="sm"
            containerClassName="company-select-wrap w-auto shrink-0"
            className="company-select hidden"
            aria-label="Switch active Tally company"
            title="Switch active Tally company"
          />
        </Card>

        <CossButton
          variant="secondary"
          size="sm"
          className="ai-engine-pill hidden"
          id="creditsPill"
          title="Credits balance — parsing and review included; 1 credit per voucher posted to Tally"
        >
          Credits: —
        </CossButton>
        <CossButton
          variant="secondary"
          size="sm"
          className="ai-engine-pill"
          id="aiEnginePill"
          title="Processing — Local, Cloud or Offline rules"
        >
          Offline rules
        </CossButton>
        <CossButton
          variant="outline"
          className="ai-cmdk-btn"
          id="btnCopilot"
          aria-haspopup="dialog"
          aria-label="Ask AI"
          title="Ask TallyBridge (Ctrl/⌘ K)"
        >
          <Sparkles size={14} className="text-primary" aria-hidden="true" /> Ask AI <kbd>⌘K</kbd>
        </CossButton>
        <CossButton
          variant="outline"
          className="btn-theme-toggle"
          id="btnThemeToggle"
          aria-label="Toggle light or dark mode"
          title="Toggle Light / Dark mode"
        >
          <Sun size={15} className="theme-icon-sun" aria-hidden="true" />
          <Moon size={15} className="theme-icon-moon" aria-hidden="true" />
          <span id="themeToggleText">Light</span>
        </CossButton>
      </div>

      {/* Signed-In User Profile Menu — direct child of <header> after .nav-right */}
      <div className="user-menu-wrap hidden" id="userMenuWrap">
        <CossButton
          variant="outline"
          className="user-profile-pill h-auto sm:h-auto"
          id="userProfilePill"
          aria-label="Account menu"
          aria-haspopup="true"
          aria-expanded="false"
          title="Account & History"
        >
          <img
            className="user-avatar hidden"
            id="userAvatar"
            alt="User avatar"
            referrerPolicy="no-referrer"
          />
          <span className="user-avatar-fallback" id="userAvatarFallback">
            U
          </span>
          <div className="user-meta">
            <span className="user-name" id="userNameLabel">
              User
            </span>
            <span className="user-email user-workspace" id="userWorkspaceLabel" />
            <span className="user-email hidden" id="userEmailLabel" />
          </div>
          <ChevronDown size={14} className="user-menu-chevron" aria-hidden="true" />
        </CossButton>

        <div className="user-dropdown hidden" id="userProfileDropdown" role="menu" data-slot="menu-popup">
          <div className="user-dropdown-header">
            <img
              className="user-dropdown-avatar hidden"
              id="dropdownAvatar"
              alt="User avatar"
              referrerPolicy="no-referrer"
            />
            <span className="user-dropdown-avatar-fallback" id="dropdownAvatarFallback">
              U
            </span>
            <div className="user-dropdown-identity">
              <span className="user-dropdown-name" id="dropdownUserName">
                User
              </span>
              <span className="user-dropdown-email" id="dropdownUserEmail" />
              <span className="user-dropdown-email" id="dropdownWorkspaceLabel" />
            </div>
          </div>
          <Separator className="user-dropdown-divider" />
          <CossButton variant="ghost" className="user-dropdown-item h-auto w-full justify-start whitespace-normal sm:h-auto" id="btnMenuProfile" role="menuitem">
            <span className="dropdown-item-icon">
              <User size={15} aria-hidden="true" />
            </span>
            <span className="dropdown-item-text">
              <span className="dropdown-item-title">Profile</span>
              <span className="dropdown-item-sub">Account details</span>
            </span>
          </CossButton>
          <CossButton variant="ghost" className="user-dropdown-item h-auto w-full justify-start whitespace-normal sm:h-auto" id="btnMenuHistory" role="menuitem">
            <span className="dropdown-item-icon">
              <History size={15} aria-hidden="true" />
            </span>
            <span className="dropdown-item-text">
              <span className="dropdown-item-title">History</span>
              <span className="dropdown-item-sub">Day-wise processed files</span>
            </span>
          </CossButton>
          <CossButton variant="ghost" className="user-dropdown-item h-auto w-full justify-start whitespace-normal sm:h-auto" id="btnMenuCredits" role="menuitem">
            <span className="dropdown-item-icon">
              <CircleDollarSign size={15} aria-hidden="true" />
            </span>
            <span className="dropdown-item-text">
              <span className="dropdown-item-title">Credits &amp; plans</span>
              <span className="dropdown-item-sub" id="menuCreditsSub">
                Balance and top-ups
              </span>
            </span>
          </CossButton>
          <CossButton variant="ghost" className="user-dropdown-item h-auto w-full justify-start whitespace-normal sm:h-auto" id="btnMenuConnector" role="menuitem">
            <span className="dropdown-item-icon">
              <Plug size={15} aria-hidden="true" />
            </span>
            <span className="dropdown-item-text">
              <span className="dropdown-item-title">Connectors</span>
              <span className="dropdown-item-sub">
                Tally, Odoo, Zoho, QuickBooks, Xero &amp; file import
              </span>
            </span>
          </CossButton>
          <CossButton variant="ghost" className="user-dropdown-item h-auto w-full justify-start whitespace-normal sm:h-auto" id="btnMenuSecurity" role="menuitem">
            <span className="dropdown-item-icon">
              <Lock size={15} aria-hidden="true" />
            </span>
            <span className="dropdown-item-text">
              <span className="dropdown-item-title">Account security</span>
              <span className="dropdown-item-sub">Verify email, change password</span>
            </span>
          </CossButton>
          <Separator className="user-dropdown-divider" />
          <CossButton variant="ghost" className="user-dropdown-item danger h-auto w-full justify-start whitespace-normal text-destructive-foreground hover:bg-destructive/8 hover:text-destructive-foreground sm:h-auto" id="btnLogout" role="menuitem">
            <span className="dropdown-item-icon">
              <LogOut size={15} aria-hidden="true" />
            </span>
            <span className="dropdown-item-text">
              <span className="dropdown-item-title">Sign out</span>
            </span>
          </CossButton>
        </div>
      </div>
    </header>
  );
}

const navPrimary = [
  ['home', Home, 'Home', 'Home — today across clients'],
  ['agentinbox', Sparkles, 'Agent inbox', 'Agent inbox — decisions your agents prepared'],
  ['stuckmoney', Wallet, 'Money to recover', 'Money to recover — blocked and overdue queue'],
  ['bridge', Layers, 'Create entries', 'Create entries — any document to review-ready vouchers'],
  ['importcentre', Download, 'Inbox', 'Inbox — client files, preview before commit'],
  ['intake', CalendarCheck, 'Month-end check', 'Month-end check — completeness before posting'],
  ['contacts', Users, 'Contacts', 'Contacts and follow-ups'],
] as const;

const navCompliance = [
  ['gstclose', Receipt, 'GST month-end', 'GST monthly close'],
  ['incometax', FileText, 'Income tax / TDS', 'Income Tax and TDS desk'],
  ['closeaudit', ShieldCheck, 'Balance sheet', 'Balance Sheet and Audit close'],
  ['exportdesk', Globe, 'Exports', 'Export Desk'],
] as const;

const navMore = [
  ['gstr2b', ArrowLeftRight, 'GST 2B matching', 'GSTR-2B reconciliation'],
  ['mis', FileBarChart, 'Cash flow', 'MIS and cash flow'],
  ['rules', SlidersHorizontal, 'Ledger rules', 'Ledger rules'],
  ['statutory', Mail, 'Statutory tools', 'Statutory tools — TDS and e-way checks'],
] as const;

function NavItem({
  suite,
  Icon,
  label,
  ariaLabel,
  badgeId,
}: {
  suite: string;
  Icon: React.ComponentType<{ size?: number; strokeWidth?: number; 'aria-hidden'?: boolean }>;
  label: string;
  ariaLabel: string;
  badgeId?: string;
}) {
  return (
    <CossButton
      variant="ghost"
      className="suite-tab tb-nav-item h-auto w-full justify-start whitespace-normal border-transparent text-teal-50/90 hover:bg-white/10 hover:text-white focus-visible:outline-teal-200 sm:h-auto"
      data-suite={suite}
      aria-label={ariaLabel}
    >
      <span className="tb-nav-ic" aria-hidden="true">
        <Icon size={18} strokeWidth={1.9} aria-hidden />
      </span>
      <span className="tb-nav-label">{label}</span>
      {badgeId ? (
        <Badge
          size="sm"
          className="ai-nav-badge hidden ml-auto rounded-sm bg-teal-300 text-teal-950"
          id={badgeId}
        />
      ) : null}
    </CossButton>
  );
}

export function Sidebar() {
  return (
    <nav
      className="suite-nav-bar tb-sidebar hidden bg-teal-950 bg-none max-lg:z-140"
      id="suiteNavBar"
      aria-label="Primary"
    >
      <CossButton
        variant="ghost"
        size="icon"
        className="tb-nav-close text-white hover:bg-white/10"
        id="btnMobileNavClose"
        aria-label="Close navigation menu"
      >
        <X size={20} aria-hidden="true" />
      </CossButton>
      <div className="suite-nav-pills tb-nav-list">
        {navPrimary.map(([suite, Icon, label, ariaLabel]) => (
          <NavItem
            key={suite}
            suite={suite}
            Icon={Icon}
            label={label}
            ariaLabel={ariaLabel}
            badgeId={suite === 'agentinbox' ? 'agentNavBadge' : undefined}
          />
        ))}
        <details className="tb-nav-details" id="navCompliance">
          <summary className="tb-nav-summary">Compliance desks</summary>
          {navCompliance.map(([suite, Icon, label, ariaLabel]) => (
            <NavItem key={suite} suite={suite} Icon={Icon} label={label} ariaLabel={ariaLabel} />
          ))}
        </details>
        <details className="tb-nav-details" id="navMore">
          <summary className="tb-nav-summary">More tools</summary>
          {navMore.map(([suite, Icon, label, ariaLabel]) => (
            <NavItem key={suite} suite={suite} Icon={Icon} label={label} ariaLabel={ariaLabel} />
          ))}
        </details>
      </div>
      <p className="tb-sidebar-note">You approve every draft. Nothing is filed or sent automatically.</p>
    </nav>
  );
}

export function TallyWizard() {
  return (
    <>
      <div className="tb-modal-scrim hidden" id="tallyWizardScrim" />
      <Card
        className="tb-modal fixed hidden"
        id="tallyWizard"
        role="dialog"
        aria-modal="true"
        aria-labelledby="tallyWizardTitle"
      >
        <div className="tb-modal-head">
          <h2 id="tallyWizardTitle">Connect TallyPrime</h2>
          <CossButton
            variant="ghost"
            size="icon"
            className="tb-modal-close"
            id="btnTallyWizardClose"
            aria-label="Close connection setup"
          >
            <X size={18} aria-hidden="true" />
          </CossButton>
        </div>
        <p className="tb-modal-status" id="tallyWizardStatus">
          Checking connection…
        </p>
        <ol className="tb-wizard-steps" id="tallyWizardSteps">
          <li>
            <strong>Register your company</strong> (name exactly as in Tally) in Connect Tally —
            this binds it to your workspace, no administrator needed.
          </li>
          <li>
            <strong>Download the connector</strong> on the PC where TallyPrime runs and pair it with
            the one-time code.
          </li>
          <li>
            On that PC, open your company in TallyPrime and enable{' '}
            <strong>F1 (Help) → Settings → Connectivity → “TallyPrime acts as” Server</strong>.
          </li>
          <li>
            Leave the connector running — the status pill turns green when it heartbeats, and queued
            vouchers post automatically.
          </li>
        </ol>
        <div className="tb-modal-actions">
          <Button id="btnTallyTest">
            <RefreshCw size={15} aria-hidden="true" />
            Check connector status
          </Button>
          <Button tone="outline" id="btnTallyWizardConnect">
            Open Connect Tally
          </Button>
          <Button tone="outline" id="btnTallyMock">
            Use demo Tally instead
          </Button>
        </div>
        <p className="text-dim-sm" id="tallyMockNote">
          Demo Tally is a safe practice company on this computer — vouchers post there, never to
          your real books. It is always labelled “Demo Tally”.
        </p>
      </Card>
    </>
  );
}

export function AccountPanel() {
  return (
    <div
      className="tb-account-backdrop hidden"
      id="accountBackdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="accountTitle"
    >
      <Card className="tb-account-panel">
        <div className="tb-account-head">
          <h2 id="accountTitle">Your account</h2>
          <Button tone="outline" id="btnAccountClose">
            Close
          </Button>
        </div>
        <div id="accountBody" />
      </Card>
    </div>
  );
}

export function FilePasswordModal() {
  return (
    <div
      className="parsing-overlay hidden"
      id="filePasswordModal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="pwModalTitle"
    >
      <Card className="parsing-dialog max-w-md p-6 text-left">
        <h3 id="pwModalTitle" className="mb-1.5 text-lg font-semibold">
          Password Required
        </h3>
        <p className="mb-3 text-sm text-muted-foreground">
          <strong id="pwModalFilename" className="text-foreground">
            This file
          </strong>{' '}
          is password-protected. Enter the password to unlock and ingest it.
        </p>
        <p
          id="pwModalError"
          className="mb-2.5 hidden text-sm font-medium text-destructive-foreground"
        />
        <form id="pwModalForm" autoComplete="off">
          <Input
            nativeInput
            type="password"
            id="pwModalInput"
            className="mb-3.5 w-full"
            placeholder="Enter file password (e.g. DOB / PAN)"
            required
          />
          <div className="flex justify-end gap-2">
            <CossButton type="button" id="pwModalCancelBtn" variant="outline" className="min-h-10">
              Cancel
            </CossButton>
            <CossButton type="submit" id="pwModalSubmitBtn" variant="default" className="min-h-10">
              Unlock &amp; Parse
            </CossButton>
          </div>
        </form>
      </Card>
    </div>
  );
}

export function ParsingOverlay() {
  return (
    <div className="parsing-overlay hidden" id="parsingOverlay">
      <Card className="parsing-dialog">
        <div className="spinner-radar">
          <div className="radar-circle circle-1" />
          <div className="radar-circle circle-2" />
          <div className="radar-circle circle-3" />
          <Spinner className="radar-center-icon size-7 text-primary" />
        </div>
        <h2 id="parsingTitle">Processing Document...</h2>
        <p id="parsingFilename" className="parsing-filename">
          Reading file bytes...
        </p>

        <div className="parsing-steps">
          <div className="step-row done" id="stepParse1">
            <span className="step-check">✔</span>
            <span>Document Structure &amp; Tabular Analysis</span>
          </div>
          <div className="step-row in-progress" id="stepParse2">
            <span className="step-check">⏳</span>
            <span>Double-entry Voucher Extraction</span>
          </div>
          <div className="step-row" id="stepParse3">
            <span className="step-check">○</span>
            <span>Fuzzy Matching with Tally Chart of Accounts</span>
          </div>
          <div className="step-row" id="stepParse4">
            <span className="step-check">○</span>
            <span>Debit/Credit Balance Equation Verification</span>
          </div>
        </div>
      </Card>
    </div>
  );
}

export function ConfirmPostModal() {
  return (
    <div
      className="results-modal-overlay hidden"
      id="confirmPostModal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirmPostTitle"
    >
      <Card className="results-modal-card confirm-post-card">
        <h3 id="confirmPostTitle">Post selected vouchers to Tally?</h3>
        <div id="confirmPostBody" className="confirm-post-body" />
        <div className="confirm-post-actions">
          <Button tone="outline" id="btnConfirmPostCancel">
            Go back
          </Button>
          <Button id="btnConfirmPostYes">Yes, post them</Button>
        </div>
      </Card>
    </div>
  );
}

export function ResultsModal() {
  return (
    <div className="results-modal-overlay hidden" id="resultsModal">
      <Card className="results-modal-card">
        <div className="results-modal-header">
          <div className="results-badge-icon" id="resultsBadgeIcon">
            <Check size={28} strokeWidth={2.2} aria-hidden="true" />
          </div>
          <div>
            <h2 id="resultsModalTitle">Vouchers Successfully Created!</h2>
            <p id="resultsModalSubtitle">Ingested into Tally XML Gateway</p>
          </div>
          <CossButton
            variant="ghost"
            size="icon"
            className="btn-close-modal"
            id="btnCloseResultsModal"
            aria-label="Close results"
          >
            <X size={20} aria-hidden="true" />
          </CossButton>
        </div>

        <div className="results-stats-row">
          <Card className="res-stat-box">
            <span className="res-num green" id="resSuccessCount">
              0
            </span>
            <span className="res-lbl">Created</span>
          </Card>
          <Card className="res-stat-box">
            <span className="res-num purple" id="resMastersCount">
              0
            </span>
            <span className="res-lbl">New Ledgers Provisioned</span>
          </Card>
          <Card className="res-stat-box">
            <Badge variant="info" className="res-num" id="resModeBadge">
              OPTIONAL
            </Badge>
            <span className="res-lbl">Voucher Mode</span>
          </Card>
          <Card className="res-stat-box">
            <span className="res-num red" id="resFailCount">
              0
            </span>
            <span className="res-lbl">Errors</span>
          </Card>
        </div>

        <Table className="results-table" containerClassName="results-table-wrap">
          <TableHeader>
            <TableRow>
              <TableHead>#</TableHead>
              <TableHead>Date</TableHead>
              <TableHead>Type</TableHead>
              <TableHead>Party Ledger</TableHead>
              <TableHead>Amount</TableHead>
              <TableHead>Mode</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Details</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody id="resultsTableBody" />
        </Table>

        <div className="results-modal-footer">
          <Button tone="outline" className="hidden" id="btnReviewFailed">
            Fix &amp; Retry Failed
          </Button>
          <Button tone="outline" id="btnDownloadAuditLog">
            <Download size={15} aria-hidden="true" />
            Download Audit Log
          </Button>
          <Button id="btnFinishProcess">Done / Ingest Another Document</Button>
        </div>
      </Card>
    </div>
  );
}
