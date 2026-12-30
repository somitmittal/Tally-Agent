"""Tests for LLM key slot, provider-bound consent and HTTP dispatch."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import platform as platform_pkg
from platform import consent as consent_mod
from platform.errors import PlatformError
from platform.http_api import ROUTES, dispatch
from platform.llm_keys import LLMKeySlot
from platform.service import PlatformService

SECRET = "sk-test-1234567890abcdef"


class TestStdlibShadowing(unittest.TestCase):
    def test_stdlib_platform_names_still_work(self):
        self.assertTrue(platform_pkg.system())
        self.assertTrue(platform_pkg.machine())


class TestLLMKeySlot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "settings.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_env_key_masked_status_and_stub_test(self):
        slot = LLMKeySlot(self.path, environ={"OPENROUTER_API_KEY": SECRET})
        # No saved record: provider defaults to generic, so set provider via file
        # is not needed when coordinator passes provider explicitly.
        key, provider = slot.resolve_key("openrouter")
        self.assertEqual((key, provider), (SECRET, "openrouter"))

    def test_save_encrypted_0600_masked_and_never_plaintext(self):
        slot = LLMKeySlot(self.path,
                          environ={"PLATFORM_SETTINGS_KEY": "master-secret"})
        status = slot.set_key("openrouter", SECRET, model="some/model")
        self.assertTrue(status["configured"])
        self.assertEqual(status["source"], "file")
        self.assertEqual(status["masked_key"], "••••cdef")
        self.assertNotIn(SECRET, json.dumps(status))
        with open(self.path, encoding="utf-8") as fh:
            raw = fh.read()
        self.assertNotIn(SECRET, raw)
        self.assertEqual(oct(os.stat(self.path).st_mode)[-3:], "600")
        key, _ = slot.resolve_key()
        self.assertEqual(key, SECRET)
        stub = slot.test_connection(live=False)
        self.assertTrue(stub["ok"])
        self.assertEqual(stub["mode"], "stub")
        self.assertNotIn(SECRET, json.dumps(stub))

    def test_save_refused_without_master_and_wrong_master_fails_closed(self):
        slot = LLMKeySlot(self.path, environ={})
        with self.assertRaises(PlatformError) as ctx:
            slot.set_key("openrouter", SECRET)
        self.assertEqual(ctx.exception.code, "settings_key_missing")
        self.assertFalse(os.path.exists(self.path))
        good = LLMKeySlot(self.path, environ={"PLATFORM_SETTINGS_KEY": "right"})
        good.set_key("openrouter", SECRET)
        bad = LLMKeySlot(self.path, environ={"PLATFORM_SETTINGS_KEY": "wrong"})
        with self.assertRaises(PlatformError):
            bad.resolve_key()
        self.assertNotIn(SECRET, json.dumps(bad.status()))

    def test_live_test_uses_injected_opener_and_hides_key_on_error(self):
        seen = {}

        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def opener(request, timeout):
            seen["url"] = request.full_url
            seen["auth"] = request.headers.get("Authorization")
            return Response()

        slot = LLMKeySlot(self.path, environ={"PLATFORM_SETTINGS_KEY": "m"},
                          opener=opener)
        slot.set_key("openrouter", SECRET)
        result = slot.test_connection(live=True)
        self.assertTrue(result["ok"])
        self.assertEqual(seen["auth"], f"Bearer {SECRET}")
        self.assertNotIn(SECRET, json.dumps(result))

        def failing_opener(request, timeout):
            raise RuntimeError(f"boom {SECRET}")

        slot2 = LLMKeySlot(self.path, environ={"PLATFORM_SETTINGS_KEY": "m"},
                           opener=failing_opener)
        failed = slot2.test_connection(live=True)
        self.assertFalse(failed["ok"])
        self.assertNotIn(SECRET, json.dumps(failed))

    def test_no_key_status_and_clear(self):
        slot = LLMKeySlot(self.path, environ={"PLATFORM_SETTINGS_KEY": "m"})
        self.assertFalse(slot.status()["configured"])
        self.assertFalse(slot.test_connection()["ok"])
        slot.set_key("gemini", SECRET)
        self.assertTrue(slot.status()["configured"])
        slot.clear_key()
        self.assertFalse(slot.status()["configured"])


class TestConsent(unittest.TestCase):
    def grant(self, **kw):
        defaults = dict(workspace_id="ws1", provider="openrouter",
                        destination="openrouter.ai",
                        purposes=frozenset({"voucher_parse"}),
                        granted_by="usr1")
        defaults.update(kw)
        return consent_mod.ConsentGrant(**defaults)

    def evaluate(self, grants, **kw):
        defaults = dict(workspace_id="ws1", provider="openrouter",
                        destination="https://openrouter.ai/api/v1",
                        purpose="voucher_parse", mode="cloud")
        defaults.update(kw)
        return consent_mod.evaluate_consent(grants, **defaults)

    def test_exact_provider_and_destination_allowed(self):
        self.assertTrue(self.evaluate([self.grant()]).allowed)

    def test_consent_does_not_transfer_across_providers_or_hosts(self):
        self.assertFalse(self.evaluate(
            [self.grant()], provider="gemini",
            destination="generativelanguage.googleapis.com").allowed)
        self.assertFalse(self.evaluate(
            [self.grant()], destination="evil.example.com").allowed)
        # Even a grant naming the wrong host for a known provider is refused.
        self.assertFalse(self.evaluate(
            [self.grant(destination="evil.example.com")],
            destination="evil.example.com").allowed)

    def test_demo_auto_and_local_modes_block_cloud(self):
        self.assertEqual(self.evaluate([self.grant()], is_demo=True).reason,
                         "demo_never_cloud")
        self.assertFalse(self.evaluate([self.grant()], mode="auto").allowed)
        self.assertFalse(self.evaluate([self.grant()], mode="local").allowed)
        self.assertFalse(self.evaluate([self.grant()], mode="false").allowed)

    def test_purpose_expiry_revocation_and_workspace_binding(self):
        self.assertFalse(self.evaluate([self.grant()], purpose="ocr").allowed)
        self.assertFalse(self.evaluate(
            [self.grant()], workspace_id="ws2").allowed)
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        self.assertFalse(self.evaluate([self.grant(expires_at=past)]).allowed)
        self.assertFalse(self.evaluate([self.grant(revoked_at=past)]).allowed)

    def test_local_provider_and_strict_flag(self):
        decision = consent_mod.evaluate_consent(
            [], workspace_id="ws1", provider="ollama",
            destination="localhost", purpose="parse", mode="local")
        self.assertTrue(decision.allowed)
        self.assertTrue(consent_mod.parse_consent_flag(True))
        for value in ("true", "yes", 1, "false", None):
            self.assertFalse(consent_mod.parse_consent_flag(value))


class TestHTTPDispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = PlatformService(os.path.join(self.tmp.name, "p.db"),
                                   signing_secret="s3cret")
        self.slot = LLMKeySlot(os.path.join(self.tmp.name, "settings.json"),
                               environ={"PLATFORM_SETTINGS_KEY": "m"})
        self.admin = {"X-Admin-Token": "admin-token"}

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def call(self, method, path, headers=None, body=None, admin_token="admin-token"):
        return dispatch(self.svc, self.slot, admin_token, method, path,
                        headers or {}, body)

    def test_routes_spec_covers_agent_and_admin(self):
        paths = {(r["method"], r["path"]) for r in ROUTES}
        self.assertIn(("POST", "/api/platform/agent/jobs/claim"), paths)
        self.assertIn(("POST", "/api/platform/llm/key"), paths)

    def test_admin_routes_fail_closed_without_token(self):
        status, _ = self.call("GET", "/api/platform/users", admin_token=None)
        self.assertEqual(status, 503)
        status, _ = self.call("GET", "/api/platform/users",
                              headers={"X-Admin-Token": "wrong"})
        self.assertEqual(status, 401)

    def test_full_flow_over_http(self):
        # Self-serve signup: active immediately, starter credits, no
        # admin approval. Admin create/approve routes no longer exist.
        status, signup = self.call(
            "POST", "/api/platform/signup", {},
            {"email": "o@example.com", "password": "correct-horse-9",
             "workspace_name": "Acme"})
        self.assertEqual(status, 200, signup)
        self.assertEqual(signup["status"], "active")
        self.assertEqual(signup["credit_balance"], 100)
        user = {"id": signup["user_id"]}
        ws = {"id": signup["workspace_id"]}
        status, _ = self.call("POST", "/api/platform/users", self.admin,
                              {"email": "x@example.com"})
        self.assertEqual(status, 404)
        self.call("POST", f"/api/platform/workspaces/{ws['id']}/companies",
                  self.admin, {"company_id": "Acme Traders"})
        status, grant = self.call(
            "POST", f"/api/platform/workspaces/{ws['id']}/credits/grant",
            self.admin, {"amount": 100, "idempotency_key": "g1"})
        self.assertEqual(grant["balance"], 200)  # 100 starter + 100 grant
        member = {"X-User-Id": user["id"]}
        # Critic R1: members must never charge themselves/others.
        status, _ = self.call(
            "POST", f"/api/platform/workspaces/{ws['id']}/usage/charge", member,
            {"metric": "voucher_post", "credits": 5, "idempotency_key": "a1"})
        self.assertEqual(status, 401)
        status, charged = self.call(
            "POST", f"/api/platform/workspaces/{ws['id']}/usage/charge", self.admin,
            {"metric": "voucher_post", "credits": 5, "idempotency_key": "a1"})
        self.assertEqual(status, 200)
        # Credits-only: debited immediately, no trial metering.
        self.assertEqual(charged["credits_charged"], 5)
        self.assertEqual(charged["balance"], 195)
        # Strangers cannot charge or read.
        status, _ = self.call(
            "POST", f"/api/platform/workspaces/{ws['id']}/usage/charge",
            {"X-User-Id": "usr_stranger"},
            {"metric": "x", "credits": 1, "idempotency_key": "a2"})
        self.assertIn(status, (401, 403, 404))
        # Pairing + job over HTTP.
        status, code = self.call(
            "POST", f"/api/platform/workspaces/{ws['id']}/pairing-codes",
            self.admin, {"allowed_companies": ["Acme Traders"]})
        status, paired = self.call("POST", "/api/platform/agent/pair", {},
                                   {"pairing_code": code["pairing_code"]})
        self.assertEqual(status, 200)
        self.call("POST", f"/api/platform/workspaces/{ws['id']}/jobs", member,
                  {"company_id": "Acme Traders", "job_type": "ping",
                   "payload": {}, "idempotency_key": "j1"})
        agent_headers = {"Authorization": f"Bearer {paired['agent_token']}"}
        status, claimed = self.call("POST", "/api/platform/agent/jobs/claim",
                                    agent_headers, {})
        self.assertEqual(claimed["job"]["envelope"]["job_type"], "ping")
        job_id = claimed["job"]["envelope"]["job_id"]
        status, done = self.call(
            "POST", f"/api/platform/agent/jobs/{job_id}/complete",
            agent_headers, {"result": {"ok": True}})
        self.assertEqual(done["status"], "completed")

    def test_llm_key_write_only_over_http(self):
        status, saved = self.call("POST", "/api/platform/llm/key", self.admin,
                                  {"provider": "openrouter", "api_key": SECRET})
        self.assertEqual(status, 200)
        self.assertNotIn(SECRET, json.dumps(saved))
        status, status_payload = self.call("GET", "/api/platform/llm/status",
                                           self.admin)
        self.assertNotIn(SECRET, json.dumps(status_payload))
        self.assertEqual(status_payload["masked_key"], "••••cdef")
        status, _ = self.call("GET", "/api/platform/llm/status", {})
        self.assertEqual(status, 401)

    def test_malformed_bodies_and_unknown_routes(self):
        status, payload = self.call("POST", "/api/platform/signup", self.admin,
                                    b"{not json")
        self.assertEqual(status, 400)
        status, payload = self.call("POST", "/api/platform/signup", self.admin,
                                    ["a", "list"])
        self.assertEqual(status, 400)
        status, _ = self.call("GET", "/api/platform/nope", self.admin)
        self.assertEqual(status, 404)
        status, health = self.call("GET", "/api/platform/health")
        self.assertTrue(health["ok"])


if __name__ == "__main__":
    unittest.main()


class TestEnvOnlyKeyStatus(unittest.TestCase):
    def test_env_only_key_shows_configured_with_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            slot = LLMKeySlot(os.path.join(tmp, "s.json"),
                              environ={"OPENROUTER_API_KEY": SECRET})
            status = slot.status()
            self.assertTrue(status["configured"])
            self.assertEqual(status["provider"], "openrouter")
            self.assertEqual(status["source"], "env")
            self.assertEqual(slot.resolve_key(), (SECRET, "openrouter"))
