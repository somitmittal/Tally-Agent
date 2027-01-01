import React from 'react';
import { ArrowLeft, ChevronDown } from 'lucide-react';
import {
  Badge,
  Card,
  CardPanel,
  CardTitle,
  Input,
  Select,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  TabsList,
  TabsTab,
  Textarea,
} from '../coss';
import { Button } from '../shared';

export function ProfileBackButton() {
  return (
    <Button tone="outline" className="btn-back" id="btnBackFromProfile">
      <ArrowLeft size={16} aria-hidden="true" />
      <span>Back</span>
    </Button>
  );
}

export function ProfileCard() {
  return <Card className="fullpage-card" id="profilePageBody" />;
}

export function HistoryBackButton() {
  return (
    <Button tone="outline" className="btn-back" id="btnBackFromHistory">
      <ArrowLeft size={16} aria-hidden="true" />
      <span>Back</span>
    </Button>
  );
}

export function HistoryActions() {
  return (
    <Button tone="outline" id="btnClearHistory">
      Clear history
    </Button>
  );
}

export function Gstr2bActions() {
  return (
    <Button tone="outline" className="hidden" id="btnExportReconExcel">
      Export Recon Excel
    </Button>
  );
}

export function MisActions() {
  return (
    <div className="fullpage-header-right flex flex-wrap items-end gap-2">
      <label className="grid min-w-0 gap-1 text-sm font-medium">
        Opening cash (₹)
        <Input
          nativeInput
          type="number"
          id="misOpeningCash"
          aria-label="Opening cash in rupees"
          className="w-44 max-w-full"
          placeholder="Enter balance"
          step="0.01"
        />
      </label>
      <Button tone="outline" id="btnRefreshMis">
        Refresh
      </Button>
    </div>
  );
}

export function HistoryBody() {
  return (
    <>
      <div className="history-summary-strip">
        <Card className="history-stat-card">
          <span className="history-stat-label">TOTAL FILES</span>
          <span className="history-stat-val" id="histStatAll">
            0
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">PDF STATEMENTS</span>
          <span className="history-stat-val" id="histStatPdf">
            0
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">IMAGES / SCANS</span>
          <span className="history-stat-val" id="histStatImage">
            0
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">EXCEL SHEETS</span>
          <span className="history-stat-val" id="histStatExcel">
            0
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">CSV FILES</span>
          <span className="history-stat-val" id="histStatCsv">
            0
          </span>
        </Card>
      </div>

      <Card className="fullpage-card history-table-card mt-5">
        <CardPanel className="p-0 sm:p-0">
          <TabsList className="history-filter-tabs fullpage-tabs" id="historyTypeTabs" aria-label="Filter history by file type">
            <TabsTab active className="filter-tab active" data-ftype="all">
              All (<span id="histCountAll">0</span>)
            </TabsTab>
            <TabsTab className="filter-tab" data-ftype="pdf">
              PDF (<span id="histCountPdf">0</span>)
            </TabsTab>
            <TabsTab className="filter-tab" data-ftype="image">
              Images (<span id="histCountImage">0</span>)
            </TabsTab>
            <TabsTab className="filter-tab" data-ftype="excel">
              Excel (<span id="histCountExcel">0</span>)
            </TabsTab>
            <TabsTab className="filter-tab" data-ftype="csv">
              CSV (<span id="histCountCsv">0</span>)
            </TabsTab>
          </TabsList>
          <Table
            className="results-table"
            containerClassName="results-table-wrap fullpage-table-wrap"
          >
            <TableHeader>
              <TableRow>
                <TableHead>File</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Vouchers</TableHead>
                <TableHead>Total Amount</TableHead>
                <TableHead>Processed</TableHead>
                <TableHead>Tally Account</TableHead>
                <TableHead>Time</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="historyTableBody" />
          </Table>
        </CardPanel>
      </Card>
    </>
  );
}

