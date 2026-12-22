#!/usr/bin/env python3
"""Phase 4 income-tax/TDS desk unit tests (synthetic data only)."""
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

os.environ["TALLYBRIDGE_PHASE4_STATE"] = str(
    Path(tempfile.mkdtemp()) / "phase4_state.json")

import income_tax as it  # noqa: E402

AS_OF = date(2026, 12, 21)


def ws(**kw):
    base = {"client": "Test Co (Demo)", "fy": "2026-27"}
    base.update(kw)
    return base


class TestDatesAndRegime(unittest.TestCase):
    def test_fy_parse_and_regime_transition(self):
        self.assertEqual(it.parse_fy("FY2026-27"), 2026)
        self.assertEqual(it.fy_label(2026), "2026-27")
        self.assertEqual(it.ay_label(2026), "2027-28")
        self.assertIn("2025", it.act_regime(2026)["act"])
        self.assertEqual(it.act_regime(2026)["forms"]["26Q"], "140")
        self.assertIn("1961", it.act_regime(2025)["act"])
        self.assertEqual(it.act_regime(2025)["forms"]["26Q"], "26Q")

    def test_deposit_due_dates(self):
        self.assertEqual(it.deposit_due_date(date(2026, 9, 15)),
                         date(2026, 10, 7))
        self.assertEqual(it.deposit_due_date(date(2026, 12, 31)),
                         date(2027, 1, 7))
        # March: 30 Apr non-government, 7 Apr government challan.
        self.assertEqual(it.deposit_due_date(date(2027, 3, 20)),
                         date(2027, 4, 30))
        self.assertEqual(it.deposit_due_date(date(2027, 3, 20),
                                             government=True),
                         date(2027, 4, 7))
        # Challan-cum-statement: 30 days from month end.
        self.assertEqual(it.deposit_due_date(date(2026, 9, 10),
                                             challan_cum_statement=True),
                         date(2026, 10, 30))

    def test_return_and_certificate_due_dates(self):
        self.assertEqual(it.return_due_date(2026, "Q1"), date(2026, 7, 31))
        self.assertEqual(it.return_due_date(2026, "Q2"), date(2026, 10, 31))
        self.assertEqual(it.return_due_date(2026, "Q3"), date(2027, 1, 31))
        self.assertEqual(it.return_due_date(2026, "Q4"), date(2027, 5, 31))
        self.assertEqual(it.certificate_due_date(2026, "Q2"),
                         date(2026, 11, 15))
        self.assertEqual(it.certificate_due_date(2026, None, salary=True),
                         date(2027, 6, 15))

    def test_months_part_boundaries(self):
        self.assertEqual(it.months_part(date(2026, 11, 15),
                                        date(2026, 11, 15)), 0)
        self.assertEqual(it.months_part(date(2026, 11, 15),
                                        date(2026, 11, 16)), 1)
        self.assertEqual(it.months_part(date(2026, 11, 15),
                                        date(2026, 12, 15)), 1)
        self.assertEqual(it.months_part(date(2026, 11, 15),
                                        date(2026, 12, 16)), 2)


class TestReceivableLifecycle(unittest.TestCase):
    def evaluate(self, rows):
        return it.evaluate_workspace(ws(receivables=rows), as_of=AS_OF)

    def test_matched_short_missing_excess(self):
        out = self.evaluate([
            {"deductor": "A", "deductor_tan": "MUMA11111A", "quarter": "Q2",
             "books_tds": 50000, "credit_26as": 50000},
            {"deductor": "B", "deductor_tan": "MUMB22222B", "quarter": "Q2",
             "books_tds": 100000, "credit_26as": 40000,
             "form16a_tds": 100000},
            {"deductor": "C", "quarter": "Q2", "books_tds": 2000},
            {"deductor": "D", "deductor_tan": "MUMD44444D", "quarter": "Q1",
             "books_tds": 10000, "credit_26as": 15000},
        ])["receivables"]
        self.assertEqual([r["state"] for r in out],
                         ["matched", "short_credit", "missing_credit",
                          "excess_credit"])
        self.assertEqual(out[1]["amount_at_stake"], 60000)
        self.assertIn("tan_missing", out[2]["flags"])
        self.assertTrue(out[1]["chase_draft"])
        self.assertIsNone(out[0]["chase_draft"])

    def test_wrong_pan_section_quarter_flags(self):
        out = self.evaluate([{
            "deductor": "E", "deductor_tan": "MUME55555E", "quarter": "Q2",
            "quarter_reported": "Q1", "section": "393(1) Sl.6(i)",
            "section_reported": "393(1) professional", "books_tds": 20000,
            "credit_26as": 20000, "client_pan": "AAQCS1234F",
            "reported_pan": "AAQCS9999F"}])["receivables"][0]
        self.assertEqual(out["state"], "matched_with_flags")
        for flag in ("wrong_pan", "wrong_section", "wrong_quarter"):
            self.assertIn(flag, out["flags"])
        self.assertEqual(out["amount_at_stake"], 20000)

    def test_correction_lifecycle_and_followup_overdue(self):
        out = self.evaluate([{
            "deductor": "B", "deductor_tan": "MUMB22222B", "quarter": "Q2",
            "books_tds": 100000, "credit_26as": 40000,
            "correction": {"type": "amount", "status": "acknowledged",
                           "request_date": "2026-11-20",
                           "follow_up_due": "2026-12-10"}}])
        row = out["receivables"][0]
        self.assertEqual(row["lifecycle"], "correction_acknowledged")
        self.assertTrue(row["correction"]["follow_up_overdue"])
        self.assertEqual(out["summary"]["correction_followups_overdue"], 1)

    def test_ais_fills_gap_without_double_count(self):
        out = self.evaluate([{
            "deductor": "B", "deductor_tan": "MUMB22222B", "quarter": "Q2",
            "books_tds": 100000, "credit_ais": 100000}])["receivables"][0]
        self.assertEqual(out["state"], "matched")


