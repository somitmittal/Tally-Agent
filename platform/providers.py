"""User provider connections (Odoo/Zoho/QuickBooks/Xero + file-import).

Credentials are encrypted at rest with PLATFORM_SETTINGS_KEY (same
authenticated scheme as the LLM key slot), write-only over HTTP, and
never returned or logged. A saved connection is NOT "connected" until
test_connection() against the real provider succeeds; file-import
providers (Busy/Marg/Vyapar) never claim a live API.
"""
from __future__ import annotations

import ipaddress
import json
import os
from urllib.parse import urlparse

from .errors import PlatformError, bad_request, forbidden, not_found
from .llm_keys import _decrypt, _encrypt, mask_key

# Providers a workspace user can connect from the UI. Tally (incl.
# Tally on a cloud VM) connects via the downloadable connector agent,
# not credentials here.
CONNECTABLE = ("odoo", "zoho_books", "quickbooks_online", "xero",
               "busy", "marg", "vyapar")


def _catalog():
    from connectors import list_connectors
    return {c["name"]: c for c in list_connectors()
            if c["name"] in CONNECTABLE}


def _master():
    value = (os.environ.get("PLATFORM_SETTINGS_KEY") or "").strip()
    if not value:
        raise PlatformError(
            "settings_key_missing",
            "Server credential storage is not configured "
            "(PLATFORM_SETTINGS_KEY missing); credentials were not saved.",
            503)
    return value


