# Phase 6 — Export Desk (backend/API)

Screening/readiness aid only. Nothing files, submits, transfers scrips or
sends messages; chase/reply texts are drafts for a human. Not customs,
FEMA or GST advice. All demo data is synthetic (invented clients,
IEC/GSTINs, buyers, shipping bills, amounts). Expected incentive amounts
are inputs — no RoDTEP/drawback rate or cap is computed.

Workspace identity: **client + FY + IEC**. State file:
`TALLYBRIDGE_PHASE6_STATE` env var, default `.phase6_state.json`.
Default as-of: 2026-12-21.

## Rules encoded (configurable in `export_desk.RULES`, date-checked 21 Dec 2026)

- RoDTEP continued till 31 Dec 2026 (DGFT Notification 41/2026-27,
  30 Sep 2026); rates/caps not hard-coded.
- E-scrip validity 2 years from ledger creation; transfer does not reset
  it, full-amount transfer only; combine within 1 year of scroll.
- Duty drawback: Customs s75 / Drawback Rules 2017, shipping-bill claim,
  scroll/PFMS; recovery if proceeds unrealised beyond the FEMA period.
- IGST goods refund: shipping bill is the deemed application (Rule 96)
  once EGM/export manifest + valid GSTR-3B (+ Aadhaar auth where
  applicable); SB vs GSTR-1 mismatch blocks.
- LUT (RFD-11) zero-rated without IGST → ITC refund RFD-01 (Rule 89);
  RFD-02 ack or RFD-03 deficiency within 15 days, fresh RFD-01 after
  deficiency, order in 60 days, s54 two-year limit. The derived
  reply-due date (memo + `rfd_reply_window_days`) is an **internal
  target only**.
- FEMA Export/Import Regulations 2026 (eff. 1 Oct 2026): realisation
  9 months from shipment/invoice, 12 months if INR invoiced/settled;
  AD-bank extension/reduction/write-off on reasoned request;
  declaration closure/reduction ≤ ₹10 lakh per SB/invoice; >1 year past
  due → further exports only on full advance/irrevocable LC,
  caution-list transition.
- IEC PAN-based, annual update Apr–Jun else deactivation; AD-code
  ICEGATE registration; EPCG EO 6× duty saved in 6 years + average EO;
  Advance Authorisation validity/EO per authorisation (input dates).
- e-BRC self-generated on DGFT from bank remittance data; FIRA from
  AD bank.

## Stuck-money definition (no double counting)

`summary.stuck_total` = incentive/refund stuck (all schemes) +
realisation outstanding. `stuck_by_category` splits incentives
(RoDTEP/drawback) vs refunds (IGST/RFD); `scrip_expiring` is a subset of
incentive stuck and `obligations` is EO remaining — both shown, neither
added. An RFD deficiency amount is the same money as its RFD refund row
and is not added again.

## API (all POST, auth-required)

| Endpoint | Body | Returns |
|---|---|---|
| `/api/phase6/demo` | `{as_of?}` | imports synthetic demo, all workspaces |
| `/api/phase6/evaluate` | `{dataset, as_of?}` | evaluated, nothing stored |
| `/api/phase6/import/preview` | `{dataset}` | per-workspace counts + errors |
| `/api/phase6/import/commit` | `{dataset, filename?}` | import record + workspaces |
| `/api/phase6/import/csv` | `{kind, content, client, fy, iec, filename?, commit?}` | preview, or commit + workspace |
| `/api/phase6/workspaces` | `{as_of?}` | summaries (client, fy, iec, readiness, summary, signoff) |
| `/api/phase6/workspace` | `{client, fy, iec?, as_of?}` | one evaluated workspace |
| `/api/phase6/action` | `{action:{type, client, fy, iec, ...}}` | action + workspace |
| `/api/phase6/export` | `{client, fy, iec?, what}` | `{filename, content, content_type}` |
| `/api/phase6/reset` | `{confirm:true}` | clears Phase 6 state |

CSV kinds: `shipments`, `incentives`, `realizations`, `obligations`,
`rfd` — see `*_patel.csv` fixtures here. Provenance is
`csv:<filename>:row<n>`; re-import dedupes.

Action types: `checklist {key, done}`, `shipment_status {id, status,
leo_date?, egm_date?, shipping_bill_no?}`, `incentive_status {id,
status, note}`, `rfd_status {id, status, note}`, `realization_status
{id, status, note, realized_inr?, ebrc_no?, ebrc_date?, fira_ref?,
edpms_status?, extension_until?}`, `obligation_status {id, status}`,
`signoff {role: preparer|reviewer, name}`.

Export `what`: `export_pack_json`, `shipments_csv`, `incentives_csv`,
`rfd_csv`, `realization_csv`, `obligations_csv`, `exceptions_csv`.

## Dataset shape

`{as_of, workspaces:[...]}` or a single workspace:
`{client, fy, iec, gstins[], ad_bank, ad_branch, ad_code, cha,
checklist[], shipments[], incentives[], rfd_deficiencies[],
realizations[], obligations[], signoff{}, rules{}}` — full example in
`export_desk_demo.json`. Evaluated workspace shape is documented in
`export_desk.evaluate_workspace` (readiness, summary, checklist,
shipments/incentives/rfd/realization/obligations `{rows, summary}`,
ranked `exceptions`, signoff, audit_trail).

Demo: Patel Exports (Demo) FY2026-27 — 6 shipments (missing EGM,
SB/GSTR mismatch, LUT + IGST routes), RoDTEP scrip expiring
2027-01-15, drawback/IGST/RFD stuck ₹13,67,400, realisation outstanding
₹88,35,000 (₹15,00,000 caution-risk overdue, 1 e-BRC pending),
stuck total ₹1,02,02,400, blocked. Sharma Traders (Demo) is clean/ready
(score 100, signed off).
