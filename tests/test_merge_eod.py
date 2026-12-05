"""Unit tests for the guarded live EOD merge (`ingestion/merge_eod.py`).

Covers: VND vs kVND unit detection, overlap continuity, bad-ratio quarantine, zero look-ahead
(future rows dropped, only dates > history appended), zero fabrication (no 0/1/bfill), contiguous
coverage gating, byte-stable append-only writes, and the build/workflow wiring.
"""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Dict, List

import numpy as np
import pandas as pd
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ingestion.merge_eod import (  # noqa: E402
    append_rows_to_csv,
    detect_unit_factor,
    iter_bronze_price_files,
    load_bronze_closes,
    merge_eod_frames,
    merge_live_into_csv,
)

BENCH = "HNXINDEX"
TICKERS = ["AAA", "BBB", "CCC"]
CAP = pd.Timestamp("2030-01-01")


def _history(n: int = 30) -> pd.DataFrame:
    """Wide kVND history (B-days) with distinct, deterministic price paths."""
    idx = pd.bdate_range("2025-10-01", periods=n, name="date")
    rng = np.random.default_rng(7)
    data = {}
    for i, tk in enumerate(TICKERS + [BENCH]):
        base = [20.0, 45.5, 8.3, 250.0][i]
        data[tk] = np.round(base * np.cumprod(1 + rng.normal(0, 0.01, n)), 2)
    return pd.DataFrame(data, index=idx)


def _bronze(
    hist: pd.DataFrame,
    extra_days: int = 3,
    scale: Dict[str, float] | None = None,
    skip: Dict[str, List[str]] | None = None,
    overlap_days: int = 15,
) -> pd.DataFrame:
    """Long Bronze frame: last `overlap_days` of history + `extra_days` new sessions per ticker."""
    scale = scale or {}
    skip = skip or {}
    new_idx = pd.bdate_range(hist.index[-1] + pd.offsets.BDay(1), periods=extra_days)
    rows = []
    for tk in hist.columns:
        f = scale.get(tk, 1.0)
        for dt in hist.index[-overlap_days:]:
            rows.append({"date": dt, "ticker": tk, "close": float(hist.loc[dt, tk]) * f})
        last = float(hist[tk].iloc[-1])
        for k, dt in enumerate(new_idx, start=1):
            if dt.strftime("%Y-%m-%d") in skip.get(tk, []):
                continue
            rows.append({"date": dt, "ticker": tk, "close": round(last * (1 + 0.01 * k), 2) * f})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 1. Unit detection & continuity
# ---------------------------------------------------------------------------
def test_unit_factor_kvnd_identity() -> None:
    h = _history()
    v = detect_unit_factor(h["AAA"], h["AAA"].copy())
    assert v.status == "accepted" and v.unit_factor == 1.0 and v.match_frac == 1.0


def test_unit_factor_detects_vnd_quotes() -> None:
    h = _history()
    v = detect_unit_factor(h["BBB"], h["BBB"] * 1000.0)  # source quoted in VND
    assert v.status == "accepted" and v.unit_factor == pytest.approx(0.001)


def test_unit_factor_detects_kvnd_source_against_vnd_history() -> None:
    h = _history()
    v = detect_unit_factor(h["CCC"] * 1000.0, h["CCC"])
    assert v.status == "accepted" and v.unit_factor == 1000.0


def test_rounding_noise_within_tolerance_is_accepted() -> None:
    h = _history()
    noisy = (h["CCC"] * (1 + np.where(np.arange(len(h)) % 2, 0.004, -0.004))).round(2)
    assert detect_unit_factor(h["CCC"], noisy).status == "accepted"


def test_bad_ratio_is_quarantined() -> None:
    h = _history()
    v = detect_unit_factor(h["AAA"], h["AAA"] * 1.08)  # e.g. dividend re-adjusted series
    assert v.status == "quarantined" and v.reason == "ratio_diverged"
    assert v.median_ratio == pytest.approx(1 / 1.08, rel=1e-4)


