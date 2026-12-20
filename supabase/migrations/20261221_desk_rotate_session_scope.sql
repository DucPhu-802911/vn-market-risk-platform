-- Phase 4 Task 4 (review round 5): desk_rotate_demo clones only the source run's session rows.
-- A same-day re-run with a narrower ticker set leaves the dropped tickers active under the older run;
-- the previous clone copied them under the new demo run, so the demo memo (which proves completeness
-- against the cloned count) would include tickers the latest run no longer proposes.
-- The cloned call snapshot must be the source run's own snapshot (same run and session), and the
-- rotation audit records the source run's proposal_refresh_completed row_count next to the source
-- run's live row count, so the API can prove the cloned session set complete (or refuse).
-- Apply after 20261220_desk_memo_publish_checked.sql. Idempotent.
begin;

create or replace function public.desk_rotate_demo(
  p_now timestamptz default null
)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_maint_actor_id     constant uuid := '00000000-0000-0000-0000-000000000001'::uuid;
  v_now                timestamptz := coalesce(p_now, now());
  v_ict_date           date := (v_now at time zone 'Asia/Ho_Chi_Minh')::date;
  v_request_id         uuid := pg_catalog.gen_random_uuid();
  v_sys_ws             public.workspaces%rowtype;
  v_sys_run            public.desk_runs%rowtype;
  v_sys_policy         public.policy_versions%rowtype;
  v_sys_book           public.loan_books%rowtype;
  v_sys_snap           public.call_snapshots%rowtype;
  v_sys_memo           public.memos%rowtype;
  v_has_sys_book       boolean := false;
  v_has_sys_snap       boolean := false;
  v_has_sys_memo       boolean := false;
  v_old_demo           public.workspaces%rowtype;
  v_has_old_demo       boolean := false;
  v_member_source_ws   uuid := null;
  v_next_gen           integer;
  v_new_ws_id          uuid;
  v_new_run_id         uuid;
  v_new_policy_id      uuid;
  v_new_book_id        uuid := null;
  v_new_snap_id        uuid := null;
  v_new_snap_hash      text := null;
  v_new_memo_id        uuid := null;
  v_cloned_memo_source text := null;
  v_cloned_props       integer := 0;
  v_src_refresh_rows   integer := null;
  v_src_session_rows   integer := 0;
  v_cloned_session     integer := 0;
