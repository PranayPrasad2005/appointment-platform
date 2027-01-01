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
| `auth_find_invitation(hash)` (step 5) | `/auth/invitations/lookup` and both logged-out accept endpoints | business name, invited email, role, whether an account exists |
| `auth_consume_invitation(hash)` (step 5) | every accept endpoint | invitation id, tenant, email, role, staff member |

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
A business sets up **staff**, the **services** each one performs, weekly **working hours** and **time off**. From those, `availability.py` works out the open **slots** for a service on given days, in the business's own timezone. A **booking** takes one slot for one staff member and one **customer**, who is recognised by phone number. Bookings come from the dashboard (logged-in users) or from a **public booking page** addressed by the business's slug, with no login. Every booking change also writes an **outbox event** in the same transaction; Phase 4a delivers those as emails.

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
- **Expired `idempotency_keys` and used or expired `booking_links`** are deleted by the daily cleanup (Phase 4a).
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

# How Phase 3b step 1 works (the web app foundation)

## The idea in one paragraph
`frontend/` is a Next.js app (App Router, TypeScript strict) that every later screen builds on. It has its own design system (tokens, fonts, components with every state), a typed API client generated from the backend's OpenAPI schema, a session layer that keeps the access token only in memory, the sign-in screens, and strict security headers. The backend gained CORS for the web app's origin, and its email links now carry tokens in the URL fragment.

## The design system
- **Idea:** a day has a cadence: hours that return in a steady order, like threads in woven cloth. The look comes from an appointment ledger: warm paper, ink, fine ruled lines, and one indigo thread.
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

**Logout.** `POST /auth/logout` revokes the cookie; the tab clears its token and cache, then posts `{type: "logout"}` on the `auth` BroadcastChannel. Every other tab clears its token and cache, and `RequireSession` sends it to `/login`. A business switch posts `session-changed`, and other tabs clear their cache and load the new session.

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

# How Phase 3b step 2a works (dashboard setup screens)

## The idea in one paragraph
Signed in, an owner now sees the Cadenor **app shell** (a sidebar on a desk, a bottom tab bar on a phone) and can set the business up without the API docs. **Settings** decides when customers may book, **Services** what they can book and at what price, and **Team** who they book, with weekly hours, time off and business holidays. Every date is shown in the **business's** timezone and every price comes from paise. Staff see the same screens read-only. The backend gained three small read and session endpoints these screens needed, and nothing in the database changed.

## What changed on the backend, and why
| Endpoint | Why it was needed | How it stays safe |
| --- | --- | --- |
| `GET /auth/tenants` | The business switcher needs the user's businesses; until now only the login response had them | Reuses `service.user_tenants()` (the existing `auth_user_tenants()`), so it returns only the caller's own memberships |
| `POST /auth/switch-tenant {tenant_id}` | The refresh cookie belongs to one business, and `select-tenant` needs a selection token that only login hands out | Needs a valid access token (a cookie alone cannot trigger it from another site), re-checks the membership now (403 otherwise), revokes this session's refresh token, then issues tokens and a cookie for the chosen business. Rate limited per user (`SWITCH_TENANT_PER_USER`, 30 an hour) |
| `GET /booking-settings/options` | The settings form must offer only values the API accepts, and the service form needs the business's default currency | `booking/options.py`: timezones from tzdata's `zone.tab` (current names such as `Asia/Kolkata`, without old aliases such as `Asia/Calcutta`), countries from `phonenumbers`, each with its currency from `currencies.py`. Browsers have their own timezone lists, which differ (Chrome offers `Asia/Calcutta`, not `Asia/Kolkata`) |

Tests: `tests/test_switch_tenant.py` covers a switch, a refused switch, a removed membership, a missing token, the old refresh token dying and the rate limit. `test_booking_setup_api.py` checks that every offered value passes `BookingSettingsPatch`.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `src/app/(auth)/layout.tsx` | The sign-in sheet keeps a 32px ruled rhythm; the indigo thread is drawn inside the text block | Fixes step 1's bug: the thread sat at a fixed height while the text moved with the window, so it crossed the headline. Now it moves with the text, and baselines sit on the rules |
| `src/app/dashboard/layout.tsx`, `dashboard-frame.tsx` | `RequireSession`, then `MeProvider` (keyed by business), then `AppShell` around every dashboard page | One guard for all pages. The key remounts every screen after a business switch, so no half-filled form carries over |
| `src/components/shell/*` | Sidebar, phone top bar, bottom tab bar with a "More" sheet, user menu (`account.tsx`: switch, log out), navigation list (`nav.ts`) | Owners check their day on the phone, so the main destinations sit in the thumb's reach |
| `src/lib/session/me.tsx` | `useMe()` (the session inside the dashboard), `useCan()` (`manage` for owner and manager), `roleNames` | Screens decide what to show without each handling "signed out" |
| `src/lib/session/controller.ts` | New `switchTenant(id)`: calls the endpoint, then the existing `adopt()` | A switch is a new session like a login: new token, cleared cache, broadcast to the other tabs, fresh `/auth/me` |
| `src/lib/api/hooks/*` | TanStack Query hooks per resource: settings and options, services, staff (hours, upcoming bookings), exceptions, tenants | Keys all start with `tenantKey(me.tenant.id, ...)`; each mutation invalidates exactly what it changes (below) |
| `src/lib/format/datetime.ts` | Dates and times through `Intl` with the business's `timeZone`; `formatWall*` for wall-clock values; `describeWallRange` for time off | The device's zone is never used (see below) |
| `src/lib/format/money.ts` | `formatMoney` (en-IN, `₹1,23,456.50`), `toMinor`/`fromMinor` by string digits, `currencySymbol`, `isAmount` | No floating-point error (see below) |
| `src/lib/format/units.ts` | Minutes to and from hours and days (`1440` → 1 day) | The settings form never shows raw minutes (the Phase 3a decision) |
| `src/lib/format/places.ts` | Country names (`Intl.DisplayNames`), UTC offsets, options for the pickers | Codes from the API, names from the browser |
| `src/lib/hours/week.ts`, `app/dashboard/team/hours-form.ts` | The week as 7 days of intervals; `dayProblems` finds overlaps and reversed intervals; conversion to the API's sorted list and back | The same rules as the API's `WeekIn`, run while typing |
| `src/lib/forms/server-errors.ts` | `codeToField` can target several fields (or give each its own message); `fieldMap` maps API names to form names | `empty_booking_window` must mark both lead time and horizon; `min_lead_minutes` is the form's `leadValue` |
| `src/app/dashboard/settings/*` | `settings-form.ts` (zod schema, `toForm`, `toPatch`, error maps) and the screen | Rules tested apart from the page |
| `src/app/dashboard/services/*` | `service-form.ts` and the screen: list, dialog form, presets, deactivate | |
| `src/app/dashboard/team/*` | Team list and holidays, staff detail (services, hours, time off, deactivate), `hours-editor.tsx`, `time-off.tsx` | |
| `src/components/ui/*` (new) | Switch, Checkbox and CheckboxGroup, Combobox, DropdownMenu, ConfirmDialog, Badge, Skeleton and LoadingBlock, EmptyState and ErrorState, PageHeader and Section, InputGroup, Presets | Built once with every state, shown in `/styleguide` |
| `src/test/render-dashboard.tsx` | Renders a screen as a signed-in owner or staff member, with `fetch` stubbed by a table of routes | Screens are tested through the real API client, down to the request bodies |

## How the main flows work
**Saving settings.**
1. The form loads `/booking-settings` and shows minutes in hours and days (`toForm`). A stored value that is not a whole hour stays in minutes rather than being rounded.
2. On Save, zod checks each field and the two combination rules: lead time shorter than the horizon, and cutoff no longer than the horizon. The messages appear on the fields concerned, and nothing is sent.
3. `toPatch` compares with the stored values and sends only what changed, in minutes. If the timezone changed, a dialog first explains what moves.
4. The API checks the combinations again, against stored values too (another tab may have changed the horizon). A `422 empty_booking_window` or `cancel_cutoff_beyond_horizon` goes through `applyServerErrors` onto the same fields.
5. On success the response replaces the cached settings (`setQueryData`) and resets the form.

**Switching business.**
1. The user menu (or the phone's More sheet) calls `router.push("/dashboard")` first. A page such as `/dashboard/team/<id>` names something of this business, and would refetch (and 404) in the next.
2. `controller.switchTenant(id)` calls `POST /auth/switch-tenant`.
3. `adopt()` clears the whole query cache, stores the new access token, broadcasts `session-changed` (other tabs reload their session) and loads `/auth/me`.
4. `MeProvider` is keyed by business, so every screen remounts with empty local state.

**Editing hours.**
1. The form holds 7 days, each a field array of `{start, end}`.
2. The zod schema reports overlaps and reversed intervals on the fields concerned.
3. With a resolver, react-hook-form only updates the errors of the field you changed. An overlap involves two intervals, so the editor re-validates the whole week (`trigger("days")`) on every change. Both intervals then show the message, and Save stays disabled until the week is valid.
4. On save, the intervals are sorted the way the API expects. A server error on `intervals.3.end_time` is mapped back to the form row it came from.

**What each change refreshes** (mutations invalidate by key prefix):
- **Services:** the services list and staff, because staff carry `service_ids`.
- **Staff edits:** the staff list and that person's detail.
- **Hours:** the saved response is written straight into that person's hours.
- **Time off:** every exceptions list, because a holiday shows on every staff page.
- **Settings:** the settings entry.

## Why the business's timezone, never the browser's
A salon in Mumbai has one clock: its own. The owner may check bookings from a phone set to Dubai time while travelling, and a manager's laptop may be set to UTC. If the app used the device's zone, a 10:00 appointment would show as 08:30 on one device and 04:30 on another. Every function in `format/datetime.ts` therefore takes the business's `timezone` from `/booking-settings` and passes it to `Intl.DateTimeFormat`.

Working hours and time off are stored as wall-clock times ("09:00"). They are shown exactly as written, never converted. The Vitest setup sets `TZ=America/Los_Angeles` for every test, so any function that leaked the device's zone would give a visibly wrong answer. The tests cover Kolkata, a late UTC instant that is already the next day in India, and both 2026 London clock changes.

## Why money uses string arithmetic
`19.99 * 100` is `1998.9999999999998` in JavaScript, so `Math.floor` would store ₹19.98 and `Math.round` only hides the problem. `toMinor("19.99", "INR")` joins the digits instead: `"19" + "99"` → `1999`. The number of minor digits comes from `Intl` per currency (INR 2, JPY 0, KWD 3).

The form sends `price_minor` and no `currency`, so the API applies the business's default (Phase 3a). The form shows that currency's symbol from the options endpoint, and asks for a country first if there is none.

## Role-aware screens, server-side enforcement
`useCan().manage` is true for owners and managers. For staff, the screens hide Add, Edit, Deactivate and Save, disable the inputs and say "View only". This is a courtesy, not the protection: every write endpoint still requires owner or manager (`manager` dependency in `setup_routes.py`) and answers 403. A crafted request from a staff login fails on the server whatever the page shows.

## Decisions to remember
- **Invitations and the members list came in step 5** (see the end of this file). The Team screen links logins to staff members there.
- **Deactivating a staff member is allowed even with upcoming bookings.** Someone leaving at short notice must come off online booking at once. The dialog counts their confirmed upcoming bookings (up to 100, "more than" beyond) and tells the owner to reassign or cancel them first. Deactivation itself cancels nothing.
- **A timezone change asks first.** Bookings are instants, so they keep their moment and show at a new clock time. Hours are wall-clock, so 09:00–17:00 stays 09:00–17:00, now in the new zone, and the open slots move. The dialog shows a real example in both zones.
- **Timezone list from the server, names from the browser.** Codes and the zone-per-country lists come from `/booking-settings/options`, cached for the session. `Intl` only supplies display names and offsets. A tenant that stored an old alias (`Asia/Calcutta`) still sees it, because the picker adds the current value if it is missing.
- **`cn()` does not merge Tailwind classes.** Passing `px-1` to a Button that already has `px-2` leaves both, and the stylesheet order decides. Components take layout classes from outside (`shrink-0`, widths on a wrapper), never conflicting ones.
- **The Combobox ranks matches.** Typing `indi` puts India (starts with the text) before British Indian Ocean Territory (a word starts with it).

## Check yourself
1. A manager's laptop is set to UTC and the business is in Asia/Kolkata. A booking is stored as `2026-12-21T04:30:00Z`. What time does the dashboard show, and which function makes sure of it?
2. Why does `toMinor` not simply compute `Math.round(Number(text) * 100)`?
3. A staff login sends `PATCH /services/<id>` by hand. What stops it, given the page hid the button?
4. Two Monday intervals overlap. Why does the editor call `trigger("days")` on every change instead of relying on react-hook-form's field validation?
5. What three things happen to the old session when the user switches business, and where is each done?

Answers: 1) 10:00 am (04:30 UTC + 5:30): `formatTime` passes the business's `timeZone` to `Intl.DateTimeFormat`, so the laptop's zone never enters. 2) Floating point: `Number("19.99") * 100` is not exactly 1999. Rounding hides that case, but parsing the digits is exact for every input and also rejects too many decimals instead of silently rounding them. 3) The route's `manager` dependency (`require_role("owner", "manager")`) answers 403; the UI's `useCan()` only decides what to show. 4) With a resolver, react-hook-form updates errors only for the field that changed, so the other interval of the overlap would show no message; validating the whole `days` array marks both. 5) The server revokes its refresh token (`switch_tenant` in `auth/routes.py`); the tab clears its whole query cache and stores the new token (`adopt()` in `controller.ts`); the other tabs are told through the `session-changed` broadcast and reload their session.

