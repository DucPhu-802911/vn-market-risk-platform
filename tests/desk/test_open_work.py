"""Audit 2026-12-24 (B1, B9, B15, B16): what happens to the other open work around an approval."""
from __future__ import annotations

from datetime import date
import logging
import uuid

import pytest

from api import desk_routes
from tests.desk.test_api import desk_api_env  # noqa: F401 - fixture
from tests.desk.test_schedule_dispatch_check import db  # noqa: F401 - fixture
from tests.desk.test_workflow import _call_transition, _command, _seed_demo_workspace


def _decide(conn, env, ticker, actor="maker_id", **payload):
    p = env["proposals"][ticker]
    return _call_transition(conn, env["ws_id"], env[actor], _command(
        "decide_proposal", entity_id=p["id"], revision=p["revision"], **(payload or {"action": "approve"})))["entity"]["id"]


def _batch(conn, env, *decisions, submit=False, policy=None):
    b = _call_transition(conn, env["ws_id"], env["maker_id"], _command(
        "create_batch", decision_ids=list(decisions), base_policy_id=str(policy or env["pol_v1"]),
        run_id=str(env["run_dec10"])))["entity"]["id"]
    if submit:
        _call_transition(conn, env["ws_id"], env["maker_id"], _command("submit_batch", entity_id=b, revision=1))
    return b


def _review(conn, env, batch, action, reason=None):
    return _call_transition(conn, env["ws_id"], env["checker1_id"], _command(
        "review_batch", entity_id=batch, revision=2, action=action, reason=reason))


def _maker_rpc(conn, name, env, entity, revision, actor="maker_id"):
    with conn.transaction():
        conn.execute("SET LOCAL ROLE service_role")
        return conn.execute(f"SELECT public.{name}(%s,%s,%s,%s,%s)",
                            (env["ws_id"], env[actor], entity, revision, uuid.uuid4())).fetchone()[0]


def _one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()


@pytest.fixture()
def pg(desk_pg_db):
    import psycopg

    with psycopg.connect(desk_pg_db, autocommit=True) as conn:
        yield conn, _seed_demo_workspace(conn)


@pytest.mark.parametrize("other_submitted", [False, True])
def test_approval_keeps_the_other_proposals_decidable_and_closes_their_batch(pg, other_submitted):
    conn, env = pg
    aaa = _batch(conn, env, _decide(conn, env, "AAA"), submit=True)
    bbb_decision = _decide(conn, env, "BBB")
    other = _batch(conn, env, bbb_decision, submit=other_submitted)
    v2 = _review(conn, env, aaa, "approve")["policy_version"]["id"]

    assert _one(conn, "select status from batches where id=%s", other)[0] == "invalidated"
    status, base = _one(conn, "select status, base_policy_id from proposals where id=%s", env["proposals"]["BBB"]["id"])
    assert (status, str(base)) == ("decided", v2)
    # The approved proposal is history: it keeps the policy it was approved against.
    status, base = _one(conn, "select status, base_policy_id from proposals where id=%s", env["proposals"]["AAA"]["id"])
    assert (status, base) == ("approved", env["pol_v1"])
    # The kept decision goes straight into a new batch, and a second approval works.
    again = _batch(conn, env, bbb_decision, submit=True, policy=v2)
    assert _review(conn, env, again, "approve")["policy_version"]["version"] == 3
    after = _one(conn, "select after_state from audit_log where workspace_id=%s and action='open_proposals_moved' "
                       "order by (after_state->>'batches_closed')::int desc limit 1", env["ws_id"])[0]
    assert (after["proposals_moved"], after["batches_closed"]) == (2, 1)


def test_a_proposal_is_in_one_open_batch_and_a_draft_can_be_discarded(pg):
    import psycopg

    conn, env = pg
    decision = _decide(conn, env, "AAA")
    draft = _batch(conn, env, decision)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match=f"AAA is already in batch {draft[:8]}"):
        _batch(conn, env, decision)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _maker_rpc(conn, "desk_discard_batch", env, draft, 1, actor="checker1_id")
    assert _maker_rpc(conn, "desk_discard_batch", env, draft, 1)["status"] == "invalidated"
    assert _maker_rpc(conn, "desk_discard_batch", env, draft, 1)["revision"] == 2  # a retry is harmless
    assert _one(conn, "select count(*) from audit_log where action='batch_discarded'")[0] == 1
    submitted = _batch(conn, env, decision, submit=True)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="Only a draft"):
        _maker_rpc(conn, "desk_discard_batch", env, submitted, 2)


