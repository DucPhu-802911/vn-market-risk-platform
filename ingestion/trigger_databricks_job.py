"""Trigger the Databricks Medallion job via REST (`POST /api/2.1/jobs/run-now`), optionally waiting for it.

Environment: ``DATABRICKS_HOST``, ``DATABRICKS_TOKEN``, ``DATABRICKS_JOB_ID`` (or ``--job-id``).
Pure ``requests`` — no databricks-sdk/CLI needed in GitHub Actions.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Dict, Optional

import requests

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from ingestion.upload_to_volume import normalize_host  # noqa: E402

TERMINAL_LIFECYCLE_STATES = {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}


def run_job_now(host: str, token: str, job_id: int, session: Optional[requests.Session] = None) -> Dict[str, Any]:
    http = session or requests.Session()
    resp = http.post(
        f"{normalize_host(host)}/api/2.1/jobs/run-now",
        headers={"Authorization": f"Bearer {token}"},
        json={"job_id": int(job_id)},
        timeout=30,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"jobs/run-now failed: HTTP {resp.status_code} {resp.text[:300]}")
    return resp.json()


def wait_for_run(
    host: str,
    token: str,
    run_id: int,
    timeout_s: float = 1800.0,
    poll_s: float = 20.0,
    session: Optional[requests.Session] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """Poll `/api/2.1/jobs/runs/get` until the run reaches a terminal lifecycle state."""
    http = session or requests.Session()
    deadline = time.monotonic() + timeout_s
    while True:
        resp = http.get(
            f"{normalize_host(host)}/api/2.1/jobs/runs/get",
            headers={"Authorization": f"Bearer {token}"},
            params={"run_id": int(run_id)},
            timeout=30,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"jobs/runs/get failed: HTTP {resp.status_code} {resp.text[:300]}")
        state = resp.json().get("state", {})
        if state.get("life_cycle_state") in TERMINAL_LIFECYCLE_STATES:
            return state
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Databricks run {run_id} still {state.get('life_cycle_state')} after {timeout_s:.0f}s")
        sleep(poll_s)


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description="Trigger the Databricks Medallion job via REST API.")
    parser.add_argument("--job-id", default=os.getenv("DATABRICKS_JOB_ID", ""))
    parser.add_argument("--wait", action="store_true", help="Block until the run finishes; non-zero exit on failure.")
    parser.add_argument("--timeout-s", type=float, default=1800.0)
    args = parser.parse_args(argv)

    host = normalize_host(os.getenv("DATABRICKS_HOST", ""))
    token = os.getenv("DATABRICKS_TOKEN", "").strip()
    job_id = str(args.job_id).strip()
    if not job_id:
        print("[trigger_databricks_job] DATABRICKS_JOB_ID not set — skipping.")
        return 0
    if not host or not token:
        print("[trigger_databricks_job] ERROR: DATABRICKS_HOST and DATABRICKS_TOKEN are required.")
        return 1

    run = run_job_now(host, token, int(job_id))
    run_id = run.get("run_id")
    print(f"[trigger_databricks_job] Started job {job_id} run_id={run_id} -> {host}/jobs/{job_id}/runs/{run_id}")
    if not args.wait:
        return 0
    state = wait_for_run(host, token, int(run_id), timeout_s=args.timeout_s)
    result = state.get("result_state")
    print(f"[trigger_databricks_job] run_id={run_id} finished: {state.get('life_cycle_state')} / {result}")
    return 0 if result == "SUCCESS" else 1


if __name__ == "__main__":
    sys.exit(main())