# How Phase 3b step 2b works (daily work screens)

## The idea in one paragraph
The dashboard now does the day's work. **Today** shows the business day's bookings by team member, the next one highlighted, and finished bookings nobody has marked yet. The **Calendar** draws a day (one column per person) or a week (one person) on a CSS grid, with every booking at its real time, also on the days the clocks change. **Bookings** lists and filters everything, and a **drawer** shows one booking with its actions. **New booking** takes a walk-in or a phone call with open times from the availability endpoint, and cannot book twice on a flaky connection. **Customers** finds, edits and shows the history of the people who book. Screens refresh every minute and when the window regains focus. Staff see only their own bookings, and only the actions they may take.

## What changed on the backend, and why
| Change | Why | Safety |
| --- | --- | --- |
| `blocks_until` on every booking response | The calendar draws the buffer after each booking; until now the API returned only `end_at` | Read-only: the column already existed and is what the no-overlap constraint uses |
| `order=asc\|desc` on `GET /bookings` | A customer's history should start with the latest visit; ascending paging would show their first-ever visit first and bury recent ones behind pages | Default stays `asc`, so existing callers are unchanged. With `desc` the cursor means "older than" (`(start_at, id) < cursor`). The staff restriction runs before it, as before |

Everything else the screens needed already existed: `GET /bookings?customer_id=`, `/availability`, cancel and status, `/customers`, `/staff` (its `user_id` tells a staff login which person they are), hours and time off. Tests: `test_newest_first_order_pages_backwards`, `test_newest_first_still_limits_staff_to_their_own`, `test_blocks_until_includes_the_buffer`.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `src/lib/format/zoned.ts` | Wall-clock time in the business's zone to a real instant, with no date library; `dayBounds` (local midnight to the next, 23/24/25 hours); `hourMarks`; ISO weekdays | Working hours and time off are wall-clock values, bookings are instants; the calendar needs both as minutes since local midnight. Same rules as the backend's `local_to_utc` |
| `src/lib/calendar/layout.ts` | Pure maths: bookings to top/height/buffer and side-by-side lanes; working hours and time off to shaded spans; the now-line; where to scroll; which staff to show | Tested on London's 23- and 25-hour days and in Kolkata, with the device set to Los Angeles |
| `src/lib/calendar/url-state.ts` | Parse and build the query strings of the calendar, bookings list, customers and new-booking prefills | A reload, the back button or a shared link shows the same view. Bad values fall back to defaults; the URL is user input |
| `src/lib/booking/submit.ts` | `BookingSubmitter`: one Idempotency-Key per submission, busy retries | See "Booking safely" below |
| `src/lib/booking/rules.ts` | `canCancel`, `canMark`, `needsMarking`, `inProgress`, labels | The UI shows only what the API would accept |
| `src/lib/api/hooks/bookings.ts`, `customers.ts` | Queries and mutations; `fetchAllBookings` follows the cursor for a day or a week | Keys start with `tenantKey(...)`; invalidation by prefix |
| `src/lib/use-search-state.ts`, `use-now.ts` | Change parts of the query string with `router.replace`; a clock that ticks every 30 s | The now-line moves, and Completed appears once a booking starts, without a reload |
| `src/components/ui/drawer.tsx`, `segmented.tsx`, `textarea.tsx` | Side sheet (bottom sheet on phones), Day/Week radio group, multi-line input | Built once with every state, shown in `/styleguide` |
| `src/components/booking/*` | `BookingDrawer`, `StatusActions` (Completed, No-show), `CancelBooking`, `StatusBadge` | One drawer and one set of actions for Today, the calendar, the list and a customer's history |
| `src/app/dashboard/today.tsx` | Agenda by staff, counts, next booking, "Not marked yet", setup checklist until done | |
| `src/app/dashboard/calendar/*` | The grid (`calendar-screen.tsx`) and one day column (`day-column.tsx`) | |
| `src/app/dashboard/bookings/*`, `bookings/new/*` | The list with filters, and the new-booking form (`booking-form.ts` holds its zod schema and body builder) | |
| `src/app/dashboard/customers/*` | Search, add, edit, history | |
| `src/components/shell/nav.ts` | `managersOnly` hides Customers from staff | The API refuses staff anyway (403) |
| `src/test/navigation.ts`, `booking-fixtures.ts` | A `next/navigation` stand-in with a real address; bookings and staff for tests | Screens are tested with their URL state |

## How the main flows work
**Drawing a day.**
1. `dayBounds(date, tz)` finds local midnight and the next local midnight as instants. In London on 29 March 2026 they are 23 hours apart; on 25 October, 25.
2. A column is that many minutes tall (1.2 px per minute: an hour is 72 px, nine grid steps).
3. A booking's top is `(start - midnight)` in real minutes, its height `(end - start)`, its buffer `(blocks_until - end)`. So 03:00 sits 120 minutes down on the spring day and 240 on the autumn day.
4. Working hours are converted per date (`wallToInstant`): a time the clock skips moves forward past the gap, and a repeated time is the first occurrence for a start and the second for an end. The shading is the complement of the working spans; time off is clipped to the day.
5. The gutter labels a normal day. In the week view a clock-change column labels its own hours (01:00 twice in October), because its rows no longer line up with the gutter.
6. Bookings fetched start one day early, so one running past midnight still shows on the next day, clipped.

**Who gets a column.** Every active member, plus inactive ones with bookings in view (`visibleStaff`), marked **Inactive**. Otherwise a booking would vanish the day its staff member is deactivated, although the customer is still coming. The same rule feeds Today's groups and the staff filters. Staff logins get only their own column.

**Booking safely (new booking).**
1. On Book, an owner or manager adding a new customer first creates them (`POST /customers`). A `409 duplicate_phone` carries `existing_id` (`ApiError.detail("existing_id")`), and the form offers "Use <name>" instead of a duplicate. Once created, the form switches to that customer, so a retry does not create them again.
2. `BookingSubmitter.submit` sends `POST /bookings` with an `Idempotency-Key`. The key is kept until the booking succeeds or the body changes, so pressing Book again after a network error replays the original booking instead of making a second one.
3. `503 try_again` (three database deadlocks in a row) waits for `Retry-After` and retries with the same key, up to three times, showing "busy, trying again".
4. `409 slot_taken` / `slot_unavailable`: the chosen time is cleared, the slots are refetched, a note explains, and everything else stays. Picking another time changes the body, so the next press gets a new key.
5. Success invalidates every booking and availability query and opens the booking on the calendar.
Staff cannot read or create customers, so their form sends the name and phone in the booking; the API matches the phone to an existing customer.

**Freshness and invalidation.** Today, the calendar, the list and an open drawer refetch every 60 seconds and on window focus (`LIVE` in `hooks/bookings.ts`), because bookings also arrive from the public page. Mutations invalidate by prefix:
- booking created, cancelled or marked: `tenantKey(id, "bookings")` and `tenantKey(id, "availability")` (a cancel frees a slot);
- customer added or edited: `customers` and `bookings` (bookings show the customer's name and phone).

**Not marked yet.** Today also loads confirmed bookings from the last 7 days and lists those whose end has passed. Completed and No-show are final on the server, so each asks first, in the drawer and in this list alike (`StatusActions`).

**Staff role.** The server already limits staff to their own bookings (404 for others) and refuses customer endpoints (403). The UI follows: one calendar column, no team filter, no Customers page or link, the booking form fixed to themselves. They keep Cancel, Completed and No-show on their own bookings, because the API allows them. An unlinked staff login gets a note to ask for linking, not an empty screen.

## Decisions to remember
- **No calendar library.** The layout is about 200 lines of pure, tested functions; a library would bring its own idea of time zones (usually the device's) and of what a day is.
- **One hours request per person.** The day view loads each column's hours separately (`useHoursFor`, cached per person, the same key as the Team screen). Fine for small teams; an aggregate `GET /staff/hours` is the first thing to add if teams grow.
- **Polling, not push, for now.** design.md asks for server-sent events; a 60-second refetch plus refetch on focus is the stepping stone. Phase 4's events can replace the interval without changing the screens.
- **The drawer's state is in the URL** (`?booking=<id>`), so the back button and a reload behave, and a link to a booking can be shared within the team.
- **Customer history comes from `GET /bookings?customer_id=&order=desc`**, not a new endpoint: one listing rule for every screen.

## Check yourself
1. A London business has a booking at 03:00 on 25 October 2026. How far down the column is it, and why is that not 180 minutes?
2. Ben is deactivated but has a booking tomorrow. What does tomorrow's calendar show, and why?
3. The network drops while "Book" is pending. The receptionist presses Book again. Why is there still only one booking?
4. Two receptionists book the same slot. What does the second one see, and what stays in the form?
5. Why is the Customers item hidden from staff if the API refuses them anyway?

Answers: 1) 240 real minutes: the clocks go back at 02:00, so 01:00–02:00 happens twice and four real hours pass between midnight and 03:00. Columns measure real time. 2) A Ben column with an **Inactive** badge holding that booking: `visibleStaff` keeps inactive members who have bookings in view, so no booking disappears. 3) `BookingSubmitter` reuses the same `Idempotency-Key` for an unchanged body; the API stored the key with the first booking and returns that booking (`Idempotent-Replayed: true`). 4) "Someone else booked that time", the time buttons refreshed without that time; the customer, service, person, date and note stay. 5) Courtesy: a link that always fails is confusing. The protection is the API's `manager` dependency (403).

