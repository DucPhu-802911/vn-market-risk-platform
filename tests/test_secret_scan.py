"""Tests for scripts/secret_scan.py.

Every fake token below is assembled at runtime from fragments, so this file itself never contains a
literal that the scanner would flag (the full-repo scan must stay at 0 findings without allowlisting).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNER = REPO_ROOT / "scripts" / "secret_scan.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import secret_scan  # noqa: E402


def _j(*parts: str) -> str:
    return "".join(parts)


# Synthetic, never-valid values — one per detection category.
FAKES: Dict[str, str] = {
    "databricks-pat": _j("da", "pi", "0123456789abcdef0123456789abcdef"),
    "google-api-key": _j("AI", "za", "Sy", "FAKEfakeFAKEfakeFAKEfake_-12345"),
    "google-aq-key": _j("A", "Q", ".", "Ab8RN6", "FAKEfakeFAKEfake", "-_0123456789abcdefXYZ"),
    "github-token": _j("gh", "p_", "FAKEfakeFAKEfakeFAKEfake1234"),
    "sk-secret-key": _j("s", "k-", "proj-", "FAKEfakeFAKEfakeFAKEfake"),
    "supabase-secret-key": _j("sb_", "secret_", "FAKEfakeFAKEfake_0123456789"),
    "named-secret-value": _j("JWT_", "SECRET=", "aZ3kQ9pLm2Xv8Rt5Yw1Nb7Hc4Df6Gs0Jq"),
    "aws-access-key": _j("AK", "IA", "ABCDEFGHIJKLMNOP"),
    "private-key": _j("-----BEGIN ", "RSA ", "PRIVATE KEY", "-----"),
    "db-url-password": _j("postgres", "ql://", "app_user:", "S3cretPassw0rd", "@db.example.com:5432/app"),
    "databricks-host": _j("https://", "dbc-", "0a1b2c3d", "-4e5f", ".cloud.databricks.com"),
    "databricks-sharing-id": _j("aws:", "us-east-2:", "00000000-1111-2222-3333-444444444444"),
}
GITHUB_FINE_GRAINED = _j("github", "_pat_", "11FAKEFAKE0123456789_abcdefghijklmnop")


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCANNER), *args], cwd=REPO_ROOT,
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("rule", sorted(FAKES))
def test_detects_every_category(rule: str) -> None:
    text = f"line one\nCONFIG = \"{FAKES[rule]}\"\n"
    findings = secret_scan.scan_text("cfg.py", text)
    assert [f.rule for f in findings] == [rule]
    assert findings[0].line == 2


def test_aq_key_detected_and_masked_to_scheme_only(tmp_path: Path) -> None:
    """Google AI Studio / Vertex Express `AQ.` keys: flagged in code, .env-style and URL contexts; masked as AQ.****."""
    fake = FAKES["google-aq-key"]
    for text in (f"GEMINI_API_KEY={fake}", f"key = '{fake}'", f"https://x.googleapis.com/v1/m?key={fake}&a=1"):
        findings = secret_scan.scan_text("x", text)
        assert [f.rule for f in findings] == ["google-aq-key"], text
        assert findings[0].masked == "AQ.****"
        assert fake[3:] not in str(findings[0]) and fake not in str(findings[0])
    # too short / embedded in a longer identifier -> not a key
    assert secret_scan.scan_text("x", _j("A", "Q", ".", "short_value_123")) == []
    assert secret_scan.scan_text("x", _j("SEQ.", "A", "Q.", "x" * 40)) == []
    # CLI output never shows anything past the public scheme prefix
    f = tmp_path / "leak.py"
    f.write_text(f"KEY = '{fake}'\n", encoding="utf-8")
    res = _run_cli("--paths", str(f))
    assert res.returncode == 1 and "[google-aq-key]" in res.stdout and "AQ.****" in res.stdout
    assert fake[3:7] not in res.stdout


def test_detects_github_fine_grained_pat() -> None:
    assert [f.rule for f in secret_scan.scan_text("x", GITHUB_FINE_GRAINED)] == ["github-token"]


@pytest.mark.parametrize("safe", [
    "DATABRICKS_HOST=https://<your-workspace>.cloud.databricks.com",
    "HOST = 'https://example-workspace.cloud.databricks.com'",
    "SUPABASE_DB_URL=postgresql://postgres:<password>@db.<project>.supabase.co:5432/postgres",
    "url = f'postgresql://{user}:{pw}@{host}/db'",
    "vn-market-risk-workspace and risk-scoring-pipeline-v2-production-ready",  # 'sk-' inside words
    "GEMINI_API_KEY=",
    "DATABRICKS_OPENSHARING_ID=<your-opensharing-id>",
])
def test_placeholders_are_not_flagged(safe: str) -> None:
    assert secret_scan.scan_text("x", safe) == []


def test_inline_ignore_marker() -> None:
    text = f"key = '{FAKES['google-api-key']}'  # secret-scan: ignore\nother = '{FAKES['databricks-pat']}'\n"
    assert [(f.rule, f.line) for f in secret_scan.scan_text("x", text)] == [("databricks-pat", 2)]


@pytest.mark.parametrize("name,flagged", [
    (".env", True), (".env.local", True), (".env.production", True), ("config/.env", True),
    ("server.pem", True), ("tls.key", True), ("id_rsa", True), ("id_ed25519", True),
    (".databrickscfg", True), ("credentials.json", True),
    (".env.example", False), ("keyboard.py", False), ("risk_weights.yml", False), ("env.py", False),
])
def test_forbidden_filenames(name: str, flagged: bool) -> None:
    assert (secret_scan.forbidden_filename(name) is not None) is flagged


def test_binary_files_are_skipped(tmp_path: Path) -> None:
    png = tmp_path / "chart.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + FAKES["google-api-key"].encode())
    blob = tmp_path / "blob.bin"
    blob.write_bytes(b"\x00\x01" + FAKES["databricks-pat"].encode())
    assert secret_scan.run(secret_scan.iter_paths([str(png), str(blob)]))[0] == []


def test_cli_paths_mode_flags_and_masks(tmp_path: Path) -> None:
    files: List[str] = []
    for i, (rule, value) in enumerate(sorted(FAKES.items())):
        f = tmp_path / f"fixture_{i}.txt"
        f.write_text(f"# {rule}\nvalue = {value}\n", encoding="utf-8")
        files.append(str(f))
    env_file = tmp_path / ".env"
    env_file.write_text("NOTHING=here\n", encoding="utf-8")
    files.append(str(env_file))

    res = _run_cli("--paths", *files)
    assert res.returncode == 1, res.stdout + res.stderr
    out = res.stdout
    for rule, value in FAKES.items():
        assert f"[{rule}]" in out, rule
        assert value not in out, f"raw secret leaked in output for {rule}"
        # nothing beyond a 4-char prefix of the secret may appear
        assert value[:12] not in out, rule
    assert "[forbidden-file]" in out
    assert "AIza****" in out and "dapi****" in out


def test_cli_clean_file_exits_zero(tmp_path: Path) -> None:
    f = tmp_path / "clean.py"
    f.write_text("import os\nKEY = os.getenv('GEMINI_API_KEY', '')\n", encoding="utf-8")
    res = _run_cli("--paths", str(f))
    assert res.returncode == 0 and "0 findings" in res.stdout


def test_mask_never_reveals_more_than_prefix() -> None:
    for value in FAKES.values():
        masked = secret_scan.mask(value)
        assert masked.endswith("****") and len(masked) <= 8 and value not in masked


def test_entire_repository_is_clean() -> None:
    """The real public repo (all `git ls-files`) must contain zero secrets / personal workspace ids."""
    res = _run_cli()
    assert res.returncode == 0, res.stdout + res.stderr
    assert "0 findings" in res.stdout


def test_staged_mode_runs() -> None:
    res = _run_cli("--staged")
    assert res.returncode in (0, 1), res.stderr  # 2 would mean a git/usage error
    assert "secret-scan:" in res.stdout


def test_hook_and_ci_wiring() -> None:
    hook = (REPO_ROOT / ".githooks" / "pre-commit").read_text(encoding="utf-8")
    assert hook.startswith("#!/bin/sh") and "scripts/secret_scan.py --staged" in hook
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "secret-scan:" in ci and "python scripts/secret_scan.py" in ci
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for pattern in (".env", ".env.*", "!.env.example", "*.pem", "*.key", ".databrickscfg", "credentials*.json"):
        assert pattern in gitignore, pattern
