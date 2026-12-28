#!/usr/bin/env python3
"""
Deterministic Learned Ledger Rules Engine
Remembers accountant corrections (Vendor/Keyword/GSTIN -> Tally Ledger & Voucher Type)
locally so recurring bills & bank entries map with 100% accuracy without cloud training.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from workspace_state import atomic_write_text, resolve_state_path

DEFAULT_RULES_PATH = Path(__file__).resolve().parent / ".ledger_rules.json"


def _ensure_file(path: Path) -> None:
    path = resolve_state_path(path)
    if not path.exists():
        atomic_write_text(path, "[]")
    return path


def load_rules(rules_path: Path = DEFAULT_RULES_PATH) -> List[Dict[str, Any]]:
    rules_path = _ensure_file(rules_path)
    try:
        data = json.loads(rules_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_rules(rules: List[Dict[str, Any]], rules_path: Path = DEFAULT_RULES_PATH) -> None:
    atomic_write_text(rules_path, json.dumps(rules, indent=2, ensure_ascii=False))


def add_rule(
    pattern: str,
    ledger_name: str,
    voucher_type: str = "",
    gstin: str = "",
    match_type: str = "contains",
    rules_path: Path = DEFAULT_RULES_PATH,
) -> Dict[str, Any]:
    pattern_clean = (pattern or "").strip()
    ledger_clean = (ledger_name or "").strip()
    if not pattern_clean or not ledger_clean:
        raise ValueError("Both pattern and ledger_name are required.")

    rules = load_rules(rules_path)
    # Upsert if same pattern (case-insensitive)
    for r in rules:
        if r.get("pattern", "").lower() == pattern_clean.lower():
            r["ledger_name"] = ledger_clean
            r["voucher_type"] = (voucher_type or "").strip()
            r["gstin"] = (gstin or "").strip().upper()
            r["match_type"] = match_type
            r["updated_at"] = datetime.now().isoformat(timespec="seconds")
            save_rules(rules, rules_path)
            return r

    new_rule = {
        "id": uuid.uuid4().hex[:10],
        "pattern": pattern_clean,
        "ledger_name": ledger_clean,
        "voucher_type": (voucher_type or "").strip(),
        "gstin": (gstin or "").strip().upper(),
        "match_type": match_type,
        "hits": 0,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    rules.insert(0, new_rule)
    save_rules(rules, rules_path)
    return new_rule


def delete_rule(rule_id: str, rules_path: Path = DEFAULT_RULES_PATH) -> bool:
    rules = load_rules(rules_path)
    filtered = [r for r in rules if r.get("id") != rule_id]
    if len(filtered) == len(rules):
        return False
    save_rules(filtered, rules_path)
    return True


def _matches_rule(rule: Dict[str, Any], text: str, gstin: str = "") -> bool:
    r_gstin = (rule.get("gstin") or "").strip().upper()
    if r_gstin and gstin and r_gstin == gstin.strip().upper():
        return True
    pat = (rule.get("pattern") or "").strip().lower()
    if not pat:
        return False
    txt = text.lower()
    if rule.get("match_type") == "exact":
        return txt.strip() == pat
    return pat in txt


def apply_rules_to_vouchers(
    vouchers: List[Dict[str, Any]],
    rules_path: Path = DEFAULT_RULES_PATH,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Applies saved deterministic rules to extracted vouchers.
    Updates non-bank/non-tax party/expense ledger names and optional voucher_type.
    Returns (updated_vouchers, matched_count).
    """
    rules = load_rules(rules_path)
    if not rules or not vouchers:
        return vouchers, 0

    matched_count = 0
    dirty = False

    for v in vouchers:
        entries = v.get("entries", []) or []
        narration = str(v.get("narration", ""))
        gstin = str(v.get("gstin", ""))
        entry_names = " ".join(str(e.get("ledger") or e.get("ledger_name") or "") for e in entries)
        searchable = f"{narration} {entry_names}"

        matched_rule: Optional[Dict[str, Any]] = None
        for r in rules:
            if _matches_rule(r, searchable, gstin):
                matched_rule = r
                break

        if not matched_rule:
            continue

        target_ledger = matched_rule["ledger_name"]
        updated = False
        for e in entries:
            lname = str(e.get("ledger") or e.get("ledger_name") or "").strip()
            llow = lname.lower()
            # Skip bank, cash, and tax ledgers so we only remap the party/expense side
            if any(tok in llow for tok in ("bank", "cash", "cgst", "sgst", "igst", "cess", "tds")):
                continue
            if "ledger" in e or "ledger_name" not in e:
                e["ledger"] = target_ledger
            if "ledger_name" in e:
                e["ledger_name"] = target_ledger
            e["matched_status"] = "RULE_MATCHED"
            e["needs_review"] = False
            updated = True
            break

        if updated:
            if matched_rule.get("voucher_type"):
                v["voucher_type"] = matched_rule["voucher_type"]
            v["rule_applied"] = matched_rule["pattern"]
            matched_rule["hits"] = int(matched_rule.get("hits", 0)) + 1
            matched_count += 1
            dirty = True

    if dirty:
        save_rules(rules, rules_path)

    return vouchers, matched_count
