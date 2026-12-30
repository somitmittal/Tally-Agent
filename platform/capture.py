"""Document capture slots: WhatsApp Cloud API + email (IMAP) inbox.

Legal routes only. WhatsApp capture uses Meta's official WhatsApp
Business Platform (Cloud API) webhooks — never Baileys/QR linked-device
automation. Email capture polls an operator-owned mailbox over IMAP.

Both slots are fail-closed and honest until configured:

* WhatsApp webhook verification (GET hub challenge) needs
  ``WHATSAPP_VERIFY_TOKEN``; event POSTs need ``WHATSAPP_APP_SECRET``
  for ``X-Hub-Signature-256`` verification — without it every POST is
  refused (503), nothing is stored. Media download additionally needs
  ``WHATSAPP_ACCESS_TOKEN`` (+ ``WHATSAPP_PHONE_NUMBER_ID`` for ops);
  without it captured media is recorded as metadata with
  ``media_status="not_downloaded_not_configured"``, never faked.
* IMAP polling needs ``IMAP_HOST``/``IMAP_USER``/``IMAP_PASSWORD``;
  without them ``poll_email_inbox`` reports ``not_configured``.

Captured items land in an append-only JSONL inbox
(``CAPTURE_INBOX_DIR``, default ``.platform/capture-inbox``) deduped
by provider message id, ready for the existing parse/review flow to
pick up. Routing to a workspace: ``WHATSAPP_WORKSPACE_MAP_JSON``
(phone_number_id -> workspace_id) or single-tenant
``WHATSAPP_WORKSPACE_ID`` / ``CAPTURE_WORKSPACE_ID``; unrouted items
are stored with ``workspace_id=""`` and ``status="unrouted"`` so an
operator can assign them — they are never silently dropped or
attached to the wrong workspace.

Registration still required before real use: Meta Business
verification, a WhatsApp Business number, template/consent rules for
any outbound messaging (this module only receives), and a mailbox.
See docs/launch-checklist.md. Stdlib only; transports injectable.
"""
from __future__ import annotations

import email
import email.policy
import hashlib
import hmac
import imaplib
import json
import os
import re
import threading
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .errors import PlatformError, bad_request

GRAPH_API = "https://graph.facebook.com/v21.0"
MAX_MEDIA_BYTES = 25 * 1024 * 1024
_ALLOWED_ATTACHMENT_EXT = {".pdf", ".xlsx", ".xls", ".csv", ".jpg",
                           ".jpeg", ".png", ".webp"}
_LOCK = threading.Lock()


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def status() -> dict:
    """Operator-facing status; never includes secret values."""
    return {
        "whatsapp": {
            "verify_token_set": bool(_env("WHATSAPP_VERIFY_TOKEN")),
            "app_secret_set": bool(_env("WHATSAPP_APP_SECRET")),
            "access_token_set": bool(_env("WHATSAPP_ACCESS_TOKEN")),
            "phone_number_id_set": bool(_env("WHATSAPP_PHONE_NUMBER_ID")),
            "routed": bool(_env("WHATSAPP_WORKSPACE_ID")
                           or _env("WHATSAPP_WORKSPACE_MAP_JSON")
                           or _env("CAPTURE_WORKSPACE_ID")),
            "note": "Official WhatsApp Cloud API only (no Baileys/QR). "
                    "Needs Meta business verification + a WhatsApp "
                    "Business number before real messages arrive.",
        },
        "email_imap": {
            "configured": bool(_env("IMAP_HOST") and _env("IMAP_USER")
                               and _env("IMAP_PASSWORD")),
            "missing": [n for n in ("IMAP_HOST", "IMAP_USER",
                                    "IMAP_PASSWORD") if not _env(n)],
            "note": "Polls an operator mailbox for invoice "
                    "attachments; messages are left in place unless "
                    "IMAP_MARK_SEEN=1.",
        },
    }


