# Setup on your own machine (Phases 1, 2, 3a and 3b step 1)

Goal: run PostgreSQL and Redis in Docker, run the API and the email worker on your computer, try signup, login and password reset, set up a business and take a booking through the public booking API, run the Hourloom web app, and run the tests.

All commands are for Windows PowerShell, run from the project folder unless a step says `cd backend`.

## 1. Install once
| Tool | Why | Check it worked |
| --- | --- | --- |
| Docker Desktop (Windows: use the WSL 2 backend) | Runs PostgreSQL and Redis without installing them | `docker --version` |
| Python 3.12 or newer (tick "Add to PATH" on Windows) | Runs the API and the worker | `python --version` |
| Git and VS Code | Version control and editor | `git --version` |
| Node.js 24 LTS, 24.15 or newer (from Phase 3b) | Runs the web app and its tests | `node --version` |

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
The first start creates the database `platform`, the `owner` user, and three restricted roles from `infra/postgres/roles.sql`:
- `app_user`: the API logs in as it;
- `auth_lookup`: owns the pre-login functions;
- `public_lookup`: owns the public booking page's slug lookup (Phase 3a).

Nobody can log in as `auth_lookup` or `public_lookup`.

`roles.sql` runs only when the database volume is first created. If your database is older than the newest role, step 5 tells you how to add it.

## 4. Install the Python dependencies
```
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```
`requirements-dev.txt` installs the app's packages (`requirements.txt`) plus the test and lint tools at the exact versions CI uses (pytest 9.2.0, Ruff 0.17.7). The Docker image installs only `requirements.txt`. Run this again whenever either file changes; Phase 3a added `tzdata`, `phonenumbers` and `babel`.

If activation is blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and try again. Your prompt then starts with `(.venv)`. Activate it again in every new terminal.

## 5. Create the tables

**Database created before Phase 3a? Update the roles first.** Migration 0011 needs the `public_lookup` role, and `roles.sql` only ran when your database volume was first created. Run it again against your local `platform` database, from the project folder (not `backend`). It only creates roles that are missing, so it is safe to repeat:
```
cd C:\Projects\appointment-platform
Get-Content infra\postgres\roles.sql | docker compose exec -T postgres psql -U owner -d platform -v ON_ERROR_STOP=1
docker compose exec -T postgres psql -U owner -d platform -tAc "SELECT rolname FROM pg_roles WHERE rolname IN ('app_user', 'auth_lookup', 'public_lookup') ORDER BY 1"
```
Expected output: `DO` from the first command, then three lines from the second: `app_user`, `auth_lookup`, `public_lookup`. (Roles belong to the whole PostgreSQL server, not one database, so if you have already run the tests, `public_lookup` may exist already. That is fine.)

Migration 0009 makes `customers.phone` required. Check that no existing customer lacks one (a fresh database has no customers at all):
```
docker compose exec -T postgres psql -U owner -d platform -tAc "SELECT count(*) FROM customers WHERE phone IS NULL"
```
Expected: `0`. If not, see Common problems.

Then, with the venv active, in `backend`:
```
cd backend
alembic upgrade head
alembic current
```
`alembic upgrade head` prints one `Running upgrade` line for each migration it applies (on a Phase 2 database: `0006 -> 0007` up to `0011 -> 0012`; on a Phase 3a database just `0011 -> 0012`). `alembic current` should print `0012 (head)`. The migrations, in order:

