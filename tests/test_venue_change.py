"""HNX-listed stocks move to HOSE: last HNX session 23 Dec 2026, no trading on 24-25 Dec, HOSE from 28 Dec."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from risk import venues
from risk.config import load_risk_config, load_universe_config
from risk.metrics import compute_ohlcv_live_metrics, load_ohlcv_long
from risk.scoring import build_scorecard_records, compute_risk_scores, generate_alerts

ROOT = Path(__file__).resolve().parents[1]
SESSIONS = ["2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28", "2026-12-29"]
SUSPENDED_DAYS = {"2026-12-24", "2026-12-25"}
HOME = {i["ticker"]: i["exchange"] for g in ("vn30", "hose_mid", "hnx30") for i in load_universe_config()[g]}
MOVED = sorted(t for t, ex in HOME.items() if ex == "HNX")


def synthetic_market(rows: pd.DataFrame, last: str) -> pd.DataFrame:
    """Stored rows up to 22 Dec plus made-up sessions up to `last`, as the ingestion stores them."""
    rows = rows.loc[rows["date"] <= "2026-12-22"]
    prev = rows.sort_values("date").groupby("ticker").tail(1)
    prev = prev.loc[prev["date"] == prev["date"].max()].set_index("ticker")
    frames = [rows]
    for i, day in enumerate(d for d in SESSIONS if d <= last):
        move = pd.Series(np.where(np.arange(len(prev)) % 2 == i % 2, 0.01, -0.01), index=prev.index)
        day_rows = prev.assign(date=pd.Timestamp(day))
        home = day_rows.index.map(lambda t: HOME.get(t, "HNX" if t == "HNXINDEX" else "HOSE"))
        gone = (home == "HNX") & (day > "2026-12-23") & ((day in SUSPENDED_DAYS) | (day_rows.index == "HNXINDEX"))
        day_rows = day_rows.loc[~gone]
        day_rows["exchange"] = [venues.venue_on(ex, day) for ex in home[~gone]]
        for col in ("open", "high", "low", "close", "adj_close"):
            day_rows[col] = (day_rows[col] * (1 + move.reindex(day_rows.index))).round(2)
        prev.loc[day_rows.index, ["open", "high", "low", "close", "adj_close"]] = day_rows[
            ["open", "high", "low", "close", "adj_close"]]
        frames.append(day_rows.reset_index())
    return pd.concat(frames, ignore_index=True)[rows.columns].sort_values(["ticker", "date"]).reset_index(drop=True)


@pytest.fixture(scope="module")
def stored() -> pd.DataFrame:
    rows = load_ohlcv_long(ROOT / "data" / "vn_market_ohlcv.csv.gz")
    return rows.loc[(rows["date"] >= "2025-03-01") & (rows["date"] <= "2026-12-22")]


@pytest.fixture(scope="module")
def scored(stored: pd.DataFrame) -> pd.DataFrame:
    metrics, _ = compute_ohlcv_live_metrics(synthetic_market(stored, "2026-12-29"))
    return compute_risk_scores(metrics)


def _day(df: pd.DataFrame, day: str) -> pd.DataFrame:
    return df.loc[df["date"] == day].set_index("ticker")


# ------------------------------------------------------------------------------------------------ helper
def test_venue_helper_is_point_in_time() -> None:
    assert [venues.venue_on("HNX", d) for d in ("2026-12-23", "2026-12-25", "2026-12-28", date(2027, 5, 4))] == [
        "HNX", "HNX", "HOSE", "HOSE"]
    assert venues.venue_on("HOSE", "2020-01-02") == "HOSE"
    assert venues.venue_on("UPCoM", "2027-01-04") == "UPCoM"
    assert [bool(venues.suspension("HNX", d)) for d in ("2026-12-23", *sorted(SUSPENDED_DAYS), "2026-12-28")] == [
        False, True, True, False]
    assert venues.suspension("HOSE", "2026-12-24") is None and venues.suspension("UPCoM", "2026-12-24") is None
    assert venues.index_ended_on("HNXINDEX") == date(2026, 12, 23) and venues.index_ended_on("VNINDEX") is None


def test_only_the_moving_names_may_be_missing_and_only_on_the_suspended_days() -> None:
    codes = {**HOME, "VNINDEX": "HOSE", "VN30": "HOSE", "HNXINDEX": "HNX"}
    assert venues.expected_missing(codes, "2026-12-23") == {}
    on_24 = venues.expected_missing(codes, "2026-12-24")
    assert sorted(t for t, why in on_24.items() if why == "suspended_transfer") == MOVED and len(MOVED) == 30
    assert {t for t, why in on_24.items() if why == "index_ended"} == {"HNXINDEX"}
    assert venues.expected_missing(codes, "2026-12-28") == {"HNXINDEX": "index_ended"}


# ------------------------------------------------------------------------------------------------ metrics
def test_history_keeps_its_venue_and_every_day_has_100_names(scored: pd.DataFrame) -> None:
    for day in ["2026-12-22", *SESSIONS]:
        rows = _day(scored, day)
        assert len(rows) == 100, day
        expected = "HOSE" if day >= "2026-12-28" else "HNX"
        assert set(rows.loc[MOVED, "exchange"]) == {expected}, day
        assert set(rows.loc[MOVED, "benchmark"]) == {"VNINDEX" if expected == "HOSE" else "HNXINDEX"}, day
    assert set(scored.loc[scored["ticker"].isin(MOVED) & (scored["date"] < "2026-12-28"), "exchange"]) == {"HNX"}


def test_suspended_names_keep_their_last_metrics_without_a_move(scored: pd.DataFrame) -> None:
    last = _day(scored, "2026-12-23").loc[MOVED]
    for day in sorted(SUSPENDED_DAYS):
        rows = _day(scored, day)
        assert set(rows.loc[MOVED, "trading_status"]) == {"suspended_transfer"}
        assert set(rows.drop(index=MOVED)["trading_status"]) == {"trading"}
        assert set(rows.loc[MOVED, "last_trade_date"]) == {pd.Timestamp("2026-12-23")}
        assert rows.loc[MOVED, ["change_1d_pct", "volume", "daily_value_bn_vnd"]].isna().all().all()
        for col in ("close", "vol_20d", "beta_120d", "adtv_20d_bn_vnd", "risk_score", "risk_tier", "score_change_5d"):
            assert (rows.loc[MOVED, col] == last[col]).all(), col
        records = {r["ticker"]: r for r in build_scorecard_records(scored, pd.Timestamp(day))}
        assert len(records) == 100 and records["SHS"]["change_1d_pct"] is None
        assert records["SHS"]["last_trade_date"] == "2026-12-23"
        alerts = generate_alerts(scored, pd.Timestamp(day), lookback_sessions=1)
        assert not {a["ticker"] for a in alerts} & set(MOVED)


def test_a_stock_that_did_not_trade_on_the_last_session_is_not_carried(stored: pd.DataFrame) -> None:
    market = synthetic_market(stored, "2026-12-24")
    market = market.loc[~((market["ticker"] == "SHS") & (market["date"] == "2026-12-23"))]
    metrics, _ = compute_ohlcv_live_metrics(market)
    assert "SHS" not in _day(metrics, "2026-12-24").index


def _one_stock(moves: dict[str, float]) -> pd.DataFrame:
    """SHS on its real venue with given returns, plus both indices with different paths."""
    days = pd.bdate_range("2026-05-04", "2026-12-29")
    rng = np.random.default_rng(3)
    hnx_ret, vn_ret = rng.normal(0, 0.01, len(days)), rng.normal(0, 0.01, len(days))
    stock_ret = pd.Series(1.5 * vn_ret, index=days)
    for day, move in moves.items():
        stock_ret[day] = move
    stock_ret[sorted(SUSPENDED_DAYS)] = 0.0
    frames = []
    for ticker, ret in (("SHS", stock_ret.to_numpy()), ("HNXINDEX", hnx_ret), ("VNINDEX", vn_ret)):
        close = 100.0 * np.cumprod(1 + ret)
        frames.append(pd.DataFrame({
            "date": days, "ticker": ticker, "exchange": "HOSE" if ticker == "VNINDEX" else "HNX",
            "open": close, "high": close, "low": close, "close": close, "adj_close": close,
            "volume": 1e6, "value_vnd": 1e11,
        }))
    return venues.point_in_time_rows(pd.concat(frames, ignore_index=True))


def test_band_and_benchmark_follow_the_date() -> None:
    metrics, _ = compute_ohlcv_live_metrics(_one_stock({"2026-12-22": -0.07, "2026-12-23": -0.0999, "2026-12-28": -0.0699}))
    rows = metrics.set_index("date")
    assert not rows.loc["2026-12-22", "is_floor_close"]  # -7% is not a floor on HNX
    assert rows.loc["2026-12-23", "is_floor_close"]
    assert rows.loc["2026-12-28", "is_floor_close"] and rows.loc["2026-12-28", "floor_streak"] == 2
    assert rows.loc["2026-12-28", "raw_change_1d_pct"] == pytest.approx(-6.99)  # reference = close of 23 Dec
    # The stock follows VN-Index: beta to HNX-Index is near zero until the move, then VN-Index over the whole window.
    assert abs(rows.loc["2026-12-21", "beta_120d"]) < 0.5
    assert rows.loc["2026-12-29", "beta_120d"] > 1.0


def test_validation_label_uses_the_band_of_the_day() -> None:
    from risk.metrics import ohlcv_to_wide, venue_frame
    from risk.validation import compute_live_bad_events

    market = _one_stock({"2026-12-17": -0.07, "2026-12-18": -0.07, "2026-12-21": -0.07})
    metrics, _ = compute_ohlcv_live_metrics(market)
    adj, close = ohlcv_to_wide(market, "adj_close"), ohlcv_to_wide(market, "close")
    args = (load_risk_config(), 4, -0.99, 3)
    by_date = compute_live_bad_events(adj, close, venue_frame(metrics, adj.index), *args)
    relabelled = compute_live_bad_events(adj, close, {"SHS": "HOSE"}, *args)
    assert not by_date["SHS"].any() and relabelled["SHS"].any()


# ------------------------------------------------------------------------------------------------ stored rows
def test_placeholder_quotes_of_the_suspended_days_are_never_stored() -> None:
    rows = pd.DataFrame({
        "date": pd.to_datetime(["2026-12-23", "2026-12-24", "2026-12-28", "2026-12-24", "2026-12-23", "2026-12-24"]),
        "ticker": ["SHS", "SHS", "SHS", "FPT", "HNXINDEX", "HNXINDEX"],
        "exchange": ["HNX", "HNX", "HNX", "HOSE", "HNX", "HNX"],
        "close": 1.0,
    })
    kept = venues.point_in_time_rows(rows)
    assert list(zip(kept["ticker"], kept["date"].dt.strftime("%d"), kept["exchange"])) == [
        ("SHS", "23", "HNX"), ("SHS", "28", "HOSE"), ("FPT", "24", "HOSE"), ("HNXINDEX", "23", "HNX")]