def test_insufficient_overlap_is_quarantined() -> None:
    h = _history()
    v = detect_unit_factor(h["AAA"], h["AAA"].iloc[-3:], min_overlap=5)
    assert v.status == "quarantined" and v.reason == "insufficient_overlap" and v.overlap_days == 3


def test_overlap_discontinuity_is_quarantined() -> None:
    h = _history()
    garbled = h["AAA"].copy()
    garbled.iloc[-10::2] *= 1.30  # half the splice window disagrees, median still ~1
    v = detect_unit_factor(h["AAA"], garbled)
    assert v.status == "quarantined" and v.reason == "overlap_discontinuity"


def test_non_positive_overlap_values_are_ignored_not_coerced() -> None:
    h = _history()
    src = h["AAA"].copy()
    src.iloc[-1] = 0.0
    src.iloc[-2] = -5.0
    v = detect_unit_factor(h["AAA"], src)
    # The 2 bad points are excluded (not turned into 0/1 ratios); the window slides back over valid dates.
    assert v.status == "accepted" and v.overlap_days == 20 and v.match_frac == 1.0


# ---------------------------------------------------------------------------
# 2. Frame-level merge semantics
# ---------------------------------------------------------------------------
def test_merge_appends_only_new_dates_and_scales_vnd() -> None:
    h = _history()
    b = _bronze(h, scale={"BBB": 1000.0})
    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP)
    assert len(new) == 3 and (new.index > h.index[-1]).all()
    assert list(new.columns) == list(h.columns)
    assert rep.merged and not rep.quarantined and sorted(rep.accepted) == sorted(h.columns)
    last_bbb = float(h["BBB"].iloc[-1])
    assert new["BBB"].iloc[0] == pytest.approx(round(last_bbb * 1.01, 2), rel=1e-9)  # kVND, not VND


def test_quarantined_ticker_contributes_nan_never_fabricated() -> None:
    h = _history()
    b = _bronze(h, scale={"CCC": 1.10})
    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP, min_coverage=0.6)
    assert [q["ticker"] for q in rep.quarantined] == ["CCC"]
    assert new["CCC"].isna().all()  # no ffill / bfill / 0 / 1 substitution
    assert new[["AAA", "BBB", BENCH]].notna().all().all()


def test_missing_benchmark_holds_back_dates() -> None:
    h = _history()
    b = _bronze(h)
    first_new = b.loc[b["date"] > h.index[-1], "date"].min()
    b = b.loc[~((b["ticker"] == BENCH) & (b["date"] == first_new))]
    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP)
    # Gap on the first new date -> nothing may be appended after it (no holes in the CSV).
    assert new.empty and rep.held_back_reason == "benchmark_missing"
    assert rep.held_back_from == first_new.strftime("%Y-%m-%d")


def test_coverage_gate_is_contiguous() -> None:
    h = _history()
    new_dates = pd.bdate_range(h.index[-1] + pd.offsets.BDay(1), periods=3)
    d2 = new_dates[1].strftime("%Y-%m-%d")
    b = _bronze(h, skip={"AAA": [d2], "BBB": [d2]})  # day 2 has only 1/3 stock coverage
    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP)
    assert list(new.index) == [new_dates[0]]  # day 3 is held back even though it is complete
    assert rep.held_back_from == d2 and "coverage" in rep.held_back_reason


def test_future_dated_rows_are_dropped() -> None:
    h = _history()
    b = _bronze(h, extra_days=3)
    cap = h.index[-1] + pd.offsets.BDay(1)
    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=cap)
    assert list(new.index) == [cap] and rep.dropped_future_rows == 2 * len(h.columns)


