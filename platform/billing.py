"""Absolutely free plan catalog.

TallyBridge is absolutely free to use: no credits, no charges, no
checkout. Parsing, review, AI drafting and posting are all included.
Legacy credit fields stay at zero for API compatibility.
"""
from __future__ import annotations

import os

from .errors import bad_request

STARTER_CREDITS = 0  # Absolutely free: no credits, no charges.
# Default False; payments.payments_live() flips this only when the
# operator sets PAYMENTS_LIVE=1 AND a provider is fully configured.
PAYMENTS_LIVE = False


def payments_live() -> bool:
    from . import payments as _payments
    return _payments.payments_live()
FIRM_PRICE_INR_PER_YEAR = 0
FIRM_CREDITS_PER_MONTH = 0
FIRM_CREDITS_PER_YEAR = 0

CREDIT_DEFINITION = "Absolutely free to use — no credits, no charges."


def support_contact() -> dict:
    """Honest support contact: env-configured, else an explicit
    not-yet-published placeholder — never an invented address."""
    email = os.environ.get("SUPPORT_EMAIL", "").strip()
    if email:
        return {"email": email, "published": True,
                "label": email,
                "note": "Email support and include your workspace "
                        "name and company."}
    return {"email": "", "published": False,
            "label": "No support channel published yet — placeholder",
            "note": "There is currently NO human support channel: no "
                    "public support email, phone or chat has been "
                    "published, and nobody can charge you or "
                    "take payment today (TallyBridge is absolutely free — do "
                    "not pay anyone who claims otherwise). Self-help "
                    "is on the Support page. A real support address "
                    "must still be published."}


def operator_contact() -> dict:
    """Legal operator identity: env-configured, else an explicit
    checklist of exactly what is still a placeholder. Never invented.

    Env: OPERATOR_NAME, OPERATOR_ADDRESS, GRIEVANCE_EMAIL (falls back
    to SUPPORT_EMAIL). ``published`` is true only when all three are
    set; ``missing`` names each unpublished item so privacy/terms can
    show a concrete pre-launch checklist instead of vague drafting.
    """
    name = os.environ.get("OPERATOR_NAME", "").strip()
    address = os.environ.get("OPERATOR_ADDRESS", "").strip()
    grievance = (os.environ.get("GRIEVANCE_EMAIL", "").strip()
                 or os.environ.get("SUPPORT_EMAIL", "").strip())
    missing = [label for label, value in (
        ("operator legal name", name),
        ("registered address", address),
        ("grievance/support email", grievance)) if not value]
    if not missing:
        return {"published": True, "name": name, "address": address,
                "grievance_email": grievance, "missing": [],
                "label": name,
                "note": f"Operated by {name}, {address}. Grievance / "
                        f"support: {grievance}."}
    return {"published": False, "name": name, "address": address,
            "grievance_email": grievance, "missing": missing,
            "label": "Operator details not published yet — placeholder",
            "note": "Pre-launch placeholder — not yet published: "
                    + ", ".join(missing)
                    + ". These must still be published; "
                      "until then this is a launch draft, payments "
                      "are not live, and no SOC 1/2 or ISO 27001 "
                      "certification is held or claimed."}

PLANS = (
    {
        "id": "free",
        "name": "Free",
        "price_inr": 0,
        "period": "forever",
        "indicative": False,
        "credits": 0,
        "blurb": "Absolutely free to use. No credits, no card, no approval wait.",
        "features": [
            "Absolutely free to use — no credits",
            "Parsing, review and AI drafting included",
            "Any entries to review-ready optional vouchers",
            "Connector for your Tally PC included",
            "Posting to Tally included",
        ],
    },
)

CREDIT_PACKS = ()


def catalog() -> dict:
    """Public pricing catalog. ``payments_live`` is always explicit."""
    live = payments_live()
    return {
        "payments_live": live,
        "starter_credits": STARTER_CREDITS,
        "credit_definition": CREDIT_DEFINITION,
        "support": support_contact(),
        "operator": operator_contact(),
        "plans": [dict(p) for p in PLANS],
        "credit_packs": [dict(p) for p in CREDIT_PACKS],
        "note": "Absolutely free to use — no credits, no charges, nothing to buy.",
    }


def find_item(item_id: str) -> dict | None:
    for item in (*PLANS, *CREDIT_PACKS):
        if item["id"] == item_id:
            return dict(item)
    return None


def checkout_attempt(item_id) -> dict:
    """Validate a checkout choice; honestly refuse to take payment.

    Returns a ``payments_not_live`` payload. Raises ``bad_request`` for
    an unknown item so the UI cannot invent products. This function
    has no side effects: no ledger entry, no credits, no order.
    """
    if not isinstance(item_id, str) or not item_id.strip():
        raise bad_request("Choose a plan first.")
    item = find_item(item_id.strip())
    if item is None:
        raise bad_request("That plan does not exist.")
    return {
        "status": "already_free",
        "payments_live": False,
        "item": item,
        "message": "Absolutely free to use — no credits, nothing to pay.",
    }
