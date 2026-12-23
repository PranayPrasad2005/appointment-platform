"""invitations, their two pre-login functions, and the member.* outbox events

Revision ID: 0013
Revises: 0012

An invitation belongs to a tenant, so the table follows the tenant rules. The
invitee is not logged in and may have no account, so finding an invitation from
its emailed token goes through two auth_lookup functions (rules in 0002):

- auth_find_invitation: what the accept page shows. Changes nothing.
- auth_consume_invitation: marks it accepted, once. The caller then acts as the
  invited user in that tenant under the normal policies, in the same
  transaction, so a refusal after this point gives the invitation back.

role allows only manager and staff: an owner is made by another owner, who
types their password, never by a link in an email.
"""
from alembic import op

revision = "0013"
down_revision = "0012"

_SETTINGS = "SECURITY DEFINER SET search_path = public, pg_temp"


def _lock_down(signature: str) -> None:
    op.execute(f"ALTER FUNCTION {signature} OWNER TO auth_lookup")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def upgrade() -> None:
    # invited_by: removing the inviter keeps the row (its pending invitations
    # are revoked by the app in the same transaction).
    op.execute(
        """
        CREATE TABLE invitations (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            email text NOT NULL CHECK (char_length(email) BETWEEN 3 AND 320),
            role text NOT NULL CHECK (role IN ('manager', 'staff')),
            staff_member_id uuid,
            invited_by uuid,
            token_hash text NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'revoked', 'expired')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, staff_member_id) REFERENCES staff_members (tenant_id, id),
            FOREIGN KEY (tenant_id, invited_by) REFERENCES memberships (tenant_id, user_id)
                ON DELETE SET NULL (invited_by)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX invitations_one_pending ON invitations (tenant_id, lower(email)) WHERE status = 'pending'"
    )
    op.execute("CREATE INDEX invitations_tenant_created ON invitations (tenant_id, created_at)")
    op.execute("CREATE INDEX invitations_invited_by ON invitations (tenant_id, invited_by)")
    op.execute("CREATE INDEX invitations_staff_member ON invitations (tenant_id, staff_member_id)")

    op.execute("ALTER TABLE invitations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE invitations FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON invitations "
        "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
    )
    # app_user writes token hashes but never reads them back, and never changes
    # whom an invitation is for or what role it gives.
    op.execute(
        "GRANT SELECT (id, tenant_id, email, role, staff_member_id, invited_by, expires_at, status, created_at, "
        "updated_at) ON invitations TO app_user"
    )
    op.execute(
        "GRANT INSERT (tenant_id, email, role, staff_member_id, invited_by, token_hash, expires_at) "
        "ON invitations TO app_user"
    )
    op.execute("GRANT UPDATE (invited_by, token_hash, expires_at, status, updated_at) ON invitations TO app_user")

    op.execute(
        "GRANT SELECT (id, tenant_id, email, role, staff_member_id, token_hash, expires_at, status) "
        "ON invitations TO auth_lookup"
    )
    op.execute("GRANT UPDATE (status, updated_at) ON invitations TO auth_lookup")
    op.execute("CREATE POLICY auth_lookup_read ON invitations FOR SELECT TO auth_lookup USING (true)")
    op.execute("CREATE POLICY auth_lookup_update ON invitations FOR UPDATE TO auth_lookup USING (true) WITH CHECK (true)")

    # has_account goes only to someone holding the token, i.e. who reads that mailbox.
    op.execute(
        f"""
        CREATE FUNCTION auth_find_invitation(p_token_hash text)
        RETURNS TABLE (tenant_name text, email text, role text, has_account boolean)
        LANGUAGE sql STABLE {_SETTINGS}
        AS $$
            SELECT t.name, i.email, i.role,
                   EXISTS (SELECT 1 FROM users u WHERE lower(u.email) = lower(i.email))
            FROM invitations i JOIN tenants t ON t.id = i.tenant_id
            WHERE i.token_hash = p_token_hash AND i.status = 'pending' AND i.expires_at > now()
        $$
        """
    )
    _lock_down("auth_find_invitation(text)")
    # Single use under concurrency, like auth_consume_token: a second UPDATE waits
    # for the row lock, re-checks the status, and matches nothing.
    op.execute(
        f"""
        CREATE FUNCTION auth_consume_invitation(p_token_hash text)
        RETURNS TABLE (id uuid, tenant_id uuid, email text, role text, staff_member_id uuid)
        LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            UPDATE invitations i SET status = 'accepted', updated_at = now()
            WHERE i.token_hash = p_token_hash AND i.status = 'pending' AND i.expires_at > now()
            RETURNING i.id, i.tenant_id, i.email, i.role, i.staff_member_id
        $$
        """
    )
    _lock_down("auth_consume_invitation(text)")

    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type CHECK (event_type IN "
        "('booking.created', 'booking.cancelled', 'booking.completed', 'booking.no_show', "
        "'member.invited', 'member.joined', 'member.removed'))"
    )


def downgrade() -> None:
    # Fails while member.* events exist; delete them first.
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type CHECK (event_type IN "
        "('booking.created', 'booking.cancelled', 'booking.completed', 'booking.no_show'))"
    )
    op.execute("DROP FUNCTION IF EXISTS auth_consume_invitation(text)")
    op.execute("DROP FUNCTION IF EXISTS auth_find_invitation(text)")
    op.execute("DROP TABLE IF EXISTS invitations")
