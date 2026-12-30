"""Connector tests — mock transports only. No real credentials, no network, no spend.
Run: python3 -m pytest test_connectors.py -q   (or: python3 -m unittest test_connectors)
"""
import json, os, tempfile, unittest, xmlrpc.client
from datetime import date
from decimal import Decimal

from connectors import (AuthenticationError, ConfigurationError, HttpResponse, MockTransport,
                        NormalisedVoucher, RateLimitError, UnsupportedOperationError,
                        ValidationError, VoucherLine, VoucherType, create_connector,
                        list_connectors, redact, status_table)
from connectors.errors import map_http_error

SECRET = "super-secret-token-12345"

def sample_voucher(**kw):
    return NormalisedVoucher(VoucherType.PURCHASE, date(2026, 4, 5),
        [VoucherLine("Purchase Account", debit=10000, ledger_id="11"),
         VoucherLine("Input IGST", debit=1800, ledger_id="12"),
         VoucherLine("Acme Traders", credit=11800, ledger_id="13")],
        party="Acme Traders", party_id="42", reference="INV-9", narration="April purchase", **kw)

class SchemaTests(unittest.TestCase):
    def test_balanced_and_idempotency_stable(self):
        a, b = sample_voucher(), sample_voucher()
        self.assertEqual(a.idempotency_key, b.idempotency_key)
        self.assertTrue(a.idempotency_key.startswith("tb-"))
        self.assertEqual(a.total, Decimal("11800"))
    def test_unbalanced_rejected(self):
        with self.assertRaises(ValidationError):
            NormalisedVoucher("journal", "2026-04-01",
                              [VoucherLine("A", debit=100), VoucherLine("B", credit=90)])
    def test_roundtrip_dict(self):
        v = sample_voucher()
        self.assertEqual(NormalisedVoucher.from_dict(v.to_dict()).idempotency_key, v.idempotency_key)
    def test_redact_and_error_mapping(self):
        self.assertNotIn(SECRET, redact(f"Authorization: Bearer {SECRET}", [SECRET]))
        self.assertNotIn(SECRET, str(map_http_error("x", 401, f"bad {SECRET}", secrets=[SECRET])))
        self.assertIsInstance(map_http_error("x", 401), AuthenticationError)
        e = map_http_error("x", 429, retry_after=30)
        self.assertIsInstance(e, RateLimitError); self.assertTrue(e.retryable); self.assertEqual(e.retry_after, 30)

class RegistryTests(unittest.TestCase):
    def test_honest_statuses(self):
        by_name = {c["name"]: c["status"] for c in list_connectors()}
        self.assertEqual(by_name, {
            "odoo": "live_capable", "zoho_books": "live_capable",
            "quickbooks_online": "live_capable", "xero": "live_capable",
            "busy": "file_import", "marg": "file_import", "vyapar": "file_import",
            "excel_csv": "file_import", "bank_statement_csv": "file_import",
            "gst_portal_export": "file_import"})
        self.assertIn("file_import", status_table())
    def test_unknown_and_missing_credentials(self):
        with self.assertRaises(ConfigurationError): create_connector("nope")
        with self.assertRaises(ConfigurationError):
            create_connector("xero", {}).test_connection()  # no token -> clear config error, no network

