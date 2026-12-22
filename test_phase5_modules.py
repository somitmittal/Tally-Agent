#!/usr/bin/env python3
"""Phase 5 balance-sheet close / audit-readiness tests (synthetic)."""
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

os.environ["TALLYBRIDGE_PHASE5_STATE"] = str(
    Path(tempfile.mkdtemp()) / "phase5_state.json")

import close_audit as ca  # noqa: E402

AS_OF = date(2026, 12, 21)


def ws(**kw):
    base = {"client": "Test Co (Demo)", "fy": "2026-27",
            "entity_type": "private_company"}
    base.update(kw)
    return base


class TestRegimeAndMapping(unittest.TestCase):
    def test_regime_transition_labels(self):
        new = ca.regime_for(2026)
        self.assertIn("2025", new["act"])
        self.assertEqual(new["audit_form"], "Form 26")
        self.assertEqual(new["msme_section"], "37(2)(g)")
        old = ca.regime_for(2025)
        self.assertIn("1961", old["act"])
        self.assertEqual(old["audit_form"], "Form 3CD")
        self.assertEqual(old["msme_section"], "43B(h)")

    def test_mapping_by_group_keywords_and_explicit(self):
        cases = [
            ({"ledger": "Equity share capital", "group": "Capital Account"},
             "capital"),
            ({"ledger": "General reserve", "group": "Reserves & Surplus"},
             "reserves"),
            ({"ledger": "HDFC term loan", "group": "Secured Loans"},
             "borrowings"),
            ({"ledger": "Plant and machinery", "group": "Fixed Assets"},
             "fixed_assets"),
            ({"ledger": "Closing stock", "group": "Stock-in-Hand"},
             "inventory"),
            ({"ledger": "Sundry debtors", "group": "Sundry Debtors"},
             "receivables"),
            ({"ledger": "Sundry creditors", "group": "Sundry Creditors"},
             "payables"),
            ({"ledger": "HDFC bank account", "group": "Bank Accounts"},
             "cash_bank"),
            ({"ledger": "GST payable", "group": "Duties & Taxes"},
             "statutory_dues"),
            ({"ledger": "Provision for gratuity", "group": "Provisions"},
             "provisions"),
            ({"ledger": "Director current account",
              "group": "Current Assets", "schedule": "related_party"},
             "related_party"),
            ({"ledger": "Bank guarantee", "group": "Contingent"},
             "contingent"),
            ({"ledger": "Sales", "group": "Sales Accounts"}, "revenue"),
            ({"ledger": "Rent expense", "group": "Indirect Expenses"},
             "expenses"),
            ({"ledger": "Suspense account", "group": "Suspense"},
             "suspense"),
            ({"ledger": "Old clearing account", "group": "Miscellaneous"},
             "unmapped"),
        ]
        for row, expected in cases:
            self.assertEqual(ca.map_schedule(row), expected, row)

    def test_tb_flags_variance_abnormal_suspense(self):
        out = ca.evaluate_dataset(ws(trial_balance=[
            {"ledger": "Sundry debtors", "group": "Sundry Debtors",
             "debit": 2000000, "credit": 0, "prior_debit": 1000000},
            {"ledger": "Sundry creditors", "group": "Sundry Creditors",
             "debit": 500000, "credit": 0},  # abnormal debit
            {"ledger": "Suspense account", "group": "Suspense",
             "debit": 100000, "credit": 0, "age_days": 200},
            {"ledger": "Odd ledger", "group": "Misc", "debit": -5000,
             "credit": 0},
            {"ledger": "Sales", "group": "Sales Accounts", "debit": 0,
             "credit": 2595000},
        ]), as_of=AS_OF)
        rows = {r["ledger"]: r for r in out["trial_balance"]["rows"]}
        self.assertIn("prior_variance", rows["Sundry debtors"]["flags"])
        self.assertEqual(rows["Sundry debtors"]["variance_pct"], 100.0)
        self.assertIn("abnormal_debit_balance",
                      rows["Sundry creditors"]["flags"])
        self.assertIn("suspense_ageing", rows["Suspense account"]["flags"])
        self.assertIn("negative_debit", rows["Odd ledger"]["flags"])
        self.assertIn("unmapped", rows["Odd ledger"]["flags"])
        self.assertEqual(out["summary"]["tb_difference"], 0)
        self.assertEqual(out["summary"]["suspense_amount"], 100000)
        self.assertTrue(out["readiness"]["blocked"])

    def test_tb_difference_blocks(self):
        out = ca.evaluate_dataset(ws(trial_balance=[
            {"ledger": "Cash in hand", "group": "Cash-in-Hand",
             "debit": 100000, "credit": 0}]), as_of=AS_OF)
        self.assertEqual(out["summary"]["tb_difference"], 100000)
        self.assertTrue(any("difference" in b
                            for b in out["readiness"]["blockers"]))

    def test_twelve_schedules_with_evidence_defaults(self):
        out = ca.evaluate_dataset(ws(), as_of=AS_OF)
        self.assertEqual(len(out["schedules"]), 12)
        self.assertEqual([s["key"] for s in out["schedules"]],
                         list(ca.SCHEDULE_KEYS))
        for schedule in out["schedules"]:
            self.assertGreaterEqual(schedule["evidence_total"], 3)
            self.assertEqual(schedule["readiness_pct"], 0)
        self.assertEqual(len(out["readiness"]["checklist"]), 12)
        self.assertEqual(len(out["clauses"]), len(ca.CLAUSE_DEFS))


