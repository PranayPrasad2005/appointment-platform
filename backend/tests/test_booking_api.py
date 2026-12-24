"""Availability and booking routes over HTTP: create, idempotency, cancel, status, paging, staff-role limits.

The routes use the real clock, so the salon books a day three weeks ahead
(dashboard bookings have no horizon). Asia/Kolkata, 30-minute slots, Asha and
Ben both work 09:00-12:00 every day. Asha's login has role staff.
"""
import uuid
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.db import tenant_session
from booking_factories import add_booking, add_customer, add_hours, add_service, add_staff, link

KOLKATA = ZoneInfo("Asia/Kolkata")
DAY = date.today() + timedelta(days=21)


def at(hour, minute=0, day=DAY):
    return datetime.combine(day, time(hour, minute), tzinfo=KOLKATA).astimezone(UTC)


@pytest.fixture()
def salon(app_engine, member):
    owner = member("owner")
    tid = owner.tenant_id
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("UPDATE tenants SET timezone = 'Asia/Kolkata', country_code = 'IN', slot_interval_minutes = 30"))
    asha_login = member("staff", tenant_id=tid)
    svc = add_service(app_engine, tid, duration=30)
    asha = add_staff(app_engine, tid, "Asha", user_id=asha_login.user_id)
    ben = add_staff(app_engine, tid, "Ben")
    for staff in (asha, ben):
        link(app_engine, tid, staff, svc)
        for weekday in range(1, 8):
            add_hours(app_engine, tid, staff, weekday, "09:00", "12:00")
    return SimpleNamespace(
        tid=tid, owner=owner, asha_login=asha_login, service=str(svc), asha=str(asha), ben=str(ben)
    )


def body(salon, start=None, staff=None, phone="+919876543210", **extra):
    b = {
        "service_id": salon.service,
        "start_at": (start or at(9)).isoformat(),
        "customer": {"name": "Priya", "phone": phone},
        **extra,
    }
    if staff:
        b["staff_id"] = staff
    return b


def book(api, who, payload, key=None):
    headers = {**who.headers, **({"Idempotency-Key": key} if key else {})}
    return api.post("/bookings", json=payload, headers=headers)


def booked(api, who, payload, key=None):
    r = book(api, who, payload, key)
    assert r.status_code == 201, r.text
    return r.json()


# --- availability ------------------------------------------------------------------------

