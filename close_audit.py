#!/usr/bin/env python3
"""
Phase 5 of the TallyBridge accounting ecosystem: balance-sheet close
and audit-readiness desk.

Client + financial-year workspace covering trial-balance mapping to
balance-sheet schedules, schedule evidence checklists, MSME delayed-
payment screening (Sec 43B(h) of the Income-tax Act, 1961 / Sec
37(2)(g) of the Income-tax Act, 2025), balance confirmations,
on-account allocation suggestions, PBC (prepared-by-client) tracking,
tax-audit clause readiness, preparer/reviewer sign-off and period
locking with an audit trail.

Screening aid only: nothing here files, submits, sends or opines.
Confirmation letters are drafts for a human to send; clause labels,
form numbers, rates and thresholds are configurable defaults that a
CA must confirm against the applicable Act and current notifications
before acting. All bundled demo data is synthetic.
"""

from __future__ import annotations

import copy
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

from ecosystem_phase2 import match_contact, norm_name, parse_amount, parse_date
from workspace_state import atomic_write_text, resolve_state_path

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = Path(
    os.environ.get("TALLYBRIDGE_PHASE5_STATE")
    or (WORKSPACE_ROOT / ".phase5_state.json"))
DEFAULT_AS_OF = date(2026, 12, 21)
DISCLAIMER = (
    "Screening and readiness aid only, not audit, tax or legal advice "
    "and not an audit opinion. Verify the applicable Act, clause/form "
    "mapping, MSME status, rates and evidence with a CA. Nothing is "
    "filed, submitted or sent automatically; confirmation letters are "
    "drafts for human approval and dispatch.")

# Configurable screening defaults. bank_rate_pct is deliberately None:
# MSME interest screening is only computed when the user supplies the
# RBI-notified bank rate, and is then labelled as an assumption
# (compound interest at 3x bank rate under the MSMED Act is simplified
# to simple interest here and must be recomputed before any claim).
RULES = {
    "variance_pct": 25.0,              # prior-year variance flag
    "variance_material_amount": 100000.0,
    "suspense_age_days": 90,
    "confirmation_followup_days": 21,
    "msme_agreed_cap_days": 45,        # max agreed period
    "msme_default_days": 15,           # no agreement
    "msme_interest_multiplier": 3.0,   # x bank rate
    "bank_rate_pct": None,
    "material_amount": 100000.0,
}

SCHEDULE_KEYS = ("capital", "reserves", "borrowings", "fixed_assets",
                 "inventory", "receivables", "payables", "cash_bank",
                 "statutory_dues", "provisions", "related_party",
                 "contingent")
MAPPING_KEYS = SCHEDULE_KEYS + ("revenue", "expenses", "suspense",
                                "unmapped")
DEBIT_NORMAL = {"fixed_assets", "inventory", "receivables", "cash_bank",
                "expenses"}
CREDIT_NORMAL = {"capital", "reserves", "borrowings", "payables",
                 "statutory_dues", "provisions", "revenue", "contingent"}

SCHEDULE_DEFS = [
    ("capital", "Capital", ["Capital account / share capital register",
                            "Shareholding / proprietor capital proof",
                            "Capital introduction / withdrawal proof"]),
    ("reserves", "Reserves & surplus",
     ["Prior-year signed financials", "Profit appropriation workings",
      "Reserve movement approvals"]),
    ("borrowings", "Borrowings",
     ["Loan sanction letters & agreements", "Lender statements / confirmations",
      "Repayment schedule & interest workings", "Security / charge documents"]),
    ("fixed_assets", "Fixed assets",
     ["Fixed asset register", "Addition / deletion invoices",
      "Depreciation workings", "Physical verification / title proof"]),
    ("inventory", "Inventory",
     ["Stock count sheets", "Valuation workings (cost / NRV)",
      "Slow-moving / obsolete stock review", "Cut-off: last GRN / dispatch"]),
    ("receivables", "Trade receivables & advances",
     ["Ageing schedule", "Customer confirmations", "Subsequent receipts review",
      "Doubtful-debt / ECL provision workings"]),
    ("payables", "Trade payables",
     ["Ageing schedule", "Supplier confirmations / statements",
      "MSME status & Udyam proof", "Subsequent payments review"]),
    ("cash_bank", "Cash & bank",
     ["Bank statements (all accounts)", "Bank reconciliation statements",
      "Cash verification certificate"]),
    ("statutory_dues", "Statutory dues",
     ["GST returns & electronic ledgers", "TDS returns & challans",
      "PF / ESI / professional-tax challans", "Statutory dues ageing"]),
    ("provisions", "Provisions",
     ["Provision workings & assumptions", "Gratuity / leave actuarial report",
      "Board / management approval"]),
    ("related_party", "Related parties",
     ["Related-party list & declarations", "Related-party transaction register",
      "Arm's-length / approval support"]),
    ("contingent", "Contingent liabilities & commitments",
     ["Guarantee / LC documents", "Litigation / dispute status letters",
      "Management representation on contingencies"]),
]

CHECKLIST_DEFS = [
    ("tb_imported", "Trial balance imported and agreed to books", "close"),
    ("prior_tb_loaded", "Prior-year trial balance loaded", "close"),
    ("mapping_complete", "Every ledger mapped to a schedule", "close"),
    ("suspense_cleared", "Suspense / clearing balances cleared", "close"),
    ("bank_reconciliations", "Bank reconciliations reviewed", "cash_bank"),
    ("fixed_asset_register", "Fixed asset register reconciled", "fixed_assets"),
    ("inventory_count", "Inventory count & valuation reviewed", "inventory"),
    ("statutory_reconciliations", "GST / TDS / payroll dues reconciled",
     "statutory_dues"),
    ("msme_screening", "MSME 43B(h) / 37(2)(g) screening reviewed", "payables"),
    ("confirmations_complete", "Balance confirmations complete", "audit"),
    ("pbc_and_clauses", "PBC list and tax-audit clauses ready", "audit"),
    ("signoff_complete", "Preparer and reviewer sign-off recorded", "signoff"),
]
BLOCKING_CHECKLIST = {"mapping_complete", "suspense_cleared",
                      "confirmations_complete", "signoff_complete"}

CLAUSE_DEFS = [
    ("13", "Method of accounting / ICDS adjustments"),
    ("14", "Inventory valuation method"),
    ("17", "Land / building transfer (stamp-duty value)"),
    ("18", "Depreciation (allowable / WDV)"),
    ("21", "40A disallowances (incl. related-party & cash payments)"),
    ("23", "Related-party payments 40A(2)(b)"),
    ("26", "43B / 43B(h) sums payable & MSME disallowance screening"),
    ("31", "Loans / deposits accepted or repaid (269SS / 269T)"),
    ("34", "TDS / TCS compliance"),
    ("40", "Financial ratios & details (companies)"),
    ("44", "GST expenditure break-up / ITC"),
]

CONFIRMATION_STATUSES = ("not_sent", "sent_by_human", "received_agreed",
                         "received_difference", "no_reply", "resolved")
PBC_STATUSES = ("not_requested", "requested", "received", "reviewed",
                "not_applicable")
CLAUSE_STATUSES = ("not_started", "in_progress", "ready", "blocked",
                   "not_applicable")
SCHEDULE_STATUSES = ("not_started", "in_progress", "ready", "blocked",
                     "not_applicable")
COLLECTIONS = ("checklist", "trial_balance", "schedules", "msme_payables",
               "confirmations", "allocations", "pbc", "clauses")
CSV_KINDS = ("trial_balance", "msme", "confirmations", "allocations",
             "pbc", "fixed_assets", "loans")
EXPORT_KINDS = ("close_pack_json", "trial_balance_csv", "schedules_csv",
                "msme_43bh_csv", "confirmations_csv", "allocations_csv",
                "pbc_csv", "clauses_csv")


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


def fy_end(start: int) -> date:
    return date(start + 1, 3, 31)


def regime_for(fy_start: int) -> Dict[str, Any]:
    """Applicable Act / audit form labels (configurable screening)."""
    if fy_start >= 2026:
        return {
            "act": "Income-tax Act, 2025", "year_term": "Tax Year",
            "audit_form": "Form 26", "msme_section": "37(2)(g)",
            "msme_section_label": "Sec 37(2)(g) (2025 Act, successor to "
                                  "43B(h) — confirm mapping)",
            "clause_label": "Tax-audit clauses (Form 26; clause numbers "
                            "carried from Form 3CD as configurable labels)",
            "note": "Tax year 2026-27 onwards: 2025 Act applies. Form / "
                    "clause / section labels are configurable screening "
                    "defaults — CA to confirm notified forms.",
        }
    return {
        "act": "Income-tax Act, 1961", "year_term": "Financial Year",
        "audit_form": "Form 3CD", "msme_section": "43B(h)",
        "msme_section_label": "Sec 43B(h) (1961 Act)",
        "clause_label": "Form 3CD clauses",
        "note": "FY 2025-26 and earlier: 1961 Act applies even if close "
                "work happens after 1 Apr 2026.",
    }


def _as_of(val: Any = None, dataset: Optional[Dict] = None) -> date:
    return _d(val) or _d((dataset or {}).get("as_of")) or DEFAULT_AS_OF


