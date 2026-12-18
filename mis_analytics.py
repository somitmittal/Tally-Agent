#!/usr/bin/env python3
"""
Real-Time MIS, Cash Flow & AR/AP Ageing Analytics Engine
Computes live financial intelligence from Tally vouchers and staged documents:
- Monthly Inflow / Outflow / Net Cash Flow
- Payables (AP) & Receivables (AR) Ageing Buckets (0-30, 31-60, 61-90, 90+ days)
- Top Expense Ledgers & Top Revenue Sources
- Monthly Burn & Estimated Cash Runway
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import re
from typing import Any, Dict, List, Optional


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


def _parse_date(val: Any) -> Optional[datetime]:
    s = str(val or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(s[:11].strip(), fmt)
        except ValueError:
            continue
    return None


def compute_mis_analytics(
    vouchers: List[Dict[str, Any]],
    reference_date: Optional[datetime] = None,
    opening_cash_balance: float = 0.0,
) -> Dict[str, Any]:
    """
    Computes Cash Flow, AR/AP Ageing, Top Ledgers, and Runway from a list of vouchers.
    """
    ref_dt = reference_date or datetime.now()
    monthly: Dict[str, Dict[str, float]] = defaultdict(lambda: {"inflow": 0.0, "outflow": 0.0})
    expense_totals: Dict[str, float] = defaultdict(float)
    income_totals: Dict[str, float] = defaultdict(float)

    ar_buckets = {"0_30": 0.0, "31_60": 0.0, "61_90": 0.0, "90_plus": 0.0}
    ap_buckets = {"0_30": 0.0, "31_60": 0.0, "61_90": 0.0, "90_plus": 0.0}

    total_inflow = 0.0
    total_outflow = 0.0

    for v in vouchers:
        vtype = str(v.get("voucher_type", "")).strip()
        dt = _parse_date(v.get("date"))
        month_key = dt.strftime("%Y-%m") if dt else "Unknown"
        age_days = max(0, (ref_dt - dt).days) if dt else 0

        entries = v.get("entries", []) or []
        voucher_total = 0.0
        party_ledger = ""

        for e in entries:
            amt = _safe_float(e.get("amount", 0.0))
            lname = str(e.get("ledger") or e.get("ledger_name") or "").strip()
            llow = lname.lower()
            if amt < 0:
                voucher_total += abs(amt)
            if not party_ledger and not any(t in llow for t in ("bank", "cash", "cgst", "sgst", "igst", "purchase", "sales")):
                party_ledger = lname

        if voucher_total == 0:
            voucher_total = sum(abs(_safe_float(e.get("amount", 0))) for e in entries) / 2.0

        # Cash flow & top ledgers classification
        if vtype in ("Receipt", "Sales"):
            total_inflow += voucher_total
            monthly[month_key]["inflow"] += voucher_total
            if party_ledger:
                income_totals[party_ledger] += voucher_total
            if vtype == "Sales":
                _add_ageing_bucket(ar_buckets, age_days, voucher_total)
        elif vtype in ("Payment", "Purchase"):
            total_outflow += voucher_total
            monthly[month_key]["outflow"] += voucher_total
            if party_ledger:
                expense_totals[party_ledger] += voucher_total
            if vtype == "Purchase":
                _add_ageing_bucket(ap_buckets, age_days, voucher_total)

    # Sort monthly series chronologically
    sorted_months = sorted([k for k in monthly.keys() if k != "Unknown"])
    if "Unknown" in monthly:
        sorted_months.append("Unknown")

    cashflow_series = []
    for m in sorted_months:
        inf = round(monthly[m]["inflow"], 2)
        outf = round(monthly[m]["outflow"], 2)
        cashflow_series.append({
            "period": m,
            "inflow": inf,
            "outflow": outf,
            "net": round(inf - outf, 2),
        })

    num_months = max(len([m for m in sorted_months if m != "Unknown"]), 1)
    avg_monthly_burn = round(total_outflow / num_months, 2)
    net_cashflow = round(total_inflow - total_outflow, 2)
    est_cash = round(max(0.0, opening_cash_balance + net_cashflow), 2)
    runway_months = round(est_cash / avg_monthly_burn, 1) if avg_monthly_burn > 0 else 99.9

    top_expenses = [
        {"ledger": k, "amount": round(val, 2)}
        for k, val in sorted(expense_totals.items(), key=lambda x: x[1], reverse=True)[:6]
    ]
    top_incomes = [
        {"ledger": k, "amount": round(val, 2)}
        for k, val in sorted(income_totals.items(), key=lambda x: x[1], reverse=True)[:6]
    ]

    return {
        "kpis": {
            "voucher_count": len(vouchers),
            "total_inflow": round(total_inflow, 2),
            "total_outflow": round(total_outflow, 2),
            "net_cashflow": net_cashflow,
            "avg_monthly_burn": avg_monthly_burn,
            "estimated_cash": est_cash,
            "runway_months": runway_months,
            "receivables_total": round(sum(ar_buckets.values()), 2),
            "payables_total": round(sum(ap_buckets.values()), 2),
        },
        "cashflow_series": cashflow_series,
        "ageing": {
            "receivables": {k: round(v, 2) for k, v in ar_buckets.items()},
            "payables": {k: round(v, 2) for k, v in ap_buckets.items()},
        },
        "top_expenses": top_expenses,
        "top_incomes": top_incomes,
    }


def _add_ageing_bucket(buckets: Dict[str, float], age_days: int, amount: float) -> None:
    if age_days <= 30:
        buckets["0_30"] += amount
    elif age_days <= 60:
        buckets["31_60"] += amount
    elif age_days <= 90:
        buckets["61_90"] += amount
    else:
        buckets["90_plus"] += amount