# How Phase 3b step 3 works (public booking pages)

## The idea in one paragraph
Customers now book without an account at `/book/<slug>`: choose a service, a person (or **Any available**), a day and a time, type a name and phone, check and confirm. The confirmation gives them a **manage link** and an **Add to calendar** file, and the link opens `/book/<slug>/manage`, where they see the booking and can cancel it until the cutoff. The pages are server-rendered with the business's name and services (fast on phones, and a shared link previews well), load **no session code**, show every time in the business's timezone with its name next to it, and cannot book twice on a flaky connection. Owners get a **Share on WhatsApp** button next to their booking link.

## What changed on the backend, and why
| Change | Why | Safety |
| --- | --- | --- |
| `country_code` and `calling_code` on `GET /public/{slug}` | The phone field shows the business's code (`+91`), because the API reads a number without `+` as a number of that country | Read through the normal tenant session after `public_tenant_by_slug`; `public_lookup` gained nothing. The calling code comes from `phonenumbers`, the same library that normalises the number. Tests: `test_info_shows_the_business_and_its_rules`, `test_info_without_a_country_has_no_calling_code` |

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `src/app/(app)/layout.tsx` | `AppProviders` (session, refresh, token store) for the sign-in screens, dashboard and styleguide, which moved into the `(app)` route group | The root layout no longer loads the session, so `/book` never does. URLs did not change: a `(group)` folder is not part of the path |
| `src/app/book/layout.tsx`, `src/lib/public/providers.tsx` | `PublicProviders`: a TanStack Query client and nothing else | Customers are never signed in; no refresh request, no token, no BroadcastChannel |
| `src/lib/api/public-client.ts`, `unwrap.ts` | `publicApi`: openapi-fetch with plain `fetch` and `credentials: "omit"`; `unwrap()` moved to its own module (re-exported from `client.ts`) | The public pages share the error handling (`ApiError`, codes, Retry-After) without importing `client.ts`, which pulls in the refresh logic |
| `src/app/book/no-session.test.ts` | Replaces `refresh`, `token-store`, `client` and the session modules with versions that throw when imported, then imports every `/book` module | Proof, not a promise: a future import of session code from a public page fails the tests |
| `src/lib/public/server.ts` | `getPublicPage(slug)`: info and services, fetched on the server, cached 60 s per slug, wrapped in React `cache()` | Shared by `generateMetadata` and the page in one request; see "The 60-second cache" |
| `src/app/book/[slug]/page.tsx`, `not-found.tsx` | Server page: business name, timezone label, title and Open Graph tags; `notFound()` for an unknown or switched-off slug | The HTML already says who the business is and what they offer |
| `src/components/public/*` | `PublicFrame` (one calm column, the product name small in the footer), `Unavailable`, `Busy`, `ChoiceButton` (56px rows) | Built once for both pages, on the same tokens as the dashboard |
| `src/lib/public/flow.ts` | The steps as a pure reducer; `bookingBody` (always the same key order); `restoredState` (a saved body back into a review step) | Step order, skipping, and what each change keeps are unit-tested without a browser |
| `src/app/book/[slug]/booking-flow.tsx` | Wires the reducer to the steps, submits, handles each error code | The only component that talks to `POST /bookings` |
| `choose-steps.tsx`, `time-step.tsx`, `details-step.tsx`, `review-step.tsx`, `confirmation.tsx`, `step-heading.tsx` | One component per step; each heading takes focus when its step opens | Short files, each with one job |
| `src/lib/public/days.ts` | 14-day windows up to the horizon; slots by local date and by Morning/Afternoon/Evening, read from `start_local` | The API already converted to the business's zone; the browser never converts again |
| `src/lib/public/zone.ts` | "Kolkata time (GMT+5:30)" | The label beside every time |
| `src/lib/public/details-form.ts` | zod schema for name, phone, email, note, mirroring `CustomerDetails` | Same limits as the API; server 422s land on the same fields |
| `src/lib/booking/submit.ts` | `BookingSubmitter` now takes a `KeyStore` (memory by default) | One submitter for the dashboard (memory) and the public page (sessionStorage) |
| `src/lib/public/attempt-store.ts` | The `KeyStore` in sessionStorage, 30-minute expiry, per business | See "Booking exactly once" |
| `src/lib/public/ics.ts` | Builds the `.ics` file in the browser | See "Add to calendar" |
| `src/lib/public/manage-token.ts`, `manage/manage-booking.tsx`, `manage/page.tsx` | Read `#t=` and leave it in place; show, cancel, explain `too_late` and `invalid_link` | The link is reusable until the booking is cancelled or starts |
| `src/lib/public/hooks.ts`, `use-countdown.ts` | Availability query (keys `["public", slug, ...]`), the booking and manage calls; a seconds countdown for 429 | There is no tenant id on these pages, so the slug starts the key |
| `src/components/dashboard/booking-link.tsx` | **Share on WhatsApp** next to **Copy link** (Settings and Today) | `wa.me/?text=` with "Book your appointment at {name}: {link}", opened with `rel="noopener noreferrer"` |
| `next.config.ts` | `/book/:slug/manage` gets `Referrer-Policy: no-referrer`; `allowedDevOrigins` from `DEV_ALLOWED_ORIGINS` | The manage page keeps a secret in its address; the phone test needs the dev server reachable by IP |
| `src/test/stub-fetch.ts`, `public-fixtures.ts` | The fetch stub (moved out of `render-dashboard.tsx`), a Kolkata salon with a one-person and a two-person service | Public tests do not import any session test helper |

## How the main flows work
**Opening the page.**
1. The server calls `GET /public/{slug}` and `/services` (from the cache if it is under 60 seconds old). A 404 renders the "isn't available" page with status 404; other trouble renders "couldn't open this page just now", not a 404.
2. `generateMetadata` uses the same result (React `cache()`): `Book at <name>`, a description listing up to four services with duration and price, Open Graph and Twitter tags, and `noindex`. An unknown slug gets the generic title "Booking page", so even the title does not reveal whether a business exists.
3. The flow is a client component, but it is rendered to HTML on the server too, so the service list is in the first response. The browser then takes over (hydration) and, if this tab has an unfinished attempt, restores it.

**Choosing a time.**
1. One `GET /public/{slug}/availability?service_id&from&to[&staff_id]` covers 14 days from today in the business's zone (`todayKey(tz)`), the API's maximum. The last date offered is today + horizon.
2. Slots are grouped by `start_local`'s date. Days with none are disabled (`aria-label` says "no open times") and the first open day is selected, derived during render, so no effect has to "fix" the state.
3. The strip is a `radiogroup`: one Tab stop, arrow keys and Home/End move between open days only. Times are buttons grouped Morning (before 12:00), Afternoon (before 17:00), Evening, by the business's clock.
4. **Later dates** loads the next window; **Earlier dates** goes back (cached).

**Booking exactly once.**
1. On Confirm, `BookingSubmitter.keyFor(body)` looks in the `KeyStore`: the same body (as JSON) gets the saved key, any change gets a new one, saved with the body and the time.
2. `POST /public/{slug}/bookings` with `Idempotency-Key`. The API stores the key in the booking's transaction, so a retry with that key returns the first booking (`Idempotent-Replayed: true`) with a fresh manage link.
3. Success clears the store. A network error keeps it: pressing Confirm again, **or reloading the page**, reuses the key. After a reload the flow rebuilds the review step from the saved body (`restoredState`), and `bookingBody` serialises it identically, so the key matches.
4. `503 try_again`: the submitter waits `Retry-After` and retries with the same key, up to three times ("busy, trying again").
5. `409 slot_taken`/`slot_unavailable`: the cached times are dropped and fetched again, the flow returns to the time step **on the same day** with a note, and service, person and details stay (`lostTime` in `flow.ts` remembers the day). If that day is now full, the page says "No times left on ..." and the customer picks another; it never moves them to another day unasked. Another time is another body, so another key.
6. `429`: "Too many attempts. Try again in N seconds", counting down, Confirm disabled. `422 invalid_phone` (or any field error) returns to the details step with the message on the field. `404 not_found` (switched off meanwhile) shows the unavailable page.

**Add to calendar.** `buildIcs` writes `DTSTART;TZID=Asia/Kolkata:20261222T100000`: the business's wall time and zone. An iCalendar file that names a TZID must describe it in a `VTIMEZONE`, which normally lists every daylight-saving rule of the zone; the browser has no rule database, only Intl's offset at an instant. So the file has a one-observance `VTIMEZONE` with the offset in force at the booking (`+0530`; London `+0100` in July, `+0000` in January), which is exact for this event. If the clocks change *during* the booking, the file uses UTC times (`…Z`) instead, which are always right. Lines are CRLF-terminated, text is escaped and long lines folded at 75 bytes without splitting a character. The manage link is **not** in the file: calendars sync to other services and get shared, and anyone with the link can cancel.

**Managing.**
1. `/book/<slug>/manage#t=<token>`: browsers never send the fragment to a server. The page reads `t` with `useSyncExternalStore` (and follows `hashchange`) and **leaves it in the address bar**, unlike `#token=` email links, which are read once and removed: this link is the customer's way back until the booking is cancelled or starts.
2. `POST …/bookings/manage {token}` shows the booking. Looking does not use the link up.
3. The page offers **Cancel booking** only while the booking is confirmed and now is before `cancellable_until` (the clock ticks every 30 s). Otherwise it explains the cutoff ("up to 1 day before … Please contact <business> directly").
4. `POST …/bookings/cancel {token, reason}`. Success shows the cancelled booking; the link is now used, so a reload says "This link no longer works". `409 too_late` (for example, the owner lengthened the cutoff meanwhile) shows the explanation; the API rolled back the "used" mark, so the link still works.
5. The page sends `Referrer-Policy: no-referrer` and `noindex`, so its address goes nowhere.

