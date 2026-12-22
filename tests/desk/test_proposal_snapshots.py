"""Per-session proposal snapshots (20261223_desk_proposal_snapshots.sql).

desk_publish_run re-dates carried-over proposal rows to each new run, so the previous session's
proposal set cannot be rebuilt from live rows after a publish. The publish now stores an immutable
snapshot per run; the API memo draft and the EOD memo read the latest one strictly before the session.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any, Mapping
import uuid

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from risk.desk.repository import _TABLE_SPECS, ALLOWED_RPCS, DeskRepositoryError  # noqa: E402
from risk.desk.snapshots import parse_prev_proposal_snapshot, read_prev_proposal_snapshot  # noqa: E402

MIGRATION_PATH = REPO_ROOT / "supabase" / "migrations" / "20261223_desk_proposal_snapshots.sql"
SCHEMA_SQL_PATH = REPO_ROOT / "supabase" / "schema.sql"


# ---------------------------------------------------------------------------
# Static: parity, allowlist, fail-closed parsing
# ---------------------------------------------------------------------------
def test_migration_embedded_in_schema_and_rpc_allowlisted() -> None:
    mig = MIGRATION_PATH.read_text(encoding="utf-8")
    assert mig in SCHEMA_SQL_PATH.read_text(encoding="utf-8"), "schema.sql must embed the migration verbatim"
    assert "desk_read_prev_proposal_snapshot" in ALLOWED_RPCS
    # Internal writers are never callable through the service API.
    assert not {"desk_capture_proposal_snapshot", "desk_proposal_snapshot_on_refresh"} & set(ALLOWED_RPCS)
    lower = mig.lower()
    assert "enable row level security" in lower and "owner to desk_owner" in lower
    assert "session_date < p_before" in lower  # strictly earlier sessions only


def _snap(ws: str, session: str, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = rows if rows is not None else [
        {"workspace_id": ws, "ticker": "AAA", "as_of": session, "action": "cut_ratio", "status": "proposed"},
    ]
    return {"workspace_id": ws, "session_date": session, "row_count": len(rows), "rows": rows}


def test_parse_prev_snapshot_is_fail_closed() -> None:
    ws = str(uuid.uuid4())
    before = date(2026, 12, 11)
    rows, d = parse_prev_proposal_snapshot(_snap(ws, "2026-12-10"), ws, before)
    assert d == date(2026, 12, 10) and rows is not None and rows[0]["ticker"] == "AAA"
    # An empty set is a valid observation only because the snapshot states its session.
    assert parse_prev_proposal_snapshot(_snap(ws, "2026-12-10", []), ws, before) == ([], date(2026, 12, 10))
    bad = [
        None,
        "x",
        _snap(ws, "2026-12-11"),  # same session: look-ahead
        _snap(ws, "2026-12-14"),  # later session: look-ahead
        _snap(str(uuid.uuid4()), "2026-12-10"),  # another workspace
        {**_snap(ws, "2026-12-10"), "row_count": 2},  # count disagrees
        {**_snap(ws, "2026-12-10"), "row_count": True},
        {**_snap(ws, "2026-12-10"), "session_date": "not-a-date"},
        _snap(ws, "2026-12-10", [{"workspace_id": ws, "ticker": "AAA", "as_of": "2026-12-09"}]),  # mixed date
        _snap(ws, "2026-12-10", [{"workspace_id": ws, "ticker": "AAA", "as_of": "2026-12-10",
                                  "status": "superseded"}]),
        _snap(ws, "2026-12-10", ["AAA"]),  # type: ignore[list-item]
    ]
    for res in bad:
        assert parse_prev_proposal_snapshot(res, ws, before) == (None, None), res


def test_read_prev_snapshot_rpc_errors_and_absence_mean_no_comparison() -> None:
    ws = uuid.uuid4()

    class _Repo:
        def __init__(self, res: Any = None, exc: Exception | None = None) -> None:
            self.res, self.exc, self.calls = res, exc, []

        def rpc(self, name: str, params: dict[str, Any]) -> Any:
            self.calls.append((name, params))
            if self.exc is not None:
                raise self.exc
            return self.res

    assert read_prev_proposal_snapshot(None, ws, date(2026, 12, 11)) == (None, None)
    absent = _Repo(None)
    assert read_prev_proposal_snapshot(absent, ws, date(2026, 12, 11)) == (None, None)
    assert absent.calls == [("desk_read_prev_proposal_snapshot", {"p_workspace_id": ws, "p_before": "2026-12-11"})]
    missing_fn = _Repo(exc=DeskRepositoryError("function does not exist", status_code=404, code="PGRST202"))
    assert read_prev_proposal_snapshot(missing_fn, ws, date(2026, 12, 11)) == (None, None)


def test_eod_prefers_snapshot_and_falls_back_to_pre_publish_read(monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.build_desk_state as bds

    ws, run = uuid.uuid4(), uuid.uuid4()
    calls: list[str] = []
    monkeypatch.setattr(bds, "_read_prev_session_proposals",
                        lambda *a, **k: (calls.append("live"), ([{"live": True}], date(2026, 12, 9)))[1])

    class _Repo:
        def __init__(self, res: Any) -> None:
            self.res = res

        def rpc(self, name: str, params: dict[str, Any]) -> Any:
            calls.append(name)
            return self.res

    rows, d = bds._prev_session_proposals_for_memo(_Repo(_snap(str(ws), "2026-12-10")), ws, run, date(2026, 12, 11))
    assert d == date(2026, 12, 10) and rows and rows[0]["ticker"] == "AAA"
    assert calls == ["desk_read_prev_proposal_snapshot"]  # snapshot found: no live read
    calls.clear()
    assert bds._prev_session_proposals_for_memo(_Repo(None), ws, run, date(2026, 12, 11)) == (
        [{"live": True}], date(2026, 12, 9))
    assert calls == ["desk_read_prev_proposal_snapshot", "live"]


# ---------------------------------------------------------------------------
# PostgreSQL
# ---------------------------------------------------------------------------
class _PgRepo:
    """service_role adapter with DeskRepository.page/rpc semantics (single page, generic RPC)."""

    supports_rate_limits = False

    def __init__(self, db_url: str) -> None:
        self.db_url = db_url
        self.rpc_log: list[tuple[str, dict[str, Any]]] = []

    def page(self, table: str, workspace_id: uuid.UUID, *, cursor: str | None = None, limit: int = 100,
             filters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        import psycopg
        from psycopg import sql

        ws_col, order_spec = _TABLE_SPECS[table]
        clauses = [sql.SQL("{} = %s").format(sql.Identifier(ws_col))]
        params: list[Any] = [str(workspace_id)]
        for col, val in (filters or {}).items():
            if val is None:
                clauses.append(sql.SQL("{} IS NULL").format(sql.Identifier(col)))
            else:
                clauses.append(sql.SQL("{} = %s").format(sql.Identifier(col)))
                params.append(val.isoformat() if isinstance(val, (date, datetime)) else str(val))
        order_sql = sql.SQL(", ").join(
            sql.SQL("{} {}").format(sql.Identifier(c), sql.SQL("DESC" if d == "desc" else "ASC"))
            for c, d in order_spec
        )
        query = sql.SQL("SELECT to_jsonb(t) FROM public.{} t WHERE {} ORDER BY {} LIMIT %s").format(
            sql.Identifier(table), sql.SQL(" AND ").join(clauses), order_sql)
        with psycopg.connect(self.db_url, autocommit=False) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE service_role")
                cur.execute(query, [*params, limit])
                rows = [r[0] for r in cur.fetchall()]
            conn.commit()
        return {"items": rows, "next_cursor": None, "limit": limit, "workspace_id": str(workspace_id)}

    def rpc(self, name: str, params: dict[str, Any]) -> Any:
        import psycopg
        from psycopg import sql

        assert name in ALLOWED_RPCS, name
        self.rpc_log.append((name, params))

        def _v(v: Any) -> Any:
            if v is None:
                return None
            if isinstance(v, (dict, list)):
                return json.dumps(v, default=str)
            if isinstance(v, bool):
                return "true" if v else "false"
            if isinstance(v, (date, datetime)):
                return v.isoformat()
            return str(v)

        args = sql.SQL(", ").join(sql.SQL("{} => %s").format(sql.Identifier(k)) for k in params)
        query = sql.SQL("SELECT public.{}({})").format(sql.Identifier(name), args)
        try:
            with psycopg.connect(self.db_url, autocommit=False) as conn:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL ROLE service_role")
                    cur.execute(query, [_v(v) for v in params.values()])
                    res = cur.fetchone()[0]
                conn.commit()
                return res
        except psycopg.Error as exc:
            raise DeskRepositoryError(str(exc), status_code=400, code=exc.sqlstate,
                                      hint=exc.diag.message_hint if exc.diag else None) from exc

    def get_active_demo_workspace(self) -> dict[str, Any] | None:
        return None


def _bootstrap_policy_id(ws: uuid.UUID, as_of: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"desk:bootstrap-policy:{ws}:{as_of}"))


def _sessions() -> tuple[date, date, date]:
    """Three consecutive weekdays in the future, so the bootstrap policy (approved now) precedes them."""
    d1 = datetime.now(timezone.utc).date() + timedelta(days=14)
    while d1.weekday() != 0:  # Monday
        d1 += timedelta(days=1)
    return d1, d1 + timedelta(days=1), d1 + timedelta(days=2)


def _row(ticker: str, exchange: str, as_of: str, policy_id: str, action: str, cur: str, prop: str,
         p_next: str | None, reasons: list[dict[str, Any]]) -> dict[str, Any]:
    return {"ticker": ticker, "exchange": exchange, "as_of": as_of, "base_policy_id": policy_id, "action": action,
            "current_ratio_pct": cur, "proposed_ratio_pct": prop, "p_ineligible_next": p_next, "reasons": reasons}


_EVIDENCE = [{"code": "evidence_coverage", "model_score": True, "tier_data": True, "official_list": True,
              "complete": True}]


def _proposals(session: int, as_of: str, policy_id: str) -> list[dict[str, Any]]:
    hbs = _row("HBS", "HNX", as_of, policy_id, "remove", "0.00", "0.00", None,
               [{"code": "regulatory", "category": "regulatory"}])
    if session == 1:
        return [hbs, _row("AAA", "HOSE", as_of, policy_id, "cut_ratio", "40.00", "20.00", "0.65000000",
                          [{"code": "model_cut_cap"}, *_EVIDENCE])]
    # Session 2: HBS carried over unchanged (re-dated), AAA revised to no change, BBB newly restored.
    return [hbs,
            _row("AAA", "HOSE", as_of, policy_id, "no_change", "40.00", "40.00", "0.10000000", list(_EVIDENCE)),
            _row("BBB", "HOSE", as_of, policy_id, "restore", "0.00", "20.00", "0.05000000", list(_EVIDENCE))]


def _payload(ws: uuid.UUID, session: int, as_of: str, policy_id: str, *, bootstrap: bool) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run": {"as_of": as_of, "input_hash": f"hash-{as_of}", "evidence": {"requested_as_of": as_of},
                "data_mode": "full_market_live", "model_version": "test-v1", "config_hash": "cfg-hash-1"},
        "loan_book": {
            "id": str(uuid.uuid4()), "as_of": as_of, "source_kind": "synthetic", "seed": 42,
            "accounts": [{"account_id": "ACC-0001", "base_as_of": as_of, "loan_vnd": 340_000_000, "cash_vnd": 0,
                          "positions": [{"ticker": "AAA", "exchange": "HOSE", "quantity": 50000}]}],
            "content_hash": f"book-{as_of}",
        },
        "proposals": _proposals(session, as_of, policy_id),
        "call_snapshot": {
            "id": str(uuid.uuid4()), "as_of": as_of, "data_mode": "full_market_live",
            "rows": [{
                "account_id": "ACC-0001", "loan_vnd": 340_000_000, "market_collateral_now_vnd": 1_000_000_000,
                "approved_collateral_now_vnd": 500_000_000, "approved_collateral_stress_vnd": 465_000_000,
                "ltv_now": 0.68, "ltv_stress": 0.7311828, "market_ltv_now": 0.34, "market_ltv_stress": 0.3655914,
                "status_now": "OK", "status_stress": "MARGIN_CALL", "shortfall_vnd": 14_500_000,
                "newly_crossing": True, "zero_capacity": False, "data_quality": "OK", "missing_tickers": [],
            }],
            "content_hash": f"snap-{as_of}",
        },
    }
    if bootstrap:
        payload["bootstrap_policy"] = {"id": policy_id, "as_of": as_of, "items": [
            {"exchange": "HNX", "ticker": "HBS", "ratio_pct": "0.00"},
            {"exchange": "HOSE", "ticker": "AAA", "ratio_pct": "40.00"},
        ]}
    return payload


def _publish(repo: _PgRepo, ws: uuid.UUID, session: int, as_of: date, policy_id: str,
             expected_run: str | None) -> dict[str, Any]:
    first = expected_run is None
    return repo.rpc("desk_publish_run", {
        "p_workspace_id": ws,
        "p_payload": _payload(ws, session, as_of.isoformat(), policy_id, bootstrap=first),
        "p_expected_policy_id": None if first else policy_id,
        "p_expected_source_run_id": expected_run,
    })


def _snapshots(db: str, ws: uuid.UUID) -> list[tuple[Any, ...]]:
    import psycopg

    with psycopg.connect(db) as conn, conn.cursor() as cur:
        cur.execute("SELECT run_id::text, session_date, row_count, content_hash, capture_kind, rows "
                    "FROM public.desk_proposal_snapshots WHERE workspace_id = %s ORDER BY session_date", (ws,))
        return cur.fetchall()


def _setup_demo(db: str) -> tuple[uuid.UUID, uuid.UUID]:
    import psycopg

    ws, maker = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(db) as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO public.workspaces (id, kind, generation) VALUES (%s, 'demo', 1)", (ws,))
        cur.execute("INSERT INTO public.workspace_members (workspace_id, user_id, role) VALUES (%s, %s, 'maker')",
                    (ws, maker))
    return ws, maker


def test_pg_snapshot_written_once_per_publish_and_immutable(desk_pg_db: str) -> None:
    import psycopg
    from psycopg import errors

    repo = _PgRepo(desk_pg_db)
    ws, _maker = _setup_demo(desk_pg_db)
    d1, _d2, _d3 = _sessions()
    pol = _bootstrap_policy_id(ws, d1.isoformat())
    res1 = _publish(repo, ws, 1, d1, pol, None)
    snaps = _snapshots(desk_pg_db, ws)
    assert len(snaps) == 1
    run_id, session, count, chash, kind, rows = snaps[0]
    assert (run_id, session, count, kind) == (res1["run_id"], d1, 2, "refresh")
    assert sorted(r["ticker"] for r in rows) == ["AAA", "HBS"]
    assert {r["as_of"] for r in rows} == {d1.isoformat()} and {r["run_id"] for r in rows} == {res1["run_id"]}

    # Replaying the same publish (same run) writes nothing new.
    again = repo.rpc("desk_publish_run", {"p_workspace_id": ws,
                                          "p_payload": _payload(ws, 1, d1.isoformat(), pol, bootstrap=False),
                                          "p_expected_policy_id": pol, "p_expected_source_run_id": res1["run_id"]})
    assert again["run_id"] == res1["run_id"]
    assert _snapshots(desk_pg_db, ws) == snaps

    with psycopg.connect(desk_pg_db) as conn:
        for stmt in ("UPDATE public.desk_proposal_snapshots SET row_count = 0, rows = '[]'::jsonb WHERE workspace_id = %s",
                     "DELETE FROM public.desk_proposal_snapshots WHERE workspace_id = %s"):
            with pytest.raises(errors.ObjectNotInPrerequisiteState):
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(stmt, (ws,))
        with pytest.raises(errors.ObjectNotInPrerequisiteState):
            with conn.transaction(), conn.cursor() as cur:
                cur.execute("TRUNCATE public.desk_proposal_snapshots")
        # Neither the API roles nor service_role can touch the table directly; reads go through the RPC.
        for role in ("service_role", "authenticated", "anon"):
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(f"SET LOCAL ROLE {role}")
                    cur.execute("SELECT 1 FROM public.desk_proposal_snapshots")
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(f"SET LOCAL ROLE {role}")
                    cur.execute("SELECT public.desk_capture_proposal_snapshot(%s, %s::uuid, 0, 'refresh')",
                                (ws, res1["run_id"]))
        for role in ("authenticated", "anon"):
            with pytest.raises(errors.InsufficientPrivilege):
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(f"SET LOCAL ROLE {role}")
                    cur.execute("SELECT public.desk_read_prev_proposal_snapshot(%s, %s)", (ws, d1))
    assert _snapshots(desk_pg_db, ws) == snaps


def test_pg_redating_carried_rows_keeps_older_snapshots_and_reads_never_look_ahead(desk_pg_db: str) -> None:
    import psycopg

    repo = _PgRepo(desk_pg_db)
    ws, _maker = _setup_demo(desk_pg_db)
    d1, d2, d3 = _sessions()
    pol = _bootstrap_policy_id(ws, d1.isoformat())
    res1 = _publish(repo, ws, 1, d1, pol, None)
    before = _snapshots(desk_pg_db, ws)
    res2 = _publish(repo, ws, 2, d2, pol, res1["run_id"])
    assert res2["proposal_refresh"]["carried_over"] == 1  # HBS re-dated to the d2 run

    with psycopg.connect(desk_pg_db) as conn, conn.cursor() as cur:
        cur.execute("SELECT as_of, run_id::text FROM public.proposals WHERE workspace_id = %s AND ticker = 'HBS'", (ws,))
        assert cur.fetchall() == [(d2, res2["run_id"])]  # the live row no longer shows session d1
    after = _snapshots(desk_pg_db, ws)
    assert after[0] == before[0]  # the d1 snapshot is unchanged by the re-dating
    assert [(s[1], s[2]) for s in after] == [(d1, 2), (d2, 3)]

    # Strictly-before reads: the same or a later session's snapshot is never returned.
    def _read(day: date) -> Any:
        return repo.rpc("desk_read_prev_proposal_snapshot", {"p_workspace_id": ws, "p_before": day.isoformat()})

    assert _read(d1) is None
    got = _read(d2)
    assert got["session_date"] == d1.isoformat() and got["run_id"] == res1["run_id"]
    assert sorted((r["ticker"], r["action"]) for r in got["rows"]) == [("AAA", "cut_ratio"), ("HBS", "remove")]
    assert _read(d3)["session_date"] == d2.isoformat()
    rows, prev_d = read_prev_proposal_snapshot(repo, ws, d2)
    assert prev_d == d1 and rows is not None and {r["as_of"] for r in rows} == {d1.isoformat()}
    with pytest.raises(DeskRepositoryError):
        repo.rpc("desk_read_prev_proposal_snapshot", {"p_workspace_id": uuid.uuid4(), "p_before": d2.isoformat()})


def test_pg_backfill_captures_current_run_and_absent_snapshot_falls_back(desk_pg_db: str) -> None:
    """A session published before the migration has no snapshot: EOD falls back to the live pre-publish
    read, and the migration's one-time backfill captures the current run while it still carries its session."""
    import psycopg
    import scripts.build_desk_state as bds

    repo = _PgRepo(desk_pg_db)
    ws, _maker = _setup_demo(desk_pg_db)
    d1, d2, _d3 = _sessions()
    pol = _bootstrap_policy_id(ws, d1.isoformat())
    with psycopg.connect(desk_pg_db) as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE public.audit_log DISABLE TRIGGER trg_desk_proposal_snapshot_on_refresh")
    res1 = _publish(repo, ws, 1, d1, pol, None)
    with psycopg.connect(desk_pg_db) as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE public.audit_log ENABLE TRIGGER trg_desk_proposal_snapshot_on_refresh")
    assert _snapshots(desk_pg_db, ws) == []
    assert read_prev_proposal_snapshot(repo, ws, d2) == (None, None)  # absent -> no comparison from it

    live, live_d = bds._prev_session_proposals_for_memo(repo, ws, uuid.UUID(res1["run_id"]), d2)
    assert live_d == d1 and sorted(r["ticker"] for r in live) == ["AAA", "HBS"]

    # Re-applying the migration backfills the current source run.
    with psycopg.connect(desk_pg_db) as conn, conn.cursor() as cur:
        cur.execute(MIGRATION_PATH.read_text(encoding="utf-8"))
    snaps = _snapshots(desk_pg_db, ws)
    assert [(s[0], s[1], s[2], s[4]) for s in snaps] == [(res1["run_id"], d1, 2, "backfill")]
    snap_rows, snap_d = read_prev_proposal_snapshot(repo, ws, d2)
    assert snap_d == d1
    assert sorted(json.dumps(r, sort_keys=True) for r in snap_rows) == sorted(json.dumps(r, sort_keys=True) for r in live)


