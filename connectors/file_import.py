"""File-import connectors: Busy, Marg, Vyapar, Excel/CSV, bank statements, GST portal.

HONESTY NOTE: Busy / Marg / Vyapar do not offer a public cloud API we can call on a
user's behalf, and the GST portal has no general voucher API for this use. These
adapters therefore do NOT pretend to be live APIs: push_vouchers() writes an import
file (XML/CSV/Excel) the user imports in that software, and fetch_vouchers() parses
an export file the user produced there. Column layouts are documented templates —
map them once in the target software's import wizard (layouts vary by version).
"""
from __future__ import annotations
import csv, io, json, os, re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from xml.sax.saxutils import escape
from .base import BaseConnector, ConnectorStatus, CredentialSlot
from .errors import ConfigurationError, ParseError, UnsupportedOperationError
from .schema import Company, ConnectionStatus, D, Master, NormalisedVoucher, PushResult, VoucherLine, VoucherType

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%m/%d/%Y", "%d %b %Y", "%d-%b-%Y", "%Y/%m/%d")
def parse_date(value) -> date:
    if isinstance(value, datetime): return value.date()
    if isinstance(value, date): return value
    s = str(value).strip()[:19]
    for fmt in _DATE_FORMATS:
        try: return datetime.strptime(s, fmt).date()
        except ValueError: pass
    try: return date.fromisoformat(s[:10])
    except ValueError as e: raise ParseError(f"Unrecognised date: {value!r}") from e

def _amount(value) -> Decimal:
    if value in (None, "", "-"): return Decimal("0")
    s = str(value).replace(",", "").replace("₹", "").strip()
    if s.endswith("Dr") or s.endswith("Cr"): s = s[:-2].strip()
    if s.startswith("(") and s.endswith(")"): s = "-" + s[1:-1]
    return D(s)

def _norm_header(h) -> str: return re.sub(r"[^a-z0-9]", "", str(h or "").lower())

# ---------- generic voucher-row CSV/Excel (one row per voucher line) ----------
_GENERIC_COLUMNS = ["date", "voucher_type", "party", "reference", "narration",
                    "ledger", "debit", "credit", "idempotency_key"]
_ALIASES = {"date": "date", "voucherdate": "date", "type": "voucher_type", "vouchertype": "voucher_type",
            "party": "party", "partyname": "party", "customer": "party", "vendor": "party",
            "reference": "reference", "invoiceno": "reference", "billno": "reference", "ref": "reference",
            "narration": "narration", "description": "narration", "particulars": "narration",
            "ledger": "ledger", "account": "ledger", "accountname": "ledger", "ledgername": "ledger",
            "debit": "debit", "dramount": "debit", "credit": "credit", "cramount": "credit",
            "idempotencykey": "idempotency_key"}

def rows_to_vouchers(rows: list[dict], source: str) -> list[NormalisedVoucher]:
    groups: dict[tuple, dict] = {}
    for raw in rows:
        r = {_ALIASES.get(_norm_header(k), _norm_header(k)): v for k, v in raw.items() if k}
        if not r.get("ledger") or not r.get("date"): continue
        debit, credit = _amount(r.get("debit")), _amount(r.get("credit"))
        if not debit and not credit: continue
        key = (str(r.get("idempotency_key") or ""), str(r["date"]), str(r.get("voucher_type") or "journal"),
               str(r.get("party") or ""), str(r.get("reference") or ""))
        g = groups.setdefault(key, {"date": r["date"], "voucher_type": str(r.get("voucher_type") or "journal").lower().replace(" ", "_"),
                                    "party": str(r.get("party") or ""), "reference": str(r.get("reference") or ""),
                                    "narration": str(r.get("narration") or ""), "lines": [],
                                    "idempotency_key": str(r.get("idempotency_key") or "")})
        g["lines"].append(VoucherLine(ledger=str(r["ledger"]), debit=debit, credit=credit))
    out = []
    for g in groups.values():
        if len(g["lines"]) < 2:
            raise ParseError(f"Voucher {g['reference'] or g['party']} has only one line; double entry required",
                             connector=source)
        g = {**g, "date": parse_date(g["date"])}
        out.append(NormalisedVoucher(source=source, **g))
    return out

