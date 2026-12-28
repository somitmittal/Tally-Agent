#!/usr/bin/env python3
"""
Phase 4 of the TallyBridge accounting ecosystem: income-tax / TDS desk.

Client + financial-year workspace covering:
  - TDS receivable lifecycle (books vs Form 26AS / AIS / Form 16A),
    deductor correction tracking with human-approved chase drafts.
  - AIS/TIS feedback evidence desk (drafts and status only; the
    taxpayer submits feedback on the portal themselves).
  - TDS payable ageing as deductor: deposit due dates, challan
    mapping, quarterly statement readiness, PAN / lower-deduction
    certificate checks, Form 16/16A issuance tracking, and clearly
    labelled interest (Sec 201 / new-Act equivalent) and late-fee
    (Sec 234E / equivalent) screening estimates.
  - Advance-tax planner: instalment schedule, shortfall, next due
    date and Sec 234B/234C screening estimates with assumptions.

Transition: sums paid/credited on/before 31 Mar 2026 are governed by
the Income-tax Act, 1961; from 1 Apr 2026 (tax year 2026-27) the
Income-tax Act, 2025 applies, with renumbered forms (24Q->138,
26Q->140, 27EQ->143, 27Q->144, Form 16->130, 16A->131) and sections
(234B->424, 234C->425, 234E->427, 197->395). Dates/rates below are
configurable defaults verified against Income Tax Department /
TRACES sources on 21 Dec 2026 (see Phase 4 report). Screening aid
only, not tax advice: a CA must confirm the applicable Act, section
mapping, rates and portal position before acting. Nothing is filed,
submitted or sent by this software.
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
    parse_amount,
    parse_date,
)

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = Path(
    os.environ.get("TALLYBRIDGE_PHASE4_STATE")
    or (WORKSPACE_ROOT / ".phase4_state.json"))

# Configurable rule defaults (verified 21 Dec 2026; see report).
RULES = {
    "deposit_due_day": 7,               # 7th of following month
    "march_deposit_due": (4, 30),       # non-government, March TDS
    "march_deposit_due_govt": (4, 7),   # government deductor by challan
    "challan_cum_statement_days": 30,   # 194-IA/IB/M/S type cases
    "quarter_return_due": {"Q1": (7, 31), "Q2": (10, 31),
                           "Q3": (1, 31), "Q4": (5, 31)},
    "cert_days_after_statement_due": 15,
    "form16_due": (6, 15),              # 15 June after the FY
    "interest_non_deduction_pct": 1.0,  # per month/part, Sec 201(1A)
    "interest_non_deposit_pct": 1.5,    # per month/part, Sec 201(1A)
    "late_fee_per_day": 200.0,          # Sec 234E, capped at tax
    "advance_instalments": [            # (month, day, cumulative %)
        (6, 15, 15.0), (9, 15, 45.0), (12, 15, 75.0), (3, 15, 100.0)],
    "advance_safe_harbour": [12.0, 36.0],  # 234C proviso Q1/Q2
    "advance_interest_pct": 1.0,        # per month, 234B/234C
    "advance_threshold": 10000.0,
}
FORM_MAP_NEW = {"24Q": "138", "26Q": "140", "27EQ": "143", "27Q": "144",
                "16": "130", "16A": "131", "26QB": "141"}
SECTION_MAP_NEW = {"234B": "424", "234C": "425", "234E": "427",
                   "197": "395", "201": "398"}
CORRECTION_TYPES = ("pan", "tan", "amount", "section", "quarter",
                    "challan", "deductee_add", "deductee_modify",
                    "personal_info", "other")
CORRECTION_STATUSES = ("not_requested", "requested", "acknowledged",
                       "filed_by_deductor", "processed", "reflected",
                       "rejected", "closed")
AIS_CATEGORIES = ("correct", "not_fully_correct", "duplicate",
                  "other_pan_year", "not_taxable", "denied",
                  "transfer_not_sale", "already_offered", "missing",
                  "unknown")
AIS_FEEDBACK_STATUSES = ("not_started", "draft", "submitted_by_human",
                         "accepted", "rejected", "pending_source")
PAN_RE = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
TAN_RE = re.compile(r"^[A-Z]{4}\d{5}[A-Z]$")


# --------------------------------------------------------------------------
# FY / date helpers
# --------------------------------------------------------------------------

def _f(val: Any) -> Optional[float]:
    return parse_amount(val)


def _d(val: Any) -> Optional[date]:
    return parse_date(val)


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _r2(val: Optional[float]) -> float:
    return round(float(val or 0.0), 2)


def parse_fy(val: Any) -> Optional[int]:
    """Return FY start year from '2026-27', 'FY2026-27', 2026, date."""
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)) and 2000 <= int(val) <= 2100:
        return int(val)
    s = str(val).strip().upper().replace("FY", "").replace("TY", "").strip()
    m = re.match(r"^(\d{4})\s*[-/]\s*(\d{2,4})$", s)
    if m:
        return int(m.group(1))
    if re.match(r"^\d{4}$", s):
        return int(s)
    d = _d(val)
    if d:
        return d.year if d.month >= 4 else d.year - 1
    return None


def fy_label(start: Optional[int]) -> Optional[str]:
    return f"{start}-{str(start + 1)[-2:]}" if start else None


def ay_label(start: Optional[int]) -> Optional[str]:
    return fy_label(start + 1) if start else None


def act_regime(fy_start: Optional[int]) -> Dict[str, Any]:
    """Which Act governs a financial/tax year (transition 1 Apr 2026)."""
    if fy_start is not None and fy_start >= 2026:
        return {"act": "Income-tax Act, 2025", "year_term": "Tax Year",
                "forms": dict(FORM_MAP_NEW),
                "sections": dict(SECTION_MAP_NEW),
                "note": "Tax year 2026-27 onwards: 2025 Act applies; "
                        "quote Sec 392/393 table items and renumbered "
                        "forms. Confirm section mapping with CA."}
    return {"act": "Income-tax Act, 1961", "year_term": "Financial Year",
            "forms": {k: k for k in FORM_MAP_NEW},
            "sections": {k: k for k in SECTION_MAP_NEW},
            "note": "FY 2025-26 and earlier: 1961 Act applies even if "
                    "deposit/correction happens after 1 Apr 2026."}


def quarter_of(d: Optional[date]) -> Optional[str]:
    if not d:
        return None
    return {4: "Q1", 5: "Q1", 6: "Q1", 7: "Q2", 8: "Q2", 9: "Q2",
            10: "Q3", 11: "Q3", 12: "Q3", 1: "Q4", 2: "Q4", 3: "Q4"}[d.month]


def quarter_end(fy_start: int, quarter: str) -> date:
    return {"Q1": date(fy_start, 6, 30), "Q2": date(fy_start, 9, 30),
            "Q3": date(fy_start, 12, 31),
            "Q4": date(fy_start + 1, 3, 31)}[quarter]


def return_due_date(fy_start: int, quarter: str,
                    rules: Optional[Dict] = None) -> date:
    month, day = (rules or RULES)["quarter_return_due"][quarter]
    year = fy_start if month >= 4 else fy_start + 1
    if quarter == "Q4":
        year = fy_start + 1
    return date(year, month, day)


def deposit_due_date(deduction: Optional[date], government: bool = False,
                     challan_cum_statement: bool = False,
                     rules: Optional[Dict] = None) -> Optional[date]:
    if not deduction:
        return None
    r = rules or RULES
    if challan_cum_statement:
        # 30 days from end of deduction month.
        if deduction.month == 12:
            month_end = date(deduction.year, 12, 31)
        else:
            month_end = date(deduction.year, deduction.month + 1, 1) \
                - timedelta(days=1)
        return month_end + timedelta(
            days=int(r["challan_cum_statement_days"]))
    if deduction.month == 3:
        month, day = (r["march_deposit_due_govt"] if government
                      else r["march_deposit_due"])
        return date(deduction.year, month, day)
    year = deduction.year + (1 if deduction.month == 12 else 0)
    month = 1 if deduction.month == 12 else deduction.month + 1
    return date(year, month, int(r["deposit_due_day"]))


def certificate_due_date(fy_start: int, quarter: Optional[str],
                         salary: bool = False,
                         rules: Optional[Dict] = None) -> date:
    r = rules or RULES
    if salary or not quarter:
        month, day = r["form16_due"]
        return date(fy_start + 1, month, day)
    return return_due_date(fy_start, quarter, r) + timedelta(
        days=int(r["cert_days_after_statement_due"]))


def months_part(start: Optional[date], end: Optional[date]) -> int:
    """Whole calendar months or part thereof between two dates."""
    if not start or not end or end <= start:
        return 0
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day > start.day:
        months += 1
    return max(months, 1)


def interest_estimate(amount: float, start: Optional[date],
                      end: Optional[date], pct_per_month: float) -> Dict:
    months = months_part(start, end)
    return {"amount": _r2(amount), "from": _iso(start), "to": _iso(end),
            "months_or_part": months, "rate_pct_per_month": pct_per_month,
            "interest": _r2(amount * pct_per_month / 100.0 * months)}


def late_fee_estimate(due: Optional[date], filed: Optional[date],
                      tax_in_statement: float,
                      rules: Optional[Dict] = None) -> Dict:
    r = rules or RULES
    days = max((filed - due).days, 0) if due and filed else 0
    uncapped = days * float(r["late_fee_per_day"])
    return {"due_date": _iso(due), "filed_date": _iso(filed),
            "days_late": days, "per_day": float(r["late_fee_per_day"]),
            "uncapped": _r2(uncapped), "cap_tax": _r2(tax_in_statement),
            "fee": _r2(min(uncapped, max(tax_in_statement, 0.0)))}


# --------------------------------------------------------------------------
# Advance tax
# --------------------------------------------------------------------------

def advance_tax_schedule(fy_start: int, estimated_liability: float,
                         tds_tcs_credit: float = 0.0,
                         payments: Optional[List[Dict]] = None,
                         presumptive: bool = False,
                         as_of: Optional[date] = None,
                         rules: Optional[Dict] = None) -> Dict[str, Any]:
    """Instalment schedule + 234B/234C screening estimate.

    Liability and credits are user inputs; this does not compute tax.
    234C: 1%/month for 3 months on instalment shortfall (1 month for
    March), with 12%/36% safe harbour for Jun/Sep. 234B: 1%/month
    from 1 Apr if advance paid by 31 Mar < 90% of assessed tax
    (here: estimated liability net of TDS/TCS credit).
    """
    r = rules or RULES
    as_of = as_of or date.today()
    net = max(_r2(estimated_liability) - _r2(tds_tcs_credit), 0.0)
    pays = []
    for p in payments or []:
        d, amt = _d(p.get("date")), _f(p.get("amount"))
        if d and amt:
            pays.append({"date": d, "amount": _r2(amt),
                         "challan": p.get("challan")})
    pays.sort(key=lambda p: p["date"])
    below_threshold = net < float(r["advance_threshold"])
    instalments = []
    if presumptive:
        specs = [(3, 15, 100.0)]
    else:
        specs = list(r["advance_instalments"])
    total_234c = 0.0
    for idx, (month, day, cum_pct) in enumerate(specs):
        year = fy_start if month >= 4 else fy_start + 1
        due = date(year, month, day)
        required_cum = _r2(net * cum_pct / 100.0)
        paid_by_due = _r2(sum(p["amount"] for p in pays
                              if p["date"] <= due))
        shortfall = max(_r2(required_cum - paid_by_due), 0.0)
        safe = None
        interest = 0.0
        months = 1 if month == 3 else 3
        if not presumptive and idx < len(r["advance_safe_harbour"]):
            safe_pct = float(r["advance_safe_harbour"][idx])
            safe = {"pct": safe_pct,
                    "met": paid_by_due >= _r2(net * safe_pct / 100.0)}
        if shortfall > 0 and due < as_of and not below_threshold:
            if not (safe and safe["met"]):
                interest = _r2(shortfall
                               * float(r["advance_interest_pct"]) / 100.0
                               * months)
        total_234c = _r2(total_234c + interest)
        instalments.append({
            "instalment": idx + 1, "due_date": _iso(due),
            "cumulative_pct": cum_pct, "required_cumulative": required_cum,
            "paid_by_due": paid_by_due, "shortfall": shortfall,
            "safe_harbour": safe, "interest_234c_estimate": interest,
            "interest_months": months if interest else 0,
            "status": ("paid" if shortfall == 0 else
                       "overdue" if due < as_of else "upcoming"),
        })
    paid_total = _r2(sum(p["amount"] for p in pays))
    paid_by_mar31 = _r2(sum(p["amount"] for p in pays
                            if p["date"] <= date(fy_start + 1, 3, 31)))
    next_due = next((i for i in instalments
                     if i["shortfall"] > 0
                     and _d(i["due_date"]) >= as_of), None)
    overdue = [i for i in instalments if i["status"] == "overdue"]
    interest_234b = {"applicable": False, "interest": 0.0,
                     "months_or_part": 0,
                     "basis": "Advance paid by 31 Mar vs 90% of "
                              "estimated net liability (screening)."}
    if (not below_threshold and as_of > date(fy_start + 1, 3, 31)
            and paid_by_mar31 < _r2(net * 0.9)):
        est = interest_estimate(max(net - paid_total, 0.0),
                                date(fy_start + 1, 4, 1), as_of,
                                float(r["advance_interest_pct"]))
        interest_234b = {"applicable": True, **est,
                         "basis": interest_234b["basis"]}
    return {
        "fy": fy_label(fy_start), "estimated_liability": _r2(estimated_liability),
        "tds_tcs_credit": _r2(tds_tcs_credit), "net_payable": net,
        "below_threshold": below_threshold,
        "threshold": float(r["advance_threshold"]),
        "presumptive_single_instalment": presumptive,
        "payments": [{"date": _iso(p["date"]), "amount": p["amount"],
                      "challan": p.get("challan")} for p in pays],
        "paid_total": paid_total, "paid_by_31_mar": paid_by_mar31,
        "balance": _r2(max(net - paid_total, 0.0)),
        "instalments": instalments, "next_due": next_due,
        "overdue_instalments": len(overdue),
        "interest_234c_estimate": total_234c,
        "interest_234b_estimate": interest_234b,
        "assumptions": [
            "Liability/TDS credit are user inputs; tax is not computed.",
            "234C screening: 1%/month x 3 months (Mar: 1 month) on "
            "instalment shortfall; 12%/36% safe harbour Jun/Sep; "
            "dividend/capital-gains exceptions not modelled.",
            "234B screening only after 31 Mar when paid < 90%.",
            "Verify dates if due date is a bank holiday (Sec 10, "
            "General Clauses Act) and CA judgement."],
    }


# --------------------------------------------------------------------------
# Workspace evaluation
# --------------------------------------------------------------------------

def _sig(*parts: Any) -> str:
    raw = "|".join(str(p or "").strip().upper() for p in parts)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _clean_id(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(val or "").upper())


def _age_bucket(days: Optional[int]) -> str:
    if days is None:
        return "unknown"
    if days <= 30:
        return "0-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    if days <= 180:
        return "91-180"
    return ">180"


def _contact_for(name: str, tan: str, contacts: List[Dict]) -> Dict:
    if not contacts:
        return {"status": "no_contacts", "contact": None, "candidates": []}
    exact, fuzzy = match_contact(contacts, name, tan=tan or None)
    if exact:
        return {"status": "matched", "contact": exact, "candidates": []}
    if fuzzy:
        return {"status": "fuzzy_candidate", "contact": None,
                "candidates": [fuzzy.get("contact") or {}]}
    return {"status": "unmatched", "contact": None, "candidates": []}


def _chase_draft(client: str, fy: str, rec: Dict, variance: float,
                 state: str) -> str:
    return (
        f"Dear {rec.get('deductor') or 'Sir/Madam'},\n\n"
        f"Re: TDS credit mismatch — {client}, FY {fy}, "
        f"{rec.get('quarter') or ''} (TAN {rec.get('deductor_tan') or '—'})\n\n"
        f"Our books/Form 16A show TDS of Rs {rec.get('books_tds', 0):,.0f} "
        f"but the credit reflected in Form 26AS/AIS is "
        f"Rs {(rec.get('credit_26as') if rec.get('credit_26as') is not None else rec.get('credit_ais') or 0):,.0f} "
        f"({state.replace('_', ' ')}, difference Rs {abs(variance):,.0f}).\n"
        "Please check your TDS statement/TRACES and file a correction "
        "statement if needed (PAN/amount/section/quarter as applicable), "
        "and share the correction acknowledgement so we can track the "
        "credit. Happy to share Form 16A and ledger extracts.\n\n"
        "Draft prepared by TallyBridge — review and send manually; "
        "nothing was sent automatically.")


def evaluate_receivable(client: str, fy_start: int, rec: Dict,
                        as_of: date, contacts: List[Dict]) -> Dict:
    books = _r2(_f(rec.get("books_tds")) or 0)
    c26 = _f(rec.get("credit_26as"))
    cais = _f(rec.get("credit_ais"))
    f16a = _f(rec.get("form16a_tds"))
    credit = c26 if c26 is not None else cais
    variance = _r2(books - (credit or 0))
    flags: List[str] = []
    client_pan = _clean_id(rec.get("client_pan"))
    reported_pan = _clean_id(rec.get("reported_pan"))
    if reported_pan and client_pan and reported_pan != client_pan:
        flags.append("wrong_pan")
    if rec.get("tan_mismatch"):
        flags.append("wrong_tan")
    tan = _clean_id(rec.get("deductor_tan"))
    if tan and not TAN_RE.match(tan):
        flags.append("tan_malformed")
    if not tan:
        flags.append("tan_missing")
    books_sec = str(rec.get("section_books") or rec.get("section") or "").strip().upper()
    rep_sec = str(rec.get("section_reported") or "").strip().upper()
    if books_sec and rep_sec and books_sec != rep_sec:
        flags.append("wrong_section")
    quarter = str(rec.get("quarter") or "").strip().upper() or None
    rep_q = str(rec.get("quarter_reported") or "").strip().upper() or None
    if quarter and rep_q and quarter != rep_q:
        flags.append("wrong_quarter")
    if f16a is not None and abs(_r2(f16a - books)) > 1:
        flags.append("form16a_differs_from_books")
    if c26 is not None and cais is not None and abs(_r2(c26 - cais)) > 1:
        flags.append("ais_differs_from_26as")
    if credit is None or credit == 0:
        state = "missing_credit" if books > 0 else "matched"
    elif variance > 1:
        state = "short_credit"
    elif variance < -1:
        state = "excess_credit"
    else:
        state = "matched"
    if flags and state == "matched":
        state = "matched_with_flags"
    correction = dict(rec.get("correction") or {})
    corr_status = str(correction.get("status") or "not_requested").lower()
    if corr_status not in CORRECTION_STATUSES:
        corr_status = "not_requested"
    lifecycle = state
    if corr_status in ("requested", "acknowledged", "filed_by_deductor",
                       "processed", "rejected"):
        lifecycle = f"correction_{corr_status}"
    elif corr_status == "reflected":
        lifecycle = "corrected_reflected"
    elif corr_status == "closed":
        lifecycle = "closed"
    q_end = quarter_end(fy_start, quarter) if quarter in (
        "Q1", "Q2", "Q3", "Q4") else None
    ded_date = _d(rec.get("deduction_date"))
    age_from = ded_date or q_end
    age_days = (as_of - age_from).days if age_from else None
    at_stake = abs(variance) if state not in ("matched",) else 0.0
    if state == "matched_with_flags":
        at_stake = books
    contact = _contact_for(str(rec.get("deductor") or ""), tan, contacts)
    follow_due = _d(correction.get("follow_up_due"))
    evidence = {
        "books_entry": bool(rec.get("books_ref") or books),
        "form16a": f16a is not None,
        "form26as": c26 is not None,
        "ais": cais is not None,
        "correction_ack": bool(correction.get("acknowledgement")),
        "closure_proof": bool(correction.get("closure_proof")),
    }
    return {
        "id": rec.get("id") or _sig(client, fy_start, rec.get("deductor"),
                                     tan, quarter, books_sec),
        "client": client, "fy": fy_label(fy_start),
        "deductor": rec.get("deductor"), "deductor_tan": tan or None,
        "quarter": quarter, "section": books_sec or None,
        "section_reported": rep_sec or None,
        "amount_paid_credited": _f(rec.get("amount_paid_credited")),
        "books_tds": books, "credit_26as": _r2(c26) if c26 is not None else None,
        "credit_ais": _r2(cais) if cais is not None else None,
        "form16a_tds": _r2(f16a) if f16a is not None else None,
        "variance": variance, "state": state, "lifecycle": lifecycle,
        "flags": flags, "amount_at_stake": _r2(at_stake),
        "deduction_date": _iso(ded_date), "age_days": age_days,
        "age_bucket": _age_bucket(age_days),
        "correction": {**correction, "status": corr_status,
                       "follow_up_due": _iso(follow_due),
                       "follow_up_overdue": bool(
                           follow_due and follow_due < as_of
                           and corr_status not in ("reflected", "closed"))},
        "evidence": evidence,
        "evidence_complete": all(evidence[k] for k in
                                 ("books_entry", "form26as")),
        "contact_match": {"status": contact.get("status"),
                          "contact": (contact.get("contact") or {}).get("name"),
                          "candidates": [c.get("name") for c in
                                         contact.get("candidates") or []]},
        "chase_draft": (_chase_draft(client, fy_label(fy_start),
                                     {**rec, "books_tds": books,
                                      "credit_26as": c26, "credit_ais": cais},
                                     variance, state)
                        if state not in ("matched", "excess_credit")
                        else None),
        "provenance": rec.get("provenance"),
        "notes": rec.get("notes"),
    }


def evaluate_ais_item(client: str, fy_start: int, item: Dict,
                      as_of: date) -> Dict:
    ais_amt = _r2(_f(item.get("ais_amount")) or 0)
    books_amt = _f(item.get("books_amount"))
    variance = _r2(ais_amt - (books_amt or 0)) \
        if books_amt is not None else None
    category = str(item.get("category") or "unknown").lower()
    if category not in AIS_CATEGORIES:
        category = "unknown"
    if category == "unknown" and books_amt is not None:
        if abs(variance) <= 1:
            category = "correct"
        elif books_amt == 0 and ais_amt > 0:
            category = "missing" if item.get("in_books_only") else "denied"
        else:
            category = "not_fully_correct"
    feedback = dict(item.get("feedback") or {})
    status = str(feedback.get("status") or "not_started").lower()
    if status not in AIS_FEEDBACK_STATUSES:
        status = "not_started"
    portal_option = {
        "duplicate": "Information is duplicate/included in other information",
        "not_fully_correct": "Information is not fully correct",
        "other_pan_year": "Information relates to other PAN/Year",
        "denied": "Information is denied",
        "not_taxable": "Income is not taxable (where offered)",
        "transfer_not_sale": "Transfer not in the nature of sale (where offered)",
        "correct": "Information is correct",
        "already_offered": "Confirm on portal; evidence of income offered in return",
        "missing": "No AIS feedback for missing info — disclose via return/books; CA to advise",
        "unknown": "Confirm category on portal",
    }[category]
    draft = None
    if category not in ("correct",):
        draft = (
            f"AIS feedback draft — {client}, FY {fy_label(fy_start)}\n"
            f"Information: {item.get('description') or item.get('info_code') or '—'}"
            f" from {item.get('source') or '—'}: AIS Rs {ais_amt:,.0f}, "
            f"books Rs {(books_amt or 0):,.0f}.\n"
            f"Category: {category.replace('_', ' ')}; portal option to "
            f"confirm: \"{portal_option}\".\n"
            f"Evidence to attach/keep: {item.get('evidence') or 'ledger extract, bank statement, return computation'}.\n"
            "Submit feedback manually on the e-filing portal; "
            "TallyBridge does not submit it.")
    return {
        "id": item.get("id") or _sig(client, fy_start, item.get("source"),
                                      item.get("info_code"), ais_amt),
        "client": client, "fy": fy_label(fy_start),
        "info_code": item.get("info_code"),
        "description": item.get("description"),
        "source": item.get("source"), "ais_amount": ais_amt,
        "books_amount": _r2(books_amt) if books_amt is not None else None,
        "variance": variance, "category": category,
        "portal_option": portal_option,
        "feedback": {**feedback, "status": status},
        "feedback_draft": draft,
        "evidence": item.get("evidence"),
        "provenance": item.get("provenance"),
    }


def evaluate_payable(client: str, fy_start: int, rec: Dict,
                     as_of: date, rules: Dict) -> Dict:
    tds = _r2(_f(rec.get("tds_amount")) or 0)
    ded_date = _d(rec.get("deduction_date"))
    deductible_date = _d(rec.get("deductible_date")) or ded_date
    challan_amt = _f(rec.get("challan_amount"))
    challan_date = _d(rec.get("challan_date"))
    due = deposit_due_date(
        ded_date, government=bool(rec.get("government_deductor")),
        challan_cum_statement=bool(rec.get("challan_cum_statement")),
        rules=rules)
    deposited = _r2(challan_amt or 0)
    shortfall = _r2(max(tds - deposited, 0.0))
    pan = _clean_id(rec.get("deductee_pan"))
    flags: List[str] = []
    if not pan:
        flags.append("pan_missing")
    elif not PAN_RE.match(pan):
        flags.append("pan_invalid")
    if deposited > tds + 1:
        flags.append("challan_over_mapped")
    if challan_date and due and challan_date > due and shortfall == 0:
        flags.append("deposited_late")
    if not ded_date:
        flags.append("deduction_date_missing")
    cert = dict(rec.get("lower_deduction_cert") or {})
    cert_to = _d(cert.get("valid_to"))
    cert_from = _d(cert.get("valid_from"))
    if cert:
        if cert_to and ded_date and ded_date > cert_to:
            flags.append("lower_cert_expired_at_deduction")
        elif cert_to and 0 <= (cert_to - as_of).days <= 30:
            flags.append("lower_cert_expiring_30d")
        cap = _f(cert.get("cap_amount"))
        used = _f(cert.get("used_amount"))
        if cap is not None and used is not None and used > cap:
            flags.append("lower_cert_cap_exceeded")
    # Interest screening: non-deduction 1%, non-deposit 1.5%.
    interest_parts = []
    if deductible_date and ded_date and ded_date > deductible_date:
        interest_parts.append({
            "kind": "non_deduction",
            **interest_estimate(tds, deductible_date, ded_date,
                                float(rules["interest_non_deduction_pct"]))})
    if shortfall > 0 and ded_date and due and as_of > due:
        interest_parts.append({
            "kind": "non_deposit",
            **interest_estimate(shortfall, ded_date, as_of,
                                float(rules["interest_non_deposit_pct"]))})
    elif challan_date and ded_date and challan_date > (due or challan_date):
        interest_parts.append({
            "kind": "late_deposit",
            **interest_estimate(min(deposited, tds), ded_date, challan_date,
                                float(rules["interest_non_deposit_pct"]))})
    quarter = str(rec.get("quarter") or "").strip().upper() \
        or quarter_of(ded_date)
    if ded_date and quarter and quarter != quarter_of(ded_date):
        flags.append("quarter_differs_from_deduction_date")
    if shortfall > 0 and due and as_of > due:
        state = "overdue"
    elif shortfall > 0 and due and (due - as_of).days <= 7:
        state = "due_soon"
    elif shortfall > 0:
        state = "pending_deposit"
    else:
        state = "deposited"
    return {
        "id": rec.get("id") or _sig(client, fy_start, rec.get("deductee"),
                                     pan, rec.get("section"), ded_date, tds),
        "client": client, "fy": fy_label(fy_start),
        "deductee": rec.get("deductee"), "deductee_pan": pan or None,
        "section": rec.get("section"), "quarter": quarter,
        "form": str(rec.get("form") or "26Q").upper(),
        "amount_paid_credited": _f(rec.get("amount_paid_credited")),
        "tds_amount": tds, "deduction_date": _iso(ded_date),
        "deposit_due_date": _iso(due),
        "days_overdue": max((as_of - due).days, 0)
        if due and shortfall > 0 else 0,
        "challan": {"bsr": rec.get("challan_bsr"),
                    "serial": rec.get("challan_serial"),
                    "date": _iso(challan_date),
                    "amount_mapped": deposited},
        "deposit_shortfall": shortfall, "state": state, "flags": flags,
        "lower_deduction_cert": {
            **cert, "valid_from": _iso(cert_from), "valid_to": _iso(cert_to)},
        "interest_estimate": {
            "parts": interest_parts,
            "total": _r2(sum(p["interest"] for p in interest_parts)),
            "label": "Screening estimate (Sec 201(1A) / new-Act 398): "
                     "1%/month non-deduction, 1.5%/month non-deposit, "
                     "part month counts. Verify on TRACES."},
        "provenance": rec.get("provenance"),
    }


def evaluate_workspace(ws: Dict, as_of: Optional[date] = None,
                       contacts: Optional[List[Dict]] = None,
                       rules: Optional[Dict] = None) -> Dict[str, Any]:
    as_of = as_of or date.today()
    rules = {**RULES, **(rules or {})}
    client = str(ws.get("client") or "Unknown client")
    fy_start = parse_fy(ws.get("fy") or ws.get("fy_start"))
    if fy_start is None:
        raise ValueError(f"Workspace for {client} needs fy like 2026-27")
    regime = act_regime(fy_start)
    contacts = contacts or []
    receivables = [evaluate_receivable(client, fy_start, r, as_of, contacts)
                   for r in ws.get("receivables") or []]
    ais_items = [evaluate_ais_item(client, fy_start, a, as_of)
                 for a in ws.get("ais_items") or []]
    payables = [evaluate_payable(client, fy_start, p, as_of, rules)
                for p in ws.get("payables") or []]

    # Quarterly statement readiness + late fee + certificates.
    statements = []
    filed_map = {(str(s.get("form") or "").upper(),
                  str(s.get("quarter") or "").upper()): s
                 for s in ws.get("statements") or []}
    cert_map = {(str(c.get("quarter") or "").upper()): c
                for c in ws.get("certificates") or []}
    for quarter in ("Q1", "Q2", "Q3", "Q4"):
        q_pay = [p for p in payables if p["quarter"] == quarter]
        forms = sorted({str(p.get("form") or "26Q").upper()
                        for p in (ws.get("payables") or [])
                        if str(p.get("quarter") or "").upper() == quarter}
                       or {"26Q"})
        for form in forms:
            rec = filed_map.get((form, quarter)) or {}
            due = return_due_date(fy_start, quarter, rules)
            filed = _d(rec.get("filed_date"))
            form_pay = [p for p in q_pay if p.get("form") == form]
            tax_stmt = _r2(sum(p["tds_amount"] for p in form_pay))
            fee = late_fee_estimate(
                due, filed or (as_of if as_of > due and form_pay else None),
                tax_stmt, rules)
            statements.append({
                "quarter": quarter, "form": form,
                "form_label": (f"Form {form} / {regime['forms'].get(form, form)}"
                               if regime["forms"].get(form) != form
                               else f"Form {form}"),
                "due_date": _iso(due), "filed_date": _iso(filed),
                "acknowledgement": rec.get("acknowledgement"),
                "rows": len(form_pay), "tax_in_statement": tax_stmt,
                "deposit_shortfall": _r2(sum(p["deposit_shortfall"]
                                             for p in form_pay)),
                "pan_errors": sum(1 for p in form_pay
                                  if any(f.startswith("pan_")
                                         for f in p["flags"])),
                "status": ("filed" if filed else
                           "overdue" if as_of > due and form_pay else
                           "not_due" if as_of <= due else "no_rows"),
                "late_fee_estimate": {**fee, "label":
                                      "Sec 234E / new-Act 427 screening: "
                                      "Rs 200/day capped at tax. Verify."},
            })
    certificates = []
    cert_quarters = [q for q in ("Q1", "Q2", "Q3", "Q4")
                     if any(p["quarter"] == q and p.get("form") != "24Q"
                            for p in payables) or q in cert_map]
    for quarter in cert_quarters:
        rec = cert_map.get(quarter) or {}
        due = certificate_due_date(fy_start, quarter, rules=rules)
        issued = _d(rec.get("issued_date"))
        certificates.append({
            "quarter": quarter,
            "form_label": ("Form 16A / 131" if fy_start >= 2026
                           else "Form 16A"),
            "due_date": _iso(due), "issued_date": _iso(issued),
            "status": ("issued" if issued else
                       "overdue" if as_of > due else "pending")})
    salary_cert = (ws.get("salary_certificate") or {})
    if salary_cert or any(p.get("form") == "24Q" for p in payables):
        certificates.append({
            "quarter": "FY",
            "form_label": "Form 16 / 130" if fy_start >= 2026 else "Form 16",
            "due_date": _iso(certificate_due_date(fy_start, None, salary=True,
                                                  rules=rules)),
            "issued_date": salary_cert.get("issued_date"),
            "status": ("issued" if salary_cert.get("issued_date") else
                       "overdue" if as_of > certificate_due_date(
                           fy_start, None, salary=True, rules=rules)
                       else "pending")})

    adv_in = dict(ws.get("advance_tax") or {})
    advance = None
    if adv_in:
        advance = advance_tax_schedule(
            fy_start, _f(adv_in.get("estimated_liability")) or 0,
            _f(adv_in.get("tds_tcs_credit")) or 0,
            adv_in.get("payments") or [],
            presumptive=bool(adv_in.get("presumptive")),
            as_of=as_of, rules=rules)
        nxt = advance.get("next_due")
        advance["reminder_draft"] = (
            f"Dear {client},\n\nAdvance tax FY {fy_label(fy_start)}: "
            f"estimated net payable Rs {advance['net_payable']:,.0f}, "
            f"paid Rs {advance['paid_total']:,.0f}."
            + (f" Next instalment: Rs {nxt['shortfall']:,.0f} by "
               f"{nxt['due_date']} ({nxt['cumulative_pct']:.0f}% cumulative)."
               if nxt else " No upcoming instalment shortfall on current inputs.")
            + "\nPlease confirm the estimate with your CA before paying. "
              "Draft only — nothing sent automatically.")

    # Checklist / readiness.
    inputs = dict(ws.get("checklist_inputs") or {})
    open_recv = [r for r in receivables
                 if r["state"] not in ("matched",)
                 and r["lifecycle"] not in ("corrected_reflected", "closed")]
    overdue_pay = [p for p in payables if p["state"] == "overdue"]
    ais_open = [a for a in ais_items
                if a["category"] not in ("correct",)
                and a["feedback"]["status"] not in ("accepted",)]
    checks = [
        ("books_imported", "TDS books / deduction register imported",
         bool(receivables or payables), True),
        ("form26as_checked", "Form 26AS checked for the FY",
         bool(inputs.get("form26as_checked")
              or any(r["credit_26as"] is not None for r in receivables)), True),
        ("ais_checked", "AIS/TIS checked for the FY",
         bool(inputs.get("ais_checked") or ais_items), True),
        ("receivable_exceptions_actioned",
         "TDS receivable exceptions chased / correction requested",
         all(r["correction"]["status"] not in ("not_requested",)
             for r in open_recv) if open_recv else True, True),
        ("ais_feedback_actioned", "AIS variances categorised with evidence",
         all(a["category"] != "unknown" for a in ais_open)
         if ais_open else True, False),
        ("deposits_current", "TDS deposits current (no overdue shortfall)",
         not overdue_pay, True),
        ("statements_filed", "Due quarterly statements filed",
         all(s["status"] != "overdue" for s in statements), True),
        ("pan_clean", "No deductee PAN errors in payable register",
         not any(any(f.startswith("pan_") for f in p["flags"])
                 for p in payables), False),
        ("certificates_issued", "Due Form 16/16A certificates issued",
         all(c["status"] != "overdue" for c in certificates), False),
        ("lower_certs_valid", "Lower-deduction certificates in validity",
         not any("lower_cert_expired_at_deduction" in p["flags"]
                 or "lower_cert_cap_exceeded" in p["flags"]
                 for p in payables), False),
        ("advance_tax_planned", "Advance-tax estimate and schedule reviewed",
         bool(advance), False),
        ("human_signoff", "Human sign-off recorded",
         bool(inputs.get("signoff_by")), True),
    ]
    checklist = [{"key": k, "label": label, "done": bool(done),
                  "blocking": blocking,
                  "manual": k in ("form26as_checked", "ais_checked",
                                  "human_signoff")}
                 for k, label, done, blocking in checks]
    done_count = sum(1 for c in checklist if c["done"])
    blockers = [c["label"] for c in checklist
                if c["blocking"] and not c["done"]]
    warnings = [c["label"] for c in checklist
                if not c["blocking"] and not c["done"]]
    score = round(done_count / len(checklist) * 100, 1) if checklist else 0
    summary = {
        "receivable_rows": len(receivables),
        "receivable_open": len(open_recv),
        "receivable_at_stake": _r2(sum(r["amount_at_stake"]
                                       for r in open_recv)),
        "corrections_open": sum(
            1 for r in receivables
            if r["correction"]["status"] in
            ("requested", "acknowledged", "filed_by_deductor", "processed")),
        "correction_followups_overdue": sum(
            1 for r in receivables if r["correction"]["follow_up_overdue"]),
        "ais_rows": len(ais_items), "ais_open": len(ais_open),
        "ais_variance_abs": _r2(sum(abs(a["variance"] or 0)
                                    for a in ais_open)),
        "payable_rows": len(payables),
        "payable_overdue": len(overdue_pay),
        "payable_shortfall": _r2(sum(p["deposit_shortfall"]
                                     for p in payables)),
        "interest_estimate_total": _r2(sum(
            p["interest_estimate"]["total"] for p in payables)),
        "late_fee_estimate_total": _r2(sum(
            s["late_fee_estimate"]["fee"] for s in statements
            if s["status"] in ("overdue", "filed"))),
        "advance_next_due": (advance or {}).get("next_due"),
        "advance_balance": (advance or {}).get("balance"),
    }
    stuck = [{
        "source": "tds_receivable", "client": client,
        "counterparty": r["deductor"], "tan": r["deductor_tan"],
        "amount_at_stake": r["amount_at_stake"], "state": r["lifecycle"],
        "quarter": r["quarter"], "fy": fy_label(fy_start),
        "chase_draft": r["chase_draft"],
        "contact_match": r["contact_match"],
    } for r in open_recv if r["amount_at_stake"] > 0]
    return {
        "client": client, "fy": fy_label(fy_start),
        "fy_start": fy_start, "assessment_year": ay_label(fy_start),
        "regime": regime, "as_of": _iso(as_of),
        "checklist": {"items": checklist, "done": done_count,
                      "total": len(checklist), "readiness_score": score,
                      "status": "blocked" if blockers else
                      "ready" if score == 100 else "in_progress",
                      "blockers": blockers, "warnings": warnings,
                      "signoff_by": inputs.get("signoff_by"),
                      "signoff_at": inputs.get("signoff_at")},
        "summary": summary, "receivables": receivables,
        "ais_items": ais_items, "payables": payables,
        "statements": statements, "certificates": certificates,
        "advance_tax": advance, "stuck_money_items": stuck,
        "disclaimer": "Screening aid only, not tax advice. Verify Act, "
                      "section/form mapping, rates and portal position "
                      "with a CA. Nothing is filed or sent automatically.",
    }


# --------------------------------------------------------------------------
# State, import, actions, exports
# --------------------------------------------------------------------------

def _state_path() -> Path:
    return resolve_state_path(Path(os.environ.get("TALLYBRIDGE_PHASE4_STATE")
                or DEFAULT_STATE_PATH))


def load_state() -> Dict[str, Any]:
    path = _state_path()
    if path.exists():
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                data.setdefault("workspaces", {})
                data.setdefault("imports", [])
                return data
        except Exception:
            pass
    return {"workspaces": {}, "imports": []}


def save_state(state: Dict[str, Any]) -> None:
    atomic_write_text(_state_path(), json.dumps(state, indent=1, default=str))


def reset_state() -> None:
    save_state({"workspaces": {}, "imports": []})


def _ws_key(client: str, fy_start: int) -> str:
    return f"{norm_name(client)}|{fy_start}"


def _normalise_dataset(dataset: Dict) -> List[Dict]:
    if not isinstance(dataset, dict):
        raise ValueError("Dataset must be a JSON object")
    workspaces = dataset.get("workspaces")
    if workspaces is None and dataset.get("client"):
        workspaces = [dataset]
    if not isinstance(workspaces, list) or not workspaces:
        raise ValueError("Dataset needs workspaces[] (client + fy each)")
    out = []
    for ws in workspaces:
        if not isinstance(ws, dict) or not ws.get("client"):
            raise ValueError("Each workspace needs client")
        fy_start = parse_fy(ws.get("fy") or ws.get("fy_start"))
        if fy_start is None:
            raise ValueError(f"Workspace {ws.get('client')} needs fy")
        out.append({**ws, "fy": fy_label(fy_start), "fy_start": fy_start})
    return out


def _row_sig(collection: str, row: Dict) -> str:
    keys = {
        "receivables": ("deductor", "deductor_tan", "quarter", "section",
                        "books_tds"),
        "ais_items": ("source", "info_code", "ais_amount", "description"),
        "payables": ("deductee", "deductee_pan", "section",
                     "deduction_date", "tds_amount"),
    }[collection]
    return _sig(collection, *[row.get(k) for k in keys])


def preview_import(dataset: Dict) -> Dict[str, Any]:
    workspaces = _normalise_dataset(dataset)
    state = load_state()
    preview = []
    for ws in workspaces:
        existing = state["workspaces"].get(
            _ws_key(ws["client"], ws["fy_start"])) or {}
        counts = {}
        for coll in ("receivables", "ais_items", "payables"):
            seen = {_row_sig(coll, r) for r in existing.get(coll) or []}
            new = dup = 0
            for row in ws.get(coll) or []:
                if _row_sig(coll, row) in seen:
                    dup += 1
                else:
                    new += 1
                    seen.add(_row_sig(coll, row))
            counts[coll] = {"new": new, "duplicates": dup}
        preview.append({"client": ws["client"], "fy": ws["fy"],
                        "counts": counts})
    return {"workspaces": preview,
            "note": "Preview only — nothing stored until commit."}


def commit_import(dataset: Dict, filename: str = "income_tax_dataset.json",
                  provenance: str = "import") -> Dict[str, Any]:
    workspaces = _normalise_dataset(dataset)
    state = load_state()
    record = {"id": secrets.token_hex(6), "filename": filename,
              "at": int(time.time()), "workspaces": []}
    for ws in workspaces:
        key = _ws_key(ws["client"], ws["fy_start"])
        existing = state["workspaces"].get(key) or {
            "client": ws["client"], "fy": ws["fy"],
            "fy_start": ws["fy_start"], "receivables": [],
            "ais_items": [], "payables": [], "statements": [],
            "certificates": [], "checklist_inputs": {}}
        counts = {}
        for coll in ("receivables", "ais_items", "payables"):
            seen = {_row_sig(coll, r) for r in existing.get(coll) or []}
            added = dup = 0
            for row in ws.get(coll) or []:
                sig = _row_sig(coll, row)
                if sig in seen:
                    dup += 1
                    continue
                seen.add(sig)
                existing.setdefault(coll, []).append(
                    {**row, "provenance": row.get("provenance")
                     or f"{provenance}:{filename}"})
                added += 1
            counts[coll] = {"added": added, "duplicates": dup}
        for field in ("statements", "certificates", "advance_tax",
                      "salary_certificate"):
            if ws.get(field):
                existing[field] = ws[field]
        if ws.get("checklist_inputs"):
            existing["checklist_inputs"] = {
                **(existing.get("checklist_inputs") or {}),
                **ws["checklist_inputs"]}
        state["workspaces"][key] = existing
        record["workspaces"].append(
            {"client": ws["client"], "fy": ws["fy"], "counts": counts})
    state.setdefault("imports", []).append(record)
    save_state(state)
    return record


CSV_KINDS = ("receivables", "ais_items", "payables", "advance_tax")


def parse_csv_import(kind: str, content: str, client: str, fy: Any,
                     filename: str = "import.csv") -> Dict[str, Any]:
    """CSV/TSV import with per-row errors and provenance."""
    if kind not in CSV_KINDS:
        raise ValueError(f"kind must be one of {CSV_KINDS}")
    fy_start = parse_fy(fy)
    if not client or fy_start is None:
        raise ValueError("client and fy are required")
    reader = csv.DictReader(io.StringIO(content))
    if not reader.fieldnames:
        raise ValueError("CSV needs a header row (see sample_data/phase4)")
    records = [{(k or "").strip().lower(): (v.strip() if isinstance(v, str) else v)
                for k, v in row.items() if k}
               for row in reader]
    for idx, rec in enumerate(records, start=2):
        rec["_row"] = idx
    errors, warnings = [], []
    rows: List[Dict] = []
    ws: Dict[str, Any] = {"client": client, "fy": fy_label(fy_start),
                          "receivables": [], "ais_items": [],
                          "payables": []}
    for rec in records:
        row_no = rec.get("_row")
        try:
            if kind == "receivables":
                if not rec.get("deductor") and not rec.get("deductor_tan"):
                    raise ValueError("missing deductor/TAN")
                if _f(rec.get("books_tds")) is None:
                    raise ValueError("missing books_tds")
                row = {k: rec.get(k) for k in (
                    "deductor", "deductor_tan", "quarter", "section",
                    "section_reported", "quarter_reported", "books_tds",
                    "credit_26as", "credit_ais", "form16a_tds",
                    "amount_paid_credited", "deduction_date",
                    "client_pan", "reported_pan")}
            elif kind == "ais_items":
                if _f(rec.get("ais_amount")) is None:
                    raise ValueError("missing ais_amount")
                row = {k: rec.get(k) for k in (
                    "info_code", "description", "source", "ais_amount",
                    "books_amount", "category", "evidence")}
            elif kind == "payables":
                if not rec.get("deductee"):
                    raise ValueError("missing deductee")
                if _f(rec.get("tds_amount")) is None:
                    raise ValueError("missing tds_amount")
                row = {k: rec.get(k) for k in (
                    "deductee", "deductee_pan", "section", "quarter",
                    "amount_paid_credited", "tds_amount", "deduction_date",
                    "deductible_date", "challan_bsr", "challan_serial",
                    "challan_date", "challan_amount", "form")}
            else:
                if _f(rec.get("estimated_liability")) is None:
                    raise ValueError("missing estimated_liability")
                payments = []
                for i in range(1, 6):
                    if rec.get(f"payment{i}_date") and rec.get(f"payment{i}_amount"):
                        payments.append({
                            "date": rec.get(f"payment{i}_date"),
                            "amount": rec.get(f"payment{i}_amount")})
                ws["advance_tax"] = {
                    "estimated_liability": rec.get("estimated_liability"),
                    "tds_tcs_credit": rec.get("tds_tcs_credit"),
                    "presumptive": str(rec.get("presumptive") or "")
                    .lower() in ("1", "true", "yes"),
                    "payments": payments}
                continue
            row["provenance"] = f"csv:{filename}:row{row_no}"
            rows.append(row)
        except ValueError as exc:
            errors.append({"row": row_no, "field": kind,
                           "message": str(exc)})
    if kind != "advance_tax":
        ws[kind] = rows
    return {"dataset": {"workspaces": [ws]}, "rows": len(rows),
            "errors": errors, "warnings": warnings}


def _contacts() -> List[Dict]:
    try:
        return (_load_phase2_state().get("contacts") or [])
    except Exception:
        return []


def evaluate_dataset(dataset: Dict, as_of: Optional[date] = None) -> Dict:
    workspaces = _normalise_dataset(dataset)
    evaluated = [evaluate_workspace(ws, as_of=as_of, contacts=_contacts())
                 for ws in workspaces]
    return {"workspaces": evaluated, "as_of": _iso(as_of or date.today())}


def evaluate_stored(client: Optional[str] = None, fy: Any = None,
                    as_of: Optional[date] = None) -> Dict:
    state = load_state()
    fy_start = parse_fy(fy) if fy else None
    selected = []
    for ws in state["workspaces"].values():
        if client and norm_name(ws.get("client")) != norm_name(client):
            continue
        if fy_start and ws.get("fy_start") != fy_start:
            continue
        selected.append(ws)
    selected.sort(key=lambda w: (-(w.get("fy_start") or 0), str(w.get("client"))))
    evaluated = [evaluate_workspace(ws, as_of=as_of, contacts=_contacts())
                 for ws in selected]
    return {"workspaces": evaluated, "as_of": _iso(as_of or date.today()),
            "imports": state.get("imports") or []}


def list_workspaces(as_of: Optional[date] = None) -> List[Dict]:
    result = evaluate_stored(as_of=as_of)
    return [{"client": w["client"], "fy": w["fy"],
             "assessment_year": w["assessment_year"],
             "checklist": w["checklist"], "summary": w["summary"]}
            for w in result["workspaces"]]


def load_demo(as_of: Optional[date] = None) -> Dict:
    demo_path = WORKSPACE_ROOT / "sample_data" / "phase4" / \
        "income_tax_demo.json"
    dataset = json.loads(demo_path.read_text())
    record = commit_import(dataset, filename="income_tax_demo.json",
                           provenance="synthetic-demo")
    result = evaluate_stored(as_of=as_of or _d(dataset.get("as_of")))
    return {"import": record, **result,
            "note": "Synthetic demo data — invented names, PANs, TANs "
                    "and amounts."}


def dataset_from_phase2(client: Optional[str] = None,
                        fy: Any = None) -> Dict:
    """Build receivables from Phase 2 TDS books + 26AS/AIS credits."""
    state = _load_phase2_state()
    fy_start = parse_fy(fy) or 2026
    books = (state.get("data") or {}).get("tds_books") or []
    credits = (state.get("data") or {}).get("tds_credits") or []
    clients = sorted({str(b.get("client") or "Unknown") for b in books}
                     | {str(c.get("client") or "Unknown") for c in credits})
    if client:
        clients = [c for c in clients if norm_name(c) == norm_name(client)] \
            or [client]
    workspaces = []
    for name in clients:
        rows = []
        credit_by_key: Dict[Tuple, Dict] = {}
        for c in credits:
            if norm_name(c.get("client")) != norm_name(name):
                continue
            key = (_clean_id(c.get("deductor_tan"))
                   or norm_name(c.get("deductor")),
                   str(c.get("quarter") or "").upper())
            slot = credit_by_key.setdefault(key, {})
            source = str(c.get("credit_source") or c.get("source") or "").lower()
            amount = _f(c.get("tds_credit")) or _f(c.get("tds_deposited")) or _f(c.get("amount")) or 0
            if "26as" in source:
                slot["credit_26as"] = _r2((slot.get("credit_26as") or 0)
                                          + amount)
            else:
                slot["credit_ais"] = _r2((slot.get("credit_ais") or 0)
                                         + amount)
            slot.setdefault("deductor", c.get("deductor"))
            slot.setdefault("deductor_tan", c.get("deductor_tan"))
        seen_keys = set()
        for b in books:
            if norm_name(b.get("client")) != norm_name(name):
                continue
            key = (_clean_id(b.get("deductor_tan"))
                   or norm_name(b.get("deductor")),
                   str(b.get("quarter") or "").upper())
            seen_keys.add(key)
            credit = credit_by_key.get(key) or {}
            rows.append({
                "deductor": b.get("deductor"),
                "deductor_tan": b.get("deductor_tan"),
                "quarter": b.get("quarter"), "section": b.get("section"),
                "books_tds": b.get("tds_books"),
                "amount_paid_credited": b.get("amount_paid_credited"),
                **credit, "provenance": "phase2-imports"})
        for key, credit in credit_by_key.items():
            if key not in seen_keys:
                rows.append({"deductor": credit.get("deductor"),
                             "deductor_tan": credit.get("deductor_tan"),
                             "quarter": key[1] or None, "books_tds": 0,
                             **{k: v for k, v in credit.items()
                                if k.startswith("credit_")},
                             "provenance": "phase2-imports-credit-only"})
        workspaces.append({"client": name, "fy": fy_label(fy_start),
                           "receivables": rows})
    return {"workspaces": workspaces,
            "adapter_note": "Receivables built from Phase 2 TDS books and "
                            "26AS/AIS credits (26AS preferred, AIS fills "
                            "gaps, never double-counted in evaluation)."}


def record_action(action: Dict) -> Dict:
    """Manual status updates: correction / AIS feedback / checklist /
    advance tax / payable challan. Never files or sends anything."""
    client = action.get("client") or ""
    fy_start = parse_fy(action.get("fy"))
    if not client or fy_start is None:
        raise ValueError("client and fy are required")
    state = load_state()
    key = _ws_key(client, fy_start)
    ws = state["workspaces"].get(key)
    if not ws:
        raise ValueError(f"No workspace for {client} FY {fy_label(fy_start)}")
    kind = str(action.get("kind") or "").lower()
    row_id = action.get("id")
    timeline = ws.setdefault("timeline", [])
    entry = {"kind": kind, "id": row_id, "at": int(time.time()),
             "by": action.get("by"), "note": action.get("note")}

    def find(coll: str) -> Dict:
        for row in ws.get(coll) or []:
            candidates = {row.get("id"), _row_sig(coll, row)}
            if coll == "receivables":
                candidates.add(_sig(
                    ws["client"], fy_start, row.get("deductor"),
                    _clean_id(row.get("deductor_tan")),
                    str(row.get("quarter") or "").upper() or None,
                    str(row.get("section_books") or row.get("section")
                        or "").strip().upper() or None))
            elif coll == "ais_items":
                candidates.add(_sig(
                    ws["client"], fy_start, row.get("source"),
                    row.get("info_code"),
                    _r2(_f(row.get("ais_amount")) or 0)))
            elif coll == "payables":
                candidates.add(_sig(
                    ws["client"], fy_start, row.get("deductee"),
                    _clean_id(row.get("deductee_pan")), row.get("section"),
                    _d(row.get("deduction_date")),
                    _r2(_f(row.get("tds_amount")) or 0)))
            if row_id in candidates:
                return row
        raise ValueError(f"Row {row_id} not found in {coll}")

    if kind == "correction":
        row = find("receivables")
        corr = dict(row.get("correction") or {})
        for field in ("status", "type", "request_date", "response",
                      "acknowledgement", "follow_up_due",
                      "closure_proof", "escalation"):
            if action.get(field) is not None:
                corr[field] = action[field]
        if corr.get("status") and corr["status"] not in CORRECTION_STATUSES:
            raise ValueError(f"status must be one of {CORRECTION_STATUSES}")
        if corr.get("status") == "closed" and not corr.get("closure_proof"):
            raise ValueError("Closing a correction needs closure proof "
                             "(e.g. updated 26AS/AIS reference)")
        row["correction"] = corr
        entry["status"] = corr.get("status")
    elif kind == "ais_feedback":
        row = find("ais_items")
        fb = dict(row.get("feedback") or {})
        for field in ("status", "submitted_date", "reference"):
            if action.get(field) is not None:
                fb[field] = action[field]
        if fb.get("status") and fb["status"] not in AIS_FEEDBACK_STATUSES:
            raise ValueError(
                f"status must be one of {AIS_FEEDBACK_STATUSES}")
        if action.get("category"):
            if action["category"] not in AIS_CATEGORIES:
                raise ValueError(f"category must be one of {AIS_CATEGORIES}")
            row["category"] = action["category"]
        row["feedback"] = fb
        entry["status"] = fb.get("status")
    elif kind == "payable":
        row = find("payables")
        for field in ("challan_bsr", "challan_serial", "challan_date",
                      "challan_amount", "deductee_pan"):
            if action.get(field) is not None:
                row[field] = action[field]
        entry["status"] = "challan_updated"
    elif kind == "checklist":
        inputs = dict(ws.get("checklist_inputs") or {})
        inputs.update(action.get("checklist_inputs") or {})
        if action.get("signoff_by"):
            inputs["signoff_by"] = action["signoff_by"]
            inputs["signoff_at"] = _iso(date.today())
        ws["checklist_inputs"] = inputs
        entry["status"] = "checklist_updated"
    elif kind == "advance_tax":
        adv = dict(ws.get("advance_tax") or {})
        for field in ("estimated_liability", "tds_tcs_credit",
                      "presumptive", "payments"):
            if action.get(field) is not None:
                adv[field] = action[field]
        ws["advance_tax"] = adv
        entry["status"] = "advance_updated"
    else:
        raise ValueError("kind must be correction, ais_feedback, "
                         "payable, checklist or advance_tax")
    timeline.append(entry)
    state["workspaces"][key] = ws
    save_state(state)
    return {"client": ws["client"], "fy": ws["fy"], "action": entry}


EXPORT_KINDS = ("receivables", "corrections", "ais", "payables",
                "advance", "readiness", "json")


def export_pack(result: Dict, what: str) -> Tuple[str, str]:
    if what not in EXPORT_KINDS:
        raise ValueError(f"what must be one of {EXPORT_KINDS}")
    buf = io.StringIO()
    writer = csv.writer(buf)
    workspaces = result.get("workspaces") or []
    if what == "receivables":
        writer.writerow(["client", "fy", "deductor", "tan", "quarter",
                         "section", "books_tds", "credit_26as",
                         "credit_ais", "form16a_tds", "variance", "state",
                         "lifecycle", "flags", "amount_at_stake",
                         "age_days", "correction_status", "provenance"])
        for w in workspaces:
            for r in w["receivables"]:
                writer.writerow([r["client"], r["fy"], r["deductor"],
                                 r["deductor_tan"], r["quarter"],
                                 r["section"], r["books_tds"],
                                 r["credit_26as"], r["credit_ais"],
                                 r["form16a_tds"], r["variance"], r["state"],
                                 r["lifecycle"], ";".join(r["flags"]),
                                 r["amount_at_stake"], r["age_days"],
                                 r["correction"]["status"],
                                 r["provenance"]])
    elif what == "corrections":
        writer.writerow(["client", "fy", "deductor", "tan", "quarter",
                         "type", "status", "request_date", "response",
                         "acknowledgement", "follow_up_due",
                         "follow_up_overdue", "closure_proof",
                         "amount_at_stake"])
        for w in workspaces:
            for r in w["receivables"]:
                c = r["correction"]
                writer.writerow([r["client"], r["fy"], r["deductor"],
                                 r["deductor_tan"], r["quarter"],
                                 c.get("type"), c["status"],
                                 c.get("request_date"), c.get("response"),
                                 c.get("acknowledgement"),
                                 c.get("follow_up_due"),
                                 c.get("follow_up_overdue"),
                                 c.get("closure_proof"),
                                 r["amount_at_stake"]])
    elif what == "ais":
        writer.writerow(["client", "fy", "info_code", "description",
                         "source", "ais_amount", "books_amount",
                         "variance", "category", "portal_option",
                         "feedback_status", "evidence", "feedback_draft"])
        for w in workspaces:
            for a in w["ais_items"]:
                writer.writerow([a["client"], a["fy"], a["info_code"],
                                 a["description"], a["source"],
                                 a["ais_amount"], a["books_amount"],
                                 a["variance"], a["category"],
                                 a["portal_option"],
                                 a["feedback"]["status"], a["evidence"],
                                 a["feedback_draft"]])
    elif what == "payables":
        writer.writerow(["client", "fy", "deductee", "pan", "section",
                         "quarter", "tds_amount", "deduction_date",
                         "deposit_due", "challan_date", "challan_mapped",
                         "shortfall", "state", "flags",
                         "interest_estimate"])
        for w in workspaces:
            for p in w["payables"]:
                writer.writerow([p["client"], p["fy"], p["deductee"],
                                 p["deductee_pan"], p["section"],
                                 p["quarter"], p["tds_amount"],
                                 p["deduction_date"], p["deposit_due_date"],
                                 p["challan"]["date"],
                                 p["challan"]["amount_mapped"],
                                 p["deposit_shortfall"], p["state"],
                                 ";".join(p["flags"]),
                                 p["interest_estimate"]["total"]])
    elif what == "advance":
        writer.writerow(["client", "fy", "instalment", "due_date",
                         "cumulative_pct", "required_cumulative",
                         "paid_by_due", "shortfall", "status",
                         "interest_234c_estimate"])
        for w in workspaces:
            adv = w.get("advance_tax") or {}
            for i in adv.get("instalments") or []:
                writer.writerow([w["client"], w["fy"], i["instalment"],
                                 i["due_date"], i["cumulative_pct"],
                                 i["required_cumulative"], i["paid_by_due"],
                                 i["shortfall"], i["status"],
                                 i["interest_234c_estimate"]])
    elif what == "readiness":
        writer.writerow(["client", "fy", "assessment_year", "readiness",
                         "status", "blockers", "warnings",
                         "receivable_at_stake", "payable_shortfall",
                         "ais_open", "signoff_by"])
        for w in workspaces:
            writer.writerow([w["client"], w["fy"], w["assessment_year"],
                             w["checklist"]["readiness_score"],
                             w["checklist"]["status"],
                             "; ".join(w["checklist"]["blockers"]),
                             "; ".join(w["checklist"]["warnings"]),
                             w["summary"]["receivable_at_stake"],
                             w["summary"]["payable_shortfall"],
                             w["summary"]["ais_open"],
                             w["checklist"].get("signoff_by")])
    return f"income_tax_{what}.csv", buf.getvalue()
