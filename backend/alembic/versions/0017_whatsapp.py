"""WhatsApp: raw webhook events, numbers, contacts, conversations, messages

Revision ID: 0017
Revises: 0016

Phase 5a. Every number belongs to one business, and the number that received a
message decides whose it is.

whatsapp_events holds webhooks as Meta sent them. Until one is read it belongs to
no business, so it has no tenant_id and app_user has no access to it, only to
functions owned by the role whatsapp_intake (as in 0011 and 0014). Raw events
are deleted after 7 days, ignored ones after 1 day.

Everything else is ordinary tenant data under RLS:
- whatsapp_numbers: made by the operator (python -m app.whatsapp.numbers), so
  app_user may only read its own. A released number keeps its row. It replaces
  tenants.whatsapp_phone_id (0001), which was never used.
- whatsapp_contacts: a WhatsApp user as one business knows them, by Meta's
  business-scoped user id, by phone, or both. When Meta says that an id changed,
  the old row stays and points to the new one (replaced_by).
- whatsapp_contact_phones: every phone a contact ever had. Phone numbers are
  reassigned; this is how a new owner is recognised as somebody else.
- conversations, messages: for every channel, later also voice.
"""
from alembic import op

revision = "0017"
down_revision = "0016"

_SETTINGS = "SECURITY DEFINER SET search_path = public, pg_temp"
TENANT_TABLES = ("whatsapp_numbers", "whatsapp_contacts", "whatsapp_contact_phones", "conversations", "messages")
EVENT_TYPES = (
    "'booking.created', 'booking.cancelled', 'booking.completed', 'booking.no_show', "
    "'member.invited', 'member.joined', 'member.removed', 'message.requested'"
)
TARGETS = "'email.customer', 'email.owners', 'email.automation'"

FUNCTIONS = {
    # The same body twice is one event: Meta repeats what it thinks we did not get.
    "whatsapp_store_event(bytea)": f"""
        CREATE FUNCTION whatsapp_store_event(p_body bytea)
        RETURNS boolean LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH stored AS (
                INSERT INTO whatsapp_events (body_hash, body) VALUES (encode(sha256(p_body), 'hex'), p_body)
                ON CONFLICT (body_hash) DO NOTHING RETURNING id
            )
            SELECT EXISTS (SELECT 1 FROM stored)
        $$
    """,
    # Like outbox_claim: next_attempt_at is also the lease, and the attempt counts at the claim.
    "whatsapp_claim_events(integer, integer)": f"""
        CREATE FUNCTION whatsapp_claim_events(p_limit integer, p_lease_seconds integer)
        RETURNS TABLE (id uuid, body bytea, attempts integer, claim_token uuid)
        LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH due AS MATERIALIZED (
                SELECT q.id FROM whatsapp_events q
                WHERE q.status = 'pending' AND q.next_attempt_at <= now()
                ORDER BY q.next_attempt_at, q.received_at
                LIMIT least(p_limit, 100)
                FOR UPDATE SKIP LOCKED
            )
            UPDATE whatsapp_events e
            SET attempts = e.attempts + 1, claim_token = gen_random_uuid(), updated_at = now(),
                next_attempt_at = now() + make_interval(secs => greatest(1, least(p_lease_seconds, 600)))
            FROM due WHERE e.id = due.id
            RETURNING e.id, e.body, e.attempts, e.claim_token
        $$
    """,
    "whatsapp_finish_event(uuid, uuid, text, text, double precision)": f"""
        CREATE FUNCTION whatsapp_finish_event(
            p_id uuid, p_token uuid, p_status text, p_error text, p_retry_seconds double precision)
        RETURNS boolean LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH done AS (
                UPDATE whatsapp_events e
                SET status = p_status, last_error = left(p_error, 200), claim_token = NULL, updated_at = now(),
                    next_attempt_at = now() + make_interval(secs => coalesce(p_retry_seconds, 0))
                WHERE e.id = p_id AND e.claim_token = p_token AND e.status = 'pending'
                RETURNING e.id
            )
            SELECT EXISTS (SELECT 1 FROM done)
        $$
    """,
    # Meta's times have whole seconds, so assigned_at is given in whole seconds too.
    "whatsapp_tenant_for_number(text)": f"""
        CREATE FUNCTION whatsapp_tenant_for_number(p_phone_number_id text)
        RETURNS TABLE (tenant_id uuid, number_id uuid, assigned_at timestamptz)
        LANGUAGE sql STABLE {_SETTINGS}
        AS $$
            SELECT n.tenant_id, n.id, date_trunc('second', n.assigned_at) FROM whatsapp_numbers n
            WHERE n.phone_number_id = p_phone_number_id AND n.released_at IS NULL
        $$
    """,
}