export function Gstr2bBody() {
  return (
    <>
      <Card className="suite-card gstin-validator-bar">
        <CardPanel className="flex flex-wrap items-center justify-between gap-3 p-0 sm:p-0">
          <div className="gstin-val-left">
            <strong>Check a GSTIN</strong>
            <span className="text-dim-sm">
              Check the state and checksum offline before booking ITC.
            </span>
          </div>
          <div className="gstin-val-controls">
            <Input
              nativeInput
              type="text"
              id="gstinCheckInput"
              aria-label="GSTIN to validate"
              className="w-56 max-w-full"
              maxLength={15}
              placeholder="e.g. 27AABCU9603R1ZM"
            />
            <Button tone="outline" id="btnCheckGstin">
              Validate GSTIN
            </Button>
            <Badge variant="secondary" id="gstinCheckResult" className="gstin-check-badge hidden" />
          </div>
        </CardPanel>
      </Card>

      <div className="recon-upload-grid mt-4">
        <Card className="suite-card">
          <CardPanel className="space-y-2 p-0 sm:p-0">
            <CardTitle className="text-base">1. GSTR-2B file</CardTitle>
            <p className="text-dim-sm">
              Upload your downloaded GSTR-2B JSON from GST Portal or Excel/CSV export.
            </p>
            <input
              type="file"
              id="gstr2bFileInput"
              accept=".json,.xlsx,.xls,.csv"
              className="suite-file-input"
              aria-label="GSTR-2B file"
            />
            <div className="file-picked-name" id="gstr2bPickedName">
              No file selected
            </div>
          </CardPanel>
        </Card>
        <Card className="suite-card">
          <CardPanel className="space-y-2 p-0 sm:p-0">
            <CardTitle className="text-base">2. Purchase register</CardTitle>
            <p className="text-dim-sm">
              Upload Tally Purchase Register (.xlsx/.csv/.json) or leave blank to use currently
              staged vouchers / live Tally Day Book.
            </p>
            <input
              type="file"
              id="booksFileInput"
              aria-label="Purchase register file"
              accept=".json,.xlsx,.xls,.csv"
              className="suite-file-input"
            />
            <div className="file-picked-name" id="booksPickedName">
              Auto: Staged Vouchers / Live Tally
            </div>
          </CardPanel>
        </Card>
      </div>

      <div className="recon-action-row mt-4">
        <Button id="btnRunRecon">Reconcile files</Button>
      </div>

      <div id="reconResultsArea" className="mt-5 hidden">
        <div className="history-summary-strip" id="reconSummaryStrip">
          <Card className="history-stat-card">
            <span className="history-stat-label">MATCH RATE</span>
            <span className="history-stat-val green" id="reconMatchRate">
              0%
            </span>
          </Card>
          <Card className="history-stat-card">
            <span className="history-stat-label">EXACT / FUZZY MATCHED</span>
            <span className="history-stat-val" id="reconMatchedCount">
              0
            </span>
          </Card>
          <Card className="history-stat-card">
            <span className="history-stat-label">AMOUNT MISMATCH</span>
            <span className="history-stat-val amber" id="reconMismatchCount">
              0
            </span>
          </Card>
          <Card className="history-stat-card">
            <span className="history-stat-label">MISSING IN 2B (AT RISK)</span>
            <span className="history-stat-val red" id="reconMissing2bCount">
              0
            </span>
          </Card>
          <Card className="history-stat-card">
            <span className="history-stat-label">MISSING IN BOOKS</span>
            <span className="history-stat-val" id="reconMissingBooksCount">
              0
            </span>
          </Card>
        </div>

        <Card className="suite-card gstr3b-card mt-4">
          <CardPanel className="p-0 sm:p-0">
            <h3 className="mb-3 text-lg font-semibold">GSTR-3B Table 4 — Auto-Computed ITC Summary</h3>
            <div className="gstr3b-grid">
              <Card className="gstr3b-item">
                <span>4A(5) All Other Eligible ITC</span>
                <strong id="t3b4a5">₹0.00</strong>
              </Card>
              <Card className="gstr3b-item">
                <span>4A(3) Inward Supplies (RCM)</span>
                <strong id="t3b4a3">₹0.00</strong>
              </Card>
              <Card className="gstr3b-item">
                <span>4D(1) Ineligible / Sec 17(5)</span>
                <strong id="t3b4d1">₹0.00</strong>
              </Card>
              <Card className="gstr3b-item highlight border-success/30 bg-success/8 dark:bg-success/12">
                <span>Net Eligible ITC</span>
                <strong id="t3bNet">₹0.00</strong>
              </Card>
              <Card className="gstr3b-item danger border-destructive/30 bg-destructive/6 dark:bg-destructive/12">
                <span>ITC at Risk (Not in 2B)</span>
                <strong id="t3bRisk">₹0.00</strong>
              </Card>
              <Card className="gstr3b-item">
                <span>Unclaimed ITC (Not in Books)</span>
                <strong id="t3bUnclaimed">₹0.00</strong>
              </Card>
            </div>
          </CardPanel>
        </Card>

        <Card className="fullpage-card mt-4">
          <CardPanel className="p-0 sm:p-0">
            <TabsList className="history-filter-tabs fullpage-tabs" id="reconFilterTabs" aria-label="Filter reconciliation results">
              <TabsTab active className="filter-tab active" data-rstatus="ALL">
                All
              </TabsTab>
              <TabsTab className="filter-tab" data-rstatus="MATCHED">
                Matched
              </TabsTab>
              <TabsTab className="filter-tab" data-rstatus="FUZZY_MATCH">
                Fuzzy / Lag Match
              </TabsTab>
              <TabsTab className="filter-tab" data-rstatus="AMOUNT_MISMATCH">
                Amount Mismatch
              </TabsTab>
              <TabsTab className="filter-tab" data-rstatus="MISSING_IN_2B">
                Missing in 2B
              </TabsTab>
              <TabsTab className="filter-tab" data-rstatus="MISSING_IN_BOOKS">
                Missing in Books
              </TabsTab>
            </TabsList>
            <Table
              className="results-table"
              containerClassName="results-table-wrap fullpage-table-wrap"
            >
              <TableHeader>
                <TableRow>
                  <TableHead>Status</TableHead>
                  <TableHead>GSTIN</TableHead>
                  <TableHead>Supplier</TableHead>
                  <TableHead>Invoice No</TableHead>
                  <TableHead>Date</TableHead>
                  <TableHead>2B Value / Tax</TableHead>
                  <TableHead>Books Value / Tax</TableHead>
                  <TableHead>Notes</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody id="reconTableBody" />
            </Table>
          </CardPanel>
        </Card>
      </div>
    </>
  );
}

