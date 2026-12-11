# Render API Keep-Alive (Supabase `pg_cron`)

Render free web services spin down after ~15 minutes of inactivity and require ~30–60 s to cold-start.
Keep-alive is handled by a Supabase `pg_cron` + `pg_net` job rather than GitHub Actions or an external worker.

## Active `pg_cron` Job

- **Job name:** `keep-vn-api-awake`
- **Target:** `GET https://vn-market-risk-api.onrender.com/api/health`
- **Schedule:** Every 10 minutes from **06:00–23:59 ICT** (`*/10 23,0-16 * * *` in UTC, i.e., `23:00–23:59 UTC` and `00:00–16:59 UTC`)
- **Overnight sleep:** `00:00–05:59 ICT` (`17:00–22:59 UTC`) is intentionally unpinged; the web UI wakes the API on demand via `web/src/utils/apiEngine.ts`.

### Provisioning SQL (Supabase SQL Editor)

```sql
create extension if not exists pg_cron;
create extension if not exists pg_net;

select cron.schedule(
  'keep-vn-api-awake',
  '*/10 23,0-16 * * *',
  $$
  select net.http_get(
    url := 'https://vn-market-risk-api.onrender.com/api/health',
    timeout_milliseconds := 10000
  );
  $$
);
```

### Inspect / Disable

```sql
-- Verify scheduled job
select jobid, jobname, schedule, command, active
from cron.job
where jobname = 'keep-vn-api-awake';

-- Unschedule if needed
select cron.unschedule('keep-vn-api-awake');
```

## Free-Tier Budget & Guardrails

- **Render instance-hours:** 18 active clock hours/day + ~0.25 h idle tail after the 23:50 ICT ping × 31 days = **~565.75 h/month**, safely below the 80% headroom ceiling (600 h) of Render's 750 free instance-hours/month.
- **Health endpoint only:** `GET /api/health` reads only the in-memory bundle and evaluates staleness locally — it makes **zero** external HTTP, LLM, or warehouse calls.
- **No duplicate ingestion dispatches:** Daily EOD ingestion is driven exclusively by `.github/workflows/daily_ingest.yml` on its own weekday schedule (`23 9 * * 1-5` and `37 12 * * 1-5` UTC); keep-alive never dispatches workflows or triggers compute jobs.
- **Automated budget test:** `tests/test_keepalive_budget.py` parses the cron expression and URL directly from this document and verifies the Render monthly hours cap, endpoint restriction, and health handler isolation.
