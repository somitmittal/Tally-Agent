#!/usr/bin/env python3
"""LLM intent/slot layer for TallyBridge (critic round 6 architecture).

The LLM only parses language (English/Hinglish) into strict JSON slots.
Every figure is then computed/validated deterministically from local data:
the model never supplies totals, tax amounts or answers. Hallucinated or
malformed slots are rejected and the offline rules parser answers instead,
with the fallback disclosed in the UI.

Provider priority (Somit, 2026-12-23):
  1. Ollama local  — OLLAMA_HOST (default http://localhost:11434),
                     OLLAMA_MODEL (default qwen2.5:7b). Nothing leaves
                     the machine.
  2. OpenRouter free API — only when OPENROUTER_API_KEY is set AND the user
                     has explicitly consented (OPENROUTER_MODEL, default
                     nvidia/nemotron-3.5-super-vl:free, a specific free model
                     with structured outputs — chosen over the
                     openrouter/free random router for reproducibility;
                     verified on /api/v1/models and by live call 2026-12-23,
                     when z-ai/glm-5.3:free was upstream rate-limited). The typed sentence goes to OpenRouter and
                     the upstream provider serving the model; free-model
                     data policies vary by provider, so consent is a hard
                     gate. Figures stay local.
  3. Gemini free API — only when GEMINI_API_KEY is set AND the user has
                     explicitly consented (GEMINI_MODEL, default
                     gemini-3.5-flash-lite; gemini-2.0-flash was shut down).
                     Free-tier content may be used by Google to improve its
                     products and may be human-reviewed, so consent is a
                     hard gate, not a footnote. Figures stay local.
  4. Offline deterministic rules — always available, honestly labelled.

No keys in code. Activation is one step: `ollama pull qwen2.5:7b` (local)
or set OPENROUTER_API_KEY / GEMINI_API_KEY in the server environment,
opt in to consent there, and restart.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

# ------------------------------------------------------------------ config
DEFAULT_OLLAMA_HOST = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3.5-super-vl:free"
OPENROUTER_BASE = "https://openrouter.ai/api/v1"

_cache: Dict[str, Any] = {"at": 0.0, "status": None}


def reset_cache() -> None:
    _cache["at"] = 0.0
    _cache["status"] = None


def _timeout_config() -> float:
    """Parse/clamp TALLYBRIDGE_LLM_TIMEOUT; garbage must never 500 status."""
    try:
        v = float(os.environ.get("TALLYBRIDGE_LLM_TIMEOUT") or 8)
    except (TypeError, ValueError):
        return 8.0
    if v != v or v in (float("inf"), float("-inf")):  # NaN/inf
        return 8.0
    return min(max(v, 0.5), 30.0)


def gemini_consent_ok(ui_consent: bool, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """Consent is AND: server env opt-in AND the user ticking the UI box.
    Either one off means nothing is sent (critic round 7 override hole)."""
    cfg = cfg or config()
    return bool(ui_consent and cfg["gemini_consent_env"])


def openrouter_consent_ok(ui_consent: bool, cfg: Optional[Dict[str, Any]] = None) -> bool:
    """Same AND semantics as Gemini: env opt-in AND UI tick, either off
    means nothing is sent to OpenRouter/upstream."""
    cfg = cfg or config()
    return bool(ui_consent and cfg["openrouter_consent_env"])


def config() -> Dict[str, Any]:
    return {
        "ollama_host": (os.environ.get("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST).rstrip("/"),
        "ollama_model": os.environ.get("OLLAMA_MODEL") or DEFAULT_OLLAMA_MODEL,
        "gemini_model": os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL,
        "gemini_key_set": bool(os.environ.get("GEMINI_API_KEY")),
        "provider_pref": (os.environ.get("TALLYBRIDGE_LLM_PROVIDER") or "").lower(),
        "disabled": (os.environ.get("TALLYBRIDGE_LLM") or "").lower() in ("off", "0", "no"),
        # Total budget across ALL providers (critic round 7), not per provider.
        "timeout": _timeout_config(),
        "gemini_consent_env": (os.environ.get("TALLYBRIDGE_GEMINI_CONSENT") or "").lower()
                              in ("1", "yes", "true"),
        "gemini_base": (os.environ.get("GEMINI_BASE_URL") or GEMINI_BASE).rstrip("/"),
        "openrouter_model": os.environ.get("OPENROUTER_MODEL") or DEFAULT_OPENROUTER_MODEL,
        "openrouter_key_set": bool(os.environ.get("OPENROUTER_API_KEY")),
        "openrouter_consent_env": (os.environ.get("TALLYBRIDGE_OPENROUTER_CONSENT") or "").lower()
                                  in ("1", "yes", "true"),
        "openrouter_base": (os.environ.get("OPENROUTER_BASE_URL") or OPENROUTER_BASE).rstrip("/"),
    }


def _ollama_host_ok(host: str) -> bool:
    """Ollama must be local/LAN — an arbitrary host is SSRF-shaped."""
    try:
        h = (urllib.parse.urlparse(host).hostname or "").lower()
    except ValueError:
        return False
    if h in ("localhost", "::1") or h.endswith(".local"):
        return True
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)\.(\d+)", h)
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    return a == 127 or a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)


def _gemini_base_ok(base: str) -> bool:
    """The API key header must only ever go to Google's host."""
    try:
        u = urllib.parse.urlparse(base)
    except ValueError:
        return False
    return u.scheme == "https" and (u.hostname or "") == "generativelanguage.googleapis.com"


def _openrouter_base_ok(base: str) -> bool:
    """The bearer key must only ever go to openrouter.ai over HTTPS."""
    try:
        u = urllib.parse.urlparse(base)
    except ValueError:
        return False
    return u.scheme == "https" and (u.hostname or "") == "openrouter.ai" \
        and not u.username and not u.password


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


def _plural(n: int, word: str) -> str:
    return f"{n} {word if n == 1 else word + 's'}"


