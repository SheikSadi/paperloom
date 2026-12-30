"""BYOK settings. Secret values are stored, never returned or logged."""

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import httpx

from app.agent.access import authorize_managed_gemini
from app.agent.llm import resolve_gemini_model
from app.billing.metering import actual_turn_microusd, open_smoke_reservation
from app.billing.router import format_usd
from app.billing.spend_cap import (
    open_managed_spend_hold,
    settle_managed_spend_hold,
    snapshot_for_settings,
    unavailable_snapshot,
)
from app.factory import Services, get_services
from app.security.identity import current_uid, require_uid
from app.security.smoke import SmokeResult, smoke_test_llm
from app.security.ssrf import SSRFError
from app.settings.defaults import resolve_model, resolve_provider

router = APIRouter(prefix="/settings", tags=["settings"])


async def _finish_smoke(
    services: Services,
    uid: str,
    reservation_id: str,
    model: str,
    result: object | None,
    spend_hold_id: str | None = None,
) -> None:
    """Settle a smoke hold even when the request task is cancelled."""

    async def _cleanup() -> None:
        input_tokens = int(getattr(result, "input_tokens", 0) or 0) if result is not None else 0
        output_tokens = int(getattr(result, "output_tokens", 0) or 0) if result is not None else 0
        ok = bool(getattr(result, "ok", False)) if result is not None else False
        if ok or input_tokens or output_tokens:
            from app.billing.spend_cap import stored_hold_prices

            cost = actual_turn_microusd(
                services,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                web_calls=0,
                x_calls=0,
                prices=await stored_hold_prices(services, spend_hold_id, model),
            )
            if cost <= 0:
                cost = 1
            await services.billing.reconcile_reservation(
                uid,
                reservation_id,
                cost,
                {
                    "kind": "managed_smoke",
                    "model": model,
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                },
            )
            return
        await services.billing.release_reservation(uid, reservation_id, "smoke_failed")

    task = asyncio.create_task(_cleanup())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


_BASE = "llm.base_url"
_KEY = "llm.api_key"
_MODEL = "llm.model"
_PROVIDER = "llm.provider"
_EXA = "exa.api_key"
_X = "x.bearer_token"


