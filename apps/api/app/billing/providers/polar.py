"""Polar.sh checkout and Standard Webhooks verification.

The signed payload is ``{webhook-id}.{webhook-timestamp}.{raw body}``. The
secret is HMAC-SHA256 key material, either raw or ``whsec_`` plus standard
base64, which is how the Standard Webhooks spec encodes it. Comparison is
constant-time. Timestamps older or newer than 300 seconds are rejected.
An empty secret fails closed.
"""

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from app.billing.catalog import Catalog, CatalogItem
from app.billing.errors import BillingError
from app.billing.plans import PAID_PLANS
from app.billing.secrets import is_configured_secret
from app.security.http import ssrf_async_client

TOLERANCE_SECONDS = 300
POLAR_HOSTS = frozenset({"api.polar.sh", "sandbox-api.polar.sh"})
_PAID_STATUSES = frozenset({"active"})


class WebhookVerificationError(BillingError):
    pass


def _header(headers: Mapping[str, str], name: str) -> str:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value.strip()
    return ""


def _secret_bytes(secret: str) -> bytes:
    raw = secret.strip()
    if raw.startswith("whsec_"):
        encoded = raw[len("whsec_") :]
        pad = "=" * (-len(encoded) % 4)
        try:
            decoded = base64.b64decode(encoded + pad, validate=True)
        except Exception as exc:
            raise WebhookVerificationError(401, "Polar webhook signature was rejected.") from exc
        if not decoded:
            raise WebhookVerificationError(401, "Polar webhook signature was rejected.")
        return decoded
    return raw.encode("utf-8")


def _signatures(header: str) -> list[bytes]:
    found: list[bytes] = []
    for part in header.split():
        version, separator, encoded = part.partition(",")
        if separator != "," or version != "v1" or not encoded:
            continue
        pad = "=" * (-len(encoded) % 4)
        try:
            found.append(base64.b64decode(encoded + pad, validate=True))
        except Exception:
            continue
    return found


def verify_polar_webhook(
    body: bytes,
    headers: Mapping[str, str],
    secret: str | None,
    *,
    now: float | None = None,
    tolerance_seconds: int = TOLERANCE_SECONDS,
) -> dict[str, Any]:
    """Return the JSON event after the signature and timestamp check."""

    if not is_configured_secret(secret):
        raise WebhookVerificationError(503, "POLAR_WEBHOOK_SECRET is not configured.")
    webhook_id = _header(headers, "webhook-id")
    timestamp = _header(headers, "webhook-timestamp")
    signature = _header(headers, "webhook-signature")
    if not webhook_id or not timestamp or not signature:
        raise WebhookVerificationError(401, "Polar webhook signature was rejected.")
    try:
        issued = int(timestamp)
    except ValueError as exc:
        raise WebhookVerificationError(401, "Polar webhook signature was rejected.") from exc
    current = time.time() if now is None else float(now)
    if abs(current - issued) > tolerance_seconds:
        raise WebhookVerificationError(403, "Polar webhook timestamp is outside the replay window.")
    signed = webhook_id.encode("utf-8") + b"." + timestamp.encode("utf-8") + b"." + body
    try:
        key = _secret_bytes(secret or "")
    except WebhookVerificationError:
        raise
    expected = hmac.new(key, signed, hashlib.sha256).digest()
    presented = _signatures(signature)
    if not presented or not any(hmac.compare_digest(expected, item) for item in presented):
        raise WebhookVerificationError(401, "Polar webhook signature was rejected.")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WebhookVerificationError(400, "Polar webhook body was not JSON.") from exc
    if not isinstance(payload, dict):
        raise WebhookVerificationError(400, "Polar webhook body was not JSON.")
    payload["_webhook_id"] = webhook_id
    payload["_webhook_timestamp"] = issued
    return payload


