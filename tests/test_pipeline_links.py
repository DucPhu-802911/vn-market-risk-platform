"""Regression tests for every integration link audited in the GitHub -> Databricks -> Render chain.

Each test pins a concrete bug that was found and fixed (see audit report):
- ingestion scripts crashing with `ModuleNotFoundError: ingestion` when run as `python ingestion/x.py`
- Files API (pure requests) upload fallback + Volume path validation
- Bronze treating DQ side-files as price data; wide/long normalization; later-file-wins dedup
- pandas -> Spark conversion leaking NaN (Spark orders NaN above all numbers -> `close > 0` passes)
- Supabase sync failing the Databricks DAG when credentials are absent; relative bundle path
- SPA deep links / root static files / unknown /api routes on the FastAPI host
- daily commit-back loop ignoring wall-clock-only bundle changes
- Gemini malformed responses crashing the bundle build
- workflow/bundle config consistency (catalog `vnmarket`, Volume `/Volumes/vnmarket/bronze/raw`)
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DATABRICKS_DIR = REPO_ROOT / "databricks"
for _p in (REPO_ROOT, DATABRICKS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import bronze_ingest  # noqa: E402
import gold_build  # noqa: E402
import medallion_common as mc  # noqa: E402
import silver_transform  # noqa: E402
import sync_to_supabase  # noqa: E402
from ingestion import trigger_databricks_job, upload_to_volume  # noqa: E402
from scripts import detect_artifact_changes  # noqa: E402

VOLUME = "/Volumes/vnmarket/bronze/raw"
HOST = "https://example-workspace.cloud.databricks.com"  # RFC-2606-style placeholder, never a real workspace


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------
class _Resp:
    def __init__(self, status: int = 200, payload: Any = None, text: str = "") -> None:
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)

    def json(self) -> Any:
        return self._payload


class _RecordingSession:
    def __init__(self, responses: List[_Resp] | None = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self._responses = list(responses or [])

    def _next(self) -> _Resp:
        return self._responses.pop(0) if self._responses else _Resp(200, {})

    def put(self, url: str, **kw: Any) -> _Resp:
        body = kw.get("data")
        kw["body"] = body.read() if hasattr(body, "read") else body
        self.calls.append({"method": "PUT", "url": url, **kw})
        return self._next()

    def post(self, url: str, **kw: Any) -> _Resp:
        self.calls.append({"method": "POST", "url": url, **kw})
        return self._next()

    def get(self, url: str, **kw: Any) -> _Resp:
        self.calls.append({"method": "GET", "url": url, **kw})
        return self._next()


# ---------------------------------------------------------------------------
# 1. GitHub Actions entrypoints run as plain scripts
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "script",
    [
        "ingestion/backfill.py",
        "ingestion/upload_to_volume.py",
        "ingestion/trigger_databricks_job.py",
        "ingestion/merge_eod.py",
        "brief/build_brief.py",
        "scripts/build_dashboard_data.py",
        "databricks/bronze_ingest.py",
        "databricks/silver_transform.py",
        "databricks/gold_build.py",
        "databricks/sync_to_supabase.py",
    ],
)
def test_cli_scripts_import_when_run_as_files(script: str) -> None:
    """`python <dir>/<script>.py --help` must not die with ModuleNotFoundError (was: ingestion/backfill.py)."""
    proc = subprocess.run(
        [sys.executable, script, "--help"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=120
    )
    assert proc.returncode == 0, proc.stderr[-800:]
    assert "usage" in proc.stdout.lower()


# ---------------------------------------------------------------------------
# 2. Volume uploader (SDK -> pure-requests Files API -> CLI)
# ---------------------------------------------------------------------------
def test_volume_path_and_url_normalization() -> None:
    assert upload_to_volume.normalize_volume_path("Volumes/vnmarket/bronze/raw/") == VOLUME
    assert upload_to_volume.normalize_volume_path("dbfs:/Volumes/vnmarket/bronze/raw") == VOLUME
    with pytest.raises(ValueError):
        upload_to_volume.normalize_volume_path("/dbfs/tmp/raw")
    assert upload_to_volume.normalize_host("example-workspace.cloud.databricks.com/") == HOST
    assert (
        upload_to_volume.files_api_url(HOST, f"{VOLUME}/hnx30 ohlcv 2025.csv")
        == f"{HOST}/api/2.0/fs/files{VOLUME}/hnx30%20ohlcv%202025.csv"
    )


def test_upload_dry_run_lists_targets_without_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)
    (tmp_path / "hnx30_ohlcv_2025.csv").write_text("date,ticker,close\n2025-01-02,BVS,30\n")
    (tmp_path / "notes.txt").write_text("ignored")
    targets = upload_to_volume.upload_directory_to_volume(tmp_path, VOLUME, dry_run=True)
    assert targets == [f"{VOLUME}/hnx30_ohlcv_2025.csv"]


def test_upload_rest_fallback_puts_files_api_with_bearer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.csv").write_bytes(b"date,ticker,close\n")
    monkeypatch.setenv("DATABRICKS_HOST", "example-workspace.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_TOKEN", "dapi-test")
    # Force "databricks-sdk not installed" so `auto` must use the pure-requests path.
    monkeypatch.setitem(sys.modules, "databricks.sdk", None)
    sess = _RecordingSession()
    out = upload_to_volume.upload_directory_to_volume(tmp_path, VOLUME, method="auto", session=sess)
    assert out == [f"{VOLUME}/a.csv"]
    call = sess.calls[0]
    assert call["method"] == "PUT"
    assert call["url"] == f"{HOST}/api/2.0/fs/files{VOLUME}/a.csv"
    assert call["headers"]["Authorization"] == "Bearer dapi-test"
    assert call["params"] == {"overwrite": "true"}
    assert call["body"] == b"date,ticker,close\n"


def test_upload_rest_surfaces_http_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.csv").write_text("x")
    monkeypatch.setenv("DATABRICKS_HOST", HOST)
    monkeypatch.setenv("DATABRICKS_TOKEN", "t")
    sess = _RecordingSession([_Resp(404, text='{"error_code":"NOT_FOUND"}')])
    with pytest.raises(RuntimeError, match="HTTP 404"):
        upload_to_volume.upload_directory_to_volume(tmp_path, VOLUME, method="rest", session=sess)


def test_upload_allow_missing_exits_zero(tmp_path: Path) -> None:
    lines: List[str] = []
    rc = upload_to_volume.main(["--local-dir", str(tmp_path / "missing"), "--allow-missing"], printer=lines.append)
    assert rc == 0 and "nothing to upload" in lines[0]


# ---------------------------------------------------------------------------
# 3. Databricks job trigger (jobs/run-now)
# ---------------------------------------------------------------------------
def test_trigger_run_now_and_wait() -> None:
    sess = _RecordingSession([_Resp(200, {"run_id": 42})])
    assert trigger_databricks_job.run_job_now(HOST, "t", 123, session=sess) == {"run_id": 42}
    assert sess.calls[0]["url"] == f"{HOST}/api/2.1/jobs/run-now"
    assert sess.calls[0]["json"] == {"job_id": 123}

    poll = _RecordingSession(
        [
            _Resp(200, {"state": {"life_cycle_state": "RUNNING"}}),
            _Resp(200, {"state": {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}}),
        ]
    )
    state = trigger_databricks_job.wait_for_run(HOST, "t", 42, session=poll, sleep=lambda _s: None)
    assert state["result_state"] == "SUCCESS" and len(poll.calls) == 2


def test_trigger_skips_without_job_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABRICKS_JOB_ID", raising=False)
    assert trigger_databricks_job.main([]) == 0


def test_trigger_retries_transient_5xx_429_and_connection_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests

    class _FlakySession(_RecordingSession):
        def __init__(self, events: List[Any]) -> None:
            super().__init__()
            self._events = list(events)

        def post(self, url: str, **kw: Any) -> _Resp:
            self.calls.append({"method": "POST", "url": url, **kw})
            ev = self._events.pop(0)
            if isinstance(ev, Exception):
                raise ev
            return ev

    sleeps: List[float] = []
    sess = _FlakySession(
        [
            requests.ConnectionError("reset"),
            _Resp(503, text="service unavailable"),
            _Resp(429, {"error_code": "TOO_MANY_REQUESTS", "message": "rate limited"}),
            _Resp(200, {"run_id": 99}),
        ]
    )
    res = trigger_databricks_job.run_job_now(HOST, "t", 123, session=sess, sleep=sleeps.append)
    assert res == {"run_id": 99}
    assert len(sess.calls) == 4
    assert len(sleeps) == 3 and sleeps[0] < sleeps[1] < sleeps[2]


def test_trigger_soft_skips_feature_disabled_and_429_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABRICKS_HOST", HOST)
    monkeypatch.setenv("DATABRICKS_TOKEN", "t")
    monkeypatch.setenv("DATABRICKS_JOB_ID", "123")
    summary = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    # HTTP 404 FEATURE_DISABLED (Free Edition quota): no retry, ::warning::, step summary, exit 0.
    sleeps: List[float] = []
    sess = _RecordingSession(
        [
            _Resp(
                404,
                {
                    "error_code": "FEATURE_DISABLED",
                    "message": "Triggering new runs for organization 123 is currently disabled temporarily.",
                },
            )
        ]
    )
    rc = trigger_databricks_job.main([], session=sess, sleep=sleeps.append)
    out = capsys.readouterr().out
    assert rc == 0
    assert len(sess.calls) == 1 and len(sleeps) == 0
    assert "::warning::" in out and "FEATURE_DISABLED" in out
    assert "FEATURE_DISABLED" in summary.read_text(encoding="utf-8")

    # Persistent HTTP 429 after 3 retries: retries 3 times, ::warning::, appends summary, exit 0.
    sleeps2: List[float] = []
    sess429 = _RecordingSession([_Resp(429, {"error_code": "TOO_MANY_REQUESTS", "message": "quota"}) for _ in range(4)])
    rc2 = trigger_databricks_job.main([], session=sess429, sleep=sleeps2.append)
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert len(sess429.calls) == 4 and len(sleeps2) == 3
    assert "::warning::" in out2
    assert "429" in summary.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("status", "payload"),
    [
        (401, {"error_code": "UNAUTHORIZED", "message": "Invalid access token"}),
        (403, {"error_code": "PERMISSION_DENIED", "message": "Forbidden"}),
        (400, {"error_code": "INVALID_PARAMETER_VALUE", "message": "Bad job_id"}),
        (404, {"error_code": "RESOURCE_DOES_NOT_EXIST", "message": "Job 123 does not exist"}),
    ],
)
def test_trigger_exits_1_on_auth_and_other_4xx_without_retries(
    status: int, payload: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABRICKS_HOST", HOST)
    monkeypatch.setenv("DATABRICKS_TOKEN", "t")
    monkeypatch.setenv("DATABRICKS_JOB_ID", "123")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    sleeps: List[float] = []
    sess = _RecordingSession([_Resp(status, payload)])
    rc = trigger_databricks_job.main([], session=sess, sleep=sleeps.append)
    assert rc == 1
    assert len(sess.calls) == 1 and len(sleeps) == 0


def test_trigger_exits_1_after_retries_on_persistent_5xx_or_connection_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import requests

    monkeypatch.setenv("DATABRICKS_HOST", HOST)
    monkeypatch.setenv("DATABRICKS_TOKEN", "t")
    monkeypatch.setenv("DATABRICKS_JOB_ID", "123")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    sleeps: List[float] = []
    sess503 = _RecordingSession([_Resp(503, text="down") for _ in range(4)])
    assert trigger_databricks_job.main([], session=sess503, sleep=sleeps.append) == 1
    assert len(sess503.calls) == 4 and len(sleeps) == 3

    class _ConnErrSession(_RecordingSession):
        def post(self, url: str, **kw: Any) -> _Resp:
            self.calls.append({"method": "POST", "url": url, **kw})
            raise requests.ConnectionError("dns failed")

    sleeps_conn: List[float] = []
    sess_conn = _ConnErrSession()
    assert trigger_databricks_job.main([], session=sess_conn, sleep=sleeps_conn.append) == 1
    assert len(sess_conn.calls) == 4 and len(sleeps_conn) == 3


# ---------------------------------------------------------------------------
# 4. Bronze normalization (wide vs long, DQ side-files, precedence)
# ---------------------------------------------------------------------------
def test_normalize_wide_and_long_to_identical_canonical_rows() -> None:
    wide = pd.DataFrame({"date": ["2025-01-02", "2025-01-03"], "BVS": [30.0, None], "HNXINDEX": [230.1, 231.0]})
    long = pd.DataFrame(
        {
            "date": ["2025-01-02", "2025-01-02", "2025-01-03", "2025-01-03"],
            "ticker": ["bvs", "HNXINDEX", "BVS", "HNXINDEX"],
            "close": [30.0, 230.1, None, 231.0],
        }
    )
    a = mc.normalize_to_long_eod(wide, "w", "t").sort_values(["date", "ticker"]).reset_index(drop=True)
    b = mc.normalize_to_long_eod(long, "l", "t").sort_values(["date", "ticker"]).reset_index(drop=True)
    assert list(a.columns) == mc.CANONICAL_EOD_COLUMNS + ["_ingested_at", "_source_file"]
    pd.testing.assert_frame_equal(a[mc.CANONICAL_EOD_COLUMNS], b[mc.CANONICAL_EOD_COLUMNS])
    assert all(str(a[c].dtype) == "float64" for c in mc.NUMERIC_EOD_COLUMNS)


def test_dq_side_files_are_not_price_files() -> None:
    dq = pd.DataFrame(
        {"source_table": ["x"], "key": ["BVS|2025-01-02"], "check_name": ["c"], "observed_value": ["1"], "run_date": ["d"]}
    )
    assert not mc.is_eod_price_frame(dq)
    assert mc.is_eod_price_frame(pd.DataFrame({"date": ["2025-01-02"], "BVS": [30.0]}))
    assert mc.is_eod_price_frame(pd.DataFrame({"date": ["2025-01-02"], "ticker": ["BVS"], "close": [30.0]}))


def test_bronze_collect_skips_dq_and_later_files_win(tmp_path: Path) -> None:
    base = tmp_path / "base.csv"
    pd.DataFrame({"date": ["2025-01-02", "2025-01-03"], "BVS": [30.0, 31.0]}).to_csv(base, index=False)
    landed = tmp_path / "hnx30_ohlcv_2025.csv"
    pd.DataFrame({"date": ["2025-01-03", "2025-01-06"], "ticker": ["BVS", "BVS"], "close": [31.5, 32.0]}).to_csv(
        landed, index=False
    )
    dq = tmp_path / "hnx30_dq_2025.csv"
    pd.DataFrame({"source_table": ["x"], "key": ["k"], "check_name": ["c"]}).to_csv(dq, index=False)

    res = bronze_ingest.collect_bronze_frames(base, [dq, landed], ingested_at="t")
    df = res["frame"].set_index("date")
    assert len(res["used"]) == 2 and len(res["skipped"]) == 1
    assert df.loc["2025-01-03", "close"] == 31.5  # landed partition supersedes history
    assert list(df.index) == ["2025-01-02", "2025-01-03", "2025-01-06"]
    assert not res["frame"].duplicated(["date", "ticker"]).any()


def test_iter_volume_csvs_missing_volume_is_empty() -> None:
    assert mc.iter_volume_csvs("/Volumes/does/not/exist") == []


# ---------------------------------------------------------------------------
# 5. pandas -> Spark payload (Serverless createDataFrame safety)
# ---------------------------------------------------------------------------
def test_spark_payload_converts_nan_and_numpy_types() -> None:
    pdf = pd.DataFrame(
        {
            "close": [1.5, np.nan, np.inf],
            "volume": [np.nan, np.nan, np.nan],
            "n": np.array([1, 2, 3], dtype="int64"),
            "flag": [True, False, True],
            "all_null_obj": pd.Series([None, None, None], dtype=object),
            "reasons": [["a", "b"], [], None],
            "ts": pd.to_datetime(["2025-01-02", "2025-01-03", None]),
        }
    )
    fields, rows = mc.pandas_to_spark_payload(pdf)
    types = dict(fields)
    assert types == {
        "close": "double",
        "volume": "double",
        "n": "long",
        "flag": "boolean",
        "all_null_obj": "string",
        "reasons": "string",
        "ts": "string",
    }
    assert rows[0] == (1.5, None, 1, True, None, "a; b", "2025-01-02")
    assert rows[1][0] is None  # NaN -> None (never a Spark NaN double)
    assert rows[2][0] is None  # inf -> None
    assert rows[2][6] is None  # NaT -> None
    for row in rows:
        for v in row:
            assert not isinstance(v, (np.generic, float)) or not math.isnan(v)
            assert not isinstance(v, np.generic)


# ---------------------------------------------------------------------------
# 6. Local Medallion chain: long Bronze -> Silver -> Gold == direct Gold
# ---------------------------------------------------------------------------
def test_local_medallion_chain_matches_direct_gold(tmp_path: Path) -> None:
    csv = REPO_ROOT / "hnx30_daily_prices.csv"
    b = bronze_ingest.run_bronze_local(csv, tmp_path / "bronze")
    assert b["status"] == "SUCCESS"
    s = silver_transform.run_silver_local(b["output_path"], tmp_path / "silver")
    assert s["status"] == "SUCCESS" and s["rows_quarantined"] > 0
    for name in ["fact_price_daily", "dq_quarantine", "dim_stock", "dim_trading_calendar", "index_membership"]:
        assert (tmp_path / "silver" / f"{name}.csv").exists()

    g_chain = gold_build.run_gold_local(tmp_path / "silver" / "fact_price_daily.csv", tmp_path / "gold_chain")
    g_direct = gold_build.run_gold_local(csv, tmp_path / "gold_direct")
    assert g_chain["as_of_date"] == g_direct["as_of_date"]
    assert g_chain["data_mode"] == "eod_close_proxy"

    a = pd.read_csv(tmp_path / "gold_chain" / "gold_margin_risk_daily.csv").sort_values(["date", "ticker"])
    d = pd.read_csv(tmp_path / "gold_direct" / "gold_margin_risk_daily.csv").sort_values(["date", "ticker"])
    pd.testing.assert_frame_equal(a.reset_index(drop=True), d.reset_index(drop=True))
    assert "pct_ranks" not in a.columns


def test_find_repo_root_from_nested_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert mc.find_repo_root(DATABRICKS_DIR) == REPO_ROOT
    monkeypatch.setenv("VNMARKET_REPO_ROOT", str(REPO_ROOT))
    monkeypatch.chdir(tmp_path)
    assert mc.find_repo_root(None) == REPO_ROOT


# ---------------------------------------------------------------------------
# 7. Supabase sync
# ---------------------------------------------------------------------------
def test_sync_skips_without_credentials_and_resolves_relative_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.chdir(tmp_path)  # Databricks task CWD is not the repo root
    res = sync_to_supabase.sync_bundle_to_supabase("web/public/data/dashboard_bundle.json", secret_scope=None)
    assert res["status"] == "SKIPPED" and res["scorecard_rows"] > 0
    with pytest.raises(EnvironmentError):
        sync_to_supabase.sync_bundle_to_supabase(
            "web/public/data/dashboard_bundle.json", secret_scope=None, require_credentials=True
        )


def test_sync_payload_is_json_safe() -> None:
    payload = {
        "meta": {"as_of_date": "2025-11-21"},
        "scorecard": [{"ticker": "BVS", "beta_120d": float("nan"), "reasons": ["x"], "pct_ranks": {"a": 1}}],
        "alerts": [{"ticker": "BVS", "value": float("inf")}],
    }
    as_of, rows, alerts = sync_to_supabase.build_sync_payload(payload)
    assert list(rows[0]) == list(sync_to_supabase.SCORECARD_COLUMNS)  # uniform keys (PostgREST PGRST102)
    assert rows[0]["as_of_date"] == "2025-11-21" and rows[0]["ticker"] == "BVS" and rows[0]["beta_120d"] is None
    assert "reasons" not in rows[0] and "pct_ranks" not in rows[0]
    assert list(alerts[0]) == list(sync_to_supabase.ALERT_COLUMNS) and alerts[0]["value"] is None
    json.dumps(rows, allow_nan=False)


def test_sync_columns_match_supabase_schema_and_bundle() -> None:
    """Every synced column exists in supabase/schema.sql, and every scalar bundle field is synced."""
    import re

    sql = sync_to_supabase.SCHEMA_SQL.read_text(encoding="utf-8")
    for table, cols in (("margin_risk_scorecard", sync_to_supabase.SCORECARD_COLUMNS),
                        ("margin_risk_alerts", sync_to_supabase.ALERT_COLUMNS)):
        body = sql.split(f"create table if not exists public.{table} (")[1].split(");")[0]
        declared = set(re.findall(r"^\s+([a-z_0-9]+)\s+(?:date|text|numeric|integer|boolean|timestamptz)", body, re.M))
        assert set(cols) <= declared, f"{table}: missing in schema.sql {set(cols) - declared}"
    assert "enable row level security" in sql
    assert "grant select, insert, update on public.margin_risk_scorecard to service_role" in sql
    bundle = json.loads((REPO_ROOT / "web/public/data/dashboard_bundle.json").read_text(encoding="utf-8"))
    rows = bundle["scorecard"]
    scalar_keys = {k for k in rows[0] if not any(isinstance(r.get(k), (list, dict)) for r in rows)}
    assert scalar_keys <= set(sync_to_supabase.SCORECARD_COLUMNS)


def test_databricks_task_scripts_never_call_sys_exit_zero() -> None:
    """Serverless spark_python_task runs files under IPython: SystemExit(0) fails the task."""
    for script in (REPO_ROOT / "databricks").glob("*.py"):
        assert "sys.exit(0)" not in script.read_text(encoding="utf-8"), script.name


def test_sync_headers_handle_new_and_legacy_keys() -> None:
    new = sync_to_supabase.supabase_headers("sb_secret_example")
    assert new["apikey"] == "sb_secret_example" and "Authorization" not in new
    legacy = sync_to_supabase.supabase_headers("eyJhbGciOi.legacy.jwt")
    assert legacy["Authorization"] == "Bearer eyJhbGciOi.legacy.jwt"


# ---------------------------------------------------------------------------
# 8. FastAPI host: API + SPA
# ---------------------------------------------------------------------------
@pytest.fixture()
def spa_client(tmp_path: Path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import api.main as api_main

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "data").mkdir()
    (dist / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    (dist / "assets" / "index-abc.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "data" / "dashboard_bundle.json").write_text('{"ok":true}', encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")

    app = FastAPI()
    app.router.routes.extend(r for r in api_main.app.router.routes if getattr(r, "path", "").startswith("/api"))
    api_main._mount_spa(app, dist)
    return TestClient(app)


def test_spa_serves_assets_root_files_and_client_routes(spa_client) -> None:
    assert spa_client.get("/").text.startswith("<!doctype html>")
    assert spa_client.get("/assets/index-abc.js").text == "console.log(1)"
    assert spa_client.get("/data/dashboard_bundle.json").json() == {"ok": True}
    assert spa_client.get("/favicon.svg").text == "<svg/>"
    deep = spa_client.get("/risk/BVS")
    assert deep.status_code == 200 and "id=root" in deep.text
    assert spa_client.get("/assets/stale-old.js").status_code == 404
    assert spa_client.get("/..%2Fsecret.txt").status_code in {404, 200}
    assert "nope" not in spa_client.get("/..%2Fsecret.txt").text


def test_api_routes_not_shadowed_by_spa(spa_client) -> None:
    health = spa_client.get("/api/health")
    assert health.status_code == 200 and health.json()["status"] == "ok"
    bundle = spa_client.get("/api/bundle")
    assert bundle.status_code == 200 and "scorecard" in bundle.json()
    st = spa_client.post("/api/stress-test", json={"shock_pct": -20.0, "floor_lock_days": 2})
    assert st.status_code == 200, st.text
    bad = spa_client.post("/api/stress-test", json={"call_ltv": 0.9, "force_sell_ltv": 0.8})
    assert bad.status_code == 422
    unknown = spa_client.get("/api/does-not-exist")
    assert unknown.status_code == 404 and unknown.headers["content-type"].startswith("application/json")


def test_health_degrades_instead_of_crashing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import api.main as api_main

    monkeypatch.setattr(api_main, "BUNDLE_PATH", tmp_path / "missing.json")
    api_main._load_bundle.cache_clear()
    api_main._load_full_loan_book.cache_clear()
    try:
        res = api_main.health()
        assert res["status"] == "degraded" and res["bundle_ready"] is False
    finally:
        api_main._load_bundle.cache_clear()
        api_main._load_full_loan_book.cache_clear()


# ---------------------------------------------------------------------------
# 9. Commit-back loop & bundle JSON safety
# ---------------------------------------------------------------------------
def test_artifact_change_detection_ignores_wall_clock_fields() -> None:
    base = {
        "meta": {"as_of_date": "2025-11-21", "generated_at": "A"},
        "pipeline": {"runs": [{"step": "x", "duration_s": 1.5}], "summary": {"avg_duration_s": 1.5}},
        "scorecard": [{"ticker": "BVS", "risk_score": 50}],
    }
    timing_only = json.loads(json.dumps(base))
    timing_only["meta"]["generated_at"] = "B"
    timing_only["pipeline"]["runs"][0]["duration_s"] = 1.46
    timing_only["pipeline"]["summary"]["avg_duration_s"] = 1.46
    real = json.loads(json.dumps(base))
    real["scorecard"][0]["risk_score"] = 51
    f = "web/public/data/dashboard_bundle.json"
    assert not detect_artifact_changes.is_meaningful_change(f, json.dumps(base), json.dumps(timing_only))
    assert detect_artifact_changes.is_meaningful_change(f, json.dumps(base), json.dumps(real))
    assert detect_artifact_changes.is_meaningful_change(f, None, json.dumps(base))
    assert not detect_artifact_changes.is_meaningful_change("docs/x.md", "a\r\nb", "a\nb")


def test_artifact_change_detection_ignores_staleness_flip_in_briefs_and_html() -> None:
    """Bug 6: flipping is_stale on holidays must not mark dashboard_bundle.json or latest_brief.html as changed."""
    from brief.build_brief import _render_brief_html

    brief_base = {
        "date": "2026-12-11",
        "generated_at": "2026-12-12T07:30:00+07:00",
        "status": "FRESH",
        "universe_label": "VN100 (HOSE + HNX)",
        "headline": "VN-Index -0.71% | Breadth 18/65 | 0 Risk Alerts",
        "indices_summary": [{"code": "VNINDEX", "close": 1660.10, "change_pct": -0.71}],
        "breadth": {"advances": 18, "declines": 65, "unchanged": 17, "ceiling": 1, "floor": 0},
        "top_sectors": [],
        "bottom_sectors": [],
        "top_turnover": [],
        "unusual_signals": [],
        "risk_alerts": [],
        "guarded_summary": {"text": "VN-Index -0.71%.", "guard_passed": True, "checked_numbers": ["-0.71"]},
    }
    html_fresh = _render_brief_html(brief_base, is_stale=False, data_mode="ohlcv_live")
    brief_stale = {**brief_base, "status": "STALE"}
    html_stale = _render_brief_html(brief_stale, is_stale=True, data_mode="ohlcv_live")

    # Sanity check: the raw HTML actually differs because of Status + stale-banner
    assert html_fresh != html_stale
    assert not detect_artifact_changes.is_meaningful_change(
        "output_reports/briefs/latest_brief.html", html_fresh, html_stale
    )

    # A substantive HTML change (different index close) MUST still be detected
    brief_changed = {**brief_base, "indices_summary": [{"code": "VNINDEX", "close": 1670.50, "change_pct": 0.63}]}
    html_changed = _render_brief_html(brief_changed, is_stale=False, data_mode="ohlcv_live")
    assert detect_artifact_changes.is_meaningful_change(
        "output_reports/briefs/latest_brief.html", html_fresh, html_changed
    )

    # Same for dashboard_bundle.json containing briefs[*].status / is_stale / html
    bundle_fresh = {
        "meta": {"as_of_date": "2026-12-11", "is_stale": False, "last_completed_session": "2026-12-11"},
        "briefs": [{**brief_base, "is_stale": False, "html": html_fresh}],
    }
    bundle_stale = {
        "meta": {"as_of_date": "2026-12-11", "is_stale": True, "last_completed_session": "2026-12-14"},
        "briefs": [{**brief_stale, "is_stale": True, "html": html_stale}],
    }
    bundle_real = {
        "meta": {"as_of_date": "2026-12-11", "is_stale": False, "last_completed_session": "2026-12-11"},
        "briefs": [{**brief_changed, "is_stale": False, "html": html_changed}],
    }
    bf = "web/public/data/dashboard_bundle.json"
    assert not detect_artifact_changes.is_meaningful_change(bf, json.dumps(bundle_fresh), json.dumps(bundle_stale))
    assert detect_artifact_changes.is_meaningful_change(bf, json.dumps(bundle_fresh), json.dumps(bundle_real))


def test_bundle_json_safe_and_committed_bundle_is_strict_json() -> None:
    from scripts.build_dashboard_data import json_safe

    out = json_safe({"a": [np.float64("nan"), np.int64(3), float("-inf")], "b": {"c": np.float32(1.5)}})
    assert out == {"a": [None, 3, None], "b": {"c": 1.5}}
    text = (REPO_ROOT / "web" / "public" / "data" / "dashboard_bundle.json").read_text(encoding="utf-8")
    json.loads(text, parse_constant=lambda c: pytest.fail(f"non-standard JSON token {c}"))


# ---------------------------------------------------------------------------
# 10. Gemini guard: malformed response must fall back, never crash
# ---------------------------------------------------------------------------
def test_llm_malformed_response_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    from brief import llm_summary

    seen: Dict[str, Any] = {}

    def fake_post(url: str, **kw: Any) -> _Resp:
        seen["url"], seen["headers"] = url, kw.get("headers", {})
        return _Resp(200, {"candidates": []})  # e.g. safety-blocked response

    monkeypatch.setenv("GEMINI_API_KEY", "k-123")
    monkeypatch.setattr(llm_summary.requests, "post", fake_post)
    brief = {
        "indices_summary": [{"code": "HNXINDEX", "close": 264.23, "change_pct": 0.0}],
        "breadth": {"advances": 7, "declines": 17, "unchanged": 6, "ceiling": 0, "floor": 1},
        "top_sectors": [],
        "bottom_sectors": [],
        "top_turnover": [],
        "risk_alerts": [],
    }
    res = llm_summary.generate_guarded_summary(brief, use_llm=True)
    assert res["text"] and res["guard_passed"]
    assert "key=" not in seen["url"] and seen["headers"].get("x-goog-api-key") == "k-123"
    assert "gemini-1.5" not in seen["url"]


# ---------------------------------------------------------------------------
# 11. Static config consistency (workflows, DAB, Render, Vite)
# ---------------------------------------------------------------------------
def _yaml(rel: str) -> Dict[str, Any]:
    return yaml.safe_load((REPO_ROOT / rel).read_text(encoding="utf-8"))


def test_daily_ingest_workflow_wiring() -> None:
    wf = _yaml(".github/workflows/daily_ingest.yml")
    # Step-level `if: env.X` only sees workflow/job-level env -> secrets must be exposed there.
    for key in ("DATABRICKS_HOST", "DATABRICKS_TOKEN", "DATABRICKS_JOB_ID", "DATABRICKS_VOLUME_PATH"):
        assert key in wf["env"], key
    assert wf["env"]["DATABRICKS_VOLUME_PATH"] == VOLUME
    # Host comes strictly from GitHub Secrets — no hardcoded workspace URL fallback in a public repo.
    assert wf["env"]["DATABRICKS_HOST"].replace(" ", "") == "${{secrets.DATABRICKS_HOST}}"
    wf_text = (REPO_ROOT / ".github/workflows/daily_ingest.yml").read_text(encoding="utf-8")
    assert "dbc-" not in wf_text  # no real workspace host, not even in comments
    gated = {s["name"]: s.get("if", "") for s in wf["jobs"]["eod-ingest"]["steps"] if "name" in s}
    for name, cond in gated.items():
        if "Databricks" in name:
            assert "env.DATABRICKS_HOST != ''" in cond and "env.DATABRICKS_TOKEN != ''" in cond, name
    assert wf["permissions"]["contents"] == "write"
    steps = wf["jobs"]["eod-ingest"]["steps"]
    runs = "\n".join(s.get("run", "") for s in steps)
    assert "ingestion/trigger_databricks_job.py" in runs
    assert "scripts/detect_artifact_changes.py" in runs
    assert "git push" in runs
    # Dual off-peak schedule entries after Vietnam market close (15:30 ICT = 08:30 UTC), Mon-Fri.
    triggers = wf.get("on") or wf.get(True)
    crons = [c["cron"] for c in triggers["schedule"]]
    assert len(crons) >= 2
    for cron in crons:
        minute_s, hour_s, _dom, _mon, dow = cron.split()
        minute, hour = int(minute_s), int(hour_s)
        assert minute not in {0, 15, 30, 45}, f"expected off-peak minute in {cron}"
        assert hour >= 9, f"expected post-close UTC hour (>=09) in {cron}"
        assert dow == "1-5", cron


def test_workflows_use_node24_action_versions() -> None:
    min_major = {
        "actions/checkout": 5,
        "actions/setup-python": 6,
        "actions/setup-node": 5,
        "actions/upload-artifact": 6,
        "actions/upload-pages-artifact": 5,
        "actions/deploy-pages": 5,
    }
    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in (wf.get("jobs") or {}).values():
            for step in job.get("steps") or []:
                uses = step.get("uses", "")
                if not uses or "@" not in uses:
                    continue
                action, ref = uses.split("@", 1)
                if action in min_major:
                    major = int(ref.lstrip("v").split(".")[0])
                    assert major >= min_major[action], f"{path.name}: {uses} < v{min_major[action]}"


def test_databricks_bundle_paths_and_catalog() -> None:
    root = _yaml("databricks.yml")
    assert "databricks/job.yml" in root["include"]
    assert root["variables"]["catalog"]["default"] == "vnmarket"
    assert root["variables"]["volume_path"]["default"] == VOLUME
    job = _yaml("databricks/job.yml")["resources"]["jobs"]["vn_market_risk_daily_medallion"]
    env_keys = {e["environment_key"] for e in job["environments"]}
    for task in job["tasks"]:
        py = task["spark_python_task"]["python_file"]
        assert (DATABRICKS_DIR / py).resolve().is_file(), f"{task['task_key']}: {py} (relative to job.yml)"
        assert task["environment_key"] in env_keys
    sql = (DATABRICKS_DIR / "setup_unity_catalog.sql").read_text(encoding="utf-8")
    assert "CREATE VOLUME IF NOT EXISTS vnmarket.bronze.raw" in sql
    assert not (DATABRICKS_DIR / "__init__.py").exists(), "would shadow databricks.sdk"


def test_render_blueprint_and_vite_base() -> None:
    services = {s["name"]: s for s in _yaml("render.yaml")["services"]}
    web = services["vn-market-risk-workspace"]
    assert web["runtime"] == "static" and web["rootDir"] == "web" and web["staticPublishPath"] == "dist"
    assert web["buildCommand"].startswith("npm ci")
    assert any(r["type"] == "rewrite" and r["destination"] == "/index.html" for r in web["routes"])
    apisvc = services["vn-market-risk-api"]
    assert apisvc["startCommand"].startswith("uvicorn api.main:app") and apisvc["healthCheckPath"] == "/api/health"
    vite = (REPO_ROOT / "web" / "vite.config.ts").read_text(encoding="utf-8")
    assert "base: '/'" in vite  # relative './' breaks nested SPA rewrites
    lock = json.loads((REPO_ROOT / "web" / "package-lock.json").read_text(encoding="utf-8"))
    pkg = json.loads((REPO_ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    root_pkg = lock["packages"][""]
    assert root_pkg.get("dependencies") == pkg.get("dependencies")
    assert root_pkg.get("devDependencies") == pkg.get("devDependencies")
    assert "node_modules/@rollup/rollup-linux-x64-gnu" in lock["packages"]
