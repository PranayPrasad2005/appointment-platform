"""Booking settings on tenants, staff_members, services, staff_services

Revision ID: 0007
Revises: 0006

Phase 3a, step 1. The tenant gets the settings the booking engine reads
(timezone already exists from 0001). Staff and services are ordinary tenant
tables: tenant_id, UNIQUE (tenant_id, id), RLS with USING and WITH CHECK, and
composite foreign keys so a row can never point at another tenant's row.

btree_gist lets one GiST index mix "=" on uuid with "&&" on ranges, which the
exclusion constraints in 0008 and 0009 need. pg_trgm backs customer search
(0009). Both are trusted extensions, so a database owner may create them.
"""
from alembic import op

revision = "0007"
down_revision = "0006"

NEW_TABLES = ["staff_members", "services", "staff_services"]


def _tenant_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # Booking settings. Times are in minutes; the IANA timezone is validated by
    # the app with zoneinfo (PostgreSQL cannot check it in a CHECK constraint).
    op.execute(
        """
        ALTER TABLE tenants
            ADD COLUMN country_code text CHECK (country_code ~ '^[A-Z]{2}$'),
            ADD COLUMN min_lead_minutes integer NOT NULL DEFAULT 60
                CHECK (min_lead_minutes BETWEEN 0 AND 43200),
            ADD COLUMN booking_horizon_days integer NOT NULL DEFAULT 60
                CHECK (booking_horizon_days BETWEEN 1 AND 730),
            ADD COLUMN cancel_cutoff_minutes integer NOT NULL DEFAULT 1440
                CHECK (cancel_cutoff_minutes BETWEEN 0 AND 43200),
            ADD COLUMN slot_interval_minutes integer NOT NULL DEFAULT 15
                CHECK (slot_interval_minutes IN (5, 10, 15, 20, 30, 60)),
            ADD COLUMN public_booking_enabled boolean NOT NULL DEFAULT true
        """
    )

    # user_id links a staff member to a login (role staff sees only their own
    # bookings). The key includes tenant_id, so it can only point at a
    # membership of the same tenant; removing the membership unlinks the staff
    # member but keeps the row and its bookings.
    op.execute(
        """
        CREATE TABLE staff_members (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
            active boolean NOT NULL DEFAULT true,
            user_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id)
                ON DELETE SET NULL (user_id)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX staff_members_tenant_user ON staff_members (tenant_id, user_id) WHERE user_id IS NOT NULL")

    op.execute(
        """
        CREATE TABLE services (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
            duration_minutes integer NOT NULL CHECK (duration_minutes BETWEEN 1 AND 720),
            buffer_minutes integer NOT NULL DEFAULT 0 CHECK (buffer_minutes BETWEEN 0 AND 240),
            price_minor bigint NOT NULL CHECK (price_minor >= 0),
            currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
            active boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE staff_services (
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            staff_id uuid NOT NULL,
            service_id uuid NOT NULL,
            PRIMARY KEY (tenant_id, staff_id, service_id),
            FOREIGN KEY (tenant_id, staff_id) REFERENCES staff_members (tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, service_id) REFERENCES services (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX staff_services_service ON staff_services (tenant_id, service_id)")

    for table in NEW_TABLES:
        _tenant_rls(table)

    # Staff and services are deactivated, not deleted: bookings will refer to them.
    op.execute("GRANT SELECT, INSERT, UPDATE ON staff_members, services TO app_user")
    op.execute("GRANT SELECT, INSERT, DELETE ON staff_services TO app_user")


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute(
        """
        ALTER TABLE tenants
            DROP COLUMN IF EXISTS public_booking_enabled,
            DROP COLUMN IF EXISTS slot_interval_minutes,
            DROP COLUMN IF EXISTS cancel_cutoff_minutes,
            DROP COLUMN IF EXISTS booking_horizon_days,
            DROP COLUMN IF EXISTS min_lead_minutes,
            DROP COLUMN IF EXISTS country_code
        """
    )
    # The extensions stay: dropping them could break objects outside this migration.
