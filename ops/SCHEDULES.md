# On-time daily workflows (Supabase `pg_cron`)

GitHub starts this repo's scheduled workflows hours late (on 2026-12-22 the 16:23 ICT ingest had not run by
23:50, and the 07:30 brief ran at 13:52). A `pg_cron` job in the VN Supabase project therefore starts them on
time through GitHub's `workflow_dispatch` API. The `schedule:` triggers in the workflows stay as a backstop.

| Job | UTC | ICT | Workflow |
|---|---|---|---|
| `vn-morning-brief` | `30 0 * * 1-5` | 07:30 Mon–Fri | `morning_brief.yml` |
| `vn-daily-ingest` | `23 9 * * 1-5` | 16:23 Mon–Fri | `daily_ingest.yml` |
| `vn-daily-ingest-2` | `37 12 * * 1-5` | 19:37 Mon–Fri | `daily_ingest.yml` |
| `vn-phase1-heavy` | `17 13 * * 1-5` | 20:17 Mon–Fri | `daily_phase1_heavy.yml` |
| `vn-sandbox-reset` | `17 17 * * *` | 00:17 daily | `desk_sandbox_reset.yml` |
| `vn-desk-refresh` | `23 * * * *` | every hour at :23 | `desk_refresh.yml` |
| `vn-desk-queue` | `* * * * *` | every minute | `desk_refresh.yml`, only when an approval is waiting |
| `vn-dispatch-check` | `*/10 * * * *` | every 10 minutes | none: records GitHub's answers, see [Check](#check) |
| `vn-cron-log-cleanup` | `41 18 * * *` | 01:41 daily | none: keeps one week of pg_cron's own log |

Runs started this way have `[pg_cron]` in their name. When the late GitHub run arrives, `schedule_gate.yml`
skips it if the on-time run succeeded or is still going, so the brief is not e-mailed twice and the demo is not
reset twice. `daily_ingest.yml` does not use that check because a second run publishes nothing when the data is unchanged,
and `desk_refresh.yml` has none because an empty queue ends the run at once.

## After a policy approval

An approval leaves a job in `public.desk_jobs`. `vn-desk-queue` sees it within a minute and starts `desk_refresh.yml`,
so the new call list is ready in about three minutes. It starts one run per new job, retries every 10 minutes for two
hours, and then leaves the job to the hourly run. The API can also start the run itself when `DESK_GITHUB_DISPATCH_TOKEN` and
`DESK_GITHUB_REPOSITORY` are set on Render; it is not needed, and an extra run finds an empty queue.

## Exchange holidays

On the closures in [`config/trading_holidays.yml`](../config/trading_holidays.yml) the brief, the ingest and the
heavy run stop at the gate, green, with a notice. A manual run is never blocked. HOSE publishes the next year's
list in December at <https://www.hsx.vn/vi/lich-giao-dich>; from 10 December the gate warns until it is added.

## Setup

1. Create a fine-grained GitHub token for this repository only, with **Actions: read and write**.
2. Store it in Supabase Vault: `select vault.create_secret('<token>', 'github_vn_dispatch_token');`
3. Run [`vn_schedules.sql`](vn_schedules.sql).

## Token expiry

When the token expires, GitHub answers 401 and only the late backstop runs remain. `/api/health/schedules` then
says `failing` (see [Check](#check)). Create a new token and run:

```sql
select vault.update_secret((select id from vault.secrets where name = 'github_vn_dispatch_token'), '<new token>');
```

## Check

`vn-dispatch-check` copies GitHub's answer to every start into `ops.workflow_dispatches` (kept 30 days), together
with starts that failed inside the database. `GET https://vn-market-risk-api.onrender.com/api/health/schedules`
shows the latest result per workflow:

- `ok`: the latest start of every workflow was accepted.
- `failing`: at least one was refused or got no answer. `status_code` 401 means the token expired.
- `stale`: the check itself has not run for 30 minutes, so `pg_cron` or `pg_net` is down.
- `unknown`: the API cannot read the status (no Supabase settings, or `vn_schedules.sql` was not run again).

```sql
select * from ops.workflow_dispatches where not ok order by dispatched_at desc limit 10;

select j.jobname, r.start_time, r.status, r.return_message
from cron.job_run_details r join cron.job j using (jobid)
where j.jobname like 'vn-%' order by r.start_time desc limit 10;

-- 204 (or 200) = GitHub accepted the start; pg_net keeps answers for about 6 hours
select created, status_code, error_msg, left(content, 200) from net._http_response order by id desc limit 10;
```
