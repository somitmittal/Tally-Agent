"""Normalised schema shared by every connector (Tally-shaped, provider-neutral)."""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field, asdict
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Optional
from .errors import ValidationError

def D(value: Any) -> Decimal:
    if isinstance(value, Decimal): return value
    try: return Decimal(str(value).replace(",", "").strip() or "0")
    except (InvalidOperation, AttributeError) as e:
        raise ValidationError(f"Not a valid amount: {value!r}") from e

class VoucherType(str, Enum):
    SALES = "sales"; PURCHASE = "purchase"; PAYMENT = "payment"; RECEIPT = "receipt"
    JOURNAL = "journal"; CONTRA = "contra"; CREDIT_NOTE = "credit_note"; DEBIT_NOTE = "debit_note"

@dataclass
class VoucherLine:
    ledger: str                      # account / ledger name (provider id in ledger_id if known)
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    ledger_id: Optional[str] = None  # provider account id, when masters were fetched first
    narration: str = ""
    tax_rate: Optional[Decimal] = None
    def __post_init__(self):
        self.debit, self.credit = D(self.debit), D(self.credit)
        if self.tax_rate is not None: self.tax_rate = D(self.tax_rate)
        if not str(self.ledger).strip(): raise ValidationError("Voucher line ledger is required")
        if self.debit < 0 or self.credit < 0: raise ValidationError("Debit/credit must be >= 0")
        if self.debit and self.credit: raise ValidationError(f"Line {self.ledger!r} has both debit and credit")
        if not self.debit and not self.credit: raise ValidationError(f"Line {self.ledger!r} is zero")
    @property
    def amount(self) -> Decimal: return self.debit or self.credit
    def to_dict(self) -> dict:
        d = asdict(self); d["debit"], d["credit"] = str(self.debit), str(self.credit)
        d["tax_rate"] = str(self.tax_rate) if self.tax_rate is not None else None; return d

@dataclass
class NormalisedVoucher:
    voucher_type: VoucherType | str
    date: date | str
    lines: list[VoucherLine]
    party: str = ""                  # customer/vendor name, if any
    party_id: Optional[str] = None
    reference: str = ""              # invoice / bill / cheque number
    narration: str = ""
    currency: str = "INR"
    idempotency_key: str = ""        # derived deterministically if not supplied
    source: str = ""                 # originating connector / file
    external_id: Optional[str] = None  # provider id once pushed/fetched
    raw: dict = field(default_factory=dict, repr=False)
    def __post_init__(self):
        if not isinstance(self.voucher_type, VoucherType):
            self.voucher_type = VoucherType(str(self.voucher_type).lower())
        if isinstance(self.date, str): self.date = date.fromisoformat(self.date[:10])
        self.lines = [l if isinstance(l, VoucherLine) else VoucherLine(**l) for l in self.lines]
        if len(self.lines) < 2: raise ValidationError("A voucher needs at least 2 lines (double entry)")
        if abs(self.total_debit - self.total_credit) > Decimal("0.01"):
            raise ValidationError(f"Voucher does not balance: Dr {self.total_debit} != Cr {self.total_credit}")
        if not self.idempotency_key: self.idempotency_key = self.derive_idempotency_key()
    @property
    def total_debit(self) -> Decimal: return sum((l.debit for l in self.lines), Decimal("0"))
    @property
    def total_credit(self) -> Decimal: return sum((l.credit for l in self.lines), Decimal("0"))
    @property
    def total(self) -> Decimal: return self.total_debit
    def derive_idempotency_key(self) -> str:
        """Stable across retries of the same logical voucher; differs if content differs."""
        payload = {"t": self.voucher_type.value, "d": self.date.isoformat(), "party": self.party.strip().lower(),
                   "ref": self.reference.strip().lower(), "cur": self.currency,
                   "lines": sorted([l.ledger.strip().lower(), str(l.debit), str(l.credit)] for l in self.lines)}
        return "tb-" + hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]
    def to_dict(self) -> dict:
        return {"voucher_type": self.voucher_type.value, "date": self.date.isoformat(),
                "party": self.party, "party_id": self.party_id, "reference": self.reference,
                "narration": self.narration, "currency": self.currency,
                "idempotency_key": self.idempotency_key, "source": self.source,
                "external_id": self.external_id, "total": str(self.total),
                "lines": [l.to_dict() for l in self.lines]}
    @classmethod
    def from_dict(cls, d: dict) -> "NormalisedVoucher":
        return cls(voucher_type=d["voucher_type"], date=d["date"], lines=d["lines"],
                   party=d.get("party", ""), party_id=d.get("party_id"), reference=d.get("reference", ""),
                   narration=d.get("narration", ""), currency=d.get("currency", "INR"),
                   idempotency_key=d.get("idempotency_key", ""), source=d.get("source", ""),
                   external_id=d.get("external_id"))

@dataclass
class Master:
    name: str
    kind: str = "ledger"             # ledger | customer | vendor | item | tax
    external_id: Optional[str] = None
    parent: str = ""                 # account group / type
    gstin: str = ""; opening_balance: Decimal = Decimal("0")
    raw: dict = field(default_factory=dict, repr=False)
    def __post_init__(self): self.opening_balance = D(self.opening_balance)
    def to_dict(self) -> dict:
        return {"name": self.name, "kind": self.kind, "external_id": self.external_id,
                "parent": self.parent, "gstin": self.gstin, "opening_balance": str(self.opening_balance)}

@dataclass
class Company:
    name: str; external_id: Optional[str] = None; gstin: str = ""; currency: str = "INR"
    raw: dict = field(default_factory=dict, repr=False)
    def to_dict(self) -> dict:
        return {"name": self.name, "external_id": self.external_id, "gstin": self.gstin, "currency": self.currency}

@dataclass
class PushResult:
    idempotency_key: str
    status: str                      # created | duplicate | exported | failed
    external_id: Optional[str] = None
    message: str = ""
    export_path: Optional[str] = None  # file-import connectors: file written for manual import
    def to_dict(self) -> dict: return asdict(self)

@dataclass
class ConnectionStatus:
    ok: bool; connector: str; message: str = ""; company: str = ""
    def to_dict(self) -> dict: return asdict(self)