def test_pg_api_draft_compares_with_previous_session_like_eod(desk_pg_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import api.desk_routes as desk_routes
    import api.main as api_main
    from rag.index import load_index
    from rag.retriever import HybridRetriever
    from risk.desk.contracts import DeskActor
    import risk.desk.memo as memo_mod
    import scripts.build_desk_state as bds

    repo = _PgRepo(desk_pg_db)
    ws, maker = _setup_demo(desk_pg_db)
    d1, d2, _d3 = _sessions()
    pol = _bootstrap_policy_id(ws, d1.isoformat())
    res1 = _publish(repo, ws, 1, d1, pol, None)
    # The EOD path reads the previous session BEFORE publishing d2 (live rows, as it always did).
    eod_live, eod_live_d = bds._read_prev_session_proposals(repo, ws, uuid.UUID(res1["run_id"]), d2)
    assert eod_live_d == d1
    _publish(repo, ws, 2, d2, pol, res1["run_id"])
    # After the publish the live rows can no longer provide it; the snapshot can, for both paths.
    assert bds._read_prev_session_proposals(repo, ws, uuid.UUID(res1["run_id"]), d2) == (None, None)
    eod_rows, eod_d = bds._prev_session_proposals_for_memo(repo, ws, None, d2)
    assert eod_d == d1

    captured: list[tuple[dict[str, Any], Any]] = []
    real_build = memo_mod.build_memo_context

    def _capture(*args: Any, **kwargs: Any) -> Any:
        ctx = real_build(*args, **kwargs)
        captured.append((kwargs, ctx))
        return ctx

    def _resolve(authorization: str | None, workspace_id: uuid.UUID, **_kw: Any) -> DeskActor:
        return DeskActor(user_id=maker, email="maker@demo.local", role="maker", workspace_id=workspace_id,
                         authenticated=True)

    monkeypatch.setattr(memo_mod, "build_memo_context", _capture)
    monkeypatch.setattr(desk_routes, "get_desk_repository", lambda: repo)
    monkeypatch.setattr(desk_routes, "resolve_actor", _resolve)
    monkeypatch.setattr(desk_routes, "_memo_retriever", lambda: HybridRetriever(load_index(), embed_query=None))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    client = TestClient(api_main.app)
    res = client.post(f"/api/desk/workspaces/{ws}/memos/draft", json={},
                      headers={"Authorization": "Bearer maker-token", "Idempotency-Key": str(uuid.uuid4())})
    assert res.status_code == 201, res.text
    assert ("desk_read_prev_proposal_snapshot", {"p_workspace_id": ws, "p_before": d2.isoformat()}) in repo.rpc_log

    api_kwargs, api_ctx = captured[-1]
    assert api_kwargs["prev_proposals_as_of"] == d1
    api_props = api_ctx.prompt_facts["proposals"]
    assert api_props["has_previous_session"] is True
    assert (api_props["delta_cut_ratio_count"], api_props["delta_restore_count"], api_props["delta_remove_count"]) \
        == (-1, 1, 0)
    assert api_props["new_restore_tickers"] == ["BBB"]

    # Same data through the EOD inputs (pre-publish live read and snapshot read) -> same comparison.
    keys = ("has_previous_session", "delta_actionable_count", "delta_remove_count", "delta_cut_ratio_count",
            "delta_restore_count", "new_remove_tickers", "new_cut_tickers", "new_restore_tickers")
    base = {k: v for k, v in api_kwargs.items() if k not in ("prev_proposals", "prev_proposals_as_of")}
    for prev_rows, prev_d in ((eod_live, eod_live_d), (eod_rows, eod_d)):
        ctx = real_build(d2, **{**base, "prev_proposals": prev_rows, "prev_proposals_as_of": prev_d})
        assert {k: ctx.prompt_facts["proposals"][k] for k in keys} == {k: api_props[k] for k in keys}

    # The published memo states the comparison (not "unavailable").
    published = next(p for n, p in repo.rpc_log if n == "desk_publish_memo_requested")["p_payload"]
    assert "BBB" in json.dumps(published, ensure_ascii=False)


def test_pg_api_draft_without_snapshot_has_no_proposal_comparison(desk_pg_db: str,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    import psycopg
    import api.desk_routes as desk_routes
    import api.main as api_main
    from rag.index import load_index
    from rag.retriever import HybridRetriever
    from risk.desk.contracts import DeskActor
    import risk.desk.memo as memo_mod

    repo = _PgRepo(desk_pg_db)
    ws, maker = _setup_demo(desk_pg_db)
    d1, d2, _d3 = _sessions()
    pol = _bootstrap_policy_id(ws, d1.isoformat())
    with psycopg.connect(desk_pg_db) as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE public.audit_log DISABLE TRIGGER trg_desk_proposal_snapshot_on_refresh")
    res1 = _publish(repo, ws, 1, d1, pol, None)  # "published before the migration": no snapshot
    with psycopg.connect(desk_pg_db) as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE public.audit_log ENABLE TRIGGER trg_desk_proposal_snapshot_on_refresh")
    _publish(repo, ws, 2, d2, pol, res1["run_id"])
    assert [s[1] for s in _snapshots(desk_pg_db, ws)] == [d2]  # only the current session's own snapshot

    captured: list[tuple[dict[str, Any], Any]] = []
    real_build = memo_mod.build_memo_context

    def _capture(*args: Any, **kwargs: Any) -> Any:
        ctx = real_build(*args, **kwargs)
        captured.append((kwargs, ctx))
        return ctx

    monkeypatch.setattr(memo_mod, "build_memo_context", _capture)
    monkeypatch.setattr(desk_routes, "get_desk_repository", lambda: repo)
    monkeypatch.setattr(desk_routes, "resolve_actor", lambda authorization, workspace_id, **_kw: DeskActor(
        user_id=maker, email="maker@demo.local", role="maker", workspace_id=workspace_id, authenticated=True))
    monkeypatch.setattr(desk_routes, "_memo_retriever", lambda: HybridRetriever(load_index(), embed_query=None))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    res = TestClient(api_main.app).post(f"/api/desk/workspaces/{ws}/memos/draft", json={},
                                        headers={"Authorization": "Bearer maker-token",
                                                 "Idempotency-Key": str(uuid.uuid4())})
    assert res.status_code == 201, res.text
    kwargs, ctx = captured[-1]
    # The d2 snapshot (same session) is never used as "previous"; nothing is invented.
    assert kwargs["prev_proposals"] is None and kwargs["prev_proposals_as_of"] is None
    props = ctx.prompt_facts["proposals"]
    assert props["has_previous_session"] is False
    assert props["delta_cut_ratio_count"] is None and props["new_restore_tickers"] == []


def test_pg_a_failing_snapshot_capture_never_blocks_the_publish(desk_pg_db: str) -> None:
    """The snapshot only feeds memo comparisons: if capturing it fails, the run still publishes (no snapshot)."""
    import psycopg

    repo = _PgRepo(desk_pg_db)
    ws, _maker = _setup_demo(desk_pg_db)
    d1, _d2, _d3 = _sessions()
    pol = _bootstrap_policy_id(ws, d1.isoformat())
    with psycopg.connect(desk_pg_db, autocommit=True) as conn:
        conn.execute("ALTER FUNCTION public.desk_capture_proposal_snapshot(uuid, uuid, integer, text) RENAME TO desk_capture_proposal_snapshot_real")
        conn.execute("""CREATE FUNCTION public.desk_capture_proposal_snapshot(p_ws uuid, p_run uuid, p_count integer, p_kind text)
                        RETURNS void LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'simulated capture failure'; END $$""")
    try:
        res = _publish(repo, ws, 1, d1, pol, None)
        assert res["run_id"]
        assert _snapshots(desk_pg_db, ws) == []
    finally:
        with psycopg.connect(desk_pg_db, autocommit=True) as conn:
            conn.execute("DROP FUNCTION public.desk_capture_proposal_snapshot(uuid, uuid, integer, text)")
            conn.execute("ALTER FUNCTION public.desk_capture_proposal_snapshot_real(uuid, uuid, integer, text) RENAME TO desk_capture_proposal_snapshot")
