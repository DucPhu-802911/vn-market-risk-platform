"""FastAPI routes for the Phase 3 Risk Desk maker/checker workflow (Task 4).

Design & security invariants:
- No ML model loading or whole-book recomputation inside HTTP requests (Render 512 MB RAM).
- All responses carry ``Cache-Control: no-store``.
- Bearer tokens come exclusively from ``Authorization: Bearer ...`` (never query strings).
- Mutations require ``Idempotency-Key: <UUID>`` and delegate atomically to ``DeskWorkflow``.
- Public demo readers/writers can never address ``system`` workspaces (403) or unknown
  arbitrary workspace IDs (404). Retired demo workspaces are read-only; writes return 409
  with ``active_workspace_id``.
- ``GET /calls`` returns HTTP 202 ``recomputing`` whenever no ``call_snapshots`` row matches
  the workspace's ``current_policy_id`` (never silently serves an older policy as current).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
import requests
import yaml

from api.desk_auth import get_demo_login_info, resolve_actor
from risk.config import load_risk_config
from risk.desk.contracts import (
    CallPage,
    DeskActor,
    DeskJobStatus,
    ExportReceipt,
    ProposalAction,
    ProposalStatus,
    TransitionCommand,
    TransitionKind,
    VISITOR_ACTOR_ID,
    VN_TIMEZONE,
    validate_ratio_pct,
)
from risk.desk.export import (
    ALLOWED_EXPORT_FILENAMES,
    ExportVerificationError,
    decode_and_verify_artifact_file,
)
from risk.desk.repository import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    DeskRepository,
    DeskRepositoryError,
    decode_cursor,
    encode_cursor,
)
from risk.desk.snapshots import read_prev_proposal_snapshot
from risk.desk.workflow import (
    DeskConflictError,
    DeskForbiddenError,
    DeskNotFoundError,
    DeskServiceUnavailableError,
    DeskValidationError,
    DeskWorkflow,
    DeskWorkflowError,
    map_repository_error,
)

_LOG = logging.getLogger("api.desk")


class DeskRoute(APIRoute):
    """Apply no-store to validation errors too; never expose transport internals."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await handler(request)
            except RequestValidationError as exc:
                response = JSONResponse(status_code=422, content={"detail": [
                    {"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()
                ]})
            except (requests.RequestException, ValidationError) as exc:
                # Types and field names only: values may hold account data.
                fields = [".".join(map(str, e["loc"])) for e in exc.errors()] if isinstance(exc, ValidationError) else []
                _LOG.error("Desk request failed with %s %s on %s", type(exc).__name__, fields, request.url.path)
                response = JSONResponse(status_code=503, content={"detail": "Desk service unavailable"})
            except HTTPException as exc:
                response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail},
                                        headers=exc.headers)
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


desk_router = APIRouter(prefix="/api/desk", tags=["desk"], route_class=DeskRoute)

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_FORBIDDEN_TOKEN_QUERY_PARAMS = frozenset({"token", "access_token", "authorization", "jwt", "bearer"})
_MAX_POLICY_ITEM_PAGES = 25  # Bound complete policy reads using MAX_PAGE_LIMIT per request.
_MAX_BATCH_ITEM_PAGES = 5  # CreateBatchRequest caps batches at 500 items (<= 3 pages at MAX_PAGE_LIMIT).
_BATCH_DETAIL_ID_CHUNK = 100
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_FIXED_REFRESH_WORKFLOW = "desk_refresh.yml"
_DESK_WORKFLOW_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "desk_workflow.yml"
_DISPATCH_TIMEOUT_SECONDS = 5.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@lru_cache(maxsize=1)
def _load_lifecycle_config() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "mutation_per_user_per_minute": 30,
        "visitor_export_per_minute": 10,
        "dispatch_min_interval_seconds": 600,
        "max_dispatches_per_workspace_per_day": 12,
        "refresh_workflow": _FIXED_REFRESH_WORKFLOW,
    }
    if not _DESK_WORKFLOW_CONFIG_PATH.is_file():
        return defaults
    try:
        raw = yaml.safe_load(_DESK_WORKFLOW_CONFIG_PATH.read_text(encoding="utf-8")) or {}
        section = raw.get("lifecycle") if isinstance(raw, dict) else None
        if isinstance(section, dict):
            merged = dict(defaults)
            merged.update(section)
            return merged
    except Exception:  # noqa: BLE001
        return defaults
    return defaults


def _repo_supports_rate_limits(repo: Any) -> bool:
    return bool(getattr(repo, "supports_rate_limits", isinstance(repo, DeskRepository)))


def _enforce_mutation_rate_limit(
    repo: Any,
    workspace_id: UUID,
    actor_id: UUID,
    *,
    limit: int | None = None,
) -> None:
    """Enforce per-actor mutation/export rate limit in Postgres (survives API restarts)."""
    if not _repo_supports_rate_limits(repo):
        return
    cfg = _load_lifecycle_config()
    resolved_limit = int(limit if limit is not None else cfg.get("mutation_per_user_per_minute", 30))
    try:
        result = repo.rpc(
            "desk_check_rate_limit",
            {
                "p_workspace_id": workspace_id,
                "p_actor_id": actor_id,
                "p_kind": "user_mutation_minute",
                "p_limit": resolved_limit,
                "p_min_interval_seconds": 0,
                "p_now": _utc_now(),
            },
        )
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
        return  # pragma: no cover

    if isinstance(result, dict) and result.get("allowed") is False:
        retry_after = max(1, int(result.get("retry_after_seconds") or 60))
        raise HTTPException(
            status_code=429,
            detail="Mutation rate limit exceeded; please retry shortly.",
            headers={**_NO_STORE_HEADERS, "Retry-After": str(retry_after)},
        )


def _not_dispatched(job_id: UUID, why: str) -> bool:
    """Say in the server log why the API did not start the worker; the job stays queued for pg_cron."""
    _LOG.warning("Desk refresh job %s not started by the API: %s", job_id, why)
    return False


def dispatch_desk_refresh(
    job_id: UUID,
    *,
    workspace_id: UUID | None = None,
    repo: Any | None = None,
    session: Any | None = None,
    now: datetime | None = None,
) -> bool:
    """Dispatch ONLY the committed ``job_id`` to the fixed ``desk_refresh.yml`` workflow.

    Returns ``True`` when GitHub Actions accepts the dispatch, or ``False`` when throttled,
    unconfigured, or unreachable. The job is already persisted in ``desk_jobs``, so returning
    ``False`` never loses work: pg_cron looks for queued jobs every minute (ops/SCHEDULES.md).
    """
    job_uuid = job_id if isinstance(job_id, UUID) else UUID(str(job_id))
    token = (
        os.getenv("DESK_GITHUB_DISPATCH_TOKEN", "").strip()
        or os.getenv("GITHUB_DISPATCH_TOKEN", "").strip()
    )
    repo_slug = (
        os.getenv("DESK_GITHUB_REPOSITORY", "").strip()
        or os.getenv("GITHUB_REPOSITORY", "").strip()
    )
    ref = os.getenv("DESK_GITHUB_REF", "main").strip() or "main"
    if not token or not repo_slug or not _GITHUB_REPO_RE.fullmatch(repo_slug):
        return _not_dispatched(job_uuid, "DESK_GITHUB_DISPATCH_TOKEN or DESK_GITHUB_REPOSITORY is not set")

    cfg = _load_lifecycle_config()
    min_interval = int(cfg.get("dispatch_min_interval_seconds", 600))
    max_per_day = int(cfg.get("max_dispatches_per_workspace_per_day", 12))
    workflow_file = _FIXED_REFRESH_WORKFLOW

    if workspace_id is not None and repo is not None and _repo_supports_rate_limits(repo):
        try:
            quota = repo.rpc(
                "desk_check_rate_limit",
                {
                    "p_workspace_id": workspace_id,
                    "p_actor_id": None,
                    "p_kind": "workspace_dispatch",
                    "p_limit": max_per_day,
                    "p_min_interval_seconds": min_interval,
                    "p_now": now if now is not None else _utc_now(),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _not_dispatched(job_uuid, f"rate limit check failed ({type(exc).__name__})")
        if not isinstance(quota, dict) or quota.get("allowed") is not True:
            return _not_dispatched(job_uuid, "dispatch limit reached for this workspace")

    http = session if session is not None else requests.Session()
    url = f"https://api.github.com/repos/{repo_slug}/actions/workflows/{workflow_file}/dispatches"
    try:
        resp = http.post(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"ref": ref, "inputs": {"job_id": str(job_uuid)}},
            timeout=_DISPATCH_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001
        return _not_dispatched(job_uuid, f"GitHub could not be reached ({type(exc).__name__})")
    status = int(getattr(resp, "status_code", 500))
    return True if 200 <= status < 300 else _not_dispatched(job_uuid, f"GitHub answered {status}")


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "override"]
    ratio_pct: Decimal | None = None
    reason: str | None = None
    expected_revision: int = Field(ge=1)

    @field_validator("ratio_pct", mode="before")
    @classmethod
    def _validate_ratio(cls, v: Any) -> Decimal | None:
        if v is None:
            return None
        return validate_ratio_pct(v)


class CreateBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_ids: list[UUID] = Field(min_length=1, max_length=500)
    base_policy_id: UUID
    run_id: UUID


class SubmitBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class ReviewBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]
    reason: str | None = None
    expected_revision: int = Field(ge=1)


class BatchExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_snapshot_id: UUID


class CallExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Repository & guard helpers (monkeypatch-friendly for unit tests)
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _default_repository() -> DeskRepository:
    return DeskRepository()


def get_desk_repository() -> Any:
    """Return the configured ``DeskRepository`` or raise 503 if Supabase is unconfigured."""
    try:
        return _default_repository()
    except EnvironmentError as exc:
        raise HTTPException(
            status_code=503,
            detail="Desk workflow service unavailable: Supabase credentials not configured.",
            headers=_NO_STORE_HEADERS,
        ) from exc


def _reject_query_tokens(request: Request) -> None:
    """Actively reject bearer tokens supplied in query parameters."""
    for key in request.query_params.keys():
        if key.strip().lower() in _FORBIDDEN_TOKEN_QUERY_PARAMS:
            raise HTTPException(
                status_code=401,
                detail="Authentication tokens must be sent in the Authorization header, never query strings.",
                headers=_NO_STORE_HEADERS,
            )


def _parse_idempotency_key(idempotency_key: str | None) -> UUID:
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key header (UUID) is required for desk mutations.",
            headers=_NO_STORE_HEADERS,
        )
    try:
        return UUID(idempotency_key.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key header must be a valid UUID.",
            headers=_NO_STORE_HEADERS,
        ) from exc


def _raise_http(exc: DeskWorkflowError) -> None:
    if isinstance(exc, DeskConflictError) and exc.active_workspace_id:
        detail: Any = {
            "message": exc.detail,
            "code": exc.code,
            "active_workspace_id": exc.active_workspace_id,
        }
    else:
        detail = exc.detail
    raise HTTPException(status_code=exc.status_code, detail=detail, headers=_NO_STORE_HEADERS) from exc


def _load_accessible_workspace(repo: Any, workspace_id: UUID, *, for_write: bool = False) -> dict[str, Any]:
    """Validate that ``workspace_id`` exists, is not ``system``, and enforce retired write rules."""
    try:
        ws_page = repo.page("workspaces", workspace_id, cursor=None, limit=1)
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    items = ws_page.get("items") or []
    if not items:
        raise HTTPException(status_code=404, detail="Workspace not found.", headers=_NO_STORE_HEADERS)

    ws = items[0]
    if str(ws.get("kind") or "").lower() == "system":
        raise HTTPException(
            status_code=403,
            detail="System workspace is not accessible through the public desk API.",
            headers=_NO_STORE_HEADERS,
        )

    if for_write and ws.get("retired_at") is not None:
        active = repo.get_active_demo_workspace()
        active_id = str(active["id"]) if active and active.get("id") else None
        raise HTTPException(
            status_code=409,
            detail={
                "message": "This demo workspace generation has been retired and is read-only.",
                "code": "workspace_retired",
                "active_workspace_id": active_id,
            },
            headers=_NO_STORE_HEADERS,
        )
    return ws


def _resolve_actor_or_http(authorization: str | None, workspace_id: UUID, repo: Any) -> DeskActor:
    try:
        return resolve_actor(authorization, workspace_id, repo=repo)
    except DeskWorkflowError as exc:
        _raise_http(exc)
        raise  # pragma: no cover


def _require_mutation_context(
    request: Request,
    workspace_id: UUID,
    authorization: str | None,
    idempotency_key: str | None,
) -> tuple[Any, DeskActor, UUID]:
    """Validate token transport, workspace scope, caller authz, retired lock, and Idempotency-Key."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    ws = _load_accessible_workspace(repo, workspace_id, for_write=False)
    actor = _resolve_actor_or_http(authorization, workspace_id, repo)
    if not actor.authenticated or actor.user_id is None or actor.role == "visitor":
        raise HTTPException(
            status_code=403,
            detail="Read-only visitor cannot perform workflow mutations.",
            headers=_NO_STORE_HEADERS,
        )
    if ws.get("retired_at") is not None:
        active = repo.get_active_demo_workspace()
        active_id = str(active["id"]) if active and active.get("id") else None
        raise HTTPException(
            status_code=409,
            detail={
                "message": "This demo workspace generation has been retired and is read-only.",
                "code": "workspace_retired",
                "active_workspace_id": active_id,
            },
            headers=_NO_STORE_HEADERS,
        )
    idem_uuid = _parse_idempotency_key(idempotency_key)
    _enforce_mutation_rate_limit(repo, workspace_id, actor.user_id)
    return repo, actor, idem_uuid


def _json_response(content: Any, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content=content, status_code=status_code, headers=_NO_STORE_HEADERS)


# ---------------------------------------------------------------------------
# Session endpoint
# ---------------------------------------------------------------------------
@desk_router.get("/session")
def get_desk_session(
    request: Request,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Return the active demo workspace metadata, caller role, and public demo login info."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    try:
        active_ws = repo.get_active_demo_workspace()
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if not active_ws:
        raise HTTPException(
            status_code=503,
            detail="No active demo workspace is initialized.",
            headers=_NO_STORE_HEADERS,
        )

    ws_id = UUID(str(active_ws["id"]))
    actor = _resolve_actor_or_http(authorization, ws_id, repo)
    demo_login = get_demo_login_info()

    return _json_response(
        {
            "actor": {
                "user_id": str(actor.user_id) if actor.user_id else None,
                "email": actor.email,
                "authenticated": actor.authenticated,
            },
            "role": actor.role,
            "workspace_id": str(ws_id),
            "generation": active_ws.get("generation"),
            "current_policy_id": active_ws.get("current_policy_id"),
            "demo_login": demo_login.model_dump(mode="json"),
        }
    )


# ---------------------------------------------------------------------------
# Workspace read endpoints
# ---------------------------------------------------------------------------
@desk_router.get("/workspaces/{workspace_id}/proposals")
def list_proposals(
    request: Request,
    workspace_id: UUID,
    as_of: date | None = Query(default=None),
    status: ProposalStatus | None = Query(default=None),
    action: list[ProposalAction] | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    filters: dict[str, Any] = {}
    if as_of is not None:
        filters["as_of"] = as_of
    if status is not None:
        filters["status"] = status.value
    if action:
        filters["action"] = sorted({a.value for a in action})

    try:
        page = repo.page(
            "proposals",
            workspace_id,
            cursor=cursor,
            limit=limit,
            filters=filters or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


@desk_router.get("/workspaces/{workspace_id}/decisions")
def list_decisions(
    request: Request,
    workspace_id: UUID,
    proposal_id: UUID | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Return bounded paginated maker decisions for rehydrating current proposal decisions."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    filters: dict[str, Any] = {}
    if proposal_id is not None:
        filters["proposal_id"] = proposal_id

    try:
        page = repo.page(
            "decisions",
            workspace_id,
            cursor=cursor,
            limit=limit,
            filters=filters or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


@desk_router.get("/workspaces/{workspace_id}/batches")
def list_batches(
    request: Request,
    workspace_id: UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    try:
        page = repo.page("batches", workspace_id, cursor=cursor, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


def _load_rows_by_ids(
    repo: Any,
    table: str,
    workspace_id: UUID,
    ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Bounded chunked lookup of rows by primary key ``id`` within a single workspace."""
    unique_ids = list(dict.fromkeys(ids))
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(unique_ids), _BATCH_DETAIL_ID_CHUNK):
        chunk_ids = unique_ids[start : start + _BATCH_DETAIL_ID_CHUNK]
        try:
            page = repo.page(
                table,
                workspace_id,
                cursor=None,
                limit=max(len(chunk_ids), 1),
                filters={"id": chunk_ids},
            )
        except DeskRepositoryError as exc:
            _raise_http(map_repository_error(exc))
        for row in page.get("items") or []:
            row_id = str(row.get("id") or "")
            if row_id:
                found[row_id] = row
    return found


