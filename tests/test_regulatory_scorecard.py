"""Official non-marginable names carry a 0% ratio and a flag in the scorecard (audit H1)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from risk.config import load_risk_config, load_universe_config
from risk.desk.proposals import regulatory_by_ticker
from risk.loan_book import generate_synthetic_loan_book
from risk.metrics import compute_ohlcv_live_metrics, load_ohlcv_long
from risk.scoring import build_scorecard_records, compute_risk_scores
from tests.test_ohlcv_live import OHLCV_PATH, needs_ohlcv


def _lists() -> pd.DataFrame:
    base = {"reason_code": "warning", "reason_text": "Chứng khoán bị cảnh báo", "source_url": "https://x", "fetched_at": "", "parse_method": ""}
    return pd.DataFrame([
        {"announce_date": "2026-10-02", "effective_date": "2026-10-02", "exchange": "HOSE", "ticker": "DGC", "list_type": "full_list", **base},
        {"announce_date": "2026-12-10", "effective_date": "2026-12-10", "exchange": "HOSE", "ticker": "DGC", "list_type": "removal", **base},
        {"announce_date": "2026-10-02", "effective_date": "2026-10-02", "exchange": "HNX", "ticker": "L14", "list_type": "full_list", **base},
    ])


def test_flag_is_point_in_time_by_announcement() -> None:
    venues = {"DGC": "HOSE", "HPG": "HOSE"}
    assert regulatory_by_ticker(_lists(), date(2026, 10, 1), venues) == {}
    assert regulatory_by_ticker(_lists(), date(2026, 10, 2), venues)["DGC"]["announce_date"] == "2026-10-02"
    assert regulatory_by_ticker(_lists(), date(2026, 12, 10), venues) == {}


def test_a_name_that_changed_venue_stays_barred() -> None:
    assert regulatory_by_ticker(_lists(), date(2026, 12, 28), {"L14": "HOSE"})["L14"]["exchange"] == "HNX"


@needs_ohlcv
@pytest.mark.parametrize("barred", [True, False])
def test_scorecard_ratio_is_zero_and_the_name_is_never_pledged(barred: bool) -> None:
    cfg = load_risk_config()
    full = load_ohlcv_long(OHLCV_PATH)
    sub = full.loc[full["ticker"].isin(["VNINDEX", "DGC", "HPG", "SSI", "MWG"])]
    sub = sub.loc[sub["date"] >= sub["date"].max() - pd.Timedelta(days=200)]
    scored = compute_risk_scores(compute_ohlcv_live_metrics(sub, cfg, load_universe_config())[0], cfg)
    reg = {"DGC": {"exchange": "HOSE", "announce_date": "2026-10-02"}} if barred else {}
    card = build_scorecard_records(scored, scored["date"].max(), cfg, regulatory=reg)
    dgc = next(r for r in card if r["ticker"] == "DGC")
    assert dgc["regulatory_ineligible"] is barred
    assert dgc["model_margin_ratio"] > 0
    assert dgc["suggested_margin_ratio"] == (0 if barred else dgc["model_margin_ratio"])
    assert ("non-marginable" in dgc["reasons"][0]) is barred
    book = generate_synthetic_loan_book(card, risk_cfg=cfg, num_accounts=200)
    pledged = {p["ticker"] for a in book["accounts"] for p in a["positions"]}
    assert ("DGC" in pledged) is not barred
