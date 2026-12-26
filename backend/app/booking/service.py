"""Booking rules: create, cancel, change status. Every function runs in the caller's tenant_session.

The caller owns the transaction: a raised BookingError rolls back everything
this module wrote in it (the booking, its outbox event, its idempotency key,
a consumed manage link). That is what makes "all or nothing" hold.

Who may do what (staff only their own bookings, owners anything) is decided by
the routes and passed in as restrict_staff_id; this module enforces the rules
every caller shares.
"""
import base64
import hashlib
import hmac
import json
import logging
import random
import re
import time as _time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from urllib.parse import quote

from psycopg import errors as pg_errors
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from ..auth.tokens import hash_token, new_opaque_token
from ..config import settings
from . import outbox
from .availability import candidate_staff, find_slots, load_rules, load_service
from .customers import CustomerInput, find_or_create
from .errors import (
    FollowUpSent,
    IdempotencyKeyReused,
    InvalidIdempotencyKey,
    InvalidInput,
    InvalidLink,
    InvalidTransition,
    NotFound,
    SlotTaken,
    SlotUnavailable,
    StaffUnavailable,
    TooLate,
    TryAgain,
)

log = logging.getLogger(__name__)

SOURCES = ("web", "chat", "voice", "staff")
CUSTOMER_SOURCES = ("web", "chat", "voice")  # lead time, horizon and the cancel cutoff bind these
IDEMPOTENCY_TTL = timedelta(hours=24)
SCOPE_DASHBOARD = "booking.create"
SCOPE_PUBLIC = "public.booking.create"
_KEY_PATTERN = re.compile(r"^[\x21-\x7e]{16,128}$")  # printable ASCII, no spaces
RETRYABLE_SQLSTATES = frozenset({"40P01", "40001"})  # deadlock_detected, serialization_failure
MAX_ATTEMPTS = 3
_sleep = _time.sleep  # replaced in tests


def _backoff(attempt: int) -> float:
    """Seconds to wait before retry number `attempt` (1, 2): random, so aborted requests do not retry in step."""
    return random.uniform(0.01, 0.05) * attempt


@dataclass(frozen=True)
class NewBooking:
    service_id: uuid.UUID
    start_at: datetime
    source: str
    staff_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None  # an existing customer (dashboard), or ...
    customer: CustomerInput | None = None  # ... contact details, matched by phone
    note: str | None = None
    # For this booking's emails only; the customer's record is not changed. Without it,
    # the address in the contact details is used.
    contact_email: str | None = None
    email_customer: bool = True

    def fingerprint(self) -> str:
        """SHA-256 of the request, to tell a retry from a different request under the same key."""
        body = {
            "service_id": str(self.service_id),
            "start_at": self.start_at.astimezone(UTC).isoformat(),
            "source": self.source,
            "staff_id": str(self.staff_id) if self.staff_id else None,
            "customer_id": str(self.customer_id) if self.customer_id else None,
            "customer": [self.customer.name, self.customer.phone, self.customer.email] if self.customer else None,
            "note": self.note,
        }
        # Only when used, so a key claimed before these fields existed still matches its retry.
        if self.contact_email:
            body["contact_email"] = self.contact_email
        if not self.email_customer:
            body["email_customer"] = False
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class BookingView:
    id: uuid.UUID
    service_id: uuid.UUID
    service_name: str
    staff_id: uuid.UUID
    staff_name: str
    customer_id: uuid.UUID
    customer_name: str
    customer_phone: str
    customer_email: str | None
    contact_name: str | None
    contact_email: str | None
    email_customer: bool
    customer_note: str | None
    start_at: datetime
    end_at: datetime
    blocks_until: datetime
    status: str
    source: str
    price_minor: int
    currency: str
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    cancelled_at: datetime | None
    cancelled_by: str | None
    cancelled_by_user_id: uuid.UUID | None
    cancel_reason: str | None
    status_changed_at: datetime | None  # when it was last marked completed or no_show
    follow_up_sent: bool  # a review request or no-show email may have gone out: the outcome is final


@dataclass(frozen=True)
class Created:
    booking: BookingView
    replayed: bool  # True: an earlier request with this Idempotency-Key made it
    manage_token: str | None  # raw token for the manage link, when one was asked for


