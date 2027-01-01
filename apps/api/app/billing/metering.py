"""Managed-tier price table and reserve / reconcile helpers.

List prices are micro-USD per 1,000,000 tokens before ``MANAGED_MARGIN_PCT``.
Hosted Exa and X calls add a fixed micro-USD fee only when the platform key
is the one that actually ran. A turn reserves the estimated maximum, then
reconciles the measured tokens and tool calls. A provider error releases the
whole reservation.
"""

import json
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from app.agent.access import turn_billing_mode
from app.agent.llm import DEFAULT_MODEL, resolve_gemini_model
from app.agent.react import MAX_STEPS
from app.billing.errors import InsufficientCredits
from app.billing.secrets import is_configured_secret
from app.security.identity import require_uid

# Google list prices, micro-USD per 1M tokens: (input, output).
# Source: https://cloud.google.com/vertex-ai/generative-ai/pricing
# gemini-3.8-flash Global introductory price through 2026-12-31: $0.75 / $3.75.
# gemini-3.8-flash Global standard price from 2027-01-01T00:00:00Z: $1.50 / $7.50.
# gemini-4-hydrogen $1.50 / $7.50. VERTEX_LOCATION=global.
FLASH_PRICE_SWITCH = datetime(2027, 1, 1, tzinfo=timezone.utc)
FLASH_INTRO_PRICES = (750_000, 3_750_000)
FLASH_STANDARD_PRICES = (1_500_000, 7_500_000)
DEFAULT_TOKEN_PRICES: dict[str, tuple[int, int]] = {
    "gemini-3.8-flash": FLASH_STANDARD_PRICES,
    "gemini-4-hydrogen": (1_500_000, 7_500_000),
}
turn_priced_at: ContextVar[datetime | None] = ContextVar("paperloom_turn_priced_at", default=None)
INPUT_TOKENS_PER_STEP = 4_096
MAX_GRANT_MICROUSD = 2_000_000_000


def flash_prices_at(when: datetime | None = None) -> tuple[int, int]:
    moment = when or turn_priced_at.get() or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    if moment < FLASH_PRICE_SWITCH:
        return FLASH_INTRO_PRICES
    return FLASH_STANDARD_PRICES


def prices_from_settings(settings: object, *, at: datetime | None = None) -> dict[str, tuple[int, int]]:
    prices = dict(DEFAULT_TOKEN_PRICES)
    prices["gemini-3.8-flash"] = flash_prices_at(at)
    if settings is None:
        return prices
    raw = str(getattr(settings, "gemini_price_json", "") or "").strip()
    if not is_configured_secret(raw):
        return prices
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return prices
    if not isinstance(loaded, dict):
        return prices
    for model, value in loaded.items():
        if not isinstance(model, str) or not isinstance(value, dict):
            continue
        try:
            prices[model] = (max(0, int(value.get("input") or 0)), max(0, int(value.get("output") or 0)))
        except (TypeError, ValueError):
            continue
    return prices


def apply_margin(amount: int, margin_pct: int) -> int:
    if amount <= 0:
        return 0
    pct = max(0, int(margin_pct))
    return (amount * (100 + pct) + 99) // 100


def tokens_microusd(tokens: int, per_million: int, margin_pct: int) -> int:
    if tokens <= 0 or per_million <= 0:
        return 0
    base = (int(tokens) * int(per_million) + 999_999) // 1_000_000
    return apply_margin(base, margin_pct)


def token_cost_microusd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    margin_pct: int,
    prices: dict[str, tuple[int, int]] | None = None,
) -> int:
    table = prices or prices_from_settings(None)
    resolved = resolve_gemini_model(model) if model else DEFAULT_MODEL
    pair = table.get(resolved) or table.get(model) or table.get(DEFAULT_MODEL) or (0, 0)
    return tokens_microusd(input_tokens, pair[0], margin_pct) + tokens_microusd(
        output_tokens, pair[1], margin_pct
    )


def tool_cost_microusd(web_calls: int, x_calls: int, *, web_price: int, x_price: int) -> int:
    web = max(0, int(web_calls)) * max(0, int(web_price))
    x_cost = max(0, int(x_calls)) * max(0, int(x_price))
    return web + x_cost


