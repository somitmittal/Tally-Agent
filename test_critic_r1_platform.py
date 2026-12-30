#!/usr/bin/env python3
"""Critic R1 (2026-12-30) regression + E2E API proof.

Hosted/default mode, temp DBs only, mock connector executor via the real
agent HTTP API. Covers: web post enqueues signed job -> queued -> completed;
company registration binds web ACL self-serve; charge only on success with
auto-refund; usage/charge not member-callable; hosted locality copy;
credits balance + cost preview; signup mail text user-safe; DD/MM/YYYY
dates; connector status pill API reflects agent; first-run CTA.

Run: .venv/bin/python -m unittest test_critic_r1_platform -v
"""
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

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "web"))
_TMP = tempfile.mkdtemp(prefix="tb-r1-")
os.environ["TALLYBRIDGE_WORKSPACES_DIR"] = str(Path(_TMP) / "workspaces")
os.environ["PLATFORM_DB_PATH"] = str(Path(_TMP) / "platform.db")
os.environ["PLATFORM_SETTINGS_PATH"] = str(Path(_TMP) / "settings.json")
os.environ["PLATFORM_ADMIN_TOKEN"] = "r1-admin"
os.environ["PLATFORM_JOB_SIGNING_SECRET"] = "r1-secret"
for _k in ("PLATFORM_MAIL_MODE", "SMTP_HOST", "PLATFORM_DEV_MAIL_PREVIEW",
           "ALLOW_DEMO_AUTH", "TALLYBRIDGE_LOCAL", "TALLYBRIDGE_HOSTED"):
    os.environ.pop(_k, None)

import server as srv  # noqa: E402

ADMIN = {"X-Admin-Token": "r1-admin"}


def voucher(ref="REF1", amount=1000):
    return {"voucher_type": "Payment", "date": "20260401", "reference": ref,
            "party_ledger": "Landlord", "narration": "Rent",
            "entries": [{"ledger": "Rent", "amount": -amount},
                        {"ledger": "Cash", "amount": amount}],
            "_client_index": 0}


