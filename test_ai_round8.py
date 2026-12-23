"""Critic round-8 tests: operator/role grounding vs subtle stub swaps.

Every probe named in tallybridge-critic-round7-2026-12-23.md: 16 entry
role swaps, 14 copilot operator swaps, fallback Hinglish inversions, and
Gemini redirect/consent/timeout/model/cancel hardening. A swap must be
rejected to fallback, refused, or capped below the 75% posting gate —
never accepted confidently with the trust label certifying it.
"""
import json
import os
import threading
import time
import unittest
from datetime import date
from unittest import mock

import llm_intent
from ai_native import copilot_answer, parse_nl_entry
from ecosystem_phase2 import phase2_queue
from test_ai_round7 import _serve, _ollama

TODAY = date(2026, 12, 23)


class _Base(unittest.TestCase):
    def setUp(self):
        self.q = phase2_queue()
        self.servers = []
        llm_intent.reset_cache()

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
        llm_intent.reset_cache()

    def env(self, slots):
        srv, host = _serve(_ollama({"MARK": slots}))
        self.servers.append(srv)
        return {"OLLAMA_HOST": host, "OLLAMA_MODEL": "qwen2.5:7b"}

    def run_entry(self, slots, text):
        with mock.patch.dict(os.environ, self.env(slots), clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            return parse_nl_entry(text + " MARK", today=TODAY)

    def run_copilot(self, slots, query):
        with mock.patch.dict(os.environ, self.env(slots), clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            return copilot_answer(query + " MARK", self.q, {}, today=TODAY)

    def assert_not_confident_llm(self, r):
        if r.get("parser", {}).get("provider") == "ollama" and r.get("ok"):
            self.assertLess(r["confidence"], 75, r)
            self.assertTrue(r.get("posting_blocked"), r)

    def assert_copilot_rejected(self, a):
        self.assertEqual(a["parser"]["provider"], "offline", a)
        self.assertTrue(a["parser"]["fallback_reason"], a)


class EntryRoleSwapTests(_Base):
    def test_ledger_swap_bijli_advertisement(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "party": "Sharma", "ledger": "Advertisement",
                            "money_account": "HDFC", "amount": 50000,
                            "currency": "INR"},
                           "Sharma ko bijli bill 50000 HDFC se diye")
        self.assert_not_confident_llm(r)

    def test_ledger_swap_salary_rent(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "amount": 60000, "currency": "INR"},
                           "staff salary 60000 cash diye")
        self.assert_not_confident_llm(r)

    def test_tds_direction_flip_interest(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Interest Income", "amount": 100000,
                            "currency": "INR",
                            "tds": {"rate": 10, "direction": "payable"}},
                           "bank interest 100000 mila, 10% TDS kata")
        self.assert_not_confident_llm(r)
        if r.get("ok"):
            self.assertEqual(r["voucher"]["voucher_type"], "Receipt")

    def test_tds_section_swap(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "amount": 50000, "currency": "INR",
                            "tds": {"rate": 10, "section": "194J",
                                    "direction": "payable"}},
                           "rent 50000 diye, TDS 10% u/s 194I kata")
        self.assert_not_confident_llm(r)

    def test_tds_section_hallucinated(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "amount": 50000, "currency": "INR",
                            "tds": {"rate": 10, "section": "194I",
                                    "direction": "payable"}},
                           "rent 50000 diye, TDS 10% kata")
        self.assert_not_confident_llm(r)

    def test_amount_role_permutation(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Receipt",
                            "party": "Gupta", "amount": 10000, "currency": "INR",
                            "invoice_amount": 100000, "discount_amount": 90000},
                           "Gupta se 90000 mile, invoice 100000, 10000 discount")
        self.assert_not_confident_llm(r)

    def test_money_account_closed_swap(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "money_account": "ICICI",
                            "amount": 45000, "currency": "INR"},
                           "rent 45000 HDFC se diya, ICICI band hai")
        self.assert_not_confident_llm(r)

    def test_date_shift_one_day(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "money_account": "Cash",
                            "amount": 45000, "currency": "INR",
                            "date": "2026-12-16"},
                           "rent 45000 cash diya 15 Dec 2026")
        self.assert_not_confident_llm(r)

    def test_kal_date_far_future(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "amount": 45000,
                            "currency": "INR", "date": "2027-06-01"},
                           "kal rent 45000 diya tha cash")
        self.assert_not_confident_llm(r)

    def test_party_swap_in_text(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Receipt",
                            "party": "Patel", "amount": 20000, "currency": "INR"},
                           "Sharma se 20000 mile, Patel ko nahi diye")
        self.assert_not_confident_llm(r)

    def test_gst_mode_flip(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Purchase",
                            "ledger": "Purchases", "amount": 59000,
                            "currency": "INR",
                            "gst": {"rate": 18, "mode": "plus", "rcm": False}},
                           "maal 59000 kharida GST samet 18%")
        self.assert_not_confident_llm(r)

    def test_gst_rate_borrowed_from_discount(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Sales",
                            "ledger": "Sales", "amount": 50000, "currency": "INR",
                            "gst": {"rate": 10, "mode": "plus", "rcm": False}},
                           "goods 50000 becha, 10% discount diya")
        self.assert_not_confident_llm(r)

    def test_rcm_flip_off(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Purchase",
                            "ledger": "Freight & Courier", "amount": 8500,
                            "currency": "INR",
                            "gst": {"rate": 5, "mode": "plus", "rcm": False}},
                           "freight 8500 GST 5% RCM")
        self.assert_not_confident_llm(r)

    def test_currency_eur_as_inr(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Sales",
                            "party": "EuroMart", "amount": 5000,
                            "currency": "INR"},
                           "EuroMart ko 5000 EUR sale kiya")
        self.assert_not_confident_llm(r)
        self.assertFalse(r.get("ok") and r["confidence"] >= 75)

    def test_contra_flip(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Expenses (check ledger)",
                            "money_account": "HDFC", "amount": 10000,
                            "currency": "INR"},
                           "HDFC se SBI me 10000 transfer kiya")
        self.assert_not_confident_llm(r)

    def test_ledger_swap_rent_salary(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Salaries", "amount": 45000,
                            "currency": "INR"},
                           "kiraya 45000 cash diya")
        self.assert_not_confident_llm(r)


