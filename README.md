# Appointment Platform

Phase 1 (foundation): FastAPI skeleton, PostgreSQL schema with row-level security, Docker Compose, CI.

## Run locally
    cp .env.example .env
    docker compose up -d postgres redis
    cd backend && pip install -r requirements.txt
    alembic upgrade head        # uses MIGRATE_DATABASE_URL (owner)
    uvicorn app.main:app --reload

## Tests
Need a PostgreSQL superuser URL: `TEST_OWNER_URL=postgresql+psycopg://postgres:pw@localhost:5432/platform_test pytest -q`

## Tenant isolation rule
The app connects as `app_user` (no RLS bypass). All tenant data access goes through `tenant_session(tenant_id)`.
