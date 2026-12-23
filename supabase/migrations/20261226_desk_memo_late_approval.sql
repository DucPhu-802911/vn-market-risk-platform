-- The daily memo follows its call snapshot when the policy was approved after the session (audit M11).
-- desk_publish_memo refused every policy approved after the memo date, so a batch approved between midnight and
-- the EOD run left the memo one session behind the proposals and calls. The rest of the function is unchanged.
-- Idempotent.
begin;

create or replace function public.desk_publish_memo(
  p_workspace_id uuid,
  p_payload jsonb
)
returns jsonb
language plpgsql
security definer
set search_path = pg_catalog, public
as $$
declare
  v_system_actor_id   constant uuid := '00000000-0000-0000-0000-000000000001'::uuid;
  v_ws                public.workspaces%rowtype;
  v_run               public.desk_runs%rowtype;
  v_policy            public.policy_versions%rowtype;
  v_policy_approved_date date;
  v_active_demo_id    uuid;
  v_as_of             date;
  v_run_id            uuid;
  v_policy_id         uuid;
  v_source_kind       text;
  v_title             text;
  v_sections          jsonb;
  v_rendered_markdown text;
  v_citations         jsonb;
  v_allowed_numbers   jsonb;
  v_guard_meta        jsonb;
  v_prompt_hash       text;
  v_actor_id          uuid;
  v_actor_role        text;
  v_member_role       text;
  v_edit_note         text;
  v_request_id        uuid;
  v_idempotency_key   uuid;
  v_req_fingerprint   jsonb;
  v_payload_hash      text;
  v_idem              public.desk_transition_idempotency%rowtype;
  v_protected         public.memos%rowtype;
  v_existing          public.memos%rowtype;
  v_sup               public.memos%rowtype;
  v_sup_updated       public.memos%rowtype;
  v_sup_rev           public.memo_revisions%rowtype;
  v_sup_old_status    text;
  v_sup_old_rev       integer;
  v_sup_event_id      uuid;
  v_superseded_ids    text[] := array[]::text[];
  v_audit_event_ids   text[] := array[]::text[];
  v_new_memo_id       uuid := pg_catalog.gen_random_uuid();
  v_memo              public.memos%rowtype;
  v_rev               public.memo_revisions%rowtype;
  v_event_id          uuid;
  v_response          jsonb;
