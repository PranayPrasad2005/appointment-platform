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
- ~~Email is unique per tenant.~~ Changed in Phase 2: users are global, email is unique across the platform, and one person can belong to several businesses through `memberships`.
- Each table has a unique `(tenant_id, id)` pair. Later tables will reference it, so a booking can never point at another tenant's customer.
- `/health` says the process runs; `/health/ready` also checks the database. Deployment tools use both.
- Alembic runs as the owner (it needs to create tables); the app runs as `app_user` (it only reads and writes rows).

## Check yourself
1. Why must the app not connect as the owner or a superuser?
2. What would happen if `set_config` used `false` instead of `true`?
3. Which test would catch a policy missing `WITH CHECK`?
Answers: 1) they can bypass or ignore tenant rules; 2) the tenant id would stay on the connection and could leak into the next request; 3) `test_cannot_insert_row_for_another_tenant`.

# How Phase 2 works (authentication and email)

## The idea in one paragraph
A person has **one account** (a row in `users`, with no tenant) and gets into a business through a **membership** (`memberships`: tenant, user, role). Logging in proves who you are, then picks one tenant. Every later request carries a short-lived **access token** that names the user and the tenant, and the server re-checks the membership each time. A long-lived **refresh token** in an HttpOnly cookie gets new access tokens. Every email the platform sends goes through a **Redis queue** to a separate **worker**, so a slow or broken email provider never slows down a request, and login and recovery work even when n8n is down.

## The hard part: reading data before anyone is logged in
Row-level security (Phase 1) hides every row until the transaction says which tenant, or now which user, it is acting for. At login there is neither yet, so the app cannot even find the account. The answer is a handful of **`auth_*` functions** that do exactly one pre-login job each and nothing more:

| Function | Used by | Returns |
| --- | --- | --- |
| `auth_find_user(email)` | login, signup with a taken email | that user's id and password hash |
| `auth_user_tenants()` | login, tenant selection (after the password is verified and `app.user_id` set) | the user's tenants and roles |
| `auth_consume_token(hash, purpose)` | email verification, password reset | the user and the address the link was sent to, once, and only if unexpired |
| `auth_rotate_refresh(hash, new_hash, expiry)` | `/auth/refresh` | the user and tenant, `in_progress`, or nothing (and on a replay it revokes every session) |
| `auth_revoke_refresh(hash)` | `/auth/logout` | nothing |

They are `SECURITY DEFINER`: they run with their **owner's** rights. Because tables use `FORCE ROW LEVEL SECURITY`, owning a table does not let you see past its policies, so the functions are owned by a special role, **`auth_lookup`**. Nobody can log in as it, it cannot bypass RLS, and `app_user` is not a member of it. It sees rows only through policies written `TO auth_lookup`, and only the columns granted to it. Each function sets `search_path = public, pg_temp`, so nobody can slip in a fake table or function of the same name, and only `app_user` may call it. The tests check all of this.

## Files and what each one does
| File | What it does | Why it matters |
| --- | --- | --- |
| `alembic/versions/0002_global_identity.py` | Global `users`, `memberships`, `auth_tokens`, `refresh_tokens`, the `auth_*` functions, `auth_lookup`'s grants and policies | The whole identity model and its security in one reviewed migration |
| `0003_password_changed_at.py` | `users.password_changed_at` | Lets one timestamp end every session after a password change |
| `0004_refresh_grace_and_revoke.py` | `rotated_at`, the grace window, `auth_revoke_refresh` | Two browser tabs refreshing at once no longer log you out everywhere; logout needs only the cookie |
| `0005_notification_logs.py` | `notification_log` (tenant), `auth_email_log` (user) | A record of every email: what, to whom, status, attempts |
| `0006_token_target_email.py` | Tokens remember their address | A link sent to an old address cannot verify or reset the new one |
| `infra/postgres/roles.sql` | Now also creates `auth_lookup` | Roles are created by a superuser, once, outside migrations |
| `app/db.py` | `tenant_session`, `user_session`, `scoped_session`, `set_tenant`, `set_user` | Every query states who it acts for; the setting lasts one transaction |
| `app/auth/passwords.py` | Argon2id hashing (64 MiB, 3 passes, 4 lanes); a dummy hash | Slow hashes make stolen hashes expensive to crack; the dummy makes unknown emails take as long as known ones |
| `app/auth/tokens.py` | Opaque tokens (32 random bytes, stored as SHA-256) and signed access/selection tokens (JWT, HS256) | The database never holds a token that works; access tokens need no database to check their signature |
| `app/auth/service.py` | All database work for auth | Routes stay thin; every query is in one place to review |
| `app/auth/deps.py` | `current_user`, `require_role`, `require_verified_email` | The only place a request becomes a user; authorization is not scattered across routes |
| `app/auth/routes.py` | The `/auth` endpoints | See the flows below |
| `app/auth/limits.py`, `app/ratelimit.py` | Rate limits on Redis counters | Slow down password guessing and email bombing |
| `app/queue.py` | Puts JSON jobs on a Redis list | Requests hand work to the worker in microseconds |
| `app/email/providers.py` | `EmailProvider` with `ConsoleProvider` and `ResendProvider` | Switch providers with one setting; tests need no network |
| `app/email/templates/*` | Text and HTML version of each email | Versioned with the code; values are HTML-escaped |
| `app/email/worker.py` | Sends queued emails with retries, dead-letters failures, records outcomes | Email problems never break a request |

