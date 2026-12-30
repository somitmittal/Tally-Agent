#!/usr/bin/env python3
"""Integration: platform dispatch, mobile API, enforcement, consent,
connector Tally executor. Mock/local only — no real Tally, no spend."""
import base64
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "web"))
_TMP = tempfile.mkdtemp(prefix="tb-integration-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["PLATFORM_DB_PATH"] = str(Path(_TMP) / "platform.db")
os.environ["PLATFORM_SETTINGS_PATH"] = str(Path(_TMP) / "settings.json")
os.environ["PLATFORM_ADMIN_TOKEN"] = "test-admin-token"
os.environ["PLATFORM_JOB_SIGNING_SECRET"] = "test-signing-secret"
os.environ["PLATFORM_SETTINGS_KEY"] = "test-settings-key"
os.environ["ALLOW_DEMO_AUTH"] = "1"
for _k in ("TALLYBRIDGE_CLOUD_CONSENT", "TALLYBRIDGE_GEMINI_CONSENT",
           "TALLYBRIDGE_OPENROUTER_CONSENT", "TALLYBRIDGE_OPENAI_CONSENT",
           "LLM_BASE_URL", "OPENROUTER_BASE_URL", "TALLYBRIDGE_HOSTED",
           "TALLYBRIDGE_LOCAL", "TALLYBRIDGE_LOCAL_MODE"):
    os.environ.pop(_k, None)

import server as srv  # noqa: E402
from connector_agent.agent import JobExecutionError, UnsupportedJobError  # noqa: E402
from connector_agent.tally_executor import make_tally_executor  # noqa: E402

ADMIN = {"X-Admin-Token": "test-admin-token"}
CSV_BYTES = (b"Txn Date,Value Date,Description,Ref No./Cheque No.,Debit,Credit,Balance\n"
             b"01/04/2026,01/04/2026,UPI/CR/123456/PAYTM/Sharma Traders,UPI-12345,,15000.00,40000.00\n")
CSV_B64 = base64.b64encode(CSV_BYTES).decode()
WEB_USER = {"sub": "g1", "email": "owner@firm.in", "provider": "google",
            "name": "Owner", "workspace_id": "firm-web"}


class IntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.TallyApiHandler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.seed()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    @classmethod
    def seed(cls):
        def call(method, path, body=None, headers=None):
            req = urllib.request.Request(
                f"http://127.0.0.1:{cls.port}{path}", method=method,
                data=json.dumps(body or {}).encode() if method == "POST" else None,
                headers={"Content-Type": "application/json", **(headers or {})})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        # Self-serve signup: active immediately with starter credits.
        signup = call("POST", "/api/platform/signup",
                      {"email": "owner@firm.in", "display_name": "Owner",
                       "password": "correct-horse-1",
                       "workspace_name": "Firm"})
        cls.user_id = signup["user_id"]
        cls.ws_id = signup["workspace_id"]
        call("POST", f"/api/platform/workspaces/{cls.ws_id}/companies",
             {"company_id": "Firm Books", "display_name": "Firm Books"}, ADMIN)
        call("POST", f"/api/platform/workspaces/{cls.ws_id}/credits/grant",
             {"amount": 50, "idempotency_key": "seed-1"}, ADMIN)

    def call(self, method, path, body=None, headers=None, raw=None,
             content_type="application/json"):
        data = raw if raw is not None else (
            json.dumps(body or {}).encode() if method == "POST" else None)
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method, data=data,
            headers={"Content-Type": content_type, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                payload = r.read()
                return r.status, dict(r.headers), json.loads(payload or b"{}")
        except urllib.error.HTTPError as e:
            payload = e.read()
            try:
                return e.code, dict(e.headers), json.loads(payload or b"{}")
            except Exception:
                return e.code, dict(e.headers), {"raw": payload.decode("utf-8", "ignore")}

    def cookie(self, user=WEB_USER):
        return {"Cookie": f"{srv.SESSION_COOKIE_NAME}={srv._sign_session(user)}"}

    def mobile_login(self):
        code, _, body = self.call(
            "POST", "/api/mobile/v1/auth/login",
            {"email": "owner@firm.in", "password": "correct-horse-1"})
        self.assertEqual(code, 200, body)
        return body

    # -- platform dispatch / admin --------------------------------------
    def test_health_admin_and_security_headers(self):
        code, headers, body = self.call("GET", "/api/health")
        self.assertEqual(code, 200); self.assertTrue(body["ok"])
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("frame-ancestors 'none'",
                      headers.get("Content-Security-Policy", ""))
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/admin")
        with urllib.request.urlopen(req, timeout=10) as r:
            html = r.read().decode()
        self.assertIn("Admin Console", html)
        self.assertIn("Pairing code", html)

    def test_admin_fail_closed_and_client_user_id_stripped(self):
        code, _, _ = self.call("GET", "/api/platform/users")
        self.assertEqual(code, 401)
        code, _, _ = self.call("GET", "/api/platform/users",
                               headers={"X-Admin-Token": "wrong"})
        self.assertEqual(code, 401)
        # Forged X-User-Id without a session must not authenticate.
        code, _, _ = self.call(
            "GET", f"/api/platform/workspaces/{self.ws_id}/balance",
            headers={"X-User-Id": self.user_id})
        self.assertEqual(code, 401)
        # Session cookie resolves to the platform user; forged header ignored.
        code, _, body = self.call(
            "GET", f"/api/platform/workspaces/{self.ws_id}/balance",
            headers={**self.cookie(), "X-User-Id": "usr_forged"})
        self.assertEqual(code, 200, body)
        self.assertGreaterEqual(body["balance"], 0)

    def test_connectors_registry_admin(self):
        code, _, body = self.call("GET", "/api/platform/connectors",
                                  headers=ADMIN)
        self.assertEqual(code, 200)
        names = {c["name"]: c["status"] for c in body["connectors"]}
        self.assertEqual(names["odoo"], "live_capable")
        self.assertEqual(names["busy"], "file_import")

    # -- mobile ----------------------------------------------------------
    def test_mobile_flow_upload_approve_pair(self):
        code, _, body = self.call(
            "POST", "/api/mobile/v1/auth/login",
            {"email": "owner@firm.in", "password": "wrong-password"})
        self.assertEqual(code, 401)
        login = self.mobile_login()
        auth = {"Authorization": f"Bearer {login['accessToken']}",
                "X-Workspace-Id": self.ws_id}
        self.assertEqual(login["workspaces"][0]["company"], "Firm Books")

        code, _, me = self.call("GET", "/api/mobile/v1/me", headers=auth)
        self.assertEqual(code, 200); self.assertEqual(me["workspaceId"], self.ws_id)

        code, _, credits = self.call("GET", "/api/mobile/v1/billing/credits",
                                     headers=auth)
        self.assertEqual(code, 200)
        self.assertEqual(credits["plan"], "credits")
        self.assertFalse(credits["paymentsLive"])
        self.assertNotIn("trialDaysLeft", credits)

        boundary = "----tbtest"
        raw = (f"--{boundary}\r\nContent-Disposition: form-data; "
               f'name="file"; filename="stmt.csv"\r\n'
               "Content-Type: text/csv\r\n\r\n").encode() + CSV_BYTES + \
            f"\r\n--{boundary}--\r\n".encode()
        code, _, voucher = self.call(
            "POST", "/api/mobile/v1/uploads", headers=auth, raw=raw,
            content_type=f"multipart/form-data; boundary={boundary}")
        self.assertEqual(code, 200, voucher)
        self.assertIn(voucher["status"], ("pending", "processing"))
        self.assertTrue(voucher["entries"], voucher)
        debit = sum(e["debit"] for e in voucher["entries"])
        credit = sum(e["credit"] for e in voucher["entries"])
        self.assertAlmostEqual(debit, credit, places=2)

        code, _, approved = self.call(
            "POST", f"/api/mobile/v1/vouchers/{voucher['id']}/approve",
            {}, headers=auth)
        self.assertEqual(code, 200, approved)
        self.assertEqual(approved["status"], "processing")
        self.assertTrue(approved["tallyRef"])
        # Idempotent double-tap: same job, no second enqueue.
        code, _, again = self.call(
            "POST", f"/api/mobile/v1/vouchers/{voucher['id']}/approve",
            {}, headers=auth)
        self.assertEqual(again["tallyRef"], approved["tallyRef"])
        service, _ = srv._platform()
        jobs = service.list_jobs(self.ws_id)
        self.assertEqual(len([j for j in jobs
                              if j["idempotency_key"].endswith(voucher["id"])]), 1)
        self.assertEqual(jobs[0]["job_type"], "tally.post_voucher")

        code, _, connectors = self.call("GET", "/api/mobile/v1/connectors",
                                        headers=auth)
        self.assertEqual(code, 200)
        self.assertTrue(any(c["id"] == "odoo" for c in connectors["connectors"]))

        # Member minting + pair status check.
        code, _, minted = self.call(
            "POST", "/api/mobile/v1/connectors/pairing-codes", {}, headers=auth)
        self.assertEqual(code, 200, minted)
        self.assertTrue(minted["pairingCode"])
        code, _, paired = self.call(
            "POST", "/api/mobile/v1/connectors/pair",
            {"code": minted["pairingCode"]}, headers=auth)
        self.assertEqual(code, 200, paired)
        self.assertEqual(paired["status"], "pairing")

        # Refresh rotation + logout revocation.
        code, _, refreshed = self.call(
            "POST", "/api/mobile/v1/auth/refresh",
            {"refreshToken": login["refreshToken"]})
        self.assertEqual(code, 200, refreshed)
        code, _, _ = self.call(
            "POST", "/api/mobile/v1/auth/refresh",
            {"refreshToken": login["refreshToken"]})
        self.assertEqual(code, 401)  # rotated token is single-use
        new_auth = {"Authorization": f"Bearer {refreshed['accessToken']}",
                    "X-Workspace-Id": self.ws_id}
        code, _, _ = self.call("POST", "/api/mobile/v1/auth/logout", {},
                               headers=new_auth)
        self.assertEqual(code, 200)
        code, _, _ = self.call("GET", "/api/mobile/v1/me", headers=new_auth)
        self.assertEqual(code, 401)

    def test_mobile_session_token_exchange(self):
        code, _, body = self.call(
            "POST", "/api/mobile/v1/auth/session-token", {},
            headers=self.cookie())
        self.assertEqual(code, 200, body)
        self.assertTrue(body["accessToken"])
        code, _, _ = self.call("POST", "/api/mobile/v1/auth/session-token", {})
        self.assertEqual(code, 401)

    # -- enforcement + consent -------------------------------------------
    def test_registered_hosted_parse_included_and_suspension_blocks(self):
        service, _ = srv._platform()
        before = service.credit_balance(self.ws_id)
        # X-Forwarded-For defeats local mode: this is a hosted request.
        headers = {**self.cookie(), "X-Forwarded-For": "203.0.113.9"}
        unique_csv = base64.b64encode(CSV_BYTES.replace(b"15000", b"16000")).decode()
        code, _, body = self.call(
            "POST", "/api/parse",
            {"filename": "s.csv", "file_data": unique_csv,
             "ocr_engine": "local"}, headers=headers)
        self.assertEqual(code, 200, body)
        # R2 economics: parsing is included, no credit charged.
        self.assertEqual(body.get("credits_charged"), 0)
        self.assertEqual(service.credit_balance(self.ws_id), before)
        service.suspend_workspace(self.ws_id, reason="test")
        try:
            code, _, body = self.call(
                "POST", "/api/parse",
                {"filename": "s2.csv",
                 "file_data": base64.b64encode(
                     b"Date,Description,Debit,Credit\n02/04/2026,Rent,500,\n"
                 ).decode(), "ocr_engine": "local"}, headers=headers)
            self.assertEqual(code, 403, body)
        finally:
            service.reactivate_workspace(self.ws_id)

    def test_cloud_consent_provider_bound(self):
        headers = {**self.cookie(), "X-Forwarded-For": "203.0.113.9"}
        body = {"filename": "s.csv", "file_data": CSV_B64,
                "ocr_engine": "cloud", "cloud_consent": True}
        # Gemini consent must not enable document cloud (OpenAI host).
        with mock.patch.dict(os.environ, {"TALLYBRIDGE_GEMINI_CONSENT": "yes"}):
            code, _, resp = self.call("POST", "/api/parse", body,
                                      headers=headers)
            self.assertEqual(code, 403, resp)
        # Right provider env + tick, but no workspace consent grant yet.
        with mock.patch.dict(os.environ, {"TALLYBRIDGE_OPENAI_CONSENT": "yes"}):
            code, _, resp = self.call("POST", "/api/parse", body,
                                      headers=headers)
            self.assertEqual(code, 403, resp)
            self.assertIn("consent", resp["error"].lower())
            # Grant for the actual provider/host/purpose unlocks it.
            service, _ = srv._platform()
            service.grant_consent(self.ws_id, "openai", "api.openai.com",
                                  ["document_parse"], granted_by=self.user_id)
            engines = []

            class FakeParser:
                last_processing = "Cloud"
                def parse_file(self, path, **kw):
                    engines.append(kw.get("ocr_engine"))
                    return [{"voucher_type": "Payment", "date": "20260401",
                             "party_ledger": "Tea Stall", "narration": "tea",
                             "reference": "R1",
                             "entries": [{"ledger": "Tea Stall", "amount": -100},
                                         {"ledger": "Cash", "amount": 100}]}]
                @staticmethod
                def resolve_file_account(v, m): return None
                @staticmethod
                def match_ledgers(v, m): return v
            with mock.patch.object(srv, "UniversalAIParser", FakeParser):
                code, _, resp = self.call("POST", "/api/parse", body,
                                          headers=headers)
            self.assertEqual(code, 200, resp)
            self.assertEqual(engines[-1], "cloud")


class FakeTallyClient:
    def __init__(self, company=None):
        self.company = company
        self.posted = []
        self.created = []
    def is_connected(self, timeout=2): return True
    def list_open_companies(self):
        return [{"name": "Firm Books", "books_from": "20260401",
                 "ending_at": "", "year": "2026"}]
    def fetch_master_ledgers(self): return ["Cash", "Tea Stall"]
    def create_ledger(self, name, parent_group="Sundry Creditors"):
        self.created.append(name)
        return {"status": "SUCCESS", "message": "created", "created": True}
    def post_voucher(self, payload, is_optional=True):
        self.posted.append((payload, is_optional))
        return {"status": "SUCCESS", "message": "Voucher created."}


class TallyExecutorTest(unittest.TestCase):
    def setUp(self):
        self.clients = []
        def factory(company=None):
            client = FakeTallyClient(company)
            self.clients.append(client)
            return client
        self.execute = make_tally_executor(client_factory=factory)

    def envelope(self, job_type, payload=None, company="Firm Books"):
        return {"job_id": "job_1", "workspace_id": "ws_1",
                "company_id": company, "job_type": job_type,
                "payload": payload or {}, "idempotency_key": "key-1"}

    def test_ping_companies_masters(self):
        self.assertTrue(self.execute(self.envelope("tally.ping"))["ok"])
        self.assertEqual(
            self.execute(self.envelope("tally.companies"))["companies"][0]["name"],
            "Firm Books")
        masters = self.execute(self.envelope("tally.masters"))
        self.assertEqual(masters["count"], 2)
        self.assertEqual(self.clients[-1].company, "Firm Books")

    def test_post_voucher_mobile_entries_optional_by_default(self):
        result = self.execute(self.envelope("tally.post_voucher", {
            "voucher": {"date": "2026-04-01", "type": "Payment",
                        "party": "Tea Stall", "narration": "tea",
                        "entries": [{"ledger": "Tea Stall", "debit": 100, "credit": 0},
                                    {"ledger": "Cash", "debit": 0, "credit": 100}]}}))
        self.assertTrue(result["ok"]); self.assertTrue(result["is_optional"])
        payload, optional = self.clients[-1].posted[0]
        self.assertTrue(optional)
        self.assertEqual(payload["reference"], "key-1")
        self.assertEqual(payload["date"], "20260401")

    def test_post_refusals(self):
        with self.assertRaises(JobExecutionError):  # unbalanced
            self.execute(self.envelope("tally.post_voucher", {
                "voucher": {"date": "20260401", "entries": [
                    {"ledger": "A", "amount": -100},
                    {"ledger": "B", "amount": 50}]}}))
        with self.assertRaises(JobExecutionError):  # wrong company
            self.execute(self.envelope("tally.masters",
                                       {"company": "Other Books"}))
        with self.assertRaises(UnsupportedJobError):
            self.execute(self.envelope("shell.run", {"cmd": "rm -rf /"}))
        self.assertFalse(any(c.posted for c in self.clients))


if __name__ == "__main__":
    unittest.main()