def inbox_dir() -> Path:
    return Path(_env("CAPTURE_INBOX_DIR") or ("/data/capture-inbox" if _env("TALLYBRIDGE_HOSTED") else ".platform/capture-inbox"))


class CaptureInbox:
    """Append-only JSONL inbox, deduped by (source, message_id)."""

    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory) if directory else inbox_dir()
        self.path = self.dir / "inbox.jsonl"

    def _existing_ids(self) -> set[tuple[str, str]]:
        ids = set()
        if self.path.is_file():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                    ids.add((row.get("source", ""), row.get("message_id", "")))
                except ValueError:
                    continue
        return ids

    def add(self, item: dict) -> dict:
        with _LOCK:
            self.dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.dir, 0o700)
            except OSError:
                pass
            if (item["source"], item["message_id"]) in self._existing_ids():
                return {**item, "stored": False, "duplicate": True}
            row = {**item,
                   "captured_at": datetime.now(timezone.utc).isoformat()}
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                         0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            return {**row, "stored": True, "duplicate": False}

    def list(self, workspace_id: str = "", limit: int = 100) -> list[dict]:
        if not self.path.is_file():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if workspace_id and row.get("workspace_id") != workspace_id:
                continue
            rows.append(row)
        return rows[-max(1, min(int(limit or 100), 500)):]


def _workspace_for_phone_number(phone_number_id: str) -> str:
    raw = _env("WHATSAPP_WORKSPACE_MAP_JSON")
    if raw:
        try:
            mapping = json.loads(raw)
            if isinstance(mapping, dict) and mapping.get(phone_number_id):
                return str(mapping[phone_number_id])
        except ValueError:
            pass
    return _env("WHATSAPP_WORKSPACE_ID") or _env("CAPTURE_WORKSPACE_ID")


# -- WhatsApp Cloud API ---------------------------------------------------

def whatsapp_verify_challenge(query: dict) -> str:
    """GET webhook handshake; returns the challenge to echo verbatim."""
    token = _env("WHATSAPP_VERIFY_TOKEN")
    if not token:
        raise PlatformError("capture_not_configured",
                            "WhatsApp verify token is not configured.", 503)
    if (query.get("hub.mode") != "subscribe"
            or not hmac.compare_digest(
                str(query.get("hub.verify_token") or ""), token)):
        raise PlatformError("webhook_verify_failed",
                            "WhatsApp webhook verification failed.", 403)
    challenge = str(query.get("hub.challenge") or "")
    if not challenge:
        raise bad_request("hub.challenge is required.")
    return challenge


def _verify_whatsapp_signature(raw_body: bytes, signature: str) -> None:
    secret = _env("WHATSAPP_APP_SECRET")
    if not secret:
        raise PlatformError(
            "capture_not_configured",
            "WhatsApp app secret is not configured; refusing unsigned "
            "webhook events.", 503)
    supplied = str(signature or "").strip()
    if supplied.startswith("sha256="):
        supplied = supplied[7:]
    expected = hmac.new(secret.encode(), raw_body,
                        hashlib.sha256).hexdigest()
    if not supplied or not hmac.compare_digest(expected, supplied):
        raise PlatformError("webhook_signature_invalid",
                            "WhatsApp webhook signature verification "
                            "failed.", 400)


