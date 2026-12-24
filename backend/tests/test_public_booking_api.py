"""Public booking pages over HTTP: slugs, privacy, manage links, rate limits, cross-tenant ids.

The app clock is frozen per test (public_routes.utc_now), a week before a
Monday that is always in the future, in a salon in Asia/Kolkata with Asha and
Ben working 09:00-12:00. The database clock stays real; it only checks link
expiry (the booking's start), which is always ahead of it.
"""
import secrets
import uuid
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.booking import limits, public_routes
from app.db import tenant_session
from app.ratelimit import Limit
from booking_factories import add_customer, add_hours, add_service, add_staff, link, random_phone

IST = ZoneInfo("Asia/Kolkata")


def _monday_ahead() -> date:
    day = date.today() + timedelta(days=8)
    return day + timedelta(days=(7 - day.weekday()) % 7)


MONDAY = _monday_ahead()
NINE = datetime.combine(MONDAY, time(9), tzinfo=IST).astimezone(UTC)
NOW = NINE - timedelta(days=7)


def at(minutes: int) -> str:
    """The start of a slot `minutes` after 09:00 IST on MONDAY, as sent by a browser."""
    return (NINE + timedelta(minutes=minutes)).astimezone(IST).isoformat()


@pytest.fixture()
def clock(monkeypatch):
    def _set(now: datetime):
        monkeypatch.setattr(public_routes, "utc_now", lambda: now)

    _set(NOW)
    return _set


def make_salon(app_engine, make_tenant, prefix="salon"):
    tid = make_tenant(prefix)
    with tenant_session(tid, bind=app_engine) as s:
        s.execute(text("UPDATE tenants SET timezone = 'Asia/Kolkata', country_code = 'IN', slot_interval_minutes = 30"))
        slug = s.execute(text("SELECT slug FROM tenants")).scalar_one()
    service = add_service(app_engine, tid, duration=30)
    asha, ben = add_staff(app_engine, tid, "Asha"), add_staff(app_engine, tid, "Ben")
    for staff in (asha, ben):
        link(app_engine, tid, staff, service)
        add_hours(app_engine, tid, staff, 1, "09:00", "12:00")
    return SimpleNamespace(tid=tid, slug=slug, service=service, asha=asha, ben=ben, url=f"/public/{slug}")


@pytest.fixture()
def salon(app_engine, make_tenant, clock):
    return make_salon(app_engine, make_tenant)


@pytest.fixture()
def other(app_engine, make_tenant):
    return make_salon(app_engine, make_tenant, "other")


def booking_body(salon, minutes=0, phone=None, name="Priya", **extra):
    return {
        "service_id": str(salon.service),
        "start_at": at(minutes),
        "customer": {"name": name, "phone": phone or random_phone()},
        **extra,
    }


def book(api, salon, body=None, key=None, **kw):
    """POST a public booking; each call gets a fresh Idempotency-Key unless one is given."""
    headers = {"Idempotency-Key": key or secrets.token_hex(16)}
    return api.post(f"{salon.url}/bookings", json=body or booking_body(salon, **kw), headers=headers)


def booked(api, salon, **kw):
    r = book(api, salon, **kw)
    assert r.status_code == 201, r.text
    return r.json()


def manage(api, salon, token):
    return api.post(f"{salon.url}/bookings/manage", json={"token": token})


def cancel(api, salon, token, **extra):
    return api.post(f"{salon.url}/bookings/cancel", json={"token": token, **extra})


# --- slugs ---------------------------------------------------------------------------------------

def test_info_shows_the_business_and_its_rules(api, salon):
    r = api.get(salon.url)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "name": "Test business", "timezone": "Asia/Kolkata", "country_code": "IN", "calling_code": 91,
        "min_lead_minutes": 60, "booking_horizon_days": 60, "cancel_cutoff_minutes": 1440,
        "emails_customers": False,
    }


def test_info_without_a_country_has_no_calling_code(api, app_engine, salon):
    with tenant_session(salon.tid, bind=app_engine) as s:
        s.execute(text("UPDATE tenants SET country_code = NULL"))
    body = api.get(salon.url).json()
    assert body["country_code"] is None and body["calling_code"] is None