## The 60-second cache
Every server-side fetch reaches the API from the web server's address. The public read limit is 120 requests a minute **per IP**, so without a cache every visitor would share one counter, and a busy day would lock everyone out. With Next's data cache (`next: { revalidate: 60 }`), the API sees about one read per slug per minute, however many people open the page. The cost: a new price, or a switched-off page, can show in the HTML for up to a minute. Nothing that matters is cached: availability and booking come straight from the API in the browser (each visitor's own IP), and they answer 404 at once when booking is off, which shows the unavailable page.

## Decisions to remember
- **No session code on public pages**, enforced by `no-session.test.ts`. The refresh cookie is `SameSite=Strict` and on path `/auth` anyway; the point is that a public page has no reason to run login code at all, and less code means less to go wrong.
- **The booking attempt in sessionStorage holds personal details** (name, phone, email, note: the request body). That is why it is short-lived: written only when Confirm is pressed, deleted on success and by **Start over**, and deleted when read more than 30 minutes after it was saved. sessionStorage belongs to one tab and disappears when the tab closes; other sites cannot read it. The "access token only in memory" rule is about login sessions, which these pages do not have; the attempt has no value to an attacker beyond the details the customer just typed into the same page.
- **Both pages are `noindex` for now.** Planned: a setting **"Allow search engines to list my booking page"**, default off, available only to businesses with a verified email (later perhaps only once they have real bookings, or after a review). Signup is open, so indexed pages would be an easy way to put spam or scam pages under our domain into search results.
- **No Open Graph image yet.** WhatsApp shows the title and description; a generated image with the business name is a later nicety. Previews need a public address: WhatsApp's servers cannot fetch `localhost` or a LAN IP.
- **The confirmation email** came with Phase 4a; WhatsApp follows in Phase 5. The screen promises an email only when the customer typed an address and the business can send one.
- **Any available sends no `staff_id`**, so the API picks the least busy free person; a one-person service skips the question and also sends none.
- **The phone is not parsed in the browser.** The API's `phonenumbers` with the business's country decides; the browser only shows the code. One rule, in one place.
- **`useCountdown` and `useNow`** keep the page honest about time without reloads: the 429 countdown, and Cancel disappearing at the cutoff.

## Check yourself
1. A customer presses Confirm in a tunnel; the request reaches the API, but the response never arrives. They reload the page at home. Why do they not end up with two bookings?
2. Why is the manage token left in the address bar, when the email tokens are removed from it?
3. The salon raises its price. When does the booking page show the new price, and why not at once?
4. Why does the `.ics` file use UTC times for a one-hour London booking starting at 01:30 BST on 25 October 2026 (the night the clocks go back), and local times for nearly every other one?
5. How do we know a future change will not make `/book` load the refresh code?

Answers: 1) The first attempt's key and body are in sessionStorage. After the reload the flow restores the review step from that body; Confirm sends the same body with the same key, and the API, which stored the key with the booking, returns the existing booking instead of making another. 2) The email tokens are single-use secrets for one action; the manage link is the customer's lasting way back to the booking until it is cancelled or starts, so a reload or a bookmark must keep working. It is still never sent in a URL (fragments stay in the browser; the token goes in POST bodies), and the page sends no Referer. 3) Within 60 seconds: the server's info and services are cached that long per slug, so that every visitor does not count against one shared per-IP limit. 4) The clocks go back during that booking, so its start and end have different offsets (+0100, +0000), and a one-observance `VTIMEZONE` can describe only one; UTC is exact for both. 5) `no-session.test.ts` makes the session modules throw when imported and imports every `/book` module; any new import path to them fails the test.

# How Phase 3b step 4 works (end-to-end tests)

## The idea in one paragraph
The backend tests prove the rules and the frontend tests prove the screens, each with the other side replaced by a stand-in. Nothing proved that they work **together**: the cookie between two origins, the email link, the CSP on the built pages, the race for a slot between two real browsers. The end-to-end tests (`frontend/e2e`) drive Chromium through whole journeys on the real stack: PostgreSQL, Redis, uvicorn, the email worker, and the **production build** (`next build`, `next start`). They are slow and few on purpose. They check journeys; the details stay in the faster tests.

## How a run works
1. `npm run e2e` starts `scripts/e2e.mjs`. It calls `backend/scripts/e2e_database.py`, which drops and recreates `platform_e2e`, runs `roles.sql` and `alembic upgrade head` (so the migrations are tested too), and empties Redis database 14.
2. It runs `next build` with `NEXT_PUBLIC_API_URL=http://localhost:8100`. That value is written into the built files, so the build must know it.
3. `playwright test` starts the API (8100), the worker, the publisher and the web app (3100) from `playwright.config.ts`, waits until each is ready, runs the tests one at a time and stops the servers.

Locally and in CI (job `e2e`) this is the same command.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `backend/app/email/providers.py` | `TestOutboxProvider`: stores each email in Redis under `test:outbox:<address>` for an hour | The tests read the verify and reset links there. The queue, worker and templates before it are the real ones |
| `backend/app/config.py` | Refuses `EMAIL_PROVIDER=test` unless `ENVIRONMENT=test`; allows `http://` origins in `test` for `localhost` and `127.0.0.1` only | The outbox holds working reset links. The API and the worker both read the settings on import, so neither starts |
| `backend/tests/test_test_outbox.py`, `test_cors.py` | Prove both refusals, also by starting the real processes | A guard nobody tests is a comment |
| `backend/scripts/e2e_database.py` | The empty database | It drops a database, so it refuses names not ending in `_e2e`, and Redis database 0 |
| `frontend/scripts/e2e.mjs` | `npm run e2e`: database, build, Playwright | One command for people and CI |
| `frontend/playwright.config.ts` | Servers, time zone, one worker, no retries, traces | See "Decisions" |
| `e2e/support/env.ts` | Ports, database and Redis addresses | The runner, the servers and the tests cannot disagree |
| `e2e/support/fixtures.ts` | The `test` every journey imports: clears rate limits, `openBrowser()`, `expectAccessible()`, `openPage()` | The checks apply to every test without being asked for |
| `e2e/support/watch.ts` | Collects CSP violations, uncaught exceptions, console errors and failed requests | See "What fails a test besides its own checks" |
| `e2e/support/stores.ts` | Direct Redis access: rate-limit keys and the outbox | Only what no screen or endpoint offers |
| `e2e/support/api.ts` | Creates a verified business with a service, a person and hours through the API | Journey 1 tests that setup through the screens; the others only need it |
| `e2e/support/dates.ts` | The expected dates and times, worked out separately from the app's own code | A bug in `datetime.ts` must not hide itself |
| `e2e/guards.spec.ts` | Causes a CSP violation, a console error, an exception and a failed request, and checks each is reported | Otherwise a broken safety net would look like perfect code |

## Forms before React has loaded
The server's HTML shows a form before React has attached `onSubmit` to it. On a slow connection someone can submit in that moment, and then the browser sends the form by itself. Without a `method` that is a GET: `/login?email=...&password=...`, kept in the history and in server logs. Two defences:
- Every `<form>` has `method="post"` (ESLint refuses one without it), so fields travel in the body whatever submits the form.
- `Button type="submit"` is disabled until `useHydrated()` is true (`src/lib/use-hydrated.ts`). A disabled submit button also stops Enter from submitting.

`e2e/before-hydration.spec.ts` turns JavaScript off, fills in the login form, checks that neither the button nor Enter sends it, and then submits it natively to test the second defence alone. No value may appear in the address, the tab's history (read through Chrome's DevTools protocol) or any request's address. The booking details form is never in the server's HTML: it appears only after three choices that need React. So the test checks that no fields exist without JavaScript, and submits the real details form natively in a normal page.

## Why each journey exists
| Journey | What could break without any other test noticing |
| --- | --- |
| 1. Owner signs up, verifies, logs in, sets up settings, a service and a person with hours (`owner-setup`) | The path every customer of ours takes first. It crosses both origins, the queue, the worker and the link in the email, then proves the result can be booked |
| 2. A customer books on a phone, the owner sees it, the customer cancels with the manage link (`public-booking`) | The product's whole promise. The phone is set to Los Angeles, so a time shown in the device's zone is off by half a day and the test fails |
| 3. Two customers confirm the same slot (`public-booking`) | Both requests are held in the browsers until both have been sent, so they truly race and the database constraint decides. Exactly one booking exists; the other customer picks a new time without typing again |
| 4. A password reset ends the old session (`password-reset`) | The old page still holds an unexpired access token. The API must refuse it (`password_changed_at`), then refuse the refresh cookie, and the page must end up at login |
| 5. Business B opens business A's links (`isolation`) | Row-level security seen from the outside. A opens the same links first, so "not found" cannot just mean a wrong link. The test also searches every API response B received, because data can leak without being shown |
| 6. A user with two businesses switches (`isolation`) | The query cache is the risk: the first business's rows are in memory when the second one opens. Again both the page and the responses are searched |
| 7. An owner invites a colleague, who joins, is later removed, and creates their own business (`invite`) | Two people, two browsers, one email. The colleague must see their own booking and not the other one, get 403 from the API for owner actions, and be signed out by their next request after removal |
| 8. A customer books with an email address, opens the link in the email and cancels (`booking-emails`) | The only test that crosses database, publisher, queue, worker and web app at once. Without the publisher everything else still passes, and nobody gets an email |

## What fails a test besides its own checks
- **Any CSP violation**, through the browser's `securitypolicyviolation` event, and any uncaught exception. These can never be allowed.
- **Any console error.** Chromium writes one for every response of 400 or more, and some journeys cause those on purpose, so:
- **Any failed request the test did not declare** with `watch.expectFailure(method, path, status)`, matched exactly. There is no shared ignore list, not even for the `401` from `/auth/refresh` that every signed-out page load causes: each test says so itself. A declared failure that never happens also fails the test, so declarations cannot outlive their reason.
- **Serious or critical accessibility problems** (axe) on login, the dashboard, every step of the booking page and the manage page.

## What the first runs found
- **zod broke our CSP on every page.** zod 4 tries `new Function` once to see whether it may compile validators. The CSP blocked it and zod carried on, so nothing looked wrong, but the browser reported a violation each time. `src/lib/forms/zod.ts` turns the attempt off, and ESLint forbids importing `zod` directly.
- **Passwords could end up in the URL.** See "Forms before React has loaded". The tests' need to wait for hydration raised the question of what a person who does not wait would see.
- **A slot conflict moved the customer to another day.** They kept their details but landed on the first open day; now they stay on the day they chose.
- **The review step's list was invalid.** The Change buttons sat directly in the `<dl>` rows, where only `<dt>` and `<dd>` may be. They are now inside the `<dd>`.

## Decisions to remember
- **A second business comes from a real invitation.** Journey 6 used to insert a `memberships` row by hand. Since step 5 it invites the user and accepts through the emailed link, and the tests no longer connect to PostgreSQL at all.
- **No retries.** A test that passes on the second try is telling us something: a race in the app or in the test. A retry would hide it.
- **One test at a time.** All requests come from one address, so the tests share the per-IP counters (5 signups an hour), and each test clears `rl:*` before it starts. In parallel they would clear each other's counters. The limits themselves are the production ones.
- **The refresh cookie stays `Secure`** in the test environment. Chromium treats `http://localhost` as trustworthy and accepts it; Safari's engine does not, one reason to run only Chromium.
- **Bookings are made three days ahead**, for people who work every day of the week. That stays clear of the lead time (1 hour), the cancellation cutoff (24 hours) and weekends, so the tests pass at any hour of any day.
- **Every test makes its own businesses with random names**, so tests cannot see each other's data and can run in any order.
- **Tests wait for hydration** (`openPage`). The server's HTML shows buttons before React has attached to them.

## Check yourself
1. Why do the tests run on `next build` and not on the dev server?
2. What stops someone from switching on the test email provider in production, and why does it matter?
3. In journey 3, why are the two requests held back until both have been sent?
4. Journey 5 checks that A can open A's links before B tries them. What would the test prove without that?
5. A test fails with "Declared failure never happened: GET /bookings/... 404". What might have happened?

Answers: 1) The dev server differs where it matters: its CSP allows `eval`, React runs effects twice, and code is compiled on demand. The zod violation, for example, cannot appear in development. 2) `Settings` raises an error unless `ENVIRONMENT=test`, and both the API and the worker load it on import, so they do not start; the outbox keeps working password reset links that anyone with access to Redis could read. 3) Otherwise the first would usually finish before the second starts, and the second would be refused by the ordinary availability check. Overlapping requests test the exclusion constraint. 4) Little: a mistyped link also says "not found". 5) Either B can now read A's booking, a serious leak, or the page no longer asks for it. Both need a look, which is why it fails the test.