# ------------------------------------------------------------------ HTTP
class LLMUnavailable(Exception):
    """Provider unreachable / malformed / rejected by validator."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects on provider calls: urllib would resend the
    x-goog-api-key header to the redirect target (critic round 7 leak)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(req, timeout: float, cancel_event=None):
    """urlopen with optional server-side cancellation. On cancel we stop
    waiting, discard any late result and never try the next provider; the
    daemon socket thread is bounded by the same timeout."""
    if cancel_event is None:
        return _OPENER.open(req, timeout=timeout)
    box: Dict[str, Any] = {}

    def run():
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                box["data"] = resp.read()
        except BaseException as exc:  # surfaced in caller thread
            box["error"] = exc

    th = threading.Thread(target=run, daemon=True)
    th.start()
    deadline = time.time() + timeout + 1
    while th.is_alive():
        if cancel_event.is_set():
            raise LLMUnavailable("cancelled by user — provider call abandoned server-side, "
                                 "result discarded, no further provider tried")
        th.join(timeout=0.05)
        if time.time() > deadline:
            break
    if "error" in box:
        raise box["error"]
    return box.get("data", b"")


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str],
               timeout: float, cancel_event=None) -> Dict[str, Any]:
    if cancel_event is not None and cancel_event.is_set():
        raise LLMUnavailable("cancelled by user — nothing sent")
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", **headers})
    try:
        if cancel_event is None:
            with _open(req, timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        return json.loads(_open(req, timeout, cancel_event).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")[:200]
        except Exception:
            pass
        if 300 <= exc.code < 400:
            raise LLMUnavailable(
                f"HTTP {exc.code} redirect refused — provider redirects are never "
                "followed, so the API key is never resent to another host") from exc
        if exc.code == 404:
            raise LLMUnavailable(f"HTTP 404 — model not found/shut down; check the model name. {detail}") from exc
        if exc.code == 429:
            retry = ""
            try:
                ra = exc.headers.get("Retry-After") if exc.headers else None
                if ra:
                    retry = f" Retry after {ra}s (provider Retry-After)."
            except Exception:
                pass
            raise LLMUnavailable("HTTP 429 — free-tier quota/rate limit hit; wait, or use Ollama local."
                                 + retry + " " + detail) from exc
        if exc.code in (400, 401, 403):
            raise LLMUnavailable(f"HTTP {exc.code} — key/request rejected. {detail}") from exc
        raise LLMUnavailable(f"HTTP {exc.code}: {detail or exc.reason}") from exc
    except LLMUnavailable:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc


def _get_json(url: str, timeout: float) -> Dict[str, Any]:
    try:
        with _OPENER.open(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # probe: any failure = not running
        raise LLMUnavailable(str(exc)) from exc


# ------------------------------------------------------------------ status
def _probe_ollama(cfg: Dict[str, Any]) -> Dict[str, Any]:
    try:
        data = _get_json(cfg["ollama_host"] + "/api/tags", timeout=0.6)
        models = [str(m.get("name") or "") for m in data.get("models", [])]
        want = cfg["ollama_model"]
        present = any(m == want or m.split(":")[0] == want.split(":")[0] for m in models)
        return {"reachable": True, "models": models, "model_present": present}
    except LLMUnavailable:
        return {"reachable": False, "models": [], "model_present": False}


def engine_status(force: bool = False) -> Dict[str, Any]:
    """AI engine status for UI pill + setup card. Cached ~30s."""
    now = time.time()
    if not force and _cache["status"] is not None and now - _cache["at"] < 30:
        return _cache["status"]
    cfg = config()
    host_ok = _ollama_host_ok(cfg["ollama_host"])
    ollama = _probe_ollama(cfg) if (not cfg["disabled"] and host_ok) else {
        "reachable": False, "models": [], "model_present": False}
    gemini_ready = bool(cfg["gemini_key_set"] and cfg["gemini_consent_env"]
                        and _gemini_base_ok(cfg["gemini_base"]))
    openrouter_ready = bool(cfg["openrouter_key_set"] and cfg["openrouter_consent_env"]
                            and _openrouter_base_ok(cfg["openrouter_base"]))
    if cfg["disabled"]:
        provider, model = "offline", ""
        label = "Offline rules — LLM disabled (TALLYBRIDGE_LLM=off)"
        pill = "Offline rules"
        privacy = "Nothing leaves this computer."
    elif ollama["reachable"] and ollama["model_present"] \
            and cfg["provider_pref"] not in ("gemini", "openrouter"):
        provider, model = "ollama", cfg["ollama_model"]
        label = f"Ollama local · {model} — parses language on this computer; figures from your data"
        pill = f"Ollama local · {model}"
        privacy = "Local model: nothing leaves this computer."
    elif openrouter_ready and cfg["provider_pref"] not in ("ollama", "gemini"):
        provider, model = "openrouter", cfg["openrouter_model"]
        label = f"OpenRouter · {model} — parses language; figures computed locally from your data"
        pill = f"OpenRouter · {model}"
        privacy = ("OpenRouter (server consent on; still needs the consent box ticked "
                   "in this browser session before anything is sent): the sentence you type "
                   "(client names and amounts included) is sent to OpenRouter and the upstream "
                   "provider serving the model. Free-model data policies vary by provider — "
                   "some may retain or train on inputs. Figures are computed locally. "
                   "For real client data, prefer Ollama local.")
    elif gemini_ready and cfg["provider_pref"] != "ollama":
        provider, model = "gemini", cfg["gemini_model"]
        label = f"Gemini · {model} — parses language; figures computed locally from your data"
        pill = f"Gemini · {model}"
        privacy = ("Gemini free tier (server consent on; still needs the consent box ticked "
                   "in this browser session before anything is sent): the sentence you type (client names and amounts included) "
                   "is sent to Google, which may use free-tier content to improve its products "
                   "and may have human reviewers read it. Figures are computed locally. "
                   "For real client data, prefer Ollama local or a paid Gemini tier.")
    else:
        provider, model = "offline", ""
        label = "Offline rules — figures from your data, nothing leaves this computer"
        pill = "Offline rules"
        privacy = "Nothing leaves this computer."
        if cfg["openrouter_key_set"] and not cfg["openrouter_consent_env"]:
            privacy += (" An OpenRouter key is set but NOT used: consent needs BOTH "
                        "TALLYBRIDGE_OPENROUTER_CONSENT=yes on the server AND the consent "
                        "box ticked in this browser session. Either one off = nothing sent.")
        if cfg["gemini_key_set"] and not cfg["gemini_consent_env"]:
            privacy += (" A Gemini key is set but NOT used: consent needs BOTH "
                        "TALLYBRIDGE_GEMINI_CONSENT=yes on the server AND the consent "
                        "box ticked in this browser session. Either one off = nothing sent.")
    status = {
        "provider": provider, "model": model, "label": label, "pill": pill,
        "privacy": privacy, "figures_from": "local state only",
        "budget_seconds": cfg["timeout"],
        "ollama": {**ollama, "host": cfg["ollama_host"], "model": cfg["ollama_model"],
                   "host_ok": host_ok},
        "gemini": {"key_set": cfg["gemini_key_set"], "model": cfg["gemini_model"],
                   "consent_env": cfg["gemini_consent_env"],
                   "consent_required": "env_and_ui",
                   "base_ok": _gemini_base_ok(cfg["gemini_base"])},
        "openrouter": {"key_set": cfg["openrouter_key_set"], "model": cfg["openrouter_model"],
                       "consent_env": cfg["openrouter_consent_env"],
                       "consent_required": "env_and_ui",
                       "base_ok": _openrouter_base_ok(cfg["openrouter_base"])},
        "setup": {
            "ollama_steps": [
                "Install Ollama from ollama.com (one-time).",
                f"Run: ollama pull {cfg['ollama_model']}  (~4.7 GB download, needs ~6–8 GB free RAM; "
                "on weak/CPU-only PCs use a smaller model: ollama pull qwen2.5:3b and set OLLAMA_MODEL=qwen2.5:3b).",
                "Keep Ollama running, then click Test connection. "
                "TallyBridge uses it automatically — nothing leaves this computer.",
            ],
            "openrouter_steps": [
                "Get a free key from openrouter.ai (Keys page). Free models are limited "
                "(about 20 requests/minute and 50/day without purchased credits).",
                "Set OPENROUTER_API_KEY in the TallyBridge server environment "
                "(never paste it into chat or code) and restart the server.",
                "Consent needs BOTH: set TALLYBRIDGE_OPENROUTER_CONSENT=yes on the server AND tick "
                "the OpenRouter consent box below (per browser session; unticking always stops sending): "
                "the typed sentence — client names/amounts included — goes to OpenRouter and the "
                "upstream provider; free-model data policies vary and some providers may retain/train. "
                "Prefer Ollama local for real client data.",
                f"Optional: OPENROUTER_MODEL to change the model (default {cfg['openrouter_model']}, "
                "a specific free model with structured outputs; free model availability changes, "
                "verify on openrouter.ai/models).",
            ],
            "gemini_steps": [
                "Get a free key from Google AI Studio (aistudio.google.com) and verify the model in AI Studio — model names change; gemini-2.0-flash is shut down.",
                "Set GEMINI_API_KEY in the TallyBridge server environment "
                "(never paste it into chat or code) and restart the server.",
                "Consent needs BOTH: set TALLYBRIDGE_GEMINI_CONSENT=yes on the server AND tick "
                "the free-tier consent box below (per browser session; unticking always stops sending): "
                "Google may use free-tier sentences — client names/amounts included — to improve "
                "its products, with possible human review. Prefer Ollama/paid tier for real client data.",
                f"Optional: GEMINI_MODEL to change the model (default {cfg['gemini_model']}).",
            ],
        },
    }
    _cache.update(at=now, status=status)
    return status


def test_connection(gemini_consent: bool = False,
                    openrouter_consent: bool = False) -> Dict[str, Any]:
    """Explicit user-triggered probe. Makes a REAL minimal call to the
    provider that would be used — never a false-green 'key found'."""
    cfg = config()
    st = engine_status(force=True)
    consent = gemini_consent_ok(gemini_consent, cfg)
    or_consent = openrouter_consent_ok(openrouter_consent, cfg)
    # Ollama first (unless a cloud provider is explicitly preferred)
    if cfg["provider_pref"] not in ("gemini", "openrouter") and st["ollama"]["reachable"]:
        if not st["ollama"]["model_present"]:
            return {"success": False, "engine": st,
                    "message": f"Ollama is running but {cfg['ollama_model']} is not pulled yet. "
                               f"Run: ollama pull {cfg['ollama_model']}"}
        try:
            _post_json(cfg["ollama_host"] + "/api/chat", {
                "model": cfg["ollama_model"], "stream": False, "keep_alive": "10m",
                "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 1},
                "messages": [{"role": "user", "content": "Reply OK"}],
            }, {}, timeout=min(cfg["timeout"], 8))
            return {"success": True, "engine": st,
                    "message": f"Connected — Ollama answered locally with {cfg['ollama_model']}."}
        except LLMUnavailable as exc:
            return {"success": False, "engine": st,
                    "message": f"Ollama probe failed: {exc}"}
    if cfg["openrouter_key_set"] and cfg["provider_pref"] != "gemini":
        if not or_consent:
            return {"success": False, "engine": st,
                    "message": "OpenRouter key is set but consent is incomplete, so nothing was sent. "
                               "Consent needs BOTH TALLYBRIDGE_OPENROUTER_CONSENT=yes on the server "
                               "AND the consent box ticked here. Tick the box (the typed sentence goes to "
                               "OpenRouter and the upstream provider; free-model data policies vary), "
                               "then test again — or use Ollama local."}
        if not _openrouter_base_ok(cfg["openrouter_base"]):
            return {"success": False, "engine": st,
                    "message": "OPENROUTER_BASE_URL is not openrouter.ai — refusing to send the key there."}
        try:
            _data, served, _mode = _openrouter_call(
                cfg, "Reply with JSON only.", 'Sentence: {"ping": true}',
                {"type": "object", "properties": {"ok": {"type": "boolean"}},
                 "required": ["ok"]}, timeout=min(cfg["timeout"], 8))
            return {"success": True, "engine": st,
                    "message": f"Connected — OpenRouter {served} answered a real test call; "
                               "figures still stay local."}
        except LLMUnavailable as exc:
            return {"success": False, "engine": st,
                    "message": f"OpenRouter test call failed: {exc}"}
    if cfg["gemini_key_set"]:
        if not consent:
            return {"success": False, "engine": st,
                    "message": "Gemini key is set but consent is incomplete, so nothing was sent. "
                               "Consent needs BOTH TALLYBRIDGE_GEMINI_CONSENT=yes on the server "
                               "AND the consent box ticked here. Tick the box (Google may use free-tier sentences, client "
                               "names/amounts included, to improve products with possible human "
                               "review), then test again — or use Ollama local."}
        if not _gemini_base_ok(cfg["gemini_base"]):
            return {"success": False, "engine": st,
                    "message": "GEMINI_BASE_URL is not Google's host — refusing to send the key there."}
        try:
            _gemini_call(cfg, "Reply with JSON only.", 'Sentence: {"ping": true}',
                         {"type": "object", "properties": {"ok": {"type": "boolean"}},
                          "required": ["ok"]}, timeout=min(cfg["timeout"], 8))
            return {"success": True, "engine": st,
                    "message": f"Connected — Gemini {cfg['gemini_model']} answered a real test call; "
                               "figures still stay local."}
        except LLMUnavailable as exc:
            return {"success": False, "engine": st,
                    "message": f"Gemini test call failed: {exc}"}
    if not st["ollama"]["host_ok"]:
        msg = "OLLAMA_HOST is not a local/LAN address — refusing to use it. Use http://localhost:11434."
    else:
        msg = ("No local model found and no OpenRouter/Gemini key set — offline rules are active. "
               f"Install Ollama and run: ollama pull {cfg['ollama_model']}")
    return {"success": False, "message": msg, "engine": st}


# ------------------------------------------------------------------ schemas
_COPILOT_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": [
            "money_query", "compare_clients", "ranking", "why_top",
            "draft_chases", "agent_inbox", "create_entry", "navigate",
            "cant_answer"]},
        "clients_include": {"type": "array", "items": {"type": "string"}},
        "clients_exclude": {"type": "array", "items": {"type": "string"}},
        "categories_include": {"type": "array", "items": {"type": "string",
            "enum": ["gst", "tds", "receivables", "payables", "exports"]}},
        "categories_exclude": {"type": "array", "items": {"type": "string",
            "enum": ["gst", "tds", "receivables", "payables", "exports"]}},
        "amount_over": {"type": ["number", "null"]},
        "amount_over_inclusive": {"type": "boolean"},
        "amount_under": {"type": ["number", "null"]},
        "amount_under_inclusive": {"type": "boolean"},
        "critical_only": {"type": "boolean"},
        "date_filter": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": [
                "none", "overdue", "not_overdue", "due_within_days",
                "not_due_within_days", "due_by_days", "due_before", "due_after",
                "older_than_days"]},
            "days": {"type": ["integer", "null"]},
            "date": {"type": ["string", "null"]}}},
        "ranking": {"type": "object", "properties": {
            "mode": {"type": "string", "enum": ["largest", "smallest", "nth"]},
            "n": {"type": "integer"},
            "group_by": {"type": "string", "enum": ["item", "client", "counterparty"]}}},
        "navigate_to": {"type": ["string", "null"]},
        "cant_reason": {"type": ["string", "null"]},
        "unparsed": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["intent"],
}

_ENTRY_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["entry", "multi_entry", "ambiguous", "cant"]},
        "voucher_type": {"type": "string", "enum": [
            "Payment", "Receipt", "Sales", "Purchase", "Journal", "Contra",
            "Credit Note", "Debit Note"]},
        "party": {"type": ["string", "null"]},
        "ledger": {"type": ["string", "null"]},
        "contra_ledger": {"type": ["string", "null"]},
        "money_account": {"type": ["string", "null"]},
        "amount": {"type": ["number", "null"]},
        "currency": {"type": "string"},
        "fx_rate": {"type": ["number", "null"]},
        "date": {"type": ["string", "null"]},
        "gst": {"type": "object", "properties": {
            "rate": {"type": ["number", "null"]},
            "mode": {"type": "string", "enum": ["none", "inclusive", "plus"]},
            "rcm": {"type": "boolean"}}},
        "tds": {"type": "object", "properties": {
            "rate": {"type": ["number", "null"]},
            "amount": {"type": ["number", "null"]},
            "section": {"type": ["string", "null"]},
            "direction": {"type": "string", "enum": ["none", "payable", "receivable"]}}},
        "deductions": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "amount": {"type": "number"}}}},
        "percent_of": {"type": "object", "properties": {
            "rate": {"type": ["number", "null"]},
            "base_amount": {"type": ["number", "null"]}}},
        "invoice_amount": {"type": ["number", "null"]},
        "discount_amount": {"type": ["number", "null"]},
        "book_value": {"type": ["number", "null"]},
        "ambiguity": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["intent"],
}

_COPILOT_SYSTEM = (
    "You parse one English/Hinglish question about blocked/overdue money for an "
    "Indian CA firm into JSON slots ONLY. Never answer, never invent amounts. "
    "Copy amounts as plain numbers (10 lakh = 1000000, 50k = 50000). Negation "
    "matters: 'GST na ho', 'not Patel', 'due nahi hain', 'other than Sharma and "
    "Patel' go to the exclude lists / not_due filters. 'kal tak' = due_within_days "
    "1, 'next 7 days'/'aaj se 30 din' = due_within_days, 'older than 60 days' = "
    "older_than_days. 'least/smallest' ranking mode=smallest, 'second largest' "
    "mode=nth n=2. Clients must be copied from the known client list; unknown "
    "client or unanswerable topic (revenue, profit history) => cant_answer with "
    "cant_reason. Supported filters you must use, never cant_answer for them: "
    "categories gst/tds/receivables/payables/exports, critical_only for "
    "'critical' items, ranking largest/smallest/nth, compare_clients for two "
    "known clients, amount thresholds and date filters. date_filter kind is "
    "'none' unless the question mentions overdue/due/deadline/dates. Anything "
    "you could not map goes in unparsed. Entry-like sentences "
    "(paid/received/sold...) => create_entry. ranking.group_by is "
    "'item' unless the question asks per client or per counterparty. "
    "Output JSON only."
)
_ENTRY_SYSTEM = (
    "You parse one English/Hinglish accounting entry into JSON slots ONLY. Never "
    "compute tax/total amounts — copy stated amounts as plain numbers (15 hazaar "
    "= 15000, sawa do lakh = 225000, 1.2 lakh = 120000) and put rates in rate "
    "fields. Direction matters: customer paid us = Receipt; sales return = "
    "Credit Note; purchase return = Debit Note; partner capital dala = Receipt "
    "Capital A/c; interest received with TDS kata = Receipt, tds direction "
    "receivable; service di = Sales. RCM => gst.rcm=true. Foreign currency "
    "(USD/EUR) => currency set, fx_rate null unless stated. Percent-of-base "
    "(depreciation 10% of 800000) => percent_of {rate, base_amount}, amount "
    "null. Salary breakup: every deduction (PF/ESI/TDS) in deductions. "
    "intent is 'entry' for ONE transaction even when it has several legs "
    "(GST, TDS, PF/deductions, discount, bank+cash legs are one entry). "
    "multi_entry ONLY for two or more independent transactions in one line "
    "(e.g. rent paid AND a separate electricity bill paid). Missing leg/party/direction "
    "uncertainty => ambiguity list. Party is a person/company name, never a "
    "verb, instrument or bank (diya, NEFT, UPI, udhaar, HDFC Bank); party is "
    "null for a plain expense payment. contra_ledger is null unless a second "
    "ledger is named. Prefer master ledger names: Salaries, Electricity "
    "Charges, Rent, Fuel Expenses, Professional Charges. Output JSON only."
)


# ------------------------------------------------------------------ providers
def _extract_json(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMUnavailable("model did not return JSON")
        try:
            data = json.loads(m.group(0))
        except ValueError as exc:
            raise LLMUnavailable("model returned malformed JSON") from exc
    if not isinstance(data, dict):
        raise LLMUnavailable("model JSON was not an object")
    return data


def _ollama_parse(cfg, system: str, user: str, schema: Dict, timeout: float, cancel_event=None) -> Dict[str, Any]:
    if not _ollama_host_ok(cfg["ollama_host"]):
        raise LLMUnavailable("OLLAMA_HOST is not local/LAN — refusing")
    data = _post_json(cfg["ollama_host"] + "/api/chat", {
        "model": cfg["ollama_model"], "stream": False, "format": schema,
        "keep_alive": "10m",
        "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 512},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
    }, {}, timeout, cancel_event=cancel_event)
    return _extract_json(((data.get("message") or {}).get("content")) or "")


def _gemini_schema(schema: Any) -> Any:
    """Convert JSON-schema-ish dict to Gemini responseSchema (OpenAPI subset)."""
    if not isinstance(schema, dict):
        return schema
    out: Dict[str, Any] = {}
    t = schema.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        out["type"] = (non_null[0] if non_null else "string").upper()
        if "null" in t:
            out["nullable"] = True
    elif isinstance(t, str):
        out["type"] = t.upper()
    if "enum" in schema:
        out["enum"] = schema["enum"]
    if "properties" in schema:
        out["properties"] = {k: _gemini_schema(v) for k, v in schema["properties"].items()}
    if "items" in schema:
        out["items"] = _gemini_schema(schema["items"])
    if "required" in schema:
        out["required"] = schema["required"]
    return out


def _gemini_call(cfg, system: str, user: str, schema: Dict, timeout: float, cancel_event=None) -> Dict[str, Any]:
    key = os.environ.get("GEMINI_API_KEY") or ""
    if not key:
        raise LLMUnavailable("GEMINI_API_KEY not set")
    if not _gemini_base_ok(cfg["gemini_base"]):
        raise LLMUnavailable("GEMINI_BASE_URL is not Google's host — refusing to send the key")
    data = _post_json(
        f"{cfg['gemini_base']}/models/{urllib.parse.quote(cfg['gemini_model'], safe='')}:generateContent",
        {"system_instruction": {"parts": [{"text": system}]},
         "contents": [{"parts": [{"text": user}]}],
         "generationConfig": {"temperature": 0, "maxOutputTokens": 1024,
                              "responseMimeType": "application/json",
                              "responseSchema": _gemini_schema(schema)}},
        {"x-goog-api-key": key}, timeout, cancel_event=cancel_event)
    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMUnavailable("Gemini response had no candidate text") from exc
    return _extract_json(text)


def _gemini_parse(cfg, system: str, user: str, schema: Dict, timeout: float, cancel_event=None) -> Dict[str, Any]:
    return _gemini_call(cfg, system, user, schema, timeout, cancel_event=cancel_event)


def _openrouter_schema(schema: Any) -> Any:
    """Strict json_schema form: every property required, no extra keys.
    Optional slots become required-but-nullable, which the validator
    already treats as absent."""
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    if isinstance(out.get("properties"), dict):
        out["properties"] = {k: _openrouter_schema(v)
                             for k, v in out["properties"].items()}
        out["required"] = list(out["properties"].keys())
        out["additionalProperties"] = False
    if isinstance(out.get("items"), dict):
        out["items"] = _openrouter_schema(out["items"])
    return out


def _openrouter_call(cfg, system: str, user: str, schema: Dict, timeout: float,
                     cancel_event=None) -> Tuple[Dict[str, Any], str, str]:
    """Returns (slots, model_actually_served, schema_mode). Tries strict
    json_schema with require_parameters first; if the provider rejects
    response_format (HTTP 400), retries once with json_object and reports
    that honestly in schema_mode — never silently."""
    key = os.environ.get("OPENROUTER_API_KEY") or ""
    if not key:
        raise LLMUnavailable("OPENROUTER_API_KEY not set")
    if not _openrouter_base_ok(cfg["openrouter_base"]):
        raise LLMUnavailable("OPENROUTER_BASE_URL is not openrouter.ai — refusing to send the key")
    headers = {"Authorization": f"Bearer {key}",
               "HTTP-Referer": "https://github.com/somitmittal/Tally-Agent",
               "X-Title": "TallyBridge"}
    # Reasoning models otherwise burn the whole token budget thinking
    # (live-verified 2026-12-23: nemotron free spent 1024 reasoning tokens,
    # content null, ~16s; effort=none answered in ~4s). Slot parsing is a
    # extraction task and the deterministic validator checks every slot,
    # so reasoning is off. Providers rejecting the parameter get honest
    # fallbacks below.
    base_payload = {
        "model": cfg["openrouter_model"],
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0, "max_tokens": 1024,
        "reasoning": {"effort": "none", "exclude": True},
    }
    attempts = [
        ("json_schema", {**base_payload,
                         "response_format": {"type": "json_schema",
                                             "json_schema": {"name": "tallybridge_slots",
                                                             "strict": True,
                                                             "schema": _openrouter_schema(schema)}},
                         "provider": {"require_parameters": True}}),
        ("json_object_fallback", {**base_payload,
                                  "response_format": {"type": "json_object"}}),
        ("json_object_no_reasoning_param",
         {k: v for k, v in base_payload.items() if k != "reasoning"} |
         {"response_format": {"type": "json_object"}}),
    ]
    last_exc: Optional[LLMUnavailable] = None
    for mode, payload in attempts:
        try:
            data = _post_json(cfg["openrouter_base"] + "/chat/completions",
                              payload, headers, timeout, cancel_event=cancel_event)
            break
        except LLMUnavailable as exc:
            last_exc = exc
            # Only a schema/response_format rejection earns the fallback;
            # 401/403/404/429/redirect/timeout must surface as-is.
            if mode != attempts[-1][0] and str(exc).startswith("HTTP 400"):
                continue
            raise
    else:  # pragma: no cover - loop always breaks or raises
        raise last_exc or LLMUnavailable("OpenRouter call failed")
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMUnavailable("OpenRouter response had no choice text") from exc
    served = str(data.get("model") or cfg["openrouter_model"])
    return _extract_json(content or ""), served, mode


def _openrouter_parse(cfg, system: str, user: str, schema: Dict, timeout: float,
                      cancel_event=None) -> Tuple[Dict[str, Any], str, str]:
    return _openrouter_call(cfg, system, user, schema, timeout, cancel_event=cancel_event)


def parse_with_llm(kind: str, text: str, context: str = "",
                   gemini_consent: bool = False,
                   openrouter_consent: bool = False,
                   cancel_event=None) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Try Ollama, then OpenRouter, then Gemini, inside ONE total time
    budget (~8s default). Raises LLMUnavailable with honest reason."""
    cfg = config()
    if cfg["disabled"]:
        raise LLMUnavailable("LLM disabled (TALLYBRIDGE_LLM=off)")
    if len(text or "") > 2000:
        raise LLMUnavailable("input over 2000 characters — not sent to any model; shorten it")
    system = _COPILOT_SYSTEM if kind == "copilot" else _ENTRY_SYSTEM
    schema = _COPILOT_SCHEMA if kind == "copilot" else _ENTRY_SCHEMA
    user = (context + "\n" if context else "") + "Sentence: " + text
    errors: List[str] = []
    order = ["ollama", "openrouter", "gemini"]
    if cfg["provider_pref"] in order:
        order = [cfg["provider_pref"]] + [x for x in order if x != cfg["provider_pref"]]
    elif cfg["provider_pref"] == "offline":
        order = []
    deadline = time.time() + cfg["timeout"]
    if cancel_event is not None and cancel_event.is_set():
        raise LLMUnavailable("cancelled by user — nothing sent, no provider tried")
    for provider in order:
        if cancel_event is not None and cancel_event.is_set():
            raise LLMUnavailable("cancelled by user — provider call abandoned, "
                                 "result discarded, no further provider tried")
        remaining = deadline - time.time()
        if remaining <= 0.3:
            errors.append(f"{provider}: skipped — {cfg['timeout']:g}s total budget exhausted")
            continue
        started = time.time()
        try:
            if provider == "ollama":
                st = engine_status()
                if not (st["ollama"]["reachable"] and st["ollama"]["model_present"]):
                    raise LLMUnavailable(
                        "Ollama not running" if not st["ollama"]["reachable"]
                        else f"model {cfg['ollama_model']} not pulled")
                data = _ollama_parse(cfg, system, user, schema, timeout=remaining, cancel_event=cancel_event)
                model = cfg["ollama_model"]
            elif provider == "openrouter":
                if not cfg["openrouter_key_set"]:
                    raise LLMUnavailable("no OpenRouter key configured")
                if not openrouter_consent_ok(openrouter_consent, cfg):
                    missing = ("server env TALLYBRIDGE_OPENROUTER_CONSENT=yes" if openrouter_consent
                               else "the consent box ticked in this session")
                    raise LLMUnavailable(
                        f"OpenRouter consent incomplete (needs env AND UI; missing {missing}) — nothing sent")
                data, model, schema_mode = _openrouter_parse(
                    cfg, system, user, schema, timeout=remaining, cancel_event=cancel_event)
            else:
                if not cfg["gemini_key_set"]:
                    raise LLMUnavailable("no Gemini key configured")
                if not gemini_consent_ok(gemini_consent, cfg):
                    missing = ("server env TALLYBRIDGE_GEMINI_CONSENT=yes" if gemini_consent
                               else "the consent box ticked in this session")
                    raise LLMUnavailable(
                        f"Gemini consent incomplete (needs env AND UI; missing {missing}) — nothing sent")
                data = _gemini_parse(cfg, system, user, schema, timeout=remaining, cancel_event=cancel_event)
                model = cfg["gemini_model"]
            names = {"ollama": "Ollama ", "openrouter": "OpenRouter ", "gemini": "Gemini "}
            meta = {"provider": provider, "model": model,
                    "latency_ms": int((time.time() - started) * 1000),
                    "budget_seconds": cfg["timeout"],
                    "label": (f"Parsed by {names[provider]}{model} · figures from your data")}
            if provider == "openrouter":
                meta["schema_mode"] = schema_mode
                if schema_mode != "json_schema":
                    meta["label"] += " (provider rejected strict schema; JSON mode used)"
            return data, meta
        except LLMUnavailable as exc:
            # Cancel wins the message: never report "Ollama not running"
            # for a call the user cancelled (round 8).
            if cancel_event is not None and cancel_event.is_set():
                raise LLMUnavailable(
                    "cancelled by user — provider call abandoned server-side, "
                    "result discarded, no further provider tried") from exc
            errors.append(f"{provider}: {exc}")
    raise LLMUnavailable("; ".join(errors) or "no LLM provider configured")


