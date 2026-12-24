-- On-time start of the scheduled GitHub workflows from Supabase pg_cron. See ops/SCHEDULES.md. Safe to re-run.
-- The GitHub token is read from Supabase Vault (name: github_vn_dispatch_token), never stored here.

CREATE EXTENSION IF NOT EXISTS pg_cron;
CREATE EXTENSION IF NOT EXISTS pg_net;

CREATE SCHEMA IF NOT EXISTS ops;
REVOKE ALL ON SCHEMA ops FROM PUBLIC;

-- One row per attempted start. pg_net forgets GitHub's answer after 6 hours, so it is copied here.
CREATE TABLE IF NOT EXISTS ops.workflow_dispatches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workflow text NOT NULL,
    dispatched_at timestamptz NOT NULL DEFAULT now(),
    request_id bigint,           -- net.http_post; NULL when the start failed before the request
    cron_run_id bigint UNIQUE,   -- cron.job_run_details, only for those failures
    checked_at timestamptz,      -- NULL = answer not seen yet
    ok boolean,
    status_code integer,
    error text
);
CREATE TABLE IF NOT EXISTS ops.dispatch_check (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    last_checked_at timestamptz NOT NULL
);
REVOKE ALL ON ops.workflow_dispatches, ops.dispatch_check FROM PUBLIC;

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
    INSERT INTO ops.workflow_dispatches (workflow, request_id) VALUES (p_file, v_request);
    RETURN v_request;
END
$fn$;
REVOKE ALL ON FUNCTION ops.dispatch_vn_workflow(text) FROM PUBLIC;

