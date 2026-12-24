-- Open work after an approval, one open batch per proposal, discard a draft, decide a rejected proposal again.
-- Apply before the API and web that use desk_discard_batch / desk_reopen_proposal. Idempotent.
begin;

-- A new policy used to leave every other open proposal on the replaced policy ("based on a stale policy version") until
-- the next end-of-day run, and drafts that could be neither submitted nor removed. Now, in the approval transaction:
-- batches built on the replaced policy are closed (their decisions stay), and every open proposal whose current ratio
-- is the same in the new policy moves to it.
create or replace function public.desk_after_policy_change()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_system_actor_id constant uuid := '00000000-0000-0000-0000-000000000001'::uuid;
  v_request_id      uuid := pg_catalog.gen_random_uuid();
  v_approved_batch  uuid;
  v_batch           record;
  v_closed          integer := 0;
  v_moved           integer := 0;
begin
  select batch_id into v_approved_batch
  from public.policy_versions
  where workspace_id = new.id and id = new.current_policy_id;

  for v_batch in
    select b.id, b.status, b.revision
    from public.batches b
    where b.workspace_id = new.id
      and b.status in ('draft', 'submitted')
      and b.base_policy_id <> new.current_policy_id
      and b.id is distinct from v_approved_batch
    order by b.id
    for update of b
  loop
    update public.batches
    set status = 'invalidated', revision = v_batch.revision + 1, updated_at = now()
    where workspace_id = new.id and id = v_batch.id;

    if v_batch.status = 'submitted' then
      update public.proposals p
      set status = 'decided', updated_at = now()
      from public.batch_items bi
      where bi.workspace_id = new.id and bi.batch_id = v_batch.id
        and p.workspace_id = bi.workspace_id and p.id = bi.proposal_id
        and p.status = 'submitted'
        and not exists (
          select 1 from public.batch_items own
          where own.workspace_id = new.id and own.batch_id = v_approved_batch and own.proposal_id = p.id
        );
    end if;

    perform public.desk_append_audit(new.id, jsonb_build_object(
      'entity_type', 'batch', 'entity_id', v_batch.id::text, 'action', 'batch_invalidated',
      'actor_id', v_system_actor_id::text, 'actor_role', 'system',
      'before_state', jsonb_build_object('status', v_batch.status, 'revision', v_batch.revision),
      'after_state', jsonb_build_object('status', 'invalidated', 'revision', v_batch.revision + 1,
                                        'policy_id', new.current_policy_id::text),
      'reason', 'a newer policy was approved', 'request_id', v_request_id::text));
    v_closed := v_closed + 1;
  end loop;

  update public.proposals p
  set base_policy_id = new.current_policy_id, updated_at = now()
  where p.workspace_id = new.id
    and p.status in ('proposed', 'decided')
    and p.base_policy_id = old.current_policy_id
    and p.current_ratio_pct = coalesce((
      select pi.ratio_pct from public.policy_items pi
      where pi.workspace_id = new.id and pi.policy_id = new.current_policy_id and pi.ticker = p.ticker), 0);
  get diagnostics v_moved = row_count;

  if v_moved > 0 or v_closed > 0 then
    perform public.desk_append_audit(new.id, jsonb_build_object(
      'entity_type', 'policy_version', 'entity_id', new.current_policy_id::text, 'action', 'open_proposals_moved',
      'actor_id', v_system_actor_id::text, 'actor_role', 'system',
      'before_state', jsonb_build_object('policy_id', old.current_policy_id::text),
      'after_state', jsonb_build_object('policy_id', new.current_policy_id::text,
                                        'proposals_moved', v_moved, 'batches_closed', v_closed),
      'reason', 'open proposals continue on the approved policy', 'request_id', v_request_id::text));
  end if;
  return null;
end;
$$;
alter function public.desk_after_policy_change() owner to desk_owner;
revoke all on function public.desk_after_policy_change() from public, anon, authenticated, service_role;

-- A proposal sat in two draft batches: approving one left the other as a dead end.
create or replace function public.desk_one_open_batch_per_proposal()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_other  uuid;
  v_ticker text;
