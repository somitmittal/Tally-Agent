#!/usr/bin/env python3
"""Phase 6 export-desk tests (synthetic data only)."""
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

os.environ["TALLYBRIDGE_PHASE6_STATE"] = str(
    Path(tempfile.mkdtemp()) / "phase6_state.json")

import export_desk as ed  # noqa: E402

AS_OF = date(2026, 12, 21)


def ws(**kw):
    base = {"client": "Test Exports (Demo)", "fy": "2026-27",
            "iec": "AAECT1234F", "gstins": ["24AAECT1234F1Z5"],
            "ad_bank": "Demo Bank", "ad_code": "AD-DEMO-9"}
    base.update(kw)
    return base


def real(**kw):
    row = {"invoice_no": "INV-1", "shipping_bill_no": "SB-1",
           "buyer": "Buyer (Demo)", "shipment_date": "2026-03-31",
           "currency": "USD", "amount_inr": 1000000,
           "realized_inr": 0, "ebrc_no": "EBRC-1"}
    row.update(kw)
    return row


class TestRealization(unittest.TestCase):
    def test_due_9_months_month_end(self):
        # 31 Mar + 9 months = 31 Dec; 31 May + 9 = 28 Feb (clamped).
        self.assertEqual(ed.add_months(date(2026, 3, 31), 9),
                         date(2026, 12, 31))
        self.assertEqual(ed.add_months(date(2026, 5, 31), 9),
                         date(2027, 2, 28))
        r = ed.evaluate_workspace(ws(realizations=[real()]),
                                  as_of=AS_OF)
        row = r["realization"]["rows"][0]
        self.assertEqual(row["due_date"], "2026-12-31")
        self.assertEqual(row["realization_months"], 9)
        self.assertEqual(row["state"], "open")

    def test_due_12_months_inr(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(currency="INR", inr_invoiced=True,
                 shipment_date="2026-01-31")]), as_of=AS_OF)
        row = r["realization"]["rows"][0]
        self.assertEqual(row["due_date"], "2027-01-31")
        self.assertEqual(row["realization_months"], 12)

    def test_partial_realization_and_receipts(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(realized_inr=400000),
            real(invoice_no="INV-2", shipping_bill_no="SB-2",
                 realized_inr=None,
                 receipts=[{"amount_inr": 100000},
                           {"amount_inr": 50000}])]), as_of=AS_OF)
        a, b = r["realization"]["rows"]
        self.assertEqual(a["outstanding_inr"], 600000)
        self.assertEqual(a["realized_pct"], 40.0)
        self.assertEqual(a["state"], "partial")
        self.assertEqual(b["realized_inr"], 150000)

    def test_overdue_and_caution_risk(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(shipment_date="2025-02-15", realized_inr=250000)]),
            as_of=AS_OF)
        row = r["realization"]["rows"][0]
        self.assertEqual(row["due_date"], "2025-11-15")
        self.assertGreater(row["overdue_days"], 365)
        self.assertTrue(row["caution_risk"])
        self.assertEqual(row["state"], "caution_risk")
        self.assertEqual(row["ageing_bucket"], ">365")
        self.assertTrue(r["readiness"]["blocked"])
        cats = [e["category"] for e in r["exceptions"]]
        self.assertIn("realization_overdue", cats)

    def test_extension_moves_effective_due(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(shipment_date="2026-02-10",
                 extension_until="2027-02-10")]), as_of=AS_OF)
        row = r["realization"]["rows"][0]
        self.assertEqual(row["due_date"], "2026-11-10")
        self.assertEqual(row["effective_due_date"], "2027-02-10")
        self.assertNotIn("overdue", row["flags"])

    def test_ebrc_pending(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(realized_inr=500000, ebrc_no=None)]), as_of=AS_OF)
        row = r["realization"]["rows"][0]
        self.assertTrue(row["ebrc_pending"])
        self.assertEqual(r["summary"]["ebrc_pending"], 1)
        self.assertIn("ebrc_pending",
                      [e["category"] for e in r["exceptions"]])
        self.assertIn("AD bank", row["ad_bank_draft"])
        self.assertIn("Draft only", row["chase_draft"])

    def test_writeoff_approved_reduces_outstanding(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(realized_inr=900000, writeoff_amount=100000,
                 writeoff_approved=True)]), as_of=AS_OF)
        row = r["realization"]["rows"][0]
        self.assertEqual(row["outstanding_inr"], 0)
        self.assertEqual(row["state"], "closed")

    def test_ageing_buckets(self):
        r = ed.evaluate_workspace(ws(realizations=[
            real(shipment_date="2026-12-01"),                    # current
            real(invoice_no="I2", shipping_bill_no="S2",
                 shipment_date="2026-02-01", amount_inr=200000),
        ]), as_of=AS_OF)
        buckets = {b["label"]: b
                   for b in r["realization"]["ageing_buckets"]}
        self.assertEqual(buckets["current"]["amount"], 1000000)
        self.assertEqual(buckets["1-90"]["amount"], 200000)


