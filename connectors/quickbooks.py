"""QuickBooks Online adapter — OAuth 2.0 REST (real API).

Docs: https://developer.intuit.com/app/developer/qbo/docs/api/accounting
Auth: Bearer access token + realm (company) id. Sandbox base URL selectable.
Idempotency: QBO's native `requestid` query parameter = our idempotency key,
so Intuit itself de-duplicates retries; PrivateNote also carries the key.
Journal/payment/receipt/contra -> JournalEntry; sales -> Invoice; purchase -> Bill.
Account ids: lines should carry ledger_id from fetch_masters(); name-only lines
are sent with name and QBO will reject unknown accounts (surfaced as ValidationError).
"""
from __future__ import annotations
from typing import Optional
from urllib.parse import quote, urlencode
from .base import BaseConnector, ConnectorStatus, CredentialSlot
from .schema import Company, ConnectionStatus, Master, NormalisedVoucher, PushResult, VoucherLine, VoucherType

class QuickBooksConnector(BaseConnector):
    name, display_name = "quickbooks_online", "QuickBooks Online"
    status = ConnectorStatus.LIVE_CAPABLE
    notes = "OAuth REST; native requestid idempotency. Set sandbox=true for the sandbox company."
    credential_slots = (
        CredentialSlot("access_token", "QBO_ACCESS_TOKEN", secret=True),
        CredentialSlot("realm_id", "QBO_REALM_ID", help="Company (realm) id from the OAuth flow"),
        CredentialSlot("sandbox", "QBO_SANDBOX", required=False, help="'true' for sandbox"),
        CredentialSlot("minor_version", "QBO_MINOR_VERSION", required=False, help="Default 75"),
    )
    def _base(self) -> str:
        self.require("access_token", "realm_id")
        host = ("https://sandbox-quickbooks.api.intuit.com"
                if str(self.credential("sandbox")).lower() == "true"
                else "https://quickbooks.api.intuit.com")
        return f"{host}/v3/company/{self.credential('realm_id')}"
    def _call(self, method: str, path: str, *, params: Optional[dict] = None,
              body: Optional[dict] = None) -> dict:
        q = {"minorversion": self.credential("minor_version") or "75", **(params or {})}
        return self.http(method, f"{self._base()}{path}?{urlencode(q)}",
                         headers={"Authorization": f"Bearer {self.credential('access_token')}"},
                         json_body=body).json()
    def _query(self, sql: str) -> dict:
        return self._call("GET", "/query", params={"query": sql}).get("QueryResponse", {})

    def test_connection(self) -> ConnectionStatus:
        companies = self.list_companies()
        return ConnectionStatus(True, self.name, "Connected to QuickBooks Online",
                                company=companies[0].name if companies else "")
    def list_companies(self) -> list[Company]:
        info = self._call("GET", f"/companyinfo/{self.credential('realm_id')}").get("CompanyInfo", {})
        return [Company(name=info.get("CompanyName", ""), external_id=str(info.get("Id") or self.credential("realm_id")),
                        currency=(info.get("CurrencyRef") or {}).get("value") or "INR", raw=info)]
    def fetch_masters(self, company_id=None) -> list[Master]:
        masters = [Master(name=a["Name"], kind="ledger", external_id=str(a["Id"]),
                          parent=a.get("AccountType") or "", raw=a)
                   for a in self._query("SELECT * FROM Account MAXRESULTS 1000").get("Account", [])]
        for entity, kind in (("Customer", "customer"), ("Vendor", "vendor")):
            masters += [Master(name=r.get("DisplayName", ""), kind=kind, external_id=str(r["Id"]), raw=r)
                        for r in self._query(f"SELECT * FROM {entity} MAXRESULTS 1000").get(entity, [])]
        return masters
    def push_vouchers(self, vouchers, company_id=None) -> list[PushResult]:
        results = []
        for v in vouchers:
            params = {"requestid": v.idempotency_key}  # Intuit-side de-duplication
            if v.voucher_type == VoucherType.SALES:
                body = {"CustomerRef": {"value": v.party_id, "name": v.party},
                        "TxnDate": v.date.isoformat(), "DocNumber": v.reference[:21] or None,
                        "PrivateNote": f"{v.idempotency_key} {v.narration}".strip(),
                        "Line": [{"DetailType": "SalesItemLineDetail", "Amount": float(l.amount),
                                  "Description": l.ledger,
                                  "SalesItemLineDetail": {"ItemRef": {"value": l.ledger_id or "1"}}}
                                 for l in v.lines if l.credit]}
                created = self._call("POST", "/invoice", params=params, body=body).get("Invoice", {})
            elif v.voucher_type == VoucherType.PURCHASE:
                body = {"VendorRef": {"value": v.party_id, "name": v.party},
                        "TxnDate": v.date.isoformat(), "DocNumber": v.reference[:21] or None,
                        "PrivateNote": f"{v.idempotency_key} {v.narration}".strip(),
                        "Line": [{"DetailType": "AccountBasedExpenseLineDetail", "Amount": float(l.amount),
                                  "Description": l.ledger,
                                  "AccountBasedExpenseLineDetail": {
                                      "AccountRef": {"value": l.ledger_id, "name": l.ledger}}}
                                 for l in v.lines if l.debit]}
                created = self._call("POST", "/bill", params=params, body=body).get("Bill", {})
            else:
                body = {"TxnDate": v.date.isoformat(),
                        "PrivateNote": f"{v.idempotency_key} {v.narration}".strip(),
                        "Line": [{"DetailType": "JournalEntryLineDetail", "Amount": float(l.amount),
                                  "Description": l.narration or l.ledger,
                                  "JournalEntryLineDetail": {
                                      "PostingType": "Debit" if l.debit else "Credit",
                                      "AccountRef": {"value": l.ledger_id, "name": l.ledger}}}
                                 for l in v.lines]}
                created = self._call("POST", "/journalentry", params=params, body=body).get("JournalEntry", {})
            results.append(PushResult(v.idempotency_key, "created",
                                      str(created.get("Id")) if created.get("Id") else None))
        return results
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None) -> list[NormalisedVoucher]:
        where = []
        if date_from: where.append(f"TxnDate >= '{date_from.isoformat()}'")
        if date_to: where.append(f"TxnDate <= '{date_to.isoformat()}'")
        sql = "SELECT * FROM JournalEntry" + (f" WHERE {' AND '.join(where)}" if where else "") + " MAXRESULTS 1000"
        out = []
        for je in self._query(sql).get("JournalEntry", []):
            lines = []
            for l in je.get("Line", []):
                d = l.get("JournalEntryLineDetail") or {}
                ref = d.get("AccountRef") or {}
                amt = l.get("Amount") or 0
                lines.append(VoucherLine(ledger=ref.get("name") or str(ref.get("value") or "Ledger"),
                                         ledger_id=str(ref["value"]) if ref.get("value") else None,
                                         debit=amt if d.get("PostingType") == "Debit" else 0,
                                         credit=amt if d.get("PostingType") == "Credit" else 0))
            if len(lines) < 2: continue
            note = je.get("PrivateNote") or ""
            key = note.split()[0] if note.startswith("tb-") else ""
            out.append(NormalisedVoucher(VoucherType.JOURNAL, je["TxnDate"], lines,
                                         reference=je.get("DocNumber") or "", narration=note,
                                         idempotency_key=key, source=self.name,
                                         external_id=str(je["Id"]), raw=je))
        return out
