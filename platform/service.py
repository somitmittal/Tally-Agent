"""Platform control plane: registry, credits, usage, audit,
connector pairing and the signed job queue.

This is the service layer the coordinator wires into ``web/server.py``
(see ``platform/README.md``). It is transport-agnostic: every method
takes plain values, returns plain dicts and raises
:class:`~platform.errors.PlatformError` with a stable code. Enforcement
lives here, server-side, so no client can talk its way past a suspended
workspace or an empty credit balance. There is no trial and no
admin approval: signup is active immediately. Parsing/review are
included; the only credit charge is per voucher posted to Tally.
Starter credits are anti-farming limited (one grant per canonical
mailbox, disposable domains refused, hashed IP/device caps) without
locking a legitimate first workspace out of parsing or review.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from . import billing as billing_mod
from . import capture as capture_mod
from . import payments as payments_mod
from . import consent as consent_mod
from .mailer import Mailer
from .db import PlatformDB
from .errors import (PlatformError, bad_request, conflict, forbidden,
                     not_found, unauthorized)
from .security import (derive_agent_signing_key, hash_secret, new_agent_token,
                       new_id, new_pairing_code, normalize_pairing_code,
                       payload_fingerprint, sanitize_for_audit, sign_envelope)

STARTER_CREDITS = billing_mod.STARTER_CREDITS
QUEUE_TTL_HOURS = 72
VERIFY_TOKEN_TTL_HOURS = 48

# Disposable / throwaway mailbox domains refused at signup. Deliberately
# a short well-known list, not a blocklist arms race: the canonical-
# mailbox + IP/device starter caps below bound farming even off-list.
DISPOSABLE_EMAIL_DOMAINS = frozenset({
    "10minutemail.com", "10minutemail.net", "dispostable.com",
    "dropmail.me", "emailondeck.com", "fakeinbox.com",
    "getnada.com", "guerrillamail.com", "guerrillamail.info",
    "guerrillamail.net", "guerrillamail.org", "inboxkitten.com",
    "mailcatch.com", "maildrop.cc", "mailinator.com",
    "mailinator.net", "mailnesia.com", "mintemail.com",
    "mohmal.com", "mytemp.email", "sharklasers.com",
    "spam4.me", "temp-mail.org", "tempail.com", "tempmail.com",
    "tempmail.net", "throwawaymail.com", "trashmail.com",
    "trashmail.net", "yopmail.com", "yopmail.net",
})


def canonical_email(email: str) -> str:
    """Collapse alias variants of one mailbox for starter-grant
    uniqueness: ``a+b@x`` -> ``a@x`` everywhere; dots removed and
    googlemail folded for Gmail, where they are the same mailbox."""
    local, _, domain = str(email or "").strip().lower().partition("@")
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def credit_word(amount: int) -> str:
    return "credit" if int(amount) == 1 else "credits"


_TECH_LEAK_RE = re.compile(
    r"https?://\S+|\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"
    r"|\blocalhost(?::\d+)?\b|\bport\s+\d+\b"
    r"|\bXML\s+Server\b|\b[A-Za-z]:\\[^\s]+|/(?:home|Users|tmp)/\S+",
    re.IGNORECASE)


def user_safe_error(reason) -> str:
    """Translate a connector/Tally failure into copy a CA-firm user can
    act on. Technical detail (URLs, IPs, ports, XML-server jargon, file
    paths) never reaches job errors or credit-ledger refund memos."""
    text = " ".join(str(reason or "").split()).strip()
    low = text.lower()
    if any(k in low for k in ("cannot connect", "can't connect",
                              "not reachable", "connection refused",
                              "connectionerror", "timed out", "timeout",
                              "tallyprime is not reachable",
                              "ensure tally is running")):
        return ("TallyPrime was not reachable on the connector PC. "
                "Open TallyPrime with your company open, check the "
                "connector is running, then re-post. Nothing was posted.")
    if "lease expired" in low:
        return ("The connector stopped responding while posting, so "
                "this was not confirmed in Tally. Check Tally before "
                "re-posting.")
    cleaned = _TECH_LEAK_RE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" .;:-")
    if not cleaned:
        return "Posting did not complete. Nothing was posted."
    return cleaned[:300] + ("." if not cleaned.endswith(".") else "")


LEDGER_LABELS = {
    "grant": "Credit grant",
    "purchase": "Credit purchase",
    "usage": "Posting hold — voucher queued",
    "refund": "Refund — voucher did not post",
    "adjustment": "Adjustment",
}


def ledger_display(row: dict) -> dict:
    """User-facing label + memo for a credit-ledger row. A usage row is
    a hold taken when the voucher queued — it must never read 'Posted
    voucher' for a job that later failed or was cancelled."""
    kind = str(row.get("kind") or "")
    memo = str(row.get("memo") or "")
    if kind == "usage":
        display_memo = ("1 credit held when the voucher was queued for "
                        "posting; refunded automatically if it does "
                        "not post.")
    elif kind == "refund":
        reason = memo[len("Auto-refund:"):].strip() \
            if memo.lower().startswith("auto-refund:") else memo
        display_memo = user_safe_error(reason) if reason else \
            "Credit returned — the voucher did not post."
    elif kind == "grant" and memo.lower().startswith("usage:"):
        display_memo = "Credits added to your workspace."
    else:
        display_memo = user_safe_error(memo) if _TECH_LEAK_RE.search(memo) \
            else memo
    return {"label": LEDGER_LABELS.get(kind, kind.title() or "Movement"),
            "display_memo": display_memo}
RESET_TOKEN_TTL_HOURS = 1
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_RESULT_BYTES = 256 * 1024
_JOB_TYPE_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat()


def _parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _require_str(value, field: str, max_len: int = 500) -> str:
    if not isinstance(value, str) or not value.strip():
        raise bad_request(f"{field} is required.")
    value = value.strip()
    if len(value) > max_len:
        raise bad_request(f"{field} is too long.")
    return value


def _require_int(value, field: str, minimum: int, maximum: int = 10**9) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise bad_request(f"{field} must be an integer.")
    if not minimum <= value <= maximum:
        raise bad_request(f"{field} must be between {minimum} and {maximum}.")
    return value


def _json_size(value) -> int:
    try:
        return len(json.dumps(value).encode("utf-8"))
    except (TypeError, ValueError):
        raise bad_request("Value must be JSON-serialisable.") from None