# ------------------------------------------------------------------ validation
def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _match_client(name: str, clients: List[str]) -> Optional[str]:
    """Exact, first-name-only, or token-subset match. A near-miss like
    'Sharma Exports' must NOT fuzzy-match 'Sharma Traders' (wrong client)."""
    n = re.sub(r"\s*\(demo\)\s*", "", str(name or ""), flags=re.I).strip().lower()
    if not n:
        return None
    n_toks = [w for w in re.split(r"\W+", n) if w]
    for c in clients:
        base = re.sub(r"\s*\(demo\)\s*", "", c, flags=re.I).strip().lower()
        b_toks = [w for w in re.split(r"\W+", base) if w]
        if n == base or (len(n_toks) == 1 and n_toks[0] == b_toks[0]) \
                or (n_toks and all(w in b_toks for w in n_toks)):
            return c
    return None



# ---------------------------------------------------------- grounding (r7)
# Every slot must be traceable to the source sentence or master data.
# A hallucination that merely *sounds* plausible is rejected, not drafted.
_MASTER_LEDGERS = {
    "rent", "salaries", "salary", "staff welfare", "electricity charges",
    "fuel expenses", "telephone & internet", "travelling expenses",
    "software subscription", "advertisement", "printing & stationery",
    "insurance", "depreciation", "interest / loan emi", "interest income",
    "professional charges", "repairs & maintenance", "freight & courier",
    "sales", "sales returns", "purchases", "purchase returns", "capital a/c",
    "drawings a/c", "loan liability", "loan a/c", "investments",
    "gst payable", "tds payable", "tds receivable", "pf payable",
    "esi payable", "sundry debtors", "sundry creditors", "cash", "bank / cash",
    "upi / bank", "discount allowed", "discount received", "fixed assets",
    "computers & equipment", "staff advance", "security deposit",
    "provision / accrual", "expenses (check ledger)", "goods", "advance received",
    "cgst input", "sgst input", "cgst output", "sgst output",
    "cgst input (rcm)", "sgst input (rcm)", "gst payable (rcm)",
    "loss on sale of asset", "profit on sale of asset", "partner capital",
    "opening stock", "closing stock", "service income", "commission income",
    # Generic ledger synonyms models naturally produce (live test 2026-12-23);
    # these are ledger vocabulary, never a party name.
    "salary expense", "electricity expense", "accounts receivable",
    "accounts payable", "bank", "hdfc bank", "sbi bank", "office rent",
    "purchases a/c", "interest received", "advance from customer", "cash a/c",
    "accumulated depreciation", "loans & advances (director)", "advance salary",
}
_BANK_TOKENS = {"hdfc", "icici", "sbi", "axis", "kotak", "pnb", "cash", "upi", "bank"}
_GENERIC_TOKENS = {"a", "c", "a/c", "account", "ledger", "expenses", "expense",
                   "income", "charges", "payable", "receivable", "current",
                   "the", "and", "&", "input", "output", "returns", "return"}