def vouchers_to_rows(vouchers: list[NormalisedVoucher]) -> list[dict]:
    return [{"date": v.date.isoformat(), "voucher_type": v.voucher_type.value, "party": v.party,
             "reference": v.reference, "narration": v.narration, "ledger": l.ledger,
             "debit": str(l.debit) if l.debit else "", "credit": str(l.credit) if l.credit else "",
             "idempotency_key": v.idempotency_key}
            for v in vouchers for l in v.lines]

def rows_to_csv(rows: list[dict], columns: list[str]) -> bytes:
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writeheader(); w.writerows(rows); return buf.getvalue().encode()

def rows_to_xlsx(rows: list[dict], columns: list[str]) -> bytes:
    try: from openpyxl import Workbook
    except ImportError as e:
        raise ConfigurationError("openpyxl is required for Excel export (pip install openpyxl)") from e
    wb = Workbook(); ws = wb.active; ws.append(columns)
    for r in rows: ws.append([r.get(c, "") for c in columns])
    buf = io.BytesIO(); wb.save(buf); return buf.getvalue()

def parse_csv_bytes(data: bytes) -> list[dict]:
    text = data.decode("utf-8-sig", "replace")
    return list(csv.DictReader(io.StringIO(text)))

def parse_xlsx_bytes(data: bytes) -> list[dict]:
    try: from openpyxl import load_workbook
    except ImportError as e:
        raise ConfigurationError("openpyxl is required for Excel import (pip install openpyxl)") from e
    ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    if not rows: return []
    headers = [str(h or "") for h in rows[0]]
    return [dict(zip(headers, r)) for r in rows[1:] if any(c not in (None, "") for c in r)]

class FileImportConnector(BaseConnector):
    status = ConnectorStatus.FILE_IMPORT
    file_format = "csv"          # csv | xlsx | xml
    columns = _GENERIC_COLUMNS
    credential_slots = (
        CredentialSlot("company_name", "FILE_IMPORT_COMPANY", required=False),
        CredentialSlot("input_path", "FILE_IMPORT_INPUT_PATH", required=False,
                       help="Export file from the source software to parse"),
        CredentialSlot("output_path", "FILE_IMPORT_OUTPUT_PATH", required=False,
                       help="Where push_vouchers writes the import file"),
    )
    last_export: Optional[bytes] = None

    def _input_bytes(self) -> bytes:
        if self.config.get("input_bytes"): return self.config["input_bytes"]
        if self.config.get("input_text"): return str(self.config["input_text"]).encode()
        path = self.credential("input_path")
        if path and os.path.isfile(path):
            with open(path, "rb") as f: return f.read()
        raise ConfigurationError(f"{self.display_name}: no input file configured "
                                 "(set input_path / input_bytes / input_text)", connector=self.name)
    def test_connection(self) -> ConnectionStatus:
        # No server exists to test — say so, and verify we can produce/parse files.
        detail = "file import/export only (no API)"
        if self.config.get("input_path") or self.config.get("input_bytes") or self.config.get("input_text"):
            detail += f"; input parses to {len(self.fetch_vouchers())} voucher(s)"
        return ConnectionStatus(True, self.name, f"{self.display_name}: {detail}",
                                company=self.credential("company_name") or "")
    def list_companies(self) -> list[Company]:
        name = self.credential("company_name")
        return [Company(name=name)] if name else []
    def fetch_masters(self, company_id=None) -> list[Master]:
        seen: dict[str, Master] = {}
        for v in self.fetch_vouchers():
            if v.party: seen.setdefault(v.party, Master(name=v.party, kind="ledger"))
            for l in v.lines: seen.setdefault(l.ledger, Master(name=l.ledger, kind="ledger"))
        return sorted(seen.values(), key=lambda m: m.name)
    def export_vouchers(self, vouchers: list[NormalisedVoucher]) -> bytes:
        rows = vouchers_to_rows(vouchers)
        if self.file_format == "xlsx": return rows_to_xlsx(rows, self.columns)
        return rows_to_csv(rows, self.columns)
    def template(self) -> bytes:
        sample = [NormalisedVoucher(VoucherType.PURCHASE, date(2026, 4, 1),
                    [VoucherLine("Purchase Account", debit=10000), VoucherLine("Input IGST", debit=1800),
                     VoucherLine("Sample Supplier", credit=11800)],
                    party="Sample Supplier", reference="INV-001", narration="Template example — delete")]
        return self.export_vouchers(sample)
    def push_vouchers(self, vouchers, company_id=None) -> list[PushResult]:
        data = self.export_vouchers(vouchers); self.last_export = data
        path = self.credential("output_path")
        if path:
            with open(path, "wb") as f: f.write(data)
        return [PushResult(v.idempotency_key, "exported", None,
                           f"Written to import file for {self.display_name}; import it there to post "
                           f"(no API exists). Idempotency key is in the file to spot re-imports.",
                           export_path=path) for v in vouchers]
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None) -> list[NormalisedVoucher]:
        data = self._input_bytes()
        rows = parse_xlsx_bytes(data) if data[:2] == b"PK" else parse_csv_bytes(data)
        vouchers = rows_to_vouchers(rows, self.name)
        return [v for v in vouchers
                if (not date_from or v.date >= date_from) and (not date_to or v.date <= date_to)]

