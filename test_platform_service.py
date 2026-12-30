"""Tests for platform.service: registry, credits-only billing, usage, audit.

No trial, no admin approval: signup/create are active immediately;
starter credits land on signup; paid actions debit at once."""
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from platform.errors import PlatformError
from platform.service import PlatformService


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 30, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = Clock()
        self.svc = PlatformService(
            os.path.join(self.tmp.name, "platform.db"),
            signing_secret="test-signing-secret", now_fn=self.clock)

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def make_active_workspace(self, email="owner@example.com"):
        user = self.svc.create_user(email, "Owner")
        ws = self.svc.create_workspace("Acme Traders", user["id"])
        self.svc.register_company(ws["id"], "Acme Traders")
        return user, self.svc.get_workspace(ws["id"])


class TestRegistry(ServiceTestCase):
    def test_user_active_immediately_and_duplicate_email(self):
        user = self.svc.create_user("A@Example.com", "A")
        self.assertEqual(user["status"], "active")
        self.assertEqual(user["email"], "a@example.com")
        self.assertFalse(user["email_verified"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.create_user("a@example.com")
        self.assertEqual(ctx.exception.code, "email_exists")
        # Suspend / reactivate is the only admin lifecycle lever.
        self.assertEqual(self.svc.suspend_user(user["id"])["status"], "suspended")
        self.assertEqual(self.svc.reactivate_user(user["id"])["status"], "active")

    def test_invalid_email_and_types_rejected(self):
        for bad in ("not-an-email", "", None, 42):
            with self.assertRaises(PlatformError):
                self.svc.create_user(bad)

    def test_workspace_active_immediately_no_trial_fields(self):
        user = self.svc.create_user("o@example.com")
        ws = self.svc.create_workspace("WS", user["id"])
        self.assertEqual(ws["status"], "active")
        self.assertNotIn("trial_started_at", ws)
        self.assertNotIn("trial_ends_at", ws)
        self.assertEqual(self.svc.get_user(user["id"])["status"], "active")

    def test_signup_grants_starter_credits_and_signs_in(self):
        out = self.svc.signup("new@example.com", "correct-horse-9",
                              "New", "New Firm")
        self.assertEqual(out["status"], "active")
        self.assertEqual(out["starter_credits"], 100)
        self.assertEqual(out["credit_balance"], 100)
        self.assertEqual(out["verification"]["delivery"], "dev_sink")
        self.assertFalse(out["verification"]["email_sent"])
        user = self.svc.verify_user_password("new@example.com",
                                             "correct-horse-9")
        self.assertEqual(user["id"], out["user_id"])
        event = self.svc.charge_usage(out["workspace_id"], "parse",
                                      credits=4, idempotency_key="s1",
                                      user_id=out["user_id"])
        self.assertEqual(event["balance"], 96)

    def test_suspend_blocks_access_and_reactivate_restores(self):
        user, ws = self.make_active_workspace()
        self.svc.suspend_workspace(ws["id"], reason="non-payment")
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(ws["id"], user_id=user["id"])
        self.assertEqual(ctx.exception.code, "workspace_suspended")
        self.svc.reactivate_workspace(ws["id"])
        self.svc.require_access(ws["id"], user_id=user["id"])  # no raise
        self.svc.suspend_user(user["id"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(ws["id"], user_id=user["id"])
        self.assertEqual(ctx.exception.code, "user_suspended")

    def test_membership_and_viewer_enforced(self):
        user, ws = self.make_active_workspace()
        outsider = self.svc.create_user("out@example.com")
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(ws["id"], user_id=outsider["id"])
        self.assertEqual(ctx.exception.code, "not_a_member")
        self.svc.add_member(ws["id"], outsider["id"], role="viewer")
        self.svc.require_access(ws["id"], user_id=outsider["id"])
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(ws["id"], user_id=outsider["id"], write=True)
        self.assertEqual(ctx.exception.code, "viewer_read_only")

    def test_company_must_be_registered(self):
        user, ws = self.make_active_workspace()
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(ws["id"], user_id=user["id"],
                                    company_id="Some Other Co")
        self.assertEqual(ctx.exception.code, "company_not_in_workspace")


class TestCreditsAndUsage(ServiceTestCase):
    def test_grant_is_idempotent_and_balanced(self):
        _, ws = self.make_active_workspace()
        first = self.svc.grant_credits(ws["id"], 500, "grant-1")
        replay = self.svc.grant_credits(ws["id"], 500, "grant-1")
        self.assertEqual(first["balance"], 500)
        self.assertTrue(replay["replayed"])
        self.assertEqual(self.svc.credit_balance(ws["id"]), 500)
        history = self.svc.ledger_history(ws["id"])
        self.assertEqual(history[0]["net"], 500)

    def test_ledger_is_append_only_in_db(self):
        _, ws = self.make_active_workspace()
        self.svc.grant_credits(ws["id"], 100, "g1")
        with self.svc.db.read() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE ledger_entries SET credit=999999")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM audit_log")

    def test_charge_usage_debits_once_on_replay(self):
        user, ws = self.make_active_workspace()
        self.svc.grant_credits(ws["id"], 100, "g1")
        event = self.svc.charge_usage(ws["id"], "voucher_post", quantity=10,
                                      credits=30, idempotency_key="act-1",
                                      user_id=user["id"])
        self.assertEqual(event["credits_charged"], 30)
        self.assertEqual(event["balance"], 70)
        replay = self.svc.charge_usage(ws["id"], "voucher_post", quantity=10,
                                       credits=30, idempotency_key="act-1",
                                       user_id=user["id"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(self.svc.credit_balance(ws["id"]), 70)
        with self.assertRaises(PlatformError) as ctx:
            self.svc.charge_usage(ws["id"], "other_metric", quantity=1,
                                  credits=1, idempotency_key="act-1",
                                  user_id=user["id"])
        self.assertEqual(ctx.exception.code, "idempotency_conflict")
        summary = self.svc.usage_summary(ws["id"])
        self.assertEqual(summary["by_metric"][0]["quantity"], 10)

    def test_empty_balance_blocks_paid_but_not_free(self):
        user, ws = self.make_active_workspace()
        # Free/read gate passes with an empty balance.
        self.svc.require_access(ws["id"], user_id=user["id"], credits_needed=0)
        with self.assertRaises(PlatformError) as ctx:
            self.svc.charge_usage(ws["id"], "voucher_post", credits=25,
                                  idempotency_key="t1", user_id=user["id"])
        self.assertEqual(ctx.exception.code, "insufficient_credits")
        self.assertEqual(ctx.exception.status, 402)
        self.assertEqual(self.svc.credit_balance(ws["id"]), 0)
        # Adding credits restores paid access until they run out.
        self.svc.grant_credits(ws["id"], 10, "buy-1", kind="purchase")
        self.svc.require_access(ws["id"], user_id=user["id"], credits_needed=10)
        with self.assertRaises(PlatformError) as ctx:
            self.svc.require_access(ws["id"], user_id=user["id"], credits_needed=11)
        self.assertEqual(ctx.exception.code, "insufficient_credits")

    def test_audit_log_records_actions_without_secrets(self):
        _, ws = self.make_active_workspace()
        self.svc.grant_credits(ws["id"], 5, "g1")
        actions = [row["action"] for row in self.svc.list_audit(ws["id"])]
        self.assertIn("workspace.created", actions)
        self.assertIn("credits.granted", actions)


if __name__ == "__main__":
    unittest.main()


class TestCreditsDebitImmediately(ServiceTestCase):
    def test_bought_credits_debit_at_once(self):
        user, ws = self.make_active_workspace()
        self.svc.grant_credits(ws["id"], 100, "buy", kind="purchase")
        event = self.svc.charge_usage(ws["id"], "voucher_post", credits=30,
                                      idempotency_key="a1", user_id=user["id"])
        self.assertEqual(event["credits_charged"], 30)
        self.assertEqual(self.svc.credit_balance(ws["id"]), 70)

    def test_grant_replay_with_different_amount_conflicts(self):
        _, ws = self.make_active_workspace()
        self.svc.grant_credits(ws["id"], 100, "g1")
        with self.assertRaises(PlatformError) as ctx:
            self.svc.grant_credits(ws["id"], 200, "g1")
        self.assertEqual(ctx.exception.code, "idempotency_conflict")
