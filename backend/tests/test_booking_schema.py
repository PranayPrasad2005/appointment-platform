"""Phase 3a tables at the database level: isolation, composite keys, constraints."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import tenant_session


def add_staff(engine, tid, name="Asha", user_id=None):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(
            text("INSERT INTO staff_members (tenant_id, name, user_id) VALUES (:t, :n, :u) RETURNING id"),
            {"t": tid, "n": name, "u": user_id},
        ).scalar_one()


def add_service(engine, tid, name="Haircut", duration=30, buffer=0, price=50000, currency="INR"):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(
            text(
                "INSERT INTO services (tenant_id, name, duration_minutes, buffer_minutes, price_minor, currency) "
                "VALUES (:t, :n, :d, :b, :p, :c) RETURNING id"
            ),
            {"t": tid, "n": name, "d": duration, "b": buffer, "p": price, "c": currency},
        ).scalar_one()


def link(engine, tid, staff_id, service_id):
    with tenant_session(tid, bind=engine) as s:
        s.execute(
            text("INSERT INTO staff_services (tenant_id, staff_id, service_id) VALUES (:t, :st, :sv)"),
            {"t": tid, "st": staff_id, "sv": service_id},
        )


def count(engine, tid, table):
    with tenant_session(tid, bind=engine) as s:
        return s.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


# --- tenant settings ----------------------------------------------------------

def test_tenant_booking_settings_have_defaults(app_engine, make_tenant):
    tid = make_tenant()
    with tenant_session(tid, bind=app_engine) as s:
        row = s.execute(
            text(
                "SELECT country_code, min_lead_minutes, booking_horizon_days, cancel_cutoff_minutes, "
                "slot_interval_minutes, public_booking_enabled FROM tenants"
            )
        ).one()
    assert tuple(row) == (None, 60, 60, 1440, 15, True)


@pytest.mark.parametrize(
    "column,value",
    [("slot_interval_minutes", 7), ("min_lead_minutes", -1), ("booking_horizon_days", 0), ("country_code", "in")],
)
def test_tenant_booking_settings_are_checked(app_engine, make_tenant, column, value):
    tid = make_tenant()
    with pytest.raises(IntegrityError), tenant_session(tid, bind=app_engine) as s:
        s.execute(text(f"UPDATE tenants SET {column} = :v"), {"v": value})


# --- isolation ----------------------------------------------------------------

def test_staff_services_and_links_are_invisible_to_other_tenants(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    link(app_engine, b, add_staff(app_engine, b), add_service(app_engine, b))
    for table in ["staff_members", "services", "staff_services"]:
        assert count(app_engine, b, table) == 1, table
        assert count(app_engine, a, table) == 0, table


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO staff_members (tenant_id, name) VALUES (:other, 'Sneaky')",
        "INSERT INTO services (tenant_id, name, duration_minutes, price_minor, currency) "
        "VALUES (:other, 'Sneaky', 30, 0, 'INR')",
    ],
)
def test_cannot_insert_for_another_tenant(app_engine, make_tenant, sql):
    a, b = make_tenant(), make_tenant()
    with pytest.raises(DBAPIError), tenant_session(a, bind=app_engine) as s:
        s.execute(text(sql), {"other": b})


def test_cannot_update_or_delete_another_tenants_staff_and_services(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    staff, service = add_staff(app_engine, b), add_service(app_engine, b)
    link(app_engine, b, staff, service)
    with tenant_session(a, bind=app_engine) as s:
        assert s.execute(text("UPDATE staff_members SET name = 'Hacked'")).rowcount == 0
        assert s.execute(text("UPDATE services SET price_minor = 0")).rowcount == 0
        assert s.execute(text("DELETE FROM staff_services")).rowcount == 0
    assert count(app_engine, b, "staff_services") == 1


def test_cannot_link_own_staff_to_another_tenants_service(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    my_staff, their_service = add_staff(app_engine, a), add_service(app_engine, b)
    # tenant_id is A's, so RLS allows the row, but (A, their_service) does not exist.
    with pytest.raises(IntegrityError):
        link(app_engine, a, my_staff, their_service)


# --- staff and memberships ----------------------------------------------------

def test_staff_can_link_to_a_member_of_the_same_tenant_only(app_engine, make_tenant, make_user, add_member):
    a, b = make_tenant(), make_tenant()
    member_of_b = make_user()
    add_member(b, member_of_b, role="staff")
    with pytest.raises(IntegrityError):
        add_staff(app_engine, a, user_id=member_of_b)
    assert add_staff(app_engine, b, user_id=member_of_b)


def test_one_staff_row_per_user_per_tenant(app_engine, make_tenant, make_user, add_member):
    tid, uid = make_tenant(), make_user()
    add_member(tid, uid, role="staff")
    add_staff(app_engine, tid, user_id=uid)
    with pytest.raises(IntegrityError):
        add_staff(app_engine, tid, name="Again", user_id=uid)


def test_removing_the_membership_unlinks_but_keeps_the_staff_member(app_engine, make_tenant, make_user, add_member):
    tid, uid = make_tenant(), make_user()
    add_member(tid, uid, role="staff")
    staff = add_staff(app_engine, tid, user_id=uid)
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": uid})
    with tenant_session(tid, bind=app_engine) as s:
        row = s.execute(text("SELECT tenant_id, user_id FROM staff_members WHERE id = :id"), {"id": staff}).one()
    assert row.tenant_id == tid  # SET NULL (user_id) leaves tenant_id alone
    assert row.user_id is None


# --- service constraints ------------------------------------------------------

@pytest.mark.parametrize(
    "kwargs",
    [{"duration": 0}, {"duration": 721}, {"buffer": -5}, {"price": -1}, {"currency": "inr"}, {"currency": "RUPEE"}],
)
def test_service_values_are_checked(app_engine, make_tenant, kwargs):
    with pytest.raises(IntegrityError):
        add_service(app_engine, make_tenant(), **kwargs)


# --- working hours (0008) -----------------------------------------------------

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


def test_split_shift_and_touching_intervals_are_allowed(app_engine, make_tenant):
    tid = make_tenant()
    staff = add_staff(app_engine, tid)
    add_hours(app_engine, tid, staff, 1, "09:00", "12:00")
    add_hours(app_engine, tid, staff, 1, "12:00", "13:00")  # half-open ranges: touching is fine
    add_hours(app_engine, tid, staff, 1, "14:00", "18:00")
    assert count(app_engine, tid, "staff_working_hours") == 3


def test_overlapping_hours_for_one_staff_member_and_day_are_rejected(app_engine, make_tenant):
    tid = make_tenant()
    staff, other = add_staff(app_engine, tid), add_staff(app_engine, tid, name="Ben")
    add_hours(app_engine, tid, staff, 1, "09:00", "12:00")
    add_hours(app_engine, tid, staff, 2, "10:00", "11:00")  # another day
    add_hours(app_engine, tid, other, 1, "10:00", "11:00")  # another staff member
    with pytest.raises(IntegrityError) as exc:
        add_hours(app_engine, tid, staff, 1, "11:30", "15:00")
    assert exc.value.orig.diag.constraint_name == "staff_working_hours_no_overlap"


@pytest.mark.parametrize("weekday,start,end", [(0, "09:00", "10:00"), (8, "09:00", "10:00"), (1, "17:00", "09:00")])
def test_hours_values_are_checked(app_engine, make_tenant, weekday, start, end):
    tid = make_tenant()
    with pytest.raises(IntegrityError):
        add_hours(app_engine, tid, add_staff(app_engine, tid), weekday, start, end)


def test_exception_may_cover_whole_business_or_one_staff_member(app_engine, make_tenant):
    tid = make_tenant()
    add_exception(app_engine, tid, "2026-12-25 00:00", "2026-12-26 00:00")
    add_exception(app_engine, tid, "2026-12-24 13:00", "2026-12-24 18:00", staff_id=add_staff(app_engine, tid))
    assert count(app_engine, tid, "availability_exceptions") == 2
    with pytest.raises(IntegrityError):
        add_exception(app_engine, tid, "2026-12-24 18:00", "2026-12-24 13:00")


def test_hours_and_exceptions_are_isolated_by_tenant(app_engine, make_tenant):
    a, b = make_tenant(), make_tenant()
    their_staff = add_staff(app_engine, b)
    add_hours(app_engine, b, their_staff, 1, "09:00", "17:00")
    add_exception(app_engine, b, "2026-12-25 00:00", "2026-12-26 00:00")
    for table in ["staff_working_hours", "availability_exceptions"]:
        assert count(app_engine, a, table) == 0, table
        with tenant_session(a, bind=app_engine) as s:
            assert s.execute(text(f"DELETE FROM {table}")).rowcount == 0, table
        assert count(app_engine, b, table) == 1, table
    # Writing B's rows from A: RLS refuses tenant_id = B ...
    with pytest.raises(DBAPIError), tenant_session(a, bind=app_engine) as s:
        s.execute(
            text("INSERT INTO availability_exceptions (tenant_id, starts_at, ends_at) VALUES (:b, now(), now() + interval '1 hour')"),
            {"b": b},
        )
    # ... and with tenant_id = A, the composite key refuses B's staff member.
    with pytest.raises(IntegrityError):
        add_hours(app_engine, a, their_staff, 1, "09:00", "17:00")
    with pytest.raises(IntegrityError):
        add_exception(app_engine, a, "2026-12-24 13:00", "2026-12-24 18:00", staff_id=their_staff)