export function MisBody() {
  return (
    <>
      <p id="misSources" role="status" className="mb-3 text-sm text-muted-foreground">
        Loading cash flow and ageing…
      </p>
      <div className="history-summary-strip">
        <Card className="history-stat-card">
          <span className="history-stat-label">TOTAL INFLOW</span>
          <span className="history-stat-val green" id="misTotalInflow">
            ₹0.00
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">TOTAL OUTFLOW</span>
          <span className="history-stat-val red" id="misTotalOutflow">
            ₹0.00
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">NET CASH FLOW</span>
          <span className="history-stat-val" id="misNetCashflow">
            ₹0.00
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">AVG MONTHLY BURN</span>
          <span className="history-stat-val amber" id="misMonthlyBurn">
            ₹0.00
          </span>
        </Card>
        <Card className="history-stat-card">
          <span className="history-stat-label">EST. CASH RUNWAY</span>
          <span className="history-stat-val" id="misRunway">
            -- mos
          </span>
        </Card>
      </div>

      <div className="mis-grid mt-4">
        <Card className="suite-card">
          <CardPanel className="p-0 sm:p-0">
            <h3 className="mb-3 text-lg font-semibold">Monthly Cash Flow (Inflow vs Outflow)</h3>
            <div id="misCashflowChart" className="mis-chart-box" />
          </CardPanel>
        </Card>
        <Card className="suite-card">
          <CardPanel className="p-0 sm:p-0">
            <h3 className="mb-3 text-lg font-semibold">
              Payables (AP) &amp; Receivables (AR) Ageing
            </h3>
            <div id="misAgeingBox" className="mis-ageing-box" />
          </CardPanel>
        </Card>
      </div>

      <div className="mis-grid mt-4">
        <Card className="suite-card">
          <CardPanel className="p-0 sm:p-0">
            <h3 className="mb-3 text-lg font-semibold">Top Expense / Vendor Ledgers</h3>
            <div id="misTopExpenses" className="mis-top-list" />
          </CardPanel>
        </Card>
        <Card className="suite-card">
          <CardPanel className="p-0 sm:p-0">
            <h3 className="mb-3 text-lg font-semibold">Top Revenue / Customer Ledgers</h3>
            <div id="misTopIncomes" className="mis-top-list" />
          </CardPanel>
        </Card>
      </div>
    </>
  );
}