class SettingsUpdate(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    exa_api_key: str | None = None
    x_bearer_token: str | None = None


class SmokeIn(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = Field(default=None)


def _hint(value: str | None) -> str | None:
    if not value:
        return None
    if len(value) < 8:
        return "••••"
    return f"••••{value[-4:]}"


async def _view(services: Services) -> dict[str, object]:
    base_url = await services.vault.get(_BASE) or services.settings.default_base_url
    provider = resolve_provider(await services.vault.get(_PROVIDER), services.settings.storage)
    model = resolve_model(await services.vault.get(_MODEL), provider=provider, settings=services.settings)
    has_key, key_hint = await _secret_status(services, _KEY)
    has_exa, exa_hint = await _secret_status(services, _EXA)
    has_x, x_hint = await _secret_status(services, _X)
    view: dict[str, object] = {
        "storage": services.settings.storage,
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "has_api_key": has_key,
        "api_key_hint": key_hint,
        "has_exa_api_key": has_exa,
        "exa_api_key_hint": exa_hint,
        "has_x_bearer_token": has_x,
        "x_bearer_token_hint": x_hint,
        "billing_enabled": services.billing_enabled,
        "usage": {"input_tokens": 0, "output_tokens": 0, "events": 0},
    }
    try:
        summary = await services.billing.summary(current_uid.get() or "local")
    except Exception:
        summary = None
    if summary is not None:
        view["usage"] = {
            "input_tokens": summary.input_tokens,
            "output_tokens": summary.output_tokens,
            "events": summary.events,
        }
    if services.settings.storage == "gcp":
        try:
            account = await services.billing.get_account_billing(current_uid.get() or "")
            spend = account.get("managed_spend") if isinstance(account.get("managed_spend"), dict) else None
            if isinstance(spend, dict):
                spend = {**spend, "credit_balance_microusd": int(account.get("credit_balance_microusd") or 0)}
            view.update(snapshot_for_settings(services.settings, spend))
            balance = int(account.get("credit_balance_microusd") or 0)
            view["credit_balance_usd"] = format_usd(balance)
            view["credit_balance_microusd"] = balance
        except Exception:
            view.update(unavailable_snapshot(services.settings))
    else:
        view.update(snapshot_for_settings(services.settings, None))
    return view


async def _secret_status(services: Services, name: str) -> tuple[bool, str | None]:
    """Last-4 hints are only for a key this user saved.

    A platform Exa or X key is configured, but its suffix stays off the response.
    """

    origin = getattr(services.vault, "secret_origin", None)
    hint_of = getattr(services.vault, "user_secret_hint", None)
    if services.settings.storage == "gcp" and origin is not None and hint_of is not None:
        kind = await origin(name)
        if kind == "platform":
            return True, None
        if kind == "user":
            return True, await hint_of(name)
        if kind == "none":
            return False, None
    value = await services.vault.get(name)
    return bool(value), _hint(value)


async def _apply_secret(services: Services, name: str, value: str | None) -> None:
    """None keeps the stored value. An empty string clears it."""

    if value is None:
        return
    if value.strip() == "":
        # Store an empty row so a process environment variable cannot resurrect the secret.
        await services.vault.put(name, "")
        return
    await services.vault.put(name, value.strip())


@router.get("")
async def read_settings(services: Services = Depends(get_services)) -> dict[str, object]:
    return await _view(services)


@router.put("")
async def write_settings(
    body: SettingsUpdate,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    if body.provider is not None:
        provider = body.provider.strip().lower()
        if provider not in {"openai", "gemini"}:
            provider = resolve_provider(None, services.settings.storage)
        await services.vault.put(_PROVIDER, provider)
    if body.base_url is not None:
        await services.vault.put(_BASE, body.base_url.strip())
    if body.model is not None:
        model = body.model.strip()
        provider_now = resolve_provider(
            body.provider or await services.vault.get(_PROVIDER),
            services.settings.storage,
        )
        if provider_now == "gemini":
            model = resolve_gemini_model(model)
        await services.vault.put(_MODEL, model)
    await _apply_secret(services, _KEY, body.api_key)
    await _apply_secret(services, _EXA, body.exa_api_key)
    await _apply_secret(services, _X, body.x_bearer_token)
    return await _view(services)


@router.post("/smoke-test")
async def smoke_test(
    body: SmokeIn,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    provider = resolve_provider(
        body.provider or await services.vault.get(_PROVIDER),
        services.settings.storage,
    )
    base_url = (body.base_url or await services.vault.get(_BASE) or services.settings.default_base_url).strip()
    model = resolve_model(
        body.model or await services.vault.get(_MODEL),
        provider=provider,
        settings=services.settings,
    )
    api_key = body.api_key.strip() if body.api_key and body.api_key.strip() else await services.vault.get(_KEY) or ""
    if provider == "gemini" and services.settings.storage == "gcp":
        from app.agent.llm import smoke_managed_gemini

        spend_hold_id = await open_managed_spend_hold(services, model=model, kind="managed_smoke")
        reservation_id = None
        billing_uid = require_uid()
        result = None
        try:
            model = await authorize_managed_gemini(services, model)
            reservation_id = await open_smoke_reservation(services, model)
            result = await smoke_managed_gemini(services.settings, model)
        except Exception:
            await settle_managed_spend_hold(
                services, billing_uid, spend_hold_id, 0, release=True, reason="smoke_failed"
            )
            raise
        finally:
            if reservation_id:
                await _finish_smoke(services, billing_uid, reservation_id, model, result, spend_hold_id)
        assert result is not None
        cost = 0
        if result.ok or result.input_tokens or result.output_tokens:
            from app.billing.spend_cap import stored_hold_prices

            cost = actual_turn_microusd(
                services,
                model=model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                web_calls=0,
                x_calls=0,
                prices=await stored_hold_prices(services, spend_hold_id, model),
            )
        await settle_managed_spend_hold(
            services,
            billing_uid,
            spend_hold_id,
            cost,
            release=cost <= 0,
            reason="smoke_failed" if cost <= 0 else "settled",
        )
        return {"ok": result.ok, "method": result.method, "detail": result.detail}
    try:
        result: SmokeResult = await smoke_test_llm(
            base_url,
            api_key,
            model,
            provider=provider,
            allow_local=services.settings.storage == "local",
        )
    except SSRFError as exc:
        return {"ok": False, "method": "ssrf", "detail": str(exc), "reason": exc.reason}
    except httpx.HTTPError:
        return {"ok": False, "method": "network", "detail": "Could not connect to the provider."}
    return {"ok": result.ok, "method": result.method, "detail": result.detail}
