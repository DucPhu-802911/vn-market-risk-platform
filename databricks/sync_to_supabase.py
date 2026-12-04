"""Sync Gold Margin Risk Scorecard & Alerts from Databricks/local outputs to Supabase REST API."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Dict, List

import requests


def sync_bundle_to_supabase(
    bundle_path: Path | str = "web/public/data/dashboard_bundle.json",
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Upsert latest Gold scorecard & alerts from `dashboard_bundle.json` to Supabase PostgREST."""
    bundle_file = Path(bundle_path)
    payload = json.loads(bundle_file.read_text(encoding="utf-8"))
    as_of_date = payload["meta"]["as_of_date"]

    scorecard_rows: List[Dict[str, Any]] = [
        {"as_of_date": as_of_date, **{k: v for k, v in row.items() if k not in {"reasons", "pct_ranks"}}}
        for row in payload.get("scorecard", [])
    ]
    alert_rows: List[Dict[str, Any]] = payload.get("alerts", [])

    if dry_run:
        return {
            "status": "DRY_RUN",
            "as_of_date": as_of_date,
            "scorecard_rows": len(scorecard_rows),
            "alert_rows": len(alert_rows),
        }

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not supabase_url or not service_key:
        raise EnvironmentError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for live sync.")

    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates",
    }

    r1 = requests.post(
        f"{supabase_url}/rest/v1/margin_risk_scorecard",
        headers=headers,
        json=scorecard_rows,
        timeout=20,
    )
    r1.raise_for_status()

    if alert_rows:
        r2 = requests.post(
            f"{supabase_url}/rest/v1/margin_risk_alerts",
            headers=headers,
            json=alert_rows,
            timeout=20,
        )
        r2.raise_for_status()

    return {
        "status": "SUCCESS",
        "as_of_date": as_of_date,
        "scorecard_rows": len(scorecard_rows),
        "alert_rows": len(alert_rows),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync Gold outputs to Supabase")
    parser.add_argument("--bundle", default="web/public/data/dashboard_bundle.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(sync_bundle_to_supabase(args.bundle, dry_run=args.dry_run))
