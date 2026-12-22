-- Phase 4 Task 4 follow-up: an immutable per-session snapshot of the effective proposal set.
-- desk_refresh_proposals re-dates carried-over proposal rows to each new run (as_of, run_id), so once
-- a run is published the previous session's proposal set can no longer be rebuilt from live rows. The
-- EOD memo read it just before publishing; the API memo draft could not, so its memo had no
-- previous-session proposal comparison.
-- When a run's proposal refresh completes (the proposal_refresh_completed audit row, written inside
-- desk_publish_run's transaction under the workspace lock), the run's effective rows are copied into
-- desk_proposal_snapshots: one insert-only row per (workspace, run), dated with the run's session.
-- A copy whose size or dates disagree with the refresh record is not written (no comparison, never a
-- guess). desk_read_prev_proposal_snapshot returns the latest snapshot strictly before a session date.
-- The current source run of each workspace is backfilled once, while its rows still carry its session.
-- Apply after 20261222_desk_memo_request_replay.sql. Idempotent.
begin;

create table if not exists public.desk_proposal_snapshots (
  workspace_id   uuid        not null,
  run_id         uuid        not null,
  session_date   date        not null,
  run_created_at timestamptz not null,
  row_count      integer     not null check (row_count >= 0),
  rows           jsonb       not null check (jsonb_typeof(rows) = 'array'),
  content_hash   text        not null check (content_hash ~ '^[0-9a-f]{64}$'),
  capture_kind   text        not null check (capture_kind in ('refresh', 'backfill')),
  created_at     timestamptz not null default now(),
  primary key (workspace_id, run_id),
  constraint chk_desk_proposal_snapshots_count check (jsonb_array_length(rows) = row_count),
  constraint fk_desk_proposal_snapshots_run foreign key (workspace_id, run_id)
    references public.desk_runs (workspace_id, id) on delete cascade
);

create index if not exists ix_desk_proposal_snapshots_session
  on public.desk_proposal_snapshots (workspace_id, session_date desc, run_created_at desc);

alter table public.desk_proposal_snapshots owner to desk_owner;
alter table public.desk_proposal_snapshots enable row level security;
revoke all on table public.desk_proposal_snapshots from public, anon, authenticated, service_role;

-- Insert-only: never updated; rows leave only with their run when a retired demo workspace is purged.
create or replace function public.desk_reject_proposal_snapshot_mutation()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
begin
  if tg_op = 'DELETE' and exists (
    select 1 from public.workspaces
    where id = old.workspace_id and kind = 'demo' and retired_at is not null
  ) then
    return old;
  end if;
  raise exception 'Immutable desk record: % on %.% is prohibited',
    tg_op, tg_table_schema, tg_table_name
    using errcode = '55000';
end;
$$;

do $$
begin
  if not exists (select 1 from pg_catalog.pg_trigger
                 where tgrelid = 'public.desk_proposal_snapshots'::regclass
                   and tgname = 'trg_desk_proposal_snapshot_immutable' and not tgisinternal) then
    create trigger trg_desk_proposal_snapshot_immutable
      before update or delete on public.desk_proposal_snapshots
      for each row execute function public.desk_reject_proposal_snapshot_mutation();
  end if;
  if not exists (select 1 from pg_catalog.pg_trigger
                 where tgrelid = 'public.desk_proposal_snapshots'::regclass
                   and tgname = 'trg_desk_proposal_snapshot_no_truncate' and not tgisinternal) then
    create trigger trg_desk_proposal_snapshot_no_truncate
      before truncate on public.desk_proposal_snapshots
      for each statement execute function public.desk_reject_mutation();
  end if;
end;
$$;

-- Copy the run's effective proposal set (its non-superseded rows) when it is verifiably complete:
-- exactly p_expected_count rows, all of the run's session. Returns true when a snapshot exists after
-- the call (written now or before), false when the set could not be verified.
create or replace function public.desk_capture_proposal_snapshot(
  p_workspace_id uuid,
  p_run_id uuid,
  p_expected_count integer,
  p_capture_kind text
)
returns boolean
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_run   public.desk_runs%rowtype;
  v_rows  jsonb;
  v_count integer;
  v_bad   integer;
begin
  if p_workspace_id is null or p_run_id is null or p_expected_count is null or p_expected_count < 0
     or p_capture_kind not in ('refresh', 'backfill') then
    return false;
  end if;

  if exists (select 1 from public.desk_proposal_snapshots
             where workspace_id = p_workspace_id and run_id = p_run_id) then
    return true;  -- written once per run; never replaced
  end if;

  select * into v_run from public.desk_runs where workspace_id = p_workspace_id and id = p_run_id;
  if not found then
    return false;
  end if;

  select coalesce(jsonb_agg(to_jsonb(p) order by p.ticker, p.id), '[]'::jsonb),
         count(*),
         count(*) filter (where p.as_of <> v_run.as_of)
  into v_rows, v_count, v_bad
  from public.proposals p
  where p.workspace_id = p_workspace_id
    and p.run_id = p_run_id
    and p.status <> 'superseded';

  if v_count <> p_expected_count or v_bad <> 0 then
    return false;  -- incomplete or mixed-session set: no snapshot, so no comparison later
  end if;

  insert into public.desk_proposal_snapshots (
    workspace_id, run_id, session_date, run_created_at, row_count, rows, content_hash, capture_kind
  ) values (
    p_workspace_id, p_run_id, v_run.as_of, v_run.created_at, v_count, v_rows,
    encode(sha256(convert_to(v_rows::text, 'UTF8')), 'hex'), p_capture_kind
  )
  on conflict (workspace_id, run_id) do nothing;
  return true;
