"""Auto-update stub — deliberately does NOT update anything.

Honest status: there is no update server, no signed manifest and no
signed payload yet, so this module only *reports* whether a newer
version is advertised by an operator-configured manifest URL. It never
downloads, writes or executes code. Shipping real auto-update requires,
in order: code-signed builds, an HTTPS manifest signed with an offline
key, payload hash + signature verification, atomic replace with
rollback, and a staged rollout — see README release checklist.
"""
from __future__ import annotations

import json
import os
import urllib.request

CURRENT_VERSION = "0.1.0-scaffold"


def check_for_update(manifest_url: str | None = None, timeout: float = 5.0) -> dict:
    url = (manifest_url or os.environ.get("BRIDGE_UPDATE_MANIFEST_URL") or "").strip()
    if not url:
        return {"status": "not_configured", "current": CURRENT_VERSION,
                "message": "Auto-update is not configured; updates are manual."}
    if not url.startswith("https://"):
        return {"status": "refused", "current": CURRENT_VERSION,
                "message": "Update manifest must be HTTPS; refusing."}
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            manifest = json.loads(resp.read(64 * 1024).decode("utf-8"))
    except Exception as exc:  # class name only, no URL/secret echo
        return {"status": "unreachable", "current": CURRENT_VERSION,
                "message": f"Could not check for updates ({type(exc).__name__})."}
    latest = str(manifest.get("version") or "")
    return {"status": "update_available" if latest and latest != CURRENT_VERSION
            else "up_to_date",
            "current": CURRENT_VERSION, "latest": latest or None,
            "message": "A newer connector is available from your administrator. "
                       "This build does not self-update."}
