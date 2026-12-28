#!/usr/bin/env python3
"""
Phase 3 of the TallyBridge accounting ecosystem: GST monthly close pack.

One client + period workspace over an ITC lifecycle register:
  - Rule 37 (supplier unpaid at 180 days): proportionate reversal,
    labelled interest estimate, reclaim on later payment.
  - Rule 37A (supplier reported in GSTR-1/IFF but corresponding
    GSTR-3B not furnished by 30 Sep after the availment FY): reversal
    by 30 Nov, reclaim when the supplier later furnishes GSTR-3B.
  - Sec 16(4) first-availment deadline (30 Nov after the invoice FY,
    or annual return if earlier and supplied); reclaim exempt.
  - IMS accept / reject / pending / no-action ageing with value at
    stake and human decision recording (portal action stays human).
  - GSTR-3B Table 4 readiness: 4A(1)-(5), 4B(1), 4B(2), 4C, 4D(1),
    4D(2) by IGST/CGST/SGST/cess (+ unallocated), entry drilldown,
    variances vs supplied portal/books figures.
  - Close checklist, readiness score, blockers/warnings.
  - Supplier chase drafts linked to Phase 2 contact matching and to
    the Phase 1 Stuck-Money queue shape. Nothing is sent or filed.
  - Persistence + dedupe/re-import consistent with Phase 2
    (provenance on every stored entry, local JSON state), plus an
    adapter over Phase 2 imported purchase register / GSTR-2B /
    payables / contacts.

Rules basis and interpretation choices (reversal-period reading,
interest-estimate basis) are documented in
phase3-gst-rules-notes.md alongside this repo in the workspace and
echoed in every result under "assumptions". Screening aid only:
verify against the portal (IMS / GSTR-2B / credit & reversal
ledgers) and CA judgement before filing. No auto-filing, no portal
logins, no messages sent by the software.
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
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from workspace_state import atomic_write_text, resolve_state_path
from ecosystem_phase2 import (
    load_state as _load_phase2_state,
    match_contact,
    norm_name,
    norm_ref,
    parse_amount,
    parse_date,
)

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = Path(
    os.environ.get("TALLYBRIDGE_PHASE3_STATE")
    or (WORKSPACE_ROOT / ".phase3_state.json"))

HEADS = ("igst", "cgst", "sgst", "cess", "unallocated")
DOC_TYPES = ("invoice", "debit_note", "credit_note", "isd",
             "import_goods", "import_services", "rcm_invoice")
IMS_ACTIONS = ("accepted", "rejected", "pending", "no_action", "unknown")
DECISIONS = ("accept", "reject", "pending", "claim", "defer", "reverse",
             "reclaim", "ineligible", "needs_info", "no_action")
# Eligibility values that reverse permanently in Table 4B(1).
PERMANENT_ELIGIBILITY = ("ineligible_17_5", "rule38", "rule42", "rule43",
                         "rule42_43", "permanent")
# Eligibility values disclosed in Table 4D(2), excluded from 4A.
D2_ELIGIBILITY = ("ineligible_16_4", "pos_restricted", "time_barred")
TABLE4_ROWS = ("4A1", "4A2", "4A3", "4A4", "4A5", "4A", "4B1", "4B2",
               "4B", "4C", "4D1", "4D2")
TABLE4_LABELS = {
    "4A1": "4(A)(1) Import of goods",
    "4A2": "4(A)(2) Import of services",
    "4A3": "4(A)(3) Inward supplies liable to reverse charge",
    "4A4": "4(A)(4) Inward supplies from ISD",
    "4A5": "4(A)(5) All other ITC (incl. reclaims)",
    "4A": "4(A) ITC available (total)",
    "4B1": "4(B)(1) Reversed — Rules 38/42/43, Sec 17(5) (permanent)",
    "4B2": "4(B)(2) Reversed — others (reclaimable, e.g. Rule 37/37A)",
    "4B": "4(B) ITC reversed (total)",
    "4C": "4(C) Net ITC available (A-B)",
    "4D1": "4(D)(1) ITC reclaimed (reversed under 4B2 earlier)",
    "4D2": "4(D)(2) Ineligible — Sec 16(4) / PoS restricted",
}
DEFAULT_INTEREST_RATE = 18.0  # % p.a., notified Sec 50 rate; estimate only


# --------------------------------------------------------------------------
# Scalar / period helpers
# --------------------------------------------------------------------------

def _f(val: Any) -> Optional[float]:
    return parse_amount(val)


def _d(val: Any) -> Optional[date]:
    return parse_date(val)


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _r2(val: Optional[float]) -> float:
    return round(float(val or 0.0), 2)


def _money(val: Optional[float]) -> str:
    return f"₹{val:,.0f}" if val is not None else "₹?"


def parse_period(val: Any) -> Optional[Tuple[int, int]]:
    """Accept '2026-11', '112026' (portal rtnprd), 'Nov-2026'."""
    s = str(val or "").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"^(\d{2})(\d{4})$", s)
    if m and 1 <= int(m.group(1)) <= 12:
        return int(m.group(2)), int(m.group(1))
    d = _d(s) or _d("01-" + s)
    return (d.year, d.month) if d else None


def period_str(period: Optional[Tuple[int, int]]) -> Optional[str]:
    return f"{period[0]:04d}-{period[1]:02d}" if period else None


def period_of(d: Optional[date]) -> Optional[Tuple[int, int]]:
    return (d.year, d.month) if d else None


def add_periods(period: Tuple[int, int], n: int) -> Tuple[int, int]:
    total = period[0] * 12 + (period[1] - 1) + n
    return total // 12, total % 12 + 1


def period_diff(a: Tuple[int, int], b: Tuple[int, int]) -> int:
    """Months from b to a."""
    return (a[0] - b[0]) * 12 + (a[1] - b[1])


def fy_end_year(d: date) -> int:
    """Calendar year in which the FY containing d ends (31 Mar)."""
    return d.year + 1 if d.month >= 4 else d.year


def sec16_4_deadline(invoice_date: Optional[date],
                     annual_return_date: Optional[date] = None
                     ) -> Optional[date]:
    if not invoice_date:
        return None
    deadline = date(fy_end_year(invoice_date), 11, 30)
    if annual_return_date and annual_return_date < deadline:
        return annual_return_date
    return deadline


def rule37_deadline(invoice_date: Optional[date]) -> Optional[date]:
    return invoice_date + timedelta(days=180) if invoice_date else None


def rule37_reversal_period(invoice_date: Optional[date],
                           policy: str = "following_tax_period"
                           ) -> Optional[Tuple[int, int]]:
    """Tax period for the Rule 37 reversal. Default reading: calendar
    month after the month containing day 180; 'expiry_month' = month
    containing day 180. Ambiguity documented in the rules notes."""
    deadline = rule37_deadline(invoice_date)
    if not deadline:
        return None
    base = period_of(deadline)
    return base if policy == "expiry_month" else add_periods(base, 1)


def rule37a_dates(availed_period: Optional[Tuple[int, int]]
                  ) -> Tuple[Optional[date], Optional[date]]:
    """(supplier 3B check date 30 Sep, reversal furnish-by 30 Nov),
    both following the FY in which ITC was availed."""
    if not availed_period:
        return None, None
    fy_end = fy_end_year(date(availed_period[0], availed_period[1], 1))
    return date(fy_end, 9, 30), date(fy_end, 11, 30)


def _heads_from(row: Dict[str, Any], prefix: str = "") -> Dict[str, float]:
    heads = {}
    for head in HEADS:
        val = _f(row.get(f"{prefix}{head}"))
        heads[head] = _r2(val) if val is not None else 0.0
    return heads


def _heads_total(heads: Dict[str, float]) -> float:
    return _r2(sum(heads.get(h, 0.0) for h in HEADS))


def _scale_heads(heads: Dict[str, float], factor: float) -> Dict[str, float]:
    return {h: _r2(heads.get(h, 0.0) * factor) for h in HEADS}


def _add_heads(into: Dict[str, float], add: Dict[str, float]) -> None:
    for h in HEADS:
        into[h] = _r2(into.get(h, 0.0) + add.get(h, 0.0))


def _empty_heads() -> Dict[str, float]:
    return {h: 0.0 for h in HEADS}


# --------------------------------------------------------------------------
# Entry normalisation
# --------------------------------------------------------------------------

def _entry_signature(client: str, row: Dict[str, Any]) -> str:
    parts = [norm_name(client),
             str(row.get("supplier_gstin") or "").upper()
             or norm_name(row.get("supplier")),
             norm_ref(row.get("invoice_no")),
             str(row.get("doc_type") or "invoice"),
             str(row.get("invoice_date") or ""),
             f"{_f(row.get('invoice_value')) or 0:.2f}",
             f"{_heads_total(_heads_from(row)):.2f}"]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def normalise_entry(raw: Dict[str, Any], client: str,
                    workspace_period: Optional[Tuple[int, int]]
                    ) -> Tuple[Optional[Dict[str, Any]], List[str], List[str]]:
    """Return (entry | None, errors, warnings). Entry keeps imported
    facts only; lifecycle computation happens in evaluate."""
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(raw, dict):
        return None, ["entry is not an object"], warnings
    supplier = str(raw.get("supplier") or raw.get("party")
                   or raw.get("supplier_name") or "").strip()
    supplier_gstin = re.sub(r"\s+", "", str(
        raw.get("supplier_gstin") or raw.get("gstin") or "")).upper() or None
    invoice_no = str(raw.get("invoice_no") or raw.get("reference")
                     or raw.get("doc_no") or "").strip()
    if not supplier and not supplier_gstin:
        errors.append("missing supplier name and GSTIN")
    if not invoice_no:
        errors.append("missing invoice/document number")
    doc_type = str(raw.get("doc_type") or "invoice").strip().lower()
    if doc_type in ("cn", "creditnote", "cdnr-c"):
        doc_type = "credit_note"
    if doc_type in ("dn", "debitnote"):
        doc_type = "debit_note"
    if doc_type not in DOC_TYPES:
        warnings.append(f"unknown doc_type '{doc_type}', treated as invoice")
        doc_type = "invoice"
    invoice_date = _d(raw.get("invoice_date") or raw.get("doc_date"))
    if not invoice_date:
        warnings.append("missing invoice date; 180-day / 16(4) clocks "
                        "cannot be computed")
    heads = _heads_from(raw)
    itc_amount = _f(raw.get("itc_amount"))
    if _heads_total(heads) == 0 and itc_amount:
        heads["unallocated"] = _r2(itc_amount)
        warnings.append("tax-head split (IGST/CGST/SGST) missing; ITC "
                        "kept as unallocated")
    if doc_type == "credit_note" and _heads_total(heads) > 0:
        heads = _scale_heads(heads, -1.0)
    taxable = _f(raw.get("taxable_value") or raw.get("taxable_amount"))
    if doc_type == "credit_note" and taxable and taxable > 0:
        taxable = -taxable
    invoice_value = _f(raw.get("invoice_value") or raw.get("total_value")
                       or raw.get("amount"))
    if invoice_value is None and taxable is not None:
        invoice_value = _r2(taxable + _heads_total(heads))
    if doc_type == "credit_note" and invoice_value and invoice_value > 0:
        invoice_value = -invoice_value

    payments = []
    for pay in raw.get("payments") or []:
        if not isinstance(pay, dict):
            continue
        amount = _f(pay.get("amount"))
        if amount is None:
            warnings.append("payment row without amount ignored")
            continue
        payments.append({
            "date": _iso(_d(pay.get("date") or pay.get("payment_date"))),
            "amount": _r2(amount),
            "reference": str(pay.get("reference") or "").strip() or None,
        })
    amount_paid = _f(raw.get("amount_paid") or raw.get("paid_amount"))
    payment_date = _d(raw.get("payment_date")
                      or raw.get("last_payment_date")
                      or raw.get("paid_date"))
    if not payments and amount_paid:
        payments.append({"date": _iso(payment_date),
                         "amount": _r2(amount_paid), "reference": None})
    payment_status_known = bool(
        payments or raw.get("payment_status_known")
        or raw.get("deemed_paid_schedule1") or raw.get("deemed_paid")
        or doc_type in ("import_goods", "import_services", "isd")
        or str(raw.get("payment_status") or "").lower()
        in ("paid", "unpaid", "partial", "not_paid"))
    if str(raw.get("payment_status") or "").lower() == "paid" \
            and not payments and invoice_value:
        payments.append({"date": _iso(payment_date),
                         "amount": _r2(abs(invoice_value)),
                         "reference": None})
        payment_status_known = True

    ims_raw = raw.get("ims") if isinstance(raw.get("ims"), dict) else {}
    ims_action = str(raw.get("ims_action") or ims_raw.get("action")
                     or "unknown").strip().lower().replace("-", "_")
    if ims_action in ("accept", "accepted", "deemed_accepted"):
        ims_action = "accepted" if ims_action != "deemed_accepted" \
            else "no_action"
    elif ims_action in ("reject",):
        ims_action = "rejected"
    elif ims_action in ("pend", "kept_pending"):
        ims_action = "pending"
    elif ims_action in ("none", "noaction", ""):
        ims_action = "no_action"
    if ims_action not in IMS_ACTIONS:
        warnings.append(f"unknown ims_action '{ims_action}'")
        ims_action = "unknown"

    claim_period = parse_period(raw.get("claim_period")
                                or raw.get("itc_availed_period")
                                or raw.get("availed_period"))
    source_period = parse_period(raw.get("source_period")
                                 or raw.get("gstr2b_period")
                                 or raw.get("period"))
    eligibility = str(raw.get("eligibility") or "eligible").strip().lower()
    reverse_charge = bool(raw.get("reverse_charge")
                          or str(raw.get("rcm") or "").upper() == "Y"
                          or doc_type in ("rcm_invoice", "import_services"))
    entry = {
        "id": str(raw.get("id") or "").strip() or None,
        "client": client,
        "supplier": supplier or supplier_gstin or "",
        "supplier_gstin": supplier_gstin,
        "invoice_no": invoice_no,
        "doc_type": doc_type,
        "invoice_date": _iso(invoice_date),
        "taxable_value": _r2(taxable) if taxable is not None else None,
        "heads": heads,
        "itc_total": _heads_total(heads),
        "invoice_value": _r2(invoice_value)
        if invoice_value is not None else None,
        "in_books": raw.get("in_books", True) is not False,
        "in_gstr2b": raw.get("in_gstr2b"),
        "itc_available": str(raw.get("itc_available")
                             or raw.get("itcavl") or "").upper() or None,
        "eligibility": eligibility,
        "ineligible_amount": _f(raw.get("ineligible_amount")),
        "reverse_charge": reverse_charge,
        "table4_category": str(raw.get("table4_category") or "").strip()
        .lower() or None,
        "claim_period": period_str(claim_period),
        "source_period": period_str(source_period),
        "itc_availed_date": _iso(_d(raw.get("itc_availed_date"))),
        "itc_utilised_date": _iso(_d(raw.get("itc_utilised_date"))),
        "itc_utilised_amount": _f(raw.get("itc_utilised_amount")),
        "payments": payments,
        "payment_status_known": payment_status_known,
        "deemed_paid": bool(raw.get("deemed_paid_schedule1")
                            or raw.get("deemed_paid_sec15_2b")
                            or raw.get("deemed_paid")),
        "supplier_gstr1_filed": raw.get("supplier_gstr1_filed"),
        "supplier_gstr3b_filed": raw.get("supplier_gstr3b_filed"),
        "supplier_gstr3b_filed_date": _iso(_d(
            raw.get("supplier_gstr3b_filed_date"))),
        "ims_action": ims_action,
        "ims_action_date": _iso(_d(raw.get("ims_action_date")
                                   or ims_raw.get("action_date"))),
        "ims_communicated_date": _iso(_d(
            raw.get("ims_communicated_date")
            or ims_raw.get("communicated_date"))),
        "ims_remarks": str(raw.get("ims_remarks")
                           or ims_raw.get("remarks") or "").strip() or None,
        "linked_invoice_no": str(raw.get("linked_invoice_no")
                                 or "").strip() or None,
        "annual_return_filed_date": _iso(_d(
            raw.get("annual_return_filed_date"))),
        "prior_reversals": [
            {"rule": str(r.get("rule") or "other").lower(),
             "period": period_str(parse_period(r.get("period"))),
             "amount": _r2(_f(r.get("amount"))),
             "heads": _heads_from(r) if any(
                 r.get(h) is not None for h in HEADS) else None}
            for r in (raw.get("prior_reversals") or [])
            if isinstance(r, dict) and _f(r.get("amount"))],
        "prior_reclaims": [
            {"rule": str(r.get("rule") or "other").lower(),
             "period": period_str(parse_period(r.get("period"))),
             "amount": _r2(_f(r.get("amount")))}
            for r in (raw.get("prior_reclaims") or [])
            if isinstance(r, dict) and _f(r.get("amount"))],
        "other_temporary_reversal": _f(
            raw.get("other_temporary_reversal")),
        "provenance": raw.get("provenance"),
        "_row": raw.get("_row"),
    }
    if entry["in_gstr2b"] is None and ims_action in (
            "accepted", "no_action", "rejected"):
        entry["in_gstr2b"] = True
    entry["_dedupe_key"] = _entry_signature(client, {
        **raw, "supplier": entry["supplier"],
        "supplier_gstin": supplier_gstin, "invoice_no": invoice_no,
        "doc_type": doc_type, "invoice_date": entry["invoice_date"],
        "invoice_value": entry["invoice_value"],
        **heads})
    if not entry["id"]:
        entry["id"] = "gst_" + entry["_dedupe_key"][:12]
    if errors:
        return None, errors, warnings
    return entry, errors, warnings


# --------------------------------------------------------------------------
# Lifecycle computation for one entry in a client/period workspace
# --------------------------------------------------------------------------

def _paid_by(entry: Dict[str, Any], cutoff: Optional[date]) -> float:
    total = 0.0
    for pay in entry["payments"]:
        pay_date = _d(pay.get("date"))
        if cutoff and pay_date and pay_date > cutoff:
            continue
        total += pay.get("amount") or 0.0
    return _r2(total)


def _interest_estimate(amount: float, entry: Dict[str, Any],
                       as_of: date, rate_percent: float,
                       fallback_start: Optional[date]) -> Dict[str, Any]:
    """Labelled estimate only — Rule 37/37A cite Sec 50 without fixing
    start date/utilisation in the rule text."""
    start = _d(entry.get("itc_utilised_date")) \
        or _d(entry.get("itc_availed_date")) or fallback_start
    utilised = entry.get("itc_utilised_amount")
    base = min(amount, utilised) if utilised is not None else amount
    days = max(0, (as_of - start).days) if start else 0
    estimate = _r2(base * rate_percent / 100.0 * days / 365.0)
    basis = ("from supplied ITC utilised/availed date"
             if (_d(entry.get("itc_utilised_date"))
                 or _d(entry.get("itc_availed_date")))
             else "from day after the statutory deadline "
                  "(lower bound; start date not in rule text)")
    return {
        "amount": estimate, "is_estimate": True,
        "rate_percent_pa": rate_percent, "days": days,
        "base_amount": _r2(base), "start_date": _iso(start),
        "basis": basis,
        "label": "ESTIMATE ONLY — Sec 50 interest, simple, "
                 f"{rate_percent:g}% p.a., {basis}; CA must compute "
                 "payable interest (utilisation / Rule 88B) before filing",
    }


def evaluate_entry(entry: Dict[str, Any],
                   workspace_period: Tuple[int, int], as_of: date,
                   policy: str = "following_tax_period",
                   interest_rate: float = DEFAULT_INTEREST_RATE,
                   decision: Optional[Dict[str, Any]] = None
                   ) -> Dict[str, Any]:
    """Compute lifecycle state, Rule 37/37A, IMS, Table 4 contribution."""
    out = {k: v for k, v in entry.items() if not k.startswith("_")}
    flags: List[str] = []
    invoice_date = _d(entry.get("invoice_date"))
    claim_period = parse_period(entry.get("claim_period"))
    source_period = parse_period(entry.get("source_period"))
    heads = entry["heads"]
    itc_total = entry["itc_total"]
    invoice_value = entry.get("invoice_value")
    is_credit_note = entry["doc_type"] == "credit_note"
    ims = entry["ims_action"]

    # --- Sec 16(4) -----------------------------------------------------
    deadline_16_4 = sec16_4_deadline(
        invoice_date, _d(entry.get("annual_return_filed_date")))
    days_to_16_4 = (deadline_16_4 - as_of).days if deadline_16_4 else None
    already_availed = bool(claim_period
                           and period_diff(claim_period,
                                           workspace_period) < 0)
    claiming_now = bool(claim_period == workspace_period) or (
        claim_period is None and source_period == workspace_period)
    time_barred = bool(deadline_16_4 and as_of > deadline_16_4
                       and not already_availed and not is_credit_note)
    if entry["eligibility"] in D2_ELIGIBILITY:
        time_barred = time_barred or entry["eligibility"] != "pos_restricted"

    # --- Payments / Rule 37 -------------------------------------------
    deadline_180 = rule37_deadline(invoice_date)
    days_to_180 = (deadline_180 - as_of).days if deadline_180 else None
    paid_total = _paid_by(entry, None)
    paid_by_deadline = _paid_by(entry, deadline_180)
    payments_missing_dates = any(not p.get("date")
                                 for p in entry["payments"])
    if payments_missing_dates:
        flags.append("payment_date_missing")
    if not entry["payment_status_known"] and not is_credit_note \
            and not entry["reverse_charge"]:
        flags.append("payment_status_unknown")
    gross_value = abs(invoice_value) if invoice_value else None
    unpaid_at_deadline = None
    unpaid_now = None
    if gross_value:
        unpaid_at_deadline = _r2(max(0.0, gross_value
                                     - min(paid_by_deadline, gross_value)))
        unpaid_now = _r2(max(0.0, gross_value
                             - min(paid_total, gross_value)))
    rule37_applies = bool(
        not entry["reverse_charge"] and not entry["deemed_paid"]
        and not is_credit_note and itc_total > 0
        and entry["eligibility"] not in PERMANENT_ELIGIBILITY + D2_ELIGIBILITY)
    reversal_period_37 = rule37_reversal_period(invoice_date, policy)
    prior_rev_37 = _r2(sum(r["amount"] for r in entry["prior_reversals"]
                           if r["rule"] in ("37", "rule37", "rule_37")))
    prior_rec_37 = _r2(sum(r["amount"] for r in entry["prior_reclaims"]
                           if r["rule"] in ("37", "rule37", "rule_37")))
    reversal_37_amount = 0.0
    reversal_37_heads = _empty_heads()
    if rule37_applies and gross_value and unpaid_at_deadline:
        factor = unpaid_at_deadline / gross_value
        reversal_37_heads = _scale_heads(heads, factor)
        reversal_37_amount = _heads_total(reversal_37_heads)
    # Reversal is "due" once day 180 has passed with money unpaid at
    # the deadline, and it has not already been recorded as reversed.
    reversal_37_due = bool(
        reversal_37_amount > 0 and deadline_180 and as_of > deadline_180
        and prior_rev_37 < reversal_37_amount - 0.01
        and entry["payment_status_known"])
    reversal_37_due_now = bool(
        reversal_37_due and reversal_period_37
        and period_diff(workspace_period, reversal_period_37) >= 0)
    if reversal_37_due and reversal_period_37 \
            and period_diff(workspace_period, reversal_period_37) > 0:
        flags.append("rule37_reversal_overdue")
    # Reclaim: payments after day 180 restore credit proportionately,
    # capped at what was (or is now being) reversed.
    paid_after_deadline = _r2(max(0.0, paid_total - paid_by_deadline)) \
        if deadline_180 else 0.0
    reclaimable_37 = 0.0
    if rule37_applies and gross_value and paid_after_deadline:
        reclaimable_37 = _r2(itc_total * min(paid_after_deadline,
                                             unpaid_at_deadline or 0)
                             / gross_value)
    reversed_total_37 = _r2(prior_rev_37
                            + (reversal_37_amount - prior_rev_37
                               if reversal_37_due_now else 0.0))
    reclaim_37_due_now = _r2(max(0.0, min(reclaimable_37,
                                          reversed_total_37)
                                 - prior_rec_37)) \
        if (prior_rev_37 > 0 or reversal_37_due_now) else 0.0
    reclaim_37_heads = _scale_heads(
        heads, reclaim_37_due_now / itc_total) if itc_total else _empty_heads()
    interest_37 = _interest_estimate(
        _r2(reversal_37_amount - prior_rev_37), entry, as_of,
        interest_rate,
        deadline_180 + timedelta(days=1) if deadline_180 else None) \
        if reversal_37_due else None

    # --- Rule 37A ------------------------------------------------------
    availed_period = claim_period or source_period
    check_37a, furnish_by_37a = rule37a_dates(availed_period)
    prior_rev_37a = _r2(sum(r["amount"] for r in entry["prior_reversals"]
                            if r["rule"] in ("37a", "rule37a", "rule_37a")))
    prior_rec_37a = _r2(sum(r["amount"] for r in entry["prior_reclaims"]
                            if r["rule"] in ("37a", "rule37a", "rule_37a")))
    supplier_3b_filed = entry.get("supplier_gstr3b_filed")
    supplier_3b_date = _d(entry.get("supplier_gstr3b_filed_date"))
    if supplier_3b_date and supplier_3b_filed is None:
        supplier_3b_filed = True
    filed_by_check = bool(supplier_3b_filed and (
        supplier_3b_date is None or not check_37a
        or supplier_3b_date <= check_37a))
    rule37a_applies = bool(
        itc_total > 0 and not is_credit_note
        and entry.get("in_gstr2b") is True
        and entry["supplier_gstr1_filed"] is not False
        and (already_availed or claiming_now)
        and entry["eligibility"] not in PERMANENT_ELIGIBILITY + D2_ELIGIBILITY)
    reversal_37a_amount = _r2(itc_total) if rule37a_applies else 0.0
    reversal_37a_due = bool(
        rule37a_applies and check_37a and as_of > check_37a
        and not filed_by_check and supplier_3b_filed is not None
        and prior_rev_37a < reversal_37a_amount - 0.01)
    # Surface from the Sep period (first return that can carry it
    # before the 30 Nov furnishing deadline) until recorded.
    reversal_37a_due_now = bool(
        reversal_37a_due and check_37a
        and period_diff(workspace_period, period_of(check_37a)) >= 0)
    if reversal_37a_due and furnish_by_37a and as_of > furnish_by_37a:
        flags.append("rule37a_reversal_overdue_interest_risk")
    if rule37a_applies and check_37a and as_of > check_37a \
            and supplier_3b_filed is None:
        flags.append("supplier_gstr3b_status_unknown")
    supplier_filed_late = bool(supplier_3b_filed and check_37a
                               and supplier_3b_date
                               and supplier_3b_date > check_37a)
    reversed_total_37a = _r2(prior_rev_37a
                             + (reversal_37a_amount - prior_rev_37a
                                if reversal_37a_due_now else 0.0))
    reclaim_37a_due_now = 0.0
    if supplier_filed_late and reversed_total_37a > 0:
        reclaim_37a_due_now = _r2(max(0.0, reversed_total_37a
                                      - prior_rec_37a))
    reclaim_37a_heads = _scale_heads(
        heads, reclaim_37a_due_now / itc_total) if itc_total else _empty_heads()
    interest_37a = _interest_estimate(
        _r2(reversal_37a_amount - prior_rev_37a), entry, as_of,
        interest_rate,
        furnish_by_37a + timedelta(days=1) if furnish_by_37a else None) \
        if (reversal_37a_due and furnish_by_37a
            and as_of > furnish_by_37a) else None

    # --- IMS ageing ----------------------------------------------------
    communicated = _d(entry.get("ims_communicated_date")) or invoice_date
    ims_age_days = (as_of - communicated).days if communicated else None
    if ims_age_days is None:
        bucket = "unknown_date"
    elif ims_age_days <= 30:
        bucket = "0-30"
    elif ims_age_days <= 60:
        bucket = "31-60"
    elif ims_age_days <= 90:
        bucket = "61-90"
    elif ims_age_days <= 180:
        bucket = "91-180"
    else:
        bucket = ">180"
    cn_pending_over_limit = bool(
        is_credit_note and ims == "pending" and source_period
        and period_diff(workspace_period, source_period) > 1)
    if cn_pending_over_limit:
        flags.append("credit_note_pending_over_one_period")

    # --- Table 4 contribution this period ------------------------------
    category = entry.get("table4_category") or (
        "import_goods" if entry["doc_type"] == "import_goods" else
        "import_services" if entry["doc_type"] == "import_services" else
        "isd" if entry["doc_type"] == "isd" else
        "rcm" if entry["reverse_charge"] else "all_other")
    row_4a = {"import_goods": "4A1", "import_services": "4A2",
              "rcm": "4A3", "isd": "4A4"}.get(category, "4A5")
    excluded_reason = None
    table4: Dict[str, Dict[str, float]] = {}
    def contribute(row: str, amt_heads: Dict[str, float]) -> None:
        if _heads_total(amt_heads) == 0:
            return
        table4.setdefault(row, _empty_heads())
        _add_heads(table4[row], amt_heads)
    if claiming_now:
        if ims == "rejected":
            excluded_reason = "IMS rejected — no ITC in 2B/3B"
        elif ims == "pending":
            excluded_reason = "IMS pending — held out of this period 2B/3B"
        elif entry.get("in_gstr2b") is False and category == "all_other":
            excluded_reason = "missing in GSTR-2B — Sec 16(2)(aa) not met"
        elif entry.get("itc_available") == "N":
            excluded_reason = "GSTR-2B marks ITC not available"
        elif time_barred or entry["eligibility"] in D2_ELIGIBILITY:
            contribute("4D2", _scale_heads(heads, 1.0)
                       if itc_total > 0 else _empty_heads())
            excluded_reason = "Sec 16(4) / PoS ineligible — Table 4D(2) only"
        else:
            contribute(row_4a, heads)
            if entry["eligibility"] in PERMANENT_ELIGIBILITY:
                ineligible = entry.get("ineligible_amount")
                if ineligible is not None and itc_total:
                    contribute("4B1", _scale_heads(
                        heads, min(abs(ineligible), abs(itc_total))
                        / abs(itc_total)))
                else:
                    contribute("4B1", heads)
    if reversal_37_due_now:
        contribute("4B2", _scale_heads(
            reversal_37_heads,
            (reversal_37_amount - prior_rev_37) / reversal_37_amount)
            if reversal_37_amount else _empty_heads())
    if reversal_37a_due_now:
        contribute("4B2", _scale_heads(
            heads, (reversal_37a_amount - prior_rev_37a) / itc_total)
            if itc_total else _empty_heads())
    if entry.get("other_temporary_reversal"):
        amt = entry["other_temporary_reversal"]
        contribute("4B2", _scale_heads(heads, amt / itc_total)
                   if itc_total else {**_empty_heads(),
                                      "unallocated": _r2(amt)})
    reclaim_total_now = _r2(reclaim_37_due_now + reclaim_37a_due_now)
    if reclaim_total_now:
        reclaim_heads = _empty_heads()
        _add_heads(reclaim_heads, reclaim_37_heads)
        _add_heads(reclaim_heads, reclaim_37a_heads)
        contribute("4A5", reclaim_heads)
        contribute("4D1", reclaim_heads)

    # --- Lifecycle state (priority order) + next action ----------------
    if ims == "rejected":
        state, action = "ims_rejected", \
            "Confirm rejection is correct; if wrong, supplier to " \
            "re-report via GSTR-1A/amendment and accept in IMS"
    elif ims == "pending":
        state, action = "ims_pending", \
            "Decide accept/reject in IMS before filing GSTR-3B; " \
            "recompute GSTR-2B after any change"
    elif entry.get("in_gstr2b") is False and not is_credit_note \
            and category == "all_other":
        state, action = "missing_in_2b", \
            "Chase supplier to furnish GSTR-1/IFF; do not claim yet"
    elif time_barred and not already_availed:
        state, action = "time_barred_16_4", \
            "Sec 16(4) deadline passed; disclose in 4D(2), do not claim"
    elif entry["eligibility"] in PERMANENT_ELIGIBILITY:
        state, action = "ineligible_permanent", \
            "Reverse in Table 4B(1); not reclaimable"
    elif reversal_37a_due:
        state, action = "rule37a_reversal_due", \
            "Reverse in Table 4B(2) in a GSTR-3B furnished on or " \
            "before 30 Nov; chase supplier GSTR-3B"
    elif reclaim_37a_due_now:
        state, action = "rule37a_reclaim_eligible", \
            "Supplier furnished GSTR-3B; reclaim in 4A(5) + 4D(1)"
    elif prior_rev_37a > prior_rec_37a and not supplier_3b_filed:
        state, action = "rule37a_reversed_awaiting_supplier_3b", \
            "Chase supplier to furnish corresponding GSTR-3B"
    elif reversal_37_due:
        state, action = "rule37_reversal_due", \
            "Reverse proportionate ITC in Table 4B(2) with Sec 50 " \
            "interest (estimate shown); pay supplier to reclaim"
    elif reclaim_37_due_now:
        state, action = "rule37_reclaim_eligible", \
            "Supplier paid after reversal; reclaim in 4A(5) + 4D(1)"
    elif prior_rev_37 > prior_rec_37:
        state, action = "rule37_reversed_awaiting_payment", \
            "Pay supplier value + tax to re-avail reversed ITC"
    elif is_credit_note:
        state, action = "credit_note", \
            "Accept in IMS only to extent ITC was availed; " \
            "reduction flows through Table 4"
    elif not entry["in_books"]:
        state, action = "not_in_books", \
            "In 2B/IMS but not booked; book or reject/pend in IMS"
    elif claiming_now:
        state, action = "eligible_to_claim", \
            "Claim in Table 4 this period subject to IMS/2B check"
    elif already_availed and days_to_180 is not None \
            and 0 <= days_to_180 <= 30 and unpaid_now:
        state, action = "claimed_payment_watch", \
            f"Pay supplier within {days_to_180} days to avoid " \
            "Rule 37 reversal"
    elif already_availed:
        state, action = "claimed", "Monitor payment / supplier filing"
    else:
        state, action = "eligible_unclaimed", \
            "Decide claim period before Sec 16(4) deadline"
    if "payment_status_unknown" in flags and state in (
            "claimed", "eligible_to_claim", "eligible_unclaimed"):
        state, action = "unknown_payment_status", \
            "Confirm supplier payment status/date before close"
    if days_to_16_4 is not None and 0 <= days_to_16_4 <= 60 \
            and not already_availed and not is_credit_note:
        flags.append("sec16_4_deadline_near")
    if entry.get("itc_available") == "N":
        flags.append("itc_not_available_in_2b")
    if heads.get("unallocated"):
        flags.append("tax_head_split_missing")
    if not entry["supplier_gstin"] and category == "all_other":
        flags.append("supplier_gstin_missing")

    out.update({
        "state": state, "next_action": action, "flags": flags,
        "sec16_4": {"deadline": _iso(deadline_16_4),
                    "days_remaining": days_to_16_4,
                    "time_barred": time_barred},
        "rule37": {
            "applies": rule37_applies,
            "deadline_180": _iso(deadline_180),
            "days_to_180": days_to_180,
            "paid_by_deadline": paid_by_deadline,
            "paid_total": paid_total,
            "unpaid_at_deadline": unpaid_at_deadline,
            "unpaid_now": unpaid_now,
            "reversal_amount": reversal_37_amount,
            "reversal_heads": reversal_37_heads,
            "reversal_period": period_str(reversal_period_37),
            "reversal_due": reversal_37_due,
            "reversal_due_this_period": reversal_37_due_now,
            "prior_reversed": prior_rev_37,
            "prior_reclaimed": prior_rec_37,
            "reclaim_eligible_now": reclaim_37_due_now,
            "interest_estimate": interest_37,
        },
        "rule37a": {
            "applies": rule37a_applies,
            "availed_period": period_str(availed_period),
            "supplier_3b_check_date": _iso(check_37a),
            "reversal_furnish_by": _iso(furnish_by_37a),
            "supplier_gstr3b_filed": supplier_3b_filed,
            "supplier_gstr3b_filed_date": _iso(supplier_3b_date),
            "filed_by_check_date": filed_by_check,
            "reversal_amount": reversal_37a_amount
            if reversal_37a_due or prior_rev_37a else 0.0,
            "reversal_due": reversal_37a_due,
            "reversal_due_this_period": reversal_37a_due_now,
            "prior_reversed": prior_rev_37a,
            "prior_reclaimed": prior_rec_37a,
            "reclaim_eligible_now": reclaim_37a_due_now,
            "interest_estimate": interest_37a,
        },
        "ims": {"action": ims, "age_days": ims_age_days,
                "ageing_bucket": bucket,
                "communicated_date": _iso(communicated),
                "credit_note_pending_over_limit": cn_pending_over_limit},
        "table4_category": category,
        "table4_contribution": {
            row: {**h, "total": _heads_total(h)}
            for row, h in table4.items()},
        "table4_excluded_reason": excluded_reason,
        "decision": decision,
        "recommended_ims_action": (
            "reject" if state == "missing_in_2b" and not entry["in_books"]
            else "pending" if state in ("not_in_books",)
            else "accept" if state in ("eligible_to_claim", "credit_note")
            else None),
    })
    return out


# --------------------------------------------------------------------------
# Workspace evaluation: Table 4, IMS ageing, checklist, chases
# --------------------------------------------------------------------------

def _aggregate_table4(entries: List[Dict[str, Any]],
                      reported: Optional[Dict[str, Any]],
                      opening_reclaim: Optional[Dict[str, Any]]
                      ) -> Dict[str, Any]:
    rows: Dict[str, Dict[str, float]] = {r: _empty_heads()
                                         for r in TABLE4_ROWS}
    drilldown: Dict[str, List[Dict[str, Any]]] = {r: [] for r in TABLE4_ROWS}
    for e in entries:
        for row, contrib in e["table4_contribution"].items():
            heads = {h: contrib.get(h, 0.0) for h in HEADS}
            _add_heads(rows[row], heads)
            drilldown[row].append({
                "entry_id": e["id"], "supplier": e["supplier"],
                "invoice_no": e["invoice_no"], "doc_type": e["doc_type"],
                "state": e["state"], **heads,
                "total": _heads_total(heads)})
    for total_row, parts in (("4A", ("4A1", "4A2", "4A3", "4A4", "4A5")),
                             ("4B", ("4B1", "4B2"))):
        for part in parts:
            _add_heads(rows[total_row], rows[part])
            drilldown[total_row].extend(drilldown[part])
    for h in HEADS:
        rows["4C"][h] = _r2(rows["4A"][h] - rows["4B"][h])
    table4 = {r: {"label": TABLE4_LABELS[r], **rows[r],
                  "total": _heads_total(rows[r]),
                  "drilldown": drilldown[r]} for r in TABLE4_ROWS}
    variances = []
    if reported:
        for row, vals in reported.items():
            key = str(row).upper().replace("(", "").replace(")", "") \
                .replace(" ", "")
            if key not in rows:
                variances.append({"row": row, "error": "unknown Table 4 row"})
                continue
            if isinstance(vals, (int, float)):
                vals = {"total": vals}
            for head in HEADS + ("total",):
                if head not in (vals or {}):
                    continue
                computed = table4[key]["total"] if head == "total" \
                    else rows[key][head]
                diff = _r2(computed - (_f(vals[head]) or 0.0))
                if abs(diff) > 0.01:
                    variances.append({
                        "row": key, "head": head, "computed": computed,
                        "reported": _r2(_f(vals[head])),
                        "variance": diff,
                        "note": "computed minus reported; explain before "
                                "filing (portal auto-population is "
                                "authoritative)"})
    reclaim_check = None
    if opening_reclaim is not None:
        opening_total = _f(opening_reclaim.get("total")) \
            if isinstance(opening_reclaim, dict) \
            else _f(opening_reclaim)
        if opening_total is None and isinstance(opening_reclaim, dict):
            opening_total = _heads_total(_heads_from(opening_reclaim))
        available = _r2((opening_total or 0.0) + table4["4B2"]["total"])
        reclaim_check = {
            "opening_reversal_ledger_balance": _r2(opening_total),
            "current_4B2": table4["4B2"]["total"],
            "max_4D1_without_warning": available,
            "computed_4D1": table4["4D1"]["total"],
            "exceeds": table4["4D1"]["total"] > available + 0.01,
            "note": "4D(1) above opening reversal-ledger balance + "
                    "current 4B(2) draws a portal warning/block; "
                    "reconcile the Electronic Credit Reversal and "
                    "Re-claimed Statement",
        }
    excluded = [{"entry_id": e["id"], "supplier": e["supplier"],
                 "invoice_no": e["invoice_no"], "state": e["state"],
                 "itc_total": e["itc_total"],
                 "reason": e["table4_excluded_reason"]}
                for e in entries if e["table4_excluded_reason"]]
    return {"rows": table4, "variances": variances,
            "reclaim_ledger_check": reclaim_check,
            "excluded_from_table4": excluded}


def _ims_ageing(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    buckets = ("0-30", "31-60", "61-90", "91-180", ">180", "unknown_date")
    by_action: Dict[str, Dict[str, Any]] = {}
    by_bucket: Dict[str, Dict[str, Any]] = {
        b: {"items": 0, "itc_value": 0.0, "pending_items": 0,
            "pending_value": 0.0} for b in buckets}
    pending = []
    for e in entries:
        action = e["ims"]["action"]
        slot = by_action.setdefault(
            action, {"items": 0, "itc_value": 0.0,
                     "heads": _empty_heads()})
        slot["items"] += 1
        slot["itc_value"] = _r2(slot["itc_value"] + e["itc_total"])
        _add_heads(slot["heads"], e["heads"])
        b = by_bucket[e["ims"]["ageing_bucket"]]
        b["items"] += 1
        b["itc_value"] = _r2(b["itc_value"] + e["itc_total"])
        if action == "pending":
            b["pending_items"] += 1
            b["pending_value"] = _r2(b["pending_value"] + e["itc_total"])
            pending.append({
                "entry_id": e["id"], "supplier": e["supplier"],
                "supplier_gstin": e["supplier_gstin"],
                "invoice_no": e["invoice_no"],
                "doc_type": e["doc_type"], "itc_total": e["itc_total"],
                "age_days": e["ims"]["age_days"],
                "ageing_bucket": e["ims"]["ageing_bucket"],
                "sec16_4_deadline": e["sec16_4"]["deadline"],
                "days_to_16_4": e["sec16_4"]["days_remaining"],
                "decision": e.get("decision"),
                "action_needed": "human accept/reject decision in IMS; "
                                 "recompute GSTR-2B before filing 3B"})
    pending.sort(key=lambda p: -(p["age_days"] or 0))
    return {"by_action": by_action, "by_ageing_bucket": by_bucket,
            "pending_items": pending,
            "note": "No action in IMS = deemed accepted when draft "
                    "GSTR-2B generates (14th); pending/rejected stay "
                    "out of 2B/3B. Software records decisions only."}


def _chase_drafts(entries: List[Dict[str, Any]], client: str,
                  contacts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group supplier chases; human drafts only, contact-matched."""
    reasons: Dict[str, List[Dict[str, Any]]] = {}
    for e in entries:
        kind = None
        if e["state"] == "missing_in_2b":
            kind = "missing_in_2b"
        elif e["state"] in ("rule37a_reversal_due",
                            "rule37a_reversed_awaiting_supplier_3b"):
            kind = "supplier_gstr3b_not_furnished"
        elif e["state"] == "ims_rejected":
            kind = "ims_rejected_re_report"
        elif e["state"] == "ims_pending" and not e["in_books"]:
            kind = "ims_pending_unbooked"
        if kind:
            reasons.setdefault(
                (e["supplier_gstin"] or norm_name(e["supplier"])), []
            ).append({**e, "_chase_kind": kind})
    drafts = []
    for group in reasons.values():
        first = group[0]
        contact, candidate = match_contact(
            contacts, first["supplier"], gstin=first["supplier_gstin"]) \
            if contacts else (None, None)
        amount = _r2(sum(abs(e["itc_total"]) for e in group))
        refs = ", ".join(e["invoice_no"] for e in group[:6])
        kinds = sorted({e["_chase_kind"] for e in group})
        if "supplier_gstr3b_not_furnished" in kinds:
            ask = ("please furnish the corresponding GSTR-3B for the "
                   "period in which you reported these invoices in "
                   "GSTR-1/IFF, and confirm the filing date, so our "
                   "ITC is not reversed under Rule 37A")
        elif "ims_rejected_re_report" in kinds:
            ask = ("these records were rejected in IMS; if they are "
                   "genuine supplies to us, please re-report them via "
                   "GSTR-1A / amendment table so we can accept them")
        else:
            ask = ("please furnish/amend GSTR-1/IFF for the period and "
                   "confirm, so the invoices reflect in our GSTR-2B/IMS")
        drafts.append({
            "supplier": first["supplier"],
            "supplier_gstin": first["supplier_gstin"],
            "client": client, "kinds": kinds,
            "entry_ids": [e["id"] for e in group],
            "invoice_refs": refs, "itc_at_stake": amount,
            "contact": ({k: contact.get(k) for k in
                         ("id", "name", "email", "phone", "type", "gstin")}
                        if contact else None),
            "contact_match": "matched" if contact else "unmatched",
            "fuzzy_candidate": (
                {"id": candidate["contact"].get("id"),
                 "name": candidate["contact"].get("name"),
                 "similarity": candidate["similarity"]}
                if candidate else None),
            "draft": (f"Dear {first['supplier']}, invoice(s) {refs} "
                      f"block ITC of {_money(amount)} for {client}. "
                      f"Please {ask}. Thank you."),
            "human_approval_required": True,
            "stuck_money_row": {
                "client": client, "supplier": first["supplier"],
                "supplier_gstin": first["supplier_gstin"],
                "invoice_no": refs, "itc_amount": amount,
                "in_gstr_2b": False, "supplier_filed": False,
                "invoice_date": first["invoice_date"],
                "itc_blocked_reason": (
                    f"GST close chase ({', '.join(kinds)}): ITC of "
                    f"{_money(amount)} blocked for {client}."),
            },
        })
    return sorted(drafts, key=lambda d: -d["itc_at_stake"])


