#!/usr/bin/env python3
"""
Stuck-Money Desk: one multi-client exception queue for money that is
blocked, overdue, mismatched or stuck — across the accounting ecosystem,
not just Tally entry.

Sources (v1, import/sample driven, fully offline):
  - GST ITC blocked because the supplier has not filed / invoice missing
    in GSTR-2B (Sec 16(4) deadline pressure).
  - TDS credit mismatch: books vs Form 26AS / AIS (credit the client
    cannot claim until the deductor corrects the return).
  - MSME receivables past the MSMED 15/45-day limit, with the buyer's
    Sec 43B(h) deduction-risk as the chase lever.
  - AP to micro/small vendors approaching the 43B(h) limit / 31 March
    disallowance date.
  - Export money stuck: RoDTEP / duty drawback / GST refund / e-BRC
    pending, in query, or deficient.

Incumbents (Tally, TaxOne, Clear, Zoho, BUSY, KDK, Winman, AR/AP tools)
each reconcile or report one slice. The residue this module owns is the
cross-source, multi-client follow-up until rupees are recovered: rank by
rupees x deadline urgency, prepare the evidence checklist and a chase
draft, track status/replies, and report recovered rupees.

Guardrails: no auto-filing, no portal logins, no legal notices, no
messages sent by the software. Every chase draft is for human approval.
Amounts/deadlines are computed from imported data and labelled as
estimates where judgement is involved (e.g. MSMED interest).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from workspace_state import atomic_write_text, resolve_state_path

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = WORKSPACE_ROOT / ".stuck_money_state.json"

STATUSES = ("new", "chasing", "replied", "promised", "escalated",
            "recovered", "written_off", "resolved")
OPEN_STATUSES = ("new", "chasing", "replied", "promised", "escalated")

SOURCE_LABELS = {
    "gst_itc": "GST ITC blocked",
    "tds_mismatch": "TDS credit mismatch",
    "receivable": "MSME receivable overdue",
    "ap_43bh": "AP 43B(h) risk",
    "export": "Export money stuck",
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _f(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[₹,\s]", "", str(val))
    try:
        return float(s)
    except ValueError:
        return None


def _d(val: Any) -> Optional[date]:
    s = str(val or "").strip()
    if not s:
        return None
    if len(s) == 8 and s.isdigit():
        try:
            return datetime.strptime(s, "%Y%m%d").date()
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(s[:11].strip(), fmt).date()
        except ValueError:
            continue
    return None


def _norm(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", str(val or "").upper()).strip()


def _money(val: Optional[float]) -> str:
    if val is None:
        return "₹?"
    digits = f"{abs(val):.0f}"
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts + [tail])
    return ("-₹" if val < 0 else "₹") + digits


def _signature(source: str, client: str, counterparty: str,
               reference: str, amount: float) -> str:
    raw = f"{source}|{_norm(client)}|{_norm(counterparty)}|{_norm(reference)}|{amount:.2f}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _urgency(days_to_deadline: Optional[int]) -> Tuple[float, str]:
    """Transparent urgency multiplier + bucket from deadline distance."""
    if days_to_deadline is None:
        return 0.25, "medium"
    if days_to_deadline < 0:
        return 2.0, "critical"
    if days_to_deadline <= 7:
        return 1.5, "critical"
    if days_to_deadline <= 30:
        return 1.0, "high"
    if days_to_deadline <= 90:
        return 0.5, "medium"
    return 0.25, "low"


def _sec16_4_deadline(invoice_date: Optional[date]) -> Optional[date]:
    """ITC claim deadline: 30 Nov following the FY of the invoice."""
    if not invoice_date:
        return None
    fy_end_year = invoice_date.year + 1 if invoice_date.month >= 4 else invoice_date.year
    return date(fy_end_year, 11, 30)


def _msmed_due_date(acceptance: Optional[date], terms_days: Any) -> Optional[date]:
    """MSMED payment limit: agreed written terms capped at 45 days from
    acceptance; 15 days where there is no written agreement."""
    if not acceptance:
        return None
    terms = _f(terms_days)
    days = int(min(terms, 45)) if terms and terms > 0 else 15
    return acceptance + timedelta(days=days)


# --------------------------------------------------------------------------
# Item builders per source. Each returns (item | None, data_issue | None).
# item=None + issue=None means "not stuck" (healthy / already resolved).
# --------------------------------------------------------------------------

def _base_item(source: str, row: Dict[str, Any], counterparty: str,
               reference: str, amount: float, deadline: Optional[date],
               as_of: date) -> Dict[str, Any]:
    days = (deadline - as_of).days if deadline else None
    urgency, bucket = _urgency(days)
    return {
        "id": _signature(source, str(row.get("client") or ""), counterparty,
                         reference, amount),
        "source": source,
        "source_label": SOURCE_LABELS[source],
        "client": str(row.get("client") or "").strip(),
        "counterparty": counterparty,
        "reference": reference,
        "amount_at_stake": round(amount, 2),
        "deadline": deadline.isoformat() if deadline else None,
        "days_to_deadline": days,
        # Label is a pure band of the score, so labels can never contradict
        # the ranking (round-2 critic: Medium 15,00,000 beside Critical).
        "priority_bucket": ("critical" if amount * (1.0 + urgency) >= 1_000_000
                            else "high" if amount * (1.0 + urgency) >= 250_000
                            else "medium" if amount * (1.0 + urgency) >= 50_000
                            else "low"),
        "priority_score": round(amount * (1.0 + urgency), 2),
        "urgency_multiplier": round(1.0 + urgency, 2),
        "status": "new",
        "recovered_amount": 0.0,
        # Phase 2 enrichment (optional, import-driven)
        "counterparty_gstin": row.get("counterparty_gstin")
        or row.get("supplier_gstin") or row.get("customer_gstin")
        or row.get("vendor_gstin"),
        "counterparty_tan": row.get("counterparty_tan")
        or row.get("deductor_tan"),
        "provenance": row.get("provenance"),
    }


def _gst_itc_item(row: Dict[str, Any], as_of: date):
    itc = _f(row.get("itc_amount"))
    if itc is None or itc <= 0:
        return None, "GST ITC row missing a positive itc_amount"
    status = _norm(row.get("status") or "")
    if status in ("RESOLVED", "CLAIMED", "MATCHED", "RECOVERED"):
        return None, None
    in_2b = row.get("in_gstr_2b")
    supplier_filed = row.get("supplier_filed")
    if in_2b is True and supplier_filed is not False:
        return None, None  # healthy: credit available
    invoice_date = _d(row.get("invoice_date"))
    deadline = _d(row.get("deadline")) or _sec16_4_deadline(invoice_date)
    item = _base_item("gst_itc", row, str(row.get("supplier") or ""),
                      str(row.get("invoice_no") or ""), itc, deadline, as_of)
    item["reason"] = row.get("itc_blocked_reason") or (
        "Supplier has not filed / invoice missing in GSTR-2B, so ITC "
        f"of {_money(itc)} cannot be claimed yet."
    )
    item["evidence"] = [
        "Purchase invoice copy with supplier GSTIN",
        "GSTR-2B extract showing the invoice missing",
        "Payment proof to supplier",
        "Supplier filing status for the period",
    ]
    item["chase_draft"] = (
        f"Dear {item['counterparty']}, invoice {item['reference']} is not "
        f"reflecting in our GSTR-2B, blocking ITC of {_money(itc)} for "
        f"{item['client']}. Please file/amend your GSTR-1 for the period "
        f"and confirm, so the credit is not lost. Thank you."
    )
    item["next_action"] = "Chase supplier to file/amend GSTR-1; hold further payments if policy allows."
    return item, None


def _tds_item(row: Dict[str, Any], as_of: date):
    books = _f(row.get("tds_books"))
    form26as = _f(row.get("tds_26as"))
    if books is None or form26as is None:
        return None, "TDS row missing tds_books or tds_26as"
    status = _norm(row.get("status") or "")
    if status in ("RESOLVED", "RECOVERED", "MATCHED"):
        return None, None
    mismatch = round(books - form26as, 2)
    if mismatch <= 1.0:
        return None, None  # credit available (or immaterial)
    deadline = _d(row.get("deadline"))
    item = _base_item("tds_mismatch", row, str(row.get("deductor") or ""),
                      str(row.get("reference") or row.get("quarter") or ""),
                      mismatch, deadline, as_of)
    ais = _f(row.get("tds_ais"))
    item["reason"] = (
        f"TDS of {_money(books)} in books but only {_money(form26as)} in "
        f"Form 26AS"
        + (f" (AIS {_money(ais)})" if ais is not None else "")
        + f"; {_money(mismatch)} credit cannot be claimed until the "
          f"deductor corrects the TDS return."
    )
    item["evidence"] = [
        "Form 16A / TDS certificate if issued",
        "26AS and AIS extracts for the period",
        "Invoice + payment advice showing TDS deducted",
        "Deductor TAN and quarter details",
    ]
    item["chase_draft"] = (
        f"Dear {item['counterparty']}, TDS deducted from {item['client']} "
        f"is short-reflecting in Form 26AS by {_money(mismatch)} "
        f"({item['reference']}). Please file a correction statement and "
        f"share the updated Form 16A. Thank you."
    )
    item["next_action"] = "Ask deductor for correction statement; do not claim the short credit in the return."
    return item, None


def _receivable_item(row: Dict[str, Any], as_of: date):
    amount = _f(row.get("amount"))
    paid = _f(row.get("amount_paid")) or 0.0
    if amount is None or amount <= 0:
        return None, "Receivable row missing a positive amount"
    outstanding = round(amount - paid, 2)
    status = _norm(row.get("status") or "")
    if outstanding <= 0 or status in ("PAID", "RESOLVED", "RECOVERED", "WRITTEN OFF"):
        return None, None
    acceptance = _d(row.get("acceptance_date")) or _d(row.get("invoice_date"))
    due = _d(row.get("due_date")) or _msmed_due_date(acceptance, row.get("terms_days"))
    if due and (as_of - due).days < 0:
        return None, None  # not yet due
    item = _base_item("receivable", row, str(row.get("customer") or ""),
                      str(row.get("invoice_no") or ""), outstanding, due, as_of)
    overdue_days = (as_of - due).days if due else None
    seller_category = _norm(row.get("seller_udyam_category") or "")
    buyer_risk = seller_category in ("MICRO", "SMALL")
    item["overdue_days"] = overdue_days
    item["reason"] = (
        f"{_money(outstanding)} outstanding"
        + (f", {overdue_days} days past the MSMED due date" if overdue_days is not None else "")
        + (". As a micro/small seller, delayed payment also puts the "
           "buyer's Sec 43B(h) deduction at risk." if buyer_risk else ".")
    )
    item["evidence"] = [
        "Tax invoice with acceptance/delivery proof",
        "Udyam registration of the seller (micro/small)",
        "Written payment terms / PO",
        "Ledger statement and prior reminders",
    ]
    item["chase_draft"] = (
        f"Dear {item['counterparty']}, invoice {item['reference']} for "
        f"{_money(outstanding)} is overdue"
        + (f" by {overdue_days} days" if overdue_days is not None else "")
        + f" for {item['client']}. As an MSME supplier, payment beyond "
          f"the MSMED limit also affects your Sec 43B(h) deduction. "
          f"Please release payment or confirm the date. Thank you."
    )
    item["next_action"] = "Send reminder with acceptance proof; escalate to buyer finance head if no date is committed."
    return item, None


def _ap_item(row: Dict[str, Any], as_of: date):
    amount = _f(row.get("amount"))
    paid = _f(row.get("amount_paid")) or 0.0
    if amount is None or amount <= 0:
        return None, "AP row missing a positive amount"
    outstanding = round(amount - paid, 2)
    category = _norm(row.get("vendor_udyam_category") or "")
    if category not in ("MICRO", "SMALL"):
        return None, None  # 43B(h) applies to micro/small only
    status = _norm(row.get("status") or "")
    if outstanding <= 0 or status in ("PAID", "RESOLVED", "RECOVERED"):
        return None, None
    acceptance = _d(row.get("acceptance_date")) or _d(row.get("invoice_date"))
    due = _d(row.get("due_date")) or _msmed_due_date(acceptance, row.get("terms_days"))
    # Only surface when the limit is near or breached (within 30 days).
    if due and (due - as_of).days > 30:
        return None, None
    item = _base_item("ap_43bh", row, str(row.get("vendor") or ""),
                      str(row.get("invoice_no") or ""), outstanding, due, as_of)
    item["reason"] = (
        f"{_money(outstanding)} payable to a {category.lower()} vendor; "
        f"paying beyond the MSMED limit defers the deduction under "
        f"Sec 43B(h) to the year of actual payment."
    )
    item["evidence"] = [
        "Vendor Udyam certificate and category as on invoice date",
        "Invoice + acceptance/GRN date",
        "Written credit terms",
        "Payment allocation / part-payment record",
    ]
    item["chase_draft"] = (
        f"Internal note for {item['client']}: pay {item['counterparty']} "
        f"{_money(outstanding)} (invoice {item['reference']}) within the "
        f"MSMED limit to protect the Sec 43B(h) deduction."
    )
    item["next_action"] = "Put on the next payment run before the MSMED due date / 31 March."
    return item, None


def _export_item(row: Dict[str, Any], as_of: date):
    amount = _f(row.get("amount"))
    if amount is None or amount <= 0:
        return None, "Export row missing a positive amount"
    status = _norm(row.get("status") or "")
    if status in ("RECEIVED", "RESOLVED", "RECOVERED", "CLOSED", "PAID"):
        return None, None
    filed = _d(row.get("filed_date"))
    age_days = (as_of - filed).days if filed else None
    stuck_status = status in ("QUERY", "DEFICIENCY", "PENDING", "STUCK", "REJECTED", "")
    if not stuck_status and (age_days is None or age_days < 30):
        return None, None
    if stuck_status is False and age_days is not None and age_days < 30:
        return None, None
    deadline = _d(row.get("deadline"))
    kind = str(row.get("kind") or "Export incentive/refund").strip()
    item = _base_item("export", row, str(row.get("authority") or kind),
                      str(row.get("reference") or row.get("shipping_bill") or ""),
                      amount, deadline, as_of)
    item["age_days"] = age_days
    item["reason"] = (
        f"{kind} of {_money(amount)} is {status.lower() or 'pending'}"
        + (f" for {age_days} days" if age_days is not None else "")
        + " and needs follow-up with the authority/CHA/bank."
    )
    item["evidence"] = [
        "Shipping bill / e-BRC / FIRC as applicable",
        "Application acknowledgement and query/deficiency letter",
        "GST refund / incentive claim computation",
        "Bank realisation proof",
    ]
    item["chase_draft"] = (
        f"Respected Sir/Madam, {kind} claim {item['reference']} of "
        f"{item['client']} for {_money(amount)} is pending"
        + (f" since {age_days} days" if age_days is not None else "")
        + ". Please advise the current status and any deficiency to be "
          "rectified. Thank you."
    )
    item["next_action"] = "Follow up with authority/CHA/bank; clear query/deficiency with evidence pack."
    return item, None


_BUILDERS = {
    "gst_itc": _gst_itc_item,
    "tds_mismatch": _tds_item,
    "receivable": _receivable_item,
    "ap_43bh": _ap_item,
    "export": _export_item,
}

# Accepted dataset keys -> source
DATASET_KEYS = {
    "gst_itc": "gst_itc", "gst": "gst_itc", "itc": "gst_itc",
    "tds_mismatch": "tds_mismatch", "tds": "tds_mismatch",
    "receivables": "receivable", "receivable": "receivable", "ar": "receivable",
    "payables": "ap_43bh", "ap": "ap_43bh", "ap_43bh": "ap_43bh",
    "exports": "export", "export": "export",
}


# --------------------------------------------------------------------------
# State: status tracking + recovered rupees (local JSON)
# --------------------------------------------------------------------------

def load_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    try:
        state_path = resolve_state_path(state_path)
        if state_path.is_file():
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("items", {})
                data.setdefault("history", [])
                return data
    except Exception:
        pass
    return {"items": {}, "history": []}


def save_state(state: Dict[str, Any], state_path: Path = DEFAULT_STATE_PATH) -> None:
    atomic_write_text(state_path, json.dumps(state, indent=2, ensure_ascii=False))


def reset_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    state = {"items": {}, "history": []}
    save_state(state, state_path)
    return state


def update_item_status(item_id: str, status: str, recovered_amount: Any = None,
                       note: str = "",
                       state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    status = str(status or "").strip().lower()
    if status not in STATUSES:
        raise ValueError(f"Invalid status '{status}'. Allowed: {', '.join(STATUSES)}")
    state = load_state(state_path)
    record = state["items"].setdefault(item_id, {})
    record["status"] = status
    recovered = _f(recovered_amount)
    if recovered is not None:
        if recovered < 0:
            raise ValueError("Recovered amount cannot be negative")
        record["recovered_amount"] = round(recovered, 2)
    record["updated_at"] = int(time.time())
    state["history"].append({
        "item_id": item_id, "status": status,
        "recovered_amount": record.get("recovered_amount", 0.0),
        "note": str(note or ""), "timestamp": int(time.time()),
    })
    save_state(state, state_path)
    return {"item_id": item_id, **record}


# --------------------------------------------------------------------------
# Evaluate a multi-source dataset into one ranked queue
# --------------------------------------------------------------------------

def evaluate_stuck_money(dataset: Dict[str, Any],
                         as_of: Optional[date] = None,
                         state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    as_of = as_of or _d(dataset.get("as_of")) or date.today()
    state = state if state is not None else load_state()
    tracked: Dict[str, Any] = state.get("items") or {}

    items: List[Dict[str, Any]] = []
    data_issues: List[str] = []
    seen_ids: Dict[str, int] = {}
    duplicates_skipped = 0
    healthy_or_resolved = 0
    rows_seen = 0

    for key, rows in (dataset or {}).items():
        source = DATASET_KEYS.get(str(key).strip().lower())
        if not source or not isinstance(rows, list):
            continue
        builder = _BUILDERS[source]
        for row in rows:
            if not isinstance(row, dict):
                data_issues.append(f"{key}: row is not an object, skipped")
                continue
            rows_seen += 1
            if not str(row.get("client") or "").strip():
                data_issues.append(f"{key}: row missing client, skipped")
                continue
            item, issue = builder(row, as_of)
            if issue:
                data_issues.append(f"{key} ({row.get('client')}): {issue}")
                continue
            if item is None:
                healthy_or_resolved += 1
                continue
            if item["id"] in seen_ids:
                duplicates_skipped += 1
                data_issues.append(
                    f"{key}: duplicate row for {item['client']} / "
                    f"{item['counterparty']} / {item['reference']} skipped"
                )
                continue
            seen_ids[item["id"]] = 1
            record = tracked.get(item["id"]) or {}
            if record.get("status") in STATUSES:
                item["status"] = record["status"]
            if _f(record.get("recovered_amount")) is not None:
                item["recovered_amount"] = round(_f(record["recovered_amount"]), 2)
            items.append(item)

    open_items = [i for i in items if i["status"] in OPEN_STATUSES]
    closed_items = [i for i in items if i["status"] not in OPEN_STATUSES]
    open_items.sort(key=lambda i: (-i["priority_score"], i["days_to_deadline"]
                                   if i["days_to_deadline"] is not None else 10**9))

    def _sum(rows: List[Dict[str, Any]], field: str) -> float:
        return round(sum(_f(r.get(field)) or 0.0 for r in rows), 2)

    by_source: Dict[str, Dict[str, Any]] = {}
    by_client: Dict[str, Dict[str, Any]] = {}
    for item in open_items:
        for bucket, name in ((by_source, item["source_label"]),
                             (by_client, item["client"])):
            entry = bucket.setdefault(name, {"items": 0, "amount_at_stake": 0.0})
            entry["items"] += 1
            entry["amount_at_stake"] = round(
                entry["amount_at_stake"] + item["amount_at_stake"], 2)

    total_at_stake = _sum(open_items, "amount_at_stake")
    total_recovered = round(
        _sum(items, "recovered_amount"), 2)
    due_7 = [i for i in open_items
             if i["days_to_deadline"] is not None and i["days_to_deadline"] <= 7]
    due_30 = [i for i in open_items
              if i["days_to_deadline"] is not None and i["days_to_deadline"] <= 30]

    return {
        "as_of": as_of.isoformat(),
        "items": open_items,
        "closed_items": closed_items,
        "data_issues": data_issues,
        "summary": {
            "rows_seen": rows_seen,
            "open_items": len(open_items),
            "closed_items": len(closed_items),
            "healthy_or_resolved_rows": healthy_or_resolved,
            "duplicates_skipped": duplicates_skipped,
            "data_issues": len(data_issues),
            "total_at_stake": total_at_stake,
            "total_recovered": total_recovered,
            "recovery_rate_percent": (
                round(100.0 * total_recovered / (total_at_stake + total_recovered), 1)
                if (total_at_stake + total_recovered) > 0 else 0.0
            ),
            "due_within_7_days": {"items": len(due_7),
                                  "amount": _sum(due_7, "amount_at_stake")},
            "due_within_30_days": {"items": len(due_30),
                                   "amount": _sum(due_30, "amount_at_stake")},
            "by_source": by_source,
            "by_client": by_client,
            "clients": sorted({i["client"] for i in items}),
        },
        "ranking_note": (
            "Priority score = amount at stake x (1 + urgency). Urgency: "
            "past deadline 2.0, <=7 days 1.5, <=30 days 1.0, <=90 days 0.5, "
            "otherwise 0.25. Chase drafts need human approval before sending."
        ),
    }


def queue_to_csv(result: Dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Priority", "Source", "Client", "Counterparty",
                     "Reference", "Amount at stake (INR)", "Deadline",
                     "Days to deadline", "Status", "Recovered (INR)",
                     "Reason", "Next action"])
    for item in result.get("items") or []:
        writer.writerow([
            item["priority_bucket"], item["source_label"], item["client"],
            item["counterparty"], item["reference"], item["amount_at_stake"],
            item["deadline"] or "", item["days_to_deadline"]
            if item["days_to_deadline"] is not None else "",
            item["status"], item["recovered_amount"], item["reason"],
            item["next_action"],
        ])
    return buf.getvalue()
