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
END $$;
