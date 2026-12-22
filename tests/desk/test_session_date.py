"""An end-of-day run belongs to the last closed session, also when it starts after midnight ICT."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json

import pytest

from risk.desk.contracts import latest_closed_session_vn


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ("2026-12-22T13:17", date(2026, 12, 22)),  # the scheduled run, 20:17 ICT Tuesday
        ("2026-12-22T19:04", date(2026, 12, 22)),  # started late, 02:04 ICT Wednesday
        ("2026-12-23T07:59", date(2026, 12, 22)),  # 14:59 ICT: Wednesday's session is still open
        ("2026-12-23T08:00", date(2026, 12, 23)),  # 15:00 ICT: closed
        ("2026-12-25T18:00", date(2026, 12, 25)),  # Saturday 01:00 ICT
        ("2026-12-27T10:00", date(2026, 12, 25)),  # Sunday afternoon
        ("2026-12-27T20:00", date(2026, 12, 25)),  # Monday 03:00 ICT
    ],
)
def test_latest_closed_session(utc: str, expected: date) -> None:
    now = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
    assert latest_closed_session_vn(now) == expected


def test_daily_publish_defaults_to_the_closed_session(monkeypatch, capsys) -> None:
    import risk.desk.contracts as contracts
    from scripts import build_desk_state as script

    seen: list[date] = []
    monkeypatch.setattr(contracts, "latest_closed_session_vn", lambda now=None: date(2026, 12, 22))
    monkeypatch.setattr(script, "publish_daily_eod", lambda as_of, **kw: seen.append(as_of) or {"ok": True})
    assert script.main([]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True}
    assert script.main(["--as-of", "2026-12-18"]) == 0
    assert seen == [date(2026, 12, 22), date(2026, 12, 18)]


@pytest.mark.parametrize(
    ("source", "as_of", "recompute", "allowed"),
    [
        ("approved_batch", date(2026, 12, 22), False, True),  # live EOD run after midnight
        ("approved_batch", date(2026, 12, 21), False, False),  # a past session never sees a later approval
        ("approved_batch", date(2026, 12, 21), True, True),
        ("cloned_system", date(2026, 12, 22), False, False),
        ("bootstrap", date(2026, 12, 22), True, False),
    ],
)
def test_late_approval_only_drives_the_live_session(monkeypatch, source, as_of, recompute, allowed) -> None:
    import risk.desk.contracts as contracts
    from scripts.build_desk_state import _allow_post_session_approval

    monkeypatch.setattr(contracts, "latest_closed_session_vn", lambda now=None: date(2026, 12, 22))
    kind = contracts.PolicySourceKind(source)
    assert _allow_post_session_approval(kind, as_of, is_recompute=recompute) is allowed
