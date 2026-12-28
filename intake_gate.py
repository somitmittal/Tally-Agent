#!/usr/bin/env python3
"""
Client Month-Close Gate: intake integrity & completeness checks for CA firms.

Why this exists
---------------
Document-to-Tally conversion and GSTR-2B matching are already shipped by
Tally (Docs by Ira), Vyapar TaxOne, Clear, Zoho and BUSY. The step those
tools leave to juniors and Excel is deciding whether a client-month is
actually *complete and safe to post*: the March statement that is really
February, the second bank account nobody sent, bills belonging to a sister
concern's GSTIN, the same invoice arriving on WhatsApp and email, and a
statement whose opening balance does not continue from last month's close.

This module runs that gate *before* optional-voucher staging. It never
posts, files, or messages a client by itself: it produces a checklist, a
grouped exception queue and a specific client query list for a human to
approve. Blocking exceptions stop the push unless a reviewer records an
explicit override reason, which is kept in the audit trail.

All checks are deterministic and offline. No GST portal credentials, no
cloud calls, no client data leaves the machine.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from workspace_state import atomic_write_text, resolve_state_path

WORKSPACE_ROOT = Path(__file__).resolve().parent
DEFAULT_STATE_PATH = WORKSPACE_ROOT / ".intake_gate_state.json"

# Document types a CA firm typically expects for a monthly bookkeeping client.
DOC_TYPES = {
    "bank_statement": "Bank statement",
    "purchase_invoices": "Purchase invoices / bills",
    "sales_register": "Sales register / sales invoices",
    "expense_bills": "Expense bills",
    "payroll": "Payroll / salary sheet",
    "gst_data": "GST data (2B / IMS export)",
    "tds_data": "TDS data / challans",
    "other": "Other document",
}

_GSTIN_RE = re.compile(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = re.sub(r"[₹,\s]", "", str(val))
    try:
        return float(s)
    except ValueError:
        return None


def _parse_date(val: Any) -> Optional[date]:
    s = str(val or "").strip()
    if not s:
        return None
    if len(s) == 8 and s.isdigit():  # Tally YYYYMMDD
        try:
            return datetime.strptime(s, "%Y%m%d").date()
        except ValueError:
            return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:11].strip(), fmt).date()
        except ValueError:
            continue
    return None


def _norm_text(val: Any) -> str:
    return re.sub(r"[^A-Z0-9]+", " ", str(val or "").upper()).strip()


def _norm_invoice_no(val: Any) -> str:
    s = str(val or "").strip().upper()
    s = re.sub(r"\b20\d{2}[-/]\d{2,4}\b", "", s)
    s = re.sub(r"\b\d{2}[-/]\d{2}\b", "", s)
    s = re.sub(r"^(TAX|INV|BILL|INVOICE|GST|TI|SI|PI)[-_/\\s]*", "", s)
    s = re.sub(r"[^A-Z0-9]", "", s)
    return s.lstrip("0") or s


def _extract_gstins(*values: Any) -> List[str]:
    found: List[str] = []
    for v in values:
        for m in _GSTIN_RE.findall(str(v or "").upper()):
            if m not in found:
                found.append(m)
    return found


def _money(val: Optional[float]) -> str:
    if val is None:
        return "?"
    return f"₹{val:,.2f}"


def voucher_signature(voucher: Dict[str, Any]) -> Optional[str]:
    """Stable identity for duplicate detection across batches and periods.

    Purchase/sales vouchers key on supplier/recipient GSTIN + normalised
    invoice number + amount. Bank vouchers key on date + amount + party +
    narration tokens. Returns None when there is not enough identity to
    accuse a voucher of being a duplicate (fail open, never guess).
    """
    v_type = str(voucher.get("voucher_type") or "").strip().title()
    amount = _safe_float(voucher.get("total_debit")) or _safe_float(voucher.get("amount"))
    if amount is None:
        entries = voucher.get("entries") or []
        debits = [abs(_safe_float(e.get("amount")) or 0.0) for e in entries
                  if (_safe_float(e.get("amount")) or 0.0) < 0]
        amount = round(sum(debits), 2) if debits else None
    if not amount:
        return None

    gstin = str(
        voucher.get("party_gstin") or voucher.get("supplier_gstin")
        or voucher.get("gstin") or ""
    ).strip().upper()
    invoice_no = _norm_invoice_no(
        voucher.get("invoice_number") or voucher.get("reference") or ""
    )
    # Auto-generated references (REF-0001) are not invoice identity.
    if invoice_no.startswith("REF") and invoice_no[3:].isdigit():
        invoice_no = ""

    if v_type in ("Purchase", "Sales", "Credit Note", "Debit Note") and gstin and invoice_no:
        return f"INV|{gstin}|{invoice_no}|{amount:.2f}"

    v_date = _parse_date(voucher.get("date"))
    party = _norm_text(voucher.get("party_ledger") or voucher.get("matched_party_ledger") or "")
    narration = _norm_text(voucher.get("narration") or "")
    # Narration tokens: keep words of 3+ chars, drop pure numbers (UTR noise
    # is handled separately via reference when present).
    tokens = " ".join(t for t in narration.split() if len(t) >= 3 and not t.isdigit())[:80]
    ref = _norm_text(voucher.get("bank_reference") or voucher.get("utr") or "")
    if v_date and (party or tokens or ref):
        return f"BNK|{v_date.isoformat()}|{amount:.2f}|{party}|{ref or tokens}"
    return None


def document_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


# --------------------------------------------------------------------------
# State (signatures + statement closing balances + audit runs), local JSON
# --------------------------------------------------------------------------

def load_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    try:
        state_path = resolve_state_path(state_path)
        if state_path.is_file():
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("clients", {})
                data.setdefault("audit_runs", [])
                return data
    except Exception:
        pass
    return {"clients": {}, "audit_runs": []}


def save_state(state: Dict[str, Any], state_path: Path = DEFAULT_STATE_PATH) -> None:
    atomic_write_text(state_path, json.dumps(state, indent=2, ensure_ascii=False))


def reset_state(state_path: Path = DEFAULT_STATE_PATH) -> Dict[str, Any]:
    state = {"clients": {}, "audit_runs": []}
    save_state(state, state_path)
    return state


def _client_key(profile: Dict[str, Any]) -> str:
    gstins = sorted(_extract_gstins(*(profile.get("gstins") or [])))
    name = _norm_text(profile.get("client_name") or "")
    return (gstins[0] if gstins else name) or "UNKNOWN-CLIENT"


# --------------------------------------------------------------------------
# The gate
# --------------------------------------------------------------------------

def evaluate_intake(
    profile: Dict[str, Any],
    documents: List[Dict[str, Any]],
    vouchers: Optional[List[Dict[str, Any]]] = None,
    state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate one client-period intake bundle.

    profile:   {client_name, gstins[], period_start, period_end,
                expected: [{doc_type, label?, account_last4?}],
                bank_accounts: [{bank?, account_last4}]}
    documents: [{filename, doc_type, account_last4?, detected_gstin?,
                 period_start?, period_end?, opening_balance?,
                 closing_balance?, total_debits?, total_credits?,
                 content_hash?, confidence?, pages?}]
    vouchers:  staged vouchers from the existing parser (optional).
    state:     persisted state from load_state() for cross-period checks.
    """
    vouchers = vouchers or []
    state = state or {"clients": {}, "audit_runs": []}
    exceptions: List[Dict[str, Any]] = []

    def flag(severity: str, code: str, title: str, detail: str,
             subject: str = "", action: str = "") -> None:
        exceptions.append({
            "severity": severity, "code": code, "title": title,
            "detail": detail, "subject": subject, "action": action,
        })

    client_name = str(profile.get("client_name") or "Client").strip()
    profile_gstins = _extract_gstins(*(profile.get("gstins") or []))
    period_start = _parse_date(profile.get("period_start"))
    period_end = _parse_date(profile.get("period_end"))
    period_label = (
        f"{period_start.isoformat()} to {period_end.isoformat()}"
        if period_start and period_end else "the period"
    )
    client_state = (state.get("clients") or {}).get(_client_key(profile), {})
    prior_signatures: Dict[str, Any] = client_state.get("voucher_signatures") or {}
    prior_closing: Dict[str, Any] = client_state.get("statement_closing") or {}

    # -- 1. Expected-document completeness -------------------------------
    expected = profile.get("expected") or []
    checklist: List[Dict[str, Any]] = []
    received_docs = list(documents or [])
    for item in expected:
        doc_type = str(item.get("doc_type") or "other").strip()
        label = str(item.get("label") or DOC_TYPES.get(doc_type, doc_type)).strip()
        account_last4 = str(item.get("account_last4") or "").strip()
        matches = [
            d for d in received_docs
            if str(d.get("doc_type") or "").strip() == doc_type
            and (not account_last4
                 or str(d.get("account_last4") or "").strip() == account_last4)
        ]
        status = "received" if matches else "missing"
        checklist.append({
            "doc_type": doc_type, "label": label,
            "account_last4": account_last4, "status": status,
            "files": [str(d.get("filename") or "") for d in matches],
        })
        if status == "missing":
            suffix = f" (account …{account_last4})" if account_last4 else ""
            flag(
                "error", "MISSING_DOCUMENT",
                f"Missing: {label}{suffix}",
                f"No {label.lower()}{suffix} was received for {client_name} "
                f"for {period_label}. Posting without it risks suspense "
                f"entries, missed ITC and a re-opened month.",
                subject=label,
                action=f"Ask the client for the {label.lower()}{suffix} "
                       f"for {period_label}.",
            )

    # -- 2. Per-document integrity ---------------------------------------
    seen_hashes: Dict[str, str] = {}
    for doc in received_docs:
        filename = str(doc.get("filename") or "(unnamed file)")
        doc_type = str(doc.get("doc_type") or "other").strip()

        content_hash = str(doc.get("content_hash") or "").strip().lower()
        if content_hash:
            if content_hash in seen_hashes:
                flag(
                    "error", "DUPLICATE_FILE",
                    "Same file received twice",
                    f"'{filename}' is byte-identical to "
                    f"'{seen_hashes[content_hash]}'. Posting both would "
                    f"double-count every entry in it.",
                    subject=filename,
                    action="Keep one copy; remove the duplicate from the batch.",
                )
                continue  # do not double-flag the duplicate's other checks
            else:
                seen_hashes[content_hash] = filename

        detected = _extract_gstins(doc.get("detected_gstin"), doc.get("recipient_gstin"))
        if profile_gstins and detected:
            foreign = [g for g in detected if g not in profile_gstins]
            if foreign:
                flag(
                    "error", "WRONG_ENTITY",
                    "Document belongs to a different GSTIN",
                    f"'{filename}' carries GSTIN {', '.join(foreign)}, which "
                    f"is not one of {client_name}'s GSTINs "
                    f"({', '.join(profile_gstins)}). This is how a sister "
                    f"concern's bills — and its ITC — land in the wrong books.",
                    subject=filename,
                    action="Confirm which entity this belongs to and move it "
                           "to that client's batch before posting.",
                )

        doc_start = _parse_date(doc.get("period_start"))
        doc_end = _parse_date(doc.get("period_end"))
        if period_start and period_end and (doc_start or doc_end):
            if (doc_end and doc_end < period_start) or (doc_start and doc_start > period_end):
                flag(
                    "error", "WRONG_PERIOD",
                    "Document is outside the client period",
                    f"'{filename}' covers "
                    f"{doc_start.isoformat() if doc_start else '?'} to "
                    f"{doc_end.isoformat() if doc_end else '?'}, outside "
                    f"{period_label}.",
                    subject=filename,
                    action="Check whether the client sent the wrong month; "
                           "request the correct period's document.",
                )
            elif doc_start and doc_end and (doc_start > period_start or doc_end < period_end):
                flag(
                    "warning", "PARTIAL_PERIOD",
                    "Document covers only part of the period",
                    f"'{filename}' covers {doc_start.isoformat()} to "
                    f"{doc_end.isoformat()}, but the client period is "
                    f"{period_label}. Entries outside the covered range "
                    f"will be missing.",
                    subject=filename,
                    action="Request a full-period document or confirm there "
                           "were no transactions in the uncovered days.",
                )

        confidence = _safe_float(doc.get("confidence"))
        if confidence is not None and confidence < 0.60:
            flag(
                "warning", "LOW_CONFIDENCE",
                "Unreadable / low-confidence document",
                f"'{filename}' parsed at {confidence:.0%} confidence. "
                f"Handwritten or poor-quality scans need human keying; "
                f"auto-posting them creates wrong amounts.",
                subject=filename,
                action="Ask for a clearer scan or key this document manually.",
            )

        # Bank statement continuity + arithmetic
        if doc_type == "bank_statement":
            account_last4 = str(doc.get("account_last4") or "").strip()
            opening = _safe_float(doc.get("opening_balance"))
            closing = _safe_float(doc.get("closing_balance"))
            debits = _safe_float(doc.get("total_debits"))
            credits = _safe_float(doc.get("total_credits"))

            expected_accounts = {
                str(a.get("account_last4") or "").strip()
                for a in (profile.get("bank_accounts") or [])
            } - {""}
            if expected_accounts and account_last4 and account_last4 not in expected_accounts:
                flag(
                    "warning", "UNKNOWN_BANK_ACCOUNT",
                    "Statement for an unlisted bank account",
                    f"'{filename}' is for account …{account_last4}, which is "
                    f"not in {client_name}'s known bank accounts "
                    f"({', '.join('…' + a for a in sorted(expected_accounts))}).",
                    subject=filename,
                    action="Confirm this account belongs to the client and "
                           "add it to the profile, or move the file.",
                )

            prior = prior_closing.get(account_last4) if account_last4 else None
            if prior is not None and opening is not None:
                prior_balance = _safe_float(prior.get("closing_balance"))
                if prior_balance is not None and abs(opening - prior_balance) > 0.01:
                    flag(
                        "error", "STATEMENT_DISCONTINUITY",
                        "Statement does not continue from last month",
                        f"'{filename}' opens at {_money(opening)}, but the "
                        f"last accepted statement for account "
                        f"…{account_last4} closed at {_money(prior_balance)} "
                        f"(difference {_money(abs(opening - prior_balance))}). "
                        f"A month/page is missing, or this is the wrong account.",
                        subject=filename,
                        action="Request the missing statement pages/month and "
                               "reconcile the gap before posting.",
                    )

            if None not in (opening, closing, debits, credits):
                computed = round(opening + credits - debits, 2)
                if abs(computed - closing) > 0.01:
                    flag(
                        "error", "STATEMENT_ARITHMETIC",
                        "Statement totals do not add up",
                        f"'{filename}': opening {_money(opening)} + credits "
                        f"{_money(credits)} − debits {_money(debits)} = "
                        f"{_money(computed)}, but the statement closing "
                        f"balance is {_money(closing)}. Pages are missing "
                        f"or extraction dropped transactions.",
                        subject=filename,
                        action="Re-request the complete statement; do not post "
                               "a partial extraction.",
                    )

    # -- 3. Voucher-level duplicates and period checks --------------------
    batch_signatures: Dict[str, int] = {}
    new_signatures: Dict[str, Dict[str, Any]] = {}
    for idx, voucher in enumerate(vouchers, 1):
        label = (
            str(voucher.get("reference") or "").strip()
            or f"voucher #{idx}"
        )
        party = str(voucher.get("party_ledger") or "").strip()
        subject = f"{label}" + (f" · {party}" if party else "")

        v_date = _parse_date(voucher.get("date"))
        if period_start and period_end and v_date and not (period_start <= v_date <= period_end):
            flag(
                "warning", "VOUCHER_OUTSIDE_PERIOD",
                "Voucher dated outside the client period",
                f"{subject} is dated {v_date.isoformat()}, outside "
                f"{period_label}. It may belong to another month's batch.",
                subject=subject,
                action="Move it to the correct period or confirm it is a "
                       "genuine back-dated entry.",
            )

        recipient_gstins = _extract_gstins(voucher.get("recipient_gstin"))
        if profile_gstins and recipient_gstins:
            foreign = [g for g in recipient_gstins if g not in profile_gstins]
            if foreign:
                flag(
                    "error", "WRONG_ENTITY",
                    "Voucher billed to a different GSTIN",
                    f"{subject} is billed to GSTIN {', '.join(foreign)}, "
                    f"not {client_name} ({', '.join(profile_gstins)}). "
                    f"ITC would be claimed in the wrong registration.",
                    subject=subject,
                    action="Move this voucher to the correct entity's books.",
                )

        signature = voucher_signature(voucher)
        if signature:
            if signature in batch_signatures:
                flag(
                    "error", "DUPLICATE_VOUCHER",
                    "Duplicate voucher inside this batch",
                    f"{subject} duplicates voucher "
                    f"#{batch_signatures[signature]} in the same batch "
                    f"(same party/invoice/amount identity).",
                    subject=subject,
                    action="Remove one copy before posting.",
                )
            elif signature in prior_signatures:
                prior = prior_signatures[signature] or {}
                flag(
                    "error", "DUPLICATE_VOUCHER_PRIOR",
                    "Already posted in an earlier batch",
                    f"{subject} matches a voucher accepted earlier"
                    + (f" for period {prior.get('period')}" if prior.get("period") else "")
                    + ". Re-posting would double-count it.",
                    subject=subject,
                    action="Remove it from this batch, or record an override "
                           "reason if it is a genuine repeat transaction.",
                )
            else:
                batch_signatures[signature] = idx
                new_signatures[signature] = {
                    "period": period_label,
                    "reference": label,
                    "party": party,
                    "accepted_at": None,
                }

    # -- 4. Score, status, client query list ------------------------------
    exceptions.sort(key=lambda e: (SEVERITY_ORDER.get(e["severity"], 9), e["code"]))
    error_count = sum(1 for e in exceptions if e["severity"] == "error")
    warning_count = sum(1 for e in exceptions if e["severity"] == "warning")
    received_count = sum(1 for c in checklist if c["status"] == "received")
    completeness = (
        round(100.0 * received_count / len(checklist), 1) if checklist else 100.0
    )
    status = "blocked" if error_count else ("review" if warning_count else "ready")

    # Only client-facing asks go in the query draft; internal fixes
    # (remove duplicate, move voucher) stay in the exception queue.
    client_facing = {"MISSING_DOCUMENT", "WRONG_PERIOD", "PARTIAL_PERIOD",
                     "STATEMENT_DISCONTINUITY", "STATEMENT_ARITHMETIC",
                     "LOW_CONFIDENCE"}
    query_lines = []
    seen_actions = set()
    for exc in exceptions:
        if exc.get("code") not in client_facing:
            continue
        action = exc.get("action") or ""
        if action and action not in seen_actions:
            seen_actions.add(action)
            query_lines.append(action)
    if query_lines:
        client_query = (
            f"Hi, for {client_name}'s books for {period_label}, we still need "
            f"the following before we can close the month:\n"
            + "\n".join(f"{i}. {line}" for i, line in enumerate(query_lines, 1))
            + "\nPlease share these at the earliest so GST/bookkeeping "
              "deadlines are not affected. Thank you."
        )
    else:
        client_query = ""

    return {
        "client_name": client_name,
        "period": period_label,
        "status": status,
        "ready_to_post": error_count == 0,
        "completeness_percent": completeness,
        "checklist": checklist,
        "exceptions": exceptions,
        "summary": {
            "expected_documents": len(checklist),
            "received_documents": received_count,
            "missing_documents": len(checklist) - received_count,
            "documents_checked": len(received_docs),
            "vouchers_checked": len(vouchers),
            "errors": error_count,
            "warnings": warning_count,
        },
        "client_query": client_query,
        "_new_signatures": new_signatures,
        "_statement_closing": {
            str(d.get("account_last4") or "").strip(): {
                "closing_balance": _safe_float(d.get("closing_balance")),
                "period": period_label,
                "filename": str(d.get("filename") or ""),
            }
            for d in received_docs
            if str(d.get("doc_type") or "") == "bank_statement"
            and str(d.get("account_last4") or "").strip()
            and _safe_float(d.get("closing_balance")) is not None
        },
    }


