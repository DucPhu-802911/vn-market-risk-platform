"""Offline TDD tests for delisted OHLCV parser, PIT universe filter, survivorship study,
and daily VN30/HNX30 constituents archiving (fixture files, zero network calls).
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# ---------------------------------------------------------------------------
# 1. Delisted CafeF parser & crawler (fixture-based, no network)
# ---------------------------------------------------------------------------
def test_delisted_parser_parses_fixture_quarantines_and_trims() -> None:
    from ingestion.crawl_delisted import (
        DELISTED_OUTPUT_COLUMNS,
        DelistedSymbol,
        parse_cafef_delisted_payloads,
        process_delisted_symbol,
    )

    payload = json.loads((FIXTURES_DIR / "cafef_ros_sample.json").read_text(encoding="utf-8"))
    sym = DelistedSymbol(
        ticker="ROS",
        company_name="FLC Faros Construction JSC",
        exchange="HOSE",
        sector="Industrials",
        group="FLC_GROUP",
        delisting_date="2022-09-05",
        reason="Mandatory HOSE delisting 2022-09-05",
    )

    raw_df = parse_cafef_delisted_payloads([payload], sym)
    assert len(raw_df) == 6
    assert list(raw_df["date"].dt.strftime("%Y-%m-%d")) == [
        "2022-08-08",
        "2022-08-09",
        "2022-08-10",
        "2022-08-11",
        "2022-08-12",
        "2022-09-15",
    ]

    clean, quar, stats = process_delisted_symbol(
        sym, raw_df, start=datetime(2020, 1, 1), end=datetime(2026, 12, 11)
    )
    assert list(clean.columns) == DELISTED_OUTPUT_COLUMNS
    # 2022-09-15 is strictly after delisting_date (2022-09-05) -> trimmed
    # 2022-08-12 is a trailing zero-volume session after last active trade 2022-08-11 -> trimmed
    # 2022-08-10 has high=2.40 < close=2.69 -> quarantined (ohlc_envelope_violation)
    # 2022-08-09 is an interior no-trade session (volume=0, O/H/L=0) -> kept with O/H/L pinned to close
    assert list(clean["date"].dt.strftime("%Y-%m-%d")) == ["2022-08-08", "2022-08-09", "2022-08-11"]
    assert (clean["delisting_date"] == "2022-09-05").all()
    assert (clean["source"] == "cafef_delisted").all()
    assert (clean["exchange"] == "HOSE").all()

    pinned = clean.loc[clean["date"] == pd.Timestamp("2022-08-09")].iloc[0]
    assert pinned["open"] == pinned["high"] == pinned["low"] == 2.89

    active_row = clean.loc[clean["date"] == pd.Timestamp("2022-08-11")].iloc[0]
    assert active_row["value_vnd"] == pytest.approx(21.34e9, rel=1e-6)
    assert active_row["volume"] == 8_500_000

    assert len(quar) == 1
    assert quar["date"].iloc[0] == pd.Timestamp("2022-08-10")
    assert quar["reason"].iloc[0] == "ohlc_envelope_violation"
    assert stats["post_delisting_trimmed"] == 1
    assert stats["trailing_zero_vol_trimmed"] == 1
    assert stats["active_sessions"] == 2


def test_delisted_crawler_rate_limits_retries_caches_and_drops_frozen(tmp_path: Path) -> None:
    from ingestion.crawl_delisted import DelistedSymbol, run_delisted_crawl

    ros_payload = json.loads((FIXTURES_DIR / "cafef_ros_sample.json").read_text(encoding="utf-8"))
    frozen_payload = {
        "Success": True,
        "Data": {
            "TotalCount": 2,
            "Data": [
                {
                    "Symbol": "FLC",
                    "Ngay": "10/03/2023",
                    "GiaDieuChinh": 3.5,
                    "GiaDongCua": 3.5,
                    "GiaMoCua": 0.0,
                    "GiaCaoNhat": 0.0,
                    "GiaThapNhat": 0.0,
                    "KhoiLuongKhopLenh": 0,
                    "GiaTriKhopLenh": 0.0,
                },
                {
                    "Symbol": "FLC",
                    "Ngay": "09/03/2023",
                    "GiaDieuChinh": 3.5,
                    "GiaDongCua": 3.5,
                    "GiaMoCua": 0.0,
                    "GiaCaoNhat": 0.0,
                    "GiaThapNhat": 0.0,
                    "KhoiLuongKhopLenh": 0,
                    "GiaTriKhopLenh": 0.0,
                },
            ],
        },
    }

    class _Resp:
        def __init__(self, status: int, body: Dict[str, Any]) -> None:
            self.status_code = status
            self._body = body

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                import requests

                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self) -> Dict[str, Any]:
            return self._body

    class _FakeSession:
        def __init__(self) -> None:
            self.calls: List[Dict[str, Any]] = []
            self._ros_attempts = 0

        def get(self, url: str, params: Dict[str, Any], timeout: float = 20.0) -> _Resp:
            self.calls.append({"url": url, "params": dict(params)})
            sym = params["Symbol"]
            if sym == "ROS":
                self._ros_attempts += 1
                if self._ros_attempts == 1:
                    return _Resp(503, {})  # transient error -> must retry
                return _Resp(200, ros_payload)
            return _Resp(200, frozen_payload)

    sleeps: List[float] = []
    clock = {"t": 100.0}

    def fake_mono() -> float:
        return clock["t"]

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        clock["t"] += sec

    symbols = [
        DelistedSymbol("ROS", "FLC Faros", "HOSE", "Industrials", "FLC_GROUP", "2022-09-05", "Delisted"),
        DelistedSymbol("FLC", "FLC Group", "HOSE", "Real Estate", "FLC_GROUP", "2023-02-20", "Delisted"),
    ]
    bronze_dir = tmp_path / "bronze"
    out_gz = tmp_path / "delisted_ohlcv.csv.gz"
    sess = _FakeSession()

    summary = run_delisted_crawl(
        start=datetime(2022, 1, 1),
        end=datetime(2022, 12, 31),
        output_path=out_gz,
        bronze_dir=bronze_dir,
        symbols=symbols,
        max_rps=1.0,
        min_active_sessions=2,
        session=sess,
        monotonic=fake_mono,
        sleep=fake_sleep,
    )
    assert out_gz.exists()
    assert (bronze_dir / "ROS_2022.json").exists()
    assert (bronze_dir / "FLC_2022.json").exists()
    # Polite <= 1 req/s pacing + backoff retry sleep
    assert len(sleeps) >= 2
    assert summary["symbols_kept"] == 1
    assert "FLC" in summary["dropped_symbols"]

    # Second run with use_cache=True must NOT call the network session at all
    sess_cached = _FakeSession()
    summary2 = run_delisted_crawl(
        start=datetime(2022, 1, 1),
        end=datetime(2022, 12, 31),
        output_path=out_gz,
        bronze_dir=bronze_dir,
        symbols=symbols,
        use_cache=True,
        min_active_sessions=2,
        session=sess_cached,
    )
    assert len(sess_cached.calls) == 0
    assert summary2["rows"] == summary["rows"]


# ---------------------------------------------------------------------------
# 2. Point-in-time (PIT) universe filter & zero look-ahead
# ---------------------------------------------------------------------------
def test_pit_universe_filter_enforces_first_and_last_trading_day() -> None:
    from risk.validation import compute_pit_bounds, filter_pit_universe

    df = pd.DataFrame(
        {
            "date": pd.to_datetime(
                [
                    "2021-01-04", "2021-01-05", "2021-01-06", "2021-01-07",  # SURV
                    "2021-01-05", "2021-01-06", "2021-01-07",  # DEL1 (delisted 2021-01-06)
                ]
            ),
            "ticker": ["SURV", "SURV", "SURV", "SURV", "DEL1", "DEL1", "DEL1"],
            "delisting_date": [None, None, None, None, "2021-01-06", "2021-01-06", "2021-01-06"],
            "close": [10.0, 10.1, 10.2, 10.3, 5.0, 4.65, 4.65],
        }
    )

    bounds = compute_pit_bounds(df)
    assert bounds.loc["DEL1", "first_trading_day"] == pd.Timestamp("2021-01-05")
    assert bounds.loc["DEL1", "last_trading_day"] == pd.Timestamp("2021-01-06")

    filtered = filter_pit_universe(df)
    del_dates = sorted(filtered.loc[filtered["ticker"] == "DEL1", "date"].dt.strftime("%Y-%m-%d"))
    assert del_dates == ["2021-01-05", "2021-01-06"]

    # Point-in-time slice before listing, during listing, and after delisting
    assert set(filter_pit_universe(df, as_of_date="2021-01-04")["ticker"]) == {"SURV"}
    assert set(filter_pit_universe(df, as_of_date="2021-01-05")["ticker"]) == {"SURV", "DEL1"}
    assert set(filter_pit_universe(df, as_of_date="2021-01-06")["ticker"]) == {"SURV", "DEL1"}
    assert set(filter_pit_universe(df, as_of_date="2021-01-07")["ticker"]) == {"SURV"}


def _build_synthetic_survivorship_frames() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build deterministic 12-survivor + 3-delisted synthetic OHLCV frames (no network)."""
    n_days = 420
    dates = pd.bdate_range("2020-01-02", periods=n_days)
    rng = np.random.default_rng(7)

    mkt_ret = rng.normal(0.0003, 0.01, n_days)
    mkt_ret[0] = 0.0
    vnindex = 1000.0 * np.cumprod(1.0 + mkt_ret)
    hnxindex = 150.0 * np.cumprod(1.0 + mkt_ret * 1.1)

    rows_curr: List[pd.DataFrame] = [
        pd.DataFrame(
            {
                "date": dates, "ticker": "VNINDEX", "exchange": "HOSE",
                "open": vnindex, "high": vnindex, "low": vnindex, "close": vnindex, "adj_close": vnindex,
                "volume": 5e8, "value_vnd": 1e13, "source": "cafef",
            }
        ),
        pd.DataFrame(
            {
                "date": dates, "ticker": "HNXINDEX", "exchange": "HNX",
                "open": hnxindex, "high": hnxindex, "low": hnxindex, "close": hnxindex, "adj_close": hnxindex,
                "volume": 1e8, "value_vnd": 2e12, "source": "cafef",
            }
        ),
    ]

    for i in range(12):
        tk = f"SURV{i:02d}"
        ex = "HOSE" if i < 9 else "HNX"
        r = 0.8 * mkt_ret + rng.normal(0.0002, 0.012, n_days)
        r[0] = 0.0
        px = (20.0 + i) * np.cumprod(1.0 + r)
        vol = rng.uniform(5e5, 2e6, n_days)
        rows_curr.append(
            pd.DataFrame(
                {
                    "date": dates, "ticker": tk, "exchange": ex,
                    "open": px, "high": px * 1.01, "low": px * 0.99, "close": px, "adj_close": px,
                    "volume": vol, "value_vnd": px * vol * 1000.0, "source": "cafef",
                }
            )
        )

    rows_del: List[pd.DataFrame] = []
    # 3 delisted names that trade normally, then suffer severe floor-lock crashes & illiquidity before dying
    specs = [
        ("DEL_A", "HOSE", 280),
        ("DEL_B", "HOSE", 320),
        ("DEL_C", "HNX", 350),
    ]
    for tk, ex, end_idx in specs:
        d_sub = dates[:end_idx]
        r = rng.normal(0.0005, 0.02, end_idx)
        r[0] = 0.0
        # Severe collapse in final 40 sessions with consecutive floor closes and drying liquidity
        floor_step = -0.069 if ex == "HOSE" else -0.098
        for k in range(end_idx - 40, end_idx):
            r[k] = floor_step if (k % 2 == 0) else -0.03
        px = 15.0 * np.cumprod(1.0 + r)
        vol = np.full(end_idx, 1_500_000.0)
        vol[end_idx - 35 :] = 40_000.0  # liquidity evaporates during collapse
        val = px * vol * 1000.0
        delist_str = d_sub[-1].strftime("%Y-%m-%d")
        rows_del.append(
            pd.DataFrame(
                {
                    "date": d_sub, "ticker": tk, "exchange": ex,
                    "open": px, "high": px * 1.005, "low": px * 0.995, "close": px, "adj_close": px,
                    "volume": vol, "value_vnd": val, "delisting_date": delist_str, "source": "cafef_delisted",
                }
            )
        )

    return pd.concat(rows_curr, ignore_index=True), pd.concat(rows_del, ignore_index=True)


