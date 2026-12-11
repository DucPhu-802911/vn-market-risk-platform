"""Quarterly broker margin + advances loan book ingestion from Vietcap IQ public JSON API.

Source endpoint:
  https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{TICKER}/financial-statement?section=BALANCE_SHEET

Field `bss215` ("Loans" / "Các khoản cho vay") is verified programmatically against the Vietcap
metrics dictionary endpoint before fetching. Under Vietnamese securities-company accounting
(Circular 210/2014/TT-BTC & Circular 334/2016/TT-BTC), balance-sheet Loans include both margin
lending and cash advances on securities sales — always labeled "Loans (margin + advances)".

Rate limit: <= 1 request/second with a generic User-Agent.
Output: `data/broker_margin_debt.csv` (quarter, ticker, loans_vnd, source_url, fetched_at).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

import pandas as pd
import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from risk.config import load_universe_config  # noqa: E402

METRICS_URL = "https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{ticker}/financial-statement/metrics"
BALANCE_SHEET_URL = (
    "https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/{ticker}/financial-statement?section=BALANCE_SHEET"
)
LOANS_FIELD = "bss215"
TOTAL_ASSETS_FIELD = "bsa53"
METRIC_LABEL = "Loans (margin + advances)"
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; MarketRiskResearch/1.0)"
DEFAULT_OUTPUT_PATH = _REPO_ROOT / "data" / "broker_margin_debt.csv"
CSV_COLUMNS = ["quarter", "ticker", "loans_vnd", "source_url", "fetched_at"]


class _Pacer:
    """Simple strict rate limiter enforcing at most `max_rps` (capped at 1.0 req/s)."""

    def __init__(
        self,
        max_rps: float = 1.0,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        effective_rps = min(max(float(max_rps), 0.1), 1.0)
        self.min_interval = 1.0 / effective_rps
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_ts: Optional[float] = None

    def wait(self) -> None:
        now = self._monotonic()
        if self._last_ts is not None:
            elapsed = now - self._last_ts
            if elapsed < self.min_interval:
                self._sleep(self.min_interval - elapsed)
        self._last_ts = self._monotonic()


def _headers() -> Dict[str, str]:
    return {"User-Agent": DEFAULT_USER_AGENT, "Accept": "application/json"}


def verify_bss215_metric(
    ticker: str = "SSI",
    *,
    session: Any = None,
    pacer: Optional[_Pacer] = None,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Verify from Vietcap's metrics dictionary endpoint that `bss215` means Loans ('Các khoản cho vay')."""
    sess = session or requests.Session()
    if pacer is not None:
        pacer.wait()
    url = METRICS_URL.format(ticker=ticker.upper())
    resp = sess.get(url, headers=_headers(), timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"Vietcap metrics dictionary returned HTTP {resp.status_code} for {ticker}")
    payload = resp.json()
    bs_metrics = (payload.get("data") or {}).get("BALANCE_SHEET") or []
    entry = next((m for m in bs_metrics if str(m.get("field", "")).lower() == LOANS_FIELD), None)
    if not entry:
        raise RuntimeError(f"Field '{LOANS_FIELD}' not found in Vietcap BALANCE_SHEET metrics dictionary.")
    title_en = str(entry.get("titleEn") or "")
    title_vi = str(entry.get("titleVi") or "")
    if "loan" not in title_en.lower() and "cho vay" not in title_vi.lower():
        raise RuntimeError(
            f"Field '{LOANS_FIELD}' dictionary mismatch: titleEn={title_en!r}, titleVi={title_vi!r} (expected Loans)."
        )
    return {
        "field": LOANS_FIELD,
        "titleEn": title_en,
        "titleVi": title_vi,
        "metrics_url": url,
    }