| Migration | What it adds |
| --- | --- |
| 0001 | tenants, customers, the first users table, row-level security |
| 0002 | global users, memberships, reset/verification and refresh tokens, the `auth_*` lookup functions |
| 0003 | `users.password_changed_at` |
| 0004 | refresh-token grace window, `auth_revoke_refresh` |
| 0005 | `notification_log`, `auth_email_log` |
| 0006 | each reset/verification token remembers the address it was sent to |
| 0007 | booking settings on `tenants`, `staff_members`, `services`, `staff_services`; the `btree_gist` and `pg_trgm` extensions |
| 0008 | `staff_working_hours` (weekly, local time), `availability_exceptions` (time off, holidays) |
| 0009 | `customers.phone` required (E.164, one per business), `bookings` with the no-overlap rule, `booking_links`, `idempotency_keys`, `outbox_events` |
| 0010 | `booking.completed` and `booking.no_show` outbox events |
| 0011 | `public_tenant_by_slug`, owned by `public_lookup` |
| 0012 | Lowers the maximum `cancel_cutoff_minutes` from 43200 (30 days) to 10080 (7 days) |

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
Expected: your user id, email, `email_verified : True` and your tenant (`id`, `name`, `role` and `slug`, the part of your public booking link after `/public/`). To try password reset, POST `{"email": "you@example.com"}` to `/auth/forgot-password`. The worker prints a reset link; POST its token and a new password to `/auth/reset-password`.

In the /docs page, use the **Authorize** button with the `access_token` to call `/auth/me`.

## 8b. Try the booking engine (Phase 3a)
In the same terminal, after the login above. Run the commands one at a time to see each result. First keep the token for the dashboard calls:
```
$api = "http://localhost:8000"
$login = @{ email = "you@example.com"; password = "a long password" } | ConvertTo-Json
$session = Invoke-RestMethod -Method Post -Uri "$api/auth/login" -ContentType "application/json" -Body $login
$auth = @{ Authorization = "Bearer $($session.access_token)" }
```
Set the business's timezone and country (the country lets customers type local phone numbers):
```
$settings = @{ timezone = "Asia/Kolkata"; country_code = "IN" } | ConvertTo-Json
Invoke-RestMethod -Method Patch -Uri "$api/booking-settings" -Headers $auth -ContentType "application/json" -Body $settings
```
Expected: the settings, with `timezone : Asia/Kolkata`, `min_lead_minutes : 60` and `cancel_cutoff_minutes : 1440`.

Add a 30-minute service with a 10-minute buffer, and a staff member who performs it and works 09:00-17:00 every day. The service has no `currency`: it takes the currency of the business's `country_code` (set to `IN` above, so `INR`). To price it in another currency, add for example `currency = "USD"`; only ISO 4217 codes in use today are accepted:
```
$service = @{ name = "Haircut"; duration_minutes = 30; buffer_minutes = 10; price_minor = 50000 } | ConvertTo-Json
$svc = Invoke-RestMethod -Method Post -Uri "$api/services" -Headers $auth -ContentType "application/json" -Body $service
$staff = Invoke-RestMethod -Method Post -Uri "$api/staff" -Headers $auth -ContentType "application/json" -Body (@{ name = "Asha" } | ConvertTo-Json)
$does = @{ service_ids = @($svc.id) } | ConvertTo-Json
Invoke-RestMethod -Method Put -Uri "$api/staff/$($staff.id)/services" -Headers $auth -ContentType "application/json" -Body $does
$week = @{ intervals = @(1..7 | ForEach-Object { @{ weekday = $_; start_time = "09:00"; end_time = "17:00" } }) } | ConvertTo-Json -Depth 3
Invoke-RestMethod -Method Put -Uri "$api/staff/$($staff.id)/hours" -Headers $auth -ContentType "application/json" -Body $week
```
Expected: the staff member with the service id in `service_ids`, then the seven intervals.

Now act as a customer. The public pages are addressed by the business's slug, which signup made from its name. `/auth/me` returns it:
```
$me = Invoke-RestMethod -Uri "$api/auth/me" -Headers $auth
$slug = $me.tenant.slug
$slug
Invoke-RestMethod -Uri "$api/public/$slug"
```
Expected: a slug such as `my-salon-dda457`, then the business's name, timezone and booking rules.

