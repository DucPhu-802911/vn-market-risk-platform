-- Call list: how many accounts of the whole snapshot have each status, not only those on the page.
-- Apply after the API that knows `status_counts` is deployed (its response model rejects unknown fields). Idempotent.
begin;

create or replace function public.desk_read_calls(
  p_workspace_id uuid, p_as_of date default null,
  p_cursor jsonb default null, p_limit integer default 100
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_ws public.workspaces%rowtype;
  v_snap public.call_snapshots%rowtype;
  v_policy public.policy_versions%rowtype;
  v_job public.desk_jobs%rowtype;
  v_offset integer := 0;
  v_total integer;
  v_rows jsonb;
  v_counts jsonb;
  v_meta jsonb;
begin
  if p_limit is null or p_limit < 1 or p_limit > 200 then
    raise exception '[DESK_VALIDATION] Page limit must be within 1..200' using errcode='22023';
  end if;
  select * into v_ws from public.workspaces where id=p_workspace_id for share;
  if not found then
    raise exception '[DESK_NOT_FOUND] Workspace not found' using errcode='P0002';
  end if;
  if v_ws.kind <> 'demo' then
    raise exception '[DESK_FORBIDDEN] Only demo workspace reads are public' using errcode='42501';
  end if;
  select * into v_policy from public.policy_versions
    where workspace_id=p_workspace_id and id=v_ws.current_policy_id;
  v_meta := jsonb_build_object(
    'workspace_id', p_workspace_id, 'policy_id', v_ws.current_policy_id,
    'policy_version', v_policy.version, 'policy_source_kind', v_policy.source_kind,
    'limit', p_limit, 'synthetic', true);
  select * into v_snap from public.call_snapshots
    where workspace_id=p_workspace_id and policy_id=v_ws.current_policy_id
      and (p_as_of is null or as_of=p_as_of)
    order by as_of desc, created_at desc, id asc limit 1;
  if not found then
    if p_cursor is not null then
      raise exception '[DESK_CONFLICT] Call snapshot changed; restart pagination' using errcode='55000';
    end if;
    select * into v_job from public.desk_jobs
      where workspace_id=p_workspace_id and kind='recompute_calls'
        and payload->>'policy_id'=v_ws.current_policy_id::text
      order by created_at desc, id limit 1;
    return v_meta || jsonb_build_object('status','recomputing', 'items','[]'::jsonb,
      'as_of',p_as_of, 'ltv_basis',null, 'total_rows',0, 'next_cursor',null,
      'job_id',v_job.id, 'job_status',v_job.status);
  end if;
  if p_cursor is not null then
    if jsonb_typeof(p_cursor) <> 'object' or not (p_cursor ? 'snapshot_id' and p_cursor ? 'offset')
       or jsonb_typeof(p_cursor->'offset') <> 'number' or (p_cursor->>'offset') !~ '^[0-9]+$' then
      raise exception '[DESK_VALIDATION] Invalid call cursor' using errcode='22023';
    end if;
    begin
      v_offset := (p_cursor->>'offset')::integer;
    exception when numeric_value_out_of_range then
      raise exception '[DESK_VALIDATION] Invalid call offset' using errcode='22023';
    end;
    if p_cursor->>'snapshot_id' is distinct from v_snap.id::text then
      raise exception '[DESK_CONFLICT] Call snapshot changed; restart pagination' using errcode='55000';
    end if;
  end if;
  v_total := jsonb_array_length(v_snap.rows);
  select coalesce(jsonb_agg(elem order by ord), '[]'::jsonb) into v_rows from (
    select elem, ord from jsonb_array_elements(v_snap.rows) with ordinality as r(elem,ord)
      where ord > v_offset order by ord limit p_limit
  ) page;
  select jsonb_build_object(
      'now', coalesce(jsonb_object_agg(status, n) filter (where kind='now'), '{}'::jsonb),
      'stress', coalesce(jsonb_object_agg(status, n) filter (where kind='stress'), '{}'::jsonb))
    into v_counts from (
      select k.kind, k.status, count(*) as n
        from jsonb_array_elements(v_snap.rows) as r(elem)
        cross join lateral (values ('now', elem->>'status_now'), ('stress', elem->>'status_stress')) as k(kind, status)
        where k.status is not null group by k.kind, k.status
    ) counted;
  return v_meta || jsonb_build_object('status','ready', 'as_of',v_snap.as_of,
    'snapshot_id',v_snap.id, 'book_id',v_snap.book_id, 'run_id',v_snap.run_id,
    'data_mode',v_snap.data_mode, 'ltv_basis',v_snap.ltv_basis, 'items',v_rows, 'total_rows',v_total,
    'status_counts',v_counts,
    'next_cursor',case when v_offset::bigint+p_limit < v_total then
      jsonb_build_object('snapshot_id',v_snap.id, 'offset',v_offset::bigint+p_limit) else null end);
end;
$$;
alter function public.desk_read_calls(uuid, date, jsonb, integer) owner to desk_owner;
revoke all on function public.desk_read_calls(uuid, date, jsonb, integer) from public, anon, authenticated;
grant execute on function public.desk_read_calls(uuid, date, jsonb, integer) to service_role;

commit;
