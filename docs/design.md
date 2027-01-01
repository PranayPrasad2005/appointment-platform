# Cadenor: System Design

Dec 7, 2026 · @Pranay Prasad

A multi-tenant web platform lets small businesses (clinics, salons, coaches) take bookings through a dashboard, WhatsApp chat and WhatsApp voice calls, with AI agents handling the conversation and n8n running the follow-up workflows.

## Product and scope

**Working product assumption:** an appointment and customer-engagement platform. Each business (a tenant) manages services, staff, availability and customers. Customers book, reschedule and cancel by chatting or calling on WhatsApp, or on a public booking page. This is an assumption to confirm; the architecture below holds for any booking-style domain.

**Required components**

- n8n automation
- WhatsApp integration (messaging)
- WhatsApp voice calling agent
- Automated email delivery and notifications
- Forgot-password and login recovery email
- AI agents and chatbots
- A professional, human-made-looking frontend
- A database that scales to many real users

**Non-goals for version 1:** native mobile or desktop apps, microservices, Kubernetes, multi-region deployment, custom model training, a marketplace of businesses.

## Key decisions

| Decision | Choice | Reason |
| --- | --- | --- |
| Platform | Responsive web app, installable as a PWA | WhatsApp is the mobile channel; one codebase covers desktop and phone |
| Backend | Python, FastAPI, modular monolith | Strongest existing skill; best AI ecosystem; avoids microservice overhead |
| Frontend | TypeScript, Next.js | New skill worth learning; strong for a polished public site and dashboard |
| Database | PostgreSQL with row-level tenant isolation | Relational integrity for bookings; pgvector for agent memory |
| Queue and cache | Redis with a worker pool | Retries, scheduling and rate limits without a heavy broker |
| Automation | Self-hosted n8n, internal only | Fast to build workflows; never the system of record |
| Messaging and calls | Official WhatsApp Business Platform (Cloud API) | Unofficial libraries risk number bans |
| Auth email | Sent by the backend, not by n8n | Login recovery must keep working if n8n is down |

## Architecture overview

A modular monolith (core API plus workers), a separate voice gateway, a private n8n instance, Redis and PostgreSQL, all behind one reverse proxy and the official WhatsApp Cloud API.

*Diagram: Every channel reaches one core API; PostgreSQL stays the source of truth (system architecture · 4 services, 2 data stores)*

Web traffic enters through Caddy; chat webhooks reach the core API and call audio reaches the voice gateway through Meta. Workers also call the email provider, Meta's send API and the model providers; the voice gateway calls the speech and model providers and reaches data only through the core API. n8n polls the internal API, a separate process of the core, with a scoped credential; it reaches nothing else, and nothing from the internet reaches it.

| Component | Responsibility | Owns |
| --- | --- | --- |
| Core API | Authentication, tenants, bookings, customers, webhook intake, agent tools, dashboard endpoints | Business rules and every write to PostgreSQL |
| Workers | Email and WhatsApp sending, agent turns, reminders, outbox publishing, retention cleanup, integrations that use a customer's own credentials (calendar sync), retries | Delivery and its logs |
| Voice gateway | Answering calls, WebRTC audio, speech-to-text, text-to-speech, barge-in | Call session state only |
| n8n | Scheduled workflows built by us, using only our own credentials | Workflow definitions, not business data |
| Redis | Job queue, cache, rate limits, idempotency keys | Temporary data |
| PostgreSQL | All durable data with tenant isolation, vector memory | Source of truth |
| Caddy | HTTPS, routing, request limits | Public edge |

## Tech stack

One backend language for the core and the AI work, one frontend language, and boring, proven infrastructure underneath. Complexity belongs in the design, not in the number of tools.