## How the main requests flow
**Signup** (`POST /auth/signup`, always `202 Check your email`)
1. Hash the password (always, so both paths take about as long).
2. In one transaction, acting as the new user and then inside the new tenant: insert the user, the tenant, the owner membership and a verification token.
3. If the email is taken, nothing is created; an "account already exists" email is queued for the real owner instead.
4. The worker sends the email. Same answer either way, so signup does not reveal which emails have accounts.

**Login** (`POST /auth/login`)
1. Rate limits: per IP, per (email, IP), per email.
2. `auth_find_user` gets the hash; one Argon2 check runs, against the dummy hash if the email is unknown.
3. `auth_user_tenants()` lists the memberships. One: issue tokens. Several: return the list and a 5-minute **selection token**, and `POST /auth/select-tenant` issues tokens for the chosen tenant after checking the membership again.
4. Tokens: an access token (15 minutes, in the response body) and a refresh token (30 days, an HttpOnly, SameSite=Strict cookie limited to `/auth`; only its hash is stored).

**Every authenticated request** (`current_user`)
1. Check the access token's signature and expiry.
2. In `tenant_session(tenant, user)`, load the membership and role from the database, so a removed member or a changed role takes effect at once.
3. Refuse the token if it was issued before `password_changed_at`.

**Refresh** (`POST /auth/refresh`)
`auth_rotate_refresh` revokes the old refresh token and stores the new one in one statement. If an already-used token comes back within 10 seconds of its rotation, it is almost certainly a second tab: `409 refresh_in_progress`, nothing revoked. Later, it is a replay of a possibly stolen token: every session of that user is revoked, and that revocation is committed even though the request fails.

**Password recovery**
1. `POST /auth/forgot-password` does the same work for every address: rate limits, one `password_reset_requested` job, 202. No lookup, so neither the answer nor the timing reveals an account.
2. The worker looks the address up. For an account it creates a 30-minute single-use token and queues the reset email; for none it does nothing.
3. `POST /auth/reset-password`, in one transaction: consume the token, then, only if the link went to the current address, change the password, set `email_verified_at` if empty, move `password_changed_at` (ending every access token) and revoke every refresh token. Then clear that email's login lockouts and queue a "password changed" email.

## The email worker
- A job moves from `queue:email` to `queue:email:processing` atomically while it is sent, so a crash leaves it there and the next start puts it back.
- Failures retry after 10 s, 30 s, 90 s and 270 s (with jitter), then go to `queue:email:dead`. Permanent errors (bad request, unverified domain) go there at once. Dead letters keep who and what, but not the links.
- Each job id doubles as the provider's idempotency key, and a `email:done:<id>` marker skips a job delivered twice.
- Every outcome is written to `auth_email_log` as the user the email concerns, so RLS applies to the worker too.

## Decisions to remember
- **Single email worker until Phase 8.** On start, the worker puts back every job left in `queue:email:processing`. That is only safe when no other worker is in the middle of sending one. So the worker takes a Redis lock (`lock:email-worker`, 30-second TTL, renewed every 10 seconds) before it starts. A second worker logs an error and exits without touching the queue. To scale out, move to **Redis Streams consumer groups**. They track which consumer holds each message, so several workers can share the queue and reclaim each other's stuck messages safely.
- **Two kinds of tables.** Tenant tables (`customers`, `memberships`, `notification_log`) use the tenant policy. User-scoped tables (`auth_tokens`, `refresh_tokens`, `auth_email_log`) use `user_id = app_current_user()`, because a password reset must end sessions in every tenant at once.
- **Rate limits fail open.** If Redis is down, logins still work, every skipped check is logged at ERROR, and `/health/ready` says `degraded`.
- **Lockouts are per (email, IP), plus a global per-email limit.** An attacker cannot lock the real user out from elsewhere, and a guessing attack spread over many IPs still hits the global limit.
- **Access tokens are not stored.** Logout ends the refresh token at once; an access token lives out its 15 minutes. A password change ends access tokens at once, through `password_changed_at`.
- **`app_user` cannot read `password_hash`.** Only `auth_find_user` returns it.

## Check yourself
1. Why are the `auth_*` functions owned by `auth_lookup` and not by `owner`?
2. Why does login run Argon2 even when the email does not exist?
3. A user resets their password. Which two mechanisms end their existing sessions, and which kind of token does each end?
4. Why does `/auth/refresh` commit the transaction even when it returns 401?
5. Why does forgot-password not look up the account in the request?

