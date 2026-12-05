"""Sync Gold Margin Risk Scorecard & Alerts from `dashboard_bundle.json` to Supabase (PostgREST upsert).

Credentials (first match wins):
1. Environment variables ``SUPABASE_URL`` + ``SUPABASE_SERVICE_ROLE_KEY``.
2. Databricks secret scope (``--secret-scope``, default ``vnmarket``) keys ``supabase_url`` and
   ``supabase_service_role_key`` — read via ``dbutils`` when running as a Databricks job task.

When no credentials are configured the task logs ``SKIPPED`` and exits 0, so the daily Databricks
DAG stays green for users who have not set up Supabase. Pass ``--require-credentials`` to fail instead.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

import requests

try:
    _SCRIPT = Path(__file__).resolve()
except NameError:  # Databricks Serverless spark_python_task exec()s the file without defining __file__
    _SCRIPT = Path(sys._getframe(0).f_code.co_filename).resolve()
REPO_ROOT = _SCRIPT.parent.parent
DEFAULT_BUNDLE = REPO_ROOT / "web" / "public" / "data" / "dashboard_bundle.json"
EXCLUDED_SCORECARD_KEYS = {"reasons", "pct_ranks"}


def _json_safe(value: Any) -> Any:
    """Recursively replace NaN/Inf with None (PostgREST rejects non-standard JSON tokens)."""
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    return value


def resolve_bundle_path(bundle_path: Path | str) -> Path:
    """Resolve relative bundle paths against CWD first, then the repo root (Databricks job CWD varies)."""
    p = Path(bundle_path)
    if p.is_absolute() or p.exists():
        return p
    return REPO_ROOT / p


def _dbutils_secret(scope: str, key: str) -> str:
    try:
        from databricks.sdk.runtime import dbutils  # type: ignore[import-not-found]

        return str(dbutils.secrets.get(scope=scope, key=key)).strip()
    except Exception:  # noqa: BLE001 — not on Databricks, scope/key missing, or sdk not installed
        return ""


def resolve_credentials(secret_scope: Optional[str] = "vnmarket") -> Tuple[str, str]:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if (not url or not key) and secret_scope:
        url = url or _dbutils_secret(secret_scope, "supabase_url")
        key = key or _dbutils_secret(secret_scope, "supabase_service_role_key")
    return url.rstrip("/"), key


def build_sync_payload(payload: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    as_of_date = payload["meta"]["as_of_date"]
    scorecard_rows = [
        _json_safe({"as_of_date": as_of_date, **{k: v for k, v in row.items() if k not in EXCLUDED_SCORECARD_KEYS}})
        for row in payload.get("scorecard", [])
    ]
    alert_rows = [_json_safe(dict(a)) for a in payload.get("alerts", [])]
    return as_of_date, scorecard_rows, alert_rows


def sync_bundle_to_supabase(
    bundle_path: Path | str = DEFAULT_BUNDLE,
    dry_run: bool = False,
    secret_scope: Optional[str] = "vnmarket",
    require_credentials: bool = False,
) -> Dict[str, Any]:
    """Upsert latest Gold scorecard & alerts from `dashboard_bundle.json` to Supabase PostgREST."""
    bundle_file = resolve_bundle_path(bundle_path)
    payload = json.loads(bundle_file.read_text(encoding="utf-8"))
    as_of_date, scorecard_rows, alert_rows = build_sync_payload(payload)
    summary = {"as_of_date": as_of_date, "scorecard_rows": len(scorecard_rows), "alert_rows": len(alert_rows)}

    if dry_run:
        return {"status": "DRY_RUN", **summary}

    supabase_url, service_key = resolve_credentials(secret_scope)
    if not supabase_url or not service_key:
        if require_credentials:
            raise EnvironmentError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for live sync.")
        return {"status": "SKIPPED", "reason": "Supabase credentials not configured", **summary}

    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    r1 = requests.post(f"{supabase_url}/rest/v1/margin_risk_scorecard", headers=headers, json=scorecard_rows, timeout=30)
    r1.raise_for_status()
    if alert_rows:
        r2 = requests.post(f"{supabase_url}/rest/v1/margin_risk_alerts", headers=headers, json=alert_rows, timeout=30)
        r2.raise_for_status()
    return {"status": "SUCCESS", **summary}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync Gold outputs to Supabase")
    parser.add_argument("--bundle", default=str(DEFAULT_BUNDLE))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--secret-scope", default="vnmarket")
    parser.add_argument("--require-credentials", action="store_true")
    args = parser.parse_args()
    result = sync_bundle_to_supabase(
        args.bundle,
        dry_run=args.dry_run,
        secret_scope=args.secret_scope,
        require_credentials=args.require_credentials,
    )
    print(result)
    sys.exit(0)