class TestIncentives(unittest.TestCase):
    def test_scrip_expiry_derived_expiring(self):
        r = ed.evaluate_workspace(ws(incentives=[{
            "scheme": "rodtep", "ref": "SB-1", "expected_amount": 84000,
            "status": "scrip_generated", "scrip_no": "ES-1",
            "scrip_created_date": "2025-01-15"}]), as_of=AS_OF)
        row = r["incentives"]["rows"][0]
        self.assertEqual(row["scrip_expiry"], "2027-01-15")
        self.assertTrue(row["expiring"])
        self.assertEqual(r["summary"]["scrip_expiring_amount"], 84000)
        # Scrip expiring is a subset: stuck_total counts it once.
        self.assertEqual(r["summary"]["stuck_total"], 84000)
        self.assertIn("scrip_expiring",
                      [e["category"] for e in r["exceptions"]])

    def test_scrip_expired_and_transferred(self):
        r = ed.evaluate_workspace(ws(incentives=[
            {"scheme": "rodtep", "ref": "SB-1", "expected_amount": 50000,
             "status": "scrip_generated",
             "scrip_created_date": "2024-01-10"},
            {"scheme": "rodtep", "ref": "SB-2", "expected_amount": 60000,
             "status": "transferred", "transferred_to": "Buyer (Demo)",
             "scrip_created_date": "2024-01-10"}]), as_of=AS_OF)
        a, b = r["incentives"]["rows"]
        self.assertTrue(a["expired"])
        self.assertEqual(a["status"], "expired")
        self.assertEqual(a["stuck_amount"], 0)
        self.assertFalse(b["expired"])
        self.assertEqual(b["stuck_amount"], 0)

    def test_incentive_stuck_split(self):
        r = ed.evaluate_workspace(ws(incentives=[
            {"scheme": "drawback", "ref": "SB-1",
             "expected_amount": 63000, "credited_amount": 0,
             "status": "claimed"},
            {"scheme": "igst_refund", "ref": "SB-2",
             "expected_amount": 513000, "credited_amount": 13000,
             "status": "claimed"},
            {"scheme": "rodtep", "ref": "SB-3",
             "expected_amount": 45000, "credited_amount": 45000,
             "status": "credited"}]), as_of=AS_OF)
        s = r["summary"]
        self.assertEqual(s["incentives_stuck"], 563000)
        self.assertEqual(s["stuck_by_category"]["incentives"], 63000)
        self.assertEqual(s["stuck_by_category"]["refunds"], 500000)
        self.assertEqual(s["stuck_total"], 563000)


