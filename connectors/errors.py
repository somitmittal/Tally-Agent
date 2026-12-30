"""Connector errors + secret redaction. Secrets must never reach logs/errors."""
from __future__ import annotations
import re
from typing import Iterable, Optional

_SECRET_PATTERNS = [
    re.compile(r"(?i)(authorization\s*[:=]\s*)(bearer|zoho-oauthtoken|basic)?\s*\S+"),
    re.compile(r"(?i)((?:access_token|refresh_token|client_secret|api[_-]?key|password|token)\s*[:=]\s*)\S+"),
    re.compile(r"(?i)([?&](?:access_token|refresh_token|client_secret|api[_-]?key|password)=)[^&\s]+"),
]

def redact(text: object, secrets: Iterable[Optional[str]] = ()) -> str:
    """Return str(text) with known secret values and common secret shapes removed."""
    out = str(text)
    for s in secrets:
        if s and len(str(s)) >= 4:
            out = out.replace(str(s), "***REDACTED***")
    for pat in _SECRET_PATTERNS:
        out = pat.sub(lambda m: m.group(1) + "***REDACTED***", out)
    return out

class ConnectorError(Exception):
    code = "connector_error"; retryable = False
    def __init__(self, message: str, *, connector: str = "", status: Optional[int] = None,
                 details: str = "", secrets: Iterable[Optional[str]] = ()):
        self.connector, self.status = connector, status
        self.message = redact(message, secrets)
        self.details = redact(details, secrets)[:1000]
        super().__init__(f"[{connector or 'connector'}:{self.code}] {self.message}"
                         + (f" (HTTP {status})" if status else ""))

class ConfigurationError(ConnectorError): code = "configuration"
class AuthenticationError(ConnectorError): code = "authentication"
class PermissionDeniedError(ConnectorError): code = "permission_denied"
class NotFoundError(ConnectorError): code = "not_found"
class ValidationError(ConnectorError): code = "validation"
class RateLimitError(ConnectorError):
    code = "rate_limited"; retryable = True
    def __init__(self, *a, retry_after: Optional[float] = None, **kw):
        super().__init__(*a, **kw); self.retry_after = retry_after
class ServerError(ConnectorError): code = "server_error"; retryable = True
class NetworkError(ConnectorError): code = "network"; retryable = True
class UnsupportedOperationError(ConnectorError): code = "unsupported_operation"
class ParseError(ConnectorError): code = "parse_error"

def map_http_error(connector: str, status: int, body: str = "", *,
                   retry_after: Optional[float] = None,
                   secrets: Iterable[Optional[str]] = ()) -> ConnectorError:
    msg = {400: "Bad request / validation failed", 401: "Authentication failed — check credentials/token expiry",
           403: "Permission denied for this account/company", 404: "Resource or company not found",
           409: "Conflict (possible duplicate)", 422: "Validation failed",
           429: "Rate limited by provider"}.get(status, f"Provider returned HTTP {status}")
    kw = dict(connector=connector, status=status, details=body, secrets=secrets)
    if status == 401: return AuthenticationError(msg, **kw)
    if status == 403: return PermissionDeniedError(msg, **kw)
    if status == 404: return NotFoundError(msg, **kw)
    if status in (400, 409, 422): return ValidationError(msg, **kw)
    if status == 429: return RateLimitError(msg, retry_after=retry_after, **kw)
    if status >= 500: return ServerError(msg, **kw)
    return ConnectorError(msg, **kw)
