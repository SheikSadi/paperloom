"""Hard ceiling on managed Vertex / Gemini spend.

The hosted desk records every managed Gemini turn against a per-user counter
and a global counter in Firestore. Once either counter reaches
``MANAGED_AI_SPEND_BLOCK_RATIO`` of ``MANAGED_AI_SPEND_CAP_USD`` (defaults
$0.90 of $1.00), further managed requests are refused. Bring-your-own keys
and ``STORAGE=local`` never consult this ceiling.

A missing or unreadable Firestore document fails closed: managed Gemini is
not called.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.billing.errors import BillingError
from app.billing.metering import estimate_smoke_microusd, estimate_turn_microusd, prices_from_settings
from app.security.identity import require_uid

CAP_CODE = "managed_ai_credit_limit"
UNAVAILABLE_CODE = "managed_ai_spend_unavailable"
LOCAL_SETUP_URL = "https://github.com/SheikSadi/paperloom#run-locally-with-ollama"
BYOK_SETTINGS_PATH = "/settings#byok"

FRIENDLY_MESSAGE = (
    "The managed AI credit limit has been reached. "
    "Use your own API key in Settings, or run PaperLoom locally with Ollama."
)
UNAVAILABLE_MESSAGE = (
    "Managed AI spend could not be verified, so managed Gemini is paused. "
    "Use your own API key in Settings, or run PaperLoom locally."
)

MICROUSD_PER_USD = 1_000_000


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
        "actions": ["byok", "run_locally"],
        "byok_settings_path": BYOK_SETTINGS_PATH,
        "local_setup_url": LOCAL_SETUP_URL,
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
        }
    user_spent = int(state.get("user_spent_microusd") or 0)
    user_reserved = int(state.get("user_reserved_microusd") or 0)
    global_spent = int(state.get("global_spent_microusd") or 0)
    global_reserved = int(state.get("global_reserved_microusd") or 0)
    user_total = user_spent + user_reserved
    global_total = global_spent + global_reserved
    blocked = user_spent >= block or global_spent >= block or user_total >= cap or global_total >= cap
    scope = None
    if global_spent >= block or global_total >= cap:
        scope = "global"
    elif user_spent >= block or user_total >= cap:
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
    }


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
    if kind == "managed_smoke":
        amount = estimate_smoke_microusd(
            model,
            margin_pct=int(getattr(settings, "managed_margin_pct", 25)),
            prices=prices_from_settings(settings),
        )
    else:
        amount = estimate_turn_microusd(
            model,
            max_output_tokens=int(getattr(settings, "gemini_max_output_tokens", 4096)),
            margin_pct=int(getattr(settings, "managed_margin_pct", 25)),
            prices=prices_from_settings(settings),
        )
    amount = max(1, int(amount))
    from uuid import uuid4

    hold_id = f"s_{uuid4().hex[:16]}"
    try:
        await reserve(
            uid,
            amount,
            hold_id,
            kind,
            cap_microusd=cap_microusd(settings),
            block_microusd=block_microusd(settings),
        )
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
