"""Critic round-6 tests: LLM intent layer (Ollama local / Gemini / offline).

Stub HTTP servers stand in for Ollama and Gemini — no real model, no key.
The validator must reject hallucinated/malformed slots and fall back to
offline rules with disclosure. Round-5 critic probes are regression-tested
against the deterministic fallback too (guards regardless of parser).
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
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _handle
    do_POST = _handle


def _serve(responder, delay=0):
    handler = type("H", (_Stub,), {"responder": staticmethod(responder),
                                   "delay": delay})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _ollama_responder(slots_by_marker):
    def respond(path, body, headers):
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


class LLMStubTests(unittest.TestCase):
    def setUp(self):
        self.q = phase2_queue()
        self.servers = []
        llm_intent.reset_cache()

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
        llm_intent.reset_cache()

    def ollama_env(self, slots, delay=0):
        srv, host = _serve(_ollama_responder(slots), delay=delay)
        self.servers.append(srv)
        return {"OLLAMA_HOST": host, "OLLAMA_MODEL": "qwen2.5:7b"}

    def test_ollama_copilot_hinglish_negation(self):
        env = self.ollama_env({"GST na ho": {
            "intent": "money_query", "categories_exclude": ["gst"],
            "amount_over": 1000000}})
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            a = copilot_answer("koi item hai jo 10 lakh se upar ho aur GST na ho?",
                               self.q, {}, today=TODAY)
        self.assertEqual(a["parser"]["provider"], "ollama")
        self.assertIn("₹12,00,000", a["answer"])
        self.assertIn("excluding gst", a["answer"])

    def test_ollama_entry_percent_of_recomputed(self):
        env = self.ollama_env({"depreciation": {
            "intent": "entry", "voucher_type": "Journal", "ledger": "Depreciation",
            "contra_ledger": "Accumulated Depreciation", "amount": None,
            "currency": "INR", "percent_of": {"rate": 10, "base_amount": 800000}}})
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("depreciation plant machinery par 10% 800000 ki value par",
                               today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "ollama")
        amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
        self.assertEqual(amounts["Depreciation"], -80000)

    def test_hallucinated_amount_rejected_falls_back(self):
        env = self.ollama_env({"rent": {
            "intent": "entry", "voucher_type": "Payment", "ledger": "Rent",
            "money_account": "HDFC Bank Current A/c", "amount": 99999,
            "currency": "INR"}})
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("hallucinated", r["parser"]["fallback_reason"])
        amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
        self.assertEqual(amounts["Rent"], -45000)

    def test_malformed_json_falls_back(self):
        env = self.ollama_env({"rent": "not json at all {{{"})
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("fallback", r["parser"]["label"])

    def test_gemini_when_ollama_down(self):
        def gemini(path, body, headers):
            assert headers.get("x-goog-api-key") == "test-key-not-real"
            slots = {"intent": "entry", "voucher_type": "Sales", "ledger": "Sales",
                     "amount": 50000, "currency": "INR",
                     "gst": {"rate": 18, "mode": "plus", "rcm": False}}
            return 200, {"candidates": [{"content": {"parts": [
                {"text": json.dumps(slots)}]}}]}
        srv, host = _serve(gemini)
        self.servers.append(srv)
        env = {"OLLAMA_HOST": "http://127.0.0.1:9", "GEMINI_API_KEY": "test-key-not-real",
               "GEMINI_BASE_URL": host, "GEMINI_MODEL": "gemini-3.5-flash-lite",
               "TALLYBRIDGE_GEMINI_CONSENT": "yes"}
        # stub host is 127.0.0.1; production allowlist requires Google's host
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(llm_intent, "_gemini_base_ok", return_value=True):
            llm_intent.reset_cache()
            r = parse_nl_entry("service di 50000 plus 18% GST", today=TODAY,
                               gemini_consent=True)  # AND: env + UI tick (round 8)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "gemini")
        amounts = {e["ledger"]: e["amount"] for e in r["voucher"]["entries"]}
        self.assertEqual(amounts["Sales"], 50000)
        self.assertEqual(amounts["CGST Output"], 4500)
        self.assertEqual(amounts["Sundry Debtors"], -59000)

    def test_both_down_offline_disclosed(self):
        env = {"OLLAMA_HOST": "http://127.0.0.1:9"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            a = copilot_answer("Show money to recover", self.q, {}, today=TODAY)
            st = llm_intent.engine_status(force=True)
        self.assertEqual(a["parser"]["provider"], "offline")
        self.assertIn("Ollama not running", a["parser"]["fallback_reason"])
        self.assertEqual(st["provider"], "offline")
        self.assertIn("ollama pull qwen2.5:7b", " ".join(st["setup"]["ollama_steps"]))
        self.assertIn("GEMINI_API_KEY", " ".join(st["setup"]["gemini_steps"]))

    def test_timeout_falls_back(self):
        env = self.ollama_env({"rent": {"intent": "entry"}}, delay=1.0)
        env["TALLYBRIDGE_LLM_TIMEOUT"] = "0.2"
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            llm_intent.reset_cache()
            r = parse_nl_entry("Paid rent 45000 from HDFC", today=TODAY)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "offline")

    def test_validator_rejects_unknown_client_and_bad_gst(self):
        with self.assertRaises(llm_intent.LLMUnavailable):
            llm_intent.validate_copilot_intent(
                {"intent": "money_query", "clients_include": ["Acme Corp"]},
                ["Sharma Traders (Demo)"])
        with self.assertRaises(llm_intent.LLMUnavailable):
            llm_intent.validate_entry_slots(
                {"intent": "entry", "voucher_type": "Sales", "amount": 1000,
                 "gst": {"rate": 7, "mode": "plus"}}, [1000])

    def test_builder_guards_usd_multi_salary_rcm(self):
        usd = llm_intent.build_voucher_from_slots(
            llm_intent.validate_entry_slots(
                {"intent": "entry", "voucher_type": "Sales", "amount": 12000,
                 "currency": "USD", "party": "EuroMart"}, [12000]),
            "export sale EuroMart ko 12000 USD", today=TODAY)
        self.assertFalse(usd["ok"])
        self.assertIn("USD", usd["error"])
        multi = llm_intent.build_voucher_from_slots(
            {"intent": "multi_entry", "ambiguity": []},
            "teen entries: rent 45000, bijli 8000, chai 500", today=TODAY)
        self.assertFalse(multi["ok"])
        self.assertTrue(multi["needs_split"])
        salary = llm_intent.build_voucher_from_slots(
            llm_intent.validate_entry_slots(
                {"intent": "entry", "voucher_type": "Payment", "ledger": "Salaries",
                 "amount": 60000, "currency": "INR",
                 "deductions": [{"name": "PF", "amount": 1800},
                                {"name": "ESI", "amount": 450},
                                {"name": "TDS", "amount": 2000}]},
                [60000, 1800, 450, 2000]),
            "salary breakup gross 60000 PF 1800 ESI 450 TDS 2000", today=TODAY)
        amounts = {e["ledger"]: e["amount"] for e in salary["voucher"]["entries"]}
        self.assertEqual(amounts["Bank / Cash"], 55750)
        self.assertEqual(amounts["ESI Payable"], 450)


class Round5FallbackGuards(unittest.TestCase):
    """Deterministic fallback must not silently misanswer round-5 probes."""
    @classmethod
    def setUpClass(cls):
        cls.q = phase2_queue()

    def setUp(self):
        llm_intent.reset_cache()
        self.env = mock.patch.dict(
            os.environ, {"OLLAMA_HOST": "http://127.0.0.1:9"}, clear=False)
        self.env.start()
        os.environ.pop("GEMINI_API_KEY", None)

    def tearDown(self):
        self.env.stop()
        llm_intent.reset_cache()

    def ask(self, q):
        return copilot_answer(q, self.q, {}, today=TODAY)

    def test_copilot_probes(self):
        self.assertIn("₹12,00,000", self.ask(
            "koi item hai jo 10 lakh se upar ho aur GST na ho?")["answer"])
        a = self.ask("Sharma ke GST items 50k se upar jo agle hafte due nahi hain, Patel ko chhod ke")
        self.assertIn("₹90,000", a["answer"])
        self.assertIn("₹2,75,000", self.ask(
            "items due in next 7 days but not GST and above 25000")["answer"])
        self.assertIn("2 open items", self.ask("kal tak kya due hai")["answer"])
        self.assertIn("Nothing matches", self.ask("items older than 60 days")["answer"])
        self.assertIn("1 open item", self.ask(
            "aaj se 30 din me kya due hai, sirf Sharma")["answer"])
        self.assertIn("0 items", self.ask(
            "receivables above 5 lakh due next month")["answer"])
        self.assertIn("Nothing matches", self.ask(
            "total stuck for clients other than Sharma and Patel")["answer"])
        self.assertIn("Patel", self.ask(
            "which client has the least stuck money")["answer"])
        self.assertIn("EuroMart India", self.ask("second largest stuck item")["answer"])
        self.assertIn("5 items", self.ask("90000 se zyada ya barabar")["answer"])
        a = self.ask("sabse bada item aur dusra kaun hai")
        self.assertIn("EuroMart GmbH", a["answer"])
        self.assertIn("EuroMart India", a["answer"])
        self.assertEqual(self.ask("due before Diwali")["intent"], "cant_answer")

    def test_nl_probes(self):
        def entries(text):
            r = parse_nl_entry(text, today=TODAY)
            v = r.get("voucher") or {}
            return r, {e["ledger"]: e["amount"] for e in v.get("entries", [])}, v
        r, _, _ = entries("teen entries: rent 45000, bijli 8000, chai 500 cash")
        self.assertFalse(r["ok"]); self.assertTrue(r["needs_split"])
        _, e, _ = entries("depreciation plant machinery par 10% 800000 ki value par")
        self.assertEqual(e["Depreciation"], -80000)
        _, e, _ = entries("professional fees 80000, 194J TDS 10% deduct karke bank se diye")
        self.assertEqual(e["TDS Payable"], 8000)
        _, e, _ = entries("rent 60000 diya TDS 194I 10% kaat ke")
        self.assertEqual(e["TDS Payable"], 6000)
        _, e, _ = entries("salary breakup gross 60000 PF 1800 ESI 450 TDS 2000 net bank")
        self.assertEqual(e["Bank / Cash"], 55750)
        r, _, _ = entries("export sale EuroMart ko 12000 USD, FOB")
        self.assertFalse(r["ok"])
        _, e, v = entries("sawa do lakh ka maal kharida udhaar")
        self.assertEqual(e["Purchases"], -225000)
        self.assertNotEqual(v["party_ledger"], "Udhaar")
        _, e, v = entries("NEFT se Gupta ko 2 lakh bheje advance ke liye")
        self.assertEqual(v["party_ledger"], "Gupta")
        _, e, _ = entries("freight 8500 GST 5% RCM")
        self.assertEqual(e["GST Payable (RCM)"], 425)
        r, _, _ = entries("legal fees 50000 advocate ko, RCM applicable")
        self.assertFalse(r["ok"])
        _, e, v = entries("interest received FD par 12500 TDS kata 1250")
        self.assertEqual(v["voucher_type"], "Receipt")
        self.assertEqual(e["TDS Receivable"], -1250)
        _, e, _ = entries("invoice 118000 ka tha, 100000 aaya, baki discount de diya")
        self.assertEqual(e["Discount Allowed"], -18000)
        _, e, _ = entries("purani machine bechi 40000, book value 55000")
        self.assertEqual(e["Loss on Sale of Asset"], -15000)
        _, e, _ = entries("advance salary 10000")
        self.assertIn("Staff Advance", e)
        _, e, _ = entries("director ko loan diya 3 lakh")
        self.assertIn("Loans & Advances (Director)", e)
        _, e, v = entries("partner ne capital dala 5 lakh")
        self.assertEqual(v["voucher_type"], "Receipt")
        self.assertEqual(e["Capital A/c"], 500000)
        _, _, v = entries("sales return 18000 GST 18%")
        self.assertEqual(v["voucher_type"], "Credit Note")
        _, _, v = entries("purchase return 30000 plus GST")
        self.assertEqual(v["voucher_type"], "Debit Note")
        _, e, v = entries("service di 50000 plus 18% GST")
        self.assertEqual(v["voucher_type"], "Sales")
        self.assertEqual(e["Sales"], 50000)


if __name__ == "__main__":
    unittest.main()
