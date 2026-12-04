"""Guarded EOD merge: append newly ingested Bronze OHLCV closes onto `hnx30_daily_prices.csv`.

The committed CSV is the single source of truth for every published number, so this helper is
deliberately conservative. It only ever *appends* trading dates strictly after the CSV's last date,
and only for tickers whose freshly fetched history provably lines up with the committed history.

Guardrails (all unit-tested in `tests/test_merge_eod.py`):

1. **Unit normalization** — CafeF / VNDirect usually quote in thousands of VND (kVND, e.g. 32.2) but
   some endpoints quote in VND (32,200). For each ticker the median ratio `history / fetched` over the
   most recent overlap dates must sit within `tolerance` of one of the known unit factors
   (1, 0.001, 1000). The matching factor is applied to the new rows.
2. **Overlap continuity** — at least `min_overlap` shared dates, and at least `min_match_frac` of the
   per-date ratios must agree with the chosen factor. Anything else (e.g. a corporate-action
   re-adjustment of the source's adjusted-close series, a wrong symbol, a garbled feed) is
   **quarantined**: that ticker contributes nothing and history is never rescaled or rewritten.
   *Opt-in* (`allow_ca_rescale` / `--allow-ca-rescale`): when the overlap ratio is not a unit factor
   but is **constant** across the window (>= `min_match_frac` of days within `tolerance` of the
   median) and lies in `ca_factor_bounds`, the source has back-adjusted for a corporate action dated
   after the history ends (dividend, bonus issue, split). The new rows are then multiplied by that
   constant so they continue on the history's adjustment basis: every return (and so every risk
   metric) equals the source's properly adjusted return, and the committed history is untouched.
3. **Zero look-ahead / zero fabrication** — only dates `> last CSV date` and `<= cap date` (today,
   ICT) are appended; non-positive or missing closes are dropped (never coerced to 0 or 1); no bfill
   and no ffill here (downstream `validate_price_frame` applies its causal ffill and logs DQ rows).
4. **Contiguous, complete dates** — a new date is appended only when the benchmark is present and at
   least `min_coverage` of stock columns have an accepted close. The first date failing that gate
   stops the append, so the CSV never acquires holes followed by later data.
5. **Byte-stable history** — new rows are appended as text (matching the file's newline style); the
   existing bytes are untouched, and the file is not written at all when nothing qualifies.

CLI:
    python ingestion/merge_eod.py --csv hnx30_daily_prices.csv --bronze-dir data/bronze_ohlcv [--dry-run]
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

UNIT_FACTORS: Tuple[float, ...] = (1.0, 0.001, 1000.0)
CA_FACTOR_BOUNDS: Tuple[float, float] = (0.1, 10.0)
ICT = timezone(timedelta(hours=7))


@dataclass
class TickerVerdict:
    ticker: str
    status: str  # "accepted" | "quarantined"
    reason: str  # ok | corporate_action_rescaled | insufficient_overlap | ratio_diverged | overlap_discontinuity
    unit_factor: Optional[float] = None
    median_ratio: Optional[float] = None
    overlap_days: int = 0
    match_frac: Optional[float] = None
    new_rows: int = 0


@dataclass
class MergeReport:
    csv_last_date_before: Optional[str]
    csv_last_date_after: Optional[str]
    appended_dates: List[str] = field(default_factory=list)
    held_back_from: Optional[str] = None
    held_back_reason: Optional[str] = None
    accepted: List[str] = field(default_factory=list)
    rescaled: List[Dict[str, Any]] = field(default_factory=list)
    quarantined: List[Dict[str, Any]] = field(default_factory=list)
    ignored_tickers: List[str] = field(default_factory=list)
    dropped_future_rows: int = 0
    dropped_invalid_rows: int = 0
    verdicts: List[Dict[str, Any]] = field(default_factory=list)
    written: bool = False

    @property
    def merged(self) -> bool:
        return bool(self.appended_dates)

    def to_dict(self) -> Dict[str, Any]:
        out = asdict(self)
        out["merged"] = self.merged
        return out


# ---------------------------------------------------------------------------
# Bronze partition loading
# ---------------------------------------------------------------------------
def iter_bronze_price_files(bronze_dir: Path | str) -> List[Path]:
    """Price partitions only (`*_ohlcv_*.csv`), excluding DQ side files; sorted so later years win."""
    root = Path(bronze_dir)
    if not root.is_dir():
        return []
    return sorted(p for p in root.glob("*.csv") if "_ohlcv_" in p.name and "_dq_" not in p.name)


def load_bronze_closes(files: Iterable[Path]) -> pd.DataFrame:
    """Concatenate long-format partitions into `date, ticker, close` (later files win on duplicates)."""
    frames: List[pd.DataFrame] = []
    for order, fp in enumerate(files):
        df = pd.read_csv(fp)
        cols = {c.lower(): c for c in df.columns}
        if not {"date", "ticker", "close"}.issubset(cols):
            continue  # not a long OHLCV partition (e.g. a wide copy of the history CSV)
        part = pd.DataFrame(
            {
                "date": pd.to_datetime(df[cols["date"]], errors="coerce").dt.normalize(),
                "ticker": df[cols["ticker"]].astype(str).str.strip().str.upper(),
                "close": pd.to_numeric(df[cols["close"]], errors="coerce"),
            }
        )
        part["_order"] = order
        frames.append(part)
    if not frames:
        return pd.DataFrame(columns=["date", "ticker", "close"])
    out = pd.concat(frames, ignore_index=True).dropna(subset=["date"])
    out = out.sort_values(["_order"], kind="stable").drop_duplicates(["date", "ticker"], keep="last")
    return out.drop(columns="_order").sort_values(["ticker", "date"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Unit + continuity verification
# ---------------------------------------------------------------------------
def detect_unit_factor(
    hist_close: pd.Series,
    new_close: pd.Series,
    tolerance: float = 0.02,
    min_overlap: int = 5,
    overlap_window: int = 20,
    min_match_frac: float = 0.8,
    allow_ca_rescale: bool = False,
    ca_factor_bounds: Tuple[float, float] = CA_FACTOR_BOUNDS,
) -> TickerVerdict:
    """Compare overlapping closes and return the unit factor mapping `new` onto `hist` (or a quarantine).

    `hist_close` / `new_close` are date-indexed series for ONE ticker. Only the most recent
    `overlap_window` shared dates are used: continuity right at the splice point is what matters.
    """
    ticker = str(hist_close.name or new_close.name or "?")
    h = pd.to_numeric(hist_close, errors="coerce")
    n = pd.to_numeric(new_close, errors="coerce")
    h = h[(h > 0) & np.isfinite(h)]
    n = n[(n > 0) & np.isfinite(n)]
    shared = h.index.intersection(n.index).sort_values()[-overlap_window:]
    if len(shared) < min_overlap:
        return TickerVerdict(ticker, "quarantined", "insufficient_overlap", overlap_days=len(shared))

    ratios = (h.loc[shared] / n.loc[shared]).to_numpy(dtype=float)
    med = float(np.median(ratios))
    factor = next((f for f in UNIT_FACTORS if abs(med / f - 1.0) <= tolerance), None)
    ok_reason = "ok"
    if factor is None and allow_ca_rescale and ca_factor_bounds[0] <= med <= ca_factor_bounds[1]:
        factor, ok_reason = med, "corporate_action_rescaled"  # constancy is verified just below
    if factor is None:
        return TickerVerdict(
            ticker, "quarantined", "ratio_diverged", median_ratio=round(med, 6), overlap_days=len(shared)
        )

    match = float(np.mean(np.abs(ratios / factor - 1.0) <= tolerance))
    if match < min_match_frac:
        return TickerVerdict(
            ticker,
            "quarantined",
            "overlap_discontinuity",
            unit_factor=factor,
            median_ratio=round(med, 6),
            overlap_days=len(shared),
            match_frac=round(match, 4),
        )
    return TickerVerdict(
        ticker,
        "accepted",
        ok_reason,
        unit_factor=factor,
        median_ratio=round(med, 6),
        overlap_days=len(shared),
        match_frac=round(match, 4),
    )


# ---------------------------------------------------------------------------
# Core merge (pure, DataFrame in -> DataFrame out)
# ---------------------------------------------------------------------------
def merge_eod_frames(
    history: pd.DataFrame,
    bronze: pd.DataFrame,
    benchmark_col: Optional[str] = "HNXINDEX",
    cap_date: Optional[pd.Timestamp] = None,
    tolerance: float = 0.02,
    min_overlap: int = 5,
    overlap_window: int = 20,
    min_match_frac: float = 0.8,
    min_coverage: float = 0.9,
    allow_ca_rescale: bool = False,
) -> Tuple[pd.DataFrame, MergeReport]:
    """Return `(new_rows, report)`; `new_rows` is wide (same columns as `history`), dates > history max."""
    hist = history.sort_index()
    last_hist = pd.Timestamp(hist.index.max()) if len(hist) else None
    report = MergeReport(
        csv_last_date_before=last_hist.strftime("%Y-%m-%d") if last_hist is not None else None,
        csv_last_date_after=last_hist.strftime("%Y-%m-%d") if last_hist is not None else None,
    )
    empty = pd.DataFrame(columns=hist.columns, index=pd.DatetimeIndex([], name=hist.index.name))
    if last_hist is None or bronze.empty:
        return empty, report

    cap = pd.Timestamp(cap_date or datetime.now(ICT).date()).normalize()
    b = bronze.copy()
    invalid = ~(b["close"] > 0) | ~np.isfinite(b["close"].astype(float))
    report.dropped_invalid_rows = int(invalid.sum())
    b = b.loc[~invalid]
    future = b["date"] > cap
    report.dropped_future_rows = int(future.sum())
    b = b.loc[~future]

    known = set(hist.columns)
    report.ignored_tickers = sorted(set(b["ticker"]) - known)
    b = b.loc[b["ticker"].isin(known)]

    accepted_new: Dict[str, pd.Series] = {}
    for ticker, grp in b.groupby("ticker"):
        series = grp.set_index("date")["close"].astype(float)
        series.name = ticker
        verdict = detect_unit_factor(
            hist[ticker].rename(ticker),
            series,
            tolerance=tolerance,
            min_overlap=min_overlap,
            overlap_window=overlap_window,
            min_match_frac=min_match_frac,
            allow_ca_rescale=allow_ca_rescale,
        )
        if verdict.status == "accepted":
            fresh = (series[series.index > last_hist] * float(verdict.unit_factor)).round(4)
            verdict.new_rows = int(len(fresh))
            accepted_new[ticker] = fresh
            report.accepted.append(ticker)
            if verdict.reason == "corporate_action_rescaled":
                report.rescaled.append({"ticker": ticker, "factor": verdict.median_ratio})
        else:
            report.quarantined.append(
                {"ticker": ticker, "reason": verdict.reason, "median_ratio": verdict.median_ratio}
            )
        report.verdicts.append(asdict(verdict))

    if not accepted_new:
        return empty, report

    stock_cols = [c for c in hist.columns if c != benchmark_col]
    candidate_dates = sorted(set().union(*[set(s.index) for s in accepted_new.values()]))
    rows: Dict[pd.Timestamp, Dict[str, float]] = {}
    for dt in candidate_dates:
        vals = {tk: float(s.loc[dt]) for tk, s in accepted_new.items() if dt in s.index}
        if benchmark_col and benchmark_col in hist.columns and benchmark_col not in vals:
            report.held_back_from, report.held_back_reason = dt.strftime("%Y-%m-%d"), "benchmark_missing"
            break
        coverage = sum(1 for c in stock_cols if c in vals) / max(1, len(stock_cols))
        if coverage < min_coverage:
            report.held_back_from = dt.strftime("%Y-%m-%d")
            report.held_back_reason = f"coverage {coverage:.0%} < {min_coverage:.0%}"
            break
        rows[dt] = vals

    if not rows:
        return empty, report

    new_rows = pd.DataFrame.from_dict(rows, orient="index").reindex(columns=hist.columns)
    new_rows.index = pd.DatetimeIndex(new_rows.index, name=hist.index.name)
    report.appended_dates = [d.strftime("%Y-%m-%d") for d in new_rows.index]
    report.csv_last_date_after = report.appended_dates[-1]
    return new_rows, report


# ---------------------------------------------------------------------------
# File-level wrapper (append-only write)
# ---------------------------------------------------------------------------
def _fmt(v: Any) -> str:
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return ""  # missing stays missing — never 0, never 1, never filled
    return repr(float(v))


def append_rows_to_csv(csv_path: Path, new_rows: pd.DataFrame) -> None:
    """Append `new_rows` as text so existing bytes (and line-ending style) stay identical."""
    raw = csv_path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw[:4096] else "\n"
    lines = [
        ",".join([pd.Timestamp(dt).strftime("%Y-%m-%d")] + [_fmt(v) for v in row])
        for dt, row in zip(new_rows.index, new_rows.to_numpy(dtype=float))
    ]
    prefix = "" if raw.endswith(b"\n") or not raw else newline
    with csv_path.open("a", encoding="utf-8", newline="") as fh:
        fh.write(prefix + newline.join(lines) + newline)


def merge_live_into_csv(
    csv_path: Path | str,
    bronze_dir: Path | str,
    benchmark_col: Optional[str] = None,
    dry_run: bool = False,
    cap_date: Optional[pd.Timestamp] = None,
    **kwargs: Any,
) -> MergeReport:
    """Merge Bronze partitions in `bronze_dir` onto `csv_path`; writes only if dates were appended."""
    csv_path = Path(csv_path)
    if benchmark_col is None:
        from risk.config import load_universe_config

        benchmark_col = str(load_universe_config().get("benchmark_index", "HNXINDEX"))

    history = pd.read_csv(csv_path, index_col="date", parse_dates=True)
    history = history.loc[:, ~history.columns.str.contains("^Unnamed")]
    bronze = load_bronze_closes(iter_bronze_price_files(bronze_dir))
    new_rows, report = merge_eod_frames(history, bronze, benchmark_col=benchmark_col, cap_date=cap_date, **kwargs)
    if report.merged and not dry_run:
        append_rows_to_csv(csv_path, new_rows)
        report.written = True
    return report


def format_report(report: MergeReport) -> str:
    lines = [
        f"[merge_eod] history last date: {report.csv_last_date_before} -> {report.csv_last_date_after}",
        f"[merge_eod] appended {len(report.appended_dates)} date(s); accepted={len(report.accepted)} "
        f"rescaled={len(report.rescaled)} quarantined={len(report.quarantined)} ignored={len(report.ignored_tickers)} "
        f"dropped_future={report.dropped_future_rows} dropped_invalid={report.dropped_invalid_rows}",
    ]
    for r in report.rescaled:
        lines.append(f"[merge_eod]   CA-RESCALE {r['ticker']}: new rows x{r['factor']} (constant overlap ratio)")
    for q in report.quarantined:
        lines.append(f"[merge_eod]   QUARANTINE {q['ticker']}: {q['reason']} (median ratio {q['median_ratio']})")
    if report.held_back_from:
        lines.append(f"[merge_eod] held back from {report.held_back_from}: {report.held_back_reason}")
    lines.append(f"[merge_eod] CSV {'written' if report.written else 'unchanged'}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Guarded append of Bronze EOD closes onto the history CSV.")
    parser.add_argument("--csv", default=str(_REPO_ROOT / "hnx30_daily_prices.csv"))
    parser.add_argument("--bronze-dir", default=str(_REPO_ROOT / "data" / "bronze_ohlcv"))
    parser.add_argument("--tolerance", type=float, default=0.02)
    parser.add_argument("--min-coverage", type=float, default=0.9)
    parser.add_argument("--dry-run", action="store_true", help="Verify and report, but never write the CSV.")
    parser.add_argument(
        "--allow-ca-rescale",
        action="store_true",
        help="Splice tickers whose overlap ratio is a constant corporate-action factor (else quarantined).",
    )
    parser.add_argument("--report-json", default=None, help="Optional path for the machine-readable report.")
    args = parser.parse_args(argv)

    report = merge_live_into_csv(
        args.csv,
        args.bronze_dir,
        dry_run=args.dry_run,
        tolerance=args.tolerance,
        min_coverage=args.min_coverage,
        allow_ca_rescale=args.allow_ca_rescale,
    )
    print(format_report(report))
    if args.report_json:
        Path(args.report_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_json).write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
