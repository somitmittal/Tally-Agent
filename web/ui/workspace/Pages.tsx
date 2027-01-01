import React from 'react';
import {
  BookOpenCheck,
  ChartNoAxesCombined,
  ContactRound,
  FileCheck2,
  FileClock,
  Files,
  HandCoins,
  Landmark,
  ListChecks,
  PackageOpen,
  ReceiptText,
  Scale,
  ScrollText,
  SlidersHorizontal,
  UserRound,
} from 'lucide-react';
import { Dialog, Field } from '../shared';

const pages = {
  gst: [
    ReceiptText,
    'GST month-end',
    'Check ITC readiness, Table 4, Rule 37/37A and IMS for the selected month.',
  ],
  it: [
    Landmark,
    'Income tax & TDS',
    'Review credits, deductor corrections, AIS feedback, payables and advance tax by financial year.',
  ],
  ca: [
    Scale,
    'Balance sheet & audit',
    'Review schedules, MSME 43B(h) checks, confirmations, allocations and audit evidence.',
  ],
  ex: [
    PackageOpen,
    'Exports',
    'Track shipments, incentives, refunds, realization, e-BRC and export obligations.',
  ],
  profile: [UserRound, 'Your profile', 'Review your identity and sign-in details.'],
  history: [
    FileClock,
    'Document history',
    'Find processed files and check voucher totals by date and file type.',
  ],
  gstr2b: [
    BookOpenCheck,
    'GSTR-2B matching',
    'Compare the purchase register with GSTR-2B and review mismatches, blocked ITC and Table 4.',
  ],
  mis: [
    ChartNoAxesCombined,
    'Cash flow & ageing',
    'Review inflows, outflows, receivables and payables from Tally and staged documents.',
  ],
  rules: [
    SlidersHorizontal,
    'Ledger rules',
    'Map a vendor, keyword or GSTIN to a Tally ledger for future local and cloud imports.',
  ],
  statutory: [
    ScrollText,
    'Statutory tools',
    'Prepare WhatsApp reminders, calculate TDS or export e-way bill JSON.',
  ],
  money: [
    HandCoins,
    'Money to recover',
    'Review overdue and blocked amounts by urgency and value. Open an item to see evidence and draft a follow-up.',
  ],
  month: [
    ListChecks,
    'Month-end check',
    'Check for missing documents and exceptions before posting a client’s month.',
  ],
  imports: [
    Files,
    'Inbox',
    'Preview client files before committing them. Track imported amounts and follow-ups below.',
  ],
  contacts: [
    ContactRound,
    'Contacts & follow-ups',
    'Find counterparties, match records and review follow-ups. You decide what to send.',
  ],
  review: [
    FileCheck2,
    'Review vouchers',
    'Check ledger mappings and amounts before approving entries.',
  ],
} as const;

export const headings = Object.fromEntries(
  Object.entries(pages).map(([key, [Icon, title, subtitle]]) => [
    key + 'Heading',
    <div className="min-w-0 flex-1 basis-80">
      <h1
        id={key + 'Title'}
        className="flex items-center gap-3 text-2xl leading-tight font-semibold tracking-tight text-foreground sm:text-3xl"
      >
        <Icon size={25} className="shrink-0 text-primary" aria-hidden />
        {title}
      </h1>
      <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">{subtitle}</p>
    </div>,
  ]),
);

export function QuickJump() {
  return (
    <Dialog id="quickJump" label="jumpTitle" className="tb-cmd-backdrop">
      <h2 id="jumpTitle" className="mb-4 text-lg font-semibold text-foreground">
        Jump to a page
      </h2>
      <Field
        id="jumpInput"
        role="combobox"
        aria-label="Search pages and actions"
        aria-expanded="true"
        aria-controls="jumpList"
        autoComplete="off"
        placeholder="Search pages and actions"
      />
      <ul
        id="jumpList"
        role="listbox"
        aria-label="Pages and actions"
        className="my-3 max-h-64 list-none overflow-y-auto"
      />
      <p className="text-xs text-muted-foreground">↑ ↓ Navigate · Enter to open · Esc to close</p>
    </Dialog>
  );
}
