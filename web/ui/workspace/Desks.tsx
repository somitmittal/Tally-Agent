import React from 'react';
import { AlertTriangle, Info, Undo2 } from 'lucide-react';
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  Card,
  CardHeader,
  CardPanel,
  CardTitle,
  Checkbox,
  Input,
  Select,
  Table,
  TableBody,
  TableCaption,
  TableHead,
  TableHeader,
  TableRow,
  TabsList,
  TabsTab,
  Textarea,
} from '../coss';
import { Button } from '../shared';

export function GstActions() {
  return (
    <div className="tb-head-actions">
      <Button
        tone="outline"
        id="btnGstFromImports"
        title="Build a close pack from purchase register / GSTR-2B / payables already imported"
      >
        Build from Imports
      </Button>
      <Button id="btnGstDemo">Load sample close</Button>
    </div>
  );
}

export function ItActions() {
  return (
    <div className="tb-head-actions">
      <Button
        tone="outline"
        id="btnItFromImports"
        title="Build TDS receivables from TDS books / 26AS / AIS already imported"
      >
        Build from Imports
      </Button>
      <Button id="btnItDemo">Load sample desk</Button>
    </div>
  );
}

export function CaActions() {
  return (
    <div className="tb-head-actions">
      <Button id="btnCaDemo">Load sample close</Button>
    </div>
  );
}

export function ExActions() {
  return (
    <div className="tb-head-actions">
      <Button tone="outline" id="btnExRefresh">
        Refresh
      </Button>
      <Button id="btnExDemo">Load sample desk</Button>
    </div>
  );
}

export function EntryTopBanners() {
  return (
    <>
      <Alert variant="warning" className="tb-zero-banner tb-zero-banner-upload hidden">
        <AlertTriangle aria-hidden="true" />
        <AlertTitle>Out of credits in this workspace — posting is paused, parsing still works.</AlertTitle>
        <AlertDescription>
          <span className="tb-zero-text" />
        </AlertDescription>
      </Alert>
      <Alert variant="info" className="resume-draft-banner hidden" id="resumeDraftBanner">
        <Undo2 aria-hidden="true" />
        <AlertTitle id="resumeDraftTitle" className="resume-draft-title">
          Resume previous workspace
        </AlertTitle>
        <AlertDescription id="resumeDraftSub" className="resume-draft-sub" />
        <div className="resume-draft-actions flex flex-wrap items-center gap-2 sm:col-start-2">
          <Button id="btnResumeDraft" size="sm">
            Resume &amp; Retry
          </Button>
          <Button tone="outline" id="btnDiscardDraft" size="sm">
            Discard
          </Button>
        </div>
      </Alert>
    </>
  );
}

export function EntryPrivacyCard() {
  return (
    <details
      id="aiEngineCard"
      className="mt-5 rounded-2xl border border-border bg-card px-5 text-card-foreground shadow-xs/5"
    >
      <summary className="cursor-pointer py-4 font-semibold">
        Processing &amp; privacy{' '}
        <Badge variant="secondary" className="ai-engine-pill" id="aiEnginePillCard">
          Offline rules
        </Badge>
      </summary>
      <div className="space-y-3 pb-5">
        <Button tone="outline" id="btnEngineTest">
          Test connection
        </Button>
        <p className="ai-engine-privacy text-sm text-muted-foreground" id="aiEnginePrivacy">
          Nothing leaves this computer. The model only parses language; every figure is computed
          locally from your data.
        </p>
        <div className="ai-engine-steps" id="aiEngineSteps" />
        <label className="ai-cloud-consent">
          <Checkbox id="cloudConsent" />
          <span>
            <strong>Cloud AI consent (this browser session only).</strong> Cloud AI also needs your
            administrator to have enabled it; ticking this box alone does nothing until then, and
            either one off means nothing is sent (Offline rules are used instead). If both are on,
            the sentence I type (client names and amounts included) is sent to a cloud AI provider
            for parsing. I understand the provider may retain it, use it to improve its service, and
            may have human reviewers read it. Figures are computed locally. The tick clears when
            this browser session ends. Leave unticked to stay Local/Offline.{' '}
            <span id="cloudConsentNote" />
          </span>
        </label>
        <Checkbox id="cloudConsentB" className="hidden" aria-hidden="true" tabIndex={-1} />
        <Checkbox id="cloudConsentA" className="hidden" aria-hidden="true" tabIndex={-1} />
        <p className="ai-engine-result text-sm" id="aiEngineResult" aria-live="polite" />
      </div>
    </details>
  );
}