def parse_whatsapp_webhook(raw_body: bytes, signature: str) -> list[dict]:
    """Verify + normalise Cloud API message events (statuses ignored)."""
    if isinstance(raw_body, str):
        raw_body = raw_body.encode()
    _verify_whatsapp_signature(raw_body, signature)
    try:
        event = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise bad_request("Webhook body must be JSON.") from None
    items = []
    for entry in (event.get("entry") or []):
        for change in (entry.get("changes") or []):
            value = change.get("value") or {}
            phone_number_id = str(
                (value.get("metadata") or {}).get("phone_number_id") or "")
            workspace_id = _workspace_for_phone_number(phone_number_id)
            for message in (value.get("messages") or []):
                kind = str(message.get("type") or "unknown")
                media = message.get(kind) or {} if kind in (
                    "image", "document", "audio", "video") else {}
                text = ""
                if kind == "text":
                    text = str((message.get("text") or {}).get("body") or "")
                elif media:
                    text = str(media.get("caption") or "")
                items.append({
                    "source": "whatsapp",
                    "message_id": str(message.get("id") or ""),
                    "workspace_id": workspace_id,
                    "status": "captured" if workspace_id else "unrouted",
                    "from": str(message.get("from") or ""),
                    "timestamp": str(message.get("timestamp") or ""),
                    "kind": kind,
                    "text": text[:4000],
                    "media_id": str(media.get("id") or ""),
                    "mime_type": str(media.get("mime_type") or ""),
                    "filename": str(media.get("filename") or ""),
                    "media_sha256": str(media.get("sha256") or ""),
                    "media_status": ("pending_download" if media.get("id")
                                     else "none"),
                    "phone_number_id": phone_number_id,
                })
    return [i for i in items if i["message_id"]]


def _graph_transport(url: str, headers: dict) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read(MAX_MEDIA_BYTES + 1)
    except Exception:
        return 0, b""


def download_whatsapp_media(media_id: str, inbox: CaptureInbox,
                            transport=None) -> dict:
    """Two-step Graph media download. Honest stub without a token."""
    token = _env("WHATSAPP_ACCESS_TOKEN")
    if not token:
        return {"media_status": "not_downloaded_not_configured",
                "note": "WHATSAPP_ACCESS_TOKEN is not configured; "
                        "media metadata was captured but the file "
                        "was not downloaded."}
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(media_id or "")):
        raise bad_request("Invalid media id.")
    transport = transport or _graph_transport
    headers = {"Authorization": f"Bearer {token}"}
    code, body = transport(f"{GRAPH_API}/{media_id}", headers)
    if code != 200:
        return {"media_status": "download_failed",
                "note": f"Media lookup failed (HTTP {code or 'network'})."}
    try:
        url = json.loads(body.decode("utf-8")).get("url") or ""
    except Exception:
        url = ""
    if not url.startswith("https://"):
        return {"media_status": "download_failed",
                "note": "Media lookup returned no download URL."}
    code, data = transport(url, headers)
    if code != 200 or not data:
        return {"media_status": "download_failed",
                "note": f"Media download failed (HTTP {code or 'network'})."}
    if len(data) > MAX_MEDIA_BYTES:
        return {"media_status": "download_failed",
                "note": "Media exceeds the 25 MB capture cap."}
    media_dir = inbox.dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(media_dir, 0o700)
    except OSError:
        pass
    name = f"whatsapp-{media_id}.bin"
    path = media_dir / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    return {"media_status": "downloaded", "media_file": name,
            "media_bytes": len(data),
            "media_sha256_downloaded": hashlib.sha256(data).hexdigest()}


def ingest_whatsapp_webhook(raw_body: bytes, signature: str,
                            inbox: CaptureInbox | None = None,
                            transport=None,
                            download_media: bool = True) -> dict:
    inbox = inbox or CaptureInbox()
    stored, duplicates = [], 0
    for item in parse_whatsapp_webhook(raw_body, signature):
        if download_media and item.get("media_id"):
            item.update(download_whatsapp_media(
                item["media_id"], inbox, transport=transport))
        result = inbox.add(item)
        if result["duplicate"]:
            duplicates += 1
        else:
            stored.append(result)
    return {"ok": True, "stored": len(stored), "duplicates": duplicates,
            "items": [{k: i.get(k) for k in
                       ("message_id", "workspace_id", "status", "kind",
                        "media_status")} for i in stored]}


# -- Email (IMAP) inbox import ---------------------------------------------

