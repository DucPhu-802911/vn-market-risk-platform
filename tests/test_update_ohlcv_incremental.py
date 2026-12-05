"""Incremental OHLCV refresh: splice rules (append, corporate-action rescale, rejections)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ingestion.update_ohlcv_incremental import merge_ticker


def _frame(dates: pd.DatetimeIndex, close: np.ndarray, factor: float = 1.0, source: str = "cafef") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": dates,
            "ticker": "AAA",
            "exchange": "HOSE",
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "adj_close": close * factor,
            "volume": 1_000_000,
            "value_vnd": (close * 1_000_000 * 1000).astype("int64"),
            "source": source,
        }
    )


DATES = pd.bdate_range("2026-01-05", periods=40)
CLOSE = np.linspace(20.0, 24.0, 40).round(2)


def test_appends_new_sessions_on_matching_basis() -> None:
    old = _frame(DATES[:30], CLOSE[:30])
    new = _frame(DATES[20:], CLOSE[20:])
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "appended"
    assert rep["sessions_added"] == 10
    assert len(merged) == 40 and merged["date"].is_monotonic_increasing
    pd.testing.assert_series_equal(merged["adj_close"], pd.Series(CLOSE, name="adj_close"), check_exact=False)


def test_rescales_stored_history_after_corporate_action() -> None:
    # The source re-adjusted its whole history by 0.9 (e.g. a 10% stock dividend) since the last run.
    old = _frame(DATES[:30], CLOSE[:30], factor=1.0)
    new = _frame(DATES[20:], CLOSE[20:], factor=0.9)
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "rescaled_and_appended"
    assert abs(rep["basis_factor"] - 0.9) < 1e-9
    # Returns stay exact across the splice: adj_close is on ONE basis end to end.
    ratio = merged["adj_close"] / merged["close"]
    assert np.allclose(ratio, 0.9)


def test_rejects_raw_close_mismatch_and_keeps_history() -> None:
    old = _frame(DATES[:30], CLOSE[:30])
    bad = CLOSE[20:].copy()
    bad[:10] = bad[:10] * 1000.0  # unit error (VND vs thousand VND) on the overlap
    merged, rep = merge_ticker(old, _frame(DATES[20:], bad))
    assert rep["status"] == "rejected_raw_close_mismatch"
    assert merged.equals(old)


def test_rejects_inconsistent_basis() -> None:
    old = _frame(DATES[:30], CLOSE[:30])
    new = _frame(DATES[20:], CLOSE[20:])
    new.loc[new.index[:5], "adj_close"] *= 0.8  # half the overlap on another basis
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "rejected_basis_inconsistent"
    assert merged.equals(old)


def test_rejects_without_overlap() -> None:
    old = _frame(DATES[:20], CLOSE[:20])
    new = _frame(DATES[25:], CLOSE[25:])
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "rejected_insufficient_overlap"
    assert merged.equals(old)


def test_unchanged_when_window_adds_nothing() -> None:
    old = _frame(DATES, CLOSE)
    merged, rep = merge_ticker(old, _frame(DATES[30:], CLOSE[30:]))
    assert rep["status"] == "unchanged"
    assert len(merged) == len(old)
