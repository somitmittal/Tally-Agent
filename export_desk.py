#!/usr/bin/env python3
"""
Phase 6 of the TallyBridge accounting ecosystem: export desk.

Client + financial-year + IEC workspace covering shipment / shipping-bill
reconciliation (invoice vs GSTR-1, IGST vs GSTR-3B, LEO/EGM), export
incentives and refunds (RoDTEP, duty drawback, IGST refund, GST RFD/LUT
refund) with e-scrip expiry tracking, RFD deficiency memos, FEMA export
realisation ageing with e-BRC/FIRA tracking, and obligations (LUT, IEC
annual update, AD code, EPCG / Advance Authorisation export obligation),
plus readiness, a ranked exception queue, preparer/reviewer sign-off and
an audit trail.

Screening aid only: nothing here files, submits, sends, transfers scrips
or opines on customs/FEMA/GST law. Chase/reply texts are drafts for a
human. Expected incentive amounts are user inputs -- no RoDTEP/drawback
rate or cap is computed or hard-coded. All bundled demo data is synthetic.

Configurable rule defaults, date-checked 21 Dec 2026 (verify against
current notifications before acting):
- RoDTEP continued till 31 Dec 2026 (DGFT Notification 41/2026-27 dated
  30 Sep 2026); rates/caps are inputs, never computed here.
- RoDTEP e-scrip validity 2 years from ledger (scrip) creation; transfer
  does not reset validity; transfer is full-amount only; scrips may be
  combined within 1 year of scroll generation (tracked as input dates).
- Duty drawback: Customs Act s75 / Customs & Central Excise Duties
  Drawback Rules 2017; claim via shipping bill, scroll/PFMS credit;
  drawback is recoverable if export proceeds remain unrealised beyond
  the FEMA period.
- IGST refund on goods: shipping bill is the deemed refund application
  (CGST Rule 96) once EGM/export manifest is filed and a valid GSTR-3B
  is furnished (Aadhaar authentication where applicable); shipping-bill
  vs GSTR-1 mismatch blocks the refund.
- Zero-rated supplies under LUT (Form GST RFD-11) without payment of
  IGST: ITC refund via RFD-01 under Rule 89; RFD-02 acknowledgement or
  RFD-03 deficiency memo within 15 days, fresh RFD-01 after deficiency,
  order within 60 days, s54 two-year limitation. The reply-due date
  derived here (memo + configurable window) is an internal target only.
- FEMA Export of Goods & Services / Import Regulations 2026 effective
  1 Oct 2026: realisation within 9 months of shipment/invoice, 12
  months where invoiced/settled in INR; AD bank may extend/reduce/write
  off on a reasoned request; declaration-based closure/reduction up to
  Rs 10 lakh per shipping bill/invoice; proceeds >1 year past due mean
  further exports only against full advance or irrevocable LC, with
  caution-list transition.
- IEC is PAN-based; annual update in Apr-Jun else deactivation.
- AD code registration on ICEGATE per port/AD bank.
- EPCG export obligation 6x duty saved over 6 years plus average EO;
  Advance Authorisation validity/EO per authorisation (input dates).
- e-BRC is self-generated on DGFT from bank remittance data; FIRA is
  issued by the AD bank.
"""

from __future__ import annotations

import calendar
import copy
import csv
import hashlib
import io
from workspace_state import atomic_write_text, resolve_state_path
import json
import os
import re
import secrets
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ecosystem_phase2 import match_contact, norm_name, parse_amount, parse_date

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = Path(
    os.environ.get("TALLYBRIDGE_PHASE6_STATE")
    or (WORKSPACE_ROOT / ".phase6_state.json"))
DEFAULT_AS_OF = date(2026, 12, 21)
DISCLAIMER = (
    "Screening and readiness aid only, not customs, FEMA, GST or legal "
    "advice. Verify RoDTEP/drawback rates and caps, refund eligibility, "
    "realisation periods and obligation terms against current DGFT / "
    "Customs / GST / RBI notifications and with a CA/consultant. "
    "Nothing is filed, submitted, transferred or sent automatically; "
    "chase and reply texts are drafts for human approval and dispatch.")

# Configurable screening defaults (see module docstring). Incentive
# rates/caps are deliberately absent: expected amounts are inputs.
RULES = {
    "rodtep_continued_till": "2026-12-31",
    "scrip_validity_years": 2,
    "scrip_combine_window_years": 1,
    "scrip_expiring_days": 90,
    "realization_months": 9,
    "realization_months_inr": 12,
    "caution_overdue_days": 365,
    "declaration_closure_limit_inr": 1000000.0,   # Rs 10 lakh per SB/invoice
    "rfd_ack_deficiency_days": 15,                # RFD-02 / RFD-03
    "rfd_reply_window_days": 15,                  # internal target only
    "rfd_order_days": 60,
    "refund_limitation_years": 2,                 # s54
    "epcg_eo_multiple": 6,
    "epcg_eo_years": 6,
    "iec_update_window": "Apr-Jun",
    "fob_tolerance_inr": 100.0,
    "fob_tolerance_pct": 0.5,
    "igst_tolerance_inr": 1.0,
    "obligation_expiring_days": 90,
    "due_soon_days": 30,
}

CHECKLIST_DEFS = [
    ("iec_updated", "IEC annual update done (Apr-Jun window)", "registration"),
    ("ad_code_registered", "AD code registered on ICEGATE", "registration"),
    ("lut_valid", "LUT (RFD-11) valid for zero-rated supplies", "gst"),
    ("shipments_reconciled", "Shipping bills reconciled to GSTR-1/3B",
     "shipments"),
    ("egm_complete", "EGM / export manifest complete for LEO shipments",
     "shipments"),
    ("incentives_claimed", "RoDTEP / drawback claims filed for shipments",
     "incentives"),
    ("igst_refunds_tracked", "IGST / RFD refunds tracked to credit",
     "refunds"),
    ("rfd_deficiencies_cleared", "RFD deficiency memos cleared", "refunds"),
    ("realization_current", "Export realisation current (FEMA period)",
     "realization"),
    ("ebrc_complete", "e-BRC / FIRA complete for realised proceeds",
     "realization"),
    ("obligations_current", "LUT / IEC / EPCG / AA obligations current",
     "obligations"),
    ("signoff_complete", "Preparer and reviewer sign-off recorded",
     "signoff"),
]
BLOCKING_CHECKLIST = {"iec_updated", "lut_valid", "egm_complete",
                      "rfd_deficiencies_cleared", "realization_current"}

SCHEMES = ("rodtep", "drawback", "igst_refund", "gst_rfd_refund")
REFUND_SCHEMES = {"igst_refund", "gst_rfd_refund"}
INCENTIVE_STATUSES = ("expected", "claimed", "scroll_generated",
                      "deficiency", "reply_filed_by_human", "approved",
                      "credited", "scrip_generated", "transferred",
                      "used", "expired", "rejected")
RFD_CATEGORIES = ("documents", "computation", "invoice_mismatch",
                  "bank_details", "eligibility", "other")
RFD_STATUSES = ("open", "reply_drafted", "resubmitted_by_human",
                "accepted", "rejected", "closed")
RFD_OPEN = {"open", "reply_drafted"}
OBLIGATION_TYPES = ("lut", "iec_update", "ad_code", "epcg",
                    "advance_authorisation", "rodtep_annual_return",
                    "other")
COLLECTIONS = ("checklist", "shipments", "incentives",
               "rfd_deficiencies", "realizations", "obligations")
CSV_KINDS = ("shipments", "incentives", "realizations", "obligations",
             "rfd")
EXPORT_KINDS = ("export_pack_json", "shipments_csv", "incentives_csv",
                "rfd_csv", "realization_csv", "obligations_csv",
                "exceptions_csv")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _f(val: Any) -> Optional[float]:
    return parse_amount(val)


def _d(val: Any) -> Optional[date]:
    return parse_date(val)


def _iso(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if d else None


def _r2(val: Optional[float]) -> float:
    return round(float(val or 0.0), 2)


def _bool(val: Any) -> Optional[bool]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "y", "done", "have", "received"):
        return True
    if s in ("0", "false", "no", "n", "pending", "missing"):
        return False
    return None


def _slug(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(val or "").lower()).strip("-") \
        or "workspace"