def parse_balance_sheet_quarters(
    payload: Dict[str, Any],
    ticker: str,
    source_url: str,
    fetched_at: str,
) -> tuple[List[Dict[str, Any]], int]:
    """Extract and sanity-check quarterly `bss215` loan rows from a Vietcap BALANCE_SHEET JSON payload."""
    quarters = (payload.get("data") or {}).get("quarters") or []
    rows_by_q: Dict[str, Dict[str, Any]] = {}
    dropped_sanity = 0

    for item in quarters:
        if not isinstance(item, dict):
            continue
        yr = item.get("yearReport")
        qtr = item.get("lengthReport")
        raw_loans = item.get(LOANS_FIELD)
        if not isinstance(yr, int) or yr < 2018 or qtr not in (1, 2, 3, 4):
            continue
        if raw_loans is None:
            continue
        try:
            loans_val = float(raw_loans)
        except (TypeError, ValueError):
            dropped_sanity += 1
            continue
        if not math.isfinite(loans_val) or loans_val < 0.0:
            dropped_sanity += 1
            continue

        # Sanity check against total assets (`bsa53`) when available: loans cannot exceed total assets
        raw_assets = item.get(TOTAL_ASSETS_FIELD)
        if raw_assets is not None:
            try:
                assets_val = float(raw_assets)
                if math.isfinite(assets_val) and assets_val > 0 and loans_val > assets_val * 1.05:
                    dropped_sanity += 1
                    continue
            except (TypeError, ValueError):
                pass

        q_str = f"{yr}Q{qtr}"
        rows_by_q[q_str] = {
            "quarter": q_str,
            "ticker": ticker.upper(),
            "loans_vnd": round(loans_val, 2),
            "source_url": source_url,
            "fetched_at": fetched_at,
        }

    # Scale sanity check: if broker has non-zero loans, ensure values are in VND (not thousand/million VND)
    rows = [rows_by_q[k] for k in sorted(rows_by_q)]
    non_zero = [r["loans_vnd"] for r in rows if r["loans_vnd"] > 0]
    if non_zero and max(non_zero) < 1e9:
        dropped_sanity += len(rows)
        return [], dropped_sanity
    return rows, dropped_sanity


def default_broker_tickers() -> List[str]:
    cfg = load_universe_config()
    brokers = cfg.get("listed_brokers") or ["SSI", "VND", "VCI", "HCM", "FTS", "BSI", "VIX", "MBS", "SHS", "BVS"]
    return [str(t).strip().upper() for t in brokers if str(t).strip()]


