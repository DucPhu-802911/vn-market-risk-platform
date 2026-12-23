"""One holiday calendar decides every session date (audit H6)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest
import yaml

from ingestion.update_ohlcv_incremental import is_data_stale, last_completed_session_date
from risk import trading_calendar as tc
from risk.desk.contracts import latest_closed_session_vn
from risk.desk.memo import _previous_weekday

ROOT = Path(__file__).resolve().parent.parent
ICT = timezone(timedelta(hours=7))


@pytest.mark.parametrize(
    ("now", "session"),
    [
        (datetime(2027, 1, 1, 16, 0, tzinfo=ICT), date(2026, 12, 31)),   # New Year, after the cutoff
        (datetime(2027, 1, 4, 7, 30, tzinfo=ICT), date(2026, 12, 31)),   # Monday brief
        (datetime(2027, 1, 4, 16, 0, tzinfo=ICT), date(2027, 1, 4)),
        (datetime(2027, 2, 10, 20, 0, tzinfo=ICT), date(2027, 2, 3)),    # last day of the Lunar New Year break
    ],
)
def test_expected_session_skips_holidays(now: datetime, session: date) -> None:
    assert last_completed_session_date(clock=lambda: now) == session
    assert latest_closed_session_vn(now) == session
    assert is_data_stale(session, clock=lambda: now) is False
    assert is_data_stale(session - timedelta(days=1), clock=lambda: now) is True


def test_memo_compares_with_the_session_before_the_holiday() -> None:
    assert _previous_weekday(date(2027, 1, 4)) == date(2026, 12, 31)
    assert _previous_weekday(date(2026, 11, 25)) == date(2026, 11, 23)


def test_2026_calendar_equals_the_sessions_in_the_price_file() -> None:
    df = pd.read_csv(ROOT / "data" / "vn_market_ohlcv.csv.gz", usecols=["date", "ticker"])
    traded = set(df.loc[(df["ticker"] == "VNINDEX") & (df["date"] >= "2026-01-01"), "date"])
    days = [d.date() for d in pd.date_range("2026-01-01", min(max(traded), "2026-12-31"))]
    assert {d.isoformat() for d in days if tc.is_trading_day(d)} == {d for d in traded if d <= "2026-12-31"}


def test_warns_when_next_year_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tc.calendar_warning(date(2026, 12, 23)) is None
    monkeypatch.setattr(tc, "_calendar", lambda: {"closed": {}, "years": {2027}, "warn_from": "12-10"})
    assert tc.calendar_warning(date(2027, 12, 9)) is None
    assert "2028" in tc.calendar_warning(date(2027, 12, 10))
    assert "2028" in tc.calendar_warning(date(2028, 3, 1))


def test_late_run_keeps_the_day_it_was_planned_for() -> None:
    # The 20:17 ICT run of 31 Dec starts at 00:30 ICT on the holiday: still a working day's run.
    late = datetime(2026, 12, 31, 17, 30, tzinfo=timezone.utc)
    assert tc.scheduled_day_vn(late, "17 13 * * 1-5") == date(2026, 12, 31)
    assert tc.scheduled_day_vn(late) == date(2027, 1, 1)
    assert tc.scheduled_day_vn(datetime(2027, 1, 1, 6, 52, tzinfo=timezone.utc), "30 0 * * 1-5") == date(2027, 1, 1)


def test_market_workflows_stop_on_holidays() -> None:
    for name in ("daily_ingest", "daily_phase1_heavy", "morning_brief"):
        gate = yaml.safe_load((ROOT / f".github/workflows/{name}.yml").read_text(encoding="utf-8"))["jobs"]["gate"]
        assert gate["with"]["skip_holidays"] is True, name
        assert gate["permissions"]["contents"] == "read", name
    job = yaml.safe_load((ROOT / ".github/workflows/schedule_gate.yml").read_text(encoding="utf-8"))["jobs"]["gate"]
    assert "steps.calendar.outputs.trading_day != 'false'" in job["outputs"]["run"]


def test_cli_writes_the_gate_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(tc, "scheduled_day_vn", lambda *_: date(2027, 1, 1))
    assert tc.main([]) == 0
    assert out.read_text() == "trading_day=false\n"
    assert "::notice::2027-01-01 is not a trading day (New Year)" in capsys.readouterr().out


def test_gate_script_runs_without_the_project_dependencies(tmp_path: Path) -> None:
    # The gate job installs nothing, and `import risk` needs pandas.
    code = ("import runpy, sys; sys.modules['pandas'] = None; sys.modules['numpy'] = None; "
            "sys.argv = ['x', '--cron', '17 13 * * 1-5']; runpy.run_path('risk/trading_calendar.py', run_name='__main__')")
    env = dict(os.environ, GITHUB_OUTPUT=str(tmp_path / "out"))
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert "trading_day=" in (tmp_path / "out").read_text(), done.stderr
    step = (ROOT / ".github/workflows/schedule_gate.yml").read_text(encoding="utf-8")
    assert "python3 risk/trading_calendar.py" in step