class ExcelCsvConnector(FileImportConnector):
    name, display_name = "excel_csv", "Excel / CSV"
    notes = "Generic voucher-line template (CSV or .xlsx, auto-detected)."

class VyaparConnector(FileImportConnector):
    name, display_name = "vyapar", "Vyapar"
    file_format = "xlsx"
    notes = "No public API: Excel/CSV import template; map columns in Vyapar's import once."

class MargConnector(FileImportConnector):
    name, display_name = "marg", "Marg ERP"
    notes = "No public API: CSV import template; map columns in Marg's import wizard once."

class BusyConnector(FileImportConnector):
    name, display_name = "busy", "Busy Accounting"
    file_format = "xml"
    notes = "No public API: XML voucher import file (CSV template also via export_format='csv')."
    def export_vouchers(self, vouchers) -> bytes:
        if self.config.get("export_format") == "csv":
            return rows_to_csv(vouchers_to_rows(vouchers), self.columns)
        parts = ['<?xml version="1.0" encoding="UTF-8"?>', "<BusyImport>"]
        for v in vouchers:
            parts.append(f'  <Voucher type="{escape(v.voucher_type.value)}" date="{v.date.isoformat()}" '
                         f'party="{escape(v.party)}" reference="{escape(v.reference)}" '
                         f'idempotency_key="{escape(v.idempotency_key)}">')
            parts.append(f"    <Narration>{escape(v.narration)}</Narration>")
            for l in v.lines:
                parts.append(f'    <Ledger name="{escape(l.ledger)}" debit="{l.debit}" credit="{l.credit}"/>')
            parts.append("  </Voucher>")
        parts.append("</BusyImport>")
        return "\n".join(parts).encode()
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None):
        data = self._input_bytes()
        if not data.lstrip().startswith(b"<"):
            return super().fetch_vouchers(company_id, date_from, date_to)
        try: root = ET.fromstring(data)
        except ET.ParseError as e: raise ParseError(f"Invalid Busy XML: {e}", connector=self.name) from e
        out = []
        for vel in root.iter():
            if vel.tag.lower().rsplit("}", 1)[-1] != "voucher": continue
            lines = [VoucherLine(ledger=lel.get("name") or (lel.findtext("Name") or "Ledger"),
                                 debit=_amount(lel.get("debit")), credit=_amount(lel.get("credit")))
                     for lel in vel if lel.tag.lower().rsplit("}", 1)[-1] == "ledger"]
            out.append(NormalisedVoucher(
                voucher_type=(vel.get("type") or "journal").lower(), date=parse_date(vel.get("date")),
                lines=lines, party=vel.get("party") or "", reference=vel.get("reference") or "",
                narration=vel.findtext("Narration") or "",
                idempotency_key=vel.get("idempotency_key") or "", source=self.name))
        return [v for v in out if (not date_from or v.date >= date_from) and (not date_to or v.date <= date_to)]