export function GstCloseBody() {
  return (
    <>
      <Alert variant="info" className="tb-banner tb-banner-info tb-banner-slim" role="note">
        <Info aria-hidden="true" />
        <AlertDescription>
          Working papers only — a screening aid. Verify every figure on the GST portal before
          filing. Nothing is filed automatically; IMS decisions recorded here still need the portal
          action, then a GSTR-2B recompute.
        </AlertDescription>
      </Alert>
      <div className="tb-toolbar tb-gst-toolbar mt-4">
        <label className="tb-field">
          <span>Client</span>
          <Select id="gstClientSelect" aria-label="GST close client" />
        </label>
        <label className="tb-field">
          <span>Period</span>
          <Select id="gstPeriodSelect" aria-label="GST close period" />
        </label>
        <span className="tb-count" id="gstWsMeta" aria-live="polite" />
        <span className="tb-spacer" />
        <label className="tb-field">
          <span>Export</span>
          <Select id="gstExportWhat" aria-label="Export type">
            <option value="register">ITC register (CSV)</option>
            <option value="table4">Table 4 (CSV)</option>
            <option value="ims">IMS ageing (CSV)</option>
            <option value="chases">Supplier chases (CSV)</option>
            <option value="checklist">Checklist (CSV)</option>
            <option value="json">Full pack (JSON)</option>
          </Select>
        </label>
        <Button tone="outline" id="btnGstExport">
          Export
        </Button>
      </div>
      <Card id="gstEmpty" className="tb-empty mt-4 hidden">
        <h2 className="text-lg font-semibold">No GST close pack yet</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Import a purchase register + GSTR-2B and choose “Build from Imports”, or import a close
          dataset.
        </p>
        <div className="tb-head-actions mt-4">
          <Button id="btnGstDemo2">Load sample close</Button>
          <Button tone="outline" data-goto="importcentre">
            Go to Imports
          </Button>
        </div>
        <p className="text-dim-sm mt-2">Sample data uses invented names, GSTINs and amounts.</p>
      </Card>
      <div id="gstBody" className="mt-4 hidden">
        <TabsList className="tb-tabs" aria-label="GST close sections">
          <TabsTab active id="gstTabReadiness" className="tb-tab active" data-gst-tab="readiness" aria-controls="gstPanelReadiness">
            Readiness
          </TabsTab>
          <TabsTab id="gstTabTable4" className="tb-tab" data-gst-tab="table4" aria-controls="gstPanelTable4">
            Table 4 (GSTR-3B)
          </TabsTab>
          <TabsTab id="gstTabRegister" className="tb-tab" data-gst-tab="register" aria-controls="gstPanelRegister">
            ITC Register
          </TabsTab>
          <TabsTab id="gstTabRule37" className="tb-tab" data-gst-tab="rule37" aria-controls="gstPanelRule37">
            Rule 37 / 37A
          </TabsTab>
          <TabsTab id="gstTabIms" className="tb-tab" data-gst-tab="ims" aria-controls="gstPanelIms">
            IMS Ageing
          </TabsTab>
          <TabsTab id="gstTabChases" className="tb-tab" data-gst-tab="chases" aria-controls="gstPanelChases">
            Supplier Chases
          </TabsTab>
        </TabsList>
        <div id="gstPanelReadiness" className="tb-gst-panel" role="tabpanel" aria-labelledby="gstTabReadiness" />
        <div id="gstPanelTable4" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="gstTabTable4" />
        <div id="gstPanelRegister" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="gstTabRegister">
          <div className="tb-toolbar mb-3" role="search">
            <label className="tb-field">
              <span>Search register</span>
              <Input
                nativeInput
                type="search"
                id="gstRegSearch"
                placeholder="Supplier, invoice, GSTIN…"
                aria-label="Search ITC register"
              />
            </label>
            <label className="tb-field">
              <span>State</span>
              <Select id="gstRegState" aria-label="Filter register by state" />
            </label>
            <label className="tb-field">
              <span>Supplier</span>
              <Select id="gstRegSupplier" aria-label="Filter register by supplier" />
            </label>
            <span className="tb-count" id="gstRegCount" aria-live="polite" />
          </div>
          <div id="gstRegTotals" className="tb-kpi-row" />
          <Table className="results-table tb-table" containerClassName="results-table-wrap tb-table-wrap">
            <TableCaption className="tb-sr">
              ITC register — select a row for detail and IMS decision
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Supplier</TableHead>
                <TableHead scope="col">Invoice</TableHead>
                <TableHead scope="col">Date</TableHead>
                <TableHead scope="col" className="tb-num">
                  Taxable
                </TableHead>
                <TableHead scope="col" className="tb-num">
                  ITC
                </TableHead>
                <TableHead scope="col">In 2B</TableHead>
                <TableHead scope="col">IMS</TableHead>
                <TableHead scope="col">State</TableHead>
                <TableHead scope="col">
                  <span className="tb-sr">Detail</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="gstRegBody" />
          </Table>
          <div id="gstRegDetail" />
        </div>
        <div id="gstPanelRule37" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="gstTabRule37" />
        <div id="gstPanelIms" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="gstTabIms" />
        <div id="gstPanelChases" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="gstTabChases" />
      </div>
    </>
  );
}

