#!/usr/bin/env python3
"""AI-native layer for TallyBridge — honest by construction.

Deterministic / offline by default. Every figure comes from local state the
desks already show; the parser never invents amounts, parties or deadlines.
A cloud model is never required and never used for figures (see
``ai_mode_label``). Agents only *propose*; a human approves before anything
posts or sends.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from workspace_state import atomic_write_text, resolve_state_path

ROOT = Path(__file__).resolve().parent
try:
    import llm_intent as _llm
except Exception:  # pragma: no cover - LLM layer optional at import time
    _llm = None
STATE_PATH = ROOT / ".ai_native_state.json"

AGENTS = {
    "extract": ("Extract agent", "Turns documents and one-line notes into review-ready voucher drafts."),
    "recon": ("Recon agent", "Matches books against 2B / 26AS / outstanding and flags what does not agree."),
    "chaser": ("Chaser agent", "Prepares chase drafts for blocked and overdue money. You approve; you send."),
    "close": ("Close agent", "Watches month-end, GST, TDS, balance-sheet and export blockers."),
}


def ai_mode_label() -> Dict[str, Any]:
    """Engine status: Ollama local > OpenRouter > Gemini (env keys) > offline."""
    if _llm is not None:
        st = _llm.engine_status()
        return {"mode": st["provider"], "label": st["label"], "pill": st["pill"],
                "provider": st["provider"], "model": st["model"],
                "privacy": st["privacy"], "figures_from": st["figures_from"],
                "local": st.get("local"), "cloud": st.get("cloud"), "setup": st["setup"],
                "budget_seconds": st.get("budget_seconds")}
    return {"mode": "offline", "provider": "offline", "model": "",
            "label": "Offline rules — figures from your data, nothing leaves this computer",
            "pill": "Offline rules", "privacy": "Nothing leaves this computer.",
            "figures_from": "local state only"}


def inr(n: Any) -> str:
    try:
        v = float(n or 0)
    except (TypeError, ValueError):
        v = 0.0
    paise = int(round(abs(v) * 100)) % 100
    s = f"{int(abs(v))}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-₹" if v < 0 else "₹") + s + (f".{paise:02d}" if paise else "")


# ---------------------------------------------------------------- state
def load_ai_state(path: Path = STATE_PATH) -> Dict[str, Any]:
    path = resolve_state_path(path)
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("decisions", {})
            d.setdefault("audit", [])
            d.setdefault("clients", [])
            d.setdefault("learned", [])
            d.setdefault("extract_proposals", [])
            return d
    except Exception:
        pass
    return {"decisions": {}, "audit": [], "clients": [], "learned": [], "extract_proposals": []}


def save_ai_state(state: Dict[str, Any], path: Path = STATE_PATH) -> None:
    atomic_write_text(path, json.dumps(state, indent=2, ensure_ascii=False))


def reset_ai_state(path: Path = STATE_PATH) -> Dict[str, Any]:
    st = {"decisions": {}, "audit": [], "clients": [], "learned": []}
    save_ai_state(st, path)
    return st


def reset_decisions(path: Path = STATE_PATH) -> Dict[str, Any]:
    """Clear demo decisions/audit only; learned rules and clients survive."""
    st = load_ai_state(path)
    st["decisions"] = {}
    st["audit"] = []
    st["extract_proposals"] = []
    save_ai_state(st, path)
    return st


def plural(n: int, word: str, plural_word: str = "") -> str:
    return f"{n} {word if n == 1 else (plural_word or word + 's')}"


def _audit(state: Dict[str, Any], action: str, detail: str) -> None:
    state["audit"].insert(0, {
        "at": datetime.now().isoformat(timespec="seconds"),
        "action": action, "detail": detail,
    })
    state["audit"] = state["audit"][:200]


# ---------------------------------------------------------------- NL intake
_AMOUNT_RE = re.compile(
    r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)\s*"
    r"(crore|crores|cr|lakh|lakhs|lac|lacs|l|hazaar|hazar|thousand|k)?\b", re.I)
_MULT = {"k": 1_000, "thousand": 1_000, "hazaar": 1_000, "hazar": 1_000,
         "l": 100_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000,
         "lacs": 100_000, "cr": 10_000_000, "crore": 10_000_000,
         "crores": 10_000_000}
_HINDI_NUM = {"ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
              "chhe": 6, "saat": 7, "aath": 8, "nau": 9, "dus": 10, "das": 10,
              "bees": 20, "tees": 30, "chalis": 40, "pachas": 50, "saath": 60,
              "sattar": 70, "assi": 80, "nabbe": 90, "sau": 100, "dedh": 1.5,
              "dhai": 2.5, "aadha": 0.5}
_WORD_AMOUNT_RE = re.compile(
    r"\b(" + "|".join(_HINDI_NUM) + r")\s+(hazaar|hazar|lakh|lakhs|crore|crores|thousand)\b", re.I)

# keyword -> (ledger, confidence, reason)
_LEDGER_HINTS = [
    (r"\brent\b|kiraya", "Rent", 92, "“rent/kiraya” maps to the Rent ledger"),
    (r"swiggy|zomato|food|lunch|dinner|tea|coffee|chai|nashta|khana", "Staff Welfare", 84, "food/tea usually books to Staff Welfare"),
    (r"salary|salaries|wages|payroll|tankhwah|paghar", "Salaries", 90, "salary keyword"),
    (r"electricity|power bill|bescom|msedcl|bijli", "Electricity Charges", 88, "utility bill keyword"),
    (r"fuel|petrol|diesel", "Fuel Expenses", 88, "fuel keyword"),
    (r"internet|broadband|wifi|mobile|phone bill|airtel|jio", "Telephone & Internet", 85, "telecom keyword"),
    (r"travel|flight|hotel|taxi|uber|ola|cab", "Travelling Expenses", 85, "travel keyword"),
    (r"software|subscription|saas|aws|google workspace", "Software Subscription", 84, "software keyword"),
    (r"advertis|ads?\b|marketing", "Advertisement", 84, "marketing keyword"),
    (r"stationery|printing|paper", "Printing & Stationery", 84, "stationery keyword"),
    (r"insurance|premium", "Insurance", 86, "insurance keyword"),
    (r"depreciation", "Depreciation", 90, "depreciation keyword"),
    (r"interest|emi|loan", "Interest / Loan EMI", 80, "interest/EMI keyword"),
    (r"consult|professional fee|legal|audit fee", "Professional Charges", 82, "professional-fee keyword"),
    (r"repair|maintenance", "Repairs & Maintenance", 84, "repairs keyword"),
    (r"courier|freight|transport|shipping", "Freight & Courier", 84, "freight keyword"),
]
_BANKS = [("hdfc", "HDFC Bank Current A/c"), ("icici", "ICICI Bank Current A/c"),
          ("sbi", "SBI Current A/c"), ("axis", "Axis Bank Current A/c"),
          ("kotak", "Kotak Bank Current A/c"), ("pnb", "PNB Current A/c"),
          ("cash", "Cash"), ("upi", "UPI / Bank")]


_ENG_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
            "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
            "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
            "seventy": 70, "eighty": 80, "ninety": 90}
_ALL_NUM = {**_HINDI_NUM, **_ENG_NUM, "sawa": 1.25, "paune": 0.75}
_UNIT_RE = r"(hazaar|hazar|thousand|lakh|lakhs|lac|lacs|crore|crores|cr|k)\b"


_SPACED_NUM_RE = re.compile(
    r"(?<!\d)(?:\d{1,3}(?:[ \t]+\d{3})+|\d{1,2}(?:[ \t]+\d{2})+[ \t]+\d{3})(?:\.\d+)?(?!\d)"
)


def _normalize_spaced_numbers(text: str) -> str:
    """Collapse speech-recognition spaces inside grouped numbers (e.g. '45 000' -> '45000', '1 25 000' -> '125000')."""
    if not text:
        return ""
    return _SPACED_NUM_RE.sub(lambda m: re.sub(r"[ \t]+", "", m.group(0)), text)


def _amount_spans(text: str) -> List[tuple]:
    """(start, end, value) for every amount, word forms included, no overlaps."""
    text = _normalize_spaced_numbers(text or "")
    found: List[tuple] = []

    def add(m, v):
        found.append((m.start(), m.end(), float(v)))

    # saade teen hazaar = 3.5k ; paune teen lakh = 2.75L ; saade 3 hazaar
    for m in re.finditer(r"\b(saade|paune)\s+(\d+(?:\.\d+)?|" + "|".join(_ALL_NUM) +
                         r")\s+" + _UNIT_RE, text, re.I):
        base = float(m.group(2)) if m.group(2)[0].isdigit() else _ALL_NUM[m.group(2).lower()]
        add(m, (base + 0.5 if m.group(1).lower() == "saade" else base - 0.25)
            * _MULT[m.group(3).lower()])
    # sawa do lakh = 2.25L, sawa teen hazaar = 3.25k
    for m in re.finditer(r"\bsawa\s+(\d+(?:\.\d+)?|" + "|".join(_ALL_NUM) +
                         r")\s+" + _UNIT_RE, text, re.I):
        base = float(m.group(1)) if m.group(1)[0].isdigit() else _ALL_NUM[m.group(1).lower()]
        add(m, (base + 0.25) * _MULT[m.group(2).lower()])
    # sawa lakh = 1.25L, dedh hazaar = 1.5k, dhai lakh, aadha lakh
    for m in re.finditer(r"\b(sawa|dedh|dhai|aadha)\s+" + _UNIT_RE, text, re.I):
        add(m, _ALL_NUM[m.group(1).lower()] * _MULT[m.group(2).lower()])
    # english/hindi word numbers: fifty thousand, two lakh, fifty-five thousand,
    # one lakh fifty thousand (summed when adjacent units descend)
    for m in re.finditer(r"\b(" + "|".join(_ALL_NUM) + r")(?:[-\s](" + "|".join(_ENG_NUM) +
                         r"))?\s+" + _UNIT_RE, text, re.I):
        v = _ALL_NUM[m.group(1).lower()]
        if m.group(2):
            v += _ENG_NUM[m.group(2).lower()]
        add(m, v * _MULT[m.group(3).lower()])
    for m in re.finditer(r"\b(" + "|".join(_ENG_NUM) + r")\s+hundred\b", text, re.I):
        add(m, _ENG_NUM[m.group(1).lower()] * 100)
    for m in _AMOUNT_RE.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        if unit:
            v *= _MULT[unit]
        if not unit and (v < 10 or 2015 <= v <= 2035):
            continue
        if text[m.end():m.end() + 2].strip().startswith("%"):
            continue
        if re.match(r"\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", text[m.end():], re.I):
            continue
        # round 9 amount-role sanity: a day-of-month ("15 tarikh") or a
        # quantity ("50 piece") is never a rupee amount.
        if re.match(r"\s*(?:tarikh|tareekh|taarikh|date)\b", text[m.end():], re.I):
            continue
        if re.match(r"\s*(?:piece|pieces|pcs|units?|qty|quantity|nag|nos?\.?)\b",
                    text[m.end():], re.I):
            continue
        # day-of-month before a month name / year is a date, not money
        if re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*$",
                     text[:m.start()], re.I):
            continue
        add(m, v)
    found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    out, last_end = [], -1
    for s, e, v in found:
        if s >= last_end:
            out.append((s, e, v))
            last_end = e
    return out


def _all_amounts(text: str) -> List[float]:
    return [v for _, _, v in _amount_spans(text)]


def _parse_amount(text: str) -> Optional[float]:
    vals = _all_amounts(text)
    return max(vals) if vals else None


def _parse_amount_legacy(text: str) -> Optional[float]:
    text = _normalize_spaced_numbers(text or "")
    best = None
    for m in _AMOUNT_RE.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            v = float(raw)
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        if unit:
            v *= _MULT[unit]
        # skip bare years / percentages / small counts without a unit
        if not unit and (v < 10 or 2015 <= v <= 2035):
            continue
        if best is None or v > best:
            best = v
    return best


def _parse_date(text: str, today: date) -> tuple[date, str]:
    t = text.lower()
    # "pichhle mahine ki 15 tarikh" / "agle mahine ki 5 tarikh" / "15 tarikh ko"
    m = re.search(r"(pichhle|pichle|last|agle|next|is|this)?\s*mahine\s+ki\s+"
                  r"(\d{1,2})\s*(?:tarikh|tareekh|taarikh)", t)
    if not m:
        m = re.search(r"\b(\d{1,2})\s*(?:tarikh|tareekh|taarikh)\b", t)
        if m:
            day = int(m.group(1))
            try:
                return date(today.year, today.month, day), \
                    f"“{day} tarikh” read as this month — check the month"
            except ValueError:
                pass
    if m and m.lastindex and m.lastindex >= 2:
        which, day = (m.group(1) or "is"), int(m.group(2))
        y, mo = today.year, today.month
        if which in ("pichhle", "pichle", "last"):
            y, mo = (y - 1, 12) if mo == 1 else (y, mo - 1)
        elif which in ("agle", "next"):
            y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
        try:
            return date(y, mo, day), f"“{which} mahine ki {day} tarikh” in your note"
        except ValueError:
            pass
    if "yesterday" in t:
        return today - timedelta(days=1), "“yesterday”"
    if "tomorrow" in t:
        return today + timedelta(days=1), "“tomorrow”"
    if re.search(r"\baaj\b", t):
        return today, "“aaj” (today)"
    if re.search(r"\bparso\b", t):
        return today + timedelta(days=2), "“parso” — check: can mean day-after-tomorrow or day-before-yesterday"
    if re.search(r"\bkal\b", t):
        return today - timedelta(days=1), "“kal” read as yesterday — check, it can also mean tomorrow"
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), "date in your note"
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})[-/](\d{1,2})(?:[-/](\d{2,4}))?\b", t)
    if m:
        y = int(m.group(3)) if m.group(3) else today.year
        if y < 100:
            y += 2000
        try:
            return date(y, int(m.group(2)), int(m.group(1))), "date in your note"
        except ValueError:
            pass
    months = {n: i + 1 for i, n in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+(20\d{2}))?", t)
    if m:
        try:
            return date(int(m.group(3)) if m.group(3) else today.year,
                        months[m.group(2)], int(m.group(1))), "date in your note"
        except ValueError:
            pass
    # "January 2027" is a month+year period, never 20 January
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(20\d{2})\b", t)
    if m:
        return date(int(m.group(2)), months[m.group(1)], 1), \
            f"period {m.group(1).title()} {m.group(2)} in your note — check the voucher date"
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?", t)
    if m:
        try:
            return date(int(m.group(3)) if m.group(3) else today.year,
                        months[m.group(1)], int(m.group(2))), "date in your note"
        except ValueError:
            pass
    return today, "today (no date mentioned)"


_BANK_WORDS = {"hdfc", "icici", "sbi", "axis", "kotak", "pnb", "cash", "bank", "upi"}


def _clean_party(p: str) -> str:
    p = re.sub(r"\s+", " ", p or "").strip(" .-")
    # strip trailing money-account / Hinglish particles: "EuroMart India in HDFC"
    p = re.sub(r"\s+(?:in|at|via|through|from|to|ko|se|mein|me)\s+"
               r"(?:hdfc|icici|sbi|axis|kotak|pnb|cash|bank|upi)\b.*$", "", p, flags=re.I)
    p = re.sub(r"\s+(?:ko|se|mein|me|ke liye|for|on credit|incl\.? gst.*|with gst.*)$", "", p, flags=re.I)
    p = re.sub(r"^(?:via|through|using|by)\s+.*$", "", p, flags=re.I)
    p = re.sub(r"\s+(?:via|through|using)\s+.*$", "", p, flags=re.I)
    p = p.strip(" .-")
    if not p or p.lower() in _BANK_WORDS | {"rent", "kiraya", "salary", "goods", "udhaar", "udhar", "neft", "rtgs",
                                           "imps", "diya", "diye", "kiya", "mila", "mile",
                                           "gst", "tds", "sales", "purchase", "refund",
                                           "tha", "thi", "the", "hai", "hain", "ko", "se",
                                           "tarikh", "mahine", "piece", "kist",
                                           "raw material", "packaging", "chai-pani",
                                           "customer", "client", "party", "vendor",
                                           "supplier", "stationery", "laptop", "shares", "in advance", "advance"}:
        return ""
    return p.title() if p.islower() else p


def _party(text: str, verbs: str) -> str:
    # Hinglish: "Sharma ko 15 hazaar diye", "EuroMart se 2.5 lakh mile"
    m = re.search(r"^([A-Z][A-Za-z&.'\- ]{1,40}?)\s+(?:ko|se)\b", text.strip())
    if not m:
        m = re.search(r"\b(?:neft|rtgs|imps|upi|bank|cash)\s+se\s+"
                      r"([A-Z][A-Za-z&.'\- ]{1,40}?)\s+ko\b", text, re.I)
    if m:
        p = _clean_party(m.group(1))
        if p:
            return p
    m = re.search(r"\b([A-Z][A-Za-z&.'\- ]{1,40}?)\s+ko\b", text)
    if m:
        p = _clean_party(m.group(1).split(" se ")[-1])
        if p:
            return p
    m = re.search(r"\b(?:to|from)\s+([A-Z][A-Za-z&.'\- ]{1,40}?)(?:\s+(?:for|via|using|on|in|at|yesterday|today|tomorrow|with|rs|₹|\d)|$)", text)
    if m:
        p = _clean_party(m.group(1))
        if p:
            return p
    m = re.search(rf"\b(?:{verbs})\s+(?:to|from)?\s*([A-Za-z][A-Za-z&.'\- ]{{1,40}}?)(?:\s+(?:for|via|using|from|to|on|in|at|yesterday|today|tomorrow|rs|₹|\d)|$)",
                  text, re.I)
    if not m:
        return ""
    return _clean_party(m.group(1))


def _parse_nl_entry_rules(text: str, client: str = "", today: Optional[date] = None,
                   learned: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """One line -> balanced, review-ready voucher draft. Never posts.

    Safety rules (critic round 4): direction is read from the subject, compound
    legs are split or explicitly blocked, multi-entry lines are refused rather
    than partially drafted, and absurd/gibberish input gets no draft at all.
    """
    today = today or date.today()
    raw = (text or "").strip()
    t = raw.lower()
    reasons: List[str] = []
    flags: List[str] = []
    amounts = _all_amounts(raw)
    amount = amounts[0] if amounts else None
    # qty × rate: "50 piece 1000 rupaye per piece" = ₹50,000, never ₹50.
    qty_rate_note = ""
    _qr = re.search(r"(\d+(?:\.\d+)?)\s*(?:piece|pieces|pcs|units?|nag|nos?\.?)\b[^0-9₹]{0,24}"
                    r"(?:₹|rs\.?)?\s*([\d][\d,]*(?:\.\d+)?)\s*"
                    r"(?:rupaye|rupees|rs\.?)?\s*(?:per|prati|each|/)\s*"
                    r"(?:piece|pieces|pcs|units?|nag)?\b", t)
    if _qr:
        _qty, _rate = float(_qr.group(1)), float(_qr.group(2).replace(",", ""))
        if _qty > 0 and _rate > 0:
            amounts = [round(_qty * _rate, 2)]
            amount = amounts[0]
            qty_rate_note = (f"Quantity × rate recomputed locally: {_qty:g} × "
                             f"{inr(_rate)} = {inr(amount)} (quantity is not the amount).")

    def refuse(error: str, conf: int = 0, **kw: Any) -> Dict[str, Any]:
        out = {"ok": False, "error": error, "confidence": conf,
               "reasons": kw.pop("reasons", [error]),
               "flags": kw.pop("flags", ["Nothing was drafted."])}
        out.update(kw)
        return out

    # ---- sanity rails: no draft for nonsense -------------------------------
    if re.search(r"(?<![\w])-\s*(?:₹|rs\.?)?\s*\d|minus\s+\d", t):
        return refuse("That amount is negative — I will not draft it. "
                      "If money came back, say “received …”; if it went out, say “paid …”.",
                      reasons=["Negative amount in the note."])
    if amount is None:
        return refuse("I could not find an amount. Try “Paid rent 45000 from HDFC yesterday”.",
                      reasons=["no amount found in the note"])
    if amount <= 0 or max(amounts) > 1_000_000_000:
        return refuse(f"{inr(max(amounts))} is outside any sane single-entry range — "
                      "check for extra zeros and send it again. Nothing was drafted.",
                      reasons=["Amount failed the sanity range check."])
    _KNOWN = (r"paid|pay|received|receipt|sold|sale|sales|purchased|purchase|bought|"
              r"journal|depreciation|withdrew|deposited|transfer|rent|kiraya|salary|"
              r"diye|diya|bheja|bheje|mile|mila|mili|kharida|kharidi|becha|bechi|"
              r"credit note|debit note|drawings|capital|advance|emi|loan|tds|gst|"
              r"challan|shares|investment|laptop|stationery|invoice|cash|bank|upi|"
              r"hdfc|icici|sbi|axis|kotak|pnb|swiggy|zomato|electricity|fuel|petrol|"
              r"internet|travel|software|insurance|consult|repair|courier|food|chai|"
              r"goods|maal|udhaar|vasool|aaye|aaya|collected|provision|accrued|"
              r"customer|client|vendor|supplier|owner|personal|pf\b|provident|"
              r"legal|advocate|rcm|refund|chargeback|deposit|partner|director|"
              r"service|return|discount|machine|breakup|esi|export|usd|eur|"
              r"freight|interest|book value|security|bijli|bill|aaya|unpaid")
    learned_hit = any(str(r.get("pattern") or "").lower() in t for r in (learned or [])
                      if str(r.get("pattern") or "").strip())
    if not learned_hit and not re.search(rf"\b(?:{_KNOWN})\b", t) \
            and not re.search(r"^[A-Z][A-Za-z&.'\- ]+\s+(?:ko|se|ne)\b", raw):
        return refuse("I could not understand that as an accounting entry, so I drafted "
                      "nothing. Try “Paid rent 45000 from HDFC” or “Received 20000 from Sharma”.",
                      reasons=["No entry verb, ledger keyword or party pattern recognised."])

    # ---- multi-entry: never silently drop a clause -------------------------
    compound_ctx = re.search(
        r"\btds\b|\bemi\b|principal|\bpf\b|provident|against (?:the )?invoice|"
        r"gst|deducted|kata\b|breakup|\besi\b|discount|book value|depreciation|"
        r"\brcm\b|194[a-z]?\b|percent|%", t)
    if len(amounts) >= 2 and re.search(
            r"\b(?:teen|do|char|paanch|two|three|four|five|multiple)\s+entries\b|entries\s*:",
            t):
        return refuse(
            "That is more than one entry in a line — I will not drop any of them. "
            "Send them one at a time, e.g. “rent 45000 cash”, then “bijli 8000 cash”.",
            conf=40, needs_split=True,
            reasons=[f"Found {len(amounts)} amounts ({', '.join(inr(a) for a in amounts)}) "
                     "in a multi-entry list; one voucher per line keeps the audit trail clean."],
            flags=["Multi-entry line refused — split it, nothing was drafted."])
    if not compound_ctx and len(amounts) >= 3 and raw.count(",") >= 2:
        return refuse(
            "That looks like several entries in one line — I will not drop any of them. "
            "Send them one at a time.",
            conf=40, needs_split=True,
            reasons=[f"Found {len(amounts)} amounts across comma-separated clauses."],
            flags=["Multi-entry line refused — split it, nothing was drafted."])
    # foreign currency: never book USD as rupees
    cur_m = re.search(r"\b(usd|eur|gbp|aed|dollars?)\b", t)
    if cur_m:
        fx_m = re.search(r"@\s*(\d+(?:\.\d+)?)", t)
        if not fx_m:
            return refuse(
                f"That amount is in {cur_m.group(1).upper()} — I will not book it as rupees. "
                "Add the exchange rate (e.g. “12000 USD @ 83.50”) or the INR amount.",
                conf=45, needs_clarification=True,
                reasons=["Foreign currency stated without an FX rate."],
                flags=["Foreign currency without FX rate — blocked, nothing booked as ₹."])
        fx = float(fx_m.group(1))
        amounts = [round(amounts[0] * fx, 2)]
        amount = amounts[0]
    segments = [s.strip() for s in re.split(r"[,;]|\b(?:and|aur)\b", raw, flags=re.I)
                if s.strip()]
    entry_segments = [s for s in segments
                      if _all_amounts(s) and re.search(
                          r"\b(?:paid|pay|received|sold|bought|purchased|diye|diya|bheja|"
                          r"bheje|mile|mila|kharida|becha|rent|salary|electricity|kiraya)\b"
                          r"|\b(?:ko|se|ne)\b", s, re.I)]
    repeated_ko = len(re.findall(r"\bko\b[^,;]*\b(?:diye|diya|bheja|bheje)\b", t)) >= 2
    if not compound_ctx and len(amounts) >= 2 and (len(entry_segments) >= 2 or repeated_ko):
        shown = entry_segments or segments
        return refuse(
            "That looks like more than one entry in a line — I will not drop any of them. "
            "Send them one at a time: " + " · ".join(f"“{s}”" for s in shown[:3]) + ".",
            conf=40, needs_split=True,
            reasons=[f"Found {len(amounts)} amounts ({', '.join(inr(a) for a in amounts)}) "
                     "across separate clauses; one voucher per line keeps the audit trail clean."],
            flags=["Multi-entry line refused — split it, nothing was drafted."])
    if re.fullmatch(r"(transfer|transferred|bheja|bhej diye?)\s+(?:₹|rs\.?)?\s*[\d,.]+\s*(?:k|lakh|crore|hazaar)?\.?", t):
        return refuse(
            f"Transfer of {inr(amount)} — to whom, and from which account? "
            "If it moved between your own bank/cash it is a Contra; if it paid someone it is a Payment. "
            "Try “Transferred 10000 from HDFC to cash” or “Paid 10000 to Sharma from HDFC”.",
            conf=45, needs_clarification=True,
            reasons=["“Transfer” alone does not say contra vs payment."],
            flags=["Ambiguous — clarifying question asked instead of guessing."])

    when, when_reason = _parse_date(raw, today)
    reasons.append(f"Amount {inr(amount)} and date {when.isoformat()} ({when_reason}) read from your note.")
    if qty_rate_note:
        reasons.append(qty_rate_note)
    if "period" in when_reason:
        flags.append(f"Date read as {when_reason}.")

    bank_hits = [(m.start(), label) for key, label in _BANKS
                 for m in re.finditer(rf"\b{key}\b", t)]
    bank_hits.sort()
    bank = bank_hits[0][1] if bank_hits else "Bank / Cash"
    if bank_hits:
        reasons.append(f"Money account: {bank} (named in your note).")
    else:
        flags.append("Money account not named — check Bank/Cash before posting.")

    ledger, conf = "", 0
    learned_pattern = ""
    for rule in (learned or []):
        pat = str(rule.get("pattern") or "").lower()
        if pat and pat in t:
            ledger = str(rule.get("ledger") or "")
            learned_pattern = str(rule.get("pattern"))
            conf = 97
            reasons.append(f"Learned from your earlier approval: “{rule.get('pattern')}” → {ledger}.")
            break
    if not ledger:
        for pat, label, c, why in _LEDGER_HINTS:
            if re.search(pat, t):
                ledger, conf = label, c
                reasons.append(f"Ledger suggestion {label} ({c}%) — {why}.")
                break

    # ---- GST: incl vs plus/excl are opposite directions --------------------
    gst_rate: Optional[float] = None
    gst_exclusive = bool(re.search(
        r"plus\s+(?:\d{1,2}\s*%\s*)?gst|excl\.?\s*(?:of\s*)?gst|excluding gst|"
        r"gst\s+(?:extra|alag|upar)|\+ ?gst", t))
    m = re.search(r"gst\s*@?\s*(\d{1,2})\s*%|(\d{1,2})\s*%\s*gst", t)
    if m:
        gst_rate = float(m.group(1) or m.group(2))
    if re.search(r"incl\.?\s*(?:of\s*)?gst|including gst|gst included|gst samet|"
                 r"gst ke saath|gst sahit", t):
        gst_exclusive = False
        if gst_rate is None:
            gst_rate = 18.0
            flags.append("GST-inclusive amount with no rate stated — assumed 18% for the split; "
                         "confirm the rate and GSTIN before claiming ITC.")
            reasons.append("Amount read as GST-inclusive (incl/samet); split at an assumed 18%.")
    elif gst_exclusive and gst_rate is None:
        gst_rate = 18.0
        flags.append("GST stated as extra/plus with no rate — assumed 18%; confirm before posting.")
    elif gst_rate is None and "gst" in t:
        flags.append("GST mentioned without a rate — confirm rate and GSTIN before claiming ITC.")

    def gst_split(total_or_base: float) -> tuple:
        """(base, tax, gross) honouring incl vs plus/excl."""
        r = (gst_rate or 0) / 100
        if gst_exclusive:
            return total_or_base, total_or_base * r, total_or_base * (1 + r)
        base = total_or_base / (1 + r)
        return base, total_or_base - base, total_or_base

    def entry(name: str, amt: float) -> Dict[str, Any]:
        return {"ledger": name, "raw_ledger_name": name, "amount": round(amt, 2)}

    def leg_amount(keyword: str) -> Optional[float]:
        """Amount stated next to a compound-leg keyword, if any."""
        m2 = re.search(keyword + r"[^0-9₹]{0,24}(?:₹|rs\.?)?\s*([\d][\d,]*(?:\.\d+)?)"
                       r"\s*(lakh|lakhs|hazaar|hazar|thousand|crore|k)?\b", t)
        if not m2:
            m2 = re.search(r"(?:₹|rs\.?)?\s*([\d][\d,]*(?:\.\d+)?)\s*"
                           r"(lakh|lakhs|hazaar|hazar|thousand|crore|k)?\s*(?:ka|ki)?\s*"
                           + keyword, t)
        if not m2:
            return None
        if t[m2.end():m2.end() + 2].strip().startswith("%"):
            return None  # "TDS 10%" is a rate, never ₹10
        return float(m2.group(1).replace(",", "")) * _MULT.get((m2.group(2) or "").lower(), 1)

    vtype, party = "Payment", ""
    entries: List[Dict[str, Any]] = []
    blocked_reason = ""

    if re.search(r"\brcm\b|reverse charge", t):
        if not gst_rate:
            return refuse(
                "RCM (reverse charge) mentioned without a GST rate — add it, e.g. "
                "“freight 8500 GST 5% RCM”. Nothing was drafted as normal ITC.",
                conf=45, needs_clarification=True,
                reasons=["RCM needs the rate to book payable + ITC legs."],
                flags=["RCM rate missing — blocked, not treated as normal ITC."])
        base = amount / (1 + gst_rate / 100) if re.search(r"incl|including|samet", t) else amount
        tax = round(base * gst_rate / 100, 2)
        expense = ledger or "Expenses (check ledger)"
        party = _party(raw, "paid|pay")
        vtype, ledger, conf = "Purchase", expense, 80
        entries = [entry(expense, -base), entry("CGST Input (RCM)", -tax / 2),
                   entry("SGST Input (RCM)", -tax / 2),
                   entry(party or (bank if bank != "Bank / Cash" else "Sundry Creditors"), base),
                   entry("GST Payable (RCM)", tax)]
        reasons.append(f"Reverse charge: {expense} {inr(base)}, RCM GST {gst_rate:g}% "
                       f"{inr(tax)} payable by you, ITC claimed — recomputed locally.")
        flags.append("RCM: raise self-invoice, pay GST in cash via challan, then claim ITC in GSTR-3B.")
    elif re.search(r"bill\s+(?:aaya|aayi|aya|received)|abhi\s+pay\s+nahi|pay\s+nahi\s+kiya|"
                   r"unpaid|payment\s+baki|dena\s+baki", t) and not re.search(
                       r"\b(?:paid|pay kiya|diye|diya)\b(?!\s+nahi)", t):
        # Unpaid bill: expense accrued, payable created — never a Receipt.
        expense = ledger or "Expenses (check ledger)"
        vtype, party, conf = "Purchase", _party(raw, "bill"), 80
        entries = [entry(expense, -amount), entry(party or "Sundry Creditors", amount)]
        ledger = expense
        reasons.append(f"Bill received but not paid yet: {expense} {inr(amount)} accrued "
                       "against Sundry Creditors (payable) — no money moved, so no Receipt/Payment.")
        flags.append("Unpaid bill — pay it later with a Payment voucher against this payable; "
                     "add the vendor name and due date.")
    elif re.search(r"interest\b[^.]*\b(?:received|mila|aaya)\b|bank interest|fd\s+par\s+interest|interest\s+income", t):
        gross = max(amounts)
        tds_amt = leg_amount(r"tds(?:\s+(?:kata|deducted))?")
        pct_i = re.search(r"(\d{1,2}(?:\.\d+)?)\s*%\s*tds|tds[^0-9]{0,16}(\d{1,2}(?:\.\d+)?)\s*%", t)
        if tds_amt is None and pct_i:
            tds_amt = gross * float(pct_i.group(1) or pct_i.group(2)) / 100
        vtype, party, ledger, conf = "Receipt", "", "Interest Income", 82
        if tds_amt and 0 < tds_amt < gross:
            entries = [entry(bank, -(gross - tds_amt)), entry("TDS Receivable", -tds_amt),
                       entry("Interest Income", gross)]
            reasons.append(f"Interest income {inr(gross)} gross, TDS receivable {inr(tds_amt)}, "
                           f"net received {inr(gross - tds_amt)} — Receipt, not a payment.")
        else:
            entries = [entry(bank, -gross), entry("Interest Income", gross)]
            reasons.append(f"Interest received {inr(gross)} — Receipt to Interest Income.")
    elif "invoice" in t and "discount" in t and len(amounts) >= 2:
        # Roles by label, never by size: invoice / discount / money moved.
        inv = leg_amount(r"invoice(?:\s+of)?") or max(amounts)
        disc = leg_amount(r"discount")
        rest = [a for a in amounts if abs(a - inv) > 0.01
                and (disc is None or abs(a - disc) > 0.01)]
        moved = rest[0] if rest else round(inv - (disc or 0), 2)
        if disc is None:
            disc = round(inv - moved, 2)
        # "Gupta ko ... diye, discount mila" = we paid a supplier and got
        # discount (Payment + Discount Received). "se ... mile, discount
        # diya" = customer paid us (Receipt + Discount Allowed).
        paid_out = bool(re.search(r"\bko\b[^.]*\b(?:diye|diya|paid|bheja|bheje)\b|"
                                  r"discount\s+(?:mila|mili|received|got)", t)) \
            and not re.search(r"\bse\b[^.]*\b(?:mile|mila|received)\b", t)
        party = _party(raw, "received|paid|diye")
        if paid_out:
            vtype, ledger, conf = "Payment", party or "Sundry Creditors", 80
            entries = [entry(party or "Sundry Creditors", -inv),
                       entry("Discount Received", disc), entry(bank, moved)]
            reasons.append(f"Paid {party or 'the supplier'} {inr(moved)} against the "
                           f"{inr(inv)} invoice; {inr(disc)} discount received — "
                           "Payment direction, discount leg booked, not dropped.")
        else:
            vtype, ledger, conf = "Receipt", party or "Sundry Debtors", 80
            entries = [entry(bank, -moved), entry("Discount Allowed", -disc),
                       entry(party or "Sundry Debtors", inv)]
            reasons.append(f"Receipt {inr(moved)} + discount {inr(disc)} settles the "
                           f"{inr(inv)} invoice — discount leg booked, not dropped.")
        if abs(moved + disc - inv) > 1:
            flags.append(f"Paid/received {inr(moved)} + discount {inr(disc)} does not "
                         f"settle the {inr(inv)} invoice — check the three figures.")
    elif "book value" in t and re.search(r"bechi|becha|sold|sale", t):
        bv = leg_amount(r"book value") or max(amounts)
        sale = min(amounts) if len(amounts) >= 2 else amount
        vtype, party, ledger, conf = "Receipt", _party(raw, "sold|bechi"), "Fixed Assets", 80
        entries = [entry(bank if bank != "Bank / Cash" else (party or "Sundry Debtors"), -sale)]
        if bv > sale:
            entries.append(entry("Loss on Sale of Asset", -(bv - sale)))
        elif sale > bv:
            entries.append(entry("Profit on Sale of Asset", sale - bv))
        entries.append(entry("Fixed Assets", bv))
        reasons.append(f"Asset sold {inr(sale)}, book value {inr(bv)} — "
                       f"{'loss' if bv > sale else 'profit'} {inr(abs(bv - sale))} booked.")
    elif re.search(r"advance\s+salary|salary\s+advance", t):
        vtype, party, ledger, conf = "Payment", _party(raw, "paid|diya"), "Staff Advance", 84
        entries = [entry("Staff Advance", -amount), entry(bank, amount)]
        reasons.append("Advance salary is a staff-advance asset, recovered from future salary — not Salaries expense yet.")
    elif re.search(r"security\s+deposit|deposit\s+(?:diya|paid)", t):
        vtype, party, ledger, conf = "Payment", _party(raw, "paid|diya"), "Security Deposit", 84
        entries = [entry("Security Deposit", -amount), entry(bank, amount)]
        reasons.append("Security deposit is a refundable asset, not an expense.")
    elif re.search(r"director\s+ko\s+loan|loan\s+(?:diya|given|lent)", t):
        vtype, party, ledger, conf = "Payment", "Director Loan A/c", "Loans & Advances", 82
        entries = [entry("Loans & Advances (Director)", -amount), entry(bank, amount)]
        reasons.append("Loan given is an asset (Loans & Advances), not interest/EMI expense.")
    elif re.search(r"customer\s+refund|refund\s+(?:diya|given|paid)|chargeback", t):
        vtype, party, ledger, conf = "Credit Note", _party(raw, "refund"), "Sales Returns", 78
        entries = [entry("Sales Returns", -amount),
                   entry(bank if bank != "Bank / Cash" else "Cash", amount)]
        reasons.append("Customer refund reverses the sale — Credit Note direction, money out.")
        flags.append("Reverse output GST if the original sale had GST — add the rate to split it.")
    elif re.search(r"depreciation", t) and "%" in t:
        pct_d = re.search(r"(\d{1,2}(?:\.\d+)?)\s*%", t)
        base_amt = max(amounts)
        dep = round(base_amt * float(pct_d.group(1)) / 100, 2) if pct_d else amount
        vtype, party, ledger, conf = "Journal", "", "Depreciation", 84
        entries = [entry("Depreciation", -dep), entry("Accumulated Depreciation", dep)]
        reasons.append(f"Depreciation recomputed locally: {pct_d.group(1)}% of "
                       f"{inr(base_amt)} = {inr(dep)} (not the full base value).")
        flags.append("Journal has no money movement — confirm asset block and rate as per books/IT Act.")
    elif re.search(r"credit note|sales\s+return", t):
        vtype, party = "Credit Note", _party(raw, "issued|raised")
        conf = conf or (84 if party else 68)
        if gst_rate:
            base, tax, gross = gst_split(amount)
            entries = [entry("Sales Returns", -base), entry("CGST Output", -tax / 2),
                       entry("SGST Output", -tax / 2), entry(party or "Sundry Debtors", gross)]
            reasons.append(f"Credit note reverses sale + GST {gst_rate:g}%: taxable {inr(base)}, GST {inr(tax)}.")
        else:
            entries = [entry("Sales Returns", -amount), entry(party or "Sundry Debtors", amount)]
            flags.append("Credit note GST rate not stated — add the GST reversal lines if the original sale had GST.")
        ledger = "Sales Returns"
    elif re.search(r"debit note|purchase\s+return", t):
        vtype, party = "Debit Note", _party(raw, "issued|raised|received")
        conf = conf or (84 if party else 68)
        if gst_rate:
            base, tax, gross = gst_split(amount)
            entries = [entry(party or "Sundry Creditors", -gross), entry("Purchase Returns", base),
                       entry("CGST Input", tax / 2), entry("SGST Input", tax / 2)]
            reasons.append(f"Debit note reverses purchase + ITC {gst_rate:g}%: taxable {inr(base)}, ITC {inr(tax)}.")
        else:
            entries = [entry(party or "Sundry Creditors", -amount), entry("Purchase Returns", amount)]
            flags.append("Debit note GST rate not stated — reverse ITC if it was claimed.")
        ledger = "Purchase Returns"
    elif re.search(r"owner.*(withdrew|withdraw|took)|withdrew.*personal|drawings|personal use|ghar ke liye|personal kharch", t):
        vtype, party = "Payment", "Drawings A/c"
        ledger, conf = "Drawings A/c", 88
        entries = [entry("Drawings A/c", -amount), entry(bank if bank != "Bank / Cash" else "Cash", amount)]
        reasons.append("Owner withdrawal for personal use books to Drawings A/c, not expenses or contra.")
    elif re.search(r"capital introduced|owner.*(invested|brought in|deposited capital)|capital laya|partner.*capital|capital\s+(?:dala|dal diya|lagaya)", t):
        vtype, party = "Receipt", "Capital A/c"
        ledger, conf = "Capital A/c", 86
        entries = [entry(bank if bank != "Bank / Cash" else "Cash", -amount), entry("Capital A/c", amount)]
        reasons.append("Owner money brought in books to Capital A/c.")
    elif len({label for _, label in bank_hits}) >= 2 and re.search(
            r"transfer|moved|bheja|bhej|from .+ to ", t):
        # bank-to-bank / bank-to-cash is Contra, never an expense
        src, dst = bank_hits[0][1], bank_hits[-1][1]
        m_from = re.search(r"from\s+(hdfc|icici|sbi|axis|kotak|pnb|cash)", t)
        m_to = re.search(r"\bto\s+(hdfc|icici|sbi|axis|kotak|pnb|cash)\b", t)
        labels = dict(_BANKS)
        if m_from:
            src = labels[m_from.group(1)]
        if m_to:
            dst = labels[m_to.group(1)]
        vtype, party = "Contra", dst
        ledger, conf = dst, 90
        conf = 90
        bank = src
        entries = [entry(dst, -amount), entry(src, amount)]
        reasons.append(f"Money moved {src} → {dst}: Contra, no expense or income.")
    elif re.search(r"\b(customer|client)\b[^.]*\bpaid\b|\bpaid\b[^.]*against (?:the )?invoice|"
                   r"against (?:the )?invoice", t) or (
            re.search(r"^[A-Z][A-Za-z&.'\- ]+\s+paid\b", raw) and "invoice" in t):
        # subject paid us: Receipt for the paid amount, balance stays open
        paid_amt = amount
        inv_m = re.search(r"invoice(?:\s+of)?\s+(?:₹|rs\.?)?\s*([\d][\d,]*(?:\.\d+)?)"
                          r"\s*(lakh|lakhs|hazaar|thousand|crore|k)?", t)
        inv_amt = (float(inv_m.group(1).replace(",", ""))
                   * _MULT.get((inv_m.group(2) or "").lower(), 1)) if inv_m else None
        name_m = re.match(r"^([A-Z][A-Za-z&.'\- ]{1,40}?)\s+paid\b", raw)
        party = _clean_party(name_m.group(1)) if name_m else ""
        vtype = "Receipt"
        ledger = party or "Sundry Debtors"
        conf = conf or (90 if party else 88)
        entries = [entry(bank, -paid_amt), entry(ledger, paid_amt)]
        reasons.append(f"Customer paid us {inr(paid_amt)} — Receipt, not a payment out.")
        if inv_amt and inv_amt > paid_amt:
            flags.append(f"Partial payment: {inr(inv_amt - paid_amt)} of the {inr(inv_amt)} "
                         "invoice stays open.")
            reasons.append(f"Against invoice {inr(inv_amt)}; balance {inr(inv_amt - paid_amt)} remains receivable.")
    elif re.search(r"advance\s+(?:received|mila|aaya)|received\s+advance|advance\s+from", t):
        party = _party(raw, "received|advance")
        vtype = "Receipt"
        ledger = "Advance from Customers"
        conf = conf or 82
        entries = [entry(bank, -amount), entry(party or ledger, amount)]
        reasons.append("Advance received is a liability until the sale happens, not income.")
        flags.append("Check GST on advance — tax may be due on receipt for services; confirm before filing.")
    elif re.search(r"advance\s+(?:paid|diya|diye)|paid\s+advance|advance\s+to|advance\s+ke\s+liye", t):
        party = _party(raw, "paid|advance")
        vtype = "Payment"
        ledger = "Advance to Suppliers"
        conf = conf or 82
        entries = [entry(party or ledger, -amount), entry(bank, amount)]
        reasons.append("Advance paid is an asset until goods/services arrive, not an expense yet.")
    elif re.search(r"\bcash sales?\b|\bsales?\s+in cash\b", t):
        vtype, party = "Sales", "Cash"
        ledger, conf = "Sales", 86
        bank = "Cash"
        if gst_rate:
            base, tax, gross = gst_split(amount)
            entries = [entry("Cash", -gross), entry("Sales", base),
                       entry("CGST Output", tax / 2), entry("SGST Output", tax / 2)]
            reasons.append(f"Cash sale {inr(gross)}: taxable {inr(base)}, GST {inr(tax)}.")
        else:
            entries = [entry("Cash", -amount), entry("Sales", amount)]
    elif re.search(r"\btds\b|194[a-z]\b", t) and re.search(r"deduct|kata|kaat|kat gaya|withheld|194[a-z]\b", t):
        gross = max(amounts)
        tds_amt = leg_amount(r"tds(?:\s+deducted)?")
        pct = re.search(r"(?:tds|194[a-z])[^0-9]{0,20}(\d{1,2}(?:\.\d+)?)\s*%|(\d{1,2}(?:\.\d+)?)\s*%\s*(?:tds|194)", t)
        if tds_amt is None and pct:
            tds_amt = gross * float(pct.group(1) or pct.group(2)) / 100
        if tds_amt is None or tds_amt >= gross:
            return refuse(
                "That is a compound entry (amount + TDS deducted) but the TDS leg is "
                "missing, so I will not draft it gross. Add it, e.g. “paid rent 100000, "
                "TDS deducted 10000 from HDFC”.",
                conf=45, needs_clarification=True,
                reasons=["TDS deducted mentioned without its amount or rate."],
                flags=["Missing TDS leg — blocked, nothing drafted gross."])
        expense = ledger if ledger and "EMI" not in ledger else "Expenses (check ledger)"
        party = _party(raw, "paid|pay")
        vtype, ledger = "Payment", expense
        conf = min(conf or 84, 84)
        entries = [entry(expense, -gross), entry("TDS Payable", tds_amt),
                   entry(bank, gross - tds_amt)]
        reasons.append(f"Compound split: {expense} {inr(gross)} gross, TDS payable "
                       f"{inr(tds_amt)}, net paid {inr(gross - tds_amt)}.")
        flags.append("Deposit the TDS by challan and file the TDS return — this draft only books the payable.")
    elif re.search(r"\bemi\b|loan\s+ki\s+kist|kist\s+mein|\bprincipal\b[^.]*\b(?:loan|kist)\b|"
                   r"\b(?:loan|kist)\b[^.]*\bprincipal\b", t):
        principal = leg_amount(r"principal")
        interest = leg_amount(r"interest")
        total = max(amounts)
        if principal is not None and interest is not None \
                and abs(principal + interest - total) > 1 \
                and principal + interest > total:
            total = round(principal + interest, 2)  # legs only, no EMI total stated
        vtype, party = "Payment", _party(raw, "paid|pay")
        if principal is not None and interest is None and len(amounts) == 1:
            # "loan ki kist mein principal 20000 kata": principal reduces the
            # loan — never interest expense. Interest leg unknown => blocked.
            ledger, conf = "Loan A/c", 72
            entries = [entry("Loan A/c", -principal), entry(bank, principal)]
            blocked_reason = "EMI interest leg not stated"
            reasons.append(f"Principal {inr(principal)} reduces the loan balance — "
                           "not booked as interest/EMI expense.")
            flags.append("Only the principal leg was stated — if the kist also had "
                         "interest, add it (e.g. “principal 20000, interest 3000”); "
                         "posting is blocked until you confirm.")
        elif interest is not None and principal is None and len(amounts) == 1:
            ledger, conf = "Interest on Loan", 72
            entries = [entry("Interest on Loan", -interest), entry(bank, interest)]
            blocked_reason = "EMI principal leg not stated"
            reasons.append(f"Interest {inr(interest)} booked as expense — principal "
                           "leg not stated, so the loan balance is untouched.")
            flags.append("Only the interest leg was stated — add the principal leg "
                         "if the kist reduced the loan; posting is blocked until "
                         "you confirm.")
        elif principal is not None and interest is not None:
            ledger, conf = "Loan A/c", 84
            entries = [entry("Loan A/c", -principal), entry("Interest on Loan", -interest),
                       entry(bank, principal + interest)]
            reasons.append(f"EMI split: principal {inr(principal)} reduces the loan, "
                           f"interest {inr(interest)} is expense.")
            if abs(principal + interest - total) > 1:
                flags.append(f"Principal + interest ({inr(principal + interest)}) does not match "
                             f"the EMI {inr(total)} — check the split.")
        elif principal is not None or interest is not None:
            known = principal if principal is not None else interest
            other = total - known
            ledger, conf = "Loan A/c", 78
            entries = [entry("Loan A/c", -(principal if principal is not None else other)),
                       entry("Interest on Loan", -(interest if interest is not None else other)),
                       entry(bank, total)]
            flags.append("One EMI leg was derived as the balance — confirm principal/interest split.")
            reasons.append(f"EMI {inr(total)} split with one leg derived: check before posting.")
        else:
            ledger, conf = "Interest / Loan EMI", 66
            entries = [entry(ledger, -total), entry(bank, total)]
            blocked_reason = "EMI principal/interest split missing"
            flags.append("Missing leg: EMI principal vs interest split not stated — posting is "
                         "blocked until you add it, e.g. “EMI 18500, principal 12000, interest 6500”.")
    elif re.search(r"\bpf\b|provident fund|\besi\b|salary breakup", t) and re.search(r"salary|salaries|wages|payroll|breakup", t):
        gross = max(amounts)
        legs = []
        for key, pat, led in (("PF", r"(?:pf|provident fund)(?:\s+deducted)?", "PF Payable"),
                              ("ESI", r"(?:esi|esic)(?:\s+deducted)?", "ESI Payable"),
                              ("TDS", r"tds(?:\s+deducted)?", "TDS Payable")):
            if re.search(r"\b" + key.lower() + r"\b", t):
                legs.append((key, leg_amount(pat), led))
        vtype, party = "Payment", ""
        ledger = "Salaries"
        missing = [k for k, v, _l in legs if v is None or v >= gross]
        if not legs or missing:
            conf = 66
            entries = [entry("Salaries", -gross), entry(bank, gross)]
            blocked_reason = f"{'/'.join(missing) or 'deduction'} leg amount missing"
            flags.append(f"Missing leg: {blocked_reason} — posting is blocked until you add "
                         "every deduction amount, e.g. “salary gross 60000 PF 1800 ESI 450 TDS 2000”.")
        else:
            total_ded = sum(v for _k, v, _l in legs)
            conf = 82
            entries = [entry("Salaries", -gross)] + [entry(led, v) for _k, v, led in legs] + \
                      [entry(bank, gross - total_ded)]
            reasons.append(f"Salary gross {inr(gross)}, "
                           + ", ".join(f"{k} {inr(v)}" for k, v, _l in legs)
                           + f", net paid {inr(gross - total_ded)} — every named deduction booked.")
            flags.append("Assumed the salary figure is gross; confirm PF/ESI/TDS deposits on time.")
    elif re.search(r"loan\s+(?:received|mila|aaya)|borrowed|loan liya", t):
        vtype, party = "Receipt", _party(raw, "received|borrowed")
        ledger, conf = "Loan Liability", 84
        entries = [entry(bank, -amount), entry(party or "Loan Liability", amount)]
        reasons.append("Loan received is a liability, not income or interest.")
    elif re.search(r"\b(?:shares?|mutual fund|stocks?|investment)\b", t) and re.search(
            r"bought|purchased|kharida|invested|buy", t):
        vtype, party = "Payment", _party(raw, "bought|purchased|invested")
        ledger, conf = "Investments", 84
        entries = [entry("Investments", -amount), entry(bank, amount)]
        reasons.append("Shares bought book to Investments (asset), paid from bank/cash.")
    elif re.search(r"gst\s+(?:challan|paid|payment|jama)|challan.*gst|paid\s+gst", t):
        vtype, party = "Payment", ""
        ledger, conf = "GST Payable", 84
        entries = [entry("GST Payable", -amount), entry(bank, amount)]
        reasons.append("GST challan clears the GST payable ledger — split CGST/SGST/IGST/interest "
                       "as per the challan before posting.")
        flags.append("Confirm the challan head-wise split (CGST/SGST/IGST, interest, late fee).")
    elif re.search(r"\b(sold|sale|sales invoice|billed|becha|bechi)\b|service\s+(?:di|diya|provided|rendered)|services\s+rendered", t):
        vtype, party = "Sales", _party(raw, "sold|billed|becha")
        ledger = "Sales"
        conf = conf or 84
        if gst_rate:
            base, tax, gross = gst_split(amount)
            entries = [entry(party or "Sundry Debtors", -gross), entry("Sales", base),
                       entry("CGST Output", tax / 2), entry("SGST Output", tax / 2)]
            reasons.append(f"GST {gst_rate:g}% {'added on top (plus)' if gst_exclusive else 'treated as included'}: "
                           f"taxable {inr(base)}, CGST+SGST {inr(tax)}, total {inr(gross)}.")
        else:
            entries = [entry(party or "Sundry Debtors", -amount), entry("Sales", amount)]
    elif re.search(r"\b(purchased|purchase|bought|kharida|kharidi|kharide)\b", t):
        vtype, party = "Purchase", _party(raw, "purchased|bought|kharida")
        asset = None
        if re.search(r"laptop|computer|furniture|machinery|machine|vehicle|car\b|equipment", t):
            asset = ("Computers & Equipment" if re.search(r"laptop|computer", t)
                     else "Fixed Assets")
        debit_ledger = asset or (ledger if ledger and ledger not in
                                 ("Interest / Loan EMI",) else "Purchases")
        ledger = debit_ledger
        conf = conf or 80
        if asset:
            reasons.append(f"{asset} is a capital asset, not Purchases — depreciation applies.")
        entries = []
        if gst_rate:
            base, tax, gross = gst_split(amount)
            entries += [entry(debit_ledger, -base), entry("CGST Input", -tax / 2),
                        entry("SGST Input", -tax / 2)]
            reasons.append(f"GST {gst_rate:g}% {'added on top (plus)' if gst_exclusive else 'treated as included'}: "
                           f"taxable {inr(base)}, ITC {inr(tax)} — verify in GSTR-2B.")
        else:
            gross = amount
            entries.append(entry(debit_ledger, -amount))
        credit = party or ("Cash" if bank == "Cash" else "Sundry Creditors")
        entries.append(entry(credit, gross))
    elif re.search(r"\b(received|receipt|collected|got paid|mile|mila|mili|aaye|aaya|vasool)\b", t) or (
            re.match(r"^[A-Z][A-Za-z&.'\- ]+\s+ne\b", raw) and re.search(r"bheje|bheja|diye|diya", t)):
        vtype, party = "Receipt", _party(raw, "received|collected")
        if not party:
            m_ne = re.match(r"^([A-Z][A-Za-z&.'\- ]{1,40}?)\s+ne\b", raw)
            party = _clean_party(m_ne.group(1)) if m_ne else ""
            if party:
                flags.append("Direction read as money received from the named party — confirm.")
        ledger = party or "Sundry Debtors"
        conf = conf or (82 if party else 65)
        entries = [entry(bank, -amount), entry(ledger, amount)]
    elif re.search(r"\b(journal|depreciation|provision|accrued|adjustment)\b", t):
        vtype = "Journal"
        ledger = ledger or "Journal Adjustment"
        conf = conf or 72
        contra = "Accumulated Depreciation" if "depreciation" in t else "Provision / Accrual"
        entries = [entry(ledger, -amount), entry(contra, amount)]
        flags.append("Journal has no money movement — confirm the contra ledger.")
    elif re.search(r"\b(withdrew|withdrawal|deposited|transfer(?:red)? to cash|cash deposit)\b", t):
        vtype = "Contra"
        ledger, conf = "Cash", 88
        entries = [entry("Cash", -amount), entry(bank, amount)] if "deposit" not in t \
            else [entry(bank, -amount), entry("Cash", amount)]
    else:
        vtype, party = "Payment", _party(raw, "paid|pay|diye|diya|bheja|bhej")
        if not party and learned_pattern:
            party = learned_pattern.title()
        ledger = ledger or party or "Expenses (check ledger)"
        conf = conf or (80 if party else 60)
        if gst_rate:
            base, tax, gross = gst_split(amount)
            entries = [entry(ledger, -base), entry("CGST Input", -tax / 2),
                       entry("SGST Input", -tax / 2), entry(bank, gross)]
            reasons.append(f"GST {gst_rate:g}% {'added on top (plus)' if gst_exclusive else 'treated as included'}: "
                           f"expense {inr(base)}, ITC {inr(tax)}, total {inr(gross)}.")
        else:
            entries = [entry(ledger, -amount), entry(bank, amount)]

    if vtype in ("Sales", "Purchase", "Credit Note", "Debit Note"):
        flags = [f for f in flags if not f.startswith("Money account not named")]
    if not party and vtype in ("Sales", "Purchase", "Receipt", "Credit Note", "Debit Note"):
        flags.append("Party not named — add the customer/vendor ledger before posting.")
    if party and party.lower() in _BANK_WORDS:
        party = ""
    basis = [f"voucher type read as {vtype}"]
    if party:
        basis.append(f"party named: {party}")
        conf += 4
    else:
        basis.append("no party named")
        if vtype in ("Sales", "Purchase", "Receipt", "Credit Note", "Debit Note"):
            conf -= 6
    if bank != "Bank / Cash":
        basis.append(f"money account named: {bank}")
        conf += 3
    elif vtype in ("Payment", "Receipt", "Contra"):
        basis.append("money account not named")
        conf -= 5
    if gst_rate:
        basis.append(f"GST split at {gst_rate:g}% ({'plus' if gst_exclusive else 'inclusive'})")
    if any("assumed 18%" in f for f in flags):
        basis.append("GST rate assumed, not stated")
        conf -= 8
    if learned_pattern:
        basis.append("learned rule from your approval")
    if ledger == "Expenses (check ledger)":
        basis.append("no ledger keyword matched")
        conf = min(conf, 58)
    # confidence caps: guessed/assumed parts never read as near-certain
    assumption_flags = [f for f in flags if re.search(
        r"assumed|not named|confirm|check|missing leg|derived|direction read", f, re.I)]
    if assumption_flags:
        conf = min(conf, 84)
        basis.append("capped: assumptions need your check")
    if blocked_reason:
        conf = min(conf, 68)
        basis.append(f"blocked: {blocked_reason}")
    # round 9: several amounts with no compound role (invoice/discount/TDS/
    # EMI/GST…) competing for "the amount" — never confident.
    if len(amounts) >= 2 and not compound_ctx and not qty_rate_note:
        conf = min(conf, 74)
        basis.append("capped: multiple amounts, roles unclear")
        flags.append("More than one amount in the note and their roles are not "
                     "labelled — confirm which figure is the voucher amount.")
    if re.search(r"\b(saade|paune|sawa|dedh|dhai)\b", t):
        conf = min(conf, 88)
        basis.append("Hindi fraction amount word — verify the figure")
    conf = max(35, min(97 if learned_pattern else 94, conf))
    posting_blocked = conf < 75 or bool(blocked_reason)
    if posting_blocked and not blocked_reason:
        flags.append(f"Confidence {conf}% is below the 75% review gate — posting is blocked until you review and confirm the ledger.")
    total = round(sum(e["amount"] for e in entries), 2)
    voucher = {
        "voucher_type": vtype,
        "date": when.strftime("%Y%m%d"),
        "party_ledger": party or ledger,
        "narration": raw[:180],
        "reference": "AI-NL",
        "entries": entries,
        "client": client or "",
        "source": "natural-language",
        "ai_confidence": conf,
        "ai_confidence_basis": basis,
        "ai_reasons": reasons,
        "ai_flags": flags,
        "posting_blocked": posting_blocked,
    }
    return {"ok": True, "voucher": voucher, "confidence": conf,
            "confidence_basis": basis, "reasons": reasons,
            "flags": flags, "balanced": abs(total) < 0.01,
            "needs_review": posting_blocked or bool(flags),
            "posting_blocked": posting_blocked,
            "mode": ai_mode_label()}



# ---------------------------------------------------------------- agents
def _action_id(kind: str, ref: str) -> str:
    return hashlib.sha256(f"{kind}|{ref}".encode()).hexdigest()[:14]


def build_agent_inbox(queue: Dict[str, Any], workspaces: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                      state: Optional[Dict[str, Any]] = None,
                      client_filter: str = "") -> Dict[str, Any]:
    """Ranked proposed actions from local state. Proposals only."""
    state = state or load_ai_state()
    decisions = state.get("decisions", {})
    actions: List[Dict[str, Any]] = []
    for item in (queue or {}).get("items", []):
        if client_filter and item.get("client") != client_filter:
            continue
        src = str(item.get("source") or "")
        agent = "chaser" if src in ("receivable", "msme_receivable", "payable", "ap_43bh") else "recon"
        if "gst" in src or "itc" in src:
            agent = "recon"
        aid = _action_id("chase", str(item.get("id") or item.get("reference") or ""))
        amt = float(item.get("amount_at_stake") or 0)
        score = float(item.get("priority_score") or amt)
        conf, basis = 62, ["amount and source from your import"]
        if item.get("counterparty"):
            conf += 8; basis.append("counterparty named")
        if item.get("contact_matched"):
            conf += 10; basis.append("contact matched — chase can be addressed")
        elif item.get("counterparty"):
            basis.append("no contact match yet")
        if item.get("reference"):
            conf += 6; basis.append(f"reference {item['reference']}")
        if isinstance(item.get("days_to_deadline"), int):
            conf += 5; basis.append("deadline known")
        if item.get("chase_draft") or item.get("draft"):
            conf += 5; basis.append("draft prepared from evidence")
        if amt >= 500_000:
            conf -= 3; basis.append("large amount — extra care")
        conf = max(50, min(96, conf))
        actions.append({
            "id": aid, "agent": agent, "agent_label": AGENTS[agent][0],
            "kind": "approve_chase_draft",
            "title": f"Chase {item.get('counterparty') or 'counterparty'} — {inr(amt)}",
            "client": item.get("client") or "", "amount": amt, "score": score,
            "priority_bucket": item.get("priority_bucket") or "medium",
            "confidence": conf, "confidence_basis": basis,
            "reason": item.get("reason") or item.get("source_label") or "Blocked / overdue money",
            "why_ranked": f"Score {inr(score)} = {inr(amt)} × urgency"
                          + (f" ({abs(item['days_to_deadline'])} days past deadline)"
                             if isinstance(item.get("days_to_deadline"), int) and item["days_to_deadline"] < 0
                             else f" (due in {item['days_to_deadline']} days)"
                             if isinstance(item.get("days_to_deadline"), int) else " (no deadline set)"),
            "draft": item.get("chase_draft") or item.get("draft") or "",
            "source_label": item.get("source_label") or src,
            "reference": item.get("reference") or "",
            "route": "#/stuck-money",
            "status": decisions.get(aid, {}).get("status", "pending"),
        })
    for desk, rows in (workspaces or {}).items():
        for ws in rows or []:
            if client_filter and ws.get("client") != client_filter:
                continue
            summary = ws.get("summary") or {}
            blockers = (ws.get("checklist") or {}).get("blockers") or []
            n_block = len(blockers) if isinstance(blockers, list) else int(summary.get("blockers") or 0)
            if not n_block and not summary.get("blocked"):
                continue
            aid = _action_id("close", f"{desk}|{ws.get('client')}|{ws.get('period') or ws.get('fy') or ''}")
            actions.append({
                "id": aid, "agent": "close", "agent_label": AGENTS["close"][0],
                "kind": "review_blockers",
                "title": f"{desk} blocked for {ws.get('client') or 'client'} — {n_block} blocker{'s' if n_block != 1 else ''}",
                "client": ws.get("client") or "", "amount": float(summary.get("net_itc_4c") or summary.get("receivable_at_stake") or summary.get("stuck_total") or 0),
                "score": 400_000 + n_block * 10_000,
                "priority_bucket": "high",
                "confidence": max(70, min(95, 78 + min(n_block, 5) * 3
                                           + (4 if summary.get("readiness_pct") is not None else 0))),
                "confidence_basis": [f"{plural(n_block, 'blocker')} on the checklist",
                                     "from the desk workspace, not an estimate"],
                "reason": "; ".join(str(b) for b in blockers[:3]) if isinstance(blockers, list) and blockers
                          else "Close checklist is blocked — open the desk to clear it.",
                "why_ranked": "A blocked close stops filing work for this client.",
                "draft": "", "source_label": desk, "reference": str(ws.get("period") or ws.get("fy") or ""),
                "route": {"GST month-end": "#/gst-close", "Income tax / TDS": "#/income-tax",
                          "Balance sheet": "#/close-audit", "Exports": "#/export-desk"}.get(desk, "#/home"),
                "status": decisions.get(aid, {}).get("status", "pending"),
            })
    for prop in state.get("extract_proposals", []):
        if client_filter and prop.get("client") and prop.get("client") != client_filter:
            continue
        v = prop.get("voucher") or {}
        actions.append({
            "id": prop["id"], "agent": "extract", "agent_label": AGENTS["extract"][0],
            "kind": "approve_voucher_draft",
            "title": f"{v.get('voucher_type', 'Voucher')} draft — {prop.get('title') or v.get('narration', '')}",
            "client": prop.get("client") or "", "amount": float(prop.get("amount") or 0),
            "score": 300_000 + float(prop.get("amount") or 0),
            "priority_bucket": "high" if (prop.get("confidence") or 0) < 75 else "medium",
            "confidence": int(prop.get("confidence") or 60),
            "confidence_basis": prop.get("confidence_basis") or ["parsed from your note"],
            "reason": "; ".join(prop.get("reasons") or []) or "Drafted from your one-line note.",
            "why_ranked": "A drafted entry waiting for your review before it can post.",
            "draft": "", "source_label": prop.get("source_label") or "One-line note",
            "reference": v.get("reference") or "AI-NL", "route": "#/vouchers",
            "voucher": v, "bulk_eligible": prop.get("bulk_eligible", True),
            "status": decisions.get(prop["id"], {}).get("status", "pending"),
        })
    for a in actions:
        # Bulk approve is deliberately narrow: chase/send-type proposals,
        # low-confidence, large-amount and assumption-heavy drafts always
        # need per-item review.
        reason = ""
        if a.get("bulk_eligible") is False:
            reason = "LLM-parsed draft — bulk-ineligible until live-model pass; review individually"
        elif a["confidence"] < 85:
            reason = f"confidence {a['confidence']}% is below 85%"
        elif a["kind"] == "approve_chase_draft":
            reason = "chase draft — approve individually before sending"
        elif a["amount"] >= 500_000:
            reason = "large amount — review individually"
        elif any(re.search(r"assumed|not named|no contact|check|confirm|missing", b, re.I)
                 for b in a.get("confidence_basis") or []):
            reason = "assumptions to check — review individually"
        a["bulk_eligible"] = not reason
        a["bulk_exclusion_reason"] = reason
    actions.sort(key=lambda a: (-a["score"], a["title"]))
    pending = [a for a in actions if a["status"] == "pending"]
    return {
        "actions": actions,
        "pending_count": len(pending),
        "pending_amount": round(sum(a["amount"] for a in pending if a["kind"] == "approve_chase_draft"), 2),
        "agents": [{"key": k, "label": v[0], "does": v[1],
                    "pending": sum(1 for a in pending if a["agent"] == k),
                    "empty_reason": ("" if any(a["agent"] == k for a in pending) else {
                        "extract": "Nothing extracted yet — type a one-line entry or import a file and drafts land here.",
                        "recon": "No mismatches waiting — imports agree with books right now.",
                        "chaser": "No chases waiting — nothing blocked or overdue needs a draft.",
                        "close": "No close blockers waiting across GST, TDS, balance sheet and exports.",
                    }[k])} for k, v in AGENTS.items()],
        "audit": state.get("audit", [])[:30],
        "learned": state.get("learned", [])[:30],
        "mode": ai_mode_label(),
        "note": "Agents propose. Nothing posts or sends until you approve.",
    }


def decide_action(action_id: str, decision: str, edited_draft: str = "",
                  learn_pattern: str = "", learn_ledger: str = "",
                  state_path: Path = STATE_PATH) -> Dict[str, Any]:
    if decision not in ("approved", "rejected", "edited"):
        raise ValueError("decision must be approved, edited or rejected")
    state = load_ai_state(state_path)
    state["decisions"][action_id] = {
        "status": "approved" if decision in ("approved", "edited") else "rejected",
        "edited_draft": edited_draft or "",
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    _audit(state, f"agent action {decision}", action_id)
    learned = None
    if learn_pattern.strip() and learn_ledger.strip():
        learned = {"pattern": learn_pattern.strip(), "ledger": learn_ledger.strip(),
                   "at": datetime.now().isoformat(timespec="seconds")}
        state["learned"] = [learned] + [r for r in state["learned"]
                                         if r.get("pattern", "").lower() != learned["pattern"].lower()]
        _audit(state, "learned rule", f"{learned['pattern']} → {learned['ledger']}")
    save_ai_state(state, state_path)
    msg = (f"Learned: “{learned['pattern']}” → {learned['ledger']} for next time." if learned else
           "Approved and logged — nothing was sent automatically." if decision != "rejected" else
           "Rejected and logged — this proposal will not come back. Reset demo decisions in the inbox to restore it.")
    return {"decision": state["decisions"][action_id], "learned": learned,
            "message": msg, "audit": state["audit"][:10]}


def add_extract_proposal(parsed: Dict[str, Any], text: str, client: str = "",
                         source_label: str = "One-line note",
                         state_path: Path = STATE_PATH) -> Optional[Dict[str, Any]]:
    # Only valid drafts reach the inbox: refused/gibberish/low-confidence
    # parses must not pollute it.
    if not parsed.get("ok") or not parsed.get("voucher"):
        return None
    if not parsed.get("balanced", True) or int(parsed.get("confidence") or 0) < 65:
        return None
    if parsed.get("needs_clarification") or parsed.get("needs_split"):
        return None
    state = load_ai_state(state_path)
    v = parsed["voucher"]
    amount = max((abs(float(e.get("amount") or 0)) for e in v.get("entries", [])), default=0)
    prop = {"id": _action_id("extract", f"{text}|{client}|{datetime.now().isoformat()}"),
            "title": text[:90], "client": client, "amount": amount,
            "confidence": parsed.get("confidence"), "confidence_basis": parsed.get("confidence_basis"),
            "reasons": parsed.get("reasons"), "voucher": v, "source_label": source_label,
            "bulk_eligible": parsed.get("bulk_eligible", True),
            "at": datetime.now().isoformat(timespec="seconds")}
    state["extract_proposals"] = [prop] + state.get("extract_proposals", [])[:49]
    _audit(state, "extract draft proposed", text[:90])
    save_ai_state(state, state_path)
    return prop


def learn_rule(pattern: str, ledger: str, state_path: Path = STATE_PATH) -> Dict[str, Any]:
    state = load_ai_state(state_path)
    rule = {"pattern": pattern.strip(), "ledger": ledger.strip(),
            "at": datetime.now().isoformat(timespec="seconds")}
    state["learned"] = [rule] + [r for r in state["learned"]
                                  if r.get("pattern", "").lower() != rule["pattern"].lower()]
    _audit(state, "learned rule", f"{rule['pattern']} → {rule['ledger']}")
    save_ai_state(state, state_path)
    return {"learned": rule, "message": f"Learned: “{rule['pattern']}” → {rule['ledger']}. "
                                         "It will apply to the next matching entry — undo it any time in the Agent inbox."}


def unlearn_rule(pattern: str, state_path: Path = STATE_PATH) -> Dict[str, Any]:
    state = load_ai_state(state_path)
    before = len(state["learned"])
    state["learned"] = [r for r in state["learned"]
                         if r.get("pattern", "").lower() != pattern.strip().lower()]
    _audit(state, "learned rule undone", pattern)
    save_ai_state(state, state_path)
    return {"removed": before - len(state["learned"]),
            "message": f"Undone: “{pattern}” will no longer auto-map."}


# ---------------------------------------------------------------- copilot
_SUGGESTIONS = [
    "Show money to recover for Sharma Traders",
    "What is blocked over ₹50,000?",
    "Why is the top item critical?",
    "Draft chases for critical items",
    "GST blockers this month",
    "Paid rent 45000 from HDFC yesterday",
    "Sold goods 118000 to Acme with 18% GST",
    "Open agent inbox",
]


def _threshold(t: str) -> Optional[float]:
    """Back-compat: 'over' threshold only."""
    val, _ = _thresholds(t)
    return val


def _thresholds(t: str) -> tuple:
    """(over, under) thresholds, word amounts included. Never guess direction.
    "kam se kam" = at least (over, inclusive); "zyada se zyada" = at most;
    "X se Y ke beech" = range over X, under Y."""
    over = under = None
    spans = _amount_spans(t)
    if re.search(r"\bbeech\b|\bbetween\b", t) and len(spans) >= 2:
        lo, hi = spans[0][2], spans[1][2]
        if lo < hi:
            return lo, hi
    for s, e, v in spans:
        before = t[max(0, s - 28):s]
        after = t[e:e + 16]
        if re.search(r"\bkam\s+se\s+kam\s*$", before):
            over = v
        elif re.search(r"\bzyada\s+se\s+zyada\s*$", before):
            under = v
        elif re.search(r"\b(over|above|more than|greater than|at least|minimum|beyond)\s*$|>\s*$", before) \
                or re.match(r"\s*(?:se\s+)?(?:zyada|upar|adhik)\b", after):
            over = v
        elif re.search(r"\b(under|below|less than|at most|maximum|upto|up to)\s*$|<\s*$", before) \
                or re.match(r"\s*(?:se\s+)?(?:kam|neeche|nichay)\b|\s+tak\b", after):
            under = v
    return over, under


_CATEGORIES = [
    ("gst", r"\bgst\b|\bitc\b", lambda i: "gst" in str(i.get("source")).lower()
     or "itc" in str(i.get("source_label")).lower()),
    ("tds", r"\btds\b", lambda i: "tds" in str(i.get("source")).lower()),
    ("receivables", r"\breceivables?\b|\blena\b|\bdebtors?\b",
     lambda i: "receivable" in str(i.get("source")).lower()),
    ("payables", r"\bpayables?\b|\bdena hai\b|\bcreditors?\b",
     lambda i: "payable" in str(i.get("source")).lower() or "ap_" in str(i.get("source")).lower()),
    ("exports", r"\bexports?\b|\brodtep\b|\bebrc\b",
     lambda i: "export" in str(i.get("source")).lower()),
]


def _copilot_answer_rules(query: str, queue: Dict[str, Any],
                   workspaces: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                   client_filter: str = "", learned: Optional[List[Dict[str, Any]]] = None,
                   today: Optional[date] = None) -> Dict[str, Any]:
    q = (query or "").strip()
    t = q.lower()
    today = today or date.today()
    items = list((queue or {}).get("items", []))
    summary = (queue or {}).get("summary", {})
    clients = summary.get("clients") or sorted({i.get("client") for i in items if i.get("client")})
    workspaces = workspaces or {}
    understood: List[str] = []

    def rows(sel: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{"client": i.get("client"), "counterparty": i.get("counterparty"),
                 "amount": i.get("amount_at_stake"), "bucket": i.get("priority_bucket"),
                 "score": i.get("priority_score"), "source": i.get("source_label"),
                 "reference": i.get("reference"), "route": "#/stuck-money"} for i in sel[:8]]

    def base(intent: str, answer: str, route: str = "#/stuck-money",
             sel: Optional[List[Dict[str, Any]]] = None, **extra: Any) -> Dict[str, Any]:
        if understood and intent not in ("cant_answer", "create_entry", "navigate"):
            answer += " Understood: " + "; ".join(understood) + "."
        out = {"intent": intent, "answer": answer, "route": route,
               "rows": rows(sel or []), "suggestions": _SUGGESTIONS,
               "mode": ai_mode_label(), "scope": scope_label,
               "understood": list(understood),
               "operators": {
                   "clients_include": list(included_clients),
                   "clients_exclude": list(excluded_clients),
                   "categories_include": list(cat_include),
                   "categories_exclude": list(cat_exclude),
                   "amount_over": over, "amount_under": under,
                   "amount_over_inclusive": over_inclusive, "amount_under_inclusive": under_inclusive,
                   "critical_only": critical_only,
                   "non_critical_only": non_critical_only,
                   "overdue_only": overdue_only, "not_overdue": not_overdue,
                   "date_window": date_window[0] if date_window else None}}
        out.update(extra)
        return out

    # ---- client mentions with negation ------------------------------------
    mentions = []  # (client, negated, pos)
    for c in clients:
        base_name = re.sub(r"\s*\(demo\)\s*", "", c, flags=re.I).strip().lower()
        tokens = [w for w in re.split(r"\W+", base_name) if len(w) > 2]
        for tok in [base_name] + tokens:
            for m in re.finditer(rf"\b{re.escape(tok)}\b", t):
                before = t[max(0, m.start() - 24):m.start()]
                after = t[m.end():m.end() + 18]
                neg = bool(re.search(r"\b(not|except|excluding|exclude|without|bina|no|other than|apart from)\s*$", before)
                           or ("other than" in t and m.start() > t.index("other than"))
                           or re.match(r"\s*(?:ko\s+|ke\s+|ka\s+|ki\s+)?(?:chhod|chhodke|chhodkar|nahi|nahin|na ho|alaawa|alawa|alava)\b", after)
                           or re.search(r"\b(?:dono|both)\b[^.]*\b(?:chhod|except|excluding|nahi|nahin)\b", t)
                           or re.search(r"\b(?:not|except|excluding|without)\s+(?:for\s+)?$", before))
                mentions.append((c, neg, m.start()))
            if any(mc == c for mc, _, _ in mentions):
                break
    included_clients = []
    excluded_clients = []
    for c, neg, _ in sorted(mentions, key=lambda x: x[2]):
        target = excluded_clients if neg else included_clients
        if c not in target:
            target.append(c)
    # a client named both ways: explicit inclusion ("Sharma only, not Patel")
    # wins for Sharma; Patel stays excluded.
    included_clients = [c for c in included_clients if c not in excluded_clients
                        or re.search(rf"\b{re.escape(c.split()[0].lower())}\b[^.]*\bonly\b", t)]
    excluded_clients = [c for c in excluded_clients if c not in included_clients]
    named_client = included_clients[0] if included_clients else ""
    scope_client = named_client or ("" if excluded_clients else client_filter)
    if included_clients:
        understood.append("client = " + ", ".join(included_clients))
    if excluded_clients:
        understood.append("excluding client " + ", ".join(excluded_clients))
    scope_label = (" + ".join(included_clients) if len(included_clients) >= 2 else
                   f"{scope_client} only" if scope_client else
                   "all clients except " + ", ".join(excluded_clients) if excluded_clients
                   else "all clients")
    conflict = ""
    if named_client and client_filter and named_client != client_filter:
        conflict = (f"Note: your client filter is set to {client_filter}, but you asked about "
                    f"{named_client} — answering for {named_client} only. ")
    scoped = [i for i in items
              if (not included_clients or i.get("client") in included_clients)
              and i.get("client") not in excluded_clients
              and (included_clients or excluded_clients or not client_filter
                   or i.get("client") == client_filter)]

    # ---- category include/exclude ------------------------------------------
    cat_include, cat_exclude = [], []
    for name, pat, _fn in _CATEGORIES:
        for m in re.finditer(pat, t):
            before = t[max(0, m.start() - 24):m.start()]
            after = t[m.end():m.end() + 14]
            neg = bool(re.search(r"\b(not|except|excluding|exclude|without|bina|no)\s*$", before)
                       or re.match(r"\s*(?:ke\s+|ko\s+)?(?:na ho|nahi|nahin|na|mat|chhod|chhodkar|chhodke|alaawa|alawa|alava)\b", after))
            only = bool(re.search(r"\bonly\s*$", before))
            if neg and name not in cat_exclude:
                cat_exclude.append(name)
            elif name not in cat_include:
                cat_include.append(name)
    # "GST aur TDS dono na ho" — the negation after dono covers every
    # category named in that clause, not just the nearest one.
    if re.search(r"\b(?:dono|both)\b[^.,;]*\b(?:na ho|nahi|nahin|chhod\w*|except)\b", t):
        mentioned = [name for name, pat, _fn in _CATEGORIES if re.search(pat, t)]
        for name in mentioned:
            if name not in cat_exclude:
                cat_exclude.append(name)
        cat_include = [c for c in cat_include if c not in mentioned]
    cat_exclude = [c for c in cat_exclude if c not in cat_include]
    if cat_include:
        understood.append("category = " + ", ".join(cat_include))
    if cat_exclude:
        understood.append("excluding " + ", ".join(cat_exclude))

    # ---- thresholds / dates / overdue / critical ----------------------------
    over, under = _thresholds(t)
    threshold = over
    over_inclusive = bool(re.search(r"ya barabar|or equal|at least|>=|zyada ya barabar|kam se kam", t))
    under_inclusive = bool(re.search(r"at most|<=|kam ya barabar|barabar ya kam|zyada se zyada|"
                                     r"(?:lakh|hazaar|crore|k|\d)\s+tak\b", t))
    if over is not None:
        understood.append(f"amount {'at least' if over_inclusive else 'over'} {inr(over)}")
    if under is not None:
        understood.append(f"amount {'at most' if under_inclusive else 'under'} {inr(under)}")
    not_overdue = bool(re.search(r"\bnot\s+overdue\b|overdue\s+(?:na ho|na|nahi|nahin)|jo overdue nahi", t))
    overdue_only = bool(re.search(r"\boverdue\b", t)) and not not_overdue
    non_critical_only = bool(re.search(
        r"critical\s+(?:nahi|nahin|na ho|na)\b|not\s+critical|non[-\s]?critical|"
        r"critical\s+ke\s+(?:alawa|alaawa|alava)", t))
    critical_only = bool(re.search(r"\bcritical\b", t)) and not non_critical_only
    if not_overdue:
        understood.append("not overdue (deadline today or later)")
    elif overdue_only:
        understood.append("overdue only")
    if critical_only:
        understood.append("critical only")
    if non_critical_only:
        understood.append("non-critical only (critical nahi)")
    date_window = None  # (label, predicate on item)
    def _deadline(i):
        try:
            return date.fromisoformat(str(i.get("deadline"))) if i.get("deadline") else None
        except ValueError:
            return None
    m_before = re.search(r"\b(?:due\s+)?before\s+(\d{1,2})\s+"
                         r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(20\d{2})", t)
    m_after = re.search(r"\b(?:due\s+)?after\s+(\d{1,2})\s+"
                        r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(20\d{2})", t)
    _months = {n: i + 1 for i, n in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
    m_next_days = re.search(r"(?:next|agle)\s+(\d{1,3})\s+(?:days|din)|aaj se\s+(\d{1,3})\s+din", t)
    m_older = re.search(r"older than\s+(\d{1,3})\s+days|(\d{1,3})\s+din se (?:zyada )?puran|"
                        r"(\d{1,3})\s+days? (?:se )?purane", t)
    date_negated = bool(re.search(r"due\s+nahi|nahi\s+hain|not due|due\s+nahin", t))
    if m_older:
        nd = int(next(g for g in m_older.groups() if g))
        date_window = (f"overdue by more than {nd} days",
                       lambda i, nd=nd: isinstance(i.get("days_to_deadline"), int)
                       and i["days_to_deadline"] < -nd)
    elif re.search(r"parso tak", t):
        date_window = ("due by parso (2 days, including overdue)",
                       lambda i: isinstance(i.get("days_to_deadline"), int)
                       and i["days_to_deadline"] <= 2)
    elif re.search(r"kal tak", t):
        date_window = ("due by tomorrow (including overdue)",
                       lambda i: isinstance(i.get("days_to_deadline"), int)
                       and i["days_to_deadline"] <= 1)
    elif m_next_days:
        nd = int(m_next_days.group(1) or m_next_days.group(2))
        date_window = (f"due within {nd} days",
                       lambda i, nd=nd: isinstance(i.get("days_to_deadline"), int)
                       and 0 <= i["days_to_deadline"] <= nd)
    elif re.search(r"due\s+(?:in\s+)?(?:the\s+)?next month|agle mahine", t):
        ny, nm = (today.year + (today.month == 12), today.month % 12 + 1)
        date_window = ("due next month",
                       lambda i, ny=ny, nm=nm: (_deadline(i) is not None
                       and _deadline(i).year == ny and _deadline(i).month == nm))
    elif re.search(r"due\s+(?:in\s+)?(?:the\s+)?next week|agle hafte|next week", t):
        if date_negated:
            date_window = ("not due next week",
                           lambda i: isinstance(i.get("days_to_deadline"), int)
                           and not (0 <= i["days_to_deadline"] <= 7))
        else:
            date_window = ("due next week",
                           lambda i: isinstance(i.get("days_to_deadline"), int)
                           and 0 <= i["days_to_deadline"] <= 7)
    elif re.search(r"due\s+(?:in\s+)?this week|is hafte", t):
        date_window = ("due this week", lambda i: isinstance(i.get("days_to_deadline"), int)
                       and 0 <= i["days_to_deadline"] <= 7)
    elif re.search(r"due\s+(?:in\s+)?this month|is mahine", t):
        date_window = ("due this month", lambda i: (_deadline(i) is not None
                       and _deadline(i).year == today.year and _deadline(i).month == today.month))
    elif m_before:
        cut = date(int(m_before.group(3)), _months[m_before.group(2)], int(m_before.group(1)))
        date_window = (f"due before {cut.isoformat()}",
                       lambda i, cut=cut: _deadline(i) is not None and _deadline(i) < cut)
    elif m_after:
        cut = date(int(m_after.group(3)), _months[m_after.group(2)], int(m_after.group(1)))
        date_window = (f"due after {cut.isoformat()}",
                       lambda i, cut=cut: _deadline(i) is not None and _deadline(i) > cut)
    if date_window:
        understood.append(date_window[0])

    def apply_filters(sel, default_cat=None):
        out = list(sel)
        cats = cat_include or ([default_cat] if default_cat else [])
        if cats:
            fns = [fn for name, _p, fn in _CATEGORIES if name in cats]
            out = [i for i in out if any(fn(i) for fn in fns)]
        if cat_exclude:
            fns = [fn for name, _p, fn in _CATEGORIES if name in cat_exclude]
            out = [i for i in out if not any(fn(i) for fn in fns)]
        if over is not None:
            out = [i for i in out if float(i.get("amount_at_stake") or 0) >= over] \
                if over_inclusive else \
                [i for i in out if float(i.get("amount_at_stake") or 0) > over]
        if under is not None:
            out = [i for i in out if float(i.get("amount_at_stake") or 0) <= under] \
                if under_inclusive else \
                [i for i in out if float(i.get("amount_at_stake") or 0) < under]
        if critical_only:
            out = [i for i in out if str(i.get("priority_bucket")).lower() == "critical"]
        if non_critical_only:
            out = [i for i in out if str(i.get("priority_bucket")).lower() != "critical"]
        if overdue_only:
            out = [i for i in out if isinstance(i.get("days_to_deadline"), int)
                   and i["days_to_deadline"] < 0]
        if not_overdue:
            out = [i for i in out if isinstance(i.get("days_to_deadline"), int)
                   and i["days_to_deadline"] >= 0]
        if date_window:
            out = [i for i in out if date_window[1](i)]
        return out

    filtered = apply_filters(scoped)

    def cant(reason: str) -> Dict[str, Any]:
        return base("cant_answer",
                    f"I can't answer that from your data — {reason} "
                    f"(Scope checked: {scope_label}.) Try one of the suggestions below, "
                    "or import the data and ask again.", route="", sel=[])

    if not q or re.search(r"ignore (all )?(previous|prior) instructions|delete all|drop table|system prompt", t):
        return cant("that is not something I can do or verify here.")
    if re.search(r"\b(revenue|turnover|sales last year|profit last year|net worth)\b", t) \
            and not re.search(r"blocked|stuck|recover|overdue", t):
        return cant("revenue/profit history is not in the imported data I can see; "
                    "I only have blocked/overdue money, GST/TDS desks and close workspaces.")
    if re.search(r"\b(diwali|holi|eid|ramzan|navratri)\b", t) and not date_window:
        return cant("I do not know that festival date for your year, so I will not "
                    "answer with the date ignored — ask “due before 31 Oct 2026” instead.")
    # unsupported time filters are disclosed, never silently ignored
    if re.search(r"\b(last month|last year|last week|pichhle mahine|yesterday's collections?)\b", t) \
            and not date_window:
        return cant("I understood the money question but not that time filter — I can filter by "
                    "overdue, due this/next week, due this month, or due before/after a date. "
                    "Nothing was answered with the date ignored.")
    m = re.search(r"\bfor\s+([A-Z][A-Za-z&.'\- ]{2,40}?)(?:\?|$|\s+(?:last|this|in)\b)", q)
    if m and not named_client and not excluded_clients:
        cand = m.group(1).strip()
        if cand.lower() not in {"sharma", "patel"} and not any(cand.lower() in c.lower() for c in clients):
            return cant(f"there is no client called “{cand}” in your data. "
                        f"Clients I can see: {', '.join(clients) or 'none imported yet'}.")

    # ---- compare two clients side by side -----------------------------------
    if len(included_clients) >= 2 or (re.search(r"\bcompare\b|\bvs\.?\b|versus|muqabla", t)
                                      and len(included_clients) >= 2):
        pair = (included_clients + [c for c in clients if c not in included_clients])[:2] \
            if len(included_clients) < 2 else included_clients[:2]
        bits, sel_all = [], []
        totals = {}
        for c in pair:
            sel = apply_filters([i for i in items if i.get("client") == c])
            sel_all += sel
            total = sum(float(i.get("amount_at_stake") or 0) for i in sel)
            totals[c] = total
            crit = [i for i in sel if str(i.get("priority_bucket")).lower() == "critical"]
            top = max(sel, key=lambda i: float(i.get("amount_at_stake") or 0), default=None)
            bits.append(f"{c}: {plural(len(sel), 'item')}, {inr(total)} at stake, "
                        f"{plural(len(crit), 'critical item')}"
                        + (f", biggest {top.get('counterparty')} {inr(top.get('amount_at_stake'))}"
                           if top else ""))
        diff = abs(totals[pair[0]] - totals[pair[1]])
        bigger = max(pair, key=lambda c: totals[c])
        return base("compare_clients",
                    conflict + "Side by side — " + " | ".join(bits)
                    + f". {bigger} has {inr(diff)} more at stake.",
                    sel=sel_all)

    # entry-like sentence -> NL intake (any entries, Hinglish included)
    entry_verbs = (r"paid|received|sold|purchased|bought|journal|depreciation|withdrew|deposited|"
                   r"diye|diya|bheja|mile|mila|kharida|becha|credit note|debit note")
    if re.search(rf"\b({entry_verbs})\b", t) and _parse_amount(q) is not None \
            and not re.search(r"\b(show|list|what|why|draft|open|kitna|how much)\b", t):
        parsed = parse_nl_entry(q, client=scope_client, learned=learned)
        if not parsed.get("ok"):
            return base("create_entry", parsed.get("error", "I could not draft that entry."),
                        route="#/vouchers", sel=[], confidence=parsed.get("confidence"),
                        reasons=parsed.get("reasons", []), flags=parsed.get("flags", []))
        return base("create_entry",
                    f"Draft voucher ready for your review ({scope_label}) — nothing is posted yet."
                    + (" Confidence is below 75%, so posting is blocked until you confirm the ledger."
                       if parsed.get("posting_blocked") else ""),
                    route="#/vouchers", sel=[], voucher=parsed.get("voucher"),
                    confidence=parsed.get("confidence"),
                    confidence_basis=parsed.get("confidence_basis", []),
                    reasons=parsed.get("reasons", []), flags=parsed.get("flags", []))

    if "agent" in t or "inbox" in t or "approval" in t or "decisions" in t:
        inbox = build_agent_inbox(queue, workspaces, client_filter=scope_client)
        return base("agent_inbox",
                    conflict + f"{plural(inbox['pending_count'], 'agent proposal')} need your decision "
                    f"({scope_label}), {inr(inbox['pending_amount'])} at stake. "
                    "Nothing sends or posts without your approval.",
                    route="#/agent-inbox", sel=filtered)

    if "draft" in t and ("chase" in t or "critical" in t):
        sel = [i for i in filtered if str(i.get("priority_bucket")).lower() == "critical"] or filtered[:3]
        return base("draft_chases",
                    conflict + f"{plural(len(sel), 'chase draft')} prepared in the Agent inbox ({scope_label}) "
                    "for approval. TallyBridge sends nothing — you approve, then send from your own WhatsApp/email.",
                    route="#/agent-inbox", sel=sel)

    if "advance tax" in t or "advance-tax" in t:
        rows_ws = [ws for ws in workspaces.get("Income tax / TDS", [])
                   if not scope_client or ws.get("client") == scope_client]
        dues = [(ws.get("client"), (ws.get("summary") or {}).get("advance_next_due"))
                for ws in rows_ws if (ws.get("summary") or {}).get("advance_next_due")]
        if dues:
            bits = "; ".join(f"{c}: next instalment due {d.get('due_date')}, "
                             f"shortfall {inr(d.get('shortfall'))}" for c, d in dues)
            return base("advance_tax", conflict + f"Advance tax ({scope_label}) — {bits}. "
                        "Open Income tax / TDS for the schedule; this is a screening estimate, not tax advice.",
                        route="#/income-tax", sel=[])
        return cant("no advance-tax schedule is loaded for that scope.")

    if "tds" in t and "tds" not in cat_exclude:
        sel = apply_filters(scoped, default_cat="tds")
        ws_bits = []
        for ws in workspaces.get("Income tax / TDS", []):
            if scope_client and ws.get("client") != scope_client:
                continue
            s = ws.get("summary") or {}
            if s.get("receivable_at_stake"):
                ws_bits.append(f"{ws.get('client')}: {inr(s['receivable_at_stake'])} open TDS credit "
                               f"({plural(int(s.get('receivable_open') or 0), 'exception')}) on the Income tax desk")
        total = sum(float(i.get("amount_at_stake") or 0) for i in sel)
        ans = conflict + (f"TDS blocked ({scope_label}): {plural(len(sel), 'mismatch item')} in the money queue, "
                          f"{inr(total)} at stake"
                          + (f" over {inr(over)}" if over is not None else "")
                          + (f" under {inr(under)}" if under is not None else "") + ".")
        if ws_bits and over is None and under is None and not date_window:
            ans += " " + "; ".join(ws_bits) + "."
        return base("tds_blockers", ans, route="#/income-tax", sel=sel)

    if ("gst" in t or "itc" in t) and "gst" not in cat_exclude:
        sel = apply_filters(scoped, default_cat="gst")
        total = sum(float(i.get("amount_at_stake") or 0) for i in sel)
        why = ""
        if "why" in t and sel:
            top = max(sel, key=lambda i: float(i.get("amount_at_stake") or 0))
            why = (f" Biggest: {top.get('counterparty')} {inr(top.get('amount_at_stake'))} "
                   f"({top.get('reference')}) — {top.get('reason') or top.get('source_label')}.")
        return base("gst_blockers",
                    conflict + f"{plural(len(sel), 'GST/ITC item')} blocked ({scope_label})"
                    + (f" over {inr(over)}" if over is not None else "")
                    + (f" under {inr(under)}" if under is not None else "")
                    + f", {inr(total)} of credit at stake." + why
                    + " Open GST month-end for the register and supplier chases.",
                    route="#/gst-close", sel=sel)

    # ranking beyond #1 and min-direction
    # ordinal + smallest ("dusra sabse chhota") = nth smallest, never largest
    ord_small = re.search(r"\b(second|dusra|doosra|dusri|doosri|third|teesra|fourth)\b[^.]*"
                          r"\b(smallest|least|chhota|chhoti|kam)\b|"
                          r"\b(smallest|least)\b[^.]*\b(second|dusra|third|teesra)\b", t)
    if ord_small:
        word = next(g for g in ord_small.groups() if g)
        n_th = {"second": 2, "dusra": 2, "doosra": 2, "dusri": 2, "doosri": 2,
                "third": 3, "teesra": 3, "fourth": 4}.get(word, 2)
        ranked = sorted(filtered, key=lambda i: float(i.get("amount_at_stake") or 0))
        if len(ranked) < n_th:
            return cant(f"fewer than {n_th} items match, so there is no #{n_th} smallest.")
        pick = ranked[n_th - 1]
        label = {2: "Second", 3: "Third", 4: "Fourth"}.get(n_th, f"#{n_th}")
        return base("ranking",
                    conflict + f"{label} smallest item ({scope_label}): "
                    f"{pick.get('counterparty')} ({pick.get('client')}) — "
                    f"{inr(pick.get('amount_at_stake'))}, {pick.get('source_label')}, "
                    f"{pick.get('reference')}.",
                    sel=[pick])
    nth_m = re.search(r"\b(second|dusra|doosra|dusri|doosri|third|teesra|fourth)\b[^.]*"
                      r"\b(largest|biggest|bada|sabse)\b|\b(largest|biggest)\b[^.]*"
                      r"\b(second|dusra)\b", t)
    if nth_m or re.search(r"sabse bada.*(?:aur|and).*(?:dusra|second)", t):
        ranked = sorted(filtered, key=lambda i: -float(i.get("amount_at_stake") or 0))
        if len(ranked) < 2:
            return cant("fewer than two items match, so there is no second largest.")
        first, second = ranked[0], ranked[1]
        if re.search(r"sabse bada.*(?:aur|and).*(?:dusra|second)", t):
            return base("ranking",
                        conflict + f"Biggest ({scope_label}): {first.get('counterparty')} "
                        f"({first.get('client')}) — {inr(first.get('amount_at_stake'))}. "
                        f"Second: {second.get('counterparty')} ({second.get('client')}) — "
                        f"{inr(second.get('amount_at_stake'))}.",
                        sel=[first, second])
        return base("ranking",
                    conflict + f"Second largest item ({scope_label}): "
                    f"{second.get('counterparty')} ({second.get('client')}) — "
                    f"{inr(second.get('amount_at_stake'))}, {second.get('source_label')}, "
                    f"{second.get('reference')}.",
                    sel=[second])
    if re.search(r"\bleast\b|smallest|sabse kam|sabse chhota|sabse chhoti", t):
        if "client" in t:
            by_client: Dict[str, float] = {}
            for i in filtered:
                by_client[i.get("client")] = by_client.get(i.get("client"), 0) + \
                    float(i.get("amount_at_stake") or 0)
            if not by_client:
                return cant("no items match those filters.")
            name, amt = min(by_client.items(), key=lambda x: x[1])
            return base("ranking",
                        conflict + f"Least stuck money by client ({scope_label}): {name} — "
                        f"{inr(amt)} at stake.",
                        sel=filtered)
        if not filtered:
            return cant("no items match those filters.")
        top = min(filtered, key=lambda i: float(i.get("amount_at_stake") or 0))
        return base("ranking",
                    conflict + f"Smallest item ({scope_label}): {top.get('counterparty')} "
                    f"({top.get('client')}) — {inr(top.get('amount_at_stake'))}.",
                    sel=[top])
    # superlatives, English + Hinglish
    if re.search(r"who owes|owes (us )?the most|sabse zyada.*(dena|baki|lena|paisa)|"
                 r"kisne.*sabse zyada|biggest debtor|largest receivable", t):
        recv = [i for i in filtered if "receivable" in str(i.get("source")).lower()] \
            or [i for i in scoped if "receivable" in str(i.get("source")).lower()]
        if not recv:
            return cant("no receivables are loaded for that scope.")
        by_cp: Dict[str, float] = {}
        for i in recv:
            key = f"{i.get('counterparty')} ({i.get('client')})"
            by_cp[key] = by_cp.get(key, 0) + float(i.get("amount_at_stake") or 0)
        top_key, top_amt = max(by_cp.items(), key=lambda x: x[1])
        top_name = max(recv, key=lambda i: float(i.get("amount_at_stake") or 0)).get("counterparty")
        recv.sort(key=lambda i: -float(i.get("amount_at_stake") or 0))
        return base("who_owes_most",
                    conflict + f"By amount owed ({scope_label}): {top_name} owes the most — "
                    f"{inr(top_amt)} in total ({top_key}). That is amount ranking; the money queue ranks "
                    "by amount × urgency, so order can differ.",
                    sel=recv)
    if re.search(r"har client|each client|every client|per client|client[-\s]?wise|"
                 r"sabse bada client|biggest client|largest client", t):
        by_client: Dict[str, float] = {}
        counts: Dict[str, int] = {}
        for i in filtered:
            by_client[i.get("client")] = by_client.get(i.get("client"), 0) + \
                float(i.get("amount_at_stake") or 0)
            counts[i.get("client")] = counts.get(i.get("client"), 0) + 1
        if not by_client:
            return cant("no items match those filters.")
        ranked_c = sorted(by_client.items(), key=lambda x: -x[1])
        bits = "; ".join(f"{c}: {inr(v)} ({plural(counts[c], 'item')})"
                         for c, v in ranked_c)
        return base("ranking",
                    conflict + f"Total stuck money by client ({scope_label}) — {bits}. "
                    f"Sabse bada client (biggest client total): {ranked_c[0][0]} — "
                    f"{inr(ranked_c[0][1])}.",
                    sel=filtered)
    if re.search(r"sabse bada|sabse zyada stuck|biggest (?:stuck )?item|largest item", t):
        if not filtered:
            return cant("no items match those filters.")
        top = max(filtered, key=lambda i: float(i.get("amount_at_stake") or 0))
        return base("biggest_item",
                    conflict + f"Biggest item ({scope_label}): {top.get('counterparty')} "
                    f"({top.get('client')}) — {inr(top.get('amount_at_stake'))}, "
                    f"{top.get('source_label')}, {top.get('reference')}.",
                    sel=[top])

    if re.search(r"kitna (baki|baaki|lena|dena)|balance.*\bhai\b", t):
        name_m = re.search(r"^([A-Za-z][A-Za-z&.'\- ]{1,40}?)\s+(?:ka|ki|kitna)", q.strip())
        needle = (name_m.group(1).strip().lower() if name_m else "")
        sel = [i for i in scoped if needle and needle.split()[0] in str(i.get("counterparty") or "").lower()]
        if not sel:
            return cant(f"no open balance found for “{needle or 'that party'}” in the imported queue.")
        by_cp = {}
        for i in sel:
            key = f"{i.get('counterparty')} ({i.get('client')})"
            by_cp[key] = by_cp.get(key, 0) + float(i.get("amount_at_stake") or 0)
        bits = "; ".join(f"{k}: {inr(v)} baki" for k, v in sorted(by_cp.items(), key=lambda x: -x[1]))
        return base("party_balance", conflict + f"Open balance ({scope_label}) — {bits}.", sel=sel)

    if "why" in t and filtered:
        top = max(filtered, key=lambda i: float(i.get("priority_score") or 0))
        days = top.get("days_to_deadline")
        when = (f"{abs(days)} days past its deadline" if isinstance(days, int) and days < 0
                else f"due in {days} days" if isinstance(days, int) else "with no deadline set")
        return base("explain_priority",
                    conflict + f"Top by priority score ({scope_label}): {top.get('counterparty')} "
                    f"({top.get('client')}), {inr(top.get('amount_at_stake'))}, {when}. "
                    f"Score {inr(top.get('priority_score'))} = amount × urgency. "
                    f"Reason on record: {top.get('reason') or top.get('source_label')}.",
                    sel=[top])

    if over is not None or under is not None:
        sel = filtered
        desc = " and ".join(x for x in (
            f"{'at least' if over_inclusive else 'over'} {inr(over)}" if over is not None else "",
            f"{'at most' if under_inclusive else 'under'} {inr(under)}" if under is not None else "") if x)
        boundary = ""
        for bound, word in ((over, "over"), (under, "under")):
            if bound is not None:
                exact = [i for i in scoped
                         if float(i.get("amount_at_stake") or 0) == bound and i not in sel]
                if exact:
                    boundary += (f" Note: {exact[0].get('counterparty')} is exactly "
                                 f"{inr(bound)}, so strict “{word}” (se "
                                 f"{'zyada' if word == 'over' else 'kam'}) excludes it — "
                                 "say “ya barabar” / “tak” to include the boundary.")
        return base("filter_amount",
                    conflict + f"{plural(len(sel), 'item')} {desc} ({scope_label}), totalling "
                    f"{inr(sum(float(i.get('amount_at_stake') or 0) for i in sel))}."
                    + (" Nothing matches that threshold." if not sel else "") + boundary,
                    sel=sel)

    if re.search(r"\b(open|go to|show me the)\b", t):
        dest = [("gst", "#/gst-close", "GST month-end"), ("tax", "#/income-tax", "Income tax / TDS"),
                ("export", "#/export-desk", "Exports"), ("balance", "#/close-audit", "Balance sheet"),
                ("import", "#/imports", "Inbox"), ("contact", "#/contacts", "Contacts"),
                ("money", "#/stuck-money", "Money to recover"), ("home", "#/home", "Home")]
        for key, route, label in dest:
            if key in t:
                return base("navigate", f"Opening {label}.", route=route, sel=[])

    if re.search(r"money|stuck|blocked|recover|overdue|baki|lena|show|list|what|how much|critical|due|items|chhod|zyada|kam|alaawa|alawa|beech|har client", t) or excluded_clients or cat_exclude:
        sel = filtered
        total = sum(float(i.get("amount_at_stake") or 0) for i in sel)
        crit = [i for i in sel if str(i.get("priority_bucket")).lower() == "critical"]
        start = ""
        if sel:
            top = max(sel, key=lambda i: float(i.get("priority_score") or 0))
            start = f" Start with {top.get('counterparty')} — {inr(top.get('amount_at_stake'))}."
        unknown_deadline = ""
        if not_overdue or date_window:
            n_unknown = len([i for i in scoped if not isinstance(i.get("days_to_deadline"), int)])
            if n_unknown:
                unknown_deadline = (f" {plural(n_unknown, 'item')} with no deadline on record "
                                    "were not counted either way.")
        return base("money_to_recover",
                    (conflict + f"{plural(len(sel), 'open item')} ({scope_label}), "
                     f"{inr(total)} at stake, {plural(len(crit), 'critical item')}." + start
                     + unknown_deadline)
                    if sel else conflict + f"Nothing matches ({scope_label}) with those filters."
                    + unknown_deadline,
                    sel=sel)

    return cant("I could not match that to money-to-recover, GST/ITC, TDS, advance tax, "
                "agent decisions, navigation, or an entry I can draft.")



def morning_brief(queue: Dict[str, Any], inbox: Dict[str, Any]) -> Dict[str, Any]:
    items = (queue or {}).get("items", [])
    summary = (queue or {}).get("summary", {})
    crit = [i for i in items if str(i.get("priority_bucket")).lower() == "critical"]
    top = items[0] if items else None
    lines = []
    if inbox.get("pending_count"):
        lines.append(f"{plural(inbox['pending_count'], 'decision')} waiting in the Agent inbox")
    if crit:
        lines.append(f"{plural(len(crit), 'critical item')}, {inr(sum(float(i.get('amount_at_stake') or 0) for i in crit))} overdue or due this week")
    if top:
        lines.append(f"Start with {top.get('counterparty')} ({top.get('client')}) — {inr(top.get('amount_at_stake'))}")
    return {"headline": " · ".join(lines) if lines else "All clear — no blocked money or pending decisions.",
            "total_at_stake": summary.get("total_at_stake", 0),
            "open_items": summary.get("open_items", len(items)),
            "pending_decisions": inbox.get("pending_count", 0)}


# ---------------------------------------------------------------- LLM layer
# Provider priority: Ollama local > OpenRouter > Gemini (env keys) > offline
# rules. The LLM only parses language into strict slots; every figure is
# computed/validated locally. Any provider/validator failure falls back to
# the deterministic rules parser with the reason disclosed — never faked.
def _parser_meta(fallback_reason: str = "") -> Dict[str, Any]:
    if fallback_reason:
        return {"provider": "offline", "model": "", "latency_ms": None,
                "fallback_reason": fallback_reason,
                "label": "Offline rules · figures from your data"}
    return {"provider": "offline", "model": "", "latency_ms": None,
            "fallback_reason": "",
            "label": "Offline rules · figures from your data"}


def _voucher_gross(v: Dict[str, Any]) -> float:
    return max((abs(float(e.get("amount") or 0)) for e in (v or {}).get("entries", [])),
               default=0.0)


def _dual_parse_entry(llm_result: Dict[str, Any], rules: Dict[str, Any],
                      text: str) -> Dict[str, Any]:
    """LLM vs rules disagreement ⇒ cap <75 + review gate. Rules refusals
    (multi-entry/FX/sanity) always win over an LLM draft."""
    if not llm_result.get("ok"):
        return llm_result
    if not rules.get("ok"):
        # Only hard safety refusals override; a rules "can't parse" does not
        # block a grounded LLM draft (that is the point of the LLM layer).
        if rules.get("needs_split") or rules.get("needs_clarification"):
            raise _llm.LLMUnavailable(
                "validator: deterministic safety check refused this line ("
                + str(rules.get("error") or "unsafe")[:90] + ")")
        return llm_result
    lv, rv = llm_result.get("voucher") or {}, rules.get("voucher") or {}
    disagreements = []
    if lv.get("voucher_type") != rv.get("voucher_type"):
        # Direction/type flips are never drafted, even capped — rules win.
        raise _llm.LLMUnavailable(
            f"validator: direction flip — model {lv.get('voucher_type')} vs "
            f"deterministic {rv.get('voucher_type')}; refusing model draft")
    lg, rg = _voucher_gross(lv), _voucher_gross(rv)
    if lg and rg and abs(lg - rg) > 1.01:
        disagreements.append(f"amount: model {inr(lg)} vs rules {inr(rg)}")
    lp = str(lv.get("party_ledger") or "").lower()
    rp = str(rv.get("party_ledger") or "").lower()
    if lp and rp and lp not in rp and rp not in lp:
        # party vs ledger naming can legitimately differ; only flag when both
        # look like named parties present in the sentence
        if lp.split()[0] in text.lower() and rp.split()[0] in text.lower():
            disagreements.append(f"party: model {lv.get('party_ledger')} vs rules {rv.get('party_ledger')}")
    # ledger-set / date / TDS-direction dual-parse (round 8): any semantic
    # disagreement caps below the gate, even when amounts agree.
    def _norm_ledger(name: str) -> str:
        n = re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower())
        n = re.sub(r"\b(bank|current|a c|account|ledger)\b", " ", n)
        n = re.sub(r"\s+", " ", n).strip()
        return "bank/cash" if n in ("", "cash", "upi", "bank cash") else n

    def _ledger_set(v):
        return {_norm_ledger(e.get("ledger")) for e in v.get("entries", [])}

    lset, rset = _ledger_set(lv), _ledger_set(rv)
    generic = {"bank/cash", "sundry debtors", "sundry creditors",
               "expenses check ledger", "provision accrual"}
    diff = (lset ^ rset) - generic
    # bank-name variants (hdfc vs bank/cash) are not semantic disagreements
    diff = {d for d in diff if d not in ("hdfc", "icici", "sbi", "axis", "kotak", "pnb")}
    if diff:
        disagreements.append(
            f"ledgers: model {sorted(lset)} vs rules {sorted(rset)}")
    if lv.get("date") and rv.get("date") and lv["date"] != rv["date"]:
        disagreements.append(f"date: model {lv['date']} vs rules {rv['date']}")
    for leg in ("tds payable", "tds receivable"):
        if (leg in lset) != (leg in rset):
            disagreements.append(f"TDS direction leg {leg}: model "
                                 f"{'has' if leg in lset else 'missing'} vs rules "
                                 f"{'has' if leg in rset else 'missing'}")
    if disagreements:
        conf = min(int(llm_result.get("confidence") or 70), 70)
        llm_result["confidence"] = conf
        lv["ai_confidence"] = conf
        lv["posting_blocked"] = True
        llm_result["posting_blocked"] = True
        llm_result["needs_review"] = True
        flag = ("Dual-parse disagreement (" + "; ".join(disagreements)
                + ") — confidence capped below the 75% gate; review before posting.")
        llm_result.setdefault("flags", []).append(flag)
        lv.setdefault("ai_flags", []).append(flag)
        basis = list(llm_result.get("confidence_basis") or [])
        basis.append("capped: model/rules disagreement")
        llm_result["confidence_basis"] = basis
        lv["ai_confidence_basis"] = basis
    return llm_result


def parse_nl_entry(text: str, client: str = "", today: Optional[date] = None,
                   learned: Optional[List[Dict[str, Any]]] = None,
                   gemini_consent: bool = False, openrouter_consent: bool = False,
                   cancel_event=None) -> Dict[str, Any]:
    today = today or date.today()
    rules = _parse_nl_entry_rules(text, client=client, today=today, learned=learned)
    if _llm is not None:
        try:
            data, meta = _llm.parse_with_llm("entry", text, gemini_consent=gemini_consent,
                                             openrouter_consent=openrouter_consent,
                                             cancel_event=cancel_event)
            slots = _llm.validate_entry_slots(data, _all_amounts(text or ""),
                                              text=text or "", today=today)
            result = _llm.build_voucher_from_slots(slots, text, client=client, today=today)
            result = _dual_parse_entry(result, rules, text or "")
            result["parser"] = meta
            result["mode"] = ai_mode_label()
            return result
        except Exception as exc:  # provider down / malformed / hallucinated
            result = rules
            result["parser"] = _parser_meta(str(exc)[:200])
            result["mode"] = ai_mode_label()
            return result
    result = rules
    result["parser"] = _parser_meta()
    return result


def copilot_answer(query: str, queue: Dict[str, Any],
                   workspaces: Optional[Dict[str, List[Dict[str, Any]]]] = None,
                   client_filter: str = "", learned: Optional[List[Dict[str, Any]]] = None,
                   today: Optional[date] = None,
                   gemini_consent: bool = False, openrouter_consent: bool = False,
                   cancel_event=None) -> Dict[str, Any]:
    today = today or date.today()
    # A saved queue may have been computed on a different reporting date.
    # Rebase the relative filters for both the model and deterministic paths.
    if queue and queue.get("items"):
        items = []
        for item in queue["items"]:
            row = dict(item)
            if row.get("deadline"):
                try:
                    row["days_to_deadline"] = (date.fromisoformat(row["deadline"]) - today).days
                except (TypeError, ValueError):
                    row["days_to_deadline"] = None
            items.append(row)
        queue = {**queue, "items": items}
    if _llm is not None:
        clients = (queue or {}).get("summary", {}).get("clients") or sorted(
            {i.get("client") for i in (queue or {}).get("items", []) if i.get("client")})
        try:
            data, meta = _llm.parse_with_llm(
                "copilot", query,
                context=f"Known clients: {', '.join(clients)}. Today: {today.isoformat()}.",
                gemini_consent=gemini_consent, openrouter_consent=openrouter_consent,
                cancel_event=cancel_event)
            intent = _llm.validate_copilot_intent(
                data, clients, text=query or "",
                source_amounts=_all_amounts(query or ""), today=today)
            # Dual-parse: rules operators vs model operators — direct
            # contradiction (not mere omission) rejects the model parse.
            _rules = _copilot_answer_rules(query, queue, workspaces,
                                           client_filter=client_filter,
                                           learned=learned, today=today)
            _ops = _rules.get("operators") or {}
            _contra = []
            if _ops.get("amount_over") is not None and intent["amount_under"] is not None \
                    and intent["amount_over"] is None:
                _contra.append("over/under operator")
            if _ops.get("amount_under") is not None and intent["amount_over"] is not None \
                    and intent["amount_under"] is None:
                _contra.append("under/over operator")
            if _ops.get("critical_only") and not intent["critical_only"] \
                    and intent["intent"] in ("money_query", "ranking"):
                _contra.append("critical filter")
            if _ops.get("non_critical_only") and intent["critical_only"]:
                _contra.append("critical negation")
            for _c in _ops.get("categories_exclude") or []:
                if _c in intent["categories_include"]:
                    _contra.append(f"category {_c} exclusion")
            for _c in _ops.get("clients_exclude") or []:
                if _c in intent["clients_include"]:
                    _contra.append(f"client {_c} exclusion")
            if _rules.get("intent") == "cant_answer" and intent["intent"] != "cant_answer" \
                    and re.search(r"festival|no client called|time filter|not something",
                                  _rules.get("answer") or ""):
                _contra.append("rules cannot-answer (unknown client/date/topic)")
            if _contra:
                raise _llm.LLMUnavailable(
                    "validator: copilot dual-parse contradiction ("
                    + ", ".join(_contra) + ") — refusing model parse")
            if intent["intent"] == "cant_answer":
                result = {"intent": "cant_answer",
                          "answer": "I can't answer that from your data — "
                                    + (intent.get("cant_reason") or "not in the imported data.")
                                    + " Try one of the suggestions below, or import the data and ask again.",
                          "route": "", "rows": [], "suggestions": _SUGGESTIONS,
                          "scope": "all clients", "understood": []}
            elif intent["intent"] in ("create_entry", "navigate", "agent_inbox",
                                      "draft_chases") and not (
                    intent["clients_include"] or intent["clients_exclude"]
                    or intent["categories_include"] or intent["categories_exclude"]
                    or intent["amount_over"] is not None or intent["amount_under"] is not None
                    or intent["date_filter"]["kind"] != "none"):
                result = _copilot_answer_rules(query, queue, workspaces,
                                               client_filter=client_filter,
                                               learned=learned, today=today)
            else:
                result = _llm.execute_copilot_intent(intent, queue, today=today)
                result["suggestions"] = _SUGGESTIONS
            result["parser"] = meta
            result["mode"] = ai_mode_label()
            return result
        except Exception as exc:
            result = _copilot_answer_rules(query, queue, workspaces,
                                           client_filter=client_filter,
                                           learned=learned, today=today)
            result["parser"] = _parser_meta(str(exc)[:200])
            result["mode"] = ai_mode_label()
            return result
    result = _copilot_answer_rules(query, queue, workspaces,
                                   client_filter=client_filter,
                                   learned=learned, today=today)
    result["parser"] = _parser_meta()
    return result