class BankStatementCsvConnector(FileImportConnector):
    name, display_name = "bank_statement_csv", "Bank statement (CSV)"
    notes = "Parses bank CSV exports (metadata rows skipped) into payment/receipt vouchers vs a suspense ledger."
    credential_slots = FileImportConnector.credential_slots + (
        CredentialSlot("bank_ledger", "BANK_LEDGER", required=False, help="Default 'Bank Account'"),
        CredentialSlot("suspense_ledger", "BANK_SUSPENSE_LEDGER", required=False,
                       help="Counter-ledger until categorised; default 'Suspense Account'"),
    )
    def push_vouchers(self, vouchers, company_id=None):
        raise UnsupportedOperationError("Bank statements are read-only imports; export via excel_csv instead",
                                        connector=self.name)
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None):
        text = self._input_bytes().decode("utf-8-sig", "replace")
        lines = text.splitlines()
        header_idx = next((i for i, ln in enumerate(lines)
                           if "date" in ln.lower() and any(k in ln.lower() for k in
                               ("debit", "credit", "withdrawal", "deposit", "amount"))), None)
        if header_idx is None: raise ParseError("No bank-statement header row found", connector=self.name)
        bank = self.credential("bank_ledger") or "Bank Account"
        suspense = self.credential("suspense_ledger") or "Suspense Account"
        out = []
        for raw in csv.DictReader(io.StringIO("\n".join(lines[header_idx:]))):
            r = {_norm_header(k): v for k, v in raw.items() if k}
            date_val = next((r[k] for k in r if "date" in k and r[k]), None)
            if not date_val: continue
            try: txn_date = parse_date(date_val)
            except ParseError: continue
            narration = str(next((r[k] for k in r if any(s in k for s in
                                 ("narration", "description", "particulars", "remarks"))), "") or "")
            debit = _amount(next((r[k] for k in r if k in ("debit", "withdrawal", "withdrawals", "debitamount")), None))
            credit = _amount(next((r[k] for k in r if k in ("credit", "deposit", "deposits", "creditamount")), None))
            if not debit and not credit:  # single signed amount column
                amt = _amount(r.get("amount"))
                debit, credit = (abs(amt), Decimal(0)) if amt < 0 else (Decimal(0), amt)
            if not debit and not credit: continue
            if date_from and txn_date < date_from or date_to and txn_date > date_to: continue
            if debit:
                out.append(NormalisedVoucher(VoucherType.PAYMENT, txn_date,
                    [VoucherLine(suspense, debit=debit), VoucherLine(bank, credit=debit)],
                    narration=narration, source=self.name))
            else:
                out.append(NormalisedVoucher(VoucherType.RECEIPT, txn_date,
                    [VoucherLine(bank, debit=credit), VoucherLine(suspense, credit=credit)],
                    narration=narration, source=self.name))
        return out

