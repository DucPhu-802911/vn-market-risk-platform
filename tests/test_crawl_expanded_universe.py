"""Offline tests for the expanded-universe crawler (no network) and universe.yml integrity."""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from ingestion.crawl_expanded_universe import Symbol, band_audit, build_symbol_list, normalize_symbol, validate_rows
from risk.config import get_ticker_metadata_map, load_universe_config

HPG = Symbol("HPG", "HOSE", "VN30", "HPG", "HPG", False)
START, END = datetime(2020, 1, 1), datetime(2026, 12, 31)


def _cafef(dates, raw_close, adj_close, volume=1_000_000.0):
    """Frame in CafeFSource.fetch_ohlcv output shape (adjusted OHL, adjusted close, raw_close)."""
    raw = np.asarray(raw_close, dtype=float)
    adj = np.asarray(adj_close, dtype=float)
    k = adj / raw
    return pd.DataFrame(
        {
            "date": pd.to_datetime(dates), "ticker": "HPG",
            "open": raw * k, "high": raw * 1.01 * k, "low": raw * 0.99 * k,
            "close": adj, "raw_close": raw, "volume": volume,
            "value_vnd": raw * volume * 1000.0, "source": "cafef",
        }
    )


def _vnd(dates, adj_close, volume=1_000_000.0):
    adj = np.asarray(adj_close, dtype=float)
    return pd.DataFrame(
        {
            "date": pd.to_datetime(dates), "ticker": "HPG",
            "open": adj, "high": adj * 1.01, "low": adj * 0.99, "close": adj, "raw_close": adj,
            "volume": volume, "value_vnd": adj * volume * 1000.0, "source": "vndirect_fallback",
        }
    )


def test_universe_has_100_unique_equities_and_3_indices():
    cfg = load_universe_config()
    syms = build_symbol_list(cfg)  # raises on duplicates
    equities = [s for s in syms if not s.is_index]
    assert len(equities) == 100
    assert {s.ticker for s in syms if s.is_index} == {"VNINDEX", "VN30", "HNXINDEX"}
    assert {s.exchange for s in equities} == {"HOSE", "HNX"}
    assert {s.index_group for s in equities} == {"VN30", "HOSE_MID", "HNX30"}
    meta = get_ticker_metadata_map(cfg)
    for s in equities:
        m = meta[s.ticker]
        assert m["company_name"] and m["sector"] and m["index_group"] == s.index_group
        assert (m["exchange"] == "HNX") == (s.index_group == "HNX30")


def test_normalize_recovers_raw_ohlc_and_keeps_adjusted_close():
    dates = pd.bdate_range("2024-01-01", periods=5)
    p = _cafef(dates, [20.0, 20.5, 21.0, 20.8, 21.2], [10.0, 10.25, 10.5, 10.4, 10.6])
    out, stats = normalize_symbol(HPG, p, _vnd(dates, [10.0, 10.25, 10.5, 10.4, 10.6]))
    assert np.allclose(out["close"], [20.0, 20.5, 21.0, 20.8, 21.2])
    assert np.allclose(out["open"], out["close"])  # raw open == raw close in the fixture
    assert np.allclose(out["adj_close"], [10.0, 10.25, 10.5, 10.4, 10.6])
    assert (out["source"] == "cafef").all()
    assert stats["unit_mismatch_1000x"] is False


def test_unit_mismatch_flagged():
    dates = pd.bdate_range("2024-01-01", periods=5)
    p = _cafef(dates, [20.0] * 5, [20.0] * 5)
    _, stats = normalize_symbol(HPG, p, _vnd(dates, [20000.0] * 5))
    assert stats["unit_mismatch_1000x"] is True


def test_gap_fill_rebases_onto_raw_basis_and_skips_corporate_action_gaps():
    dates = pd.bdate_range("2024-01-01", periods=10)
    adj = np.linspace(10.0, 11.0, 10)
    raw = adj * 2.0
    keep = [d for i, d in enumerate(dates) if i != 6]
    p = _cafef(keep, np.delete(raw, 6), np.delete(adj, 6))
    out, stats = normalize_symbol(HPG, p, _vnd(dates, adj))
    gap = out.loc[out["date"] == dates[6]].iloc[0]
    assert gap["source"] == "vndirect_gapfill"
    assert abs(gap["close"] - round(raw[6], 2)) < 1e-9
    assert abs(gap["adj_close"] - adj[6]) < 1e-9
    assert stats["gapfill_rows"] == 1

    # Corporate action straddling the gap: adj/raw factor differs before vs after -> no splice.
    raw_ca = raw.copy()
    raw_ca[7:] = adj[7:] * 3.0
    p_ca = _cafef(keep, np.delete(raw_ca, 6), np.delete(adj, 6))
    out_ca, stats_ca = normalize_symbol(HPG, p_ca, _vnd(dates, adj))
    assert dates[6] not in set(out_ca["date"])
    assert stats_ca["gapfill_skipped_basis_mismatch"] == 1


