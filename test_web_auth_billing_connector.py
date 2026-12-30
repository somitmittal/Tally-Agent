#!/usr/bin/env python3
"""Web blockers: email sign-in, verification/reset (honest dev sink),
credits-only checkout placeholder, connector bundle/download, demo
storyboard, legacy approval/trial schema migration.

Mock/local only: temp DBs + mail sink, no SMTP, no spend, no real data.
Run: .venv/bin/python -m unittest test_web_auth_billing_connector -v
"""
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
_TMP = tempfile.mkdtemp(prefix="tb-webauth-")
os.environ.setdefault("TALLYBRIDGE_WORKSPACES_DIR",
                      str(Path(_TMP) / "workspaces"))
os.environ["PLATFORM_DB_PATH"] = str(Path(_TMP) / "platform.db")
os.environ["PLATFORM_SETTINGS_PATH"] = str(Path(_TMP) / "settings.json")
os.environ.setdefault("PLATFORM_ADMIN_TOKEN", "webauth-admin")
os.environ.setdefault("PLATFORM_JOB_SIGNING_SECRET", "webauth-secret")
for _k in ("PLATFORM_MAIL_MODE", "SMTP_HOST", "PLATFORM_DEV_MAIL_PREVIEW",
           "ALLOW_DEMO_AUTH", "TALLYBRIDGE_LOCAL", "TALLYBRIDGE_HOSTED"):
    os.environ.pop(_k, None)

import server as srv  # noqa: E402
from platform.errors import PlatformError  # noqa: E402
from platform.mailer import Mailer  # noqa: E402
from platform.service import PlatformService  # noqa: E402