def test_unknown_tickers_and_invalid_closes() -> None:
    h = _history()
    b = _bronze(h)
    extra = pd.DataFrame(
        [
            {"date": h.index[-1] + pd.offsets.BDay(1), "ticker": "ZZZ", "close": 10.0},
            {"date": h.index[-1] + pd.offsets.BDay(1), "ticker": "AAA", "close": 0.0},
        ]
    )
    b = pd.concat([b.loc[~((b["ticker"] == "AAA") & (b["date"] > h.index[-1]))], extra], ignore_index=True)
    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP, min_coverage=0.6)
    assert rep.ignored_tickers == ["ZZZ"] and rep.dropped_invalid_rows == 1
    assert "ZZZ" not in new.columns and new["AAA"].isna().all()
    assert not (new.fillna(-1) == 1.0).any().any() and not (new.fillna(-1) == 0.0).any().any()


def test_history_rows_never_modified() -> None:
    h = _history()
    b = _bronze(h)
    b.loc[b["date"] <= h.index[-1], "close"] *= 1.01  # in-tolerance drift on overlap
    new, _ = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP)
    assert not set(new.index) & set(h.index)


def test_nothing_new_returns_empty() -> None:
    h = _history()
    new, rep = merge_eod_frames(h, _bronze(h, extra_days=0), benchmark_col=BENCH, cap_date=CAP)
    assert new.empty and not rep.merged and rep.csv_last_date_after == rep.csv_last_date_before


# ---------------------------------------------------------------------------
# 3. Partition loading + file-level append
# ---------------------------------------------------------------------------
def _write_history_csv(path: Path, h: pd.DataFrame, newline: str) -> bytes:
    text = h.to_csv(index_label="date", lineterminator=newline)
    path.write_bytes(text.encode("utf-8"))
    return path.read_bytes()


def test_partition_loader_skips_dq_and_later_files_win(tmp_path: Path) -> None:
    bronze = tmp_path / "bronze"
    bronze.mkdir()
    d = "2026-01-05"
    pd.DataFrame([{"date": d, "ticker": "aaa", "close": 1.0}]).to_csv(bronze / "hnx30_ohlcv_2025.csv", index=False)
    pd.DataFrame([{"date": d, "ticker": "AAA", "close": 2.0}]).to_csv(bronze / "hnx30_ohlcv_2026.csv", index=False)
    pd.DataFrame([{"source_table": "x", "key": "AAA|2026"}]).to_csv(bronze / "hnx30_dq_2026.csv", index=False)
    files = iter_bronze_price_files(bronze)
    assert [f.name for f in files] == ["hnx30_ohlcv_2025.csv", "hnx30_ohlcv_2026.csv"]
    out = load_bronze_closes(files)
    assert len(out) == 1 and out.iloc[0]["close"] == 2.0 and out.iloc[0]["ticker"] == "AAA"
    assert iter_bronze_price_files(tmp_path / "missing") == []


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_append_preserves_history_bytes_and_newline_style(tmp_path: Path, newline: str) -> None:
    h = _history()
    csv = tmp_path / "prices.csv"
    before = _write_history_csv(csv, h, newline)
    bronze = tmp_path / "bronze"
    bronze.mkdir()
    _bronze(h, scale={"AAA": 1000.0}).to_csv(bronze / "hnx30_ohlcv_2025.csv", index=False)

    rep = merge_live_into_csv(csv, bronze, benchmark_col=BENCH, cap_date=CAP)
    after = csv.read_bytes()
    assert rep.written and len(rep.appended_dates) == 3
    assert after.startswith(before)  # history bytes identical
    tail = after[len(before):].decode("utf-8")
    assert tail.count(newline) == 3 and (newline == "\r\n" or "\r" not in tail)
    reread = pd.read_csv(csv, index_col="date", parse_dates=True)
    assert reread.index.is_monotonic_increasing and not reread.index.duplicated().any()
    assert reread["AAA"].iloc[-1] < 1000  # VND source normalised to kVND