export function IncomeTaxBody() {
  return (
    <>
      <Alert variant="info" className="tb-banner tb-banner-info tb-banner-slim" role="note">
        <Info aria-hidden="true" />
        <AlertDescription>
          Working papers only — a screening aid, not tax advice. FY 2026-27 is a tax year under the
          Income-tax Act, 2025 (renumbered forms/sections); earlier years stay under the 1961 Act.
          Verify with a CA and on TRACES / the e-filing portal. Nothing is filed, submitted or sent
          automatically.
        </AlertDescription>
      </Alert>
      <div className="tb-toolbar tb-gst-toolbar mt-4">
        <label className="tb-field">
          <span>Client</span>
          <Select id="itClientSelect" aria-label="Income tax client" />
        </label>
        <label className="tb-field">
          <span>Financial year</span>
          <Select id="itFySelect" aria-label="Financial year" />
        </label>
        <span className="tb-count" id="itWsMeta" aria-live="polite" />
        <span className="tb-spacer" />
        <label className="tb-field">
          <span>Export</span>
          <Select id="itExportWhat" aria-label="Export type">
            <option value="receivables">Receivable exceptions (CSV)</option>
            <option value="corrections">Correction tracker (CSV)</option>
            <option value="ais">AIS feedback pack (CSV)</option>
            <option value="payables">Payable ageing (CSV)</option>
            <option value="advance">Advance-tax schedule (CSV)</option>
            <option value="readiness">Readiness summary (CSV)</option>
            <option value="json">Full pack (JSON)</option>
          </Select>
        </label>
        <Button tone="outline" id="btnItExport">
          Export
        </Button>
      </div>
      <Card id="itEmpty" className="tb-empty mt-4 hidden">
        <h2 className="text-lg font-semibold">No income-tax workspace yet</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Import TDS books / Form 26AS / AIS in Imports and choose “Build from Imports”.
        </p>
        <div className="tb-head-actions mt-4">
          <Button id="btnItDemo2">Load sample desk</Button>
          <Button tone="outline" data-goto="importcentre">
            Go to Imports
          </Button>
        </div>
        <p className="text-dim-sm mt-2">Sample data uses invented names, PANs, TANs and amounts.</p>
      </Card>
      <div id="itBody" className="mt-4 hidden">
        <TabsList className="tb-tabs" aria-label="Income tax sections">
          <TabsTab active id="itTabOverview" className="tb-tab active" data-it-tab="overview" aria-controls="itPanelOverview">
            Overview
          </TabsTab>
          <TabsTab id="itTabReceivables" className="tb-tab" data-it-tab="receivables" aria-controls="itPanelReceivables">
            TDS Receivable
          </TabsTab>
          <TabsTab id="itTabAis" className="tb-tab" data-it-tab="ais" aria-controls="itPanelAis">
            AIS Feedback
          </TabsTab>
          <TabsTab id="itTabPayable" className="tb-tab" data-it-tab="payable" aria-controls="itPanelPayable">
            TDS Payable
          </TabsTab>
          <TabsTab id="itTabAdvance" className="tb-tab" data-it-tab="advance" aria-controls="itPanelAdvance">
            Advance Tax
          </TabsTab>
        </TabsList>
        <div id="itPanelOverview" className="tb-gst-panel" role="tabpanel" aria-labelledby="itTabOverview" />
        <div id="itPanelReceivables" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="itTabReceivables">
          <div className="tb-toolbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="itRecvSearch"
                placeholder="Deductor, TAN…"
                aria-label="Search TDS receivables"
              />
            </label>
            <label className="tb-field">
              <span>State</span>
              <Select id="itRecvState" aria-label="Filter by state" />
            </label>
            <span className="tb-count" id="itRecvCount" aria-live="polite" />
          </div>
          <Table className="results-table tb-table" containerClassName="results-table-wrap tb-table-wrap">
            <TableCaption className="tb-sr">
              TDS receivable lifecycle — select a row for evidence, correction tracker and chase
              draft
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Deductor</TableHead>
                <TableHead scope="col">Qtr</TableHead>
                <TableHead scope="col" className="tb-num">
                  Books
                </TableHead>
                <TableHead scope="col" className="tb-num">
                  26AS
                </TableHead>
                <TableHead scope="col" className="tb-num">
                  AIS
                </TableHead>
                <TableHead scope="col" className="tb-num">
                  At stake
                </TableHead>
                <TableHead scope="col">State</TableHead>
                <TableHead scope="col">Correction</TableHead>
                <TableHead scope="col">
                  <span className="tb-sr">Detail</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="itRecvBody" />
          </Table>
          <div id="itRecvDetail" />
        </div>
        <div id="itPanelAis" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="itTabAis">
          <div className="tb-toolbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="itAisSearch"
                placeholder="Source, description…"
                aria-label="Search AIS items"
              />
            </label>
            <label className="tb-field">
              <span>Category</span>
              <Select id="itAisCategory" aria-label="Filter by category" />
            </label>
            <span className="tb-count" id="itAisCount" aria-live="polite" />
          </div>
          <Table className="results-table tb-table" containerClassName="results-table-wrap tb-table-wrap">
            <TableCaption className="tb-sr">
              AIS items vs books — select a row for feedback draft and evidence
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Information</TableHead>
                <TableHead scope="col">Source</TableHead>
                <TableHead scope="col" className="tb-num">
                  AIS
                </TableHead>
                <TableHead scope="col" className="tb-num">
                  Books
                </TableHead>
                <TableHead scope="col" className="tb-num">
                  Variance
                </TableHead>
                <TableHead scope="col">Category</TableHead>
                <TableHead scope="col">Feedback</TableHead>
                <TableHead scope="col">
                  <span className="tb-sr">Detail</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="itAisBody" />
          </Table>
          <div id="itAisDetail" />
        </div>
        <div id="itPanelPayable" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="itTabPayable" />
        <div id="itPanelAdvance" className="tb-gst-panel hidden" role="tabpanel" aria-labelledby="itTabAdvance" />
      </div>
    </>
  );
}