export function RulesBody() {
  return (
    <>
      <Card className="suite-card rule-form-card">
        <CardPanel className="p-0 sm:p-0">
          <h3 className="mb-3 text-lg font-semibold">Add or update a rule</h3>
          <div className="rule-form-row">
            <label className="grid min-w-0 gap-1 text-sm font-medium">
              Keyword or vendor
              <Input
                nativeInput
                type="text"
                id="rulePatternInput"
                aria-label="Keyword or vendor pattern"
                placeholder="Keyword or Vendor (e.g. SWIGGY, AWS, AIRTEL)"
              />
            </label>
            <label className="grid min-w-0 gap-1 text-sm font-medium">
              Tally ledger
              <Input
                nativeInput
                type="text"
                id="ruleLedgerInput"
                aria-label="Target Tally ledger"
                placeholder="Target Tally Ledger (e.g. Staff Welfare Expenses)"
              />
            </label>
            <label className="grid min-w-0 gap-1 text-sm font-medium">
              Voucher type
              <Select id="ruleVtypeInput" aria-label="Voucher type" className="w-full">
                <option value="">Any Voucher Type</option>
                <option value="Payment">Payment</option>
                <option value="Receipt">Receipt</option>
                <option value="Purchase">Purchase</option>
                <option value="Sales">Sales</option>
                <option value="Journal">Journal</option>
              </Select>
            </label>
            <label className="grid min-w-0 gap-1 text-sm font-medium">
              GSTIN (optional)
              <Input
                nativeInput
                type="text"
                id="ruleGstinInput"
                aria-label="Optional GSTIN"
                maxLength={15}
                placeholder="Optional GSTIN"
              />
            </label>
            <Button id="btnAddRule">Save Rule</Button>
          </div>
        </CardPanel>
      </Card>

      <Card className="fullpage-card mt-4">
        <CardPanel className="p-0 sm:p-0">
          <Table
            className="results-table"
            containerClassName="results-table-wrap fullpage-table-wrap"
          >
            <TableHeader>
              <TableRow>
                <TableHead>Keyword / Pattern</TableHead>
                <TableHead>Target Tally Ledger</TableHead>
                <TableHead>Voucher Type</TableHead>
                <TableHead>GSTIN</TableHead>
                <TableHead>Hits</TableHead>
                <TableHead>Action</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="rulesTableBody" />
          </Table>
        </CardPanel>
      </Card>
    </>
  );
}

