"""TallyBridge connectors: one normalised voucher schema, many accounting systems.

Live-capable (real APIs, user-supplied credentials): Odoo, Zoho Books,
QuickBooks Online, Xero. File-import (no public API — never faked): Busy,
Marg, Vyapar, Excel/CSV, bank-statement CSV, GST portal GSTR-1/2B exports.
"""
from .base import BaseConnector, ConnectorStatus, CredentialSlot
from .errors import (AuthenticationError, ConfigurationError, ConnectorError, NetworkError,
                     NotFoundError, ParseError, PermissionDeniedError, RateLimitError,
                     ServerError, UnsupportedOperationError, ValidationError, redact)
from .registry import create_connector, get_connector_class, list_connectors, register, status_table
from .schema import (Company, ConnectionStatus, Master, NormalisedVoucher, PushResult,
                     VoucherLine, VoucherType)
from .transport import HttpRequest, HttpResponse, MockTransport, Transport, UrllibTransport

__all__ = [n for n in dir() if not n.startswith("_")]