# How Phase 3b step 5 works (invitations and members)

## The idea in one paragraph
Until now a second person could join a business only through SQL. Now an owner or manager invites an email address with a role, and the worker sends a link that works once, for 7 days. The page behind the link asks a new person to choose a password, and someone with an account to log in as the invited address. Accepting creates the row in `memberships`, which is all that access has ever been. Removing someone deletes that row, and the existing checks do the rest at once.

## Who may do what
| Action | Owner | Manager | Staff |
| --- | --- | --- | --- |
| See members and invitations | yes | yes | no |
| Invite, resend, revoke | for managers and staff | for staff | no |
| Change a role | yes, not their own | no | no |
| Remove a member | anyone but themselves | staff | no |
| Leave | yes, unless the last owner | yes | yes |

Nobody can invite an owner: the API, the service and a CHECK in the table each refuse it. An owner can make an existing member an owner, with their own password.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `alembic/versions/0013_invitations.py` | The table, its policies, two `auth_lookup` functions, three `member.*` outbox events | A partial unique index allows one pending invitation per address and business, even if two people invite at once. `app_user` cannot read `token_hash` |
| `app/team/service.py` | Every rule about members and invitations | One place to read them; the routes stay thin |
| `app/team/routes.py`, `schemas.py`, `errors.py`, `limits.py` | Endpoints, bodies, error codes, limits | The errors are `BookingError`s, so `main.py` already turns them into JSON with a `code` |
| `app/auth/login.py` | `check_password`: the password check with every login limit and lockout | Taken out of the login route, so that accepting an invitation and making an owner are not two extra places to guess passwords |
| `app/names.py` | What a business may be called, and `safe_business_name` for names stored before the rule | See "Business names" |
| `app/email/templates/invitation.*`, `jobs.py`, `worker.py` | The email. Its log row goes to `notification_log` | `auth_email_log` belongs to a user, and an invited person may not be one yet |
| `dashboard/team/members-section.tsx`, `invite-dialog.tsx` | Members, invitations, roles, leaving | Buttons follow the table above; the API checks again |
| `dashboard/team/staff-name-form.tsx` | Name and login of a team member | The picker offers members not linked to anyone else |
| `(auth)/accept-invite/` | The page the email links to | Four situations, one page: see below |
| `lib/session/controller.ts` | `acceptInvitationWithPassword`, `leaveBusiness` | Only the controller may start or end a session, so the cache is always cleared with it |

## How the main flows work
**Inviting.** `POST /invitations` runs one transaction. It re-reads the inviter's role and verified email under a lock, refuses existing members (409) and a second open invitation (409), counts the limits, stores the SHA-256 of a new token, and writes `member.invited`. After the commit the email job is queued. The answer and the email are the same whether or not the address has an account.

**Accepting.** The token is in the URL fragment, so it never reaches a server log. The page reads it, removes it from the address and calls `lookup`, which uses nothing up. Then:
- *No account:* choose a password. Account, verified email and membership are created in one transaction. The person then logs in.
- *Account, not logged in:* the password of the invited address. The server checks it, joins and starts the session in one request.
- *Logged in as the invited address:* one button.
- *Logged in as someone else:* refused, with a button to log out.

`auth_consume_invitation` is one `UPDATE ... WHERE status = 'pending' AND expires_at > now() RETURNING ...`. Two requests at once queue on the row, and the second finds it already accepted. Everything after it is in the same transaction, so any refusal rolls back and the link still works.

**Removing.** Deleting the membership deletes that business's refresh tokens and unlinks the staff member through foreign keys; bookings stay. `current_user` looks the membership up on every request, so an access token with minutes left gets a 401. The page then tries to refresh, fails, clears its cache and shows the login page. That code existed already; the tests now prove it for this case.

## The hard part: roles that change while you act on them
Two owners demote each other in the same second. Each request checks "is there another owner?", each sees one, and the business ends with none. Or a manager removes a staff member whom an owner has just made a manager.

So `_lock_roles` first locks the memberships of all owners, the actor and the target, always in the same order (no deadlock), and only then decides. The second request waits, and PostgreSQL gives it the rows as the first one left them. Both roles are therefore the current ones, not those from the start of the request. The tests hold a lock, wait until the request is really waiting in `pg_stat_activity`, change the role, and check the refusal.

## Business names
Anyone can sign up, choose a business name, and have us email it to any address. "Your account is locked, visit evil.com" would be a phishing email sent by us. So `BusinessName` refuses links, anything that looks like a domain, `@`, line breaks and invisible characters, with at most 80 characters. Nothing edits the name today; a test fails if an endpoint starts accepting one without this type. Names stored earlier may still be bad, so the email and the accept page show them through `safe_business_name`, which breaks up anything a mail client could turn into a link. The subject never contains the name.

## Decisions to remember
- **Accepting with a password is one step.** Someone removed from their only business gets no session from logging in (only the offer to create a business, step 6), so "log in first, then accept" would not work for them.
- **Refresh tokens are deleted on removal, not marked revoked.** Presenting a revoked token looks like a stolen one and ends that person's sessions in every business. A deleted one is simply unknown.
- **Removing or demoting someone revokes the open invitations they may no longer send.** Otherwise a manager about to be removed could invite their own second address. Whoever resends an invitation becomes its sender.
- **An invitation never changes an existing role.** The insert is `ON CONFLICT DO NOTHING`, and then the answer is 409.
- **Making an owner asks for the password** because a new owner can remove you: an unattended open session must not be enough. A wrong password here is 403, not 401. The web app answers a 401 by refreshing and sending again, which would count one mistake twice.
- **Limits:** 20 invitation emails a day per business, 3 resends per invitation, and 5 a day per address across all businesses. The last one is there because signup is open: one person could use many businesses to flood one address. Like all our limits they let requests through if Redis is down, and log an error.

## Known limits
- After a role change, a page that is already open keeps its old buttons until it is reloaded. The API applies the new role at once.
- Accepted, revoked and expired invitations keep the email address for 30 days; then the daily cleanup deletes them (Phase 4a).
- "Expired" is worked out when an invitation is read; the stored status follows when the row is next written.

## Check yourself
1. Why does the server not simply say "log in first, then open the link"?
2. Two owners press "make staff" on each other at the same moment. What happens in the database?
3. Why does the lookup not use up the invitation, although the token has been shown to the server?
4. An owner removes a manager who has invited three people. What happens to those invitations?
5. Why is the business name not in the subject line?

Answers: 1) A person with no business left gets no session from logging in, so they could not accept. 2) Both requests lock the owner rows in the same order. One waits; when it continues, it reads its own role as staff and is refused with 403. One owner remains. 3) Mail scanners and link previews open links, and people come back later. Only a POST with a password or a session accepts. 4) The pending ones are revoked: their links stop working. Accepted ones are members and stay. 5) The subject is what people see first, and the name is free text from someone we do not know.

# How Phase 3b step 6 works (a new business with an existing account)

## The idea in one paragraph
Until now a business could only be created together with a new account. Someone removed from their only business had the right password and nowhere to go, and an owner could not open a second business. Now a login that finds no business offers to create one, and the account menu always has "Create a business". Both use one endpoint, which creates the business exactly as signup does and moves the session into it. There is no migration and no new `SECURITY DEFINER` function: everything it needs was already allowed.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `app/auth/service.py` | `create_business`: the rules, in one transaction. `_insert_business`: the tenant and its owner | Signup calls `_insert_business` too, so there is one way a business comes into being |
| `app/auth/deps.py` | `business_creator`: who may call the endpoint. `selection_user`: checks a selection token | `/auth/select-tenant` uses `selection_user` too, so the password-change check cannot differ |
| `app/auth/routes.py`, `schemas.py` | Login answers `no_business`; `POST /auth/businesses` | |
| `app/auth/errors.py`, `limits.py` | `email_not_verified`, `business_name_taken`; 3 businesses a day per person | |
| `(auth)/create-business/` | The page, for both ways in | Same form; only the words around it differ |
| `lib/session/controller.ts` | The `no-business` state and `createBusiness` | Only the controller starts sessions, so the cache is always cleared and the other tabs told |
| `lib/api/client.ts` | A request with its own `Authorization` header is sent once, as it is | See "Decisions" |

## How it flows
1. **Login, no business.** The password is checked as always, so a wrong one still gets the same 401 as an unknown address. Then, instead of a session, the answer is `no_business` with a selection token: signed, 5 minutes, no refresh cookie. `current_user` refuses that token, so it opens no data. The page keeps it in memory only.
2. **`POST /auth/businesses {name}`.** The bearer token is an access token or that selection token. Either is refused if the password has changed since it was issued.
3. **One transaction.** Lock the user's own row; refuse an unverified email; refuse a name they already own; count the daily limit; insert the tenant and the owner membership.
4. **A new session.** The refresh cookie sent along is revoked and a new one is set, as when switching business. The web app clears its cache, tells the other tabs and opens Today.
5. **Setup.** A new business starts with timezone UTC and no country, whether it comes from signup or from here. Today's setup list starts with "Check your timezone and country" and keeps that step open until both are set. We do not guess them: a wrong guess would hide the step and shift every booking.

## The hard part: the same request twice
A double click, or two tabs, sends "Ben's Barbers" twice. Each request looks for the name, finds nothing, and creates it. A unique index cannot help: two different owners may use the same name, and an index on `tenants` does not know who owns what.

So `create_business` first locks the user's own row (`SELECT ... FOR NO KEY UPDATE`). The second request waits there. When it continues, its next statement sees what the first one committed, and it answers 409. Only requests of the same person wait for each other. The test holds the row, waits until both requests are really waiting in `pg_stat_activity`, lets go, and expects one 201 and one 409.

**The lost answer.** On a bad connection the business can be created while the answer never arrives. The person tries again and gets 409. "You already own this" makes no sense to someone who was just told they have no business. So in that state the page says the business may already have been created and links to the login page, which now opens it.

## Decisions to remember
- **The selection token travels in the `Authorization` header, and such a request never triggers a refresh.** Normally a 401 makes the web app refresh and send again. With an expired selection token, the refresh cookie in this browser may belong to someone else, and the page would continue as them.
- **"Taken" means by you, as owner.** Names are not unique across the platform, and saying "someone else uses this name" would reveal who our customers are. Working as staff in "Asha Salon" does not stop you from owning another one.
- **Names are compared in Python with `casefold()`,** because the result of SQL `lower()` for letters like É depends on the database's locale.
- **3 a day,** because every business brings its own 20 invitation emails a day. It is counted last, so refused tries cost nothing.
- **The email must be verified,** although signup allows an unverified login. At signup there is one business per address; here one unverified address could own many.

## Known limits
- Someone with no business and an unverified email cannot ask for a new verification email, because that needs a session. Resetting the password confirms the address too, and the page says so.
- The selection token is not used up by creating a business. For its 5 minutes it could create another, within the daily limit.
- Businesses cannot be renamed or deleted yet.

## Check yourself
1. Why is `no_business` not a security leak, although it says something about the account?
2. Two tabs create "Ben's Barbers" at the same moment. Where does the second request wait, and what does it see then?
3. Why must an expired selection token not lead to a refresh?
4. Why does a 409 say different things to someone with no business and to someone signed in?
5. Why do we not set the timezone of a new business to Asia/Kolkata?

