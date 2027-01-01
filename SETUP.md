# Setup on your own machine (Phases 1, 2, 3a, 3b steps 1 to 6, 4, and 5a)

Goal: run PostgreSQL and Redis in Docker, run the API and the email worker on your computer, try signup, login and password reset, set up a business and take a booking through the public booking API, run the Cadenor web app and set the business up in its dashboard, and run the tests.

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
Both should show `running`; postgres should say `healthy` after a few seconds. Under PORTS, every address must be `127.0.0.1` or `[::1]`: only your own computer can connect, not other devices on your Wi-Fi.

**Containers from before this change** (PORTS shows `0.0.0.0:5432`)? Stop them once before starting them again. Your data stays, because it is in the volumes. Stop the email worker (7) first if it runs; it exits when Redis is away for long.
```
docker compose stop postgres redis api
docker compose up -d --wait postgres redis
```
Without the stop, Docker replaces the containers but cannot start them: `ports are not available ... 127.0.0.1:6379`. Running the `up` line a second time fixes that too.

Check it from your own computer, with its Wi-Fi address (`ipconfig`) in place of `192.168.1.20`:
```
"localhost", "192.168.1.20" | ForEach-Object { "$_ $((Test-NetConnection $_ -Port 5432 -WarningAction SilentlyContinue).TcpTestSucceeded)" }
```
Expected: `localhost True` and `192.168.1.20 False`. The same goes for 6379.

The first start creates the database `platform`, the `owner` user, and the restricted roles from `infra/postgres/roles.sql`:
- `app_user`: the API logs in as it;
- `auth_lookup`: owns the pre-login functions;
- `public_lookup`: owns the public booking page's slug lookup (Phase 3a);
- `outbox_relay` and `maintenance`: own the publisher's and the cleanup's functions (Phase 4a);
- `automation`: owns the functions behind the automatic emails (Phase 4b-1).

Nobody can log in as any of them except `app_user`.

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

**Database created before Phase 4b-1? Update the roles first.** Migration 0011 needs the role `public_lookup`, migration 0014 the roles `outbox_relay` and `maintenance`, and migration 0015 the role `automation`, and `roles.sql` only ran when your database volume was first created. Run it again against your local `platform` database, from the project folder (not `backend`). It only creates roles that are missing, so it is safe to repeat:
```
cd C:\Projects\appointment-platform
Get-Content infra\postgres\roles.sql | docker compose exec -T postgres psql -U owner -d platform -v ON_ERROR_STOP=1
docker compose exec -T postgres psql -U owner -d platform -tAc "SELECT rolname FROM pg_roles WHERE rolname IN ('app_user', 'auth_lookup', 'public_lookup', 'outbox_relay', 'maintenance', 'automation') ORDER BY 1"
```
Expected output: `DO` from the first command, then six lines from the second: `app_user`, `auth_lookup`, `automation`, `maintenance`, `outbox_relay`, `public_lookup`. (Roles belong to the whole PostgreSQL server, not one database, so if you have already run the tests, they may exist already. That is fine.)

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
`alembic upgrade head` prints one `Running upgrade` line for each migration it applies: on a new database from ` -> 0001` up to `0015 -> 0016`, on an older one only what is missing, and none if it is up to date. For example:
```
INFO alembic.runtime.migration Context impl PostgresqlImpl.
INFO alembic.runtime.migration Will assume transactional DDL.
INFO alembic.runtime.migration Running upgrade 0015 -> 0016, Dead man's switch for the automation: ...
```
The first two lines come with every command and are no problem. `alembic current` should print `0016 (head)`. The migrations, in order:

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
| 0013 | `invitations`, `auth_find_invitation` and `auth_consume_invitation` (owned by `auth_lookup`), and the `member.*` outbox events |
| 0014 | `outbox_deliveries`, the publisher's functions (owned by `outbox_relay`) and the cleanup's (owned by `maintenance`), booking email settings |
| 0015 | Automatic emails: their settings, `automated_messages`, `email_unsubscribes`, `service_credentials`, `bookings.status_changed_at`, and the functions owned by `automation` |
| 0016 | When n8n last read each due list, and the operator's alarms |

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

## 7b. Run the outbox publisher (one more terminal)
```
cd backend
.venv\Scripts\Activate.ps1
python -m app.publisher
```
Expected: `outbox publisher started`, and once a day a line such as `cleanup: idempotency_keys 3, booking_links 1, ...`. It hands booking events to the email worker. Without it bookings work, but nobody gets an email about them until it runs again. More than one may run at the same time.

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

Each change wrote an outbox event, which the publisher delivers (7b):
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
Expected: `1017 passed` (about two minutes). The tests do not read `backend\.env`, so your own settings there cannot change a result; variables set in the terminal (`$env:...`) still count. Lint: `ruff check .`, expected `All checks passed!`. Both tools come from `requirements-dev.txt` (step 4).

## 9b. Run the web app (Phase 3b)
The Cadenor web app lives in `frontend/` (Next.js, TypeScript). It talks to the API from step 6, which must be running, and it shows the emails from step 7's worker as links you can open.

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
Expected: no lint output, no type errors, `Tests  177 passed`, and a build that lists every route as `ƒ (Dynamic)`.

**After changing the API**, regenerate the TypeScript types from the backend (it uses `backend\.venv` if it exists, or `$env:PYTHON`):
```
npm run api:types
```
It rewrites `frontend/openapi.json` and `frontend/src/lib/api/schema.d.ts`. Commit both; CI fails if they are out of date.

**See the security headers:** in Chrome DevTools, open Network, click the `login` document, and look at its Response Headers. You should see `content-security-policy` with a `'nonce-...'` that changes on every reload, `x-frame-options: DENY`, and on `/reset-password` `referrer-policy: no-referrer`. The Console must show no CSP errors.

## 9c. Set the business up in the dashboard (Phase 3b step 2a)
The dashboard now has an app shell and three setup screens: **Settings**, **Services** and **Team**. Today, Calendar, Bookings and Customers are in the navigation; only Today shows something real yet (a setup checklist and your booking link).

**Start it.** You need four terminals, as in steps 6, 7 and 9b:
1. Databases: `docker compose up -d postgres redis`
2. API (step 6): `cd backend`, `.venv\Scripts\Activate.ps1`, `uvicorn app.main:app --reload`
3. Email worker (step 7), so the signup links appear: `cd backend`, `.venv\Scripts\Activate.ps1`, `python -m app.email.worker`
4. Web app: `cd frontend`, `npm ci` (once after pulling, because `package-lock.json` may have changed), `npm run dev`

No migration is needed: this step adds no tables. If you pulled after changing the API yourself, run `npm run api:types` in `frontend` and check that `git status` shows no change.

**Prepare two accounts.** The staff-role check and the business switcher need a second login that belongs to both businesses.
1. On http://localhost:3000/signup, create **your** account (for example `you@example.com`, business "Asha Hair Studio") and open its verify link from the worker's terminal.
2. Log out, then create a **second** account (`staff@example.com`, business "Bloom Skin Clinic"). Stay logged in as it.
3. In a private window, log in as `you@example.com`, open **Team** and click **Invite someone** under Members. Email `staff@example.com`, role **Staff**, Team member **Nobody yet**, then **Send invitation**.
4. Copy the `/accept-invite#token=...` link from the worker's terminal into the first window and click **Accept invitation**. Expected: you land in "Asha Hair Studio" with a **Staff** badge.

`staff@example.com` now belongs to two businesses: their own (as owner) and yours (as staff). Step 9g tests invitations in full.

**Click-through test.** Use Chrome. Each step says what you should see.

*Shell (window at least 1024px wide)*
1. Log in as `you@example.com`. Expected: the **Today** page. On the left: the wordmark, your business name, an **Owner** badge, then "Your day" (Today, Calendar, Bookings, Customers) and "Set up" (Services, Team, Settings). At the bottom: your email and "Account and businesses".
2. Press Tab once on a fresh page load. Expected: a "Skip to content" link appears top left; Enter moves focus to the page content.
3. Open Calendar, Bookings and Customers. Expected: since step 2b these are real screens (see 9d).

*Settings*
4. Open **Settings**. Expected: Country, Timezone, Lead time (a number plus hours or days), Book ahead up to (days), Cancellation cutoff (hours), Start times every, Accept online bookings, and your booking link with **Copy link**.
5. Click Country, type `indi`. Expected: **India** is the first option. Press Enter. A note says "India uses Asia/Kolkata" with a **Use Asia/Kolkata** button; click it.
6. Set Lead time to `3` **days** and Book ahead up to `2`, then **Save settings**. Expected: nothing is sent. Red messages under both fields say the lead time must be shorter than how far ahead customers can book.
7. Set Lead time to `2` **hours**, Book ahead to `60`, Cutoff to `12`, then **Save settings**. Expected: because the timezone changed, a dialog asks "Change the timezone to Asia/Kolkata?". It says that existing bookings keep their times and that working hours are read in the new zone. Choose **Change timezone**. Expected: a "Settings saved" toast.
8. Reload the page to see what was stored. Expected: Lead time `2 hours`, horizon `60`, cutoff `12` hours. (The API stores 120, 60 and 720 minutes.)
9. Switch **Accept online bookings** off. Expected, before you save: a yellow "Online booking is off" warning saying the link shows "not found". Switch it back on (or save it off, then on again).
10. Click **Copy link** and paste into the address bar. Expected: `http://localhost:3000/book/<your-slug>` (the booking page itself arrives in a later step, so it shows "not found" for now).

*Services*
11. Open **Services**. Expected: "No services yet" and **Add your first service**. Click it.
12. Name `Haircut and blow-dry`, price `499.50` (a **₹** sits in front of the field), click the **45 min** preset and the **10 min** buffer preset, then **Add service**. Expected: the service in the list as `45 min + 10 min buffer`, `₹499.50`.
13. Prove the price went in as paise: in PowerShell
```
$api = "http://localhost:8000"
$session = Invoke-RestMethod -Method Post -Uri "$api/auth/login" -ContentType "application/json" -Body '{"email": "you@example.com", "password": "<your password>"}'
$auth = @{ Authorization = "Bearer $($session.access_token)" }
Invoke-RestMethod -Uri "$api/services" -Headers $auth | Format-Table name, price_minor, currency
```
Expected: `Haircut and blow-dry  49950  INR`. (Your account has one business, so login returns a session directly.)
14. Add another service with price `12.345`. Expected: "Enter an amount like 499 or 499.50." and nothing is sent. Use `300`.
15. Click **Deactivate** on one service. Expected: a dialog explaining that existing bookings keep their price. Confirm. Expected: it disappears from the list; "Show inactive services (1)" brings it back with an **Inactive** badge and **Reactivate**.