BOOKING_SELECT = """
    SELECT b.id, b.service_id, sv.name AS service_name, b.staff_id, st.name AS staff_name,
           b.customer_id, c.name AS customer_name, c.phone AS customer_phone, c.email AS customer_email,
           b.contact_name, b.contact_email, b.email_customer, b.customer_note, b.start_at, b.end_at, b.blocks_until, b.status, b.source,
           b.price_minor, b.currency, b.created_by_user_id, b.created_at,
           b.cancelled_at, b.cancelled_by, b.cancelled_by_user_id, b.cancel_reason, b.status_changed_at,
           EXISTS (SELECT 1 FROM automated_messages m WHERE m.tenant_id = b.tenant_id AND m.booking_id = b.id
                   AND m.kind IN ('review_request', 'no_show') AND m.attempted_at IS NOT NULL) AS follow_up_sent
    FROM bookings b
    JOIN services sv ON sv.tenant_id = b.tenant_id AND sv.id = b.service_id
    JOIN staff_members st ON st.tenant_id = b.tenant_id AND st.id = b.staff_id
    JOIN customers c ON c.tenant_id = b.tenant_id AND c.id = b.customer_id
"""


def _view(row) -> BookingView:
    return BookingView(**row._mapping)


def get_booking(s: Session, booking_id: uuid.UUID, restrict_staff_id: uuid.UUID | None = None) -> BookingView:
    row = s.execute(
        text(BOOKING_SELECT + " WHERE b.id = :id AND (CAST(:staff AS uuid) IS NULL OR b.staff_id = :staff)"),
        {"id": booking_id, "staff": restrict_staff_id},
    ).first()
    if row is None:
        raise NotFound("booking not found")
    return _view(row)


def _current_tenant(s: Session) -> uuid.UUID:
    return s.execute(text("SELECT app_current_tenant()")).scalar_one()


# --- idempotency ------------------------------------------------------------------

def _claim_key(s: Session, tenant_id, scope: str, key: str, fingerprint: str, now: datetime) -> uuid.UUID | None:
    """Reserve the key for this request, or return the booking an earlier request made with it.

    The INSERT blocks while another transaction holds an uncommitted row for
    the same key, so two concurrent retries cannot both create a booking: the
    second waits, then finds the first one's committed row. If the first rolled
    back, the second's INSERT succeeds and it creates the booking itself.
    """
    if not _KEY_PATTERN.match(key):
        raise InvalidIdempotencyKey
    s.execute(
        text("DELETE FROM idempotency_keys WHERE scope = :scope AND key = :key AND expires_at <= :now"),
        {"scope": scope, "key": key, "now": now},
    )
    claimed = s.execute(
        text(
            "INSERT INTO idempotency_keys (tenant_id, scope, key, request_hash, expires_at) "
            "VALUES (:t, :scope, :key, :hash, :exp) "
            "ON CONFLICT (tenant_id, scope, key) DO NOTHING RETURNING id"
        ),
        {"t": tenant_id, "scope": scope, "key": key, "hash": fingerprint, "exp": now + IDEMPOTENCY_TTL},
    ).scalar_one_or_none()
    if claimed is not None:
        return None
    earlier = s.execute(
        text("SELECT request_hash, booking_id FROM idempotency_keys WHERE scope = :scope AND key = :key"),
        {"scope": scope, "key": key},
    ).one()
    if earlier.request_hash != fingerprint:
        raise IdempotencyKeyReused
    return earlier.booking_id


# --- create -----------------------------------------------------------------------

def _staff_in_order(s: Session, free: list[uuid.UUID], day_start: datetime, day_end: datetime) -> list[uuid.UUID]:
    """Spread the load: the staff member with the fewest bookings that day first, then by id."""
    rows = s.execute(
        text(
            "SELECT m.id FROM unnest(CAST(:ids AS uuid[])) AS m(id) "
            "LEFT JOIN bookings b ON b.staff_id = m.id AND b.status <> 'cancelled' "
            "AND b.start_at >= :lo AND b.start_at < :hi "
            "GROUP BY m.id ORDER BY count(b.id), m.id"
        ),
        {"ids": free, "lo": day_start, "hi": day_end},
    ).scalars()
    return list(rows)


def manage_url(slug: str, token: str) -> str:
    """In the fragment: browsers never send it to a server, so it stays out of logs and Referer headers."""
    return f"{settings.app_base_url}/book/{quote(slug, safe='')}/manage#t={token}"


def email_link_token(delivery_id: uuid.UUID) -> str:
    """The manage token for one email: the same on every attempt to send it, and not guessable.

    A retry must send exactly the same body, or the provider refuses its
    idempotency key; a random token would change it. JWT_SECRET is the key and
    the label keeps this use apart from signing sessions.
    """
    mac = hmac.new(settings.jwt_secret.encode(), b"booking-link:v1:" + delivery_id.bytes, hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).decode().rstrip("=")


