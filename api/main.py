"""FastAPI service exposing `/api/bundle`, live `/api/stress-test` (all 2,000 accounts), and `/api/health`.

When `web/dist` exists (e.g. after `npm run build`), the same process also serves the Koyfin SPA:
hashed `/assets/*`, `/data/*`, root-level static files, and an `index.html` fallback for client routes.
"""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:  # `uvicorn api.main:app` from any CWD
    sys.path.insert(0, str(PROJECT_ROOT))

from risk.config import load_risk_config  # noqa: E402
from risk.loan_book import generate_synthetic_loan_book  # noqa: E402
from risk.stress_test import run_custom_stress_test  # noqa: E402

BUNDLE_PATH = PROJECT_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"
WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"

app = FastAPI(
    title="VN Market Risk Platform API",
    version="1.0.0",
    description="Quantitative Margin Risk Monitor, Stress Test Simulator, and Morning Brief API.",
)

_cors_origins = [o.strip() for o in os.getenv("CORS_ALLOW_ORIGINS", "*").split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    # Wildcard origins + credentials is invalid per the CORS spec; the API is cookie-less anyway.
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class StressTestRequest(BaseModel):
    shock_pct: float = Field(-15.0, ge=-80.0, le=0.0, description="Equity collateral shock in percent (negative).")
    floor_lock_days: int = Field(0, ge=0, le=10, description="Consecutive floor-lock sessions.")
    target_sector: str = Field("ALL", description="'ALL' or comma-separated ICB sectors.")
    call_ltv: float = Field(0.70, gt=0.10, lt=1.0, description="Margin call LTV threshold (0.0-1.0).")
    force_sell_ltv: float = Field(0.85, gt=0.20, le=1.0, description="Force-sell LTV threshold (0.0-1.0).")
    ticker_shocks_pct: Optional[Dict[str, float]] = Field(
        None,
        description="Optional per-ticker shock overrides in percent (e.g. the 2022 crash replay); "
        "tickers not listed fall back to shock_pct.",
    )

    @field_validator("ticker_shocks_pct")
    @classmethod
    def _shocks_in_range(cls, v: Optional[Dict[str, float]]) -> Optional[Dict[str, float]]:
        if v is None:
            return v
        if len(v) > 500:
            raise ValueError("ticker_shocks_pct supports at most 500 tickers.")
        for tk, shock in v.items():
            if not -80.0 <= float(shock) <= 0.0:
                raise ValueError(f"ticker_shocks_pct[{tk}] must be within [-80, 0].")
        return v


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
    """Service liveness and data freshness probe (always HTTP 200 so Render keeps the instance up)."""
    try:
        bundle = _load_bundle()
        return {
            "status": "ok",
            "bundle_ready": True,
            "as_of_date": bundle.get("meta", {}).get("as_of_date"),
            "data_mode": bundle.get("meta", {}).get("data_mode"),
            "accounts_loaded": len(_load_full_loan_book()),
            "spa_ready": (WEB_DIST_DIR / "index.html").exists(),
        }
    except Exception as exc:  # noqa: BLE001 — missing/corrupt bundle must not crash the probe
        return {
            "status": "degraded",
            "bundle_ready": False,
            "as_of_date": None,
            "accounts_loaded": 0,
            "spa_ready": (WEB_DIST_DIR / "index.html").exists(),
            "error": str(exc)[:300],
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
        ticker_shocks_pct=req.ticker_shocks_pct,
        scenario_id="live_api_custom",
        name=f"Live Shock {req.shock_pct:.1f}% ({req.target_sector})",
        description="Live parameterized margin stress simulation executed over all 2,000 synthetic accounts.",
        hnx_band=hnx_band,
    )


@app.get("/api-runtime.json", include_in_schema=False)
def api_runtime_manifest() -> JSONResponse:
    """Overrides the static `web/public/api-runtime.json` (same_origin_api=false) when FastAPI hosts the SPA.

    The browser only probes `/api/health` when this says true, so static hosts never log a 404.
    Registered before `_mount_spa`, so it wins over the dist file served by the catch-all route.
    """
    return JSONResponse(
        content={"same_origin_api": True},
        headers={"Cache-Control": "no-store"},
    )


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def api_not_found(rest: str) -> JSONResponse:
    """Unknown API paths return JSON 404 instead of falling through to the SPA's index.html."""
    return JSONResponse(status_code=404, content={"detail": f"Unknown API route: /api/{rest}"})


def _mount_spa(application: FastAPI, dist_dir: Path) -> None:
    """Serve the built SPA: hashed assets, /data bundle, root static files, and index.html fallback."""
    index_html = dist_dir / "index.html"
    if not index_html.exists():
        return
    dist_root = dist_dir.resolve()
    for sub in ("assets", "data"):
        if (dist_dir / sub).is_dir():
            application.mount(f"/{sub}", StaticFiles(directory=str(dist_dir / sub)), name=f"spa-{sub}")

    @application.get("/", include_in_schema=False)
    def serve_spa_root() -> FileResponse:
        return FileResponse(str(index_html), headers={"Cache-Control": "no-cache"})

    @application.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str) -> FileResponse:
        candidate = (dist_dir / full_path).resolve()
        # Real file inside dist (favicon, robots.txt, ...) -> serve it; path traversal is rejected.
        if candidate.is_file() and dist_root in candidate.parents:
            return FileResponse(str(candidate))
        # Missing file with an extension (e.g. stale /assets/old.js) -> genuine 404, not HTML.
        if Path(full_path).suffix:
            raise HTTPException(status_code=404, detail="Not Found")
        # Client-side route (/risk, /scorecard/BVS, ...) -> SPA shell.
        return FileResponse(str(index_html), headers={"Cache-Control": "no-cache"})


_mount_spa(app, WEB_DIST_DIR)