def test_survivorship_combined_pit_zero_lookahead() -> None:
    from risk.config import load_risk_config, load_universe_config
    from risk.metrics import compute_point_in_time_metrics
    from risk.scoring import compute_risk_scores
    from risk.validation import filter_pit_universe

    curr, delisted = _build_synthetic_survivorship_frames()
    combined = pd.concat([curr, filter_pit_universe(delisted).drop(columns=["delisting_date"])], ignore_index=True)
    all_dates = np.sort(combined["date"].unique())
    cutoff = pd.Timestamp(all_dates[250])

    mutated = combined.copy()
    fut = mutated["date"] > cutoff
    mutated.loc[fut, "close"] = mutated.loc[fut, "close"] * 3.5
    mutated.loc[fut, "adj_close"] = mutated.loc[fut, "adj_close"] * 3.5
    mutated.loc[fut, "value_vnd"] = mutated.loc[fut, "value_vnd"] * 0.1

    risk_cfg = load_risk_config()
    uni_cfg = load_universe_config()
    s1 = compute_risk_scores(compute_point_in_time_metrics(combined, risk_cfg=risk_cfg, universe_cfg=uni_cfg)[0], risk_cfg=risk_cfg)
    s2 = compute_risk_scores(compute_point_in_time_metrics(mutated, risk_cfg=risk_cfg, universe_cfg=uni_cfg)[0], risk_cfg=risk_cfg)

    a = s1.loc[s1["date"] <= cutoff].reset_index(drop=True)
    b = s2.loc[s2["date"] <= cutoff].reset_index(drop=True)
    np.testing.assert_allclose(a["risk_score"].to_numpy(), b["risk_score"].to_numpy(), rtol=0.0, atol=1e-12)
    assert (a["risk_tier"] == b["risk_tier"]).all()

    # Delisted ticker DEL_A (last trading day = all_dates[279]) must NOT exist in scored_df after all_dates[279]
    del_a_max = s1.loc[s1["ticker"] == "DEL_A", "date"].max()
    assert del_a_max == pd.Timestamp(all_dates[279])


