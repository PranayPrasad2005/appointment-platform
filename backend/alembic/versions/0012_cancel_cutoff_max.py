"""Lower the maximum cancellation cutoff from 30 days to 7 (10080 minutes)

Revision ID: 0012
Revises: 0011

A cutoff of up to 30 days was allowed, so a mistyped value (or the /docs
example) could stop customers from cancelling online for a month ahead. The
API now refuses more than 10080 minutes (BookingSettingsPatch), and this CHECK
keeps the database in step, as for every other setting.

Existing rows above the new limit are not changed silently: the migration
stops and names the fix, so the owner decides the new value.
"""
from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF EXISTS (SELECT FROM tenants WHERE cancel_cutoff_minutes > 10080) THEN
            RAISE EXCEPTION 'tenants with cancel_cutoff_minutes above 10080 (7 days) exist: '
              'lower them first, e.g. UPDATE tenants SET cancel_cutoff_minutes = 10080 '
              'WHERE cancel_cutoff_minutes > 10080';
          END IF;
        END $$
        """
    )
    op.execute("ALTER TABLE tenants DROP CONSTRAINT tenants_cancel_cutoff_minutes_check")
    op.execute(
        "ALTER TABLE tenants ADD CONSTRAINT tenants_cancel_cutoff_minutes_check "
        "CHECK (cancel_cutoff_minutes BETWEEN 0 AND 10080)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP CONSTRAINT tenants_cancel_cutoff_minutes_check")
    op.execute(
        "ALTER TABLE tenants ADD CONSTRAINT tenants_cancel_cutoff_minutes_check "
        "CHECK (cancel_cutoff_minutes BETWEEN 0 AND 43200)"
    )
