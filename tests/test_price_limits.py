"""Floor and ceiling closes at the tick-rounded limit price (audit L13)."""
import pandas as pd
import pytest

from risk.config import load_risk_config
from risk.metrics import classify_band_moves, closes_at_price_limit

CFG = load_risk_config()


@pytest.mark.parametrize(
    ("exchange", "prev", "close", "floor", "ceiling"),
    [
        ("HNX", 3.4, 3.1, True, False),    # 3.06 rounds up to 3.1: -8.8% is the floor
        ("HNX", 3.4, 3.2, False, False),
        ("HNX", 3.4, 3.7, False, True),    # 3.74 rounds down to 3.7
        ("HNX", 0.5, 0.5, False, False),   # both limits round to the reference: unchanged is not a floor
        ("HNX", 1.5, 1.4, True, False),    # 1.35 rounds up to 1.4: a one-tick fall is the floor
        ("HNX", 25.0, 22.5, True, False),
        ("HOSE", 11.0, 10.25, True, False),  # 10.23 rounds up to 10.25
        ("HOSE", 11.0, 10.3, False, False),
    ],
)
def test_limit_price_is_rounded_to_a_tick(exchange, prev, close, floor, ceiling):
    px = pd.Series([prev, close], index=pd.bdate_range("2026-12-21", periods=2))
    band = float(CFG["price_bands"][exchange])
    limits = closes_at_price_limit(px, exchange, band, CFG["price_ticks"])
    ret = px.pct_change()
    _, is_floor, is_ceiling, _ = classify_band_moves(ret, ret, band, 0.005, 0.005, 0.155, price_limits=limits)
    assert (bool(is_floor.iloc[1]), bool(is_ceiling.iloc[1])) == (floor, ceiling)


def test_ex_date_move_is_not_measured_against_the_old_reference():
    px = pd.Series([3.4, 3.1], index=pd.bdate_range("2026-12-21", periods=2))
    limits = closes_at_price_limit(px, "HNX", 0.10, CFG["price_ticks"])
    adjusted = pd.Series([None, 0.0], index=px.index, dtype=float)  # the whole move was the dividend
    _, is_floor, _, _ = classify_band_moves(px.pct_change(), adjusted, 0.10, 0.005, 0.005, 0.155, price_limits=limits)
    assert not is_floor.any()


def test_ex_dividend_day_inside_the_band_buffer_is_not_a_floor() -> None:
    """SHB, 2026-12-29: 10.05 -> 9.32 is -7.26% raw, but the reference price after the payout was 9.45."""
    px = pd.Series([10.20, 10.05, 9.32])
    adj = pd.Series([9.59, 9.45, 9.32])
    limits = closes_at_price_limit(px, "HOSE", 0.07, CFG["price_ticks"])
    band_ret, is_floor, _, anomaly = classify_band_moves(
        px.pct_change(), adj.pct_change(), 0.07, 0.005, 0.005, 0.155, price_limits=limits)
    assert not is_floor.any()
    assert band_ret.iloc[2] == adj.pct_change().iloc[2]
    assert anomaly.iloc[2] == ""  # the label is for raw moves beyond the band


def test_ex_dividend_day_that_does_close_at_the_floor_still_counts() -> None:
    """A smaller raw move can hide nothing: the adjusted move decides, also when it is the one at the limit."""
    raw, adj = pd.Series([None, -0.05]), pd.Series([None, -0.069])
    _, is_floor, _, _ = classify_band_moves(raw.astype(float), adj.astype(float), 0.07, 0.005, 0.005, 0.155)
    assert is_floor.tolist() == [False, True]