def test_maker_decides_again_after_a_rejection(pg):
    import psycopg

    conn, env = pg
    prop = env["proposals"]["AAA"]["id"]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _maker_rpc(conn, "desk_reopen_proposal", env, prop, 1, actor="checker1_id")
    _review(conn, env, _batch(conn, env, _decide(conn, env, "AAA"), submit=True), "reject", "too low")
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        _decide(conn, env, "AAA")
    assert _maker_rpc(conn, "desk_reopen_proposal", env, prop, 1)["status"] == "proposed"
    second = _decide(conn, env, "AAA", action="override", ratio_pct="30.00", reason="as the checker asked")
    assert _review(conn, env, _batch(conn, env, second, submit=True), "approve")["policy_version"]["version"] == 2
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState, match="Only a rejected"):
        _maker_rpc(conn, "desk_reopen_proposal", env, prop, 1)


# ----------------------------------------------------------------------------------- database-side start
JOBS = """create table if not exists public.desk_jobs (kind text, status text, attempts int, created_at timestamptz default now());
truncate public.desk_jobs"""


def _start(conn):
    return conn.execute("select ops.dispatch_queued_desk_refresh()").fetchone()[0]


def test_queued_approval_starts_the_worker_once_then_retries_slowly(db):  # noqa: F811
    db.execute(JOBS)
    assert _start(db) is None  # nothing queued
    db.execute("insert into public.desk_jobs (kind, status, attempts) values ('recompute_calls', 'queued', 0)")
    assert _start(db) is not None
    assert _start(db) is None  # already started for this job
    db.execute("update ops.workflow_dispatches set dispatched_at = now() - interval '11 minutes'")
    db.execute("update public.desk_jobs set created_at = now() - interval '12 minutes'")
    assert _start(db) is not None  # still waiting after ten minutes
    # A second approval does not wait for that pause.
    db.execute("insert into public.desk_jobs (kind, status, attempts, created_at) "
               "values ('recompute_calls', 'queued', 0, now() + interval '1 second')")
    assert _start(db) is not None


@pytest.mark.parametrize("row", [("running", 1, "0"), ("queued", 3, "0"), ("succeeded", 1, "0"), ("queued", 0, "3 hours")])
def test_finished_exhausted_or_old_jobs_do_not_start_the_worker(db, row):  # noqa: F811
    db.execute(JOBS)
    db.execute("insert into public.desk_jobs values ('recompute_calls', %s, %s, now() - %s::interval)", row)
    assert _start(db) is None


# ------------------------------------------------------------------------------------------------- API
def test_calls_while_recomputing_have_no_ltv_basis_and_still_answer_202(desk_api_env, monkeypatch):  # noqa: F811
    """The database sends ltv_basis null while recomputing; the page then showed 503 until the job ended."""
    client, repo = desk_api_env
    monkeypatch.setattr(repo, "rpc", lambda _name, params: {
        "status": "recomputing", "workspace_id": str(repo.demo_ws_id), "items": [], "next_cursor": None,
        "ltv_basis": None, "status_counts": None, "limit": params["p_limit"], "job_id": str(uuid.uuid4()),
        "job_status": "queued"})
    response = client.get(f"/api/desk/workspaces/{repo.demo_ws_id}/calls")
    assert (response.status_code, response.json()["status"], response.json()["ltv_basis"]) == (202, "recomputing", None)