class TestMsmeScreening(unittest.TestCase):
    def evaluate(self, rows, **kw):
        return ca.evaluate_dataset(ws(msme_payables=rows, **kw),
                                   as_of=AS_OF)["msme"]

    def test_due_date_agreed_capped_at_45(self):
        row = self.evaluate([{
            "vendor": "Micro (Demo)", "category": "micro",
            "udyam": "UDYAM-X", "activity": "manufacturer",
            "invoice_date": "2026-09-01", "acceptance_date": "2026-09-03",
            "agreed_days": 60, "amount": 850000}])["rows"][0]
        self.assertEqual(row["due_date"], "2026-10-18")  # +45, not +60
        self.assertIn("agreement_capped_at_45_days", row["flags"])
        self.assertEqual(row["state"], "overdue_unpaid")
        self.assertEqual(row["disallowance_screening"], 850000)

    def test_no_agreement_defaults_to_15_days(self):
        row = self.evaluate([{
            "vendor": "Micro (Demo)", "category": "micro",
            "udyam": "UDYAM-X", "activity": "service",
            "invoice_date": "2026-12-01", "acceptance_date": "2026-12-02",
            "agreed_days": None, "amount": 100000}])["rows"][0]
        self.assertEqual(row["due_date"], "2026-12-17")

    def test_paid_late_in_year_not_disallowed(self):
        row = self.evaluate([{
            "vendor": "Small (Demo)", "category": "small",
            "udyam": "UDYAM-X", "activity": "service",
            "invoice_date": "2026-08-01", "acceptance_date": "2026-08-02",
            "agreed_days": 15, "amount": 600000,
            "paid_date": "2026-09-10", "paid_amount": 600000}])["rows"][0]
        self.assertEqual(row["state"], "paid_late")
        self.assertEqual(row["disallowance_screening"], 0)

    def test_paid_after_fy_end_still_screened(self):
        out = ca.evaluate_dataset(ws(fy="2025-26", msme_payables=[{
            "vendor": "Small (Demo)", "category": "small",
            "udyam": "UDYAM-X", "activity": "manufacturer",
            "invoice_date": "2026-02-01", "acceptance_date": "2026-02-02",
            "agreed_days": 30, "amount": 400000,
            "paid_date": "2026-04-20", "paid_amount": 400000}]),
            as_of=date(2026, 5, 1))
        row = out["msme"]["rows"][0]
        self.assertEqual(row["disallowance_screening"], 400000)
        self.assertIn("43B(h)", row["section"])

    def test_partial_payment_screens_remainder_only(self):
        row = self.evaluate([{
            "vendor": "Small (Demo)", "category": "small",
            "udyam": "UDYAM-X", "activity": "manufacturer",
            "invoice_date": "2026-10-01", "acceptance_date": "2026-10-02",
            "agreed_days": 30, "amount": 700000,
            "paid_date": "2026-11-20", "paid_amount": 300000}])["rows"][0]
        self.assertEqual(row["state"], "partially_paid_overdue")
        self.assertEqual(row["unpaid_amount"], 400000)
        self.assertEqual(row["disallowance_screening"], 400000)

    def test_medium_trader_unknown_flagged_not_counted(self):
        rows = self.evaluate([
            {"vendor": "Medium (Demo)", "category": "medium",
             "activity": "manufacturer", "invoice_date": "2026-09-01",
             "acceptance_date": "2026-09-02", "agreed_days": 30,
             "amount": 900000},
            {"vendor": "Trader (Demo)", "category": "small",
             "udyam": "UDYAM-X", "activity": "trader",
             "invoice_date": "2026-09-01",
             "acceptance_date": "2026-09-02", "agreed_days": 30,
             "amount": 400000},
            {"vendor": "Unknown (Demo)", "category": "unknown",
             "activity": "unknown", "invoice_date": "2026-09-01",
             "amount": 250000},
        ])["rows"]
        self.assertTrue(all(r["disallowance_screening"] == 0 for r in rows))
        self.assertIn("medium_enterprise_outside_screening", rows[0]["flags"])
        self.assertIn("trader_activity_outside_screening", rows[1]["flags"])
        self.assertEqual(rows[2]["state"], "verify_category")
        self.assertIn("msme_category_unverified", rows[2]["flags"])

    def test_interest_needs_bank_rate_and_is_labelled(self):
        base = {"vendor": "Micro (Demo)", "category": "micro",
                "udyam": "UDYAM-X", "activity": "manufacturer",
                "invoice_date": "2026-09-01",
                "acceptance_date": "2026-09-03", "agreed_days": 45,
                "amount": 850000}
        without = self.evaluate([base])["rows"][0]
        self.assertIsNone(without["interest_screening"])
        self.assertIn("bank_rate_pct", without["interest_basis"])
        with_rate = self.evaluate([base], bank_rate_pct=5.5)["rows"][0]
        self.assertGreater(with_rate["interest_screening"], 0)
        self.assertIn("3 x supplied bank rate", with_rate["interest_basis"])


