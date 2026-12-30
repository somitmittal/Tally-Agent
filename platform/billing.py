"""Plans, credit packs and the (honest) checkout placeholder.

Credits are the only billing unit: there is no trial and no admin
approval. Parsing, review and AI entry drafting are included — the
only charge is 1 credit per voucher posted to Tally (held when queued,
auto-refunded if it never posts). A workspace normally starts with
``STARTER_CREDITS`` at signup (anti-farming limits in service.py can
withhold a repeat grant); an empty balance blocks posting, never
parsing or review.

Payments are NOT live. ``checkout_attempt`` validates the chosen plan /
pack and returns a ``payments_not_live`` result — it never records a
purchase, never grants credits and never reports success. When a real
payment provider is wired in, its confirmed webhook (not this
placeholder) is what calls ``grant_credits(kind="purchase")``.

Prices are indicative launch anchors, labelled as such everywhere they
are shown: comparable tools sit around ₹7,000/year (TaxOne-style) and
₹1/page (Ira-style). The Firm allowance is nevertheless concrete so a
buyer can do the maths today: the proposed launch allowance is
``FIRM_CREDITS_PER_MONTH`` credits a month (24,000 a year) included in
the indicative ₹7,000/year — labelled proposed, because checkout is
not live and the final price/allowance must be confirmed in writing
before anyone is charged.
"""
from __future__ import annotations

import os

from .errors import bad_request

STARTER_CREDITS = 100
# Default False; payments.payments_live() flips this only when the
# operator sets PAYMENTS_LIVE=1 AND a provider is fully configured.
PAYMENTS_LIVE = False


def payments_live() -> bool:
    from . import payments as _payments
    return _payments.payments_live()
# Proposed Firm allowance (critic R3: no more "TBC" — a buyer must be
# able to compare against unlimited/page-priced rivals). 2,000 credits
# a month covers a firm posting ~2,000 vouchers a month inside the
# indicative ₹7,000/year (≈₹0.29/posted voucher at full use); unused
# monthly credits roll over and never expire, top-ups use pack rates.
FIRM_PRICE_INR_PER_YEAR = 7000
FIRM_CREDITS_PER_MONTH = 2000
FIRM_CREDITS_PER_YEAR = FIRM_CREDITS_PER_MONTH * 12

CREDIT_DEFINITION = ("Parsing and review are included. 1 credit = "
                     "1 voucher posted to Tally (held when queued, "
                     "auto-refunded if it is cancelled, expires or "
                     "fails to post).")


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
                    "published, and nobody can sell you credits or "
                    "take payment today (payments are not live — do "
                    "not pay anyone who claims otherwise). Self-help "
                    "is on the Support page; credit grants until "
                    "checkout launches come only from your workspace "
                    "administrator. A real support address must be "
                    "published before paid launch."}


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
                    + ". These must be published before paid launch; "
                      "until then this is a launch draft, payments "
                      "are not live, and no SOC 1/2 or ISO 27001 "
                      "certification is held or claimed."}

PLANS = (
    {
        "id": "starter",
        "name": "Starter",
        "price_inr": 0,
        "period": "one-time",
        "indicative": False,
        "credits": STARTER_CREDITS,
        "blurb": f"{STARTER_CREDITS} free credits on signup (one grant "
                 "per mailbox). Parsing included; credits are spent "
                 "only when a voucher posts. No card, no approval wait.",
        "features": [
            f"{STARTER_CREDITS} starter credits on signup",
            "Parsing, review and AI drafting included — 1 credit "
            "per voucher posted",
            "Any entries to review-ready optional vouchers",
            "Connector for your Tally PC included",
            "Credits never expire",
        ],
    },
    {
        "id": "firm",
        "name": "Firm (proposed)",
        "price_inr": FIRM_PRICE_INR_PER_YEAR,
        "period": "year",
        "indicative": True,
        "credits": FIRM_CREDITS_PER_YEAR,
        "credits_per_month": FIRM_CREDITS_PER_MONTH,
        "allowance_status": "proposed",
        "blurb": "Proposed launch plan: ~₹7,000/year including "
                 "24,000 credits granted upfront for the year (~2,000 a month average; no monthly drip yet) — enough for "
                 "~2,000 posted vouchers a month, parsing included. "
                 "Unused credits roll over and never expire; top-ups "
                 "at credit-pack rates. Proposed, not buyable today: "
                 "checkout is not live and the final price/allowance "
                 "will be confirmed in writing before any charge.",
        "features": [
            "Everything in Starter",
            "24,000 credits upfront/year (~2,000/month average, proposed) "
            "— 1 credit per voucher posted, parsing included",
            "Unused monthly credits roll over; credits never expire",
            "Top-ups at pack rates (~₹0.80–1.00 per posted voucher)",
            "Connector for your Tally PC included",
            "Proposed price ~₹7,000/year — checkout is not live yet",
        ],
    },
)

CREDIT_PACKS = (
    {"id": "pack-500", "name": "500 credits", "credits": 500,
     "price_inr": 500, "indicative": True,
     "blurb": "≈ ₹1 per posted voucher; parsing included."},
    {"id": "pack-2000", "name": "2,000 credits", "credits": 2000,
     "price_inr": 1800, "indicative": True,
     "blurb": "≈ ₹0.90 per posted voucher; parsing included."},
    {"id": "pack-5000", "name": "5,000 credits", "credits": 5000,
     "price_inr": 4000, "indicative": True,
     "blurb": "≈ ₹0.80 per posted voucher; parsing included."},
)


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
        "note": ("Checkout is live via the configured payment "
                 "provider; credits are added only after the "
                 "provider webhook confirms payment. "
                 if live else
                 "Checkout is not live yet — nothing below can be "
                 "bought today and nobody can charge you. ")
                + "Starter "
                "credits are free; the Firm allowance (2,000 "
                "credits/month, 24,000/year at ~₹7,000/year) is the "
                "concrete proposed launch allowance so you can do "
                "the maths, confirmed in writing before any charge. "
                "Until payments launch, further credits are granted "
                "by your administrator.",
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
        raise bad_request("Choose a plan or credit pack first.")
    item = find_item(item_id.strip())
    if item is None:
        raise bad_request("That plan or credit pack does not exist.")
    if item["id"] == "starter":
        return {
            "status": "already_free",
            "payments_live": payments_live(),
            "item": item,
            "message": "Starter is free — starter credits are granted "
                       "on signup (one grant per mailbox). "
                       "Nothing to pay.",
        }
    return {
        "status": "payments_not_live",
        "payments_live": payments_live(),
        "item": item,
        "message": "Payments are not live yet, so nothing was charged "
                   "and no credits were added. Until checkout "
                   "launches, ask your administrator to grant credits "
                   "to your workspace. " + support_contact()["note"],
    }
