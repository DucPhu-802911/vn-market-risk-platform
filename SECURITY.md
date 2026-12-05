# Security Policy — `vn-market-risk-platform`

This is a **public** repository. Its security model is simple: **no secret, credential, or personal
workspace identifier ever lives in git** — and two automated layers enforce that.

## 1. Zero-secret-in-repo architecture

| Where the code runs | Where secrets live | How they are read |
|---|---|---|
| Local development | `.env` at the repo root (gitignored; template: [`.env.example`](.env.example)) | `os.getenv(...)` / `python-dotenv` |
| GitHub Actions (`daily_ingest.yml`, `ci.yml`) | **GitHub Repository Secrets** (`DATABRICKS_HOST`, `DATABRICKS_TOKEN`, …) and Variables (`DATABRICKS_JOB_ID`) | `${{ secrets.X }}` — no hardcoded fallbacks |
| Databricks Asset Bundle | `DATABRICKS_HOST` env var or a local `~/.databrickscfg` profile | `databricks.yml` contains **no** workspace host |
| Databricks job tasks | Databricks secret scope `vnmarket` | `dbutils.secrets.get(...)` |
| Render (Static Site + FastAPI) | **Render Secret Env Vars** (`sync: false` in [`render.yaml`](render.yaml)) | set in the Render dashboard, never in YAML |
| Legacy Streamlit app (`app.py`) | `GEMINI_API_KEY` env var, or a key typed into the UI for the session | never hardcoded; the env key is never echoed back to the browser |

Documentation and tests use placeholders only (`https://<your-workspace>.cloud.databricks.com`,
`https://example-workspace.cloud.databricks.com`). `.gitignore` blocks `.env`, `.env.*` (except
`.env.example`), `*.pem`, `*.key`, `id_rsa*`, `.databrickscfg`, and `credentials*.json`.

## 2. Automated two-layer protection

[`scripts/secret_scan.py`](scripts/secret_scan.py) is a stdlib-only scanner (no dependencies, finishes in under a second) that detects:

- Databricks PATs, Google/Gemini API keys, GitHub tokens, OpenAI/Anthropic `sk-` keys, AWS access key IDs
- PEM private keys and Postgres URLs with embedded passwords
- Real Databricks workspace hosts (`dbc-….cloud.databricks.com`) and Open Sharing IDs
- Sensitive files that must never be tracked (`.env`, `*.pem`, `*.key`, `id_rsa`, `.databrickscfg`, `credentials.json`, …)

It **never prints a matched secret** (output is masked, e.g. `AIza****`) and exits `1` on any finding.

| Layer | Trigger | Command |
|---|---|---|
| **1. Local pre-commit hook** — [`.githooks/pre-commit`](.githooks/pre-commit) | every `git commit` | `python scripts/secret_scan.py --staged` (scans the staged blobs) |
| **2. CI gate** — `secret-scan` job in [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | every push & pull request; the test and web build jobs depend on it | `python scripts/secret_scan.py` (all tracked files) |

Enable the local hook once per clone:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/install_git_hooks.ps1   # or: git config core.hooksPath .githooks
```

Ad-hoc checks: `python scripts/secret_scan.py --paths some/file.py`. A line may carry the marker
`secret-scan: ignore` **only** for a documented synthetic test fixture. The tests in
[`tests/test_secret_scan.py`](tests/test_secret_scan.py) build fake tokens at runtime, so they need no marker.

## 3. Key rotation guidance

If a secret is ever committed — even if the commit is reverted right away — **assume it is compromised**:

1. **Revoke / rotate first.** Gemini: Google AI Studio / Cloud Console → API keys → delete and recreate.
   Databricks: User Settings → Developer → Access tokens → revoke and issue a new PAT. GitHub: Settings → Developer settings → tokens.
2. **Update the stores**, not the code: local `.env`, GitHub Repository Secrets, Render Secret Env Vars, Databricks secret scope.
3. **Scrub history** (`git filter-repo --replace-text ...`), force-push, and ask GitHub Support to purge cached views if needed.
   Forks and clones may keep the old value, so rotating in step 1 is what actually closes the leak.
4. Run `python scripts/secret_scan.py` and confirm `0 findings`.

Rotate Databricks PATs at least every 90 days, and give them the shortest lifetime the workflow can tolerate.

## 4. Responsible disclosure

Please **do not open a public issue** for a vulnerability or an exposed credential.
Report it privately through GitHub's **Security → Report a vulnerability** (Private Vulnerability Reporting) on this repository,
with the affected file/commit and a short description. You should get an acknowledgement within 72 hours, and any confirmed
leaked credential will be rotated before the fix is published.

## Supported versions

Only the `main` branch (the deployed Render services and Databricks job) gets security fixes.
