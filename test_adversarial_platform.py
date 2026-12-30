#!/usr/bin/env python3
"""Adversarial probes (critic round 1 fix): auth bypass, forged
X-User-Id, credit bypass (unregistered/suspended/empty balance),
demo leak, consent string/provider bypass, pairing reuse/expiry,
double reactivate/charge, instant self-serve signup with starter
credits (no approval, no trial), fail-closed defaults, LLM key-slot
unification.

Mock/local only: temp DBs, no real Tally, no network egress, no spend.
Run: .venv/bin/python -m unittest test_adversarial_platform -v
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "web"))
_TMP = tempfile.mkdtemp(prefix="tb-adversarial-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["PLATFORM_DB_PATH"] = str(Path(_TMP) / "platform.db")
os.environ["PLATFORM_SETTINGS_PATH"] = str(Path(_TMP) / "settings.json")
os.environ["PLATFORM_ADMIN_TOKEN"] = "adv-admin-token"
os.environ["PLATFORM_JOB_SIGNING_SECRET"] = "adv-signing-secret"
os.environ["PLATFORM_SETTINGS_KEY"] = "adv-settings-key"
for _k in ("TALLYBRIDGE_LOCAL", "TALLYBRIDGE_LOCAL_MODE", "TALLYBRIDGE_HOSTED",
           "ALLOW_DEMO_AUTH", "TALLYBRIDGE_CLOUD_CONSENT",
           "TALLYBRIDGE_GEMINI_CONSENT", "TALLYBRIDGE_OPENROUTER_CONSENT",
           "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
    os.environ.pop(_k, None)

import server as srv  # noqa: E402
from platform.http_api import dispatch  # noqa: E402
from platform.service import PlatformService  # noqa: E402

ADMIN = {"X-Admin-Token": "adv-admin-token"}


def call(method, path, headers=None, body=None):
    service, slot = srv._platform()
    return dispatch(service, slot, "adv-admin-token", method, path,
                    headers or {}, body or {})


def make_user_ws(email, credits=0, company="Adv Books"):
    """Self-serve signup fixture: active immediately, 100 starter
    credits, company registered, optional extra admin grant."""
    code, signup = call("POST", "/api/platform/signup", {},
                        {"email": email, "password": "correct-horse-9",
                         "display_name": email,
                         "workspace_name": email + " firm"})
    assert code == 200, signup
    user = {"id": signup["user_id"], "email": email}
    ws = {"id": signup["workspace_id"]}
    call("POST", f"/api/platform/workspaces/{ws['id']}/companies", ADMIN,
         {"company_id": company})
    if credits:
        call("POST", f"/api/platform/workspaces/{ws['id']}/credits/grant",
             ADMIN, {"amount": credits, "idempotency_key": "seed-" + email})
    return user, ws


class AdversarialTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.owner, cls.ws = make_user_ws("owner@adv.in", credits=50)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.TallyApiHandler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def http(self, method, path, body=None, headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body or {}).encode() if method == "POST" else None,
            headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def cookie(self, user):
        return {"Cookie": f"{srv.SESSION_COOKIE_NAME}={srv._sign_session(user)}"}

    # 1. Auth bypass ------------------------------------------------------
    def test_admin_routes_fail_closed(self):
        for headers in ({}, {"X-Admin-Token": "wrong"},
                        {"X-Admin-Token": "adv-admin-tokenX"}):
            code, _ = call("GET", "/api/platform/users", headers)
            self.assertIn(code, (401, 403), headers)
        code, _ = self.http("POST", "/api/parse", {"filename": "x.csv"})
        self.assertEqual(code, 401)
        code, _ = self.http("GET", "/api/status",
                            headers={"Cookie": f"{srv.SESSION_COOKIE_NAME}=forged.token"})
        self.assertEqual(code, 401)

    # 2. Forged X-User-Id -------------------------------------------------
    def test_forged_x_user_id_ignored(self):
        path = f"/api/platform/workspaces/{self.ws['id']}/balance"
        code, _ = self.http("GET", path, headers={"X-User-Id": self.owner["id"]})
        self.assertIn(code, (401, 403))
        demo = {"sub": "demo-x", "email": "local@tallybridge.ai",
                "provider": "demo", "workspace_id": "demo-x1"}
        code, _ = self.http("GET", path, headers={
            **self.cookie(demo), "X-User-Id": self.owner["id"]})
        self.assertIn(code, (401, 403))

    # 3. Credit bypass: unregistered / suspended / empty balance ------
    def test_unregistered_hosted_user_blocked(self):
        stranger = {"sub": "g-stranger", "email": "stranger@nowhere.in",
                    "provider": "google", "name": "Stranger",
                    "workspace_id": "stranger-ws"}
        code, body = self.http("POST", "/api/ai/entry",
                               {"text": "paid 100 cash rent"},
                               headers=self.cookie(stranger))
        self.assertEqual(code, 403, body)
        self.assertIn("no workspace yet", json.dumps(body))

    def test_suspended_and_empty_balance_cannot_spend(self):
        user, ws = make_user_ws("susp@adv.in", credits=50)
        call("POST", f"/api/platform/workspaces/{ws['id']}/suspend", ADMIN,
             {"reason": "test"})
        # Members can never call usage/charge (critic R1 credit drain).
        code, _ = call("POST", f"/api/platform/workspaces/{ws['id']}/usage/charge",
                       {"X-User-Id": user["id"]},
                       {"metric": "parse", "credits": 1,
                        "idempotency_key": "susp-1"})
        self.assertEqual(code, 401)
        code, _ = call("POST", f"/api/platform/workspaces/{ws['id']}/usage/charge",
                       ADMIN,
                       {"metric": "parse", "credits": 1,
                        "idempotency_key": "susp-1"})
        self.assertEqual(code, 403)
        # Empty balance (workspace with no starter/grant) blocks paid
        # actions with 402 — credits are the only gate.
        service, _ = srv._platform()
        euser = service.create_user("empty@adv.in")
        ews = service.create_workspace("Empty", euser["id"])
        code, body = call(
            "POST", f"/api/platform/workspaces/{ews['id']}/usage/charge",
            ADMIN,
            {"metric": "parse", "credits": 1, "idempotency_key": "empty-1"})
        self.assertEqual(code, 402, body)
        self.assertEqual(body["error"]["code"], "insufficient_credits")

    # 4. Demo leak ---------------------------------------------------------
    def test_demo_off_by_default_and_contained(self):
        code, _ = self.http("POST", "/api/auth/demo", {})
        self.assertEqual(code, 403)  # hosted/default: env opt-in required
        demo = {"sub": "demo-y", "email": "local@tallybridge.ai",
                "provider": "demo", "workspace_id": "demo-y1"}
        code, _ = self.http("POST", "/api/company/select",
                            {"company": "Adv Books"}, headers=self.cookie(demo))
        self.assertEqual(code, 403)
        code, _ = self.http("POST", "/api/ai/engine-test",
                            {"cloud_consent": True}, headers=self.cookie(demo))
        self.assertEqual(code, 403)
        code, _ = call("POST", f"/api/platform/workspaces/{self.ws['id']}/consent",
                       {"X-User-Id": "demo-y"},
                       {"provider": "openrouter", "destination": "openrouter.ai",
                        "purposes": ["ai_entry"]})
        self.assertIn(code, (403, 404))

    # 5. Consent string / provider bypass ----------------------------------
    def test_consent_provider_bound_and_revocable(self):
        uid = {"X-User-Id": self.owner["id"]}
        # Grant for Gemini must not authorise OpenRouter or a fake host.
        code, grant = call("POST", f"/api/platform/workspaces/{self.ws['id']}/consent",
                           ADMIN, {"provider": "gemini",
                                   "destination": "generativelanguage.googleapis.com",
                                   "purposes": ["ai_entry"]})
        self.assertEqual(code, 200, grant)
        for provider, dest in (("openrouter", "openrouter.ai"),
                               ("gemini", "evil.example.com"),
                               ("gemini", "generativelanguage.googleapis.com.evil.com")):
            code, decision = call(
                "POST", f"/api/platform/workspaces/{self.ws['id']}/consent/evaluate",
                uid, {"provider": provider, "destination": dest,
                      "purpose": "ai_entry", "mode": "cloud"})
            self.assertFalse(decision["allowed"], (provider, dest, decision))
        code, decision = call(
            "POST", f"/api/platform/workspaces/{self.ws['id']}/consent/evaluate",
            uid, {"provider": "gemini",
                  "destination": "generativelanguage.googleapis.com",
                  "purpose": "ai_entry", "mode": "cloud"})
        self.assertTrue(decision["allowed"], decision)
        # Demo / auto / string modes never allow cloud.
        for extra in ({"is_demo": True}, {"mode": "auto"}, {"mode": "false"}):
            body = {"provider": "gemini",
                    "destination": "generativelanguage.googleapis.com",
                    "purpose": "ai_entry", "mode": "cloud", **extra}
            _, decision = call(
                "POST", f"/api/platform/workspaces/{self.ws['id']}/consent/evaluate",
                uid, body)
            self.assertFalse(decision["allowed"], extra)
        # Revoke (admin) blocks immediately; second revoke is idempotent.
        code, out = call(
            "POST",
            f"/api/platform/workspaces/{self.ws['id']}/consent/{grant['id']}/revoke",
            ADMIN)
        self.assertEqual((code, out["revoked"]), (200, True))
        code, out = call(
            "POST",
            f"/api/platform/workspaces/{self.ws['id']}/consent/{grant['id']}/revoke",
            ADMIN)
        self.assertTrue(out["already_revoked"])
        _, decision = call(
            "POST", f"/api/platform/workspaces/{self.ws['id']}/consent/evaluate",
            uid, {"provider": "gemini",
                  "destination": "generativelanguage.googleapis.com",
                  "purpose": "ai_entry", "mode": "cloud"})
        self.assertFalse(decision["allowed"])

    def test_consent_string_false_never_counts(self):
        self.assertFalse(srv._consent_true("false"))
        self.assertFalse(srv._consent_true("no"))
        self.assertFalse(srv._consent_true(0))
        from platform.consent import parse_consent_flag
        for v in ("true", "yes", 1, "false", None):
            self.assertFalse(parse_consent_flag(v), v)
        self.assertTrue(parse_consent_flag(True))
        with mock.patch.dict(os.environ, {"TALLYBRIDGE_GEMINI_CONSENT": "1",
                                          "TALLYBRIDGE_OPENROUTER_CONSENT": "1"}):
            user = {"email": "owner@adv.in", "provider": "google"}
            g, o = srv._ai_consent_flags(user, {"cloud_consent": "false"},
                                         "ai_entry")
            self.assertFalse(g or o)

    # 6. Pairing reuse / expiry --------------------------------------------
    def test_pairing_reuse_and_wrong_company(self):
        code, minted = call(
            "POST", f"/api/platform/workspaces/{self.ws['id']}/pairing-codes",
            ADMIN, {"allowed_companies": ["Adv Books"]})
        self.assertEqual(code, 200, minted)
        code, agent = call("POST", "/api/platform/agent/pair", {},
                           {"pairing_code": minted["pairing_code"],
                            "agent_name": "Adv PC"})
        self.assertEqual(code, 200, agent)
        code, _ = call("POST", "/api/platform/agent/pair", {},
                       {"pairing_code": minted["pairing_code"],
                        "agent_name": "Replay PC"})
        self.assertEqual(code, 409)  # one-time: reuse refused
        code, _ = call(
            "POST", f"/api/platform/workspaces/{self.ws['id']}/pairing-codes",
            ADMIN, {"allowed_companies": ["Victim Co"]})
        self.assertEqual(code, 403)

    def test_pairing_expiry(self):
        now = [datetime(2026, 12, 30, tzinfo=timezone.utc)]
        svc = PlatformService(str(Path(_TMP) / "expiry.db"),
                              signing_secret="x", now_fn=lambda: now[0])
        user = svc.create_user("exp@adv.in")
        ws = svc.create_workspace("Exp", user["id"])
        svc.register_company(ws["id"], "Exp Books")
        minted = svc.create_pairing_code(ws["id"], ["Exp Books"], ttl_minutes=1)
        now[0] += timedelta(minutes=2)
        with self.assertRaises(Exception) as ctx:
            svc.pair_agent(minted["pairing_code"], "Late PC")
        self.assertEqual(getattr(ctx.exception, "status", None), 410)
        svc.close()

    # 7. Double reactivate / double charge -------------------------------
    def test_double_reactivate_and_idempotent_money(self):
        user, ws = make_user_ws("dbl@adv.in")
        # Approval routes are gone; reactivate is idempotent.
        code, _ = call("POST", f"/api/platform/workspaces/{ws['id']}/approve",
                       ADMIN)
        self.assertEqual(code, 404)
        for _ in range(2):
            code, out = call(
                "POST", f"/api/platform/workspaces/{ws['id']}/reactivate",
                ADMIN)
            self.assertEqual((code, out["status"]), (200, "active"))
            self.assertNotIn("trial_ends_at", out)
        for _ in range(2):
            code, grant = call(
                "POST", f"/api/platform/workspaces/{ws['id']}/credits/grant",
                ADMIN, {"amount": 30, "idempotency_key": "dbl-grant"})
            self.assertEqual(code, 200)
        # 100 starter + 30 granted once, not twice.
        self.assertEqual(grant["balance"], 130)
        self.assertTrue(grant["replayed"])
        for _ in range(2):
            code, charge = call(
                "POST", f"/api/platform/workspaces/{ws['id']}/usage/charge",
                ADMIN,
                {"metric": "parse", "credits": 5, "idempotency_key": "dbl-charge"})
            self.assertEqual(code, 200, charge)
        self.assertEqual(charge["balance"], 125)
        self.assertTrue(charge["replayed"])

    # 8. Self-serve signup ---------------------------------------------------
    def test_signup_active_immediately_with_starter_credits(self):
        code, out = call("POST", "/api/platform/signup", {},
                         {"email": "new@adv.in", "password": "correct-horse-9",
                          "display_name": "New CA", "workspace_name": "New Firm"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["status"], "active")
        self.assertEqual(out["starter_credits"], 100)
        self.assertEqual(out["credit_balance"], 100)
        self.assertNotIn("trial_ends_at", out)
        self.assertNotIn("correct-horse-9", json.dumps(out))
        # Honest mail: dev sink, no fake "email sent".
        self.assertEqual(out["verification"]["delivery"], "dev_sink")
        self.assertFalse(out["verification"]["email_sent"])
        service, _ = srv._platform()
        with service.db.read() as conn:
            row = conn.execute(
                "SELECT password_hash FROM user_credentials c JOIN users u"
                " ON u.id=c.user_id WHERE u.email='new@adv.in'").fetchone()
        self.assertTrue(row["password_hash"].startswith("pbkdf2_sha256$"))
        self.assertNotIn("correct-horse-9", row["password_hash"])
        # Sign-in works immediately — no admin approval anywhere.
        self.assertEqual(
            service.verify_user_password("new@adv.in", "correct-horse-9")["id"],
            out["user_id"])
        # Duplicate + weak password refused.
        code, _ = call("POST", "/api/platform/signup", {},
                       {"email": "new@adv.in", "password": "correct-horse-9"})
        self.assertEqual(code, 409)
        code, _ = call("POST", "/api/platform/signup", {},
                       {"email": "weak@adv.in", "password": "short"})
        self.assertEqual(code, 400)

    def test_signup_rate_limited(self):
        codes = [call("POST", "/api/platform/signup", {},
                      {"email": "spam@adv.in", "password": "short"})[0]
                 for _ in range(6)]
        self.assertEqual(codes[-1], 429, codes)

    # 9. Fail-closed defaults -------------------------------------------------
    def test_fail_closed_defaults(self):
        class H:
            headers = {}
            server = type("S", (), {"server_address": ("127.0.0.1", 8080)})()
            client_address = ("127.0.0.1", 1234)
        self.assertFalse(srv._is_local_mode(H()))  # loopback is not local
        self.assertFalse(srv._demo_auth_allowed(H()))
        code, me = self.http("GET", "/api/auth/me")
        self.assertFalse(me["demo_available"])
        self.assertTrue(me["signup_available"])
        self.assertTrue(me["email_login_available"])
        self.assertEqual(me["starter_credits"], 100)
        self.assertFalse(me["payments_live"])

    # 10. LLM key slot unification ----------------------------------------------
    def test_llm_slot_feeds_ai_entry_path(self):
        import llm_intent
        _, slot = srv._platform()
        try:
            slot.set_key("openrouter", "sk-test-slot-key-1234", "test/model-x")
            srv._register_llm_slot_resolver(slot)
            self.assertEqual(llm_intent._provider_key("openrouter"),
                             "sk-test-slot-key-1234")
            self.assertEqual(llm_intent._provider_key("gemini"), "")
            cfg = llm_intent.config()
            self.assertTrue(cfg["openrouter_key_set"])
            self.assertEqual(cfg["openrouter_model"], "test/model-x")
            with mock.patch.dict(os.environ,
                                 {"OPENROUTER_API_KEY": "sk-env-wins-9999"}):
                self.assertEqual(llm_intent._provider_key("openrouter"),
                                 "sk-env-wins-9999")
        finally:
            slot.clear_key()
            llm_intent.set_key_resolver(None)

    # 11. Static surfaces ---------------------------------------------------------
    def test_static_surfaces(self):
        admin = (ROOT / "web/static/admin.html").read_text()
        self.assertNotIn("=prompt(", admin)
        for needle in ("modalBackdrop", "data-label", "consentGrantBtn",
                       "pairing wizard", "Grant credits", "type=\"password\""):
            self.assertIn(needle, admin)
        index = (ROOT / "web/static/index.html").read_text()
        for needle in ("frontSignInLink", "signupForm",
                       "signinForm", "100 free starter credits",
                       "Why TallyBridge", "demo-storyboard.gif"):
            self.assertIn(needle, index)
        # Pricing info removed from the front page (internal credits stay).
        for needle in ("Pricing — credits only", "TaxOne", "frontPricingLink",
                       "24,000 credits upfront for the year"):
            self.assertNotIn(needle, index)
        for name in ("bridge_connector.spec", "install.ps1", "uninstall.ps1",
                     "tray_service_notes.md", "auto_update_stub.py", "README.md"):
            self.assertTrue((ROOT / "connector_agent/installer" / name).is_file(),
                            name)
        self.assertNotIn("trial", admin.lower().replace(
            "no approval step and no trial", ""))


if __name__ == "__main__":
    unittest.main()
