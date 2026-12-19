"""Billing summary, Polar checkout, bKash/Nagad top-ups, and the Polar webhook.

The webhook is unauthenticated at the user-token layer. It fails closed when
``POLAR_WEBHOOK_SECRET`` is unset and rejects a bad or expired signature.
Every other route uses the signed-in user on the hosted desk.
"""

from urllib.parse import urlparse

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from app.billing.actions import (
    ActionError,
    action_signing_secret,
    approve_pending_topup,
    confirm_error_html,
    confirm_form_html,
    confirm_result_html,
    load_topup,
    parse_slack_payload,
    post_slack_response,
    slack_action_value,
    slack_status_text,
    slack_user,
    topup_view,
    verify_slack_signature,
    verify_topup_action,
)
from app.billing.catalog import CatalogItem, load_catalog
from app.billing.errors import BillingError
from app.billing.notify import notify_new_topup
from app.billing.secrets import is_configured_secret
from app.billing.spend_cap import BYOK_SETTINGS_PATH, LOCAL_SETUP_URL, snapshot_for_settings
from app.billing.plans import PAID_PLANS
from app.billing.providers.bd_mfs import merchant_number, microusd_to_bdt, validate_topup
from app.billing.providers.polar import apply_polar_event, create_polar_checkout, verify_polar_webhook
from app.config import Settings
from app.factory import Services, get_services
from app.security.identity import current_email, current_uid, require_uid

router = APIRouter(prefix="/billing", tags=["billing"])

_MAX_WEBHOOK_BYTES = 1_000_000
_CONFIRM_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class CheckoutIn(BaseModel):
    pack_id: str = Field(min_length=1, max_length=64)


class TopupIn(BaseModel):
    provider: str
    amount_bdt: int | None = None
    pack_id: str | None = Field(default=None, max_length=64)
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
        "packs": [_public_pack(item, settings) for item in catalog.credits()],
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
            else snapshot_for_settings(settings, _spend_state(account))
        ),
        **_payment_rails(settings, catalog),
    }


def _spend_state(account: dict) -> dict | None:
    state = account.get("managed_spend") if isinstance(account.get("managed_spend"), dict) else None
    if state is None:
        return None
    merged = dict(state)
    merged["credit_balance_microusd"] = int(account.get("credit_balance_microusd") or 0)
    return merged


def _public_pack(item: CatalogItem, settings: Settings) -> dict[str, object]:
    amount_bdt = 0
    try:
        amount_bdt = microusd_to_bdt(item.microusd, float(settings.bdt_per_usd))
    except BillingError:
        amount_bdt = 0
    return {
        "id": item.pack_id,
        "label": item.label,
        "microusd": item.microusd,
        "usd": format_usd(item.microusd),
        "amount_bdt": amount_bdt,
        "checkout_ready": item.checkout_ready,
        "kind": item.kind,
    }