export function StatutoryBody() {
  return (
    <>
      <div className="mis-grid">
        <Card className="suite-card">
          <CardPanel className="space-y-3 p-0 sm:p-0">
            <div>
              <h3 className="text-lg font-semibold">
                WhatsApp Invoice &amp; Payment Reminder
              </h3>
              <p className="text-dim-sm mt-1">
                Share invoices, payment confirmations, or polite overdue reminders in 1 click.
              </p>
            </div>
            <div className="rule-form-row">
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Customer
                <Input
                  nativeInput
                  type="text"
                  id="waPartyInput"
                  aria-label="Party or customer name"
                  placeholder="Party / Customer Name"
                />
              </label>
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                WhatsApp number
                <Input
                  nativeInput
                  type="tel"
                  id="waPhoneInput"
                  aria-label="WhatsApp number"
                  placeholder="WhatsApp # (e.g. 9876543210)"
                />
              </label>
            </div>
            <div className="rule-form-row">
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Amount (₹)
                <Input
                  nativeInput
                  type="number"
                  id="waAmountInput"
                  aria-label="Amount in rupees"
                  placeholder="Amount (₹)"
                />
              </label>
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Invoice or reference
                <Input
                  nativeInput
                  type="text"
                  id="waRefInput"
                  aria-label="Invoice or reference number"
                  placeholder="Invoice / Ref #"
                />
              </label>
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Message template
                <Select id="waTemplateSelect" aria-label="WhatsApp message template">
                  <option value="payment_reminder">Payment Reminder</option>
                  <option value="invoice_share">Invoice Share</option>
                  <option value="payment_receipt">Payment Receipt</option>
                  <option value="ledger_confirmation">Ledger Confirmation</option>
                </Select>
              </label>
            </div>
            <div className="rule-form-row">
              <Button id="btnGenerateWa">Open in WhatsApp</Button>
              <Button tone="outline" id="btnCopyWa">
                Copy Message
              </Button>
            </div>
            <pre id="waPreviewBox" className="wa-preview-box hidden" />
          </CardPanel>
        </Card>

        <Card className="suite-card">
          <CardPanel className="space-y-3 p-0 sm:p-0">
            <div>
              <h3 className="text-lg font-semibold">
                E-Way Bill Readiness (≥ ₹50,000) &amp; NIC JSON
              </h3>
              <p className="text-dim-sm mt-1">
                Auto-detects high-value Sales/Purchase vouchers and generates NIC Portal JSON
                v1.0.04.
              </p>
            </div>
            <div className="rule-form-row">
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Your GSTIN
                <Input
                  nativeInput
                  type="text"
                  id="ewayFromGstin"
                  aria-label="Your GSTIN"
                  defaultValue="27AAACH7409R1Z1"
                  placeholder="Your GSTIN"
                  maxLength={15}
                />
              </label>
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Origin PIN code
                <Input
                  nativeInput
                  type="text"
                  id="ewayFromPin"
                  aria-label="From pincode"
                  defaultValue="400001"
                  placeholder="From Pincode"
                  maxLength={6}
                />
              </label>
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Destination PIN code
                <Input
                  nativeInput
                  type="text"
                  id="ewayToPin"
                  aria-label="To pincode"
                  defaultValue="400001"
                  placeholder="To Pincode"
                  maxLength={6}
                />
              </label>
            </div>
            <div className="rule-form-row">
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                Vehicle number
                <Input
                  nativeInput
                  type="text"
                  id="ewayVehicle"
                  aria-label="Vehicle number"
                  placeholder="Vehicle No (e.g. MH01AB1234)"
                />
              </label>
              <label className="grid min-w-0 flex-1 basis-40 gap-1 text-sm font-medium">
                HSN code
                <Input
                  nativeInput
                  type="text"
                  id="ewayHsn"
                  aria-label="HSN code"
                  defaultValue="9983"
                  placeholder="HSN Code"
                />
              </label>
              <Button tone="outline" id="btnScanEway">
                Scan Staged Vouchers
              </Button>
            </div>
            <div id="ewayListBox" className="mis-top-list mt-3" />
          </CardPanel>
        </Card>
      </div>

      <Card className="suite-card mt-4">
        <CardPanel className="p-0 sm:p-0">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-lg font-semibold">
                TDS Compliance Auto-Detector (194C / 194J / 194I / 194H)
              </h3>
              <span className="text-dim-sm">
                Detects threshold-crossing contractor, professional, rent, and commission vouchers
                and splits TDS Payable cleanly.
              </span>
            </div>
            <Button tone="outline" id="btnScanTds">
              Scan Staged Vouchers for TDS
            </Button>
          </div>
          <Table
            className="results-table"
            containerClassName="results-table-wrap fullpage-table-wrap mt-3"
          >
            <TableHeader>
              <TableRow>
                <TableHead>Date</TableHead>
                <TableHead>Party</TableHead>
                <TableHead>Gross Amount</TableHead>
                <TableHead>Detected Section</TableHead>
                <TableHead>TDS Amount</TableHead>
                <TableHead>Net Payable</TableHead>
                <TableHead>Action</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="tdsTableBody">
              <TableRow>
                <TableCell colSpan={7} className="p-5 text-center text-muted-foreground">
                  Click &quot;Scan Staged Vouchers for TDS&quot; after uploading documents.
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        </CardPanel>
      </Card>
    </>
  );
}

