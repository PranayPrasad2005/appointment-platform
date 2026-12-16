# Phase 1 setup on your own machine

Goal: run PostgreSQL and Redis in Docker, run the API on your computer, and run the tests.

## 1. Install once
| Tool | Why | Check it worked |
| --- | --- | --- |
| Docker Desktop (Windows: use the WSL 2 backend) | Runs PostgreSQL and Redis without installing them | `docker --version` |
| Python 3.12 or newer (tick "Add to PATH" on Windows) | Runs the API | `python --version` |
| Git and VS Code | Version control and editor | `git --version` |

Open Docker Desktop and wait until it says it is running.

## 2. Unzip and open the folder
Unzip `appointment-platform.zip`, open the folder in VS Code, then open a terminal in it (PowerShell on Windows).

## 3. Start the databases
```
docker compose up -d postgres redis
docker compose ps
```
Both should show running; postgres should say healthy after a few seconds.
The first start creates the database `platform`, the owner user, and the restricted `app_user` (from `infra/postgres/roles.sql`).

If it fails with "port is already allocated": something else uses 5432 (another Postgres) or 6379 (another Redis). Stop that program, or change the left number in `ports` in `docker-compose.yml` and in the database URLs.

## 4. Install the API's dependencies
```
cd backend
python -m venv .venv
```
Activate it: Windows PowerShell `.venv\Scripts\Activate.ps1` (if blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once); macOS or Linux `source .venv/bin/activate`.
```
pip install -r requirements.txt
```

## 5. Create the tables
```
alembic upgrade head
```
You should see no errors. This runs `alembic/versions/0001_foundation.py` as the owner user.
To look inside: `docker compose exec postgres psql -U owner -d platform -c "\dt"` lists tenants, users, customers.

## 6. Run the API
```
uvicorn app.main:app --reload
```
Open http://localhost:8000/health (shows ok), http://localhost:8000/health/ready (shows ready: the database answers) and http://localhost:8000/docs (automatic API docs). Stop with Ctrl+C.

## 7. Run the tests
The tests create their own throwaway database, so they need the owner login.

PowerShell:
```
$env:TEST_OWNER_URL="postgresql+psycopg://owner:owner_password@localhost:5432/platform_test"
pytest -q
```
macOS or Linux:
```
TEST_OWNER_URL=postgresql+psycopg://owner:owner_password@localhost:5432/platform_test pytest -q
```
Expected: `9 passed`.

## 8. Put it in Git
```
cd ..
git init
git add .
git commit -m "Phase 1 foundation"
```
`.env` is ignored by Git on purpose, because real secrets must never be committed. You do not need a `.env` yet; defaults point at localhost. Copy `.env.example` to `.env` only when running the API inside Docker.

## Running behind the reverse proxy (production)
Rate limits key on the client's IP address. Behind Caddy, every connection to the API comes from Caddy, so uvicorn must be told to read the real client IP from the `X-Forwarded-For` header that Caddy adds:
```
uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=<Caddy's IP address>
```
`--forwarded-allow-ips` must be **only the reverse proxy's address**, never `*`.

Why: `X-Forwarded-For` is an ordinary request header, and anyone can send one. uvicorn trusts it only when the connection comes from an address in `--forwarded-allow-ips`. With `*` it trusts it from everyone, so an attacker could put a different fake IP in each request. Every attempt would then look like a new client, and the per-IP and per-(email, IP) login limits would never trigger. Leaving `--proxy-headers` out has the opposite problem: every user shares Caddy's IP, so one person's failed logins would lock out everyone.

Check: `GET /health/ready` returns `"rate_limiting": "ok"`. It returns `"degraded"` when Redis is unreachable. Logins then still work, but nothing is rate limited, so treat it as an alert.

## Common problems
| Symptom | Cause and fix |
| --- | --- |
| `docker: command not found` or daemon error | Docker Desktop is not running; start it |
| `connection refused` on 5432 | Containers are not up; run `docker compose ps` |
| `role "app_user" does not exist` | The database volume was created before `roles.sql` existed; run `docker compose down -v` and start again (this deletes local data) |
| `ModuleNotFoundError: app` | Run commands from the `backend` folder |
| Tests: `password authentication failed` | `TEST_OWNER_URL` is not set in this terminal |

Note: this guide was written without running Docker itself. If a step fails, send me the exact error text.