class OdooTests(unittest.TestCase):
    def _transport(self, existing=None):
        def handler(req):
            payload = req.json_body()["params"]
            service, method, args = payload["service"], payload["method"], payload["args"]
            if service == "common": return HttpResponse.from_json({"result": 7})
            model, m = args[3], args[4]
            if model == "res.company": return HttpResponse.from_json({"result": [
                {"id": 1, "name": "Acme India", "currency_id": [1, "INR"], "vat": "27ABCDE1234F1Z5"}]})
            if model == "account.account": return HttpResponse.from_json({"result": [
                {"id": 11, "name": "Purchase Account", "code": "5100", "account_type": "expense"}]})
            if model == "res.partner": return HttpResponse.from_json({"result": [
                {"id": 42, "name": "Acme Traders", "vat": "", "customer_rank": 0, "supplier_rank": 1}]})
            if model == "account.move" and m == "search": return HttpResponse.from_json({"result": existing or []})
            if model == "account.move" and m == "create": return HttpResponse.from_json({"result": 99})
            if model == "account.move": return HttpResponse.from_json({"result": [
                {"id": 99, "name": "BILL/1", "date": "2026-04-05", "ref": "tb-abc", "move_type": "in_invoice",
                 "partner_id": [42, "Acme Traders"], "narration": "", "line_ids": [1, 2]}]})
            if model == "account.move.line": return HttpResponse.from_json({"result": [
                {"id": 1, "name": "x", "account_id": [11, "Purchase Account"], "debit": 11800, "credit": 0},
                {"id": 2, "name": "y", "account_id": [13, "Acme Traders"], "debit": 0, "credit": 11800}]})
            raise AssertionError((model, m))
        return MockTransport([("POST", "/jsonrpc", handler)])
    def _conn(self, t):
        return create_connector("odoo", {"base_url": "https://acme.odoo.com", "database": "acme",
                                         "username": "a@b.c", "api_key": SECRET}, t)
    def test_full_flow(self):
        t = self._transport(); c = self._conn(t)
        self.assertTrue(c.test_connection().ok)
        self.assertEqual(c.list_companies()[0].name, "Acme India")
        masters = c.fetch_masters()
        self.assertEqual({m.kind for m in masters}, {"ledger", "vendor"})
        v = sample_voucher()
        [r] = c.push_vouchers([v]); self.assertEqual((r.status, r.external_id), ("created", "99"))
        create_args = [r.json_body()["params"]["args"] for r in t.requests
                       if r.json_body()["params"]["args"][3:5] == ["account.move", "create"]][0]
        self.assertEqual(create_args[5][0]["ref"], v.idempotency_key)
        fetched = c.fetch_vouchers(); self.assertEqual(fetched[0].external_id, "99")
        self.assertNotIn(SECRET, repr(c))
    def test_duplicate_not_reposted_and_xmlrpc(self):
        t = self._transport(existing=[55]); c = self._conn(t)
        [r] = c.push_vouchers([sample_voucher()])
        self.assertEqual((r.status, r.external_id), ("duplicate", "55"))
        # XML-RPC protocol path
        def xml_handler(req):
            params, method = xmlrpc.client.loads(req.body)
            return HttpResponse(200, xmlrpc.client.dumps((7,), methodresponse=True).encode())
        c2 = create_connector("odoo", {"base_url": "https://acme.odoo.com", "database": "acme",
                                       "username": "a@b.c", "api_key": SECRET, "protocol": "xmlrpc"},
                              MockTransport([("POST", "/xmlrpc/2/common", xml_handler)]))
        self.assertTrue(c2.test_connection().ok)

class ZohoTests(unittest.TestCase):
    def test_flow_with_refresh_and_duplicate(self):
        def handler(req):
            if "oauth/v2/token" in req.url:
                self.assertIn("refresh_token", req.body.decode())
                return HttpResponse.from_json({"access_token": SECRET})
            self.assertEqual(req.headers["Authorization"], f"Zoho-oauthtoken {SECRET}")
            if req.url.endswith("/organizations") or "/organizations?" in req.url:
                return HttpResponse.from_json({"organizations": [
                    {"organization_id": 123, "name": "Acme", "currency_code": "INR"}]})
            if "/chartofaccounts" in req.url: return HttpResponse.from_json({"chartofaccounts": [
                {"account_id": 11, "account_name": "Purchase Account", "account_type": "expense"}]})
            if "/contacts" in req.url: return HttpResponse.from_json({"contacts": [
                {"contact_id": 42, "contact_name": "Acme Traders", "contact_type": "vendor", "gst_no": "27X"}]})
            if req.method == "GET" and "/bills" in req.url:
                return HttpResponse.from_json({"bills": []})
            if req.method == "POST" and "/bills" in req.url:
                body = req.json_body()
                self.assertTrue(body["reference_number"].startswith("tb-"))
                return HttpResponse.from_json({"bill": {"bill_id": 777}})
            if "/journals/5" in req.url: return HttpResponse.from_json({"journal": {
                "journal_id": 5, "journal_date": "2026-04-05", "reference_number": "tb-zz",
                "line_items": [{"account_id": 11, "account_name": "Rent", "debit_or_credit": "debit", "amount": 5000},
                               {"account_id": 12, "account_name": "Bank", "debit_or_credit": "credit", "amount": 5000}]}})
            if "/journals" in req.url: return HttpResponse.from_json({"journals": [
                {"journal_id": 5, "journal_date": "2026-04-05"}]})
            raise AssertionError(req.url)
        c = create_connector("zoho_books", {"refresh_token": "r", "client_id": "cid",
                                            "client_secret": SECRET, "organization_id": "123"},
                             MockTransport([("POST", "oauth/v2/token", handler),
                                            ("GET", "zohoapis.in", handler), ("POST", "zohoapis.in", handler)]))
        self.assertEqual(c.list_companies()[0].external_id, "123")
        self.assertEqual(len(c.fetch_masters()), 2)
        [r] = c.push_vouchers([sample_voucher()]); self.assertEqual(r.external_id, "777")
        self.assertEqual(c.fetch_vouchers()[0].total, Decimal("5000"))