def issue_manage_link(s: Session, tenant_id, booking: BookingView, token: str | None = None) -> str:
    """A single-use manage link; only its hash is stored. It expires when the booking starts.

    With a token (email_link_token), issuing it again changes nothing."""
    token = token or new_opaque_token()
    s.execute(
        text(
            "INSERT INTO booking_links (tenant_id, booking_id, token_hash, expires_at) VALUES (:t, :b, :h, :exp) "
            "ON CONFLICT (token_hash) DO NOTHING"
        ),
        {"t": tenant_id, "b": booking.id, "h": hash_token(token), "exp": booking.start_at},
    )
    return token


def create_booking(
    s: Session,
    req: NewBooking,
    *,
    now: datetime,
    created_by_user_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    scope: str = SCOPE_DASHBOARD,
    with_manage_link: bool = False,
) -> Created:
    """Book a slot. Raises a BookingError (and the caller's transaction rolls back) on any refusal.

    Steps, all in the caller's transaction:
    1. claim the Idempotency-Key, or return the earlier result for it;
    2. check that the start is an open slot for the service (availability
       rules, including lead time and horizon for customer sources);
    3. find or create the customer by phone;
    4. insert the booking, trying each free staff member in turn when none
       was asked for; the exclusion constraint has the last word;
    5. write the booking.created outbox event and the manage link.
    """
    if req.source not in SOURCES:
        raise InvalidInput("unknown source")
    if req.start_at.tzinfo is None:
        raise InvalidInput("start_at needs a time zone offset")
    if (req.customer_id is None) == (req.customer is None):
        raise InvalidInput("give either customer_id or customer details")
    tenant_id = _current_tenant(s)
    start = req.start_at.astimezone(UTC)

    if idempotency_key is not None:
        earlier = _claim_key(s, tenant_id, scope, idempotency_key, req.fingerprint(), now)
        if earlier is not None:
            booking = get_booking(s, earlier)
            token = issue_manage_link(s, tenant_id, booking) if with_manage_link else None
            return Created(booking=booking, replayed=True, manage_token=token)

    rules = load_rules(s)
    service = load_service(s, req.service_id)
    if req.staff_id is not None and req.staff_id not in candidate_staff(s, req.service_id, req.staff_id):
        raise StaffUnavailable
    local_day = start.astimezone(rules.tz).date()
    slot = next(
        (
            sl
            for sl in find_slots(
                s,
                service_id=req.service_id,
                first_day=local_day,
                last_day=local_day,
                now=now,
                customer_facing=req.source in CUSTOMER_SOURCES,
                staff_id=req.staff_id,
                rules=rules,
            )
            if sl.start_at == start
        ),
        None,
    )
    if slot is None:
        raise SlotUnavailable

    if req.customer_id is not None:
        if s.execute(text("SELECT 1 FROM customers WHERE id = :id"), {"id": req.customer_id}).first() is None:
            raise NotFound("customer not found")
        customer_id, contact_name = req.customer_id, None
    else:
        customer_id, contact_name = find_or_create(s, tenant_id, req.customer), req.customer.name.strip()

    day_start = datetime.combine(local_day, time.min, tzinfo=rules.tz).astimezone(UTC)
    params = {
        "t": tenant_id,
        "sv": service.id,
        "c": customer_id,
        "start": start,
        "end": start + service.duration,
        "blocks": start + service.duration + service.buffer,
        "source": req.source,
        "price": service.price_minor,
        "cur": service.currency,
        "contact": contact_name,
        "email": req.contact_email or (req.customer.email if req.customer else None),
        "email_on": req.email_customer,
        "note": req.note,
        "by": created_by_user_id,
    }
    booking_id = None
    for staff_id in _staff_in_order(s, list(slot.staff_ids), day_start, day_start + timedelta(days=1)):
        try:
            with s.begin_nested():  # SAVEPOINT: a conflict undoes only this attempt
                booking_id = s.execute(
                    text(
                        "INSERT INTO bookings (tenant_id, service_id, staff_id, customer_id, start_at, end_at, "
                        "blocks_until, source, price_minor, currency, contact_name, contact_email, "
                        "email_customer, customer_note, created_by_user_id) "
                        "VALUES (:t, :sv, :st, :c, :start, :end, :blocks, :source, :price, :cur, :contact, :email, "
                        ":email_on, :note, :by) "
                        "RETURNING id"
                    ),
                    {**params, "st": staff_id},
                ).scalar_one()
            break
        except IntegrityError as exc:
            if not isinstance(exc.orig, pg_errors.ExclusionViolation):
                raise
    if booking_id is None:
        raise SlotTaken

    booking = get_booking(s, booking_id)
    outbox.add_event(s, tenant_id, outbox.BOOKING_CREATED, booking.id, outbox.booking_payload(booking))
    if idempotency_key is not None:
        s.execute(
            text("UPDATE idempotency_keys SET booking_id = :b WHERE scope = :scope AND key = :key"),
            {"b": booking.id, "scope": scope, "key": idempotency_key},
        )
    token = issue_manage_link(s, tenant_id, booking) if with_manage_link else None
    return Created(booking=booking, replayed=False, manage_token=token)


