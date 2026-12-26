"""When an automated message may be sent, and why not.

check_booking and check_summary run twice for each message: when n8n asks for it
(service.py), and again before every attempt to send it (emails.py), because the
booking, the switches and the clock may have moved in between.

| Kind           | Due                                         | Not after                     |
| reminder       | 24 h before the visit                       | 2 h before the visit          |
| review_request | 2 h after the booking was marked completed  | 7 days after the visit's end  |
| no_show        | 09:00 the morning after it was marked       | 7 days after the visit's end  |
| daily_summary  | 08:00                                       | 12:00 the same day            |

The two follow-ups are never sent between 21:00 and 09:00. All clock times are
the business's; the arithmetic is in SQL (migration 0015), shared with the due
lists, so a listed message is not refused as "too early".
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..booking import emails as booking_emails
from ..booking.customers import can_email_customers
from ..booking.limits import CUSTOMER_EMAILS_PER_ADDRESS
from ..booking.service import BookingView
from . import unsubscribe

REMINDER = "reminder"
REVIEW_REQUEST = "review_request"
NO_SHOW = "no_show"
DAILY_SUMMARY = "daily_summary"
BOOKING_KINDS = (REMINDER, REVIEW_REQUEST, NO_SHOW)
FOLLOW_UPS = (REVIEW_REQUEST, NO_SHOW)
KINDS = (*BOOKING_KINDS, DAILY_SUMMARY)

STATUS_FOR = {REMINDER: "confirmed", REVIEW_REQUEST: "completed", NO_SHOW: "no_show"}

REMIND_BEFORE = timedelta(hours=24)
REMIND_AT_LEAST = timedelta(hours=2)
FOLLOW_UP_WITHIN = timedelta(days=7)
REVIEW_EVERY = timedelta(days=90)
SUMMARY_FROM, SUMMARY_UNTIL = 8, 12  # local hours
UNMARKED_DAYS = 7  # as on the dashboard's Today screen

# Why a message is refused. The FINAL ones cannot go away, so they are stored: the
# message leaves the due list and a repeat gets the same answer. The others describe
# the moment (a switch, the clock, a limit) and are decided afresh each time.
SWITCHED_OFF = "switched_off"  # now, or when the booking was marked
WRONG_STATUS = "wrong_status"
TOO_EARLY = "too_early"
TOO_LATE = "too_late"
QUIET_HOURS = "quiet_hours"
NO_CONFIRMED_OWNER = "no_confirmed_owner"
DAILY_LIMIT = "daily_limit_reached"
NO_REVIEW_LINK = "no_review_link"
WRONG_DATE = "wrong_date"
BOOKED_TOO_LATE = "booked_too_late"
EMAILS_OFF = "emails_off_for_booking"
NO_ADDRESS = "no_email_address"
UNSUBSCRIBED = "unsubscribed"
ASKED_RECENTLY = "asked_recently"
ALREADY_REBOOKED = "already_rebooked"
NOTHING_TO_REPORT = "nothing_to_report"
FINAL = frozenset(
    {BOOKED_TOO_LATE, EMAILS_OFF, NO_ADDRESS, UNSUBSCRIBED, ASKED_RECENTLY, ALREADY_REBOOKED, NOTHING_TO_REPORT}
)


@dataclass(frozen=True)
class Refusal:
    reason: str
    until: datetime | None = None  # for too_early and quiet_hours: when it may be sent

    @property
    def final(self) -> bool:
        return self.reason in FINAL


def check_booking(
    s: Session, kind: str, booking: BookingView, business, now: datetime, message_id: uuid.UUID | None = None
) -> Refusal | None:
    """None if this message may be sent now. message_id: the message itself, when it already exists.

    For a review request the caller must hold the customer's row lock (lock_customer),
    or two bookings of one customer could both pass the 90-day check."""
    if booking.status != STATUS_FOR[kind]:
        return Refusal(WRONG_STATUS)
    refusal = _reminder_time(booking, business, now) if kind == REMINDER else _follow_up_time(s, kind, booking, business, now)
    if refusal:
        return refusal
    if not booking.email_customer:
        return Refusal(EMAILS_OFF)
    to = booking_emails.customer_address(booking)
    if to is None:
        return Refusal(NO_ADDRESS)
    if kind in FOLLOW_UPS and unsubscribe.is_unsubscribed(s, to):
        return Refusal(UNSUBSCRIBED)
    if kind == REVIEW_REQUEST and _asked_recently(s, booking.customer_id, now, message_id):
        return Refusal(ASKED_RECENTLY)
    if kind == NO_SHOW and _has_upcoming(s, booking.customer_id, now):
        return Refusal(ALREADY_REBOOKED)
    if kind == REVIEW_REQUEST and not business.review_link:
        return Refusal(NO_REVIEW_LINK)
    if not can_email_customers(s):
        return Refusal(NO_CONFIRMED_OWNER)
    if booking_emails.limit_reached(CUSTOMER_EMAILS_PER_ADDRESS, to):
        return Refusal(DAILY_LIMIT)
    return None


def _reminder_time(booking: BookingView, business, now: datetime) -> Refusal | None:
    if not business.reminder_emails:
        return Refusal(SWITCHED_OFF)
    due = booking.start_at - REMIND_BEFORE
    if booking.created_at > due:
        return Refusal(BOOKED_TOO_LATE)
    if now < due:
        return Refusal(TOO_EARLY, due)
    if now > booking.start_at - REMIND_AT_LEAST:
        return Refusal(TOO_LATE)
    return None


def _follow_up_time(s: Session, kind: str, booking: BookingView, business, now: datetime) -> Refusal | None:
    since = business.review_requests_since if kind == REVIEW_REQUEST else business.no_show_emails_since
    marked = booking.status_changed_at
    if since is None or marked is None or marked < since:
        return Refusal(SWITCHED_OFF)
    if booking.end_at <= now - FOLLOW_UP_WITHIN:
        return Refusal(TOO_LATE)
    due, allowed = s.execute(
        text("SELECT follow_up_due_at(:kind, :marked, :tz), follow_up_allowed_at(:now, :tz)"),
        {"kind": kind, "marked": marked, "now": now, "tz": business.timezone},
    ).one()
    if now < due:
        return Refusal(TOO_EARLY, due)
    if allowed != now:
        return Refusal(QUIET_HOURS, allowed)
    return None


def lock_customer(s: Session, customer_id: uuid.UUID) -> None:
    s.execute(text("SELECT 1 FROM customers WHERE id = :c FOR NO KEY UPDATE"), {"c": customer_id})


def _asked_recently(s: Session, customer_id: uuid.UUID, now: datetime, message_id: uuid.UUID | None) -> bool:
    """Has this customer been asked in the last 90 days? A request the worker dropped reached nobody."""
    return s.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM automated_messages m "
            "JOIN bookings b ON b.tenant_id = m.tenant_id AND b.id = m.booking_id "
            "WHERE b.customer_id = :c AND m.kind = 'review_request' AND m.status = 'accepted' "
            "AND m.dropped_at IS NULL AND m.created_at > :since AND m.id IS DISTINCT FROM CAST(:self AS uuid))"
        ),
        {"c": customer_id, "since": now - REVIEW_EVERY, "self": message_id},
    ).scalar_one()


def _has_upcoming(s: Session, customer_id: uuid.UUID, now: datetime) -> bool:
    return s.execute(
        text("SELECT EXISTS (SELECT 1 FROM bookings WHERE customer_id = :c AND status = 'confirmed' AND start_at > :now)"),
        {"c": customer_id, "now": now},
    ).scalar_one()


# --- daily summary ------------------------------------------------------------------------

def check_summary(s: Session, local_date: date, business, now: datetime) -> Refusal | None:
    if not business.daily_summary_emails:
        return Refusal(SWITCHED_OFF)
    local = now.astimezone(ZoneInfo(business.timezone))
    if local.date() != local_date:
        return Refusal(WRONG_DATE)
    if local.hour < SUMMARY_FROM:
        return Refusal(TOO_EARLY)
    if local.hour >= SUMMARY_UNTIL:
        return Refusal(TOO_LATE)
    if not booking_emails.confirmed_owners(s):
        return Refusal(NO_CONFIRMED_OWNER)
    return None


def summary_counts(s: Session, local_date: date, business, now: datetime) -> tuple[int, int]:
    """(bookings today that are not cancelled, visits of the last 7 days still not marked)."""
    row = s.execute(
        text(
            """
            WITH day AS (
                SELECT CAST(:day AS date)::timestamp AT TIME ZONE CAST(:tz AS text) AS starts,
                       (CAST(:day AS date) + 1)::timestamp AT TIME ZONE CAST(:tz AS text) AS ends,
                       (CAST(:day AS date) - CAST(:back AS integer))::timestamp AT TIME ZONE CAST(:tz AS text) AS earliest
            )
            SELECT count(*) FILTER (WHERE b.status <> 'cancelled' AND b.start_at >= day.starts) AS today,
                   count(*) FILTER (WHERE b.status = 'confirmed' AND b.end_at <= :now) AS not_marked
            FROM bookings b JOIN day ON b.start_at >= day.earliest AND b.start_at < day.ends
            WHERE b.tenant_id = app_current_tenant()
            """
        ),
        {"day": local_date, "tz": business.timezone, "now": now, "back": UNMARKED_DAYS},
    ).one()
    return row.today, row.not_marked
