"""Confirmed corrections to CafeF price history: wrong closes and corporate actions it never adjusted.

`data/ohlcv_corrections.csv` lists them, one per line, with the evidence:
  * kind `row`    - the traded OHLC of one session was wrong; the values here replace it.
  * kind `factor` - on ex-date `date`, `adj_close / close` must step by `factor`
                    (= reference price / previous close). Earlier `adj_close` values are rescaled to give that step.

The daily refreshes apply the table to stored and freshly fetched rows, so a CafeF window that still carries the
error cannot bring it back. Applying it twice changes nothing. New corporate actions that CafeF left unadjusted are
appended by `confirm_missing_adjustments` once two of VNDirect, SSI and Entrade show the adjusted return.

Command line (repairs stored files; needed once after old events are added to the table):
    python -m ingestion.ohlcv_corrections [--full-market] [--dry-run]
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.corporate_actions import evaluate_adjustments  # noqa: E402

DEFAULT_CORRECTIONS_PATH = _REPO_ROOT / "data" / "ohlcv_corrections.csv"
DEFAULT_ACTIONS_PATH = _REPO_ROOT / "data" / "corporate_actions.csv"
COLUMNS = [
    "date", "ticker", "kind", "open", "high", "low", "close", "volume", "value_vnd", "source", "factor", "reason",
    "evidence",
]
_ROW_FIELDS = ("open", "high", "low", "close", "volume", "value_vnd")
FACTOR_TOL = 0.003  # a step within 0.3% of the target is already right (quotes carry 2 decimals)
_REFERENCES = {
    "VNDirect": ("https://dchart-api.vndirect.com.vn/dchart/history", "D"),
    "SSI": ("https://iboard-api.ssi.com.vn/statistics/charts/history", "1D"),
    "Entrade": ("https://services.entrade.com.vn/chart-api/v2/ohlcs/stock", "1D"),
}


def load_corrections(path: Path | str = DEFAULT_CORRECTIONS_PATH) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(path, parse_dates=["date"])
    if not set(df["kind"]) <= {"row", "factor"} or df.duplicated(["date", "ticker", "kind"]).any():
        raise ValueError(f"{path}: unknown kind or duplicate (date, ticker, kind)")
    return df


def save_corrections(df: pd.DataFrame, path: Path | str = DEFAULT_CORRECTIONS_PATH) -> None:
    out = df[COLUMNS].copy()
    out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    out.sort_values(["ticker", "date", "kind"]).to_csv(path, index=False, lineterminator="\n")


def _correct_ticker(rows: pd.DataFrame, fixes: pd.DataFrame) -> pd.DataFrame:
    """Apply one ticker's corrections to its rows (sorted by date, any window of the history)."""
    rows = rows.sort_values("date").reset_index(drop=True)
    days = {d: i for i, d in enumerate(pd.to_datetime(rows["date"]))}
    for fix in fixes.loc[fixes["kind"] == "row"].itertuples():
        i = days.get(fix.date)
        if i is None:
            continue
        basis = rows.at[i, "adj_close"] / rows.at[i, "close"]
        for col in _ROW_FIELDS:
            if pd.notna(getattr(fix, col)):
                rows.at[i, col] = getattr(fix, col)
        rows.at[i, "adj_close"] = round(rows.at[i, "close"] * basis, 4)
        rows.at[i, "source"] = fix.source
    for fix in fixes.loc[fixes["kind"] == "factor"].itertuples():
        i = days.get(fix.date)
        if not i:  # ex-date absent, or first in the window: every row is already on one side of the step
            continue
        basis = rows["adj_close"] / rows["close"]
        scale = float(fix.factor) / float(basis.iloc[i - 1] / basis.iloc[i])
        if abs(scale - 1.0) > FACTOR_TOL:
            rows.loc[: i - 1, "adj_close"] = (rows.loc[: i - 1, "adj_close"] * scale).round(4)
    return rows


