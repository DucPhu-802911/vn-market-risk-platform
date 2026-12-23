"""Index closes need two agreeing sources (audit H4)."""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from ingestion.crawl_expanded_universe import (
    Symbol,
    index_move_issues,
    index_move_limits,
    process_symbol,
    reconcile_index_closes,
)
from risk.config import load_risk_config, load_universe_config
from risk.metrics import load_ohlcv_long
from tests.test_ohlcv_live import OHLCV_PATH, needs_ohlcv

DAYS = pd.to_datetime(["2025-12-15", "2025-12-16", "2025-12-17", "2025-12-18"])
TRUE = [1880.0, 1885.0, 1890.0, 1903.47]


def _bars(closes: list[float], source: str) -> pd.DataFrame:
    c = pd.Series(closes)
    return pd.DataFrame({
        "date": DAYS[: len(closes)], "ticker": "VN30", "open": c, "high": c * 1.001, "low": c * 0.999, "close": c,
        "raw_close": c, "volume": 1e8, "value_vnd": 7e12, "source": source,
    })


def _referee(closes: list[float]) -> pd.Series:
    return pd.Series(closes, index=DAYS[: len(closes)])


def _run(cafef: list[float], vnd: list[float], ref: pd.Series) -> tuple[pd.DataFrame, pd.DataFrame]:
    sym = Symbol("VN30", "HOSE", "INDEX", "VN30INDEX", "VN30", True)
    clean, quar, _ = process_symbol(
        sym, _bars(cafef, "cafef"), _bars(vnd, "vndirect_fallback"), datetime(2025, 12, 1), datetime(2025, 12, 31), ref, 0.08
    )
    return clean.set_index("date"), quar


WRONG = TRUE[:3] + [118.75]  # the real 2025-12-18 CafeF row: wrong, but consistent within itself


def test_wrong_close_is_replaced_only_with_a_second_confirmation() -> None:
    clean, quar = _run(WRONG, TRUE, _referee(TRUE))
    assert clean["close"].tolist() == TRUE
    assert clean["source"].tolist()[-1] == "vndirect_gapfill"
    assert quar[["close", "reason", "repaired_from_fallback"]].values.tolist() == [
        [118.75, "index_close_source_mismatch", True]
    ]


@pytest.mark.parametrize("ref", [_referee([]), _referee(TRUE[:3] + [1700.0])])
def test_without_agreement_the_session_is_left_out(ref: pd.Series) -> None:
    clean, quar = _run(WRONG, TRUE, ref)
    assert DAYS[3] not in clean.index
    assert len(clean) == 3
    assert not quar["repaired_from_fallback"].any()


def test_the_primary_stays_when_the_fallback_is_the_wrong_one() -> None:
    clean, quar = _run(TRUE, WRONG, _referee(TRUE))
    assert clean["close"].tolist() == TRUE and set(clean["source"]) == {"cafef"} and quar.empty


def test_unconfirmed_close_needs_a_possible_move() -> None:
    none = pd.DataFrame(columns=["date", "close"])
    kept, _, rejected = reconcile_index_closes(_bars(WRONG, "cafef"), none, _referee([]), 0.08)
    assert len(kept) == 3 and rejected["reason"].tolist() == ["index_move_implausible"]
    kept, _, rejected = reconcile_index_closes(_bars(TRUE, "cafef"), none, _referee([]), 0.08)
    assert len(kept) == 4 and rejected.empty


@needs_ohlcv
def test_stored_index_history_has_no_impossible_move_and_carries_the_corrections() -> None:
    df = load_ohlcv_long(OHLCV_PATH)
    limits = index_move_limits(load_universe_config(), load_risk_config())
    assert limits == pytest.approx({"VNINDEX": 0.08, "VN30": 0.08, "HNXINDEX": 0.11})  # HNX really moved 8.2% on 2025-04-10
    assert index_move_issues(df, limits) == []
    close = df.set_index(["ticker", "date"])["close"]
    for ticker, day, value in [
        ("VN30", "2025-12-18", 1903.47), ("VN30", "2021-02-01", 1029.86), ("VNINDEX", "2026-03-04", 1818.27),
        ("VNINDEX", "2026-07-31", 1735.78), ("HNXINDEX", "2026-07-31", 271.25),
    ]:
        assert close[(ticker, pd.Timestamp(day))] == pytest.approx(value)
    broken = df.loc[df["ticker"] == "VN30"].copy()
    broken.loc[broken["date"] == "2025-12-18", "close"] = 118.75
    assert len(index_move_issues(broken, limits)) == 2