def test_validate_quarantines_bad_rows_and_pins_no_trade_sessions():
    dates = pd.bdate_range("2024-01-01", periods=5)
    df = pd.DataFrame(
        {
            "date": dates, "ticker": "HPG", "exchange": "HOSE",
            "open": [20.0, 0.0, 20.0, 20.0, 20.0],
            "high": [20.5, 0.0, 19.0, 20.5, 20.5],   # row 2: high < open/close
            "low": [19.5, 0.0, 19.5, 19.5, 19.5],
            "close": [20.0, 20.0, 20.0, -1.0, 20.0],  # row 3: non-positive close
            "adj_close": [20.0, 20.0, 20.0, 20.0, 20.0],
            "volume": [100.0, 0.0, 100.0, 100.0, -5.0],  # row 1: no-trade; row 4: negative volume
            "value_vnd": [2e6, 0.0, 2e6, 2e6, 2e6],
            "source": "cafef",
        }
    )
    clean, quar, counts = validate_rows(df, START, END)
    assert list(clean["date"]) == [dates[0], dates[1]]
    pinned = clean.loc[clean["date"] == dates[1]].iloc[0]
    assert pinned["open"] == pinned["high"] == pinned["low"] == 20.0
    assert counts["notrade_ohl_pinned_to_close"] == 1
    assert set(quar["reason"]) == {"ohlc_envelope_violation", "non_positive_close", "negative_volume"}


def test_band_audit_ignores_ex_dates_and_counts_real_breaches():
    dates = pd.bdate_range("2021-01-04", periods=4)
    df = pd.DataFrame(
        {
            "date": dates,
            "close": [10.0, 11.0, 5.5, 5.6],        # +10% (breach on a 7% band), then a 2:1 split
            "adj_close": [5.0, 5.5, 5.5, 5.6],
        }
    )
    assert band_audit(df, 0.07) == {"2021": 1}
    assert band_audit(df, 0.10) == {}


def test_index_vndirect_gapfill_and_fallback_do_not_multiply_index_points_by_volume():
    """Root cause: index close is points (not thousand VND/share), so close*volume*1000 is ~60x wrong."""
    vnindex = Symbol("VNINDEX", "HOSE", "INDEX", "VNINDEX", "VNINDEX", True)
    dates = pd.bdate_range("2026-12-01", periods=9)  # 9 business days; last is missing in CafeF
    levels = np.full(9, 1667.65)
    p = pd.DataFrame(
        {
            "date": dates[:-1], "ticker": "VNINDEX",
            "open": levels[:-1], "high": levels[:-1], "low": levels[:-1],
            "close": levels[:-1], "raw_close": levels[:-1],
            "volume": 500_000_000.0, "value_vnd": 10e12, "source": "cafef",
        }
    )
    f = pd.DataFrame(
        {
            "date": dates, "ticker": "VNINDEX",
            "open": levels, "high": levels, "low": levels,
            "close": levels, "raw_close": levels,
            "volume": 60_091_741.0, "value_vnd": levels * 60_091_741.0 * 1000.0,
            "source": "vndirect_fallback",
        }
    )
    out, stats = normalize_symbol(vnindex, p, f)
    gap = out.loc[out["date"] == dates[-1]].iloc[0]
    assert gap["source"] == "vndirect_gapfill"
    assert float(gap["value_vnd"]) == 0.0
    assert stats["gapfill_rows"] == 1

    # Whole-history VNDirect fallback for an index must also not fabricate index_level * volume * 1000.
    empty_p = p.iloc[0:0].copy()
    fb_out, fb_stats = normalize_symbol(vnindex, empty_p, f)
    assert fb_stats["whole_history_fallback"] is True
    assert (fb_out["value_vnd"] == 0.0).all()


def test_validate_quarantines_absurd_index_value_relative_to_recent_history():
    dates = pd.bdate_range("2026-11-10", periods=22)
    values = [9.5e12] * 20 + [0.0, 100_211_991_878_650.0]  # 0.0 is valid (missing); 100T (~10.5x) is absurd
    df = pd.DataFrame(
        {
            "date": dates, "ticker": "VNINDEX", "exchange": "HOSE",
            "open": 1660.0, "high": 1670.0, "low": 1655.0, "close": 1667.65, "adj_close": 1667.65,
            "volume": 500_000_000.0, "value_vnd": values, "source": "cafef",
        }
    )
    clean, quar, counts = validate_rows(df, START, END, is_index=True)
    assert len(quar) == 1
    assert quar["date"].iloc[0] == dates[-1]
    assert quar["reason"].iloc[0] == "index_value_outlier"
    assert counts["index_value_outlier"] == 1
    assert dates[-2] in set(clean["date"])  # 0.0 value_vnd stays clean

    # Equities can legitimately have 10x+ turnover spikes and are NOT subject to the index-only rule.
    eq = df.assign(ticker="HPG")
    clean_eq, quar_eq, _ = validate_rows(eq, START, END, is_index=False)
    assert len(quar_eq) == 0 and len(clean_eq) == len(dates)