export function CloseAuditBody() {
  return (
    <>
      <Alert variant="info" className="tb-banner tb-banner-info tb-banner-slim" role="note">
        <Info aria-hidden="true" />
        <AlertDescription>
          <span>
            <strong>Screening and working papers only.</strong> This is not an audit opinion, a
            certified balance sheet, or tax advice. Verify every figure against books, source
            documents and the applicable law with the engagement CA before signing, filing or
            sending anything. Nothing is filed, submitted or sent automatically.
          </span>
        </AlertDescription>
      </Alert>
      <div className="tb-toolbar tb-gst-toolbar mt-4">
        <label className="tb-field">
          <span>Client</span>
          <Select id="caClientSelect" aria-label="Balance sheet and audit client" />
        </label>
        <label className="tb-field">
          <span>Financial year</span>
          <Select id="caFySelect" aria-label="Financial year" />
        </label>
        <span className="tb-count" id="caWsMeta" aria-live="polite" />
        <span className="tb-spacer" />
        <label className="tb-field">
          <span>Export</span>
          <Select id="caExportWhat" aria-label="Export type">
            <option value="close_pack_json">Full close pack (JSON)</option>
            <option value="trial_balance_csv">Trial balance (CSV)</option>
            <option value="schedules_csv">Schedules (CSV)</option>
            <option value="msme_43bh_csv">MSME 43B(h) screening (CSV)</option>
            <option value="confirmations_csv">Confirmations (CSV)</option>
            <option value="allocations_csv">Allocations (CSV)</option>
            <option value="pbc_csv">PBC / evidence list (CSV)</option>
            <option value="clauses_csv">Clause screening (CSV)</option>
          </Select>
        </label>
        <Button tone="outline" id="btnCaExport">
          Export
        </Button>
      </div>
      <Card id="caEmpty" className="tb-empty mt-4 hidden">
        <h2 className="text-lg font-semibold">No balance-sheet close pack yet</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Import a trial balance / ledger export in Imports to explore the trial balance, schedules,
          confirmations and PBC list.
        </p>
        <div className="tb-head-actions mt-4">
          <Button id="btnCaDemo2">Load sample close</Button>
          <Button tone="outline" data-goto="importcentre">
            Go to Imports
          </Button>
        </div>
        <p className="text-dim-sm mt-2">Sample data uses invented names and amounts.</p>
      </Card>
      <div id="caBody" className="mt-4 hidden">
        <TabsList className="tb-tabs" aria-label="Balance sheet and audit sections">
          <TabsTab active id="caTabOverview" className="tb-tab active" data-ca-tab="overview" aria-controls="caPanelOverview">
            Overview
          </TabsTab>
          <TabsTab id="caTabTrial" className="tb-tab" data-ca-tab="trial" aria-controls="caPanelTrial">
            Trial Balance
          </TabsTab>
          <TabsTab id="caTabSchedules" className="tb-tab" data-ca-tab="schedules" aria-controls="caPanelSchedules">
            Schedules
          </TabsTab>
          <TabsTab id="caTabMsme" className="tb-tab" data-ca-tab="msme" aria-controls="caPanelMsme">
            MSME 43B(h)
          </TabsTab>
          <TabsTab id="caTabConfirmations" className="tb-tab" data-ca-tab="confirmations" aria-controls="caPanelConfirmations">
            Confirmations
          </TabsTab>
          <TabsTab id="caTabAllocations" className="tb-tab" data-ca-tab="allocations" aria-controls="caPanelAllocations">
            Allocations
          </TabsTab>
          <TabsTab id="caTabPbc" className="tb-tab" data-ca-tab="pbc" aria-controls="caPanelPbc">
            PBC / Evidence
          </TabsTab>
          <TabsTab id="caTabClauses" className="tb-tab" data-ca-tab="clauses" aria-controls="caPanelClauses">
            Clauses
          </TabsTab>
        </TabsList>
        <div id="caPanelOverview" className="tb-gst-panel tb-ca-panel" role="tabpanel" aria-labelledby="caTabOverview" />
        <div id="caPanelTrial" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabTrial" />
        <div id="caPanelSchedules" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabSchedules" />
        <div id="caPanelMsme" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabMsme" />
        <div id="caPanelConfirmations" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabConfirmations">
          <div className="tb-toolbar tb-searchbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="caConfSearch"
                placeholder="Party, ledger…"
                aria-label="Search confirmations"
              />
            </label>
            <label className="tb-field">
              <span>State</span>
              <Select id="caConfState" aria-label="Filter confirmations by state" />
            </label>
            <span className="tb-count" id="caConfCount" aria-live="polite" />
          </div>
          <Table className="results-table tb-table" containerClassName="results-table-wrap tb-table-wrap">
            <TableCaption className="tb-sr">
              Balance confirmations — select a row for detail, evidence and chase draft
            </TableCaption>
            <TableHeader>
              <TableRow>
                <TableHead scope="col">Party / Ledger</TableHead>
                <TableHead scope="col" className="tb-num">
                  Balance
                </TableHead>
                <TableHead scope="col">Confirmation</TableHead>
                <TableHead scope="col">State</TableHead>
                <TableHead scope="col">Age / Due</TableHead>
                <TableHead scope="col">
                  <span className="tb-sr">Detail</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="caConfBody" />
          </Table>
          <div id="caConfDetail" />
        </div>
        <div id="caPanelAllocations" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabAllocations" />
        <div id="caPanelPbc" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabPbc" />
        <div id="caPanelClauses" className="tb-gst-panel tb-ca-panel hidden" role="tabpanel" aria-labelledby="caTabClauses" />
      </div>
    </>
  );
}

