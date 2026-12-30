# Benchmark: Pazy (accounts payable) — for the product critic

Checked 2026-12-30 against Pazy's own published pages. Claims below
are **as published by Pazy**, not independently verified by us.
Sources:

- https://www.pazy.io/lp/accounts-payable-software
- https://www.pazy.io/lp/ap-automation
- https://www.pazy.io/lp/pazy-ai
- https://www.pazy.io/all-spends-on-one-platform

Purpose: judge TallyBridge against a production-grade incumbent
before calling it done or pay-worthy. **Do not copy** Pazy's copy,
design, workflow or positioning; use this only to name the bar and
our gaps, then win on our own wedge.

## What Pazy publishes (the bar)

| Dimension | Pazy as published |
|---|---|
| Capture | Vendor invoices from email, WhatsApp or upload; scanned PDFs/photos; 95% capture accuracy claimed |
| Checks | GST + PAN verified, duplicates flagged at capture, GSTR-2B line-level ITC check before booking |
| 3-way match | Invoice matched line-by-line to PO and GRN; deviations held before approval; POs sync from ERP or live in Pazy, GRNs from gate/warehouse/API |
| Approval | Maker-checker, roles and amount limits, routed by amount/cost centre/vendor, approve from phone or Slack, trail on the invoice |
| Payment | Pays vendors from the customer's own bank via direct bank integrations, maker-checker enforced, UTR back on the invoice; money never sits with Pazy; also cards/UPI/reimbursements/procurement |
| Posting | Posts vouchers to Tally, Zoho Books, NetSuite, Oracle Fusion, Odoo, SAP, Campfire with ledger, GST and TDS filled in |
| Trust | SOC 1 Type II, SOC 2 Type II, ISO 27001 (independently audited, as published); data stays in India |
| Onboarding | "Live in under a week"; 30-minute demo on the customer's own invoices |
| Proof | Enterprise customer logos/testimonials and published outcome figures (ITC saved, hours saved, faster close) |

## Where TallyBridge stands today (honest)

| Dimension | TallyBridge today | Verdict |
|---|---|---|
| Capture | Upload/bank/Excel/CSV/scanned-invoice intake for **any** entry type; local OCR; no WhatsApp/email vendor inbox, no published accuracy figure | Gap on channels; broader entry scope |
| Checks | GST/TDS logic, GSTR-2B purchase-register matching for blocked ITC, duplicate detection on import/vouchers, intake gate; PAN/GSTIN format checks, no live GST/PAN verification API | Partial |
| 3-way match | **No PO/GRN 3-way matching** (GRN appears only as evidence/date fields) | Gap — do not claim AP parity |
| Approval | Optional vouchers by default (accountant approves in Tally), workspace roles (owner/admin/member/viewer), audit trail; no amount-limit routing, no phone approval | Partial, different model |
| Payment | **No payments at all** — by design today: sends nothing, files nothing, moves no money | Gap vs Pazy; also a trust/scope choice |
| Posting | TallyPrime via local connector (unsigned dev bundle, pairing wizard); Zoho/Odoo/QuickBooks/Xero API adapters exist but are unproven on real accounts; no SAP/Oracle/NetSuite | Partial, unproven live |
| Trust | Per-workspace isolation, provider-bound cloud consent, credits ledger, hashed/expiring auth tokens; **no SOC/ISO certification**, no India-residency claim for hosted mode | Gap — never imply certification |
| Onboarding | Self-serve signup, instant 100 starter credits, demo without sign-in, connector download + pairing; payments not live, SMTP must be configured for real mail | Faster to start, less finished |
| Proof | No customers, no logos, no outcome figures; demo data only | Gap — sell the demo/pilot, not proof |

## Our wedge (original, not Pazy's)

Pazy is an enterprise AP-and-payments platform for a company's own
payables. TallyBridge is built for the **CA firm / accountant across
many clients**: any accounting entries (not only vendor bills) into
review-ready optional Tally vouchers, month-end desks (GST close,
income tax/TDS, close audit), and a cross-client "money to recover"
queue ranked by rupees × deadline — local-first, the accountant
approves everything, nothing is filed/sent/paid automatically, and
pricing is self-serve credits instead of an enterprise sales cycle.

## Critic checklist against this benchmark

1. Would a CA firm pick this over doing nothing — and over Pazy for
   the jobs Pazy does not target (multi-client month-end, stuck
   money, any-entry vouchering)? Name the switching reason.
2. Is any surface implying AP parity we do not have (WhatsApp/email
   inbox, PO/GRN match, payments, phone approval, SOC/ISO, India
   residency, accuracy %)? That is a fail until removed.
3. First-run: signup → starter credits → first review-ready voucher
   or money queue, timed, vs Pazy's "live in under a week" and
   30-minute own-invoice demo. Where do we lose minutes?
4. Trust proof a paying firm would demand that we cannot show yet
   (real TallyPrime post, real-client accuracy, references) — list
   them as pilot gates, not marketing.
