"""Xero adapter — OAuth 2.0 REST (real API).

Docs: https://developer.xero.com/documentation/api/accounting/overview
Auth: Bearer access token + Xero-tenant-id header (organisation id).
Idempotency: Xero's native `Idempotency-Key` header = our idempotency key.
Sales/purchase -> Invoices (ACCREC/ACCPAY); journal-like -> ManualJournals.
"""
from __future__ import annotations
from typing import Optional
from urllib.parse import urlencode
from .base import BaseConnector, ConnectorStatus, CredentialSlot
from .schema import Company, ConnectionStatus, Master, NormalisedVoucher, PushResult, VoucherLine, VoucherType

class XeroConnector(BaseConnector):
    name, display_name = "xero", "Xero"
    status = ConnectorStatus.LIVE_CAPABLE
    notes = "OAuth REST; native Idempotency-Key header. Tenant id from list_companies()."
    credential_slots = (
        CredentialSlot("access_token", "XERO_ACCESS_TOKEN", secret=True),
        CredentialSlot("tenant_id", "XERO_TENANT_ID", required=False,
                       help="Organisation tenant id; discover via list_companies()"),
    )
    def _headers(self, tenant: Optional[str] = None, extra: Optional[dict] = None) -> dict:
        self.require("access_token")
        h = {"Authorization": f"Bearer {self.credential('access_token')}", **(extra or {})}
        tid = tenant or self.credential("tenant_id")
        if tid: h["Xero-tenant-id"] = tid
        return h
    def _call(self, method: str, path: str, *, tenant=None, params=None, body=None,
              idempotency_key: Optional[str] = None) -> dict:
        extra = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        url = f"https://api.xero.com/api.xro/2.0{path}"
        if params: url += f"?{urlencode(params)}"
        return self.http(method, url, headers=self._headers(tenant, extra), json_body=body).json()

    def test_connection(self) -> ConnectionStatus:
        companies = self.list_companies()
        return ConnectionStatus(True, self.name, f"Connected; {len(companies)} organisation(s) authorised",
                                company=companies[0].name if companies else "")
    def list_companies(self) -> list[Company]:
        self.require("access_token")
        resp = self.http("GET", "https://api.xero.com/connections", headers=self._headers())
        import json as _json
        rows = _json.loads(resp.text or "[]")
        return [Company(name=r.get("tenantName", ""), external_id=r.get("tenantId"), raw=r) for r in rows]
    def fetch_masters(self, company_id=None) -> list[Master]:
        masters = [Master(name=a["Name"], kind="ledger", external_id=a.get("AccountID"),
                          parent=a.get("Type") or "", raw=a)
                   for a in self._call("GET", "/Accounts", tenant=company_id).get("Accounts", [])]
        for c in self._call("GET", "/Contacts", tenant=company_id).get("Contacts", []):
            kind = "customer" if c.get("IsCustomer") else "vendor" if c.get("IsSupplier") else "ledger"
            masters.append(Master(name=c["Name"], kind=kind, external_id=c.get("ContactID"),
                                  gstin=c.get("TaxNumber") or "", raw=c))
        return masters
    def push_vouchers(self, vouchers, company_id=None) -> list[PushResult]:
        results = []
        for v in vouchers:
            if v.voucher_type in (VoucherType.SALES, VoucherType.PURCHASE,
                                  VoucherType.CREDIT_NOTE, VoucherType.DEBIT_NOTE):
                body = {"Invoices": [{
                    "Type": "ACCREC" if v.voucher_type in (VoucherType.SALES, VoucherType.CREDIT_NOTE) else "ACCPAY",
                    "Contact": {"ContactID": v.party_id, "Name": v.party},
                    "Date": v.date.isoformat(), "Reference": v.idempotency_key,
                    "InvoiceNumber": v.reference or None, "CurrencyCode": v.currency,
                    "LineItems": [{"Description": l.ledger, "AccountCode": l.ledger_id,
                                   "UnitAmount": float(l.amount), "Quantity": 1}
                                  for l in v.lines if (l.credit if v.voucher_type == VoucherType.SALES else l.debit)]}]}
                created = self._call("POST", "/Invoices", tenant=company_id, body=body,
                                     idempotency_key=v.idempotency_key).get("Invoices", [{}])[0]
                ext = created.get("InvoiceID")
            else:
                body = {"ManualJournals": [{
                    "Date": v.date.isoformat(), "Narration": f"{v.idempotency_key} {v.narration}".strip(),
                    "JournalLines": [{"AccountCode": l.ledger_id, "Description": l.ledger,
                                      "LineAmount": float(l.debit - l.credit)} for l in v.lines]}]}
                created = self._call("POST", "/ManualJournals", tenant=company_id, body=body,
                                     idempotency_key=v.idempotency_key).get("ManualJournals", [{}])[0]
                ext = created.get("ManualJournalID")
            results.append(PushResult(v.idempotency_key, "created", ext))
        return results
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None) -> list[NormalisedVoucher]:
        params = {}
        if date_from and date_to:
            params["where"] = (f'Date >= DateTime({date_from.year},{date_from.month},{date_from.day})'
                               f' && Date <= DateTime({date_to.year},{date_to.month},{date_to.day})')
        out = []
        for mj in self._call("GET", "/ManualJournals", tenant=company_id, params=params).get("ManualJournals", []):
            lines = []
            for l in mj.get("JournalLines", []):
                amt = l.get("LineAmount") or 0
                lines.append(VoucherLine(ledger=l.get("Description") or l.get("AccountCode") or "Ledger",
                                         ledger_id=l.get("AccountCode"),
                                         debit=amt if amt > 0 else 0, credit=-amt if amt < 0 else 0))
            if len(lines) < 2: continue
            narration = mj.get("Narration") or ""
            key = narration.split()[0] if narration.startswith("tb-") else ""
            out.append(NormalisedVoucher(VoucherType.JOURNAL, str(mj.get("Date"))[:10], lines,
                                         narration=narration, idempotency_key=key, source=self.name,
                                         external_id=mj.get("ManualJournalID"), raw=mj))
        return out
