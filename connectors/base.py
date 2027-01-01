"""Base connector interface, credential slots and honest status."""
from __future__ import annotations
import json, os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Optional
from .errors import ConfigurationError, map_http_error, redact
from .schema import Company, ConnectionStatus, Master, NormalisedVoucher, PushResult
from .transport import HttpRequest, HttpResponse, Transport, UrllibTransport

class ConnectorStatus(str, Enum):
    LIVE_CAPABLE = "live_capable"   # real API adapter; works once user supplies credentials
    FILE_IMPORT = "file_import"     # no usable public API — file export/import only, said plainly
    STUB = "stub"                   # interface only; not implemented (none ship in this state today)

@dataclass(frozen=True)
class CredentialSlot:
    name: str; env_var: str; secret: bool = False; required: bool = True; help: str = ""; label: str = ""

class BaseConnector(ABC):
    name: str = "base"; display_name: str = "Base"
    status: ConnectorStatus = ConnectorStatus.STUB
    credential_slots: tuple[CredentialSlot, ...] = ()
    capabilities: tuple[str, ...] = ("test_connection", "list_companies", "fetch_masters",
                                    "push_vouchers", "fetch_vouchers")
    notes: str = ""

    def __init__(self, config: Optional[dict] = None, transport: Optional[Transport] = None):
        self.config = dict(config or {})
        self.transport: Transport = transport or UrllibTransport()
        self.timeout = float(self.config.get("timeout", 30))

    # -- credentials: config dict first, then env var; never logged/echoed --
    def credential(self, slot_name: str) -> Optional[str]:
        if self.config.get(slot_name) not in (None, ""): return str(self.config[slot_name])
        slot = next((s for s in self.credential_slots if s.name == slot_name), None)
        return os.environ.get(slot.env_var) if slot else None
    def require(self, *slot_names: str) -> None:
        missing = [n for n in slot_names if not self.credential(n)]
        if missing:
            envs = ", ".join(next(s.env_var for s in self.credential_slots if s.name == n) for n in missing)
            raise ConfigurationError(f"Missing credential(s) {missing} for {self.display_name}. "
                                     f"Supply via config or env: {envs}", connector=self.name)
    def secrets(self) -> list[str]:
        return [v for s in self.credential_slots if s.secret and (v := self.credential(s.name))]
    def __repr__(self) -> str:  # config values are never shown
        return f"<{type(self).__name__} status={self.status.value} configured={[k for k in self.config]}>"

    # -- HTTP helper with uniform error mapping --
    def http(self, method: str, url: str, *, headers: Optional[dict] = None,
             json_body: Optional[dict] = None, form_body: Optional[dict] = None,
             raw_body: Optional[bytes] = None) -> HttpResponse:
        hdrs = {"Accept": "application/json", **(headers or {})}
        body = raw_body or b""
        if json_body is not None:
            body = json.dumps(json_body).encode(); hdrs.setdefault("Content-Type", "application/json")
        if form_body is not None:
            from urllib.parse import urlencode
            body = urlencode(form_body).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        resp = self.transport(HttpRequest(method, url, hdrs, body, self.timeout))
        if resp.status >= 400:
            retry = resp.headers.get("Retry-After") or resp.headers.get("retry-after")
            raise map_http_error(self.name, resp.status, resp.text,
                                 retry_after=float(retry) if str(retry).isdigit() else None,
                                 secrets=self.secrets())
        return resp

    # -- interface every adapter implements --
    @abstractmethod
    def test_connection(self) -> ConnectionStatus: ...
    @abstractmethod
    def list_companies(self) -> list[Company]: ...
    @abstractmethod
    def fetch_masters(self, company_id: Optional[str] = None) -> list[Master]: ...
    @abstractmethod
    def push_vouchers(self, vouchers: list[NormalisedVoucher],
                      company_id: Optional[str] = None) -> list[PushResult]: ...
    @abstractmethod
    def fetch_vouchers(self, company_id: Optional[str] = None,
                       date_from: Optional[date] = None,
                       date_to: Optional[date] = None) -> list[NormalisedVoucher]: ...

    def describe(self) -> dict:
        return {"name": self.name, "display_name": self.display_name, "status": self.status.value,
                "capabilities": list(self.capabilities), "notes": self.notes,
                "credentials": [{"name": s.name, "env_var": s.env_var, "secret": s.secret,
                                 "required": s.required, "help": s.help,
                                 "label": s.label or s.name.replace("_", " ").title()} for s in self.credential_slots]}