class GstPortalConnector(FileImportConnector):
    name, display_name = "gst_portal_export", "GST portal export (GSTR-1 / GSTR-2B)"
    notes = "Imports portal-downloaded GSTR-2B/GSTR-1 JSON or CSV. No portal API is used or claimed."
    def push_vouchers(self, vouchers, company_id=None):
        raise UnsupportedOperationError("GST portal exports are read-only imports", connector=self.name)
    def fetch_vouchers(self, company_id=None, date_from=None, date_to=None):
        data = self._input_bytes()
        vouchers = self._parse_json(data) if data.lstrip()[:1] in (b"{", b"[") else self._parse_csv(data)
        return [v for v in vouchers if (not date_from or v.date >= date_from) and (not date_to or v.date <= date_to)]
    def _voucher(self, *, sales: bool, party: str, gstin: str, ref: str, inv_date,
                 taxable, igst, cgst, sgst, total) -> NormalisedVoucher:
        taxable, igst, cgst, sgst = _amount(taxable), _amount(igst), _amount(cgst), _amount(sgst)
        total = _amount(total) or (taxable + igst + cgst + sgst)
        tax_lines = [(n, a) for n, a in (("IGST", igst), ("CGST", cgst), ("SGST", sgst)) if a]
        if sales:
            lines = [VoucherLine(party or "Sundry Debtors", debit=total),
                     VoucherLine("Sales Account", credit=taxable)]
            lines += [VoucherLine(f"Output {n}", credit=a) for n, a in tax_lines]
            # rounding/other charges land on Sales so the voucher always balances
            diff = total - taxable - sum(a for _, a in tax_lines)
            if diff: lines[1].credit += diff
            vtype = VoucherType.SALES
        else:
            lines = [VoucherLine("Purchase Account", debit=taxable)]
            lines += [VoucherLine(f"Input {n}", debit=a) for n, a in tax_lines]
            diff = total - taxable - sum(a for _, a in tax_lines)
            if diff: lines[0].debit += diff
            lines.append(VoucherLine(party or "Sundry Creditors", credit=total))
            vtype = VoucherType.PURCHASE
        return NormalisedVoucher(vtype, parse_date(inv_date), lines, party=party, reference=ref,
                                 narration=f"GST {'GSTR-1' if sales else 'GSTR-2B'} {gstin}".strip(),
                                 source=self.name)
    def _parse_json(self, data: bytes) -> list[NormalisedVoucher]:
        try: doc = json.loads(data)
        except json.JSONDecodeError as e: raise ParseError(f"Invalid GST JSON: {e}", connector=self.name) from e
        # GSTR-2B: {data:{docdata:{b2b:[...], cdnr:[...]}}} ; GSTR-1: {b2b:[...]} (sales)
        node = doc.get("data", doc) if isinstance(doc, dict) else {}
        docdata = node.get("docdata", node) if isinstance(node, dict) else {}
        is_2b = "docdata" in node or str(node.get("rtntype", "")).upper().startswith("GSTR2")
        out = []
        for section in ("b2b", "b2ba"):
            for party in docdata.get(section, []) or []:
                for inv in party.get("inv", []) or []:
                    items = inv.get("items") or [inv]
                    out.append(self._voucher(
                        sales=not is_2b, party=party.get("trdnm") or party.get("ctin") or "",
                        gstin=party.get("ctin") or "", ref=inv.get("inum") or "",
                        inv_date=inv.get("idt") or inv.get("inv_dt"),
                        taxable=sum(_amount(i.get("txval")) for i in items),
                        igst=sum(_amount(i.get("igst") or i.get("iamt")) for i in items),
                        cgst=sum(_amount(i.get("cgst") or i.get("camt")) for i in items),
                        sgst=sum(_amount(i.get("sgst") or i.get("samt")) for i in items),
                        total=inv.get("val")))
        return out
    def _parse_csv(self, data: bytes) -> list[NormalisedVoucher]:
        out = []
        for raw in parse_csv_bytes(data):
            r = {_norm_header(k): v for k, v in raw.items() if k}
            get = lambda *keys: next((r[k] for k in keys if r.get(k) not in (None, "")), None)
            out.append(self._voucher(
                sales=str(get("type", "vouchertype") or "purchase").lower().startswith("s"),
                party=str(get("party", "partyname", "suppliername", "customername", "tradename") or ""),
                gstin=str(get("gstin", "ctin", "suppliergstin") or ""),
                ref=str(get("invoiceno", "inum", "reference", "billno") or ""),
                inv_date=get("date", "invoicedate", "idt"),
                taxable=get("taxablevalue", "taxable", "txval"), igst=get("igst"),
                cgst=get("cgst"), sgst=get("sgst"), total=get("total", "invoicevalue", "val")))
        return out
