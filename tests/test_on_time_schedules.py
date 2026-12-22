"""Supabase pg_cron starts the daily workflows on time; late GitHub schedules are only a backstop."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
SQL = (ROOT / "ops" / "vn_schedules.sql").read_text(encoding="utf-8")
JOBS = re.findall(r"cron\.schedule\('([^']+)', '([^']+)', \$\$SELECT ops\.dispatch_vn_workflow\('([^']+)'\)\$\$\)", SQL)
GATED = {
    "morning_brief.yml": "build-morning-brief",
    "daily_phase1_heavy.yml": "phase1-heavy-ingest",
    "desk_sandbox_reset.yml": "reset-demo-sandbox",
}


def _load(name: str) -> dict:
    wf = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    wf["on"] = wf.get("on") or wf.get(True)  # YAML 1.1 reads the key `on` as True
    return wf


def _bash() -> str | None:
    # On Windows plain "bash" may be the WSL launcher; use Git Bash there.
    git_bash = Path("C:/Program Files/Git/bin/bash.exe")
    return str(git_bash) if git_bash.exists() else (None if os.name == "nt" else shutil.which("bash"))


def test_pg_cron_times_equal_the_backstop_schedules() -> None:
    by_file: dict[str, set[str]] = {}
    for _, cron, name in JOBS:
        by_file.setdefault(name, set()).add(cron)
    assert set(by_file) == set(GATED) | {"daily_ingest.yml", "desk_refresh.yml"}
    for name, crons in by_file.items():
        assert crons == {e["cron"] for e in _load(name)["on"]["schedule"]}, name
        allowed = SQL.split("NOT IN (", 1)[1].split(")", 1)[0]
        assert f"'{name}'" in allowed, name


def test_dispatched_runs_are_recognisable() -> None:
    assert '"source": "pg_cron"' in SQL
    for name in {j[2] for j in JOBS}:
        wf = _load(name)
        assert "source" in wf["on"]["workflow_dispatch"]["inputs"], name
        assert "[pg_cron]" in wf["run-name"], name


def test_gate_guards_the_first_job() -> None:
    for name, job in GATED.items():
        jobs = _load(name)["jobs"]
        assert jobs["gate"]["uses"] == "./.github/workflows/schedule_gate.yml", name
        assert jobs[job]["needs"] == "gate", name
        assert "needs.gate.outputs.run == 'true'" in jobs[job]["if"], name


def test_on_time_ingest_does_not_burn_databricks_quota_on_unchanged_data() -> None:
    steps = _load("daily_ingest.yml")["jobs"]["eod-ingest"]["steps"]
    cond = next(s["if"] for s in steps if "Databricks" in s.get("name", ""))
    assert "github.event.inputs.source != 'pg_cron'" in cond


def test_queued_publishing_runs_start_from_the_newest_commit() -> None:
    # Two queued ingests once conflicted: the second had checked out the commit from before the first one's push.
    for name, job in [("daily_ingest.yml", "eod-ingest"), ("daily_phase1_heavy.yml", "phase1-heavy-ingest"),
                      ("morning_brief.yml", "build-morning-brief")]:
        checkout = next(s for s in _load(name)["jobs"][job]["steps"] if "checkout" in s.get("uses", ""))
        assert checkout["with"]["ref"] == "${{ github.ref }}", name


@pytest.mark.skipif(_bash() is None, reason="needs bash")
@pytest.mark.parametrize(
    ("event", "gh", "expected"),
    [
        ("workflow_dispatch", "echo 5", "true"),   # the on-time run itself is never blocked
        ("schedule", "echo 1", "false"),           # covered today
        ("schedule", "echo 0", "true"),            # on-time run missing: backstop works
        ("schedule", "exit 1", "true"),            # lookup failed: fail open
    ],
)
def test_gate_decision(tmp_path: Path, event: str, gh: str, expected: str) -> None:
    step = _load("schedule_gate.yml")["jobs"]["gate"]["steps"][0]
    script = tmp_path / "gate.sh"
    script.write_text(f"set -e\ngh() ( {gh} )\n" + step["run"], encoding="utf-8", newline="\n")
    out = tmp_path / "out.txt"
    env = dict(os.environ, EVENT=event, REPO="o/r", GITHUB_OUTPUT=out.as_posix(),
               WORKFLOW_REF="o/r/.github/workflows/morning_brief.yml@refs/heads/main")
    done = subprocess.run([_bash(), script.as_posix()], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert out.read_text().strip() == f"run={expected}"
