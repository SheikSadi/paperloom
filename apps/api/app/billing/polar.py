"""Polar.sh billing stub for the Milestone 3 managed tier."""

from app.adapters.base import AdapterNotReady
from app.models import UsageEvent, UsageSummary


class PolarBillingLedger:
    """Subscription state and metered usage via Polar.sh.

    Milestone 3 verifies the webhook signature, records
    ``subscription.created`` / ``order.paid``, and reports agent turns as
    meter credits. The webhook route already calls ``handle_webhook``.
    """

    enabled = True

    def __init__(self, webhook_secret: str | None = None) -> None:
        self.webhook_secret = webhook_secret

    async def record(self, event: UsageEvent) -> None:
        raise AdapterNotReady("Polar.sh usage metering is implemented in Milestone 3.")

    async def summary(self, subject: str) -> UsageSummary:
        raise AdapterNotReady("Polar.sh usage metering is implemented in Milestone 3.")

    async def handle_webhook(self, body: bytes, signature: str | None) -> None:
        raise AdapterNotReady("Polar.sh webhook verification is implemented in Milestone 3.")
