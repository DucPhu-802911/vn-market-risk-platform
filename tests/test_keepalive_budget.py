"""Keep-alive must stay inside free tiers: Render instance-hours, no LLM calls, no Databricks compute."""
from __future__ import annotations

import inspect
from pathlib import Path
import sys

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "keepalive.yml"
RENDER_FREE_HOURS_PER_MONTH = 750


def _expand_hours(field: str) -> set[int]:
    hours: set[int] = set()
    for part in field.split(","):
        if part == "*":
            return set(range(24))
        if "-" in part:
            lo, hi = part.split("-")
            hours.update(range(int(lo), int(hi) + 1))
        else:
            hours.add(int(part))
    return hours


def test_keepalive_stays_within_render_free_instance_hours() -> None:
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = wf.get("on") or wf.get(True)  # PyYAML parses the bare `on:` key as boolean True
    crons = [c["cron"] for c in triggers["schedule"]]
    awake_hours: set[int] = set()
    for cron in crons:
        minute, hour = cron.split()[:2]
        assert minute.startswith("*/") and int(minute[2:]) <= 12, "gap must stay below Render's 15-min idle window"
        awake_hours |= _expand_hours(hour)
    # Each pinged clock hour keeps the instance up ~1 h, plus up to 15 min of idle tail after the last ping.
    monthly = (len(awake_hours) + 0.25) * 31
    assert monthly <= RENDER_FREE_HOURS_PER_MONTH * 0.8, f"{monthly:.0f} h/month leaves too little free-tier headroom"


def test_keepalive_only_hits_health_endpoint() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "/api/health" in text
    for forbidden in ("/api/ai/chat", "/api/stress-test", "jobs/run-now", "DATABRICKS_TOKEN", "GEMINI_API_KEY"):
        assert forbidden not in text


def test_health_endpoint_makes_no_external_calls() -> None:
    from api import main as api_main

    src = inspect.getsource(api_main.health)
    for forbidden in ("gemini_generate", "requests.", "httpx", "databricks", "spark"):
        assert forbidden not in src
