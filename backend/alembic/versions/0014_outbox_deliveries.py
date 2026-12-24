"""outbox_deliveries, the publisher's and the cleanup's functions, booking email columns

Revision ID: 0014
Revises: 0013

Phase 4a. An event can have several targets (customer email, owner email, later
n8n), and one failing target must not repeat the others, so the state lives in
one outbox_deliveries row per event and target. app_user writes those rows in
the transaction that writes the event. Events from before this migration have
none, so they can never be delivered. outbox_events.published_at was never used
and could only describe a whole event; it is dropped.

The publisher and the cleanup work across tenants, which RLS forbids. As with
auth_lookup (0002) and public_lookup (0011), SECURITY DEFINER functions owned by
narrow roles are the only way around it:

- outbox_relay: outbox_claim, outbox_mark_delivered, outbox_mark_failed. Returns
  ids and types, never a payload.
- maintenance: cleanup_*. The retention periods are written inside the
  functions, so a caller can only choose when to clean, never what.
"""
from alembic import op

revision = "0014"
down_revision = "0013"

_SETTINGS = "SECURITY DEFINER SET search_path = public, pg_temp"

# table: (columns the WHERE clause reads, condition for "past its retention period")
CLEANUPS = {
    "idempotency_keys": ("id, expires_at", "x.expires_at < now()"),
    "booking_links": (
        "id, used_at, expires_at",
        "x.expires_at < now() - interval '7 days' OR x.used_at < now() - interval '7 days'",
    ),
    "invitations": (
        "id, status, updated_at, expires_at",
        "(x.status <> 'pending' AND x.updated_at < now() - interval '30 days') "
        "OR (x.status = 'pending' AND x.expires_at < now() - interval '30 days')",
    ),
    "notification_log": ("id, created_at", "x.created_at < now() - interval '90 days'"),
    # Deleting an event deletes its deliveries (ON DELETE CASCADE).
    "outbox_events": (
        "id, created_at",
        "x.created_at < now() - interval '30 days' "
        "AND NOT EXISTS (SELECT 1 FROM outbox_deliveries d WHERE d.event_id = x.id AND (d.status = 'pending' "
        "OR (d.status = 'dead' AND x.created_at >= now() - interval '90 days')))",
    ),
}