# ---------------------------------------------------------------------------
# 3. Survivorship study & Markdown validation report section
# ---------------------------------------------------------------------------
def test_survivorship_study_side_by_side_and_report_section(tmp_path: Path) -> None:
    from risk.config import load_risk_config, load_universe_config
    from risk.metrics import compute_point_in_time_metrics, ohlcv_to_wide
    from risk.scoring import compute_risk_scores
    from risk.validation import run_survivorship_study, run_walkforward_validation, write_validation_report

    curr, delisted = _build_synthetic_survivorship_frames()
    risk_cfg = load_risk_config()
    uni_cfg = load_universe_config()

    m_curr, data_mode = compute_point_in_time_metrics(curr, risk_cfg=risk_cfg, universe_cfg=uni_cfg)
    s_curr = compute_risk_scores(m_curr, risk_cfg=risk_cfg)
    adj_w = ohlcv_to_wide(curr, "adj_close")
    close_w = ohlcv_to_wide(curr, "close").reindex(adj_w.index)
    ex_curr = curr.groupby("ticker")["exchange"].last().to_dict()
    val_curr = run_walkforward_validation(
        s_curr, adj_w, risk_cfg=risk_cfg, benchmark_col="VNINDEX", close_df=close_w, exchange_by_ticker=ex_curr
    )

    study = run_survivorship_study(
        current_ohlcv=curr,
        delisted_ohlcv=delisted,
        current_validation=val_curr,
        risk_cfg=risk_cfg,
        universe_cfg=uni_cfg,
        benchmark_col="VNINDEX",
    )

    assert study["data_mode"] == data_mode == "ohlcv_live"
    assert study["delisted_count"] == 3
    assert set(study["delisted_tickers"]) == {"DEL_A", "DEL_B", "DEL_C"}

    comp = study["headline_comparison"]
    assert comp["combined"]["total_stock_months"] > comp["current"]["total_stock_months"]
    assert comp["combined"]["total_bad_events"] > comp["current"]["total_bad_events"]
    assert len(comp["models"]) == 3

    # Pre-delisting 60D & 120D ranking: collapsing names must be flagged Tier D/E before final day
    by_tk = {r["ticker"]: r for r in study["pre_delisting_windows"]}
    assert set(by_tk) == {"DEL_A", "DEL_B", "DEL_C"}
    for tk in ("DEL_A", "DEL_B", "DEL_C"):
        row = by_tk[tk]
        assert row["window_60d"]["pct_days_tier_de"] > 50.0
        assert row["window_60d"]["final_tier"] in ("D", "E")
        assert row["window_120d"]["sessions_scored"] == 120
        assert row["peak_to_final_dd_pct"] < -50.0
        assert row["window_60d"]["drawdown_captured_in_de_pct"] > 50.0

    report_path = tmp_path / "validation_report.md"
    write_validation_report(
        val_curr,
        output_path=report_path,
        data_mode="ohlcv_live",
        universe={"name": "SYNTH", "total_tickers": 12, "by_exchange": {"HOSE": 9, "HNX": 3}},
        survivorship_study=study,
    )
    md = report_path.read_text(encoding="utf-8")
    assert "Survivorship Bias Study" in md
    assert "DEL_A" in md and "DEL_B" in md and "DEL_C" in md
    assert "60D" in md and "120D" in md


