-- On-time start of the scheduled GitHub workflows from Supabase pg_cron. See ops/SCHEDULES.md. Safe to re-run.
-- The GitHub token is read from Supabase Vault (name: github_vn_dispatch_token), never stored here.

CREATE EXTENSION IF NOT EXISTS pg_cron;
CREATE EXTENSION IF NOT EXISTS pg_net;

CREATE SCHEMA IF NOT EXISTS ops;
REVOKE ALL ON SCHEMA ops FROM PUBLIC;

CREATE OR REPLACE FUNCTION ops.dispatch_vn_workflow(p_file text)
RETURNS bigint
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $fn$
DECLARE
    v_token text;
    v_request bigint;
BEGIN
    IF p_file NOT IN ('daily_ingest.yml', 'daily_phase1_heavy.yml', 'morning_brief.yml', 'desk_sandbox_reset.yml',
                      'desk_refresh.yml') THEN
        RAISE EXCEPTION 'workflow % is not schedulable', p_file;
    END IF;
    SELECT decrypted_secret INTO v_token FROM vault.decrypted_secrets WHERE name = 'github_vn_dispatch_token';
    IF v_token IS NULL THEN
        RAISE EXCEPTION 'Vault secret github_vn_dispatch_token is missing'; -- shows as failed in cron.job_run_details
    END IF;
    SELECT net.http_post(
        url := 'https://api.github.com/repos/DucPhu-802911/vn-market-risk-platform/actions/workflows/' || p_file || '/dispatches',
        body := '{"ref": "main", "inputs": {"source": "pg_cron"}}'::jsonb,
        headers := jsonb_build_object(
            'Content-Type', 'application/json',
            'Accept', 'application/vnd.github+json',
            'User-Agent', 'supabase-pg-cron',
            'Authorization', 'Bearer ' || v_token),
        timeout_milliseconds := 15000
    ) INTO v_request;
    RETURN v_request;
END
$fn$;
REVOKE ALL ON FUNCTION ops.dispatch_vn_workflow(text) FROM PUBLIC;

-- Times are UTC and match the backstop schedules in .github/workflows (checked by tests/test_on_time_schedules.py).
SELECT cron.schedule('vn-morning-brief', '30 0 * * 1-5', $$SELECT ops.dispatch_vn_workflow('morning_brief.yml')$$);
SELECT cron.schedule('vn-daily-ingest', '23 9 * * 1-5', $$SELECT ops.dispatch_vn_workflow('daily_ingest.yml')$$);
SELECT cron.schedule('vn-daily-ingest-2', '37 12 * * 1-5', $$SELECT ops.dispatch_vn_workflow('daily_ingest.yml')$$);
SELECT cron.schedule('vn-phase1-heavy', '17 13 * * 1-5', $$SELECT ops.dispatch_vn_workflow('daily_phase1_heavy.yml')$$);
SELECT cron.schedule('vn-sandbox-reset', '17 17 * * *', $$SELECT ops.dispatch_vn_workflow('desk_sandbox_reset.yml')$$);
SELECT cron.schedule('vn-desk-refresh', '23 * * * *', $$SELECT ops.dispatch_vn_workflow('desk_refresh.yml')$$);
