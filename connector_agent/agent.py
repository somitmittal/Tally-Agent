"""Outbound-only connector agent core.

Safety properties:

* No listening socket, ever. All traffic is agent-initiated HTTPS to the
  control plane (plain HTTP is accepted only for localhost development).
* Every claimed job is HMAC-verified with the per-agent signing key,
  checked against the lease expiry and the agent's company ACL, and
  rejected if its nonce was already seen for a different job (replay).
* Results are recorded in the local 0600 state file *before* the
  completion call. If the agent crashes after posting to Tally but
  before the server acknowledgement, the next claim of the same job
  replays the cached result instead of executing (and posting) twice.
* The executor is injected by the coordinator. The default executor
  only answers ``ping``; it never runs shell commands or arbitrary code
  from a job payload.
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse

# The agent is deployed standalone next to Tally, so it must not depend
# on the server-side ``platform`` package being importable. The small
# verification helpers are duplicated here on purpose.
import hashlib
import hmac


def _canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _verify_signature(envelope: dict, signature: str, signing_key: bytes) -> bool:
    if not isinstance(envelope, dict) or not isinstance(signature, str):
        return False
    expected = hmac.new(signing_key, _canonical_json(envelope),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


class JobExecutionError(Exception):
    """Executor failure. ``retryable=False`` dead-letters the job."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class UnsupportedJobError(JobExecutionError):
    def __init__(self, job_type: str):
        super().__init__(f"Unsupported job type: {job_type}", retryable=False)


class AgentError(Exception):
    """Pairing/transport/verification failure with a safe message."""


