"""Rows for the booking tests, inserted as app_user inside the tenant (so RLS applies)."""
import random
from datetime import datetime, timedelta

from sqlalchemy import text

from app.db import tenant_session


def random_phone() -> str:
    return f"+9198{random.randint(0, 99_999_999):08d}"


def add_staff(engine, tid, name="Asha", user_id=None, active=True):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(
            text(
                "INSERT INTO staff_members (tenant_id, name, user_id, active) VALUES (:t, :n, :u, :a) RETURNING id"
            ),
            {"t": tid, "n": name, "u": user_id, "a": active},
        ).scalar_one()


def add_service(engine, tid, name="Haircut", duration=30, buffer=0, price=50000, currency="INR", active=True):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(
            text(
                "INSERT INTO services (tenant_id, name, duration_minutes, buffer_minutes, price_minor, currency, active) "
                "VALUES (:t, :n, :d, :b, :p, :c, :a) RETURNING id"
            ),
            {"t": tid, "n": name, "d": duration, "b": buffer, "p": price, "c": currency, "a": active},
        ).scalar_one()


def link(engine, tid, staff_id, service_id):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text("INSERT INTO staff_services (tenant_id, staff_id, service_id) VALUES (:t, :st, :sv)"),
            {"t": tid, "st": staff_id, "sv": service_id},
        )


def add_customer(engine, tid, name="Priya", phone=None, email=None):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(
            text("INSERT INTO customers (tenant_id, name, phone, email) VALUES (:t, :n, :p, :e) RETURNING id"),
            {"t": tid, "n": name, "p": phone or random_phone(), "e": email},
        ).scalar_one()


BOOKING_INSERT = text(
    "INSERT INTO bookings (tenant_id, service_id, staff_id, customer_id, start_at, end_at, blocks_until, "
    "source, price_minor, currency) "
    "VALUES (:t, :sv, :st, :c, :start, :end, :blocks, :source, 50000, 'INR') RETURNING id"
)


def booking_params(tid, staff, service, customer, start: datetime, minutes=30, buffer=0, source="web"):
    end = start + timedelta(minutes=minutes)
    return {
        "t": tid, "sv": service, "st": staff, "c": customer,
        "start": start, "end": end, "blocks": end + timedelta(minutes=buffer), "source": source,
    }


def add_booking(engine, tid, staff, service, customer, start: datetime, minutes=30, buffer=0):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(BOOKING_INSERT, booking_params(tid, staff, service, customer, start, minutes, buffer)).scalar_one()


def cancel(engine, tid, booking_id):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text(
                "UPDATE bookings SET status = 'cancelled', cancelled_at = now(), cancelled_by = 'customer' "
                "WHERE id = :id"
            ),
            {"id": booking_id},
        )


def add_hours(engine, tid, staff_id, weekday, start, end):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO staff_working_hours (tenant_id, staff_id, weekday, start_time, end_time) "
                "VALUES (:t, :st, :w, :a, :b)"
            ),
            {"t": tid, "st": staff_id, "w": weekday, "a": start, "b": end},
        )


def add_exception(engine, tid, starts, ends, staff_id=None):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text(
                "INSERT INTO availability_exceptions (tenant_id, staff_id, starts_at, ends_at) "
                "VALUES (:t, :st, :a, :b)"
            ),
            {"t": tid, "st": staff_id, "a": starts, "b": ends},
        )
