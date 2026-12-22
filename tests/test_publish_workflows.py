"""Guard the scheduled publish steps against the 'cannot pull with rebase: You have unstaged changes' failure.

Every publishing workflow stages only a subset of the files its pipeline rewrites (e.g. the HOSE daily sync
rewrites data/margin_lists_audit.json with wall-clock-only changes that detect_artifact_changes.py rightly does
not publish). Unless the remaining working-tree edits are dropped before `git pull --rebase`, the step fails
and nothing is published (daily_ingest.yml failed every run 2026-12-15..2026-12-18 this way).
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _publish_scripts():
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        doc = yaml.safe_load(wf.read_text(encoding="utf-8"))
        for job_name, job in (doc.get("jobs") or {}).items():
            for step in job.get("steps") or []:
                run = step.get("run") or ""
                if "git pull --rebase" in run:
                    yield pytest.param(run, id=f"{wf.name}:{job_name}:{step.get('name', '?')}")


PUBLISH_SCRIPTS = list(_publish_scripts())


def test_publish_steps_found():
    assert len(PUBLISH_SCRIPTS) >= 4


@pytest.mark.parametrize("run", PUBLISH_SCRIPTS)
def test_working_tree_is_cleaned_after_commit_before_rebase(run: str):
    lines = [ln.strip() for ln in run.splitlines()]
    commit = next(i for i, ln in enumerate(lines) if ln.startswith("git commit"))
    pull = next(i for i, ln in enumerate(lines) if ln.startswith("git pull --rebase"))
    cleanup = [i for i, ln in enumerate(lines) if ln in ("git checkout -- .", "git stash --include-untracked", "git reset --hard HEAD")]
    assert any(commit < i < pull for i in cleanup), "unstaged leftovers would make `git pull --rebase` refuse"


def test_supabase_sync_does_not_depend_on_databricks() -> None:
    """Databricks Free Edition refused runs for a week and the Supabase tables silently stood still."""
    text = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "daily_ingest.yml").read_text(encoding="utf-8")
    sync, databricks = text.index("- name: Sync scorecard & alerts to Supabase"), text.index("- name: Trigger Databricks Medallion job")
    step = text[sync:databricks]
    assert text.index("- name: Commit refreshed artifacts") < sync < databricks
    assert "SUPABASE_SERVICE_ROLE_KEY: ${{ secrets.SUPABASE_SERVICE_ROLE_KEY }}" in step
    assert "steps.publish.outputs.published" not in step  # also without new data, so a failed sync is repaired
    assert "continue-on-error" not in step
