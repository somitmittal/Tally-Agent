#!/usr/bin/env python3
"""Adversarial probes for the workspace-isolation critic defects."""
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

_TMP = tempfile.mkdtemp(prefix="tb-ws-sec-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["ALLOW_DEMO_AUTH"] = "1"
os.environ["TALLYBRIDGE_ADMIN_EMAILS"] = "admin@example.com"

import server as srv  # noqa: E402
from workspace_state import (bind_workspace, reset_workspace,  # noqa: E402
                             resolve_state_path)


def _cookie(user):
    return f"{srv.SESSION_COOKIE_NAME}={srv._sign_session(user)}"


ADMIN = {"sub": "admin-1", "email": "admin@example.com", "name": "Admin",
         "provider": "google", "workspace_id": "firm-sec"}
USER = {"sub": "user-1", "email": "user@example.com", "name": "User",
        "provider": "google", "workspace_id": "firm-sec"}
OTHER = {"sub": "other-1", "email": "other@example.com", "name": "Other",
         "provider": "google", "workspace_id": "firm-other"}


class SecurityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.TallyApiHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def call(self, method, path, user=None, body=None, headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body or {}).encode() if method == "POST" else None,
            headers={"Content-Type": "application/json",
                     **({"Cookie": _cookie(user)} if user else {}),
                     **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}"), e.headers

    def hosted(self):
        return mock.patch.dict(os.environ, {"TALLYBRIDGE_HOSTED": "1"})

    # 1. Company ACL fail-closed in hosted mode; admin binds; local works.
    def test_company_acl_hosted_fail_closed(self):
        with self.hosted():
            code, _, _ = self.call("POST", "/api/company/select", USER,
                                   {"company": "Victim Co"})
            self.assertEqual(code, 403)  # self-asserted binding refused
            code, _, _ = self.call("POST", "/api/company/acl", USER,
                                   {"companies": ["Victim Co"]})
            self.assertEqual(code, 403)  # non-admin cannot bind
            code, body, _ = self.call("POST", "/api/company/acl", ADMIN,
                                      {"companies": ["Alpha Co"]})
            self.assertEqual(code, 200)
            code, _, _ = self.call("POST", "/api/company/select", USER,
                                   {"company": "Victim Co"})
            self.assertEqual(code, 403)  # outside ACL
            code, _, _ = self.call("POST", "/api/company/select", USER,
                                   {"company": "Alpha Co"})
            self.assertEqual(code, 200)  # inside ACL
            # Push to unbound workspace fails closed before posting.
            code, _, _ = self.call("POST", "/api/push", OTHER,
                                   {"company_name": "Alpha Co", "vouchers": [
                                       {"voucher_type": "Sales", "date": "2026-04-01",
                                        "entries": [{"ledger": "Cash", "amount": -100},
                                                    {"ledger": "Sales", "amount": 100}]}]})
            self.assertEqual(code, 403)
            # Masters fail closed for unbound workspace.
            _, body, _ = self.call("GET", "/api/masters", OTHER)
            self.assertEqual(body["masters"], [])
            # Status never enumerates unbound companies.
            with mock.patch.object(srv.TallyClient, "is_connected", return_value=True), \
                 mock.patch.object(srv.TallyClient, "list_open_companies",
                                   return_value=[{"name": "Alpha Co", "year": ""},
                                                 {"name": "Victim Co", "year": ""}]), \
                 mock.patch.object(srv.TallyClient, "fetch_master_ledgers",
                                   return_value=["Cash"]):
                _, body, _ = self.call("GET", "/api/status", USER)
                self.assertEqual(body["data"]["companies"], ["Alpha Co"])
                self.assertNotIn("Victim Co", json.dumps(body))
                _, body, _ = self.call("GET", "/api/status", OTHER)
                self.assertEqual(body["data"]["companies"], [])
                self.assertEqual(body["data"]["masters"], [])

    def test_local_mode_still_works(self):
        # Explicit local opt-in only (fail-closed default otherwise).
        with mock.patch.dict(os.environ, {"TALLYBRIDGE_LOCAL": "1"}):
            os.environ.pop("TALLYBRIDGE_HOSTED", None)
            code, _, _ = self.call("POST", "/api/company/select", USER,
                                   {"company": "Local Co"})
            self.assertEqual(code, 200)
        # Without the opt-in the same call is hosted/fail-closed.
        # (Explicitly clear local flags: sibling suites set them at import.)
        with mock.patch.dict(os.environ, {}):
            for k in ("TALLYBRIDGE_LOCAL", "TALLYBRIDGE_LOCAL_MODE",
                      "TALLYBRIDGE_HOSTED"):
                os.environ.pop(k, None)
            code, _, _ = self.call("POST", "/api/company/select", OTHER,
                                   {"company": "Unbound Co"})
            self.assertEqual(code, 403)

    # 2. Auth config admin only (hosted).
    def test_auth_config_admin_only(self):
        with self.hosted():
            code, _, _ = self.call("POST", "/api/auth/config", USER,
                                   {"google_client_id": "x.apps.googleusercontent.com"})
            self.assertEqual(code, 403)
            code, _, _ = self.call("POST", "/api/auth/config", ADMIN,
                                   {"google_client_id": "x.apps.googleusercontent.com"})
            self.assertEqual(code, 200)

    # 3. Reserved demo bypass via whitespace / assignments.
    def test_demo_reserved_whitespace(self):
        for raw in (" demo ", "DEMO", " demo-visitor ", "Demo-Visitor"):
            impostor = {**USER, "workspace_id": raw}
            self.assertFalse(srv.workspace_id_for_user(impostor).startswith("demo"),
                             raw)
        with mock.patch.dict(os.environ, {
                "WORKSPACE_ASSIGNMENTS_JSON": json.dumps({"user@example.com": " demo "})}):
            self.assertFalse(srv.workspace_id_for_user(
                {k: v for k, v in USER.items() if k != "workspace_id"}
            ).startswith("demo"))

    # 4. History never resurrects after clear.
    def test_history_clear_no_resurrection(self):
        tokens = srv.bind_request_workspace(USER)
        try:
            srv._record_user_history(USER, {"id": "x", "filename": "x.pdf",
                                            "file_type": "pdf", "timestamp": 1})
            # Legacy file containing the same user's slice.
            srv._USER_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            srv._USER_HISTORY_PATH.write_text(json.dumps(
                {srv._user_key(USER): [{"id": "old", "filename": "old.pdf",
                                        "file_type": "pdf", "timestamp": 1}]}))
        finally:
            reset_workspace(tokens)
        self.call("POST", "/api/user/history/clear", USER, {})
        _, body, _ = self.call("GET", "/api/user/history", USER)
        self.assertEqual(body["items"], [])

    # 5+6. Per-visitor demo: own workspace, own mock masters, clear is own.
    def test_demo_visitors_isolated(self):
        _, a, ha = self.call("POST", "/api/auth/demo", None, {})
        _, b, hb = self.call("POST", "/api/auth/demo", None, {})
        self.assertNotEqual(a["user"]["workspace_id"], b["user"]["workspace_id"])
        self.assertTrue(a["user"]["workspace_id"].startswith("demo-"))
        demo_a = a["user"]; demo_b = b["user"]
        self.call("POST", "/api/demo/load", demo_a, {})
        self.call("POST", "/api/clients", demo_a, {"name": "Visitor A Client"})
        _, clients_b, _ = self.call("POST", "/api/clients", demo_b, {})
        self.assertNotIn("Visitor A Client", clients_b["clients"])
        # Mock masters: A creates a ledger, B must not see it; B clear keeps A.
        self.call("POST", "/api/create_ledger", demo_a,
                  {"name": "Visitor A Ledger", "parent_group": "Sundry Debtors"})
        _, masters_b, _ = self.call("GET", "/api/masters", demo_b)
        self.assertNotIn("Visitor A Ledger", masters_b["masters"])
        self.call("POST", "/api/demo/clear", demo_b, {})
        _, masters_a, _ = self.call("GET", "/api/masters", demo_a)
        self.assertIn("Visitor A Ledger", masters_a["masters"])
        self.call("POST", "/api/demo/clear", demo_a, {})
        _, masters_a, _ = self.call("GET", "/api/masters", demo_a)
        self.assertNotIn("Visitor A Ledger", masters_a["masters"])
        self.assertIn("Cash", masters_a["masters"])
        # Demo cannot burn cloud quota.
        code, _, _ = self.call("POST", "/api/ai/engine-test", demo_a,
                               {"cloud_consent": True})
        self.assertEqual(code, 403)

    # 7. Env state paths redirected per workspace; anon body not read.
    def test_env_state_path_redirected(self):
        tokens = bind_workspace(Path(_TMP) / "wsx", "wsx")
        try:
            resolved = resolve_state_path(Path("/tmp/shared/custom_state.json"))
            self.assertTrue(str(resolved).startswith(str(Path(_TMP) / "wsx")))
        finally:
            reset_workspace(tokens)

    def test_anon_body_rejected_without_read(self):
        # Declare a huge body but send almost nothing: server must 401
        # immediately instead of waiting to read it.
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(b"POST /api/parse HTTP/1.1\r\nHost: x\r\n"
                         b"Content-Type: application/json\r\n"
                         b"Content-Length: 200000000\r\n\r\n{}")
            sock.settimeout(5)
            data = sock.recv(4096)
            self.assertIn(b"401", data.split(b"\r\n")[0])

    # 8. Cancel ownership, session revocation persists, Secure cookie.
    def test_ai_cancel_owner_scoped(self):
        tokens = srv.bind_request_workspace(USER)
        try:
            srv._REQ.user_key = "user-1"
            ev1 = srv._ai_cancel_event("rid-1")
            ev2 = srv._ai_cancel_event("rid-1")  # duplicate id, same user
            self.assertIsNot(ev1, ev2)
            srv._REQ.user_key = "someone-else"
            self.assertNotIn(srv._ai_cancel_key("rid-1"),
                             [k for k in srv._AI_CANCEL_EVENTS
                              if k.endswith(":someone-else:rid-1")])
            srv._REQ.user_key = "user-1"
            srv._ai_cancel_done("rid-1", ev2)  # duplicate finishing keeps ev1
            self.assertIn(srv._ai_cancel_key("rid-1"), srv._AI_CANCEL_EVENTS)
            srv._ai_cancel_done("rid-1", ev1)
            self.assertNotIn(srv._ai_cancel_key("rid-1"), srv._AI_CANCEL_EVENTS)
        finally:
            reset_workspace(tokens)

    def test_logout_revocation_and_secure_cookie(self):
        token = srv._sign_session(USER)
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/auth/logout", method="POST",
            data=b"{}", headers={"Content-Type": "application/json",
                                 "Cookie": f"{srv.SESSION_COOKIE_NAME}={token}",
                                 "X-Forwarded-Proto": "https"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            cookie = resp.headers.get("Set-Cookie", "")
        self.assertIn("Secure", cookie)
        self.assertTrue(srv._is_revoked(token))  # persisted, hashed
        code, _, _ = self.call("GET", "/api/user/history",
                               {**USER})  # fresh token still works
        self.assertEqual(code, 200)
        # Revoked token itself is refused.
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/user/history",
            headers={"Cookie": f"{srv.SESSION_COOKIE_NAME}={token}"})
        try:
            urllib.request.urlopen(req, timeout=10)
            self.fail("revoked token accepted")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)

    def test_custom_env_path_any_name_redirected(self):
        tokens = bind_workspace(Path(_TMP) / "wsy", "wsy")
        try:
            for name in ("custom.json", "ledger_data.json", "shared.bin"):
                resolved = resolve_state_path(Path("/tmp/shared") / name)
                self.assertTrue(str(resolved).startswith(str(Path(_TMP) / "wsy")), name)
            # Global registry is the one allowlisted pass-through.
            self.assertEqual(resolve_state_path(Path("/tmp/shared/registry.json")),
                             Path("/tmp/shared/registry.json"))
        finally:
            reset_workspace(tokens)

    def test_demo_rate_limit_and_login_cookie_secure(self):
        self.assertIn("/api/parse", srv.TallyApiHandler._SLOW_PATHS)
        self.assertIn("/api/push", srv.TallyApiHandler._SLOW_PATHS)
        for _ in range(3):
            self.assertTrue(srv._rate_ok("probe", limit=3, window=60))
        self.assertFalse(srv._rate_ok("probe", limit=3, window=60))
        _, _, headers = self.call("POST", "/api/auth/demo", None, {},
                                  headers={"X-Forwarded-Proto": "https"})
        self.assertIn("Secure", headers.get("Set-Cookie", ""))

    def test_secrets_perms_and_restart_revocation(self):
        import stat as _stat
        srv._save_google_client_id("y.apps.googleusercontent.com")
        mode = _stat.S_IMODE(srv._AUTH_CONFIG_PATH.stat().st_mode)
        self.assertEqual(mode & 0o077, 0)
        cfg = json.loads(srv._AUTH_CONFIG_PATH.read_text())
        self.assertNotIn("google_client_secret", cfg)
        token = srv._sign_session(USER)
        srv._revoke_token(token)
        # Fresh read from disk (simulates restart): still revoked, hashed.
        self.assertTrue(srv._is_revoked(token))
        self.assertNotIn(token, srv._REVOKED_PATH.read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