class TestCriticR1E2E(unittest.TestCase):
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
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def j(self, method, path, body=None, headers=None):
        code, headers, raw = self.http(method, path, body, headers)
        return code, headers, json.loads(raw or b"{}")

    def balance(self, auth):
        code, _, me = self.j("GET", "/api/auth/me", headers=auth)
        self.assertEqual(code, 200, me)
        return me["account"]["credit_balance"]

    def test_full_hosted_flow(self):
        # Signup: starter credits, user-safe mail text.
        code, _, out = self.j("POST", "/api/platform/signup", {
            "email": "r1@example.com", "password": "correct-horse-9",
            "display_name": "R1", "workspace_name": "R1 Firm"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["credit_balance"], 100)
        mail_text = json.dumps(out.get("verification") or {}).lower()
        for leak in ("mail sink", "mail provider", "smtp", "operator",
                     "configure"):
            self.assertNotIn(leak, mail_text)
        self.assertIn("no email was sent", mail_text)
        ws = out["workspace_id"]

        code, headers, body = self.j("POST", "/api/auth/email/login", {
            "email": "r1@example.com", "password": "correct-horse-9"})
        self.assertEqual(code, 200, body)
        auth = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        self.assertEqual(self.balance(auth), 100)

        # Member cannot drain credits via usage/charge.
        code, _, _ = self.j(
            "POST", f"/api/platform/workspaces/{ws}/usage/charge",
            {"metric": "parse", "credits": 100, "idempotency_key": "drain"},
            headers=auth)
        self.assertEqual(code, 401)
        self.assertEqual(self.balance(auth), 100)
        # Admin can (internal only).
        code, _, charged = self.j(
            "POST", f"/api/platform/workspaces/{ws}/usage/charge",
            {"metric": "parse", "credits": 1, "idempotency_key": "adm1"},
            headers=ADMIN)
        self.assertEqual(code, 200, charged)
        self.assertEqual(self.balance(auth), 99)

        # Web push before company: 403, no charge.
        code, _, push = self.j("POST", "/api/push", {
            "vouchers": [voucher()], "bulk_selected": True,
            "company_name": "Not Connected"}, headers=auth)
        self.assertEqual(code, 403, push)
        self.assertEqual(self.balance(auth), 99)

        # Self-serve company registration binds web ACL immediately.
        code, _, reg = self.j(
            "POST", f"/api/platform/workspaces/{ws}/companies",
            {"company_id": "R1 Traders", "display_name": "R1 Traders"},
            headers=auth)
        self.assertEqual(code, 200, reg)
        self.assertIn("R1 Traders", reg.get("web_acl_companies") or [])
        code, _, sel = self.j("POST", "/api/company/select",
                              {"company": "R1 Traders"}, headers=auth)
        self.assertEqual(code, 200, sel)

        # Status before pairing: company shown, connector not paired.
        code, _, status = self.j("GET", "/api/status", headers=auth)
        self.assertEqual(code, 200, status)
        status = status["data"]
        self.assertTrue(status["hosted"])
        self.assertFalse(status["online"])
        self.assertEqual(status["company"], "R1 Traders")
        self.assertFalse(status["connector"]["paired"])

        # Push before pairing: 409, no job, no charge.
        code, _, push = self.j("POST", "/api/push", {
            "vouchers": [voucher()], "bulk_selected": True,
            "company_name": "R1 Traders"}, headers=auth)
        self.assertEqual(code, 409, push)
        self.assertEqual(self.balance(auth), 99)

        # Pair connector + heartbeat -> status pill API online.
        code, _, minted = self.j(
            "POST", f"/api/platform/workspaces/{ws}/pairing-codes",
            {"allowed_companies": ["R1 Traders"], "ttl_minutes": 15},
            headers=auth)
        self.assertEqual(code, 200, minted)
        code, _, paired = self.j("POST", "/api/platform/agent/pair", {
            "pairing_code": minted["pairing_code"], "name": "Office PC"})
        self.assertEqual(code, 200, paired)
        agent = {"Authorization": f"Bearer {paired['agent_token']}"}
        code, _, hb = self.j("POST", "/api/platform/agent/heartbeat", {},
                             headers=agent)
        self.assertEqual(code, 200, hb)
        code, _, status = self.j("GET", "/api/status", headers=auth)
        status = status["data"]
        self.assertTrue(status["online"], status)
        self.assertTrue(status["connector"]["online"])
        self.assertEqual(status["company"], "R1 Traders")

        # Parse small CSV: parsing included, no credit charged (R2).
        csv = ("Date,Description,Debit,Credit,Balance\n"
               "01/04/2026,RENT PAYMENT,1000,,9000\n")
        code, _, parsed = self.j("POST", "/api/parse", {
            "filename": "stmt.csv",
            "file_data": "data:text/csv;base64," + base64.b64encode(
                csv.encode()).decode()}, headers=auth)
        self.assertEqual(code, 200, parsed)
        self.assertTrue(parsed["success"], parsed)
        self.assertEqual(parsed["credits_charged"], 0)
        self.assertEqual(self.balance(auth), 99)

        # Failed parse: still no charge (parsing included).
        code, _, bad = self.j("POST", "/api/parse", {
            "filename": "junk.csv",
            "file_data": "data:text/csv;base64," + base64.b64encode(
                b"hello,world\nfoo,bar\n").decode()}, headers=auth)
        self.assertIn(code, (200, 400, 422), bad)
        self.assertEqual(self.balance(auth), 99, bad)

        # Web post enqueues signed job: QUEUED, 1 credit held.
        code, _, push = self.j("POST", "/api/push", {
            "vouchers": [voucher()], "bulk_selected": True,
            "company_name": "Not Connected"}, headers=auth)
        self.assertEqual(code, 200, push)
        self.assertEqual(push["queued_count"], 1, push)
        self.assertEqual(push["results"][0]["status"], "QUEUED")
        self.assertEqual(push["company"], "R1 Traders")
        job_id = push["results"][0]["job_id"]
        self.assertEqual(self.balance(auth), 98)

        # Re-post while queued: no duplicate, no extra charge.
        code, _, push2 = self.j("POST", "/api/push", {
            "vouchers": [voucher()], "bulk_selected": True,
            "company_name": "R1 Traders"}, headers=auth)
        self.assertEqual(push2["results"][0]["status"], "QUEUED")
        self.assertEqual(push2["results"][0]["job_id"], job_id)
        self.assertEqual(self.balance(auth), 98)

        # Poll endpoint: queued.
        code, _, poll = self.j("GET", f"/api/push/jobs?ids={job_id}",
                               headers=auth)
        self.assertEqual(poll["jobs"][0]["status"], "queued", poll)

        # Agent claims signed job and completes it.
        code, _, claimed = self.j("POST", "/api/platform/agent/jobs/claim",
                                  {}, headers=agent)
        self.assertEqual(code, 200, claimed)
        env = claimed["job"]["envelope"]
        self.assertEqual(env["job_type"], "tally.post_voucher")
        self.assertEqual(env["company_id"], "R1 Traders")
        self.assertTrue(claimed["job"].get("signature")
                        or env.get("signature"))
        code, _, done = self.j(
            "POST", f"/api/platform/agent/jobs/{job_id}/complete",
            {"result": {"ok": True, "reference": "REF1"}}, headers=agent)
        self.assertEqual(code, 200, done)
        code, _, poll = self.j("GET", f"/api/push/jobs?ids={job_id}",
                               headers=auth)
        self.assertEqual(poll["jobs"][0]["status"], "completed", poll)
        self.assertEqual(self.balance(auth), 98)

        # Re-post after completion: SUCCESS, no duplicate job/charge.
        code, _, push3 = self.j("POST", "/api/push", {
            "vouchers": [voucher()], "bulk_selected": True,
            "company_name": "R1 Traders"}, headers=auth)
        self.assertEqual(push3["results"][0]["status"], "SUCCESS", push3)
        self.assertEqual(self.balance(auth), 98)

        # Job failure dead-letters -> auto-refund; retry re-queues.
        code, _, push4 = self.j("POST", "/api/push", {
            "vouchers": [voucher(ref="REF2", amount=2000)],
            "bulk_selected": True, "company_name": "R1 Traders"},
            headers=auth)
        self.assertEqual(push4["results"][0]["status"], "QUEUED", push4)
        job2 = push4["results"][0]["job_id"]
        self.assertEqual(self.balance(auth), 97)
        self.j("POST", "/api/platform/agent/jobs/claim", {}, headers=agent)
        code, _, failed = self.j(
            "POST", f"/api/platform/agent/jobs/{job2}/fail",
            {"error": "Tally rejected: ledger missing",
             "retryable": False}, headers=agent)
        self.assertEqual(failed.get("status"), "failed", failed)
        code, _, poll = self.j("GET", f"/api/push/jobs?ids={job2}",
                               headers=auth)
        self.assertEqual(poll["jobs"][0]["status"], "failed", poll)
        self.assertEqual(self.balance(auth), 98)  # auto-refunded

        code, _, push5 = self.j("POST", "/api/push", {
            "vouchers": [voucher(ref="REF2", amount=2000)],
            "bulk_selected": True, "company_name": "R1 Traders"},
            headers=auth)
        self.assertEqual(push5["results"][0]["status"], "QUEUED", push5)
        self.assertNotEqual(push5["results"][0]["job_id"], job2)
        self.assertEqual(self.balance(auth), 97)

    def test_insufficient_balance_queues_nothing(self):
        code, _, out = self.j("POST", "/api/platform/signup", {
            "email": "poor@example.com", "password": "correct-horse-9",
            "workspace_name": "Poor Firm"})
        self.assertEqual(code, 200, out)
        ws = out["workspace_id"]
        code, headers, _ = self.j("POST", "/api/auth/email/login", {
            "email": "poor@example.com", "password": "correct-horse-9"})
        auth = {"Cookie": headers["Set-Cookie"].split(";")[0]}
        self.j("POST", f"/api/platform/workspaces/{ws}/companies",
               {"company_id": "Poor Traders"}, headers=auth)
        code, _, minted = self.j(
            "POST", f"/api/platform/workspaces/{ws}/pairing-codes",
            {"allowed_companies": ["Poor Traders"]}, headers=auth)
        self.j("POST", "/api/platform/agent/pair",
               {"pairing_code": minted["pairing_code"]})
        # Drain via admin (internal) to zero, then push must 402.
        code, _, _ = self.j(
            "POST", f"/api/platform/workspaces/{ws}/usage/charge",
            {"metric": "parse", "credits": 100, "idempotency_key": "drain0"},
            headers=ADMIN)
        self.assertEqual(code, 200)
        self.assertEqual(self.balance(auth), 0)
        code, _, push = self.j("POST", "/api/push", {
            "vouchers": [voucher(ref="POOR1")], "bulk_selected": True,
            "company_name": "Poor Traders"}, headers=auth)
        self.assertEqual(code, 402, push)
        self.assertEqual(self.balance(auth), 0)

    def test_static_ui_contract(self):
        html = (ROOT / "web/static/index.html").read_text()
        js = (ROOT / "web/static/js/app.js").read_text()
        # Hosted locality copy true by default.
        self.assertNotIn("Works offline on this computer", html)
        self.assertNotIn("client files stay on your machine", html)
        self.assertIn("Hosted workspace", html)
        # Credits pill + cost previews + first-run CTA.
        for needle in ('id="creditsPill"', 'id="firstRunCta"',
                       'id="uploadCostPreview"', "Connect Tally",
                       "Upload first document"):
            self.assertIn(needle, html)
        self.assertIn("confirmCostPreview", js)
        self.assertIn("Cost preview", js)
        self.assertIn("pollPushJobs", js)
        self.assertIn("Queued for connector", js)
        # Signup mail: raw detail never rendered.
        self.assertNotIn("verification.detail", js)
        # DD/MM/YYYY everywhere; no locale date rendering left.
        self.assertIn("fmtDDMMYYYY", js)
        self.assertNotIn("toLocaleDateString", js)
        self.assertNotIn('type="date" class="vcard-date-input"', js)
        self.assertIn('placeholder="DD/MM/YYYY"', js)


if __name__ == "__main__":
    unittest.main()