@desk_router.get("/workspaces/{workspace_id}/batches/{batch_id}")
def get_batch_detail(
    request: Request,
    workspace_id: UUID,
    batch_id: UUID,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Return a batch with its frozen batch_items, maker decisions, and proposal evidence."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    try:
        batch_page = repo.page(
            "batches",
            workspace_id,
            cursor=None,
            limit=1,
            filters={"id": batch_id},
        )
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))

    batches = batch_page.get("items") or []
    if not batches:
        raise HTTPException(status_code=404, detail="Batch not found.", headers=_NO_STORE_HEADERS)

    batch_items: list[dict[str, Any]] = []
    next_cursor: str | None = None
    for _ in range(_MAX_BATCH_ITEM_PAGES):
        try:
            chunk = repo.page(
                "batch_items",
                workspace_id,
                cursor=next_cursor,
                limit=MAX_PAGE_LIMIT,
                filters={"batch_id": batch_id},
            )
        except DeskRepositoryError as exc:
            _raise_http(map_repository_error(exc))
        batch_items.extend(chunk.get("items") or [])
        next_cursor = chunk.get("next_cursor")
        if next_cursor is None:
            break

    if next_cursor is not None:
        raise HTTPException(
            status_code=503,
            detail="Batch detail exceeds the read bound.",
            headers=_NO_STORE_HEADERS,
        )

    decision_ids = [str(bi["decision_id"]) for bi in batch_items if bi.get("decision_id")]
    proposal_ids = [str(bi["proposal_id"]) for bi in batch_items if bi.get("proposal_id")]
    decisions_by_id = _load_rows_by_ids(repo, "decisions", workspace_id, decision_ids) if decision_ids else {}
    proposals_by_id = _load_rows_by_ids(repo, "proposals", workspace_id, proposal_ids) if proposal_ids else {}

    detailed_items: list[dict[str, Any]] = []
    for bi in batch_items:
        prop_id = str(bi["proposal_id"])
        dec_id = str(bi["decision_id"])
        dec = decisions_by_id.get(dec_id)
        prop = proposals_by_id.get(prop_id)
        if dec is None or prop is None:
            raise HTTPException(
                status_code=503,
                detail="Batch detail references missing frozen decision or proposal record.",
                headers=_NO_STORE_HEADERS,
            )
        detailed_items.append(
            {
                "proposal_id": prop_id,
                "decision_id": dec_id,
                "decision": dec,
                "proposal": prop,
            }
        )

    detailed_items.sort(
        key=lambda item: (
            str(item["proposal"].get("exchange") or ""),
            str(item["proposal"].get("ticker") or ""),
            item["proposal_id"],
        )
    )
    return _json_response({"batch": batches[0], "items": detailed_items})


@lru_cache(maxsize=1)
def _call_thresholds_pct() -> tuple[float, float]:
    stress = load_risk_config()["stress_test"]
    return round(float(stress["call_ltv"]) * 100, 4), round(float(stress["force_sell_ltv"]) * 100, 4)


@lru_cache(maxsize=1)
def _call_stress() -> tuple[int, dict[str, float]]:
    """The stress every call list row carries, from the same two config files the nightly run uses."""
    calls = yaml.safe_load(_DESK_WORKFLOW_CONFIG_PATH.read_text(encoding="utf-8"))["calls"]
    bands = load_risk_config()["price_bands"]
    return int(calls["stress_sessions"]), {ex: round(float(band) * 100, 4) for ex, band in bands.items()}


@desk_router.get("/workspaces/{workspace_id}/calls")
def get_calls(
    request: Request,
    workspace_id: UUID,
    as_of: date | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Return paginated early-warning call rows for the workspace's latest approved policy.

    Returns HTTP 202 with ``status="recomputing"`` until a ``call_snapshots`` row matching
    ``workspace.current_policy_id`` is available; never silently serves an older policy.
    Returns HTTP 404 when ``as_of`` names a session no job will produce, so clients stop polling.
    """
    _reject_query_tokens(request)
    repo = get_desk_repository()
    ws = _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    try:
        cursor_values = decode_cursor(cursor) if cursor is not None else None
        if cursor_values is not None:
            UUID(str(cursor_values["snapshot_id"]))
            offset = cursor_values["offset"]
            if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 2147483647:
                raise ValueError("Invalid call cursor offset")
        page = repo.rpc("desk_read_calls", {
            "p_workspace_id": workspace_id,
            "p_as_of": as_of,
            "p_cursor": cursor_values,
            "p_limit": limit,
        })
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="Malformed pagination cursor.", headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if page.get("status") == "recomputing" and as_of is not None and (
        page.get("job_status") == DeskJobStatus.SUCCEEDED.value or as_of > _utc_now().astimezone(VN_TIMEZONE).date()
    ):
        raise HTTPException(
            status_code=404, headers=_NO_STORE_HEADERS,
            detail=f"No call list exists for session {as_of} under the current policy.",
        )
    if page.get("next_cursor") is not None:
        page["next_cursor"] = encode_cursor(page["next_cursor"])
    page["call_ltv_pct"], page["force_sell_ltv_pct"] = _call_thresholds_pct()
    page["stress_sessions"], page["stress_drop_pct"] = _call_stress()
    payload = CallPage.model_validate(page).model_dump(mode="json")
    return _json_response(payload, status_code=202 if payload["status"] == "recomputing" else 200)


@desk_router.get("/workspaces/{workspace_id}/policies")
def list_policies(
    request: Request,
    workspace_id: UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    try:
        page = repo.page("policy_versions", workspace_id, cursor=cursor, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


@desk_router.get("/workspaces/{workspace_id}/policies/{policy_id}")
def get_policy_snapshot(
    request: Request,
    workspace_id: UUID,
    policy_id: UUID,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    try:
        pol_page = repo.page(
            "policy_versions",
            workspace_id,
            cursor=None,
            limit=1,
            filters={"id": policy_id},
        )
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))

    versions = pol_page.get("items") or []
    if not versions:
        raise HTTPException(status_code=404, detail="Policy version not found.", headers=_NO_STORE_HEADERS)

    items: list[dict[str, Any]] = []
    next_cursor: str | None = None
    for _ in range(_MAX_POLICY_ITEM_PAGES):
        try:
            chunk = repo.page(
                "policy_items",
                workspace_id,
                cursor=next_cursor,
                limit=MAX_PAGE_LIMIT,
                filters={"policy_id": policy_id},
            )
        except DeskRepositoryError as exc:
            _raise_http(map_repository_error(exc))
        items.extend(chunk.get("items") or [])
        next_cursor = chunk.get("next_cursor")
        if next_cursor is None:
            break

    if next_cursor is not None:
        raise HTTPException(status_code=503, detail="Policy snapshot exceeds the read bound.", headers=_NO_STORE_HEADERS)
    return _json_response({"version": versions[0], "items": items})


@desk_router.get("/workspaces/{workspace_id}/audit")
def list_audit_events(
    request: Request,
    workspace_id: UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    try:
        page = repo.page("audit_log", workspace_id, cursor=cursor, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


@desk_router.get("/workspaces/{workspace_id}/jobs")
def list_desk_jobs(
    request: Request,
    workspace_id: UUID,
    status: DeskJobStatus | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """Expose bounded workspace background refresh queue status (queued, running, failed, paused)."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    filters: dict[str, Any] = {}
    if status is not None:
        filters["status"] = status.value

    try:
        page = repo.page("desk_jobs", workspace_id, cursor=cursor, limit=limit, filters=filters or None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


# ---------------------------------------------------------------------------
# Workspace mutation endpoints (authenticated maker/checker + Idempotency-Key)
# ---------------------------------------------------------------------------
@desk_router.post("/workspaces/{workspace_id}/proposals/{proposal_id}/decisions")
def decide_proposal(
    request: Request,
    workspace_id: UUID,
    proposal_id: UUID,
    body: DecisionRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)

    cmd = TransitionCommand(
        kind=TransitionKind.DECIDE_PROPOSAL,
        entity_id=proposal_id,
        expected_revision=body.expected_revision,
        idempotency_key=idem_uuid,
        payload={
            "action": body.action,
            "ratio_pct": str(body.ratio_pct) if body.ratio_pct is not None else None,
            "reason": body.reason,
        },
    )
    try:
        result = DeskWorkflow(repo).transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)
    return _json_response(result.entity, status_code=200 if result.replayed else 201)


@desk_router.post("/workspaces/{workspace_id}/batches")
def create_batch(
    request: Request,
    workspace_id: UUID,
    body: CreateBatchRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)

    cmd = TransitionCommand(
        kind=TransitionKind.CREATE_BATCH,
        entity_id=None,
        expected_revision=None,
        idempotency_key=idem_uuid,
        payload={
            "decision_ids": [str(did) for did in body.decision_ids],
            "base_policy_id": str(body.base_policy_id),
            "run_id": str(body.run_id),
        },
    )
    try:
        result = DeskWorkflow(repo).transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)
    return _json_response(result.entity, status_code=200 if result.replayed else 201)