See the open slots two days from now, and book the first one:
```
$day = (Get-Date).AddDays(2).ToString("yyyy-MM-dd")
$open = Invoke-RestMethod -Uri "$api/public/$slug/availability?service_id=$($svc.id)&from=$day"
$open.slots | Select-Object -First 3 start_local
$booking = @{ service_id = $svc.id; start_at = $open.slots[0].start_at; customer = @{ name = "Priya"; phone = "98765 43210" } } | ConvertTo-Json
$key = @{ "Idempotency-Key" = [guid]::NewGuid().ToString() }
$created = Invoke-RestMethod -Method Post -Uri "$api/public/$slug/bookings" -Headers $key -ContentType "application/json" -Body $booking
$created
```
Expected:
- the slots are `09:00`, `09:15` and `09:30` local time with `+05:30`;
- the booking has `status : confirmed`, `start_local` ending in `T09:00:00+05:30`, `cancellable_until` 24 hours before the start, a `manage_token`, and a `manage_url` ending in `/manage#t=<the token>`.

The public booking call needs an `Idempotency-Key` header (any unique 16-128 character string; a GUID is 36). Sending the same request again with the same key returns the same booking instead of booking twice.

The business sees the booking, with the phone stored as `+919876543210`:
```
Invoke-RestMethod -Uri "$api/bookings?from=$day" -Headers $auth | Select-Object -ExpandProperty items | Format-Table start_at, customer_name, customer_phone, status
```
Cancel it as the customer, with the manage token:
```
$cancel = @{ token = $created.manage_token; reason = "Something came up" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$api/public/$slug/bookings/cancel" -ContentType "application/json" -Body $cancel
```
Expected: `status : cancelled`. Running the same command again fails with `{"detail":"invalid or expired link","code":"invalid_link"}`, because a manage link cancels once.

Each change wrote an outbox event for Phase 4 to deliver:
```
docker compose exec -T postgres psql -U owner -d platform -c "SELECT event_type, payload->>'status' AS status FROM outbox_events ORDER BY created_at"
```
Expected: `booking.created | confirmed`, then `booking.cancelled | cancelled`.

Everything else is in the /docs page: staff, services, hours, time off (`/availability-exceptions`), customers, dashboard bookings, and status changes to `completed` or `no_show`.

## 9. Run the tests
The tests create their own throwaway database (`platform_test`), so they need the owner login. They also use Redis database 15, which keeps them away from development data in database 0. With the venv active, in `backend`:
```
$env:TEST_OWNER_URL="postgresql+psycopg://owner:owner_password@localhost:5432/platform_test"
pytest -q
```
Expected: `513 passed` (about 50 seconds). Lint: `ruff check .`, expected `All checks passed!`. Both tools come from `requirements-dev.txt` (step 4).

## 9b. Run the web app (Phase 3b)
The Hourloom web app lives in `frontend/` (Next.js, TypeScript). It talks to the API from step 6, which must be running, and it shows the emails from step 7's worker as links you can open.

**Node.js 24.** The web app's tools need Node 24.15 or newer; Node 20 reached end of life in April 2026. Install the current LTS once, then open a new PowerShell window:
```
winget install OpenJS.NodeJS.LTS
node --version
```
Expected: `v24.` followed by a minor version of 15 or more.

**Install and start** (terminal 3), in `frontend`:
```
cd frontend
npm ci
Copy-Item .env.example .env.local
npm run dev
```
`npm ci` installs the exact versions in `package-lock.json`. `.env.local` holds `NEXT_PUBLIC_API_URL=http://localhost:8000`; nothing secret goes in it, because every `NEXT_PUBLIC_` value is visible in the browser. Expected: `Ready` and `Local: http://localhost:3000`.

**Try it:**
1. Open http://localhost:3000. You land on **Log in**; choose **Create an account**.
2. Sign up. The page says "Check your email". In the worker's terminal, find the `verify-email#token=...` link and open it in the browser. Expected: "Email confirmed". (If you have no worker running, nothing is printed.)
3. Log in. Expected: the dashboard with your business name and the address of your booking page, built from your business's slug.
4. Reload the page: you stay logged in. The access token lives only in memory, so the page gets a new one from the refresh cookie.
5. Open the dashboard in a second tab, then choose **Log out** in the first. The second tab goes to **Log in** by itself.
6. **Forgot your password?** sends a `reset-password#token=...` link to the worker's output; open it and choose a new password.
7. http://localhost:3000/styleguide shows every component in every state, in light and dark. It exists only in `npm run dev`.