*Team*
16. Open **Team** and **Add the first person** (`Asha`). Expected: you land on Asha's page, with a **No login** badge.
17. Tick **Haircut and blow-dry** under Services and **Save services**. Expected: "Services saved".
18. Weekly hours: click **+ Add hours** on Monday (09:00–17:00), then **+ Add interval** (18:00–22:00). Change the second interval's From to `12:00`. Expected: both Monday intervals say "Overlaps another interval on this day.", a line says "Fix 2 problems before saving.", and **Save hours** is disabled.
19. Change the first interval's To to `11:00`. Expected: the messages disappear (09:00–11:00 and 12:00–22:00 is a split shift). Click **Copy Monday to Tue–Fri**, then **Save hours**. Expected: "Working hours saved"; Monday shows `12 h`.
20. **Add time off** for tomorrow (whole day, reason "Doctor"). Expected: it appears in Asha's Time off list.
21. Back on **Team**, under Business holidays, **Add a holiday** for a date next week (reason "Diwali"). Expected: it shows in the list, and on Asha's page as "Business closed" (read-only there).
22. Make a booking for Asha so the next step has something to warn about. In the same PowerShell window as step 13:
```
$svc = (Invoke-RestMethod -Uri "$api/services" -Headers $auth) | Where-Object name -eq "Haircut and blow-dry" | Select-Object -First 1
$day = (Get-Date).AddDays(1).ToString("yyyy-MM-dd")
$end = (Get-Date).AddDays(7).ToString("yyyy-MM-dd")
$slot = (Invoke-RestMethod -Uri "$api/availability?service_id=$($svc.id)&from=$day&to=$end" -Headers $auth).slots[0]
Invoke-RestMethod -Method Post -Uri "$api/bookings" -Headers $auth -ContentType "application/json" -Body (@{ service_id = $svc.id; start_at = $slot.start_at; customer = @{ name = "Priya"; phone = "+919876543210" } } | ConvertTo-Json)
```
Expected: the booking, with `"status": "confirmed"`. The parentheses around the first `Invoke-RestMethod` matter: without them Windows PowerShell passes the whole list to `Where-Object` as one item and finds nothing.
23. On Asha's page, click **Deactivate**. Expected: "1 upcoming confirmed booking", the date of the next one, and advice to reassign or cancel it first. Choose **Keep as it is** (or deactivate: it is allowed, and **Reactivate** undoes it).

*Staff role (read-only)*
24. Log out, log in as `staff@example.com`. Expected: **Choose a business**; pick yours. The badge says **Staff**.
25. Open Services, Team, Asha's page and Settings. Expected: everything is visible, but there are no Add, Edit, Deactivate or Save buttons, the settings fields are greyed out, and each page says "View only". The server refuses writes from staff anyway (403); hiding the buttons only spares them the error.

*Business switcher and phone layout*
26. Still as `staff@example.com`, open **Account and businesses** (bottom left). Expected: "Switch business" lists their own business. Choose it. Expected: you land on Today of that business as **Owner**, and its (empty) services list shows, with nothing left over from the other business.
27. Open DevTools (F12), turn on the device toolbar (Ctrl+Shift+M) and pick a phone about 390px wide. Expected: a top bar with the business name and role, and a bottom bar with Today, Calendar, Bookings and **More**. More opens a sheet with Customers, Services, Team, Settings, Switch business and Log out. No page scrolls sideways.
28. Keyboard only (Tab, Shift+Tab, Enter, Space, arrows, Esc): open the user menu, move through it with the arrows, close it with Esc; in Settings, type in the Timezone picker, move with the arrows and choose with Enter. Every focused control shows an indigo ring.

**Checks**: see the end of 9d for the current test counts.

## 9d. Daily work in the dashboard (Phase 3b step 2b)
Today, Calendar, Bookings, New booking and Customers are now real screens. Start the four terminals exactly as in 9c. **No migration** is needed: the API gained two read-only things (`blocks_until` on every booking, and `order=desc` on `GET /bookings`), and no table changed. After pulling, run `npm ci` in `frontend` once.

**Before you start** you need what 9c built: your owner account, the staff account added to your business, a service (`Haircut and blow-dry`, 45 min + 10 min buffer) and Asha with hours and that service. Add a second person, `Ben`, with the same service and hours Monday to Sunday 09:00–17:00, so the calendar has two columns.

**Link the staff login to Asha.** As `you@example.com`, open **Team**, then Asha, and click **Edit**. Under **Login** choose `staff@example.com (Staff)` and **Save**. Expected: Asha's page shows **Has a login**.

**Click-through test.** Chrome, window at least 1024px wide, logged in as `you@example.com`.

*New booking*
1. Open **Bookings** and click **New booking**. Expected: three sections: Customer, Service and time, Note.
2. Click **Add a new customer**. Name `Meera`, phone `98765 11111` (no country code). Choose the service. Expected: times appear as buttons under Morning, Afternoon and Evening, in your business's timezone. Pick one and click **Book**.
   Expected: a "Booking made" toast, then the **Calendar** day view on that date with the booking drawer open. The customer's phone shows as `+919876511111`: the server normalised it.
3. Click **New booking** again, **Add a new customer**, name `Meera again`, the same phone `98765 11111`, choose the service and a time, **Book**. Expected: nothing is booked; a yellow note says "This phone number belongs to an existing customer" with **Use Meera**. Click it. Expected: Meera is selected (with **Change**). Book.
4. Slot taken: open **New booking** in two tabs. In both, pick an existing customer, the same service, **Ben**, the same date and the same time. Book in tab one, then in tab two. Expected in tab two: "Someone else booked that time", the time buttons refresh without that time, and the customer and service stay chosen. Pick another time and book.
5. Retry safety (optional, PowerShell): one Idempotency-Key books once, however often it is sent.
```
$api = "http://localhost:8000"
$session = Invoke-RestMethod -Method Post -Uri "$api/auth/login" -ContentType "application/json" -Body '{"email": "you@example.com", "password": "<your password>"}'
$auth = @{ Authorization = "Bearer $($session.access_token)"; "Idempotency-Key" = [guid]::NewGuid().ToString() }
$svc = (Invoke-RestMethod -Uri "$api/services" -Headers $auth) | Where-Object active | Select-Object -First 1
$day = (Get-Date).AddDays(2).ToString("yyyy-MM-dd")
$slot = (Invoke-RestMethod -Uri "$api/availability?service_id=$($svc.id)&from=$day" -Headers $auth).slots[0]
$body = @{ service_id = $svc.id; start_at = $slot.start_at; customer = @{ name = "Kiran"; phone = "+919800000001" } } | ConvertTo-Json
$a = Invoke-WebRequest -Method Post -Uri "$api/bookings" -Headers $auth -ContentType "application/json" -Body $body -UseBasicParsing
$b = Invoke-WebRequest -Method Post -Uri "$api/bookings" -Headers $auth -ContentType "application/json" -Body $body -UseBasicParsing
($a.Content | ConvertFrom-Json).id; ($b.Content | ConvertFrom-Json).id; $b.Headers["Idempotent-Replayed"]
```
   Expected: the same id twice, then `true`. (`you@example.com` has one business, so login returns a session directly.)

*Calendar*
6. Open **Calendar**. Expected: a column per active team member (Asha, Ben), a time gutter on the left, grey shading outside working hours, your bookings as indigo blocks at their times, and a fine hatched strip under each booking for the 10-minute buffer. On today, an indigo line marks the current time. The grid has scrolled to the start of work (or to now).
7. Press Tab until a booking block is focused (indigo ring), then Enter. Expected: the booking drawer opens. Esc closes it and focus returns to the block.
8. Click **›** and **‹**, **Today**, and pick a date in **Date**. Expected: the address bar shows `?view=day&date=...`; reloading keeps the view.
9. Click **Week**. Expected: seven columns for one person (the **Team member** picker chooses who), `view=week&staff=...` in the address bar.
10. Time off: Asha's "Doctor" day from 9c is shaded with diagonal lines; hover it to see the reason. The business holiday shades every column.
11. Daylight saving check: in **Settings** set the timezone to `Europe/London` (country United Kingdom), save, then open `http://localhost:3000/dashboard/calendar?view=week&date=2027-03-28`. Expected: the Sunday column is headed "Clocks go forward: 23-hour day", is one hour shorter, and labels its own hours (00:00, 02:00, 03:00...). `date=2027-10-31` shows "Clocks go back: 25-hour day" with 01:00 twice. **Set the timezone back** to `Asia/Kolkata` afterwards.
12. Inactive staff keep their bookings: deactivate Ben on Team (confirm), go back to the calendar on a day with one of his bookings. Expected: Ben's column is still there with an **Inactive** badge. On a day without his bookings he is gone. Reactivate Ben.

*Today*
13. Open **Today**. Expected: the date in the business timezone, a line like "3 booked · 2 still to come.", the day's bookings grouped by team member, and the next one highlighted with an indigo thread and **Next** (or **Now** while it runs). The setup checklist is gone once all four steps are done.
14. Not marked yet: on Services add `Quick check`, 15 min, no buffer, and tick it for Asha. Make a **New booking** for today with Asha at the **earliest** time offered (the dashboard offers starts up to 15 minutes in the past, during working hours). Expected, once it has ended (at once, or within 15 minutes): a **Not marked yet** section on Today listing it with **Completed** and **No-show**. Click **No-show** and confirm. Expected: "Marked as a no-show"; the row disappears and Today's line counts 1 no-show.

*Bookings and the drawer*
15. Open **Bookings**. Expected: today to 30 days ahead, in start order, with From, To, Team member and Status filters in the address bar. **Load more** appears after 50.
16. Open a future booking. Expected in the drawer: service, with whom, date and times, price, "Booked through", customer (a link to their page) with phone and email, the note, and **Cancel booking**, but no Completed or No-show (it has not started).
17. **Cancel booking**, type a reason, confirm. Expected: a toast; the drawer shows "Cancelled ..., by you" and the reason; the time is free again in New booking.

*Customers*
18. Open **Customers**. Expected: everyone by name. Type `9876` in Search. Expected: matches by phone digits; `?q=9876` in the address bar.
19. Open Meera. Expected: her details, her bookings newest first, **New booking** (prefilled with her) and **Edit details**. Edit her phone to another customer's number and **Save**. Expected: "Another customer already has this phone number." and **Open the customer who has this number**, which opens that customer.

*Staff role*
20. Log out, log in as `staff@example.com` and pick your business. Expected: no **Customers** in the navigation. Today and Calendar show only Asha's bookings (one column, no Team member picker). New booking asks for the customer's name and phone (no search), shows "With: Asha", and books for Asha only. Opening one of Asha's bookings shows Completed/No-show (once started) and Cancel; the customer's name is not a link. `/dashboard/customers` says customers are kept by owners and managers.

*Phone layout and freshness*
21. Device toolbar (Ctrl+Shift+M), a phone about 390px wide, as the owner. Calendar day view shows one column with a **Team member** switcher above it; switching changes the column and `staff=` in the address. The drawer rises from the bottom.
22. Leave Today open in one tab, make a booking in another tab (or with PowerShell step 5). Expected: within 60 seconds, or as soon as you switch back to the tab, the new booking appears without reloading.

**Checks** in `frontend`: `npm run lint`, `npm run typecheck`, `npm test` (expected `Tests  376 passed`), `npm run build`, and `npm run api:types` followed by `git status` (no change). In `backend`: `pytest -q` (expected `1017 passed`) and `ruff check .`.

## 9e. Public booking pages (Phase 3b step 3)
Customers now book at `http://localhost:3000/book/<your-slug>` and manage their booking from the link they get. Start the API (step 6) and the web app (9b); the email worker and the publisher are needed only for the emails (9i). **No migration** is needed: `GET /public/{slug}` gained two read-only fields (`country_code`, `calling_code`). After pulling, run `npm ci` in `frontend` once, and add `NEXT_PUBLIC_APP_URL=http://localhost:3000` to `frontend\.env.local` (see `.env.example`).

**Before you start:** as the owner, in **Settings**, check that **Public booking** is on, the country is India and the timezone `Asia/Kolkata`; you need the service and Asha and Ben with hours from 9c/9d. The **Your booking link** box (Settings and Today) shows the address, with **Copy link** and **Share on WhatsApp**.

