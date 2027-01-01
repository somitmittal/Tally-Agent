#!/usr/bin/env python3
"""
Phase 2 of the TallyBridge accounting ecosystem: real imports,
counterparty contact master, and reply tracking on top of the
Phase 1 Stuck-Money Desk.

Import kinds (all offline, file-based, human-approved):
  - tally_outstanding : TallyPrime bill-wise outstanding XML (masters
    with BILLALLOCATIONS, voucher Day Book XML) or Excel/CSV export
    (fill-down party names, Dr/Cr text amounts, title rows).
  - receivables_ageing: invoice-level ageing Excel/CSV (alternate
    headers, Indian date/amount formats) and party x bucket matrix.
  - purchase_register : books purchases (CSV/Excel/JSON) matched
    against imported GSTR-2B to surface blocked ITC.
  - gstr2b            : GST portal GSTR-2B JSON (data.docdata.b2b/cdnr/
    isd/impg, invoice totals or items[] tax, itcavl Y/N/T), with 2A
    alias spellings accepted; CSV/Excel fallback.
  - tds_books         : TDS deducted per books (CSV/Excel/JSON).
  - ais               : decrypted AIS JSON (generic columnLabel/
    columnData grid) or per-category CSV/Excel. The portal download
    is encrypted; decryption is out of scope and reported clearly.
  - form26as          : TRACES text (caret-delimited, Parts A/B/C),
    CSV/Excel, or JSON variants.
  - contacts          : counterparty contact master CSV/Excel.

Guardrails: no portal logins, no auto-filing, no messages sent.
Chase drafts and reply tracking are human-approved records only.
Every imported row keeps source provenance (file, kind, row,
import id, timestamp) and deduplicates on re-import.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import secrets
import time
import zipfile
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from stuck_money import evaluate_stuck_money, update_item_status
from workspace_state import atomic_write_text, resolve_state_path

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = Path(
    os.environ.get("TALLYBRIDGE_PHASE2_STATE")
    or (WORKSPACE_ROOT / ".phase2_state.json"))

IMPORT_KINDS = (
    "tally_outstanding", "receivables_ageing", "purchase_register",
    "gstr2b", "tds_books", "ais", "form26as", "contacts",
)
COLLECTIONS = ("purchases", "gstr2b", "tds_books", "tds_credits",
               "receivables", "payables", "exports")
CONTACT_TYPES = ("customer", "supplier", "deductor", "vendor",
                 "authority", "client", "other")
EVENT_TYPES = ("chase_approved", "chase_sent", "reply_received",
               "promise", "partial_recovery", "recovered", "escalated",
               "written_off", "follow_up", "note")

_GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]$")
_PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
_TAN_RE = re.compile(r"^[A-Z]{4}\d{5}[A-Z]$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# --------------------------------------------------------------------------
# Scalar helpers (Indian formats)
# --------------------------------------------------------------------------

def parse_amount(val: Any) -> Optional[float]:
    """Parse Indian-format amounts: 1,20,000.00, ₹, Dr/Cr, (1,000), 1000-."""
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or s in ("-", "—"):
        return None
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative = True
        s = s[1:-1]
    m = re.search(r"\b(Dr|Cr)\b\.?$", s, re.I)
    if m:
        if m.group(1).lower() == "cr":
            negative = True
        s = s[:m.start()].strip()
    if s.endswith("-"):
        negative = True
        s = s[:-1]
    s = re.sub(r"[₹,\s]", "", s).replace("Rs.", "").replace("Rs", "")
    try:
        out = float(s)
    except ValueError:
        return None
    return -abs(out) if negative else out


def parse_date(val: Any) -> Optional[date]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, (int, float)) and 20000 < float(val) < 80000:
        # Excel serial date.
        return date(1899, 12, 30) + timedelta(days=int(val))
    s = str(val).strip()
    if len(s) == 8 and s.isdigit():
        try:
            return datetime.strptime(s, "%Y%m%d").date()
        except ValueError:
            return None
    s = re.sub(r"\s+", " ", s)
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y",
                "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d %B %Y",
                "%m/%d/%Y", "%Y/%m/%d", "%d-%m-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(s[:20].strip(), fmt).date()
        except ValueError:
            continue
    return None


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def norm_name(val: Any) -> str:
    s = re.sub(r"[^A-Z0-9]+", " ", str(val or "").upper()).strip()
    s = re.sub(r"\b(PVT|PRIVATE|LTD|LIMITED|LLP|CO|COMPANY|AND|THE)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_ref(val: Any) -> str:
    s = re.sub(r"[^A-Z0-9]", "", str(val or "").upper())
    s = re.sub(r"^(INV|BILL|REF|NO)+", "", s)
    return s.lstrip("0") or s


def _clean_id(val: Any) -> str:
    return re.sub(r"\s+", "", str(val or "")).upper()


def _dedupe_key(collection: str, row: Dict[str, Any]) -> str:
    parts = [collection, norm_name(row.get("client"))]
    for field in ("supplier_gstin", "customer_gstin", "vendor_gstin",
                  "deductor_tan", "counterparty", "supplier", "customer",
                  "vendor", "deductor", "invoice_no", "reference",
                  "quarter", "section", "invoice_date", "amount",
                  "itc_amount", "tds_books", "tds_credit", "credit_source", "doc_type"):
        v = row.get(field)
        if v not in (None, ""):
            parts.append(f"{field}={norm_name(v) if isinstance(v, str) else v}")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------

def empty_state() -> Dict[str, Any]:
    return {"version": 2, "contacts": [], "imports": [], "timeline": [],
            "data": {c: [] for c in COLLECTIONS}}


def load_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    try:
        state_path = resolve_state_path(state_path)
        if Path(state_path).is_file():
            data = json.loads(Path(state_path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                base = empty_state()
                base.update({k: data.get(k, base[k]) for k in base})
                for c in COLLECTIONS:
                    base["data"].setdefault(c, [])
                return base
    except Exception:
        pass
    return empty_state()


def save_state(state: Dict[str, Any],
               state_path: Path = DEFAULT_STATE_PATH) -> None:
    atomic_write_text(state_path, json.dumps(state, indent=2, ensure_ascii=False))


def reset_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    state = empty_state()
    save_state(state, state_path)
    return state


# --------------------------------------------------------------------------
# Tabular reading (CSV/TSV/TXT/XLSX) with header detection + mapping
# --------------------------------------------------------------------------

HEADER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "party": ("party's name", "party name", "party", "customer name",
              "customer", "client name", "debtor", "ledger name", "ledger",
              "supplier name", "supplier", "vendor name", "vendor",
              "deductor name", "name of deductor", "deductor",
              "particulars", "name"),
    "invoice_no": ("reference number", "ref no.", "ref no", "reference",
                   "invoice no", "invoice number", "inv no", "bill no",
                   "bill number", "voucher no", "vch no", "document no"),
    "invoice_date": ("invoice date", "bill date", "inv date", "date",
                     "transaction date", "voucher date"),
    "due_date": ("due on", "due date", "payment due date", "due"),
    "acceptance_date": ("acceptance date", "delivery date", "grn date"),
    "amount": ("pending amount", "outstanding amount", "outstanding",
               "balance amount", "balance", "amount due", "invoice amount",
               "bill amount", "total amount", "amount", "value",
               "closing balance", "opening amount"),
    "amount_paid": ("amount paid", "received", "paid", "receipts",
                    "amount received"),
    "credit_days": ("credit days", "credit period", "terms days",
                    "payment terms (days)", "terms"),
    "gstin": ("gstin/uin", "supplier gstin", "party gstin", "customer gstin",
              "vendor gstin", "gstin", "ctin"),
    "tan": ("tan of deductor", "deductor tan", "tan"),
    "pan": ("pan",),
    "taxable": ("taxable value", "taxable amount", "taxable", "txval",
                "assessable value"),
    "igst": ("igst", "integrated tax"),
    "cgst": ("cgst", "central tax"),
    "sgst": ("sgst", "state tax", "utgst"),
    "cess": ("cess",),
    "itc": ("itc amount", "itc", "input tax credit", "total tax"),
    "tds_books": ("tds as per books", "tds books", "tds deducted (books)",
                  "tds amount", "tds"),
    "tds_credit": ("tds deposited", "total tds deposited", "tax deposited",
                   "tds credit", "credit amount"),
    "amount_paid_credited": ("total amount paid/credited",
                             "amount paid/credited", "amount paid",
                             "gross amount"),
    "quarter": ("quarter", "qtr"),
    "section": ("section", "tds section"),
    "udyam_category": ("udyam category", "msme category", "category",
                       "vendor category", "seller category"),
    "seller_category": ("seller udyam category", "seller category",
                        "our category"),
    "status": ("status", "booking status", "payment status"),
    "overdue_days": ("overdue by days", "days overdue", "age (days)",
                     "ageing days", "age"),
    "email": ("email", "e-mail", "email id"),
    "phone": ("whatsapp", "mobile", "phone", "contact no", "contact"),
    "contact_type": ("type", "contact type", "role"),
    "client": ("client", "company", "our company", "entity"),
    "notes": ("notes", "note", "remarks"),
}


def _header_field(cell: Any) -> Optional[str]:
    text = re.sub(r"\s+", " ", str(cell or "").strip().lower())
    if not text:
        return None
    for field, aliases in HEADER_ALIASES.items():
        if text in aliases:
            return field
    for field, aliases in HEADER_ALIASES.items():
        if any(a in text for a in aliases if len(a) > 4):
            return field
    return None


def _decrypt_excel_bytes(raw: bytes, filename: str, password: Optional[str] = None) -> bytes:
    """Decrypt password-protected Excel bytes via msoffcrypto, raising typed password errors."""
    from ai_parser import (
        FilePasswordRequiredError,
        HAS_MSOFFCRYPTO,
        InvalidFilePasswordError,
    )

    if HAS_MSOFFCRYPTO:
        import msoffcrypto
        with io.BytesIO(raw) as f:
            try:
                office_file = msoffcrypto.OfficeFile(f)
                is_enc = office_file.is_encrypted()
            except Exception:
                office_file = None
                is_enc = False
            if is_enc and office_file is not None:
                if not password:
                    raise FilePasswordRequiredError(
                        f"'{filename}' is password-protected. Please enter the password to unlock it."
                    )
                decrypted = io.BytesIO()
                try:
                    office_file.load_key(password=password)
                    office_file.decrypt(decrypted)
                except Exception:
                    raise InvalidFilePasswordError(
                        f"Incorrect password for '{filename}'. Please check and try again."
                    )
                return decrypted.getvalue()
    return raw


def read_tabular(raw: bytes, filename: str, password: Optional[str] = None) -> Tuple[List[List[Any]], str]:
    """Return (rows incl. title/header rows, format label)."""
    from ai_parser import FilePasswordRequiredError, InvalidFilePasswordError

    ext = Path(filename).suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        excel_bytes = _decrypt_excel_bytes(raw, filename, password=password)
        try:
            wb = load_workbook(io.BytesIO(excel_bytes), read_only=True, data_only=True)
        except Exception as exc:
            msg = str(exc).lower()
            is_ole2 = raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
            if is_ole2 or "encrypted" in msg or "password" in msg or "not a zip file" in msg or "badzipfile" in msg:
                if not password:
                    raise FilePasswordRequiredError(
                        f"'{filename}' is password-protected. Please enter the password to unlock it."
                    )
                raise InvalidFilePasswordError(
                    f"Incorrect password for '{filename}'. Please check and try again."
                )
            raise
        ws = wb[wb.sheetnames[0]]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        return rows, "excel"
    if ext == ".xls":
        head = raw[:512].lower()
        if b"<html" in head or b"<table" in head:
            raise ValueError(
                "This .xls is actually an HTML export. Re-export as "
                "Excel (.xlsx) or CSV from Tally and import again.")
        if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            _decrypt_excel_bytes(raw, filename, password=password)
        raise ValueError("Legacy .xls is not supported; export as .xlsx or CSV.")
    text = raw.decode("utf-8-sig", errors="replace")
    sample = text[:4096]
    delimiter = "^" if sample.count("^") > sample.count(",") else (
        "\t" if sample.count("\t") > sample.count(",") else ",")
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    return rows, ("caret-text" if delimiter == "^" else "csv")


def tabular_records(raw: bytes, filename: str, password: Optional[str] = None
                    ) -> Tuple[List[Dict[str, Any]], Dict[str, str], List[Dict[str, Any]]]:
    """Detect header row, map columns, fill down party, return records.

    Each record: mapped fields + _row (1-based source row) + _raw.
    """
    rows, _fmt = read_tabular(raw, filename, password=password)
    header_idx, mapping = None, {}
    for idx, row in enumerate(rows[:20]):
        candidate: Dict[int, str] = {}
        for col, cell in enumerate(row):
            field = _header_field(cell)
            if field and field not in candidate.values():
                candidate[col] = field
        if len(candidate) >= 2:
            header_idx, mapping = idx, candidate
            break
    if header_idx is None:
        raise ValueError(
            "Could not find a header row with recognisable columns "
            "(party, invoice/reference, date, amount...).")
    header_labels = {str(rows[header_idx][c]).strip(): f
                     for c, f in mapping.items()}
    records, errors = [], []
    last_party = ""
    for idx in range(header_idx + 1, len(rows)):
        row = rows[idx]
        if not row or all(str(c or "").strip() == "" for c in row):
            continue
        rec: Dict[str, Any] = {"_row": idx + 1}
        for col, field in mapping.items():
            if col < len(row):
                rec[field] = row[col]
        party = str(rec.get("party") or "").strip()
        if party:
            last_party = party
        elif last_party and (rec.get("invoice_no") or rec.get("amount")):
            rec["party"] = last_party  # Tally fill-down group heading
            rec["_party_filled_down"] = True
        if party and not rec.get("invoice_no") and \
                parse_amount(rec.get("amount")) is None and \
                ("invoice_no" in mapping.values()
                 or "amount" in mapping.values()):
            continue  # Tally party group heading row (fill-down source)
        label = norm_name(party)
        if label in ("TOTAL", "GRAND TOTAL", "NET TOTAL") or (
                not rec.get("invoice_no") and label.startswith("TOTAL")):
            continue
        records.append(rec)
    return records, header_labels, errors


_BUCKET_RE = re.compile(
    r"(?:(\d+)\s*[-–to]+\s*(\d+)|(?:above|over|>|more than)\s*(\d+)|(\d+)\s*\+)",
    re.I)


def ageing_matrix_records(raw: bytes, filename: str, password: Optional[str] = None
                          ) -> Optional[List[Dict[str, Any]]]:
    """Detect party x ageing-bucket matrix; return party-level records."""
    rows, _ = read_tabular(raw, filename, password=password)
    for idx, row in enumerate(rows[:20]):
        buckets: Dict[int, Tuple[int, Optional[int]]] = {}
        party_col = total_col = None
        for col, cell in enumerate(row):
            text = str(cell or "").strip().lower()
            m = _BUCKET_RE.search(text)
            if m and ("day" in text or "+" in text or "above" in text):
                lo = int(m.group(1) or m.group(3) or m.group(4) or 0)
                hi = int(m.group(2)) if m.group(2) else None
                buckets[col] = (lo, hi)
            elif _header_field(cell) == "party":
                party_col = col
            elif text in ("total", "outstanding", "balance"):
                total_col = col
        if party_col is None or len(buckets) < 2:
            continue
        records = []
        for r in range(idx + 1, len(rows)):
            row = rows[r]
            if party_col >= len(row) or not str(row[party_col] or "").strip():
                continue
            party = str(row[party_col]).strip()
            if norm_name(party).startswith("TOTAL"):
                continue
            bucket_amounts, oldest = {}, 0
            for col, (lo, hi) in buckets.items():
                amt = parse_amount(row[col]) if col < len(row) else None
                if amt:
                    label = f"{lo}-{hi}" if hi else f"{lo}+"
                    bucket_amounts[label] = round(amt, 2)
                    oldest = max(oldest, lo)
            total = parse_amount(row[total_col]) if total_col is not None \
                and total_col < len(row) else None
            if total is None:
                total = round(sum(bucket_amounts.values()), 2)
            if total and total > 0:
                records.append({
                    "_row": r + 1, "party": party, "amount": total,
                    "invoice_no": f"AGEING-{norm_name(party)[:24]}",
                    "overdue_days": oldest, "buckets": bucket_amounts,
                    "_matrix": True,
                    "not_due": oldest == 0,
                })
        return records
    return None


# --------------------------------------------------------------------------
# Row normalisers -> collections
# --------------------------------------------------------------------------

def _err(errors, row, field, message):
    errors.append({"row": row, "field": field, "message": message})


def _outstanding_row(rec, client, direction, errors, warnings):
    party = str(rec.get("party") or "").strip()
    amount = parse_amount(rec.get("amount"))
    if amount is not None:
        amount = abs(amount)
    paid = parse_amount(rec.get("amount_paid")) or 0.0
    if not party:
        _err(errors, rec.get("_row"), "party", "Missing party name; row skipped")
        return None
    if amount is None or amount <= 0:
        _err(errors, rec.get("_row"), "amount",
             f"Missing/invalid amount for {party}; row skipped")
        return None
    invoice_date = parse_date(rec.get("invoice_date"))
    due = parse_date(rec.get("due_date"))
    credit = parse_amount(rec.get("credit_days"))
    acceptance = parse_date(rec.get("acceptance_date")) or invoice_date
    if due is None and acceptance and credit:
        due = acceptance + timedelta(days=int(credit))
    if invoice_date is None and not rec.get("_matrix"):
        warnings.append({"row": rec.get("_row"), "field": "invoice_date",
                         "message": f"No invoice date for {party}; "
                                    "deadline may be understated"})
    gstin = _clean_id(rec.get("gstin"))
    if gstin and not _GSTIN_RE.match(gstin):
        warnings.append({"row": rec.get("_row"), "field": "gstin",
                         "message": f"GSTIN {gstin} does not match the "
                                    "15-character pattern; kept as-is"})
    base = {
        "client": client, "invoice_no": str(rec.get("invoice_no") or "").strip()
        or f"REF-{rec.get('_row')}",
        "invoice_date": _iso(invoice_date), "acceptance_date": _iso(acceptance),
        "due_date": _iso(due), "amount": round(amount, 2),
        "amount_paid": round(paid, 2),
        "terms_days": int(credit) if credit else None,
        "_row": rec.get("_row"),
    }
    if rec.get("not_due"):
        base["not_due"] = True
    if rec.get("buckets"):
        base["ageing_buckets"] = rec["buckets"]
        base["overdue_days_reported"] = rec.get("overdue_days")
    if direction == "payables":
        base.update({"vendor": party, "vendor_gstin": gstin or None,
                     "vendor_udyam_category":
                     str(rec.get("udyam_category") or "").strip() or None})
    else:
        base.update({"customer": party, "customer_gstin": gstin or None,
                     "seller_udyam_category":
                     str(rec.get("seller_category")
                         or rec.get("udyam_category") or "").strip() or None})
    return base


def _purchase_row(rec, client, errors, warnings):
    party = str(rec.get("party") or "").strip()
    gstin = _clean_id(rec.get("gstin"))
    taxable = parse_amount(rec.get("taxable")) or 0.0
    tax = sum(parse_amount(rec.get(k)) or 0.0
              for k in ("igst", "cgst", "sgst", "cess"))
    itc = parse_amount(rec.get("itc"))
    if itc is None:
        itc = round(tax, 2)
    total = parse_amount(rec.get("amount"))
    if not party and not gstin:
        _err(errors, rec.get("_row"), "party",
             "Missing supplier name and GSTIN; row skipped")
        return None
    if not rec.get("invoice_no"):
        _err(errors, rec.get("_row"), "invoice_no",
             f"Missing invoice number for {party or gstin}; row skipped")
        return None
    if itc <= 0 and (total or 0) <= 0:
        _err(errors, rec.get("_row"), "itc",
             f"Missing ITC/tax amount for {party}; row skipped")
        return None
    if not gstin:
        warnings.append({"row": rec.get("_row"), "field": "gstin",
                         "message": f"No supplier GSTIN for {party}; "
                                    "2B matching will use name + invoice"})
    elif not _GSTIN_RE.match(gstin):
        warnings.append({"row": rec.get("_row"), "field": "gstin",
                         "message": f"GSTIN {gstin} looks malformed"})
    return {
        "client": client, "supplier": party or gstin,
        "supplier_gstin": gstin or None,
        "invoice_no": str(rec.get("invoice_no")).strip(),
        "invoice_date": _iso(parse_date(rec.get("invoice_date"))),
        "taxable_amount": round(taxable, 2), "itc_amount": round(itc, 2),
        "invoice_value": round(total, 2) if total else None,
        "_row": rec.get("_row"),
    }


def _tds_books_row(rec, client, errors, warnings):
    party = str(rec.get("party") or "").strip()
    tan = _clean_id(rec.get("tan"))
    books = parse_amount(rec.get("tds_books"))
    if books is None:
        books = parse_amount(rec.get("amount"))
    if not party and not tan:
        _err(errors, rec.get("_row"), "party",
             "Missing deductor name and TAN; row skipped")
        return None
    if books is None or books <= 0:
        _err(errors, rec.get("_row"), "tds_books",
             f"Missing TDS (books) amount for {party or tan}; row skipped")
        return None
    if tan and not _TAN_RE.match(tan):
        warnings.append({"row": rec.get("_row"), "field": "tan",
                         "message": f"TAN {tan} looks malformed"})
    return {
        "client": client, "deductor": party or tan, "deductor_tan": tan or None,
        "quarter": str(rec.get("quarter") or "").strip().upper() or None,
        "section": str(rec.get("section") or "").strip() or None,
        "tds_books": round(books, 2),
        "amount_paid_credited": parse_amount(rec.get("amount_paid_credited")),
        "_row": rec.get("_row"),
    }


# --------------------------------------------------------------------------
# Tally XML outstanding
# --------------------------------------------------------------------------

def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].upper()


def _child_text(elem, names) -> str:
    for child in elem:
        if _xml_local(child.tag) in names:
            return (child.text or "").strip()
    return ""


def _credit_period_due(bill_date, text, jd_attr):
    text = str(text or "").strip()
    if jd_attr:
        try:
            # Tally JD: day number with 1-Jan-1900 as day 1.
            return date(1900, 1, 1) + timedelta(days=int(jd_attr) - 1)
        except (TypeError, ValueError):
            pass
    if text.isdigit() and bill_date:
        return bill_date + timedelta(days=int(text))
    parsed = parse_date(text)
    if parsed:
        return parsed
    m = re.match(r"(\d+)\s*days?", text, re.I)
    if m and bill_date:
        return bill_date + timedelta(days=int(m.group(1)))
    return None


def parse_tally_xml(raw: bytes, client: str, direction: str):
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid XML: {exc}")
    rows, errors, warnings = [], [], []
    parents = {child: parent for parent in root.iter() for child in parent}

    def ancestor(elem, names):
        node = parents.get(elem)
        while node is not None:
            if _xml_local(node.tag) in names:
                return node
            node = parents.get(node)
        return None

    bill_allocs = [e for e in root.iter()
                   if _xml_local(e.tag) == "BILLALLOCATIONS.LIST"]
    if not bill_allocs:
        raise ValueError(
            "No BILLALLOCATIONS found. Export bill-wise outstanding "
            "(masters or Day Book XML) or use the Excel outstanding export.")
    for idx, alloc in enumerate(bill_allocs, start=1):
        ref = _child_text(alloc, ("NAME",))
        bill_type = _child_text(alloc, ("BILLTYPE",))
        if bill_type and norm_name(bill_type) not in ("NEW REF", "ADVANCE"):
            continue  # Agst Ref / On Account are settlements, not bills
        amount_raw = (_child_text(alloc, ("OPENINGBALANCE", "AMOUNT",
                                           "CLOSINGBALANCE")))
        amount = parse_amount(amount_raw)
        ledger = ancestor(alloc, ("LEDGER",))
        voucher = ancestor(alloc, ("VOUCHER",))
        party = ""
        gstin = ""
        parent_group = ""
        if ledger is not None:
            party = ledger.get("NAME") or _child_text(ledger, ("NAME",))
            parent_group = _child_text(ledger, ("PARENT",))
            gstin = _clean_id(_child_text(
                ledger, ("PARTYGSTIN", "GSTIN", "LEDGSTIN")))
            if not gstin:
                for node in ledger.iter():
                    if _xml_local(node.tag) in ("GSTIN", "PARTYGSTIN") \
                            and node.text:
                        gstin = _clean_id(node.text)
                        break
        if not party and voucher is not None:
            party = _child_text(voucher, ("PARTYLEDGERNAME",))
            gstin = gstin or _clean_id(_child_text(voucher, ("PARTYGSTIN",)))
        if not party:
            entry = ancestor(alloc, ("LEDGERENTRIES.LIST",
                                     "ALLLEDGERENTRIES.LIST"))
            if entry is not None:
                party = _child_text(entry, ("LEDGERNAME",))
        if amount is None or amount == 0:
            _err(errors, idx, "amount",
                 f"Bill {ref or idx} has no amount; skipped")
            continue
        if not party:
            _err(errors, idx, "party",
                 f"Bill {ref or idx} has no party ledger; skipped")
            continue
        bill_date = parse_date(_child_text(alloc, ("BILLDATE", "DATE")))
        if bill_date is None and voucher is not None:
            bill_date = parse_date(_child_text(voucher, ("DATE",)))
        credit_elem = None
        for child in alloc:
            if _xml_local(child.tag) in ("BILLCREDITPERIOD",
                                         "CREDITPERIOD"):
                credit_elem = child
        due = None
        terms = None
        if credit_elem is not None:
            due = _credit_period_due(
                bill_date, credit_elem.text,
                credit_elem.get("JD") or credit_elem.get("jd"))
            if due and bill_date:
                terms = (due - bill_date).days
        # Tally sign: debit negative. Debtors bills are debit (negative),
        # creditors credit (positive) in masters opening bills.
        if direction == "auto":
            group = norm_name(parent_group)
            if "CREDITOR" in group or "PAYABLE" in group:
                row_direction = "payables"
            elif "DEBTOR" in group or "RECEIVABLE" in group:
                row_direction = "receivables"
            else:
                row_direction = "receivables" if amount < 0 else "payables"
        else:
            row_direction = direction
        rec = {"party": party, "invoice_no": ref or f"BILL-{idx}",
               "invoice_date": _iso(bill_date), "due_date": _iso(due),
               "amount": abs(amount), "gstin": gstin,
               "credit_days": terms, "_row": idx}
        row = _outstanding_row(rec, client, row_direction, errors, warnings)
        if row:
            row["_collection"] = row_direction
            rows.append(row)
    return rows, errors, warnings


# --------------------------------------------------------------------------
# GSTR-2B JSON
# --------------------------------------------------------------------------

def _tax_from(node: Dict[str, Any]) -> Tuple[float, float]:
    """(taxable, tax) preferring invoice totals, else summing items."""
    def pick(d, *keys):
        for k in keys:
            if d.get(k) not in (None, ""):
                return parse_amount(d.get(k)) or 0.0
        return None
    taxable = pick(node, "txval", "taxable_value")
    heads = [pick(node, "igst", "iamt"), pick(node, "cgst", "camt"),
             pick(node, "sgst", "samt", "utgst"), pick(node, "cess", "csamt")]
    if taxable is not None or any(h is not None for h in heads):
        return round(taxable or 0.0, 2), round(sum(h or 0.0 for h in heads), 2)
    items = node.get("items") or []
    if not items and node.get("itms"):
        items = [i.get("itm_det") or i for i in node["itms"]]
    taxable = sum(parse_amount(i.get("txval")) or 0.0 for i in items)
    tax = sum(sum(parse_amount(i.get(k)) or 0.0
                  for k in ("igst", "iamt", "cgst", "camt",
                            "sgst", "samt", "cess", "csamt"))
              for i in items)
    return round(taxable, 2), round(tax, 2)


def parse_gstr2b_json(raw: bytes, client: str):
    try:
        doc = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError(f"Invalid JSON: {exc}")
    data = doc.get("data") if isinstance(doc, dict) else None
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        data = data["data"]
    if not isinstance(data, dict):
        data = doc if isinstance(doc, dict) else {}
    docdata = data.get("docdata") or data
    receiver_gstin = _clean_id(data.get("gstin"))
    period = str(data.get("rtnprd") or "")
    rows, errors, warnings = [], [], []
    counter = [0]

    def add(row):
        counter[0] += 1
        row["_row"] = counter[0]
        row.setdefault("client", client)
        row.setdefault("receiver_gstin", receiver_gstin or None)
        row.setdefault("period", period or None)
        rows.append(row)

    for section in ("b2b", "b2ba"):
        for supplier in docdata.get(section) or []:
            ctin = _clean_id(supplier.get("ctin"))
            name = str(supplier.get("trdnm") or ctin).strip()
            for inv in supplier.get("inv") or []:
                taxable, tax = _tax_from(inv)
                add({
                    "supplier": name, "supplier_gstin": ctin or None,
                    "invoice_no": str(inv.get("inum") or "").strip(),
                    "invoice_date": _iso(parse_date(
                        inv.get("dt") or inv.get("idt"))),
                    "taxable_amount": taxable, "itc_amount": tax,
                    "invoice_value": parse_amount(inv.get("val")),
                    "itc_available": str(inv.get("itcavl") or "Y").upper(),
                    "itc_reason": str(inv.get("rsn") or "") or None,
                    "reverse_charge": str(
                        inv.get("rev") or inv.get("rchrg") or "N").upper(),
                    "supplier_filed_date": _iso(parse_date(
                        supplier.get("supfildt"))),
                    "doc_type": section,
                })
    for section in ("cdnr", "cdnra"):
        for supplier in docdata.get(section) or []:
            ctin = _clean_id(supplier.get("ctin"))
            name = str(supplier.get("trdnm") or ctin).strip()
            for note in supplier.get("nt") or []:
                taxable, tax = _tax_from(note)
                note_type = str(note.get("typ") or note.get("ntty")
                                or "C").upper()
                sign = -1 if note_type == "C" else 1
                add({
                    "supplier": name, "supplier_gstin": ctin or None,
                    "invoice_no": str(note.get("ntnum")
                                      or note.get("nt_num") or "").strip(),
                    "invoice_date": _iso(parse_date(
                        note.get("dt") or note.get("idt"))),
                    "taxable_amount": round(sign * taxable, 2),
                    "itc_amount": round(sign * tax, 2),
                    "invoice_value": parse_amount(note.get("val")),
                    "itc_available": str(note.get("itcavl") or "Y").upper(),
                    "itc_reason": str(note.get("rsn") or "") or None,
                    "doc_type": f"{section}-{note_type}",
                })
    for supplier in docdata.get("isd") or []:
        ctin = _clean_id(supplier.get("ctin"))
        name = str(supplier.get("trdnm") or ctin).strip()
        for doc_row in (supplier.get("doclist")
                        or supplier.get("isd_credit") or []):
            taxable, tax = _tax_from(doc_row)
            add({
                "supplier": name, "supplier_gstin": ctin or None,
                "invoice_no": str(doc_row.get("docnum") or "").strip(),
                "invoice_date": _iso(parse_date(doc_row.get("docdt"))),
                "taxable_amount": taxable, "itc_amount": tax,
                "invoice_value": None, "itc_available": "Y",
                "doc_type": "isd",
            })

    def walk_impg(node):
        if isinstance(node, dict):
            if node.get("boenum") or node.get("benum"):
                taxable, tax = _tax_from(node)
                add({
                    "supplier": f"Import BOE {node.get('portcode') or node.get('portcd') or ''}".strip(),
                    "supplier_gstin": None,
                    "invoice_no": str(node.get("boenum")
                                      or node.get("benum")).strip(),
                    "invoice_date": _iso(parse_date(
                        node.get("boedt") or node.get("bedt"))),
                    "taxable_amount": taxable, "itc_amount": tax,
                    "invoice_value": None, "itc_available": "Y",
                    "doc_type": "impg",
                })
                return
            for v in node.values():
                walk_impg(v)
        elif isinstance(node, list):
            for v in node:
                walk_impg(v)

    walk_impg(docdata.get("impg"))
    walk_impg(docdata.get("impgsez"))
    if not rows:
        raise ValueError(
            "No GSTR-2B documents found (expected data.docdata.b2b/cdnr/"
            "isd/impg). Check this is a 2B JSON, not GSTR-1/3B.")
    for row in rows:
        if not row["invoice_no"]:
            _err(errors, row["_row"], "invoice_no",
                 "2B document without invoice/document number; kept for "
                 "totals but cannot match purchases")
    meta = {"receiver_gstin": receiver_gstin, "period": period}
    return rows, errors, warnings, meta


# --------------------------------------------------------------------------
# AIS (decrypted grid JSON / category CSV) and Form 26AS
# --------------------------------------------------------------------------

_TAN_IN_TEXT = re.compile(r"\b([A-Z]{4}\d{5}[A-Z])\b")


def _grid_records(node: Dict[str, Any]) -> List[Dict[str, Any]]:
    labels = []
    for lab in node.get("columnLabel") or []:
        labels.append(str(lab.get("name") if isinstance(lab, dict)
                          else lab).strip())
    records = []
    for row in node.get("columnData") or []:
        if isinstance(row, list):
            records.append({labels[i]: row[i] for i in range(
                min(len(labels), len(row)))})
    return records


def _label_pick(rec: Dict[str, Any], *patterns) -> Any:
    for pattern in patterns:
        for key, val in rec.items():
            if re.search(pattern, key.lower()):
                return val
    return None


def parse_ais_json(raw: bytes, client: str):
    text = raw.decode("utf-8-sig", errors="replace").strip()
    if not text.startswith("{"):
        raise ValueError(
            "This does not look like decrypted AIS JSON. The portal "
            "download is encrypted: open it in the official AIS Utility "
            "(password PAN + DOB DDMMYYYY) and export, or download the "
            "per-category CSV and import that instead.")
    try:
        doc = json.loads(text)
    except Exception as exc:
        raise ValueError(f"Invalid JSON: {exc}")
    rows, errors, warnings = [], [], []
    counter = [0]
    part_b = doc.get("partB") or {}
    sections = part_b.get("sections") if isinstance(part_b, dict) else None
    if sections is None and isinstance(part_b, list):
        sections = part_b
    if not sections:
        # Tolerant fallback: any nested grid with TDS-ish labels.
        sections = [{"title": "AIS", "elements": [doc]}]
    for section in sections:
        sec_title = str(section.get("title") or "")
        for element in section.get("elements") or [section]:
            el_title = str(element.get("title") or sec_title)
            source_label = str(element.get("l1Src") or element.get("l2Src")
                               or "")
            tan_match = _TAN_IN_TEXT.search(source_label.upper())
            grids = []
            for key in ("l2", "l1"):
                if isinstance(element.get(key), dict):
                    grids.append((key, _grid_records(element[key])))
            if element.get("columnLabel"):
                grids.append(("element", _grid_records(element)))
            is_tds = bool(re.search(r"\bTDS\b|\bTCS\b|194|192|206C",
                                    f"{sec_title} {el_title}", re.I))
            for level, records in grids:
                for rec in records:
                    counter[0] += 1
                    deposited = parse_amount(_label_pick(
                        rec, r"tds deposited", r"tax deposited",
                        r"tds deducted", r"modified value",
                        r"reported value", r"^amount$"))
                    if not is_tds or deposited is None:
                        continue
                    deductor = str(_label_pick(
                        rec, r"information source", r"deductor",
                        r"source") or source_label or el_title).strip()
                    deductor = re.sub(r"\(TAN:.*?\)", "", deductor).strip()
                    tan = _clean_id(_label_pick(rec, r"\btan\b")) or (
                        tan_match.group(1) if tan_match else "")
                    section_code = str(_label_pick(
                        rec, r"information code", r"section") or "").strip()
                    if not section_code:
                        m = re.search(r"\b(19\d[A-Z]?|206C\w*)\b", el_title)
                        section_code = m.group(1) if m else ""
                    rows.append({
                        "client": client, "deductor": deductor or tan,
                        "deductor_tan": tan or None,
                        "quarter": str(_label_pick(rec, r"quarter")
                                       or "").strip().upper() or None,
                        "section": section_code or None,
                        "tds_credit": round(deposited, 2),
                        "amount_paid_credited": parse_amount(_label_pick(
                            rec, r"amount paid", r"amount credited")),
                        "credit_source": "AIS", "_row": counter[0],
                    })
            # Avoid double-counting l1 summary + l2 detail for one element:
            # if both levels produced rows, keep detail (l2) only.
            # (Handled by dedupe keys differing on quarter; summary rows
            # without quarter are dropped when detail exists.)
    detail_keys = {(norm_name(r["deductor"]), r["deductor_tan"])
                   for r in rows if r.get("quarter")}
    rows = [r for r in rows if r.get("quarter") or
            (norm_name(r["deductor"]), r["deductor_tan"]) not in detail_keys]
    if not rows:
        warnings.append({"row": None, "field": "ais",
                         "message": "No TDS/TCS credit rows found in this "
                                    "AIS file; other AIS categories are "
                                    "not imported in Phase 2"})
    return rows, errors, warnings


def parse_26as_text(raw: bytes, client: str):
    text = raw.decode("utf-8-sig", errors="replace")
    lines = [ln.rstrip("\n") for ln in text.splitlines()]
    rows, errors, warnings = [], [], []
    current_deductor, current_tan = "", ""
    header_map: Dict[int, str] = {}
    in_tds_part = False
    for idx, line in enumerate(lines, start=1):
        if "^" not in line:
            m = re.match(r"\s*part\s+([a-z0-9]+)\b", line, re.I)
            if m:
                in_tds_part = m.group(1).lower() in ("a", "a1", "a2", "b")
                header_map = {}
            continue
        cells = [c.strip() for c in line.split("^")]
        joined = " ".join(cells).lower()
        if "name of deductor" in joined or "name of collector" in joined:
            header_map = {}
            for col, cell in enumerate(cells):
                field = _header_field(cell)
                if field:
                    header_map[col] = field
            in_tds_part = True
            continue
        if "section" in joined and "transaction date" in joined:
            header_map = {}
            for col, cell in enumerate(cells):
                field = _header_field(cell)
                if field:
                    header_map[col] = field
                if "status of booking" in cell.lower():
                    header_map[col] = "status"
                if "tax deducted" in cell.lower() or \
                        "tax collected" in cell.lower():
                    header_map[col] = "tds_deducted"
            continue
        if "major head" in joined or "bsr code" in joined:
            header_map = {}
            in_tds_part = False
            continue
        if not in_tds_part or not header_map:
            continue
        # Deductor summary row appearing after a detail header block:
        # SrNo ^ Name ^ TAN ^ totals...
        if len(cells) >= 3 and _TAN_RE.match(_clean_id(cells[2])):
            current_deductor = cells[1].strip()
            current_tan = _clean_id(cells[2])
            continue
        rec = {f: cells[c] for c, f in header_map.items() if c < len(cells)}
        if rec.get("party") and rec.get("tan"):
            current_deductor = str(rec["party"]).strip()
            current_tan = _clean_id(rec["tan"])
            continue  # summary row; detail rows carry transactions
        deposited = parse_amount(rec.get("tds_credit"))
        if deposited is None:
            deposited = parse_amount(rec.get("tds_deducted"))
        if deposited is None or not current_deductor:
            continue
        txn_date = parse_date(rec.get("invoice_date"))
        quarter = None
        if txn_date:
            quarter = f"Q{((txn_date.month - 1) // 3) + 1}"
            # Indian FY quarters: Apr-Jun Q1 ... Jan-Mar Q4.
            quarter = "Q" + str(((txn_date.month - 4) % 12) // 3 + 1)
        rows.append({
            "client": client, "deductor": current_deductor,
            "deductor_tan": current_tan or None, "quarter": quarter,
            "section": str(rec.get("section") or "").strip() or None,
            "tds_credit": round(deposited, 2),
            "amount_paid_credited": parse_amount(
                rec.get("amount_paid_credited") or rec.get("amount")),
            "booking_status": str(rec.get("status") or "").strip() or None,
            "credit_source": "26AS", "_row": idx,
        })
    if not rows:
        raise ValueError(
            "No Part A TDS rows found. Expected TRACES 26AS text "
            "(caret-delimited) with deductor summary + transaction rows, "
            "or use CSV/JSON export.")
    return rows, errors, warnings


def _credit_row(rec, client, source, errors, warnings):
    party = str(rec.get("party") or rec.get("deductor") or "").strip()
    tan = _clean_id(rec.get("tan") or rec.get("deductor_tan"))
    credit = parse_amount(rec.get("tds_credit"))
    if credit is None:
        credit = parse_amount(rec.get("amount"))
    if not party and not tan:
        _err(errors, rec.get("_row"), "party",
             "Missing deductor name and TAN; row skipped")
        return None
    if credit is None:
        _err(errors, rec.get("_row"), "tds_credit",
             f"Missing TDS credit amount for {party or tan}; row skipped")
        return None
    return {
        "client": client, "deductor": party or tan,
        "deductor_tan": tan or None,
        "quarter": str(rec.get("quarter") or "").strip().upper() or None,
        "section": str(rec.get("section") or "").strip() or None,
        "tds_credit": round(credit, 2),
        "amount_paid_credited": parse_amount(
            rec.get("amount_paid_credited")),
        "credit_source": source, "_row": rec.get("_row"),
    }


# --------------------------------------------------------------------------
# Import orchestration: preview (parse only) and commit (dedupe + store)
# --------------------------------------------------------------------------

def parse_import(kind: str, filename: str, raw: bytes, client: str,
                 direction: str = "auto",
                 password: Optional[str] = None) -> Dict[str, Any]:
    kind = str(kind or "").strip().lower()
    if kind not in IMPORT_KINDS:
        raise ValueError(f"Unknown import kind '{kind}'. "
                         f"Allowed: {', '.join(IMPORT_KINDS)}")
    if not raw:
        raise ValueError("Empty file")
    if len(raw) > 25 * 1024 * 1024:
        raise ValueError("File too large (25 MB limit)")
    ext = Path(filename).suffix.lower()
    client = str(client or "").strip()
    rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    mapping: Dict[str, str] = {}
    meta: Dict[str, Any] = {}
    collection = None

    if kind == "tally_outstanding" and ext == ".xml":
        rows, errors, warnings = parse_tally_xml(raw, client, direction)
        collection = "mixed_outstanding"
    elif kind in ("tally_outstanding", "receivables_ageing"):
        dirn = direction if direction in ("receivables", "payables") \
            else "receivables"
        matrix = ageing_matrix_records(raw, filename, password=password) \
            if kind == "receivables_ageing" else None
        if matrix is not None:
            records, mapping = matrix, {"party x ageing buckets": "amount"}
            meta["format"] = "ageing-matrix"
        else:
            records, mapping, _ = tabular_records(raw, filename, password=password)
        for rec in records:
            row = _outstanding_row(rec, client, dirn, errors, warnings)
            if row:
                row["_collection"] = dirn
                rows.append(row)
        collection = dirn
    elif kind == "purchase_register":
        if ext == ".json":
            doc = json.loads(raw.decode("utf-8-sig"))
            raw_rows = doc if isinstance(doc, list) else \
                doc.get("purchases") or doc.get("items") or []
            records = [{**r, "_row": i + 1} for i, r in enumerate(raw_rows)]
            # Normalise JSON keys through the same alias mapping.
            records = [{(_header_field(k) or k): v for k, v in r.items()}
                       for r in records]
        else:
            records, mapping, _ = tabular_records(raw, filename, password=password)
        for rec in records:
            row = _purchase_row(rec, client, errors, warnings)
            if row:
                rows.append(row)
        collection = "purchases"
    elif kind == "gstr2b":
        if ext == ".json":
            rows, errors, warnings, meta = parse_gstr2b_json(raw, client)
        else:
            records, mapping, _ = tabular_records(raw, filename, password=password)
            for rec in records:
                row = _purchase_row(rec, client, errors, warnings)
                if row:
                    row.update({"itc_available": "Y", "doc_type": "b2b-csv"})
                    rows.append(row)
        collection = "gstr2b"
    elif kind == "tds_books":
        if ext == ".json":
            doc = json.loads(raw.decode("utf-8-sig"))
            raw_rows = doc if isinstance(doc, list) else doc.get("tds") or []
            records = [{(_header_field(k) or k): v
                        for k, v in {**r, "_row": i + 1}.items()}
                       for i, r in enumerate(raw_rows)]
        else:
            records, mapping, _ = tabular_records(raw, filename, password=password)
        for rec in records:
            row = _tds_books_row(rec, client, errors, warnings)
            if row:
                rows.append(row)
        collection = "tds_books"
    elif kind == "ais":
        if ext == ".json":
            rows, errors, warnings = parse_ais_json(raw, client)
        else:
            records, mapping, _ = tabular_records(raw, filename, password=password)
            for rec in records:
                row = _credit_row(rec, client, "AIS", errors, warnings)
                if row:
                    rows.append(row)
        collection = "tds_credits"
    elif kind == "form26as":
        if ext == ".json":
            doc = json.loads(raw.decode("utf-8-sig"))
            raw_rows = doc if isinstance(doc, list) else \
                doc.get("tds") or doc.get("partA") or []
            for i, r in enumerate(raw_rows):
                rec = {(_header_field(k) or k): v for k, v in r.items()}
                rec["_row"] = i + 1
                row = _credit_row(rec, client, "26AS", errors, warnings)
                if row:
                    rows.append(row)
        elif ext in (".txt", ".text") or b"^" in raw[:8192]:
            rows, errors, warnings = parse_26as_text(raw, client)
        else:
            records, mapping, _ = tabular_records(raw, filename, password=password)
            for rec in records:
                row = _credit_row(rec, client, "26AS", errors, warnings)
                if row:
                    rows.append(row)
        collection = "tds_credits"
    elif kind == "contacts":
        records, mapping, _ = tabular_records(raw, filename, password=password)
        for rec in records:
            contact, errs = normalise_contact({
                "name": rec.get("party"), "gstin": rec.get("gstin"),
                "pan": rec.get("pan"), "tan": rec.get("tan"),
                "email": rec.get("email"), "phone": rec.get("phone"),
                "type": rec.get("contact_type"),
                "client": rec.get("client") or client,
                "udyam_category": rec.get("udyam_category"),
                "notes": rec.get("notes"),
            })
            if errs:
                for e in errs:
                    _err(errors, rec.get("_row"), "contact", e)
            else:
                contact["_row"] = rec.get("_row")
                rows.append(contact)
        collection = "contacts"

    if kind != "contacts" and not client:
        raise ValueError("Client name is required for this import "
                         "(which CA-firm client does this file belong to?)")
    seen, unique, dup_in_file = set(), [], 0
    for row in rows:
        coll = row.get("_collection") or collection
        key = _dedupe_key(coll, row) if coll != "contacts" else \
            _contact_key(row)
        row["_dedupe_key"] = key
        if key in seen:
            dup_in_file += 1
            warnings.append({"row": row.get("_row"), "field": "duplicate",
                             "message": "Duplicate row inside file; "
                                        "only the first copy is kept"})
            continue
        seen.add(key)
        unique.append(row)
    return {
        "kind": kind, "filename": filename, "client": client,
        "direction": direction, "collection": collection,
        "mapping": mapping, "meta": meta, "rows": unique,
        "errors": errors, "warnings": warnings,
        "summary": {
            "rows_parsed": len(rows), "accepted": len(unique),
            "duplicates_in_file": dup_in_file,
            "errors": len(errors), "warnings": len(warnings),
        },
    }


def commit_import(parsed: Dict[str, Any],
                  state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    state = load_state(state_path)
    import_id = "imp_" + secrets.token_hex(6)
    now = int(time.time())
    added, duplicates = 0, 0
    if parsed["collection"] == "contacts":
        existing = {_contact_key(c) for c in state["contacts"]}
        for row in parsed["rows"]:
            if _contact_key(row) in existing:
                duplicates += 1
                continue
            contact = {k: v for k, v in row.items()
                       if not k.startswith("_")}
            if not contact.get("id"):
                contact["id"] = "ct_" + secrets.token_hex(6)
            contact["provenance"] = {
                "file": parsed["filename"], "kind": parsed["kind"],
                "row": row.get("_row"), "import_id": import_id,
                "imported_at": now}
            state["contacts"].append(contact)
            existing.add(_contact_key(row))
            added += 1
    else:
        for row in parsed["rows"]:
            coll = row.get("_collection") or parsed["collection"]
            existing = {r.get("_dedupe_key") for r in state["data"][coll]}
            if row["_dedupe_key"] in existing:
                duplicates += 1
                continue
            stored = {k: v for k, v in row.items() if k != "_collection"}
            stored["provenance"] = {
                "file": parsed["filename"], "kind": parsed["kind"],
                "row": row.get("_row"), "import_id": import_id,
                "imported_at": now}
            state["data"][coll].append(stored)
            added += 1
    record = {
        "import_id": import_id, "kind": parsed["kind"],
        "filename": parsed["filename"], "client": parsed["client"],
        "added": added, "duplicates_skipped": duplicates,
        "errors": len(parsed["errors"]), "warnings": len(parsed["warnings"]),
        "imported_at": now,
    }
    state["imports"].append(record)
    save_state(state, state_path)
    return {**record, "summary": parsed["summary"],
            "errors_detail": parsed["errors"][:50],
            "warnings_detail": parsed["warnings"][:50]}


# --------------------------------------------------------------------------
# Counterparty contact master
# --------------------------------------------------------------------------

def normalise_contact(data: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    errors = []
    name = str(data.get("name") or "").strip()
    if not name:
        errors.append("Contact name is required")
    gstin = _clean_id(data.get("gstin"))
    pan = _clean_id(data.get("pan")) or (gstin[2:12] if len(gstin) == 15 else "")
    tan = _clean_id(data.get("tan"))
    email = str(data.get("email") or "").strip()
    phone = re.sub(r"[^\d+]", "", str(data.get("phone") or ""))
    ctype = str(data.get("type") or "other").strip().lower()
    if ctype not in CONTACT_TYPES:
        ctype = "other"
    if gstin and not _GSTIN_RE.match(gstin):
        errors.append(f"GSTIN {gstin} is not a valid 15-character GSTIN")
    if pan and not _PAN_RE.match(pan):
        errors.append(f"PAN {pan} is not a valid PAN")
    if tan and not _TAN_RE.match(tan):
        errors.append(f"TAN {tan} is not a valid TAN")
    if email and not _EMAIL_RE.match(email):
        errors.append(f"Email {email} looks invalid")
    if phone and not (10 <= len(re.sub(r"\D", "", phone)) <= 15):
        errors.append(f"Phone {phone} should have 10-15 digits")
    contact = {
        "id": str(data.get("id") or "").strip() or None,
        "name": name, "gstin": gstin or None, "pan": pan or None,
        "tan": tan or None, "email": email or None,
        "phone": phone or None, "type": ctype,
        "client": str(data.get("client") or "").strip() or None,
        "udyam_category": str(data.get("udyam_category") or "").strip()
        or None,
        "notes": str(data.get("notes") or "").strip() or None,
    }
    return contact, errors


def _contact_key(contact: Dict[str, Any]) -> str:
    for field in ("gstin", "tan", "email"):
        if contact.get(field):
            return f"{field}:{str(contact[field]).upper()}"
    return f"name:{norm_name(contact.get('name'))}|{norm_name(contact.get('client'))}"


def save_contact(data: Dict[str, Any],
                 state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    contact, errors = normalise_contact(data)
    if errors:
        raise ValueError("; ".join(errors))
    state = load_state(state_path)
    if contact["id"]:
        for idx, existing in enumerate(state["contacts"]):
            if existing.get("id") == contact["id"]:
                contact["provenance"] = existing.get("provenance")
                state["contacts"][idx] = contact
                save_state(state, state_path)
                return contact
        raise ValueError(f"Contact {contact['id']} not found")
    key = _contact_key(contact)
    for existing in state["contacts"]:
        if _contact_key(existing) == key:
            raise ValueError(
                f"A contact with the same GSTIN/TAN/email already exists: "
                f"{existing.get('name')}")
    contact["id"] = "ct_" + secrets.token_hex(6)
    state["contacts"].append(contact)
    save_state(state, state_path)
    return contact


def delete_contact(contact_id: str,
                   state_path: Path = DEFAULT_STATE_PATH) -> bool:
    state = load_state(state_path)
    before = len(state["contacts"])
    state["contacts"] = [c for c in state["contacts"]
                         if c.get("id") != contact_id]
    save_state(state, state_path)
    return len(state["contacts"]) < before


def list_contacts(query: str = "",
                  state_path: Path = DEFAULT_STATE_PATH) -> List[Dict[str, Any]]:
    state = load_state(state_path)
    q = norm_name(query)
    contacts = state["contacts"]
    if q:
        contacts = [c for c in contacts if q in norm_name(
            f"{c.get('name')} {c.get('gstin')} {c.get('tan')} "
            f"{c.get('email')} {c.get('client')} {c.get('type')}")]
    return sorted(contacts, key=lambda c: norm_name(c.get("name")))


def match_contact(contacts: List[Dict[str, Any]], name: str,
                  gstin: Optional[str] = None, tan: Optional[str] = None,
                  pan: Optional[str] = None) -> Tuple[Optional[Dict], Optional[Dict]]:
    """Return (exact match, fuzzy candidate or None)."""
    gstin, tan, pan = _clean_id(gstin), _clean_id(tan), _clean_id(pan)
    if gstin and not pan and len(gstin) == 15:
        pan = gstin[2:12]
    for c in contacts:
        if gstin and c.get("gstin") == gstin:
            return c, None
        if tan and c.get("tan") == tan:
            return c, None
        if pan and c.get("pan") == pan and norm_name(c.get("name")) == norm_name(name):
            return c, None
    target = norm_name(name)
    for c in contacts:
        if target and norm_name(c.get("name")) == target:
            return c, None
    best, best_ratio = None, 0.0
    for c in contacts:
        ratio = SequenceMatcher(None, target,
                                norm_name(c.get("name"))).ratio()
        if ratio > best_ratio:
            best, best_ratio = c, ratio
    if best is not None and best_ratio >= 0.82:
        return None, {"contact": best, "similarity": round(best_ratio, 2)}
    return None, None


def contacts_to_csv(contacts: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Name", "Type", "Client", "GSTIN", "PAN", "TAN",
                     "Email", "Phone/WhatsApp", "Udyam Category", "Notes"])
    for c in contacts:
        writer.writerow([c.get("name"), c.get("type"), c.get("client") or "",
                         c.get("gstin") or "", c.get("pan") or "",
                         c.get("tan") or "", c.get("email") or "",
                         c.get("phone") or "", c.get("udyam_category") or "",
                         c.get("notes") or ""])
    return buf.getvalue()


# --------------------------------------------------------------------------
# Derived Stuck-Money dataset from imported collections
# --------------------------------------------------------------------------

def build_dataset(state: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    data = state["data"]
    notes: List[str] = []
    dataset: Dict[str, Any] = {"gst_itc": [], "tds": [],
                               "receivables": [], "payables": [],
                               "exports": list(data.get("exports") or [])}

    # GST ITC: purchases matched against imported GSTR-2B per client.
    two_b_by_client: Dict[str, List[Dict[str, Any]]] = {}
    for row in data.get("gstr2b") or []:
        two_b_by_client.setdefault(norm_name(row.get("client")), []).append(row)
    for purchase in data.get("purchases") or []:
        client_key = norm_name(purchase.get("client"))
        candidates = two_b_by_client.get(client_key)
        if candidates is None:
            notes.append(
                f"{purchase.get('client')}: purchase "
                f"{purchase.get('invoice_no')} awaiting GSTR-2B import; "
                "ITC status unverified, not queued")
            continue
        match = None
        for cand in candidates:
            same_party = (
                (purchase.get("supplier_gstin")
                 and cand.get("supplier_gstin") == purchase["supplier_gstin"])
                or norm_name(cand.get("supplier"))
                == norm_name(purchase.get("supplier")))
            if same_party and norm_ref(cand.get("invoice_no")) == \
                    norm_ref(purchase.get("invoice_no")):
                match = cand
                break
        base = {
            "client": purchase.get("client"),
            "supplier": purchase.get("supplier"),
            "supplier_gstin": purchase.get("supplier_gstin"),
            "counterparty_gstin": purchase.get("supplier_gstin"),
            "invoice_no": purchase.get("invoice_no"),
            "invoice_date": purchase.get("invoice_date"),
            "itc_amount": purchase.get("itc_amount"),
            "taxable_amount": purchase.get("taxable_amount"),
            "provenance": purchase.get("provenance"),
        }
        if match is None:
            base.update({"in_gstr_2b": False, "supplier_filed": False})
            dataset["gst_itc"].append(base)
        elif str(match.get("itc_available") or "Y").upper() == "N":
            base.update({
                "in_gstr_2b": True, "supplier_filed": False,
                "itc_blocked_reason": (
                    "Invoice is in GSTR-2B but ITC is marked not "
                    "available"
                    + (f" (reason code {match['itc_reason']})"
                       if match.get("itc_reason") else "")
                    + f", blocking ITC of ₹{purchase.get('itc_amount'):,.0f}.")
                if purchase.get("itc_amount") else
                "Invoice is in GSTR-2B but ITC is marked not available.",
            })
            dataset["gst_itc"].append(base)
        # itcavl Y/T matched -> healthy, excluded by builder if passed;
        # simply omit here.

    # TDS: books grouped vs credits grouped by deductor + quarter.
    # 26AS takes precedence; AIS fills gaps (never double-counted).
    def group_key(row):
        return (norm_name(row.get("client")),
                _clean_id(row.get("deductor_tan"))
                or norm_name(row.get("deductor")),
                str(row.get("quarter") or "").upper())

    books: Dict[Tuple, Dict[str, Any]] = {}
    for row in data.get("tds_books") or []:
        key = group_key(row)
        entry = books.setdefault(key, {**row, "tds_books": 0.0})
        entry["tds_books"] = round(entry["tds_books"]
                                   + (row.get("tds_books") or 0.0), 2)
    credits: Dict[Tuple, Dict[str, float]] = {}
    for row in data.get("tds_credits") or []:
        key = group_key(row)
        entry = credits.setdefault(key, {"26AS": 0.0, "AIS": 0.0})
        source = str(row.get("credit_source") or "26AS").upper()
        entry[source if source in entry else "26AS"] = round(
            entry[source if source in entry else "26AS"]
            + (row.get("tds_credit") or 0.0), 2)
    for key, book in books.items():
        credit = credits.get(key) or {}
        form26as = credit.get("26AS")
        ais = credit.get("AIS")
        effective = form26as if form26as else (ais or 0.0)
        dataset["tds"].append({
            "client": book.get("client"), "deductor": book.get("deductor"),
            "deductor_tan": book.get("deductor_tan"),
            "counterparty_tan": book.get("deductor_tan"),
            "quarter": book.get("quarter"),
            "reference": " ".join(filter(None, [
                str(book.get("section") or ""), str(book.get("quarter") or "")
            ])).strip() or "TDS",
            "tds_books": book["tds_books"], "tds_26as": effective,
            "tds_ais": ais, "provenance": book.get("provenance"),
        })
    for key, credit in credits.items():
        if key not in books and (credit.get("26AS") or credit.get("AIS")):
            notes.append(
                "TDS credit imported without matching books entry "
                f"({key[1]} {key[2]}); import TDS books to check mismatch")

    dataset["receivables"] = [r for r in (data.get("receivables") or [])
                              if not r.get("not_due")]
    dataset["payables"] = list(data.get("payables") or [])
    return dataset, notes


def phase2_queue(as_of: Optional[date] = None,
                 state_path: Path = DEFAULT_STATE_PATH,
                 stuck_state_path: Optional[Path] = None) -> Dict[str, Any]:
    state = load_state(state_path)
    dataset, notes = build_dataset(state)
    # Enrich payables/receivables with contact Udyam category where the
    # import did not carry it (e.g. Tally XML has no category).
    for coll, party_field, cat_field in (
            ("payables", "vendor", "vendor_udyam_category"),
            ("receivables", "customer", "seller_udyam_category")):
        for row in dataset[coll]:
            if coll == "payables" and not row.get(cat_field):
                contact, _ = match_contact(
                    state["contacts"], row.get(party_field) or "",
                    gstin=row.get("vendor_gstin"))
                if contact and contact.get("udyam_category"):
                    row[cat_field] = contact["udyam_category"]
    from stuck_money import DEFAULT_STATE_PATH as STUCK_DEFAULT
    from stuck_money import load_state as load_stuck_state
    result = evaluate_stuck_money(
        dataset, as_of=as_of,
        state=load_stuck_state(stuck_state_path or STUCK_DEFAULT))
    result["data_issues"] = notes + result["data_issues"]
    result["summary"]["data_issues"] = len(result["data_issues"])

    unmatched: Dict[str, Dict[str, Any]] = {}
    for item in result["items"] + result["closed_items"]:
        contact, candidate = match_contact(
            state["contacts"], item["counterparty"],
            gstin=item.get("counterparty_gstin"),
            tan=item.get("counterparty_tan"))
        if contact:
            item["contact"] = {k: contact.get(k) for k in
                               ("id", "name", "email", "phone", "type",
                                "gstin", "tan")}
            item["contact_match"] = "matched"
        else:
            item["contact"] = None
            item["contact_match"] = "unmatched"
            key = norm_name(item["counterparty"])
            entry = unmatched.setdefault(key, {
                "counterparty": item["counterparty"],
                "client": item["client"], "items": 0,
                "amount_at_stake": 0.0,
                "gstin": item.get("counterparty_gstin"),
                "tan": item.get("counterparty_tan"),
                "fuzzy_candidate": (
                    {"id": candidate["contact"].get("id"),
                     "name": candidate["contact"].get("name"),
                     "similarity": candidate["similarity"]}
                    if candidate else None),
            })
            entry["items"] += 1
            entry["amount_at_stake"] = round(
                entry["amount_at_stake"] + item["amount_at_stake"], 2)
        item["timeline"] = [e for e in state["timeline"]
                            if e.get("item_id") == item["id"]]
    result["unmatched_counterparties"] = sorted(
        unmatched.values(), key=lambda e: -e["amount_at_stake"])
    result["contacts_count"] = len(state["contacts"])
    result["imports"] = state["imports"][-20:]
    result["followups"] = followup_list(
        as_of=as_of, state=state, queue_items=result["items"])
    return result


# --------------------------------------------------------------------------
# Reply tracking / timeline
# --------------------------------------------------------------------------

_EVENT_STATUS = {
    "chase_approved": "chasing", "chase_sent": "chasing",
    "reply_received": "replied", "promise": "promised",
    "escalated": "escalated", "recovered": "recovered",
    "written_off": "written_off",
}
_TERMINAL = ("recovered", "written_off", "resolved")


def add_timeline_event(event: Dict[str, Any],
                       state_path: Path = DEFAULT_STATE_PATH,
                       stuck_state_path: Optional[Path] = None
                       ) -> Dict[str, Any]:
    etype = str(event.get("event_type") or "").strip().lower()
    if etype not in EVENT_TYPES:
        raise ValueError(f"Invalid event_type '{etype}'. "
                         f"Allowed: {', '.join(EVENT_TYPES)}")
    item_id = str(event.get("item_id") or "").strip()
    if not item_id:
        raise ValueError("item_id is required")
    promise_date = parse_date(event.get("promise_date"))
    next_follow = parse_date(event.get("next_follow_up"))
    amount_promised = parse_amount(event.get("amount_promised"))
    amount_recovered = parse_amount(event.get("amount_recovered"))
    for label, amt in (("amount_promised", amount_promised),
                       ("amount_recovered", amount_recovered)):
        if amt is not None and amt < 0:
            raise ValueError(f"{label} cannot be negative")
    if etype == "promise" and not promise_date:
        raise ValueError("A promise event needs a promise_date")
    if etype in ("partial_recovery", "recovered") and \
            not (amount_recovered and amount_recovered > 0):
        raise ValueError(f"A {etype} event needs amount_recovered > 0")
    if etype == "recovered" and not str(
            event.get("evidence_note") or "").strip():
        raise ValueError("Marking recovered needs an evidence_note "
                         "(bank credit / 2B reflection / 26AS update)")

    state = load_state(state_path)
    prior = [e for e in state["timeline"] if e.get("item_id") == item_id]
    current_status = str(event.get("current_status") or "").strip().lower()
    if not current_status and prior:
        current_status = prior[-1].get("status_after") or ""
    if current_status in _TERMINAL and etype not in ("note", "follow_up") \
            and not event.get("reopen"):
        raise ValueError(
            f"Item is {current_status} (terminal). Pass reopen=true "
            "with a note to restart follow-up.")
    cumulative_recovered = round(sum(
        e.get("amount_recovered") or 0.0 for e in prior
        if e.get("event_type") in ("partial_recovery", "recovered"))
        + (amount_recovered or 0.0), 2)
    status_after = _EVENT_STATUS.get(etype, current_status or "new")
    if etype == "partial_recovery":
        status_after = "promised" if promise_date else "chasing"
    if event.get("reopen"):
        status_after = "chasing"
    record = {
        "id": "ev_" + secrets.token_hex(6), "item_id": item_id,
        "event_type": etype,
        "client": str(event.get("client") or "").strip() or None,
        "counterparty": str(event.get("counterparty") or "").strip() or None,
        "contact_id": str(event.get("contact_id") or "").strip() or None,
        "event_date": _iso(parse_date(event.get("event_date"))
                           or date.today()),
        "promise_date": _iso(promise_date),
        "amount_promised": amount_promised,
        "amount_recovered": amount_recovered,
        "cumulative_recovered": cumulative_recovered,
        "evidence_note": str(event.get("evidence_note") or "").strip()
        or None,
        "next_follow_up": _iso(next_follow),
        "note": str(event.get("note") or "").strip() or None,
        "status_after": status_after, "created_at": int(time.time()),
    }
    state["timeline"].append(record)
    save_state(state, state_path)
    from stuck_money import DEFAULT_STATE_PATH as STUCK_DEFAULT
    update_item_status(
        item_id, status_after,
        recovered_amount=cumulative_recovered if cumulative_recovered
        else None,
        note=f"{etype}: {record['note'] or record['evidence_note'] or ''}",
        state_path=stuck_state_path or STUCK_DEFAULT)
    return record


def list_timeline(item_id: Optional[str] = None,
                  state_path: Path = DEFAULT_STATE_PATH) -> List[Dict[str, Any]]:
    state = load_state(state_path)
    events = state["timeline"]
    if item_id:
        events = [e for e in events if e.get("item_id") == item_id]
    return events


def followup_list(as_of: Optional[date] = None,
                  window_days: int = 7,
                  state: Optional[Dict[str, Any]] = None,
                  state_path: Path = DEFAULT_STATE_PATH,
                  queue_items: Optional[List[Dict[str, Any]]] = None
                  ) -> List[Dict[str, Any]]:
    as_of = as_of or date.today()
    state = state if state is not None else load_state(state_path)
    by_item: Dict[str, List[Dict[str, Any]]] = {}
    for event in state["timeline"]:
        by_item.setdefault(event["item_id"], []).append(event)
    item_meta = {i["id"]: i for i in (queue_items or [])}
    out = []
    for item_id, events in by_item.items():
        latest = events[-1]
        if latest.get("status_after") in _TERMINAL:
            continue
        reasons = []
        next_follow = parse_date(latest.get("next_follow_up"))
        if next_follow and next_follow <= as_of + timedelta(days=window_days):
            reasons.append(
                "follow-up due " + ("overdue" if next_follow < as_of
                                     else next_follow.isoformat()))
        promise = parse_date(latest.get("promise_date"))
        if promise and promise < as_of and \
                latest.get("event_type") in ("promise", "partial_recovery"):
            reasons.append(f"promise date {promise.isoformat()} passed")
        last_chase = max((parse_date(e.get("event_date")) for e in events
                          if e.get("event_type") == "chase_sent"),
                         default=None)
        last_reply = max((parse_date(e.get("event_date")) for e in events
                          if e.get("event_type") in
                          ("reply_received", "promise")), default=None)
        if last_chase and (last_reply is None or last_reply < last_chase) \
                and (as_of - last_chase).days >= 7:
            reasons.append(f"no reply {(as_of - last_chase).days} days "
                           "after chase sent")
        if not reasons:
            continue
        meta = item_meta.get(item_id) or {}
        out.append({
            "item_id": item_id,
            "client": meta.get("client") or latest.get("client"),
            "counterparty": meta.get("counterparty")
            or latest.get("counterparty"),
            "source_label": meta.get("source_label"),
            "amount_at_stake": meta.get("amount_at_stake"),
            "status": latest.get("status_after"),
            "reasons": reasons,
            "next_follow_up": latest.get("next_follow_up"),
            "promise_date": latest.get("promise_date"),
            "amount_promised": latest.get("amount_promised"),
            "cumulative_recovered": latest.get("cumulative_recovered", 0.0),
            "last_event": latest.get("event_type"),
            "last_event_date": latest.get("event_date"),
        })
    return sorted(out, key=lambda r: -(r["amount_at_stake"] or 0))


def timeline_to_csv(events: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Event date", "Item", "Client", "Counterparty",
                     "Event", "Status after", "Promise date",
                     "Amount promised", "Amount recovered",
                     "Cumulative recovered", "Next follow-up",
                     "Evidence note", "Note"])
    for e in events:
        writer.writerow([e.get("event_date"), e.get("item_id"),
                         e.get("client") or "", e.get("counterparty") or "",
                         e.get("event_type"), e.get("status_after"),
                         e.get("promise_date") or "",
                         e.get("amount_promised") or "",
                         e.get("amount_recovered") or "",
                         e.get("cumulative_recovered") or 0,
                         e.get("next_follow_up") or "",
                         e.get("evidence_note") or "", e.get("note") or ""])
    return buf.getvalue()


def followups_to_csv(rows: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Client", "Counterparty", "Source", "At stake",
                     "Status", "Reasons", "Next follow-up", "Promise date",
                     "Amount promised", "Recovered so far"])
    for r in rows:
        writer.writerow([r.get("client") or "", r.get("counterparty") or "",
                         r.get("source_label") or "",
                         r.get("amount_at_stake") or "", r.get("status"),
                         "; ".join(r.get("reasons") or []),
                         r.get("next_follow_up") or "",
                         r.get("promise_date") or "",
                         r.get("amount_promised") or "",
                         r.get("cumulative_recovered") or 0])
    return buf.getvalue()


# --------------------------------------------------------------------------
# Synthetic demo loader (same parsers, labelled synthetic fixtures)
# --------------------------------------------------------------------------

DEMO_FILES = [
    ("contacts", "contacts.csv", "Sharma Traders (Demo)", "auto"),
    ("purchase_register", "purchase_register_sharma.csv",
     "Sharma Traders (Demo)", "auto"),
    ("gstr2b", "gstr2b_sharma.json", "Sharma Traders (Demo)", "auto"),
    ("tds_books", "tds_books_sharma.csv", "Sharma Traders (Demo)", "auto"),
    ("form26as", "form26as_sharma.txt", "Sharma Traders (Demo)", "auto"),
    ("ais", "ais_sharma.json", "Sharma Traders (Demo)", "auto"),
    ("receivables_ageing", "receivables_ageing_sharma.csv",
     "Sharma Traders (Demo)", "receivables"),
    ("tally_outstanding", "tally_outstanding_payables.xml",
     "Sharma Traders (Demo)", "auto"),
    ("receivables_ageing", "ageing_matrix_patel.csv",
     "Patel Exports (Demo)", "receivables"),
]


def load_phase2_demo(state_path: Path = DEFAULT_STATE_PATH,
                     stuck_state_path: Optional[Path] = None,
                     as_of: Optional[date] = None) -> Dict[str, Any]:
    fixture_dir = WORKSPACE_ROOT / "sample_data" / "phase2"
    imports = []
    for kind, filename, client, direction in DEMO_FILES:
        raw = (fixture_dir / filename).read_bytes()
        parsed = parse_import(kind, filename, raw, client, direction)
        imports.append(commit_import(parsed, state_path=state_path))
    queue = phase2_queue(as_of=as_of or date(2026, 12, 21),
                         state_path=state_path,
                         stuck_state_path=stuck_state_path)
    return {"demo": True, "synthetic": True,
            "label": "Synthetic Phase 2 demo data (invented names/"
                     "GSTINs/amounts), as of 21 Dec 2026",
            "demo_imports": imports, **queue}
