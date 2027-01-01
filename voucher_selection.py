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
import hashlib
import math
from posting_checks import money
import os
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List
from workspace_state import atomic_write_text, file_lock, resolve_state_path

REGISTRY_PATH = Path(__file__).parent / ".completed_vouchers.json"

CONFIDENCE_GATE = 75


def _amount(value: Any) -> float:
    try:
        return float(money(value))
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


def _collapse(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().lower().strip(" .,")


def _canon_company(value) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", _collapse(value))
    text = re.sub(r"\s+", " ", text).strip()
    for suffix in (" private limited", " pvt ltd", " limited", " ltd", " llp"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


def _canon_date(raw) -> str:
    text = str(raw or "").strip()
    for fmt in ("%Y%m%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y",
                "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y",
                "%b %d, %Y", "%d-%b-%y", "%d-%m-%y", "%b %d %Y",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y%m%d")
        except ValueError:
            continue
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) == 8 and text[2:3] in "/-.":
        return digits[4:] + digits[2:4] + digits[:2]
    if len(digits) == 7 and text[1:2] in "/-.":  # 1/4/2026
        return digits[3:] + digits[1:3] + "0" + digits[0]
    return digits


def fingerprint(voucher: Dict[str, Any], company: str = "") -> str:
    """Identity from what actually posts. Canonicalised so the same
    voucher re-uploaded with a different date format, extra spaces or a
    zero-amount line still fingerprints identically."""
    by_ledger = {}
    for e in voucher.get("entries", []) if isinstance(voucher, dict) else []:
        if not isinstance(e, dict):
            continue
        try:
            amt = money(e.get("amount"))
        except ValueError:
            continue  # Ineligible rows never participate in posting.
        if amt == 0:
            continue
        key = _collapse(e.get("ledger"))
        by_ledger[key] = by_ledger.get(key, Decimal("0")) + amt
    lines = [f"{k}={v:.2f}" for k, v in by_ledger.items() if v != 0]
    return "|".join([
        _canon_company(company), _collapse(voucher.get("voucher_type")),
        _canon_date(voucher.get("date")), re.sub(r"[^a-z0-9]+", "", _collapse(voucher.get("reference"))),
        ";".join(sorted(lines)),
    ])


class RegistryCorrupt(RuntimeError):
    """Completed-voucher registry exists but cannot be read. Duplicate
    protection must fail loud, never silently switch off."""


def company_registry_path(company: str, base=None) -> Path:
    """Company-scoped (not workspace-scoped) registry: two workspaces
    bound to the same Tally company share duplicate protection."""
    root = Path(base) if base else (
        Path(os.environ["TALLYBRIDGE_WORKSPACES_DIR"]).parent / "company-registry"
        if os.environ.get("TALLYBRIDGE_WORKSPACES_DIR")
        else Path(__file__).parent / ".web_uploads" / "company-registry")
    digest = hashlib.sha256(_canon_company(company).encode()).hexdigest()[:32]
    return root / digest / "registry.json"


def load_completed_registry(path: Path = REGISTRY_PATH) -> List[str]:
    path = resolve_state_path(path)
    if not path.exists():
        return []
    if not path.is_file():
        raise RegistryCorrupt("Completed-voucher registry is not a regular file.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RegistryCorrupt(f"Completed-voucher registry is unreadable: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("fingerprints"), list):
        raise RegistryCorrupt("Completed-voucher registry has an unexpected shape.")
    return [str(x) for x in data["fingerprints"]]


def record_completed(fingerprints, path: Path = REGISTRY_PATH) -> None:
    """Locked load-modify-write (cross-process), no eviction: evicting
    old fingerprints would make old vouchers re-postable. Raises on
    failure so callers surface a warning instead of losing protection."""
    path = resolve_state_path(path)
    with file_lock(path):
        merged = list(dict.fromkeys(load_completed_registry(path) + list(fingerprints)))
        atomic_write_text(path, json.dumps({"fingerprints": merged}, indent=2))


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
            total += money(e.get("amount"))
        except (InvalidOperation, ValueError, TypeError):
            reasons.append("Invalid amount on an entry line")
            break
    if entries and total != Decimal("0"):
        reasons.append("Debits and credits do not balance")
    if isinstance(voucher.get("confidence"), (str, bool)) or isinstance(voucher.get("_confidence"), (str, bool)):
        reasons.append("Confidence is unreadable — review individually")
    conf = _confidence_pct(voucher)
    if conf is not None and (not math.isfinite(conf) or conf > 100):
        reasons.append("Invalid confidence score")
    elif conf is not None and conf < CONFIDENCE_GATE:
        reasons.append(f"Confidence {conf:.0f}% is below the {CONFIDENCE_GATE}% gate — review individually")
    if bulk and (voucher.get("bulk_eligible") is False or str(voucher.get("bulk_eligible")).strip().lower() in ("false", "no", "0")):
        reasons.append(voucher.get("bulk_exclusion_reason")
                       or "Review individually — not eligible for bulk posting")
    if voucher.get("compliance_flags") and not isinstance(voucher.get("compliance_flags"), list):
        reasons.append("Compliance status is unreadable — review individually")
    for flag in voucher.get("compliance_flags") or [] if isinstance(voucher.get("compliance_flags"), list) else []:
        if isinstance(flag, dict) and flag.get("severity") == "error":
            reasons.append(flag.get("message") or "Compliance error must be resolved first")
            break
    if completed_fingerprints:
        fp = fingerprint(voucher, company)
        if fp in set(completed_fingerprints) and voucher.get("_duplicateOverrideFp") != fp:
            reasons.append("Possible duplicate — same date, reference, amount and party already posted")
    if voucher.get("posting_blocked"):
        reasons.append("Resolve the blocking review flags before posting")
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
