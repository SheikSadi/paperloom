"""Billing summary, Polar checkout, bKash/Nagad top-ups, and the Polar webhook.

The webhook is unauthenticated at the user-token layer. It fails closed when
``POLAR_WEBHOOK_SECRET`` is unset and rejects a bad or expired signature.
Every other route uses the signed-in user on the hosted desk.
"""

from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.billing.catalog import load_catalog
from app.billing.errors import BillingError
from app.billing.spend_cap import snapshot_for_settings
from app.billing.plans import PAID_PLANS
from app.billing.providers.bd_mfs import validate_topup
from app.billing.providers.polar import apply_polar_event, create_polar_checkout, verify_polar_webhook
from app.config import Settings
from app.factory import Services, get_services
from app.security.identity import current_email, current_uid, require_uid

router = APIRouter(prefix="/billing", tags=["billing"])

_MAX_WEBHOOK_BYTES = 1_000_000


class CheckoutIn(BaseModel):
    pack_id: str = Field(min_length=1, max_length=64)


class TopupIn(BaseModel):
    provider: str
    amount_bdt: int
    trx_id: str
    sender: str = ""


class ApproveIn(BaseModel):
    uid: str
    request_id: str


def format_usd(microusd: int) -> str:
    sign = "-" if microusd < 0 else ""
    value = abs(int(microusd))
    whole, frac = divmod(value, 1_000_000)
    text = f"{whole}.{frac:06d}".rstrip("0")
    if text.endswith("."):
        text += "00"
    elif len(text.split(".")[1]) < 2:
        text += "0"
    return sign + text


def _settings(services: Services) -> Settings:
    return services.settings


def _uid(services: Services) -> str:
    if services.settings.storage == "gcp":
        return require_uid()
    return current_uid.get() or "local"


def _admin_emails(settings: Settings) -> set[str]:
    return set(settings.admin_email_allowlist)


def _require_admin(settings: Settings) -> str:
    email = (current_email.get() or "").strip().lower()
    allowed = _admin_emails(settings)
    if not allowed or not email or email not in allowed:
        raise HTTPException(status_code=403, detail="Admin approval is required.")
    return email