def estimate_turn_microusd(
    model: str,
    *,
    max_output_tokens: int,
    margin_pct: int,
    prices: dict[str, tuple[int, int]] | None = None,
    max_steps: int = MAX_STEPS,
    web_calls: int = 0,
    x_calls: int = 0,
    web_price: int = 0,
    x_price: int = 0,
) -> int:
    """Upper bound reserved before Vertex or a paid tool runs."""

    steps = max(1, int(max_steps))
    output_tokens = max(1, int(max_output_tokens)) * steps
    input_tokens = INPUT_TOKENS_PER_STEP * steps
    return token_cost_microusd(
        model,
        input_tokens,
        output_tokens,
        margin_pct=margin_pct,
        prices=prices,
    ) + tool_cost_microusd(web_calls, x_calls, web_price=web_price, x_price=x_price)


def count_upstream_tools(trace_events: list[dict[str, Any]], *, web: bool, x_search: bool) -> tuple[int, int]:
    web_calls = 0
    x_calls = 0
    for item in trace_events:
        if "result" not in item:
            continue
        result = item.get("result")
        if not isinstance(result, dict) or not result.get("upstream"):
            continue
        tool = item.get("tool")
        if tool == "web_search" and web:
            web_calls += 1
        elif tool == "x_search" and x_search:
            x_calls += 1
    return web_calls, x_calls


async def platform_tools(services: object) -> tuple[bool, bool]:
    """True when Exa / X will bill the platform key rather than a user key."""

    vault = getattr(services, "vault", None)
    origin = getattr(vault, "secret_origin", None)
    if origin is None:
        return False, False

    async def _is_platform(name: str) -> bool:
        try:
            return await origin(name) == "platform"
        except Exception:
            return False

    return await _is_platform("exa.api_key"), await _is_platform("x.bearer_token")


SMOKE_INPUT_TOKENS = 1024
SMOKE_OUTPUT_TOKENS = 16
# Gemini 3 counts thinking tokens inside max_output_tokens. A 256 cap truncated
# the JSON reply. LOW thinking plus three short questions fits in 2048. The hold
# still adds a separate thinking budget so settlement cannot exceed it.
SUGGESTION_MAX_OUTPUT_TOKENS = 2048
SUGGESTION_THINKING_TOKENS = 4096
SUGGESTION_THINKING_LEVEL = "LOW"
SUGGESTION_INPUT_TOKENS = 16384
SUGGESTION_OUTPUT_TOKENS = SUGGESTION_MAX_OUTPUT_TOKENS + SUGGESTION_THINKING_TOKENS
SUGGESTION_PROMPT_CHARS = 12000


def estimate_smoke_microusd(
    model: str,
    *,
    margin_pct: int,
    prices: dict[str, tuple[int, int]] | None = None,
) -> int:
    """Cost of one short smoke completion. At least one micro-USD so it is never free."""

    return max(
        1,
        token_cost_microusd(
            model,
            SMOKE_INPUT_TOKENS,
            SMOKE_OUTPUT_TOKENS,
            margin_pct=margin_pct,
            prices=prices,
        ),
    )


def estimate_suggestion_microusd(
    model: str,
    *,
    margin_pct: int,
    prices: dict[str, tuple[int, int]] | None = None,
) -> int:
    """Worst-case cost of one suggestion completion. At least one micro-USD so it is never free."""

    return max(
        1,
        token_cost_microusd(
            model,
            SUGGESTION_INPUT_TOKENS,
            SUGGESTION_OUTPUT_TOKENS,
            margin_pct=margin_pct,
            prices=prices,
        ),
    )


async def open_suggestion_reservation(services: object, model: str) -> str | None:
    """Reserve a small suggestion-generation cost for credit-backed accounts."""

    if turn_billing_mode.get() != "credits":
        return None
    settings = getattr(services, "settings", None)
    billing = getattr(services, "billing", None)
    reserve = getattr(billing, "reserve_credits", None)
    if settings is None or reserve is None:
        raise HTTPException(status_code=503, detail="Managed billing is not available.")
    amount = estimate_suggestion_microusd(
        model,
        margin_pct=int(getattr(settings, "managed_margin_pct", 25)),
        prices=prices_from_settings(settings),
    )
    from uuid import uuid4

    reservation_id = f"r_{uuid4().hex[:16]}"
    uid = require_uid()
    try:
        await reserve(uid, amount, reservation_id, "managed_suggestion")
    except InsufficientCredits as exc:
        raise HTTPException(
            status_code=402,
            detail="Not enough credits to generate suggested questions.",
        ) from exc
    return reservation_id


