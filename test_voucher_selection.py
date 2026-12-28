"""Multi-select posting + Completed/Pending segregation (2026-12-27)."""
import unittest
from pathlib import Path

from voucher_selection import (
    eligibility_reasons, fingerprint, is_eligible, partition,
    selection_summary, voucher_amount,
)

ROOT = Path(__file__).parent
HTML = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
JS = (ROOT / "web/static/js/app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web/static/css/style.css").read_text(encoding="utf-8")
SERVER = (ROOT / "web/server.py").read_text(encoding="utf-8")


def v(amount=1000, **kw):
    base = {
        "voucher_type": "Payment", "reference": "REF-1",
        "entries": [{"ledger": "Rent A/c", "amount": -amount},
                    {"ledger": "HDFC Bank", "amount": amount}],
    }
    base.update(kw)
    return base


class TestGates(unittest.TestCase):
    def test_ready_voucher_eligible(self):
        self.assertTrue(is_eligible(v()))
        self.assertEqual(voucher_amount(v(1500)), 1500)

    def test_unbalanced_and_missing_ledger_blocked(self):
        bad = v(); bad["entries"][1]["amount"] = 900
        self.assertIn("do not balance", " ".join(eligibility_reasons(bad)))
        miss = v(); miss["entries"][0]["ledger"] = " "
        self.assertIn("Missing ledger", " ".join(eligibility_reasons(miss)))

    def test_low_confidence_blocked_bulk_and_single(self):
        self.assertFalse(is_eligible(v(confidence=60), bulk=True))
        self.assertFalse(is_eligible(v(confidence=0.6), bulk=False))
        self.assertTrue(is_eligible(v(confidence=75), bulk=True))

    def test_llm_draft_bulk_ineligible_but_individual_ok(self):
        draft = v(bulk_eligible=False,
                  bulk_exclusion_reason="LLM-parsed draft — review individually")
        self.assertFalse(is_eligible(draft, bulk=True))
        self.assertTrue(is_eligible(draft, bulk=False))

    def test_zero_amount_blocked(self):
        self.assertFalse(is_eligible(v(0)))

    def test_server_duplicate_recheck_and_override_binding(self):
        posted = v(5000, date="20260401", party_ledger="Rent A/c")
        fp = fingerprint(posted, "Test Co")
        dup = v(5000, date="2026-04-01", party_ledger="Rent A/c")
        self.assertFalse(is_eligible(dup) and not eligibility_reasons(
            dup, completed_fingerprints=[fp], company="Test Co"))
        ok = dict(dup, _duplicateOverrideFp=fp)
        self.assertEqual(eligibility_reasons(
            ok, completed_fingerprints=[fp], company="Test Co"), [])
        moved = dict(ok, date="20260402")
        # override bound to old fingerprint does not carry
        self.assertTrue(eligibility_reasons(
            dict(moved, _duplicateOverrideFp=fp),
            completed_fingerprints=[fingerprint(moved, "Test Co")],
            company="Test Co"))

    def test_compliance_error_and_completed_blocked(self):
        self.assertFalse(is_eligible(v(compliance_flags=[
            {"severity": "error", "message": "GSTIN missing"}])))
        self.assertFalse(is_eligible(v(_pushStatus="SUCCESS")))


class TestSegregation(unittest.TestCase):
    def test_partition_and_summary(self):
        vouchers = [v(1000, _selected=True), v(2000, _selected=True),
                    v(500, confidence=50, _selected=True),
                    v(3000, _pushStatus="SUCCESS", _selected=True)]
        parts = partition(vouchers)
        self.assertEqual(len(parts["pending"]), 3)
        self.assertEqual(len(parts["completed"]), 1)
        s = selection_summary(vouchers)
        self.assertEqual(s["selected_count"], 2)       # low-conf excluded
        self.assertEqual(s["selected_total"], 3000)
        self.assertEqual(s["needs_review_count"], 1)
        self.assertEqual(s["completed_count"], 1)

    def test_partial_failure_keeps_failed_pending(self):
        # Simulate the client mapping: success -> Completed, failed/skipped stay.
        vouchers = [v(_selected=True), v(_selected=True), v(confidence=40)]
        results = [{"client_index": 0, "status": "SUCCESS"},
                   {"client_index": 1, "status": "FAILED"},
                   {"client_index": 2, "status": "SKIPPED"}]
        for r in results:
            if r["status"] == "SUCCESS":
                vouchers[r["client_index"]]["_pushStatus"] = "SUCCESS"
                vouchers[r["client_index"]]["_selected"] = False
            else:
                vouchers[r["client_index"]]["_pushStatus"] = "FAILED"
        parts = partition(vouchers)
        self.assertEqual(len(parts["completed"]), 1)
        self.assertEqual(len(parts["pending"]), 2)


class TestServerEnforcement(unittest.TestCase):
    def test_push_rechecks_gates_and_skips(self):
        self.assertIn("eligibility_reasons(v, bulk=bulk_selected, completed_fingerprints", SERVER)
        self.assertIn('"status": "SKIPPED"', SERVER)
        self.assertIn('"posted_at"', SERVER)
        self.assertIn('"client_index"', SERVER)


class TestUI(unittest.TestCase):
    def test_tabs_and_selection_bar(self):
        for token in ('id="tabPending"', 'id="tabCompleted"',
                      'id="checkSelectAllReady"', 'id="selectionSummary"',
                      "Post selected to Tally", 'id="confirmPostModal"',
                      'id="btnConfirmPostYes"'):
            self.assertIn(token, HTML)

    def test_js_selection_and_readonly_completed(self):
        for token in ("isReadyVoucher", "updateSelectionUI", "bulk_selected: true",
                      "completed-card", "Nothing completed yet",
                      "All caught up", "_postedAt", "_confidence",
                      "_duplicateOfCompleted", "Nothing was posted",
                      "Select all ready (visible"):
            self.assertIn(token, JS)

    def test_touch_targets_and_mobile_stack(self):
        self.assertIn(".voucher-select{display:inline-flex", CSS)
        self.assertIn("min-width:44px;min-height:44px", CSS)
        self.assertIn(".voucher-status-tab{min-height:44px", CSS)


if __name__ == "__main__":
    unittest.main()
