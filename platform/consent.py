"""Provider-bound cloud consent.

Consent is bound to the *actual* provider and destination that will
receive the data. Consent for one provider never authorises egress to
another, consent for one destination host never authorises a different
host under the same provider label, demo data never goes to the cloud,
an "auto" mode never chooses cloud on its own, and string values such as
``"false"`` or ``"no"`` never count as consent.

The coordinator must call :func:`evaluate_consent` on *every* path that
can send data out (typed input, document upload, batch, sample routes)
immediately before the egress, with the provider/destination that path
will really use.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

# Known provider -> allowed destination hosts. A grant or a request that
# names a known provider but a different host is rejected, so a provider
# label cannot be used to smuggle data to an arbitrary endpoint.
# Coordinator: keep this in step with the endpoints the app really calls.
PROVIDER_DESTINATIONS: dict[str, frozenset[str]] = {
    "openrouter": frozenset({"openrouter.ai"}),
    "gemini": frozenset({"generativelanguage.googleapis.com"}),
    "openai": frozenset({"api.openai.com"}),
    "anthropic": frozenset({"api.anthropic.com"}),
    "ollama": frozenset({"localhost", "127.0.0.1"}),
    "local": frozenset({"localhost", "127.0.0.1"}),
}
LOCAL_PROVIDERS = frozenset({"ollama", "local"})


def normalize_provider(provider) -> str:
    return str(provider or "").strip().lower()


def normalize_destination(destination) -> str:
    """Return the bare host of a URL or host string, lower-cased."""
    text = str(destination or "").strip().lower()
    if not text:
        return ""
    if "://" in text:
        return (urlparse(text).hostname or "").lower()
    return text.split("/")[0].split(":")[0].strip()


@dataclass(frozen=True)
class ConsentGrant:
    workspace_id: str
    provider: str
    destination: str  # host, e.g. "openrouter.ai"
    purposes: frozenset[str] = field(default_factory=frozenset)
    granted_by: str = ""
    granted_at: str = ""
    expires_at: str | None = None
    revoked_at: str | None = None

    @classmethod
    def from_row(cls, row: dict) -> "ConsentGrant":
        import json
        purposes = row.get("purposes")
        if purposes is None:
            try:
                purposes = json.loads(row.get("purposes_json") or "[]")
            except (TypeError, ValueError):
                purposes = []
        return cls(
            workspace_id=row["workspace_id"],
            provider=normalize_provider(row["provider"]),
            destination=normalize_destination(row["destination"]),
            purposes=frozenset(str(p).strip().lower() for p in purposes),
            granted_by=row.get("granted_by", ""),
            granted_at=row.get("granted_at", ""),
            expires_at=row.get("expires_at"),
            revoked_at=row.get("revoked_at"),
        )


@dataclass(frozen=True)
class ConsentDecision:
    allowed: bool
    reason: str  # stable machine-readable code
    message: str


def parse_consent_flag(value) -> bool:
    """Only a real boolean True is consent. "true"/"yes"/1 are not."""
    return value is True


def _parse_ts(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def evaluate_consent(grants, *, workspace_id: str, provider: str,
                     destination: str, purpose: str, mode: str = "cloud",
                     is_demo: bool = False, now: datetime | None = None
                     ) -> ConsentDecision:
    """Decide whether data may leave for ``provider`` at ``destination``.

    ``mode`` is the user-selected processing mode: ``"local"``, ``"cloud"``
    or ``"auto"``. Anything other than an explicit ``"cloud"`` choice
    blocks cloud egress.
    """
    now = now or datetime.now(timezone.utc)
    provider = normalize_provider(provider)
    host = normalize_destination(destination)
    purpose = str(purpose or "").strip().lower()
    mode = str(mode or "").strip().lower()

    if not provider or not host:
        return ConsentDecision(False, "destination_unknown",
                               "The cloud provider/destination is not known, "
                               "so data cannot be sent.")
    if provider in LOCAL_PROVIDERS:
        if host in PROVIDER_DESTINATIONS[provider]:
            return ConsentDecision(True, "local_only",
                                   "Processing stays on this machine.")
        return ConsentDecision(False, "destination_mismatch",
                               "A local provider may only talk to localhost.")
    if is_demo:
        return ConsentDecision(False, "demo_never_cloud",
                               "Demo data is never sent to the cloud.")
    if mode != "cloud":
        # Covers "local", "auto" and anything unrecognised: auto must
        # never silently pick cloud, and local means local.
        return ConsentDecision(False, "cloud_not_selected",
                               "Cloud processing was not explicitly selected.")
    known_hosts = PROVIDER_DESTINATIONS.get(provider)
    if known_hosts is not None and host not in known_hosts:
        return ConsentDecision(
            False, "destination_mismatch",
            f"Destination {host} is not a recognised {provider} endpoint.")
    for grant in grants or []:
        if grant.workspace_id != workspace_id:
            continue
        if grant.provider != provider or grant.destination != host:
            continue  # consent for another provider/host does not transfer
        if grant.revoked_at:
            continue
        expires = _parse_ts(grant.expires_at)
        if grant.expires_at and (expires is None or expires <= now):
            continue
        if purpose and grant.purposes and purpose not in grant.purposes:
            continue
        if purpose and not grant.purposes:
            continue  # a grant with no purposes authorises nothing
        return ConsentDecision(True, "consent_granted",
                               f"Consent on file for {provider} ({host}).")
    return ConsentDecision(
        False, "consent_required",
        f"No consent on file for sending this data to {provider} ({host}). "
        "Ask the workspace owner to approve this exact provider first.")