**Click-through test.** Chrome, logged **out** is fine (the page needs no login). Use a second browser profile or a private window to see it as a customer would.
1. **Share on WhatsApp** (Settings): a new tab opens `wa.me` with "Book your appointment at <your business>: http://localhost:3000/book/<slug>". Close it without sending.
2. Open the booking link. Expected: your business name in the large serif face, "All times are in Kolkata time (GMT+5:30)", and your services with duration and price. View the page source (Ctrl+U): the business name, `<title>Book at …</title>`, `og:title`, `og:description` and `<meta name="robots" content="noindex, nofollow">` are in the HTML.
3. Choose the service. With two people: **Who would you like?** with **Any available** first. Choose it. (A one-person service skips this step: "Step 2 of 4".)
4. Expected: a strip of 14 days from today. Days without open times are struck through and cannot be chosen; the first open day is selected. Times are buttons under Morning, Afternoon and Evening. Press Tab to reach the strip, then the arrow keys: the selection moves only between open days. Click **Later dates**: the next 14 days; it disappears at your booking horizon, with "Bookings open up to …".
5. Pick a time. **Your details**: the phone field shows `+91`. Type `98765 22222` with no country code, your name, and **Continue**. Typing `+44…` makes the `+91` disappear.
6. **Check and confirm** lists everything with **Change** links. Click **Confirm booking**. Expected: "You're booked", the summary, **Cancel by** (24 hours before by default), the manage link with **Copy link** and **Add to calendar**, and a note about the confirmation email (9i).
7. **Add to calendar** downloads `booking.ics`. Open it (Outlook or the Windows Calendar app), or import it into Google Calendar. Expected: the right time. Open it in Notepad: `DTSTART;TZID=Asia/Kolkata:…` with the Kolkata wall time and a `VTIMEZONE` block with `TZOFFSETTO:+0530`.
8. In the dashboard (owner, another window), the booking is on **Today** or the calendar with "Booked through: Online booking page", customer `+919876522222`.
9. **Retry safety.** Book again up to **Check and confirm**. In DevTools (F12) > Network, choose **Offline**, click **Confirm booking**. Expected: "Can't reach Cadenor…". Application > Session storage shows `booking-attempt.<slug>` with a `key`. Switch back to **No throttling** and **reload the page**. Expected: the review step again with "Your last attempt may not have finished…". Confirm. Expected: booked once; the Network tab shows the same `Idempotency-Key` header as the offline attempt, and the session storage entry is gone. **Start over** also removes it, and it expires by itself after 30 minutes.
10. **Slot taken.** In two windows, go to **Check and confirm** for the same time with **Asha** chosen. Confirm in the first, then the second. Expected in the second: back on the time step with "Someone else just booked that time…", the times refreshed without it, and after picking another time, your details are still filled in.
11. **Rate limit.** Booking allows 10 attempts an hour per IP and 5 a day per phone. After the limit: "Too many attempts. Try again in N seconds." counting down, with **Confirm booking** disabled. (Reset in development: `docker compose exec -T redis redis-cli --scan --pattern "rl:public:book:*"` lists the counters; delete each with `docker compose exec -T redis redis-cli del <key>`, or wait out the window.)
12. **Manage.** Open the manage link from step 6. Expected: the booking, "You can cancel online until …" in Kolkata time, and the `#t=…` still in the address bar (reload: it still works). DevTools > Network: the token appears only in the body of `POST …/bookings/manage`, never in a URL, and the document's Response Headers show `referrer-policy: no-referrer`.
13. **Cancel** with a reason. Expected: "Your booking is cancelled"; in the dashboard the booking shows Cancelled with your reason; the time is free again on the booking page. Reload the manage link: "This link no longer works", with **Make a new booking**.
14. **Too late.** Make a booking for tomorrow, then in **Settings** set the cancellation cutoff to **7 days** (save; the horizon must be at least 7 days). Open its manage link: "It's too late to cancel online … Please contact <business> directly", with no Cancel button. If you had the page open before changing the setting, **Cancel booking** gives the same message (the API's `409 too_late`) and the link keeps working. Set the cutoff back to 1 day.
15. **Unavailable.** Switch **Public booking** off in Settings and reload the booking page within a minute: the page may still show for up to 60 seconds (it is cached), but choosing a service and a person then shows "This booking page isn't available". After a minute the page itself shows it. `http://localhost:3000/book/no-such-business` shows exactly the same page. Switch public booking back on.
16. **Keyboard only.** Reload the booking page and do a whole booking with Tab, Shift+Tab, Enter, Space and the arrow keys. Every control shows the indigo focus ring, and after each step focus moves to the step's heading.

**Test on a real phone over your Wi-Fi.** Your phone and PC must be on the same **home or office** network.

> **Safety:** do this only on a network you trust. **Never on public Wi-Fi** (cafés, hotels, airports): the API and web app would be reachable by everyone on that network. When Windows Firewall asks whether Python and Node may communicate, tick **Private networks** only and **never Public**; if your Wi-Fi is marked Public, change it in Settings > Network & internet > Wi-Fi > (your network) > Network profile type > **Private**. **Stop both servers (Ctrl+C) when you are done.**

1. Find your PC's address:
```
ipconfig
```
   Look under "Wireless LAN adapter Wi-Fi" for `IPv4 Address`, for example `192.168.1.20`. Use yours wherever `192.168.1.20` appears below.
2. API (terminal 1), in `backend` with the venv active:
```
$env:CORS_ORIGINS='["http://localhost:3000","http://192.168.1.20:3000"]'
$env:APP_BASE_URL="http://192.168.1.20:3000"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```
   The API must run this way, in PowerShell: the `api` container of step 10 answers your own computer only (if it runs, `docker compose stop api` first). PostgreSQL and Redis stay closed to the phone; it never needs them. `--host 0.0.0.0` listens on the Wi-Fi address too; `APP_BASE_URL` makes the manage link point at the address your phone can open.
3. Web app (terminal 3), in `frontend`. In `.env.local` set `NEXT_PUBLIC_API_URL=http://192.168.1.20:8000` and `NEXT_PUBLIC_APP_URL=http://192.168.1.20:3000`, then:
```
$env:DEV_ALLOWED_ORIGINS="192.168.1.20"
npm run dev -- -H 0.0.0.0
```
   Expected: `Network: http://192.168.1.20:3000` in the output. If Windows Firewall asks, allow **Private networks** only.
4. On the phone, open `http://192.168.1.20:3000/book/<your-slug>` and book. Check: everything fits at phone width without sideways scrolling (except the day strip, which scrolls), the buttons are easy to hit with a thumb, the phone keypad opens for the phone field, **Copy link** works (or selects the link), and **Add to calendar** offers the phone's calendar.
5. Share the link to yourself on WhatsApp from the phone to see the preview. (WhatsApp's servers cannot reach your PC, so a preview with title and description only appears once the app is deployed on a public address; locally you see a plain link.)
6. **Afterwards:** Ctrl+C in both terminals, and set `.env.local` back to `http://localhost:8000` and `http://localhost:3000`. The `$env:` values disappear when you close the terminals.

**Checks** in `frontend`: `npm run lint`, `npm run typecheck`, `npm test` (expected `Tests  376 passed`), `npm run build` (lists `/book/[slug]` and `/book/[slug]/manage`), and `npm run api:types` followed by `git status` (no change). In `backend`: `pytest -q` (expected `1017 passed`) and `ruff check .`.

## 9f. End-to-end tests (Phase 3b step 4)
Ten journeys, and tests of forms before JavaScript has loaded, in a real browser (Chromium) against the real stack: a migrated database, the API, the email worker, the publisher and the production build of the web app. One command prepares and starts all of it, and stops it at the end.

You need Docker Desktop running and the venv from step 4. The tests use their own ports (3100 and 8100), database (`platform_e2e`) and Redis database (14), so your development data is safe and `npm run dev` can stay open.

**Once**, in `frontend`:
```
docker compose up -d postgres redis
cd frontend
npm ci
npx playwright install chromium
```
Expected: Chromium is downloaded to `%LOCALAPPDATA%\ms-playwright` (a few hundred MB; nothing at all if it is there already).

**Run them**, in `frontend`. The venv does not need to be active: the command finds `backend\.venv` itself.
```
npm run e2e
```
Expected, after about two minutes (most of it is the build):
```
> Recreate the end-to-end database
database platform_e2e recreated and migrated, Redis database emptied
> Build the web app
...
> End-to-end tests
Running 15 tests using 1 worker
  16 passed
```
Lines starting with `[api]`, `[worker]`, `[publisher]` or `[web]` are the servers' own output.

**Useful variations** (everything after `--` goes to Playwright):
```
npm run e2e -- public-booking              # one file
npm run e2e -- -g "same slot"              # tests by name
npm run e2e -- --skip-build                # reuse the last build: only when just the tests changed
npm run e2e -- --skip-build --ui           # watch and step through the tests
npm run e2e -- --skip-build --repeat-each=5   # look for flaky tests
```

**When a test fails**, the terminal names the step and the reason. For the whole story:
```
npx playwright show-report
```
opens the report with screenshots and a **trace**: every click, request and console line, with the page as it was at that moment. The videos are in `frontend\test-results\<test>\videos`. In CI, open the failed run on GitHub, download the `e2e-failure` artifact at the bottom of the page, unzip it, and run `npx playwright show-report <folder>\playwright-report`.

**Afterwards:** the build in `frontend\.next` now points at the test API on port 8100. `npm run dev` is not affected, but run `npm run build` again before using `npm start`.

## 9g. Invitations and members (Phase 3b step 5)
Owners and managers invite people from **Team**, and see everyone who can log in. Start the four terminals as in 9c. After pulling, this step needs a **migration**. With the venv active, in `backend`:
```
alembic upgrade head
```
Expected: `Running upgrade 0012 -> 0013`. Then restart the API and the worker, and run `npm ci` in `frontend`.

You need `you@example.com` from 9c, with Asha and Ben on the team. Use a normal window for the owner and a private window for the invited person. The links are in the worker's terminal (`EMAIL_PROVIDER=console`).

*A new person*
1. As `you@example.com`, open **Team**, and under Members click **Invite someone**. Email `ben@example.com`, role **Staff**, Team member **Ben**, **Send invitation**. Expected: "Invitation sent", and a row under Invitations marked **Pending** with "For Ben" and the date it works until.
2. Invite `ben@example.com` again. Expected: a red message at the email field: there is already an open invitation. Invite `staff@example.com`: they already belong to the business.
3. Copy the `/accept-invite#token=...` link from the worker's terminal into the private window. Expected: "Join Asha Hair Studio", the email filled in and not editable, and an address bar **without** the token.
4. Choose a password (10 characters or more), type it twice, **Create account and join**. Expected: "You have joined the team". Click **Log in** and log in. Expected: the **Staff** badge, and only Ben's bookings on Today, Calendar and Bookings.
5. Open **Team** as Ben. Expected: no member list and no Add or Invite buttons, only "Your access" with **Leave this business**.
6. Paste the same link again. Expected: "This invitation does not work". Each link works once.

*Resend, revoke, wrong account*
7. As the owner, invite `new@example.com`, then click **Resend** in its row. Expected: "Invitation sent again". The first link in the worker's terminal no longer works, the second one does.
8. Open the working link in the private window, still logged in as Ben. Expected: "This invitation is for someone else", with both addresses and **Log out and continue**. Click it. Expected: the form to choose a password for `new@example.com`. Do not send it.
9. As the owner, **Revoke** that invitation and confirm. Expected: the row disappears, and the link says it does not work.

*Roles*
10. As the owner, click **Change role** on `ben@example.com`, choose **Manager** and confirm. In the private window, log in as Ben. Expected: a **Manager** badge and the Members list, with no Change role buttons, and **Remove** only for staff.
11. As the owner, open Ben's **Change role** and choose **Owner**. Expected: a warning that owners can remove you, and a **Your password** field. A wrong password is refused at the field. Cancel. (Ten wrong passwords in a row lock this and your login for a while, together.)
12. Look at the end of the Members section. Expected: "You are the only owner. To leave, make someone else an owner first."

*Removing, and coming back*
13. Leave Ben's window open on **Bookings**. As the owner, **Remove** `ben@example.com` and confirm. Expected: Ben stays on the team list, now with **No login**.
14. In Ben's window, change the **Status** filter. Expected: the login page, at once. Log in again. Expected: "Create a business", with "You do not belong to a business at the moment." Do not create one yet: that is step 9h.
15. Invite `ben@example.com` once more and open the new link. Expected: it asks for their **existing** password, with "Forgot your password?" and a note to open the invitation email again after a reset. **Log in and accept**. Expected: Today, in your business.

*Business names*
16. Log out, open **Create an account**, and use the business name `Visit evil.com`. Expected: a red message at the business name, and no account. "Dr. Mehta" is fine; "Dr.Mehta" asks for a space, because it looks exactly like a web address.

**Limits:** 20 invitation emails a day per business (resends count), 3 resends a day per invitation, 5 a day to one address across all businesses.

**Checks** in `frontend`: `npm run lint`, `npm run typecheck`, `npm test` (expected `Tests  376 passed`), `npm run build`, `npm run e2e` (expected `16 passed`), and `npm run api:types` followed by `git status` (no change). In `backend`: `pytest -q` (expected `1017 passed`) and `ruff check .`.

## 9h. A new business with an existing account (Phase 3b step 6)
There is no migration. Restart the API and the worker, and run `npm run dev` as before. You need `you@example.com` and `ben@example.com` from 9g.

*Someone with no business*
1. As `you@example.com`, open **Team** and **Remove** `ben@example.com`. In the private window, log in as Ben. Expected: "Create a business", which also says they can ask to be invited again.
2. Type `Visit evil.com` and click **Create business**. Expected: a red message at the name.
3. Reload the page. Expected: the login page. This login is not a session, and a reload forgets it. Log in again.
4. Wait a little over 5 minutes, then type `Ben's Barbers` and click **Create business**. Expected: the login page, saying "Your login timed out". Log in again.
5. Create `Ben's Barbers`. Expected: Today in the new business, an **Owner** badge, and "Get ready for bookings", whose first step is **Check your timezone and country** ("Now UTC, no country."). Team, Services and Customers are empty.
6. Log out and in again. Expected: straight to Today, because there is one business to open.

*A second business*
7. As `you@example.com`, open the menu with your email address at the bottom left. Expected: **Create a business**, even with only one business. On a phone it is under **More**.
8. Open a second tab on the dashboard. In the first, choose **Create a business** and type `asha hair studio`. Expected: "You already own a business with this name", because capitals do not count.
9. Create `Asha Beauty`. Expected: Today in the new business, with the same setup steps. The second tab moves to it by itself.
10. Open the menu again. Expected: Asha Hair Studio under **Switch business**. Switch back: its bookings and team are as before.

*The email*
11. Log out and sign up with `you@example.com`. Expected: "Check your email", as for any address. In the worker's terminal, "Someone tried to sign up with your email" says you can log in and create another business.

**Limits:** 3 new businesses a day per person. Refused tries do not count.

**Checks:** the same as in 9g.

## 9i. Booking emails (Phase 4a)
Stop the API and the worker (Ctrl+C). Run the `roles.sql` commands and `alembic upgrade head` from step 5. Expected: `Running upgrade 0013 -> 0014`. Then start the API (6), the worker (7), the publisher (7b) and the web app (9b).

You need `you@example.com` with a confirmed address, a service, and Asha with hours. Emails appear in the **worker's** terminal.

*An online booking*
1. Open your booking link in a private window and book a time at least two days ahead, with the email `priya@example.com` and a note. Expected: under "You're booked", "A confirmation email is on its way" with that address.
2. The publisher's terminal shows two `delivered booking.created` lines, the worker's two emails:
   - to `priya@example.com`, "Your booking is confirmed": the time with "Kolkata time (GMT+5:30)", a `/manage#t=` link, and **no** name and **no** note;
   - to `you@example.com`, "New online booking": the customer's name and a link to the booking.
3. Open the link from the first email and cancel. Expected: "Your booking is cancelled" to Priya, "A booking was cancelled" to you.
4. Book again **without** an email, with the same phone number. Expected on the page: "Save the link above". The worker says `not sent: no email address`, although the customer has one on file.

*From the dashboard*
5. **New booking**, find Priya. Expected: "Confirmation email" shows `priya@example.com`. Change it to `mum@example.com` and book. The confirmation goes there; the booking shows **Email given**, and Priya's own details are unchanged.
6. Make another one with **Email the customer about this booking** switched off. Expected: `customer emails are switched off for this booking`, and the drawer says "Off for this booking". Cancel it: no email either.
7. **Settings** > **Email owners about online bookings**: off, save. Book online. Expected: only the customer's email. Switch it on again.

*Before the owner has confirmed their address*
8. Sign up with a new address and do **not** open the verify link. Expected on Today and in Settings: "Your customers get no emails yet". Set up a service and a person, and book online with an email address. Expected: the page says "Save the link above", and no email is sent. Open the verify link: the warning is gone, and new online bookings promise an email (after up to a minute: the page is cached).

*When something is down*
9. Stop the publisher, make a booking, start it again. Expected: the emails go out then.
10. Start a second publisher in another terminal and make a few bookings. Expected: each delivery appears in only one of the two.
11. `docker compose stop redis`, wait for errors in both terminals, `docker compose start redis`. Expected: the worker and the publisher carry on by themselves.

**What happened to an email?** From the project folder:
```
docker compose exec -T postgres psql -U owner -d platform -c "SELECT created_at, template, recipient, status, attempts, last_error FROM notification_log ORDER BY created_at DESC LIMIT 20"
```
`sent`, `retrying`, `skipped` (with the reason), `dead` (given up), or `sending` (an attempt is running, or the worker stopped in the middle of one).

**Deliveries that were given up** (also an ERROR `is dead after 10 attempts` in the publisher's log):
```
docker compose exec -T postgres psql -U owner -d platform -c "SELECT d.id, d.tenant_id, e.event_type, d.target, d.attempts, d.last_error, d.updated_at FROM outbox_deliveries d JOIN outbox_events e ON e.id = d.event_id WHERE d.status = 'dead' ORDER BY d.updated_at DESC"
```
Once the cause is fixed, try one again (safe: an email already sent is not sent twice):
```
docker compose exec -T postgres psql -U owner -d platform -c "UPDATE outbox_deliveries SET status = 'pending', attempts = 0, next_attempt_at = now() WHERE id = '<id>'"
```

**Cleanup by hand:** in `backend`, `python -m app.publisher.cleanup`. What is deleted, and when, is in UNDERSTANDING.md ("Retention").

**Checks:** the same as in 9g.

## 9j. Automatic emails (Phase 4b-1)
Reminders, review requests, missed-visit emails and the owners' daily summary. n8n asks for them (9k). Here you do it by hand, with PowerShell calls in its place, which shows every rule without waiting.

**First, bring an existing local database up to date.** Stop the API, the worker and the publisher (Ctrl+C), and open a terminal in the project folder.

1. The new role `automation`. This only adds roles that are missing:
```
Get-Content infra\postgres\roles.sql | docker compose exec -T postgres psql -U owner -d platform -v ON_ERROR_STOP=1
docker compose exec -T postgres psql -U owner -d platform -tAc "SELECT rolname FROM pg_roles WHERE rolname = 'automation'"
```
Expected: `DO`, then `automation`.

2. Two new settings. `UNSUBSCRIBE_SECRET` signs the unsubscribe links; `API_PUBLIC_URL` is the API's own address, which mail providers call. This generates a secret and writes both to `backend\.env`, which Git ignores:
```
cd backend
.venv\Scripts\Activate.ps1
$secret = python -c "import secrets; print(secrets.token_urlsafe(48))"
Add-Content -Encoding ascii .env "`r`nUNSUBSCRIBE_SECRET=$secret`r`nAPI_PUBLIC_URL=http://localhost:8000"
```
Expected: no output. In development both have defaults, so this is practice for a real server, where the app refuses to start without them (step 11). If you run everything in Docker (step 10), put the same two lines in the `.env` of the project folder instead. Keep the secret: with a new one, the unsubscribe links in emails already sent stop working.

3. The migration:
```
alembic upgrade head
```
Expected: `Running upgrade 0014 -> 0015`.

4. Start the API (6), the worker (7), the publisher (7b) and the web app (9b) again, each in its own terminal, and the internal API in one more:
```
cd backend
.venv\Scripts\Activate.ps1
uvicorn app.internal_main:app --host 127.0.0.1 --port 8001
```
Expected: `Uvicorn running on http://127.0.0.1:8001`. It has no `/docs` page, on purpose.

**The service credential.** In the terminal from step 1 (in `backend`, venv active):
```
$token = python -m app.automation.credential create
$n8n = @{ Authorization = "Bearer $token" }
```
Expected: one line, `This token is given only once. Store it now.` The token itself goes straight into the variable and is not shown; only its hash is in the database. Closed the terminal? Make a new one: `$token = python -m app.automation.credential rotate --overlap-hours 0`, then the second line again.

**Prepare the calls.** In the same terminal. This needs the business from 8b, with its owner's address confirmed:
```
$api = "http://localhost:8000"
$internal = "http://127.0.0.1:8001/internal/automation"
$login = @{ email = "you@example.com"; password = "a long password" } | ConvertTo-Json
$session = Invoke-RestMethod -Method Post -Uri "$api/auth/login" -ContentType "application/json" -Body $login
$auth = @{ Authorization = "Bearer $($session.access_token)" }
$tenant = (Invoke-RestMethod -Uri "$api/auth/me" -Headers $auth).tenant
$svc = (Invoke-RestMethod -Uri "$api/services" -Headers $auth)[0]

function Get-Due($kind) { (Invoke-RestMethod -Uri "$internal/due/$kind" -Headers $n8n).items | Where-Object { $_.tenant_id -eq $tenant.id } }
function Send-Message($item) { Invoke-RestMethod -Method Post -Uri "$internal/messages" -Headers $n8n -ContentType "application/json" -Body ($item | ConvertTo-Json) }
function ConvertTo-Item($kind, $visit) { @{ kind = $kind; tenant_id = $tenant.id; booking_id = $visit.id } }
function Invoke-Sql($sql) { docker compose exec -T postgres psql -U owner -d platform -c $sql }
function New-Visit($name, $phone, $email) {
    $day = (Get-Date).AddDays(3).ToString("yyyy-MM-dd")
    $slot = (Invoke-RestMethod -Uri "$api/availability?service_id=$($svc.id)&from=$day" -Headers $auth).slots[0]
    $body = @{ service_id = $svc.id; start_at = $slot.start_at; customer = @{ name = $name; phone = $phone; email = $email } } | ConvertTo-Json
    $key = $auth + @{ "Idempotency-Key" = [guid]::NewGuid().ToString() }
    Invoke-RestMethod -Method Post -Uri "$api/bookings" -Headers $key -ContentType "application/json" -Body $body
}
function Set-Visit($visit, $start) {
    Invoke-Sql "UPDATE bookings SET start_at = now() + interval '$start', end_at = now() + interval '$start' + interval '30 minutes', blocks_until = now() + interval '$start' + interval '30 minutes', created_at = now() - interval '9 days' WHERE id = '$($visit.id)'"
}
function Set-Status($visit, $status) { Invoke-RestMethod -Method Post -Uri "$api/bookings/$($visit.id)/status" -Headers $auth -ContentType "application/json" -Body (@{ status = $status } | ConvertTo-Json) | Select-Object status, follow_up_sent }
function Set-LocalHour($hour) {
    $shift = $hour - (Get-Date).ToUniversalTime().Hour
    if ($shift -lt -12) { $shift += 24 } elseif ($shift -gt 12) { $shift -= 24 }
    $zone = if ($shift -gt 0) { "Etc/GMT-$shift" } elseif ($shift -lt 0) { "Etc/GMT+$(-$shift)" } else { "Etc/UTC" }
    Invoke-Sql "UPDATE tenants SET timezone = '$zone' WHERE id = '$($tenant.id)'"
}
```
Nobody wants to wait until tomorrow for a reminder, so three of these cheat, and only ever in your local database: `Set-Visit` moves a booking in time, `Invoke-Sql` changes a row, and `Set-LocalHour` gives the business a timezone where it is that hour now (some rules depend on the time of day). A `401` later means your login is over 15 minutes old: run the `$session` and `$auth` lines again.

Make it 10 in the morning for the business:
```
Set-LocalHour 10
```
Expected: `UPDATE 1`, here and after every `Set-...` below that changes the database.

*A reminder*
```
$a = New-Visit "Priya" "+919812345601" "priya@example.com"
Set-Visit $a "23 hours"
Get-Due reminder
$first = Get-Due reminder | Select-Object -First 1 | ForEach-Object { Send-Message $_ }
$first
Send-Message (ConvertTo-Item reminder $a)
Get-Due reminder
```
Expected: one item with only `kind`, `tenant_id`, `booking_id` and an empty `local_date`; then `status : accepted` with a `message_id`; then the same answer again, with the same `message_id`; then nothing, because it is no longer due. The worker's terminal shows **one** "Reminder: your booking is coming up" to `priya@example.com`. (Every `New-Visit` also sends an ordinary confirmation, sometimes `not sent: the booking has already started`; ignore those.)

*Reminders that are refused*
```
$b = New-Visit "Ravi" "+919812345602" "ravi@example.com"
Set-Visit $b "1 hour"
Send-Message (ConvertTo-Item reminder $b)
$c = New-Visit "Meena" "+919812345603" "meena@example.com"
Invoke-Sql "UPDATE bookings SET start_at = now() + interval '20 hours', end_at = now() + interval '21 hours', blocks_until = now() + interval '21 hours' WHERE id = '$($c.id)'"
Send-Message (ConvertTo-Item reminder $c)
```
Expected: `refused` with `too_late` (less than 2 hours before), then `refused` with `booked_too_late` (booked less than 24 hours ahead). A refusal is a normal answer, not an error.

*A review request*
```
$on = @{ review_request_emails = $true; review_link = "https://g.page/r/example/review"; no_show_emails = $true } | ConvertTo-Json
Invoke-RestMethod -Method Patch -Uri "$api/booking-settings" -Headers $auth -ContentType "application/json" -Body $on | Select-Object review_request_emails, review_link, no_show_emails
Invoke-Sql "UPDATE tenants SET review_requests_since = now() - interval '9 days', no_show_emails_since = now() - interval '9 days' WHERE id = '$($tenant.id)'"
$d = New-Visit "Priya" "+919812345601" "priya@example.com"
Set-Visit $d "-5 hours"
Set-Status $d completed
Send-Message (ConvertTo-Item review_request $d)
Invoke-Sql "UPDATE bookings SET status_changed_at = now() - interval '3 hours' WHERE id = '$($d.id)'"
Get-Due review_request | ForEach-Object { Send-Message $_ }
```
Expected: the settings; `completed` with `follow_up_sent : False`; `refused` with `too_early` (it waits 2 hours after the mark); then, with the mark 3 hours old, `accepted`. The worker shows "How was your visit?" with the review link, an unsubscribe link, and above the text two `List-Unsubscribe` lines, the headers behind the unsubscribe button of mail apps. (Follow-ups are sent only for visits marked after the switch was turned on, which is why the SQL moves that moment too.)

The outcome is now final, and the same customer is not asked again:
```
try { Set-Status $d no_show } catch { $_.ErrorDetails.Message }
$e = New-Visit "Priya" "+919812345601" "priya@example.com"
Set-Visit $e "-7 hours"
Set-Status $e completed
Invoke-Sql "UPDATE bookings SET status_changed_at = now() - interval '3 hours' WHERE id = '$($e.id)'"
Send-Message (ConvertTo-Item review_request $e)
```
Expected: an error with `"code":"follow_up_sent"` (wait a second and repeat if the worker had not sent it yet), and `refused` with `asked_recently`.

*A missed visit*
```
$f = New-Visit "Sunil" "+919812345604" "sunil@example.com"
Set-Visit $f "-26 hours"
Set-Status $f no_show
Invoke-Sql "UPDATE bookings SET status_changed_at = now() - interval '1 day' WHERE id = '$($f.id)'"
Set-LocalHour 22
Send-Message (ConvertTo-Item no_show $f)
Set-LocalHour 10
Send-Message (ConvertTo-Item no_show $f)
```
Expected: `quiet_hours` at 10 in the evening, `accepted` in the morning. The worker shows "We missed you".

*A customer who has booked again*
```
$g = New-Visit "Meena" "+919812345603" "meena@example.com"
Set-Visit $g "-28 hours"
Set-Status $g no_show
Invoke-Sql "UPDATE bookings SET status_changed_at = now() - interval '1 day' WHERE id = '$($g.id)'"
Send-Message (ConvertTo-Item no_show $g)
```
Expected: `already_rebooked`: Meena still has the visit in 20 hours.

*Unsubscribing*

Open the unsubscribe link from "We missed you" in the browser. Expected: "Unsubscribe from My Salon?". Press **Unsubscribe**. Expected: "You are unsubscribed". Then:
```
$h = New-Visit "Sunil" "+919812345604" "sunil@example.com"
Set-Visit $h "-30 hours"
Set-Status $h no_show
Invoke-Sql "UPDATE bookings SET status_changed_at = now() - interval '1 day' WHERE id = '$($h.id)'"
Send-Message (ConvertTo-Item no_show $h)
$i = New-Visit "Sunil" "+919812345604" "sunil@example.com"
Set-Visit $i "22 hours"
Send-Message (ConvertTo-Item reminder $i)
```
Expected: the missed-visit email is `refused` with `unsubscribed`; the reminder is `accepted`, because it is about a booking they made.

What a mail app's own button does, with the address between `<` and `>` in the `List-Unsubscribe` line of "How was your visit?":
```
$oneClick = "PASTE-THE-ADDRESS"
(Invoke-WebRequest -UseBasicParsing -Method Post -Uri $oneClick -Body "List-Unsubscribe=One-Click").StatusCode
```
Expected: `200`, every time you repeat it. The API's terminal shows `/unsubscribe/one-click?t=[hidden]`: the token stays out of the log.

*The daily summary*
```
$day = Get-Due daily_summary
$day
Send-Message $day
Send-Message $day
```
Expected: one item with a `local_date` instead of a `booking_id`; the same `accepted` answer twice; and one "Your day at a glance" to you, with two numbers and links to the dashboard, and no names.

*Who may call*
```
try { Invoke-RestMethod -Uri "$internal/due/reminder" } catch { $_.ErrorDetails.Message }
try { Invoke-RestMethod -Uri "$internal/due/reminder" -Headers $auth } catch { $_.ErrorDetails.Message }
try { Send-Message @{ kind = "reminder"; tenant_id = [guid]::NewGuid(); booking_id = $a.id } } catch { $_.ErrorDetails.Message }
try { Invoke-RestMethod -Uri "$api/internal/automation/due/reminder" -Headers $n8n } catch { $_.ErrorDetails.Message }
```
Expected: `invalid service credential` twice (your login does not open this door); `no such business or booking` for a real booking with the wrong business; `Not Found` from the public API, which does not have these addresses at all.

*A new credential, without a gap*
```
$token = python -m app.automation.credential rotate
python -m app.automation.credential list
$n8n = @{ Authorization = "Bearer $token" }
Get-Due reminder
```
Expected: two credentials, the old one with an expiry 24 hours from now, and no error from the last call. `python -m app.automation.credential revoke all` stops every one at once.

*In the dashboard* (sign in as the owner)
1. **Settings** > **Automatic emails**: four switches, each with **Preview**. Preview "Ask for a review". Expected: the email with an example visit, and "The review link opens g.page".
2. Put `https://google.com@evil.example/` in **Review link** and save. Expected: refused, because that address opens evil.example.
3. **Bookings**, open one of Priya's visits with "Follow-up: Email sent". Expected: no button to change it. Mark another past visit as completed. Expected: **Change to no-show** appears.

**Afterwards**, give the business its timezone back:
```
Invoke-RestMethod -Method Patch -Uri "$api/booking-settings" -Headers $auth -ContentType "application/json" -Body '{"timezone": "Asia/Kolkata"}' | Select-Object timezone
```

**What was asked for, and why was it refused?**
```
Invoke-Sql "SELECT created_at, kind, status, reason, attempted_at, dropped_at FROM automated_messages ORDER BY created_at DESC LIMIT 20"
```
Refusals that may still change (`too_early`, `quiet_hours`, a switch that is off) are not stored. `dropped_at` means accepted, but no longer right when the worker came to it; `notification_log` (9i) has the reason.

**Checks:** the same as in 9g.

## 9k. n8n sends the automatic emails (Phase 4b-2)
In 9j you asked for each email. Now n8n does, every few minutes. n8n and the internal API run in Docker; the API, the worker, the publisher and the web app stay on Windows, and both sides use the same local database.

All commands run in the project folder, except where a step says `cd backend`.

**1. The migration.** Stop the worker and the publisher (Ctrl+C), then:
```
cd backend
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
alembic upgrade head
cd ..
```
Expected: `Running upgrade 0015 -> 0016`.

**2. Two settings for the alarms**, in `backend\.env`: who gets them, and no waiting time after a start, so that you can see the second alarm soon. On a server leave the second one out; the default is 20 minutes, which gives n8n time after a full restart.
```
Add-Content -Encoding ascii backend\.env "`r`nOPERATOR_EMAIL=operator@example.com`r`nSILENCE_ALARM_GRACE_MINUTES=0"
```
Start the worker (7) and the publisher (7b) again, each in its own terminal, so that they read them.

**3. The settings of the containers.** The internal API in Docker reads `.env` in the project folder, n8n reads `infra\n8n\.env`:
```
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
if (-not (Test-Path infra\n8n\.env)) {
    $key = python -c "import secrets; print(secrets.token_hex(32))"
    Set-Content -Encoding ascii infra\n8n\.env "N8N_ENCRYPTION_KEY=$key"
    Remove-Variable key
}
```
Expected: no output. The second file holds one secret: the key with which n8n encrypts the credential it stores. The key is not shown.

**Back the key up now, away from the n8n backups of step 11.** Open the file (`notepad infra\n8n\.env`) and copy the line into your password manager. Whoever has both the backup and the key has the credential. If you lose the key, the stored credential is lost: you then start with an empty n8n and repeat steps 4 to 7. Never change it for an n8n that has run before: n8n then refuses to start (`Mismatching encryption keys`).

**4. Start.** The first time, this downloads n8n (about 1 GB):
```
docker compose up -d --build --wait internal-api n8n n8n-editor
docker compose ps --format "{{.Service}} {{.Status}}"
```
Expected: `internal-api`, `n8n (healthy)` and `n8n-editor`, next to `postgres` and `redis`. n8n needs about half a minute.

**5. What can n8n reach?** This runs inside its container and tries your databases, the API, your computer and the internet:
```
$addresses = "postgres:5432", "redis:6379" | ForEach-Object {
    $name, $port = $_ -split ":"
    $networks = (docker inspect (docker compose ps -q $name) | ConvertFrom-Json).NetworkSettings.Networks
    $networks.PSObject.Properties | ForEach-Object { "$($_.Value.IPAddress):$port" }
}
Get-Content infra\n8n\isolation.mjs | docker compose exec -T n8n node --input-type=module - $addresses
```
Expected: `ok` on every line: `internal-api:8001 ANSWERS`, and everything else `has no address here` or `cannot be reached`. A `FAIL` means n8n can reach something it should not: stop it (`docker compose stop n8n`) and look at `networks` in `docker-compose.yml`.

**6. The owner account.** Open http://localhost:5678. The first visit asks for an email address, a name and a password: this account exists only in your n8n, and the address is not checked. Skip any questions that follow. Do this right away: until then, whoever opens the page first becomes the owner. (The page is reachable from your computer only.)

**7. The credential.** This makes a service credential (as in 9j) and stores it in n8n, without showing it. If you made one in 9j, use `rotate` instead of `create`:
```
cd backend
python -m app.automation.credential create | ..\infra\n8n\credential.ps1
cd ..
```
Expected: `This token is given only once. Store it now.` (it was: in n8n), then `The credential 'internal-api' is stored in n8n.` If Windows says that running scripts is disabled, run `Set-ExecutionPolicy -Scope Process RemoteSigned` in this terminal and repeat with `rotate`.

Look at it in n8n: **Credentials** > **internal-api**. "Allowed HTTP Request Domains" is `Specific Domains`, `internal-api`: n8n sends the token nowhere else.

**8. The workflows.**
```
.\infra\n8n\import.ps1
```
Expected: `Imported 6 workflows.`, six lines `Published ...`, `Done.` It takes about half a minute. In n8n, **Workflows** now lists six, all published:

| Workflow | Runs |
| --- | --- |
| Automation: reminders | every 5 minutes |
| Automation: review requests, missed visits, daily summaries | every 15 minutes |
| Automation: send due messages | when one of those four calls it: it does the work |
| Automation: tell the operator | when one of those four fails |

The minutes count from the moment of publishing, so the first reminder run comes 5 minutes later.

When you open a workflow, n8n may show a "Production Checklist". Close it: errors are reported already, and MCP access stays off.

**9. Watch a run.** Make a reminder due: in the terminal of 9j, with its functions (its "Prepare the calls" block):
```
$j = New-Visit "Kiran" "+919812345605" "kiran@example.com"
Set-Visit $j "23 hours"
```
Within 5 minutes the worker's terminal shows "Reminder: your booking is coming up" to `kiran@example.com`. In n8n, open **Automation: send due messages** > **Executions** and select the newest one: the green path shows the due list, one round for the visit, and the answer `accepted`.

Every run is listed there, for 7 days. Nearly all of them find nothing to do.

**10. Break it, and see both alarms.**

*The first alarm: a workflow fails.* Take away the function behind the reminders' due list, so that the internal API answers with an error:
```
docker compose exec -T postgres psql -U owner -d platform -c "REVOKE EXECUTE ON FUNCTION automation_due_reminders(integer, uuid) FROM app_user"
```
Expected: `REVOKE`. At its next run (within 5 minutes), n8n tries three times and gives up. The worker's terminal shows "An automatic email workflow failed" to `operator@example.com`, with the ids of the workflow and the run, and a link to it. The next failures within an hour send nothing. Repair it:
```
docker compose exec -T postgres psql -U owner -d platform -c "GRANT EXECUTE ON FUNCTION automation_due_reminders(integer, uuid) TO app_user"
```
Expected: `GRANT`.

*The second alarm: n8n is gone.* Wait for one good run after the repair. Then stop n8n, and move the last poll back in time instead of waiting for half an hour:
```
docker compose stop n8n
docker compose exec -T postgres psql -U owner -d platform -c "UPDATE automation_polls SET last_ok_at = now() - interval '31 minutes' WHERE kind = 'reminder'"
```
Expected: `UPDATE 1` (`UPDATE 0` means there has been no run yet). Within a minute the worker shows "Automatic emails have stopped", once. Start n8n again:
```
docker compose start n8n
```
After its next reminder run, within about 5 minutes: "Automatic emails are running again".

Two things to know about these alarms:
- A **wrong or expired credential** cannot raise the first alarm, because the report itself is refused too. The second one tells you, after 30 minutes (60 for the three slower kinds).
- With the usual 20 minutes of `SILENCE_ALARM_GRACE_MINUTES`, a publisher that restarts again and again before that never raises the second alarm. And if the database, Redis, the publisher, the worker or the email provider is down, neither alarm arrives. That needs monitoring from outside (Phase 8).

**11. Stop, restart, back up, restore**

*Stop and restart.* `docker compose stop n8n` and `docker compose start n8n`. Published workflows continue by themselves; runs missed meanwhile are skipped, and the next one finds everything that is still due. Never use `docker compose down -v`: `-v` deletes the data of n8n, and of PostgreSQL too.

*Back up.* n8n keeps everything in one SQLite file. A copy made while n8n writes to it can be broken, so stop it first:
```
$folder = "$HOME\n8n-backup"
New-Item -ItemType Directory -Force $folder | Out-Null
$name = "n8n-$(Get-Date -Format yyyy-MM-dd-HHmm).tgz"
docker compose stop n8n
docker compose run --rm --no-deps -v "${folder}:/backup" --entrypoint tar n8n --exclude=./config -czf /backup/$name -C /home/node/.n8n .
docker compose start n8n
Get-ChildItem $folder
```
Expected: the new file, about 1 MB or less. `--exclude=./config` matters: n8n writes its encryption key into that file, and a backup must not contain the key that opens it. n8n makes the file again from `infra\n8n\.env`.

*Restore.* This replaces everything in n8n. `infra\n8n\.env` must hold the key from the time of the backup:
```
docker compose stop n8n
docker compose run --rm --no-deps -v "${folder}:/backup:ro" --entrypoint sh n8n -c "find /home/node/.n8n -mindepth 1 -delete && tar -xzf /backup/$name -C /home/node/.n8n"
docker compose start n8n
```
Then sign in: your account, the credential, the workflows and their history are back.

**12. Change a workflow.** Change it in the editor, then bring it into Git:
```
.\infra\n8n\export.ps1
git diff infra/n8n/workflows
```
Expected: `wrote ...` six times, and only your change in the diff. The script removes what n8n adds, and refuses other node types, other addresses and anything that looks like a secret; CI does the same. After pulling somebody else's change, run `import.ps1`: it overwrites what is in the editor.

**13. A new n8n version.** Stay on `3.x`, on the version that https://hub.docker.com/r/n8nio/n8n/tags shows as `stable`, and read https://docs.n8n.io/changelog first. An upgrade changes n8n's database, and an older n8n cannot read it any more: the way back is the backup.
1. Back up (step 11).
2. In `docker-compose.yml`, change both the version and the digest. `docker buildx imagetools inspect n8nio/n8n:3.x.y` prints the digest.
3. `python infra\n8n\check\run.py`: the new version, with our workflows, against a throwaway copy of the backend. About two and a half minutes, and it touches neither your database nor your n8n. Expected: `all good`.
4. `docker compose up -d --wait n8n`, then look at the next run.

**Afterwards**, take `SILENCE_ALARM_GRACE_MINUTES=0` out of `backend\.env`. To stop n8n for a longer time, `docker compose stop n8n internal-api`; you get one "Automatic emails have stopped" and no more until it runs again.

**Checks:** the same as in 9g, and `python infra\n8n\check\run.py`.

## 9l. The product name (Cadenor)
There is no migration and nothing to install. Restart the API, the worker and `npm run dev`, so that all of them use the new name.

1. With the backend's venv active:
```powershell
cd backend
pytest -q tests/test_product_name.py
```
Expected: all tests pass. If one fails, it prints the file and line that spells a product name by hand.
2. Open http://localhost:3000/login. Expected: "Cadenor" beside the mark, "Log in · Cadenor" as the page title, and the mark (a circle with three threads) as the tab icon. Browsers keep tab icons for a long time: if you still see an "N", open the page in a private window.
3. Open http://localhost:3000/nothing-here. Expected: "This page is not in the book."
4. Open http://localhost:8000/docs. Expected: "Cadenor API".
5. Ask for a password reset. Expected in the worker's terminal: "Someone asked to reset the password for your Cadenor account."

Common error: an email or `/docs` still shows the earlier name. That program still runs the old code: stop it with Ctrl+C and start it again. If `EMAIL_FROM` is set in your `.env`, it wins over the default sender.

**On a server, before you deploy a change to an email's text:** wait until the email queue is empty. An email that is retried after the change has another body under the same key, and Resend refuses that.

## 9m. WhatsApp: receive and answer (Phase 5a)
Someone writes to a business's WhatsApp number, and the business answers with its booking link. Part A plays Meta on your own computer and needs no account. Part B uses Meta's free test number.

WhatsApp is off by default. If you skip this section, everything else works as before; you only need steps 1 and 2 once.

### Part A: without Meta
**1. The new role.** In the project folder:
```
Get-Content infra\postgres\roles.sql | docker compose exec -T postgres psql -U owner -d platform -v ON_ERROR_STOP=1
```
Expected: `DO`.

**2. The migration.** Stop the API, the workers and the publisher (Ctrl+C) first:
```
cd backend
.venv\Scripts\Activate.ps1
alembic upgrade head
```
Expected: `Running upgrade 0016 -> 0017`.

**3. Settings.** This makes two random words and writes them to `backend\.env`, which Git ignores:
```
$app = python -c "import secrets; print(secrets.token_hex(16))"
$verify = python -c "import secrets; print(secrets.token_hex(16))"
Add-Content -Encoding ascii .env "`r`nWHATSAPP_ENABLED=true`r`nWHATSAPP_PROVIDER=test`r`nWHATSAPP_APP_SECRET=$app`r`nWHATSAPP_VERIFY_TOKEN=$verify"
```
`test` keeps every reply in Redis for an hour. `console` prints it in the sender's terminal instead. Both send nothing.

**4. Give a business the number.** You need its slug, the last part of its booking page's address (`/book/<slug>`). Any digits will do as the number's id for now:
```
python -m app.whatsapp.numbers assign <slug> 106540352242922
python -m app.whatsapp.numbers list
```
Expected: `106540352242922 now belongs to <slug>`, then one line that says `active`.

**5. Start the programs**, each in its own terminal (`cd backend`, then `.venv\Scripts\Activate.ps1`). The publisher (7b) must run too.
```
uvicorn app.whatsapp_main:app --host 127.0.0.1 --port 8002
python -m app.whatsapp.intake
python -m app.whatsapp.sender
```
Expected: `Uvicorn running on http://127.0.0.1:8002`, `WhatsApp intake started`, `WhatsApp sender started with provider test`.

**6. Be a customer:**
```
python -m app.whatsapp.simulate message "Hello, are you open on Sunday?"
python -m app.whatsapp.simulate outbox
```
Expected: `webhook answered 200`. A few seconds later the outbox shows the reply with its id: `Hello, this is <business>. You can book an appointment here: ...`. The terminals show ids only, never the text or the phone number.

**7. Say what became of it**, with the id from the outbox:
```
python -m app.whatsapp.simulate status <id> read
python -m app.whatsapp.simulate status <id> delivered
```
Expected in the intake terminal: `accepted -> read`. The second call changes nothing, because a status never moves back.

**8. Things to try:**
- Send a second message. It is stored, but there is no second reply for 12 hours.
- `python -m app.whatsapp.simulate message "Hi" --no-phone --user-id IN.1`: someone with a username, whose number Meta does not tell us.
- Look at what was stored:
```
docker compose exec -T postgres psql -U owner -d platform -c "SELECT direction, type, status, error, body FROM messages ORDER BY created_at"
```

### Part B: Meta's test number
Meta's menus change. These names are from its [get-started page](https://developers.facebook.com/documentation/business-messaging/whatsapp/get-started), read on 2027-01-01.

**1. The app.** At https://developers.facebook.com/apps choose **Create App**, then the use case **Connect with customers through WhatsApp**, and a business portfolio. Meta makes a test account and a test number for you.

**2. Your phone.** On **API Setup**, choose the test number under **From**, and add your own number under **To**. The test number writes only to numbers on this list.

**3. Settings.** Open `backend\.env` in an editor (so that the secrets do not stay in the PowerShell history) and change:
```
WHATSAPP_PROVIDER=meta
WHATSAPP_APP_SECRET=<App settings, Basic, App secret>
WHATSAPP_ACCESS_TOKEN=<API Setup, Generate access token>
```
Meta says only that this temporary token "expires quickly". For more than a try, make a system user's token (step 5 of Meta's page), with `whatsapp_business_messaging` and `whatsapp_business_management`.

**4. The number.** Copy the **Phone number ID** (not the phone number) from API Setup:
```
python -m app.whatsapp.numbers release 106540352242922
python -m app.whatsapp.numbers assign <slug> <phone number ID>
```
Only one number can be active, because there is one token. Restart the three programs of part A, step 5. Expected from the sender: `started with provider meta`.

**5. The tunnel.** Meta needs a public https address. [Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/) give one for a while, without an account:
```
winget install --id Cloudflare.cloudflared
cloudflared tunnel --url http://localhost:8002
```
Open a new terminal after the installation. Expected: an address like `https://some-words.trycloudflare.com`. It forwards port 8002 and nothing else. **Never** start a tunnel for 8000, 8001, 5678, 5432 or 6379.

**6. Check what the world can see:**
```
$t = "https://some-words.trycloudflare.com"
curl.exe -s -o NUL -w "%{http_code}`n" "$t/docs"
curl.exe -s -o NUL -w "%{http_code}`n" "$t/internal/automation/due/reminder"
curl.exe -s -o NUL -w "%{http_code}`n" -X POST -d "{}" "$t/webhooks/whatsapp"
curl.exe -s "$t/health"
```
Expected: `404`, `404`, `401` (no signature) and `{"status":"ok"}`.

**7. Connect the webhook.** In the App Dashboard, WhatsApp, **Configuration**: the callback URL is `https://some-words.trycloudflare.com/webhooks/whatsapp`, the verify token is the value of `WHATSAPP_VERIFY_TOKEN`. Save, then subscribe to the field **messages**. Expected in the webhook terminal: a `GET ... 200`, with `hub.verify_token=[hidden]`.

**8. Write to the test number** from your phone. Expected: the reply arrives within seconds, and the intake terminal shows `accepted -> sent`, then `-> delivered` and `-> read`.

**9. One thing to confirm for us.** Meta's reference for sending does not list the field that carries our own message id, only its changelog and its page about statuses do. After step 8, this must show your message's id, not an empty line:
```
docker compose exec -T postgres psql -U owner -d platform -tAc "SELECT substring(convert_from(body, 'UTF8') FROM 'biz_opaque_callback_data[^,}]*') FROM whatsapp_events WHERE convert_from(body, 'UTF8') LIKE '%statuses%' ORDER BY received_at DESC LIMIT 1"
```
If it is empty, a reply that timed out could not be settled. Tell us before going further.

**10. Afterwards:** stop the tunnel (Ctrl+C) and set `WHATSAPP_ENABLED=false`. A new tunnel has a new address, which you enter in step 7 again.

**In Docker instead:** put the settings in the project folder's `.env`, then `docker compose --profile whatsapp up -d --build`, and the command as `docker compose run --rm api python -m app.whatsapp.numbers list`.

**Before real customers:** a payment method, and an account billed in INR for a business in India (design.md, "WhatsApp messaging"). Since October 2026 each number has 1,000 free replies a month; Meta does not deliver more without a payment method.

| Symptom | Cause and fix |
| --- | --- |
| `role whatsapp_intake is missing` | Part A, step 1 |
| `WhatsApp is off: set WHATSAPP_ENABLED=true` | Part A, step 3; start the program from `backend`, where `.env` is |
| `WHATSAPP_ENABLED=true also needs ...` | The settings it names are empty |
| `webhook answered 401`, or Meta's events get a 401 | `WHATSAPP_APP_SECRET` differs. Restart the webhook app after a change |
| Meta: the callback URL could not be validated | The tunnel or the webhook app is not running, or the verify tokens differ |
| The event is stored, but `ignored` | The phone number ID is not assigned (`numbers list`); Meta's "Test" button sends a made-up one |
| No event arrives when you write | The field **messages** is not subscribed, or the app is in **Dev** mode: Meta says that "some webhooks" are not sent then |
| The message is stored, but there is no reply | One reply in 12 hours; the booking page is switched off; the publisher or the sender is not running |
| `error 131030` | Your phone is not on the **To** list (part B, step 2) |
| `Meta refuses the access token`, and an email to the operator | The token expired: put a new one in `.env` and restart the sender. Waiting replies go out if the customer wrote less than 24 hours ago |
| `error 131047` or `window closed` | More than 24 hours since the customer's last message |
| Status `unknown` | Meta's answer got lost. It is not sent again; the status webhook settles it |
| `another WhatsApp sender is already running` | One at a time. After a crash, wait 30 seconds |

**Checks:** `pytest -q tests/test_whatsapp_webhook.py tests/test_whatsapp_intake.py tests/test_whatsapp_sending.py tests/test_whatsapp_isolation.py` in `backend`.

## 10. Run everything in Docker instead
First make `infra\n8n\.env` as in 9k, step 3. Then:
```
Copy-Item .env.example .env
docker compose up -d --build
docker compose run --rm api alembic upgrade head
docker compose logs -f email-worker outbox-publisher
```
This runs the API on port 8000 (of your own computer only, like the databases), the email worker, the outbox publisher, the internal API and n8n in containers. The internal API has no port on your computer (see "Keeping the internal API internal"). Its credential: `docker compose run --rm -T api python -m app.automation.credential create | .\infra\n8n\credential.ps1`, after the owner account (9k, step 6). Emails appear in the `email-worker` logs.

## 11. Sending real email (staging and production)
In `.env` (or the server's environment):
```
ENVIRONMENT=production
JWT_SECRET=<python -c "import secrets; print(secrets.token_urlsafe(48))">
UNSUBSCRIBE_SECRET=<another one, made the same way>
API_PUBLIC_URL=https://api.cadenor.in
OPERATOR_EMAIL=you@cadenor.in
EMAIL_PROVIDER=resend
RESEND_API_KEY=re_...
EMAIL_FROM=Cadenor <no-reply@mail.cadenor.in>
APP_BASE_URL=https://app.cadenor.in
CORS_ORIGINS=["https://app.cadenor.in"]
```
`CORS_ORIGINS` lists the web app's exact origin (scheme, host and port; no path, no trailing slash). Without it, browsers block the web app's calls to the API. `*` is refused at startup.

Verify the sending domain in Resend first (SPF and DKIM records); until then Resend refuses with a 403, and the worker dead-letters the email. The app refuses to start outside development with the default `JWT_SECRET` or `UNSUBSCRIBE_SECRET`, without an `OPERATOR_EMAIL` (who hears when the automatic emails stop), with an `API_PUBLIC_URL` that is not https, with `EMAIL_PROVIDER=console`, or with `resend` and no key.

**Keep click tracking off in Resend** (Domains > your domain > the **Configuration** tab > tracking metrics; it is off by default, leave it so). With it on, Resend rewrites every link in our HTML emails to point to a tracking address and forwards the click. Verify, reset, invitation and manage links carry a secret token after the `#`, which browsers never send to any server. A rewritten link contains the whole original address, token included, so the tokens would sit in the tracking service's links and logs, and anyone with access to those could reset a password or cancel a booking. Check it by sending yourself a password reset: hover over the link, and it must start with your own `APP_BASE_URL`. Leave open tracking off too; it adds a tracking image we do not need.

## Running behind the reverse proxy (production)
Rate limits key on the client's IP address. Behind Caddy, every connection to the API comes from Caddy, so uvicorn must be told to read the real client IP from the `X-Forwarded-For` header that Caddy adds:
```
uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=<Caddy's IP address>
```
`--forwarded-allow-ips` must be **only the reverse proxy's address**, never `*`.

Why: `X-Forwarded-For` is an ordinary request header, and anyone can send one. uvicorn trusts it only when the connection comes from an address in `--forwarded-allow-ips`. With `*` it trusts it from everyone, so an attacker could put a different fake IP in each request. Every attempt would then look like a new client, and the per-IP and per-(email, IP) login limits would never trigger. Leaving `--proxy-headers` out has the opposite problem: every user shares Caddy's IP, so one person's failed logins would lock out everyone.

Check: `GET /health/ready` returns `"rate_limiting": "ok"`. It returns `"degraded"` when Redis is unreachable. Logins then still work, but nothing is rate limited, so treat it as an alert.

## Keeping the internal API internal (production)
The internal API (port 8001) can ask for emails in every business, so only n8n may reach it. Three locks, from the outside in:
1. **No way in from the internet.** In `docker-compose.yml`, `internal-api` has no `ports`, so only containers on its networks can connect, as `http://internal-api:8001`. Never add `ports` to it. Without Docker, start it with `--host 127.0.0.1`, never `0.0.0.0`.
2. **The proxy does not know it.** Caddy forwards only to `api:8000`, which does not contain these addresses.
3. **The service credential.** Rotate it when someone who knew it leaves (step 9j).

A `Caddyfile` for the public API:
```
{
	# Caddy's own log (errors, for example "the API is down") names addresses too.
	log default {
		format filter {
			request>uri query {
				replace t hidden
			}
		}
	}
}

https://api.cadenor.in {
	log {
		output file /var/log/caddy/api.log
		format filter {
			request>uri query {
				replace t hidden
			}
		}
	}

	@internal path /internal /internal/*
	respond @internal 404

	reverse_proxy api:8000
}
```
The `/internal` rule is a spare: the public API answers 404 there anyway. The two `format filter` blocks keep the unsubscribe token (`?t=`) out of Caddy's logs; the API does the same for its own. Mail providers call that address with the token in it, because the standard for one-click unsubscribing (RFC 8058) leaves no other place.

Check it from **outside**, for example from your own computer:
```
curl.exe -s -o NUL -w "%{http_code}`n" https://api.cadenor.in/internal/automation/due/reminder
(Test-NetConnection api.cadenor.in -Port 8001 -WarningAction SilentlyContinue).TcpTestSucceeded
```
Expected: `404` and `False`. A `401` means the proxy forwards to the internal API: fix that before anything else.

**The WhatsApp webhook on a server.** It gets a name of its own, and the proxy forwards that one path:
```
https://hooks.cadenor.in {
	log {
		output file /var/log/caddy/hooks.log
		format filter {
			request>uri query {
				replace hub.verify_token hidden
			}
		}
	}
	handle /webhooks/whatsapp {
		reverse_proxy whatsapp-webhook:8002
	}
	respond 404
}
```

**The n8n editor on a server.** Whoever controls the editor can send emails for every business. It listens on the server's own `127.0.0.1:5678` only: never put it into the Caddyfile, and never change `ports` of `n8n-editor`. Reach it through an SSH tunnel from your computer:
```
ssh -L 5678:127.0.0.1:5678 you@your-server
```
Then open http://localhost:5678; the links in the alarm emails work too. Make the owner account through the tunnel right after the first start, with a long password, and switch on two-factor authentication in n8n's personal settings. Check it from outside: `(Test-NetConnection api.cadenor.in -Port 5678 -WarningAction SilentlyContinue).TcpTestSucceeded` must be `False`. Run the isolation check (9k, step 5) on the server too. The server needs Docker 28 or newer, which knows isolated networks.

**One-click unsubscribing** works in Gmail and other mail apps only if the email's DKIM signature covers both `List-Unsubscribe` headers. Before launch, send yourself a review request through Resend, open "Show original", and look for `list-unsubscribe` and `list-unsubscribe-post` in the `h=` part of `DKIM-Signature`.

## Put your changes in Git
```
git add -A
git commit -m "Describe the change"
git push
```
`.env` is ignored by Git on purpose: real secrets must never be committed. Steps 3 to 9i work without one, because the defaults point at localhost.

## Common problems
| Symptom | Cause and fix |
| --- | --- |
| `env file ...\.env not found` from Docker Compose | `.env` in the project folder or `infra\n8n\.env` is missing: 9k, step 3 |
| `OPERATOR_EMAIL must be set outside development` | New in Phase 4b-2: who hears when the automatic emails stop. Add it to the environment (step 11) |
| n8n does not start: `Mismatching encryption keys` | `infra\n8n\.env` has another key than the one n8n started with first. Put the old one back, from your password manager |
| n8n asks for a new account although you had one | Its volume is new or empty (`down -v`, another project folder). Restore the backup, or repeat 9k from step 6 |
| `n8n did not import ...` or `did not store the credential` | n8n is still starting, or has no owner account yet: 9k, steps 4 and 6 |
| Runs fail with `status 401` | The credential in n8n expired or was revoked: `python -m app.automation.credential rotate \| ..\infra\n8n\credential.ps1` in `backend` |
| A node says `Credential with ID "autoInternalApi1" does not exist` | The credential was made by hand. Use `credential.ps1`: it gives it the id that the workflows name |
| http://localhost:5678 does not open | `docker compose ps`: `n8n-editor` must run and `n8n` be healthy. If another program uses port 5678, stop that one |
| "Automatic emails have stopped", but n8n runs | It cannot read the due lists: look at **Executions** in n8n (`status 401`: the credential; `status 0`: `internal-api` is down) |
| `role automation is missing: run infra/postgres/roles.sql` | Your database is older than Phase 4b-1; run the `roles.sql` commands at the start of step 5, then `alembic upgrade head` again |
| `UNSUBSCRIBE_SECRET must be set outside development`, or `API_PUBLIC_URL must be this API's public https:// address` | New in Phase 4b-1; add both to the environment (step 11) |
| `401 invalid service credential` from port 8001 | `$n8n` is empty or old, or the credential expired or was revoked: `python -m app.automation.credential list`, then `rotate --overlap-hours 0` (step 9j) |
| `a credential already exists: use rotate, or revoke it first` | `create` is for the first one only. `rotate` makes a new one and lets the old one work for another 24 hours |
| An automatic email is `accepted` but never arrives | The publisher (7b) or the worker (7) is not running, or the worker found it was no longer right: its terminal says why |
| A visit never appears in the review or missed-visit list | The switch was off when the visit was marked, it was marked before Phase 4b-1, or it ended more than 7 days ago |
| `409 follow_up_sent` when changing an outcome | The customer has already had an email about it, so the outcome is final |
| `422 review_link_required` | Review requests need a link: set `review_link` first, or in the same request |
| `roles outbox_relay and maintenance are missing: run infra/postgres/roles.sql` | Your database is older than Phase 4a; run the `roles.sql` commands at the start of step 5, then `alembic upgrade head` again |
| A booking sends no email | Is the publisher running (7b), and the worker (7)? The worker logs why it did not send: `not sent: no owner has confirmed their email address`, `no email address`, `daily limit for this address reached`. Bookings made before migration 0014 never get one |
| API error `column b.contact_email does not exist`, or the publisher's `function outbox_claim(...) does not exist` | Migration 0014 has not run: `alembic upgrade head` |
| `docker: command not found` or daemon error | Docker Desktop is not running; start it |
| `connection refused` on 5432 or 6379 | Containers are not up; run `docker compose ps`, then `docker compose up -d postgres redis` |
| `ports are not available: exposing port TCP 127.0.0.1:6379` (or 5432, 8000) | Containers from before the ports were limited to your computer were still running (step 3): run the same `docker compose up` again. If it stays, another program uses the port: `Get-NetTCPConnection -LocalPort 6379 -State Listen` |
| `cannot assign requested address` for `[::1]` when a container starts | IPv6 is switched off on this computer or server: switch it on for the loopback interface |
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
| Dashboard: a page says "View only" and has no Save button | You are signed in with the staff role in this business; owners and managers change setup. Switch business, or log in as the owner |
| Dashboard: "Choose your country first" when adding a service | New services take the currency of the business's country; set Country in Settings first |
| Dashboard: Save stays disabled in Weekly hours | A day has an overlap, an end before its start, or an empty time; the red messages show where. Save also waits until something changed |
| Dashboard: "Could not switch business" | The membership was removed, or the switch limit (30 an hour) was reached; log out and in again |
| Booking page: "This booking page isn't available" for your own business | Public booking is off (Settings), or the slug is mistyped. After switching it on, the page can take up to 60 seconds to appear (it is cached) |
| Booking page: "We couldn't open this page just now" | The web app could not reach the API (is step 6 running?), or the API rate-limited it; wait a moment and reload |
| Booking page: no days to choose, "No open times in these two weeks" | No working hours in that window, everything is booked, or the lead time hides today; try **Later dates**, check Team > hours and Settings |
| Phone: the page does not load at `http://192.168.x.x:3000` | The dev server is not listening on the network (`npm run dev -- -H 0.0.0.0`), the firewall blocked Node (allow it on Private networks), the Wi-Fi profile is Public, or the phone is on another network (guest Wi-Fi, mobile data) |
| Phone: the page loads but shows no times, and the console says `blocked by CORS policy` | The API does not allow the phone's origin: set `CORS_ORIGINS` with `http://192.168.x.x:3000` and restart uvicorn, and point `NEXT_PUBLIC_API_URL` at `http://192.168.x.x:8000` (restart `npm run dev`) |
| Phone: the page looks unstyled or nothing responds to taps | The dev server refused its own assets for that address: set `DEV_ALLOWED_ORIGINS` to the IP and restart `npm run dev` |
| The manage link points at `localhost` on the phone | Set `APP_BASE_URL=http://192.168.x.x:3000` for the API and restart it, then book again |
| Dashboard: New booking shows "No open times on this day" | The person has no hours that day, it is time off or a holiday, everything is booked, or (today) the times have passed. Try another day or "Anyone available" |
| Dashboard: "Your login is not linked to a team member yet" | A staff login sees only its own team member's bookings. An owner or manager opens that person on Team, clicks **Edit** and chooses the login |
| `500` from `/invitations`, and the API log says `relation "invitations" does not exist` | Migration 0013 is missing: `alembic upgrade head` in `backend` |
| Team: "Confirm your own email address before inviting others" | Open the verify link from your signup email, then reload |
| Team: "Too many invitations were sent today" | A daily limit from step 9g. While testing, clear only the counters: see `429 too many attempts` below |
| "This invitation does not work" | It was used, revoked, older than 7 days, or replaced by a resend: use the newest email |
| After login: "You do not belong to a business at the moment" | The person was removed from, or left, their only business. They can create their own on that page (step 9h), or someone invites them again |
| Create a business: "Confirm your email address first" | Open the verify link from the signup email. Without a business there is no button to send a new one, but resetting the password confirms the address too |
| Create a business: "This business may already have been created" | An earlier try worked, but its answer was lost on the way. Log in again: the business opens |
| Create a business: "You can create 3 businesses a day" | The daily limit per person. While testing, clear only the counters: see `429 too many attempts` below |
| Login: "Your login timed out" | After a login without a business there are 5 minutes to create one. Log in again |
| `alembic downgrade` past 0013 fails on `outbox_events_event_type` | `member.*` events exist, and the older schema does not allow them. In a development database, delete those rows first |
| Dashboard: calendar columns look shifted by hours | The business timezone is wrong (Settings); every time is shown in the business's zone, never the computer's |
| E2E: `http://localhost:8100/health/ready is already used` (or 3100) | An earlier run was killed and left its server behind. Find it with `Get-NetTCPConnection -LocalPort 8100 -State Listen \| Select-Object OwningProcess`, check it with `Get-Process -Id <number>`, then `Stop-Process -Id <number>` |
| E2E: `connection refused` while recreating the database | Docker Desktop or the containers are not running: `docker compose up -d postgres redis` |
| E2E: `Executable doesn't exist at ...ms-playwright...` | Playwright was installed or updated without its browser: `npx playwright install chromium` |
| E2E: `refusing to recreate database` or `refusing to empty Redis database 0` | `E2E_OWNER_URL` or `E2E_REDIS_URL` points at something that is not for these tests. The database name must end in `_e2e` |
| E2E: `Undeclared failed request: GET /... 404` | The page made a request that failed, and the test did not say it would. Usually a real bug; if the journey fails it on purpose, declare it in that test with `watch.expectFailure(method, path, status)` |
| E2E: `Declared failure never happened` | The test expected a request to fail and it did not: the protection it tests may be gone, or the declaration is out of date |
| E2E: `CSP violation ... script-src blocked eval` | Something calls `eval` or `new Function`. For zod, import `z` from `@/lib/forms/zod`, not from `zod` |
| `EMAIL_PROVIDER=test only with ENVIRONMENT=test` | That provider stores working reset links and is for the end-to-end tests only. Use `console` in development, `resend` elsewhere |
| `ModuleNotFoundError: app` | Run commands from the `backend` folder |
| `ModuleNotFoundError` for fastapi, redis, jwt... | The venv is not active in this terminal; run `.venv\Scripts\Activate.ps1` |
| Tests: `password authentication failed` | `TEST_OWNER_URL` is not set in this terminal |
| No email appears after signup | The worker is not running (step 7), or it is waiting: check its terminal for errors |
| Worker: `another email worker is already running` | One already runs; use it. If the last worker was killed without stopping cleanly (closed window, Task Manager), its lock expires within 30 seconds: wait and start again. Stop the worker with Ctrl+C so it releases the lock at once |
| `429 too many attempts` while testing | A rate limit tripped; wait the seconds in the `Retry-After` header, or clear only the counters: `docker compose exec redis redis-cli --scan --pattern "rl:*" \| ForEach-Object { docker compose exec redis redis-cli DEL $_ }` |
| `JWT_SECRET must be set outside development` | `ENVIRONMENT` is not `development`; set a real `JWT_SECRET` (step 11) |
| `EMAIL_PROVIDER=console only in development` | Set `EMAIL_PROVIDER=resend` and `RESEND_API_KEY` outside development |
| `/health/ready` shows `"rate_limiting": "degraded"` | Redis is unreachable; start it (`docker compose up -d redis`) |

Note: the Phase 3a steps (5 and 8b) were checked on Windows with Docker Desktop. A throwaway database received `roles.sql` through the exact command in step 5, then `alembic upgrade head`, then every command in 8b against a running API. Step 10 (everything in Docker) has not been checked on this machine. The commands of step 9j were run the same way, with a throwaway database, except for the three dashboard steps, which the automated tests cover; the Caddy example was checked with Caddy 2 in Docker, but not on a real server. If a step fails, send me the exact error text.
