"""Outbound mail for verification / password-reset links.

Honest delivery model — this module never pretends an email was sent:

* ``PLATFORM_MAIL_MODE=smtp`` (or ``SMTP_HOST`` set): sends via SMTP and
  reports ``email_sent=True`` only when the SMTP server accepts it.
* ``PLATFORM_MAIL_MODE=dev_sink`` (default when no SMTP is configured):
  writes the message to a local ``0600`` ``.eml`` file in the mail sink
  directory and reports ``email_sent=False``. This is a development
  sink, not delivery — the operator reads the link from the file.
  The user-facing ``detail`` never mentions the sink or provider.
* ``PLATFORM_MAIL_MODE=none``: stores nothing, sends nothing, reports
  ``email_sent=False`` / ``delivery="not_configured"``.

Set ``PLATFORM_DEV_MAIL_PREVIEW=1`` (development only) to also return
the link in the API response so a local developer can click it without
opening the sink file. Never enable that on a hosted deployment: anyone
who can request a reset for an email would receive the reset link.
"""
from __future__ import annotations

import os
import re
import secrets
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


class Mailer:
    """SMTP when configured, otherwise an explicit development sink."""

    def __init__(self, sink_dir: str | None = None, mode: str | None = None):
        self.sink_dir = sink_dir or os.environ.get("PLATFORM_MAIL_SINK_DIR") or ""
        configured = (mode or os.environ.get("PLATFORM_MAIL_MODE") or "").strip().lower()
        if configured in ("smtp", "dev_sink", "none"):
            self.mode = configured
        elif os.environ.get("SMTP_HOST", "").strip():
            self.mode = "smtp"
        else:
            self.mode = "dev_sink"
        self.preview_enabled = _env_flag("PLATFORM_DEV_MAIL_PREVIEW")

    def status(self) -> dict:
        """Operator-facing status; never includes credentials."""
        return {"mode": self.mode,
                "configured": self.mode == "smtp"
                and bool(os.environ.get("SMTP_HOST", "").strip()),
                "host_set": bool(os.environ.get("SMTP_HOST", "").strip()),
                "from_set": bool(os.environ.get("SMTP_FROM", "").strip()),
                "preview_enabled": self.preview_enabled,
                "note": ("SMTP configured; verification/reset mail "
                         "is delivered for real."
                         if self.mode == "smtp" else
                         "No SMTP configured: mail goes to a "
                         "development sink and NO email is sent. "
                         "Configure SMTP before hosting real users.")}

    @property
    def delivery_label(self) -> str:
        return {"smtp": "smtp", "dev_sink": "dev_sink",
                "none": "not_configured"}[self.mode]

    def send(self, to: str, subject: str, body: str) -> dict:
        """Attempt delivery; return an honest delivery report.

        ``email_sent`` is True only on SMTP acceptance. The sink path is
        returned for the operator; callers must not show it to end users
        on a hosted deployment (the HTTP layer only surfaces a preview
        link when PLATFORM_DEV_MAIL_PREVIEW=1).
        """
        if self.mode == "smtp":
            return self._send_smtp(to, subject, body)
        if self.mode == "none":
            return {"delivery": "not_configured", "email_sent": False,
                    "detail": "No email was sent just now. You can still "
                              "sign in; try resending later or contact "
                              "support if it keeps happening."}
        return self._write_sink(to, subject, body)

    # -- SMTP ------------------------------------------------------------
    def _send_smtp(self, to: str, subject: str, body: str) -> dict:
        host = os.environ.get("SMTP_HOST", "").strip()
        if not host:
            return {"delivery": "not_configured", "email_sent": False,
                    "detail": "No email was sent just now. You can still "
                              "sign in; try resending later or contact "
                              "support if it keeps happening."}
        try:
            port = int(os.environ.get("SMTP_PORT") or "587")
        except ValueError:
            return {"delivery": "smtp_failed", "email_sent": False,
                    "detail": "No email was sent just now. You can still sign in; try resending later or contact support if it keeps happening."}
        sender = (os.environ.get("SMTP_FROM") or
                  os.environ.get("SMTP_USER") or "no-reply@localhost").strip()
        message = EmailMessage()
        message["From"] = sender
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        try:
            if _env_flag("SMTP_SSL"):
                server = smtplib.SMTP_SSL(
                    host, port, timeout=15,
                    context=ssl.create_default_context())
            else:
                server = smtplib.SMTP(host, port, timeout=15)
            with server:
                # STARTTLS by default on submission ports; plaintext
                # only with the explicit SMTP_ALLOW_PLAINTEXT=1 opt-in
                # (local relay). Credentials are never sent in clear
                # text by accident.
                tls = _env_flag("SMTP_SSL")
                if not tls and not _env_flag("SMTP_ALLOW_PLAINTEXT"):
                    if _env_flag("SMTP_TLS") or port in (587, 2587):
                        server.starttls(
                            context=ssl.create_default_context())
                        tls = True
                user = os.environ.get("SMTP_USER", "").strip()
                if user and not tls \
                        and not _env_flag("SMTP_ALLOW_PLAINTEXT"):
                    return {"delivery": "smtp_failed",
                            "email_sent": False,
                            "detail": "No email was sent just now. "
                                      "You can still sign in; try "
                                      "resending later or contact "
                                      "support if it keeps happening."}
                if user:
                    server.login(user, os.environ.get("SMTP_PASSWORD", ""))
                server.send_message(message)
        except Exception:
            # Never leak SMTP internals/credentials to the caller.
            return {"delivery": "smtp_failed", "email_sent": False,
                    "detail": "No email was sent just now. You can still "
                              "sign in; try resending later or contact "
                              "support if it keeps happening."}
        return {"delivery": "smtp", "email_sent": True,
                "detail": "Email sent."}

    # -- development sink --------------------------------------------------
    def _write_sink(self, to: str, subject: str, body: str) -> dict:
        sink = Path(self.sink_dir) if self.sink_dir else (Path("/data/mail-sink") if os.environ.get("TALLYBRIDGE_HOSTED") else Path(".platform") / "mail-sink")
        try:
            sink.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(sink, 0o700)
            except OSError:
                pass
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            safe_to = re.sub(r"[^A-Za-z0-9._-]", "_", to)[:80]
            name = f"{stamp}-{safe_to}-{secrets.token_hex(4)}.eml"
            path = sink / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"To: {to}\nSubject: {subject}\n"
                         f"X-Bridge-Delivery: dev-sink (not sent)\n\n{body}\n")
        except OSError:
            return {"delivery": "dev_sink_failed", "email_sent": False,
                    "detail": "No email was sent just now. You can still "
                              "sign in; try resending later or contact "
                              "support if it keeps happening."}
        return {"delivery": "dev_sink", "email_sent": False,
                "sink_file": name,
                "detail": "No email was sent just now. You can still "
                          "sign in; try resending later or contact "
                          "support if it keeps happening."}