Answers: 1) `FORCE ROW LEVEL SECURITY` applies policies to the table owner too, so an owner-owned function would see no rows; `auth_lookup` sees rows only through policies written for it, and nobody can log in as it. 2) So unknown and known emails take the same time; otherwise response time would reveal which emails have accounts. 3) Revoking every refresh token ends refresh tokens; moving `password_changed_at` makes `current_user` refuse every access token issued before it. 4) On a replay, `auth_rotate_refresh` revokes all of the user's sessions; rolling back would undo that. 5) A lookup, and the token and email that follow it, would take measurably longer for real accounts; queuing the same job for every address makes the request identical either way.

# How Phase 3a works (booking engine backend)

## The idea in one paragraph
A business sets up **staff**, the **services** each one performs, weekly **working hours** and **time off**. From those, `availability.py` works out the open **slots** for a service on given days, in the business's own timezone. A **booking** takes one slot for one staff member and one **customer**, who is recognised by phone number. Bookings come from the dashboard (logged-in users) or from a **public booking page** addressed by the business's slug, with no login. Every booking change also writes an **outbox event** in the same transaction; Phase 4 delivers those as emails and reminders.

## The hard parts
**Two people booking the same slot.** Checking "is it free?" and then inserting leaves a gap where a second request can slip in. So the database makes the final decision. `bookings_no_overlap` is an **exclusion constraint**: for one tenant and staff member, no two non-cancelled bookings may have overlapping `[start_at, blocks_until)` ranges. `blocks_until` is the end plus the service's buffer, so buffers are enforced too. When two transactions insert overlapping bookings at once, the second waits for the first. If the first commits, the second fails with an exclusion violation and the API answers `409 slot_taken`. Each insert runs in a SAVEPOINT, so when no staff member was asked for, a conflict just moves on to the next free one. Occasionally two losing inserts wait for each other in the constraint check instead, and PostgreSQL aborts one with a deadlock error (40P01). A 200-run stress test saw this in up to about 1% of raw inserts, and exactly one booking still won every race. So every booking creation runs through `run_booking_transaction`, which retries the whole transaction up to 3 times on 40P01 or 40001. The retry then sees the winner's booking and answers `409 slot_taken`, or books another free staff member. Each retry first waits a random 10-50 ms (times the attempt number), so requests aborted together do not retry together. After three aborts it gives up with `503 try_again` and `Retry-After: 1`.

**Time zones and daylight saving.** Working hours and time off are local wall-clock times ("09:00-17:00 Monday"). Bookings are UTC instants. Each day's hours are converted with `zoneinfo`, date by date:
- A local time that does not exist (the hour skipped in spring) moves forward past the gap, as PostgreSQL does.
- A local time that happens twice (autumn) takes the first occurrence for a start and the second for an end, so a shift is never cut short.
- Slots step in real elapsed minutes from the start of the shift, so a 60-minute service is always 60 real minutes, even across a clock change.
- `tzdata` supplies the timezone database, which Windows lacks.

**Retries must not book twice.** A client sends an `Idempotency-Key` (16-128 characters). It is stored in `idempotency_keys` **in the same transaction** as the booking, so the key and the booking exist together or not at all. A retry with the same key and body gets the original booking back (`Idempotent-Replayed: true`); the same key with a different body gets `422 idempotency_key_reused`. Two concurrent requests with one key cannot both book: the second one's INSERT waits on the first one's uncommitted row. The key is optional on the dashboard and required on the public page, where flaky mobile connections retry most.

**Finding a tenant without a login.** On `/public/{slug}` nobody is logged in, so RLS shows nothing. `public_tenant_by_slug(slug)` is the one way around it. It follows the same pattern as Phase 2's `auth_*` functions: `SECURITY DEFINER`, fixed `search_path`, callable only by `app_user`. It is owned by its own role, **`public_lookup`**, which can read five columns of `tenants` and nothing else, so an unauthenticated endpoint never runs as a role that can see password hashes. It returns a tenant only if public booking is on. The route then sets `app.tenant_id`, and everything else runs under the normal tenant policies.

**Not leaking who is a customer.** The public booking form takes a name and a phone number. If the phone is already on file, the booking attaches to that customer, but the stored name and email are never changed or returned. The name typed is kept on the booking as `contact_name`. The response is the same whether or not the phone was known, and the per-phone rate limit applies to every phone.