export function StuckMoneyBody() {
  return (
    <Card className="fullpage-card mt-5">
      <CardPanel className="p-0 sm:p-0">
        <details className="tb-details">
          <summary>What is in this queue?</summary>
          <p className="text-sm leading-relaxed text-muted-foreground">
            One multi-client queue for money that is blocked or overdue: GST ITC stuck with
            non-filing suppliers, TDS credit missing in 26AS, MSME receivables past 15/45 days, AP
            43B(h) risk, and export incentives/refunds in query. Ranked by rupees × deadline. Chase
            drafts need your approval — nothing is sent or filed automatically.
          </p>
        </details>
        <div className="tb-page-actions">
          <Button data-goto="importcentre">Import client files</Button>
          <Button tone="outline" id="btnStuckDemo">
            Load sample queue
          </Button>
          <Button tone="outline" id="btnStuckExport">
            Export queue (CSV)
          </Button>
        </div>
        <p className="tb-rank-note">
          <strong>How ranking works:</strong> score = amount × urgency. Past deadline counts most,
          then due within 7 / 30 / 90 days — so a smaller overdue amount can outrank a larger one
          with no deadline. The score is shown on every row.
        </p>
        <div id="stuckSummary" className="tb-kpi-row" />
        <div className="tb-toolbar" role="search">
          <label className="tb-field">
            <span>Search queue</span>
            <Input
              nativeInput
              type="search"
              id="stuckSearch"
              placeholder="Search counterparty or reference"
              aria-label="Search money-to-recover queue"
            />
          </label>
          <label className="tb-field">
            <span>Priority</span>
            <Select id="stuckPriorityFilter" aria-label="Filter by priority">
              <option value="">All priorities</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
            </Select>
          </label>
          <span className="tb-count" id="stuckCount" aria-live="polite" />
        </div>
        <Table
          className="results-table tb-money-table"
          containerClassName="results-table-wrap fullpage-table-wrap"
        >
          <TableHeader>
            <TableRow>
              <TableHead>Priority</TableHead>
              <TableHead>Source · client</TableHead>
              <TableHead>Counterparty · reference</TableHead>
              <TableHead>At stake</TableHead>
              <TableHead>Deadline</TableHead>
              <TableHead>Status</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody id="stuckTableBody">
            <TableRow>
              <TableCell colSpan={7} className="p-5 text-center text-muted-foreground">
                Import client files to build your queue with ranking, evidence and chase drafts.
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
        <Card
          id="stuckDetail"
          className="tb-drawer fixed hidden"
          role="dialog"
          aria-modal="false"
          aria-label="Evidence and chase draft"
        />
        <div className="tb-drawer-scrim hidden" id="stuckScrim" />
        <p className="text-dim-sm" id="stuckNote" />
      </CardPanel>
    </Card>
  );
}

export function IntakeBody() {
  return (
    <Card className="fullpage-card mt-5">
      <CardPanel className="p-0 sm:p-0">
        <details className="tb-details">
          <summary>What does this check cover?</summary>
          <p className="text-sm leading-relaxed text-muted-foreground">
            Before posting a client-month, check it is complete and safe: expected documents
            received, no duplicate files/vouchers, no sister-concern GSTIN, statement continuity
            from last month, and totals that add up. Blocking exceptions stop the Tally push unless
            a reviewer records an override.
          </p>
        </details>
        <div className="my-4 flex flex-wrap gap-2">
          <Button id="btnIntakeMessy">Check sample with exceptions</Button>
          <Button tone="outline" id="btnIntakeClean">
            Check clean sample
          </Button>
        </div>
        <div id="intakeSummary" className="my-3" />
        <div id="intakeChecklist" />
        <Table
          className="results-table"
          containerClassName="results-table-wrap fullpage-table-wrap"
        >
          <TableHeader>
            <TableRow>
              <TableHead>Severity</TableHead>
              <TableHead>Exception</TableHead>
              <TableHead>Detail</TableHead>
              <TableHead>Action</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody id="intakeTableBody">
            <TableRow>
              <TableCell colSpan={4} className="p-5 text-center text-muted-foreground">
                Import a month to see exceptions.
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
        <h3 className="mt-4 mb-2 text-lg font-semibold">Client query draft</h3>
        <Textarea
          id="intakeQuery"
          rows={6}
          placeholder="Run a check to prepare a draft for review."
          readOnly
          aria-label="Client query draft"
        />
        <Button tone="outline" id="btnIntakeCopy" className="mt-2">
          Copy query draft
        </Button>
      </CardPanel>
    </Card>
  );
}

