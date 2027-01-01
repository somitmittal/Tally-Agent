#!/usr/bin/env python3
"""
Statutory & Connected Accounting Tools:
- TDS Section Detection (194C, 194J, 194H, 194I, 194Q) & Double-Entry TDS Splitter
- E-Way Bill (>₹50,000) Readiness Check & NIC Portal JSON Generator
- WhatsApp Deep-Link & Indian Accounting Message Templates (Invoices, Payment Reminders, Receipts)
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from posting_checks import balanced, money
from typing import Any, Dict, List, Optional
from urllib.parse import quote

TDS_SECTIONS: Dict[str, Dict[str, Any]] = {
    "194C_IND": {
        "section": "194C",
        "label": "194C — Contractor (Individual/HUF 1%)",
        "rate": 1.0,
        "threshold": 30000.0,
        "keywords": ("contractor", "transport", "freight", "courier", "labour", "maintenance", "security", "cleaning", "catering", "printing"),
        "ledger": "TDS Payable - 194C",
    },
    "194C_CO": {
        "section": "194C",
        "label": "194C — Contractor (Company/Firm 2%)",
        "rate": 2.0,
        "threshold": 30000.0,
        "keywords": ("pvt ltd", "llp", "logistics", "agency", "advertising"),
        "ledger": "TDS Payable - 194C",
    },
    "194J_PROF": {
        "section": "194J",
        "label": "194J — Professional Fees (10%)",
        "rate": 10.0,
        "threshold": 30000.0,
        "keywords": ("consult", "audit", "legal", "advocate", "ca ", "chartered", "architect", "design", "advisory", "professional", "retainership"),
        "ledger": "TDS Payable - 194J",
    },
    "194J_TECH": {
        "section": "194J",
        "label": "194J — Technical / IT Services (2%)",
        "rate": 2.0,
        "threshold": 30000.0,
        "keywords": ("software", "saas", "aws", "cloud", "hosting", "technical", "it service", "developer"),
        "ledger": "TDS Payable - 194J",
    },
    "194I_RENT": {
        "section": "194I",
        "label": "194I — Rent (Land/Building 10%)",
        "rate": 10.0,
        "threshold": 20000.0,
        "keywords": ("rent", "lease", "office space", "warehouse", "coworking"),
        "ledger": "TDS Payable - 194I",
    },
    "194H_COMM": {
        "section": "194H",
        "label": "194H — Commission / Brokerage (5%)",
        "rate": 5.0,
        "threshold": 15000.0,
        "keywords": ("commission", "brokerage", "agent fee", "referral"),
        "ledger": "TDS Payable - 194H",
    },
}


def _safe_float(v: Any) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(re.sub(r"[₹,\s]", "", str(v or 0)))
    except ValueError:
        return 0.0


def detect_tds_candidates(vouchers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Scans Purchase / Payment / Journal vouchers for applicable TDS sections."""
    candidates: List[Dict[str, Any]] = []
    total_tds_potential = 0.0

    for idx, v in enumerate(vouchers):
        vtype = str(v.get("voucher_type", "")).strip()
        if vtype not in ("Purchase", "Payment", "Journal"):
            continue

        entries = v.get("entries", []) or []
        # Skip if TDS is already booked on this voucher
        if any("tds" in str(e.get("ledger") or e.get("ledger_name") or "").lower() for e in entries):
            continue

        narration = str(v.get("narration", ""))
        ledgers_text = " ".join(str(e.get("ledger") or e.get("ledger_name") or "") for e in entries)
        haystack = f"{narration} {ledgers_text}".lower()

        gross_amt = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if _safe_float(e.get("amount", 0)) < 0)
        if gross_amt <= 0:
            continue

        party = ""
        for e in entries:
            ln = str(e.get("ledger") or e.get("ledger_name") or "").strip()
            if ln and not any(t in ln.lower() for t in ("bank", "cash", "cgst", "sgst", "igst", "purchase")):
                party = ln
                break

        matched_code = None
        for code, meta in TDS_SECTIONS.items():
            if gross_amt >= meta["threshold"] and any(kw in haystack for kw in meta["keywords"]):
                matched_code = code
                break

        if matched_code:
            meta = TDS_SECTIONS[matched_code]
            tds_amt = round(gross_amt * (meta["rate"] / 100.0), 2)
            total_tds_potential += tds_amt
            candidates.append({
                "voucher_index": idx,
                "date": v.get("date", ""),
                "party": party or "Vendor",
                "gross_amount": round(gross_amt, 2),
                "section_code": matched_code,
                "section": meta["section"],
                "label": meta["label"],
                "rate_pct": meta["rate"],
                "tds_amount": tds_amt,
                "net_payable": round(gross_amt - tds_amt, 2),
                "tds_ledger": meta["ledger"],
            })

    return {
        "count": len(candidates),
        "total_tds_potential": round(total_tds_potential, 2),
        "candidates": candidates,
    }


