"""Critic R2 regressions: masters sync/cache, queue cancel/expiry,
credit ledger, anti-farming starter credits, parse-included economics,
zero/support/legal surface, 44px/toast, one-click connector install.
Payments remain not live throughout."""
import io
import os
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = Path(__file__).resolve().parent

from connector_agent.bundle import build_bundle, bundle_info
from connector_agent.tally_executor import make_tally_executor
from platform import billing
from platform.errors import PlatformError
from platform.http_api import dispatch
from platform.service import PlatformService, canonical_email


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


class R2Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.svc = PlatformService(
            os.path.join(self.tmp.name, "platform.db"),
            signing_secret="test-signing-secret", now_fn=self.clock)
        out = self.svc.signup("owner@firm.example", "correct-horse-9",
                              workspace_name="Firm")
        self.ws_id = out["workspace_id"]
        self.user_id = out["user_id"]
        self.svc.register_company(self.ws_id, "Acme Traders")

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def pair(self):
        code = self.svc.create_pairing_code(self.ws_id, ["Acme Traders"])
        return self.svc.pair_agent(code["pairing_code"], "Office PC")

    def post_job(self, key="post-1"):
        return self.svc.enqueue_job(
            self.ws_id, "Acme Traders", "tally.post_voucher",
            {"voucher": {"reference": key}}, key, user_id=self.user_id)


class TestAntiFarming(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = PlatformService(
            os.path.join(self.tmp.name, "p.db"), signing_secret="s")

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def test_alias_and_gmail_dots_share_one_grant(self):
        a = self.svc.signup("a.b+shop@gmail.com", "correct-horse-9")
        self.assertEqual(a["starter_credits"], 100)
        self.assertNotIn("Sign in to continue", a["message"])
        b = self.svc.signup("ab@gmail.com", "correct-horse-9")
        self.assertEqual(b["starter_credits"], 0)
        self.assertEqual(self.svc.credit_balance(b["workspace_id"]), 0)
        self.assertIn("already received", b["starter_credits_withheld_reason"])
        self.assertEqual(canonical_email("x+y@firm.example"),
                         "x@firm.example")

    def test_disposable_refused(self):
        with self.assertRaises(PlatformError) as ctx:
            self.svc.signup("x@mailinator.com", "correct-horse-9")
        self.assertEqual(ctx.exception.code, "disposable_email")

    def test_ip_and_device_caps_withhold_not_block(self):
        for i in range(5):
            out = self.svc.signup(f"u{i}@firm{i}.example",
                                  "correct-horse-9",
                                  client_ip="203.0.113.9",
                                  device_fingerprint=f"dev-{i}")
            self.assertEqual(out["starter_credits"], 100)
        out = self.svc.signup("u5@firm5.example", "correct-horse-9",
                              client_ip="203.0.113.9",
                              device_fingerprint="dev-5")
        self.assertEqual(out["starter_credits"], 0)  # workspace exists
        self.assertTrue(out["workspace_id"])
        # Device cap: 2 grants per device.
        svc2 = PlatformService(os.path.join(self.tmp.name, "p2.db"),
                               signing_secret="s")
        try:
            for i in range(2):
                o = svc2.signup(f"d{i}@x{i}.example", "correct-horse-9",
                                device_fingerprint="same-device")
                self.assertEqual(o["starter_credits"], 100)
            o = svc2.signup("d2@x2.example", "correct-horse-9",
                            device_fingerprint="same-device")
            self.assertEqual(o["starter_credits"], 0)
        finally:
            svc2.close()


class TestQueueCancelExpiry(R2Case):
    def test_cancel_queued_refunds_and_is_idempotent(self):
        job = self.post_job()
        self.assertEqual(self.svc.credit_balance(self.ws_id), 99)
        out = self.svc.cancel_job(self.ws_id, job["id"], self.user_id)
        self.assertEqual(out["status"], "cancelled")
        self.assertEqual(out["credit_balance"], 100)
        again = self.svc.cancel_job(self.ws_id, job["id"], self.user_id)
        self.assertTrue(again["replayed"])
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)
        kinds = [r["kind"] for r in self.svc.ledger_history(self.ws_id)]
        self.assertIn("refund", kinds)

    def test_cancel_claimed_conflicts(self):
        paired = self.pair()
        job = self.post_job()
        self.svc.claim_job(paired["agent_token"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.cancel_job(self.ws_id, job["id"], self.user_id)
        self.assertEqual(ctx.exception.code, "job_not_cancellable")
        self.assertEqual(self.svc.credit_balance(self.ws_id), 99)

    def test_queued_job_expires_after_72h_with_refund(self):
        job = self.post_job()
        self.assertTrue(job["queue_expires_at"])
        self.clock.advance(hours=73)
        jobs = self.svc.list_jobs(self.ws_id)  # sweep on list
        self.assertEqual(jobs[0]["status"], "expired")
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)

    def test_delete_route_returns_json_cancel(self):
        job = self.post_job()
        status, payload = dispatch(
            self.svc, None, None, "DELETE",
            f"/api/platform/workspaces/{self.ws_id}/jobs/{job['id']}",
            {"X-User-Id": self.user_id}, b"")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["status"], "cancelled")