export function ImportCentreBody() {
  return (
    <Card className="fullpage-card mt-5">
      <CardPanel className="p-0 sm:p-0">
        <div className="ai-inbox-strip" id="inboxUnifiedStrip" />
        <details className="tb-details">
          <summary>Supported files</summary>
          <p className="text-sm leading-relaxed text-muted-foreground">
            Import real exports into the Stuck-Money Desk: Tally bill-wise outstanding
            (XML/Excel/CSV), receivables ageing, purchase register, GSTR-2B JSON, TDS books, AIS
            (decrypted JSON or category CSV), Form 26AS (TRACES text/CSV/JSON) and counterparty
            contacts. Preview first — mapping, row errors and duplicates are shown before anything
            is stored. Re-importing the same file adds nothing twice. Nothing is filed or sent
            automatically.
          </p>
        </details>
        <div className="desk-fields my-4">
          <label>
            Import type
            <br />
            <Select id="p2Kind">
              <option value="tally_outstanding">Tally outstanding (XML/Excel/CSV)</option>
              <option value="receivables_ageing">Receivables ageing (Excel/CSV)</option>
              <option value="purchase_register">Purchase register (books)</option>
              <option value="gstr2b">GSTR-2B JSON</option>
              <option value="tds_books">TDS as per books</option>
              <option value="ais">AIS (decrypted JSON / category CSV)</option>
              <option value="form26as">Form 26AS (text/CSV/JSON)</option>
              <option value="contacts">Counterparty contacts (CSV/Excel)</option>
            </Select>
          </label>
          <label>
            Client
            <br />
            <Select id="p2Client" aria-label="Client from client master" className="w-full">
              <option value="">Choose client…</option>
            </Select>
          </label>
          <label>
            Direction
            <br />
            <Select id="p2Direction">
              <option value="auto">Detect automatically</option>
              <option value="receivables">Receivables</option>
              <option value="payables">Payables</option>
            </Select>
          </label>
          <div>
            File
            <label className="ai-file-pick relative mt-1 flex w-full cursor-pointer items-center focus-within:ring-2 focus-within:ring-ring">
              <input
                type="file"
                id="p2File"
                aria-label="Choose import file"
                className="absolute inset-0 w-full cursor-pointer opacity-0"
              />
              <span id="p2FileName" className="truncate">
                Choose file…
              </span>
            </label>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button tone="outline" id="btnP2Preview">
            Preview import
          </Button>
          <Button id="btnP2Commit" disabled title="Preview the current file first">
            Commit import
          </Button>
          <Button tone="outline" id="btnP2Demo">
            Load sample imports
          </Button>
          <Button tone="outline" id="btnP2Queue">
            Show imported queue
          </Button>
        </div>
        <div id="p2ImportSummary" className="my-3" />
        <div id="p2ImportDetail" />
        <h3 className="mt-6 mb-3 text-lg font-semibold">Imported amounts to recover</h3>
        <div id="p2QueueSummary" className="tb-kpi-row" />
        <div className="tb-toolbar" role="search">
          <label className="tb-field">
            <span>Search queue</span>
            <Input
              nativeInput
              type="search"
              id="p2QueueSearch"
              placeholder="Search counterparty or reference"
              aria-label="Search imported queue"
            />
          </label>
          <label className="tb-field">
            <span>Contact</span>
            <Select id="p2QueueContactFilter" aria-label="Filter by contact match">
              <option value="">All</option>
              <option value="matched">Matched</option>
              <option value="unmatched">Unmatched</option>
            </Select>
          </label>
          <span className="tb-count" id="p2QueueCount" aria-live="polite" />
        </div>
        <Table
          className="results-table"
          containerClassName="results-table-wrap fullpage-table-wrap"
        >
          <TableHeader>
            <TableRow>
              <TableHead>Priority</TableHead>
              <TableHead>Source</TableHead>
              <TableHead>Client</TableHead>
              <TableHead>Counterparty</TableHead>
              <TableHead>Reference</TableHead>
              <TableHead>At stake</TableHead>
              <TableHead>Deadline</TableHead>
              <TableHead>Contact</TableHead>
              <TableHead>Status</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody id="p2QueueBody">
            <TableRow>
              <TableCell colSpan={10} className="p-5 text-center text-muted-foreground">
                Import a file to get started.
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
        <div id="p2ItemDetail" className="mt-4" />
      </CardPanel>
    </Card>
  );
}

