#!/usr/bin/env python3
"""Phase 3 tests: GST close lifecycle, Rule 37/37A, IMS, Table 4,
readiness, persistence/dedupe, Phase 2 adapter (synthetic data).

Run: python -m unittest test_phase3_modules -v
"""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from ecosystem_phase2 import load_phase2_demo
from gst_close import (
    commit_import, dataset_from_phase2, evaluate_dataset,
    evaluate_stored, export_pack, load_demo, preview_import,
    record_decision, rule37_deadline, rule37_reversal_period,
    rule37a_dates, sec16_4_deadline, update_checklist,
)

ROOT = Path(__file__).resolve().parent
DEMO = json.loads((ROOT / "sample_data" / "phase3"
                   / "gst_close_demo.json").read_text())
AS_OF = date(2026, 12, 21)


def _ws(result, client, period):
    return next(w for w in result["workspaces"]
                if w["client"] == client and w["period"] == period)


def _entry(ws, entry_id):
    return next(e for e in ws["entries"] if e["id"] == entry_id)


def _single(entry, period="2026-11", as_of=AS_OF, **ws_extra):
    dataset = {"as_of": as_of.isoformat(), "workspaces": [{
        "client": "Test Co", "period": period, "entries": [entry],
        **ws_extra}]}
    return evaluate_dataset(dataset, as_of=as_of)["workspaces"][0]


class DateBoundaryTests(unittest.TestCase):
    def test_180_day_deadline_and_exactly_180(self):
        self.assertEqual(rule37_deadline(date(2026, 6, 24)),
                         date(2026, 12, 21))
        ws = _single({
            "supplier": "Exact", "invoice_no": "E1",
            "invoice_date": "2026-06-24", "taxable_value": 50000,
            "cgst": 4500, "sgst": 4500, "invoice_value": 59000,
            "in_gstr2b": True, "ims_action": "accepted",
            "claim_period": "2026-06", "payment_status": "unpaid"})
        e = ws["entries"][0]
        self.assertEqual(e["rule37"]["days_to_180"], 0)
        self.assertFalse(e["rule37"]["reversal_due"])
        self.assertEqual(e["state"], "claimed_payment_watch")
        # Day 181: reversal due; following-tax-period policy -> Jan.
        ws2 = _single({
            "supplier": "Exact", "invoice_no": "E1",
            "invoice_date": "2026-06-24", "taxable_value": 50000,
            "cgst": 4500, "sgst": 4500, "invoice_value": 59000,
            "in_gstr2b": True, "ims_action": "accepted",
            "claim_period": "2026-06", "payment_status": "unpaid"},
            period="2027-01", as_of=date(2026, 12, 22))
        self.assertTrue(ws2["entries"][0]["rule37"]["reversal_due"])
        self.assertEqual(ws2["entries"][0]["rule37"]["reversal_period"],
                         "2027-01")
        self.assertEqual(
            rule37_reversal_period(date(2026, 6, 24), "expiry_month"),
            (2026, 12))

    def test_payment_on_day_180_counts(self):
        ws = _single({
            "supplier": "Exact", "invoice_no": "E2",
            "invoice_date": "2026-06-24", "taxable_value": 50000,
            "igst": 9000, "invoice_value": 59000, "in_gstr2b": True,
            "ims_action": "accepted", "claim_period": "2026-06",
            "payments": [{"date": "2026-12-21", "amount": 59000}]},
            period="2027-01", as_of=date(2027, 1, 15))
        self.assertEqual(ws["entries"][0]["rule37"]["reversal_amount"], 0)
        self.assertFalse(ws["entries"][0]["rule37"]["reversal_due"])

    def test_sec16_4_and_rule37a_dates(self):
        self.assertEqual(sec16_4_deadline(date(2025, 3, 15)),
                         date(2025, 11, 30))
        self.assertEqual(sec16_4_deadline(date(2026, 4, 1)),
                         date(2027, 11, 30))
        self.assertEqual(sec16_4_deadline(date(2026, 4, 1),
                                          date(2027, 9, 1)),
                         date(2027, 9, 1))
        # Availed Aug 2025 (FY25-26): check 30 Sep 2026, furnish by
        # 30 Nov 2026 — FY of availment, not invoice.
        self.assertEqual(rule37a_dates((2025, 8)),
                         (date(2026, 9, 30), date(2026, 11, 30)))
        self.assertEqual(rule37a_dates((2026, 4)),
                         (date(2027, 9, 30), date(2027, 11, 30)))


class LifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = evaluate_dataset(DEMO, as_of=AS_OF)
        cls.sharma = _ws(cls.result, "Sharma Traders (Demo)", "2026-11")
        cls.patel = _ws(cls.result, "Patel Exports (Demo)", "2026-11")

    def test_demo_shape_and_duplicate(self):
        self.assertEqual(self.result["summary"]["workspaces"], 3)
        self.assertEqual(self.result["summary"]["entries"], 26)
        self.assertEqual(self.sharma["summary"]["duplicates_skipped"], 1)
        self.assertEqual(self.result["summary"]["net_itc_4c"], 236200.0)

    def test_rule37_partial_reversal_and_interest_estimate(self):
        e = _entry(self.sharma, "sharma-rule37-partial")
        self.assertEqual(e["state"], "rule37_reversal_due")
        self.assertEqual(e["rule37"]["unpaid_at_deadline"], 118000.0)
        self.assertEqual(e["rule37"]["reversal_amount"], 18000.0)
        self.assertEqual(e["rule37"]["reversal_period"], "2026-11")
        self.assertTrue(e["rule37"]["reversal_due_this_period"])
        est = e["rule37"]["interest_estimate"]
        self.assertTrue(est["is_estimate"])
        self.assertIn("ESTIMATE ONLY", est["label"])
        self.assertEqual(est["amount"], 1908.49)  # 18000*18%*215/365

    def test_rule37_reclaim_after_payment(self):
        e = _entry(self.sharma, "sharma-rule37-reclaim")
        self.assertEqual(e["state"], "rule37_reclaim_eligible")
        self.assertEqual(e["rule37"]["reclaim_eligible_now"], 18000.0)
        self.assertEqual(
            e["table4_contribution"]["4D1"]["total"], 18000.0)

    def test_rule37a_reversal_overdue_and_reclaim(self):
        due = _entry(self.sharma, "sharma-rule37a-due")
        self.assertEqual(due["state"], "rule37a_reversal_due")
        self.assertEqual(due["rule37a"]["reversal_amount"], 27000.0)
        self.assertEqual(due["rule37a"]["supplier_3b_check_date"],
                         "2026-09-30")
        self.assertEqual(due["rule37a"]["reversal_furnish_by"],
                         "2026-11-30")
        self.assertIn("rule37a_reversal_overdue_interest_risk",
                      due["flags"])
        self.assertTrue(due["rule37a"]["interest_estimate"]["is_estimate"])
        rec = _entry(self.sharma, "sharma-rule37a-reclaim")
        self.assertEqual(rec["state"], "rule37a_reclaim_eligible")
        self.assertEqual(rec["rule37a"]["reclaim_eligible_now"], 14400.0)
        unknown = _entry(self.patel, "patel-37a-unknown")
        self.assertIn("supplier_gstr3b_status_unknown", unknown["flags"])
        self.assertFalse(unknown["rule37a"]["reversal_due"])

    def test_ims_states_ageing_and_credit_note_limit(self):
        pending = _entry(self.sharma, "sharma-ims-pending")
        self.assertEqual(pending["state"], "ims_pending")
        self.assertEqual(pending["ims"]["ageing_bucket"], "91-180")
        self.assertEqual(pending["ims"]["age_days"], 100)
        rejected = _entry(self.sharma, "sharma-ims-rejected")
        self.assertEqual(rejected["state"], "ims_rejected")
        self.assertEqual(rejected["decision"]["decision"], "reject")
        self.assertEqual(rejected["table4_contribution"], {})
        ageing = self.sharma["ims_ageing"]
        self.assertEqual(ageing["by_action"]["pending"]["items"], 1)
        self.assertEqual(ageing["by_action"]["pending"]["itc_value"],
                         9000.0)
        self.assertEqual(
            ageing["by_ageing_bucket"]["91-180"]["pending_value"], 9000.0)
        cn = _entry(self.patel, "patel-cn-pending")
        self.assertTrue(cn["ims"]["credit_note_pending_over_limit"])
        self.assertTrue(any("credit note pending" in b.lower()
                            for b in self.patel["checklist"]["blockers"]))

    def test_ineligible_timebarred_missing_and_unknown(self):
        self.assertEqual(
            _entry(self.sharma, "sharma-tiny-ineligible")["state"],
            "ineligible_permanent")
        self.assertEqual(
            _entry(self.sharma, "sharma-time-barred")["state"],
            "time_barred_16_4")
        self.assertEqual(
            _entry(self.sharma, "sharma-missing-2b")["state"],
            "missing_in_2b")
        self.assertIn("payment_date_missing",
                      _entry(self.sharma,
                             "sharma-missing-payment-date")["flags"])
        self.assertEqual(
            _entry(self.sharma, "sharma-unknown-payment")["state"],
            "unknown_payment_status")
        cn = _entry(self.sharma, "sharma-credit-note")
        self.assertEqual(cn["itc_total"], -1800.0)
        self.assertEqual(cn["table4_contribution"]["4A5"]["total"],
                         -1800.0)


