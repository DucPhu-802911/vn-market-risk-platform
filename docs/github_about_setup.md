# GitHub Repository "About" & Hosting Setup (copy-paste)

Repository: <https://github.com/DucPhu-802911/HNX30-Financial-Analytics-Engine>

## 1. About panel (repo home → ⚙️ next to **About**)

**Description** (max 350 chars, paste as-is):

```text
Vietnam equity margin-risk platform: 6-factor point-in-time risk scores (tiers A–E, margin 0–50%), 2,000-account stress test incl. real 2022 crash replay, walk-forward validation vs baselines, guarded 07:30 morning brief. GitHub Actions → Databricks Unity Catalog (Bronze/Silver/Gold) → FastAPI + Koyfin-style React workspace. $0/month.
```

**Website**:

```text
https://vn-market-risk-workspace.onrender.com/
```

**Topics** (paste one by one; GitHub allows up to 20):

```text
risk-management
quantitative-finance
margin-trading
stress-testing
vietnam
hnx30
data-engineering
databricks
pyspark
unity-catalog
medallion-architecture
fastapi
react
typescript
power-bi
github-actions
financial-dashboard
walk-forward-validation
data-quality
render
```

Tick these checkboxes under **Include in the home page**: ✅ Releases · ✅ Deployments (shows the Render + Pages environments) · ☐ Packages.

## 2. Enable GitHub Pages for the Morning Brief archive (2 clicks)

1. **Settings → Pages → Build and deployment → Source:** choose **GitHub Actions**. That's the only setting; there is no branch to pick.
2. **Actions → "Morning Brief" → Run workflow** (or wait for the weekday 07:30 ICT cron). The `deploy-pages` job publishes the archive to:

```text
https://ducphu-802911.github.io/HNX30-Financial-Analytics-Engine/
```

Until step 1 is done and one run has succeeded, that URL returns **404**. That's expected.

Optional repository secrets (**Settings → Secrets and variables → Actions**):
- `GEMINI_API_KEY`: guarded LLM executive summary. Without it, the deterministic template is used.
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `BRIEF_RECIPIENTS`: e-mail delivery. When they're missing the step logs a skip and never fails.
- Variable `PUBLISH_BRIEF_PAGES=false` disables the Pages deploy (e.g. on forks).

## 3. Pin the repository on your profile

Profile → **Customize your pins** → select `HNX30-Financial-Analytics-Engine`. The pinned card shows the description and topics above.

## 4. Social preview image (optional, recommended)

**Settings → General → Social preview → Edit → Upload** `docs/screenshots/01_todays_risk_koyfin.png`
(2880×1720, ~650 KB, which is within GitHub's 1 MB limit). LinkedIn and Slack link previews then show the workspace instead of a generic GitHub card.

## 5. Render (already configured by `render.yaml`)

- Static workspace: `vn-market-risk-workspace` auto-deploys on every push to `main` that touches `web/**`.
- Optional live API: deploy `vn-market-risk-api` from the same Blueprint, then set `VITE_API_BASE_URL=https://<api-service>.onrender.com` on the static site. The STRS view then shows `Engine: Live API · 2,000 accts` Free-tier API services sleep after inactivity. The health probe gives up after 1.5 s, so a visitor who lands while the API is asleep gets the instant client-side engine for that page load, and a reload after ~30–60 s picks up the live API.