def test_unknown_and_disabled_slugs_give_the_same_404_everywhere(api, app_engine, salon):
    with tenant_session(salon.tid, bind=app_engine) as s:
        s.execute(text("UPDATE tenants SET public_booking_enabled = false"))
    for slug in (salon.slug, "no-such-slug"):
        responses = [
            api.get(f"/public/{slug}"),
            api.get(f"/public/{slug}/services"),
            api.get(f"/public/{slug}/availability", params={"service_id": str(salon.service), "from": str(MONDAY)}),
            api.post(f"/public/{slug}/bookings", json=booking_body(salon), headers={"Idempotency-Key": "k" * 32}),
            api.post(f"/public/{slug}/bookings/manage", json={"token": "x" * 43}),
            api.post(f"/public/{slug}/bookings/cancel", json={"token": "x" * 43}),
        ]
        for r in responses:
            assert (r.status_code, r.json()) == (404, {"detail": "booking page not found", "code": "not_found"})


# --- services and availability ----------------------------------------------------------------------

def test_services_list_active_services_with_their_active_staff(api, app_engine, salon):
    add_service(app_engine, salon.tid, name="Retired", active=False)
    add_service(app_engine, salon.tid, name="Nobody does this")
    quiet = add_staff(app_engine, salon.tid, "Gone", active=False)
    link(app_engine, salon.tid, quiet, salon.service)
    r = api.get(f"{salon.url}/services")
    assert r.status_code == 200, r.text
    [svc] = r.json()
    assert (svc["id"], svc["name"], svc["duration_minutes"], svc["price_minor"], svc["currency"]) == (
        str(salon.service), "Haircut", 30, 50000, "INR",
    )
    assert [s["name"] for s in svc["staff"]] == ["Asha", "Ben"]
    assert "buffer_minutes" not in svc


def test_availability_applies_the_customer_window(api, app_engine, salon, clock):
    params = {"service_id": str(salon.service), "from": str(MONDAY)}
    slots = api.get(f"{salon.url}/availability", params=params).json()["slots"]
    assert len(slots) == 6 and slots[0]["start_local"] == at(0)
    clock(NINE + timedelta(minutes=30))  # 09:30 now: lead time 60 min leaves 10:30 onwards
    slots = api.get(f"{salon.url}/availability", params=params).json()["slots"]
    assert slots[0]["start_local"] == at(90)


def test_availability_is_limited_to_14_days(api, salon):
    params = {"service_id": str(salon.service), "from": str(MONDAY), "to": str(MONDAY + timedelta(days=14))}
    assert api.get(f"{salon.url}/availability", params=params).status_code == 422
    params["to"] = str(MONDAY + timedelta(days=13))
    assert api.get(f"{salon.url}/availability", params=params).status_code == 200


# --- booking -----------------------------------------------------------------------------------------

def test_booking_returns_no_customer_data_and_a_fragment_manage_url(api, salon):
    r = book(api, salon, phone="98765 43210", name="Priya", note="window seat")
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {
        "booking_id", "status", "service_name", "staff_name", "start_at", "end_at", "start_local",
        "cancellable_until", "manage_token", "manage_url",
    }
    assert (body["status"], body["service_name"], body["start_local"]) == ("confirmed", "Haircut", at(0))
    assert "98765" not in r.text and "Priya" not in r.text and "window seat" not in r.text
    url = urlsplit(body["manage_url"])
    assert url.fragment == f"t={body['manage_token']}"
    assert body["manage_token"] not in url.path and url.query == ""
    assert url.path == f"/book/{salon.slug}/manage"


def test_known_and_unknown_phones_get_identical_responses_and_stored_details_stay(api, app_engine, salon):
    known_phone = random_phone()
    customer = add_customer(app_engine, salon.tid, name="Stored Name", phone=known_phone, email="stored@example.com")
    known = book(api, salon, booking_body(salon, 0, phone=known_phone, name="Typed Name"))
    unknown = book(api, salon, booking_body(salon, 30, phone=random_phone(), name="Typed Name"))
    assert known.status_code == unknown.status_code == 201
    assert known.headers.keys() == unknown.headers.keys()
    a, b = known.json(), unknown.json()
    assert set(a) == set(b)
    varying = {"booking_id", "start_at", "end_at", "start_local", "cancellable_until", "manage_token", "manage_url",
               "staff_name"}
    assert {k: v for k, v in a.items() if k not in varying} == {k: v for k, v in b.items() if k not in varying}
    for text_ in (known.text, unknown.text):
        assert "Stored Name" not in text_ and "stored@example.com" not in text_ and known_phone[1:] not in text_
    with tenant_session(salon.tid, bind=app_engine) as s:
        row = s.execute(text("SELECT name, email FROM customers WHERE id = :id"), {"id": customer}).one()
        contact = s.execute(
            text("SELECT contact_name FROM bookings WHERE id = :id"), {"id": a["booking_id"]}
        ).scalar_one()
    assert tuple(row) == ("Stored Name", "stored@example.com")
    assert contact == "Typed Name"


