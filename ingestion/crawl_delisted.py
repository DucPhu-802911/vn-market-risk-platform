"""Crawl real historical daily OHLCV for a curated list of delisted/suspended VN equities.

Source:
  CafeF Historical Price AJAX endpoint:
    https://cafef.vn/du-lieu/Ajax/PageNew/DataHistory/PriceHistory.ashx

Why this script exists:
  `data/vn_market_ohlcv.csv.gz` contains only stocks still listed today (survivorship bias).
  Yahoo Finance, DNSE/Entrade, and VNDirect drop delisted VN tickers, whereas CafeF preserves
  historical daily OHLCV for many delisted/suspended HOSE, HNX, and UPCoM names.

Engineering invariants:
  - Polite crawling: strict <= 1.0 req/s pacing, exponential backoff retries, raw JSON
    responses cached under `data/bronze_ohlcv/delisted/`.
  - Identical DQ & quarantine rules to `ingestion/crawl_expanded_universe.py` (`validate_rows`).
  - Zero look-ahead / honest PIT boundaries:
      * Rows strictly after a stock's documented exchange `delisting_date` (e.g. post-HOSE
        UPCoM placeholder ticks) are trimmed.
      * Trailing all-zero-volume suspension tails after the final active traded session are
        trimmed so frozen suspension rows never masquerade as active trading.
      * Tickers for which CafeF lacks pre-delisting active history (serving only frozen
        zero-volume post-suspension rows, e.g. FLC/HAI/ART/KLF after UPCoM migration) are
        dropped and logged honestly in `data/delisted_ohlcv_audit.json` — never fabricated.
      * `DCL` (Cuu Long Pharmaceutical JSC) is intentionally excluded because it remains
        actively listed and trading on HOSE.

Output schema (`data/delisted_ohlcv.csv.gz`):
  date, ticker, exchange, open, high, low, close, adj_close, volume, value_vnd, delisting_date, source

Usage:
  .\\.venv\\Scripts\\python.exe ingestion/crawl_delisted.py
  .\\.venv\\Scripts\\python.exe ingestion/crawl_delisted.py --use-cache
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.crawl_expanded_universe import validate_rows  # noqa: E402

CAFEF_URL = "https://cafef.vn/du-lieu/Ajax/PageNew/DataHistory/PriceHistory.ashx"
DEFAULT_USER_AGENT = "vn-market-risk-platform/1.0"
DEFAULT_BRONZE_DIR = _REPO_ROOT / "data" / "bronze_ohlcv" / "delisted"
DEFAULT_OUTPUT_PATH = _REPO_ROOT / "data" / "delisted_ohlcv.csv.gz"
SOURCE_TAG = "cafef_delisted"

DELISTED_OUTPUT_COLUMNS = [
    "date",
    "ticker",
    "exchange",
    "open",
    "high",
    "low",
    "close",
    "adj_close",
    "volume",
    "value_vnd",
    "delisting_date",
    "source",
]


@dataclass(frozen=True)
class DelistedSymbol:
    ticker: str
    company_name: str
    exchange: str
    sector: str
    group: str
    delisting_date: Optional[str]  # Official HOSE/HNX delisting date (YYYY-MM-DD), or None if inferred from last active day
    reason: str


# Curated, documented list of well-known delisted/suspended HOSE/HNX/UPCoM equities (2020-2025).
# Note: DCL (Cuu Long Pharmaceutical) is excluded because it is still actively listed on HOSE.
DELISTED_CATALOG: Tuple[DelistedSymbol, ...] = (
    # --- FLC / Trinh Van Quyet ecosystem ---
    DelistedSymbol(
        "ROS",
        "FLC Faros Construction JSC",
        "HOSE",
        "Industrials",
        "FLC_GROUP",
        "2022-09-05",
        "Mandatory HOSE delisting 2022-09-05 (severe disclosure violations; FLC/Trinh Van Quyet group)",
    ),
    DelistedSymbol(
        "AMD",
        "FLC Stone Mining and Investment JSC",
        "HOSE",
        "Materials",
        "FLC_GROUP",
        "2023-05-31",
        "Mandatory HOSE delisting 2023-05-31, suspended on UPCoM (FLC/Trinh Van Quyet group)",
    ),
    DelistedSymbol(
        "GAB",
        "FLC GAB Investment JSC",
        "HOSE",
        "Materials",
        "FLC_GROUP",
        "2023-07-11",
        "Mandatory HOSE delisting 2023-07-11, suspended on UPCoM (FLC/Trinh Van Quyet group)",
    ),
    DelistedSymbol(
        "FLC",
        "FLC Group JSC",
        "HOSE",
        "Real Estate",
        "FLC_GROUP",
        "2023-02-20",
        "Mandatory HOSE delisting 2023-02-20, suspended on UPCoM (FLC/Trinh Van Quyet group)",
    ),
    DelistedSymbol(
        "HAI",
        "H.A.I Agrochem JSC",
        "HOSE",
        "Materials",
        "FLC_GROUP",
        "2023-02-20",
        "Mandatory HOSE delisting 2023-02-20, suspended on UPCoM (FLC/Trinh Van Quyet group)",
    ),
    DelistedSymbol(
        "ART",
        "BOS Securities JSC (formerly Artex)",
        "HNX",
        "Financials",
        "FLC_GROUP",
        "2023-03-01",
        "Suspended on HNX/UPCoM 2023 (FLC/Trinh Van Quyet group)",
    ),
    DelistedSymbol(
        "KLF",
        "CFS Investment and Import Export Trading JSC",
        "HNX",
        "Industrials",
        "FLC_GROUP",
        "2023-03-01",
        "Suspended on HNX/UPCoM 2023 (FLC-linked ecosystem)",
    ),
    # --- Louis Holdings / Do Thanh Nhan group ---
    DelistedSymbol(
        "TGG",
        "The Golden Group JSC (formerly Louis Capital)",
        "HOSE",
        "Industrials",
        "LOUIS_GROUP",
        "2023-12-18",
        "Mandatory HOSE delisting 2023-12-18, suspended on UPCoM (Louis Holdings / Do Thanh Nhan group)",
    ),
    DelistedSymbol(
        "BII",
        "Louis Land JSC",
        "HNX",
        "Real Estate",
        "LOUIS_GROUP",
        "2023-12-22",
        "Mandatory HNX delisting 2023-12-22, delisted/suspended on UPCoM (Louis Holdings group)",
    ),
    # --- Other verified HOSE / HNX / UPCoM mandatory delistings (2021-2023) ---
    DelistedSymbol(
        "CLG",
        "Coteland Construction and Investment JSC",
        "HOSE",
        "Real Estate",
        "HOSE_DELISTED",
        "2021-06-11",
        "Mandatory HOSE delisting 2021-06-11 (3 consecutive loss years / negative equity)",
    ),
    DelistedSymbol(
        "LCM",
        "Lao Cai Mineral Exploitation and Processing JSC",
        "HOSE",
        "Materials",
        "HOSE_DELISTED",
        "2022-06-10",
        "Mandatory HOSE delisting 2022-06-10 (audit disclaimer / sustained losses; restricted UPCoM)",
    ),
    DelistedSymbol(
        "PXT",
        "Petroleum Pipeline and Tank Construction JSC",
        "HOSE",
        "Industrials",
        "HOSE_DELISTED",
        "2022-06-24",
        "Mandatory HOSE delisting 2022-06-24 (accumulated losses > charter capital; restricted UPCoM)",
    ),
    DelistedSymbol(
        "ATG",
        "An Truong An JSC",
        "HOSE",
        "Materials",
        "HOSE_DELISTED",
        "2021-06-11",
        "Mandatory HOSE delisting 2021-06-11 (severe disclosure & audit violations; restricted UPCoM)",
    ),
    DelistedSymbol(
        "CDO",
        "Consultancy Design and Urban Development JSC",
        "HOSE",
        "Real Estate",
        "HOSE_DELISTED",
        "2021-05-14",
        "Mandatory HOSE delisting 2021-05-14 (disclosure violations / losses; restricted UPCoM)",
    ),
    DelistedSymbol(
        "VIS",
        "Vietnam Italy Steel JSC",
        "HOSE",
        "Materials",
        "HOSE_DELISTED",
        "2022-05-23",
        "Delisted from HOSE 2022-05-23 following sustained losses and restructuring",
    ),
    DelistedSymbol(
        "PVX",
        "PetroVietnam Construction JSC",
        "HNX",
        "Industrials",
        "HNX_DELISTED",
        "2021-05-14",
        "Mandatory HNX delisting 2021-05-14 (consecutive losses & audit disclaimer; restricted UPCoM)",
    ),
    DelistedSymbol(
        "PVV",
        "Vinaconex 39 JSC",
        "HNX",
        "Industrials",
        "HNX_DELISTED",
        "2021-05-14",
        "Mandatory HNX delisting 2021-05-14 (negative equity; restricted UPCoM)",
    ),
    DelistedSymbol(
        "SDH",
        "Song Da Infrastructure Construction JSC",
        "UPCoM",
        "Industrials",
        "UPCOM_DELISTED",
        None,
        "Ceased trading / delisted from UPCoM in 2022 after prolonged distress",
    ),
    DelistedSymbol(
        "SGO",
        "Saigon Oil JSC",
        "UPCoM",
        "Consumer",
        "UPCOM_DELISTED",
        None,
        "Ceased trading / delisted from UPCoM in 2023 after prolonged distress",
    ),
)


class _Pacer:
    """Strict rate limiter enforcing at most `max_rps` (capped at 1.0 req/s)."""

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


def _request_cafef_page(
    session: Any,
    params: Dict[str, Any],
    *,
    pacer: _Pacer,
    timeout_s: float = 20.0,
    max_retries: int = 4,
    backoff_base_s: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> Optional[Dict[str, Any]]:
    for attempt in range(max_retries):
        pacer.wait()
        try:
            resp = session.get(CAFEF_URL, params=params, timeout=timeout_s)
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, dict):
                return payload
        except (requests.RequestException, ValueError):
            if attempt == max_retries - 1:
                return None
            sleep(backoff_base_s * (2 ** attempt))
    return None


def fetch_cafef_year_pages(
    symbol: str,
    year_start: datetime,
    year_end: datetime,
    *,
    session: Any,
    pacer: _Pacer,
    page_size: int = 30,
    timeout_s: float = 20.0,
    max_retries: int = 4,
    backoff_base_s: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> List[Dict[str, Any]]:
    """Fetch all raw CafeF JSON pages for `symbol` over one calendar-year window."""
    pages: List[Dict[str, Any]] = []
    page = 1
    total_pages = 1

    while page <= total_pages:
        params = {
            "Symbol": symbol.upper(),
            "StartDate": year_start.strftime("%m/%d/%Y"),
            "EndDate": year_end.strftime("%m/%d/%Y"),
            "PageIndex": page,
            "PageSize": page_size,
        }
        payload = _request_cafef_page(
            session,
            params,
            pacer=pacer,
            timeout_s=timeout_s,
            max_retries=max_retries,
            backoff_base_s=backoff_base_s,
            sleep=sleep,
        )
        if not payload or not payload.get("Success", False):
            break

        data_block = payload.get("Data") or {}
        records = data_block.get("Data") or []
        if not records:
            break

        pages.append(payload)
        if page == 1:
            total_count = int(data_block.get("TotalCount") or 0)
            if total_count <= 0:
                break
            total_pages = -(-total_count // len(records))
        page += 1

    return pages


def parse_cafef_delisted_payloads(
    payloads: Sequence[Dict[str, Any]],
    sym: DelistedSymbol,
) -> pd.DataFrame:
    """Parse raw CafeF JSON page payloads into a canonical OHLCV DataFrame (pre-validation)."""
    all_rows: List[Dict[str, Any]] = []
    for payload in payloads:
        if not isinstance(payload, dict) or not payload.get("Success", False):
            continue
        records = (payload.get("Data") or {}).get("Data") or []
        if isinstance(records, list):
            all_rows.extend(r for r in records if isinstance(r, dict))

    base_cols = [
        "date",
        "ticker",
        "exchange",
        "open",
        "high",
        "low",
        "close",
        "adj_close",
        "volume",
        "value_vnd",
        "source",
    ]
    if not all_rows:
        return pd.DataFrame(columns=base_cols)

    raw = pd.DataFrame(all_rows)
    for col in (
        "GiaDieuChinh",
        "GiaDongCua",
        "GiaMoCua",
        "GiaCaoNhat",
        "GiaThapNhat",
        "KhoiLuongKhopLenh",
        "GiaTriKhopLenh",
    ):
        raw[col] = pd.to_numeric(raw.get(col), errors="coerce")

    if "Ngay" not in raw.columns:
        return pd.DataFrame(columns=base_cols)

    raw["date"] = pd.to_datetime(raw["Ngay"], format="%d/%m/%Y", errors="coerce").dt.normalize()
    raw = raw.dropna(subset=["date"]).sort_values("date").drop_duplicates(subset=["date"], keep="last")
    if raw.empty:
        return pd.DataFrame(columns=base_cols)

    volume = raw["KhoiLuongKhopLenh"].fillna(0.0)
    # CafeF quotes matched value in billions of VND (e.g. 21.34 = 21.34 bn VND).
    # Fallback to raw_close * volume * 1000 only when matched value rounded to 0 on a positive-volume session.
    value_vnd = raw["GiaTriKhopLenh"].fillna(0.0) * 1e9
    approx_value = raw["GiaDongCua"] * volume * 1000.0
    value_vnd = value_vnd.where((value_vnd > 0) | (volume <= 0), approx_value)

    out = pd.DataFrame(
        {
            "date": raw["date"],
            "ticker": sym.ticker.upper(),
            "exchange": sym.exchange,
            "open": raw["GiaMoCua"],
            "high": raw["GiaCaoNhat"],
            "low": raw["GiaThapNhat"],
            "close": raw["GiaDongCua"],
            "adj_close": raw["GiaDieuChinh"],
            "volume": volume,
            "value_vnd": value_vnd,
            "source": SOURCE_TAG,
        }
    )
    return out.sort_values("date").reset_index(drop=True)


def process_delisted_symbol(
    sym: DelistedSymbol,
    raw_df: pd.DataFrame,
    start: datetime,
    end: datetime,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    """Validate, quarantine bad rows, trim post-delisting / trailing-suspension rows, and tag PIT metadata."""
    stats: Dict[str, Any] = {
        "ticker": sym.ticker,
        "company_name": sym.company_name,
        "exchange": sym.exchange,
        "sector": sym.sector,
        "group": sym.group,
        "documented_delisting_date": sym.delisting_date,
        "reason": sym.reason,
        "raw_rows": int(len(raw_df)),
        "post_delisting_trimmed": 0,
        "trailing_zero_vol_trimmed": 0,
        "active_sessions": 0,
    }
    if raw_df.empty:
        empty_clean = pd.DataFrame(columns=DELISTED_OUTPUT_COLUMNS)
        empty_quar = pd.DataFrame(columns=list(raw_df.columns) + ["reason"])
        return empty_clean, empty_quar, stats

    df = raw_df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.normalize()

    # 1. Trim rows strictly after documented exchange delisting date (e.g. post-HOSE UPCoM ticks)
    if sym.delisting_date:
        cutoff_ts = pd.Timestamp(sym.delisting_date)
        after_mask = df["date"] > cutoff_ts
        stats["post_delisting_trimmed"] = int(after_mask.sum())
        df = df.loc[~after_mask].reset_index(drop=True)

    # 2. Apply the exact same DQ / OHLC envelope / no-trade pinning rules as the main pipeline
    clean, quar, qcounts = validate_rows(df, start, end, is_index=False)
    stats["quarantined"] = qcounts

    if clean.empty:
        return pd.DataFrame(columns=DELISTED_OUTPUT_COLUMNS), quar, stats

    # 3. Trim trailing all-zero-volume suspension tail strictly after the final active trading session
    active_mask = clean["volume"] > 0
    stats["active_sessions"] = int(active_mask.sum())
    if not active_mask.any():
        stats["trailing_zero_vol_trimmed"] = int(len(clean))
        return pd.DataFrame(columns=DELISTED_OUTPUT_COLUMNS), quar, stats

    last_active_date = clean.loc[active_mask, "date"].max()
    trailing_mask = clean["date"] > last_active_date
    stats["trailing_zero_vol_trimmed"] = int(trailing_mask.sum())
    clean = clean.loc[~trailing_mask].sort_values("date").reset_index(drop=True)

    delist_str = sym.delisting_date or last_active_date.strftime("%Y-%m-%d")
    clean["delisting_date"] = delist_str
    clean["source"] = SOURCE_TAG
    clean = clean[DELISTED_OUTPUT_COLUMNS]

    stats["valid_sessions"] = int(len(clean))
    stats["first_trading_day"] = clean["date"].min().strftime("%Y-%m-%d")
    stats["last_trading_day"] = clean["date"].max().strftime("%Y-%m-%d")
    stats["effective_delisting_date"] = delist_str
    stats["zero_volume_sessions"] = int((clean["volume"] <= 0).sum())
    return clean, quar, stats


def _year_cache_path(bronze_dir: Path, ticker: str, year: int) -> Path:
    return bronze_dir / f"{ticker.upper()}_{year}.json"


def _years_for_symbol(sym: DelistedSymbol, start: datetime, end: datetime) -> List[int]:
    max_yr = end.year
    if sym.delisting_date:
        try:
            max_yr = min(max_yr, int(sym.delisting_date[:4]))
        except ValueError:
            pass
    if max_yr < start.year:
        return []
    return list(range(start.year, max_yr + 1))


def run_delisted_crawl(
    start: datetime = datetime(2020, 1, 1),
    end: datetime = datetime(2026, 12, 11),
    output_path: Path | str = DEFAULT_OUTPUT_PATH,
    bronze_dir: Path | str = DEFAULT_BRONZE_DIR,
    symbols: Optional[Sequence[DelistedSymbol]] = None,
    max_rps: float = 1.0,
    min_active_sessions: int = 60,
    use_cache: bool = False,
    only: Optional[Sequence[str]] = None,
    session: Any = None,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """Crawl (or rebuild from bronze cache) the curated delisted/suspended VN ticker dataset."""
    out_path = Path(output_path)
    b_dir = Path(bronze_dir)
    b_dir.mkdir(parents=True, exist_ok=True)

    catalog = list(symbols if symbols is not None else DELISTED_CATALOG)
    if only:
        wanted = {t.strip().upper() for t in only}
        catalog = [s for s in catalog if s.ticker.upper() in wanted]

    sess = session
    if sess is None and not use_cache:
        sess = requests.Session()
        sess.headers.update({"User-Agent": DEFAULT_USER_AGENT})
    pacer = _Pacer(max_rps=max_rps, monotonic=monotonic, sleep=sleep)

    t0 = monotonic()
    frames: List[pd.DataFrame] = []
    quarantines: List[pd.DataFrame] = []
    per_ticker: Dict[str, Any] = {}
    dropped: Dict[str, str] = {}

    for idx, sym in enumerate(catalog, 1):
        years = _years_for_symbol(sym, start, end)
        all_payloads: List[Dict[str, Any]] = []
        fetch_errors: List[str] = []

        for yr in years:
            cp = _year_cache_path(b_dir, sym.ticker, yr)
            if use_cache and cp.exists():
                cached = json.loads(cp.read_text(encoding="utf-8"))
                pages = cached.get("pages", []) if isinstance(cached, dict) else []
            else:
                if sess is None:
                    pages = []
                else:
                    y0 = max(start, datetime(yr, 1, 1))
                    y1 = min(end, datetime(yr, 12, 31))
                    try:
                        pages = fetch_cafef_year_pages(
                            sym.ticker,
                            y0,
                            y1,
                            session=sess,
                            pacer=pacer,
                            sleep=sleep,
                        )
                    except Exception as exc:  # noqa: BLE001 — keep partial crawl honest
                        pages = []
                        fetch_errors.append(f"{yr}: {type(exc).__name__}")
                cp.write_text(
                    json.dumps(
                        {
                            "symbol": sym.ticker,
                            "year": yr,
                            "source_url": CAFEF_URL,
                            "pages": pages,
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            all_payloads.extend(pages)

        raw_df = parse_cafef_delisted_payloads(all_payloads, sym)
        clean, quar, stats = process_delisted_symbol(sym, raw_df, start, end)
        if fetch_errors:
            stats["fetch_errors"] = fetch_errors
        if not quar.empty:
            quarantines.append(quar)

        if len(clean) == 0 or stats["active_sessions"] < min_active_sessions:
            if stats["raw_rows"] == 0:
                reason = "CafeF returned 0 pre-delisting rows (history absent after delisting/UPCoM migration)"
            elif stats["active_sessions"] == 0:
                reason = (
                    f"CafeF returned {stats['raw_rows']} rows, all zero-volume post-suspension placeholders "
                    "(pre-delisting active trading history absent)"
                )
            else:
                reason = f"only {stats['active_sessions']} active sessions < {min_active_sessions}"
            dropped[sym.ticker] = reason
            stats["dropped"] = reason
            per_ticker[sym.ticker] = stats
            print(f"[{idx:2d}/{len(catalog)}] {sym.ticker:5s} DROPPED: {reason}", flush=True)
            continue

        per_ticker[sym.ticker] = stats
        frames.append(clean)
        print(
            f"[{idx:2d}/{len(catalog)}] {sym.ticker:5s} ({sym.exchange:5s}) "
            f"sessions={len(clean):4d} active={stats['active_sessions']:4d} "
            f"{stats['first_trading_day']}..{stats['last_trading_day']} (delist={stats['effective_delisting_date']})",
            flush=True,
        )

    if not frames:
        raise RuntimeError("Delisted crawl produced no valid symbols; refusing to overwrite dataset.")

    out = pd.concat(frames, ignore_index=True)[DELISTED_OUTPUT_COLUMNS]
    out["volume"] = out["volume"].astype("int64")
    out["value_vnd"] = out["value_vnd"].astype("int64")
    out = out.sort_values(["ticker", "date"]).reset_index(drop=True)
    out["date"] = out["date"].dt.strftime("%Y-%m-%d")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(out_path, index=False, compression={"method": "gzip", "compresslevel": 9, "mtime": 0})

    quar_path = out_path.with_name("delisted_ohlcv_quarantine.csv")
    if quarantines:
        q = pd.concat(quarantines, ignore_index=True)
        q["date"] = pd.to_datetime(q["date"]).dt.strftime("%Y-%m-%d")
        q.to_csv(quar_path, index=False)
    elif quar_path.exists():
        quar_path.unlink()

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": SOURCE_TAG,
        "endpoint": CAFEF_URL,
        "output_path": out_path.resolve().relative_to(_REPO_ROOT).as_posix()
        if out_path.resolve().is_relative_to(_REPO_ROOT)
        else out_path.name,
        "output_bytes": out_path.stat().st_size,
        "requested_range": [start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")],
        "date_range": [str(out["date"].min()), str(out["date"].max())],
        "rows": int(len(out)),
        "symbols_requested": len(catalog),
        "symbols_kept": int(out["ticker"].nunique()),
        "kept_tickers": sorted(out["ticker"].unique().tolist()),
        "kept_by_exchange": out.groupby("exchange")["ticker"].nunique().to_dict(),
        "rows_rejected": int(sum(len(q) for q in quarantines)),
        "dropped_symbols": dropped,
        "crawl_seconds": round(monotonic() - t0, 1),
        "catalog": [asdict(s) for s in catalog],
        "per_ticker": per_ticker,
    }
    audit_path = out_path.with_name("delisted_ohlcv_audit.json")
    audit_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Crawl historical OHLCV for delisted/suspended VN equities from CafeF.")
    parser.add_argument("--start", default="2020-01-01", help="Start date YYYY-MM-DD (default: 2020-01-01)")
    parser.add_argument("--end", default="2026-12-11", help="End date YYYY-MM-DD (default: 2026-12-11)")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH), help="Output gzipped CSV path.")
    parser.add_argument("--bronze-dir", default=str(DEFAULT_BRONZE_DIR), help="Raw JSON cache directory.")
    parser.add_argument("--max-rps", type=float, default=1.0, help="Polite rate limit (capped at 1.0 req/s).")
    parser.add_argument("--min-active-sessions", type=int, default=60, help="Minimum active (volume>0) sessions to keep.")
    parser.add_argument("--use-cache", action="store_true", help="Rebuild from data/bronze_ohlcv/delisted without network.")
    parser.add_argument("--only", nargs="*", default=None, help="Restrict to specific ticker(s).")
    args = parser.parse_args(argv)

    summary = run_delisted_crawl(
        start=datetime.strptime(args.start, "%Y-%m-%d"),
        end=datetime.strptime(args.end, "%Y-%m-%d"),
        output_path=Path(args.output),
        bronze_dir=Path(args.bronze_dir),
        max_rps=args.max_rps,
        min_active_sessions=args.min_active_sessions,
        use_cache=args.use_cache,
        only=args.only,
    )
    brief = {k: v for k, v in summary.items() if k not in ("per_ticker", "catalog")}
    print(json.dumps(brief, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
