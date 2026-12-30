"""Payment-provider slots: Razorpay + Stripe (honest until keys exist).

Nothing here can take money by default. Checkout only goes live when
ALL of these are true:

* ``PAYMENTS_LIVE=1`` is set explicitly by the operator, and
* the chosen provider's keys AND webhook secret are configured.

Otherwise checkout stays the honest ``payments_not_live`` placeholder
in :mod:`platform.billing` (HTTP 501, nothing charged or granted).

Credit-granting rule (the only path that adds paid credits): a
provider webhook whose signature verifies against the configured
webhook secret, whose amount exactly matches the catalog price, and
whose metadata names a real catalog item + workspace. Grants are
idempotent on ``<provider>:<payment_id>`` so webhook replays and
duplicate events (e.g. Razorpay ``order.paid`` + ``payment.captured``
for one payment) grant exactly once. The browser checkout callback is
never trusted to grant credits.

Env (never commit real values):
  PAYMENTS_LIVE=1                  explicit operator switch
  PAYMENT_PROVIDER=razorpay|stripe default: razorpay if configured
  RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET / RAZORPAY_WEBHOOK_SECRET
  STRIPE_SECRET_KEY / STRIPE_WEBHOOK_SECRET
  PLATFORM_PUBLIC_BASE_URL=https://app.example.com  (Stripe redirects)

Before flipping PAYMENTS_LIVE: confirm GST/tax treatment of the
catalog prices, refund policy, and provider KYC/registration — see
docs/launch-checklist.md. Prices in billing.py are indicative until
then. Stdlib only; HTTP transport is injectable for mock tests.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import billing as billing_mod
from .errors import PlatformError, bad_request

RAZORPAY_API = "https://api.razorpay.com/v1"
STRIPE_API = "https://api.stripe.com/v1"
STRIPE_TOLERANCE_SECONDS = 300


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _flag(name: str) -> bool:
    return _env(name).lower() in ("1", "true", "yes")


def provider_configured(provider: str) -> bool:
    if provider == "razorpay":
        return bool(_env("RAZORPAY_KEY_ID") and _env("RAZORPAY_KEY_SECRET")
                    and _env("RAZORPAY_WEBHOOK_SECRET"))
    if provider == "stripe":
        return bool(_env("STRIPE_SECRET_KEY")
                    and _env("STRIPE_WEBHOOK_SECRET"))
    return False


def configured_providers() -> list[str]:
    return [p for p in ("razorpay", "stripe") if provider_configured(p)]


def payments_live() -> bool:
    """True only with the explicit switch AND a configured provider."""
    return _flag("PAYMENTS_LIVE") and bool(configured_providers())


def default_provider() -> str:
    wanted = _env("PAYMENT_PROVIDER").lower()
    if wanted in ("razorpay", "stripe"):
        return wanted
    ready = configured_providers()
    return ready[0] if ready else "razorpay"


def status() -> dict:
    """Operator-facing status; never includes secret values."""
    return {
        "payments_live": payments_live(),
        "live_switch_set": _flag("PAYMENTS_LIVE"),
        "default_provider": default_provider(),
        "providers": {
            p: {"configured": provider_configured(p),
                "missing": [name for name in (
                    ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET",
                     "RAZORPAY_WEBHOOK_SECRET") if p == "razorpay"
                    else ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"))
                    if not _env(name)]}
            for p in ("razorpay", "stripe")},
        "note": ("Payments are live." if payments_live() else
                 "Payments are NOT live: checkout charges nothing "
                 "until PAYMENTS_LIVE=1 and a provider's keys + "
                 "webhook secret are configured."),
    }


# -- HTTP transport (injectable for tests) ------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _http_transport(url: str, headers: dict, body: bytes) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=body, headers=headers,
                                     method="POST")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, json.loads(
                response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
        except Exception:
            payload = {}
        return exc.code, payload


def _provider_error(provider: str, code: int) -> PlatformError:
    # Never echo provider bodies (may contain key fragments/account data).
    return PlatformError(
        "payment_provider_error",
        f"The payment provider could not start checkout (HTTP {code}). "
        "Nothing was charged; try again or contact support.", 502)


# -- checkout creation ---------------------------------------------------

def create_checkout(provider: str, workspace_id: str, item: dict,
                    transport=None) -> dict:
    """Create a provider order/session. Caller checks payments_live()."""
    transport = transport or _http_transport
    amount_paise = int(item["price_inr"]) * 100
    metadata = {"workspace_id": workspace_id, "item_id": item["id"],
                "credits": str(int(item["credits"]))}
    if provider == "razorpay":
        auth = base64.b64encode(
            f"{_env('RAZORPAY_KEY_ID')}:{_env('RAZORPAY_KEY_SECRET')}"
            .encode()).decode()
        body = json.dumps({
            "amount": amount_paise, "currency": "INR",
            "receipt": f"{workspace_id}:{item['id']}"[:40],
            "notes": metadata,
        }).encode()
        code, payload = transport(
            f"{RAZORPAY_API}/orders",
            {"Authorization": f"Basic {auth}",
             "Content-Type": "application/json"}, body)
        if code not in (200, 201) or not payload.get("id"):
            raise _provider_error(provider, code)
        return {"status": "checkout_created", "payments_live": True,
                "provider": "razorpay", "item": item,
                "razorpay": {"key_id": _env("RAZORPAY_KEY_ID"),
                             "order_id": payload["id"],
                             "amount": amount_paise, "currency": "INR",
                             "name": "TallyBridge AI",
                             "description": item["name"]},
                "message": "Complete payment in the Razorpay window. "
                           "Credits are added only after the provider "
                           "webhook confirms payment."}
    if provider == "stripe":
        base = _env("PLATFORM_PUBLIC_BASE_URL").rstrip("/")
        if not base.startswith("https://"):
            raise PlatformError(
                "payments_not_configured",
                "Stripe checkout needs PLATFORM_PUBLIC_BASE_URL set to "
                "the public https origin. Nothing was charged.", 503)
        form = {
            "mode": "payment",
            "success_url": base + "/?checkout=success",
            "cancel_url": base + "/?checkout=cancelled",
            "line_items[0][quantity]": "1",
            "line_items[0][price_data][currency]": "inr",
            "line_items[0][price_data][unit_amount]": str(amount_paise),
            "line_items[0][price_data][product_data][name]":
                f"TallyBridge AI — {item['name']}",
        }
        for key, value in metadata.items():
            form[f"metadata[{key}]"] = value
            form[f"payment_intent_data[metadata][{key}]"] = value
        code, payload = transport(
            f"{STRIPE_API}/checkout/sessions",
            {"Authorization": f"Bearer {_env('STRIPE_SECRET_KEY')}",
             "Content-Type": "application/x-www-form-urlencoded"},
            urllib.parse.urlencode(form).encode())
        if code not in (200, 201) or not payload.get("url"):
            raise _provider_error(provider, code)
        return {"status": "checkout_created", "payments_live": True,
                "provider": "stripe", "item": item,
                "checkout_url": payload["url"],
                "message": "Redirecting to Stripe checkout. Credits "
                           "are added only after the provider webhook "
                           "confirms payment."}
    raise bad_request("Unknown payment provider.")


def verify_razorpay_checkout_signature(order_id: str, payment_id: str,
                                       signature: str) -> bool:
    """Browser-callback check only — never grants credits by itself."""
    secret = _env("RAZORPAY_KEY_SECRET")
    if not secret or not order_id or not payment_id or not signature:
        return False
    expected = hmac.new(secret.encode(),
                        f"{order_id}|{payment_id}".encode(),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(signature).strip())


# -- webhook verification + parsing --------------------------------------

def _verify_razorpay_webhook(raw_body: bytes, signature: str) -> None:
    secret = _env("RAZORPAY_WEBHOOK_SECRET")
    if not secret:
        raise PlatformError("payments_not_configured",
                            "Razorpay webhook secret is not configured.",
                            503)
    expected = hmac.new(secret.encode(), raw_body,
                        hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(
            expected, str(signature).strip()):
        raise PlatformError("webhook_signature_invalid",
                            "Webhook signature verification failed.", 400)


def _verify_stripe_webhook(raw_body: bytes, signature_header: str,
                           now: float | None = None) -> None:
    secret = _env("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise PlatformError("payments_not_configured",
                            "Stripe webhook secret is not configured.", 503)
    parts = dict(p.split("=", 1) for p in str(signature_header or "")
                 .split(",") if "=" in p)
    timestamp, supplied = parts.get("t", ""), parts.get("v1", "")
    if not timestamp.isdigit() or not supplied:
        raise PlatformError("webhook_signature_invalid",
                            "Webhook signature verification failed.", 400)
    age = abs((now if now is not None else time.time()) - int(timestamp))
    if age > STRIPE_TOLERANCE_SECONDS:
        raise PlatformError("webhook_signature_invalid",
                            "Webhook timestamp is outside tolerance.", 400)
    expected = hmac.new(secret.encode(),
                        timestamp.encode() + b"." + raw_body,
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied.strip()):
        raise PlatformError("webhook_signature_invalid",
                            "Webhook signature verification failed.", 400)


def _validated_grant(provider: str, payment_id: str, metadata: dict,
                     amount_paise, currency: str) -> dict:
    """Bind a paid event to the catalog; metadata alone is not trusted."""
    item = billing_mod.find_item(str((metadata or {}).get("item_id") or ""))
    workspace_id = str((metadata or {}).get("workspace_id") or "").strip()
    if item is None or not workspace_id or not payment_id:
        raise PlatformError(
            "webhook_unmatched",
            "Paid event does not name a known item/workspace; "
            "no credits granted. Reconcile manually.", 400)
    if str(currency or "").upper() != "INR":
        raise PlatformError("webhook_unmatched",
                            "Paid event currency is not INR; "
                            "no credits granted.", 400)
    if int(amount_paise or 0) != int(item["price_inr"]) * 100:
        raise PlatformError(
            "webhook_amount_mismatch",
            "Paid amount does not match the catalog price; "
            "no credits granted. Reconcile manually.", 400)
    claimed = (metadata or {}).get("credits")
    if claimed is not None and str(claimed) != str(int(item["credits"])):
        raise PlatformError("webhook_unmatched",
                            "Paid event credit count does not match "
                            "the catalog; no credits granted.", 400)
    return {"provider": provider, "payment_id": str(payment_id),
            "workspace_id": workspace_id, "item_id": item["id"],
            "credits": int(item["credits"]),
            "amount_paise": int(amount_paise),
            "idempotency_key": f"{provider}:{payment_id}"}


def parse_webhook(provider: str, raw_body: bytes, signature: str,
                  now: float | None = None) -> dict | None:
    """Verify + normalise a webhook. Returns a grant dict for a paid
    event, or None for a verified non-granting event (ack it)."""
    if isinstance(raw_body, str):
        raw_body = raw_body.encode()
    if provider == "razorpay":
        _verify_razorpay_webhook(raw_body, signature)
    elif provider == "stripe":
        _verify_stripe_webhook(raw_body, signature, now=now)
    else:
        raise bad_request("Unknown payment provider.")
    try:
        event = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise bad_request("Webhook body must be JSON.") from None
    if not isinstance(event, dict):
        raise bad_request("Webhook body must be a JSON object.")

    if provider == "razorpay":
        if event.get("event") not in ("payment.captured", "order.paid"):
            return None
        payload = event.get("payload") or {}
        payment = ((payload.get("payment") or {}).get("entity") or {})
        order = ((payload.get("order") or {}).get("entity") or {})
        if payment.get("status") not in (None, "captured", "paid"):
            return None
        metadata = {**(order.get("notes") or {}),
                    **(payment.get("notes") or {})}
        return _validated_grant(
            provider, payment.get("id"), metadata,
            payment.get("amount"), payment.get("currency"))
    # stripe
    if event.get("type") not in ("checkout.session.completed",
                                  "payment_intent.succeeded"):
        return None
    obj = ((event.get("data") or {}).get("object") or {})
    if event.get("type") == "checkout.session.completed":
        if obj.get("payment_status") != "paid":
            return None
        payment_id = obj.get("payment_intent") or obj.get("id")
        amount = obj.get("amount_total")
    else:
        payment_id, amount = obj.get("id"), obj.get("amount_received")
        if amount is None:
            amount = obj.get("amount")
    return _validated_grant(provider, payment_id, obj.get("metadata") or {},
                            amount, obj.get("currency"))
