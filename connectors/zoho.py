"""Zoho Books adapter — OAuth 2.0 REST (real API).

Docs: https://www.zoho.com/books/api/v3/  Data centres: zohoapis.in / .com / .eu …
Auth: Authorization: Zoho-oauthtoken <access_token>. Supply an access token, or a
refresh_token + client_id/secret and the adapter refreshes it (token endpoint).
Idempotency: reference_number carries the key; searched before create.
"""
from __future__ import annotations
from typing import Optional
from .base import BaseConnector, ConnectorStatus, CredentialSlot
from .schema import Company, ConnectionStatus, Master, NormalisedVoucher, PushResult, VoucherLine, VoucherType

_ENDPOINT = {VoucherType.SALES: "invoices", VoucherType.PURCHASE: "bills",
             VoucherType.CREDIT_NOTE: "creditnotes", VoucherType.DEBIT_NOTE: "vendorcredits"}

class ZohoBooksConnector(BaseConnector):
    name, display_name = "zoho_books", "Zoho Books"
    status = ConnectorStatus.LIVE_CAPABLE
    notes = "OAuth REST; sales->invoices, purchase->bills, everything else->journals."
    credential_slots = (
        CredentialSlot("refresh_token", "ZOHO_REFRESH_TOKEN", secret=True, required=False,
                       label="Refresh token (recommended)",
                       help="Long-lived token from your own Zoho API client; we exchange it for a fresh access token automatically."),
        CredentialSlot("client_id", "ZOHO_CLIENT_ID", required=False,
                       label="Client ID",
                       help="From your Zoho API Console self-client (not your Zoho login email)."),
        CredentialSlot("client_secret", "ZOHO_CLIENT_SECRET", secret=True, required=False,
                       label="Client secret",
                       help="Shown once beside the Client ID in Zoho API Console. Encrypted here, never shown again."),
        CredentialSlot("access_token", "ZOHO_ACCESS_TOKEN", secret=True, required=False,
                       label="Access token (short-lived alternative)",
                       help="Only if you already have one: it expires within about an hour, so the refresh-token route above is better."),
        CredentialSlot("organization_id", "ZOHO_ORGANIZATION_ID", required=False,
                       label="Organisation ID",
                       help="In Zoho Books: Settings \u2192 Organisation Profile, or the organisation_id in the Books URL. Needed to post into the right organisation."),
        CredentialSlot("api_domain", "ZOHO_API_DOMAIN", required=False,
                       label="Zoho Books API address (data centre)",
                       help="Leave blank for India (zohoapis.in). Change only if your Zoho account is in another data centre, e.g. zohoapis.com / .eu."),
        CredentialSlot("accounts_domain", "ZOHO_ACCOUNTS_DOMAIN", required=False,
                       label="Zoho accounts address (data centre)",
                       help="Leave blank for India (accounts.zoho.in). Must match the data centre above."),
    )
    def _base(self) -> str:
        return (self.credential("api_domain") or "https://www.zohoapis.in/books/v3").rstrip("/")
    def _token(self) -> str:
        if self.credential("access_token"): return self.credential("access_token")
        self.require("refresh_token", "client_id", "client_secret")
        accounts = (self.credential("accounts_domain") or "https://accounts.zoho.in").rstrip("/")
        resp = self.http("POST", f"{accounts}/oauth/v2/token", form_body={
            "refresh_token": self.credential("refresh_token"),
            "client_id": self.credential("client_id"),
            "client_secret": self.credential("client_secret"),
            "grant_type": "refresh_token"})
        token = resp.json().get("access_token")
        if not token:
            from .errors import AuthenticationError
            raise AuthenticationError("Zoho token refresh returned no access_token",
                                      connector=self.name, secrets=self.secrets())
        self.config["access_token"] = token  # in-memory only, never persisted/logged
        return token
    def _call(self, method: str, path: str, *, params: Optional[dict] = None,
              body: Optional[dict] = None, org: bool = True) -> dict:
        from urllib.parse import urlencode
        q = dict(params or {})
        if org:
            self.require("organization_id"); q["organization_id"] = self.credential("organization_id")
        url = f"{self._base()}{path}" + (f"?{urlencode(q)}" if q else "")
        return self.http(method, url, headers={"Authorization": f"Zoho-oauthtoken {self._token()}"},
                         json_body=body).json()

    def test_connection(self) -> ConnectionStatus:
        orgs = self.list_companies()
        return ConnectionStatus(True, self.name, f"Connected; {len(orgs)} organization(s) visible",
                                company=orgs[0].name if orgs else "")
    def list_companies(self) -> list[Company]:
        data = self._call("GET", "/organizations", org=False)
        return [Company(name=o.get("name", ""), external_id=str(o.get("organization_id")),
                        currency=o.get("currency_code") or "INR", raw=o)
                for o in data.get("organizations", [])]
    def fetch_masters(self, company_id=None) -> list[Master]:
        if company_id: self.config["organization_id"] = company_id
        masters = [Master(name=a["account_name"], kind="ledger", external_id=str(a["account_id"]),
                          parent=a.get("account_type") or "", raw=a)
                   for a in self._call("GET", "/chartofaccounts").get("chartofaccounts", [])]
        masters += [Master(name=c["contact_name"],
                           kind="customer" if c.get("contact_type") == "customer" else "vendor",
                           external_id=str(c["contact_id"]), gstin=c.get("gst_no") or "", raw=c)
                    for c in self._call("GET", "/contacts").get("contacts", [])]
        return masters
    def push_vouchers(self, vouchers, company_id=None) -> list[PushResult]:
        if company_id: self.config["organization_id"] = company_id
        results = []
        for v in vouchers:
            endpoint = _ENDPOINT.get(v.voucher_type, "journals")
            found = self._call("GET", f"/{endpoint}", params={"search_text": v.idempotency_key})
            existing = found.get(endpoint) or found.get("journals") or []
            if existing:
                key = next(iter(existing[0]), None)
                ext = existing[0].get("journal_id") or existing[0].get("invoice_id") or existing[0].get("bill_id")
                results.append(PushResult(v.idempotency_key, "duplicate", str(ext),
                                          "Already in Zoho Books; not re-posted")); continue
            if endpoint == "journals":
                body = {"journal_date": v.date.isoformat(), "reference_number": v.idempotency_key,
                        "notes": v.narration or v.reference,
                        "line_items": [{"account_id": l.ledger_id, "account_name": l.ledger,
                                        "debit_or_credit": "debit" if l.debit else "credit",
                                        "amount": float(l.amount)} for l in v.lines]}
            else:
                body = {"customer_id": v.party_id, "vendor_id": v.party_id,
                        "date": v.date.isoformat(), "reference_number": v.idempotency_key,
                        "notes": v.narration,
                        "line_items": [{"name": l.ledger, "account_id": l.ledger_id,
                                        "rate": float(l.amount), "quantity": 1}
                                       for l in v.lines if l.debit or endpoint == "bills"]}
            created = self._call("POST", f"/{endpoint}", body=body)
            obj = created.get(endpoint.rstrip("s")) or created.get("journal") or {}
            ext = obj.get("journal_id") or obj.get("invoice_id") or obj.get("bill_id") or obj.get("creditnote_id")
            results.append(PushResult(v.idempotency_key, "created", str(ext) if ext else None))
        return results
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None) -> list[NormalisedVoucher]:
        if company_id: self.config["organization_id"] = company_id
        params = {}
        if date_from: params["date_start"] = date_from.isoformat()
        if date_to: params["date_end"] = date_to.isoformat()
        out = []
        for j in self._call("GET", "/journals", params=params).get("journals", []):
            detail = self._call("GET", f"/journals/{j['journal_id']}").get("journal", j)
            lines = [VoucherLine(ledger=li.get("account_name") or str(li.get("account_id")),
                                 ledger_id=str(li["account_id"]) if li.get("account_id") else None,
                                 debit=li["amount"] if li.get("debit_or_credit") == "debit" else 0,
                                 credit=li["amount"] if li.get("debit_or_credit") == "credit" else 0)
                     for li in detail.get("line_items", [])]
            if len(lines) < 2: continue
            ref = detail.get("reference_number") or ""
            out.append(NormalisedVoucher(VoucherType.JOURNAL, detail.get("journal_date") or j["journal_date"],
                                         lines, reference=detail.get("entry_number") or "",
                                         narration=detail.get("notes") or "",
                                         idempotency_key=ref if ref.startswith("tb-") else "",
                                         source=self.name, external_id=str(j["journal_id"]), raw=detail))
        return out
