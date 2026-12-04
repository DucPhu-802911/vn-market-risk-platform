"""Tests for the static Morning Brief archive (GitHub Pages) and graceful SMTP delivery."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Dict, List

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from brief import build_brief  # noqa: E402
from brief.build_brief import ARCHIVE_MANIFEST, send_brief_email, write_brief_archive  # noqa: E402


def _brief(date: str, chg: float = 0.5, headline: str | None = None) -> Dict[str, Any]:
    return {
        "date": date,
        "status": "FRESH",
        "headline": headline or f"HNX-Index {chg:+.2f}% | Breadth 10/15 | 2 Risk Alerts",
        "indices_summary": [{"code": "HNXINDEX", "close": 250.12, "change_pct": chg}],
        "breadth": {"advances": 10, "declines": 15},
        "risk_alerts": [{"ticker": "AAA"}, {"ticker": "BBB"}],
        "guarded_summary": {"text": "Plain summary.", "guard_passed": True},
        "html": f"<html><head></head><body class='b'><h1>Brief {date}</h1></body></html>",
    }


def test_archive_writes_dated_pages_index_and_latest(tmp_path: Path) -> None:
    briefs = [_brief("2026-12-04", 0.37), _brief("2026-12-03", -0.23)]
    info = write_brief_archive(briefs, tmp_path)
    assert info == {"dir": str(tmp_path), "pages": 2, "latest": "2026-12-04"}
    for d in ("2026-12-04", "2026-12-03"):
        page = (tmp_path / f"{d}.html").read_text(encoding="utf-8")
        assert 'href="index.html"' in page and f"Brief {d}" in page
        assert page.index("<body class='b'>") < page.index('href="index.html"')
    latest = (tmp_path / "latest_brief.html").read_text(encoding="utf-8")
    assert "Brief 2026-12-04" in latest and "index.html" not in latest  # clean copy (e-mail / Render)
    index = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert index.index("2026-12-04.html") < index.index("2026-12-03.html")  # newest first
    assert "+0.37%" in index and "-0.23%" in index and 'class="num pos"' in index and 'class="num neg"' in index
    assert "tabular-nums" in index


def test_archive_is_incremental_idempotent_and_prunes(tmp_path: Path) -> None:
    write_brief_archive([_brief("2026-12-01")], tmp_path)
    write_brief_archive([_brief("2026-12-02")], tmp_path)
    entries = json.loads((tmp_path / ARCHIVE_MANIFEST).read_text(encoding="utf-8"))["entries"]
    assert [e["date"] for e in entries] == ["2026-12-02", "2026-12-01"]

    snapshot = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    write_brief_archive([_brief("2026-12-02")], tmp_path)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == snapshot  # idempotent

    (tmp_path / "2026-12-01.html").unlink()
    info = write_brief_archive([], tmp_path)
    assert info["pages"] == 1 and "2026-12-01" not in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_backfilled_older_brief_does_not_replace_latest(tmp_path: Path) -> None:
    write_brief_archive([_brief("2026-12-04")], tmp_path)
    write_brief_archive([_brief("2026-11-28")], tmp_path)
    assert "Brief 2026-12-04" in (tmp_path / "latest_brief.html").read_text(encoding="utf-8")


def test_archive_index_escapes_headline_html(tmp_path: Path) -> None:
    write_brief_archive([_brief("2026-12-04", headline="<script>alert(1)</script>")], tmp_path)
    index = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in index and "&lt;script&gt;" in index


def test_corrupt_manifest_is_rebuilt(tmp_path: Path) -> None:
    (tmp_path / ARCHIVE_MANIFEST).write_text("{not json", encoding="utf-8")
    assert write_brief_archive([_brief("2026-12-04")], tmp_path)["pages"] == 1


# ---------------------------------------------------------------------------
# SMTP delivery
# ---------------------------------------------------------------------------
SMTP_ENV = {
    "SMTP_HOST": "smtp.example.test",
    "SMTP_PORT": "",
    "SMTP_USER": "bot@example.test",
    "SMTP_PASS": "pw",
    "BRIEF_RECIPIENTS": "a@example.test, b@example.test",
}


def test_email_skips_gracefully_without_secrets() -> None:
    assert send_brief_email(_brief("2026-12-04"), env={}) == "skipped_no_smtp_config"
    assert send_brief_email(_brief("2026-12-04"), env={**SMTP_ENV, "SMTP_PASS": " "}) == "skipped_no_smtp_config"
    assert send_brief_email(_brief("2026-12-04"), env=SMTP_ENV, dry_run=True) == "dry_run"


def test_email_sends_html_and_text(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[Any] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int) -> None:
            calls.append(("connect", host, port))

        def __enter__(self) -> "FakeSMTP":
            return self

        def __exit__(self, *exc: Any) -> None:
            calls.append(("quit",))

        def starttls(self) -> None:
            calls.append(("starttls",))

        def login(self, user: str, pw: str) -> None:
            calls.append(("login", user))

        def send_message(self, msg: Any) -> None:
            calls.append(("send", msg["To"], msg["Subject"], msg.is_multipart()))

    monkeypatch.setattr(build_brief.smtplib, "SMTP", FakeSMTP)
    assert send_brief_email(_brief("2026-12-04"), env=SMTP_ENV) == "sent"
    assert calls[0] == ("connect", "smtp.example.test", 587)
    assert ("starttls",) in calls and ("login", "bot@example.test") in calls
    send = next(c for c in calls if c[0] == "send")
    assert send[1] == "a@example.test, b@example.test" and "2026-12-04" in send[2] and send[3]


# ---------------------------------------------------------------------------
# CLI + workflow wiring
# ---------------------------------------------------------------------------
def test_cli_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "latest.html"
    arch = tmp_path / "archive"
    code = build_brief.main(
        ["--dry-run", "--output", str(out), "--archive-dir", str(arch), "--archive-days", "3", "--email"]
    )
    assert code == 0 and not out.exists() and not arch.exists()
    log = capsys.readouterr().out
    assert "would write 6 archive files" in log and "e-mail: dry_run" in log


def test_cli_builds_archive_from_real_csv(tmp_path: Path) -> None:
    arch = tmp_path / "archive"
    code = build_brief.main(
        ["--output", str(tmp_path / "latest.html"), "--archive-dir", str(arch), "--archive-days", "3"]
    )
    assert code == 0
    dated = sorted(p.name for p in arch.glob("20*.html"))
    assert len(dated) == 3 and (arch / "index.html").exists()
    assert (arch / "latest_brief.html").read_bytes() == (tmp_path / "latest.html").read_bytes()


def test_morning_brief_workflow_publishes_pages() -> None:
    wf = yaml.safe_load((REPO_ROOT / ".github/workflows/morning_brief.yml").read_text(encoding="utf-8"))
    build_runs = "\n".join(s.get("run", "") for s in wf["jobs"]["build-morning-brief"]["steps"])
    assert "brief/build_brief.py" in build_runs and "--archive-dir" in build_runs and "--dry-run" in build_runs
    uses = [s.get("uses", "") for s in wf["jobs"]["build-morning-brief"]["steps"]]
    assert any(u.startswith("actions/upload-pages-artifact@") for u in uses)
    deploy = wf["jobs"]["deploy-pages"]
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}
    assert deploy["environment"]["name"] == "github-pages"
    assert any(s.get("uses", "").startswith("actions/deploy-pages@") for s in deploy["steps"])