# ---------------------------------------------------------------------------
# 4. Daily VN30/HNX30 constituents archiving (SSI iBoard fixture, no network)
# ---------------------------------------------------------------------------
def test_constituents_archiver_saves_only_on_change_and_warns_on_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from ingestion.archive_constituents import archive_constituents, main as archive_main

    vn30_j = json.loads((FIXTURES_DIR / "ssi_vn30_sample.json").read_text(encoding="utf-8"))
    hnx30_j = json.loads((FIXTURES_DIR / "ssi_hnx30_sample.json").read_text(encoding="utf-8"))

    class _Resp:
        def __init__(self, status: int, body: Any) -> None:
            self.status_code = status
            self._body = body

        def json(self) -> Any:
            return self._body

    class _FakeSession:
        def __init__(self, vn30: _Resp, hnx30: _Resp) -> None:
            self.vn30 = vn30
            self.hnx30 = hnx30
            self.urls: List[str] = []

        def get(self, url: str, **kw: Any) -> _Resp:
            self.urls.append(url)
            return self.vn30 if url.endswith("/VN30") else self.hnx30

    out_dir = tmp_path / "constituents"

    # Run 1: no prior snapshot -> writes 2026-12-11.json
    res1 = archive_constituents(
        output_dir=out_dir,
        snapshot_date="2026-12-11",
        session=_FakeSession(_Resp(200, vn30_j), _Resp(200, hnx30_j)),
        sleep=lambda _s: None,
    )
    assert res1["status"] == "SAVED"
    snap1 = out_dir / "2026-12-11.json"
    assert snap1.exists()
    data1 = json.loads(snap1.read_text(encoding="utf-8"))
    assert data1["counts"] == {"VN30": 30, "HNX30": 30}
    assert data1["constituents"]["VN30"][0] == "ACB"

    # Run 2: next day, identical constituents -> must NOT write 2026-12-12.json
    res2 = archive_constituents(
        output_dir=out_dir,
        snapshot_date="2026-12-12",
        session=_FakeSession(_Resp(200, vn30_j), _Resp(200, hnx30_j)),
        sleep=lambda _s: None,
    )
    assert res2["status"] == "UNCHANGED"
    assert not (out_dir / "2026-12-12.json").exists()

    # Run 3: rebalance day (swap 1 ticker in VN30) -> writes 2027-01-18.json
    vn30_changed = json.loads(json.dumps(vn30_j))
    vn30_changed["data"][-1]["stockSymbol"] = "DGC"
    res3 = archive_constituents(
        output_dir=out_dir,
        snapshot_date="2027-01-18",
        session=_FakeSession(_Resp(200, vn30_changed), _Resp(200, hnx30_j)),
        sleep=lambda _s: None,
    )
    assert res3["status"] == "SAVED"
    assert (out_dir / "2027-01-18.json").exists()
    assert res3["diff"]["VN30"]["added"] == ["DGC"]
    assert res3["diff"]["VN30"]["removed"] == ["VRE"]

    # Run 4: failed fetch -> warning only, exit code 0, no corrupt file written
    rc = archive_main(
        ["--output-dir", str(out_dir), "--date", "2027-01-19"],
        session=_FakeSession(_Resp(503, {}), _Resp(200, hnx30_j)),
        sleep=lambda _s: None,
    )
    out = capsys.readouterr().out
    assert rc == 0
    assert "::warning::" in out
    assert not (out_dir / "2027-01-19.json").exists()

    # Runs 5 and 6: HNX30 has ended, so only VN30 is fetched, saved and named in the log
    for status in ("Saved", "Unchanged"):
        rc = archive_main(
            ["--output-dir", str(out_dir), "--date", "2027-01-20"],
            session=_FakeSession(_Resp(200, vn30_j), _Resp(503, {})),
            sleep=lambda _s: None,
        )
        out = capsys.readouterr().out
        assert rc == 0
        assert status in out and "(VN30=30" in out and "HNX30=" not in out