@desk_router.post("/workspaces/{workspace_id}/batches/{batch_id}/submit")
def submit_batch(
    request: Request,
    workspace_id: UUID,
    batch_id: UUID,
    body: SubmitBatchRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)

    cmd = TransitionCommand(
        kind=TransitionKind.SUBMIT_BATCH,
        entity_id=batch_id,
        expected_revision=body.expected_revision,
        idempotency_key=idem_uuid,
        payload={},
    )
    try:
        result = DeskWorkflow(repo).transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)
    return _json_response(result.entity, status_code=200)


@desk_router.post("/workspaces/{workspace_id}/batches/{batch_id}/review")
def review_batch(
    request: Request,
    workspace_id: UUID,
    batch_id: UUID,
    body: ReviewBatchRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)

    cmd = TransitionCommand(
        kind=TransitionKind.REVIEW_BATCH,
        entity_id=batch_id,
        expected_revision=body.expected_revision,
        idempotency_key=idem_uuid,
        payload={"action": body.action, "reason": body.reason},
    )
    try:
        result = DeskWorkflow(repo).transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)

    payload = dict(result.entity)
    if result.policy_version is not None:
        payload["policy_version"] = result.policy_version
    if result.job_id is not None:
        payload["job_id"] = str(result.job_id)
        if not result.replayed:
            dispatched = dispatch_desk_refresh(result.job_id, workspace_id=workspace_id, repo=repo)
            payload["dispatched"] = dispatched
            payload["dispatch_status"] = "dispatched" if dispatched else "queued"
    return _json_response(payload, status_code=200)


def _maker_action(repo: Any, name: str, params: dict[str, Any]) -> JSONResponse:
    try:
        row = repo.rpc(name, params)
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if not isinstance(row, dict):
        raise HTTPException(status_code=503, detail="Desk service unavailable", headers=_NO_STORE_HEADERS)
    return _json_response(row)


