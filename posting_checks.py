"""Shared INR posting rules for the web app, CLI and Python connector."""
from datetime import datetime
from decimal import Decimal, InvalidOperation


def money(value):
    """Reject amounts that cannot round-trip through two-decimal Tally XML."""
    try:
        amount = Decimal(str(value))
        if (amount.is_finite() and abs(amount) < 10**13
                and amount == amount.quantize(Decimal("0.01"))):
            return amount
    except (InvalidOperation, ValueError, TypeError):
        pass
    raise ValueError("Enter a finite amount below ₹10 trillion with at most two decimal places.")


def balanced(entries):
    try:
        values = [money(e["amount"]) for e in entries]
    except (KeyError, TypeError, ValueError):
        return False
    return any(v > 0 for v in values) and sum(values) == 0


def valid_date(value):
    text = str(value or "")
    if len(text) != 8 or not text.isascii() or not text.isdigit():
        return False
    try:
        datetime.strptime(text, "%Y%m%d")
        return True
    except ValueError:
        return False
