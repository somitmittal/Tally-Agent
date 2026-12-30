"""Hashing, signing and secret-generation helpers (stdlib only).

Plaintext pairing codes and agent tokens are shown exactly once, to the
caller that created them. Only SHA-256 hashes are stored. Job envelopes are
HMAC-SHA256 signed over canonical JSON so the local connector agent can
verify that a job really came from the control plane and was not tampered
with in transit or replayed under a different company.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import string

# Unambiguous alphabet for human-typed pairing codes (no 0/O, 1/I/L).
_CODE_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits
                         if c not in "01IOL")


def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_secret(secret_value: str) -> str:
    """Hash a high-entropy token/code for storage. Never store plaintext."""
    return sha256_hex(secret_value.strip())


def verify_secret(secret_value: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(secret_value), stored_hash or "")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


def new_agent_token() -> str:
    return "agt_" + secrets.token_urlsafe(32)


def new_pairing_code() -> str:
    groups = ["".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))
              for _ in range(3)]
    return "-".join(groups)


def normalize_pairing_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def derive_agent_signing_key(server_signing_secret: str, agent_id: str) -> bytes:
    """Per-agent HMAC key derived from the server master secret.

    The server never stores the per-agent key; it recomputes it. The agent
    receives it once at pairing (over TLS) and stores it in its 0600 state
    file. Rotating the server master secret invalidates outstanding job
    signatures, which is the intended kill switch.
    """
    if not server_signing_secret:
        raise ValueError("server signing secret is required")
    return hmac.new(server_signing_secret.encode("utf-8"),
                    f"bridge-agent-signing:{agent_id}".encode("utf-8"),
                    hashlib.sha256).digest()


def sign_envelope(envelope: dict, signing_key: bytes) -> str:
    return hmac.new(signing_key, canonical_json(envelope),
                    hashlib.sha256).hexdigest()


def verify_envelope(envelope: dict, signature: str, signing_key: bytes) -> bool:
    if not isinstance(envelope, dict) or not isinstance(signature, str):
        return False
    expected = sign_envelope(envelope, signing_key)
    return hmac.compare_digest(expected, signature.strip().lower())


def payload_fingerprint(value) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


_SECRET_KEY_HINTS = ("token", "secret", "password", "api_key", "apikey",
                     "pairing_code", "authorization", "signing_key")


def sanitize_for_audit(value):
    """Recursively redact anything that looks like a secret before logging."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(hint in lowered for hint in _SECRET_KEY_HINTS) or lowered == "code":
                out[key] = "[redacted]"
            else:
                out[key] = sanitize_for_audit(item)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize_for_audit(v) for v in value]
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "…[truncated]"
    return value
