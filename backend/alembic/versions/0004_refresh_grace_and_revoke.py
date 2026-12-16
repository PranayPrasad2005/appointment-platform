"""Refresh rotation grace window, and auth_revoke_refresh for cookie-only logout

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"

_FUNCTION_SETTINGS = "SECURITY DEFINER SET search_path = public, pg_temp"


def _lock_down(signature: str) -> None:
    op.execute(f"ALTER FUNCTION {signature} OWNER TO auth_lookup")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def upgrade() -> None:
    # Set only by rotation, so "rotated a moment ago" can be told apart from
    # "revoked by logout, password change or replay".
    op.execute("ALTER TABLE refresh_tokens ADD COLUMN rotated_at timestamptz")
    op.execute("GRANT SELECT (rotated_at), UPDATE (rotated_at) ON refresh_tokens TO auth_lookup")

    # The return type gains a column, which CREATE OR REPLACE cannot do: drop and recreate.
    op.execute("DROP FUNCTION auth_rotate_refresh(text, text, timestamptz)")
    op.execute(
        f"""
        CREATE FUNCTION auth_rotate_refresh(p_token_hash text, p_new_hash text, p_new_expires_at timestamptz)
        RETURNS TABLE (user_id uuid, tenant_id uuid, outcome text)
        LANGUAGE plpgsql VOLATILE {_FUNCTION_SETTINGS}
        AS $$
        #variable_conflict use_column
        DECLARE
            v_user uuid;
            v_revoked timestamptz;
            v_rotated timestamptz;
        BEGIN
            -- 'rotated': revoke the old token and insert the new one in one statement.
            RETURN QUERY
            WITH old AS (
                UPDATE refresh_tokens SET revoked_at = clock_timestamp(), rotated_at = clock_timestamp()
                WHERE token_hash = p_token_hash AND revoked_at IS NULL AND expires_at > now()
                RETURNING user_id, tenant_id
            ), fresh AS (
                INSERT INTO refresh_tokens (user_id, tenant_id, token_hash, expires_at)
                SELECT user_id, tenant_id, p_new_hash, p_new_expires_at FROM old
                RETURNING user_id, tenant_id
            )
            SELECT user_id, tenant_id, 'rotated'::text FROM fresh;
            IF FOUND THEN
                RETURN;
            END IF;

            -- A concurrent request that waited for the row lock arrives here and,
            -- as a new statement, sees the rotation the other request committed.
            SELECT r.user_id, r.revoked_at, r.rotated_at INTO v_user, v_revoked, v_rotated
            FROM refresh_tokens r WHERE r.token_hash = p_token_hash;

            -- Unknown or expired: no row, nothing revoked.
            IF v_revoked IS NULL THEN
                RETURN;
            END IF;

            -- 'in_progress': rotated within the last 10 seconds, most likely by a
            -- parallel request from the same client (two tabs). Revoke nothing.
            IF v_rotated IS NOT NULL AND v_rotated > clock_timestamp() - interval '10 seconds' THEN
                RETURN QUERY SELECT NULL::uuid, NULL::uuid, 'in_progress'::text;
                RETURN;
            END IF;

            -- Replay: revoke every refresh token of that user, return no row.
            -- The caller must commit even though no row comes back.
            UPDATE refresh_tokens SET revoked_at = clock_timestamp()
            WHERE revoked_at IS NULL AND user_id = v_user;
        END
        $$
        """
    )
    _lock_down("auth_rotate_refresh(text, text, timestamptz)")

    # Logout from the cookie alone: revokes that one token, returns nothing,
    # and does nothing for an unknown or already revoked token (idempotent).
    op.execute(
        f"""
        CREATE FUNCTION auth_revoke_refresh(p_token_hash text)
        RETURNS void
        LANGUAGE sql VOLATILE {_FUNCTION_SETTINGS}
        AS $$
            UPDATE refresh_tokens SET revoked_at = clock_timestamp()
            WHERE token_hash = p_token_hash AND revoked_at IS NULL
        $$
        """
    )
    _lock_down("auth_revoke_refresh(text)")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_revoke_refresh(text)")
    op.execute("DROP FUNCTION IF EXISTS auth_rotate_refresh(text, text, timestamptz)")
    # Restore the function exactly as migration 0002 created it.
    op.execute(
        f"""
        CREATE FUNCTION auth_rotate_refresh(p_token_hash text, p_new_hash text, p_new_expires_at timestamptz)
        RETURNS TABLE (user_id uuid, tenant_id uuid)
        LANGUAGE plpgsql VOLATILE {_FUNCTION_SETTINGS}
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
    _lock_down("auth_rotate_refresh(text, text, timestamptz)")
    op.execute("ALTER TABLE refresh_tokens DROP COLUMN rotated_at")
