# Cadenor

Multi-tenant appointment and customer-engagement platform. Design: `docs/design.md`.

Cadenor is the product name. The repository (`appointment-platform`), the database (`platform`) and the Docker names do not follow it.

Done so far:
- **Phase 1 (foundation):** FastAPI skeleton, PostgreSQL with row-level security, Docker Compose, CI.
- **Phase 2 (auth and email):** global accounts with tenant memberships; signup, login (with tenant selection), refresh rotation, logout, email verification, password recovery; Argon2id; rate limits; a Redis-queued email worker with Resend and console providers.
- **Phase 3 (bookings):** booking engine, dashboard and public booking pages (`frontend/`), invitations and members.
- **Phase 4a (events and booking emails):** outbox publisher, confirmation and cancellation emails, owner notices, daily cleanup.
- **Phase 4b-1 (automation backend):** reminders, review requests, missed-visit emails and daily summaries, asked for through an internal API; one-click unsubscribe.
- **Phase 4b-2 (n8n):** n8n in Docker asks for those emails every few minutes, on a network that reaches only the internal API; emails to the operator when a workflow fails or n8n goes quiet.
- **Phase 5a (WhatsApp connection):** a webhook of its own receives messages through Meta's Cloud API, and the business answers with its booking link. One number per business; off by default. No AI, templates or inbox yet.

## Run locally
    docker compose up -d postgres redis
    cd backend
    pip install -r requirements.txt
    alembic upgrade head            # as the database owner
    uvicorn app.main:app --reload   # terminal 1
    python -m app.email.worker      # terminal 2: prints emails in development
    python -m app.publisher         # terminal 3: hands booking events to the worker
    cd .. && docker compose up -d --build internal-api n8n n8n-editor   # n8n on http://localhost:5678; first see SETUP.md 9k

Step-by-step instructions for Windows, with expected output and common errors: `SETUP.md`. How it works and why: `UNDERSTANDING.md`.

## Tests
    TEST_OWNER_URL=postgresql+psycopg://owner:owner_password@localhost:5432/platform_test pytest -q

They need PostgreSQL and Redis running, and use Redis database 15. The n8n workflows, with the real n8n: `python infra/n8n/check/run.py` (needs only Docker).

## Security rules in one line each
- The app connects as `app_user`, which cannot bypass RLS; every query runs in a transaction that names its tenant and/or user.
- Before login, the only way past RLS is the small set of `auth_*` functions, owned by the no-login role `auth_lookup`.
