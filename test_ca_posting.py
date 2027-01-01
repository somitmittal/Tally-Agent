"""Posting controls shared across local, hosted and mobile ingestion."""
import unittest
from unittest.mock import Mock

from connector_agent.tally_executor import make_tally_executor, JobExecutionError
from posting_checks import balanced, money, valid_date
from statutory_tools import apply_tds_to_voucher
from tally_client import TallyClient
from voucher_selection import eligibility_reasons


def voucher(*amounts):
    return {"date": "20260401", "voucher_type": "Journal", "party_ledger": "Books 1",
            "entries": [{"ledger": f"Books {i}", "amount": a} for i, a in enumerate(amounts)]}


class PostingChecks(unittest.TestCase):
    def test_decimal_balance(self):
        self.assertTrue(balanced(voucher(-0.30, 0.10, 0.20)["entries"]))
        for amounts in ((0, 0), (-1, .99), (-.005, .005), (None, 0), ("NaN", 1), ("Infinity", -1)):
            row = voucher(*amounts)
            self.assertFalse(balanced(row["entries"]))
            self.assertTrue(eligibility_reasons(row))
        for invalid in (True, "abc", "1.001", "Infinity", "NaN"):
            with self.assertRaises(ValueError):
                money(invalid)

    def test_dates_and_review(self):
        self.assertTrue(valid_date("20240229"))
        self.assertFalse(valid_date("20260229"))
        self.assertFalse(valid_date("20260431"))
        self.assertTrue(eligibility_reasons(dict(voucher(-1, 1), posting_blocked=True)))

    def test_no_implicit_books(self):
        c = TallyClient()
        c.send_request = Mock()
        c.list_open_companies = Mock(return_value=[{"name": "A"}, {"name": "B"}])
        self.assertFalse(c.get_company_info()["name"])
        for res in [c.post_voucher(voucher(-1, 1)), c.create_ledger("QA"), c.delete_ledger("QA")]:
            self.assertEqual(res["status"], "FAILED")
        c.send_request.assert_not_called()
        c.company = "Closed"
        self.assertFalse(c.get_company_info()["name"])

    def test_connector_preflight_has_no_side_effects(self):
        c = Mock()
        execute = make_tally_executor(client_factory=lambda _: c)
        def send(company, row):
            return execute({"job_type": "tally.post_voucher", "company_id": company,
                            "payload": {"voucher": row, "auto_create_masters": True}})
        c.list_open_companies.return_value = [{"name": "Test"}]
        c.fetch_master_ledgers.return_value = ["Cash"]
        for company, row in [("", voucher(-1, 1)), ("Closed", voucher(-1, 1)),
                             ("Test", dict(voucher(-1, 1), date="20260229")),
                             ("Test", voucher(-1, .99)), ("Test", voucher(-1.005, 1.005))]:
            with self.assertRaises(JobExecutionError):
                send(company, row)
        c.create_ledger.assert_not_called()
        c.post_voucher.assert_not_called()

    def test_xml_receipt_not_just_created_tag(self):
        c = TallyClient(company="Test")
        for xml in ("<CREATED>0</CREATED>", "<ALTERED>1</ALTERED>",
                    "<CREATED>1</CREATED><LINEERROR>Failed</LINEERROR>"):
            c.send_request = Mock(return_value=f"<RESPONSE>{xml}</RESPONSE>")
            self.assertEqual(c.post_voucher(voucher(-1, 1))["status"], "FAILED")

    def test_tds_applies_once_to_selected_party(self):
        row = voucher(-100, 40, 60)
        split = apply_tds_to_voucher(row, custom_rate=10)
        self.assertEqual([e["amount"] for e in split["entries"]], [-100, 30, 60, 10])
        self.assertTrue(balanced(split["entries"]))
        self.assertEqual(row["entries"][1]["amount"], 40)
        for bad in (split, dict(row, party_ledger="missing"), voucher(-100, 99)):
            with self.assertRaises(ValueError):
                apply_tds_to_voucher(bad)
        for rate in ("not numeric", "NaN", -5, 110):
            with self.assertRaises(ValueError):
                apply_tds_to_voucher(row, custom_rate=rate)
        with self.assertRaises(ValueError):
            apply_tds_to_voucher(row, section_code="unknown")

    def test_day_book_excludes_unbooked_rows_before_limit(self):
        c = TallyClient(company="Test")
        def xml(flag):
            return ("<VOUCHER>" + flag + "<ALLLEDGERENTRIES.LIST><LEDGERNAME>Cash</LEDGERNAME>"
                    "<AMOUNT>-1</AMOUNT></ALLLEDGERENTRIES.LIST>"
                    "<ALLLEDGERENTRIES.LIST><LEDGERNAME>Sales</LEDGERNAME>"
                    "<AMOUNT>1</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER>")
        c.send_request = Mock(return_value="<ENVELOPE>" + xml("<ISOPTIONAL>Yes</ISOPTIONAL>")
                              + xml("<ISCANCELLED>YES</ISCANCELLED>")
                              + xml("<REFERENCE>posted</REFERENCE>") + "</ENVELOPE>")
        self.assertEqual([r["reference"] for r in c.fetch_vouchers(limit=1)], ["posted"])
        c.send_request = Mock(return_value="<RESPONSE><LINEERROR>Failed</LINEERROR></RESPONSE>")
        with self.assertRaises(ValueError):
            c.fetch_vouchers(strict=True)

    def test_mis_credit_sale_partial_receipt_and_return(self):
        from datetime import datetime
        from mis_analytics import compute_mis_analytics

        def row(kind, date, left, right, amount):
            return dict(voucher_type=kind, date=date, party_ledger="Client",
                        entries=[dict(ledger=left, amount=-amount), dict(ledger=right, amount=amount)])

        rows = [row("Sales", "20260401", "Client", "Sales", 100),
                row("Sales", "20260625", "Client", "Sales", 50),
                row("Receipt", "20260626", "Bank", "Client", 80),
                row("Credit Note", "20260627", "Sales", "Client", 10),
                row("Contra", "20260628", "Cash", "Bank", 7)]
        data = compute_mis_analytics(rows, reference_date=datetime(2026, 7, 1))
        self.assertEqual(data["kpis"]["total_inflow"], 80)
        self.assertEqual(data["kpis"]["total_outflow"], 0)
        self.assertEqual(data["kpis"]["receivables_total"], 60)
        self.assertEqual(data["ageing"]["receivables"]["90_plus"], 10)
        self.assertEqual(data["ageing"]["receivables"]["0_30"], 50)
        self.assertEqual(data["top_incomes"], [{"ledger": "Sales", "amount": 140}])