def sink_token(kind_param):
    sink = Path(_TMP) / "mail-sink"
    files = sorted(sink.glob("*.eml"), key=lambda p: p.stat().st_mtime)
    for path in reversed(files):
        match = re.search(kind_param + r"=([A-Za-z0-9_\-]+)",
                          path.read_text(encoding="utf-8"))
        if match:
            return match.group(1)
    raise AssertionError(f"no {kind_param} in mail sink {files}")


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class TestAuthTokensUnit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.sink = Path(self.tmp.name) / "sink"
        self.svc = PlatformService(
            str(Path(self.tmp.name) / "p.db"), signing_secret="s",
            now_fn=self.clock, mailer=Mailer(sink_dir=str(self.sink),
                                             mode="dev_sink"))

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def _token_from_sink(self, param):
        for path in sorted(self.sink.glob("*.eml"),
                           key=lambda p: p.stat().st_mtime, reverse=True):
            m = re.search(param + r"=([A-Za-z0-9_\-]+)",
                          path.read_text(encoding="utf-8"))
            if m:
                return m.group(1)
        self.fail(f"no {param} token in sink")

    def test_verify_token_hashed_single_use_expiring(self):
        out = self.svc.signup("v@example.com", "correct-horse-9",
                              workspace_name="V Firm")
        token = self._token_from_sink("verify_token")
        with self.svc.db.read() as conn:
            row = conn.execute("SELECT token_hash FROM auth_tokens").fetchone()
        self.assertNotEqual(row["token_hash"], token)
        self.assertEqual(row["token_hash"],
                         hashlib.sha256(token.encode()).hexdigest())
        self.assertTrue(self.svc.verify_email(token)["email_verified"])
        self.assertTrue(self.svc.get_user(out["user_id"])["email_verified"])
        with self.assertRaises(PlatformError):  # single-use
            self.svc.verify_email(token)
        # Expired token refused.
        self.svc.signup("v2@example.com", "correct-horse-9",
                        workspace_name="V2")
        token2 = self._token_from_sink("verify_token")
        self.clock.advance(hours=49)
        with self.assertRaises(PlatformError) as ctx:
            self.svc.verify_email(token2)
        self.assertEqual(ctx.exception.code, "invalid_token")

    def test_reset_flow_generic_and_revokes(self):
        out = self.svc.signup("r@example.com", "correct-horse-9",
                              workspace_name="R Firm")
        tokens = self.svc.issue_mobile_tokens(out["user_id"],
                                              out["workspace_id"])
        known = self.svc.request_password_reset("r@example.com")
        unknown = self.svc.request_password_reset("ghost@example.com")
        # Enumeration-safe: identical shape/wording, honest sink copy.
        self.assertEqual(known, unknown)
        self.assertIn("no email was sent", known["message"])
        token = self._token_from_sink("reset_token")
        # Weak password does not consume the token.
        with self.assertRaises(PlatformError):
            self.svc.reset_password(token, "short")
        self.assertTrue(self.svc.reset_password(
            token, "new-password-10")["ok"])
        with self.assertRaises(PlatformError):  # single-use
            self.svc.reset_password(token, "another-password-1")
        with self.assertRaises(PlatformError):  # old password dead
            self.svc.verify_user_password("r@example.com", "correct-horse-9")
        self.svc.verify_user_password("r@example.com", "new-password-10")
        with self.assertRaises(PlatformError):  # mobile tokens revoked
            self.svc.authenticate_mobile_token(tokens["accessToken"])
        # Reset also verified the email (mailbox control proven).
        self.assertTrue(self.svc.get_user(out["user_id"])["email_verified"])

    def test_new_token_invalidates_old_and_suspended_blocked(self):
        self.svc.signup("s@example.com", "correct-horse-9",
                        workspace_name="S Firm")
        self.svc.request_password_reset("s@example.com")
        first = self._token_from_sink("reset_token")
        self.svc.request_password_reset("s@example.com")
        second = self._token_from_sink("reset_token")
        self.assertNotEqual(first, second)
        with self.assertRaises(PlatformError):
            self.svc.reset_password(first, "new-password-10")
        user = self.svc.find_user_by_email("s@example.com")
        self.svc.suspend_user(user["id"])
        with self.assertRaises(PlatformError):
            self.svc.verify_user_password("s@example.com", "correct-horse-9")

    def test_mailer_modes_honest(self):
        none = Mailer(sink_dir=str(self.sink), mode="none")
        report = none.send("a@b.in", "Hi", "body")
        self.assertFalse(report["email_sent"])
        self.assertEqual(report["delivery"], "not_configured")
        sink_mailer = Mailer(sink_dir=str(self.sink), mode="dev_sink")
        report = sink_mailer.send("a@b.in", "Hi", "body")
        self.assertFalse(report["email_sent"])
        self.assertEqual(report["delivery"], "dev_sink")
        self.assertTrue((self.sink / report["sink_file"]).is_file())
        mode = oct((self.sink / report["sink_file"]).stat().st_mode)[-3:]
        self.assertEqual(mode, "600")
        # SMTP: email_sent only on acceptance; failure is honest.
        sent = {}

        class FakeSMTP:
            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def starttls(self, **kw):
                pass

            def send_message(self, msg):
                sent["to"] = msg["To"]

        env = {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "x@y.in"}
        with mock.patch.dict(os.environ, env), \
                mock.patch("platform.mailer.smtplib.SMTP", FakeSMTP):
            report = Mailer(mode="smtp").send("a@b.in", "Hi", "body")
        self.assertTrue(report["email_sent"])
        self.assertEqual(sent["to"], "a@b.in")
        with mock.patch.dict(os.environ, env), \
                mock.patch("platform.mailer.smtplib.SMTP",
                           side_effect=OSError("down")):
            report = Mailer(mode="smtp").send("a@b.in", "Hi", "body")
        self.assertFalse(report["email_sent"])
        self.assertEqual(report["delivery"], "smtp_failed")

    def test_checkout_placeholder_never_grants(self):
        out = self.svc.signup("c@example.com", "correct-horse-9",
                              workspace_name="C Firm")
        catalog = self.svc.billing_catalog()
        self.assertFalse(catalog["payments_live"])
        self.assertEqual(catalog["starter_credits"], 100)
        self.assertTrue(catalog["credit_packs"])
        result = self.svc.checkout(out["workspace_id"], out["user_id"],
                                   "pack-500")
        self.assertEqual(result["status"], "payments_not_live")
        self.assertFalse(result["payments_live"])
        self.assertEqual(result["credit_balance"], 100)  # unchanged
        self.assertEqual(
            self.svc.credit_balance(out["workspace_id"]), 100)
        free = self.svc.checkout(out["workspace_id"], out["user_id"],
                                 "starter")
        self.assertEqual(free["status"], "already_free")
        with self.assertRaises(PlatformError):
            self.svc.checkout(out["workspace_id"], out["user_id"], "nope")
        with self.assertRaises(PlatformError):  # non-member
            self.svc.checkout(out["workspace_id"], "usr_stranger",
                              "pack-500")

    def test_legacy_approval_trial_schema_migrates(self):
        path = Path(self.tmp.name) / "legacy.db"
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE,
              display_name TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','approved','suspended')),
              suspend_reason TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
              approved_at TEXT);
            CREATE TABLE workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL,
              owner_user_id TEXT NOT NULL REFERENCES users(id),
              status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','active','suspended')),
              suspend_reason TEXT NOT NULL DEFAULT '',
              trial_started_at TEXT, trial_ends_at TEXT,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO users VALUES ('usr_1','old@example.com','Old','pending',
              '','2026-01-01','2026-01-01',NULL);
            INSERT INTO workspaces VALUES ('ws_1','Old Firm','usr_1','pending',
              '',NULL,NULL,'2026-01-01','2026-01-01');
        """)
        conn.commit()
        conn.close()
        svc = PlatformService(str(path), signing_secret="s")
        try:
            self.assertEqual(svc.get_user("usr_1")["status"], "active")
            ws = svc.get_workspace("ws_1")
            self.assertEqual(ws["status"], "active")
            self.assertNotIn("trial_ends_at", ws)
        finally:
            svc.close()


class TestWebAuthHttp(unittest.TestCase):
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

    def http(self, method, path, body=None, headers=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body or {}).encode() if method == "POST" else None,
            headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                return r.status, dict(r.headers), raw
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def jhttp(self, method, path, body=None, headers=None):
        code, headers, raw = self.http(method, path, body, headers)
        return code, headers, json.loads(raw or b"{}")

    def test_signup_login_checkout_connector_reset(self):
        email = "web@example.com"
        code, _, out = self.jhttp("POST", "/api/platform/signup", {
            "email": email, "password": "correct-horse-9",
            "display_name": "Web", "workspace_name": "Web Firm"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["credit_balance"], 100)
        # Wrong password: generic 401, no cookie.
        code, headers, body = self.jhttp("POST", "/api/auth/email/login", {
            "email": email, "password": "wrong-password-1"})
        self.assertEqual(code, 401)
        self.assertNotIn("Set-Cookie", headers)
        # Right password: session cookie + account summary.
        code, headers, body = self.jhttp("POST", "/api/auth/email/login", {
            "email": email, "password": "correct-horse-9"})
        self.assertEqual(code, 200, body)
        cookie = headers["Set-Cookie"].split(";")[0]
        self.assertEqual(body["account"]["credit_balance"], 100)
        self.assertFalse(body["account"]["email_verified"])
        auth = {"Cookie": cookie}
        code, _, me = self.jhttp("GET", "/api/auth/me", headers=auth)
        self.assertTrue(me["authenticated"])
        self.assertEqual(me["account"]["workspace_id"], out["workspace_id"])
        # Checkout placeholder: 501, balance unchanged, no fake success.
        code, _, checkout = self.jhttp(
            "POST", f"/api/platform/workspaces/{out['workspace_id']}/checkout",
            {"item_id": "pack-2000"}, headers=auth)
        self.assertEqual(code, 501, checkout)
        self.assertEqual(checkout["status"], "payments_not_live")
        self.assertIn("nothing was charged", checkout["message"])
        code, _, me = self.jhttp("GET", "/api/auth/me", headers=auth)
        self.assertEqual(me["account"]["credit_balance"], 100)
        # Plans catalog is public and honest.
        code, _, plans = self.jhttp("GET", "/api/platform/plans")
        self.assertFalse(plans["payments_live"])
        self.assertEqual(len(plans["credit_packs"]), 3)
        # Connector download page + bundle with checksum.
        code, _, raw = self.http("GET", "/connector")
        self.assertEqual(code, 200)
        self.assertIn(b"unsigned developer", raw)
        code, _, info = self.jhttp("GET", "/api/connector/info")
        self.assertFalse(info["signed"])
        code, headers, raw = self.http("GET", "/api/connector/download")
        self.assertEqual(code, 200)
        self.assertEqual(headers["X-Bundle-SHA256"],
                         hashlib.sha256(raw).hexdigest())
        self.assertEqual(info["sha256"], headers["X-Bundle-SHA256"])
        names = zipfile.ZipFile(io.BytesIO(raw)).namelist()
        self.assertIn("bridge-connector/INSTALL.txt", names)
        self.assertIn("bridge-connector/connector_agent/agent.py", names)
        self.assertFalse(any("__pycache__" in n or n.endswith(".db")
                             for n in names))
        # Verify via sink token, then forgot/reset; old session dies.
        token = sink_token("verify_token")
        code, _, verified = self.jhttp(
            "POST", "/api/platform/auth/verify-email", {"token": token})
        self.assertEqual((code, verified["email_verified"]), (200, True))
        code, _, forgot = self.jhttp(
            "POST", "/api/platform/auth/forgot-password", {"email": email})
        self.assertIn("no email was sent", forgot["message"])
        reset = sink_token("reset_token")
        code, _, done = self.jhttp(
            "POST", "/api/platform/auth/reset-password",
            {"token": reset, "password": "brand-new-pass-1"})
        self.assertEqual(code, 200, done)
        code, _, me = self.jhttp("GET", "/api/auth/me", headers=auth)
        self.assertFalse(me["authenticated"])  # session invalidated
        code, _, body = self.jhttp("POST", "/api/auth/email/login", {
            "email": email, "password": "brand-new-pass-1"})
        self.assertEqual(code, 200, body)
        self.assertTrue(body["account"]["email_verified"])

    def test_demo_storyboard_assets_exist(self):
        for rel in ("web/static/demo/demo-storyboard.gif",
                    "web/static/demo/storyboard.html",
                    "web/static/demo/frame-1-front-door.png",
                    "web/static/demo/frame-2-home.png",
                    "web/static/demo/frame-3-money.png"):
            path = ROOT / rel
            self.assertTrue(path.is_file(), rel)
            self.assertGreater(path.stat().st_size, 1000, rel)
        gif = (ROOT / "web/static/demo/demo-storyboard.gif").read_bytes()
        self.assertTrue(gif.startswith(b"GIF8"))


if __name__ == "__main__":
    unittest.main()
