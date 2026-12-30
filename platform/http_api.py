"""HTTP routes for the platform control plane.

Two layers:

* :func:`dispatch` — a pure function ``(service, llm_slot, admin_token,
  method, path, headers, body) -> (status, dict)`` that the coordinator
  can call from the existing ``web/server.py`` handler, and that tests
  can exercise without sockets.
* :class:`PlatformHTTPMixin` — a ``BaseHTTPRequestHandler`` mixin that
  wires ``dispatch`` to real requests when the coordinator prefers that.

Auth model (fail closed):

* ``admin`` routes need ``X-Admin-Token`` matching the configured admin
  token. With no admin token configured they return 503, never open.
* ``member`` routes need ``X-User-Id``. This header is *only* trustworthy
  if the coordinator's session layer sets it after authenticating the
  user and strips any client-supplied copy — see ``platform/README.md``.
  Membership/role/credits are then enforced in the service layer.
There is no trial and no admin approval: signup is active
immediately (starter credits anti-farming limited); parsing is
included and only posting a voucher charges a credit. Admins
grant/suspend/view.
* ``agent`` routes need ``Authorization: Bearer <agent_token>``.
* The LLM key is write-only over HTTP: no route returns it.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import threading
import time
from urllib.parse import parse_qs, urlparse

from .errors import PlatformError, bad_request, forbidden, unauthorized

MAX_BODY_BYTES = 1024 * 1024

ROUTES = (
    {"method": "GET", "path": "/api/platform/health", "auth": "none",
     "description": "Liveness + whether signing secret is ephemeral."},
    {"method": "POST", "path": "/api/platform/signup", "auth": "none",
     "description": "Self-serve signup {email,password,display_name,workspace_name,device_id}; "
                    "active immediately, no approval. Starter credits: one grant per "
                    "canonical mailbox, disposable domains refused, IP/device caps. "
                    "Rate-limited."},
    {"method": "POST", "path": "/api/platform/auth/request-verification",
     "auth": "none",
     "description": "Request an email-verification link {email}. Generic response; "
                    "honest delivery mode (SMTP or dev sink, never fake-sent)."},
    {"method": "POST", "path": "/api/platform/auth/verify-email", "auth": "none",
     "description": "Consume a verification token {token} (hashed, expiring, single-use)."},
    {"method": "POST", "path": "/api/platform/auth/forgot-password", "auth": "none",
     "description": "Request a password-reset link {email}. Generic response."},
    {"method": "POST", "path": "/api/platform/auth/reset-password", "auth": "none",
     "description": "Consume a reset token {token,password}; revokes tokens/sessions."},
    {"method": "POST", "path": "/api/platform/auth/change-password",
     "auth": "member",
     "description": "Change own password {current_password,new_password}."},
    {"method": "GET", "path": "/api/platform/plans", "auth": "none",
     "description": "Plans + credit packs catalog; payments_live is explicit."},
    {"method": "GET", "path": "/api/platform/users", "auth": "admin",
     "description": "List users (admin view)."},
    {"method": "POST", "path": "/api/platform/users/{user_id}/reactivate",
     "auth": "admin", "description": "Undo a user suspension."},
    {"method": "POST", "path": "/api/platform/users/{user_id}/suspend", "auth": "admin",
     "description": "Suspend a user {reason}."},
    {"method": "GET", "path": "/api/platform/audit", "auth": "admin",
     "description": "Global audit log."},
    {"method": "GET", "path": "/api/platform/connectors", "auth": "admin",
     "description": "Connector registry + agents (served by web/server.py bridge)."},
    {"method": "GET", "path": "/api/platform/workspaces", "auth": "admin",
     "description": "List workspaces with members/companies/balance (admin view)."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/reactivate",
     "auth": "admin", "description": "Undo a workspace suspension."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/checkout",
     "auth": "member",
     "description": "Checkout {item_id, provider?}; honest "
                    "payments_not_live placeholder until PAYMENTS_LIVE=1 "
                    "+ provider keys, then Razorpay order / Stripe "
                    "session. Never grants credits directly."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/checkout/verify",
     "auth": "member",
     "description": "Verify Razorpay browser-callback signature; "
                    "grants nothing (webhook grants)."},
    {"method": "POST", "path": "/api/platform/payments/{provider}/webhook",
     "auth": "provider_signature",
     "description": "Razorpay/Stripe webhook; signature-verified, "
                    "amount-checked, idempotent credit grant."},
    {"method": "GET", "path": "/api/platform/capture/whatsapp/webhook",
     "auth": "verify_token",
     "description": "WhatsApp Cloud API hub challenge handshake."},
    {"method": "POST", "path": "/api/platform/capture/whatsapp/webhook",
     "auth": "provider_signature",
     "description": "WhatsApp Cloud API message events "
                    "(X-Hub-Signature-256); official API only."},
    {"method": "GET", "path": "/api/platform/capture/inbox",
     "auth": "admin", "description": "Captured WhatsApp/email items."},
    {"method": "POST", "path": "/api/platform/capture/email/poll",
     "auth": "admin",
     "description": "Poll configured IMAP mailbox once (honest "
                    "not_configured without IMAP_* env)."},
    {"method": "GET", "path": "/api/platform/launch-status",
     "auth": "admin",
     "description": "Payments/SMTP/capture configured-or-missing "
                    "status; never secret values."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/suspend",
     "auth": "admin", "description": "Suspend workspace {reason}."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/members",
     "auth": "admin", "description": "Add/update member {user_id, role}."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/companies",
     "auth": "member_or_admin",
     "description": "Register a company {company_id, display_name}; workspace "
                    "owner/admin self-serve (binds the web company ACL), or admin."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/credits/grant",
     "auth": "admin",
     "description": "Grant/purchase/refund credits {amount, idempotency_key, memo, kind}."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/balance",
     "auth": "member", "description": "Credit balance + ledger history."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/usage",
     "auth": "member", "description": "Usage summary by metric."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/usage/charge",
     "auth": "admin",
     "description": "Internal/admin only: enforce + meter + debit "
                    "{metric, quantity, credits, idempotency_key}. Members "
                    "can never call this — paid actions charge server-side."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/audit",
     "auth": "admin", "description": "Audit log for a workspace."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/consent",
     "auth": "member_or_admin",
     "description": "Grant provider-bound consent {provider, destination, purposes}."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/consent",
     "auth": "member_or_admin", "description": "List consent grants."},
    {"method": "POST",
     "path": "/api/platform/workspaces/{workspace_id}/consent/{grant_id}/revoke",
     "auth": "member_or_admin", "description": "Revoke one consent grant (idempotent)."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/consent/evaluate",
     "auth": "member",
     "description": "Evaluate consent {provider, destination, purpose, mode, is_demo}."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/pairing-codes",
     "auth": "member_or_admin",
     "description": "Mint one-time connector pairing code {allowed_companies, ttl_minutes}."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/agents",
     "auth": "member_or_admin",
     "description": "List connector agents (no token hashes) for pairing wizard."},
    {"method": "POST", "path": "/api/platform/agents/{agent_id}/status", "auth": "admin",
     "description": "Set agent status {status: active|suspended|revoked}."},
    {"method": "POST", "path": "/api/platform/agents/{agent_id}/companies",
     "auth": "admin", "description": "Replace agent company ACL {companies}."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/jobs",
     "auth": "member",
     "description": "Enqueue signed job {company_id, job_type, payload, idempotency_key}."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/jobs",
     "auth": "member", "description": "List jobs (?status=queued|claimed|completed|failed|cancelled|expired). "
                    "Queued jobs expire after 72h with credit refund."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/jobs/{job_id}/cancel",
     "auth": "member", "description": "Cancel a queued job; credit hold auto-refunded. "
                    "Claimed/completed jobs cannot be cancelled."},
    {"method": "DELETE", "path": "/api/platform/workspaces/{workspace_id}/jobs/{job_id}",
     "auth": "member", "description": "Same as POST .../cancel (JSON response, never a dropped connection)."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/companies/{company_id}/masters/sync",
     "auth": "member", "description": "Queue a free tally.masters sync job via the connector (deduped)."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/companies/{company_id}/masters",
     "auth": "member", "description": "Cached Tally ledger masters for a company + synced_at."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/masters",
     "auth": "member", "description": "Cached masters for every company in the workspace."},
    {"method": "POST", "path": "/api/platform/agent/pair", "auth": "pairing_code",
     "description": "Consume pairing code {pairing_code, agent_name}; returns credentials once."},
    {"method": "POST", "path": "/api/platform/agent/heartbeat", "auth": "agent",
     "description": "Agent heartbeat {meta}."},
    {"method": "POST", "path": "/api/platform/agent/jobs/claim", "auth": "agent",
     "description": "Claim next signed job {lease_seconds}; {job: null} when idle."},
    {"method": "POST", "path": "/api/platform/agent/jobs/{job_id}/complete",
     "auth": "agent", "description": "Complete claimed job {result}."},
    {"method": "POST", "path": "/api/platform/agent/jobs/{job_id}/fail",
     "auth": "agent", "description": "Fail claimed job {error, retryable, backoff_seconds}."},
    {"method": "GET", "path": "/api/platform/llm/status", "auth": "admin",
     "description": "Masked LLM key status. Never returns the key."},
    {"method": "POST", "path": "/api/platform/llm/key", "auth": "admin",
     "description": "Save LLM key {provider, api_key, model}. Write-only."},
    {"method": "POST", "path": "/api/platform/llm/clear", "auth": "admin",
     "description": "Remove saved LLM key."},
    {"method": "POST", "path": "/api/platform/llm/test", "auth": "admin",
     "description": "Test LLM key {live: bool}; stub unless live and key present."},
    {"method": "GET", "path": "/api/platform/workspaces/{workspace_id}/providers",
     "auth": "member",
     "description": "Provider catalog + saved (masked) connections. "
                    "Live-capable: Odoo/Zoho/QuickBooks/Xero; "
                    "Busy/Marg/Vyapar are file-import only."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/providers/{provider}",
     "auth": "member",
     "description": "Save provider credentials {credentials} encrypted, "
                    "write-only; saved is not connected until test passes."},
    {"method": "POST", "path": "/api/platform/workspaces/{workspace_id}/providers/{provider}/test",
     "auth": "member",
     "description": "Test saved provider connection against the real API; "
                    "file-import providers return honest file_import status."},
    {"method": "DELETE", "path": "/api/platform/workspaces/{workspace_id}/providers/{provider}",
     "auth": "member", "description": "Disconnect/delete saved provider credentials."},
)


def _header(headers: dict, name: str) -> str:
    for key, value in (headers or {}).items():
        if key.lower() == name.lower():
            return str(value).strip()
    return ""


def _require_admin(headers, admin_token) -> None:
    if not admin_token:
        raise PlatformError(
            "admin_not_configured",
            "Admin routes are disabled until PLATFORM_ADMIN_TOKEN is set.", 503)
    supplied = _header(headers, "X-Admin-Token")
    if not supplied or not hmac.compare_digest(supplied, admin_token):
        raise unauthorized("Admin token required.")


_SIGNUP_LOCK = threading.Lock()
_SIGNUP_HITS: dict[str, list[float]] = {}


def _auth_rate_ok(email: str, limit: int = 5, window: int = 3600) -> bool:
    """Per-email auth throttle (the web layer adds a per-IP throttle).
    Bounds credential-stuffing/account-farming through the public route."""
    now = time.time()
    key = str(email or "").strip().lower()[:254]
    with _SIGNUP_LOCK:
        hits = [t for t in _SIGNUP_HITS.get(key, []) if now - t < window]
        if len(hits) >= limit:
            _SIGNUP_HITS[key] = hits
            return False
        hits.append(now)
        _SIGNUP_HITS[key] = hits
        return True


def _is_admin(headers, admin_token) -> bool:
    supplied = _header(headers, "X-Admin-Token")
    return bool(admin_token and supplied
                and hmac.compare_digest(supplied, admin_token))


def _require_user(headers) -> str:
    user_id = _header(headers, "X-User-Id")
    if not user_id:
        raise unauthorized("Signed-in user required.")
    return user_id


def _agent_token(headers) -> str:
    auth = _header(headers, "Authorization")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return _header(headers, "X-Agent-Token")


def _body_dict(body) -> dict:
    if body in (None, b"", ""):
        return {}
    if isinstance(body, dict):
        return body
    if isinstance(body, (bytes, bytearray)):
        if len(body) > MAX_BODY_BYTES:
            raise bad_request("Request body is too large.")
        try:
            body = body.decode("utf-8")
        except UnicodeDecodeError:
            raise bad_request("Request body must be UTF-8 JSON.") from None
    if isinstance(body, str):
        if not body.strip():
            return {}
        try:
            body = json.loads(body)
        except ValueError:
            raise bad_request("Request body must be valid JSON.") from None
    if not isinstance(body, dict):
        raise bad_request("Request body must be a JSON object.")
    return body


def dispatch(service, llm_slot, admin_token, method: str, path: str,
             headers: dict | None = None, body=None) -> tuple[int, dict]:
    """Route one request. Returns ``(http_status, json_dict)``."""
    headers = headers or {}
    method = str(method or "").upper()
    parsed = urlparse(path or "")
    route = parsed.path.rstrip("/") or "/"
    query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    try:
        data = _body_dict(body)
        raw = body if isinstance(body, (bytes, bytearray)) else \
            json.dumps(data).encode("utf-8")
        payload = _route(service, llm_slot, admin_token, method, route,
                         query, headers, data, raw_body=bytes(raw))
        if payload.get("status") == "payments_not_live":
            # Honest placeholder: not implemented, nothing charged.
            return 501, payload
        return 200, payload
    except PlatformError as exc:
        return exc.status, exc.to_dict()
    except Exception:  # never leak internals (or secrets) to the client
        return 500, {"error": {"code": "internal_error",
                               "message": "Something went wrong on the server."}}


def _route(service, llm_slot, admin_token, method, route, query, headers, data, raw_body=b""):
    def match(pattern):
        regex = re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", pattern)
        found = re.fullmatch(regex, route)
        return found.groupdict() if found else None

    if method == "GET" and route == "/api/platform/health":
        return {"ok": True,
                "signing_secret_ephemeral": bool(
                    getattr(service, "signing_secret_is_ephemeral", False)),
                "routes": len(ROUTES)}

    # -- agent (outbound-only connector) routes -------------------------
    if method == "POST" and route == "/api/platform/agent/pair":
        return service.pair_agent(data.get("pairing_code"),
                                  data.get("agent_name", ""))
    if method == "POST" and route == "/api/platform/agent/heartbeat":
        return service.heartbeat(_agent_token(headers), data.get("meta") or {})
    if method == "POST" and route == "/api/platform/agent/jobs/claim":
        claimed = service.claim_job(_agent_token(headers),
                                    data.get("lease_seconds", 120))
        return {"job": claimed}
    params = match("/api/platform/agent/jobs/{job_id}/complete")
    if method == "POST" and params:
        return service.complete_job(_agent_token(headers), params["job_id"],
                                    data.get("result"))
    params = match("/api/platform/agent/jobs/{job_id}/fail")
    if method == "POST" and params:
        return service.fail_job(_agent_token(headers), params["job_id"],
                                data.get("error", ""),
                                retryable=data.get("retryable", True) is True,
                                backoff_seconds=data.get("backoff_seconds"))

    # -- LLM key slot (admin, write-only) --------------------------------
    if route.startswith("/api/platform/llm/"):
        _require_admin(headers, admin_token)
        if llm_slot is None:
            raise PlatformError("llm_not_configured",
                                "LLM key slot is not configured.", 503)
        if method == "GET" and route == "/api/platform/llm/status":
            return llm_slot.status()
        if method == "POST" and route == "/api/platform/llm/key":
            return llm_slot.set_key(data.get("provider"), data.get("api_key"),
                                    data.get("model", ""))
        if method == "POST" and route == "/api/platform/llm/clear":
            return llm_slot.clear_key()
        if method == "POST" and route == "/api/platform/llm/test":
            return llm_slot.test_connection(live=data.get("live") is True)

    # -- self-serve signup + email auth (public, rate-limited) ----------
    # Signup is active immediately with starter credits: no admin
    # approval, no trial. Verification/reset tokens are hashed,
    # expiring and single-use; delivery is honest (SMTP or dev sink).
    if method == "POST" and route == "/api/platform/signup":
        if str(data.get("website") or "").strip():
            # Honeypot field humans never fill: generic refusal.
            raise bad_request("Signup could not be completed.")
        if not _auth_rate_ok("signup:" + str(data.get("email") or "")):
            raise PlatformError("rate_limited",
                                "Too many signup attempts for this email. "
                                "Wait and retry.", 429)
        return service.signup(
            data.get("email"), data.get("password"),
            data.get("display_name", ""), data.get("workspace_name", ""),
            client_ip=_header(headers, "X-Client-IP"),
            device_fingerprint=str(data.get("device_id") or "")[:200])
    if method == "POST" and route in (
            "/api/platform/auth/request-verification",
            "/api/platform/auth/forgot-password"):
        if str(data.get("website") or "").strip():
            raise bad_request("Request could not be completed.")
        if not _auth_rate_ok(route + ":" + str(data.get("email") or ""),
                             limit=5, window=3600):
            raise PlatformError("rate_limited",
                                "Too many requests for this email. "
                                "Wait and retry.", 429)
        if route.endswith("request-verification"):
            return service.request_email_verification(data.get("email"))
        return service.request_password_reset(data.get("email"))
    if method == "POST" and route == "/api/platform/auth/verify-email":
        return service.verify_email(data.get("token"))
    if method == "POST" and route == "/api/platform/auth/reset-password":
        return service.reset_password(data.get("token"),
                                      data.get("password"))
    if method == "POST" and route == "/api/platform/auth/change-password":
        return service.change_password(
            _require_user(headers), data.get("current_password"),
            data.get("new_password"))
    if method == "GET" and route == "/api/platform/plans":
        return service.billing_catalog()

    # -- payment webhooks (signature auth, no session) -----------------
    params = match("/api/platform/payments/{provider}/webhook")
    if method == "POST" and params:
        provider = params["provider"].lower()
        signature = (_header(headers, "X-Razorpay-Signature")
                     if provider == "razorpay"
                     else _header(headers, "Stripe-Signature"))
        return service.handle_payment_webhook(provider, raw_body, signature)

    # -- capture slots (WhatsApp Cloud API + IMAP) ----------------------
    if route == "/api/platform/capture/whatsapp/webhook":
        from . import capture as capture_mod
        if method == "GET":
            challenge = capture_mod.whatsapp_verify_challenge(query)
            return {"_plain_text": challenge}
        if method == "POST":
            return capture_mod.ingest_whatsapp_webhook(
                raw_body, _header(headers, "X-Hub-Signature-256"))
    if method == "GET" and route == "/api/platform/capture/inbox":
        _require_admin(headers, admin_token)
        from . import capture as capture_mod
        return {"items": capture_mod.CaptureInbox().list(
            workspace_id=query.get("workspace_id", ""))}
    if method == "POST" and route == "/api/platform/capture/email/poll":
        _require_admin(headers, admin_token)
        from . import capture as capture_mod
        return capture_mod.poll_email_inbox()
    if method == "GET" and route == "/api/platform/launch-status":
        _require_admin(headers, admin_token)
        return service.capture_status()

    # -- admin view / grant / suspend routes -----------------------------
    if method == "GET" and route == "/api/platform/users":
        _require_admin(headers, admin_token)
        return {"users": service.list_users()}
    params = match("/api/platform/users/{user_id}/reactivate")
    if method == "POST" and params:
        _require_admin(headers, admin_token)
        return service.reactivate_user(params["user_id"])
    params = match("/api/platform/users/{user_id}/suspend")
    if method == "POST" and params:
        _require_admin(headers, admin_token)
        return service.suspend_user(params["user_id"], reason=data.get("reason", ""))
    if method == "GET" and route == "/api/platform/workspaces":
        _require_admin(headers, admin_token)
        return {"workspaces": service.list_workspaces()}
    params = match("/api/platform/agents/{agent_id}/status")
    if method == "POST" and params:
        _require_admin(headers, admin_token)
        return service.set_agent_status(params["agent_id"], data.get("status"))
    params = match("/api/platform/agents/{agent_id}/companies")
    if method == "POST" and params:
        _require_admin(headers, admin_token)
        return service.set_agent_companies(params["agent_id"],
                                           data.get("companies"))

    if method == "GET" and route == "/api/platform/audit":
        _require_admin(headers, admin_token)
        return {"audit": service.list_audit(None)}
    params = match("/api/platform/workspaces/{workspace_id}/consent/{grant_id}/revoke")
    if method == "POST" and params:
        if _is_admin(headers, admin_token):
            return service.revoke_consent(params["workspace_id"],
                                          params["grant_id"], "admin",
                                          actor_admin=True)
        user_id = _require_user(headers)
        member = service.require_member(params["workspace_id"], user_id)
        if member.get("member_role") == "viewer":
            raise forbidden("Viewers cannot change cloud consent.",
                            "viewer_read_only")
        return service.revoke_consent(params["workspace_id"],
                                      params["grant_id"], user_id)
    params = match(
        "/api/platform/workspaces/{workspace_id}/jobs/{job_id}/cancel")
    if method == "POST" and params:
        return service.cancel_job(params["workspace_id"],
                                  params["job_id"],
                                  _require_user(headers))
    params = match("/api/platform/workspaces/{workspace_id}/jobs/{job_id}")
    if method == "DELETE" and params:
        return service.cancel_job(params["workspace_id"],
                                  params["job_id"],
                                  _require_user(headers))
    params = match("/api/platform/workspaces/{workspace_id}"
                   "/companies/{company_id}/masters/sync")
    if method == "POST" and params:
        from urllib.parse import unquote
        return service.request_masters_sync(
            params["workspace_id"], unquote(params["company_id"]),
            _require_user(headers))
    params = match("/api/platform/workspaces/{workspace_id}"
                   "/companies/{company_id}/masters")
    if method == "GET" and params:
        from urllib.parse import unquote
        service.require_member(params["workspace_id"],
                               _require_user(headers))
        return service.get_masters_cache(
            params["workspace_id"], unquote(params["company_id"]))
    params = match(
        "/api/platform/workspaces/{workspace_id}/providers/{provider}/test")
    if method == "POST" and params:
        from . import providers as providers_mod
        return providers_mod.test_connection(
            service, params["workspace_id"], _require_user(headers),
            params["provider"])
    params = match(
        "/api/platform/workspaces/{workspace_id}/providers/{provider}")
    if params and method in ("POST", "DELETE"):
        from . import providers as providers_mod
        if method == "POST":
            return providers_mod.save_connection(
                service, params["workspace_id"], _require_user(headers),
                params["provider"], data.get("credentials"))
        return providers_mod.delete_connection(
            service, params["workspace_id"], _require_user(headers),
            params["provider"])
    params = match("/api/platform/workspaces/{workspace_id}/providers")
    if method == "GET" and params:
        from . import providers as providers_mod
        return providers_mod.list_connections(
            service, params["workspace_id"], _require_user(headers))
    params = match(
        "/api/platform/workspaces/{workspace_id}/checkout/verify")
    if method == "POST" and params:
        return service.verify_checkout_callback(
            params["workspace_id"], _require_user(headers),
            data.get("razorpay_order_id"), data.get("razorpay_payment_id"),
            data.get("razorpay_signature"))
    params = match("/api/platform/workspaces/{workspace_id}/{action}")
    if params:
        workspace_id, action = params["workspace_id"], params["action"]
        if method == "POST" and action == "reactivate":
            _require_admin(headers, admin_token)
            return service.reactivate_workspace(workspace_id)
        if method == "POST" and action == "checkout":
            return service.checkout(workspace_id, _require_user(headers),
                                    data.get("item_id"),
                                    provider=data.get("provider"))
        if method == "POST" and action == "suspend":
            _require_admin(headers, admin_token)
            return service.suspend_workspace(workspace_id,
                                             reason=data.get("reason", ""))
        if method == "POST" and action in ("members", "companies"):
            if not _is_admin(headers, admin_token):
                member = service.require_member(
                    workspace_id, _require_user(headers))
                if member.get("member_role") not in ("owner", "admin"):
                    raise forbidden(
                        "Only a workspace owner/admin can do this.",
                        "workspace_admin_only")
            if action == "members":
                return service.add_member(workspace_id, data.get("user_id"),
                                          data.get("role", "member"))
            actor = ("admin" if _is_admin(headers, admin_token)
                     else _header(headers, "X-User-Id"))
            return service.register_company(
                workspace_id, data.get("company_id"),
                data.get("display_name", ""), actor=actor)
        if method == "POST" and action == "pairing-codes":
            actor = "admin"
            supplied = _header(headers, "X-Admin-Token")
            if admin_token and supplied and hmac.compare_digest(supplied, admin_token):
                pass  # admin-token minting
            elif _header(headers, "X-User-Id"):
                # Signed-in workspace owner/admin/member may mint; viewer may not.
                member = service.require_member(
                    workspace_id, _header(headers, "X-User-Id"))
                if member.get("member_role") == "viewer":
                    raise forbidden("Viewers cannot pair connectors.",
                                    "viewer_read_only")
                actor = _header(headers, "X-User-Id")
            else:
                _require_admin(headers, admin_token)  # raises 401/503
            return service.create_pairing_code(
                workspace_id, data.get("allowed_companies"), actor=actor,
                ttl_minutes=data.get("ttl_minutes", 15))
        if method == "GET" and action == "agents":
            if not _is_admin(headers, admin_token):
                service.require_member(workspace_id, _require_user(headers))
            return {"agents": service.list_agents(workspace_id)}
        if method == "GET" and action == "audit":
            _require_admin(headers, admin_token)
            return {"audit": service.list_audit(workspace_id)}
        if method == "GET" and action == "balance":
            supplied = _header(headers, "X-Admin-Token")
            if not (admin_token and supplied
                    and hmac.compare_digest(supplied, admin_token)):
                service.require_member(workspace_id, _require_user(headers))
            return {"workspace_id": workspace_id,
                    "balance": service.credit_balance(workspace_id),
                    "ledger": service.ledger_history(workspace_id)}
        if method == "GET" and action == "usage":
            supplied = _header(headers, "X-Admin-Token")
            if not (admin_token and supplied
                    and hmac.compare_digest(supplied, admin_token)):
                service.require_member(workspace_id, _require_user(headers))
            return service.usage_summary(workspace_id)
        if method == "GET" and action == "consent":
            if not _is_admin(headers, admin_token):
                service.require_member(workspace_id, _require_user(headers))
            return {"consent": service.list_consent(workspace_id)}
        if method == "POST" and action == "consent":
            if _is_admin(headers, admin_token):
                return service.grant_consent(
                    workspace_id, data.get("provider"), data.get("destination"),
                    data.get("purposes"), granted_by="admin",
                    expires_at=data.get("expires_at"), actor_admin=True)
            user_id = _require_user(headers)
            return service.grant_consent(
                workspace_id, data.get("provider"), data.get("destination"),
                data.get("purposes"), granted_by=user_id,
                expires_at=data.get("expires_at"))
        if method == "GET" and action == "masters":
            service.require_member(workspace_id, _require_user(headers))
            return {"masters": service.list_masters_cache(workspace_id)}
        if method == "GET" and action == "jobs":
            user_id = _require_user(headers)
            service.require_member(workspace_id, user_id)
            return {"jobs": service.list_jobs(workspace_id,
                                              status=query.get("status"))}
        if method == "POST" and action == "jobs":
            user_id = _require_user(headers)
            return service.enqueue_job(
                workspace_id, data.get("company_id"), data.get("job_type"),
                data.get("payload"), data.get("idempotency_key"),
                target_agent_id=data.get("target_agent_id"),
                max_attempts=data.get("max_attempts", 3), user_id=user_id)

    params = match("/api/platform/workspaces/{workspace_id}/credits/grant")
    if method == "POST" and params:
        _require_admin(headers, admin_token)
        return service.grant_credits(
            params["workspace_id"], data.get("amount"),
            data.get("idempotency_key"), memo=data.get("memo", ""),
            kind=data.get("kind", "grant"))
    params = match("/api/platform/workspaces/{workspace_id}/usage/charge")
    if method == "POST" and params:
        # NOT member-callable: a signed-in member must never be able
        # to debit (drain) their own or any workspace balance.
        # Paid product actions charge server-side in web/server.py.
        _require_admin(headers, admin_token)
        return service.charge_usage(
            params["workspace_id"], data.get("metric"),
            quantity=data.get("quantity", 1), credits=data.get("credits", 0),
            idempotency_key=data.get("idempotency_key"),
            user_id=data.get("user_id"),
            metadata=data.get("metadata") or {},
            company_id=data.get("company_id"))
    params = match("/api/platform/workspaces/{workspace_id}/consent/evaluate")
    if method == "POST" and params:
        user_id = _require_user(headers)
        service.require_member(params["workspace_id"], user_id)
        return service.evaluate_consent(
            params["workspace_id"], data.get("provider"),
            data.get("destination"), data.get("purpose"),
            mode=data.get("mode", "cloud"),
            is_demo=data.get("is_demo") is True)

    if route.startswith("/api/platform/"):
        raise PlatformError("route_not_found",
                            f"No platform route for {method} {route}.", 404)
    raise forbidden("Not a platform route.", "route_not_found")


class PlatformHTTPMixin:
    """Mix into a ``BaseHTTPRequestHandler`` subclass.

    The host handler must provide ``platform_service``, ``llm_key_slot``
    and ``platform_admin_token`` attributes (class or instance), and call
    :meth:`handle_platform` for paths starting with ``/api/platform/``.
    Returns True when the request was handled.
    """

    platform_service = None
    llm_key_slot = None
    platform_admin_token = None

    def handle_platform(self, method: str) -> bool:
        if not (self.path or "").startswith("/api/platform/"):
            return False
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY_BYTES:
            status, payload = 413, {"error": {"code": "body_too_large",
                                              "message": "Request body is too large."}}
        else:
            body = self.rfile.read(length) if length else b""
            status, payload = dispatch(
                self.platform_service, self.llm_key_slot,
                self.platform_admin_token, method, self.path,
                dict(self.headers.items()), body)
        if isinstance(payload, dict) and "_plain_text" in payload:
            encoded = str(payload["_plain_text"]).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(encoded)
            return True
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)
        return True
