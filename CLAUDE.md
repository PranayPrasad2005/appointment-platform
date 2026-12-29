# Cadenor

Multi-tenant appointment and customer-engagement platform: web dashboard, WhatsApp chat and voice agents, n8n workflows, email.
Full design: `docs/design.md` (read the relevant section before starting a phase). Build order: the 8 phases in its roadmap.
Current state: Phase 1 (foundation), Phase 2 (auth and email, migrations 0002-0006) and Phase 3a (booking engine backend, migrations 0007-0012) done. Phase 3b (Next.js dashboard and public booking pages) in progress: step 1 (frontend foundation in `frontend/`), step 2a (app shell; settings, services and team screens; business switcher), step 2b (Today, calendar, bookings with drawer, new booking, customers), step 3 (public booking pages `/book/[slug]` and `/book/[slug]/manage`) step 4 (Playwright end-to-end tests in `frontend/e2e`) step 5 (invitations and members, migration 0013, `/accept-invite`) and step 6 (an existing user creates a new business, `/create-business`) done. Phase 4a (outbox publisher, booking emails, daily cleanup; migration 0014), Phase 4b-1 (automation backend: internal API, reminders, review requests, no-show emails, daily summary, unsubscribe; migration 0015) and Phase 4b-2 (n8n in Docker as the scheduler, operator alarms; migration 0016) done.

## Stack
- Backend: Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16 with row-level security, Redis. Modular monolith in `backend/app`.
- Frontend: `frontend/`, Next.js 16 (App Router, `src/proxy.ts` is the former middleware), TypeScript strict, Tailwind v4 on our own tokens, Radix primitives, TanStack Query, react-hook-form + zod, openapi-fetch. Node 24.15+. This Next.js differs from older versions: read `frontend/node_modules/next/dist/docs/` before using an API.
- Local infra: `docker compose up -d postgres redis`.

