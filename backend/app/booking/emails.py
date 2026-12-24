"""Booking emails: whether one may still be sent, to whom, and what it says.

The queue holds only ids. The email worker calls prepare() before every
attempt, so each decision uses the booking as it is then: one cancelled a
minute ago gets no confirmation, and an owner who was removed gets no notice.

Who gets the customer's email (the customer never sees which rule applied):
- the address given for this booking, if any;
- else, only for a booking made by staff, the address on the customer's record.
  A booking from the public page never uses it: the form cannot prove whose
  phone number was typed, so a stored address must neither be used nor hinted at.

What is in an email: business, service, team member, date, time and timezone.
Never the note, the cancel reason or a phone number. A customer email has no
customer name either: anyone can type a name and someone else's address, and the
result would be their words sent by us. Every other name goes through safe_name.
"""
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import ratelimit
from ..config import settings
from ..names import safe_business_name, safe_name
from ..ratelimit import Limit
from . import outbox, service
from .customers import can_email_customers
from .errors import NotFound
from .limits import CUSTOMER_EMAILS_PER_ADDRESS, OWNER_EMAILS_PER_ADDRESS, mailbox

CUSTOMER = "customer"
OWNER = "owner"

# The status a booking must still have for the event's email to be true.
STATUS_FOR = {outbox.BOOKING_CREATED: "confirmed", outbox.BOOKING_CANCELLED: "cancelled"}

# Providers remember an idempotency key for 24 hours (Resend). After that, sending
# again could deliver a second copy, so we stop an hour earlier.
RESEND_WINDOW = timedelta(hours=23)


