"""The AI counts the latest session's alerts, not a cut of all sessions (audit M4)."""
from __future__ import annotations

from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from api.main import build_chat_context  # noqa: E402
from rag.tools import ToolBox, alert_counts_by_session  # noqa: E402


def _alert(day: str, ticker: str, severity: str = "MEDIUM") -> dict:
    return {"date": day, "ticker": ticker, "alert_type": "VOLUME_SPIKE", "severity": severity, "title": f"{ticker} x"}


# As live on 2026-12-22: 7 in the latest session, with more severe ones the day before.
FEED = ([_alert("2026-12-22", f"A{i}", "HIGH" if i < 3 else "MEDIUM") for i in range(7)]
        + [_alert("2026-12-21", f"B{i}", "CRITICAL") for i in range(9)] + [_alert("2026-12-18", f"C{i}") for i in range(10)])
BUNDLE = {"meta": {"as_of_date": "2026-12-22"}, "alerts": FEED, "scorecard": []}


def _box(bundle: dict) -> ToolBox:
    return ToolBox(lambda: bundle, lambda: [], {}, None)


def test_chat_context_has_every_alert_of_the_latest_session() -> None:
    ctx = build_chat_context(BUNDLE, None)
    latest = ctx["latest_session_alerts"]
    assert (latest["session"], latest["count"], len(latest["alerts"])) == ("2026-12-22", 7, 7)
    assert {a["date"] for a in latest["alerts"]} == {"2026-12-22"}
    assert ctx["alert_count_by_session"] == {"2026-12-22": 7, "2026-12-21": 9, "2026-12-18": 10}


def test_alert_tool_reports_the_latest_session_and_never_cuts_it() -> None:
    out = _box(BUNDLE).get_alerts(limit=2)
    assert out["latest_session_count"] == 7 and len(out["alerts"]) == 7
    assert _box(BUNDLE).get_alerts(severity="high")["latest_session_count"] == 3
    assert _box(BUNDLE).get_alerts(ticker="b1")["latest_session_count"] == 0


def test_quiet_latest_session_counts_zero() -> None:
    quiet = {**BUNDLE, "meta": {"as_of_date": "2026-12-23"}}
    assert build_chat_context(quiet, None)["latest_session_alerts"]["count"] == 0
    assert _box(quiet).get_alerts()["latest_session"] == "2026-12-23"


def test_a_full_feed_does_not_report_its_cut_oldest_session() -> None:
    assert alert_counts_by_session(FEED, "2026-12-22", 26) == {"2026-12-22": 7, "2026-12-21": 9}
    assert "2026-12-18" in alert_counts_by_session(FEED, "2026-12-22", None)