| Layer | Choice | Why | Trade-off |
| --- | --- | --- | --- |
| API | Python 3.12, FastAPI, Pydantic v2 | You know it; async; typed contracts; OpenAPI docs for free | Needs discipline for module boundaries |
| ORM and migrations | SQLAlchemy 2, Alembic | Explicit control of queries and tenant filters | More code than a lightweight ORM |
| Workers | ARQ or Celery on Redis | Retries, delays and scheduled jobs | Two processes to run and monitor |
| Database | PostgreSQL 16, pgvector, PgBouncer | Transactions, constraints, row-level security, vector search | Vertical scaling first; replicas later |
| Cache and queue | Redis | Rate limits, sessions, job queue, idempotency keys | Not durable enough to be a source of truth |
| Frontend | TypeScript, Next.js (App Router), Tailwind with your own design tokens | Server rendering for public booking pages; strong dashboard tooling | A new language to learn |
| Automation | n8n, self-hosted, behind the private network | Visual workflows for follow-ups and integrations | Licence forbids letting customers build or change workflows |
| Email | Resend, Postmark or SES via one provider interface | Deliverability, bounce handling, templates | Provider cost per message |
| Messaging and calls | WhatsApp Business Platform (Cloud API) | Official, supported, signed webhooks | Template approval, pricing, policy rules |
| LLM | Gemini or another provider behind one adapter | Swap models by cost and quality | Adapter must hide provider differences |
| Speech | Streaming speech-to-text and text-to-speech providers | Needed for the voice agent | Biggest latency and cost driver |
| Infrastructure | Docker Compose on a VPS, Caddy, GitHub Actions | Cheap, learnable, easy to move later | Single host until you outgrow it |
| Observability | Sentry, structured JSON logs, Prometheus and Grafana | Find production problems without guessing | Setup time |

**Why not PHP:** it can build this, but the AI, speech and async ecosystem is in Python, and you already built the Eventbrite and Apple clones in PHP. Learning TypeScript and production operations will teach you more.

**Why not microservices:** a modular monolith with a queue scales to thousands of tenants. Splitting too early adds network failures, distributed transactions and deployment overhead. Module boundaries stay clean so a service can be extracted later, most likely the voice gateway.

## Data model and multi-tenancy

Every business-owned row carries a `tenant_id`, and PostgreSQL row-level security enforces it, so a bug in application code cannot leak one business's customers to another.

**Tenant isolation**

- The API sets `app.tenant_id` on each database transaction from the authenticated user; RLS policies compare it to every row's `tenant_id`.
- The database role the app uses cannot bypass RLS. Migrations use a separate role.
- Every foreign key that crosses tables includes `tenant_id` in a composite key, so a booking cannot point at another tenant's customer.
- Tests try to read another tenant's data and must fail.

**Core tables**

| Table | Purpose | Key columns and rules |
| --- | --- | --- |
| tenants | One row per business | name, slug, timezone, plan (whatsapp\_phone\_id is unused, see whatsapp\_numbers) |
| whatsapp\_numbers | Which WhatsApp number is whose | tenant\_id (required), phone\_number\_id (one active row), assigned\_at, released\_at |
| whatsapp\_contacts, whatsapp\_contact\_phones | WhatsApp users as one business knows them, and every phone they had | user\_id, phone, customer\_id, link\_state (none, linked, confirm) |
| whatsapp\_events | Raw webhooks; no tenant yet, no access for the app | body, status; deleted after 7 days |
| users | Staff and owners | email (unique per tenant), password\_hash, role, email\_verified\_at |
| customers | A business's clients | tenant\_id, name, phone (E.164), email, consent flags |
| services | What can be booked | duration, price, buffer time, active |
| staff\_availability | Working hours and time off | staff\_id, weekday, start, end, exceptions |
| bookings | Appointments | start\_at, end\_at (UTC), status, source (web, chat, voice), exclusion constraint against overlap |
| conversations | One thread per customer and channel | channel (whatsapp, voice, email), state, assigned\_to, last\_message\_at |
| messages | Every inbound and outbound message | conversation\_id, direction, provider\_message\_id (unique), body, status |
| calls | Voice call records | provider\_call\_id (unique), duration, transcript\_ref, outcome |
| agent\_runs | One row per agent turn | model, tool calls, tokens, cost, latency |
| notification\_log | Every email and WhatsApp sent | type, channel, provider\_id, status, attempts |
| outbox\_events | What happened, written with the change itself | event\_type, payload, created\_at |
| outbox\_deliveries | One row per event and target | target, status (pending, delivered, dead), attempts, next\_attempt\_at, last\_error |
| idempotency\_keys | Duplicate-delivery protection | key (unique), result hash, expires\_at |
| audit\_log | Who changed what | actor, action, entity, before and after |

**Preventing double booking:** a PostgreSQL exclusion constraint on `(staff_id, tstzrange(start_at, end_at))` rejects overlapping bookings at the database level, so two simultaneous requests cannot both succeed. Store all times in UTC and convert with the tenant's timezone for display.

**Scaling path**

1. Indexes on `(tenant_id, created_at)` and on every foreign key; review slow queries with `EXPLAIN`.
2. PgBouncer in front of PostgreSQL so many API and worker processes share few connections.
3. Partition `messages`, `agent_runs` and `notification_log` by month once they grow large.
4. Read replica for dashboards and analytics.
5. Archive old messages to cheaper storage, keeping summaries in the database.
6. Tested backups with point-in-time recovery, restored on a schedule to prove they work.