def _lock_down(signature: str, owner: str) -> None:
    op.execute(f"ALTER FUNCTION {signature} OWNER TO {owner}")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('outbox_relay', 'maintenance')) < 2 THEN
            RAISE EXCEPTION 'roles outbox_relay and maintenance are missing: run infra/postgres/roles.sql as a superuser first';
          END IF;
        END $$
        """
    )

    # --- deliveries -----------------------------------------------------------------
    # next_attempt_at is also the lease: claiming moves it into the future, so a
    # delivery whose publisher died becomes due again by itself.
    op.execute(
        """
        CREATE TABLE outbox_deliveries (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            event_id uuid NOT NULL,
            target text NOT NULL CONSTRAINT outbox_deliveries_target CHECK (target IN ('email.customer', 'email.owners')),
            status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'dead')),
            attempts integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            claim_token uuid,
            last_error text,
            delivered_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT outbox_deliveries_once UNIQUE (event_id, target),
            FOREIGN KEY (tenant_id, event_id) REFERENCES outbox_events (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX outbox_deliveries_due ON outbox_deliveries (next_attempt_at) WHERE status = 'pending'")
    op.execute("CREATE INDEX outbox_deliveries_dead ON outbox_deliveries (tenant_id, updated_at) WHERE status = 'dead'")
    op.execute("CREATE INDEX outbox_deliveries_event ON outbox_deliveries (tenant_id, event_id)")
    op.execute("ALTER TABLE outbox_deliveries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE outbox_deliveries FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON outbox_deliveries "
        "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
    )
    # Written once with its event; only outbox_relay changes the state.
    op.execute("GRANT SELECT ON outbox_deliveries TO app_user")
    op.execute("GRANT INSERT (tenant_id, event_id, target) ON outbox_deliveries TO app_user")

    op.execute("DROP INDEX outbox_events_unpublished")
    op.execute("ALTER TABLE outbox_events DROP COLUMN published_at")
    op.execute("CREATE INDEX outbox_events_created ON outbox_events (created_at)")

    # --- outbox_relay ---------------------------------------------------------------
    op.execute("GRANT USAGE ON SCHEMA public TO outbox_relay, maintenance")
    op.execute("GRANT SELECT (id, event_type, aggregate_id) ON outbox_events TO outbox_relay")
    op.execute(
        "GRANT SELECT (id, tenant_id, event_id, target, status, attempts, next_attempt_at, claim_token) "
        "ON outbox_deliveries TO outbox_relay"
    )
    op.execute(
        "GRANT UPDATE (status, attempts, next_attempt_at, claim_token, last_error, delivered_at, updated_at) "
        "ON outbox_deliveries TO outbox_relay"
    )
    op.execute("CREATE POLICY outbox_relay_read ON outbox_events FOR SELECT TO outbox_relay USING (true)")
    op.execute("CREATE POLICY outbox_relay_read ON outbox_deliveries FOR SELECT TO outbox_relay USING (true)")
    op.execute(
        "CREATE POLICY outbox_relay_update ON outbox_deliveries FOR UPDATE TO outbox_relay USING (true) WITH CHECK (true)"
    )
    # SKIP LOCKED: a second publisher takes other rows instead of waiting for these.
    op.execute(
        f"""
        CREATE FUNCTION outbox_claim(p_limit integer, p_lease_seconds integer)
        RETURNS TABLE (id uuid, tenant_id uuid, event_id uuid, target text, event_type text, aggregate_id uuid,
                       attempts integer, claim_token uuid)
        LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH due AS MATERIALIZED (
                SELECT q.id FROM outbox_deliveries q
                WHERE q.status = 'pending' AND q.next_attempt_at <= now()
                ORDER BY q.next_attempt_at
                LIMIT least(p_limit, 100)
                FOR UPDATE SKIP LOCKED
            )
            UPDATE outbox_deliveries d
            SET attempts = d.attempts + 1, claim_token = gen_random_uuid(), updated_at = now(),
                next_attempt_at = now() + make_interval(secs => greatest(1, least(p_lease_seconds, 600)))
            FROM due, outbox_events e
            WHERE d.id = due.id AND e.id = d.event_id
            RETURNING d.id, d.tenant_id, d.event_id, d.target, e.event_type, e.aggregate_id, d.attempts, d.claim_token
        $$
        """
    )
    _lock_down("outbox_claim(integer, integer)", "outbox_relay")
    # The claim_token: a publisher that lost its lease cannot overwrite the next one's result.
    op.execute(
        f"""
        CREATE FUNCTION outbox_mark_delivered(p_id uuid, p_token uuid)
        RETURNS boolean
        LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH done AS (
                UPDATE outbox_deliveries d
                SET status = 'delivered', delivered_at = now(), claim_token = NULL, last_error = NULL, updated_at = now()
                WHERE d.id = p_id AND d.claim_token = p_token AND d.status = 'pending'
                RETURNING d.id
            )
            SELECT EXISTS (SELECT 1 FROM done)
        $$
        """
    )
    _lock_down("outbox_mark_delivered(uuid, uuid)", "outbox_relay")
    op.execute(
        f"""
        CREATE FUNCTION outbox_mark_failed(p_id uuid, p_token uuid, p_error text, p_retry_seconds double precision)
        RETURNS boolean
        LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH done AS (
                UPDATE outbox_deliveries d
                SET status = CASE WHEN p_retry_seconds IS NULL THEN 'dead' ELSE 'pending' END,
                    next_attempt_at = now() + make_interval(secs => coalesce(p_retry_seconds, 0)),
                    claim_token = NULL, last_error = left(p_error, 500), updated_at = now()
                WHERE d.id = p_id AND d.claim_token = p_token AND d.status = 'pending'
                RETURNING d.id
            )
            SELECT EXISTS (SELECT 1 FROM done)
        $$
        """
    )
    _lock_down("outbox_mark_failed(uuid, uuid, text, double precision)", "outbox_relay")

    # --- booking emails ---------------------------------------------------------------
    # contact_email: typed for this booking. email_customer: staff can switch its emails off.
    op.execute(
        "ALTER TABLE bookings ADD COLUMN contact_email text CHECK (char_length(contact_email) <= 320), "
        "ADD COLUMN email_customer boolean NOT NULL DEFAULT true"
    )
    op.execute("ALTER TABLE tenants ADD COLUMN owner_booking_emails boolean NOT NULL DEFAULT true")
    # sending + first_attempt_at are written before the provider is called.
    op.execute("ALTER TABLE notification_log DROP CONSTRAINT notification_log_status_check")
    op.execute(
        "ALTER TABLE notification_log ADD COLUMN first_attempt_at timestamptz, "
        "ADD CONSTRAINT notification_log_status CHECK (status IN "
        "('queued', 'sending', 'sent', 'retrying', 'dead', 'skipped'))"
    )

    # --- maintenance ------------------------------------------------------------------
    op.execute("CREATE INDEX booking_links_expires ON booking_links (expires_at)")
    op.execute("CREATE INDEX notification_log_created ON notification_log (created_at)")
    op.execute("GRANT SELECT (event_id, status) ON outbox_deliveries TO maintenance")
    op.execute("CREATE POLICY maintenance_read ON outbox_deliveries FOR SELECT TO maintenance USING (true)")
    for table, (columns, expired) in CLEANUPS.items():
        op.execute(f"GRANT SELECT ({columns}), DELETE ON {table} TO maintenance")
        op.execute(f"CREATE POLICY maintenance_read ON {table} FOR SELECT TO maintenance USING (true)")
        op.execute(f"CREATE POLICY maintenance_delete ON {table} FOR DELETE TO maintenance USING (true)")
        op.execute(
            f"""
            CREATE FUNCTION cleanup_{table}(p_limit integer)
            RETURNS integer
            LANGUAGE sql VOLATILE {_SETTINGS}
            AS $$
                WITH old AS MATERIALIZED (SELECT x.id FROM {table} x WHERE {expired} LIMIT p_limit),
                     gone AS (DELETE FROM {table} t USING old WHERE t.id = old.id RETURNING t.id)
                SELECT count(*)::integer FROM gone
            $$
            """
        )
        _lock_down(f"cleanup_{table}(integer)", "maintenance")


def downgrade() -> None:
    for table in CLEANUPS:
        op.execute(f"DROP FUNCTION IF EXISTS cleanup_{table}(integer)")
        op.execute(f"DROP POLICY IF EXISTS maintenance_delete ON {table}")
        op.execute(f"DROP POLICY IF EXISTS maintenance_read ON {table}")
        # Table-level REVOKE also removes the column grants.
        op.execute(f"REVOKE ALL ON {table} FROM maintenance")
    op.execute("DROP INDEX IF EXISTS notification_log_created")
    op.execute("DROP INDEX IF EXISTS booking_links_expires")
    op.execute("ALTER TABLE notification_log DROP CONSTRAINT notification_log_status")
    # 0013 has no words for these two; the reason stays in last_error.
    op.execute(
        "UPDATE notification_log SET status = CASE status WHEN 'sending' THEN 'retrying' ELSE 'dead' END "
        "WHERE status IN ('sending', 'skipped')"
    )
    op.execute(
        "ALTER TABLE notification_log DROP COLUMN first_attempt_at, ADD CONSTRAINT notification_log_status_check "
        "CHECK (status IN ('queued', 'sent', 'retrying', 'dead'))"
    )
    op.execute("ALTER TABLE tenants DROP COLUMN owner_booking_emails")
    op.execute("ALTER TABLE bookings DROP COLUMN email_customer, DROP COLUMN contact_email")
    op.execute("DROP FUNCTION IF EXISTS outbox_mark_failed(uuid, uuid, text, double precision)")
    op.execute("DROP FUNCTION IF EXISTS outbox_mark_delivered(uuid, uuid)")
    op.execute("DROP FUNCTION IF EXISTS outbox_claim(integer, integer)")
    op.execute("DROP TABLE IF EXISTS outbox_deliveries")
    op.execute("DROP POLICY IF EXISTS outbox_relay_read ON outbox_events")
    op.execute("REVOKE ALL ON outbox_events FROM outbox_relay")
    op.execute("REVOKE USAGE ON SCHEMA public FROM outbox_relay, maintenance")
    op.execute("DROP INDEX IF EXISTS outbox_events_created")
    op.execute("ALTER TABLE outbox_events ADD COLUMN published_at timestamptz")
    op.execute("CREATE INDEX outbox_events_unpublished ON outbox_events (created_at) WHERE published_at IS NULL")