def _lock_down(signature: str, owner: str) -> None:
    op.execute(f"ALTER FUNCTION {signature} OWNER TO {owner}")
    op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def _outbox_checks(event_types: str, targets: str) -> None:
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type")
    op.execute(
        f"ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type CHECK (event_type IN ({event_types}))"
    )
    op.execute("ALTER TABLE outbox_deliveries DROP CONSTRAINT outbox_deliveries_target")
    op.execute(f"ALTER TABLE outbox_deliveries ADD CONSTRAINT outbox_deliveries_target CHECK (target IN ({targets}))")


def upgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'whatsapp_intake') THEN
            RAISE EXCEPTION 'role whatsapp_intake is missing: run infra/postgres/roles.sql as a superuser first';
          END IF;
        END $$
        """
    )

    # --- raw events ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE whatsapp_events (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            body_hash text NOT NULL UNIQUE,
            body bytea NOT NULL,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'ignored', 'dead')),
            attempts integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            claim_token uuid,
            last_error text,
            received_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX whatsapp_events_due ON whatsapp_events (next_attempt_at) WHERE status = 'pending'")
    op.execute("CREATE INDEX whatsapp_events_received ON whatsapp_events (received_at)")
    op.execute("ALTER TABLE whatsapp_events ENABLE ROW LEVEL SECURITY")

    # --- numbers ---------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE whatsapp_numbers (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            phone_number_id text NOT NULL CHECK (phone_number_id ~ '^[0-9]{5,30}$'),
            assigned_at timestamptz NOT NULL DEFAULT now(),
            released_at timestamptz,
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX whatsapp_numbers_active ON whatsapp_numbers (phone_number_id) WHERE released_at IS NULL")
    op.execute("CREATE UNIQUE INDEX whatsapp_numbers_tenant ON whatsapp_numbers (tenant_id) WHERE released_at IS NULL")

    # --- contacts --------------------------------------------------------------------
    # link_state is computed, so it cannot disagree with the two ids.
    op.execute(
        """
        CREATE TABLE whatsapp_contacts (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            user_id text CHECK (char_length(user_id) <= 200),
            phone text CHECK (phone ~ '^\\+[0-9]{6,15}$'),
            customer_id uuid,
            suggested_customer_id uuid,
            link_state text NOT NULL GENERATED ALWAYS AS (
                CASE WHEN customer_id IS NOT NULL THEN 'linked'
                     WHEN suggested_customer_id IS NOT NULL THEN 'confirm' ELSE 'none' END) STORED,
            replaced_by uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT whatsapp_contacts_known CHECK (
                user_id IS NOT NULL OR phone IS NOT NULL OR replaced_by IS NOT NULL),
            CONSTRAINT whatsapp_contacts_one_link CHECK (customer_id IS NULL OR suggested_customer_id IS NULL),
            FOREIGN KEY (tenant_id, customer_id) REFERENCES customers (tenant_id, id) ON DELETE SET NULL (customer_id),
            FOREIGN KEY (tenant_id, suggested_customer_id) REFERENCES customers (tenant_id, id)
                ON DELETE SET NULL (suggested_customer_id),
            FOREIGN KEY (tenant_id, replaced_by) REFERENCES whatsapp_contacts (tenant_id, id)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX whatsapp_contacts_user ON whatsapp_contacts (tenant_id, user_id)")
    op.execute("CREATE UNIQUE INDEX whatsapp_contacts_phone ON whatsapp_contacts (tenant_id, phone)")
    # A customer is one WhatsApp user at a time.
    op.execute("CREATE UNIQUE INDEX whatsapp_contacts_customer ON whatsapp_contacts (tenant_id, customer_id)")
    op.execute("CREATE INDEX whatsapp_contacts_suggested ON whatsapp_contacts (tenant_id, suggested_customer_id)")
    op.execute("CREATE INDEX whatsapp_contacts_replaced ON whatsapp_contacts (tenant_id, replaced_by)")
    op.execute(
        """
        CREATE TABLE whatsapp_contact_phones (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            contact_id uuid NOT NULL,
            phone text NOT NULL,
            first_seen_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            UNIQUE (tenant_id, contact_id, phone),
            FOREIGN KEY (tenant_id, contact_id) REFERENCES whatsapp_contacts (tenant_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX whatsapp_contact_phones_phone ON whatsapp_contact_phones (tenant_id, phone)")

    # --- conversations and messages ----------------------------------------------------
    op.execute(
        """
        CREATE TABLE conversations (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            channel text NOT NULL DEFAULT 'whatsapp' CHECK (channel IN ('whatsapp')),
            number_id uuid NOT NULL,
            contact_id uuid NOT NULL,
            window_expires_at timestamptz,
            last_inbound_at timestamptz,
            last_auto_reply_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT conversations_one UNIQUE (tenant_id, contact_id, number_id),
            FOREIGN KEY (tenant_id, number_id) REFERENCES whatsapp_numbers (tenant_id, id),
            FOREIGN KEY (tenant_id, contact_id) REFERENCES whatsapp_contacts (tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX conversations_number ON conversations (tenant_id, number_id)")
    # event_at: when it was written, by Meta's clock; for ours, when it was queued.
    op.execute(
        """
        CREATE TABLE messages (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            conversation_id uuid NOT NULL,
            direction text NOT NULL CHECK (direction IN ('in', 'out')),
            provider_message_id text CHECK (char_length(provider_message_id) <= 512),
            type text NOT NULL,
            body text,
            status text NOT NULL CHECK (status IN ('received', 'queued', 'sending', 'unknown', 'cancelled',
                                                   'accepted', 'sent', 'failed', 'delivered', 'read')),
            error text CHECK (char_length(error) <= 100),
            attempts integer NOT NULL DEFAULT 0,
            first_attempt_at timestamptz,
            status_at timestamptz,
            pricing_category text,
            pricing_type text,
            event_at timestamptz NOT NULL DEFAULT now(),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (id),
            UNIQUE (tenant_id, id),
            CONSTRAINT messages_provider_id UNIQUE (tenant_id, provider_message_id),
            CONSTRAINT messages_direction CHECK ((direction = 'in') = (status = 'received')),
            FOREIGN KEY (tenant_id, conversation_id) REFERENCES conversations (tenant_id, id)
        )
        """
    )
    op.execute("CREATE INDEX messages_conversation ON messages (tenant_id, conversation_id, event_at)")

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())"
        )
        op.execute(f"GRANT SELECT ON {table} TO app_user")
    op.execute("GRANT INSERT ON whatsapp_contacts, whatsapp_contact_phones, conversations, messages TO app_user")
    op.execute("GRANT DELETE ON whatsapp_contact_phones TO app_user")  # moved when two contacts turn out to be one person
    op.execute(
        "GRANT UPDATE (user_id, phone, customer_id, suggested_customer_id, replaced_by, updated_at) "
        "ON whatsapp_contacts TO app_user"
    )
    op.execute(
        "GRANT UPDATE (contact_id, window_expires_at, last_inbound_at, last_auto_reply_at, updated_at) "
        "ON conversations TO app_user"
    )
    op.execute(
        "GRANT UPDATE (provider_message_id, status, error, attempts, first_attempt_at, status_at, pricing_category, "
        "pricing_type, updated_at) ON messages TO app_user"
    )

    _outbox_checks(EVENT_TYPES + ", 'whatsapp.message_queued'", TARGETS + ", 'whatsapp.send'")

    # --- the narrow roles ----------------------------------------------------------------
    op.execute("GRANT USAGE ON SCHEMA public TO whatsapp_intake")
    op.execute("GRANT SELECT, INSERT, UPDATE ON whatsapp_events TO whatsapp_intake")
    op.execute("CREATE POLICY whatsapp_intake_all ON whatsapp_events TO whatsapp_intake USING (true) WITH CHECK (true)")
    op.execute("GRANT SELECT (id, tenant_id, phone_number_id, assigned_at, released_at) ON whatsapp_numbers TO whatsapp_intake")
    op.execute("CREATE POLICY whatsapp_intake_read ON whatsapp_numbers FOR SELECT TO whatsapp_intake USING (true)")
    for signature, sql in FUNCTIONS.items():
        op.execute(sql)
        _lock_down(signature, "whatsapp_intake")
    op.execute("GRANT SELECT (id, status, received_at), DELETE ON whatsapp_events TO maintenance")
    op.execute("CREATE POLICY maintenance_read ON whatsapp_events FOR SELECT TO maintenance USING (true)")
    op.execute("CREATE POLICY maintenance_delete ON whatsapp_events FOR DELETE TO maintenance USING (true)")
    op.execute(
        f"""
        CREATE FUNCTION cleanup_whatsapp_events(p_limit integer)
        RETURNS integer LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            WITH old AS MATERIALIZED (
                     SELECT x.id FROM whatsapp_events x
                     WHERE x.received_at < now() - interval '7 days'
                        OR (x.status = 'ignored' AND x.received_at < now() - interval '1 day')
                     LIMIT p_limit),
                 gone AS (DELETE FROM whatsapp_events t USING old WHERE t.id = old.id RETURNING t.id)
            SELECT count(*)::integer FROM gone
        $$
        """
    )
    _lock_down("cleanup_whatsapp_events(integer)", "maintenance")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS cleanup_whatsapp_events(integer)")
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("DELETE FROM outbox_events WHERE event_type = 'whatsapp.message_queued'")
    _outbox_checks(EVENT_TYPES, TARGETS)
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("DROP TABLE IF EXISTS whatsapp_events")
    op.execute("REVOKE USAGE ON SCHEMA public FROM whatsapp_intake")