## Files and what each one does
| File | What it does | Why it matters |
| --- | --- | --- |
| `alembic/versions/0007_staff_services.py` | Booking settings on `tenants` (country, lead time, horizon, cutoff, slot interval, public on/off); `staff_members`, `services`, `staff_services`; `btree_gist`, `pg_trgm` | The catalogue; every table follows the tenant rules |
| `0008_hours_exceptions.py` | `staff_working_hours` (no overlapping rows, enforced by an exclusion constraint), `availability_exceptions` | Hours in local time, so "09:00" stays 09:00 across daylight saving |
| `0009_bookings.py` | Phone required on `customers`; `bookings` with the no-overlap constraint; `booking_links`, `idempotency_keys`, `outbox_events` | The double-booking guard lives in the database, where concurrency cannot get around it |
| `0010_outbox_status_events.py` | Allows `booking.completed` and `booking.no_show` events | Phase 4 sends review requests and no-show follow-ups from them |
| `0011_public_lookup.py` | `public_tenant_by_slug`, `public_lookup`'s grants and policy | The only pre-tenant read for the public pages |
| `0012_cancel_cutoff_max.py` | `cancel_cutoff_minutes` CHECK lowered to 0-10080 (7 days); stops with a message if a row is above it | Keeps the database range equal to the API's; never rewrites an owner's setting silently |
| `infra/postgres/roles.sql` | Now also creates `public_lookup` | Roles are created by a superuser, outside migrations |
| `app/booking/availability.py` | Pure slot calculation (`open_slots`) plus loaders (`find_slots`) | All time-zone logic in one tested place; the same rules serve the dashboard, the public page and later the agents |
| `app/booking/service.py` | Create, cancel, change status, manage links, list bookings | Every booking rule in one module; the routes only decide who may call it |
| `app/booking/customers.py` | Find-or-create by phone; dashboard create, update and search | The public path never overwrites; the dashboard reports duplicates |
| `app/booking/currencies.py` | Valid currencies (ISO 4217 codes that are legal tender somewhere today) and each country's currency, from the Unicode CLDR data in Babel | One trusted source for both, kept current by upgrading Babel instead of editing a hand-typed list |
| `app/booking/phones.py` | Any phone format in, E.164 out (`phonenumbers`, business country as default) | One canonical form, so one person is one customer |
| `app/booking/outbox.py` | Writes events with ids, times and statuses, never names or phones | Events commit with the change they describe; the outbox never copies personal data |
| `app/booking/errors.py` | `BookingError` subclasses, each with an HTTP status and a stable `code` | The service layer never imports FastAPI; the frontend switches on `code` |
| `app/booking/catalog.py` | Settings, staff, services, hours, time off | Setup writes go through whitelisted columns only |
| `app/booking/schemas.py` | Request and response bodies, dashboard and public | Shapes and ranges checked at the edge; public bodies have no customer fields |
| `app/booking/deps.py` | Roles (`MANAGERS`), the tenant session, the clock, date ranges | Shared by all booking routers |
| `app/booking/setup_routes.py`, `customer_routes.py`, `routes.py` | Dashboard endpoints | Thin: check the role, call the service |
| `app/booking/public_routes.py` | `/public/{slug}/...` | No login: slug lookup, rate limits, privacy-preserving responses |
| `app/booking/limits.py` | Public rate limits | All limits in one place, like `auth/limits.py` |
| `app/net.py` | `client_ip`, moved unchanged from `auth/routes.py` | One proxy-aware rule for every per-IP limit |
| `backend/scripts/stress_race.py` | Runs the booking race many times and counts every outcome by SQLSTATE | The evidence behind the deadlock retry; rerun it after touching the booking insert path |
| `backend/requirements-dev.txt` | `requirements.txt` plus pinned pytest and Ruff | Local and CI run the same tool versions |
| `tests/test_booking_schema.py`, `test_booking_db.py` | Migrations: cross-tenant reads and writes, constraints, privileges, the concurrent-insert race | The database guarantees hold even if application code is wrong |
| `tests/test_availability.py` | London spring and autumn clock changes, Kolkata days, buffers, lead time, horizon, time off, and the Saturday regression where lead time was longer than the horizon | Time-zone bugs show up only on a few days a year; these pin them |
| `tests/test_booking_service.py` | Concurrency, idempotency, cutoff, links, outbox, phones | The rules, without HTTP |
| `tests/test_booking_setup_api.py`, `test_booking_api.py`, `test_public_booking_api.py` | The endpoints: roles, staff limits, cross-tenant 404s, privacy, rate limits | What a client actually sees |

## How the main requests flow
**Availability** (`GET /availability` on the dashboard, `GET /public/{slug}/availability`)
1. Load the tenant's rules, the service (active), and the staff who perform it (active, optionally one).
2. Load their hours, time off (staff and whole-business) and non-cancelled bookings around the dates.
3. For each local date and staff member: convert each shift to UTC and step through it by the slot interval. A start is open if the service fits in the shift, it hits no time off, and its `[start, end + buffer)` overlaps no booking.
4. Apply the booking window:
   - customers (`web`, `chat`, `voice`): no sooner than now + lead time, no later than now + horizon;
   - the dashboard: up to 15 minutes in the past, so a walk-in can be recorded.
5. Merge staff with the same start into one slot with a list of `staff_ids`.