class Table4Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sharma = _ws(evaluate_dataset(DEMO, as_of=AS_OF),
                         "Sharma Traders (Demo)", "2026-11")

    def test_table4_totals_and_heads(self):
        rows = self.sharma["table4"]["rows"]
        expected = {"4A1": 18000, "4A2": 0, "4A3": 9000, "4A4": 1800,
                    "4A5": 234900, "4A": 263700, "4B1": 54500,
                    "4B2": 45000, "4B": 99500, "4C": 164200,
                    "4D1": 32400, "4D2": 3600}
        for row, total in expected.items():
            self.assertEqual(rows[row]["total"], total, row)
        self.assertEqual(rows["4A5"]["cgst"], 69750.0)
        self.assertEqual(rows["4C"]["igst"],
                         rows["4A"]["igst"] - rows["4B"]["igst"])
        # Drilldown sums to the row total.
        self.assertAlmostEqual(
            sum(d["total"] for d in rows["4B2"]["drilldown"]), 45000.0)
        self.assertEqual({d["entry_id"] for d in rows["4B2"]["drilldown"]},
                         {"sharma-rule37-partial", "sharma-rule37a-due"})

    def test_variance_and_reclaim_ledger_check(self):
        variances = self.sharma["table4"]["variances"]
        self.assertEqual(len(variances), 1)
        self.assertEqual(variances[0]["row"], "4A5")
        self.assertEqual(variances[0]["variance"], 4900.0)
        check = self.sharma["table4"]["reclaim_ledger_check"]
        self.assertFalse(check["exceeds"])
        self.assertEqual(check["max_4D1_without_warning"], 77400.0)
        excluded = {x["entry_id"]
                    for x in self.sharma["table4"]["excluded_from_table4"]}
        self.assertTrue({"sharma-ims-rejected", "sharma-missing-2b",
                         "sharma-time-barred"} <= excluded)

    def test_readiness_blockers_and_chases(self):
        checklist = self.sharma["checklist"]
        self.assertEqual(checklist["status"], "blocked")
        self.assertEqual(checklist["readiness_score"], 58.3)
        self.assertTrue(any("Rule 37A" in b
                            for b in checklist["blockers"]))
        chases = self.sharma["supplier_chases"]
        self.assertEqual([c["supplier"] for c in chases],
                         ["SlowFiler Supplies", "Ghost Traders",
                          "WrongGSTIN Traders"])
        self.assertTrue(all(c["human_approval_required"] for c in chases))
        self.assertEqual(chases[1]["stuck_money_row"]["itc_amount"],
                         18000.0)


