"""Global identity: users without tenant_id, memberships, auth tokens, pre-login functions

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    # auth_lookup is created by infra/postgres/roles.sql (superuser), like app_user.
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'auth_lookup') THEN
            RAISE EXCEPTION 'role auth_lookup is missing: run infra/postgres/roles.sql as a superuser first';
          END IF;
        END $$
        """
    )

    # The logged-in user, set per transaction next to app.tenant_id.
    op.execute(
        """
        CREATE FUNCTION app_current_user() RETURNS uuid
        LANGUAGE sql STABLE AS
        $$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$
        """
    )

    # No data exists yet, so the tenant-scoped users table is replaced outright.
    op.execute("DROP TABLE users")
    op.execute(
        """
        CREATE TABLE users (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            email text NOT NULL,
            password_hash text NOT NULL,
            email_verified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX users_email_lower ON users (lower(email))")

    op.execute(
        """
        CREATE TABLE memberships (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role text NOT NULL CHECK (role IN ('owner', 'manager', 'staff')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            UNIQUE (tenant_id, user_id)
        )
        """
    )
    op.execute("CREATE INDEX memberships_user ON memberships (user_id)")

    # Password reset and email verification tokens. Only the SHA-256 hex of the
    # token is stored. They belong to a user, not a tenant.
    op.execute(
        """
        CREATE TABLE auth_tokens (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            purpose text NOT NULL CHECK (purpose IN ('reset', 'verify')),
            token_hash text NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX auth_tokens_user ON auth_tokens (user_id)")

    # Refresh tokens: one row per issued token, for one user in one tenant.
    # The foreign key to memberships deletes the sessions when a membership goes.
    op.execute(
        """
        CREATE TABLE refresh_tokens (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL,
            tenant_id uuid NOT NULL,
            token_hash text NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX refresh_tokens_user ON refresh_tokens (user_id)")

    # memberships: the standard tenant policy.
    op.execute("ALTER TABLE memberships ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE memberships FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON memberships "
        "USING (tenant_id = app_current_tenant()) "
        "WITH CHECK (tenant_id = app_current_tenant())"
    )

    # users: you see yourself, and the members of the current tenant.
    # You can only create or change your own row.
    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY users_visible ON users FOR SELECT
        USING (
            id = app_current_user()
            OR EXISTS (
                SELECT 1 FROM memberships m
                WHERE m.user_id = users.id AND m.tenant_id = app_current_tenant()
            )
        )
        """
    )
    op.execute("CREATE POLICY users_insert_self ON users FOR INSERT WITH CHECK (id = app_current_user())")
    op.execute(
        "CREATE POLICY users_update_self ON users FOR UPDATE "
        "USING (id = app_current_user()) WITH CHECK (id = app_current_user())"
    )

    # Tokens: the app may create its own user's tokens and revoke its own
    # sessions. Reading or consuming a token by hash goes through the functions.
    for table in ["auth_tokens", "refresh_tokens"]:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY own_user ON {table} "
            "USING (user_id = app_current_user()) WITH CHECK (user_id = app_current_user())"
        )

    # app_user may never read password_hash: only auth_find_user() returns it.
    # No DELETE on users yet.
    op.execute("GRANT SELECT (id, email, email_verified_at, created_at) ON users TO app_user")
    op.execute("GRANT INSERT (id, email, password_hash) ON users TO app_user")
    op.execute("GRANT UPDATE (email, password_hash, email_verified_at) ON users TO app_user")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON memberships TO app_user")
    op.execute("GRANT INSERT (user_id, purpose, token_hash, expires_at) ON auth_tokens TO app_user")
    op.execute(
        "GRANT SELECT (id, user_id, tenant_id, token_hash, expires_at, revoked_at, created_at) "
        "ON refresh_tokens TO app_user"
    )
    op.execute("GRANT INSERT (user_id, tenant_id, token_hash, expires_at) ON refresh_tokens TO app_user")
    op.execute("GRANT UPDATE (revoked_at) ON refresh_tokens TO app_user")
    op.execute("GRANT EXECUTE ON FUNCTION app_current_user() TO app_user")

    # auth_lookup: only what the functions below need. Its policies apply to
    # auth_lookup alone; app_user's view of these tables is unchanged.
    op.execute("GRANT USAGE ON SCHEMA public TO auth_lookup")
    op.execute("GRANT SELECT (id, email, password_hash) ON users TO auth_lookup")
    op.execute("GRANT SELECT (user_id, tenant_id, role) ON memberships TO auth_lookup")
    op.execute("GRANT SELECT (id, name) ON tenants TO auth_lookup")
    op.execute("GRANT SELECT (user_id, purpose, token_hash, expires_at, used_at) ON auth_tokens TO auth_lookup")
    op.execute("GRANT UPDATE (used_at) ON auth_tokens TO auth_lookup")
    op.execute(
        "GRANT SELECT (user_id, tenant_id, token_hash, expires_at, revoked_at) ON refresh_tokens TO auth_lookup"
    )
    op.execute("GRANT INSERT (user_id, tenant_id, token_hash, expires_at) ON refresh_tokens TO auth_lookup")
    op.execute("GRANT UPDATE (revoked_at) ON refresh_tokens TO auth_lookup")
    for table in ["users", "memberships", "tenants"]:
        op.execute(f"CREATE POLICY auth_lookup_read ON {table} FOR SELECT TO auth_lookup USING (true)")
    for table in ["auth_tokens", "refresh_tokens"]:
        op.execute(f"CREATE POLICY auth_lookup_all ON {table} TO auth_lookup USING (true) WITH CHECK (true)")

    op.execute(
        """
        CREATE FUNCTION auth_find_user(p_email text)
        RETURNS TABLE (id uuid, password_hash text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$ SELECT u.id, u.password_hash FROM users u WHERE lower(u.email) = lower(p_email) $$
        """
    )
    # The caller sets app.user_id after verifying the password.
    op.execute(
        """
        CREATE FUNCTION auth_user_tenants()
        RETURNS TABLE (tenant_id uuid, tenant_name text, role text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT t.id, t.name, m.role
            FROM memberships m JOIN tenants t ON t.id = m.tenant_id
            WHERE m.user_id = app_current_user()
            ORDER BY t.name
        $$
        """
    )
    # Single use even under concurrency: a second UPDATE waits for the first
    # one's row lock, re-checks used_at IS NULL, and matches nothing.
    op.execute(
        """
        CREATE FUNCTION auth_consume_token(p_token_hash text, p_purpose text)
        RETURNS uuid
        LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            UPDATE auth_tokens SET used_at = now()
            WHERE token_hash = p_token_hash AND purpose = p_purpose
              AND used_at IS NULL AND expires_at > now()
            RETURNING user_id
        $$
        """
    )
    # Rotation revokes the old token and inserts the new one in one statement.
    # A token that exists but is already revoked is being reused (stolen or
    # replayed): revoke every refresh token of that user and return no row.
    # The caller must commit even when no row comes back.
    op.execute(
        """
        CREATE FUNCTION auth_rotate_refresh(p_token_hash text, p_new_hash text, p_new_expires_at timestamptz)
        RETURNS TABLE (user_id uuid, tenant_id uuid)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
        #variable_conflict use_column
        BEGIN
            RETURN QUERY
            WITH old AS (
                UPDATE refresh_tokens SET revoked_at = now()
                WHERE token_hash = p_token_hash AND revoked_at IS NULL AND expires_at > now()
                RETURNING user_id, tenant_id
            ), fresh AS (
                INSERT INTO refresh_tokens (user_id, tenant_id, token_hash, expires_at)
                SELECT user_id, tenant_id, p_new_hash, p_new_expires_at FROM old
                RETURNING user_id, tenant_id
            )
            SELECT user_id, tenant_id FROM fresh;
            IF FOUND THEN
                RETURN;
            END IF;

            UPDATE refresh_tokens SET revoked_at = now()
            WHERE revoked_at IS NULL
              AND user_id = (SELECT r.user_id FROM refresh_tokens r
                             WHERE r.token_hash = p_token_hash AND r.revoked_at IS NOT NULL);
        END
        $$
        """
    )
    for fn in [
        "auth_find_user(text)",
        "auth_user_tenants()",
        "auth_consume_token(text, text)",
        "auth_rotate_refresh(text, text, timestamptz)",
    ]:
        op.execute(f"ALTER FUNCTION {fn} OWNER TO auth_lookup")
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO app_user")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_rotate_refresh(text, text, timestamptz)")
    op.execute("DROP FUNCTION IF EXISTS auth_consume_token(text, text)")
    op.execute("DROP FUNCTION IF EXISTS auth_user_tenants()")
    op.execute("DROP FUNCTION IF EXISTS auth_find_user(text)")
    op.execute("DROP POLICY IF EXISTS auth_lookup_read ON tenants")
    op.execute("REVOKE ALL ON tenants FROM auth_lookup")
    op.execute("REVOKE USAGE ON SCHEMA public FROM auth_lookup")
    op.execute("DROP TABLE IF EXISTS refresh_tokens")
    op.execute("DROP TABLE IF EXISTS auth_tokens")
    op.execute("DROP POLICY IF EXISTS users_visible ON users")  # it refers to memberships
    op.execute("DROP TABLE IF EXISTS memberships")
    op.execute("DROP TABLE IF EXISTS users")
    op.execute("DROP FUNCTION IF EXISTS app_current_user()")

    # Restore the users table exactly as migration 0001 created it.
    op.execute(
        """
        CREATE TABLE users (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            email text NOT NULL,
            password_hash text NOT NULL,
            role text NOT NULL CHECK (role IN ('owner', 'manager', 'staff')),
            email_verified_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX users_tenant_email ON users (tenant_id, lower(email))")
    op.execute("ALTER TABLE users ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON users "
        "USING (tenant_id = app_current_tenant()) "
        "WITH CHECK (tenant_id = app_current_tenant())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON users TO app_user")