@desk_router.post("/workspaces/{workspace_id}/batches/{batch_id}/discard")
def discard_batch(
    request: Request,
    workspace_id: UUID,
    batch_id: UUID,
    body: SubmitBatchRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    """The maker closes their own draft; the decisions stay. The database makes a retry harmless."""
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    return _maker_action(repo, "desk_discard_batch", {
        "p_workspace_id": workspace_id, "p_actor_id": actor.user_id, "p_batch_id": batch_id,
        "p_expected_revision": body.expected_revision, "p_request_id": idem_uuid})


@desk_router.post("/workspaces/{workspace_id}/proposals/{proposal_id}/reopen")
def reopen_proposal(
    request: Request,
    workspace_id: UUID,
    proposal_id: UUID,
    body: SubmitBatchRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    """After a rejection the maker can decide the same proposal again."""
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    return _maker_action(repo, "desk_reopen_proposal", {
        "p_workspace_id": workspace_id, "p_actor_id": actor.user_id, "p_proposal_id": proposal_id,
        "p_expected_revision": body.expected_revision, "p_request_id": idem_uuid})


# ---------------------------------------------------------------------------
# Export registration & immutable artifact download endpoints (Task 5)
# ---------------------------------------------------------------------------
def _register_export_or_http(
    repo: Any,
    *,
    workspace_id: UUID,
    actor_id: UUID,
    batch_id: UUID | None,
    call_snapshot_id: UUID,
    idempotency_key: UUID,
) -> JSONResponse:
    try:
        raw = repo.rpc(
            "desk_register_export",
            {
                "p_workspace_id": workspace_id,
                "p_actor_id": actor_id,
                "p_batch_id": batch_id,
                "p_call_snapshot_id": call_snapshot_id,
                "p_idempotency_key": idempotency_key,
            },
        )
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if not isinstance(raw, dict):
        raise HTTPException(
            status_code=503,
            detail="Unexpected response payload from desk_register_export RPC.",
            headers=_NO_STORE_HEADERS,
        )
    receipt = ExportReceipt.model_validate(raw)
    status_code = 200 if receipt.replayed else 201
    return _json_response(receipt.model_dump(mode="json"), status_code=status_code)


@desk_router.post("/workspaces/{workspace_id}/batches/{batch_id}/exports")
def export_approved_batch(
    request: Request,
    workspace_id: UUID,
    batch_id: UUID,
    body: BatchExportRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    """Register an approved-batch export (policy + matching calls + manifest); maker/checker only."""
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    assert actor.user_id is not None
    return _register_export_or_http(
        repo,
        workspace_id=workspace_id,
        actor_id=actor.user_id,
        batch_id=batch_id,
        call_snapshot_id=body.call_snapshot_id,
        idempotency_key=idem_uuid,
    )


@desk_router.post("/workspaces/{workspace_id}/calls/{snapshot_id}/exports")
def export_call_snapshot(
    request: Request,
    workspace_id: UUID,
    snapshot_id: UUID,
    _body: CallExportRequest = Body(default_factory=CallExportRequest),
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    """Register an operational call-only export under the latest approved policy (visitor allowed)."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    ws = _load_accessible_workspace(repo, workspace_id, for_write=False)
    actor = _resolve_actor_or_http(authorization, workspace_id, repo)
    if ws.get("retired_at") is not None:
        active = repo.get_active_demo_workspace()
        active_id = str(active["id"]) if active and active.get("id") else None
        raise HTTPException(
            status_code=409,
            detail={
                "message": "This demo workspace generation has been retired and is read-only.",
                "code": "workspace_retired",
                "active_workspace_id": active_id,
            },
            headers=_NO_STORE_HEADERS,
        )
    idem_uuid = _parse_idempotency_key(idempotency_key)
    # Server always assigns the audit actor (visitor constant for anonymous downloads).
    audit_actor_id = actor.user_id if actor.user_id is not None else VISITOR_ACTOR_ID
    if actor.authenticated and actor.user_id is not None:
        _enforce_mutation_rate_limit(repo, workspace_id, actor.user_id)
    else:
        visitor_limit = int(_load_lifecycle_config().get("visitor_export_per_minute", 10))
        _enforce_mutation_rate_limit(repo, workspace_id, VISITOR_ACTOR_ID, limit=visitor_limit)
    return _register_export_or_http(
        repo,
        workspace_id=workspace_id,
        actor_id=audit_actor_id,
        batch_id=None,
        call_snapshot_id=snapshot_id,
        idempotency_key=idem_uuid,
    )


@desk_router.get("/workspaces/{workspace_id}/exports/{export_id}/files/{filename}")
def download_export_file(
    request: Request,
    workspace_id: UUID,
    export_id: UUID,
    filename: str,
    authorization: str | None = Header(default=None),
) -> Response:
    """Download one allowlisted immutable file from a registered export without recomputation."""
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)

    if filename not in ALLOWED_EXPORT_FILENAMES:
        raise HTTPException(status_code=404, detail="Export file not found.", headers=_NO_STORE_HEADERS)

    try:
        exp_page = repo.page("exports", workspace_id, cursor=None, limit=1, filters={"id": export_id})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    exp_items = exp_page.get("items") or []
    if not exp_items:
        raise HTTPException(status_code=404, detail="Export registration not found.", headers=_NO_STORE_HEADERS)

    artifact_id = UUID(str(exp_items[0]["artifact_id"]))
    try:
        art_page = repo.page("export_artifacts", workspace_id, cursor=None, limit=1, filters={"id": artifact_id})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    art_items = art_page.get("items") or []
    if not art_items:
        raise HTTPException(status_code=404, detail="Export artifact not found.", headers=_NO_STORE_HEADERS)

    artifact = art_items[0]
    try:
        raw_bytes, content_type = decode_and_verify_artifact_file(
            artifact.get("files") or {},
            artifact.get("manifest") or {},
            filename,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="File not found in export manifest.", headers=_NO_STORE_HEADERS) from exc
    except ExportVerificationError as exc:
        raise HTTPException(
            status_code=500,
            detail="Export artifact integrity verification failed.",
            headers=_NO_STORE_HEADERS,
        ) from exc

    manifest = artifact.get("manifest") or {}
    historical_flag = "true" if manifest.get("historical_policy") is True else "false"
    return Response(
        content=raw_bytes,
        media_type=content_type,
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "X-Export-Sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "X-Export-Historical-Policy": historical_flag,
        },
    )


# ---------------------------------------------------------------------------
# Phase 4 Task 4: daily risk memo routes (read, draft, edit, submit, review)
# ---------------------------------------------------------------------------
_MAX_MEMO_CALL_PAGES = 40        # 40 x MAX_PAGE_LIMIT = 8000 rows (book: 5000 accounts); larger is refused, never truncated
_MAX_MEMO_PROPOSAL_PAGES = 10
_MAX_MEMO_DECISION_PAGES = 5
_MAX_MEMO_REVISION_PAGES = 5


class DraftMemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = None
    # None -> config (memo.llm_enabled, off by default); the deterministic template is the default memo.
    use_llm: bool | None = None


class MemoSectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    title: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=8000)


class EditMemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sections: list[MemoSectionInput] = Field(min_length=1, max_length=10)
    edit_note: str | None = Field(default=None, max_length=1000)
    expected_revision: int = Field(ge=1)


class SubmitMemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class ReviewMemoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]
    reason: str | None = Field(default=None, max_length=2000)
    expected_revision: int = Field(ge=1)


def _memo_retriever() -> Any:
    """Shared lazy RAG retriever of the API process (BM25 when no Gemini key)."""
    from api.main import _rag_retriever  # local import: api.main includes this router

    return _rag_retriever()


def _load_memo_feeds() -> tuple[Any, Any]:
    """Causal disclosure events and official non-marginable lists (small committed CSVs)."""
    import pandas as pd

    from ingestion.disclosures import DEFAULT_EVENTS_PATH
    from ingestion.margin_lists.store import DEFAULT_LISTS_PATH, load_lists

    events = pd.read_csv(DEFAULT_EVENTS_PATH, dtype=str).fillna("") if Path(DEFAULT_EVENTS_PATH).exists() else None
    lists = load_lists(DEFAULT_LISTS_PATH) if Path(DEFAULT_LISTS_PATH).exists() else None
    return events, lists


def _page_all(repo: Any, table: str, workspace_id: UUID, *, filters: dict[str, Any] | None, max_pages: int,
              stop: Any = None) -> list[dict[str, Any]]:
    """Read up to ``max_pages`` pages; refuse (503) rather than silently truncate."""
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(max_pages):
        try:
            page = repo.page(table, workspace_id, cursor=cursor, limit=MAX_PAGE_LIMIT, filters=filters)
        except DeskRepositoryError as exc:
            _raise_http(map_repository_error(exc))
        items = page.get("items") or []
        rows.extend(items)
        cursor = page.get("next_cursor")
        if cursor is None or (stop is not None and items and stop(items[-1])):
            return rows
    raise HTTPException(status_code=503, detail=f"Too many {table} rows to build a memo safely.",
                        headers=_NO_STORE_HEADERS)


def _load_call_snapshot_rows(repo: Any, workspace_id: UUID, as_of: date | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    cursor_values: Any = None
    for _ in range(_MAX_MEMO_CALL_PAGES):
        try:
            page = repo.rpc("desk_read_calls", {"p_workspace_id": workspace_id, "p_as_of": as_of,
                                                "p_cursor": cursor_values, "p_limit": MAX_PAGE_LIMIT})
        except DeskRepositoryError as exc:
            _raise_http(map_repository_error(exc))
        if not isinstance(page, dict):
            raise HTTPException(status_code=503, detail="Desk service unavailable", headers=_NO_STORE_HEADERS)
        if page.get("status") != "ready":
            raise HTTPException(
                status_code=409,
                detail={"message": "Call snapshot for the current policy is recomputing; retry later.",
                        "code": "calls_recomputing"},
                headers=_NO_STORE_HEADERS,
            )
        if not meta:
            meta = {k: page.get(k) for k in ("as_of", "run_id", "policy_id", "snapshot_id", "ltv_basis")}
        rows.extend(page.get("items") or [])
        cursor_values = page.get("next_cursor")
        if cursor_values is None:
            return meta, rows
    raise HTTPException(status_code=503, detail="Call snapshot too large to build a memo safely.",
                        headers=_NO_STORE_HEADERS)


def _load_memo_or_404(repo: Any, workspace_id: UUID, memo_id: UUID) -> dict[str, Any]:
    try:
        page = repo.page("memos", workspace_id, cursor=None, limit=1, filters={"id": memo_id})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    items = page.get("items") or []
    if not items:
        raise HTTPException(status_code=404, detail="Memo not found.", headers=_NO_STORE_HEADERS)
    return items[0]


def _memo_conflict(message: str, code: str) -> HTTPException:
    return HTTPException(status_code=409, detail={"message": message, "code": code}, headers=_NO_STORE_HEADERS)


def _memo_account_ids(repo: Any, workspace_id: UUID, memo: dict[str, Any]) -> list[str]:
    """Account identifiers of the memo's OWN immutable call snapshot (its as_of, run and policy).

    The PII deny-list for human free text. A later snapshot of the same day (new policy or rerun)
    is never substituted: if the memo's snapshot is not exactly one row, the request is refused.
    """
    try:
        page = repo.page("call_snapshots", workspace_id, cursor=None, limit=2, filters={
            "as_of": str(memo.get("as_of"))[:10], "run_id": memo.get("run_id"), "policy_id": memo.get("policy_id"),
        })
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    items = page.get("items") or []
    if len(items) != 1 or not isinstance(items[0].get("rows"), list):
        raise _memo_conflict("The memo's call snapshot cannot be identified; text cannot be checked for "
                             "account identifiers.", "memo_snapshot_unverifiable")
    rows = items[0]["rows"]
    return sorted({str(r.get("account_id")).strip() for r in rows
                   if isinstance(r, dict) and str(r.get("account_id") or "").strip()})


def _expected_proposal_count(repo: Any, workspace_id: UUID, run_id: Any) -> tuple[int, int] | None:
    """(rows the run holds, rows of its own session) as the audit trail records them: what the run's
    proposal refresh wrote, or what a demo clone copied from a verified source run."""
    def _audit(filters: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            return repo.page("audit_log", workspace_id, cursor=None, limit=20, filters=filters).get("items") or []
        except DeskRepositoryError as exc:
            _raise_http(map_repository_error(exc))
        return []

    for ev in _audit({"entity_type": "desk_run", "entity_id": run_id, "action": "proposal_refresh_completed"}):
        count = (ev.get("after_state") or {}).get("row_count")
        if isinstance(count, int) and not isinstance(count, bool):
            return count, count  # a refresh writes only rows of its own session
    def _count(v: Any) -> int | None:
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    for ev in _audit({"entity_type": "workspace", "action": "workspace_rotated_from_system"}):
        after = ev.get("after_state") or {}
        if str(after.get("cloned_run_id")) != str(run_id):
            continue
        # A clone is only as complete as its source: the source run's refresh must have recorded a
        # row count, and the source run must still hold exactly that many rows. A snapshot published
        # without a proposal refresh (no record) never yields a "verified" empty set.
        recorded, held = _count(after.get("source_refresh_row_count")), _count(after.get("source_session_row_count"))
        total, session = _count(after.get("cloned_proposal_count")), _count(after.get("cloned_session_count"))
        # Source refresh record, source session rows and cloned session rows must all agree: a clone that
        # could not copy every recorded session row (e.g. already decided in the source) is not complete.
        if None in (recorded, held, total, session) or not recorded == held == session:
            return None
        return total, session
    return None


def _decision_vn_date(row: dict[str, Any]) -> date:
    from risk.desk.memo import _to_vn_business_date

    try:
        d = _to_vn_business_date(row.get("created_at"))
    except (TypeError, ValueError):
        d = None
    return d or date.max  # an unreadable timestamp never stops the read early


def _latest_call_meta(repo: Any, workspace_id: UUID) -> dict[str, Any]:
    try:
        page = repo.rpc("desk_read_calls", {"p_workspace_id": workspace_id, "p_as_of": None,
                                            "p_cursor": None, "p_limit": 1})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if not isinstance(page, dict):
        raise HTTPException(status_code=503, detail="Desk service unavailable", headers=_NO_STORE_HEADERS)
    return {k: page.get(k) for k in ("as_of", "run_id", "policy_id", "snapshot_id", "status")}


def _load_prev_call_rows(repo: Any, workspace_id: UUID, as_of: date, policy_id: Any,
                         ltv_basis: Any) -> tuple[list[dict[str, Any]] | None, date | None]:
    """The previous weekday's call snapshot under the same policy and LTV basis, when exactly one exists.

    Optional context for the memo's session-over-session comparison: anything unreadable or ambiguous
    makes the comparison unavailable instead of failing the draft.
    """
    from risk.desk.memo import _previous_weekday

    prev_date = _previous_weekday(as_of)
    try:
        page = repo.page("call_snapshots", workspace_id, cursor=None, limit=2,
                         filters={"as_of": prev_date.isoformat(), "policy_id": str(policy_id)})
    except DeskRepositoryError:
        return None, None
    items = page.get("items") if isinstance(page, dict) else None
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], dict):
        return None, None
    if (items[0].get("ltv_basis") or "approved_collateral") != (ltv_basis or "approved_collateral"):
        return None, None  # LTVs on different bases are not comparable
    rows = items[0].get("rows")
    if str(items[0].get("as_of") or "")[:10] != prev_date.isoformat() or not isinstance(rows, list) \
            or not all(isinstance(r, dict) for r in rows):
        return None, None
    return rows, prev_date


def _draft_request_hash(body: "DraftMemoRequest") -> str:
    """Hash of the draft request as sent: a retried key must repeat the same request."""
    canonical = json.dumps({"kind": "draft_memo", "as_of": body.as_of.isoformat() if body.as_of else None,
                            "use_llm": body.use_llm}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_current_run(repo: Any, workspace_id: UUID, meta: dict[str, Any]) -> None:
    """409 unless the workspace's source run is the snapshot's run and that run is of the snapshot's session."""
    try:
        ws_items = repo.page("workspaces", workspace_id, cursor=None, limit=1).get("items") or []
        run_items = repo.page("desk_runs", workspace_id, cursor=None, limit=1,
                              filters={"id": meta.get("run_id")}).get("items") or []
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    source_run = ws_items[0].get("source_run_id") if ws_items else None
    run_as_of = str(run_items[0].get("as_of") or "")[:10] if run_items else None
    if str(source_run) != str(meta.get("run_id")) or run_as_of != str(meta.get("as_of") or "")[:10]:
        raise _memo_conflict("The session changed while the memo inputs were read; retry.", "session_changed")


def _reject_account_ids_in_text(texts: Any, account_ids: list[str]) -> None:
    from risk.desk.memo import _contains_account_pii

    if any(t and _contains_account_pii(str(t), forbidden_ids=account_ids) for t in texts):
        raise HTTPException(status_code=422, detail="Memo text must not contain account identifiers.",
                            headers=_NO_STORE_HEADERS)


def _check_memo_policy_cutoff(repo: Any, workspace_id: UUID, policy_id: Any, as_of: date) -> None:
    """Refuse before any memo input is built when the policy took effect after as_of, or was approved after it.

    Same rule as desk_publish_memo: an approved batch that already priced this session's call snapshot is accepted
    even when the checker approved it after midnight."""
    from risk.desk.memo import _to_vn_business_date

    try:
        page = repo.page("policy_versions", workspace_id, cursor=None, limit=1, filters={"id": policy_id})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    items = page.get("items") or []
    if not items:
        raise _memo_conflict("The call snapshot's policy version was not found.", "policy_not_found")
    policy = items[0]
    eff = date.fromisoformat(str(policy.get("as_of"))[:10]) if policy.get("as_of") else None
    approved = _to_vn_business_date(policy.get("approved_at")) if policy.get("approved_at") else None
    if eff is None or approved is None:
        raise _memo_conflict("The policy version has no effective or approval date.", "policy_undated")
    if eff > as_of or (approved > as_of and policy.get("source_kind") != "approved_batch"):
        raise _memo_conflict(
            "The snapshot's policy took effect or was approved after the memo date; a memo for that session "
            "cannot be built from it.",
            "policy_after_as_of",
        )


@desk_router.get("/workspaces/{workspace_id}/memos")
def list_memos(
    request: Request,
    workspace_id: UUID,
    as_of: date | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)
    try:
        page = repo.page("memos", workspace_id, cursor=cursor, limit=limit,
                         filters={"as_of": as_of} if as_of is not None else None)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc), headers=_NO_STORE_HEADERS) from exc
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    return _json_response(page)


@desk_router.get("/workspaces/{workspace_id}/memos/{memo_id}")
def get_memo_detail(
    request: Request,
    workspace_id: UUID,
    memo_id: UUID,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    _reject_query_tokens(request)
    repo = get_desk_repository()
    _load_accessible_workspace(repo, workspace_id, for_write=False)
    if authorization is not None:
        _resolve_actor_or_http(authorization, workspace_id, repo)
    memo = _load_memo_or_404(repo, workspace_id, memo_id)
    revisions = _page_all(repo, "memo_revisions", workspace_id, filters={"memo_id": memo_id},
                          max_pages=_MAX_MEMO_REVISION_PAGES)
    return _json_response({"memo": memo, "revisions": revisions})


@desk_router.post("/workspaces/{workspace_id}/memos/draft")
def draft_memo(
    request: Request,
    workspace_id: UUID,
    body: DraftMemoRequest = Body(default_factory=DraftMemoRequest),
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    """Build and persist the day's memo from bounded workspace state (maker or checker)."""
    from risk.desk.memo import (
        InsufficientRegulatoryEvidence,
        build_memo_context,
        generate_daily_memo,
        memo_publish_payload,
    )

    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    if actor.role not in {"maker", "checker"}:
        raise HTTPException(status_code=403, detail="Drafting a memo requires the maker or checker role.",
                            headers=_NO_STORE_HEADERS)

    # A retry of an already answered request replays its stored result before anything is rebuilt:
    # rebuilding from later state (new decisions, a new snapshot) would differ and turn a retry into 409.
    request_hash = _draft_request_hash(body)
    try:
        replay = repo.rpc("desk_memo_request_replay", {"p_workspace_id": workspace_id,
                                                       "p_idempotency_key": idem_uuid,
                                                       "p_actor_id": actor.user_id,
                                                       "p_request_hash": request_hash})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if replay is not None:
        if not isinstance(replay, dict):
            raise HTTPException(status_code=503, detail="Desk service unavailable", headers=_NO_STORE_HEADERS)
        return _json_response(replay, status_code=200)

    # Only the latest session can be rebuilt: carried-forward proposals are re-dated to each new run,
    # so an older session's proposal set (and its decisions) cannot be reconstructed from live rows.
    meta, call_rows = _load_call_snapshot_rows(repo, workspace_id, None)
    snap_as_of = date.fromisoformat(str(meta.get("as_of"))[:10]) if meta.get("as_of") else None
    if snap_as_of is None or meta.get("run_id") is None or meta.get("policy_id") is None:
        raise _memo_conflict("No call snapshot available to anchor the memo.", "no_call_snapshot")
    as_of = body.as_of or snap_as_of
    if snap_as_of != as_of:
        raise _memo_conflict(
            "Only the latest session's memo can be drafted; an earlier session cannot be rebuilt from current "
            "workspace state.",
            "historical_session_unverifiable",
        )
    # desk_publish_memo never replaces a memo someone worked on: answer that before the slow rebuild.
    kept = next((m for m in _page_all(repo, "memos", workspace_id, filters={"as_of": as_of}, max_pages=2)
                 if m.get("status") in {"submitted", "approved"}
                 or (m.get("status") in {"draft", "rejected"} and m.get("source_kind") == "maker_edit")), None)
    if kept is not None:
        return _json_response({"workspace_id": str(workspace_id), "memo_id": str(kept["id"]), "memo": kept,
                               "revision_id": None, "created": False, "skipped": True, "replayed": True,
                               "skip_reason": "existing_demo_memo_protected"}, status_code=200)
    _check_memo_policy_cutoff(repo, workspace_id, meta["policy_id"], as_of)

    # The session's proposal set = active rows of the snapshot's run (a refresh re-dates every payload
    # row to its run; superseded revisions keep their old run). Its size must match what the refresh
    # (or the demo clone) recorded, otherwise the set cannot be proven complete.
    run_rows = [
        p for p in _page_all(repo, "proposals", workspace_id, filters={"run_id": meta["run_id"]},
                             max_pages=_MAX_MEMO_PROPOSAL_PAGES)
        if str(p.get("status") or "") != "superseded"
    ]
    # Completeness is checked on everything the run holds (a refresh writes only session rows; a demo
    # clone copies every active system row, some with older dates). The memo covers the session's rows.
    expected = _expected_proposal_count(repo, workspace_id, meta["run_id"])
    if expected is None:
        raise _memo_conflict("The run's proposal refresh record was not found; the proposal set cannot be "
                             "verified.", "proposal_completeness_unverifiable")
    proposals = [p for p in run_rows if str(p.get("as_of") or "")[:10] == as_of.isoformat()]
    # Both the run's whole set and the session's own rows must match the record: a row of another
    # date can never stand in for a missing session proposal.
    if len(run_rows) != expected[0] or len(proposals) != expected[1]:
        raise _memo_conflict("The proposal set is incomplete for the snapshot's run.", "proposal_set_incomplete")
    decisions = _page_all(
        repo, "decisions", workspace_id, filters=None, max_pages=_MAX_MEMO_DECISION_PAGES,
        # newest first: once a page reaches decisions older than the memo date, stop reading
        # Sessions are Vietnam business days: 00:00-07:00 ICT decisions carry the previous UTC date.
        stop=lambda row: _decision_vn_date(row) < as_of,
    )
    # A run published while we read (EOD re-dates carried-over proposals in the same transaction as the
    # new snapshot) would leave a partial proposal set: re-check the session before building anything.
    after = _latest_call_meta(repo, workspace_id)
    if after.get("status") != "ready" or any(
        str(after.get(k)) != str(meta.get(k)) for k in ("as_of", "run_id", "policy_id", "snapshot_id")
    ):
        raise _memo_conflict("The session changed while the memo inputs were read; retry.", "session_changed")
    # desk_read_calls selects by policy and date only: the snapshot must also belong to the workspace's
    # current run, of the same session, or a run that only refreshed proposals would be missed.
    _require_current_run(repo, workspace_id, meta)
    events, lists = _load_memo_feeds()
    # Previous-session comparisons (G6 / 6.5): the previous weekday's call snapshot, and the previous
    # session's proposal set from the immutable snapshot stored when that session was published (live
    # rows are re-dated to each new run, so they cannot be used). Absent or unverifiable -> no comparison.
    prev_call_rows, prev_call_rows_as_of = _load_prev_call_rows(
        repo, workspace_id, as_of, meta["policy_id"], meta.get("ltv_basis"))
    prev_proposals, prev_proposals_as_of = read_prev_proposal_snapshot(repo, workspace_id, as_of)
    has_prev = prev_call_rows is not None or prev_proposals is not None
    retriever = _memo_retriever()

    def _context(with_prev: bool) -> Any:
        return build_memo_context(
            as_of,
            proposals=proposals,
            decisions=decisions,
            prev_proposals=prev_proposals if with_prev else None,
            prev_proposals_as_of=prev_proposals_as_of if with_prev else None,
            call_rows=call_rows,
            call_rows_as_of=as_of,
            prev_call_rows=prev_call_rows if with_prev else None,
            prev_call_rows_as_of=prev_call_rows_as_of if with_prev else None,
            disclosures=events,
            official_lists=lists,
            retriever=retriever,
        )

    try:
        try:
            ctx = _context(has_prev)
        except ValueError:
            if not has_prev:
                raise
            ctx = _context(False)  # an unusable previous snapshot never blocks the session's memo
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"message": "Memo inputs failed validation.",
                                                       "code": "memo_inputs_invalid"},
                            headers=_NO_STORE_HEADERS) from exc  # never echo the message: it may name an id
    result = generate_daily_memo(ctx, use_llm=body.use_llm)
    if isinstance(result, InsufficientRegulatoryEvidence):
        raise HTTPException(status_code=422, detail={
            "message": result.message,
            "code": result.reason,
            "citation_errors": result.citation_errors,
            "rejected_numbers": result.rejected_numbers,
            "missing_sections": result.missing_sections,
        }, headers=_NO_STORE_HEADERS)

    payload = memo_publish_payload(
        result,
        run_id=meta["run_id"],
        policy_id=meta["policy_id"],
        actor_role=actor.role,
        actor_id=actor.user_id,
        idempotency_key=idem_uuid,
    )
    try:
        # Atomic: the SQL re-checks the workspace's current snapshot under the workspace row lock.
        published = repo.rpc("desk_publish_memo_requested", {"p_workspace_id": workspace_id, "p_payload": payload,
                                                             "p_expected_snapshot_id": meta["snapshot_id"],
                                                             "p_request_hash": request_hash})
    except DeskRepositoryError as exc:
        _raise_http(map_repository_error(exc))
    if not isinstance(published, dict):
        raise HTTPException(status_code=503, detail="Desk service unavailable", headers=_NO_STORE_HEADERS)
    status_code = 200 if published.get("replayed") else 201
    return _json_response(published, status_code=status_code)


@desk_router.post("/workspaces/{workspace_id}/memos/{memo_id}/edit")
def edit_memo(
    request: Request,
    workspace_id: UUID,
    memo_id: UUID,
    body: EditMemoRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    """Maker edit: the fixed five sections, re-validated against the memo's stored grounding."""
    from risk.desk.contracts import MemoCitation, MemoGuardMeta, MemoSection
    from risk.desk.memo import (
        FIXED_MEMO_SECTION_IDS,
        FIXED_MEMO_SECTION_TITLES,
        _scrub_diagnostics,
        _strip_valid_citation_markers,
        arrange_notes,
        bound_measure_values_from_sections,
        figure_statement_changes,
        refused_notes,
        validate_memo_output,
    )

    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    if actor.role != "maker":
        raise HTTPException(status_code=403, detail="Editing a memo requires the maker role.",
                            headers=_NO_STORE_HEADERS)
    memo = _load_memo_or_404(repo, workspace_id, memo_id)

    ids = [s.id.strip() for s in body.sections]
    if ids != list(FIXED_MEMO_SECTION_IDS):
        raise HTTPException(status_code=422, detail={
            "message": "Edits must contain exactly the five fixed memo sections, in order.",
            "expected_section_ids": list(FIXED_MEMO_SECTION_IDS),
        }, headers=_NO_STORE_HEADERS)
    if any(not (s.body or "").strip() for s in body.sections):
        raise HTTPException(status_code=422, detail="Memo sections must contain non-empty prose.",
                            headers=_NO_STORE_HEADERS)
    sections = [
        MemoSection(id=s.id.strip(), title=FIXED_MEMO_SECTION_TITLES[s.id.strip()], body=s.body.strip())
        for s in body.sections
    ]
    citations = [MemoCitation.model_validate(c) for c in (memo.get("citations") or [])]
    # Every human text field is stored and served back: check all of them against the memo's own
    # accounts. Verified [n] markers are not identifiers; the note is free text and checked as is.
    account_ids = _memo_account_ids(repo, workspace_id, memo)
    _reject_account_ids_in_text(
        [*(_strip_valid_citation_markers(s.body, citations) for s in sections), body.edit_note], account_ids
    )

    # Figures stay bound to the measure (and exchange) the guarded stored memo stated them for,
    # whatever the phrasing (strict clause check).
    # Bindings come from the immutable revision 1 (the guarded generated memo), never from a later
    # edit: an earlier edit that dropped a figure must not lose its true value for later edits.
    base_revs = _page_all(repo, "memo_revisions", workspace_id, filters={"memo_id": memo_id, "revision": 1},
                          max_pages=1)
    if len(base_revs) != 1:
        raise _memo_conflict("The memo's generated revision is unavailable; edits cannot be verified.",
                             "memo_baseline_unavailable")
    # Figures are system-generated: a statement carrying a figure must stay exactly as the guarded
    # generated revision states it (it may be removed or moved, never rewritten); makers edit prose.
    # Free text becomes a labelled comment below them, so the maker does not need to know the format.
    baseline = base_revs[0].get("sections") or []
    sections = arrange_notes(sections, baseline)
    changed = figure_statement_changes(sections, baseline)
    if changed:
        refused = [{k: v if _scrub_diagnostics([v], account_ids) else "(an account number)" for k, v in r.items()}
                   for r in refused_notes(sections, baseline)]
        first = refused[0]
        text = first["text"] if len(first["text"]) <= 120 else first["text"][:117].rstrip() + "..."
        more = f" {len(refused) - 1} more line(s) have the same kind of problem." if len(refused) > 1 else ""
        raise HTTPException(status_code=422, detail={
            "message": f"Not saved because of “{first['word']}” in “{text}”. {first['rule']}: those come only from "
                       f"the data. Take it out and save again. Lines the system wrote can be removed or moved, "
                       f"not changed.{more}",
            "changed_figure_statements": changed,
            "refused_comments": refused,
        }, headers=_NO_STORE_HEADERS)
    stored_bindings = bound_measure_values_from_sections(base_revs[0].get("sections") or [], citations)
    # Human maker edits: numeric and citation checks apply, but the uncited prohibition/obligation rule is
    # for LLM drafts only (a desk user's own commentary such as "khách hàng phải bổ sung ký quỹ" is allowed).
    validation = validate_memo_output(sections, memo.get("allowed_numbers") or [], citations,
                                      bound_values=stored_bindings, strict_bindings=True,
                                      prohibition_rule=False)
    if not validation.passed:
        raise HTTPException(status_code=422, detail={
            "message": "Edited memo is not grounded in the memo's facts and citations.",
            "rejected_numbers": _scrub_diagnostics(validation.rejected_numbers, account_ids),
            "citation_errors": _scrub_diagnostics(validation.citation_errors, account_ids),
            "missing_sections": validation.missing_sections,
        }, headers=_NO_STORE_HEADERS)
    prev_meta = memo.get("guard_meta") if isinstance(memo.get("guard_meta"), dict) else {}
    guard_meta = MemoGuardMeta(source="maker_edit", guard_passed=True, repaired=False,
                               mode_used=str(prev_meta.get("mode_used") or "bm25"))

    cmd = TransitionCommand(
        kind=TransitionKind.EDIT_MEMO,
        entity_id=memo_id,
        expected_revision=body.expected_revision,
        idempotency_key=idem_uuid,
        payload={
            "sections": [s.model_dump(mode="json") for s in sections],
            "guard_meta": guard_meta.model_dump(mode="json"),
            "edit_note": body.edit_note,
        },
    )
    try:
        result = DeskWorkflow(repo).memo_transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)
    return _json_response(result.entity, status_code=200)


@desk_router.post("/workspaces/{workspace_id}/memos/{memo_id}/submit")
def submit_memo(
    request: Request,
    workspace_id: UUID,
    memo_id: UUID,
    body: SubmitMemoRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    cmd = TransitionCommand(
        kind=TransitionKind.SUBMIT_MEMO,
        entity_id=memo_id,
        expected_revision=body.expected_revision,
        idempotency_key=idem_uuid,
        payload={},
    )
    try:
        result = DeskWorkflow(repo).memo_transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)
    return _json_response(result.entity, status_code=200)


@desk_router.post("/workspaces/{workspace_id}/memos/{memo_id}/review")
def review_memo(
    request: Request,
    workspace_id: UUID,
    memo_id: UUID,
    body: ReviewMemoRequest,
    authorization: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    repo, actor, idem_uuid = _require_mutation_context(request, workspace_id, authorization, idempotency_key)
    if actor.role != "checker":
        # Role first (API contract: 403), before any read done only for the review.
        raise HTTPException(status_code=403, detail="Reviewing a memo requires the checker role.",
                            headers=_NO_STORE_HEADERS)
    if body.reason:
        memo = _load_memo_or_404(repo, workspace_id, memo_id)
        _reject_account_ids_in_text([body.reason], _memo_account_ids(repo, workspace_id, memo))
    cmd = TransitionCommand(
        kind=TransitionKind.REVIEW_MEMO,
        entity_id=memo_id,
        expected_revision=body.expected_revision,
        idempotency_key=idem_uuid,
        payload={"action": body.action, "reason": body.reason},
    )
    try:
        result = DeskWorkflow(repo).memo_transition(actor, cmd)
    except DeskWorkflowError as exc:
        _raise_http(exc)
    return _json_response(result.entity, status_code=200)