def fetch_broker_margin_debt(
    tickers: Optional[Sequence[str]] = None,
    *,
    output_path: Path | str = DEFAULT_OUTPUT_PATH,
    max_rps: float = 1.0,
    session: Any = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Fetch quarterly Loans (margin + advances) for listed VN brokers and write CSV."""
    broker_list = [t.upper() for t in (tickers if tickers is not None else default_broker_tickers())]
    if not broker_list:
        raise ValueError("No broker tickers provided.")

    sess = session or requests.Session()
    pacer = _Pacer(max_rps=max_rps, monotonic=monotonic, sleep=sleep)
    metric_meta = verify_bss215_metric(broker_list[0], session=sess, pacer=pacer, timeout=timeout)

    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    all_rows: List[Dict[str, Any]] = []
    errors: Dict[str, str] = {}
    dropped_sanity = 0

    for tk in broker_list:
        pacer.wait()
        url = BALANCE_SHEET_URL.format(ticker=tk)
        try:
            resp = sess.get(url, headers=_headers(), timeout=timeout)
            if resp.status_code != 200:
                errors[tk] = f"HTTP {resp.status_code}"
                continue
            payload = resp.json()
            rows, dropped = parse_balance_sheet_quarters(payload, tk, url, fetched_at)
            dropped_sanity += dropped
            all_rows.extend(rows)
        except Exception as exc:  # noqa: BLE001 — keep partial broker coverage honest
            errors[tk] = f"{type(exc).__name__}: {str(exc)[:120]}"

    if not all_rows:
        raise RuntimeError(f"Failed to fetch any valid broker margin rows. Errors: {errors}")

    df = pd.DataFrame(all_rows, columns=CSV_COLUMNS)
    df = df.sort_values(["quarter", "ticker"]).drop_duplicates(subset=["quarter", "ticker"], keep="last").reset_index(drop=True)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)

    return {
        "output_path": str(out),
        "metric_verified": metric_meta,
        "metric_label": METRIC_LABEL,
        "brokers_requested": len(broker_list),
        "brokers_fetched": int(df["ticker"].nunique()),
        "rows_written": int(len(df)),
        "dropped_sanity": int(dropped_sanity),
        "quarters_range": [str(df["quarter"].min()), str(df["quarter"].max())],
        "errors": errors,
        "fetched_at": fetched_at,
    }


def _quarter_sort_key(q: str) -> tuple[int, int]:
    try:
        yr_s, q_s = str(q).upper().split("Q", 1)
        return int(yr_s), int(q_s)
    except ValueError:
        return (0, 0)


def load_broker_margin_summary(
    csv_path: Path | str = DEFAULT_OUTPUT_PATH,
    max_quarters: int = 16,
) -> Optional[Dict[str, Any]]:
    """Build compact dashboard summary from `data/broker_margin_debt.csv` (system total by quarter + per-broker)."""
    path = Path(csv_path)
    if not path.exists():
        return None
    df = pd.read_csv(path)
    if df.empty or not set(CSV_COLUMNS).issubset(df.columns):
        return None

    df["loans_vnd"] = pd.to_numeric(df["loans_vnd"], errors="coerce")
    df = df.dropna(subset=["quarter", "ticker", "loans_vnd"]).copy()
    if df.empty:
        return None

    df["quarter"] = df["quarter"].astype(str).str.strip().str.upper()
    df["ticker"] = df["ticker"].astype(str).str.strip().str.upper()

    quarters_sorted = sorted(df["quarter"].unique(), key=_quarter_sort_key)
    total_brokers = int(df["ticker"].nunique())
    per_q_broker: Dict[str, Dict[str, float]] = {}
    for (q, tk), grp in df.groupby(["quarter", "ticker"], sort=False):
        per_q_broker.setdefault(str(q), {})[str(tk)] = float(grp["loans_vnd"].sum())

    by_quarter_all: List[Dict[str, Any]] = []
    prev_broker_map: Optional[Dict[str, float]] = None
    for q in quarters_sorted:
        curr_broker_map = per_q_broker.get(q, {})
        tot = float(sum(curr_broker_map.values()))
        b_cnt = len(curr_broker_map)
        if prev_broker_map is not None:
            matched = set(curr_broker_map) & set(prev_broker_map)
            matched_cnt = len(matched)
            curr_matched_tot = sum(curr_broker_map[t] for t in matched)
            prev_matched_tot = sum(prev_broker_map[t] for t in matched)
            qoq = (
                round(((curr_matched_tot / prev_matched_tot) - 1.0) * 100.0, 2)
                if matched and prev_matched_tot > 0
                else None
            )
        else:
            matched_cnt = 0
            qoq = None
        by_quarter_all.append(
            {
                "quarter": q,
                "total_loans_bn_vnd": round(tot / 1e9, 1),
                "total_loans_tn_vnd": round(tot / 1e12, 2),
                "broker_count": b_cnt,
                "total_brokers": total_brokers,
                "matched_broker_count": matched_cnt,
                "is_partial": b_cnt < total_brokers,
                "qoq_change_pct": qoq,
            }
        )
        prev_broker_map = curr_broker_map

    # Latest quarter with >= 50% of tracked brokers (avoids an incomplete quarter with 1 early filer)
    max_brokers = max(int(r["broker_count"]) for r in by_quarter_all)
    full_quarters = [r["quarter"] for r in by_quarter_all if r["broker_count"] >= max(1, int(max_brokers * 0.5))]
    latest_q = full_quarters[-1] if full_quarters else quarters_sorted[-1]
    latest_idx = quarters_sorted.index(latest_q)
    prev_q = quarters_sorted[latest_idx - 1] if latest_idx > 0 else None
    yoy_q = f"{_quarter_sort_key(latest_q)[0] - 1}Q{_quarter_sort_key(latest_q)[1]}"

    latest_df = df.loc[df["quarter"] == latest_q].copy()
    prev_map = (
        df.loc[df["quarter"] == prev_q].set_index("ticker")["loans_vnd"].to_dict() if prev_q else {}
    )
    yoy_map = df.loc[df["quarter"] == yoy_q].set_index("ticker")["loans_vnd"].to_dict()

    latest_total = float(latest_df["loans_vnd"].sum())
    per_broker_latest: List[Dict[str, Any]] = []
    for _, r in latest_df.sort_values("loans_vnd", ascending=False).iterrows():
        tk = str(r["ticker"])
        val = float(r["loans_vnd"])
        p_val = prev_map.get(tk)
        y_val = yoy_map.get(tk)
        qoq = round(((val / p_val) - 1.0) * 100.0, 2) if p_val and p_val > 0 else None
        yoy = round(((val / y_val) - 1.0) * 100.0, 2) if y_val and y_val > 0 else None
        per_broker_latest.append(
            {
                "ticker": tk,
                "quarter": latest_q,
                "loans_bn_vnd": round(val / 1e9, 1),
                "loans_tn_vnd": round(val / 1e12, 2),
                "share_pct": round((val / latest_total) * 100.0, 2) if latest_total > 0 else 0.0,
                "qoq_change_pct": qoq,
                "yoy_change_pct": yoy,
                "source_url": str(r["source_url"]),
            }
        )

    fetched_at = str(df["fetched_at"].dropna().max()) if "fetched_at" in df.columns else "unknown"
    latest_broker_count = int(len(per_broker_latest))
    return {
        "metric_label": METRIC_LABEL,
        "metric_field": LOANS_FIELD,
        "source_note": (
            "Vietcap IQ public balance-sheet JSON (field bss215 = 'Loans' / 'Các khoản cho vay'). "
            "Includes both margin lending and cash advances on securities sales — not pure margin."
        ),
        "latest_quarter": latest_q,
        "latest_total_tn_vnd": round(latest_total / 1e12, 2),
        "latest_total_bn_vnd": round(latest_total / 1e9, 1),
        "broker_count": total_brokers,
        "latest_broker_count": latest_broker_count,
        "latest_is_partial": latest_broker_count < total_brokers,
        "reported_label": f"{latest_broker_count}/{total_brokers} brokers reported",
        "fetched_at": fetched_at,
        "by_quarter": by_quarter_all[-max_quarters:],
        "per_broker_latest": per_broker_latest,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch quarterly VN broker Loans (margin + advances) from Vietcap IQ.")
    parser.add_argument("--tickers", nargs="*", default=None, help="Broker tickers (defaults to config/universe.yml listed_brokers).")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH), help="Output CSV path.")
    parser.add_argument("--max-rps", type=float, default=1.0, help="Max requests per second (capped at 1.0).")
    args = parser.parse_args(argv)

    rep = fetch_broker_margin_debt(
        tickers=args.tickers,
        output_path=args.output,
        max_rps=args.max_rps,
    )
    print(
        f"[broker_margin_debt] Wrote {rep['rows_written']} rows ({rep['brokers_fetched']}/{rep['brokers_requested']} brokers, "
        f"{rep['quarters_range'][0]}..{rep['quarters_range'][1]}, dropped_sanity={rep['dropped_sanity']}) -> {rep['output_path']}"
    )
    if rep["errors"]:
        print(f"[broker_margin_debt] Errors: {rep['errors']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
