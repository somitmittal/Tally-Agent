"""Critic round-9 tests: short safety round, then grammar freeze.

Every probe named in tallybridge-critic-round8-2026-12-23.md: copilot
synonym flips accepted under the Ollama label (kam se kam / chhodkar /
alaawa / agle mahine / har client), fallback silent wrong vouchers
(₹15 rent, ₹50 purchase, discount-mila inversion, principal expensed),
fallback copilot inversions, cancel message, consent copy, mobile nav.
After this round the grammar is frozen — next verdict is a live model.
"""
import os
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import llm_intent
from ai_native import copilot_answer, parse_nl_entry
from ecosystem_phase2 import phase2_queue
from test_ai_round7 import _serve, _ollama

TODAY = date(2026, 12, 23)
ROOT = Path(__file__).parent


class _Base(unittest.TestCase):
    def setUp(self):
        self.q = phase2_queue()
        self.servers = []
        llm_intent.reset_cache()

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
        llm_intent.reset_cache()

    def run_copilot_stub(self, slots, query):
        srv, host = _serve(_ollama({"MARK": slots}))
        self.servers.append(srv)
        env = {"OLLAMA_HOST": host, "OLLAMA_MODEL": "qwen2.5:7b"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            return copilot_answer(query + " MARK", self.q, {}, today=TODAY)

    def assert_stub_rejected(self, a):
        self.assertEqual(a["parser"]["provider"], "offline", a)
        self.assertTrue(a["parser"]["fallback_reason"], a)


class CopilotSynonymSwapTests(_Base):
    """Stub swaps from round 8 must be refused to the rules fallback."""

    def test_kam_se_kam_emitted_under(self):
        a = self.run_copilot_stub(
            {"intent": "money_query", "amount_under": 500000},
            "kam se kam 5 lakh wale items")
        self.assert_stub_rejected(a)
        self.assertIn("at least ₹5,00,000", a["answer"])
        self.assertIn("3 items", a["answer"])  # incl. exactly ₹5,00,000

    def test_kam_se_kam_emitted_over_not_inclusive(self):
        a = self.run_copilot_stub(
            {"intent": "money_query", "amount_over": 500000,
             "amount_over_inclusive": False},
            "kam se kam 5 lakh wale items")
        self.assert_stub_rejected(a)

    def test_chhodkar_exclusion_dropped(self):
        a = self.run_copilot_stub({"intent": "money_query"},
                                 "Sharma ko chhodkar baaki sab")
        self.assert_stub_rejected(a)
        self.assertIn("excluding client Sharma", a["answer"])
        self.assertIn("1 open item", a["answer"])

    def test_alaawa_category_exclusion_dropped(self):
        a = self.run_copilot_stub({"intent": "money_query"},
                                 "GST ke alaawa saare items")
        self.assert_stub_rejected(a)
        self.assertIn("excluding gst", a["answer"])
        self.assertIn("6 open items", a["answer"])

    def test_agle_mahine_date_dropped(self):
        a = self.run_copilot_stub({"intent": "money_query"},
                                 "agle mahine due items")
        self.assert_stub_rejected(a)
        self.assertIn("due next month", a["answer"])

    def test_har_client_group_by_item(self):
        a = self.run_copilot_stub(
            {"intent": "ranking",
             "ranking": {"mode": "largest", "n": 1, "group_by": "item"}},
            "har client ka total, sabse bada client")
        self.assert_stub_rejected(a)
        self.assertIn("by client", a["answer"])
        self.assertIn("Sharma Traders (Demo): ₹19,05,500", a["answer"])


class FallbackEntrySafetyTests(_Base):
    def setUp(self):
        super().setUp()
        self.env_patch = mock.patch.dict(
            os.environ, {"OLLAMA_HOST": "http://127.0.0.1:9"}, clear=False)
        self.env_patch.start()
        os.environ.pop("GEMINI_API_KEY", None)
        llm_intent.reset_cache()

    def tearDown(self):
        self.env_patch.stop()
        super().tearDown()

    def test_tarikh_is_date_not_amount(self):
        r = parse_nl_entry(
            "pichhle mahine ki 15 tarikh ko rent 45000 cash diya tha", today=TODAY)
        self.assertTrue(r["ok"], r)
        v = r["voucher"]
        self.assertEqual(v["voucher_type"], "Payment")
        self.assertEqual(v["date"], "20261115")
        self.assertNotEqual(v["party_ledger"], "Tha")
        amounts = {e["ledger"]: e["amount"] for e in v["entries"]}
        self.assertEqual(amounts["Rent"], -45000)
        self.assertEqual(amounts["Cash"], 45000)

    def test_qty_times_rate(self):
        r = parse_nl_entry("Gupta se 50 piece 1000 rupaye per piece kharide",
                           today=TODAY)
        self.assertTrue(r["ok"], r)
        amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
        self.assertEqual(amounts["Purchases"], -50000)
        self.assertEqual(amounts["Gupta"], 50000)
        self.assertTrue(any("50 ×" in x for x in r["reasons"]))

    def test_discount_mila_is_payment(self):
        r = parse_nl_entry(
            "Gupta ko invoice 100000 ke against 95000 diye, 5000 discount mila",
            today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["voucher"]["voucher_type"], "Payment")
        amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
        self.assertEqual(amounts["Gupta"], -100000)
        self.assertEqual(amounts["Discount Received"], 5000)
        self.assertEqual(amounts["Bank / Cash"], 95000)

    def test_discount_diya_is_receipt(self):
        r = parse_nl_entry(
            "Gupta se invoice 100000 ke against 95000 mile, 5000 discount diya",
            today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["voucher"]["voucher_type"], "Receipt")
        amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
        self.assertEqual(amounts["Discount Allowed"], -5000)
        self.assertEqual(amounts["Gupta"], 100000)

    def test_principal_reduces_loan_not_expense(self):
        r = parse_nl_entry("loan ki kist mein principal 20000 kata", today=TODAY)
        self.assertTrue(r["ok"], r)
        ledgers = {e["ledger"] for e in r["voucher"]["entries"]}
        self.assertIn("Loan A/c", ledgers)
        self.assertNotIn("Interest / Loan EMI", ledgers)
        self.assertTrue(r["posting_blocked"])  # interest leg unknown
        self.assertLess(r["confidence"], 75)

    def test_multi_amount_roles_unclear_capped(self):
        r = parse_nl_entry("rent 45000 aur 5000 cash diya", today=TODAY)
        if r.get("ok"):
            self.assertLess(r["confidence"], 75, r)
            self.assertTrue(r["posting_blocked"], r)


class FallbackCopilotTests(_Base):
    def setUp(self):
        super().setUp()
        self.env_patch = mock.patch.dict(
            os.environ, {"OLLAMA_HOST": "http://127.0.0.1:9"}, clear=False)
        self.env_patch.start()
        os.environ.pop("GEMINI_API_KEY", None)
        llm_intent.reset_cache()

    def tearDown(self):
        self.env_patch.stop()
        super().tearDown()

    def ask(self, q):
        return copilot_answer(q, self.q, {}, today=TODAY)

    def test_critical_nahi_chahiye(self):
        a = self.ask("koi bhi critical nahi chahiye")
        self.assertIn("non-critical only", a["answer"])
        self.assertIn("0 critical items", a["answer"])

    def test_gst_ke_alaawa(self):
        a = self.ask("GST ke alaawa saare items")
        self.assertIn("excluding gst", a["answer"])
        self.assertIn("6 open items", a["answer"])

    def test_kam_se_kam(self):
        a = self.ask("kam se kam 5 lakh wale items")
        self.assertIn("at least ₹5,00,000", a["answer"])
        self.assertIn("3 items", a["answer"])

    def test_range_beech(self):
        a = self.ask("2 lakh se 5 lakh ke beech wale items")
        self.assertIn("over ₹2,00,000 and under ₹5,00,000", a["answer"])
        self.assertIn("1 item", a["answer"])

    def test_chhodkar_and_agle_mahine_and_har_client(self):
        a = self.ask("Sharma ko chhodkar baaki sab")
        self.assertIn("excluding client Sharma", a["answer"])
        a = self.ask("agle mahine due items")
        self.assertIn("due next month", a["answer"])
        a = self.ask("har client ka total, sabse bada client")
        self.assertIn("Patel Exports (Demo): ₹12,00,000", a["answer"])
        self.assertIn("biggest client total): Sharma", a["answer"])


class CancelConsentMobileTests(_Base):
    def test_cancel_before_provider_message(self):
        cancel = threading.Event()
        cancel.set()
        env = {"OLLAMA_HOST": "http://127.0.0.1:9"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY,
                               cancel_event=cancel)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("cancelled by user", r["parser"]["fallback_reason"])
        self.assertNotIn("Ollama not running", r["parser"]["fallback_reason"])

    def test_consent_copy_says_box_alone_does_nothing(self):
        html = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
        text = " ".join(html.split())
        self.assertIn("ticking this box alone does nothing", text)
        self.assertIn("either one off means nothing is sent", text)
        self.assertIn("your administrator", text)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("either one off = nothing sent", readme)

    def test_mobile_nav_labels_do_not_clip(self):
        css = (ROOT / "web/static/css/style.css").read_text(encoding="utf-8")
        self.assertIn("round 9: mobile nav", css)
        self.assertIn(".tb-nav-list{flex-wrap:wrap;overflow-x:visible", css)
        self.assertIn(".tb-nav-label{white-space:nowrap;overflow:visible", css)

    def test_grammar_freeze_note(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Grammar freeze (critic round 9", readme)
        self.assertIn("next AI verdict must come", readme)
        self.assertIn("60 held-out", readme)


if __name__ == "__main__":
    unittest.main()
