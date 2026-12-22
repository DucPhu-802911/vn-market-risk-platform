# Desk workflow API (Phase 3, Task 4)

> **Scope:** this page documents the Phase 3 Task 4 proposal/decision/batch transition API only.
> Job dispatch, nightly demo rotation, exports and the desk UI were added later: see
> `docs/data_contract.md` (export contract, lifecycle and demo sandbox), `docs/architecture.md` §4,
> and the README Phase 4 section for the memo API (`/api/desk/workspaces/{workspace_id}/memos...`).

Apply `supabase/migrations/20261214_desk_transitions.sql` after the existing
`20261213_desk_workflow.sql` migration. The earlier migration and schema bootstrap
are unchanged. A deployment bootstrapped from `supabase/schema.sql` also needs the
new migration. No migration is executed by the API.

The API uses server-side `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY`. Bearer
tokens are validated through Supabase Auth `/auth/v1/user`; workspace membership
determines maker/checker roles. JWT metadata cannot grant workflow permissions.
Visitors can read demo workspaces, including retained generations. System and
unknown workspaces are inaccessible. Retired generations reject mutations with
409 and the active workspace ID.

`GET /api/desk/session` returns actor, role, active workspace ID, generation and
demo login configuration. Configure `SUPABASE_ANON_KEY` with an anon JWT or
publishable key, plus `DESK_DEMO_MAKER_EMAIL`, `DESK_DEMO_MAKER_PASSWORD`,
`DESK_DEMO_CHECKER_EMAIL` and `DESK_DEMO_CHECKER_PASSWORD`. Only the intentionally
public demo passwords are displayed. Service and maintenance credentials must
never be used for those settings.

`scripts/setup_desk_demo_auth.py` provides `setup_demo_accounts`. It lists Auth
users with pagination, creates or confirms the two configured identities, and
assigns memberships in the active demo workspace using
`DESK_MAINTENANCE_DATABASE_URL`. This privileged setup runs separately from the
API. An explicit `--workspace-id` must name the active demo workspace; otherwise
setup resolves it from the database. `--dry-run` validates the email identities
without contacting Auth or PostgreSQL. Use dedicated demo identities, since setup
updates their passwords and confirms their email addresses.

All workspace endpoints are beneath `/api/desk/workspaces/{workspace_id}`:

| Endpoint | Purpose |
| --- | --- |
| `GET /proposals`, `/batches`, `/policies`, `/audit` | Cursor pages, default 100 and maximum 200 rows |
| `GET /policies/{policy_id}` | Immutable version and complete bounded policy items |
| `GET /calls` | Precomputed account page for the current policy; 202 while recomputing |
| `POST /proposals/{proposal_id}/decisions` | Maker approves or overrides with reason and expected revision |
| `POST /batches` | Maker groups decision IDs with base policy and run IDs |
| `POST /batches/{batch_id}/submit` | Maker submits the frozen decisions and base policy |
| `POST /batches/{batch_id}/review` | Different checker approves or rejects the expected revision |

Mutations require `Authorization: Bearer ...` and a UUID `Idempotency-Key`.
An exact retry returns the stored result with 200; changed payload under the same
key returns 409. Reads and errors use `Cache-Control: no-store`. Tokens in query
strings are rejected. Missing entities return 404, invalid decisions 422, stale
work 409 and unavailable dependencies 503.

PostgreSQL serializes transitions on the workspace row. It rechecks membership,
revisions, policy lineage and regulatory restrictions, including positive ratios
carried from the base policy. Missing evidence blocks risk increases. Unchanged
proposal carry-over preserves the decision and the batch's frozen run provenance;
changed evidence invalidates the batch through the existing refresh RPC.
Approval writes the full policy, switches the workspace pointer, queues call
recomputation and appends audit in one transaction. Bootstrap policy insertion
records a system calculation event, not checker approval. Rejection retains the
original decisions; the next proposal refresh creates linked revisions.

Call rows are sliced in PostgreSQL, never recomputed in HTTP requests. Cursors
bind to a snapshot; a changed snapshot returns 409 so pagination can restart.
An approval with no matching snapshot returns 202 without older account rows.
Job dispatch, nightly rotation, export registration and UI were added in later tasks (see the scope note above).

Tests use disposable PostgreSQL databases through `DESK_TEST_DATABASE_URL`.
The existing CI `test-desk-postgres` job runs `pytest tests/desk -v` against its
PostgreSQL service. Locally, database tests skip with an explicit reason when that
variable is absent; pure Python Auth, API and workflow tests remain runnable.

## First-time production setup

1. Apply every file in `supabase/migrations/` in order.
2. Create the single system workspace. Nothing else creates it, and the daily publish stops without it:
   `insert into public.workspaces (kind, generation) select 'system', 1 where not exists (select 1 from public.workspaces where kind = 'system');`
3. Publish the first session: `python scripts/build_desk_state.py`. It publishes the last
   closed session and refuses older data. To publish an earlier session on purpose, for example after an
   exchange holiday, add `--as-of YYYY-MM-DD`.
4. Give the maintenance role a login (`alter role desk_maintenance with login password '...'`) and
   store its session-pooler URL as the GitHub secret `DESK_MAINTENANCE_DATABASE_URL`. This login can
   run four functions and nothing else.
5. Create the first demo sandbox: `python scripts/reset_desk_sandbox.py`.
6. Create the two demo accounts. `scripts/setup_desk_demo_auth.py` writes `workspace_members`, which
   the maintenance login may not do, so run it with an administrator connection. The nightly reset
   copies the memberships to each new sandbox.
7. Set `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` as GitHub secrets, and the API variables listed
   at the top of this page on the API service, then redeploy it.