**Create a booking** (`POST /bookings` or `POST /public/{slug}/bookings`), all in one transaction:
1. Public only: per-IP limit, slug lookup (404 if unknown or off), staff check (404 if not this tenant's), normalise the phone, per-(slug, phone) limit.
2. Claim the `Idempotency-Key`, or return the booking an earlier request made with it.
3. Recompute availability for that day and check the requested start is an open slot (`409 slot_unavailable` if not).
4. Find or create the customer by phone (never modifying an existing one).
5. Insert the booking, trying free staff members least-busy first; the exclusion constraint has the last word (`409 slot_taken`).
6. Write `booking.created` to the outbox; record the booking on the idempotency key.
7. Public only: create a manage link and return its token once. Only the SHA-256 is stored. `manage_url` carries the token in the `#fragment`.

**Manage and cancel with a link** (public)
- `POST .../bookings/manage {token}` shows the booking. It does not use the link up.
- `POST .../bookings/cancel {token}`:
  1. Marks the link used: `UPDATE ... WHERE used_at IS NULL ... RETURNING`, which is single use even under concurrency.
  2. Locks the booking, then checks the cutoff and cancels.
  3. If the cutoff refuses (`409 too_late`), the whole transaction rolls back, including the "used" mark, so the link still works.

**Dashboard cancel and status**
- Owners, managers and staff can cancel at any time; the cutoff binds customers only. Who cancelled and why is recorded.
- `completed` and `no_show` are allowed once the booking has started, and are final. Each change writes its outbox event.

**Staff role**
- A staff login works only with the bookings of the staff member it is linked to (`staff_members.user_id`). Other bookings give 404, not 403, so their existence is not revealed.
- Staff book only for themselves; an unlinked staff login sees no bookings and cannot book.
- Setup and customer writes are owner and manager only.
- These rules live in the routes and service layer. RLS keeps separating tenants.

## Stress-testing the booking race
Run `backend/scripts/stress_race.py` after any change to the booking insert path, the exclusion constraint or the retry. It repeats the race in a loop and prints every outcome by SQLSTATE: each run, several threads book the same slot at once. With the venv active, in `backend`, after a `pytest -q` run has created `platform_test` (the script uses `TEST_APP_URL` if set):
```
python scripts/stress_race.py db 200          # raw INSERTs, as in test_booking_db.py
python scripts/stress_race.py service 200     # create_booking through run_booking_transaction, as the routes do
python scripts/stress_race.py service 100 24  # 24 threads per race instead of 8
```
Reading the output:
- `runs without exactly one success` must be `0`. Anything else means double booking or a lost booking: stop and investigate.
- At the `db` level, losers fail with `23P01 ExclusionViolation` and sometimes `40P01 DeadlockDetected`; both are expected there. The measured rate was 0 to 21 deadlocks per 1,600 inserts.
- At the `service` level, losers should see only `BookingError slot_taken`. Retries are logged as `booking transaction aborted with 40P01`. A `try_again` means three aborts in a row; it showed up once in about 2,000 runs, before the random retry delay existed.

The script adds a throwaway tenant to `platform_test`; the next test run recreates that database.

## Decisions to remember
- **Rescheduling is cancel + create in one transaction.** Phase 3a has no "move booking" operation, and `app_user` cannot change a booking's times or staff (only its status and cancellation columns). When rescheduling is added, it cancels the old booking and creates the new one inside a single `tenant_session`, so either both happen or neither does. The no-overlap constraint checks the new slot, and the old slot is freed only if the new one is booked. The Phase 6 agent needs this: a customer asking to "move my 3 pm to Friday" must never end up with no booking or with two.
- **The manage page must not leak its token.** `manage_url` puts the token in the URL fragment (`#t=...`), which browsers never send to the server, and the page posts it in the request body. The Phase 3b manage page must also send `Referrer-Policy: no-referrer`, so the full URL never reaches another site.
- **Phase 4 adds a cleanup job** for expired `idempotency_keys` and for used or expired `booking_links`. Until then they only accumulate; nothing reads them after they expire.
- **Known limitation: a phone number is not proof of identity.** A public booking attaches to the existing customer with that phone number, without proof that the person booking owns it. Existing customer data is never returned or overwritten by the public API, which limits the harm. Phase 5 adds WhatsApp one-time-code verification.
- **Snapshots, not references.** A booking copies the service's duration, buffer and price when it is made, so editing a service never moves or reprices existing bookings.
- **Completed and no-show bookings keep blocking their time.** Only cancelled ones free it, so history stays consistent with the calendar.
- **Rate limits count attempts.** A refused public booking still counts against the per-IP and per-phone limits, and so does an idempotent retry.
- **Deadlocks are retried, not prevented.** Locking the staff member's day before inserting would avoid them, but would serialise every booking for that staff member. Retrying a rare 40P01 is cheaper. A retried request counts once against the per-phone rate limit.
- **The public route requires `Idempotency-Key`** (`400 idempotency_key_required`); the dashboard keeps it optional.
- **Lead time must be shorter than the horizon.** `PATCH /booking-settings` refuses `min_lead_minutes >= booking_horizon_days * 1440` with `422 empty_booking_window`. Otherwise the earliest allowed start (now + lead) comes after the latest (now + horizon), and public availability is `[]` on every date with no error anywhere. A local tenant held lead 43200 (30 days) with a 1-day horizon and showed no slots. `catalog.update_settings` checks the row after its UPDATE, so a PATCH sending one of the two fields is compared with the stored other one, and raising rolls the UPDATE back. The check only runs when the PATCH touches one of the two fields, so a tenant that already stores a bad pair can still change other settings and fix the window. There is no database CHECK for this rule: such rows already exist, and a CHECK would make the migration fail on them.
- **The cancellation cutoff is at most 7 days and no longer than the horizon.** `cancel_cutoff_minutes` goes up to 10080 in the API and in the database (migration 0012). `PATCH /booking-settings` also refuses a cutoff longer than the horizon (`422 cancel_cutoff_beyond_horizon`). A booking can start at most `horizon` from now, so with a longer cutoff every booking would already be inside it when made, and online cancellation would never work. Equal is allowed. It follows the same rules as the lead check: it compares the row after the UPDATE, and runs only when the PATCH touches cutoff or horizon.
- **The /docs example is the defaults.** With no example, Swagger UI makes up sample values from each field's range, and "Try it out" would apply them (the page showed `cancel_cutoff_minutes` 43200). `BookingSettingsPatch` declares `SETTINGS_EXAMPLE` (lead 60, horizon 60, cutoff 1440, interval 15) as its example, so sending it unchanged changes nothing on a default tenant. A test checks that it equals the defaults.
- **`/auth/me` returns the tenant's slug** (`tenant.slug`), so the Phase 3b dashboard can show the owner's public booking link (`/public/{slug}` on the API, the booking page on the web app). It is read through the normal tenant session (RLS shows only the current tenant), so it always matches the tenant in the access token. Only `/auth/me` has it: its response uses `MeTenantOut`, a subclass of `TenantOut`. Login, select-tenant and the tenant list keep `TenantOut` without the slug, because their data comes from `auth_user_tenants()`, and `auth_lookup` may read only `id` and `name` of `tenants`. Widening that role for a convenience field is not worth it. The dashboard should say when public booking is switched off (`public_booking_enabled` in `/booking-settings`), because the link then gives a 404.
- **Currencies are checked against real ones, and default to the business's.** The database only checks `^[A-Z]{3}$`, so `AEK` used to be stored. `ServiceIn` and `ServicePatch` now accept only ISO 4217 codes that are legal tender somewhere today (`currencies.py`). Made-up, retired (`DEM`, `HRK`) and fund codes (`XDR`) are refused. A new service without `currency` takes the currency of the business's `country_code` (IN: INR, AE: AED), or gets `422 currency_required` when there is no country. The rule is not a database CHECK, because the list changes as currencies are created and retired, and rows written before the rule (a local `AEK` service and the bookings that copied it) must stay readable. Editing such a service's other fields still works; only a new currency value is checked. The /docs example for `currency` is `INR`.
- **Phase 3b: the settings form never asks for raw minutes.** Owners think in hours and days, and `43200` in a minutes field is easy to mistake for something else. The form shows the lead time and cancellation cutoff with a unit picker (minutes, hours, days) and the horizon in days. It converts to minutes itself before the PATCH, and back into the largest whole unit when it loads (`1440` shows as `1 day`). It should also check lead < horizon and cutoff <= horizon before submitting, and show `empty_booking_window` and `cancel_cutoff_beyond_horizon` next to the fields concerned. The cutoff picker stops at 7 days.
- **Phone search is not indexed.** Customer search by phone digits scans one business's customers. That is fine at thousands per business; it is the first index to add if one grows very large.

## Check yourself
1. Two customers press "Book" for the same slot at the same moment. What stops both from succeeding, and what does the loser see?
2. Why does the cancel endpoint mark the link used *before* checking the cutoff, and why is that still safe?
3. Why is `public_tenant_by_slug` owned by `public_lookup` and not by `auth_lookup`?
4. A business in London has hours 00:00-04:00. How long is that shift on the night the clocks go forward, and why?
5. Why does the public booking response never include the customer's name, even the one just typed?

Answers: 1) The `bookings_no_overlap` exclusion constraint: the second insert waits for the first, then fails, and the API answers `409 slot_taken` (or books the next free staff member if none was chosen). 2) Marking it first makes it single use under concurrency (only one UPDATE can match `used_at IS NULL`); a refusal raises an error, which rolls back the whole transaction including the mark. 3) `auth_lookup` can read password hashes; a role used by unauthenticated pages should be able to read only what those pages need. 4) Three real hours: 01:00-02:00 does not exist that night, and slots step in real elapsed time. 5) So the response looks identical whether or not the phone was already on file; echoing anything back would make it easy to compare.

