#!/usr/bin/env python3
"""
Tally AI Web Server
Zero-dependency, multi-threaded HTTP server powering the frontend.
Provides REST APIs for document upload, AI parsing, review staging, and Tally voucher ingestion.
"""

import base64
import hashlib
import hmac
from html import escape as escape_html
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import HTTPServer, BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import threading
import time
import traceback
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, urlopen
import webbrowser

# Resolve bundle root (supports both source execution and PyInstaller frozen binary)
IS_FROZEN = getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
WORKSPACE_ROOT = Path(sys._MEIPASS) if IS_FROZEN else Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from ai_parser import UniversalAIParser
from gst_compliance import (
    audit_vouchers_compliance,
    parse_gstr2b_file,
    parse_purchase_register_file,
    reconcile_gstr2b,
    validate_gstin,
    vouchers_to_purchase_register,
)
from ledger_rules import add_rule, apply_rules_to_vouchers, delete_rule, load_rules
from mis_analytics import compute_mis_analytics
from mock_tally_server import MockTallyServer, install_in_process_mock, reset_mock_state, _mock_masters
from statutory_tools import (
    TDS_SECTIONS,
    apply_tds_to_voucher,
    build_whatsapp_link,
    check_eway_bill_readiness,
    detect_tds_candidates,
    generate_eway_bill_json,
)
from pipeline import (
    adjust_edu_mode_date,
    ensure_masters_exist,
    infer_parent_group,
    normalize_date,
    resolve_ledger_name,
    validate_voucher_balance,
    SUPPORTED_EXTENSIONS,
)
from tally_client import TallyClient
from posting_checks import valid_date, money
from workspace_state import (DEMO_WORKSPACE_ID, atomic_write_text, bind_workspace,
                             current_workspace_dir, current_workspace_id, migrate_legacy_state,
                             file_lock, mock_enabled, reset_workspace, sanitise_workspace_id,
                             set_mock_enabled, workspace_dir)
from voucher_selection import (RegistryCorrupt, company_registry_path, eligibility_reasons,
                               fingerprint as voucher_fingerprint, load_completed_registry,
                               record_completed, voucher_amount)
from datetime import datetime, timezone
from ai_native import (add_extract_proposal, ai_mode_label, build_agent_inbox,
                       copilot_answer, decide_action, learn_rule, load_ai_state,
                       morning_brief, parse_nl_entry, reset_ai_state,
                       reset_decisions, save_ai_state, unlearn_rule)
from intake_gate import accept_intake, evaluate_intake, load_state as load_intake_state, public_result
from stuck_money import evaluate_stuck_money, queue_to_csv, update_item_status
from ecosystem_phase2 import (
    add_timeline_event, commit_import, contacts_to_csv, delete_contact,
    followup_list, followups_to_csv, list_contacts, list_timeline,
    load_phase2_demo, parse_import, phase2_queue, reset_state,
    save_contact, timeline_to_csv,
)
from ecosystem_phase2 import parse_date as _phase2_parse_date
from gst_close import (
    commit_import as phase3_commit_import,
    dataset_from_phase2, evaluate_dataset as phase3_evaluate_dataset,
    evaluate_stored as phase3_evaluate_stored,
    export_pack as phase3_export_pack,
    list_workspaces as phase3_list_workspaces,
    load_demo as phase3_load_demo, preview_import as phase3_preview_import,
    record_decision as phase3_record_decision,
    reset_state as phase3_reset_state,
    update_checklist as phase3_update_checklist,
)
from income_tax import (
    commit_import as phase4_commit_import,
    dataset_from_phase2 as phase4_dataset_from_phase2,
    evaluate_dataset as phase4_evaluate_dataset,
    evaluate_stored as phase4_evaluate_stored,
    export_pack as phase4_export_pack,
    list_workspaces as phase4_list_workspaces,
    load_demo as phase4_load_demo,
    parse_csv_import as phase4_parse_csv,
    preview_import as phase4_preview_import,
    record_action as phase4_record_action,
    reset_state as phase4_reset_state,
)
from close_audit import (
    commit_import as phase5_commit_import,
    evaluate_dataset as phase5_evaluate_dataset,
    evaluate_stored as phase5_evaluate_stored,
    export_pack as phase5_export_pack,
    list_workspaces as phase5_list_workspaces,
    load_demo as phase5_load_demo,
    parse_csv_import as phase5_parse_csv,
    preview_import as phase5_preview_import,
    record_action as phase5_record_action,
    reset_state as phase5_reset_state,
)
from export_desk import (
    commit_import as phase6_commit_import,
    evaluate_dataset as phase6_evaluate_dataset,
    evaluate_stored as phase6_evaluate_stored,
    export_pack as phase6_export_pack,
    list_workspaces as phase6_list_workspaces,
    load_demo as phase6_load_demo,
    parse_csv_import as phase6_parse_csv,
    preview_import as phase6_preview_import,
    record_action as phase6_record_action,
    reset_state as phase6_reset_state,
)

try:
    from dotenv import load_dotenv
    load_dotenv(WORKSPACE_ROOT / ".env")
except Exception:
    pass

if IS_FROZEN:
    _app_data_base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir())
    UPLOAD_DIR = _app_data_base / "TallyBridgeAI" / "uploads"
else:
    UPLOAD_DIR = WORKSPACE_ROOT / ".web_uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
SAMPLE_DIR = WORKSPACE_ROOT / "sample_data"

# Global state for server
_tally_host: str = "http://127.0.0.1"
_tally_port: int = 9000

# Per-workspace state: <UPLOAD_DIR>/workspaces/<workspace_id>/...
# The workspace is the isolation unit; several users may share one.
WORKSPACES_BASE = Path(os.environ.get("TALLYBRIDGE_WORKSPACES_DIR")
                       or (UPLOAD_DIR / "workspaces"))
_REGISTRY_PATH = WORKSPACES_BASE / "registry.json"
_REGISTRY_LOCK = threading.RLock()
_WS_LOCKS: Dict[str, threading.RLock] = {}
_WS_LOCKS_GUARD = threading.Lock()


def _workspace_lock(ws_id: str) -> threading.RLock:
    with _WS_LOCKS_GUARD:
        return _WS_LOCKS.setdefault(ws_id, threading.RLock())


def _init_tally_mode():
    """Install the demo interceptor once; it only fires inside the demo
    workspace (see workspace_state.mock_enabled), never for real users."""
    install_in_process_mock()


_init_tally_mode()