Answers: 1) It comes only after the right password; a wrong one gets the same 401 as an unknown address. 2) At the lock on the person's own row in `users`. When the first commits, the second reads the list of businesses again, finds the name and answers 409. 3) The refresh cookie in the browser may be another person's: the business would be created in their account. 4) Someone with no business owned nothing when they logged in, so the name can only come from an earlier try whose answer was lost. Someone signed in simply chose a name they already use. 5) It would be wrong for some, and the setup step that asks would look done, so nobody would notice until bookings show the wrong hours.

# How Phase 4a works (outbox publisher and booking emails)

## The idea in one paragraph
Since Phase 3a every booking change writes an event in its own transaction. Now something reads them. A **publisher** process takes each event to its **targets**: the customer's email and the owners' email today, n8n next. "Taking it" means putting a job in the email worker's queue. The worker looks at the booking again, decides whether the email is still right, makes the manage link and sends. Every step can crash, or run twice, without losing an email or sending two.

## The path of one confirmation
```
POST /public/{slug}/bookings
  one transaction: booking + outbox_events row + outbox_deliveries rows (email.customer, email.owners)
publisher
  outbox_claim()             "mine for 60 seconds", committed
  LPUSH queue:email          job id = delivery id, payload = ids only
  outbox_mark_delivered()
email worker
  one transaction: check booking, address, limit; store the link's hash; log "sending" + first_attempt_at
  provider.send()            idempotency key = job id
  email:done:<id>, log "sent", count towards the limit
```

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `alembic/versions/0014_outbox_deliveries.py` | `outbox_deliveries`, the publisher's and cleanup's functions, `bookings.contact_email` and `email_customer`, `tenants.owner_booking_emails`, `notification_log.first_attempt_at` | State per event **and** target. Drops `published_at`, which could only describe a whole event |
| `infra/postgres/roles.sql` | Roles `outbox_relay` and `maintenance` | One may deliver, the other may delete; neither can do both, log in or read personal data |
| `app/booking/outbox.py` | `targets_for`: who hears about an event | Written in the booking's transaction, so an event and its deliveries exist together |
| `app/publisher/publisher.py` | Claim, deliver, retry, give up | Knows nothing about emails |
| `app/publisher/targets.py` | What each target means | Phase 4b-1 added the automatic emails as one more function here |
| `app/publisher/cleanup.py` | The daily cleanup | See "Retention" |
| `app/booking/emails.py` | Every rule about a booking email, and its text | One place that answers "why did they (not) get it?" |
| `app/email/worker.py` | The new job kind `booking_email` | Sending, retrying and logging are shared with all other emails |
| `app/names.py` | `safe_name` for any name | A service or a customer can be called "evil.com" too |
| `dashboard/bookings/new/confirmation-email.tsx` | Shows where the confirmation goes; change it or switch it off | Staff see the address before they press Book |
| `components/dashboard/email-notice.tsx` | "Your customers get no emails yet" | Otherwise an owner would never know |

## Two publishers, and a crash
`outbox_claim` selects due rows `FOR UPDATE SKIP LOCKED`: a second publisher passes over rows the first is taking, instead of waiting for them. Claiming moves `next_attempt_at` 60 seconds ahead. If the publisher dies, nobody has to notice: a minute later the row is simply due again.

A slow publisher could come back after its minute and overwrite what the next one did. So each claim gets a new `claim_token`, and marking with an old one changes nothing.

The attempt is counted at the claim, not at the failure. An event that kills the process every time would otherwise come back for ever. After 10 attempts (about 4 hours) a delivery is `dead`: an ERROR in the log, and a row to find.

**Old events** have no delivery rows. There is nothing to claim, so they can never be sent. No date to compare, no flag to forget.

## At most one email
A crash after the provider accepted an email, but before we wrote that down, leads to a second attempt. Three things keep it from becoming a second email:
1. **The same key.** The job id goes along as idempotency key, and the provider ignores a key it has seen.
2. **The same body.** Resend refuses a known key with a *different* body. A random manage token would change the body, so the token is computed from the job id and `JWT_SECRET` (HMAC). It is as hard to guess as a random one, and again only its hash is stored.
3. **A time limit.** Resend forgets keys after 24 hours. So `first_attempt_at` is committed *before* the provider is called, and 23 hours later we stop trying. An email that was never attempted has no such limit: after a long outage it still goes out, if the booking is upcoming.

If a name was changed between two attempts, the body differs after all and Resend answers 409. We count that as sent. Its documentation does not say whether a *failed* first request also holds the key, so in a rare case nobody gets that email. We prefer none to two.

## Who gets an email
| Booking made | Customer's email goes to |
| --- | --- |
| On the public page | the address typed there; none typed, no email |
| By staff | the address given for this booking, else the one on file; nothing if staff switched it off |

A public booking attaches to whoever has that phone number, without proof. If it used the stored address, a stranger could make us write to someone, and might learn that we have their address. So the page never uses it, never mentions it, and answers the same either way.

**No customer emails before an owner has confirmed their address.** Signup is open, and an unconfirmed account must not send mail to others through us. The public page gets only yes or no (`emails_customers`).

**Owners** with a confirmed address hear about online bookings, and about cancellations of those or by a customer, unless the business switches it off. Whoever cancels a booking themselves is not told about it.

Before every attempt the worker asks again: is the booking still in the status this email claims, still in the future, is this person still an owner? A customer who cancels at once gets only the cancellation.

## Abuse
Anyone can type anyone's address into a public form.
- **10 customer emails a day per mailbox**, over all businesses. `+tags` and Gmail's dots are ignored, or one mailbox would have endless addresses. Only sent emails count.
- **A cancellation by the business is always sent.** Otherwise a stranger could use up someone's limit, and that person would travel to an appointment that no longer exists.
- **The text gives a stranger no voice:** no customer name, note or reason in the customer's email. Other names lose anything that could become a link. Subjects are fixed.

## Retention
| Data | Deleted | Why then |
| --- | --- | --- |
| `idempotency_keys` | on expiry, 24 hours after creation | Nothing reads them later |
| `booking_links` | 7 days after use or expiry | Long enough to answer "my link does not work" |
| `invitations` | 30 days after they were accepted, revoked or expired | They hold an email address |
| `notification_log` | after 90 days | Also addresses; answers "did they get it?" for a season |
| `outbox_events` and deliveries | after 30 days; 90 if one is dead; never while one is pending | Dead ones need time to be looked at |

The periods are inside the database functions. The app can say "clean up now", but even a compromised app cannot say "delete everything newer than yesterday".

## Decisions to remember
- **"Delivered" means the email queue has it.** Whether the email was sent is in `notification_log`, whose `job_id` is the delivery's id (for owners, derived from it).
- **The queue holds ids only.** Addresses and links are looked up at the last moment, so a job waiting in Redis has nothing personal in it.
- **Each owner is a job of their own,** so one bad address does not repeat the other owners' emails.
- **`JWT_SECRET` also protects emailed manage links.** Changing it does not break links already sent (their hashes are stored), but an email retried across the change gets a different body.

## Known limits
- A cancellation in the instant between the last check and the send cannot be caught. The customer then gets a confirmation and, seconds later, the cancellation.
- Business cancellations ignore the limit, so someone with a confirmed account could book and cancel in their own dashboard to send mail to one address. Every booking needs a free slot, and all of it is in `notification_log`. A limit per business would close this.
- Bounces and spam complaints are not handled yet (design.md asks for it before launch).
- Nothing retries a dead delivery by itself, and there is no screen for them yet: see SETUP.md 9i for the query.

## Check yourself
1. The publisher dies after putting the job in Redis but before marking it delivered. What happens, and why is there only one email?
2. Why is the manage token in an email computed instead of random?
3. Why does the 23-hour clock start at the first attempt and not at the event?
4. A customer books without an email, but with a phone number on file. Why do we not use the address we have?
5. Why can the cleanup's retention period not be a parameter?

Answers: 1) After a minute the delivery is due again and a second job with the same id is queued. The worker finds that id done and skips it. 2) A retry must send exactly the same body, or the provider refuses the key. 3) Only an attempt can have reached the provider; without one, there is no first email to duplicate. 4) Nobody has shown that the phone number is theirs, so we would be mailing a stranger's address on someone's word. 5) Whoever controls the app could then delete live data in every business.

# How Phase 4b-1 works (the automation backend)

## The idea in one paragraph
Phase 4a sends an email when a booking *changes*. A reminder or a review request is due at a *time*, so something has to keep looking at the clock. That is n8n (4b-2, next chapter). It knows only two calls: "what is due?" and "please send this one". Whether an email may go out, to whom, and what it says is decided here, every time. If n8n asks twice, too early, or for nonsense, nobody gets a wrong email.

## The path of one reminder
```
n8n (or you, SETUP.md 9j)
  GET  /internal/automation/due/reminder     ids only, from every business
  POST /internal/automation/messages         one item, sent back as it came
internal API, one transaction
  lock the booking; an answer stored already? return it
  check every rule (rules.py)
  automated_messages row + outbox event
publisher (4a)       puts a job with ids only in the email queue
email worker (4a)    locks the booking, checks every rule AGAIN, commits attempted_at, sends
```

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `alembic/versions/0015_automation.py` | The new tables and settings, the due lists, `follow_up_due_at` and `follow_up_allowed_at` | The due lists and the rules share the time functions, so they cannot disagree about "9 in the morning" |
| `infra/postgres/roles.sql` | Role `automation` | Looks across all businesses, but can read only ids, times, statuses and switches |
| `app/internal_main.py` | The internal API, a program of its own on port 8001 | The public API does not contain these addresses, so a proxy mistake cannot expose them |
| `app/automation/routes.py` | The two calls | Thin; logs every call with ids only |
| `app/automation/credential.py` | Checks the credential; the command that makes one | n8n is not a user, so it gets no user's token |
| `app/automation/rules.py` | Every rule, and the reason codes | One place that answers "why did they (not) get it?" |
| `app/automation/service.py` | Answers one request, once | See "One answer per message" |
| `app/automation/emails.py` | What the worker does before each attempt; the previews | Shares recipient, limits and manage link with `booking/emails.py` |
| `app/automation/unsubscribe.py`, `unsubscribe_routes.py` | The signed token, the page's calls, one-click | See "Unsubscribing" |
| `app/access_log.py` | Blanks `?t=` in uvicorn's log | The one token that has to be in a URL |
| `settings/email-preview.tsx`, `settings-screen.tsx` | "Automatic emails" with previews | Owners see what goes out in their name |
| `src/app/unsubscribe/` | The public page | No session code, like the booking pages |

## When each email goes out
| Email | When | Not sent if |
| --- | --- | --- |
| Reminder | 24 hours before | booked less than 24 hours ahead; less than 2 hours left |
| Review request | 2 hours after the visit was **marked** completed | no review link; this customer was asked in the last 90 days |
| Missed visit | 9 in the morning after it was **marked** a no-show | the customer has an upcoming booking |
| Daily summary | 8 in the morning, at the latest before 12 | both numbers are 0 |

All times are the business's. The two follow-ups never go out between 21:00 and 09:00, and only for visits that ended in the last 7 days and were marked after the switch was turned on. So turning it on never sends a pile of old emails.

They count from the *mark*, not from the visit, so there is always time to correct a wrong mark.