class TestShipmentsAndRfd(unittest.TestCase):
    def test_shipment_mismatch_and_missing_egm(self):
        r = ed.evaluate_workspace(ws(shipments=[
            {"invoice_no": "EXP/1", "shipping_bill_no": "SB-1",
             "leo_date": "2026-11-20", "fob_inr": 2850000,
             "igst_paid": 513000, "gstr1_invoice_no": "EXP/1",
             "gstr1_fob_inr": 2850000, "gstr3b_igst": 513000,
             "schemes": ["igst"]},
            {"invoice_no": "EXP/2", "shipping_bill_no": "SB-2",
             "leo_date": "2026-10-04", "egm_date": "2026-10-06",
             "fob_inr": 1975000, "igst_paid": 355500,
             "gstr1_invoice_no": "EXP-2X", "gstr1_fob_inr": 1850000,
             "gstr3b_igst": 300000, "schemes": ["igst"],
             "gstin": "29AAECT1234F1Z9"}]), as_of=AS_OF)
        a, b = r["shipments"]["rows"]
        self.assertIn("missing_egm", a["flags"])
        self.assertEqual(a["state"], "leo")
        for flag in ("invoice_no_mismatch", "fob_mismatch",
                     "igst_mismatch", "gstin_mismatch"):
            self.assertIn(flag, b["flags"])
        cats = [e["category"] for e in r["exceptions"]]
        self.assertIn("missing_egm", cats)
        self.assertIn("sb_mismatch", cats)
        self.assertTrue(r["readiness"]["blocked"])

    def test_rfd_due_overdue_and_draft(self):
        r = ed.evaluate_workspace(ws(rfd_deficiencies=[
            {"arn": "ARN-1", "category": "invoice_mismatch",
             "memo_date": "2026-11-20", "status": "open",
             "amount": 585000, "evidence": ["Reconciliation"]}]), as_of=AS_OF)
        row = r["rfd"]["rows"][0]
        self.assertEqual(row["reply_due_date"], "2026-12-05")
        self.assertEqual(row["reply_due_source"],
                         "internal_target_memo_plus_window")
        self.assertTrue(row["overdue"])
        self.assertIn("ARN-1", row["reply_draft"])
        self.assertIn("human", row["reply_draft"].lower())
        self.assertTrue(r["readiness"]["blocked"])
        self.assertIn("rfd_deficiency",
                      [e["category"] for e in r["exceptions"]])


class TestObligationsAndRanking(unittest.TestCase):
    def test_obligation_eo(self):
        r = ed.evaluate_workspace(ws(obligations=[
            {"type": "epcg", "ref": "EPCG-1", "deadline": "2029-08-31",
             "eo_required": 18000000, "eo_fulfilled": 7200000,
             "status": "open"},
            {"type": "lut", "ref": "LUT-1", "valid_until": "2026-03-31",
             "deadline": "2026-03-31", "status": "open"}]), as_of=AS_OF)
        epcg, lut = r["obligations"]["rows"]
        self.assertEqual(epcg["eo_remaining"], 10800000)
        self.assertEqual(epcg["eo_pct"], 40.0)
        self.assertTrue(lut["overdue"])
        self.assertTrue(r["readiness"]["blocked"])
        self.assertEqual(r["summary"]["stuck_by_category"]
                         ["obligations"], 10800000)
        # EO remaining is separate, not added to stuck_total.
        self.assertEqual(r["summary"]["stuck_total"], 0)

    def test_exception_ranking_overdue_beats_open(self):
        r = ed.evaluate_workspace(ws(
            incentives=[{"scheme": "drawback", "ref": "SB-9",
                         "expected_amount": 100000, "status": "claimed",
                         "due_date": "2027-06-01"}],
            realizations=[real(shipment_date="2025-06-01",
                               amount_inr=100000)]), as_of=AS_OF)
        self.assertEqual(r["exceptions"][0]["category"],
                         "realization_overdue")
        self.assertGreater(r["exceptions"][0]["score"],
                           r["exceptions"][1]["score"])

    def test_checklist_shape_and_manual_override(self):
        r = ed.evaluate_workspace(ws(checklist=[
            {"key": "lut_valid", "done": True, "owner": "GST"}]),
            as_of=AS_OF)
        self.assertEqual(len(r["checklist"]), 12)
        lut = [c for c in r["checklist"] if c["key"] == "lut_valid"][0]
        self.assertTrue(lut["done"])
        self.assertEqual(lut["done_source"], "manual")
        self.assertTrue(lut["blocking"])


