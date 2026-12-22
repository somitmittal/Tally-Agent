# Phase 4 sample data (synthetic)

All names, PANs, TANs, challans and amounts are invented.

- `income_tax_demo.json` — two client+FY workspaces as of 21 Dec 2026:
  Sharma Traders FY 2026-27 (2025 Act / tax year: short/missing/excess/
  wrong-PAN/section/quarter TDS receivables, correction lifecycle, AIS
  feedback categories, payable ageing, PAN error, expired lower-deduction
  certificate, late Q2 statement, advance-tax shortfall) and Patel
  Exports FY 2025-26 (1961 Act, March deduction due 30 Apr, presumptive
  single advance-tax instalment, signed off).
- CSV fixtures for `POST /api/phase4/import/csv` kinds `receivables`,
  `ais_items`, `payables`, `advance_tax` (preview shows per-row errors;
  commit dedupes on re-import and stamps provenance).

Nothing here files, submits or sends anything. Screening aid only.