def apply_tds_to_voucher(
    voucher: Dict[str, Any],
    section_code: str = "194J_PROF",
    custom_rate: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Splits a balanced voucher to deduct TDS:
    Reduces the Credit (Vendor/Bank) entry by `tds_amt` and adds a Credit entry for `TDS Payable - <Section>`.
    Keeps Debit == Credit exact.
    """
    if section_code not in TDS_SECTIONS:
        raise ValueError("Choose a supported TDS section.")
    meta = TDS_SECTIONS[section_code]
    try:
        rate = Decimal(str(custom_rate if custom_rate is not None else meta["rate"]))
    except InvalidOperation:
        raise ValueError("Invalid TDS rate.") from None
    if not rate.is_finite() or not 0 < rate < 100:
        raise ValueError("Enter a TDS rate between 0 and 100 percent.")
    if not balanced(voucher.get("entries")):
        raise ValueError("Balance the voucher before applying TDS.")
    entries = [dict(e) for e in voucher["entries"]]
    if voucher.get("tds_applied") or any(
            re.search(r"\btds\b", str(e.get("ledger") or e.get("ledger_name") or ""), re.I)
            for e in entries):
        raise ValueError("TDS is already present. Review the existing deduction.")
    amounts = [money(e["amount"]) for e in entries]
    gross_dr = -sum(a for a in amounts if a < 0)
    deduction = (gross_dr * rate / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if not deduction:
        raise ValueError("Computed TDS amount is zero.")
    credits = [i for i, a in enumerate(amounts) if a > 0]
    if len(credits) > 1:
        party = str(voucher.get("matched_party_ledger") or voucher.get("party_ledger") or "").strip().casefold()
        credits = [i for i in credits if party and
                   str(entries[i].get("ledger") or entries[i].get("ledger_name") or "").strip().casefold() == party]
    if len(credits) != 1 or amounts[credits[0]] <= deduction:
        raise ValueError("Select a single party credit larger than the TDS deduction.")
    index = credits[0]
    entries[index]["amount"] = float(amounts[index] - deduction)
    tds_amt = float(deduction)
    rate = float(rate)
    entries.append({
        "ledger": meta["ledger"],
        "amount": tds_amt,
        "parent_group": "Duties & Taxes",
        "matched_status": "AUTO_TDS",
    })

    updated = dict(voucher)
    updated["entries"] = entries
    updated["tds_applied"] = {
        "section": meta["section"],
        "rate": rate,
        "amount": tds_amt,
    }
    return updated


def check_eway_bill_readiness(vouchers: List[Dict[str, Any]], threshold: float = 50000.0) -> List[Dict[str, Any]]:
    """Identifies Sales/Purchase vouchers >= ₹50,000 that require an E-Way Bill under GST."""
    items: List[Dict[str, Any]] = []
    for idx, v in enumerate(vouchers):
        vtype = str(v.get("voucher_type", "")).strip()
        if vtype not in ("Sales", "Purchase"):
            continue
        entries = v.get("entries", []) or []
        val = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if _safe_float(e.get("amount", 0)) < 0)
        if val < threshold:
            continue
        party = ""
        for e in entries:
            ln = str(e.get("ledger") or e.get("ledger_name") or "").strip()
            if ln and not any(t in ln.lower() for t in ("sales", "purchase", "cgst", "sgst", "igst")):
                party = ln
                break
        items.append({
            "voucher_index": idx,
            "voucher_type": vtype,
            "date": v.get("date", ""),
            "reference": v.get("reference", ""),
            "party": party or "Party",
            "amount": round(val, 2),
            "eway_required": True,
        })
    return items


def generate_eway_bill_json(
    voucher: Dict[str, Any],
    from_gstin: str = "27AAACH7409R1Z1",
    from_pincode: str = "400001",
    to_gstin: str = "URP",
    to_pincode: str = "400001",
    transporter_name: str = "",
    vehicle_no: str = "",
    hsn_code: str = "9983",
) -> Dict[str, Any]:
    """Generates an NIC GST E-Way Bill Portal compatible JSON payload (v1.0.04)."""
    entries = voucher.get("entries", []) or []
    total_val = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if _safe_float(e.get("amount", 0)) < 0)
    cgst = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if "cgst" in str(e.get("ledger") or e.get("ledger_name") or "").lower())
    sgst = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if "sgst" in str(e.get("ledger") or e.get("ledger_name") or "").lower())
    igst = sum(abs(_safe_float(e.get("amount", 0))) for e in entries if "igst" in str(e.get("ledger") or e.get("ledger_name") or "").lower())
    taxable = max(0.0, round(total_val - cgst - sgst - igst, 2))

    party = "Counterparty"
    for e in entries:
        ln = str(e.get("ledger") or e.get("ledger_name") or "").strip()
        if ln and not any(t in ln.lower() for t in ("sales", "purchase", "cgst", "sgst", "igst")):
            party = ln
            break

    vtype = str(voucher.get("voucher_type", "Sales"))
    supply_type = "O" if vtype == "Sales" else "I"
    from_state = int(from_gstin[:2]) if len(from_gstin) >= 2 and from_gstin[:2].isdigit() else 27
    to_state = int(to_gstin[:2]) if len(to_gstin) >= 2 and to_gstin[:2].isdigit() else from_state

    return {
        "version": "1.0.04",
        "billLists": [
            {
                "userGstin": from_gstin.upper(),
                "supplyType": supply_type,
                "subSupplyType": 1,
                "docType": "INV",
                "docNo": str(voucher.get("reference") or "INV-001"),
                "docDate": str(voucher.get("date") or ""),
                "fromGstin": from_gstin.upper(),
                "fromTrdName": "Our Company",
                "fromPinCode": int(from_pincode) if str(from_pincode).isdigit() else 400001,
                "fromStateCode": from_state,
                "toGstin": to_gstin.upper() or "URP",
                "toTrdName": party,
                "toPinCode": int(to_pincode) if str(to_pincode).isdigit() else 400001,
                "toStateCode": to_state,
                "totalValue": taxable,
                "cgstValue": round(cgst, 2),
                "sgstValue": round(sgst, 2),
                "igstValue": round(igst, 2),
                "totInvValue": round(total_val, 2),
                "transporterName": transporter_name,
                "vehicleNo": vehicle_no.upper(),
                "transMode": 1,
                "itemList": [
                    {
                        "itemNo": 1,
                        "productName": voucher.get("narration") or "Goods / Services",
                        "hsnCode": int(hsn_code) if str(hsn_code).isdigit() else 9983,
                        "quantity": 1,
                        "qtyUnit": "NOS",
                        "taxableAmount": taxable,
                        "cgstRate": 9 if cgst > 0 else 0,
                        "sgstRate": 9 if sgst > 0 else 0,
                        "igstRate": 18 if igst > 0 else 0,
                    }
                ],
            }
        ],
    }


def build_whatsapp_link(
    phone: str = "",
    template_type: str = "payment_reminder",
    party_name: str = "Customer",
    amount: float = 0.0,
    date: str = "",
    reference: str = "",
    company_name: str = "Our Company",
) -> Dict[str, str]:
    """Generates a ready-to-send WhatsApp message and wa.me deep link."""
    amt_str = f"₹{amount:,.2f}"
    ref_str = f" (Ref: {reference})" if reference else ""
    dt_str = f" dated {date}" if date else ""

    templates = {
        "payment_reminder": (
            f"Namaste {party_name},\n\n"
            f"This is a gentle payment reminder from *{company_name}* regarding invoice{ref_str}{dt_str} "
            f"for *{amt_str}*.\n\n"
            f"Kindly process the payment at your earliest convenience and share the UTR/payment confirmation.\n\n"
            f"Thank you,\n{company_name}"
        ),
        "invoice_share": (
            f"Namaste {party_name},\n\n"
            f"Please find the details of your Tax Invoice{ref_str}{dt_str} from *{company_name}*:\n"
            f"• Total Amount: *{amt_str}*\n\n"
            f"Thank you for your business!\n{company_name}"
        ),
        "payment_receipt": (
            f"Namaste {party_name},\n\n"
            f"We have received your payment of *{amt_str}*{ref_str}{dt_str}. "
            f"Your ledger with *{company_name}* has been credited accordingly.\n\n"
            f"Thank you!"
        ),
        "ledger_confirmation": (
            f"Namaste {party_name},\n\n"
            f"Sharing your account statement / balance confirmation from *{company_name}*{dt_str}: "
            f"Closing / Reference Amount: *{amt_str}*.\n"
            f"Please let us know if any reconciliation is required."
        ),
    }
    message = templates.get(template_type, templates["payment_reminder"])
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        digits = "91" + digits  # Default India country code for 10-digit mobile numbers

    base = f"https://wa.me/{digits}" if digits else "https://wa.me/"
    url = f"{base}?text={quote(message)}"
    return {"url": url, "message": message, "phone": digits}
