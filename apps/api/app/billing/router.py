"""Billing webhook entrypoint. Inactive in local mode."""

from fastapi import APIRouter, Depends, HTTPException, Request

from app.adapters.base import AdapterNotReady
from app.factory import Services, get_services

router = APIRouter(prefix="/billing", tags=["billing"])


@router.post("/polar/webhook")
async def polar_webhook(
    request: Request,
    services: Services = Depends(get_services),
) -> dict[str, object]:
    body = await request.body()
    signature = request.headers.get("webhook-signature")
    try:
        await services.billing.handle_webhook(body, signature)
    except AdapterNotReady as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    return {"ok": True, "metering": services.billing_enabled}
