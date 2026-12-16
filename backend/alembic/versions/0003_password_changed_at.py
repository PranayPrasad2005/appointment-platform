"""users.password_changed_at: access tokens issued before it are rejected

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    # The app sets it explicitly from its own clock (the same clock that stamps
    # the token's iat); now() is only the fallback for rows written elsewhere.
    op.execute("ALTER TABLE users ADD COLUMN password_changed_at timestamptz NOT NULL DEFAULT now()")
    op.execute("GRANT SELECT (password_changed_at), INSERT (password_changed_at), UPDATE (password_changed_at) ON users TO app_user")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN password_changed_at")
