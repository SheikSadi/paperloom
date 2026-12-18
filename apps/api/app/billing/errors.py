"""Billing failures that the router maps to HTTP status codes."""


class BillingError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class InsufficientCredits(BillingError):
    def __init__(self, detail: str = "Not enough credits for this request.") -> None:
        super().__init__(402, detail)
