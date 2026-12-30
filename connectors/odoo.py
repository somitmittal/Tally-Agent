"""Odoo adapter — real JSON-RPC (default) and XML-RPC over the injectable transport.

Docs: https://www.odoo.com/documentation/17.0/developer/reference/external_api.html
Auth: database + username + password/API-key. Vouchers -> account.move (journal entries,
or out_invoice/in_invoice for sales/purchase). Idempotency: `ref` carries the
idempotency key and is searched before create, so a retry never double-posts.
"""
from __future__ import annotations
import xmlrpc.client
from datetime import date
from typing import Any, Optional
from .base import BaseConnector, ConnectorStatus, CredentialSlot
from .errors import AuthenticationError, ConnectorError
from .schema import Company, ConnectionStatus, Master, NormalisedVoucher, PushResult, VoucherLine, VoucherType
from .transport import HttpRequest

_MOVE_TYPE = {VoucherType.SALES: "out_invoice", VoucherType.PURCHASE: "in_invoice",
              VoucherType.CREDIT_NOTE: "out_refund", VoucherType.DEBIT_NOTE: "in_refund"}

class OdooConnector(BaseConnector):
    name, display_name = "odoo", "Odoo"
    status = ConnectorStatus.LIVE_CAPABLE
    notes = "JSON-RPC /jsonrpc (default) or XML-RPC /xmlrpc/2/*; set protocol='xmlrpc'."
    credential_slots = (
        CredentialSlot("base_url", "ODOO_BASE_URL", help="e.g. https://mycompany.odoo.com"),
        CredentialSlot("database", "ODOO_DATABASE"),
        CredentialSlot("username", "ODOO_USERNAME"),
        CredentialSlot("api_key", "ODOO_API_KEY", secret=True, help="Odoo API key (preferred) or password"),
        CredentialSlot("protocol", "ODOO_PROTOCOL", required=False, help="jsonrpc (default) | xmlrpc"),
    )
    def __init__(self, config=None, transport=None):
        super().__init__(config, transport); self._uid: Optional[int] = None

    def _rpc(self, service: str, method: str, args: list) -> Any:
        self.require("base_url", "database", "username", "api_key")
        base = self.credential("base_url").rstrip("/")
        if (self.credential("protocol") or "jsonrpc").lower() == "xmlrpc":
            body = xmlrpc.client.dumps(tuple(args), methodname=method).encode()
            resp = self.http("POST", f"{base}/xmlrpc/2/{service}",
                             headers={"Content-Type": "text/xml"}, raw_body=body)
            try:
                params, _ = xmlrpc.client.loads(resp.body)
            except xmlrpc.client.Fault as f:
                raise ConnectorError(f"Odoo XML-RPC fault: {f.faultString}", connector=self.name,
                                     secrets=self.secrets()) from f
            return params[0] if params else None
        resp = self.http("POST", f"{base}/jsonrpc", json_body={
            "jsonrpc": "2.0", "method": "call", "id": 1,
            "params": {"service": service, "method": method, "args": args}})
        data = resp.json()
        if data.get("error"):
            err = data["error"]; msg = (err.get("data") or {}).get("message") or err.get("message", "Odoo error")
            if "access" in msg.lower() or "login" in msg.lower():
                raise AuthenticationError(msg, connector=self.name, secrets=self.secrets())
            raise ConnectorError(msg, connector=self.name, secrets=self.secrets())
        return data.get("result")

    def _authenticate(self) -> int:
        if self._uid: return self._uid
        uid = self._rpc("common", "authenticate",
                        [self.credential("database"), self.credential("username"),
                         self.credential("api_key"), {}])
        if not uid:
            raise AuthenticationError("Odoo authentication failed (bad database/user/API key)",
                                      connector=self.name, secrets=self.secrets())
        self._uid = int(uid); return self._uid

    def _execute(self, model: str, method: str, args: list, kwargs: Optional[dict] = None) -> Any:
        return self._rpc("object", "execute_kw",
                         [self.credential("database"), self._authenticate(),
                          self.credential("api_key"), model, method, args, kwargs or {}])

    def test_connection(self) -> ConnectionStatus:
        uid = self._authenticate()
        return ConnectionStatus(True, self.name, f"Authenticated to Odoo as uid {uid}")

    def list_companies(self) -> list[Company]:
        rows = self._execute("res.company", "search_read", [[]],
                             {"fields": ["name", "currency_id", "vat"]}) or []
        return [Company(name=r["name"], external_id=str(r["id"]), gstin=r.get("vat") or "",
                        currency=(r.get("currency_id") or [None, "INR"])[1] or "INR", raw=r) for r in rows]

    def fetch_masters(self, company_id: Optional[str] = None) -> list[Master]:
        masters = []
        for r in self._execute("account.account", "search_read", [[]],
                               {"fields": ["name", "code", "account_type"]}) or []:
            masters.append(Master(name=r["name"], kind="ledger", external_id=str(r["id"]),
                                  parent=r.get("account_type") or "", raw=r))
        for r in self._execute("res.partner", "search_read", [[]],
                               {"fields": ["name", "vat", "customer_rank", "supplier_rank"]}) or []:
            kind = "customer" if r.get("customer_rank") else "vendor" if r.get("supplier_rank") else "ledger"
            masters.append(Master(name=r["name"], kind=kind, external_id=str(r["id"]),
                                  gstin=r.get("vat") or "", raw=r))
        return masters

    def push_vouchers(self, vouchers, company_id=None) -> list[PushResult]:
        results = []
        for v in vouchers:
            existing = self._execute("account.move", "search",
                                     [[["ref", "=", v.idempotency_key]]]) or []
            if existing:
                results.append(PushResult(v.idempotency_key, "duplicate", str(existing[0]),
                                          "Already in Odoo (ref match); not re-posted")); continue
            vals = {"move_type": _MOVE_TYPE.get(v.voucher_type, "entry"),
                    "date": v.date.isoformat(), "ref": v.idempotency_key,
                    "narration": v.narration or v.reference,
                    "line_ids": [(0, 0, {"name": l.narration or l.ledger,
                                         "account_id": int(l.ledger_id) if l.ledger_id else False,
                                         "debit": float(l.debit), "credit": float(l.credit)})
                                 for l in v.lines]}
            if company_id: vals["company_id"] = int(company_id)
            if v.party_id: vals["partner_id"] = int(v.party_id)
            new_id = self._execute("account.move", "create", [vals])
            results.append(PushResult(v.idempotency_key, "created", str(new_id)))
        return results

    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None) -> list[NormalisedVoucher]:
        domain: list = []
        if date_from: domain.append(["date", ">=", date_from.isoformat()])
        if date_to: domain.append(["date", "<=", date_to.isoformat()])
        if company_id: domain.append(["company_id", "=", int(company_id)])
        rows = self._execute("account.move", "search_read", [domain],
                             {"fields": ["name", "date", "ref", "move_type", "partner_id",
                                         "narration", "line_ids"]}) or []
        inv = {val: key for key, val in _MOVE_TYPE.items()}
        out = []
        for r in rows:
            line_rows = self._execute("account.move.line", "read", [r.get("line_ids") or []],
                                      {"fields": ["name", "account_id", "debit", "credit"]}) or []
            lines = [VoucherLine(ledger=(lr.get("account_id") or [None, lr.get("name") or "Ledger"])[1],
                                 ledger_id=str(lr["account_id"][0]) if lr.get("account_id") else None,
                                 debit=lr.get("debit") or 0, credit=lr.get("credit") or 0)
                     for lr in line_rows if (lr.get("debit") or lr.get("credit"))]
            if len(lines) < 2: continue
            ref = r.get("ref") or ""
            out.append(NormalisedVoucher(
                voucher_type=inv.get(r.get("move_type"), VoucherType.JOURNAL), date=r["date"],
                lines=lines, party=(r.get("partner_id") or [None, ""])[1] or "",
                reference=r.get("name") or "", narration=r.get("narration") or "",
                idempotency_key=ref if ref.startswith("tb-") else "",
                source=self.name, external_id=str(r["id"]), raw=r))
        return out