export function ContactsBody() {
  return (
    <Card className="fullpage-card mt-5">
      <CardPanel className="p-0 sm:p-0">
        <details className="tb-details">
          <summary>How matching works</summary>
          <p className="text-sm leading-relaxed text-muted-foreground">
            Counterparty contact master matched to stuck-money exceptions by GSTIN/TAN/PAN/name.
            Unmatched counterparties are listed for resolution. Reply tracking records
            human-approved chases, replies, promises and recovered rupees with evidence — the
            software sends nothing.
          </p>
        </details>
        <div className="tb-toolbar" role="search">
          <label className="tb-field">
            <span>Search contacts</span>
            <Input
              nativeInput
              type="search"
              id="p2ContactSearch"
              placeholder="Name, GSTIN, TAN or email"
            />
          </label>
          <label className="tb-field">
            <span>Type</span>
            <Select id="p2ContactTypeFilter" aria-label="Filter contacts by type">
              <option value="">All types</option>
              <option>customer</option>
              <option>supplier</option>
              <option>vendor</option>
              <option>deductor</option>
              <option>authority</option>
              <option>client</option>
              <option>other</option>
            </Select>
          </label>
          <Button id="btnP2ContactSearch">Search</Button>
          <details id="contactExports" className="group relative max-sm:w-full">
            <summary className="inline-flex min-h-11 cursor-pointer items-center gap-2 rounded-lg border border-input bg-popover px-4 text-sm font-medium text-foreground shadow-xs/5 hover:bg-accent">
              Export CSV
              <ChevronDown
                size={15}
                className="transition-transform group-open:rotate-180"
                aria-hidden="true"
              />
            </summary>
            <div className="absolute right-0 z-20 mt-1 grid w-52 max-w-full gap-1 rounded-xl border border-border bg-popover p-2 shadow-lg/5 max-sm:static sm:max-w-none">
              <Button tone="outline" size="sm" id="btnP2ContactsExport">
                Contacts
              </Button>
              <Button tone="outline" size="sm" id="btnP2FollowupsExport">
                Follow-ups
              </Button>
              <Button tone="outline" size="sm" id="btnP2TimelineExport">
                Timeline
              </Button>
            </div>
          </details>
        </div>
        <Table
          className="results-table"
          containerClassName="results-table-wrap fullpage-table-wrap"
        >
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Type</TableHead>
              <TableHead>Client</TableHead>
              <TableHead>GSTIN</TableHead>
              <TableHead>TAN</TableHead>
              <TableHead>Email</TableHead>
              <TableHead>Phone/WhatsApp</TableHead>
              <TableHead>Udyam</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody id="p2ContactsBody">
            <TableRow>
              <TableCell colSpan={9} className="p-5 text-center text-muted-foreground">
                No contacts loaded yet.
              </TableCell>
            </TableRow>
          </TableBody>
        </Table>
        <h3 className="mt-6 mb-3 text-lg font-semibold">Add / edit contact</h3>
        <div className="desk-fields my-4">
          <input type="hidden" id="p2ContactId" />
          <label>
            Name
            <br />
            <Input nativeInput type="text" id="p2ContactName" />
          </label>
          <label>
            Type
            <br />
            <Select id="p2ContactType">
              <option>customer</option>
              <option>supplier</option>
              <option>vendor</option>
              <option>deductor</option>
              <option>authority</option>
              <option>client</option>
              <option>other</option>
            </Select>
          </label>
          <label>
            Client
            <br />
            <Select id="p2ContactClient" aria-label="Client from client master">
              <option value="">Choose client…</option>
            </Select>
          </label>
          <label>
            GSTIN
            <br />
            <Input nativeInput type="text" id="p2ContactGstin" />
          </label>
          <label>
            TAN
            <br />
            <Input nativeInput type="text" id="p2ContactTan" />
          </label>
          <label>
            Email
            <br />
            <Input nativeInput type="email" id="p2ContactEmail" placeholder="name@company.in" />
          </label>
          <label>
            Phone/WhatsApp
            <br />
            <Input nativeInput type="text" id="p2ContactPhone" />
          </label>
          <label>
            Udyam category
            <br />
            <Select id="p2ContactUdyam">
              <option value="">—</option>
              <option>Micro</option>
              <option>Small</option>
              <option>Medium</option>
            </Select>
          </label>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button id="btnP2ContactSave">Save contact</Button>
          <Button tone="outline" id="btnP2ContactClear">
            Clear form
          </Button>
          <span className="text-dim-sm">
            Name and client are required. GSTIN/TAN are validated on save.
          </span>
        </div>
        <h3 className="mt-6 mb-3 text-lg font-semibold">Unmatched counterparties</h3>
        <div id="p2Unmatched" />
        <h3 className="mt-6 mb-3 text-lg font-semibold">Follow-ups due</h3>
        <div id="p2Followups" />
      </CardPanel>
    </Card>
  );
}