def run_booking_transaction[T](open_session: Callable[[], AbstractContextManager[Session]], work: Callable[[Session], T]) -> T:
    """Run work(s) in a fresh transaction, retrying it whole on a deadlock or serialization failure.

    Why: concurrent inserts into bookings are checked by the exclusion
    constraint after each one is written, so two of them can each wait for
    the other; PostgreSQL then aborts one with 40P01 (deadlock_detected).
    That is a "try again", not a bug. Every route that creates bookings runs
    create_booking through this, at most MAX_ATTEMPTS times; nothing of a
    failed attempt survives (the transaction rolls back), so the work must
    not have side effects outside the database it cannot repeat.

    On a retry the competing booking has usually committed, so the slot is no
    longer open: that SlotUnavailable is reported as SlotTaken, which is
    what happened. With no staff member given, the retry may instead book
    another free one. Each retry first waits a random 10-50 ms (times the
    attempt number): requests aborted together would otherwise retry together
    and could deadlock again. The stress script once showed exactly that.
    """
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with open_session() as s:
                return work(s)
        except SlotUnavailable:
            if attempt > 1:
                raise SlotTaken from None
            raise
        except DBAPIError as exc:
            sqlstate = getattr(exc.orig, "sqlstate", None)
            if sqlstate not in RETRYABLE_SQLSTATES:
                raise
            log.warning("booking transaction aborted with %s (attempt %d of %d)", sqlstate, attempt, MAX_ATTEMPTS)
            if attempt < MAX_ATTEMPTS:
                _sleep(_backoff(attempt))
    raise TryAgain


# --- cancel and status ------------------------------------------------------------------

def _lock(s: Session, booking_id: uuid.UUID, restrict_staff_id: uuid.UUID | None):
    row = s.execute(
        text(
            "SELECT id, status, start_at FROM bookings "
            "WHERE id = :id AND (CAST(:staff AS uuid) IS NULL OR staff_id = :staff) FOR UPDATE"
        ),
        {"id": booking_id, "staff": restrict_staff_id},
    ).first()
    if row is None:
        raise NotFound("booking not found")
    return row


def cancel_booking(
    s: Session,
    booking_id: uuid.UUID,
    *,
    now: datetime,
    by_customer: bool,
    user_id: uuid.UUID | None = None,
    reason: str | None = None,
    restrict_staff_id: uuid.UUID | None = None,
) -> BookingView:
    """Cancel a confirmed booking. The cutoff binds customers only; users may cancel at any time.

    FOR UPDATE makes concurrent cancels and status changes take turns, so the
    status check below sees the latest state.
    """
    row = _lock(s, booking_id, restrict_staff_id)
    if row.status != "confirmed":
        raise InvalidTransition("only a confirmed booking can be cancelled")
    if by_customer:
        if row.start_at - now < load_rules(s).cancel_cutoff:
            raise TooLate
    s.execute(
        text(
            "UPDATE bookings SET status = 'cancelled', cancelled_at = :now, cancelled_by = :by, "
            "cancelled_by_user_id = :uid, cancel_reason = :reason, updated_at = :now WHERE id = :id"
        ),
        {
            "now": now,
            "by": "customer" if by_customer else "user",
            "uid": None if by_customer else user_id,
            "reason": reason,
            "id": booking_id,
        },
    )
    booking = get_booking(s, booking_id)
    outbox.add_event(s, _current_tenant(s), outbox.BOOKING_CANCELLED, booking.id, outbox.booking_payload(booking))
    return booking


