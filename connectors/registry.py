"""Connector registry with honest status for every adapter."""
from __future__ import annotations
from typing import Optional, Type
from .base import BaseConnector, ConnectorStatus
from .errors import ConfigurationError
from .file_import import (BankStatementCsvConnector, BusyConnector, ExcelCsvConnector,
                          GstPortalConnector, MargConnector, VyaparConnector)
from .odoo import OdooConnector
from .quickbooks import QuickBooksConnector
from .transport import Transport
from .xero import XeroConnector
from .zoho import ZohoBooksConnector

_REGISTRY: dict[str, Type[BaseConnector]] = {}

def register(cls: Type[BaseConnector]) -> Type[BaseConnector]:
    _REGISTRY[cls.name] = cls; return cls

for _cls in (OdooConnector, ZohoBooksConnector, QuickBooksConnector, XeroConnector,
             BusyConnector, MargConnector, VyaparConnector, ExcelCsvConnector,
             BankStatementCsvConnector, GstPortalConnector):
    register(_cls)

def list_connectors() -> list[dict]:
    """Metadata for UI/docs — status is live_capable | file_import | stub, never inflated."""
    return [cls().describe() for cls in _REGISTRY.values()]

def get_connector_class(name: str) -> Type[BaseConnector]:
    try: return _REGISTRY[name]
    except KeyError:
        raise ConfigurationError(f"Unknown connector {name!r}. Known: {sorted(_REGISTRY)}") from None

def create_connector(name: str, config: Optional[dict] = None,
                     transport: Optional[Transport] = None) -> BaseConnector:
    return get_connector_class(name)(config or {}, transport)

def status_table() -> str:
    rows = ["| Connector | Status | How it connects |", "|---|---|---|"]
    for c in list_connectors():
        how = {"live_capable": "Real API (user credentials)", "file_import": "Import/export file — no API",
               "stub": "Not implemented"}[c["status"]]
        rows.append(f"| {c['display_name']} (`{c['name']}`) | {c['status']} | {how} |")
    return "\n".join(rows)