def _tokens(text: str) -> List[str]:
    return [w for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if w]


def _grounded_name(name: Optional[str], text: str, master: Optional[set] = None) -> bool:
    """True if every significant token appears in text, or name is master."""
    if not name:
        return True
    low = name.strip().lower()
    if low in _MASTER_LEDGERS or (master and low in {m.lower() for m in master}):
        return True
    text_tokens = set(_tokens(text))
    sig = [w for w in _tokens(name) if w not in _GENERIC_TOKENS and len(w) > 1]
    return bool(sig) and all(w in text_tokens for w in sig)


def _percents_in(text: str) -> List[float]:
    return [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%", text or "")]


def _numbers_in(text: str) -> List[float]:
    out = []
    for x in re.findall(r"\d[\d,]*(?:\.\d+)?", text or ""):
        try:
            out.append(float(x.replace(",", "")))
        except ValueError:
            pass
    return out


def _negated_mentions(text: str, names: List[str]) -> set:
    """Names the sentence explicitly excludes (EN + Hinglish negation)."""
    t = (text or "").lower()
    neg = set()
    both_m = re.search(
        r"\b(?:dono|both)\b[^.,;]*\b(?:chhod\w*|except|excluding|nahi|nahin|na ho|na)\b", t) \
        or re.search(r"\b(?:chhod\w*|except|excluding)\b[^.,;]*\b(?:dono|both)\b", t)
    both_excluded = bool(both_m)
    for name in names:
        base = re.sub(r"\s*\(demo\)\s*", "", name, flags=re.I).strip().lower()
        toks = [base] + [w for w in re.split(r"\W+", base) if len(w) > 2]
        for tok in toks:
            for m in re.finditer(rf"\b{re.escape(tok)}\b", t):
                before = t[max(0, m.start() - 28):m.start()]
                after = t[m.end():m.end() + 24]
                same_clause = both_m is not None and not re.search(
                    r"[,;]", t[min(m.start(), both_m.start()):max(m.end(), both_m.end())])
                if ((both_excluded and same_clause)
                        or re.search(r"\b(not|except|excluding|exclude|without|bina|no|other than|apart from)\s*(?:for\s+)?$", before)
                        or ("other than" in t and m.start() > t.index("other than"))
                        or re.match(r"\s*(?:ko\s+|ke\s+|ka\s+|ki\s+)?(?:chhod|chhodke|chhodkar|nahi|nahin|na ho|alaawa|alawa|alava)\b", after)):
                    neg.add(name)
    return neg


# ------------------------------------------------- operator grounding (r8)
# Existence is not role: every operator the model emits must be the operator
# the sentence actually used. Flips are rejected to the rules fallback.
_OVER_CUES = r"\b(?:over|above|more than|greater than|beyond|zyada|upar|adhik)\b|>"
_UNDER_CUES = r"\b(?:under|below|less than|kam|neeche|nichay)\b|<"
_INCL_OVER = r"at least|minimum|>=|ya barabar|barabar ya zyada|zyada ya barabar|or equal|inclusive|kam se kam"
_INCL_UNDER = r"at most|maximum|up ?to|<=|tak\b|barabar ya kam|kam ya barabar|or equal|inclusive|zyada se zyada"
_ORDINALS = {"second": 2, "dusra": 2, "doosra": 2, "dusri": 2, "doosri": 2, "2nd": 2,
             "third": 3, "teesra": 3, "teesri": 3, "3rd": 3,
             "fourth": 4, "chautha": 4, "4th": 4, "fifth": 5, "paanchva": 5, "5th": 5}
_CAT_WORDS = {"gst": ["gst", "itc"], "tds": ["tds"],
              "receivables": ["receivable", "receivables", "lena", "debtors", "baki"],
              "payables": ["payable", "payables", "dena", "creditors"],
              "exports": ["export", "exports", "rodtep", "ebrc"]}


def _operator_grounding(out: Dict[str, Any], text: str, clients: List[str]) -> None:
    t = (text or "").lower()
    if not t:
        return
    intent = out["intent"]
    # "kam se kam" = at least (over) — its "kam" is not an under cue;
    # "zyada se zyada" = at most (under) — its "zyada" is not an over cue.
    t_op = re.sub(r"\bkam\s+se\s+kam\b", "at least", t)
    t_op = re.sub(r"\bzyada\s+se\s+zyada\b", "at most", t_op)
    # amount operators: direction + inclusivity must match the words used
    has_over_cue = bool(re.search(_OVER_CUES, t_op)) or bool(re.search(_INCL_OVER, t))
    has_under_cue = bool(re.search(_UNDER_CUES, t_op)) or bool(re.search(r"at most|maximum|up ?to|<=", t_op))
    if out.get("amount_over") is not None and not has_over_cue:
        raise LLMUnavailable("validator: operator flip — amount_over emitted but the "
                             "question has no over/zyada wording; refusing")
    if out.get("amount_under") is not None and not has_under_cue:
        raise LLMUnavailable("validator: operator flip — amount_under emitted but the "
                             "question has no under/kam wording; refusing")
    if intent in ("money_query", "ranking", "compare_clients"):
        if has_over_cue and re.search(r"zyada|upar|over|above|more than|at least", t_op) \
                and out.get("amount_over") is None and out.get("amount_under") is not None:
            raise LLMUnavailable("validator: operator flip — question says over/zyada "
                                 "but parser emitted under; refusing")
        if has_under_cue and re.search(r"\bkam\b|neeche|under|below|less than|at most", t_op) \
                and out.get("amount_under") is None and out.get("amount_over") is not None:
            raise LLMUnavailable("validator: operator flip — question says under/kam "
                                 "but parser emitted over; refusing")
    if out.get("amount_over") is not None:
        incl_words = bool(re.search(_INCL_OVER, t))
        if bool(out.get("amount_over_inclusive")) != incl_words and \
                re.search(r"barabar|at least|>=|or equal|inclusive|kam se kam", t):
            raise LLMUnavailable("validator: boundary flip — inclusive wording does not "
                                 "match amount_over_inclusive; refusing")
        if out.get("amount_over_inclusive") and not incl_words:
            raise LLMUnavailable("validator: boundary flip — inclusive over-boundary "
                                 "hallucinated (no barabar/at-least wording); refusing")
    if out.get("amount_under") is not None:
        incl_words = bool(re.search(_INCL_UNDER, t))
        if out.get("amount_under_inclusive") and not incl_words:
            raise LLMUnavailable("validator: boundary flip — inclusive under-boundary "
                                 "hallucinated (no tak/at-most/barabar wording); refusing")
        if re.search(r"barabar|at most|<=|or equal|inclusive|zyada se zyada", t) \
                and not out.get("amount_under_inclusive"):
            raise LLMUnavailable("validator: boundary flip — inclusive wording dropped "
                                 "on amount_under; refusing")
    # critical: hallucinated or negated
    crit_neg = bool(re.search(r"critical\s+(?:nahi|nahin|na ho|na)\b|not\s+critical|"
                              r"non[-\s]?critical|critical\s+ke\s+(?:alawa|alaawa|alava)", t))
    crit_word = bool(re.search(r"\bcritical\b", t))
    if out.get("critical_only") and (crit_neg or not crit_word):
        raise LLMUnavailable("validator: critical_only hallucinated/negated — the "
                             "question does not ask for critical only; refusing")
    if intent in ("money_query", "ranking") and crit_word and not crit_neg \
            and not out.get("critical_only") and not re.search(r"why|draft|chase", t):
        raise LLMUnavailable("validator: critical filter dropped by parser; refusing")
    # category/client excludes must be mentioned AND negated; negations in
    # the sentence must not be silently dropped either
    neg_words = _negated_mentions(t, [w for ws in _CAT_WORDS.values() for w in ws])
    for c in out.get("categories_exclude") or []:
        if not any(w in _tokens(t) for w in _CAT_WORDS[c]):
            raise LLMUnavailable(f"validator: hallucinated exclude — category {c} "
                                 "never mentioned; refusing")
        if not any(w in neg_words for w in _CAT_WORDS[c]):
            raise LLMUnavailable(f"validator: hallucinated exclude — {c} mentioned "
                                 "but not negated in the question; refusing")
    for c, words in _CAT_WORDS.items():
        if any(w in neg_words for w in words) and c not in (out.get("categories_exclude") or []) \
                and intent in ("money_query", "ranking", "compare_clients"):
            raise LLMUnavailable(f"validator: exclusion dropped — question excludes {c} "
                                 "but parser did not; refusing")
    neg_clients = _negated_mentions(t, clients)
    for c in out.get("clients_exclude") or []:
        if c not in neg_clients:
            raise LLMUnavailable(f"validator: hallucinated client exclude — {c} is "
                                 "not negated in the question; refusing")
    # exclusion dropped: "Sharma ko chhodkar baaki sab" answered for all
    # clients under the model label (round 8) — refuse, rules fallback wins.
    dropped_clients = [c for c in neg_clients
                       if c not in (out.get("clients_exclude") or [])]
    if dropped_clients and intent in ("money_query", "ranking", "compare_clients"):
        raise LLMUnavailable("validator: client exclusion dropped — question excludes "
                             + ", ".join(dropped_clients)
                             + " (chhodkar/alaawa) but parser did not; refusing")
    # ranking mode / n / group_by
    if intent == "ranking":
        rk = out["ranking"]
        largest_words = bool(re.search(r"largest|biggest|sabse (?:bada|badi|zyada)|most|top\b", t))
        smallest_words = bool(re.search(r"smallest|least|sabse (?:kam|chhota|chhoti)", t))
        if rk["mode"] == "largest" and smallest_words and not largest_words:
            raise LLMUnavailable("validator: ranking flip — question asks smallest, "
                                 "parser emitted largest; refusing")
        if rk["mode"] == "largest" and not largest_words:
            raise LLMUnavailable("validator: ranking mode largest not asked for; refusing")
        if rk["mode"] == "smallest" and largest_words and not smallest_words:
            raise LLMUnavailable("validator: ranking flip — question asks largest, "
                                 "parser emitted smallest; refusing")
        ords = {v for w, v in _ORDINALS.items() if re.search(rf"\b{w}\b", t)}
        if rk["n"] > 1 and rk["n"] not in ords:
            raise LLMUnavailable(f"validator: ranking n={rk['n']} hallucinated — no "
                                 "matching ordinal in the question; refusing")
        if ords and rk["n"] == 1 and rk["mode"] != "nth":
            raise LLMUnavailable("validator: ordinal dropped — question asks for "
                                 f"#{sorted(ords)[0]}, parser emitted #1; refusing")
        if rk["group_by"] == "client" and not re.search(
                r"by client|per client|client[-\s]?wise|kis client|which client|client ka|client ke|"
                r"har client|each client|every client|sabse bada client|biggest client", t):
            raise LLMUnavailable("validator: ranking group_by=client hallucinated; refusing")
        if rk["group_by"] == "counterparty" and not re.search(
                r"counterparty|party|debtor|who owes|kisne|vendor|customer", t):
            raise LLMUnavailable("validator: ranking group_by=counterparty hallucinated; refusing")
        if rk["group_by"] == "item" and re.search(
                r"by client|per client|client[-\s]?wise|har client|each client|"
                r"every client|sabse bada client|biggest client|largest client", t):
            raise LLMUnavailable("validator: ranking group_by dropped — question asks "
                                 "by client (har client); refusing")
    # date-kind phrases
    kind = out["date_filter"]["kind"]
    older_phrase = bool(re.search(r"older than|purane|purana|din se zyada", t))
    within_phrase = bool(re.search(r"due (?:in|within)|next \d+ (?:days|din)|aaj se \d+ din|"
                                   r"kal tak|parso tak|agle hafte|next week|due this week|"
                                   r"is hafte|due this month|is mahine|agle mahine|"
                                   r"next month|agle mahina", t))
    due_neg = bool(re.search(r"due\s+(?:nahi|nahin|na ho)|nahi\s+hain|not due", t))
    if older_phrase and kind not in ("older_than_days",) and intent in ("money_query", "ranking"):
        raise LLMUnavailable("validator: date-kind flip — 'older than' must be "
                             "older_than_days, not a due window; refusing")
    if kind == "older_than_days" and not older_phrase:
        raise LLMUnavailable("validator: date-kind hallucinated — older_than_days "
                             "without older/purane wording; refusing")
    if due_neg and within_phrase and kind == "due_within_days":
        raise LLMUnavailable("validator: date-kind flip — question negates due "
                             "(nahi hain) but parser emitted due_within; refusing")
    if kind == "not_due_within_days" and not due_neg:
        raise LLMUnavailable("validator: date-kind flip — not_due emitted without "
                             "negation in the question; refusing")
    if kind in ("due_within_days", "due_by_days") and not within_phrase \
            and not re.search(r"\bkal\b|\bparso\b|hafte|week|mahine|month", t):
        raise LLMUnavailable("validator: date window hallucinated — no due-window "
                             "wording in the question; refusing")
    if within_phrase and kind == "none" and intent in ("money_query", "ranking"):
        raise LLMUnavailable("validator: date filter dropped by parser; refusing")
    if kind in ("due_before", "due_after"):
        d = date.fromisoformat(str(out["date_filter"]["date"]))
        months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug",
                  "sep", "oct", "nov", "dec"]
        if str(d.day) not in _tokens(t) or months[d.month - 1] not in t:
            raise LLMUnavailable("validator: due date day/month not grounded in the "
                                 "question; refusing")
        if kind == "due_before" and not re.search(r"before|se pehle|tak\b", t):
            raise LLMUnavailable("validator: due_before without before/pehle wording; refusing")
        if kind == "due_after" and not re.search(r"after|ke baad|se baad", t):
            raise LLMUnavailable("validator: due_after without after/baad wording; refusing")