class TestConfirmationsAllocationsPbc(unittest.TestCase):
    def test_confirmation_states_difference_and_draft(self):
        out = ca.evaluate_dataset(ws(confirmations=[
            {"party": "Bank (Demo)", "type": "bank", "balance": 100000,
             "confirmed_balance": 100000, "status": "received_agreed",
             "sent_date": "2026-12-01", "received_date": "2026-12-08"},
            {"party": "Lender (Demo)", "type": "borrowings",
             "balance": 4200000, "confirmed_balance": 4350000,
             "status": "received_difference", "sent_date": "2026-12-01",
             "received_date": "2026-12-12"},
            {"party": "Customer (Demo)", "type": "receivables",
             "balance": 500000, "status": "no_reply",
             "sent_date": "2026-11-20"},
            {"party": "Promoter (Demo)", "type": "related_party",
             "balance": 200000, "status": "not_sent"},
        ]), as_of=AS_OF)["confirmations"]
        states = [r["state"] for r in out["rows"]]
        self.assertEqual(states, ["received_agreed",
                                  "received_difference", "no_reply",
                                  "not_sent"])
        self.assertEqual(out["rows"][1]["difference"], 150000)
        self.assertIsNone(out["rows"][0]["draft"])
        self.assertIn("Draft only", out["rows"][3]["draft"])
        self.assertEqual(out["summary"]["open"], 3)
        self.assertEqual(out["summary"]["difference_amount"], 150000)

    def test_allocation_reference_exact_and_fifo(self):
        out = ca.evaluate_dataset(ws(allocations=[
            {"id": "a1", "party": "Alpha (Demo)", "type": "receipt",
             "amount": 450000, "date": "2026-12-18",
             "reference": "NEFT INV-101", "status": "open",
             "bills": [{"bill": "INV-101", "amount": 450000,
                        "due_date": "2026-11-30"},
                       {"bill": "INV-118", "amount": 300000,
                        "due_date": "2026-12-31"}]},
            {"id": "a2", "party": "Gamma (Demo)", "type": "receipt",
             "amount": 275000, "date": "2026-12-19",
             "reference": "on account", "status": "open",
             "bills": [{"bill": "INV-201", "amount": 150000,
                        "due_date": "2026-10-31"},
                       {"bill": "INV-215", "amount": 200000,
                        "due_date": "2026-11-30"}]},
            {"id": "a3", "party": "Delta (Demo)", "type": "receipt",
             "amount": 999999, "date": "2026-12-19", "status": "open",
             "bills": [{"bill": "INV-301", "amount": 100000,
                        "due_date": "2026-11-15"}]},
        ]), as_of=AS_OF)["allocations"]
        ref, fifo, excess = out["rows"]
        self.assertEqual(ref["suggestions"][0]["method"], "reference")
        self.assertEqual(ref["suggestions"][0]["confidence"], 98)
        self.assertEqual([s["bill"] for s in fifo["suggestions"]],
                         ["INV-201", "INV-215"])
        self.assertEqual(fifo["suggestions"][1]["amount"], 125000)
        self.assertLess(fifo["ageing_after"]["total"],
                        fifo["ageing_before"]["total"])
        self.assertIn("excess_on_account", excess["flags"])
        self.assertEqual(out["summary"]["open"], 3)

    def test_pbc_ageing_and_overdue(self):
        out = ca.evaluate_dataset(ws(pbc=[
            {"area": "related_party", "clause": "23", "item": "RP list",
             "owner": "CS", "due_date": "2026-12-12",
             "status": "requested"},
            {"area": "cash_bank", "item": "BRS", "owner": "Preparer",
             "due_date": "2026-12-15", "status": "reviewed"},
            {"area": "provisions", "clause": "21", "item": "Actuarial",
             "owner": "HR", "due_date": "2027-01-20",
             "status": "not_requested"},
        ]), as_of=AS_OF)["pbc"]
        self.assertTrue(out["rows"][0]["overdue"])
        self.assertEqual(out["rows"][0]["ageing_days"], 9)
        self.assertEqual(out["summary"]["open"], 2)
        self.assertEqual(out["summary"]["overdue"], 1)

    def test_clause_derived_and_manual_status(self):
        out = ca.evaluate_dataset(ws(
            entity_type="proprietorship",
            msme_payables=[{
                "vendor": "Micro (Demo)", "category": "micro",
                "udyam": "UDYAM-X", "activity": "manufacturer",
                "invoice_date": "2026-09-01",
                "acceptance_date": "2026-09-03", "agreed_days": 45,
                "amount": 100000}],
            clauses=[{"clause": "18", "status": "ready"}]),
            as_of=AS_OF)["clauses"]
        by_clause = {c["clause"]: c for c in out}
        self.assertEqual(by_clause["26"]["status"], "blocked")
        self.assertEqual(by_clause["26"]["amount"], 100000)
        self.assertEqual(by_clause["26"]["status_source"], "derived")
        self.assertEqual(by_clause["18"]["status"], "ready")
        self.assertEqual(by_clause["18"]["status_source"], "manual")
        self.assertEqual(by_clause["40"]["status"], "not_applicable")