def test_api_says_why_it_did_not_start_the_worker(monkeypatch, caplog):
    for name in ("DESK_GITHUB_DISPATCH_TOKEN", "GITHUB_DISPATCH_TOKEN", "DESK_GITHUB_REPOSITORY", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(name, raising=False)
    with caplog.at_level(logging.WARNING, logger="api.desk"):
        assert desk_routes.dispatch_desk_refresh(uuid.uuid4()) is False
    assert "DESK_GITHUB_DISPATCH_TOKEN" in caplog.text


@pytest.mark.parametrize(("path", "rpc"), [("batches", "desk_discard_batch"), ("proposals", "desk_reopen_proposal")])
def test_discard_and_reopen_routes(desk_api_env, monkeypatch, path, rpc):  # noqa: F811
    client, repo = desk_api_env
    seen = {}
    entity = uuid.uuid4()
    monkeypatch.setattr(repo, "rpc", lambda name, params: seen.update(name=name, **params) or {"id": str(entity)})
    action = "discard" if path == "batches" else "reopen"
    url = f"/api/desk/workspaces/{repo.demo_ws_id}/{path}/{entity}/{action}"
    assert client.post(url, json={"expected_revision": 1}, headers={"Idempotency-Key": str(uuid.uuid4())}).status_code in (401, 403)
    assert seen == {}
    monkeypatch.setattr(desk_routes, "_enforce_mutation_rate_limit", lambda *a, **k: None, raising=False)
    ok = client.post(url, json={"expected_revision": 1},
                     headers={"Idempotency-Key": str(uuid.uuid4()), "Authorization": "Bearer maker-token"})
    assert ok.status_code == 200 and seen["name"] == rpc and seen["p_actor_id"] == repo.maker_id


# -------------------------------------------------------------------------------------- approval job
def test_approval_job_brings_new_proposals_and_a_memo_on_the_new_policy():
    from scripts.build_desk_state import build_desk_state
    from tests.desk.test_pipeline import _InMemoryLifecycleRepo, _make_minimal_market_inputs

    as_of, ws, v2 = date(2026, 12, 11), uuid.uuid4(), uuid.uuid4()
    repo = _InMemoryLifecycleRepo()
    repo.add_workspace(ws, "demo")
    inputs = _make_minimal_market_inputs(as_of)
    v1 = build_desk_state(as_of, workspace_id=ws, repo=repo, inputs=inputs)
    repo.policies[str(v2)] = {"workspace_id": str(ws), "id": str(v2), "version": 2, "parent_id": v1["published"]["policy_id"],
                              "batch_id": str(uuid.uuid4()), "as_of": "2026-12-11", "approved_by": str(uuid.uuid4()),
                              "approved_at": "2026-12-11T10:00:00Z", "source_kind": "approved_batch"}
    repo.policy_items[str(v2)] = [{"workspace_id": str(ws), "policy_id": str(v2), "exchange": e, "ticker": t, "ratio_pct": r}
                                  for e, t, r in (("HNX", "HBS", "0.00"), ("HOSE", "AAA", "30.00"), ("HOSE", "BBB", "40.00"))]
    repo.workspaces[str(ws)]["current_policy_id"] = str(v2)
    sent = []
    original = repo.rpc
    repo.rpc = lambda name, params: sent.append((name, params)) or original(name, params)

    result = build_desk_state(as_of, workspace_id=ws, job_id=uuid.uuid4(), repo=repo, inputs=inputs)
    rows = next(p["p_payload"]["proposals"] for n, p in sent if n == "desk_publish_run")
    assert rows and {r["base_policy_id"] for r in rows} == {str(v2)}
    assert next(r for r in rows if r["ticker"] == "AAA")["current_ratio_pct"] in ("30", "30.00")
    assert "memo" in result and "desk_publish_memo_checked" in [n for n, _ in sent]

    # A workspace that already holds a newer session keeps its proposals.
    newer = uuid.uuid4()
    repo.runs[str(newer)] = {"workspace_id": str(ws), "id": str(newer), "as_of": "2026-12-14", "created_at": "2026-12-14T10:00:00Z"}
    repo.workspaces[str(ws)]["source_run_id"] = str(newer)
    old = build_desk_state(as_of, workspace_id=ws, job_id=uuid.uuid4(), repo=repo, inputs=inputs, dry_run=True)
    assert old["counts"]["proposals"] == 0
