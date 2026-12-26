"""Dashboard routes for availability and bookings.

Owners and managers see and manage every booking. A staff user works only
with the bookings of the staff member their login is linked to: other
bookings are 404 (not 403, so their existence is not revealed), and they can
create bookings only for themselves.
"""
import uuid
from dataclasses import asdict
from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from ..auth.deps import CurrentUser, current_user
from . import service
from .availability import find_slots, load_rules
from .customers import CustomerInput
from .deps import MANAGERS, day_range, own_staff_id, session_for, utc_now
from .schemas import AvailabilityOut, BookingIn, BookingOut, BookingPage, CancelIn, SlotOut, StatusIn

router = APIRouter(tags=["bookings"])

MAX_DASHBOARD_DAYS = 31
NOBODY = uuid.UUID(int=0)  # matches no staff member: an unlinked staff login sees no bookings


def _restriction(s, user: CurrentUser) -> uuid.UUID | None:
    """None for owners and managers; for staff, the only staff_id they may touch."""
    if user.role in MANAGERS:
        return None
    return own_staff_id(s, user) or NOBODY


def _out(view: service.BookingView) -> BookingOut:
    return BookingOut(**asdict(view))


@router.get("/availability")
def availability(
    service_id: uuid.UUID,
    from_: date = Query(alias="from", description="First local date"),
    to: date | None = Query(default=None, description="Last local date (inclusive); defaults to 'from'"),
    staff_id: uuid.UUID | None = None,
    user: CurrentUser = Depends(current_user),
) -> AvailabilityOut:
    """Open slots for a dashboard booking: no lead time or horizon, up to 15 minutes in the past."""
    first, last = day_range(from_, to, MAX_DASHBOARD_DAYS)
    with session_for(user) as s:
        rules = load_rules(s)
        slots = find_slots(
            s, service_id=service_id, first_day=first, last_day=last, now=utc_now(),
            customer_facing=False, staff_id=staff_id, rules=rules,
        )
    return AvailabilityOut(timezone=rules.tz.key, slots=[SlotOut(**asdict(sl)) for sl in slots])


@router.get("/bookings")
def list_bookings(
    from_: date | None = Query(default=None, alias="from", description="First local date (business timezone)"),
    to: date | None = Query(default=None, description="Last local date, inclusive"),
    staff_id: uuid.UUID | None = None,
    customer_id: uuid.UUID | None = None,
    status_: str | None = Query(default=None, alias="status", pattern="^(confirmed|cancelled|completed|no_show)$"),
    order: Literal["asc", "desc"] = Query(default="asc", description="By start time; desc pages from the newest"),
    cursor: str | None = Query(default=None, max_length=500),
    limit: int = Query(default=50, ge=1, le=100),
    user: CurrentUser = Depends(current_user),
) -> BookingPage:
    with session_for(user) as s:
        mine = _restriction(s, user)
        if mine is not None:
            if staff_id is not None and staff_id != mine:
                return BookingPage(items=[], next_cursor=None)
            staff_id = mine
        tz = load_rules(s).tz
        items, next_cursor = service.list_bookings(
            s,
            starts_from=service.day_start_utc(from_, tz) if from_ else None,
            starts_before=service.day_start_utc(to + timedelta(days=1), tz) if to else None,
            staff_id=staff_id,
            customer_id=customer_id,
            status=status_,
            cursor=cursor,
            limit=limit,
            newest_first=order == "desc",
        )
    return BookingPage(items=[_out(v) for v in items], next_cursor=next_cursor)


@router.post(
    "/bookings",
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {"description": "slot_unavailable or slot_taken"},
        422: {"description": "invalid input, invalid_phone, invalid_idempotency_key or idempotency_key_reused"},
        503: {"description": "try_again: the database aborted the booking three times in a row"},
    },
)
def create_booking(
    body: BookingIn,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: CurrentUser = Depends(current_user),
) -> BookingOut:
    """Book a slot. Send an Idempotency-Key (16-128 characters) so a retried request cannot book twice:
    a retry returns the original booking with the header Idempotent-Replayed: true."""
    def work(s) -> service.Created:
        staff_id = body.staff_id
        mine = _restriction(s, user)
        if mine is not None:
            if mine == NOBODY:
                raise HTTPException(status.HTTP_403_FORBIDDEN, detail="your login is not linked to a staff member")
            if staff_id not in (None, mine):
                raise HTTPException(status.HTTP_403_FORBIDDEN, detail="staff can book only for themselves")
            staff_id = mine
        req = service.NewBooking(
            service_id=body.service_id,
            start_at=body.start_at,
            source=body.source,
            staff_id=staff_id,
            customer_id=body.customer_id,
            customer=CustomerInput(**body.customer.model_dump()) if body.customer else None,
            note=body.note,
            contact_email=body.contact_email,
            email_customer=body.email_customer,
        )
        return service.create_booking(
            s, req, now=utc_now(), created_by_user_id=user.user_id, idempotency_key=idempotency_key
        )

    # A deadlock between concurrent inserts retries the whole transaction (see run_booking_transaction).
    created = service.run_booking_transaction(lambda: session_for(user), work)
    if created.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return _out(created.booking)


@router.get("/bookings/{booking_id}")
def get_booking(booking_id: uuid.UUID, user: CurrentUser = Depends(current_user)) -> BookingOut:
    with session_for(user) as s:
        return _out(service.get_booking(s, booking_id, restrict_staff_id=_restriction(s, user)))


@router.post("/bookings/{booking_id}/cancel")
def cancel_booking(booking_id: uuid.UUID, body: CancelIn, user: CurrentUser = Depends(current_user)) -> BookingOut:
    """Cancel on behalf of the business: allowed at any time (the cutoff binds customers only)."""
    with session_for(user) as s:
        view = service.cancel_booking(
            s, booking_id, now=utc_now(), by_customer=False, user_id=user.user_id,
            reason=body.reason, restrict_staff_id=_restriction(s, user),
        )
    return _out(view)


@router.post("/bookings/{booking_id}/status")
def set_status(booking_id: uuid.UUID, body: StatusIn, user: CurrentUser = Depends(current_user)) -> BookingOut:
    """Mark a booking completed or no_show, once it has started. Owners and managers can change one
    into the other until the customer got the follow-up email (409 follow_up_sent)."""
    with session_for(user) as s:
        view = service.set_status(s, booking_id, body.status, now=utc_now(), restrict_staff_id=_restriction(s, user),
                                  may_switch=user.role in MANAGERS)
    return _out(view)