export function ExportDeskBody() {
  return (
    <>
      <Alert variant="info" className="tb-banner tb-banner-info tb-banner-slim" role="note">
        <Info aria-hidden="true" />
        <AlertDescription>
          <span>
            <strong>Screening and working papers only.</strong> Nothing is filed, submitted or sent
            automatically — not to DGFT, ICEGATE, the GST portal or your AD bank. Verify every
            figure, deadline and status on DGFT / ICEGATE / GST and with your AD bank and CHA before
            acting; drafts here need your review before you send them yourself.
          </span>
        </AlertDescription>
      </Alert>
      <div className="tb-toolbar tb-gst-toolbar mt-4">
        <label className="tb-field">
          <span>Client</span>
          <Select id="exClientSelect" aria-label="Export desk client" />
        </label>
        <label className="tb-field">
          <span>Financial year</span>
          <Select id="exFySelect" aria-label="Financial year" />
        </label>
        <label className="tb-field">
          <span>IEC</span>
          <Select id="exIecSelect" aria-label="Importer Exporter Code" />
        </label>
        <span className="tb-count" id="exWsMeta" aria-live="polite" />
        <span className="tb-spacer" />
        <label className="tb-field">
          <span>Export</span>
          <Select id="exExportWhat" aria-label="Export type">
            <option value="export_pack_json">Full export pack (JSON)</option>
            <option value="shipments_csv">Shipments (CSV)</option>
            <option value="incentives_csv">Incentives &amp; refunds (CSV)</option>
            <option value="rfd_csv">RFD deficiencies (CSV)</option>
            <option value="realization_csv">Realization / e-BRC (CSV)</option>
            <option value="obligations_csv">Obligations (CSV)</option>
            <option value="exceptions_csv">Exception queue (CSV)</option>
          </Select>
        </label>
        <Button tone="outline" id="btnExExport">
          Export
        </Button>
      </div>
      <Card id="exEmpty" className="tb-empty mt-4 hidden">
        <h2 className="text-lg font-semibold">No export desk yet</h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Import shipments to track stuck incentives, RFD deficiencies, realization ageing and export
          obligations.
        </p>
        <div className="tb-head-actions mt-4">
          <Button id="btnExDemo2">Load sample desk</Button>
          <Button tone="outline" data-goto="importcentre">
            Go to Imports
          </Button>
        </div>
        <p className="text-dim-sm mt-2">
          Sample data uses invented names, IECs, shipping bills and amounts.
        </p>
      </Card>
      <div id="exBody" className="mt-4 hidden">
        <TabsList className="tb-tabs" aria-label="Export desk sections">
          <TabsTab
            active
            id="exTabOverview"
            className="tb-tab active"
            data-ex-tab="overview"
            aria-controls="exPanelOverview"
          >
            Overview
          </TabsTab>
          <TabsTab
            id="exTabShipments"
            className="tb-tab"
            data-ex-tab="shipments"
            aria-controls="exPanelShipments"
          >
            Shipments
          </TabsTab>
          <TabsTab
            id="exTabIncentives"
            className="tb-tab"
            data-ex-tab="incentives"
            aria-controls="exPanelIncentives"
          >
            Incentives &amp; Refunds
          </TabsTab>
          <TabsTab
            id="exTabRfd"
            className="tb-tab"
            data-ex-tab="rfd"
            aria-controls="exPanelRfd"
          >
            RFD Deficiencies
          </TabsTab>
          <TabsTab
            id="exTabRealization"
            className="tb-tab"
            data-ex-tab="realization"
            aria-controls="exPanelRealization"
          >
            Realization / e-BRC
          </TabsTab>
          <TabsTab
            id="exTabObligations"
            className="tb-tab"
            data-ex-tab="obligations"
            aria-controls="exPanelObligations"
          >
            Obligations
          </TabsTab>
        </TabsList>
        <div
          id="exPanelOverview"
          className="tb-gst-panel tb-ex-panel"
          role="tabpanel"
          aria-labelledby="exTabOverview"
        />
        <div
          id="exPanelShipments"
          className="tb-gst-panel tb-ex-panel hidden"
          role="tabpanel"
          aria-labelledby="exTabShipments"
        >
          <div className="tb-toolbar tb-searchbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="exShipSearch"
                placeholder="Invoice, shipping bill, buyer, port…"
                aria-label="Search shipments"
              />
            </label>
            <label className="tb-field">
              <span>State</span>
              <Select id="exShipState" aria-label="Filter shipments by state" />
            </label>
            <span className="tb-count" id="exShipCount" aria-live="polite" />
          </div>
          <div id="exShipSummary" />
          <div id="exShipTable" />
          <div id="exShipDetail" />
        </div>
        <div
          id="exPanelIncentives"
          className="tb-gst-panel tb-ex-panel hidden"
          role="tabpanel"
          aria-labelledby="exTabIncentives"
        >
          <div className="tb-toolbar tb-searchbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="exIncSearch"
                placeholder="Scheme, scroll, ARN, scrip…"
                aria-label="Search incentives and refunds"
              />
            </label>
            <label className="tb-field">
              <span>Scheme</span>
              <Select id="exIncScheme" aria-label="Filter by scheme" />
            </label>
            <span className="tb-count" id="exIncCount" aria-live="polite" />
          </div>
          <div id="exIncSummary" />
          <div id="exIncTable" />
          <div id="exIncDetail" />
        </div>
        <div
          id="exPanelRfd"
          className="tb-gst-panel tb-ex-panel hidden"
          role="tabpanel"
          aria-labelledby="exTabRfd"
        >
          <div className="tb-toolbar tb-searchbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="exRfdSearch"
                placeholder="ARN, category, owner…"
                aria-label="Search RFD deficiencies"
              />
            </label>
            <label className="tb-field">
              <span>Status</span>
              <Select id="exRfdStatus" aria-label="Filter RFD deficiencies by status" />
            </label>
            <span className="tb-count" id="exRfdCount" aria-live="polite" />
          </div>
          <div id="exRfdSummary" />
          <div id="exRfdTable" />
          <div id="exRfdDetail" />
        </div>
        <div
          id="exPanelRealization"
          className="tb-gst-panel tb-ex-panel hidden"
          role="tabpanel"
          aria-labelledby="exTabRealization"
        >
          <div className="tb-toolbar tb-searchbar mb-3" role="search">
            <label className="tb-field">
              <span>Search</span>
              <Input
                nativeInput
                type="search"
                id="exRealSearch"
                placeholder="Buyer, invoice, shipping bill…"
                aria-label="Search realization"
              />
            </label>
            <label className="tb-field">
              <span>Filter</span>
              <Select id="exRealFilter" aria-label="Filter realization rows">
                <option value="">All realization rows</option>
                <option value="overdue">Overdue only</option>
                <option value="ebrc_pending">e-BRC pending</option>
                <option value="caution">Caution-list risk</option>
              </Select>
            </label>
            <span className="tb-count" id="exRealCount" aria-live="polite" />
          </div>
          <div id="exRealAgeing" />
          <div id="exRealTable" />
          <div id="exRealDetail" />
        </div>
        <div
          id="exPanelObligations"
          className="tb-gst-panel tb-ex-panel hidden"
          role="tabpanel"
          aria-labelledby="exTabObligations"
        >
          <div id="exOblSummary" />
          <div id="exOblBody" />
        </div>
        <Card className="tb-card ex-import-card mt-5">
          <CardHeader className="tb-card-head p-0 pb-3 sm:p-0 sm:pb-3">
            <CardTitle>Import CSV</CardTitle>
            <span className="tb-count text-xs text-muted-foreground">
              Preview first — nothing is stored until you commit
            </span>
          </CardHeader>
          <CardPanel className="space-y-3 p-0 sm:p-0">
            <div className="tb-toolbar">
              <label className="tb-field">
                <span>Kind</span>
                <Select id="exImportKind" aria-label="CSV import kind">
                  <option value="shipments">Shipments</option>
                  <option value="incentives">Incentives</option>
                  <option value="realizations">Realizations</option>
                  <option value="obligations">Obligations</option>
                  <option value="rfd">RFD deficiencies</option>
                </Select>
              </label>
              <label className="tb-field">
                <span>CSV file</span>
                <input
                  type="file"
                  id="exImportFile"
                  accept=".csv,text/csv"
                  aria-label="CSV file to import"
                  className="suite-file-input"
                />
              </label>
              <Button tone="outline" id="btnExImportPreview">
                Preview
              </Button>
              <Button id="btnExImportCommit" disabled title="Preview the current CSV first">
                Commit import
              </Button>
            </div>
            <label className="tb-field ex-import-text-field">
              <span>Or paste CSV</span>
              <Textarea
                id="exImportText"
                rows={4}
                placeholder="invoice_no,shipping_bill_no,buyer,fob_inr…"
                aria-label="Paste CSV content"
              />
            </label>
            <div id="exImportResult" aria-live="polite" />
          </CardPanel>
        </Card>
      </div>
    </>
  );
}