def test_daily_ingest_workflow_archives_constituents_safely() -> None:
    from scripts import detect_artifact_changes

    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "daily_ingest.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["eod-ingest"]["steps"]
    const_steps = [s for s in steps if "archive_constituents.py" in s.get("run", "")]
    assert len(const_steps) == 1
    assert const_steps[0].get("continue-on-error") is True
    assert "data/constituents" in detect_artifact_changes.DEFAULT_ARTIFACTS


# ---------------------------------------------------------------------------
# 5. Regression tests for review findings (Bugs 1, 2, 3)
# ---------------------------------------------------------------------------
def test_legacy_dashboard_bundle_sets_survivorship_study_none(tmp_path: Path) -> None:
    """Bug 1: build_legacy_dashboard_bundle must not crash with NameError on survivorship_study."""
    from scripts.build_dashboard_data import build_dashboard_bundle

    bundle_out = tmp_path / "dashboard_bundle.json"
    report_out = tmp_path / "validation_report.md"
    brief_out = tmp_path / "latest_brief.html"

    bundle = build_dashboard_bundle(
        bundle_output=bundle_out,
        validation_report_output=report_out,
        latest_brief_html_output=brief_out,
        ohlcv_path=None,
    )
    assert bundle["meta"]["data_mode"] == "eod_close_proxy"
    assert "survivorship_study" in bundle
    assert bundle["survivorship_study"] is None
    written = json.loads(bundle_out.read_text(encoding="utf-8"))
    assert written["survivorship_study"] is None


