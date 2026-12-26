"""What a business sets up before anyone can book: settings, staff, services, hours, time off.

All SQL here runs in the caller's tenant_session, so RLS confines it to the
current tenant; ids from another tenant behave exactly like ids that do not
exist (404). Column names in UPDATEs come from fixed whitelists, never from
the request.
"""
import uuid
from datetime import date, datetime, time, timedelta

from psycopg import errors as pg_errors
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .currencies import currency_for_country
from .customers import can_email_customers
from .errors import BookingError, CancelCutoffBeyondHorizon, CurrencyRequired, EmptyBookingWindow, InvalidInput, NotFound, ReviewLinkRequired
from .schemas import (
    BookingSettingsOut,
    ExceptionIn,
    ExceptionOut,
    HoursInterval,
    ServiceIn,
    ServiceOut,
    StaffIn,
    StaffOut,
)

SETTINGS_COLUMNS = (
    "timezone", "country_code", "min_lead_minutes", "booking_horizon_days",
    "cancel_cutoff_minutes", "slot_interval_minutes", "public_booking_enabled", "owner_booking_emails",
    "reminder_emails", "daily_summary_emails", "review_link",
)
# Switches stored as "on since": bookings marked before that moment get no email.
SINCE_COLUMNS = {"review_request_emails": "review_requests_since", "no_show_emails": "no_show_emails_since"}
STAFF_COLUMNS = ("name", "active", "user_id")
SERVICE_COLUMNS = ("name", "duration_minutes", "buffer_minutes", "price_minor", "currency", "active")


class StaffUserTaken(BookingError):
    status, code, message = 409, "staff_user_taken", "that user is already linked to another staff member"


def _update(s: Session, table: str, allowed: tuple[str, ...], changes: dict, where: str, params: dict) -> int:
    cols = [c for c in changes if c in allowed]
    if not cols:
        return -1  # nothing to change
    assignments = ", ".join(f"{c} = :{c}" for c in cols)
    return s.execute(text(f"UPDATE {table} SET {assignments} WHERE {where}"), {**changes, **params}).rowcount


# --- settings -------------------------------------------------------------------------

def get_settings(s: Session) -> BookingSettingsOut:
    switches = ", ".join(f"{column} IS NOT NULL AS {field}" for field, column in SINCE_COLUMNS.items())
    row = s.execute(text(f"SELECT {', '.join(SETTINGS_COLUMNS)}, {switches} FROM tenants")).one()
    return BookingSettingsOut(**row._mapping, can_email_customers=can_email_customers(s))


def _set_since(s: Session, switches: dict[str, bool]) -> None:
    """Only a real change moves the time: "on" when already on keeps the moment it was switched on."""
    for field, on in switches.items():
        column = SINCE_COLUMNS[field]
        value = f"coalesce({column}, now())" if on else "NULL"
        s.execute(text(f"UPDATE tenants SET {column} = {value} WHERE id = app_current_tenant()"))


def update_settings(s: Session, changes: dict) -> BookingSettingsOut:
    # One settings change at a time, so the check below cannot be undone by another request.
    s.execute(text("SELECT 1 FROM tenants WHERE id = app_current_tenant() FOR NO KEY UPDATE"))
    before = get_settings(s)
    if changes.get("review_request_emails", before.review_request_emails) and not changes.get(
        "review_link", before.review_link
    ):
        raise ReviewLinkRequired
    # Switch off first and on last: the database wants a link for as long as it is on.
    _set_since(s, {f: on for f, on in changes.items() if f in SINCE_COLUMNS and not on})
    _update(s, "tenants", SETTINGS_COLUMNS, changes, "id = app_current_tenant()", {})
    _set_since(s, {f: on for f, on in changes.items() if f in SINCE_COLUMNS and on})
    settings = get_settings(s)
    # Combinations are checked on the row after the UPDATE, so a PATCH that sends one
    # field is compared with the stored others; raising rolls the UPDATE back. Each
    # rule runs only when the PATCH touches one of its fields: a tenant whose stored
    # values already break a rule can still change other settings, and fix that rule.
    horizon_minutes = settings.booking_horizon_days * 24 * 60
    touched = changes.keys()
    if {"min_lead_minutes", "booking_horizon_days"} & touched and settings.min_lead_minutes >= horizon_minutes:
        raise EmptyBookingWindow  # earliest start (now + lead) would be at or after the latest (now + horizon)
    if {"cancel_cutoff_minutes", "booking_horizon_days"} & touched and settings.cancel_cutoff_minutes > horizon_minutes:
        raise CancelCutoffBeyondHorizon  # a booking made at the horizon would already be inside the cutoff
    return settings


