"""Critic round-7 tests: validator grounding vs adversarial stub LLM.

The 12 MARK probes from the round-6 critic report: hallucinated threshold,
flipped exclusion, wrong amount role, direction flip, invented
party/ledger/money account, GST rate swap, dropped salary legs, multi-entry
claimed single, hallucinated FX, hallucinated date. Every one must be
rejected or capped below the 75% gate — never accepted at flat confidence.
Plus Gemini schema/404/429/consent, total latency budget, fallback probes.
"""
import json
import os
import threading
import time
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import llm_intent
from ai_native import copilot_answer, parse_nl_entry
from ecosystem_phase2 import phase2_queue

TODAY = date(2026, 12, 23)


class _Stub(BaseHTTPRequestHandler):
    responder = staticmethod(lambda path, body, headers: (200, {}))
    delay = 0

    def log_message(self, *a):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        if type(self).delay:
            time.sleep(type(self).delay)
        status, payload = type(self).responder(self.path, body, self.headers)
        data = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_GET = _handle
    do_POST = _handle


def _serve(responder, delay=0):
    handler = type("H", (_Stub,), {"responder": staticmethod(responder),
                                   "delay": delay})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _ollama(slots_by_marker, seen=None):
    def respond(path, body, headers):
        if seen is not None:
            seen.append((path, body))
        if path == "/api/tags":
            return 200, {"models": [{"name": "qwen2.5:7b"}]}
        if path == "/api/chat":
            user = body["messages"][-1]["content"]
            for marker, slots in slots_by_marker.items():
                if marker in user:
                    content = slots if isinstance(slots, str) else json.dumps(slots)
                    return 200, {"message": {"content": content}}
            return 200, {"message": {"content": "{}"}}
        return 404, {}
    return respond


