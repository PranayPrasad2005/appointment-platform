# Appointment Platform

Multi-tenant appointment and customer-engagement platform: web dashboard, WhatsApp chat and voice agents, n8n workflows, email.
Full design: `docs/design.md` (read the relevant section before starting a phase). Build order: the 8 phases in its roadmap.
Current state: Phase 1 (foundation) done. Phase 2 (auth and email) in progress: global identity (0002), signup/login/tenant selection (0003), refresh rotation with grace window and logout (0004), rate limits, email worker and logs (0005) done.

## Stack
- Backend: Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 with row-level security, Redis. Modular monolith in `backend/app`.
- Frontend (from Phase 3): TypeScript, Next.js.
- Local infra: `docker compose up -d postgres redis`.

## Commands
- Migrate: `cd backend && alembic upgrade head`
- Run API: `cd backend && uvicorn app.main:app --reload`
- Tests: `cd backend && pytest -q` (needs `TEST_OWNER_URL=postgresql+psycopg://owner:owner_password@localhost:5432/platform_test`)
- Lint: `cd backend && ruff check .` (rules in `backend/ruff.toml`; CI pins the Ruff version)
- CI: `.github/workflows/ci.yml` runs lint, pytest against pgvector/pg16 and redis:7 services (tests use Redis DB 15), and a Docker build of `backend/` on every push and PR.

## Rules
- All tenant data access goes through `tenant_session()` in `app/db.py` (which also sets `app.user_id` when given); user-only work with no tenant (signup, reset) uses `user_session()`. The app connects as `app_user`, never as the owner or a superuser.
- Every new tenant table: `tenant_id`, `UNIQUE (tenant_id, id)`, an RLS policy with USING and WITH CHECK, grants to app_user, and a cross-tenant test.
- Identity is global: `users` has no `tenant_id`; access to a tenant is a row in `memberships`. A user row is visible only to that user (`app.user_id`) or to members of the current tenant. `app_user` cannot read `password_hash`.
- User-scoped tables (`auth_tokens`, `refresh_tokens`, `auth_email_log`): RLS on `user_id = app_current_user()` with USING and WITH CHECK, not the tenant policy; store only SHA-256 hashes of tokens; grant `app_user` only the columns it needs; add a test that another user cannot see the rows.
- `auth_lookup` functions are the only way around RLS before login (`auth_find_user`, `auth_user_tenants`, `auth_consume_token`, `auth_rotate_refresh`, `auth_revoke_refresh`): `SECURITY DEFINER`, owned by the `auth_lookup` role (NOLOGIN, NOBYPASSRLS, created in `infra/postgres/roles.sql`), `SET search_path = public, pg_temp`, EXECUTE revoked from PUBLIC and granted only to `app_user`, returning the minimal columns. `auth_lookup` reads tables only through policies `TO auth_lookup` and column grants. A new one needs a test in `tests/test_identity.py` (the definer check there lists them all).
- Schema changes only through new Alembic migrations; never edit an applied one.
- Email, WhatsApp and agent work runs in queue workers, never inside request handlers.
- Webhooks: verify signatures on the raw body, and make handlers idempotent.
- Secrets only in environment variables; never commit `.env`.
- Work one phase at a time; do not change working Phase 1 code without a reason stated first.
- A task is done only when `pytest -q` passes.

## For each phase, also deliver
- `SETUP.md` updated: exact Windows PowerShell steps to run what was added, expected output, common errors.
- `UNDERSTANDING.md` section for the phase: short explanation of each new file, how the request flows, and why.
- After each change, explain briefly what it does and why. The developer wants to understand every component.
