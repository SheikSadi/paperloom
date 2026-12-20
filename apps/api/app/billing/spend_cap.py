"""Hard ceiling on managed Vertex / Gemini spend.

The hosted desk records every managed Gemini turn against a per-user counter
and a global counter in Firestore. Once either counter reaches
``MANAGED_AI_SPEND_BLOCK_RATIO`` of ``MANAGED_AI_SPEND_CAP_USD`` (defaults
$0.90 of $1.00), further managed requests on a $0 paid-credit account are
refused. Credit-paid turns settle against purchased credits and a separate
paid global counter, so they neither consume nor lock the free-tier ceiling.
An optional ``PAID_AI_GLOBAL_SPEND_CAP_USD`` can bound paid Vertex spend.
Bring-your-own keys and ``STORAGE=local`` never consult this ceiling.

A missing or unreadable Firestore document fails closed: managed Gemini is
not called.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from fastapi import HTTPException

from app.billing.errors import BillingError
from app.agent.react import MAX_STEPS
from app.billing.metering import (
    estimate_smoke_microusd,
    estimate_suggestion_microusd,
    prices_from_settings,
    token_cost_microusd,
    tool_cost_microusd,
)
from app.security.identity import require_uid

turn_spend_funding: ContextVar[str] = ContextVar("paperloom_turn_spend_funding", default="free")

CAP_CODE = "managed_ai_credit_limit"
UNAVAILABLE_CODE = "managed_ai_spend_unavailable"
LOCAL_SETUP_URL = "https://github.com/SheikSadi/paperloom#run-locally-with-ollama"
BYOK_SETTINGS_PATH = "/settings#byok"

FRIENDLY_MESSAGE = (
    "The managed AI credit limit has been reached. "
    "Buy more credits, use your own API key in Settings, or run PaperLoom locally with Ollama."
)
UNAVAILABLE_MESSAGE = (
    "Managed AI spend could not be verified, so managed Gemini is paused. "
    "Use your own API key in Settings, or run PaperLoom locally."
)

MICROUSD_PER_USD = 1_000_000
# Conservative per-step input bound. 4,096 under-counts a paper-sized prompt.
HOLD_INPUT_TOKENS_PER_STEP = 24_576
HOLD_TTL_SECONDS = 15 * 60


def usd_to_microusd(usd: float) -> int:
    return max(0, int(round(float(usd) * MICROUSD_PER_USD)))


def format_usd_amount(microusd: int) -> str:
    value = max(0, int(microusd))
    whole, frac = divmod(value, MICROUSD_PER_USD)
    text = f"{whole}.{frac:06d}".rstrip("0")
    if text.endswith("."):
        text += "00"
    elif "." in text and len(text.split(".")[1]) < 2:
        text += "0"
    elif "." not in text:
        text += ".00"
    return text


def cap_microusd(settings: object) -> int:
    return usd_to_microusd(float(getattr(settings, "managed_ai_spend_cap_usd", 1.00) or 1.00))


def block_ratio(settings: object) -> float:
    ratio = float(getattr(settings, "managed_ai_spend_block_ratio", 0.90) or 0.90)
    if ratio <= 0:
        return 0.90
    return min(1.0, ratio)


def block_microusd(settings: object) -> int:
    return max(1, int(cap_microusd(settings) * block_ratio(settings)))


def paid_cap_microusd(settings: object) -> int:
    raw = getattr(settings, "paid_ai_global_spend_cap_usd", 0) or 0
    try:
        amount = float(raw)
    except (TypeError, ValueError):
        return 0
    if amount <= 0:
        return 0
    return usd_to_microusd(amount)


def paid_block_microusd(settings: object) -> int:
    cap = paid_cap_microusd(settings)
    if cap <= 0:
        return 0
    return max(1, int(cap * block_ratio(settings)))


def cap_payload(
    settings: object,
    *,
    scope: str,
    spent_microusd: int,
    reserved_microusd: int = 0,
) -> dict[str, Any]:
    cap = cap_microusd(settings)
    block = block_microusd(settings)
    return {
        "code": CAP_CODE,
        "message": FRIENDLY_MESSAGE,
        "scope": scope,
        "cap_usd": format_usd_amount(cap),
        "block_at_usd": format_usd_amount(block),
        "block_ratio": block_ratio(settings),
        "spent_usd": format_usd_amount(spent_microusd),
        "reserved_usd": format_usd_amount(reserved_microusd),
        "actions": ["buy_credits", "byok", "run_locally"],
        "byok_settings_path": BYOK_SETTINGS_PATH,
        "local_setup_url": LOCAL_SETUP_URL,
        "buy_credits_path": "/settings#billing",
    }


def unavailable_payload() -> dict[str, Any]:
    return {
        "code": UNAVAILABLE_CODE,
        "message": UNAVAILABLE_MESSAGE,
        "actions": ["byok", "run_locally"],
        "byok_settings_path": BYOK_SETTINGS_PATH,
        "local_setup_url": LOCAL_SETUP_URL,
    }


class ManagedSpendCapReached(BillingError):
    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(402, str(payload.get("message") or FRIENDLY_MESSAGE))
        self.payload = payload


class ManagedSpendUnavailable(BillingError):
    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        body = payload or unavailable_payload()
        super().__init__(503, str(body.get("message") or UNAVAILABLE_MESSAGE))
        self.payload = body


def raise_cap(payload: dict[str, Any]) -> None:
    raise HTTPException(status_code=402, detail=payload)


def raise_unavailable(payload: dict[str, Any] | None = None) -> None:
    raise HTTPException(status_code=503, detail=payload or unavailable_payload())


def applies_to(services: object) -> bool:
    settings = getattr(services, "settings", None)
    return str(getattr(settings, "storage", "") or "").strip().lower() == "gcp"


async def read_managed_spend(services: object, uid: str) -> dict[str, Any]:
    """Return durable spend. Raises ManagedSpendUnavailable when state cannot be read."""

    billing = getattr(services, "billing", None)
    reader = getattr(billing, "get_managed_spend", None)
    if reader is None:
        raise ManagedSpendUnavailable()
    try:
        state = await reader(uid)
    except ManagedSpendUnavailable:
        raise
    except Exception as exc:
        raise ManagedSpendUnavailable() from exc
    if not isinstance(state, dict):
        raise ManagedSpendUnavailable()
    return state


def unavailable_snapshot(settings: object) -> dict[str, Any]:
    cap = cap_microusd(settings)
    block = block_microusd(settings)
    return {
        "managed_spend_usd": None,
        "managed_spend_microusd": None,
        "managed_spend_cap_usd": format_usd_amount(cap),
        "managed_spend_block_usd": format_usd_amount(block),
        "managed_spend_block_ratio": block_ratio(settings),
        "global_managed_spend_usd": None,
        "global_managed_spend_microusd": None,
        "managed_spend_blocked": True,
        "managed_spend_scope": None,
        "managed_spend_unavailable": True,
    }


def snapshot_for_settings(settings: object, state: dict[str, Any] | None) -> dict[str, Any]:
    cap = cap_microusd(settings)
    block = block_microusd(settings)
    if not state:
        return {
            "managed_spend_usd": "0.00",
            "managed_spend_microusd": 0,
            "managed_spend_cap_usd": format_usd_amount(cap),
            "managed_spend_block_usd": format_usd_amount(block),
            "managed_spend_block_ratio": block_ratio(settings),
            "global_managed_spend_usd": "0.00",
            "global_managed_spend_microusd": 0,
            "managed_spend_blocked": False,
            "managed_spend_scope": None,
            "managed_spend_unavailable": False,
        }
    user_spent = max(0, int(state.get("user_spent_microusd") or 0))
    user_reserved = max(0, int(state.get("user_reserved_microusd") or 0))
    global_spent = max(0, int(state.get("global_spent_microusd") or 0))
    global_reserved = max(0, int(state.get("global_reserved_microusd") or 0))
    paid_credits = max(0, int(state.get("credit_balance_microusd") or 0))
    user_total = user_spent + user_reserved
    global_total = global_spent + global_reserved
    over_cap = user_total >= block or global_total >= block
    blocked = over_cap and paid_credits <= 0
    scope = None
    if blocked and global_total >= block:
        scope = "global"
    elif blocked and user_total >= block:
        scope = "user"
    return {
        "managed_spend_usd": format_usd_amount(user_spent),
        "managed_spend_microusd": user_spent,
        "managed_spend_cap_usd": format_usd_amount(cap),
        "managed_spend_block_usd": format_usd_amount(block),
        "managed_spend_block_ratio": block_ratio(settings),
        "global_managed_spend_usd": format_usd_amount(global_spent),
        "global_managed_spend_microusd": global_spent,
        "managed_spend_blocked": blocked,
        "managed_spend_scope": scope,
        "managed_spend_unavailable": False,
    }


def estimate_managed_hold_microusd(
    settings: object,
    model: str,
    *,
    smoke: bool = False,
    suggestion: bool = False,
) -> int:
    """Worst-case managed turn cost, including thinking tokens and tool fees."""

    margin = int(getattr(settings, "managed_margin_pct", 25))
    prices = prices_from_settings(settings)
    if smoke:
        return max(1, estimate_smoke_microusd(model, margin_pct=margin, prices=prices))
    if suggestion:
        return max(1, estimate_suggestion_microusd(model, margin_pct=margin, prices=prices))
    steps = max(1, int(MAX_STEPS))
    max_output = max(1, int(getattr(settings, "gemini_max_output_tokens", 4096)))
    thinking_budget = max_output
    input_tokens = HOLD_INPUT_TOKENS_PER_STEP * steps
    output_tokens = (max_output + thinking_budget) * steps
    tokens = token_cost_microusd(
        model,
        input_tokens,
        output_tokens,
        margin_pct=margin,
        prices=prices,
    )
    tools = tool_cost_microusd(
        steps,
        steps,
        web_price=int(getattr(settings, "web_search_microusd", 0) or 0),
        x_price=int(getattr(settings, "x_search_microusd", 0) or 0),
    )
    return max(1, tokens + tools)


async def assert_managed_spend_readable(services: object) -> dict[str, Any] | None:
    if not applies_to(services):
        return None
    uid = require_uid()
    try:
        return await read_managed_spend(services, uid)
    except ManagedSpendUnavailable as exc:
        raise_unavailable(exc.payload)
        raise


async def open_managed_spend_hold(
    services: object,
    *,
    model: str,
    kind: str = "managed_turn",
) -> str | None:
    """Reserve estimated managed spend before Vertex. No-op outside STORAGE=gcp."""

    if not applies_to(services):
        return None
    settings = getattr(services, "settings", None)
    billing = getattr(services, "billing", None)
    reserve = getattr(billing, "reserve_managed_spend", None)
    if settings is None or reserve is None:
        raise_unavailable()
    uid = require_uid()
    amount = estimate_managed_hold_microusd(
        settings,
        model,
        smoke=kind == "managed_smoke",
        suggestion=kind == "managed_suggestion",
    )
    from uuid import uuid4

    hold_id = f"s_{uuid4().hex[:16]}"
    try:
        reserved = await reserve(
            uid,
            amount,
            hold_id,
            kind,
            cap_microusd=cap_microusd(settings),
            block_microusd=block_microusd(settings),
            model=model,
            paid_cap_microusd=paid_cap_microusd(settings),
            paid_block_microusd=paid_block_microusd(settings),
        )
        funding = "free"
        if isinstance(reserved, dict) and str(reserved.get("funding_source") or "") == "credits":
            funding = "credits"
        turn_spend_funding.set(funding)
    except ManagedSpendCapReached as exc:
        raise_cap(exc.payload)
    except ManagedSpendUnavailable as exc:
        raise_unavailable(exc.payload)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=unavailable_payload()) from exc
    return hold_id


async def settle_managed_spend_hold(
    services: object,
    uid: str,
    hold_id: str | None,
    actual_cost_microusd: int,
    *,
    release: bool = False,
    reason: str = "settled",
) -> None:
    if not hold_id or not applies_to(services):
        return
    billing = getattr(services, "billing", None)
    try:
        if release and actual_cost_microusd <= 0:
            releaser = getattr(billing, "release_managed_spend", None)
            if releaser is None:
                return
            await releaser(uid, hold_id, reason)
            return
        reconciler = getattr(billing, "reconcile_managed_spend", None)
        if reconciler is None:
            return
        await reconciler(uid, hold_id, max(0, int(actual_cost_microusd)))
    except Exception:
        # Settlement failure must not hide the original turn outcome. The next
        # managed request still fails closed if the counters cannot be read.
        return
