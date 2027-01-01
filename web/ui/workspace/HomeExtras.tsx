import React from 'react';
import {
  AlertTriangle,
  ArrowRight,
  CalendarCheck,
  FileText,
  Globe,
  Layers,
  Receipt,
  ShieldCheck,
  Users,
} from 'lucide-react';
import {
  Alert,
  AlertAction,
  AlertDescription,
  AlertTitle,
  Button as CossButton,
  Card,
  CardHeader,
  CardPanel,
  CardTitle,
} from '../coss';
import { Button } from '../shared';

const quickActions = [
  ['gstclose', Receipt, 'GST Close', 'ITC readiness & Table 4'],
  ['incometax', FileText, 'Income Tax / TDS', 'Credits, AIS & advance tax'],
  ['closeaudit', ShieldCheck, 'Balance Sheet / Audit', 'Trial balance & schedules'],
  ['exportdesk', Globe, 'Export Desk', 'Incentives, realization & e-BRC'],
  ['bridge', Layers, 'Upload documents', 'Statements & invoices to vouchers'],
  ['contacts', Users, 'Contacts & follow-ups', 'Chases you approve'],
  ['intake', CalendarCheck, 'Month-Close check', 'Completeness before posting'],
] as const;

export function HomeExtras() {
  return (
    <>
      <Alert id="zeroCreditsBanner" variant="warning" className="tb-zero-banner hidden">
        <AlertTriangle aria-hidden="true" />
        <AlertTitle>Out of credits — posting is paused, parsing still works.</AlertTitle>
        <AlertDescription id="zeroCreditsText">
          You can keep uploading, parsing and reviewing vouchers for free. Posting to Tally needs
          credits (1 per voucher). Payments are not live yet, so ask your administrator to grant
          credits.
        </AlertDescription>
        <AlertAction className="tb-zero-actions">
          <Button tone="outline" id="btnZeroCredits">
            View credits &amp; ledger
          </Button>
          <Button tone="outline" className="tb-zero-support" href="/support">
            Support
          </Button>
        </AlertAction>
      </Alert>

      <Card id="firstRunCta" className="tb-empty hidden" aria-live="polite">
        <h2 className="text-xl font-semibold tracking-tight">
          Start here — two steps to your first voucher
        </h2>
        <p id="firstRunText" className="mt-2 text-sm leading-relaxed text-muted-foreground">
          1. Connect Tally: register your company and pair the connector on the Tally PC. &nbsp;→&nbsp;
          2. Upload your first document (bank statement, invoice, journal — any entry) and review
          the draft vouchers. Posting queues to your connector and lands as optional vouchers you
          approve in Tally.
        </p>
        <p id="firstRunCredits" className="text-dim-sm mt-2" />
        <div className="tb-head-actions mt-4">
          <Button id="btnFirstRunConnect">Connect Tally</Button>
          <Button tone="outline" id="btnFirstRunUpload">
            Upload first document
          </Button>
        </div>
      </Card>

      <div
        className="tb-quick-grid tb-dedup-hidden"
        id="homeQuickActions"
        aria-label="Quick actions"
      >
        {quickActions.map(([suite, Icon, title, sub]) => (
          <CossButton
            key={suite}
            variant="outline"
            className="tb-quick-tile h-auto whitespace-normal sm:h-auto"
            data-goto={suite}
          >
            <span className="tb-quick-ic" aria-hidden="true">
              <Icon size={18} strokeWidth={1.9} aria-hidden />
            </span>
            <span className="tb-quick-tile-main">
              <strong>{title}</strong>
              <span>{sub}</span>
            </span>
            <ArrowRight size={16} className="tb-quick-arrow" aria-hidden="true" />
          </CossButton>
        ))}
      </div>

      <Card id="homeEmpty" className="tb-empty hidden">
        <h2 className="text-xl font-semibold tracking-tight">Start with one client file</h2>
        <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
          1. Import outstanding, a purchase register or GSTR-2B &nbsp;→&nbsp; 2. See stuck money and
          GST readiness &nbsp;→&nbsp; 3. Chase with drafts you approve.
        </p>
        <div className="tb-head-actions mt-4">
          <Button data-goto="importcentre">Import data</Button>
          <Button tone="outline" id="btnHomeSample">
            Try with sample data
          </Button>
        </div>
        <p className="text-dim-sm mt-2">Sample data uses invented names and amounts.</p>
      </Card>

      <div className="tb-kpi-grid tb-dedup-hidden" id="homeKpis" aria-live="polite" />

      <div className="tb-two-col">
        <Card className="tb-card">
          <CardHeader className="tb-card-head p-0 pb-3 sm:p-0 sm:pb-3">
            <CardTitle>Needs attention</CardTitle>
            <Button tone="outline" size="sm" data-goto="stuckmoney">
              View full queue
            </Button>
          </CardHeader>
          <CardPanel className="p-0 sm:p-0">
            <div id="homeAttention">
              <p className="text-dim-sm">Loading…</p>
            </div>
          </CardPanel>
        </Card>
        <div>
          <Card className="tb-card">
            <CardHeader className="tb-card-head p-0 pb-3 sm:p-0 sm:pb-3">
              <CardTitle>Getting started</CardTitle>
            </CardHeader>
            <CardPanel className="p-0 sm:p-0">
              <ul className="grid gap-1 text-sm" id="homeChecklist">
                <li>Loading…</li>
              </ul>
            </CardPanel>
          </Card>
        </div>
      </div>
    </>
  );
}
