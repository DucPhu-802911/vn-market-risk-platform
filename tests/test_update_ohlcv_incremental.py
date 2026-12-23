"""Incremental OHLCV refresh: EOD guard, splice rules (append, self-heal, rescale, rejections)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from ingestion import update_ohlcv_incremental as uoi
from ingestion.update_ohlcv_incremental import last_completed_session_date, merge_ticker, run_incremental
from risk.config import load_universe_config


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


# ---------------------------------------------------------------------------
# EOD guard: Asia/Ho_Chi_Minh completed-session cutoff (from config)
# ---------------------------------------------------------------------------
def test_last_completed_session_date_respects_ict_cutoff_and_config() -> None:
    cfg = load_universe_config()
    exp = cfg["expanded_universe"]
    assert exp["market_timezone"] == "Asia/Ho_Chi_Minh"
    assert exp["market_close_cutoff"] == "15:30"

    # Fri 2026-12-11 09:40 ICT == 02:40 UTC -> intraday, must return Thu 2026-12-10
    assert last_completed_session_date(clock=lambda: datetime(2026, 12, 11, 2, 40, tzinfo=timezone.utc)) == date(2026, 12, 10)
    # 15:29 ICT == 08:29 UTC -> still before cutoff
    assert last_completed_session_date(clock=lambda: datetime(2026, 12, 11, 8, 29, tzinfo=timezone.utc)) == date(2026, 12, 10)
    # 15:30 ICT == 08:30 UTC -> at cutoff, today's session is completed
    assert last_completed_session_date(clock=lambda: datetime(2026, 12, 11, 8, 30, tzinfo=timezone.utc)) == date(2026, 12, 11)
    # Timezone independence: same instant passed in UTC vs ICT vs New York gives identical result
    t_utc = datetime(2026, 12, 11, 8, 30, tzinfo=timezone.utc)
    t_ict = t_utc.astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    t_ny = t_utc.astimezone(ZoneInfo("America/New_York"))
    assert last_completed_session_date(clock=lambda: t_utc) == date(2026, 12, 11)
    assert last_completed_session_date(clock=lambda: t_ict) == date(2026, 12, 11)
    assert last_completed_session_date(clock=lambda: t_ny) == date(2026, 12, 11)
    # Cutoff comes from config (not hardcoded): 16:00 cutoff rejects 15:45 ICT
    assert last_completed_session_date(
        clock=lambda: datetime(2026, 12, 11, 8, 45, tzinfo=timezone.utc),
        cutoff_hhmm="16:00",
    ) == date(2026, 12, 10)
    # Weekend rolls back to Friday
    assert last_completed_session_date(clock=lambda: datetime(2026, 12, 12, 11, 0, tzinfo=timezone.utc)) == date(2026, 12, 11)
    assert last_completed_session_date(clock=lambda: datetime(2026, 12, 14, 2, 40, tzinfo=timezone.utc)) == date(2026, 12, 11)


def test_run_incremental_clamps_end_to_completed_session_even_when_end_passed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = tmp_path / "vn_market_ohlcv.csv.gz"
    stored_dates = pd.bdate_range("2026-11-25", "2026-12-10")
    stored = _frame(stored_dates, np.linspace(45.0, 48.3, len(stored_dates)).round(2)).assign(ticker="FPT")
    stored_csv = stored.copy()
    stored_csv["date"] = stored_csv["date"].dt.strftime("%Y-%m-%d")
    stored_csv.to_csv(ds, index=False, compression="gzip")

    # Fresh feed includes partial intraday 2026-12-11 row even though clock is 09:40 ICT on 2026-12-11.
    fresh_dates = pd.bdate_range("2026-12-01", "2026-12-11")
    fresh_closes = np.append(stored.loc[stored["date"].isin(fresh_dates[:-1]), "close"].to_numpy(), 47.90)
    fresh_df = _frame(fresh_dates, fresh_closes).assign(ticker="FPT")
    seen_end: list[datetime] = []

    def fake_fetch(symbols, start, end, workers, max_rps, *_):
        seen_end.append(end)
        return {"FPT": (fresh_df.copy(), pd.DataFrame(), {})}

    monkeypatch.setattr(uoi, "_fetch_window", fake_fetch)
    summary = run_incremental(
        ds,
        end=datetime(2026, 12, 11),  # explicit --end for today mid-session
        only=["FPT"],
        clock=lambda: datetime(2026, 12, 11, 2, 40, tzinfo=timezone.utc),  # 09:40 ICT
    )
    assert seen_end[0] == datetime(2026, 12, 10)
    assert summary["window_end"] == "2026-12-10"
    assert summary["new_last_date"] == "2026-12-10"
    assert summary["dataset_written"] is False
    saved = pd.read_csv(ds)
    assert saved["date"].max() == "2026-12-10"


# ---------------------------------------------------------------------------
# Self-heal in merge_ticker
# ---------------------------------------------------------------------------
def test_self_heals_last_stored_session_close_mismatch_and_computes_basis_on_agreeing_only() -> None:
    old = _frame(DATES[:30], CLOSE[:30], factor=1.0)
    # Simulate a partial intraday close (>0.5% off) AND corrupted adj_close basis on the LAST stored row only.
    old.loc[old.index[-1], "close"] = round(CLOSE[29] * 0.96, 2)
    old.loc[old.index[-1], "adj_close"] = old.loc[old.index[-1], "close"] * 0.77
    old.loc[old.index[-1], "volume"] = 100_000
    # Fresh window has a 0.9 corporate-action basis on all agreeing sessions and full EOD on date[29].
    new = _frame(DATES[20:30], CLOSE[20:30], factor=0.9)

    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "corrected_last_session"
    assert abs(rep["basis_factor"] - 0.9) < 1e-9  # corrupted last row excluded from basis factor
    assert merged.loc[merged["date"] == DATES[29], "close"].iloc[0] == pytest.approx(CLOSE[29])
    assert merged.loc[merged["date"] == DATES[29], "volume"].iloc[0] == 1_000_000
    assert np.allclose(merged["adj_close"] / merged["close"], 0.9)


def test_self_heal_requires_min_overlap_other_agreeing_sessions() -> None:
    old = _frame(DATES[:30], CLOSE[:30])
    old.loc[old.index[-1], "close"] = round(CLOSE[29] * 0.95, 2)
    # Only 3 overlap sessions total (2 agreeing + 1 mismatched last) < MIN_OVERLAP agreeing -> reject.
    new = _frame(DATES[27:30], CLOSE[27:30])
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "rejected_raw_close_mismatch"
    assert merged.equals(old)


def test_mismatch_on_earlier_session_is_still_rejected() -> None:
    old = _frame(DATES[:30], CLOSE[:30])
    old.loc[old.index[-2], "close"] = round(CLOSE[28] * 0.95, 2)  # second-to-last, NOT last
    new = _frame(DATES[20:30], CLOSE[20:30])
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "rejected_raw_close_mismatch"
    assert merged.equals(old)


def test_differing_volume_value_or_small_close_diff_on_last_session_counts_as_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Close agrees (exact or within 0.5%), no new date added, but volume/value on last stored session was partial.
    old = _frame(DATES[:15], CLOSE[:15])
    old.loc[old.index[-1], "volume"] = 170_500
    old.loc[old.index[-1], "value_vnd"] = int(CLOSE[14] * 170_500 * 1000)
    new = _frame(DATES[5:15], CLOSE[5:15])
    merged, rep = merge_ticker(old, new)
    assert rep["status"] == "corrected_last_session"
    assert merged.loc[merged["date"] == DATES[14], "volume"].iloc[0] == 1_000_000

    # Small close diff within tolerance (0.2%) with identical volume/value also counts as change.
    old2 = _frame(DATES[:15], CLOSE[:15])
    new2 = _frame(DATES[5:15], CLOSE[5:15])
    new2.loc[new2.index[-1], "close"] = round(CLOSE[14] * 1.002, 2)
    new2.loc[new2.index[-1], "adj_close"] = new2.loc[new2.index[-1], "close"]
    _, rep2 = merge_ticker(old2, new2)
    assert rep2["status"] == "corrected_last_session"

    # End-to-end: run_incremental must treat corrected_last_session as changed and write the dataset.
    ds = tmp_path / "vn_market_ohlcv.csv.gz"
    old_csv = old.assign(ticker="FPT")
    old_csv["date"] = old_csv["date"].dt.strftime("%Y-%m-%d")
    old_csv.to_csv(ds, index=False, compression="gzip")
    monkeypatch.setattr(uoi, "_fetch_window", lambda *a, **k: {"FPT": (new.assign(ticker="FPT"), pd.DataFrame(), {})})
    summary = run_incremental(
        ds,
        end=DATES[14].to_pydatetime(),
        only=["FPT"],
        clock=lambda: datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc),
    )
    assert summary["status_counts"] == {"corrected_last_session": 1}
    assert summary["dataset_written"] is True
    written = pd.read_csv(ds)
    assert int(written.loc[written["date"] == DATES[14].strftime("%Y-%m-%d"), "volume"].iloc[0]) == 1_000_000
