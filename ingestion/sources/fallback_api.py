"""Secondary Vietnam equity EOD OHLCV adapter (VNDirect dchart fallback API)."""
from __future__ import annotations

from datetime import datetime
import time
from typing import Optional

import pandas as pd
import requests


class FallbackAPISource:
    """Secondary EOD OHLCV source (VNDirect dchart public bar endpoint) with exponential backoff."""

    BASE_URL = "https://dchart-api.vndirect.com.vn/dchart/history"

    def __init__(
        self,
        timeout_s: float = 20.0,
        max_retries: int = 3,
        backoff_base_s: float = 1.5,
    ) -> None:
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_base_s = backoff_base_s
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "vn-market-risk-platform/1.0"})

    def fetch_ohlcv(
        self,
        symbol: str,
        start_date: datetime,
        end_date: datetime,
    ) -> pd.DataFrame:
        """Fetch daily OHLCV bars from VNDirect dchart endpoint."""
        params = {
            "resolution": "D",
            "symbol": symbol.upper(),
            "from": int(start_date.timestamp()),
            "to": int(end_date.timestamp()),
        }

        payload: Optional[dict] = None
        for attempt in range(self.max_retries):
            try:
                resp = self.session.get(self.BASE_URL, params=params, timeout=self.timeout_s)
                resp.raise_for_status()
                payload = resp.json()
                break
            except (requests.RequestException, ValueError):
                if attempt == self.max_retries - 1:
                    return pd.DataFrame(
                        columns=["date", "ticker", "open", "high", "low", "close", "raw_close", "volume", "value_vnd", "source"]
                    )
                time.sleep(self.backoff_base_s * (2 ** attempt))

        if not payload or payload.get("s") != "ok" or not payload.get("t"):
            return pd.DataFrame(
                columns=["date", "ticker", "open", "high", "low", "close", "raw_close", "volume", "value_vnd", "source"]
            )

        # dchart bars are UTC midnight epochs; wrap lists in Series (to_numeric(list) -> ndarray, no fillna).
        dates = pd.to_datetime(pd.Series(payload["t"]), unit="s").dt.normalize()
        closes = pd.to_numeric(pd.Series(payload["c"]), errors="coerce")
        vols = pd.to_numeric(pd.Series(payload["v"]), errors="coerce").fillna(0.0)

        out = pd.DataFrame(
            {
                "date": dates,
                "ticker": symbol.upper(),
                "open": pd.to_numeric(pd.Series(payload["o"]), errors="coerce"),
                "high": pd.to_numeric(pd.Series(payload["h"]), errors="coerce"),
                "low": pd.to_numeric(pd.Series(payload["l"]), errors="coerce"),
                "close": closes,
                "raw_close": closes,
                "volume": vols,
                "value_vnd": closes * vols * 1000.0,
                "source": "vndirect_fallback",
            }
        )
        return out.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)


class EntradeIndexSource:
    """Index closes from DNSE Entrade: the third opinion when CafeF and VNDirect disagree."""

    BASE_URL = "https://services.entrade.com.vn/chart-api/v2/ohlcs/index"

    def __init__(self, timeout_s: float = 20.0) -> None:
        self.timeout_s = timeout_s
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "vn-market-risk-platform/1.0"})

    def fetch_closes(self, symbol: str, start_date: datetime, end_date: datetime) -> pd.Series:
        """Daily closes indexed by date; empty when the source is unreachable."""
        params = {
            "resolution": "1D",
            "symbol": symbol.upper(),
            "from": int(start_date.timestamp()),
            "to": int(end_date.timestamp()) + 2 * 86400,
        }
        try:
            resp = self.session.get(self.BASE_URL, params=params, timeout=self.timeout_s)
            resp.raise_for_status()
            payload = resp.json()
            days = pd.to_datetime(pd.Series(payload["t"], dtype="int64"), unit="s").dt.normalize()
            closes = pd.Series(pd.to_numeric(pd.Series(payload["c"]), errors="coerce").to_numpy(), index=days)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            return pd.Series(dtype=float)
        return closes[~closes.index.duplicated(keep="last")]