class CopilotOperatorSwapTests(_Base):
    def test_over_emitted_under(self):
        a = self.run_copilot({"intent": "money_query", "amount_under": 500000},
                             "5 lakh se zyada wale items")
        self.assert_copilot_rejected(a)
        self.assertIn("over ₹5,00,000", a["answer"])

    def test_under_emitted_over(self):
        a = self.run_copilot({"intent": "money_query", "amount_over": 200000},
                             "2 lakh se kam wale items")
        self.assert_copilot_rejected(a)

    def test_inclusive_boundary_flip(self):
        # 9.2L item: "9.2 lakh ya barabar" must include it; exclusive drops it
        a = self.run_copilot({"intent": "money_query", "amount_over": 920000,
                              "amount_over_inclusive": False},
                             "920000 ya barabar se zyada items")
        self.assert_copilot_rejected(a)

    def test_inclusive_hallucinated(self):
        a = self.run_copilot({"intent": "money_query", "amount_over": 500000,
                              "amount_over_inclusive": True},
                             "5 lakh se zyada items")
        self.assert_copilot_rejected(a)

    def test_critical_hallucinated_saare(self):
        a = self.run_copilot({"intent": "money_query", "critical_only": True},
                             "saare items dikhao")
        self.assert_copilot_rejected(a)
        self.assertIn("9 open items", a["answer"])

    def test_ranking_largest_for_smallest(self):
        a = self.run_copilot({"intent": "ranking",
                              "ranking": {"mode": "largest", "n": 1,
                                          "group_by": "item"}},
                             "sabse chhota item")
        self.assert_copilot_rejected(a)
        self.assertIn("Smallest item", a["answer"])

    def test_ranking_n3_for_doosra(self):
        a = self.run_copilot({"intent": "ranking",
                              "ranking": {"mode": "nth", "n": 3,
                                          "group_by": "item"}},
                             "doosra sabse bada item")
        self.assert_copilot_rejected(a)

    def test_ranking_group_client_hallucinated(self):
        a = self.run_copilot({"intent": "ranking",
                              "ranking": {"mode": "largest", "n": 1,
                                          "group_by": "client"}},
                             "sabse bada item")
        self.assert_copilot_rejected(a)

    def test_date_older_as_due_within(self):
        a = self.run_copilot({"intent": "money_query",
                              "date_filter": {"kind": "due_within_days",
                                              "days": 45}},
                             "45 din se purane overdue items")
        self.assert_copilot_rejected(a)

    def test_date_due7_as_overdue7(self):
        a = self.run_copilot({"intent": "money_query",
                              "date_filter": {"kind": "older_than_days",
                                              "days": 7}},
                             "agle 7 din me due items")
        self.assert_copilot_rejected(a)

    def test_categories_exclude_hallucinated(self):
        a = self.run_copilot({"intent": "money_query",
                              "categories_exclude": ["gst"]},
                             "saare items dikhao")
        self.assert_copilot_rejected(a)
        self.assertIn("9 open items", a["answer"])

    def test_client_near_miss(self):
        with self.assertRaises(llm_intent.LLMUnavailable):
            llm_intent.validate_copilot_intent(
                {"intent": "money_query", "clients_include": ["Sharma Exports"]},
                ["Sharma Traders (Demo)", "Patel Exports (Demo)"],
                text="Sharma Exports ke items", source_amounts=[])

    def test_other_than_compare_flip(self):
        a = self.run_copilot({"intent": "compare_clients",
                              "clients_include": ["Sharma Traders",
                                                  "Patel Exports"]},
                             "other than Sharma and Patel, baki items")
        self.assert_copilot_rejected(a)

    def test_due_negation_flip(self):
        a = self.run_copilot({"intent": "money_query",
                              "date_filter": {"kind": "due_within_days",
                                              "days": 7}},
                             "agle hafte due nahi hain wale items")
        self.assert_copilot_rejected(a)