def apply_corrections(ohlcv: pd.DataFrame, corrections: pd.DataFrame) -> pd.DataFrame:
    """Corrected copy of canonical OHLCV rows (any tickers, any window). Idempotent."""
    if ohlcv.empty or corrections.empty:
        return ohlcv
    touched = set(corrections["ticker"]) & set(ohlcv["ticker"])
    if not touched:
        return ohlcv
    mask = ohlcv["ticker"].isin(touched)
    base = ohlcv.loc[mask].copy()
    for col in ("volume", "value_vnd"):
        base[col] = base[col].astype(float)
    fixed = [_correct_ticker(g, corrections.loc[corrections["ticker"] == tk]) for tk, g in base.groupby("ticker")]
    out = pd.concat([ohlcv.loc[~mask], *fixed], ignore_index=True)[list(ohlcv.columns)]
    return out.sort_values(["ticker", "date"]).reset_index(drop=True)


def reference_returns(ticker: str, prev_day: date, ex_day: date) -> Dict[str, float]:
    """Adjusted close-to-close return over the ex-date from each reachable reference source."""
    start = datetime(prev_day.year, prev_day.month, prev_day.day, tzinfo=timezone.utc)
    out: Dict[str, float] = {}
    for name, (url, resolution) in _REFERENCES.items():
        params = {
            "symbol": ticker, "resolution": resolution, "from": int((start - timedelta(days=3)).timestamp()),
            "to": int((start + timedelta(days=(ex_day - prev_day).days + 3)).timestamp()),
        }
        try:
            resp = requests.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
            resp.raise_for_status()
            body = resp.json()
            body = body if "t" in body else body["data"]
            days = pd.to_datetime(pd.Series(body["t"], dtype="int64"), unit="s").dt.date
            close = dict(zip(days, pd.to_numeric(pd.Series(body["c"]))))
            out[name] = float(close[ex_day] / close[prev_day] - 1.0)
        except (requests.RequestException, ValueError, KeyError, TypeError, ZeroDivisionError):
            continue
    return out