def validate_copilot_intent(data: Dict[str, Any], clients: List[str],
                            text: str = "", source_amounts: Optional[List[float]] = None,
                            today: Optional[date] = None) -> Dict[str, Any]:
    today = today or date.today()
    intent = str(data.get("intent") or "")
    if intent not in ("money_query", "compare_clients", "ranking", "why_top",
                      "draft_chases", "agent_inbox", "create_entry",
                      "navigate", "cant_answer"):
        raise LLMUnavailable(f"validator: unknown copilot intent {intent!r}")
    out: Dict[str, Any] = {"intent": intent, "unparsed": [
        str(x)[:80] for x in (data.get("unparsed") or []) if str(x).strip()][:5]}
    for key in ("clients_include", "clients_exclude"):
        matched = []
        for name in data.get(key) or []:
            c = _match_client(str(name), clients)
            if c is None:
                raise LLMUnavailable(f"validator: unknown client {name!r} in {key}")
            if c not in matched:
                matched.append(c)
        out[key] = matched
    out["clients_include"] = [c for c in out["clients_include"]
                              if c not in out["clients_exclude"]]
    if text:
        neg_clients = _negated_mentions(text, clients)
        flipped = [c for c in out["clients_include"] if c in neg_clients]
        if flipped:
            raise LLMUnavailable(
                f"validator: exclusion flip — sentence excludes {', '.join(flipped)} "
                "but parser included them; refusing")
        for c in out["clients_include"] + out["clients_exclude"]:
            first = re.sub(r"\s*\(demo\)\s*", "", c, flags=re.I).split()[0].lower()
            if first not in _tokens(text):
                raise LLMUnavailable(f"validator: client {c} not mentioned in the question")
    for key in ("categories_include", "categories_exclude"):
        out[key] = [c for c in (data.get(key) or [])
                    if c in ("gst", "tds", "receivables", "payables", "exports")]
    out["categories_include"] = [c for c in out["categories_include"]
                                 if c not in out["categories_exclude"]]
    if text:
        cat_names = {"gst": ["gst", "itc"], "tds": ["tds"],
                     "receivables": ["receivable", "receivables", "lena", "debtors", "baki"],
                     "payables": ["payable", "payables", "dena", "creditors"],
                     "exports": ["export", "exports", "rodtep", "ebrc"]}
        neg_cats = _negated_mentions(
            text, [w for words in cat_names.values() for w in words])
        for c in out["categories_include"]:
            if any(w in neg_cats for w in cat_names[c]):
                raise LLMUnavailable(
                    f"validator: exclusion flip — sentence excludes {c} but parser included it")
            if not any(w in _tokens(text) for w in cat_names[c]):
                raise LLMUnavailable(f"validator: category {c} not mentioned in the question")
    for key in ("amount_over", "amount_under"):
        v = _num(data.get(key))
        if v is not None and not (0 <= v <= 1_000_000_000):
            raise LLMUnavailable(f"validator: {key} out of sane range")
        if v is not None and source_amounts is not None and \
                not any(abs(v - a) < 0.51 for a in source_amounts):
            raise LLMUnavailable(
                f"validator: {key} {inr(v)} not found in the question — "
                "refusing hallucinated threshold")
        out[key] = v
        out[key + "_inclusive"] = bool(data.get(key + "_inclusive"))
    out["critical_only"] = bool(data.get("critical_only"))
    df = data.get("date_filter") or {}
    kind = str(df.get("kind") or "none")
    if kind not in ("none", "overdue", "not_overdue", "due_within_days",
                    "not_due_within_days", "due_by_days", "due_before", "due_after",
                    "older_than_days"):
        raise LLMUnavailable("validator: unknown date_filter kind")
    days = df.get("days")
    days = int(days) if isinstance(days, (int, float)) and not isinstance(days, bool) else None
    if kind in ("due_within_days", "not_due_within_days", "due_by_days", "older_than_days") \
            and not (days is not None and 0 <= days <= 3650):
        raise LLMUnavailable("validator: date_filter days missing/out of range")
    dstr = df.get("date")
    if kind in ("due_before", "due_after"):
        try:
            date.fromisoformat(str(dstr))
        except (TypeError, ValueError) as exc:
            raise LLMUnavailable("validator: date_filter date not ISO") from exc
    if text and kind != "none":
        t = text.lower()
        if kind in ("overdue", "not_overdue") and "overdue" not in t and "purane" not in t:
            raise LLMUnavailable("validator: overdue filter not mentioned in the question")
        if kind == "not_overdue" and not re.search(r"not\s+overdue|overdue\s+(?:na|nahi|nahin)", t):
            raise LLMUnavailable("validator: 'not overdue' flip — sentence does not negate overdue")
        if kind == "overdue" and re.search(r"not\s+overdue|overdue\s+(?:na ho|nahi|nahin)", t):
            raise LLMUnavailable("validator: overdue flip — sentence negates overdue")
        if kind in ("due_within_days", "not_due_within_days", "due_by_days", "older_than_days"):
            grounded_days = {int(x) for x in re.findall(r"\b(\d{1,3})\s*(?:days|din)\b", t)}
            if re.search(r"\bkal\b", t):
                grounded_days.add(1)
            if "parso" in t:
                grounded_days.add(2)
            if re.search(r"\b(?:week|hafte|hafta)\b", t):
                grounded_days.add(7)
            if re.search(r"\b(?:month|mahine|mahina)\b", t):
                grounded_days.add(30)
            if days not in grounded_days:
                raise LLMUnavailable(
                    f"validator: date window {days} days not grounded in the question")
            if kind == "not_due_within_days" and not re.search(
                    r"nahi|nahin|not due|due nahi", t):
                raise LLMUnavailable("validator: 'not due' flip — sentence does not negate due")
        if kind in ("due_before", "due_after"):
            d = date.fromisoformat(str(dstr))
            if str(d.year) not in t:
                raise LLMUnavailable("validator: due date year not in the question")
    out["date_filter"] = {"kind": kind, "days": days, "date": dstr}
    rk = data.get("ranking") or {}
    mode = str(rk.get("mode") or "largest")
    if mode not in ("largest", "smallest", "nth"):
        raise LLMUnavailable("validator: unknown ranking mode")
    n = rk.get("n") if isinstance(rk.get("n"), int) else 1
    if not (1 <= n <= 50):
        raise LLMUnavailable("validator: ranking n out of range")
    out["ranking"] = {"mode": mode, "n": n,
                      "group_by": rk.get("group_by") if rk.get("group_by")
                      in ("item", "client", "counterparty") else "item"}
    if text and intent == "ranking":
        t = text.lower()
        if mode == "smallest" and not re.search(r"smallest|least|sabse (?:kam|chhota|chhoti)", t):
            raise LLMUnavailable("validator: smallest ranking not asked for")
        if mode == "nth" and n > 1 and not re.search(
                r"second|dusra|doosra|dusri|third|teesra|fourth|\b2nd\b|\b3rd\b", t):
            raise LLMUnavailable("validator: nth ranking not asked for")
    out["navigate_to"] = str(data.get("navigate_to") or "")[:40] or None
    out["cant_reason"] = str(data.get("cant_reason") or "")[:200] or None
    _operator_grounding(out, text, clients)
    return out


_PARTY_STOP = {"diya", "diye", "kiya", "mila", "mile", "neft", "upi", "udhaar",
               "cash", "bank", "gst", "tds", "sales", "purchase", "customer",
               "client", "vendor", "supplier", "party", "advance", "rent"}


# ------------------------------------------------ entry role grounding (r8)
_LEDGER_SEMANTICS = [
    (r"\bbijli\b|electricity|power bill", {"electricity charges"}),
    (r"\bsalary\b|salaries|tankhwah|paghar|wages|payroll", {"salaries", "salary", "staff advance", "advance salary"}),
    (r"\brent\b|kiraya", {"rent"}),
    (r"swiggy|zomato|chai|khana|lunch|dinner|nashta|food", {"staff welfare"}),
    (r"petrol|diesel|\bfuel\b", {"fuel expenses"}),
    (r"internet|broadband|wifi|mobile|phone bill|airtel|jio", {"telephone & internet"}),
    (r"advertis|marketing|\bads?\b", {"advertisement"}),
    (r"stationery|printing", {"printing & stationery"}),
    (r"insurance|premium", {"insurance"}),
    (r"depreciation", {"depreciation", "accumulated depreciation"}),
    (r"freight|courier|transport", {"freight & courier"}),
    (r"professional fee|consult|legal|advocate|audit fee", {"professional charges"}),
    (r"repair|maintenance", {"repairs & maintenance"}),
    (r"software|subscription|saas", {"software subscription"}),
    (r"travel|flight|hotel|taxi|cab\b", {"travelling expenses"}),
    (r"interest\s+(?:received|mila|aaya)|bank interest|fd\s+par\s+interest",
     {"interest income"}),
    (r"service\s+(?:di|diya|diye|provided)|service income", {"sales", "service income"}),
    (r"sales return|credit note", {"sales returns", "sales"}),
    (r"purchase return|debit note", {"purchase returns", "purchases"}),
    (r"drawings|personal use|ghar ke liye", {"drawings a/c"}),
    (r"capital\s+(?:dala|introduced|lagaya)|partner.*capital", {"capital a/c", "partner capital"}),
    (r"loan\s+(?:mila|received|laya)|bank loan", {"loan liability", "loan a/c"}),
    (r"\blaptop\b|computer", {"computers & equipment", "fixed assets"}),
    (r"security deposit", {"security deposit"}),
    (r"gst challan", {"gst payable"}),
]
_MONTHS = {n: i + 1 for i, n in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def _explicit_date(text: str, today: date) -> Optional[date]:
    t = (text or "").lower()
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
                  r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+(20\d{2}))?", t)
    if m:
        try:
            return date(int(m.group(3)) if m.group(3) else today.year,
                        _MONTHS[m.group(2)], int(m.group(1)))
        except ValueError:
            return None
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+"
                  r"(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?", t)
    if m:
        try:
            return date(int(m.group(3)) if m.group(3) else today.year,
                        _MONTHS[m.group(1)], int(m.group(2)))
        except ValueError:
            return None
    m = re.search(r"\b(\d{1,2})[-/](\d{1,2})[-/](20\d{2})\b", t)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    if re.search(r"\byesterday\b", t) or re.search(r"\bkal\b[^.]*\b(?:diya|diye|tha|thi|paid|bheja)\b", t) \
            or re.search(r"\b(?:diya|diye|paid)\b[^.]*\bkal\b", t):
        return today - timedelta(days=1)
    if re.search(r"\baaj\b|\btoday\b", t):
        return today
    if re.search(r"\btomorrow\b", t):
        return today + timedelta(days=1)
    return None


def _amount_near(text: str, keyword_pat: str) -> Optional[float]:
    """Plain-number amount stated next to a role keyword (invoice/discount…)."""
    t = (text or "").lower()
    mult = {"lakh": 100000, "lakhs": 100000, "hazaar": 1000, "hazar": 1000,
            "thousand": 1000, "crore": 10000000, "k": 1000}
    for pat in (keyword_pat + r"[^0-9₹]{0,20}(?:₹|rs\.?)?\s*([\d][\d,]*(?:\.\d+)?)"
                r"\s*(lakh|lakhs|hazaar|hazar|thousand|crore|k)?\b",
                r"(?:₹|rs\.?)?\s*([\d][\d,]*(?:\.\d+)?)\s*"
                r"(lakh|lakhs|hazaar|hazar|thousand|crore|k)?\s*(?:ka|ki|ke)?\s*" + keyword_pat):
        m = re.search(pat, t)
        if m and not t[m.end():m.end() + 2].strip().startswith("%"):
            return float(m.group(1).replace(",", "")) * mult.get((m.group(2) or "").lower(), 1)
    return None


