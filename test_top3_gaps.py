#!/usr/bin/env python3
"""Adversarial tests: cloud egress, demo ACL bypass, push rollback."""
import base64
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "web"))
_TMP = tempfile.mkdtemp(prefix="tb-top3-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["ALLOW_DEMO_AUTH"] = "1"
os.environ["TALLYBRIDGE_LOCAL"] = "1"  # local/demo harness (fail-closed default otherwise)
os.environ["TALLYBRIDGE_ADMIN_EMAILS"] = "admin@example.com"
for k in ("TALLYBRIDGE_CLOUD_CONSENT", "TALLYBRIDGE_GEMINI_CONSENT",
          "TALLYBRIDGE_OPENROUTER_CONSENT"):
    os.environ.pop(k, None)

import server as srv  # noqa: E402
from tally_client import TallyClient  # noqa: E402
from ai_parser import UniversalAIParser  # noqa: E402

USER = {"sub": "u1", "email": "user@example.com", "provider": "google",
        "workspace_id": "firm-top3"}
DEMOCRACY = {**USER, "sub": "u2", "email": "d@example.com",
             "workspace_id": "democracy"}
CSV = base64.b64encode(b"Date,Description,Debit,Credit\n01/04/2026,Tea,100,\n").decode()
VOUCHER = {"voucher_type": "Payment", "date": "20260401", "reference": "R1",
           "party_ledger": "Tea Stall", "narration": "tea",
           "entries": [{"ledger": "Tea Stall", "amount": -100},
                       {"ledger": "Cash", "amount": 100}]}


class FakeParser:
    engines = []
    last_processing = "Local"
    def parse_file(self, path, **kw):
        FakeParser.engines.append(kw.get("ocr_engine"))
        return [dict(VOUCHER, entries=[dict(e) for e in VOUCHER["entries"]])]
    @staticmethod
    def resolve_file_account(v, m): return None
    @staticmethod
    def match_ledgers(v, m): return v


class Top3Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.TallyApiHandler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def call(self, method, path, user=None, body=None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method,
            data=json.dumps(body or {}).encode() if method == "POST" else None,
            headers={"Content-Type": "application/json",
                     **({"Cookie": f"{srv.SESSION_COOKIE_NAME}={srv._sign_session(user)}"}
                        if user else {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def demo_user(self):
        _, body = self.call("POST", "/api/auth/demo", None, {})
        return body["user"]

    # 1. Cloud egress -------------------------------------------------
    def test_resolve_engine_matrix(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in ("TALLYBRIDGE_CLOUD_CONSENT", "TALLYBRIDGE_GEMINI_CONSENT",
                      "TALLYBRIDGE_OPENROUTER_CONSENT"):
                os.environ.pop(k, None)
            self.assertEqual(srv._resolve_processing_engine("auto", True, False)[0], "local")
            self.assertIsNone(srv._resolve_processing_engine("whatever", True, False)[0])
            self.assertEqual(srv._resolve_processing_engine("local", False, False)[0], "local")
            self.assertIsNone(srv._resolve_processing_engine("cloud", True, False)[0])  # no admin
            self.assertIsNone(srv._resolve_processing_engine("llm", True, True)[0])     # demo
        with mock.patch.dict(os.environ, {"TALLYBRIDGE_CLOUD_CONSENT": "yes"}):
            self.assertIsNone(srv._resolve_processing_engine("cloud", False, False)[0])  # no session
            self.assertIsNone(srv._resolve_processing_engine("cloud", True, True)[0])    # demo never
            self.assertEqual(srv._resolve_processing_engine("cloud", True, False)[0], "cloud")
            self.assertEqual(srv._resolve_processing_engine("auto", True, False)[0], "local")

    def test_parse_and_batch_egress_http(self):
        demo = self.demo_user()
        parse_body = {"filename": "s.csv", "file_data": CSV,
                      "ocr_engine": "cloud", "cloud_consent": True}
        batch_body = {"files": [{"filename": "s.csv", "file_data": CSV}],
                      "ocr_engine": "cloud", "cloud_consent": True}
        with mock.patch.object(srv, "UniversalAIParser", FakeParser):
            FakeParser.engines = []
            # Demo never cloud, even with admin enablement + consent.
            with mock.patch.dict(os.environ, {"TALLYBRIDGE_CLOUD_CONSENT": "yes"}):
                self.assertEqual(self.call("POST", "/api/parse", demo, parse_body)[0], 403)
                self.assertEqual(self.call("POST", "/api/parse/batch", demo, batch_body)[0], 403)
            # Real user, session consent but NO admin enablement.
            self.assertEqual(self.call("POST", "/api/parse", USER, parse_body)[0], 403)
            self.assertEqual(self.call("POST", "/api/parse/batch", USER, batch_body)[0], 403)
            # Admin enabled but no session consent.
            with mock.patch.dict(os.environ, {"TALLYBRIDGE_CLOUD_CONSENT": "yes"}):
                self.assertEqual(self.call("POST", "/api/parse", USER,
                                           {**parse_body, "cloud_consent": False})[0], 403)
                # Both gates satisfied: cloud allowed.
                code, _ = self.call("POST", "/api/parse", USER, parse_body)
                self.assertEqual(code, 200)
                self.assertEqual(FakeParser.engines[-1], "cloud")
                # auto never auto-clouds even fully consented.
                code, _ = self.call("POST", "/api/parse", USER,
                                    {**parse_body, "ocr_engine": "auto"})
                self.assertEqual(code, 200)
                self.assertEqual(FakeParser.engines[-1], "local")
                code, _ = self.call("POST", "/api/parse/batch", demo,
                                    {**batch_body, "ocr_engine": "auto"})
                self.assertEqual(code, 200)
                self.assertEqual(FakeParser.engines[-1], "local")

    def test_parser_local_never_falls_through_to_cloud(self):
        p = UniversalAIParser.__new__(UniversalAIParser)
        p.last_processing = "Local"
        p._fallback_parse_tabular = lambda path, ext, **kw: []
        p._fallback_parse_pdf_text = lambda path, **kw: []
        p._fallback_parse_image_baidu_ocr = lambda path: []
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "s.csv"; f.write_text("x")
            for eng in ("local", "auto", "baidu", "unknown-thing", ""):
                self.assertEqual(p.parse_file(str(f), ocr_engine=eng), [], eng)
                self.assertEqual(p.last_processing, "Local")

    # 2. Demo ACL bypass ---------------------------------------------
    def test_democracy_workspace_gets_full_acl(self):
        self.assertFalse(srv._is_demo_workspace("democracy"))
        self.assertTrue(srv._is_demo_workspace("demo"))
        self.assertFalse(srv._is_demo_workspace("demo-"))
        self.assertTrue(srv._is_demo_workspace("demo-abc123"))
        with mock.patch.dict(os.environ, {"TALLYBRIDGE_HOSTED": "1"}):
            code, _ = self.call("POST", "/api/company/select", DEMOCRACY,
                                {"company": "Victim Co"})
            self.assertEqual(code, 403)
            code, _ = self.call("POST", "/api/push", DEMOCRACY,
                                {"company_name": "Victim Co", "vouchers": [VOUCHER]})
            self.assertEqual(code, 403)
            _, body = self.call("GET", "/api/masters", DEMOCRACY)
            self.assertEqual(body["masters"], [])

    # 3. Push rollback ------------------------------------------------
    def test_delete_ledger_never_raises(self):
        c = TallyClient(company="Test")
        with mock.patch.object(c, "send_request",
                               return_value="<RESPONSE><DELETED>1</DELETED><ERRORS>0</ERRORS></RESPONSE>") as m:
            self.assertEqual(c.delete_ledger("A & B")["status"], "SUCCESS")
            self.assertIn('ACTION="Delete"', m.call_args[0][0])
            self.assertIn("A &amp; B", m.call_args[0][0])
        with mock.patch.object(c, "send_request",
                               return_value="<RESPONSE><ERRORS>1</ERRORS><LINEERROR>has transactions</LINEERROR></RESPONSE>"):
            r = c.delete_ledger("X")
            self.assertEqual(r["status"], "FAILED"); self.assertIn("transactions", r["message"])
        with mock.patch.object(c, "send_request", side_effect=ConnectionError("down")):
            self.assertEqual(c.delete_ledger("X")["status"], "FAILED")
        self.assertEqual(c.delete_ledger("  ")["status"], "FAILED")

    def _push_demo(self, demo, vouchers):
        return self.call("POST", "/api/push", demo,
                         {"vouchers": vouchers, "is_optional": True,
                          "auto_create_masters": True})

    def test_push_rollback_and_idempotent_retry(self):
        demo = self.demo_user()
        ok = dict(VOUCHER, reference="OK-1", party_ledger="Used Party",
                  entries=[{"ledger": "Used Party", "amount": -100},
                           {"ledger": "Cash", "amount": 100}])
        bad = dict(VOUCHER, reference="BAD-1", party_ledger="Orphan Party",
                   narration="FAILME",
                   entries=[{"ledger": "Orphan Party", "amount": -50},
                            {"ledger": "Cash", "amount": 50}])
        orig_post = TallyClient.post_voucher
        def flaky(self, payload, is_optional=True):
            if payload.get("narration") == "FAILME":
                return {"status": "FAILED", "message": "Tally rejected"}
            return orig_post(self, payload, is_optional=is_optional)
        with mock.patch.object(TallyClient, "post_voucher", flaky):
            code, body = self._push_demo(demo, [ok, bad])
        self.assertEqual(code, 200, body)
        self.assertEqual(body["success_count"], 1)
        self.assertEqual(body["orphan_masters"], [])  # rollback deleted it
        _, masters = self.call("GET", "/api/masters", demo)
        self.assertIn("Used Party", masters["masters"])
        self.assertNotIn("Orphan Party", masters["masters"])
        # Retry of the succeeded voucher must not duplicate-post.
        code, body = self._push_demo(demo, [ok])
        self.assertEqual(body["success_count"], 0)
        self.assertEqual(body["skipped_count"], 1)

    def test_push_orphan_reported_when_delete_fails(self):
        demo = self.demo_user()
        ok = dict(VOUCHER, reference="OK-2", party_ledger="Used Two",
                  entries=[{"ledger": "Used Two", "amount": -100},
                           {"ledger": "Cash", "amount": 100}])
        bad = dict(VOUCHER, reference="BAD-2", party_ledger="Stuck Party",
                   narration="FAILME",
                   entries=[{"ledger": "Stuck Party", "amount": -50},
                            {"ledger": "Cash", "amount": 50}])
        orig_post = TallyClient.post_voucher
        def flaky(self, payload, is_optional=True):
            if payload.get("narration") == "FAILME":
                return {"status": "FAILED", "message": "Tally rejected"}
            return orig_post(self, payload, is_optional=is_optional)
        with mock.patch.object(TallyClient, "post_voucher", flaky), \
             mock.patch.object(TallyClient, "delete_ledger",
                               return_value={"status": "FAILED",
                                             "message": "has transactions"}):
            code, body = self._push_demo(demo, [ok, bad])
        self.assertEqual(code, 200, body)  # no crash
        self.assertEqual(body["success_count"], 1)
        self.assertEqual([o["name"] for o in body["orphan_masters"]], ["Stuck Party"])
        # Success was recorded immediately: retry skips it.
        code, body = self._push_demo(demo, [ok])
        self.assertEqual(body["success_count"], 0)
        self.assertEqual(body["skipped_count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class CriticRound1Test(Top3Test):
    def test_strict_consent_string_false(self):
        with mock.patch.object(srv, "UniversalAIParser", FakeParser), \
             mock.patch.dict(os.environ, {"TALLYBRIDGE_CLOUD_CONSENT": "yes"}):
            for bad in ("false", "no", "0", "", 0, None):
                code, _ = self.call("POST", "/api/parse", USER,
                    {"filename": "s.csv", "file_data": CSV,
                     "ocr_engine": "cloud", "cloud_consent": bad})
                self.assertEqual(code, 403, bad)
            code, _ = self.call("POST", "/api/parse", USER,
                {"filename": "s.csv", "file_data": CSV,
                 "ocr_engine": "gemini", "cloud_consent": True})
            self.assertEqual(code, 403)  # unknown engine rejected, not downgraded

    def test_preexisting_ledger_never_rolled_back(self):
        demo = self.demo_user()
        self.call("POST", "/api/create_ledger", demo,
                  {"name": "PreExisting Party", "parent_group": "Sundry Creditors"})
        bad = dict(VOUCHER, reference="BAD-3", party_ledger="PreExisting Party",
                   narration="FAILME",
                   entries=[{"ledger": "PreExisting Party", "amount": -50},
                            {"ledger": "Cash", "amount": 50}])
        # Simulate stale masters fetch: push thinks ledger is missing,
        # create returns already-existed; rollback must not delete it.
        orig_fetch = TallyClient.fetch_master_ledgers
        def stale(self):
            return [m for m in orig_fetch(self) if m != "PreExisting Party"]
        with mock.patch.object(TallyClient, "fetch_master_ledgers", stale), \
             mock.patch.object(TallyClient, "post_voucher",
                               return_value={"status": "FAILED", "message": "no"}):
            code, body = self._push_demo(demo, [bad])
        self.assertEqual(code, 200, body)
        _, masters = self.call("GET", "/api/masters", demo)
        self.assertIn("PreExisting Party", masters["masters"])

    def test_concurrent_duplicate_push_serialised(self):
        import threading as _t
        demo = self.demo_user()
        v = dict(VOUCHER, reference="CONC-1", party_ledger="Conc Party",
                 entries=[{"ledger": "Conc Party", "amount": -100},
                          {"ledger": "Cash", "amount": 100}])
        orig_post = TallyClient.post_voucher
        posts = []
        def slow(self, payload, is_optional=True):
            posts.append(payload.get("reference"))
            import time as _time; _time.sleep(0.3)
            return orig_post(self, payload, is_optional=is_optional)
        results = []
        with mock.patch.object(TallyClient, "post_voucher", slow):
            threads = [_t.Thread(target=lambda: results.append(
                self._push_demo(demo, [dict(v)]))) for _ in range(2)]
            [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(posts, ["CONC-1"])
        self.assertEqual(sorted(r[1]["success_count"] for r in results), [0, 1])

    def test_record_failure_surfaced(self):
        demo = self.demo_user()
        v = dict(VOUCHER, reference="REC-1", party_ledger="Rec Party",
                 entries=[{"ledger": "Rec Party", "amount": -100},
                          {"ledger": "Cash", "amount": 100}])
        with mock.patch.object(srv, "record_completed",
                               side_effect=OSError("disk full")):
            code, body = self._push_demo(demo, [v])
        self.assertEqual(code, 200, body)
        self.assertTrue(body["record_warnings"])

    def test_fingerprint_canonicalisation(self):
        demo = self.demo_user()
        v = dict(VOUCHER, reference="FP-1", date="01/04/2026",
                 party_ledger="Fp Party",
                 entries=[{"ledger": "Fp Party", "amount": -100},
                          {"ledger": "Cash", "amount": 100}])
        code, body = self.call("POST", "/api/push", demo,
            {"vouchers": [v], "company_name": "Victim Co", "is_optional": True,
             "auto_create_masters": True})
        self.assertEqual(body["success_count"], 1, body)
        v2 = dict(v, date="20260401")
        code, body = self.call("POST", "/api/push", demo,
            {"vouchers": [v2], "company_name": "Demo company", "is_optional": True,
             "auto_create_masters": True})
        self.assertEqual(body["success_count"], 0, body)
        self.assertEqual(body["skipped_count"], 1)

    def test_post_raising_does_not_crash_batch(self):
        demo = self.demo_user()
        bad = dict(VOUCHER, reference="RAISE-1", party_ledger="Raise Party",
                   entries=[{"ledger": "Raise Party", "amount": -50},
                            {"ledger": "Cash", "amount": 50}])
        with mock.patch.object(TallyClient, "post_voucher",
                               side_effect=RuntimeError("dropped")):
            code, body = self._push_demo(demo, [bad])
        self.assertEqual(code, 200, body)
        self.assertEqual(body["failure_count"], 1)
        self.assertEqual(body["orphan_masters"], [])  # rolled back cleanly
