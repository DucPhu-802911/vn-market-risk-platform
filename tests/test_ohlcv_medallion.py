"""Databricks ohlcv_live Medallion (pure-pandas core): Silver DQ rules + Gold parity with the web bundle."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "databricks"))

from ohlcv_medallion import dim_stock_rows, gold_from_fact, is_ohlcv_file, read_bronze_ohlcv, silver_ohlcv  # noqa: E402
from risk.config import load_alerts_config, load_risk_config, load_universe_config  # noqa: E402

OHLCV_GZ = REPO_ROOT / "data" / "vn_market_ohlcv.csv.gz"
BUNDLE = REPO_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"
BANDS = {"HOSE": 0.07, "HNX": 0.10, "UPCOM": 0.15}


def _bronze_row(date: str, ticker: str, exchange: str, o: float, h: float, lo: float, c: float, adj: float) -> dict:
    return {
        "date": date, "ticker": ticker, "exchange": exchange, "open": o, "high": h, "low": lo, "close": c,
        "adj_close": adj, "volume": 1000, "value_vnd": int(c * 1_000_000), "source": "cafef",
        "_ingested_at": "t", "_source_file": "f", "_source_priority": 0,
    }


def test_volume_file_filter() -> None:
    assert is_ohlcv_file(Path("vn_market_ohlcv.csv.gz"))
    assert is_ohlcv_file(Path("vn_market_ohlcv_20261205.csv"))
    assert not is_ohlcv_file(Path("vn_market_ohlcv_quarantine.csv"))
    assert not is_ohlcv_file(Path("vn_market_ohlcv_audit.json"))
    assert not is_ohlcv_file(Path("hnx30_daily_prices.csv"))


def test_silver_quarantines_invalid_rows_and_flags_band_breaches() -> None:
    rows = [
        _bronze_row("2026-01-05", "AAA", "HOSE", 10, 10.2, 9.9, 10.0, 10.0),
        _bronze_row("2026-01-06", "AAA", "HOSE", 10, 10.9, 10, 10.8, 10.8),     # +8% on HOSE -> flagged, kept
        _bronze_row("2026-01-07", "AAA", "HOSE", 11, 10.5, 10.6, 10.7, 10.7),   # high < open -> removed
        _bronze_row("2026-01-05", "BBB", "HNX", 20, 20.5, 19.5, 20, 20),
        _bronze_row("2026-01-06", "BBB", "HNX", 21.5, 21.8, 21.4, 21.8, 21.8),  # +9% on HNX -> within band
        _bronze_row("2026-01-07", "BBB", "HNX", 0, 0, 0, -1, -1),               # non-positive -> removed
    ]
    later = _bronze_row("2026-01-05", "BBB", "HNX", 20, 20.6, 19.5, 20.1, 20.1)
    later["_source_priority"] = 1  # a later landing file wins on the duplicate key
    fact, dq = silver_ohlcv(pd.DataFrame(rows + [later]), BANDS)

    assert len(fact) == 4
    assert float(fact.loc[(fact["ticker"] == "BBB") & (fact["date"] == "2026-01-05"), "close"].iloc[0]) == 20.1
    checks = dict(zip(dq["key"], dq["check_name"]))
    assert checks["AAA|2026-01-07"] == "ohlc_envelope_violation"
    assert checks["BBB|2026-01-07"] == "non_finite_price" or checks["BBB|2026-01-07"] == "non_positive_close"
    assert checks["AAA|2026-01-06"] == "hose_band_breach_flagged"
    assert "BBB|2026-01-06" not in checks


def test_dim_stock_covers_expanded_universe() -> None:
    dim = dim_stock_rows(load_universe_config())
    assert len(dim) == dim["ticker"].nunique() == 100
    assert {"HOSE", "HNX"} <= set(dim["exchange"])
    assert set(dim_stock_rows(load_universe_config(), "2026-12-25")["exchange"]) == {"HOSE", "HNX"}
    assert set(dim_stock_rows(load_universe_config(), "2026-12-28")["exchange"]) == {"HOSE"}


@pytest.mark.skipif(not OHLCV_GZ.exists() or not BUNDLE.exists(), reason="ohlcv_live dataset/bundle not built")
def test_gold_matches_web_bundle_scorecard() -> None:
    bronze = read_bronze_ohlcv([OHLCV_GZ], "2026-01-01T00:00:00Z")
    fact, _dq = silver_ohlcv(bronze, BANDS)
    scored, alerts, data_mode, as_of = gold_from_fact(
        fact, load_risk_config(), load_universe_config(), load_alerts_config()
    )
    bundle = json.loads(BUNDLE.read_text(encoding="utf-8"))
    if bundle["meta"]["data_mode"] != "ohlcv_live":
        pytest.skip("bundle built in legacy mode")
    assert data_mode == "ohlcv_live"
    assert as_of.strftime("%Y-%m-%d") == bundle["meta"]["as_of_date"]
    latest = scored.loc[scored["date"] == as_of].set_index("ticker")["risk_score"]
    for row in bundle["scorecard"]:
        assert latest[row["ticker"]] == pytest.approx(row["risk_score"], abs=0.005 + 1e-6)  # the bundle keeps two decimals
    assert len(alerts) == len(bundle["alerts"])
