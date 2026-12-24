"""Unit & Integration Tests for DQ Quarantine, YAML Weights, Tier Mapping,
Stress Test Engine, FastAPI Endpoints, LLM Numeric Guard, and Data Contract Schema.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from api.main import StressTestRequest, get_bundle, health, run_stress_test_endpoint
from brief.llm_summary import verify_numeric_grounding
from data import clean_cafef_records
from data_loader import validate_price_frame
from ingestion.client import check_price_discrepancy
from risk.config import load_risk_config, load_universe_config
from risk.loan_book import generate_synthetic_loan_book
from risk.metrics import compute_point_in_time_metrics, live_universe_label
from risk.scoring import compute_risk_scores, map_risk_tier
from risk.stress_test import run_custom_stress_test
from risk.venues import index_ended_on, venue_on

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_PATH = PROJECT_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"


def test_cafef_clean_quarantines_zero_and_never_fabricates_one() -> None:
    """Zero/missing prices must be quarantined — NEVER converted to 1 or backward-filled."""
    raw = pd.DataFrame(
        [
            {
                "Ngay": "02/01/2025",
                "GiaDongCua": 0.0,
                "GiaDieuChinh": 0.0,
                "GiaMoCua": 0.0,
                "GiaCaoNhat": 0.0,
                "GiaThapNhat": 0.0,
                "KhoiLuongKhopLenh": 0,
                "GiaTriKhopLenh": 0,
            },
            {
                "Ngay": "03/01/2025",
                "GiaDongCua": 20.0,
                "GiaDieuChinh": 20.0,
                "GiaMoCua": 19.5,
                "GiaCaoNhat": 20.5,
                "GiaThapNhat": 19.2,
                "KhoiLuongKhopLenh": 100000,
                "GiaTriKhopLenh": 2000000000,
            },
        ]
    )
    clean_df, quarantine = clean_cafef_records(raw, symbol="SHS")
    assert len(clean_df) == 1
    assert float(clean_df["close"].iloc[0]) == 20.0
    assert not (clean_df["close"] == 1.0).any()
    assert len(quarantine) == 1
    assert quarantine[0]["check_name"] == "non_positive_or_null_price"


def test_validate_price_frame_no_bfill_and_price_band_quarantine() -> None:
    """Leading NaNs must NOT be backward-filled; >10.5% HNX daily moves must be quarantined."""
    idx = pd.date_range("2025-01-02", periods=4, freq="B")
    df = pd.DataFrame(
        {
            "SHS": [np.nan, 10.0, 10.2, 8.5],  # 10.2 -> 8.5 is -16.67% (band breach!)
            "PVS": [20.0, 0.0, 20.4, 20.6],  # 0.0 must be quarantined and causally ffilled to 20.0
            "HNXINDEX": [220.0, 221.0, 222.0, 220.0],
        },
        index=idx,
    )
    clean, quarantine = validate_price_frame(df, price_band=0.10, band_buffer=0.005)

    # Zero bfill leakage: SHS on day 0 must stay NaN!
    assert pd.isna(clean.loc[idx[0], "SHS"])
    # Causal ffill on PVS day 1 (after quarantining 0.0 -> NaN) fills from day 0 (20.0), NOT day 2
    assert float(clean.loc[idx[1], "PVS"]) == 20.0

    check_names = {q["check_name"] for q in quarantine}
    assert "non_positive_price" in check_names
    assert "missing_close_price" in check_names
    assert "price_band_breach" in check_names


def test_cross_source_price_discrepancy_flagging() -> None:
    d = pd.to_datetime(["2025-11-20", "2025-11-21"])
    p1 = pd.DataFrame({"date": d, "ticker": ["SHS", "SHS"], "close": [22.0, 21.6]})
    p2 = pd.DataFrame({"date": d, "ticker": ["SHS", "SHS"], "close": [22.05, 25.0]})
    issues = check_price_discrepancy(p1, p2, max_rel_diff=0.01)
    assert len(issues) == 1
    assert "SHS|2025-11-21" in issues[0]["key"]


def test_yaml_weights_and_margin_tier_mapping() -> None:
    """Weights must load from YAML and margin tiers must obey exact score + ADTV cutoffs."""
    cfg = load_risk_config()
    assert abs(sum(cfg["weights"].values()) - 1.0) < 1e-9

    assert map_risk_tier(39.9, 50.0, cfg) == ("A", 50)
    assert map_risk_tier(40.0, 50.0, cfg) == ("B", 40)
    assert map_risk_tier(60.0, 50.0, cfg) == ("C", 30)
    assert map_risk_tier(75.0, 50.0, cfg) == ("D", 20)
    assert map_risk_tier(85.0, 50.0, cfg) == ("E", 0)
    # Low ADTV override -> Tier E (0%) regardless of low score
    assert map_risk_tier(15.0, 1.0, cfg) == ("E", 0)

    # Modifying weights in config must deterministically change risk_score (proving zero hardcoding)
    idx = pd.date_range("2025-01-02", periods=60, freq="B")
    rng = np.random.default_rng(7)
    prices = pd.DataFrame(
        {
            "SHS": 15.0 * np.cumprod(1.0 + rng.normal(0, 0.03, 60)),
            "PVI": 50.0 * np.cumprod(1.0 + rng.normal(0, 0.005, 60)),
            "L14": 30.0 * np.cumprod(1.0 + rng.normal(0, 0.04, 60)),
            "HNXINDEX": 220.0 * np.cumprod(1.0 + rng.normal(0, 0.01, 60)),
        },
        index=idx,
    )
    universe_cfg = load_universe_config()
    metrics_df, _ = compute_point_in_time_metrics(prices, risk_cfg=cfg, universe_cfg=universe_cfg)
    s_default = compute_risk_scores(metrics_df, risk_cfg=cfg)

    cfg_vol_only = copy.deepcopy(cfg)
    cfg_vol_only["weights"] = {
        "vol_20d": 1.0,
        "adtv_20d_inv": 0.0,
        "amihud_20d": 0.0,
        "floor_streak": 0.0,
        "max_drawdown_250d": 0.0,
        "beta_120d": 0.0,
    }
    s_vol = compute_risk_scores(metrics_df, risk_cfg=cfg_vol_only)
    assert not np.allclose(s_default["risk_score"].to_numpy(), s_vol["risk_score"].to_numpy())


def test_deterministic_stress_test_and_monotonicity() -> None:
    """Synthetic loan book is reproducible for seed=42 and deeper shocks strictly worsen outcomes."""
    cfg = load_risk_config()
    scorecard = [
        {"ticker": "SHS", "sector": "Financials", "risk_tier": "B", "suggested_margin_ratio": 40, "adtv_20d_bn_vnd": 110.0},
        {"ticker": "CEO", "sector": "Real Estate", "risk_tier": "C", "suggested_margin_ratio": 30, "adtv_20d_bn_vnd": 140.0},
        {"ticker": "PVS", "sector": "Energy", "risk_tier": "A", "suggested_margin_ratio": 50, "adtv_20d_bn_vnd": 95.0},
    ]
    book1 = generate_synthetic_loan_book(scorecard, risk_cfg=cfg, seed=42, num_accounts=500)
    book2 = generate_synthetic_loan_book(scorecard, risk_cfg=cfg, seed=42, num_accounts=500)
    assert book1["book_summary"] == book2["book_summary"]

    mild = run_custom_stress_test(book1["accounts"], shock_pct=-10.0, floor_lock_days=0, target_sector="ALL")
    severe = run_custom_stress_test(book1["accounts"], shock_pct=-30.0, floor_lock_days=3, target_sector="ALL")
    assert severe["accounts_called"] >= mild["accounts_called"]
    assert severe["accounts_force_sell"] >= mild["accounts_force_sell"]
    assert severe["shortfall_bn_vnd"] >= mild["shortfall_bn_vnd"]
    assert severe["locked_collateral_bn_vnd"] > 0.0


def test_llm_anti_hallucination_numeric_guard() -> None:
    """Every number in summary prose must be grounded; any fabricated number must be rejected."""
    allowed = [264.23, -0.82, 11, 17, 0, 1, 142.5]

    grounded_text = (
        "HNX-Index declined -0.82% to 264.23 with negative breadth (11 advancers vs 17 decliners, 1 floor hit). "
        "Turnover led by SHS at 142.50 bn VND."
    )
    ok, checked, rejected = verify_numeric_grounding(grounded_text, allowed)
    assert ok is True
    assert rejected == []
    assert "264.23" in checked
    assert "142.50" in checked

    hallucinated_text = (
        "HNX-Index declined -0.82% to 264.23 while foreign investors net-sold 999.45 bn VND across 42 tickers."
    )
    ok_bad, _checked_bad, rejected_bad = verify_numeric_grounding(hallucinated_text, allowed)
    assert ok_bad is False
    assert "999.45" in rejected_bad
    assert "42" in rejected_bad


def test_dashboard_bundle_matches_data_contract_and_fastapi() -> None:
    """Generated bundle must match `docs/data_contract.md` and serve cleanly via FastAPI."""
    assert BUNDLE_PATH.exists(), "Run scripts/build_dashboard_data.py before pytest"
    bundle = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))

    expected_top_keys = {
        "meta",
        "market_overview",
        "sectors",
        "factor_heatmap",
        "scorecard",
        "alerts",
        "price_series",
        "stress_test",
        "validation",
        "briefs",
        "pipeline",
    }
    assert expected_top_keys.issubset(set(bundle.keys()))
    meta = bundle["meta"]
    n_accounts = int(load_risk_config()["stress_test"]["num_accounts"])
    if meta["data_mode"] == "ohlcv_live":
        # Lean first-paint bundle: per-ticker history lives in lazily-fetched data/tickers/<TICKER>.json.
        assert BUNDLE_PATH.stat().st_size < 1.5 * 1024 * 1024
        assert "ohlcv_recent" not in bundle and "ticker_risk_history" not in bundle
        assert set(bundle["price_series"]) == {"VNINDEX", "VN30", "HNXINDEX", "VN100_EW"}
        td = meta["ticker_data"]
        assert td["count"] == len(bundle["scorecard"])
        tickers_dir = BUNDLE_PATH.parent / "tickers"
        assert {p.stem for p in tickers_dir.glob("*.json")} == {r["ticker"] for r in bundle["scorecard"]}
        for row in bundle["scorecard"][:5]:
            tk_data = json.loads((tickers_dir / f"{row['ticker']}.json").read_text(encoding="utf-8"))
            assert tk_data["ticker"] == row["ticker"]
            assert tk_data["price_series"][-1]["time"] == row["last_trade_date"]  # earlier than the session while suspended
            assert 0 < len(tk_data["ohlcv_recent"]) <= 250
            assert {"open", "high", "low", "close", "volume"} <= set(tk_data["ohlcv_recent"][-1])
            assert tk_data["risk_history"] and "risk_score" in tk_data["risk_history"][-1]
    if meta["data_mode"] == "ohlcv_live":
        assert meta["project_name"] == "VN Market Risk Platform"
        exchanges = ["HOSE"] + [ex for ex in ("HNX",) if venue_on(ex, meta["as_of_date"]) == ex]
        assert meta["universe_name"] == live_universe_label(exchanges)
        assert meta["exchanges"] == exchanges
        assert meta["total_tickers"] == 100 and len(bundle["scorecard"]) == 100
        assert {r["exchange"] for r in bundle["scorecard"]} == set(exchanges)
        assert [i["code"] for i in bundle["market_overview"]["indices"]] == ["VNINDEX", "VN30", "HNXINDEX", "VN100_EW"]
        for code in ("VNINDEX", "VN30", "HNXINDEX"):
            # Full daily history; a handful of source-side index gaps (e.g. early Jan 2020) are left unfilled.
            ended = index_ended_on(code)
            last = min(meta["as_of_date"], ended.isoformat()) if ended else meta["as_of_date"]
            assert bundle["price_series"][code][-1]["time"] == last
            missing = sum(p["time"] > last for p in bundle["price_series"]["VNINDEX"])
            assert len(bundle["price_series"][code]) >= meta["date_range"]["trading_days"] - missing - 5
        for row in bundle["scorecard"]:
            for key in ("index_group", "adtv_20d_bn_vnd", "amihud_20d", "vol_ratio_20d", "high_52w_pct"):
                assert key in row, key
        assert n_accounts == 5000
    else:  # legacy hnx30_daily_prices.csv fallback
        assert meta["total_tickers"] == 30 and len(bundle["scorecard"]) == 30
        assert len(bundle["price_series"]["HNXINDEX"]) == meta["date_range"]["trading_days"]
    assert bundle["stress_test"]["book_summary"]["total_accounts"] == n_accounts
    assert len(bundle["stress_test"]["scenarios"]) == 3
    assert len(bundle["briefs"]) == 5
    assert all(b["guarded_summary"]["guard_passed"] for b in bundle["briefs"])
    assert len(bundle["factor_heatmap"]["cells"]) == 9
    assert "HNXINDEX" in bundle["price_series"]

    # FastAPI endpoints direct handler verification (works offline without httpx)
    health_res = health()
    assert health_res["status"] == "ok"
    assert health_res["accounts_loaded"] == n_accounts

    api_bundle = get_bundle()
    assert api_bundle["meta"]["as_of_date"] == bundle["meta"]["as_of_date"]

    st_json = run_stress_test_endpoint(
        StressTestRequest(
            shock_pct=-20.0,
            floor_lock_days=2,
            target_sector="Real Estate,Financials",
            call_ltv=0.70,
            force_sell_ltv=0.85,
        )
    )
    assert st_json["accounts_called"] > 0
    assert st_json["locked_collateral_bn_vnd"] > 0
