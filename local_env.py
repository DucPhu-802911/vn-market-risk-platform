"""Zero-dependency local `.env` loader (stdlib only, no import-time side effects).

`load_local_env()` reads ``KEY=VALUE`` lines from the repo-root ``.env`` (gitignored) and applies them with
``os.environ.setdefault`` — real environment variables (CI secrets, Render env, shell exports) always win.
Missing file -> silent no-op, so Databricks / Render / CI behave exactly as before.

Values are never logged; the function only returns the *names* of keys it set.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional, Union

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_ENV_PATH = REPO_ROOT / ".env"


def _parse_line(line: str) -> Optional[tuple]:
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        return None
    if s.startswith("export "):
        s = s[len("export "):].lstrip()
    key, value = s.split("=", 1)
    key = key.strip()
    if not key or not (key.replace("_", "").isalnum()) or key[0].isdigit():
        return None
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1]
    elif " #" in value:  # unquoted trailing comment
        value = value.split(" #", 1)[0].rstrip()
    return key, value


def load_local_env(path: Union[str, Path, None] = None, override: bool = False) -> List[str]:
    """Load ``.env`` into ``os.environ`` (setdefault semantics unless ``override``). Returns keys applied."""
    env_path = Path(path) if path else DEFAULT_ENV_PATH
    try:
        text = env_path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, IsADirectoryError, PermissionError, OSError):
        return []
    applied: List[str] = []
    for line in text.splitlines():
        parsed = _parse_line(line)
        if not parsed:
            continue
        key, value = parsed
        if not value:
            continue  # empty placeholder must not shadow a later real export
        if override or key not in os.environ or not os.environ.get(key, "").strip():
            os.environ[key] = value
            applied.append(key)
    return applied