## Commands
- Install (with the venv active): `cd backend && pip install -r requirements-dev.txt` (app dependencies plus pinned pytest and Ruff; CI installs the same file, the Docker image only `requirements.txt`)
- Migrate: `cd backend && alembic upgrade head`
- Run API: `cd backend && uvicorn app.main:app --reload`
- Run email worker: `cd backend && python -m app.email.worker` (one at a time: it holds a Redis lock; `EMAIL_PROVIDER=console` prints emails)
- Run outbox publisher: `cd backend && python -m app.publisher` (any number at once; without it no booking email is sent). Cleanup by hand: `python -m app.publisher.cleanup`
- Run internal API (what n8n calls): `cd backend && uvicorn app.internal_main:app --host 127.0.0.1 --port 8001`. Its credential: `python -m app.automation.credential create | rotate | list | revoke`
- n8n: `docker compose up -d --build internal-api n8n n8n-editor` (needs `.env` and `infra/n8n/.env`), editor on http://localhost:5678. In PowerShell: `infra/n8n/credential.ps1` (token from the pipeline), `import.ps1`, `export.ps1`.
- Check the workflows with the real n8n: `python infra/n8n/check/run.py` (own Compose project `n8n-check`, about 2.5 minutes; `--keep` leaves it running). Only the files: `python infra/n8n/workflows.py check`
- Tests: `cd backend && pytest -q` (needs `TEST_OWNER_URL=postgresql+psycopg://owner:owner_password@localhost:5432/platform_test` and Redis; tests use Redis DB 15, override with `TEST_REDIS_URL`; `backend/.env` is ignored). One test: `pytest -q tests/test_recovery.py -k concurrent`
- Lint: `cd backend && ruff check .` (rules in `backend/ruff.toml`; the Ruff version is pinned in `requirements-dev.txt`)
- Frontend (in `frontend`): `npm ci`, `npm run dev` (http://localhost:3000, API on :8000), `npm run lint`, `npm run typecheck`, `npm test` (Vitest), `npm run build`, `npm run api:types` (regenerates `openapi.json` and `src/lib/api/schema.d.ts` from the backend; commit both).
- End-to-end: `npm run e2e` in `frontend` (Docker databases running; own ports 3100/8100, database `platform_e2e`, Redis DB 14; recreates the database, builds, starts API, worker, publisher and web app). One file: `npm run e2e -- isolation`; `--skip-build` when only tests changed.
- CI: `.github/workflows/ci.yml` runs lint, pytest against pgvector/pg16 and redis:7 services (tests use Redis DB 15), a Docker build of `backend/`, the frontend (lint, typecheck, test, build), the end-to-end tests (`e2e`, artifacts on failure), the real n8n with our workflows (`n8n`) and an `api-types` check that the generated types are current, on pushes to main and on PRs.

## Architecture (backend/app)
- `db.py`: `scoped_session(tenant_id, user_id)` sets `app.tenant_id` / `app.user_id` for one transaction; `tenant_session`, `user_session`, `set_tenant`, `set_user` build on it.
- `auth/`: `routes.py` (thin `/auth` endpoints, including `GET /auth/tenants` and `POST /auth/switch-tenant` for the dashboard's business switcher) calls `service.py` (all auth SQL), which uses the `auth_*` functions for anything before login. `deps.py` holds `current_user` (re-checks membership and `password_changed_at` on every request), `require_role`, `require_verified_email`. `limits.py` defines every rate limit; `ratelimit.py` is the Redis limiter (fails open, logs ERROR).
- `auth/login.py`: `check_password`, the only way to check a password from a request: it holds the login limits and lockouts, shared by login, accepting an invitation and promoting an owner.
- `team/`: members and invitations (`/members`, `/invitations`, `/auth/invitations/*`); `service.py` holds every rule. Role changes, removal and leaving go through `_lock_roles` (locks owners, actor and target in one order, then re-reads their roles). Owner is never an invitable role.
- Creating a business: `_insert_business` in `auth/service.py` is the only way a tenant is created (signup and `POST /auth/businesses`). Login with no membership answers `no_business` with a selection token, which is not a session: only `business_creator` (`deps.py`) accepts it as a bearer token.
- `names.py`: `BusinessName` (type for every input that sets a business name) and `safe_business_name` (for showing a stored name in emails and before login).
- Tokens: access and selection tokens are HS256 JWTs (`auth/tokens.py`, float `iat`); refresh, reset and verification tokens are opaque, stored as SHA-256. The refresh token lives only in an HttpOnly cookie on path `/auth`.
- `booking/`: `service.py` holds every booking rule (create with idempotency and a SAVEPOINT per staff attempt, cancel, status, manage links, listing); `availability.py` computes slots (local hours to UTC per date with `zoneinfo`); `customers.py`, `phones.py` (E.164 via `phonenumbers`), `outbox.py`, `catalog.py` (setup writes), `options.py` (timezones, countries and currencies for `GET /booking-settings/options`), `errors.py` (`BookingError` with status and `code`, turned into JSON in `main.py`). Routes: `setup_routes.py`, `customer_routes.py`, `routes.py` (dashboard; staff role limited to their own bookings), `public_routes.py` (`/public/{slug}`, no login), limits in `limits.py`. The double-booking guard is the `bookings_no_overlap` exclusion constraint.
- `net.py`: `client_ip`, the proxy-aware client address used by every per-IP rate limit.
- `queue.py` + `email/`: API code enqueues jobs (`email/jobs.py`) after its transaction commits; `email/worker.py` renders `email/templates/*` and sends through an `EmailProvider` (`console`, `resend`, or `test`, which stores emails in Redis for the E2E tests and is refused unless `ENVIRONMENT=test`), with retries, a dead-letter list and a log row per job: `auth_email_log` for a user's email, `notification_log` for a business's (invitations). Job kinds: `email`, `booking_email` and `automation_email` (ids only), `operator_email` (no address, no log row: the `email:done:<id>` marker recognises a repeat) and `password_reset_requested`.
- `publisher/`: `publisher.py` claims due `outbox_deliveries` (lease, `claim_token`, backoff, dead) and calls `targets.py`; `cleanup.py` is the daily retention job. `booking/outbox.py` `targets_for` decides which targets an event has.
- `booking/emails.py`: every rule about a booking email (still true, recipient, limits, 23 h resend window, content), checked before every attempt by the email worker.
- `internal_main.py`: the internal API, its own app on port 8001. `main.py` never includes its routes.
- `automation/`: `rules.py` holds every rule about an automatic email (checked on request and again by the worker), `service.py` answers one request once (`automated_messages`), `emails.py` prepares and previews, `credential.py` is the service credential, `unsubscribe*.py` the public `/unsubscribe` endpoints, `alarms.py` the operator's emails: a failed workflow (`POST /internal/automation/alerts`) and `Watch`, the dead man's switch that every publisher runs once a minute.
- `infra/n8n/`: `workflows/*.json` (fixed ids; `send-due-messages` does the work, four schedules call it, `operator-alert` is the error workflow), `workflows.py` (what may be in them), `isolation.mjs` (what n8n can reach), `check/` (the real n8n behind `gate.py`, which injects faults).

## Rules
- All tenant data access goes through `tenant_session()` in `app/db.py` (which also sets `app.user_id` when given); user-only work with no tenant (signup, reset) uses `user_session()`. The app connects as `app_user`, never as the owner or a superuser.
- Every new tenant table: `tenant_id`, `UNIQUE (tenant_id, id)`, an RLS policy with USING and WITH CHECK, grants to app_user, and a cross-tenant test.
- Identity is global: `users` has no `tenant_id`; access to a tenant is a row in `memberships`. A user row is visible only to that user (`app.user_id`) or to members of the current tenant. `app_user` cannot read `password_hash`.
- User-scoped tables (`auth_tokens`, `refresh_tokens`, `auth_email_log`): RLS on `user_id = app_current_user()` with USING and WITH CHECK, not the tenant policy; store only SHA-256 hashes of tokens; grant `app_user` only the columns it needs; add a test that another user cannot see the rows.
- `auth_lookup` functions are the only way around RLS before login (`auth_find_user`, `auth_user_tenants`, `auth_consume_token`, `auth_rotate_refresh`, `auth_revoke_refresh`, `auth_find_invitation`, `auth_consume_invitation`): `SECURITY DEFINER`, owned by the `auth_lookup` role (NOLOGIN, NOBYPASSRLS, created in `infra/postgres/roles.sql`), `SET search_path = public, pg_temp`, EXECUTE revoked from PUBLIC and granted only to `app_user`, returning the minimal columns. `auth_lookup` reads tables only through policies `TO auth_lookup` and column grants. A new one needs a test in `tests/test_identity.py` (the definer check there lists them all).
- `public_lookup` owns `public_tenant_by_slug`, the only way around RLS for the unauthenticated public booking pages. Same rules as `auth_lookup`: NOLOGIN, NOBYPASSRLS, created in `roles.sql`, `SECURITY DEFINER` with `SET search_path = public, pg_temp`, EXECUTE only for `app_user`, reads only through a policy `TO public_lookup` and column grants. Never give it access beyond what public pages need, and never reuse `auth_lookup` for public endpoints. A new `public_*` function needs a test in `tests/test_identity.py` (its definer check lists them).
- `outbox_relay` owns `outbox_claim`, `outbox_mark_delivered` and `outbox_mark_failed`; `maintenance` owns the `cleanup_*` functions. Same rules as `public_lookup`. Retention periods live inside the `cleanup_*` functions: change one with a migration, never pass it in. `app_user` may only SELECT and INSERT events and deliveries.
- A publisher target must be safe to run twice for one delivery: derive ids from the delivery id. A new target needs its name in the `outbox_deliveries` CHECK, `targets_for` and `TARGETS`.
- Booking emails: a public booking never uses, or hints at, the stored customer email. No customer name, note, cancel reason or phone in a customer email; other names through `safe_name`. The body must be the same on every attempt (the manage token is derived from the job id), because the provider refuses a reused key with another body.
- `automation` owns the `automation_*` functions: same rules as `public_lookup`; it reads ids, times, statuses and switches, never names or addresses. `app_user` has no access to `service_credentials`.
- Internal API: only `internal_main.py` serves it, never a published port or the public app; answers and logs hold ids, dates and reason codes only. n8n decides nothing: a new rule goes into `automation/rules.py`, and a reason that cannot change into `FINAL`.
- Every port in a Compose file names a loopback address (`127.0.0.1`, plus `[::1]` for postgres, redis and api); `tests/test_compose_ports.py` checks it.
- n8n reaches only `internal-api`: never give `n8n` a network with another of our services, a port, or one of our settings. A port on `n8n-editor` keeps `127.0.0.1`. If isolation does not work somewhere, stop; do not loosen it.
- n8n workflows: no Code node, no other host, no lock, no decision. Change them in the JSON or through `export.ps1`; a new node type goes into `NODES_INCLUDE` and `NODE_TYPES`. The n8n version is pinned with its digest: run the check before changing it.
- An operator alarm holds kinds, times and n8n ids, never an error text. Commit an alarm before queueing it, and mark it after, so a repeat has the same id and body. How long a kind may be silent lives in migration 0016.
- Never print the service token or `N8N_ENCRYPTION_KEY`; a backup of n8n leaves out its `config` file, which holds the key.
- Follow-ups (review request, no-show) need the unsubscribe link and headers, quiet hours and the unsubscribe check; reminders do not. A review request holds the customer's row lock; anything that changes or acts on an outcome holds the booking's.
- Review requests go to every customer alike: never select by how the visit went.
- Never log an unsubscribe token (`t=`); never change `UNSUBSCRIBE_SECRET` (it breaks links already sent).
- Public endpoints never return stored customer fields, give the same 404 for unknown and disabled slugs, keep manage tokens out of URLs (fragment and POST bodies only), and rate-limit per IP (and per phone for booking) in `booking/limits.py`.
- Booking times are UTC `timestamptz`; working hours and time off are local wall-clock times converted per date in the tenant's timezone. Every booking change writes its outbox event in the same transaction, with no personal data in the payload.
- Removing a member deletes the `memberships` row; never mark that person's refresh tokens revoked instead (a revoked token presented again ends their sessions in every business).
- The product name comes only from `PRODUCT_NAME` (`backend/app/product.py`, `frontend/src/lib/product.ts`; `$product_name` in email templates). Never put it in a storage key, channel, id or test domain (use `example.com`). The repository, database and Docker names do not follow it. `cadenor.in` belongs only in documentation examples for production. `tests/test_product_name.py` checks the names.
- Schema changes only through new Alembic migrations; never edit an applied one.
- Email, WhatsApp and agent work runs in queue workers, never inside request handlers.
- Auth endpoints must not reveal whether an account exists: same status, body and (as far as possible) work for known and unknown emails; email-based rate limits apply to any address.
- Webhooks: verify signatures on the raw body, and make handlers idempotent.
- Secrets only in environment variables; never commit `.env`.
- Work one phase at a time; do not change working Phase 1 code without a reason stated first.
- A task is done only when `pytest -q` passes.

## Frontend rules
- Colours, type sizes, radii and shadows come only from `src/styles/tokens.css` via Tailwind; Tailwind's defaults are removed. Spacing is the 8px grid (`--spacing: 8px`). Keep `tokens.test.ts` (WCAG AA) passing.
- Build UI from `src/components/ui/*`, with hover, focus, loading, empty, error and disabled states; every control in a `FormField`.
- The access token lives only in memory (`token-store.ts`): never localStorage, sessionStorage or a readable cookie. Call the API through `api` + `unwrap()` from `src/lib/api/client.ts`; never parse error text, switch on `ApiError.code`.
- Query keys start with `tenantKey(me.tenant.id, ...)`; the session clears the cache on every login, business switch and logout. Inside `/dashboard`, get the session with `useMe()` and the role with `useCan()` (`src/lib/session/me.tsx`); use the hooks in `src/lib/api/hooks/`.
- Dates and times only through `src/lib/format/datetime.ts` with the business's `timezone` (never the device's); money only through `src/lib/format/money.ts` (minor units, en-IN, no float arithmetic).
- `cn()` does not merge Tailwind classes: never pass a class that conflicts with a component's own (e.g. `px-1` to Button).
- Every `<form>` has `method="post"` (ESLint checks it), and submits through `Button type="submit"`, which stays disabled until hydration: a native submit must never put fields in the URL.
- Forms: react-hook-form with a zod schema, and `applyServerErrors(form, error)` for server errors.
- Tokens from emails arrive in the URL fragment (`#token=`); read them with `useFragmentToken()` and send them only in POST bodies.
- Public pages (`src/app/book/`, `src/app/unsubscribe/`) load no session code: call the API through `publicApi` (`src/lib/api/public-client.ts`) + `unwrap()` (`src/lib/api/unwrap.ts`), use `PublicProviders`, query keys start with `["public", slug]`; `no-session.test.ts` enforces it. Session pages live in the `src/app/(app)/` route group. The manage token (`#t=`) stays in the address bar and goes only in POST bodies.
- Random ids come from `randomUuid()` (`src/lib/random-uuid.ts`), never `crypto.randomUUID` (missing on plain-http addresses; ESLint checks it) or `Math.random`.
- Import `z` from `@/lib/forms/zod`, never from `zod` (its `new Function` probe violates the CSP).
- E2E tests import `test` from `e2e/support/fixtures.ts`; a request that fails on purpose is declared in that test with `watch.expectFailure(method, path, status)`, never in a shared list; no retries.
- No inline `<script>`: the CSP nonce (`src/proxy.ts`) blocks it. After changing the API, run `npm run api:types`.

## For each phase, also deliver
- `SETUP.md` updated: exact Windows PowerShell steps to run what was added, expected output, common errors.
- `UNDERSTANDING.md` section for the phase: short explanation of each new file, how the request flows, and why.
- After each change, explain briefly what it does and why. The developer wants to understand every component.
