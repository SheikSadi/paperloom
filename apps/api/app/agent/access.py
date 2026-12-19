"""Who may call managed Gemini, and how many times today.

Free accounts on the hosted desk get a small UTC-day budget and Flash only.
A plan in ``PAID_PLANS``, or a positive credit balance, may use Pro. Credits
are reserved by the chat route before Vertex is called. Emails in
``ALLOWED_GEMINI_EMAILS`` keep Pro access under ``ALLOWLIST_DAILY_MANAGED_TURNS``.
"""

from contextvars import ContextVar

from fastapi import HTTPException

from app.agent.llm import PRO_MODEL
from app.security.identity import current_email

# free | allowlist | credits. The chat route reserves only for credits.
turn_billing_mode: ContextVar[str] = ContextVar("paperloom_turn_billing", default="free")


class ManagedAccessError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def authorize_managed_gemini(services: object, model: str) -> str:
    """Reserve one free-tier turn, or refuse, before any Vertex call."""

    store = getattr(services, "store", None)
    consume = getattr(store, "consume_managed_turn", None)
    settings = getattr(services, "settings", None)
    if consume is None or settings is None:
        raise HTTPException(status_code=503, detail="Managed Gemini is not available.")
    prefer_credits = False
    if str(getattr(settings, "storage", "") or "").strip().lower() == "gcp":
        prefer_credits = await _prefer_paid_credits(services)
    try:
        return await consume(
            model=model,
            email=current_email.get() or "",
            daily_limit=int(settings.free_daily_managed_turns),
            allowlist=set(settings.gemini_email_allowlist),
            allowlist_daily_limit=int(getattr(settings, "allowlist_daily_managed_turns", 200)),
            prefer_credits=prefer_credits,
        )
    except ManagedAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


async def _prefer_paid_credits(services: object) -> bool:
    """Use paid credits once the free managed spend cap is already reached."""

    from app.billing.spend_cap import block_microusd, read_managed_spend
    from app.security.identity import require_uid

    settings = getattr(services, "settings", None)
    if settings is None:
        return False
    try:
        state = await read_managed_spend(services, require_uid())
    except Exception:
        return False
    balance = max(0, int(state.get("credit_balance_microusd") or 0))
    if balance <= 0:
        return False
    block = block_microusd(settings)
    user_total = max(0, int(state.get("user_spent_microusd") or 0)) + max(
        0, int(state.get("user_reserved_microusd") or 0)
    )
    global_total = max(0, int(state.get("global_spent_microusd") or 0)) + max(
        0, int(state.get("global_reserved_microusd") or 0)
    )
    return user_total >= block or global_total >= block