def accept_intake(
    profile: Dict[str, Any],
    documents: List[Dict[str, Any]],
    vouchers: Optional[List[Dict[str, Any]]] = None,
    override_reason: str = "",
    state_path: Path = DEFAULT_STATE_PATH,
) -> Dict[str, Any]:
    """Evaluate and, if clean (or explicitly overridden), persist the
    baseline: voucher signatures + statement closing balances + audit run.

    This is the moment a CA reviewer says "this client-month is accepted".
    Future batches are then checked against this baseline, which is what
    catches re-sent statements and duplicate invoices next month.
    """
    state = load_state(state_path)
    result = evaluate_intake(profile, documents, vouchers, state=state)
    override_reason = str(override_reason or "").strip()

    if result["summary"]["errors"] and not override_reason:
        result["accepted"] = False
        result["acceptance_note"] = (
            "Not accepted: blocking exceptions remain. Resolve them or "
            "record an override reason."
        )
        return result

    key = _client_key(profile)
    client_state = state["clients"].setdefault(
        key, {"voucher_signatures": {}, "statement_closing": {}}
    )
    now = int(time.time())
    for signature, meta in result["_new_signatures"].items():
        meta = dict(meta)
        meta["accepted_at"] = now
        client_state["voucher_signatures"][signature] = meta
    for account, closing in result["_statement_closing"].items():
        closing = dict(closing)
        closing["accepted_at"] = now
        client_state["statement_closing"][account] = closing

    audit_id = secrets.token_hex(6)
    state["audit_runs"].append({
        "audit_id": audit_id,
        "client_key": key,
        "client_name": result["client_name"],
        "period": result["period"],
        "status": result["status"],
        "errors": result["summary"]["errors"],
        "warnings": result["summary"]["warnings"],
        "completeness_percent": result["completeness_percent"],
        "override_reason": override_reason,
        "signatures_recorded": len(result["_new_signatures"]),
        "timestamp": now,
    })
    save_state(state, state_path)

    result["accepted"] = True
    result["audit_id"] = audit_id
    result["acceptance_note"] = (
        f"Accepted with override: {override_reason}" if override_reason
        else "Accepted. Baseline saved for next month's continuity and "
             "duplicate checks."
    )
    return result


def public_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Strip internal persistence payloads before returning over the API."""
    return {k: v for k, v in result.items() if not k.startswith("_")}
