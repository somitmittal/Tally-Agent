"""OpenRouter provider tests (stubbed; no live key, no network).

Consent AND semantics, host allowlist, strict json_schema payload,
json_object fallback on HTTP 400 only, 429/redirect surfacing, served
model disclosure, engine status/setup, test-connection real call.
"""
import json
import os
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import llm_intent
from ai_native import copilot_answer, parse_nl_entry
from ecosystem_phase2 import phase2_queue

TODAY = date(2026, 12, 23)
ENTRY_SLOTS = {"intent": "entry", "voucher_type": "Payment", "party": None,
               "ledger": "Rent", "money_account": "HDFC", "amount": 45000,
               "currency": "INR", "date": None,
               "gst": {"rate": None, "mode": "none", "rcm": False},
               "tds": {"rate": None, "amount": None, "section": None,
                       "direction": "none"},
               "deductions": [], "ambiguity": []}


class _Stub(BaseHTTPRequestHandler):
    responder = staticmethod(lambda path, body, headers: (200, {}))

    def log_message(self, *a):
        pass

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        status, payload, extra = type(self).responder(self.path, body, self.headers)
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _handle
    do_POST = _handle


def _serve(responder):
    handler = type("H", (_Stub,), {"responder": staticmethod(responder)})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _chat(slots, model="nvidia/nemotron-3.5-super-vl:free"):
    return {"id": "gen-test", "model": model,
            "choices": [{"message": {"content": json.dumps(slots)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


class OpenRouterTests(unittest.TestCase):
    def setUp(self):
        self.q = phase2_queue()
        self.servers = []
        self.seen = []
        llm_intent.reset_cache()

    def tearDown(self):
        for srv in self.servers:
            srv.shutdown()
        llm_intent.reset_cache()

    def env(self, responder, **extra):
        srv, host = _serve(responder)
        self.servers.append(srv)
        env = {"OPENROUTER_API_KEY": "sk-or-test-not-real",
               "OPENROUTER_BASE_URL": host + "/api/v1",
               "TALLYBRIDGE_OPENROUTER_CONSENT": "yes",
               "TALLYBRIDGE_LLM_PROVIDER": "openrouter"}
        env.update(extra)
        return env

    def ok_responder(self, path, body, headers):
        self.seen.append((path, body, headers.get("Authorization")))
        return 200, _chat(ENTRY_SLOTS), {}

    def run_entry(self, env, consent=True):
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ("GEMINI_API_KEY",):
                os.environ.pop(k, None)
            # Stub host is loopback; product allowlist is tested separately.
            with mock.patch.object(llm_intent, "_openrouter_base_ok", lambda b: True):
                llm_intent.reset_cache()
                return parse_nl_entry("Paid rent 45000 from HDFC",
                                      today=TODAY, openrouter_consent=consent)

    def test_entry_via_openrouter_strict_schema(self):
        r = self.run_entry(self.env(self.ok_responder))
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["parser"]["provider"], "cloud")
        self.assertEqual(r["parser"]["model"], "")  # model ids never user-facing
        self.assertEqual(r["parser"]["schema_mode"], "json_schema")
        path, body, auth = self.seen[0]
        self.assertEqual(path, "/api/v1/chat/completions")
        self.assertEqual(auth, "Bearer sk-or-test-not-real")
        self.assertEqual(body["model"], "nvidia/nemotron-3.5-super-vl:free")
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertTrue(body["response_format"]["json_schema"]["strict"])
        schema = body["response_format"]["json_schema"]["schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(schema["properties"]))
        self.assertTrue(body["provider"]["require_parameters"])
        self.assertLessEqual(body["max_tokens"], 1024)
        self.assertEqual(body["reasoning"], {"effort": "none", "exclude": True})

    def test_consent_and_both_directions(self):
        # UI off -> nothing sent
        r = self.run_entry(self.env(self.ok_responder), consent=False)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("consent incomplete", r["parser"]["label"] + str(r["parser"]))
        self.assertEqual(self.seen, [])
        # Env off -> nothing sent even with UI tick
        env = self.env(self.ok_responder, TALLYBRIDGE_OPENROUTER_CONSENT="no")
        r = self.run_entry(env, consent=True)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertEqual(self.seen, [])

    def test_host_allowlist(self):
        self.assertTrue(llm_intent._openrouter_base_ok("https://openrouter.ai/api/v1"))
        for bad in ("https://evil.example/api/v1", "http://openrouter.ai/api/v1",
                    "https://openrouter.ai.evil.example/api/v1",
                    "https://user:pass@openrouter.ai/api/v1"):
            self.assertFalse(llm_intent._openrouter_base_ok(bad), bad)

    def test_json_object_fallback_only_on_400(self):
        calls = []

        def respond(path, body, headers):
            calls.append(body["response_format"]["type"])
            if body["response_format"]["type"] == "json_schema":
                return 400, {"error": {"message": "response_format not supported"}}, {}
            return 200, _chat(ENTRY_SLOTS), {}
        r = self.run_entry(self.env(respond))
        self.assertEqual(calls, ["json_schema", "json_object"])
        self.assertEqual(r["parser"]["provider"], "cloud")
        self.assertEqual(r["parser"]["schema_mode"], "json_object_fallback")
        self.assertIn("strict format unavailable", r["parser"]["label"])

    def test_429_surfaces_no_fallback_retry(self):
        calls = []

        def respond(path, body, headers):
            calls.append(1)
            return 429, {"error": {"message": "rate limited"}}, {"Retry-After": "30"}
        r = self.run_entry(self.env(respond))
        self.assertEqual(len(calls), 1)
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("429", str(r["parser"]))

    def test_redirect_refused_key_not_resent(self):
        def respond(path, body, headers):
            self.seen.append(headers.get("Authorization"))
            return 302, {}, {"Location": "https://evil.example/steal"}
        r = self.run_entry(self.env(respond))
        self.assertEqual(r["parser"]["provider"], "offline")
        self.assertIn("redirect refused", str(r["parser"]))
        self.assertEqual(len(self.seen), 1)  # never followed

    def test_engine_status_and_setup(self):
        env = {"OPENROUTER_API_KEY": "sk-or-test-not-real",
               "TALLYBRIDGE_LLM_PROVIDER": "openrouter",
               "TALLYBRIDGE_OPENROUTER_CONSENT": "yes"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("OPENROUTER_BASE_URL", None)
            llm_intent.reset_cache()
            st = llm_intent.engine_status(force=True)
        self.assertEqual(st["provider"], "cloud")
        self.assertIn("Cloud", st["pill"])
        self.assertIn("cloud AI provider", st["privacy"])
        self.assertTrue(st["cloud"]["consent_env"])
        self.assertTrue(st["setup"]["steps"])

    def test_test_connection_real_call_and_consent_gate(self):
        env = self.env(self.ok_responder)
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(llm_intent, "_openrouter_base_ok", lambda b: True):
                llm_intent.reset_cache()
                denied = llm_intent.test_connection(openrouter_consent=False)
                self.assertFalse(denied["success"])
                self.assertIn("nothing was sent", denied["message"])
                self.assertEqual(self.seen, [])
                ok = llm_intent.test_connection(openrouter_consent=True)
                self.assertTrue(ok["success"], ok)
                self.assertIn("real test call", ok["message"])
                self.assertEqual(len(self.seen), 1)

    def test_copilot_via_openrouter(self):
        slots = {"intent": "money_query", "clients_include": ["Sharma"],
                 "clients_exclude": [], "categories_include": [],
                 "categories_exclude": ["gst"], "amount_over": 500000,
                 "amount_over_inclusive": False, "amount_under": None,
                 "amount_under_inclusive": False, "critical_only": False,
                 "date_filter": {"kind": "none", "days": None, "date": None},
                 "unparsed": []}

        def respond(path, body, headers):
            self.seen.append(body)
            return 200, _chat(slots), {}
        with mock.patch.dict(os.environ, self.env(respond), clear=False):
            os.environ.pop("GEMINI_API_KEY", None)
            with mock.patch.object(llm_intent, "_openrouter_base_ok", lambda b: True):
                llm_intent.reset_cache()
                a = copilot_answer("Sharma ka 5 lakh se zyada, GST chhodkar",
                                   self.q, {}, today=TODAY, openrouter_consent=True)
        self.assertEqual(a["parser"]["provider"], "cloud", a)
        self.assertIn("9,20,000", a["answer"])


if __name__ == "__main__":
    unittest.main()