## Authentication and email

The backend sends every authentication email itself, through a queue and a transactional provider, so login recovery works even when n8n is down.

**Sessions and tokens**

- Passwords hashed with Argon2id.
- Short-lived access token (about 15 minutes) and a rotating refresh token stored in an HttpOnly, Secure, SameSite cookie. Refresh tokens are stored hashed server-side so they can be revoked.
- Roles per tenant: owner, manager, staff. Authorization checks live in one dependency, not scattered across routes.
- Rate limits on login, signup and recovery per IP and per account; lockout with backoff after repeated failures.

**Password recovery flow**

1. User submits an email address. The response is always the same message, whether or not the account exists, so attackers cannot discover registered emails.
2. If the account exists, the backend creates a random token (at least 32 bytes), stores only its hash with a 30-minute expiry and single use, and enqueues an email job.
3. A worker sends the email through the provider with retries, and records the result in `notification_log`.
4. The link opens a reset page. Submitting a new password checks the token hash, expiry and unused state, updates the password, marks the token used and revokes all existing sessions.
5. A confirmation email tells the user the password changed, with a link to report it.

**Email infrastructure**

- Send from a dedicated subdomain with SPF, DKIM and DMARC configured.
- Separate streams for transactional mail (verification, recovery, booking confirmation) and notifications or marketing, so one cannot damage the other's reputation.
- Handle provider webhooks for bounces and complaints; stop sending to addresses that bounce.
- Templates are versioned in the repository, with plain-text alternatives and previews tested before release.
- Email verification on signup before a tenant can send customer notifications.

## Events, queue and n8n

PostgreSQL is the source of truth; n8n reacts to events the app publishes and calls back through authenticated endpoints. n8n never owns customer or booking data.

**Outbox pattern.** When a booking changes, the API writes the booking and an `outbox_events` row in the same database transaction. The same transaction writes one `outbox_deliveries` row per target. Publisher processes (any number) claim due deliveries, hand each to its target and record the result per target, so one failing target never repeats another. If the app crashes after the commit, the event is still delivered; if delivery fails, it retries with backoff and then stays as `dead`. Consumers must tolerate duplicates, so each delivery has a unique id.

**Delivery targets**

- Internal workers (email, WhatsApp send, agent tasks) through the Redis queue.
- Not n8n: it polls for the scheduled emails below. If a workflow ever has to react to an event, signed webhooks (HMAC signature and timestamp, rejected if older than a few minutes) would be a new target.

**What n8n does**

- Appointment reminders and no-show follow-ups on a schedule.
- Review requests after completed visits.
- Daily digest to the business owner.