end;
$$;

-- Fires inside desk_refresh_proposals (and so inside desk_publish_run's transaction) right after the
-- refresh wrote every row of the run: the snapshot is the set as published, before any later re-dating.
create or replace function public.desk_proposal_snapshot_on_refresh()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_count integer;
begin
  begin
    v_count := (new.after_state->>'row_count')::integer;
  exception when others then
    v_count := null;
  end;
  if v_count is not null then
    -- The snapshot only feeds memo comparisons: it must never block a publish. Any error here rolls back
    -- this sub-block only (no snapshot = no comparison, fail closed) and the publish continues.
    begin
      perform public.desk_capture_proposal_snapshot(new.workspace_id, new.entity_id, v_count, 'refresh');
    exception when others then
      raise warning 'desk proposal snapshot skipped for run %: %', new.entity_id, sqlerrm;
    end;
  end if;
  return null;
end;
$$;

do $$
begin
  if not exists (select 1 from pg_catalog.pg_trigger
                 where tgrelid = 'public.audit_log'::regclass
                   and tgname = 'trg_desk_proposal_snapshot_on_refresh' and not tgisinternal) then
    create trigger trg_desk_proposal_snapshot_on_refresh
      after insert on public.audit_log
      for each row
      when (new.entity_type = 'desk_run' and new.action = 'proposal_refresh_completed')
      execute function public.desk_proposal_snapshot_on_refresh();
  end if;
end;
$$;

-- Latest snapshot of a session strictly before p_before (never p_before itself or later), or NULL.
-- Within a session the latest run wins (a stale run can never refresh after a newer one).
create or replace function public.desk_read_prev_proposal_snapshot(
  p_workspace_id uuid,
  p_before date
)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public
as $$
declare
  v_snap public.desk_proposal_snapshots%rowtype;
begin
  if p_workspace_id is null or p_before is null then
    raise exception '[DESK_VALIDATION] desk_read_prev_proposal_snapshot requires workspace_id and a session date'
      using errcode = '22023';
  end if;
  if not exists (select 1 from public.workspaces where id = p_workspace_id) then
    raise exception '[DESK_NOT_FOUND] Unknown workspace_id: %', p_workspace_id using errcode = 'P0002';
  end if;

  select * into v_snap
  from public.desk_proposal_snapshots
  where workspace_id = p_workspace_id
    and session_date < p_before
  order by session_date desc, run_created_at desc, created_at desc, run_id asc
  limit 1;

  if not found then
    return null;
  end if;
  return jsonb_build_object(
    'workspace_id', v_snap.workspace_id::text,
    'run_id', v_snap.run_id::text,
    'session_date', v_snap.session_date::text,
    'row_count', v_snap.row_count,
    'rows', v_snap.rows,
    'content_hash', v_snap.content_hash,
    'capture_kind', v_snap.capture_kind,
    'created_at', v_snap.created_at
  );
end;
$$;

-- One-time backfill: each workspace's current source run, while its rows still carry its session and
-- its refresh recorded how many there are. Older runs cannot be rebuilt and get no snapshot.
do $$
declare
  v_ws    record;
  v_count integer;
begin
  for v_ws in
    select w.id, w.source_run_id
    from public.workspaces w
    where w.source_run_id is not null
  loop
    select (a.after_state->>'row_count')::integer
    into v_count
    from public.audit_log a
    where a.workspace_id = v_ws.id
      and a.entity_type = 'desk_run' and a.entity_id = v_ws.source_run_id
      and a.action = 'proposal_refresh_completed'
      and jsonb_typeof(a.after_state->'row_count') = 'number'
    order by a.created_at desc
    limit 1;
    if found then
      perform public.desk_capture_proposal_snapshot(v_ws.id, v_ws.source_run_id, v_count, 'backfill');
    end if;
  end loop;
end;
$$;

alter function public.desk_reject_proposal_snapshot_mutation() owner to desk_owner;
alter function public.desk_capture_proposal_snapshot(uuid, uuid, integer, text) owner to desk_owner;
alter function public.desk_proposal_snapshot_on_refresh() owner to desk_owner;
alter function public.desk_read_prev_proposal_snapshot(uuid, date) owner to desk_owner;

revoke all on function public.desk_reject_proposal_snapshot_mutation()
  from public, anon, authenticated, service_role, desk_maintenance;
revoke all on function public.desk_capture_proposal_snapshot(uuid, uuid, integer, text)
  from public, anon, authenticated, service_role, desk_maintenance;
revoke all on function public.desk_proposal_snapshot_on_refresh()
  from public, anon, authenticated, service_role, desk_maintenance;
revoke all on function public.desk_read_prev_proposal_snapshot(uuid, date)
  from public, anon, authenticated, desk_maintenance;
grant execute on function public.desk_read_prev_proposal_snapshot(uuid, date) to service_role;

commit;
