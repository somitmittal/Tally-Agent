"""Critic R3 regressions: missing-ledger modal/badge, auto masters
sync on pair + live panel, ledger labels/IST, sanitised refund memo,
faster retry with user message, 16px inputs / 44px checkbox targets,
connector viewport, home empty state, concrete Firm allowance,
clearer support/operator placeholders.

Payments, unsigned connector and SOC/ISO remain honest gaps — asserted
as such, never faked.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = Path(__file__).resolve().parent

from connector_agent.tally_executor import make_tally_executor
from connector_agent.agent import JobExecutionError
from platform import billing
from platform.service import PlatformService, user_safe_error


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


class R3Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.svc = PlatformService(
            os.path.join(self.tmp.name, "platform.db"),
            signing_secret="test-secret", now_fn=self.clock)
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


class TestAutoMastersSyncOnPair(R3Case):
    def test_pair_queues_free_sync_and_caches(self):
        paired = self.pair()
        self.assertEqual(paired["masters_sync"][0]["status"], "queued")
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)
        cache = self.svc.get_masters_cache(self.ws_id, "Acme Traders")
        self.assertTrue(cache["pending_sync"])
        self.assertTrue(cache["stale"])
        # Manual sync dedupes against the auto job.
        out = self.svc.request_masters_sync(
            self.ws_id, "Acme Traders", self.user_id)
        self.assertTrue(out["deduped"])
        claimed = self.svc.claim_job(paired["agent_token"])
        self.assertEqual(claimed["envelope"]["job_type"], "tally.masters")
        self.svc.complete_job(
            paired["agent_token"], claimed["envelope"]["job_id"],
            {"company_id": "Acme Traders",
             "masters": ["Cash", "Axis Bank"], "count": 2})
        cache = self.svc.get_masters_cache(self.ws_id, "Acme Traders")
        self.assertEqual(cache["count"], 2)
        self.assertFalse(cache["pending_sync"])
        self.assertFalse(cache["stale"])

    def test_posting_not_delayed_by_sync_and_repair_fresh_skip(self):
        paired = self.pair()
        job = self.post_job()
        claimed = self.svc.claim_job(paired["agent_token"])
        # User posting claims before the auto masters sync.
        self.assertEqual(claimed["envelope"]["job_id"], job["id"])
        self.svc.complete_job(paired["agent_token"], job["id"],
                              {"ok": True})
        claimed = self.svc.claim_job(paired["agent_token"])
        self.assertEqual(claimed["envelope"]["job_type"], "tally.masters")
        self.svc.complete_job(
            paired["agent_token"], claimed["envelope"]["job_id"],
            {"company_id": "Acme Traders", "masters": ["Cash"],
             "count": 1})
        # Re-pair with a fresh (<24h) cache: no redundant sync.
        again = self.pair()
        self.assertEqual(again["masters_sync"][0]["status"], "fresh")
        # After 25h the cache is stale and re-pair re-queues sync.
        self.clock.advance(hours=25)
        cache = self.svc.get_masters_cache(self.ws_id, "Acme Traders")
        self.assertTrue(cache["stale"])
        third = self.pair()
        self.assertEqual(third["masters_sync"][0]["status"], "queued")


class TestLedgerLabelsAndRefundSanitise(R3Case):
    def test_hold_label_never_posted_and_cancel_refund(self):
        job = self.post_job()
        rows = self.svc.ledger_history(self.ws_id)
        usage = [r for r in rows if r["kind"] == "usage"][0]
        self.assertEqual(usage["label"], "Posting hold — voucher queued")
        self.assertNotIn("Posted voucher", usage["label"])
        self.assertIn("held when the voucher was queued",
                      usage["display_memo"])
        self.svc.cancel_job(self.ws_id, job["id"], self.user_id)
        rows = self.svc.ledger_history(self.ws_id)
        refund = [r for r in rows if r["kind"] == "refund"][0]
        self.assertEqual(refund["label"], "Refund — voucher did not post")
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)

    def test_technical_failure_memo_sanitised(self):
        paired = self.pair()
        # Drain auto masters sync so the post job claims next.
        claimed = self.svc.claim_job(paired["agent_token"])
        self.svc.complete_job(
            paired["agent_token"], claimed["envelope"]["job_id"],
            {"company_id": "Acme Traders", "masters": ["Cash"],
             "count": 1})
        job = self.post_job()
        self.svc.claim_job(paired["agent_token"])
        tech = ("Cannot connect to Tally at http://127.0.0.1:19098. "
                "Ensure Tally is running and XML Server is enabled "
                "on port 9000.")
        failed = self.svc.fail_job(paired["agent_token"], job["id"],
                                   tech, retryable=False)
        self.assertEqual(failed["status"], "failed")
        for leak in ("127.0.0.1", "19098", "XML Server", "port 9000",
                     "http"):
            self.assertNotIn(leak, failed["error"])
            for row in self.svc.ledger_history(self.ws_id):
                self.assertNotIn(leak, row["memo"])
                self.assertNotIn(leak, row["display_memo"])
        self.assertIn("not reachable on the connector PC",
                      failed["error"])
        self.assertIn("auto-refunded", failed["error"])
        self.assertEqual(self.svc.credit_balance(self.ws_id), 100)

    def test_user_safe_error(self):
        self.assertIn("not reachable", user_safe_error(
            "Connection refused localhost:9000"))
        self.assertEqual(user_safe_error(""), 
                         "Posting did not complete. Nothing was posted.")
        self.assertIn("Ledger 'New Party' could not be created",
                      user_safe_error(
                          "Ledger 'New Party' could not be created "
                          "in Tally"))


class TestFasterRetry(R3Case):
    def test_default_backoff_5_then_10_with_user_message(self):
        paired = self.pair()
        claimed = self.svc.claim_job(paired["agent_token"])
        self.svc.complete_job(
            paired["agent_token"], claimed["envelope"]["job_id"],
            {"company_id": "Acme Traders", "masters": ["Cash"],
             "count": 1})
        job = self.post_job()
        self.svc.claim_job(paired["agent_token"])
        failed = self.svc.fail_job(paired["agent_token"], job["id"],
                                   "Cannot connect to Tally",
                                   retryable=True)
        self.assertEqual(failed["status"], "queued")
        available = datetime.fromisoformat(failed["available_at"])
        self.assertEqual((available - self.clock.now).total_seconds(), 5)
        self.assertIn("Retrying automatically in 5 seconds",
                      failed["error"])
        self.assertIn("refunded if posting still fails", failed["error"])
        self.clock.advance(seconds=5)
        self.svc.claim_job(paired["agent_token"])
        failed = self.svc.fail_job(paired["agent_token"], job["id"],
                                   "Cannot connect to Tally",
                                   retryable=True)
        available = datetime.fromisoformat(failed["available_at"])
        self.assertEqual((available - self.clock.now).total_seconds(), 10)


class FakeDownTally:
    def is_connected(self, timeout=2):
        return False

    def list_open_companies(self):
        return []

    def fetch_master_ledgers(self):
        return []

    def create_ledger(self, name, parent_group="Sundry Creditors"):
        return {"status": "FAILED", "message": "no"}

    def post_voucher(self, voucher, is_optional=True):
        return {"status": "FAILED",
                "message": "Cannot connect to Tally at "
                           "http://127.0.0.1:9000 XML Server port 9000"}


class TestExecutorUserMessage(unittest.TestCase):
    def test_tally_down_message_has_no_technical_leak(self):
        ex = make_tally_executor(
            client_factory=lambda company=None: FakeDownTally())
        envelope = {"job_type": "tally.post_voucher",
                    "company_id": "Acme Traders",
                    "idempotency_key": "k1",
                    "payload": {"voucher": {
                        "date": "20260401", "voucher_type": "Payment",
                        "party_ledger": "Cash",
                        "entries": [{"ledger": "Rent", "amount": -100},
                                    {"ledger": "Cash", "amount": 100}]}}}
        with self.assertRaises(JobExecutionError) as ctx:
            ex(envelope)
        self.assertTrue(ctx.exception.retryable)
        for leak in ("127.0.0.1", "XML Server", "port 9000", "http"):
            self.assertNotIn(leak, str(ctx.exception))


class TestFirmAllowanceAndPlaceholders(unittest.TestCase):
    def test_firm_allowance_concrete_no_tbc(self):
        cat = billing.catalog()
        firm = [p for p in cat["plans"] if p["id"] == "firm"][0]
        self.assertEqual(firm["credits_per_month"], 2000)
        self.assertEqual(firm["credits"], 24000)
        self.assertEqual(firm["price_inr"], 7000)
        self.assertIn("24,000 credits granted upfront", firm["blurb"])
        self.assertNotIn("TBC", str(cat))
        self.assertFalse(cat["payments_live"])

    def test_operator_placeholder_checklist_and_env(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            op = billing.operator_contact()
            self.assertFalse(op["published"])
            self.assertEqual(op["missing"], [
                "operator legal name", "registered address",
                "grievance/support email"])
            self.assertIn("SOC 1/2", op["note"])
            support = billing.support_contact()
            self.assertFalse(support["published"])
            self.assertIn("NO human support channel", support["note"])
        env = {"OPERATOR_NAME": "Example Legal Entity",
               "OPERATOR_ADDRESS": "1 Example Road, Pune 411001",
               "GRIEVANCE_EMAIL": "grievance@example.invalid"}
        with mock.patch.dict(os.environ, env, clear=True):
            op = billing.operator_contact()
            self.assertTrue(op["published"])
            self.assertEqual(op["missing"], [])


class TestStaticContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "web/static/index.html").read_text()
        cls.js = (ROOT / "web/static/js/app.js").read_text()
        cls.css = (ROOT / "web/static/css/style.css").read_text()

    def test_missing_ledger_modal_and_badge(self):
        for needle in ("confirmAutoCreateMasters", "voucherBadge",
                       "Ready — new ", "voucherMissingLedgers",
                       "Create ", "for this batch",
                       "confirmSyncMastersFirst",
                       "Ledger not in Tally yet"):
            self.assertIn(needle, self.js)
        self.assertNotIn("voucher(s)", self.js)
        self.assertNotIn("credit(s)", self.js)

    def test_auto_sync_live_panel_and_ist(self):
        for needle in ("startAccountPanelLiveRefresh",
                       "masters sync runs automatically",
                       "Asia/Kolkata", "IST",
                       "Posting hold — voucher queued",
                       "When (IST)"):
            self.assertIn(needle, self.js)
        self.assertNotIn("'Posted voucher'", self.js)

    def test_inputs_16_and_checkbox_44_targets(self):
        self.assertIn("font-size:16px", self.css)
        self.assertIn('label:has(> input[type="checkbox"])', self.css)
        self.assertIn("min-height:44px;min-width:44px", self.css)
        self.assertIn(".vcard-ledger-badge", self.css)

    def test_home_empty_state(self):
        self.assertIn("No client data yet", self.js)
        self.assertIn("tb-hero-amount-empty", self.js)
        self.assertIn("isEmptyHome", self.js)
        self.assertNotIn("'Not started'", self.js)

    def test_pricing_and_pages(self):
        # Pricing removed from front page; terms/internal plans unchanged.
        self.assertNotIn("Pricing — credits only", self.html)
        self.assertNotIn("24,000 credits upfront for the year",
                         self.html)
        self.assertNotIn("TBC", self.html)
        connector = (ROOT / "web/static/connector.html").read_text()
        self.assertIn('name="viewport"', connector)
        self.assertIn("overflow-x-hidden", connector)
        self.assertIn("wrap-anywhere", connector)
        self.assertIn("masters sync runs", connector)
        self.assertIn("unsigned", connector.lower())
        support = (ROOT / "web/static/support.html").read_text()
        self.assertIn("no\nhuman support channel", support)
        self.assertIn('id="operatorContact"', support)
        privacy = (ROOT / "web/static/privacy.html").read_text()
        self.assertIn("No\nSOC 1, SOC 2 or ISO 27001", privacy)
        terms = (ROOT / "web/static/terms.html").read_text()
        self.assertIn("24,000 credits upfront", terms)
        for page in (support, privacy, terms):
            self.assertIn("Payments are not live", page)
            self.assertIn("placeholder", page.lower())


if __name__ == "__main__":
    unittest.main()