class TestAisFeedback(unittest.TestCase):
    def test_categories_and_portal_options(self):
        out = it.evaluate_workspace(ws(ais_items=[
            {"info_code": "SFT-005", "description": "dup", "source": "Bank",
             "ais_amount": 500000, "books_amount": 250000,
             "category": "duplicate", "feedback": {"status": "draft"}},
            {"info_code": "MIS-1", "description": "missing", "source": "Books",
             "ais_amount": 0, "books_amount": 15000, "category": "missing"},
            {"info_code": "OK-1", "description": "ok", "source": "Bank",
             "ais_amount": 1000, "books_amount": 1000},
        ]), as_of=AS_OF)["ais_items"]
        self.assertIn("duplicate", out[0]["portal_option"])
        self.assertTrue(out[0]["feedback_draft"])
        self.assertIn("No AIS feedback", out[1]["portal_option"])
        self.assertEqual(out[2]["category"], "correct")
        self.assertIsNone(out[2]["feedback_draft"])


class TestPayableAgeing(unittest.TestCase):
    def test_overdue_interest_and_flags(self):
        out = it.evaluate_workspace(ws(payables=[
            {"deductee": "Unpaid", "deductee_pan": "AAEPU3333C",
             "section": "393(1) professional", "form": "26Q", "quarter": "Q3",
             "tds_amount": 40000, "deduction_date": "2026-11-15"},
            {"deductee": "Bad Pan", "deductee_pan": "BADPAN123",
             "section": "393(1)", "form": "26Q", "quarter": "Q3",
             "tds_amount": 3000, "deduction_date": "2026-12-05"},
            {"deductee": "Lower Cert", "deductee_pan": "AAECL4444D",
             "section": "393(1)", "form": "26Q", "quarter": "Q3",
             "tds_amount": 8000, "deduction_date": "2026-12-01",
             "lower_deduction_cert": {"number": "LDC-1",
                                      "valid_to": "2026-11-30",
                                      "cap_amount": 500000,
                                      "used_amount": 800000}},
        ]), as_of=AS_OF)
        unpaid, badpan, lower = out["payables"]
        self.assertEqual(unpaid["state"], "overdue")
        self.assertEqual(unpaid["deposit_due_date"], "2026-12-07")
        # 15 Nov -> 21 Dec = 2 months/part at 1.5% on 40000 = 1200.
        self.assertEqual(unpaid["interest_estimate"]["total"], 1200)
        self.assertIn("pan_invalid", badpan["flags"])
        self.assertIn("lower_cert_expired_at_deduction", lower["flags"])
        self.assertIn("lower_cert_cap_exceeded", lower["flags"])

    def test_late_deposit_interest_and_late_fee_cap(self):
        out = it.evaluate_workspace(ws(
            payables=[{"deductee": "Late", "deductee_pan": "AAECL2222B",
                       "section": "393(1)", "form": "26Q", "quarter": "Q2",
                       "tds_amount": 20000, "deduction_date": "2026-08-20",
                       "challan_date": "2026-11-15",
                       "challan_amount": 20000}],
            statements=[{"form": "26Q", "quarter": "Q2",
                         "filed_date": "2026-11-20"}]), as_of=AS_OF)
        # 20 Aug -> 15 Nov = 3 months/part at 1.5% on 20000 = 900.
        self.assertEqual(out["payables"][0]["interest_estimate"]["total"],
                         900)
        stmt = [s for s in out["statements"]
                if s["form"] == "26Q" and s["quarter"] == "Q2"][0]
        # 20 days late x 200 = 4000, under cap of 20000.
        self.assertEqual(stmt["late_fee_estimate"]["fee"], 4000)
        capped = it.late_fee_estimate(date(2026, 10, 31), date(2027, 6, 1),
                                      5000)
        self.assertEqual(capped["fee"], 5000)  # capped at tax


