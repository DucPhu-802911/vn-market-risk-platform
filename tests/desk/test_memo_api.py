"""Phase 4 Task 4 tests: memo API routes (read, draft, edit, submit, review) and the EOD memo step."""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import importlib.util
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

import api.desk_routes as desk_routes  # noqa: E402
import api.main as api_main  # noqa: E402
from rag.index import load_index  # noqa: E402
from rag.retriever import HybridRetriever  # noqa: E402
from risk.desk.contracts import DeskActor  # noqa: E402
from risk.desk.repository import DeskRepositoryError  # noqa: E402

_spec = importlib.util.spec_from_file_location("_desk_api_tests", Path(__file__).with_name("test_api.py"))
_desk_api_tests = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(_desk_api_tests)
_InMemoryDeskRepo = _desk_api_tests._InMemoryDeskRepo

_NOW = datetime(2026, 12, 11, 3, 0, 0, tzinfo=timezone.utc).isoformat()


class _InMemoryMemoRepo(_InMemoryDeskRepo):
    """Adds memos/memo_revisions plus desk_publish_memo / desk_memo_transition semantics."""

    def __init__(self) -> None:
        super().__init__()
        self.memos: list[dict[str, Any]] = []
        self.memo_revisions: list[dict[str, Any]] = []
        self.rpc_log: list[tuple[str, dict[str, Any]]] = []
        self._memo_idem: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
        # 20261222_desk_memo_request_replay.sql: key -> (actor, request hash) of the original request
        self._memo_requests: dict[tuple[str, str], tuple[str, str]] = {}
        snap = self.call_snapshots[0]
        snap["run_id"] = str(self.run_id)
        # What the run's proposal refresh recorded (the API checks the proposal set against it).
        self.audit_log.append({
            "workspace_id": str(self.demo_ws_id), "event_id": 900001, "entity_type": "desk_run",
            "entity_id": str(self.run_id), "action": "proposal_refresh_completed",
            "after_state": {"row_count": sum(1 for p in self.proposals if str(p["run_id"]) == str(self.run_id))},
            "created_at": _NOW,
        })

    def page(self, table: str, workspace_id: uuid.UUID, *, cursor: str | None = None, limit: int = 100,
             filters: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if table in {"memos", "memo_revisions"}:
            ws = str(workspace_id)
            rows = [dict(r) for r in getattr(self, table) if r["workspace_id"] == ws]
            for k, v in (filters or {}).items():
                rows = [r for r in rows if str(r.get(k)) == str(v)]
            rows.sort(key=lambda r: (r.get("as_of", ""), r["revision"]), reverse=True)
            return {"items": rows[:limit], "next_cursor": None, "limit": limit, "workspace_id": ws}
        return super().page(table, workspace_id, cursor=cursor, limit=limit, filters=filters)

    # -- helpers mirroring the SQL guards ---------------------------------------------------------
    def _ws_guard(self, ws_id: str) -> dict[str, Any]:
        ws = self.workspaces.get(ws_id)
        if ws is None:
            raise DeskRepositoryError("[DESK_NOT_FOUND] workspace", status_code=400, code="P0002")
        if ws["retired_at"] is not None:
            active = self.get_active_demo_workspace()
            raise DeskRepositoryError("[DESK_CONFLICT] retired", status_code=400, code="55000",
                                      hint=f"active_workspace_id={active['id']}" if active else None)
        return ws

    def _role(self, ws_id: str, actor_id: str) -> str:
        m = next((m for m in self.members if m["workspace_id"] == ws_id and m["user_id"] == actor_id), None)
        if m is None:
            raise DeskRepositoryError("[DESK_FORBIDDEN] not a member", status_code=400, code="42501")
        return m["role"]

    def _memo_idem_check(self, ws_id: str, key: str | None, fp_obj: Any) -> dict[str, Any] | None:
        if key is None:
            return None
        fp = hashlib.sha256(json.dumps(fp_obj, sort_keys=True, default=str).encode()).hexdigest()
        prev = self._memo_idem.get((ws_id, key))
        if prev is None:
            self._memo_idem[(ws_id, key)] = (fp, {})
            return None
        if prev[0] != fp:
            raise DeskRepositoryError("[DESK_CONFLICT] idempotency mismatch", status_code=400, code="55000")
        return {**prev[1], "replayed": True, "status_code": 200}

    def _add_revision(self, memo: dict[str, Any], editor_id: str, editor_role: str, note: str | None) -> None:
        self.memo_revisions.append({
            "workspace_id": memo["workspace_id"], "id": str(uuid.uuid4()), "memo_id": memo["id"],
            "revision": memo["revision"], "editor_id": editor_id, "editor_role": editor_role,
            "source_kind": memo["source_kind"], "sections": memo["sections"],
            "rendered_markdown": memo["rendered_markdown"], "citations": memo["citations"],
            "guard_meta": memo["guard_meta"], "edit_note": note, "created_at": _NOW,
        })

    def rpc(self, name: str, params: dict[str, Any]) -> Any:
        self.rpc_log.append((name, params))
        if name == "desk_read_calls":
            res = super().rpc(name, params)
            if res.get("status") == "ready":
                snap = self.call_snapshots[0]
                res.update({"as_of": snap["as_of"], "run_id": snap["run_id"], "snapshot_id": snap["id"]})
            return res
        if name == "desk_publish_memo":
            return self._publish_memo(str(params["p_workspace_id"]), params["p_payload"])
        if name == "desk_publish_memo_checked":
            # Mirrors 20261220_desk_memo_publish_checked.sql: current snapshot must be the expected one.
            ws = self.workspaces[str(params["p_workspace_id"])]
            current = next((s for s in self.call_snapshots if s["policy_id"] == ws["current_policy_id"]), None)
            p = params["p_payload"]
            if current is None or str(current["id"]) != str(params["p_expected_snapshot_id"]) \
                    or str(current["run_id"]) != str(p["run_id"]) or str(current["as_of"]) != str(p["as_of"]) \
                    or (ws.get("source_run_id") and str(ws["source_run_id"]) != str(current["run_id"])):
                raise DeskRepositoryError("[DESK_CONFLICT] session_changed", status_code=400, code="55000")
            return self._publish_memo(str(params["p_workspace_id"]), p)
        if name == "desk_memo_request_replay":
            return self._memo_request_replay(str(params["p_workspace_id"]), str(params["p_idempotency_key"]),
                                             str(params["p_actor_id"]), params["p_request_hash"])
        if name == "desk_publish_memo_requested":
            ws_id, p = str(params["p_workspace_id"]), params["p_payload"]
            key, actor = str(p["idempotency_key"]), str(p["actor_id"])
            replay = self._memo_request_replay(ws_id, key, actor, params["p_request_hash"])
            if replay is not None:
                return replay
            res = self.rpc("desk_publish_memo_checked", {k: v for k, v in params.items() if k != "p_request_hash"})
            if (ws_id, key) in self._memo_idem:
                self._memo_requests.setdefault((ws_id, key), (actor, params["p_request_hash"]))
            return res
        if name == "desk_memo_transition":
            return self._memo_transition(params)
        return super().rpc(name, params)

    def _memo_request_replay(self, ws_id: str, key: str, actor: str, request_hash: str) -> dict[str, Any] | None:
        req = self._memo_requests.get((ws_id, key))
        if req is None:
            return None
        if req != (actor, request_hash):
            raise DeskRepositoryError("[DESK_CONFLICT] idempotency key used with a different request",
                                      status_code=400, code="55000")
        return {**self._memo_idem[(ws_id, key)][1], "replayed": True, "status_code": 200}

    def _publish_memo(self, ws_id: str, p: dict[str, Any]) -> dict[str, Any]:
        ws = self._ws_guard(ws_id)
        role = p.get("actor_role", "system")
        if role in {"maker", "checker"}:
            if ws["kind"] == "system":
                raise DeskRepositoryError("[DESK_FORBIDDEN] system", status_code=400, code="42501")
            if self._role(ws_id, str(p["actor_id"])) != role:
                raise DeskRepositoryError("[DESK_FORBIDDEN] role", status_code=400, code="42501")
        replay = self._memo_idem_check(ws_id, p.get("idempotency_key"), {k: v for k, v in p.items() if k != "request_id"})
        if replay is not None:
            return replay
        protected = next((m for m in self.memos if m["workspace_id"] == ws_id and m["as_of"] == p["as_of"]
                          and m["status"] in {"draft", "rejected"} and m["source_kind"] == "maker_edit"), None)
        if protected is not None and role == "system":
            resp = {"workspace_id": ws_id, "memo_id": protected["id"], "memo": dict(protected), "created": False,
                    "skipped": True, "replayed": True, "status_code": 200, "skip_reason": "existing_demo_memo_protected"}
            return resp
        for m in self.memos:
            if m["workspace_id"] == ws_id and m["as_of"] == p["as_of"] and m["status"] in {"draft", "rejected"}:
                m["status"] = "superseded"
        memo = {
            "workspace_id": ws_id, "id": str(uuid.uuid4()), "as_of": p["as_of"], "run_id": p["run_id"],
            "policy_id": p["policy_id"], "revision": 1, "status": "draft", "source_kind": p["source_kind"],
            "title": p["title"], "sections": p["sections"], "rendered_markdown": p["rendered_markdown"],
            "citations": p["citations"], "allowed_numbers": p["allowed_numbers"], "guard_meta": p["guard_meta"],
            "prompt_hash": p["prompt_hash"], "maker_id": None, "checker_id": None, "checker_reason": None,
            "created_at": _NOW, "updated_at": _NOW, "submitted_at": None, "reviewed_at": None,
        }
        self.memos.append(memo)
        self._add_revision(memo, str(p.get("actor_id") or "00000000-0000-0000-0000-000000000001"), role,
                           p.get("edit_note"))
        resp = {"workspace_id": ws_id, "memo_id": memo["id"], "memo": dict(memo), "created": True,
                "skipped": False, "replayed": False, "status_code": 201, "skip_reason": None}
        if p.get("idempotency_key"):
            fp = self._memo_idem[(ws_id, p["idempotency_key"])][0]
            self._memo_idem[(ws_id, p["idempotency_key"])] = (fp, resp)
        return resp

    def _memo_transition(self, params: dict[str, Any]) -> dict[str, Any]:
        ws_id, actor_id = str(params["p_workspace_id"]), str(params["p_actor_id"])
        cmd = params["p_command"]
        ws = self._ws_guard(ws_id)
        if ws["kind"] == "system":
            raise DeskRepositoryError("[DESK_FORBIDDEN] system", status_code=400, code="42501")
        role = self._role(ws_id, actor_id)
        replay = self._memo_idem_check(ws_id, cmd["idempotency_key"], {"actor": actor_id, **cmd})
        if replay is not None:
            return replay
        memo = next((m for m in self.memos if m["workspace_id"] == ws_id and m["id"] == cmd["entity_id"]), None)
        if memo is None:
            raise DeskRepositoryError("[DESK_NOT_FOUND] memo", status_code=400, code="P0002")
        if memo["revision"] != cmd["expected_revision"]:
            raise DeskRepositoryError("[DESK_CONFLICT] stale memo", status_code=400, code="55000")
        kind, payload = cmd["kind"], cmd.get("payload") or {}
        if kind in {"edit_memo", "submit_memo"}:
            if role != "maker":
                raise DeskRepositoryError("[DESK_FORBIDDEN] maker role required", status_code=400, code="42501")
            if memo["status"] not in {"draft", "rejected"}:
                raise DeskRepositoryError("[DESK_CONFLICT] memo not editable", status_code=400, code="55000")
            if kind == "edit_memo":
                memo.update(sections=payload["sections"], rendered_markdown=payload["rendered_markdown"],
                            source_kind="maker_edit", guard_meta=payload.get("guard_meta") or memo["guard_meta"])
            else:
                memo.update(status="submitted", submitted_at=_NOW)
            memo.update(revision=memo["revision"] + 1, maker_id=actor_id, updated_at=_NOW)
        elif kind == "review_memo":
            if role != "checker":
                raise DeskRepositoryError("[DESK_FORBIDDEN] checker role required", status_code=400, code="42501")
            if memo["status"] != "submitted":
                raise DeskRepositoryError("[DESK_CONFLICT] memo not submitted", status_code=400, code="55000")
            if memo["maker_id"] == actor_id:
                raise DeskRepositoryError("[DESK_FORBIDDEN] self-check prohibited", status_code=400, code="42501")
            approve = payload["action"] == "approve"
            memo.update(status="approved" if approve else "rejected", checker_id=actor_id,
                        checker_reason=None if approve else payload.get("reason"),
                        revision=memo["revision"] + 1, reviewed_at=_NOW, updated_at=_NOW)
        self._add_revision(memo, actor_id, role, payload.get("edit_note"))
        resp = {"workspace_id": ws_id, "kind": kind, "status_code": 200, "replayed": False, "entity_type": "memo",
                "entity_id": memo["id"], "entity": dict(memo), "audit_event_ids": [],
                "request_id": str(params["p_request_id"])}
        fp = self._memo_idem[(ws_id, cmd["idempotency_key"])][0]
        self._memo_idem[(ws_id, cmd["idempotency_key"])] = (fp, resp)
        return resp


@pytest.fixture
def memo_env(monkeypatch: pytest.MonkeyPatch):
    repo = _InMemoryMemoRepo()

    def _fake_resolve(authorization: str | None, workspace_id: uuid.UUID, **_kwargs: Any) -> DeskActor:
        tokens = {
            "Bearer maker-token": (repo.maker_id, "maker"),
            "Bearer checker-token": (repo.checker_id, "checker"),
            "Bearer self-checker-token": (repo.maker_id, "checker"),
        }
        if authorization is None:
            return DeskActor(user_id=None, role="visitor", workspace_id=workspace_id, authenticated=False)
        if authorization not in tokens:
            from api.desk_auth import DeskAuthError

            raise DeskAuthError("Invalid token")
        uid, role = tokens[authorization]
        return DeskActor(user_id=uid, email=f"{role}@demo.local", role=role, workspace_id=workspace_id,
                         authenticated=True)

    monkeypatch.setattr(desk_routes, "get_desk_repository", lambda: repo)
    monkeypatch.setattr(desk_routes, "resolve_actor", _fake_resolve)
    monkeypatch.setattr(desk_routes, "_memo_retriever", lambda: HybridRetriever(load_index(), embed_query=None))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    return TestClient(api_main.app), repo


def _h(token: str, idem: str | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Idempotency-Key": idem or str(uuid.uuid4())}


def _draft(client: TestClient, repo: _InMemoryMemoRepo, token: str = "maker-token", idem: str | None = None):
    return client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/draft", json={}, headers=_h(token, idem))


def test_draft_without_key_creates_deterministic_memo_and_replays(memo_env) -> None:
    client, repo = memo_env
    idem = str(uuid.uuid4())
    res = _draft(client, repo, idem=idem)
    assert res.status_code == 201, res.text
    assert res.headers["cache-control"] == "no-store"
    memo = res.json()["memo"]
    assert memo["source_kind"] == "deterministic_template" and memo["as_of"] == "2026-12-11"
    assert [s["id"] for s in memo["sections"]][0] == "market_overview" and len(memo["sections"]) == 5
    payload = next(p for n, p in repo.rpc_log if n.startswith("desk_publish_memo"))["p_payload"]
    assert "account_id" not in json.dumps(payload) and "ACC_" not in json.dumps(payload)
    assert payload["actor_role"] == "maker" and payload["run_id"] == str(repo.run_id)
    replay = _draft(client, repo, idem=idem)
    assert replay.status_code == 200 and replay.json()["memo_id"] == res.json()["memo_id"]


def test_draft_answers_at_once_when_the_session_memo_is_already_approved(memo_env, monkeypatch) -> None:
    client, repo = memo_env
    memo_id = _draft(client, repo).json()["memo_id"]
    next(m for m in repo.memos if m["id"] == memo_id)["status"] = "approved"
    import risk.desk.memo as memo_module
    monkeypatch.setattr(memo_module, "build_memo_context", lambda *a, **k: pytest.fail("the memo was rebuilt"))
    res = _draft(client, repo)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["skipped"] is True and body["memo_id"] == memo_id and body["skip_reason"] == "existing_demo_memo_protected"


def test_list_and_detail(memo_env) -> None:
    client, repo = memo_env
    memo_id = _draft(client, repo).json()["memo_id"]
    lst = client.get(f"/api/desk/workspaces/{repo.demo_ws_id}/memos?as_of=2026-12-11")
    assert lst.status_code == 200 and [m["id"] for m in lst.json()["items"]] == [memo_id]
    det = client.get(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo_id}")
    assert det.status_code == 200
    assert det.json()["memo"]["id"] == memo_id and len(det.json()["revisions"]) == 1
    assert client.get(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{uuid.uuid4()}").status_code == 404


def test_role_and_workspace_rules(memo_env) -> None:
    client, repo = memo_env
    ws = repo.demo_ws_id
    # visitor mutation
    assert client.post(f"/api/desk/workspaces/{ws}/memos/draft", json={},
                       headers={"Idempotency-Key": str(uuid.uuid4())}).status_code == 403
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{ws}/memos/{memo['id']}"
    # checker cannot edit/submit; maker cannot review
    sections = [{"id": s["id"], "body": s["body"]} for s in memo["sections"]]
    assert client.post(f"{base}/edit", json={"sections": sections, "expected_revision": 1},
                       headers=_h("checker-token")).status_code == 403
    assert client.post(f"{base}/submit", json={"expected_revision": 1}, headers=_h("checker-token")).status_code == 403
    assert client.post(f"{base}/review", json={"action": "approve", "expected_revision": 1},
                       headers=_h("maker-token")).status_code == 403
    # retired workspace -> 409 with the active workspace id; system workspace -> 403
    r = client.post(f"/api/desk/workspaces/{repo.retired_ws_id}/memos/draft", json={}, headers=_h("maker-token"))
    assert r.status_code == 409 and r.json()["detail"]["active_workspace_id"] == str(ws)
    assert client.post(f"/api/desk/workspaces/{repo.system_ws_id}/memos/draft", json={},
                       headers=_h("maker-token")).status_code == 403


def test_full_lifecycle_self_check_and_reject_reason(memo_env) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"
    sub = client.post(f"{base}/submit", json={"expected_revision": 1}, headers=_h("maker-token"))
    assert sub.status_code == 200 and sub.json()["status"] == "submitted"
    rev = sub.json()["revision"]
    # self-check: the maker acting as checker is refused
    assert client.post(f"{base}/review", json={"action": "approve", "expected_revision": rev},
                       headers=_h("self-checker-token")).status_code == 403
    # empty reject reason
    assert client.post(f"{base}/review", json={"action": "reject", "reason": "   ", "expected_revision": rev},
                       headers=_h("checker-token")).status_code == 422
    ok = client.post(f"{base}/review", json={"action": "approve", "expected_revision": rev},
                     headers=_h("checker-token"))
    assert ok.status_code == 200 and ok.json()["status"] == "approved"


def test_edit_is_regrounded_against_stored_facts(memo_env) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"
    sections = [{"id": s["id"], "body": s["body"]} for s in memo["sections"]]

    ungrounded = [dict(s) for s in sections]
    ungrounded[0]["body"] += "\n- Dự kiến 987654 tài khoản bị gọi ký quỹ."
    bad = client.post(f"{base}/edit", json={"sections": ungrounded, "expected_revision": 1}, headers=_h("maker-token"))
    assert bad.status_code == 422 and bad.json()["detail"]["changed_figure_statements"] == ["market_overview#4"]

    # Every valid reference is kept and 87 is a grounded number (87/QĐ-UBCK): only the unresolved ref is wrong.
    assert 87 not in {c["ref"] for c in memo["citations"]} and "87" in memo["allowed_numbers"]
    bad_cite = [dict(s) for s in sections]
    bad_cite[4]["body"] += " [87]"
    r = client.post(f"{base}/edit", json={"sections": bad_cite, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422
    assert r.json()["detail"]["rejected_numbers"] == []
    assert "Invalid citation reference [87] in section 'regulatory_basis'" in r.json()["detail"]["citation_errors"]

    wrong_ids = sections[:4]
    assert client.post(f"{base}/edit", json={"sections": wrong_ids, "expected_revision": 1},
                       headers=_h("maker-token")).status_code == 422

    good = [dict(s) for s in sections]
    good[3]["body"] += "\n- Ghi chú của bàn rủi ro: theo dõi thêm thanh khoản."
    ok = client.post(f"{base}/edit", json={"sections": good, "edit_note": "bổ sung lưu ý", "expected_revision": 1},
                     headers=_h("maker-token"))
    assert ok.status_code == 200, ok.text
    assert ok.json()["source_kind"] == "maker_edit" and ok.json()["revision"] == 2
    # A later system EOD publish must not overwrite the human-edited draft.
    from scripts.build_desk_state import publish_daily_memo  # noqa: F401  (import check)

    stale = client.post(f"{base}/submit", json={"expected_revision": 1}, headers=_h("maker-token"))
    assert stale.status_code == 409


def test_daily_memo_step_publishes_deterministic_memo_and_respects_edits() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    snap = repo.call_snapshots[0]
    kwargs = dict(
        workspace_id=repo.demo_ws_id, as_of=date(2026, 12, 11), run_id=repo.run_id, policy_id=repo.pol_v1_id,
        proposals=repo.proposals, call_rows=snap["rows"], lists=None, events=None,
        retriever=HybridRetriever(load_index(), embed_query=None), expected_snapshot_id=snap["id"],
    )
    dry = publish_daily_memo(repo=None, dry_run=True, **kwargs)
    assert dry["status"] == "dry_run" and dry["sections"] == 5 and dry["citations"] > 0
    first = publish_daily_memo(repo=repo, **kwargs)
    assert first["status"] == "published" and first["source_kind"] == "deterministic_template"
    again = publish_daily_memo(repo=repo, **kwargs)
    assert again["status"] == "replayed" and again["memo_id"] == first["memo_id"]
    memo = repo.memos[0]
    memo["source_kind"] = "maker_edit"  # a maker edited today's draft
    rerun_id = str(uuid.uuid4())  # a same-day re-run published its own (now current) snapshot
    rerun_snap = {**snap, "id": str(uuid.uuid4()), "run_id": rerun_id}
    repo.call_snapshots.insert(0, rerun_snap)
    repo.workspaces[str(repo.demo_ws_id)]["source_run_id"] = rerun_id  # desk_publish_run moves the pointer
    other_run = dict(kwargs, run_id=rerun_id, expected_snapshot_id=rerun_snap["id"])
    protected = publish_daily_memo(repo=repo, **other_run)
    assert protected["status"] == "skipped" and protected["skip_reason"] == "existing_demo_memo_protected"


# The template's early-warning clause (as generated from the fixture book).
_CALLS_ORIG = "1 tài khoản gọi ký quỹ và 0 tài khoản giải chấp"


# -- dot review of PR #5: HIGH regressions -------------------------------------------------------------
def _sections(memo: dict[str, Any]) -> list[dict[str, str]]:
    return [{"id": s["id"], "body": s["body"]} for s in memo["sections"]]


def test_edit_and_review_text_reject_session_account_ids(memo_env) -> None:
    """Prose, edit_note and reject reason are stored and served: none may carry an account id of the book."""
    client, repo = memo_env
    acc = repo.call_snapshots[0]["rows"][0]["account_id"]
    assert not acc.startswith("ACC_")  # the hyphenated fixture id is not caught by the generic ACC_ pattern
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"

    in_prose = _sections(memo)
    in_prose[3]["body"] += f"\n- Theo dõi riêng {acc}."
    r = client.post(f"{base}/edit", json={"sections": in_prose, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422 and "account identifiers" in r.text

    r = client.post(f"{base}/edit", json={"sections": _sections(memo), "edit_note": f"kiểm tra {acc}",
                                          "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422 and "account identifiers" in r.text
    assert not any(n == "desk_memo_transition" for n, _ in repo.rpc_log)  # refused before any write

    sub = client.post(f"{base}/submit", json={"expected_revision": 1}, headers=_h("maker-token"))
    rev = sub.json()["revision"]
    r = client.post(f"{base}/review", json={"action": "reject", "reason": f"sai số của {acc}", "expected_revision": rev},
                    headers=_h("checker-token"))
    assert r.status_code == 422 and acc not in r.text
    assert repo.memos[0]["status"] == "submitted"


def test_edit_cannot_swap_figures_between_measures(memo_env) -> None:
    """Both figures are grounded numbers; swapping them between margin calls and force sells must fail."""
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"
    sections = _sections(memo)
    calls = next(s for s in sections if s["id"] == "early_warning_calls")
    original = _CALLS_ORIG
    assert original in calls["body"]
    calls["body"] = calls["body"].replace(original, "0 tài khoản gọi ký quỹ, 1 tài khoản giải chấp")
    r = client.post(f"{base}/edit", json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422
    assert r.json()["detail"]["changed_figure_statements"] == ["early_warning_calls#3"]  # listed below the kept items

    # Figure statements are kept verbatim; commentary without figures is free.
    calls["body"] = calls["body"].replace("0 tài khoản gọi ký quỹ, 1 tài khoản giải chấp", original)
    calls["body"] += "\n- Ghi chú: Bàn rủi ro đề nghị theo dõi sát khách hàng trong phiên tới."
    ok = client.post(f"{base}/edit", json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert ok.status_code == 200, ok.text


def test_whitespace_only_section_is_a_422_not_a_503(memo_env) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    sections[2]["body"] = "   \n  "
    r = client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}/edit",
                    json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422


def test_draft_refuses_sessions_it_cannot_reconstruct(memo_env) -> None:
    client, repo = memo_env
    ws = repo.demo_ws_id
    r = client.post(f"/api/desk/workspaces/{ws}/memos/draft", json={"as_of": "2026-12-10"}, headers=_h("maker-token"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "historical_session_unverifiable"

    repo.proposals[0] = {**repo.proposals[0], "run_id": str(uuid.uuid4())}  # carried over from another run
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "proposal_set_incomplete"
    assert not any(n.startswith("desk_publish_memo") for n, _ in repo.rpc_log)


@pytest.mark.parametrize("field,value", [("approved_at", "2026-12-12T01:00:00+00:00"), ("as_of", "2026-12-12")])
def test_draft_refuses_policy_after_memo_date_before_building(memo_env, monkeypatch, field, value) -> None:
    client, repo = memo_env
    repo.policy_versions[0][field] = value
    built: list[Any] = []
    import risk.desk.memo as memo_mod

    monkeypatch.setattr(memo_mod, "build_memo_context", lambda *a, **k: built.append(1))
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "policy_after_as_of"
    assert built == []


def test_eod_memo_reports_decisions_as_unverified_not_zero() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    snap = repo.call_snapshots[0]
    original = repo.page

    def page(table, *args, **kwargs):  # the session's decisions cannot be read
        if table == "decisions":
            raise DeskRepositoryError("[DESK_UNAVAILABLE] decisions", status_code=503, code="08006")
        return original(table, *args, **kwargs)

    repo.page = page  # type: ignore[method-assign]
    res = publish_daily_memo(
        repo=repo, workspace_id=repo.demo_ws_id, as_of=date(2026, 12, 11), run_id=repo.run_id,
        policy_id=repo.pol_v1_id, proposals=repo.proposals, call_rows=snap["rows"], lists=None, events=None,
        retriever=HybridRetriever(load_index(), embed_query=None), expected_snapshot_id=snap["id"],
    )
    assert res["status"] == "published"
    body = next(s["body"] for s in repo.memos[0]["sections"] if s["id"] == "proposals_and_decisions")
    assert "Tiến độ xử lý của bàn rủi ro: chưa xác minh được dữ liệu xử lý của phiên." in body
    assert "0 lượt xử lý" not in body and "trước khi" not in body  # no guessed timing


def test_draft_accepts_a_batch_approved_after_midnight_that_priced_the_session(memo_env) -> None:
    client, repo = memo_env
    repo.policy_versions[0].update(approved_at="2026-12-12T01:00:00+00:00", source_kind="approved_batch")
    assert _draft(client, repo).status_code in (200, 201)


def test_previous_calls_on_another_ltv_basis_are_not_compared() -> None:
    from api.desk_routes import _load_prev_call_rows

    row = {"as_of": "2026-12-10", "rows": [{"account_id": "A"}], "ltv_basis": "approved_collateral"}

    class Repo:
        def page(self, *a, **k):
            return {"items": [row]}

    ws = uuid.uuid4()
    assert _load_prev_call_rows(Repo(), ws, date(2026, 12, 11), "p", "market_collateral") == (None, None)
    assert _load_prev_call_rows(Repo(), ws, date(2026, 12, 11), "p", "approved_collateral")[0] == row["rows"]


def test_eod_memo_skips_policy_approved_after_session() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    snap = repo.call_snapshots[0]
    late = dict(
        repo=repo, workspace_id=repo.demo_ws_id, as_of=date(2026, 12, 11), run_id=repo.run_id,
        policy_id=repo.pol_v1_id, proposals=repo.proposals, call_rows=snap["rows"], lists=None, events=None,
        retriever=HybridRetriever(load_index(), embed_query=None), expected_snapshot_id=snap["id"],
        policy_as_of=date(2026, 12, 11), policy_approved_at="2026-12-11T18:30:00+00:00",  # 01:30 ICT on the 12th
    )
    skipped = {"status": "skipped", "skip_reason": "policy_after_as_of"}
    assert publish_daily_memo(**late) == skipped and repo.memos == []
    # A policy that takes effect after the session never feeds the memo, allowance or not.
    assert publish_daily_memo(**{**late, "policy_as_of": date(2026, 12, 12)}, allow_post_session_approval=True) == skipped
    # The live EOD run after midnight: the calls already use this policy, so the memo must not stay a day behind (M11).
    assert publish_daily_memo(**late, allow_post_session_approval=True)["status"] == "published"
    assert len(repo.memos) == 1


def test_eod_memo_of_a_superseded_run_never_replaces_the_newer_runs_memo() -> None:
    """Round 5 HIGH: two same-day EOD runs finishing their memo steps in reverse order."""
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    old_snap = repo.call_snapshots[0]
    base = dict(
        workspace_id=repo.demo_ws_id, as_of=date(2026, 12, 11), policy_id=repo.pol_v1_id,
        proposals=repo.proposals, call_rows=old_snap["rows"], lists=None, events=None,
        retriever=HybridRetriever(load_index(), embed_query=None),
    )
    # Run B (newer) publishes its snapshot and its memo first.
    new_run = str(uuid.uuid4())
    new_snap = {**old_snap, "id": str(uuid.uuid4()), "run_id": new_run}
    repo.call_snapshots.insert(0, new_snap)
    repo.workspaces[str(repo.demo_ws_id)]["source_run_id"] = new_run  # desk_publish_run moves the pointer
    newer = publish_daily_memo(repo=repo, run_id=new_run, expected_snapshot_id=new_snap["id"], **base)
    assert newer["status"] == "published"
    # Run A (older) finishes building its memo afterwards: refused, the newer memo stays.
    stale = publish_daily_memo(repo=repo, run_id=repo.run_id, expected_snapshot_id=old_snap["id"], **base)
    assert stale["status"] == "superseded" and stale["skip_reason"] == "session_changed"
    assert [m["id"] for m in repo.memos] == [newer["memo_id"]] and repo.memos[0]["run_id"] == new_run
    # Without the run's snapshot id the EOD step never publishes blind.
    blind = publish_daily_memo(repo=repo, run_id=new_run, **base)
    assert blind["status"] == "failed" and blind["error"] == "call_snapshot_unknown"



# -- dot review of PR #5, round 2: HIGH regressions ----------------------------------------------------
def _rotate_policy_with_new_snapshot(repo: _InMemoryMemoRepo, account_id: str) -> None:
    """A newer same-day snapshot under a new current policy, holding different accounts."""
    new_pol = {**repo.policy_versions[0], "id": str(uuid.uuid4()), "version": 2}
    repo.policy_versions.insert(0, new_pol)
    repo.workspaces[str(repo.demo_ws_id)]["current_policy_id"] = new_pol["id"]
    new_snap = {**repo.call_snapshots[0], "id": str(uuid.uuid4()), "policy_id": new_pol["id"],
                "rows": [{**repo.call_snapshots[0]["rows"][0], "account_id": account_id}]}
    repo.call_snapshots.insert(0, new_snap)


def test_edit_pii_check_uses_the_memos_own_snapshot(memo_env) -> None:
    client, repo = memo_env
    original_acc = repo.call_snapshots[0]["rows"][0]["account_id"]
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"
    _rotate_policy_with_new_snapshot(repo, "ACC-7777")  # the latest snapshot no longer holds the memo's account
    leak = _sections(memo)
    leak[3]["body"] += f"\n- Theo dõi riêng {original_acc}."
    r = client.post(f"{base}/edit", json={"sections": leak, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422 and "account identifiers" in r.text

    repo.call_snapshots[:] = [s for s in repo.call_snapshots if s["run_id"] != memo["run_id"] or s["policy_id"] != memo["policy_id"]]
    r = client.post(f"{base}/edit", json={"sections": _sections(memo), "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "memo_snapshot_unverifiable"


def test_publish_refuses_when_a_run_lands_between_build_and_write(memo_env, monkeypatch) -> None:
    """The last window: a new snapshot appears after the API's re-check, before the memo is written."""
    client, repo = memo_env
    import risk.desk.memo as memo_mod
    original = memo_mod.generate_daily_memo

    def generate_then_new_run(ctx, **kw):
        result = original(ctx, **kw)
        _rotate_policy_with_new_snapshot(repo, "ACC-0001")  # EOD publishes a new snapshot right now
        return result

    monkeypatch.setattr(memo_mod, "generate_daily_memo", generate_then_new_run)
    r = _draft(client, repo)
    assert r.status_code == 409, r.text
    assert repo.memos == []


def test_draft_refuses_when_the_session_changes_while_reading(memo_env) -> None:
    client, repo = memo_env
    original_rpc = repo.rpc

    def rpc(name: str, params: dict[str, Any]) -> Any:
        res = original_rpc(name, params)
        if name == "desk_read_calls" and params.get("p_limit") == 1:
            res = {**res, "run_id": str(uuid.uuid4())}  # next EOD published between the two reads
        return res

    repo.rpc = rpc  # type: ignore[method-assign]
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "session_changed"
    assert not any(n.startswith("desk_publish_memo") for n, _ in repo.rpc_log)


@pytest.mark.parametrize("swapped", [
    "0 tài khoản phải gọi ký quỹ, 1 tài khoản thuộc diện giải chấp",
    "0 tài khoản phải gọi ký quỹ và 1 tài khoản thuộc diện giải chấp",
    "số tài khoản thuộc diện giải chấp là 1; số tài khoản phải gọi ký quỹ là 0",
])
def test_edit_swap_is_caught_whatever_the_phrasing(memo_env, swapped: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"
    sections = _sections(memo)
    calls = next(s for s in sections if s["id"] == "early_warning_calls")
    calls["body"] = calls["body"].replace(_CALLS_ORIG, swapped)
    r = client.post(f"{base}/edit", json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422

    calls["body"] = calls["body"].replace(swapped, _CALLS_ORIG)
    ok = client.post(f"{base}/edit", json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert ok.status_code == 200, ok.text


def test_edit_422_never_echoes_a_numeric_account_id(memo_env) -> None:
    client, repo = memo_env
    repo.call_snapshots[0]["rows"].append({**repo.call_snapshots[0]["rows"][0], "account_id": "908172"})
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    sections[0]["body"] += "\n- Dự kiến 908172 tài khoản bị gọi ký quỹ."
    r = client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}/edit",
                    json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422 and "908172" not in r.text


def test_review_checks_the_role_before_reading_anything(memo_env, monkeypatch) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    reads_before = len(repo.rpc_log)
    pages: list[str] = []
    original_page = repo.page
    monkeypatch.setattr(repo, "page", lambda table, *a, **k: (pages.append(table), original_page(table, *a, **k))[1])
    r = client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}/review",
                    json={"action": "reject", "reason": "không đạt", "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 403
    assert len(repo.rpc_log) == reads_before
    assert not {"memos", "call_snapshots"} & set(pages)



def test_draft_refuses_an_unverifiable_or_incomplete_proposal_set(memo_env) -> None:
    client, repo = memo_env
    repo.proposals.pop()  # one proposal of the run is missing from what the API can read
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "proposal_set_incomplete"
    repo.audit_log.clear()  # no refresh / clone record for the run
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "proposal_completeness_unverifiable"


def test_superseded_revisions_of_an_earlier_run_do_not_block_the_session(memo_env) -> None:
    client, repo = memo_env
    repo.proposals.append({**repo.proposals[0], "id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()),
                           "status": "superseded"})
    assert _draft(client, repo).status_code == 201


@pytest.mark.parametrize("text", [
    "- Dự kiến 90 tài khoản phải gọi ký quỹ.",   # 90 is real (disclosure window), not this measure
    "- 140 tài khoản thuộc diện giải chấp.",       # 140 is real (official list), not this measure
])
def test_edit_rejects_real_figures_from_other_facts_bound_to_a_measure(memo_env, text: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    sections[2]["body"] += "\n" + text
    r = client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}/edit",
                    json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422, r.text


def test_zero_padded_marker_is_not_exempt_from_the_account_scan(memo_env) -> None:
    client, repo = memo_env
    repo.call_snapshots[0]["rows"].append({**repo.call_snapshots[0]["rows"][0], "account_id": "01"})
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    sections[3]["body"] += "\n- Theo dõi tài khoản [01]."
    r = client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}/edit",
                    json={"sections": sections, "expected_revision": 1}, headers=_h("maker-token"))
    assert r.status_code == 422


def test_draft_validation_error_does_not_echo_the_offending_value(memo_env, monkeypatch) -> None:
    client, repo = memo_env
    import risk.desk.memo as memo_mod

    def boom(*_a, **_k):
        raise ValueError("Forbidden account identifier token detected: 'ACC-0001'")

    monkeypatch.setattr(memo_mod, "build_memo_context", boom)
    r = _draft(client, repo)
    assert r.status_code == 422 and "ACC-0001" not in r.text


# -- dot review of PR #5, round 4: HIGH regressions ----------------------------------------------------
def _edit(client, repo, memo_id: str, sections, rev: int):
    return client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo_id}/edit",
                       json={"sections": sections, "expected_revision": rev}, headers=_h("maker-token"))


def test_edit_number_after_so_is_still_bound(memo_env) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    sections[2]["body"] += "\n- Có tổng số 1 tài khoản thuộc diện giải chấp."  # 1 is the margin-call count
    assert _edit(client, repo, memo["id"], sections, 1).status_code == 422


@pytest.mark.parametrize("amount", ["0.025 triệu đồng", "0.025 đồng", "25 tỷ VND"])
def test_edit_amount_must_keep_its_unit(memo_env, amount: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    assert "0.025 tỷ VND" in sections[0]["body"]
    sections[0]["body"] = sections[0]["body"].replace("0.025 tỷ VND", amount)
    assert _edit(client, repo, memo["id"], sections, 1).status_code == 422


def test_bindings_come_from_the_generated_revision_not_the_last_edit(memo_env) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    calls = next(s for s in sections if s["id"] == "early_warning_calls")
    original_calls = calls["body"]
    calls["body"] = "- Ghi chú: xem chi tiết trong bảng của bàn rủi ro."  # drops every figure
    r1 = _edit(client, repo, memo["id"], sections, 1)
    assert r1.status_code == 200, r1.text
    calls["body"] = original_calls  # restore the true figures in a later edit
    r2 = _edit(client, repo, memo["id"], sections, 2)
    assert r2.status_code == 200, r2.text
    calls["body"] = original_calls.replace(_CALLS_ORIG, "0 tài khoản gọi ký quỹ, 1 tài khoản giải chấp")
    assert _edit(client, repo, memo["id"], sections, 3).status_code == 422


def test_demo_clone_counts_every_copied_row_but_the_memo_covers_the_session(memo_env) -> None:
    client, repo = memo_env
    repo.audit_log.clear()
    older = {**repo.proposals[0], "id": str(uuid.uuid4()), "ticker": "OLD", "as_of": "2026-12-04"}
    repo.proposals.append(older)  # copied by the clone with its older date and the new run id
    repo.audit_log.append({
        "workspace_id": str(repo.demo_ws_id), "event_id": 900002, "entity_type": "workspace",
        "entity_id": str(repo.demo_ws_id), "action": "workspace_rotated_from_system",
        "after_state": {"cloned_run_id": str(repo.run_id), "cloned_proposal_count": 3,
                        "source_refresh_row_count": 2, "source_session_row_count": 2,
                        "cloned_session_count": 2}, "created_at": _NOW,
    })
    r = _draft(client, repo)
    assert r.status_code == 201, r.text
    body = next(s["body"] for s in r.json()["memo"]["sections"] if s["id"] == "market_overview")
    assert "tổng 2 đề xuất" in body and "OLD" not in json.dumps(r.json()["memo"])


@pytest.mark.parametrize("evidence", [
    {"cloned_session_count": 2},  # rotated from a source run published without a proposal refresh
    {"source_refresh_row_count": None, "source_session_row_count": 0, "cloned_session_count": 2},
    {"source_refresh_row_count": 3, "source_session_row_count": 2, "cloned_session_count": 2},  # source lost a row
    # Round 8: the source recorded and holds 3 session rows but only 2 could be cloned.
    {"source_refresh_row_count": 3, "source_session_row_count": 3, "cloned_session_count": 2},
    {"source_refresh_row_count": 2, "source_session_row_count": 2},  # cloned session count missing
])
def test_demo_clone_without_source_refresh_evidence_is_unverifiable(memo_env, evidence) -> None:
    """Round 6 HIGH: the clone's own count is never the only basis of completeness."""
    client, repo = memo_env
    repo.audit_log.clear()
    repo.audit_log.append({
        "workspace_id": str(repo.demo_ws_id), "event_id": 900003, "entity_type": "workspace",
        "entity_id": str(repo.demo_ws_id), "action": "workspace_rotated_from_system",
        "after_state": {"cloned_run_id": str(repo.run_id), "cloned_proposal_count": 2, **evidence},
        "created_at": _NOW,
    })
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "proposal_completeness_unverifiable"


# -- dot review of PR #5, round 5: HIGH regressions ----------------------------------------------------
def _calls_section(sections: list[dict[str, str]]) -> dict[str, str]:
    return next(s for s in sections if s["id"] == "early_warning_calls")


@pytest.mark.parametrize("line", [
    "- Trong ngày 90 tài khoản thuộc diện gọi ký quỹ.",  # "ngày" alone no longer exempts 90
    "- Tháng 12 có 90 tài khoản thuộc diện gọi ký quỹ.",
    "- Ngày 11 tháng 12 năm 2026 ghi nhận 1 tài khoản gọi ký quỹ.",  # new figure statement
])
def test_edit_number_after_a_bare_date_word_is_still_bound(memo_env, line: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    _calls_section(sections)["body"] += "\n" + line
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == 422, r.text
    assert len(r.json()["detail"]["changed_figure_statements"]) == 1


@pytest.mark.parametrize("line", [
    "- HNX có 1 tài khoản thuộc diện gọi ký quỹ.",  # the basis never stated an HNX figure
    "- Riêng sàn HOSE ghi nhận 1 tài khoản gọi ký quỹ.",
])
def test_edit_cannot_rescope_a_portfolio_figure_to_an_exchange(memo_env, line: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    _calls_section(sections)["body"] += "\n" + line
    assert _edit(client, repo, memo["id"], sections, 1).status_code == 422


@pytest.mark.parametrize("amount", ["0.025 tỷ USD", "0.025 tỷ đô la", "$0.025 tỷ", "0.025 tỷ EUR"])
def test_edit_amount_cannot_change_currency(memo_env, amount: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    sections[0]["body"] = sections[0]["body"].replace("0.025 tỷ VND", amount)
    assert _edit(client, repo, memo["id"], sections, 1).status_code == 422


def test_edit_amount_after_a_parenthetical_keeps_its_unit(memo_env) -> None:
    client, repo = memo_env
    snap = repo.call_snapshots[0]
    snap["rows"] = [*snap["rows"], {
        **snap["rows"][0], "account_id": "ACC-0002", "data_quality": "DATA_MISSING", "missing_tickers": ["ZZZ"],
        "status_now": "DATA_MISSING", "status_stress": "DATA_MISSING", "ltv_now": None, "ltv_stress": None,
        "market_ltv_now": None, "market_ltv_stress": None, "newly_crossing": False, "shortfall_vnd": None,
    }]
    r = _draft(client, repo)
    assert r.status_code == 201
    memo = r.json()["memo"]
    sections = _sections(memo)
    calls = _calls_section(sections)
    assert "(chỉ gồm các tài khoản có định giá): 0.025 tỷ VND" in calls["body"]
    unchanged = _edit(client, repo, memo["id"], sections, 1)
    assert unchanged.status_code == 200, unchanged.text
    calls["body"] = calls["body"].replace("có định giá): 0.025 tỷ VND", "có định giá): 0.025 triệu đồng")
    assert _edit(client, repo, memo["id"], sections, 2).status_code == 422


# -- dot review of PR #5, round 6: figure statements are verbatim in maker edits --------------------
@pytest.mark.parametrize("mutate", [
    # every variant the clause-level binding could miss: ticker digits, "danh mục", exchange after the
    # measure, an unlisted currency, an amount inside parentheses
    lambda b: b + "\n- D11 (HNX): hạ tỷ lệ ký quỹ từ 40% về 20%, có 11 mã hạ tỷ lệ.",
    lambda b: b + "\n- Ghi nhận trong danh mục 90 tài khoản thuộc diện gọi ký quỹ.",
    lambda b: b + "\n- Có 1 tài khoản thuộc diện gọi ký quỹ trên sàn HNX.",
    lambda b: b.replace("0.025 tỷ VND", "0.025 tỷ INR"),
    lambda b: b + "\n- HNX: 1 gọi ký quỹ, 0 giải chấp (30000 triệu đồng).",
    lambda b: b.replace("1 tài khoản gọi ký quỹ", "một tài khoản gọi ký quỹ, 1 tài khoản mới"),
    lambda b: b + "\n- Có hai tài khoản thuộc diện gọi ký quỹ.",  # quantity in words
    lambda b: b + "\n- Không có tài khoản nào phải giải chấp.",
    # Round 7: counts in words for any measure, negated counts, scope on a continuation line
    lambda b: b + "\n- Có hai tài khoản mới vượt ngưỡng.",
    lambda b: b + "\n- Không tài khoản nào thuộc diện gọi ký quỹ.",
    lambda b: b.replace("- Tổng hợp danh mục", "- Riêng sàn HNX:\n  Tổng hợp danh mục"),
    lambda b: b + "\n- Riêng sàn HNX:",
    # Round 8: amounts in words, "không còn ... nào", a verbatim statement nested under a new parent
    lambda b: b + "\n- Tổng thiếu hụt ký quỹ là hai tỷ đồng.",
    lambda b: b + "\n- Không còn tài khoản nào thuộc diện gọi ký quỹ.",
    lambda b: "- Riêng sàn Hà Nội\n" + "\n".join("  " + ln for ln in b.splitlines()),
    # Round 9: claims without digits, a leading scoping sentence, notes before generated items,
    # unlabelled commentary
    lambda b: b + "\n- Ghi chú: Các tài khoản đều thuộc diện giải chấp.",
    lambda b: b + "\n- Ghi chú: Tổng thiếu hụt ký quỹ bằng không.",
    lambda b: b.replace("- Tổng hợp danh mục", "- Chỉ xét nhóm khách hàng tổ chức. Tổng hợp danh mục"),
    lambda b: "- Ghi chú: Chỉ xét nhóm khách hàng tổ chức.\n" + b,
    # Round 10: the label must not swallow the first letter of the note; whole-book claims
    lambda b: b + "\n- Ghi chú: Hai tài khoản cần theo dõi thêm.",
    lambda b: b + "\n- Ghi chú: 2 khách hàng cần theo dõi thêm.",
    lambda b: b + "\n- Ghi chú: Hiện cả danh mục thuộc diện bán bắt buộc.",
    lambda b: b + "\n- Ghi chú: Khách hàng phải bán bắt buộc trong phiên tới.",
])
def test_edit_cannot_rewrite_or_add_figure_statements(memo_env, mutate) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    calls = _calls_section(sections)
    calls["body"] = mutate(calls["body"])
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == 422
    assert r.json()["detail"]["changed_figure_statements"]
    assert repo.memos[0]["revision"] == 1


def test_edit_may_remove_reorder_and_annotate_figure_statements(memo_env) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    calls = _calls_section(sections)
    lines = calls["body"].splitlines()
    calls["body"] = "\n".join([*reversed(lines), "- Ghi chú: Bàn rủi ro sẽ liên hệ khách hàng trong phiên tới.",
                               "- Ghi chú của bàn rủi ro: cần liên hệ các khách hàng và nhà đầu tư liên quan."])
    sections[0]["body"] = sections[0]["body"].splitlines()[0]  # drop the other overview statements
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == 200, r.text


def test_a_row_of_another_date_never_stands_in_for_a_session_proposal(memo_env) -> None:
    """Round 7 HIGH: the run's total matches its record, but one row is not of the session."""
    client, repo = memo_env
    repo.proposals[1]["as_of"] = "2026-12-10"
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "proposal_set_incomplete"


def test_clone_with_a_verified_empty_session_is_complete(memo_env) -> None:
    """A session whose source refresh recorded 0 rows is verified empty, not unverifiable."""
    client, repo = memo_env
    repo.audit_log.clear()
    repo.proposals.clear()
    repo.audit_log.append({
        "workspace_id": str(repo.demo_ws_id), "event_id": 900004, "entity_type": "workspace",
        "entity_id": str(repo.demo_ws_id), "action": "workspace_rotated_from_system",
        "after_state": {"cloned_run_id": str(repo.run_id), "cloned_proposal_count": 0, "cloned_session_count": 0,
                        "source_refresh_row_count": 0, "source_session_row_count": 0},
        "created_at": _NOW,
    })
    r = _draft(client, repo)
    assert r.status_code == 201, r.text


def test_decision_paging_follows_vietnam_business_dates(memo_env, monkeypatch) -> None:
    """Round 8 HIGH: decisions of 00:00-07:00 ICT carry the previous UTC date; paging must not stop there."""
    client, repo = memo_env
    original = repo.page
    pages_read: list[str | None] = []

    def page(table, *args, **kwargs):
        if table != "decisions":
            return original(table, *args, **kwargs)
        cursor = kwargs.get("cursor")
        pages_read.append(cursor)
        if cursor is None:  # 01:30 ICT on the session day = 18:30 UTC the day before
            return {"items": [{"id": str(uuid.uuid4()), "created_at": "2026-12-10T18:30:00+00:00"}],
                    "next_cursor": "page-2"}
        return {"items": [{"id": str(uuid.uuid4()), "created_at": "2026-12-10T16:00:00+00:00"}], "next_cursor": None}

    monkeypatch.setattr(repo, "page", page)
    r = _draft(client, repo)
    assert r.status_code == 201, r.text
    assert pages_read == [None, "page-2"]


# -- deferred review findings (follow-up): EOD memo inputs and publish confirmation ----------------------
def _eod_kwargs(repo: _InMemoryMemoRepo, **over: Any) -> dict[str, Any]:
    snap = repo.call_snapshots[0]
    base = dict(
        workspace_id=repo.demo_ws_id, as_of=date(2026, 12, 11), run_id=repo.run_id, policy_id=repo.pol_v1_id,
        proposals=[{k: v for k, v in p.items() if k not in {"id", "revision"}} for p in repo.proposals],
        call_rows=snap["rows"], lists=None, events=None,
        retriever=HybridRetriever(load_index(), embed_query=None), expected_snapshot_id=snap["id"],
    )
    base.update(over)
    return base


def _section(repo: _InMemoryMemoRepo, sid: str) -> str:
    return next(s["body"] for s in repo.memos[-1]["sections"] if s["id"] == sid)


def test_eod_memo_counts_the_sessions_stored_decisions() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    repo.decisions.extend([
        {"workspace_id": str(repo.demo_ws_id), "id": str(uuid.uuid4()), "proposal_id": str(repo.hbs_prop_id),
         "proposal_revision": 1, "action": "approve", "created_at": "2026-12-11T04:00:00+00:00"},
        # 01:30 ICT on the session day = previous UTC date: still the session's decision
        {"workspace_id": str(repo.demo_ws_id), "id": str(uuid.uuid4()), "proposal_id": str(repo.aaa_prop_id),
         "proposal_revision": 1, "action": "override", "created_at": "2026-12-10T18:30:00+00:00"},
    ])
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo))
    assert res["status"] == "published"
    body = _section(repo, "proposals_and_decisions")
    assert "Tiến độ xử lý của bàn rủi ro: 2 lượt xử lý (phê duyệt: 1, ghi đè: 1)." in body


def test_eod_memo_reports_a_verified_session_without_decisions_as_zero() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo))
    assert res["status"] == "published"
    assert "Tiến độ xử lý của bàn rủi ro: 0 lượt xử lý" in _section(repo, "proposals_and_decisions")


def test_eod_memo_decisions_unverified_when_stored_proposals_are_incomplete() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    kwargs = _eod_kwargs(repo)
    kwargs["proposals"] = [*kwargs["proposals"], {**kwargs["proposals"][0], "ticker": "CCC"}]  # 3 built, 2 stored
    res = publish_daily_memo(repo=repo, **kwargs)
    assert res["status"] == "published"
    assert "chưa xác minh được dữ liệu xử lý của phiên" in _section(repo, "proposals_and_decisions")


def test_eod_memo_keeps_a_verified_empty_disclosure_table() -> None:
    from ingestion.disclosures import DISCLOSURE_EVENT_COLUMNS
    import pandas as pd
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo, events=pd.DataFrame(columns=DISCLOSURE_EVENT_COLUMNS)))
    assert res["status"] == "published"
    body = _section(repo, "disclosures_and_watch").lower()
    assert "không ghi nhận sự kiện công bố thông tin bất thường" in body


@pytest.mark.parametrize("response", [None, {}, [], "ok", {"memo_id": None, "created": True},
                                      {"memo_id": "not-a-uuid", "created": True},
                                      {"memo_id": str(uuid.UUID(int=7))},
                                      {"memo_id": str(uuid.UUID(int=7)), "created": "yes"}])
def test_eod_memo_never_reports_an_unconfirmed_publish_as_published(response) -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    original = repo.rpc

    def rpc(name, params):
        if name == "desk_publish_memo_checked":
            return response
        return original(name, params)

    repo.rpc = rpc  # type: ignore[method-assign]
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo))
    assert res["status"] == "unconfirmed" and res["error"] == "invalid_publish_response"
    assert "memo_id" not in res


def test_eod_memo_compares_with_the_previous_weekdays_snapshot() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    snap = repo.call_snapshots[0]
    prev_row = {**snap["rows"][0], "status_stress": "OK", "shortfall_vnd": 0, "newly_crossing": False}
    repo.call_snapshots.append({**snap, "id": str(uuid.uuid4()), "as_of": "2026-12-10", "run_id": str(uuid.uuid4()),
                                "rows": [prev_row]})
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo))
    assert res["status"] == "published"
    assert "Biến động so với phiên trước: gọi ký quỹ" in _section(repo, "early_warning_calls")


def test_eod_memo_without_a_previous_snapshot_states_no_comparison() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo))
    assert res["status"] == "published"
    assert "Biến động so với phiên trước" not in _section(repo, "early_warning_calls")



def test_eod_memo_compares_proposals_with_the_previous_session() -> None:
    from scripts.build_desk_state import publish_daily_memo

    repo = _InMemoryMemoRepo()
    prev = [{**{k: v for k, v in p.items() if k not in {"id", "revision"}}, "as_of": "2026-12-10",
             "action": "no_change"} for p in repo.proposals]
    res = publish_daily_memo(repo=repo, **_eod_kwargs(repo), prev_proposals=prev,
                             prev_proposals_as_of=date(2026, 12, 10))
    assert res["status"] == "published"
    assert "So với phiên trước, số đề xuất cần xử lý" in _section(repo, "market_overview")


def test_draft_compares_calls_with_the_previous_weekdays_snapshot(memo_env) -> None:
    client, repo = memo_env
    snap = repo.call_snapshots[0]
    prev_row = {**snap["rows"][0], "status_stress": "OK", "shortfall_vnd": 0, "newly_crossing": False}
    repo.call_snapshots.append({**snap, "id": str(uuid.uuid4()), "as_of": "2026-12-10", "run_id": str(uuid.uuid4()),
                                "rows": [prev_row]})
    r = _draft(client, repo)
    assert r.status_code == 201, r.text
    body = next(s["body"] for s in r.json()["memo"]["sections"] if s["id"] == "early_warning_calls")
    assert "Biến động so với phiên trước: gọi ký quỹ" in body


def test_draft_ignores_a_previous_snapshot_of_another_policy(memo_env) -> None:
    client, repo = memo_env
    snap = repo.call_snapshots[0]
    repo.call_snapshots.append({**snap, "id": str(uuid.uuid4()), "as_of": "2026-12-10", "policy_id": str(uuid.uuid4()),
                                "run_id": str(uuid.uuid4())})
    r = _draft(client, repo)
    assert r.status_code == 201, r.text
    body = next(s["body"] for s in r.json()["memo"]["sections"] if s["id"] == "early_warning_calls")
    assert "Biến động so với phiên trước" not in body


# -- deferred review findings (follow-up): idempotent draft retries --------------------------------------
def test_draft_retry_replays_the_stored_result_without_rebuilding(memo_env, monkeypatch) -> None:
    import risk.desk.memo as memo_mod

    client, repo = memo_env
    idem = str(uuid.uuid4())
    first = _draft(client, repo, idem=idem)
    assert first.status_code == 201, first.text
    # State moves on after the first answer: a decision lands and a newer snapshot is published.
    repo.decisions.append({"workspace_id": str(repo.demo_ws_id), "id": str(uuid.uuid4()),
                           "proposal_id": str(repo.hbs_prop_id), "proposal_revision": 1, "action": "approve",
                           "created_at": "2026-12-11T05:00:00+00:00"})
    new_run = str(uuid.uuid4())
    repo.call_snapshots.insert(0, {**repo.call_snapshots[0], "id": str(uuid.uuid4()), "run_id": new_run})
    repo.workspaces[str(repo.demo_ws_id)]["source_run_id"] = new_run
    built: list[int] = []
    monkeypatch.setattr(memo_mod, "build_memo_context", lambda *a, **k: built.append(1))
    retry = _draft(client, repo, idem=idem)
    assert retry.status_code == 200, retry.text
    assert retry.json()["memo_id"] == first.json()["memo_id"] and retry.json()["replayed"] is True
    assert built == [] and len(repo.memos) == 1


def test_draft_key_reused_for_another_request_or_caller_is_a_conflict(memo_env) -> None:
    client, repo = memo_env
    idem = str(uuid.uuid4())
    assert _draft(client, repo, idem=idem).status_code == 201
    other_body = client.post(f"/api/desk/workspaces/{repo.demo_ws_id}/memos/draft", json={"as_of": "2026-12-11"},
                             headers=_h("maker-token", idem))
    assert other_body.status_code == 409
    other_actor = _draft(client, repo, token="checker-token", idem=idem)
    assert other_actor.status_code == 409
    assert len(repo.memos) == 1


def test_draft_refuses_before_building_when_a_new_run_only_moved_the_pointer(memo_env, monkeypatch) -> None:
    """t4_r8: desk_read_calls ignores source_run_id; a run that refreshed only proposals must be caught."""
    import risk.desk.memo as memo_mod

    client, repo = memo_env
    built: list[int] = []
    monkeypatch.setattr(memo_mod, "build_memo_context", lambda *a, **k: built.append(1))
    repo.workspaces[str(repo.demo_ws_id)]["source_run_id"] = str(uuid.uuid4())  # newer run, no snapshot of its own
    r = _draft(client, repo)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "session_changed"
    assert built == [] and not any(n.startswith("desk_publish_memo") for n, _ in repo.rpc_log)


def test_self_check_is_refused_for_a_maker_who_now_holds_the_checker_role(memo_env) -> None:
    """t4 LOW: the refusal must come from the self-check, not from a missing checker membership."""
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    base = f"/api/desk/workspaces/{repo.demo_ws_id}/memos/{memo['id']}"
    sub = client.post(f"{base}/submit", json={"expected_revision": 1}, headers=_h("maker-token"))
    assert sub.status_code == 200
    for m in repo.members:  # the submitting maker is now a checker of the workspace
        if m["workspace_id"] == str(repo.demo_ws_id) and str(m["user_id"]) == str(repo.maker_id):
            m["role"] = "checker"
    r = client.post(f"{base}/review", json={"action": "approve", "expected_revision": sub.json()["revision"]},
                    headers=_h("self-checker-token"))
    assert r.status_code == 403
    assert any(n == "desk_memo_transition" for n, _ in repo.rpc_log)
    assert next(m for m in repo.memos if m["id"] == memo["id"])["status"] == "submitted"


def test_published_memo_payload_carries_no_fixture_account_identifier(memo_env) -> None:
    """t4 LOW: check the fixture's own identifiers (dashed, alphanumeric and numeric forms) everywhere."""
    client, repo = memo_env
    snap = repo.call_snapshots[0]
    snap["rows"] = [snap["rows"][0], {**snap["rows"][0], "account_id": "ACC7731"},
                    {**snap["rows"][0], "account_id": "88123457"}]
    r = _draft(client, repo)
    assert r.status_code == 201, r.text
    payload = json.dumps(next(p for n, p in repo.rpc_log if n.startswith("desk_publish_memo"))["p_payload"],
                         ensure_ascii=False)
    for acc in {str(row["account_id"]) for row in snap["rows"]}:
        assert acc not in payload and acc.lower() not in payload.lower()
    assert "account_id" not in payload


def test_draft_counts_every_session_decision_across_pages_and_the_utc_boundary(memo_env) -> None:
    """t4_r9: >200 linked decisions, newest first, part of them 00:00-07:00 ICT (previous UTC date)."""
    from datetime import timedelta

    client, repo = memo_env
    ws = str(repo.demo_ws_id)
    rows = []
    start = datetime(2026, 12, 10, 17, 1, tzinfo=timezone.utc)  # 00:01 ICT on the session day
    for i in range(230):  # session decisions spread from 00:01 ICT to the afternoon
        prop, action = (repo.aaa_prop_id, "override") if i % 23 == 0 else (repo.hbs_prop_id, "approve")
        rows.append({"workspace_id": ws, "id": str(uuid.uuid4()), "proposal_id": str(prop), "proposal_revision": 1,
                     "action": action, "created_at": (start + timedelta(minutes=2 * i)).isoformat()})
    for i in range(5):  # previous session (15:00 ICT the day before): never counted
        rows.append({"workspace_id": ws, "id": str(uuid.uuid4()), "proposal_id": str(repo.hbs_prop_id),
                     "proposal_revision": 1, "action": "approve",
                     "created_at": datetime(2026, 12, 10, 8, i, tzinfo=timezone.utc).isoformat()})
    rows.sort(key=lambda r: r["created_at"], reverse=True)  # the decisions table's newest-first order
    repo.decisions.extend(rows)
    assert sum(1 for r in rows if r["created_at"] < "2026-12-11") > 0  # some session rows carry the UTC day before
    r = _draft(client, repo)
    assert r.status_code == 201, r.text
    body = next(s["body"] for s in r.json()["memo"]["sections"] if s["id"] == "proposals_and_decisions")
    overrides = sum(1 for i in range(230) if i % 23 == 0)
    assert f"Tiến độ xử lý của bàn rủi ro: 230 lượt xử lý (phê duyệt: {230 - overrides}, ghi đè: {overrides})." in body


# -- follow-up triage 2026-12-23 ------------------------------------------------------------------------
def test_edit_cannot_nest_one_generated_item_under_another(memo_env) -> None:
    """Both items are verbatim; only their new parent/child relation is wrong."""
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    calls = _calls_section(sections)
    first, second, *rest = calls["body"].splitlines()
    calls["body"] = "\n".join([first, "  " + second, *rest])
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == 422
    assert r.json()["detail"]["changed_figure_statements"] == ["early_warning_calls#3"]


def test_a_continuation_line_is_split_off_as_a_note(memo_env) -> None:
    """A comment typed under a generated item without a bullet is a note, never part of that statement."""
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    calls = _calls_section(sections)
    generated = calls["body"]
    note = "Ghi chú: Bàn rủi ro sẽ liên hệ khách hàng trong phiên tới."
    calls["body"] = f"{generated}\n  {note}"
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == 200, r.text
    assert _calls_section(_sections(repo.memos[0]))["body"] == f"{generated}\n- {note}"


@pytest.mark.parametrize("typed", [
    lambda b: b + "\n\nCần liên hệ khách hàng trong phiên tới.",
    lambda b: b + "\n- Cần liên hệ khách hàng trong phiên tới.",
    lambda b: "Cần liên hệ khách hàng trong phiên tới.\n\n" + b,
    lambda b: b + " Cần liên hệ khách hàng trong phiên tới.",
    lambda b: b + "\nNote: Cần liên hệ khách hàng trong phiên tới.",
])
def test_a_plain_comment_is_saved_as_a_note_below_the_generated_items(memo_env, typed) -> None:
    """Audit B7: the maker had to know the "Ghi chú: " form and was not told so."""
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    calls = _calls_section(sections)
    generated = calls["body"]
    calls["body"] = typed(generated)
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == 200, r.text
    saved = _calls_section(_sections(repo.memos[0]))["body"].splitlines()
    assert saved[-1] == "- Ghi chú: Cần liên hệ khách hàng trong phiên tới."
    assert [ln for ln in saved[:-1]] == [ln for ln in generated.splitlines() if ln.strip()]


@pytest.mark.parametrize(("comment", "word"), [
    ("Cần theo dõi 12 khách hàng.", "12"),
    ("Tổng nợ vẫn an toàn.", "Tổng"),
    ("Cần liên hệ hai khách hàng.", "hai khách hàng"),
])
def test_a_refused_comment_names_the_word_and_the_rule(memo_env, comment: str, word: str) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    _calls_section(sections)["body"] += f"\n{comment}"
    r = _edit(client, repo, memo["id"], sections, 1)
    detail = r.json()["detail"]
    assert r.status_code == 422 and repo.memos[0]["revision"] == 1
    assert detail["refused_comments"][0]["word"] == word
    assert f"“{word}”" in detail["message"] and "Comments cannot state" in detail["message"]


@pytest.mark.parametrize("note, status", [
    ("Không đồng ý với nhận định này.", 200),
    ("Cần liên hệ riêng với khách hàng.", 200),
    ("Cần liên hệ các khách hàng trong phiên tới.", 200),
    ("Không đồng nào được ghi nhận.", 422),
    ("Chỉ nêu riêng khách hàng tổ chức.", 422),
    ("Cần liên hệ riêng khách hàng sàn HNX.", 422),
])
def test_edit_notes_accept_everyday_phrases_but_not_figures_or_scopes(memo_env, note: str, status: int) -> None:
    client, repo = memo_env
    memo = _draft(client, repo).json()["memo"]
    sections = _sections(memo)
    _calls_section(sections)["body"] += f"\n- Ghi chú: {note}"
    r = _edit(client, repo, memo["id"], sections, 1)
    assert r.status_code == status, r.text