**Everyone is asked for a review alike.** The 90 days are the only selection. Asking only happy customers is misleading, and review sites forbid it.

## One answer per message
A unique constraint allows one `automated_messages` row per booking and kind, and one per business and day for summaries. The first request writes it; every later one reads it. Twenty at once queue up at the booking's row lock, and all get the same answer.

Some refusals can never change: no address, unsubscribed, booked too late. These are **final** and stored too, or n8n would ask about every phone-only booking at every poll. Others describe the moment (`too_early`, `quiet_hours`, a switch): nothing is stored, and the next request is judged afresh.

## Two things at the same moment
- **Two visits of one customer**, both completed: each request locks a different booking, so both could see "not asked yet". That is why a review request also locks the *customer*. The second one waits, then finds the first.
- **Correcting an outcome while its email goes out.** Both lock the booking. If the correction is first, the worker sees `no_show` and drops the review request. If the worker is first, it commits `attempted_at` before sending, and the correction gets `follow_up_sent`. Nobody gets "How was your visit?" and "We missed you" for one visit.

## Checked twice
Between "accepted" and "sent", minutes or hours may pass: a retry, Redis down, a full queue. So the worker runs the same rules before every attempt. Unsubscribed meanwhile, or booked again? Dropped. Quiet hours by now? The job waits until 09:00, and that does not count as a failed attempt.

## The service credential
A random token; only its SHA-256 is stored, as with refresh tokens. The app cannot read that table: it may ask one function "is this hash valid?". It cannot make a credential either; the command does that as the database's owner. So whoever takes over the app still cannot give themselves a lasting key.

`rotate` lets the old one work for 24 more hours, so you can change it in n8n without a gap.

## Unsubscribing
The token says which business and which mailbox (as a hash), signed with `UNSUBSCRIBE_SECRET`. It works for ever, as such a link must, and can do nothing but stop these emails.

- **The link in the text** opens our page with the token after `#`. Opening it changes nothing, because mail scanners open every link. The button does it.
- **One-click** is the button Gmail shows next to the sender. The provider posts to exactly the address in the header, and nothing after a `#` is ever sent. So here the token has to be in the query, and we keep it out of the logs instead.
- **No limit per IP on one-click.** Gmail posts for millions of people from a few addresses. The limit is per token, counts completed ones only, and then answers 200 without doing the work again.

Reminders and confirmations carry no such link: they are about a booking the person made.

## Decisions to remember
- **n8n decides nothing.** The due list is a hint; `rules.py` is the judge.
- **`UNSUBSCRIBE_SECRET` is not `JWT_SECRET`.** You can change the second after an incident without breaking the links in every email already sent.
- **The review link is stored as a browser reads it.** `https://gооgle.com` with Cyrillic letters becomes `xn--ggle-55da.com`, and the preview names that website.
- **`review_requests_since` moves only when the switch really changes.** Saving other settings, or "on" when it is on already, must not forget the visits in between.

## Known limits
- The review link is any https address the owner enters. A dishonest owner could point it at a bad site. It needs a confirmed owner, and the email shows the whole address.
- One-click needs a DKIM signature that covers both headers. Check it on a real email before launch (SETUP.md, "Keeping the internal API internal").
- A message that was accepted and then dropped is not made again for that booking, even if the reason goes away.
- "One customer" means one customer record, so a person with two phone numbers can be asked twice.

## Check yourself
1. Why is a refusal like `no_email_address` stored, but `quiet_hours` not?
2. The booking's row is locked. Why does a review request lock the customer as well?
3. Why does the worker check all the rules again, minutes after the internal API did?
4. Why may the one-click address have its token in the query, when the manage link may not?
5. What would go wrong if the internal API were part of the public one, with the proxy blocking `/internal`?

Answers: 1) The first will not change, and asking again at every poll is wasted; the second is over in the morning. 2) Two bookings of one customer are two different rows, so locking bookings alone lets both pass the 90-day check. 3) A lot can change in between: the customer unsubscribes or books again, or it is night by now. 4) The standard makes the provider post to that exact address, and it can only stop some emails; a manage link can cancel a booking. 5) Nothing, until someone edits the proxy. Then every business's automation hangs on the credential alone.

# How Phase 4b-2 works (n8n as the clock)

## The idea in one paragraph
Phase 4b-1 can answer "what is due?" and "send this one", but it never starts by itself. n8n is the clock: every few minutes it asks, and sends back what it got. It decides nothing, so it can be wrong, late or run twice, and nobody gets a wrong email. What is left to worry about is a clock that stops, because then nothing fails; emails just stay away. Hence the two alarms.

## The path of one poll
```
Schedule (every 5 or 15 minutes)      one small workflow per kind
  -> "send due messages", with the kind
       GET  /due/<kind>?after=0000...   and on, until "next" is empty
       for each item:
         POST /messages                 200 (accepted or refused): next item
                                        timeout, 429, 5xx: wait 5 s, at most 3 tries
                                        401, or 5 in a row without an answer: stop
       any item failed? then the run ends as failed
  failed -> error workflow -> POST /alerts (ids only) -> email to the operator
```

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `docker-compose.yml` | n8n, pinned by version and digest; every setting visible; its networks | A new version is a decision, not an accident |
| `infra/n8n/workflows/*.json` | The six workflows, with fixed ids | They refer to each other, and the backend names them, by id |
| `infra/n8n/workflows.py` | What may be in those files; tidies an export | A secret or another address in a workflow never gets into Git |
| `infra/n8n/credential.ps1`, `import.ps1`, `export.ps1` | Token, workflows in, workflows out | The token never touches a screen or a disk |
| `infra/n8n/isolation.mjs` | Tries, from inside n8n, everything it must not reach | A network setting is a claim; this is a test |
| `infra/n8n/check/` | The real n8n with our workflows, against a throwaway backend | See "Testing something we did not write" |
| `alembic/versions/0016_automation_polls.py` | When each list was last read; alarms not yet sent | Also holds how long is too long |
| `app/automation/alarms.py` | Both alarms | One place for "whom do we tell, and how often?" |
| `app/automation/routes.py` | `POST /alerts`; records a complete poll | |

## Why every published port names an address
`ports: ["5432:5432"]` means "on every address of this computer", so anyone on the same Wi-Fi could log in to PostgreSQL with the password from this repository; Redis has none. `127.0.0.1` and `[::1]` are the computer talking to itself. Both are there because "localhost" can mean either, and Windows tries `::1` first. Containers do not need published ports: they reach each other over Docker's network. `backend/tests/test_compose_ports.py` reads every Compose file and fails if a port has no loopback address, whichever way it is written.

## Three small things that depended on where they ran
- **A booking from a phone on the Wi-Fi.** Browsers offer `crypto.randomUUID` only on https and `localhost`, so at `http://192.168.x.x` the page could not make its idempotency key. `frontend/src/lib/random-uuid.ts` then builds the same kind of UUID from `crypto.getRandomValues`, which exists everywhere. ESLint refuses `randomUUID` anywhere else in `src`.
- **Tests and your own settings.** `app/config.py` reads the file named in `SETTINGS_FILE`, normally `.env`. `tests/conftest.py` sets it to empty, which means no file; the programs that tests start inherit that.
- **Alembic's messages.** `alembic/env.py` switches on the logging from `alembic.ini` only when the `alembic` command runs it. A program that calls Alembic itself keeps its own logging.

## Why n8n has no way out
n8n can run almost anything its editor contains, and it holds a key that opens every business's automation. So it should reach one address only.

Not sharing a network with PostgreSQL is not enough. Docker Compose publishes PostgreSQL and Redis on your computer (on its loopback addresses only, so no other device can connect), and with Docker Desktop an ordinary container can reach your computer, and through it those ports. We tried: it could, also with loopback only. So n8n's networks are *internal* (no way out) and *isolated* (not even to the computer itself).

Such a network cannot publish a port either, and you need the editor. That is what `n8n-editor` is for: a small Caddy with one foot in n8n's network and one outside, which only forwards http://localhost:5678.

Behind that wall stand n8n's own limits: only the node types we use are loaded, its requests may go to one host name, and the credential is valid for that host only. Each would be enough on a good day.

## Two alarms, because each is blind somewhere
| What happened | A workflow failed | Nobody polls |
| --- | --- | --- |
| The internal API answers with errors | yes, at once | later |
| n8n is down | no | yes |
| The credential is wrong | no: the report gets a 401 too | yes |
| Database, Redis, publisher, worker or email provider down | no | no |

The last row needs something outside our own system. That is Phase 8.

**Off until the first poll.** A database where n8n never ran has no row to be late, so a new installation does not start with an alarm.

**Only a complete poll counts.** The time is recorded when the *last* page is answered. A list that always breaks on page two is not being read.

**20 minutes of grace.** After a restart of the whole server, the publisher is up before n8n has polled. So a publisher reports silence only once it has run for 20 minutes. The price: a publisher that restarts every few minutes never reports it. News that it is over needs no grace.

## One email per outage, even after a crash
The alarm has to be in the database ("we know") and in Redis (the email job). There is no transaction over both, so what if the publisher dies in between?

1. Write the alarm down, with its id and all its content, and commit.
2. Queue the job, with that id.
3. Mark the alarm as queued.

Dying after 1 or 2 means the next check, by any publisher, queues it again: same id, same words. The worker recognises the id. When it has sent a job it sets `email:done:<id>` in Redis, for 7 days, and skips a job whose marker exists. The id is also the provider's idempotency key, in case the worker dies between sending and setting the marker. Booking emails also have a row in a log table; an alarm belongs to no business and no user, so it has no such row.

Why is the content written down in step 1? Suppose the repeat worked out afresh which kinds are silent. A minute later there may be one more, and then it would be a different email about the same outage.

Several publishers take turns at the rows (`FOR UPDATE`). The second one waits, looks again, and finds the outage reported.

The hourly limit on the first alarm is simpler: one Redis script sets the limit and pushes the job in one step, so there is never one without the other.

## Overlapping runs
A slow run may still be going when the next one starts, and n8n's scheduler promises *at least* one run, not exactly one. A lock in n8n would be one more thing that can get stuck. We need none: both runs ask for the same message, and the unique row from Phase 4b-1 gives both the same answer.

## Reading the shared workflow
- **No Code node.** Counting tries and failures takes a few short expressions in the node "Outcome". Each looks at what the same node said one round earlier.
- **Our own retries.** n8n's "Retry on fail" repeats every error, also a 401 or a 404, which cannot get better.
- **`after=00000000-...` on the first page.** n8n's paging sends the parameter every time. Every id is greater than zero, so the zero id means "from the start".
- **After 3 items that failed for good, the rest get one try each.** Every item still gets its chance, but a bad day does not make a run last an hour.
- **5 requests in a row without an answer stop the run.** Then the internal API is gone, and asking for the other hundred is pointless. They are still due at the next poll.

## Testing something we did not write
A test with a pretend n8n would only test what we believe about n8n. So `infra/n8n/check/run.py` starts the pinned version with the committed files, and puts a *gate* between it and the real internal API. The gate counts requests and spoils some answers: a 503 once, an item that always fails, a slow list so that two runs overlap, no answer at all, a wrong credential. Then it looks at who got which email. Only the minutes between runs are changed to seconds, and the script makes sure that nothing else differs.