def _norm_key(val: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").strip().lower()).strip("_")


def _norm_entity(val: Any) -> str:
    s = _norm_key(val)
    aliases = {"company": "private_company", "pvt_ltd": "private_company",
               "private_limited": "private_company",
               "proprietor": "proprietorship", "sole_proprietorship":
               "proprietorship", "firm": "partnership"}
    return aliases.get(s, s or "private_company")


# --------------------------------------------------------------------------
# Trial-balance mapping
# --------------------------------------------------------------------------

_SCHEDULE_ALIASES = {
    "share_capital": "capital", "proprietor_capital": "capital",
    "reserves_and_surplus": "reserves", "reserve": "reserves",
    "loans": "borrowings", "loan": "borrowings", "debt": "borrowings",
    "fixed_asset": "fixed_assets", "ppe": "fixed_assets",
    "stock": "inventory", "stocks": "inventory",
    "trade_receivables": "receivables", "debtors": "receivables",
    "trade_payables": "payables", "creditors": "payables",
    "cash_and_bank": "cash_bank", "bank": "cash_bank", "cash": "cash_bank",
    "statutory": "statutory_dues", "duties_and_taxes": "statutory_dues",
    "provision": "provisions", "related_parties": "related_party",
    "contingent_liabilities": "contingent", "income": "revenue",
    "sales": "revenue", "expense": "expenses", "suspense_account": "suspense",
}

# Ordered keyword rules: first match wins, so specific before generic.
_MAPPING_RULES = [
    ("suspense", ("suspense", "clearing account - suspense")),
    ("statutory_dues", ("gst", "tds payable", "tcs payable", "pf payable",
                        "provident fund", "esi", "professional tax",
                        "income tax payable", "advance tax", "duties",
                        "statutory", "input tax", "itc")),
    ("related_party", ("related party", "director current", "director loan",
                       "partner current", "holding company",
                       "subsidiary", "associate company")),
    ("contingent", ("contingent", "bank guarantee", "letter of credit",
                    "guarantee given")),
    ("borrowings", ("term loan", "working capital loan", "cash credit",
                    "overdraft", "debenture", "borrow", "vehicle loan",
                    "loan from", "cc account", "od account")),
    ("capital", ("share capital", "capital account", "proprietor capital",
                 "partners capital", "partner capital", "equity share")),
    ("reserves", ("reserve", "surplus", "retained earnings",
                  "securities premium", "general reserve")),
    ("fixed_assets", ("plant", "machinery", "furniture", "vehicle",
                      "computer", "building", "land", "fixed asset",
                      "accumulated depreciation", "capital work",
                      "equipment", "intangible", "goodwill", "software asset")),
    ("inventory", ("inventory", "stock in hand", "closing stock",
                   "raw material stock", "finished goods", "work in progress",
                   "stores and spares")),
    ("receivables", ("sundry debtor", "trade receivable", "debtors",
                     "receivable", "advances to supplier", "advance to",
                     "loans and advances", "security deposit", "prepaid")),
    ("payables", ("sundry creditor", "trade payable", "creditors",
                  "payable", "accrued expense", "outstanding expense",
                  "salary payable", "wages payable")),
    ("cash_bank", ("cash in hand", "cash account", "bank account", "bank -",
                   "current account - bank", "petty cash", "fixed deposit")),
    ("provisions", ("provision", "gratuity", "leave encashment",
                    "doubtful debt")),
    ("revenue", ("sales", "revenue", "income from", "other income",
                 "interest income", "commission received", "export sales")),
    ("expenses", ("purchase", "salary", "wages", "rent", "depreciation",
                  "interest expense", "interest on loan", "electricity",
                  "freight", "advertis", "repair", "insurance", "travel",
                  "professional fee", "audit fee", "expense", "expenses",
                  "consumption", "power and fuel")),
]


def map_schedule(row: Dict) -> str:
    explicit = _norm_key(row.get("schedule") or row.get("mapped_schedule"))
    explicit = _SCHEDULE_ALIASES.get(explicit, explicit)
    if explicit in MAPPING_KEYS:
        return explicit
    text = f"{row.get('group') or ''} {row.get('ledger') or ''}".lower()
    # Group names from Tally deserve a direct shot first.
    group = _norm_key(row.get("group"))
    group = _SCHEDULE_ALIASES.get(group, group)
    if group in MAPPING_KEYS:
        return group
    for key, words in _MAPPING_RULES:
        if any(w in text for w in words):
            return key
    return "unmapped"


def evaluate_trial_balance(rows_in: List[Dict], as_of: date,
                           rules: Dict) -> Dict[str, Any]:
    rows, totals = [], {"debit": 0.0, "credit": 0.0}
    schedule_totals: Dict[str, Dict[str, Any]] = {}
    for raw in rows_in or []:
        row = dict(raw or {})
        debit = _f(row.get("debit")) or 0.0
        credit = _f(row.get("credit")) or 0.0
        prior_debit = _f(row.get("prior_debit")) or 0.0
        prior_credit = _f(row.get("prior_credit")) or 0.0
        net, prior_net = debit - credit, prior_debit - prior_credit
        mapped = map_schedule(row)
        age_days = row.get("age_days")
        age_days = int(age_days) if str(age_days or "").strip().lstrip("-") \
            .isdigit() else None
        flags: List[str] = []
        if mapped == "unmapped":
            flags.append("unmapped")
        if mapped == "suspense":
            flags.append("suspense")
            if age_days is not None and age_days > rules["suspense_age_days"]:
                flags.append("suspense_ageing")
        if debit < 0:
            flags.append("negative_debit")
        if credit < 0:
            flags.append("negative_credit")
        if debit and credit:
            flags.append("both_debit_and_credit")
        if net == 0:
            flags.append("zero_balance")
        if mapped in DEBIT_NORMAL and net < 0:
            flags.append("abnormal_credit_balance")
        if mapped in CREDIT_NORMAL and net > 0:
            flags.append("abnormal_debit_balance")
        if mapped == "related_party":
            flags.append("related_party")
        if mapped == "contingent":
            flags.append("contingent_in_tb")
        variance = net - prior_net
        variance_pct = (round(variance / abs(prior_net) * 100, 1)
                        if prior_net else None)
        if prior_net == 0 and abs(net) >= rules["variance_material_amount"]:
            flags.append("new_material_ledger")
        elif (variance_pct is not None
              and abs(variance_pct) > rules["variance_pct"]
              and abs(variance) >= rules["variance_material_amount"]):
            flags.append("prior_variance")
        totals["debit"] += debit
        totals["credit"] += credit
        slot = schedule_totals.setdefault(
            mapped, {"debit": 0.0, "credit": 0.0, "net": 0.0, "count": 0})
        slot["debit"] += debit
        slot["credit"] += credit
        slot["net"] += net
        slot["count"] += 1
        rows.append({
            **row,
            "id": row.get("id") or _row_id("trial_balance", row),
            "ledger": row.get("ledger"), "group": row.get("group"),
            "schedule": row.get("schedule"), "mapped_schedule": mapped,
            "debit": _r2(debit), "credit": _r2(credit), "net": _r2(net),
            "prior_debit": _r2(prior_debit),
            "prior_credit": _r2(prior_credit),
            "prior_net": _r2(prior_net), "age_days": age_days,
            "variance_amount": _r2(variance), "variance_pct": variance_pct,
            "flags": flags,
        })
    for slot in schedule_totals.values():
        for k in ("debit", "credit", "net"):
            slot[k] = _r2(slot[k])
    totals = {"debit": _r2(totals["debit"]), "credit": _r2(totals["credit"]),
              "difference": _r2(totals["debit"] - totals["credit"])}
    return {"rows": rows, "totals": totals,
            "schedule_totals": schedule_totals,
            "schedule_totals_net": {k: v["net"]
                                    for k, v in schedule_totals.items()}}


# --------------------------------------------------------------------------
# MSME delayed-payment screening (43B(h) / 37(2)(g))
# --------------------------------------------------------------------------

def _norm_msme_category(val: Any) -> str:
    s = _norm_key(val)
    if s in ("micro", "small", "medium"):
        return s
    if s in ("not_msme", "none", "large", "not_registered"):
        return "not_msme"
    return "unknown"


def _norm_activity(val: Any) -> str:
    s = _norm_key(val)
    if s in ("manufacturer", "manufacturing", "service", "services",
             "trader", "trading"):
        return {"manufacturing": "manufacturer", "services": "service",
                "trading": "trader"}.get(s, s)
    return "unknown"


def evaluate_msme(rows_in: List[Dict], fy_start: int, as_of: date,
                  rules: Dict, bank_rate_pct: Optional[float],
                  section_label: str) -> Dict[str, Any]:
    end = fy_end(fy_start)
    rows = []
    for raw in rows_in or []:
        row = dict(raw or {})
        amount = _f(row.get("amount")) or 0.0
        paid_amount = _f(row.get("paid_amount"))
        paid_date = _d(row.get("paid_date"))
        if paid_amount is None and paid_date:
            paid_amount = amount
        paid_amount = paid_amount or 0.0
        unpaid = max(amount - paid_amount, 0.0)
        category = _norm_msme_category(row.get("category"))
        activity = _norm_activity(row.get("activity"))
        invoice_date = _d(row.get("invoice_date"))
        acceptance = _d(row.get("acceptance_date")) or invoice_date
        agreed = row.get("agreed_days")
        try:
            agreed_days = int(float(agreed)) if agreed not in (None, "") \
                else None
        except (TypeError, ValueError):
            agreed_days = None
        flags: List[str] = []
        if not _d(row.get("acceptance_date")) and invoice_date:
            flags.append("acceptance_date_missing_invoice_used")
        if agreed_days is not None and agreed_days > rules["msme_agreed_cap_days"]:
            flags.append("agreement_capped_at_45_days")
        if category == "medium":
            flags.append("medium_enterprise_outside_screening")
        if category == "unknown":
            flags.append("msme_category_unverified")
        if category == "not_msme":
            flags.append("not_msme")
        if activity == "trader":
            flags.append("trader_activity_outside_screening")
        if activity == "unknown":
            flags.append("activity_unverified")
        if category in ("micro", "small") and not row.get("udyam"):
            flags.append("udyam_missing")
        eligible = (category in ("micro", "small")
                    and activity in ("manufacturer", "service"))
        if acceptance:
            days = (min(agreed_days, rules["msme_agreed_cap_days"])
                    if agreed_days is not None
                    else rules["msme_default_days"])
            due = acceptance + timedelta(days=days)
        else:
            due = None
            flags.append("acceptance_or_invoice_date_missing")
        # State + overdue days.
        if not eligible:
            state = ("verify_category" if category == "unknown"
                     or activity == "unknown" else "not_applicable")
        elif unpaid <= 0 and paid_date and due and paid_date > due:
            state = "paid_late"
        elif unpaid <= 0:
            state = "paid_on_time"
        elif due and as_of > due:
            state = "partially_paid_overdue" if paid_amount else "overdue_unpaid"
        else:
            state = "not_due"
        if unpaid > 0 and due and as_of > due:
            days_overdue = (as_of - due).days
        elif paid_date and due and paid_date > due:
            days_overdue = (paid_date - due).days
        else:
            days_overdue = 0
        # Disallowance screening: eligible sum still unpaid beyond its
        # due date at FY-end. Paid late within the year is not counted;
        # paid after FY-end still counts for the FY-end portion.
        disallowance = 0.0
        if eligible and due and due < end:
            paid_by_fy_end = paid_amount if (paid_date and paid_date <= end) \
                else 0.0
            disallowance = max(amount - paid_by_fy_end, 0.0)
            if disallowance and as_of < end:
                flags.append("projected_if_unpaid_at_fy_end")
        # Interest screening only with a user-supplied bank rate.
        interest = None
        interest_basis = None
        if eligible and days_overdue > 0:
            principal = unpaid if unpaid > 0 else paid_amount
            if bank_rate_pct is None:
                interest_basis = ("Not computed: supply bank_rate_pct "
                                  "(RBI-notified bank rate) to screen "
                                  "interest at 3x bank rate.")
            else:
                rate = rules["msme_interest_multiplier"] * bank_rate_pct
                interest = _r2(principal * rate / 100.0
                               * days_overdue / 365.0)
                interest_basis = (
                    f"Simple-interest screening at {rate:.2f}% p.a. "
                    f"(3 x supplied bank rate {bank_rate_pct}%) for "
                    f"{days_overdue} days on Rs {principal:,.0f}; "
                    "MSMED compound interest must be recomputed.")
        rows.append({
            **row,
            "id": row.get("id") or _row_id("msme_payables", row),
            "vendor": row.get("vendor"), "category": category,
            "activity": activity, "udyam": row.get("udyam"),
            "invoice_date": _iso(invoice_date),
            "acceptance_date": _iso(_d(row.get("acceptance_date"))),
            "agreed_days": agreed_days, "amount": _r2(amount),
            "paid_date": _iso(paid_date), "paid_amount": _r2(paid_amount),
            "unpaid_amount": _r2(unpaid), "due_date": _iso(due),
            "state": state, "eligible": eligible,
            "days_overdue": days_overdue,
            "disallowance_screening": _r2(disallowance),
            "interest_screening": interest,
            "interest_basis": interest_basis,
            "section": section_label, "flags": flags,
            "evidence": row.get("evidence"),
        })
    totals = {
        "amount": _r2(sum(r["amount"] for r in rows)),
        "unpaid_amount": _r2(sum(r["unpaid_amount"] for r in rows)),
        "overdue_amount": _r2(sum(
            r["unpaid_amount"] for r in rows
            if r["state"] in ("overdue_unpaid", "partially_paid_overdue"))),
        "disallowance_screening": _r2(sum(
            r["disallowance_screening"] for r in rows)),
        "interest_screening": (
            None if bank_rate_pct is None else _r2(sum(
                r["interest_screening"] or 0 for r in rows))),
        "bank_rate_pct": bank_rate_pct,
        "eligible_count": sum(1 for r in rows if r["eligible"]),
        "flagged_count": sum(1 for r in rows if r["flags"]),
        "fy_end": _iso(end),
    }
    return {"rows": rows, "totals": totals}


# --------------------------------------------------------------------------
# Confirmations
# --------------------------------------------------------------------------

def _norm_confirmation_status(val: Any) -> str:
    s = _norm_key(val)
    aliases = {"sent": "sent_by_human", "agreed": "received_agreed",
               "received": "received_agreed", "difference":
               "received_difference", "disputed": "received_difference",
               "pending": "not_sent", "no_response": "no_reply",
               "closed": "resolved"}
    s = aliases.get(s, s)
    return s if s in CONFIRMATION_STATUSES else "not_sent"


def _confirmation_draft(client: str, fy: str, row: Dict, state: str) -> str:
    party = row.get("party") or "Sir/Madam"
    balance = _f(row.get("balance")) or 0.0
    kind = row.get("type") or "balance"
    head = (f"Dear {party},\n\nRe: Balance confirmation — {client}, "
            f"FY {fy}\n\n")
    if state == "received_difference":
        confirmed = _f(row.get("confirmed_balance")) or 0.0
        body = (f"Thank you for confirming Rs {confirmed:,.0f} against "
                f"our books balance of Rs {balance:,.0f} ({kind}). "
                "Please share your ledger statement so we can reconcile "
                "the difference of "
                f"Rs {abs(confirmed - balance):,.0f}.")
    elif state in ("sent_by_human", "no_reply"):
        body = (f"This is a gentle reminder on our earlier request to "
                f"confirm the {kind} balance of Rs {balance:,.0f} as per "
                "our books. Please confirm agreement or share your "
                "statement showing the difference.")
    else:
        body = (f"For audit purposes, please confirm the {kind} balance "
                f"of Rs {balance:,.0f} as per our books, or share your "
                "statement showing the difference.")
    return (head + body + "\n\nDraft only — review and send manually; "
            "nothing is sent automatically.")


def evaluate_confirmations(rows_in: List[Dict], client: str, fy: str,
                           as_of: date, rules: Dict,
                           contacts: Optional[List[Dict]] = None
                           ) -> Dict[str, Any]:
    rows = []
    for raw in rows_in or []:
        row = dict(raw or {})
        balance = _f(row.get("balance")) or 0.0
        confirmed = _f(row.get("confirmed_balance"))
        status = _norm_confirmation_status(row.get("status"))
        difference = _r2(confirmed - balance) if confirmed is not None \
            else None
        if status == "resolved":
            state = "resolved"
        elif confirmed is not None and status.startswith("received"):
            state = "received_agreed" if difference == 0 \
                else "received_difference"
        elif status == "received_agreed" and confirmed is None:
            state = "received_agreed"
            difference = 0.0
        else:
            state = status
        sent = _d(row.get("sent_date"))
        received = _d(row.get("received_date"))
        age_days = ((received or as_of) - sent).days if sent else None
        flags = []
        if state == "sent_by_human" and age_days is not None \
                and age_days > rules["confirmation_followup_days"]:
            flags.append("follow_up_due")
        if state == "received_difference" and not row.get("resolution"):
            flags.append("difference_unresolved")
        if state == "no_reply" and not row.get("alternative_procedure"):
            flags.append("alternative_procedure_needed")
        contact_match = None
        if contacts:
            exact, fuzzy = match_contact(
                contacts, str(row.get("party") or ""),
                gstin=row.get("gstin"), tan=row.get("tan"),
                pan=row.get("pan"))
            if exact:
                contact_match = {"matched": True, "contact": exact}
            elif fuzzy:
                contact_match = {"matched": False, "candidate": fuzzy}
        rows.append({
            **row,
            "id": row.get("id") or _row_id("confirmations", row),
            "party": row.get("party"), "type": row.get("type"),
            "balance": _r2(balance),
            "confirmed_balance": _r2(confirmed)
            if confirmed is not None else None,
            "difference": difference, "status": status, "state": state,
            "sent_date": _iso(sent), "received_date": _iso(received),
            "age_days": age_days, "contact": row.get("contact"),
            "contact_match": contact_match,
            "alternative_procedure": row.get("alternative_procedure"),
            "resolution": row.get("resolution"), "flags": flags,
            "draft": None if state in ("received_agreed", "resolved")
            else _confirmation_draft(client, fy, row, state),
        })
    open_states = ("not_sent", "sent_by_human", "received_difference",
                   "no_reply")
    summary = {
        "total": len(rows),
        "open": sum(1 for r in rows if r["state"] in open_states),
        "agreed": sum(1 for r in rows if r["state"] == "received_agreed"),
        "resolved": sum(1 for r in rows if r["state"] == "resolved"),
        "difference_count": sum(
            1 for r in rows if r["state"] == "received_difference"),
        "difference_amount": _r2(sum(
            abs(r["difference"] or 0) for r in rows
            if r["state"] == "received_difference")),
        "open_balance": _r2(sum(r["balance"] for r in rows
                                if r["state"] in open_states)),
        "follow_up_due": sum(1 for r in rows
                             if "follow_up_due" in r["flags"]),
    }
    return {"rows": rows, "summary": summary}


# --------------------------------------------------------------------------
# On-account allocations
# --------------------------------------------------------------------------

def _ageing_bucket(due: Optional[date], as_of: date) -> str:
    if not due:
        return "no_due_date"
    days = (as_of - due).days
    if days <= 0:
        return "not_due"
    if days <= 30:
        return "0_30"
    if days <= 60:
        return "31_60"
    if days <= 90:
        return "61_90"
    return "90_plus"


def _ageing(bills: List[Dict], as_of: date,
            applied: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    buckets = {"not_due": 0.0, "0_30": 0.0, "31_60": 0.0, "61_90": 0.0,
               "90_plus": 0.0, "no_due_date": 0.0}
    applied = applied or {}
    for bill in bills:
        remaining = max((_f(bill.get("amount")) or 0.0)
                        - applied.get(str(bill.get("bill")), 0.0), 0.0)
        buckets[_ageing_bucket(_d(bill.get("due_date")), as_of)] += remaining
    buckets = {k: _r2(v) for k, v in buckets.items()}
    buckets["total"] = _r2(sum(buckets.values()))
    return buckets


def _allocation_suggestions(row: Dict, bills: List[Dict],
                            amount: float) -> List[Dict]:
    suggestions: List[Dict] = []
    if amount <= 0 or not bills:
        return suggestions
    reference = str(row.get("reference") or "").strip().lower()
    # 1) Reference match (bill number quoted in the payment reference).
    if reference:
        for bill in bills:
            bill_no = str(bill.get("bill") or "").strip()
            if bill_no and bill_no.lower() in reference:
                bill_amount = _f(bill.get("amount")) or 0.0
                applied = min(amount, bill_amount)
                exact = abs(bill_amount - amount) < 0.01
                suggestions.append({
                    "bill": bill.get("bill"), "amount": _r2(applied),
                    "confidence": 98 if exact else 85,
                    "method": "reference",
                    "reasons": ["bill number quoted in reference"]
                    + (["exact amount match"] if exact else
                       ["partial against referenced bill"]),
                })
                if exact:
                    return suggestions
    # 2) Exact single-bill amount match.
    for bill in bills:
        if abs((_f(bill.get("amount")) or 0.0) - amount) < 0.01:
            if not any(s["bill"] == bill.get("bill") for s in suggestions):
                suggestions.append({
                    "bill": bill.get("bill"), "amount": _r2(amount),
                    "confidence": 90, "method": "exact_amount",
                    "reasons": ["exact amount match with open bill"]})
            break
    # 3) Exact two-bill combination.
    if not suggestions:
        for i, first in enumerate(bills):
            for second in bills[i + 1:]:
                total = ((_f(first.get("amount")) or 0.0)
                         + (_f(second.get("amount")) or 0.0))
                if abs(total - amount) < 0.01:
                    for bill in (first, second):
                        suggestions.append({
                            "bill": bill.get("bill"),
                            "amount": _r2(_f(bill.get("amount")) or 0.0),
                            "confidence": 80, "method": "exact_combination",
                            "reasons": ["two open bills sum exactly to "
                                        "the on-account amount"]})
                    break
            if suggestions:
                break
    # 4) FIFO by due date (oldest first), partial on the last bill.
    if not suggestions:
        ordered = sorted(
            bills, key=lambda b: (_d(b.get("due_date")) or date.max,
                                  str(b.get("bill") or "")))
        remaining = amount
        for bill in ordered:
            if remaining <= 0:
                break
            bill_amount = _f(bill.get("amount")) or 0.0
            applied = min(remaining, bill_amount)
            if applied > 0:
                suggestions.append({
                    "bill": bill.get("bill"), "amount": _r2(applied),
                    "confidence": 65, "method": "fifo",
                    "reasons": ["oldest due bills first (FIFO)"]
                    + (["partial allocation on last bill"]
                       if applied < bill_amount else [])})
                remaining -= applied
    return suggestions


def evaluate_allocations(rows_in: List[Dict], as_of: date) -> Dict[str, Any]:
    rows = []
    for raw in rows_in or []:
        row = dict(raw or {})
        amount = _f(row.get("amount")) or 0.0
        bills = [dict(b or {}) for b in row.get("bills") or []]
        for bill in bills:
            bill["amount"] = _r2(_f(bill.get("amount")) or 0.0)
            bill["due_date"] = _iso(_d(bill.get("due_date")))
        status = _norm_key(row.get("status")) or "open"
        status = {"pending": "open", "approve": "approved",
                  "reject": "rejected"}.get(status, status)
        if status not in ("open", "approved", "rejected"):
            status = "open"
        suggestions = _allocation_suggestions(row, bills, amount)
        bills_total = _r2(sum(b["amount"] for b in bills))
        flags = []
        if amount > bills_total and bills:
            flags.append("excess_on_account")
        if not bills:
            flags.append("no_open_bills")
        if amount <= 0:
            flags.append("zero_amount")
        ageing_before = _ageing(bills, as_of)
        if status == "approved":
            decided = row.get("decision_bills") or suggestions
            applied = {str(s.get("bill")): _f(s.get("amount")) or 0.0
                       for s in decided}
            basis = "approved allocation"
        elif status == "rejected":
            applied, basis = {}, "rejected — ageing unchanged"
        else:
            applied = {}
            for s in suggestions:
                applied[str(s["bill"])] = applied.get(str(s["bill"]), 0.0) \
                    + s["amount"]
            basis = "simulated from top suggestion"
        rows.append({
            **row,
            "id": row.get("id") or _row_id("allocations", row),
            "party": row.get("party"), "type": row.get("type"),
            "amount": _r2(amount), "date": _iso(_d(row.get("date"))),
            "reference": row.get("reference"), "status": status,
            "bills": bills, "bills_total": bills_total,
            "suggestions": suggestions,
            "suggested_total": _r2(sum(s["amount"] for s in suggestions)),
            "ageing_before": ageing_before,
            "ageing_after": _ageing(bills, as_of, applied),
            "ageing_basis": basis, "flags": flags,
        })
    summary = {
        "total": len(rows),
        "open": sum(1 for r in rows if r["status"] == "open"),
        "approved": sum(1 for r in rows if r["status"] == "approved"),
        "rejected": sum(1 for r in rows if r["status"] == "rejected"),
        "open_amount": _r2(sum(r["amount"] for r in rows
                               if r["status"] == "open")),
        "approved_amount": _r2(sum(r["amount"] for r in rows
                                   if r["status"] == "approved")),
    }
    return {"rows": rows, "summary": summary}


# --------------------------------------------------------------------------
# PBC + clauses + schedules + checklist
# --------------------------------------------------------------------------

def _norm_pbc_status(val: Any) -> str:
    s = _norm_key(val)
    aliases = {"pending": "requested", "open": "requested",
               "done": "reviewed", "na": "not_applicable",
               "n_a": "not_applicable"}
    s = aliases.get(s, s)
    return s if s in PBC_STATUSES else "not_requested"


def evaluate_pbc(rows_in: List[Dict], as_of: date) -> Dict[str, Any]:
    rows = []
    for raw in rows_in or []:
        row = dict(raw or {})
        status = _norm_pbc_status(row.get("status"))
        due = _d(row.get("due_date"))
        done = status in ("received", "reviewed", "not_applicable")
        overdue = bool(due and as_of > due and not done)
        ageing_days = (as_of - due).days if due else None
        if done:
            ageing = "closed"
        elif due is None:
            ageing = "no_due_date"
        elif ageing_days > 30:
            ageing = "overdue_30_plus"
        elif ageing_days > 0:
            ageing = "overdue"
        elif ageing_days >= -7:
            ageing = "due_within_7_days"
        else:
            ageing = "not_due"
        rows.append({
            **row,
            "id": row.get("id") or _row_id("pbc", row),
            "area": row.get("area"), "clause": row.get("clause"),
            "item": row.get("item"), "owner": row.get("owner"),
            "due_date": _iso(due), "status": status,
            "evidence": row.get("evidence"),
            "ageing": ageing, "ageing_days": ageing_days,
            "overdue": overdue,
        })
    summary = {
        "total": len(rows),
        "open": sum(1 for r in rows if r["status"] in
                    ("not_requested", "requested")),
        "overdue": sum(1 for r in rows if r["overdue"]),
        "received": sum(1 for r in rows if r["status"] == "received"),
        "reviewed": sum(1 for r in rows if r["status"] == "reviewed"),
        "by_area": {},
    }
    for r in rows:
        area = str(r.get("area") or "general")
        slot = summary["by_area"].setdefault(
            area, {"total": 0, "open": 0, "overdue": 0})
        slot["total"] += 1
        slot["open"] += 1 if r["status"] in ("not_requested",
                                             "requested") else 0
        slot["overdue"] += 1 if r["overdue"] else 0
    return {"rows": rows, "summary": summary}


def _evidence_list(val: Any) -> List[Dict]:
    out = []
    for item in val or []:
        if isinstance(item, dict):
            out.append({"label": item.get("label"),
                        "have": bool(_bool(item.get("have")))})
        elif item:
            out.append({"label": str(item), "have": False})
    return out


def evaluate_schedules(schedules_in: List[Dict],
                       schedule_totals: Dict) -> List[Dict]:
    by_key = {}
    for raw in schedules_in or []:
        row = dict(raw or {})
        key = _norm_key(row.get("key") or row.get("schedule"))
        key = _SCHEDULE_ALIASES.get(key, key)
        if key:
            by_key[key] = row
    out = []
    for key, label, evidence_labels in SCHEDULE_DEFS:
        row = by_key.pop(key, {})
        provided = _evidence_list(row.get("evidence"))
        provided_by_label = {str(e["label"]).lower(): e for e in provided}
        evidence = []
        for ev_label in evidence_labels:
            match = provided_by_label.pop(ev_label.lower(), None)
            evidence.append({"label": ev_label,
                             "have": bool(match and match["have"])})
        evidence.extend(provided_by_label.values())
        have = sum(1 for e in evidence if e["have"])
        total = len(evidence)
        status = _norm_key(row.get("status"))
        status = {"na": "not_applicable", "done": "ready"}.get(status, status)
        if status not in SCHEDULE_STATUSES:
            status = ("ready" if total and have == total else
                      "in_progress" if have else "not_started")
        readiness = 100.0 if status == "not_applicable" else (
            round(have / total * 100, 1) if total else 0.0)
        tb_net = (schedule_totals.get(key) or {}).get("net")
        amount = _f(row.get("amount"))
        if amount is None and tb_net is not None:
            amount = abs(tb_net)
        flags = []
        if status == "ready" and readiness < 100:
            flags.append("status_ready_but_evidence_incomplete")
        if status == "blocked":
            flags.append("blocked")
        out.append({
            **row, "key": key, "label": row.get("label") or label,
            "amount": _r2(amount) if amount is not None else None,
            "tb_amount": _r2(abs(tb_net)) if tb_net is not None else None,
            "status": status, "evidence": evidence,
            "evidence_have": have, "evidence_total": total,
            "readiness_pct": readiness, "note": row.get("note"),
            "flags": flags,
        })
    # Non-standard schedules supplied by the user are kept, not dropped.
    for key, row in by_key.items():
        evidence = _evidence_list(row.get("evidence"))
        have = sum(1 for e in evidence if e["have"])
        out.append({
            **row, "key": key, "label": row.get("label") or key,
            "amount": _r2(_f(row.get("amount"))),
            "tb_amount": None,
            "status": _norm_key(row.get("status")) or "in_progress",
            "evidence": evidence, "evidence_have": have,
            "evidence_total": len(evidence),
            "readiness_pct": round(have / len(evidence) * 100, 1)
            if evidence else 0.0,
            "note": row.get("note"), "flags": ["custom_schedule"],
        })
    return out


def evaluate_clauses(clauses_in: List[Dict], entity_type: str,
                     context: Dict) -> List[Dict]:
    by_clause = {}
    for raw in clauses_in or []:
        row = dict(raw or {})
        clause = str(row.get("clause") or "").strip()
        if clause:
            by_clause[clause] = row
    sched_ready = context["schedule_readiness"]

    def derived(clause: str) -> Tuple[str, Optional[float], str]:
        if clause == "13":
            return ("ready" if context["tb_difference"] == 0
                    else "in_progress", None,
                    "TB balanced" if context["tb_difference"] == 0
                    else "TB difference open")
        if clause == "14":
            return (("ready" if sched_ready.get("inventory") == 100
                     else "in_progress"),
                    context["schedule_amounts"].get("inventory"),
                    "Inventory schedule evidence")
        if clause == "18":
            return (("ready" if sched_ready.get("fixed_assets") == 100
                     else "in_progress"),
                    context["schedule_amounts"].get("fixed_assets"),
                    "Fixed-asset register / depreciation workings")
        if clause == "23":
            return (("ready" if sched_ready.get("related_party") == 100
                     else "in_progress"),
                    context["schedule_amounts"].get("related_party"),
                    "Related-party register")
        if clause == "26":
            amount = context["msme_disallowance"]
            return (("blocked" if amount > 0 else "ready"), amount,
                    "MSME disallowance screening (see MSME desk)")
        if clause == "31":
            return (("ready" if sched_ready.get("borrowings") == 100
                     else "in_progress"),
                    context["schedule_amounts"].get("borrowings"),
                    "Loan / deposit confirmations")
        if clause == "34":
            return (("ready" if sched_ready.get("statutory_dues") == 100
                     else "in_progress"),
                    context["schedule_amounts"].get("statutory_dues"),
                    "TDS returns & challans")
        if clause == "40":
            if "company" not in entity_type:
                return ("not_applicable", None,
                        "Ratios clause applies to companies")
            return ("ready" if context["tb_difference"] == 0
                    else "in_progress", None, "Ratio inputs from TB")
        if clause == "44":
            return (("ready" if sched_ready.get("statutory_dues") == 100
                     else "in_progress"), None, "GST / ITC reconciliation")
        return ("in_progress", None, "Manual review")

    out = []
    for clause, label in CLAUSE_DEFS:
        row = by_clause.pop(clause, {})
        d_status, d_amount, d_evidence = derived(clause)
        manual = _norm_key(row.get("status"))
        manual = {"na": "not_applicable", "done": "ready"}.get(manual, manual)
        status = manual if manual in CLAUSE_STATUSES else d_status
        applicable = _bool(row.get("applicable"))
        if applicable is None:
            applicable = status != "not_applicable"
        if not applicable:
            status = "not_applicable"
        amount = _f(row.get("amount"))
        if amount is None:
            amount = d_amount
        out.append({
            **row, "clause": clause, "label": row.get("label") or label,
            "applicable": applicable, "status": status,
            "status_source": "manual" if manual in CLAUSE_STATUSES
            else "derived",
            "evidence": row.get("evidence") or d_evidence,
            "amount": _r2(amount) if amount is not None else None,
        })
    for clause, row in by_clause.items():
        out.append({
            **row, "clause": clause, "label": row.get("label") or clause,
            "applicable": _bool(row.get("applicable")) is not False,
            "status": _norm_key(row.get("status")) or "in_progress",
            "status_source": "manual", "evidence": row.get("evidence"),
            "amount": _r2(_f(row.get("amount"))),
        })
    return out


def _signoff_view(signoff_in: Any) -> Dict[str, Any]:
    signoff = dict(signoff_in or {})

    def person(val: Any) -> Optional[Dict]:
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


# --------------------------------------------------------------------------
# Workspace normalisation + evaluation
# --------------------------------------------------------------------------

_ROW_KEY_FIELDS = {
    "checklist": ("key",),
    "trial_balance": ("ledger", "group", "debit", "credit"),
    "schedules": ("key",),
    "msme_payables": ("vendor", "invoice_date", "amount"),
    "confirmations": ("party", "type", "balance"),
    "allocations": ("id", "party", "amount", "reference", "date"),
    "pbc": ("area", "item"),
    "clauses": ("clause",),
}


def _row_sig(collection: str, row: Dict) -> str:
    fields = _ROW_KEY_FIELDS[collection]
    parts = []
    for field in fields:
        val = row.get(field)
        if field in ("debit", "credit", "amount", "balance"):
            val = _r2(_f(val) or 0.0)
        elif field in ("invoice_date", "date"):
            val = _iso(_d(val))
        elif isinstance(val, str):
            val = norm_name(val) if field in ("ledger", "vendor", "party") \
                else val.strip().lower()
        parts.append(val)
    return _sig(collection, *parts)


def _row_id(collection: str, row: Dict) -> str:
    if row.get("id"):
        return str(row["id"])
    prefix = {"trial_balance": "tb", "msme_payables": "msme",
              "confirmations": "conf", "allocations": "alloc",
              "pbc": "pbc"}.get(collection, collection[:4])
    return f"{prefix}-{_row_sig(collection, row)[:10]}"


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
    out["entity_type"] = _norm_entity(ws.get("entity_type"))
    for coll in COLLECTIONS:
        rows = out.get(coll) or []
        if not isinstance(rows, list):
            raise ValueError(f"{coll} must be a list")
        out[coll] = [dict(r or {}) for r in rows]
    # Materialise checklist defaults (done=None means derived).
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
    # Materialise schedule + clause defaults so actions can find them.
    provided_sched = {_norm_key(r.get("key") or r.get("schedule")): r
                      for r in out["schedules"]}
    schedules = []
    for key, label, evidence_labels in SCHEDULE_DEFS:
        row = provided_sched.pop(key, {})
        evidence = _evidence_list(row.get("evidence"))
        have_labels = {str(e["label"]).lower() for e in evidence}
        for ev_label in evidence_labels:
            if ev_label.lower() not in have_labels:
                evidence.append({"label": ev_label, "have": False})
        # Keep default evidence order first.
        order = {label_.lower(): i for i, label_ in
                 enumerate(evidence_labels)}
        evidence.sort(key=lambda e: order.get(str(e["label"]).lower(), 99))
        schedules.append({**row, "key": key,
                          "label": row.get("label") or label,
                          "evidence": evidence})
    schedules.extend(provided_sched.values())
    out["schedules"] = schedules
    provided_clauses = {str(r.get("clause")): r for r in out["clauses"]
                        if r.get("clause") is not None}
    clauses = []
    for clause, label in CLAUSE_DEFS:
        row = provided_clauses.pop(clause, {})
        clauses.append({**row, "clause": clause,
                        "label": row.get("label") or label})
    clauses.extend(provided_clauses.values())
    out["clauses"] = clauses
    for coll in ("trial_balance", "msme_payables", "confirmations",
                 "allocations", "pbc"):
        for row in out[coll]:
            row.setdefault("id", _row_id(coll, row))
    out["signoff"] = dict(out.get("signoff") or {})
    lock = dict(out.get("lock") or {})
    out["lock"] = {"locked": bool(_bool(lock.get("locked"))),
                   "reason": lock.get("reason"), "by": lock.get("by"),
                   "at": lock.get("at")}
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

    def err(coll: str, idx: int, message: str) -> None:
        errors.append({"collection": coll, "row": idx + 1,
                       "message": message})

    for i, row in enumerate(ws["trial_balance"]):
        if not row.get("ledger"):
            err("trial_balance", i, "missing ledger")
        if _f(row.get("debit")) is None and _f(row.get("credit")) is None:
            err("trial_balance", i, "missing debit/credit")
    for i, row in enumerate(ws["msme_payables"]):
        if not row.get("vendor"):
            err("msme_payables", i, "missing vendor")
        if _f(row.get("amount")) is None:
            err("msme_payables", i, "missing amount")
        if not _d(row.get("invoice_date")) \
                and not _d(row.get("acceptance_date")):
            err("msme_payables", i, "missing invoice/acceptance date")
    for i, row in enumerate(ws["confirmations"]):
        if not row.get("party"):
            err("confirmations", i, "missing party")
        if _f(row.get("balance")) is None:
            err("confirmations", i, "missing balance")
    for i, row in enumerate(ws["allocations"]):
        if not row.get("party"):
            err("allocations", i, "missing party")
        if _f(row.get("amount")) is None:
            err("allocations", i, "missing amount")
    for i, row in enumerate(ws["pbc"]):
        if not row.get("item"):
            err("pbc", i, "missing item")
    return errors


def evaluate_workspace(ws_in: Dict, as_of: Any = None,
                       contacts: Optional[List[Dict]] = None,
                       rules: Optional[Dict] = None) -> Dict[str, Any]:
    ws = _normalise_workspace(ws_in)
    as_of_date = _as_of(as_of, ws)
    merged_rules = {**RULES, **(rules or {}),
                    **(ws.get("rules") or {})}
    bank_rate = _f(ws.get("bank_rate_pct"))
    if bank_rate is None:
        bank_rate = _f(ws.get("msme_bank_rate_pct"))
    if bank_rate is None:
        bank_rate = merged_rules.get("bank_rate_pct")
    fy_start = ws["fy_start"]
    regime = regime_for(fy_start)

    tb = evaluate_trial_balance(ws["trial_balance"], as_of_date,
                                merged_rules)
    schedules = evaluate_schedules(ws["schedules"], tb["schedule_totals"])
    msme = evaluate_msme(ws["msme_payables"], fy_start, as_of_date,
                         merged_rules, bank_rate,
                         regime["msme_section_label"])
    confirmations = evaluate_confirmations(
        ws["confirmations"], ws["client"], ws["fy"], as_of_date,
        merged_rules, contacts=contacts)
    allocations = evaluate_allocations(ws["allocations"], as_of_date)
    pbc = evaluate_pbc(ws["pbc"], as_of_date)
    signoff = _signoff_view(ws["signoff"])
    clauses = evaluate_clauses(ws["clauses"], ws["entity_type"], {
        "tb_difference": tb["totals"]["difference"],
        "schedule_readiness": {s["key"]: s["readiness_pct"]
                               for s in schedules},
        "schedule_amounts": {s["key"]: s["amount"] for s in schedules},
        "msme_disallowance": msme["totals"]["disallowance_screening"],
    })

    unmapped = [r for r in tb["rows"]
                if r["mapped_schedule"] == "unmapped"]
    suspense = [r for r in tb["rows"]
                if r["mapped_schedule"] == "suspense"]
    unmapped_amount = _r2(sum(abs(r["net"]) for r in unmapped))
    suspense_amount = _r2(sum(abs(r["net"]) for r in suspense))
    schedules_ready = sum(
        1 for s in schedules
        if s["status"] == "not_applicable" or s["readiness_pct"] >= 100)
    summary = {
        "tb_difference": tb["totals"]["difference"],
        "tb_debit": tb["totals"]["debit"],
        "tb_credit": tb["totals"]["credit"],
        "unmapped_count": len(unmapped),
        "unmapped_amount": unmapped_amount,
        "suspense_amount": suspense_amount,
        "suspense_count": len(suspense),
        "msme_disallowance_screening":
            msme["totals"]["disallowance_screening"],
        "msme_overdue_amount": msme["totals"]["overdue_amount"],
        "msme_interest_screening": msme["totals"]["interest_screening"],
        "confirmations_open": confirmations["summary"]["open"],
        "confirmations_difference":
            confirmations["summary"]["difference_amount"],
        "allocations_open": allocations["summary"]["open"],
        "allocations_amount": allocations["summary"]["open_amount"],
        "pbc_open": pbc["summary"]["open"],
        "pbc_overdue": pbc["summary"]["overdue"],
        "schedules_ready": schedules_ready,
        "schedules_total": len(schedules),
        "clauses_ready": sum(1 for c in clauses if c["status"] in
                             ("ready", "not_applicable")),
        "clauses_total": len(clauses),
        "locked": ws["lock"]["locked"],
        "signoff_complete": signoff["complete"],
    }

    derived_done = {
        "tb_imported": bool(tb["rows"]),
        "prior_tb_loaded": any(r["prior_net"] for r in tb["rows"]),
        "mapping_complete": not unmapped,
        "suspense_cleared": not suspense,
        "bank_reconciliations": any(
            s["key"] == "cash_bank" and s["readiness_pct"] >= 100
            for s in schedules),
        "fixed_asset_register": any(
            s["key"] == "fixed_assets" and s["readiness_pct"] >= 100
            for s in schedules),
        "inventory_count": any(
            s["key"] == "inventory" and s["readiness_pct"] >= 100
            for s in schedules),
        "statutory_reconciliations": any(
            s["key"] == "statutory_dues" and s["readiness_pct"] >= 100
            for s in schedules),
        "msme_screening": (
            summary["msme_disallowance_screening"] == 0
            and not any("unverified" in f for r in msme["rows"]
                        for f in r["flags"])),
        "confirmations_complete": confirmations["summary"]["open"] == 0,
        "pbc_and_clauses": (
            pbc["summary"]["open"] == 0
            and all(c["status"] in ("ready", "not_applicable")
                    for c in clauses)),
        "signoff_complete": signoff["complete"],
    }
    checklist = []
    for item in ws["checklist"]:
        manual = item.get("done")
        done = manual if manual is not None else derived_done.get(
            item["key"], False)
        checklist.append({
            **item, "done": bool(done),
            "done_source": "manual" if manual is not None else "derived",
            "blocking": item["key"] in BLOCKING_CHECKLIST,
            "due_date": _iso(_d(item.get("due_date"))),
        })

    blockers, warnings = [], []
    if tb["totals"]["difference"] != 0:
        blockers.append(
            f"Trial balance difference Rs "
            f"{abs(tb['totals']['difference']):,.0f}")
    if unmapped:
        blockers.append(
            f"{len(unmapped)} unmapped ledger(s) Rs "
            f"{unmapped_amount:,.0f}")
    if suspense:
        blockers.append(f"Suspense balance Rs {suspense_amount:,.0f} open")
    if summary["msme_disallowance_screening"] > 0:
        blockers.append(
            f"MSME {regime['msme_section']} disallowance screening Rs "
            f"{summary['msme_disallowance_screening']:,.0f}")
    if confirmations["summary"]["difference_count"]:
        blockers.append(
            f"{confirmations['summary']['difference_count']} confirmation "
            f"difference(s) Rs {summary['confirmations_difference']:,.0f}")
    if any(r["state"] == "no_reply" for r in confirmations["rows"]):
        blockers.append("Confirmation no-reply needs alternative procedure")
    if pbc["summary"]["overdue"]:
        blockers.append(f"{pbc['summary']['overdue']} PBC item(s) overdue")
    if any(s["status"] == "blocked" for s in schedules):
        blockers.append("Blocked schedule(s): " + ", ".join(
            s["label"] for s in schedules if s["status"] == "blocked"))
    if any(c["status"] == "blocked" for c in clauses):
        blockers.append("Blocked tax-audit clause(s): " + ", ".join(
            c["clause"] for c in clauses if c["status"] == "blocked"))
    if not signoff["complete"]:
        blockers.append("Preparer/reviewer sign-off incomplete")
    variance_rows = [r for r in tb["rows"] if "prior_variance" in r["flags"]
                     or "new_material_ledger" in r["flags"]]
    if variance_rows:
        warnings.append(
            f"{len(variance_rows)} ledger(s) with >"
            f"{merged_rules['variance_pct']:.0f}% prior-year variance")
    abnormal = [r for r in tb["rows"]
                if any(f.startswith("abnormal_") for f in r["flags"])]
    if abnormal:
        warnings.append(f"{len(abnormal)} abnormal-balance ledger(s)")
    if allocations["summary"]["open"]:
        warnings.append(
            f"{allocations['summary']['open']} on-account allocation(s) "
            f"open (Rs {summary['allocations_amount']:,.0f})")
    if any("unverified" in f or "trader_activity" in f
           or "medium_enterprise" in f
           for r in msme["rows"] for f in r["flags"]):
        warnings.append("MSME category/activity needs verification on "
                        "some payables")
    if schedules_ready < len(schedules):
        warnings.append(
            f"Schedule evidence incomplete "
            f"({schedules_ready}/{len(schedules)} ready)")

    def pct(done: float, total: float) -> float:
        return 100.0 if total == 0 else done / total * 100

    components = {
        "checklist": pct(sum(1 for c in checklist if c["done"]),
                         len(checklist)),
        "schedules": (sum(s["readiness_pct"] for s in schedules)
                      / len(schedules) if schedules else 100.0),
        "confirmations": pct(
            confirmations["summary"]["agreed"]
            + confirmations["summary"]["resolved"],
            confirmations["summary"]["total"]),
        "pbc": pct(pbc["summary"]["total"] - pbc["summary"]["open"],
                   pbc["summary"]["total"]),
        "clauses": pct(summary["clauses_ready"], summary["clauses_total"]),
        "allocations": pct(
            allocations["summary"]["approved"]
            + allocations["summary"]["rejected"],
            allocations["summary"]["total"]),
    }
    weights = {"checklist": 0.25, "schedules": 0.30,
               "confirmations": 0.15, "pbc": 0.10, "clauses": 0.10,
               "allocations": 0.10}
    score = round(sum(components[k] * weights[k] for k in weights), 1)
    blocked = bool(blockers)
    readiness = {
        "score": score, "blocked": blocked,
        "status": "blocked" if blocked else
        "ready" if score >= 100 else "in_progress",
        "checklist": checklist,
        "checklist_done": sum(1 for c in checklist if c["done"]),
        "checklist_total": len(checklist),
        "components": {k: round(v, 1) for k, v in components.items()},
        "blockers": blockers, "warnings": warnings,
    }
    return {
        "client": ws["client"], "fy": ws["fy"], "fy_label": ws["fy"],
        "fy_start": fy_start, "entity_type": ws["entity_type"],
        "as_of": _iso(as_of_date), "regime": regime,
        "readiness": readiness, "summary": summary,
        "trial_balance": tb, "schedules": schedules, "msme": msme,
        "confirmations": confirmations, "allocations": allocations,
        "pbc": pbc, "clauses": clauses, "signoff": signoff,
        "lock": ws["lock"], "audit_trail": ws["audit_trail"],
        "bank_rate_pct": bank_rate,
        "disclaimer": DISCLAIMER,
    }


# --------------------------------------------------------------------------
# State, import, actions, exports
# --------------------------------------------------------------------------

def _state_path() -> Path:
    return resolve_state_path(Path(os.environ.get("TALLYBRIDGE_PHASE5_STATE")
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


def _ws_key(client: str, fy_start: int) -> str:
    return f"{norm_name(client)}|{fy_start}"


def _contacts() -> List[Dict]:
    try:
        from ecosystem_phase2 import load_state as _load_phase2_state
        return _load_phase2_state().get("contacts") or []
    except Exception:
        return []


def _merge_workspace(existing: Optional[Dict], incoming: Dict,
                     source: str) -> Tuple[Dict, Dict]:
    """Merge incoming into existing; returns (merged, counts)."""
    counts: Dict[str, Dict[str, int]] = {}
    if existing is None:
        merged = copy.deepcopy(incoming)
        for coll in COLLECTIONS:
            for row in merged[coll]:
                row.setdefault("provenance", source)
            counts[coll] = {"added": len(merged[coll]), "duplicates": 0,
                            "updated": 0}
        return merged, counts
    merged = copy.deepcopy(existing)
    for field in ("entity_type", "bank_rate_pct", "as_of"):
        if incoming.get(field) is not None:
            merged[field] = incoming[field]
    # Keyed collections merge by key (checklist/schedules/clauses).
    for coll in ("checklist", "schedules", "clauses"):
        key_field = "clause" if coll == "clauses" else "key"
        index = {str(r.get(key_field)): r for r in merged[coll]}
        added = updated = dup = 0
        for row in incoming[coll]:
            key = str(row.get(key_field))
            if key not in index:
                merged[coll].append({**row, "provenance": source})
                index[key] = merged[coll][-1]
                added += 1
                continue
            current = index[key]
            before = json.dumps(current, sort_keys=True, default=str)
            for field, value in row.items():
                if field == "evidence" and coll == "schedules":
                    have = {str(e.get("label")).lower(): e
                            for e in current.get("evidence") or []}
                    for ev in _evidence_list(value):
                        label = str(ev.get("label")).lower()
                        if label in have:
                            # Only upgrade have=False -> True on import;
                            # explicit un-ticking goes via record_action.
                            if ev["have"]:
                                have[label]["have"] = True
                        else:
                            current.setdefault("evidence", []).append(ev)
                elif value is not None:
                    current[field] = value
            if json.dumps(current, sort_keys=True, default=str) == before:
                dup += 1
            else:
                updated += 1
        counts[coll] = {"added": added, "duplicates": dup,
                        "updated": updated}
    # Row collections dedupe on signature.
    for coll in ("trial_balance", "msme_payables", "confirmations",
                 "allocations", "pbc"):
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
    # Sign-off / lock: fill only when empty, never silently overwrite.
    for role in ("preparer", "reviewer"):
        if incoming["signoff"].get(role) \
                and not merged["signoff"].get(role):
            merged["signoff"][role] = incoming["signoff"][role]
    if incoming["lock"].get("locked") and not merged["lock"].get("locked"):
        merged["lock"] = incoming["lock"]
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
            _ws_key(ws["client"], ws["fy_start"]))
        _, counts = _merge_workspace(
            _normalise_workspace(existing) if existing else None,
            ws, "preview")
        preview.append({
            "client": ws["client"], "fy": ws["fy"],
            "entity_type": ws["entity_type"],
            "existing": bool(existing),
            "locked": bool(existing
                           and (existing.get("lock") or {}).get("locked")),
            "counts": counts, "errors": _validate_workspace(ws),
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
        key = _ws_key(ws["client"], ws["fy_start"])
        existing = state["workspaces"].get(key)
        merged, counts = _merge_workspace(
            _normalise_workspace(existing) if existing else None,
            ws, source)
        if existing and (existing.get("lock") or {}).get("locked"):
            before = json.dumps(_normalise_workspace(existing),
                                sort_keys=True, default=str)
            after = json.dumps(merged, sort_keys=True, default=str)
            if before != after:
                raise ValueError(
                    f"Workspace {ws['client']} FY {ws['fy']} is locked; "
                    "reopen it (with a reason) before importing changes")
        state["workspaces"][key] = merged
        record["workspaces"].append(
            {"client": ws["client"], "fy": ws["fy"], "counts": counts})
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
                    as_of: Any = None) -> Dict[str, Any]:
    state = load_state()
    fy_start = parse_fy(fy) if fy else None
    selected = []
    for ws in state["workspaces"].values():
        if client and norm_name(ws.get("client")) != norm_name(client):
            continue
        if fy_start and parse_fy(ws.get("fy")) != fy_start:
            continue
        selected.append(ws)
    selected.sort(key=lambda w: (-(parse_fy(w.get("fy")) or 0),
                                 str(w.get("client"))))
    evaluated = [evaluate_workspace(ws, as_of=as_of, contacts=_contacts())
                 for ws in selected]
    if client and fy_start:
        if not evaluated:
            raise ValueError(f"No workspace for {client} FY "
                             f"{fy_label(fy_start)}")
        return evaluated[0]
    return {"workspaces": evaluated,
            "as_of": evaluated[0]["as_of"] if evaluated
            else _iso(_as_of(as_of)),
            "imports": state.get("imports") or []}


def list_workspaces(as_of: Any = None) -> List[Dict]:
    result = evaluate_stored(as_of=as_of)
    return [{
        "client": w["client"], "fy": w["fy"], "fy_label": w["fy_label"],
        "entity_type": w["entity_type"], "as_of": w["as_of"],
        "regime": w["regime"], "readiness": {
            "score": w["readiness"]["score"],
            "blocked": w["readiness"]["blocked"],
            "status": w["readiness"]["status"],
            "blockers": w["readiness"]["blockers"],
            "warnings": w["readiness"]["warnings"],
        },
        "summary": w["summary"], "signoff": w["signoff"],
        "lock": w["lock"],
    } for w in result["workspaces"]]


def load_demo(as_of: Any = None) -> Dict[str, Any]:
    demo_path = WORKSPACE_ROOT / "sample_data" / "phase5" / \
        "close_audit_demo.json"
    dataset = json.loads(demo_path.read_text())
    record = commit_import(dataset, source="synthetic-demo:"
                           "close_audit_demo.json")
    result = evaluate_stored(as_of=as_of or dataset.get("as_of"))
    return {"import": record, **result,
            "note": "Synthetic demo data — invented names and amounts."}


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
        raise ValueError("CSV needs a header row (see sample_data/phase5)")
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
                     entity_type: Optional[str] = None,
                     **kwargs: Any) -> Dict[str, Any]:
    """CSV/TSV import with per-row errors and provenance.

    fixed_assets / loans rows become trial-balance rows mapped to the
    fixed_assets / borrowings schedules (plus a schedule amount), so
    they flow through mapping, variance and evidence like any TB row.
    """
    kind = _norm_key(kind)
    kind = {"msme_payables": "msme", "tb": "trial_balance"}.get(kind, kind)
    if kind not in CSV_KINDS:
        raise ValueError(f"kind must be one of {CSV_KINDS}")
    fy_start = parse_fy(fy)
    if not client or fy_start is None:
        raise ValueError("client and fy are required")
    filename = kwargs.get("filename") or "import.csv"
    records = _csv_records(text)
    errors, warnings = [], []
    ws: Dict[str, Any] = {
        "client": client, "fy": fy_label(fy_start),
        "entity_type": _norm_entity(entity_type),
        "trial_balance": [], "msme_payables": [], "confirmations": [],
        "allocations": [], "pbc": [], "schedules": [],
    }
    allocation_groups: Dict[str, Dict] = {}
    schedule_amounts: Dict[str, float] = {}

    for rec in records:
        row_no = rec["_row"]
        provenance = f"csv:{filename}:row{row_no}"
        try:
            if kind == "trial_balance":
                if not _pick(rec, "ledger", "account", "name"):
                    raise ValueError("missing ledger")
                if _f(rec.get("debit")) is None \
                        and _f(rec.get("credit")) is None:
                    raise ValueError("missing debit/credit")
                ws["trial_balance"].append({
                    "ledger": _pick(rec, "ledger", "account", "name"),
                    "group": rec.get("group"), "schedule": rec.get("schedule"),
                    "debit": rec.get("debit"), "credit": rec.get("credit"),
                    "prior_debit": rec.get("prior_debit"),
                    "prior_credit": rec.get("prior_credit"),
                    "age_days": rec.get("age_days"),
                    "provenance": provenance})
            elif kind == "msme":
                if not _pick(rec, "vendor", "supplier", "party"):
                    raise ValueError("missing vendor")
                if _f(rec.get("amount")) is None:
                    raise ValueError("missing amount")
                if not _d(rec.get("invoice_date")) \
                        and not _d(rec.get("acceptance_date")):
                    raise ValueError("missing invoice/acceptance date")
                ws["msme_payables"].append({
                    "vendor": _pick(rec, "vendor", "supplier", "party"),
                    "category": rec.get("category"),
                    "udyam": rec.get("udyam"),
                    "activity": rec.get("activity"),
                    "invoice_date": rec.get("invoice_date"),
                    "acceptance_date": rec.get("acceptance_date"),
                    "agreed_days": rec.get("agreed_days"),
                    "amount": rec.get("amount"),
                    "paid_date": rec.get("paid_date"),
                    "paid_amount": rec.get("paid_amount"),
                    "evidence": rec.get("evidence"),
                    "provenance": provenance})
                if _f(rec.get("bank_rate_pct")) is not None:
                    ws["bank_rate_pct"] = _f(rec.get("bank_rate_pct"))
            elif kind == "confirmations":
                if not _pick(rec, "party", "name"):
                    raise ValueError("missing party")
                if _f(rec.get("balance")) is None:
                    raise ValueError("missing balance")
                ws["confirmations"].append({
                    "party": _pick(rec, "party", "name"),
                    "type": rec.get("type"), "balance": rec.get("balance"),
                    "confirmed_balance": rec.get("confirmed_balance"),
                    "status": rec.get("status"),
                    "sent_date": rec.get("sent_date"),
                    "received_date": rec.get("received_date"),
                    "contact": rec.get("contact"),
                    "alternative_procedure":
                        rec.get("alternative_procedure"),
                    "resolution": rec.get("resolution"),
                    "provenance": provenance})
            elif kind == "allocations":
                if not _pick(rec, "party", "name"):
                    raise ValueError("missing party")
                if _f(rec.get("amount")) is None:
                    raise ValueError("missing amount")
                alloc_id = _pick(rec, "id", "allocation_id") or _sig(
                    rec.get("party"), rec.get("amount"),
                    rec.get("reference"), rec.get("date"))[:10]
                group = allocation_groups.setdefault(alloc_id, {
                    "id": alloc_id, "party": _pick(rec, "party", "name"),
                    "type": rec.get("type"), "amount": rec.get("amount"),
                    "date": rec.get("date"),
                    "reference": rec.get("reference"),
                    "status": rec.get("status") or "open", "bills": [],
                    "provenance": provenance})
                bill_no = _pick(rec, "bill", "bill_no", "invoice")
                if bill_no:
                    if _f(_pick(rec, "bill_amount")) is None:
                        raise ValueError("missing bill_amount for bill row")
                    group["bills"].append({
                        "bill": bill_no,
                        "amount": _pick(rec, "bill_amount"),
                        "due_date": rec.get("due_date")})
                elif rec.get("bills_json"):
                    group["bills"] = json.loads(rec["bills_json"])
            elif kind == "pbc":
                if not _pick(rec, "item", "description"):
                    raise ValueError("missing item")
                ws["pbc"].append({
                    "area": rec.get("area"), "clause": rec.get("clause"),
                    "item": _pick(rec, "item", "description"),
                    "owner": rec.get("owner"),
                    "due_date": rec.get("due_date"),
                    "status": rec.get("status"),
                    "evidence": rec.get("evidence"),
                    "provenance": provenance})
            elif kind == "fixed_assets":
                asset = _pick(rec, "asset", "ledger", "name")
                if not asset:
                    raise ValueError("missing asset")
                opening = _f(rec.get("opening")) or 0.0
                closing = _f(_pick(rec, "closing", "wdv", "closing_wdv"))
                if closing is None:
                    closing = (opening + (_f(rec.get("additions")) or 0.0)
                               - (_f(rec.get("deletions")) or 0.0)
                               - (_f(rec.get("depreciation")) or 0.0))
                ws["trial_balance"].append({
                    "ledger": asset, "group": rec.get("group")
                    or "Fixed Assets", "schedule": "fixed_assets",
                    "debit": _r2(closing), "credit": 0,
                    "prior_debit": _r2(opening), "prior_credit": 0,
                    "age_days": rec.get("age_days"),
                    "provenance": provenance})
                schedule_amounts["fixed_assets"] = \
                    schedule_amounts.get("fixed_assets", 0.0) + closing
            elif kind == "loans":
                lender = _pick(rec, "lender", "party", "ledger", "name")
                if not lender:
                    raise ValueError("missing lender")
                opening = _f(rec.get("opening")) or 0.0
                closing = _f(_pick(rec, "closing", "balance"))
                if closing is None:
                    closing = (opening + (_f(rec.get("received")) or 0.0)
                               - (_f(rec.get("repaid")) or 0.0))
                ws["trial_balance"].append({
                    "ledger": f"{lender} loan",
                    "group": rec.get("group") or "Borrowings",
                    "schedule": "borrowings", "debit": 0,
                    "credit": _r2(closing), "prior_debit": 0,
                    "prior_credit": _r2(opening),
                    "age_days": rec.get("age_days"),
                    "provenance": provenance})
                schedule_amounts["borrowings"] = \
                    schedule_amounts.get("borrowings", 0.0) + closing
                if rec.get("confirmation_status"):
                    ws["confirmations"].append({
                        "party": lender, "type": "borrowings",
                        "balance": _r2(closing),
                        "status": rec.get("confirmation_status"),
                        "contact": rec.get("contact"),
                        "provenance": provenance})
        except (ValueError, json.JSONDecodeError) as exc:
            errors.append({"row": row_no, "field": kind,
                           "message": str(exc)})
    if kind == "allocations":
        ws["allocations"] = list(allocation_groups.values())
    for key, amount in schedule_amounts.items():
        ws["schedules"].append({"key": key, "amount": _r2(amount)})
    rows = sum(len(ws[c]) for c in ("trial_balance", "msme_payables",
                                    "confirmations", "allocations", "pbc"))
    return {"dataset": {"workspaces": [ws]}, "workspace": ws,
            "kind": kind, "client": client, "fy": fy_label(fy_start),
            "rows": rows, "errors": errors, "warnings": warnings}


ACTION_TYPES = ("checklist_toggle", "schedule_evidence",
                "confirmation_status", "allocation_decision",
                "pbc_status", "clause_status", "signoff", "lock",
                "reopen", "msme_evidence")


def record_action(action: Dict) -> Dict[str, Any]:
    """Apply one manual action; locked workspaces reject everything
    except reopen (reason required). Never files or sends anything."""
    if not isinstance(action, dict):
        raise ValueError("action must be an object")
    client = action.get("client") or ""
    fy_start = parse_fy(action.get("fy"))
    if not client or fy_start is None:
        raise ValueError("client and fy are required")
    kind = _norm_key(action.get("type") or action.get("kind"))
    if kind not in ACTION_TYPES:
        raise ValueError(f"type must be one of {ACTION_TYPES}")
    state = load_state()
    key = _ws_key(client, fy_start)
    stored = state["workspaces"].get(key)
    if not stored:
        raise ValueError(f"No workspace for {client} FY "
                         f"{fy_label(fy_start)}")
    ws = _normalise_workspace(stored)
    locked = ws["lock"]["locked"]
    if locked and kind != "reopen":
        raise ValueError(
            f"Workspace {client} FY {fy_label(fy_start)} is locked; "
            "reopen it (with a reason) before making changes")
    row_id = action.get("id") or action.get("key")

    def find(coll: str, *match_fields: str) -> Dict:
        wanted = [row_id] + [action.get(f) for f in match_fields]
        wanted = [w for w in wanted if w not in (None, "")]
        for row in ws[coll]:
            candidates = {row.get("id"), _row_id(coll, row),
                          _row_sig(coll, row)}
            for field in match_fields + ("key", "clause", "ledger",
                                         "vendor", "party", "item"):
                if row.get(field) is not None:
                    candidates.add(row[field])
                    candidates.add(str(row[field]))
            if any(w in candidates or str(w) in
                   {str(c) for c in candidates} for w in wanted):
                return row
        raise ValueError(f"Row {row_id or wanted} not found in {coll}")

    details: Dict[str, Any] = {}
    if kind == "checklist_toggle":
        row = find("checklist", "key")
        done = _bool(action.get("done"))
        if done is None:
            done = not bool(row.get("done"))
        row["done"] = done
        if action.get("owner") is not None:
            row["owner"] = action["owner"]
        if action.get("due_date") is not None:
            row["due_date"] = action["due_date"]
        details = {"key": row["key"], "done": done}
    elif kind == "schedule_evidence":
        row = find("schedules", "key", "schedule", "schedule_key")
        label = action.get("label") or action.get("evidence_label")
        index = action.get("evidence_index")
        evidence = _evidence_list(row.get("evidence"))
        target = None
        if index is not None:
            try:
                target = evidence[int(index)]
            except (ValueError, IndexError):
                raise ValueError("evidence_index out of range")
        elif label:
            for ev in evidence:
                if str(ev["label"]).lower() == str(label).lower():
                    target = ev
                    break
            if target is None:
                target = {"label": label, "have": False}
                evidence.append(target)
        if target is not None:
            have = _bool(action.get("have"))
            target["have"] = (not target["have"]) if have is None else have
            details = {"schedule": row["key"], "label": target["label"],
                       "have": target["have"]}
        row["evidence"] = evidence
        for field in ("status", "note", "amount"):
            if action.get(field) is not None:
                if field == "status" and _norm_key(action[field]) \
                        not in SCHEDULE_STATUSES:
                    raise ValueError(
                        f"status must be one of {SCHEDULE_STATUSES}")
                row[field] = action[field]
                details[field] = action[field]
        if not details:
            raise ValueError("schedule_evidence needs label/index, "
                             "status, note or amount")
    elif kind == "confirmation_status":
        row = find("confirmations", "party")
        status = _norm_key(action.get("status"))
        status = {"sent": "sent_by_human", "agreed": "received_agreed",
                  "difference": "received_difference",
                  "closed": "resolved"}.get(status, status)
        if status not in CONFIRMATION_STATUSES:
            raise ValueError(f"status must be one of "
                             f"{CONFIRMATION_STATUSES}")
        row["status"] = status
        for field in ("confirmed_balance", "sent_date", "received_date",
                      "contact", "alternative_procedure", "resolution"):
            if action.get(field) is not None:
                row[field] = action[field]
        if status == "received_difference" \
                and _f(row.get("confirmed_balance")) is None:
            raise ValueError("received_difference needs confirmed_balance")
        details = {"party": row.get("party"), "status": status}
    elif kind == "allocation_decision":
        row = find("allocations", "party")
        decision = _norm_key(action.get("decision")
                             or action.get("status"))
        decision = {"approve": "approved", "reject": "rejected",
                    "open": "open"}.get(decision, decision)
        if decision not in ("approved", "rejected", "open"):
            raise ValueError("decision must be approve, reject or open")
        row["status"] = decision
        if action.get("bills") is not None:
            row["decision_bills"] = action["bills"]
        if action.get("note") is not None:
            row["decision_note"] = action["note"]
        details = {"party": row.get("party"), "decision": decision}
    elif kind == "pbc_status":
        row = find("pbc", "item")
        status = _norm_key(action.get("status"))
        status = {"pending": "requested", "done": "reviewed",
                  "na": "not_applicable"}.get(status, status)
        if status not in PBC_STATUSES:
            raise ValueError(f"status must be one of {PBC_STATUSES}")
        row["status"] = status
        for field in ("evidence", "owner", "due_date"):
            if action.get(field) is not None:
                row[field] = action[field]
        details = {"item": row.get("item"), "status": status}
    elif kind == "clause_status":
        row = find("clauses", "clause")
        status = _norm_key(action.get("status"))
        status = {"na": "not_applicable", "done": "ready"}.get(
            status, status)
        if status not in CLAUSE_STATUSES:
            raise ValueError(f"status must be one of {CLAUSE_STATUSES}")
        row["status"] = status
        for field in ("evidence", "amount", "applicable"):
            if action.get(field) is not None:
                row[field] = action[field]
        details = {"clause": row.get("clause"), "status": status}
    elif kind == "signoff":
        role = _norm_key(action.get("role"))
        if role not in ("preparer", "reviewer"):
            raise ValueError("role must be preparer or reviewer")
        name = action.get("name") or action.get("by")
        if not name:
            raise ValueError("signoff needs name")
        ws["signoff"][role] = {
            "name": name,
            "date": _iso(_d(action.get("date") or action.get("at")))
            or _iso(_as_of(action.get("as_of")))}
        details = {"role": role, "name": name}
    elif kind == "lock":
        if locked:
            raise ValueError("Workspace is already locked")
        ws["lock"] = {"locked": True, "reason": action.get("reason"),
                      "by": action.get("by") or action.get("name"),
                      "at": _iso(_d(action.get("at")))
                      or _iso(_as_of(action.get("as_of")))}
        details = {"locked": True, "reason": action.get("reason")}
    elif kind == "reopen":
        if not locked:
            raise ValueError("Workspace is not locked")
        reason = str(action.get("reason") or "").strip()
        if not reason:
            raise ValueError("reopen requires a reason")
        ws["lock"] = {"locked": False, "reason": None, "by": None,
                      "at": None}
        details = {"locked": False, "reason": reason}
    elif kind == "msme_evidence":
        row = find("msme_payables", "vendor")
        for field in ("evidence", "category", "activity", "udyam"):
            if action.get(field) is not None:
                row[field] = action[field]
                details[field] = action[field]
        if not details:
            raise ValueError("msme_evidence needs evidence, category, "
                             "activity or udyam")
        details["vendor"] = row.get("vendor")

    entry = {
        "id": secrets.token_hex(6), "type": kind,
        "at": action.get("at") or int(time.time()),
        "by": action.get("by") or action.get("name"),
        "note": action.get("note"), "details": details,
    }
    ws["audit_trail"].append(entry)
    state["workspaces"][key] = ws
    save_state(state)
    evaluated = evaluate_workspace(ws, as_of=action.get("as_of"),
                                   contacts=_contacts())
    return {"client": ws["client"], "fy": ws["fy"], "action": entry,
            "workspace": evaluated, "readiness": evaluated["readiness"],
            "summary": evaluated["summary"]}


def _csv_content(headers: List[str], rows: List[List[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue()


def export_pack(client: str, fy: Any, what: str,
                as_of: Any = None) -> Dict[str, Any]:
    what = _norm_key(what)
    aliases = {"json": "close_pack_json", "close_pack": "close_pack_json",
               "trial_balance": "trial_balance_csv",
               "schedules": "schedules_csv", "msme": "msme_43bh_csv",
               "msme_43bh": "msme_43bh_csv",
               "confirmations": "confirmations_csv",
               "allocations": "allocations_csv", "pbc": "pbc_csv",
               "clauses": "clauses_csv"}
    what = aliases.get(what, what)
    if what not in EXPORT_KINDS:
        raise ValueError(f"what must be one of {EXPORT_KINDS}")
    result = evaluate_stored(client=client, fy=fy, as_of=as_of)
    base = f"{_slug(client)}-{_slug(result['fy'])}-{what}"
    if what == "close_pack_json":
        return {"filename": f"{base}.json",
                "content_type": "application/json",
                "content": json.dumps(result, indent=2, default=str)}
    if what == "trial_balance_csv":
        content = _csv_content(
            ["ledger", "group", "mapped_schedule", "debit", "credit",
             "net", "prior_net", "variance_pct", "age_days", "flags"],
            [[r["ledger"], r["group"], r["mapped_schedule"], r["debit"],
              r["credit"], r["net"], r["prior_net"], r["variance_pct"],
              r["age_days"], ";".join(r["flags"])]
             for r in result["trial_balance"]["rows"]])
    elif what == "schedules_csv":
        content = _csv_content(
            ["key", "label", "amount", "tb_amount", "status",
             "evidence_have", "evidence_total", "readiness_pct", "note"],
            [[s["key"], s["label"], s["amount"], s["tb_amount"],
              s["status"], s["evidence_have"], s["evidence_total"],
              s["readiness_pct"], s["note"]]
             for s in result["schedules"]])
    elif what == "msme_43bh_csv":
        content = _csv_content(
            ["vendor", "category", "activity", "udyam", "invoice_date",
             "acceptance_date", "agreed_days", "due_date", "amount",
             "paid_date", "paid_amount", "unpaid_amount", "state",
             "days_overdue", "disallowance_screening",
             "interest_screening", "section", "flags", "evidence"],
            [[r["vendor"], r["category"], r["activity"], r["udyam"],
              r["invoice_date"], r["acceptance_date"], r["agreed_days"],
              r["due_date"], r["amount"], r["paid_date"],
              r["paid_amount"], r["unpaid_amount"], r["state"],
              r["days_overdue"], r["disallowance_screening"],
              r["interest_screening"], r["section"],
              ";".join(r["flags"]), r["evidence"]]
             for r in result["msme"]["rows"]])
    elif what == "confirmations_csv":
        content = _csv_content(
            ["party", "type", "balance", "confirmed_balance",
             "difference", "state", "sent_date", "received_date",
             "age_days", "contact", "alternative_procedure",
             "resolution", "flags"],
            [[r["party"], r["type"], r["balance"],
              r["confirmed_balance"], r["difference"], r["state"],
              r["sent_date"], r["received_date"], r["age_days"],
              r["contact"], r["alternative_procedure"], r["resolution"],
              ";".join(r["flags"])]
             for r in result["confirmations"]["rows"]])
    elif what == "allocations_csv":
        rows = []
        for r in result["allocations"]["rows"]:
            if r["suggestions"]:
                for s in r["suggestions"]:
                    rows.append([r["id"], r["party"], r["type"],
                                 r["amount"], r["date"], r["reference"],
                                 r["status"], s["bill"], s["amount"],
                                 s["confidence"], s["method"],
                                 "; ".join(s["reasons"])])
            else:
                rows.append([r["id"], r["party"], r["type"], r["amount"],
                             r["date"], r["reference"], r["status"],
                             "", "", "", "", ";".join(r["flags"])])
        content = _csv_content(
            ["id", "party", "type", "amount", "date", "reference",
             "status", "suggested_bill", "suggested_amount",
             "confidence", "method", "reasons"], rows)
    elif what == "pbc_csv":
        content = _csv_content(
            ["area", "clause", "item", "owner", "due_date", "status",
             "ageing", "overdue", "evidence"],
            [[r["area"], r["clause"], r["item"], r["owner"],
              r["due_date"], r["status"], r["ageing"], r["overdue"],
              r["evidence"]] for r in result["pbc"]["rows"]])
    else:  # clauses_csv
        content = _csv_content(
            ["clause", "label", "applicable", "status", "status_source",
             "amount", "evidence"],
            [[c["clause"], c["label"], c["applicable"], c["status"],
              c["status_source"], c["amount"], c["evidence"]]
             for c in result["clauses"]])
    return {"filename": f"{base}.csv", "content_type": "text/csv",
            "content": content}