begin
  -- Serialize concurrent demo rotations and retention purges across transactions.
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('desk_demo_lifecycle'));

  -- Lock the single system workspace to read a consistent snapshot.
  select *
  into v_sys_ws
  from public.workspaces
  where kind = 'system'
  for share;

  if not found then
    raise exception '[DESK_CONFLICT] System workspace is not initialized; cannot rotate demo sandbox'
      using errcode = '55000';
  end if;

  if v_sys_ws.current_policy_id is null then
    raise exception '[DESK_CONFLICT] System workspace has no current_policy_id; cannot rotate demo sandbox'
      using errcode = '55000';
  end if;

  select *
  into v_sys_policy
  from public.policy_versions
  where workspace_id = v_sys_ws.id
    and id = v_sys_ws.current_policy_id;

  if not found then
    raise exception '[DESK_CONFLICT] System current policy % not found; cannot rotate demo sandbox',
      v_sys_ws.current_policy_id
      using errcode = '55000';
  end if;

  if v_sys_ws.source_run_id is not null then
    select *
    into v_sys_run
    from public.desk_runs
    where workspace_id = v_sys_ws.id
      and id = v_sys_ws.source_run_id;
  end if;
  if v_sys_run.id is null then
    select *
    into v_sys_run
    from public.desk_runs
    where workspace_id = v_sys_ws.id
    order by as_of desc, created_at desc, id asc
    limit 1;
  end if;
  if v_sys_run.id is null then
    raise exception '[DESK_CONFLICT] System workspace has no desk_runs; cannot rotate demo sandbox'
      using errcode = '55000';
  end if;

  -- Lock current active demo workspace (if any) and check idempotency for this ICT rotation date.
  select *
  into v_old_demo
  from public.workspaces
  where kind = 'demo'
    and retired_at is null
  for update;
  v_has_old_demo := found;

  if v_has_old_demo then
    if exists (
      select 1
      from public.audit_log
      where workspace_id = v_old_demo.id
        and entity_type = 'workspace'
        and entity_id = v_old_demo.id
        and action = 'workspace_rotated_from_system'
        and after_state->>'rotation_date_ict' = v_ict_date::text
    ) then
      return v_old_demo.id;
    end if;
    v_member_source_ws := v_old_demo.id;
  else
    select id
    into v_member_source_ws
    from public.workspaces
    where kind = 'demo'
    order by generation desc, created_at desc, id asc
    limit 1;
  end if;

  select coalesce(max(generation), 0) + 1
  into v_next_gen
  from public.workspaces
  where kind = 'demo';

  -- Insert new demo workspace temporarily retired while cloning so uq_workspaces_active_demo holds
  -- and any mid-clone failure rolls back completely leaving the old demo workspace active.
  insert into public.workspaces (kind, created_at, retired_at, generation)
  values ('demo', v_now, v_now, v_next_gen)
  returning id into v_new_ws_id;

  -- Carry forward demo workspace_members (maker/checker) without falsifying decisions or approvals.
  if v_member_source_ws is not null then
    insert into public.workspace_members (workspace_id, user_id, role, created_at)
    select v_new_ws_id, wm.user_id, wm.role, v_now
    from public.workspace_members wm
    where wm.workspace_id = v_member_source_ws;
  end if;

  -- Clone latest system desk_run with new UUID and explicit provenance.
  insert into public.desk_runs (
    workspace_id,
    as_of,
    input_hash,
    evidence,
    data_mode,
    model_version,
    config_hash,
    created_at
  ) values (
    v_new_ws_id,
    v_sys_run.as_of,
    v_sys_run.input_hash,
    coalesce(v_sys_run.evidence, '{}'::jsonb) || jsonb_build_object(
      'source_workspace_id', v_sys_ws.id::text,
      'source_run_id', v_sys_run.id::text,
      'cloned_at', v_now
    ),
    v_sys_run.data_mode,
    v_sys_run.model_version,
    v_sys_run.config_hash,
    v_now
  )
  returning id into v_new_run_id;

  -- Clone system current policy as version 1 with source_kind = 'cloned_system' (never impersonates checker).
  -- Preserve v_sys_policy.approved_at so call-list causal checks for v_sys_policy.as_of stay valid after rotation.
  insert into public.policy_versions (
    workspace_id,
    version,
    parent_id,
    batch_id,
    as_of,
    approved_by,
    approved_at,
    source_kind
  ) values (
    v_new_ws_id,
    1,
    null,
    null,
    v_sys_policy.as_of,
    null,
    v_sys_policy.approved_at,
    'cloned_system'
  )
  returning id into v_new_policy_id;

  insert into public.policy_items (workspace_id, policy_id, exchange, ticker, ratio_pct)
  select v_new_ws_id, v_new_policy_id, pi.exchange, pi.ticker, pi.ratio_pct
  from public.policy_items pi
  where pi.workspace_id = v_sys_ws.id
    and pi.policy_id = v_sys_policy.id;

  -- Completeness evidence of the source run: what its proposal refresh recorded vs. what it holds now.
  select case when jsonb_typeof(a.after_state->'row_count') = 'number'
              then (a.after_state->>'row_count')::integer end
  into v_src_refresh_rows
  from public.audit_log a
  where a.workspace_id = v_sys_ws.id
    and a.entity_type = 'desk_run'
    and a.entity_id = v_sys_run.id
    and a.action = 'proposal_refresh_completed'
  order by a.created_at desc, a.event_id asc
  limit 1;
  select count(*)::integer
  into v_src_session_rows
  from public.proposals p
  where p.workspace_id = v_sys_ws.id
    and p.run_id = v_sys_run.id
    and p.as_of = v_sys_run.as_of
    and p.status <> 'superseded';

  -- Clone active system proposals as fresh 'proposed' revision 1 rows (no falsified demo decisions).
  insert into public.proposals (
    workspace_id,
    ticker,
    exchange,
    as_of,
    revision,
    supersedes_id,
    base_policy_id,
    run_id,
    action,
    current_ratio_pct,
    proposed_ratio_pct,
    p_ineligible_next,
    reasons,
    status,
    created_at,
    updated_at
  )
  select
    v_new_ws_id,
    p.ticker,
    p.exchange,
    p.as_of,
    1,
    null,
    v_new_policy_id,
    v_new_run_id,
    p.action,
    p.current_ratio_pct,
    p.proposed_ratio_pct,
    p.p_ineligible_next,
    p.reasons,
    'proposed',
    v_now,
    v_now
  from public.proposals p
  where p.workspace_id = v_sys_ws.id
    and p.status in ('proposed', 'decided', 'submitted')
    -- A row of the source run's own session that the source run did not re-issue was dropped by a
    -- later same-day refresh: it is stale and never enters the demo (rows of earlier sessions stay).
    and (p.run_id = v_sys_run.id or p.as_of < v_sys_run.as_of);
  get diagnostics v_cloned_props = row_count;
  -- The cloned rows of the source run's own session (what the demo memo covers).
  select count(*)::integer
  into v_cloned_session
  from public.proposals p
  where p.workspace_id = v_new_ws_id
    and p.run_id = v_new_run_id
    and p.as_of = v_sys_run.as_of;

  -- Clone system call snapshot + matching frozen synthetic loan book (if present).
  select *
  into v_sys_snap
  from public.call_snapshots
  where workspace_id = v_sys_ws.id
    and policy_id = v_sys_policy.id
    -- Only the source run's own snapshot: never pair one run's proposals with another run's calls.
    and run_id = v_sys_run.id
    and as_of = v_sys_run.as_of
  order by as_of desc, created_at desc, id asc
  limit 1;
  v_has_sys_snap := found;

  if v_has_sys_snap then
    select *
    into v_sys_book
    from public.loan_books
    where workspace_id = v_sys_ws.id
      and id = v_sys_snap.book_id;
    v_has_sys_book := found;
  else
    select *
    into v_sys_book
    from public.loan_books
    where workspace_id = v_sys_ws.id
    order by as_of desc, created_at desc, id asc
    limit 1;
    v_has_sys_book := found;
  end if;

  if v_has_sys_book then
    insert into public.loan_books (
      workspace_id,
      as_of,
      source_kind,
      seed,
      accounts,
      content_hash,
      created_at
    ) values (
      v_new_ws_id,
      v_sys_book.as_of,
      v_sys_book.source_kind,
      v_sys_book.seed,
      v_sys_book.accounts,
      v_sys_book.content_hash,
      v_now
    )
    returning id into v_new_book_id;
  end if;

  if v_has_sys_snap and v_new_book_id is not null then
    v_new_snap_hash := public.desk_call_snapshot_content_hash(
      v_new_ws_id,
      v_sys_snap.as_of,
      v_new_policy_id,
      1,
      v_sys_snap.ltv_basis,
      v_sys_snap.stress_sessions,
      v_sys_snap.data_mode,
      v_sys_snap.rows
    );

    insert into public.call_snapshots (
      workspace_id,
      as_of,
      policy_id,
      book_id,
      run_id,
      data_mode,
      rows,
      content_hash,
      ltv_basis,
      stress_sessions,
      source_content_hash,
      created_at
    ) values (
      v_new_ws_id,
      v_sys_snap.as_of,
      v_new_policy_id,
      v_new_book_id,
      v_new_run_id,
      v_sys_snap.data_mode,
      v_sys_snap.rows,
      v_new_snap_hash,
      v_sys_snap.ltv_basis,
      v_sys_snap.stress_sessions,
      v_sys_snap.content_hash,
      v_now
    )
    returning id into v_new_snap_id;
  end if;

  -- Clone latest system memo for v_sys_run.id + v_sys_policy.id as a fresh draft revision 1
  -- with maintenance provenance. Fail closed if an active memo for v_sys_run.id was generated under
  -- a different policy than v_sys_policy.id (never misrepresent the policy underlying memo figures).
  select *
  into v_sys_memo
  from public.memos
  where workspace_id = v_sys_ws.id
    and run_id = v_sys_run.id
    and policy_id = v_sys_policy.id
    and status in ('draft', 'submitted', 'approved')
  order by as_of desc, revision desc, created_at desc, id asc
  limit 1;
  v_has_sys_memo := found;

  if not v_has_sys_memo then
    select *
    into v_sys_memo
    from public.memos
    where workspace_id = v_sys_ws.id
      and run_id = v_sys_run.id
      and status in ('draft', 'submitted', 'approved')
    order by as_of desc, revision desc, created_at desc, id asc
    limit 1;

    if found and v_sys_memo.policy_id <> v_sys_policy.id then
      raise exception '[DESK_CONFLICT] System memo % references policy_id % which differs from current policy %; refusing to clone memo under mismatched policy',
        v_sys_memo.id, v_sys_memo.policy_id, v_sys_policy.id
        using errcode = '55000';
    end if;
  end if;

  if v_has_sys_memo then
    if v_sys_memo.policy_id <> v_sys_policy.id then
      raise exception '[DESK_CONFLICT] System memo % policy_id % does not match system current policy %',
        v_sys_memo.id, v_sys_memo.policy_id, v_sys_policy.id
        using errcode = '55000';
    end if;

    v_cloned_memo_source := case
      when v_sys_memo.source_kind = 'maker_edit' then 'deterministic_template'
      else v_sys_memo.source_kind
    end;

    insert into public.memos (
      workspace_id,
      as_of,
      run_id,
      policy_id,
      revision,
      status,
      source_kind,
      title,
      sections,
      rendered_markdown,
      citations,
      allowed_numbers,
      guard_meta,
      prompt_hash,
      maker_id,
      checker_id,
      checker_reason,
      created_at,
      updated_at,
      submitted_at,
      reviewed_at
    ) values (
      v_new_ws_id,
      v_sys_memo.as_of,
      v_new_run_id,
      v_new_policy_id,
      1,
      'draft',
      v_cloned_memo_source,
      v_sys_memo.title,
      v_sys_memo.sections,
      v_sys_memo.rendered_markdown,
      v_sys_memo.citations,
      v_sys_memo.allowed_numbers,
      v_sys_memo.guard_meta,
      v_sys_memo.prompt_hash,
      null,
      null,
      null,
      v_now,
      v_now,
      null,
      null
    )
    returning id into v_new_memo_id;

    insert into public.memo_revisions (
      workspace_id,
      memo_id,
      revision,
      editor_id,
      editor_role,
      source_kind,
      sections,
      rendered_markdown,
      citations,
      guard_meta,
      edit_note,
      created_at
    ) values (
      v_new_ws_id,
      v_new_memo_id,
      1,
      v_maint_actor_id,
      'maintenance',
      v_cloned_memo_source,
      v_sys_memo.sections,
      v_sys_memo.rendered_markdown,
      v_sys_memo.citations,
      v_sys_memo.guard_meta,
      'cloned from system memo ' || v_sys_memo.id::text,
      v_now
    );
  end if;

  -- Atomic active workspace swap: retire old demo workspace and activate new generation.
  if v_has_old_demo then
    update public.workspaces
    set retired_at = v_now
    where id = v_old_demo.id;

    -- Fail any open background jobs on the retiring demo workspace so recovery cron never wakes on them.
    update public.desk_jobs
    set status = 'failed',
        last_error = 'workspace retired during nightly demo rotation',
        updated_at = v_now
    where workspace_id = v_old_demo.id
      and status in ('queued', 'running');

    perform public.desk_append_audit(
      v_old_demo.id,
      jsonb_build_object(
        'entity_type', 'workspace',
        'entity_id', v_old_demo.id::text,
        'action', 'workspace_retired',
        'actor_id', v_maint_actor_id::text,
        'actor_role', 'maintenance',
        'before_state', jsonb_build_object('retired_at', null, 'generation', v_old_demo.generation),
        'after_state', jsonb_build_object(
          'retired_at', v_now,
          'generation', v_old_demo.generation,
          'replacement_workspace_id', v_new_ws_id::text,
          'replacement_generation', v_next_gen
        ),
        'reason', 'nightly demo sandbox rotation',
        'request_id', v_request_id::text,
        'created_at', v_now
      )
    );
  end if;

  update public.workspaces
  set retired_at = null,
      current_policy_id = v_new_policy_id,
      source_run_id = v_new_run_id
  where id = v_new_ws_id;

  -- Fresh audit genesis in new demo workspace (maintenance provenance; never impersonates checker/maker).
  perform public.desk_append_audit(
    v_new_ws_id,
    jsonb_build_object(
      'entity_type', 'workspace',
      'entity_id', v_new_ws_id::text,
      'action', 'workspace_rotated_from_system',
      'actor_id', v_maint_actor_id::text,
      'actor_role', 'maintenance',
      'before_state', null,
      'after_state', jsonb_build_object(
        'workspace_id', v_new_ws_id::text,
        'generation', v_next_gen,
        'rotation_date_ict', v_ict_date::text,
        'rotation_at', v_now,
        'source_workspace_id', v_sys_ws.id::text,
        'source_policy_id', v_sys_policy.id::text,
        'source_run_id', v_sys_run.id::text,
        'source_call_snapshot_id', case when v_has_sys_snap then v_sys_snap.id::text else null end,
        'source_call_snapshot_hash', case when v_has_sys_snap then v_sys_snap.content_hash else null end,
        'source_memo_id', case when v_has_sys_memo then v_sys_memo.id::text else null end,
        'cloned_policy_id', v_new_policy_id::text,
        'cloned_run_id', v_new_run_id::text,
        'cloned_book_id', case when v_new_book_id is not null then v_new_book_id::text else null end,
        'cloned_call_snapshot_id', case when v_new_snap_id is not null then v_new_snap_id::text else null end,
        'cloned_call_snapshot_hash', v_new_snap_hash,
        'cloned_memo_id', case when v_new_memo_id is not null then v_new_memo_id::text else null end,
        'cloned_proposal_count', v_cloned_props,
        'source_refresh_row_count', v_src_refresh_rows,
        'source_session_row_count', v_src_session_rows,
        'cloned_session_count', v_cloned_session,
        'previous_demo_workspace_id', case when v_has_old_demo then v_old_demo.id::text else null end
      ),
      'reason', 'nightly demo sandbox rotation from system state',
      'request_id', v_request_id::text,
      'created_at', v_now
    )
  );

  perform public.desk_append_audit(
    v_new_ws_id,
    jsonb_build_object(
      'entity_type', 'policy',
      'entity_id', v_new_policy_id::text,
      'action', 'policy_cloned_from_system',
      'actor_id', v_maint_actor_id::text,
      'actor_role', 'maintenance',
      'before_state', null,
      'after_state', jsonb_build_object(
        'policy_id', v_new_policy_id::text,
        'version', 1,
        'source_kind', 'cloned_system',
        'source_workspace_id', v_sys_ws.id::text,
        'source_policy_id', v_sys_policy.id::text
      ),
      'reason', 'cloned baseline policy from system workspace; not human approval',
      'request_id', v_request_id::text,
      'created_at', v_now
    )
  );

  if v_has_sys_memo and v_new_memo_id is not null then
    perform public.desk_append_audit(
      v_new_ws_id,
      jsonb_build_object(
        'entity_type', 'memo',
        'entity_id', v_new_memo_id::text,
        'action', 'memo_cloned_from_system',
        'actor_id', v_maint_actor_id::text,
        'actor_role', 'maintenance',
        'before_state', null,
        'after_state', jsonb_build_object(
          'memo_id', v_new_memo_id::text,
          'as_of', v_sys_memo.as_of::text,
          'revision', 1,
          'status', 'draft',
          'source_kind', v_cloned_memo_source,
          'source_workspace_id', v_sys_ws.id::text,
          'source_memo_id', v_sys_memo.id::text,
          'source_run_id', v_sys_run.id::text
        ),
        'reason', 'cloned daily memo from system workspace; not human approval',
        'request_id', v_request_id::text,
        'created_at', v_now
      )
    );
  end if;

  return v_new_ws_id;
end;
$$;

alter function public.desk_rotate_demo(timestamptz) owner to desk_owner;
revoke all on function public.desk_rotate_demo(timestamptz)
  from public, anon, authenticated, service_role;
grant execute on function public.desk_rotate_demo(timestamptz) to desk_maintenance;

commit;
