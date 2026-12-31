#!/usr/bin/env python3
"""Automatic default workspace, extra workspaces, per-workspace clients.

Covers: signup/login auto-provision (incl. existing user with no
workspace and a Google-style session with no workspace_id), starter
credits once per mailbox (extra workspaces start at 0), workspace
switching, client create/list/switch isolation between workspaces,
demo restricted to the demo workspace, typed-entry staging fixes and
the connectors-hub markup contract.
Run: .venv/bin/python -m unittest test_default_workspace_clients -v
"""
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

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
_TMP = tempfile.mkdtemp(prefix="tb-defws-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["PLATFORM_DB_PATH"] = str(Path(_TMP) / "platform.db")
os.environ["PLATFORM_SETTINGS_PATH"] = str(Path(_TMP) / "settings.json")
os.environ.setdefault("PLATFORM_ADMIN_TOKEN", "defws-admin")
os.environ.setdefault("PLATFORM_JOB_SIGNING_SECRET", "defws-secret")
for _k in ("PLATFORM_MAIL_MODE", "SMTP_HOST", "PLATFORM_DEV_MAIL_PREVIEW",
           "TALLYBRIDGE_LOCAL", "TALLYBRIDGE_HOSTED"):
    os.environ.pop(_k, None)
os.environ["ALLOW_DEMO_AUTH"] = "1"

import server as srv  # noqa: E402
from platform.errors import PlatformError  # noqa: E402
from platform.service import PlatformService  # noqa: E402


class TestServiceWorkspacesClients(unittest.TestCase):
    def setUp(self):
        self.svc = PlatformService(":memory:")

    def tearDown(self):
        self.svc.close()

    def test_extra_workspace_gets_no_starter_credits(self):
        r = self.svc.signup("owner@firm.in", "correct-horse-9", "Owner")
        self.assertEqual(r["credit_balance"], 100)
        extra = self.svc.create_additional_workspace(r["user_id"],
                                                     "Second Firm")
        self.assertEqual(extra["credit_balance"], 0)
        # Default workspace balance untouched; total still 100.
        self.assertEqual(self.svc.credit_balance(r["workspace_id"]), 100)
        again = self.svc.create_additional_workspace(r["user_id"], "Third")
        self.assertEqual(again["credit_balance"], 0)
        self.assertEqual(len(self.svc.user_workspaces(r["user_id"])), 3)

    def test_clients_scoped_per_workspace(self):
        r = self.svc.signup("ca@firm.in", "correct-horse-9", "CA")
        ws1 = r["workspace_id"]
        ws2 = self.svc.create_additional_workspace(
            r["user_id"], "Branch")["id"]
        c1 = self.svc.create_client(ws1, r["user_id"], "Acme Traders")
        self.assertTrue(c1["created"])
        dupe = self.svc.create_client(ws1, r["user_id"], "acme traders")
        self.assertFalse(dupe["created"])
        self.assertEqual(dupe["id"], c1["id"])
        self.svc.create_client(ws2, r["user_id"], "Beta Retail")
        self.assertEqual(
            [c["name"] for c in self.svc.list_clients(ws1, r["user_id"])],
            ["Acme Traders"])
        self.assertEqual(
            [c["name"] for c in self.svc.list_clients(ws2, r["user_id"])],
            ["Beta Retail"])
        # Non-member cannot list or create.
        other = self.svc.signup("other@firm.in", "correct-horse-9", "O")
        with self.assertRaises(PlatformError):
            self.svc.list_clients(ws1, other["user_id"])
        with self.assertRaises(PlatformError):
            self.svc.create_client(ws1, other["user_id"], "Intruder")


class TestHttpDefaultWorkspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                        srv.TallyApiHandler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever,
                         daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def jhttp(self, method, path, body=None, headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body or {}).encode()
            if method == "POST" else None,
            headers={"Content-Type": "application/json",
                     **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, dict(r.headers), json.loads(
                    r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), json.loads(e.read() or b"{}")

    @staticmethod
    def cookie(headers):
        return {"Cookie": headers["Set-Cookie"].split(";")[0]}

    def test_signup_login_second_workspace_clients_isolation(self):
        email = "auto@firm.in"
        # Signup without a workspace name: default workspace automatic.
        code, _, out = self.jhttp("POST", "/api/platform/signup", {
            "email": email, "password": "correct-horse-9",
            "display_name": "Auto"})
        self.assertEqual(code, 200, out)
        self.assertTrue(out["workspace_id"])
        self.assertEqual(out["credit_balance"], 100)
        code, headers, body = self.jhttp(
            "POST", "/api/auth/email/login",
            {"email": email, "password": "correct-horse-9"})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["user"]["workspace_id"],
                         out["workspace_id"])
        auth = self.cookie(headers)
        code, _, me = self.jhttp("GET", "/api/auth/me", headers=auth)
        self.assertTrue(me["account"]["registered"])
        self.assertEqual(len(me["account"]["workspaces"]), 1)
        # Client in workspace 1.
        code, _, created = self.jhttp(
            "POST", "/api/account/clients/create",
            {"name": "Acme Traders"}, headers=auth)
        self.assertEqual(code, 200, created)
        self.assertEqual(created["selected_client"], "Acme Traders")
        # Second workspace: starts at 0 credits, no clients leak in.
        code, headers, ws2 = self.jhttp(
            "POST", "/api/account/workspaces/create",
            {"name": "Second Firm"}, headers=auth)
        self.assertEqual(code, 200, ws2)
        self.assertEqual(ws2["workspace"]["credit_balance"], 0)
        auth2 = self.cookie(headers)
        code, _, me2 = self.jhttp("GET", "/api/auth/me", headers=auth2)
        self.assertEqual(me2["account"]["workspace_name"], "Second Firm")
        self.assertEqual(me2["account"]["credit_balance"], 0)
        self.assertEqual(me2["account"]["clients"], [])
        self.assertEqual(len(me2["account"]["workspaces"]), 2)
        code, _, created2 = self.jhttp(
            "POST", "/api/account/clients/create",
            {"name": "Beta Retail"}, headers=auth2)
        self.assertEqual(code, 200, created2)
        # Switching back: Acme still there, Beta not, 100 credits.
        code, headers, switched = self.jhttp(
            "POST", "/api/account/workspaces/switch",
            {"workspace_id": out["workspace_id"]}, headers=auth2)
        self.assertEqual(code, 200, switched)
        auth1 = self.cookie(headers)
        code, _, me1 = self.jhttp("GET", "/api/auth/me", headers=auth1)
        self.assertEqual(me1["account"]["credit_balance"], 100)
        self.assertEqual(
            [c["name"] for c in me1["account"]["clients"]],
            ["Acme Traders"])
        self.assertEqual(me1["account"]["selected_client"],
                         "Acme Traders")
        # Client from the other workspace cannot be selected here.
        code, _, denied = self.jhttp(
            "POST", "/api/account/clients/switch",
            {"name": "Beta Retail"}, headers=auth1)
        self.assertEqual(code, 403, denied)
        # /api/clients is workspace-scoped too.
        code, _, clients = self.jhttp("POST", "/api/clients", {},
                                      headers=auth1)
        self.assertEqual(clients["clients"], ["Acme Traders"])

    def test_existing_user_without_workspace_auto_provisioned(self):
        # Legacy/invited user row with password but no workspace.
        service, _ = srv._platform()
        user = service.create_user("legacy@firm.in", "Legacy")
        service.set_user_password(user["id"], "correct-horse-9")
        self.assertEqual(service.user_workspaces(user["id"]), [])
        code, headers, body = self.jhttp(
            "POST", "/api/auth/email/login",
            {"email": "legacy@firm.in", "password": "correct-horse-9"})
        self.assertEqual(code, 200, body)
        self.assertTrue(body["user"]["workspace_id"])
        self.assertEqual(body["account"]["credit_balance"], 100)

    def test_google_style_session_without_workspace_provisioned(self):
        # Session as issued by Google sign-in before this change:
        # provider google, no workspace_id. First request provisions.
        token = srv._sign_session({
            "sub": "google-sub-1", "email": "googler@firm.in",
            "name": "Googler", "provider": "google",
            "email_verified": True})
        auth = {"Cookie": f"{srv.SESSION_COOKIE_NAME}={token}"}
        code, headers, me = self.jhttp("GET", "/api/auth/me",
                                       headers=auth)
        self.assertEqual(code, 200, me)
        self.assertTrue(me["account"]["registered"], me)
        self.assertEqual(me["account"]["credit_balance"], 100)
        self.assertIn("Set-Cookie", headers)  # workspace persisted
        # Idempotent: same workspace, still exactly 100 credits.
        auth2 = self.cookie(headers)
        code, _, me2 = self.jhttp("GET", "/api/auth/me", headers=auth2)
        self.assertEqual(me2["account"]["workspace_id"],
                         me["account"]["workspace_id"])
        self.assertEqual(me2["account"]["credit_balance"], 100)
        self.assertEqual(len(me2["account"]["workspaces"]), 1)

    def test_demo_restricted_to_demo_workspace(self):
        code, headers, body = self.jhttp("POST", "/api/auth/demo", {})
        self.assertEqual(code, 200, body)
        auth = self.cookie(headers)
        for path, payload in (
                ("/api/account/workspaces/create", {"name": "Nope"}),
                ("/api/account/clients/create", {"name": "Nope"}),
                ("/api/account/workspaces/switch",
                 {"workspace_id": "ws_whatever"})):
            code, _, denied = self.jhttp("POST", path, payload,
                                         headers=auth)
            self.assertEqual(code, 403, (path, denied))
        code, _, me = self.jhttp("GET", "/api/auth/me", headers=auth)
        self.assertIsNone(me["account"])


class TestFrontendContracts(unittest.TestCase):
    def test_typed_entry_and_hub_markup(self):
        ai = (ROOT / "web/static/js/ai.js").read_text()
        self.assertIn("recalculateVouchers", ai)
        self.assertIn("v._selected = true", ai)
        self.assertIn("'Typed entry'", ai)
        app = (ROOT / "web/static/js/app.js").read_text()
        for marker in ("tb-conn-grid", "data-connector-card",
                       "openConnectorDetail", "btnConnectorBack",
                       "globalWorkspaceSelect",
                       "/api/account/workspaces/create",
                       "/api/account/clients/create"):
            self.assertIn(marker, app)
        # All providers are not rendered as one long form any more.
        self.assertNotIn("providersPanel", app)
        index = (ROOT / "web/static/index.html").read_text()
        self.assertIn("globalWorkspaceSelect", index)
        self.assertNotIn("bank_statement.pdf", index)


if __name__ == "__main__":
    unittest.main()