def _checklist(entries: List[Dict[str, Any]], table4: Dict[str, Any],
               ims: Dict[str, Any], inputs: Dict[str, Any],
               duplicates: int, data_issues: List[str]
               ) -> Dict[str, Any]:
    def has_flag(flag):
        return [e for e in entries if flag in e["flags"]]
    items = []

    def add(key, label, status, detail, weight=10):
        override = (inputs or {}).get(key)
        if isinstance(override, dict) and override.get("status") in (
                "done", "na", "pending"):
            status = override["status"]
            detail = override.get("note") or detail
        elif override in ("done", "na", "pending"):
            status = override
        items.append({"key": key, "label": label, "status": status,
                      "detail": detail, "weight": weight})

    add("purchase_register", "Purchase register imported for period",
        "done" if any(e["in_books"] for e in entries) else "pending",
        f"{sum(1 for e in entries if e['in_books'])} booked entries")
    add("gstr2b", "GSTR-2B / IMS records imported",
        "done" if any(e["in_gstr2b"] for e in entries) else "pending",
        f"{sum(1 for e in entries if e['in_gstr2b'])} entries in 2B/IMS")
    unknown_ims = [e for e in entries if e["ims"]["action"] == "unknown"]
    add("ims_decisions", "IMS accept/reject/pending decided",
        "pending" if unknown_ims or ims["pending_items"] else "done",
        f"{len(unknown_ims)} unknown, "
        f"{len(ims['pending_items'])} pending "
        f"({_money(_r2(sum(abs(p['itc_total']) for p in ims['pending_items'])))} ITC)")
    missing_pay = has_flag("payment_status_unknown") \
        + has_flag("payment_date_missing")
    add("payment_dates", "Supplier payment status/dates complete",
        "pending" if missing_pay else "done",
        f"{len(missing_pay)} entries missing payment status/date")
    rev37 = [e for e in entries if e["rule37"]["reversal_due"]]
    add("rule37", "Rule 37 180-day reversals identified",
        "done", f"{len(rev37)} reversal(s) due, "
        f"{_money(_r2(sum(e['rule37']['reversal_amount'] - e['rule37']['prior_reversed'] for e in rev37)))}")
    unknown_37a = has_flag("supplier_gstr3b_status_unknown")
    add("rule37a", "Rule 37A supplier GSTR-3B status checked",
        "pending" if unknown_37a else "done",
        f"{len(unknown_37a)} entries with unknown supplier 3B status")
    add("table4_variance", "Table 4 variance vs portal/books explained",
        "pending" if table4["variances"] else "done",
        f"{len(table4['variances'])} variance line(s)")
    cn = [e for e in entries if e["doc_type"] == "credit_note"]
    add("credit_notes", "Credit notes reviewed (availment extent)",
        "pending" if any(e["ims"]["credit_note_pending_over_limit"]
                         for e in cn) else "done",
        f"{len(cn)} credit note(s)")
    inelig = [e for e in entries
              if e["eligibility"] in PERMANENT_ELIGIBILITY + D2_ELIGIBILITY]
    add("ineligible", "Ineligible ITC (17(5)/42/43/16(4)/PoS) reviewed",
        "done", f"{len(inelig)} ineligible entr(ies)")
    add("duplicates", "Duplicates / data issues resolved",
        "pending" if duplicates or data_issues else "done",
        f"{duplicates} duplicate(s) skipped, "
        f"{len(data_issues)} data issue(s)")
    add("reclaim_ledger", "Reversal/reclaim ledger reconciled",
        "pending" if (table4["reclaim_ledger_check"]
                      and table4["reclaim_ledger_check"]["exceeds"])
        else "done",
        "4D(1) within opening balance + current 4B(2)"
        if table4["reclaim_ledger_check"] else
        "opening reversal-ledger balance not supplied")
    add("human_signoff", "CA/human sign-off before filing",
        "pending", "software never files; human confirms portal figures")

    applicable = [i for i in items if i["status"] != "na"]
    done_weight = sum(i["weight"] for i in applicable
                      if i["status"] == "done")
    total_weight = sum(i["weight"] for i in applicable) or 1
    score = round(100.0 * done_weight / total_weight, 1)

    blockers, warnings = [], []
    for e in entries:
        ref = f"{e['supplier']} {e['invoice_no']}"
        if e["state"] == "rule37a_reversal_due" \
                and "rule37a_reversal_overdue_interest_risk" in e["flags"]:
            blockers.append(f"{ref}: Rule 37A reversal past 30 Nov "
                            "furnishing deadline — interest risk")
        if e["state"] == "rule37_reversal_due" \
                and "rule37_reversal_overdue" in e["flags"]:
            blockers.append(f"{ref}: Rule 37 reversal overdue")
        if e["ims"]["credit_note_pending_over_limit"]:
            blockers.append(f"{ref}: credit note pending in IMS "
                            "beyond one tax period")
        if "sec16_4_deadline_near" in e["flags"]:
            warnings.append(f"{ref}: Sec 16(4) deadline "
                            f"{e['sec16_4']['deadline']} near")
        if "payment_status_unknown" in e["flags"]:
            warnings.append(f"{ref}: payment status unknown — Rule 37 "
                            "cannot be cleared")
        if "tax_head_split_missing" in e["flags"]:
            warnings.append(f"{ref}: IGST/CGST/SGST split missing")
    if table4["variances"]:
        blockers.append("Table 4 variance vs reported figures unexplained")
    if table4["reclaim_ledger_check"] \
            and table4["reclaim_ledger_check"]["exceeds"]:
        blockers.append("4D(1) reclaim exceeds reversal-ledger balance")
    if ims["pending_items"]:
        warnings.append(
            f"{len(ims['pending_items'])} IMS pending item(s), "
            f"{_money(_r2(sum(abs(p['itc_total']) for p in ims['pending_items'])))} ITC held out")
    status = "blocked" if blockers else \
        "ready" if score >= 90 else "review"
    return {"items": items, "readiness_score": score, "status": status,
            "blockers": blockers, "warnings": warnings}