class TestMastersSync(R2Case):
    def test_sync_job_caches_masters_free_and_deduped(self):
        paired = self.pair()
        # Pairing already auto-queued a masters sync (critic R3), so a
        # manual request dedupes against it instead of stacking.
        self.assertEqual(paired["masters_sync"][0]["status"], "queued")
        out = self.svc.request_masters_sync(
            self.ws_id, "Acme Traders", self.user_id)
        self.assertTrue(out["deduped"])
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)
        again = self.svc.request_masters_sync(
            self.ws_id, "Acme Traders", self.user_id)
        self.assertTrue(again["deduped"])
        self.assertEqual(again["job"]["id"], out["job"]["id"])
        claimed = self.svc.claim_job(paired["agent_token"])
        self.assertEqual(claimed["envelope"]["job_type"], "tally.masters")
        self.svc.complete_job(
            paired["agent_token"], out["job"]["id"],
            {"company_id": "Acme Traders",
             "masters": ["State Bank of India", "Cash", "Cash"],
             "count": 2})
        cache = self.svc.get_masters_cache(self.ws_id, "Acme Traders")
        self.assertEqual(cache["masters"], ["Cash", "State Bank of India"])
        self.assertEqual(cache["count"], 2)
        self.assertTrue(cache["synced_at"])
        status, payload = dispatch(
            self.svc, None, None, "GET",
            f"/api/platform/workspaces/{self.ws_id}/masters",
            {"X-User-Id": self.user_id}, b"")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["masters"][0]["count"], 2)


class FakeTally:
    def __init__(self):
        self.created = []
        self.posted = []

    def is_connected(self, timeout=2):
        return True

    def list_open_companies(self):
        return [{"name": "Acme Traders"}]

    def fetch_master_ledgers(self):
        return ["Cash", "State Bank of India"]

    def create_ledger(self, name, parent_group="Sundry Creditors"):
        self.created.append(name)
        return {"status": "SUCCESS"}

    def post_voucher(self, voucher, is_optional=True):
        self.posted.append(voucher)
        return {"status": "SUCCESS", "message": "ok"}


