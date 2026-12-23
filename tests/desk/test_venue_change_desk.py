"""Desk runs over the HNX to HOSE move: one workspace published on 23, 24, 25, 28 and 29 Dec 2026."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
import uuid

import pandas as pd
import pytest

from risk.desk.calls import extract_held_price_observations
from risk.desk.memo import _summarize_official_lists
from risk.venues import point_in_time_rows, split_universe_intervals
from scripts.build_desk_state import _load_policy_snapshot_from_repo, build_desk_state
from tests.desk.test_pipeline import _InMemoryLifecycleRepo, _last_publish_run_payload, _make_minimal_market_inputs

SESSIONS = ["2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28", "2026-12-29"]
EXCHANGE = {"HBS": "HNX", "SHS": "HNX", "AAA": "HOSE", "BBB": "HOSE"}  # HBS is on the HNX list


def _inputs(day: str) -> dict[str, Any]:
    inputs = _make_minimal_market_inputs(date.fromisoformat(day))
    shs = inputs["ohlcv"].loc[inputs["ohlcv"]["ticker"] == "HBS"].assign(ticker="SHS")
    rows = pd.concat([inputs["ohlcv"], shs], ignore_index=True)
    rows.loc[(rows["ticker"] == "SHS") & (rows["date"] >= "2026-12-28"), ["open", "high", "low", "close", "adj_close"]] = 9.5
    inputs["ohlcv"] = point_in_time_rows(rows)
    uni = inputs["universe_history"]
    uni = pd.concat([uni, uni.loc[uni["ticker"] == "HBS"].assign(ticker="SHS")], ignore_index=True)
    inputs["universe_history"] = split_universe_intervals(uni)
    return inputs


@pytest.fixture(scope="module")
def runs() -> dict[str, dict[str, Any]]:
    repo, ws_id, out = _InMemoryLifecycleRepo(), uuid.uuid4(), {}
    repo.add_workspace(ws_id, "system")
    for day in SESSIONS:
        result = build_desk_state(
            date.fromisoformat(day), workspace_id=ws_id, repo=repo, inputs=_inputs(day),
            now=datetime.fromisoformat(f"{day}T11:00:00").replace(tzinfo=timezone.utc),
        )
        out[day] = {"result": result, "payload": _last_publish_run_payload(repo)}
    out["policy"] = _load_policy_snapshot_from_repo(repo, ws_id, uuid.UUID(repo.workspaces[str(ws_id)]["current_policy_id"]))
    return out


def test_every_session_publishes_every_name_on_its_venue(runs: dict[str, Any]) -> None:
    for day in SESSIONS:
        result, proposals = runs[day]["result"], runs[day]["payload"]["proposals"]
        assert (result["effective_as_of"], result["is_stale_session"]) == (day, False)
        venue = {**EXCHANGE, **({"HBS": "HOSE", "SHS": "HOSE"} if day >= "2026-12-28" else {})}
        assert {p["ticker"]: p["exchange"] for p in proposals} == venue, day
        assert result["counts"]["call_data_missing"] == 0


def test_only_the_suspended_names_say_so_and_only_on_those_days(runs: dict[str, Any]) -> None:
    for day in SESSIONS:
        marked = {
            p["ticker"]: r for p in runs[day]["payload"]["proposals"] for r in p["reasons"]
            if r.get("code") == "suspended_transfer"
        }
        assert set(marked) == ({"HBS", "SHS"} if day in ("2026-12-24", "2026-12-25") else set()), day
        for reason in marked.values():
            assert (reason["last_trade_date"], reason["resumes_on"]) == ("2026-12-23", "2026-12-28")


def test_hnx_bar_still_gives_zero_margin_after_the_move(runs: dict[str, Any]) -> None:
    for day in SESSIONS:
        ratio = {p["ticker"]: float(p["proposed_ratio_pct"]) for p in runs[day]["payload"]["proposals"]}
        assert ratio["HBS"] == 0 and ratio["SHS"] > 0, day


def test_policy_with_the_old_label_is_priced_at_the_newest_close(runs: dict[str, Any]) -> None:
    policy = runs["policy"]
    assert {i.ticker: i.exchange for i in policy.items}["SHS"] == "HNX"
    accounts = [{"account_id": "A1", "positions": [{"ticker": "SHS", "quantity": 100}]}]
    held = extract_held_price_observations(date(2026, 12, 28), accounts, _inputs("2026-12-28")["ohlcv"], policy)
    shs = next(r for r in held if r["ticker"] == "SHS")
    assert shs["exchange"] == "HOSE" and float(shs["close"]) == 9.5


def test_move_is_not_a_list_change_in_the_memo() -> None:
    lists = _inputs("2026-12-28")["lists"]
    for day, prev, venues in ((24, 23, ("HOSE", "HNX")), (28, 25, ("HOSE",)), (29, 28, ("HOSE",))):
        facts, _ = _summarize_official_lists(
            lists, date(2026, 12, day), 10, prev_day=date(2026, 12, prev), required_exchanges=venues
        )
        assert facts["newly_added_tickers"] == facts["newly_removed_tickers"] == [], day
        assert facts["official_ineligible_count"] == 2 and facts["delta_official_ineligible_count"] == 0, day
        assert facts["delta_unconfirmed_exchanges"] == [], day
