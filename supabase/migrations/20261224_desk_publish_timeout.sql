-- desk_publish_run writes one full session (711 proposals with audit events, 5,000 call rows) in a
-- single transaction. On the live project it takes about 19 s, but PostgREST requests run under the
-- 8 s statement_timeout of the API roles, so the publish was cancelled (SQLSTATE 57014).
-- PostgREST applies a statement_timeout set on the function to the whole request transaction
-- (db-hoisted-tx-settings), so only this service_role batch call gets more time. Every other call
-- keeps the 8 s limit. The client waits a little longer: PUBLISH_TIMEOUT_SECONDS in
-- risk/desk/repository.py.
begin;

alter function public.desk_publish_run(uuid, jsonb, uuid, uuid) set statement_timeout = '120s';

commit;

-- PostgREST caches function settings with its schema; without a reload it keeps the old limit.
notify pgrst, 'reload schema';
