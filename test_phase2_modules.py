#!/usr/bin/env python3
"""Phase 2 tests: imports, contacts, reply tracking (synthetic data).

Run: python -m unittest test_phase2_modules -v
"""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from ecosystem_phase2 import (
    add_timeline_event, commit_import, followup_list, list_contacts,
    load_phase2_demo, match_contact, parse_amount, parse_date,
    parse_import, phase2_queue, save_contact,
)

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "sample_data" / "phase2"
CLIENT = "Sharma Traders (Demo)"
AS_OF = date(2026, 12, 21)


def _parse(kind, name, client=CLIENT, direction="auto"):
    return parse_import(kind, name, (FIX / name).read_bytes(), client,
                        direction)


class ScalarTests(unittest.TestCase):
    def test_indian_amounts(self):
        self.assertEqual(parse_amount("1,20,000.00"), 120000.0)
        self.assertEqual(parse_amount("₹5,00,000 Dr"), 500000.0)
        self.assertEqual(parse_amount("(1,000)"), -1000.0)
        self.assertEqual(parse_amount("2,500 Cr"), -2500.0)
        self.assertIsNone(parse_amount("abc"))

    def test_indian_dates(self):
        self.assertEqual(parse_date("08-11-2026"), date(2026, 11, 8))
        self.assertEqual(parse_date("20/11/2026"), date(2026, 11, 20))
        self.assertEqual(parse_date("10-Nov-2026"), date(2026, 11, 10))
        self.assertEqual(parse_date("20261110"), date(2026, 11, 10))
        self.assertEqual(parse_date("15-Sep-2026"), date(2026, 9, 15))