class QuickBooksTests(unittest.TestCase):
    def test_flow_and_requestid_idempotency(self):
        def handler(req):
            self.assertEqual(req.headers["Authorization"], f"Bearer {SECRET}")
            if "/companyinfo/" in req.url: return HttpResponse.from_json({"CompanyInfo": {
                "Id": "934", "CompanyName": "Acme US", "CurrencyRef": {"value": "USD"}}})
            if "/query" in req.url:
                if "FROM Account" in req.url or "FROM+Account" in req.url:
                    return HttpResponse.from_json({"QueryResponse": {"Account": [
                        {"Id": "11", "Name": "Purchase Account", "AccountType": "Expense"}]}})
                if "JournalEntry" in req.url:
                    return HttpResponse.from_json({"QueryResponse": {"JournalEntry": [{
                        "Id": "31", "TxnDate": "2026-04-05", "PrivateNote": "tb-zz rent",
                        "Line": [{"Amount": 5000, "JournalEntryLineDetail": {"PostingType": "Debit",
                                  "AccountRef": {"value": "11", "name": "Rent"}}},
                                 {"Amount": 5000, "JournalEntryLineDetail": {"PostingType": "Credit",
                                  "AccountRef": {"value": "12", "name": "Bank"}}}]}]}})
                return HttpResponse.from_json({"QueryResponse": {}})
            if "/bill" in req.url:
                self.assertIn("requestid=tb-", req.url)
                return HttpResponse.from_json({"Bill": {"Id": "88"}})
            raise AssertionError(req.url)
        c = create_connector("quickbooks_online", {"access_token": SECRET, "realm_id": "934", "sandbox": "true"},
                             MockTransport([("GET", "sandbox-quickbooks", handler),
                                            ("POST", "sandbox-quickbooks", handler)]))
        self.assertEqual(c.list_companies()[0].name, "Acme US")
        self.assertEqual(c.fetch_masters()[0].external_id, "11")
        [r] = c.push_vouchers([sample_voucher()]); self.assertEqual(r.external_id, "88")
        self.assertEqual(c.fetch_vouchers()[0].idempotency_key, "tb-zz")

class XeroTests(unittest.TestCase):
    def test_flow_and_idempotency_header(self):
        def handler(req):
            self.assertEqual(req.headers["Authorization"], f"Bearer {SECRET}")
            if req.url.endswith("/connections"): return HttpResponse.from_json([
                {"tenantId": "t-1", "tenantName": "Acme NZ"}])
            self.assertEqual(req.headers["Xero-tenant-id"], "t-1")
            if "/Accounts" in req.url: return HttpResponse.from_json({"Accounts": [
                {"AccountID": "a1", "Name": "Purchases", "Type": "EXPENSE"}]})
            if "/Contacts" in req.url: return HttpResponse.from_json({"Contacts": [
                {"ContactID": "c1", "Name": "Acme Traders", "IsSupplier": True}]})
            if req.method == "POST" and "/Invoices" in req.url:
                self.assertTrue(req.headers["Idempotency-Key"].startswith("tb-"))
                self.assertEqual(req.json_body()["Invoices"][0]["Type"], "ACCPAY")
                return HttpResponse.from_json({"Invoices": [{"InvoiceID": "inv-1"}]})
            if "/ManualJournals" in req.url: return HttpResponse.from_json({"ManualJournals": [{
                "ManualJournalID": "mj-1", "Date": "2026-04-05", "Narration": "tb-zz rent",
                "JournalLines": [{"AccountCode": "400", "Description": "Rent", "LineAmount": 5000},
                                 {"AccountCode": "090", "Description": "Bank", "LineAmount": -5000}]}]})
            raise AssertionError(req.url)
        c = create_connector("xero", {"access_token": SECRET, "tenant_id": "t-1"},
                             MockTransport([("GET", "api.xero.com", handler), ("POST", "api.xero.com", handler)]))
        self.assertEqual(c.list_companies()[0].external_id, "t-1")
        self.assertEqual(len(c.fetch_masters()), 2)
        [r] = c.push_vouchers([sample_voucher()]); self.assertEqual(r.external_id, "inv-1")
        self.assertEqual(c.fetch_vouchers()[0].total, Decimal("5000"))
    def test_auth_error_never_leaks_secret(self):
        c = create_connector("xero", {"access_token": SECRET, "tenant_id": "t-1"},
                             MockTransport([("GET", "api.xero.com",
                                             HttpResponse(401, f"bad token {SECRET}".encode()))]))
        with self.assertRaises(AuthenticationError) as ctx: c.list_companies()
        self.assertNotIn(SECRET, str(ctx.exception))