-- Records GitHub's answers (204/200 = started; 401 = token expired) and starts that failed inside the database.
CREATE OR REPLACE FUNCTION ops.check_vn_dispatches()
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $fn$
BEGIN
    UPDATE ops.workflow_dispatches d
    SET checked_at = now(),
        status_code = r.status_code,
        ok = coalesce(r.status_code BETWEEN 200 AND 299, false),
        error = CASE WHEN r.status_code BETWEEN 200 AND 299 THEN NULL
                     ELSE left(coalesce(r.error_msg, CASE WHEN r.timed_out THEN 'timed out' END, r.content, 'no status'), 200) END
    FROM net._http_response r
    WHERE d.checked_at IS NULL AND r.id = d.request_id
      AND r.created >= d.dispatched_at;  -- ids can restart after a crash: never take an older answer

    UPDATE ops.workflow_dispatches
    SET checked_at = now(), ok = false, error = 'no answer recorded by pg_net'
    WHERE checked_at IS NULL AND dispatched_at < now() - interval '30 minutes';

    -- A start that raised (for example: Vault secret missing) rolled back its own row; pg_cron still has it.
    INSERT INTO ops.workflow_dispatches (workflow, dispatched_at, cron_run_id, checked_at, ok, error)
    SELECT CASE WHEN j.command LIKE '%dispatch_queued_desk_refresh%' THEN 'desk_refresh.yml'
                ELSE coalesce(substring(j.command FROM $re$dispatch_vn_workflow\('([^']+)'$re$), 'unknown') END,
           j.start_time, j.runid, now(), false, left(j.return_message, 200)
    FROM cron.job_run_details j
    WHERE j.status = 'failed' AND (j.command LIKE '%dispatch_vn_workflow%' OR j.command LIKE '%dispatch_queued_desk_refresh%') AND j.start_time > now() - interval '2 days'
    ON CONFLICT (cron_run_id) DO NOTHING;

    DELETE FROM ops.workflow_dispatches WHERE dispatched_at < now() - interval '30 days';
    INSERT INTO ops.dispatch_check (last_checked_at) VALUES (now())
    ON CONFLICT (only_row) DO UPDATE SET last_checked_at = excluded.last_checked_at;
END
$fn$;
REVOKE ALL ON FUNCTION ops.check_vn_dispatches() FROM PUBLIC;

-- A checker's approval leaves a queued job in public.desk_jobs. Start its worker within a minute, without needing the
-- API's own GitHub token. One start per new job, then one retry every 10 minutes for two hours; after that only the
-- hourly run. Returns NULL when there is nothing to start.
CREATE OR REPLACE FUNCTION ops.dispatch_queued_desk_refresh()
RETURNS bigint
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $fn$
DECLARE
    v_last timestamptz;
BEGIN
    SELECT max(dispatched_at) INTO v_last FROM ops.workflow_dispatches WHERE workflow = 'desk_refresh.yml';
    IF NOT EXISTS (
        SELECT 1 FROM public.desk_jobs j
        WHERE j.kind = 'recompute_calls' AND j.status = 'queued' AND j.attempts < 3
          AND j.created_at > now() - interval '2 hours'
          AND (v_last IS NULL OR v_last < j.created_at OR v_last < now() - interval '10 minutes')
    ) THEN
        RETURN NULL;
    END IF;
    RETURN ops.dispatch_vn_workflow('desk_refresh.yml');
END
$fn$;
REVOKE ALL ON FUNCTION ops.dispatch_queued_desk_refresh() FROM PUBLIC;

-- Read by GET /api/health/schedules. Latest known result per workflow; error texts stay in the database.
CREATE OR REPLACE FUNCTION public.ops_dispatch_status()
RETURNS jsonb
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $fn$
    SELECT jsonb_build_object(
        'last_checked_at', (SELECT last_checked_at FROM ops.dispatch_check),
        'workflows', coalesce((
            SELECT jsonb_agg(to_jsonb(w) ORDER BY w.workflow)
            FROM (SELECT DISTINCT ON (workflow) workflow, dispatched_at, ok, status_code
                  FROM ops.workflow_dispatches WHERE checked_at IS NOT NULL
                  ORDER BY workflow, dispatched_at DESC, id DESC) w), '[]'::jsonb),
        'failures_7d', (SELECT count(*) FROM ops.workflow_dispatches
                        WHERE ok = false AND dispatched_at > now() - interval '7 days'))
$fn$;
REVOKE ALL ON FUNCTION public.ops_dispatch_status() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ops_dispatch_status() TO service_role;

-- Times are UTC and match the backstop schedules in .github/workflows (checked by tests/test_on_time_schedules.py).
SELECT cron.schedule('vn-morning-brief', '30 0 * * 1-5', $$SELECT ops.dispatch_vn_workflow('morning_brief.yml')$$);
SELECT cron.schedule('vn-daily-ingest', '23 9 * * 1-5', $$SELECT ops.dispatch_vn_workflow('daily_ingest.yml')$$);
SELECT cron.schedule('vn-daily-ingest-2', '37 12 * * 1-5', $$SELECT ops.dispatch_vn_workflow('daily_ingest.yml')$$);
SELECT cron.schedule('vn-phase1-heavy', '17 13 * * 1-5', $$SELECT ops.dispatch_vn_workflow('daily_phase1_heavy.yml')$$);
SELECT cron.schedule('vn-sandbox-reset', '17 17 * * *', $$SELECT ops.dispatch_vn_workflow('desk_sandbox_reset.yml')$$);
SELECT cron.schedule('vn-desk-refresh', '23 * * * *', $$SELECT ops.dispatch_vn_workflow('desk_refresh.yml')$$);
SELECT cron.schedule('vn-desk-queue', '* * * * *', $$SELECT ops.dispatch_queued_desk_refresh()$$);
SELECT cron.schedule('vn-dispatch-check', '*/10 * * * *', $$SELECT ops.check_vn_dispatches()$$);
-- vn-desk-queue writes 1,440 rows a day to pg_cron's own log: keep one week.
SELECT cron.schedule('vn-cron-log-cleanup', '41 18 * * *',
                     $$DELETE FROM cron.job_run_details WHERE end_time < now() - interval '7 days'$$);

NOTIFY pgrst, 'reload schema';