def test_public_bookings_are_web_bookings_with_the_customer_window(api, app_engine, salon, clock):
    clock(NINE - timedelta(minutes=30))  # inside the 60-minute lead time
    r = book(api, salon)
    assert (r.status_code, r.json()["code"]) == (409, "slot_unavailable")
    clock(NOW)
    b = booked(api, salon)
    with tenant_session(salon.tid, bind=app_engine) as s:
        source = s.execute(text("SELECT source FROM bookings WHERE id = :id"), {"id": b["booking_id"]}).scalar_one()
    assert source == "web"


def test_idempotent_retry_returns_the_same_booking_with_a_fresh_working_link(api, salon):
    key = secrets.token_hex(16)
    body = booking_body(salon)
    first, retry = book(api, salon, body, key=key), book(api, salon, body, key=key)
    assert (first.status_code, retry.status_code) == (201, 201)
    assert retry.headers["Idempotent-Replayed"] == "true" and "Idempotent-Replayed" not in first.headers
    assert first.json()["booking_id"] == retry.json()["booking_id"]
    assert first.json()["manage_token"] != retry.json()["manage_token"]
    for token in (first.json()["manage_token"], retry.json()["manage_token"]):
        assert manage(api, salon, token).status_code == 200
    other_body = {**body, "start_at": at(30)}
    r = book(api, salon, other_body, key=key)
    assert (r.status_code, r.json()["code"]) == (422, "idempotency_key_reused")