class TestExecutorAutoCreateDefaultOff(unittest.TestCase):
    def envelope(self, payload):
        return {"job_type": "tally.post_voucher",
                "company_id": "Acme Traders",
                "idempotency_key": "k1", "payload": payload}

    def voucher(self, ledger="New Party"):
        return {"date": "20260401", "voucher_type": "Payment",
                "party_ledger": ledger,
                "entries": [{"ledger": ledger, "amount": -100},
                            {"ledger": "cash", "amount": 100}]}

    def test_default_off_creates_nothing_and_maps_existing_name(self):
        fake = FakeTally()
        ex = make_tally_executor(client_factory=lambda company=None: fake)
        out = ex(self.envelope({"voucher": self.voucher()}))
        self.assertTrue(out["ok"])
        self.assertEqual(fake.created, [])
        # 'cash' mapped to existing exact 'Cash', no twin created.
        ledgers = [e["ledger"] for e in fake.posted[0]["entries"]]
        self.assertIn("Cash", ledgers)

    def test_explicit_on_creates_only_genuinely_new(self):
        fake = FakeTally()
        ex = make_tally_executor(client_factory=lambda company=None: fake)
        ex(self.envelope({"voucher": self.voucher(),
                          "auto_create_masters": True}))
        self.assertEqual(fake.created, ["New Party"])


class TestEconomicsAndSurface(R2Case):
    def test_catalog_parse_included_payments_not_live_support(self):
        cat = billing.catalog()
        self.assertFalse(cat["payments_live"])
        self.assertIn("Parsing and review are included",
                      cat["credit_definition"])
        self.assertIn("support", cat)
        out = self.svc.checkout(self.ws_id, self.user_id, "pack-500")
        self.assertEqual(out["status"], "payments_not_live")
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)

    def test_plural_credit_message(self):
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(self.ws_id, self.user_id, 101)
        self.assertIn("101 credits", ctx.exception.message)
        # Drain to zero, then a 1-credit need reads '1 credit'.
        self.svc.charge_usage(self.ws_id, "push", credits=100,
                              idempotency_key="drain",
                              user_id=self.user_id)
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(self.ws_id, self.user_id, 1)
        self.assertIn("needs 1 credit;", ctx.exception.message)
        # Zero balance never blocks included work (0 credits).
        self.svc.require_access(self.ws_id, self.user_id, 0, write=True)

    def test_static_contracts(self):
        html = (ROOT / "web/static/index.html").read_text()
        js = (ROOT / "web/static/js/app.js").read_text()
        css = (ROOT / "web/static/css/style.css").read_text()
        self.assertIn('id="zeroCreditsBanner"', html)
        self.assertIn("Out of credits — posting is paused, parsing still works", html)
        self.assertIn('href="/privacy"', html)
        self.assertIn('href="/terms"', html)
        self.assertIn('href="/support"', html)
        self.assertNotIn('id="checkAutoCreateMasters" checked', html)
        self.assertIn("off by default", html)
        for needle in ("loadCreditLedger", "Credit ledger",
                       "data-cancel-job", "Sync masters from Tally",
                       "loadMastersStatus", "Asia/Kolkata",
                       "parsing is included", "device_id"):
            self.assertIn(needle, js)
        self.assertNotIn("1 credit per document parse", js + html)
        self.assertIn("min-height:44px", css)
        self.assertIn(".toast-container{bottom:118px", css)
        for page in ("privacy.html", "terms.html", "support.html"):
            text = " ".join((ROOT / "web/static" / page).read_text().split())
            self.assertIn("placeholder", text.lower(), page)
            self.assertIn("Payments are not live", text, page)

    def test_bundle_one_click_and_tally_client(self):
        data = build_bundle("https://app.example.com")
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
        for needle in ("bridge-connector/install-connector.bat",
                       "bridge-connector/tally_client.py",
                       "bridge-connector/connector_agent/installer/install-connector.ps1",
                       "bridge-connector/connector_agent/installer/install-connector.bat"):
            self.assertIn(needle, names)
        ps1 = (ROOT / "connector_agent/installer/install-connector.ps1").read_text()
        for needle in (".venv-connector", "requests", "defusedxml",
                       "Startup", "Desktop", "UNSIGNED",
                       "install-connector"):
            self.assertIn(needle, ps1)
        info = bundle_info("https://app.example.com")
        self.assertFalse(info["signed"])


if __name__ == "__main__":
    unittest.main()
