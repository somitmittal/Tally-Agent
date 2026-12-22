# Phase 3 GST monthly close pack — fixtures + API for UI integration

All fixtures are SYNTHETIC (invented names/GSTINs/amounts), as of
21 Dec 2026. Backend: `gst_close.py`. No auto-filing, no portal
actions, no messages sent — IMS decisions and chase drafts are
human-approved records only. Rules/assumptions: see
`phase3-gst-rules-notes.md` in the workspace (Rule 37 reversal-period
reading and interest-estimate basis are echoed in API `assumptions`).

## Fixture

`gst_close_demo.json` — 3 workspaces (Sharma Traders 2026-11 and
2026-10, Patel Exports 2026-11), 26 stored entries + 1 duplicate.
Covers: eligible claim, partial payment Rule 37 reversal, exactly
180 days, Rule 37 reclaim, Rule 37A reversal (overdue) + reclaim,
IMS pending (incl. credit note pending >1 period) / rejected /
no-action, missing-in-2B, credit note, ineligible Sec 17(5) and
Rule 42/43 partial, Sec 16(4) time-barred, import goods / ISD / RCM
Table 4 rows, not-in-books, missing payment date, unknown payment
status, duplicate, reported-Table-4 variance, opening reclaim
balance.

Hand-checked Sharma 2026-11 Table 4 (₹): 4A1 18,000; 4A3 9,000;
4A4 1,800; 4A5 234,900; 4A 263,700; 4B1 54,500; 4B2 45,000;
4C 164,200; 4D1 32,400; 4D2 3,600. Stored-demo readiness 66.7
(8/12; stateless evaluate incl. duplicate scores 58.3), blocked
(Rule 37A past 30 Nov + Table 4 variance).

## Dataset shape (import / evaluate)

```json
{
  "as_of": "2026-12-21",
  "rule37_reversal_period_policy": "following_tax_period",
  "interest_rate_percent": 18,
  "workspaces": [{
    "client": "Sharma Traders (Demo)", "client_gstin": "27...",
    "period": "2026-11",
    "opening_reclaim_balance": {"total": 32400},
    "reported_table4": {"4A5": {"total": 230000}},
    "checklist_inputs": {"human_signoff": "pending"},
    "decisions": [{"entry_id": "...", "decision": "reject",
                   "note": "required for reject"}],
    "entries": [{
      "id": "optional-stable-id", "supplier": "...",
      "supplier_gstin": "...", "invoice_no": "INV-101",
      "doc_type": "invoice|debit_note|credit_note|isd|import_goods|import_services|rcm_invoice",
      "invoice_date": "2026-11-08", "taxable_value": 500000,
      "igst": 0, "cgst": 45000, "sgst": 45000, "cess": 0,
      "invoice_value": 590000, "in_books": true, "in_gstr2b": true,
      "itc_available": "Y|N|T", "eligibility": "eligible|ineligible_17_5|rule42_43|ineligible_16_4|pos_restricted",
      "ineligible_amount": 5000, "reverse_charge": false,
      "claim_period": "2026-11", "source_period": "2026-11",
      "payments": [{"date": "2026-11-20", "amount": 590000}],
      "payment_status": "paid|unpaid|partial",
      "supplier_gstr1_filed": true, "supplier_gstr3b_filed": false,
      "supplier_gstr3b_filed_date": null,
      "ims_action": "accepted|rejected|pending|no_action|unknown",
      "ims_communicated_date": "2026-09-12",
      "prior_reversals": [{"rule": "37|37A", "period": "2026-08", "amount": 18000}],
      "prior_reclaims": [{"rule": "37", "period": "2026-09", "amount": 9000}]
    }]
  }]
}
```

Credit-note amounts may be entered positive; signs are normalised.
Missing head split (`itc_amount` only) lands in `unallocated` with a
flag. Unknown payment/supplier-filing status is flagged, never assumed.

## API (all POST, auth-required, `{success, ...}` envelope)

| Endpoint | Body | Returns |
|---|---|---|
| `/api/phase3/demo` | `{as_of?}` | imports synthetic demo, evaluated workspaces |
| `/api/phase3/evaluate` | `{dataset, as_of?}` | stateless evaluation |
| `/api/phase3/import/preview` | `{dataset}` | summary + data issues, stores nothing |
| `/api/phase3/import/commit` | `{dataset, filename?}` | import record (added/duplicates/errors) + stored evaluation |
| `/api/phase3/from-phase2` | `{client?, period?, commit?, as_of?}` | dataset adapted from Phase 2 purchases/2B/payables + evaluation (commit stores it) |
| `/api/phase3/workspaces` | `{}` | stored workspace list |
| `/api/phase3/workspace` | `{client?, period?, as_of?}` | stored evaluation (contacts matched from Phase 2) |
| `/api/phase3/decision/record` | `{decision:{entry_id, client, period, decision, note, decided_by, portal_action_done}}` | decision + refreshed workspace |
| `/api/phase3/checklist/update` | `{client, period, checklist_inputs}` | refreshed workspace |
| `/api/phase3/export` | `{what: register\|table4\|ims\|chases\|checklist\|json, client?, period?, dataset?}` | `{filename, csv}` or `{filename, json}` |
| `/api/phase3/reset` | `{confirm:true}` | clears Phase 3 state |

Decisions: `accept|reject|pending|claim|defer|reverse|reclaim|ineligible|needs_info|no_action`
(reject requires `note`). Recording a decision does **not** act on
the portal; UI should show `ims_action_to_take` + "recompute GSTR-2B
after portal action".

## Evaluation result (per workspace)

`entries[]` (state, next_action, flags, heads, sec16_4, rule37,
rule37a, ims ageing, table4_contribution, decision),
`table4{rows{4A1..4D2:{label,igst,cgst,sgst,cess,unallocated,total,drilldown[]}},variances[],reclaim_ledger_check,excluded_from_table4[]}`,
`ims_ageing{by_action,by_ageing_bucket,pending_items[]}`,
`checklist{items[],readiness_score,status,blockers[],warnings[]}`,
`supplier_chases[]` (draft, contact match, stuck_money_row),
`summary`, `data_issues[]`. Dataset-level: `assumptions`,
`stuck_money_dataset` (feed to Phase 1 queue), `summary`.
