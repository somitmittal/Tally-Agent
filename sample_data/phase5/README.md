# Phase 5 sample data (synthetic)

All names, Udyam numbers, contacts and amounts are invented. Nothing
here files, submits, sends or opines; confirmation letters produced by
the module are drafts for a human to approve and send.

- `close_audit_demo.json` — two client+FY workspaces as of 21 Dec 2026:
  - **Sharma Traders (Demo), FY 2026-27, private company** — Income-tax
    Act, 2025 labels (Form 26 / Sec 37(2)(g) screening). Trial balance
    balances, but readiness is blocked (~59%): one unmapped ledger,
    aged suspense, MSME disallowance screening of Rs 15,50,000
    (micro/small manufacturer/service only; medium, trader and
    unverified suppliers flagged, not counted; a supplier paid late
    within the year is not counted), a confirmation difference, a
    no-reply confirmation, overdue PBC items, blocked clauses 23/26
    and reviewer sign-off pending. `bank_rate_pct: 5.5` is a supplied
    assumption so interest screening is computed and labelled; remove
    it and interest screening returns `null` with an explanation.
  - **Patel Exports (Demo), FY 2025-26, proprietorship** — Income-tax
    Act, 1961 labels (Form 3CD / Sec 43B(h)). 100% ready, preparer and
    reviewer signed off, workspace locked. Mutating actions and
    change-imports are rejected until reopened with a reason;
    re-importing the same demo is a no-op.
- CSV fixtures for the Phase 5 CSV import kinds (`trial_balance`,
  `msme`, `confirmations`, `allocations`, `pbc`, `fixed_assets`,
  `loans`). Preview reports per-row errors and new/duplicate counts
  without storing; commit dedupes on re-import and stamps provenance
  (`csv:<filename>:row<n>`). `fixed_assets` and `loans` rows become
  trial-balance rows mapped to the `fixed_assets` / `borrowings`
  schedules (loans can also raise a confirmation row when
  `confirmation_status` is present). Allocation CSVs use one row per
  open bill, grouped by `id`.

Screening aid only: clause/form/section labels, the 45/15-day MSME
due-date rules and interest at 3x bank rate are configurable defaults
in `close_audit.RULES` that a CA must confirm before acting.
