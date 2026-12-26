"""Automated messages: due lists, one message per booking and kind, unsubscribes, the service credential

Revision ID: 0015
Revises: 0014

Phase 4b-1. n8n (4b-2) polls "what is due?" and asks for each message; every
rule stays here and in app/automation.

automated_messages holds one row per booking and kind, or per business and local
date for the daily summary. The unique constraints are what makes a duplicate
request harmless. A row is an answer that will not change: accepted, or refused
for a reason that cannot go away. No personal data.

email_unsubscribes: who no longer wants review and no-show emails from a
business, as the SHA-256 of the mailbox.

service_credentials: the hashed token of the internal API's caller. app_user
cannot read or write it; it can only ask automation_check_credential about one
hash. New ones are made by the owner (python -m app.automation.credential).

The due lists cross tenants, which RLS forbids. As in 0011 and 0014, SECURITY
DEFINER functions owned by a narrow role, automation, are the only way around
it. They return ids and dates, and use the database's own clock.

follow_up_allowed_at and follow_up_due_at are plain functions without access to
any table. The due lists and app/automation/rules.py share them, so "due" means
the same in both.
"""
from alembic import op

revision = "0015"
down_revision = "0014"

_SETTINGS = "SECURITY DEFINER SET search_path = public, pg_temp"

PURE = {
    # Never between 21:00 and 09:00 on the business's clock: the time itself, or the next 09:00.
    "follow_up_allowed_at(timestamptz, text)": """
        CREATE FUNCTION follow_up_allowed_at(p_at timestamptz, p_tz text)
        RETURNS timestamptz LANGUAGE sql STABLE SET search_path = public, pg_temp
        AS $$
            SELECT CASE
                WHEN local::time < time '09:00' THEN (local::date + time '09:00') AT TIME ZONE p_tz
                WHEN local::time >= time '21:00' THEN (local::date + 1 + time '09:00') AT TIME ZONE p_tz
                ELSE p_at
            END
            FROM (SELECT p_at AT TIME ZONE p_tz AS local) t
        $$
    """,
    # From when the booking was marked: a no-show at 09:00 the next morning, a review request after 2 hours.
    "follow_up_due_at(text, timestamptz, text)": """
        CREATE FUNCTION follow_up_due_at(p_kind text, p_marked timestamptz, p_tz text)
        RETURNS timestamptz LANGUAGE sql STABLE SET search_path = public, pg_temp
        AS $$
            SELECT CASE p_kind
                WHEN 'no_show' THEN ((p_marked AT TIME ZONE p_tz)::date + 1 + time '09:00') AT TIME ZONE p_tz
                WHEN 'review_request' THEN follow_up_allowed_at(p_marked + interval '2 hours', p_tz)
            END
        $$
    """,
}


def _due_follow_ups(kind: str, status: str, since: str) -> str:
    return f"""
        SELECT b.id AS id, b.tenant_id, b.id AS booking_id
        FROM bookings b JOIN tenants t ON t.id = b.tenant_id
        WHERE b.status = '{status}' AND b.status_changed_at >= t.{since}
          AND b.end_at > now() - interval '7 days'
          AND follow_up_due_at('{kind}', b.status_changed_at, t.timezone) <= now()
          AND follow_up_allowed_at(now(), t.timezone) = now()
          AND NOT EXISTS (SELECT 1 FROM automated_messages m
                          WHERE m.tenant_id = b.tenant_id AND m.booking_id = b.id AND m.kind = '{kind}')
    """


DUE = {
    "automation_due_reminders": """
        SELECT b.id AS id, b.tenant_id, b.id AS booking_id
        FROM bookings b JOIN tenants t ON t.id = b.tenant_id
        WHERE b.status = 'confirmed' AND t.reminder_emails
          AND b.start_at BETWEEN now() + interval '2 hours' AND now() + interval '24 hours'
          AND b.created_at <= b.start_at - interval '24 hours'
          AND NOT EXISTS (SELECT 1 FROM automated_messages m
                          WHERE m.tenant_id = b.tenant_id AND m.booking_id = b.id AND m.kind = 'reminder')
    """,
    "automation_due_review_requests": _due_follow_ups("review_request", "completed", "review_requests_since"),
    "automation_due_no_shows": _due_follow_ups("no_show", "no_show", "no_show_emails_since"),
}


