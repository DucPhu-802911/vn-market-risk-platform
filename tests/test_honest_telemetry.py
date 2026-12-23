"""Regression tests for Step 1: Honest Telemetry & request/view-time staleness (`is_stale`)."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def test_is_data_stale_reuses_last_completed_session_date() -> None:
    from ingestion.update_ohlcv_incremental import is_data_stale

    # Fri 2026-12-11 10:00 ICT (03:00 UTC) -> last completed session is Thu 2026-12-10
    morning_fri = lambda: datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
    assert is_data_stale("2026-12-10", clock=morning_fri) is False
    assert is_data_stale("2026-12-09", clock=morning_fri) is True

    # Fri 2026-12-11 16:00 ICT (09:00 UTC) -> last completed session is Fri 2026-12-11
    evening_fri = lambda: datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
    assert is_data_stale("2026-12-11", clock=evening_fri) is False
    assert is_data_stale("2026-12-10", clock=evening_fri) is True

    # Sat 2026-12-12 12:00 ICT -> last completed session is Fri 2026-12-11
    sat = lambda: datetime(2026, 12, 12, 5, 0, tzinfo=timezone.utc)
    assert is_data_stale("2026-12-11", clock=sat) is False
    assert is_data_stale("2026-12-10", clock=sat) is True

    # Missing / invalid date -> stale
    assert is_data_stale(None, clock=sat) is True
    assert is_data_stale("", clock=sat) is True
    assert is_data_stale("not-a-date", clock=sat) is True


def test_api_evaluates_is_stale_at_request_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """API `/api/health` and `/api/bundle` must re-evaluate `is_stale` on every request, not freeze build-time False."""
    from fastapi.testclient import TestClient

    import api.main as api_main

    client = TestClient(api_main.app)
    cached_as_of = api_main._load_bundle()["meta"]["as_of_date"]
    as_of_d = date.fromisoformat(cached_as_of)

    # Request 1: clock says last completed session == as_of_date -> fresh
    monkeypatch.setattr(api_main, "_last_completed_session", lambda: as_of_d)
    h_fresh = client.get("/api/health").json()
    b_fresh = client.get("/api/bundle").json()
    assert h_fresh["is_stale"] is False
    assert b_fresh["meta"]["is_stale"] is False

    # Request 2 (NO cache clear!): next trading session has completed -> must flip to True at request time
    next_day = date.fromordinal(as_of_d.toordinal() + 1)
    monkeypatch.setattr(api_main, "_last_completed_session", lambda: next_day)
    h_stale = client.get("/api/health").json()
    b_stale = client.get("/api/bundle").json()
    assert h_stale["is_stale"] is True
    assert b_stale["meta"]["is_stale"] is True
    assert h_stale["last_completed_session"] == next_day.isoformat()


def test_resolve_build_run_id_uses_github_env_or_git_or_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from scripts.build_dashboard_data import resolve_build_run_id

    # GitHub Actions env takes precedence
    assert resolve_build_run_id(env={"GITHUB_RUN_ID": "987654321"}, repo_root=tmp_path) == "gha-987654321"
    # Git repo fallback when GITHUB_RUN_ID absent
    git_id = resolve_build_run_id(env={}, repo_root=REPO_ROOT)
    assert git_id.startswith("git-") and len(git_id) >= 8
    # Non-git directory with no env -> "unknown" (never fabricated)
    assert resolve_build_run_id(env={}, repo_root=tmp_path) == "unknown"


def test_honest_pipeline_telemetry_missing_and_degraded_audit(tmp_path: Path) -> None:
    """Missing audit -> bronze_ingest is 'unknown' (never SUCCESS / 100%); rejected tickers -> DEGRADED."""
    from scripts.build_dashboard_data import build_pipeline_telemetry

    base_steps = [
        {"step": "silver_transform", "rows_in": 1000, "rows_out": 1000, "rows_quarantined": 0, "duration_s": 0.4, "ok": True},
        {"step": "gold_build", "rows_in": 1000, "rows_out": 900, "rows_quarantined": 0, "duration_s": 0.8, "ok": True},
    ]

    # Case 1: audit file missing -> bronze_ingest cannot be known
    missing = build_pipeline_telemetry(
        as_of_str="2026-12-11",
        build_run_id="gha-42",
        audit_path=tmp_path / "does_not_exist.json",
        total_obs=1000,
        quarantine_rows=0,
        quarantine_repaired=0,
        quarantine_sample=[],
        measured_steps=base_steps,
    )
    bronze = next(r for r in missing["runs"] if r["step"] == "bronze_ingest")
    assert bronze["status"] == "unknown"
    assert bronze["run_id"] == "unknown"
    assert bronze["duration_s"] is None
    assert missing["summary"]["success_rate_pct"] < 100.0
    assert missing["summary"]["unknown_steps"] == 1
    assert all("1615-bronze" not in r["run_id"] for r in missing["runs"])

    # Case 2: audit file shows rejected tickers in last_incremental_update
    audit_file = tmp_path / "audit.json"
    audit_file.write_text(
        json.dumps(
            {
                "generated_at_utc": "2026-12-05T09:43:46Z",
                "rows": 1000,
                "rows_rejected": 5,
                "rows_repaired_from_vndirect": 4,
                "crawl_seconds": 12.3,
                "last_incremental_update": {
                    "ran_at_utc": "2026-12-11T16:53:52Z",
                    "new_last_date": "2026-12-11",
                    "rows_before": 990,
                    "rows_after": 1000,
                    "status_counts": {"appended": 98, "rejected_no_fresh_data": 2},
                    "rejected": {"AAA": {"status": "rejected_no_fresh_data"}, "BBB": {"status": "rejected_no_fresh_data"}},
                    "seconds": 44.5,
                },
            }
        ),
        encoding="utf-8",
    )
    degraded = build_pipeline_telemetry(
        as_of_str="2026-12-11",
        build_run_id="gha-42",
        audit_path=audit_file,
        total_obs=1000,
        quarantine_rows=5,
        quarantine_repaired=4,
        quarantine_sample=[],
        measured_steps=base_steps,
    )
    bronze_deg = next(r for r in degraded["runs"] if r["step"] == "bronze_ingest")
    assert bronze_deg["status"] == "DEGRADED"
    assert bronze_deg["duration_s"] == 44.5
    assert degraded["summary"]["success_rate_pct"] < 100.0

    # Case 3: audit file clean (0 rejected tickers) -> real duration, SUCCESS
    clean_audit = json.loads(audit_file.read_text(encoding="utf-8"))
    clean_audit["last_incremental_update"]["rejected"] = {}
    clean_audit["last_incremental_update"]["status_counts"] = {"corrected_last_session": 103}
    audit_file.write_text(json.dumps(clean_audit), encoding="utf-8")
    ok_res = build_pipeline_telemetry(
        as_of_str="2026-12-11",
        build_run_id="gha-42",
        audit_path=audit_file,
        total_obs=1000,
        quarantine_rows=5,
        quarantine_repaired=4,
        quarantine_sample=[],
        measured_steps=base_steps,
    )
    bronze_ok = next(r for r in ok_res["runs"] if r["step"] == "bronze_ingest")
    assert bronze_ok["status"] == "SUCCESS"
    assert bronze_ok["duration_s"] == 44.5
    assert ok_res["summary"]["success_rate_pct"] == 100.0
    assert ok_res["summary"]["unknown_steps"] == 0


def test_web_has_view_time_staleness_and_honest_pipe_view() -> None:
    freshness_ts = REPO_ROOT / "web" / "src" / "utils" / "freshness.ts"
    assert freshness_ts.exists(), "Expected view-time staleness helper web/src/utils/freshness.ts"
    src = freshness_ts.read_text(encoding="utf-8")
    assert "lastCompletedSessionDate" in src and "isAsOfStale" in src and "Asia/Ho_Chi_Minh" in src

    status = (REPO_ROOT / "web" / "src" / "components" / "DataStatus.tsx").read_text(encoding="utf-8")
    assert "isAsOfStale" in status and "useFreshness" in status  # the top bar and every notice read this
    topbar = (REPO_ROOT / "web" / "src" / "components" / "TopBar.tsx").read_text(encoding="utf-8")
    assert "DataStatus" in topbar

    pipe = (REPO_ROOT / "web" / "src" / "views" / "PipelineView.tsx").read_text(encoding="utf-8")
    assert "unknown" in pipe.lower()
    assert "useFreshness" in pipe