**How n8n asks for an email (Phase 4b-1).** The internal API is a separate process that only the private network reaches. n8n reads a due list (ids only, across tenants) and sends each item back. The backend checks every rule, stores one answer per booking and kind, and sends through the outbox and the email worker, which checks the rules again. Refusals carry a reason code. Follow-ups respect quiet hours (21:00 to 09:00 in the tenant's timezone) and one-click unsubscribing (RFC 8058); review requests go to every customer alike, at most once in 90 days.

**How the polling runs (Phase 4b-2).** Four small workflows, one per kind: reminders every 5 minutes, the other three every 15. Each calls one shared workflow, which reads the whole due list and sends the items back one at a time.

- A refusal is a normal answer. Timeouts, 429 and 5xx are tried 3 times with a pause; an item that still fails does not stop the others, but the run ends as failed. A 401 stops the run at once, and so do 5 requests in a row without any answer. Whatever was not sent is still due at the next poll.
- Two runs at once are harmless: the stored answer per booking and kind decides, not n8n.
- CI checks what is in the workflow files, and runs them in the pinned n8n against the real internal API with injected faults (`infra/n8n/check`).

**Alarms to the operator** (`OPERATOR_EMAIL`), because emails that stay away are noticed by nobody:

| Alarm | Raised by | Limit | Blind when |
| --- | --- | --- | --- |
| A workflow failed | n8n's error workflow calls the internal API: ids only, no error text | One per workflow per hour | n8n is down, or its credential is refused |
| Nobody polls | The publisher, once a minute: no complete poll for 30 minutes (60 for the slower three) | One per outage, one on recovery; kinds found together share an email; none in a publisher's first 20 minutes | No publisher runs for 20 minutes at a stretch |

If the database, Redis, the publisher, the email worker or the email provider is down, neither arrives. That takes monitoring from outside (Phase 8).

**Integrations with a customer's own account run in our backend, not in n8n:** Google Calendar sync, spreadsheet export, CRM push. They need each business's own tokens for its own accounts.

- Those tokens belong in our database, encrypted and under the same row-level security as the rest of that business's data. n8n's credential store is shared: one instance, one key, no notion of our tenants.
- A calendar decides which slots are open, so it is part of the booking rules, which n8n must not own (below).
- Our workers already give retries, limits and logs per tenant.

**What n8n does not do:** authentication email, payment or booking decisions, or anything that must succeed for the product to work. If n8n is down, bookings, login and recovery still work; reminders catch up when it returns, because the due lists are computed from the bookings (a reminder until 2 hours before the start).

**Rules for n8n**

- Reaches the internal API and nothing else: not PostgreSQL, Redis, the public API, the host or the internet. Its Docker networks are internal and isolated, and n8n's own request filter allows one host name. A check from inside the container proves it.
- Nothing on the internet reaches n8n. The editor listens on the server's loopback, behind a small forwarder, and is used through an SSH tunnel.
- Loads only the node types our workflows use; no code, command, file or SSH nodes, no community nodes, no public API.
- Calls the API with a scoped service credential that cannot cross tenants without an explicit tenant id, and every call is logged.
- Workflows are exported as JSON and stored in the repository; changes go through review.
- The one credential lives in n8n's encrypted store, limited to the internal API's host. The encryption key is kept apart from the backups.
- Licence: the Community edition (Sustainable Use License) lets us run workflows **we** build behind our product. It does not let customers build or configure workflows through our product, in any interface. By n8n's [licence FAQ](https://docs.n8n.io/n8n-community-license/community-license/license-faq) (read 2026-12-25), the test is who controls the workflow logic, not whose credentials are used; so keeping customers' credentials out of n8n is our own security decision, not a licence duty. Ask license@n8n.io before any use the FAQ does not clearly cover.

**Reliability rules for all jobs**

- Every job is idempotent, keyed by event id.
- Retries with exponential backoff and a cap; exhausted jobs go to a dead-letter list visible in an admin screen.
- Scheduled work (reminders) is computed from booking times in the tenant's timezone, not from server time.

## WhatsApp messaging

The platform uses the official WhatsApp Business Platform (Cloud API). Unofficial libraries that automate a personal account risk permanent number bans and violate WhatsApp's terms.

**Inbound flow**

1. WhatsApp posts a webhook to a small app of its own (`whatsapp_main.py`), the only port that a tunnel or the proxy exposes for it.
2. It limits the size (3 MB), verifies the `X-Hub-Signature-256` header against the raw request body, stores the raw event and returns 200.
3. An intake worker claims the event. The receiving number (`phone_number_id`) decides the tenant; from there on row-level security applies. An event for an unknown number is ignored and deleted after a day, other raw events after 7 days.
4. It finds or creates the contact, links a customer if that is safe, and stores the message once per provider message id. Phase 5a answers with a fixed reply; later the message goes to the agent or to a human inbox.

**Who is writing.** Meta identifies a person by a business-scoped user id, a phone number, or both. The phone may be missing (usernames), and the id changes with the phone number. Contacts are tenant-scoped, because the id belongs to the portfolio of the business's number. A customer is linked only through a phone that Meta supplied. If that phone was ever seen under another user id, or the customer is linked to someone else, staff must confirm the link.

**Outbound flow**

- Messages go through a worker with rate limiting and retries, never directly from a request handler.
- Delivery and read receipts arrive as webhooks and update the `messages.status` column.
- Failed sends are retried only if the message was certainly not sent (no connection, rate limits, a rejected token), and only while the window is open. Permanent errors are recorded and surfaced.
- A timeout may mean that it was sent, and Meta documents no idempotency key. Such a message becomes `unknown` and is never sent again. Our own id goes along as `biz_opaque_callback_data`, so the status webhook settles it.
- A status never moves back: `sent < failed < delivered < read`.
- A rejected access token (error 190) sends the operator an email, at most once an hour per number.

**Platform rules that shape the design**

| Rule | Design consequence |
| --- | --- |
| Free-form replies are allowed only within 24 hours of the customer's last message | Track `window_expires_at` per conversation; outside it, send an approved template |
| Business-initiated messages need pre-approved templates | Template catalogue with versions and approval status in the database |
| Customers must opt in | Store consent with timestamp and source; honour STOP requests immediately |
| Pricing is per message category | Log the category of each send for cost reports |
| Quality rating affects sending limits | Monitor blocks and reports; throttle campaigns that hurt quality |

**One number per business.** Every WhatsApp number belongs to exactly one tenant (`whatsapp_numbers`, `tenant_id` required). Version 1 was planned with one platform-owned number for all businesses, told apart by a code in the first message. That was dropped on 2027-01-02, before it was built:

- Meta's documents describe the opposite. "A WhatsApp account or a Messaging account must belong to only one business portfolio", and a business shares its account with a partner ([WhatsApp accounts](https://developers.facebook.com/documentation/business-messaging/whatsapp/whatsapp-business-accounts)).
- We found nothing in Meta's terms that allows one number to serve many businesses. The [platform terms](https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform) forbid renting the platform to third parties (4.1c), and the [messaging policy](https://whatsappbusiness.com/policy/) forbids speaking in the voice of another business without permission.
- Vonage, a provider, states that numbers cannot be shared between businesses ("WhatsApp One WABA Policy Enforcement", January 2024).

**Connecting a number.** In Phase 5a the operator assigns a number with a command, and only Meta's test number is connected, with its token from the environment. Before launch, businesses connect their own number through WhatsApp Embedded Signup, which needs Meta app review and Tech Provider status. Each number then has its own token, encrypted, under row-level security (`app/whatsapp/credentials.py` is the place for it).

**Billing.** The account must be billed in INR. Since 2027-01-01 Meta does "no longer deliver the messages of non-INR Messaging accounts of eligible customers" in India. It also needs a payment method: without one, Meta stops delivering replies after the free ones.

**Prices** (Meta's [pricing page](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing) and the rate files linked there, read 2027-01-01; Meta may change them every quarter). Meta charges per delivered message. Since 2026-10-01 free-form replies ("service") are no longer free: each number has 1,000 a month, then each one costs.

| To a phone in India, per message | Service | Utility | Authentication | Marketing |
| --- | --- | --- | --- | --- |
| Account in INR | ₹0.115 | ₹0.115 | ₹0.115 | ₹0.8631 |
| Account in USD | $0.0012 | $0.0012 | $0.0012 | $0.0090 |

A number that sends 3,000 replies a month costs 2,000 x ₹0.115 = ₹230. An agent that answers in several short messages (Phase 6) pays for each of them.

## WhatsApp voice calling agent

Version 1 answers calls that customers place to the business's WhatsApp number; the agent listens, talks, books appointments through the same tools as the chat agent, and hands over to a human when needed. Outbound calls wait until the platform rules below are met.

**How a call works.** WhatsApp Cloud API calling uses HTTPS signalling and WebRTC media with the Opus audio codec, per Meta's [Cloud API Calling overview](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling). The app subscribes to the `calls` webhook field. The voice gateway receives the call event, answers it through the Graph API, and exchanges audio over WebRTC.

**Platform requirements and limits (as of Meta's page retrieved 2026-10-27; verify before building)**

| Item | What the page states | Design consequence |
| --- | --- | --- |
| Number type | Business number on Cloud API, not the WhatsApp Business app | Calling needs the Cloud API number from the messaging setup |
| Eligibility | Daily messaging limit of at least 2,000 unique recipients; calling enabled in call settings; `whatsapp_business_messaging` permission | A new number may not qualify at first; plan to raise limits through verified, quality messaging |
| Customer-initiated calls | Available wherever Cloud API is | Build these first |
| Business-initiated calls | Not available in the United States, Canada, Egypt, Vietnam, Nigeria; needs a call permission per business and customer pair; the page's limits are inconsistent | Do not depend on outbound calls in version 1; use template messages for reminders |
| Testing | Sandbox accounts are for Tech Partners only | Confirm your test path early; a separate test number may be needed |
| Video and screen sharing | Not available | Voice only |

**Where the voice gateway lives.** It is the one component that justifies its own process from the start: it holds long-lived WebRTC connections and real-time audio, which behave differently from request-and-response APIs. It runs as a separate service on the same host, scales by adding instances, and talks to the core API only for tools and logging, never to the database directly.

**Turn-taking pipeline.** Audio in goes through voice activity detection and streaming speech-to-text; the transcript goes to the language model, which can call tools; the reply streams into speech synthesis and back out as audio. If the caller starts speaking during the reply, playback stops at once (barge-in) and the new speech is processed.

**Two ways to build the pipeline**

| Approach | Strength | Weakness |
| --- | --- | --- |
| Separate speech-to-text, language model and text-to-speech stages, using an open framework such as Pipecat or LiveKit Agents | Full control of each stage, tool calling and logging; swap providers independently | More moving parts; latency adds up across stages |
| One speech-to-speech realtime model | Simpler and often more natural conversation | Less control over wording, harder to guard and audit, provider lock-in |

**Recommendation:** start with the staged pipeline on an open framework, because bookings need reliable tool calls, a transcript you can audit, and per-stage cost tracking. Measure end-to-end response delay on real calls from the first prototype; slow replies are the most common reason callers abandon voice agents.

**Voice-specific agent rules**

- Open the call by stating that the caller is speaking with an AI assistant for the business, and offer a human.
- Ask for consent before recording; store transcripts only as the tenant's policy and local law allow.
- Keep replies short and spoken-style; read back the date, time and service before confirming a booking.
- Confirm spellings and phone numbers by repeating them.
- Hand off to a human or take a message when speech recognition confidence is low twice in a row, or the caller asks.
- Limit call length and cost per call; end idle calls.

## AI agent design

One agent core serves chat, voice and the dashboard assistant; each channel adds only its own input and output handling. The model proposes actions, but the backend decides whether they are allowed.

**Tools the agent can call**

| Tool | Effect | Guard |
| --- | --- | --- |
| find\_availability | Read open slots for a service | Tenant scope from the session, never from the model |
| create\_booking | Create a booking | Customer confirms date, time and service first; database prevents overlaps |
| reschedule\_booking, cancel\_booking | Change an existing booking | Only bookings that belong to the verified customer |
| get\_business\_info | Hours, services, prices, policies | Read only |
| lookup\_customer\_bookings | Customer's own upcoming bookings | Matched by verified phone number |
| handoff\_to\_human | Flags the conversation and notifies staff | Always available |

**Guardrails**

- The tenant and customer ids come from the verified channel (webhook or authenticated session) and are injected into every tool call; the model never supplies them.
- Tool arguments are validated with schemas and business rules before running.
- Treat all customer text, and any retrieved document, as untrusted input. It cannot change the system prompt, widen tool access or reveal another customer's data.
- Actions that change data need an explicit customer confirmation turn.
- A maximum number of tool calls and tokens per turn and per conversation.
- Every turn is stored in `agent_runs` with prompt version, tool calls, latency and cost.

**Memory**

- Short-term: recent messages in the conversation.
- Long-term: a per-customer summary (preferences, usual service) and per-tenant knowledge (FAQs, policies) retrieved from pgvector, always filtered by `tenant_id`.

**Evaluation.** Keep a test set of realistic conversations (booking, rescheduling, unclear requests, hostile or injecting messages, other-customer probes). Run it on every prompt or model change and compare booking success, wrong-tool rate and handoff rate before release.

**Cost control.** Use a smaller model for routing and simple answers, a larger one only when needed; cache business info; set a daily spend ceiling per tenant that degrades to handoff rather than failing.

## Security and privacy

The platform stores customers' phone numbers, names, appointment details and conversation transcripts, so a leak harms people who never signed up; design for that from day one.

| Risk | Control |
| --- | --- |
| One tenant reading another's data | Row-level security, composite foreign keys, cross-tenant tests in CI |
| Forged webhooks (WhatsApp, email provider, n8n) | Verify signatures on the raw body, check timestamps, reject replays with idempotency keys |
| Account takeover | Argon2id, rate limits, rotating refresh tokens, session revocation on password change, optional two-factor for owners |
| Prompt injection through customer messages | Untrusted-input handling, server-injected identifiers, confirmation turns, tool allowlist |
| Leaked secrets | Environment variables or a secrets manager, never in the repository; secret scanning in CI; separate keys per environment |
| Injection and cross-site scripting | Parameterised queries only; escaped output; strict Content Security Policy |
| Cross-site request forgery | SameSite cookies and CSRF tokens on state-changing routes |
| Abusive traffic | Rate limits per IP, account and tenant; request size limits; bot protection on public forms |
| Data loss | Encrypted, tested backups; database access only from the private network |
| Supply-chain issues | Pinned dependencies, automated vulnerability alerts, minimal container images |

**Privacy**

- Collect only what bookings need. Store consent for messages and call recording with timestamp and source.
- Provide export and deletion of a customer's data on request, including transcripts and recordings.
- Define retention periods per data type and delete automatically after them.
- Mask phone numbers and email addresses in logs.
- Encrypt data in transit everywhere; encrypt the database volume and backups at rest.
- Before real customers use it, check the data-protection law that applies to your users (in India, the Digital Personal Data Protection Act) and have the terms and privacy policy reviewed by a qualified person; this document is engineering design, not legal advice.

## Scalability and reliability

"Scalable" here means three things: the API holds no state in memory, slow work moves to queues, and the database is the only component that needs careful scaling.

**What scales by adding copies**

- API instances: stateless, so any number can run behind the reverse proxy.
- Workers: add processes per queue (email, WhatsApp, agent) independently.
- Voice gateway instances: each handles a number of concurrent calls; add instances as call volume grows.

**What needs design**

- PostgreSQL: connection pooling, indexes, partitioning, read replica (see data model).
- Redis: a single instance first; persistence enabled for the queue; never the only copy of important data.
- External providers: every call has a timeout, retry with backoff and a circuit breaker, so a slow provider cannot exhaust workers.

**Failure behaviour**

| Failure | Expected behaviour |
| --- | --- |
| n8n down | Bookings, login and recovery continue; the operator gets an email after 30 to 60 minutes; reminders catch up from the due lists |
| Email provider down | Jobs retry; recovery emails delayed, not lost; alert after repeated failures |
| WhatsApp API errors | Retry what was certainly not sent; a timeout becomes `unknown` and is settled by the status webhook; surface permanent errors to staff |
| Language model slow or down | Fall back to a simpler reply and offer handoff; voice calls say so and take a message |
| Redis restart | Persisted queue resumes; in-flight jobs retry thanks to idempotency |
| Database failover | Application reconnects; writes retry; recovery tested on a schedule |

**Load testing.** Before launch, simulate many tenants and concurrent conversations and calls, find the first bottleneck, fix it and repeat. Record the results in the repository so improvements are measurable. Measure first; do not guess which part will break.

## Frontend and design system

The interface should look designed by a person with a point of view: a small set of deliberate choices applied consistently, not a stock component kit with default styling.

**Surfaces**

- Public marketing site and booking pages: server-rendered for speed and search.
- Business dashboard: calendar, bookings, customers, inbox (WhatsApp and call transcripts), services, settings, analytics.
- Admin console: tenants, dead-letter jobs, template approvals, cost reports.

**Design system**

| Element | Decision to make once, then reuse |
| --- | --- |
| Typography | One distinctive typeface pairing, a fixed type scale, comfortable line length |
| Colour | A restrained palette with one accent; light and dark themes from the same tokens |
| Spacing and layout | An 8-point scale, a grid, consistent page structure |
| Components | Buttons, inputs, tables, dialogs, calendar and inbox built once with every state: hover, focus, loading, empty, error |
| Motion | Short, purposeful transitions; respect reduced-motion settings |
| Voice | Plain, specific copy; real error messages that say what to do next |

**What makes it read as human-made:** custom illustration or photography instead of generic stock, real content in layouts, uneven but intentional composition, details in empty states and confirmation screens, and no repeated gradient-and-icon-card templates.

**Engineering requirements**

- Accessible: keyboard navigation, visible focus, sufficient contrast, labelled controls, tested with a screen reader.
- Responsive from phone width up; the dashboard is usable on a phone because owners will check bookings there.
- Installable as a PWA with an offline view of today's schedule.
- Calendar and inbox updates over server-sent events or WebSockets rather than manual refresh.
- Component documentation in Storybook, with visual regression tests on the core components.

## Deployment, observability and testing

**Environments:** local (Docker Compose), staging (production-like, WhatsApp test number, email sandbox), production. Staging and production never share secrets or databases.

**Deployment path**

1. Everything runs in containers: API, workers, voice gateway, frontend, PostgreSQL, Redis, n8n, reverse proxy.
2. GitHub Actions on each pull request runs linting, type checks, tests and a container build; merging to the main branch deploys to staging, and a manual approval promotes to production.
3. Database migrations run as a separate, reversible step before the new version starts; destructive changes are split across two releases.
4. Caddy terminates HTTPS with automatic certificates, routes public traffic, and keeps n8n and the databases off the internet.
5. Deployments are repeatable from scripts, and a rollback is one command.

**Observability**

- Structured JSON logs with a request id, tenant id and conversation id in every line.
- Sentry for exceptions in API, workers and frontend.
- Metrics: request latency and errors, queue depth and age, job failures, webhook failures, message delivery rate, agent latency and cost, call setup failures, call duration.
- Alerts on symptoms users feel (failed bookings, stuck queues, bounce spikes), not on every metric.
- A health endpoint per service and an external uptime check.

**Testing**

| Level | What it covers |
| --- | --- |
| Unit | Booking rules, availability, timezone handling, token logic |
| Integration | API with a real PostgreSQL; RLS cross-tenant tests; outbox delivery; webhook signature checks |
| Contract | Fake WhatsApp, email and n8n servers replaying recorded payloads |
| Agent evaluation | Conversation test set run on every prompt or model change |
| Voice | Recorded audio through the pipeline; response delay and barge-in checks |
| End to end | Playwright flows for signup, recovery, booking, dashboard |
| Load and failure | Concurrent users, killed services, slow providers |

## Roadmap and learning milestones

Build in eight phases, in order; a phase is finished when its gate passes, not when its screens exist. Phases are not scheduled here because your weekly hours are not known; add dates once you have measured the first phase.

*Diagram: Eight phases, with four gates that must pass before moving on (roadmap · 8 phases, 4 gates)*

Voice comes after the chat agent because it reuses the same tools and guardrails. Read left to right, then the second row.

| Phase | You build | You learn |
| --- | --- | --- |
| 1 Foundation | Repository, Docker Compose, schema, tenants, row-level security, CI | Migrations, containers, how tenant isolation fails and how to test it |
| 2 Auth and email | Signup, login, recovery, email queue, provider webhooks | Token design, hashing, queues and retries, deliverability |
| 3 Bookings | Services, availability, booking rules, dashboard calendar, public booking page | Constraints, timezones, TypeScript and Next.js |
| 4 Events and n8n | Outbox, publisher, internal API, reminder workflows, alarms | Event-driven design, idempotency, network isolation, dead man's switches |
| 5 WhatsApp chat | Webhook intake, sending, templates, consent, inbox | Third-party platform rules, rate limits, status tracking |
| 6 AI agent | Tool layer, guardrails, memory, evaluation set | Agent safety, prompt injection, measuring model quality |
| 7 Voice agent | Voice gateway, WebRTC audio, speech pipeline, handoff | Real-time systems, latency, consent and recording rules |
| 8 Launch | Load tests, security review, monitoring, backups, deployment | Production operations and incident response |

## Risks, costs and open questions

The biggest risks are outside your code: WhatsApp eligibility and policy, and the cost and delay of real-time voice.

| Risk | Why it matters | Mitigation |
| --- | --- | --- |
| WhatsApp numbers per business | Embedded Signup needs app review and Tech Provider status, which take time outside our control | Apply early; it is a gate for launch |
| WhatsApp calling eligibility | Calling needs a Cloud API number with a high enough messaging limit, which a new number may not have | Start the business verification and messaging quality work in phase 5; build voice last |
| Message template approval and quality rating | Rejected templates or low quality ratings limit sending | Write templates early, get explicit consent, monitor blocks |
| Voice response delay | Slow replies make callers hang up | Measure from the first prototype; keep replies short; choose providers by measured delay |
| Running costs of speech and model calls | Voice and long chats cost more per interaction than text | Per-call and per-tenant ceilings; cost recorded per agent turn |
| Agent mistakes | A wrong booking or a data leak harms a real customer | Confirmation turns, tool scoping, evaluation set, easy human handoff |
| n8n licence | The Community licence forbids letting customers build or configure workflows | Only we build workflows; read the FAQ again before launch, and ask n8n if unsure |
| Scope | Eight components is a large build for one developer | Gates, phase order, and a rule that nothing new starts until the gate passes |
| Privacy and legal duties | Phone numbers, transcripts and recordings are personal data | Consent records, retention limits, deletion on request, professional review before launch |

**Costs to estimate once the product is chosen:** a VPS or cloud host; domain; email provider; WhatsApp per-message and calling charges; speech-to-text and text-to-speech usage; language-model usage; monitoring. Get current prices from each provider before committing, since they change.

**Open questions**

- [ ] Is the appointment platform the product, or is there a different domain in mind?
- [ ] Which country are the first customers in? It decides WhatsApp pricing, calling availability and the applicable data-protection law.
- [ ] Can you complete Meta's business verification, app review and Tech Provider enrolment? Every business then connects its own number.
- [ ] How many hours a week can you put into this? It sets the phase dates.
- [ ] What monthly budget is available for hosting and provider usage?
- [ ] Which speech and language providers will you test first?

**Sources**

- Meta's pages on webhooks, messages, user ids, limits and prices, all under [WhatsApp Business Platform](https://developers.facebook.com/documentation/business-messaging/whatsapp/overview), read 2027-01-01. Adding `.md` to a page's address gives its plain text.
- [Cloud API Calling, Meta for Developers](https://developers.facebook.com/documentation/business-messaging/whatsapp/calling), a stored copy retrieved 2026-10-27. Check the live page for current limits before building.
