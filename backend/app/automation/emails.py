"""An accepted automated message just before it is sent: still right? to whom? saying what?

The email worker calls prepare() before every attempt, as it does for booking
emails (booking/emails.py), and gets the same answers plus Wait: a follow-up
delayed into the night is sent at 09:00.

A retry must repeat the first body exactly, so nothing here depends on the
clock: the summary's counts and the reminder's cancel rule are those of the
moment the message was accepted.
"""
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..booking import emails as booking_emails
from ..booking import service as booking_service
from ..booking.emails import Ready, Skip, TooLate
from ..booking.errors import NotFound
from ..booking.limits import CUSTOMER_EMAILS_PER_ADDRESS, OWNER_EMAILS_PER_ADDRESS
from ..config import settings
from ..email.render import Rendered, render
from ..names import safe_business_name
from . import rules, unsubscribe

TEMPLATES = {
    rules.REMINDER: "booking_reminder",
    rules.REVIEW_REQUEST: "review_request",
    rules.NO_SHOW: "no_show_follow_up",
    rules.DAILY_SUMMARY: "owner_daily_summary",
}


@dataclass(frozen=True)
class MessageRequest:
    """One email of one message. id is the job id, the log's job_id and the provider's idempotency key."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    message_id: uuid.UUID
    user_id: uuid.UUID | None = None  # the owner, for a summary

    @classmethod
    def from_job(cls, job: dict) -> "MessageRequest":
        """Raises KeyError, TypeError or ValueError for a malformed job."""
        p = job["payload"]
        return cls(
            id=uuid.UUID(job["id"]),
            tenant_id=uuid.UUID(p["tenant_id"]),
            message_id=uuid.UUID(p["message_id"]),
            user_id=uuid.UUID(p["user_id"]) if p.get("user_id") else None,
        )

    def payload(self) -> dict:
        out = {"tenant_id": str(self.tenant_id), "message_id": str(self.message_id)}
        return {**out, "user_id": str(self.user_id)} if self.user_id else out


@dataclass(frozen=True)
class Wait:
    """Right, but not at this hour: look again then."""

    until: datetime


def prepare(s: Session, request: MessageRequest, now: datetime) -> Ready | Skip | TooLate | Wait:
    """Inside the caller's tenant_session; the caller commits before sending (see booking_emails.prepare)."""
    earlier = booking_emails.earlier_attempt(s, request.id)
    if earlier and earlier.status == "sent":
        return Skip("already sent")
    message = s.execute(
        text("SELECT * FROM automated_messages WHERE id = :id AND status = 'accepted'"), {"id": request.message_id}
    ).first()
    if message is None:
        return Skip("the message no longer exists")
    template = TEMPLATES[message.kind]
    business = booking_emails.load_business(s)
    if message.kind == rules.DAILY_SUMMARY:
        decision = _summary(s, request, message, business, now)
    else:
        decision = _to_customer(s, request, message, business, now)
    if isinstance(decision, Wait):
        return decision
    if isinstance(decision, Skip):
        # For customers: an attempt that may have arrived stays on record as one.
        s.execute(
            text("UPDATE automated_messages SET dropped_at = :now WHERE id = :id AND attempted_at IS NULL"),
            {"now": now, "id": message.id},
        )
        return decision
    if booking_emails.too_late_to_retry(earlier, now):
        return TooLate(template, decision.to)
    s.execute(
        text("UPDATE automated_messages SET attempted_at = coalesce(attempted_at, :now), dropped_at = NULL WHERE id = :id"),
        {"now": now, "id": message.id},
    )
    booking_emails.record_attempt(s, request.tenant_id, request.id, decision.template, decision.to, now)
    return decision