class TestImportActionsExports(unittest.TestCase):
    def setUp(self):
        ed.reset_state()

    def test_dedupe_reimport(self):
        dataset = {"workspaces": [ws(
            shipments=[{"invoice_no": "EXP/1",
                        "shipping_bill_no": "SB-1", "fob_inr": 100000,
                        "egm_date": "2026-08-12",
                        "leo_date": "2026-08-10"}],
            realizations=[real()])]}
        first = ed.commit_import(dataset, source="test.json")
        self.assertEqual(first["workspaces"][0]["counts"]
                         ["shipments"]["added"], 1)
        second = ed.commit_import(dataset, source="test.json")
        counts = second["workspaces"][0]["counts"]
        self.assertEqual(counts["shipments"]["added"], 0)
        self.assertEqual(counts["shipments"]["duplicates"], 1)
        self.assertEqual(counts["realizations"]["added"], 0)
        stored = ed.evaluate_stored(client="Test Exports (Demo)",
                                    fy="2026-27", iec="AAECT1234F")
        self.assertEqual(stored["summary"]["shipments_total"], 1)

    def test_preview_does_not_store(self):
        preview = ed.preview_import({"workspaces": [ws()]})
        self.assertEqual(preview["workspaces"][0]["iec"], "AAECT1234F")
        self.assertEqual(ed.evaluate_stored()["workspaces"], [])

    def test_csv_errors_and_provenance(self):
        text = ("invoice_no,shipping_bill_no,shipment_date,amount_inr,"
                "realized_inr,currency\n"
                "INV-1,SB-1,2026-09-05,1000000,400000,USD\n"
                ",,2026-09-05,500000,0,USD\n"
                "INV-3,SB-3,,notanumber,0,USD\n")
        parsed = ed.parse_csv_import(
            "realizations", text, "Test Exports (Demo)", "2026-27",
            iec="AAECT1234F", filename="real.csv")
        self.assertEqual(parsed["rows"], 1)
        self.assertEqual(len(parsed["errors"]), 2)
        row = parsed["dataset"]["workspaces"][0]["realizations"][0]
        self.assertEqual(row["provenance"], "csv:real.csv:row2")
        # Commit + re-commit dedupes.
        ed.commit_import(parsed["dataset"], source="csv:real.csv")
        again = ed.commit_import(parsed["dataset"], source="csv:real.csv")
        self.assertEqual(again["workspaces"][0]["counts"]
                         ["realizations"]["added"], 0)

    def test_csv_kinds(self):
        for kind, text in [
                ("shipments",
                 "invoice_no,shipping_bill_no,fob_inr,schemes\n"
                 "EXP/1,SB-1,100000,lut;rodtep\n"),
                ("incentives",
                 "scheme,ref,expected_amount,status\n"
                 "rodtep,SB-1,2000,claimed\n"),
                ("obligations",
                 "type,ref,deadline,eo_required,eo_fulfilled\n"
                 "epcg,E1,2029-08-31,600000,100000\n"),
                ("rfd", "arn,category,memo_date,amount\n"
                        "ARN-1,documents,2026-12-10,140000\n")]:
            parsed = ed.parse_csv_import(kind, text, "T (Demo)",
                                         "2026-27", iec="AAECT1234F")
            self.assertEqual(parsed["rows"], 1, kind)
            self.assertEqual(parsed["errors"], [], kind)
        with self.assertRaises(ValueError):
            ed.parse_csv_import("nope", "a,b\n1,2", "T", "2026-27")

    def test_actions_and_signoff(self):
        ed.commit_import({"workspaces": [ws(
            shipments=[{"invoice_no": "EXP/1",
                        "shipping_bill_no": "SB-1", "fob_inr": 100000,
                        "leo_date": "2026-11-20"}],
            incentives=[{"scheme": "drawback", "ref": "SB-1",
                         "expected_amount": 5000, "status": "claimed"}],
            rfd_deficiencies=[{"arn": "ARN-1", "category": "documents",
                               "memo_date": "2026-12-10",
                               "status": "open", "amount": 1000}],
            realizations=[real(realized_inr=100000, ebrc_no=None)],
            obligations=[{"type": "lut", "ref": "LUT-1",
                          "deadline": "2027-03-31", "status": "open"}])]},
            source="test.json")
        base = {"client": "Test Exports (Demo)", "fy": "2026-27",
                "iec": "AAECT1234F"}
        ship_id = ed.evaluate_stored(**base)["shipments"]["rows"][0]["id"]
        out = ed.record_action({**base, "type": "shipment_status",
                                "id": ship_id, "status": "egm_filed",
                                "egm_date": "2026-12-21"})
        self.assertEqual(out["iec"], "AAECT1234F")
        stored = ed.evaluate_stored(**base)
        self.assertEqual(stored["shipments"]["rows"][0]["state"],
                         "egm_filed")
        inc_id = stored["incentives"]["rows"][0]["id"]
        ed.record_action({**base, "type": "incentive_status",
                          "id": inc_id, "status": "credited",
                          "note": "PFMS credit seen (demo)"})
        rfd_id = stored["rfd"]["rows"][0]["id"]
        ed.record_action({**base, "type": "rfd_status", "id": rfd_id,
                          "status": "resubmitted_by_human"})
        real_id = stored["realization"]["rows"][0]["id"]
        ed.record_action({**base, "type": "realization_status",
                          "id": real_id, "status": "partial",
                          "realized_inr": 250000,
                          "ebrc_no": "EBRC-NEW"})
        obl_id = stored["obligations"]["rows"][0]["id"]
        ed.record_action({**base, "type": "obligation_status",
                          "id": obl_id, "status": "renewed"})
        ed.record_action({**base, "type": "checklist",
                          "key": "iec_updated", "done": True})
        ed.record_action({**base, "type": "signoff",
                          "role": "preparer", "name": "Prep (Demo)"})
        ed.record_action({**base, "type": "signoff",
                          "role": "reviewer", "name": "Rev (Demo)"})
        stored = ed.evaluate_stored(**base)
        self.assertTrue(stored["signoff"]["complete"])
        self.assertEqual(stored["realization"]["rows"][0]
                         ["realized_inr"], 250000)
        self.assertFalse(stored["realization"]["rows"][0]
                         ["ebrc_pending"])
        self.assertGreaterEqual(len(stored["audit_trail"]), 8)
        with self.assertRaises(ValueError):
            ed.record_action({**base, "type": "incentive_status",
                              "id": inc_id, "status": "bogus"})
        with self.assertRaises(ValueError):
            ed.record_action({**base, "type": "nope"})

    def test_exports(self):
        ed.commit_import({"workspaces": [ws(
            shipments=[{"invoice_no": "EXP/1",
                        "shipping_bill_no": "SB-1", "fob_inr": 100000,
                        "leo_date": "2026-11-20"}],
            realizations=[real()])]}, source="test.json")
        for what in ed.EXPORT_KINDS:
            pack = ed.export_pack("Test Exports (Demo)", "2026-27", what,
                                  iec="AAECT1234F")
            self.assertTrue(pack["filename"])
            self.assertTrue(pack["content"])
            self.assertIn(pack["content_type"],
                          ("text/csv", "application/json"))
        pack = ed.export_pack("Test Exports (Demo)", "2026-27",
                              "export_pack_json", iec="AAECT1234F")
        self.assertEqual(json.loads(pack["content"])["iec"],
                         "AAECT1234F")
        with self.assertRaises(ValueError):
            ed.export_pack("Test Exports (Demo)", "2026-27", "bogus",
                           iec="AAECT1234F")

    def test_evaluate_stored_selector(self):
        ed.commit_import({"workspaces": [
            ws(), ws(iec="AAECT9999Z")]}, source="test.json")
        all_ws = ed.evaluate_stored()
        self.assertEqual(len(all_ws["workspaces"]), 2)
        self.assertIn("imports", all_ws)
        one = ed.evaluate_stored(client="Test Exports (Demo)",
                                 fy="2026-27", iec="AAECT9999Z")
        self.assertEqual(one["iec"], "AAECT9999Z")
        with self.assertRaises(ValueError):  # ambiguous without IEC
            ed.evaluate_stored(client="Test Exports (Demo)",
                               fy="2026-27")
        with self.assertRaises(ValueError):
            ed.evaluate_stored(client="Nope", fy="2026-27")
        listed = ed.list_workspaces()
        self.assertEqual(len(listed), 2)
        self.assertIn("iec", listed[0])
        self.assertIn("readiness", listed[0])

    def test_evaluate_dataset_single_vs_multi(self):
        single = ed.evaluate_dataset(ws(), as_of=AS_OF)
        self.assertEqual(single["client"], "Test Exports (Demo)")
        multi = ed.evaluate_dataset({"workspaces": [ws(), ws(
            client="Other (Demo)", iec="AAECO1111A")]}, as_of=AS_OF)
        self.assertEqual(len(multi["workspaces"]), 2)