# How Phase 3b step 1 works (the Hourloom web app foundation)

## The idea in one paragraph
`frontend/` is a Next.js app (App Router, TypeScript strict) that every later screen builds on. It has its own design system (tokens, fonts, components with every state), a typed API client generated from the backend's OpenAPI schema, a session layer that keeps the access token only in memory, the sign-in screens, and strict security headers. The backend gained CORS for the web app's origin, and its email links now carry tokens in the URL fragment.

## The design system: Hourloom
- **Idea:** a loom weaves threads into cloth; Hourloom weaves hours into a day. The look comes from an appointment ledger: warm paper, ink, fine ruled lines, and one indigo thread.
- **Type:** *Instrument Serif* for display (titles, dates), *Anek Latin* by the Indian foundry Ek Type for everything else. Its sister typeface *Anek Devanagari* covers Hindi and Marathi later. Both are self-hosted by `next/font`, so no request goes to a font CDN. Anek has tabular figures (`.tabular` class) for times and prices; Instrument Serif does not, so numbers that must line up use Anek.
- **Colour:** tokens in `src/styles/tokens.css` (`--hl-*`, light and dark). There is one accent, indigo, used for primary actions, focus and "now". Status colours appear only for states. `src/styles/tokens.test.ts` checks every text/background pair for WCAG AA in both themes, so a colour change that hurts contrast fails the tests.
- **Tailwind sees only these tokens.** `globals.css` resets Tailwind's colours, fonts, text sizes, radii and shadows (`--color-*: initial` and so on), so `bg-blue-500` simply does not exist. `--spacing: 8px` makes every spacing class a multiple of 8 (`p-1` = 8px, `gap-3` = 24px; `0.5` = the 4px hairline step).
- **Why it will not look like a template:** paper tones and ruled lines instead of white cards with shadows, a serif display face, no gradients or icon-card grids, and typographic empty states (three ruled lines, a serif title, a plain next step). Custom illustration comes later.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `backend/app/config.py`, `main.py` | `CORS_ORIGINS` setting and `CORSMiddleware` | The web app runs on another origin; only listed origins may call with cookies |
| `backend/app/email/jobs.py` | Verify and reset links use `#token=` | Fragments never reach any server, logs or Referer headers |
| `backend/scripts/export_openapi.py` | Writes the OpenAPI schema to `frontend/openapi.json` | Input for the generated TypeScript types |
| `frontend/scripts/api-types.mjs` | `npm run api:types`: export, then `openapi-typescript` | One command; CI runs it and fails on a diff |
| `src/lib/api/schema.d.ts` | Generated types for every endpoint | A renamed field breaks the build, not production |
| `src/lib/api/token-store.ts` | The access token (and its tenant) in a module variable | Never in localStorage, sessionStorage or readable cookies, where injected script could steal it |
| `src/lib/api/refresh.ts` | Single-flight `POST /auth/refresh`; one retry on `409 refresh_in_progress` | Parallel refreshes would trip the backend's reuse detection |
| `src/lib/api/client.ts` | `api` (openapi-fetch) with `authFetch`; `unwrap()` | Adds the token, refreshes once on 401, retries the request once |
| `src/lib/api/errors.ts` | `ApiError` with `code`, `message`, `fieldErrors`, `retryAfterSeconds` | Screens switch on codes; 422s become field messages |
| `src/lib/api/broadcast.ts` | A `BroadcastChannel` for logout and business switches | Other tabs drop their token and cache at once |
| `src/lib/api/fragment.ts`, `src/lib/use-fragment-token.ts` | Read `#token=` once, remove it from the address | The token goes only into a POST body |
| `src/lib/session/controller.ts` | Login, choose business, logout, restore; clears the query cache | Plain TypeScript, so the rules are unit-tested |
| `src/lib/session/provider.tsx` | `AppProviders` (TanStack Query + session), `useSession()` | One QueryClient and controller per tab; none shared between server requests |
| `src/lib/session/require-session.tsx` | Shows children only when signed in, else `/login` | The server cannot see an in-memory token; the API still checks every call |
| `src/lib/forms/server-errors.ts`, `auth-schemas.ts` | `applyServerErrors()`; zod schemas mirroring the backend | One pattern for every form: zod messages and server 422s on the same fields |
| `src/lib/query-keys.ts` | `tenantKey(tenantId, ...)` | Every cached query belongs to one business |
| `src/components/ui/*` | Button, Input, Select, Dialog, Toast, DataTable, FormField, Notice, Spinner | Built once on Radix with hover, focus, loading, empty, error and disabled states |
| `src/proxy.ts` | Content-Security-Policy with a fresh nonce per request | Injected script without the nonce does not run |
| `next.config.ts` | Referrer-Policy, nosniff, X-Frame-Options, Permissions-Policy | Headers that are the same on every response |
| `src/app/(auth)/*`, `src/app/dashboard/*`, `src/app/styleguide/*` | Sign-in screens, a signed-in placeholder, a dev-only component gallery | |
| `.github/workflows/ci.yml` | Jobs `frontend` (lint, typecheck, test, build) and `api-types` | |

