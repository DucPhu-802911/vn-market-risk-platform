"""Failed pg_cron workflow starts become visible (audit L16). `cron`, `net` and `vault` are stand-ins."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Any, Iterator

import pytest

from api import schedule_status
from tests.desk.conftest import create_disposable_database, drop_disposable_database

SQL = (Path(__file__).resolve().parents[2] / "ops" / "vn_schedules.sql").read_text(encoding="utf-8")
STANDINS = """
create schema cron; create schema net; create schema vault;
create table cron.job_run_details (runid bigserial primary key, command text, status text, return_message text,
                                   start_time timestamptz default now());
create function cron.schedule(text, text, text) returns bigint language sql as 'select 1::bigint';
create table net._http_response (id bigint, status_code integer, content_type text, headers jsonb, content text,
                                 timed_out boolean, error_msg text, created timestamptz not null default now());
create sequence net.ids;
create function net.http_post(url text, body jsonb, headers jsonb, timeout_milliseconds integer) returns bigint
  language sql as $$ select nextval('net.ids') $$;
create table vault.decrypted_secrets (name text, decrypted_secret text);
insert into vault.decrypted_secrets values ('github_vn_dispatch_token', 'test-token-value');
"""


@pytest.fixture()
def db(desk_pg_admin_url: str) -> Iterator[Any]:
    import psycopg

    name, url = create_disposable_database(desk_pg_admin_url)
    try:
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(STANDINS)
            sql = re.sub(r"(?m)^CREATE EXTENSION .*$", "", SQL)
            conn.execute(sql)
            conn.execute(sql)  # safe to re-run
            yield conn
    finally:
        drop_disposable_database(desk_pg_admin_url, name)


def _status(conn: Any) -> dict:
    conn.execute("select ops.check_vn_dispatches()")
    return conn.execute("select public.ops_dispatch_status()").fetchone()[0]


def _dispatch(conn: Any, workflow: str) -> int:
    return conn.execute("select ops.dispatch_vn_workflow(%s)", (workflow,)).fetchone()[0]


def _answer(conn: Any, request_id: int, code: int | None, content: str = "", created: str = "now()", **kw: Any) -> None:
    conn.execute(f"insert into net._http_response (id, status_code, content, timed_out, error_msg, created) "
                 f"values (%s, %s, %s, %s, %s, {created})", (request_id, code, content, kw.get("timed_out"), kw.get("error_msg")))


def test_expired_token_is_recorded_and_clears_after_a_good_start(db: Any) -> None:
    _answer(db, _dispatch(db, "daily_ingest.yml"), 204)
    _answer(db, _dispatch(db, "morning_brief.yml"), 401, '{"message": "Bad credentials"}')
    raw = _status(db)
    by = {w["workflow"]: w for w in raw["workflows"]}
    assert by["daily_ingest.yml"]["ok"] is True and by["morning_brief.yml"]["status_code"] == 401
    assert raw["failures_7d"] == 1 and schedule_status._evaluate(raw)["status"] == "failing"
    assert "Bad credentials" in db.execute("select error from ops.workflow_dispatches where not ok").fetchone()[0]

    _answer(db, _dispatch(db, "morning_brief.yml"), 204)
    assert schedule_status._evaluate(_status(db))["status"] == "ok"


def test_timeouts_missing_answers_and_database_failures_count(db: Any) -> None:
    _answer(db, _dispatch(db, "daily_ingest.yml"), None, timed_out=True)
    _dispatch(db, "desk_refresh.yml")
    db.execute("update ops.workflow_dispatches set dispatched_at = now() - interval '1 hour' where workflow = 'desk_refresh.yml'")
    db.execute("insert into cron.job_run_details (command, status, return_message) values "
               "($$SELECT ops.dispatch_vn_workflow('morning_brief.yml')$$, 'failed', 'ERROR: Vault secret is missing')")
    _status(db)
    raw = _status(db)  # a second check adds nothing
    assert {w["workflow"]: w["ok"] for w in raw["workflows"]} == {
        "daily_ingest.yml": False, "desk_refresh.yml": False, "morning_brief.yml": False}
    assert raw["failures_7d"] == 3


def test_pending_and_reused_request_ids_are_not_judged(db: Any) -> None:
    _answer(db, _dispatch(db, "daily_ingest.yml"), 204, created="now() - interval '3 hours'")
    assert _status(db)["workflows"] == []


def test_only_the_service_role_can_read_and_the_token_is_never_stored(db: Any) -> None:
    _answer(db, _dispatch(db, "daily_ingest.yml"), 204)
    for role, allowed in (("anon", False), ("authenticated", False), ("service_role", True)):
        assert db.execute("select has_function_privilege(%s, 'public.ops_dispatch_status()', 'execute')", (role,)).fetchone()[0] is allowed
    assert not db.execute("select has_schema_privilege('anon', 'ops', 'usage')").fetchone()[0]
    dump = str(db.execute("select * from ops.workflow_dispatches").fetchall()) + str(_status(db))
    assert "test-token-value" not in dump


# ------------------------------------------------------------------------------------------ API side
@pytest.fixture(autouse=True)
def _no_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schedule_status, "_cache", None)


def _raw(minutes_ago: int, ok: bool) -> dict:
    at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
    return {"last_checked_at": at, "failures_7d": 0 if ok else 1,
            "workflows": [{"workflow": "morning_brief.yml", "dispatched_at": at, "ok": ok, "status_code": 204 if ok else 401}]}


@pytest.mark.parametrize(("raw", "expected"), [
    (_raw(5, True), "ok"), (_raw(5, False), "failing"), (_raw(90, True), "stale"),
    ({"last_checked_at": None, "workflows": []}, "stale"),
])
def test_endpoint_status(monkeypatch: pytest.MonkeyPatch, raw: dict, expected: str) -> None:
    from fastapi.testclient import TestClient
    import api.main as api_main

    calls: list[int] = []
    monkeypatch.setattr(schedule_status, "_fetch", lambda: calls.append(1) or raw)
    client = TestClient(api_main.app)
    assert client.get("/api/health/schedules").json()["status"] == expected
    client.get("/api/health/schedules")
    assert len(calls) == 1  # cached


def test_endpoint_hides_error_details(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> dict:
        raise RuntimeError("https://project.supabase.co secret")

    monkeypatch.setattr(schedule_status, "_fetch", fail)
    out = schedule_status.read_schedule_status()
    assert out["status"] == "unknown" and "supabase" not in str(out)
