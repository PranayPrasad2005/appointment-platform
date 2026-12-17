"""outbox_events: allow booking.completed and booking.no_show

Revision ID: 0010
Revises: 0009

Phase 3a. Marking a booking completed or no-show now writes an outbox event,
like creating and cancelling do. Phase 4 uses them: completed triggers a review
request, no_show a follow-up. 0009 named the allowed types in an unnamed CHECK;
it is replaced by a named one with the two new types.
"""
from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type_check")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type CHECK (event_type IN "
        "('booking.created', 'booking.cancelled', 'booking.completed', 'booking.no_show'))"
    )


def downgrade() -> None:
    # Fails while completed or no_show events exist; delete them first.
    op.execute("ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type")
    op.execute(
        "ALTER TABLE outbox_events ADD CONSTRAINT outbox_events_event_type_check "
        "CHECK (event_type IN ('booking.created', 'booking.cancelled'))"
    )