begin
  if p_workspace_id is null or p_payload is null or jsonb_typeof(p_payload) <> 'object' then
    raise exception '[DESK_VALIDATION] desk_publish_memo requires workspace_id and a JSON object payload'
      using errcode = '22023';
  end if;

  select *
  into v_ws
  from public.workspaces
  where id = p_workspace_id
  for update;

  if not found then
    raise exception '[DESK_NOT_FOUND] Unknown workspace_id: %', p_workspace_id
      using errcode = 'P0002';
  end if;

  if v_ws.retired_at is not null then
    select id
    into v_active_demo_id
    from public.workspaces
    where kind = 'demo'
      and retired_at is null
    order by generation desc, id asc
    limit 1;

    raise exception '[DESK_CONFLICT] Workspace % is retired and cannot accept published memos', p_workspace_id
      using errcode = '55000',
            hint = case
              when v_active_demo_id is not null then 'active_workspace_id=' || v_active_demo_id::text
              else ''
            end;
  end if;

  begin
    v_request_id := coalesce(
      nullif(btrim(coalesce(p_payload->>'request_id', '')), '')::uuid,
      pg_catalog.gen_random_uuid()
    );
  exception when invalid_text_representation then
    raise exception '[DESK_VALIDATION] Invalid request_id UUID' using errcode = '22023';
  end;

  begin
    v_idempotency_key := case
      when p_payload ? 'idempotency_key' and p_payload->'idempotency_key' <> 'null'::jsonb
        then nullif(btrim(p_payload->>'idempotency_key'), '')::uuid
      else null
    end;
  exception when invalid_text_representation then
    raise exception '[DESK_VALIDATION] Invalid idempotency_key UUID' using errcode = '22023';
  end;

  begin
    v_as_of := (p_payload->>'as_of')::date;
  exception when invalid_text_representation or datetime_field_overflow then
    raise exception '[DESK_VALIDATION] Invalid or missing as_of date' using errcode = '22023';
  end;
  if v_as_of is null then
    raise exception '[DESK_VALIDATION] desk_publish_memo requires as_of date' using errcode = '22023';
  end if;

  begin
    v_run_id := coalesce(
      nullif(btrim(coalesce(p_payload->>'run_id', '')), '')::uuid,
      v_ws.source_run_id
    );
    v_policy_id := coalesce(
      nullif(btrim(coalesce(p_payload->>'policy_id', '')), '')::uuid,
      v_ws.current_policy_id
    );
  exception when invalid_text_representation then
    raise exception '[DESK_VALIDATION] Invalid run_id or policy_id UUID' using errcode = '22023';
  end;

  if v_run_id is null or v_policy_id is null then
    raise exception '[DESK_VALIDATION] desk_publish_memo requires run_id and policy_id' using errcode = '22023';
  end if;

  select *
  into v_run
  from public.desk_runs
  where workspace_id = p_workspace_id
    and id = v_run_id;

  if not found then
    raise exception '[DESK_NOT_FOUND] Unknown run_id % in workspace %', v_run_id, p_workspace_id
      using errcode = 'P0002';
  end if;

  if v_run.as_of > v_as_of then
    raise exception '[DESK_VALIDATION] Run as_of (%) exceeds memo cutoff as_of (%)', v_run.as_of, v_as_of
      using errcode = '22023';
  end if;

  select *
  into v_policy
  from public.policy_versions
  where workspace_id = p_workspace_id
    and id = v_policy_id;

  if not found then
    raise exception '[DESK_NOT_FOUND] Unknown policy_id % in workspace %', v_policy_id, p_workspace_id
      using errcode = 'P0002';
  end if;

  if v_policy.as_of > v_as_of then
    raise exception '[DESK_VALIDATION] Policy effective date as_of (%) exceeds memo cutoff as_of (%)',
      v_policy.as_of, v_as_of
      using errcode = '22023';
  end if;

  v_policy_approved_date := (v_policy.approved_at at time zone 'Asia/Ho_Chi_Minh')::date;
  -- A run of the last closed session may start after midnight, when a checker has already approved a new batch.
  -- The published call snapshot of the same run, session and policy proves that run was accepted as live state.
  if v_policy_approved_date > v_as_of and not exists (
    select 1
    from public.call_snapshots cs
    where cs.workspace_id = p_workspace_id
      and cs.run_id = v_run_id
      and cs.policy_id = v_policy_id
      and cs.as_of = v_as_of
      and v_policy.source_kind = 'approved_batch'
  ) then
    raise exception '[DESK_VALIDATION] Policy approval business date (%) exceeds memo cutoff as_of (%)',
      v_policy_approved_date, v_as_of
      using errcode = '22023';
  end if;

  v_source_kind := coalesce(nullif(public.desk_strip_ws(coalesce(p_payload->>'source_kind', '')), ''), 'deterministic_template');
  if v_source_kind not in ('deterministic_template', 'gemini') then
    raise exception '[DESK_VALIDATION] desk_publish_memo source_kind must be deterministic_template or gemini'
      using errcode = '22023';
  end if;

  v_title := nullif(public.desk_strip_ws(coalesce(p_payload->>'title', '')), '');
  v_sections := coalesce(p_payload->'sections', '[]'::jsonb);
  v_rendered_markdown := nullif(public.desk_strip_ws(coalesce(p_payload->>'rendered_markdown', '')), '');
  v_citations := coalesce(p_payload->'citations', '[]'::jsonb);
  v_allowed_numbers := coalesce(p_payload->'allowed_numbers', '[]'::jsonb);
  if p_payload ? 'guard_meta' then
    v_guard_meta := public.desk_validate_memo_guard_meta(p_payload->'guard_meta');
  else
    v_guard_meta := public.desk_validate_memo_guard_meta(jsonb_build_object('source', v_source_kind));
  end if;
  v_prompt_hash := nullif(public.desk_strip_ws(coalesce(p_payload->>'prompt_hash', '')), '');
  v_edit_note := nullif(public.desk_strip_ws(coalesce(p_payload->>'edit_note', '')), '');

  if v_title is null or v_rendered_markdown is null or v_prompt_hash is null then
    raise exception '[DESK_VALIDATION] desk_publish_memo requires non-empty title, rendered_markdown, and prompt_hash'
      using errcode = '22023';
  end if;

  v_sections := public.desk_validate_memo_sections(v_sections);
  v_citations := public.desk_validate_memo_citations(v_citations);
  v_allowed_numbers := public.desk_validate_memo_allowed_numbers(v_allowed_numbers);

  v_actor_role := coalesce(nullif(public.desk_strip_ws(coalesce(p_payload->>'actor_role', '')), ''), 'system');
  if v_actor_role not in ('system', 'maker', 'checker', 'maintenance') then
    raise exception '[DESK_VALIDATION] Unsupported actor_role for desk_publish_memo: %', v_actor_role
      using errcode = '22023';
  end if;

  begin
    v_actor_id := coalesce(
      nullif(btrim(coalesce(p_payload->>'actor_id', '')), '')::uuid,
      v_system_actor_id
    );
  exception when invalid_text_representation then
    raise exception '[DESK_VALIDATION] Invalid actor_id UUID' using errcode = '22023';
  end;

  if v_actor_role in ('maker', 'checker') then
    if v_ws.kind <> 'demo' then
      raise exception '[DESK_FORBIDDEN] System workspace is never browser-writable'
        using errcode = '42501';
    end if;
    select wm.role
    into v_member_role
    from public.workspace_members wm
    where wm.workspace_id = p_workspace_id
      and wm.user_id = v_actor_id;

    if not found or v_member_role <> v_actor_role then
      raise exception '[DESK_FORBIDDEN] Actor % does not hold role % in workspace %',
        v_actor_id, v_actor_role, p_workspace_id
        using errcode = '42501';
    end if;
  end if;

  if v_idempotency_key is not null then
    v_req_fingerprint := jsonb_build_object(
      'kind', 'publish_memo',
      'actor_id', v_actor_id::text,
      'actor_role', v_actor_role,
      'as_of', v_as_of::text,
      'run_id', v_run_id::text,
      'policy_id', v_policy_id::text,
      'source_kind', v_source_kind,
      'title', v_title,
      'sections', v_sections,
      'rendered_markdown', v_rendered_markdown,
      'citations', v_citations,
      'allowed_numbers', v_allowed_numbers,
      'guard_meta', v_guard_meta,
      'prompt_hash', v_prompt_hash,
      'edit_note', v_edit_note
    );
    v_payload_hash := encode(sha256(convert_to(v_req_fingerprint::text, 'UTF8')), 'hex');

    select *
    into v_idem
    from public.desk_transition_idempotency
    where workspace_id = p_workspace_id
      and idempotency_key = v_idempotency_key;

    if found then
      if v_idem.payload_hash <> v_payload_hash then
        raise exception '[DESK_CONFLICT] Idempotency key % was already used with a different payload', v_idempotency_key
          using errcode = '55000';
      end if;
      return v_idem.response || jsonb_build_object('replayed', true, 'status_code', 200);
    end if;
  end if;

  -- Demo protection: never overwrite a submitted, approved, or maker-edited memo for the same date.
  if v_ws.kind = 'demo' then
    select *
    into v_protected
    from public.memos
    where workspace_id = p_workspace_id
      and as_of = v_as_of
      and (
        status in ('submitted', 'approved')
        or (status in ('draft', 'rejected') and source_kind = 'maker_edit')
      )
    order by updated_at desc, id asc
    limit 1
    for update;

    if found then
      v_response := jsonb_build_object(
        'workspace_id', p_workspace_id::text,
        'memo_id', v_protected.id::text,
        'memo', to_jsonb(v_protected),
        'revision_id', null,
        'created', false,
        'skipped', true,
        'replayed', true,
        'status_code', 200,
        'skip_reason', 'existing_demo_memo_protected',
        'audit_event_ids', '[]'::jsonb,
        'request_id', v_request_id::text
      );
      if v_idempotency_key is not null then
        insert into public.desk_transition_idempotency (
          workspace_id, idempotency_key, command_kind, actor_id, payload_hash, response
        ) values (
          p_workspace_id, v_idempotency_key, 'publish_memo', v_actor_id, v_payload_hash, v_response
        );
      end if;
      return v_response;
    end if;
  end if;

  -- Check existing active memo for (workspace_id, as_of).
  select *
  into v_existing
  from public.memos
  where workspace_id = p_workspace_id
    and as_of = v_as_of
    and status in ('draft', 'submitted', 'approved')
  for update;

  if found then
    -- Exact content match -> idempotent replay with zero duplicate rows or audit events.
    if v_existing.run_id = v_run_id
       and v_existing.policy_id = v_policy_id
       and v_existing.source_kind = v_source_kind
       and v_existing.title = v_title
       and v_existing.sections = v_sections
       and v_existing.rendered_markdown = v_rendered_markdown
       and v_existing.citations = v_citations
       and v_existing.allowed_numbers = v_allowed_numbers
       and v_existing.guard_meta = v_guard_meta
       and v_existing.prompt_hash = v_prompt_hash then
      v_response := jsonb_build_object(
        'workspace_id', p_workspace_id::text,
        'memo_id', v_existing.id::text,
        'memo', to_jsonb(v_existing),
        'revision_id', null,
        'created', false,
        'skipped', false,
        'replayed', true,
        'status_code', 200,
        'skip_reason', null,
        'audit_event_ids', '[]'::jsonb,
        'request_id', v_request_id::text
      );
      if v_idempotency_key is not null then
        insert into public.desk_transition_idempotency (
          workspace_id, idempotency_key, command_kind, actor_id, payload_hash, response
        ) values (
          p_workspace_id, v_idempotency_key, 'publish_memo', v_actor_id, v_payload_hash, v_response
        );
      end if;
      return v_response;
    end if;
  end if;

  -- Supersede any prior unedited active draft and any non-protected rejected memos for the same date,
  -- recording an immutable memo_revisions row and memo_superseded audit event for each transition.
  for v_sup in
    select *
    from public.memos
    where workspace_id = p_workspace_id
      and as_of = v_as_of
      and (
        (v_existing.id is not null and id = v_existing.id)
        or status = 'rejected'
      )
    order by created_at asc, id asc
    for update
  loop
    v_sup_old_status := v_sup.status;
    v_sup_old_rev := v_sup.revision;

    update public.memos
    set status = 'superseded',
        revision = v_sup.revision + 1,
        updated_at = now()
    where workspace_id = p_workspace_id
      and id = v_sup.id
    returning * into v_sup_updated;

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
      edit_note
    ) values (
      p_workspace_id,
      v_sup_updated.id,
      v_sup_updated.revision,
      v_actor_id,
      v_actor_role,
      v_sup_updated.source_kind,
      v_sup_updated.sections,
      v_sup_updated.rendered_markdown,
      v_sup_updated.citations,
      v_sup_updated.guard_meta,
      'superseded by republished memo ' || v_new_memo_id::text
    )
    returning * into v_sup_rev;

    v_sup_event_id := public.desk_append_audit(
      p_workspace_id,
      jsonb_build_object(
        'entity_type', 'memo',
        'entity_id', v_sup_updated.id::text,
        'action', 'memo_superseded',
        'actor_id', v_actor_id::text,
        'actor_role', v_actor_role,
        'before_state', jsonb_build_object(
          'status', v_sup_old_status,
          'revision', v_sup_old_rev
        ),
        'after_state', jsonb_build_object(
          'status', 'superseded',
          'revision', v_sup_updated.revision,
          'revision_id', v_sup_rev.id::text,
          'superseded_by_memo_id', v_new_memo_id::text
        ),
        'reason', coalesce(v_edit_note, 'superseded by republished daily memo'),
        'request_id', v_request_id::text
      )
    );

    v_superseded_ids := array_append(v_superseded_ids, v_sup_updated.id::text);
    v_audit_event_ids := array_append(v_audit_event_ids, v_sup_event_id::text);
  end loop;

  insert into public.memos (
    workspace_id,
    id,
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
    maker_id
  ) values (
    p_workspace_id,
    v_new_memo_id,
    v_as_of,
    v_run_id,
    v_policy_id,
    1,
    'draft',
    v_source_kind,
    v_title,
    v_sections,
    v_rendered_markdown,
    v_citations,
    v_allowed_numbers,
    v_guard_meta,
    v_prompt_hash,
    null
  )
  returning * into v_memo;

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
    edit_note
  ) values (
    p_workspace_id,
    v_memo.id,
    1,
    v_actor_id,
    v_actor_role,
    v_source_kind,
    v_sections,
    v_rendered_markdown,
    v_citations,
    v_guard_meta,
    coalesce(v_edit_note, 'initial daily memo draft published')
  )
  returning * into v_rev;

  v_event_id := public.desk_append_audit(
    p_workspace_id,
    jsonb_build_object(
      'entity_type', 'memo',
      'entity_id', v_memo.id::text,
      'action', 'memo_published',
      'actor_id', v_actor_id::text,
      'actor_role', v_actor_role,
      'before_state', case
        when coalesce(array_length(v_superseded_ids, 1), 0) > 0 then jsonb_build_object(
          'superseded_memo_id', v_superseded_ids[1],
          'superseded_memo_ids', to_jsonb(v_superseded_ids)
        )
        else null
      end,
      'after_state', jsonb_build_object(
        'memo_id', v_memo.id::text,
        'revision_id', v_rev.id::text,
        'as_of', v_as_of::text,
        'run_id', v_run_id::text,
        'policy_id', v_policy_id::text,
        'revision', v_memo.revision,
        'status', v_memo.status,
        'source_kind', v_memo.source_kind,
        'title', v_memo.title,
        'prompt_hash', v_memo.prompt_hash,
        'section_count', jsonb_array_length(v_sections),
        'citation_count', jsonb_array_length(v_citations)
      ),
      'reason', coalesce(v_edit_note, 'daily risk memo published'),
      'request_id', v_request_id::text
    )
  );

  v_audit_event_ids := array_append(v_audit_event_ids, v_event_id::text);

  v_response := jsonb_build_object(
    'workspace_id', p_workspace_id::text,
    'memo_id', v_memo.id::text,
    'memo', to_jsonb(v_memo),
    'revision_id', v_rev.id::text,
    'created', true,
    'skipped', false,
    'replayed', false,
    'status_code', 201,
    'skip_reason', null,
    'audit_event_ids', to_jsonb(v_audit_event_ids),
    'request_id', v_request_id::text
  );

  if v_idempotency_key is not null then
    insert into public.desk_transition_idempotency (
      workspace_id, idempotency_key, command_kind, actor_id, payload_hash, response
    ) values (
      p_workspace_id, v_idempotency_key, 'publish_memo', v_actor_id, v_payload_hash, v_response
    );
  end if;

  return v_response;
end;
$$;
alter function public.desk_publish_memo(uuid, jsonb) owner to desk_owner;
revoke all on function public.desk_publish_memo(uuid, jsonb) from public, anon, authenticated;
grant execute on function public.desk_publish_memo(uuid, jsonb) to service_role;

commit;
