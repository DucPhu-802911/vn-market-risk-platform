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
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF_BASE_S = 2.0
SOFT_SKIP_ERROR_CODES = {
    "FEATURE_DISABLED",
    "QUOTA_EXCEEDED",
    "RESOURCE_EXHAUSTED",
    "TOO_MANY_REQUESTS",
    "MAX_CONCURRENT_RUNS_REACHED",
}


class DatabricksAPIError(RuntimeError):
    """Structured Databricks REST error carrying HTTP status, error_code, and soft-skip classification."""

    def __init__(
        self,
        message: str,
        *,
        status_code: Optional[int] = None,
        error_code: str = "",
        body: str = "",
        soft_skip: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.body = body
        self.soft_skip = soft_skip


def _parse_error_fields(resp: Any) -> tuple[str, str]:
    body = str(getattr(resp, "text", "") or "")
    try:
        payload = resp.json()
    except Exception:
        payload = None
    if isinstance(payload, dict):
        code = str(payload.get("error_code", "") or "")
        msg = str(payload.get("message", "") or body[:300])
        return code, msg
    return "", body[:300]


def _is_transient_status(status_code: int) -> bool:
    return status_code == 429 or 500 <= status_code < 600


def _is_soft_skip(status_code: int, error_code: str, body: str) -> bool:
    if status_code in (401, 403):
        return False
    if status_code == 429:
        return True
    code_up = error_code.upper()
    if code_up in SOFT_SKIP_ERROR_CODES or "QUOTA" in code_up:
        return True
    if "FEATURE_DISABLED" in body.upper():
        return True
    if status_code < 500 and "quota" in body.lower():
        return True
    return False


def _append_step_summary(line: str) -> None:
    summary_path = os.getenv("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write(line.rstrip("\n") + "\n")


def run_job_now(
    host: str,
    token: str,
    job_id: int,
    session: Optional[requests.Session] = None,
    sleep: Callable[[float], None] = time.sleep,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base_s: float = DEFAULT_BACKOFF_BASE_S,
) -> Dict[str, Any]:
    http = session or requests.Session()
    url = f"{normalize_host(host)}/api/2.1/jobs/run-now"
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"job_id": int(job_id)}

    for attempt in range(max_retries + 1):
        try:
            resp = http.post(url, headers=headers, json=payload, timeout=30)
        except requests.RequestException as exc:
            if attempt < max_retries:
                sleep(backoff_base_s * (2 ** attempt))
                continue
            raise DatabricksAPIError(
                f"jobs/run-now failed after {max_retries} retries: {exc}",
                soft_skip=False,
            ) from exc

        if resp.status_code < 400:
            return resp.json()

        if _is_transient_status(resp.status_code) and attempt < max_retries:
            sleep(backoff_base_s * (2 ** attempt))
            continue

        error_code, _msg = _parse_error_fields(resp)
        body = str(getattr(resp, "text", "") or "")
        raise DatabricksAPIError(
            f"jobs/run-now failed: HTTP {resp.status_code} {body[:300]}",
            status_code=resp.status_code,
            error_code=error_code,
            body=body[:300],
            soft_skip=_is_soft_skip(resp.status_code, error_code, body),
        )
    raise DatabricksAPIError("jobs/run-now exhausted retries", soft_skip=False)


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


def main(
    argv: Optional[list] = None,
    session: Optional[requests.Session] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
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

    try:
        run = run_job_now(host, token, int(job_id), session=session, sleep=sleep)
    except DatabricksAPIError as exc:
        if exc.soft_skip:
            reason = exc.error_code or f"HTTP {exc.status_code}"
            msg = (
                f"Databricks job {job_id} trigger skipped ({reason}; {exc}). "
                "The job reads full history, so the next scheduled run will catch up."
            )
            print(f"::warning::{msg}")
            _append_step_summary(f"- **Databricks Medallion sync skipped** (`{reason}`, HTTP {exc.status_code}): {exc}")
            return 0
        print(f"[trigger_databricks_job] ERROR: {exc}")
        return 1

    run_id = run.get("run_id")
    print(f"[trigger_databricks_job] Started job {job_id} run_id={run_id} -> {host}/jobs/{job_id}/runs/{run_id}")
    if not args.wait:
        return 0
    state = wait_for_run(host, token, int(run_id), timeout_s=args.timeout_s, session=session, sleep=sleep)
    result = state.get("result_state")
    print(f"[trigger_databricks_job] run_id={run_id} finished: {state.get('life_cycle_state')} / {result}")
    return 0 if result == "SUCCESS" else 1


if __name__ == "__main__":
    sys.exit(main())