def _entry_semantic_disagreements(out: Dict[str, Any], text: str,
                                  today: date) -> List[str]:
    """Role checks: ledger vs sentence keywords, TDS direction/section,
    amount roles, money-account role, exact date. Any hit caps <75."""
    t = (text or "").lower()
    dis: List[str] = []
    ledger = (out.get("ledger") or "").strip().lower()
    if ledger:
        for pat, expected in _LEDGER_SEMANTICS:
            if re.search(pat, t) and ledger not in expected:
                dis.append(f"ledger: sentence keyword implies "
                           f"{'/'.join(sorted(expected))}, parser chose {out['ledger']}")
                break
    # TDS direction + section grounding
    tds = out.get("tds") or {}
    if tds.get("direction") not in (None, "none"):
        income_cues = bool(re.search(
            r"interest\s+(?:received|mila|aaya)|bank interest|commission\s+(?:mila|received)|"
            r"rent\s+(?:received|mila)|fd\s+par\s+interest|income\s+(?:mila|received)", t))
        payment_cues = bool(re.search(
            r"(?:rent|kiraya|contractor|professional|fees?|salary|commission)\b[^.]*"
            r"\b(?:diya|diye|paid|pay kiya)\b|\bpaid\b[^.]*\btds\b", t))
        if income_cues and tds["direction"] == "payable":
            dis.append("TDS direction: income received (TDS receivable) but parser "
                       "chose payable")
        if payment_cues and not income_cues and tds["direction"] == "receivable":
            dis.append("TDS direction: payment made (TDS payable) but parser "
                       "chose receivable")
    sec_text = re.search(r"\b(194[a-z]?|195|196[a-z]?|197[a-z]?)\b", t)
    sec_slot = re.sub(r"[^0-9a-z]", "", str(tds.get("section") or "").lower())
    if sec_slot and (not sec_text or sec_text.group(1) != sec_slot):
        dis.append(f"TDS section: parser chose {tds.get('section')} but the sentence "
                   f"{'says ' + sec_text.group(1).upper() if sec_text else 'states no section'}")
    if sec_text and tds.get("direction") not in (None, "none") and not sec_slot:
        dis.append(f"TDS section: sentence states {sec_text.group(1).upper()} but "
                   "parser dropped it")
    # amount roles: invoice / received / discount permutation guard
    inv, disc, amt = out.get("invoice_amount"), out.get("discount_amount"), out.get("amount")
    if inv is not None and disc is not None:
        if disc >= inv:
            dis.append(f"amount roles: discount {inr(disc)} is not below invoice {inr(inv)}")
        if amt is not None and amt > inv:
            dis.append(f"amount roles: received {inr(amt)} exceeds invoice {inr(inv)}")
        if amt is not None and abs(inv - disc - amt) > 1:
            dis.append(f"amount roles: invoice {inr(inv)} − discount {inr(disc)} "
                       f"≠ received {inr(amt)}")
    for field, pat, label in (("invoice_amount", r"invoice", "invoice"),
                              ("discount_amount", r"discount", "discount")):
        stated = _amount_near(t, pat)
        if stated is not None and out.get(field) is not None \
                and abs(stated - out[field]) > 0.51:
            dis.append(f"amount roles: {label} stated {inr(stated)} next to "
                       f"“{label}”, parser put {inr(out[field])} there")
    stated_recv = _amount_near(t, r"(?:mile|mila|received|vasool)")
    if stated_recv is not None and amt is not None and inv is not None \
            and abs(stated_recv - amt) > 0.51:
        dis.append(f"amount roles: received stated {inr(stated_recv)}, "
                   f"parser amount is {inr(amt)}")
    # money-account role: named + not the closed one + source bank honoured
    money = (out.get("money_account") or "").lower()
    money_toks = [w for w in _tokens(money) if w in _BANK_TOKENS]
    for tok in money_toks:
        for m in re.finditer(rf"\b{tok}\b", t):
            around = t[max(0, m.start() - 20):m.end() + 24]
            if re.search(r"\bband\b|closed|not working|freeze|frozen", around):
                dis.append(f"money account: {tok.upper()} is described as closed/band "
                           "in the sentence but parser chose it")
    src = re.search(r"\b(hdfc|icici|sbi|axis|kotak|pnb|cash)\s+(?:se|from)\b|"
                    r"\bfrom\s+(hdfc|icici|sbi|axis|kotak|pnb|cash)\b", t)
    if src and money_toks:
        src_tok = src.group(1) or src.group(2)
        if src_tok not in money_toks:
            dis.append(f"money account: sentence says money came from {src_tok.upper()}, "
                       f"parser chose {out.get('money_account')}")
    # exact date grounding (day+month, relative words)
    explicit = _explicit_date(t, today)
    slot_date = out.get("date")
    if explicit is not None:
        if not slot_date:
            dis.append(f"date: sentence states {explicit.isoformat()} but parser "
                       "gave no date (today would be used)")
        elif str(slot_date) != explicit.isoformat():
            dis.append(f"date: sentence states {explicit.isoformat()}, "
                       f"parser chose {slot_date}")
    # GST mode / RCM wording vs slots
    gst = out.get("gst") or {}
    if gst.get("mode") == "plus" and re.search(r"incl|including|samet|sahit|ke saath", t):
        dis.append("GST mode: sentence says inclusive/samet, parser chose plus")
    if gst.get("mode") == "inclusive" and re.search(r"plus|extra|alag|excl", t):
        dis.append("GST mode: sentence says plus/extra, parser chose inclusive")
    if re.search(r"\brcm\b|reverse charge", t) and not gst.get("rcm"):
        dis.append("RCM: sentence says reverse charge, parser dropped the RCM flag")
    return dis


def validate_entry_slots(data: Dict[str, Any], source_amounts: List[float],
                         text: str = "", today: Optional[date] = None,
                         master_ledgers: Optional[set] = None) -> Dict[str, Any]:
    today = today or date.today()
    intent = str(data.get("intent") or "")
    if intent not in ("entry", "multi_entry", "ambiguous", "cant"):
        raise LLMUnavailable(f"validator: unknown entry intent {intent!r}")
    out: Dict[str, Any] = {"intent": intent,
                           "ambiguity": [str(x)[:120] for x in (data.get("ambiguity") or [])][:5]}
    if intent != "entry":
        return out
    vtype = str(data.get("voucher_type") or "")
    if vtype not in ("Payment", "Receipt", "Sales", "Purchase", "Journal",
                     "Contra", "Credit Note", "Debit Note"):
        raise LLMUnavailable(f"validator: unknown voucher_type {vtype!r}")
    out["voucher_type"] = vtype

    def grounded(v: Optional[float], field: str) -> Optional[float]:
        """LLM amounts must appear in the source sentence (no hallucination)."""
        if v is None:
            return None
        if not (0 < v <= 1_000_000_000):
            raise LLMUnavailable(f"validator: {field} out of sane range")
        if source_amounts and not any(abs(v - a) < 0.51 for a in source_amounts):
            raise LLMUnavailable(
                f"validator: {field} {v:g} not found in the sentence — "
                "refusing hallucinated figure")
        return v

    po = data.get("percent_of") or {}
    po_rate, po_base = _num(po.get("rate")), grounded(_num(po.get("base_amount")), "percent_of.base")
    if po_rate is not None and not (0 < po_rate <= 100):
        raise LLMUnavailable("validator: percent_of rate out of range")
    if po_rate is not None and text and not any(abs(po_rate - x) < 0.01 for x in _percents_in(text)):
        raise LLMUnavailable(f"validator: percent {po_rate:g}% not in the sentence")
    out["percent_of"] = {"rate": po_rate, "base_amount": po_base}
    amount = grounded(_num(data.get("amount")), "amount")
    if amount is None and not (po_rate and po_base):
        raise LLMUnavailable("validator: no amount and no percent_of")
    out["amount"] = amount
    for field in ("invoice_amount", "discount_amount", "book_value"):
        out[field] = grounded(_num(data.get(field)), field)
    out["fx_rate"] = _num(data.get("fx_rate"))
    if out["fx_rate"] is not None and text and not any(
            abs(out["fx_rate"] - x) < 0.005 for x in _numbers_in(text)):
        raise LLMUnavailable(
            f"validator: FX rate {out['fx_rate']:g} not stated in the sentence — "
            "refusing hallucinated rate")
    out["currency"] = str(data.get("currency") or "INR").upper()[:3]
    party = str(data.get("party") or "").strip()
    if party.lower() in _PARTY_STOP:
        party = ""
        out["ambiguity"].append("party name looked like a verb/instrument — confirm party")
    out["party"] = party[:80] or None
    out["ledger"] = (str(data.get("ledger") or "").strip()[:80] or None)
    out["contra_ledger"] = (str(data.get("contra_ledger") or "").strip()[:80] or None)
    out["money_account"] = (str(data.get("money_account") or "").strip()[:60] or None)
    if text:
        if out["party"] and not _grounded_name(out["party"], text, master_ledgers):
            raise LLMUnavailable(
                f"validator: party {out['party']!r} not in the sentence or master — "
                "refusing invented party/ledger")
        for field in ("ledger", "contra_ledger"):
            if out[field] and not _grounded_name(out[field], text, master_ledgers):
                raise LLMUnavailable(
                    f"validator: {field} {out[field]!r} not in the sentence or master — "
                    "refusing invented ledger")
        if out["money_account"]:
            bank_toks = [w for w in _tokens(out["money_account"]) if w in _BANK_TOKENS]
            if bank_toks and not any(w in _tokens(text) for w in bank_toks):
                raise LLMUnavailable(
                    f"validator: money account {out['money_account']!r} not named in the sentence")
    dstr = data.get("date")
    if dstr:
        try:
            date.fromisoformat(str(dstr))
        except ValueError:
            dstr = None
            out["ambiguity"].append("date from parser was not a real date — using today, confirm")
    if dstr:
        d = date.fromisoformat(str(dstr))
        if d < today - timedelta(days=730) or d > today + timedelta(days=366):
            raise LLMUnavailable(
                f"validator: date {d.isoformat()} is implausibly old/future — blocked")
        if text and str(d.year) not in text and not re.search(
                r"yesterday|tomorrow|today|aaj|kal|parso|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec",
                text, re.I):
            raise LLMUnavailable(f"validator: date {d.isoformat()} not grounded in the sentence")
    out["date"] = dstr
    gst = data.get("gst") or {}
    rate = _num(gst.get("rate"))
    if rate is not None and rate not in (0, 5, 12, 18, 28):
        raise LLMUnavailable(f"validator: GST rate {rate:g}% is not a standard slab")
    if rate is not None and text and not any(abs(rate - x) < 0.01 for x in _percents_in(text)):
        raise LLMUnavailable(
            f"validator: GST rate {rate:g}% not stated in the sentence — refusing rate swap")
    mode = str(gst.get("mode") or "none")
    if mode not in ("none", "inclusive", "plus"):
        raise LLMUnavailable("validator: unknown gst mode")
    out["gst"] = {"rate": rate, "mode": mode, "rcm": bool(gst.get("rcm"))}
    tds = data.get("tds") or {}
    trate = _num(tds.get("rate"))
    if trate is not None and not (0 < trate <= 30):
        raise LLMUnavailable("validator: TDS rate out of range")
    if trate is not None and text and not any(abs(trate - x) < 0.01 for x in _percents_in(text)):
        raise LLMUnavailable(f"validator: TDS rate {trate:g}% not stated in the sentence")
    direction = str(tds.get("direction") or "none")
    if direction not in ("none", "payable", "receivable"):
        raise LLMUnavailable("validator: unknown tds direction")
    out["tds"] = {"rate": trate, "amount": grounded(_num(tds.get("amount")), "tds.amount"),
                  "section": (str(tds.get("section") or "")[:10] or None),
                  "direction": direction}
    deds = []
    for d in data.get("deductions") or []:
        if isinstance(d, dict) and str(d.get("name") or "").strip():
            amt = grounded(_num(d.get("amount")), "deduction")
            if amt:
                deds.append({"name": str(d["name"]).strip()[:40], "amount": amt})
    out["deductions"] = deds
    # Completeness: every amount in the sentence must be accounted for in a
    # slot role (gross/net/TDS/GST/invoice/discount/deduction/base). A dropped
    # leg or second entry is rejected, never silently drafted around.
    if source_amounts:
        accounted = [v for v in (out.get("amount"), out.get("invoice_amount"),
                                 out.get("discount_amount"), out.get("book_value"),
                                 (out.get("percent_of") or {}).get("base_amount"),
                                 out["tds"].get("amount")) if v]
        accounted += [d["amount"] for d in deds]
        # derived roles that legitimately explain a stated amount
        amt = out.get("amount") or 0
        if out["gst"].get("rate") and amt:
            r = out["gst"]["rate"] / 100
            accounted += [round(amt * (1 + r), 2), round(amt / (1 + r), 2),
                          round(amt * r, 2), round(amt - amt / (1 + r), 2)]
        if out["tds"].get("rate") and amt:
            accounted += [round(amt * out["tds"]["rate"] / 100, 2),
                          round(amt - amt * out["tds"]["rate"] / 100, 2)]
        if deds and amt:
            accounted.append(round(amt - sum(d["amount"] for d in deds), 2))
        if out.get("fx_rate") and amt:
            accounted.append(round(amt * out["fx_rate"], 2))
        unaccounted = [a for a in source_amounts
                       if not any(abs(a - x) < 1.01 for x in accounted)]
        if unaccounted:
            raise LLMUnavailable(
                "validator: amount(s) " + ", ".join(inr(a) for a in unaccounted)
                + " in the sentence are not accounted for in any leg — "
                "possible dropped leg/second entry; refusing")
    out["semantic_disagreements"] = _entry_semantic_disagreements(out, text, today) if text else []
    return out