def test_price_ticks_config_and_brackets() -> None:
    """Bug 2: VN exchange tick table must live in config/risk_weights.yml and match official rules."""
    from risk.config import load_risk_config
    from risk.metrics import min_price_tick

    cfg = load_risk_config()
    assert "price_ticks" in cfg
    ticks = cfg["price_ticks"]
    assert {"HOSE", "HNX", "UPCoM"}.issubset(ticks.keys())

    # HOSE: 10 VND (<10k), 50 VND (10k-49.95k), 100 VND (>=50k), prices in thousand VND
    hose_px = pd.Series([0.05, 0.60, 9.99, 10.00, 49.95, 50.00, 120.0])
    hose_t = min_price_tick(hose_px, "HOSE", ticks)
    np.testing.assert_allclose(hose_t.to_numpy(), [0.01, 0.01, 0.01, 0.05, 0.05, 0.10, 0.10], atol=1e-12)

    # HNX & UPCoM: 100 VND (0.10k) across all prices
    other_px = pd.Series([0.40, 0.60, 9.90, 25.0, 80.0])
    np.testing.assert_allclose(min_price_tick(other_px, "HNX", ticks).to_numpy(), np.full(5, 0.10), atol=1e-12)
    np.testing.assert_allclose(min_price_tick(other_px, "UPCoM", ticks).to_numpy(), np.full(5, 0.10), atol=1e-12)