class ParserTests(unittest.TestCase):
    def test_gstr2b_sections_and_items_tax(self):
        result = _parse("gstr2b", "gstr2b_sharma.json")
        self.assertEqual(result["summary"]["accepted"], 5)
        by_ref = {r["invoice_no"]: r for r in result["rows"]}
        # Items-only tax summed; invoice totals preferred.
        self.assertEqual(by_ref["ST-881"]["itc_amount"], 36000.0)
        self.assertEqual(by_ref["TT-309"]["itc_available"], "N")
        self.assertEqual(by_ref["CN-9"]["itc_amount"], -1800.0)
        self.assertEqual(by_ref["ISD-1"]["doc_type"], "isd")
        self.assertEqual(by_ref["7654321"]["doc_type"], "impg")
        self.assertEqual(result["meta"]["period"], "112026")

    def test_purchase_register_errors_and_duplicate(self):
        result = _parse("purchase_register", "purchase_register_sharma.csv")
        self.assertEqual(result["summary"]["accepted"], 4)
        self.assertEqual(result["summary"]["duplicates_in_file"], 1)
        self.assertEqual(result["summary"]["errors"], 1)
        self.assertTrue(any("GSTIN" in w["message"]
                            for w in result["warnings"]))

    def test_26as_caret_parts(self):
        result = _parse("form26as", "form26as_sharma.txt")
        rows = result["rows"]
        self.assertEqual(len(rows), 2)  # Part C challan excluded
        self.assertEqual(rows[0]["deductor"], "BigRetail Ltd")
        self.assertEqual(rows[0]["tds_credit"], 40000.0)
        self.assertEqual(rows[1]["deductor"], "EuroMart India")
        self.assertEqual(rows[1]["quarter"], "Q2")

    def test_ais_grid_detail_not_double_counted(self):
        result = _parse("ais", "ais_sharma.json")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["tds_credit"], 40000.0)  # deposited, not deducted
        self.assertEqual(row["deductor_tan"], "MUMB12345E")

    def test_ais_encrypted_blob_rejected_with_guidance(self):
        with self.assertRaises(ValueError) as ctx:
            parse_import("ais", "ais.json", b"a1b2c3deadbeef", CLIENT)
        self.assertIn("AIS Utility", str(ctx.exception))

    def test_tally_xml_payables_jd_due_date(self):
        result = _parse("tally_outstanding",
                        "tally_outstanding_payables.xml")
        self.assertEqual(result["summary"]["accepted"], 2)
        tiny = [r for r in result["rows"] if r["vendor"] == "Tiny Tools"][0]
        self.assertEqual(tiny["due_date"], "2026-12-25")
        self.assertEqual(tiny["_collection"], "payables")

    def test_tally_excel_fill_down_and_dr_amounts(self):
        result = _parse("tally_outstanding",
                        "tally_outstanding_receivables.xlsx",
                        direction="receivables")
        self.assertEqual(result["summary"]["accepted"], 3)
        pe = [r for r in result["rows"] if r["invoice_no"] == "PE-540"][0]
        self.assertEqual(pe["customer"], "EuroMart India")  # fill-down
        self.assertEqual(pe["amount"], 920000.0)

    def test_ageing_messy_headers(self):
        result = _parse("receivables_ageing",
                        "receivables_ageing_sharma.csv",
                        direction="receivables")
        self.assertEqual(result["summary"]["accepted"], 4)
        self.assertEqual(result["summary"]["duplicates_in_file"], 1)
        self.assertEqual(result["summary"]["errors"], 1)

    def test_ageing_matrix(self):
        result = _parse("receivables_ageing", "ageing_matrix_patel.csv",
                        client="Patel Exports (Demo)",
                        direction="receivables")
        self.assertEqual(result["summary"]["accepted"], 2)
        euro = [r for r in result["rows"]
                if r["customer"] == "EuroMart GmbH"][0]
        self.assertEqual(euro["amount"], 1200000.0)
        self.assertEqual(euro["ageing_buckets"]["90+"], 600000.0)

    def test_contacts_import_validation(self):
        result = _parse("contacts", "contacts.csv")
        self.assertEqual(result["summary"]["accepted"], 5)
        self.assertEqual(result["summary"]["errors"], 1)  # bad GSTIN


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name) / "phase2.json"
        self.stuck = Path(self.tmp.name) / "stuck.json"
        self.demo = load_phase2_demo(state_path=self.state,
                                     stuck_state_path=self.stuck,
                                     as_of=AS_OF)

    def tearDown(self):
        self.tmp.cleanup()

    def test_demo_queue_totals(self):
        summary = self.demo["summary"]
        self.assertEqual(summary["open_items"], 9)
        self.assertEqual(summary["total_at_stake"], 3105500.0)
        sources = {i["source"] for i in self.demo["items"]}
        self.assertEqual(sources, {"gst_itc", "tds_mismatch",
                                   "receivable", "ap_43bh"})
        # Blocked ITC: missing in 2B + itcavl=N + no-GSTIN supplier.
        itc = [i for i in self.demo["items"] if i["source"] == "gst_itc"]
        self.assertEqual(len(itc), 3)
        self.assertTrue(any("not available" in i["reason"] for i in itc))
        # TDS mismatch not double-counted across 26AS + AIS.
        tds = {i["counterparty"]: i["amount_at_stake"]
               for i in self.demo["items"] if i["source"] == "tds_mismatch"}
        self.assertEqual(tds["BigRetail Ltd"], 60000.0)

    def test_reimport_dedupes(self):
        again = load_phase2_demo(state_path=self.state,
                                 stuck_state_path=self.stuck, as_of=AS_OF)
        self.assertTrue(all(i["added"] == 0
                            for i in again["demo_imports"]))
        self.assertEqual(again["summary"]["total_at_stake"], 3105500.0)

    def test_contact_matching_and_unmatched(self):
        matched = {i["counterparty"] for i in self.demo["items"]
                   if i["contact_match"] == "matched"}
        self.assertTrue({"Metro Packaging", "BigRetail Ltd",
                         "Tiny Tools"} <= matched)
        unmatched = {u["counterparty"]
                     for u in self.demo["unmatched_counterparties"]}
        self.assertIn("EuroMart India", unmatched)
        self.assertTrue(all(c.get("id") for c in
                            list_contacts(state_path=self.state)))
        # Fuzzy candidate surfaces for a typo'd contact name.
        contacts = list_contacts(state_path=self.state)
        exact, candidate = match_contact(contacts, "Metro Packagng")
        self.assertIsNone(exact)
        self.assertIsNotNone(candidate)

    def test_contact_crud_and_validation(self):
        contact = save_contact(
            {"name": "EuroMart India", "type": "customer",
             "client": CLIENT, "email": "ap@euromart.example",
             "phone": "9820055555"}, state_path=self.state)
        self.assertTrue(contact["id"])
        with self.assertRaises(ValueError):
            save_contact({"name": "Bad", "gstin": "27BAD"},
                         state_path=self.state)
        with self.assertRaises(ValueError):
            save_contact({"name": "Metro Clone",
                          "gstin": "27AAQCM4567R1Z8"},
                         state_path=self.state)
        queue = phase2_queue(as_of=AS_OF, state_path=self.state,
                             stuck_state_path=self.stuck)
        euro = [i for i in queue["items"]
                if i["counterparty"] == "EuroMart India"][0]
        self.assertEqual(euro["contact_match"], "matched")

    def test_reply_tracking_lifecycle_and_followups(self):
        item = [i for i in self.demo["items"]
                if i["counterparty"] == "BigRetail Ltd"
                and i["source"] == "receivable"][0]
        add_timeline_event(
            {"item_id": item["id"], "event_type": "chase_sent",
             "client": CLIENT, "counterparty": "BigRetail Ltd",
             "event_date": "2026-12-01", "current_status": "new"},
            state_path=self.state, stuck_state_path=self.stuck)
        add_timeline_event(
            {"item_id": item["id"], "event_type": "promise",
             "event_date": "2026-12-05", "promise_date": "2026-12-15",
             "amount_promised": 500000, "current_status": "chasing"},
            state_path=self.state, stuck_state_path=self.stuck)
        followups = followup_list(as_of=AS_OF, state_path=self.state)
        self.assertTrue(any(f["item_id"] == item["id"]
                            and any("promise" in r for r in f["reasons"])
                            for f in followups))
        add_timeline_event(
            {"item_id": item["id"], "event_type": "partial_recovery",
             "event_date": "2026-12-18", "amount_recovered": 200000,
             "evidence_note": "Bank credit UTR synthetic",
             "next_follow_up": "2026-12-28",
             "current_status": "promised"},
            state_path=self.state, stuck_state_path=self.stuck)
        with self.assertRaises(ValueError):
            add_timeline_event(
                {"item_id": item["id"], "event_type": "recovered",
                 "amount_recovered": 300000,
                 "current_status": "promised"},
                state_path=self.state, stuck_state_path=self.stuck)
        event = add_timeline_event(
            {"item_id": item["id"], "event_type": "recovered",
             "event_date": "2026-12-20", "amount_recovered": 300000,
             "evidence_note": "Bank credit UTR synthetic 2",
             "current_status": "promised"},
            state_path=self.state, stuck_state_path=self.stuck)
        self.assertEqual(event["cumulative_recovered"], 500000.0)
        with self.assertRaises(ValueError):
            add_timeline_event(
                {"item_id": item["id"], "event_type": "chase_sent",
                 "current_status": "recovered"},
                state_path=self.state, stuck_state_path=self.stuck)
        queue = phase2_queue(as_of=AS_OF, state_path=self.state,
                             stuck_state_path=self.stuck)
        self.assertEqual(queue["summary"]["total_recovered"], 500000.0)
        self.assertEqual(queue["summary"]["open_items"], 8)


if __name__ == "__main__":
    unittest.main()