def _coerce_unix(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        # A timestamp with no offset is UTC. fromisoformat would otherwise
        # treat it as the server's local zone, which Cloud Run does not promise.
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    return None


def subscription_event_time(data: Mapping[str, Any], webhook_timestamp: object) -> int | None:
    """Prefer the Polar object's modified_at or updated_at, then the webhook time."""

    for key in ("modified_at", "updated_at"):
        parsed = _coerce_unix(data.get(key))
        if parsed is not None:
            return parsed
    return _coerce_unix(webhook_timestamp)


def idempotency_key(prefix: str, raw: str) -> str:
    cleaned = "".join(ch for ch in raw if ch.isalnum() or ch in "._-")[:80]
    if len(cleaned) < 8:
        cleaned = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    key = f"{prefix}-{cleaned}"
    return key[:128]


def _uid_from(data: Mapping[str, Any]) -> str:
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    candidates = [
        metadata.get("uid") if isinstance(metadata, dict) else None,
        metadata.get("user_id") if isinstance(metadata, dict) else None,
        data.get("external_customer_id"),
        customer.get("external_id") if isinstance(customer, dict) else None,
        customer.get("external_customer_id") if isinstance(customer, dict) else None,
    ]
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def _product_id(data: Mapping[str, Any]) -> str:
    if isinstance(data.get("product_id"), str):
        return data["product_id"]
    product = data.get("product")
    if isinstance(product, dict) and isinstance(product.get("id"), str):
        return product["id"]
    return ""


def polar_api_base(base: str) -> str:
    parsed = urlparse((base or "").strip() or "https://api.polar.sh")
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in POLAR_HOSTS or parsed.username or parsed.password:
        raise BillingError(503, "Polar API host is not allowed.")
    return f"https://{host}"


async def create_polar_checkout(
    *,
    access_token: str,
    api_base: str,
    item: CatalogItem,
    uid: str,
    success_url: str | None,
    client: Any | None = None,
) -> str:
    if not is_configured_secret(access_token):
        raise BillingError(503, "POLAR_ACCESS_TOKEN is not configured.")
    if not item.product_id:
        raise BillingError(503, "That pack is not configured for checkout.")
    base = polar_api_base(api_base)
    payload: dict[str, Any] = {
        "products": [item.product_id],
        "metadata": {"uid": uid},
        "external_customer_id": uid,
    }
    if success_url and success_url.startswith("https://"):
        payload["success_url"] = success_url
    owns_client = client is None
    http = client or ssrf_async_client(timeout=httpx.Timeout(20.0, connect=8.0))
    try:
        response = await http.post(
            f"{base}/v1/checkouts/",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
    except Exception as exc:
        raise BillingError(502, "Polar checkout could not be created.") from exc
    finally:
        if owns_client:
            await http.aclose()
    if response.status_code >= 400:
        raise BillingError(502, "Polar checkout could not be created.")
    try:
        body = response.json()
    except Exception as exc:
        raise BillingError(502, "Polar checkout could not be created.") from exc
    url = ""
    if isinstance(body, dict):
        candidate = body.get("url") or body.get("checkout_url")
        if isinstance(candidate, str):
            url = candidate
    if not url.startswith("https://"):
        raise BillingError(502, "Polar checkout did not return a URL.")
    return url


async def apply_polar_event(ledger: Any, event: dict[str, Any], catalog: Catalog) -> dict[str, Any]:
    """Grant credits or update the plan. Replays of the same external id no-op."""

    event_type = str(event.get("type") or "")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    webhook_id = str(event.get("_webhook_id") or "")
    uid = _uid_from(data)
    if event_type == "order.paid":
        if not uid:
            raise BillingError(400, "Polar order is missing a user id.")
        order_id = str(data.get("id") or webhook_id or "order")
        item = catalog.by_product_id(_product_id(data))
        amount = item.microusd if item and item.kind == "credits" else 0
        result = await ledger.grant_credits(
            uid,
            amount,
            idempotency_key("polar-order", order_id),
            "polar",
            order_id,
            {"event": event_type, "product_id": _product_id(data), "webhook_id": webhook_id},
        )
        result["applied"] = amount > 0
        return result
    if event_type in {
        "subscription.active",
        "subscription.updated",
        "subscription.canceled",
        "subscription.revoked",
    }:
        if not uid:
            raise BillingError(400, "Polar subscription is missing a user id.")
        status = str(data.get("status") or "").strip().lower()
        if event_type == "subscription.canceled":
            status = status or "canceled"
        elif event_type == "subscription.revoked":
            status = status or "revoked"
        elif event_type == "subscription.active":
            status = status or "active"
        item = catalog.by_product_id(_product_id(data))
        if status in _PAID_STATUSES and item and item.kind == "subscription" and item.plan in PAID_PLANS:
            plan = item.plan
        else:
            plan = "free"
        customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
        customer_id = str(data.get("customer_id") or customer.get("id") or "")
        period_end = data.get("current_period_end")
        if not isinstance(period_end, str):
            period_end = None
        sub_id = str(data.get("id") or webhook_id or "subscription")
        # Each delivery has its own webhook id so a later cancel still applies.
        # A replay of the same delivery hits the same key.
        key_source = webhook_id or f"{event_type}-{sub_id}-{status}"
        event_unix = subscription_event_time(data, event.get("_webhook_timestamp"))
        result = await ledger.update_subscription(
            uid,
            plan,
            status or "none",
            customer_id,
            period_end,
            idempotency_key("polar-sub", key_source),
            event_time=event_unix,
        )
        result["applied"] = not bool(result.get("ignored"))
        return result
    if webhook_id and uid:
        await ledger.grant_credits(
            uid,
            0,
            idempotency_key("polar-event", webhook_id),
            "polar",
            webhook_id,
            {"event": event_type, "ignored": True},
        )
    return {"applied": False, "ignored": event_type or "unknown"}