def evaluate_workspace(workspace: Dict[str, Any], as_of: date,
                       contacts: Optional[List[Dict[str, Any]]] = None,
                       decisions: Optional[Dict[str, Dict[str, Any]]] = None,
                       policy: str = "following_tax_period",
                       interest_rate: float = DEFAULT_INTEREST_RATE
                       ) -> Dict[str, Any]:
    client = str(workspace.get("client") or "").strip()
    period = parse_period(workspace.get("period"))
    if not client or not period:
        raise ValueError("Workspace needs client and period (YYYY-MM)")
    entries, data_issues, seen = [], [], {}
    duplicates = 0
    for idx, raw in enumerate(workspace.get("entries") or []):
        entry, errors, warnings = normalise_entry(
            raw if isinstance(raw, dict) else {}, client, period)
        for w in warnings:
            data_issues.append(f"entry {idx + 1}: {w}")
        if entry is None:
            data_issues.append(f"entry {idx + 1}: {'; '.join(errors)}")
            continue
        if entry["_dedupe_key"] in seen:
            duplicates += 1
            data_issues.append(
                f"duplicate entry skipped: {entry['supplier']} "
                f"{entry['invoice_no']}")
            continue
        seen[entry["_dedupe_key"]] = entry["id"]
        entries.append(entry)
    decisions = decisions or {}
    # Decisions embedded in the dataset (demo/import) merge under
    # explicitly recorded decisions.
    for d in workspace.get("decisions") or []:
        if isinstance(d, dict) and d.get("entry_id"):
            decisions.setdefault(d["entry_id"], d)
    evaluated = [evaluate_entry(e, period, as_of, policy, interest_rate,
                                decisions.get(e["id"]))
                 for e in entries]
    table4 = _aggregate_table4(
        evaluated, workspace.get("reported_table4")
        or workspace.get("portal_table4"),
        workspace.get("opening_reclaim_balance"))
    ims = _ims_ageing(evaluated)
    checklist = _checklist(evaluated, table4, ims,
                           workspace.get("checklist_inputs") or {},
                           duplicates, data_issues)
    chases = _chase_drafts(evaluated, client, contacts or [])
    by_state: Dict[str, Dict[str, Any]] = {}
    for e in evaluated:
        slot = by_state.setdefault(e["state"], {"items": 0,
                                                "itc_value": 0.0})
        slot["items"] += 1
        slot["itc_value"] = _r2(slot["itc_value"] + e["itc_total"])
    summary = {
        "entries": len(evaluated), "duplicates_skipped": duplicates,
        "data_issues": len(data_issues), "by_state": by_state,
        "net_itc_4c": table4["rows"]["4C"]["total"],
        "reversal_4b2": table4["rows"]["4B2"]["total"],
        "reclaim_4d1": table4["rows"]["4D1"]["total"],
        "ims_pending_value": _r2(sum(abs(p["itc_total"]) for p in ims["pending_items"])),
        "rule37_reversal_due": _r2(sum(
            e["rule37"]["reversal_amount"] - e["rule37"]["prior_reversed"]
            for e in evaluated if e["rule37"]["reversal_due"])),
        "rule37a_reversal_due": _r2(sum(
            e["rule37a"]["reversal_amount"] - e["rule37a"]["prior_reversed"]
            for e in evaluated if e["rule37a"]["reversal_due"])),
        "interest_estimate_total": _r2(sum(
            (e["rule37"]["interest_estimate"] or {}).get("amount", 0)
            + (e["rule37a"]["interest_estimate"] or {}).get("amount", 0)
            for e in evaluated)),
        "readiness_score": checklist["readiness_score"],
        "close_status": checklist["status"],
    }
    return {
        "client": client,
        "client_gstin": workspace.get("client_gstin"),
        "period": period_str(period), "as_of": as_of.isoformat(),
        "entries": evaluated, "table4": table4, "ims_ageing": ims,
        "checklist": checklist, "supplier_chases": chases,
        "data_issues": data_issues, "summary": summary,
    }


