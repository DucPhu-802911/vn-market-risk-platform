"""TDD tests for Step 4: Broker Margin Debt ingestion (`ingestion/broker_margin_debt.py`) and UI panel."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Dict, List

import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class _FakeResp:
    def __init__(self, status_code: int, payload: Dict[str, Any]) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> Dict[str, Any]:
        return self._payload


class _FakeSession:
    def __init__(self, routes: Dict[str, _FakeResp]) -> None:
        self.routes = routes
        self.calls: List[Dict[str, Any]] = []

    def get(self, url: str, **kw: Any) -> _FakeResp:
        self.calls.append({"url": url, "headers": kw.get("headers", {})})
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return _FakeResp(404, {"status": 404})


def test_verify_bss215_metric_checks_dictionary_and_rejects_mismatch() -> None:
    from ingestion.broker_margin_debt import verify_bss215_metric

    ok_sess = _FakeSession(
        {
            "/metrics": _FakeResp(
                200,
                {
                    "data": {
                        "BALANCE_SHEET": [
                            {"field": "bss215", "titleEn": "Loans", "titleVi": "Các khoản cho vay"},
                        ]
                    }
                },
            )
        }
    )
    meta = verify_bss215_metric("SSI", session=ok_sess)
    assert meta["field"] == "bss215"
    assert "loan" in meta["titleEn"].lower()
    assert "User-Agent" in ok_sess.calls[0]["headers"]

    bad_sess = _FakeSession(
        {
            "/metrics": _FakeResp(
                200,
                {
                    "data": {
                        "BALANCE_SHEET": [
                            {"field": "bss215", "titleEn": "Cash and equivalents", "titleVi": "Tiền mặt"},
                        ]
                    }
                },
            )
        }
    )
    with pytest.raises(RuntimeError, match="bss215"):
        verify_bss215_metric("SSI", session=bad_sess)


def test_fetch_broker_margin_debt_rate_limit_schema_and_sanity_checks(tmp_path: Path) -> None:
    from ingestion.broker_margin_debt import METRIC_LABEL, fetch_broker_margin_debt, load_broker_margin_summary

    assert METRIC_LABEL == "Loans (margin + advances)"

    sess = _FakeSession(
        {
            "/metrics": _FakeResp(
                200,
                {
                    "data": {
                        "BALANCE_SHEET": [
                            {"field": "bss215", "titleEn": "Loans", "titleVi": "Các khoản cho vay"},
                        ]
                    }
                },
            ),
            "/SSI/financial-statement?section=BALANCE_SHEET": _FakeResp(
                200,
                {
                    "data": {
                        "quarters": [
                            {"yearReport": 2025, "lengthReport": 3, "bss215": 18_000_000_000_000.0, "bsa53": 60_000_000_000_000.0},
                            {"yearReport": 2025, "lengthReport": 4, "bss215": 20_000_000_000_000.0, "bsa53": 65_000_000_000_000.0},
                            # Corrupt row: loans > total assets -> must be dropped by sanity check
                            {"yearReport": 2025, "lengthReport": 2, "bss215": 99_000_000_000_000.0, "bsa53": 10_000_000_000_000.0},
                        ]
                    }
                },
            ),
            "/HCM/financial-statement?section=BALANCE_SHEET": _FakeResp(
                200,
                {
                    "data": {
                        "quarters": [
                            {"yearReport": 2025, "lengthReport": 3, "bss215": 12_000_000_000_000.0, "bsa53": 30_000_000_000_000.0},
                            {"yearReport": 2025, "lengthReport": 4, "bss215": 14_000_000_000_000.0, "bsa53": 35_000_000_000_000.0},
                        ]
                    }
                },
            ),
        }
    )

    sleeps: List[float] = []
    clock = {"t": 100.0}

    def fake_mono() -> float:
        return clock["t"]

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        clock["t"] += sec

    out_csv = tmp_path / "broker_margin_debt.csv"
    report = fetch_broker_margin_debt(
        tickers=["SSI", "HCM"],
        output_path=out_csv,
        max_rps=1.0,
        session=sess,
        monotonic=fake_mono,
        sleep=fake_sleep,
    )
    assert out_csv.exists()
    df = pd.read_csv(out_csv)
    assert list(df.columns) == ["quarter", "ticker", "loans_vnd", "source_url", "fetched_at"]
    assert len(df) == 4  # corrupt 2025Q2 row dropped
    assert report["dropped_sanity"] >= 1
    # Rate limiter enforced <= 1 req/s across 3 HTTP calls (1 metrics + 2 brokers) -> >= 2 sleeps of ~1.0s
    assert len(sleeps) >= 2 and all(s >= 0.99 for s in sleeps)

    summary = load_broker_margin_summary(out_csv)
    assert summary is not None
    assert summary["metric_label"] == "Loans (margin + advances)"
    assert summary["latest_quarter"] == "2025Q4"
    assert summary["by_quarter"][-1]["total_loans_bn_vnd"] == pytest.approx(34_000.0, rel=1e-4)
    assert summary["per_broker_latest"][0]["ticker"] == "SSI"


def test_real_broker_margin_csv_and_panel_exist() -> None:
    csv_path = REPO_ROOT / "data" / "broker_margin_debt.csv"
    assert csv_path.exists(), "Expected real fetched data/broker_margin_debt.csv"
    df = pd.read_csv(csv_path)
    assert list(df.columns) == ["quarter", "ticker", "loans_vnd", "source_url", "fetched_at"]
    assert len(df) >= 50
    assert df["ticker"].nunique() >= 8
    assert (df["loans_vnd"] >= 0).all()
    assert df["loans_vnd"].max() >= 1e12  # top VN brokers have >1 trillion VND in loans

    panel = REPO_ROOT / "web" / "src" / "components" / "BrokerMarginPanel.tsx"
    assert panel.exists()
    src = panel.read_text(encoding="utf-8")
    assert "Loans are margin loans plus advances" in src
    assert "brokers reported" in src


def test_partial_quarter_qoq_uses_matched_brokers_and_exposes_reported_label(tmp_path: Path) -> None:
    """Bug 7: incomplete earnings-season quarter (8/16 brokers) must compute QoQ on matched brokers, not all 16."""
    from ingestion.broker_margin_debt import CSV_COLUMNS, load_broker_margin_summary

    brokers = [f"BRK{i:02d}" for i in range(1, 17)]
    rows = []
    # 2026Q3: all 16 brokers report; first 8 have 10T each, last 8 have 15T each (total 200T)
    for idx, tk in enumerate(brokers):
        loans_q3 = 10_000_000_000_000.0 if idx < 8 else 15_000_000_000_000.0
        rows.append(["2026Q3", tk, loans_q3, f"https://example.test/{tk}", "2026-12-11T00:00:00Z"])
    # 2026Q4 (partial): only the first 8 brokers have filed, each growing +5% QoQ (10.5T each -> 84T total)
    for tk in brokers[:8]:
        rows.append(["2026Q4", tk, 10_500_000_000_000.0, f"https://example.test/{tk}", "2026-12-11T00:00:00Z"])

    csv_path = tmp_path / "partial_brokers.csv"
    pd.DataFrame(rows, columns=CSV_COLUMNS).to_csv(csv_path, index=False)

    summary = load_broker_margin_summary(csv_path)
    assert summary is not None
    assert summary["latest_quarter"] == "2026Q4"
    assert summary["broker_count"] == 16
    assert summary["latest_broker_count"] == 8
    assert summary["reported_label"] == "8/16 brokers reported"
    assert summary["latest_is_partial"] is True

    q4 = summary["by_quarter"][-1]
    assert q4["quarter"] == "2026Q4"
    assert q4["broker_count"] == 8
    assert q4["total_brokers"] == 16
    assert q4["matched_broker_count"] == 8
    assert q4["is_partial"] is True
    # Matched QoQ is +5.0% (84T vs 80T), NOT -58.0% (84T vs 200T)
    assert q4["qoq_change_pct"] == pytest.approx(5.0, abs=0.05)