## How the main flows work
**Page load.** The HTML comes from the server with no user data (the server has no token). In the browser, `AppProviders` calls `controller.restore()` once: `POST /auth/refresh` with the HttpOnly cookie (`credentials: "include"`). If a session exists, the new access token goes into memory and `/auth/me` loads; otherwise the state is `signed-out` and protected pages go to `/login`.

**An API call with an expired token.**
1. `authFetch` sends `Authorization: Bearer <token>` and gets a 401.
2. It calls `refreshSession()`. If five requests do this at once, they all wait for the same single `POST /auth/refresh`.
3. With the new token, each request is sent once more, with its original body (a copy is kept, because a body can be read only once).
4. If the refresh says there is no session, the token store is cleared and the page shows the signed-out state. 401s from login, select-tenant, reset and the public pages never trigger a refresh: there they mean wrong credentials or a bad link.

**Two tabs refreshing at once.** Both send the same cookie. The backend rotates it for the first and answers the second with `409 refresh_in_progress`. The second tab waits 300 ms, by which time the first tab's response has stored the new cookie in the browser, then tries once more and succeeds. A second 409 is an error message, not a logout.

**Login with several businesses.** `POST /auth/login` returns `select_tenant` and a selection token. The token stays in the controller's memory (state `choosing`) and `/choose-business` lists the businesses. Reloading loses it on purpose, so the user logs in again. `POST /auth/select-tenant` returns the session.

