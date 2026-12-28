"""Multi-select voucher posting gates and Completed/Pending segregation.

Pure, deterministic helpers shared by the web server (enforcement) and tests.
The browser mirrors these rules for display, but the server re-checks every
voucher before posting, so a tampered or stale client cannot bulk-post an
ineligible voucher.

Gate rules (existing product safety rules, now enforced on bulk post):
- already posted vouchers are Completed and never re-posted;
- unbalanced vouchers and vouchers with a missing ledger cannot post;
- confidence below 75% (when a confidence is recorded) cannot post;
- bulk-ineligible drafts (e.g. LLM-parsed, until a live-model pass) cannot
  be bulk-posted; they must be reviewed and posted individually;
- compliance errors / blocking exceptions cannot post.
"""
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List

REGISTRY_PATH = Path(__file__).parent / ".completed_vouchers.json"

CONFIDENCE_GATE = 75


def _amount(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def voucher_amount(voucher: Dict[str, Any]) -> float:
    """Voucher value: total of credit (positive) legs, rounded to paise."""
    return round(sum(_amount(e.get("amount")) for e in voucher.get("entries", [])
                     if _amount(e.get("amount")) > 0), 2)


def is_completed(voucher: Dict[str, Any]) -> bool:
    return voucher.get("_pushStatus") == "SUCCESS" or voucher.get("status") == "completed"


def _confidence_pct(voucher: Dict[str, Any]):
    conf = voucher.get("confidence")
    if conf is None:
        conf = voucher.get("_confidence")
    if conf is None:
        return None
    try:
        conf = float(conf)
    except (TypeError, ValueError):
        return None
    return conf * 100 if conf <= 1 else conf


def fingerprint(voucher: Dict[str, Any], company: str = "") -> str:
    """Identity from what actually posts: company, type, date, reference and
    the sorted entry lines (ledger + signed amount). Party fields are not
    trusted — they go stale when an entry ledger is edited."""
    lines = sorted(
        f"{(e.get('ledger') or '').strip().lower()}={_amount(e.get('amount')):.2f}"
        for e in voucher.get("entries", []))
    return "|".join([
        (company or "").strip().lower(),
        (voucher.get("voucher_type") or "").strip().lower(),
        str(voucher.get("date") or "").replace("-", ""),
        str(voucher.get("reference") or "").strip().lower(),
        ";".join(lines),
    ])


def load_completed_registry(path: Path = REGISTRY_PATH) -> List[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data.get("fingerprints", [])) if isinstance(data, dict) else []
    except Exception:
        return []


def record_completed(fingerprints, path: Path = REGISTRY_PATH) -> None:
    try:
        merged = list(dict.fromkeys(load_completed_registry(path) + list(fingerprints)))
        path.write_text(json.dumps({"fingerprints": merged[-5000:]}, indent=2),
                        encoding="utf-8")
    except Exception:
        pass


def eligibility_reasons(voucher: Dict[str, Any], bulk: bool = True,
                        completed_fingerprints=None, company: str = "") -> List[str]:
    """Human-readable reasons this voucher cannot post (empty = ready)."""
    reasons: List[str] = []
    if is_completed(voucher):
        return ["Already posted — see Completed"]
    entries = voucher.get("entries") or []
    if not entries or any(not (e.get("ledger") or "").strip() for e in entries):
        reasons.append("Missing ledger name on an entry line")
    if entries and voucher_amount(voucher) <= 0:
        reasons.append("Amount is zero — nothing to post")
    total = Decimal("0")
    for e in entries:
        try:
            total += Decimal(str(e.get("amount") or 0))
        except (InvalidOperation, ValueError, TypeError):
            reasons.append("Invalid amount on an entry line")
            break
    if entries and total != Decimal("0"):
        reasons.append("Debits and credits do not balance")
    conf = _confidence_pct(voucher)
    if conf is not None and conf < CONFIDENCE_GATE:
        reasons.append(f"Confidence {conf:.0f}% is below the {CONFIDENCE_GATE}% gate — review individually")
    if bulk and voucher.get("bulk_eligible") is False:
        reasons.append(voucher.get("bulk_exclusion_reason")
                       or "Review individually — not eligible for bulk posting")
    for flag in voucher.get("compliance_flags") or []:
        if isinstance(flag, dict) and flag.get("severity") == "error":
            reasons.append(flag.get("message") or "Compliance error must be resolved first")
            break
    if completed_fingerprints:
        fp = fingerprint(voucher, company)
        if fp in set(completed_fingerprints) and voucher.get("_duplicateOverrideFp") != fp:
            reasons.append("Possible duplicate — same date, reference, amount and party already posted")
    if voucher.get("blocking_exception"):
        reasons.append(str(voucher["blocking_exception"]))
    return reasons


def is_eligible(voucher: Dict[str, Any], bulk: bool = True) -> bool:
    return not eligibility_reasons(voucher, bulk=bulk)


def partition(vouchers: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Segregate into pending (actionable) and completed (read-only)."""
    return {
        "pending": [v for v in vouchers if not is_completed(v)],
        "completed": [v for v in vouchers if is_completed(v)],
    }


def selection_summary(vouchers: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts/totals for the selection bar; only eligible selections count."""
    parts = partition(vouchers)
    selected = [v for v in parts["pending"]
                if v.get("_selected") and is_eligible(v, bulk=True)]
    ready = [v for v in parts["pending"] if is_eligible(v, bulk=True)]
    return {
        "pending_count": len(parts["pending"]),
        "completed_count": len(parts["completed"]),
        "ready_count": len(ready),
        "needs_review_count": len(parts["pending"]) - len(ready),
        "selected_count": len(selected),
        "selected_total": round(sum(voucher_amount(v) for v in selected), 2),
    }