class PersistenceTests(unittest.TestCase):
    def test_import_dedupe_decision_checklist_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "phase3.json"
            preview = preview_import(DEMO)
            self.assertEqual(preview["summary"]["entries"], 26)
            first = commit_import(DEMO, state_path=state)
            self.assertEqual(first["added"], 26)
            self.assertEqual(first["duplicates_skipped"], 1)
            second = commit_import(DEMO, state_path=state)
            self.assertEqual(second["added"], 0)
            self.assertEqual(second["duplicates_skipped"], 27)
            stored = evaluate_stored(
                client="Sharma Traders (Demo)", period="2026-11",
                as_of=AS_OF, state_path=state, contacts=[])
            self.assertEqual(
                stored["workspaces"][0]["summary"]["net_itc_4c"], 164200.0)
            with self.assertRaises(ValueError):
                record_decision({"entry_id": "x", "decision": "reject"},
                                state_path=state)
            decision = record_decision(
                {"entry_id": "sharma-ims-pending",
                 "client": "Sharma Traders (Demo)", "period": "2026-11",
                 "decision": "pending", "note": "goods in transit",
                 "decided_by": "Demo CA"}, state_path=state)
            self.assertEqual(decision["ims_action_to_take"], "pending")
            update_checklist("Sharma Traders (Demo)", "2026-11",
                             {"human_signoff": "done"}, state_path=state)
            stored = evaluate_stored(
                client="Sharma Traders (Demo)", period="2026-11",
                as_of=AS_OF, state_path=state, contacts=[])
            ws = stored["workspaces"][0]
            self.assertEqual(
                _entry(ws, "sharma-ims-pending")["decision"]["decision"],
                "pending")
            signoff = next(i for i in ws["checklist"]["items"]
                           if i["key"] == "human_signoff")
            self.assertEqual(signoff["status"], "done")
            for what in ("register", "table4", "ims", "chases",
                         "checklist"):
                filename, csv_text = export_pack(stored, what)
                self.assertTrue(filename.endswith(".csv"))
                self.assertGreater(len(csv_text.splitlines()), 2)
            with self.assertRaises(ValueError):
                export_pack(stored, "bogus")

    def test_demo_loader_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "phase3.json"
            first = load_demo(state_path=state, as_of=AS_OF)
            self.assertTrue(first["synthetic"])
            self.assertEqual(first["summary"]["entries"], 26)
            second = load_demo(state_path=state, as_of=AS_OF)
            self.assertEqual(second["import"]["added"], 0)
            self.assertEqual(second["summary"]["net_itc_4c"], 236200.0)


class Phase2AdapterTests(unittest.TestCase):
    def test_adapter_from_phase2_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            p2_state = Path(tmp) / "phase2.json"
            stuck = Path(tmp) / "stuck.json"
            load_phase2_demo(state_path=p2_state,
                             stuck_state_path=stuck)
            dataset = dataset_from_phase2(phase2_state_path=p2_state)
            self.assertTrue(dataset["workspaces"])
            result = evaluate_dataset(dataset, as_of=AS_OF)
            entries = [e for ws in result["workspaces"]
                       for e in ws["entries"]]
            by_ref = {e["invoice_no"]: e for e in entries}
            # Matched in 2B; head split unknown -> unallocated flag.
            self.assertIn("tax_head_split_missing",
                          by_ref["ST-881"]["flags"])
            self.assertEqual(by_ref["ST-881"]["heads"]["unallocated"],
                             36000.0)
            # Missing in 2B surfaces as chase/state.
            self.assertEqual(by_ref["INV/2026-27/045"]["state"],
                             "missing_in_2b")
            # 2B-only credit note / ISD / import adapted.
            self.assertEqual(by_ref["CN-9"]["doc_type"], "credit_note")
            self.assertEqual(by_ref["ISD-1"]["doc_type"], "isd")
            self.assertEqual(by_ref["7654321"]["doc_type"],
                             "import_goods")


if __name__ == "__main__":
    unittest.main()
