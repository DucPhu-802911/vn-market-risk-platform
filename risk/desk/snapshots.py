"""Previous-session proposal snapshots (``desk_proposal_snapshots``, 20261223 migration).

Carried-over proposal rows are re-dated to each new run when a run is published, so the previous
session's proposal set cannot be rebuilt from live rows afterwards. The publish transaction stores an
immutable copy of each run's effective proposal set; this module reads the latest one strictly before
a session date and verifies it. Anything missing, unreadable or inconsistent returns ``(None, None)``:
the memo then reports the comparison as unavailable instead of inventing numbers.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import UUID

PREV_PROPOSAL_SNAPSHOT_RPC = "desk_read_prev_proposal_snapshot"


def parse_prev_proposal_snapshot(
    res: Any, workspace_id: UUID | str, before: date,
) -> tuple[list[dict[str, Any]] | None, date | None]:
    """Verified ``(rows, session_date)`` of a ``desk_read_prev_proposal_snapshot`` response."""
    if not isinstance(res, Mapping):
        return None, None
    try:
        session = date.fromisoformat(str(res.get("session_date"))[:10])
    except (TypeError, ValueError):
        return None, None
    rows = res.get("rows")
    count = res.get("row_count")
    if (
        session >= before  # zero look-ahead: only a strictly earlier session may be compared
        or str(res.get("workspace_id")) != str(workspace_id)
        or not isinstance(rows, list)
        or not isinstance(count, int) or isinstance(count, bool)
        or len(rows) != count
        or not all(isinstance(r, Mapping) for r in rows)
    ):
        return None, None
    out = [dict(r) for r in rows]
    if any(str(r.get("as_of") or "")[:10] != session.isoformat()
           or str(r.get("workspace_id")) != str(workspace_id)
           or str(r.get("status") or "") == "superseded" for r in out):
        return None, None
    return out, session


def read_prev_proposal_snapshot(
    repo: Any, workspace_id: UUID, before: date,
) -> tuple[list[dict[str, Any]] | None, date | None]:
    """The latest stored proposal snapshot of a session strictly before ``before``, verified.

    Fail-closed: no repository, an RPC error (e.g. the migration is not applied yet), no snapshot or
    a malformed one all return ``(None, None)``.
    """
    if repo is None:
        return None, None
    try:
        res = repo.rpc(PREV_PROPOSAL_SNAPSHOT_RPC, {"p_workspace_id": workspace_id, "p_before": before.isoformat()})
    except Exception:  # noqa: BLE001 - an unreadable comparison is reported unavailable, never guessed
        return None, None
    return parse_prev_proposal_snapshot(res, workspace_id, before)