def _ws_settings() -> Dict[str, Any]:
    ws = current_workspace_dir()
    if ws is None:
        return {}
    try:
        data = json.loads((ws / "settings.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_ws_settings(**updates) -> Dict[str, Any]:
    ws = current_workspace_dir()
    cfg = _ws_settings()
    cfg.update(updates)
    if ws is not None:
        try:
            atomic_write_text(ws / "settings.json", json.dumps(cfg, indent=2))
        except Exception:
            pass
    return cfg


def _selected_company() -> Optional[str]:
    return _ws_settings().get("selected_company") or None


def _is_mock() -> bool:
    return mock_enabled()


def get_tally_client(company: Optional[str] = None) -> TallyClient:
    target_company = company if company is not None else _selected_company()
    if _is_demo_workspace():
        target_company = "Demo company"
    # Hosted fail-closed at the client factory: every Tally read/write
    # path (parse, batch, reconcile, analytics, create ledger, push)
    # inherits the admin-bound company ACL. Demo and local mode exempt.
    ws_id = current_workspace_id() or ""
    if ws_id and not _is_demo_workspace(ws_id) and not getattr(_REQ, "local_mode", False):
        if not target_company or target_company not in (_workspace_companies_acl() or []):
            raise PermissionError(
                "No company is registered to this workspace yet. "
                "Register it yourself in Connect Tally, then retry.")
    return TallyClient(host=_tally_host, port=_tally_port, company=target_company)



# --- Deployment mode, admin role, company ACL ---------------------------
# FAIL-CLOSED BY DEFAULT (critic round 1, 2026-12-30): hosted protections
# (company ACL, platform credits/consent enforcement, demo off, Secure
# cookies) apply UNLESS local single-user mode is explicitly opted into
# with TALLYBRIDGE_LOCAL=1 (legacy alias TALLYBRIDGE_LOCAL_MODE=1) — set
# by the local launchers (app.py on loopback, start.sh/start.bat), never
# inferred from a loopback bind/peer. A hosted deploy that forgets
# TALLYBRIDGE_HOSTED=1, or sits behind a same-host reverse proxy, must
# not silently become a local-admin install. TALLYBRIDGE_HOSTED=1 always
# wins over the local flags, and forwarded/proxy headers always disable
# local mode.
def _env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")

def _is_demo_workspace(ws_id=None) -> bool:
    """Exact demo check: the reserved demo workspace or a per-visitor
    demo-<id> workspace. A real workspace merely starting with the
    letters d-e-m-o (e.g. "democracy") is NOT demo and gets full ACL."""
    ws = str(ws_id if ws_id is not None else (current_workspace_id() or "")).strip().lower()
    if ws == DEMO_WORKSPACE_ID:
        return True
    return (ws.startswith("demo-") and len(ws) > 5
            and sanitise_workspace_id(ws) == ws)


def _cloud_admin_enabled(provider=None) -> bool:
    """Administrator enablement for cloud egress to a SPECIFIC provider.

    Consent is provider-bound: TALLYBRIDGE_GEMINI_CONSENT enables Gemini
    only and must never authorise document egress to the OpenAI/OpenRouter
    host ai_parser actually posts to (the previous inverted-consent bug).
    TALLYBRIDGE_CLOUD_CONSENT is the explicit generic admin enablement.
    With no provider given, the actual document-cloud target is used.
    Session consent alone never enables egress."""
    if provider is None:
        provider = _cloud_document_target()[0]
    return (_env_flag(f"TALLYBRIDGE_{str(provider).upper()}_CONSENT")
            or _env_flag("TALLYBRIDGE_CLOUD_CONSENT"))


def _consent_true(value) -> bool:
    """Strict consent: only an explicit true counts. The string
    "false"/"no" must never read as consent."""
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1")
    return value == 1 and not isinstance(value, bool)


def _strict_bool(value, default=False) -> bool:
    """JSON flags: the string "false" must never read as true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "yes", "1"):
            return True
        if v in ("false", "no", "0", ""):
            return False
        return default
    if value is None:
        return default
    return bool(value) if isinstance(value, (int, float)) else default


_LOCAL_ENGINES = {"local", "baidu", "rapidocr", "offline"}
_CLOUD_ENGINES = {"cloud", "llm"}


def _resolve_processing_engine(requested, cloud_consent, is_demo):
    """Return (engine, error). Fail closed: demo never cloud; cloud
    needs admin enablement AND session consent; auto/unknown = local,
    never auto-cloud."""
    eng = str(requested or "auto").strip().lower()
    if eng in _CLOUD_ENGINES:
        if is_demo:
            return None, "Cloud processing is not available in the demo. Use Local."
        if not _cloud_admin_enabled():
            return None, ("Cloud processing is not enabled by your administrator, "
                          "so nothing was sent. Use Local, or ask your administrator "
                          "to enable Cloud AI.")
        if not cloud_consent:
            return None, ("Cloud processing needs your consent first. Tick the "
                          "Cloud AI consent box, or switch to Local.")
        return "cloud", None
    if eng in _LOCAL_ENGINES or eng in ("auto", ""):
        return "local", None
    return None, "Unknown processing option. Choose Local or Cloud."


def _local_opt_in() -> bool:
    return _env_flag("TALLYBRIDGE_LOCAL") or _env_flag("TALLYBRIDGE_LOCAL_MODE")


def _is_local_mode(handler=None) -> bool:
    """Local single-user mode ONLY on explicit opt-in. Loopback bind or
    peer address alone never grants it (fail-closed default)."""
    if _env_flag("TALLYBRIDGE_HOSTED"):
        return False
    if not _local_opt_in():
        return False
    # Explicit local mode never overrides proxy signals: a tunnelled
    # install must not make every remote user an administrator.
    if handler is not None and any(handler.headers.get(h) for h in
            ("X-Forwarded-For", "X-Forwarded-Host", "Forwarded",
             "X-Real-IP", "CF-Connecting-IP", "Via")):
        return False
    return True


def _demo_auth_allowed(handler=None) -> bool:
    """Demo sign-in: explicit local mode, or ALLOW_DEMO_AUTH=1 opt-in.
    Off by default in every hosted/default deployment (whether or not
    Google sign-in is configured)."""
    if _env_flag("ALLOW_DEMO_AUTH"):
        return True
    return _is_local_mode(handler)

# Set per-request by the handler (context-local via workspace binding is
# overkill; a thread-local is exact for ThreadingHTTPServer).
_REQ = threading.local()
# Async document-parse jobs: OCR on a small hosted instance can take
# minutes, longer than proxy/browser request timeouts. /api/parse waits
# briefly, then returns 202 + job id and the client polls for the result.
_PARSE_JOBS = {}
_PARSE_JOBS_LOCK = threading.Lock()
_PUSH_LOCKS = {}
_PUSH_LOCKS_GUARD = threading.Lock()

def _admin_emails():
    return {e.strip().lower() for e in
            os.environ.get("TALLYBRIDGE_ADMIN_EMAILS", "").split(",") if e.strip()}

def _is_admin(user) -> bool:
    if not user or user.get("provider") == "demo":
        return False
    if getattr(_REQ, "local_mode", False):
        return True
    email = str(user.get("email") or "").strip().lower()
    if email and email in _admin_emails():
        return True
    ws_id = current_workspace_id()
    if ws_id:
        meta = _load_registry().get("workspaces", {}).get(ws_id, {})
        admins = {str(a).strip().lower() for a in meta.get("admins", [])}
        if email in admins or _user_key(user) in admins:
            return True
    return False

def _workspace_companies_acl(ws_id=None):
    """Admin-bound companies for a workspace; None means unbound."""
    ws_id = ws_id or current_workspace_id()
    if not ws_id:
        return None
    try:
        env_acl = json.loads(os.environ.get("WORKSPACE_COMPANIES_JSON") or "{}")
        if isinstance(env_acl, dict) and ws_id in env_acl:
            return [str(c).strip() for c in env_acl[ws_id] if str(c).strip()]
    except Exception:
        pass
    meta = _load_registry().get("workspaces", {}).get(ws_id, {})
    if "companies" in meta:
        return [str(c).strip() for c in meta.get("companies") or [] if str(c).strip()]
    return None

def _bind_workspace_companies(ws_id, companies):
    with _REGISTRY_LOCK, file_lock(_REGISTRY_PATH):
        reg = _load_registry()
        meta = reg["workspaces"].setdefault(ws_id, {"name": "My workspace", "members": []})
        meta["companies"] = [str(c).strip() for c in companies if str(c).strip()]
        _save_registry(reg)
    return meta["companies"]

def _allowed_companies(open_names):
    """Companies this workspace may see/use. Local mode: all open.
    Hosted: admin-bound ACL intersected with open; unbound = none."""
    if getattr(_REQ, "local_mode", False):
        return list(open_names)
    acl = _workspace_companies_acl()
    if acl is None:
        return []
    return [c for c in acl if c in open_names]

def check_tally_status() -> Dict[str, Any]:
    is_mock = _is_mock()
    if _is_demo_workspace():
        masters = sorted(_mock_masters)
        return {"online": True, "is_demo": True, "company_open": True,
                "endpoint": "demo", "company": "Demo company",
                "companies": ["Demo company"], "financial_year": "",
                "masters_count": len(masters), "masters": masters}
    if not getattr(_REQ, "local_mode", False):
        hosted = _hosted_connector_status()
        if hosted is not None:
            return hosted
    selected = _selected_company()
    probe_client = TallyClient(host=_tally_host, port=_tally_port)
    online = probe_client.is_connected(timeout=1)
    companies: List[Dict[str, str]] = []
    company_info: Dict[str, str] = {}
    masters: List[str] = []
    allowed: List[str] = []

    if online:
        try:
            companies = probe_client.list_open_companies()
            open_names = [c["name"] for c in companies]
            allowed = _allowed_companies(open_names)
            # Never auto-rebind to the first open company. Local mode keeps
            # the old convenience (first open company is shown, not saved
            # as a binding); hosted mode only ever shows the selected
            # company when it is inside the admin-bound ACL.
            if selected and selected in allowed:
                company_info = next(c for c in companies if c["name"] == selected)
            elif not selected and getattr(_REQ, "local_mode", False) and len(companies) == 1:
                company_info = companies[0]
            if company_info.get("name"):
                active_client = get_tally_client(company=company_info["name"])
                masters = active_client.fetch_master_ledgers()
        except Exception:
            pass

    if is_mock and not masters:
        masters = sorted(list(_mock_masters))

    return {
        "online": online,
        "is_demo": is_mock,
        "company_open": bool(company_info.get("name")) or is_mock,
        "endpoint": "connected" if online else "not connected",
        "company": company_info.get("name") or ("Demo company" if is_mock else ("No Company Open" if online else "Not Connected")),
        "companies": allowed,
        "financial_year": company_info.get("year") or "",
        "masters_count": len(masters),
        "masters": sorted(masters),
    }


MAX_POST_BYTES = 200 * 1024 * 1024  # 200 MB
SESSION_COOKIE_NAME = "tallybridge_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days
_AUTH_CONFIG_PATH = UPLOAD_DIR / "auth_config.json"
_SESSION_SECRET_PATH = UPLOAD_DIR / ".session_secret"


def _get_session_secret() -> bytes:
    env_secret = os.environ.get("TALLYBRIDGE_SESSION_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    if _SESSION_SECRET_PATH.is_file():
        try:
            return _SESSION_SECRET_PATH.read_text(encoding="utf-8").strip().encode("utf-8")
        except Exception:
            pass
    new_secret = secrets.token_hex(32)
    try:
        fd = os.open(_SESSION_SECRET_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(new_secret)
    except Exception:
        pass
    return new_secret.encode("utf-8")


_SESSION_SECRET = _get_session_secret()
_REVOKED_PATH = UPLOAD_DIR / ".revoked_sessions.json"
_REVOKED_LOCK = threading.Lock()

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def _load_revoked() -> dict:
    try:
        data = json.loads(_REVOKED_PATH.read_text(encoding="utf-8"))
        now = int(time.time())
        return {k: v for k, v in data.items() if int(v) > now} if isinstance(data, dict) else {}
    except Exception:
        return {}

def _is_revoked(token: str) -> bool:
    if not token:
        return False
    with _REVOKED_LOCK:
        return _token_hash(token) in _load_revoked()

def _revoke_token(token: str) -> None:
    if not token:
        return
    with _REVOKED_LOCK:
        revoked = _load_revoked()
        revoked[_token_hash(token)] = int(time.time()) + SESSION_TTL_SECONDS
        try:
            fd = os.open(_REVOKED_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(revoked))
        except Exception:
            pass
_OAUTH_STATES: Dict[str, Dict[str, Any]] = {}
_PENDING_DESKTOP_LOGINS: Dict[str, Dict[str, Any]] = {}


def _get_google_oauth_creds(flow: str = "web") -> tuple:
    """
    Resolve Google OAuth Client ID and Secret for either 'web' (browser) or 'desktop' (Tauri).
    Checks flow-specific env vars first, then falls back to GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET.
    """
    if flow == "desktop":
        cid = os.environ.get("GOOGLE_DESKTOP_CLIENT_ID", "").strip() or _get_google_client_id()
        csec = os.environ.get("GOOGLE_DESKTOP_CLIENT_SECRET", "").strip() or os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    else:
        cid = os.environ.get("GOOGLE_WEB_CLIENT_ID", "").strip() or _get_google_client_id()
        csec = os.environ.get("GOOGLE_WEB_CLIENT_SECRET", "").strip() or os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()

    if not csec and _AUTH_CONFIG_PATH.is_file():
        try:
            cfg = json.loads(_AUTH_CONFIG_PATH.read_text(encoding="utf-8"))
            csec = str(cfg.get("google_client_secret", "")).strip()
        except Exception:
            pass
    return cid, csec


def _create_oauth_state(flow: str = "web", login_id: str = "") -> str:
    now = time.time()
    for k in [k for k, meta in _OAUTH_STATES.items() if meta.get("exp", 0) < now]:
        _OAUTH_STATES.pop(k, None)
    state = secrets.token_urlsafe(24)
    _OAUTH_STATES[state] = {"exp": now + 600, "flow": flow, "login_id": login_id}
    return state


def _consume_oauth_state(state: str) -> Optional[Dict[str, Any]]:
    meta = _OAUTH_STATES.pop(state, None)
    if not meta or meta.get("exp", 0) <= time.time():
        return None
    return meta


def _exchange_google_code(code: str, redirect_uri: str, client_id: str, client_secret: str) -> Dict[str, Any]:
    """Exchange Google OAuth authorization code for tokens and fetch user profile."""
    token_payload = urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")

    token_req = Request(
        "https://oauth2.googleapis.com/token",
        data=token_payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(token_req, timeout=12) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise ValueError(f"Google token exchange failed (HTTP {e.code}): {err_body}")
    except URLError as e:
        raise ValueError(f"Unable to reach Google OAuth server: {e.reason}")

    access_token = tok_data.get("access_token", "")
    if not access_token:
        raise ValueError("Google OAuth did not return an access token.")

    info_req = Request(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    try:
        with urlopen(info_req, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        raise ValueError(f"Failed to fetch Google user profile (HTTP {e.code}).")
    except URLError as e:
        raise ValueError(f"Unable to reach Google UserInfo endpoint: {e.reason}")

    if not info.get("email_verified", False):
        raise ValueError("Google account email is not verified.")

    return {
        "sub": info.get("sub", ""),
        "email": info.get("email", ""),
        "name": info.get("name") or info.get("email", "Google User"),
        "given_name": info.get("given_name", ""),
        "family_name": info.get("family_name", ""),
        "picture": info.get("picture", ""),
        "locale": info.get("locale", ""),
        "hd": info.get("hd", ""),
        "email_verified": bool(info.get("email_verified", False)),
        "provider": "google",
    }


def _get_google_client_id() -> str:
    env_cid = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    if env_cid:
        return env_cid
    if _AUTH_CONFIG_PATH.is_file():
        try:
            cfg = json.loads(_AUTH_CONFIG_PATH.read_text(encoding="utf-8"))
            return str(cfg.get("google_client_id", "")).strip()
        except Exception:
            pass
    return ""


def _save_google_client_id(client_id: str) -> None:
    cfg = {}
    if _AUTH_CONFIG_PATH.is_file():
        try:
            cfg = json.loads(_AUTH_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    cfg["google_client_id"] = client_id.strip()
    # Never persist a client secret beside the id; secrets belong in the
    # environment / secret store. Drop any legacy plaintext copy.
    cfg.pop("google_client_secret", None)
    fd = os.open(_AUTH_CONFIG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(cfg, indent=2))


def _sign_session(user: Dict[str, Any]) -> str:
    now = int(time.time())
    payload = {
        "sub": user.get("sub", ""),
        "email": user.get("email", ""),
        "name": user.get("name", ""),
        "given_name": user.get("given_name", ""),
        "family_name": user.get("family_name", ""),
        "picture": user.get("picture", ""),
        "locale": user.get("locale", ""),
        "hd": user.get("hd", ""),
        "email_verified": bool(user.get("email_verified", True)),
        "provider": user.get("provider", "google"),
        "workspace_id": user.get("workspace_id", ""),
        "pwd_at": user.get("pwd_at", ""),
        "signed_in_at": user.get("signed_in_at") or now,
        "jti": secrets.token_hex(8),
        "exp": now + SESSION_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_SESSION_SECRET, b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_session(token: str) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.split(".", 1)
        expected = hmac.new(_SESSION_SECRET, b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _verify_google_id_token(id_token: str, expected_client_id: str) -> Dict[str, Any]:
    """Verify Google ID Token via Google's tokeninfo endpoint."""
    url = f"https://oauth2.googleapis.com/tokeninfo?id_token={quote(id_token)}"
    try:
        with urlopen(url, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        raise ValueError(f"Google token rejected (HTTP {e.code}).")
    except URLError as e:
        raise ValueError(f"Unable to reach Google OAuth verification service: {e.reason}")

    aud = str(info.get("aud", "")).strip()
    if expected_client_id and aud != expected_client_id:
        raise ValueError("Google token audience (aud) does not match configured Client ID.")

    email_verified = str(info.get("email_verified", "")).lower() == "true"
    if not email_verified:
        raise ValueError("Google account email is not verified.")

    exp = int(info.get("exp", 0))
    if exp and exp < int(time.time()):
        raise ValueError("Google ID token has expired.")

    return {
        "sub": info.get("sub", ""),
        "email": info.get("email", ""),
        "name": info.get("name") or info.get("email", "Google User"),
        "given_name": info.get("given_name", ""),
        "family_name": info.get("family_name", ""),
        "picture": info.get("picture", ""),
        "locale": info.get("locale", ""),
        "hd": info.get("hd", ""),
        "email_verified": email_verified,
        "provider": "google",
    }


_USER_HISTORY_PATH = UPLOAD_DIR / "user_history.json"  # legacy, migrated per workspace
_HISTORY_LOCK = threading.RLock()


def _classify_file_type(ext: str) -> str:
    ext = (ext or "").lower()
    if ext == ".pdf":
        return "pdf"
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
        return "image"
    if ext in {".xlsx", ".xls"}:
        return "excel"
    if ext in {".csv", ".tsv", ".txt"}:
        return "csv"
    return "other"


def _user_key(user: Optional[Dict[str, Any]]) -> str:
    if not user:
        return "anonymous"
    return (user.get("sub") or user.get("email") or "anonymous").strip().lower()


def _load_registry() -> Dict[str, Any]:
    try:
        data = json.loads(_REGISTRY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("assignments", {})
            data.setdefault("workspaces", {})
            return data
    except Exception:
        pass
    return {"assignments": {}, "workspaces": {}}


def _save_registry(reg: Dict[str, Any]) -> None:
    WORKSPACES_BASE.mkdir(parents=True, exist_ok=True)
    atomic_write_text(_REGISTRY_PATH, json.dumps(reg, indent=2))


def workspace_id_for_user(user: Optional[Dict[str, Any]]) -> str:
    """Workspace is the isolation unit. Demo is its own workspace; real
    users share a workspace when an administrator assigns them to one
    (registry assignments or WORKSPACE_ASSIGNMENTS_JSON env, keyed by
    email/sub), otherwise each user starts in their own workspace."""
    if not user or user.get("provider") == "demo":
        # Each demo visitor gets their own ephemeral demo workspace; the
        # shared "demo" room (visitors wiping each other) is gone.
        vid = str((user or {}).get("workspace_id") or "").strip().lower()
        if vid.startswith("demo-") and sanitise_workspace_id(vid) == vid:
            return vid
        sub = str((user or {}).get("sub") or "").strip().lower()
        if sub.startswith("demo-"):
            return sanitise_workspace_id(sub)
        # No shared demo room: even a legacy demo session without a
        # visitor id lands in its own derived demo workspace.
        return "demo-" + hashlib.sha256((sub or "anon").encode()).hexdigest()[:12]
    explicit = str(user.get("workspace_id") or "").strip()
    if explicit and explicit.lower() != DEMO_WORKSPACE_ID and not explicit.lower().startswith("demo-"):
        return sanitise_workspace_id(explicit)
    key = _user_key(user)
    email = str(user.get("email") or "").strip().lower()
    try:
        env_assign = json.loads(os.environ.get("WORKSPACE_ASSIGNMENTS_JSON") or "{}")
    except Exception:
        env_assign = {}
    for candidate in (key, email):
        if candidate and env_assign.get(candidate) and str(env_assign[candidate]).strip().lower() != DEMO_WORKSPACE_ID and not str(env_assign[candidate]).strip().lower().startswith("demo-"):
            return sanitise_workspace_id(env_assign[candidate])
    with _REGISTRY_LOCK, file_lock(_REGISTRY_PATH):
        reg = _load_registry()
        assigned = reg["assignments"].get(key) or reg["assignments"].get(email)
        if assigned and str(assigned).strip().lower() != DEMO_WORKSPACE_ID and not str(assigned).strip().lower().startswith("demo-"):
            return sanitise_workspace_id(assigned)
        ws_id = "ws_" + hashlib.sha256(key.encode()).hexdigest()[:16]
        reg["assignments"][key] = ws_id
        meta = reg["workspaces"].setdefault(
            ws_id, {"name": "My workspace", "members": [], "created": int(time.time())})
        if key not in meta["members"]:
            meta["members"].append(key)
        _save_registry(reg)
        return ws_id


def bind_request_workspace(user: Optional[Dict[str, Any]]):
    """Bind this request to its workspace dir; migrate legacy state once."""
    ws_id = workspace_id_for_user(user)
    ws_dir = workspace_dir(WORKSPACES_BASE, ws_id)
    is_demo = _is_demo_workspace(ws_id)
    if not is_demo and os.environ.get("TALLYBRIDGE_MIGRATE_LEGACY", "").lower() in ("1", "true", "yes"):
        # Opt-in only: first real workspace must never silently inherit
        # legacy state in a hosted deployment.
        try:
            migrate_legacy_state(WORKSPACES_BASE, ws_dir, WORKSPACE_ROOT)
        except Exception:
            pass
    # Demo workspace is always sandboxed to demo Tally, never real books.
    return bind_workspace(ws_dir, ws_id, mock_enabled=is_demo)


def _history_path() -> Path:
    ws = current_workspace_dir()
    return (ws / "history.json") if ws else _USER_HISTORY_PATH


def _load_history_items(user) -> list:
    path = _history_path()
    items = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else []
    except Exception:
        items = []
    _mig_marker = (current_workspace_dir() / ".history_migrated") if current_workspace_dir() else None
    if not items and not path.is_file() and _USER_HISTORY_PATH.is_file() and _mig_marker and not _mig_marker.is_file():
        # One-time migration of this user's slice of the legacy history.
        try:
            legacy = json.loads(_USER_HISTORY_PATH.read_text(encoding="utf-8"))
            mine = legacy.get(_user_key(user), []) if isinstance(legacy, dict) else []
            if mine and current_workspace_dir() is not None:
                atomic_write_text(path, json.dumps(mine[:200], indent=2))
                items = mine
            if _mig_marker:
                atomic_write_text(_mig_marker, "1")
        except Exception:
            pass
    return items


def _record_user_history(user: Optional[Dict[str, Any]], item: Dict[str, Any]) -> None:
    with _HISTORY_LOCK:
        items = _load_history_items(user)
        items.insert(0, item)
        try:
            atomic_write_text(_history_path(), json.dumps(items[:200], indent=2))
        except Exception:
            pass


def _get_user_history(user: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    with _HISTORY_LOCK:
        items = list(_load_history_items(user))
    counts = {"all": len(items), "pdf": 0, "image": 0, "excel": 0, "csv": 0, "other": 0}
    for it in items:
        ft = it.get("file_type", "other")
        counts[ft if ft in counts else "other"] += 1
    return {"items": items, "counts": counts}


def _clear_user_history(user: Optional[Dict[str, Any]]) -> None:
    with _HISTORY_LOCK:
        try:
            atomic_write_text(_history_path(), "[]")
            ws = current_workspace_dir()
            if ws is not None:
                # Cleared history must never resurrect from the legacy file.
                atomic_write_text(ws / ".history_migrated", "1")
        except Exception:
            pass


def _safe_resolve(base_dir: Path, rel_path: str) -> Optional[Path]:
    """Resolve rel_path strictly inside base_dir to prevent path traversal."""
    if not rel_path or "\x00" in rel_path:
        return None
    base_resolved = base_dir.resolve()
    target = (base_resolved / rel_path.lstrip("/\\")).resolve()
    if not target.is_relative_to(base_resolved):
        return None
    return target


def _classify_push_error(message: str) -> tuple:
    """Classify a voucher/ingestion failure as USER (fixable input/data) or TALLY (gateway/app)."""
    msg_low = (message or "").lower()
    if any(k in msg_low for k in ["unreachable", "not reachable", "connection refused", "timed out", "timeout", "failed to connect", "reset by peer"]):
        return ("TALLY", "")  # message already carries the plain-English fix; no duplicate hint
    if any(k in msg_low for k in ["no company is open", "open/select a company"]):
        return (
            "USER",
            "Open or select a company inside Tally Prime, then retry.",
        )
    if any(k in msg_low for k in ["totals do not match", "unbalanced", "not balance", "difference"]):
        return (
            "USER",
            "Debit and Credit amounts do not match. Balance the line items and retry.",
        )
    if any(k in msg_low for k in ["does not exist", "not found", "missing ledger", "ledger name cannot be blank"]):
        return (
            "USER",
            "Select an existing Tally ledger on this row or enable 'Auto-create Missing Ledgers'.",
        )
    if any(k in msg_low for k in ["date", "educational", "books", "beginning", "period", "bounds", "out of range"]):
        return (
            "USER",
            "Voucher date is outside Tally's active period or Educational Mode allowed dates (1st, 2nd, or 31st). Change the date and retry.",
        )
    if any(k in msg_low for k in ["voucher type", "vouchertype"]):
        return (
            "USER",
            "Choose a valid Tally Voucher Type (Payment, Receipt, Contra, Journal, Sales, Purchase).",
        )
    return (
        "TALLY",
        "Tally Prime rejected this record. Check Tally Prime for blocking dialogs, permissions, or company settings.",
    )


# Server-side AI cancel registry: request_id -> threading.Event. The UI
# Cancel button posts /api/ai/cancel; the provider call is abandoned
# server-side and its result discarded (critic round 7).
_AI_CANCEL_EVENTS: Dict[str, threading.Event] = {}
_AI_CANCEL_LOCK = threading.Lock()


def _ai_cancel_key(request_id: str) -> str:
    owner = getattr(_REQ, "user_key", "anon")
    return f"{current_workspace_id() or 'anon'}:{owner}:{str(request_id)[:80]}"


def _ai_cancel_event(request_id: str) -> threading.Event:
    ev = threading.Event()
    if request_id:
        with _AI_CANCEL_LOCK:
            # Same id twice in one workspace: keep the first registration;
            # the duplicate gets its own unregistered event so cancelling
            # one can never cancel (or be cancelled by) the other.
            _AI_CANCEL_EVENTS.setdefault(_ai_cancel_key(request_id), ev)
    return ev


def _ai_cancel_done(request_id: str, event=None) -> None:
    if request_id:
        with _AI_CANCEL_LOCK:
            key = _ai_cancel_key(request_id)
            if event is None or _AI_CANCEL_EVENTS.get(key) is event:
                _AI_CANCEL_EVENTS.pop(key, None)



_RATE: Dict[str, list] = {}
_RATE_LOCK = threading.Lock()

def _rate_ok(key: str, limit: int, window: int) -> bool:
    now = time.time()
    with _RATE_LOCK:
        hits = [t for t in _RATE.get(key, []) if now - t < window]
        if len(hits) >= limit:
            _RATE[key] = hits
            return False
        hits.append(now)
        _RATE[key] = hits
        return True

# Demo is its own workspace directory; no snapshot/flip of real state.
_VENDOR_RE = [
    (re.compile(r"Baidu\s*PP-OCRv4\s*\(Offline\)", re.I), "Local"),
    (re.compile(r"\b(Baidu|PP-OCRv4|RapidOCR)\b", re.I), "Local"),
    (re.compile(r"\b(Ollama)(\s+local)?\b", re.I), "Local"),
    (re.compile(r"\b(OpenRouter|Gemini|Nemotron|GLM|Qwen)(\s+free[- ]?(tier|model))?\b", re.I), "Cloud AI"),
    (re.compile(r"\b[A-Z][A-Z0-9_]{3,}(_API_KEY|_MODEL|_CONSENT|_BASE_URL|_CLIENT_ID|_CLIENT_SECRET|_HOST)\b"), "administrator setting"),
    (re.compile(r"https?://(127\.0\.0\.1|localhost)(:\d+)?\S*"), "this computer"),
    (re.compile(r"\b(localhost|127\.0\.0\.1)(:\d+)?\b"), "this computer"),
    (re.compile(r"\bport\s*9000\b", re.I), "the default connection setting"),
    (re.compile(r"\bPhase\s*[2-6]\s*(error|endpoint)?\b", re.I), "This desk"),
    (re.compile(r"\bmock\b", re.I), "demo"),
]
def _clean_user_text(v):
    if isinstance(v, str):
        if v in ("ollama",): return "local"
        if v in ("gemini", "openrouter"): return "cloud"
        out = v
        for rx, rep in _VENDOR_RE: out = rx.sub(rep, out)
        return out
    if isinstance(v, dict):
        keymap = {"ollama": "local", "gemini": "cloud", "openrouter": "cloud",
                  "consent_env": "admin_consent", "is_mock": "is_demo",
                  "mock_active": "demo_active", "gemini_consent": "cloud_consent",
                  "openrouter_consent": "cloud_consent"}
        return {keymap.get(k, k): _clean_user_text(x) for k, x in v.items()}
    if isinstance(v, list): return [_clean_user_text(x) for x in v]
    if isinstance(v, tuple): return [_clean_user_text(x) for x in v]
    return v

def _validate_body_types(path, body):
    """Reject type-confused bodies with a clean 400 instead of crashing."""
    def _is_str_list(v):
        return isinstance(v, list) and all(isinstance(x, str) for x in v)
    if "vouchers" in body:
        v = body["vouchers"]
        if not isinstance(v, list) or any(not isinstance(x, dict) for x in v):
            return "Vouchers must be a list of voucher objects."
        for x in v:
            entries = x.get("entries", [])
            if not isinstance(entries, list) or any(not isinstance(e, dict) for e in entries):
                return "Each voucher's entries must be a list of entry objects."
            for e in entries:
                if "ledger" in e and not isinstance(e["ledger"], str):
                    return "Entry ledger names must be text."
                if "amount" in e:
                    a = e["amount"]
                    if isinstance(a, bool) or not isinstance(a, (int, float, str)):
                        return "Entry amounts must be numbers."
                    try:
                        import math as _math
                        if not _math.isfinite(float(a)):
                            return "Entry amounts must be finite numbers."
                    except (TypeError, ValueError):
                        return "Entry amounts must be numbers."
    for key in ("filename", "name", "company_name", "company", "parent_group",
                "sample_name", "ocr_engine", "text", "query", "gstin"):
        if key in body and body[key] is not None and not isinstance(body[key], str):
            return f"'{key}' must be text."
    if "completed_fingerprints" in body and not _is_str_list(body["completed_fingerprints"]):
        return "Completed fingerprints must be a list of text values."
    if "intake_gate" in body and body["intake_gate"] is not None and not isinstance(body["intake_gate"], dict):
        return "Intake gate must be an object."
    if "companies" in body and not _is_str_list(body["companies"]):
        return "Companies must be a list of text values."
    return None


# --- Platform control plane + mobile API integration ---------------------
# Wires platform/ (registry, credits, consent, signed job queue),
# Enforcement model (fail-closed, critic round 1):
#   * Demo and explicit local single-user mode (TALLYBRIDGE_LOCAL=1) are
#     exempt from credits/consent grants (nothing hosted or billed).
#   * Every other (hosted/default) signed-in user must belong to a
#     REGISTERED platform workspace: parsing/review/AI drafting are
#     included (access-gated, never charged); only posting a voucher
#     to Tally charges 1 credit via charge_usage (credits only — no
#     trial, no admin approval; signup is active immediately), and cloud
#     egress additionally needs a provider-bound consent grant for the
#     actual provider/host/purpose. Unregistered or suspended accounts
#     are BLOCKED — there is no pre-platform free path to fall back to.
_PLATFORM_CACHE: Dict[str, Any] = {}
_PLATFORM_LOCK = threading.RLock()


def _platform_paths():
    db_path = os.environ.get("PLATFORM_DB_PATH") or str(
        WORKSPACE_ROOT / ".platform" / "platform.db")
    settings_path = os.environ.get("PLATFORM_SETTINGS_PATH") or str(
        WORKSPACE_ROOT / ".platform" / "settings.json")
    return db_path, settings_path


def _platform():
    """Lazy (service, llm_slot) singletons, keyed by configured paths so
    tests can point PLATFORM_DB_PATH at a temp DB."""
    db_path, settings_path = _platform_paths()
    key = (db_path, settings_path)
    with _PLATFORM_LOCK:
        cached = _PLATFORM_CACHE.get("current")
        if cached and cached[0] == key:
            return cached[1], cached[2]
        from platform.llm_keys import LLMKeySlot
        from platform.service import PlatformService
        service = PlatformService(db_path)
        slot = LLMKeySlot(settings_path)
        _PLATFORM_CACHE["current"] = (key, service, slot)
        _register_llm_slot_resolver(slot)
        return service, slot


def _register_llm_slot_resolver(slot) -> None:
    """Unify the admin Cloud AI key slot with the AI-entry path:
    llm_intent resolves Gemini/OpenRouter keys (and the saved model)
    from this slot when the provider env var is unset, so a key saved
    in the admin console is the key AI entry actually uses. Consent
    gates (provider env/generic cloud env + session tick + workspace
    grant) are unchanged — a saved key alone never enables egress."""
    try:
        import llm_intent

        def _resolve(provider):
            try:
                key, chosen = slot.resolve_key(provider)
            except Exception:
                return None, ""
            if not key or chosen != provider:
                return None, ""
            model = ""
            try:
                status = slot.status()
                if status.get("provider") == provider:
                    model = status.get("model") or ""
            except Exception:
                model = ""
            return key, model

        llm_intent.set_key_resolver(_resolve)
    except Exception:
        pass


def _platform_admin_token():
    token = (os.environ.get("PLATFORM_ADMIN_TOKEN") or "").strip()
    return token or None  # fail closed: dispatch 503s admin routes


def _platform_user_for_session(user):
    if not user or user.get("provider") == "demo":
        return None
    email = str(user.get("email") or "").strip().lower()
    if not email:
        return None
    try:
        service, _ = _platform()
        return service.find_user_by_email(email)
    except Exception:
        return None


def _resolve_platform_workspace(user, explicit_id=None):
    """(platform_user, workspace|None) for a web session user."""
    puser = _platform_user_for_session(user)
    if not puser:
        return None, None
    service, _ = _platform()
    try:
        workspaces = service.user_workspaces(puser["id"])
    except Exception:
        return puser, None
    if not workspaces:
        return puser, None
    if explicit_id:
        for ws in workspaces:
            if ws["id"] == explicit_id:
                return puser, ws
        return puser, None
    session_ws = str((user or {}).get("workspace_id") or "")
    for ws in workspaces:
        if ws["id"] == session_ws:
            return puser, ws
    current = current_workspace_id()
    for ws in workspaces:
        if ws["id"] == current:
            return puser, ws
    selected = _selected_company()
    if selected:
        for ws in workspaces:
            if selected in [c["company_id"] for c in ws.get("companies", [])]:
                return puser, ws
    for ws in workspaces:
        if ws.get("status") == "active":
            return puser, ws
    return puser, workspaces[0]


def _auto_provision_workspace(user, client_ip="", device_fingerprint=""):
    """Every signed-in real user always has a default workspace.

    Email/Google signup and login, and any pre-existing session whose
    account has no workspace yet, are provisioned automatically — no
    "create workspace" step, no dead end. Absolutely free follows the
    one-grant-per-mailbox rules in the platform service. A session
    already pointing at a workspace the user belongs to keeps it
    (workspace switching); otherwise the first workspace is selected.
    Demo and explicit local mode are untouched. Failures (suspended
    user, disposable mailbox) return the user unchanged.
    """
    if not user or user.get("provider") == "demo":
        return user
    if getattr(_REQ, "local_mode", False):
        return user
    email = str(user.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return user
    try:
        service, _ = _platform()
        puser = service.find_user_by_email(email)
        if puser and puser["status"] != "active":
            return user
        current = str(user.get("workspace_id") or "")
        # An explicit non-platform workspace id is an administrator
        # assignment (shared firm workspace): keep it as the state
        # workspace; the platform workspace below still carries
        # credits/clients. Only empty/demo/stale-platform ids are
        # replaced with the user's default workspace.
        explicit_custom = bool(
            current and current.lower() != DEMO_WORKSPACE_ID
            and not current.lower().startswith("demo-")
            and not re.fullmatch(r"ws_[0-9a-f]{24}", current))
        if puser:
            workspaces = service.user_workspaces(puser["id"])
            if workspaces:
                ids = [w["id"] for w in workspaces]
                if current in ids or explicit_custom:
                    return user
                active = [w for w in workspaces
                          if w.get("status") == "active"]
                pick = (active or workspaces)[0]["id"]
                return {**user, "workspace_id": pick}
        result = service.ensure_workspace_for_email(
            email, user.get("name") or "", "",
            client_ip=client_ip, device_fingerprint=device_fingerprint)
        if explicit_custom:
            return user
        return {**user, "workspace_id": result["workspace_id"]}
    except Exception:
        return user


def _platform_exempt(user) -> bool:
    return (not user or user.get("provider") == "demo"
            or _is_demo_workspace()
            or bool(getattr(_REQ, "local_mode", False)))


def _platform_charge(user, metric, credits, idempotency_key,
                     company_id=None):
    """Charge a registered hosted workspace; None = proceed, else
    (status, message). Only demo/explicit-local are exempt; an
    unregistered hosted account is blocked, never free (see above)."""
    if _platform_exempt(user):
        return None
    puser, workspace = _resolve_platform_workspace(user)
    if not workspace:
        return (403, "This account could not be given a workspace "
                     "(suspended or disposable mailbox), so nothing "
                     "was processed.")
    from platform.errors import PlatformError
    service, _ = _platform()
    try:
        service.charge_usage(
            workspace["id"], metric, quantity=max(1, int(credits)),
            credits=0,  # absolutely free
            idempotency_key=str(idempotency_key)[:200],
            user_id=puser["id"], company_id=company_id)
    except PlatformError as exc:
        return exc.status, exc.message
    except Exception:
        return 500, "Access check failed, so nothing was processed. Retry."
    return None


def _platform_require_access(user, company_id=None):
    """Access gate for included work (parse/review/AI drafting):
    registered active workspace + non-viewer, but NO credit charge and
    no balance requirement — an empty balance blocks posting only.
    Returns None to proceed, else (status, message)."""
    if _platform_exempt(user):
        return None
    puser, workspace = _resolve_platform_workspace(user)
    if not workspace:
        return (403, "This account could not be given a workspace "
                     "(suspended or disposable mailbox), so nothing "
                     "was processed.")
    from platform.errors import PlatformError
    service, _ = _platform()
    try:
        service.require_access(workspace["id"], puser["id"], 0,
                               company_id, write=True)
    except PlatformError as exc:
        return exc.status, exc.message
    except Exception:
        return 500, "Access check failed, so nothing was processed. Retry."
    return None


def _support_contact():
    from platform.billing import support_contact
    return support_contact()


def _cached_masters(user=None, company=None):
    """Connector-synced masters cache for the user's workspace/company.
    Returns the cache dict (masters/count/synced_at) or None."""
    user = user or getattr(_REQ, "user", None)
    if not user or user.get("provider") == "demo":
        return None
    try:
        _puser, workspace = _resolve_platform_workspace(user)
        if not workspace:
            return None
        companies = [c["company_id"] for c in workspace.get("companies", [])]
        chosen = company or _selected_company()
        if chosen not in companies:
            chosen = companies[0] if companies else None
        if not chosen:
            return None
        service, _ = _platform()
        return service.get_masters_cache(workspace["id"], chosen)
    except Exception:
        return None


def _platform_refund(user, idempotency_key, credits, reason=""):
    """Auto-refund a failed paid action (charge only on success).
    No-op for demo/local/exempt. Returns refund dict or None."""
    if True:  # absolutely free: nothing to refund
        return None
    try:
        _puser, workspace = _resolve_platform_workspace(user)
        if not workspace:
            return None
        service, _ = _platform()
        return service.refund_usage(
            workspace["id"], str(idempotency_key)[:200], int(credits),
            reason=reason or "work did not complete")
    except Exception:
        return None


def _sync_platform_companies(user=None, select=None):
    """Bind platform-registered companies into the web company ACL.

    Self-serve: a workspace owner/admin registering a company (UI
    wizard or API) must immediately be able to select/post to it —
    no separate administrator binding step. Merges (never removes
    an admin-bound company) and selects the company when asked or
    when nothing valid is selected yet. Returns company names.
    """
    user = user or getattr(_REQ, "user", None)
    if not user or user.get("provider") == "demo":
        return _workspace_companies_acl() or []
    try:
        _puser, workspace = _resolve_platform_workspace(user)
    except Exception:
        return _workspace_companies_acl() or []
    if not workspace:
        return _workspace_companies_acl() or []
    registered = [c["company_id"] for c in workspace.get("companies", [])
                  if c.get("company_id")]
    if not registered:
        return _workspace_companies_acl() or []
    bound = list(_workspace_companies_acl() or [])
    for name in registered:
        if name not in bound:
            bound.append(name)
    # Bind under both the current web workspace id and the platform
    # workspace id (identical for email sign-in; harmless if not).
    for ws_id in {current_workspace_id(), workspace["id"]}:
        if ws_id:
            try:
                _bind_workspace_companies(ws_id, bound)
            except Exception:
                pass
    chosen = select if select in registered else None
    if not chosen and _selected_company() not in bound:
        chosen = registered[0]
    if chosen:
        try:
            _save_ws_settings(selected_company=chosen)
        except Exception:
            pass
    return bound


def _connector_summary(user=None):
    """Paired-connector truth for the status pill / account panel."""
    user = user or getattr(_REQ, "user", None)
    if not user or user.get("provider") == "demo":
        return None
    try:
        _puser, workspace = _resolve_platform_workspace(user)
        if not workspace:
            return None
        service, _ = _platform()
        agents = service.list_agents(workspace["id"])
        jobs = service.list_jobs(workspace["id"], limit=100)
    except Exception:
        return None
    active = [a for a in agents if a.get("status") == "active"]
    online = [a for a in active if a.get("online")]
    pick = (online or active or [None])[0]
    queued = [j for j in jobs if j.get("status") in ("queued", "claimed")]
    return {
        "paired": bool(active),
        "online": bool(online),
        "agent_id": pick.get("id") if pick else None,
        "agent_name": (pick.get("name") or "Tally connector") if pick else "",
        "allowed_companies": (pick.get("allowed_companies") or []) if pick else [],
        "last_heartbeat_at": pick.get("last_heartbeat_at") if pick else None,
        "queued_jobs": len(queued),
        "masters": [
            {"company_id": m["company_id"], "count": m["count"],
             "synced_at": m["synced_at"], "stale": m.get("stale"),
             "pending_sync": m.get("pending_sync")}
            for m in service.list_masters_cache(workspace["id"])],
        "workspace_id": workspace["id"],
        "companies": [c["company_id"] for c in workspace.get("companies", [])],
        "credit_balance": 0,
    }


def _hosted_connector_status():
    """Hosted /api/status: Tally lives on the customer's PC behind
    the paired connector — never probe the server's localhost:9000
    and report 'not connected' while the agent is heartbeating."""
    user = getattr(_REQ, "user", None)
    if not user or user.get("provider") == "demo":
        return None
    summary = _connector_summary(user)
    if summary is None:
        return None
    bound = _sync_platform_companies(user)
    companies = summary["companies"] or bound
    selected = _selected_company()
    company = (selected if selected in companies
               else (companies[0] if companies else "Not Connected"))
    online = bool(summary["online"])
    return {
        "online": online,
        "is_demo": False,
        "hosted": True,
        "company_open": bool(companies),
        "endpoint": ("connector online" if online else
                     "connector paired, offline" if summary["paired"]
                     else "connector not paired"),
        "company": company,
        "companies": companies,
        "financial_year": "",
        "masters_count": len((_cached_masters(user, company) or {})
                             .get("masters") or []),
        "masters": (_cached_masters(user, company) or {}).get(
            "masters") or [],
        "masters_synced_at": (_cached_masters(user, company) or {}).get(
            "synced_at"),
        "connector": summary,
        "credit_balance": 0,
    }


def _cloud_document_target():
    """Actual (provider, host) document-cloud egress will use.

    ai_parser posts to LLM_BASE_URL / OPENROUTER_BASE_URL, defaulting to
    the OpenAI host. Consent must bind to THIS destination — previously
    the gate checked the Gemini consent env while documents actually went
    to OpenAI/OpenRouter (provider-inverted consent)."""
    base = (os.environ.get("LLM_BASE_URL")
            or os.environ.get("OPENROUTER_BASE_URL") or "").strip()
    host = (urlparse(base).hostname or "").lower() if base else ""
    if not host:
        return "openai", "api.openai.com"
    if host == "openrouter.ai":
        return "openrouter", host
    if host == "generativelanguage.googleapis.com":
        return "gemini", host
    if host == "api.openai.com":
        return "openai", host
    if host == "api.anthropic.com":
        return "anthropic", host
    if host in ("localhost", "127.0.0.1"):
        return "local", host
    return "generic", host


def _provider_env_enabled(provider) -> bool:
    return _env_flag(f"TALLYBRIDGE_{str(provider).upper()}_CONSENT")


def _platform_consent_allows(user, provider, host, purpose) -> bool:
    """Provider-bound consent grant check for hosted workspaces.
    Demo/explicit-local exempt; unregistered hosted: False (no grant
    can exist, so no egress). Env+tick gates still apply on top."""
    if _platform_exempt(user):
        return True
    puser, workspace = _resolve_platform_workspace(user)
    if not workspace:
        return False
    service, _ = _platform()
    try:
        decision = service.evaluate_consent(
            workspace["id"], provider, host, purpose, mode="cloud",
            is_demo=False)
        return bool(decision.get("allowed"))
    except Exception:
        return False  # fail closed on egress


def _ai_consent_flags(user, body, purpose):
    """(gemini_consent, openrouter_consent) bound to each provider:
    per-provider admin env (or explicit generic cloud env) AND session
    tick AND, for registered hosted workspaces, a consent grant naming
    that exact provider/host. One provider's consent never enables the
    other."""
    tick = _consent_true(body.get("cloud_consent"))
    generic_env = _env_flag("TALLYBRIDGE_CLOUD_CONSENT")
    flags = {}
    for provider, host in (("gemini", "generativelanguage.googleapis.com"),
                           ("openrouter", "openrouter.ai")):
        enabled = ((_provider_env_enabled(provider) or generic_env)
                   and (tick or _consent_true(body.get(f"{provider}_consent"))))
        if enabled and not _platform_consent_allows(user, provider, host,
                                                    purpose):
            enabled = False
        flags[provider] = bool(enabled)
    return flags["gemini"], flags["openrouter"]


# --- Mobile API (contract: mobile/API_CONTRACT.md) -----------------------
_MOBILE_MAX_UPLOAD = 25 * 1024 * 1024


def _mobile_workspace_obj(workspace, role=None):
    companies = workspace.get("companies") or []
    return {"id": workspace["id"], "name": workspace["name"],
            "role": role or workspace.get("member_role") or "member",
            "company": companies[0]["company_id"] if companies else None}


def _mobile_user_obj(puser):
    return {"id": puser["id"],
            "name": puser.get("display_name") or puser["email"],
            "email": puser["email"]}


def _mobile_store_path(platform_workspace_id) -> Path:
    return (WORKSPACES_BASE / sanitise_workspace_id(platform_workspace_id)
            / "mobile_vouchers.json")


def _mobile_load_vouchers(platform_workspace_id) -> list:
    path = _mobile_store_path(platform_workspace_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _mobile_save_vouchers(platform_workspace_id, vouchers) -> None:
    path = _mobile_store_path(platform_workspace_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path):
        tmp = path.with_name(f".mobile_vouchers.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(vouchers, fh)
        os.replace(tmp, path)


def _mobile_voucher_view(voucher, platform_workspace_id=None):
    entries = []
    for entry in voucher.get("entries") or []:
        amount = float(entry.get("amount") or 0)
        entries.append({
            "ledger": entry.get("ledger") or entry.get("raw_ledger_name") or "",
            "debit": round(-amount, 2) if amount < 0 else 0,
            "credit": round(amount, 2) if amount > 0 else 0})
    status = voucher.get("status") or "pending"
    # Refresh queued approvals from the signed job queue, and honour the
    # completed-voucher registry (same duplicate protection as web push).
    if platform_workspace_id and voucher.get("job_id") and status == "processing":
        try:
            service, _ = _platform()
            job = service.get_job(platform_workspace_id, voucher["job_id"])
            if job["status"] == "completed":
                status = "completed"
            elif job["status"] == "failed":
                status = "failed"
                voucher = {**voucher, "error": job.get("error") or
                           "Posting failed. Check the connector and retry."}
        except Exception:
            pass
    return {
        "id": voucher["id"], "date": voucher.get("date") or "",
        "type": voucher.get("voucher_type") or voucher.get("type") or "Journal",
        "party": voucher.get("party_ledger") or voucher.get("party") or "",
        "narration": voucher.get("narration") or "",
        "amount": voucher_amount(voucher), "status": status,
        "source": voucher.get("source") or "upload",
        "confidence": voucher.get("confidence"),
        "entries": entries,
        "createdAt": voucher.get("created_at") or "",
        "tallyRef": voucher.get("job_id") or voucher.get("reference"),
        "error": voucher.get("error"),
    }


def _parse_multipart(body: bytes, content_type: str):
    """Minimal multipart/form-data file extraction (field 'file')."""
    match = re.search(r"boundary=([^;]+)", content_type or "")
    if not match:
        return None, None, None
    boundary = match.group(1).strip().strip('"').encode()
    for part in body.split(b"--" + boundary):
        if b'name="file"' not in part:
            continue
        header, _, data = part.partition(b"\r\n\r\n")
        if not _:
            continue
        name_match = re.search(rb'filename="([^"]*)"', header)
        filename = (name_match.group(1).decode("utf-8", "ignore")
                    if name_match else "upload.bin")
        if data.endswith(b"\r\n"):
            data = data[:-2]
        if data.endswith(b"--"):
            data = data[:-2]
        return filename, data, header.decode("utf-8", "ignore")
    return None, None, None


def _parse_multipart_field(body: bytes, content_type: str, field_name: str) -> Optional[str]:
    """Extract a plain text field from multipart/form-data."""
    match = re.search(r"boundary=([^;]+)", content_type or "")
    if not match:
        return None
    boundary = match.group(1).strip().strip('"').encode()
    needle = f'name="{field_name}"'.encode("utf-8")
    for part in body.split(b"--" + boundary):
        header, sep, data = part.partition(b"\r\n\r\n")
        if not sep or needle not in header:
            continue
        if b'filename="' in header:
            continue
        if data.endswith(b"\r\n"):
            data = data[:-2]
        val = data.decode("utf-8", "ignore")
        return val if val else None
    return None


def _make_parser(ocr_engine="local"):
    """UniversalAIParser, with the admin Cloud AI key slot applied when
    (and only when) this request will actually egress to that provider.
    The key is resolved server-side and never serialised."""
    if ocr_engine == "cloud":
        provider, host = _cloud_document_target()
        try:
            _service, slot = _platform()
            key, slot_provider = slot.resolve_key()
            status = slot.status()
            if key and slot_provider == provider:
                base = {"openrouter": "https://openrouter.ai/api/v1",
                        "openai": "https://api.openai.com/v1"}.get(provider)
                if base:
                    return UniversalAIParser(
                        base_url=base, api_key=key,
                        model=status.get("model") or None)
        except Exception:
            pass
    return UniversalAIParser()


class TallyApiHandler(BaseHTTPRequestHandler):
    server_version = "TallyAI-Server/1.0"

    def log_message(self, format, *args):
        # Concise logging to stdout
        sys.stdout.write(f"[WebUI] {self.address_string()} - {args[0]} {args[1]} {args[2]}\n")
        sys.stdout.flush()

    def _send_cors_headers(self):
        origin = (self.headers.get("Origin") or "").strip()
        allowed_env = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
        is_local = bool(re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", origin))
        if origin and (is_local or origin in allowed_env or "*" in allowed_env):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers",
                             "Content-Type, Authorization, X-Workspace-Id, X-Admin-Token")

    def end_headers(self):
        # Security headers on every response (HTML, JSON, redirects, 404s).
        if not getattr(self, "_security_headers_sent", False):
            self._security_headers_sent = True
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Permissions-Policy",
                             "camera=(self), microphone=(self), geolocation=()")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com; "
                "img-src 'self' data: blob:; connect-src 'self'; "
                "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            if proto == "https" or _env_flag("TALLYBRIDGE_HOSTED"):
                self.send_header("Strict-Transport-Security",
                                 "max-age=31536000; includeSubDomains")
        super().end_headers()

    def _send_json(self, data: Any, status: int = 200, extra_headers: Optional[List[tuple]] = None):
        body = json.dumps(_clean_user_text(data), default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _current_user(self) -> Optional[Dict[str, Any]]:
        # Within a begun request the resolved (auto-provisioned) user
        # is authoritative; the cookie may still carry the old
        # workspace until /api/auth/me reissues it.
        if getattr(_REQ, "begun", False):
            return getattr(_REQ, "user", None)
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return None
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
        except Exception:
            return None
        morsel = c.get(SESSION_COOKIE_NAME)
        if not morsel or not morsel.value or _is_revoked(morsel.value):
            return None
        user = _verify_session(morsel.value)
        if user and user.get("provider") == "email":
            # Password reset/change and suspension invalidate existing
            # web sessions immediately (credential timestamp check).
            try:
                service, _ = _platform()
                puser = service.find_user_by_email(user.get("email") or "")
                if (not puser or puser["status"] != "active"
                        or service.credential_updated_at(puser["id"])
                        != user.get("pwd_at")):
                    return None
            except Exception:
                return None  # fail closed for email sessions
        return user

    def _require_auth(self) -> Optional[Dict[str, Any]]:
        user = self._current_user()
        if not user:
            self._send_error("Please sign in to upload documents and post vouchers.", status=401)
            return None
        return user

    def _is_demo_user(self, user=None) -> bool:
        user = user or self._current_user()
        return bool(user and user.get("provider") == "demo")

    def _upload_dir(self) -> Path:
        ws = current_workspace_dir()
        d = (ws / "uploads") if ws else UPLOAD_DIR
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _require_demo(self):
        user = self._require_auth()
        if not user:
            return None
        if not self._is_demo_user(user):
            self._send_error("Sample data is only available in the Demo workspace. Your workspace shows only your own data.", status=403)
            return None
        return user

    def _reset_all_state(self):
        # Bound workspace only: demo reset can never touch a real workspace.
        try: reset_state()
        except Exception: pass
        for fn in (phase3_reset_state, phase4_reset_state, phase5_reset_state, phase6_reset_state):
            try: fn()
            except Exception: pass
        try: reset_ai_state()
        except Exception: pass
        try:
            from stuck_money import reset_state as _stuck_reset; _stuck_reset()
        except Exception: pass
        try:
            from intake_gate import reset_state as _intake_reset; _intake_reset()
        except Exception: pass

    def _clear_demo_state(self):
        # Reset ONLY the demo workspace directory.
        if not _is_demo_workspace():
            return
        self._reset_all_state()
        ws = current_workspace_dir()
        if ws is not None:
            for name in (".completed_vouchers.json", ".ledger_rules.json", "history.json"):
                try: (ws / name).unlink()
                except Exception: pass
        _save_ws_settings(demo_active=False, selected_company=None)
        try: reset_mock_state()
        except Exception: pass
        uploads = (current_workspace_dir() / "uploads") if current_workspace_dir() else None
        if uploads and uploads.is_dir():
            for f in uploads.iterdir():
                try: f.unlink()
                except Exception: pass
        set_mock_enabled(True)  # demo stays sandboxed

    def _session_cookie_header(self, token: str, max_age: int = SESSION_TTL_SECONDS) -> tuple:
        expires = "; Expires=Thu, 01 Jan 1970 00:00:00 GMT" if max_age <= 0 else ""
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        secure = "; Secure" if (proto == "https" or _env_flag("TALLYBRIDGE_COOKIE_SECURE")
                                or not _local_opt_in()) else ""
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax{secure}; Max-Age={max_age}{expires}",
        )

    def _get_google_redirect_uri(self) -> str:
        env_uri = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
        if env_uri:
            return env_uri
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost:8080").split(",")[0].strip()
        return f"{proto}://{host}/api/auth/google/callback"

    def _redirect(self, location: str, extra_headers: Optional[List[tuple]] = None):
        self.send_response(302)
        self.send_header("Location", location)
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()

    def _send_error(self, message: str, status: int = 400):
        self._send_json({"success": False, "error": message}, status=status)
    # -- platform + mobile dispatch --------------------------------------
    def _send_json_raw(self, data, status=200):
        body = json.dumps(data, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self, cap):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0 or length > cap:
            self.close_connection = True
            return None
        return self.rfile.read(length) if length else b""

    def _account_summary(self, user):
        """Signed-in account panel data: workspace, credits, verified.
        Demo/local users have no platform account (never billed)."""
        if not user or user.get("provider") == "demo":
            return None
        try:
            puser, workspace = _resolve_platform_workspace(user)
            if not puser:
                return {"registered": False,
                        "email": user.get("email", "")}
            service, _ = _platform()
            if not workspace:
                return {"registered": False, "user_id": puser["id"],
                        "email": puser["email"]}
            out = {"registered": True, "user_id": puser["id"],
                   "email": puser["email"],
                   "email_verified": bool(puser.get("email_verified")),
                   "status": puser["status"]}
            if workspace:
                _sync_platform_companies(user)
                out.update({
                    "workspace_id": workspace["id"],
                    "workspace_name": workspace["name"],
                    "workspace_status": workspace["status"],
                    "member_role": workspace.get("member_role"),
                    "credit_balance": 0,
                    "companies": [c["company_id"] for c in
                                  workspace.get("companies", [])],
                    "connector": _connector_summary(user),
                    "selected_company": _selected_company(),
                    "workspaces": [
                        {"id": w["id"], "name": w["name"],
                         "role": w.get("member_role"),
                         "status": w.get("status"),
                         "credit_balance": w.get("credit_balance", 0),
                         "current": w["id"] == workspace["id"]}
                        for w in service.user_workspaces(puser["id"])],
                    "clients": service.list_clients(
                        workspace["id"], puser["id"]),
                    "selected_client": _ws_settings().get(
                        "selected_client") or "",
                    "support": _support_contact(),
                    "payments_live": __import__("platform.payments", fromlist=["payments_live"]).payments_live(),
                })
            return out
        except Exception:
            return None

    def _connector_origin(self):
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        host = (self.headers.get("X-Forwarded-Host")
                or self.headers.get("Host") or "localhost:8080").split(",")[0].strip()
        return f"{proto}://{host}"

    def _handle_platform(self, method):
        """ /api/platform/* — X-User-Id is set ONLY from the authenticated
        session (resolved to the platform user id by email, else session
        sub/email); any client-supplied copy is stripped. Admin routes
        need PLATFORM_ADMIN_TOKEN and fail closed (503) without it."""
        parsed = urlparse(self.path)
        service, slot = _platform()
        if method == "POST" and parsed.path.rstrip("/") in (
                "/api/platform/signup",
                "/api/platform/auth/forgot-password",
                "/api/platform/auth/request-verification"):
            if not _rate_ok("auth:" + str(self.client_address[0]),
                            limit=20, window=3600):
                return self._send_json_raw(
                    {"error": {"code": "rate_limited",
                               "message": "Too many attempts from here. "
                                          "Wait and retry."}},
                    status=429)
        if method == "GET" and parsed.path.rstrip("/") == "/api/platform/connectors":
            token = _platform_admin_token()
            supplied = (self.headers.get("X-Admin-Token") or "").strip()
            if not token:
                return self._send_json_raw(
                    {"error": {"code": "admin_not_configured",
                               "message": "Admin routes are disabled until "
                                          "PLATFORM_ADMIN_TOKEN is set."}},
                    status=503)
            if not supplied or not hmac.compare_digest(supplied, token):
                return self._send_json_raw(
                    {"error": {"code": "unauthorized",
                               "message": "Admin token required."}}, status=401)
            from connectors import list_connectors
            agents = []
            for ws in service.list_workspaces():
                for agent in service.list_agents(ws["id"]):
                    agents.append({**agent, "workspace_name": ws["name"]})
            return self._send_json_raw(
                {"connectors": list_connectors(), "agents": agents})
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in ("x-user-id", "x-client-ip")}
        # Trusted client IP for starter-grant caps: from the socket,
        # never a client-supplied header. Behind a same-host reverse
        # proxy the socket is loopback and the proxy appends the real
        # client as the last X-Forwarded-For hop — use that. Direct
        # loopback (local dev/preview) carries no IP cap; the mailbox,
        # disposable-domain and device caps still apply.
        _sock_ip = str(self.client_address[0])
        if _sock_ip in ("127.0.0.1", "::1"):
            _xff = [h.strip() for h in
                    (self.headers.get("X-Forwarded-For") or "").split(",")
                    if h.strip()]
            headers["X-Client-IP"] = _xff[-1] if _xff else ""
        else:
            headers["X-Client-IP"] = _sock_ip
        user = self._current_user()
        if user and user.get("provider") != "demo":
            puser = _platform_user_for_session(user)
            headers["X-User-Id"] = (puser["id"] if puser else
                                    str(user.get("sub") or user.get("email")
                                        or ""))
        body = (self._read_body(1024 * 1024)
                if method in ("POST", "DELETE") else b"")
        if body is None:
            return self._send_json_raw(
                {"error": {"code": "body_too_large",
                           "message": "Request body is too large."}}, status=413)
        from platform.http_api import dispatch
        status, payload = dispatch(service, slot, _platform_admin_token(),
                                   method, self.path, headers, body)
        if isinstance(payload, dict) and "_plain_text" in payload:
            # WhatsApp hub challenge must be echoed verbatim as text.
            encoded = str(payload["_plain_text"]).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(encoded)
            return
        if status == 200 and method == "POST" and re.search(
                r"/api/platform/workspaces/[^/]+/companies/?$",
                parsed.path):
            # Self-serve registration binds the web ACL immediately,
            # so company/select + web post work without an admin step.
            try:
                company_id = str(json.loads(body or b"{}").get(
                    "company_id") or "").strip()
            except Exception:
                company_id = ""
            bound = _sync_platform_companies(user, select=company_id or None)
            if isinstance(payload, dict):
                payload = {**payload, "web_acl_companies": bound,
                           "selected_company": _selected_company()}
        elif status == 200 and user:
            _sync_platform_companies(user)
        return self._send_json_raw(payload, status=status)

    def _mobile_error(self, message, status=400):
        return self._send_json_raw({"error": message}, status=status)

    def _mobile_auth(self):
        """(puser, workspace, role) or sends error and returns None."""
        from platform.errors import PlatformError
        auth = (self.headers.get("Authorization") or "").strip()
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        service, _ = _platform()
        try:
            session = service.authenticate_mobile_token(token)
            puser = session["user"]
            workspaces = service.user_workspaces(puser["id"])
            if not workspaces:
                self._mobile_error(
                    "No workspace is assigned to this account yet. "
                    "Ask your administrator.", status=403)
                return None
            wanted = (self.headers.get("X-Workspace-Id") or "").strip() \
                or session.get("workspace_id") or workspaces[0]["id"]
            workspace = next((w for w in workspaces if w["id"] == wanted),
                             None)
            if workspace is None:
                self._mobile_error("You are not a member of that workspace.",
                                   status=403)
                return None
            return puser, workspace, workspace.get("member_role") or "member"
        except PlatformError as exc:
            self._mobile_error(exc.message, status=exc.status)
            return None

    def _handle_mobile(self, method):
        from platform.errors import PlatformError
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        service, _ = _platform()

        if path == "/api/mobile/v1/health":
            return self._send_json_raw(
                {"ok": True, "service": "TallyBridge AI"})

        if method == "POST" and path in ("/api/mobile/v1/auth/login",
                                         "/api/mobile/v1/auth/refresh",
                                         "/api/mobile/v1/auth/session-token"):
            raw = self._read_body(64 * 1024)
            if raw is None:
                return self._mobile_error("Request body is too large.", 413)
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                return self._mobile_error("Request body must be JSON.")
            try:
                if path.endswith("/login"):
                    email = str(body.get("email") or "").strip().lower()
                    if not _rate_ok(f"mobile-login:{self.client_address[0]}:{email}",
                                    limit=10, window=300):
                        return self._mobile_error(
                            "Too many sign-in attempts. Wait and retry.", 429)
                    puser = service.verify_user_password(
                        email, body.get("password") or "")
                elif path.endswith("/refresh"):
                    tokens = service.refresh_mobile_tokens(
                        body.get("refreshToken") or "")
                    session = service.authenticate_mobile_token(
                        tokens["accessToken"])
                    puser = session["user"]
                    workspaces = service.user_workspaces(puser["id"])
                    return self._send_json_raw({
                        **tokens, "user": _mobile_user_obj(puser),
                        "workspaces": [_mobile_workspace_obj(w)
                                       for w in workspaces]})
                else:  # session-token: exchange web (Google) session
                    user = self._current_user()
                    if not user or user.get("provider") == "demo":
                        return self._mobile_error(
                            "Sign in on the web first, then retry.", 401)
                    puser = _platform_user_for_session(user)
                    if not puser:
                        return self._mobile_error(
                            "This account has no workspace yet. Sign up "
                            "with this email on the web first.", 403)
                    if puser["status"] != "active":
                        return self._mobile_error(
                            "This account is suspended.", 403)
                workspaces = service.user_workspaces(puser["id"])
                if not workspaces:
                    return self._mobile_error(
                        "No workspace is assigned to this account yet. "
                        "Ask your administrator.", 403)
                tokens = service.issue_mobile_tokens(
                    puser["id"], workspaces[0]["id"])
                return self._send_json_raw({
                    **tokens, "user": _mobile_user_obj(puser),
                    "workspaces": [_mobile_workspace_obj(w)
                                   for w in workspaces]})
            except PlatformError as exc:
                return self._mobile_error(exc.message, exc.status)

        auth = self._mobile_auth()
        if not auth:
            return
        puser, workspace, role = auth
        ws_id = workspace["id"]

        try:
            if method == "GET" and path == "/api/mobile/v1/me":
                workspaces = service.user_workspaces(puser["id"])
                return self._send_json_raw({
                    "user": _mobile_user_obj(puser),
                    "workspaces": [_mobile_workspace_obj(w) for w in workspaces],
                    "workspaceId": ws_id})
            if method == "POST" and path == "/api/mobile/v1/auth/logout":
                self._read_body(64 * 1024)
                token = (self.headers.get("Authorization") or "")[7:].strip()
                service.revoke_mobile_token(token)
                return self._send_json_raw({"ok": True})
            match = re.fullmatch(r"/api/mobile/v1/workspaces/([^/]+)/select",
                                 path)
            if method == "POST" and match:
                self._read_body(64 * 1024)
                member = service.require_member(match.group(1), puser["id"])
                selected = service.get_workspace(match.group(1))
                return self._send_json_raw(_mobile_workspace_obj(
                    selected, member.get("member_role")))
            if method == "GET" and path == "/api/mobile/v1/billing/credits":
                usage = service.usage_summary(ws_id)
                return self._send_json_raw({
                    "balance": 0,
                    "usedThisMonth": usage.get("used_this_month", 0),
                    "plan": "free",
                    "paymentsLive": False})
            if method == "GET" and path == "/api/mobile/v1/vouchers":
                status = (query.get("status") or "pending").lower()
                vouchers = _mobile_load_vouchers(ws_id)
                views = [_mobile_voucher_view(v, ws_id) for v in vouchers]
                if status in ("pending", "completed", "rejected",
                              "processing", "failed"):
                    views = [v for v in views if v["status"] == status]
                return self._send_json_raw({"vouchers": views})
            if method == "POST" and path == "/api/mobile/v1/uploads":
                return self._mobile_upload(puser, workspace, role)
            match = re.fullmatch(
                r"/api/mobile/v1/vouchers/([^/]+)/(approve|reject)", path)
            if method == "POST" and match:
                raw = self._read_body(64 * 1024)
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    body = {}
                return self._mobile_decide(puser, workspace, role,
                                           match.group(1), match.group(2),
                                           body)
            if method == "GET" and path == "/api/mobile/v1/connectors":
                return self._send_json_raw(
                    {"connectors": self._mobile_connectors(workspace)})
            if method == "POST" and path in (
                    "/api/mobile/v1/connectors/pair",
                    "/api/mobile/v1/connectors/pairing-codes"):
                raw = self._read_body(64 * 1024)
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else {}
                except Exception:
                    body = {}
                return self._mobile_pair(puser, workspace, role, body, path)
            return self._mobile_error("Unknown mobile endpoint.", 404)
        except PlatformError as exc:
            return self._mobile_error(exc.message, exc.status)

    def _mobile_connectors(self, workspace):
        from connectors import list_connectors
        service, _ = _platform()
        out = []
        for agent in service.list_agents(workspace["id"]):
            last_seen = agent.get("last_heartbeat_at")
            online = False
            if last_seen and agent.get("status") == "active":
                try:
                    seen = datetime.fromisoformat(
                        last_seen.replace("Z", "+00:00"))
                    online = (datetime.now(timezone.utc) - seen
                              ).total_seconds() < 120
                except Exception:
                    online = False
            out.append({
                "id": agent["id"],
                "name": agent.get("name") or "Tally connector",
                "company": ", ".join(agent.get("allowed_companies") or []),
                "status": ("online" if online else
                           "error" if agent.get("status") != "active"
                           else "offline"),
                "lastSeenAt": last_seen, "version": None,
                "detail": "Outbound connector next to TallyPrime"})
        for connector in list_connectors():
            out.append({
                "id": connector["name"], "name": connector["display_name"],
                "company": "", "status": "offline", "lastSeenAt": None,
                "version": None,
                "detail": ("File import/export — no live connection"
                           if connector["status"] == "file_import" else
                           "Live-capable — connect with your own credentials "
                           "in the admin console")})
        return out

    def _mobile_pair(self, puser, workspace, role, body, path):
        from platform.errors import PlatformError
        service, _ = _platform()
        code = str(body.get("code") or body.get("pairing_code") or "").strip()
        if path.endswith("/pairing-codes") or not code:
            # Admin/member minting: owner/admin/member may mint, viewer not.
            if role == "viewer":
                return self._mobile_error(
                    "Viewers cannot pair connectors.", 403)
            companies = body.get("allowed_companies") or [
                c["company_id"] for c in workspace.get("companies") or []]
            if not companies:
                return self._mobile_error(
                    "No company is registered to this workspace yet. "
                    "Register it yourself in Connect Tally first.", 409)
            try:
                minted = service.create_pairing_code(
                    workspace["id"], companies, actor=puser["id"],
                    ttl_minutes=int(body.get("ttl_minutes") or 15))
            except (PlatformError, ValueError) as exc:
                return self._mobile_error(
                    getattr(exc, "message", "Could not mint a pairing code."),
                    getattr(exc, "status", 400))
            return self._send_json_raw({
                "id": "pairing", "name": "Connector pairing",
                "company": ", ".join(minted["allowed_companies"]),
                "status": "pairing", "lastSeenAt": None, "version": None,
                "detail": "Enter this code in the connector on the Tally "
                          "machine before it expires.",
                "pairingCode": minted["pairing_code"],
                "expiresAt": minted["expires_at"]})
        # Pair with an existing code: status check only — the connector
        # agent itself consumes the code and receives the credentials.
        try:
            status = service.pairing_code_status(code, workspace["id"])
        except PlatformError as exc:
            return self._mobile_error(
                "That pairing code is not recognised for this workspace.",
                404)
        if status["status"] == "expired":
            return self._mobile_error(
                "That pairing code has expired. Mint a new one.", 410)
        return self._send_json_raw({
            "id": status.get("used_by_agent_id") or "pairing",
            "name": "Tally connector",
            "company": ", ".join(status["allowed_companies"]),
            "status": "online" if status["status"] == "used" else "pairing",
            "lastSeenAt": None, "version": None,
            "detail": ("Connector paired." if status["status"] == "used"
                       else "Code recognised — finish pairing in the "
                            "connector on the Tally machine.")})

    def _mobile_upload(self, puser, workspace, role):
        from platform.errors import PlatformError
        if role == "viewer":
            self._read_body(_MOBILE_MAX_UPLOAD + 1024 * 1024)
            return self._mobile_error("Viewers cannot upload documents.", 403)
        raw = self._read_body(_MOBILE_MAX_UPLOAD + 1024 * 1024)
        if raw is None:
            return self._mobile_error(
                "File is too large (25 MB limit).", 413)
        content_type = self.headers.get("Content-Type") or ""
        filename, file_bytes, file_password = None, None, None
        if "multipart/form-data" in content_type:
            filename, file_bytes, _ = _parse_multipart(raw, content_type)
            file_password = (
                _parse_multipart_field(raw, content_type, "password")
                or _parse_multipart_field(raw, content_type, "pdf_password")
                or None
            )
        else:
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
                filename = str(body.get("filename") or "upload.bin")
                file_password = body.get("password") or body.get("pdf_password") or None
                data = str(body.get("file_data") or "")
                if "," in data:
                    data = data.split(",", 1)[1]
                file_bytes = base64.b64decode(data) if data else None
            except Exception:
                file_bytes = None
        if not file_bytes:
            return self._mobile_error("No file was received.")
        if len(file_bytes) > _MOBILE_MAX_UPLOAD:
            return self._mobile_error("File is too large (25 MB limit).", 413)
        safe_name = re.sub(r"[^\w.\-]", "_", filename or "upload.bin")
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return self._mobile_error(
                f"Unsupported file type '{ext}'. Upload a PDF, image, "
                "Excel or CSV file.")
        service, _ = _platform()
        digest = hashlib.sha256(file_bytes).hexdigest()
        # Parsing is included: access-gated, never charged. The only
        # charge is 1 credit when a voucher posts (approve below).
        try:
            service.require_access(workspace["id"], puser["id"], 0,
                                   write=True)
        except PlatformError as exc:
            return self._mobile_error(exc.message, exc.status)
        upload_dir = (_mobile_store_path(workspace["id"]).parent / "uploads")
        upload_dir.mkdir(parents=True, exist_ok=True)
        saved = upload_dir / f"{int(time.time())}_{safe_name}"
        saved.write_bytes(file_bytes)
        # Reuse the real parse pipeline, Local only (mobile never sends
        # documents to the cloud). If nothing extracts, keep an honest
        # processing draft instead of inventing a voucher.
        parsed = []
        try:
            parser = _make_parser("local")
            raw_vouchers = parser.parse_file(
                str(saved), pdf_password=file_password, ocr_engine="local")
            parsed = UniversalAIParser.match_ledgers(raw_vouchers or [], [])
        except PermissionError as pe:
            err_msg = str(pe).replace(saved.name, filename or safe_name)
            return self._send_json_raw(
                {
                    "error": err_msg,
                    "error_code": getattr(pe, "error_code", "PASSWORD_REQUIRED"),
                    "filename": filename or safe_name,
                },
                status=400,
            )
        except Exception:
            traceback.print_exc()  # server log only; client gets honest draft
            parsed = []
        now = datetime.now(timezone.utc).isoformat()
        vouchers = _mobile_load_vouchers(workspace["id"])
        created = []
        for item in parsed:
            entries = [{"ledger": e.get("ledger")
                        or e.get("raw_ledger_name") or "",
                        "amount": float(e.get("amount") or 0)}
                       for e in item.get("entries") or []]
            if not entries:
                continue
            voucher = {
                "id": "mv_" + secrets.token_hex(8),
                "date": str(item.get("date") or ""),
                "voucher_type": item.get("voucher_type") or "Journal",
                "party_ledger": item.get("party_ledger") or "",
                "narration": item.get("narration") or "",
                "reference": item.get("reference") or "",
                "entries": entries, "status": "pending",
                "source": f"upload:{safe_name}", "created_at": now,
                "confidence": item.get("confidence")}
            created.append(voucher)
        if not created:
            created = [{
                "id": "mv_" + secrets.token_hex(8), "date": "",
                "voucher_type": "Journal", "party_ledger": "",
                "narration": f"Uploaded {safe_name} — no transactions could "
                             "be extracted locally yet. Review on the web "
                             "or re-upload a clearer file.",
                "reference": "", "entries": [], "status": "processing",
                "source": f"upload:{safe_name}", "created_at": now,
                "confidence": None}]
        vouchers.extend(created)
        _mobile_save_vouchers(workspace["id"], vouchers)
        view = _mobile_voucher_view(created[0], workspace["id"])
        if len(created) > 1:
            view["detail"] = (f"{len(created)} vouchers extracted; "
                              "the rest are in the pending queue.")
        return self._send_json_raw(view)

    def _mobile_decide(self, puser, workspace, role, voucher_id, action,
                       body):
        from platform.errors import PlatformError
        if role == "viewer":
            return self._mobile_error("Viewers cannot approve vouchers.", 403)
        vouchers = _mobile_load_vouchers(workspace["id"])
        voucher = next((v for v in vouchers if v["id"] == voucher_id), None)
        if voucher is None:
            return self._mobile_error("Voucher not found.", 404)
        if action == "reject":
            if voucher.get("status") == "completed":
                return self._mobile_error(
                    "This voucher is already posted and cannot be rejected.",
                    409)
            voucher["status"] = "rejected"
            voucher["error"] = str(body.get("reason") or "")[:500] or None
            _mobile_save_vouchers(workspace["id"], vouchers)
            return self._send_json_raw(
                _mobile_voucher_view(voucher, workspace["id"]))
        # approve: idempotent — already queued/posted returns as-is.
        if voucher.get("status") in ("processing", "completed") \
                and voucher.get("job_id"):
            return self._send_json_raw(
                _mobile_voucher_view(voucher, workspace["id"]))
        if voucher.get("status") == "rejected":
            return self._mobile_error(
                "This voucher was rejected. Re-upload to try again.", 409)
        entries = voucher.get("entries") or []
        if len(entries) < 2 or abs(sum(float(e.get("amount") or 0)
                                       for e in entries)) > 0.01:
            return self._mobile_error(
                "This voucher does not balance yet, so it cannot be "
                "approved. Review it on the web first.", 409)
        companies = workspace.get("companies") or []
        if not companies:
            return self._mobile_error(
                "No company is registered to this workspace yet, so "
                "nothing was queued. Register it yourself in "
                "Connect Tally first.", 409)
        company_id = companies[0]["company_id"]
        # Completed-registry duplicate protection, same as web push.
        try:
            known = set(load_completed_registry(
                company_registry_path(company_id)))
        except RegistryCorrupt:
            return self._mobile_error(
                "Duplicate protection data is damaged, so nothing was "
                "queued. Ask your administrator.", 500)
        if voucher_fingerprint(voucher, company_id) in known:
            voucher["status"] = "completed"
            _mobile_save_vouchers(workspace["id"], vouchers)
            return self._send_json_raw(
                _mobile_voucher_view(voucher, workspace["id"]))
        service, _ = _platform()
        try:
            service.charge_usage(
                workspace["id"], "mobile_approve", quantity=1, credits=0,
                idempotency_key=f"mobile-approve:{voucher_id}",
                user_id=puser["id"], company_id=company_id)
            job = service.enqueue_job(
                workspace["id"], company_id, "tally.post_voucher",
                {"voucher": {k: voucher.get(k) for k in (
                    "date", "voucher_type", "party_ledger", "narration",
                    "reference", "entries")},
                 "is_optional": True, "auto_create_masters": False,
                 "_fingerprint": voucher_fingerprint(voucher, company_id)},
                idempotency_key=f"mobile-approve:{voucher_id}",
                user_id=puser["id"],
                charge_key=f"mobile-approve:{voucher_id}",
                credits_charged=0)
        except PlatformError as exc:
            try:
                service.refund_usage(
                    workspace["id"], f"mobile-approve:{voucher_id}", 0,
                    reason="voucher could not be queued")
            except Exception:
                pass
            return self._mobile_error(exc.message, exc.status)
        voucher["status"] = "processing"
        voucher["job_id"] = job["id"]
        voucher["error"] = None
        _mobile_save_vouchers(workspace["id"], vouchers)
        return self._send_json_raw(
            _mobile_voucher_view(voucher, workspace["id"]))


    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_DELETE(self):
        # Queue cancel (and any platform DELETE) must answer JSON —
        # never the base class 501 / dropped connection.
        _user = self._begin_request()
        _lock = _workspace_lock(workspace_id_for_user(_user)) if _user else threading.RLock()
        with _lock:
            tokens = bind_request_workspace(_user)
            try:
                path = urlparse(self.path).path
                if path.startswith("/api/platform/"):
                    return self._handle_platform("DELETE")
                return self._send_error(
                    "Not found.", status=404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                traceback.print_exc()
                try:
                    return self._send_error(
                        "Something went wrong. Please retry.", status=500)
                except Exception:
                    pass
            finally:
                reset_workspace(tokens)

    _SLOW_PATHS = ("/api/parse", "/api/parse/batch", "/api/push",
                   "/api/create_ledger", "/api/ai/copilot", "/api/ai/entry",
                   "/api/ai/transcribe", "/api/ai/engine-test", "/api/sample/load")

    def _begin_request(self):
        self._security_headers_sent = False
        self.connection.settimeout(120)
        _REQ.begun = False
        _REQ.local_mode = _is_local_mode(self)
        user = self._current_user()
        # Automatic default workspace: existing users without one are
        # provisioned on their next request, whatever they signed in
        # with. Runs before workspace binding so state, credits and
        # clients all resolve to the same workspace.
        user = _auto_provision_workspace(
            user, client_ip=str(self.client_address[0]))
        _REQ.user = user
        _REQ.user_key = _user_key(user) if user else "anon"
        _REQ.begun = True
        return user

    def do_GET(self):
        # Serialise within a workspace (load-modify-save state files);
        # different workspaces still run fully in parallel. Anonymous
        # requests take no lock, so they cannot stall a workspace.
        _user = self._begin_request()
        _lock = _workspace_lock(workspace_id_for_user(_user)) if _user else threading.RLock()
        with _lock:
            tokens = bind_request_workspace(_user)
            try:
                return self._do_GET()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                traceback.print_exc()
                try:
                    return self._send_error("Something went wrong. Please retry.", status=500)
                except Exception:
                    pass
            finally:
                reset_workspace(tokens)

    def _do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/admin", "/admin.html"):
            return self._serve_file(WORKSPACE_ROOT / "web" / "static" / "admin.html",
                                    "text/html; charset=utf-8")
        if path in ("/privacy", "/privacy.html", "/terms", "/terms.html",
                    "/support", "/support.html"):
            page = path.strip("/").replace(".html", "") + ".html"
            return self._serve_file(
                WORKSPACE_ROOT / "web" / "static" / page,
                "text/html; charset=utf-8")
        if path in ("/connector", "/connector.html", "/download"):
            return self._serve_file(
                WORKSPACE_ROOT / "web" / "static" / "connector.html",
                "text/html; charset=utf-8")
        if path.startswith("/api/parse/jobs/"):
            user = self._require_auth()
            if not user:
                return
            job_id = path.rsplit("/", 1)[-1]
            with _PARSE_JOBS_LOCK:
                job = _PARSE_JOBS.get(job_id)
                # prune finished jobs older than an hour
                _cutoff = time.time() - 3600
                for _k in [k for k, v in _PARSE_JOBS.items()
                           if v.get("done") and v.get("created", 0) < _cutoff]:
                    _PARSE_JOBS.pop(_k, None)
            if not job or job.get("workspace_id") != current_workspace_id():
                return self._send_error("Parse job not found.", status=404)
            if not job.get("done"):
                return self._send_json(
                    {"success": True, "status": "processing",
                     "job_id": job_id,
                     "poll_url": f"/api/parse/jobs/{job_id}"}, status=202)
            return self._send_json(job.get("payload") or
                                   {"success": False,
                                    "error": "Parsing failed."},
                                   status=job.get("status_code") or 200)

        if path == "/api/connector/info":
            for exe_candidate in (
                WORKSPACE_ROOT / "web" / "static" / "downloads" / "TallyBridge-Connector.exe",
                WORKSPACE_ROOT / "connector_agent" / "dist" / "TallyBridge-Connector.exe",
            ):
                if exe_candidate.is_file():
                    raw = exe_candidate.read_bytes()
                    return self._send_json_raw({
                        "filename": exe_candidate.name,
                        "version": "1.0.0",
                        "size_bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                        "signed": False,
                        "kind": "windows-standalone-exe",
                    })
            from connector_agent.bundle import bundle_info
            return self._send_json_raw(
                bundle_info(self._connector_origin()))
        if path == "/api/connector/download":
            for exe_candidate in (
                WORKSPACE_ROOT / "web" / "static" / "downloads" / "TallyBridge-Connector.exe",
                WORKSPACE_ROOT / "connector_agent" / "dist" / "TallyBridge-Connector.exe",
            ):
                if exe_candidate.is_file():
                    data = exe_candidate.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header(
                        "Content-Disposition",
                        f'attachment; filename="{exe_candidate.name}"')
                    self.send_header(
                        "X-Bundle-SHA256",
                        hashlib.sha256(data).hexdigest())
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                    return
            from connector_agent.bundle import BUNDLE_NAME, build_bundle
            data = build_bundle(self._connector_origin())
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(data)))
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{BUNDLE_NAME}"')
            self.send_header(
                "X-Bundle-SHA256",
                hashlib.sha256(data).hexdigest())
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path.startswith("/api/platform/"):
            return self._handle_platform("GET")
        if path.startswith("/api/mobile/"):
            return self._handle_mobile("GET")
        if path in ("/health", "/api/health"):
            service, _slot = _platform()
            return self._send_json_raw({
                "status": "ok", "ok": True, "service": "TallyBridge AI",
                "platform": {
                    "admin_configured": bool(_platform_admin_token()),
                    "signing_secret_ephemeral": bool(
                        getattr(service, "signing_secret_is_ephemeral", False)),
                },
                "ocr_available": bool(
                    __import__("ai_parser").HAS_RAPIDOCR)})

        # Static assets
        if path == "/" or path == "/index.html":
            return self._serve_file(WORKSPACE_ROOT / "web" / "static" / "index.html", "text/html; charset=utf-8")

        if path.startswith("/static/"):
            rel_path = path[len("/static/"):]
            static_root = WORKSPACE_ROOT / "web" / "static"
            local_file = _safe_resolve(static_root, rel_path)
            if local_file and local_file.is_file():
                mime, _ = mimetypes.guess_type(str(local_file))
                return self._serve_file(local_file, mime or "application/octet-stream")

        # Auth Endpoints
        if path == "/api/auth/me":
            user = self._current_user()
            web_id, web_sec = _get_google_oauth_creds("web")
            desk_id, desk_sec = _get_google_oauth_creds("desktop")
            service, _slot = _platform()
            _headers = None
            if user and user.get("provider") != "demo" and user.get("workspace_id"):
                # Persist the auto-provisioned / switched workspace.
                _headers = [self._session_cookie_header(_sign_session(user))]
            return self._send_json({
                "success": True,
                "authenticated": user is not None,
                "user": user,
                "account": self._account_summary(user),
                "oauth_configured": bool((web_id and web_sec) or (desk_id and desk_sec)),
                "demo_available": _demo_auth_allowed(self),
                "signup_available": True,
                "email_login_available": True,
                "starter_credits": 0,
                "payments_live": __import__("platform.payments", fromlist=["payments_live"]).payments_live(),
                "support": _support_contact(),
                "mail_delivery": service.mailer.delivery_label,
                "local_mode": bool(getattr(_REQ, "local_mode", False)),
            }, extra_headers=_headers)

        if path == "/api/auth/google/login":
            cid, csec = _get_google_oauth_creds("web")
            if not cid or not csec:
                return self._redirect("/?auth_error=" + quote("Sign-in is not available right now. Please contact your administrator."))
            redirect_uri = self._get_google_redirect_uri()
            oauth_state = _create_oauth_state(flow="web")
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": oauth_state,
                "access_type": "offline",
                "prompt": "select_account",
            })
            return self._redirect(auth_url)

        if path == "/api/auth/google/poll":
            qs = parse_qs(parsed.query)
            login_id = (qs.get("login_id") or [""])[0].strip()
            entry = _PENDING_DESKTOP_LOGINS.get(login_id)
            if not entry:
                return self._send_json({"success": True, "authenticated": False})
            if entry.get("exp", 0) < time.time():
                _PENDING_DESKTOP_LOGINS.pop(login_id, None)
                return self._send_json({"success": True, "authenticated": False, "expired": True})
            user = entry.get("user")
            if user:
                _PENDING_DESKTOP_LOGINS.pop(login_id, None)
                token = _sign_session(user)
                return self._send_json(
                    {"success": True, "authenticated": True, "user": user},
                    extra_headers=[self._session_cookie_header(token)],
                )
            return self._send_json({"success": True, "authenticated": False})

        if path == "/api/auth/google/callback":
            qs = parse_qs(parsed.query)
            err = (qs.get("error") or [""])[0]
            if err:
                return self._redirect("/?auth_error=" + quote("Sign-in was cancelled. Please try again."))
            code = (qs.get("code") or [""])[0]
            oauth_state = (qs.get("state") or [""])[0]
            state_meta = _consume_oauth_state(oauth_state) if oauth_state else None
            if not code or not state_meta:
                return self._redirect("/?auth_error=" + quote("Sign-in expired. Please try again."))

            flow = state_meta.get("flow", "web")
            login_id = state_meta.get("login_id", "")
            cid, csec = _get_google_oauth_creds(flow)
            if not cid or not csec:
                return self._redirect("/?auth_error=" + quote("Sign-in is not available right now. Please contact your administrator."))
            try:
                user = _exchange_google_code(code, self._get_google_redirect_uri(), cid, csec)
            except Exception as e:
                return self._redirect("/?auth_error=" + quote("Sign-in failed. Please try again."))
            # Automatic default workspace on Google sign-in/signup.
            user = _auto_provision_workspace(
                user, client_ip=str(self.client_address[0]))

            if flow == "desktop" and login_id:
                _PENDING_DESKTOP_LOGINS[login_id] = {"user": user, "exp": time.time() + 300}
                template = WORKSPACE_ROOT / "web" / "static" / "desktop-signin.html"
                html_ok = template.read_text(encoding="utf-8").replace(
                    "__ACCOUNT_EMAIL__", escape_html(user.get("email") or "")
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_ok)))
                self.end_headers()
                self.wfile.write(html_ok)
                return

            token = _sign_session(user)
            return self._redirect("/", extra_headers=[self._session_cookie_header(token)])

        # API Endpoints
        if path == "/api/status":
            if not self._require_auth():
                return
            return self._send_json({"success": True, "data": check_tally_status()})

        if path == "/api/push/jobs":
            # Poll connector jobs queued by web post: queued ->
            # claimed -> completed/failed, with balance + connector
            # truth. Completed fingerprints are recorded server-side
            # so a cleared browser cannot duplicate-post.
            user = self._require_auth()
            if not user:
                return
            puser, workspace = _resolve_platform_workspace(user)
            if not workspace:
                return self._send_error(
                    "This account has no workspace yet.", status=403)
            service, _ = _platform()
            wanted = {x.strip() for x in
                      (parse_qs(parsed.query).get("ids") or [""])[0]
                      .split(",") if x.strip()}
            jobs = service.list_jobs(workspace["id"], limit=500)
            out = []
            for job in jobs:
                if wanted and job["id"] not in wanted:
                    continue
                payload = job.get("payload") or {}
                if job["status"] == "completed" and payload.get(
                        "_fingerprint"):
                    try:
                        record_completed(
                            [payload["_fingerprint"]],
                            path=company_registry_path(job["company_id"]))
                    except Exception:
                        pass
                out.append({
                    "job_id": job["id"], "status": job["status"],
                    "company": job["company_id"],
                    "client_index": payload.get("_client_index"),
                    "reference": (payload.get("voucher") or {}).get(
                        "reference"),
                    "error": job.get("error") or "",
                    "result": job.get("result"),
                    "completed_at": job.get("completed_at"),
                    "credits_charged": job.get("credits_charged") or 0,
                    "job_type": job.get("job_type"),
                    "company_id": job.get("company_id"),
                    "created_at": job.get("created_at"),
                    "queue_expires_at": job.get("queue_expires_at"),
                })
            return self._send_json({
                "success": True, "jobs": out,
                "workspace_id": workspace["id"],
                "credit_balance": 0,
                "connector": _connector_summary(user),
            })

        if path == "/api/samples":
            if not self._require_demo():
                return
            return self._handle_get_samples()

        if path == "/api/user/history":
            user = self._require_auth()
            if not user:
                return
            return self._send_json({"success": True, **_get_user_history(user)})

        if path == "/api/masters":
            if not self._require_auth():
                return
            if self._is_demo_user():
                masters = list(_mock_masters)
            elif not getattr(_REQ, "local_mode", False):
                # Hosted: Tally is on the customer's PC — serve the
                # connector-synced cache, never probe localhost:9000.
                cache = _cached_masters(self._current_user())
                masters = (cache or {}).get("masters") or []
                return self._send_json({
                    "success": True, "masters": sorted(masters),
                    "masters_count": len(masters),
                    "synced_at": (cache or {}).get("synced_at"),
                    "company_id": (cache or {}).get("company_id")})
            else:
                try:
                    masters = get_tally_client().fetch_master_ledgers() or []
                except Exception:
                    masters = []
            return self._send_json({"success": True, "masters": sorted(masters)})

        if path == "/health":
            return self._send_json({"status": "ok", "service": "TallyBridge AI"})

        if path == "/manifest.json":
            return self._serve_file(WORKSPACE_ROOT / "web" / "static" / "manifest.json", "application/manifest+json")

        if path == "/api/tds/sections":
            return self._send_json({"success": True, "sections": TDS_SECTIONS})

        if path == "/api/rules":
            if not self._require_auth():
                return
            return self._send_json({"success": True, "rules": load_rules()})

        # Fallback 404
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"Not Found")

    def do_POST(self):
        _user = self._begin_request()
        path = urlparse(self.path).path
        # Slow calls (upload parse, Tally push, cloud AI) must not hold the
        # workspace lock and stall every other user in the workspace;
        # their state writes are atomic per file.
        slow = path in self._SLOW_PATHS
        _lock = (_workspace_lock(workspace_id_for_user(_user))
                 if _user and not slow else threading.RLock())
        with _lock:
            tokens = bind_request_workspace(_user)
            try:
                return self._do_POST()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                traceback.print_exc()
                try:
                    return self._send_error("Something went wrong. Please retry.", status=500)
                except Exception:
                    pass
            finally:
                reset_workspace(tokens)

    def _do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/platform/"):
            return self._handle_platform("POST")
        if path.startswith("/api/mobile/"):
            return self._handle_mobile("POST")

        _public = path.startswith("/api/auth/") or path in ("/health",)
        if not _public and not self._current_user():
            # Never read a (potentially 200MB) body for anonymous callers.
            self.close_connection = True
            return self._send_error("Please sign in to continue.", status=401)
        if self._is_demo_user() and not _rate_ok("demo:" + _user_key(self._current_user()),
                                                  limit=240, window=60):
            return self._send_error("Demo is busy — please wait a moment and retry.", status=429)

        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return self._send_error("Invalid Content-Length", status=400)
        if content_length < 0:
            return self._send_error("Invalid Content-Length", status=400)
        _cap = 64 * 1024 if _public else MAX_POST_BYTES
        if content_length > _cap:
            self.close_connection = True
            return self._send_error("Request body too large", status=413)
        post_data = self.rfile.read(content_length)

        try:
            body = json.loads(post_data.decode("utf-8")) if post_data else {}
        except Exception:
            return self._send_error("Invalid JSON body", status=400)
        if not isinstance(body, dict):
            return self._send_error("Request body must be a JSON object.", status=400)
        _bad = _validate_body_types(path, body)
        if _bad:
            return self._send_error(_bad, status=400)

        if path == "/api/auth/google/start-desktop":
            cid, csec = _get_google_oauth_creds("desktop")
            if not cid or not csec:
                return self._send_error(
                    "Sign-in is not available right now. Please contact your administrator.",
                    status=400,
                )
            login_id = secrets.token_urlsafe(24)
            _PENDING_DESKTOP_LOGINS[login_id] = {"user": None, "exp": time.time() + 300}
            oauth_state = _create_oauth_state(flow="desktop", login_id=login_id)
            redirect_uri = self._get_google_redirect_uri()
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": oauth_state,
                "access_type": "offline",
                "prompt": "select_account",
            })
            try:
                webbrowser.open(auth_url)
            except Exception:
                pass
            return self._send_json({"success": True, "login_id": login_id, "auth_url": auth_url})

        if path == "/api/auth/config":
            user = self._require_auth()
            if not user:
                return
            if not _is_admin(user):
                return self._send_error("Sign-in settings can only be changed by your administrator.", status=403)
            cid = str(body.get("google_client_id", "")).strip()
            if cid and not cid.endswith(".apps.googleusercontent.com"):
                return self._send_error("Invalid Google Client ID. It should end with '.apps.googleusercontent.com'.")
            _save_google_client_id(cid)
            return self._send_json({"success": True, "google_client_id": _get_google_client_id()})

        if path == "/api/auth/google":
            credential = str(body.get("credential", "")).strip()
            if not credential:
                return self._send_error("Missing Google ID credential.")
            cid = _get_google_client_id()
            if not cid:
                return self._send_error("Sign-in is not available right now. Please contact your administrator.")
            try:
                user = _verify_google_id_token(credential, cid)
            except Exception as e:
                return self._send_error(str(e), status=401)
            user = _auto_provision_workspace(
                user, client_ip=str(self.client_address[0]))
            token = _sign_session(user)
            return self._send_json(
                {"success": True, "authenticated": True, "user": user},
                extra_headers=[self._session_cookie_header(token)],
            )


        if path == "/api/account/create-workspace":
            from platform.errors import PlatformError
            user = self._require_auth()
            if not user:
                return
            if user.get("provider") == "demo":
                return self._send_error(
                    "Demo already has its own workspace.", status=403)
            service, _ = _platform()
            try:
                result = service.ensure_workspace_for_email(
                    user.get("email") or "", user.get("name") or "",
                    body.get("workspace_name") or "",
                    client_ip=str(self.client_address[0]),
                    device_fingerprint=str(body.get("device_id") or "")[:200])
            except PlatformError as exc:
                return self._send_error(exc.message, status=exc.status)
            refreshed = {**user, "workspace_id": result["workspace_id"]}
            return self._send_json(
                {"success": True, **result,
                 "account": self._account_summary(refreshed)},
                extra_headers=[self._session_cookie_header(
                    _sign_session(refreshed))])

        if path in ("/api/account/workspaces/create",
                    "/api/account/workspaces/switch",
                    "/api/account/clients/create",
                    "/api/account/clients/switch"):
            from platform.errors import PlatformError
            user = self._require_auth()
            if not user:
                return
            if user.get("provider") == "demo":
                return self._send_error(
                    "Demo is restricted to the demo workspace. "
                    "Sign up to create workspaces and clients.",
                    status=403)
            service, _ = _platform()
            puser, workspace = _resolve_platform_workspace(user)
            if not puser or not workspace:
                return self._send_error(
                    "No workspace yet — sign in again and one is "
                    "created automatically.", status=403)
            try:
                if path == "/api/account/workspaces/create":
                    created = service.create_additional_workspace(
                        puser["id"], str(body.get("name") or ""))
                    refreshed = {**user, "workspace_id": created["id"]}
                    return self._send_json(
                        {"success": True,
                         "workspace": {"id": created["id"],
                                       "name": created["name"],
                                       "credit_balance": 0},
                         "message": "Workspace created — absolutely free to use, "
                                    "no credits and no charges."},
                        extra_headers=[self._session_cookie_header(
                            _sign_session(refreshed))])
                if path == "/api/account/workspaces/switch":
                    wanted = str(body.get("workspace_id") or "")
                    mine = service.user_workspaces(puser["id"])
                    target = next((w for w in mine
                                   if w["id"] == wanted), None)
                    if not target:
                        return self._send_error(
                            "You are not a member of that workspace.",
                            status=403)
                    refreshed = {**user, "workspace_id": target["id"]}
                    return self._send_json(
                        {"success": True,
                         "workspace": {"id": target["id"],
                                       "name": target["name"]}},
                        extra_headers=[self._session_cookie_header(
                            _sign_session(refreshed))])
                if path == "/api/account/clients/create":
                    client = service.create_client(
                        workspace["id"], puser["id"],
                        str(body.get("name") or ""))
                    _save_ws_settings(selected_client=client["name"],
                                      selected_client_id=client["id"])
                    return self._send_json(
                        {"success": True, "client": client,
                         "clients": service.list_clients(
                             workspace["id"], puser["id"]),
                         "selected_client": client["name"]})
                # clients/switch: by id or exact name, scoped to the
                # current workspace only.
                clients = service.list_clients(workspace["id"],
                                               puser["id"])
                wanted_id = str(body.get("client_id") or "")
                wanted_name = str(body.get("name") or "").strip()
                if not wanted_id and not wanted_name:
                    _save_ws_settings(selected_client="",
                                      selected_client_id="")
                    return self._send_json(
                        {"success": True, "selected_client": "",
                         "clients": clients})
                target = next(
                    (c for c in clients
                     if c["id"] == wanted_id
                     or c["name"].lower() == wanted_name.lower()), None)
                if not target:
                    return self._send_error(
                        "That client is not in this workspace.",
                        status=403)
                _save_ws_settings(selected_client=target["name"],
                                  selected_client_id=target["id"])
                return self._send_json(
                    {"success": True, "client": target,
                     "clients": clients,
                     "selected_client": target["name"]})
            except PlatformError as exc:
                return self._send_error(exc.message, status=exc.status)

        if path == "/api/auth/email/login":
            from platform.errors import PlatformError
            email = str(body.get("email") or "").strip().lower()
            if not _rate_ok(f"email-login:{self.client_address[0]}:{email}",
                            limit=10, window=300):
                return self._send_error(
                    "Too many sign-in attempts. Wait and retry.", status=429)
            service, _ = _platform()
            try:
                puser = service.verify_user_password(
                    email, body.get("password") or "")
            except PlatformError as exc:
                return self._send_error(exc.message, status=exc.status)
            workspaces = service.user_workspaces(puser["id"])
            if not workspaces:
                # Existing account, no workspace yet: provision the
                # default automatically instead of a dead end.
                ensured = service.ensure_workspace_for_email(
                    puser["email"], puser.get("display_name") or "", "",
                    client_ip=str(self.client_address[0]),
                    device_fingerprint=str(body.get("device_id") or "")[:200])
                workspaces = service.user_workspaces(puser["id"])
            workspace_id = workspaces[0]["id"] if workspaces else ""
            user = {
                "sub": puser["id"], "email": puser["email"],
                "name": puser.get("display_name") or puser["email"],
                "picture": "", "provider": "email",
                "email_verified": bool(puser.get("email_verified")),
                "workspace_id": workspace_id,
                "pwd_at": service.credential_updated_at(puser["id"]) or "",
            }
            token = _sign_session(user)
            return self._send_json(
                {"success": True, "authenticated": True, "user": user,
                 "account": self._account_summary(user)},
                extra_headers=[self._session_cookie_header(token)],
            )

        if path == "/api/auth/change-password":
            from platform.errors import PlatformError
            user = self._require_auth()
            if not user:
                return
            if user.get("provider") == "demo":
                return self._send_error(
                    "Demo has no password to change.", status=403)
            puser = _platform_user_for_session(user)
            if not puser:
                return self._send_error(
                    "This account has no workspace yet. Sign up first.",
                    status=403)
            service, _ = _platform()
            try:
                result = service.change_password(
                    puser["id"], body.get("current_password"),
                    body.get("new_password"))
            except PlatformError as exc:
                return self._send_error(exc.message, status=exc.status)
            # Reissue this session with the new credential timestamp;
            # every other email session is now invalid.
            refreshed = {**user, "provider": "email",
                         "pwd_at": service.credential_updated_at(
                             puser["id"]) or ""}
            token = _sign_session(refreshed)
            return self._send_json(
                {"success": True, **result},
                extra_headers=[self._session_cookie_header(token)],
            )

        if path == "/api/auth/demo":
            if not _demo_auth_allowed(self):
                return self._send_error("Demo is not available here. Please sign in or sign up.", status=403)
            if not _rate_ok("demo-auth:" + str(self.client_address[0]), limit=20, window=3600):
                return self._send_error("Too many demo sessions from here — please wait and retry.", status=429)
            visitor = "demo-" + secrets.token_hex(6)
            user = {
                "sub": visitor,
                "email": "local@tallybridge.ai",
                "name": "Demo workspace",
                "picture": "",
                "provider": "demo",
                "workspace_id": visitor,
            }
            token = _sign_session(user)
            return self._send_json(
                {"success": True, "authenticated": True, "user": user},
                extra_headers=[self._session_cookie_header(token)],
            )

        if path == "/api/auth/logout":
            cookie_hdr = self.headers.get("Cookie", "")
            if cookie_hdr:
                c = SimpleCookie()
                try:
                    c.load(cookie_hdr)
                    morsel = c.get(SESSION_COOKIE_NAME)
                    if morsel and morsel.value:
                        _revoke_token(morsel.value)
                except Exception:
                    pass
            return self._send_json(
                {"success": True, "authenticated": False},
                extra_headers=[self._session_cookie_header("", max_age=0)],
            )

        if path == "/api/user/history/clear":
            user = self._require_auth()
            if not user:
                return
            _clear_user_history(user)
            return self._send_json({"success": True, "items": [], "counts": {"all": 0, "pdf": 0, "image": 0, "excel": 0, "csv": 0, "other": 0}})

        if path == "/api/company/acl":
            user = self._require_auth()
            if not user:
                return
            if not _is_admin(user) or self._is_demo_user(user):
                return self._send_error("Only a workspace administrator can bind companies.", status=403)
            companies = body.get("companies")
            if not isinstance(companies, list):
                return self._send_error("Provide the list of companies for this workspace.")
            bound = _bind_workspace_companies(current_workspace_id(), companies)
            return self._send_json({"success": True, "companies": bound})

        if path == "/api/company/select":
            user = self._require_auth()
            if not user:
                return
            if self._is_demo_user(user):
                return self._send_error("Demo uses the demo company only.", status=403)
            chosen = (body.get("company") or "").strip()
            if not chosen:
                return self._send_error("Company name is required.")
            if not getattr(_REQ, "local_mode", False):
                _sync_platform_companies(user)
                acl = _workspace_companies_acl() or []
                if chosen not in acl:
                    return self._send_error(
                        "That company is not registered to this workspace "
                        "yet. Register it yourself in Connect Tally "
                        "(company name exactly as in Tally), then select "
                        "it again.", status=403)
            _save_ws_settings(selected_company=chosen)
            return self._send_json({"success": True, "data": check_tally_status()})

        if path == "/api/mock/toggle":
            if not self._require_demo():
                return
            return self._handle_toggle_mock(body)

        if path == "/api/sample/load":
            if not self._require_demo():
                return
            return self._handle_load_sample(body)

        if path == "/api/parse":
            if not self._require_auth():
                return
            return self._handle_parse_file(body)

        if path == "/api/validate":
            if not self._require_auth():
                return
            return self._handle_validate(body)

        if path == "/api/push":
            if not self._require_auth():
                return
            return self._handle_push_to_tally(body)

        if path == "/api/create_ledger":
            if not self._require_auth():
                return
            return self._handle_create_ledger(body)

        if path == "/api/export/excel":
            if not self._require_auth():
                return
            return self._handle_export_excel(body)

        if path == "/api/parse/batch":
            if not self._require_auth():
                return
            return self._handle_parse_batch(body)

        if path == "/api/gst/audit":
            if not self._require_auth():
                return
            return self._handle_gst_audit(body)

        if path == "/api/gst/validate-gstin":
            if not self._require_auth():
                return
            return self._send_json({"success": True, **validate_gstin(body.get("gstin", ""))})

        if path == "/api/gst/reconcile":
            if not self._require_auth():
                return
            return self._handle_gst_reconcile(body)

        if path == "/api/gst/reconcile/export":
            if not self._require_auth():
                return
            return self._handle_gst_reconcile_export(body)

        if path == "/health":
            return self._send_json({"status": "ok", "service": "TallyBridge AI"})

        if path == "/manifest.json":
            return self._serve_file(WORKSPACE_ROOT / "web" / "static" / "manifest.json", "application/manifest+json")

        if path == "/api/tds/sections":
            return self._send_json({"success": True, "sections": TDS_SECTIONS})

        if path == "/api/rules":
            if not self._require_auth():
                return
            return self._handle_add_rule(body)

        if path == "/api/rules/delete":
            if not self._require_auth():
                return
            ok = delete_rule((body.get("id") or "").strip())
            return self._send_json({"success": ok, "rules": load_rules()})

        if path == "/api/mis/analytics":
            if not self._require_auth():
                return
            return self._handle_mis_analytics(body)

        if path == "/api/tds/detect":
            if not self._require_auth():
                return
            return self._send_json({"success": True, **detect_tds_candidates(body.get("vouchers") or [])})

        if path == "/api/tds/apply":
            if not self._require_auth():
                return
            try:
                updated = apply_tds_to_voucher(
                    body.get("voucher") or {},
                    section_code=body.get("section_code", "194J_PROF"),
                    custom_rate=body.get("custom_rate"),
                )
                return self._send_json({"success": True, "voucher": updated})
            except ValueError as exc:
                return self._send_error(str(exc))

        if path == "/api/eway/check":
            if not self._require_auth():
                return
            return self._send_json({"success": True, "items": check_eway_bill_readiness(body.get("vouchers") or [])})

        if path == "/api/eway/json":
            if not self._require_auth():
                return
            eway_payload = generate_eway_bill_json(
                body.get("voucher") or {},
                from_gstin=body.get("from_gstin", "27AAACH7409R1Z1"),
                from_pincode=body.get("from_pincode", "400001"),
                to_gstin=body.get("to_gstin", "URP"),
                to_pincode=body.get("to_pincode", "400001"),
                transporter_name=body.get("transporter_name", ""),
                vehicle_no=body.get("vehicle_no", ""),
                hsn_code=body.get("hsn_code", "9983"),
            )
            return self._send_json({"success": True, "eway_json": eway_payload})

        if path == "/api/stuck-money/demo":
            if not self._require_demo():
                return
            return self._handle_stuck_money_demo()

        if path == "/api/stuck-money/evaluate":
            if not self._require_auth():
                return
            return self._handle_stuck_money_evaluate(body)

        if path == "/api/stuck-money/status":
            if not self._require_auth():
                return
            return self._handle_stuck_money_status(body)

        if path == "/api/stuck-money/export":
            if not self._require_auth():
                return
            return self._handle_stuck_money_export(body)

        if path == "/api/intake/demo":
            if not self._require_demo():
                return
            return self._handle_intake_demo(body)

        if path == "/api/intake/evaluate":
            if not self._require_auth():
                return
            return self._handle_intake_evaluate(body)

        if path == "/api/intake/accept":
            if not self._require_auth():
                return
            return self._handle_intake_accept(body)


        if path.startswith("/api/demo/"):
            if not self._require_demo():
                return
            return self._handle_ai_native(path, body)
        if path == "/api/ai/reset-decisions":
            if not self._require_demo():
                return
            return self._handle_ai_native(path, body)
        if path.startswith("/api/ai/") or path == "/api/clients":
            if not self._require_auth():
                return
            return self._handle_ai_native(path, body)

        if path.startswith("/api/phase2/"):
            if path.endswith("/demo"):
                if not self._require_demo():
                    return
            elif not self._require_auth():
                return
            return self._handle_phase2(path, body)

        if path.startswith("/api/phase3/"):
            if path.endswith("/demo"):
                if not self._require_demo():
                    return
            elif not self._require_auth():
                return
            return self._handle_phase3(path, body)

        if path.startswith("/api/phase4/"):
            if path.endswith("/demo"):
                if not self._require_demo():
                    return
            elif not self._require_auth():
                return
            return self._handle_phase4(path, body)

        if path.startswith("/api/phase5/"):
            if path.endswith("/demo"):
                if not self._require_demo():
                    return
            elif not self._require_auth():
                return
            return self._handle_phase5(path, body)

        if path.startswith("/api/phase6/"):
            if path.endswith("/demo"):
                if not self._require_demo():
                    return
            elif not self._require_auth():
                return
            return self._handle_phase6(path, body)

        if path == "/api/whatsapp/link":
            if not self._require_auth():
                return
            res = build_whatsapp_link(
                phone=body.get("phone", ""),
                template_type=body.get("template_type", "payment_reminder"),
                party_name=body.get("party_name", "Customer"),
                amount=float(body.get("amount", 0.0) or 0.0),
                date=body.get("date", ""),
                reference=body.get("reference", ""),
                company_name=body.get("company_name") or _selected_company() or "Our Company",
            )
            return self._send_json({"success": True, **res})

        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"Unknown API endpoint")

    # -- AI-native layer + unified demo / client master -------------------
    def _ai_workspaces(self):
        out = {}
        for label, fn in (("GST month-end", phase3_list_workspaces),
                          ("Income tax / TDS", phase4_list_workspaces),
                          ("Balance sheet", phase5_list_workspaces),
                          ("Exports", phase6_list_workspaces)):
            try:
                out[label] = fn() or []
            except Exception:
                out[label] = []
        return out

    def _client_master(self):
        names = []
        def add(n):
            n = str(n or "").strip()
            if n and n not in names:
                names.append(n)
        for n in load_ai_state().get("clients", []):
            add(n)
        try:
            for n in phase2_queue().get("summary", {}).get("clients", []):
                add(n)
        except Exception:
            pass
        for rows in self._ai_workspaces().values():
            for ws in rows:
                add(ws.get("client"))
        return sorted(names)

    def _load_all_demo(self):
        # Demo workspace directory only (bound by _require_demo caller).
        load_phase2_demo()
        for fn in (phase3_load_demo, phase4_load_demo, phase5_load_demo, phase6_load_demo):
            try:
                fn()
            except Exception:
                pass

    def _handle_ai_native(self, path: str, body: Dict):
        if self._is_demo_user():
            body = {**body, "cloud_consent": False, "gemini_consent": False,
                    "openrouter_consent": False}
        try:
            if path == "/api/demo/load":
                reset_decisions()  # demo decisions never leak into the next session
                self._load_all_demo()
                q = phase2_queue()
                return self._send_json({"success": True, "demo": True, "clients": self._client_master(),
                                        "queue_summary": q.get("summary", {})})
            if path == "/api/demo/clear":
                self._clear_demo_state()  # restores real workspace snapshot
                return self._send_json({"success": True, "demo": False, "clients": self._client_master()})
            if path == "/api/clients":
                name = str(body.get("name") or "").strip()
                user = self._current_user()
                if (user and user.get("provider") != "demo"
                        and not getattr(_REQ, "local_mode", False)):
                    # Real users: clients are scoped to the current
                    # workspace in the platform DB — never shared
                    # across workspaces.
                    from platform.errors import PlatformError
                    service, _ = _platform()
                    puser, workspace = _resolve_platform_workspace(user)
                    if puser and workspace:
                        try:
                            if name:
                                client = service.create_client(
                                    workspace["id"], puser["id"], name)
                                _save_ws_settings(
                                    selected_client=client["name"],
                                    selected_client_id=client["id"])
                            clients = service.list_clients(
                                workspace["id"], puser["id"])
                        except PlatformError as exc:
                            return self._send_error(exc.message,
                                                    status=exc.status)
                        return self._send_json({
                            "success": True,
                            "clients": [c["name"] for c in clients],
                            "client_records": clients,
                            "selected_client": _ws_settings().get(
                                "selected_client") or ""})
                # Demo / local / unprovisionable: legacy client list
                # inside the bound workspace directory only.
                if name:
                    st = load_ai_state()
                    if name not in st["clients"]:
                        st["clients"].append(name)
                        save_ai_state(st)
                return self._send_json({"success": True, "clients": self._client_master()})
            if path == "/api/ai/status":
                q = phase2_queue()
                inbox = build_agent_inbox(q, self._ai_workspaces(),
                                          client_filter=str(body.get("client") or ""))
                return self._send_json({"success": True, "mode": ai_mode_label(),
                                        "brief": morning_brief(q, inbox),
                                        "pending_decisions": inbox["pending_count"],
                                        "clients": self._client_master()})
            if path == "/api/ai/voice/status":
                import local_whisper as _lw
                return self._send_json({"success": True, **_lw.status()})
            if path == "/api/ai/transcribe":
                import base64 as _b64
                import local_whisper as _lw
                if not _lw.is_available():
                    return self._send_error(
                        "Local Whisper is not installed on this server.", status=503)
                raw_b64 = str(body.get("audio_base64") or "")
                if not raw_b64:
                    return self._send_error("Missing audio_base64.", status=400)
                if len(raw_b64) > int(_lw.MAX_AUDIO_BYTES * 1.4):
                    return self._send_error("Audio recording is too large (max 10 MB).", status=413)
                try:
                    audio_bytes = _b64.b64decode(raw_b64, validate=False)
                except Exception:
                    return self._send_error("Invalid audio encoding.", status=400)
                try:
                    out = _lw.transcribe_audio(
                        audio_bytes, mime_type=str(body.get("mime_type") or "audio/webm"))
                except ValueError as exc:
                    return self._send_error(str(exc), status=400)
                except Exception as exc:
                    return self._send_error(f"Local transcription failed: {exc}", status=500)
                return self._send_json(out)
            if path == "/api/ai/engine-test":
                if self._is_demo_user():
                    return self._send_error("Cloud AI is not available in the demo. Sign in to use it.", status=403)
                import llm_intent as _llm
                _g, _o = _ai_consent_flags(self._current_user(), body, "ai_entry")
                return self._send_json(_llm.test_connection(
                    gemini_consent=_g, openrouter_consent=_o))
            if path == "/api/ai/cancel":
                rid = str(body.get("request_id") or "")[:80]
                with _AI_CANCEL_LOCK:
                    ev = _AI_CANCEL_EVENTS.get(_ai_cancel_key(rid))
                if ev is not None:
                    ev.set()
                return self._send_json({"success": True, "cancelled": ev is not None,
                                        "message": "Cancel signalled server-side — the provider "
                                                   "call is abandoned and its result discarded."
                                                   if ev is not None else
                                                   "No in-flight AI request with that id."})
            if path == "/api/ai/copilot":
                # Included in parsing/review: access-gated, no credit
                # charge. Only posting a voucher charges a credit.
                _charge_err = _platform_require_access(self._current_user())
                if _charge_err:
                    return self._send_error(_charge_err[1], status=_charge_err[0])
                _g, _o = _ai_consent_flags(self._current_user(), body, "ai_entry")
                q = phase2_queue()
                rid = str(body.get("request_id") or "")
                _ev = _ai_cancel_event(rid)
                try:
                    ans = copilot_answer(str(body.get("query") or ""), q, self._ai_workspaces(),
                                         client_filter=str(body.get("client") or ""),
                                         learned=load_ai_state().get("learned", []),
                                         gemini_consent=_g, openrouter_consent=_o,
                                         cancel_event=_ev)
                except Exception:
                    raise
                finally:
                    _ai_cancel_done(rid, _ev)
                return self._send_json({"success": True, **ans})
            if path == "/api/ai/entry":
                # AI drafting is included; charge happens only if/when
                # the resulting voucher posts to Tally.
                _charge_err = _platform_require_access(self._current_user())
                if _charge_err:
                    return self._send_error(_charge_err[1], status=_charge_err[0])
                _g, _o = _ai_consent_flags(self._current_user(), body, "ai_entry")
                rid = str(body.get("request_id") or "")
                _ev = _ai_cancel_event(rid)
                try:
                    parsed = parse_nl_entry(str(body.get("text") or ""),
                                            client=str(body.get("client") or ""),
                                            learned=load_ai_state().get("learned", []),
                                            gemini_consent=_g, openrouter_consent=_o,
                                            cancel_event=_ev)
                except Exception:
                    raise
                finally:
                    _ai_cancel_done(rid, _ev)
                prop = add_extract_proposal(parsed, str(body.get("text") or ""),
                                            client=str(body.get("client") or ""))
                return self._send_json({"success": bool(parsed.get("ok")),
                                        "extract_proposal_id": prop["id"] if prop else None,
                                        **parsed},
                                       status=200 if parsed.get("ok") else 400)
            if path == "/api/ai/learn":
                return self._send_json({"success": True, **learn_rule(
                    str(body.get("pattern") or ""), str(body.get("ledger") or ""))})
            if path == "/api/ai/unlearn":
                return self._send_json({"success": True, **unlearn_rule(str(body.get("pattern") or ""))})
            if path == "/api/ai/reset-decisions":
                reset_decisions()
                return self._send_json({"success": True, "reset": True,
                                        "message": "Demo decisions cleared — proposals are back to pending."})
            if path == "/api/ai/decide-bulk":
                ids = [str(x) for x in (body.get("ids") or [])][:50]
                decision = str(body.get("decision") or "approved")
                # Server-side guard: bulk can never approve chase/send-type,
                # low-confidence, large or assumption-heavy proposals.
                inbox = build_agent_inbox(phase2_queue(), self._ai_workspaces())
                eligible = {a["id"] for a in inbox["actions"]
                            if a.get("bulk_eligible") and a.get("status") == "pending"}
                allowed = [aid for aid in ids if aid in eligible]
                skipped = [aid for aid in ids if aid not in eligible]
                for aid in allowed:
                    decide_action(aid, decision)
                msg = f"{len(allowed)} proposal{'s' if len(allowed) != 1 else ''} {decision} and logged. Nothing was sent."
                if skipped:
                    msg += f" {len(skipped)} skipped — bulk excludes chases, large amounts and assumption-heavy drafts; review those individually."
                return self._send_json({"success": True, "decided": len(allowed),
                                        "skipped": len(skipped), "decision": decision,
                                        "message": msg})
            if path == "/api/ai/inbox":
                q = phase2_queue()
                inbox = build_agent_inbox(q, self._ai_workspaces(),
                                          client_filter=str(body.get("client") or ""))
                return self._send_json({"success": True, **inbox,
                                        "brief": morning_brief(q, inbox),
                                        "followups": q.get("followups", []),
                                        "imports": q.get("imports", [])})
            if path == "/api/ai/decide":
                result = decide_action(str(body.get("id") or ""), str(body.get("decision") or ""),
                                       edited_draft=str(body.get("edited_draft") or ""),
                                       learn_pattern=str(body.get("learn_pattern") or ""),
                                       learn_ledger=str(body.get("learn_ledger") or ""))
                return self._send_json({"success": True, **result})
            return self._send_error("Unknown AI endpoint", status=404)
        except ValueError as exc:
            return self._send_error(str(exc))

    def _serve_file(self, filepath: Path, content_type: str):
        if not filepath.is_file():
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"File not found")
            return

        with open(filepath, "rb") as f:
            content = f.read()

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def _handle_get_samples(self):
        samples = []
        if SAMPLE_DIR.is_dir():
            for f in sorted(SAMPLE_DIR.iterdir()):
                if f.suffix.lower() in SUPPORTED_EXTENSIONS and not f.name.startswith("mock_"):
                    samples.append({
                        "name": f.name,
                        "size": f.stat().st_size,
                        "ext": f.suffix.lower(),
                        "category": "statement" if "statement" in f.name or "bank" in f.name else "invoice",
                    })
        return self._send_json({"success": True, "samples": samples})

    def _handle_toggle_mock(self, body: Dict):
        enable = body.get("enable")
        active = (not _is_mock()) if enable is None else bool(enable)
        _save_ws_settings(demo_active=active)
        set_mock_enabled(active)
        return self._send_json({"success": True, "demo_active": active, "status": check_tally_status()})

    def _handle_load_sample(self, body: Dict):
        sample_name = str(body.get("sample_name") or "").strip()
        ocr_engine = body.get("ocr_engine", "auto")
        sample_path = _safe_resolve(SAMPLE_DIR, sample_name)
        if not sample_path or not sample_path.is_file():
            return self._send_error(f"Sample file not found: {sample_name}")

        return self._process_file_path(sample_path, ocr_engine=("local" if self._is_demo_user() else ocr_engine), source="sample", cloud_consent=_consent_true(body.get("cloud_consent")) and not self._is_demo_user())

    def _handle_parse_file(self, body: Dict):
        filename = body.get("filename", "uploaded_doc").strip()
        b64_data = body.get("file_data", "")
        pdf_password = body.get("password") or body.get("pdf_password") or None
        ocr_engine = body.get("ocr_engine", "auto")

        if not b64_data:
            return self._send_error("No file data received.")

        # Strip data URL header if present (e.g. data:application/pdf;base64,...)
        if "," in b64_data:
            b64_data = b64_data.split(",", 1)[1]

        try:
            file_bytes = base64.b64decode(b64_data)
        except Exception as e:
            return self._send_error(f"Failed to decode base64 file data: {e}")

        # Sanitize filename
        safe_name = re.sub(r"[^\w\.\-]", "_", filename)
        saved_path = self._upload_dir() / safe_name
        with open(saved_path, "wb") as f:
            f.write(file_bytes)

        # Run the parse in a worker thread. Fast files (CSV/text PDF)
        # answer inline; slow OCR returns 202 + a poll URL instead of
        # holding the request open past proxy timeouts.
        user = self._current_user()
        _local_mode = getattr(_REQ, "local_mode", False)
        job_id = secrets.token_hex(12)
        job = {"done": False, "payload": None, "status_code": 200,
               "workspace_id": current_workspace_id(),
               "created": time.time(), "event": threading.Event()}
        with _PARSE_JOBS_LOCK:
            _PARSE_JOBS[job_id] = job

        def _capture(data, status=200, extra_headers=None):
            job["payload"] = data
            job["status_code"] = status

        self._send_json = _capture

        def _worker():
            tokens = bind_request_workspace(user)
            _REQ.local_mode = _local_mode
            _REQ.user = user
            _REQ.begun = True
            _REQ.user_key = _user_key(user) if user else "anon"
            try:
                self._process_file_path(
                    saved_path, pdf_password=pdf_password,
                    ocr_engine=ocr_engine,
                    cloud_consent=_consent_true(body.get("cloud_consent")))
            except Exception as exc:
                traceback.print_exc()
                _capture({"success": False,
                          "error": "Document parsing failed — no credit "
                                   f"was charged. ({exc})"}, status=500)
            finally:
                reset_workspace(tokens)
                job["done"] = True
                job["event"].set()

        threading.Thread(target=_worker, daemon=True).start()
        try:
            wait_sec = float(os.environ.get(
                "TALLYBRIDGE_PARSE_SYNC_WAIT_SEC", "20"))
        except ValueError:
            wait_sec = 20.0
        if job["event"].wait(timeout=max(0.0, wait_sec)):
            return TallyApiHandler._send_json(
                self, job["payload"] or {"success": False,
                                          "error": "Parsing failed."},
                status=job["status_code"])
        return TallyApiHandler._send_json(self, {
            "success": True, "status": "processing", "job_id": job_id,
            "poll_url": f"/api/parse/jobs/{job_id}",
            "message": "Still reading your document — this can take a "
                       "few minutes for scanned files. Keep this tab open.",
        }, status=202)

    def _load_tally_ledgers_for_parse(self, user, is_mock: bool) -> Tuple[List[str], Optional[str]]:
        """Fetch Tally masters without blocking demo mode or hanging on an offline Tally port."""
        if _is_demo_workspace() or self._is_demo_user(user):
            return list(_mock_masters), None
        if not _platform_exempt(user):
            # Hosted: match against connector-synced masters cache.
            # The server must never probe its own localhost:9000 and
            # report "0 in Tally" for a customer's real books.
            cache = _cached_masters(user)
            return list((cache or {}).get("masters") or []), (cache or {}).get("synced_at")
        ledgers: List[str] = []
        try:
            client = get_tally_client()
            if client.is_connected(timeout=1):
                ledgers = client.fetch_master_ledgers(timeout=10) or []
        except Exception:
            ledgers = []
        if is_mock and not ledgers:
            ledgers = list(_mock_masters)
        return ledgers, None

    def _process_file_path(self, file_path: Path, pdf_password: Optional[str] = None, ocr_engine: str = "auto", source: str = "upload", cloud_consent: bool = False):
        ext = file_path.suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            return self._send_error(
                f"Unsupported format '{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
            )

        ocr_engine, _eng_err = _resolve_processing_engine(
            ocr_engine, cloud_consent, self._is_demo_user() or _is_demo_workspace())
        if _eng_err:
            return self._send_error(_eng_err, status=403)
        if ocr_engine == "cloud":
            _provider, _host = _cloud_document_target()
            if not _platform_consent_allows(self._current_user(), _provider,
                                            _host, "document_parse"):
                return self._send_error(
                    "Cloud processing needs workspace consent for the "
                    "configured provider first, so nothing was sent. Ask "
                    "your workspace owner to approve it, or switch to Local.",
                    status=403)
        # Parsing is included — access-gated, never charged, and never
        # blocked by an empty balance. 1 credit is charged only when a
        # voucher posts to Tally.
        _charge_err = _platform_require_access(self._current_user())
        if _charge_err:
            return self._send_error(_charge_err[1], status=_charge_err[0])
        is_mock = _is_mock()

        # 2. Extract with AI Parser first so password-protected / invalid
        # files respond immediately without waiting on Tally.
        try:
            parser = _make_parser(ocr_engine)
            raw_vouchers = parser.parse_file(
                str(file_path),
                pdf_password=pdf_password,
                ocr_engine=ocr_engine,
            )
        except PermissionError as pe:
            err_code = getattr(pe, "error_code", "PASSWORD_REQUIRED")
            return self._send_json(
                {
                    "success": False,
                    "error": str(pe),
                    "error_code": err_code,
                    "filename": file_path.name,
                },
                status=400,
            )
        except Exception as e:
            traceback.print_exc()
            return self._send_error(
                "Document parsing failed — no credit was charged "
                f"(parsing is included). Check the file and retry. ({e})")

        if not raw_vouchers:
            return self._send_error(
                "No financial transactions or vouchers could be "
                "extracted from this document. No credit was charged "
                "— parsing is included.")

        tally_ledgers, masters_synced_at = self._load_tally_ledgers_for_parse(
            self._current_user(), is_mock
        )

        # 3. Match against Tally Masters (resolving 1 primary Tally account for the whole file)
        file_account = UniversalAIParser.resolve_file_account(raw_vouchers, tally_ledgers)
        matched_vouchers = UniversalAIParser.match_ledgers(raw_vouchers, tally_ledgers)

        # 3b. Apply deterministic learned ledger rules
        matched_vouchers, rules_applied_count = apply_rules_to_vouchers(matched_vouchers)

        # 3c. Run GST Compliance & Anomaly Audit
        compliance_audit = audit_vouchers_compliance(matched_vouchers)
        for idx_v, v in enumerate(matched_vouchers):
            v["compliance_flags"] = compliance_audit["voucher_flags"][idx_v] if idx_v < len(compliance_audit["voucher_flags"]) else []

        # Sort chronologically
        try:
            matched_vouchers.sort(key=lambda v: normalize_date(v.get("date", "")))
        except Exception:
            pass

        # Calculate statistics
        total_dr = 0.0
        total_cr = 0.0
        all_balanced = True
        needs_review_count = 0

        for idx, v in enumerate(matched_vouchers, 1):
            v["id"] = f"vch_{idx}"
            if not v.get("reference"):
                v["reference"] = f"REF-{idx:04d}"

            v_dr = sum(abs(float(e["amount"])) for e in v["entries"] if float(e["amount"]) < 0)
            v_cr = sum(float(e["amount"]) for e in v["entries"] if float(e["amount"]) > 0)
            v["total_debit"] = round(v_dr, 2)
            v["total_credit"] = round(v_cr, 2)
            is_bal = validate_voucher_balance(v)
            v["is_balanced"] = is_bal
            if not is_bal:
                all_balanced = False

            # Check if any entry needs review
            for entry in v["entries"]:
                if entry.get("needs_review"):
                    needs_review_count += 1
                # Ensure entry has parent group suggestion
                if not (entry.get("parent_group") or "").strip():
                    entry["parent_group"] = infer_parent_group(
                        entry.get("ledger", ""), v.get("voucher_type", "Journal")
                    )

            total_dr += v_dr
            total_cr += v_cr

        master_set = {m.lower().strip() for m in tally_ledgers}
        matched_ledgers_seen = set()
        new_ledgers_seen = set()

        for v in matched_vouchers:
            for entry in v.get("entries", []):
                led = (entry.get("ledger") or "").strip()
                if led:
                    if led.lower() in master_set:
                        matched_ledgers_seen.add(led)
                    else:
                        new_ledgers_seen.add(led)

        engine_label = "Cloud" if ocr_engine == "cloud" else "Local"
        file_size = file_path.stat().st_size
        current_user = self._current_user()
        if current_user:
            _record_user_history(current_user, {
                "id": secrets.token_hex(6),
                "filename": file_path.name,
                "ext": ext,
                "file_type": _classify_file_type(ext),
                "size_bytes": file_size,
                "vouchers_count": len(matched_vouchers),
                "total_debit": round(total_dr, 2),
                "total_credit": round(total_cr, 2),
                "engine_used": engine_label,
                "file_account": (file_account or {}).get("ledger") if isinstance(file_account, dict) else None,
                "source": source,
                "timestamp": int(time.time()),
            })

        return self._send_json({
            "success": True,
            "filename": file_path.name,
            "file_size": file_size,
            "engine_used": engine_label,
            "vouchers_count": len(matched_vouchers),
            "stats": {
                "total_debit": round(total_dr, 2),
                "total_credit": round(total_cr, 2),
                "all_balanced": all_balanced,
                "needs_review_count": needs_review_count,
                "masters_matched_count": len(matched_ledgers_seen),
                "new_ledgers_count": len(new_ledgers_seen),
                "rules_applied_count": rules_applied_count,
            },
            "compliance_audit": compliance_audit,
            "vouchers": matched_vouchers,
            "file_account": file_account,
            "known_masters": sorted(tally_ledgers),
            "masters_count": len(tally_ledgers),
            "masters_synced_at": masters_synced_at,
            "credits_charged": 0,
            "credit_balance": (_connector_summary(
                self._current_user()) or {}).get("credit_balance"),
        })

    @staticmethod
    def _valid_voucher_rows(vouchers):
        if not isinstance(vouchers, list):
            return False
        for v in vouchers:
            if not isinstance(v, dict) or not isinstance(v.get("entries"), list):
                return False
            for e in v["entries"]:
                if not isinstance(e, dict) or not isinstance(e.get("ledger", ""), str):
                    return False
                try:
                    money(e.get("amount"))
                except ValueError:
                    return False
        return True

    def _handle_validate(self, body: Dict):
        vouchers = body.get("vouchers", [])
        if not self._valid_voucher_rows(vouchers):
            return self._send_error("Invalid ledger entries or amounts. Use at most two decimal places.")
        validated = []
        all_balanced = bool(vouchers)
        total_dr = total_cr = money(0)

        for idx, v in enumerate(vouchers, 1):
            is_bal = validate_voucher_balance(v)
            if not is_bal:
                all_balanced = False

            amounts = [money(e["amount"]) for e in v["entries"]]
            v_dr = -sum(amount for amount in amounts if amount < 0)
            v_cr = sum(amount for amount in amounts if amount > 0)
            v_copy = dict(v)
            v_copy["is_balanced"] = is_bal
            v_copy["total_debit"] = float(v_dr)
            v_copy["total_credit"] = float(v_cr)
            v_copy["diff"] = float(abs(v_dr - v_cr))
            validated.append(v_copy)

            total_dr += v_dr
            total_cr += v_cr

        return self._send_json({
            "success": True,
            "all_balanced": all_balanced,
            "total_debit": float(total_dr),
            "total_credit": float(total_cr),
            "vouchers": validated,
        })

    def _handle_export_excel(self, body: Dict):
        vouchers = body.get("vouchers", [])
        if not vouchers:
            return self._send_error("No vouchers provided to export.", status=400)

        try:
            import openpyxl
            from openpyxl.styles import Alignment, Font, PatternFill
        except ImportError:
            return self._send_error("openpyxl is required for Excel export.", status=500)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Tally Vouchers"

        headers = [
            "Voucher #",
            "Date",
            "Voucher Type",
            "Reference",
            "Ledger Account",
            "Tally Group",
            "Dr / Cr",
            "Debit (INR)",
            "Credit (INR)",
            "Narration / Remarks",
            "Balance Status",
        ]
        ws.append(headers)

        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center" if col_idx in (1, 2, 3, 7, 11) else "left")

        for idx, v in enumerate(vouchers, 1):
            raw_date = str(v.get("date") or "")
            if len(raw_date) == 8 and raw_date.isdigit():
                fmt_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
            else:
                fmt_date = raw_date
            v_type = v.get("voucher_type", "")
            ref = v.get("reference", "")
            narration = v.get("narration", "")
            bal_status = "Balanced" if validate_voucher_balance(v) else "Unbalanced"

            for entry in v.get("entries", []):
                amt = float(entry.get("amount") or 0.0)
                is_dr = amt < 0
                abs_amt = round(abs(amt), 2)
                ws.append([
                    idx,
                    fmt_date,
                    v_type,
                    ref,
                    entry.get("ledger", ""),
                    entry.get("parent_group", ""),
                    "Dr" if is_dr else "Cr",
                    abs_amt if is_dr else 0.0,
                    abs_amt if not is_dr else 0.0,
                    narration,
                    bal_status,
                ])
                row_num = ws.max_row
                ws.cell(row=row_num, column=8).number_format = "#,##0.00"
                ws.cell(row=row_num, column=9).number_format = "#,##0.00"

        ws.freeze_panes = "A2"
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 12), 45)

        buf = io.BytesIO()
        wb.save(buf)
        xlsx_bytes = buf.getvalue()

        base_name = Path(body.get("filename") or "tally_vouchers").stem
        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", base_name).strip("_") or "tally_vouchers"

        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="{safe_name}_tally_vouchers.xlsx"',
        )
        self.send_header("Content-Length", str(len(xlsx_bytes)))
        self.end_headers()
        self.wfile.write(xlsx_bytes)

    def _handle_push_via_connector(self, body, attempt_vouchers,
                                   skipped_results, company):
        """Hosted web post: enqueue one signed job per voucher to the
        paired connector. UI polls queued -> completed/failed.
        Absolutely free: no credits, no charges.
        by the platform if the job dead-letters — charge only on
        success, net. Already-completed/queued vouchers never
        re-charge or duplicate-post."""
        from platform.errors import PlatformError
        user = self._current_user()
        puser, workspace = _resolve_platform_workspace(user)
        if not workspace:
            return self._send_error(
                "This account has no workspace yet, so nothing was "
                "queued. Sign up with this email to create one — "
                "it is absolutely free to use.", status=403)
        service, _ = _platform()
        registered = [c["company_id"]
                      for c in workspace.get("companies", [])]
        if not registered:
            return self._send_error(
                "No company is registered to this workspace yet, so "
                "nothing was queued. "
                "Register your Tally company yourself in Connect "
                "Tally, pair the connector, then post again.",
                status=403)
        if company not in registered:
            return self._send_error("Select a registered company before posting.", status=403)
        _sync_platform_companies(user, select=company)
        agents = [a for a in service.list_agents(workspace["id"])
                  if a.get("status") == "active"
                  and company in (a.get("allowed_companies") or [])]
        if not agents:
            return self._send_error(
                f"No connector is paired for {company} yet, so "
                "nothing was queued. "
                "Open Connect Tally, download the connector on the "
                "Tally PC and pair it, then post again.", status=409)
        target = next((a for a in agents if a.get("online")), agents[0])
        push_as_optional = _strict_bool(body.get("is_optional", True),
                                        default=True)
        # Default OFF: auto-creating a near-duplicate of an existing
        # ledger pollutes real books. Only an explicit opt-in creates.
        auto_create = _strict_bool(body.get("auto_create_masters", False),
                                   default=False)
        existing = service.list_jobs(workspace["id"], limit=500)
        by_fp = {}
        for job in existing:
            fp = (job.get("payload") or {}).get("_fingerprint")
            if fp:
                by_fp.setdefault(fp, []).append(job)
        # Balance pre-check for genuinely new jobs: all-or-nothing
        # queueing, never a partial charge-then-fail batch.
        plan = []
        new_count = 0
        for pos, v in attempt_vouchers:
            fp = voucher_fingerprint(v, company)
            prior = by_fp.get(fp, [])
            done = next((j for j in prior
                         if j["status"] == "completed"), None)
            live = next((j for j in prior
                         if j["status"] in ("queued", "claimed")), None)
            failed = [j for j in prior if j["status"] in
                      ("failed", "cancelled", "expired")]
            plan.append((pos, v, fp, done, live, failed))
            if not done and not live:
                new_count += 1
        results = []
        jobs_out = []
        queued_count = success_count = failure_count = 0
        for pos, v, fp, done, live, failed in plan:
            base = {
                "index": pos + 1,
                "client_index": v.get("_client_index", pos),
                "reference": v.get("reference") or f"TXN-{pos + 1:04d}",
                "voucher_type": v.get("voucher_type", "Journal"),
                "party_ledger": (v.get("matched_party_ledger")
                                 or v.get("party_ledger", "")),
                "date": normalize_date(v.get("date", "")),
                "amount": voucher_amount(v),
                "is_optional": push_as_optional,
                "company": company,
            }
            if done:
                success_count += 1
                try:
                    record_completed([fp],
                                     path=company_registry_path(company))
                except Exception:
                    pass
                results.append({**base, "status": "SUCCESS",
                                "job_id": done["id"],
                                "job_status": "completed",
                                "message": "Already posted via connector.",
                                "posted_at": done.get("completed_at") or ""})
                jobs_out.append({"job_id": done["id"],
                                 "client_index": base["client_index"],
                                 "status": "completed"})
                continue
            if live:
                queued_count += 1
                results.append({**base, "status": "QUEUED",
                                "job_id": live["id"],
                                "job_status": live["status"],
                                "message": "Already queued for the "
                                           "connector — waiting for it "
                                           "to post to Tally."})
                jobs_out.append({"job_id": live["id"],
                                 "client_index": base["client_index"],
                                 "status": live["status"]})
                continue
            entries = [{
                "ledger": (e.get("ledger") or "").strip(),
                "amount": float(e.get("amount", 0.0)),
                "parent_group": e.get("parent_group") or "",
            } for e in (v.get("entries") or [])
                if (e.get("ledger") or "").strip()]
            payload = {
                "voucher": {
                    "date": normalize_date(v.get("date", "")),
                    "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": base["party_ledger"],
                    "narration": v.get("narration", ""),
                    "reference": base["reference"],
                    "entries": entries,
                },
                "is_optional": push_as_optional,
                "auto_create_masters": auto_create,
                "_fingerprint": fp,
                "_client_index": base["client_index"],
            }
            key = f"push:{fp}" + (f":retry{len(failed)}" if failed else "")
            try:
                job = service.enqueue_job(
                    workspace["id"], company, "tally.post_voucher",
                    payload, idempotency_key=key[:200],
                    target_agent_id=target["id"], user_id=puser["id"])
            except PlatformError as exc:
                failure_count += 1
                results.append({**base, "status": "FAILED",
                                "message": exc.message,
                                "error_source": "USER",
                                "error_hint": "Nothing was charged for "
                                              "this voucher."})
                continue
            queued_count += 1
            results.append({**base, "status": "QUEUED",
                            "job_id": job["id"],
                            "job_status": job["status"],
                            "message": (
                                "Queued for your connector"
                                + (" — it is online and will post to "
                                   "Tally shortly." if target.get("online")
                                   else " — it is offline right now and "
                                        "will post when it reconnects."))})
            jobs_out.append({"job_id": job["id"],
                             "client_index": base["client_index"],
                             "status": job["status"]})
        all_results = sorted(results + skipped_results,
                             key=lambda r: r["index"])
        return self._send_json({
            "success": failure_count == 0 and not skipped_results,
            "queued": queued_count > 0,
            "total": len(all_results),
            "success_count": success_count,
            "queued_count": queued_count,
            "failure_count": failure_count,
            "skipped_count": len(skipped_results),
            "already_posted_count": sum(bool(r.get("already_posted")) for r in skipped_results),
            "is_optional": push_as_optional,
            "company": company,
            "workspace_id": workspace["id"],
            "connector": {"paired": True,
                          "online": bool(target.get("online")),
                          "agent_name": target.get("name") or
                          "Tally connector"},
            "credits_charged": 0,
            "credit_balance": 0,
            "new_masters_created": 0, "registered_masters": [],
            "orphan_masters": [], "record_warnings": [],
            "jobs": jobs_out,
            "results": all_results,
        })

    def _handle_push_to_tally(self, body: Dict):
        # Serialise pushes per COMPANY across workspaces and processes:
        # two workspaces bound to the same Tally company must not
        # duplicate-post the same voucher concurrently.
        company_key = f"__demo__:{current_workspace_id()}" if _is_demo_workspace() else (
            (body.get("company_name") or "").strip()
            if (body.get("company_name") or "").strip() not in
            ("", "No Company Open", "Demo company", "Primary Company", "Not Connected")
            else (_selected_company() or "__unbound__"))
        reg_path = company_registry_path(company_key)
        with _PUSH_LOCKS_GUARD:
            lock = _PUSH_LOCKS.setdefault(str(reg_path), threading.Lock())
        with lock, file_lock(reg_path):
            return self._handle_push_to_tally_inner(body, reg_path)

    def _handle_push_to_tally_inner(self, body: Dict, _reg_path=None):
        _req_company = (body.get("company_name") or "").strip()
        _bound_company = _selected_company()
        if (current_workspace_id() != DEMO_WORKSPACE_ID and _req_company
                and _req_company not in ("No Company Open", "Demo company", "Primary Company", "Not Connected")
                and _bound_company and _req_company != _bound_company):
            return self._send_error(
                "This workspace is set to a different company. Select that company first, then retry.",
                status=403)
        vouchers = body.get("vouchers", [])
        if not vouchers:
            return self._send_error("No vouchers provided for ingestion.")
        if not self._valid_voucher_rows(vouchers):
            return self._send_error("Each voucher needs a list of ledger entries with numeric amounts in paise.")

        # Month-Close Gate: when the caller supplies an intake profile,
        # blocking completeness/integrity exceptions stop the push unless
        # a reviewer records an explicit override reason.
        intake = body.get("intake_gate") or {}
        if intake.get("profile"):
            gate = evaluate_intake(
                intake.get("profile") or {},
                intake.get("documents") or [],
                vouchers,
                state=load_intake_state(),
            )
            override = str(intake.get("override_reason") or "").strip()
            if gate["summary"]["errors"] and not override:
                return self._send_json({
                    "success": False,
                    "error": "Month-Close Gate blocked this push: "
                             f"{gate['summary']['errors']} blocking "
                             "exception(s). Resolve them or record an "
                             "override reason.",
                    "error_source": "intake_gate",
                    "intake_gate": public_result(gate),
                }, status=409)

        # Multi-select bulk post: server re-checks every voucher against the
        # safety gates. Ineligible vouchers are SKIPPED with a plain reason,
        # never silently posted; eligible ones still post (partial success).
        bulk_selected = _strict_bool(body.get("bulk_selected")) or len(vouchers) > 1
        skipped_results = []
        attempt_vouchers = []
        _company = (body.get('company_name') or '').strip()
        if _is_demo_workspace():
            _company = f"__demo__:{current_workspace_id()}"
        elif not getattr(_REQ, "local_mode", False):
            # Hosted: company must be one registered self-serve to
            # this workspace. A stale UI label ("Not Connected")
            # never becomes the fingerprint/registry company.
            bound = _sync_platform_companies(self._current_user())
            if _company in ("", "No Company Open", "Demo company", "Primary Company", "Not Connected"):
                _company = _selected_company() or (bound[0] if len(bound) == 1 else "")
            if _company not in bound:
                return self._send_error("Select a registered company before posting.", status=403)
        elif _company in ("", "No Company Open", "Demo company", "Primary Company", "Not Connected"):
            _company = _selected_company() or ""
        if not _company:
            return self._send_error("Select an open company before posting.", status=400)
        _reg_path = _reg_path or company_registry_path(_company)
        try:
            _server_fps = (set(load_completed_registry(_reg_path))
                           | set(load_completed_registry()))
            _known_fps = (_server_fps
                          | set(body.get('completed_fingerprints') or []))
        except RegistryCorrupt:
            return self._send_error(
                "Duplicate protection data is damaged, so nothing was posted. "
                "Contact support to restore it before retrying.", status=500)
        _seen_batch_fps = set()
        for pos, v in enumerate(vouchers):
            reasons = eligibility_reasons(v, bulk=bulk_selected, completed_fingerprints=_known_fps, company=_company)
            if not valid_date(normalize_date(v.get("date"))):
                reasons.append("Enter a valid voucher date")
            _fp = voucher_fingerprint(v, _company)
            if not reasons and _fp in _seen_batch_fps and v.get("_duplicateOverrideFp") != _fp:
                reasons = ["Identical to another selected voucher in this batch — post one, or override if both are genuine"]
            if not reasons:
                _seen_batch_fps.add(_fp)
            if (reasons and _fp in _server_fps
                    and v.get("_duplicateOverrideFp") != _fp
                    and all("already posted" in r for r in reasons)):
                # Server registry proves this exact voucher already
                # posted: report Completed, never re-post or re-charge.
                # (Client-supplied fingerprints alone only skip.)
                skipped_results.append({
                    "index": pos + 1,
                    "client_index": v.get("_client_index", pos),
                    "reference": v.get("reference") or f"TXN-{pos + 1:04d}",
                    "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": v.get("matched_party_ledger") or v.get("party_ledger", ""),
                    "date": v.get("date", ""),
                    "amount": voucher_amount(v),
                    "status": "SUCCESS",
                    "already_posted": True,
                    "message": "Already posted to Tally — not posted or charged again.",
                    "is_optional": _strict_bool(body.get("is_optional", True), default=True),
                })
            elif reasons:
                skipped_results.append({
                    "index": pos + 1,
                    "client_index": v.get("_client_index", pos),
                    "reference": v.get("reference") or f"TXN-{pos + 1:04d}",
                    "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": v.get("matched_party_ledger") or v.get("party_ledger", ""),
                    "date": v.get("date", ""),
                    "amount": voucher_amount(v),
                    "status": "SKIPPED",
                    "message": "; ".join(reasons),
                    "error_source": "USER",
                    "error_hint": "Fix or review this voucher individually, then post it on its own.",
                    "is_optional": _strict_bool(body.get("is_optional", True), default=True),
                })
            else:
                attempt_vouchers.append((pos, v))
        if not attempt_vouchers:
            _already = sum(1 for r in skipped_results
                           if r.get("status") == "SUCCESS")
            return self._send_json({
                "success": _already == len(vouchers), "total": len(vouchers),
                # A replay stays Completed in the UI but creates zero new entries.
                "success_count": 0, "already_posted_count": _already,
                "failure_count": 0,
                "skipped_count": len(skipped_results),
                "is_optional": _strict_bool(body.get("is_optional", True), default=True),
                "new_masters_created": 0, "registered_masters": [],
                "results": skipped_results,
                **({} if _already else {
                    "error": "None of the selected vouchers can post yet — see the reason on each card."}),
            })
        # Hosted: Tally is on the customer's PC — enqueue signed
        # jobs to the paired connector (queued -> completed in UI).
        if (not _is_demo_workspace()
                and not getattr(_REQ, "local_mode", False)):
            return self._handle_push_via_connector(
                body, attempt_vouchers, skipped_results, _company)
        vouchers = [v for _, v in attempt_vouchers]
        _attempt_positions = [pos for pos, _ in attempt_vouchers]
        _push_digest = hashlib.sha256("|".join(
            sorted(voucher_fingerprint(v, _company) for v in vouchers)
        ).encode()).hexdigest()[:40]
        _push_charge_key = f"push:{_push_digest}"

        push_as_optional = _strict_bool(body.get("is_optional", True), default=True)
        auto_create = _strict_bool(body.get("auto_create_masters", False), default=False)
        edu_mode = _strict_bool(body.get("edu_mode", False))
        company_name = (body.get("company_name") or "").strip()
        if company_name in ("", "No Company Open", "Demo company", "Primary Company", "Not Connected"):
            company_name = None
        _bound_company = _selected_company()
        if _is_demo_workspace():
            company_name = None  # demo posts only to demo Tally
        elif company_name and _bound_company and company_name != _bound_company:
            return self._send_error(
                "This workspace is set to a different company. Select that company first, then retry.",
                status=403)
        elif not company_name:
            company_name = _bound_company
        if not _is_demo_workspace() and not getattr(_REQ, "local_mode", False):
            if not company_name or company_name not in (_workspace_companies_acl() or []):
                return self._send_error(
                    "No company is registered to this workspace yet, so "
                    "nothing was posted. "
                    "Register it yourself in Connect Tally, then retry.",
                    status=403)

        client = get_tally_client(company=company_name)

        # Pre-check connectivity
        if not client.is_connected(timeout=2):
            if not _is_mock():
                err_msg = ("TallyPrime is not reachable, so nothing was posted. Open TallyPrime with your company, "
                       "then in Tally go to F1 (Help) > Settings > Connectivity and set 'TallyPrime acts as' to Server "
                       "on port 9000. Then use 'Test connection' in TallyBridge and retry — your vouchers are still here.")
                src, hint = _classify_push_error(err_msg)
                return self._send_json(
                    {"success": False, "error": err_msg, "error_source": src, "error_hint": hint},
                    status=400,
                )

        try:
            company_info = client.get_company_info()
            if not _is_mock() and company_info.get("name") != company_name:
                return self._send_error("Open the selected company in TallyPrime before posting.", status=409)
            active_masters = set(client.fetch_master_ledgers())
        except Exception:
            return self._send_error("Could not verify the company and ledgers. Nothing was posted.", status=503)
        if not active_masters and not _is_mock():
            return self._send_error("Could not load ledgers. Nothing was posted.", status=503)

        company_year = company_info.get("year")
        books_from = (company_info.get("books_from") or "").strip()
        # Charge only once every pre-check has passed; per-voucher
        # failures below auto-refund (charge only on success, net).
        _charge_err = _platform_charge(
            self._current_user(), "push", len(vouchers),
            _push_charge_key,
            company_id=(_company if _company and not _is_demo_workspace()
                        else None))
        if _charge_err:
            return self._send_error(_charge_err[1], status=_charge_err[0])

        # Push vouchers one by one: validate first, only create missing ledgers just-in-time,
        # and roll back any newly created ledger that is not used by any succeeded voucher.
        active_masters_low = {m.lower().strip() for m in active_masters}
        created_in_batch: Dict[str, Dict[str, str]] = {}
        used_by_succeeded: set = set()
        results = []
        _record_warnings = []
        _possible_orphans = []
        success_count = 0
        failure_count = 0

        for idx, v in enumerate(vouchers, 1):
            raw_date = v.get("date", "")
            if edu_mode:
                v_date = adjust_edu_mode_date(raw_date, target_year=company_year)
            else:
                v_date = normalize_date(raw_date)

            ref_no = v.get("reference") or f"TXN-{idx:04d}"

            entries_raw = v.get("entries", [])
            entry_ledger_names = [(e.get("ledger") or "").strip() for e in entries_raw if (e.get("ledger") or "").strip()]
            p_ledger = (v.get("matched_party_ledger") or v.get("party_ledger") or "").strip()
            if not p_ledger or p_ledger not in entry_ledger_names:
                non_bank = [
                    l for l in entry_ledger_names
                    if not any(b in l.lower() for b in ["bank", "cash", "hdfc", "sbi", "icici", "axis"])
                ]
                p_ledger = non_bank[0] if non_bank else (entry_ledger_names[0] if entry_ledger_names else "")

            # Pre-validate BEFORE creating any ledgers in Tally
            if not entries_raw or any(not (e.get("ledger") or "").strip() for e in entries_raw):
                failure_count += 1
                msg = "Missing ledger name on one or more entry lines."
                src, hint = _classify_push_error(msg)
                results.append({
                    "index": _attempt_positions[idx - 1] + 1,
                    "client_index": v.get("_client_index", _attempt_positions[idx - 1]),
                    "reference": ref_no,
                    "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": p_ledger,
                    "date": v_date,
                    "amount": sum(float(e.get("amount", 0.0)) for e in entries_raw if float(e.get("amount", 0.0)) > 0),
                    "status": "FAILED",
                    "message": msg,
                    "error_source": src,
                    "error_hint": hint,
                    "is_optional": push_as_optional,
                })
                continue

            if not validate_voucher_balance(v):
                failure_count += 1
                msg = "Voucher Debits and Credits are unbalanced."
                src, hint = _classify_push_error(msg)
                results.append({
                    "index": _attempt_positions[idx - 1] + 1,
                    "client_index": v.get("_client_index", _attempt_positions[idx - 1]),
                    "reference": ref_no,
                    "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": p_ledger,
                    "date": v_date,
                    "amount": sum(float(e.get("amount", 0.0)) for e in entries_raw if float(e.get("amount", 0.0)) > 0),
                    "status": "FAILED",
                    "message": msg,
                    "error_source": src,
                    "error_hint": hint,
                    "is_optional": push_as_optional,
                })
                continue

            if len(books_from) == 8 and len(v_date) == 8 and v_date < books_from:
                failure_count += 1
                msg = f"Voucher date '{v_date}' is before Tally Books Beginning From '{books_from}'."
                src, hint = _classify_push_error(msg)
                results.append({
                    "index": _attempt_positions[idx - 1] + 1,
                    "client_index": v.get("_client_index", _attempt_positions[idx - 1]),
                    "reference": ref_no,
                    "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": p_ledger,
                    "date": v_date,
                    "amount": sum(float(e.get("amount", 0.0)) for e in entries_raw if float(e.get("amount", 0.0)) > 0),
                    "status": "FAILED",
                    "message": msg,
                    "error_source": src,
                    "error_hint": hint,
                    "is_optional": push_as_optional,
                })
                continue

            _create_failed = False
            # Just-in-time master creation for this validated voucher only
            if auto_create:
                for entry in entries_raw:
                    e_ledger = (entry.get("ledger") or "").strip()
                    e_low = e_ledger.lower()
                    if e_ledger and e_low not in active_masters_low:
                        parent = (entry.get("parent_group") or "").strip() or infer_parent_group(
                            e_ledger, v.get("voucher_type", "Journal"), is_party=False
                        )
                        try:
                            c_res = client.create_ledger(e_ledger, parent_group=parent) or {}
                        except Exception as exc:
                            c_res = {"status": "FAILED", "message": str(exc)}
                        if not isinstance(c_res, dict):
                            c_res = {"status": "FAILED", "message": "Unexpected Tally response."}
                        if c_res.get("status") == "SUCCESS":
                            active_masters.add(e_ledger)
                            active_masters_low.add(e_low)
                            # Only roll back ledgers this batch truly
                            # created; a pre-existing ledger Tally merely
                            # re-registered (ALTERED) must never be deleted.
                            if c_res.get("created"):
                                created_in_batch[e_low] = {"name": e_ledger, "parent": parent}
                        else:
                            # Creation failed or raised: the ledger may
                            # still have been created in Tally. Report a
                            # possible orphan and do not post this
                            # voucher against an uncertain master.
                            _possible_orphans.append({
                                "name": e_ledger, "parent": parent,
                                "message": ("Ledger creation did not confirm. It may "
                                            "exist in Tally as an unused ledger — check "
                                            "before deleting manually. "
                                            + str(c_res.get("message") or ""))})
                            _create_failed = True

            if _create_failed:
                failure_count += 1
                results.append({
                    "index": _attempt_positions[idx - 1] + 1,
                    "client_index": v.get("_client_index", _attempt_positions[idx - 1]),
                    "reference": ref_no, "voucher_type": v.get("voucher_type", "Journal"),
                    "party_ledger": p_ledger, "date": v_date,
                    "amount": sum(float(e.get("amount", 0.0)) for e in entries_raw if float(e.get("amount", 0.0)) > 0),
                    "status": "FAILED",
                    "message": "A ledger could not be created in Tally, so this voucher was not posted.",
                    "error_source": "TALLY", "error_hint": "Check the ledger in Tally, then retry.",
                    "is_optional": push_as_optional})
                continue
            payload = {
                "date": v_date,
                "voucher_type": v.get("voucher_type", "Journal"),
                "party_ledger": p_ledger,
                "narration": v.get("narration", "Imported via Tally AI Bridge"),
                "voucher_number": str(v.get("voucher_number") or ""),
                "reference": str(ref_no),
                "entries": [
                    {"ledger": e.get("ledger", ""), "amount": float(e.get("amount", 0.0))}
                    for e in entries_raw
                ],
            }

            try:
                res = client.post_voucher(payload, is_optional=push_as_optional) or {}
            except Exception as exc:
                res = {"status": "FAILED",
                       "message": f"Tally connection dropped while posting: {exc}. "
                                  "Check Tally before retrying — this voucher may or may not have landed."}
            if not isinstance(res, dict):
                res = {"status": "FAILED", "message": "Unexpected Tally response."}

            is_ok = res.get("status") == "SUCCESS"
            err_msg = "" if is_ok else (res.get("message", "") or "Tally rejected this voucher.")
            err_src, err_hint = ("", "") if is_ok else _classify_push_error(err_msg)
            if is_ok:
                success_count += 1
                # Record completion NOW, not at batch end: if a later
                # voucher or rollback fails, a retry must skip this one
                # instead of duplicate-posting it.
                try:
                    record_completed([voucher_fingerprint(v, _company)], path=_reg_path)
                except Exception:
                    _record_warnings.append(
                        f"Voucher {ref_no} posted, but completion could not be "
                        "recorded. Do not retry it blindly — check Tally first.")
                for e in entries_raw:
                    l_low = (e.get("ledger") or "").strip().lower()
                    if l_low:
                        used_by_succeeded.add(l_low)
            else:
                failure_count += 1

            results.append({
                "index": _attempt_positions[idx - 1] + 1,
                "client_index": v.get("_client_index", _attempt_positions[idx - 1]),
                "reference": ref_no,
                "voucher_type": payload["voucher_type"],
                "party_ledger": payload["party_ledger"],
                "date": v_date,
                "amount": sum(float(e["amount"]) for e in payload["entries"] if float(e["amount"]) > 0),
                "status": "SUCCESS" if is_ok else "FAILED",
                "posted_at": datetime.now(timezone.utc).isoformat(timespec="seconds") if is_ok else "",
                "message": err_msg if not is_ok else res.get("message", ""),
                "error_source": err_src,
                "error_hint": err_hint,
                "is_optional": push_as_optional,
            })

        # Roll back any newly created ledgers not used by a succeeded
        # voucher. Never crash the batch: a ledger Tally refuses to
        # delete (or an unreachable Tally) is reported as an orphan for
        # manual cleanup; succeeded vouchers are already recorded, so
        # retrying the batch cannot duplicate-post them.
        registered_masters = []
        orphan_masters = []
        for l_low, meta in created_in_batch.items():
            if l_low in used_by_succeeded:
                registered_masters.append(meta)
                continue
            try:
                del_res = client.delete_ledger(meta["name"]) or {}
            except Exception as exc:  # old clients / transport errors
                del_res = {"status": "FAILED", "message": str(exc)}
            if not isinstance(del_res, dict):
                del_res = {"status": "FAILED", "message": "Unexpected Tally response."}
            if del_res.get("status") == "SUCCESS":
                active_masters_low.discard(l_low)
            else:
                orphan_masters.append({
                    "name": meta["name"], "parent": meta.get("parent", ""),
                    "message": ("Created during this batch but not used by any "
                                "posted voucher, and Tally would not delete it. "
                                "Check it in Tally before deleting manually. "
                                + str(del_res.get("message") or ""))})
        all_results = sorted(results + skipped_results, key=lambda r: r["index"])
        _all_orphans = orphan_masters + _possible_orphans
        try:
            _audit = {"at": datetime.now(timezone.utc).isoformat(),
                      "workspace": current_workspace_id(), "company": _company,
                      "success": success_count, "failure": failure_count,
                      "overrides": [v.get("reference") for v in vouchers
                                    if v.get("_duplicateOverrideFp")],
                      "orphans": _all_orphans, "record_warnings": _record_warnings}
            _audit_path = _reg_path.parent / "audit.jsonl"
            _audit_path.parent.mkdir(parents=True, exist_ok=True)
            with open(_audit_path, "a", encoding="utf-8") as _fh:
                _fh.write(json.dumps(_audit) + "\n")
            if _all_orphans:
                atomic_write_text(_reg_path.parent / "orphans.json",
                                  json.dumps(_all_orphans, indent=2))
        except Exception:
            pass
        _refunded = 0
        if failure_count:
            refund = _platform_refund(
                self._current_user(), _push_charge_key, failure_count,
                "voucher(s) did not post to Tally")
            _refunded = (refund or {}).get("refunded", 0)
        return self._send_json({
            "credits_refunded": _refunded,
            "success": (failure_count == 0 and not skipped_results
                        and not _record_warnings and not _all_orphans),
            "total": len(all_results),
            "success_count": success_count,
            "failure_count": failure_count,
            "skipped_count": len(skipped_results),
            "already_posted_count": sum(bool(r.get("already_posted")) for r in skipped_results),
            "is_optional": push_as_optional,
            "new_masters_created": len(registered_masters),
            "registered_masters": registered_masters,
            "orphan_masters": _all_orphans,
            "record_warnings": _record_warnings,
            "results": all_results,
        })

    def _handle_create_ledger(self, body: Dict):
        name = body.get("name", "").strip()
        parent = body.get("parent_group", "Sundry Creditors").strip()
        if not name:
            return self._send_error("Ledger name cannot be blank.")

        try:
            client = get_tally_client()
        except PermissionError as exc:
            return self._send_error(str(exc), status=403)
        if not _is_mock() and (not client.company or client.get_company_info()["name"] != client.company):
            return self._send_error("Select an open company before creating a ledger.", status=409)
        res = client.create_ledger(name, parent_group=parent)
        return self._send_json({"success": res.get("status") == "SUCCESS", "result": res})

    def _save_b64_upload(self, filename: str, b64_data: str) -> Path:
        if "," in b64_data:
            b64_data = b64_data.split(",", 1)[1]
        file_bytes = base64.b64decode(b64_data)
        safe_name = re.sub(r"[^\w\.\-]", "_", filename or "upload.bin")
        saved_path = self._upload_dir() / f"{int(time.time())}_{safe_name}"
        saved_path.write_bytes(file_bytes)
        return saved_path

    def _handle_parse_batch(self, body: Dict):
        files = body.get("files") or []
        if not files:
            return self._send_error("No files provided for batch parsing.")
        pdf_password = body.get("password") or body.get("pdf_password") or None
        file_passwords = body.get("file_passwords") or {}
        ocr_engine, _eng_err = _resolve_processing_engine(
            body.get("ocr_engine", "auto"), _consent_true(body.get("cloud_consent")),
            self._is_demo_user() or _is_demo_workspace())
        if _eng_err:
            return self._send_error(_eng_err, status=403)
        if ocr_engine == "cloud":
            _provider, _host = _cloud_document_target()
            if not _platform_consent_allows(self._current_user(), _provider,
                                            _host, "document_parse"):
                return self._send_error(
                    "Cloud processing needs workspace consent for the "
                    "configured provider first, so nothing was sent. Ask "
                    "your workspace owner to approve it, or switch to Local.",
                    status=403)
        _charge_err = _platform_require_access(self._current_user())
        if _charge_err:
            return self._send_error(_charge_err[1], status=_charge_err[0])

        is_mock = _is_mock()
        tally_ledgers, masters_synced_at = self._load_tally_ledgers_for_parse(
            self._current_user(), is_mock
        )

        parser = _make_parser(ocr_engine)
        combined_vouchers: List[Dict[str, Any]] = []
        file_summaries: List[Dict[str, Any]] = []
        locked_files: List[Dict[str, str]] = []
        first_account = None
        first_pw_error = None

        for fitem in files:
            fname = (fitem.get("filename") or "doc").strip()
            b64_data = fitem.get("file_data") or ""
            if not b64_data:
                continue
            ext = Path(fname).suffix.lower()
            if ext not in SUPPORTED_EXTENSIONS:
                file_summaries.append({"filename": fname, "count": 0, "status": f"UNSUPPORTED: {ext}"})
                continue
            item_password = file_passwords.get(fname) or fitem.get("password") or pdf_password
            try:
                saved_path = self._save_b64_upload(fname, b64_data)
                raw = parser.parse_file(str(saved_path), pdf_password=item_password, ocr_engine=ocr_engine)
                if raw:
                    if first_account is None:
                        first_account = UniversalAIParser.resolve_file_account(raw, tally_ledgers)
                    matched = UniversalAIParser.match_ledgers(raw, tally_ledgers)
                    for v in matched:
                        v["source_file"] = fname
                    combined_vouchers.extend(matched)
                    file_summaries.append({"filename": fname, "count": len(matched), "status": "OK"})
                else:
                    file_summaries.append({"filename": fname, "count": 0, "status": "EMPTY"})
            except PermissionError as pe:
                err_code = getattr(pe, "error_code", "PASSWORD_REQUIRED")
                err_msg = str(pe).replace(saved_path.name, fname)
                locked_files.append({
                    "filename": fname,
                    "error_code": err_code,
                    "error": err_msg,
                })
                if first_pw_error is None:
                    first_pw_error = (err_code, err_msg, fname)
                file_summaries.append({"filename": fname, "count": 0, "status": f"LOCKED: {err_msg}"})
            except Exception as exc:
                file_summaries.append({"filename": fname, "count": 0, "status": f"ERROR: {exc}"})

        if not combined_vouchers:
            if first_pw_error is not None:
                err_code, err_msg, fname = first_pw_error
                return self._send_json(
                    {
                        "success": False,
                        "error": err_msg,
                        "error_code": err_code,
                        "filename": fname,
                        "locked_files": locked_files,
                    },
                    status=400,
                )
            return self._send_error(
                "No vouchers could be extracted from the uploaded "
                "batch. Absolutely free — parsing is included.")

        combined_vouchers, rules_applied_count = apply_rules_to_vouchers(combined_vouchers)
        compliance_audit = audit_vouchers_compliance(combined_vouchers)

        total_dr = 0.0
        total_cr = 0.0
        all_balanced = True
        needs_review_count = 0
        for idx, v in enumerate(combined_vouchers, 1):
            v["id"] = f"vch_{idx}"
            if not v.get("reference"):
                v["reference"] = f"REF-{idx:04d}"
            v_dr = sum(abs(float(e["amount"])) for e in v.get("entries", []) if float(e.get("amount", 0)) < 0)
            v_cr = sum(float(e["amount"]) for e in v.get("entries", []) if float(e.get("amount", 0)) > 0)
            v["total_debit"] = round(v_dr, 2)
            v["total_credit"] = round(v_cr, 2)
            v["is_balanced"] = validate_voucher_balance(v)
            if not v["is_balanced"]:
                all_balanced = False
            v["compliance_flags"] = compliance_audit["voucher_flags"][idx - 1] if idx - 1 < len(compliance_audit["voucher_flags"]) else []
            for entry in v.get("entries", []):
                if entry.get("needs_review"):
                    needs_review_count += 1
                if not (entry.get("parent_group") or "").strip():
                    entry["parent_group"] = infer_parent_group(entry.get("ledger", ""), v.get("voucher_type", "Journal"))
            total_dr += v_dr
            total_cr += v_cr

        master_set = {m.lower().strip() for m in tally_ledgers}
        matched_seen = set()
        new_seen = set()
        for v in combined_vouchers:
            for e in v.get("entries", []):
                led = (e.get("ledger") or "").strip()
                if led:
                    (matched_seen if led.lower() in master_set else new_seen).add(led)

        engine_label = "Cloud" if ocr_engine == "cloud" else "Local"
        return self._send_json({
            "success": True,
            "filename": f"{len(files)} files (Batch)",
            "file_summaries": file_summaries,
            "locked_files": locked_files,
            "engine_used": engine_label,
            "vouchers_count": len(combined_vouchers),
            "stats": {
                "total_debit": round(total_dr, 2),
                "total_credit": round(total_cr, 2),
                "all_balanced": all_balanced,
                "needs_review_count": needs_review_count,
                "masters_matched_count": len(matched_seen),
                "new_ledgers_count": len(new_seen),
                "rules_applied_count": rules_applied_count,
            },
            "compliance_audit": compliance_audit,
            "vouchers": combined_vouchers,
            "file_account": first_account,
            "known_masters": sorted(tally_ledgers),
            "masters_count": len(tally_ledgers),
            "masters_synced_at": masters_synced_at,
            "credits_charged": 0,
        })

    def _handle_gst_audit(self, body: Dict):
        vouchers = body.get("vouchers") or []
        audit = audit_vouchers_compliance(vouchers)
        return self._send_json({"success": True, "compliance_audit": audit})

    def _booked_vouchers(self):
        if _is_mock():
            return []
        if not getattr(_REQ, "local_mode", False):
            raise ValueError("Upload a purchase register or use staged entries for hosted reporting.")
        client = get_tally_client()
        if not client.company or client.get_company_info()["name"] != client.company:
            raise ValueError("Select an open Tally company to load its Day Book.")
        if not client.fetch_master_ledgers():
            raise ValueError("Unable to load Tally ledger groups.")
        return client.fetch_vouchers(limit=None, strict=True)

    def _handle_gst_reconcile(self, body: Dict):
        g2b_name = (body.get("gstr2b_filename") or "").strip()
        g2b_data = body.get("gstr2b_data") or ""
        if not g2b_data:
            return self._send_error("Please upload a GSTR-2B file (JSON, Excel, or CSV).")
        fallback_pw = body.get("password") or body.get("pdf_password") or None
        g2b_pw = body.get("gstr2b_password") or fallback_pw
        books_pw = body.get("books_password") or fallback_pw

        g2b_path = None
        try:
            g2b_path = self._save_b64_upload(g2b_name or "gstr2b.json", g2b_data)
            g2b_items = parse_gstr2b_file(g2b_path, password=g2b_pw)
        except PermissionError as pe:
            display_name = g2b_name or (g2b_path.name if g2b_path else "GSTR-2B file")
            err_msg = str(pe).replace(g2b_path.name, display_name) if g2b_path else str(pe)
            return self._send_json(
                {
                    "success": False,
                    "error": err_msg,
                    "error_code": getattr(pe, "error_code", "PASSWORD_REQUIRED"),
                    "filename": display_name,
                    "field": "gstr2b",
                },
                status=400,
            )
        except Exception as exc:
            return self._send_error(f"Failed to parse GSTR-2B file: {exc}")

        books_data = body.get("books_data") or ""
        books_name = (body.get("books_filename") or "").strip()
        staged_vouchers = body.get("staged_vouchers") or []

        books_path = None
        try:
            if books_data:
                books_path = self._save_b64_upload(books_name or "purchase_register.xlsx", books_data)
                book_items = parse_purchase_register_file(books_path, password=books_pw)
            elif staged_vouchers:
                book_items = vouchers_to_purchase_register(staged_vouchers)
            else:
                # Fallback: try fetching live vouchers from Tally
                tally_vouchers = self._booked_vouchers()
                book_items = vouchers_to_purchase_register(tally_vouchers)
        except PermissionError as pe:
            display_name = books_name or (books_path.name if books_path else "Purchase register")
            err_msg = str(pe).replace(books_path.name, display_name) if books_path else str(pe)
            return self._send_json(
                {
                    "success": False,
                    "error": err_msg,
                    "error_code": getattr(pe, "error_code", "PASSWORD_REQUIRED"),
                    "filename": display_name,
                    "field": "books",
                },
                status=400,
            )
        except Exception as exc:
            return self._send_error(f"Failed to parse Purchase Register: {exc}")

        recon = reconcile_gstr2b(g2b_items, book_items)
        return self._send_json({"success": True, **recon})

    def _handle_gst_reconcile_export(self, body: Dict):
        import pandas as pd
        rows = body.get("rows") or []
        if not rows:
            return self._send_error("No reconciliation rows to export.")
        df = pd.DataFrame(rows)
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="GSTR-2B Reconciliation")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return self._send_json({
            "success": True,
            "filename": f"GSTR2B_Reconciliation_{int(time.time())}.xlsx",
            "file_data": b64,
        })

    def _handle_add_rule(self, body: Dict):
        try:
            rule = add_rule(
                pattern=body.get("pattern", ""),
                ledger_name=body.get("ledger_name", ""),
                voucher_type=body.get("voucher_type", ""),
                gstin=body.get("gstin", ""),
                match_type=body.get("match_type", "contains"),
            )
            return self._send_json({"success": True, "rule": rule, "rules": load_rules()})
        except ValueError as exc:
            return self._send_error(str(exc))

    def _handle_mis_analytics(self, body: Dict):
        staged = body.get("vouchers") or []
        include_tally = _strict_bool(body.get("include_tally", True), default=True)
        opening_cash = float(body.get("opening_cash", 0.0) or 0.0)

        live = []
        unavailable = False
        if include_tally and not _is_mock():
            try:
                live = self._booked_vouchers()
            except Exception:
                unavailable = True
        if include_tally:
            staged = [v for v in staged if v.get("_pushStatus") != "SUCCESS"
                      and v.get("status") != "completed" and not v.get("_postedOptional")]
        analytics = compute_mis_analytics([*staged, *live], opening_cash_balance=opening_cash)
        analytics["sources"] = {"staged_count": len(staged), "tally_live_count": len(live),
                                "tally_unavailable": unavailable}
        return self._send_json({"success": True, **analytics})

    # -- Stuck-Money Desk -------------------------------------------------
    def _load_sample_json(self, name: str) -> Optional[Dict]:
        path = _safe_resolve(SAMPLE_DIR, name)
        if not path or not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _handle_stuck_money_demo(self):
        dataset = self._load_sample_json("stuck_money_demo.json")
        if dataset is None:
            return self._send_error("Stuck-money demo dataset not found.", status=500)
        result = evaluate_stuck_money(dataset)
        return self._send_json({"success": True, "dataset": dataset, **result})

    def _handle_stuck_money_evaluate(self, body: Dict):
        dataset = body.get("dataset") or {}
        if not isinstance(dataset, dict) or not dataset:
            return self._send_error("Provide a dataset object with gst_itc / tds / receivables / payables / exports rows.")
        return self._send_json({"success": True, **evaluate_stuck_money(dataset)})

    def _handle_stuck_money_status(self, body: Dict):
        try:
            record = update_item_status(
                str(body.get("item_id") or ""),
                str(body.get("status") or ""),
                recovered_amount=body.get("recovered_amount"),
                note=str(body.get("note") or ""),
            )
        except ValueError as exc:
            return self._send_error(str(exc))
        return self._send_json({"success": True, "record": record})

    def _handle_stuck_money_export(self, body: Dict):
        dataset = body.get("dataset") or self._load_sample_json("stuck_money_demo.json") or {}
        result = evaluate_stuck_money(dataset)
        csv_text = queue_to_csv(result)
        return self._send_json({
            "success": True,
            "filename": f"stuck_money_queue_{int(time.time())}.csv",
            "csv": csv_text,
        })

    # -- Month-Close Gate ---------------------------------------------------
    def _handle_intake_demo(self, body: Dict):
        demo = self._load_sample_json("intake_gate_demo.json")
        if demo is None:
            return self._send_error("Intake gate demo dataset not found.", status=500)
        variant = str(body.get("variant") or "messy").strip().lower()
        if variant == "clean":
            documents = demo["clean_bundle"]["documents"]
            vouchers = demo["clean_bundle"]["vouchers"]
        else:
            documents = demo["documents"]
            vouchers = demo["vouchers"]
        result = evaluate_intake(demo["profile"], documents, vouchers,
                                 state=demo.get("prior_state"))
        return self._send_json({
            "success": True, "variant": variant,
            "profile": demo["profile"], "documents": documents,
            "vouchers": vouchers, **public_result(result),
        })

    def _handle_intake_evaluate(self, body: Dict):
        profile = body.get("profile") or {}
        if not profile:
            return self._send_error("Provide an intake profile (client, GSTINs, period, expected documents).")
        result = evaluate_intake(profile, body.get("documents") or [],
                                 body.get("vouchers") or [],
                                 state=load_intake_state())
        return self._send_json({"success": True, **public_result(result)})


    # -- Phase 2: imports, contacts, reply tracking ----------------------
    def _phase2_file_bytes(self, body: Dict) -> bytes:
        b64_data = body.get("file_data") or body.get("data_base64") or ""
        if "," in b64_data and b64_data[:30].lower().startswith("data:"):
            b64_data = b64_data.split(",", 1)[1]
        if not b64_data:
            raise ValueError("No file data received (file_data base64).")
        try:
            return base64.b64decode(b64_data)
        except Exception as exc:
            raise ValueError(f"Failed to decode base64 file data: {exc}")

    def _handle_phase2(self, path: str, body: Dict):
        try:
            as_of = _phase2_parse_date(body.get("as_of"))
            file_password = body.get("password") or body.get("pdf_password") or None
            if path == "/api/phase2/import/preview":
                parsed = parse_import(
                    body.get("kind"), body.get("filename") or "upload",
                    self._phase2_file_bytes(body),
                    body.get("client") or "",
                    body.get("direction") or "auto",
                    password=file_password)
                preview = {k: v for k, v in parsed.items() if k != "rows"}
                preview["preview_rows"] = parsed["rows"][:20]
                return self._send_json({"success": True, **preview})
            if path == "/api/phase2/import/commit":
                parsed = parse_import(
                    body.get("kind"), body.get("filename") or "upload",
                    self._phase2_file_bytes(body),
                    body.get("client") or "",
                    body.get("direction") or "auto",
                    password=file_password)
                result = commit_import(parsed)
                queue = phase2_queue(as_of=as_of)
                return self._send_json(
                    {"success": True, "import": result, **queue})
            if path == "/api/phase2/import/demo":
                return self._send_json(
                    {"success": True, **load_phase2_demo(as_of=as_of)})
            if path == "/api/phase2/queue":
                return self._send_json(
                    {"success": True, **phase2_queue(as_of=as_of)})
            if path == "/api/phase2/reset":
                if not body.get("confirm"):
                    return self._send_error(
                        "Pass confirm=true to clear Phase 2 imports, "
                        "contacts and timeline.")
                reset_state()
                return self._send_json({"success": True, "reset": True})
            if path == "/api/phase2/contacts/list":
                return self._send_json({
                    "success": True,
                    "contacts": list_contacts(body.get("query") or "")})
            if path == "/api/phase2/contacts/save":
                contact = save_contact(body.get("contact") or body)
                return self._send_json({"success": True, "contact": contact})
            if path == "/api/phase2/contacts/delete":
                ok = delete_contact(str(body.get("id") or ""))
                return self._send_json({"success": ok})
            if path == "/api/phase2/contacts/export":
                return self._send_json({
                    "success": True, "filename": "contacts.csv",
                    "csv": contacts_to_csv(list_contacts())})
            if path == "/api/phase2/timeline/add":
                event = add_timeline_event(body.get("event") or body)
                queue = phase2_queue(as_of=as_of)
                return self._send_json(
                    {"success": True, "event": event, **queue})
            if path == "/api/phase2/timeline/list":
                return self._send_json({
                    "success": True,
                    "events": list_timeline(body.get("item_id"))})
            if path == "/api/phase2/followups":
                queue = phase2_queue(as_of=as_of)
                return self._send_json({
                    "success": True, "followups": queue["followups"],
                    "unmatched_counterparties":
                    queue["unmatched_counterparties"]})
            if path == "/api/phase2/export":
                what = str(body.get("what") or "queue").lower()
                queue = phase2_queue(as_of=as_of)
                exports = {
                    "queue": ("stuck_money_queue.csv",
                              queue_to_csv(queue)),
                    "contacts": ("contacts.csv",
                                 contacts_to_csv(list_contacts())),
                    "timeline": ("reply_timeline.csv",
                                 timeline_to_csv(list_timeline())),
                    "followups": ("followups_due.csv",
                                  followups_to_csv(queue["followups"])),
                }
                if what not in exports:
                    return self._send_error(
                        f"Unknown export '{what}'. Allowed: "
                        f"{', '.join(exports)}")
                filename, csv_text = exports[what]
                return self._send_json({"success": True,
                                        "filename": filename,
                                        "csv": csv_text})
            return self._send_error(f"Unknown Phase 2 endpoint {path}",
                                    status=404)
        except PermissionError as pe:
            return self._send_json(
                {
                    "success": False,
                    "error": str(pe),
                    "error_code": getattr(pe, "error_code", "PASSWORD_REQUIRED"),
                    "filename": (body.get("filename") or "upload").strip(),
                },
                status=400,
            )
        except ValueError as exc:
            return self._send_error(str(exc))
        except Exception as exc:
            traceback.print_exc()
            return self._send_error(f"Phase 2 error: {exc}", status=500)


    # -- Phase 3: GST monthly close pack -------------------------------
    def _handle_phase3(self, path: str, body: Dict):
        """All POST, auth-required. Payloads documented in
        sample_data/phase3/README.md. Nothing files or sends."""
        try:
            as_of = _phase2_parse_date(body.get("as_of"))
            if path == "/api/phase3/demo":
                return self._send_json(
                    {"success": True, **phase3_load_demo(as_of=as_of)})
            if path == "/api/phase3/evaluate":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True,
                     **phase3_evaluate_dataset(dataset, as_of=as_of)})
            if path == "/api/phase3/import/preview":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True, **phase3_preview_import(dataset)})
            if path == "/api/phase3/import/commit":
                dataset = body.get("dataset") or body
                record = phase3_commit_import(
                    dataset, filename=body.get("filename")
                    or "gst_close_dataset.json")
                result = phase3_evaluate_stored(as_of=as_of)
                return self._send_json(
                    {"success": True, "import": record, **result})
            if path == "/api/phase3/from-phase2":
                dataset = dataset_from_phase2(
                    client=body.get("client"), period=body.get("period"))
                if body.get("commit"):
                    record = phase3_commit_import(
                        dataset, filename="phase2-adapter")
                    result = phase3_evaluate_stored(as_of=as_of)
                    return self._send_json(
                        {"success": True, "import": record,
                         "adapter_note": dataset["adapter_note"],
                         **result})
                return self._send_json(
                    {"success": True, "dataset": dataset,
                     **phase3_evaluate_dataset(dataset, as_of=as_of)})
            if path == "/api/phase3/workspaces":
                return self._send_json(
                    {"success": True,
                     "workspaces": phase3_list_workspaces()})
            if path == "/api/phase3/workspace":
                return self._send_json(
                    {"success": True, **phase3_evaluate_stored(
                        client=body.get("client"),
                        period=body.get("period"), as_of=as_of)})
            if path == "/api/phase3/decision/record":
                decision = phase3_record_decision(
                    body.get("decision") or body)
                result = phase3_evaluate_stored(
                    client=decision.get("client"),
                    period=decision.get("period"), as_of=as_of)
                return self._send_json(
                    {"success": True, "decision": decision, **result})
            if path == "/api/phase3/checklist/update":
                updated = phase3_update_checklist(
                    body.get("client") or "", body.get("period"),
                    body.get("checklist_inputs") or {})
                result = phase3_evaluate_stored(
                    client=body.get("client"), period=body.get("period"),
                    as_of=as_of)
                return self._send_json(
                    {"success": True, **updated, **result})
            if path == "/api/phase3/export":
                what = str(body.get("what") or "register").lower()
                if body.get("dataset"):
                    result = phase3_evaluate_dataset(
                        body["dataset"], as_of=as_of)
                else:
                    result = phase3_evaluate_stored(
                        client=body.get("client"),
                        period=body.get("period"), as_of=as_of)
                if what == "json":
                    return self._send_json(
                        {"success": True,
                         "filename": "gst_close_pack.json",
                         "json": result})
                filename, csv_text = phase3_export_pack(result, what)
                return self._send_json(
                    {"success": True, "filename": filename,
                     "csv": csv_text})
            if path == "/api/phase3/reset":
                if not body.get("confirm"):
                    return self._send_error(
                        "Pass confirm=true to clear Phase 3 GST close "
                        "workspaces and decisions.")
                phase3_reset_state()
                return self._send_json({"success": True, "reset": True})
            return self._send_error(f"Unknown Phase 3 endpoint {path}",
                                    status=404)
        except ValueError as exc:
            return self._send_error(str(exc))
        except Exception as exc:
            traceback.print_exc()
            return self._send_error(f"Phase 3 error: {exc}", status=500)

    def _handle_phase4(self, path: str, body: Dict):
        """All POST, auth-required. Income-tax/TDS desk; payloads in
        sample_data/phase4/README.md. Nothing files or sends."""
        try:
            as_of = _phase2_parse_date(body.get("as_of"))
            if path == "/api/phase4/demo":
                return self._send_json(
                    {"success": True, **phase4_load_demo(as_of=as_of)})
            if path == "/api/phase4/evaluate":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True,
                     **phase4_evaluate_dataset(dataset, as_of=as_of)})
            if path == "/api/phase4/import/preview":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True, **phase4_preview_import(dataset)})
            if path == "/api/phase4/import/commit":
                dataset = body.get("dataset") or body
                record = phase4_commit_import(
                    dataset, filename=body.get("filename")
                    or "income_tax_dataset.json")
                result = phase4_evaluate_stored(as_of=as_of)
                return self._send_json(
                    {"success": True, "import": record, **result})
            if path == "/api/phase4/import/csv":
                parsed = phase4_parse_csv(
                    str(body.get("kind") or ""), str(body.get("content") or ""),
                    str(body.get("client") or ""), body.get("fy"),
                    filename=body.get("filename") or "import.csv")
                if body.get("commit"):
                    record = phase4_commit_import(
                        parsed["dataset"],
                        filename=body.get("filename") or "import.csv")
                    result = phase4_evaluate_stored(as_of=as_of)
                    return self._send_json(
                        {"success": True, "import": record,
                         "rows": parsed["rows"],
                         "errors": parsed["errors"], **result})
                return self._send_json(
                    {"success": True, "preview": True,
                     "rows": parsed["rows"], "errors": parsed["errors"],
                     "warnings": parsed["warnings"],
                     **phase4_preview_import(parsed["dataset"])})
            if path == "/api/phase4/from-phase2":
                dataset = phase4_dataset_from_phase2(
                    client=body.get("client"), fy=body.get("fy"))
                if body.get("commit"):
                    record = phase4_commit_import(
                        dataset, filename="phase2-adapter")
                    result = phase4_evaluate_stored(as_of=as_of)
                    return self._send_json(
                        {"success": True, "import": record,
                         "adapter_note": dataset["adapter_note"], **result})
                return self._send_json(
                    {"success": True, "dataset": dataset,
                     **phase4_evaluate_dataset(dataset, as_of=as_of)})
            if path == "/api/phase4/workspaces":
                return self._send_json(
                    {"success": True,
                     "workspaces": phase4_list_workspaces(as_of=as_of)})
            if path == "/api/phase4/workspace":
                return self._send_json(
                    {"success": True, **phase4_evaluate_stored(
                        client=body.get("client"), fy=body.get("fy"),
                        as_of=as_of)})
            if path == "/api/phase4/action":
                action = phase4_record_action(body.get("action") or body)
                result = phase4_evaluate_stored(
                    client=action.get("client"), fy=action.get("fy"),
                    as_of=as_of)
                return self._send_json(
                    {"success": True, "action": action, **result})
            if path == "/api/phase4/export":
                what = str(body.get("what") or "receivables").lower()
                if body.get("dataset"):
                    result = phase4_evaluate_dataset(
                        body["dataset"], as_of=as_of)
                else:
                    result = phase4_evaluate_stored(
                        client=body.get("client"), fy=body.get("fy"),
                        as_of=as_of)
                if what == "json":
                    return self._send_json(
                        {"success": True,
                         "filename": "income_tax_pack.json",
                         "json": result})
                filename, csv_text = phase4_export_pack(result, what)
                return self._send_json(
                    {"success": True, "filename": filename,
                     "csv": csv_text})
            if path == "/api/phase4/reset":
                if not body.get("confirm"):
                    return self._send_error(
                        "Pass confirm=true to clear Phase 4 income-tax "
                        "workspaces.")
                phase4_reset_state()
                return self._send_json({"success": True, "reset": True})
            return self._send_error(f"Unknown Phase 4 endpoint {path}",
                                    status=404)
        except ValueError as exc:
            return self._send_error(str(exc))
        except Exception as exc:
            traceback.print_exc()
            return self._send_error(f"Phase 4 error: {exc}", status=500)

    def _handle_phase5(self, path: str, body: Dict):
        """All POST, auth-required. Balance-sheet close / audit readiness;
        payloads in sample_data/phase5/README.md. Nothing files or sends."""
        try:
            as_of = _phase2_parse_date(body.get("as_of"))
            if path == "/api/phase5/demo":
                return self._send_json(
                    {"success": True, **phase5_load_demo(as_of=as_of)})
            if path == "/api/phase5/evaluate":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True,
                     **phase5_evaluate_dataset(dataset, as_of=as_of)})
            if path == "/api/phase5/import/preview":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True, **phase5_preview_import(dataset)})
            if path == "/api/phase5/import/commit":
                dataset = body.get("dataset") or body
                record = phase5_commit_import(
                    dataset, source=body.get("filename") or "close_audit.json")
                result = phase5_evaluate_stored(as_of=as_of)
                return self._send_json(
                    {"success": True, "import": record, **result})
            if path == "/api/phase5/import/csv":
                parsed = phase5_parse_csv(
                    str(body.get("kind") or ""), str(body.get("content") or ""),
                    str(body.get("client") or ""), body.get("fy"),
                    entity_type=body.get("entity_type"))
                if body.get("commit"):
                    record = phase5_commit_import(
                        parsed["dataset"],
                        source=body.get("filename") or "import.csv")
                    result = phase5_evaluate_stored(
                        client=body.get("client"), fy=body.get("fy"),
                        as_of=as_of)
                    return self._send_json(
                        {"success": True, "import": record,
                         "rows": parsed.get("rows"),
                         "errors": parsed.get("errors"), **result})
                return self._send_json(
                    {"success": True, "preview": True,
                     "rows": parsed.get("rows"),
                     "errors": parsed.get("errors"),
                     "warnings": parsed.get("warnings"),
                     **phase5_preview_import(parsed["dataset"])})
            if path == "/api/phase5/workspaces":
                return self._send_json(
                    {"success": True,
                     "workspaces": phase5_list_workspaces(as_of=as_of)})
            if path == "/api/phase5/workspace":
                return self._send_json(
                    {"success": True, **phase5_evaluate_stored(
                        client=body.get("client"), fy=body.get("fy"),
                        as_of=as_of)})
            if path == "/api/phase5/action":
                action_in = body.get("action") or body
                action = phase5_record_action(action_in)
                result = phase5_evaluate_stored(
                    client=(action.get("client") if isinstance(action, dict)
                            else None) or action_in.get("client"),
                    fy=(action.get("fy") if isinstance(action, dict)
                        else None) or action_in.get("fy"),
                    as_of=as_of)
                return self._send_json(
                    {"success": True, "action": action, **result})
            if path == "/api/phase5/export":
                what = str(body.get("what") or "close_pack_json")
                pack = phase5_export_pack(
                    body.get("client"), body.get("fy"), what)
                if isinstance(pack, (list, tuple)):
                    filename, content = pack[0], pack[1]
                    pack = {"filename": filename, "content": content,
                            "content_type": "text/csv"}
                return self._send_json({"success": True, **pack})
            if path == "/api/phase5/reset":
                if not body.get("confirm"):
                    return self._send_error(
                        "Pass confirm=true to clear Phase 5 close workspaces.")
                phase5_reset_state()
                return self._send_json({"success": True, "reset": True})
            return self._send_error(f"Unknown Phase 5 endpoint {path}",
                                    status=404)
        except ValueError as exc:
            return self._send_error(str(exc))
        except Exception as exc:
            traceback.print_exc()
            return self._send_error(f"Phase 5 error: {exc}", status=500)

    def _handle_phase6(self, path: str, body: Dict):
        """All POST, auth-required. Export desk (client + FY + IEC);
        payloads in sample_data/phase6/README.md. Nothing files,
        transfers or sends."""
        try:
            as_of = _phase2_parse_date(body.get("as_of"))
            if path == "/api/phase6/demo":
                return self._send_json(
                    {"success": True, **phase6_load_demo(as_of=as_of)})
            if path == "/api/phase6/evaluate":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True,
                     **phase6_evaluate_dataset(dataset, as_of=as_of)})
            if path == "/api/phase6/import/preview":
                dataset = body.get("dataset") or body
                return self._send_json(
                    {"success": True, **phase6_preview_import(dataset)})
            if path == "/api/phase6/import/commit":
                dataset = body.get("dataset") or body
                record = phase6_commit_import(
                    dataset, source=body.get("filename")
                    or "export_desk.json")
                result = phase6_evaluate_stored(as_of=as_of)
                return self._send_json(
                    {"success": True, "import": record, **result})
            if path == "/api/phase6/import/csv":
                parsed = phase6_parse_csv(
                    str(body.get("kind") or ""),
                    str(body.get("content") or ""),
                    str(body.get("client") or ""), body.get("fy"),
                    iec=body.get("iec"),
                    filename=body.get("filename"))
                if body.get("commit"):
                    record = phase6_commit_import(
                        parsed["dataset"],
                        source=body.get("filename") or "import.csv")
                    result = phase6_evaluate_stored(
                        client=body.get("client"), fy=body.get("fy"),
                        iec=body.get("iec"), as_of=as_of)
                    return self._send_json(
                        {"success": True, "import": record,
                         "rows": parsed.get("rows"),
                         "errors": parsed.get("errors"), **result})
                return self._send_json(
                    {"success": True, "preview": True,
                     "rows": parsed.get("rows"),
                     "errors": parsed.get("errors"),
                     "warnings": parsed.get("warnings"),
                     **phase6_preview_import(parsed["dataset"])})
            if path == "/api/phase6/workspaces":
                return self._send_json(
                    {"success": True,
                     "workspaces": phase6_list_workspaces(as_of=as_of)})
            if path == "/api/phase6/workspace":
                return self._send_json(
                    {"success": True, **phase6_evaluate_stored(
                        client=body.get("client"), fy=body.get("fy"),
                        iec=body.get("iec"), as_of=as_of)})
            if path == "/api/phase6/action":
                action_in = body.get("action") or body
                action = phase6_record_action(action_in)
                result = phase6_evaluate_stored(
                    client=(action.get("client")
                            if isinstance(action, dict) else None)
                    or action_in.get("client"),
                    fy=(action.get("fy") if isinstance(action, dict)
                        else None) or action_in.get("fy"),
                    iec=(action.get("iec") if isinstance(action, dict)
                         else None) or action_in.get("iec"),
                    as_of=as_of)
                return self._send_json(
                    {"success": True, "action": action, **result})
            if path == "/api/phase6/export":
                what = str(body.get("what") or "export_pack_json")
                pack = phase6_export_pack(
                    body.get("client"), body.get("fy"), what,
                    iec=body.get("iec"))
                if isinstance(pack, (list, tuple)):
                    filename, content = pack[0], pack[1]
                    pack = {"filename": filename, "content": content,
                            "content_type": "text/csv"}
                return self._send_json({"success": True, **pack})
            if path == "/api/phase6/reset":
                if not body.get("confirm"):
                    return self._send_error(
                        "Pass confirm=true to clear Phase 6 export "
                        "workspaces.")
                phase6_reset_state()
                return self._send_json({"success": True, "reset": True})
            return self._send_error(f"Unknown Phase 6 endpoint {path}",
                                    status=404)
        except ValueError as exc:
            return self._send_error(str(exc))
        except Exception as exc:
            traceback.print_exc()
            return self._send_error(f"Phase 6 error: {exc}", status=500)

    def _handle_intake_accept(self, body: Dict):
        profile = body.get("profile") or {}
        if not profile:
            return self._send_error("Provide an intake profile to accept.")
        result = accept_intake(profile, body.get("documents") or [],
                               body.get("vouchers") or [],
                               override_reason=str(body.get("override_reason") or ""))
        return self._send_json({"success": bool(result.get("accepted")),
                                **public_result(result)})


def run_web_server(port: int = 8080, host: str = "127.0.0.1"):
    server_address = (host, port)
    httpd = ThreadingHTTPServer(server_address, TallyApiHandler)
    url = f"http://localhost:{port}"
    print(f"\n=======================================================")
    print(f"🚀 Tally AI Bridge Web UI is running at:")
    print(f"👉 {url}")
    print(f"=======================================================\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        httpd.server_close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Tally AI Web UI")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)), help="Web port")
    parser.add_argument("--host", type=str, default=os.environ.get("HOST", "127.0.0.1"), help="Listen host")
    args = parser.parse_args()
    run_web_server(port=args.port, host=args.host)
