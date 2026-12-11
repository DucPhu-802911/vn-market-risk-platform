"""Keep-alive must stay inside free tiers: Render instance-hours, no LLM calls, no Databricks compute.

Keep-alive is performed by a Supabase pg_cron job documented in ops/KEEPALIVE.md (replacing the removed
GitHub Actions keepalive.yml workflow and Cloudflare watchdog).
"""
from __future__ import annotations

import inspect
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

KEEPALIVE_DOC = REPO_ROOT / "ops" / "KEEPALIVE.md"
LEGACY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "keepalive.yml"
LEGACY_WATCHDOG_DIR = REPO_ROOT / "ops" / "watchdog"
EXPECTED_JOB_NAME = "keep-vn-api-awake"
EXPECTED_HEALTH_URL = "https://vn-market-risk-api.onrender.com/api/health"
RENDER_FREE_HOURS_PER_MONTH = 750

_CRON_CALL_RE = re.compile(
    r"cron\.schedule\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)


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


def _extract_pg_cron_schedule(doc_text: str) -> tuple[str, str]:
    match = _CRON_CALL_RE.search(doc_text)
    assert match is not None, "Expected cron.schedule('<job>', '<5-field cron>', ...) in ops/KEEPALIVE.md"
    return match.group(1), match.group(2)


def test_legacy_keepalive_workflow_and_watchdog_are_removed() -> None:
    assert not LEGACY_WORKFLOW.exists(), ".github/workflows/keepalive.yml must be deleted"
    assert not LEGACY_WATCHDOG_DIR.exists(), "ops/watchdog must be deleted"
    assert KEEPALIVE_DOC.exists(), "ops/KEEPALIVE.md must document the Supabase pg_cron job"


def test_keepalive_stays_within_render_free_instance_hours() -> None:
    text = KEEPALIVE_DOC.read_text(encoding="utf-8")
    job_name, cron = _extract_pg_cron_schedule(text)
    assert job_name == EXPECTED_JOB_NAME
    parts = cron.split()
    assert len(parts) == 5, f"Expected standard 5-field cron, got: {cron!r}"
    minute, hour = parts[0], parts[1]
    assert minute.startswith("*/") and int(minute[2:]) <= 12, "gap must stay below Render's 15-min idle window"
    awake_hours = _expand_hours(hour)
    # 06:00-23:59 ICT == 23:00-16:59 UTC (18 clock hours)
    assert awake_hours == ({23} | set(range(0, 17))), f"expected 06:00-23:59 ICT (UTC 23,0-16), got {sorted(awake_hours)}"
    # Each pinged clock hour keeps the instance up ~1 h, plus up to 15 min of idle tail after the last ping.
    monthly = (len(awake_hours) + 0.25) * 31
    assert monthly <= RENDER_FREE_HOURS_PER_MONTH * 0.8, f"{monthly:.0f} h/month leaves too little free-tier headroom"


def test_keepalive_only_hits_health_endpoint() -> None:
    text = KEEPALIVE_DOC.read_text(encoding="utf-8")
    assert EXPECTED_JOB_NAME in text
    assert EXPECTED_HEALTH_URL in text
    assert "06:00" in text and "23:59" in text and "ICT" in text
    for forbidden in ("/api/ai/chat", "/api/stress-test", "jobs/run-now", "DATABRICKS_TOKEN", "GEMINI_API_KEY"):
        assert forbidden not in text


def test_health_endpoint_makes_no_external_calls() -> None:
    from api import main as api_main

    src = inspect.getsource(api_main.health)
    for forbidden in ("gemini_generate", "requests.", "httpx", "databricks", "spark"):
        assert forbidden not in src