class TestAdvanceTax(unittest.TestCase):
    def test_schedule_shortfall_and_safe_harbour(self):
        adv = it.advance_tax_schedule(
            2026, 1200000, 237000,
            [{"date": "2026-06-14", "amount": 150000},
             {"date": "2026-09-15", "amount": 280000}], as_of=AS_OF)
        self.assertEqual(adv["net_payable"], 963000)
        self.assertEqual(adv["instalments"][0]["status"], "paid")
        sep = adv["instalments"][1]
        self.assertEqual(sep["shortfall"], 3350)
        self.assertTrue(sep["safe_harbour"]["met"])
        self.assertEqual(sep["interest_234c_estimate"], 0)
        dec = adv["instalments"][2]
        self.assertEqual(dec["shortfall"], 292250)
        self.assertEqual(dec["interest_234c_estimate"], 8767.5)
        self.assertEqual(adv["next_due"]["due_date"], "2027-03-15")
        self.assertEqual(adv["next_due"]["shortfall"], 533000)

    def test_presumptive_single_instalment(self):
        adv = it.advance_tax_schedule(
            2025, 500000, 60000,
            [{"date": "2026-03-14", "amount": 440000}],
            presumptive=True, as_of=AS_OF)
        self.assertEqual(len(adv["instalments"]), 1)
        self.assertEqual(adv["instalments"][0]["due_date"], "2026-03-15")
        self.assertEqual(adv["instalments"][0]["status"], "paid")

    def test_below_threshold_and_234b(self):
        small = it.advance_tax_schedule(2026, 9000, 0, [], as_of=AS_OF)
        self.assertTrue(small["below_threshold"])
        big = it.advance_tax_schedule(
            2025, 1000000, 0, [{"date": "2026-03-15", "amount": 500000}],
            as_of=date(2026, 7, 1))
        self.assertTrue(big["interest_234b_estimate"]["applicable"])
        # Apr-Jun = 3 months/part at 1% on 500000 balance = 15000.
        self.assertEqual(big["interest_234b_estimate"]["interest"], 15000)


class TestImportExportActions(unittest.TestCase):
    def setUp(self):
        it.reset_state()

    def test_demo_dedupe_and_readiness(self):
        first = it.load_demo(as_of=AS_OF)
        sharma = first["workspaces"][0]
        self.assertEqual(sharma["client"], "Sharma Traders (Demo)")
        self.assertEqual(sharma["checklist"]["readiness_score"], 50.0)
        self.assertEqual(sharma["summary"]["receivable_at_stake"], 117000)
        patel = first["workspaces"][1]
        self.assertEqual(patel["checklist"]["readiness_score"], 100.0)
        second = it.load_demo(as_of=AS_OF)
        for entry in second["import"]["workspaces"]:
            for counts in entry["counts"].values():
                self.assertEqual(counts["added"], 0)

    def test_csv_import_errors_and_dedupe(self):
        content = Path(__file__).parent.joinpath(
            "sample_data/phase4/receivables_sharma.csv").read_text()
        parsed = it.parse_csv_import("receivables", content,
                                     "Sharma Traders (Demo)", "2026-27",
                                     "receivables_sharma.csv")
        self.assertEqual(parsed["rows"], 2)
        self.assertEqual(len(parsed["errors"]), 1)
        it.commit_import(parsed["dataset"], filename="receivables_sharma.csv")
        again = it.commit_import(parsed["dataset"],
                                 filename="receivables_sharma.csv")
        counts = again["workspaces"][0]["counts"]["receivables"]
        self.assertEqual(counts, {"added": 0, "duplicates": 2})

    def test_actions_and_closure_proof_gate(self):
        it.load_demo(as_of=AS_OF)
        result = it.evaluate_stored(client="Sharma Traders (Demo)",
                                    fy="2026-27", as_of=AS_OF)
        row = [r for r in result["workspaces"][0]["receivables"]
               if r["deductor"] == "BigRetail Ltd"][0]
        with self.assertRaises(ValueError):
            it.record_action({"kind": "correction",
                              "client": "Sharma Traders (Demo)",
                              "fy": "2026-27", "id": row["id"],
                              "status": "closed"})
        it.record_action({"kind": "correction",
                          "client": "Sharma Traders (Demo)", "fy": "2026-27",
                          "id": row["id"], "status": "filed_by_deductor",
                          "follow_up_due": "2027-01-15"})
        after = it.evaluate_stored(client="Sharma Traders (Demo)",
                                   fy="2026-27", as_of=AS_OF)
        updated = [r for r in after["workspaces"][0]["receivables"]
                   if r["deductor"] == "BigRetail Ltd"][0]
        self.assertEqual(updated["lifecycle"],
                         "correction_filed_by_deductor")
        self.assertFalse(updated["correction"]["follow_up_overdue"])

    def test_exports(self):
        result = it.load_demo(as_of=AS_OF)
        for what in ("receivables", "corrections", "ais", "payables",
                     "advance", "readiness"):
            filename, csv_text = it.export_pack(result, what)
            self.assertTrue(filename.endswith(".csv"))
            self.assertGreater(len(csv_text.splitlines()), 2)
        self.assertIn("BigRetail", it.export_pack(result, "receivables")[1])
        json.dumps(result)  # JSON-serialisable pack

    def test_from_phase2_adapter_shape(self):
        dataset = it.dataset_from_phase2(fy="2026-27")
        self.assertIn("workspaces", dataset)
        self.assertIn("adapter_note", dataset)


if __name__ == "__main__":
    unittest.main(verbosity=2)