class TestStateImportActions(unittest.TestCase):
    def setUp(self):
        ca.reset_state()

    def test_demo_workspaces_and_readiness(self):
        result = ca.load_demo()
        by_client = {w["client"]: w for w in result["workspaces"]}
        sharma = by_client["Sharma Traders (Demo)"]
        patel = by_client["Patel Exports (Demo)"]
        self.assertTrue(55 <= sharma["readiness"]["score"] <= 70)
        self.assertTrue(sharma["readiness"]["blocked"])
        self.assertEqual(sharma["summary"]["tb_difference"], 0)
        self.assertEqual(sharma["summary"]["unmapped_amount"], 320000)
        self.assertEqual(sharma["summary"]["suspense_amount"], 750000)
        self.assertEqual(
            sharma["summary"]["msme_disallowance_screening"], 1550000)
        self.assertEqual(patel["readiness"]["score"], 100)
        self.assertFalse(patel["readiness"]["blocked"])
        self.assertTrue(patel["lock"]["locked"])
        self.assertTrue(patel["signoff"]["complete"])
        self.assertEqual(len(ca.list_workspaces()), 2)

    def test_demo_reimport_is_noop_even_when_locked(self):
        ca.load_demo()
        before = ca.evaluate_stored("Patel Exports (Demo)", "2025-26")
        ca.load_demo()  # locked workspace: duplicates only, no error
        after = ca.evaluate_stored("Patel Exports (Demo)", "2025-26")
        self.assertEqual(before["summary"], after["summary"])
        sharma = ca.evaluate_stored("Sharma Traders (Demo)", "2026-27")
        self.assertEqual(len(sharma["trial_balance"]["rows"]), 31)
        self.assertEqual(len(sharma["msme"]["rows"]), 7)

    def test_preview_does_not_store(self):
        preview = ca.preview_import(ws(trial_balance=[
            {"ledger": "Cash in hand", "group": "Cash-in-Hand",
             "debit": 1000, "credit": 0}]))
        self.assertEqual(preview["workspaces"][0]["counts"]
                         ["trial_balance"]["added"], 1)
        self.assertEqual(ca.list_workspaces(), [])

    def test_commit_dedupes_rows(self):
        dataset = ws(msme_payables=[{
            "vendor": "Micro (Demo)", "category": "micro",
            "activity": "manufacturer", "invoice_date": "2026-09-01",
            "amount": 100000}])
        first = ca.commit_import(dataset, source="test")
        second = ca.commit_import(dataset, source="test")
        self.assertEqual(first["workspaces"][0]["counts"]
                         ["msme_payables"]["added"], 1)
        self.assertEqual(second["workspaces"][0]["counts"]
                         ["msme_payables"]["duplicates"], 1)
        stored = ca.evaluate_stored("Test Co (Demo)", "2026-27")
        self.assertEqual(len(stored["msme"]["rows"]), 1)

    def test_commit_validation_error(self):
        with self.assertRaises(ValueError):
            ca.commit_import(ws(trial_balance=[{"debit": 100}]))

    def test_record_actions_and_audit_trail(self):
        ca.load_demo()
        client, fy = "Sharma Traders (Demo)", "2026-27"
        out = ca.record_action({
            "client": client, "fy": fy, "type": "checklist_toggle",
            "key": "mapping_complete", "done": True, "by": "Tester"})
        item = [c for c in out["workspace"]["readiness"]["checklist"]
                if c["key"] == "mapping_complete"][0]
        self.assertTrue(item["done"])
        out = ca.record_action({
            "client": client, "fy": fy, "type": "schedule_evidence",
            "key": "related_party",
            "label": "Related-party transaction register", "have": True})
        schedule = [s for s in out["workspace"]["schedules"]
                    if s["key"] == "related_party"][0]
        self.assertEqual(schedule["evidence_have"], 2)
        conf = out["workspace"]["confirmations"]["rows"][4]
        out = ca.record_action({
            "client": client, "fy": fy, "type": "confirmation_status",
            "id": conf["id"], "status": "sent_by_human",
            "sent_date": "2026-12-21"})
        self.assertEqual(out["workspace"]["confirmations"]["rows"][4]
                         ["state"], "sent_by_human")
        out = ca.record_action({
            "client": client, "fy": fy, "type": "allocation_decision",
            "id": "alloc-sharma-1", "decision": "approve"})
        self.assertEqual(out["workspace"]["allocations"]["rows"][0]
                         ["status"], "approved")
        out = ca.record_action({
            "client": client, "fy": fy, "type": "pbc_status",
            "item": "Gratuity actuarial report", "status": "requested"})
        out = ca.record_action({
            "client": client, "fy": fy, "type": "clause_status",
            "clause": "44", "status": "ready"})
        out = ca.record_action({
            "client": client, "fy": fy, "type": "msme_evidence",
            "vendor": "Unknown Supplier (Demo)",
            "evidence": "Udyam requested", "category": "small",
            "activity": "service", "udyam": "UDYAM-X"})
        out = ca.record_action({
            "client": client, "fy": fy, "type": "signoff",
            "role": "reviewer", "name": "Demo Reviewer"})
        self.assertTrue(out["workspace"]["signoff"]["complete"])
        self.assertGreaterEqual(len(out["workspace"]["audit_trail"]), 8)

    def test_lock_rejects_actions_and_reopen_needs_reason(self):
        ca.load_demo()
        client, fy = "Patel Exports (Demo)", "2025-26"
        with self.assertRaises(ValueError):
            ca.record_action({"client": client, "fy": fy,
                              "type": "checklist_toggle",
                              "key": "tb_imported", "done": False})
        with self.assertRaises(ValueError):
            ca.record_action({"client": client, "fy": fy,
                              "type": "reopen"})
        out = ca.record_action({"client": client, "fy": fy,
                                "type": "reopen",
                                "reason": "Late invoice (demo)"})
        self.assertFalse(out["workspace"]["lock"]["locked"])
        out = ca.record_action({"client": client, "fy": fy,
                                "type": "lock", "reason": "Re-locked",
                                "by": "Demo Reviewer"})
        self.assertTrue(out["workspace"]["lock"]["locked"])

    def test_action_validation_errors(self):
        ca.commit_import(ws())
        with self.assertRaises(ValueError):
            ca.record_action({"client": "Test Co (Demo)", "fy": "2026-27",
                              "type": "bogus"})
        with self.assertRaises(ValueError):
            ca.record_action({"client": "Test Co (Demo)", "fy": "2026-27",
                              "type": "signoff", "role": "partner",
                              "name": "X"})
        with self.assertRaises(ValueError):
            ca.record_action({"client": "Nobody (Demo)", "fy": "2026-27",
                              "type": "lock"})


