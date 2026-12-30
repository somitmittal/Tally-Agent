#!/usr/bin/env python3
"""Per-workspace isolation: workspace is the unit, demo is its own."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))

_TMP = tempfile.mkdtemp(prefix="tb-ws-test-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["ALLOW_DEMO_AUTH"] = "1"
os.environ["TALLYBRIDGE_LOCAL"] = "1"  # local/demo harness (fail-closed default otherwise)

import server as srv  # noqa: E402
from workspace_state import (bind_workspace, migrate_legacy_state,  # noqa: E402
                             reset_workspace, sanitise_workspace_id,
                             workspace_dir)


def _cookie(user):
    return f"{srv.SESSION_COOKIE_NAME}={srv._sign_session(user)}"


ALICE = {"sub": "alice-1", "email": "alice@example.com", "name": "Alice",
         "provider": "google", "workspace_id": "firm-alpha"}
BOB = {"sub": "bob-1", "email": "bob@example.com", "name": "Bob",
       "provider": "google", "workspace_id": "firm-alpha"}  # shares Alice's
CAROL = {"sub": "carol-1", "email": "carol@example.com", "name": "Carol",
         "provider": "google", "workspace_id": "firm-beta"}
DEMO = {"sub": "local-demo-user", "email": "local@tallybridge.ai",
        "name": "Demo workspace", "provider": "demo"}


class WorkspaceIsolationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.TallyApiHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def call(self, method, path, user=None, body=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body or {}).encode() if method == "POST" else None,
            headers={"Content-Type": "application/json",
                     **({"Cookie": _cookie(user)} if user else {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_shared_workspace_and_cross_workspace_isolation(self):
        self.call("POST", "/api/clients", ALICE, {"name": "Alpha Client"})
        _, bob = self.call("POST", "/api/clients", BOB, {})
        self.assertIn("Alpha Client", bob["clients"])  # same workspace shares
        _, carol = self.call("POST", "/api/clients", CAROL, {})
        self.assertNotIn("Alpha Client", carol["clients"])  # other workspace
        self.call("POST", "/api/clients", CAROL, {"name": "Beta Client"})
        _, alice = self.call("POST", "/api/clients", ALICE, {})
        self.assertNotIn("Beta Client", alice["clients"])

    def test_demo_is_own_workspace_and_real_user_forbidden(self):
        self.call("POST", "/api/clients", ALICE, {"name": "Alpha Client"})
        status, _ = self.call("POST", "/api/demo/load", ALICE, {})
        self.assertEqual(status, 403)
        status, demo = self.call("POST", "/api/demo/load", DEMO, {})
        self.assertEqual(status, 200)
        self.assertTrue(demo["clients"])  # demo clients exist in demo ws
        _, alice = self.call("POST", "/api/clients", ALICE, {})
        self.assertNotIn("Sharma Traders (Demo)", alice["clients"])
        # Demo clear resets demo only; real workspace survives.
        self.call("POST", "/api/demo/clear", DEMO, {})
        _, alice = self.call("POST", "/api/clients", ALICE, {})
        self.assertIn("Alpha Client", alice["clients"])

    def test_company_selection_per_workspace(self):
        self.call("POST", "/api/company/select", ALICE, {"company": "Alpha Co"})
        self.call("POST", "/api/company/select", CAROL, {"company": "Beta Co"})
        a = srv._ws_settings  # noqa: F841 (settings read via bound context below)
        for user, expected in ((ALICE, "Alpha Co"), (BOB, "Alpha Co"),
                               (CAROL, "Beta Co")):
            tokens = srv.bind_request_workspace(user)
            try:
                self.assertEqual(srv._selected_company(), expected)
            finally:
                reset_workspace(tokens)

    def test_history_per_workspace(self):
        for user, fname in ((ALICE, "alpha.pdf"), (CAROL, "beta.pdf")):
            tokens = srv.bind_request_workspace(user)
            try:
                srv._record_user_history(user, {"id": fname, "filename": fname,
                                                "file_type": "pdf", "timestamp": 1})
            finally:
                reset_workspace(tokens)
        _, bob_hist = self.call("GET", "/api/user/history", BOB)
        names = [i["filename"] for i in bob_hist["items"]]
        self.assertIn("alpha.pdf", names)       # shared workspace
        self.assertNotIn("beta.pdf", names)     # not other workspace
        status, _ = self.call("GET", "/api/user/history", None)
        self.assertEqual(status, 401)

    def test_concurrent_real_and_demo(self):
        errors = []

        def hammer(user, name, n):
            try:
                for i in range(n):
                    self.call("POST", "/api/clients", user, {"name": f"{name} {i}"})
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [
            threading.Thread(target=hammer, args=(ALICE, "AlphaConc", 8)),
            threading.Thread(target=hammer, args=(CAROL, "BetaConc", 8)),
            threading.Thread(target=lambda: [self.call("POST", "/api/demo/load", DEMO, {})
                                             for _ in range(3)]),
        ]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        _, alice = self.call("POST", "/api/clients", ALICE, {})
        _, carol = self.call("POST", "/api/clients", CAROL, {})
        self.assertTrue(any(c.startswith("AlphaConc") for c in alice["clients"]))
        self.assertFalse(any(c.startswith("BetaConc") for c in alice["clients"]))
        self.assertFalse(any(c.startswith("AlphaConc") for c in carol["clients"]))

    def test_restart_preserves_workspaces(self):
        self.call("POST", "/api/clients", ALICE, {"name": "Alpha Client"})
        tokens = srv.bind_request_workspace(CAROL)
        try:
            srv._record_user_history(CAROL, {"id": "b", "filename": "beta.pdf",
                                             "file_type": "pdf", "timestamp": 1})
        finally:
            reset_workspace(tokens)
        self.call("POST", "/api/demo/load", DEMO, {})
        # State is on disk per workspace; a fresh server process reads it.
        base = Path(os.environ["TALLYBRIDGE_WORKSPACES_DIR"])
        alpha = json.loads((base / "firm-alpha" / ".ai_native_state.json").read_text())
        self.assertIn("Alpha Client", alpha["clients"])
        self.assertTrue(any(d.name.startswith("demo-") for d in base.iterdir()))
        self.assertTrue((base / "firm-beta" / "history.json").is_file())

    def test_traversal_sanitised(self):
        self.assertNotIn("/", sanitise_workspace_id("../../etc/passwd"))
        self.assertNotIn("..", sanitise_workspace_id("..%2f..%2fetc"))
        base = Path(_TMP) / "contain"
        d = workspace_dir(base, "../../escape")
        self.assertTrue(str(d).startswith(str(base.resolve())))

    def test_migration_once_without_loss(self):
        base = Path(_TMP) / "mig-base"
        legacy = Path(_TMP) / "legacy"
        legacy.mkdir(parents=True, exist_ok=True)
        (legacy / ".ai_native_state.json").write_text('{"clients": ["Legacy Co"]}')
        ws1 = workspace_dir(base, "first-ws")
        ws2 = workspace_dir(base, "second-ws")
        self.assertTrue(migrate_legacy_state(base, ws1, legacy))
        self.assertIn("Legacy Co", (ws1 / ".ai_native_state.json").read_text())
        self.assertTrue((legacy / ".ai_native_state.json").is_file())  # kept
        self.assertFalse(migrate_legacy_state(base, ws2, legacy))  # once only
        self.assertFalse((ws2 / ".ai_native_state.json").exists())


    def test_demo_sandbox_and_reserved_id(self):
        # Real user cannot claim the demo workspace.
        impostor = {**ALICE, "workspace_id": "Demo"}
        self.assertNotEqual(srv.workspace_id_for_user(impostor), "demo")
        self.assertEqual(sanitise_workspace_id("Firm-Alpha"), "firm-alpha")
        self.assertNotEqual(sanitise_workspace_id("CON"), "con")
        # Demo status/masters never expose real Tally.
        _, status = self.call("GET", "/api/status", DEMO)
        self.assertEqual(status["data"]["company"], "Demo company")
        _, masters = self.call("GET", "/api/masters", DEMO)
        self.assertIn("Cash", masters["masters"])
        # Demo cannot change global sign-in config.
        code, _ = self.call("POST", "/api/auth/config", DEMO,
                            {"google_client_id": "x.apps.googleusercontent.com"})
        self.assertEqual(code, 403)

    def test_push_company_binding(self):
        self.call("POST", "/api/company/select", ALICE, {"company": "Alpha Co"})
        code, _ = self.call("POST", "/api/push", ALICE,
                            {"company_name": "Someone Else Co", "vouchers": []})
        self.assertIn(code, (400, 403))  # rejected before any posting
        if code == 400:
            self.fail("company mismatch must be 403, not a generic error")


if __name__ == "__main__":
    unittest.main(verbosity=2)
