"""Decide whether rebuilt site artifacts differ *meaningfully* from the committed version.

`dashboard_bundle.json` carries a wall-clock `meta.generated_at`; comparing raw bytes would create a
no-op commit (and a Render redeploy) every single day. This script ignores volatile fields and
prints the paths whose substantive content changed, one per line. Exit code is always 0.

Usage (GitHub Actions):  CHANGED=$(python scripts/detect_artifact_changes.py)
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ARTIFACTS = [
    "hnx30_daily_prices.csv",  # advances only when ingestion/merge_eod.py appended verified live dates
    "web/public/data/dashboard_bundle.json",
    "docs/validation_report.md",
    "output_reports/briefs/latest_brief.html",
]
VOLATILE_META_KEYS = {"generated_at"}


def _committed_text(rel_path: str, ref: str = "HEAD") -> Optional[str]:
    proc = subprocess.run(
        ["git", "show", f"{ref}:{rel_path}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout if proc.returncode == 0 else None


def normalize_bundle(text: str) -> Any:
    """Drop wall-clock fields (build timestamp, measured step durations) that change on every run."""
    data = json.loads(text)
    meta = data.get("meta")
    if isinstance(meta, dict):
        for k in VOLATILE_META_KEYS:
            meta.pop(k, None)
    pipeline = data.get("pipeline")
    if isinstance(pipeline, dict):
        for run in pipeline.get("runs", []) or []:
            if isinstance(run, dict):
                run.pop("duration_s", None)
        if isinstance(pipeline.get("summary"), dict):
            pipeline["summary"].pop("avg_duration_s", None)
    return data


def is_meaningful_change(rel_path: str, old_text: Optional[str], new_text: str) -> bool:
    if old_text is None:
        return True
    if rel_path.endswith(".json"):
        try:
            return normalize_bundle(old_text) != normalize_bundle(new_text)
        except ValueError:
            return old_text != new_text
    return old_text.replace("\r\n", "\n") != new_text.replace("\r\n", "\n")


def changed_artifacts(paths: Sequence[str] = DEFAULT_ARTIFACTS, ref: str = "HEAD") -> List[str]:
    changed: List[str] = []
    for rel in paths:
        fp = REPO_ROOT / rel
        if not fp.exists():
            continue
        if is_meaningful_change(rel, _committed_text(rel, ref), fp.read_text(encoding="utf-8")):
            changed.append(rel)
    return changed


if __name__ == "__main__":
    for p in changed_artifacts(sys.argv[1:] or DEFAULT_ARTIFACTS):
        print(p)
