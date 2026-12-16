# How Phase 1 works

## The idea in one paragraph
Many businesses (tenants) share one database. The biggest risk is one business seeing another's customers. Instead of trusting every query in application code to filter correctly, PostgreSQL itself refuses to show or change rows that belong to another tenant. That feature is called row-level security (RLS).

## Files and what each one does
| File | What it does | Why it matters |
| --- | --- | --- |
| `docker-compose.yml` | Starts PostgreSQL and Redis in containers | Same setup on every machine; nothing installed globally |
| `infra/postgres/roles.sql` | Creates `app_user`, a login that cannot bypass RLS | Superusers bypass RLS, so the app must never connect as one |
| `alembic/versions/0001_foundation.py` | Creates tables, indexes, policies, permissions | Migrations are versioned, repeatable changes to the database |
| `app/config.py` | Reads settings from environment variables | Passwords stay out of code |
| `app/db.py` | `tenant_session()`: opens a transaction and sets `app.tenant_id` | The single doorway to tenant data |
| `app/main.py` | FastAPI app with health checks | Lets deployment tools and you see whether it is alive and connected |
| `tests/test_tenant_isolation.py` | Tries to break isolation | If anyone weakens RLS later, these fail |
| `.github/workflows/ci.yml` | On every push and pull request: lint, tests against a fresh PostgreSQL, and a Docker image build | A pull request that breaks tenant isolation or the build cannot go unnoticed |

## How a tenant-scoped query runs
1. The API decides which tenant the request belongs to (later: from the logged-in user).
2. `tenant_session()` starts a transaction and runs `set_config('app.tenant_id', ..., true)`. The `true` means "only for this transaction", so a pooled connection cannot carry the tenant to the next request.
3. Every table has a policy: a row is visible only when its `tenant_id` equals `app_current_tenant()`.
4. With no tenant set, the function returns NULL, nothing matches, and you see zero rows. Failing closed is the safe default.
5. `WITH CHECK` blocks inserts and updates that would create a row for another tenant.

## Details worth knowing
- `FORCE ROW LEVEL SECURITY` makes policies apply even to the table's owner.
- Email is unique per tenant (`(tenant_id, lower(email))`), so two businesses can both have `owner@example.com`.
- Each table has a unique `(tenant_id, id)` pair. Later tables will reference it, so a booking can never point at another tenant's customer.
- `/health` says the process runs; `/health/ready` also checks the database. Deployment tools use both.
- Alembic runs as the owner (it needs to create tables); the app runs as `app_user` (it only reads and writes rows).

## Check yourself
1. Why must the app not connect as the owner or a superuser?
2. What would happen if `set_config` used `false` instead of `true`?
3. Which test would catch a policy missing `WITH CHECK`?
Answers: 1) they can bypass or ignore tenant rules; 2) the tenant id would stay on the connection and could leak into the next request; 3) `test_cannot_insert_row_for_another_tenant`.

# Phase 2 (in progress): decisions to remember

- **Single email worker until Phase 8.** On start, the worker puts back every job left in `queue:email:processing`. That is only safe when no other worker is in the middle of sending one. So the worker takes a Redis lock (`lock:email-worker`, 30-second TTL, renewed every 10 seconds) before it starts. A second worker logs an error and exits without touching the queue. To scale out, move to **Redis Streams consumer groups**. They track which consumer holds each message, so several workers can share the queue and reclaim each other's stuck messages safely.