def test_idempotency_key_is_required_and_nothing_is_booked_without_it(api, app_engine, salon):
    r = api.post(f"{salon.url}/bookings", json=booking_body(salon))
    assert (r.status_code, r.json()["code"]) == (400, "idempotency_key_required")
    with tenant_session(salon.tid, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM bookings")).scalar_one() == 0
    r = book(api, salon, key="too-short")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_idempotency_key")


def test_invalid_phone_is_refused(api, salon):
    r = book(api, salon, phone="12345")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_phone")


# --- cross-tenant ids ----------------------------------------------------------------------------

def test_another_tenants_service_or_staff_under_this_slug_is_404(api, salon, other):
    r = book(api, salon, {**booking_body(salon), "service_id": str(other.service)})
    assert (r.status_code, r.json()["code"]) == (404, "service_unavailable")
    r = book(api, salon, {**booking_body(salon), "staff_id": str(other.asha)})
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    params = {"service_id": str(other.service), "from": str(MONDAY)}
    assert api.get(f"{salon.url}/availability", params=params).status_code == 404
    params = {"service_id": str(salon.service), "from": str(MONDAY), "staff_id": str(other.ben)}
    assert api.get(f"{salon.url}/availability", params=params).status_code == 404
    params["staff_id"] = str(uuid.uuid4())
    assert api.get(f"{salon.url}/availability", params=params).status_code == 404


def test_another_tenants_manage_token_is_invalid_under_this_slug(api, salon, other):
    token = booked(api, other)["manage_token"]
    assert (manage(api, salon, token).status_code, cancel(api, salon, token).status_code) == (400, 400)
    assert manage(api, other, token).status_code == 200  # untouched in its own tenant


# --- manage links -----------------------------------------------------------------------------------

def test_manage_does_not_use_the_link_up_and_cancel_works_once(api, salon):
    b = booked(api, salon)
    token = b["manage_token"]
    for _ in range(2):
        r = manage(api, salon, token)
        assert r.status_code == 200, r.text
        assert (r.json()["booking_id"], r.json()["status"]) == (b["booking_id"], "confirmed")
        assert "manage_token" not in r.json()
    r = cancel(api, salon, token, reason="cannot make it")
    assert (r.status_code, r.json()["status"]) == (200, "cancelled")
    again = cancel(api, salon, token)
    assert (again.status_code, again.json()["code"]) == (400, "invalid_link")
    assert manage(api, salon, token).status_code == 400


def test_cutoff_refusal_leaves_the_link_usable(api, app_engine, salon, clock):
    b = booked(api, salon)
    token = b["manage_token"]
    clock(NINE - timedelta(hours=12))  # cutoff is 24 hours
    r = cancel(api, salon, token)
    assert (r.status_code, r.json()["code"]) == (409, "too_late")
    r = manage(api, salon, token)
    assert (r.status_code, r.json()["status"]) == (200, "confirmed")
    with tenant_session(salon.tid, bind=app_engine) as s:  # the business relaxes its cutoff
        s.execute(text("UPDATE tenants SET cancel_cutoff_minutes = 60"))
    assert cancel(api, salon, token).json()["status"] == "cancelled"


def test_cancellable_until_reflects_the_cutoff(api, salon):
    b = booked(api, salon)
    assert datetime.fromisoformat(b["cancellable_until"]) == NINE - timedelta(hours=24)


# --- rate limits ------------------------------------------------------------------------------------------

def assert_429(r):
    assert r.status_code == 429, r.text
    assert int(r.headers["Retry-After"]) > 0


def test_reads_are_limited_per_ip(api, salon, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_READS_PER_IP", Limit("public:read:ip", max=3, window=60))
    params = {"service_id": str(salon.service), "from": str(MONDAY)}
    assert api.get(salon.url).status_code == 200
    assert api.get(f"{salon.url}/services").status_code == 200
    assert api.get(f"{salon.url}/availability", params=params).status_code == 200
    assert_429(api.get(salon.url))
    assert_429(api.get("/public/no-such-slug"))  # counted before the slug is looked up


def test_booking_is_limited_per_ip(api, salon, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_BOOK_PER_IP", Limit("public:book:ip", max=2, window=3600))
    booked(api, salon, minutes=0)
    booked(api, salon, minutes=30)
    assert_429(book(api, salon, minutes=60))


def test_booking_is_limited_per_slug_and_normalised_phone(api, app_engine, salon, other, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_BOOK_PER_PHONE", Limit("public:book:phone", max=2, window=86400))
    booked(api, salon, minutes=0, phone="+91 98765 43210")
    booked(api, salon, minutes=30, phone="098765-43210")  # the same number, written differently
    assert_429(book(api, salon, minutes=60, phone="9876543210"))
    with tenant_session(salon.tid, bind=app_engine) as s:
        assert s.execute(text("SELECT count(*) FROM bookings")).scalar_one() == 2  # the refused one made nothing
    booked(api, salon, minutes=60, phone=random_phone())  # another phone is unaffected
    booked(api, other, minutes=0, phone="+91 98765 43210")  # and so is another business


def test_phone_limit_applies_to_unknown_phones_too(api, salon, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_BOOK_PER_PHONE", Limit("public:book:phone", max=1, window=86400))
    phone = random_phone()  # never seen before
    booked(api, salon, minutes=0, phone=phone)
    assert_429(book(api, salon, minutes=30, phone=phone))


def test_manage_and_cancel_share_a_limit_per_ip(api, salon, monkeypatch):
    token = booked(api, salon)["manage_token"]
    monkeypatch.setattr(limits, "PUBLIC_MANAGE_PER_IP", Limit("public:manage:ip", max=2, window=3600))
    assert manage(api, salon, token).status_code == 200
    assert manage(api, salon, "y" * 43).status_code == 400  # failures count too
    assert_429(cancel(api, salon, token))
    assert_429(manage(api, salon, token))


# --- retried transactions ------------------------------------------------------------------------

def abort_first(monkeypatch, failures=1):
    """service.create_booking: the server aborts the first `failures` calls with 40P01 (deadlock)."""
    from app.booking import service

    real, calls = service.create_booking, []

    def create_booking(s, req, **kw):
        calls.append(req)
        if len(calls) <= failures:
            s.execute(text("DO $$ BEGIN RAISE EXCEPTION 'simulated' USING ERRCODE = '40P01'; END $$"))
        return real(s, req, **kw)

    monkeypatch.setattr(service, "create_booking", create_booking)
    return calls


def test_deadlock_is_retried_and_the_phone_limit_counts_it_once(api, salon, monkeypatch):
    monkeypatch.setattr(limits, "PUBLIC_BOOK_PER_PHONE", Limit("public:book:phone", max=2, window=86400))
    calls = abort_first(monkeypatch)
    phone = random_phone()
    first = book(api, salon, minutes=0, phone=phone)
    assert first.status_code == 201, first.text
    assert len(calls) == 2
    booked(api, salon, minutes=30, phone=phone)  # the retried request counted once, so this is the second
    assert_429(book(api, salon, minutes=60, phone=phone))


def test_three_aborts_give_a_clean_503(api, salon, monkeypatch):
    abort_first(monkeypatch, failures=3)
    r = book(api, salon)
    assert (r.status_code, r.json()["code"]) == (503, "try_again")
    assert r.headers["Retry-After"] == "1"


def test_other_booking_errors_carry_no_retry_after(api, salon):
    r = book(api, salon, minutes=10)  # off the slot grid
    assert (r.status_code, r.json()["code"]) == (409, "slot_unavailable")
    assert "Retry-After" not in r.headers