class FileImportTests(unittest.TestCase):
    def test_excel_csv_roundtrip_and_template(self):
        c = create_connector("excel_csv", {"company_name": "Acme"})
        self.assertIn("no API", c.test_connection().message)
        self.assertEqual(c.list_companies()[0].name, "Acme")
        [r] = c.push_vouchers([sample_voucher()])
        self.assertEqual(r.status, "exported")
        back = create_connector("excel_csv", {"input_bytes": c.last_export}).fetch_vouchers()
        self.assertEqual(back[0].idempotency_key, sample_voucher().idempotency_key)
        self.assertEqual(back[0].total, Decimal("11800"))
        self.assertIn(b"Sample Supplier", c.template())
        # xlsx roundtrip (Vyapar)
        vy = create_connector("vyapar", {}); vy.push_vouchers([sample_voucher()])
        back2 = create_connector("vyapar", {"input_bytes": vy.last_export}).fetch_vouchers()
        self.assertEqual(back2[0].total, Decimal("11800"))
        self.assertTrue(vy.template()[:2] == b"PK")
        # Marg CSV
        marg = create_connector("marg", {}); marg.push_vouchers([sample_voucher()])
        self.assertIn(b"Acme Traders", marg.last_export)
    def test_output_path_written(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "busy.xml")
            c = create_connector("busy", {"output_path": path})
            [r] = c.push_vouchers([sample_voucher()])
            self.assertEqual(r.export_path, path)
            back = create_connector("busy", {"input_path": path}).fetch_vouchers()
            self.assertEqual(back[0].total, Decimal("11800"))
            self.assertEqual(back[0].party, "Acme Traders")
            masters = create_connector("busy", {"input_path": path}).fetch_masters()
            self.assertIn("Purchase Account", {m.name for m in masters})
    def test_bank_statement_csv(self):
        csv_text = ("HDFC Bank Statement\nAccount No: XXXX1234\n"
                    "Date,Narration,Withdrawal,Deposit,Balance\n"
                    "05/04/2026,UPI/RENT PAYMENT,5000,,95000\n"
                    "06/04/2026,NEFT CR SALARY,,100000,195000\n")
        c = create_connector("bank_statement_csv", {"input_text": csv_text, "bank_ledger": "HDFC Bank"})
        vs = c.fetch_vouchers()
        self.assertEqual([v.voucher_type for v in vs], [VoucherType.PAYMENT, VoucherType.RECEIPT])
        self.assertEqual(vs[0].total, Decimal("5000")); self.assertEqual(vs[1].total, Decimal("100000"))
        with self.assertRaises(UnsupportedOperationError): c.push_vouchers(vs)
    def test_gst_2b_json_and_csv(self):
        doc = {"data": {"rtntype": "GSTR2B", "docdata": {"b2b": [{
            "ctin": "27ABCDE1234F1Z5", "trdnm": "Acme Traders",
            "inv": [{"inum": "INV-9", "idt": "05-04-2026", "val": 11800,
                     "items": [{"txval": 10000, "igst": 1800, "cgst": 0, "sgst": 0}]}]}]}}}
        c = create_connector("gst_portal_export", {"input_text": json.dumps(doc)})
        [v] = c.fetch_vouchers()
        self.assertEqual(v.voucher_type, VoucherType.PURCHASE); self.assertEqual(v.total, Decimal("11800"))
        self.assertEqual(v.reference, "INV-9")
        csv_text = ("gstin,party,invoice_no,date,taxable,igst,cgst,sgst,total,type\n"
                    "27ABCDE1234F1Z5,Beta LLP,S-1,2026-04-06,20000,0,1800,1800,23600,sales\n")
        [s] = create_connector("gst_portal_export", {"input_text": csv_text}).fetch_vouchers()
        self.assertEqual(s.voucher_type, VoucherType.SALES); self.assertEqual(s.total, Decimal("23600"))
        with self.assertRaises(UnsupportedOperationError): c.push_vouchers([v])

if __name__ == "__main__":
    unittest.main(verbosity=2)
