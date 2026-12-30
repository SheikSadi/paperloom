"""Managed Gemini prices follow the current model ids and legacy aliases."""

from app.billing.metering import DEFAULT_TOKEN_PRICES, token_cost_microusd


def test_price_table_lists_current_managed_models() -> None:
    assert DEFAULT_TOKEN_PRICES["gemini-3.8-flash"] == (1_500_000, 7_500_000)
    assert DEFAULT_TOKEN_PRICES["gemini-4-hydrogen"] == (1_500_000, 7_500_000)
    flash = token_cost_microusd("gemini-3.8-flash", 1_000_000, 1_000_000, margin_pct=0)
    legacy = token_cost_microusd("gemini-2.5-flash", 1_000_000, 1_000_000, margin_pct=0)
    preview = token_cost_microusd("gemini-3-flash-preview", 1_000_000, 1_000_000, margin_pct=0)
    hydrogen = token_cost_microusd("gemini-4-hydrogen", 1_000_000, 1_000_000, margin_pct=0)
    old_pro = token_cost_microusd("gemini-3.1-pro-preview", 1_000_000, 1_000_000, margin_pct=0)
    assert flash == 1_500_000 + 7_500_000
    assert legacy == flash
    assert preview == flash
    assert hydrogen == 1_500_000 + 7_500_000
    assert old_pro == hydrogen