**Never showing one business's data in another's session.** Every new session (login, choosing a business, or a refresh that comes back for a different business because another tab switched) clears the whole TanStack Query cache before `/auth/me` loads. Query keys also start with the tenant id (`tenantKey`).

**Logout.** `POST /auth/logout` revokes the cookie; the tab clears its token and cache, then posts `{type: "logout"}` on the `hourloom-auth` BroadcastChannel. Every other tab clears its token and cache, and `RequireSession` sends it to `/login`. A business switch posts `session-changed`, and other tabs clear their cache and load the new session.

**Forms.** `useForm({ resolver: zodResolver(schema) })` catches most mistakes before any request. On submit, a failure goes through `applyServerErrors(form, error)`: 422 field messages land on the same fields, and anything else becomes `errors.root.server`, shown above the button. Dashboard forms in step 2 follow the same pattern.

**Email links.** `/verify-email#token=...` and `/reset-password#token=...`: the page reads the fragment once, removes it with `history.replaceState`, and posts the token. Those pages also send `Referrer-Policy: no-referrer`.

## Security headers
- **CSP with a nonce** (`src/proxy.ts`): `script-src 'self' 'nonce-<fresh>' 'strict-dynamic'`. Next.js reads the nonce from the request and puts it on its own scripts; any other script, such as one injected through XSS, is refused. A nonce must be new per request, so every page renders per request: the root layout calls `connection()`, and Cache Components (partial prerendering) is off, because a prebuilt static shell could not carry the nonce. That is fine for the dashboard and auth pages. The public booking pages may later want caching, and Next's hash-based CSP (SRI) is the option then.
- `style-src 'unsafe-inline'`: Radix positions popovers with inline styles, and styles cannot run code. `connect-src` allows only the API's origin; `frame-ancestors 'none'` stops clickjacking; `upgrade-insecure-requests` is on only when the API is on https.
- **CORS** on the API: exact origins from `CORS_ORIGINS`, `allow_credentials=True`, never `*`. Browsers ignore credentialed responses unless `Access-Control-Allow-Origin` names their exact origin, so other sites can neither read responses nor use the cookie through the API. The refresh cookie is also `SameSite=Strict` and only on path `/auth`. `localhost:3000` and `localhost:8000` count as the same site (ports do not matter for SameSite), and in production `app.` and `api.` subdomains of one domain do too.

## Decisions to remember
- **Node 24.15+** is required by Vitest 5 and jsdom 31 (`.nvmrc`, `engines`).
- **The styleguide is not Storybook yet.** design.md asks for Storybook and visual regression tests; they come later. `/styleguide` covers manual checks in both themes until then.
- **Booking page address:** the dashboard shows `/book/{slug}` on the web app; the page itself is built in a later step.
- **Old email links stop working.** Links sent before this change use `?token=`; the pages read only `#token=`. That matters only for local test emails.

## Check yourself
1. Why can't the access token go in localStorage, and what brings it back after a reload?
2. Five requests get a 401 at the same moment. How many refresh calls reach the API, and why does that matter?
3. A user has business A open in one tab and switches to business B in another. What stops tab one from showing A's cached customers under B's token?
4. Why does the CSP nonce force every page to render per request?
5. Why is the reset token in the fragment and not the query string?

Answers: 1) Any script running in the page (an XSS) can read localStorage and send the token elsewhere; memory dies with the tab. The HttpOnly refresh cookie, which script cannot read, gets a new token from `/auth/refresh`. 2) One: the refresher is single flight. Each refresh rotates the cookie, and parallel rotations of the same cookie would look like token theft to the backend. 3) The `session-changed` broadcast makes tab one clear its cache and load the new session. Even without it, its next refresh returns a session for B, and the controller clears the cache when the tenant changes. 4) The nonce must be unknown to attackers, so it is new for every response; a page built once in advance would carry the same nonce for everyone. 5) Browsers never send the fragment to a server, so it stays out of access logs, proxies, analytics and Referer headers.