def _http(exc: BillingError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _success_url(settings: Settings) -> str | None:
    base = (settings.public_app_url or "").strip().rstrip("/")
    if not base:
        return None
    parsed = urlparse(base)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    return f"{base}/settings#billing"


def _public_summary(account: dict, services: Services) -> dict[str, object]:
    settings = services.settings
    local = settings.storage != "gcp"
    catalog = load_catalog(settings.polar_product_map_json)
    balance = int(account.get("credit_balance_microusd") or 0)
    used = int(account.get("daily_free_turns_used") or 0)
    raw_limit = account.get("daily_free_turns_limit")
    limit = int(settings.free_daily_managed_turns if raw_limit is None else raw_limit)
    email = (current_email.get() or "").strip().lower()
    plan = str(account.get("plan") or ("local" if local else "free"))
    if local:
        mode = "local"
    elif email and email in settings.gemini_email_allowlist:
        mode = "allowlist"
    elif plan in PAID_PLANS or balance > 0:
        mode = "credits"
    else:
        mode = "free"
    events = []
    for item in account.get("usage_events") or []:
        if not isinstance(item, dict):
            continue
        cost = int(item.get("cost_microusd") or 0)
        events.append(
            {
                "id": item.get("id"),
                "created_at": item.get("created_at"),
                "kind": item.get("kind"),
                "model": item.get("model") or "",
                "input_tokens": int(item.get("input_tokens") or 0),
                "output_tokens": int(item.get("output_tokens") or 0),
                "cost_microusd": cost,
                "cost_usd": format_usd(cost),
            }
        )
    ledger = []
    for item in account.get("credit_ledger") or []:
        if not isinstance(item, dict):
            continue
        amount = int(item.get("amount_microusd") or 0)
        ledger.append(
            {
                "id": item.get("id"),
                "created_at": item.get("created_at"),
                "amount_microusd": amount,
                "amount_usd": format_usd(amount),
                "reason": item.get("reason") or item.get("source") or "",
                "source": item.get("source") or "",
            }
        )
    topups = []
    for item in account.get("topup_requests") or []:
        if not isinstance(item, dict):
            continue
        topups.append(
            {
                "id": item.get("id"),
                "provider": item.get("provider"),
                "amount_bdt": int(item.get("amount_bdt") or 0),
                "trx_id": item.get("trx_id"),
                "status": item.get("status"),
                "created_at": item.get("created_at"),
            }
        )
    return {
        "mode": mode,
        "plan": plan,
        "subscription_status": account.get("subscription_status") or "none",
        "credit_balance_microusd": balance,
        "credit_balance_usd": format_usd(balance),
        "daily_free_turns_used": used,
        "daily_free_turns_limit": limit,
        "daily_free_turns_remaining": max(0, limit - used),
        "allowlist_turns_used": int(account.get("allowlist_turns_used") or 0),
        "allowlist_turns_limit": int(settings.allowlist_daily_managed_turns),
        "current_period_end": account.get("current_period_end"),
        "message": "Self-hosted local mode — unlimited local usage" if local else None,
        "packs": [
            {
                "id": item.pack_id,
                "label": item.label,
                "microusd": item.microusd,
                "usd": format_usd(item.microusd),
                "checkout_ready": item.checkout_ready,
                "kind": item.kind,
            }
            for item in catalog.credits()
        ],
        "plans": [
            {
                "id": item.pack_id,
                "label": item.label,
                "plan": item.plan,
                "checkout_ready": item.checkout_ready,
            }
            for item in catalog.subscriptions()
        ],
        "usage_events": events,
        "ledger": ledger,
        "topups": topups,
        "usage": {
            "input_tokens": sum(int(item.get("input_tokens") or 0) for item in events),
            "output_tokens": sum(int(item.get("output_tokens") or 0) for item in events),
            "events": len(account.get("usage_events") or []),
        },
        **(
            snapshot_for_settings(settings, None)
            if local
            else snapshot_for_settings(settings, account.get("managed_spend") if isinstance(account.get("managed_spend"), dict) else None)
        ),
    }


@router.get("/summary")
async def billing_summary(services: Services = Depends(get_services)) -> dict[str, object]:
    uid = _uid(services)
    try:
        account = await services.billing.get_account_billing(uid)
    except BillingError as exc:
        from app.billing.spend_cap import ManagedSpendUnavailable

        if isinstance(exc, ManagedSpendUnavailable):
            raise HTTPException(status_code=503, detail=exc.payload) from exc
        raise _http(exc) from exc
    except Exception as exc:
        if services.settings.storage == "gcp":
            from app.billing.spend_cap import unavailable_payload

            raise HTTPException(status_code=503, detail=unavailable_payload()) from exc
        raise
    return _public_summary(account, services)


@router.post("/checkout")
async def billing_checkout(
    body: CheckoutIn,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    if services.settings.storage != "gcp":
        raise HTTPException(status_code=501, detail="Checkout is available on the hosted desk.")
    uid = _uid(services)
    catalog = load_catalog(services.settings.polar_product_map_json)
    item = catalog.get(body.pack_id.strip())
    if item is None or item.kind not in {"credits", "subscription"}:
        raise HTTPException(status_code=400, detail="Unknown pack.")
    try:
        url = await create_polar_checkout(
            access_token=services.settings.polar_access_token,
            api_base=services.settings.polar_api_base,
            item=item,
            uid=uid,
            success_url=_success_url(services.settings),
        )
    except BillingError as exc:
        raise _http(exc) from exc
    return {"url": url, "pack_id": item.pack_id}


@router.post("/bd-topup")
async def bd_topup(body: TopupIn, services: Services = Depends(get_services)) -> dict[str, object]:
    uid = _uid(services)
    try:
        fields = validate_topup(
            provider=body.provider,
            amount_bdt=body.amount_bdt,
            trx_id=body.trx_id,
            sender=body.sender,
            bdt_per_usd=float(services.settings.bdt_per_usd),
        )
        created = await services.billing.create_topup(uid, **fields)
    except BillingError as exc:
        raise _http(exc) from exc
    return {
        "id": created.get("id"),
        "status": created.get("status"),
        "provider": created.get("provider"),
        "amount_bdt": created.get("amount_bdt"),
        "amount_microusd": created.get("amount_microusd"),
    }


@router.post("/admin/approve-topup")
async def approve_topup(body: ApproveIn, services: Services = Depends(get_services)) -> dict[str, object]:
    admin = _require_admin(services.settings)
    try:
        result = await services.billing.approve_topup(body.uid.strip(), body.request_id.strip(), admin_email=admin)
    except BillingError as exc:
        raise _http(exc) from exc
    return {
        "ok": True,
        "status": result.get("status") or "approved",
        "idempotent": bool(result.get("idempotent")),
        "balance_microusd": int(result.get("balance_microusd") or 0),
        "amount_microusd": int(result.get("amount_microusd") or 0),
    }


async def _polar(request: Request, services: Services) -> dict[str, object]:
    body = await request.body()
    if len(body) > _MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Polar webhook body is too large.")
    try:
        event = verify_polar_webhook(body, dict(request.headers), services.settings.polar_webhook_secret)
        result = await apply_polar_event(
            services.billing,
            event,
            load_catalog(services.settings.polar_product_map_json),
        )
    except BillingError as exc:
        raise _http(exc) from exc
    return {"ok": True, "metering": services.billing_enabled, "applied": bool(result.get("applied"))}


@router.post("/webhooks/polar")
async def polar_webhook(request: Request, services: Services = Depends(get_services)) -> dict[str, object]:
    return await _polar(request, services)


@router.post("/polar/webhook")
async def polar_webhook_legacy(
    request: Request,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    return await _polar(request, services)