# ------------------------------------------------------------------ copilot executor
_CAT_FN = {
    "gst": lambda i: "gst" in str(i.get("source")).lower() or "itc" in str(i.get("source_label")).lower(),
    "tds": lambda i: "tds" in str(i.get("source")).lower(),
    "receivables": lambda i: "receivable" in str(i.get("source")).lower(),
    "payables": lambda i: "payable" in str(i.get("source")).lower() or "ap_" in str(i.get("source")).lower(),
    "exports": lambda i: "export" in str(i.get("source")).lower(),
}


def execute_copilot_intent(intent: Dict[str, Any], queue: Dict[str, Any],
                           today: Optional[date] = None) -> Dict[str, Any]:
    """Deterministic execution: filters/ranking over local queue only."""
    today = today or date.today()
    items = list((queue or {}).get("items", []))
    understood: List[str] = []
    inc, exc = intent["clients_include"], intent["clients_exclude"]
    sel = [i for i in items
           if (not inc or i.get("client") in inc) and i.get("client") not in exc]
    if inc:
        understood.append("client = " + ", ".join(inc))
    if exc:
        understood.append("excluding client " + ", ".join(exc))
    if intent["categories_include"]:
        fns = [_CAT_FN[c] for c in intent["categories_include"]]
        sel = [i for i in sel if any(fn(i) for fn in fns)]
        understood.append("category = " + ", ".join(intent["categories_include"]))
    if intent["categories_exclude"]:
        fns = [_CAT_FN[c] for c in intent["categories_exclude"]]
        sel = [i for i in sel if not any(fn(i) for fn in fns)]
        understood.append("excluding " + ", ".join(intent["categories_exclude"]))
    for key, cmp_name in (("amount_over", "over"), ("amount_under", "under")):
        v = intent.get(key)
        if v is not None:
            incl = intent.get(key + "_inclusive")
            if key == "amount_over":
                sel = [i for i in sel if float(i.get("amount_at_stake") or 0) >= v] if incl \
                    else [i for i in sel if float(i.get("amount_at_stake") or 0) > v]
                understood.append(f"amount {'at least' if incl else 'over'} {inr(v)}")
            else:
                sel = [i for i in sel if float(i.get("amount_at_stake") or 0) <= v] if incl \
                    else [i for i in sel if float(i.get("amount_at_stake") or 0) < v]
                understood.append(f"amount {'at most' if incl else 'under'} {inr(v)}")
    if intent["critical_only"]:
        sel = [i for i in sel if str(i.get("priority_bucket")).lower() == "critical"]
        understood.append("critical only")
    df = intent["date_filter"]
    kind, days = df["kind"], df["days"]

    def deadline(i):
        try:
            return date.fromisoformat(str(i.get("deadline"))) if i.get("deadline") else None
        except ValueError:
            return None

    unknown_deadline = 0
    if kind != "none":
        before = len(sel)
        if kind == "overdue":
            sel = [i for i in sel if isinstance(i.get("days_to_deadline"), int)
                   and i["days_to_deadline"] < 0]
            understood.append("overdue only")
        elif kind == "not_overdue":
            sel = [i for i in sel if isinstance(i.get("days_to_deadline"), int)
                   and i["days_to_deadline"] >= 0]
            understood.append("not overdue")
        elif kind in ("due_within_days", "not_due_within_days"):
            within = [i for i in sel if isinstance(i.get("days_to_deadline"), int)
                      and 0 <= i["days_to_deadline"] <= days]
            if kind == "due_within_days":
                sel = within
                understood.append(f"due within {days} day{'s' if days != 1 else ''}")
            else:
                sel = [i for i in sel if isinstance(i.get("days_to_deadline"), int)
                       and not (0 <= i["days_to_deadline"] <= days)]
                understood.append(f"not due within {days} days")
        elif kind == "due_by_days":
            sel = [i for i in sel if isinstance(i.get("days_to_deadline"), int)
                   and i["days_to_deadline"] <= days]
            understood.append(f"due within {days} day{'s' if days != 1 else ''} or overdue")
        elif kind == "older_than_days":
            sel = [i for i in sel if isinstance(i.get("days_to_deadline"), int)
                   and i["days_to_deadline"] < -days]
            understood.append(f"overdue by more than {days} days")
        elif kind in ("due_before", "due_after"):
            cut = date.fromisoformat(df["date"])
            sel = [i for i in sel if deadline(i) is not None
                   and (deadline(i) < cut if kind == "due_before" else deadline(i) > cut)]
            understood.append(f"due {'before' if kind == 'due_before' else 'after'} {cut.isoformat()}")
        unknown_deadline = before - len([i for i in items if isinstance(i.get("days_to_deadline"), int)]) \
            if False else len([i for i in sel if not isinstance(i.get("days_to_deadline"), int)])
    scope = (" + ".join(inc) if len(inc) >= 2 else f"{inc[0]} only" if inc
             else "all clients except " + ", ".join(exc) if exc else "all clients")
    rows = [{"client": i.get("client"), "counterparty": i.get("counterparty"),
             "amount": i.get("amount_at_stake"), "bucket": i.get("priority_bucket"),
             "score": i.get("priority_score"), "source": i.get("source_label"),
             "reference": i.get("reference"), "route": "#/stuck-money"}
            for i in sel[:8]]
    total = sum(float(i.get("amount_at_stake") or 0) for i in sel)
    crit = [i for i in sel if str(i.get("priority_bucket")).lower() == "critical"]
    suffix = (" Understood: " + "; ".join(understood) + "." if understood else "")
    if intent.get("unparsed"):
        suffix += " Not understood, so not applied: " + ", ".join(intent["unparsed"]) + "."

    if intent["intent"] == "compare_clients":
        pair = inc[:2]
        if len(pair) < 2:
            raise LLMUnavailable("validator: compare needs two clients")
        bits, totals = [], {}
        for c in pair:
            csel = [i for i in sel if i.get("client") == c] or \
                   [i for i in items if i.get("client") == c]
            # recompute with same non-client filters already in sel when possible
            csel = [i for i in sel if i.get("client") == c]
            totals[c] = sum(float(i.get("amount_at_stake") or 0) for i in csel)
            bits.append(f"{c}: {_plural(len(csel), 'item')}, {inr(totals[c])} at stake")
        bigger = max(pair, key=lambda c: totals[c])
        return {"intent": "compare_clients",
                "answer": "Side by side — " + " | ".join(bits)
                          + f". {bigger} has {inr(abs(totals[pair[0]] - totals[pair[1]]))} more at stake." + suffix,
                "route": "#/stuck-money", "rows": rows, "scope": scope,
                "understood": understood}
    if intent["intent"] == "ranking":
        rk = intent["ranking"]
        if rk["group_by"] in ("client", "counterparty"):
            groups: Dict[str, float] = {}
            for i in sel:
                k = str(i.get("client") if rk["group_by"] == "client" else i.get("counterparty"))
                groups[k] = groups.get(k, 0) + float(i.get("amount_at_stake") or 0)
            ranked = sorted(groups.items(), key=lambda x: x[1],
                            reverse=(rk["mode"] != "smallest"))
            if not ranked or rk["n"] > len(ranked):
                return {"intent": "ranking", "answer": f"No #{rk['n']} in that scope ({scope})." + suffix,
                        "route": "#/stuck-money", "rows": rows, "scope": scope,
                        "understood": understood}
            name, amt = ranked[rk["n"] - 1]
            label = {"largest": "Largest", "smallest": "Smallest"}.get(
                rk["mode"], f"#{rk['n']} largest")
            return {"intent": "ranking",
                    "answer": f"{label} by amount ({scope}): {name} — {inr(amt)} at stake." + suffix,
                    "route": "#/stuck-money", "rows": rows, "scope": scope,
                    "understood": understood}
        ranked = sorted(sel, key=lambda i: float(i.get("amount_at_stake") or 0),
                        reverse=(rk["mode"] != "smallest"))
        if not ranked or rk["n"] > len(ranked):
            return {"intent": "ranking", "answer": f"No #{rk['n']} item in that scope ({scope})." + suffix,
                    "route": "#/stuck-money", "rows": rows, "scope": scope,
                    "understood": understood}
        top = ranked[rk["n"] - 1]
        label = {"largest": "Biggest item", "smallest": "Smallest item"}.get(
            rk["mode"], f"#{rk['n']} largest item")
        return {"intent": "ranking",
                "answer": f"{label} ({scope}): {top.get('counterparty')} ({top.get('client')}) — "
                          f"{inr(top.get('amount_at_stake'))}, {top.get('source_label')}, "
                          f"{top.get('reference')}." + suffix,
                "route": "#/stuck-money",
                "rows": [{"client": top.get("client"), "counterparty": top.get("counterparty"),
                          "amount": top.get("amount_at_stake"), "bucket": top.get("priority_bucket"),
                          "score": top.get("priority_score"), "source": top.get("source_label"),
                          "reference": top.get("reference"), "route": "#/stuck-money"}],
                "scope": scope, "understood": understood}
    if intent["intent"] == "why_top":
        if not sel:
            return {"intent": "why_top", "answer": f"Nothing matches ({scope})." + suffix,
                    "route": "#/stuck-money", "rows": [], "scope": scope,
                    "understood": understood}
        top = max(sel, key=lambda i: float(i.get("priority_score") or 0))
        days = top.get("days_to_deadline")
        when = (f"{abs(days)} days past its deadline" if isinstance(days, int) and days < 0
                else f"due in {days} days" if isinstance(days, int) else "with no deadline set")
        return {"intent": "why_top",
                "answer": f"Top by priority score ({scope}): {top.get('counterparty')} "
                          f"({top.get('client')}), {inr(top.get('amount_at_stake'))}, {when}. "
                          f"Score {inr(top.get('priority_score'))} = amount × urgency. "
                          f"Reason on record: {top.get('reason') or top.get('source_label')}." + suffix,
                "route": "#/stuck-money", "rows": rows[:1], "scope": scope,
                "understood": understood}
    # money_query / draft_chases / agent_inbox share the filtered summary
    start = ""
    if sel:
        top = max(sel, key=lambda i: float(i.get("priority_score") or 0))
        start = f" Start with {top.get('counterparty')} — {inr(top.get('amount_at_stake'))}."
    ans = (f"{_plural(len(sel), 'open item')} ({scope}), {inr(total)} at stake, "
           f"{_plural(len(crit), 'critical item')}." + start) if sel else \
          f"Nothing matches ({scope}) with those filters."
    if intent["intent"] == "draft_chases":
        ans += " Chase drafts are in the Agent inbox for approval — TallyBridge sends nothing."
    return {"intent": intent["intent"], "answer": ans + suffix,
            "route": "#/agent-inbox" if intent["intent"] in ("draft_chases", "agent_inbox")
                     else "#/stuck-money",
            "rows": rows, "scope": scope, "understood": understood}


