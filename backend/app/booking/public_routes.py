"""Public booking pages: /public/{slug}/..., no login.

Each request first turns the slug into a tenant with public_tenant_by_slug
(migration 0011), the only way around RLS here, then sets app.tenant_id and
does everything else under the normal tenant policies, in one transaction.
An unknown slug and a slug with public booking switched off give the same 404.
Ids from another tenant are invisible under RLS, so they give 404 too.

Privacy: responses never contain stored customer fields. A booking made with
a phone already on file looks exactly like one made with a new phone, so the
form cannot be used to find out who is a customer or what is on file.

Manage tokens travel only in the URL fragment (#t=..., which browsers never
send to a server) and in POST bodies, never in a path or query string, so
they stay out of access logs and Referer headers.
"""
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from urllib.parse import quote

import phonenumbers
from fastapi import APIRouter, Header, Query, Request, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import ratelimit
from ..config import settings
from ..db import scoped_session, set_tenant
from ..net import client_ip
from . import limits, service
from .availability import TenantRules, find_slots, load_rules
from .customers import CustomerInput, tenant_region
from .deps import day_range, utc_now
from .errors import IdempotencyKeyRequired, NotFound
from .phones import normalize_phone
from .schemas import (
    AvailabilityOut,
    PublicBookingIn,
    PublicBookingOut,
    PublicCancelIn,
    PublicCreatedOut,
    PublicInfoOut,
    PublicManageIn,
    PublicServiceOut,
    PublicStaffOut,
    SlotOut,
)

router = APIRouter(prefix="/public/{slug}", tags=["public booking"])

MAX_PUBLIC_DAYS = 14


@contextmanager
def public_session(slug: str) -> Iterator[Session]:
    """One transaction for the tenant behind a public slug; NotFound if there is none or it is switched off."""
    with scoped_session() as s:
        tenant_id = s.execute(
            text("SELECT id FROM public_tenant_by_slug(:slug)"), {"slug": slug}
        ).scalar_one_or_none()
        if tenant_id is None:
            raise NotFound("booking page not found")
        set_tenant(s, tenant_id)
        yield s


def _check_staff(s: Session, staff_id: uuid.UUID | None) -> None:
    """A staff_id must be an active staff member of this tenant (another tenant's is invisible: 404)."""
    if staff_id is not None and s.execute(
        text("SELECT 1 FROM staff_members WHERE id = :id AND active"), {"id": staff_id}
    ).first() is None:
        raise NotFound("staff member not found")


def _out(view: service.BookingView, rules: TenantRules) -> dict:
    """The public view of a booking: what, when and with whom. No customer fields, no note."""
    return {
        "booking_id": view.id,
        "status": view.status,
        "service_name": view.service_name,
        "staff_name": view.staff_name,
        "start_at": view.start_at,
        "end_at": view.end_at,
        "start_local": view.start_at.astimezone(rules.tz).isoformat(),
        "cancellable_until": view.start_at - rules.cancel_cutoff,
    }


def manage_url(slug: str, token: str) -> str:
    return f"{settings.app_base_url}/book/{quote(slug, safe='')}/manage#t={token}"


# --- reading ---------------------------------------------------------------------------------

@router.get("")
def info(slug: str, request: Request) -> PublicInfoOut:
    ratelimit.hit(limits.PUBLIC_READS_PER_IP, client_ip(request))
    with public_session(slug) as s:
        row = s.execute(
            text(
                "SELECT name, timezone, country_code, min_lead_minutes, booking_horizon_days, "
                "cancel_cutoff_minutes FROM tenants"
            )
        ).one()
    # The booking form shows the business's calling code next to the phone field; the API
    # reads a number typed without "+" in that same region (normalize_phone).
    calling = phonenumbers.country_code_for_region(row.country_code) if row.country_code else 0
    return PublicInfoOut(**row._mapping, calling_code=calling or None)


@router.get("/services")
def services(slug: str, request: Request) -> list[PublicServiceOut]:
    """Active services that at least one active staff member performs, each with those staff."""
    ratelimit.hit(limits.PUBLIC_READS_PER_IP, client_ip(request))
    with public_session(slug) as s:
        rows = s.execute(
            text(
                "SELECT sv.id, sv.name, sv.duration_minutes, sv.price_minor, sv.currency, "
                "m.id AS staff_id, m.name AS staff_name "
                "FROM services sv "
                "JOIN staff_services ss ON ss.tenant_id = sv.tenant_id AND ss.service_id = sv.id "
                "JOIN staff_members m ON m.tenant_id = ss.tenant_id AND m.id = ss.staff_id "
                "WHERE sv.active AND m.active "
                "ORDER BY lower(sv.name), sv.id, lower(m.name), m.id"
            )
        ).all()
    out: dict[uuid.UUID, PublicServiceOut] = {}
    for r in rows:
        if r.id not in out:
            out[r.id] = PublicServiceOut(
                id=r.id, name=r.name, duration_minutes=r.duration_minutes,
                price_minor=r.price_minor, currency=r.currency, staff=[],
            )
        out[r.id].staff.append(PublicStaffOut(id=r.staff_id, name=r.staff_name))
    return list(out.values())


