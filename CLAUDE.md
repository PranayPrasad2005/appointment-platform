# Appointment Platform

Multi-tenant appointment and customer-engagement platform: web dashboard, WhatsApp chat and voice agents, n8n workflows, email.
Full design: `docs/design.md` (read the relevant section before starting a phase). Build order: the 8 phases in its roadmap.
Current state: Phase 1 (foundation) done. Next: Phase 2 (auth and email).

## Stack
- Backend: Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 with row-level security, Redis. Modular monolith in `backend/app`.
- Frontend (from Phase 3): TypeScript, Next.js.
- Local infra: `docker compose up -d postgres redis`.

## Commands
- Migrate: `cd backend && alembic upgrade head`
- Run API: `cd backend && uvicorn app.main:app --reload`
- Tests: `cd backend && pytest -q` (needs `TEST_OWNER_URL=postgresql+psycopg://owner:owner_password@localhost:5432/platform_test`)
- Lint: `cd backend && ruff check .` (rules in `backend/ruff.toml`; CI pins the Ruff version)
- CI: `.github/workflows/ci.yml` runs lint, pytest against a pgvector/pg16 service, and a Docker build of `backend/` on every push and PR.

## Rules
- All tenant data access goes through `tenant_session()` in `app/db.py`. The app connects as `app_user`, never as the owner or a superuser.
- Every new tenant table: `tenant_id`, `UNIQUE (tenant_id, id)`, an RLS policy with USING and WITH CHECK, grants to app_user, and a cross-tenant test.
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