def test_availability_lists_local_slots_with_staff(api, salon):
    r = api.get("/availability", params={"service_id": salon.service, "from": DAY.isoformat()}, headers=salon.owner.headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["timezone"] == "Asia/Kolkata"
    assert len(data["slots"]) == 6
    first = data["slots"][0]
    assert first["start_local"] == f"{DAY.isoformat()}T09:00:00+05:30"
    assert datetime.fromisoformat(first["start_at"]) == at(9)
    assert sorted(first["staff_ids"]) == sorted([salon.asha, salon.ben])


def test_availability_reflects_bookings_and_staff_filter(api, salon):
    booked(api, salon.owner, body(salon, staff=salon.asha))
    params = {"service_id": salon.service, "from": DAY.isoformat(), "staff_id": salon.asha}
    slots = api.get("/availability", params=params, headers=salon.owner.headers).json()["slots"]
    assert datetime.fromisoformat(slots[0]["start_at"]) == at(9, 30)


@pytest.mark.parametrize(
    "params,status_code",
    [
        ({"from": DAY.isoformat(), "to": (DAY + timedelta(days=31)).isoformat()}, 422),
        ({"from": DAY.isoformat(), "to": (DAY - timedelta(days=1)).isoformat()}, 422),
        ({"from": DAY.isoformat(), "service_id": str(uuid.uuid4())}, 404),
    ],
    ids=["too-long", "backwards", "unknown-service"],
)
def test_availability_refuses_bad_ranges_and_unknown_services(api, salon, params, status_code):
    params = {"service_id": salon.service, **params}
    assert api.get("/availability", params=params, headers=salon.owner.headers).status_code == status_code


# --- creating -----------------------------------------------------------------------------------

def test_create_returns_the_booking_and_records_who_made_it(api, salon):
    b = booked(api, salon.owner, body(salon, staff=salon.ben, note="allergic to dye"))
    assert (b["staff_id"], b["status"], b["source"], b["customer_phone"]) == (
        salon.ben, "confirmed", "staff", "+919876543210",
    )
    assert b["customer_note"] == "allergic to dye"
    assert b["created_by_user_id"] == str(salon.owner.user_id)
    assert api.get(f"/bookings/{b['id']}", headers=salon.owner.headers).json() == b


def test_booking_a_taken_slot_is_refused(api, salon):
    booked(api, salon.owner, body(salon, staff=salon.ben))
    r = book(api, salon.owner, body(salon, staff=salon.ben, phone="+919812345678"))
    assert (r.status_code, r.json()["code"]) == (409, "slot_unavailable")


def test_create_with_an_existing_customer_id(api, app_engine, salon):
    customer = add_customer(app_engine, salon.tid, name="Known")
    payload = {"service_id": salon.service, "start_at": at(10).isoformat(), "customer_id": str(customer)}
    b = booked(api, salon.owner, payload)
    assert (b["customer_id"], b["customer_name"], b["contact_name"]) == (str(customer), "Known", None)


def test_a_booking_can_have_its_own_email_address_or_no_emails(api, app_engine, salon):
    customer = add_customer(app_engine, salon.tid, name="Known", email="stored@example.com")
    payload = {"service_id": salon.service, "start_at": at(10).isoformat(), "customer_id": str(customer)}
    b = booked(api, salon.owner, {**payload, "contact_email": "other@example.com"})
    assert (b["contact_email"], b["customer_email"], b["email_customer"]) == ("other@example.com", "stored@example.com", True)
    b = booked(api, salon.owner, {**payload, "email_customer": False})
    assert (b["contact_email"], b["email_customer"]) == (None, False)
    assert book(api, salon.owner, {**payload, "contact_email": "nonsense"}).status_code == 422
    assert book(api, salon.owner, body(salon, contact_email="a@example.com")).status_code == 422  # use customer.email


def test_changing_the_email_choice_under_one_key_is_a_different_request(api, app_engine, salon):
    payload = body(salon)
    booked(api, salon.owner, payload, key="k" * 20)
    r = book(api, salon.owner, {**payload, "email_customer": False}, key="k" * 20)
    assert (r.status_code, r.json()["code"]) == (422, "idempotency_key_reused")


@pytest.mark.parametrize(
    "change",
    [
        {"start_at": "2027-01-11T09:00:00"},  # no offset
        {"customer": None},  # neither customer nor customer_id
        {"customer_id": str(uuid.uuid4())},  # both
        {"source": "web"},  # web is for the public API
        {"price_minor": 0},  # not a field
    ],
)
def test_invalid_booking_bodies_are_refused(api, salon, change):
    assert book(api, salon.owner, {**body(salon), **change}).status_code == 422


def test_unknown_customer_id_is_not_found(api, salon):
    payload = {"service_id": salon.service, "start_at": at(10).isoformat(), "customer_id": str(uuid.uuid4())}
    assert book(api, salon.owner, payload).status_code == 404


# --- idempotency over HTTP ------------------------------------------------------------------------

KEY = "5d1f8c2e-7a4b-4c3d-9e8f-0a1b2c3d4e5f"


def test_retry_with_the_same_key_replays(api, salon):
    first = book(api, salon.owner, body(salon), KEY)
    retry = book(api, salon.owner, body(salon), KEY)
    assert (first.status_code, retry.status_code) == (201, 201)
    assert retry.json()["id"] == first.json()["id"]
    assert "Idempotent-Replayed" not in first.headers
    assert retry.headers["Idempotent-Replayed"] == "true"


def test_reused_or_malformed_keys_are_refused(api, salon):
    booked(api, salon.owner, body(salon), KEY)
    r = book(api, salon.owner, body(salon, start=at(10)), KEY)
    assert (r.status_code, r.json()["code"]) == (422, "idempotency_key_reused")
    r = book(api, salon.owner, body(salon, start=at(10)), "too-short")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_idempotency_key")


# --- cancel and status -----------------------------------------------------------------------------

def test_cancel_records_the_user_and_reason(api, salon):
    b = booked(api, salon.owner, body(salon))
    r = api.post(f"/bookings/{b['id']}/cancel", json={"reason": "stylist ill"}, headers=salon.owner.headers)
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["cancelled_by"], r.json()["cancelled_by_user_id"], r.json()["cancel_reason"]) == (
        "cancelled", "user", str(salon.owner.user_id), "stylist ill",
    )
    again = api.post(f"/bookings/{b['id']}/cancel", json={}, headers=salon.owner.headers)
    assert (again.status_code, again.json()["code"]) == (409, "invalid_transition")