async def open_smoke_reservation(services: object, model: str) -> str | None:
    """Reserve a small smoke-test cost for credit-backed accounts.

    Free-quota and allowlist smokes return None. A balance below the estimate
    raises HTTP 402 before Vertex is called.
    """

    if turn_billing_mode.get() != "credits":
        return None
    settings = getattr(services, "settings", None)
    billing = getattr(services, "billing", None)
    reserve = getattr(billing, "reserve_credits", None)
    if settings is None or reserve is None:
        raise HTTPException(status_code=503, detail="Managed billing is not available.")
    amount = estimate_smoke_microusd(
        model,
        margin_pct=int(getattr(settings, "managed_margin_pct", 25)),
        prices=prices_from_settings(settings),
    )
    from uuid import uuid4

    reservation_id = f"r_{uuid4().hex[:16]}"
    uid = require_uid()
    try:
        await reserve(uid, amount, reservation_id, "managed_smoke")
    except InsufficientCredits as exc:
        raise HTTPException(
            status_code=402,
            detail="Not enough credits for a managed smoke test. Add credits in Settings.",
        ) from exc
    return reservation_id


async def open_credit_reservation(services: object, model: str) -> str | None:
    """Reserve the estimated max cost when this turn is credit-backed.

    Free-quota and allowlist turns return None. An empty balance raises HTTP 402
    before any provider call. Local mode never reaches this with mode ``credits``.
    """

    if turn_billing_mode.get() != "credits":
        return None
    settings = getattr(services, "settings", None)
    billing = getattr(services, "billing", None)
    reserve = getattr(billing, "reserve_credits", None)
    if settings is None or reserve is None:
        raise HTTPException(status_code=503, detail="Managed billing is not available.")
    web_on, x_on = await platform_tools(services)
    prices = prices_from_settings(settings)
    margin = int(getattr(settings, "managed_margin_pct", 25))
    estimate = estimate_turn_microusd(
        model,
        max_output_tokens=int(getattr(settings, "gemini_max_output_tokens", 4096)),
        margin_pct=margin,
        prices=prices,
        web_calls=MAX_STEPS if web_on else 0,
        x_calls=MAX_STEPS if x_on else 0,
        web_price=int(getattr(settings, "web_search_microusd", 0) or 0),
        x_price=int(getattr(settings, "x_search_microusd", 0) or 0),
    )
    amount = max(1, estimate)
    from uuid import uuid4

    reservation_id = f"r_{uuid4().hex[:16]}"
    uid = require_uid()
    try:
        await reserve(uid, amount, reservation_id, "managed_turn")
    except InsufficientCredits as exc:
        detail = exc.detail
        vault = getattr(services, "vault", None)
        saved = None
        if vault is not None:
            try:
                saved = await vault.get("llm.api_key")
            except Exception:
                saved = None
        if saved:
            detail = (
                "Not enough credits for this managed turn. "
                "Add credits in Settings, or switch to your saved API key."
            )
        else:
            detail = "Not enough credits for this managed turn. Add credits in Settings."
        raise HTTPException(status_code=402, detail=detail) from exc
    return reservation_id


def actual_turn_microusd(
    services: object,
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    web_calls: int,
    x_calls: int,
    prices: dict[str, tuple[int, int]] | None = None,
) -> int:
    settings = getattr(services, "settings")
    return token_cost_microusd(
        model,
        input_tokens,
        output_tokens,
        margin_pct=int(getattr(settings, "managed_margin_pct", 25)),
        prices=prices if prices is not None else prices_from_settings(settings, at=turn_priced_at.get()),
    ) + tool_cost_microusd(
        web_calls,
        x_calls,
        web_price=int(getattr(settings, "web_search_microusd", 0) or 0),
        x_price=int(getattr(settings, "x_search_microusd", 0) or 0),
    )
