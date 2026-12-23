"""Server-side contract behind the STRS dual engine (`web/src/utils/apiEngine.ts`).

The browser treats the backend as live only when `/api/health` returns JSON with `status == "ok"`
and `accounts_loaded > 0`; it then POSTs `/api/stress-test` with LTVs as fractions. On a pure Static
Site the same path is rewritten to `index.html` (text/html), which must select the client engine.
"""
from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import api.main as api_main  # noqa: E402

from risk.config import load_risk_config  # noqa: E402

client = TestClient(api_main.app)
BOOK_SIZE = int(load_risk_config()["stress_test"]["num_accounts"])  # 5,000 (config-driven, never hardcoded)


def test_health_is_json_with_full_book() -> None:
    res = client.get("/api/health")
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")
    body = res.json()
    assert BOOK_SIZE == 5000
    assert body["status"] == "ok" and body["accounts_loaded"] == BOOK_SIZE


def test_stress_payload_matches_frontend_contract() -> None:
    payload = {"shock_pct": -20, "floor_lock_days": 2, "target_sector": "ALL", "call_ltv": 0.70, "force_sell_ltv": 0.85}
    res = client.post("/api/stress-test", json=payload)
    assert res.status_code == 200, res.text
    body = res.json()
    for key in ("accounts_called", "accounts_force_sell", "shortfall_bn_vnd", "locked_collateral_bn_vnd"):
        assert isinstance(body[key], (int, float)), key
    assert 0 < body["stressed_avg_ltv_pct"] < 999
    assert body["accounts_force_sell"] <= body["accounts_called"] <= BOOK_SIZE
    for row in body["top_impacted_tickers"]:
        assert set(row) == {"ticker", "loan_exposure_bn_vnd", "shortfall_bn_vnd", "accounts_hit"}


def test_deeper_shock_never_reduces_calls() -> None:
    def calls(shock: float) -> int:
        return client.post("/api/stress-test", json={"shock_pct": shock}).json()["accounts_called"]

    assert calls(-5) <= calls(-15) <= calls(-30)


def test_api_replays_2022_preset_exactly() -> None:
    """Clicking the 2022-2023 card must reproduce its full-book numbers (per-ticker shocks, exchange bands)."""
    import json

    bundle = json.loads((REPO_ROOT / "web" / "public" / "data" / "dashboard_bundle.json").read_text(encoding="utf-8"))
    sc = next(s for s in bundle["stress_test"]["scenarios"] if s["id"].startswith("vn_crash_2022"))
    assert sc["ticker_shocks_pct"] and all(-80 <= v <= 0 for v in sc["ticker_shocks_pct"].values())
    summary = bundle["stress_test"]["book_summary"]
    res = client.post(
        "/api/stress-test",
        json={
            "shock_pct": sc["shock_pct"],
            "floor_lock_days": sc["floor_lock_days"],
            "target_sector": sc["target_sector"],
            "call_ltv": summary["call_threshold_ltv_pct"] / 100,
            "force_sell_ltv": summary["force_sell_threshold_ltv_pct"] / 100,
            "ticker_shocks_pct": sc["ticker_shocks_pct"],
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    for key in ("accounts_called", "accounts_force_sell", "shortfall_bn_vnd", "locked_collateral_bn_vnd"):
        assert body[key] == sc[key], key
    bad = client.post("/api/stress-test", json={"ticker_shocks_pct": {"SHS": 5.0}})
    assert bad.status_code == 422


def test_runtime_manifest_gates_same_origin_probe() -> None:
    """Static build says no same-origin API; FastAPI overrides the same path with true."""
    import json

    static = json.loads((REPO_ROOT / "web" / "public" / "api-runtime.json").read_text(encoding="utf-8"))
    assert static["same_origin_api"] is False
    res = client.get("/api-runtime.json")
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")
    assert res.json() == {"same_origin_api": True}
    src = (REPO_ROOT / "web" / "src" / "utils" / "apiEngine.ts").read_text(encoding="utf-8")
    assert "api-runtime.json" in src and "same_origin_api === true" in src


def test_frontend_probe_rejects_html_fallback() -> None:
    src = (REPO_ROOT / "web" / "src" / "utils" / "apiEngine.ts").read_text(encoding="utf-8")
    assert "application/json" in src and "HEALTH_TIMEOUT_MS = 1500" in src
    assert "console." not in src  # silent fallback: zero console noise on the static site
    view = (REPO_ROOT / "web" / "src" / "views" / "StressTestView.tsx").read_text(encoding="utf-8")
    assert "'Live API'" in view  # the top bar names the engine that produced the result
    impact = (REPO_ROOT / "web" / "src" / "views" / "stress" / "ImpactPanel.tsx").read_text(encoding="utf-8")
    assert "Estimated in the browser from" in impact
