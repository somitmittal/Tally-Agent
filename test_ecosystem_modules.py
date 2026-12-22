#!/usr/bin/env python3
"""Tests for Stuck-Money Desk + Month-Close Gate (sample data only).

Run: python -m unittest test_ecosystem_modules -v
"""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from intake_gate import accept_intake, evaluate_intake, load_state, voucher_signature
from stuck_money import evaluate_stuck_money, queue_to_csv, update_item_status

ROOT = Path(__file__).resolve().parent
AS_OF = date(2026, 12, 21)


def _load(name):
    return json.loads((ROOT / "sample_data" / name).read_text(encoding="utf-8"))


class StuckMoneyTests(unittest.TestCase):
    def setUp(self):
        self.demo = _load("stuck_money_demo.json")
        self.result = evaluate_stuck_money(
            self.demo, as_of=AS_OF, state={"items": {}, "history": []})

    def test_all_five_sources_surface(self):
        sources = {i["source"] for i in self.result["items"]}
        self.assertEqual(
            sources,
            {"gst_itc", "tds_mismatch", "receivable", "ap_43bh", "export"})

    def test_totals_and_ranking(self):
        summary = self.result["summary"]
        self.assertEqual(summary["open_items"], 8)
        self.assertEqual(summary["total_at_stake"], 2787000.0)
        # Largest overdue receivable ranks first (rupees x urgency).
        top = self.result["items"][0]
        self.assertEqual(top["source"], "receivable")
        self.assertEqual(top["amount_at_stake"], 920000.0)
        scores = [i["priority_score"] for i in self.result["items"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_edge_cases(self):
        summary = self.result["summary"]
        self.assertEqual(summary["duplicates_skipped"], 1)
        # Healthy 2B match, matched TDS, not-yet-due AR, paid AR,
        # medium-vendor AP (43B(h) N/A), received drawback.
        self.assertEqual(summary["healthy_or_resolved_rows"], 6)
        self.assertTrue(any("missing a positive amount" in s
                            for s in self.result["data_issues"]))

    def test_deadline_logic(self):
        by_ref = {i["reference"]: i for i in self.result["items"]}
        # No written terms -> 15-day MSMED limit from acceptance 30 Oct.
        self.assertEqual(by_ref["PE-540"]["deadline"], "2026-11-14")
        # Written 45-day terms from acceptance 20 Sep.
        self.assertEqual(by_ref["ST/26-27/118"]["deadline"], "2026-11-04")
        # Sec 16(4): invoice Nov 2026 -> 30 Nov 2027.
        self.assertEqual(by_ref["INV/2026-27/045"]["deadline"], "2027-11-30")
        # TDS mismatch is books minus 26AS only.
        tds = [i for i in self.result["items"] if i["source"] == "tds_mismatch"][0]
        self.assertEqual(tds["amount_at_stake"], 60000.0)

    def test_every_item_has_evidence_and_draft(self):
        for item in self.result["items"]:
            self.assertTrue(item["evidence"], item)
            self.assertTrue(item["chase_draft"], item)
            self.assertTrue(item["next_action"], item)

    def test_status_tracking_and_recovered(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "state.json"
            item = self.result["items"][0]
            update_item_status(item["id"], "chasing", note="Draft approved",
                               state_path=state_path)
            update_item_status(item["id"], "recovered",
                               recovered_amount=920000,
                               state_path=state_path)
            from stuck_money import load_state as load_sm
            again = evaluate_stuck_money(
                self.demo, as_of=AS_OF, state=load_sm(state_path))
            self.assertEqual(again["summary"]["total_recovered"], 920000.0)
            self.assertEqual(again["summary"]["open_items"], 7)
            self.assertEqual(len(again["closed_items"]), 1)
            with self.assertRaises(ValueError):
                update_item_status(item["id"], "bogus", state_path=state_path)
            with self.assertRaises(ValueError):
                update_item_status(item["id"], "recovered",
                                   recovered_amount=-5, state_path=state_path)

    def test_csv_export(self):
        text = queue_to_csv(self.result)
        lines = text.strip().splitlines()
        self.assertEqual(len(lines), 1 + 8)
        self.assertIn("Amount at stake", lines[0])


class IntakeGateTests(unittest.TestCase):
    def setUp(self):
        self.demo = _load("intake_gate_demo.json")

    def test_messy_bundle_is_blocked_with_expected_codes(self):
        result = evaluate_intake(self.demo["profile"], self.demo["documents"],
                                 self.demo["vouchers"],
                                 state=self.demo["prior_state"])
        codes = {e["code"] for e in result["exceptions"]}
        self.assertEqual(result["status"], "blocked")
        self.assertFalse(result["ready_to_post"])
        for code in ("MISSING_DOCUMENT", "DUPLICATE_FILE", "WRONG_ENTITY",
                     "STATEMENT_DISCONTINUITY", "STATEMENT_ARITHMETIC",
                     "DUPLICATE_VOUCHER", "LOW_CONFIDENCE",
                     "VOUCHER_OUTSIDE_PERIOD"):
            self.assertIn(code, codes)
        self.assertIn("sales register", result["client_query"].lower())
        # Internal fixes must not leak into the client-facing draft.
        self.assertNotIn("Remove one copy", result["client_query"])

    def test_clean_bundle_is_ready(self):
        clean = self.demo["clean_bundle"]
        result = evaluate_intake(self.demo["profile"], clean["documents"],
                                 clean["vouchers"],
                                 state=self.demo["prior_state"])
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["completeness_percent"], 100.0)
        self.assertEqual(result["exceptions"], [])

    def test_accept_persists_baseline_and_catches_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "gate.json"
            # Seed October closing balance.
            state_path.write_text(json.dumps(self.demo["prior_state"]),
                                  encoding="utf-8")
            clean = self.demo["clean_bundle"]
            accepted = accept_intake(self.demo["profile"], clean["documents"],
                                     clean["vouchers"],
                                     state_path=state_path)
            self.assertTrue(accepted["accepted"])
            state = load_state(state_path)
            self.assertEqual(len(state["audit_runs"]), 1)
            # Replaying the same voucher next month is a duplicate.
            replay = evaluate_intake(self.demo["profile"], clean["documents"],
                                     clean["vouchers"], state=state)
            codes = {e["code"] for e in replay["exceptions"]}
            self.assertIn("DUPLICATE_VOUCHER_PRIOR", codes)

    def test_blocked_bundle_needs_override_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "gate.json"
            state_path.write_text(json.dumps(self.demo["prior_state"]),
                                  encoding="utf-8")
            refused = accept_intake(self.demo["profile"],
                                    self.demo["documents"],
                                    self.demo["vouchers"],
                                    state_path=state_path)
            self.assertFalse(refused["accepted"])
            overridden = accept_intake(
                self.demo["profile"], self.demo["documents"],
                self.demo["vouchers"],
                override_reason="Partner approved: sales register to follow",
                state_path=state_path)
            self.assertTrue(overridden["accepted"])
            state = load_state(state_path)
            self.assertEqual(state["audit_runs"][-1]["override_reason"],
                             "Partner approved: sales register to follow")

    def test_signature_normalises_invoice_formats(self):
        a = voucher_signature({"voucher_type": "Purchase",
                               "party_gstin": "27AAQCM4567R1Z8",
                               "invoice_number": "INV/2026-27/045",
                               "total_debit": 59000})
        b = voucher_signature({"voucher_type": "Purchase",
                               "party_gstin": "27AAQCM4567R1Z8",
                               "invoice_number": "045",
                               "total_debit": 59000})
        self.assertEqual(a, b)
        # Auto-generated references are not invoice identity.
        self.assertIsNone(voucher_signature(
            {"voucher_type": "Purchase", "reference": "REF-0001",
             "total_debit": 100}))


if __name__ == "__main__":
    unittest.main()
