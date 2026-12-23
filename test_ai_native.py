import tempfile
import unittest
from datetime import date
from pathlib import Path

from ai_native import (build_agent_inbox, copilot_answer, decide_action,
                       inr, parse_nl_entry)
from ecosystem_phase2 import phase2_queue

TODAY = date(2026, 12, 23)


class NlEntryTests(unittest.TestCase):
    def check(self, text, vtype):
        r = parse_nl_entry(text, today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["voucher"]["voucher_type"], vtype)
        self.assertTrue(r["balanced"], r["voucher"]["entries"])
        self.assertGreater(r["confidence"], 0)
        self.assertTrue(r["reasons"])
        return r

    def test_payment_rent_any_entries(self):
        r = self.check("Paid rent 45000 from HDFC yesterday", "Payment")
        self.assertEqual(r["voucher"]["date"], "20261222")
        self.assertIn("Rent", [e["ledger"] for e in r["voucher"]["entries"]])

    def test_receipt_lakh(self):
        r = self.check("Received 1.2 lakh from Acme Traders via HDFC", "Receipt")
        self.assertEqual(abs(r["voucher"]["entries"][0]["amount"]), 120000)

    def test_sales_gst_split(self):
        r = self.check("Sold goods 118000 to Acme with 18% GST", "Sales")
        ledgers = [e["ledger"] for e in r["voucher"]["entries"]]
        self.assertIn("CGST Output", ledgers)

    def test_purchase_gst_itc(self):
        r = self.check("Purchased packaging 59000 from Metro with 18% GST", "Purchase")
        self.assertIn("CGST Input", [e["ledger"] for e in r["voucher"]["entries"]])

    def test_journal_and_contra(self):
        self.check("Journal depreciation 25000", "Journal")
        self.check("Withdrew 10000 cash from HDFC", "Contra")

    def test_learned_rule_wins_visibly(self):
        r = parse_nl_entry("Paid Swiggy 350 from HDFC", today=TODAY,
                           learned=[{"pattern": "swiggy", "ledger": "Office Pantry"}])
        self.assertIn("Office Pantry", [e["ledger"] for e in r["voucher"]["entries"]])
        self.assertTrue(any("Learned" in x for x in r["reasons"]))

    def test_no_amount_refused(self):
        self.assertFalse(parse_nl_entry("Paid rent from HDFC", today=TODAY)["ok"])


class CopilotAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queue = phase2_queue()

    def test_copilot_grounded_client(self):
        a = copilot_answer("Show money to recover for Sharma Traders", self.queue)
        self.assertIn("Sharma", a["answer"])
        self.assertTrue(a["rows"])
        self.assertTrue(all(r["client"].startswith("Sharma") for r in a["rows"]))

    def test_copilot_entry_and_gst(self):
        self.assertEqual(copilot_answer("Paid rent 45k from HDFC", self.queue)["intent"], "create_entry")
        self.assertEqual(copilot_answer("GST blockers", self.queue)["intent"], "gst_blockers")

    def test_priority_labels_monotonic_with_score(self):
        order = {"critical": 3, "high": 2, "medium": 1, "low": 0}
        items = sorted(self.queue["items"], key=lambda i: -i["priority_score"])
        bands = [order[i["priority_bucket"]] for i in items]
        self.assertEqual(bands, sorted(bands, reverse=True))

    def test_agent_inbox_and_decision_audit(self):
        inbox = build_agent_inbox(self.queue, {}, state={"decisions": {}, "audit": [], "learned": []})
        self.assertGreater(inbox["pending_count"], 0)
        self.assertTrue(all(a["confidence"] for a in inbox["actions"]))
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "ai.json"
            out = decide_action(inbox["actions"][0]["id"], "approved",
                                learn_pattern="swiggy", learn_ledger="Staff Welfare",
                                state_path=path)
            self.assertEqual(out["learned"]["ledger"], "Staff Welfare")
            self.assertTrue(out["audit"])

    def test_indian_format(self):
        self.assertEqual(inr(920000), "₹9,20,000")
        self.assertEqual(inr(3105500), "₹31,05,500")


if __name__ == "__main__":
    unittest.main()
