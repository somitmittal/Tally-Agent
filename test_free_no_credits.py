"""Absolutely free: no credits gating, charges, grants or checkout."""
import tempfile
import unittest
from pathlib import Path

from platform import billing
from platform.service import PlatformService


class FreeNoCreditsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = PlatformService(Path(self.tmp.name) / "p.db")
        self.signup = self.svc.signup("free@example.com", "password-12345",
                                      "Free User", "Free WS")
        self.ws = self.signup["workspace_id"]
        self.user = self.signup["user_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_signup_free_no_starter_credits(self):
        self.assertEqual(self.signup["starter_credits"], 0)
        self.assertIn("absolutely free", self.signup["message"].lower())

    def test_posting_never_blocked_or_charged(self):
        # Even asking for many credits cannot block or charge.
        ws = self.svc.require_access(self.ws, self.user, 9999, write=True)
        self.assertEqual(ws["credit_balance"], 0)
        out = self.svc.charge_usage(self.ws, "push", quantity=5, credits=5,
                                    idempotency_key="free-1",
                                    user_id=self.user)
        self.assertEqual(out["credits_charged"], 0)
        self.assertEqual(out["balance"], 0)

    def test_grant_is_noop_and_catalog_free(self):
        out = self.svc.grant_credits(self.ws, 500, "g1")
        self.assertEqual(out["balance"], 0)
        cat = billing.catalog()
        self.assertFalse(cat["payments_live"])
        self.assertEqual(cat["credit_packs"], [])
        self.assertEqual(cat["plans"][0]["price_inr"], 0)
        self.assertIn("absolutely free", cat["note"].lower())
        attempt = billing.checkout_attempt("free")
        self.assertEqual(attempt["status"], "already_free")

    def test_suspend_still_works(self):
        self.svc.suspend_workspace(self.ws, "test")
        with self.assertRaises(Exception):
            self.svc.require_access(self.ws, self.user, 0, write=True)


if __name__ == "__main__":
    unittest.main()


class FrontendDefinednessTest(unittest.TestCase):
    def test_account_panel_helpers_defined(self):
        js = (Path(__file__).parent / "web/static/js/app.js").read_text()
        for name in ("closeAccountPanel", "connectorStatusText",
                     "startAccountPanelLiveRefresh"):
            self.assertIn(f"function {name}(", js, name)
        for stale in ("Out of credits", "Buy credits", "starter credits",
                      "credit refunded", "auto-refunded"):
            self.assertNotIn(stale, js, stale)