def test_single_tick_move_exempted_in_clean_levels_and_live_metrics() -> None:
    """Bug 2: exact 1-tick moves are exempted from unadjusted_outlier; multi-tick & CA jumps are not."""
    import copy
    from risk.config import load_risk_config, load_universe_config
    from risk.metrics import compute_ohlcv_live_metrics, ohlcv_to_wide
    from risk.validation import build_clean_adj_levels

    cfg = load_risk_config()
    uni = load_universe_config()
    dates = pd.bdate_range("2023-01-02", periods=7)

    # HNX_PENNY (tick=0.10): 0.6 -> 0.7 (+16.7% 1t) -> 0.6 (-14.3% 1t) -> 0.5 (-16.7% 1t)
    #                        -> 0.6 (+20% 1t) -> 0.8 (+33.3% 2t OUTLIER) -> 0.8 (0%)
    hnx_px = [0.60, 0.70, 0.60, 0.50, 0.60, 0.80, 0.80]
    # UPCOM_PENNY (tick=0.10): 0.5 -> 0.6 (+20% 1t) -> 0.5 (-16.7% 1t) -> 0.6 (+20% 1t) -> 0.6 -> 0.6 -> 0.6
    upcom_px = [0.50, 0.60, 0.50, 0.60, 0.60, 0.60, 0.60]
    # HOSE_PENNY (tick=0.01 under 10k):
    #   day 1: 0.05 -> 0.06 (+20% 1 HOSE tick -> EXEMPT)
    #   day 2: 0.06 -> 0.05 (-16.7% 1 HOSE tick -> EXEMPT)
    #   day 3: 0.05 -> 0.05 (flat)
    #   day 4: 0.05 -> 0.60 (+1100% -> OUTLIER)
    #   day 5: 0.60 -> 0.70 (+16.7%, 10 HOSE ticks -> OUTLIER, NOT 1 HOSE tick!)
    #   day 6: 0.70 -> 0.70 (flat)
    hose_px = [0.05, 0.06, 0.05, 0.05, 0.60, 0.70, 0.70]
    # CA_TRAP (HNX): raw moves 1 tick (0.6 -> 0.7), but adj_close jumps +100% (0.6 -> 1.2) -> NOT exempt
    ca_raw = [0.60, 0.70, 0.70, 0.70, 0.70, 0.70, 0.70]
    ca_adj = [0.60, 1.20, 1.20, 1.20, 1.20, 1.20, 1.20]

    def _mk(tk: str, ex: str, cl: List[float], adj: List[float] | None = None) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "date": dates,
                "ticker": tk,
                "exchange": ex,
                "open": cl,
                "high": cl,
                "low": cl,
                "close": cl,
                "adj_close": cl if adj is None else adj,
                "volume": 100_000.0,
                "value_vnd": [p * 100_000.0 * 1000.0 for p in cl],
            }
        )

    long_df = pd.concat(
        [
            _mk("HNX_PENNY", "HNX", hnx_px),
            _mk("UPCOM_PENNY", "UPCoM", upcom_px),
            _mk("HOSE_PENNY", "HOSE", hose_px),
            _mk("CA_TRAP", "HNX", ca_raw, ca_adj),
        ],
        ignore_index=True,
    )
    exch_map = {"HNX_PENNY": "HNX", "UPCOM_PENNY": "UPCoM", "HOSE_PENNY": "HOSE", "CA_TRAP": "HNX"}
    adj_w = ohlcv_to_wide(long_df, "adj_close")
    close_w = ohlcv_to_wide(long_df, "close")

    # 1) build_clean_adj_levels
    cl = build_clean_adj_levels(
        adj_w,
        float(cfg["return_outlier_abs"]),
        close_wide=close_w,
        exchange_by_ticker=exch_map,
        risk_cfg=cfg,
    )
    # HNX_PENNY: days 0..4 exact 1-tick moves preserved (no downward drift!), day 5 (+33.3%, 2 ticks) neutralized
    np.testing.assert_allclose(cl["HNX_PENNY"].to_numpy(), [0.60, 0.70, 0.60, 0.50, 0.60, 0.60, 0.60], atol=1e-9)
    # UPCOM_PENNY: exact 1-tick moves preserved
    np.testing.assert_allclose(cl["UPCOM_PENNY"].to_numpy(), upcom_px, atol=1e-9)
    # HOSE_PENNY: days 1..2 (0.05<->0.06, 1 HOSE tick) preserved; days 4 & 5 (multi-tick) neutralized -> flat at 0.05
    np.testing.assert_allclose(cl["HOSE_PENNY"].to_numpy(), [0.05, 0.06, 0.05, 0.05, 0.05, 0.05, 0.05], atol=1e-9)
    # CA_TRAP: raw 1-tick but adj +100% -> neutralized -> flat at 0.60
    np.testing.assert_allclose(cl["CA_TRAP"].to_numpy(), [0.60] * 7, atol=1e-9)

    # 2) compute_ohlcv_live_metrics
    m, _ = compute_ohlcv_live_metrics(long_df, risk_cfg=cfg, universe_cfg=uni)
    hnx_m = m.loc[m["ticker"] == "HNX_PENNY"].set_index("date")
    assert hnx_m.loc[dates[1], "price_anomaly"] != "unadjusted_outlier"
    assert hnx_m.loc[dates[1], "change_1d_pct"] == pytest.approx((0.70 / 0.60 - 1.0) * 100.0, abs=1e-6)
    assert hnx_m.loc[dates[3], "price_anomaly"] != "unadjusted_outlier"
    assert hnx_m.loc[dates[3], "change_1d_pct"] == pytest.approx((0.50 / 0.60 - 1.0) * 100.0, abs=1e-6)
    assert hnx_m.loc[dates[4], "price_anomaly"] != "unadjusted_outlier"
    assert hnx_m.loc[dates[4], "change_1d_pct"] == pytest.approx((0.60 / 0.50 - 1.0) * 100.0, abs=1e-6)
    # 2-tick jump on day 5 is still flagged unadjusted_outlier and excluded from returns
    assert hnx_m.loc[dates[5], "price_anomaly"] == "unadjusted_outlier"
    assert np.isnan(hnx_m.loc[dates[5], "change_1d_pct"])

    upcom_m = m.loc[m["ticker"] == "UPCOM_PENNY"].set_index("date")
    assert upcom_m.loc[dates[1], "price_anomaly"] != "unadjusted_outlier"
    assert upcom_m.loc[dates[1], "change_1d_pct"] == pytest.approx(20.0, abs=1e-6)

    hose_m = m.loc[m["ticker"] == "HOSE_PENNY"].set_index("date")
    assert hose_m.loc[dates[1], "price_anomaly"] != "unadjusted_outlier"
    assert hose_m.loc[dates[1], "change_1d_pct"] == pytest.approx(20.0, abs=1e-6)
    # 0.60 -> 0.70 is 10 HOSE ticks -> still unadjusted_outlier on HOSE
    assert hose_m.loc[dates[5], "price_anomaly"] == "unadjusted_outlier"
    assert np.isnan(hose_m.loc[dates[5], "change_1d_pct"])

    ca_m = m.loc[m["ticker"] == "CA_TRAP"].set_index("date")
    assert ca_m.loc[dates[1], "price_anomaly"] == "unadjusted_outlier"
    assert np.isnan(ca_m.loc[dates[1], "change_1d_pct"])

    # 3) Config-driven check: overriding HNX tick in risk_cfg removes the 0.10 exemption (no hardcoded rule)
    cfg_custom = copy.deepcopy(cfg)
    cfg_custom["price_ticks"]["HNX"] = [{"below": None, "tick": 0.01}]
    cl_custom = build_clean_adj_levels(
        adj_w[["HNX_PENNY"]],
        float(cfg_custom["return_outlier_abs"]),
        close_wide=close_w[["HNX_PENNY"]],
        exchange_by_ticker=exch_map,
        risk_cfg=cfg_custom,
    )
    assert cl_custom["HNX_PENNY"].iloc[1] == pytest.approx(0.60, abs=1e-9)
    m_custom, _ = compute_ohlcv_live_metrics(
        long_df.loc[long_df["ticker"] == "HNX_PENNY"], risk_cfg=cfg_custom, universe_cfg=uni
    )
    hnx_mc = m_custom.set_index("date")
    assert hnx_mc.loc[dates[1], "price_anomaly"] == "unadjusted_outlier"
    assert np.isnan(hnx_mc.loc[dates[1], "change_1d_pct"])


def test_delisted_parser_missing_ngay_key_returns_empty_dataframe() -> None:
    """Bug 3: CafeF records missing the 'Ngay' key must return an empty DataFrame, not crash."""
    from ingestion.crawl_delisted import DelistedSymbol, parse_cafef_delisted_payloads

    sym = DelistedSymbol("TEST", "Test Corp", "HOSE", "Materials", "G", None, "test")
    df_missing = parse_cafef_delisted_payloads(
        [{"Success": True, "Data": {"Data": [{"Symbol": "TEST"}]}}],
        sym,
    )
    assert df_missing.empty
    assert "date" in df_missing.columns and "adj_close" in df_missing.columns

    df_null_ngay = parse_cafef_delisted_payloads(
        [{"Success": True, "Data": {"Data": [{"Symbol": "TEST", "Ngay": None}]}}],
        sym,
    )
    assert df_null_ngay.empty