# --- staff -------------------------------------------------------------------------------

STAFF_SELECT = """
    SELECT m.id, m.name, m.active, m.user_id,
           coalesce(array_agg(ss.service_id ORDER BY ss.service_id)
                    FILTER (WHERE ss.service_id IS NOT NULL), '{}') AS service_ids
    FROM staff_members m
    LEFT JOIN staff_services ss ON ss.tenant_id = m.tenant_id AND ss.staff_id = m.id
"""


def list_staff(s: Session) -> list[StaffOut]:
    rows = s.execute(text(STAFF_SELECT + " GROUP BY m.id ORDER BY lower(m.name), m.id")).all()
    return [StaffOut(**r._mapping) for r in rows]


def get_staff(s: Session, staff_id: uuid.UUID) -> StaffOut:
    row = s.execute(text(STAFF_SELECT + " WHERE m.id = :id GROUP BY m.id"), {"id": staff_id}).first()
    if row is None:
        raise NotFound("staff member not found")
    return StaffOut(**row._mapping)


def _check_user_link(s: Session, user_id: uuid.UUID | None, staff_id: uuid.UUID | None = None) -> None:
    """A clear error instead of a foreign-key or unique violation."""
    if user_id is None:
        return
    if s.execute(text("SELECT 1 FROM memberships WHERE user_id = :u"), {"u": user_id}).first() is None:
        raise InvalidInput("user_id is not a member of this business")
    taken = s.execute(
        text("SELECT 1 FROM staff_members WHERE user_id = :u AND id IS DISTINCT FROM :id"),
        {"u": user_id, "id": staff_id},
    ).first()
    if taken:
        raise StaffUserTaken


def _staff_write(fn):
    """Map a race that slips past _check_user_link to the same errors."""
    try:
        return fn()
    except IntegrityError as exc:
        if isinstance(exc.orig, pg_errors.UniqueViolation):
            raise StaffUserTaken from None
        if isinstance(exc.orig, pg_errors.ForeignKeyViolation):
            raise InvalidInput("user_id is not a member of this business") from None
        raise


def create_staff(s: Session, tenant_id: uuid.UUID, body: StaffIn) -> StaffOut:
    _check_user_link(s, body.user_id)
    staff_id = _staff_write(
        lambda: s.execute(
            text(
                "INSERT INTO staff_members (tenant_id, name, active, user_id) VALUES (:t, :n, :a, :u) RETURNING id"
            ),
            {"t": tenant_id, "n": body.name.strip(), "a": body.active, "u": body.user_id},
        ).scalar_one()
    )
    return get_staff(s, staff_id)


def update_staff(s: Session, staff_id: uuid.UUID, changes: dict) -> StaffOut:
    get_staff(s, staff_id)  # 404 first
    if "user_id" in changes:
        _check_user_link(s, changes["user_id"], staff_id)
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    with s.begin_nested():
        _staff_write(lambda: _update(s, "staff_members", STAFF_COLUMNS, changes, "id = :id", {"id": staff_id}))
    return get_staff(s, staff_id)


def set_staff_services(s: Session, tenant_id: uuid.UUID, staff_id: uuid.UUID, service_ids: list[uuid.UUID]) -> StaffOut:
    get_staff(s, staff_id)
    wanted = sorted(set(service_ids))
    found = s.execute(text("SELECT id FROM services WHERE id = ANY(:ids)"), {"ids": wanted}).scalars().all()
    if len(found) != len(wanted):
        raise NotFound("service not found")
    s.execute(text("DELETE FROM staff_services WHERE staff_id = :st"), {"st": staff_id})
    if wanted:
        s.execute(
            text(
                "INSERT INTO staff_services (tenant_id, staff_id, service_id) "
                "SELECT :t, :st, unnest(CAST(:ids AS uuid[]))"
            ),
            {"t": tenant_id, "st": staff_id, "ids": wanted},
        )
    return get_staff(s, staff_id)


# --- services -------------------------------------------------------------------------------

SERVICE_SELECT = "SELECT id, name, duration_minutes, buffer_minutes, price_minor, currency, active FROM services"


def list_services(s: Session) -> list[ServiceOut]:
    rows = s.execute(text(SERVICE_SELECT + " ORDER BY lower(name), id")).all()
    return [ServiceOut(**r._mapping) for r in rows]


def get_service(s: Session, service_id: uuid.UUID) -> ServiceOut:
    row = s.execute(text(SERVICE_SELECT + " WHERE id = :id"), {"id": service_id}).first()
    if row is None:
        raise NotFound("service not found")
    return ServiceOut(**row._mapping)