class TestCsvAndExports(unittest.TestCase):
    def setUp(self):
        ca.reset_state()

    def test_csv_trial_balance_errors_and_provenance(self):
        parsed = ca.parse_csv_import(
            "trial_balance",
            "ledger,group,debit,credit\n"
            "Cash in hand,Cash-in-Hand,1000,0\n"
            ",Cash-in-Hand,500,0\n"
            "Sales,Sales Accounts,0,1000\n",
            "Test Co (Demo)", "2026-27")
        self.assertEqual(parsed["rows"], 2)
        self.assertEqual(len(parsed["errors"]), 1)
        self.assertEqual(parsed["errors"][0]["row"], 3)
        row = parsed["dataset"]["workspaces"][0]["trial_balance"][0]
        self.assertIn("csv:import.csv:row2", row["provenance"])
        ca.commit_import(parsed["dataset"], source="csv-test")
        ca.commit_import(parsed["dataset"], source="csv-test")
        stored = ca.evaluate_stored("Test Co (Demo)", "2026-27")
        self.assertEqual(len(stored["trial_balance"]["rows"]), 2)

    def test_csv_msme_confirmations_pbc(self):
        msme = ca.parse_csv_import(
            "msme",
            "vendor,category,activity,invoice_date,amount,bank_rate_pct\n"
            "Micro (Demo),micro,manufacturer,2026-09-01,100000,5.5\n"
            ",micro,manufacturer,2026-09-01,100000,5.5\n",
            "Test Co (Demo)", "2026-27")
        self.assertEqual(msme["rows"], 1)
        self.assertEqual(len(msme["errors"]), 1)
        self.assertEqual(msme["dataset"]["workspaces"][0]
                         ["bank_rate_pct"], 5.5)
        conf = ca.parse_csv_import(
            "confirmations",
            "party,type,balance,status\nBank (Demo),bank,1000,not_sent\n",
            "Test Co (Demo)", "2026-27")
        self.assertEqual(conf["rows"], 1)
        pbc = ca.parse_csv_import(
            "pbc", "area,item,owner,due_date,status\n"
                   "cash_bank,BRS,Preparer,2026-12-15,requested\n",
            "Test Co (Demo)", "2026-27")
        self.assertEqual(pbc["rows"], 1)

    def test_csv_allocations_grouped_by_id(self):
        parsed = ca.parse_csv_import(
            "allocations",
            "id,party,type,amount,date,reference,status,bill,"
            "bill_amount,due_date\n"
            "a1,Alpha (Demo),receipt,450000,2026-12-18,NEFT INV-101,"
            "open,INV-101,450000,2026-11-30\n"
            "a1,Alpha (Demo),receipt,450000,2026-12-18,NEFT INV-101,"
            "open,INV-118,300000,2026-12-31\n",
            "Test Co (Demo)", "2026-27")
        allocations = parsed["dataset"]["workspaces"][0]["allocations"]
        self.assertEqual(len(allocations), 1)
        self.assertEqual(len(allocations[0]["bills"]), 2)

    def test_csv_fixed_assets_and_loans_map_to_schedules(self):
        fa = ca.parse_csv_import(
            "fixed_assets",
            "asset,opening,additions,deletions,depreciation,closing\n"
            "Plant and machinery,4400000,700000,0,300000,4800000\n",
            "Test Co (Demo)", "2026-27")
        row = fa["dataset"]["workspaces"][0]["trial_balance"][0]
        self.assertEqual(row["schedule"], "fixed_assets")
        self.assertEqual(row["debit"], 4800000)
        loans = ca.parse_csv_import(
            "loans",
            "lender,opening,received,repaid,closing,"
            "confirmation_status\n"
            "HDFC term,4800000,0,600000,4200000,sent_by_human\n",
            "Test Co (Demo)", "2026-27")
        loan_ws = loans["dataset"]["workspaces"][0]
        self.assertEqual(loan_ws["trial_balance"][0]["schedule"],
                         "borrowings")
        self.assertEqual(loan_ws["trial_balance"][0]["credit"], 4200000)
        self.assertEqual(len(loan_ws["confirmations"]), 1)

    def test_csv_kind_validation(self):
        with self.assertRaises(ValueError):
            ca.parse_csv_import("bogus", "a,b\n1,2", "Test Co (Demo)",
                                "2026-27")

    def test_export_pack_all_kinds(self):
        ca.load_demo()
        for what in ca.EXPORT_KINDS:
            pack = ca.export_pack("Sharma Traders (Demo)", "2026-27", what)
            self.assertTrue(pack["filename"])
            self.assertTrue(pack["content"])
            if what == "close_pack_json":
                self.assertEqual(pack["content_type"], "application/json")
                payload = json.loads(pack["content"])
                self.assertEqual(payload["client"],
                                 "Sharma Traders (Demo)")
            else:
                self.assertEqual(pack["content_type"], "text/csv")
                self.assertIn(",", pack["content"].splitlines()[0])
        msme_csv = ca.export_pack("Sharma Traders (Demo)", "2026-27",
                                  "msme_43bh_csv")["content"]
        self.assertIn("disallowance_screening", msme_csv)
        self.assertIn("850000", msme_csv)  # largest screened row
        with self.assertRaises(ValueError):
            ca.export_pack("Sharma Traders (Demo)", "2026-27", "bogus")
        with self.assertRaises(ValueError):
            ca.export_pack("Nobody (Demo)", "2026-27", "pbc_csv")


if __name__ == "__main__":
    unittest.main()
