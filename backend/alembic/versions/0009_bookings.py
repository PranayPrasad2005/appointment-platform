"""Customers for booking, bookings, booking_links, idempotency_keys, outbox_events

Revision ID: 0009
Revises: 0008

Phase 3a, step 3.

customers (from 0001) now needs a phone, in E.164, unique per tenant: it is how
a customer who books twice is recognised. The partial unique index becomes a
plain UNIQUE constraint so INSERT ... ON CONFLICT (tenant_id, phone) can use it.
Name search uses a GiST trigram index that starts with tenant_id (btree_gist),
so a search reads only the current tenant's part of the index.

bookings: times are UTC timestamptz. blocks_until = end_at + the service's
buffer, stored because timestamptz + interval is not immutable and cannot be a
generated column. The exclusion constraint is the real double-booking guard:
for one tenant and staff member, no two non-cancelled bookings may have
overlapping [start_at, blocks_until) ranges. Two concurrent inserts for the
same slot cannot both commit. Duration, buffer and price are copied from the
service at booking time, so editing a service never moves existing bookings.
app_user may update only the status and cancellation columns.

booking_links: single-use manage links. Only the SHA-256 hex of the token is
stored; a booking can have several (Phase 4's emails issue fresh ones).

idempotency_keys: committed in the same transaction as the booking they
protect, so a key and its booking exist together or not at all.

outbox_events: written in the booking's transaction; Phase 4's publisher
delivers them. Payloads carry ids and times, never names, phones or emails.
"""
from alembic import op

revision = "0009"
down_revision = "0008"

NEW_TABLES = ["bookings", "booking_links", "idempotency_keys", "outbox_events"]