def evaluate_dataset(dataset: Dict[str, Any],
                     as_of: Optional[date] = None,
                     contacts: Optional[List[Dict[str, Any]]] = None
                     ) -> Dict[str, Any]:
    """Stateless evaluation of {workspaces:[...]} or a single workspace."""
    as_of = as_of or _d((dataset or {}).get("as_of")) or date.today()
    policy = str((dataset or {}).get("rule37_reversal_period_policy")
                 or "following_tax_period")
    if policy not in ("following_tax_period", "expiry_month"):
        raise ValueError("rule37_reversal_period_policy must be "
                         "following_tax_period or expiry_month")
    rate = _f((dataset or {}).get("interest_rate_percent"))
    workspaces = (dataset or {}).get("workspaces")
    if workspaces is None:
        workspaces = [dataset]
    results = [evaluate_workspace(w, as_of, contacts, policy=policy,
                                  interest_rate=rate
                                  if rate is not None
                                  else DEFAULT_INTEREST_RATE)
               for w in workspaces if isinstance(w, dict)]
    return {
        "as_of": as_of.isoformat(), "workspaces": results,
        "summary": {
            "workspaces": len(results),
            "clients": sorted({r["client"] for r in results}),
            "periods": sorted({r["period"] for r in results}),
            "entries": sum(r["summary"]["entries"] for r in results),
            "net_itc_4c": _r2(sum(r["summary"]["net_itc_4c"]
                                  for r in results)),
            "blocked_workspaces": sum(
                1 for r in results
                if r["summary"]["close_status"] == "blocked"),
        },
        "assumptions": {
            "rule37_reversal_period_policy": policy,
            "interest": "ESTIMATE ONLY, simple interest at "
                        f"{rate if rate is not None else DEFAULT_INTEREST_RATE:g}% "
                        "p.a.; basis per entry; CA computes payable "
                        "Sec 50 interest",
            "screening_aid": "Verify IMS/GSTR-2B/Table 4 against the "
                             "portal before filing; software files "
                             "nothing and sends nothing",
        },
        "stuck_money_dataset": {
            "as_of": as_of.isoformat(),
            "gst_itc": [c["stuck_money_row"] for r in results
                        for c in r["supplier_chases"]],
        },
    }


