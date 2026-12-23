"""Price corrections: missed corporate-action adjustments and wrong closes (audit H5)."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
import yaml

from ingestion import update_ohlcv_incremental as inc
from ingestion.corporate_actions import evaluate_adjustments
from ingestion.crawl_expanded_universe import OUTPUT_COLUMNS, Symbol
from ingestion.ohlcv_corrections import (
    COLUMNS,
    apply_corrections,
    confirm_missing_adjustments,
    load_actions,
    load_corrections,
)

ROOT = Path(__file__).resolve().parent.parent
NONE = pd.DataFrame(columns=COLUMNS)
BONUS = pd.DataFrame(
    [{"ex_date": "2026-03-05", "ticker": "AAA", "action_type": "bonus", "ratio_or_amount": "1:1", "source_url": "x"}]
)


def _prices(adjusted: bool = False) -> pd.DataFrame:
    days = pd.bdate_range("2026-03-02", periods=8)
    close = [20.0, 20.4, 20.0, 10.2, 10.0, 10.1, 10.3, 10.2]  # 1:1 bonus on the fourth session (5 March)
    adj = [c / 2 if adjusted and i < 3 else c for i, c in enumerate(close)]
    return pd.DataFrame(
        {"date": days, "ticker": "AAA", "exchange": "HOSE", "open": close, "high": close, "low": close,
         "close": close, "adj_close": adj, "volume": 1000, "value_vnd": 10_000_000, "source": "cafef"}
    )[OUTPUT_COLUMNS]


def test_missing_bonus_is_confirmed_by_two_sources_and_applied_once():
    prices = _prices()
    fixes, open_events = confirm_missing_adjustments(prices, BONUS, NONE, lambda *_: {"A": 0.02, "B": 0.0199})
    assert open_events == [] and fixes["factor"].tolist() == [0.5]
    fixed = apply_corrections(prices, fixes)
    assert fixed["adj_close"].tolist() == pytest.approx(_prices(adjusted=True)["adj_close"].tolist())
    assert fixed["close"].tolist() == prices["close"].tolist()
    pd.testing.assert_frame_equal(apply_corrections(fixed, fixes), fixed)


@pytest.mark.parametrize("refs", [{}, {"A": 0.02}, {"A": 0.02, "B": -0.49}, {"A": -0.49, "B": -0.49}])
def test_unconfirmed_event_changes_nothing_and_is_reported(refs):
    fixes, open_events = confirm_missing_adjustments(_prices(), BONUS, NONE, lambda *_: refs)
    assert fixes.empty and [e["ex_date"] for e in open_events] == ["2026-03-05"]


def test_wrong_close_keeps_the_adjustment_basis():
    fix = pd.DataFrame([{"date": pd.Timestamp("2026-03-03"), "ticker": "AAA", "kind": "row", "close": 20.2, "source": "vndirect"}]).reindex(columns=COLUMNS)
    row = apply_corrections(_prices(adjusted=True), fix).iloc[1]
    assert (row["close"], row["adj_close"], row["high"], row["source"]) == (20.2, 10.1, 20.4, "vndirect")


def test_daily_refresh_corrects_a_new_event_and_survives_the_unadjusted_source(tmp_path, monkeypatch):
    dataset = tmp_path / "vn_market_ohlcv.csv.gz"
    _prices().iloc[:3].to_csv(dataset, index=False)
    BONUS.to_csv(tmp_path / "corporate_actions.csv", index=False)
    monkeypatch.setattr(inc, "build_symbol_list", lambda cfg: [Symbol("AAA", "HOSE", "VN30", "AAA", "AAA", False)])
    monkeypatch.setattr(inc.find_new_corrections, "__defaults__", (lambda *_: {"A": 0.02, "B": 0.02},))
    for sessions in (5, 8):  # CafeF never adjusts: the second run meets a window that contradicts the stored basis
        window = _prices().iloc[:sessions]
        monkeypatch.setattr(inc, "_fetch_window", lambda *a, w=window, **k: {"AAA": (w, pd.DataFrame(), {})})
        monkeypatch.setattr(inc, "last_completed_session_date", lambda **_: window["date"].max().date())
        summary = inc.run_incremental(dataset)
        assert summary["rejected"] == {} and summary["dataset_written"]
        stored = pd.read_csv(dataset)
        assert stored["adj_close"].tolist() == pytest.approx(_prices(adjusted=True)["adj_close"].tolist()[:sessions])
    assert len(load_corrections(tmp_path / "ohlcv_corrections.csv")) == 1


# The references side with the stored series here: the corporate_actions.csv line has a wrong date or terms.
REVIEWED = {
    ("TNG", "2021-01-13"), ("PDR", "2021-04-23"), ("DTD", "2021-07-13"), ("TPB", "2023-02-20"), ("SHS", "2025-04-24"),
}


def test_stored_dataset_reflects_every_known_corporate_action():
    prices = pd.read_csv(ROOT / "data" / "vn_market_ohlcv.csv.gz", parse_dates=["date"])
    checks = evaluate_adjustments(prices, load_actions())
    # A brand-new event waits for its confirmation in the daily run; this guards the history.
    bad = checks.loc[(checks["status"] == "MISMATCH") & (checks["ex_date"] < "2026-12-01")]
    assert set(zip(bad["ticker"], bad["ex_date"])) == REVIEWED
    pd.testing.assert_series_equal(
        apply_corrections(prices, load_corrections())["adj_close"],
        prices.sort_values(["ticker", "date"]).reset_index(drop=True)["adj_close"],
    )


def test_daily_workflow_refreshes_lists_and_events_before_prices_and_bundle():
    steps = yaml.safe_load((ROOT / ".github/workflows/daily_ingest.yml").read_text(encoding="utf-8"))["jobs"]["eod-ingest"]["steps"]
    runs = [s.get("run", "") for s in steps]

    def at(command: str) -> int:
        return next(i for i, r in enumerate(runs) if command in r)

    prices = at("update_ohlcv_incremental.py")
    for module in ("margin_lists.hnx", "margin_lists.hose", "ingestion.disclosures", "ingestion.corporate_actions"):
        assert at(module) < prices < at("build_dashboard_data.py")
        assert steps[at(module)]["continue-on-error"] is True
    assert "date -u" not in runs[at("margin_lists.hnx")]  # daily, not only on Mondays (audit L15)
