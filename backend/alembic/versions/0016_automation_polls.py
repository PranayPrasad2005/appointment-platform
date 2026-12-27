"""Dead man's switch for the automation: when each due list was last read, and the alarms about it

Revision ID: 0016
Revises: 0015

Phase 4b-2. n8n polls four due lists. If it stops, nothing fails: emails just
stay away. So the internal API records every complete poll, and the publisher
process looks once a minute for a kind that has gone quiet.

automation_polls: one row per kind, made by its first poll, so the switch is off
until then. silent_since is set while an outage has been reported.

automation_alarms: one row per email to the operator, with all the kinds found in
one check. The row is committed before the email is queued and marked after it, so
a crash anywhere in between queues the same id with the same content again, which
the email worker recognises.

Neither table belongs to a tenant or holds personal data. app_user has no access
to them, only to four functions owned by the role automation (as in 0015). How
long a kind may be silent is decided here, like the retention periods in 0014.
"""
from alembic import op

revision = "0016"
down_revision = "0015"

_SETTINGS = "SECURITY DEFINER SET search_path = public, pg_temp"
_KINDS = "('reminder', 'review_request', 'no_show', 'daily_summary')"
# Reminders are polled every 5 minutes, the others every 15 (infra/n8n/workflows).
_OLDEST = "now() - CASE kind WHEN 'reminder' THEN interval '30 minutes' ELSE interval '60 minutes' END"

FUNCTIONS = {
    "automation_record_poll(text)": f"""
        CREATE FUNCTION automation_record_poll(p_kind text)
        RETURNS void LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            INSERT INTO automation_polls AS p (kind, last_ok_at) VALUES (p_kind, now())
            ON CONFLICT (kind) DO UPDATE SET last_ok_at = greatest(p.last_ok_at, excluded.last_ok_at)
        $$
    """,
    # Everything found in one check becomes one alarm. FOR UPDATE makes several publishers take
    # turns: the second one waits, looks at the rows again and finds them already reported.
    # Someone who polled once and went quiet again has not recovered: the outage goes on.
    "automation_raise_alarms(boolean)": f"""
        CREATE FUNCTION automation_raise_alarms(p_report_silence boolean)
        RETURNS void LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$
            DELETE FROM automation_alarms WHERE queued_at < now() - interval '30 days';

            WITH back AS (
                SELECT kind, silent_since, last_ok_at FROM automation_polls
                WHERE last_ok_at > silent_since AND last_ok_at >= {_OLDEST}
                ORDER BY kind FOR UPDATE
            ), cleared AS (
                UPDATE automation_polls p SET silent_since = NULL FROM back WHERE p.kind = back.kind
            )
            INSERT INTO automation_alarms (event, kinds)
            SELECT 'recovered', jsonb_agg(jsonb_build_object('kind', kind, 'since', silent_since, 'back', last_ok_at))
            FROM back HAVING count(*) > 0;

            WITH quiet AS (
                SELECT kind, last_ok_at FROM automation_polls
                WHERE p_report_silence AND silent_since IS NULL AND last_ok_at < {_OLDEST}
                ORDER BY kind FOR UPDATE
            ), noted AS (
                UPDATE automation_polls p SET silent_since = p.last_ok_at FROM quiet WHERE p.kind = quiet.kind
            )
            INSERT INTO automation_alarms (event, kinds)
            SELECT 'silent', jsonb_agg(jsonb_build_object('kind', kind, 'since', last_ok_at))
            FROM quiet HAVING count(*) > 0;
        $$
    """,
    "automation_pending_alarms()": f"""
        CREATE FUNCTION automation_pending_alarms()
        RETURNS TABLE (id uuid, event text, kinds jsonb) LANGUAGE sql STABLE {_SETTINGS}
        AS $$
            SELECT a.id, a.event, a.kinds FROM automation_alarms a WHERE a.queued_at IS NULL
            ORDER BY a.created_at, a.event
        $$
    """,
    "automation_alarm_queued(uuid)": f"""
        CREATE FUNCTION automation_alarm_queued(p_id uuid)
        RETURNS void LANGUAGE sql VOLATILE {_SETTINGS}
        AS $$ UPDATE automation_alarms SET queued_at = now() WHERE id = p_id AND queued_at IS NULL $$
    """,
}


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE automation_polls (
            kind text PRIMARY KEY CHECK (kind IN {_KINDS}),
            last_ok_at timestamptz NOT NULL,
            silent_since timestamptz
        )
        """
    )
    op.execute(
        """
        CREATE TABLE automation_alarms (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            event text NOT NULL CHECK (event IN ('silent', 'recovered')),
            kinds jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            queued_at timestamptz
        )
        """
    )
    for table in ("automation_polls", "automation_alarms"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY automation_all ON {table} TO automation USING (true) WITH CHECK (true)")
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO automation")
    op.execute("GRANT DELETE ON automation_alarms TO automation")
    for signature, sql in FUNCTIONS.items():
        op.execute(sql)
        op.execute(f"ALTER FUNCTION {signature} OWNER TO automation")
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO app_user")


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("DROP TABLE IF EXISTS automation_alarms")
    op.execute("DROP TABLE IF EXISTS automation_polls")
