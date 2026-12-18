"""Polar.sh facade kept for the Milestone 1 adapter boundary.

Webhook verification and checkout live in ``app.billing.providers.polar``.
The route ``POST /api/billing/webhooks/polar`` is the entrypoint.
"""

from app.adapters.base import AdapterNotReady
from app.models import UsageEvent, UsageSummary


class PolarBillingLedger:
    """Earlier milestones called ``handle_webhook`` on this object.

    Signature verification needs the Standard Webhooks id and timestamp as
    well as the signature, so the billing router owns that check. Calling
    this method directly still fails closed.
    """

    enabled = True

    def __init__(self, webhook_secret: str | None = None) -> None:
        self.webhook_secret = webhook_secret

    async def record(self, event: UsageEvent) -> None:
        del event
        raise AdapterNotReady("Polar.sh usage metering is recorded by the billing ledger.")

    async def summary(self, subject: str) -> UsageSummary:
        del subject
        raise AdapterNotReady("Polar.sh usage metering is recorded by the billing ledger.")

    async def handle_webhook(self, body: bytes, signature: str | None) -> None:
        del body, signature
        if not self.webhook_secret:
            raise AdapterNotReady("POLAR_WEBHOOK_SECRET is not configured.")
        raise AdapterNotReady("Polar webhook verification is handled by POST /api/billing/webhooks/polar.")