def _sig(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _norm_key(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_",
                  str(val or "").strip().lower()).strip("_")


def parse_fy(val: Any) -> Optional[int]:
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


def add_months(d: date, months: int) -> date:
    """Month addition with month-end clamping (31 Jan + 1mo -> 28/29 Feb)."""
    total = (d.year * 12 + (d.month - 1)) + int(months)
    year, month = divmod(total, 12)
    month += 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _as_of(val: Any = None, dataset: Optional[Dict] = None) -> date:
    return _d(val) or _d((dataset or {}).get("as_of")) or DEFAULT_AS_OF


def _norm_scheme(val: Any) -> str:
    s = _norm_key(val)
    aliases = {"rodtep": "rodtep", "duty_drawback": "drawback",
               "dbk": "drawback", "igst": "igst_refund",
               "igst_refund": "igst_refund", "gst_refund": "gst_rfd_refund",
               "rfd": "gst_rfd_refund", "rfd_refund": "gst_rfd_refund",
               "lut_refund": "gst_rfd_refund",
               "gst_rfd_refund": "gst_rfd_refund"}
    return aliases.get(s, s or "other")


def _norm_obligation_type(val: Any) -> str:
    s = _norm_key(val)
    aliases = {"aa": "advance_authorisation",
               "advance_authorization": "advance_authorisation",
               "iec": "iec_update", "adcode": "ad_code"}
    return aliases.get(s, s or "other")


def _contact_view(contacts, name):
    if not contacts or not name:
        return None, None
    exact, fuzzy = match_contact(contacts, name)
    def view(c):
        if not c:
            return None
        return {k: c.get(k) for k in
                ("name", "type", "email", "phone", "gstin", "pan")
                if c.get(k)}
    return view(exact), ({"contact": view(fuzzy.get("contact")),
                          "similarity": fuzzy.get("similarity")}
                         if fuzzy else None)


# --------------------------------------------------------------------------
# Domain evaluation
# --------------------------------------------------------------------------

def evaluate_shipments(rows_in, ws, as_of, rules):
    rows, by_state = [], {}
    fob_total = igst_total = 0.0
    missing_egm = mismatch_rows = 0
    gstins = {str(g).strip().upper() for g in ws.get("gstins") or []}
    for r in rows_in:
        fob = _r2(_f(r.get("fob_inr")) or 0.0)
        igst = _r2(_f(r.get("igst_paid")) or 0.0)
        fob_total += fob
        igst_total += igst
        sb_no = str(r.get("shipping_bill_no") or "").strip() or None
        leo, egm = _d(r.get("leo_date")), _d(r.get("egm_date"))
        status = _norm_key(r.get("status"))
        if status in ("closed", "cancelled", "canceled"):
            state = "cancelled" if status != "closed" else "closed"
        elif egm:
            state = "egm_filed"
        elif leo:
            state = "leo"
        elif sb_no:
            state = "filed"
        else:
            state = "draft"
        by_state[state] = by_state.get(state, 0) + 1
        schemes = [_norm_scheme(s) if _norm_key(s) not in ("lut",)
                   else "lut"
                   for s in (r.get("schemes") or [])]
        mismatches, flags = [], []

        def mismatch(kind, label, expected=None, actual=None, diff=None):
            mismatches.append({"type": kind, "label": label,
                               "expected": expected, "actual": actual,
                               "difference": _r2(diff) if diff is not None
                               else None})
            flags.append(kind)

        inv = str(r.get("invoice_no") or "").strip() or None
        g1_inv = str(r.get("gstr1_invoice_no") or "").strip() or None
        if inv and g1_inv and inv.upper() != g1_inv.upper():
            mismatch("invoice_no_mismatch",
                     "Invoice no. differs from GSTR-1", inv, g1_inv)
        g1_fob = _f(r.get("gstr1_fob_inr"))
        if g1_fob is not None and fob:
            tol = max(float(rules["fob_tolerance_inr"]),
                      fob * float(rules["fob_tolerance_pct"]) / 100.0)
            if abs(fob - g1_fob) > tol:
                mismatch("fob_mismatch", "FOB differs from GSTR-1 value",
                         fob, _r2(g1_fob), fob - g1_fob)
        g3_igst = _f(r.get("gstr3b_igst"))
        if g3_igst is not None and abs(igst - g3_igst) > float(
                rules["igst_tolerance_inr"]):
            mismatch("igst_mismatch", "IGST paid differs from GSTR-3B",
                     igst, _r2(g3_igst), igst - g3_igst)
        if "igst_refund" in schemes and g3_igst is None:
            mismatch("igst_3b_missing",
                     "IGST refund route but no GSTR-3B IGST recorded")
        row_gstin = str(r.get("gstin") or "").strip().upper() or None
        if row_gstin and gstins and row_gstin not in gstins:
            mismatch("gstin_mismatch",
                     "Shipment GSTIN not in workspace GSTINs",
                     sorted(gstins), row_gstin)
        if state not in ("cancelled",):
            if not sb_no:
                mismatch("missing_shipping_bill", "No shipping bill no.")
            elif not leo:
                mismatch("missing_leo", "Shipping bill filed, no LEO date")
            elif not egm:
                mismatch("missing_egm",
                         "LEO done but EGM/export manifest not filed")
        if "missing_egm" in flags:
            missing_egm += 1
        if mismatches:
            mismatch_rows += 1
        documents = r.get("documents") if isinstance(
            r.get("documents"), dict) else {}
        missing_docs = [k for k, v in documents.items()
                        if _bool(v) is False]
        if missing_docs:
            flags.append("missing_documents")
        base_date = _d(r.get("shipping_bill_date")) or _d(
            r.get("invoice_date"))
        if state == "draft":
            next_action = "File shipping bill (human/CHA) and record SB no."
        elif "missing_egm" in flags:
            next_action = ("Chase CHA/carrier for EGM filing; IGST refund "
                           "(Rule 96) and RoDTEP scroll wait on EGM.")
        elif mismatches:
            next_action = ("Reconcile shipping bill vs GSTR-1/GSTR-3B "
                           "before refund/incentive claim.")
        elif state == "egm_filed":
            next_action = "Track incentive/refund and realisation."
        else:
            next_action = "Track LEO/EGM with CHA."
        rows.append({
            **{k: r.get(k) for k in (
                "id", "invoice_no", "invoice_date", "shipping_bill_no",
                "shipping_bill_date", "port", "leo_date", "egm_date",
                "buyer", "country", "currency", "gstr1_invoice_no",
                "gstin", "provenance", "note")},
            "fob_inr": fob, "igst_paid": igst,
            "gstr1_fob_inr": _r2(g1_fob) if g1_fob is not None else None,
            "gstr3b_igst": _r2(g3_igst) if g3_igst is not None else None,
            "schemes": schemes, "documents": documents,
            "missing_documents": missing_docs,
            "status": r.get("status"), "state": state,
            "mismatches": mismatches, "flags": flags,
            "age_days": (as_of - base_date).days if base_date else None,
            "next_action": next_action,
        })
    open_rows = [r for r in rows if r["state"] not in ("closed",
                                                       "cancelled")]
    summary = {
        "total": len(rows), "open": len(open_rows),
        "fob_total": _r2(fob_total), "igst_total": _r2(igst_total),
        "missing_egm": missing_egm, "mismatch_rows": mismatch_rows,
        "egm_filed": by_state.get("egm_filed", 0)
        + by_state.get("closed", 0),
        "by_state": by_state,
    }
    return {"rows": rows, "summary": summary}


def evaluate_incentives(rows_in, as_of, rules):
    rows = []
    totals = {"expected": 0.0, "claimed": 0.0, "credited": 0.0,
              "stuck": 0.0}
    by_scheme: Dict[str, Dict[str, float]] = {}
    expiring_amount = 0.0
    expiring_count = expired_count = 0
    for r in rows_in:
        scheme = _norm_scheme(r.get("scheme"))
        expected = _f(r.get("expected_amount"))
        claimed = _f(r.get("claimed_amount"))
        credited = _r2(_f(r.get("credited_amount")) or 0.0)
        basis = _r2(expected if expected is not None
                    else (claimed or 0.0))
        status = _norm_key(r.get("status")) or "expected"
        scrip_created = _d(r.get("scrip_created_date"))
        scrip_expiry = _d(r.get("scrip_expiry"))
        if scrip_expiry is None and scrip_created:
            scrip_expiry = add_months(
                scrip_created,
                int(rules["scrip_validity_years"]) * 12)
        days_to_expiry = (scrip_expiry - as_of).days if scrip_expiry \
            else None
        transferred = status in ("transferred", "used")
        expired = bool(scrip_expiry and scrip_expiry < as_of
                       and not transferred)
        if expired:
            status = "expired"
        expiring = bool(scrip_expiry and not transferred and not expired
                        and 0 <= days_to_expiry
                        <= int(rules["scrip_expiring_days"]))
        closed = transferred or status in ("rejected", "expired") or (
            status == "credited" and credited >= basis)
        stuck = 0.0 if closed else _r2(max(basis - credited, 0.0))
        flags = []
        if expiring:
            flags.append("scrip_expiring")
            expiring_amount += stuck or basis
            expiring_count += 1
        if expired:
            flags.append("scrip_expired")
            expiring_amount += basis
            expired_count += 1
        if status == "deficiency":
            flags.append("deficiency")
        if status == "expected":
            flags.append("not_claimed")
        due = _d(r.get("due_date"))
        ageing_base = (_d(r.get("claimed_date"))
                       or _d(r.get("scroll_date")) or scrip_created)
        totals["expected"] += basis
        totals["claimed"] += _r2(claimed or 0.0)
        totals["credited"] += credited
        totals["stuck"] += stuck
        bucket = by_scheme.setdefault(
            scheme, {"expected": 0.0, "credited": 0.0, "stuck": 0.0,
                     "count": 0})
        bucket["expected"] += basis
        bucket["credited"] += credited
        bucket["stuck"] += stuck
        bucket["count"] += 1
        if expired:
            next_action = ("Scrip past 2-year validity (transfer does not "
                           "reset it) -- confirm any remedy with DGFT/"
                           "consultant; do not assume revival.")
        elif expiring:
            next_action = ("Use or transfer e-scrip in full before expiry "
                           "(human action on DGFT portal).")
        elif status == "deficiency":
            next_action = "Reply to deficiency (human files); track ARN."
        elif status == "expected":
            next_action = "File claim (human) and record scroll/ARN."
        elif stuck > 0:
            next_action = "Track scroll/PFMS/refund credit with evidence."
        else:
            next_action = "Closed; retain scroll/credit evidence."
        rows.append({
            **{k: r.get(k) for k in (
                "id", "ref", "scroll_no", "scroll_date", "arn",
                "claimed_date", "scrip_no", "transferred_to",
                "provenance", "note")},
            "scheme": scheme, "status": status,
            "expected_amount": basis if expected is not None else None,
            "claimed_amount": _r2(claimed) if claimed is not None else None,
            "credited_amount": credited, "basis_amount": basis,
            "stuck_amount": stuck, "open": not closed,
            "scrip_created_date": _iso(scrip_created),
            "scrip_expiry": _iso(scrip_expiry),
            "days_to_expiry": days_to_expiry,
            "expiring": expiring, "expired": expired,
            "due_date": _iso(due),
            "days_to_due": (due - as_of).days if due else None,
            "ageing_days": (as_of - ageing_base).days if ageing_base
            else None,
            "flags": flags, "next_action": next_action,
        })
    for bucket in by_scheme.values():
        for k in ("expected", "credited", "stuck"):
            bucket[k] = _r2(bucket[k])
    summary = {
        "total": len(rows),
        "open": sum(1 for r in rows if r["open"]),
        "expected_total": _r2(totals["expected"]),
        "claimed_total": _r2(totals["claimed"]),
        "credited_total": _r2(totals["credited"]),
        "stuck_total": _r2(totals["stuck"]),
        "incentives_stuck": _r2(sum(
            r["stuck_amount"] for r in rows
            if r["scheme"] not in REFUND_SCHEMES)),
        "refunds_stuck": _r2(sum(
            r["stuck_amount"] for r in rows
            if r["scheme"] in REFUND_SCHEMES)),
        "scrip_expiring_amount": _r2(expiring_amount),
        "scrip_expiring_count": expiring_count,
        "scrip_expired_count": expired_count,
        "by_scheme": by_scheme,
    }
    return {"rows": rows, "summary": summary}


def _rfd_draft(ws, row, due):
    evidence = row.get("evidence") or []
    ev = "; ".join(str(e.get("label") if isinstance(e, dict) else e)
                   for e in evidence) or "supporting documents (attach)"
    return (
        f"Draft only -- human to review and file. Re: RFD deficiency memo "
        f"for ARN {row.get('arn') or '(ARN)'} ({ws['client']}, "
        f"IEC {ws.get('iec') or '(IEC)'}), category "
        f"{_norm_key(row.get('category')) or 'other'}, amount "
        f"Rs {_r2(_f(row.get('amount')) or 0):,.0f}. Internal reply "
        f"target {due or '(set date)'} (memo + configurable window; "
        f"confirm the statutory position). We submit: {ev}. A fresh "
        f"RFD-01 is to be filed by a human after the RFD-03 deficiency, "
        f"per Rule 89 process; RFD-02 acknowledgement / order timelines "
        f"to be tracked on the portal.")


def evaluate_rfd(rows_in, ws, as_of, rules):
    rows = []
    open_count = overdue_count = 0
    amount_open = 0.0
    for r in rows_in:
        memo = _d(r.get("memo_date"))
        due = _d(r.get("reply_due_date"))
        due_source = "input" if due else None
        if due is None and memo:
            due = memo + timedelta(
                days=int(rules["rfd_reply_window_days"]))
            due_source = "internal_target_memo_plus_window"
        status = _norm_key(r.get("status")) or "open"
        is_open = status in RFD_OPEN
        overdue = bool(is_open and due and due < as_of)
        amount = _r2(_f(r.get("amount")) or 0.0)
        if is_open:
            open_count += 1
            amount_open += amount
        if overdue:
            overdue_count += 1
        flags = (["overdue"] if overdue else []) + \
            (["open"] if is_open else [])
        rows.append({
            **{k: r.get(k) for k in (
                "id", "arn", "owner", "provenance", "note")},
            "category": _norm_key(r.get("category")) or "other",
            "memo_date": _iso(memo), "reply_due_date": _iso(due),
            "reply_due_source": due_source,
            "reply_due_label": "Internal target (configurable window), "
                               "confirm statutory date",
            "status": status, "open": is_open, "overdue": overdue,
            "amount": amount,
            "evidence": r.get("evidence") or [],
            "ageing_days": (as_of - memo).days if memo else None,
            "days_to_due": (due - as_of).days if due else None,
            "flags": flags,
            "reply_draft": _rfd_draft(ws, r, _iso(due)),
            "next_action": ("File fresh RFD-01 with reply (human) and "
                            "record ARN." if is_open else
                            "Track RFD-02 acknowledgement / order."),
        })
    summary = {"total": len(rows), "open": open_count,
               "overdue": overdue_count,
               "amount_open": _r2(amount_open)}
    return {"rows": rows, "summary": summary}


AGEING_LABELS = ("current", "1-90", "91-180", "181-365", ">365")


def _ageing_label(overdue_days):
    if overdue_days is None or overdue_days <= 0:
        return "current"
    if overdue_days <= 90:
        return "1-90"
    if overdue_days <= 180:
        return "91-180"
    if overdue_days <= 365:
        return "181-365"
    return ">365"


def evaluate_realizations(rows_in, ws, as_of, rules, contacts=None):
    rows = []
    buckets = {label: {"label": label, "amount": 0.0, "count": 0}
               for label in AGEING_LABELS}
    open_amount = overdue_amount = due_30_amount = 0.0
    ebrc_pending = ebrc_pending_amount = 0
    caution_count = 0
    for r in rows_in:
        amount = _r2(_f(r.get("amount_inr")) or 0.0)
        realized = _f(r.get("realized_inr"))
        receipts = r.get("receipts") if isinstance(
            r.get("receipts"), list) else []
        if realized is None and receipts:
            realized = sum(_f(x.get("amount_inr") or x.get("amount"))
                           or 0.0 for x in receipts
                           if isinstance(x, dict))
        realized = _r2(realized or 0.0)
        writeoff = _f(r.get("writeoff_approved_amount"))
        if writeoff is None and _bool(r.get("writeoff_approved")):
            writeoff = _f(r.get("writeoff_amount"))
        writeoff = _r2(writeoff or 0.0)
        outstanding = _r2(max(amount - realized - writeoff, 0.0))
        shipment = _d(r.get("shipment_date")) or _d(r.get("invoice_date"))
        currency = str(r.get("currency") or "").strip().upper() or None
        inr = bool(_bool(r.get("inr_invoiced"))) or currency == "INR"
        months = int(rules["realization_months_inr"] if inr
                     else rules["realization_months"])
        due = _d(r.get("due_date"))
        due_source = "input_override" if due else None
        if due is None and shipment:
            due = add_months(shipment, months)
            due_source = f"shipment_plus_{months}_months"
        extension = _d(r.get("extension_until"))
        effective = max([d for d in (due, extension) if d], default=None)
        overdue_days = (as_of - effective).days if (
            effective and outstanding > 0) else None
        is_overdue = bool(overdue_days and overdue_days > 0)
        caution = bool(overdue_days is not None and overdue_days
                       > int(rules["caution_overdue_days"]))
        ebrc_no = str(r.get("ebrc_no") or "").strip() or None
        ebrc_pend = bool(realized > 0 and not ebrc_no)
        status = _norm_key(r.get("status"))
        if outstanding <= 0:
            state = "closed"
        elif caution:
            state = "caution_risk"
        elif is_overdue:
            state = "overdue"
        elif realized > 0:
            state = "partial"
        else:
            state = "open"
        flags = []
        if is_overdue:
            flags.append("overdue")
        if caution:
            flags.append("caution_risk")
            caution_count += 1
        if ebrc_pend:
            flags.append("ebrc_pending")
            ebrc_pending += 1
            ebrc_pending_amount += realized
        if extension and due and extension > due:
            flags.append("extension_recorded")
        if 0 < outstanding <= float(
                rules["declaration_closure_limit_inr"]):
            flags.append("declaration_closure_screening")
        label = _ageing_label(overdue_days if outstanding > 0 else None)
        if outstanding > 0:
            buckets[label]["amount"] += outstanding
            buckets[label]["count"] += 1
            open_amount += outstanding
            if is_overdue:
                overdue_amount += outstanding
            elif effective and 0 <= (effective - as_of).days <= int(
                    rules["due_soon_days"]):
                due_30_amount += outstanding
                flags.append("due_in_30")
        contact, fuzzy = _contact_view(contacts, r.get("buyer"))
        buyer = r.get("buyer") or "buyer"
        chase = (
            f"Draft only -- human to send. Dear {buyer}, export proceeds "
            f"of Rs {outstanding:,.0f} remain outstanding against invoice "
            f"{r.get('invoice_no') or '(invoice)'} / shipping bill "
            f"{r.get('shipping_bill_no') or '(SB)'} (due "
            f"{_iso(effective) or 'per terms'}). Please remit / share "
            f"remittance proof so we can close EDPMS and e-BRC. -- "
            f"{ws['client']}")
        ad_draft = (
            f"Draft only -- human to send to AD bank "
            f"{ws.get('ad_bank') or '(AD bank)'}"
            f"{' ' + str(ws['ad_branch']) if ws.get('ad_branch') else ''}"
            f": request screening of extension / reduction / write-off "
            f"for invoice {r.get('invoice_no') or '(invoice)'} / SB "
            f"{r.get('shipping_bill_no') or '(SB)'}, outstanding "
            f"Rs {outstanding:,.0f}, due {_iso(effective) or '(date)'}"
            f"{', >1 year past due (caution-risk screening)' if caution else ''}"
            f". Reasoned request with evidence to be approved by a human; "
            f"AD bank decides.")
        rows.append({
            **{k: r.get(k) for k in (
                "id", "invoice_no", "shipping_bill_no", "buyer",
                "invoice_date", "terms", "fira_ref", "provenance",
                "note")},
            "shipment_date": _iso(_d(r.get("shipment_date"))),
            "currency": currency, "inr_invoiced": inr,
            "amount_inr": amount, "realized_inr": realized,
            "receipts": receipts,
            "writeoff_amount": _r2(_f(r.get("writeoff_amount")) or 0.0),
            "writeoff_approved_amount": writeoff,
            "outstanding_inr": outstanding,
            "realized_pct": round(100.0 * realized / amount, 1)
            if amount else None,
            "due_date": _iso(due), "due_source": due_source,
            "realization_months": months,
            "extension_until": _iso(extension),
            "effective_due_date": _iso(effective),
            "overdue_days": overdue_days if is_overdue else 0,
            "ageing_bucket": label, "state": state, "status": status,
            "caution_risk": caution, "ebrc_pending": ebrc_pend,
            "ebrc_no": ebrc_no, "ebrc_date": r.get("ebrc_date"),
            "edpms_status": _norm_key(r.get("edpms_status")) or None,
            "contact": contact, "contact_candidate": fuzzy,
            "flags": flags, "chase_draft": chase,
            "ad_bank_draft": ad_draft,
            "next_action": (
                "Escalate: >1yr past due -- further exports only on full "
                "advance/irrevocable LC screening; AD-bank reasoned "
                "request (human)." if caution else
                "Chase buyer and/or AD-bank extension request (human)."
                if is_overdue else
                "Generate e-BRC on DGFT from bank data / collect FIRA."
                if ebrc_pend else
                "Track receipt before due date." if outstanding > 0
                else "Closed; retain e-BRC/FIRA evidence."),
        })
    ageing = [{**buckets[label],
               "amount": _r2(buckets[label]["amount"])}
              for label in AGEING_LABELS]
    summary = {
        "total": len(rows),
        "open": sum(1 for r in rows if r["outstanding_inr"] > 0),
        "open_amount": _r2(open_amount),
        "overdue_amount": _r2(overdue_amount),
        "overdue_count": sum(1 for r in rows
                             if "overdue" in r["flags"]),
        "due_in_30_amount": _r2(due_30_amount),
        "ebrc_pending": ebrc_pending,
        "ebrc_pending_amount": _r2(ebrc_pending_amount),
        "caution_risk_count": caution_count,
        "ageing_buckets": ageing,
    }
    return {"rows": rows, "summary": summary, "ageing_buckets": ageing}


def evaluate_obligations(rows_in, as_of, rules):
    rows = []
    open_count = overdue_count = expiring_count = 0
    eo_remaining_total = 0.0
    for r in rows_in:
        otype = _norm_obligation_type(r.get("type"))
        deadline = _d(r.get("deadline")) or _d(r.get("valid_until"))
        eo_required = _f(r.get("eo_required"))
        eo_fulfilled = _r2(_f(r.get("eo_fulfilled")) or 0.0)
        eo_remaining = _r2(max((eo_required or 0.0) - eo_fulfilled, 0.0)) \
            if eo_required is not None else None
        status = _norm_key(r.get("status")) or "open"
        done = status in ("completed", "fulfilled", "closed", "done",
                          "renewed") or (
            eo_required is not None and eo_remaining == 0
            and status not in ("open",))
        days = (deadline - as_of).days if deadline else None
        overdue = bool(not done and days is not None and days < 0)
        expiring = bool(not done and days is not None and 0 <= days
                        <= int(rules["obligation_expiring_days"]))
        if not done:
            open_count += 1
            if eo_remaining:
                eo_remaining_total += eo_remaining
        if overdue:
            overdue_count += 1
        if expiring:
            expiring_count += 1
        flags = (["overdue"] if overdue else []) + \
            (["expiring"] if expiring else []) + \
            (["eo_shortfall"] if eo_remaining and not done else [])
        state = "completed" if done else "overdue" if overdue else \
            "expiring" if expiring else "open"
        rows.append({
            **{k: r.get(k) for k in (
                "id", "ref", "valid_from", "owner", "provenance",
                "note")},
            "type": otype, "valid_until": _iso(_d(r.get("valid_until"))),
            "deadline": _iso(deadline), "status": status,
            "state": state, "done": done,
            "eo_required": _r2(eo_required)
            if eo_required is not None else None,
            "eo_fulfilled": eo_fulfilled,
            "eo_remaining": eo_remaining,
            "eo_pct": round(100.0 * eo_fulfilled / eo_required, 1)
            if eo_required else None,
            "days_to_deadline": days, "overdue": overdue,
            "expiring": expiring, "flags": flags,
            "next_action": (
                "Renew/complete before deadline (human); expired LUT/IEC "
                "blocks zero-rating/exports screening."
                if overdue or expiring else
                "Track EO fulfilment against authorisation terms."
                if eo_remaining else "Monitor deadline."),
        })
    summary = {"total": len(rows), "open": open_count,
               "overdue": overdue_count, "expiring": expiring_count,
               "eo_remaining_total": _r2(eo_remaining_total)}
    return {"rows": rows, "summary": summary}


# --------------------------------------------------------------------------
# Workspace normalisation + evaluation
# --------------------------------------------------------------------------

_ROW_KEY_FIELDS = {
    "checklist": ("key",),
    "shipments": ("invoice_no", "shipping_bill_no", "fob_inr"),
    "incentives": ("scheme", "ref", "expected_amount"),
    "rfd_deficiencies": ("arn", "memo_date", "category"),
    "realizations": ("invoice_no", "shipping_bill_no", "amount_inr"),
    "obligations": ("type", "ref", "deadline", "valid_until"),
}
_ROW_PREFIX = {"shipments": "ship", "incentives": "inc",
               "rfd_deficiencies": "rfd", "realizations": "real",
               "obligations": "obl"}


def _row_sig(collection: str, row: Dict) -> str:
    parts = []
    for field in _ROW_KEY_FIELDS[collection]:
        val = row.get(field)
        if field in ("fob_inr", "expected_amount", "amount_inr"):
            val = _r2(_f(val) or 0.0)
        elif field in ("memo_date", "deadline", "valid_until"):
            val = _iso(_d(val))
        elif field == "scheme":
            val = _norm_scheme(val)
        elif field == "type":
            val = _norm_obligation_type(val)
        elif isinstance(val, str):
            val = val.strip().lower()
        parts.append(val)
    return _sig(collection, *parts)


def _row_id(collection: str, row: Dict) -> str:
    if row.get("id"):
        return str(row["id"])
    return f"{_ROW_PREFIX.get(collection, collection[:4])}-" \
           f"{_row_sig(collection, row)[:10]}"


def _signoff_view(signoff_in: Any) -> Dict[str, Any]:
    signoff = dict(signoff_in or {})

    def person(val):
        if not val:
            return None
        if isinstance(val, dict):
            if not val.get("name"):
                return None
            return {"name": val.get("name"),
                    "date": _iso(_d(val.get("date") or val.get("at")))}
        return {"name": str(val), "date": None}

    preparer, reviewer = person(signoff.get("preparer")), \
        person(signoff.get("reviewer"))
    return {"preparer": preparer, "reviewer": reviewer,
            "preparer_name": preparer["name"] if preparer else None,
            "reviewer_name": reviewer["name"] if reviewer else None,
            "complete": bool(preparer and reviewer)}


def _normalise_workspace(ws: Dict) -> Dict:
    if not isinstance(ws, dict) or not ws.get("client"):
        raise ValueError("Each workspace needs client")
    fy_start = parse_fy(ws.get("fy") or ws.get("fy_start"))
    if fy_start is None:
        raise ValueError(f"Workspace {ws.get('client')} needs fy")
    out = copy.deepcopy(ws)
    out["client"] = str(ws["client"]).strip()
    out["fy"] = fy_label(fy_start)
    out["fy_start"] = fy_start
    out["iec"] = str(ws.get("iec") or "").strip().upper() or None
    gstins = ws.get("gstins") or ([ws["gstin"]] if ws.get("gstin")
                                  else [])
    if isinstance(gstins, str):
        gstins = [g.strip() for g in re.split(r"[;,\s]+", gstins)
                  if g.strip()]
    out["gstins"] = [str(g).strip().upper() for g in gstins]
    for coll in COLLECTIONS:
        rows = out.get(coll) or []
        if not isinstance(rows, list):
            raise ValueError(f"{coll} must be a list")
        out[coll] = [dict(r or {}) for r in rows]
    provided = {_norm_key(r.get("key")): r for r in out["checklist"]
                if r.get("key")}
    checklist = []
    for key, label, area in CHECKLIST_DEFS:
        row = provided.pop(key, {})
        checklist.append({
            "key": key, "label": row.get("label") or label,
            "area": row.get("area") or area,
            "done": _bool(row.get("done")) if "done" in row else None,
            "owner": row.get("owner"), "due_date": row.get("due_date"),
            **{k: v for k, v in row.items()
               if k not in ("key", "label", "area", "done", "owner",
                            "due_date")},
        })
    checklist.extend(provided.values())
    out["checklist"] = checklist
    for coll in COLLECTIONS[1:]:
        for row in out[coll]:
            row.setdefault("id", _row_id(coll, row))
    out["signoff"] = dict(out.get("signoff") or {})
    out["rules"] = dict(out.get("rules") or {})
    out["audit_trail"] = list(out.get("audit_trail") or [])
    return out


def _normalise_dataset(dataset: Dict) -> List[Dict]:
    if not isinstance(dataset, dict):
        raise ValueError("Dataset must be a JSON object")
    workspaces = dataset.get("workspaces")
    if workspaces is None and dataset.get("client"):
        workspaces = [dataset]
    if not isinstance(workspaces, list) or not workspaces:
        raise ValueError("Dataset needs client + fy (or workspaces[])")
    return [_normalise_workspace(ws) for ws in workspaces]


def _validate_workspace(ws: Dict) -> List[Dict]:
    errors = []

    def err(coll, idx, message):
        errors.append({"collection": coll, "row": idx + 1,
                       "message": message})

    for i, row in enumerate(ws["shipments"]):
        if not row.get("invoice_no") and not row.get("shipping_bill_no"):
            err("shipments", i, "missing invoice_no/shipping_bill_no")
    for i, row in enumerate(ws["incentives"]):
        if _norm_scheme(row.get("scheme")) not in SCHEMES:
            err("incentives", i,
                f"scheme must be one of {SCHEMES}")
        if _f(row.get("expected_amount")) is None and \
                _f(row.get("claimed_amount")) is None:
            err("incentives", i, "missing expected/claimed amount")
    for i, row in enumerate(ws["rfd_deficiencies"]):
        if not row.get("arn"):
            err("rfd_deficiencies", i, "missing arn")
        if not _d(row.get("memo_date")):
            err("rfd_deficiencies", i, "missing memo_date")
    for i, row in enumerate(ws["realizations"]):
        if not row.get("invoice_no") and not row.get("shipping_bill_no"):
            err("realizations", i, "missing invoice_no/shipping_bill_no")
        if _f(row.get("amount_inr")) is None:
            err("realizations", i, "missing amount_inr")
        if not _d(row.get("shipment_date")) and \
                not _d(row.get("invoice_date")):
            err("realizations", i, "missing shipment/invoice date")
    for i, row in enumerate(ws["obligations"]):
        if _norm_obligation_type(row.get("type")) not in OBLIGATION_TYPES:
            err("obligations", i,
                f"type must be one of {OBLIGATION_TYPES}")
    return errors


def _urgency(due: Optional[date], as_of: date, caution=False):
    if due is None:
        return "open", 1.0, None
    days = (due - as_of).days
    if days < 0:
        return "overdue", (4.0 if caution else 3.0), days
    if days <= 7:
        return "due_7", 2.0, days
    if days <= 30:
        return "due_30", 1.5, days
    return "open", 1.0, days


def evaluate_workspace(ws_in: Dict, as_of: Any = None,
                       contacts: Optional[List[Dict]] = None,
                       rules: Optional[Dict] = None) -> Dict[str, Any]:
    ws = _normalise_workspace(ws_in)
    as_of_date = _as_of(as_of, ws)
    merged_rules = {**RULES, **(rules or {}), **ws["rules"]}
    shipments = evaluate_shipments(ws["shipments"], ws, as_of_date,
                                   merged_rules)
    incentives = evaluate_incentives(ws["incentives"], as_of_date,
                                     merged_rules)
    rfd = evaluate_rfd(ws["rfd_deficiencies"], ws, as_of_date,
                       merged_rules)
    realization = evaluate_realizations(ws["realizations"], ws,
                                        as_of_date, merged_rules,
                                        contacts=contacts)
    obligations = evaluate_obligations(ws["obligations"], as_of_date,
                                       merged_rules)
    signoff = _signoff_view(ws["signoff"])
    obl = {r["type"]: r for r in obligations["rows"]}

    def obligation_ok(otype):
        row = obl.get(otype)
        if row is None:
            return None
        return not row["overdue"]

    lut_needed = any("lut" in r["schemes"] for r in shipments["rows"]) \
        or "lut" in obl
    derived = {
        "iec_updated": obligation_ok("iec_update"),
        "ad_code_registered": obligation_ok("ad_code")
        if "ad_code" in obl else bool(ws.get("ad_code")),
        "lut_valid": obligation_ok("lut") if lut_needed else True,
        "shipments_reconciled": bool(shipments["rows"]) and not any(
            m["type"] not in ("missing_egm",)
            for r in shipments["rows"] for m in r["mismatches"]),
        "egm_complete": bool(shipments["rows"])
        and shipments["summary"]["missing_egm"] == 0,
        "incentives_claimed": all(
            r["status"] != "expected" for r in incentives["rows"]),
        "igst_refunds_tracked": all(
            r["status"] != "expected" for r in incentives["rows"]
            if r["scheme"] in REFUND_SCHEMES),
        "rfd_deficiencies_cleared": rfd["summary"]["open"] == 0,
        "realization_current":
            realization["summary"]["overdue_amount"] == 0,
        "ebrc_complete": realization["summary"]["ebrc_pending"] == 0,
        "obligations_current": obligations["summary"]["overdue"] == 0,
        "signoff_complete": signoff["complete"],
    }
    checklist = []
    for row in ws["checklist"]:
        key = row["key"]
        manual = row.get("done")
        done = manual if manual is not None else bool(derived.get(key))
        checklist.append({
            "key": key, "label": row.get("label"), "area": row.get("area"),
            "done": done,
            "done_source": "manual" if manual is not None else "derived",
            "blocking": key in BLOCKING_CHECKLIST,
            "owner": row.get("owner"), "due_date": row.get("due_date"),
        })

    # --- Exceptions (ranked rupees x urgency) ---
    exceptions = []

    def add(category, title, amount, due, next_action, evidence, ref,
            row_id, caution=False):
        urgency, weight, days = _urgency(due, as_of_date, caution)
        exceptions.append({
            "id": f"exc-{_sig(category, row_id, ref)[:10]}",
            "category": category, "title": title,
            "amount": _r2(amount), "due_date": _iso(due),
            "days_to_due": days, "urgency": urgency,
            "score": round(max(_r2(amount), 1.0) * weight, 2),
            "state": "overdue" if urgency == "overdue" else "open",
            "next_action": next_action, "evidence": evidence,
            "ref": ref, "client": ws["client"], "iec": ws["iec"],
        })

    for r in shipments["rows"]:
        ref = r.get("shipping_bill_no") or r.get("invoice_no")
        if "missing_egm" in r["flags"]:
            add("missing_egm",
                f"EGM missing after LEO: {ref}", r["fob_inr"],
                _d(r.get("leo_date")), r["next_action"],
                ["LEO copy", "EGM/export manifest proof"], ref, r["id"])
        other = [m for m in r["mismatches"]
                 if m["type"] != "missing_egm"]
        if other:
            add("sb_mismatch",
                f"Shipping-bill mismatch: {ref} ("
                + ", ".join(m["type"] for m in other) + ")",
                r["fob_inr"], _d(r.get("shipping_bill_date")),
                r["next_action"],
                ["Shipping bill", "GSTR-1 invoice", "GSTR-3B IGST"],
                ref, r["id"])
    for r in incentives["rows"]:
        ref = r.get("ref") or r.get("arn") or r.get("scroll_no")
        if r["expiring"] or r["expired"]:
            add("scrip_expiring",
                f"{'Expired' if r['expired'] else 'Expiring'} e-scrip "
                f"{r.get('scrip_no') or ref or ''}".strip(),
                r["stuck_amount"] or r["basis_amount"],
                _d(r["scrip_expiry"]), r["next_action"],
                ["Scrip ledger", "Scroll copy"], ref, r["id"])
        elif r["open"] and r["stuck_amount"] > 0:
            add("incentive_stuck",
                f"{r['scheme']} stuck: {ref or r['status']}",
                r["stuck_amount"], _d(r["due_date"]),
                r["next_action"],
                ["Shipping bill", "Scroll/ARN", "PFMS/credit proof"],
                ref, r["id"])
    for r in rfd["rows"]:
        if r["open"]:
            add("rfd_deficiency",
                f"RFD deficiency {r['category']}: {r.get('arn')}",
                r["amount"], _d(r["reply_due_date"]), r["next_action"],
                [str(e.get("label") if isinstance(e, dict) else e)
                 for e in r["evidence"]] or ["Deficiency memo RFD-03"],
                r.get("arn"), r["id"])
    for r in realization["rows"]:
        ref = r.get("invoice_no") or r.get("shipping_bill_no")
        if r["outstanding_inr"] > 0 and "overdue" in r["flags"]:
            add("realization_overdue",
                f"Realisation overdue: {ref} ({r.get('buyer') or ''})",
                r["outstanding_inr"], _d(r["effective_due_date"]),
                r["next_action"],
                ["Invoice", "Shipping bill", "EDPMS entry"], ref,
                r["id"], caution=r["caution_risk"])
        if r["ebrc_pending"]:
            add("ebrc_pending", f"e-BRC pending: {ref}",
                r["realized_inr"], None,
                "Generate e-BRC on DGFT from bank remittance data; "
                "collect FIRA from AD bank.",
                ["FIRA", "Bank remittance advice"], ref, r["id"])
    for r in obligations["rows"]:
        if r["overdue"] or r["expiring"]:
            add("obligation_due",
                f"Obligation {'overdue' if r['overdue'] else 'due'}: "
                f"{r['type']} {r.get('ref') or ''}".strip(),
                r["eo_remaining"] or 0.0, _d(r["deadline"]),
                r["next_action"], ["Authorisation/LUT/IEC proof"],
                r.get("ref"), r["id"])
    exceptions.sort(key=lambda e: -e["score"])

    # --- Readiness ---
    blockers, warnings = [], []
    if realization["summary"]["overdue_amount"] > 0:
        blockers.append(
            f"Export realisation overdue Rs "
            f"{realization['summary']['overdue_amount']:,.0f} "
            f"(FEMA period screening)")
    if any(r["overdue"] for r in rfd["rows"]):
        blockers.append("RFD deficiency reply past internal target date")
    for otype, label in (("iec_update", "IEC annual update"),
                         ("lut", "LUT")):
        if obl.get(otype) and obl[otype]["overdue"]:
            blockers.append(f"{label} expired/overdue")
    if shipments["summary"]["missing_egm"]:
        blockers.append(
            f"{shipments['summary']['missing_egm']} shipment(s) missing "
            f"EGM after LEO")
    if incentives["summary"]["scrip_expiring_count"]:
        warnings.append("E-scrip expiring within "
                        f"{merged_rules['scrip_expiring_days']} days")
    if incentives["summary"]["scrip_expired_count"]:
        warnings.append("Expired e-scrip recorded")
    if realization["summary"]["ebrc_pending"]:
        warnings.append("e-BRC pending for realised proceeds")
    if obligations["summary"]["expiring"]:
        warnings.append("Obligation expiring within "
                        f"{merged_rules['obligation_expiring_days']} days")
    if shipments["summary"]["mismatch_rows"]:
        warnings.append("Shipping-bill / GSTR mismatches open")
    if not signoff["complete"]:
        warnings.append("Sign-off incomplete")

    checklist_pct = (100.0 * sum(1 for c in checklist if c["done"])
                     / len(checklist)) if checklist else 0.0
    ship_rows = shipments["rows"]
    shipments_pct = (100.0 * sum(
        1 for r in ship_rows if not r["mismatches"]) / len(ship_rows)
        if ship_rows else 0.0)
    inc_basis = incentives["summary"]["expected_total"]
    incentives_pct = (100.0 * (1 - incentives["summary"]["stuck_total"]
                               / inc_basis) if inc_basis else 100.0)
    real_total = sum(r["amount_inr"] for r in realization["rows"])
    realization_pct = (100.0 * sum(
        r["realized_inr"] + r["writeoff_approved_amount"]
        for r in realization["rows"]) / real_total
        if real_total else 100.0)
    obl_rows = obligations["rows"]
    obligations_pct = (100.0 * sum(1 for r in obl_rows
                                   if not r["overdue"]) / len(obl_rows)
                       if obl_rows else 100.0)
    score = round(0.30 * checklist_pct + 0.20 * shipments_pct
                  + 0.20 * max(incentives_pct, 0.0)
                  + 0.20 * min(realization_pct, 100.0)
                  + 0.10 * obligations_pct, 1)
    blocked = bool(blockers)
    status = "blocked" if blocked else "ready" if score >= 90 \
        else "in_progress"
    readiness = {"score": score, "blocked": blocked, "status": status,
                 "blockers": blockers, "warnings": warnings,
                 "components": {
                     "checklist": round(checklist_pct, 1),
                     "shipments": round(shipments_pct, 1),
                     "incentives": round(max(incentives_pct, 0.0), 1),
                     "realization": round(min(realization_pct, 100.0), 1),
                     "obligations": round(obligations_pct, 1)}}

    # Stuck total is non-overlapping: incentive/refund stuck (all
    # schemes; RFD deficiency amount is the same money as its RFD
    # refund row and is not added again) + realisation outstanding.
    # Scrip-expiring is a subset of incentive stuck; obligation EO
    # remaining is separate. Both are shown, neither is added.
    summary = {
        "stuck_total": _r2(incentives["summary"]["stuck_total"]
                           + realization["summary"]["open_amount"]),
        "stuck_by_category": {
            "incentives": incentives["summary"]["incentives_stuck"],
            "refunds": incentives["summary"]["refunds_stuck"],
            "realization": realization["summary"]["open_amount"],
            "scrip_expiring":
                incentives["summary"]["scrip_expiring_amount"],
            "obligations":
                obligations["summary"]["eo_remaining_total"],
        },
        "shipments_total": shipments["summary"]["total"],
        "shipments_open": shipments["summary"]["open"],
        "exceptions_open": len(exceptions),
        "exceptions_overdue": sum(1 for e in exceptions
                                  if e["state"] == "overdue"),
        "realization_open_amount":
            realization["summary"]["open_amount"],
        "realization_overdue_amount":
            realization["summary"]["overdue_amount"],
        "ebrc_pending": realization["summary"]["ebrc_pending"],
        "incentives_stuck": incentives["summary"]["stuck_total"],
        "scrip_expiring_amount":
            incentives["summary"]["scrip_expiring_amount"],
        "rfd_deficiency_open": rfd["summary"]["open"],
        "obligations_open": obligations["summary"]["open"],
        "signoff_complete": signoff["complete"],
    }
    return {
        "client": ws["client"], "fy": ws["fy"],
        "fy_label": ws["fy"], "iec": ws["iec"],
        "gstins": ws["gstins"], "ad_bank": ws.get("ad_bank"),
        "ad_branch": ws.get("ad_branch"), "ad_code": ws.get("ad_code"),
        "cha": ws.get("cha"), "as_of": _iso(as_of_date),
        "disclaimer": DISCLAIMER, "rules": merged_rules,
        "readiness": readiness, "summary": summary,
        "checklist": checklist, "shipments": shipments,
        "incentives": incentives, "rfd": rfd,
        "realization": realization, "obligations": obligations,
        "exceptions": exceptions, "signoff": signoff,
        "audit_trail": ws["audit_trail"],
    }


# --------------------------------------------------------------------------
# State, import, actions, exports
# --------------------------------------------------------------------------

def _state_path() -> Path:
    return resolve_state_path(Path(os.environ.get("TALLYBRIDGE_PHASE6_STATE")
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
    path = _state_path()
    atomic_write_text(path, json.dumps(state, indent=1, default=str))


def reset_state() -> Dict[str, Any]:
    save_state({"workspaces": {}, "imports": []})
    return {"ok": True, "workspaces": 0}


def _ws_key(client: str, fy_start: int, iec: Optional[str]) -> str:
    return f"{norm_name(client)}|{fy_start}|{(iec or '').upper()}"


def _contacts() -> List[Dict]:
    try:
        from ecosystem_phase2 import load_state as _load_phase2_state
        return _load_phase2_state().get("contacts") or []
    except Exception:
        return []


def _merge_workspace(existing, incoming, source):
    counts: Dict[str, Dict[str, int]] = {}
    if existing is None:
        merged = copy.deepcopy(incoming)
        for coll in COLLECTIONS:
            for row in merged[coll]:
                row.setdefault("provenance", source)
            counts[coll] = {"added": len(merged[coll]),
                            "duplicates": 0, "updated": 0}
        return merged, counts
    merged = copy.deepcopy(existing)
    for field in ("gstins", "ad_bank", "ad_branch", "ad_code", "cha",
                  "as_of"):
        if incoming.get(field):
            merged[field] = incoming[field]
    if incoming.get("rules"):
        merged["rules"] = {**(merged.get("rules") or {}),
                           **incoming["rules"]}
    # Checklist merges by key.
    index = {str(r.get("key")): r for r in merged["checklist"]}
    added = updated = dup = 0
    for row in incoming["checklist"]:
        key = str(row.get("key"))
        if key not in index:
            merged["checklist"].append({**row, "provenance": source})
            index[key] = merged["checklist"][-1]
            added += 1
            continue
        current = index[key]
        before = json.dumps(current, sort_keys=True, default=str)
        for field, value in row.items():
            if value is not None:
                current[field] = value
        if json.dumps(current, sort_keys=True, default=str) == before:
            dup += 1
        else:
            updated += 1
    counts["checklist"] = {"added": added, "duplicates": dup,
                           "updated": updated}
    for coll in COLLECTIONS[1:]:
        seen = {_row_sig(coll, r) for r in merged[coll]}
        added = dup = 0
        for row in incoming[coll]:
            sig = _row_sig(coll, row)
            if sig in seen:
                dup += 1
                continue
            seen.add(sig)
            merged[coll].append(
                {**row, "provenance": row.get("provenance") or source})
            added += 1
        counts[coll] = {"added": added, "duplicates": dup, "updated": 0}
    for role in ("preparer", "reviewer"):
        if incoming["signoff"].get(role) \
                and not merged["signoff"].get(role):
            merged["signoff"][role] = incoming["signoff"][role]
    trail_sigs = {_sig(e.get("type"), e.get("at"), e.get("note"))
                  for e in merged["audit_trail"]}
    for entry in incoming["audit_trail"]:
        sig = _sig(entry.get("type"), entry.get("at"), entry.get("note"))
        if sig not in trail_sigs:
            merged["audit_trail"].append(entry)
            trail_sigs.add(sig)
    return merged, counts


def preview_import(dataset: Dict) -> Dict[str, Any]:
    workspaces = _normalise_dataset(dataset)
    state = load_state()
    preview = []
    for ws in workspaces:
        existing = state["workspaces"].get(
            _ws_key(ws["client"], ws["fy_start"], ws["iec"]))
        _, counts = _merge_workspace(
            _normalise_workspace(existing) if existing else None,
            ws, "preview")
        preview.append({
            "client": ws["client"], "fy": ws["fy"], "iec": ws["iec"],
            "existing": bool(existing), "counts": counts,
            "errors": _validate_workspace(ws),
        })
    return {"workspaces": preview,
            "errors": [e for p in preview for e in p["errors"]],
            "note": "Preview only — nothing stored until commit."}


def commit_import(dataset: Dict, source: str = "import",
                  **kwargs: Any) -> Dict[str, Any]:
    filename = kwargs.get("filename")
    if filename and source == "import":
        source = f"{kwargs.get('provenance') or 'import'}:{filename}"
    workspaces = _normalise_dataset(dataset)
    for ws in workspaces:
        errors = _validate_workspace(ws)
        if errors:
            raise ValueError(
                f"Import validation failed for {ws['client']}: "
                + "; ".join(f"{e['collection']} row {e['row']}: "
                            f"{e['message']}" for e in errors[:5]))
    state = load_state()
    record = {"id": secrets.token_hex(6), "source": source,
              "at": int(time.time()), "workspaces": []}
    for ws in workspaces:
        key = _ws_key(ws["client"], ws["fy_start"], ws["iec"])
        existing = state["workspaces"].get(key)
        merged, counts = _merge_workspace(
            _normalise_workspace(existing) if existing else None,
            ws, source)
        state["workspaces"][key] = merged
        record["workspaces"].append(
            {"client": ws["client"], "fy": ws["fy"], "iec": ws["iec"],
             "counts": counts})
    state.setdefault("imports", []).append(record)
    save_state(state)
    return record


def evaluate_dataset(dataset: Dict, as_of: Any = None) -> Dict[str, Any]:
    workspaces = _normalise_dataset(dataset)
    evaluated = [evaluate_workspace(ws, as_of=as_of, contacts=_contacts())
                 for ws in workspaces]
    if len(evaluated) == 1 and not (isinstance(dataset, dict)
                                    and dataset.get("workspaces")):
        return evaluated[0]
    return {"workspaces": evaluated,
            "as_of": evaluated[0]["as_of"] if evaluated else None}


def evaluate_stored(client: Optional[str] = None, fy: Any = None,
                    iec: Optional[str] = None,
                    as_of: Any = None) -> Dict[str, Any]:
    state = load_state()
    fy_start = parse_fy(fy) if fy else None
    selected = []
    for ws in state["workspaces"].values():
        if client and norm_name(ws.get("client")) != norm_name(client):
            continue
        if fy_start and parse_fy(ws.get("fy")) != fy_start:
            continue
        if iec and str(ws.get("iec") or "").upper() != str(iec).upper():
            continue
        selected.append(ws)
    selected.sort(key=lambda w: (-(parse_fy(w.get("fy")) or 0),
                                 str(w.get("client")),
                                 str(w.get("iec") or "")))
    evaluated = [evaluate_workspace(ws, as_of=as_of, contacts=_contacts())
                 for ws in selected]
    if client and fy_start:
        if not evaluated:
            raise ValueError(f"No workspace for {client} FY "
                             f"{fy_label(fy_start)}"
                             + (f" IEC {iec}" if iec else ""))
        if len(evaluated) > 1:
            raise ValueError(
                f"Multiple IEC workspaces for {client} FY "
                f"{fy_label(fy_start)}; pass iec to select one")
        return evaluated[0]
    return {"workspaces": evaluated,
            "as_of": evaluated[0]["as_of"] if evaluated
            else _iso(_as_of(as_of)),
            "imports": state.get("imports") or []}


def list_workspaces(as_of: Any = None) -> List[Dict]:
    result = evaluate_stored(as_of=as_of)
    return [{
        "client": w["client"], "fy": w["fy"], "fy_label": w["fy_label"],
        "iec": w["iec"], "as_of": w["as_of"],
        "readiness": {
            "score": w["readiness"]["score"],
            "blocked": w["readiness"]["blocked"],
            "status": w["readiness"]["status"],
            "blockers": w["readiness"]["blockers"],
            "warnings": w["readiness"]["warnings"],
        },
        "summary": w["summary"], "signoff": w["signoff"],
    } for w in result["workspaces"]]


def load_demo(as_of: Any = None) -> Dict[str, Any]:
    demo_path = WORKSPACE_ROOT / "sample_data" / "phase6" / \
        "export_desk_demo.json"
    dataset = json.loads(demo_path.read_text())
    record = commit_import(dataset, source="synthetic-demo:"
                           "export_desk_demo.json")
    result = evaluate_stored(as_of=as_of or dataset.get("as_of"))
    return {"import": record, **result,
            "note": "Synthetic demo data — invented names, IEC/GSTINs "
                    "and amounts."}


# --------------------------------------------------------------------------
# CSV import
# --------------------------------------------------------------------------

def _csv_records(text: str) -> List[Dict]:
    if not text or not str(text).strip():
        raise ValueError("CSV text is empty")
    sample = str(text)[:2048]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(str(text)), delimiter=delimiter)
    if not reader.fieldnames:
        raise ValueError("CSV needs a header row (see sample_data/phase6)")
    records = []
    for idx, row in enumerate(reader, start=2):
        rec = {(k or "").strip().lower().replace(" ", "_"):
               (v.strip() if isinstance(v, str) else v)
               for k, v in row.items() if k}
        if any(rec.values()):
            rec["_row"] = idx
            records.append(rec)
    return records


def _pick(rec: Dict, *names: str) -> Any:
    for name in names:
        if rec.get(name) not in (None, ""):
            return rec[name]
    return None


def parse_csv_import(kind: str, text: str, client: str, fy: Any,
                     iec: Optional[str] = None,
                     **kwargs: Any) -> Dict[str, Any]:
    kind = _norm_key(kind)
    kind = {"rfd_deficiencies": "rfd", "realisations": "realizations",
            "realisation": "realizations"}.get(kind, kind)
    if kind not in CSV_KINDS:
        raise ValueError(f"kind must be one of {CSV_KINDS}")
    fy_start = parse_fy(fy)
    if not client or fy_start is None:
        raise ValueError("client and fy are required")
    filename = kwargs.get("filename") or f"{kind}.csv"
    records = _csv_records(text)
    errors, warnings = [], []
    ws: Dict[str, Any] = {
        "client": client, "fy": fy_label(fy_start),
        "iec": iec or kwargs.get("iec"),
        "shipments": [], "incentives": [], "rfd_deficiencies": [],
        "realizations": [], "obligations": [],
    }
    for rec in records:
        row_no = rec["_row"]
        provenance = f"csv:{filename}:row{row_no}"
        try:
            if kind == "shipments":
                if not _pick(rec, "invoice_no", "invoice") and \
                        not _pick(rec, "shipping_bill_no", "sb_no"):
                    raise ValueError("missing invoice_no/shipping_bill_no")
                schemes_raw = _pick(rec, "schemes", "scheme") or ""
                ws["shipments"].append({
                    "invoice_no": _pick(rec, "invoice_no", "invoice"),
                    "invoice_date": rec.get("invoice_date"),
                    "shipping_bill_no": _pick(rec, "shipping_bill_no",
                                              "sb_no"),
                    "shipping_bill_date": _pick(rec,
                                                "shipping_bill_date",
                                                "sb_date"),
                    "port": rec.get("port"),
                    "leo_date": rec.get("leo_date"),
                    "egm_date": rec.get("egm_date"),
                    "buyer": rec.get("buyer"),
                    "country": rec.get("country"),
                    "currency": rec.get("currency"),
                    "fob_inr": _pick(rec, "fob_inr", "fob"),
                    "igst_paid": rec.get("igst_paid"),
                    "gstr1_invoice_no": rec.get("gstr1_invoice_no"),
                    "gstr1_fob_inr": rec.get("gstr1_fob_inr"),
                    "gstr3b_igst": rec.get("gstr3b_igst"),
                    "gstin": rec.get("gstin"),
                    "schemes": [s.strip() for s in re.split(
                        r"[;|/]", str(schemes_raw)) if s.strip()],
                    "status": rec.get("status"),
                    "provenance": provenance})
            elif kind == "incentives":
                scheme = _norm_scheme(rec.get("scheme"))
                if scheme not in SCHEMES:
                    raise ValueError(f"scheme must be one of {SCHEMES}")
                if _f(rec.get("expected_amount")) is None and \
                        _f(rec.get("claimed_amount")) is None:
                    raise ValueError("missing expected/claimed amount")
                ws["incentives"].append({
                    "scheme": scheme,
                    "ref": _pick(rec, "ref", "shipping_bill_no", "sb_no"),
                    "expected_amount": rec.get("expected_amount"),
                    "claimed_amount": rec.get("claimed_amount"),
                    "credited_amount": rec.get("credited_amount"),
                    "scroll_no": rec.get("scroll_no"),
                    "scroll_date": rec.get("scroll_date"),
                    "arn": rec.get("arn"),
                    "claimed_date": rec.get("claimed_date"),
                    "status": rec.get("status"),
                    "scrip_no": rec.get("scrip_no"),
                    "scrip_created_date": rec.get("scrip_created_date"),
                    "scrip_expiry": rec.get("scrip_expiry"),
                    "transferred_to": rec.get("transferred_to"),
                    "due_date": rec.get("due_date"),
                    "provenance": provenance})
            elif kind == "rfd":
                if not rec.get("arn"):
                    raise ValueError("missing arn")
                if not _d(rec.get("memo_date")):
                    raise ValueError("missing memo_date")
                ws["rfd_deficiencies"].append({
                    "arn": rec.get("arn"),
                    "category": rec.get("category"),
                    "memo_date": rec.get("memo_date"),
                    "reply_due_date": rec.get("reply_due_date"),
                    "owner": rec.get("owner"),
                    "status": rec.get("status"),
                    "amount": rec.get("amount"),
                    "evidence": [e.strip() for e in re.split(
                        r"[;|]", str(rec.get("evidence") or ""))
                        if e.strip()],
                    "provenance": provenance})
            elif kind == "realizations":
                if not _pick(rec, "invoice_no", "invoice") and \
                        not _pick(rec, "shipping_bill_no", "sb_no"):
                    raise ValueError("missing invoice_no/shipping_bill_no")
                if _f(_pick(rec, "amount_inr", "amount")) is None:
                    raise ValueError("missing amount_inr")
                if not _d(rec.get("shipment_date")) and \
                        not _d(rec.get("invoice_date")):
                    raise ValueError("missing shipment/invoice date")
                ws["realizations"].append({
                    "invoice_no": _pick(rec, "invoice_no", "invoice"),
                    "shipping_bill_no": _pick(rec, "shipping_bill_no",
                                              "sb_no"),
                    "buyer": rec.get("buyer"),
                    "shipment_date": rec.get("shipment_date"),
                    "invoice_date": rec.get("invoice_date"),
                    "currency": rec.get("currency"),
                    "amount_inr": _pick(rec, "amount_inr", "amount"),
                    "realized_inr": _pick(rec, "realized_inr",
                                          "realised_inr"),
                    "terms": rec.get("terms"),
                    "inr_invoiced": rec.get("inr_invoiced"),
                    "due_date": rec.get("due_date"),
                    "extension_until": rec.get("extension_until"),
                    "writeoff_amount": rec.get("writeoff_amount"),
                    "writeoff_approved": rec.get("writeoff_approved"),
                    "status": rec.get("status"),
                    "ebrc_no": rec.get("ebrc_no"),
                    "ebrc_date": rec.get("ebrc_date"),
                    "fira_ref": rec.get("fira_ref"),
                    "edpms_status": rec.get("edpms_status"),
                    "provenance": provenance})
            else:  # obligations
                otype = _norm_obligation_type(rec.get("type"))
                if otype not in OBLIGATION_TYPES:
                    raise ValueError(
                        f"type must be one of {OBLIGATION_TYPES}")
                ws["obligations"].append({
                    "type": otype, "ref": rec.get("ref"),
                    "valid_from": rec.get("valid_from"),
                    "valid_until": rec.get("valid_until"),
                    "deadline": rec.get("deadline"),
                    "eo_required": rec.get("eo_required"),
                    "eo_fulfilled": rec.get("eo_fulfilled"),
                    "status": rec.get("status"),
                    "owner": rec.get("owner"),
                    "provenance": provenance})
        except ValueError as exc:
            errors.append({"row": row_no, "field": kind,
                           "message": str(exc)})
    rows = sum(len(ws[c]) for c in COLLECTIONS[1:])
    return {"dataset": {"workspaces": [ws]}, "workspace": ws,
            "kind": kind, "client": client, "fy": fy_label(fy_start),
            "iec": ws["iec"], "rows": rows, "errors": errors,
            "warnings": warnings}


ACTION_TYPES = ("checklist", "shipment_status", "incentive_status",
                "rfd_status", "realization_status", "obligation_status",
                "signoff")
_ACTION_COLLECTION = {
    "checklist": "checklist", "shipment_status": "shipments",
    "incentive_status": "incentives", "rfd_status": "rfd_deficiencies",
    "realization_status": "realizations",
    "obligation_status": "obligations",
}


def record_action(action: Dict) -> Dict[str, Any]:
    """Apply one manual action. Never files, sends or transfers."""
    if not isinstance(action, dict):
        raise ValueError("action must be an object")
    client = action.get("client") or ""
    fy_start = parse_fy(action.get("fy"))
    if not client or fy_start is None:
        raise ValueError("client and fy are required")
    kind = _norm_key(action.get("type") or action.get("kind"))
    kind = {"checklist_toggle": "checklist"}.get(kind, kind)
    if kind not in ACTION_TYPES:
        raise ValueError(f"type must be one of {ACTION_TYPES}")
    state = load_state()
    iec = str(action.get("iec") or "").strip().upper() or None
    matches = [(k, w) for k, w in state["workspaces"].items()
               if norm_name(w.get("client")) == norm_name(client)
               and parse_fy(w.get("fy")) == fy_start
               and (iec is None
                    or str(w.get("iec") or "").upper() == iec)]
    if not matches:
        raise ValueError(f"No workspace for {client} FY "
                         f"{fy_label(fy_start)}"
                         + (f" IEC {iec}" if iec else ""))
    if len(matches) > 1:
        raise ValueError("Multiple IEC workspaces; pass iec")
    key, stored = matches[0]
    ws = _normalise_workspace(stored)
    row_id = action.get("id") or action.get("key")

    def find(coll):
        wanted = [row_id, action.get("ref"), action.get("arn"),
                  action.get("invoice_no"),
                  action.get("shipping_bill_no")]
        wanted = [w for w in wanted if w not in (None, "")]
        for row in ws[coll]:
            candidates = {row.get("id"), _row_id(coll, row),
                          _row_sig(coll, row)}
            for field in ("key", "ref", "arn", "invoice_no",
                          "shipping_bill_no", "type"):
                if row.get(field) is not None:
                    candidates.add(row[field])
                    candidates.add(str(row[field]))
            if any(str(w) in {str(c) for c in candidates}
                   for w in wanted):
                return row
        raise ValueError(f"Row {row_id or wanted} not found in {coll}")

    details: Dict[str, Any] = {}
    if kind == "signoff":
        role = _norm_key(action.get("role"))
        if role not in ("preparer", "reviewer"):
            raise ValueError("role must be preparer or reviewer")
        name = str(action.get("name") or "").strip()
        if not name:
            raise ValueError("name is required for signoff")
        ws["signoff"][role] = {
            "name": name,
            "date": action.get("date") or _iso(DEFAULT_AS_OF)}
        details = {"role": role, "name": name}
    else:
        coll = _ACTION_COLLECTION[kind]
        row = find(coll)
        if kind == "checklist":
            done = _bool(action.get("done"))
            if done is None:
                done = not bool(row.get("done"))
            row["done"] = done
            if action.get("owner") is not None:
                row["owner"] = action["owner"]
            if action.get("due_date") is not None:
                row["due_date"] = action["due_date"]
            details = {"key": row["key"], "done": done}
        else:
            status = _norm_key(action.get("status"))
            if not status:
                raise ValueError("status is required")
            valid = {
                "shipment_status": ("draft", "filed", "leo",
                                    "egm_filed", "closed", "cancelled"),
                "incentive_status": INCENTIVE_STATUSES,
                "rfd_status": RFD_STATUSES,
                "realization_status": ("open", "partial", "overdue",
                                       "closed", "written_off"),
                "obligation_status": ("open", "completed", "fulfilled",
                                      "closed", "done", "renewed",
                                      "overdue"),
            }[kind]
            if status not in valid:
                raise ValueError(f"status must be one of {valid}")
            row["status"] = status
            if action.get("note") is not None:
                row["note"] = action["note"]
            details = {"id": row.get("id"), "status": status}
            if kind == "shipment_status":
                for field in ("leo_date", "egm_date",
                              "shipping_bill_no"):
                    if action.get(field) is not None:
                        row[field] = action[field]
                        details[field] = action[field]
            if kind == "realization_status":
                for field in ("realized_inr", "ebrc_no", "ebrc_date",
                              "fira_ref", "edpms_status",
                              "extension_until"):
                    if action.get(field) is not None:
                        row[field] = action[field]
                        details[field] = action[field]
    entry = {"type": kind, "at": int(time.time()),
             "note": action.get("note"), "details": details,
             "by": action.get("by")}
    ws["audit_trail"].append(entry)
    state["workspaces"][key] = ws
    save_state(state)
    return {"ok": True, "client": ws["client"], "fy": ws["fy"],
            "iec": ws["iec"], "type": kind, "details": details,
            "audit_trail": ws["audit_trail"]}


def _csv_content(headers, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue()


def export_pack(client: str, fy: Any, what: str,
                iec: Optional[str] = None,
                as_of: Any = None) -> Dict[str, Any]:
    what = _norm_key(what)
    aliases = {"json": "export_pack_json",
               "export_pack": "export_pack_json",
               "shipments": "shipments_csv",
               "incentives": "incentives_csv", "rfd": "rfd_csv",
               "realization": "realization_csv",
               "realisation": "realization_csv",
               "obligations": "obligations_csv",
               "exceptions": "exceptions_csv"}
    what = aliases.get(what, what)
    if what not in EXPORT_KINDS:
        raise ValueError(f"what must be one of {EXPORT_KINDS}")
    result = evaluate_stored(client=client, fy=fy, iec=iec, as_of=as_of)
    base = f"{_slug(client)}-{_slug(result['fy'])}-{what}"
    if what == "export_pack_json":
        return {"filename": f"{base}.json",
                "content_type": "application/json",
                "content": json.dumps(result, indent=2, default=str)}
    if what == "shipments_csv":
        content = _csv_content(
            ["invoice_no", "invoice_date", "shipping_bill_no",
             "shipping_bill_date", "port", "leo_date", "egm_date",
             "buyer", "country", "currency", "fob_inr", "igst_paid",
             "gstr1_invoice_no", "gstr1_fob_inr", "gstr3b_igst",
             "schemes", "state", "flags", "next_action"],
            [[r["invoice_no"], r["invoice_date"],
              r["shipping_bill_no"], r["shipping_bill_date"], r["port"],
              r["leo_date"], r["egm_date"], r["buyer"], r["country"],
              r["currency"], r["fob_inr"], r["igst_paid"],
              r["gstr1_invoice_no"], r["gstr1_fob_inr"],
              r["gstr3b_igst"], ";".join(r["schemes"]), r["state"],
              ";".join(r["flags"]), r["next_action"]]
             for r in result["shipments"]["rows"]])
    elif what == "incentives_csv":
        content = _csv_content(
            ["scheme", "ref", "expected_amount", "claimed_amount",
             "credited_amount", "stuck_amount", "status", "scroll_no",
             "scroll_date", "arn", "scrip_no", "scrip_created_date",
             "scrip_expiry", "days_to_expiry", "flags", "next_action"],
            [[r["scheme"], r["ref"], r["expected_amount"],
              r["claimed_amount"], r["credited_amount"],
              r["stuck_amount"], r["status"], r["scroll_no"],
              r["scroll_date"], r["arn"], r["scrip_no"],
              r["scrip_created_date"], r["scrip_expiry"],
              r["days_to_expiry"], ";".join(r["flags"]),
              r["next_action"]]
             for r in result["incentives"]["rows"]])
    elif what == "rfd_csv":
        content = _csv_content(
            ["arn", "category", "memo_date", "reply_due_date",
             "reply_due_source", "owner", "status", "amount",
             "ageing_days", "overdue", "next_action"],
            [[r["arn"], r["category"], r["memo_date"],
              r["reply_due_date"], r["reply_due_source"], r["owner"],
              r["status"], r["amount"], r["ageing_days"], r["overdue"],
              r["next_action"]] for r in result["rfd"]["rows"]])
    elif what == "realization_csv":
        content = _csv_content(
            ["invoice_no", "shipping_bill_no", "buyer",
             "shipment_date", "currency", "amount_inr", "realized_inr",
             "outstanding_inr", "due_date", "effective_due_date",
             "overdue_days", "ageing_bucket", "state", "ebrc_no",
             "fira_ref", "edpms_status", "flags", "next_action"],
            [[r["invoice_no"], r["shipping_bill_no"], r["buyer"],
              r["shipment_date"], r["currency"], r["amount_inr"],
              r["realized_inr"], r["outstanding_inr"], r["due_date"],
              r["effective_due_date"], r["overdue_days"],
              r["ageing_bucket"], r["state"], r["ebrc_no"],
              r["fira_ref"], r["edpms_status"], ";".join(r["flags"]),
              r["next_action"]]
             for r in result["realization"]["rows"]])
    elif what == "obligations_csv":
        content = _csv_content(
            ["type", "ref", "valid_from", "valid_until", "deadline",
             "eo_required", "eo_fulfilled", "eo_remaining", "eo_pct",
             "status", "state", "days_to_deadline", "flags",
             "next_action"],
            [[r["type"], r["ref"], r["valid_from"], r["valid_until"],
              r["deadline"], r["eo_required"], r["eo_fulfilled"],
              r["eo_remaining"], r["eo_pct"], r["status"], r["state"],
              r["days_to_deadline"], ";".join(r["flags"]),
              r["next_action"]]
             for r in result["obligations"]["rows"]])
    else:  # exceptions_csv
        content = _csv_content(
            ["id", "category", "title", "amount", "due_date",
             "days_to_due", "urgency", "score", "state", "ref",
             "next_action", "evidence"],
            [[e["id"], e["category"], e["title"], e["amount"],
              e["due_date"], e["days_to_due"], e["urgency"], e["score"],
              e["state"], e["ref"], e["next_action"],
              "; ".join(e["evidence"])]
             for e in result["exceptions"]])
    return {"filename": f"{base}.csv", "content_type": "text/csv",
            "content": content}