def test_status_changes_after_the_start_only(api, app_engine, salon):
    future = booked(api, salon.owner, body(salon))
    r = api.post(f"/bookings/{future['id']}/status", json={"status": "completed"}, headers=salon.owner.headers)
    assert (r.status_code, r.json()["code"]) == (409, "invalid_transition")
    yesterday = datetime.now(UTC) - timedelta(days=1)
    past = add_booking(
        app_engine, salon.tid, uuid.UUID(salon.ben), uuid.UUID(salon.service), add_customer(app_engine, salon.tid), yesterday
    )
    r = api.post(f"/bookings/{past}/status", json={"status": "no_show"}, headers=salon.owner.headers)
    assert (r.status_code, r.json()["status"]) == (200, "no_show")
    assert api.post(f"/bookings/{past}/status", json={"status": "cancelled"}, headers=salon.owner.headers).status_code == 422


# --- listing --------------------------------------------------------------------------------------

def test_list_filters_and_pages(api, salon):
    ids = [booked(api, salon.owner, body(salon, start=at(h, m), staff=salon.ben, phone=f"+9198765432{i:02d}"))["id"]
           for i, (h, m) in enumerate([(9, 0), (9, 30), (10, 0), (10, 30), (11, 0)])]
    api.post(f"/bookings/{ids[2]}/cancel", json={}, headers=salon.owner.headers)
    seen, cursor = [], None
    while True:
        params = {"from": DAY.isoformat(), "to": DAY.isoformat(), "limit": 2, **({"cursor": cursor} if cursor else {})}
        page = api.get("/bookings", params=params, headers=salon.owner.headers).json()
        seen += [b["id"] for b in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == ids  # in start order, across three pages
    confirmed = api.get("/bookings", params={"status": "confirmed"}, headers=salon.owner.headers).json()["items"]
    assert [b["id"] for b in confirmed] == ids[:2] + ids[3:]
    next_day = (DAY + timedelta(days=1)).isoformat()
    assert api.get("/bookings", params={"from": next_day}, headers=salon.owner.headers).json()["items"] == []
    assert api.get("/bookings", params={"cursor": "garbage"}, headers=salon.owner.headers).status_code == 422


def test_newest_first_order_pages_backwards(api, salon):
    ids = [booked(api, salon.owner, body(salon, start=at(h), staff=salon.ben, phone=f"+9198765432{h:02d}"))["id"]
           for h in (9, 10, 11)]
    seen, cursor = [], None
    while True:
        params = {"order": "desc", "limit": 2, **({"cursor": cursor} if cursor else {})}
        page = api.get("/bookings", params=params, headers=salon.owner.headers).json()
        seen += [b["id"] for b in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == ids[::-1]
    assert api.get("/bookings", params={"order": "sideways"}, headers=salon.owner.headers).status_code == 422


def test_newest_first_still_limits_staff_to_their_own(api, salon, two_bookings):
    mine, _ = two_bookings
    items = api.get("/bookings", params={"order": "desc"}, headers=salon.asha_login.headers).json()["items"]
    assert [b["id"] for b in items] == [mine["id"]]


def test_blocks_until_includes_the_buffer(api, app_engine, salon):
    svc = add_service(app_engine, salon.tid, name="Colour", duration=30, buffer=15)
    link(app_engine, salon.tid, uuid.UUID(salon.ben), svc)
    b = booked(api, salon.owner, {**body(salon, staff=salon.ben), "service_id": str(svc)})
    end = datetime.fromisoformat(b["end_at"])
    assert datetime.fromisoformat(b["blocks_until"]) - end == timedelta(minutes=15)
    plain = booked(api, salon.owner, body(salon, start=at(11), staff=salon.ben, phone="+919812345678"))
    assert plain["blocks_until"] == plain["end_at"]


def test_local_date_filter_uses_the_business_timezone(api, salon):
    # 05:00 IST on DAY is still the previous day in UTC (23:30): it must count as DAY.
    early = datetime.combine(DAY, time(5, 0), tzinfo=KOLKATA)
    add_hours_early(api, salon)
    b = booked(api, salon.owner, body(salon, start=early, staff=salon.ben))
    items = api.get("/bookings", params={"from": DAY.isoformat(), "to": DAY.isoformat()}, headers=salon.owner.headers)
    assert [i["id"] for i in items.json()["items"]] == [b["id"]]


def add_hours_early(api, salon):
    week = [{"weekday": d, "start_time": "05:00", "end_time": "12:00"} for d in range(1, 8)]
    r = api.put(f"/staff/{salon.ben}/hours", json={"intervals": week}, headers=salon.owner.headers)
    assert r.status_code == 200, r.text


# --- staff-role limits -------------------------------------------------------------------------------

@pytest.fixture()
def two_bookings(api, salon):
    """One booking for Asha (the staff login) and one for Ben."""
    mine = booked(api, salon.owner, body(salon, staff=salon.asha))
    theirs = booked(api, salon.owner, body(salon, staff=salon.ben, phone="+919812345678"))
    return mine, theirs


def test_staff_see_only_their_own_bookings(api, salon, two_bookings):
    mine, theirs = two_bookings
    me = salon.asha_login
    assert [b["id"] for b in api.get("/bookings", headers=me.headers).json()["items"]] == [mine["id"]]
    assert api.get("/bookings", params={"staff_id": salon.ben}, headers=me.headers).json()["items"] == []
    own = api.get(f"/bookings/{mine['id']}", headers=me.headers)
    assert own.status_code == 200 and own.json()["customer_phone"] == "+919876543210"  # they may call their customer
    assert api.get(f"/bookings/{theirs['id']}", headers=me.headers).status_code == 404


def test_staff_can_cancel_and_update_only_their_own(api, salon, two_bookings):
    mine, theirs = two_bookings
    me = salon.asha_login
    assert api.post(f"/bookings/{theirs['id']}/cancel", json={}, headers=me.headers).status_code == 404
    assert api.post(f"/bookings/{theirs['id']}/status", json={"status": "no_show"}, headers=me.headers).status_code == 404
    r = api.post(f"/bookings/{mine['id']}/cancel", json={"reason": "sick"}, headers=me.headers)
    assert (r.status_code, r.json()["cancelled_by_user_id"]) == (200, str(me.user_id))
    # Ben's booking is untouched.
    assert api.get(f"/bookings/{theirs['id']}", headers=salon.owner.headers).json()["status"] == "confirmed"


def test_staff_book_only_for_themselves(api, salon):
    me = salon.asha_login
    r = book(api, me, body(salon, staff=salon.ben))
    assert r.status_code == 403
    b = booked(api, me, body(salon))  # no staff given: assigned to themselves
    assert b["staff_id"] == salon.asha


def test_unlinked_staff_login_sees_nothing_and_cannot_book(api, salon, member, two_bookings):
    loose = member("staff", tenant_id=salon.tid)
    assert api.get("/bookings", headers=loose.headers).json()["items"] == []
    assert api.get(f"/bookings/{two_bookings[0]['id']}", headers=loose.headers).status_code == 404
    assert book(api, loose, body(salon, start=at(10))).status_code == 403


def test_staff_cannot_change_services_or_see_customers(api, salon):
    me = salon.asha_login
    assert api.patch(f"/services/{salon.service}", json={"price_minor": 0}, headers=me.headers).status_code == 403
    assert api.post("/services", json={"name": "X", "duration_minutes": 5, "price_minor": 0, "currency": "INR"},
                    headers=me.headers).status_code == 403
    assert api.get("/customers", headers=me.headers).status_code == 403


def test_manager_manages_every_booking(api, salon, member, two_bookings):
    boss = member("manager", tenant_id=salon.tid)
    assert len(api.get("/bookings", headers=boss.headers).json()["items"]) == 2
    _, theirs = two_bookings
    assert api.post(f"/bookings/{theirs['id']}/cancel", json={}, headers=boss.headers).status_code == 200


# --- tenant isolation ---------------------------------------------------------------------------------

def test_other_tenants_bookings_and_services_are_invisible(api, salon, member, two_bookings):
    stranger = member("owner")
    mine, _ = two_bookings
    assert api.get("/bookings", headers=stranger.headers).json()["items"] == []
    for path in [f"/bookings/{mine['id']}"]:
        assert api.get(path, headers=stranger.headers).status_code == 404
    assert api.post(f"/bookings/{mine['id']}/cancel", json={}, headers=stranger.headers).status_code == 404
    r = book(api, stranger, body(salon, start=at(11)))  # salon's service id, stranger's tenant
    assert (r.status_code, r.json()["code"]) == (404, "service_unavailable")
    params = {"service_id": salon.service, "from": DAY.isoformat()}
    assert api.get("/availability", params=params, headers=stranger.headers).status_code == 404


def test_dashboard_booking_works_without_an_idempotency_key(api, salon):
    # Optional here; required only on the public route (test_public_booking_api.py).
    r = book(api, salon.owner, body(salon))
    assert r.status_code == 201, r.text
    assert "Idempotent-Replayed" not in r.headers


def test_dashboard_create_retries_a_deadlocked_transaction(api, salon, monkeypatch):
    from app.booking import service

    real, calls = service.create_booking, []

    def create_booking(s, req, **kw):
        calls.append(req)
        if len(calls) == 1:
            s.execute(text("DO $$ BEGIN RAISE EXCEPTION 'simulated' USING ERRCODE = '40P01'; END $$"))
        return real(s, req, **kw)

    monkeypatch.setattr(service, "create_booking", create_booking)
    r = book(api, salon.owner, body(salon))
    assert r.status_code == 201, r.text
    assert len(calls) == 2