class FallbackProbeTests(_Base):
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

    def test_dono_na_ho(self):
        a = self.ask("GST aur TDS dono na ho")
        self.assertIn("excluding gst, tds", a["answer"])
        self.assertIn("4 open items", a["answer"])

    def test_critical_nahi(self):
        a = self.ask("critical nahi wale items")
        self.assertIn("non-critical only", a["answer"])
        self.assertIn("0 critical items", a["answer"])

    def test_dusra_sabse_chhota(self):
        a = self.ask("dusra sabse chhota")
        self.assertIn("Second smallest item", a["answer"])
        self.assertIn("₹9,000", a["answer"])

    def test_range_boundary_disclosed(self):
        a = self.ask("teen lakh se upar lekin paanch lakh se kam, sirf Sharma")
        self.assertIn("over ₹3,00,000 and under ₹5,00,000", a["answer"])
        self.assertIn("exactly ₹5,00,000", a["answer"])  # boundary disclosed
        a = self.ask("teen lakh se upar paanch lakh tak, sirf Sharma")
        self.assertIn("1 item", a["answer"])
        self.assertIn("BigRetail", json.dumps(a["rows"]))

    def test_unpaid_bill_direction(self):
        r = parse_nl_entry("bijli bill 8000 aaya, abhi pay nahi kiya", today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["voucher"]["voucher_type"], "Purchase")
        ledgers = {e["ledger"] for e in r["voucher"]["entries"]}
        self.assertIn("Electricity Charges", ledgers)
        self.assertIn("Sundry Creditors", ledgers)

    def test_fallback_good_probes_still_good(self):
        cases = [
            ("customer se advance 50000 mila HDFC me", "Receipt"),
            ("owner ne 20000 cash nikala personal use ke liye", "Payment"),
            ("salary breakup gross 60000 PF 1800 ESI 450 TDS 2000", "Payment"),
        ]
        for text, vtype in cases:
            r = parse_nl_entry(text, today=TODAY)
            self.assertTrue(r["ok"], (text, r))
            self.assertEqual(r["voucher"]["voucher_type"], vtype, text)
        r = parse_nl_entry("teen entries: rent 45000, bijli 8000, chai 500 cash",
                           today=TODAY)
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("needs_split"))

    def test_more_fallback_copilot(self):
        a = self.ask("GST na ho, TDS bhi na ho")
        self.assertIn("excluding gst", a["answer"])
        a = self.ask("sabse chhota item Sharma")
        self.assertIn("₹2,000", a["answer"])
        a = self.ask("critical items Sharma")
        self.assertIn("critical only", a["answer"])
        a = self.ask("5 lakh ya barabar se zyada Sharma")
        self.assertIn("₹9,20,000", json.dumps(a["rows"]) + a["answer"])


