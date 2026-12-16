"""auth_tokens.email: a verification or reset link works only for the address it was sent to

Revision ID: 0006
Revises: 0005

If the user's email changes after a link was sent, the link must not verify
the new address (or reset the account through the old one). The token now
records its target email, and auth_consume_token returns it so the caller can
compare it with the user's current email in the same transaction.

Existing tokens get NULL and stop working (they are short-lived); filling them
in here would need the migration to read across RLS.
"""
from alembic import op

revision = "0006"
down_revision = "0005"

_SETTINGS = "LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp"


def _lock_down(signature: str) -> None:
    op.execute(f"ALTER FUNCTION {signature} OWNER TO auth_lookup")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def upgrade() -> None:
    op.execute("ALTER TABLE auth_tokens ADD COLUMN email text")
    op.execute("GRANT INSERT (email) ON auth_tokens TO app_user")
    op.execute("GRANT SELECT (email) ON auth_tokens TO auth_lookup")

    # Return type changes (adds email): drop and recreate.
    op.execute("DROP FUNCTION auth_consume_token(text, text)")
    op.execute(
        f"""
        CREATE FUNCTION auth_consume_token(p_token_hash text, p_purpose text)
        RETURNS TABLE (user_id uuid, email text)
        {_SETTINGS}
        AS $$
            UPDATE auth_tokens SET used_at = now()
            WHERE token_hash = p_token_hash AND purpose = p_purpose
              AND used_at IS NULL AND expires_at > now()
            RETURNING user_id, email
        $$
        """
    )
    _lock_down("auth_consume_token(text, text)")


def downgrade() -> None:
    op.execute("DROP FUNCTION auth_consume_token(text, text)")
    op.execute(
        f"""
        CREATE FUNCTION auth_consume_token(p_token_hash text, p_purpose text)
        RETURNS uuid
        {_SETTINGS}
        AS $$
            UPDATE auth_tokens SET used_at = now()
            WHERE token_hash = p_token_hash AND purpose = p_purpose
              AND used_at IS NULL AND expires_at > now()
            RETURNING user_id
        $$
        """
    )
    _lock_down("auth_consume_token(text, text)")
    op.execute("ALTER TABLE auth_tokens DROP COLUMN email")
