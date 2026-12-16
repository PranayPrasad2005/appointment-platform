# Setup on your own machine (Phases 1 and 2)

Goal: run PostgreSQL and Redis in Docker, run the API and the email worker on your computer, try signup, login and password reset, and run the tests.

All commands are for Windows PowerShell, run from the project folder unless a step says `cd backend`.

## 1. Install once
| Tool | Why | Check it worked |
| --- | --- | --- |
| Docker Desktop (Windows: use the WSL 2 backend) | Runs PostgreSQL and Redis without installing them | `docker --version` |
| Python 3.12 or newer (tick "Add to PATH" on Windows) | Runs the API and the worker | `python --version` |
| Git and VS Code | Version control and editor | `git --version` |

Open Docker Desktop and wait until it says it is running.

## 2. Get the code
```
git clone https://github.com/PranayPrasad2005/appointment-platform.git
cd appointment-platform
```
Open the folder in VS Code, then open a terminal in it (Terminal > New Terminal).

## 3. Start the databases
```
docker compose up -d postgres redis
docker compose ps
```
Both should show `running`; postgres should say `healthy` after a few seconds.
The first start creates the database `platform`, the `owner` user, and two restricted roles from `infra/postgres/roles.sql`: `app_user` (the API logs in as it) and `auth_lookup` (owns the pre-login functions; nobody can log in as it).

**Database created before Phase 2?** `roles.sql` runs only when the volume is first created, so an older database has no `auth_lookup` role, and step 5 stops with `role auth_lookup is missing`. Run it once by hand (safe to repeat):
```
Get-Content infra\postgres\roles.sql | docker compose exec -T postgres psql -U owner -d platform
```
Expected output: `DO`.

