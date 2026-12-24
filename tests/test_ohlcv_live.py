"""`ohlcv_live` guarantees: zero look-ahead on real HOSE + HNX OHLCV, exchange-aware price bands
(HOSE +/-7% vs HNX +/-10%), exchange-matched beta, REAL liquidity metrics, exchange-aware bad-event labels,
the 5,000-account multi-exchange stress test, and the Morning Brief's real volume / 52W signals.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Dict, List, Optional

import numpy as np
import pandas as pd
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from brief.build_brief import _unusual_signal  # noqa: E402
from risk.config import load_risk_config, load_universe_config  # noqa: E402
from risk.loan_book import generate_synthetic_loan_book  # noqa: E402
from risk.metrics import compute_ohlcv_live_metrics, compute_point_in_time_metrics, load_ohlcv_long  # noqa: E402
from risk.scoring import compute_risk_scores  # noqa: E402
from risk.stress_test import run_custom_stress_test  # noqa: E402
from risk.validation import compute_live_bad_events  # noqa: E402
from risk.metrics import live_universe_label  # noqa: E402
from risk.venues import index_is_live, venue_on  # noqa: E402

OHLCV_PATH = PROJECT_ROOT / "data" / "vn_market_ohlcv.csv.gz"
BUNDLE_PATH = PROJECT_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"

needs_ohlcv = pytest.mark.skipif(not OHLCV_PATH.exists(), reason="data/vn_market_ohlcv.csv.gz not crawled")


def _long_frame(
    dates: pd.DatetimeIndex,
    ticker: str,
    exchange: str,
    close: np.ndarray,
    adj: Optional[np.ndarray] = None,
    volume: Optional[np.ndarray] = None,
    value_vnd: Optional[np.ndarray] = None,
) -> pd.DataFrame:
    n = len(dates)
    close = np.asarray(close, dtype=float)
    return pd.DataFrame(
        {
            "date": dates,
            "ticker": ticker,
            "exchange": exchange,
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "adj_close": close if adj is None else np.asarray(adj, dtype=float),
            "volume": np.full(n, 1_000_000.0) if volume is None else np.asarray(volume, dtype=float),
            "value_vnd": np.full(n, 20e9) if value_vnd is None else np.asarray(value_vnd, dtype=float),
        }
    )


def _path(start: float, rets: Dict[int, float], n: int) -> np.ndarray:
    out = np.empty(n)
    out[0] = start
    for i in range(1, n):
        out[i] = out[i - 1] * (1.0 + rets.get(i, 0.0))
    return out


# ---------------------------------------------------------------------------------------------
# 1. Zero look-ahead on REAL multi-exchange OHLCV
# ---------------------------------------------------------------------------------------------
@needs_ohlcv
def test_ohlcv_live_real_data_zero_lookahead() -> None:
    """Mutating every OHLCV field strictly after `t` must not change any metric / score / tier at `<= t`."""
    risk_cfg = load_risk_config()
    universe_cfg = load_universe_config()
    full = load_ohlcv_long(OHLCV_PATH)
    keep = ["VNINDEX", "VN30", "HNXINDEX", "HPG", "NVL", "PDR", "SSI", "VND", "SHB", "VIX", "MWG",
            "CEO", "L14", "SHS", "PVS", "HGM", "DP3", "MBS"]
    sub = full.loc[full["ticker"].isin(keep)]
    dates = np.sort(sub["date"].unique())[-400:]
    base = sub.loc[sub["date"].isin(dates)].reset_index(drop=True)
    cutoff = pd.Timestamp(dates[300])

    mutated = base.copy()
    for col in ("open", "high", "low", "close", "adj_close", "volume", "value_vnd"):
        mutated[col] = mutated[col].astype(float)
    fut = mutated["date"] > cutoff
    rng = np.random.default_rng(2024)
    price_shock = rng.uniform(0.15, 8.5, size=int(fut.sum()))
    for col in ("open", "high", "low", "close", "adj_close"):
        mutated.loc[fut, col] = mutated.loc[fut, col].to_numpy() * price_shock
    mutated.loc[fut, "volume"] = mutated.loc[fut, "volume"].to_numpy() * rng.uniform(0.0, 50.0, int(fut.sum()))
    mutated.loc[fut, "value_vnd"] = mutated.loc[fut, "value_vnd"].to_numpy() * rng.uniform(0.0, 50.0, int(fut.sum()))

    m1, mode1 = compute_point_in_time_metrics(base, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    m2, mode2 = compute_point_in_time_metrics(mutated, risk_cfg=risk_cfg, universe_cfg=universe_cfg)
    assert mode1 == mode2 == "ohlcv_live"
    s1 = compute_risk_scores(m1, risk_cfg=risk_cfg)
    s2 = compute_risk_scores(m2, risk_cfg=risk_cfg)

    a = s1.loc[s1["date"] <= cutoff].reset_index(drop=True)
    b = s2.loc[s2["date"] <= cutoff].reset_index(drop=True)
    assert len(a) == len(b) > 0
    assert set(a["exchange"]) == {"HOSE", "HNX"}
    numeric = [
        "close", "adj_close", "volume", "change_1d_pct", "change_5d_pct", "change_1m_pct", "daily_value_bn_vnd",
        "vol_20d", "vol_60d", "beta_120d", "adtv_20d_bn_vnd", "amihud_20d", "days_to_liquidate", "drawdown_pct",
        "high_52w_pct", "max_drawdown_250d", "floor_streak", "floor_days_60d", "vol_ratio_20d", "pct_vol_20d",
        "pct_adtv_20d_inv", "pct_amihud_20d", "pct_floor_streak", "pct_max_drawdown_250d", "pct_beta_120d",
        "risk_score", "prev_risk_score_5d", "score_change_5d", "suggested_margin_ratio",
    ]
    for col in numeric:
        np.testing.assert_allclose(
            a[col].to_numpy(dtype=float), b[col].to_numpy(dtype=float), rtol=0.0, atol=1e-12, equal_nan=True,
            err_msg=f"ohlcv_live look-ahead leakage in '{col}'",
        )
    for col in ("risk_tier", "prev_tier_5d", "is_floor_close", "is_ceiling_close", "is_52w_high", "is_52w_low",
                "price_anomaly", "benchmark"):
        assert (a[col] == b[col]).all(), col

    # Sanity: the mutation is real — post-cutoff metrics DO change, so the identity above is not vacuous.
    a_fut = s1.loc[s1["date"] > cutoff].reset_index(drop=True)
    b_fut = s2.loc[s2["date"] > cutoff].reset_index(drop=True)
    assert not np.allclose(a_fut["adtv_20d_bn_vnd"], b_fut["adtv_20d_bn_vnd"])
    assert not np.allclose(a_fut["risk_score"], b_fut["risk_score"])


# ---------------------------------------------------------------------------------------------
# 2. Exchange-aware floor / ceiling bands (raw close) & corporate-action robustness
# ---------------------------------------------------------------------------------------------
def test_hose_7pct_vs_hnx_10pct_bands_and_outliers() -> None:
    n = 32
    dates = pd.bdate_range("2024-01-02", periods=n)
    hose = _path(10.0, {10: -0.07, 20: 0.069, 25: -0.14, 28: -0.40}, n)
    hnx_raw = _path(20.0, {10: -0.07, 15: -0.10, 25: -0.30}, n)
    hnx_adj = _path(20.0, {10: -0.07, 15: -0.10, 25: -0.01}, n)  # ex-rights day: adjusted move only -1%
    frame = pd.concat(
        [_long_frame(dates, "HSX1", "HOSE", hose), _long_frame(dates, "HNX1", "HNX", hnx_raw, adj=hnx_adj)]
    )
    m, mode = compute_ohlcv_live_metrics(frame, risk_cfg=load_risk_config(), universe_cfg=load_universe_config())
    assert mode == "ohlcv_live"
    hs = m.loc[m["ticker"] == "HSX1"].set_index("date")
    hn = m.loc[m["ticker"] == "HNX1"].set_index("date")

    # -7%: floor on HOSE (band 7%, <= -6.5%) but NOT on HNX (band 10%, <= -9.5%)
    assert bool(hs.loc[dates[10], "is_floor_close"]) is True
    assert bool(hn.loc[dates[10], "is_floor_close"]) is False
    # -10% is an HNX floor; +6.9% is a HOSE ceiling
    assert bool(hn.loc[dates[15], "is_floor_close"]) is True
    assert bool(hs.loc[dates[20], "is_ceiling_close"]) is True
    # -14% raw == adjusted on a HOSE name: impossible under the HOSE band -> exchange transfer, never a floor
    assert hs.loc[dates[25], "price_anomaly"] == "venue_band_or_transfer"
    assert bool(hs.loc[dates[25], "is_floor_close"]) is False
    # Raw -30% but adjusted -1% (corporate action) -> not a floor; adjusted return drives the metrics
    assert hn.loc[dates[25], "price_anomaly"] == "corporate_action"
    assert bool(hn.loc[dates[25], "is_floor_close"]) is False
    assert hn.loc[dates[25], "change_1d_pct"] == pytest.approx(-1.0, abs=1e-9)
    # -40% adjusted move is impossible under any VN band -> excluded from returns, never crashes the pipeline
    assert hs.loc[dates[28], "price_anomaly"] == "unadjusted_outlier"
    assert np.isnan(hs.loc[dates[28], "change_1d_pct"])
    assert int(hs["floor_days_60d"].iloc[-1]) == 1 and int(hn["floor_days_60d"].iloc[-1]) == 1


def test_live_bad_event_label_uses_each_exchange_floor() -> None:
    """Three consecutive -6.9% closes are a 3-session floor streak on HOSE but not on HNX."""
    n = 90
    dates = pd.bdate_range("2024-01-02", periods=n)
    path = _path(10.0, {50: -0.069, 51: -0.069, 52: -0.069}, n)
    wide = pd.DataFrame({"HSX1": path, "HNX1": path}, index=dates)
    bad = compute_live_bad_events(
        wide, wide, {"HSX1": "HOSE", "HNX1": "HNX"}, load_risk_config(),
        horizon_days=20, dd_threshold=-0.30, floor_streak_days=3,
    )
    assert bool(bad.loc[dates[45], "HSX1"]) is True
    assert bool(bad.loc[dates[45], "HNX1"]) is False
    assert bool(bad.loc[dates[10], "HSX1"]) is False  # streak outside the forward 20D window


# ---------------------------------------------------------------------------------------------
# 3. Exchange-matched beta & REAL liquidity metrics
# ---------------------------------------------------------------------------------------------
def _beta_liquidity_frame() -> tuple[pd.DataFrame, pd.DatetimeIndex, Dict[str, np.ndarray]]:
    n = 300
    dates = pd.bdate_range("2023-01-02", periods=n)
    rng = np.random.default_rng(11)
    r_v = rng.normal(0.0, 0.01, n)
    r_h = rng.normal(0.0, 0.01, n)
    r_v[0] = r_h[0] = 0.0
    vnindex = 1000.0 * np.cumprod(1.0 + r_v)
    hnxindex = 200.0 * np.cumprod(1.0 + r_h)
    hose = 30.0 * np.cumprod(1.0 + 2.0 * r_v + rng.normal(0.0, 0.002, n) * (np.arange(n) > 0))
    hnx = 15.0 * np.cumprod(1.0 + 0.5 * r_h + rng.normal(0.0, 0.002, n) * (np.arange(n) > 0))
    volume = rng.uniform(5e5, 2e6, n)
    volume[-1] = volume[-21:-1].mean() * 4.0  # real 4x volume spike on the last session
    value = rng.uniform(5e9, 60e9, n)
    frame = pd.concat(
        [
            _long_frame(dates, "VNINDEX", "HOSE", vnindex),
            _long_frame(dates, "HNXINDEX", "HNX", hnxindex),
            _long_frame(dates, "HSX1", "HOSE", hose, volume=volume, value_vnd=value),
            _long_frame(dates, "HNX1", "HNX", hnx, volume=volume, value_vnd=value),
        ]
    )
    return frame, dates, {"hose": hose, "volume": volume, "value": value}


def test_exchange_matched_beta() -> None:
    frame, dates, _ = _beta_liquidity_frame()
    m, _ = compute_ohlcv_live_metrics(frame, risk_cfg=load_risk_config(), universe_cfg=load_universe_config())
    last = m.loc[m["date"] == dates[-1]].set_index("ticker")
    assert set(last.index) == {"HSX1", "HNX1"}  # indices are benchmarks, never scored
    assert last.loc["HSX1", "benchmark"] == "VNINDEX" and last.loc["HNX1", "benchmark"] == "HNXINDEX"
    # HOSE stock = 2x VNINDEX, HNX stock = 0.5x HNXINDEX (the two indices are independent, so regressing on
    # the wrong exchange benchmark would give ~0)
    assert last.loc["HSX1", "beta_120d"] == pytest.approx(2.0, abs=0.1)
    assert last.loc["HNX1", "beta_120d"] == pytest.approx(0.5, abs=0.1)


def test_real_liquidity_metrics_from_volume_and_value() -> None:
    frame, dates, raw = _beta_liquidity_frame()
    m, _ = compute_ohlcv_live_metrics(frame, risk_cfg=load_risk_config(), universe_cfg=load_universe_config())
    row = m.loc[(m["date"] == dates[-1]) & (m["ticker"] == "HSX1")].iloc[0]
    value_bn = raw["value"] / 1e9
    assert row["daily_value_bn_vnd"] == pytest.approx(value_bn[-1], rel=1e-12)
    assert row["adtv_20d_bn_vnd"] == pytest.approx(value_bn[-20:].mean(), rel=1e-12)
    rets = np.abs(np.diff(raw["hose"]) / raw["hose"][:-1])
    assert row["amihud_20d"] == pytest.approx(np.mean(rets[-20:] / np.maximum(value_bn[-20:], 0.01)), rel=1e-9)
    assert row["vol_ratio_20d"] == pytest.approx(4.0, rel=1e-12)
    hi = raw["hose"][-250:].max()
    assert row["high_52w_pct"] == pytest.approx((raw["hose"][-1] / hi - 1.0) * 100.0, abs=1e-9)


# ---------------------------------------------------------------------------------------------
# 4. 5,000-account multi-exchange stress test
# ---------------------------------------------------------------------------------------------
def test_exchange_aware_floor_lock_depth() -> None:
    """3 floor sessions: HOSE 0.93^3 - 1 = -19.56%, HNX 0.90^3 - 1 = -27.10% on identical positions."""
    bands = {k: float(v) for k, v in load_risk_config()["price_bands"].items()}

    def acc(exchange: str) -> List[dict]:
        return [{
            "account_id": f"ACC-{exchange}",
            "positions": [{"ticker": "X", "sector": "Real Estate", "exchange": exchange, "market_value_mn_vnd": 100.0}],
            "loan_mn_vnd": 50.0, "collateral_mn_vnd": 100.0, "ltv_pct": 50.0,
        }]

    kw = dict(shock_pct=-19.56, floor_lock_days=3, target_sector="Real Estate", price_bands=bands)
    hose = run_custom_stress_test(acc("HOSE"), **kw)
    hnx = run_custom_stress_test(acc("HNX"), **kw)
    assert hose["floor_drop_pct_by_exchange"]["HOSE"] == pytest.approx(-19.56, abs=0.01)
    assert hose["floor_drop_pct_by_exchange"]["HNX"] == pytest.approx(-27.10, abs=0.01)
    assert hose["stressed_avg_ltv_pct"] == pytest.approx(50.0 / (100.0 * 0.93 ** 3) * 100.0, abs=0.01)
    assert hnx["stressed_avg_ltv_pct"] == pytest.approx(50.0 / (100.0 * 0.90 ** 3) * 100.0, abs=0.01)
    assert hose["locked_collateral_bn_vnd"] == 0.0  # not force-sold at 62% LTV


@pytest.fixture(scope="module")
def bundle() -> dict:
    if not BUNDLE_PATH.exists():
        pytest.skip("Run scripts/build_dashboard_data.py first")
    data = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))
    if data["meta"]["data_mode"] != "ohlcv_live":
        pytest.skip("bundle built in legacy eod_close_proxy mode")
    return data


def test_5000_account_book_spans_every_exchange(bundle: dict) -> None:
    cfg = load_risk_config()
    b1 = generate_synthetic_loan_book(bundle["scorecard"], risk_cfg=cfg)
    b2 = generate_synthetic_loan_book(bundle["scorecard"], risk_cfg=cfg)
    summary = b1["book_summary"]
    assert summary == b2["book_summary"] == bundle["stress_test"]["book_summary"]  # seed=42, reproducible
    assert summary["seed"] == 42 and summary["total_accounts"] == len(b1["accounts"]) == 5000
    assert set(summary["positions_by_exchange"]) == {r["exchange"] for r in bundle["scorecard"]}
    assert min(summary["positions_by_exchange"].values()) > 0
    exch = {r["ticker"]: r["exchange"] for r in bundle["scorecard"]}
    tickers_held = set()
    for a in b1["accounts"]:
        for p in a["positions"]:
            assert p["exchange"] == exch[p["ticker"]]
            tickers_held.add(p["ticker"])
    eligible = {r["ticker"] for r in bundle["scorecard"] if r["risk_tier"] != "E" and not r["regulatory_ineligible"]}
    assert tickers_held == eligible  # tier E and officially non-marginable names (0% margin) are never pledged
    sample = bundle["stress_test"]["account_sample"]
    assert len(sample) == 400 and all("exchange" in p for a in sample for p in a["positions"])


def test_canonical_scenarios_exchange_aware_and_ordered(bundle: dict) -> None:
    s1, s2, s3 = bundle["stress_test"]["scenarios"]
    assert s1["name"] == "Broad Market -10% (3 Sessions)" and s1["shock_pct"] == -10.0
    assert s2["name"] == "Real Estate & Financials Floor Lock (3 Sessions)"
    assert s2["floor_drop_pct_by_exchange"]["HOSE"] == pytest.approx(-19.56, abs=0.01)
    assert s2["floor_drop_pct_by_exchange"]["HNX"] == pytest.approx(-27.1, abs=0.01)
    assert s3["name"] == "2022-2023 VN Market Crash Historical Replay" and s3["floor_lock_days"] == 2
    shocks = s3["ticker_shocks_pct"]
    assert len(shocks) == 100
    # Real 2022-2023 cascades: each of these fell far more than any single 3-session floor lock
    for tk in ("NVL", "PDR", "DIG", "CEO", "L14", "VND", "HSG", "NKG"):
        assert shocks[tk] <= -35.0, tk
    assert s1["accounts_force_sell"] <= s2["accounts_force_sell"] <= s3["accounts_force_sell"]
    assert s3["shortfall_bn_vnd"] > s2["shortfall_bn_vnd"] >= s1["shortfall_bn_vnd"]


# ---------------------------------------------------------------------------------------------
# 5. Morning Brief: real volume & 52W signals + numeric guard on every brief
# ---------------------------------------------------------------------------------------------
def test_unusual_signals_volume_spike_and_52w() -> None:
    base = {"ticker": "HPG", "drawdown_pct": -3.0, "vol_20d": 25.0, "change_1d_pct": 1.2,
            "is_floor_close": False, "is_ceiling_close": False, "is_52w_high": False, "is_52w_low": False,
            "vol_ratio_20d": 1.1}
    assert _unusual_signal(pd.Series(base), 3.0) is None
    spike = _unusual_signal(pd.Series({**base, "vol_ratio_20d": 3.4}), 3.0)
    assert spike["signal"] == "VOLUME_SPIKE" and "3.4x" in spike["detail"]
    assert _unusual_signal(pd.Series({**base, "is_52w_high": True}), 3.0)["signal"] == "52W_HIGH"
    assert _unusual_signal(pd.Series({**base, "is_52w_low": True, "change_1d_pct": -1.2}), 3.0)["signal"] == "52W_LOW"
    # Flat at the low of the day before: not a new low
    assert _unusual_signal(pd.Series({**base, "is_52w_low": True, "change_1d_pct": 0.0}), 3.0) is None
    # Floor-limit dominates a simultaneous volume spike
    assert _unusual_signal(pd.Series({**base, "vol_ratio_20d": 5.0, "is_floor_close": True}), 3.0)["signal"] == "FLOOR_LIMIT_HIT"
    # Close-only proxy rows (no real volume column) never fabricate a VOLUME_SPIKE
    legacy = {k: v for k, v in base.items() if k not in ("vol_ratio_20d", "is_52w_high", "is_52w_low")}
    assert _unusual_signal(pd.Series(legacy), 3.0) is None


def test_live_briefs_cover_three_indices_and_pass_guard(bundle: dict) -> None:
    for brief in bundle["briefs"]:
        day = brief["date"]
        codes = ["VNINDEX", "VN30", "HNXINDEX", "VN100_EW"]
        assert [i["code"] for i in brief["indices_summary"]] == [c for c in codes if index_is_live(c, day)]
        guard = brief["guarded_summary"]
        assert guard["guard_passed"] is True and guard["rejected_numbers"] == []
        assert live_universe_label({"HOSE", venue_on("HNX", day)}) in brief["html"]
    signals = {u["signal"] for b in bundle["briefs"] for u in b["unusual_signals"]}
    assert "VOLUME_SPIKE" in signals and ({"52W_HIGH", "52W_LOW"} & signals)