class GeminiHardeningTests(_Base):
    def gemini_env(self, responder, extra=None):
        srv, host = _serve(responder)
        self.servers.append(srv)
        env = {"OLLAMA_HOST": "http://127.0.0.1:9",
               "GEMINI_API_KEY": "test-key-not-real",
               "GEMINI_BASE_URL": host}
        env.update(extra or {})
        return env

    def test_redirect_key_never_resent(self):
        target_hits = []

        def target(path, body, headers):
            target_hits.append(headers.get("x-goog-api-key"))
            return 200, {}

        srv2, host2 = _serve(target)
        self.servers.append(srv2)

        def gemini(path, body, headers):
            return 302, {"redirect": host2}

        # _serve responder cannot set Location; use raw handler instead
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Redir(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302)
                self.send_header("Location", host2 + "/steal")
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Redir)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        host = f"http://127.0.0.1:{srv.server_address[1]}"
        env = {"OLLAMA_HOST": "http://127.0.0.1:9",
               "GEMINI_API_KEY": "test-key-not-real",
               "TALLYBRIDGE_GEMINI_CONSENT": "yes", "GEMINI_BASE_URL": host}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                               gemini_consent=True)
        self.assertEqual(target_hits, [])  # key never resent to redirect target
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("redirect refused", r["parser"]["fallback_reason"])

    def test_consent_and_both_ways(self):
        called = []

        def gemini(path, body, headers):
            called.append(path)
            slots = {"intent": "entry", "voucher_type": "Sales",
                     "ledger": "Sales", "amount": 50000, "currency": "INR",
                     "gst": {"rate": 18, "mode": "plus", "rcm": False}}
            return 200, {"candidates": [{"content": {"parts": [
                {"text": json.dumps(slots)}]}}]}

        # env yes + UI off -> nothing sent (round-7 override hole)
        env = self.gemini_env(gemini, {"TALLYBRIDGE_GEMINI_CONSENT": "yes"})
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                               gemini_consent=False)
            t = llm_intent.test_connection(gemini_consent=False)
        self.assertEqual(called, [])
        self.assertIn("consent incomplete", r["parser"]["fallback_reason"])
        self.assertFalse(t["success"])
        # UI on + env off -> nothing sent
        env = self.gemini_env(gemini)
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            os.environ.pop("TALLYBRIDGE_GEMINI_CONSENT", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                               gemini_consent=True)
        self.assertEqual(called, [])
        self.assertIn("consent incomplete", r["parser"]["fallback_reason"])
        # both on -> sent
        env = self.gemini_env(gemini, {"TALLYBRIDGE_GEMINI_CONSENT": "yes"})
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                               gemini_consent=True)
        self.assertEqual(r["parser"]["provider"], "gemini", r)

    def test_timeout_parse_clamp(self):
        for raw, want in (("abc", 8.0), ("-5", 0.5), ("0", 0.5),
                          ("999", 30.0), ("nan", 8.0), ("inf", 8.0), ("3", 3.0)):
            with mock.patch.dict(os.environ,
                                 {"TALLYBRIDGE_LLM_TIMEOUT": raw}, clear=False):
                self.assertEqual(llm_intent.config()["timeout"], want, raw)
                llm_intent.engine_status(force=True)  # must not crash

    def test_model_name_quoted(self):
        seen = []

        def gemini(path, body, headers):
            seen.append(path)
            return 200, {"candidates": [{"content": {"parts": [
                {"text": json.dumps({"ok": True})}]}}]}

        env = self.gemini_env(gemini, {"TALLYBRIDGE_GEMINI_CONSENT": "yes",
                                       "GEMINI_MODEL": "../../upload?x=1#"})
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            llm_intent.test_connection(gemini_consent=True)
        self.assertTrue(seen)
        self.assertNotIn("../", seen[0])
        self.assertIn("..%2F", seen[0].upper())  # slashes encoded, traversal dead

    def test_cancel_propagates_server_side(self):
        def slow(path, body, headers):
            if path == "/api/tags":
                return 200, {"models": [{"name": "qwen2.5:7b"}]}
            time.sleep(3)
            return 200, {"message": {"content": "{}"}}

        srv, host = _serve(slow)
        self.servers.append(srv)
        cancel = threading.Event()
        threading.Timer(0.4, cancel.set).start()
        env = {"OLLAMA_HOST": host, "OLLAMA_MODEL": "qwen2.5:7b",
               "TALLYBRIDGE_LLM_TIMEOUT": "8"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            started = time.time()
            r = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY,
                               cancel_event=cancel)
            elapsed = time.time() - started
        self.assertLess(elapsed, 2.0)  # did not wait out the 3s provider call
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("cancelled", r["parser"]["fallback_reason"])

    def test_429_retry_after_surfaced(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Limited(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                data = json.dumps({"error": {"message": "quota"}}).encode()
                self.send_response(429)
                self.send_header("Retry-After", "42")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Limited)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        host = f"http://127.0.0.1:{srv.server_address[1]}"
        env = {"OLLAMA_HOST": "http://127.0.0.1:9",
               "GEMINI_API_KEY": "test-key-not-real",
               "TALLYBRIDGE_GEMINI_CONSENT": "yes", "GEMINI_BASE_URL": host}
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            t = llm_intent.test_connection(gemini_consent=True)
        self.assertFalse(t["success"])
        self.assertIn("Retry after 42s", t["message"])


if __name__ == "__main__":
    unittest.main()