# ------------------------------------------------------------------ voucher builder
def build_voucher_from_slots(slots: Dict[str, Any], text: str, client: str = "",
                             today: Optional[date] = None) -> Dict[str, Any]:
    """Deterministic voucher construction from validated LLM slots.

    All tax/TDS/percent arithmetic is recomputed here; slot amounts were
    already grounded against the source sentence by the validator.
    """
    today = today or date.today()
    reasons: List[str] = []
    flags: List[str] = list(slots.get("ambiguity") or [])

    def refuse(error: str, conf: int = 40, **kw):
        return {"ok": False, "error": error, "confidence": conf,
                "reasons": kw.pop("reasons", [error]),
                "flags": kw.pop("flags", ["Nothing was drafted."]), **kw}

    if slots["intent"] == "multi_entry":
        return refuse("That looks like more than one entry in a line — I will not drop "
                      "any of them. Send them one at a time.",
                      needs_split=True,
                      flags=["Multi-entry line refused — split it, nothing was drafted."])
    if slots["intent"] in ("ambiguous", "cant"):
        return refuse("I could not draft that safely — " +
                      ("; ".join(flags) if flags else "the entry is ambiguous") +
                      ". Add the party, amount and account, e.g. “Paid rent 45000 from HDFC”.",
                      conf=45, needs_clarification=True)
    if slots["currency"] not in ("INR", "RS", "") and not slots.get("fx_rate"):
        return refuse(f"That amount is in {slots['currency']} — I will not book it as rupees. "
                      "Add the exchange rate (e.g. “12000 USD @ 83.50”) or the INR amount.",
                      conf=45, needs_clarification=True,
                      flags=["Foreign currency without FX rate — blocked, nothing booked as ₹."])
    amount = slots.get("amount")
    po = slots.get("percent_of") or {}
    if po.get("rate") and po.get("base_amount"):
        computed = round(po["base_amount"] * po["rate"] / 100, 2)
        reasons.append(f"Percent-of-base recomputed locally: {po['rate']:g}% of "
                       f"{inr(po['base_amount'])} = {inr(computed)}.")
        if amount is not None and abs(amount - computed) > 0.51:
            flags.append(f"Parser amount {inr(amount)} disagreed with {po['rate']:g}% of base — "
                         f"using recomputed {inr(computed)}.")
        amount = computed
    if slots.get("fx_rate") and slots["currency"] not in ("INR", "RS", ""):
        reasons.append(f"FX converted locally: {amount:g} {slots['currency']} × "
                       f"{slots['fx_rate']:g} = {inr(amount * slots['fx_rate'])}.")
        amount = round(amount * slots["fx_rate"], 2)
    if not amount or amount <= 0:
        return refuse("No usable amount in that entry — nothing was drafted.")

    vtype = slots["voucher_type"]
    party = slots.get("party") or ""
    ledger = slots.get("ledger") or ""
    money = slots.get("money_account") or "Bank / Cash"
    if money == "Bank / Cash" and vtype in ("Payment", "Receipt", "Contra"):
        flags.append("Money account not named — check Bank/Cash before posting.")
    when = date.fromisoformat(slots["date"]) if slots.get("date") else today
    gst, tds = slots["gst"], slots["tds"]

    def entry(name: str, amt: float) -> Dict[str, Any]:
        return {"ledger": name, "raw_ledger_name": name, "amount": round(amt, 2)}

    def gst_split() -> Tuple[float, float, float]:
        r = (gst["rate"] or 0) / 100
        if gst["mode"] == "plus":
            return amount, amount * r, amount * (1 + r)
        base = amount / (1 + r)
        return base, amount - base, amount

    entries: List[Dict[str, Any]] = []
    blocked_reason = ""
    deds = slots.get("deductions") or []
    if deds:  # salary breakup: book every named deduction or block
        total_ded = sum(d["amount"] for d in deds)
        if total_ded >= amount:
            return refuse("Deductions meet or exceed the gross amount — check the breakup; "
                          "nothing was drafted.", conf=45, needs_clarification=True)
        entries = [entry(ledger or "Salaries", -amount)]
        for d in deds:
            name = d["name"].upper()
            led = ("PF Payable" if name in ("PF", "EPF") else
                   "ESI Payable" if name in ("ESI", "ESIC") else
                   "TDS Payable" if name == "TDS" else f"{d['name']} Payable")
            entries.append(entry(led, d["amount"]))
        entries.append(entry(money, amount - total_ded))
        reasons.append(f"Gross {inr(amount)}, deductions "
                       + ", ".join(f"{d['name']} {inr(d['amount'])}" for d in deds)
                       + f", net paid {inr(amount - total_ded)} — all recomputed locally.")
        vtype = "Payment"
    elif tds["direction"] != "none" and (tds["rate"] or tds["amount"]):
        tds_amt = round(amount * tds["rate"] / 100, 2) if tds["rate"] else tds["amount"]
        if tds["rate"] and tds["amount"] and abs(tds_amt - tds["amount"]) > 1:
            flags.append(f"TDS stated {inr(tds['amount'])} vs {tds['rate']:g}% = {inr(tds_amt)} "
                         "— using the rate computation; confirm.")
        if not tds_amt or tds_amt >= amount:
            return refuse("TDS leg does not fit the gross amount — nothing drafted gross.",
                          conf=45, needs_clarification=True)
        sec = f" u/s {tds['section']}" if tds.get("section") else ""
        if tds["direction"] == "payable":
            expense = ledger or "Expenses (check ledger)"
            entries = [entry(expense, -amount), entry("TDS Payable", tds_amt),
                       entry(money, amount - tds_amt)]
            reasons.append(f"{expense} {inr(amount)} gross, TDS payable{sec} {inr(tds_amt)}"
                           f" ({tds['rate']:g}% recomputed), net paid {inr(amount - tds_amt)}."
                           if tds["rate"] else
                           f"{expense} {inr(amount)} gross, TDS payable{sec} {inr(tds_amt)}, "
                           f"net paid {inr(amount - tds_amt)}.")
            flags.append("Deposit the TDS by challan and file the TDS return — this draft only books the payable.")
            vtype = "Payment"
        else:  # receivable: interest/income received net of TDS
            income = ledger or "Interest Income"
            entries = [entry(money, -(amount - tds_amt)), entry("TDS Receivable", -tds_amt),
                       entry(income, amount)]
            reasons.append(f"{income} {inr(amount)} gross, TDS receivable{sec} {inr(tds_amt)}, "
                           f"net received {inr(amount - tds_amt)}.")
            vtype = "Receipt"
    elif gst["rcm"]:
        if not gst["rate"]:
            return refuse("RCM mentioned without a GST rate — add it (e.g. “freight 8500 GST 5% RCM”); "
                          "nothing drafted.", conf=45, needs_clarification=True)
        base, tax, _gross = gst_split()
        expense = ledger or "Expenses (check ledger)"
        entries = [entry(expense, -base), entry("CGST Input (RCM)", -tax / 2),
                   entry("SGST Input (RCM)", -tax / 2),
                   entry(party or "Sundry Creditors", base),
                   entry("GST Payable (RCM)", tax)]
        reasons.append(f"Reverse charge: {expense} {inr(base)}, RCM GST {gst['rate']:g}% "
                       f"{inr(tax)} payable by you, ITC claimed — recomputed locally.")
        flags.append("RCM: raise self-invoice, pay GST in cash via challan, then claim ITC in GSTR-3B.")
        vtype = "Purchase"
    elif vtype in ("Sales", "Credit Note") and gst["rate"]:
        base, tax, gross = gst_split()
        credit = vtype == "Credit Note"
        sales_led = "Sales Returns" if credit else (ledger or "Sales")
        entries = [entry(party or "Sundry Debtors", gross if credit else -gross),
                   entry(sales_led, -base if credit else base),
                   entry("CGST Output", -tax / 2 if credit else tax / 2),
                   entry("SGST Output", -tax / 2 if credit else tax / 2)]
        reasons.append(f"GST {gst['rate']:g}% {'added on top (plus)' if gst['mode'] == 'plus' else 'treated as included'}: "
                       f"taxable {inr(base)}, CGST+SGST {inr(tax)}, total {inr(gross)} — recomputed locally.")
    elif vtype in ("Purchase", "Debit Note") and gst["rate"]:
        base, tax, gross = gst_split()
        sign = -1 if vtype == "Debit Note" else 1
        debit_led = "Purchase Returns" if vtype == "Debit Note" else (ledger or "Purchases")
        entries = [entry(debit_led, -sign * base), entry("CGST Input", -sign * tax / 2),
                   entry("SGST Input", -sign * tax / 2),
                   entry(party or "Sundry Creditors", sign * gross)]
        reasons.append(f"GST {gst['rate']:g}% {'added on top (plus)' if gst['mode'] == 'plus' else 'treated as included'}: "
                       f"taxable {inr(base)}, ITC {inr(tax)} — verify in GSTR-2B.")
    elif slots.get("invoice_amount") and slots.get("discount_amount") is not None:
        inv, disc = slots["invoice_amount"], slots["discount_amount"]
        if abs(inv - disc - amount) > 1:
            flags.append(f"Invoice {inr(inv)} − discount {inr(disc)} ≠ received {inr(amount)} — confirm.")
        entries = [entry(money, -amount), entry("Discount Allowed", -disc),
                   entry(party or "Sundry Debtors", inv)]
        reasons.append(f"Receipt {inr(amount)} + discount {inr(disc)} settles invoice {inr(inv)}.")
        vtype = "Receipt"
    elif slots.get("book_value") and vtype == "Sales":
        bv = slots["book_value"]
        entries = [entry(money if money != "Bank / Cash" else (party or "Sundry Debtors"), -amount)]
        if bv > amount:
            entries.append(entry("Loss on Sale of Asset", -(bv - amount)))
        elif amount > bv:
            entries.append(entry("Profit on Sale of Asset", amount - bv))
        entries.append(entry(ledger or "Fixed Assets", bv))
        reasons.append(f"Asset sold {inr(amount)}, book value {inr(bv)} — "
                       f"{'loss' if bv > amount else 'profit'} {inr(abs(bv - amount))} booked.")
        vtype = "Receipt"
    else:
        main = ledger or party or "Expenses (check ledger)"
        if vtype == "Payment":
            entries = [entry(main, -amount), entry(money, amount)]
        elif vtype == "Receipt":
            entries = [entry(money, -amount), entry(main, amount)]
        elif vtype == "Sales":
            entries = [entry(party or "Sundry Debtors", -amount), entry(ledger or "Sales", amount)]
        elif vtype == "Purchase":
            entries = [entry(ledger or "Purchases", -amount),
                       entry(party or "Sundry Creditors", amount)]
        elif vtype == "Credit Note":
            entries = [entry("Sales Returns", -amount), entry(party or "Sundry Debtors", amount)]
            flags.append("Credit note GST rate not stated — add GST reversal if the original sale had GST.")
        elif vtype == "Debit Note":
            entries = [entry(party or "Sundry Creditors", -amount), entry("Purchase Returns", amount)]
            flags.append("Debit note GST rate not stated — reverse ITC if it was claimed.")
        elif vtype == "Contra":
            entries = [entry(party or ledger or "Cash", -amount), entry(money, amount)]
        else:  # Journal
            entries = [entry(main, -amount),
                       entry(slots.get("contra_ledger") or "Provision / Accrual", amount)]
            flags.append("Journal has no money movement — confirm the contra ledger.")
    if not party and vtype in ("Sales", "Purchase", "Receipt", "Credit Note", "Debit Note"):
        flags.append("Party not named — add the customer/vendor ledger before posting.")
    total = round(sum(e["amount"] for e in entries), 2)
    if abs(total) > 0.01:
        return refuse("Draft did not balance after local recomputation — nothing drafted.",
                      conf=40, reasons=[f"Legs summed to {inr(total)}, not zero."])
    # Confidence from validation signals — never a flat number. LLM drafts
    # stay bulk-ineligible until a live model passes the held-out test.
    conf = 80
    basis = [f"voucher type read as {vtype}", "every amount grounded + accounted for",
             "tax/legs recomputed locally"]
    if party:
        conf += 4
        basis.append(f"party grounded in sentence: {party}")
    if ledger:
        conf += 3
        basis.append(f"ledger grounded/master: {ledger}")
    if money != "Bank / Cash":
        conf += 3
        basis.append(f"money account named: {money}")
    if deds or tds["direction"] != "none" or gst["rate"]:
        conf += 2
        basis.append("compound legs present and recomputed")
    semantic = slots.get("semantic_disagreements") or []
    if semantic:
        flags.extend("Semantic disagreement — " + d + "." for d in semantic)
    conf -= 4 * len(flags)
    if semantic:
        conf = min(conf, 70)
        basis.append("capped below 75: semantic disagreement with the sentence "
                     "(ledger/TDS/amount-role/money/date)")
    if flags:
        basis.append(f"−{4 * len(flags)} for {len(flags)} item(s) to check")
    if any("not named" in f for f in flags):
        conf = min(conf, 72)
    if blocked_reason:
        conf = min(conf, 68)
    conf = max(40, min(conf, 92))
    posting_blocked = conf < 75 or bool(blocked_reason)
    if posting_blocked:
        flags.append(f"Confidence {conf}% is below the 75% review gate — posting is blocked until you review.")
    voucher = {
        "voucher_type": vtype, "date": when.strftime("%Y%m%d"),
        "party_ledger": party or ledger or entries[0]["ledger"],
        "narration": text[:180], "reference": "AI-NL", "entries": entries,
        "client": client or "", "source": "natural-language",
        "ai_confidence": conf, "ai_confidence_basis": basis,
        "bulk_eligible": False,
        "ai_reasons": reasons, "ai_flags": flags,
        "posting_blocked": posting_blocked,
    }
    return {"ok": True, "voucher": voucher, "confidence": conf,
            "bulk_eligible": False,
            "confidence_basis": basis, "reasons": reasons, "flags": flags,
            "balanced": True, "needs_review": posting_blocked or bool(flags),
            "posting_blocked": posting_blocked}