class PlatformService:
    """Control-plane service over one SQLite database.

    ``signing_secret`` (or env ``PLATFORM_JOB_SIGNING_SECRET``) keys the
    per-agent job signatures. If neither is set an ephemeral secret is
    generated so local development works, but outstanding job signatures
    then break on restart — production must set the env var.
    """

    def __init__(self, db_path: str, signing_secret: str | None = None,
                 now_fn=None, starter_credits: int = STARTER_CREDITS,
                 mailer: Mailer | None = None,
                 heartbeat_interval_seconds: int = 30,
                 poll_interval_seconds: int = 5):
        self.db = PlatformDB(db_path)
        self._signing_secret = (signing_secret
                                or os.environ.get("PLATFORM_JOB_SIGNING_SECRET")
                                or secrets.token_urlsafe(32))
        self.signing_secret_is_ephemeral = not (
            signing_secret or os.environ.get("PLATFORM_JOB_SIGNING_SECRET"))
        self._now_fn = now_fn or _utcnow
        self.starter_credits = starter_credits
        if mailer is not None:
            self.mailer = mailer
        else:
            sink = os.environ.get("PLATFORM_MAIL_SINK_DIR") or (
                os.path.join(os.path.dirname(os.path.abspath(db_path)),
                             "mail-sink") if db_path != ":memory:" else "")
            self.mailer = Mailer(sink_dir=sink)
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.poll_interval_seconds = poll_interval_seconds

    def close(self) -> None:
        self.db.close()

    def _now(self) -> datetime:
        return self._now_fn()

    # -- audit ---------------------------------------------------------
    def _audit(self, conn, actor_type, actor_id, action, workspace_id=None,
               target_type="", target_id="", details=None) -> None:
        conn.execute(
            "INSERT INTO audit_log (actor_type, actor_id, workspace_id, action,"
            " target_type, target_id, details_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (actor_type, str(actor_id), workspace_id, action, target_type,
             str(target_id),
             json.dumps(sanitize_for_audit(details or {})),
             _iso(self._now())))

    def list_audit(self, workspace_id: str | None = None, limit: int = 100) -> list[dict]:
        limit = _require_int(limit, "limit", 1, 1000)
        with self.db.read() as conn:
            if workspace_id:
                rows = conn.execute(
                    "SELECT * FROM audit_log WHERE workspace_id=? ORDER BY id DESC LIMIT ?",
                    (workspace_id, limit)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                    (limit,)).fetchall()
        return [{**dict(r), "details": json.loads(r["details_json"])} for r in rows]

    # -- users & workspaces --------------------------------------------
    def create_user(self, email: str, display_name: str = "",
                    actor: str = "admin") -> dict:
        email = _require_str(email, "email", 254).lower()
        if not _EMAIL_RE.match(email):
            raise bad_request("email is not a valid address.")
        if not isinstance(display_name, str):
            raise bad_request("display_name must be a string.")
        user_id, now = new_id("usr"), _iso(self._now())
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                raise conflict("A user with this email already exists.",
                               "email_exists")
            conn.execute(
                "INSERT INTO users (id,email,display_name,status,created_at,updated_at)"
                " VALUES (?,?,?,'active',?,?)",
                (user_id, email, display_name.strip()[:200], now, now))
            self._audit(conn, "admin", actor, "user.created",
                        target_type="user", target_id=user_id,
                        details={"email": email})
        return self.get_user(user_id)

    def signup(self, email: str, password: str, display_name: str = "",
               workspace_name: str = "", base_url: str = "",
               client_ip: str = "",
               device_fingerprint: str = "") -> dict:
        """Self-serve signup: active user + active workspace, atomically.
        No admin approval, no trial — the account can sign in, parse and
        review immediately.

        Starter credits are anti-farming limited, chosen to stay usable
        with no mail provider configured (locking credits until email
        verification would strand every dev-preview/hosted-no-SMTP
        workspace at zero): disposable domains are refused, only one
        grant per canonical mailbox (``+alias``/Gmail-dot variants
        collapse), and hashed IP/device caps bound repeat grants. A
        withheld grant still creates the workspace — parsing/review are
        included; only posting needs credits.

        A verification token (hashed at rest, expiring, single-use) is
        issued and mailed via the configured mailer; with no mail
        provider that means an honest development-sink copy and
        ``email_sent=False`` in the response, never a fake "sent".
        """
        email = _require_str(email, "email", 254).lower()
        if not _EMAIL_RE.match(email):
            raise bad_request("email is not a valid address.")
        if email.rpartition("@")[2] in DISPOSABLE_EMAIL_DOMAINS:
            raise bad_request(
                "Please sign up with a permanent work email — "
                "disposable addresses cannot receive starter credits "
                "or account-recovery mail.", "disposable_email")
        if not isinstance(password, str) or len(password) < 10:
            raise bad_request("Password must be at least 10 characters.")
        if len(password) > 200:
            raise bad_request("Password is too long.")
        if not isinstance(display_name, str) or not isinstance(workspace_name, str):
            raise bad_request("display_name and workspace_name must be strings.")
        display_name = display_name.strip()[:200]
        workspace_name = (workspace_name.strip()[:200]
                          or display_name or email.split("@")[0])
        user_id, workspace_id, now = new_id("usr"), new_id("ws"), _iso(self._now())
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                raise conflict("An account with this email already exists. "
                               "Sign in, or reset your password.",
                               "email_exists")
            # Decide before inserting this user, so the canonical-
            # mailbox scan sees only pre-existing accounts.
            granted, withheld_reason = self._starter_grant_decision(
                conn, email, client_ip, device_fingerprint)
            conn.execute(
                "INSERT INTO users (id,email,display_name,status,created_at,updated_at)"
                " VALUES (?,?,?,'active',?,?)",
                (user_id, email, display_name, now, now))
            conn.execute(
                "INSERT INTO user_credentials (user_id,password_hash,updated_at)"
                " VALUES (?,?,?)",
                (user_id, self._hash_password(password), now))
            conn.execute(
                "INSERT INTO workspaces (id,name,owner_user_id,status,created_at,updated_at)"
                " VALUES (?,?,?,'active',?,?)",
                (workspace_id, workspace_name, user_id, now, now))
            conn.execute(
                "INSERT INTO workspace_members (workspace_id,user_id,role,created_at)"
                " VALUES (?,?, 'owner', ?)", (workspace_id, user_id, now))
            if granted > 0:
                self._post_ledger(
                    conn, workspace_id, "grant", granted,
                    "starter-credits", "Starter credits on signup",
                    "system", "system:starter")
                conn.execute(
                    "INSERT OR IGNORE INTO starter_grants"
                    " (canonical_email,workspace_id,ip_hash,device_hash,"
                    "credits,created_at) VALUES (?,?,?,?,?,?)",
                    (canonical_email(email), workspace_id,
                     self._starter_hash("ip", client_ip),
                     self._starter_hash("device", device_fingerprint),
                     granted, now))
            verify_token = self._issue_auth_token_in(
                conn, user_id, "verify_email",
                timedelta(hours=VERIFY_TOKEN_TTL_HOURS))
            self._audit(conn, "user", user_id, "signup.completed",
                        workspace_id=workspace_id, target_type="workspace",
                        target_id=workspace_id,
                        details={"email": email,
                                 "starter_credits": granted,
                                 "starter_withheld": withheld_reason})
        delivery = self._send_auth_mail(
            email, "verify_email", verify_token, base_url)
        if granted > 0:
            message = (f"Workspace ready — you're signed in and "
                       f"{granted} starter {credit_word(granted)} "
                       "were added. Parsing and review are included; "
                       "credits are spent only when a voucher posts "
                       "to Tally.")
        else:
            message = ("Workspace ready — you're signed in. Starter "
                       "credits were not added: " + withheld_reason +
                       " Parsing and review are included; posting "
                       "needs credits, and payments are not live yet, "
                       "so ask your administrator to grant credits. " +
                       billing_mod.support_contact()["note"])
        return {"status": "active", "user_id": user_id,
                "workspace_id": workspace_id, "email": email,
                "email_verified": False,
                "starter_credits": granted,
                "starter_credits_withheld_reason": withheld_reason,
                "credit_balance": self.credit_balance(workspace_id),
                "verification": delivery,
                "message": message}


    def ensure_workspace_for_email(self, email, display_name="",
                                   workspace_name="", client_ip="",
                                   device_fingerprint=""):
        """Create workspace for an already signed-in user who has none
        (e.g. Google sign-in). Idempotent: existing workspace returned.
        Starter credits follow the same one-grant-per-mailbox rules."""
        email = _require_str(email, "email", 254).lower()
        if not _EMAIL_RE.match(email):
            raise bad_request("email is not a valid address.")
        display_name = str(display_name or "").strip()[:200]
        workspace_name = (str(workspace_name or "").strip()[:200]
                          or display_name or email.split("@")[0])
        now = _iso(self._now())
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE email=?",
                               (email,)).fetchone()
            if row and row["status"] != "active":
                raise forbidden("This user is suspended.", "user_suspended")
            if row:
                user_id = row["id"]
                existing = conn.execute(
                    "SELECT w.id FROM workspaces w JOIN workspace_members m"
                    " ON m.workspace_id=w.id WHERE m.user_id=?"
                    " ORDER BY w.created_at LIMIT 1",
                    (user_id,)).fetchone()
                if existing:
                    return {"status": "active", "user_id": user_id,
                            "workspace_id": existing["id"],
                            "email": email, "created": False,
                            "credit_balance": self._balance_in(
                                conn, existing["id"]),
                            "message": "Workspace already exists."}
                granted, withheld = self._starter_grant_decision(
                    conn, email, client_ip, device_fingerprint,
                    exclude_user_id=user_id)
            else:
                if email.rpartition("@")[2] in DISPOSABLE_EMAIL_DOMAINS:
                    raise bad_request(
                        "Please use a permanent work email.",
                        "disposable_email")
                granted, withheld = self._starter_grant_decision(
                    conn, email, client_ip, device_fingerprint)
                user_id = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id,email,display_name,status,"
                    "created_at,updated_at) VALUES (?,?,?,'active',?,?)",
                    (user_id, email, display_name, now, now))
            workspace_id = new_id("ws")
            conn.execute(
                "INSERT INTO workspaces (id,name,owner_user_id,status,"
                "created_at,updated_at) VALUES (?,?,?,'active',?,?)",
                (workspace_id, workspace_name, user_id, now, now))
            conn.execute(
                "INSERT INTO workspace_members (workspace_id,user_id,"
                "role,created_at) VALUES (?,?, 'owner', ?)",
                (workspace_id, user_id, now))
            if granted > 0:
                self._post_ledger(conn, workspace_id, "grant", granted,
                                  "starter-credits",
                                  "Starter credits on signup",
                                  "system", "system:starter")
                conn.execute(
                    "INSERT OR IGNORE INTO starter_grants"
                    " (canonical_email,workspace_id,ip_hash,device_hash,"
                    "credits,created_at) VALUES (?,?,?,?,?,?)",
                    (canonical_email(email), workspace_id,
                     self._starter_hash("ip", client_ip),
                     self._starter_hash("device", device_fingerprint),
                     granted, now))
            self._audit(conn, "user", user_id, "workspace.created_for_signin",
                        workspace_id=workspace_id,
                        target_type="workspace", target_id=workspace_id,
                        details={"email": email,
                                 "starter_credits": granted,
                                 "starter_withheld": withheld})
            balance = self._balance_in(conn, workspace_id)
        return {"status": "active", "user_id": user_id,
                "workspace_id": workspace_id, "email": email,
                "created": True, "starter_credits": granted,
                "starter_credits_withheld_reason": withheld,
                "credit_balance": balance,
                "message": "Workspace created — parsing and review are "
                           "included; credits are spent only when a "
                           "voucher posts."}

    @staticmethod
    def _starter_hash(kind: str, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            return ""
        return hashlib.sha256(f"{kind}:{value}".encode()).hexdigest()

    def _starter_grant_decision(self, conn, email, client_ip,
                                device_fingerprint, exclude_user_id=""):
        """(credits, withheld_reason). Caps bound farming; a first
        legitimate workspace is never withheld."""
        if self.starter_credits <= 0:
            return 0, "starter credits are disabled on this deployment."
        canon = canonical_email(email)
        if conn.execute(
                "SELECT 1 FROM starter_grants WHERE canonical_email=?",
                (canon,)).fetchone():
            return 0, ("this mailbox already received its one starter "
                       "grant (aliases of the same mailbox share it).")
        # Pre-existing accounts (before starter_grants existed) count too.
        for row in conn.execute("SELECT email FROM users WHERE id<>?",
                                (exclude_user_id or "",)).fetchall():
            if canonical_email(row["email"]) == canon:
                return 0, ("this mailbox already received its one "
                           "starter grant (aliases of the same mailbox "
                           "share it).")
        since = _iso(self._now() - timedelta(days=30))
        ip_hash = self._starter_hash("ip", client_ip)
        if ip_hash:
            try:
                ip_limit = max(1, int(os.environ.get(
                    "STARTER_IP_LIMIT", "5")))
            except ValueError:
                ip_limit = 3
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM starter_grants"
                " WHERE ip_hash=? AND created_at>=?",
                (ip_hash, since)).fetchone()["n"]
            if count >= ip_limit:
                return 0, ("the starter-grant limit for this network "
                           "was reached for now.")
        device_hash = self._starter_hash("device", device_fingerprint)
        if device_hash:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM starter_grants"
                " WHERE device_hash=? AND created_at>=?",
                (device_hash, since)).fetchone()["n"]
            if count >= 2:
                return 0, ("the starter-grant limit for this device "
                           "was reached for now.")
        return self.starter_credits, ""

    # -- email verification & password reset ----------------------------
    # Tokens are high-entropy, stored only as SHA-256 hashes, expire,
    # are single-use, and issuing a new one invalidates older unused
    # ones of the same kind. Plaintext exists only in the mail message
    # (or the development sink copy / explicit dev preview).
    def _issue_auth_token_in(self, conn, user_id: str, kind: str,
                             ttl: timedelta) -> str:
        now = self._now()
        conn.execute(
            "UPDATE auth_tokens SET used_at=? WHERE user_id=? AND kind=?"
            " AND used_at IS NULL", (_iso(now), user_id, kind))
        token = ("vt_" if kind == "verify_email" else "rt_") + \
            secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO auth_tokens (id,user_id,kind,token_hash,"
            "created_at,expires_at) VALUES (?,?,?,?,?,?)",
            (new_id("atok"), user_id, kind, hash_secret(token),
             _iso(now), _iso(now + ttl)))
        return token

    def _auth_link(self, kind: str, token: str, base_url: str = "") -> str:
        param = "verify_token" if kind == "verify_email" else "reset_token"
        base = (base_url or os.environ.get("PLATFORM_PUBLIC_BASE_URL")
                or "").strip().rstrip("/")
        if base and not base.startswith(("https://", "http://")):
            base = ""
        return f"{base}/?{param}={token}"

    def _send_auth_mail(self, email: str, kind: str, token: str,
                        base_url: str = "") -> dict:
        link = self._auth_link(kind, token, base_url)
        if kind == "verify_email":
            subject = "Verify your TallyBridge AI email"
            body = ("Welcome to TallyBridge AI.\n\n"
                    "Confirm this email address by opening:\n"
                    f"{link}\n\n"
                    f"The link expires in {VERIFY_TOKEN_TTL_HOURS} hours "
                    "and can be used once. If you did not sign up, "
                    "ignore this message.")
        else:
            subject = "Reset your TallyBridge AI password"
            body = ("A password reset was requested for this email.\n\n"
                    "Set a new password by opening:\n"
                    f"{link}\n\n"
                    f"The link expires in {RESET_TOKEN_TTL_HOURS} hour "
                    "and can be used once. If you did not request this, "
                    "ignore this message - your password is unchanged.")
        report = self.mailer.send(email, subject, body)
        view = {"delivery": report["delivery"],
                "email_sent": bool(report["email_sent"]),
                "detail": report["detail"]}
        if (self.mailer.preview_enabled
                and report["delivery"] == "dev_sink"):
            # Explicit development opt-in only (see platform/mailer.py).
            view["dev_link"] = link
        return view

    def _generic_auth_mail_response(self, kind: str,
                                    delivery: dict | None) -> dict:
        """Enumeration-safe response for public verify/reset requests.

        The wording is conditional and honest about the delivery mode:
        in dev-sink / not-configured mode it says plainly that no email
        was sent; it never claims delivery that did not happen.
        """
        what = ("verification" if kind == "verify_email"
                else "password-reset")
        mode = self.mailer.delivery_label
        if mode == "smtp":
            message = (f"If an account exists for that email, a {what} "
                       "link has been emailed to it.")
        else:
            # User-safe + honest: never expose mail-provider/sink
            # internals, and never claim an email was sent.
            message = (f"If an account exists for that email, a {what} "
                       "link would be emailed to it — no email was "
                       "sent just now. Try again later, or contact "
                       "support if it keeps happening.")
        out = {"ok": True, "delivery": mode, "message": message}
        if delivery and delivery.get("dev_link"):
            out["dev_link"] = delivery["dev_link"]
        return out

    def request_email_verification(self, email: str,
                                   base_url: str = "") -> dict:
        email = str(email or "").strip().lower()
        delivery = None
        user = self.find_user_by_email(email) if _EMAIL_RE.match(email) else None
        if user and user["status"] == "active" and not user.get("email_verified_at"):
            with self.db.transaction() as conn:
                token = self._issue_auth_token_in(
                    conn, user["id"], "verify_email",
                    timedelta(hours=VERIFY_TOKEN_TTL_HOURS))
                self._audit(conn, "user", user["id"],
                            "auth.verification_requested",
                            target_type="user", target_id=user["id"])
            delivery = self._send_auth_mail(email, "verify_email", token,
                                            base_url)
        return self._generic_auth_mail_response("verify_email", delivery)

    def request_password_reset(self, email: str,
                               base_url: str = "") -> dict:
        email = str(email or "").strip().lower()
        delivery = None
        user = self.find_user_by_email(email) if _EMAIL_RE.match(email) else None
        if user and user["status"] == "active":
            with self.db.transaction() as conn:
                token = self._issue_auth_token_in(
                    conn, user["id"], "password_reset",
                    timedelta(hours=RESET_TOKEN_TTL_HOURS))
                self._audit(conn, "user", user["id"],
                            "auth.password_reset_requested",
                            target_type="user", target_id=user["id"])
            delivery = self._send_auth_mail(email, "password_reset",
                                            token, base_url)
        return self._generic_auth_mail_response("password_reset", delivery)

    def _consume_auth_token_in(self, conn, token, kind: str):
        if not isinstance(token, str) or not token.strip():
            raise bad_request("This link is invalid or has expired. "
                              "Request a new one.", "invalid_token")
        row = conn.execute(
            "SELECT * FROM auth_tokens WHERE token_hash=? AND kind=?",
            (hash_secret(token.strip()), kind)).fetchone()
        if (not row or row["used_at"]
                or (_parse_ts(row["expires_at"]) or self._now()) <= self._now()):
            raise bad_request("This link is invalid or has expired. "
                              "Request a new one.", "invalid_token")
        conn.execute("UPDATE auth_tokens SET used_at=? WHERE id=?",
                     (_iso(self._now()), row["id"]))
        return row["user_id"]

    def verify_email(self, token: str) -> dict:
        with self.db.transaction() as conn:
            user_id = self._consume_auth_token_in(conn, token, "verify_email")
            conn.execute(
                "UPDATE users SET email_verified_at=COALESCE(email_verified_at,?),"
                " updated_at=? WHERE id=?",
                (_iso(self._now()), _iso(self._now()), user_id))
            self._audit(conn, "user", user_id, "auth.email_verified",
                        target_type="user", target_id=user_id)
            row = conn.execute("SELECT email FROM users WHERE id=?",
                               (user_id,)).fetchone()
        return {"ok": True, "email": row["email"], "email_verified": True,
                "message": "Email verified. You can sign in now."}

    def reset_password(self, token: str, new_password: str) -> dict:
        if not isinstance(new_password, str) or len(new_password) < 10:
            raise bad_request("Password must be at least 10 characters.")
        if len(new_password) > 200:
            raise bad_request("Password is too long.")
        with self.db.transaction() as conn:
            user_id = self._consume_auth_token_in(conn, token,
                                                  "password_reset")
            now = _iso(self._now())
            conn.execute(
                "INSERT INTO user_credentials (user_id,password_hash,updated_at)"
                " VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET"
                " password_hash=excluded.password_hash,"
                " updated_at=excluded.updated_at",
                (user_id, self._hash_password(new_password), now))
            # A reset revokes mobile tokens and any other reset links;
            # web sessions are invalidated via the credential timestamp
            # check in web/server.py.
            conn.execute(
                "UPDATE mobile_tokens SET revoked_at=? WHERE user_id=?"
                " AND revoked_at IS NULL", (now, user_id))
            conn.execute(
                "UPDATE auth_tokens SET used_at=? WHERE user_id=?"
                " AND kind='password_reset' AND used_at IS NULL",
                (now, user_id))
            # Proving mailbox control also verifies the email.
            conn.execute(
                "UPDATE users SET email_verified_at=COALESCE(email_verified_at,?),"
                " updated_at=? WHERE id=?", (now, now, user_id))
            self._audit(conn, "user", user_id, "auth.password_reset",
                        target_type="user", target_id=user_id)
        return {"ok": True,
                "message": "Password updated. Sign in with your new "
                           "password."}

    def change_password(self, user_id: str, current_password: str,
                        new_password: str) -> dict:
        """Signed-in password change; requires the current password."""
        user = self.get_user(user_id)
        self.verify_user_password(user["email"], current_password)
        if not isinstance(new_password, str) or len(new_password) < 10:
            raise bad_request("Password must be at least 10 characters.")
        if len(new_password) > 200:
            raise bad_request("Password is too long.")
        now = _iso(self._now())
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO user_credentials (user_id,password_hash,updated_at)"
                " VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET"
                " password_hash=excluded.password_hash,"
                " updated_at=excluded.updated_at",
                (user_id, self._hash_password(new_password), now))
            conn.execute(
                "UPDATE mobile_tokens SET revoked_at=? WHERE user_id=?"
                " AND revoked_at IS NULL", (now, user_id))
            self._audit(conn, "user", user_id, "auth.password_changed",
                        target_type="user", target_id=user_id)
        return {"ok": True, "message": "Password updated."}

    def credential_updated_at(self, user_id: str) -> str | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT updated_at FROM user_credentials WHERE user_id=?",
                (user_id,)).fetchone()
        return row["updated_at"] if row else None

    def get_user(self, user_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            raise not_found("User")
        user = dict(row)
        user["email_verified"] = bool(user.get("email_verified_at"))
        return user

    def list_users(self) -> list[dict]:
        with self.db.read() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT u.*, (c.user_id IS NOT NULL) AS has_password"
                " FROM users u LEFT JOIN user_credentials c ON c.user_id=u.id"
                " ORDER BY u.created_at").fetchall()]
        for row in rows:
            row["has_password"] = bool(row.get("has_password"))
            row["email_verified"] = bool(row.get("email_verified_at"))
        return rows

    def find_user_by_email(self, email: str) -> dict | None:
        email = str(email or "").strip().lower()
        if not email:
            return None
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM users WHERE email=?",
                               (email,)).fetchone()
        if not row:
            return None
        user = dict(row)
        user["email_verified"] = bool(user.get("email_verified_at"))
        return user

    def user_workspaces(self, user_id: str) -> list[dict]:
        """Workspaces a user belongs to, with role/companies/balance."""
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT w.id, m.role FROM workspaces w"
                " JOIN workspace_members m ON m.workspace_id=w.id"
                " WHERE m.user_id=? ORDER BY w.created_at",
                (user_id,)).fetchall()
        out = []
        for row in rows:
            workspace = self.get_workspace(row["id"])
            workspace["member_role"] = row["role"]
            out.append(workspace)
        return out

    # -- credentials & tokens -------------------------------------------
    # Self-serve signup sets the password; web sign-in and the mobile
    # token exchange both verify against the same PBKDF2 hash. An admin
    # can still set a password via POST /api/platform/users/{id}/password
    # (support reset). Only PBKDF2 password hashes and SHA-256 token
    # hashes are stored.
    _PBKDF2_ROUNDS = 200_000

    @classmethod
    def _hash_password(cls, password: str) -> str:
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                     salt, cls._PBKDF2_ROUNDS)
        return "pbkdf2_sha256${}${}${}".format(
            cls._PBKDF2_ROUNDS,
            base64.b64encode(salt).decode(),
            base64.b64encode(digest).decode())

    @classmethod
    def _verify_password(cls, password: str, stored: str) -> bool:
        try:
            _, rounds, salt_b64, digest_b64 = str(stored).split("$")
            expected = base64.b64decode(digest_b64)
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"),
                base64.b64decode(salt_b64), int(rounds))
        except Exception:
            return False
        return hmac.compare_digest(actual, expected)

    def set_user_password(self, user_id: str, password: str,
                          actor: str = "admin") -> dict:
        if not isinstance(password, str) or len(password) < 10:
            raise bad_request(
                "Password must be at least 10 characters.")
        if len(password) > 200:
            raise bad_request("Password is too long.")
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=?",
                                (user_id,)).fetchone():
                raise not_found("User")
            conn.execute(
                "INSERT INTO user_credentials (user_id,password_hash,updated_at)"
                " VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET"
                " password_hash=excluded.password_hash,"
                " updated_at=excluded.updated_at",
                (user_id, self._hash_password(password), _iso(self._now())))
            # Changing a password revokes outstanding mobile tokens.
            conn.execute(
                "UPDATE mobile_tokens SET revoked_at=? WHERE user_id=?"
                " AND revoked_at IS NULL", (_iso(self._now()), user_id))
            self._audit(conn, "admin", actor, "user.password_set",
                        target_type="user", target_id=user_id)
        return {"user_id": user_id, "password_set": True}

    def verify_user_password(self, email: str, password: str) -> dict:
        """Return the user on success; generic 401 otherwise (no oracle
        for whether the email exists or a password was ever set)."""
        user = self.find_user_by_email(email)
        stored = None
        if user:
            with self.db.read() as conn:
                row = conn.execute(
                    "SELECT password_hash FROM user_credentials WHERE user_id=?",
                    (user["id"],)).fetchone()
            stored = row["password_hash"] if row else None
        if not stored:
            # Spend comparable time so timing does not reveal existence.
            self._verify_password(str(password or ""),
                                  self._hash_password("dummy-password"))
            raise unauthorized("Email or password is incorrect.")
        if not isinstance(password, str) or not self._verify_password(
                password, stored):
            raise unauthorized("Email or password is incorrect.")
        if user["status"] != "active":
            raise forbidden("This user is suspended.", "user_suspended")
        return user

    def issue_mobile_tokens(self, user_id: str,
                            workspace_id: str | None = None) -> dict:
        """Mint access (1h) + refresh (30d) tokens; plaintext once only."""
        now = self._now()
        access = "mob_" + secrets.token_urlsafe(32)
        refresh = "mrf_" + secrets.token_urlsafe(32)
        with self.db.transaction() as conn:
            user = conn.execute("SELECT status FROM users WHERE id=?",
                                (user_id,)).fetchone()
            if not user:
                raise not_found("User")
            if user["status"] != "active":
                raise forbidden("This user is suspended.", "user_suspended")
            for kind, token, ttl in (("access", access, timedelta(hours=1)),
                                     ("refresh", refresh, timedelta(days=30))):
                conn.execute(
                    "INSERT INTO mobile_tokens (id,user_id,workspace_id,kind,"
                    "token_hash,created_at,expires_at) VALUES (?,?,?,?,?,?,?)",
                    (new_id("mtok"), user_id, workspace_id, kind,
                     hash_secret(token), _iso(now), _iso(now + ttl)))
            self._audit(conn, "user", user_id, "mobile.tokens_issued",
                        workspace_id=workspace_id, target_type="user",
                        target_id=user_id)
        return {"accessToken": access, "refreshToken": refresh,
                "access_expires_at": _iso(now + timedelta(hours=1))}

    def authenticate_mobile_token(self, token: str) -> dict:
        if not isinstance(token, str) or not token.strip():
            raise unauthorized("Sign-in token required.")
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM mobile_tokens WHERE token_hash=? AND kind='access'",
                (hash_secret(token.strip()),)).fetchone()
            if not row or row["revoked_at"]:
                raise unauthorized("Session expired. Please sign in again.")
            if (_parse_ts(row["expires_at"]) or self._now()) <= self._now():
                raise unauthorized("Session expired. Please sign in again.")
            user = conn.execute("SELECT * FROM users WHERE id=?",
                                (row["user_id"],)).fetchone()
        if not user or user["status"] != "active":
            raise unauthorized("Session expired. Please sign in again.")
        return {"user": dict(user), "workspace_id": row["workspace_id"],
                "token_id": row["id"]}

    def refresh_mobile_tokens(self, refresh_token: str) -> dict:
        if not isinstance(refresh_token, str) or not refresh_token.strip():
            raise unauthorized("Session expired. Please sign in again.")
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM mobile_tokens WHERE token_hash=? AND kind='refresh'",
                (hash_secret(refresh_token.strip()),)).fetchone()
            if not row or row["revoked_at"] or (
                    (_parse_ts(row["expires_at"]) or self._now()) <= self._now()):
                raise unauthorized("Session expired. Please sign in again.")
            # Rotate: the presented refresh token is single-use.
            conn.execute("UPDATE mobile_tokens SET revoked_at=? WHERE id=?",
                         (_iso(self._now()), row["id"]))
            user_id, workspace_id = row["user_id"], row["workspace_id"]
        return self.issue_mobile_tokens(user_id, workspace_id)

    def revoke_mobile_token(self, token: str) -> dict:
        if isinstance(token, str) and token.strip():
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE mobile_tokens SET revoked_at=? WHERE token_hash=?"
                    " AND revoked_at IS NULL",
                    (_iso(self._now()), hash_secret(token.strip())))
        return {"ok": True}

    def _set_user_status(self, user_id, status, actor, reason="") -> dict:
        now = _iso(self._now())
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if not row:
                raise not_found("User")
            conn.execute(
                "UPDATE users SET status=?, suspend_reason=?, updated_at=?"
                " WHERE id=?",
                (status, reason if status == "suspended" else "", now,
                 user_id))
            self._audit(conn, "admin", actor, f"user.{status}",
                        target_type="user", target_id=user_id,
                        details={"reason": reason})
        return self.get_user(user_id)

    def reactivate_user(self, user_id: str, actor: str = "admin") -> dict:
        """Undo a suspension. (No approval gate exists to pass.)"""
        return self._set_user_status(user_id, "active", actor)

    def suspend_user(self, user_id: str, actor: str = "admin", reason: str = "") -> dict:
        return self._set_user_status(user_id, "suspended", actor, str(reason or "")[:500])

    def create_workspace(self, name: str, owner_user_id: str,
                         actor: str = "admin") -> dict:
        name = _require_str(name, "name", 200)
        workspace_id, now = new_id("ws"), _iso(self._now())
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM users WHERE id=?",
                                (owner_user_id,)).fetchone():
                raise not_found("Owner user")
            conn.execute(
                "INSERT INTO workspaces (id,name,owner_user_id,status,created_at,updated_at)"
                " VALUES (?,?,?,'active',?,?)",
                (workspace_id, name, owner_user_id, now, now))
            conn.execute(
                "INSERT INTO workspace_members (workspace_id,user_id,role,created_at)"
                " VALUES (?,?, 'owner', ?)", (workspace_id, owner_user_id, now))
            self._audit(conn, "admin", actor, "workspace.created",
                        workspace_id=workspace_id, target_type="workspace",
                        target_id=workspace_id, details={"name": name})
        return self.get_workspace(workspace_id)

    def get_workspace(self, workspace_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM workspaces WHERE id=?",
                               (workspace_id,)).fetchone()
            if not row:
                raise not_found("Workspace")
            members = [dict(r) for r in conn.execute(
                "SELECT user_id, role FROM workspace_members WHERE workspace_id=?",
                (workspace_id,)).fetchall()]
            companies = [dict(r) for r in conn.execute(
                "SELECT company_id, display_name FROM workspace_companies"
                " WHERE workspace_id=? ORDER BY company_id",
                (workspace_id,)).fetchall()]
        return {**dict(row), "members": members, "companies": companies,
                "credit_balance": self.credit_balance(workspace_id)}

    def list_workspaces(self) -> list[dict]:
        with self.db.read() as conn:
            ids = [r["id"] for r in conn.execute(
                "SELECT id FROM workspaces ORDER BY created_at").fetchall()]
        return [self.get_workspace(i) for i in ids]

    def reactivate_workspace(self, workspace_id: str,
                             actor: str = "admin") -> dict:
        """Undo a suspension. Workspaces are active from creation;
        there is no approval step and no trial to start."""
        now = _iso(self._now())
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM workspaces WHERE id=?",
                               (workspace_id,)).fetchone()
            if not row:
                raise not_found("Workspace")
            conn.execute(
                "UPDATE workspaces SET status='active', suspend_reason='',"
                " updated_at=? WHERE id=?", (now, workspace_id))
            self._audit(conn, "admin", actor, "workspace.reactivated",
                        workspace_id=workspace_id, target_type="workspace",
                        target_id=workspace_id)
        return self.get_workspace(workspace_id)

    def suspend_workspace(self, workspace_id: str, actor: str = "admin",
                          reason: str = "") -> dict:
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM workspaces WHERE id=?",
                                (workspace_id,)).fetchone():
                raise not_found("Workspace")
            conn.execute(
                "UPDATE workspaces SET status='suspended', suspend_reason=?,"
                " updated_at=? WHERE id=?",
                (str(reason or "")[:500], _iso(self._now()), workspace_id))
            self._audit(conn, "admin", actor, "workspace.suspended",
                        workspace_id=workspace_id, target_type="workspace",
                        target_id=workspace_id, details={"reason": reason})
        return self.get_workspace(workspace_id)

    def add_member(self, workspace_id: str, user_id: str, role: str = "member",
                   actor: str = "admin") -> dict:
        if role not in ("owner", "admin", "member", "viewer"):
            raise bad_request("role must be owner, admin, member or viewer.")
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM workspaces WHERE id=?",
                                (workspace_id,)).fetchone():
                raise not_found("Workspace")
            if not conn.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone():
                raise not_found("User")
            conn.execute(
                "INSERT INTO workspace_members (workspace_id,user_id,role,created_at)"
                " VALUES (?,?,?,?) ON CONFLICT(workspace_id,user_id)"
                " DO UPDATE SET role=excluded.role",
                (workspace_id, user_id, role, _iso(self._now())))
            self._audit(conn, "admin", actor, "workspace.member_added",
                        workspace_id=workspace_id, target_type="user",
                        target_id=user_id, details={"role": role})
        return self.get_workspace(workspace_id)

    def register_company(self, workspace_id: str, company_id: str,
                         display_name: str = "", actor: str = "admin") -> dict:
        company_id = _require_str(company_id, "company_id", 200)
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM workspaces WHERE id=?",
                                (workspace_id,)).fetchone():
                raise not_found("Workspace")
            conn.execute(
                "INSERT INTO workspace_companies (workspace_id,company_id,display_name,created_at)"
                " VALUES (?,?,?,?) ON CONFLICT(workspace_id,company_id)"
                " DO UPDATE SET display_name=excluded.display_name",
                (workspace_id, company_id, str(display_name or "")[:200],
                 _iso(self._now())))
            self._audit(conn, "admin" if actor == "admin" else "user",
                        actor, "workspace.company_registered",
                        workspace_id=workspace_id, target_type="company",
                        target_id=company_id)
        return self.get_workspace(workspace_id)

    # -- additional workspaces & clients --------------------------------
    # Starter credits are granted ONCE per mailbox, on the default
    # workspace only (see signup/ensure_workspace_for_email). Extra
    # workspaces start at zero — creating them can never farm credits.
    MAX_OWNED_WORKSPACES = 10

    def create_additional_workspace(self, user_id: str, name: str) -> dict:
        name = _require_str(name, "name", 200)
        workspace_id, now = new_id("ws"), _iso(self._now())
        with self.db.transaction() as conn:
            user = conn.execute("SELECT status FROM users WHERE id=?",
                                (user_id,)).fetchone()
            if not user:
                raise not_found("User")
            if user["status"] != "active":
                raise forbidden("This user is suspended.", "user_suspended")
            owned = conn.execute(
                "SELECT COUNT(*) AS n FROM workspaces WHERE owner_user_id=?",
                (user_id,)).fetchone()["n"]
            if owned >= self.MAX_OWNED_WORKSPACES:
                raise bad_request(
                    f"You already own {owned} workspaces "
                    f"(limit {self.MAX_OWNED_WORKSPACES}).",
                    "workspace_limit")
            conn.execute(
                "INSERT INTO workspaces (id,name,owner_user_id,status,created_at,updated_at)"
                " VALUES (?,?,?,'active',?,?)",
                (workspace_id, name, user_id, now, now))
            conn.execute(
                "INSERT INTO workspace_members (workspace_id,user_id,role,created_at)"
                " VALUES (?,?, 'owner', ?)", (workspace_id, user_id, now))
            self._audit(conn, "user", user_id, "workspace.created_additional",
                        workspace_id=workspace_id, target_type="workspace",
                        target_id=workspace_id,
                        details={"name": name, "starter_credits": 0})
        workspace = self.get_workspace(workspace_id)
        workspace["member_role"] = "owner"
        return workspace

    def list_clients(self, workspace_id: str, user_id: str) -> list[dict]:
        self.require_member(workspace_id, user_id)
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, workspace_id, name, created_at"
                " FROM workspace_clients WHERE workspace_id=?"
                " ORDER BY name COLLATE NOCASE", (workspace_id,)).fetchall()
        return [dict(r) for r in rows]

    def create_client(self, workspace_id: str, user_id: str,
                      name: str) -> dict:
        name = _require_str(name, "name", 200)
        member = self.require_member(workspace_id, user_id)
        if member["member_role"] == "viewer":
            raise forbidden("Viewers cannot add clients.", "viewer_readonly")
        client_id, now = new_id("cli"), _iso(self._now())
        with self.db.transaction() as conn:
            dupe = conn.execute(
                "SELECT id, name FROM workspace_clients"
                " WHERE workspace_id=? AND name=? COLLATE NOCASE",
                (workspace_id, name)).fetchone()
            if dupe:
                return {"id": dupe["id"], "workspace_id": workspace_id,
                        "name": dupe["name"], "created": False}
            conn.execute(
                "INSERT INTO workspace_clients"
                " (id,workspace_id,name,created_by,created_at)"
                " VALUES (?,?,?,?,?)",
                (client_id, workspace_id, name, user_id, now))
            self._audit(conn, "user", user_id, "client.created",
                        workspace_id=workspace_id, target_type="client",
                        target_id=client_id, details={"name": name})
        return {"id": client_id, "workspace_id": workspace_id,
                "name": name, "created": True}

    # -- credits ledger (append-only, double-entry-ish) -----------------
    @staticmethod
    def _workspace_account(workspace_id: str) -> str:
        return f"workspace:{workspace_id}:credits"

    def _balance_in(self, conn, workspace_id: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(SUM(credit - debit),0) AS bal FROM ledger_entries"
            " WHERE workspace_id=? AND account=?",
            (workspace_id, self._workspace_account(workspace_id))).fetchone()
        return int(row["bal"])

    def credit_balance(self, workspace_id: str) -> int:
        with self.db.read() as conn:
            return self._balance_in(conn, workspace_id)

    def _post_ledger(self, conn, workspace_id, kind, amount, idempotency_key,
                     memo, created_by, counter_account) -> str:
        """Post a balanced pair of entries. Caller holds the transaction."""
        existing = conn.execute(
            "SELECT id FROM ledger_transactions WHERE workspace_id=? AND idempotency_key=?",
            (workspace_id, idempotency_key)).fetchone()
        if existing:
            return existing["id"]
        txn_id = new_id("txn")
        conn.execute(
            "INSERT INTO ledger_transactions (id,workspace_id,kind,idempotency_key,"
            "memo,created_by,created_at) VALUES (?,?,?,?,?,?,?)",
            (txn_id, workspace_id, kind, idempotency_key, memo, created_by,
             _iso(self._now())))
        account = self._workspace_account(workspace_id)
        if kind in ("grant", "purchase", "refund"):
            entries = [(counter_account, amount, 0), (account, 0, amount)]
        else:  # usage / adjustment debit the workspace
            entries = [(account, amount, 0), (counter_account, 0, amount)]
        assert sum(d for _, d, _ in entries) == sum(c for _, _, c in entries)
        for acct, debit, credit in entries:
            conn.execute(
                "INSERT INTO ledger_entries (transaction_id,workspace_id,account,debit,credit)"
                " VALUES (?,?,?,?,?)", (txn_id, workspace_id, acct, debit, credit))
        return txn_id

    def grant_credits(self, workspace_id: str, amount: int,
                      idempotency_key: str, memo: str = "",
                      actor: str = "admin", kind: str = "grant") -> dict:
        amount = _require_int(amount, "amount", 1)
        idempotency_key = _require_str(idempotency_key, "idempotency_key", 200)
        if kind not in ("grant", "purchase", "refund"):
            raise bad_request("kind must be grant, purchase or refund.")
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM workspaces WHERE id=?",
                                (workspace_id,)).fetchone():
                raise not_found("Workspace")
            before = conn.execute(
                "SELECT t.id, t.kind, COALESCE(SUM(e.credit-e.debit),0) AS net"
                " FROM ledger_transactions t LEFT JOIN ledger_entries e"
                " ON e.transaction_id=t.id AND e.account=?"
                " WHERE t.workspace_id=? AND t.idempotency_key=? GROUP BY t.id",
                (self._workspace_account(workspace_id), workspace_id,
                 idempotency_key)).fetchone()
            if before and (before["kind"] != kind or before["net"] != amount):
                raise conflict(
                    "idempotency_key was already used for a different grant.",
                    "idempotency_conflict")
            txn_id = self._post_ledger(
                conn, workspace_id, kind, amount, idempotency_key,
                str(memo or "")[:500], actor, f"system:{kind}")
            if not before:
                self._audit(conn, "admin", actor, "credits.granted",
                            workspace_id=workspace_id, target_type="ledger",
                            target_id=txn_id,
                            details={"amount": amount, "kind": kind})
            balance = self._balance_in(conn, workspace_id)
        return {"transaction_id": txn_id, "balance": balance,
                "replayed": bool(before)}

    def ledger_history(self, workspace_id: str, limit: int = 100) -> list[dict]:
        limit = _require_int(limit, "limit", 1, 1000)
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT t.*, COALESCE(SUM(e.credit-e.debit),0) AS net"
                " FROM ledger_transactions t LEFT JOIN ledger_entries e"
                " ON e.transaction_id=t.id AND e.account=?"
                " WHERE t.workspace_id=? GROUP BY t.id"
                " ORDER BY t.created_at DESC, t.id DESC LIMIT ?",
                (self._workspace_account(workspace_id), workspace_id, limit)).fetchall()
        out = []
        for r in rows:
            row = dict(r)
            row.update(ledger_display(row))
            out.append(row)
        return out

    # -- enforcement + usage metering -----------------------------------
    def require_access(self, workspace_id: str, user_id: str | None = None,
                       credits_needed: int = 0, company_id: str | None = None,
                       write: bool = False) -> dict:
        """Server-side gate for every paid/real action. Fails closed.

        Call this (or :meth:`charge_usage`, which calls it) before doing
        work, never after. Returns the workspace snapshot on success.
        """
        credits_needed = _require_int(credits_needed, "credits_needed", 0)
        with self.db.read() as conn:
            return self._require_access_in(conn, workspace_id, user_id,
                                           credits_needed, company_id, write)

    def _require_access_in(self, conn, workspace_id, user_id, credits_needed,
                           company_id, write) -> dict:
        row = conn.execute("SELECT * FROM workspaces WHERE id=?",
                           (workspace_id,)).fetchone()
        if not row:
            raise not_found("Workspace")
        workspace = dict(row)
        if workspace["status"] != "active":
            raise forbidden("This workspace is suspended.",
                            "workspace_suspended")
        if user_id is not None:
            user = conn.execute("SELECT * FROM users WHERE id=?",
                                (user_id,)).fetchone()
            if not user:
                raise not_found("User")
            if user["status"] != "active":
                raise forbidden("This user is suspended.", "user_suspended")
            member = conn.execute(
                "SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?",
                (workspace_id, user_id)).fetchone()
            if not member:
                raise forbidden("User is not a member of this workspace.",
                                "not_a_member")
            if write and member["role"] == "viewer":
                raise forbidden("Viewers cannot make changes.", "viewer_read_only")
            workspace["member_role"] = member["role"]
        if company_id is not None:
            known = conn.execute(
                "SELECT 1 FROM workspace_companies WHERE workspace_id=? AND company_id=?",
                (workspace_id, company_id)).fetchone()
            if not known:
                raise forbidden("Company is not registered to this workspace.",
                                "company_not_in_workspace")
        balance = self._balance_in(conn, workspace_id)
        workspace["credit_balance"] = balance
        # Credits are the only gate: no trial window, no approval.
        # A zero-credit (free/read) action is never blocked by an
        # empty balance; a paid action needs the credits up front.
        if credits_needed > balance:
            raise PlatformError(
                "insufficient_credits",
                f"This action needs {credits_needed} "
                f"{credit_word(credits_needed)}; balance is {balance}. "
                "Parsing and review are included — credits are spent "
                "only when a voucher posts. Add credits to post.", 402)
        return workspace

    def require_member(self, workspace_id: str, user_id: str) -> dict:
        """Membership-only gate for read routes (balance, usage, jobs).

        Unlike require_access this does not block on an empty balance or
        suspension, so a user can always see their balance and history.
        """
        with self.db.read() as conn:
            workspace = conn.execute("SELECT * FROM workspaces WHERE id=?",
                                     (workspace_id,)).fetchone()
            if not workspace:
                raise not_found("Workspace")
            member = conn.execute(
                "SELECT role FROM workspace_members WHERE workspace_id=? AND user_id=?",
                (workspace_id, user_id)).fetchone()
            if not member:
                raise forbidden("User is not a member of this workspace.",
                                "not_a_member")
            return {**dict(workspace), "member_role": member["role"]}

    def charge_usage(self, workspace_id: str, metric: str, quantity: int = 1,
                     credits: int = 0, idempotency_key: str = "",
                     user_id: str | None = None, metadata: dict | None = None,
                     company_id: str | None = None) -> dict:
        """Enforce access, meter usage and debit credits atomically.

        Replaying the same ``idempotency_key`` with the same parameters
        returns the original event without double-charging; replaying it
        with different parameters is a conflict. Credits debit
        immediately; an insufficient balance blocks before any work.
        """
        metric = _require_str(metric, "metric", 100)
        quantity = _require_int(quantity, "quantity", 1)
        credits = _require_int(credits, "credits", 0)
        idempotency_key = _require_str(idempotency_key, "idempotency_key", 200)
        metadata = metadata or {}
        if not isinstance(metadata, dict) or _json_size(metadata) > 16384:
            raise bad_request("metadata must be a small JSON object.")
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM usage_events WHERE workspace_id=? AND idempotency_key=?",
                (workspace_id, idempotency_key)).fetchone()
            if existing:
                if (existing["metric"] != metric
                        or existing["quantity"] != quantity
                        or existing["credits_charged"] != credits):
                    raise conflict(
                        "idempotency_key was already used for different usage.",
                        "idempotency_conflict")
                if credits == 0:
                    return {**dict(existing), "replayed": True,
                            "balance": self._balance_in(conn, workspace_id)}
                charges = self._ledger_key_count_in(
                    conn, workspace_id, f"usage:{idempotency_key}")
                refunds = self._ledger_key_count_in(
                    conn, workspace_id, f"refund:{idempotency_key}")
                if charges > refunds:
                    return {**dict(existing), "replayed": True,
                            "balance": self._balance_in(conn, workspace_id)}
                # The earlier attempt failed and was auto-refunded, so
                # this retry is a fresh charge — never a free replay.
                self._require_access_in(
                    conn, workspace_id, user_id, credits, company_id,
                    write=True)
                txn_id = self._post_ledger(
                    conn, workspace_id, "usage", credits,
                    f"usage:{idempotency_key}:r{refunds}",
                    ("Voucher queued for posting to Tally "
                     "(credit held)" if metric == "push"
                     else f"Usage: {metric}"), user_id or "system",
                    "system:usage")
                self._audit(conn, "user" if user_id else "system",
                            user_id or "system", "usage.charged",
                            workspace_id=workspace_id,
                            target_type="usage",
                            target_id=existing["id"],
                            details={"metric": metric,
                                     "quantity": quantity,
                                     "credits_charged": credits,
                                     "retry_after_refund": refunds})
                return {**dict(existing), "replayed": False,
                        "ledger_transaction_id": txn_id,
                        "balance": self._balance_in(conn, workspace_id)}
            workspace = self._require_access_in(
                conn, workspace_id, user_id, credits, company_id, write=True)
            balance = workspace["credit_balance"]
            charged = credits
            txn_id = None
            if charged > 0:
                txn_id = self._post_ledger(
                    conn, workspace_id, "usage", charged,
                    f"usage:{idempotency_key}",
                    ("Voucher queued for posting to Tally "
                     "(credit held)" if metric == "push"
                     else f"Usage: {metric}"),
                    user_id or "system", "system:usage")
            event_id = new_id("use")
            conn.execute(
                "INSERT INTO usage_events (id,workspace_id,user_id,metric,quantity,"
                "credits_charged,idempotency_key,metadata_json,ledger_transaction_id,"
                "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (event_id, workspace_id, user_id, metric, quantity, charged,
                 idempotency_key, json.dumps(sanitize_for_audit(metadata)),
                 txn_id, _iso(self._now())))
            self._audit(conn, "user" if user_id else "system",
                        user_id or "system", "usage.charged",
                        workspace_id=workspace_id, target_type="usage",
                        target_id=event_id,
                        details={"metric": metric, "quantity": quantity,
                                 "credits_charged": charged})
            row = conn.execute("SELECT * FROM usage_events WHERE id=?",
                               (event_id,)).fetchone()
            return {**dict(row), "replayed": False,
                    "balance": self._balance_in(conn, workspace_id)}

    @staticmethod
    def _ledger_key_count_in(conn, workspace_id, base_key) -> int:
        """Count ledger txns for base_key and its :rN retry suffixes."""
        rows = conn.execute(
            "SELECT idempotency_key FROM ledger_transactions"
            " WHERE workspace_id=? AND (idempotency_key=?"
            " OR idempotency_key LIKE ?)",
            (workspace_id, base_key, base_key + ":r%")).fetchall()
        count = 0
        for row in rows:
            key = row["idempotency_key"]
            if key == base_key or key[len(base_key) + 2:].isdigit():
                count += 1
        return count

    def refund_usage(self, workspace_id: str, idempotency_key: str,
                     credits: int, reason: str = "") -> dict:
        """Auto-refund a failed charge, exactly once per attempt.

        Charge-only-on-success model: paid work debits up front (so
        concurrent work cannot overspend), and any failure refunds
        here. Replaying the refund is a no-op; a retry of the work
        re-charges via :meth:`charge_usage`. Never refunds more than
        was charged for this key.
        """
        idempotency_key = _require_str(idempotency_key,
                                       "idempotency_key", 200)
        credits = _require_int(credits, "credits", 0)
        if credits == 0:
            return {"refunded": 0, "replayed": True,
                    "balance": self.credit_balance(workspace_id)}
        with self.db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM workspaces WHERE id=?",
                                (workspace_id,)).fetchone():
                raise not_found("Workspace")
            charges = self._ledger_key_count_in(
                conn, workspace_id, f"usage:{idempotency_key}")
            refunds = self._ledger_key_count_in(
                conn, workspace_id, f"refund:{idempotency_key}")
            if charges <= refunds:
                return {"refunded": 0, "replayed": True,
                        "balance": self._balance_in(conn, workspace_id)}
            key = (f"refund:{idempotency_key}" if refunds == 0
                   else f"refund:{idempotency_key}:r{refunds}")
            txn_id = self._post_ledger(
                conn, workspace_id, "refund", credits, key,
                f"Auto-refund: {user_safe_error(reason)[:200]}",
                "system", "system:refund")
            self._audit(conn, "system", "system", "usage.refunded",
                        workspace_id=workspace_id, target_type="ledger",
                        target_id=txn_id,
                        details={"credits_refunded": credits,
                                 "charge_key": idempotency_key,
                                 "reason": user_safe_error(reason)[:200]})
            return {"refunded": credits, "replayed": False,
                    "transaction_id": txn_id,
                    "balance": self._balance_in(conn, workspace_id)}

    def usage_summary(self, workspace_id: str) -> dict:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT metric, SUM(quantity) AS quantity,"
                " SUM(credits_charged) AS credits_charged, COUNT(*) AS events"
                " FROM usage_events WHERE workspace_id=? GROUP BY metric"
                " ORDER BY metric", (workspace_id,)).fetchall()
        month_start = self._now().strftime("%Y-%m-01T00:00:00+00:00")
        with self.db.read() as conn:
            month = conn.execute(
                "SELECT COALESCE(SUM(credits_charged),0) AS credits,"
                " COALESCE(SUM(quantity),0) AS quantity FROM usage_events"
                " WHERE workspace_id=? AND created_at>=?",
                (workspace_id, month_start)).fetchone()
        return {"workspace_id": workspace_id,
                "credit_balance": self.credit_balance(workspace_id),
                "used_this_month": int(month["credits"]),
                "quantity_this_month": int(month["quantity"]),
                "by_metric": [dict(r) for r in rows]}

    # -- plans & checkout placeholder ------------------------------------
    def billing_catalog(self) -> dict:
        return billing_mod.catalog()

    def checkout(self, workspace_id: str, user_id: str, item_id,
                 provider: str | None = None, transport=None) -> dict:
        """Checkout: honest placeholder until payments are live.

        With PAYMENTS_LIVE=1 and a configured provider this creates a
        Razorpay order / Stripe Checkout session — but grants NO
        credits. Credits are added only by handle_payment_webhook
        after signature-verified provider confirmation."""
        member = self.require_member(workspace_id, user_id)
        if member.get("member_role") == "viewer":
            raise forbidden("Viewers cannot buy credits.",
                            "viewer_read_only")
        # Validate the item first (raises for unknown ids either way).
        placeholder = billing_mod.checkout_attempt(item_id)
        if placeholder["status"] == "already_free" \
                or not payments_mod.payments_live():
            result = placeholder
        else:
            chosen = (str(provider or "").strip().lower()
                      or payments_mod.default_provider())
            if chosen not in ("razorpay", "stripe") \
                    or not payments_mod.provider_configured(chosen):
                raise bad_request(
                    "That payment provider is not configured.")
            result = payments_mod.create_checkout(
                chosen, workspace_id, placeholder["item"],
                transport=transport)
        with self.db.transaction() as conn:
            self._audit(conn, "user", user_id, "billing.checkout_attempt",
                        workspace_id=workspace_id, target_type="billing",
                        target_id=result["item"]["id"],
                        details={"status": result["status"],
                                 "provider": result.get("provider", ""),
                                 "payments_live":
                                     bool(result.get("payments_live"))})
        return {**result, "workspace_id": workspace_id,
                "credit_balance": self.credit_balance(workspace_id)}

    def verify_checkout_callback(self, workspace_id: str, user_id: str,
                                 order_id, payment_id, signature) -> dict:
        """Browser-callback signature check. Grants nothing: the
        webhook is the only credit-granting path."""
        self.require_member(workspace_id, user_id)
        verified = payments_mod.verify_razorpay_checkout_signature(
            str(order_id or ""), str(payment_id or ""),
            str(signature or ""))
        return {"verified": verified, "credits_granted": False,
                "credit_balance": self.credit_balance(workspace_id),
                "message": ("Payment signature verified. Credits "
                            "appear once the provider webhook "
                            "confirms — refresh in a few seconds."
                            if verified else
                            "Payment signature could not be verified; "
                            "no credits were added.")}

    def handle_payment_webhook(self, provider: str, raw_body,
                               signature: str) -> dict:
        """Signature-verified webhook -> idempotent purchase grant."""
        grant = payments_mod.parse_webhook(provider, raw_body, signature)
        if grant is None:
            return {"ok": True, "granted": False,
                    "note": "Verified non-granting event acknowledged."}
        result = self.grant_credits(
            grant["workspace_id"], grant["credits"],
            grant["idempotency_key"],
            memo=f"{provider} payment {grant['payment_id']} "
                 f"({grant['item_id']})",
            actor=f"webhook:{provider}", kind="purchase")
        return {"ok": True, "granted": True,
                "replayed": result["replayed"],
                "workspace_id": grant["workspace_id"],
                "item_id": grant["item_id"],
                "credits": grant["credits"],
                "balance": result["balance"]}

    # -- capture slots (WhatsApp Cloud API + IMAP) ---------------------
    def capture_status(self) -> dict:
        return {"payments": payments_mod.status(),
                "capture": capture_mod.status(),
                "mail": self.mailer.status()}

    # -- cloud consent grants -------------------------------------------
    def grant_consent(self, workspace_id: str, provider: str, destination: str,
                      purposes: list, granted_by: str,
                      expires_at: str | None = None,
                      actor_admin: bool = False) -> dict:
        provider = consent_mod.normalize_provider(provider)
        host = consent_mod.normalize_destination(destination)
        if not provider or not host:
            raise bad_request("provider and destination are required.")
        known = consent_mod.PROVIDER_DESTINATIONS.get(provider)
        if known is not None and host not in known:
            raise bad_request(
                f"Destination {host} is not a recognised {provider} endpoint.")
        if not isinstance(purposes, list) or not purposes:
            raise bad_request("purposes must be a non-empty list.")
        purposes = sorted({str(p).strip().lower() for p in purposes if str(p).strip()})
        if not purposes:
            raise bad_request("purposes must be a non-empty list.")
        if expires_at is not None and _parse_ts(expires_at) is None:
            raise bad_request("expires_at must be an ISO timestamp.")
        grant_id = new_id("cns")
        with self.db.transaction() as conn:
            if actor_admin:
                # Admin console grant on the workspace's behalf: workspace
                # must exist and be active; recorded as granted_by='admin'
                # so the audit trail never impersonates a member.
                row = conn.execute("SELECT status FROM workspaces WHERE id=?",
                                   (workspace_id,)).fetchone()
                if not row:
                    raise not_found("Workspace")
                if row["status"] != "active":
                    raise forbidden("Workspace is suspended; cloud "
                                    "consent cannot be granted.",
                                    "workspace_suspended")
                granted_by = "admin"
            else:
                self._require_access_in(conn, workspace_id, granted_by, 0, None, True)
            conn.execute(
                "INSERT INTO consent_grants (id,workspace_id,provider,destination,"
                "purposes_json,granted_by,granted_at,expires_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (grant_id, workspace_id, provider, host, json.dumps(purposes),
                 granted_by, _iso(self._now()), expires_at))
            self._audit(conn, "admin" if actor_admin else "user", granted_by, "consent.granted",
                        workspace_id=workspace_id, target_type="consent",
                        target_id=grant_id,
                        details={"provider": provider, "destination": host,
                                 "purposes": purposes})
            row = conn.execute("SELECT * FROM consent_grants WHERE id=?",
                               (grant_id,)).fetchone()
        return {**dict(row), "purposes": purposes}

    def revoke_consent(self, workspace_id: str, grant_id: str, actor: str,
                       actor_admin: bool = False) -> dict:
        """Revoke one grant. Idempotent: re-revoking keeps the first
        revoked_at and reports already_revoked instead of erroring.
        Caller (HTTP layer) enforces member-or-admin authorisation."""
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM consent_grants WHERE id=? AND workspace_id=?",
                (grant_id, workspace_id)).fetchone()
            if not row:
                raise not_found("Consent grant")
            already = bool(row["revoked_at"])
            if not already:
                conn.execute("UPDATE consent_grants SET revoked_at=? WHERE id=?",
                             (_iso(self._now()), grant_id))
                self._audit(conn, "admin" if actor_admin else "user", actor,
                            "consent.revoked", workspace_id=workspace_id,
                            target_type="consent", target_id=grant_id)
        return {"id": grant_id, "revoked": True, "already_revoked": already}

    def list_consent(self, workspace_id: str) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM consent_grants WHERE workspace_id=? ORDER BY granted_at",
                (workspace_id,)).fetchall()
        return [{**dict(r), "purposes": json.loads(r["purposes_json"])} for r in rows]

    def evaluate_consent(self, workspace_id: str, provider: str,
                         destination: str, purpose: str, mode: str = "cloud",
                         is_demo: bool = False) -> dict:
        grants = [consent_mod.ConsentGrant.from_row(r)
                  for r in self.list_consent(workspace_id)]
        decision = consent_mod.evaluate_consent(
            grants, workspace_id=workspace_id, provider=provider,
            destination=destination, purpose=purpose, mode=mode,
            is_demo=is_demo, now=self._now())
        return {"allowed": decision.allowed, "reason": decision.reason,
                "message": decision.message}

    def require_consent(self, workspace_id: str, provider: str,
                        destination: str, purpose: str, mode: str = "cloud",
                        is_demo: bool = False) -> dict:
        decision = self.evaluate_consent(workspace_id, provider, destination,
                                         purpose, mode, is_demo)
        if not decision["allowed"]:
            raise forbidden(decision["message"], decision["reason"])
        return decision

    # -- connector pairing & agents --------------------------------------
    def create_pairing_code(self, workspace_id: str, allowed_companies: list,
                            actor: str = "admin", ttl_minutes: int = 15) -> dict:
        """Mint a one-time pairing code. Plaintext is returned once only."""
        ttl_minutes = _require_int(ttl_minutes, "ttl_minutes", 1, 1440)
        if not isinstance(allowed_companies, list) or not allowed_companies:
            raise bad_request("allowed_companies must be a non-empty list.")
        companies = sorted({str(c).strip() for c in allowed_companies if str(c).strip()})
        if not companies:
            raise bad_request("allowed_companies must be a non-empty list.")
        code = new_pairing_code()
        expires = self._now() + timedelta(minutes=ttl_minutes)
        with self.db.transaction() as conn:
            workspace = conn.execute("SELECT status FROM workspaces WHERE id=?",
                                     (workspace_id,)).fetchone()
            if not workspace:
                raise not_found("Workspace")
            if workspace["status"] != "active":
                raise forbidden("Workspace is suspended; pairing is blocked.",
                                "workspace_suspended")
            for company in companies:
                known = conn.execute(
                    "SELECT 1 FROM workspace_companies WHERE workspace_id=? AND company_id=?",
                    (workspace_id, company)).fetchone()
                if not known:
                    raise forbidden(
                        f"Company {company} is not registered to this workspace.",
                        "company_not_in_workspace")
            conn.execute(
                "INSERT INTO pairing_codes (id,workspace_id,code_hash,"
                "allowed_companies_json,created_by,created_at,expires_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (new_id("pair"), workspace_id,
                 hash_secret(normalize_pairing_code(code)),
                 json.dumps(companies), actor, _iso(self._now()), _iso(expires)))
            self._audit(conn, "admin", actor, "connector.pairing_code_created",
                        workspace_id=workspace_id, target_type="connector",
                        details={"allowed_companies": companies,
                                 "expires_at": _iso(expires)})
        return {"pairing_code": code, "workspace_id": workspace_id,
                "allowed_companies": companies, "expires_at": _iso(expires)}

    def pairing_code_status(self, pairing_code: str,
                            workspace_id: str) -> dict:
        """Non-consuming status check (mobile pair screen). A code from
        another workspace is indistinguishable from an unknown code."""
        if not isinstance(pairing_code, str) or not pairing_code.strip():
            raise bad_request("pairing_code is required.")
        code_hash = hash_secret(normalize_pairing_code(pairing_code))
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM pairing_codes WHERE code_hash=? AND workspace_id=?",
                (code_hash, workspace_id)).fetchone()
        if not row:
            raise not_found("Pairing code")
        if row["used_at"]:
            status = "used"
        elif (_parse_ts(row["expires_at"]) or self._now()) <= self._now():
            status = "expired"
        else:
            status = "pairing"
        return {"status": status, "workspace_id": workspace_id,
                "allowed_companies": json.loads(row["allowed_companies_json"]),
                "expires_at": row["expires_at"],
                "used_by_agent_id": row["used_by_agent_id"]}

    def pair_agent(self, pairing_code: str, agent_name: str = "") -> dict:
        """Consume a pairing code once; return agent credentials once.

        The agent token and signing key in the response are the only copy
        the agent will ever get — the server stores only the token hash
        and recomputes the signing key from its master secret.
        """
        if not isinstance(pairing_code, str) or not pairing_code.strip():
            raise bad_request("pairing_code is required.")
        code_hash = hash_secret(normalize_pairing_code(pairing_code))
        agent_id, token = new_id("agt"), new_agent_token()
        now = self._now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM pairing_codes WHERE code_hash=?", (code_hash,)).fetchone()
            if not row:
                raise unauthorized("Pairing code is not recognised.")
            if row["used_at"]:
                raise conflict("Pairing code has already been used.",
                               "pairing_code_used")
            if _parse_ts(row["expires_at"]) <= now:
                raise PlatformError("pairing_code_expired",
                                    "Pairing code has expired; create a new one.",
                                    410)
            workspace = conn.execute("SELECT status FROM workspaces WHERE id=?",
                                     (row["workspace_id"],)).fetchone()
            if not workspace or workspace["status"] != "active":
                raise forbidden("Workspace is suspended.", "workspace_suspended")
            companies = json.loads(row["allowed_companies_json"])
            conn.execute(
                "UPDATE pairing_codes SET used_at=?, used_by_agent_id=? WHERE id=? AND used_at IS NULL",
                (_iso(now), agent_id, row["id"]))
            conn.execute(
                "INSERT INTO agents (id,workspace_id,name,token_hash,status,created_at,paired_at)"
                " VALUES (?,?,?,?,'active',?,?)",
                (agent_id, row["workspace_id"], str(agent_name or "")[:200],
                 hash_secret(token), _iso(now), _iso(now)))
            for company in companies:
                conn.execute(
                    "INSERT OR IGNORE INTO agent_companies (agent_id,company_id) VALUES (?,?)",
                    (agent_id, company))
            self._audit(conn, "agent", agent_id, "connector.paired",
                        workspace_id=row["workspace_id"], target_type="agent",
                        target_id=agent_id,
                        details={"allowed_companies": companies})
            workspace_id = row["workspace_id"]
        signing_key = derive_agent_signing_key(self._signing_secret, agent_id)
        # Auto-sync masters on pair (critic R3): review must match real
        # Tally ledgers without the user hunting for a Sync button.
        # Free, deduped against a pending sync, skipped when the cache
        # is under 24h old. A sync failure must never fail pairing.
        masters_sync = []
        for company in companies:
            try:
                masters_sync.append(
                    self._auto_masters_sync(workspace_id, company,
                                            agent_id))
            except Exception:
                masters_sync.append({"company_id": company,
                                     "status": "not_queued"})
        return {"agent_id": agent_id, "agent_token": token,
                "signing_key_hex": signing_key.hex(),
                "workspace_id": workspace_id, "allowed_companies": companies,
                "masters_sync": masters_sync,
                "heartbeat_interval_seconds": self.heartbeat_interval_seconds,
                "poll_interval_seconds": self.poll_interval_seconds}

    def _auto_masters_sync(self, workspace_id: str, company_id: str,
                           agent_id: str) -> dict:
        cache = self.get_masters_cache(workspace_id, company_id)
        if cache.get("pending_sync"):
            return {"company_id": company_id, "status": "already_queued"}
        synced_at = _parse_ts(cache.get("synced_at"))
        if synced_at and (self._now() - synced_at) < timedelta(hours=24):
            return {"company_id": company_id, "status": "fresh",
                    "count": cache.get("count", 0)}
        job = self.enqueue_job(
            workspace_id, company_id, "tally.masters",
            {"company_id": company_id, "auto_sync": True},
            idempotency_key=(f"masters-auto:{company_id}:"
                             f"{secrets.token_hex(6)}")[:200],
            target_agent_id=agent_id)
        return {"company_id": company_id, "status": "queued",
                "job_id": job["id"]}

    def _authenticate_agent_in(self, conn, token) -> dict:
        if not isinstance(token, str) or not token.strip():
            raise unauthorized("Agent token required.")
        row = conn.execute("SELECT * FROM agents WHERE token_hash=?",
                           (hash_secret(token.strip()),)).fetchone()
        if not row:
            raise unauthorized("Agent token is not recognised.")
        agent = dict(row)
        if agent["status"] != "active":
            raise forbidden("This connector agent is not active.", "agent_inactive")
        workspace = conn.execute("SELECT status FROM workspaces WHERE id=?",
                                 (agent["workspace_id"],)).fetchone()
        if not workspace or workspace["status"] != "active":
            raise forbidden("Workspace is suspended.", "workspace_suspended")
        agent["allowed_companies"] = [r["company_id"] for r in conn.execute(
            "SELECT company_id FROM agent_companies WHERE agent_id=? ORDER BY company_id",
            (agent["id"],)).fetchall()]
        return agent

    def authenticate_agent(self, token: str) -> dict:
        with self.db.read() as conn:
            agent = self._authenticate_agent_in(conn, token)
        agent.pop("token_hash", None)
        return agent

    def heartbeat(self, token: str, meta: dict | None = None) -> dict:
        meta = meta or {}
        if not isinstance(meta, dict) or _json_size(meta) > 8192:
            raise bad_request("meta must be a small JSON object.")
        self.expire_stale_jobs()
        with self.db.transaction() as conn:
            agent = self._authenticate_agent_in(conn, token)
            conn.execute(
                "UPDATE agents SET last_heartbeat_at=?, heartbeat_meta_json=? WHERE id=?",
                (_iso(self._now()), json.dumps(sanitize_for_audit(meta)), agent["id"]))
            queued = conn.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE workspace_id=? AND status='queued'"
                " AND (target_agent_id IS NULL OR target_agent_id=?)",
                (agent["workspace_id"], agent["id"])).fetchone()["n"]
        return {"agent_id": agent["id"], "workspace_id": agent["workspace_id"],
                "server_time": _iso(self._now()), "queued_jobs": int(queued),
                "allowed_companies": agent["allowed_companies"],
                "heartbeat_interval_seconds": self.heartbeat_interval_seconds,
                "poll_interval_seconds": self.poll_interval_seconds}

    def list_agents(self, workspace_id: str) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT * FROM agents WHERE workspace_id=? ORDER BY created_at",
                (workspace_id,)).fetchall()
            out = []
            for row in rows:
                agent = dict(row)
                agent.pop("token_hash", None)
                agent["allowed_companies"] = [r["company_id"] for r in conn.execute(
                    "SELECT company_id FROM agent_companies WHERE agent_id=? ORDER BY company_id",
                    (agent["id"],)).fetchall()]
                seen = _parse_ts(agent.get("last_heartbeat_at"))
                agent["online"] = bool(
                    agent.get("status") == "active" and seen
                    and (self._now() - seen).total_seconds() < 120)
                out.append(agent)
        return out

    def set_agent_status(self, agent_id: str, status: str, actor: str = "admin") -> dict:
        if status not in ("active", "suspended", "revoked"):
            raise bad_request("status must be active, suspended or revoked.")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT workspace_id FROM agents WHERE id=?",
                               (agent_id,)).fetchone()
            if not row:
                raise not_found("Agent")
            conn.execute("UPDATE agents SET status=? WHERE id=?", (status, agent_id))
            self._audit(conn, "admin", actor, f"connector.agent_{status}",
                        workspace_id=row["workspace_id"], target_type="agent",
                        target_id=agent_id)
        return {"agent_id": agent_id, "status": status}

    def set_agent_companies(self, agent_id: str, companies: list,
                            actor: str = "admin") -> dict:
        """Replace an agent's company ACL; companies must belong to its workspace."""
        if not isinstance(companies, list):
            raise bad_request("companies must be a list.")
        companies = sorted({str(c).strip() for c in companies if str(c).strip()})
        with self.db.transaction() as conn:
            agent = conn.execute("SELECT workspace_id FROM agents WHERE id=?",
                                 (agent_id,)).fetchone()
            if not agent:
                raise not_found("Agent")
            for company in companies:
                known = conn.execute(
                    "SELECT 1 FROM workspace_companies WHERE workspace_id=? AND company_id=?",
                    (agent["workspace_id"], company)).fetchone()
                if not known:
                    raise forbidden(
                        f"Company {company} is not registered to this workspace.",
                        "company_not_in_workspace")
            conn.execute("DELETE FROM agent_companies WHERE agent_id=?", (agent_id,))
            for company in companies:
                conn.execute(
                    "INSERT INTO agent_companies (agent_id,company_id) VALUES (?,?)",
                    (agent_id, company))
            self._audit(conn, "admin", actor, "connector.agent_companies_set",
                        workspace_id=agent["workspace_id"], target_type="agent",
                        target_id=agent_id, details={"companies": companies})
        return {"agent_id": agent_id, "allowed_companies": companies}

    # -- job queue --------------------------------------------------------
    def enqueue_job(self, workspace_id: str, company_id: str, job_type: str,
                    payload: dict, idempotency_key: str,
                    target_agent_id: str | None = None, max_attempts: int = 3,
                    user_id: str | None = None,
                    charge_key: str | None = None,
                    credits_charged: int = 0) -> dict:
        """Enqueue a signed job. Billing hold: a member-enqueued
        ``tally.post_voucher`` job is charged 1 credit here (the only
        credit charge in the product — parsing is included; never
        member-priced); internal callers that already charged pass
        ``charge_key``/``credits_charged``. The hold is stored
        server-side on the job row — not in the signed payload — and
        auto-refunded if the job fails, is cancelled, or sits queued
        past ``QUEUE_TTL_HOURS`` and expires. Other job types (masters
        sync, ping) are free."""
        company_id = _require_str(company_id, "company_id", 200)
        job_type = _require_str(job_type, "job_type", 64).lower()
        if not _JOB_TYPE_RE.match(job_type):
            raise bad_request("job_type must be a simple dotted identifier.")
        idempotency_key = _require_str(idempotency_key, "idempotency_key", 200)
        max_attempts = _require_int(max_attempts, "max_attempts", 1, 10)
        if not isinstance(payload, dict):
            raise bad_request("payload must be a JSON object.")
        if _json_size(payload) > MAX_PAYLOAD_BYTES:
            raise bad_request("payload is too large.")
        payload_hash = payload_fingerprint(
            {"company_id": company_id, "job_type": job_type, "payload": payload})
        # Replay of an existing job never charges again.
        with self.db.read() as conn:
            prior = conn.execute(
                "SELECT * FROM jobs WHERE workspace_id=?"
                " AND idempotency_key=?",
                (workspace_id, idempotency_key)).fetchone()
        if prior:
            if prior["payload_hash"] != payload_hash:
                raise conflict(
                    "idempotency_key was already used for a different job.",
                    "idempotency_conflict")
            # Still enforce membership/company access on replay.
            self.require_access(workspace_id, user_id, 0, company_id,
                                write=True)
            return {**self._job_view(prior), "replayed": True}
        auto_charged = False
        if (user_id and not charge_key
                and job_type == "tally.post_voucher"):
            charge_key = f"job:{idempotency_key}"[:200]
            credits_charged = 1
            self.charge_usage(
                workspace_id, "push", quantity=1, credits=1,
                idempotency_key=charge_key, user_id=user_id,
                company_id=company_id)
            auto_charged = True
        try:
            return self._enqueue_job_txn(
                workspace_id, company_id, job_type, payload, payload_hash,
                idempotency_key, target_agent_id, max_attempts, user_id,
                charge_key, credits_charged)
        except BaseException:
            if auto_charged:
                try:
                    self.refund_usage(workspace_id, charge_key, 1,
                                      "job could not be queued")
                except Exception:
                    pass
            raise

    def _enqueue_job_txn(self, workspace_id, company_id, job_type, payload,
                         payload_hash, idempotency_key, target_agent_id,
                         max_attempts, user_id, charge_key,
                         credits_charged) -> dict:
        with self.db.transaction() as conn:
            self._require_access_in(conn, workspace_id, user_id, 0, company_id,
                                    write=True)
            if target_agent_id:
                agent = conn.execute(
                    "SELECT workspace_id, status FROM agents WHERE id=?",
                    (target_agent_id,)).fetchone()
                if not agent or agent["workspace_id"] != workspace_id:
                    raise not_found("Target agent")
                allowed = conn.execute(
                    "SELECT 1 FROM agent_companies WHERE agent_id=? AND company_id=?",
                    (target_agent_id, company_id)).fetchone()
                if not allowed:
                    raise forbidden(
                        "Target agent is not authorised for this company.",
                        "company_not_in_agent_acl")
            existing = conn.execute(
                "SELECT * FROM jobs WHERE workspace_id=? AND idempotency_key=?",
                (workspace_id, idempotency_key)).fetchone()
            if existing:
                if existing["payload_hash"] != payload_hash:
                    raise conflict(
                        "idempotency_key was already used for a different job.",
                        "idempotency_conflict")
                return {**self._job_view(existing), "replayed": True}
            job_id, now = new_id("job"), _iso(self._now())
            queue_expires = _iso(self._now()
                                 + timedelta(hours=QUEUE_TTL_HOURS))
            conn.execute(
                "INSERT INTO jobs (id,workspace_id,target_agent_id,company_id,job_type,"
                "payload_json,payload_hash,idempotency_key,status,max_attempts,"
                "available_at,created_at,updated_at,charge_key,credits_charged,"
                "queue_expires_at)"
                " VALUES (?,?,?,?,?,?,?,?,'queued',?,?,?,?,?,?,?)",
                (job_id, workspace_id, target_agent_id, company_id, job_type,
                 json.dumps(payload), payload_hash, idempotency_key,
                 max_attempts, now, now, now, charge_key,
                 int(credits_charged or 0), queue_expires))
            self._audit(conn, "user" if user_id else "system",
                        user_id or "system", "job.enqueued",
                        workspace_id=workspace_id, target_type="job",
                        target_id=job_id,
                        details={"company_id": company_id, "job_type": job_type})
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return {**self._job_view(row), "replayed": False}

    @staticmethod
    def _job_view(row) -> dict:
        job = dict(row)
        job["payload"] = json.loads(job.pop("payload_json"))
        result_json = job.pop("result_json", None)
        job["result"] = json.loads(result_json) if result_json else None
        job.pop("claim_nonce", None)
        return job

    def get_job(self, workspace_id: str, job_id: str) -> dict:
        self.expire_stale_jobs(workspace_id)
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE id=? AND workspace_id=?",
                (job_id, workspace_id)).fetchone()
        if not row:
            raise not_found("Job")
        return self._job_view(row)

    def list_jobs(self, workspace_id: str, status: str | None = None,
                  limit: int = 100) -> list[dict]:
        limit = _require_int(limit, "limit", 1, 1000)
        self.expire_stale_jobs(workspace_id)
        with self.db.read() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE workspace_id=? AND status=?"
                    " ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, status, limit)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE workspace_id=?"
                    " ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, limit)).fetchall()
        return [self._job_view(r) for r in rows]

    def expire_stale_jobs(self, workspace_id: str | None = None) -> dict:
        """Expire queued jobs past their queue TTL and refund holds.

        A connector PC left off must not strand credits forever: a job
        still ``queued`` ``QUEUE_TTL_HOURS`` after enqueue becomes
        ``expired`` and its credit hold is auto-refunded. Claimed jobs
        are untouched here (lease/dead-letter logic owns them, so a
        voucher mid-post is never refunded under the agent). Swept
        lazily on list/get/claim/cancel/heartbeat paths.
        """
        now = self._now()
        cutoff = _iso(now - timedelta(hours=QUEUE_TTL_HOURS))
        with self.db.transaction() as conn:
            sql = ("SELECT * FROM jobs WHERE status='queued' AND"
                   " ((queue_expires_at IS NOT NULL"
                   "   AND queue_expires_at<=?)"
                   "  OR (queue_expires_at IS NULL AND created_at<=?))")
            params: list = [_iso(now), cutoff]
            if workspace_id:
                sql += " AND workspace_id=?"
                params.append(workspace_id)
            rows = conn.execute(sql, params).fetchall()
            for row in rows:
                conn.execute(
                    "UPDATE jobs SET status='expired',"
                    " error=?, updated_at=? WHERE id=?"
                    " AND status='queued'",
                    (f"Queued for over {QUEUE_TTL_HOURS} hours without"
                     " the connector claiming it, so it expired and"
                     " its credit was refunded. Re-post when the"
                     " connector is online.", _iso(now), row["id"]))
                self._refund_job_in(
                    conn, row, "queued job expired before posting")
                self._audit(conn, "system", "system", "job.expired",
                            workspace_id=row["workspace_id"],
                            target_type="job", target_id=row["id"],
                            details={"job_type": row["job_type"],
                                     "company_id": row["company_id"]})
        return {"expired": len(rows)}

    def cancel_job(self, workspace_id: str, job_id: str,
                   user_id: str) -> dict:
        """Cancel a queued job and refund its credit hold.

        Only ``queued`` jobs can be cancelled — a claimed job may
        already be posting in Tally, so cancelling it could refund a
        voucher that lands. Idempotent for an already-cancelled job.
        """
        member = self.require_member(workspace_id, user_id)
        if member.get("member_role") == "viewer":
            raise forbidden("Viewers cannot cancel queued jobs.",
                            "viewer_read_only")
        self.expire_stale_jobs(workspace_id)
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE id=? AND workspace_id=?",
                (job_id, workspace_id)).fetchone()
            if not row:
                raise not_found("Job")
            if row["status"] == "cancelled":
                return {**self._job_view(row), "replayed": True,
                        "credit_balance": self._balance_in(
                            conn, workspace_id)}
            if row["status"] != "queued":
                raise conflict(
                    f"This job is {row['status']} and can no longer be"
                    " cancelled"
                    + (" — it may already be posting in Tally."
                       if row["status"] == "claimed" else "."),
                    "job_not_cancellable")
            conn.execute(
                "UPDATE jobs SET status='cancelled',"
                " error='Cancelled before posting; credit refunded.',"
                " updated_at=? WHERE id=? AND status='queued'",
                (_iso(self._now()), job_id))
            self._refund_job_in(conn, row, "queued job cancelled")
            self._audit(conn, "user", user_id, "job.cancelled",
                        workspace_id=workspace_id, target_type="job",
                        target_id=job_id,
                        details={"job_type": row["job_type"],
                                 "company_id": row["company_id"]})
            fresh = conn.execute("SELECT * FROM jobs WHERE id=?",
                                 (job_id,)).fetchone()
            return {**self._job_view(fresh), "replayed": False,
                    "credit_balance": self._balance_in(conn, workspace_id)}

    # -- Tally masters cache (connector-synced) -------------------------
    def request_masters_sync(self, workspace_id: str, company_id: str,
                             user_id: str) -> dict:
        """Enqueue a free ``tally.masters`` sync job for the connector.

        Deduped: if a sync for this company is already queued/claimed,
        that job is returned instead of stacking another. The result
        lands in ``masters_cache`` on completion (see complete_job),
        so review matches against real Tally ledgers even while the
        connector PC is off.
        """
        company_id = _require_str(company_id, "company_id", 200)
        self.require_access(workspace_id, user_id, 0, company_id,
                            write=True)
        self.expire_stale_jobs(workspace_id)
        with self.db.read() as conn:
            live = conn.execute(
                "SELECT * FROM jobs WHERE workspace_id=?"
                " AND company_id=? AND job_type='tally.masters'"
                " AND status IN ('queued','claimed')"
                " ORDER BY created_at DESC LIMIT 1",
                (workspace_id, company_id)).fetchone()
        cache = self.get_masters_cache(workspace_id, company_id)
        if live:
            return {"job": self._job_view(live), "deduped": True,
                    "masters": cache,
                    "message": "A masters sync is already queued for "
                               "this company."}
        job = self.enqueue_job(
            workspace_id, company_id, "tally.masters",
            {"company_id": company_id},
            idempotency_key=(f"masters-sync:{company_id}:"
                             f"{secrets.token_hex(6)}")[:200],
            user_id=user_id)
        return {"job": job, "deduped": False, "masters": cache,
                "message": "Masters sync queued — the connector will "
                           "fetch ledger names from TallyPrime. No "
                           "credits are charged for syncing."}

    def get_masters_cache(self, workspace_id: str,
                          company_id: str) -> dict:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM masters_cache WHERE workspace_id=?"
                " AND company_id=?",
                (workspace_id, company_id)).fetchone()
            pending = conn.execute(
                "SELECT 1 FROM jobs WHERE workspace_id=? AND company_id=?"
                " AND job_type='tally.masters'"
                " AND status IN ('queued','claimed') LIMIT 1",
                (workspace_id, company_id)).fetchone()
        if not row:
            return {"workspace_id": workspace_id,
                    "company_id": company_id, "masters": [],
                    "count": 0, "synced_at": None,
                    "source_job_id": None, "stale": True,
                    "pending_sync": bool(pending)}
        masters = json.loads(row["masters_json"] or "[]")
        synced_at = _parse_ts(row["synced_at"])
        stale = not synced_at or \
            (self._now() - synced_at) >= timedelta(hours=24)
        return {"workspace_id": workspace_id, "company_id": company_id,
                "masters": masters, "count": len(masters),
                "synced_at": row["synced_at"],
                "source_job_id": row["source_job_id"],
                "stale": stale, "pending_sync": bool(pending)}

    def list_masters_cache(self, workspace_id: str) -> list[dict]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT company_id FROM masters_cache"
                " WHERE workspace_id=?"
                " UNION SELECT company_id FROM jobs"
                " WHERE workspace_id=? AND job_type='tally.masters'"
                " AND status IN ('queued','claimed')"
                " ORDER BY company_id",
                (workspace_id, workspace_id)).fetchall()
        return [self.get_masters_cache(workspace_id, r["company_id"])
                for r in rows]

    def _cache_masters_in(self, conn, row, result) -> None:
        """Store a completed tally.masters result (in-txn)."""
        raw = result.get("masters") if isinstance(result, dict) else None
        if not isinstance(raw, list):
            return
        masters = sorted({str(m).strip()[:200] for m in raw
                          if str(m).strip()})[:5000]
        conn.execute(
            "INSERT INTO masters_cache (workspace_id,company_id,"
            "masters_json,masters_count,source_job_id,synced_at)"
            " VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(workspace_id,company_id) DO UPDATE SET"
            " masters_json=excluded.masters_json,"
            " masters_count=excluded.masters_count,"
            " source_job_id=excluded.source_job_id,"
            " synced_at=excluded.synced_at",
            (row["workspace_id"], row["company_id"],
             json.dumps(masters), len(masters), row["id"],
             _iso(self._now())))
        self._audit(conn, "agent", row["claimed_by"] or "agent",
                    "masters.synced", workspace_id=row["workspace_id"],
                    target_type="company", target_id=row["company_id"],
                    details={"masters_count": len(masters)})

    def claim_job(self, token: str, lease_seconds: int = 120) -> dict | None:
        """Atomically claim the oldest eligible job for this agent.

        Eligible = queued and due, or claimed with an expired lease
        (previous agent died mid-job), targeted at this agent or
        untargeted, and for a company in this agent's ACL. Returns a
        signed envelope, or ``None`` when there is nothing to do.
        """
        lease_seconds = _require_int(lease_seconds, "lease_seconds", 10, 3600)
        self.expire_stale_jobs()
        now = self._now()
        with self.db.transaction() as conn:
            agent = self._authenticate_agent_in(conn, token)
            # Dead-letter jobs whose lease expired on their final attempt.
            dead = conn.execute(
                "SELECT id, charge_key, credits_charged FROM jobs"
                " WHERE workspace_id=? AND status='claimed'"
                " AND lease_expires_at<=? AND attempts>=max_attempts",
                (agent["workspace_id"], _iso(now))).fetchall()
            conn.execute(
                "UPDATE jobs SET status='failed', error='Lease expired on final attempt.',"
                " updated_at=? WHERE workspace_id=? AND status='claimed'"
                " AND lease_expires_at<=? AND attempts>=max_attempts",
                (_iso(now), agent["workspace_id"], _iso(now)))
            for row in dead:
                self._refund_job_in(conn, row, "connector job expired")
            companies = agent["allowed_companies"]
            if not companies:
                return None
            placeholders = ",".join("?" for _ in companies)
            row = conn.execute(
                "SELECT * FROM jobs WHERE workspace_id=?"
                " AND (target_agent_id IS NULL OR target_agent_id=?)"
                f" AND company_id IN ({placeholders})"
                " AND ((status='queued' AND available_at<=?)"
                "      OR (status='claimed' AND lease_expires_at<=?"
                "          AND attempts<max_attempts))"
                # User postings first; an auto masters sync queued on
                # pairing must never delay a voucher the user is
                # waiting on. Sync runs when the queue is otherwise idle.
                " ORDER BY CASE job_type WHEN 'tally.post_voucher' THEN 0"
                " WHEN 'tally.masters' THEN 2 ELSE 1 END,"
                " created_at LIMIT 1",
                (agent["workspace_id"], agent["id"], *companies,
                 _iso(now), _iso(now))).fetchone()
            if not row:
                return None
            lease_expires = now + timedelta(seconds=lease_seconds)
            claim_nonce = secrets.token_hex(16)
            updated = conn.execute(
                "UPDATE jobs SET status='claimed', claimed_by=?, claimed_at=?,"
                " lease_expires_at=?, claim_nonce=?, attempts=attempts+1,"
                " updated_at=? WHERE id=? AND (status='queued'"
                " OR (status='claimed' AND lease_expires_at<=?))",
                (agent["id"], _iso(now), _iso(lease_expires), claim_nonce,
                 _iso(now), row["id"], _iso(now)))
            if updated.rowcount != 1:  # lost a race with another process
                return None
            fresh = conn.execute("SELECT * FROM jobs WHERE id=?",
                                 (row["id"],)).fetchone()
            envelope = {
                "job_id": fresh["id"],
                "workspace_id": fresh["workspace_id"],
                "company_id": fresh["company_id"],
                "job_type": fresh["job_type"],
                "payload": json.loads(fresh["payload_json"]),
                "idempotency_key": fresh["idempotency_key"],
                "attempt": fresh["attempts"],
                "nonce": claim_nonce,
                "issued_at": _iso(now),
                "lease_expires_at": _iso(lease_expires),
            }
            self._audit(conn, "agent", agent["id"], "job.claimed",
                        workspace_id=agent["workspace_id"], target_type="job",
                        target_id=fresh["id"],
                        details={"attempt": fresh["attempts"],
                                 "company_id": fresh["company_id"]})
        signing_key = derive_agent_signing_key(self._signing_secret, agent["id"])
        return {"envelope": envelope,
                "signature": sign_envelope(envelope, signing_key)}

    def _agent_job_in(self, conn, token, job_id):
        agent = self._authenticate_agent_in(conn, token)
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND workspace_id=?",
                           (job_id, agent["workspace_id"])).fetchone()
        if not row:
            raise not_found("Job")
        return agent, row

    def _refund_job_in(self, conn, row, reason) -> None:
        """Auto-refund a dead-lettered job's billing hold (in-txn)."""
        try:
            charge_key = row["charge_key"]
            credits = int(row["credits_charged"] or 0)
        except Exception:
            return
        if not charge_key or credits <= 0:
            return
        workspace_id = row["workspace_id"] if "workspace_id" in row.keys() else None
        if not workspace_id:
            found = conn.execute(
                "SELECT workspace_id FROM jobs WHERE id=?",
                (row["id"],)).fetchone()
            workspace_id = found["workspace_id"] if found else None
        if not workspace_id:
            return
        charges = self._ledger_key_count_in(
            conn, workspace_id, f"usage:{charge_key}")
        refunds = self._ledger_key_count_in(
            conn, workspace_id, f"refund:{charge_key}")
        if charges <= refunds:
            return
        key = (f"refund:{charge_key}" if refunds == 0
               else f"refund:{charge_key}:r{refunds}")
        txn_id = self._post_ledger(
            conn, workspace_id, "refund", credits, key,
            f"Auto-refund: {user_safe_error(reason)[:200]}", "system",
            "system:refund")
        self._audit(conn, "system", "system", "usage.refunded",
                    workspace_id=workspace_id, target_type="job",
                    target_id=row["id"],
                    details={"credits_refunded": credits,
                             "charge_key": charge_key,
                             "reason": user_safe_error(reason)[:200]})

    def complete_job(self, token: str, job_id: str, result: dict) -> dict:
        if not isinstance(result, dict):
            raise bad_request("result must be a JSON object.")
        if _json_size(result) > MAX_RESULT_BYTES:
            raise bad_request("result is too large.")
        result_hash = payload_fingerprint(result)
        with self.db.transaction() as conn:
            agent, row = self._agent_job_in(conn, token, job_id)
            if row["status"] == "completed":
                # Idempotent replay of the acknowledgement is fine;
                # a different result for a finished job is not.
                if row["result_hash"] == result_hash and row["claimed_by"] == agent["id"]:
                    return {**self._job_view(row), "replayed": True}
                raise conflict("Job already completed with a different result.",
                               "job_already_completed")
            if row["status"] != "claimed" or row["claimed_by"] != agent["id"]:
                raise conflict("Job is not claimed by this agent.",
                               "job_not_claimed_by_agent")
            # A late ack from the original claimant is accepted while the
            # job is still claimed by them: rejecting it would invite a
            # reclaim + duplicate execution. Once another agent reclaims,
            # claimed_by changes and this path conflicts above.
            now = _iso(self._now())
            conn.execute(
                "UPDATE jobs SET status='completed', result_json=?, result_hash=?,"
                " completed_at=?, lease_expires_at=NULL, updated_at=? WHERE id=?",
                (json.dumps(result), result_hash, now, now, job_id))
            if row["job_type"] == "tally.masters":
                self._cache_masters_in(conn, row, result)
            self._audit(conn, "agent", agent["id"], "job.completed",
                        workspace_id=agent["workspace_id"], target_type="job",
                        target_id=job_id,
                        details={"company_id": row["company_id"]})
            fresh = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return {**self._job_view(fresh), "replayed": False}

    def fail_job(self, token: str, job_id: str, error: str,
                 retryable: bool = True,
                 backoff_seconds: int | None = None) -> dict:
        # User-safe copy only: no URLs/IPs/ports/XML jargon in the job
        # error the user (and the refund memo) will read.
        error = user_safe_error(error)
        if backoff_seconds is not None:
            backoff_seconds = _require_int(
                backoff_seconds, "backoff_seconds", 0, 3600)
        with self.db.transaction() as conn:
            agent, row = self._agent_job_in(conn, token, job_id)
            if row["status"] in ("completed", "failed",
                                 "cancelled", "expired"):
                return {**self._job_view(row), "replayed": True}
            if row["status"] != "claimed" or row["claimed_by"] != agent["id"]:
                raise conflict("Job is not claimed by this agent.",
                               "job_not_claimed_by_agent")
            now = self._now()
            if retryable and row["attempts"] < row["max_attempts"]:
                # Fast, bounded retry (critic R3: a closed Tally held
                # the credit ~64s over 30s backoffs). Default 5s then
                # 10s, so failure + refund lands in ~15-20s; the stored
                # message tells the user it is retrying and that the
                # credit is refunded if it still fails.
                delay = backoff_seconds if backoff_seconds is not None \
                    else min(5 * max(1, int(row["attempts"])), 15)
                available = now + timedelta(seconds=delay)
                retry_note = (
                    f" Retrying automatically in {delay} seconds "
                    f"(attempt {row['attempts']} of "
                    f"{row['max_attempts']} used); the credit stays "
                    "held meanwhile and is refunded if posting still "
                    "fails.")
                conn.execute(
                    "UPDATE jobs SET status='queued', error=?, available_at=?,"
                    " claimed_by=NULL, lease_expires_at=NULL, updated_at=? WHERE id=?",
                    (error + retry_note, _iso(available), _iso(now), job_id))
                action = "job.requeued"
            else:
                if int(row["credits_charged"] or 0) > 0 and \
                        "refund" not in error.lower():
                    error += " Credit auto-refunded."
                conn.execute(
                    "UPDATE jobs SET status='failed', error=?,"
                    " lease_expires_at=NULL, updated_at=? WHERE id=?",
                    (error, _iso(now), job_id))
                # Charge only on success: dead-letter auto-refunds.
                self._refund_job_in(conn, row, error)
                action = "job.failed"
            self._audit(conn, "agent", agent["id"], action,
                        workspace_id=agent["workspace_id"], target_type="job",
                        target_id=job_id, details={"error": error})
            fresh = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return {**self._job_view(fresh), "replayed": False}
