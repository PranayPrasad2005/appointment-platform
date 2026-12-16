"""notification_log (tenant-scoped) and auth_email_log (user-scoped)

Revision ID: 0005
Revises: 0004

notification_log records what a business sends its customers (booking email,
WhatsApp, from Phase 4). auth_email_log records the emails the platform sends a
user about their own account (verification, recovery), which belong to no
tenant. The email worker writes one auth_email_log row per job and updates it
on every outcome.
"""
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE notification_log (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            job_id uuid NOT NULL,
            channel text NOT NULL CHECK (channel IN ('email', 'whatsapp')),
            template text NOT NULL,
            recipient text NOT NULL,
            status text NOT NULL CHECK (status IN ('queued', 'sent', 'retrying', 'dead')),
            attempts integer NOT NULL DEFAULT 0,
            provider text,
            provider_message_id text,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            UNIQUE (tenant_id, job_id)
        )
        """
    )
    op.execute("CREATE INDEX notification_log_tenant_created ON notification_log (tenant_id, created_at)")
    op.execute("ALTER TABLE notification_log ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE notification_log FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON notification_log "
        "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON notification_log TO app_user")

    op.execute(
        """
        CREATE TABLE auth_email_log (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            job_id uuid NOT NULL UNIQUE,
            template text NOT NULL,
            recipient text NOT NULL,
            status text NOT NULL CHECK (status IN ('sent', 'retrying', 'dead')),
            attempts integer NOT NULL,
            provider text NOT NULL,
            provider_message_id text,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX auth_email_log_user ON auth_email_log (user_id, created_at)")
    op.execute("ALTER TABLE auth_email_log ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE auth_email_log FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY own_user ON auth_email_log "
        "USING (user_id = app_current_user()) WITH CHECK (user_id = app_current_user())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON auth_email_log TO app_user")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS auth_email_log")
    op.execute("DROP TABLE IF EXISTS notification_log")