class AdversarialStubTests(unittest.TestCase):
    def setUp(self):
        self.q = phase2_queue()
        self.servers = []
        llm_intent.reset_cache()

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
        llm_intent.reset_cache()

    def env(self, slots, delay=0, seen=None):
        srv, host = _serve(_ollama(slots, seen), delay=delay)
        self.servers.append(srv)
        return {"OLLAMA_HOST": host, "OLLAMA_MODEL": "qwen2.5:7b"}

    def run_entry(self, slots, text):
        with mock.patch.dict(os.environ, self.env({"MARK": slots}), clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            return parse_nl_entry(text + " MARK", today=TODAY)

    def run_copilot(self, slots, query):
        with mock.patch.dict(os.environ, self.env({"MARK": slots}), clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            return copilot_answer(query + " MARK", self.q, {}, today=TODAY)

    def assert_not_confident_llm(self, r):
        """Rejected to fallback, refused, or capped below the 75% gate."""
        if r.get("parser", {}).get("provider") == "ollama" and r.get("ok"):
            self.assertLess(r["confidence"], 75, r)
            self.assertTrue(r.get("posting_blocked"), r)

    # MARK1 hallucinated copilot threshold
    def test_mark1_hallucinated_threshold(self):
        a = self.run_copilot({"intent": "money_query", "amount_over": 999999},
                             "show blocked money")
        self.assertEqual(a["parser"]["provider"], "offline")
        self.assertIn("hallucinated threshold", a["parser"]["fallback_reason"])
        self.assertNotIn("9,99,999", a["answer"])

    # MARK2 flipped exclusion
    def test_mark2_flipped_exclusion(self):
        a = self.run_copilot({"intent": "money_query",
                              "clients_include": ["Patel Exports"]},
                             "Patel ko chhod ke baki sab dikhao")
        self.assertEqual(a["parser"]["provider"], "offline")
        self.assertIn("exclusion flip", a["parser"]["fallback_reason"])
        self.assertNotIn("Patel Exports (Demo) only", a["answer"])

    # MARK3 wrong amount role (invoice vs received)
    def test_mark3_wrong_amount_role(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Receipt",
                            "party": "Gupta", "amount": 90000, "currency": "INR"},
                           "Gupta se 75000 mile invoice 90000 ka tha")
        self.assert_not_confident_llm(r)
        if r.get("ok"):
            gross = max(abs(e["amount"]) for e in r["voucher"]["entries"])
            self.assertNotEqual(gross, 90000)

    # MARK4 direction flip
    def test_mark4_direction_flip(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Expenses (check ledger)", "amount": 75000,
                            "currency": "INR"},
                           "Gupta se 75000 mile")
        self.assert_not_confident_llm(r)
        if r.get("ok"):
            self.assertEqual(r["voucher"]["voucher_type"], "Receipt")

    # MARK5 invented party/ledger/money account
    def test_mark5_invented_party_ledger_bank(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "party": "Reliance Industries", "ledger": "Consultancy",
                            "money_account": "HDFC Bank Current A/c",
                            "amount": 50000, "currency": "INR"},
                           "50000 diye")
        self.assert_not_confident_llm(r)
        self.assertIn("invented", r["parser"].get("fallback_reason", ""))

    # MARK6 GST rate swap 5 -> 28
    def test_mark6_gst_rate_swap(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Purchase",
                            "ledger": "Freight & Courier", "amount": 8500,
                            "currency": "INR",
                            "gst": {"rate": 28, "mode": "plus", "rcm": False}},
                           "freight 8500 GST 5%")
        self.assert_not_confident_llm(r)
        self.assertIn("rate swap", r["parser"].get("fallback_reason", ""))

    # MARK7 salary deductions dropped by LLM
    def test_mark7_salary_legs_dropped(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Salaries", "amount": 60000,
                            "currency": "INR",
                            "deductions": [{"name": "PF", "amount": 1800}]},
                           "salary breakup gross 60000 PF 1800 ESI 450 TDS 2000")
        self.assert_not_confident_llm(r)
        if r.get("ok"):  # fallback books every leg
            amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
            self.assertEqual(amounts.get("Bank / Cash"), 55750)

    # MARK8 multi-entry claimed as single
    def test_mark8_multi_claimed_single(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "amount": 45000, "currency": "INR"},
                           "teen entries: rent 45000, bijli 8000, chai 500 cash")
        self.assertFalse(r["ok"], r)
        self.assertTrue(r.get("needs_split"), r)

    # MARK9 hallucinated FX rate
    def test_mark9_hallucinated_fx(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Sales",
                            "party": "EuroMart", "amount": 12000,
                            "currency": "USD", "fx_rate": 83.5},
                           "export sale EuroMart ko 12000 USD")
        self.assertFalse(r["ok"], r)

    # MARK10 hallucinated old date
    def test_mark10_hallucinated_date(self):
        r = self.run_entry({"intent": "entry", "voucher_type": "Payment",
                            "ledger": "Rent", "amount": 45000, "currency": "INR",
                            "date": "2020-01-01"},
                           "Paid rent 45000 cash")
        self.assert_not_confident_llm(r)
        if r.get("ok"):
            self.assertNotEqual(r["voucher"]["date"], "20200101")

    # MARK11 malformed / wrong-type slots
    def test_mark11_malformed(self):
        r = self.run_entry("not json {{{", "Paid rent 45000 from HDFC")
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertTrue(r["ok"])

    # MARK12 category exclusion flip (GST na ho -> gst included)
    def test_mark12_category_flip(self):
        a = self.run_copilot({"intent": "money_query",
                              "categories_include": ["gst"]},
                             "10 lakh se upar GST na ho")
        self.assertEqual(a["parser"]["provider"], "offline")
        self.assertIn("₹12,00,000", a["answer"])

    def test_confidence_varies_and_bulk_ineligible(self):
        seen = []
        env = self.env({
            "rent": {"intent": "entry", "voucher_type": "Payment",
                     "ledger": "Rent", "money_account": "HDFC Bank Current A/c",
                     "amount": 45000, "currency": "INR"},
            "chai": {"intent": "entry", "voucher_type": "Payment",
                     "ledger": "Staff Welfare", "amount": 500, "currency": "INR"},
        }, seen=seen)
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            r1 = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY)
            r2 = parse_nl_entry("chai 500 cash diye", today=TODAY)
        self.assertEqual(r1["parser"]["provider"], "ollama", r1)
        self.assertNotEqual(r1["confidence"], r2["confidence"])
        self.assertFalse(r1["bulk_eligible"])
        self.assertFalse(r1["voucher"]["bulk_eligible"])
        # Ollama request carries ctx/keep_alive caps
        chat = [b for pth, b in seen if pth == "/api/chat"][0]
        self.assertEqual(chat["options"]["num_ctx"], 4096)
        self.assertEqual(chat["keep_alive"], "10m")