begin
  select b.id, p.ticker into v_other, v_ticker
  from public.batch_items bi
  join public.batches b on b.workspace_id = bi.workspace_id and b.id = bi.batch_id
  join public.proposals p on p.workspace_id = bi.workspace_id and p.id = bi.proposal_id
  where bi.workspace_id = new.workspace_id
    and bi.proposal_id = new.proposal_id
    and bi.batch_id <> new.batch_id
    and b.status in ('draft', 'submitted')
  limit 1;
  if found then
    raise exception '[DESK_CONFLICT] % is already in batch %. Submit or discard that batch first.', v_ticker, left(v_other::text, 8)
      using errcode = '55000';
  end if;
  return new;
end;
$$;
alter function public.desk_one_open_batch_per_proposal() owner to desk_owner;
revoke all on function public.desk_one_open_batch_per_proposal() from public, anon, authenticated, service_role;

do $$
begin
  if not exists (select 1 from pg_catalog.pg_trigger where tgrelid = 'public.workspaces'::regclass
                 and tgname = 'trg_desk_after_policy_change' and not tgisinternal) then
    create trigger trg_desk_after_policy_change
      after update of current_policy_id on public.workspaces
      for each row
      when (old.current_policy_id is not null and new.current_policy_id is not null
            and old.current_policy_id is distinct from new.current_policy_id)
      execute function public.desk_after_policy_change();
  end if;
  if not exists (select 1 from pg_catalog.pg_trigger where tgrelid = 'public.batch_items'::regclass
                 and tgname = 'trg_desk_one_open_batch' and not tgisinternal) then
    create trigger trg_desk_one_open_batch
      before insert on public.batch_items
      for each row execute function public.desk_one_open_batch_per_proposal();
  end if;
end
$$;

-- Shared by the two maker actions below: an active demo workspace, locked, and a maker of it.
create or replace function public.desk_lock_for_maker(p_workspace_id uuid, p_actor_id uuid)
returns uuid
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_ws public.workspaces%rowtype;
begin
  select * into v_ws from public.workspaces where id = p_workspace_id for update;
  if not found then
    raise exception '[DESK_NOT_FOUND] Unknown workspace_id: %', p_workspace_id using errcode = 'P0002';
  end if;
  if v_ws.kind = 'system' then
    raise exception '[DESK_FORBIDDEN] System workspace is never browser-writable' using errcode = '42501';
  end if;
  if v_ws.retired_at is not null then
    raise exception '[DESK_CONFLICT] Workspace % is retired and read-only', p_workspace_id using errcode = '55000';
  end if;
  if not exists (select 1 from public.workspace_members
                 where workspace_id = p_workspace_id and user_id = p_actor_id and role = 'maker') then
    raise exception '[DESK_FORBIDDEN] This action requires the maker role' using errcode = '42501';
  end if;
  return v_ws.current_policy_id;
end;
$$;
alter function public.desk_lock_for_maker(uuid, uuid) owner to desk_owner;
revoke all on function public.desk_lock_for_maker(uuid, uuid) from public, anon, authenticated, service_role;

