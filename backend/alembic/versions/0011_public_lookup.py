"""public_tenant_by_slug: find a tenant from its public booking slug, before any tenant is set

Revision ID: 0011
Revises: 0010

Phase 3a, step 8. The public booking pages (/public/{slug}/...) have no login,
so nothing tells RLS which tenant to show. This function is the only way
around that: given a slug, it returns the id, name and timezone of that tenant
if, and only if, public booking is enabled. The route then sets app.tenant_id
to that id and everything else runs under the normal tenant policies.

Like the auth_* functions (0002) it is SECURITY DEFINER, but owned by its own
role, public_lookup (NOLOGIN, NOBYPASSRLS, from infra/postgres/roles.sql),
which can read five columns of tenants and nothing else: not users, not
password hashes, not other tenant tables. search_path is fixed so a caller
cannot slip in look-alike objects; only app_user may call it.
"""
from alembic import op

revision = "0011"
down_revision = "0010"

FUNCTION = "public_tenant_by_slug(text)"


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'public_lookup') THEN
            RAISE EXCEPTION 'role public_lookup is missing: run infra/postgres/roles.sql as a superuser first';
          END IF;
        END $$
        """
    )
    op.execute("GRANT USAGE ON SCHEMA public TO public_lookup")
    op.execute("GRANT SELECT (id, slug, name, timezone, public_booking_enabled) ON tenants TO public_lookup")
    # Applies to public_lookup only; app_user's view of tenants is unchanged.
    op.execute("CREATE POLICY public_lookup_read ON tenants FOR SELECT TO public_lookup USING (true)")
    op.execute(
        """
        CREATE FUNCTION public_tenant_by_slug(p_slug text)
        RETURNS TABLE (id uuid, name text, timezone text)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
        AS $$
            SELECT t.id, t.name, t.timezone FROM tenants t
            WHERE t.slug = p_slug AND t.public_booking_enabled
        $$
        """
    )
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO public_lookup")
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO app_user")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("DROP POLICY IF EXISTS public_lookup_read ON tenants")
    op.execute("REVOKE ALL ON tenants FROM public_lookup")
    op.execute("REVOKE USAGE ON SCHEMA public FROM public_lookup")
