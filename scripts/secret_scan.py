#!/usr/bin/env python3
"""Secret & sensitive-data scanner for a public repository (stdlib only).

Modes
-----
    python scripts/secret_scan.py                 # every `git ls-files` tracked file (working tree)
    python scripts/secret_scan.py --staged        # staged blobs only (pre-commit hook)
    python scripts/secret_scan.py --paths a b ... # explicit files (unit tests / ad-hoc)

Detects API keys / tokens (Databricks, Google/Gemini incl. `AQ.` AI Studio / Vertex Express keys, GitHub, OpenAI/Anthropic, AWS), private keys,
database URLs with embedded passwords, real Databricks workspace hosts / Open Sharing IDs, and
forbidden sensitive filenames (`.env`, `*.pem`, `id_rsa`, `.databrickscfg`, ...).

A line containing the marker ``secret-scan: ignore`` is skipped (documented test fixtures only).
Matched values are NEVER printed in full — only a 4-character prefix followed by ``****``.

Exit code: 0 = clean, 1 = findings, 2 = usage / git error.
"""
from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Iterator, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
IGNORE_MARKER = "secret-scan: ignore"
MAX_BYTES = 10 * 1024 * 1024  # larger files are skipped (no tracked text file comes close)

# (rule id, human description, regex). Order matters only for reporting.
RULES: Tuple[Tuple[str, str, str], ...] = (
    ("databricks-pat", "Databricks personal access token", r"dapi[0-9a-fA-F]{20,}"),
    ("google-api-key", "Google / Gemini API key", r"AIza[0-9A-Za-z_\-]{30,}"),
    ("google-aq-key", "Google AI Studio / Vertex Express API key",
     r"(?<![0-9A-Za-z_\-.])AQ\.[A-Za-z0-9_\-]{30,}"),
    ("github-token", "GitHub token", r"(?:gh[pousr]_[0-9A-Za-z_]{20,}|github_pat_[0-9A-Za-z_]{20,})"),
    ("sk-secret-key", "OpenAI / Anthropic / generic sk- secret key", r"(?<![0-9A-Za-z_\-])sk-(?:proj-|ant-)?[0-9A-Za-z_\-]{20,}"),
    ("supabase-secret-key", "Supabase secret / service_role key", r"sb_secret_[0-9A-Za-z_\-]{20,}"),
    ("named-secret-value", "Long literal assigned to a *_SECRET / *_PASSWORD variable",
     r"(?i:\b[A-Z0-9_]*(?:SECRET|PASSWORD|PASSWD)[A-Z0-9_]*\s*[:=]\s*[\"']?"
     r"(?![^\s\"']*(?:your|change|example|placeholder|dummy|test|xxx|\$\{|process\.env))"
     r"[A-Za-z0-9_\-+/=.!@#%^&*]{24,})"),
    ("aws-access-key", "AWS access key id", r"AKIA[0-9A-Z]{16}"),
    ("private-key", "PEM private key block", r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ("db-url-password", "Database URL with embedded password", r"postgres(?:ql)?://[^:\s/]+:[^@\s<>{}$]+@"),
    ("databricks-host", "Real Databricks workspace host", r"dbc-[0-9a-f]{6,}-[0-9a-f]{4,}\.cloud\.databricks\.com"),
    ("databricks-sharing-id", "Databricks Open Sharing id",
     r"aws:[a-z0-9\-]+:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"),
)
_COMBINED = re.compile("|".join(f"(?P<r{i}>{rx})" for i, (_, _, rx) in enumerate(RULES)))

FORBIDDEN_NAMES = {".env", ".env.local", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".databrickscfg",
                   "credentials.json", ".netrc", ".pgpass"}
FORBIDDEN_GLOBS = ("*.pem", "*.key", "*.p12", "*.pfx", ".env.*", "credentials*.json")
ALLOWED_NAMES = {".env.example"}

BINARY_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".bmp", ".pdf", ".zip", ".gz", ".tgz",
               ".bz2", ".xz", ".7z", ".parquet", ".pkl", ".pickle", ".npy", ".npz", ".whl", ".woff",
               ".woff2", ".ttf", ".otf", ".eot", ".mp4", ".mp3", ".wav", ".xlsx", ".xls", ".docx",
               ".pptx", ".so", ".dll", ".exe", ".pyc", ".db", ".sqlite"}


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    description: str
    masked: str

    def __str__(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line else self.path
        return f"{loc}: [{self.rule}] {self.description}: {self.masked}"


def mask(value: str) -> str:
    """Never reveal a secret: keep at most a 4-char prefix (only the public `AQ.` scheme for AQ keys)."""
    if value.startswith("AQ."):
        return "AQ.****"
    return (value[:4] if len(value) > 8 else "") + "****"


def forbidden_filename(path: str) -> Optional[Finding]:
    name = PurePosixPath(path.replace("\\", "/")).name
    if name in ALLOWED_NAMES:
        return None
    if name in FORBIDDEN_NAMES or any(fnmatch.fnmatchcase(name, g) for g in FORBIDDEN_GLOBS):
        return Finding(path, 0, "forbidden-file", "Sensitive file must never be tracked", name)
    return None


def scan_text(path: str, text: str) -> List[Finding]:
    findings: List[Finding] = []
    line_no, cursor = 1, 0
    for m in _COMBINED.finditer(text):
        line_no += text.count("\n", cursor, m.start())
        cursor = m.start()
        line_start = text.rfind("\n", 0, m.start()) + 1
        line_end = text.find("\n", m.end())
        if IGNORE_MARKER in text[line_start: line_end if line_end != -1 else len(text)]:
            continue
        idx = int(m.lastgroup[1:])  # type: ignore[index]
        rule, desc, _ = RULES[idx]
        findings.append(Finding(path, line_no, rule, desc, mask(m.group(0))))
    return findings


def scan_bytes(path: str, data: bytes) -> List[Finding]:
    if Path(path).suffix.lower() in BINARY_EXTS or len(data) > MAX_BYTES or b"\x00" in data[:8192]:
        return []
    return scan_text(path, data.decode("utf-8", errors="replace"))


def scan_file(path: str, data: Optional[bytes]) -> List[Finding]:
    findings: List[Finding] = []
    bad = forbidden_filename(path)
    if bad:
        findings.append(bad)
    if data is not None:
        findings.extend(scan_bytes(path, data))
    return findings


# --------------------------------------------------------------------------- git helpers
def _git(args: Sequence[str]) -> bytes:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, check=True, capture_output=True).stdout