def parse_email_message(raw: bytes, workspace_id: str = "") -> dict:
    message = email.message_from_bytes(raw, policy=email.policy.default)
    attachments = []
    for part in message.iter_attachments():
        filename = str(part.get_filename() or "")
        ext = Path(filename).suffix.lower()
        payload = part.get_payload(decode=True) or b""
        attachments.append({
            "filename": filename[:200],
            "mime_type": part.get_content_type(),
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "accepted": ext in _ALLOWED_ATTACHMENT_EXT and len(payload) <= 25*1024*1024,
            "_payload": payload,
        })
    body = ""
    text_part = message.get_body(preferencelist=("plain",))
    if text_part is not None:
        try:
            body = text_part.get_content()
        except Exception:
            body = ""
    return {
        "source": "email",
        "message_id": str(message.get("Message-ID") or "").strip()
                      or hashlib.sha256(raw).hexdigest(),
        "workspace_id": workspace_id,
        "status": "captured" if workspace_id else "unrouted",
        "from": str(message.get("From") or "")[:300],
        "subject": str(message.get("Subject") or "")[:500],
        "date": str(message.get("Date") or ""),
        "text": body[:4000],
        "attachments": attachments,
    }


def poll_email_inbox(inbox: CaptureInbox | None = None,
                     client_factory=None, limit: int = 20) -> dict:
    """Poll the operator mailbox once. Honest not_configured slot."""
    host, user, password = _env("IMAP_HOST"), _env("IMAP_USER"), \
        _env("IMAP_PASSWORD")
    if not (host and user and password):
        return {"ok": False, "status": "not_configured",
                "stored": 0, "duplicates": 0,
                "note": "IMAP_HOST/IMAP_USER/IMAP_PASSWORD are not "
                        "configured; no mailbox was polled."}
    inbox = inbox or CaptureInbox()
    workspace_id = _env("CAPTURE_WORKSPACE_ID")
    folder = _env("IMAP_FOLDER") or "INBOX"
    mark_seen = _env("IMAP_MARK_SEEN").lower() in ("1", "true", "yes")
    if client_factory is None:
        def client_factory():
            port = int(_env("IMAP_PORT") or "993")
            return imaplib.IMAP4_SSL(host, port, timeout=30)
    stored = duplicates = 0
    client = client_factory()
    try:
        client.login(user, password)
        client.select(folder, readonly=not mark_seen)
        _typ, data = client.search(None, "UNSEEN")
        ids = (data[0].split() if data and data[0] else [])[:limit]
        for msg_id in ids:
            _typ, fetched = client.fetch(msg_id, "(RFC822)")
            raw = b""
            for chunk in fetched or []:
                if isinstance(chunk, tuple) and len(chunk) > 1:
                    raw = chunk[1]
                    break
            if not raw:
                continue
            item = parse_email_message(raw, workspace_id)
            saved = []
            for att in item.pop("attachments"):
                payload = att.pop("_payload")
                if att["accepted"] and payload:
                    media_dir = inbox.dir / "media"
                    media_dir.mkdir(parents=True, exist_ok=True)
                    safe = re.sub(r"[^A-Za-z0-9._-]", "_",
                                  att["filename"])[:120] or "attachment"
                    name = f"email-{att['sha256'][:16]}-{safe}"
                    fd = os.open(media_dir / name,
                                 os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                                 0o600)
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(payload)
                    att["media_file"] = name
                saved.append(att)
            item["attachments"] = saved
            item["kind"] = "email"
            result = inbox.add(item)
            if result["duplicate"]:
                duplicates += 1
            else:
                stored += 1
            if mark_seen:
                client.store(msg_id, "+FLAGS", "\\Seen")
    finally:
        try:
            client.logout()
        except Exception:
            pass
    return {"ok": True, "status": "polled", "stored": stored,
            "duplicates": duplicates,
            "note": "Attachments saved to the capture inbox for "
                    "parse/review; nothing was posted to Tally."}
