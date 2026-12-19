"""bKash and Nagad top-up adapter.

This records a pending manual payment (sender number and TrxID) and credits
the account only after an allowlisted admin approves it. Live merchant APIs
replace ``create_topup`` once a bKash or Nagad account is active. No merchant
credentials are hardcoded.
"""

import re

from app.billing.errors import BillingError

PROVIDERS = frozenset({"bkash", "nagad"})
MIN_BDT = 50
MAX_BDT = 20_000
_TRX = re.compile(r"^[A-Za-z0-9]{8,32}$")
_SENDER = re.compile(r"^(?:\+?8801|01)[3-9]\d{8}$")


def microusd_to_bdt(amount_microusd: int, bdt_per_usd: float) -> int:
    rate = float(bdt_per_usd)
    if rate <= 0:
        raise BillingError(503, "BDT_PER_USD is not configured.")
    return max(1, int(round(int(amount_microusd) * rate / 1_000_000)))


def merchant_number(value: str | None) -> str:
    return (value or "").strip()


def bdt_to_microusd(amount_bdt: int, bdt_per_usd: float) -> int:
    rate = float(bdt_per_usd)
    if rate <= 0:
        raise BillingError(503, "BDT_PER_USD is not configured.")
    return int(round(int(amount_bdt) * 1_000_000 / rate))


def validate_topup(
    *,
    provider: str,
    amount_bdt: int,
    trx_id: str,
    sender: str,
    bdt_per_usd: float,
) -> dict[str, object]:
    name = (provider or "").strip().lower()
    if name not in PROVIDERS:
        raise BillingError(400, "Provider must be bkash or nagad.")
    try:
        amount = int(amount_bdt)
    except (TypeError, ValueError) as exc:
        raise BillingError(400, "Amount must be a whole number of BDT.") from exc
    if amount < MIN_BDT or amount > MAX_BDT:
        raise BillingError(400, f"Amount must be between {MIN_BDT} and {MAX_BDT} BDT.")
    trx = (trx_id or "").strip().upper()
    if not _TRX.fullmatch(trx):
        raise BillingError(400, "TrxID must be 8 to 32 letters or digits.")
    number = (sender or "").strip().replace(" ", "")
    if number and not _SENDER.fullmatch(number):
        raise BillingError(400, "Sender number must be a Bangladesh mobile number.")
    micro = bdt_to_microusd(amount, bdt_per_usd)
    if micro <= 0:
        raise BillingError(400, "Amount is too small to credit.")
    return {
        "provider": name,
        "amount_bdt": amount,
        "amount_microusd": micro,
        "trx_id": trx,
        "sender": number,
    }
