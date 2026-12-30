"""LLM API-key slot: env first, else an encrypted-at-rest settings file.

Rules enforced here:

* The key is never logged, never returned by ``status()`` and never
  included in an exception message. Only a masked form (``••••1234``)
  and a short fingerprint leave this module.
* The settings file is written atomically with mode ``0600`` inside a
  ``0700`` directory where the OS allows it.
* Encryption is authenticated (encrypt-then-MAC, HMAC-SHA256 keystream,
  PBKDF2-derived keys from a master secret supplied via environment).
  This is a local-app vault, not a KMS: for a hosted deployment prefer
  injecting the key via environment/secret manager and not using the
  file at all. Without a master secret the slot refuses to save a key
  to disk rather than writing it in plaintext.
* ``test_connection`` is a stub unless ``live=True`` *and* a key is
  present; the live check is a models-list GET (no completion, no
  spend) with an injectable opener for tests.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import urllib.error
import urllib.request
from datetime import datetime, timezone

from .errors import PlatformError, bad_request

PROVIDERS = {
    # provider: (env var, models-list URL or None, auth style)
    "openrouter": ("OPENROUTER_API_KEY",
                   "https://openrouter.ai/api/v1/models", "bearer"),
    "gemini": ("GEMINI_API_KEY",
               "https://generativelanguage.googleapis.com/v1beta/models",
               "api_key_header"),
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1/models", "bearer"),
    "anthropic": ("ANTHROPIC_API_KEY",
                  "https://api.anthropic.com/v1/models", "api_key_header"),
    "generic": ("BRIDGE_LLM_API_KEY", None, "bearer"),
}
MASTER_ENV = "PLATFORM_SETTINGS_KEY"
_PBKDF2_ROUNDS = 200_000


def mask_key(key: str | None) -> str | None:
    if not key:
        return None
    return "••••" + key[-4:] if len(key) > 8 else "••••"


def _derive_keys(master: str, salt: bytes) -> tuple[bytes, bytes]:
    material = hashlib.pbkdf2_hmac("sha256", master.encode("utf-8"), salt,
                                   _PBKDF2_ROUNDS, dklen=64)
    return material[:32], material[32:]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hmac.new(enc_key, nonce + counter.to_bytes(4, "big"),
                        hashlib.sha256).digest()
        counter += 1
    return bytes(out[:length])


def _encrypt(master: str, plaintext: str) -> dict:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(master, salt)
    data = plaintext.encode("utf-8")
    cipher = bytes(b ^ k for b, k in zip(data, _keystream(enc_key, nonce, len(data))))
    tag = hmac.new(mac_key, salt + nonce + cipher, hashlib.sha256).hexdigest()
    return {"v": 1, "salt": base64.b64encode(salt).decode(),
            "nonce": base64.b64encode(nonce).decode(),
            "ciphertext": base64.b64encode(cipher).decode(), "tag": tag}


def _decrypt(master: str, blob: dict) -> str:
    try:
        salt = base64.b64decode(blob["salt"])
        nonce = base64.b64decode(blob["nonce"])
        cipher = base64.b64decode(blob["ciphertext"])
        tag = str(blob["tag"])
    except Exception:
        raise PlatformError("settings_corrupt",
                            "Saved LLM settings are unreadable; re-enter the key.",
                            500) from None
    enc_key, mac_key = _derive_keys(master, salt)
    expected = hmac.new(mac_key, salt + nonce + cipher, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, tag):
        raise PlatformError(
            "settings_locked",
            "Saved LLM key cannot be unlocked (wrong PLATFORM_SETTINGS_KEY?).",
            500)
    plain = bytes(b ^ k for b, k in zip(cipher, _keystream(enc_key, nonce, len(cipher))))
    return plain.decode("utf-8")


class LLMKeySlot:
    """One provider key slot. ``environ`` is injectable for tests."""

    def __init__(self, settings_path: str, environ=None, opener=None):
        self.settings_path = settings_path
        self.environ = os.environ if environ is None else environ
        self._opener = opener  # callable(request, timeout) -> response

    # -- internals -----------------------------------------------------
    def _master(self) -> str | None:
        value = (self.environ.get(MASTER_ENV) or "").strip()
        return value or None

    def _read_file(self) -> dict:
        try:
            with open(self.settings_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise PlatformError("settings_corrupt",
                                "Saved LLM settings are unreadable; re-enter the key.",
                                500) from None

    def _write_file(self, data: dict) -> None:
        directory = os.path.dirname(os.path.abspath(self.settings_path))
        os.makedirs(directory, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        tmp_path = self.settings_path + ".tmp"
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        os.replace(tmp_path, self.settings_path)
        try:
            os.chmod(self.settings_path, 0o600)
        except OSError:
            pass

    def _env_key(self, provider: str) -> str | None:
        env_var = PROVIDERS[provider][0]
        value = (self.environ.get(env_var) or "").strip()
        return value or None

    def _file_record(self) -> dict:
        return self._read_file().get("llm") or {}

    # -- public API ----------------------------------------------------
    def set_key(self, provider: str, api_key: str, model: str = "") -> dict:
        provider = str(provider or "").strip().lower()
        if provider not in PROVIDERS:
            raise bad_request(f"Unknown LLM provider: {provider or '(blank)'}")
        if not isinstance(api_key, str) or len(api_key.strip()) < 8:
            raise bad_request("API key looks too short; paste the full key.")
        master = self._master()
        if not master:
            raise PlatformError(
                "settings_key_missing",
                "Set PLATFORM_SETTINGS_KEY on the server before saving a key "
                "to disk, or provide the key via environment instead.", 503)
        record = {"provider": provider, "model": str(model or "").strip(),
                  "updated_at": datetime.now(timezone.utc).isoformat(),
                  "encrypted": _encrypt(master, api_key.strip())}
        self._write_file({"llm": record})
        return self.status()

    def clear_key(self) -> dict:
        if os.path.exists(self.settings_path):
            self._write_file({})
        return self.status()

    def _detect_env_provider(self) -> str | None:
        for name in PROVIDERS:
            if self._env_key(name):
                return name
        return None

    def resolve_key(self, provider: str | None = None) -> tuple[str | None, str | None]:
        """Return ``(key, provider)`` for the server's own provider call.

        INTERNAL ONLY: never serialise the result into an HTTP response
        or a log line. Env wins over the settings file.
        """
        record = self._file_record()
        chosen = (provider or record.get("provider")
                  or self._detect_env_provider() or "generic").strip().lower()
        if chosen not in PROVIDERS:
            return None, chosen
        env_key = self._env_key(chosen)
        if env_key:
            return env_key, chosen
        if record.get("provider") == chosen and record.get("encrypted"):
            master = self._master()
            if not master:
                raise PlatformError(
                    "settings_locked",
                    "A saved LLM key exists but PLATFORM_SETTINGS_KEY is not set.",
                    503)
            return _decrypt(master, record["encrypted"]), chosen
        return None, chosen

    def status(self) -> dict:
        record = self._file_record()
        provider = (record.get("provider") or self._detect_env_provider()
                    or "generic").strip().lower()
        if provider not in PROVIDERS:
            provider = "generic"
        env_key = self._env_key(provider)
        if env_key:
            key, source = env_key, "env"
        elif record.get("encrypted"):
            source = "file"
            try:
                key, _ = self.resolve_key(provider)
            except PlatformError:
                key = None  # locked/corrupt: report configured, unmasked
        else:
            key, source = None, "none"
        return {
            "configured": source != "none",
            "provider": provider,
            "model": record.get("model", ""),
            "source": source,
            "masked_key": mask_key(key),
            "fingerprint": (hashlib.sha256(key.encode()).hexdigest()[:8]
                            if key else None),
            "updated_at": record.get("updated_at"),
            "can_save_to_file": self._master() is not None,
        }

    def test_connection(self, live: bool = False, timeout: float = 10.0) -> dict:
        """Stub by default; live only with a key and ``live=True``.

        The live probe lists models (no completion, no spend). Errors
        report only the HTTP status / failure class, never the key.
        """
        status = self.status()
        if not status["configured"]:
            return {"ok": False, "mode": "stub", "configured": False,
                    "provider": status["provider"],
                    "message": "No LLM key configured yet."}
        if not live:
            return {"ok": True, "mode": "stub", "configured": True,
                    "provider": status["provider"],
                    "masked_key": status["masked_key"],
                    "message": "Key present (stub check; no network call made)."}
        key, provider = self.resolve_key()
        _, url, auth_style = PROVIDERS[provider]
        if not url or not key:
            return {"ok": False, "mode": "live", "configured": True,
                    "provider": provider,
                    "message": "No live probe is defined for this provider."}
        headers = {"Accept": "application/json"}
        if auth_style == "bearer":
            headers["Authorization"] = f"Bearer {key}"
        elif provider == "gemini":
            headers["x-goog-api-key"] = key
        else:
            headers["x-api-key"] = key
            headers["anthropic-version"] = "2023-06-01"
        request = urllib.request.Request(url, headers=headers, method="GET")
        opener = self._opener or urllib.request.urlopen
        try:
            with opener(request, timeout=timeout) as response:
                code = int(getattr(response, "status", 200))
        except urllib.error.HTTPError as exc:
            return {"ok": False, "mode": "live", "configured": True,
                    "provider": provider, "http_status": exc.code,
                    "message": f"Provider rejected the key (HTTP {exc.code})."}
        except Exception as exc:  # network/TLS/timeout: class name only
            return {"ok": False, "mode": "live", "configured": True,
                    "provider": provider,
                    "message": f"Could not reach provider ({type(exc).__name__})."}
        return {"ok": 200 <= code < 300, "mode": "live", "configured": True,
                "provider": provider, "http_status": code,
                "masked_key": mask_key(key),
                "message": "Provider accepted the key." if code < 300
                           else f"Provider returned HTTP {code}."}
