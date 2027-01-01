import React from 'react';
import { ArrowLeft, Check, Download, Plus, Search } from 'lucide-react';
import { Badge, Button as CossButton, Card, Checkbox, Input, Switch, TabsList, TabsTab } from '../coss';
import { Button } from '../shared';

export function ReviewBody() {
  return (
    <>
      <Card className="review-header-bar mt-5">
        <div className="file-meta-badge">
          <Button
            tone="outline"
            className="btn-back"
            id="btnBackToUpload"
            title="Go back & upload another document"
          >
            <ArrowLeft size={16} aria-hidden="true" />
            <span>Back</span>
          </Button>
          <div className="meta-details">
            <span className="meta-label">DOCUMENT</span>
            <span className="meta-filename" id="currentDocFilename">
              Draft entries
            </span>
          </div>
          <Badge variant="success" className="engine-badge-hud" id="hudEngineBadge">
            Local
          </Badge>
        </div>

        <div className="metrics-hud">
          <Card className="metric-card">
            <span className="metric-label">TOTAL VOUCHERS</span>
            <span className="metric-val" id="hudVouchersCount">
              0
            </span>
          </Card>
          <Card className="metric-card">
            <span className="metric-label">TOTAL DEBITS</span>
            <span className="metric-val dr-color" id="hudTotalDr">
              ₹0.00
            </span>
          </Card>
          <Card className="metric-card">
            <span className="metric-label">TOTAL CREDITS</span>
            <span className="metric-val cr-color" id="hudTotalCr">
              ₹0.00
            </span>
          </Card>
          <Card className="metric-card balance-status-card" id="hudBalanceCard">
            <span className="metric-label">DEBITS = CREDITS?</span>
            <div className="balance-badge-wrap">
              <Badge variant="success" className="balance-indicator-badge balanced" id="hudBalanceBadge">
                Balanced
              </Badge>
            </div>
          </Card>
          <Card className="metric-card" id="hudLedgerStatusCard">
            <span className="metric-label">LEDGERS</span>
            <div className="ledger-metrics-wrap">
              <Badge
                variant="success"
                className="metric-pill matched"
                id="hudMatchedLedgersCount"
                title="Already exist in Tally"
              >
                0 in Tally
              </Badge>
              <Badge
                variant="warning"
                className="metric-pill new"
                id="hudNewLedgersCount"
                title="Not in synced Tally masters — auto-create is off by default; sync masters or pick an existing ledger"
              >
                0 to create
              </Badge>
            </div>
          </Card>
          <Card className="metric-card" id="hudComplianceCard">
            <span className="metric-label">CHECKS</span>
            <div className="ledger-metrics-wrap">
              <Badge
                variant="success"
                className="metric-pill matched"
                id="hudComplianceScore"
                title="Invoice, duplicate and blocked-credit checks"
              >
                No flags
              </Badge>
              <Badge variant="warning" className="metric-pill new hidden" id="hudComplianceWarnCount">
                0 Flags
              </Badge>
            </div>
          </Card>
        </div>

        <div className="review-actions-bar">
          <Button tone="outline" id="btnAddVoucher">
            <Plus size={15} aria-hidden="true" />
            <span>Add Voucher</span>
          </Button>
          <Button
            tone="outline"
            id="btnAutoBalanceAll"
            title="Balance every voucher so debits equal credits"
          >
            <span aria-hidden="true" className="font-bold">
              ₹
            </span>
            <span>Auto-balance</span>
          </Button>
          <Button
            tone="outline"
            id="btnExportExcel"
            title="Export staged vouchers as Excel (.xlsx)"
          >
            <Download size={15} aria-hidden="true" />
            <span>Export Excel</span>
          </Button>
        </div>
      </Card>

      <Card className="file-account-bar hidden flex-row flex-wrap items-center justify-between gap-3 p-4" id="fileAccountBar">
        <div className="file-account-left">
          <div className="file-account-icon" aria-hidden="true">
            ₹
          </div>
          <div className="file-account-label-group">
            <span className="file-account-title">TALLY ACCOUNT FOR THIS FILE</span>
            <span className="file-account-sub" id="fileAccountSub">
              Applied to all records in this document
            </span>
          </div>
        </div>
        <div className="file-account-control">
          <div className="file-account-input-wrap">
            <Input
              nativeInput
              type="text"
              id="fileAccountInput"
              className="file-account-input has-autocomplete"
              placeholder="Select or enter Tally bank/account ledger..."
            />
            <div className="file-account-status-row" id="fileAccountStatusRow" />
          </div>
          <Button tone="outline" size="sm" id="btnFileAccountToggleMode">
            Select existing ledger
          </Button>
        </div>
      </Card>

      <div className="filter-strip">
        <div className="search-box">
          <Search size={16} aria-hidden="true" />
          <Input
            nativeInput
            type="text"
            id="filterSearchInput"
            aria-label="Filter vouchers"
            placeholder="Filter by Party, Ledger, Narration, or Reference..."
          />
        </div>
        <TabsList variant="default" className="filter-tabs" id="voucherTypeFilterTabs" aria-label="Filter by voucher type">
          <TabsTab active className="filter-tab active" data-vtype="ALL">
            All Vouchers
          </TabsTab>
          <TabsTab className="filter-tab" data-vtype="Payment">
            Payment
          </TabsTab>
          <TabsTab className="filter-tab" data-vtype="Receipt">
            Receipt
          </TabsTab>
          <TabsTab className="filter-tab" data-vtype="Contra">
            Contra
          </TabsTab>
          <TabsTab className="filter-tab" data-vtype="Purchase">
            Purchase
          </TabsTab>
          <TabsTab className="filter-tab" data-vtype="Sales">
            Sales
          </TabsTab>
          <TabsTab className="filter-tab" data-vtype="Journal">
            Journal
          </TabsTab>
        </TabsList>
      </div>

      <div className="voucher-status-bar">
        <TabsList variant="default" className="voucher-status-tabs" aria-label="Voucher status">
          <TabsTab active className="voucher-status-tab active" id="tabPending">
            Pending{' '}
            <Badge variant="secondary" size="sm" className="status-count" id="pendingCount">
              0
            </Badge>
          </TabsTab>
          <TabsTab className="voucher-status-tab" id="tabCompleted">
            Completed{' '}
            <Badge variant="secondary" size="sm" className="status-count" id="completedCount">
              0
            </Badge>
          </TabsTab>
        </TabsList>
        <div className="selection-bar" id="selectionBar">
          <label className="select-all-label" htmlFor="checkSelectAllReady">
            <Checkbox id="checkSelectAllReady" />
            <span>Select all ready</span>
          </label>
          <span className="selection-summary" id="selectionSummary" aria-live="polite">
            0 selected
          </span>
          <span className="selection-note" id="selectionNote" />
          <CossButton variant="ghost" size="sm" className="btn-clear-selection hidden" id="btnClearSelection">
            Clear
          </CossButton>
          <CossButton variant="ghost" size="sm" className="btn-clear-selection" id="btnToggleCompact">
            Compact list
          </CossButton>
        </div>
      </div>

      <div className="vouchers-container" id="vouchersList" />

      <div className="commit-footer-bar">
        <div className="commit-options-left">
          <label
            className="toggle-control optional-toggle-glow"
            title="Optional vouchers do NOT affect books or financial statements until approved in Tally"
          >
            <Switch id="checkIsOptional" defaultChecked />
            <div className="toggle-text-block">
              <div className="toggle-title-row">
                <span className="toggle-title">Create as Optional Vouchers</span>
                <Badge variant="success" size="sm" className="recommend-pill">
                  RECOMMENDED
                </Badge>
              </div>
              <span className="toggle-caption">Staged in Tally&apos;s Optional Register for approval</span>
            </div>
          </label>

          <label className="toggle-control">
            <Switch id="checkAutoCreateMasters" />
            <div className="toggle-text-block">
              <span className="toggle-title">Auto-create missing ledgers</span>
              <span className="toggle-caption">Off is safer. On only for genuinely new parties.</span>
            </div>
          </label>
        </div>

        <div className="commit-actions-right">
          <Button id="btnCommitToTally">
            <Check size={18} strokeWidth={2.2} aria-hidden="true" />
            <span id="btnCommitText">
              Post selected to Tally (<span id="commitCountLabel">0</span>)
            </span>
          </Button>
        </div>
      </div>
    </>
  );
}
