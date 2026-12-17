"""staff_working_hours and availability_exceptions

Revision ID: 0008
Revises: 0007

Phase 3a, step 2. Both tables hold local wall-clock time, without a time zone:
"Mondays 09:00-17:00" and "closed 25 December" mean the same thing to the
business whatever the UTC offset is that day. The availability code converts
them with the tenant's IANA timezone, so DST changes need no data changes.

staff_working_hours: one row per working interval; several rows on one day
make a split shift. An exclusion constraint rejects overlapping intervals for
the same staff member and weekday. Ranges are half-open [start, end), so
09:00-12:00 and 12:00-17:00 may both exist. Overnight shifts (end past
midnight) are not supported: end_time must be after start_time.

availability_exceptions: blocked local time ranges. staff_id NULL means the
whole business (a holiday); otherwise one staff member's time off.
"""
from alembic import op

revision = "0008"
down_revision = "0007"

NEW_TABLES = ["staff_working_hours", "availability_exceptions"]


def upgrade() -> None:
    # date + time gives a timestamp on a fixed dummy day, so two times of day
    # can be compared as a range. The expression is immutable, as an index needs.
    op.execute(
        """
        CREATE TABLE staff_working_hours (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            staff_id uuid NOT NULL,
            weekday smallint NOT NULL CHECK (weekday BETWEEN 1 AND 7),
            start_time time NOT NULL,
            end_time time NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, staff_id) REFERENCES staff_members (tenant_id, id) ON DELETE CASCADE,
            CHECK (end_time > start_time),
            CONSTRAINT staff_working_hours_no_overlap EXCLUDE USING gist (
                tenant_id WITH =,
                staff_id WITH =,
                weekday WITH =,
                tsrange(date '2000-01-01' + start_time, date '2000-01-01' + end_time) WITH &&
            )
        )
        """
    )

    # A composite foreign key with a NULL staff_id is not checked (MATCH
    # SIMPLE), which is what a business-wide holiday needs.
    op.execute(
        """
        CREATE TABLE availability_exceptions (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            staff_id uuid,
            starts_at timestamp NOT NULL,
            ends_at timestamp NOT NULL,
            reason text CHECK (char_length(reason) <= 200),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, staff_id) REFERENCES staff_members (tenant_id, id) ON DELETE CASCADE,
            CHECK (ends_at > starts_at)
        )
        """
    )
    op.execute("CREATE INDEX availability_exceptions_range ON availability_exceptions (tenant_id, starts_at, ends_at)")

    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
        )
    # A week is replaced as a whole (delete, then insert) and an exception is
    # added or removed, so neither table needs UPDATE.
    op.execute("GRANT SELECT, INSERT, DELETE ON staff_working_hours, availability_exceptions TO app_user")


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