def create_service(s: Session, tenant_id: uuid.UUID, body: ServiceIn) -> ServiceOut:
    values = body.model_dump()
    values["name"] = values["name"].strip()
    if values["currency"] is None:
        country = s.execute(text("SELECT country_code FROM tenants")).scalar_one()
        values["currency"] = currency_for_country(country)
        if values["currency"] is None:
            raise CurrencyRequired
    service_id = s.execute(
        text(
            "INSERT INTO services (tenant_id, name, duration_minutes, buffer_minutes, price_minor, currency, active) "
            "VALUES (:t, :name, :duration_minutes, :buffer_minutes, :price_minor, :currency, :active) RETURNING id"
        ),
        {"t": tenant_id, **values},
    ).scalar_one()
    return get_service(s, service_id)


def update_service(s: Session, service_id: uuid.UUID, changes: dict) -> ServiceOut:
    """Existing bookings keep the duration, buffer and price they were made with."""
    get_service(s, service_id)
    if "name" in changes:
        changes["name"] = changes["name"].strip()
    _update(s, "services", SERVICE_COLUMNS, changes, "id = :id", {"id": service_id})
    return get_service(s, service_id)


# --- working hours ------------------------------------------------------------------------------

def get_hours(s: Session, staff_id: uuid.UUID) -> list[HoursInterval]:
    get_staff(s, staff_id)
    rows = s.execute(
        text(
            "SELECT weekday, start_time, end_time FROM staff_working_hours "
            "WHERE staff_id = :st ORDER BY weekday, start_time"
        ),
        {"st": staff_id},
    ).all()
    return [HoursInterval(**r._mapping) for r in rows]


def replace_hours(s: Session, tenant_id: uuid.UUID, staff_id: uuid.UUID, intervals: list[HoursInterval]) -> list[HoursInterval]:
    """The whole week at once: delete, then insert, in one transaction (readers see old or new, never half)."""
    get_staff(s, staff_id)
    s.execute(text("DELETE FROM staff_working_hours WHERE staff_id = :st"), {"st": staff_id})
    for i in intervals:
        s.execute(
            text(
                "INSERT INTO staff_working_hours (tenant_id, staff_id, weekday, start_time, end_time) "
                "VALUES (:t, :st, :w, :a, :b)"
            ),
            {"t": tenant_id, "st": staff_id, "w": i.weekday, "a": i.start_time, "b": i.end_time},
        )
    return get_hours(s, staff_id)


# --- exceptions ------------------------------------------------------------------------------------

EXCEPTION_SELECT = "SELECT id, staff_id, starts_at, ends_at, reason FROM availability_exceptions"


def list_exceptions(
    s: Session, first_day: date | None, last_day: date | None, staff_id: uuid.UUID | None
) -> list[ExceptionOut]:
    """Exceptions overlapping [first_day, last_day]; with staff_id, that person's plus business-wide ones."""
    rows = s.execute(
        text(
            EXCEPTION_SELECT + " WHERE (CAST(:lo AS timestamp) IS NULL OR ends_at > CAST(:lo AS timestamp)) "
            "AND (CAST(:hi AS timestamp) IS NULL OR starts_at < CAST(:hi AS timestamp)) "
            "AND (CAST(:st AS uuid) IS NULL OR staff_id IS NULL OR staff_id = :st) "
            "ORDER BY starts_at, id LIMIT 1000"
        ),
        {
            "lo": datetime.combine(first_day, time.min) if first_day else None,
            # last_day is inclusive: up to midnight at its end.
            "hi": datetime.combine(last_day + timedelta(days=1), time.min) if last_day else None,
            "st": staff_id,
        },
    ).all()
    return [ExceptionOut(**r._mapping) for r in rows]


def create_exception(s: Session, tenant_id: uuid.UUID, body: ExceptionIn) -> ExceptionOut:
    if body.staff_id is not None:
        get_staff(s, body.staff_id)
    row = s.execute(
        text(
            "INSERT INTO availability_exceptions (tenant_id, staff_id, starts_at, ends_at, reason) "
            "VALUES (:t, :st, :a, :b, :r) RETURNING id, staff_id, starts_at, ends_at, reason"
        ),
        {"t": tenant_id, "st": body.staff_id, "a": body.starts_at, "b": body.ends_at, "r": body.reason},
    ).one()
    return ExceptionOut(**row._mapping)


def delete_exception(s: Session, exception_id: uuid.UUID) -> None:
    if s.execute(text("DELETE FROM availability_exceptions WHERE id = :id"), {"id": exception_id}).rowcount == 0:
        raise NotFound("exception not found")