def _lock_down(signature: str) -> None:
    op.execute(f"ALTER FUNCTION {signature} OWNER TO automation")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def _tenant_table(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON {table} "
        "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
    )


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'automation') THEN
            RAISE EXCEPTION 'role automation is missing: run infra/postgres/roles.sql as a superuser first';
          END IF;
        END $$
        """
    )

    # --- settings and bookings ----------------------------------------------------------
    # *_since: when the switch was turned on, NULL = off. Bookings marked before that get
    # nothing, so switching on never mails a backlog.
    op.execute(
        "ALTER TABLE tenants ADD COLUMN reminder_emails boolean NOT NULL DEFAULT true, "
        "ADD COLUMN daily_summary_emails boolean NOT NULL DEFAULT true, "
        "ADD COLUMN review_requests_since timestamptz, "
        "ADD COLUMN no_show_emails_since timestamptz, "
        "ADD COLUMN review_link text CONSTRAINT tenants_review_link "
        "CHECK (review_link ~ '^https://[^/[:space:]@]' AND char_length(review_link) <= 500), "
        "ADD CONSTRAINT tenants_review_needs_link CHECK (review_requests_since IS NULL OR review_link IS NOT NULL)"
    )
    # NULL for bookings marked before this migration: they never become due.
    op.execute("ALTER TABLE bookings ADD COLUMN status_changed_at timestamptz")
    op.execute("GRANT UPDATE (status_changed_at) ON bookings TO app_user")
    op.execute("CREATE INDEX bookings_upcoming ON bookings (start_at) WHERE status = 'confirmed'")
    op.execute("CREATE INDEX bookings_marked ON bookings (status, end_at) WHERE status IN ('completed', 'no_show')")

    # --- automated_messages ----------------------------------------------------------------
    # attempted_at: the provider may have it. dropped_at: accepted, but the worker found it
    # was no longer right, so nobody got it.
    op.execute(
        """
        CREATE TABLE automated_messages (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('reminder', 'review_request', 'no_show', 'daily_summary')),
            booking_id uuid,
            local_date date,
            status text NOT NULL CHECK (status IN ('accepted', 'refused')),
            reason text,
            bookings_today integer,
            not_marked integer,
            attempted_at timestamptz,
            dropped_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT automated_messages_once_per_booking UNIQUE (tenant_id, booking_id, kind),
            CONSTRAINT automated_messages_once_per_day UNIQUE (tenant_id, local_date),
            FOREIGN KEY (tenant_id, booking_id) REFERENCES bookings (tenant_id, id) ON DELETE CASCADE,
            CONSTRAINT automated_messages_subject CHECK (
                CASE WHEN kind = 'daily_summary'
                    THEN booking_id IS NULL AND local_date IS NOT NULL
                    ELSE booking_id IS NOT NULL AND local_date IS NULL AND bookings_today IS NULL AND not_marked IS NULL
                END
            ),
            CONSTRAINT automated_messages_reason CHECK ((status = 'refused') = (reason IS NOT NULL))
        )
        """
    )
    _tenant_table("automated_messages")
    op.execute("GRANT SELECT ON automated_messages TO app_user")
    op.execute(
        "GRANT INSERT (tenant_id, kind, booking_id, local_date, status, reason, bookings_today, not_marked) "
        "ON automated_messages TO app_user"
    )
    op.execute("GRANT UPDATE (attempted_at, dropped_at) ON automated_messages TO app_user")

    # --- email_unsubscribes ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE email_unsubscribes (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            mailbox_hash text NOT NULL CHECK (mailbox_hash ~ '^[0-9a-f]{64}$'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT email_unsubscribes_once UNIQUE (tenant_id, mailbox_hash)
        )
        """
    )
    _tenant_table("email_unsubscribes")
    op.execute("GRANT SELECT ON email_unsubscribes TO app_user")
    op.execute("GRANT INSERT (tenant_id, mailbox_hash) ON email_unsubscribes TO app_user")

    # --- service_credentials -------------------------------------------------------------------
    # Belongs to no tenant. RLS without a policy for app_user, and no grant either.
    op.execute(
        """
        CREATE TABLE service_credentials (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            token_hash text NOT NULL UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz,
            revoked_at timestamptz,
            last_used_at timestamptz
        )
        """
    )
    op.execute("ALTER TABLE service_credentials ENABLE ROW LEVEL SECURITY")

    # --- outbox --------------------------------------------------------------------------------
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type CHECK (event_type IN "
        "('booking.created', 'booking.cancelled', 'booking.completed', 'booking.no_show', "
        "'member.invited', 'member.joined', 'member.removed', 'message.requested'))"
    )
    op.execute("ALTER TABLE outbox_deliveries DROP CONSTRAINT outbox_deliveries_target")
    op.execute(
        "ALTER TABLE outbox_deliveries ADD CONSTRAINT outbox_deliveries_target "
        "CHECK (target IN ('email.customer', 'email.owners', 'email.automation'))"
    )

    # --- the automation role ---------------------------------------------------------------------
    for signature, sql in PURE.items():
        op.execute(sql)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user, automation")
    op.execute("GRANT USAGE ON SCHEMA public TO automation")
    op.execute(
        "GRANT SELECT (id, timezone, reminder_emails, daily_summary_emails, review_requests_since, "
        "no_show_emails_since) ON tenants TO automation"
    )
    op.execute(
        "GRANT SELECT (id, tenant_id, status, start_at, end_at, created_at, status_changed_at) ON bookings TO automation"
    )
    op.execute("GRANT SELECT (tenant_id, kind, booking_id, local_date) ON automated_messages TO automation")
    op.execute("GRANT SELECT (id, token_hash, expires_at, revoked_at, last_used_at) ON service_credentials TO automation")
    op.execute("GRANT UPDATE (last_used_at) ON service_credentials TO automation")
    for table in ("tenants", "bookings", "automated_messages", "service_credentials"):
        op.execute(f"CREATE POLICY automation_read ON {table} FOR SELECT TO automation USING (true)")
    op.execute(
        "CREATE POLICY automation_update ON service_credentials FOR UPDATE TO automation USING (true) WITH CHECK (true)"
    )

    # Pages by id, not by time: a message that stays refused cannot block the ones behind it.
    for name, query in DUE.items():
        op.execute(
            f"""
            CREATE FUNCTION {name}(p_limit integer, p_after uuid)
            RETURNS TABLE (tenant_id uuid, booking_id uuid)
            LANGUAGE sql STABLE {_SETTINGS}
            AS $$
                SELECT q.tenant_id, q.booking_id FROM ({query}) q
                WHERE p_after IS NULL OR q.id > p_after
                ORDER BY q.id LIMIT least(p_limit, 500)
            $$
            """
        )
        _lock_down(f"{name}(integer, uuid)")
    op.execute(
        f"""
        CREATE FUNCTION automation_due_summaries(p_limit integer, p_after uuid)
        RETURNS TABLE (tenant_id uuid, local_date date)
        LANGUAGE sql STABLE {_SETTINGS}
        AS $$
            SELECT t.id, (now() AT TIME ZONE t.timezone)::date
            FROM tenants t
            WHERE t.daily_summary_emails AND (p_after IS NULL OR t.id > p_after)
              AND (now() AT TIME ZONE t.timezone)::time >= time '08:00'
              AND (now() AT TIME ZONE t.timezone)::time < time '12:00'
              AND NOT EXISTS (SELECT 1 FROM automated_messages m
                              WHERE m.tenant_id = t.id AND m.local_date = (now() AT TIME ZONE t.timezone)::date)
            ORDER BY t.id LIMIT least(p_limit, 500)
        $$
        """
    )
    _lock_down("automation_due_summaries(integer, uuid)")
    # last_used_at to the hour: enough to see that nobody uses an old credential any more.
    op.execute(
        f"""
        CREATE FUNCTION automation_check_credential(p_token_hash text)
        RETURNS uuid
        LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH found AS (
                SELECT c.id FROM service_credentials c
                WHERE c.token_hash = p_token_hash AND c.revoked_at IS NULL
                  AND (c.expires_at IS NULL OR c.expires_at > now())
            ), used AS (
                UPDATE service_credentials c SET last_used_at = now() FROM found
                WHERE c.id = found.id AND (c.last_used_at IS NULL OR c.last_used_at < now() - interval '1 hour')
            )
            SELECT id FROM found
        $$
        """
    )
    _lock_down("automation_check_credential(text)")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS automation_check_credential(text)")
    for name in ("automation_due_summaries", *DUE):
        op.execute(f"DROP FUNCTION IF EXISTS {name}(integer, uuid)")
    for table in ("tenants", "bookings"):
        op.execute(f"DROP POLICY IF EXISTS automation_read ON {table}")
        op.execute(f"REVOKE ALL ON {table} FROM automation")
    for signature in reversed(PURE):
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("REVOKE USAGE ON SCHEMA public FROM automation")
    # Messages asked for but not yet sent are lost; 0014 has no words for them.
    op.execute("DELETE FROM outbox_events WHERE event_type = 'message.requested'")
    op.execute("ALTER TABLE outbox_deliveries DROP CONSTRAINT outbox_deliveries_target")
    op.execute(
        "ALTER TABLE outbox_deliveries ADD CONSTRAINT outbox_deliveries_target "
        "CHECK (target IN ('email.customer', 'email.owners'))"
    )
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type CHECK (event_type IN "
        "('booking.created', 'booking.cancelled', 'booking.completed', 'booking.no_show', "
        "'member.invited', 'member.joined', 'member.removed'))"
    )
    op.execute("DROP TABLE IF EXISTS service_credentials")
    op.execute("DROP TABLE IF EXISTS email_unsubscribes")
    op.execute("DROP TABLE IF EXISTS automated_messages")
    op.execute("DROP INDEX IF EXISTS bookings_marked")
    op.execute("DROP INDEX IF EXISTS bookings_upcoming")
    op.execute("ALTER TABLE bookings DROP COLUMN status_changed_at")
    op.execute(
        "ALTER TABLE tenants DROP CONSTRAINT tenants_review_needs_link, DROP COLUMN review_link, "
        "DROP COLUMN no_show_emails_since, DROP COLUMN review_requests_since, "
        "DROP COLUMN daily_summary_emails, DROP COLUMN reminder_emails"
    )