## Decisions to remember
- **The import publishes.** In n8n 3, importing a workflow takes it out of service, and called workflows must be published too.
- **The credential has a fixed id**, which `credential.ps1` gives it. One made by hand gets a random id, and the workflows would not find it.
- **Alerts carry ids only.** An error text from n8n can hold anything, so the endpoint has no field for one.
- **The encryption key stays out of the backup.** n8n writes it into its own data folder (`config`), so our backup leaves that file out.

## Known limits
- Neither alarm works when the parts they share are down (table above).
- A computer that slept looks like an n8n that was silent: one alarm, and one that it is over.
- Whoever controls n8n's editor can ask for any email that is due, in every business. They cannot invent one, or read a name or an address.
- History in n8n shows ids of businesses and bookings for 7 days.

## Check yourself
1. n8n shares no network with PostgreSQL. Why was that not enough?
2. The credential expired last night. Which alarm tells you, and why not the other?
3. The publisher queues the alarm email and is killed before it marks it. Why is there one email?
4. Two reminder runs overlap. What stops the second email?
5. Why does the workflow stop after 5 requests without an answer, but not after 5 answers of 500?

Answers: 1) PostgreSQL's port is published on the computer, and with Docker Desktop an ordinary container can reach it there, although other devices cannot. 2) "Nobody polls", after 30 to 60 minutes: the report of the failed run is refused with the same 401. 3) The next check queues the same id with the same content, and the worker finds the marker for that id. 4) The unique row per booking and kind: both runs get the same stored answer, and only the first one made an outbox event. 5) No answer means that nobody is there, for any item. A 500 is an answer, perhaps about this one item only, and the others deserve their try.

# How the product name works (Cadenor)

## The idea in one paragraph
Until December 2026 the product was called Hourloom. It is now Cadenor. The old name was typed by hand in 33 files, so this change does not only replace it: each app now has one constant, and a test fails when a name is typed by hand again.

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `backend/app/product.py` | `PRODUCT_NAME` for the API title, the default sender and the emails | One line to change |
| `backend/app/email/render.py` | Gives every template `$product_name` | A template holds no name, and nobody can forget to pass it |
| `frontend/src/lib/product.ts` | `PRODUCT_NAME` for titles, the wordmark and messages | The web app is built without the backend, so it needs its own |
| `backend/tests/test_product_name.py` | Searches the whole repository for the old name, checks that both constants are equal, and that no other code spells the name | It reads files only, so it is fast |
| `frontend/src/app/favicon.ico` | The mark at 16, 32 and 48 pixels | The tab still showed the Next.js icon |

## Why some names do not follow the product
An id that is stored somewhere must not change with a brand. These carried the old name and now have a neutral one:
- **The booking attempt** in sessionStorage (`booking-attempt.<slug>`). With a new key, a customer who reloads in the middle of a deploy loses the `Idempotency-Key`, which protects them from booking twice.
- **The `auth` BroadcastChannel.** Tabs with different channel names do not hear each other's logout.
- **The calendar `UID`** is the booking's id alone. With a new `UID`, a calendar adds a second entry instead of recognising the first.

The refresh cookie was always called `refresh_token`. The repository, the database, its roles, the Docker project and the n8n workflow ids also keep their names: people do not see them, and renaming them would mean moving data.

## Decisions to remember
- **Tests use `example.com`,** which is reserved for examples. `cadenor.in` appears only in the documentation, for production.
- **The next rename:** change both constants, then the documentation, and put the old name into the test.

## Check yourself
1. Why does the calendar `UID` not contain the product name?
2. Why are there two constants, and what keeps them equal?

Answers: 1) A calendar recognises an entry by its `UID`. If a rename changed it, adding the same booking again would make a second entry. 2) The two apps are built and deployed separately, and neither reads the other's code. `test_product_name.py` compares them.

# How Phase 5a works (WhatsApp: receive and answer)

## The idea in one paragraph
A business has a WhatsApp number. Meta posts every message to our webhook, and we post replies to Meta. This phase builds only that connection, with one fixed reply: the booking link. What makes it hard is that both directions are unreliable. Events come twice, late and in the wrong order, and a request to send can end without an answer. So every step can be repeated without harm, except sending, which is never repeated when nobody knows whether it worked.

## The path of one message
```
customer -> Meta -> POST /webhooks/whatsapp        (whatsapp_main.py, port 8002)
                      size, signature, store the raw body, 200
intake worker       whose number is this? -> that business's row-level security
  one transaction:    contact, customer link, conversation, message,
                      reply + outbox event (at most one in 12 hours)
publisher           job with ids only in queue:whatsapp
sender              checks everything again, commits "sending", calls Meta
Meta -> webhook ->  intake: accepted -> sent -> delivered -> read
```

## Files and what each one does
| File | What it does | Why |
| --- | --- | --- |
| `alembic/versions/0017_whatsapp.py` | The raw events, numbers, contacts, conversations and messages | The raw events have no business yet, so the app reaches them only through four functions |
| `infra/postgres/roles.sql` | Role `whatsapp_intake` | Knows raw events and whose a number is; no contact, no message |
| `app/whatsapp_main.py` | The webhook, a program of its own | The one port that the internet may reach has nothing else behind it |
| `app/whatsapp/events.py` | Stores, claims and finishes raw events | Also `describe`, which makes an error safe to log |
| `app/whatsapp/payloads.py` | Meta's JSON into three small types | Everything odd is left out here, so the rest need not think of it |
| `app/whatsapp/contacts.py` | Who is writing, and which customer that is | See "Who is it?" |
| `app/whatsapp/intake.py` | The worker that reads the events | Repeats are harmless; statuses only move forward |
| `app/whatsapp/replies.py` | The fixed reply | Phase 6 puts an agent in its place |
| `app/whatsapp/providers.py` | Meta, console and test | Says what is known after a failure: not sent, refused or unknown |
| `app/whatsapp/sender.py` | The worker that sends | |
| `app/queue_worker.py` | The queue loop, the lock, the retries | Moved out of the email worker, unchanged, because two workers need it now |
| `app/whatsapp/numbers.py` | The operator's command: which number is whose | The app itself cannot give a number away |
| `app/whatsapp/credentials.py` | The token for a number | One function, so that later each number can have its own |
| `app/whatsapp/simulate.py` | Plays Meta on your computer | Try everything without an account |
| `tests/fake_meta.py` | A Meta that can be slow, refuse, or hang up | With the payloads from Meta's own pages |

## Why every business has its own number
The first plan was one number for all, where a code in the first message chose the business. We dropped it. Meta's documents describe one account per business, which the business may share with a partner; nothing in its terms allows one number for many, and a provider (Vonage) writes that it is forbidden. It is also simpler: the number that received a message says whose it is, and no customer can end up at the wrong business.

## Checking that it is Meta
Anyone can post to a public address. Meta signs each body with a secret that only we and Meta know. Three details matter:
- **The raw bytes.** The same JSON written with other spaces has another signature, so we check before we parse.
- **Constant time.** `hmac.compare_digest` takes equally long however many characters are right. An ordinary `==` stops at the first difference, and that time could be measured.
- **Never more than 3 MB**, counted while reading. The length in the header may be a lie.

Then we store the body and answer. Anything but 200 makes Meta try again for up to 7 days, so if our database is down, the answer is 503 and nothing is lost.

## Who is it?
Meta names a person by an id, by a phone number, or both. Someone with a username may have no phone for us, and the id changes when they change their number. The rules:

1. **The id decides.** A known phone with another id is another person. Phone numbers are given to new owners.
2. **Only Meta joins two ids**, with a system message that holds the old one and the new one. The old contact stays and points to the new one, so a message that was still on its way finds the right person.
3. **A customer is linked only by a phone that Meta gave us.** A number in the text proves nothing: anyone could type yours.
4. **Was the phone ever somebody else's?** Then the customer is only a suggestion (`link_state = 'confirm'`), and staff decide, in the inbox of a later phase. That is what `whatsapp_contact_phones` is for. After Sheena changes her number, nobody has her old one. But it is still in her customer's record, and its next owner would become "Sheena", with her bookings.

## When nobody knows whether it was sent
We ask Meta to send, and the connection breaks. Did it go out? For email we ask again with the same key, and the provider recognises it. Meta documents no such key, so asking again could mean two messages.

Before each request we commit `sending`. After it:

| What happened | Then |
| --- | --- |
| No connection at all, or Meta says "too fast", "busy", "token" | Certainly not sent: try again later |
| Meta says no | `failed` |
| No answer, half an answer, or the sender died | `unknown`: never again |

How does `unknown` end? Our own message id travels along (`biz_opaque_callback_data`), and Meta puts it in every status about that message. So when "delivered" arrives, we recognise it, although we never learned Meta's id. If no status ever comes, the message stays `unknown`. We prefer a missing reply to a double one, and we never guess from the person or the time.

## Statuses only move forward
`queued < sending = unknown < accepted < sent < failed < delivered < read`

Events can overtake each other. A late `sent` after `read` changes nothing. `failed` stands above `sent`, because Meta says so, but below `delivered`: if it arrived, it did not fail.

## The reply, once
At most once per conversation in 12 hours, decided under a lock in the transaction that stores the message. Twenty messages at once get one reply. It also stops two machines from answering each other for ever, and it limits the cost: Meta charges for replies after the first 1,000 a month.

Meta allows such a reply only within 24 hours of the customer's last message. The sender checks that again at the last moment, along with everything else that may have changed.

## Nothing personal in the logs
Three places surprised us:
- **Meta's message ids** (`wamid...`) contain the customer's phone number, in base64. We log our own ids only.
- **Database errors** quote the row that did not fit. We log the type and the error code.
- **The setup request** has the verify token in its address. The access log hides it.

One test runs every path, the failures too, and searches all log lines for everything that must not be there.

## Decisions to remember
- **A message from before the number was assigned is ignored.** Otherwise a late one would land with the number's next business.
- **One business's contacts change one at a time** (a lock per business). That is slower in theory, and two workers can never create one person twice.
- **Raw events live 7 days, ignored ones 1 day.** They hold texts and phone numbers of people, in no business's care.
- **`tenants.whatsapp_phone_id` is not used.** `whatsapp_numbers` replaced it before it ever was.
- **`hide_input_in_errors`** in the settings: a missing setting used to be reported together with all the others, secrets included.

## Known limits
- It has run against a fake Meta only until someone follows SETUP.md 9m, part B.
- If Meta sends no user id for either person, a recycled phone number cannot be noticed.
- Two changes of number that arrive in the wrong order are not joined. The person then counts as new.
- Nobody can confirm a suggested customer yet, and there is no screen for conversations.
- Conversations are kept without a limit. The inbox phase decides how long.
- PostgreSQL's own log can quote a row when a statement fails. On a server, set `log_error_verbosity = terse` and `log_min_error_statement = panic`.

## Check yourself
1. Why is the signature checked before the JSON is parsed?
2. Sending timed out. Why not simply try again, as with email?
3. A new person writes from a phone number that is in a customer's record. When is that customer linked, and when only suggested?
4. `delivered` arrives for a message that is `unknown`. How do we know which message it is?
5. Why must a message id of Meta's not be in the log?

Answers: 1) It covers the exact bytes, and nobody but Meta should get our parser to work. 2) The first one may have arrived. Meta has no key that would recognise the second. 3) Linked if nobody else here ever had that phone and the customer is nobody else's; otherwise staff decide. 4) Our own id went along with it and comes back. 5) It contains the phone number, and base64 hides nothing.
