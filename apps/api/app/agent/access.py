"""Who may call managed Gemini, and how many times today.

Free accounts on the hosted desk get a small UTC-day budget and Flash only.
A paid plan, or an email in ``ALLOWED_GEMINI_EMAILS``, may use Pro and is not
counted against that free budget. The budget is spent before Vertex is called.
"""

from fastapi import HTTPException

from app.security.identity import current_email

PRO_MODEL = "gemini-2.5-pro"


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
    try:
        return await consume(
            model=model,
            email=current_email.get() or "",
            daily_limit=int(settings.free_daily_managed_turns),
            allowlist=set(settings.gemini_email_allowlist),
        )
    except ManagedAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