def test_dry_run_and_noop_leave_csv_untouched(tmp_path: Path) -> None:
    h = _history()
    csv = tmp_path / "prices.csv"
    before = _write_history_csv(csv, h, "\n")
    bronze = tmp_path / "bronze"
    bronze.mkdir()
    _bronze(h).to_csv(bronze / "hnx30_ohlcv_2025.csv", index=False)

    rep = merge_live_into_csv(csv, bronze, benchmark_col=BENCH, cap_date=CAP, dry_run=True)
    assert rep.merged and not rep.written and csv.read_bytes() == before

    rep2 = merge_live_into_csv(csv, tmp_path / "no_such_dir", benchmark_col=BENCH, cap_date=CAP)
    assert not rep2.merged and not rep2.written and csv.read_bytes() == before


def test_missing_values_written_as_empty_cells(tmp_path: Path) -> None:
    h = _history()
    new = pd.DataFrame({c: [np.nan if c == "CCC" else 1.5] for c in h.columns}, index=[pd.Timestamp("2026-01-05")])
    csv = tmp_path / "p.csv"
    _write_history_csv(csv, h, "\n")
    append_rows_to_csv(csv, new)
    assert csv.read_text(encoding="utf-8").splitlines()[-1] == "2026-01-05,1.5,1.5,,1.5"


# ---------------------------------------------------------------------------
# 4. Opt-in corporate-action rescale (constant overlap factor)
# ---------------------------------------------------------------------------
def test_constant_ca_factor_quarantined_by_default_but_rescaled_when_allowed() -> None:
    h = _history()
    b = _bronze(h, scale={"CCC": 0.5})  # source back-adjusted for a 2:1 bonus issue after history ends
    _, strict = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP, min_coverage=0.6)
    assert [q["ticker"] for q in strict.quarantined] == ["CCC"]

    new, rep = merge_eod_frames(h, b, benchmark_col=BENCH, cap_date=CAP, allow_ca_rescale=True)
    assert not rep.quarantined and rep.rescaled == [{"ticker": "CCC", "factor": 2.0}]
    # Continuation is on the history's basis: the first new return equals the source's own return.
    src_new = b.loc[(b["ticker"] == "CCC") & (b["date"] > h.index[-1])].set_index("date")["close"]
    src_ret = src_new.iloc[0] / (float(h["CCC"].iloc[-1]) * 0.5) - 1
    merged_ret = new["CCC"].iloc[0] / float(h["CCC"].iloc[-1]) - 1
    assert merged_ret == pytest.approx(src_ret, abs=1e-4)


def test_rescale_still_rejects_inconsistent_or_absurd_ratios() -> None:
    h = _history()
    garbled = h["AAA"] * 1.2
    garbled.iloc[-10::2] *= 1.3
    v = detect_unit_factor(h["AAA"], garbled, allow_ca_rescale=True)
    assert v.status == "quarantined" and v.reason == "overlap_discontinuity"
    v2 = detect_unit_factor(h["AAA"], h["AAA"] / 50.0, allow_ca_rescale=True)  # 50x: not a CA, not a unit
    assert v2.status == "quarantined" and v2.reason == "ratio_diverged"


# ---------------------------------------------------------------------------
# 5. Ingestion gap-fill from the fallback source (causal rebase)
# ---------------------------------------------------------------------------
def _ohlcv(dates: pd.DatetimeIndex, closes: List[float], source: str) -> pd.DataFrame:
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {"date": dates, "ticker": "AAA", "open": c, "high": c, "low": c, "close": c, "raw_close": c,
         "volume": 100.0, "value_vnd": c * 100.0, "source": source}
    )


def test_gap_fill_rebases_causally_onto_primary_basis() -> None:
    from ingestion.client import fill_gaps_from_fallback

    dates = pd.bdate_range("2026-01-19", periods=10)
    fb_close = [30.0, 30.2, 30.1, 30.4, 30.3, 30.0, 29.9, 30.1, 30.3, 30.5]
    primary = _ohlcv(dates.delete([6, 7]), [c * 0.9 for i, c in enumerate(fb_close) if i not in (6, 7)], "cafef")
    fallback = _ohlcv(dates, fb_close, "vndirect_fallback")
    out = fill_gaps_from_fallback(primary, fallback)
    assert len(out) == 10 and out["date"].is_monotonic_increasing
    filled = out.loc[out["source"] == "vndirect_fallback_gapfill"]
    assert list(filled["date"]) == [dates[6], dates[7]]
    assert filled["close"].tolist() == pytest.approx([29.9 * 0.9, 30.1 * 0.9])
    assert filled["raw_close"].tolist() == pytest.approx([29.9, 30.1])  # raw stays raw