# --------------------------------------------------------------------------
# Persistence (Phase 2-consistent: local JSON, provenance, dedupe)
# --------------------------------------------------------------------------

def empty_state() -> Dict[str, Any]:
    return {"version": 3, "workspaces": {}, "decisions": [],
            "imports": []}


def load_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    try:
        state_path = resolve_state_path(state_path)
        if Path(state_path).is_file():
            data = json.loads(Path(state_path).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                base = empty_state()
                base.update({k: data.get(k, base[k]) for k in base})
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


def _workspace_key(client: str, period: Any) -> str:
    return f"{norm_name(client)}|{period_str(parse_period(period))}"


def preview_import(dataset: Dict[str, Any]) -> Dict[str, Any]:
    """Validate a dataset without storing (Phase 2 preview pattern)."""
    result = evaluate_dataset(dataset)
    return {"preview": True, "summary": result["summary"],
            "workspaces": [{"client": r["client"], "period": r["period"],
                            "summary": r["summary"],
                            "data_issues": r["data_issues"]}
                           for r in result["workspaces"]],
            "assumptions": result["assumptions"]}


def commit_import(dataset: Dict[str, Any], filename: str = "dataset.json",
                  state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    """Store workspaces/entries with provenance; re-import dedupes."""
    workspaces = (dataset or {}).get("workspaces") or [dataset]
    state = load_state(state_path)
    import_id = "imp3_" + secrets.token_hex(6)
    now = int(time.time())
    added = duplicates = errors = 0
    touched = []
    for ws in workspaces:
        if not isinstance(ws, dict):
            errors += 1
            continue
        client = str(ws.get("client") or "").strip()
        period = parse_period(ws.get("period"))
        if not client or not period:
            errors += 1
            continue
        key = _workspace_key(client, ws.get("period"))
        stored = state["workspaces"].setdefault(key, {
            "client": client, "client_gstin": ws.get("client_gstin"),
            "period": period_str(period), "entries": [],
            "checklist_inputs": {}, "reported_table4": None,
            "opening_reclaim_balance": None})
        for field in ("client_gstin", "reported_table4",
                      "opening_reclaim_balance"):
            if ws.get(field) is not None:
                stored[field] = ws[field]
        if isinstance(ws.get("checklist_inputs"), dict):
            stored["checklist_inputs"].update(ws["checklist_inputs"])
        existing = {e.get("_dedupe_key") for e in stored["entries"]}
        for idx, raw in enumerate(ws.get("entries") or []):
            entry, errs, _warn = normalise_entry(
                raw if isinstance(raw, dict) else {}, client, period)
            if entry is None:
                errors += 1
                continue
            if entry["_dedupe_key"] in existing:
                duplicates += 1
                continue
            entry["provenance"] = {
                "file": filename, "kind": "gst_close_dataset",
                "row": idx + 1, "import_id": import_id,
                "imported_at": now}
            stored["entries"].append(entry)
            existing.add(entry["_dedupe_key"])
            added += 1
        for d in ws.get("decisions") or []:
            if isinstance(d, dict) and d.get("entry_id"):
                _record_decision(state, {**d, "client": client,
                                         "period": period_str(period)})
        touched.append({"client": client, "period": period_str(period),
                        "entries_stored": len(stored["entries"])})
    record = {"import_id": import_id, "filename": filename,
              "added": added, "duplicates_skipped": duplicates,
              "errors": errors, "imported_at": now,
              "workspaces": touched}
    state["imports"].append(record)
    save_state(state, state_path)
    return record


def _record_decision(state: Dict[str, Any],
                     decision: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(decision.get("decision") or "").strip().lower()
    if kind not in DECISIONS:
        raise ValueError(f"Invalid decision '{kind}'. "
                         f"Allowed: {', '.join(DECISIONS)}")
    entry_id = str(decision.get("entry_id") or "").strip()
    if not entry_id:
        raise ValueError("entry_id is required")
    if kind == "reject" and not str(decision.get("note") or "").strip():
        raise ValueError("A reject decision needs a note (IMS rejection "
                         "removes ITC; record why)")
    record = {
        "id": "dec_" + secrets.token_hex(6), "entry_id": entry_id,
        "client": str(decision.get("client") or "").strip() or None,
        "period": period_str(parse_period(decision.get("period"))),
        "decision": kind,
        "ims_action_to_take": str(
            decision.get("ims_action_to_take") or "").strip().lower()
        or (kind if kind in ("accept", "reject", "pending") else None),
        "note": str(decision.get("note") or "").strip() or None,
        "decided_by": str(decision.get("decided_by") or "").strip()
        or None,
        "decided_at": int(time.time()),
        "portal_action_done": bool(decision.get("portal_action_done")),
        "note_portal": "Decision recorded only; IMS/portal action is "
                       "human and must be followed by GSTR-2B recompute",
    }
    state["decisions"].append(record)
    return record


def record_decision(decision: Dict[str, Any],
                    state_path: Path = DEFAULT_STATE_PATH
                    ) -> Dict[str, Any]:
    state = load_state(state_path)
    record = _record_decision(state, decision)
    save_state(state, state_path)
    return record


def update_checklist(client: str, period: Any,
                     checklist_inputs: Dict[str, Any],
                     state_path: Path = DEFAULT_STATE_PATH
                     ) -> Dict[str, Any]:
    state = load_state(state_path)
    key = _workspace_key(client, period)
    if key not in state["workspaces"]:
        raise ValueError(f"Workspace not found: {client} {period}")
    state["workspaces"][key].setdefault("checklist_inputs", {}).update(
        checklist_inputs or {})
    save_state(state, state_path)
    return {"client": client, "period": period_str(parse_period(period)),
            "checklist_inputs":
            state["workspaces"][key]["checklist_inputs"]}


def list_workspaces(state_path: Path = DEFAULT_STATE_PATH
                    ) -> List[Dict[str, Any]]:
    state = load_state(state_path)
    return [{"client": w["client"], "client_gstin": w.get("client_gstin"),
             "period": w["period"], "entries": len(w["entries"])}
            for w in sorted(state["workspaces"].values(),
                            key=lambda w: (w["client"], w["period"]))]


def evaluate_stored(client: Optional[str] = None, period: Any = None,
                    as_of: Optional[date] = None,
                    state_path: Path = DEFAULT_STATE_PATH,
                    contacts: Optional[List[Dict[str, Any]]] = None,
                    phase2_state_path: Optional[Path] = None
                    ) -> Dict[str, Any]:
    state = load_state(state_path)
    if contacts is None:
        try:
            contacts = _load_phase2_state(
                phase2_state_path)["contacts"] \
                if phase2_state_path else _load_phase2_state()["contacts"]
        except Exception:
            contacts = []
    selected = [w for w in state["workspaces"].values()
                if (not client or norm_name(w["client"])
                    == norm_name(client))
                and (not period or w["period"]
                     == period_str(parse_period(period)))]
    decisions = {}
    for d in state["decisions"]:  # latest wins per entry
        decisions[d["entry_id"]] = d
    as_of = as_of or date.today()
    results = []
    for ws in selected:
        # Stored entries are already normalised; feed facts back
        # through evaluate_workspace via a raw-shaped view.
        raw_ws = {**ws, "entries": [_stored_to_raw(e)
                                    for e in ws["entries"]]}
        results.append(evaluate_workspace(
            raw_ws, as_of, contacts, decisions=decisions))
    return {"as_of": as_of.isoformat(), "workspaces": results,
            "decisions": state["decisions"],
            "imports": state["imports"][-20:],
            "summary": {"workspaces": len(results),
                        "entries": sum(r["summary"]["entries"]
                                       for r in results),
                        "net_itc_4c": _r2(sum(
                            r["summary"]["net_itc_4c"] for r in results))}}


def _stored_to_raw(entry: Dict[str, Any]) -> Dict[str, Any]:
    raw = {k: v for k, v in entry.items()
           if k not in ("heads", "itc_total", "_dedupe_key")}
    raw.update(entry.get("heads") or {})
    if entry["doc_type"] == "credit_note":
        # normalise_entry flips credit-note signs; stored heads are
        # already signed, so pass magnitudes back in.
        for h in HEADS:
            raw[h] = abs(raw.get(h) or 0.0)
        if raw.get("taxable_value"):
            raw["taxable_value"] = abs(raw["taxable_value"])
        if raw.get("invoice_value"):
            raw["invoice_value"] = abs(raw["invoice_value"])
    return raw


# --------------------------------------------------------------------------
# Phase 2 adapter: imported purchases + GSTR-2B + payables + contacts
# --------------------------------------------------------------------------

def dataset_from_phase2(client: Optional[str] = None,
                        period: Any = None,
                        phase2_state: Optional[Dict[str, Any]] = None,
                        phase2_state_path: Optional[Path] = None
                        ) -> Dict[str, Any]:
    """Build a Phase 3 dataset from Phase 2 imported collections.

    Phase 2 rows carry ITC totals without IGST/CGST/SGST split, so
    adapted entries land in `unallocated` with a data-issue flag until
    a head-wise register is imported. Payment facts come from matched
    payables where available; otherwise payment status is unknown.
    """
    state = phase2_state if phase2_state is not None else \
        _load_phase2_state(phase2_state_path) if phase2_state_path \
        else _load_phase2_state()
    data = state.get("data") or {}
    purchases = data.get("purchases") or []
    two_b = data.get("gstr2b") or []
    payables = data.get("payables") or []

    def match(rows, row):
        for cand in rows:
            if norm_name(cand.get("client")) != norm_name(row.get("client")):
                continue
            same_party = (row.get("supplier_gstin")
                          and cand.get("supplier_gstin")
                          == row["supplier_gstin"]) or \
                norm_name(cand.get("supplier")) == norm_name(
                    row.get("supplier"))
            if same_party and norm_ref(cand.get("invoice_no")) == \
                    norm_ref(row.get("invoice_no")):
                return cand
        return None

    workspaces: Dict[str, Dict[str, Any]] = {}

    def workspace_for(client_name, per):
        key = _workspace_key(client_name, period_str(per))
        return workspaces.setdefault(key, {
            "client": client_name, "period": period_str(per),
            "entries": []})

    seen_2b = set()
    for purchase in purchases:
        if client and norm_name(purchase.get("client")) != norm_name(client):
            continue
        match_2b = match(two_b, purchase)
        if match_2b:
            seen_2b.add(id(match_2b))
        inv_date = _d(purchase.get("invoice_date"))
        per = parse_period(period) or parse_period(
            (match_2b or {}).get("period")) or period_of(inv_date) \
            or period_of(date.today())
        payable = None
        for cand in payables:
            if norm_name(cand.get("client")) == norm_name(
                    purchase.get("client")) and norm_ref(
                    cand.get("invoice_no")) == norm_ref(
                    purchase.get("invoice_no")):
                payable = cand
                break
        entry = {
            "supplier": purchase.get("supplier"),
            "supplier_gstin": purchase.get("supplier_gstin"),
            "invoice_no": purchase.get("invoice_no"),
            "invoice_date": purchase.get("invoice_date"),
            "taxable_value": purchase.get("taxable_amount"),
            "itc_amount": purchase.get("itc_amount"),
            "invoice_value": purchase.get("invoice_value"),
            "in_books": True,
            "in_gstr2b": bool(match_2b) if two_b else None,
            "itc_available": (match_2b or {}).get("itc_available"),
            "claim_period": period_str(per) if match_2b else None,
            "source_period": period_str(parse_period(
                (match_2b or {}).get("period")) or per),
            "ims_action": "no_action" if match_2b else "unknown",
            "supplier_gstr1_filed": bool(match_2b) if two_b else None,
            "provenance": purchase.get("provenance"),
        }
        if payable and (payable.get("amount_paid") or 0) > 0:
            entry["payments"] = [{
                "date": payable.get("payment_date"),
                "amount": payable["amount_paid"],
                "reference": "phase2 payables import"}]
        workspace_for(purchase.get("client") or "Unknown client",
                      per)["entries"].append(entry)
    for row in two_b:  # in 2B but not booked
        if id(row) in seen_2b:
            continue
        if client and norm_name(row.get("client")) != norm_name(client):
            continue
        per = parse_period(period) or parse_period(row.get("period")) \
            or period_of(_d(row.get("invoice_date"))) \
            or period_of(date.today())
        doc_type = {"isd": "isd", "impg": "import_goods"}.get(
            str(row.get("doc_type") or ""), "invoice")
        if str(row.get("doc_type") or "").endswith("-C"):
            doc_type = "credit_note"
        workspace_for(row.get("client") or "Unknown client",
                      per)["entries"].append({
            "supplier": row.get("supplier"),
            "supplier_gstin": row.get("supplier_gstin"),
            "invoice_no": row.get("invoice_no"),
            "doc_type": doc_type,
            "invoice_date": row.get("invoice_date"),
            "taxable_value": abs(row.get("taxable_amount") or 0),
            "itc_amount": abs(row.get("itc_amount") or 0),
            "invoice_value": row.get("invoice_value"),
            "in_books": False, "in_gstr2b": True,
            "itc_available": row.get("itc_available"),
            "claim_period": period_str(per),
            "source_period": period_str(parse_period(row.get("period"))
                                        or per),
            "ims_action": "no_action",
            "supplier_gstr1_filed": True,
            "provenance": row.get("provenance"),
        })
    return {"workspaces": list(workspaces.values()),
            "adapter_note": "Phase 2 rows have no IGST/CGST/SGST split "
                            "or payment dates unless payables matched; "
                            "flags surface both gaps"}


def load_demo(state_path: Path = DEFAULT_STATE_PATH,
              as_of: Optional[date] = None) -> Dict[str, Any]:
    fixture = WORKSPACE_ROOT / "sample_data" / "phase3" \
        / "gst_close_demo.json"
    dataset = json.loads(fixture.read_text(encoding="utf-8"))
    record = commit_import(dataset, filename=fixture.name,
                           state_path=state_path)
    result = evaluate_stored(as_of=as_of or _d(dataset.get("as_of")),
                             state_path=state_path, contacts=[])
    return {"demo": True, "synthetic": True,
            "label": "Synthetic Phase 3 GST close demo (invented "
                     "names/GSTINs/amounts), as of 21 Dec 2026",
            "import": record, **result}


# --------------------------------------------------------------------------
# Exports
# --------------------------------------------------------------------------

def _csv(rows: List[List[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerows(rows)
    return buf.getvalue()


def export_pack(result: Dict[str, Any], what: str = "register"
                ) -> Tuple[str, str]:
    """Return (filename, csv_text) for a workspace/dataset result."""
    workspaces = result.get("workspaces") or [result]
    what = str(what or "register").lower()
    if what == "register":
        rows = [["Client", "Period", "Supplier", "Supplier GSTIN",
                 "Invoice", "Doc type", "Invoice date", "State",
                 "IGST", "CGST", "SGST", "Cess", "Unallocated",
                 "ITC total", "Invoice value", "Paid total",
                 "Unpaid now", "180-day deadline", "Days to 180",
                 "Rule37 reversal", "Rule37A reversal",
                 "Reclaim now", "IMS action", "IMS age days",
                 "16(4) deadline", "Next action", "Flags"]]
        for ws in workspaces:
            for e in ws["entries"]:
                rows.append([
                    ws["client"], ws["period"], e["supplier"],
                    e["supplier_gstin"] or "", e["invoice_no"],
                    e["doc_type"], e["invoice_date"] or "", e["state"],
                    e["heads"]["igst"], e["heads"]["cgst"],
                    e["heads"]["sgst"], e["heads"]["cess"],
                    e["heads"]["unallocated"], e["itc_total"],
                    e["invoice_value"] or "",
                    e["rule37"]["paid_total"],
                    e["rule37"]["unpaid_now"]
                    if e["rule37"]["unpaid_now"] is not None else "",
                    e["rule37"]["deadline_180"] or "",
                    e["rule37"]["days_to_180"]
                    if e["rule37"]["days_to_180"] is not None else "",
                    e["rule37"]["reversal_amount"]
                    if e["rule37"]["reversal_due"] else 0,
                    e["rule37a"]["reversal_amount"]
                    if e["rule37a"]["reversal_due"] else 0,
                    _r2(e["rule37"]["reclaim_eligible_now"]
                        + e["rule37a"]["reclaim_eligible_now"]),
                    e["ims"]["action"], e["ims"]["age_days"]
                    if e["ims"]["age_days"] is not None else "",
                    e["sec16_4"]["deadline"] or "", e["next_action"],
                    ";".join(e["flags"])])
        return "gst_itc_lifecycle_register.csv", _csv(rows)
    if what == "table4":
        rows = [["Client", "Period", "Row", "Label", "IGST", "CGST",
                 "SGST", "Cess", "Unallocated", "Total"]]
        for ws in workspaces:
            for row in TABLE4_ROWS:
                r = ws["table4"]["rows"][row]
                rows.append([ws["client"], ws["period"], row, r["label"],
                             r["igst"], r["cgst"], r["sgst"], r["cess"],
                             r["unallocated"], r["total"]])
        return "gstr3b_table4_readiness.csv", _csv(rows)
    if what == "ims":
        rows = [["Client", "Period", "Supplier", "Invoice", "Doc type",
                 "IMS action", "Age days", "Ageing bucket", "ITC total",
                 "16(4) deadline", "Decision", "State"]]
        for ws in workspaces:
            for e in ws["entries"]:
                rows.append([ws["client"], ws["period"], e["supplier"],
                             e["invoice_no"], e["doc_type"],
                             e["ims"]["action"], e["ims"]["age_days"]
                             if e["ims"]["age_days"] is not None else "",
                             e["ims"]["ageing_bucket"], e["itc_total"],
                             e["sec16_4"]["deadline"] or "",
                             (e.get("decision") or {}).get("decision", ""),
                             e["state"]])
        return "ims_ageing.csv", _csv(rows)
    if what == "chases":
        rows = [["Client", "Supplier", "Supplier GSTIN", "Kinds",
                 "Invoices", "ITC at stake", "Contact match",
                 "Contact email", "Contact phone",
                 "Draft (human approval required)"]]
        for ws in workspaces:
            for c in ws["supplier_chases"]:
                contact = c.get("contact") or {}
                rows.append([ws["client"], c["supplier"],
                             c["supplier_gstin"] or "",
                             ";".join(c["kinds"]), c["invoice_refs"],
                             c["itc_at_stake"], c["contact_match"],
                             contact.get("email") or "",
                             contact.get("phone") or "", c["draft"]])
        return "supplier_chase_drafts.csv", _csv(rows)
    if what == "checklist":
        rows = [["Client", "Period", "Item", "Status", "Detail",
                 "Readiness score", "Close status"]]
        for ws in workspaces:
            for item in ws["checklist"]["items"]:
                rows.append([ws["client"], ws["period"], item["label"],
                             item["status"], item["detail"],
                             ws["checklist"]["readiness_score"],
                             ws["checklist"]["status"]])
        return "gst_close_checklist.csv", _csv(rows)
    raise ValueError(f"Unknown export '{what}'. Allowed: register, "
                     "table4, ims, chases, checklist, json")