def _to_customer(s: Session, request: MessageRequest, message, business, now: datetime) -> Ready | Skip | Wait:
    template = TEMPLATES[message.kind]
    # Held until the attempt is on record, so nobody can change the booking's status in between.
    s.execute(text("SELECT 1 FROM bookings WHERE id = :b FOR NO KEY UPDATE"), {"b": message.booking_id})
    try:
        booking = booking_service.get_booking(s, message.booking_id)
    except NotFound:
        return Skip("the booking no longer exists")
    refusal = rules.check_booking(s, message.kind, booking, business, now, message.id)
    if refusal and refusal.until:
        return Wait(refusal.until)
    if refusal:
        return Skip(refusal.reason, template, booking_emails.customer_address(booking))
    to = booking_emails.customer_address(booking)
    context, headers = booking_emails.booking_context(booking, business), {}
    if message.kind == rules.REMINDER:
        if business.public_booking_enabled:  # else the manage page is a 404
            context |= booking_emails.manage_context(s, request.tenant_id, request.id, booking, business, message.created_at)
        else:
            template = "booking_reminder_no_link"
    else:
        token = unsubscribe.make_token(request.tenant_id, to)
        context |= _follow_up_context(message.kind, business, unsubscribe.page_url(token))
        headers = unsubscribe.headers(token)
        if message.kind == rules.NO_SHOW and not business.public_booking_enabled:
            template = "no_show_follow_up_no_link"
    return Ready(template, to, context, CUSTOMER_EMAILS_PER_ADDRESS, headers)


def _follow_up_context(kind: str, business, unsubscribe_url: str) -> dict[str, str]:
    context = {"unsubscribe_url": unsubscribe_url}
    if kind == rules.REVIEW_REQUEST:
        return context | {"review_url": business.review_link}
    return context | {"booking_url": f"{settings.app_base_url}/book/{business.slug}"}


def _summary(s: Session, request: MessageRequest, message, business, now: datetime) -> Ready | Skip:
    template = TEMPLATES[rules.DAILY_SUMMARY]
    refusal = rules.check_summary(s, message.local_date, business, now)
    if refusal:
        return Skip(refusal.reason, template)
    to = booking_emails.owner_address(s, request.user_id) if request.user_id else None
    if to is None:
        return Skip("no longer an owner with a confirmed address", template)
    if booking_emails.limit_reached(OWNER_EMAILS_PER_ADDRESS, to):
        return Skip(rules.DAILY_LIMIT, template, to)
    context = _summary_context(business, message.local_date, message.bookings_today, message.not_marked)
    return Ready(template, to, context, OWNER_EMAILS_PER_ADDRESS)


def _summary_context(business, day: date, bookings_today: int, not_marked: int) -> dict[str, str]:
    return {
        "business_name": safe_business_name(business.name),
        "day": booking_emails.day_words(day),
        "bookings_today": str(bookings_today),
        "not_marked": str(not_marked),
        "dashboard_url": f"{settings.app_base_url}/dashboard",
        "settings_url": f"{settings.app_base_url}/dashboard/settings",
    }


# --- preview for the settings screen ----------------------------------------------------------

def preview(s: Session, kind: str, now: datetime, review_link: str | None = None) -> Rendered:
    """The real template with an invented visit. Its links do nothing. review_link: one not saved yet."""
    business = booking_emails.load_business(s)
    tz = ZoneInfo(business.timezone)
    today = now.astimezone(tz).date()
    if kind == rules.DAILY_SUMMARY:
        return render(TEMPLATES[kind], _summary_context(business, today, 6, 2))
    start = datetime.combine(today + timedelta(days=1 if kind == rules.REMINDER else -1), datetime.min.time(), tz)
    start = start.replace(hour=11).astimezone(UTC)
    context = {
        "business_name": safe_business_name(business.name),
        "service_name": "Example service",
        "staff_name": "Example team member",
        "when": booking_emails.when(start, start + timedelta(minutes=45), business.timezone),
    }
    template = TEMPLATES[kind]
    if kind == rules.REMINDER:
        if business.public_booking_enabled:
            until = start - timedelta(minutes=business.cancel_cutoff_minutes)
            context["manage_url"] = f"{settings.app_base_url}/book/{business.slug}/manage#t=example"
            context["cancel_rule"] = booking_emails.cancel_rule(until, business, start - rules.REMIND_BEFORE)
        else:
            template = "booking_reminder_no_link"
        return render(template, context)
    context |= _follow_up_context(kind, business, unsubscribe.page_url("example"))
    if kind == rules.REVIEW_REQUEST:
        context["review_url"] = review_link or business.review_link or "https://your-review-link.example/"
    elif not business.public_booking_enabled:
        template = "no_show_follow_up_no_link"
    return render(template, context)


def link_host(url: str | None) -> str | None:
    """Where a review link really goes. ReviewLink stores the browser's reading of it, so this is ASCII."""
    return urlsplit(url).hostname if url else None