@dataclass
class AgentConfig:
    server_url: str
    state_path: str
    tally_url: str = "http://localhost:9000"  # local TallyPrime gateway
    poll_interval_seconds: float = 5.0
    heartbeat_interval_seconds: float = 30.0
    request_timeout_seconds: float = 15.0
    lease_seconds: int = 120

    def __post_init__(self):
        parsed = urlparse(self.server_url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise AgentError("server_url must be an https URL.")
        if parsed.scheme == "http" and parsed.hostname not in (
                "localhost", "127.0.0.1", "::1"):
            raise AgentError(
                "Refusing plain HTTP to a non-localhost server; use https.")
        self.server_url = self.server_url.rstrip("/")


def _parse_ts(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def verify_claimed_job(claimed: dict, signing_key: bytes,
                       allowed_companies, workspace_id: str,
                       seen_nonces: dict | None = None,
                       now: datetime | None = None) -> dict:
    """Verify a claimed job envelope. Returns the envelope or raises."""
    if not isinstance(claimed, dict):
        raise AgentError("Malformed job claim response.")
    envelope = claimed.get("envelope")
    signature = claimed.get("signature")
    if not _verify_signature(envelope, signature, signing_key):
        raise AgentError("Job signature verification failed; refusing to run it.")
    if envelope.get("workspace_id") != workspace_id:
        raise AgentError("Job belongs to a different workspace; refusing.")
    if envelope.get("company_id") not in set(allowed_companies or []):
        raise AgentError("Job company is not in this agent's ACL; refusing.")
    lease_end = _parse_ts(envelope.get("lease_expires_at"))
    now = now or datetime.now(timezone.utc)
    if lease_end is None or lease_end <= now:
        raise AgentError("Job lease already expired; refusing to run it.")
    nonce = envelope.get("nonce")
    if seen_nonces is not None and nonce:
        previous_job = seen_nonces.get(nonce)
        if previous_job and previous_job != envelope.get("job_id"):
            raise AgentError("Job nonce replay detected; refusing.")
    if not isinstance(envelope.get("payload"), dict):
        raise AgentError("Job payload is not an object; refusing.")
    return envelope


def default_executor(envelope: dict) -> dict:
    """Safe built-in executor: ping only. Coordinator injects Tally work."""
    if envelope.get("job_type") == "ping":
        return {"ok": True, "company_id": envelope.get("company_id"),
                "agent_time": datetime.now(timezone.utc).isoformat()}
    raise UnsupportedJobError(str(envelope.get("job_type")))


class _StateStore:
    """JSON state file, 0600, atomic replace. Holds credentials + results."""

    def __init__(self, path: str):
        self.path = path
        self.data: dict = {}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    self.data = loaded
            except (OSError, ValueError):
                raise AgentError(
                    "Agent state file is unreadable; re-pair the connector.") from None
        self.data.setdefault("processed", {})
        self.data.setdefault("seen_nonces", {})

    def save(self) -> None:
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        tmp_path = self.path + ".tmp"
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        os.replace(tmp_path, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def prune(self, keep: int = 500) -> None:
        for key in ("processed", "seen_nonces"):
            entries = self.data.get(key) or {}
            if len(entries) > keep:
                for stale in list(entries)[: len(entries) - keep]:
                    entries.pop(stale, None)


class ConnectorAgent:
    """Pair, heartbeat, claim, execute, report. Outbound only.

    ``transport`` is injectable for tests: ``transport(method, path,
    headers, body_dict) -> (status, dict)``. The default transport is
    urllib HTTPS. ``executor`` is ``callable(envelope) -> dict``.
    """

    def __init__(self, config: AgentConfig, executor=None, transport=None,
                 sleep_fn=time.sleep, now_fn=None):
        self.config = config
        self.executor = executor or default_executor
        self._transport = transport
        self._sleep = sleep_fn
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.state = _StateStore(config.state_path)

    # -- state ---------------------------------------------------------
    @property
    def paired(self) -> bool:
        return bool(self.state.data.get("agent_token"))

    def status(self) -> dict:
        data = self.state.data
        return {"paired": self.paired, "agent_id": data.get("agent_id"),
                "workspace_id": data.get("workspace_id"),
                "allowed_companies": data.get("allowed_companies", []),
                "server_url": self.config.server_url,
                "processed_jobs": len(data.get("processed") or {})}

    # -- transport -------------------------------------------------------
    def _request(self, path: str, body: dict, authenticated: bool = True):
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json"}
        if authenticated:
            token = self.state.data.get("agent_token")
            if not token:
                raise AgentError("Connector is not paired yet.")
            headers["Authorization"] = f"Bearer {token}"
        if self._transport is not None:
            status, payload = self._transport("POST", path, headers, body)
        else:
            request = urllib.request.Request(
                self.config.server_url + path,
                data=json.dumps(body).encode("utf-8"),
                headers=headers, method="POST")
            try:
                with urllib.request.urlopen(
                        request, timeout=self.config.request_timeout_seconds) as resp:
                    status = int(resp.status)
                    payload = json.loads(resp.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as exc:
                status = exc.code
                try:
                    payload = json.loads(exc.read().decode("utf-8") or "{}")
                except Exception:
                    payload = {}
            except Exception as exc:
                raise AgentError(
                    f"Cannot reach Bridge AI server ({type(exc).__name__}).") from None
        if status >= 400:
            message = ((payload or {}).get("error") or {}).get("message") \
                or f"Server returned HTTP {status}."
            raise AgentError(message)
        return payload or {}

    # -- lifecycle ---------------------------------------------------------
    def pair(self, pairing_code: str, agent_name: str = "") -> dict:
        if not isinstance(pairing_code, str) or not pairing_code.strip():
            raise AgentError("Pairing code is required.")
        payload = self._request(
            "/api/platform/agent/pair",
            {"pairing_code": pairing_code.strip(), "agent_name": agent_name},
            authenticated=False)
        for field in ("agent_id", "agent_token", "signing_key_hex",
                      "workspace_id"):
            if not payload.get(field):
                raise AgentError("Pairing response was incomplete.")
        self.state.data.update({
            "agent_id": payload["agent_id"],
            "agent_token": payload["agent_token"],
            "signing_key_hex": payload["signing_key_hex"],
            "workspace_id": payload["workspace_id"],
            "allowed_companies": payload.get("allowed_companies", []),
            "paired_at": self._now_fn().isoformat(),
        })
        self.state.save()
        return self.status()

    def heartbeat(self, meta: dict | None = None) -> dict:
        payload = self._request("/api/platform/agent/heartbeat",
                                {"meta": meta or {}})
        if payload.get("allowed_companies") is not None:
            self.state.data["allowed_companies"] = payload["allowed_companies"]
            self.state.save()
        return payload

    def run_once(self) -> dict:
        """Heartbeat, then claim and process at most one job."""
        heartbeat = self.heartbeat()
        claimed_payload = self._request(
            "/api/platform/agent/jobs/claim",
            {"lease_seconds": self.config.lease_seconds})
        claimed = claimed_payload.get("job")
        if not claimed:
            return {"status": "idle", "queued_jobs": heartbeat.get("queued_jobs", 0)}
        signing_key = bytes.fromhex(self.state.data["signing_key_hex"])
        envelope = verify_claimed_job(
            claimed, signing_key,
            self.state.data.get("allowed_companies", []),
            self.state.data.get("workspace_id", ""),
            seen_nonces=self.state.data.get("seen_nonces"),
            now=self._now_fn())
        job_id = envelope["job_id"]
        self.state.data["seen_nonces"][envelope["nonce"]] = job_id
        processed = self.state.data["processed"]
        cached = processed.get(job_id)
        if cached and cached.get("idempotency_key") == envelope["idempotency_key"]:
            # Already executed (e.g. crash before ack): replay the result,
            # never execute twice.
            result = cached["result"]
            self.state.save()
            self._request(f"/api/platform/agent/jobs/{job_id}/complete",
                          {"result": result})
            return {"status": "completed", "job_id": job_id, "replayed": True}
        try:
            result = self.executor(envelope)
            if not isinstance(result, dict):
                raise JobExecutionError("Executor returned a non-object result.",
                                        retryable=False)
        except JobExecutionError as exc:
            self.state.save()
            self._request(f"/api/platform/agent/jobs/{job_id}/fail",
                          {"error": str(exc)[:1000],
                           "retryable": exc.retryable,
                           # Fast bounded retry: 5s, then 10s — a
                           # closed Tally must not hold the user's
                           # credit for a minute before refunding.
                           "backoff_seconds": min(
                               5 * max(1, int(envelope.get("attempt") or 1)),
                               15)})
            return {"status": "failed", "job_id": job_id, "error": str(exc)}
        except Exception as exc:  # executor bug: retryable, message sanitised
            self.state.save()
            message = f"Executor error ({type(exc).__name__})."
            self._request(f"/api/platform/agent/jobs/{job_id}/fail",
                          {"error": message, "retryable": True})
            return {"status": "failed", "job_id": job_id, "error": message}
        # Record BEFORE acknowledging: this is the duplicate-post guard.
        processed[job_id] = {
            "idempotency_key": envelope["idempotency_key"],
            "result": result,
            "completed_at": self._now_fn().isoformat(),
        }
        self.state.prune()
        self.state.save()
        self._request(f"/api/platform/agent/jobs/{job_id}/complete",
                      {"result": result})
        return {"status": "completed", "job_id": job_id, "replayed": False}

    def run_forever(self, max_iterations: int | None = None) -> None:
        """Poll loop with exponential backoff on transport failure."""
        failures = 0
        iterations = 0
        while max_iterations is None or iterations < max_iterations:
            iterations += 1
            try:
                outcome = self.run_once()
                failures = 0
                delay = (self.config.poll_interval_seconds
                         if outcome["status"] == "idle" else 0)
            except AgentError:
                failures += 1
                delay = min(300.0, (2 ** min(failures, 8))
                            + random.uniform(0, 1))
            if delay:
                self._sleep(delay)
