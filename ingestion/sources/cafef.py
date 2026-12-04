"""CafeF EOD OHLCV fetcher with exponential backoff retry and zero bfill leakage."""
from __future__ import annotations

from datetime import datetime
import time
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import requests


class CafeFSource:
    """Primary Vietnam equity EOD price & volume source via CafeF AJAX JSON API."""

    BASE_URL = "https://cafef.vn/du-lieu/Ajax/PageNew/DataHistory/PriceHistory.ashx"

    def __init__(
        self,
        timeout_s: float = 20.0,
        max_retries: int = 3,
        backoff_base_s: float = 1.5,
        page_delay_s: float = 0.25,
        page_size: int = 400,
    ) -> None:
        self.page_size = page_size
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_base_s = backoff_base_s
        self.page_delay_s = page_delay_s
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "vn-market-risk-platform/1.0"})

    def _request_page(self, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for attempt in range(self.max_retries):
            try:
                resp = self.session.get(self.BASE_URL, params=params, timeout=self.timeout_s)
                resp.raise_for_status()
                return resp.json()
            except (requests.RequestException, ValueError):
                if attempt == self.max_retries - 1:
                    return None
                time.sleep(self.backoff_base_s * (2 ** attempt))
        return None

    def fetch_ohlcv(
        self,
        symbol: str,
        start_date: datetime,
        end_date: datetime,
    ) -> pd.DataFrame:
        """Fetch raw daily OHLCV + matched value from CafeF for `symbol`."""
        all_rows: List[Dict[str, Any]] = []
        page = 1
        total_pages = 1

        while page <= total_pages:
            params = {
                "Symbol": symbol,
                # CafeF expects MM/dd/yyyy; ISO dates are silently ignored (returns the latest ~1Y).
                "StartDate": start_date.strftime("%m/%d/%Y"),
                "EndDate": end_date.strftime("%m/%d/%Y"),
                "PageIndex": page,
                "PageSize": self.page_size,
            }
            payload = self._request_page(params)
            if not payload or not payload.get("Success", False):
                break

            records = payload.get("Data", {}).get("Data", [])
            if not records:
                break

            if page == 1:
                total_count = int(payload.get("Data", {}).get("TotalCount", 0))
                if total_count <= 0:
                    break
                total_pages = -(-total_count // len(records))

            all_rows.extend(records)
            page += 1
            time.sleep(self.page_delay_s)

        if not all_rows:
            return pd.DataFrame(
                columns=["date", "ticker", "open", "high", "low", "close", "raw_close", "volume", "value_vnd", "source"]
            )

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

        raw["date"] = pd.to_datetime(raw["Ngay"], format="%d/%m/%Y", errors="coerce")
        raw = raw.dropna(subset=["date"]).sort_values("date").drop_duplicates(subset=["date"], keep="last")

        # Valid positive close required for adjustment ratio (invalid rows excluded/quarantined downstream)
        valid_mask = (raw["GiaDongCua"] > 0) & (raw["GiaDieuChinh"] > 0)
        ratio = np.where(valid_mask, raw["GiaDieuChinh"] / raw["GiaDongCua"], np.nan)

        out = pd.DataFrame(
            {
                "date": raw["date"],
                "ticker": symbol.upper(),
                "open": raw["GiaMoCua"] * ratio,
                "high": raw["GiaCaoNhat"] * ratio,
                "low": raw["GiaThapNhat"] * ratio,
                "close": raw["GiaDieuChinh"],
                "raw_close": raw["GiaDongCua"],
                "volume": raw["KhoiLuongKhopLenh"].fillna(0.0),
                # CafeF quotes matched value in billions of VND (e.g. 8.37 = 8.37bn VND).
                "value_vnd": raw["GiaTriKhopLenh"].fillna(0.0) * 1e9,
                "source": "cafef",
            }
        )
        return out.sort_values("date").reset_index(drop=True)