@router.get("/availability")
def availability(
    slug: str,
    request: Request,
    service_id: uuid.UUID,
    from_: date = Query(alias="from", description="First local date"),
    to: date | None = Query(default=None, description="Last local date (inclusive), at most 14 days"),
    staff_id: uuid.UUID | None = None,
) -> AvailabilityOut:
    """Open slots for customers: lead time and booking horizon apply."""
    ratelimit.hit(limits.PUBLIC_READS_PER_IP, client_ip(request))
    first, last = day_range(from_, to, MAX_PUBLIC_DAYS)
    with public_session(slug) as s:
        _check_staff(s, staff_id)
        rules = load_rules(s)
        slots = find_slots(
            s, service_id=service_id, first_day=first, last_day=last, now=utc_now(),
            customer_facing=True, staff_id=staff_id, rules=rules,
        )
    return AvailabilityOut(timezone=rules.tz.key, slots=[SlotOut(**asdict(sl)) for sl in slots])


# --- booking and managing ------------------------------------------------------------------------

@router.post(
    "/bookings",
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"description": "idempotency_key_required"},
        404: {"description": "unknown slug, service or staff member"},
        409: {"description": "slot_unavailable or slot_taken"},
        422: {"description": "invalid input, invalid_phone, invalid_idempotency_key or idempotency_key_reused"},
        429: {"description": "too many bookings from this IP or for this phone; see Retry-After"},
        503: {"description": "try_again: the database aborted the booking three times in a row"},
    },
)
def create_booking(
    slug: str,
    body: PublicBookingIn,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> PublicCreatedOut:
    """Book as a customer. The response is the same whether or not the phone was already on file.

    Idempotency-Key (16-128 characters) is required here, because a browser
    on a bad connection retries and must not book twice: a retry returns the same
    booking (header Idempotent-Replayed: true) with a fresh manage link,
    because the raw token of the first one was never stored.
    """
    ratelimit.hit(limits.PUBLIC_BOOK_PER_IP, client_ip(request))
    if idempotency_key is None:
        raise IdempotencyKeyRequired
    phone_counted = False

    def work(s) -> tuple[service.Created, TenantRules]:
        nonlocal phone_counted
        _check_staff(s, body.staff_id)
        phone = normalize_phone(body.customer.phone, tenant_region(s))
        if not phone_counted:  # a retried transaction is still one attempt
            ratelimit.hit(limits.PUBLIC_BOOK_PER_PHONE, (slug, phone))
            phone_counted = True
        req = service.NewBooking(
            service_id=body.service_id,
            start_at=body.start_at,
            source="web",
            staff_id=body.staff_id,
            customer=CustomerInput(name=body.customer.name, phone=phone, email=body.customer.email),
            note=body.note,
        )
        created = service.create_booking(
            s, req, now=utc_now(), idempotency_key=idempotency_key,
            scope=service.SCOPE_PUBLIC, with_manage_link=True,
        )
        return created, load_rules(s)

    # A deadlock between concurrent inserts retries the whole transaction (see run_booking_transaction).
    created, rules = service.run_booking_transaction(lambda: public_session(slug), work)
    if created.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return PublicCreatedOut(
        **_out(created.booking, rules),
        manage_token=created.manage_token,
        manage_url=manage_url(slug, created.manage_token),
    )


@router.post("/bookings/manage", responses={400: {"description": "invalid_link: unknown, used or expired"}})
def manage(slug: str, body: PublicManageIn, request: Request) -> PublicBookingOut:
    """The booking a manage link points at. Looking does not use the link up."""
    ratelimit.hit(limits.PUBLIC_MANAGE_PER_IP, client_ip(request))
    with public_session(slug) as s:
        view = service.booking_for_link(s, body.token)
        return PublicBookingOut(**_out(view, load_rules(s)))


@router.post(
    "/bookings/cancel",
    responses={
        400: {"description": "invalid_link: unknown, used or expired"},
        409: {"description": "too_late (the link stays usable) or invalid_transition"},
    },
)
def cancel(slug: str, body: PublicCancelIn, request: Request) -> PublicBookingOut:
    """Cancel with a manage link: works once. A refusal (too late) leaves the link usable."""
    ratelimit.hit(limits.PUBLIC_MANAGE_PER_IP, client_ip(request))
    with public_session(slug) as s:
        view = service.cancel_with_link(s, body.token, now=utc_now(), reason=body.reason)
        return PublicBookingOut(**_out(view, load_rules(s)))