def upgrade() -> None:
    # --- customers ---------------------------------------------------------------
    # Fails if a development database holds customers without a phone: delete
    # them or give them one first (SETUP.md).
    op.execute(
        """
        ALTER TABLE customers
            ALTER COLUMN phone SET NOT NULL,
            ADD CONSTRAINT customers_phone_e164 CHECK (phone ~ '^\\+[1-9][0-9]{6,14}$'),
            ADD CONSTRAINT customers_name_length CHECK (char_length(name) BETWEEN 1 AND 200),
            ADD CONSTRAINT customers_email_length CHECK (char_length(email) <= 320),
            ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now()
        """
    )
    op.execute("DROP INDEX customers_tenant_phone")
    op.execute("ALTER TABLE customers ADD CONSTRAINT customers_tenant_phone UNIQUE (tenant_id, phone)")
    op.execute("CREATE INDEX customers_name_trgm ON customers USING gist (tenant_id, lower(name) gist_trgm_ops)")
    op.execute("CREATE INDEX customers_tenant_email ON customers (tenant_id, lower(email))")

    # --- bookings ----------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE bookings (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            service_id uuid NOT NULL,
            staff_id uuid NOT NULL,
            customer_id uuid NOT NULL,
            start_at timestamptz NOT NULL,
            end_at timestamptz NOT NULL,
            blocks_until timestamptz NOT NULL,
            status text NOT NULL DEFAULT 'confirmed'
                CHECK (status IN ('confirmed', 'cancelled', 'completed', 'no_show')),
            source text NOT NULL CHECK (source IN ('web', 'chat', 'voice', 'staff')),
            price_minor bigint NOT NULL CHECK (price_minor >= 0),
            currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
            contact_name text CHECK (char_length(contact_name) <= 200),
            customer_note text CHECK (char_length(customer_note) <= 1000),
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            cancelled_at timestamptz,
            cancelled_by text CHECK (cancelled_by IN ('customer', 'user')),
            cancelled_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            cancel_reason text CHECK (char_length(cancel_reason) <= 500),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, service_id) REFERENCES services (tenant_id, id),
            FOREIGN KEY (tenant_id, staff_id) REFERENCES staff_members (tenant_id, id),
            FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id),
            CONSTRAINT bookings_times CHECK (end_at > start_at AND blocks_until >= end_at),
            CONSTRAINT bookings_cancel_fields CHECK (
                (status = 'cancelled') = (cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL)
                AND (cancelled_by_user_id IS NULL OR cancelled_by = 'user')
                AND (cancel_reason IS NULL OR status = 'cancelled')
            ),
            CONSTRAINT bookings_no_overlap EXCLUDE USING gist (
                tenant_id WITH =,
                staff_id WITH =,
                tstzrange(start_at, blocks_until, '[)') WITH &&
            ) WHERE (status <> 'cancelled')
        )
        """
    )
    op.execute("CREATE INDEX bookings_staff_start ON bookings (tenant_id, staff_id, start_at)")
    op.execute("CREATE INDEX bookings_start ON bookings (tenant_id, start_at)")
    op.execute("CREATE INDEX bookings_customer ON bookings (tenant_id, customer_id)")

    # --- booking_links -------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE booking_links (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            booking_id uuid NOT NULL,
            token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
            expires_at timestamptz NOT NULL,
            used_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, booking_id) REFERENCES bookings (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX booking_links_booking ON booking_links (tenant_id, booking_id)")

    # --- idempotency_keys ------------------------------------------------------------
    # The unique key is what makes a concurrent retry wait: its INSERT blocks on
    # the first request's uncommitted row until that transaction ends.
    op.execute(
        """
        CREATE TABLE idempotency_keys (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            scope text NOT NULL CHECK (scope IN ('booking.create', 'public.booking.create')),
            key text NOT NULL CHECK (char_length(key) BETWEEN 16 AND 128),
            request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
            booking_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT idempotency_keys_key UNIQUE (tenant_id, scope, key),
            FOREIGN KEY (tenant_id, booking_id) REFERENCES bookings (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX idempotency_keys_expires ON idempotency_keys (expires_at)")

    # --- outbox_events -------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE outbox_events (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            event_type text NOT NULL CHECK (event_type IN ('booking.created', 'booking.cancelled')),
            aggregate_id uuid NOT NULL,
            payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            published_at timestamptz,
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX outbox_events_unpublished ON outbox_events (created_at) WHERE published_at IS NULL")
    op.execute("CREATE INDEX outbox_events_tenant_created ON outbox_events (tenant_id, created_at)")

    # --- row-level security and grants -------------------------------------------------
    for table in NEW_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
        )
    # Bookings are never deleted and their times never change through the app
    # (rescheduling is not in 3a); status changes and cancellation only.
    op.execute("GRANT SELECT, INSERT ON bookings TO app_user")
    op.execute(
        "GRANT UPDATE (status, cancelled_at, cancelled_by, cancelled_by_user_id, cancel_reason, updated_at) "
        "ON bookings TO app_user"
    )
    op.execute("GRANT SELECT, INSERT ON booking_links TO app_user")
    op.execute("GRANT UPDATE (used_at) ON booking_links TO app_user")
    op.execute("GRANT SELECT, INSERT, DELETE ON idempotency_keys TO app_user")
    op.execute("GRANT UPDATE (booking_id) ON idempotency_keys TO app_user")
    op.execute("GRANT SELECT, INSERT ON outbox_events TO app_user")


def downgrade() -> None:
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP INDEX IF EXISTS customers_tenant_email")
    op.execute("DROP INDEX IF EXISTS customers_name_trgm")
    op.execute("ALTER TABLE customers DROP CONSTRAINT IF EXISTS customers_tenant_phone")
    op.execute("CREATE UNIQUE INDEX customers_tenant_phone ON customers (tenant_id, phone) WHERE phone IS NOT NULL")
    op.execute(
        """
        ALTER TABLE customers
            DROP COLUMN IF EXISTS updated_at,
            DROP CONSTRAINT IF EXISTS customers_email_length,
            DROP CONSTRAINT IF EXISTS customers_name_length,
            DROP CONSTRAINT IF EXISTS customers_phone_e164,
            ALTER COLUMN phone DROP NOT NULL
        """
    )
