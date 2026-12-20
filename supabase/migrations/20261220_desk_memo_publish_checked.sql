-- Phase 4 Task 4 (review round 3): publish an API-drafted memo only if the workspace's current call
-- snapshot is still the one the memo was built from. The workspace row lock is the same lock
-- desk_publish_run takes (FOR UPDATE), so an EOD run cannot be published between this check and
-- the memo insert: a stale draft raises [DESK_CONFLICT] instead of replacing a newer session's memo.
-- Apply after 20261217_desk_memos.sql. Idempotent.
begin;

create or replace function public.desk_publish_memo_checked(
  p_workspace_id uuid,
  p_payload jsonb,
  p_expected_snapshot_id uuid
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_ws   public.workspaces%rowtype;
  v_snap public.call_snapshots%rowtype;
  v_run_as_of date;
begin
  if p_workspace_id is null or p_expected_snapshot_id is null
     or p_payload is null or jsonb_typeof(p_payload) <> 'object' then
    raise exception '[DESK_VALIDATION] desk_publish_memo_checked requires workspace_id, payload and expected snapshot'
      using errcode = '22023';
  end if;

  select * into v_ws from public.workspaces where id = p_workspace_id for update;
  if not found then
    raise exception '[DESK_NOT_FOUND] Unknown workspace_id: %', p_workspace_id using errcode = 'P0002';
  end if;

  -- Same selection as desk_read_calls with no as_of: the current policy's latest snapshot.
  select * into v_snap
  from public.call_snapshots
  where workspace_id = p_workspace_id and policy_id = v_ws.current_policy_id
  order by as_of desc, created_at desc, id asc
  limit 1;

  if found then
    select r.as_of into v_run_as_of
    from public.desk_runs r
    where r.workspace_id = p_workspace_id and r.id = v_snap.run_id;
  end if;

  if v_snap.id is null
     or v_snap.id <> p_expected_snapshot_id
     -- The snapshot's run must be the workspace's current run, for the same session: a later run
     -- that moved the pointer (with or without its own snapshot) makes this memo stale.
     or v_ws.source_run_id is distinct from v_snap.run_id
     or v_run_as_of is distinct from v_snap.as_of
     or v_snap.run_id::text is distinct from (p_payload->>'run_id')
     or v_snap.policy_id::text is distinct from (p_payload->>'policy_id')
     or v_snap.as_of::text is distinct from (p_payload->>'as_of') then
    raise exception '[DESK_CONFLICT] session_changed: the current call snapshot is not the one this memo was built from'
      using errcode = '55000';
  end if;

  return public.desk_publish_memo(p_workspace_id, p_payload);
end;
$$;

revoke all on function public.desk_publish_memo_checked(uuid, jsonb, uuid)
  from public, anon, authenticated, desk_maintenance;
grant execute on function public.desk_publish_memo_checked(uuid, jsonb, uuid) to service_role;
alter function public.desk_publish_memo_checked(uuid, jsonb, uuid) owner to desk_owner;

commit;
