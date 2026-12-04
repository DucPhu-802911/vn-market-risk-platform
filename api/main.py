"""FastAPI service exposing `/api/bundle`, live `/api/stress-test` (all 2,000 accounts), and `/api/health`."""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from risk.config import load_risk_config
from risk.loan_book import generate_synthetic_loan_book
from risk.stress_test import run_custom_stress_test

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_PATH = PROJECT_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"
WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"

app = FastAPI(
    title="VN Market Risk Platform API",
    version="1.0.0",
    description="Quantitative Margin Risk Monitor, Stress Test Simulator, and Morning Brief API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class StressTestRequest(BaseModel):
    shock_pct: float = Field(-15.0, ge=-80.0, le=0.0, description="Equity collateral shock in percent (negative).")
    floor_lock_days: int = Field(0, ge=0, le=10, description="Consecutive floor-lock sessions.")
    target_sector: str = Field("ALL", description="'ALL' or comma-separated ICB sectors.")
    call_ltv: float = Field(0.70, gt=0.10, lt=1.0, description="Margin call LTV threshold (0.0-1.0).")
    force_sell_ltv: float = Field(0.85, gt=0.20, le=1.0, description="Force-sell LTV threshold (0.0-1.0).")


@lru_cache(maxsize=1)
def _load_bundle() -> Dict[str, Any]:
    if not BUNDLE_PATH.exists():
        raise FileNotFoundError(
            f"Dashboard bundle not found at {BUNDLE_PATH}. Run `python scripts/build_dashboard_data.py` first."
        )
    return json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_full_loan_book() -> List[Dict[str, Any]]:
    bundle = _load_bundle()
    risk_cfg = load_risk_config()
    loan_book = generate_synthetic_loan_book(bundle["scorecard"], risk_cfg=risk_cfg)
    return loan_book["accounts"]


@app.get("/api/health")
def health() -> Dict[str, Any]:
    """Service liveness and data freshness probe."""
    exists = BUNDLE_PATH.exists()
    as_of = _load_bundle()["meta"]["as_of_date"] if exists else None
    return {
        "status": "ok" if exists else "degraded",
        "bundle_ready": exists,
        "as_of_date": as_of,
        "accounts_loaded": len(_load_full_loan_book()) if exists else 0,
    }


@app.get("/api/bundle")
def get_bundle() -> Dict[str, Any]:
    """Serve the full pre-computed dashboard bundle JSON."""
    try:
        return _load_bundle()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/stress-test")
def run_stress_test_endpoint(req: StressTestRequest) -> Dict[str, Any]:
    """Run a live parameterized margin stress test over all 2,000 synthetic brokerage accounts."""
    if req.force_sell_ltv <= req.call_ltv:
        raise HTTPException(status_code=422, detail="force_sell_ltv must be strictly greater than call_ltv.")
    try:
        accounts = _load_full_loan_book()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    risk_cfg = load_risk_config()
    hnx_band = float(risk_cfg.get("price_bands", {}).get("HNX", 0.10))

    return run_custom_stress_test(
        accounts=accounts,
        shock_pct=req.shock_pct,
        floor_lock_days=req.floor_lock_days,
        target_sector=req.target_sector,
        call_ltv=req.call_ltv,
        force_sell_ltv=req.force_sell_ltv,
        scenario_id="live_api_custom",
        name=f"Live Shock {req.shock_pct:.1f}% ({req.target_sector})",
        description="Live parameterized margin stress simulation executed over all 2,000 synthetic accounts.",
        hnx_band=hnx_band,
    )


if WEB_DIST_DIR.exists():
    assets_dir = WEB_DIST_DIR / "assets"
    data_dir = WEB_DIST_DIR / "data"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
    if data_dir.exists():
        app.mount("/data", StaticFiles(directory=str(data_dir)), name="data")

    @app.get("/", include_in_schema=False)
    def serve_spa_root() -> FileResponse:
        return FileResponse(str(WEB_DIST_DIR / "index.html"))