## 4. Install the Python dependencies
```
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
If activation is blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again. Your prompt then starts with `(.venv)`. Activate it again in every new terminal.

## 5. Create the tables
```
alembic upgrade head
alembic current
```
`alembic current` should print `0006 (head)`. The migrations, in order:

| Migration | What it adds |
| --- | --- |
| 0001 | tenants, customers, the first users table, row-level security |
| 0002 | global users, memberships, reset/verification and refresh tokens, the `auth_*` lookup functions |
| 0003 | `users.password_changed_at` |
| 0004 | refresh-token grace window, `auth_revoke_refresh` |
| 0005 | `notification_log`, `auth_email_log` |
| 0006 | each reset/verification token remembers the address it was sent to |

To look inside: `docker compose exec postgres psql -U owner -d platform -c "\dt"`.

## 6. Run the API (terminal 1)
```
uvicorn app.main:app --reload
```
Check http://localhost:8000/health/ready. It should show `{"status":"ready","database":"ok","rate_limiting":"ok"}`. The interactive API docs are at http://localhost:8000/docs.

## 7. Run the email worker (terminal 2)
Open a second terminal, then:
```
cd backend
.venv\Scripts\Activate.ps1
python -m app.email.worker
```
Expected: `email worker started with provider console`. In development the worker prints every email, links included, to this terminal instead of sending it. Run only one worker: a second one exits with `another email worker is already running` (see Common problems).

## 8. Try it (terminal 3, or the /docs page)
Sign up:
```
$body = @{ email = "you@example.com"; password = "a long password"; business_name = "My Salon" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/auth/signup -ContentType "application/json" -Body $body
```
Expected: `Check your email to continue.` The worker terminal now shows the email. Copy the token after `token=` in its link, then verify:
```
$verify = @{ token = "PASTE-THE-TOKEN" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/auth/verify-email -ContentType "application/json" -Body $verify
```
Expected: `Email verified.` Log in and ask who you are:
```
$login = @{ email = "you@example.com"; password = "a long password" } | ConvertTo-Json
$session = Invoke-RestMethod -Method Post -Uri http://localhost:8000/auth/login -ContentType "application/json" -Body $login
Invoke-RestMethod -Uri http://localhost:8000/auth/me -Headers @{ Authorization = "Bearer $($session.access_token)" }
```
Expected: your user id, email, `email_verified : True` and your tenant. To try password reset, POST `{"email": "you@example.com"}` to `/auth/forgot-password`. The worker prints a reset link; POST its token and a new password to `/auth/reset-password`.

In the /docs page, use the **Authorize** button with the `access_token` to call `/auth/me`.

## 9. Run the tests
The tests create their own throwaway database (`platform_test`), so they need the owner login. They also use Redis database 15, which keeps them away from development data in database 0. With the venv active, in `backend`:
```
$env:TEST_OWNER_URL="postgresql+psycopg://owner:owner_password@localhost:5432/platform_test"
pytest -q
```
Expected: `197 passed` (about 35 seconds). Lint: `ruff check .` (install it once with `pip install ruff==0.17.7`, the version CI uses).

## 10. Run everything in Docker instead
```
Copy-Item .env.example .env
docker compose up -d --build
docker compose run --rm api alembic upgrade head
docker compose logs -f email-worker
```
This runs the API on port 8000 and the email worker in containers. Emails appear in the `email-worker` logs.

## 11. Sending real email (staging and production)
In `.env` (or the server's environment):
```
ENVIRONMENT=production
JWT_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(48))">
EMAIL_PROVIDER=resend
RESEND_API_KEY=re_...
EMAIL_FROM=Your Business <no-reply@mail.yourdomain.com>
APP_BASE_URL=https://app.yourdomain.com
```
Verify the sending domain in Resend first (SPF and DKIM records); until then Resend refuses with a 403, and the worker dead-letters the email. The app refuses to start outside development with the default `JWT_SECRET`, with `EMAIL_PROVIDER=console`, or with `resend` and no key.

## Running behind the reverse proxy (production)
Rate limits key on the client's IP address. Behind Caddy, every connection to the API comes from Caddy, so uvicorn must be told to read the real client IP from the `X-Forwarded-For` header that Caddy adds:
```
uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=<Caddy's IP address>
```
`--forwarded-allow-ips` must be **only the reverse proxy's address**, never `*`.

Why: `X-Forwarded-For` is an ordinary request header, and anyone can send one. uvicorn trusts it only when the connection comes from an address in `--forwarded-allow-ips`. With `*` it trusts it from everyone, so an attacker could put a different fake IP in each request. Every attempt would then look like a new client, and the per-IP and per-(email, IP) login limits would never trigger. Leaving `--proxy-headers` out has the opposite problem: every user shares Caddy's IP, so one person's failed logins would lock out everyone.

Check: `GET /health/ready` returns `"rate_limiting": "ok"`. It returns `"degraded"` when Redis is unreachable. Logins then still work, but nothing is rate limited, so treat it as an alert.

## Put your changes in Git
```
git add -A
git commit -m "Describe the change"
git push
```
`.env` is ignored by Git on purpose: real secrets must never be committed. You don't need a `.env` for steps 3–9; the defaults point at localhost.

## Common problems
| Symptom | Cause and fix |
| --- | --- |
| `docker: command not found` or daemon error | Docker Desktop is not running; start it |
| `connection refused` on 5432 or 6379 | Containers are not up; run `docker compose ps`, then `docker compose up -d postgres redis` |
| `role auth_lookup is missing: run infra/postgres/roles.sql` | Your database predates Phase 2; run the `roles.sql` command in step 3 |
| `role "app_user" does not exist` | The database volume was created before `roles.sql` existed; run the `roles.sql` command in step 3, or `docker compose down -v` and start again (deletes local data) |
| `ModuleNotFoundError: app` | Run commands from the `backend` folder |
| `ModuleNotFoundError` for fastapi, redis, jwt... | The venv is not active in this terminal; run `.venv\Scripts\Activate.ps1` |
| Tests: `password authentication failed` | `TEST_OWNER_URL` is not set in this terminal |
| No email appears after signup | The worker is not running (step 7), or it is waiting: check its terminal for errors |
| Worker: `another email worker is already running` | One already runs; use it. If the last worker was killed without stopping cleanly (closed window, Task Manager), its lock expires within 30 seconds: wait and start again. Stop the worker with Ctrl+C so it releases the lock at once |
| `429 too many attempts` while testing | A rate limit tripped; wait the seconds in the `Retry-After` header, or clear only the counters: `docker compose exec redis redis-cli --scan --pattern "rl:*" \| ForEach-Object { docker compose exec redis redis-cli DEL $_ }` |
| `JWT_SECRET must be set outside development` | `ENVIRONMENT` is not `development`; set a real `JWT_SECRET` (step 11) |
| `EMAIL_PROVIDER=console only in development` | Set `EMAIL_PROVIDER=resend` and `RESEND_API_KEY` outside development |
| `/health/ready` shows `"rate_limiting": "degraded"` | Redis is unreachable; start it (`docker compose up -d redis`) |

Note: Docker was not available on the machine this guide was checked on. Steps 4–9 were run against PostgreSQL and Redis on the usual ports, but the `docker compose` commands themselves were not. If a step fails, send me the exact error text.