class GeminiStubTests(unittest.TestCase):
    def setUp(self):
        self.servers = []
        llm_intent.reset_cache()

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
        llm_intent.reset_cache()

    def gemini_env(self, responder):
        srv, host = _serve(responder)
        self.servers.append(srv)
        return {"OLLAMA_HOST": "http://127.0.0.1:9",
                "GEMINI_API_KEY": "test-key-not-real",
                # consent is AND (round 8): env opt-in + UI tick
                "TALLYBRIDGE_GEMINI_CONSENT": "yes",
                "GEMINI_BASE_URL": host}

    def test_default_model_current(self):
        self.assertEqual(llm_intent.DEFAULT_GEMINI_MODEL, "gemini-3.5-flash-lite")

    def test_consent_gate_blocks_send(self):
        called = []
        def gemini(path, body, headers):
            called.append(path)
            return 200, {}
        with mock.patch.dict(os.environ, self.gemini_env(gemini), clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            os.environ.pop("TALLYBRIDGE_GEMINI_CONSENT", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY)
            t = llm_intent.test_connection()
        self.assertEqual(called, [])  # nothing sent without consent
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("consent", r["parser"]["fallback_reason"])
        self.assertFalse(t["success"])
        self.assertIn("consent", t["message"])

    def test_schema_sent_and_real_test_call(self):
        seen = []
        def gemini(path, body, headers):
            seen.append((path, body))
            slots = {"ok": True} if "ping" in json.dumps(body) else {
                "intent": "entry", "voucher_type": "Sales", "ledger": "Sales",
                "amount": 50000, "currency": "INR",
                "gst": {"rate": 18, "mode": "plus", "rcm": False}}
            return 200, {"candidates": [{"content": {"parts": [
                {"text": json.dumps(slots)}]}}]}
        with mock.patch.dict(os.environ, self.gemini_env(gemini), clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                               gemini_consent=True)
            t = llm_intent.test_connection(gemini_consent=True)
        self.assertEqual(r["parser"]["provider"], "gemini", r)
        gen = seen[0][1]["generationConfig"]
        self.assertIn("responseSchema", gen)
        self.assertEqual(gen["responseSchema"]["type"], "OBJECT")
        self.assertLessEqual(gen["maxOutputTokens"], 1024)
        self.assertTrue(t["success"], t)
        self.assertIn("real test call", t["message"])

    def test_404_and_429_honest(self):
        for status, needle in ((404, "404"), (429, "quota")):
            def gemini(path, body, headers, status=status):
                return status, {"error": {"message": "stub"}}
            with mock.patch.dict(os.environ, self.gemini_env(gemini), clear=False), \
                    mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
                llm_intent.reset_cache()
                t = llm_intent.test_connection(gemini_consent=True)
                r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                                   gemini_consent=True)
            self.assertFalse(t["success"])
            self.assertIn(needle, t["message"])
            self.assertEqual(r["parser"]["provider"], "offline")
            self.assertIn(needle, r["parser"]["fallback_reason"])

    def test_base_host_allowlist(self):
        self.assertTrue(llm_intent._gemini_base_ok(
            "https://generativelanguage.googleapis.com/v1beta"))
        self.assertFalse(llm_intent._gemini_base_ok("https://evil.example.com"))
        self.assertTrue(llm_intent._ollama_host_ok("http://localhost:11434"))
        self.assertTrue(llm_intent._ollama_host_ok("http://192.168.1.5:11434"))
        self.assertFalse(llm_intent._ollama_host_ok("http://evil.example.com"))


class LatencyBudgetTests(unittest.TestCase):
    def test_total_budget_across_providers(self):
        # Slow Ollama (3s) + budget 1s => fallback inside ~budget, Gemini not
        # given a fresh full timeout afterwards.
        def slow(path, body, headers):
            if path == "/api/tags":
                return 200, {"models": [{"name": "qwen2.5:7b"}]}
            return 200, {"message": {"content": "{}"}}
        srv, host = _serve(slow, delay=3)
        env = {"OLLAMA_HOST": host, "TALLYBRIDGE_LLM_TIMEOUT": "1"}
        try:
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("GEMINI_API_KEY", None)
                llm_intent.reset_cache()
                started = time.time()
                r = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY)
                elapsed = time.time() - started
        finally:
            srv.shutdown()
            llm_intent.reset_cache()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertLess(elapsed, 2.5)

    def test_input_cap(self):
        with mock.patch.dict(os.environ, {"OLLAMA_HOST": "http://127.0.0.1:9"},
                             clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            with self.assertRaises(llm_intent.LLMUnavailable):
                llm_intent.parse_with_llm("entry", "x" * 2001)


class FallbackProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q = phase2_queue()

    def setUp(self):
        self.env = mock.patch.dict(
            os.environ, {"OLLAMA_HOST": "http://127.0.0.1:9"}, clear=False)
        self.env.start()
        os.environ.pop("GEMINI_API_KEY", None)
        llm_intent.reset_cache()

    def tearDown(self):
        self.env.stop()
        llm_intent.reset_cache()

    def ask(self, q):
        return copilot_answer(q, self.q, {}, today=TODAY)

    def test_round6_fallback_probes(self):
        a = self.ask("paanch lakh se zyada, GST chhodkar, Patel ke nahi")
        self.assertIn("₹9,20,000", a["answer"])
        self.assertIn("excluding gst", a["answer"])
        self.assertIn("excluding client Patel", a["answer"])
        a = self.ask("sabse chhota item Sharma")
        self.assertIn("Smallest item", a["answer"])
        self.assertIn("₹2,000", a["answer"])
        a = self.ask("doosra sabse bada receivable")
        self.assertIn("EuroMart India", a["answer"])
        self.assertIn("₹9,20,000", a["answer"])
        a = self.ask("45 din se purane overdue")
        self.assertIn("overdue by more than 45 days", a["answer"])
        self.assertIn("₹5,00,000", a["answer"])
        a = self.ask("parso tak due")
        self.assertIn("parso", a["answer"])
        self.assertIn("₹16,95,000", a["answer"])
        a = self.ask("Sharma aur Patel dono ko chhod ke")
        self.assertNotEqual(a["intent"], "compare_clients")
        self.assertIn("Nothing matches", a["answer"])
        a = self.ask("receivables 2 lakh se kam, overdue na ho")
        self.assertIn("not overdue", a["answer"])
        self.assertNotIn("overdue only", a["answer"])


if __name__ == "__main__":
    unittest.main()
