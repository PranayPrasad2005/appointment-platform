-- Runs as a superuser before migrations. The app connects as app_user, which
-- cannot bypass row-level security. Migrations run as the database owner.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_user') THEN
    CREATE ROLE app_user LOGIN PASSWORD 'app_password' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  -- Owns the pre-login lookup functions (migration 0002). Nobody can log in as
  -- it, it cannot bypass RLS, and app_user is not a member of it.
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'auth_lookup') THEN
    CREATE ROLE auth_lookup NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  -- Owns the public slug lookup (migration 0011). Separate from auth_lookup,
  -- so an unauthenticated public endpoint never runs as a role that can read
  -- password hashes. Same limits: no login, no RLS bypass, no members.
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'public_lookup') THEN
    CREATE ROLE public_lookup NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  -- Owns the outbox publisher's functions (migration 0014): reads which events
  -- are due in every business and records how delivery went, nothing else.
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'outbox_relay') THEN
    CREATE ROLE outbox_relay NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  -- Owns the daily cleanup functions (migration 0014): deletes rows past their
  -- retention period. Separate, so delivering events never includes deleting.
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'maintenance') THEN
    CREATE ROLE maintenance NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  -- Owns the automation functions (migration 0015): which reminders, follow-ups and
  -- summaries are due in every business, and whether a service credential is valid.
  -- Reads ids, times, statuses and switches; never a name or an address.
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'automation') THEN
    CREATE ROLE automation NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
  -- Owns the WhatsApp webhook's functions (migration 0017): raw events, which belong to no
  -- business yet, and the business behind a receiving number. Reads no contact or message.
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'whatsapp_intake') THEN
    CREATE ROLE whatsapp_intake NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
  END IF;
END $$;
