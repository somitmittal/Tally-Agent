"""Injectable HTTP transport: real urllib transport in production, mock in tests.

Adapters never call the network directly, so tests exercise the full request
building / response parsing / error mapping path with zero real credentials.
"""
from __future__ import annotations
import json, urllib.error, urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional
from .errors import NetworkError, redact

@dataclass
class HttpRequest:
    method: str; url: str
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    timeout: float = 30.0
    def json_body(self) -> dict:
        return json.loads(self.body.decode() or "{}")
    def safe_repr(self) -> str:  # headers (auth) deliberately excluded
        return f"{self.method} {redact(self.url)} ({len(self.body)} bytes)"

@dataclass
class HttpResponse:
    status: int; body: bytes = b""; headers: dict = field(default_factory=dict)
    @property
    def text(self) -> str: return self.body.decode("utf-8", "replace")
    def json(self) -> dict:
        return json.loads(self.text or "{}")
    @classmethod
    def from_json(cls, obj, status: int = 200, headers: Optional[dict] = None) -> "HttpResponse":
        return cls(status=status, body=json.dumps(obj).encode(), headers=headers or {})

Transport = Callable[[HttpRequest], HttpResponse]

class UrllibTransport:
    """Real transport (stdlib only). Never logs headers/bodies (they may hold secrets)."""
    def __call__(self, req: HttpRequest) -> HttpResponse:
        r = urllib.request.Request(req.url, data=req.body or None, method=req.method,
                                   headers=req.headers)
        try:
            with urllib.request.urlopen(r, timeout=req.timeout) as resp:
                return HttpResponse(resp.status, resp.read(), dict(resp.headers))
        except urllib.error.HTTPError as e:      # non-2xx is data, not an exception here
            return HttpResponse(e.code, e.read(), dict(e.headers or {}))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise NetworkError(f"Network error calling {redact(req.url)}: {redact(e)}") from e

class MockTransport:
    """Test transport: routes = [(method, url_substring, handler_or_response), ...].

    Records every request for assertions. Unmatched requests raise AssertionError
    so a test can never silently hit a real network or an unplanned endpoint.
    """
    def __init__(self, routes: list):
        self.routes, self.requests = routes, []
    def __call__(self, req: HttpRequest) -> HttpResponse:
        self.requests.append(req)
        for method, needle, handler in self.routes:
            if req.method == method and needle in req.url:
                return handler(req) if callable(handler) else handler
        raise AssertionError(f"MockTransport: no route for {req.safe_repr()}")