def _payment_rails(settings: Settings, catalog) -> dict[str, object]:
    polar_ready = is_configured_secret(settings.polar_access_token) and any(
        item.checkout_ready for item in catalog.credits()
    )
    bkash = merchant_number(settings.bkash_merchant_number)
    nagad = merchant_number(settings.nagad_merchant_number)
    return {
        "polar_enabled": polar_ready,
        "polar_message": None
        if polar_ready
        else (
            "Card checkout is not configured on this desk yet. "
            "Use bKash or Nagad, your own API key, or run PaperLoom locally."
        ),
        "bkash_enabled": bool(bkash),
        "nagad_enabled": bool(nagad),
        "bkash_merchant_number": bkash or None,
        "nagad_merchant_number": nagad or None,
        "bdt_per_usd": float(settings.bdt_per_usd),
        "byok_settings_path": BYOK_SETTINGS_PATH,
        "local_setup_url": LOCAL_SETUP_URL,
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


@router.get("/options")
async def billing_options(services: Services = Depends(get_services)) -> dict[str, object]:
    """Pack catalog and payment-rail status for the Buy more credits modal."""

    summary = await billing_summary(services)
    return {
        "mode": summary.get("mode"),
        "credit_balance_microusd": summary.get("credit_balance_microusd"),
        "credit_balance_usd": summary.get("credit_balance_usd"),
        "managed_spend_usd": summary.get("managed_spend_usd"),
        "managed_spend_cap_usd": summary.get("managed_spend_cap_usd"),
        "managed_spend_block_usd": summary.get("managed_spend_block_usd"),
        "managed_spend_blocked": summary.get("managed_spend_blocked"),
        "packs": summary.get("packs"),
        "polar_enabled": summary.get("polar_enabled"),
        "polar_message": summary.get("polar_message"),
        "bkash_enabled": summary.get("bkash_enabled"),
        "nagad_enabled": summary.get("nagad_enabled"),
        "bkash_merchant_number": summary.get("bkash_merchant_number"),
        "nagad_merchant_number": summary.get("nagad_merchant_number"),
        "bdt_per_usd": summary.get("bdt_per_usd"),
        "byok_settings_path": summary.get("byok_settings_path"),
        "local_setup_url": summary.get("local_setup_url"),
        "topups": summary.get("topups"),
    }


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
    if not is_configured_secret(services.settings.polar_access_token) or not item.product_id:
        raise HTTPException(status_code=503, detail=_polar_unconfigured_payload())
    try:
        url = await create_polar_checkout(
            access_token=services.settings.polar_access_token,
            api_base=services.settings.polar_api_base,
            item=item,
            uid=uid,
            success_url=_success_url(services.settings),
        )
    except BillingError as exc:
        if exc.status_code == 503:
            raise HTTPException(status_code=503, detail=_polar_unconfigured_payload(exc.detail)) from exc
        raise _http(exc) from exc
    return {"url": url, "pack_id": item.pack_id}


def _polar_unconfigured_payload(message: str | None = None) -> dict[str, object]:
    return {
        "code": "polar_unconfigured",
        "message": message
        or (
            "Card checkout is not configured on this desk yet. "
            "Use bKash or Nagad, your own API key, or run PaperLoom locally."
        ),
        "actions": ["buy_credits", "byok", "run_locally"],
        "byok_settings_path": BYOK_SETTINGS_PATH,
        "local_setup_url": LOCAL_SETUP_URL,
    }


@router.post("/bd-topup")
async def bd_topup(
    body: TopupIn,
    background_tasks: BackgroundTasks,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    uid = _uid(services)
    try:
        amount_bdt = _topup_amount_bdt(body, services.settings)
        fields = validate_topup(
            provider=body.provider,
            amount_bdt=amount_bdt,
            trx_id=body.trx_id,
            sender=body.sender,
            bdt_per_usd=float(services.settings.bdt_per_usd),
        )
        created = await services.billing.create_topup(
            uid,
            email=(current_email.get() or "").strip(),
            **fields,
        )
    except BillingError as exc:
        raise _http(exc) from exc
    background_tasks.add_task(
        notify_new_topup,
        services.settings,
        uid=uid,
        email=(current_email.get() or "").strip(),
        request=dict(created),
    )
    return {
        "id": created.get("id"),
        "status": created.get("status"),
        "provider": created.get("provider"),
        "amount_bdt": created.get("amount_bdt"),
        "amount_microusd": created.get("amount_microusd"),
        "amount_usd": format_usd(int(created.get("amount_microusd") or 0)),
    }


def _topup_amount_bdt(body: TopupIn, settings: Settings) -> int:
    pack_id = (body.pack_id or "").strip()
    if pack_id:
        item = load_catalog(settings.polar_product_map_json).get(pack_id)
        if item is None or item.kind != "credits":
            raise BillingError(400, "Unknown pack.")
        return microusd_to_bdt(item.microusd, float(settings.bdt_per_usd))
    if body.amount_bdt is None:
        raise BillingError(400, "Amount must be a whole number of BDT.")
    return int(body.amount_bdt)


def _action_http(exc: ActionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("/slack/interact")
async def slack_interact(
    request: Request,
    background_tasks: BackgroundTasks,
    services: Services = Depends(get_services),
) -> JSONResponse:
    body = await request.body()
    if len(body) > _MAX_WEBHOOK_BYTES:
        raise HTTPException(status_code=413, detail="Slack payload is too large.")
    try:
        verify_slack_signature(
            secret=services.settings.slack_signing_secret,
            timestamp=request.headers.get("x-slack-request-timestamp") or "",
            signature=request.headers.get("x-slack-signature") or "",
            body=body,
        )
        payload = parse_slack_payload(body)
    except ActionError as exc:
        raise _action_http(exc) from exc
    user_id, username = slack_user(payload)
    allowed = services.settings.slack_admin_user_id_allowlist
    if not allowed:
        return JSONResponse(
            {
                "response_type": "ephemeral",
                "replace_original": False,
                "text": "Slack top-up approval is not configured. Set SLACK_ADMIN_USER_IDS.",
            }
        )
    if user_id not in allowed:
        return JSONResponse(
            {
                "response_type": "ephemeral",
                "replace_original": False,
                "text": "You are not allowed to approve PaperLoom top-ups.",
            }
        )
    parsed = slack_action_value(payload)
    if parsed is None:
        return JSONResponse({"ok": True})
    uid, request_id = parsed
    try:
        topup = await load_topup(services.billing, uid, request_id)
        result = await approve_pending_topup(
            services.billing,
            uid,
            request_id,
            admin_email=f"slack:{user_id or username}",
        )
        refreshed = await load_topup(services.billing, uid, request_id)
    except (ActionError, BillingError) as exc:
        return JSONResponse(
            {
                "response_type": "ephemeral",
                "replace_original": False,
                "text": str(exc.detail),
            }
        )
    details = topup_view(refreshed or topup, uid=uid, email=str((refreshed or topup).get("email") or ""))
    text = slack_status_text(
        username=username,
        details=details,
        idempotent=bool(result.get("idempotent")),
    )
    response_url = str(payload.get("response_url") or "")
    if response_url:
        background_tasks.add_task(post_slack_response, response_url, text)
    return JSONResponse({"replace_original": True, "text": text})


async def _confirm_token(request: Request) -> str:
    if request.method == "GET":
        return (request.query_params.get("token") or "").strip()
    form = await request.form()
    return str(form.get("token") or request.query_params.get("token") or "").strip()


def _confirm_html(content: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(content, status_code=status_code, headers=_CONFIRM_HEADERS)


@router.get("/topup/confirm")
async def topup_confirm_get(request: Request, services: Services = Depends(get_services)) -> HTMLResponse:
    token = (request.query_params.get("token") or "").strip()
    try:
        claims = verify_topup_action(action_signing_secret(services.settings), token)
        topup = await load_topup(services.billing, claims["uid"], claims["request_id"])
    except ActionError as exc:
        return _confirm_html(confirm_error_html(exc.detail), status_code=exc.status_code)
    details = topup_view(topup, uid=claims["uid"])
    return _confirm_html(confirm_form_html(details, token))


@router.post("/topup/confirm")
async def topup_confirm_post(request: Request, services: Services = Depends(get_services)) -> HTMLResponse:
    token = await _confirm_token(request)
    try:
        claims = verify_topup_action(action_signing_secret(services.settings), token)
        result = await approve_pending_topup(
            services.billing,
            claims["uid"],
            claims["request_id"],
            admin_email="email-confirm",
        )
        topup = await load_topup(services.billing, claims["uid"], claims["request_id"])
    except ActionError as exc:
        return _confirm_html(confirm_error_html(exc.detail), status_code=exc.status_code)
    details = topup_view(topup, uid=claims["uid"])
    return _confirm_html(confirm_result_html(details, idempotent=bool(result.get("idempotent"))))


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