@dataclass(frozen=True)
class EmailRequest:
    """One email to one person. id is the job id, the log's job_id and the provider's idempotency key."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    booking_id: uuid.UUID
    event_type: str
    audience: str
    user_id: uuid.UUID | None = None  # the owner to notify

    @classmethod
    def from_job(cls, job: dict) -> "EmailRequest":
        """Raises KeyError, TypeError or ValueError for a malformed job."""
        p = job["payload"]
        request = cls(
            id=uuid.UUID(job["id"]),
            tenant_id=uuid.UUID(p["tenant_id"]),
            booking_id=uuid.UUID(p["booking_id"]),
            event_type=p["event_type"],
            audience=p["audience"],
            user_id=uuid.UUID(p["user_id"]) if p.get("user_id") else None,
        )
        if request.event_type not in STATUS_FOR or request.audience not in (CUSTOMER, OWNER):
            raise ValueError("unknown event type or audience")
        if (request.audience == OWNER) != (request.user_id is not None):
            raise ValueError("user_id goes with the owner audience")
        return request

    def payload(self) -> dict:
        out = {
            "tenant_id": str(self.tenant_id),
            "booking_id": str(self.booking_id),
            "event_type": self.event_type,
            "audience": self.audience,
        }
        return {**out, "user_id": str(self.user_id)} if self.user_id else out


@dataclass(frozen=True)
class Ready:
    template: str
    to: str
    context: dict[str, str]
    limit: Limit  # count it with count_sent() once the provider has accepted it


@dataclass(frozen=True)
class Skip:
    """Nothing to send, and that is final."""

    reason: str
    template: str | None = None
    to: str | None = None


@dataclass(frozen=True)
class TooLate:
    """An earlier attempt may have reached the provider, too long ago to try again safely."""

    template: str
    to: str
    reason: str = "first attempted over 23 hours ago; sending again could deliver it twice"


def prepare(s: Session, request: EmailRequest, now: datetime) -> Ready | Skip | TooLate:
    """Decide and render-ready one email, inside the caller's tenant_session.

    On Ready it has also stored the manage link and marked the attempt as
    "sending" in notification_log, so the caller must commit before sending.
    """
    earlier = s.execute(
        text("SELECT status, first_attempt_at FROM notification_log WHERE job_id = :id"), {"id": request.id}
    ).first()
    if earlier and earlier.status == "sent":
        return Skip("already sent")
    try:
        booking = service.get_booking(s, request.booking_id)
    except NotFound:
        return Skip("the booking no longer exists")
    template = _template(request)
    if booking.status != STATUS_FOR[request.event_type]:
        return Skip(f"the booking is now {booking.status}", template)
    if booking.start_at <= now:
        return Skip("the booking has already started", template)
    business = s.execute(
        text(
            "SELECT name, slug, timezone, public_booking_enabled, owner_booking_emails, cancel_cutoff_minutes "
            "FROM tenants WHERE id = app_current_tenant()"
        )
    ).one()

    if request.audience == OWNER:
        if not business.owner_booking_emails:
            return Skip("owner emails are switched off", template)
        if booking.cancelled_by_user_id == request.user_id:
            return Skip("this owner cancelled it", template)
        to = _owner_address(s, request.user_id)
        if to is None:
            return Skip("no longer an owner with a confirmed address", template)
        limit = OWNER_EMAILS_PER_ADDRESS
    else:
        if not booking.email_customer:
            return Skip("customer emails are switched off for this booking", template)
        to = customer_address(booking)
        if to is None:
            return Skip("no email address", template)
        if not can_email_customers(s):
            return Skip("no owner has confirmed their email address", template, to)
        limit = CUSTOMER_EMAILS_PER_ADDRESS

    if earlier and earlier.first_attempt_at and now - earlier.first_attempt_at > RESEND_WINDOW:
        return TooLate(template, to)
    # Someone whose appointment the business cancelled must hear of it, even if a
    # stranger used up their limit through public forms.
    if not (request.audience == CUSTOMER and booking.cancelled_by == "user"):
        try:
            ratelimit.check(limit, mailbox(to))
        except ratelimit.RateLimited:
            return Skip("daily limit for this address reached", template, to)

    context = {
        "business_name": safe_business_name(business.name),
        "service_name": safe_name(booking.service_name, "your appointment"),
        "staff_name": safe_name(booking.staff_name, "our team"),
        "when": when(booking.start_at, booking.end_at, business.timezone),
    }
    if request.audience == OWNER:
        context |= {
            "customer_name": safe_name(booking.contact_name or booking.customer_name, "a customer"),
            "cancelled_by": "The customer" if booking.cancelled_by == "customer" else "Someone on your team",
            "booking_url": f"{settings.app_base_url}/dashboard/bookings?booking={booking.id}",
            "settings_url": f"{settings.app_base_url}/dashboard/settings",
        }
    elif request.event_type == outbox.BOOKING_CANCELLED:
        name = context["business_name"]
        context["what_happened"] = (
            f"{name} has cancelled your booking." if booking.cancelled_by == "user"
            else f"Your booking with {name} is cancelled, as you asked."
        )
    elif business.public_booking_enabled:  # else the manage page is a 404
        token = service.issue_manage_link(s, request.tenant_id, booking, service.email_link_token(request.id))
        context["manage_url"] = service.manage_url(business.slug, token)
        until = booking.start_at - timedelta(minutes=business.cancel_cutoff_minutes)
        context["cancel_rule"] = (
            f"You can cancel online until {moment(until, business.timezone)}. "
            "Anyone with this link can cancel the booking, so do not share it."
            if until > now
            else f"It is too late to cancel online. If you cannot make it, please contact {context['business_name']}."
        )
    else:
        template = "booking_confirmed_no_link"

    s.execute(
        text(
            "INSERT INTO notification_log (tenant_id, channel, job_id, template, recipient, status, first_attempt_at) "
            "VALUES (:t, 'email', :id, :template, :to, 'sending', :now) "
            "ON CONFLICT (tenant_id, job_id) DO UPDATE SET template = EXCLUDED.template, "
            "recipient = EXCLUDED.recipient, status = 'sending', updated_at = now(), "
            "first_attempt_at = coalesce(notification_log.first_attempt_at, EXCLUDED.first_attempt_at)"
        ),
        {"t": request.tenant_id, "id": request.id, "template": template, "to": to, "now": now},
    )
    return Ready(template, to, context, limit)


def count_sent(ready: Ready) -> None:
    ratelimit.record(ready.limit, mailbox(ready.to))


def customer_address(booking: service.BookingView) -> str | None:
    if booking.contact_email:
        return booking.contact_email
    return booking.customer_email if booking.source == "staff" else None


def owners_to_notify(s: Session) -> list[uuid.UUID]:
    """Every owner of the current tenant with a confirmed address, unless the business switched it off."""
    return list(
        s.execute(
            text(
                "SELECT m.user_id FROM memberships m JOIN users u ON u.id = m.user_id "
                "JOIN tenants t ON t.id = m.tenant_id "
                "WHERE m.tenant_id = app_current_tenant() AND m.role = 'owner' "
                "AND u.email_verified_at IS NOT NULL AND t.owner_booking_emails ORDER BY m.user_id"
            )
        ).scalars()
    )


def _owner_address(s: Session, user_id: uuid.UUID) -> str | None:
    return s.execute(
        text(
            "SELECT u.email FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.tenant_id = app_current_tenant() AND m.user_id = :u AND m.role = 'owner' "
            "AND u.email_verified_at IS NOT NULL"
        ),
        {"u": user_id},
    ).scalar_one_or_none()


def _template(request: EmailRequest) -> str:
    created = request.event_type == outbox.BOOKING_CREATED
    if request.audience == OWNER:
        return "owner_booking_new" if created else "owner_booking_cancelled"
    return "booking_confirmed" if created else "booking_cancelled"


# --- dates, as the booking page writes them ------------------------------------------------

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _clock(local: datetime) -> str:
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'am' if local.hour < 12 else 'pm'}"


def _day(local: datetime) -> str:
    return f"{_DAYS[local.weekday()]}, {local.day} {_MONTHS[local.month - 1]} {local.year}"


def _zone(local: datetime, timezone: str) -> str:
    """ "Kolkata time (GMT+5:30)", with the offset of that date (zoneLabel in the web app)."""
    minutes = int(local.utcoffset().total_seconds() // 60)
    hours, rest = divmod(abs(minutes), 60)
    offset = "GMT" + (f"{'-' if minutes < 0 else '+'}{hours}" + (f":{rest:02d}" if rest else "") if minutes else "")
    return f"{timezone.rsplit('/', 1)[-1].replace('_', ' ')} time ({offset})"


def when(start: datetime, end: datetime, timezone: str) -> str:
    tz = ZoneInfo(timezone)
    first, last = start.astimezone(tz), end.astimezone(tz)
    return f"{_day(first)}, {_clock(first)} – {_clock(last)}, {_zone(first, timezone)}"


def moment(at: datetime, timezone: str) -> str:
    local = at.astimezone(ZoneInfo(timezone))
    return f"{_day(local)}, {_clock(local)}, {_zone(local, timezone)}"