**Checks** (the same as CI), in `frontend`:
```
npm run lint
npm run typecheck
npm test
npm run build
```
Expected: no lint output, no type errors, `Tests  113 passed`, and a build that lists every route as `ƒ (Dynamic)`.

**After changing the API**, regenerate the TypeScript types from the backend (it uses `backend\.venv` if it exists, or `$env:PYTHON`):
```
npm run api:types
```
It rewrites `frontend/openapi.json` and `frontend/src/lib/api/schema.d.ts`. Commit both; CI fails if they are out of date.

**See the security headers:** in Chrome DevTools, open Network, click the `login` document, and look at its Response Headers. You should see `content-security-policy` with a `'nonce-...'` that changes on every reload, `x-frame-options: DENY`, and on `/reset-password` `referrer-policy: no-referrer`. The Console must show no CSP errors.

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
CORS_ORIGINS=["https://app.yourdomain.com"]
```
`CORS_ORIGINS` lists the web app's exact origin (scheme, host and port; no path, no trailing slash). Without it, browsers block the web app's calls to the API. `*` is refused at startup.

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
| `role auth_lookup is missing: run infra/postgres/roles.sql` or `role public_lookup is missing: ...` | Your database is older than that role; run the `roles.sql` commands at the start of step 5, then `alembic upgrade head` again |
| `role "app_user" does not exist` | The database volume was created before `roles.sql` existed; run the `roles.sql` commands in step 5, or `docker compose down -v` and start again (deletes local data) |
| Migration 0009 fails: `column "phone" of relation "customers" contains null values` | Old test customers have no phone. Delete them (`docker compose exec -T postgres psql -U owner -d platform -c "DELETE FROM customers WHERE phone IS NULL"`), or give each one a phone in `+<country><number>` form, then run `alembic upgrade head` again |
| `ZoneInfoNotFoundError: 'No time zone found with key Asia/Kolkata'` | Windows has no built-in timezone database and `tzdata` is not installed in this venv; run `pip install -r requirements-dev.txt` |
| `ModuleNotFoundError: phonenumbers` or `babel` | Same cause: run `pip install -r requirements-dev.txt` |
| `422` on `currency` when creating or editing a service: `not an ISO 4217 currency in use today` | The code is made up (`AEK`), retired (`DEM`, `HRK`), lower case, or a fund code. Use a current upper-case code such as `INR`, or leave `currency` out of a new service to use the business's |
| `422 currency_required` when creating a service | No `currency` was sent and the business has no `country_code` to take one from. Send a currency, or PATCH `/booking-settings` with `{"country_code": "IN"}` |
| `404 {"detail":"booking page not found"}` on `/public/...` | Wrong slug, or public booking is switched off: PATCH `/booking-settings` with `{"public_booking_enabled": true}` |
| `400 idempotency_key_required` | Public bookings need an `Idempotency-Key` header (16-128 characters) |
| `409 slot_unavailable` | That time is not an open slot: outside working hours, off the slot grid, already taken, or (for customers) sooner than the lead time (60 minutes) or past the horizon (60 days). Pick a `start_at` from `/availability` |
| `/availability` returns `"slots": []` although hours, staff and service are set | Check the window: `GET /booking-settings`. If `min_lead_minutes` is at least `booking_horizon_days * 1440`, customers can never book (for example, a lead of 43200 minutes is 30 days). Lower the lead time: `Invoke-RestMethod -Method Patch -Uri "$api/booking-settings" -Headers $auth -ContentType "application/json" -Body '{"min_lead_minutes": 60}'` |
| `422 empty_booking_window` on `PATCH /booking-settings` | The lead time is not shorter than the horizon. Lower `min_lead_minutes` or raise `booking_horizon_days`, in the same PATCH if needed |
| Migration 0012 fails: `tenants with cancel_cutoff_minutes above 10080 (7 days) exist` | A tenant has a cutoff above the new maximum (for example 43200, applied from the old /docs example). Choose a new value, set it (`docker compose exec -T postgres psql -U owner -d platform -c "UPDATE tenants SET cancel_cutoff_minutes = 1440 WHERE cancel_cutoff_minutes > 10080"`), then run `alembic upgrade head` again |
| `422 cancel_cutoff_beyond_horizon` on `PATCH /booking-settings` | The cancellation cutoff is longer than the horizon, so no booking could ever be cancelled online. Lower `cancel_cutoff_minutes` or raise `booking_horizon_days` (in the same PATCH if needed) |
| `409 too_late` when cancelling with a manage link | Inside the cancellation cutoff (24 hours by default). The link still works; the business can cancel from the dashboard at any time |
| `503 try_again` when booking | The database aborted the booking transaction three times in a row (deadlocks between simultaneous bookings). Nothing was booked; wait the `Retry-After` seconds (1), then send the same request again with the same `Idempotency-Key` |
| `422 invalid_phone` | The number is not a valid phone number for the business's `country_code`; include `+<country code>` or fix the digits |
| Web app: the browser console shows `blocked by CORS policy` | The API does not list the web app's origin. In development it allows `http://localhost:3000` only; open the app on exactly that address (not `127.0.0.1`), or set `CORS_ORIGINS` for the API and restart it |
| Web app: `npm ci` warns `EBADENGINE`, or `npm test` fails at startup | Node is older than 24.15; install Node 24 LTS (step 9b) and open a new terminal |
| Web app: `Cannot find name 'LayoutProps'` from `tsc` | Next.js generates its route types into `.next/types`; run `npm run typecheck`, which runs `next typegen` first, instead of plain `tsc` |
| CI job `api-types` fails: `git diff --exit-code` | The API changed but the generated types did not; run `npm run api:types` in `frontend` and commit both files |
| Web app: the console shows `Refused to execute inline script because it violates the following Content Security Policy` | A script without the page's nonce. Do not add inline `<script>` tags; use `next/script`, which gets the nonce automatically |
| Web app: a verify or reset link says "This link does not work" | The link was used already, has expired, or is an old `?token=` link from before Phase 3b (they now use `#token=`). Ask for a new one |
| `ModuleNotFoundError: app` | Run commands from the `backend` folder |
| `ModuleNotFoundError` for fastapi, redis, jwt... | The venv is not active in this terminal; run `.venv\Scripts\Activate.ps1` |
| Tests: `password authentication failed` | `TEST_OWNER_URL` is not set in this terminal |
| No email appears after signup | The worker is not running (step 7), or it is waiting: check its terminal for errors |
| Worker: `another email worker is already running` | One already runs; use it. If the last worker was killed without stopping cleanly (closed window, Task Manager), its lock expires within 30 seconds: wait and start again. Stop the worker with Ctrl+C so it releases the lock at once |
| `429 too many attempts` while testing | A rate limit tripped; wait the seconds in the `Retry-After` header, or clear only the counters: `docker compose exec redis redis-cli --scan --pattern "rl:*" \| ForEach-Object { docker compose exec redis redis-cli DEL $_ }` |
| `JWT_SECRET must be set outside development` | `ENVIRONMENT` is not `development`; set a real `JWT_SECRET` (step 11) |
| `EMAIL_PROVIDER=console only in development` | Set `EMAIL_PROVIDER=resend` and `RESEND_API_KEY` outside development |
| `/health/ready` shows `"rate_limiting": "degraded"` | Redis is unreachable; start it (`docker compose up -d redis`) |

Note: the Phase 3a steps (5 and 8b) were checked on Windows with Docker Desktop. A throwaway database received `roles.sql` through the exact command in step 5, then `alembic upgrade head`, then every command in 8b against a running API. Step 10 (everything in Docker) has not been checked on this machine. If a step fails, send me the exact error text.