def test_gap_fill_skips_without_stable_prior_ratio() -> None:
    from ingestion.client import fill_gaps_from_fallback

    dates = pd.bdate_range("2026-01-19", periods=6)
    fallback = _ohlcv(dates, [30.0, 30.0, 30.0, 30.0, 30.0, 30.0], "vndirect_fallback")
    unstable = _ohlcv(dates[[0, 1, 2, 3]], [27.0, 30.0, 33.0, 30.0], "cafef")  # ratios disagree
    assert len(fill_gaps_from_fallback(unstable, fallback)) == 4
    too_few = _ohlcv(dates[[0, 1, 4, 5]], [27.0, 27.0, 27.0, 27.0], "cafef")  # dates[2] has 2 priors only
    assert len(fill_gaps_from_fallback(too_few, fallback)) == 4


# ---------------------------------------------------------------------------
# 6. Wiring: build script flag + daily workflow + change detection
# ---------------------------------------------------------------------------
def test_build_script_merge_live_is_noop_without_partitions(tmp_path: Path) -> None:
    from scripts.build_dashboard_data import maybe_merge_live

    csv = tmp_path / "prices.csv"
    before = _write_history_csv(csv, _history(), "\n")
    rep = maybe_merge_live(csv, tmp_path / "empty_bronze")
    assert rep is not None and not rep.merged and csv.read_bytes() == before


def test_daily_workflow_refreshes_then_builds_then_commits_then_triggers_databricks() -> None:
    wf = yaml.safe_load((REPO_ROOT / ".github/workflows/daily_ingest.yml").read_text(encoding="utf-8"))
    runs = [s.get("run", "") for s in wf["jobs"]["eod-ingest"]["steps"]]
    i_refresh = next(i for i, r in enumerate(runs) if "ingestion/update_ohlcv_incremental.py" in r)
    i_build = next(i for i, r in enumerate(runs) if "build_dashboard_data.py" in r)
    i_commit = next(i for i, r in enumerate(runs) if "git push" in r)
    i_trigger = next(i for i, r in enumerate(runs) if "trigger_databricks_job.py" in r)
    # The Databricks job checks out main, so it must run after the refreshed dataset is pushed.
    assert i_refresh < i_build < i_commit < i_trigger


def test_ohlcv_dataset_and_ticker_files_are_published_artifacts() -> None:
    from scripts.detect_artifact_changes import DEFAULT_ARTIFACTS

    assert "data/vn_market_ohlcv.csv.gz" in DEFAULT_ARTIFACTS
    assert "web/public/data/tickers" in DEFAULT_ARTIFACTS


def test_fallback_api_parses_dchart_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: `pd.to_numeric(list)` returns an ndarray (no `.fillna`) and crashed every fallback call."""
    from ingestion.sources import fallback_api

    class Resp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> Dict[str, object]:
            return {"s": "ok", "t": [1769644800, 1769731200], "o": [30.0, 30.0], "h": [30.3, 30.2],
                    "l": [29.8, 29.8], "c": [29.9, 30.1], "v": [96812, None]}

    src = fallback_api.FallbackAPISource()
    monkeypatch.setattr(src.session, "get", lambda *a, **k: Resp())
    df = src.fetch_ohlcv("BVS", pd.Timestamp("2026-01-29"), pd.Timestamp("2026-01-30"))
    assert list(df["date"].dt.strftime("%Y-%m-%d")) == ["2026-01-29", "2026-01-30"]
    assert df["close"].tolist() == [29.9, 30.1] and df["volume"].tolist() == [96812.0, 0.0]
    assert df["value_vnd"].iloc[0] == pytest.approx(29.9 * 96812 * 1000.0)