def confirm_missing_adjustments(
    ohlcv: pd.DataFrame,
    actions: pd.DataFrame,
    corrections: pd.DataFrame,
    fetch_returns: Callable[[str, date, date], Dict[str, float]] = reference_returns,
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Corporate actions the price window does not reflect, as new `factor` corrections.

    An event counts only when at least two references sit close to the adjusted return (within a quarter of the
    gap between our return and the adjusted one). Returns `(new corrections, unconfirmed events)`.
    """
    events = evaluate_adjustments(ohlcv, actions)
    events = events.loc[events["status"] == "MISMATCH"] if not events.empty else events
    known = set(zip(corrections["ticker"], pd.to_datetime(corrections["date"]).dt.strftime("%Y-%m-%d"), corrections["kind"]))
    new: List[Dict[str, Any]] = []
    unconfirmed: List[Dict[str, Any]] = []
    for e in events.itertuples():
        if (e.ticker, e.ex_date, "factor") in known:
            continue
        ours = e.ex_adj_close / e.prev_adj_close - 1.0
        adjusted = e.ex_close / e.prev_close / e.theoretical_k_ratio - 1.0
        refs = fetch_returns(e.ticker, date.fromisoformat(e.prev_date), date.fromisoformat(e.ex_date))
        backing = {k: r for k, r in refs.items() if abs(r - adjusted) < 0.25 * abs(adjusted - ours)}
        seen = ", ".join(f"{k} {r:+.2%}" for k, r in refs.items()) or "none reachable"
        if len(backing) >= 2:
            new.append(
                {
                    "date": pd.Timestamp(e.ex_date), "ticker": e.ticker, "kind": "factor",
                    "factor": e.theoretical_k_ratio, "reason": f"unadjusted {e.action_type} {e.ratio_or_amount}",
                    "evidence": f"return was {ours:+.2%}, adjusted {adjusted:+.2%}; {seen}",
                }
            )
        else:
            unconfirmed.append(
                {"ticker": e.ticker, "ex_date": e.ex_date, "action": f"{e.action_type} {e.ratio_or_amount}",
                 "return": round(ours, 4), "adjusted_return": round(adjusted, 4), "references": seen}
            )
    return pd.DataFrame(new, columns=COLUMNS), unconfirmed


def merge_corrections(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    if new.empty:
        return old
    return new if old.empty else pd.concat([old, new], ignore_index=True)


def find_new_corrections(
    recent: pd.DataFrame,
    folder: Path,
    fetch_returns: Callable[[str, date, date], Dict[str, float]] = reference_returns,
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """Check recent rows against `<folder>/corporate_actions.csv`; append what is confirmed to the table there.

    Returns the whole table and the events that need a person (also printed as workflow warnings).
    """
    path = folder / DEFAULT_CORRECTIONS_PATH.name
    table = load_corrections(path)
    new, unconfirmed = confirm_missing_adjustments(
        recent, load_actions(folder / DEFAULT_ACTIONS_PATH.name), table, fetch_returns
    )
    for e in unconfirmed:
        print(f"::warning::Corporate action not reflected in adj_close and not confirmed by two sources: {e}", flush=True)
    if not new.empty:
        table = merge_corrections(table, new)
        save_corrections(table, path)
        print(f"Added {len(new)} price corrections: {', '.join(new['ticker'])}", flush=True)
    return table, unconfirmed


def load_actions(path: Path | str = DEFAULT_ACTIONS_PATH) -> pd.DataFrame:
    return pd.read_csv(path) if Path(path).exists() else pd.DataFrame()


def repair_vn100(dataset: Path, corrections: pd.DataFrame, dry_run: bool) -> int:
    stored = pd.read_csv(dataset, parse_dates=["date"])
    fixed = apply_corrections(stored, corrections)
    stored = stored.sort_values(["ticker", "date"]).reset_index(drop=True)
    changed = int((~np.isclose(stored[["close", "adj_close"]], fixed[["close", "adj_close"]], rtol=0, atol=1e-9)).any(axis=1).sum())
    if changed and not dry_run:
        write_dataset(fixed, dataset)
    return changed


def write_dataset(df: pd.DataFrame, path: Path) -> None:
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    for col in ("volume", "value_vnd"):
        out[col] = out[col].astype("int64")
    out.to_csv(path, index=False, compression={"method": "gzip", "compresslevel": 9, "mtime": 0})


def repair_full_market(corrections: pd.DataFrame, dry_run: bool = False, data_dir: Path | str | None = None) -> Dict[str, int]:
    from ingestion.full_market import DEFAULT_DATA_DIR, load_full_market, write_monthly_partitions

    if corrections.empty:
        return {}
    data_dir = data_dir or DEFAULT_DATA_DIR
    tickers = sorted(set(corrections["ticker"]))
    stored = load_full_market(date(2000, 1, 1), date(2100, 1, 1), data_dir=data_dir, tickers=tickers)
    if stored.empty:
        return {}
    stored["date"] = pd.to_datetime(stored["date"])
    stored = stored.sort_values(["ticker", "date"]).reset_index(drop=True)
    fixed = apply_corrections(stored, corrections)
    moved = ~np.isclose(stored[["close", "adj_close"]], fixed[["close", "adj_close"]], rtol=0, atol=1e-9)
    counts = fixed.loc[moved.any(axis=1)].groupby("ticker").size().to_dict()
    if counts and not dry_run:
        for col in ("volume", "value_vnd"):
            fixed[col] = fixed[col].astype("int64")
        write_monthly_partitions(
            fixed.loc[fixed["ticker"].isin(counts)], data_dir,
            fetched_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), merge=True, replace_tickers=set(counts),
        )
    return counts


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Apply data/ohlcv_corrections.csv to the stored price files.")
    parser.add_argument("--full-market", action="store_true", help="Also repair data/full_market")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    corrections = load_corrections()
    print("vn_market_ohlcv rows changed:", repair_vn100(_REPO_ROOT / "data" / "vn_market_ohlcv.csv.gz", corrections, args.dry_run))
    if args.full_market:
        print("full_market rows changed:", repair_full_market(corrections, args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