class TestDemo(unittest.TestCase):
    def setUp(self):
        ed.reset_state()

    def test_demo_totals(self):
        result = ed.load_demo()
        self.assertEqual(len(result["workspaces"]), 2)
        patel = ed.evaluate_stored(client="Patel Exports (Demo)",
                                   fy="2026-27", iec="AAECP1234F")
        s = patel["summary"]
        self.assertEqual(s["shipments_total"], 6)
        self.assertEqual(s["incentives_stuck"], 1367400)
        self.assertEqual(s["stuck_by_category"]["incentives"], 269400)
        self.assertEqual(s["stuck_by_category"]["refunds"], 1098000)
        self.assertEqual(s["realization_open_amount"], 8835000)
        self.assertEqual(s["realization_overdue_amount"], 1500000)
        self.assertEqual(s["stuck_total"], 10202400)
        self.assertEqual(s["scrip_expiring_amount"], 84000)
        self.assertEqual(s["ebrc_pending"], 1)
        self.assertEqual(s["rfd_deficiency_open"], 2)
        self.assertEqual(s["obligations_open"], 4)
        self.assertTrue(patel["readiness"]["blocked"])
        self.assertFalse(s["signoff_complete"])
        # Re-loading demo dedupes rows.
        ed.load_demo()
        again = ed.evaluate_stored(client="Patel Exports (Demo)",
                                   fy="2026-27", iec="AAECP1234F")
        self.assertEqual(again["summary"]["shipments_total"], 6)
        self.assertEqual(again["summary"]["stuck_total"], 10202400)

    def test_demo_clean_workspace_ready(self):
        ed.load_demo()
        sharma = ed.evaluate_stored(client="Sharma Traders (Demo)",
                                    fy="2026-27", iec="AABCS5678D")
        self.assertEqual(sharma["readiness"]["status"], "ready")
        self.assertEqual(sharma["readiness"]["score"], 100.0)
        self.assertEqual(sharma["summary"]["stuck_total"], 0)
        self.assertTrue(sharma["signoff"]["complete"])
        self.assertEqual(sharma["exceptions"], [])

    def test_demo_csv_fixtures_parse(self):
        base = Path(ed.__file__).parent / "sample_data" / "phase6"
        for kind, fname in [("shipments", "shipments_patel.csv"),
                            ("incentives", "incentives_patel.csv"),
                            ("realizations", "realizations_patel.csv"),
                            ("obligations", "obligations_patel.csv"),
                            ("rfd", "rfd_patel.csv")]:
            parsed = ed.parse_csv_import(
                kind, (base / fname).read_text(),
                "Patel Exports (Demo)", "2026-27", iec="AAECP1234F",
                filename=fname)
            self.assertEqual(parsed["errors"], [], fname)
            self.assertGreater(parsed["rows"], 0, fname)


if __name__ == "__main__":
    unittest.main()