def _split_z(raw: bytes) -> List[str]:
    return [p.decode("utf-8", errors="replace") for p in raw.split(b"\x00") if p]


def iter_tracked() -> Iterator[Tuple[str, Optional[bytes]]]:
    for rel in _split_z(_git(["ls-files", "-z"])):
        p = REPO_ROOT / rel
        yield rel, (p.read_bytes() if p.is_file() else None)


def iter_staged() -> Iterator[Tuple[str, Optional[bytes]]]:
    """Yield the *staged* blob (what will be committed), not the working-tree copy."""
    for rel in _split_z(_git(["diff", "--cached", "--name-only", "-z", "--diff-filter=ACM"])):
        try:
            blob = _git(["show", f":{rel}"])
        except subprocess.CalledProcessError:
            blob = None
        yield rel, blob


def iter_paths(paths: Iterable[str]) -> Iterator[Tuple[str, Optional[bytes]]]:
    for raw in paths:
        p = Path(raw)
        yield raw, (p.read_bytes() if p.is_file() else None)


def run(files: Iterable[Tuple[str, Optional[bytes]]]) -> Tuple[List[Finding], int]:
    findings: List[Finding] = []
    count = 0
    for rel, data in files:
        count += 1
        findings.extend(scan_file(rel, data))
    return findings, count


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--staged", action="store_true", help="scan staged files only (pre-commit)")
    grp.add_argument("--paths", nargs="+", metavar="FILE", help="scan explicit file paths")
    args = ap.parse_args(argv)

    try:
        if args.paths:
            source, label = iter_paths(args.paths), "explicit"
        elif args.staged:
            source, label = iter_staged(), "staged"
        else:
            source, label = iter_tracked(), "tracked"
        findings, count = run(source)
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        print(f"secret-scan: git error: {exc}", file=sys.stderr)
        return 2

    for f in findings:
        print(f)
    if findings:
        print(f"\nsecret-scan: {len(findings)} finding(s) in {count} {label} file(s). "
              "Remove the secret (and rotate it if it was ever pushed). See SECURITY.md.")
        return 1
    print(f"secret-scan: OK - 0 findings in {count} {label} file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
