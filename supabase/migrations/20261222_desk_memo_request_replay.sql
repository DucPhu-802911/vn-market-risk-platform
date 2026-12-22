-- Phase 4 Task 4 follow-up: an API memo draft retried with the same Idempotency-Key replays the stored
-- result instead of rebuilding the memo. desk_publish_memo fingerprints the GENERATED content, so a
-- retry after new decisions, a new snapshot or a different generation compared unequal and returned
-- 409 for the same HTTP request. The key is now bound to the workspace, the caller and a hash of the
-- original request (desk_memo_request_keys, insert-only, removed with its idempotency row by the demo
-- purge); a stored result is looked up before anything is rebuilt, and the write path re-checks it
-- under the workspace row lock (atomic with the publish).
-- Apply after 20261221_desk_rotate_session_scope.sql. Idempotent.
begin;

create table if not exists public.desk_memo_request_keys (
  workspace_id    uuid        not null,
  idempotency_key uuid        not null,
  actor_id        uuid        not null,
  request_hash    text        not null check (request_hash ~ '^[0-9a-f]{64}$'),
  created_at      timestamptz not null default now(),
  primary key (workspace_id, idempotency_key),
  constraint fk_desk_memo_request_keys_idem foreign key (workspace_id, idempotency_key)
    references public.desk_transition_idempotency (workspace_id, idempotency_key) on delete cascade
);

alter table public.desk_memo_request_keys owner to desk_owner;
alter table public.desk_memo_request_keys enable row level security;
revoke all on table public.desk_memo_request_keys from public, anon, authenticated, service_role;
do $$
begin
  if not exists (select 1 from pg_trigger where tgrelid='public.desk_memo_request_keys'::regclass
                 and tgname='trg_desk_immutable_update' and not tgisinternal) then
    -- Insert-only; rows leave only with their idempotency row (whole-workspace demo purge).
    create trigger trg_desk_immutable_update before update on public.desk_memo_request_keys
      for each row execute function public.desk_reject_mutation();
  end if;
end;
$$;

-- Stored response of a memo draft request, or NULL when the key is unused (or was recorded before
-- request binding existed: the content fingerprint of desk_publish_memo then still applies).
-- A key used by another caller, for another command or with another request is a conflict.
create or replace function public.desk_memo_request_replay(
  p_workspace_id uuid,
  p_idempotency_key uuid,
  p_actor_id uuid,
  p_request_hash text
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_idem public.desk_transition_idempotency%rowtype;
  v_req  public.desk_memo_request_keys%rowtype;
begin
  if p_workspace_id is null or p_idempotency_key is null or p_actor_id is null
     or p_request_hash is null or p_request_hash !~ '^[0-9a-f]{64}$' then
    raise exception '[DESK_VALIDATION] desk_memo_request_replay requires workspace, key, actor and request hash'
      using errcode = '22023';
  end if;

  select * into v_idem
  from public.desk_transition_idempotency
  where workspace_id = p_workspace_id and idempotency_key = p_idempotency_key;

  if not found then
    return null;
  end if;
  if v_idem.command_kind <> 'publish_memo' or v_idem.actor_id <> p_actor_id then
    raise exception '[DESK_CONFLICT] Idempotency key % was already used with a different request', p_idempotency_key
      using errcode = '55000';
  end if;

  select * into v_req
  from public.desk_memo_request_keys
  where workspace_id = p_workspace_id and idempotency_key = p_idempotency_key;

  if not found then
    return null;
  end if;
  if v_req.actor_id <> p_actor_id or v_req.request_hash <> p_request_hash then
    raise exception '[DESK_CONFLICT] Idempotency key % was already used with a different request', p_idempotency_key
      using errcode = '55000';
  end if;
  return v_idem.response || jsonb_build_object('replayed', true, 'status_code', 200);
end;
$$;

-- desk_publish_memo_checked plus the request binding, under the workspace row lock.
create or replace function public.desk_publish_memo_requested(
  p_workspace_id uuid,
  p_payload jsonb,
  p_expected_snapshot_id uuid,
  p_request_hash text
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_key    uuid;
  v_actor  uuid;
  v_result jsonb;
begin
  if p_workspace_id is null or p_payload is null or jsonb_typeof(p_payload) <> 'object'
     or p_request_hash is null or p_request_hash !~ '^[0-9a-f]{64}$' then
    raise exception '[DESK_VALIDATION] desk_publish_memo_requested requires workspace, payload and request hash'
      using errcode = '22023';
  end if;
  begin
    v_key := nullif(btrim(coalesce(p_payload->>'idempotency_key', '')), '')::uuid;
    v_actor := nullif(btrim(coalesce(p_payload->>'actor_id', '')), '')::uuid;
  exception when invalid_text_representation then
    raise exception '[DESK_VALIDATION] Invalid idempotency_key or actor_id UUID' using errcode = '22023';
  end;
  if v_key is null or v_actor is null then
    raise exception '[DESK_VALIDATION] desk_publish_memo_requested requires idempotency_key and actor_id'
      using errcode = '22023';
  end if;

  -- Same lock desk_publish_memo_checked and desk_publish_run take: a concurrent retry of the same
  -- request waits here and then replays the first result.
  perform 1 from public.workspaces where id = p_workspace_id for update;
  if not found then
    raise exception '[DESK_NOT_FOUND] Unknown workspace_id: %', p_workspace_id using errcode = 'P0002';
  end if;

  v_result := public.desk_memo_request_replay(p_workspace_id, v_key, v_actor, p_request_hash);
  if v_result is not null then
    return v_result;
  end if;

  v_result := public.desk_publish_memo_checked(p_workspace_id, p_payload, p_expected_snapshot_id);

  -- desk_publish_memo recorded the key (created, replayed or protected): bind it to this request.
  insert into public.desk_memo_request_keys (workspace_id, idempotency_key, actor_id, request_hash)
  select p_workspace_id, v_key, v_actor, p_request_hash
  where exists (select 1 from public.desk_transition_idempotency
                where workspace_id = p_workspace_id and idempotency_key = v_key)
  on conflict (workspace_id, idempotency_key) do nothing;

  return v_result;
end;
$$;

revoke all on function public.desk_memo_request_replay(uuid, uuid, uuid, text)
  from public, anon, authenticated, desk_maintenance;
grant execute on function public.desk_memo_request_replay(uuid, uuid, uuid, text) to service_role;
alter function public.desk_memo_request_replay(uuid, uuid, uuid, text) owner to desk_owner;

revoke all on function public.desk_publish_memo_requested(uuid, jsonb, uuid, text)
  from public, anon, authenticated, desk_maintenance;
grant execute on function public.desk_publish_memo_requested(uuid, jsonb, uuid, text) to service_role;
alter function public.desk_publish_memo_requested(uuid, jsonb, uuid, text) owner to desk_owner;

commit;
