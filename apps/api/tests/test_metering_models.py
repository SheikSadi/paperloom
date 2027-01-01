"""Managed Gemini prices follow the current model ids, aliases, and call time."""

from datetime import datetime, timezone

from app.billing.metering import (
    FLASH_INTRO_PRICES,
    FLASH_STANDARD_PRICES,
    flash_prices_at,
    prices_from_settings,
    token_cost_microusd,
)


def test_flash_price_switches_at_2027_utc() -> None:
    before = datetime(2026, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
    after = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert flash_prices_at(before) == FLASH_INTRO_PRICES
    assert flash_prices_at(after) == FLASH_STANDARD_PRICES
    assert prices_from_settings(None, at=before)["gemini-3.8-flash"] == (750_000, 3_750_000)
    assert prices_from_settings(None, at=after)["gemini-3.8-flash"] == (1_500_000, 7_500_000)
    assert prices_from_settings(None, at=after)["gemini-4-hydrogen"] == (1_500_000, 7_500_000)


def test_price_table_lists_current_managed_models() -> None:
    before = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
    flash = token_cost_microusd(
        "gemini-3.8-flash",
        1_000_000,
        1_000_000,
        margin_pct=0,
        prices=prices_from_settings(None, at=before),
    )
    legacy = token_cost_microusd(
        "gemini-2.5-flash",
        1_000_000,
        1_000_000,
        margin_pct=0,
        prices=prices_from_settings(None, at=before),
    )
    preview = token_cost_microusd(
        "gemini-3-flash-preview",
        1_000_000,
        1_000_000,
        margin_pct=0,
        prices=prices_from_settings(None, at=before),
    )
    hydrogen = token_cost_microusd(
        "gemini-4-hydrogen",
        1_000_000,
        1_000_000,
        margin_pct=0,
        prices=prices_from_settings(None, at=before),
    )
    old_pro = token_cost_microusd(
        "gemini-3.1-pro-preview",
        1_000_000,
        1_000_000,
        margin_pct=0,
        prices=prices_from_settings(None, at=before),
    )
    assert flash == 750_000 + 3_750_000
    assert legacy == flash
    assert preview == flash
    assert hydrogen == 1_500_000 + 7_500_000
    assert old_pro == hydrogen