def set_status(
    s: Session,
    booking_id: uuid.UUID,
    status: str,
    *,
    now: datetime,
    restrict_staff_id: uuid.UUID | None = None,
    may_switch: bool = False,
) -> BookingView:
    """Mark a confirmed booking completed or no_show, once it has started, and write its outbox event.

    may_switch (owners and managers): also change one outcome into the other, until its follow-up
    email was sent. The email worker holds the same row lock while it decides to send, so a switch
    and a send take turns: either the email sees the new status, or the switch is refused.
    """
    if status not in ("completed", "no_show"):
        raise InvalidInput("status must be completed or no_show")
    row = _lock(s, booking_id, restrict_staff_id)
    if may_switch and {row.status, status} == {"completed", "no_show"}:
        if get_booking(s, booking_id).follow_up_sent:
            raise FollowUpSent
    elif row.status != "confirmed":
        raise InvalidTransition("only a confirmed booking can change status")
    if now < row.start_at:
        raise InvalidTransition("the booking has not started yet")
    s.execute(
        text("UPDATE bookings SET status = :st, status_changed_at = :now, updated_at = :now WHERE id = :id"),
        {"st": status, "now": now, "id": booking_id},
    )
    booking = get_booking(s, booking_id)
    outbox.add_event(s, _current_tenant(s), outbox.STATUS_EVENTS[status], booking.id, outbox.booking_payload(booking))
    return booking


# --- manage links -------------------------------------------------------------------------

def booking_for_link(s: Session, token: str) -> BookingView:
    """The booking a valid (unused, unexpired) manage link points at. Does not use the link up."""
    booking_id = s.execute(
        text("SELECT booking_id FROM booking_links WHERE token_hash = :h AND used_at IS NULL AND expires_at > now()"),
        {"h": hash_token(token)},
    ).scalar_one_or_none()
    if booking_id is None:
        raise InvalidLink
    return get_booking(s, booking_id)


def cancel_with_link(s: Session, token: str, *, now: datetime, reason: str | None = None) -> BookingView:
    """Use a manage link to cancel. Single use, even under concurrency (see auth_consume_token).

    The link is consumed first and the cancellation checked after, in the same
    transaction: if the cutoff refuses, the rollback un-consumes the link, so
    the customer can still open it (and see that they must call the business).
    """
    booking_id = s.execute(
        text(
            "UPDATE booking_links SET used_at = now() "
            "WHERE token_hash = :h AND used_at IS NULL AND expires_at > now() RETURNING booking_id"
        ),
        {"h": hash_token(token)},
    ).scalar_one_or_none()
    if booking_id is None:
        raise InvalidLink
    return cancel_booking(s, booking_id, now=now, by_customer=True, reason=reason)


# --- listing ----------------------------------------------------------------------------------

def _encode_cursor(start_at: datetime, booking_id: uuid.UUID) -> str:
    raw = json.dumps([start_at.isoformat(), str(booking_id)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        start, booking_id = json.loads(raw)
        return datetime.fromisoformat(start), uuid.UUID(booking_id)
    except (ValueError, TypeError):
        raise InvalidInput("invalid cursor") from None


def list_bookings(
    s: Session,
    *,
    starts_from: datetime | None = None,
    starts_before: datetime | None = None,
    staff_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    status: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
    newest_first: bool = False,
) -> tuple[list[BookingView], str | None]:
    """Bookings by start time, a page at a time (keyset on (start_at, id)). Returns (items, next_cursor).

    newest_first pages backwards in time (a customer's history); the cursor then means "older than".
    """
    where, params = ["b.tenant_id = app_current_tenant()"], {"limit": limit + 1}
    if starts_from is not None:
        where.append("b.start_at >= :lo")
        params["lo"] = starts_from
    if starts_before is not None:
        where.append("b.start_at < :hi")
        params["hi"] = starts_before
    if staff_id is not None:
        where.append("b.staff_id = :staff")
        params["staff"] = staff_id
    if customer_id is not None:
        where.append("b.customer_id = :customer")
        params["customer"] = customer_id
    if status is not None:
        where.append("b.status = :status")
        params["status"] = status
    if cursor:
        after_start, after_id = _decode_cursor(cursor)
        where.append(f"(b.start_at, b.id) {'<' if newest_first else '>'} (:after_start, :after_id)")
        params.update(after_start=after_start, after_id=after_id)
    order = "b.start_at DESC, b.id DESC" if newest_first else "b.start_at, b.id"
    rows = s.execute(
        text(BOOKING_SELECT + f" WHERE {' AND '.join(where)} ORDER BY {order} LIMIT :limit"), params
    ).all()
    items = [_view(r) for r in rows[:limit]]
    more = len(rows) > limit
    return items, (_encode_cursor(items[-1].start_at, items[-1].id) if more else None)


def day_start_utc(day, tz) -> datetime:
    """The UTC instant of local midnight at the start of `day` in the tenant's timezone."""
    return datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
