#!/usr/bin/env python3
"""
GST Compliance, Rule 46 / Anomaly Audit & GSTR-2B Reconciliation Engine
Addresses key gaps in cloud-only accounting tools:
- Offline GSTIN Mod-36 checksum & state code verification
- Duplicate bill, Sec 40A(3) cash limit, and Sec 17(5) blocked ITC detection
- Multi-tier GSTR-2B vs Purchase Register matching (handles FY/prefix invoice formatting & period lags)
- Auto-calculated GSTR-3B Table 4 ITC summary
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

GST_STATE_CODES: Dict[str, str] = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab",
    "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
    "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh",
    "13": "Nagaland", "14": "Manipur", "15": "Mizoram",
    "16": "Tripura", "17": "Meghalaya", "18": "Assam",
    "19": "West Bengal", "20": "Jharkhand", "21": "Odisha",
    "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "25": "Daman & Diu", "26": "Dadra & Nagar Haveli", "27": "Maharashtra",
    "28": "Andhra Pradesh (Old)", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
    "34": "Puducherry", "35": "Andaman & Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
    "99": "Centre Jurisdiction",
}

_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_GSTIN_FIND_RE = re.compile(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
_IRN_FIND_RE = re.compile(r"\b([a-fA-F0-9]{64})\b")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

_BLOCKED_ITC_KEYWORDS = (
    "restaurant", "catering", "swiggy", "zomato", "food", "beverage",
    "club", "gym", "fitness", "health insurance", "life insurance",
    "motor car", "car repair", "cab", "uber", "ola", "personal",
    "gift", "hotel stay", "banquet",
)


def validate_gstin(gstin: str) -> Dict[str, Any]:
    """Validates a 15-character Indian GSTIN including Mod-36 checksum."""
    clean = (gstin or "").strip().upper()
    if not clean:
        return {"valid": False, "gstin": "", "error": "Empty GSTIN"}
    if not _GSTIN_RE.match(clean):
        return {"valid": False, "gstin": clean, "error": "Invalid GSTIN format (expected 15-char PAN-based code)"}

    state_code = clean[:2]
    state_name = GST_STATE_CODES.get(state_code, "Unknown State")

    # Mod-36 checksum on first 14 chars (weights alternate 1, 2, 1, 2...)
    factor = 1
    total = 0
    for ch in clean[:14]:
        code_point = _CHARS.index(ch)
        addend = factor * code_point
        factor = 1 if factor == 2 else 2
        addend = (addend // 36) + (addend % 36)
        total += addend
    remainder = total % 36
    check_code_point = (36 - remainder) % 36
    expected_check = _CHARS[check_code_point]

    if clean[14] != expected_check:
        return {
            "valid": False,
            "gstin": clean,
            "state_code": state_code,
            "state_name": state_name,
            "error": f"Checksum mismatch (expected '{expected_check}', got '{clean[14]}')",
        }

    return {
        "valid": True,
        "gstin": clean,
        "state_code": state_code,
        "state_name": state_name,
        "pan": clean[2:12],
    }


def normalize_invoice_no(inv: Any) -> str:
    """
    Normalizes invoice numbers to eliminate FY/prefix/zero-padding mismatches.
    Example: 'INV/2026-27/0045' -> '45', '26-27-045' -> '45', 'TAX-0012B' -> '12B'.
    """
    s = str(inv or "").strip().upper()
    if not s:
        return ""
    # Remove common FY patterns like 2025-26, 2026-27, 25-26, 26-27
    s = re.sub(r"\b20\d{2}[-/]\d{2,4}\b", "", s)
    s = re.sub(r"\b\d{2}[-/]\d{2}\b", "", s)
    # Remove common prefixes
    s = re.sub(r"^(TAX|INV|BILL|INVOICE|GST|TI|SI|PI)[-_/\s]*", "", s)
    # Strip separators
    s = re.sub(r"[^A-Z0-9]", "", s)
    # Strip leading zeros if remaining has digits
    s = s.lstrip("0") or s
    return s


def _safe_float(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[₹,\s]", "", str(val))
    try:
        return float(s)
    except ValueError:
        return 0.0


def _parse_date_obj(val: Any) -> Optional[datetime]:
    s = str(val or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:11].strip(), fmt)
        except ValueError:
            continue
    return None


def audit_vouchers_compliance(
    vouchers: List[Dict[str, Any]],
    prior_signatures: Optional[set] = None,
) -> Dict[str, Any]:
    """
    Audits staged vouchers for GST Rule 46, duplicate bills, Sec 40A(3) cash limits,
    Sec 17(5) blocked ITC indicators, and CGST/SGST vs IGST tax split consistency.
    Returns enriched audit report + per-voucher flags.
    """
    seen_batch: Dict[Tuple[str, str, float], int] = {}
    prior_sigs = prior_signatures or set()
    voucher_flags: List[List[Dict[str, str]]] = []

    duplicate_count = 0
    warning_count = 0
    error_count = 0
    blocked_itc_count = 0
    cash_limit_count = 0

    for idx, v in enumerate(vouchers):
        flags: List[Dict[str, str]] = []
        v_type = str(v.get("voucher_type", "")).strip()
        v_date = str(v.get("date", "")).strip()
        narration = str(v.get("narration", "")).strip()
        ref = str(v.get("reference") or v.get("invoice_no") or "").strip()
        entries = v.get("entries", []) or []

        # Identify party and total amount
        party_name = ""
        total_dr = 0.0
        total_cr = 0.0
        cgst_amt = 0.0
        sgst_amt = 0.0
        igst_amt = 0.0
        has_cash = False

        for e in entries:
            lname = str(e.get("ledger") or e.get("ledger_name") or "").strip()
            amt = _safe_float(e.get("amount", 0.0))
            if amt < 0:
                total_dr += abs(amt)
            else:
                total_cr += amt
            llow = lname.lower()
            if "cgst" in llow:
                cgst_amt += abs(amt)
            elif "sgst" in llow:
                sgst_amt += abs(amt)
            elif "igst" in llow:
                igst_amt += abs(amt)
            elif "cash" in llow:
                has_cash = True
            elif not party_name and "bank" not in llow and "purchase" not in llow and "sales" not in llow:
                party_name = lname

        voucher_amt = round(max(total_dr, total_cr), 2)

        # 1. Balance check
        if abs(total_dr - total_cr) > 0.05:
            flags.append({
                "severity": "error",
                "code": "UNBALANCED",
                "message": f"Dr ({total_dr:.2f}) != Cr ({total_cr:.2f})",
            })
            error_count += 1

        # 2. Duplicate detection within batch & against prior history
        norm_party = re.sub(r"[^a-z0-9]", "", party_name.lower())
        sig = (v_date, norm_party, voucher_amt)
        if voucher_amt > 0 and norm_party:
            if sig in seen_batch:
                flags.append({
                    "severity": "warning",
                    "code": "DUPLICATE_IN_BATCH",
                    "message": f"Possible duplicate of Voucher #{seen_batch[sig] + 1} (same date, party & ₹{voucher_amt:,.2f})",
                })
                duplicate_count += 1
                warning_count += 1
            elif sig in prior_sigs:
                flags.append({
                    "severity": "warning",
                    "code": "DUPLICATE_HISTORICAL",
                    "message": f"Matches a previously ingested voucher ({v_date}, ₹{voucher_amt:,.2f})",
                })
                duplicate_count += 1
                warning_count += 1
            else:
                seen_batch[sig] = idx

        # 3. Sec 40A(3) Cash > ₹10,000 warning
        if has_cash and v_type in ("Payment", "Purchase") and voucher_amt > 10000:
            flags.append({
                "severity": "warning",
                "code": "SEC_40A3_CASH",
                "message": f"Cash {v_type} > ₹10,000 (₹{voucher_amt:,.2f}) may be disallowed under Sec 40A(3)",
            })
            cash_limit_count += 1
            warning_count += 1

        # 4. Sec 17(5) Blocked ITC indicator
        combined_text = f"{party_name} {narration}".lower()
        if v_type in ("Purchase", "Payment") and any(kw in combined_text for kw in _BLOCKED_ITC_KEYWORDS):
            flags.append({
                "severity": "warning",
                "code": "SEC_17_5_ITC",
                "message": "Potential Sec 17(5) blocked ITC category (food/cab/club/personal/motor); verify before claiming GST credit",
            })
            blocked_itc_count += 1
            warning_count += 1

        # 5. GSTIN validation if present in narration or voucher metadata
        gstin_candidates = _GSTIN_FIND_RE.findall(f"{v.get('gstin', '')} {narration}".upper())
        for g in gstin_candidates:
            res = validate_gstin(g)
            if not res["valid"]:
                flags.append({
                    "severity": "error",
                    "code": "INVALID_GSTIN",
                    "message": f"GSTIN {g}: {res['error']}",
                })
                error_count += 1

        # 6. CGST/SGST vs IGST tax split check
        if cgst_amt > 0 or sgst_amt > 0:
            if abs(cgst_amt - sgst_amt) > 1.0:
                flags.append({
                    "severity": "warning",
                    "code": "TAX_SPLIT_MISMATCH",
                    "message": f"CGST (₹{cgst_amt:.2f}) != SGST (₹{sgst_amt:.2f})",
                })
                warning_count += 1
            if igst_amt > 0:
                flags.append({
                    "severity": "error",
                    "code": "MIXED_IGST_CGST",
                    "message": "Both IGST and CGST/SGST present on same voucher",
                })
                error_count += 1

        # 7. Rule 46 / Reference check for Purchase/Sales
        if v_type in ("Purchase", "Sales") and not ref and not re.search(r"(inv|bill|ref|#)\s*[:\-]?\s*\w+", narration, re.I):
            flags.append({
                "severity": "info",
                "code": "MISSING_INV_REF",
                "message": "No invoice/bill number detected for GST Rule 46 & GSTR-2B matching",
            })

        voucher_flags.append(flags)

    total_v = max(len(vouchers), 1)
    penalty = (error_count * 12 + warning_count * 4) / total_v
    score = max(0, min(100, round(100 - penalty)))

    return {
        "total_vouchers": len(vouchers),
        "compliance_score": score,
        "error_count": error_count,
        "warning_count": warning_count,
        "duplicate_count": duplicate_count,
        "blocked_itc_count": blocked_itc_count,
        "cash_limit_count": cash_limit_count,
        "voucher_flags": voucher_flags,
    }


def parse_gstr2b_file(file_path: Path, password: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Parses an official GST Portal GSTR-2B JSON file or Excel/CSV export
    into a normalized list of supplier invoice records.
    """
    ext = file_path.suffix.lower()
    items: List[Dict[str, Any]] = []

    if ext == ".json":
        with open(file_path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        # Standard GST Portal GSTR-2B JSON structure: data.docdata.b2b
        docdata = (
            raw.get("data", {}).get("docdata")
            or raw.get("docdata")
            or raw
        )
        b2b_list = docdata.get("b2b", []) if isinstance(docdata, dict) else []
        if isinstance(raw, list):
            # Flat JSON list of invoices
            for row in raw:
                items.append(_normalize_reg_row(row, source="GSTR-2B"))
            return items

        for supplier in b2b_list:
            ctin = str(supplier.get("ctin", "")).strip().upper()
            trdnm = str(supplier.get("trdnm", "")).strip()
            for inv in supplier.get("inv", []) or []:
                igst = _safe_float(inv.get("igst", 0))
                cgst = _safe_float(inv.get("cgst", 0))
                sgst = _safe_float(inv.get("sgst", 0))
                cess = _safe_float(inv.get("cess", 0))
                txval = _safe_float(inv.get("txval", 0))
                val = _safe_float(inv.get("val", 0)) or round(txval + igst + cgst + sgst + cess, 2)
                inv_no = str(inv.get("inum", "")).strip()
                items.append({
                    "gstin": ctin,
                    "party_name": trdnm or ctin,
                    "invoice_no": inv_no,
                    "norm_invoice_no": normalize_invoice_no(inv_no),
                    "invoice_date": str(inv.get("dt", "")).strip(),
                    "taxable_value": round(txval, 2),
                    "igst": round(igst, 2),
                    "cgst": round(cgst, 2),
                    "sgst": round(sgst, 2),
                    "cess": round(cess, 2),
                    "total_tax": round(igst + cgst + sgst + cess, 2),
                    "total_value": round(val, 2),
                    "itc_avl": str(inv.get("itcavl", "Y")).strip().upper(),
                    "rcm": str(inv.get("rev", "N")).strip().upper(),
                    "reason": str(inv.get("rsn", "")).strip(),
                })
        return items

    # Excel / CSV fallback
    df = _read_tabular_df(file_path, password=password)
    for _, row in df.iterrows():
        norm = _normalize_reg_row(row.to_dict(), source="GSTR-2B")
        if norm["invoice_no"] or norm["total_value"] > 0:
            items.append(norm)
    return items


def parse_purchase_register_file(file_path: Path, password: Optional[str] = None) -> List[Dict[str, Any]]:
    """Parses a Tally / Excel / CSV / JSON purchase register into normalized records."""
    ext = file_path.suffix.lower()
    if ext == ".json":
        with open(file_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        rows = raw if isinstance(raw, list) else raw.get("vouchers", raw.get("items", []))
        return [_normalize_reg_row(r, source="Books") for r in rows]

    df = _read_tabular_df(file_path, password=password)
    items = []
    for _, row in df.iterrows():
        norm = _normalize_reg_row(row.to_dict(), source="Books")
        if norm["invoice_no"] or norm["total_value"] > 0:
            items.append(norm)
    return items


def vouchers_to_purchase_register(vouchers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Converts staged TallyBridge vouchers (Purchase/Payment) into Purchase Register rows."""
    items: List[Dict[str, Any]] = []
    for idx, v in enumerate(vouchers):
        vtype = str(v.get("voucher_type", "")).strip()
        if vtype not in ("Purchase", "Journal", "Payment"):
            continue
        entries = v.get("entries", []) or []
        party = ""
        igst = cgst = sgst = cess = taxable = total = 0.0
        for e in entries:
            lname = str(e.get("ledger") or e.get("ledger_name") or "").strip()
            amt = _safe_float(e.get("amount", 0.0))
            llow = lname.lower()
            if "igst" in llow:
                igst += abs(amt)
            elif "cgst" in llow:
                cgst += abs(amt)
            elif "sgst" in llow:
                sgst += abs(amt)
            elif "cess" in llow:
                cess += abs(amt)
            elif amt > 0 and not party and "bank" not in llow and "cash" not in llow:
                party = lname
                total = max(total, abs(amt))
            elif amt < 0 and "purchase" in llow:
                taxable += abs(amt)

        if total == 0:
            total = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if _safe_float(e.get("amount", 0)) < 0)
        if taxable == 0:
            taxable = max(0.0, total - (igst + cgst + sgst + cess))

        narration = str(v.get("narration", ""))
        gstin_match = _GSTIN_FIND_RE.search(f"{v.get('gstin', '')} {narration}".upper())
        gstin = gstin_match.group(1) if gstin_match else str(v.get("gstin", "")).strip().upper()
        inv_no = str(v.get("reference") or v.get("invoice_no") or "").strip()
        if not inv_no:
            m = re.search(r"(?:inv|bill|ref|#)\s*[:\-]?\s*([A-Za-z0-9/\-_]+)", narration, re.I)
            inv_no = m.group(1) if m else f"VCH-{idx + 1}"

        items.append({
            "gstin": gstin,
            "party_name": party or "Unknown Supplier",
            "invoice_no": inv_no,
            "norm_invoice_no": normalize_invoice_no(inv_no),
            "invoice_date": str(v.get("date", "")).strip(),
            "taxable_value": round(taxable, 2),
            "igst": round(igst, 2),
            "cgst": round(cgst, 2),
            "sgst": round(sgst, 2),
            "cess": round(cess, 2),
            "total_tax": round(igst + cgst + sgst + cess, 2),
            "total_value": round(total, 2),
            "itc_avl": "Y",
            "rcm": "N",
            "narration": narration,
        })
    return items


def _read_tabular_df(file_path: Path, password: Optional[str] = None) -> pd.DataFrame:
    ext = file_path.suffix.lower()
    if ext == ".csv":
        return pd.read_csv(file_path).fillna("")
    if ext == ".tsv":
        return pd.read_csv(file_path, sep="\t").fillna("")
    from ai_parser import UniversalAIParser
    df_raw = UniversalAIParser._read_excel_decrypted(file_path, password=password)
    if df_raw.empty:
        return df_raw
    df = df_raw.iloc[1:].copy()
    df.columns = [str(c).strip() for c in df_raw.iloc[0].values]
    return df.fillna("")


def _pick_col(row_lower: Dict[str, Any], candidates: Tuple[str, ...]) -> Any:
    for c in candidates:
        if c in row_lower and str(row_lower[c]).strip() != "":
            return row_lower[c]
    for k, v in row_lower.items():
        if any(c in k for c in candidates) and str(v).strip() != "":
            return v
    return ""


def _normalize_reg_row(row: Dict[str, Any], source: str) -> Dict[str, Any]:
    rl = {str(k).strip().lower(): v for k, v in row.items()}
    gstin = str(_pick_col(rl, ("gstin", "ctin", "supplier gstin", "gstin/uin", "party gstin"))).strip().upper()
    party = str(_pick_col(rl, ("party_name", "party", "supplier", "trade name", "trdnm", "vendor", "particulars"))).strip()
    inv_no = str(_pick_col(rl, ("invoice_no", "inum", "invoice number", "inv no", "bill no", "vch no", "voucher no", "reference"))).strip()
    inv_date = str(_pick_col(rl, ("invoice_date", "dt", "date", "inv date", "bill date"))).strip()

    taxable = _safe_float(_pick_col(rl, ("taxable_value", "txval", "taxable", "assessable value")))
    igst = _safe_float(_pick_col(rl, ("igst", "integrated tax")))
    cgst = _safe_float(_pick_col(rl, ("cgst", "central tax")))
    sgst = _safe_float(_pick_col(rl, ("sgst", "state tax", "utgst")))
    cess = _safe_float(_pick_col(rl, ("cess",)))
    total_tax = round(igst + cgst + sgst + cess, 2)
    total_val = _safe_float(_pick_col(rl, ("total_value", "val", "invoice value", "total", "amount", "gross total")))
    if total_val == 0 and (taxable > 0 or total_tax > 0):
        total_val = round(taxable + total_tax, 2)
    if taxable == 0 and total_val > total_tax:
        taxable = round(total_val - total_tax, 2)

    return {
        "gstin": gstin,
        "party_name": party or gstin or "Unknown",
        "invoice_no": inv_no,
        "norm_invoice_no": normalize_invoice_no(inv_no),
        "invoice_date": inv_date,
        "taxable_value": round(taxable, 2),
        "igst": round(igst, 2),
        "cgst": round(cgst, 2),
        "sgst": round(sgst, 2),
        "cess": round(cess, 2),
        "total_tax": total_tax,
        "total_value": round(total_val, 2),
        "itc_avl": str(_pick_col(rl, ("itc_avl", "itcavl", "itc available")) or "Y").strip().upper(),
        "rcm": str(_pick_col(rl, ("rcm", "rev", "reverse charge")) or "N").strip().upper(),
        "source": source,
    }


def reconcile_gstr2b(
    gstr2b_items: List[Dict[str, Any]],
    purchase_items: List[Dict[str, Any]],
    amount_tolerance: float = 2.0,
) -> Dict[str, Any]:
    """
    Multi-tier GSTR-2B vs Purchase Register reconciliation.
    Handles normalized invoice numbers, FY prefix stripping, and ±45-day vendor filing lags.
    """
    matched_2b = set()
    matched_books = set()
    results: List[Dict[str, Any]] = []

    # Index books by (gstin, norm_inv)
    # Pass 1: Exact GSTIN + Normalized Invoice No
    for i, b2 in enumerate(gstr2b_items):
        for j, bk in enumerate(purchase_items):
            if j in matched_books:
                continue
            same_gstin = bool(b2["gstin"] and bk["gstin"] and b2["gstin"] == bk["gstin"])
            same_inv = bool(b2["norm_invoice_no"] and bk["norm_invoice_no"] and b2["norm_invoice_no"] == bk["norm_invoice_no"])
            if same_gstin and same_inv:
                matched_2b.add(i)
                matched_books.add(j)
                diff = round(bk["total_value"] - b2["total_value"], 2)
                tax_diff = round(bk["total_tax"] - b2["total_tax"], 2)
                if abs(diff) <= amount_tolerance and abs(tax_diff) <= amount_tolerance:
                    status = "MATCHED"
                    note = "Exact GSTIN & normalized invoice match"
                else:
                    status = "AMOUNT_MISMATCH"
                    note = f"Value diff: ₹{diff:+,.2f} | Tax diff: ₹{tax_diff:+,.2f}"
                results.append(_build_recon_row(status, b2, bk, note))
                break

    # Pass 2: Period-lag / Fuzzy invoice format match (same GSTIN + amount within ₹5 + date within ±45 days)
    for i, b2 in enumerate(gstr2b_items):
        if i in matched_2b:
            continue
        d2 = _parse_date_obj(b2["invoice_date"])
        for j, bk in enumerate(purchase_items):
            if j in matched_books:
                continue
            same_gstin = bool(b2["gstin"] and bk["gstin"] and b2["gstin"] == bk["gstin"])
            if not same_gstin:
                continue
            if abs(bk["total_value"] - b2["total_value"]) <= 5.0:
                dk = _parse_date_obj(bk["invoice_date"])
                day_gap = abs((d2 - dk).days) if (d2 and dk) else 0
                if day_gap <= 45:
                    matched_2b.add(i)
                    matched_books.add(j)
                    results.append(_build_recon_row(
                        "FUZZY_MATCH",
                        b2,
                        bk,
                        f"Matched by GSTIN + Amount (Inv format '{b2['invoice_no']}' vs '{bk['invoice_no']}', {day_gap}d gap)",
                    ))
                    break

    # Pass 3: Missing in Books (In GSTR-2B only -> Unclaimed ITC)
    for i, b2 in enumerate(gstr2b_items):
        if i not in matched_2b:
            results.append(_build_recon_row(
                "MISSING_IN_BOOKS",
                b2,
                None,
                "Present in GSTR-2B but not booked in Tally (Potential unclaimed ITC)",
            ))

    # Pass 4: Missing in GSTR-2B (In Books only -> ITC at Risk)
    for j, bk in enumerate(purchase_items):
        if j not in matched_books:
            results.append(_build_recon_row(
                "MISSING_IN_2B",
                None,
                bk,
                "Booked in Tally but supplier has not filed in GSTR-2B (ITC at Risk!)",
            ))

    # Compute summary & GSTR-3B Table 4
    counts = {
        "MATCHED": 0,
        "FUZZY_MATCH": 0,
        "AMOUNT_MISMATCH": 0,
        "MISSING_IN_BOOKS": 0,
        "MISSING_IN_2B": 0,
    }
    eligible_itc = 0.0
    rcm_itc = 0.0
    ineligible_itc = 0.0
    itc_at_risk = 0.0
    unclaimed_itc = 0.0

    for r in results:
        st = r["status"]
        counts[st] = counts.get(st, 0) + 1
        party_l = r["party_name"].lower()
        is_blocked = any(kw in party_l for kw in _BLOCKED_ITC_KEYWORDS) or r.get("itc_avl") == "N"

        if st in ("MATCHED", "FUZZY_MATCH", "AMOUNT_MISMATCH"):
            tax_2b = r["gstr2b_tax"]
            if r.get("rcm") == "Y":
                rcm_itc += tax_2b
            elif is_blocked:
                ineligible_itc += tax_2b
            else:
                eligible_itc += tax_2b
        elif st == "MISSING_IN_2B":
            itc_at_risk += r["books_tax"]
        elif st == "MISSING_IN_BOOKS":
            unclaimed_itc += r["gstr2b_tax"]

    return {
        "summary": {
            "total_records": len(results),
            "gstr2b_count": len(gstr2b_items),
            "books_count": len(purchase_items),
            "counts": counts,
            "match_rate_pct": round(
                ((counts["MATCHED"] + counts["FUZZY_MATCH"]) / max(len(gstr2b_items), 1)) * 100, 1
            ),
        },
        "gstr3b_table4": {
            "table_4a_3_inward_rcm": round(rcm_itc, 2),
            "table_4a_5_all_other_itc": round(eligible_itc, 2),
            "table_4d_1_ineligible_17_5": round(ineligible_itc, 2),
            "net_eligible_itc": round(eligible_itc + rcm_itc, 2),
            "itc_at_risk": round(itc_at_risk, 2),
            "unclaimed_itc": round(unclaimed_itc, 2),
        },
        "rows": results,
    }


def _build_recon_row(
    status: str,
    b2: Optional[Dict[str, Any]],
    bk: Optional[Dict[str, Any]],
    note: str,
) -> Dict[str, Any]:
    ref = b2 or bk or {}
    return {
        "status": status,
        "gstin": (b2 or {}).get("gstin") or (bk or {}).get("gstin", ""),
        "party_name": (b2 or {}).get("party_name") or (bk or {}).get("party_name", "Unknown"),
        "invoice_no": (b2 or {}).get("invoice_no") or (bk or {}).get("invoice_no", ""),
        "books_invoice_no": (bk or {}).get("invoice_no", ""),
        "invoice_date": (b2 or {}).get("invoice_date") or (bk or {}).get("invoice_date", ""),
        "gstr2b_value": (b2 or {}).get("total_value", 0.0),
        "gstr2b_tax": (b2 or {}).get("total_tax", 0.0),
        "books_value": (bk or {}).get("total_value", 0.0),
        "books_tax": (bk or {}).get("total_tax", 0.0),
        "diff_value": round(((bk or {}).get("total_value", 0.0)) - ((b2 or {}).get("total_value", 0.0)), 2),
        "itc_avl": (b2 or {}).get("itc_avl", "Y"),
        "rcm": (b2 or {}).get("rcm", "N"),
        "note": note,
    }