def _check_url(value, field):
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise bad_request(f"{field} must be an http(s) URL.")
    host = parsed.hostname.lower()
    if host in ("localhost",) or host.endswith(".local") \
            or host.endswith(".internal"):
        raise bad_request(
            f"{field} points at a local/internal host; the hosted "
            "server cannot reach it. Use a public URL.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return
    if ip.is_private or ip.is_loopback or ip.is_link_local \
            or ip.is_reserved or ip.is_multicast:
        raise bad_request(
            f"{field} points at a private/internal address; the hosted "
            "server cannot reach it. Use a public URL.")


def _validate(provider, credentials):
    catalog = _catalog()
    if provider not in catalog:
        raise bad_request(f"Unknown provider: {provider or '(blank)'}")
    if not isinstance(credentials, dict):
        raise bad_request("credentials must be an object.")
    slots = {s["name"]: s for s in catalog[provider]["credentials"]}
    clean = {}
    for key, value in credentials.items():
        if key not in slots:
            raise bad_request(f"Unknown credential field for "
                              f"{catalog[provider]['display_name']}: {key}")
        if value in (None, ""):
            continue
        if not isinstance(value, str) or len(value) > 4000:
            raise bad_request(f"{key} must be text (max 4000 chars).")
        clean[key] = value.strip()
    for name, slot in slots.items():
        if slot["required"] and name not in clean:
            raise bad_request(f"{name} is required for "
                              f"{catalog[provider]['display_name']}.")
    if provider == "zoho_books" and not (
            clean.get("access_token")
            or (clean.get("refresh_token") and clean.get("client_id")
                and clean.get("client_secret"))):
        raise bad_request(
            "Zoho Books needs an access token, or refresh token + "
            "client id + client secret.")
    for field in ("base_url", "api_domain", "accounts_domain"):
        if clean.get(field):
            _check_url(clean[field], field)
    return catalog[provider], clean


def _public_row(row, meta):
    return {
        "provider": row["provider"],
        "display_name": meta["display_name"],
        "status": meta["status"],  # live_capable | file_import
        "saved": True,
        "fields": json.loads(row["masked_json"] or "{}"),
        "last_test_status": row["last_test_status"],
        "last_test_message": row["last_test_message"],
        "last_test_at": row["last_test_at"],
        "updated_at": row["updated_at"],
    }


def list_connections(service, workspace_id, user_id):
    service.require_member(workspace_id, user_id)
    catalog = _catalog()
    with service.db.read() as conn:
        rows = {r["provider"]: r for r in conn.execute(
            "SELECT * FROM provider_connections WHERE workspace_id=?",
            (workspace_id,)).fetchall()}
    out = []
    for name in CONNECTABLE:
        meta = catalog[name]
        if name in rows:
            out.append({**_public_row(rows[name], meta),
                        "credentials": meta["credentials"],
                        "notes": meta["notes"]})
        else:
            out.append({
                "provider": name, "display_name": meta["display_name"],
                "status": meta["status"], "saved": False, "fields": {},
                "last_test_status": None, "last_test_message": "",
                "last_test_at": None, "updated_at": None,
                "credentials": meta["credentials"],
                "notes": meta["notes"]})
    return {"providers": out}


def _require_write(service, workspace_id, user_id):
    member = service.require_member(workspace_id, user_id)
    if member.get("member_role") == "viewer":
        raise forbidden("Viewers cannot change provider connections.",
                        "viewer_read_only")


def save_connection(service, workspace_id, user_id, provider, credentials):
    _require_write(service, workspace_id, user_id)
    provider = str(provider or "").strip().lower()
    meta, clean = _validate(provider, credentials)
    masked = {}
    for slot in meta["credentials"]:
        if slot["name"] in clean:
            masked[slot["name"]] = (mask_key(clean[slot["name"]])
                                    if slot["secret"]
                                    else clean[slot["name"]][:200])
    encrypted = _encrypt(_master(), json.dumps(clean))
    now = service._now().isoformat()
    with service.db.transaction() as conn:
        conn.execute(
            "INSERT INTO provider_connections (workspace_id,provider,"
            "encrypted_json,masked_json,last_test_status,"
            "last_test_message,last_test_at,updated_at) "
            "VALUES (?,?,?,?,NULL,'',NULL,?) "
            "ON CONFLICT(workspace_id,provider) DO UPDATE SET "
            "encrypted_json=excluded.encrypted_json,"
            "masked_json=excluded.masked_json,last_test_status=NULL,"
            "last_test_message='',last_test_at=NULL,"
            "updated_at=excluded.updated_at",
            (workspace_id, provider, json.dumps(encrypted),
             json.dumps(masked), now))
        service._audit(conn, "user", user_id, "provider.save",
                       workspace_id, "provider", provider,
                       {"fields": sorted(clean)})
    return {"provider": provider, "saved": True,
            "message": "Credentials saved encrypted. Not connected yet — "
                       "run Test connection."}


def delete_connection(service, workspace_id, user_id, provider):
    _require_write(service, workspace_id, user_id)
    provider = str(provider or "").strip().lower()
    with service.db.transaction() as conn:
        cur = conn.execute(
            "DELETE FROM provider_connections "
            "WHERE workspace_id=? AND provider=?",
            (workspace_id, provider))
        service._audit(conn, "user", user_id, "provider.delete",
                       workspace_id, "provider", provider, {})
    return {"provider": provider, "deleted": cur.rowcount > 0}


def test_connection(service, workspace_id, user_id, provider):
    _require_write(service, workspace_id, user_id)
    provider = str(provider or "").strip().lower()
    meta = _catalog().get(provider)
    if not meta:
        raise bad_request(f"Unknown provider: {provider or '(blank)'}")
    if meta["status"] == "file_import":
        return {"provider": provider, "ok": False,
                "status": "file_import",
                "message": f"{meta['display_name']} has no public API we "
                           "can call — this is file import/export only. "
                           "Export from the software and upload the file "
                           "in Create entries / Import Centre; nothing "
                           "is live-connected."}
    with service.db.read() as conn:
        row = conn.execute(
            "SELECT * FROM provider_connections "
            "WHERE workspace_id=? AND provider=?",
            (workspace_id, provider)).fetchone()
    if not row:
        raise not_found("Saved provider connection (save credentials first)")
    config = json.loads(_decrypt(_master(),
                                  json.loads(row["encrypted_json"])))
    from connectors import create_connector
    ok, message = False, ""
    try:
        result = create_connector(provider, config).test_connection()
        ok = bool(getattr(result, "ok", False)
                  if not isinstance(result, dict)
                  else result.get("ok"))
        message = str(getattr(result, "message", "")
                      if not isinstance(result, dict)
                      else result.get("message", ""))[:500]
        if ok and not message:
            message = f"Connected to {meta['display_name']}."
        if not ok and not message:
            message = f"{meta['display_name']} rejected the connection."
    except Exception as exc:  # connector errors redact secrets
        message = str(exc)[:500] or "Connection test failed."
        for value in config.values():
            if value and len(str(value)) > 6:
                message = message.replace(str(value), "••••")
    now = service._now().isoformat()
    with service.db.transaction() as conn:
        conn.execute(
            "UPDATE provider_connections SET last_test_status=?,"
            "last_test_message=?,last_test_at=? "
            "WHERE workspace_id=? AND provider=?",
            ("ok" if ok else "failed", message, now,
             workspace_id, provider))
        service._audit(conn, "user", user_id, "provider.test",
                       workspace_id, "provider", provider,
                       {"ok": ok})
    return {"provider": provider, "ok": ok,
            "status": "connected" if ok else "failed",
            "message": message}
