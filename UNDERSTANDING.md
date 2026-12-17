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

This section is being written as the steps land; step 9 adds the file guide and request flows.

## Decisions to remember
- **Rescheduling is cancel + create in one transaction.** Phase 3a has no "move booking" operation, and `app_user` cannot change a booking's times or staff (only its status and cancellation columns). When rescheduling is added, it cancels the old booking and creates the new one inside a single `tenant_session`, so either both happen or neither does. The no-overlap constraint checks the new slot, and the old slot is freed only if the new one is booked. The Phase 6 agent needs this: a customer asking to "move my 3 pm to Friday" must never end up with no booking or with two.
- **The manage page must not leak its token.** `manage_url` puts the token in the URL fragment (`#t=...`), which browsers never send to the server, and the page posts it in the request body. The Phase 3b manage page must also send `Referrer-Policy: no-referrer`, so the full URL never reaches another site.
- **Phase 4 adds a cleanup job** for expired `idempotency_keys` and for used or expired `booking_links`. Until then they only accumulate; nothing reads them after they expire.
- **Known limitation: a phone number is not proof of identity.** A public booking attaches to the existing customer with that phone number, without proof that the person booking owns it. Existing customer data is never returned or overwritten by the public API, which limits the harm. Phase 5 adds WhatsApp one-time-code verification.