-- The maker removes their own draft. Its decisions stay and can go into another batch. A retry returns the same batch.
create or replace function public.desk_discard_batch(
  p_workspace_id uuid, p_actor_id uuid, p_batch_id uuid, p_expected_revision integer, p_request_id uuid default null
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_batch public.batches%rowtype;
begin
  perform public.desk_lock_for_maker(p_workspace_id, p_actor_id);
  select * into v_batch from public.batches
  where workspace_id = p_workspace_id and id = p_batch_id for update;
  if not found then
    raise exception '[DESK_NOT_FOUND] Batch % not found', p_batch_id using errcode = 'P0002';
  end if;
  if v_batch.maker_id <> p_actor_id then
    raise exception '[DESK_FORBIDDEN] Only the maker who created this batch can discard it' using errcode = '42501';
  end if;
  if v_batch.status = 'invalidated' and v_batch.revision = p_expected_revision + 1 then
    return to_jsonb(v_batch);
  end if;
  if v_batch.status <> 'draft' then
    raise exception '[DESK_CONFLICT] Only a draft batch can be discarded (status=%)', v_batch.status using errcode = '55000';
  end if;
  if v_batch.revision is distinct from p_expected_revision then
    raise exception '[DESK_CONFLICT] Stale batch revision: expected %, actual %', p_expected_revision, v_batch.revision
      using errcode = '55000';
  end if;

  update public.batches
  set status = 'invalidated', revision = revision + 1, updated_at = now()
  where workspace_id = p_workspace_id and id = p_batch_id
  returning * into v_batch;
  perform public.desk_append_audit(p_workspace_id, jsonb_build_object(
    'entity_type', 'batch', 'entity_id', v_batch.id::text, 'action', 'batch_discarded',
    'actor_id', p_actor_id::text, 'actor_role', 'maker',
    'before_state', jsonb_build_object('status', 'draft', 'revision', p_expected_revision),
    'after_state', jsonb_build_object('status', 'invalidated', 'revision', v_batch.revision),
    'reason', 'discarded by its maker',
    'request_id', coalesce(p_request_id, pg_catalog.gen_random_uuid())::text));
  return to_jsonb(v_batch);
end;
$$;

-- After the checker rejected a batch, the maker can decide its proposals again the same day.
create or replace function public.desk_reopen_proposal(
  p_workspace_id uuid, p_actor_id uuid, p_proposal_id uuid, p_expected_revision integer, p_request_id uuid default null
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_policy_id uuid;
  v_ratio     numeric(5, 2);
  v_prop      public.proposals%rowtype;
begin
  v_policy_id := public.desk_lock_for_maker(p_workspace_id, p_actor_id);
  select * into v_prop from public.proposals
  where workspace_id = p_workspace_id and id = p_proposal_id for update;
  if not found then
    raise exception '[DESK_NOT_FOUND] Proposal % not found', p_proposal_id using errcode = 'P0002';
  end if;
  if v_prop.revision is distinct from p_expected_revision or exists (
    select 1 from public.proposals p
    where p.workspace_id = p_workspace_id and p.ticker = v_prop.ticker and p.revision > v_prop.revision
  ) then
    raise exception '[DESK_CONFLICT] A newer proposal exists for %', v_prop.ticker using errcode = '55000';
  end if;
  if v_prop.status = 'proposed' then
    return to_jsonb(v_prop);
  end if;
  if v_prop.status <> 'rejected' then
    raise exception '[DESK_CONFLICT] Only a rejected proposal can be reopened (status=%)', v_prop.status
      using errcode = '55000';
  end if;
  select coalesce((select ratio_pct from public.policy_items
                   where workspace_id = p_workspace_id and policy_id = v_policy_id and ticker = v_prop.ticker), 0)
  into v_ratio;
  if v_ratio <> v_prop.current_ratio_pct then
    raise exception '[DESK_CONFLICT] The approved ratio of % changed since this proposal; the next refresh brings a new one',
      v_prop.ticker using errcode = '55000';
  end if;

  update public.proposals
  set status = 'proposed', base_policy_id = v_policy_id, updated_at = now()
  where workspace_id = p_workspace_id and id = p_proposal_id
  returning * into v_prop;
  perform public.desk_append_audit(p_workspace_id, jsonb_build_object(
    'entity_type', 'proposal', 'entity_id', v_prop.id::text, 'action', 'proposal_reopened',
    'actor_id', p_actor_id::text, 'actor_role', 'maker',
    'before_state', jsonb_build_object('status', 'rejected', 'revision', v_prop.revision),
    'after_state', jsonb_build_object('status', 'proposed', 'revision', v_prop.revision),
    'reason', 'the maker decides again after a rejection',
    'request_id', coalesce(p_request_id, pg_catalog.gen_random_uuid())::text));
  return to_jsonb(v_prop);
end;
$$;

alter function public.desk_discard_batch(uuid, uuid, uuid, integer, uuid) owner to desk_owner;
alter function public.desk_reopen_proposal(uuid, uuid, uuid, integer, uuid) owner to desk_owner;
revoke all on function public.desk_discard_batch(uuid, uuid, uuid, integer, uuid) from public, anon, authenticated;
revoke all on function public.desk_reopen_proposal(uuid, uuid, uuid, integer, uuid) from public, anon, authenticated;
grant execute on function public.desk_discard_batch(uuid, uuid, uuid, integer, uuid) to service_role;
grant execute on function public.desk_reopen_proposal(uuid, uuid, uuid, integer, uuid) to service_role;

-- The API calls these two through PostgREST.
notify pgrst, 'reload schema';

commit;
